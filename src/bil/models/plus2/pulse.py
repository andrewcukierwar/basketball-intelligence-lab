"""PULSE+ v2 (#817): a rolling stacked box prior plus a joint filter on lineup deviations.

PULSE's own form:

* **Prior.** Ridge and three boosted-tree models learn a player's long-run RAPM from his box
  line, cross-fitted so no model saw the player it rates.
* **Filter.** The gap between a player's rating and his prior is a hidden state. Every day's
  possessions update all players jointly through a full covariance matrix, and uncertainty
  grows between days. Settings come from maximum likelihood, not from tuning forecast error.

The variants remove shooting luck from what the filter sees and respond to trades and role changes.
"""

from __future__ import annotations

from collections.abc import Sequence
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import date
from hashlib import sha256
from multiprocessing import get_context
from typing import Any

import lightgbm as lgb
import numpy as np
import xgboost as xgb
from catboost import CatBoostRegressor  # type: ignore[import-untyped]

from bil.models.plus2.data import (
    CONTEXT,
    FIRST_LABEL_SEASON,
    LAST_SEASON,
    FloatArray,
    IntArray,
    Players,
    Possessions,
)
from bil.models.plus2.epm import rookie_line, season_rows, tracking_line
from bil.models.plus2.solver import (
    DecayedTotals,
    Normal,
    TableRatings,
    apply,
    design,
    lineup_sum,
    ridge,
)

FILTER_FIRST = 2014
FIT_SEASONS = (2016, 2020)  # days whose one-step likelihood sets the filter
SERVE_SEASONS = tuple(range(2021, LAST_SEASON + 1))
TARGET_PENALTY = (3000.0, 4500.0)
SEASON_HALF_LIFE = 2.0
MIN_EXPOSURE = 1000.0
EXPOSURE_CAP = 10_000.0
FOLDS = 5
TREES = 500
BLEND = (0.4, 0.2, 0.2, 0.2)  # ridge, LightGBM, XGBoost, CatBoost: PULSE's fixed weights
RIDGE_PENALTY = 50.0
LOW_MINUTES = 250.0
BOX_HALF_LIFE = 365.0
LEVEL_DAYS = 30
ROLE_MINUTES = 10.0
WORKERS = 4
RATES = ("pts", "ast", "tov", "stl", "blk", "oreb", "dreb", "pf", "fta", "ftm", "fg2a", "fg2m",
         "fg3a", "fg3m", "pfd")  # fmt: skip


# --- prior -----------------------------------------------------------------------------


class BoxSums:
    """Additive per-game values: counts less the previous season's league rate."""

    def __init__(self, players: Players) -> None:
        box = players.box
        c = box.column
        poss = np.maximum(c("poss"), 0.0)
        fields = {n: c(n) for n in RATES if not n.startswith("fg2")}
        fields["fg2a"], fields["fg2m"] = c("fga") - c("fg3a"), c("fgm") - c("fg3m")
        use = c("fga") + 0.44 * c("fta") + c("tov")
        raw = np.column_stack([*(fields[n] for n in RATES), use])
        centred = np.empty_like(raw)
        for s in np.unique(box.season):
            at, known = box.season == s, box.season == max(s - 1, int(box.season[0]))
            centred[at] = raw[at] - poss[at, None] * raw[known].sum(0) / poss[known].sum()
        self.values = np.column_stack([centred, poss, c("min"), np.ones(poss.size)])


def box_features(total: FloatArray) -> FloatArray:
    """Rates per 100, minutes share and volume from (weighted) sums."""
    poss, minutes, games = total[:, -3], total[:, -2], total[:, -1]
    rate = 100.0 * total[:, :-3] / (poss + 100.0)[:, None]
    share = minutes / np.maximum(games, 1e-9) / 48.0
    return np.column_stack([rate, share, np.log1p(82.0 * poss / np.maximum(games, 20.0))])


