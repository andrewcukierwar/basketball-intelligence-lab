"""xPM stack fitting (#354, spec §3.6): nonnegative weights tuned on future game margins.

Every fit is built from sufficient statistics (``Gram``: X'X, X'y, y'y, n, last game day) per
target season, so dated parents, inner folds and the stability ridge are sums and solves of
small matrices. A parent for target season T uses only target seasons <= T and asserts that no
game it holds falls on or after the parent's origin (the next season's opener, capped at
2023-07-01 so evaluation seasons see only pre-2023 games).

Two objectives share one weight layout, ``w = (O weights per component, D weights per
component)``:
- ``margin`` (primary): margin_g = Npos/100 * [h + b * dB2B + sum w * dS] with h, b free.
- ``poss`` (comparator ``stack-poss``): possession points per 100 = level + sum w * X, level free.

Nothing here reads a realized minute: minutes enter only through the caller-built regressors.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any

import numpy as np
from numpy.typing import NDArray
from scipy.optimize import nnls  # type: ignore[import-untyped]

FloatArray = NDArray[np.float64]

CONTRACT = "xpm-stack-issue-354-v1"
DEV_END = date(2023, 7, 1)
FIRST_TARGET = 2006
LAST_TARGET = 2022
MIN_TARGET_SEASONS = 3
FIRST_OUTPUT = 2009
EVAL_START = 2023
INNER_FOLDS = tuple(range(2016, 2023))  # target seasons 2016-17 to 2022-23, one per fold
RIDGE_KAPPAS = (0.0, 0.001, 0.01, 0.1, 1.0, 10.0, 100.0)  # Original grid, relative to tr(G_ww)/p

AHEAD_COMPONENTS = ("P", "R")
INSEASON_COMPONENTS = ("P", "R", "B90", "M60")
SIDES = ("O", "D")


def weight_names(components: Sequence[str]) -> list[str]:
    return [f"{c}_{s}" for s in SIDES for c in components]


@dataclass
class Gram:
    """Sufficient statistics of a least-squares sample."""

    g: FloatArray
    q: FloatArray
    yy: float = 0.0
    n: float = 0.0
    last_day: int = 0  # ordinal of the latest game or possession held

    @classmethod
    def empty(cls, p: int) -> Gram:
        return cls(np.zeros((p, p)), np.zeros(p))

    @classmethod
    def from_design(cls, x: FloatArray, y: FloatArray, last_day: int = 0) -> Gram:
        return cls(x.T @ x, x.T @ y, float(y @ y), float(len(y)), last_day)

    def __add__(self, other: Gram) -> Gram:
        return Gram(
            self.g + other.g,
            self.q + other.q,
            self.yy + other.yy,
            self.n + other.n,
            max(self.last_day, other.last_day),
        )

    def add(self, x: FloatArray, y: FloatArray, last_day: int = 0) -> None:
        """Accumulate rows in place."""
        self.g = self.g + x.T @ x
        self.q = self.q + x.T @ y
        self.yy += float(y @ y)
        self.n += float(len(y))
        self.last_day = max(self.last_day, last_day)

    def sse(self, beta: FloatArray) -> float:
        return float(self.yy - 2.0 * beta @ self.q + beta @ self.g @ beta)

    def mse(self, beta: FloatArray) -> float:
        return self.sse(beta) / self.n if self.n else float("nan")


@dataclass
class StackFit:
    free: FloatArray  # (h, b) for margin, (level,) for poss
    weights: FloatArray  # nonnegative, layout of ``weight_names``
    n: float
    mse: float  # in-sample, unpenalized
    ridge: float = 0.0  # lambda actually applied
    seasons: tuple[int, ...] = field(default_factory=tuple)

    @property
    def beta(self) -> FloatArray:
        return np.concatenate([self.free, self.weights])


def _nnls_gram(g: FloatArray, q: FloatArray) -> FloatArray:
    """argmin_{w>=0} w'Gw - 2q'w, solved by Lawson-Hanson on a Cholesky factor of the scaled G."""
    p = len(q)
    diag = np.diag(g)
    live = diag > 1e-12 * max(float(np.max(diag)), 1e-300)
    w = np.zeros(p)
    if not live.any():
        return w
    gl, ql = g[np.ix_(live, live)], q[live]
    d = np.sqrt(np.diag(gl))
    gs = gl / np.outer(d, d)
    qs = ql / d
    gs = gs + np.eye(len(qs)) * 1e-10 * float(np.trace(gs)) / len(qs)
    lower = np.linalg.cholesky(gs)
    a = lower.T
    b = np.linalg.solve(lower, qs)
    sol, _ = nnls(a, b, maxiter=50 * len(qs))
    w[live] = sol / d
    return w


def solve_stack(
    gram: Gram,
    n_free: int,
    ridge: float = 0.0,
    anchor: FloatArray | None = None,
) -> StackFit:
    """Nonnegative weights with ``n_free`` free leading coefficients (Frisch-Waugh partialling).

    ``ridge`` > 0 adds ``ridge * |w - anchor|^2`` (the preregistered stability remedy)."""
    g, q = gram.g, gram.q
    f = n_free
    gff, gfw, gww = g[:f, :f], g[:f, f:], g[f:, f:].copy()
    qf, qw = q[:f], q[f:].copy()
    if ridge > 0.0:
        if anchor is None:
            raise ValueError("a ridge needs an anchor")
        gww = gww + ridge * np.eye(len(qw))
        qw = qw + ridge * anchor
    gff_inv = np.linalg.pinv(gff)
    reduced_g = gww - gfw.T @ gff_inv @ gfw
    reduced_q = qw - gfw.T @ gff_inv @ qf
    reduced_g = (reduced_g + reduced_g.T) / 2.0
    w = _nnls_gram(reduced_g, reduced_q)
    free = gff_inv @ (qf - gfw @ w)
    beta = np.concatenate([free, w])
    return StackFit(free, w, gram.n, gram.mse(beta), ridge)


def free_given_weights(gram: Gram, n_free: int, w: FloatArray) -> FloatArray:
    """The free coefficients (h, b) or the level that least squares picks for fixed weights."""
    gff = gram.g[:n_free, :n_free]
    return np.asarray(
        np.linalg.pinv(gff) @ (gram.q[:n_free] - gram.g[:n_free, n_free:] @ w), dtype=np.float64
    )


def parent_origin(target: int, openers: Mapping[int, int]) -> int:
    """Ordinal of the first day a parent for ``target`` may not use: the next season's opener,
    capped at 2023-07-01 (Original; the 2019-20 bubble ends after 1 July)."""
    nxt = openers.get(target + 1)
    cap = DEV_END.toordinal()
    return min(nxt, cap) if nxt is not None else cap


def parent_key(output_season: int) -> int:
    """Output season s uses the stack fit on target seasons through min(s - 1, 2022)."""
    return min(output_season - 1, LAST_TARGET)


def fit_parent(
    grams: Mapping[int, Gram],
    target: int,
    n_free: int,
    openers: Mapping[int, int],
    kappa: float = 0.0,
    anchor: FloatArray | None = None,
    min_seasons: int = MIN_TARGET_SEASONS,
) -> StackFit | None:
    """The parent dated at ``target``. None when fewer than ``min_seasons`` target seasons exist.
    Raises if any held game falls on or after the parent's origin."""
    seasons = tuple(sorted(s for s in grams if FIRST_TARGET <= s <= target))
    if len(seasons) < min_seasons:
        return None
    origin = parent_origin(target, openers)
    total = Gram.empty(len(grams[seasons[0]].q))
    for s in seasons:
        if grams[s].last_day >= origin:
            raise ValueError(f"season {s} holds a game on or after the origin of parent {target}")
        total = total + grams[s]
    p_w = len(total.q) - n_free
    ridge = 0.0
    if kappa > 0.0:
        ridge = kappa * float(np.trace(total.g[n_free:, n_free:])) / max(p_w, 1)
    fit = solve_stack(total, n_free, ridge, anchor)
    fit.seasons = seasons
    return fit


