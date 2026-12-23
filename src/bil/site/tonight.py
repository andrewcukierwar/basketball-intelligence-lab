"""The in-game page: today's part-of-game forecasts and this season's replays (#803)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from bil.site import inplay

Made = dict[str, Any]


def _rounded(found: Mapping[str, float]) -> dict[str, float]:
    whole = ("lead", "chance", "win")
    return {k: round(v, 3 if k in whole else 1) for k, v in found.items()}


def page(
    games: Sequence[Mapping[str, Any]], replays: Mapping[str, Any], finals: Sequence[Mapping[str, Any]],
    names: Mapping[int, str],
) -> tuple[Made, dict[str, Made]]:  # fmt: skip
    """``games`` are the export's, ``replays`` the night's file and ``finals`` the played games."""
    fit = inplay.load()
    today = [
        {"id": g["game_id"], "home": g["home"], "away": g["away"], "tip": g["tip_utc"],
         "win": round(g["home_win_probability"], 3), "margin": round(g["margin"], 1),
         "total": round(g["total"], 1),
         **{k: _rounded(v) for k, v in inplay.pregame(g["margin"], g["total"], fit).items()}}
        for g in games
    ]  # fmt: skip
    listed, pages = [], {}
    for f in finals:
        found = replays["games"].get(f["game_id"])
        if found is None:
            continue
        home, away = (int(v) for v in found["points"][-1][1:3])
        if home - away != f["margin"]:
            raise ValueError(f"the replay of {f['game_id']} has another final score")
        row = {"id": f["game_id"], "date": f["date"], "home": names[f["home"]], "away": names[f["away"]],
               "home_points": home, "away_points": away, "low": found["low"], "swings": found["swings"],
               "played": found["points"][-1][0]}  # fmt: skip
        listed.append(row)
        pages[f["game_id"]] = {**row, "points": found["points"]}
    return {
        "games": sorted(today, key=lambda g: g["tip"]), "replays": listed[::-1],
        "played": len(finals), "check": replays["check"], "seasons": fit["seasons"],
    }, pages  # fmt: skip
