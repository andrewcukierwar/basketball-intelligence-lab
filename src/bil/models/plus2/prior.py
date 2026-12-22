"""Walk-forward statistical priors and the daily informed refit.

A family supplies ``features(player, season, day)``. The prior regresses single-season
zero-prior RAPM from earlier seasons on those features taken at each season's end, so the
rating of season ``S`` uses labels from seasons before ``S`` only.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import date
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bil.models.plus2 import core
from bil.models.plus2.features import Store

FloatArray = NDArray[np.float64]
Features = Callable[[int, int, int], FloatArray]
# (season, day) -> players, offence prior, defence prior
Prior = Callable[[int, int], tuple[list[int], FloatArray, FloatArray]]
# season, origin day, players, offence, defence, nuisance terms
Fit = tuple[int, int, list[int], FloatArray, FloatArray, FloatArray]

LABEL_MIN_POSSESSIONS = 300.0
PENALTIES = (3.0, 10.0, 30.0, 100.0, 300.0)


class Context:
    """Possessions, player information and the per-season RAPM labels."""

    def __init__(self, poss: core.Possessions, store: Store) -> None:
        self.poss, self.store = poss, store
        self.column = {int(p): i for i, p in enumerate(poss.players)}
        self.labels = core.season_labels(poss)
        self.season_end = {
            s: int(poss.day[poss.season == s].max()) + 1 for s in sorted(self.labels)
        }
        self.game_days = {
            s: sorted(set(poss.day[poss.season == s].tolist())) for s in sorted(self.labels)
        }

    def players(self, season: int, day: int) -> list[int]:
        """Recently active players plus this season's draft class, who have no games yet."""
        rookies = [p for p, (year, _) in self.store.draft.items() if year == season]
        return sorted({*self.store.active(season, day), *rookies})


class SeasonPriors:
    """Weighted ridge from features to the next side's RAPM, refit once per season."""

    def __init__(self, context: Context, features: Features, penalty: float | None = None) -> None:
        self.context, self.features = context, features
        self._samples: dict[int, tuple[FloatArray, FloatArray, FloatArray]] = {}
        self._models: dict[tuple[int, float], tuple[Any, Any]] = {}
        self.penalty = self._choose() if penalty is None else penalty

    def samples(self, season: int) -> tuple[FloatArray, FloatArray, FloatArray]:
        if season not in self._samples:
            theta, exposure = self.context.labels[season]
            n = self.context.poss.players.size
            day = self.context.season_end[season]
            x, y, w = [], [], []
            for i, player in enumerate(self.context.poss.players.tolist()):
                seen = exposure[i] + exposure[n + i]
                if seen < 2 * LABEL_MIN_POSSESSIONS:
                    continue
                x.append(self.features(int(player), season, day))
                y.append((theta[i], theta[n + i]))
                w.append(seen)
            self._samples[season] = np.array(x), np.array(y), np.array(w)
        return self._samples[season]

    def model(self, season: int, penalty: float) -> tuple[Any, Any]:
        key = season, penalty
        if key not in self._models:
            parts = [self.samples(s) for s in self.context.labels if s < season]
            if not parts:
                raise ValueError(f"no labelled season before {season}")
            x = np.concatenate([p[0] for p in parts])
            y = np.concatenate([p[1] for p in parts])
            w = np.concatenate([p[2] for p in parts])
            self._models[key] = (
                core.box_ridge(x, y[:, 0], w, penalty),
                core.box_ridge(x, y[:, 1], w, penalty),
            )
        return self._models[key]

    def _choose(self) -> float:
        """Penalty with the lowest next-season label error over the pre-development seasons."""
        errors = []
        for penalty in PENALTIES:
            total = 0.0
            for season in core.TUNE_SEASONS:
                x, y, w = self.samples(season)
                offense, defense = self.model(season, penalty)
                gap = (core.ridge_predict(offense, x) - y[:, 0]) ** 2
                gap += (core.ridge_predict(defense, x) - y[:, 1]) ** 2
                total += float(np.average(gap, weights=w))
            errors.append(total)
        return PENALTIES[int(np.argmin(errors))]

    def __call__(self, season: int, day: int) -> tuple[list[int], FloatArray, FloatArray]:
        players = self.context.players(season, day)
        x = np.array([self.features(p, season, day) for p in players])
        offense, defense = self.model(season, self.penalty)
        return (
            players,
            np.asarray(core.ridge_predict(offense, x)),
            np.asarray(core.ridge_predict(defense, x)),
        )