def lagged_anchors(plain: Mapping[int, StackFit]) -> dict[int, FloatArray]:
    """Causal stability anchors (#426 amendment of spec §3.6, Original): the parent dated t is
    shrunk toward the unregularized parent dated t - 1, whose sample ends before season t."""
    return {t: plain[t - 1].weights for t in plain if (t - 1) in plain}


def fit_parents(
    grams: Mapping[int, Gram],
    n_free: int,
    openers: Mapping[int, int],
    kappa: float = 0.0,
    anchor: FloatArray | None = None,
    targets: Sequence[int] | None = None,
    anchors: Mapping[int, FloatArray] | None = None,
) -> dict[int, StackFit]:
    """Parents for every target. ``anchors`` (per target) overrides ``anchor``; a target without
    an anchor in ``anchors`` is fit unregularized."""
    out: dict[int, StackFit] = {}
    for t in targets if targets is not None else range(FIRST_TARGET, LAST_TARGET + 1):
        a, k = anchor, kappa
        if anchors is not None:
            a = anchors.get(t)
            k = kappa if a is not None else 0.0
        fit = fit_parent(grams, t, n_free, openers, k, a)
        if fit is not None:
            out[t] = fit
    return out


def _relative_change(values: FloatArray, ref: float) -> float | None:
    """Largest |w - ref| / |ref|; None (JSON null) when the reference is zero and a parent is not."""
    if ref == 0.0:
        return 0.0 if not (values != 0.0).any() else None
    return float(np.max(np.abs(values - ref)) / abs(ref))


