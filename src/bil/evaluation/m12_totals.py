"""Pregame game and team totals head (#791). Rules: docs/research/m12-totals-protocol.md.

States and ratings use games before the game day; coefficients, penalties and error spreads use
games finished before the week's first game day. Margin is frozen v10. No market input.
"""

from __future__ import annotations

import argparse
import csv
import itertools
import json
import math
from bisect import bisect_right
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from itertools import groupby
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bil.evaluation import m12_frontier as fr
from bil.evaluation import m12_pure_families as pure
from bil.evaluation.m12_panels import paired_bootstrap
from bil.evaluation.sub13_baseline import DEV, STRESS
from bil.evaluation.sub13_development import digest, write
from bil.features.box import Appearance
from bil.models import m12_direct_margin_v2 as v2

FloatArray = NDArray[np.float64]

FIRST_STATE, FIRST_TRAIN = 2016, 2018
LAST_N = 10
PENALTIES = (10.0, 100.0, 1000.0)
HALF_LIFE_DAYS = 365.0
MIN_TRAIN = 400
SPREAD_SEASONS = 3
BLOWOUT = 20.0
HOME_EDGE = 2.5
GRID = tuple(itertools.product((0.005, 0.01, 0.02, 0.04), (0.02, 0.04, 0.06, 0.1), (0.3, 0.5, 0.7, 0.9)))  # noqa: E501  # fmt: skip
GROUPS: dict[str, tuple[str, ...]] = {
    "rolling": ("rolling",),
    "state": ("pace", "efficiency"),
    "players": ("offence", "defence"),
    "whistle": ("ft_league", "ft_teams"),
    "context": ("b2b", "altitude", "neutral", "season_day", "mismatch", "missing_minutes"),
}
FULL = ("state", "players", "whistle", "context")
ARMS: dict[str, tuple[str, ...]] = {
    "level": (),
    "rolling": GROUPS["rolling"],
    "state": GROUPS["state"],
    "players": ("pace", *GROUPS["players"], *GROUPS["context"]),
    "full": tuple(c for g in FULL for c in GROUPS[g]),
}
CANDIDATES = ("state", "players", "full")
ABLATIONS = {f"full_without_{g}": tuple(c for h in FULL if h != g for c in GROUPS[h]) for g in FULL}
QUANTILES = (0.05, 0.10, 0.25, 0.50, 0.75, 0.90, 0.95)


@dataclass(frozen=True)
class Box:
    """One finished game's team totals, home first."""

    points: tuple[float, float]
    fta: tuple[float, float]
    pace: float
    scale: float

    @property
    def per100(self) -> tuple[float, float]:
        poss = self.pace / self.scale
        return 100 * self.points[0] / poss, 100 * self.points[1] / poss

    @property
    def fta100(self) -> tuple[float, float]:
        poss = self.pace / self.scale
        return 100 * self.fta[0] / poss, 100 * self.fta[1] / poss


def box_scores(games: Sequence[Any], lines: Iterable[Appearance]) -> dict[int, Box]:
    """Team totals per game; every game must reconcile with its final margin."""
    raw: dict[str, dict[str, FloatArray]] = defaultdict(dict)
    for r in lines:
        row = np.array(
            [r.pts or 0, r.fga or 0, r.oreb or 0, r.tov or 0, r.fta or 0, r.minutes_ms / 60000.0]
        )
        teams = raw[r.game_id]
        teams[r.team_id] = teams.get(r.team_id, np.zeros(6)) + row
    out = {}
    for g in games:
        teams = raw.get(g.game_id_str, {})
        if set(teams) != {g.home_team, g.away_team}:
            raise ValueError(f"box teams do not match game {g.game_id}")
        h, a = teams[g.home_team], teams[g.away_team]
        if h[0] - a[0] != g.margin:
            raise ValueError(f"box points do not match the margin of game {g.game_id}")
        periods = max(0, round((float(h[5]) / 5 - 48) / 5))
        scale = 48.0 / (48.0 + 5.0 * periods)
        poss = float(np.mean([t[1] - t[2] + t[3] + 0.44 * t[4] for t in (h, a)]))
        out[g.game_id] = Box((float(h[0]), float(a[0])), (float(h[4]), float(a[4])), poss * scale, scale)  # noqa: E501  # fmt: skip
    return out


