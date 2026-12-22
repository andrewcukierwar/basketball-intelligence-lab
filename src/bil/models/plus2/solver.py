"""Linear algebra and rating tables for the Plus v2 refits.

A caller supplies its own response, row weights, context columns, prior means and penalties.
Nothing here defaults to a modelling choice of any family. An origin on day ``t`` uses rows
dated before ``t``. Offence and defence are points per 100, positive good on both sides.
"""

from __future__ import annotations

import bisect
import copy
import hashlib
from collections.abc import Mapping
from datetime import date
from typing import Any

import numpy as np
from scipy import sparse  # type: ignore[import-untyped]
from scipy.linalg import solve_triangular  # type: ignore[import-untyped]

from bil.evaluation.m11_ratings import RatingSnapshot
from bil.models.plus2.data import FloatArray, IntArray, Possessions


def lineup_sum(
    poss: Possessions, lo: int, hi: int, offense: FloatArray, defense: FloatArray
) -> FloatArray:
    """Share-weighted offence minus defence values (panel columns) for rows ``lo:hi``."""
    a, b = int(poss.start[lo]), int(poss.start[hi])
    owner = np.repeat(np.arange(hi - lo), np.diff(poss.start[lo : hi + 1]))
    value = offense[poss.offense[a:b]].sum(axis=1) - defense[poss.defense[a:b]].sum(axis=1)
    return np.bincount(owner, weights=value * poss.share[a:b], minlength=hi - lo)


def design(poss: Possessions, lo: int, hi: int, extra: Any) -> Any:
    """[offence players | minus defence players | extra] for rows ``lo:hi``."""
    n, width = hi - lo, poss.players.size
    a, b = int(poss.start[lo]), int(poss.start[hi])
    owner = np.repeat(np.repeat(np.arange(n), np.diff(poss.start[lo : hi + 1])), 10)
    columns = np.concatenate([poss.offense[a:b], poss.defense[a:b] + width], axis=1)
    share = np.repeat(poss.share[a:b], 10) * np.tile(np.r_[np.ones(5), -np.ones(5)], b - a)
    people = sparse.csr_matrix((share, (owner, columns.ravel())), shape=(n, 2 * width))
    return sparse.hstack([people, sparse.csr_matrix(extra)], format="csr")


