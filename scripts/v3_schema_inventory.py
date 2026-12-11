"""Inventory the vocabulary and fields of archived V3 and liveData play-by-play (#191, #133).

Schema discovery is kept apart from reconstruction validation, per the 2026-11-28
maintainer direction. For each archive the script reports:

- its columns;
- every (actionType, subType) pair, with row, primary-row and game counts;
- for V3, how the frozen vocabulary (``v3-live-events-3``) would code each primary
  pair: exact, rule, shot fallback, description fallback or unmapped;
- for each actionType, the share of rows whose actor and secondary-player fields are filled.

It rebuilds nothing and reads no box score, reconstruction output, model output or EPM. Its
outputs are vocabulary and field-presence counts, which are recorded as exposure.

    python scripts/v3_schema_inventory.py OUT.json ARCHIVE [ARCHIVE ...]
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from bil.data.pilot_inputs import archive_rows, nba_game_id
from bil.data.pilot_sources import sha256_file
from bil.data.pilot_v3_events import (
    ACTION_TYPES,
    PRE2020_CUTOFF_START_YEAR,
    PRE2020_RULE_TYPES,
    RULE_TYPES,
    SHOT_TYPES,
    fallback_code,
)

KIND = re.compile(r"^(nbastatsv3|cdnnba)(_po)?_(\d{4})\.tar\.xz$")
EMPTY = {"", "0", "NA", "None", "nan", "[]"}


def _vocabulary(pair: tuple[str, str], text: str, season_start_year: int) -> str:
    if pair in ACTION_TYPES:
        return "exact"
    if pair in RULE_TYPES:
        return "rule"
    if pair in PRE2020_RULE_TYPES and season_start_year < PRE2020_CUTOFF_START_YEAR:
        return "rule"
    if pair[0] in SHOT_TYPES:
        return "shot_fallback"
    if fallback_code(*pair, text) is not None:
        return "description_fallback"
    return "unmapped"


def inventory(path: Path) -> dict[str, Any]:
    match = KIND.match(path.name)
    if match is None:
        raise SystemExit(f"not a V3 or liveData archive name: {path.name}")
    source, playoffs, year = match[1], bool(match[2]), int(match[3])
    columns: list[str] = []
    pairs: Counter[tuple[str, str]] = Counter()
    games: dict[tuple[str, str], set[str]] = defaultdict(set)
    filled: dict[str, Counter[str]] = defaultdict(Counter)
    type_rows: Counter[str] = Counter()
    # V3 primary: the first typed action of each (game, actionNumber), as rebuild_game takes it.
    primary: dict[tuple[str, str], tuple[float, tuple[str, str], str]] = {}
    all_games: set[str] = set()
    for row in archive_rows(path):
        if not columns:
            columns = list(row)
        game = nba_game_id(row["gameId"])
        all_games.add(game)
        pair = ((row.get("actionType") or "").strip(), (row.get("subType") or "").strip())
        pairs[pair] += 1
        games[pair].add(game)
        type_rows[pair[0]] += 1
        for column, value in row.items():
            if (value or "").strip() not in EMPTY:
                filled[pair[0]][column] += 1
        if source == "nbastatsv3" and pair[0]:
            key = (game, str(int(float(row["actionNumber"]))))
            order = float(row.get("actionId") or 0)
            if key not in primary or order < primary[key][0]:
                primary[key] = (order, pair, row.get("description") or "")
    # Groups whose rows are all untyped (rebuild_game raises v3_action_without_type) are counted.
    numbered = (
        {
            (nba_game_id(row["gameId"]), str(int(float(row["actionNumber"]))))
            for row in archive_rows(path)
        }
        if source == "nbastatsv3"
        else set()
    )
    primary_pairs: Counter[tuple[str, str]] = Counter()
    coding: dict[tuple[str, str], Counter[str]] = defaultdict(Counter)
    primary_games: dict[tuple[str, str], set[str]] = defaultdict(set)
    for (game, _number), (_order, pair, text) in primary.items():
        primary_pairs[pair] += 1
        coding[pair][_vocabulary(pair, text, year)] += 1
        primary_games[pair].add(game)
    return {
        "archive": path.name,
        "sha256": sha256_file(path),
        "source": source,
        "season_start_year": year,
        "playoffs": playoffs,
        "games": len(all_games),
        "rows": sum(pairs.values()),
        "columns": columns,
        **({"untyped_groups": len(numbered - set(primary))} if source == "nbastatsv3" else {}),
        "pairs": [
            {
                "action_type": pair[0],
                "sub_type": pair[1],
                "rows": count,
                "games": len(games[pair]),
                **(
                    {
                        "primary_rows": primary_pairs.get(pair, 0),
                        "primary_games": len(primary_games.get(pair, ())),
                        "coding": dict(coding.get(pair, {})),
                    }
                    if source == "nbastatsv3"
                    else {}
                ),
            }
            for pair, count in sorted(pairs.items(), key=lambda item: (-item[1], item[0]))
        ],
        "field_fill": {
            kind: {
                column: round(filled[kind][column] / type_rows[kind], 6)
                for column in columns
                if filled[kind][column]
            }
            for kind in sorted(type_rows)
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("archives", nargs="+", type=Path)
    args = parser.parse_args()
    if args.output.exists():
        raise SystemExit(f"refusing to replace {args.output}")
    results = [inventory(path) for path in args.archives]
    args.output.write_text(json.dumps(results, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    for item in results:
        unmapped = sum(p["coding"].get("unmapped", 0) for p in item["pairs"] if "coding" in p)
        print(item["archive"], item["games"], item["rows"], f"unmapped_primary={unmapped}")


if __name__ == "__main__":
    main()
