"""Offensive and defensive impact one to five seasons ahead (#793, parts 1 and 3).

Protocol: docs/research/m12-horizons-protocol.md.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bil.evaluation.m12_horizon_inputs import Inputs, Season
from bil.evaluation.m12_skill_horizons import Rates, age_curve
from bil.evaluation.m12_totals import mean_difference
from bil.evaluation.sub13_baseline import DEV, STRESS

FloatArray = NDArray[np.float64]
IntArray = NDArray[np.int64]
RIDGE = (4000.0, 8000.0)
KEEP = 0.9  # of last season's rating, as this season's starting point
NEWCOMER = (-1.7, -0.3)  # replacement level, offence and defence (#551)
ARMS = ("carry", "regressed", "aged", "exposure", "box")
HORIZONS = (1, 2, 3, 4, 5)
FIRST_ORIGIN = 2003  # the first rating with a season behind it
SCALE = 1.0  # points per 100 a coefficient is expected to move a rating by
VETERAN = 2000.0
GROUPS = ("veteran", "limited", "newcomer")


def origin(season: int) -> int:
    """The day forecasts for ``season`` are made."""
    return date(season, 12 if season == 2020 else 10, 1).toordinal()


@dataclass(frozen=True)
class Ratings:
    """Rating and recent possessions of every player at the end of each season."""

    value: Mapping[int, FloatArray]  # season -> players x (offence, defence)
    recent: Mapping[int, FloatArray]  # possessions, older seasons halved


def rate_seasons(d: Inputs) -> Ratings:
    n = d.ids.size
    now, recent = np.full((n, 2), np.nan), np.zeros((n, 2))
    value, exposure = {}, {}
    for s, t in d.seasons.items():
        now = now * KEEP
        start = np.where(np.isnan(now[t.players]), NEWCOMER, now[t.players])
        centre = start.T.ravel()
        k = t.players.size
        ridge = np.repeat(RIDGE, k)
        moved = np.linalg.solve(t.gram + np.diag(ridge), t.moment - t.gram @ centre)
        now[t.players] = (centre + moved).reshape(2, k).T
        recent = recent * 0.5
        recent[t.players] += t.possessions.reshape(2, k).T
        value[s], exposure[s] = now.copy(), recent.copy()
    return Ratings(value, exposure)


def known(r: Ratings, season: int) -> NDArray[np.bool_]:
    return np.asarray(~np.isnan(r.value[season][:, 0]))


def carried(r: Ratings, at: int, t: Season) -> FloatArray:
    """The rating from season ``at`` for the target season's players; newcomers at replacement."""
    v = r.value[at][t.players]
    return np.asarray(np.where(np.isnan(v), NEWCOMER, v).T.ravel())


def features(d: Inputs, r: Ratings, rates: Rates, at: int, t: Season, arm: str) -> FloatArray:
    """Season columns x coefficients. Everything is known at the end of season ``at``."""
    who = t.players
    old = known(r, at)[who].astype(np.float64)
    parts: list[FloatArray] = []
    if arm == "carry":
        return np.zeros((2 * who.size, 0))
    level = ARMS.index(arm)
    curve = age_curve(d.birth[who], t.season)
    for side in (0, 1):
        value = np.where(old > 0, r.value[at][who, side], 0.0)
        columns = [value / 3 * old, old, 1 - old]
        if level >= 2:
            columns += [c * old for c in curve.T]
        if level >= 3:
            share = r.recent[at][who, side] / (r.recent[at][who, side] + VETERAN)
            columns += [value / 3 * share, share * old]
        if level >= 4:
            columns += list(rates.recent_z(at)[who].T * old)
        block = np.column_stack(columns)
        empty = np.zeros_like(block)
        parts.append(np.hstack([block, empty] if side == 0 else [empty, block]))
    return np.vstack(parts)


@dataclass
class Fit:
    """Accumulated evidence for a change from the carried rating."""

    gram: FloatArray | None = None
    moment: FloatArray | None = None
    noise: list[float] = field(default_factory=list)

    def add(self, t: Season, x: FloatArray, start: FloatArray) -> None:
        gram, moment = x.T @ t.gram @ x, x.T @ (t.moment - t.gram @ start)
        self.gram = gram if self.gram is None else self.gram + gram
        self.moment = moment if self.moment is None else self.moment + moment
        self.noise.append(t.square / t.rows)

    def solve(self) -> FloatArray:
        if self.gram is None or self.moment is None:
            raise ValueError("no training season")
        ridge = float(np.mean(self.noise)) / SCALE**2
        return np.asarray(np.linalg.solve(self.gram + ridge * np.eye(self.gram.shape[0]), self.moment))  # noqa: E501  # fmt: skip


