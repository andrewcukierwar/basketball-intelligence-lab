"""Crosswalk from native NBA endpoint JSON to the archive rows the ``v3r4`` adapter reads (#214).

This is a feasibility rehearsal, not a capture job and not a build input. It converts native
responses into the CSV-row form of the pinned Shufinskiy archives and compares them, field by
field, with those archives on **exposed** games only. It makes no network request.

- **V3 actions.** ``stats.nba.com/stats/playbyplayv3`` ``game.actions`` become ``nbastatsv3`` rows.
- **liveData actions.** ``cdn.nba.com/static/json/liveData/playbyplay`` ``game.actions`` become
  ``cdnnba`` rows. List values are joined with ``", "`` and booleans written ``TRUE``/``FALSE``,
  the forms the archive uses (Inferred from the archive's values).
- **Box.** ``boxscoretraditionalv3`` players become the fields the build reads from the
  player game logs.
- **Shots.** The shot fields the build reads (``SHOT_FIELDS``) are compared with the V3 legacy
  shot coordinates, to show whether a V3 capture could stand in for ``shotchartdetail``.

Native bytes come either from the endpoint or from a Bill Mill raw bundle
(``{"playbyplay": ..., "boxscore": ...}``, gzip), which keeps the native responses.

    python scripts/direct_capture_crosswalk.py rehearse --v3-archive A --player-logs P \
        --out REPORT.json BUNDLE [BUNDLE ...]
    python scripts/direct_capture_crosswalk.py shots --v3-archive A --shot-archive S --out R.json
"""

from __future__ import annotations

import argparse
import gzip
import json
import math
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

from bil.data.pilot_inputs import SHOT_FIELDS, archive_rows, nba_game_id
from bil.data.pilot_v3_events import LIVE_FIELDS, V3_FIELDS

# Column order of the pinned archives (2025–26 headers).
V3_ARCHIVE_COLUMNS = (
    "actionNumber",
    "clock",
    "period",
    "teamId",
    "teamTricode",
    "personId",
    "playerName",
    "playerNameI",
    "xLegacy",
    "yLegacy",
    "shotDistance",
    "shotResult",
    "isFieldGoal",
    "scoreHome",
    "scoreAway",
    "pointsTotal",
    "location",
    "description",
    "actionType",
    "subType",
    "videoAvailable",
    "shotValue",
    "actionId",
    "gameId",
)
LIVE_ARCHIVE_COLUMNS = (
    "actionNumber",
    "clock",
    "timeActual",
    "period",
    "periodType",
    "actionType",
    "subType",
    "qualifiers",
    "personId",
    "x",
    "y",
    "possession",
    "scoreHome",
    "scoreAway",
    "edited",
    "orderNumber",
    "isTargetScoreLastPeriod",
    "xLegacy",
    "yLegacy",
    "isFieldGoal",
    "side",
    "description",
    "personIdsFilter",
    "teamId",
    "teamTricode",
    "descriptor",
    "jumpBallRecoveredName",
    "jumpBallRecoverdPersonId",
    "playerName",
    "playerNameI",
    "jumpBallWonPlayerName",
    "jumpBallWonPersonId",
    "jumpBallLostPlayerName",
    "jumpBallLostPersonId",
    "area",
    "areaDetail",
    "shotDistance",
    "shotResult",
    "shotActionNumber",
    "reboundTotal",
    "reboundDefensiveTotal",
    "reboundOffensiveTotal",
    "pointsTotal",
    "assistPlayerNameInitial",
    "assistPersonId",
    "assistTotal",
    "officialId",
    "foulPersonalTotal",
    "foulTechnicalTotal",
    "foulDrawnPlayerName",
    "foulDrawnPersonId",
    "turnoverTotal",
    "stealPlayerName",
    "stealPersonId",
    "blockPlayerName",
    "blockPersonId",
    "gameId",
)
# Shot fields the build reads, and the V3 action fields that would carry them.
SHOT_FROM_V3 = {
    "TEAM_ID": "teamId",
    "GAME_EVENT_ID": "actionNumber",
    "LOC_X": "xLegacy",
    "LOC_Y": "yLegacy",
    "SHOT_DISTANCE": "shotDistance",
}
# Box-log fields the build reads (``pilot_inputs.box_scores``), and their native source.
TEAM_BOX_FIELDS = ("game_id", "game_date", "team_id", "opp_team_id", "home", "pts")
PLAYER_BOX_FIELDS = ("game_id", "player_id", "team_id", "min", "plus_minus", "ftm", "fta")
BOXSCORE_V3_SOURCES = {
    "game_id": "gameId",
    "team_id": "homeTeamId / awayTeamId",
    "opp_team_id": "homeTeamId / awayTeamId",
    "home": "homeTeam / awayTeam",
    "pts": "statistics.points",
    "player_id": "players[].personId",
    "min": "players[].statistics.minutes (MM:SS)",
    "plus_minus": "players[].statistics.plusMinusPoints",
    "ftm": "players[].statistics.freeThrowsMade",
    "fta": "players[].statistics.freeThrowsAttempted",
}


