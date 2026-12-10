"""Synthetic recovery world for the Current PULSE Kalman filter (specification §3.7).

300 players in 30 teams of 10, 6 seasons of 180 game days with a 150-day offseason, random
five-player units, 120,000 directed observations with n ~ Poisson(4) + 1. True deviations follow
the filter's own drift model: delta ~ N(0, s0) at entry, an independent N(0, q) step per
calendar day and an N(0, Q_off) jump per season boundary. True paths are not capped. Each season
5% of players retire and are replaced by rookies.

Amended at #475:
- A third of the retirees return, half after missing one season and half after missing two. A
  two-season absence exceeds the 250-canonical-day cohort window, so capped re-entry is exercised.
- ``starter_prob`` builds the NBA-collinearity stress world. Each team's first five roster slots
  are its starters. Each unit slot holds that slot's starter with probability ``starter_prob`` and
  otherwise a distinct bench player. ``STRESS_THETA`` holds that world's drift scale.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from bil.models.pulse.kalman import Panel, Theta

FloatArray = NDArray[np.float64]
IntArray = NDArray[np.int64]

TRUE_THETA = Theta(sigma2=1.0, q_o=0.01, q_d=0.01, qoff_o=1.0, qoff_d=1.0, s0_o=4.0, s0_d=4.0)
STRESS_THETA = Theta(sigma2=1.0, q_o=0.001, q_d=0.001, qoff_o=0.25, qoff_d=0.25, s0_o=1.5, s0_d=1.5)
STRESS_STARTER_PROB = 0.7


@dataclass(frozen=True, slots=True)
class World:
    panel: Panel
    truth: dict[int, FloatArray]  # processed date -> true delta (2, players) on that date
    players: int


def simulate(
    seed: int = 2023,
    theta: Theta = TRUE_THETA,
    *,
    players: int = 300,
    teams: int = 30,
    seasons: int = 6,
    days: int = 180,
    offseason: int = 150,
    directed: int = 120_000,
    retire: float = 0.05,
    returners: float = 1.0 / 3.0,
    starter_prob: float | None = None,
) -> World:
    rng = np.random.default_rng(seed)
    per_team = players // teams
    roster = [list(range(t * per_team, (t + 1) * per_team)) for t in range(teams)]
    next_id = players
    comeback: dict[int, list[int]] = {}  # season index -> players returning at its start
    games_per_day = teams // 2
    games = seasons * days * games_per_day
    stints = directed // 2
    per_game = np.full(games, stints // games)
    extra = rng.choice(games, stints - int(per_game.sum()), replace=False)
    per_game[extra] += 1

    # True paths, generated lazily per player: value at the last date it was advanced.
    cap = players * 2 + 1000
    value = np.zeros((2, cap))
    at_day = np.full(cap, -1, dtype=np.int64)
    at_season = np.zeros(cap, dtype=np.int64)
    sd_q = np.sqrt([theta.q_o, theta.q_d])
    sd_off = np.sqrt([theta.qoff_o, theta.qoff_d])
    sd_0 = np.sqrt([theta.s0_o, theta.s0_d])

    def advance(ids: IntArray, day: int, season: int) -> None:
        for i in ids.tolist():
            if at_day[i] < 0:
                value[:, i] = rng.normal(0.0, sd_0)
            else:
                dt = day - at_day[i]
                bounds = season - at_season[i]
                if dt > 0:
                    value[:, i] += rng.normal(0.0, sd_q * np.sqrt(dt))
                if bounds > 0:
                    value[:, i] += rng.normal(0.0, sd_off * np.sqrt(bounds))
            at_day[i] = day
            at_season[i] = season

    cols: dict[str, list[object]] = {k: [] for k in ("date", "season", "batch", "o", "d", "z", "n")}
    truth: dict[int, FloatArray] = {}
    g = 0
    for s in range(seasons):
        if s > 0:  # season boundary: retirements, returns and rookies
            active = [p for team in roster for p in team]
            leaving = set(
                rng.choice(active, int(round(retire * len(active))), replace=False).tolist()
            )
            back = sorted(comeback.pop(s, []))
            for team in roster:
                for idx, p in enumerate(team):
                    if p in leaving:
                        if back:
                            team[idx] = int(back.pop())
                        else:
                            team[idx] = next_id
                            next_id += 1
            gone = sorted(leaving)
            chosen = rng.choice(gone, int(round(returners * len(gone))), replace=False).tolist()
            half = (len(chosen) + 1) // 2
            comeback.setdefault(s + 1, []).extend(int(p) for p in chosen[:half])
            comeback.setdefault(s + 2, []).extend(int(p) for p in chosen[half:])
        for day_i in range(days):
            day = 1_000_000 + s * (days + offseason) + day_i
            order = rng.permutation(teams)
            day_players = np.array(sorted({p for t in order for p in roster[t]}))
            advance(day_players, day, s)
            snap = np.full((2, cap), np.nan)
            snap[:, day_players] = value[:, day_players]
            truth[day] = snap
            for k in range(games_per_day):
                a, b = int(order[2 * k]), int(order[2 * k + 1])
                for _ in range(int(per_game[g])):
                    unit_a = _unit(rng, roster[a], starter_prob)
                    unit_b = _unit(rng, roster[b], starter_prob)
                    for off_u, def_u in ((unit_a, unit_b), (unit_b, unit_a)):
                        n = int(rng.poisson(4.0)) + 1
                        mean = value[0, off_u].sum() - value[1, def_u].sum()
                        sd = np.sqrt(theta.sigma2 * 1.0e4 / n)
                        cols["date"].append(day)
                        cols["season"].append(2000 + s)
                        cols["batch"].append(g)
                        cols["o"].append(off_u)
                        cols["d"].append(def_u)
                        cols["z"].append(float(rng.normal(mean, sd)))
                        cols["n"].append(float(n))
                g += 1
    total = next_id
    panel = Panel(
        np.asarray(cols["date"], dtype=np.int64),
        np.asarray(cols["season"], dtype=np.int64),
        np.asarray(cols["batch"], dtype=np.int64),
        np.vstack(cols["o"]).astype(np.int64),
        np.vstack(cols["d"]).astype(np.int64),
        np.asarray(cols["z"], dtype=np.float64),
        np.asarray(cols["n"], dtype=np.float64),
        total,
    )
    return World(panel, {d: t[:, :total] for d, t in truth.items()}, total)


def _unit(rng: np.random.Generator, team: list[int], starter_prob: float | None) -> IntArray:
    if starter_prob is None:
        out: IntArray = rng.choice(team, 5, replace=False)
        return out
    keep = rng.random(5) < starter_prob
    bench = rng.choice(team[5:], int((~keep).sum()), replace=False)
    unit = np.array(team[:5], dtype=np.int64)
    unit[~keep] = bench
    return unit