def player_groups(ids: IntArray) -> IntArray:
    """PULSE's fixed cross-fitting groups."""
    return np.array([int(sha256(str(i).encode()).hexdigest(), 16) % FOLDS for i in ids.tolist()])


@dataclass
class Stack:
    """Four models per fold and side, blended with fixed weights."""

    models: list[list[tuple[Any, ...]]]
    level: FloatArray  # exposure-weighted mean prediction, subtracted

    @staticmethod
    def one(model: tuple[Any, ...], x: Any) -> FloatArray:
        linear, fill, light, extreme, cat = model
        parts = (
            apply(linear, np.where(np.isnan(x), fill, x)),
            light.predict(x),
            extreme.predict(xgb.DMatrix(x)),
            cat.predict(x),
        )
        return np.asarray(
            sum(w * np.asarray(p, dtype=float) for w, p in zip(BLEND, parts, strict=True))
        )

    def predict(self, x: Any, group: IntArray) -> FloatArray:
        out = np.zeros((group.size, 2))
        for f in range(FOLDS):
            at = group == f
            if at.any():
                for side in (0, 1):
                    out[at, side] = self.one(self.models[f][side], x[at])
        return out - self.level


def fit_stack(x: Any, y: FloatArray, w: FloatArray, group: IntArray) -> Stack:
    w = w / w.mean()
    models: list[list[tuple[Any, ...]]] = []
    for f in range(FOLDS):
        at = group != f
        fill = np.nan_to_num(np.nanmean(x[at], axis=0))
        full = np.where(np.isnan(x[at]), fill, x[at]).astype(float)
        sides = []
        for side in (0, 1):
            t = y[at, side]
            light = lgb.train(
                {"objective": "regression", "learning_rate": 0.03, "num_leaves": 15,
                 "min_data_in_leaf": 50, "feature_fraction": 0.8, "bagging_fraction": 0.8,
                 "bagging_freq": 1, "lambda_l2": 1.0, "deterministic": True, "num_threads": 1,
                 "verbosity": -1, "seed": 2023},
                lgb.Dataset(x[at], t, weight=w[at]), TREES,
            )  # fmt: skip
            extreme = xgb.train(
                {"eta": 0.03, "max_depth": 4, "min_child_weight": 50, "subsample": 0.8,
                 "colsample_bytree": 0.8, "lambda": 1.0, "tree_method": "hist", "nthread": 1,
                 "seed": 2023},
                xgb.DMatrix(x[at], t, weight=w[at]), TREES,
            )  # fmt: skip
            cat = CatBoostRegressor(
                iterations=TREES, learning_rate=0.03, depth=4, l2_leaf_reg=3, thread_count=1,
                random_seed=2023, verbose=False, allow_writing_files=False,
            ).fit(x[at], t, sample_weight=w[at])  # fmt: skip
            sides.append((ridge(full, t, w[at], RIDGE_PENALTY), fill, light, extreme, cat))
        models.append(sides)
    return Stack(models, np.zeros(2))


# --- filter ----------------------------------------------------------------------------


@dataclass(frozen=True)
class Dynamics:
    """Variances in (points per 100)^2 and pulls toward the prior, each (offence, defence)."""

    noise: float = 14_060.0
    start: tuple[float, float] = (1.30, 1.34)
    daily: tuple[float, float] = (8.97e-4, 0.0)
    offseason: tuple[float, float] = (0.0, 0.254)
    revert: float = 0.0  # share of the deviation dropped at a season boundary
    pull: float = 0.0  # share of the deviation dropped per 30 days in season
    trade_reset: float = 0.0  # share dropped when a player changes team
    trade: float = 0.0  # variance added then
    role: float = 0.0  # variance added when minutes shift


REPLICA = Dynamics()  # the replica's published fit


