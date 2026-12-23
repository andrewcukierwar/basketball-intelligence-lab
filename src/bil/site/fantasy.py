"""The fantasy page: rest-of-season and daily box scores, and who gains from new absences (#799)."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from typing import Any

from bil.site import scenario
from bil.site.source import Edition

Rows = list[dict[str, Any]]
ROTATION = 12.0  # minutes per team game over the last ten that make an absence matter
GAIN = 2.0  # minutes that make an alert


def rows(e: Edition, listed: Iterable[Mapping[str, Any]], teams: Mapping[int, str]) -> Rows:
    """One row per regular player. The page multiplies rates by minutes and games."""
    known = {p["id"]: p for p in listed}
    today = {p["player_id"]: p for p in e.table("players")}
    out = []
    for r in json.loads(e.file("outlook", "outlook.json").read_text())["players"]:
        who = r["player_id"]
        if who not in known or r["team_id"] is None:
            continue  # on no single roster, so no games to project
        line = today.get(who)
        out.append({
            "id": who, "name": known[who]["name"], "position": known[who]["position"],
            "team": teams[r["team_id"]], "minutes": round(r["minutes"], 1),
            "share": round(r["share"], 3), "left": r["team_games_left"],
            "week": r["team_games_week"], "missed": r["missed_in_a_row"],
            "rates": {k: round(v, 3) for k, v in r["rates"].items()},
            "today": None if line is None else {
                "minutes": round(line["minutes"], 1),
                **{k: round(line[f"{k}_mean"] * line["active_probability"], 2)
                   for k in ("pts", "reb", "ast", "fg3m", "stl", "blk", "tov")},
            },
        })  # fmt: skip
    return out


def alerts(e: Edition, projected: Rows) -> Rows:
    """Today's extra minutes from rotation players who are out, against a night with them.

    It compares two runs of the what-if arithmetic, so only the absences differ.
    """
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
                if more >= GAIN:
                    gains.append({
                        "id": i, "name": people[i]["name"], "minutes": round(m, 1),
                        "more": round(more, 1),
                        "extra": {k: round(v * more / 36, 1) for k, v in rates[i].items()
                                  if k in ("pts", "reb", "ast")} if i in rates else None,
                    })  # fmt: skip
            out.append({
                "game_id": game["game_id"], "team": game[side],
                "out": [{"id": i, "name": people[i]["name"],
                         "minutes": round(people[i]["recent"], 1)} for i in gone],
                "gains": sorted(gains, key=lambda x: -x["more"]),
            })  # fmt: skip
    return out