@dataclass(frozen=True)
class State:
    level: float
    home_for: float
    home_against: float
    away_for: float
    away_against: float

    @property
    def total(self) -> float:
        """Both teams' summed deviation from the league level."""
        return self.home_for + self.home_against + self.away_for + self.away_against


def run_filter(
    games: Sequence[Any],
    values: Mapping[int, tuple[float, float]],
    rates: tuple[float, float, float],
    start: float,
) -> tuple[dict[int, State], float]:
    """Opponent-adjusted one-step filter; returns pregame states and the later-season error.

    ``values`` holds the home and away amounts. Each side is the level plus its own ``for`` and
    the opponent's ``against`` deviation. A day's games are all forecast before any updates it.
    """
    level_rate, team_rate, keep = rates
    level = start
    made: dict[str, float] = defaultdict(float)
    allowed: dict[str, float] = defaultdict(float)
    out: dict[int, State] = {}
    error = count = 0.0
    season = games[0].season
    for _, batch in groupby(games, key=lambda g: g.day):
        day = list(batch)
        if day[0].season != season:
            season = day[0].season
            for table in (made, allowed):
                for team in table:
                    table[team] *= keep
        steps = []
        for g in day:
            h, a = g.home_team, g.away_team
            s = State(level, made[h], allowed[h], made[a], allowed[a])
            out[g.game_id] = s
            eh = values[g.game_id][0] - (level + s.home_for + s.away_against)
            ea = values[g.game_id][1] - (level + s.away_for + s.home_against)
            steps.append((h, a, eh, ea))
            if g.season > FIRST_STATE:
                error += (eh + ea) ** 2
                count += 1
        for h, a, eh, ea in steps:
            level += level_rate * (eh + ea) / 2
            made[h] += team_rate * eh
            allowed[a] += team_rate * eh
            made[a] += team_rate * ea
            allowed[h] += team_rate * ea
    return out, error / max(count, 1)


def tuned_states(
    games: Sequence[Any], values: Mapping[int, tuple[float, float]]
) -> tuple[dict[int, State], tuple[float, float, float]]:
    """Rates with the lowest one-step error before development, then applied to every season."""
    early = [g for g in games if g.season < DEV[0]]
    first = [values[g.game_id] for g in early if g.season == FIRST_STATE]
    start = float(np.mean(first))  # the warm-up season's own level; it is never scored
    best = min(GRID, key=lambda r: run_filter(early, values, r, start)[1])
    return run_filter(games, values, best, start)[0], best


def rolling_points(
    games: Sequence[Any], boxes: Mapping[int, Box]
) -> dict[int, tuple[float, float]]:
    """#556's rule: home and away 48-minute points from last-10 scored and allowed."""
    history: dict[str, list[tuple[float, float]]] = defaultdict(list)
    total = count = 0.0
    out = {}
    for _, batch in groupby(games, key=lambda g: g.day):
        day = list(batch)
        mean = total / count if count else 110.0

        def last(team: str, mean: float = mean) -> tuple[float, float]:
            rows = history[team][-LAST_N:]
            return (
                (sum(r[0] for r in rows) / len(rows), sum(r[1] for r in rows) / len(rows))
                if rows
                else (mean, mean)
            )

        for g in day:
            (hf, ha), (af, aa) = last(g.home_team), last(g.away_team)
            out[g.game_id] = ((hf + aa) / 2, (af + ha) / 2)
        for g in day:
            b = boxes[g.game_id]
            h, a = b.points[0] * b.scale, b.points[1] * b.scale
            history[g.home_team].append((h, a))
            history[g.away_team].append((a, h))
            total, count = total + h + a, count + 2
    return out