class WeeklyCache:
    """Serve the prior computed at the week's first origin, which is never later than ``day``."""

    def __init__(self, prior: Prior) -> None:
        self.prior = prior
        self.cache: dict[tuple[int, int], tuple[list[int], FloatArray, FloatArray]] = {}

    def __call__(self, season: int, day: int) -> tuple[list[int], FloatArray, FloatArray]:
        iso = date.fromordinal(day).isocalendar()
        key = season, iso[0] * 100 + iso[1]
        if key not in self.cache:
            self.cache[key] = self.prior(season, day)
        return self.cache[key]


def _columns(
    context: Context, players: Sequence[int], offense: FloatArray, defense: FloatArray
) -> tuple[FloatArray, NDArray[np.int64]]:
    n = context.poss.players.size
    vector = np.zeros(2 * n)
    column = np.array([context.column.get(p, -1) for p in players], dtype=np.int64)
    known = column >= 0
    vector[column[known]] = offense[known]
    vector[n + column[known]] = defense[known]
    return vector, column


def refit(
    context: Context,
    prior: Prior,
    days: Sequence[tuple[int, int]],
    half_life: float,
    penalties: Sequence[tuple[float, float]],
    target: FloatArray | None = None,
) -> list[list[Fit]]:
    """For each (offence, defence) penalty, the ratings and nuisance terms at every origin."""
    poss = context.poss
    accumulator = core.Accumulator(
        poss, {"y": poss.target() if target is None else target}, half_life
    )
    n = poss.players.size
    out: list[list[Fit]] = [[] for _ in penalties]
    for season, day in days:
        accumulator.advance(day)
        players, offense, defense = prior(season, day)
        center, column = _columns(context, players, offense, defense)
        for k, (lam_o, lam_d) in enumerate(penalties):
            ridge = np.r_[np.full(n, lam_o), np.full(n, lam_d)]
            theta, nuisance = accumulator.solve("y", center, ridge)
            known = column >= 0
            o, d = offense.copy(), defense.copy()
            o[known], d[known] = theta[column[known]], theta[n + column[known]]
            out[k].append((season, day, players, o, d, nuisance))
    return out


def tune_error(
    context: Context,
    fits: Sequence[Fit],
) -> float:
    """Next-origin possession error over the pre-development seasons."""
    n = context.poss.players.size
    scored = []
    for season, day, players, offense, defense, nuisance in fits:
        theta, _ = _columns(context, players, offense, defense)
        scored.append((season, day, theta.reshape(2 * n), nuisance))
    return core.possession_error(context.poss, scored)


def serving_days(context: Context, cadence: int = 1) -> list[tuple[int, int]]:
    """Every ``cadence``-th game day of each forecast season, opening day included."""
    return [
        (s, d) for s in range(2021, core.LAST_SEASON + 1) for d in context.game_days[s][::cadence]
    ]


def tuning_days(context: Context, cadence: int = 7) -> list[tuple[int, int]]:
    return [(s, d) for s in core.TUNE_SEASONS for d in context.game_days[s][::cadence]]


def ratings(
    model_id: str,
    fits: Sequence[Fit],
) -> core.TableRatings:
    tables = {
        day: (np.array(players, dtype=np.int64), offense, defense)
        for _, day, players, offense, defense, _ in fits
    }
    return core.TableRatings(model_id, tables, cold=(-1.0, -1.0))
