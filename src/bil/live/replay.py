"""This season's finished games as the in-game page shows them (#803).

Each game is read one event at a time by the code that reads a live game, with the forecast from
before the game. The fit in ``inplay.json`` used only earlier seasons.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from itertools import pairwise
from math import log
from pathlib import Path
from typing import Any

import duckdb

from bil.site import inplay

STEP = 12.0  # seconds between the points of a chart, except in a late, close game
GROUPS = 10  # of forecasts, in the calibration table
EVENTS = """
SELECT game_id, order_index, period, seconds_remaining, event_type, sub_type, location,
  TRY_CAST(score_home AS INTEGER) AS home, TRY_CAST(score_away AS INTEGER) AS away,
  coalesce(is_foul AND NOT is_offensive_foul AND NOT is_technical
           AND foul_class NOT LIKE 'double%', false) AS team_foul,
  coalesce(ft_number < ft_attempts OR ft_kind <> 'regular' OR description LIKE 'MISS%', false) AS keeps,
  possession_number, off_player_1, game_date, home_player_1, home_player_2, home_player_3,
  home_player_4, home_player_5, away_player_1, away_player_2, away_player_3, away_player_4, away_player_5
FROM read_parquet(?) JOIN (SELECT game_id, any_value(game_date) AS game_date FROM read_parquet(?) GROUP BY 1)
  USING (game_id)
  LEFT JOIN (SELECT * EXCLUDE (action_number, period, season) FROM read_parquet(?)) USING (game_id, order_index)
WHERE game_id LIKE '002%' ORDER BY game_id, order_index
"""  # noqa: E501
SCORING = ("made_shot", "free_throw")  # a period's last row can carry a later score
KIND = {"made_shot", "missed_shot", "free_throw", "rebound", "turnover", "foul", "jump_ball"}


def events(capture: Path) -> dict[str, list[tuple[inplay.Event, int | None]]]:
    """This season's games as a feed would send them, and who really had the ball at each event."""
    out: dict[str, list[tuple[inplay.Event, int | None]]] = defaultdict(list)
    with duckdb.connect() as db:
        found = db.execute(
            EVENTS, [str(capture / f"{n}.parquet") for n in ("pbp", "player_logs", "lineups")]
        )
        for game, number, period, left, kind, sub, place, home, away, foul, keeps, _, off, _, *ten in found.fetchall():  # noqa: E501  # fmt: skip
            side = {"h": inplay.HOME, "v": inplay.AWAY}.get(place)
            if kind == "jump_ball":
                side = None  # the row names the first jumper, not who got the ball
            elif kind == "period" and sub == "start":
                kind = "period_start"
            elif kind not in KIND:
                kind = "other"
            real = None
            if off is not None and None not in ten:
                real = inplay.HOME if off in ten[:5] else inplay.AWAY
            score = (home, away) if kind in SCORING and None not in (home, away) else None
            out[game].append((
                inplay.Event(int(number), int(period), float(left), kind, side, score, bool(foul), bool(keeps), 1 if kind == "free_throw" else None),
                real,
            ))  # noqa: E501  # fmt: skip
    return dict(out)


def _chance(r: Mapping[str, Any]) -> float:
    """Never a flat 0 or 1 before the end."""
    win = float(r["win"])
    return round(win if r["over"] else min(max(win, 1e-4), 1 - 1e-4), 4)


def points(rows: Iterable[Mapping[str, Any]]) -> list[list[float]]:
    """A game's chart: seconds played, both scores, win chance, final margin and total.

    One point per moment, at most every ``STEP`` seconds, but every moment of a close finish.
    """
    out: list[list[float]] = []
    held: tuple[list[float], bool] | None = None
    for r in rows:
        row = [r["played"], r["home"], r["away"], _chance(r), round(r["margin"], 1), round(r["total"], 1)]  # noqa: E501  # fmt: skip
        if held and held[0][0] != row[0] and (not out or held[1] or held[0][0] - out[-1][0] >= STEP):  # noqa: E501  # fmt: skip
            out.append(held[0])
        held = row, r["close"]
    return [*out, held[0]] if held else []