def missing_minutes(
    games: Sequence[Any],
    lines: Iterable[Appearance],
    projected: Mapping[tuple[int, str], Mapping[int, float]],
) -> dict[int, float]:
    """Usual last-10 minutes, in 48-minute slots, that the projection does not give back."""
    played: dict[tuple[str, str], dict[int, float]] = defaultdict(dict)
    for r in lines:
        if r.minutes_ms > 0:
            played[r.game_id, r.team_id][int(r.player_id)] = r.minutes_ms / 60000.0
    recent: dict[str, list[dict[int, float]]] = defaultdict(list)
    out = {}
    for _, batch in groupby(games, key=lambda g: g.day):
        day = list(batch)
        for g in day:
            lost = 0.0
            for team in (g.home_team, g.away_team):
                now = projected.get((g.game_id, team))
                rows = recent[team][-LAST_N:]
                if now is None or not rows:
                    continue
                usual: dict[int, float] = defaultdict(float)
                for row in rows:
                    for pid, m in row.items():
                        usual[pid] += m / len(rows)
                lost += sum(max(m - now.get(pid, 0.0), 0.0) for pid, m in usual.items())
            out[g.game_id] = lost / 48.0
        for g in day:
            for team in (g.home_team, g.away_team):
                recent[team].append(played[g.game_id_str, team])
    return out


def player_sums(
    games: Sequence[Any],
    projected: Mapping[tuple[int, str], Mapping[int, float]],
    weeks: Sequence[tuple[Any, ...]],
) -> dict[int, tuple[float, float, float, float]]:
    """Projected-minutes offence and defence, home then away, from the latest weekly ratings."""
    days = [w[0] for w in weeks]
    if days != sorted(days):
        raise ValueError("weekly ratings are out of order")
    out = {}
    if games and games[0].day < days[0]:
        raise ValueError("a game predates the first weekly ratings")
    for g in games:
        _, off, dfn, cold_off, cold_def = weeks[bisect_right(days, g.day) - 1][:5]
        sums = []
        for team in (g.home_team, g.away_team):
            minutes = projected[g.game_id, team]
            sums.append(math.fsum(m / 48 * off.get(p, cold_off) for p, m in minutes.items()))
            sums.append(math.fsum(m / 48 * dfn.get(p, cold_def) for p, m in minutes.items()))
        out[g.game_id] = (sums[0], sums[1], sums[2], sums[3])
    return out


def build_columns(
    games: Sequence[Any],
    *,
    pace: Mapping[int, State],
    score: Mapping[int, State],
    whistle: Mapping[int, State],
    rolling: Mapping[int, tuple[float, float]],
    players: Mapping[int, tuple[float, float, float, float]],
    missing: Mapping[int, float],
) -> tuple[FloatArray, dict[str, FloatArray], FloatArray, FloatArray]:
    """League-level total, inputs in points, expected pace and a pre-2021 margin stand-in."""
    opening: dict[int, date] = {}
    for g in games:
        opening[g.season] = min(opening.get(g.season, g.day), g.day)
    base, speed, margin = [], [], []
    rows: dict[str, list[float]] = defaultdict(list)
    for g in games:
        i = g.game_id
        p, s, f, (oh, dh, oa, da) = pace[i], score[i], whistle[i], players[i]
        level = 2 * p.level * s.level / 100
        expected = p.level + p.total / 2
        net = (oh + dh - oa - da) * expected / 100 + (0.0 if g.neutral else HOME_EDGE)
        base.append(level)
        speed.append(expected)
        margin.append(net)
        values = {
            "rolling": sum(rolling[i]) - level,
            "pace": p.total / 2 * 2 * s.level / 100,
            "efficiency": s.total * expected / 100,
            "offence": (oh + oa) * expected / 100,
            "defence": -(dh + da) * expected / 100,
            "ft_league": 2 * f.level * expected / 100,
            "ft_teams": f.total * expected / 100,
            "b2b": g.b2b_home + g.b2b_away,
            "altitude": g.altitude_flag,
            "neutral": float(g.neutral),
            "season_day": (g.day - opening[g.season]).days / 100,
            "mismatch": abs(net),
            "missing_minutes": missing[i],
        }
        for name, value in values.items():
            rows[name].append(float(value))
    columns = {k: np.array(v, dtype=np.float64) for k, v in rows.items()}
    if not all(np.isfinite(v).all() for v in columns.values()):
        raise ValueError("non-finite input")
    return np.array(base), columns, np.array(speed), np.array(margin)