def stability(
    weights_by_target: Mapping[int, FloatArray],
    reference: int = LAST_TARGET,
    last: int = 5,
    tolerance: float = 0.5,
) -> dict[str, Any]:
    """The preregistered instability rule (spec §3.6): any weight differs from its 2022-23 parent
    value by more than 50% of that value across the last five parents, or flips between zero and
    nonzero more than once."""
    keys = sorted(k for k in weights_by_target if k <= reference)[-last:]
    ref = np.asarray(weights_by_target[reference])
    mat = np.vstack([weights_by_target[k] for k in keys])
    moved = np.abs(mat - ref) > tolerance * np.abs(ref) + 1e-12
    zero = mat == 0.0
    flips = (zero[1:] != zero[:-1]).sum(axis=0)
    per_weight = [
        {
            "moved_over_50pct": bool(moved[:, j].any()),
            "max_relative_change": _relative_change(mat[:, j], float(ref[j])),
            "zero_flips": int(flips[j]),
        }
        for j in range(mat.shape[1])
    ]
    unstable = bool(moved.any() or (flips > 1).any())
    return {
        "parents": keys,
        "reference": reference,
        "unstable": unstable,
        "any_moved_over_50pct": bool(moved.any()),
        "any_flip_more_than_once": bool((flips > 1).any()),
        "per_weight": per_weight,
    }


def select_ridge(
    grams: Mapping[int, Gram],
    n_free: int,
    openers: Mapping[int, int],
    anchors: Mapping[int, FloatArray],
    folds: Sequence[int] = INNER_FOLDS,
    kappas: Sequence[float] = RIDGE_KAPPAS,
) -> dict[str, Any]:
    """Forward-chaining inner folds (one target season each): fit on seasons < t, score season t.

    The parent dated t - 1 is shrunk toward ``anchors[t - 1]``. With ``lagged_anchors`` that is
    the unregularized parent dated t - 2, so no fold's anchor has seen its test season (#426).
    Folds without an anchor are skipped, so every strength is scored on the same folds."""
    scores: dict[float, float] = {}
    for kappa in kappas:
        sse = n = 0.0
        for t in folds:
            if t not in grams or (t - 1) not in anchors:
                continue
            fit = fit_parent(grams, t - 1, n_free, openers, kappa, anchors[t - 1])
            if fit is None:
                continue
            sse += grams[t].sse(fit.beta)
            n += grams[t].n
        scores[kappa] = sse / n if n else float("nan")
    finite = {k: v for k, v in scores.items() if np.isfinite(v)}
    best = min(finite, key=lambda k: (finite[k], k)) if finite else 0.0
    return {"scores": {str(k): v for k, v in scores.items()}, "kappa": best}


def inner_fold_mse(
    grams: Mapping[int, Gram],
    parents: Mapping[int, StackFit],
    folds: Sequence[int] = INNER_FOLDS,
) -> dict[int, float]:
    """Out-of-sample MSE of the parent dated t - 1 on target season t's own sample."""
    return {
        t: grams[t].mse(parents[t - 1].beta) for t in folds if t in grams and (t - 1) in parents
    }
