"""The forecast pages: today's games, their players and the numbers behind the what-if tool (#798).

Every value was made before the build's cutoff by the nightly runner. No betting data is read.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import datetime
from typing import Any

from bil.site.source import Edition, SourceError

Rows = list[dict[str, Any]]
STATS = ("pts", "reb", "ast", "fg3m", "stl", "blk", "tov", "pf")
LEVELS = ("p05", "p10", "p25", "p50", "p75", "p90", "p95")
MOST = 0.005  # how far the what-if tool may be from the export with nothing changed


def _range(row: Mapping[str, Any], name: str) -> dict[str, float]:
    return {k: round(row[f"{name}_{k}"], 1) for k in LEVELS if f"{name}_{k}" in row}


def forecasts(e: Edition) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    """The list of the day's games, and one page per game."""
    sims = {r["game_id"]: r for r in e.table("simulation_games")}
    held = json.loads(e.file("whatif", "whatif.json").read_text())
    kernels = {f"{g['game_id']:010d}": g for g in held["games"]}
    listed, pages = [], {}
    combined: dict[tuple[str, int], dict[str, dict[str, float]]] = {}
    for r in e.table("simulation_players"):
        combined.setdefault((r["game_id"], r["player_id"]), {})[r["stat"]] = {
            "mean": round(r["sum_mean"], 1), **_range(r, "sum"),
        }  # fmt: skip
    for r in e.table("games"):
        i = r["game_id"]
        row = {
            "id": i, "tip": r["tip_utc"], "home": r["home"], "away": r["away"],
            "neutral": r["neutral"], "margin": round(r["margin"], 1),
            "chance": round(r["home_win_probability"], 3), "total": round(r["total"], 1),
            "home_points": round(r["home_points"], 1), "away_points": round(r["away_points"], 1),
            "blowout": round(r["blowout_probability"], 3),
            "overtime": round(sims[i]["overtime_probability"], 3), "pace": round(r["pace"], 1),
            "report": {
                "published": r["report_published_utc"], "cutoff": r["report_cutoff_utc"],
                "home_in": r["home_report_in"], "away_in": r["away_report_in"],
                "current": r["reports_current"],
            },
            # A run with a clock set by hand proves nothing about when it was made.
            "made": "unproven" if e.manifest["clock_given"] else "before"
            if datetime.fromisoformat(e.manifest["written_at"])
            < datetime.fromisoformat(r["tip_utc"]) else "after",
        }  # fmt: skip
        listed.append(row)
        kernel = kernels.pop(i, None)
        if kernel is None:
            raise SourceError(f"no what-if numbers for {i}")
        for ours, theirs in (("margin", "margin"), ("home_win_probability", "home_win_probability"), ("total", "total")):  # noqa: E501  # fmt: skip
            both = kernel["home"]["reported"] and kernel["away"]["reported"]
            if both and abs(kernel["forecast"][ours] - r[theirs]) > MOST:
                raise SourceError(f"the what-if {ours} of {i} does not match the export")
        pages[i] = {
            **row,
            "ranges": {k: _range(r, k) for k in ("margin", "total", "home_points", "away_points")},
            "reports": [
                {"id": p["player_id"], "name": p["player"], "team": _side(p, r), "status": p["status"]}
                for p in e.table("availability") if p["game_id"] == i
            ],
            "players": [
                {"id": p["player_id"], "name": p["player"], "team": _side(p, r),
                 "status": p["report_status"], "minutes": round(p["minutes"], 1),
                 "if_active": round(p["minutes_if_active"], 1),
                 "active": round(p["active_probability"], 3),
                 "stats": {s: {"mean": round(p[f"{s}_mean"], 1), **_range(p, s)} for s in STATS},
                 "combined": combined.get((i, p["player_id"]), {})}
                for p in e.table("players") if p["game_id"] == i
            ],
            "whatif": {"margin_errors": held["margin_errors"], "game": kernel},
        }  # fmt: skip
    if kernels:
        raise SourceError("what-if numbers for a game that is not in the export")
    return {"day": e.manifest["day"], "games": sorted(listed, key=lambda g: g["tip"])}, pages


def _side(player: Mapping[str, Any], game: Mapping[str, Any]) -> str:
    return "home" if player["team_id"] == game["home_team_id"] else "away"