def training(target: int, horizon: int) -> range:
    """Target seasons a forecast made ``horizon`` seasons before ``target`` may learn from."""
    return range(FIRST_ORIGIN + horizon, target - horizon + 1)


def forecast(d: Inputs, r: Ratings, rates: Rates, target: int, h: int, arm: str) -> tuple[FloatArray, FloatArray]:  # noqa: E501  # fmt: skip
    """Ratings of the target season's players, and the coefficients behind them."""
    t = d.seasons[target]
    start = carried(r, target - h, t)
    if arm == "carry":
        return start, np.zeros(0)
    fit = Fit()
    for s in training(target, h):
        past = d.seasons[s]
        fit.add(past, features(d, r, rates, s - h, past, arm), carried(r, s - h, past))
    beta = fit.solve()
    return start + features(d, r, rates, target - h, t, arm) @ beta, beta


def errors(d: Inputs, target: int, h: int, rating: FloatArray) -> FloatArray:
    """Game-margin errors with the real line-ups. Scoring level and home edge are the origin's."""
    t, before = d.seasons[target], d.seasons[target - h]
    return np.asarray(t.tilt @ np.array(before.level) + t.lineup @ rating - t.margin)


# --- uncertainty --------------------------------------------------------------------------------


def group_of(r: Ratings, at: int, t: Season) -> IntArray:
    """Group number of each season column, offence first."""
    old = known(r, at)[t.players]
    seen = r.recent[at][t.players]
    g = np.where(~old[:, None], 2, np.where(seen >= VETERAN, 0, 1))
    return np.asarray((g + np.array([0, 3])).T.ravel(), dtype=np.int64)


def deviations(t: Season, rating: FloatArray, spread: FloatArray, noise: float) -> tuple[FloatArray, FloatArray]:  # noqa: E501  # fmt: skip
    """Estimated deviation from the forecast, and the part of its variance left unexplained."""
    left = np.linalg.inv(t.gram / noise + np.diag(1 / spread))
    return left @ (t.moment - t.gram @ rating) / noise, np.diag(left)


def spreads(t: Season, rating: FloatArray, group: IntArray, rounds: int = 40) -> tuple[FloatArray, FloatArray]:  # noqa: E501  # fmt: skip
    """Variance of true deviations by group (EM), with the number of players in each."""
    noise = t.square / t.rows
    v = np.full(6, 4.0)
    count = np.bincount(group, minlength=6).astype(np.float64)
    for _ in range(rounds):
        mean, left = deviations(t, rating, v[group], noise)
        v = np.where(count > 0, np.bincount(group, mean**2 + left, minlength=6) / np.maximum(count, 1), v)  # noqa: E501  # fmt: skip
    return v, count


def trajectory(d: Inputs, r: Ratings, rates: Rates, target: int, h: int, arm: str) -> dict[str, Any]:  # noqa: E501  # fmt: skip
    """Predicted spread and its coverage in the target season.

    The spread is averaged over the last six training seasons, weighted by players.
    """
    _, beta = forecast(d, r, rates, target, h, arm)
    total, count = np.zeros(6), np.zeros(6)
    for s in list(training(target, h))[-6:]:
        past = d.seasons[s]
        rating = carried(r, s - h, past)
        if beta.size:
            rating = rating + features(d, r, rates, s - h, past, arm) @ beta
        v, c = spreads(past, rating, group_of(r, s - h, past))
        total, count = total + v * c, count + c
    predicted = total / np.maximum(count, 1)
    t, group = d.seasons[target], group_of(r, target - h, d.seasons[target])
    rating, _ = forecast(d, r, rates, target, h, arm)
    noise = t.square / t.rows
    mean, left = deviations(t, rating, predicted[group], noise)
    sd = np.sqrt(np.maximum(predicted[group] - left, 1e-9))
    enough = t.possessions >= 1000
    return {
        "sd": np.sqrt(predicted).tolist(),
        "inside": np.abs(mean[enough]) <= 1.2816 * sd[enough], "group": group[enough],
    }  # fmt: skip


# --- report -------------------------------------------------------------------------------------


def one(d: Inputs, r: Ratings, rates: Rates, target: int, h: int) -> dict[str, FloatArray]:
    return {a: errors(d, target, h, forecast(d, r, rates, target, h, a)[0]) for a in ARMS}


def compare(cells: Sequence[tuple[FloatArray, FloatArray, IntArray]]) -> dict[str, Any]:
    gap = np.concatenate([a**2 - b**2 for a, b, _ in cells])
    return mean_difference(gap, np.concatenate([w for _, _, w in cells]))