def update(
    mean: FloatArray, cov: FloatArray, at: IntArray, info: FloatArray, score: FloatArray
) -> tuple[FloatArray, FloatArray, float]:
    """Exact Gaussian update from X'X/R and X'z/R on the states ``at``.

    Returns the new mean and covariance and the part of the log likelihood that depends on
    the states: ``logdet(I + A P) - g' P (I + A P)^-1 g`` with ``g = X'(z - X mean) / R``.
    """
    block = cov[:, at]
    inner = block[at]
    left = np.eye(at.size) + info @ inner
    gap = score - info @ mean[at]
    solved = np.linalg.solve(left, np.column_stack([gap, info @ block.T]))
    new = mean + block @ solved[:, 0]
    down = cov
    down -= block @ solved[:, 1:]  # in place: the caller replaces its matrix
    _, logdet = np.linalg.slogdet(left)
    fit = float(gap @ inner @ solved[:, 0])
    return new, down, float(logdet) - fit


def recent_level(
    day: int, opener: int, now: list[tuple[int, float, int]],
    carry: list[tuple[int, float, int]], first: float,
) -> float:  # fmt: skip
    """Mean residual before ``day`` from (day, sum, rows) of this season and the last."""
    used = [h for h in now if h[0] >= day - LEVEL_DAYS]
    missing = LEVEL_DAYS - (day - opener)
    if carry and missing > 0:
        used += [h for h in carry if h[0] > carry[-1][0] - missing]
    return sum(h[1] for h in used) / sum(h[2] for h in used) if used else first