def _score(rows: list[tuple[float, bool]]) -> dict[str, Any]:
    losses = [-log(max(p if won else 1 - p, 1e-4)) for p, won in rows]
    return {"states": len(rows), "log_loss": round(sum(losses) / len(rows), 4),
            "brier": round(sum((p - won) ** 2 for p, won in rows) / len(rows), 4)}  # fmt: skip


def report(rows: Iterable[tuple[str, float, bool]]) -> dict[str, Any]:
    """How forecasts turned out: ``rows`` are the part of the game, the win chance and the result."""
    parts: dict[str, list[tuple[float, bool]]] = {}
    for part, p, won in rows:
        parts.setdefault(part, []).append((p, won))
    everything = [r for found in parts.values() for r in found]
    if not everything:
        return {"parts": [], "groups": []}
    groups = []
    for n in range(GROUPS):
        mine = [r for r in everything if min(int(r[0] * GROUPS), GROUPS - 1) == n]
        if mine:
            groups.append({"states": len(mine), "forecast": round(sum(p for p, _ in mine) / len(mine), 4),
                           "happened": round(sum(w for _, w in mine) / len(mine), 4)})  # fmt: skip
    return {
        "all": _score(everything), "groups": groups,
        "parts": [{"part": k, **_score(parts[k])} for k in inplay.PARTS if k in parts],
    }  # fmt: skip


def finals(capture: Path) -> dict[str, tuple[int, int]]:
    """Both teams' points in every finished regular-season game, from the schedule."""
    with duckdb.connect() as db:
        found = db.execute(
            "SELECT game_id, home_pts, away_pts FROM read_parquet(?) WHERE game_id LIKE '002%' "
            "AND home_pts IS NOT NULL AND away_pts IS NOT NULL", [str(capture / "schedule.parquet")],
        ).fetchall()  # fmt: skip
    return {str(g): (int(h), int(a)) for g, h, a in found}


def season(game: str) -> int:
    """2026 for 0022600001."""
    return 2000 + int(game[3:5])


def problem(last: Mapping[str, Any], final: tuple[int, int] | None) -> str | None:
    """Why a game's events cannot be trusted to tell who won, if they cannot."""
    if final is None:
        return "no final score"
    if last["period"] < 4 or last["left"] > 0:
        return "events stop early"
    return None if (last["home"], last["away"]) == final else "events miss points"


def build(
    capture: Path, margins: Mapping[str, Any], totals: Mapping[str, Any], fit: Mapping[str, Any]
) -> dict[str, Any]:
    """Every finished regular-season game with a forecast from before it.

    ``margins`` and ``totals`` are the night's walk-forward forecasts by game number. A game whose
    events do not lead to the schedule's score is left out of the charts and the check alike.
    """
    margins, totals = ({str(int(k)): v for k, v in d.items()} for d in (margins, totals))
    ends = finals(capture)
    games, marks, skipped = {}, [], {}
    for game, feed in events(capture).items():
        if season(game) <= fit["seasons"][1]:
            raise ValueError("the in-game model was fitted on this season")
        key = str(int(game))
        if key not in margins or key not in totals:
            skipped[game] = "no forecast from before the game"
            continue
        margin, total = float(margins[key][0]), float(totals[key])
        try:
            rows = list(inplay.timeline((e for e, _ in feed), margin, total, fit))
        except inplay.Broken as error:
            skipped[game] = str(error)
            continue
        why = problem(rows[-1], ends.get(game))
        if why:
            skipped[game] = why
            continue
        last = inplay.forecast(rows[-1]["state"], margin, total, fit, over=True)
        rows[-1] |= {"over": True, **last}
        chart = points(rows)
        won = ends[game][0] > ends[game][1]
        marks += [(inplay.part(r["state"]), r["win"], won) for r in inplay.marks(rows)]
        chance = [p[3] for p in chart]
        games[game] = {
            "points": chart,
            "low": round(min(chance) if won else 1 - max(chance), 4),
            "swings": round(sum(abs(b - a) for a, b in pairwise(chance)), 2),
        }  # fmt: skip
    return {"games": games, "check": report(marks), "skipped": skipped}
