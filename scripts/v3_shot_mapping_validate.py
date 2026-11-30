"""Validate the V3 shot mapping against the pinned ``shotdetail`` archives (#254).

Reads only the pinned Shufinskiy archives of the exposed seasons 2023–24 to 2025–26 from a local
snapshot directory, verifies their digests against ``pilot_sources``, and makes no network
request. The report is deterministic: it holds counts and row identifiers, no timestamp or path.

    python scripts/v3_shot_mapping_validate.py --raw-root DATA/raw --out counts.json
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from bil.data import pilot_sources
from bil.data.pilot_inputs import archive_rows, nba_game_id, shot_rows
from bil.data.v3_shot_mapping import is_sentinel, map_shots, shot_distance

# Season start year -> (raw directory under the data root, whether it is a conditional season).
SEASON_DIRECTORIES = {
    2023: "2023-24/issue-52-v1",
    2024: "2024-25/issue-52-v1",
    2025: "2025-26/issue-133-r3-v1",
}
SEASON_TYPES = {"regular": "", "playoffs": "_po"}
FIELDS = ("TEAM_ID", "LOC_X", "LOC_Y", "SHOT_DISTANCE")
FEET = re.compile(r"(\d+)' ")
Key = tuple[str, int]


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
    by_key = {
        (nba_game_id(r["gameId"]), int(r["actionNumber"])): r
        for r in actions
        if r["isFieldGoal"] == "1"
    }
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
    for key in sorted(shared):
        _, x, y, distance = mapped[key]
        mine = {"TEAM_ID": teams[key], "LOC_X": x, "LOC_Y": y, "SHOT_DISTANCE": distance}
        theirs = shots[key]
        bad = [f for f in FIELDS if mine[f] != theirs[f]]
        agree.update(f for f in FIELDS if f not in bad)
        agree["all_fields"] += not bad
        if not bad:
            continue
        description = by_key[key]["description"]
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
    chart_equal = _chart_equal(map_shots(actions), shot_rows(shot_archive))
    return {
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


def run(raw_root: Path) -> dict[str, Any]:
    report: dict[str, Any] = {"seasons": {}, "pins_verified": {}}
    for year, directory in SEASON_DIRECTORIES.items():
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
    report["totals"] = dict(totals)
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw-root", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    report = run(args.raw_root)
    args.out.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