class Pipeline:
    def __init__(self, poss: Possessions, players: Players) -> None:
        self.poss, self.players = poss, players
        self.n, self.size = poss.players.size, players.ids.size
        self.group = player_groups(players.ids)
        self.sums = BoxSums(players)
        self.season_data = season_rows(players)
        first = np.full(self.size, 9999)
        np.minimum.at(first, players.box.player, players.box.season)
        self.first_season = first
        seasons = np.unique(poss.season)
        level = (poss.season[:, None] == seasons[None]).astype(float)
        self.fixed = 1 + len(CONTEXT)
        self.extra = np.column_stack([poss.context, poss.playoff, level])
        self.extra_penalty = np.r_[np.full(self.fixed, 1e-3), np.full(seasons.size, 1e-3)]
        self.targets, self.coefficients, self.rookies = self._long_run()
        self.days = {
            s: np.unique(poss.day[poss.season == s]).tolist()
            for s in range(FILTER_FIRST, LAST_SEASON + 1)
        }
        self.events = self._events()

    # --- long-run target -------------------------------------------------------------------

    def _long_run(self) -> tuple[dict[int, Any], dict[int, FloatArray], dict[int, Any]]:
        """Season t -> RAPM over earlier seasons, weights halving every two seasons.

        Also the context coefficients of that fit, and first-season labels of each debut class.
        """
        poss, n = self.poss, self.n
        regular = (~poss.playoff).astype(float)
        penalty = np.repeat(TARGET_PENALTY, n)
        run = Normal(poss, poss.y, regular, self.extra, None)
        run.advance(_start(FIRST_LABEL_SEASON))
        run.gram[:], run.moment[:] = 0.0, 0.0
        targets, coefficients, rookies = {}, {}, {}
        old_gram, old_moment = run.gram.copy(), run.moment.copy()
        for season in range(FIRST_LABEL_SEASON, LAST_SEASON):
            run.advance(_start(season + 1))
            alone = Normal(poss, poss.y, regular, self.extra, None)
            alone.gram, alone.moment = run.gram - old_gram, run.moment - old_moment
            theta, _, _ = alone.solve(np.zeros(2 * n), penalty, self.extra_penalty)
            seen = alone.exposure.reshape(2, n).T
            value = theta.reshape(2, n).T
            value = value - np.sum(value * seen, axis=0) / seen.sum(axis=0)
            rookies[season] = value, seen.min(axis=1)
            if season + 1 >= FILTER_FIRST:
                theta, level, _ = run.solve(np.zeros(2 * n), penalty, self.extra_penalty)
                seen = run.exposure.reshape(2, n).T
                value = theta.reshape(2, n).T
                value = value - np.sum(value * seen, axis=0) / seen.sum(axis=0)
                targets[season + 1] = value, seen.min(axis=1)
                coefficients[season + 1] = level[: self.fixed]
            keep = 0.5 ** (1.0 / SEASON_HALF_LIFE)
            run.gram *= keep
            run.moment *= keep
            old_gram, old_moment = run.gram.copy(), run.moment.copy()
        return targets, coefficients, rookies

    # --- rolling prior ---------------------------------------------------------------------

    def _tracking(self, season: int) -> FloatArray:
        parts = []
        for rows in (self.players.track, self.players.matchup):
            at = (rows.season == season) & ~rows.playoff
            parts.append(np.zeros((self.size, rows.values.shape[1])))
            np.add.at(parts[-1], rows.player[at], rows.values[at])
        who, _, of, values = self.season_data
        at = of == season - 1  # season totals lag a season when served
        total = np.zeros((self.size, values.shape[1]))
        np.add.at(total, who[at], values[at])
        return _mask(parts[0], parts[1], total)

    def prior(self, rich: bool) -> dict[int, FloatArray]:
        """Origin -> centred prior from games before it. Season t uses models of parent t."""
        players, box, of = self.players, self.players.box, self.players.of_panel
        regular = ~box.playoff
        rows = {}
        for k in range(FIRST_LABEL_SEASON, LAST_SEASON):
            at = regular & (box.season == k)
            total = np.zeros((self.size, self.sums.values.shape[1]))
            np.add.at(total, box.player[at], self.sums.values[at])
            x = box_features(total)
            if rich:
                x = np.concatenate([x, self._tracking(k)], axis=1)
            rows[k] = x.astype(np.float32), total[:, -2]

        def rows_for(t: int) -> tuple[Any, FloatArray, FloatArray, IntArray]:
            label, seen = np.zeros((self.size, 2)), np.zeros(self.size)
            label[of], seen[of] = self.targets[t]
            x, w, who = [], [], []
            for k in range(FIRST_LABEL_SEASON, t):
                keep = np.flatnonzero((rows[k][1] >= 100.0) & (seen >= MIN_EXPOSURE))
                x.append(rows[k][0][keep])
                w.append(np.full(keep.size, 0.5 ** ((t - 1 - k) / SEASON_HALF_LIFE)))
                who.append(keep)
            people, weight = np.concatenate(who), np.concatenate(w)
            budget = np.bincount(people, weights=weight, minlength=self.size)
            weight = weight / budget[people] * np.minimum(seen[people], EXPOSURE_CAP)
            return np.concatenate(x), label[people], weight, self.group[people]

        # Processes, because CatBoost does not release the interpreter lock while fitting.
        with ProcessPoolExecutor(WORKERS, get_context("spawn")) as pool:
            jobs = zip(*(rows_for(t) for t in self.days), strict=True)
            stacks = dict(zip(self.days, pool.map(fit_stack, *jobs), strict=True))
        values = self.sums.values * regular[:, None]
        state = DecayedTotals(
            box.player, box.day, values, np.full(values.shape[1], BOX_HALF_LIFE), self.size
        )
        minutes = DecayedTotals(
            box.player, box.day, values[:, -2:-1], np.array([BOX_HALF_LIFE]), self.size
        )
        track = [
            DecayedTotals(r.player, r.day, r.values, np.full(r.values.shape[1], 365.0), self.size)
            for r in (players.track, players.matchup)
        ]
        who, when, _, totals = self.season_data
        seasonal = DecayedTotals(who, when, totals, np.full(totals.shape[1], 365.0), self.size)
        out = {}
        for season, days in self.days.items():
            entry = self._entry(season, rich)
            last = np.zeros(self.size)
            at = regular & (box.season == season - 1)
            np.add.at(last, box.player[at], values[at, -3])
            inputs, minutes_now = [], []
            for day in days:
                x = box_features(state.advance(day))
                if rich:
                    x = np.concatenate(
                        [x, _mask(track[0].advance(day), track[1].advance(day),
                                  seasonal.advance(day))], axis=1,
                    )  # fmt: skip
                minutes_now.append(minutes.advance(day)[:, 0].copy())
                inputs.append(x[minutes_now[-1] > 1.0].astype(np.float32))
            who_day = np.concatenate([np.flatnonzero(m > 1.0) for m in minutes_now])
            scored = stacks[season].predict(np.concatenate(inputs), self.group[who_day])
            ends = np.cumsum([len(x) for x in inputs])
            for day, m, part in zip(days, minutes_now, np.split(scored, ends[:-1]), strict=True):
                known = np.flatnonzero(m > 1.0)
                raw = np.zeros((self.size, 2))
                raw[known] = part
                span = slice(*np.searchsorted(box.day, [_start(season), day]))
                weight = np.bincount(
                    box.player[span], weights=values[span, -3], minlength=self.size
                )
                if weight.sum() < 20_000:  # the first days lean on last season's possessions
                    weight = weight + last
                raw[known] -= weight[known] @ raw[known] / weight[known].sum()
                trust = np.minimum(m / LOW_MINUTES, 1.0)[:, None]
                value = trust * raw + (1.0 - trust) * entry
                out[day] = value - weight @ value / weight.sum()
        return out

    def _entry(self, season: int, rich: bool) -> FloatArray:
        """The value of a player with few minutes, from earlier debut classes."""
        of = self.players.of_panel
        x, y, w = [], [], []
        for t in range(FIRST_LABEL_SEASON, season):
            label, seen = self.rookies[t]
            keep = (self.first_season[of] == t) & (seen >= 100.0)
            x.append(rookie_line(self.players, t)[of[keep]])
            y.append(label[keep])
            w.append(seen[keep])
        target, weight = np.concatenate(y), np.concatenate(w)
        if not rich:
            return np.repeat((weight @ target / weight.sum())[None], self.size, axis=0)
        line = rookie_line(self.players, season)
        return np.column_stack(
            [apply(ridge(np.concatenate(x), target[:, k], weight, 20.0), line) for k in (0, 1)]
        )

    # --- events ----------------------------------------------------------------------------

    def _events(self) -> dict[int, tuple[IntArray, IntArray]]:
        """Day -> panel players whose team, or minutes level, changed by that game.

        A trade is known when the player suits up. A role change compares the last five games
        with the twenty before, so it uses earlier games only.
        """
        box = self.players.box
        minutes = box.column("min")
        panel = np.full(self.size, -1)
        panel[self.players.of_panel] = np.arange(self.n)
        order = np.lexsort((box.day, box.player))
        trades: dict[int, list[int]] = {}
        roles: dict[int, list[int]] = {}
        start = 0
        for stop in [*(np.flatnonzero(np.diff(box.player[order])) + 1).tolist(), order.size]:
            rows = order[start:stop]
            start = stop
            who = int(panel[box.player[rows[0]]])
            if who < 0:
                continue
            total = np.r_[0.0, np.cumsum(minutes[rows])]
            for j in (np.flatnonzero(np.diff(box.team[rows])) + 1).tolist():
                trades.setdefault(int(box.day[rows[j]]), []).append(who)
            k = np.arange(25, rows.size)
            shift = (total[k] - total[k - 5]) / 5.0 - (total[k - 5] - total[k - 25]) / 20.0
            on = np.abs(shift) > ROLE_MINUTES
            for i in np.flatnonzero(on & ~np.r_[False, on[:-1]]).tolist():
                roles.setdefault(int(box.day[rows[25 + i]]), []).append(who)
        empty: list[int] = []
        return {
            d: (
                np.unique(trades.get(d, empty)).astype(int),
                np.unique(roles.get(d, empty)).astype(int),
            )
            for d in {*trades, *roles}
        }

    # --- filter ----------------------------------------------------------------------------

    def observe(
        self, prior: dict[int, FloatArray], response: FloatArray
    ) -> dict[int, tuple[Any, ...]]:
        """Day -> (players on court, X'X, X'z, z'z, rows), with z net of level and prior.

        The league level is the mean residual of the season's previous 30 days. Until 30 days
        have passed, the last weeks of the previous regular season make up the difference.
        """
        poss, n, of = self.poss, self.n, self.players.of_panel
        out: dict[int, tuple[Any, ...]] = {}
        carry: list[tuple[int, float, int]] = []
        for season, days in self.days.items():
            gamma = self.coefficients[season]
            now: list[tuple[int, float, int]] = []
            regular: list[tuple[int, float, int]] = []
            for day in days:
                lo, hi = poss.rows(day, day + 1)
                table = prior[day][of]
                z = response[lo:hi] - self.extra[lo:hi, : self.fixed] @ gamma
                z = z - lineup_sum(poss, lo, hi, table[:, 0], table[:, 1])
                level = recent_level(day, days[0], now, carry, float(z.mean()))
                now.append((day, float(z.sum()), z.size))
                if not poss.playoff[lo]:
                    regular.append(now[-1])
                z = z - level
                x = design(poss, lo, hi, np.zeros((hi - lo, 1))).tocsc()[:, : 2 * n]
                at = np.flatnonzero(np.diff(x.indptr))
                small = x[:, at]
                out[day] = (
                    at, np.asarray((small.T @ small).todense()), small.T @ z, float(z @ z), z.size
                )  # fmt: skip
            carry = regular
        return out

    def run(
        self, seen: dict[int, tuple[Any, ...]], dynamics: Dynamics, last: int,
        serve: bool = False,
    ) -> tuple[float, dict[int, tuple[FloatArray, FloatArray]]]:  # fmt: skip
        """Log likelihood over ``FIT_SEASONS`` and, if asked, dated deviations and variances."""
        n, d = self.n, dynamics
        start, daily, jump = (np.repeat(v, n) for v in (d.start, d.daily, d.offseason))
        mean, var = np.zeros(2 * n), start.copy()
        met = np.zeros(2 * n, dtype=bool)
        total, before = 0.0, None
        out: dict[int, tuple[FloatArray, FloatArray]] = {}
        for season in (s for s in self.days if s <= last):
            days = self.days[season]
            # Bookkeeping only: which states need covariances this season. Everyone else drifts
            # by the same rules below, so knowing who appears later changes no estimate.
            people = np.unique(np.concatenate([seen[day][0] % n for day in days]))
            cohort = np.r_[people, people + n]
            place = np.full(2 * n, -1)
            place[cohort] = np.arange(cohort.size)
            cov = np.diag(var[cohort])
            state = mean[cohort].copy()
            for i, day in enumerate(days):
                gap = 0 if before is None else day - before
                old = met[cohort]
                grow = np.zeros(cohort.size)
                if i == 0 and before is not None:
                    keep = np.where(old, 1.0 - d.revert, 1.0)
                    mean[:] = np.where(met, mean * (1.0 - d.revert), mean)
                    var[:] = np.where(met, var * (1.0 - d.revert) ** 2 + jump, var)
                    grow += old * jump[cohort]
                else:
                    fade = (1.0 - d.pull) ** (gap / 30.0)
                    keep = np.where(old, fade, 1.0)
                    mean[:] = np.where(met, mean * fade, mean)
                    var[:] = np.where(met, var * fade**2, var)
                grow += old * daily[cohort] * gap
                if (keep != 1.0).any():
                    state = state * keep
                    cov *= keep[:, None] * keep[None]
                if i % 10 == 0:
                    cov = (cov + cov.T) / 2.0  # rounding only
                var[:] = np.where(met, var + daily * gap, var)
                cov[np.diag_indices_from(cov)] += grow
                if serve:
                    out[day] = self._table(mean, var, state, cov, place)
                trades, roles = self.events.get(day, (np.empty(0, int), np.empty(0, int)))
                for who, reset, extra in ((trades, d.trade_reset, d.trade), (roles, 0.0, d.role)):
                    if not who.size or (reset == 0.0 and extra == 0.0):
                        continue
                    rows = place[np.r_[who, who + n]]
                    rows = rows[rows >= 0]
                    rows = rows[met[cohort[rows]]]
                    state[rows] *= 1.0 - reset
                    cov[rows] *= 1.0 - reset
                    cov[:, rows] *= 1.0 - reset
                    cov[rows, rows] += extra
                at, gram, moment, square, count = seen[day]
                here = place[at]
                info, score = gram / d.noise, moment / d.noise
                rest = (
                    square / d.noise - 2.0 * score @ state[here] + state[here] @ info @ state[here]
                )
                state, cov, part = update(state, cov, here, info, score)
                if FIT_SEASONS[0] <= season <= FIT_SEASONS[1]:
                    total -= 0.5 * (count * np.log(d.noise) + rest + part)
                met[at] = True
                before = day
            mean[cohort], var[cohort] = state, np.diag(cov)
        return total, out

    def _table(
        self, mean: FloatArray, var: FloatArray, state: FloatArray, cov: FloatArray,
        place: IntArray,
    ) -> tuple[FloatArray, FloatArray]:  # fmt: skip
        """Deviation per side and the variance of the total, for every panel player."""
        n = self.n
        value = mean.copy()
        own = place >= 0
        value[own] = state[place[own]]
        spread = var[:n] + var[n:]
        inside = np.flatnonzero(own[:n])
        o, d = place[inside], place[inside + n]
        spread[inside] = cov[o, o] + cov[d, d] + 2.0 * cov[o, d]
        return value.reshape(2, n).T, spread

    def fit(
        self, seen: dict[int, tuple[Any, ...]], begin: Dynamics, grids: dict[str, Sequence[Any]],
        rounds: int, log: dict[str, float],
    ) -> Dynamics:  # fmt: skip
        """Coordinate search on the likelihood of 2016-17 to 2020-21, from 2014-15 on."""
        best = begin
        score = self.run(seen, best, FIT_SEASONS[1])[0]
        log["begin"] = score
        for _ in range(rounds):
            start = best
            for name, grid in grids.items():
                options = [replace(best, **{name: v}) for v in grid]
                with ThreadPoolExecutor(WORKERS) as pool:
                    found = list(pool.map(lambda o: self.run(seen, o, FIT_SEASONS[1])[0], options))
                log.update({f"{name}={v}": f for v, f in zip(grid, found, strict=True)})
                top = int(np.argmax(found))
                if found[top] > score:
                    best, score = options[top], found[top]
            if best == start:
                break
        log["best"] = score
        return best


