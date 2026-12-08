"""Lineup ridge solvers and REML for PULSE (specification §3.2 and §3.4).

The lineup design has one column per player and side: +1 on the offense player's offense
column and -1 on the defense player's defense column, so a possession row's prediction is
``F beta + sum_O o - sum_D d``. Every solver works on Gram blocks, which are summed across
seasons, so the multi-season long-run target and the pooled REML never materialize a design
of more than one season.

**Prior-informed ridge.** ``min |y - F beta - Z b|^2_W + l_O |b_O - p_O|^2 + l_D |b_D - p_D|^2
+ sum_f l_f beta_f^2`` is solved through ``u = b - p`` and ``y' = y - Z p``, which turns the
prior pull into an ordinary ridge toward zero on ``u``.

**REML (Henderson / Harville).** With ``u_s ~ N(0, tau_s^2 I)``, ``e ~ N(0, s^2 W^-1)`` and
``l_s = s^2 / tau_s^2``, the restricted log-likelihood with ``s^2`` profiled out is, up to a
constant, ``-0.5 [(N - P) log(SSE / (N - P)) + log|C| - sum_s q_s log l_s]``. Here ``C`` is the
mixed-model coefficient matrix, ``SSE = y'Wy - sol' rhs`` and ``P`` is the number of fixed
effects. Seasons pooled in one REML share ``(l_O, l_D)`` and ``s^2``. Each season keeps its own
random effects and fixed effects, so ``N``, ``P``, ``SSE``, ``log|C|`` and ``q_s`` add up.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray
from scipy import linalg, optimize, sparse  # type: ignore[import-untyped]

FloatArray = NDArray[np.float64]
IntArray = NDArray[np.int64]


def lineup_matrix(offense: IntArray, defense: IntArray, ids: IntArray) -> sparse.csr_matrix:
    """(rows, 2P) design: +1 at the offense players' offense columns, -1 at the defense columns.

    ``ids`` must be sorted and contain every player in ``offense`` and ``defense``.
    """
    rows = offense.shape[0]
    count = ids.size
    o = np.searchsorted(ids, offense)
    d = np.searchsorted(ids, defense)
    if np.any(ids[np.minimum(o, count - 1)] != offense) or np.any(
        ids[np.minimum(d, count - 1)] != defense
    ):
        raise ValueError("ids must contain every lineup player")
    cols = np.concatenate([o, count + d], axis=1).ravel()
    data = np.tile(np.r_[np.ones(5), -np.ones(5)], rows)
    indptr = np.arange(0, 10 * rows + 1, 10)
    return sparse.csr_matrix((data, cols, indptr), shape=(rows, 2 * count))


@dataclass(frozen=True, slots=True)
class Gram:
    """Weighted Gram blocks of one fit: Z'WZ, F'WZ, F'WF, Z'Wy, F'Wy, y'Wy, N and ids."""

    ids: IntArray
    zz: FloatArray
    fz: FloatArray
    ff: FloatArray
    zy: FloatArray
    fy: FloatArray
    yy: float
    n: float
    exposure: FloatArray  # weighted on-court rows per player (offense + defense)
    rows: int = 0  # unweighted row count (REML degrees of freedom); summed by add_grams

    @property
    def players(self) -> int:
        return int(self.ids.size)


def gram(
    offense: IntArray,
    defense: IntArray,
    fixed: FloatArray,
    y: FloatArray,
    weights: FloatArray,
    ids: IntArray,
) -> Gram:
    """Gram blocks over ``ids`` (sorted, a superset of the rows' players)."""
    z = lineup_matrix(offense, defense, ids)
    zw = z.multiply(weights[:, None]).tocsr()
    fw = fixed * weights[:, None]
    zz = np.asarray((z.T @ zw).toarray())
    count = ids.size
    on = np.bincount(np.searchsorted(ids, offense).ravel(), np.repeat(weights, 5), minlength=count)
    on += np.bincount(np.searchsorted(ids, defense).ravel(), np.repeat(weights, 5), minlength=count)
    return Gram(
        ids=ids,
        zz=zz,
        fz=np.asarray((zw.T @ fixed).T),
        ff=fixed.T @ fw,
        zy=np.asarray(zw.T @ y).ravel(),
        fy=fw.T @ y,
        yy=float(np.dot(weights * y, y)),
        n=float(weights.sum()),
        exposure=on,
        rows=int(offense.shape[0]),
    )


def add_grams(parts: Sequence[tuple[float, Gram]], ids: IntArray, shared: int) -> Gram:
    """Weighted sum of season Grams over a common sorted ``ids``.

    The first ``shared`` fixed columns of every season are merged into one column each (for
    example a common home coefficient). The remaining fixed columns stay season-specific
    (block diagonal), so season intercepts are not pooled.
    """
    count = ids.size
    own = parts[0][1].ff.shape[0] - shared
    total_f = shared + own * len(parts)
    zz = np.zeros((2 * count, 2 * count))
    fz = np.zeros((total_f, 2 * count))
    ff = np.zeros((total_f, total_f))
    zy = np.zeros(2 * count)
    fy = np.zeros(total_f)
    exposure = np.zeros(count)
    yy = 0.0
    n = 0.0
    rows = 0
    for k, (w, g) in enumerate(parts):
        if g.ff.shape[0] != shared + own:
            raise ValueError("every season must have the same fixed columns")
        pos = np.searchsorted(ids, g.ids)
        if np.any(ids[np.minimum(pos, count - 1)] != g.ids):
            raise ValueError("ids must contain every season's players")
        cols = np.r_[pos, count + pos]
        fcols = np.r_[np.arange(shared), shared + k * own + np.arange(own)]
        zz[np.ix_(cols, cols)] += w * g.zz
        fz[np.ix_(fcols, cols)] += w * g.fz
        ff[np.ix_(fcols, fcols)] += w * g.ff
        zy[cols] += w * g.zy
        fy[fcols] += w * g.fy
        exposure[pos] += w * g.exposure
        yy += w * g.yy
        n += w * g.n
        rows += g.rows
    return Gram(ids, zz, fz, ff, zy, fy, yy, n, exposure, rows)


@dataclass(frozen=True, slots=True)
class Solution:
    offense: FloatArray  # rating b_O (prior + u_O)
    defense: FloatArray
    fixed: FloatArray
    sse: float  # penalized residual: y'Wy - sol' rhs (on the offset response)
    logdet: float  # log|C|


def solve(
    g: Gram,
    lam_o: float,
    lam_d: float,
    prior: FloatArray | None = None,
    fixed_penalty: FloatArray | None = None,
) -> Solution:
    """Prior-informed two-penalty ridge from Gram blocks. ``prior`` is (2P,) [p_O, p_D]."""
    count = g.players
    p = np.zeros(2 * count) if prior is None else prior
    # Offset response y' = y - Z p:  Z'Wy' = Z'Wy - Z'WZ p, F'Wy' = F'Wy - F'WZ p,
    # y'Wy' = y'Wy - 2 p'Z'Wy + p'Z'WZ p.
    zzp = g.zz @ p
    zy = g.zy - zzp
    fy = g.fy - g.fz @ p
    yy = g.yy - 2.0 * float(p @ g.zy) + float(p @ zzp)
    nf = g.ff.shape[0]
    pen_f = np.zeros(nf) if fixed_penalty is None else fixed_penalty
    lam = np.r_[np.full(count, lam_o), np.full(count, lam_d)]
    c = np.block([[g.ff + np.diag(pen_f), g.fz], [g.fz.T, g.zz + np.diag(lam)]])
    rhs = np.r_[fy, zy]
    # Direct LAPACK: scipy 1.18's cho_factor(lower=True) corrupted the heap on large matrices
    # with the Accelerate backend (reproduced at n >= 6000; the crash surfaced later in GC).
    factor, info = linalg.lapack.dpotrf(c, lower=1, clean=0, overwrite_a=1)
    if info != 0:
        raise np.linalg.LinAlgError(f"dpotrf failed (info={info})")
    sol, info = linalg.lapack.dpotrs(factor, rhs, lower=1)
    if info != 0:
        raise np.linalg.LinAlgError(f"dpotrs failed (info={info})")
    logdet = 2.0 * float(np.sum(np.log(np.diag(factor))))
    u = sol[nf:]
    b = p + u
    return Solution(b[:count], b[count:], sol[:nf], yy - float(sol @ rhs), logdet)


def reml_objective(
    grams: Sequence[Gram], priors: Sequence[FloatArray], log_lam: FloatArray
) -> float:
    """-2 x restricted log-likelihood (profiled s^2) for seasons sharing (l_O, l_D)."""
    lam_o, lam_d = float(np.exp(log_lam[0])), float(np.exp(log_lam[1]))
    sse = 0.0
    logdet = 0.0
    n = 0.0
    fixed = 0
    q_log = 0.0
    for g, p in zip(grams, priors, strict=True):
        s = solve(g, lam_o, lam_d, p)
        sse += s.sse
        logdet += s.logdet
        n += g.rows  # e ~ N(0, s^2 W^-1): the dof count rows, not the weight sum
        fixed += g.ff.shape[0]
        q_log += g.players * (np.log(lam_o) + np.log(lam_d))
    dof = n - fixed
    return dof * float(np.log(sse / dof)) + logdet - q_log


@dataclass(frozen=True, slots=True)
class RemlFit:
    lam_o: float
    lam_d: float
    objective: float
    evaluations: int
    converged: bool


def reml(
    grams: Sequence[Gram], priors: Sequence[FloatArray], start: tuple[float, float]
) -> RemlFit:
    """Nelder-Mead on log(l_O, l_D) from ``start`` (spec §3.4: rel. tolerance 1e-6)."""
    x0 = np.log(np.asarray(start, dtype=np.float64))
    result = optimize.minimize(
        lambda x: reml_objective(grams, priors, x),
        x0,
        method="Nelder-Mead",
        options={"xatol": 1e-6, "fatol": 1e-6, "maxiter": 400},
    )
    return RemlFit(
        float(np.exp(result.x[0])),
        float(np.exp(result.x[1])),
        float(result.fun),
        int(result.nfev),
        bool(result.success),
    )