def archive_game_id(game_id: object) -> str:
    """The archive writes game IDs as integers, without the leading zeros."""
    return str(int(str(game_id)))


def text(value: object) -> str:
    """One JSON value in the archive's CSV form."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, list):
        return ", ".join(text(item) for item in value)
    return str(value)


def _rows(payload: Mapping[str, Any], columns: Sequence[str]) -> list[dict[str, str]]:
    game = payload["game"]
    game_id = archive_game_id(game["gameId"])
    return [
        {column: game_id if column == "gameId" else text(action.get(column)) for column in columns}
        for action in game["actions"]
    ]


def v3_rows(payload: Mapping[str, Any]) -> list[dict[str, str]]:
    """``playbyplayv3`` actions as ``nbastatsv3`` archive rows."""
    return _rows(payload, V3_ARCHIVE_COLUMNS)


def live_rows(payload: Mapping[str, Any]) -> list[dict[str, str]]:
    """liveData play-by-play actions as ``cdnnba`` archive rows."""
    return _rows(payload, LIVE_ARCHIVE_COLUMNS)


def minutes(value: str) -> float:
    """``MM:SS`` box minutes as decimal minutes; an empty value is zero."""
    if not value:
        return 0.0
    whole, _, seconds = value.partition(":")
    return int(whole) + (int(seconds) if seconds else 0) / 60


def player_box(payload: Mapping[str, Any]) -> dict[int, dict[str, float | int]]:
    """``boxscoretraditionalv3`` players with the fields the build reads."""
    box = payload["boxScoreTraditional"]
    players: dict[int, dict[str, float | int]] = {}
    for side in ("homeTeam", "awayTeam"):
        team = box[side]
        for player in team["players"]:
            stats = player["statistics"]
            players[int(player["personId"])] = {
                "team_id": int(team["teamId"]),
                "min": minutes(stats["minutes"]),
                "plus_minus": float(stats["plusMinusPoints"]),
                "ftm": int(stats["freeThrowsMade"]),
                "fta": int(stats["freeThrowsAttempted"]),
                "pts": int(stats["points"]),
            }
    return players


def same(left: str, right: str) -> bool:
    """Equal as text, or as numbers to within rounding of the archive's writer."""
    if left == right:
        return True
    try:
        a, b = float(left), float(right)
    except ValueError:
        return False
    return abs(a - b) <= 1e-9 * max(1.0, abs(a), abs(b))


def _keyed(
    rows: Sequence[Mapping[str, str]], key: str
) -> tuple[dict[tuple[str, str], Mapping[str, str]], int]:
    keyed: dict[tuple[str, str], Mapping[str, str]] = {}
    duplicates = 0
    for row in rows:
        k = (row["gameId"], row[key])
        duplicates += k in keyed
        keyed.setdefault(k, row)
    return keyed, duplicates


def compare_rows(
    direct: Iterable[Mapping[str, str]],
    archived: Iterable[Mapping[str, str]],
    columns: Sequence[str],
    key: str = "actionId",
) -> dict[str, Any]:
    """Field-by-field agreement of two row sets.

    Rows are matched on ``(gameId, key)``. V3 reuses ``actionNumber`` for paired actions, such
    as a turnover and its steal, so V3 rows are keyed on ``actionId``, which is unique within
    a game. Any repeated key is counted, not overwritten. The ordered row lists are also
    compared whole. Exact text equality is reported apart from numeric equality (``same``).
    """
    left_rows, right_rows = list(direct), list(archived)
    left, left_repeats = _keyed(left_rows, key)
    right, right_repeats = _keyed(right_rows, key)
    shared = left.keys() & right.keys()
    numeric: Counter[str] = Counter()
    textual: Counter[str] = Counter()
    for k in shared:
        for column in columns:
            a, b = left[k].get(column, ""), right[k].get(column, "")
            textual[column] += a != b
            numeric[column] += not same(a, b)

    def project(rows: list[Mapping[str, str]]) -> list[tuple[str, ...]]:
        # Games in a stable order; each game's rows keep their source order.
        ordered = sorted(rows, key=lambda row: row["gameId"])
        return [tuple(row.get(c, "") for c in columns) for row in ordered]

    return {
        "key": key,
        "direct_rows": len(left_rows),
        "archive_rows": len(right_rows),
        "repeated_keys_direct": left_repeats,
        "repeated_keys_archive": right_repeats,
        "matched_rows": len(shared),
        "only_direct": len(left.keys() - right.keys()),
        "only_archive": len(right.keys() - left.keys()),
        "rows_identical_text": sum(
            all(left[k].get(c, "") == right[k].get(c, "") for c in columns) for k in shared
        ),
        "rows_identical_numeric": sum(
            all(same(left[k].get(c, ""), right[k].get(c, "")) for c in columns) for k in shared
        ),
        "ordered_lists_identical_text": project(left_rows) == project(right_rows),
        "column_text_differences": {c: n for c, n in sorted(textual.items()) if n},
        "column_mismatches": {c: n for c, n in sorted(numeric.items()) if n},
    }


