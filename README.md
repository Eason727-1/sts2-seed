# STS2 Roll Tool

`STS2 Roll Tool` is a standalone Python utility for inspecting local `Slay the Spire 2` save data and browsing historical seeds.

Current MVP features:

- Auto-discover the local `SlayTheSpire2` save directory on Windows
- List detected Steam accounts and profiles
- Inspect profile progression from `progress.save`
- Search historical `.run` files by seed, character, relic, and card
- Roll random seeds against configurable `Act 1` conditions via `sts.gg` analysis APIs
- Output concise text or JSON for later GUI/API integration

## Why this is the right first step

A real "seed roller" needs two layers:

1. Save/profile discovery and structured run parsing
2. A scoring engine that can predict whether a fresh seed matches your desired opening conditions

This repo gives you layer 1 immediately and leaves clean extension points for layer 2.

## Quick start

```powershell
cd D:\sts2-roll-tool
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e .
```

## Commands

List local profiles:

```powershell
sts2-roll profiles
```

Inspect profile progression for profile 1:

```powershell
sts2-roll current --profile 1
```

Search history for Silent runs with a specific relic:

```powershell
sts2-roll history --profile 1 --character SILENT --has-relic LEAFY_POULTICE
```

Search history for a seed substring and export JSON:

```powershell
sts2-roll history --profile 1 --seed XDD --json
```

Create a rule template:

```powershell
sts2-roll rules-template > rules.yaml
```

Roll seeds until one matches your desired Act 1 conditions:

```powershell
sts2-roll roll --rules rules.yaml
```

Launch the desktop GUI:

```powershell
sts2-roll-gui
```

Try more seeds and return multiple matches:

```powershell
sts2-roll roll --rules rules.yaml --attempts 300 --limit 5
```

## Rule file example

```yaml
search:
  character: silent
  ascension: 0
  act: 1
  attempts: 150
  limit: 3

filters:
  boss_any_of:
    - CeremonialBeast
  path:
    must_include:
      - Elite
      - Shop
    min_unknowns: 2
    reward_any_card:
      - Backflip
      - DodgeAndRoll
```

Notes:

- The first roll implementation focuses on `Act 1`
- It checks all reachable Act 1 paths and keeps a seed if any path matches
- Card reward filters are evaluated from the live `sts.gg` reward API
- You can still use `history` for fast local lookup of known good seeds
- The GUI uses Python's built-in `tkinter`, so no separate frontend stack is required

## Next step to make it a real roll tool

After this MVP, the next milestone is to plug in a "seed evaluator" that can do one of these:

- Reproduce the game's RNG and map generation locally
- Read deterministic data from a replay/log format
- Call an external analyzer and score the returned route/reward data

That evaluator can be added under `src/sts2_roll_tool/` without changing the CLI shape.