def _mask(track: FloatArray, match: FloatArray, season: FloatArray) -> FloatArray:
    out = np.concatenate(tracking_line(track, match, season), axis=1)
    out[track[:, 0] < 60.0 * 100.0] = np.nan  # under 100 tracked minutes
    return out


def _start(season: int) -> int:
    return date(season, 10, 14).toordinal() if season != 2020 else date(2020, 11, 1).toordinal()


def _pairs(offense: Sequence[float], defense: Sequence[float]) -> list[tuple[float, float]]:
    return [(o, d) for o in offense for d in defense]


VARIANCE_GRIDS: dict[str, Sequence[Any]] = {
    "start": _pairs((0.5, 1.0, 2.0, 4.0), (0.5, 1.0, 2.0, 4.0)),
    "offseason": _pairs((0.0, 0.1, 0.3, 0.9), (0.0, 0.1, 0.3, 0.9)),
    "daily": _pairs((0.0, 3e-4, 1e-3, 3e-3), (0.0, 3e-4, 1e-3, 3e-3)),
}
ANCHOR_GRIDS: dict[str, Sequence[Any]] = {
    "revert": (0.0, 0.1, 0.25, 0.5, 0.75),
    "pull": (0.0, 0.01, 0.03, 0.08, 0.2),
}
EVENT_GRIDS: dict[str, Sequence[Any]] = {
    "trade_reset": (0.0, 0.25, 0.5, 0.75, 1.0),
    "trade": (0.0, 0.1, 0.3, 1.0, 3.0),
    "role": (0.0, 0.05, 0.15, 0.5, 1.5),
}