def week_groups(games: Sequence[Any]) -> list[list[int]]:
    return [
        list(rows)
        for _, rows in groupby(
            range(len(games)), key=lambda i: (games[i].season, games[i].week_monday_ord)
        )
    ]


def head(games: Sequence[Any], y: FloatArray, base: FloatArray, x: FloatArray, half_life: float = HALF_LIFE_DAYS) -> FloatArray:  # noqa: E501  # fmt: skip
    """Weekly recency-weighted ridge around ``base``; NaN until ``MIN_TRAIN`` games are known."""
    known = np.array([g.known_ord for g in games])
    paths = np.full((len(PENALTIES), len(games)), np.nan)
    out = np.full(len(games), np.nan)
    gap = y - base
    for idx in week_groups(games):
        first = games[idx[0]].day.toordinal()
        train = known < first
        if int(train.sum()) < MIN_TRAIN:
            continue
        w = 0.5 ** ((first - known[train]) / half_life)
        w /= w.sum()
        centre = w @ x[train]
        scale = np.sqrt(w @ (x[train] - centre) ** 2)
        scale[scale < 1e-9] = 1.0
        z, now = (x[train] - centre) / scale, (x[idx] - centre) / scale
        mean = float(w @ gap[train])
        n = float(1 / np.sum(w**2))  # effective games, so the penalty is in games
        gram, moment = n * (z.T * w) @ z, n * (z.T * w) @ (gap[train] - mean)
        for j, penalty in enumerate(PENALTIES):
            beta = np.linalg.solve(gram + penalty * np.eye(x.shape[1]), moment)
            paths[j, idx] = base[idx] + mean + now @ beta
        past = train & np.isfinite(paths[0])
        best = len(PENALTIES) // 2
        if past.any():
            best = int(np.argmin(np.mean((paths[:, past] - y[past]) ** 2, axis=1)))
        out[idx] = paths[best, idx]
    return out


@dataclass(frozen=True)
class Spread:
    """Forecast distributions built from the head's own earlier errors."""

    quantiles: FloatArray
    pit: FloatArray
    crps: FloatArray
    tail: FloatArray


def spread(
    games: Sequence[Any], y: FloatArray, forecast: FloatArray, scored: NDArray[np.bool_],
    usable: NDArray[np.bool_], tail: float = BLOWOUT,
) -> Spread:  # fmt: skip
    """Add matured errors from this season and the two before it to each forecast.

    ``usable`` marks errors from the forecast's own source; until ``MIN_TRAIN`` of those have
    matured, every available error is used. ``tail`` is P(|outcome| >= tail).
    """
    known = np.array([g.known_ord for g in games])
    n = len(games)
    q, pit, crps, far = (np.full((n, len(QUANTILES)), np.nan), *(np.full(n, np.nan) for _ in range(3)))  # noqa: E501  # fmt: skip
    ready = np.isfinite(forecast)
    season = np.array([g.season for g in games])
    for idx in week_groups(games):
        first = games[idx[0]].day.toordinal()
        rows = [i for i in idx if scored[i]]
        past = ready & (known < first) & (season > games[idx[0]].season - SPREAD_SEASONS)
        if int((past & usable).sum()) >= MIN_TRAIN:
            past &= usable
        if not rows or int(past.sum()) < 200:
            continue
        r = np.sort(y[past] - forecast[past])
        size = r.size
        half_gap = float(np.sum((2 * np.arange(1, size + 1) - size - 1) * r) / size**2)
        for i in rows:
            q[i] = forecast[i] + np.quantile(r, QUANTILES)
            miss = y[i] - forecast[i]
            below, upto = np.searchsorted(r, miss, "left"), np.searchsorted(r, miss, "right")
            pit[i] = (below + upto) / (2 * size)
            crps[i] = float(np.mean(np.abs(r - miss))) - half_gap
            far[i] = float(np.mean(np.abs(forecast[i] + r) >= tail))
    if not np.isfinite(crps[scored]).all():
        raise ValueError("a scored game has no error history")
    return Spread(q, pit, crps, far)


def point_scores(y: FloatArray, p: FloatArray) -> dict[str, float]:
    e = p - y
    return {
        "mae": float(np.abs(e).mean()),
        "rmse": float(np.sqrt((e**2).mean())),
        "bias": float(e.mean()),
    }


