"""Team pages: results, rotation, lineups, and how well minutes follow the ratings (#797).

All of it describes finished games. The rating used for a game is always the one from before
that day, so the rotation measure judges coaches on what was known.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np

Rows = list[dict[str, Any]]
RECENT = 10  # games
REGULAR = 10.0  # minutes that make a player part of a game's rotation
LINEUP_FLOOR = 60  # possessions on each side


def lineups(panel: Mapping[str, Any]) -> dict[str, dict[tuple[int, ...], list[float]]]:
    """Points and possessions for and against every five, by team."""
    at, share = panel["seg_possession"], panel["seg_share"]
    regular = panel["regular"][at]
    points = panel["y_pp100"][at] * share / 100
    out: dict[str, dict[tuple[int, ...], list[float]]] = {}
    for start, team, fives in (
        (0, panel["offense_team"][at], np.sort(panel["seg_offense"], axis=1)),
        (2, panel["defense_team"][at], np.sort(panel["seg_defense"], axis=1)),
    ):
        for i in np.flatnonzero(regular):
            row = out.setdefault(str(team[i]), {}).setdefault(tuple(fives[i].tolist()), [0.0] * 4)
            row[start] += points[i]
            row[start + 1] += share[i]
    return out


def lineup_rows(
    fives: Mapping[tuple[int, ...], Sequence[float]], rating: Mapping[int, float], average: float
) -> Rows:
    """A team's most used fives: what happened, and what the players' ratings add up to.

    ``average`` is what the ratings of the average team's players add up to.
    """
    out: Rows = []
    for ids, (scored, own, allowed, their) in fives.items():
        if min(own, their) < LINEUP_FLOOR:
            continue
        offense, defense = float(100 * scored / own), float(100 * allowed / their)
        known = [rating[p] for p in ids if p in rating]
        out.append({
            "players": list(ids), "possessions": round((own + their) / 2),
            "offense": round(offense, 1), "defense": round(defense, 1),
            "net": round(offense - defense, 1),
            "expected": round(sum(known) - average, 1) if len(known) == 5 else None,
        })  # fmt: skip
    return sorted(out, key=lambda r: -r["possessions"])[:8]


def order_cost(minutes: Sequence[float], ratings: Sequence[float], length: float) -> float:
    """How much higher a team's ratings, by minutes, would add up with its minutes re-dealt.

    It gives the same minutes to the same players in order of rating, in points per 100 over a
    game of ``length`` minutes. It is arithmetic on ratings, not points a team lost: matchups,
    fouls and rest are ignored.
    """
    m, r = np.asarray(minutes, dtype=float), np.asarray(ratings, dtype=float)
    return float((np.sort(m) @ np.sort(r) - m @ r) / length)


def rotations(
    logs: Rows, before: Mapping[tuple[int, str], float], now: Mapping[int, float]
) -> tuple[dict[int, dict[str, Any]], float]:
    """One entry per team from its player-game rows. ``before`` has each game's own ratings.

    Ratings average zero over players and not over minutes, so any real five adds up to more than
    zero. ``strength`` is therefore compared with the average team, which is returned as well.
    """
    games: dict[int, dict[str, Rows]] = {}
    for r in logs:
        games.setdefault(int(r["team_id"]), {}).setdefault(str(r["game_id"]), []).append(r)
    out: dict[int, dict[str, Any]] = {}
    for team, played in games.items():
        order = sorted(played, key=lambda g: (played[g][0]["day"], g))
        costs, sizes = [], []
        for g in order:
            seen = [
                (r["minutes"], before[k]) for r in played[g]
                if (k := (int(r["player_id"]), str(r["day"]))) in before
            ]  # fmt: skip
            sizes.append(sum(r["minutes"] >= REGULAR for r in played[g]))
            length = sum(r["minutes"] for r in played[g]) / 5  # longer than 48 with overtime
            costs.append(order_cost([m for m, _ in seen], [v for _, v in seen], length))
        last = order[-RECENT:]
        people: dict[int, dict[str, Any]] = {}
        for g in order:
            for r in played[g]:
                p = people.setdefault(
                    int(r["player_id"]), {"games": 0, "minutes": 0.0, "recent": 0.0}
                )
                p["games"] += 1
                p["minutes"] += r["minutes"]
                p["recent"] += r["minutes"] if g in last else 0.0
        rated = [(p["recent"], now[i]) for i, p in people.items() if i in now]
        total = sum(m for m, _ in rated) or 1.0
        out[team] = {
            "strength": 5 * sum(m * v for m, v in rated) / total,
            "rotation": round(float(np.mean(sizes)), 1),
            "rotation_recent": round(float(np.mean(sizes[-RECENT:])), 1),
            "order_cost": round(float(np.mean(costs)), 2),
            "order_cost_recent": round(float(np.mean(costs[-RECENT:])), 2),
            "players": sorted(
                ({"id": i, "games": p["games"], "minutes": round(p["minutes"] / p["games"], 1),
                  "recent": round(p["recent"] / len(last), 1)} for i, p in people.items()),
                key=lambda r: (-r["recent"], -r["minutes"]),
            ),
        }  # fmt: skip
    average = float(np.mean([t["strength"] for t in out.values()])) if out else 0.0
    for t in out.values():
        t["strength"] = round(t["strength"] - average, 2)
    return out, average


def standings(schedule: Rows) -> dict[int, dict[str, Any]]:
    """Wins, losses and average margin from finished games, oldest first."""
    out: dict[int, dict[str, Any]] = {}
    for g in schedule:
        for team, other, sign, where in (
            (g["home"], g["away"], 1, "home"), (g["away"], g["home"], -1, "away"),
        ):  # fmt: skip
            t = out.setdefault(int(team), {"wins": 0, "losses": 0, "margin": 0.0, "games": []})
            margin = sign * g["margin"]
            t["wins" if margin > 0 else "losses"] += 1
            t["margin"] += margin
            t["games"].append({
                "game_id": g["game_id"], "date": g["date"], "opponent": int(other),
                "where": where, "margin": int(margin),
            })  # fmt: skip
    for t in out.values():
        t["margin"] = round(t["margin"] / len(t["games"]), 1)
        t["games"] = t["games"][::-1]
    return out
