from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(slots=True)
class RunSummary:
    seed: str
    character: str
    floor: int
    win: bool
    relics: list[str]
    cards: list[str]
    path: Path


def discover_profiles(root: Path) -> dict[str, list[int]]:
    steam_root = root / "steam"
    accounts: dict[str, list[int]] = {}
    if not steam_root.exists():
        return accounts

    for account_dir in sorted(p for p in steam_root.iterdir() if p.is_dir()):
        profiles: list[int] = []
        for child in account_dir.iterdir():
            if child.is_dir() and child.name.startswith("profile"):
                suffix = child.name.removeprefix("profile")
                if suffix.isdigit():
                    profiles.append(int(suffix))
        if profiles:
            accounts[account_dir.name] = sorted(profiles)
    return accounts


def _read_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _profile_dir(root: Path, account_id: str, profile_number: int) -> Path:
    return root / "steam" / account_id / f"profile{profile_number}"


def load_current_progress(root: Path, account_id: str, profile_number: int) -> dict[str, Any]:
    progress_path = _profile_dir(root, account_id, profile_number) / "saves" / "progress.save"
    if not progress_path.exists():
        raise SystemExit(f"progress.save not found: {progress_path}")
    return _read_json(progress_path)


def summarise_progress(progress: dict[str, Any]) -> dict[str, Any]:
    character_stats = progress.get("character_stats") or []
    unlocked_characters = [
        entry.get("id", "")
        for entry in character_stats
        if isinstance(entry, dict) and entry.get("is_unlocked")
    ]
    return {
        "current_score": progress.get("current_score", 0),
        "floors_climbed": progress.get("floors_climbed", 0),
        "total_playtime": progress.get("total_playtime", 0),
        "max_multiplayer_ascension": progress.get("max_multiplayer_ascension", 0),
        "preferred_multiplayer_ascension": progress.get("preferred_multiplayer_ascension", 0),
        "discovered_acts": progress.get("discovered_acts", []),
        "total_unlocks": progress.get("total_unlocks", 0),
        "unlocked_characters": unlocked_characters,
    }


def _extract_item_ids(items: Any) -> list[str]:
    if not isinstance(items, list):
        return []
    result: list[str] = []
    for item in items:
        if isinstance(item, dict) and isinstance(item.get("id"), str):
            result.append(item["id"])
        elif isinstance(item, str):
            result.append(item)
    return result


def _normalize_token(value: str | None) -> str:
    if not value:
        return ""
    return value.strip().upper()


def _matches_token(candidate: str, query: str) -> bool:
    candidate_norm = _normalize_token(candidate)
    query_norm = _normalize_token(query)
    return query_norm in candidate_norm or candidate_norm.endswith(f".{query_norm}")


def _matches_required_tokens(candidates: list[str], required: list[str]) -> bool:
    if not required:
        return True
    return all(any(_matches_token(candidate, token) for candidate in candidates) for token in required)


def _summarise_run(path: Path, payload: dict[str, Any]) -> RunSummary:
    players = payload.get("players") or []
    first_player = players[0] if players and isinstance(players[0], dict) else {}
    map_points = payload.get("map_point_history") or []
    return RunSummary(
        seed=str(payload.get("seed", "")),
        character=str(first_player.get("character", "")),
        floor=len(map_points),
        win=bool(payload.get("win", False)),
        relics=_extract_item_ids(first_player.get("relics")),
        cards=_extract_item_ids(first_player.get("deck")),
        path=path,
    )


def load_history_runs(
    root: Path,
    account_id: str,
    profile_number: int,
    seed_filter: str | None = None,
    character_filter: str | None = None,
    required_relics: list[str] | None = None,
    required_cards: list[str] | None = None,
    limit: int = 20,
) -> list[RunSummary]:
    history_dir = _profile_dir(root, account_id, profile_number) / "saves" / "history"
    if not history_dir.exists():
        raise SystemExit(f"history directory not found: {history_dir}")

    seed_filter_norm = _normalize_token(seed_filter)
    character_filter_norm = _normalize_token(character_filter)
    required_relics = required_relics or []
    required_cards = required_cards or []

    matches: list[RunSummary] = []
    for run_path in sorted(history_dir.glob("*.run"), key=lambda p: p.stat().st_mtime, reverse=True):
        payload = _read_json(run_path)
        run = _summarise_run(run_path, payload)

        if seed_filter_norm and seed_filter_norm not in _normalize_token(run.seed):
            continue
        if character_filter_norm and not _matches_token(run.character, character_filter_norm):
            continue
        if not _matches_required_tokens(run.relics, required_relics):
            continue
        if not _matches_required_tokens(run.cards, required_cards):
            continue

        matches.append(run)
        if len(matches) >= limit:
            break

    return matches