def adapter_field_gaps(available: Mapping[str, Iterable[str]]) -> dict[str, list[str]]:
    """Fields the adapter and build read that a set of native payloads does not supply.

    ``available`` maps ``v3``, ``live``, ``shot``, ``team_box`` and ``player_box`` to the
    field names a route supplies for that input.
    """
    needed = {
        "v3": V3_FIELDS,
        "live": LIVE_FIELDS,
        "shot": ("GAME_ID", "TEAM_ID", *SHOT_FIELDS),
        "team_box": TEAM_BOX_FIELDS,
        "player_box": PLAYER_BOX_FIELDS,
    }
    return {
        name: [field for field in fields if field not in set(available.get(name, ()))]
        for name, fields in needed.items()
    }


def load_bundle(path: Path) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """The play-by-play and box responses in a Bill Mill bundle or a raw endpoint response."""
    raw = path.read_bytes()
    data = json.loads(gzip.decompress(raw) if raw[:2] == b"\x1f\x8b" else raw)
    if "playbyplay" in data or "boxscore" in data:
        return data.get("playbyplay"), data.get("boxscore")
    if "boxScoreTraditional" in data:
        return None, data
    return data, None


def rehearse(bundles: Sequence[Path], v3_archive: Path, player_logs: Path | None) -> dict[str, Any]:
    """Compare native V3 and box responses for exposed games with the pinned archive rows."""
    direct: list[dict[str, str]] = []
    boxes: dict[str, dict[int, dict[str, float | int]]] = {}
    for path in bundles:
        pbp, box = load_bundle(path)
        if pbp is not None:
            direct.extend(v3_rows(pbp))
        if box is not None:
            boxes[nba_game_id(str(box["boxScoreTraditional"]["gameId"]))] = player_box(box)
    games = {row["gameId"] for row in direct}
    archived = [
        {c: row.get(c, "") for c in V3_ARCHIVE_COLUMNS}
        for row in archive_rows(v3_archive)
        if row["gameId"] in games
    ]
    report: dict[str, Any] = {
        "games": sorted(games),
        "v3": compare_rows(direct, archived, V3_ARCHIVE_COLUMNS),
    }
    if player_logs is not None and boxes:
        report["player_box"] = compare_player_box(boxes, player_logs)
    return report


def compare_player_box(
    boxes: Mapping[str, Mapping[int, Mapping[str, float | int]]], player_logs: Path
) -> dict[str, Any]:
    import duckdb

    with duckdb.connect() as connection:
        rows = connection.execute(
            "select game_id, player_id, team_id, min, plus_minus, ftm, fta, pts "
            "from read_parquet(?) where game_id in (select unnest(?))",
            [str(player_logs), sorted(boxes)],
        ).fetchall()
    logs = {(str(r[0]), int(r[1])): r[2:] for r in rows}
    # The box lists players who did not play, with empty minutes. The logs list appearances.
    played = {
        (game, person): stats
        for game, players in boxes.items()
        for person, stats in players.items()
        if stats["min"] > 0
    }
    shared = played.keys() & logs.keys()
    diffs: Counter[str] = Counter()
    max_minute_gap_s = 0.0
    for k in shared:
        team, mins, plus_minus, ftm, fta, pts = logs[k]
        box = played[k]
        gap = abs(float(box["min"]) - float(mins)) * 60
        max_minute_gap_s = max(max_minute_gap_s, gap)
        for name, value in (
            ("team_id", team),
            ("plus_minus", plus_minus),
            ("ftm", ftm),
            ("fta", fta),
            ("pts", pts),
        ):
            if float(box[name]) != float(value):
                diffs[name] += 1
        if gap >= 1:
            diffs["min_at_least_1s"] += 1
    return {
        "box_appearances": len(played),
        "log_appearances": len(logs),
        "matched": len(shared),
        "only_box": len(played.keys() - logs.keys()),
        "only_logs": len(logs.keys() - played.keys()),
        "field_mismatches": dict(sorted(diffs.items())),
        "max_minute_gap_s": round(max_minute_gap_s, 3),
    }


