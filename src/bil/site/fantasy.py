"""The fantasy page: rest-of-season and daily box scores, and who gains from new absences (#799)."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from bil.data.espn_box_crosswalk import ESPN_TO_NBA_TRICODE
from bil.site import scenario
from bil.site.source import Edition
from bil.site.source import rows as read

Rows = list[dict[str, Any]]
ROTATION = 12.0  # minutes per team game over the last ten that make an absence matter
GAIN, SCORING = 2.0, 1.0  # extra minutes, or points from a larger role, that make an alert


def offensive_boards(capture: Path) -> dict[int, float]:
    """The share of each player's rebounds that are offensive, pulled toward the league's by 20 rebounds."""
    found = read(
        "WITH p AS (SELECT CAST(player_id AS BIGINT) AS id, sum(oreb) AS o, sum(reb) AS r "
        "FROM read_parquet(?) GROUP BY 1) "
        "SELECT id, (o + 20 * (SELECT sum(o) / sum(r) FROM p)) / (r + 20) AS share FROM p",
        capture / "player_logs.parquet",
    )
    return {r["id"]: r["share"] for r in found}


def tips(capture: Path, day: date) -> Rows:
    """Tip-off times from a week before ``day`` to the end of the season. The day is Eastern."""
    found = read(
        "SELECT CAST(game_date AS VARCHAR) AS day, date AS tip, home_abbreviation AS home, "
        "away_abbreviation AS away FROM read_parquet(?) "
        "WHERE time_valid AND CAST(game_date AS DATE) >= ? ORDER BY date, home",
        capture / "espn_schedule.parquet", day - timedelta(days=7),
    )  # fmt: skip
    return [r | {k: ESPN_TO_NBA_TRICODE.get(r[k], r[k]) for k in ("home", "away")} for r in found]


def rows(
    e: Edition, listed: Iterable[Mapping[str, Any]], teams: Mapping[int, str],
    offensive: Mapping[int, float],
) -> Rows:  # fmt: skip
    """One row per regular player. The page multiplies rates by minutes and games."""
    known = {p["id"]: p for p in listed}
    today = {p["player_id"]: p for p in e.table("players")}
    out_now = {a["player_id"] for a in e.table("availability") if a["status"] == "out"}
    busy = {g[f"{side}_team_id"] for g in e.table("games") for side in ("home", "away")}
    out = []
    for r in json.loads(e.file("outlook", "outlook.json").read_text())["players"]:
        who = r["player_id"]
        if who not in known or r["team_id"] is None:
            continue  # on no single roster, so no games to project
        line = today.get(who)
        # Today's game has its own forecast, so the usual chance of playing covers only the rest.
        known_today = r["team_id"] in busy and (line is not None or who in out_now)
        out.append({
            "id": who, "name": known[who]["name"], "position": known[who]["position"],
            "team": teams[r["team_id"]], "minutes": round(r["minutes"], 1),
            "share": round(r["share"], 3), "left": r["team_games_left"] - known_today,
            "week": r["team_games_week"] - known_today, "missed": r["missed_in_a_row"],
            "rates": {k: round(v, 3) for k, v in r["rates"].items()}
            | {"oreb": round(r["rates"].get("reb", 0.0) * offensive.get(who, 0.0), 3)},
            "today": None if line is None else {
                "minutes": round(line["minutes"], 1), "active": round(line["active_probability"], 3),
                **{k: round(line[f"{k}_mean"] * line["active_probability"], 2)
                   for k in ("pts", "reb", "ast", "fg3m", "stl", "blk", "tov")},
            },
        })  # fmt: skip
    return out


def alerts(e: Edition, projected: Rows) -> Rows:
    """Today's extra minutes from rotation players who are out, against a night with them.

    It compares two runs of the what-if arithmetic, so only the absences differ.
    """
    used = {(r["game_id"], r["player_id"]): r for r in json.loads(
        e.file("downstream", "usage.json").read_text())["players"]}  # fmt: skip
    held = json.loads(e.file("whatif", "whatif.json").read_text())
    rates = {r["id"]: r["rates"] for r in projected}
    names = {g["game_id"]: g for g in e.table("games")}
    out: Rows = []
    for g in held["games"]:
        game = names[f"{g['game_id']:010d}"]
        now = scenario.forecast(g, held["margin_errors"])
        for side in ("home", "away"):
            people = {p["id"]: p for p in g[side]["players"]}
            gone = [
                i for i, p in people.items() if p["status"] == "out" and p["recent"] >= ROTATION
            ]
            if not gone or not g[side]["reported"]:
                continue
            back = scenario.forecast(
                g, held["margin_errors"], {i: {"status": "none"} for i in gone}
            )  # fmt: skip
            gains = []
            for i, m in now[side]["minutes"].items():
                more = m - back[side]["minutes"].get(i, 0.0)
                role = used.get((game["game_id"], i), {"pts": 0.0, "ast": 0.0})
                if more >= GAIN or role["pts"] >= SCORING:
                    gains.append({
                        "id": i, "name": people[i]["name"], "minutes": round(m, 1),
                        "more": round(more, 1),
                        "extra": {k: round(rates[i][k] * more / 36, 1) for k in ("pts", "reb", "ast")}
                        if i in rates else None,
                        "role": {k: round(role[k], 1) for k in ("pts", "ast")},
                    })  # fmt: skip
            out.append({
                "game_id": game["game_id"], "team": game[side],
                "out": [{"id": i, "name": people[i]["name"],
                         "minutes": round(people[i]["recent"], 1)} for i in gone],
                "gains": sorted(gains, key=lambda x: -(x["extra"] or x["role"])["pts"] - x["role"]["pts"]),
            })  # fmt: skip
    return out