class Normal:
    """Running X'WX and X'Wy, optionally decayed by calendar days.

    ``y`` may hold several responses as columns; every solve then returns one column each.
    """

    def __init__(
        self,
        poss: Possessions,
        y: FloatArray,
        weight: FloatArray,
        extra: Any,
        half_life: float | None,
        first_day: int = 0,
    ) -> None:
        self.poss, self.y, self.weight = poss, y, weight
        self.extra = sparse.csr_matrix(extra)
        self.half_life = half_life
        self.people = 2 * poss.players.size
        width = self.people + self.extra.shape[1]
        self.gram = np.zeros((width, width))
        self.moment = np.zeros((width, *y.shape[1:]))
        self.cursor = poss.rows(first_day, first_day)[0]
        self.day: int | None = None

    def advance(self, day: int) -> None:
        """Absorb every row dated before ``day``."""
        if self.day is not None and day < self.day:
            raise ValueError("origins must move forward")
        if self.half_life is not None and self.day is not None:
            factor = 0.5 ** ((day - self.day) / self.half_life)
            self.gram *= factor
            self.moment *= factor
        self.day = day
        end = int(np.searchsorted(self.poss.day, day, side="left"))
        step = 200_000
        for lo in range(self.cursor, end, step):
            hi = min(lo + step, end)
            x = design(self.poss, lo, hi, self.extra[lo:hi])
            w = self.weight[lo:hi]
            if self.half_life is not None:
                w = w * 0.5 ** ((day - self.poss.day[lo:hi]) / self.half_life)
            product = (x.T @ sparse.diags(w) @ x).tocoo()
            self.gram[product.row, product.col] += product.data
            y = self.y[lo:hi]
            self.moment += x.T @ (w * y if y.ndim == 1 else w[:, None] * y)
        self.cursor = max(self.cursor, end)

    def minus(self, earlier: Normal) -> Normal:
        """The rows this has absorbed and ``earlier`` has not (undecayed accumulators)."""
        if self.half_life is not None or earlier.half_life is not None:
            raise ValueError("windows need undecayed accumulators")
        out = copy.copy(self)
        out.gram, out.moment = self.gram - earlier.gram, self.moment - earlier.moment
        return out

    @property
    def exposure(self) -> FloatArray:
        """Weighted squared shares per player column, offence then defence."""
        return np.asarray(np.diag(self.gram)[: self.people]).copy()

    def solve(
        self,
        prior: FloatArray,
        penalty: FloatArray,
        extra_penalty: FloatArray,
        min_exposure: float = 1.0,
        variance: bool = False,
    ) -> tuple[FloatArray, FloatArray, FloatArray | None]:
        """Ridge toward ``prior``. Players below ``min_exposure`` stay at their prior.

        Returns player values, extra values and, if asked, three rows of the inverse per
        player: offence variance, defence variance and their covariance.
        """
        active = np.flatnonzero(self.exposure >= min_exposure)
        keep = np.r_[active, np.arange(self.people, len(self.moment))]
        center = np.r_[prior, np.zeros(len(self.moment) - self.people)]
        nonzero = np.flatnonzero(center)
        shift = self.gram[np.ix_(keep, nonzero)] @ center[nonzero]
        many = self.moment.ndim == 2
        residual = self.moment[keep] - (shift[:, None] if many else shift)
        system = self.gram[np.ix_(keep, keep)]
        system[np.diag_indices_from(system)] += np.r_[penalty[active], extra_penalty]
        # NumPy's factorization on purpose: scipy 1.18.1 ``cho_factor`` with Accelerate
        # corrupted memory on systems of 3,000 or more unknowns.
        lower = np.linalg.cholesky(system)
        half = solve_triangular(lower, residual, lower=True, check_finite=False)
        step = solve_triangular(lower, half, lower=True, trans="T", check_finite=False)
        if not np.isfinite(step).all():
            raise ValueError("non-finite solution")
        theta = np.repeat(prior[:, None], self.moment.shape[1], 1) if many else prior.copy()
        theta[active] += step[: active.size]
        spread = None
        if variance:
            root = solve_triangular(lower, np.eye(keep.size), lower=True, check_finite=False)
            n = self.people // 2
            prior_only = np.where(penalty > 0, 1.0 / np.maximum(penalty, 1e-12), np.inf)
            spread = np.vstack([prior_only.reshape(2, n), np.zeros(n)])
            side, person = active // n, active % n
            spread[side, person] = np.sum(root**2, axis=0)[: active.size]
            both, o, d = np.intersect1d(
                person[side == 0], person[side == 1], assume_unique=True, return_indices=True
            )
            o, d = np.flatnonzero(side == 0)[o], np.flatnonzero(side == 1)[d]
            spread[2, both] = np.einsum("ij,ij->j", root[:, o], root[:, d])
        return theta, step[active.size :], spread


def weight_evidence(
    normal: Normal, value: FloatArray, fixed: FloatArray, penalty: float
) -> tuple[FloatArray, FloatArray]:
    """Precision and score that a block of possessions gives weights ``w``.

    A player-side's value is ``fixed + value @ w`` plus a residual with ridge ``penalty``.
    Residuals and context are integrated out, so ``w`` follows from ``solve(precision, score)``.
    """
    people = normal.people
    active = np.flatnonzero(normal.exposure > 0.0)
    keep = np.r_[active, np.arange(people, len(normal.moment))]
    moment = normal.moment - normal.gram[:, :people] @ fixed
    system = normal.gram[np.ix_(keep, keep)]
    system[np.diag_indices_from(system)] += np.repeat(
        [penalty, 1e-3], [active.size, keep.size - active.size]
    )
    cross = normal.gram[np.ix_(keep, active)] @ value[active]
    solved = np.linalg.solve(system, np.column_stack([cross, moment[keep]]))
    precision = value[active].T @ cross[: active.size] - cross.T @ solved[:, :-1]
    score = value[active].T @ moment[active] - cross.T @ solved[:, -1]
    return (precision + precision.T) / 2.0, score


