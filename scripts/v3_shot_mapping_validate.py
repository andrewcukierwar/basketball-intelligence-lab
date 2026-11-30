"""Validate the V3 shot mapping against the pinned ``shotdetail`` archives (#254).

Reads only the pinned Shufinskiy archives of the seasons named with ``--season``, from a local
snapshot directory, verifies their digests against ``pilot_sources``, and makes no network
request. The report holds counts, row identifiers, the code commit and the registered threshold
verdict per season type. For fixed inputs and commit it is byte identical.

    python scripts/v3_shot_mapping_validate.py --raw-root DATA/raw --out counts.json \
        --season 2023=2023-24/issue-52-v1 --season 2024=2024-25/issue-52-v1
"""

from __future__ import annotations

import argparse
import json
import math
import re
import subprocess
from collections import Counter
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from bil.data import pilot_sources
from bil.data.pilot_inputs import archive_rows, nba_game_id, shot_rows
from bil.data.v3_shot_mapping import is_sentinel, is_shot, map_shots, shot_distance

SEASON_TYPES = {"regular": "", "playoffs": "_po"}
FIELDS = ("TEAM_ID", "LOC_X", "LOC_Y", "SHOT_DISTANCE")
FEET = re.compile(r"(\d+)' ")
Key = tuple[str, int]

# Registered acceptance threshold (docs/research/v3-shot-mapping.md §3). Any failure means the
# mapping is not adopted for that season type; re-evaluation needs a new registration.
MIN_KEY_COVERAGE = 0.9995
MAX_FIELD_DISAGREEMENT = 0.0005
MAX_GAME_DISCREPANCIES = 5

# pbpstats 1.3.11 constants (pbpstats/__init__.py) and rules (resources/enhanced_pbp/field_goal.py).
AT_RIM_CUTOFF = 4
SHORT_MID_RANGE_CUTOFF = 14
HEAVE_DISTANCE_CUTOFF = 40
CORNER_3_MAX_Y = 87


def pbpstats_shot_type(loc_x: int, loc_y: int, shot_value: int) -> str:
    """The shot type pbpstats derives from coordinates, as ``FieldGoal.shot_type``."""
    if shot_value == 3:
        return "Corner3" if loc_y <= CORNER_3_MAX_Y else "Arc3"
    distance = round(math.hypot(loc_x, loc_y) / 10, 1)
    if distance < AT_RIM_CUTOFF:
        return "AtRim"
    return "ShortMidRange" if distance < SHORT_MID_RANGE_CUTOFF else "LongMidRange"


def pbpstats_heave_distance(loc_x: int, loc_y: int) -> bool:
    """Whether the distance alone exceeds pbpstats' heave cutoff (the clock test is separate)."""
    return round(math.hypot(loc_x, loc_y) / 10, 1) > HEAVE_DISTANCE_CUTOFF


def verify_pins(directory: Path, year: int) -> dict[str, str]:
    """Digests of the four archives, each checked against its ``pilot_sources`` pin."""
    pins = pilot_sources._pins(year, year in pilot_sources.CONDITIONAL_YEARS)
    digests: dict[str, str] = {}
    for name in ("nbastatsv3", "nbastatsv3_po", "shotdetail", "shotdetail_po"):
        path = directory / f"{name}_{year}.tar.xz"
        digest = pilot_sources.sha256_file(path)
        expected, size = pins[name]
        if digest != expected or path.stat().st_size != size:
            raise ValueError(f"{path.name} does not match its pin")
        digests[path.name] = digest
    return digests


def classify(v3: tuple[int, int], shot: tuple[int, int]) -> str:
    """Which side holds the no-location placeholder when two coordinate pairs differ."""
    if v3 == shot:
        return "team_id_only"
    a, b = is_sentinel(*v3), is_sentinel(*shot)
    if a and b:
        return "both_placeholder"
    if a:
        return "v3_placeholder"
    if b:
        return "shotdetail_placeholder"
    return "both_located"