def derived_distance(loc_x: int, loc_y: int) -> int:
    """Whole feet from legacy court coordinates in tenths of a foot (Inferred rule)."""
    return math.isqrt(loc_x * loc_x + loc_y * loc_y) // 10


def compare_shots(v3_archive: Path, shot_archive: Path) -> dict[str, Any]:
    """Whether V3 legacy shot fields reproduce every shot field the build reads.

    Rows are matched on game and event number. A repeated key is counted and only its first
    row is compared, so no row silently replaces another.
    """
    v3: dict[tuple[str, str], tuple[str, ...]] = {}
    shots: dict[tuple[str, str], tuple[str, ...]] = {}
    repeats = Counter[str]()
    for row in archive_rows(v3_archive):
        if row["isFieldGoal"] == "1":
            k = (row["gameId"], row["actionNumber"])
            repeats["v3"] += k in v3
            v3.setdefault(k, tuple(row[SHOT_FROM_V3[f]] for f in SHOT_FROM_V3))
    for row in archive_rows(shot_archive):
        k = (row["GAME_ID"].lstrip("0"), row["GAME_EVENT_ID"])
        repeats["shot"] += k in shots
        shots.setdefault(k, tuple(row[f] for f in SHOT_FROM_V3))
    shared = v3.keys() & shots.keys()
    mismatches: Counter[str] = Counter()
    for k in shared:
        for name, a, b in zip(SHOT_FROM_V3, v3[k], shots[k], strict=True):
            if not same(a, b):
                mismatches[name] += 1
    # SHOT_DISTANCE as whole feet of the legacy coordinates, which are in tenths of a foot.
    floor_distance = sum(
        derived_distance(int(shots[k][2]), int(shots[k][3])) == int(shots[k][4]) for k in shared
    )
    return {
        "repeated_keys_v3": repeats["v3"],
        "repeated_keys_shot": repeats["shot"],
        "shot_distance_equals_floor_of_legacy_hypot": floor_distance,
        "v3_field_goals": len(v3),
        "shot_rows": len(shots),
        "matched": len(shared),
        "only_v3": len(v3.keys() - shots.keys()),
        "only_shot": len(shots.keys() - v3.keys()),
        "games_only_v3": len({g for g, _ in v3.keys() - shots.keys()}),
        "games_only_shot": len({g for g, _ in shots.keys() - v3.keys()}),
        "field_mismatches": dict(sorted(mismatches.items())),
    }


def _instant(value: str) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


LAG_BOUNDS_H = (1, 6, 24, 72, 168)


def edit_lags(rows: Iterable[Mapping[str, str]]) -> dict[str, Any]:
    """How long after each game's last action liveData still edited it.

    For every game, the lag is the latest ``edited`` instant minus the latest ``timeActual``
    instant, in hours. Edits made after the archive captured the game are not visible, so
    these are lower bounds on the correction window.
    """
    last_action: dict[str, datetime] = {}
    last_edit: dict[str, datetime] = {}
    for row in rows:
        game = row["gameId"]
        for target, value in ((last_action, row["timeActual"]), (last_edit, row["edited"])):
            when = _instant(value)
            if when is not None and (game not in target or when > target[game]):
                target[game] = when
    lags = sorted(
        (last_edit[g] - last_action[g]).total_seconds() / 3600
        for g in last_action.keys() & last_edit.keys()
    )
    if not lags:
        return {"games": 0}
    return {
        "games": len(lags),
        "median_h": round(lags[len(lags) // 2], 3),
        "p90_h": round(lags[int(0.9 * (len(lags) - 1))], 3),
        "max_h": round(lags[-1], 3),
        "games_with_lag_over_h": {str(b): sum(lag > b for lag in lags) for b in LAG_BOUNDS_H},
    }


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    one = sub.add_parser("rehearse")
    one.add_argument("bundles", nargs="+", type=Path)
    one.add_argument("--v3-archive", type=Path, required=True)
    one.add_argument("--player-logs", type=Path)
    one.add_argument("--out", type=Path, required=True)
    two = sub.add_parser("shots")
    two.add_argument("--v3-archive", type=Path, required=True)
    two.add_argument("--shot-archive", type=Path, required=True)
    two.add_argument("--out", type=Path, required=True)
    three = sub.add_parser("finality")
    three.add_argument("--live-archive", type=Path, required=True)
    three.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.command == "rehearse":
        report = rehearse(args.bundles, args.v3_archive, args.player_logs)
    elif args.command == "shots":
        report = compare_shots(args.v3_archive, args.shot_archive)
    else:
        report = edit_lags(archive_rows(args.live_archive))
    args.out.write_text(json.dumps(report, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(report, sort_keys=True))


if __name__ == "__main__":
    main()