def spread_scores(y: FloatArray, s: Spread, at: NDArray[np.bool_]) -> dict[str, Any]:
    q = dict(zip(QUANTILES, s.quantiles[at].T, strict=True))
    pairs = {"50": (0.25, 0.75), "80": (0.10, 0.90), "90": (0.05, 0.95)}
    return {
        "crps": float(s.crps[at].mean()),
        "coverage": {
            k: float(np.mean((y[at] >= q[lo]) & (y[at] <= q[hi]))) for k, (lo, hi) in pairs.items()
        },
        "width_80": float(np.mean(q[0.90] - q[0.10])),
        "pit_tenths": (np.histogram(s.pit[at], bins=10, range=(0, 1))[0] / at.sum()).tolist(),
    }


def mean_difference(diff: FloatArray, weeks: NDArray[np.int64]) -> dict[str, Any]:
    """Week-clustered interval for a mean paired difference (10,000 draws, seed 535)."""
    _, inverse = np.unique(weeks, return_inverse=True)
    sums, counts = np.bincount(inverse, diff), np.bincount(inverse)
    pick = np.random.default_rng(535).integers(0, counts.size, (10000, counts.size))
    draws = sums[pick].sum(1) / counts[pick].sum(1)
    return {"delta": float(diff.mean()), "ci95": np.quantile(draws, [0.025, 0.975]).tolist()}


def choose(dev: Mapping[str, Mapping[str, float]]) -> str:
    base = dev["rolling"]
    able = [
        n
        for n in CANDIDATES
        if dev[n]["rmse"] < base["rmse"]
        and dev[n]["mae"] <= base["mae"]
        and dev[n]["crps"] <= base["crps"]
    ]
    return min(able, key=lambda n: dev[n]["rmse"], default="rolling")


def weekly_choice(games: Sequence[Any], y: FloatArray, arms: Mapping[str, FloatArray]) -> list[str]:
    """The lowest-RMSE arm on earlier development games, for users of development forecasts.

    ``rolling`` serves until ``MIN_TRAIN`` development games are known. Later seasons use all of
    development. The forecasts themselves are unchanged.
    """
    known = np.array([g.known_ord for g in games])
    dev = np.array([g.season in DEV for g in games])
    names = ("rolling", *CANDIDATES)
    out = ["rolling"] * len(games)
    for idx in week_groups(games):
        first = games[idx[0]]
        if first.season < DEV[0]:
            continue
        past = dev & (known < first.day.toordinal())
        if int(past.sum()) >= MIN_TRAIN:
            best = min(names, key=lambda n: float(np.mean((arms[n][past] - y[past]) ** 2)))
            for i in idx:
                out[i] = best
    return out