def build(poss: Possessions, players: Players) -> tuple[dict[str, TableRatings], dict[str, Any]]:
    pipe = Pipeline(poss, players)
    priors = {"plain": pipe.prior(False), "rich": pipe.prior(True)}
    seen = {k: pipe.observe(v, poss.y) for k, v in priors.items()}
    seen["luck"] = pipe.observe(priors["rich"], poss.y_luck)
    past = poss.season < FIT_SEASONS[0]
    quiet = replace(
        REPLICA, noise=REPLICA.noise * float(poss.y_luck[past].var() / poss.y[past].var())
    )
    log: dict[str, dict[str, float]] = {k: {} for k in ("events", "full")}
    events = pipe.fit(seen["rich"], REPLICA, EVENT_GRIDS, 1, log["events"])
    full = pipe.fit(
        seen["luck"],
        replace(quiet, trade_reset=events.trade_reset, trade=events.trade, role=events.role),
        {**VARIANCE_GRIDS, **ANCHOR_GRIDS, **EVENT_GRIDS}, 1, log["full"],
    )  # fmt: skip
    #: arm -> (prior, observations, filter settings)
    arms = {
        "native_replica": ("plain", "plain", REPLICA),
        "data_refresh": ("rich", "rich", REPLICA),
        "luck": ("rich", "luck", quiet),
        "events": ("rich", "rich", events),
        "full": ("rich", "luck", full),
    }
    with ThreadPoolExecutor(WORKERS) as pool:
        runs = {
            name: pool.submit(pipe.run, seen[p], d, LAST_SEASON, True)
            for name, (_, p, d) in arms.items()
        }
    box, of = players.box, players.of_panel
    ratings, spread = {}, {}
    for name, (which, _, _) in arms.items():
        deviation = runs[name].result()[1]
        table, cold, sds = {}, {}, []
        for season in SERVE_SEASONS:
            label, weight = pipe.rookies[season - 1]
            low = (weight > 50) & (weight < 1500)
            fringe = label[low].T @ weight[low] / weight[low].sum()
            rookies = [players.index[p] for p, (y, _) in players.draft.items() if y == season]
            for day in pipe.days[season]:
                value = priors[which][day].copy()
                extra, variance = deviation[day]
                value[of] += extra
                listed = np.zeros(players.ids.size, dtype=bool)
                listed[box.player[(box.season >= season - 1) & (box.day < day)]] = True
                if which == "rich":
                    listed[rookies] = True
                table[day] = players.ids[listed], value[listed, 0], value[listed, 1]
                cold[day] = float(fringe[0]), float(fringe[1])
                sds.append(float(np.sqrt(variance[listed[of]]).mean()))
        ratings[name] = TableRatings(f"pulse_native_{name}", table, cold)
        spread[name] = float(np.mean(sds))
    audit = {
        "tuned": {k: d.__dict__ for k, (_, _, d) in arms.items()},
        "log_likelihood": log,
        "mean_posterior_sd": spread,
        "input_hashes": players.hashes,
    }
    return ratings, audit