def compare(v3_archive: Path, shot_archive: Path) -> dict[str, Any]:
    """Field-level agreement of the mapped V3 shots with one ``shotdetail`` archive."""
    actions = list(archive_rows(v3_archive))
    # V3 rows can share an action number (a block shares its shot's), so only field goals key.
    by_key = {(nba_game_id(r["gameId"]), int(r["actionNumber"])): r for r in actions if is_shot(r)}
    same_number: dict[Key, list[dict[str, str]]] = {}
    for r in actions:
        same_number.setdefault((nba_game_id(r["gameId"]), int(r["actionNumber"])), []).append(r)
    mapped: dict[Key, tuple[int, ...]] = {}
    teams: dict[Key, int] = {}
    for game, per_team in map_shots(actions).items():
        for team, rows in per_team.items():
            for row in rows:
                mapped[game, row[0]] = row
                teams[game, row[0]] = team
    shots: dict[Key, dict[str, int]] = {}
    repeated = 0
    rule_exact = 0
    shot_total = 0
    for row in archive_rows(shot_archive):
        key = nba_game_id(row["GAME_ID"]), int(row["GAME_EVENT_ID"])
        values = {f: int(row[f]) for f in FIELDS}
        shot_total += 1
        rule_exact += shot_distance(values["LOC_X"], values["LOC_Y"]) == values["SHOT_DISTANCE"]
        repeated += key in shots
        shots.setdefault(key, values)
    shared = mapped.keys() & shots.keys()
    agree: Counter[str] = Counter()
    disagreements: list[dict[str, Any]] = []
    per_game: Counter[str] = Counter()
    for key in sorted(shared):
        _, x, y, distance = mapped[key]
        mine = {"TEAM_ID": teams[key], "LOC_X": x, "LOC_Y": y, "SHOT_DISTANCE": distance}
        theirs = shots[key]
        bad = [f for f in FIELDS if mine[f] != theirs[f]]
        agree.update(f for f in FIELDS if f not in bad)
        agree["all_fields"] += not bad
        if not bad:
            continue
        per_game[key[0]] += 1
        description = by_key[key]["description"]
        # The 2023–24 archive has no shotValue column, so a three is read from the description.
        value = 3 if "3PT" in description else 2
        mine_type = pbpstats_shot_type(x, y, value)
        theirs_type = pbpstats_shot_type(theirs["LOC_X"], theirs["LOC_Y"], value)
        feet = FEET.search(description)
        entry: dict[str, Any] = {
            "game_id": key[0],
            "game_event_id": key[1],
            "fields": bad,
            "v3": [x, y, distance],
            "shotdetail": [theirs["LOC_X"], theirs["LOC_Y"], theirs["SHOT_DISTANCE"]],
            "category": classify((x, y), (theirs["LOC_X"], theirs["LOC_Y"])),
            "description": description,
            "v3_shot_distance_field": int(by_key[key]["shotDistance"]),
            "pbpstats_shot_type": [mine_type, theirs_type],
            "pbpstats_shot_type_flips": mine_type != theirs_type,
            "pbpstats_heave_distance": [
                pbpstats_heave_distance(x, y),
                pbpstats_heave_distance(theirs["LOC_X"], theirs["LOC_Y"]),
            ],
        }
        if feet:
            entry["description_feet"] = int(feet.group(1))
        disagreements.append(entry)

    def unmatched(keys: set[Key]) -> list[dict[str, Any]]:
        return [
            {
                "game_id": g,
                "game_event_id": e,
                "v3_actions_with_this_number": [
                    [r["actionType"], r["isFieldGoal"], r["description"]]
                    for r in same_number.get((g, e), [])
                ],
            }
            for g, e in sorted(keys)
        ]

    only_v3 = mapped.keys() - shots.keys()
    only_shot = shots.keys() - mapped.keys()
    for game, _ in only_v3 | only_shot:
        per_game[game] += 1
    chart_equal = _chart_equal(map_shots(actions), shot_rows(shot_archive))
    result = {
        "max_game_discrepancies": max(per_game.values(), default=0),
        "v3_field_goals": len(mapped),
        "shot_rows": shot_total,
        "matched": len(shared),
        "only_v3": len(only_v3),
        "only_shot": len(only_shot),
        "repeated_shot_keys": repeated,
        "games_in_shot": len({g for g, _ in shots}),
        "games_only_v3": len({g for g, _ in only_v3}),
        "games_only_shot": len({g for g, _ in only_shot}),
        "field_agreement": {f: agree[f] for f in (*FIELDS, "all_fields")},
        "field_disagreement": {f: len(shared) - agree[f] for f in (*FIELDS, "all_fields")},
        "placeholder_coordinates": {
            "v3_matched": sum(is_sentinel(*mapped[k][1:3]) for k in shared),
            "shotdetail_matched": sum(
                is_sentinel(shots[k]["LOC_X"], shots[k]["LOC_Y"]) for k in shared
            ),
            "identical_placeholder_in_both": sum(
                is_sentinel(*mapped[k][1:3])
                and mapped[k][1:3] == (shots[k]["LOC_X"], shots[k]["LOC_Y"])
                for k in shared
            ),
        },
        "distance_rule_exact_on_shot_rows": rule_exact,
        "v3_shot_distance_field_differs_from_shotdetail": sum(
            int(by_key[k]["shotDistance"]) != shots[k]["SHOT_DISTANCE"] for k in shared
        ),
        "adapter_chart_games_equal": chart_equal["games_equal"],
        "adapter_chart_games": chart_equal["games"],
        "disagreements": disagreements,
        "unmatched_v3": unmatched(only_v3),
        "unmatched_shot": unmatched(only_shot),
    }
    result["threshold"] = check_threshold(result)
    return result