def next_error(
    poss: Possessions, y: FloatArray, season: int, blocks: list[tuple[int, int, FloatArray]]
) -> tuple[float, int]:
    """Squared error of lineup-plus-context predictions after removing the season's mean gap.

    ``blocks`` are (lo, hi, prediction) for the possessions each origin forecasts. Returns the
    sum and count. Removing one mean per season keeps league scoring level out of the choice.
    """
    gaps = np.concatenate([y[lo:hi] - pred for lo, hi, pred in blocks])
    if not gaps.size:
        raise ValueError(f"nothing to score in {season}")
    return float(np.sum((gaps - gaps.mean()) ** 2)), gaps.size


def ridge(
    x: FloatArray, y: FloatArray, weight: FloatArray, penalty: float | FloatArray
) -> tuple[FloatArray, float, FloatArray, FloatArray]:
    """Weighted ridge on standardized columns with a free intercept.

    ``penalty`` is relative to unit-mean weights, so it reads as a number of average rows.
    It may differ by column.
    """
    weight = weight / weight.mean()
    center = np.average(x, axis=0, weights=weight)
    scale = np.sqrt(np.average((x - center) ** 2, axis=0, weights=weight))
    scale[scale < 1e-12] = 1.0
    z = (x - center) / scale
    level = float(np.average(y, weights=weight))
    gram = z.T @ (z * weight[:, None]) + np.diag(np.broadcast_to(penalty, z.shape[1]))
    return np.linalg.solve(gram, z.T @ (weight * (y - level))), level, center, scale


def apply(model: tuple[FloatArray, float, FloatArray, FloatArray], x: FloatArray) -> FloatArray:
    coefficients, level, center, scale = model
    return np.asarray(((x - center) / scale) @ coefficients + level)


class DecayedTotals:
    """Per-player sums of game rows before a moving day, each column with its own half-life."""

    def __init__(
        self,
        player: IntArray,
        day: IntArray,
        values: FloatArray,
        half_life: FloatArray,
        players: int,
    ) -> None:
        self.player, self.days, self.values = player, day, values
        self.half_life = half_life
        self.total = np.zeros((players, values.shape[1]))
        self.cursor = 0
        self.day: int | None = None

    def advance(self, day: int) -> FloatArray:
        if self.day is not None:
            if day < self.day:
                raise ValueError("days must move forward")
            self.total *= 0.5 ** ((day - self.day) / self.half_life)
        self.day = day
        end = int(np.searchsorted(self.days, day, side="left"))
        if end > self.cursor:
            at = slice(self.cursor, end)
            age = (day - self.days[at])[:, None]
            np.add.at(self.total, self.player[at], self.values[at] * 0.5 ** (age / self.half_life))
            self.cursor = end
        return self.total


class TableRatings:
    """``RatingAdapter`` over one (ids, offence, defence) table per origin day."""

    def __init__(
        self,
        model_id: str,
        tables: Mapping[int, tuple[IntArray, FloatArray, FloatArray]],
        cold: Mapping[int, tuple[float, float]] | None = None,
    ) -> None:
        self.model_id = model_id
        #: origin day -> rating of a player the table does not list
        self.cold = dict(cold or {})
        self.tables = dict(tables)
        self.days = sorted(self.tables)
        digest = hashlib.sha256()
        for day in self.days:
            digest.update(f"{day}{self.cold.get(day)}".encode())
            for array in self.tables[day]:
                digest.update(array.tobytes())
        self.config_hash = digest.hexdigest()

    def snapshot(self, season: int, day: date) -> RatingSnapshot:
        at = bisect.bisect_right(self.days, day.toordinal()) - 1
        if at < 0:
            raise ValueError(f"{self.model_id}: no origin on or before {day}")
        ids, offense, defense = self.tables[self.days[at]]
        return RatingSnapshot(
            self.model_id,
            self.config_hash,
            day,
            season,
            ids,
            offense,
            defense,
            cold=self.cold.get(self.days[at], (0.0, 0.0)),
        )
