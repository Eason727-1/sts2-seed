from __future__ import annotations

import argparse
import json
import os
from dataclasses import asdict
from pathlib import Path
from typing import Any

from .game_data import (
    RunSummary,
    discover_profiles,
    load_current_progress,
    load_history_runs,
    summarise_progress,
)
from .roll_api import AnalyzerClient
from .rules import load_rules, roll_seeds, rules_template, serialise_roll_matches


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sts2-roll",
        description="Inspect local Slay the Spire 2 saves and historical seeds.",
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=None,
        help="Override the SlayTheSpire2 roaming save root.",
    )

    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("profiles", help="List detected Steam accounts and profiles.")

    current_parser = subparsers.add_parser(
        "current", help="Show a compact summary of profile progress from progress.save."
    )
    current_parser.add_argument("--account", help="Steam account id under the steam folder.")
    current_parser.add_argument(
        "--profile",
        type=int,
        default=1,
        help="Profile number to inspect, defaults to 1.",
    )
    current_parser.add_argument("--json", action="store_true", help="Print raw JSON summary.")

    history_parser = subparsers.add_parser(
        "history", help="Search historical .run files with simple filters."
    )
    history_parser.add_argument("--account", help="Steam account id under the steam folder.")
    history_parser.add_argument(
        "--profile",
        type=int,
        default=1,
        help="Profile number to inspect, defaults to 1.",
    )
    history_parser.add_argument(
        "--seed",
        help="Match a seed substring, case-insensitive.",
    )
    history_parser.add_argument(
        "--character",
        help="Match a character id or short name such as SILENT or CHARACTER.SILENT.",
    )
    history_parser.add_argument(
        "--has-relic",
        action="append",
        default=[],
        help="Require a relic id or suffix; can be repeated.",
    )
    history_parser.add_argument(
        "--has-card",
        action="append",
        default=[],
        help="Require a card id or suffix; can be repeated.",
    )
    history_parser.add_argument(
        "--limit",
        type=int,
        default=20,
        help="Maximum number of matching runs to print.",
    )
    history_parser.add_argument("--json", action="store_true", help="Print JSON output.")

    subparsers.add_parser("rules-template", help="Print a YAML template for roll rules.")

    roll_parser = subparsers.add_parser(
        "roll", help="Roll random seeds and keep the ones that match a rule file."
    )
    roll_parser.add_argument("--rules", type=Path, required=True, help="Path to a YAML rule file.")
    roll_parser.add_argument(
        "--attempts",
        type=int,
        default=None,
        help="Override the number of random seeds to try.",
    )
    roll_parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Override the number of matching seeds to return.",
    )
    roll_parser.add_argument("--json", action="store_true", help="Print JSON output.")

    return parser


def _default_root() -> Path:
    appdata = os.environ.get("APPDATA")
    if not appdata:
        raise SystemExit("APPDATA is not set; pass --root manually.")
    return Path(appdata) / "SlayTheSpire2"


def _resolve_root(explicit_root: Path | None) -> Path:
    root = explicit_root or _default_root()
    if not root.exists():
        raise SystemExit(f"Save root not found: {root}")
    return root


def _pick_account(profiles: dict[str, list[int]], requested: str | None) -> str:
    if requested:
        if requested not in profiles:
            raise SystemExit(f"Account not found: {requested}")
        return requested
    if not profiles:
        raise SystemExit("No Slay the Spire 2 profiles found.")
    return sorted(profiles)[0]


def _print_json(payload: Any) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))


def _print_profiles(profiles: dict[str, list[int]]) -> None:
    if not profiles:
        print("No profiles found.")
        return
    for account_id in sorted(profiles):
        profile_list = ", ".join(str(profile) for profile in profiles[account_id])
        print(f"{account_id}: profiles {profile_list}")


def _print_current(summary: dict[str, Any]) -> None:
    for key, value in summary.items():
        print(f"{key}: {value}")


def _print_history(matches: list[RunSummary]) -> None:
    if not matches:
        print("No matching runs.")
        return
    for run in matches:
        print(
            f"{run.seed:<14} {run.character:<18} floor={run.floor:<3} "
            f"win={str(run.win):<5} relics={len(run.relics):<2} "
            f"cards={len(run.cards):<2} file={run.path.name}"
        )


def _print_roll_results(matches: list[str]) -> None:
    if not matches:
        print("No matching seeds found.")
        return
    for seed in matches:
        print(seed)


def main() -> None:
    parser = _build_parser()
    args = parser.parse_args()
    root = _resolve_root(args.root)

    if args.command == "profiles":
        _print_profiles(discover_profiles(root))
        return

    if args.command == "rules-template":
        print(rules_template())
        return

    if args.command == "roll":
        rules = load_rules(args.rules)
        client = AnalyzerClient.create()
        matches = roll_seeds(
            client,
            rules,
            attempts_override=args.attempts,
            limit_override=args.limit,
        )
        payload = serialise_roll_matches(matches)
        if args.json:
            _print_json(payload)
            return
        _print_roll_results(payload)
        return

    profiles = discover_profiles(root)
    account_id = _pick_account(profiles, getattr(args, "account", None))

    if args.command == "current":
        progress = load_current_progress(root, account_id, args.profile)
        summary = summarise_progress(progress)
        if args.json:
            _print_json(summary)
            return
        _print_current(summary)
        return

    if args.command == "history":
        runs = load_history_runs(
            root=root,
            account_id=account_id,
            profile_number=args.profile,
            seed_filter=args.seed,
            character_filter=args.character,
            required_relics=args.has_relic,
            required_cards=args.has_card,
            limit=args.limit,
        )
        if args.json:
            _print_json([asdict(run) for run in runs])
            return
        _print_history(runs)
        return

    raise SystemExit(f"Unsupported command: {args.command}")


if __name__ == "__main__":
    main()