def check_threshold(result: Mapping[str, Any]) -> dict[str, Any]:
    """The registered acceptance threshold, computed mechanically for one season type.

    ``adopt_allowed`` is true only when every condition holds. A failure means the mapping is not
    adopted for that season type, and any re-evaluation needs a new registration. A V3 archive
    that repeats a game and event aborts ``compare`` with an error, which is also a failure.
    """
    matched = result["matched"]
    both_located = sum(1 for d in result["disagreements"] if d["category"] == "both_located")
    conditions = {
        "1_key_coverage": bool(
            result["shot_rows"]
            and result["v3_field_goals"]
            and matched / result["shot_rows"] >= MIN_KEY_COVERAGE
            and matched / result["v3_field_goals"] >= MIN_KEY_COVERAGE
        ),
        "2_field_agreement": bool(
            matched
            and result["field_disagreement"]["all_fields"] / matched <= MAX_FIELD_DISAGREEMENT
        ),
        "3_team_and_distance_rule": bool(
            result["field_disagreement"]["TEAM_ID"] == 0
            and result["distance_rule_exact_on_shot_rows"] == result["shot_rows"]
        ),
        "4_no_repeated_shot_keys": result["repeated_shot_keys"] == 0,
        "5_no_concentrated_failure": result["max_game_discrepancies"] <= MAX_GAME_DISCREPANCIES,
        "6_no_unexplained_both_located_rows": both_located == 0,
    }
    return {"conditions": conditions, "adopt_allowed": all(conditions.values())}


def _chart_equal(
    mine: Mapping[str, Mapping[int, list[tuple[int, ...]]]],
    theirs: Mapping[str, Mapping[int, list[tuple[int, ...]]]],
) -> dict[str, int]:
    """Games whose per-team shot lists match as sorted lists (list order is not compared)."""
    games = mine.keys() | theirs.keys()
    equal = 0
    for game in games:
        a, b = mine.get(game, {}), theirs.get(game, {})
        equal += a.keys() == b.keys() and all(sorted(a[t]) == sorted(b[t]) for t in a)
    return {"games": len(games), "games_equal": equal}


def code_commit() -> dict[str, Any]:
    """The checked-out commit and whether tracked files are modified."""
    root = Path(__file__).resolve().parents[1]
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True, check=True
    ).stdout.strip()
    dirty = subprocess.run(
        ["git", "status", "--porcelain", "--untracked-files=no"],
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    return {"commit": head, "tracked_files_modified": bool(dirty)}


def run(raw_root: Path, seasons: Mapping[int, str], commit: Mapping[str, Any]) -> dict[str, Any]:
    report: dict[str, Any] = {"code": dict(commit), "seasons": {}, "pins_verified": {}}
    for year, directory in sorted(seasons.items()):
        folder = raw_root / directory
        report["pins_verified"][str(year)] = verify_pins(folder, year)
        for label, suffix in SEASON_TYPES.items():
            report["seasons"][f"{year}-{label}"] = compare(
                folder / f"nbastatsv3{suffix}_{year}.tar.xz",
                folder / f"shotdetail{suffix}_{year}.tar.xz",
            )
    totals: Counter[str] = Counter()
    for result in report["seasons"].values():
        for k in ("v3_field_goals", "shot_rows", "matched", "only_v3", "only_shot"):
            totals[k] += result[k]
        totals["disagreeing_rows"] += result["field_disagreement"]["all_fields"]
        totals["coordinate_disagreeing_rows"] += sum(
            1 for d in result["disagreements"] if "LOC_X" in d["fields"] or "LOC_Y" in d["fields"]
        )
        totals["pbpstats_shot_type_flips"] += sum(
            d["pbpstats_shot_type_flips"] for d in result["disagreements"]
        )
    report["totals"] = dict(totals)
    return report


def parse_seasons(values: list[str]) -> dict[int, str]:
    """``YEAR=DIRECTORY`` pairs, the directory being relative to the raw root."""
    seasons: dict[int, str] = {}
    for value in values:
        year, _, directory = value.partition("=")
        if not year.isdecimal() or not directory:
            raise ValueError(f"Expected YEAR=DIRECTORY, got {value!r}")
        seasons[int(year)] = directory
    return seasons


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw-root", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--season", action="append", required=True, metavar="YEAR=DIRECTORY")
    args = parser.parse_args()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    report = run(args.raw_root, parse_seasons(args.season), code_commit())
    args.out.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