def report(d: Inputs, table: Mapping[tuple[int, int], Mapping[str, FloatArray]]) -> dict[str, Any]:
    def step(a: str, b: str, years: Sequence[int], horizons: Sequence[int]) -> dict[str, Any]:
        return compare([(table[y, h][a], table[y, h][b], d.seasons[y].week) for y in years for h in horizons])  # noqa: E501  # fmt: skip

    chosen, steps = "carry", {}
    for arm in ARMS[1:]:
        steps[arm] = {"against": chosen, **step(arm, chosen, DEV, HORIZONS)}
        if steps[arm]["ci95"][1] < 0:
            chosen = arm
    out: dict[str, Any] = {"chosen": chosen, "development_steps": steps, "periods": {}}
    for label, years in (("dev", DEV), ("stress", STRESS)):
        out["periods"][label] = {
            str(h): {
                "rmse": {a: float(np.sqrt(np.mean(np.concatenate([table[y, h][a] for y in years]) ** 2))) for a in ARMS},  # noqa: E501
                "chosen_minus_carry": step(chosen, "carry", years, (h,)),
            }
            for h in HORIZONS
        }  # fmt: skip
        out["periods"][label]["steps"] = {
            a: step(a, b, years, HORIZONS) for a, b in zip(ARMS[1:], ARMS[:-1], strict=True)
        }
    return out


def coverage(cells: Mapping[tuple[int, int], Mapping[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for label, years in (("dev", DEV), ("stress", STRESS)):
        for h in HORIZONS:
            inside = np.concatenate([cells[y, h]["inside"] for y in years])
            group = np.concatenate([cells[y, h]["group"] for y in years])
            split = defaultdict(float)
            for g in np.unique(group):
                split[f"{GROUPS[g % 3]}_{('offence', 'defence')[g // 3]}"] = float(inside[group == g].mean())  # noqa: E501  # fmt: skip
            out[f"{label}_{h}"] = {"all": float(inside.mean()), "players": int(inside.size), "groups": dict(split),  # noqa: E501
                                   "sd": np.mean([cells[y, h]["sd"] for y in years], axis=0).tolist()}  # fmt: skip
    return out


# --- part 3: first-season impact ----------------------------------------------------------------


def rookie_impact(d: Inputs, r: Ratings, rates: Rates, arm: str) -> dict[str, Any]:
    """Do prospect inputs improve newcomers' impact, with everyone else's forecast fixed?"""
    from bil.evaluation.m12_skill_horizons import (
        FIRST_COHORT,
        ROOKIE_ARMS,
        debuts,
        prospect_design,
    )

    first = debuts(rates)
    years = range(FIRST_COHORT, max(d.seasons) + 1)
    cohorts = {s: d.seasons[s].players[first[d.seasons[s].players] == s] for s in years}
    base = {s: forecast(d, r, rates, s, 1, arm)[0] for s in years}
    error: dict[tuple[int, str], FloatArray] = {}

    def wide(s: int, x: FloatArray) -> FloatArray:
        """Newcomer inputs on the season's columns, offence and defence apart."""
        at = np.searchsorted(d.seasons[s].players, cohorts[s])
        n, k = d.seasons[s].players.size, x.shape[1]
        out = np.zeros((2 * n, 2 * k))
        out[at, :k], out[at + n, k:] = x, x
        return out

    for s in (*DEV, *STRESS):
        for a in ROOKIE_ARMS:
            x = prospect_design(d, cohorts, s, a)
            fit = Fit()
            for past in range(FIRST_COHORT, s):
                fit.add(d.seasons[past], wide(past, x[past]), base[past])
            error[s, a] = errors(d, s, 1, base[s] + wide(s, x[s]) @ fit.solve())
    out: dict[str, Any] = {}
    for label, period in (("dev", DEV), ("stress", STRESS)):
        out[label] = {
            a: compare([(error[s, a], error[s, b], d.seasons[s].week) for s in period])
            for a, b in zip(ROOKIE_ARMS[1:], ROOKIE_ARMS[:-1], strict=True)
        }
    chosen, steps = ROOKIE_ARMS[0], {}
    for a in ROOKIE_ARMS[1:]:
        cells = [(error[s, a], error[s, chosen], d.seasons[s].week) for s in DEV]
        steps[a] = {"against": chosen, **compare(cells)}
        if steps[a]["ci95"][1] < 0:
            chosen = a
    return {"chosen": chosen, "development_steps": steps, "periods": out}
