"""Development-only test of team residuals with and without shooting noise (#734)."""

from __future__ import annotations

import math
from collections import defaultdict, deque
from collections.abc import Mapping, Sequence
from itertools import groupby

import numpy as np
from numpy.typing import NDArray

from bil.evaluation.sub13_baseline import DEV, Forecast, require_keys
from bil.evaluation.sub13_rotation import HALF_LIFE, RIDGE, Game
from bil.features.box import Appearance
from bil.models import m12_direct_margin_v2 as v2

Array = NDArray[np.float64]
Counts = tuple[int, int, int, int]
EMPTY: Counts = (0, 0, 0, 0)


def _counts(line: Appearance) -> Counts:
    made, threes, ft, attempts = line.fg3m, line.fg3a, line.ftm, line.fta
    if (
        made is None
        or threes is None
        or ft is None
        or attempts is None
        or not (0 <= made <= threes and 0 <= ft <= attempts)
    ):
        raise ValueError("missing or invalid shot counts")
    return made, threes, ft, attempts


def _sum(a: Counts, b: Counts) -> Counts:
    return a[0] + b[0], a[1] + b[1], a[2] + b[2], a[3] + b[3]


def surprise(current: Counts, history: Counts) -> float:
    """Conversion contribution to a completed game under pregame shooter rates."""
    fg3 = (history[0] + 300.0 * 0.355) / (history[1] + 300.0)
    ft = (history[2] + 120.0 * 0.76) / (history[3] + 120.0)
    return 3 * (current[0] - fg3 * current[1]) + (current[2] - ft * current[3])


def conversion(games: Sequence[Game], logs: Mapping[int, Sequence[Appearance]]) -> dict[int, float]:
    """Historical labels only. Each player's prior is frozen before the game.

    The one-day maturity lag applies twice in this design, first to the boxes
    which supply rates, then to each completed game's conversion residual
    before it can enter a subsequent team-strength estimate.
    """
    by_id: dict[int, list[Appearance]] = defaultdict(list)
    ids = {g.game_id for g in games}
    if not games or len(ids) != len(games) or max(g.season for g in games) > DEV[-1]:
        raise ValueError("expected unique development or warm games")
    for season in {g.season for g in games}:
        for row in logs[season]:
            if row.season_type == "regular" and int(row.game_id) in ids:
                by_id[int(row.game_id)].append(row)
    totals: dict[tuple[int, str], Counts] = {}
    pending: deque[tuple[int, tuple[int, str], Counts]] = deque()
    result: dict[int, float] = {}
    previous = 0
    for g in games:
        day = g.day.toordinal()
        if day < previous:
            raise ValueError("expected chronological games")
        previous = day
        while pending and pending[0][0] < day:
            _, key, shots = pending.popleft()
            totals[key] = _sum(totals.get(key, EMPTY), shots)
        teams = {g.home_team, g.away_team}
        points: dict[str, int] = defaultdict(int)
        players: set[str] = set()
        noise = []
        for line in by_id[g.game_id]:
            if (
                {line.team_id, line.opp_team_id} != teams
                or line.game_date != g.day
                or line.player_id in players
                or line.pts is None
            ):
                raise ValueError("invalid box linkage or duplicate appearance")
            players.add(line.player_id)
            points[line.team_id] += line.pts
            shots = _counts(line)
            key = (g.season, line.player_id)
            prior = _sum(totals.get((g.season - 1, line.player_id), EMPTY), totals.get(key, EMPTY))
            sign = 1 if line.team_id == g.home_team else -1
            noise.append(sign * surprise(shots, prior))
            pending.append((g.known_ord, key, shots))
        if points.keys() != teams or points[g.home_team] - points[g.away_team] != g.margin:
            raise ValueError("box totals disagree with oriented final")
        result[g.game_id] = math.fsum(noise)
    return result


def form(
    games: Sequence[Game], minutes: Mapping[int, Forecast], noise: Mapping[int, float]
) -> Array:
    """Daily home-away estimate of persistent errors, on raw and adjusted labels."""
    require_keys(games, minutes)
    if noise.keys() != minutes.keys() or not all(map(math.isfinite, noise.values())):
        raise ValueError("missing or nonfinite conversion")
    known = np.array([g.known_ord for g in games])
    if (np.diff(known) < 0).any():
        raise ValueError("expected chronological games")
    raw = np.array([g.margin - minutes[g.game_id].margin for g in games])
    target = np.column_stack([raw, raw - np.array([noise[g.game_id] for g in games])])
    # Team IDs index the linear system only. A team with no history is at zero.
    teams: dict[str, int] = {}
    for g in games:
        for t in (g.home_team, g.away_team):
            teams.setdefault(t, len(teams))
    x = np.zeros((len(games), len(teams)))
    for i, g in enumerate(games):
        x[i, teams[g.home_team]] = 1
        x[i, teams[g.away_team]] = -1
    gap = np.zeros_like(target)
    prior = 15 * np.eye(len(teams))
    for day, indexes in groupby(range(len(games)), key=lambda j: games[j].day.toordinal()):
        first, end = known.searchsorted([day - 180, day])
        past = x[first:end]
        weight = np.exp2((known[first:end] - day) / HALF_LIFE)
        xtw = past.T * weight
        ratings = np.linalg.solve(xtw @ past + prior, xtw @ target[first:end])
        idx = list(indexes)
        gap[idx] = x[idx] @ ratings
    return gap


def corrections(
    games: Sequence[Game], baseline: Mapping[int, Forecast], gap: Array
) -> dict[str, dict[int, Forecast]]:
    """Two separate one-variable corrections to fixed out-of-fold Rotation."""
    require_keys(games, baseline)
    if gap.shape != (len(games), 2) or not np.isfinite(gap).all():
        raise ValueError("invalid team form")
    years = np.array([g.season for g in games])
    known = np.array([g.known_ord for g in games])
    if years.max() > DEV[-1] or (np.diff(known) < 0).any() or (np.diff(years) < 0).any():
        raise ValueError("expected chronological development only")
    y = np.array([g.margin for g in games])
    base = np.array([baseline[g.game_id].margin for g in games], dtype=float)
    pred = np.column_stack((base, base))
    prob = np.array([[baseline[g.game_id].probability] * 2 for g in games])
    for (season, _), group in groupby(
        range(len(games)), key=lambda i: (games[i].season, games[i].week_monday_ord)
    ):
        idx = list(group)
        cutoff = games[idx[0]].day.toordinal()
        train = (years >= 2013) & (known < cutoff)
        if train.sum() < 30:
            continue
        past = gap[train]
        slope = (past.T @ (y[train] - base[train])) / (RIDGE + (past**2).sum(axis=0))
        pred[idx] += gap[idx] * slope
        cal = (years < season) & (known < cutoff)
        for j in range(2):
            if cal.sum() < 200:
                prob[idx, j] = v2.win_prob_phi(pred[idx, j], v2.FALLBACK_SIGMA)
                continue
            alpha, beta = v2.fit_platt(pred[cal, j], y[cal] > 0, 14)
            if beta <= 0:
                raise ValueError("nonpositive Platt slope")
            prob[idx, j] = v2.platt_prob(pred[idx, j], 14, alpha, beta)
    return {
        arm: {
            g.game_id: Forecast(float(pred[i, j]), float(prob[i, j])) for i, g in enumerate(games)
        }
        for j, arm in enumerate(("raw", "adjusted"))
    }
