from __future__ import annotations

from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from .roll_api import AnalyzerClient


SEED_ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"


@dataclass(slots=True)
class PathMatch:
    columns: list[int]
    node_types: list[str]
    reward_cards: list[str]
    events_seen: list[str]
    fixed_relics_seen: list[str]


@dataclass(slots=True)
class RollMatch:
    seed: str
    boss: str
    ancient: str
    matching_paths: list[PathMatch]


def load_rules(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        payload = yaml.safe_load(handle) or {}
    if not isinstance(payload, dict):
        raise SystemExit("Rules file must be a YAML object.")
    return payload


def rules_template() -> str:
    template = {
        "search": {
            "character": "silent",
            "ascension": 0,
            "act": 1,
            "attempts": 100,
            "limit": 3,
        },
        "filters": {
            "boss_any_of": ["CeremonialBeast"],
            "ancient_any_of": [],
            "event_any_of": [],
            "fixed_relic_any_of": [],
            "path": {
                "must_include": ["Elite", "Shop"],
                "min_elites": 1,
                "max_elites": None,
                "min_shops": 1,
                "min_unknowns": 2,
                "reward_any_card": ["Backflip", "DodgeAndRoll"],
            },
        },
    }
    return yaml.safe_dump(template, sort_keys=False, allow_unicode=True)


def roll_seeds(
    client: AnalyzerClient,
    rules: dict[str, Any],
    *,
    attempts_override: int | None = None,
    limit_override: int | None = None,
) -> list[RollMatch]:
    search = rules.get("search") or {}
    filters = rules.get("filters") or {}

    character = str(search.get("character", "silent"))
    ascension = int(search.get("ascension", 0))
    act = int(search.get("act", 1))
    if act != 1:
        raise SystemExit("The first roll implementation currently supports only Act 1.")

    attempts = attempts_override or int(search.get("attempts", 100))
    limit = limit_override or int(search.get("limit", 3))
    workers = max(1, int(search.get("workers", 6)))
    results: list[RollMatch] = []

    if attempts <= 0 or limit <= 0:
        return results

    if workers == 1:
        for _ in range(attempts):
            seed = random_seed()
            match = evaluate_seed(client, seed=seed, character=character, ascension=ascension, filters=filters)
            if match:
                results.append(match)
                if len(results) >= limit:
                    break
        return results

    def submit_seed(executor: ThreadPoolExecutor) -> Future[RollMatch | None]:
        seed = random_seed()
        return executor.submit(_evaluate_seed_with_fresh_client, seed, character, ascension, filters)

    max_pending = min(attempts, workers)
    submitted = 0
    with ThreadPoolExecutor(max_workers=workers) as executor:
        pending: set[Future[RollMatch | None]] = set()
        while submitted < max_pending:
            pending.add(submit_seed(executor))
            submitted += 1

        while pending and len(results) < limit:
            done, pending = wait(pending, return_when=FIRST_COMPLETED)
            for future in done:
                match = future.result()
                if match:
                    results.append(match)
                    if len(results) >= limit:
                        break
                if submitted < attempts and len(results) < limit:
                    pending.add(submit_seed(executor))
                    submitted += 1

            if len(results) >= limit:
                for future in pending:
                    future.cancel()
                break

    return results


def random_seed(length: int = 10) -> str:
    return "".join(random.choice(SEED_ALPHABET) for _ in range(length))


def evaluate_seed(
    client: AnalyzerClient,
    *,
    seed: str,
    character: str,
    ascension: int,
    filters: dict[str, Any],
) -> RollMatch | None:
    act_map = client.fetch_map(seed=seed, act=1, character=character, ascension=ascension)

    boss = str(act_map.get("boss", ""))
    ancient = str(act_map.get("ancient", ""))
    if not _matches_any_token(boss, filters.get("boss_any_of", [])):
        return None
    if not _matches_any_token(ancient, filters.get("ancient_any_of", [])):
        return None

    event_pool = [str(value) for value in act_map.get("eventPool", [])]
    if not _list_matches_any(event_pool, filters.get("event_any_of", [])):
        return None

    events_by_act_filters = filters.get("events_by_act", {})
    if events_by_act_filters:
        act_maps = _load_act_maps(client, seed=seed, character=character, ascension=ascension, first_act_map=act_map)
        if not _events_by_act_match(act_maps, events_by_act_filters):
            return None

    fixed_treasure = [
        str(value.get("relic", ""))
        for value in (act_map.get("fixedTreasureRelics") or {}).values()
        if isinstance(value, dict)
    ]
    if not _list_matches_any(fixed_treasure, filters.get("fixed_relic_any_of", [])):
        return None

    path_filters = filters.get("path") or {}
    matching_paths = _find_matching_paths(
        client=client,
        seed=seed,
        character=character,
        ascension=ascension,
        act_map=act_map,
        path_filters=path_filters,
    )
    if not matching_paths:
        return None

    return RollMatch(seed=seed, boss=boss, ancient=ancient, matching_paths=matching_paths)


def _load_act_maps(
    client: AnalyzerClient,
    *,
    seed: str,
    character: str,
    ascension: int,
    first_act_map: dict[str, Any],
) -> dict[int, dict[str, Any]]:
    act_maps: dict[int, dict[str, Any]] = {1: first_act_map}
    prior_unknowns: list[int] = []
    max_unknown = int(first_act_map.get("maxUnknownOnPath", 0) or 0)
    prior_unknowns.append(max_unknown)

    for act in (2, 3):
        act_map = client.fetch_map(
            seed=seed,
            act=act,
            character=character,
            ascension=ascension,
            prior_unknowns_visited=prior_unknowns,
        )
        act_maps[act] = act_map
        prior_unknowns.append(int(act_map.get("maxUnknownOnPath", 0) or 0))

    return act_maps


def _events_by_act_match(act_maps: dict[int, dict[str, Any]], filters: dict[str, Any]) -> bool:
    if not filters:
        return True

    for act_key, required_events in filters.items():
        try:
            act_index = int(act_key)
        except (TypeError, ValueError):
            return False

        act_map = act_maps.get(act_index)
        if not act_map:
            return False

        event_pool = [str(value) for value in act_map.get("eventPool", [])]
        if not _list_matches_any(event_pool, list(required_events or [])):
            return False

    return True


def serialise_roll_matches(matches: list[RollMatch]) -> list[str]:
    return [match.seed for match in matches]


def _find_matching_paths(
    *,
    client: AnalyzerClient,
    seed: str,
    character: str,
    ascension: int,
    act_map: dict[str, Any],
    path_filters: dict[str, Any],
) -> list[PathMatch]:
    points = act_map.get("points") or []
    point_map: dict[tuple[int, int], dict[str, Any]] = {
        (int(point["row"]), int(point["col"])): point for point in points
    }
    start_points = [point for point in points if int(point.get("row", -1)) == 0]
    paths: list[list[int]] = []
    for start in start_points:
        _dfs_paths(start, point_map, [int(start["col"])], paths)

    matches: list[PathMatch] = []
    needs_reward_data = bool(path_filters.get("reward_any_card") or path_filters.get("reward_all_cards"))
    for columns in paths:
        path_nodes = _path_nodes(columns, point_map)
        if not path_nodes:
            continue
        node_types = [resolve_node_type(node, act_map) for node in path_nodes[1:]]
        if not _path_type_filters_match(node_types, path_filters):
            continue

        sequence = build_reward_sequence(path_nodes, act_map)
        reward_cards: list[str] = []
        if needs_reward_data:
            rewards = client.fetch_rewards(
                seed=seed,
                character=character,
                ascension=ascension,
                act_index=0,
                sequence=sequence,
            )
            reward_cards = [
                str(card.get("id", ""))
                for reward in rewards.get("rewards", [])
                for card in reward.get("cards", [])
                if isinstance(card, dict)
            ]
            if not _list_matches_any(reward_cards, path_filters.get("reward_any_card", [])):
                continue
            if not _list_matches_all(reward_cards, path_filters.get("reward_all_cards", [])):
                continue

        events_seen = [
            str(item.get("eventId", ""))
            for item in sequence
            if item.get("type") == "event" and item.get("eventId")
        ]
        fixed_relics_seen = _path_fixed_relics(path_nodes, act_map)

        matches.append(
            PathMatch(
                columns=columns,
                node_types=node_types,
                reward_cards=reward_cards,
                events_seen=events_seen,
                fixed_relics_seen=fixed_relics_seen,
            )
        )
    return matches


def _dfs_paths(
    point: dict[str, Any],
    point_map: dict[tuple[int, int], dict[str, Any]],
    columns: list[int],
    out_paths: list[list[int]],
) -> None:
    children = point.get("children") or []
    if not children:
        out_paths.append(columns[:])
        return
    for child in children:
        row = int(child["row"])
        col = int(child["col"])
        child_point = point_map.get((row, col))
        if child_point is None:
            continue
        columns.append(col)
        _dfs_paths(child_point, point_map, columns, out_paths)
        columns.pop()


def _path_nodes(columns: list[int], point_map: dict[tuple[int, int], dict[str, Any]]) -> list[dict[str, Any]]:
    nodes: list[dict[str, Any]] = []
    for row, col in enumerate(columns):
        point = point_map.get((row, col))
        if point is None:
            return []
        nodes.append(point)
    return nodes


def resolve_node_type(point: dict[str, Any], act_map: dict[str, Any]) -> str:
    node_type = str(point.get("type", ""))
    if node_type != "Unknown":
        return node_type
    unknown_sequence = act_map.get("unknownSequence") or []
    unknown_index = 0
    points = act_map.get("points") or []
    for candidate in sorted(points, key=lambda item: (int(item["row"]), int(item["col"]))):
        candidate_type = str(candidate.get("type", ""))
        if candidate_type != "Unknown":
            continue
        if int(candidate["row"]) == int(point["row"]) and int(candidate["col"]) == int(point["col"]):
            unknown_value = unknown_sequence[unknown_index] if unknown_index < len(unknown_sequence) else None
            if isinstance(unknown_value, dict):
                return str(unknown_value.get("type", "Unknown"))
            if isinstance(unknown_value, str):
                return unknown_value
            return "Unknown"
        unknown_index += 1
    return "Unknown"


def build_reward_sequence(path_nodes: list[dict[str, Any]], act_map: dict[str, Any]) -> list[dict[str, Any]]:
    normal_encounters = [str(value) for value in act_map.get("normalEncounters", [])]
    elite_encounters = [str(value) for value in act_map.get("eliteEncounters", [])]
    event_pool = [str(value) for value in act_map.get("eventPool", [])]

    normal_index = 0
    elite_index = 0
    event_index = 0
    output: list[dict[str, Any]] = []

    for point in path_nodes[1:]:
        raw_type = resolve_node_type(point, act_map)
        encounter_type = {
            "Monster": "regular",
            "Elite": "elite",
            "Boss": "boss",
            "Shop": "shop",
            "Treasure": "treasure",
            "Event": "event",
            "RestSite": "rest",
        }.get(raw_type)
        if not encounter_type:
            continue

        item: dict[str, Any] = {
            "type": encounter_type,
            "row": int(point["row"]),
            "col": int(point["col"]),
            "encounterId": point.get("encounterId"),
        }
        if raw_type == "Monster" and normal_encounters:
            item["encounterId"] = normal_encounters[normal_index % len(normal_encounters)]
            normal_index += 1
        elif raw_type == "Elite" and elite_encounters:
            item["encounterId"] = elite_encounters[elite_index % len(elite_encounters)]
            elite_index += 1
        elif raw_type == "Event":
            next_index = event_index + 1
            if next_index < len(event_pool):
                item["eventId"] = event_pool[next_index]
            event_index += 1
        output.append(item)

    return output


def _path_type_filters_match(node_types: list[str], path_filters: dict[str, Any]) -> bool:
    must_include = [str(value) for value in path_filters.get("must_include", [])]
    counts = {node_type: node_types.count(node_type) for node_type in set(node_types)}

    for required in must_include:
        if counts.get(required, 0) <= 0:
            return False
    if counts.get("Elite", 0) < int(path_filters.get("min_elites", 0)):
        return False
    if path_filters.get("max_elites") is not None and counts.get("Elite", 0) > int(
        path_filters.get("max_elites", 0)
    ):
        return False
    if counts.get("Shop", 0) < int(path_filters.get("min_shops", 0)):
        return False
    if counts.get("Unknown", 0) < int(path_filters.get("min_unknowns", 0)):
        return False
    if counts.get("Event", 0) < int(path_filters.get("min_events", 0)):
        return False
    if counts.get("RestSite", 0) < int(path_filters.get("min_rests", 0)):
        return False
    return True


def _path_fixed_relics(path_nodes: list[dict[str, Any]], act_map: dict[str, Any]) -> list[str]:
    fixed_treasure = act_map.get("fixedTreasureRelics") or {}
    results: list[str] = []
    for point in path_nodes:
        key = f"{point['col']},{point['row']}"
        value = fixed_treasure.get(key)
        if isinstance(value, dict) and isinstance(value.get("relic"), str):
            results.append(value["relic"])
    return results


def _matches_token(candidate: str, query: str) -> bool:
    candidate_norm = candidate.strip().upper()
    query_norm = query.strip().upper()
    return query_norm in candidate_norm or candidate_norm.endswith(query_norm)


def _matches_any_token(candidate: str, queries: list[Any]) -> bool:
    if not queries:
        return True
    return any(_matches_token(candidate, str(query)) for query in queries)


def _list_matches_any(candidates: list[str], queries: list[Any]) -> bool:
    if not queries:
        return True
    return any(any(_matches_token(candidate, str(query)) for candidate in candidates) for query in queries)


def _list_matches_all(candidates: list[str], queries: list[Any]) -> bool:
    if not queries:
        return True
    return all(any(_matches_token(candidate, str(query)) for candidate in candidates) for query in queries)


def _evaluate_seed_with_fresh_client(
    seed: str,
    character: str,
    ascension: int,
    filters: dict[str, Any],
) -> RollMatch | None:
    client = AnalyzerClient.create()
    return evaluate_seed(client, seed=seed, character=character, ascension=ascension, filters=filters)
