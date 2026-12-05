"""Benchmark-only ridge kernel for OpenRAPM solver parity.

The as-of and descriptive references use the pinned upstream prior_rapm fit.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray
from scipy import sparse  # type: ignore[import-untyped]
from scipy.sparse.linalg import lsqr  # type: ignore[import-untyped]

FloatArray = NDArray[np.float64]


@dataclass(frozen=True)
class SeasonFit:
    ratings: FloatArray
    deviations: FloatArray
    context: FloatArray
    scales: FloatArray

    @property
    def positive_good(self) -> FloatArray:
        """Return offense and defense with larger coefficients favorable on both ends."""
        split = self.ratings.size // 2
        return np.concatenate((self.ratings[:split], -self.ratings[split:]))


def fit_season_ridge(
    players: sparse.csr_matrix,
    context: FloatArray,
    response: FloatArray,
    weights: FloatArray,
    prior: FloatArray,
    *,
    penalty: float = 13_037.0,
    held_scales: tuple[float, float] | None = None,
) -> SeasonFit:
    """Solve upstream's raw-sign objective with two prior scales and a free context block.

    The player columns and prior are ordered offense then defense, with positive lineup
    indicators on both sides. The response is points per 100. For publication only the
    defensive component's sign changes. A caller supplies the proper response per side.
    """
    rows, columns = players.shape
    if not rows or columns <= 0 or columns % 2 or prior.shape != (columns,):
        raise ValueError("expected aligned offense and defense player blocks")
    if (
        context.ndim != 2
        or context.shape[0] != rows
        or response.shape != (rows,)
        or weights.shape != (rows,)
    ):
        raise ValueError("context, response and exposure must align with the lineup rows")
    if not all(np.isfinite(a).all() for a in (context, response, weights, prior, players.data)):
        raise ValueError("fit inputs must be finite")
    if np.any(weights <= 0) or not np.isfinite(penalty) or penalty <= 0:
        raise ValueError("exposure and ridge penalty must be positive")
    n = columns // 2
    prior_sums = np.column_stack((players[:, :n] @ prior[:n], players[:, n:] @ prior[n:]))
    center = np.zeros(2, dtype=np.float64)
    intercept = None
    raw_free = context
    if held_scales is None:
        raw_free = np.column_stack((context, prior_sums))
        constants = np.flatnonzero((context == context[0]).all(axis=0) & (context[0] != 0))
        if constants.size:
            intercept = int(constants[0])
            center = np.average(prior_sums, weights=weights, axis=0)
        free = np.column_stack((context, prior_sums - center))
        adjusted = response
    else:
        if not np.isfinite(held_scales).all():
            raise ValueError("held scales must be finite")
        free = context
        adjusted = response - prior_sums @ np.array(held_scales)
    design = sparse.hstack((players, sparse.csr_matrix(free)), format="csr")
    sqrt_weights = np.sqrt(weights)
    block = sparse.hstack(
        (np.sqrt(penalty) * sparse.eye(columns), sparse.csr_matrix((columns, free.shape[1])))
    )
    augmented = sparse.vstack((design.multiply(sqrt_weights[:, None]), block), format="csr")
    target = np.concatenate((adjusted * sqrt_weights, np.zeros(columns)))
    if raw_free.shape[1] and np.linalg.matrix_rank(free) < free.shape[1]:
        # The pinned solver adds a small diagonal to all unpenalized columns if
        # its raw design is singular. Keep the raw coordinates for that objective.
        design = sparse.hstack((players, sparse.csr_matrix(raw_free)), format="csr")
        weighted = design.multiply(sqrt_weights[:, None])
        mean_diagonal = float((weighted.power(2).sum() + penalty * columns) / design.shape[1])
        jitter = 1e-9 * max(mean_diagonal, 1.0)
        ridge = np.sqrt(np.r_[np.full(columns, penalty), np.full(raw_free.shape[1], jitter)])
        augmented = sparse.vstack((weighted, sparse.diags(ridge)), format="csr")
        target = np.concatenate((adjusted * sqrt_weights, np.zeros(design.shape[1])))
        intercept = None
    fit = lsqr(augmented, target, atol=1e-13, btol=1e-13, iter_lim=8 * augmented.shape[1])
    if fit[1] not in (0, 1, 2, 4, 5):
        raise ValueError(f"season ridge did not converge, LSQR stop {fit[1]}")
    coefficients = np.asarray(fit[0])
    scales = np.asarray(held_scales if held_scales is not None else coefficients[-2:])
    deviations = coefficients[:columns]
    context_fit = coefficients[columns : columns + context.shape[1]].copy()
    if intercept is not None:
        context_fit[intercept] -= float(center @ scales / context[0, intercept])
    return SeasonFit(
        deviations + prior * np.repeat(scales, n),
        deviations,
        context_fit,
        scales,
    )