def run(cache: Path, suite_cache: Path, data: Path, sealed: Path, output: Path) -> dict[str, Any]:
    if output.exists():
        raise FileExistsError(output)
    shared = fr.load_shared(cache, cache, cache, cache)
    suite = pure.load_suite(suite_cache)
    states = sorted(
        (g for g in shared.pool if g.season >= FIRST_STATE), key=lambda g: (g.day, g.game_id)
    )
    _, logs, _ = v2.load_extended_games_and_logs(data, list(range(FIRST_STATE, STRESS[-1] + 1)))
    ids = {g.game_id_str for g in states}
    lines = [r for season in logs.values() for r in season if r.game_id in ids]
    boxes = box_scores(states, lines)
    pace, pace_rates = tuned_states(states, {k: (b.pace, b.pace) for k, b in boxes.items()})
    score, score_rates = tuned_states(states, {k: b.per100 for k, b in boxes.items()})
    whistle, whistle_rates = tuned_states(states, {k: b.fta100 for k, b in boxes.items()})
    rolling = rolling_points(states, boxes)
    missing = missing_minutes(states, lines, shared.minutes)
    games = [g for g in states if g.season >= FIRST_TRAIN]
    base, columns, speed, stand_in = build_columns(
        games, pace=pace, score=score, whistle=whistle, rolling=rolling,
        players=player_sums(games, shared.minutes, suite.weeks), missing=missing,
    )  # fmt: skip
    season = np.array([g.season for g in games])
    scored = np.isin(season, (*DEV, *STRESS))
    weeks = np.array([g.week_monday_ord for g in games], dtype=np.int64)
    points = np.array([boxes[g.game_id].points for g in games])
    scale = np.array([boxes[g.game_id].scale for g in games])
    total = points.sum(1)

    saved = json.loads(sealed.read_text())["v10"]
    margin = stand_in.copy()
    for i in np.flatnonzero(scored):
        margin[i] = saved[str(games[i].game_id)][0]
    y_margin = points[:, 0] - points[:, 1]

    arms = {**ARMS, **ABLATIONS}
    fits, fits48, spreads = {}, {}, {}
    every = np.ones(len(games), dtype=bool)
    for name, names in arms.items():
        x = np.column_stack([columns[c] for c in names]) if names else np.empty((len(games), 0))
        fits[name] = head(games, total, base, x)
        fits48[name] = head(games, total * scale, base, x)
        spreads[name] = spread(games, total, fits[name], scored, every)
    raw = np.array([sum(rolling[g.game_id]) for g in games])

    periods = {
        "dev": DEV, "gold": (2023, 2024), "silver": (2025,), "stress": STRESS,
        **{str(s): (s,) for s in (*DEV, *STRESS)},
    }  # fmt: skip
    where = {k: np.isin(season, v) for k, v in periods.items()}
    dev = {
        n: {**point_scores(total[where["dev"]], fits[n][where["dev"]]),
            "crps": float(spreads[n].crps[where["dev"]].mean())}
        for n in ARMS
    }  # fmt: skip
    chosen = choose(dev)
    t = fits[chosen]
    home, away = (t + margin) / 2, (t - margin) / 2
    team = {
        "margin": spread(games, y_margin, margin, scored, scored),
        "home": spread(games, points[:, 0], home, scored, scored),
        "away": spread(games, points[:, 1], away, scored, scored),
    }
    blow = (np.abs(y_margin) >= BLOWOUT).astype(float)
    known = np.array([g.known_ord for g in games])
    climate = np.array([blow[known < g.day.toordinal()].mean() if (known < g.day.toordinal()).any()
                        else np.nan for g in games])  # fmt: skip
    actual_pace = np.array([boxes[g.game_id].pace for g in games])
    roll_home, roll_away = np.array([rolling[g.game_id] for g in games]).T

    report: dict[str, Any] = {}
    for label, at in where.items():
        w = weeks[at]
        cell: dict[str, Any] = {
            "games": int(at.sum()),
            "total": {
                n: {**point_scores(total[at], fits[n][at]), **spread_scores(total, spreads[n], at)}
                for n in arms
            },
            "total_48": {
                "raw_rolling_556": point_scores((total * scale)[at], raw[at]),
                **{n: point_scores((total * scale)[at], fits48[n][at]) for n in ARMS},
            },
            "team_points": {
                "chosen": point_scores(
                    np.concatenate([points[at, 0], points[at, 1]]),
                    np.concatenate([home[at], away[at]]),
                ),
                "raw_rolling_556": point_scores(
                    np.concatenate([points[at, 0], points[at, 1]]),
                    np.concatenate([roll_home[at], roll_away[at]]),
                ),
                "home": spread_scores(points[:, 0], team["home"], at),
                "away": spread_scores(points[:, 1], team["away"], at),
            },
            "blowout": {
                "rate": float(blow[at].mean()),
                "mean_forecast": float(team["margin"].tail[at].mean()),
                "brier": float(np.mean((team["margin"].tail[at] - blow[at]) ** 2)),
                "brier_base_rate": float(np.mean((climate[at] - blow[at]) ** 2)),
                "brier_difference": mean_difference(
                    (team["margin"].tail[at] - blow[at]) ** 2 - (climate[at] - blow[at]) ** 2, w
                ),
            },
            "pace": point_scores(actual_pace[at], speed[at]),
            "paired": {},
        }
        for a, b in [(n, "rolling") for n in ("level", *CANDIDATES)] + [
            ("full", "state"), ("full", "players"), *((n, "full") for n in ABLATIONS)
        ]:  # fmt: skip
            cell["paired"][f"{a}_minus_{b}"] = {
                "rmse": dict(
                    paired_bootstrap(total[at], fits[a][at], fits[b][at], w, draws=10000, seed=535)
                ),
                "mae": mean_difference(
                    np.abs(fits[a][at] - total[at]) - np.abs(fits[b][at] - total[at]), w
                ),
                "crps": mean_difference(spreads[a].crps[at] - spreads[b].crps[at], w),
            }
        report[label] = cell

    output.mkdir(parents=True)
    fields = ["total", "home_points", "away_points"]
    header = [
        "game_id", "season", "game_date", "home_team", "away_team", "forecast_clock", "pace",
        "margin", *fields, "p_blowout_20",
        *(f"{f}_p{round(q * 100):02d}" for f in fields for q in QUANTILES),
    ]  # fmt: skip
    with (output / "forecasts.csv").open("x", newline="") as stream:
        out = csv.writer(stream)
        out.writerow(header)
        for i in np.flatnonzero(scored):
            g = games[i]
            both, gap = round(float(t[i]), 4), round(float(margin[i]), 4)
            numbers = [
                speed[i], gap, both, (both + gap) / 2, (both - gap) / 2, team["margin"].tail[i],
                *spreads[chosen].quantiles[i], *team["home"].quantiles[i],
                *team["away"].quantiles[i],
            ]  # fmt: skip
            out.writerow(
                [g.game_id_str, g.season, g.day.isoformat(), g.home_team, g.away_team, "T-30"]
                + [f"{v:.5f}" for v in numbers]
            )
    weekly = weekly_choice(games, total, fits)
    with (output / "weekly_choice.csv").open("x", newline="") as stream:
        out = csv.writer(stream)
        out.writerow(["game_id", "arm", "home_points", "away_points"])
        for i in np.flatnonzero(scored):
            both = float(fits[weekly[i]][i])
            sides = ((both + margin[i]) / 2, (both - margin[i]) / 2)
            out.writerow([games[i].game_id_str, weekly[i], *(f"{v:.5f}" for v in sides)])
    record = {
        "issue": 791,
        "tier": "retrospective_exposed",
        "prospective_claim": False,
        "promoted": False,
        "selected": chosen,
        "dev_search": dev,
        "filter_rates": {
            "order": ["level", "team", "kept_between_seasons"],
            "pace": pace_rates, "score": score_rates, "whistle": whistle_rates,
        },
        "market_input": False,
        "inputs": {"v10_sha256": digest(sealed)},
        "forecasts_sha256": digest(output / "forecasts.csv"),
        "periods": report,
    }  # fmt: skip
    write(output / "results.json", record)
    return record


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("cache", "suite", "data", "sealed", "output"):
        parser.add_argument(f"--{flag}", type=Path, required=True)
    a = parser.parse_args(argv)
    r = run(a.cache, a.suite, a.data, a.sealed, a.output)
    print("selected", r["selected"], r["filter_rates"])
    for label in ("dev", "gold", "silver", "stress"):
        cell = r["periods"][label]
        print(label, cell["games"])
        for n, v in cell["total"].items():
            print(f"  {n:24s} mae {v['mae']:.3f} rmse {v['rmse']:.3f} bias {v['bias']:+.2f} "
                  f"crps {v['crps']:.3f} cov80 {v['coverage']['80']:.3f}")  # fmt: skip
        print("  48:", {n: round(v["mae"], 2) for n, v in cell["total_48"].items()})
        print("  team:", {n: round(cell["team_points"][n]["mae"], 3) for n in ("chosen", "raw_rolling_556")})  # noqa: E501  # fmt: skip
        print("  blowout:", {k: v for k, v in cell["blowout"].items()}, "pace", cell["pace"])
        for n, v in cell["paired"].items():
            print(f"  {n:34s} rmse {v['rmse']['delta_rmse']:+.3f} "
                  f"[{v['rmse']['ci95'][0]:+.3f}, {v['rmse']['ci95'][1]:+.3f}] "
                  f"crps {v['crps']['delta']:+.3f}")  # fmt: skip
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
