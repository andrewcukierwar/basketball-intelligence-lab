"""M12 v2 solver (#683, parent #666 core spec section 3): pure numerics, no data access.

Frozen design (core-spec section 3, lead-frozen before any scored run):

* :func:`fit_context_ridge` minimises
  ``sum_i w_i (y_i - a - Z_i.gamma - X_i b)^2 + ridge_off*||b_off||^2
  + ridge_def*||b_def||^2`` with the intercept ``a`` and context coefficients
  ``gamma`` unpenalised.  ``X`` is the fractional CSR design built by
  ``bil.models.m12_luck.build_fractional_design``: column 0 is the intercept
  (all ones, validated and then ignored -- the intercept is re-estimated as
  part of the unpenalised block), columns ``1..P`` are offense (+share) and
  columns ``P+1..2P`` are defense (-share).  The solve is dense normal
  equations over active players only (nonzero weighted exposure), with the
  ``[1, Z]`` block Schur-complemented out and a Cholesky factorisation; a
  rank-deficient ``[1, Z]`` block fails closed.  Players with zero weighted
  exposure (or masked out by ``active``) get effect exactly 0.

Centering convention (documented mapping to v1): the returned effects are the
raw ridge minimiser.  V1 ``bil.models.m12_luck.fit_effects`` (via
``bil.models.rapm.reference._solve_rapm``) post-processes its effects by
subtracting, separately per side, the *unweighted* mean over players used in
the training design, setting unused players to 0, and recomputing the
intercept as the mean residual.  :func:`v1_centered` applies exactly that
convention to a :class:`RidgeFit` (with the intercept shifted by
``+c_off - c_def``, which preserves predictions on rows whose offense and
defense shares each sum to one -- every row of a
``build_fractional_design`` design).  With unit weights and ``Z=None`` the raw
fit here therefore reproduces v1 predictions on training rows (and any row
using only training-active players) and reproduces v1 effects after
:func:`v1_centered`, both to solver precision; this is tested synthetically.

Weighted summaries are consistent with the fit weights throughout:
``exposure_*`` is ``sum_i w_i |X_ij|`` per player/side, ``diag_*`` is
``sum_i w_i X_ij^2``, ``sigma2 = sum_i w_i r_i^2 / sum_i w_i``, and
``n_eff = (sum w)^2 / sum w^2`` (Kish effective sample size; equals ``n`` for
unit weights).

* :func:`decay_weights` is frozen ``0.5 ** (age / half_life)`` with
  ``age = checkpoint_ord - known_ord >= 1`` required (age < 1 is a hard error,
  never silently zeroed) and no renormalisation when ``half_life_days`` is
  ``None`` weights are all 1 (age is still validated).

* :class:`KalmanDiag` is the fractional diagonal Kalman filter of scout S07
  section 4(b), generalising PULSE's ``diag_filter`` pattern to fractional
  possession rows: state is a residual delta per (player, side) with entry
  ``delta=0``, ``P=s0_side = sigma2 / ridge_side``; lazy drift
  ``P += q_side * days + q_season_side * season_boundaries`` since the player
  was last touched (either side); one scalar update per possession row with
  ``h = +/-share``, ``R = sigma2``, and ``z = y - prior_offset - level`` where
  ``level = a + Z.gamma`` comes from the latest weekly context-ridge
  checkpoint at or before the row (see :func:`level_from_checkpoints`).
  Snapshots are as of the start of a day, before that day's updates, and are
  strictly earlier-only: mutating any same-day or future row cannot change a
  snapshot.  The frozen grid is ``q_side = s0_side/365 * {0.25, 1, 4}`` per
  day and ``q_season_side in {0, s0_side}`` (see :func:`kalman_grid_params`).

Labels: the objective, grid, decay convention and snapshot rule are the frozen
spec (Documented); the raw-vs-v1-centred return convention, sigma2/n_eff
definitions, and snapshot variance convention for unseen players (``P=s0``)
are Original choices of this module, documented here and in
``docs/research/m12-v2-solver-issue-683.md``.
"""

from __future__ import annotations

from array import array
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from numbers import Integral

import numpy as np
from numpy.typing import NDArray
from scipy.linalg import solve_triangular  # type: ignore[import-untyped]
from scipy.sparse import csr_matrix  # type: ignore[import-untyped]

OFFENSE_RIDGE = 4000.0
DEFENSE_RIDGE = 8000.0
KALMAN_Q_MULTS = (0.25, 1.0, 4.0)
KALMAN_Q_SEASON_MULTS = (0.0, 1.0)
_RANK_TOL = 1e-10


def _ord(value: int | date) -> int:
    """Calendar ordinal for an int ordinal or a ``datetime.date``."""
    if isinstance(value, date):
        return int(value.toordinal())
    if isinstance(value, bool) or not isinstance(value, Integral):
        raise ValueError(f"expected an int ordinal or date, got {value!r}")
    return int(value)


def _as_csr(matrix: csr_matrix | NDArray[np.float64]) -> csr_matrix:
    out = matrix if isinstance(matrix, csr_matrix) else csr_matrix(matrix)
    if out.dtype != np.float64:
        out = out.astype(np.float64)
    out.sort_indices()
    return out


def _validate_design(matrix: csr_matrix, *, check_intercept: bool) -> tuple[int, int]:
    """Return (n_rows, n_players); require shape (n, 1 + 2P)."""
    if matrix.ndim != 2:
        raise ValueError("design matrix must be two-dimensional")
    n_rows, width = matrix.shape
    if n_rows == 0:
        raise ValueError("design matrix has no rows")
    if width < 3 or width % 2 == 0:
        raise ValueError(
            f"design matrix must have width 1 + 2P (intercept, offense, defense), got width {width}"
        )
    if matrix.nnz and not np.all(np.isfinite(matrix.data)):
        raise ValueError("design matrix entries must be finite")
    if check_intercept:
        coo = matrix.tocoo()
        mask = coo.col == 0
        counts = np.bincount(coo.row[mask], minlength=n_rows)
        if not np.all(counts == 1) or not np.allclose(coo.data[mask], 1.0, rtol=0.0, atol=1e-12):
            raise ValueError("design column 0 must be an all-ones intercept column")
    return n_rows, (width - 1) // 2


def _chol_solve(factor: NDArray[np.float64], rhs: NDArray[np.float64]) -> NDArray[np.float64]:
    """Solve ``A x = rhs`` given the lower Cholesky factor of ``A``.

    Factors come from ``np.linalg.cholesky`` and triangular solves from
    ``scipy.linalg.solve_triangular`` only: review r1 showed scipy's flapack
    ``dpotrf`` wrapper corrupts the heap (silently, layout-dependently) on
    this machine's Accelerate-linked scipy at 3600x3600, while the numpy
    factorisation plus triangular solves are clean. Never route this
    factorisation through scipy's packed-Cholesky routines.
    """
    side = solve_triangular(factor, rhs, lower=True, check_finite=False)
    return np.asarray(
        solve_triangular(factor.T, side, lower=False, check_finite=False), dtype=np.float64
    )


def _finite_vector(values: Sequence[float] | NDArray[np.float64], name: str) -> NDArray[np.float64]:
    out = np.asarray(values, dtype=np.float64)
    if out.ndim != 1:
        raise ValueError(f"{name} must be one-dimensional")
    if not np.all(np.isfinite(out)):
        raise ValueError(f"{name} must be finite")
    return out


# --- weighted context ridge ---------------------------------------------------


@dataclass(frozen=True, slots=True)
class RidgeFit:
    """Result of :func:`fit_context_ridge` (raw minimiser; see module docstring).

    ``active_off``/``active_def`` (optional, appended after the spec fields)
    record the solve-active mask per side (nonzero weighted exposure and not
    masked out); ``v1_centered`` defaults to them so masked fits centre
    correctly. ``None`` means the mask was not recorded and exposure-derived
    active sets are used.
    """

    intercept: float
    gamma: NDArray[np.float64]
    eff_off: NDArray[np.float64]
    eff_def: NDArray[np.float64]
    exposure_off: NDArray[np.float64]
    exposure_def: NDArray[np.float64]
    diag_off: NDArray[np.float64]
    diag_def: NDArray[np.float64]
    sigma2: float
    n_eff: float
    active_off: NDArray[np.bool_] | None = None
    active_def: NDArray[np.bool_] | None = None

    def __post_init__(self) -> None:
        p = len(self.eff_off)
        if not (
            len(self.eff_def) == len(self.exposure_off) == len(self.exposure_def) == p
            and len(self.diag_off) == len(self.diag_def) == p
        ):
            raise ValueError("RidgeFit player arrays must all have the same length")
        if self.gamma.ndim != 1:
            raise ValueError("gamma must be one-dimensional")
        if not np.isfinite(self.intercept) or self.sigma2 < 0 or not np.isfinite(self.sigma2):
            raise ValueError("intercept/sigma2 must be finite with sigma2 >= 0")
        if not (np.isfinite(self.n_eff) and self.n_eff > 0):
            raise ValueError("n_eff must be positive and finite")
        for name, mask in (("active_off", self.active_off), ("active_def", self.active_def)):
            if mask is not None and (mask.shape != (p,) or mask.dtype != bool):
                raise ValueError(f"{name} must be a boolean mask of length {p}")


def _active_masks(
    active: NDArray[np.bool_] | Sequence[bool] | None, n_players: int
) -> tuple[NDArray[np.bool_] | None, NDArray[np.bool_] | None]:
    if active is None:
        return None, None
    arr = np.asarray(active)
    if arr.dtype == bool:
        mask = arr
    elif arr.dtype.kind in "iu" and np.all((arr == 0) | (arr == 1)):
        mask = arr.astype(bool)
    else:
        raise ValueError("active must be a boolean mask")
    if mask.shape == (n_players,):
        return mask.copy(), mask.copy()
    if mask.shape == (2 * n_players,):
        return mask[:n_players].copy(), mask[n_players:].copy()
    raise ValueError(f"active must have length {n_players} or {2 * n_players}")


def fit_context_ridge(
    X: csr_matrix,
    y: NDArray[np.float64],
    *,
    weights: NDArray[np.float64] | None = None,
    Z: NDArray[np.float64] | None = None,
    ridge_off: float = OFFENSE_RIDGE,
    ridge_def: float = DEFENSE_RIDGE,
    active: NDArray[np.bool_] | Sequence[bool] | None = None,
) -> RidgeFit:
    """Weighted ridge with unpenalised intercept/context; see module docstring.

    ``active`` is an optional boolean mask of length ``P`` (both sides) or
    ``2P`` (offense then defense); masked-out and zero-exposure players are
    excluded from the solve and get effect 0.  Fails closed if the weighted
    ``[1, Z]`` block is rank deficient (zero, constant-duplicate or collinear
    context columns are never silently dropped).
    """
    matrix = _as_csr(X)
    n_rows, n_players = _validate_design(matrix, check_intercept=True)
    response = _finite_vector(y, "y")
    if len(response) != n_rows:
        raise ValueError("y must align with design rows")
    if not (np.isfinite(ridge_off) and ridge_off > 0):
        raise ValueError("ridge_off must be positive and finite")
    if not (np.isfinite(ridge_def) and ridge_def > 0):
        raise ValueError("ridge_def must be positive and finite")
    w = np.ones(n_rows, dtype=np.float64) if weights is None else _finite_vector(weights, "weights")
    if len(w) != n_rows:
        raise ValueError("weights must align with design rows")
    if np.any(w < 0):
        raise ValueError("weights must be nonnegative")
    sum_w = float(np.sum(w))
    if not (sum_w > 0):
        raise ValueError("weights must have positive total mass")
    context: NDArray[np.float64]
    if Z is None:
        context = np.empty((n_rows, 0), dtype=np.float64)
    else:
        context = np.asarray(Z, dtype=np.float64)
        if context.ndim == 1:
            context = context.reshape(-1, 1)
        if context.ndim != 2 or context.shape[0] != n_rows:
            raise ValueError("Z must have shape (n_rows, k) or (n_rows,)")
        if not np.all(np.isfinite(context)):
            raise ValueError("Z must be finite")

    # Weighted exposures/diag over every player column (sign-free, so the
    # negative defense entries count as positive exposure).
    coo = matrix.tocoo()
    row_weights = w[coo.row]
    exposure_full = np.bincount(
        coo.col, weights=np.abs(coo.data) * row_weights, minlength=matrix.shape[1]
    )
    diag_full = np.bincount(
        coo.col, weights=(coo.data * coo.data) * row_weights, minlength=matrix.shape[1]
    )
    exposure_off = exposure_full[1 : 1 + n_players].copy()
    exposure_def = exposure_full[1 + n_players :].copy()
    diag_off = diag_full[1 : 1 + n_players].copy()
    diag_def = diag_full[1 + n_players :].copy()
    del coo, row_weights, exposure_full, diag_full

    mask_off, mask_def = _active_masks(active, n_players)
    active_off = exposure_off > 0
    active_def = exposure_def > 0
    if mask_off is not None:
        active_off &= mask_off
    if mask_def is not None:
        active_def &= mask_def
    off_idx = np.flatnonzero(active_off)
    def_idx = np.flatnonzero(active_def)

    # Unpenalised block C = [1, Z] and its (weighted) Gram matrix.
    blocks = [np.ones((n_rows, 1), dtype=np.float64)]
    if context.shape[1]:
        blocks.append(context)
    c_mat = np.hstack(blocks)
    cw = c_mat * w[:, None]
    gram_c = c_mat.T @ cw
    gram_c = 0.5 * (gram_c + gram_c.T)
    scales = np.sqrt(np.diag(gram_c))
    if np.any(scales <= 0) or not np.all(np.isfinite(scales)):
        raise ValueError("[1, Z] block is rank deficient (zero or constant column)")
    gram_c_norm = gram_c / np.outer(scales, scales)
    min_eig = float(np.linalg.eigvalsh(gram_c_norm)[0])
    if not np.isfinite(min_eig) or min_eig <= _RANK_TOL:
        raise ValueError(
            f"[1, Z] block is rank deficient (normalised min eigenvalue {min_eig:.3e})"
        )
    try:
        factor_c = np.linalg.cholesky(gram_c)
    except np.linalg.LinAlgError as exc:
        raise ValueError("[1, Z] block is rank deficient (Gram not positive definite)") from exc

    eff_off = np.zeros(n_players, dtype=np.float64)
    eff_def = np.zeros(n_players, dtype=np.float64)
    player_pred = np.zeros(n_rows, dtype=np.float64)
    n_active = len(off_idx) + len(def_idx)
    if n_active:
        cols = np.concatenate([1 + off_idx, 1 + n_players + def_idx]).astype(np.int64)
        xa = matrix[:, cols].tocsr()
        gram_x = np.asarray((xa.T @ xa.multiply(w[:, None]).tocsr()).toarray(), dtype=np.float64)
        gram_x = 0.5 * (gram_x + gram_x.T)
        ridge_diag = np.concatenate(
            [np.full(len(off_idx), ridge_off), np.full(len(def_idx), ridge_def)]
        )
        gram_x[np.diag_indices_from(gram_x)] += ridge_diag
        gram_xc = np.asarray(xa.T @ cw, dtype=np.float64)
        rhs_x = np.asarray(xa.T @ (w * response), dtype=np.float64).ravel()
        # Schur-complement the unpenalised block out of the player system.
        coef_y = _chol_solve(factor_c, c_mat.T @ (w * response))
        rhs_b = rhs_x - gram_xc @ coef_y
        schur = gram_x - gram_xc @ _chol_solve(factor_c, gram_xc.T)
        schur = 0.5 * (schur + schur.T)
        try:
            factor_s = np.linalg.cholesky(schur)
        except np.linalg.LinAlgError as exc:
            raise ValueError("player Schur complement is not positive definite") from exc
        b_active = _chol_solve(factor_s, rhs_b)
        if not np.all(np.isfinite(b_active)):
            raise ValueError("player solve produced non-finite effects")
        eff_off[off_idx] = b_active[: len(off_idx)]
        eff_def[def_idx] = b_active[len(off_idx) :]
        player_pred = np.asarray(xa @ b_active, dtype=np.float64).ravel()
        del xa, gram_x, gram_xc, schur

    coef = _chol_solve(factor_c, c_mat.T @ (w * (response - player_pred)))
    intercept = float(coef[0])
    gamma = np.asarray(coef[1:], dtype=np.float64).copy()
    context_pred = context @ gamma if context.shape[1] else np.zeros(n_rows, dtype=np.float64)
    resid = response - intercept - context_pred - player_pred
    sigma2 = float(np.sum(w * resid * resid) / sum_w)
    n_eff = float(sum_w * sum_w / np.sum(w * w))
    return RidgeFit(
        intercept=intercept,
        gamma=gamma,
        eff_off=eff_off,
        eff_def=eff_def,
        exposure_off=exposure_off,
        exposure_def=exposure_def,
        diag_off=diag_off,
        diag_def=diag_def,
        sigma2=sigma2,
        n_eff=n_eff,
        active_off=active_off.copy(),
        active_def=active_def.copy(),
    )


def v1_centered(
    fit: RidgeFit,
    *,
    active_off: NDArray[np.bool_] | None = None,
    active_def: NDArray[np.bool_] | None = None,
) -> RidgeFit:
    """Apply the v1 ``_solve_rapm`` centering convention to a raw fit.

    Per side, subtract the unweighted mean over active players and set
    inactive players to 0.  The intercept shifts by ``+c_off - c_def``; this
    preserves predictions on rows whose offense/defense shares each sum to
    one.  Active defaults to the fit's recorded solve-active mask; fits
    without one recorded fall back to nonzero weighted exposure (which is
    wrong for masked fits -- pass masks explicitly for those).
    """
    n_players = len(fit.eff_off)
    if active_off is None:
        act_off = fit.active_off.copy() if fit.active_off is not None else fit.exposure_off > 0
    else:
        act_off = np.asarray(active_off, dtype=bool)
    if active_def is None:
        act_def = fit.active_def.copy() if fit.active_def is not None else fit.exposure_def > 0
    else:
        act_def = np.asarray(active_def, dtype=bool)
    if act_off.shape != (n_players,) or act_def.shape != (n_players,):
        raise ValueError("active masks must align with players")
    c_off = float(np.mean(fit.eff_off[act_off])) if np.any(act_off) else 0.0
    c_def = float(np.mean(fit.eff_def[act_def])) if np.any(act_def) else 0.0
    eff_off = np.where(act_off, fit.eff_off - c_off, 0.0)
    eff_def = np.where(act_def, fit.eff_def - c_def, 0.0)
    return RidgeFit(
        intercept=float(fit.intercept + c_off - c_def),
        gamma=fit.gamma.copy(),
        eff_off=np.asarray(eff_off, dtype=np.float64),
        eff_def=np.asarray(eff_def, dtype=np.float64),
        exposure_off=fit.exposure_off.copy(),
        exposure_def=fit.exposure_def.copy(),
        diag_off=fit.diag_off.copy(),
        diag_def=fit.diag_def.copy(),
        sigma2=fit.sigma2,
        n_eff=fit.n_eff,
        active_off=np.asarray(act_off, dtype=bool).copy(),
        active_def=np.asarray(act_def, dtype=bool).copy(),
    )


def predict_ridge(
    fit: RidgeFit,
    X: csr_matrix,
    Z: NDArray[np.float64] | None = None,
) -> NDArray[np.float64]:
    """Predict ``intercept + Z.gamma + X_player.effects`` for a fit."""
    matrix = _as_csr(X)
    _, n_players = _validate_design(matrix, check_intercept=False)
    if n_players != len(fit.eff_off):
        raise ValueError("design width does not match fit effects")
    effects = np.concatenate([fit.eff_off, fit.eff_def])
    pred = np.full(matrix.shape[0], fit.intercept, dtype=np.float64)
    pred = pred + np.asarray(matrix[:, 1:] @ effects, dtype=np.float64).ravel()
    if Z is None:
        if len(fit.gamma):
            raise ValueError("fit has context coefficients but Z was not supplied")
    else:
        context = np.asarray(Z, dtype=np.float64)
        if context.ndim == 1:
            context = context.reshape(-1, 1)
        if context.shape != (matrix.shape[0], len(fit.gamma)):
            raise ValueError("Z shape does not match fit gamma")
        pred = pred + context @ fit.gamma
    return pred


# --- decay weights ------------------------------------------------------------


def decay_weights(
    known_ord: NDArray[np.int64] | Sequence[int],
    checkpoint_ord: int | date,
    half_life_days: float | None,
) -> NDArray[np.float64]:
    """Frozen exponential decay weights ``0.5 ** (age / half_life_days)``.

    ``age = checkpoint_ord - known_ord`` must be >= 1 for every row (a hard
    error otherwise -- same-day/future rows are never silently dropped or
    zeroed).  ``half_life_days=None`` returns all ones (age still validated).
    Weights are not renormalised.
    """
    if half_life_days is not None and not (np.isfinite(half_life_days) and half_life_days > 0):
        raise ValueError("half_life_days must be positive and finite, or None")
    known_arr = np.asarray(known_ord)
    if known_arr.dtype == object:
        known_arr = np.asarray([_ord(v) for v in known_arr.ravel()]).reshape(known_arr.shape)
    elif known_arr.dtype.kind not in "iuf":
        raise ValueError("known_ord must hold integer ordinals")
    known = known_arr.astype(np.float64)
    if not np.all(np.isfinite(known)):
        raise ValueError("known_ord must be finite")
    age = float(_ord(checkpoint_ord)) - known
    if np.any(age < 1):
        raise ValueError(
            f"decay age must be >= 1 for every row (min age {float(np.min(age)) if age.size else 'n/a'})"
        )
    if half_life_days is None:
        return np.ones_like(age, dtype=np.float64)
    return np.power(0.5, age / float(half_life_days))


# --- diagonal fractional Kalman filter ----------------------------------------


@dataclass(frozen=True, slots=True)
class KalmanParams:
    """Diagonal Kalman parameters (pp100 units); all entries finite."""

    sigma2: float
    s0_off: float
    s0_def: float
    q_off: float
    q_def: float
    q_season_off: float = 0.0
    q_season_def: float = 0.0

    def __post_init__(self) -> None:
        for name, value, positive in (
            ("sigma2", self.sigma2, True),
            ("s0_off", self.s0_off, True),
            ("s0_def", self.s0_def, True),
            ("q_off", self.q_off, False),
            ("q_def", self.q_def, False),
            ("q_season_off", self.q_season_off, False),
            ("q_season_def", self.q_season_def, False),
        ):
            if not np.isfinite(value) or value < 0 or (positive and value == 0):
                raise ValueError(
                    f"{name} must be {'positive' if positive else 'nonnegative'} finite"
                )

    @classmethod
    def from_ridge(
        cls,
        sigma2: float,
        ridge_off: float = OFFENSE_RIDGE,
        ridge_def: float = DEFENSE_RIDGE,
        *,
        q_mult: float = 1.0,
        q_season_mult: float = 0.0,
    ) -> KalmanParams:
        """Frozen grid point: ``s0 = sigma2/ridge``, ``q = s0/365*q_mult``."""
        if not (np.isfinite(sigma2) and sigma2 > 0):
            raise ValueError("sigma2 must be positive and finite")
        if not (np.isfinite(ridge_off) and ridge_off > 0):
            raise ValueError("ridge_off must be positive and finite")
        if not (np.isfinite(ridge_def) and ridge_def > 0):
            raise ValueError("ridge_def must be positive and finite")
        if not (np.isfinite(q_mult) and q_mult >= 0):
            raise ValueError("q_mult must be nonnegative and finite")
        if not (np.isfinite(q_season_mult) and q_season_mult >= 0):
            raise ValueError("q_season_mult must be nonnegative and finite")
        s0_off = sigma2 / ridge_off
        s0_def = sigma2 / ridge_def
        return cls(
            sigma2=float(sigma2),
            s0_off=s0_off,
            s0_def=s0_def,
            q_off=s0_off / 365.0 * q_mult,
            q_def=s0_def / 365.0 * q_mult,
            q_season_off=s0_off * q_season_mult,
            q_season_def=s0_def * q_season_mult,
        )


def kalman_grid_params(
    sigma2: float,
    ridge_off: float = OFFENSE_RIDGE,
    ridge_def: float = DEFENSE_RIDGE,
) -> tuple[KalmanParams, ...]:
    """The six frozen grid points (q_mult outer, q_season_mult inner)."""
    return tuple(
        KalmanParams.from_ridge(sigma2, ridge_off, ridge_def, q_mult=q, q_season_mult=qs)
        for q in KALMAN_Q_MULTS
        for qs in KALMAN_Q_SEASON_MULTS
    )


@dataclass(frozen=True, slots=True)
class KalmanResult:
    """Final delta/var (rows: offense, defense) plus requested snapshots."""

    delta: NDArray[np.float64]
    var: NDArray[np.float64]
    snapshots: dict[int, tuple[NDArray[np.float64], NDArray[np.float64]]]
    n_observations: int
    params: KalmanParams

    def snapshot(self, day_ord: int | date) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
        """Return the (delta, var) snapshot requested for ``day_ord``."""
        day = _ord(day_ord)
        try:
            return self.snapshots[day]
        except KeyError as exc:
            raise KeyError(
                f"no snapshot at ordinal {day}; requested snapshots were {sorted(self.snapshots)}"
            ) from exc


class KalmanDiag:
    """Fractional diagonal Kalman filter over possession rows (batch fit).

    Snapshots taken via ``snapshots_at`` are as of the start of that day,
    before any of that day's updates, with variances drifted to that day;
    players never touched before the snapshot have ``delta=0, var=s0_side``.
    """

    def __init__(
        self,
        params: KalmanParams | None = None,
        *,
        sigma2: float | None = None,
        s0_off: float | None = None,
        s0_def: float | None = None,
        q_off: float | None = None,
        q_def: float | None = None,
        q_season_off: float = 0.0,
        q_season_def: float = 0.0,
    ) -> None:
        supplied = [
            sigma2 is not None,
            s0_off is not None,
            s0_def is not None,
            q_off is not None,
            q_def is not None,
        ]
        if params is not None:
            if any(supplied) or q_season_off != 0.0 or q_season_def != 0.0:
                raise ValueError("pass either params or explicit parameters, not both")
            self.params = params
        else:
            if not all(supplied):
                raise ValueError("KalmanDiag requires params, or sigma2/s0_off/s0_def/q_off/q_def")
            self.params = KalmanParams(
                sigma2=float(sigma2),  # type: ignore[arg-type]
                s0_off=float(s0_off),  # type: ignore[arg-type]
                s0_def=float(s0_def),  # type: ignore[arg-type]
                q_off=float(q_off),  # type: ignore[arg-type]
                q_def=float(q_def),  # type: ignore[arg-type]
                q_season_off=float(q_season_off),
                q_season_def=float(q_season_def),
            )

    @classmethod
    def from_ridge(
        cls,
        sigma2: float,
        ridge_off: float = OFFENSE_RIDGE,
        ridge_def: float = DEFENSE_RIDGE,
        *,
        q_mult: float = 1.0,
        q_season_mult: float = 0.0,
    ) -> KalmanDiag:
        """Frozen-grid filter: entry ``s0_side = sigma2 / ridge_side``."""
        return cls(
            KalmanParams.from_ridge(
                sigma2, ridge_off, ridge_def, q_mult=q_mult, q_season_mult=q_season_mult
            )
        )

    def fit(
        self,
        X: csr_matrix,
        y: NDArray[np.float64],
        known_ord: NDArray[np.int64] | Sequence[int],
        season: NDArray[np.int64] | Sequence[int],
        *,
        prior_offset: NDArray[np.float64] | None = None,
        level: NDArray[np.float64] | None = None,
        offset: NDArray[np.float64] | None = None,
        snapshots_at: Sequence[int | date] = (),
    ) -> KalmanResult:
        """Run the filter over rows in (required) nondecreasing date order.

        ``z = y - prior_offset - level`` (either term may be omitted = 0), or
        ``z = y - offset`` if ``offset`` is given (the two forms are mutually
        exclusive).  ``snapshots_at`` ordinals/dates each get a strictly
        earlier-only snapshot as of the start of that day.
        """
        if offset is not None and (prior_offset is not None or level is not None):
            raise ValueError("pass offset, or prior_offset/level -- not both")
        matrix = _as_csr(X)
        n_rows, n_players = _validate_design(matrix, check_intercept=False)
        response = _finite_vector(y, "y")
        if len(response) != n_rows:
            raise ValueError("y must align with design rows")
        days = np.asarray(known_ord)
        seasons = np.asarray(season)
        if days.shape != (n_rows,) or seasons.shape != (n_rows,):
            raise ValueError("known_ord/season must align with design rows")
        if days.dtype.kind not in "iu" or seasons.dtype.kind not in "iu":
            raise ValueError("known_ord/season must hold integer ordinals / season years")
        days_i = days.astype(np.int64)
        seasons_i = seasons.astype(np.int64)
        if n_rows > 1 and (np.any(np.diff(days_i) < 0) or np.any(np.diff(seasons_i) < 0)):
            raise ValueError("observations must be in nondecreasing (known_ord, season) order")
        if offset is not None:
            z = response - _finite_vector(offset, "offset")
        else:
            z = response.copy()
            if prior_offset is not None:
                z = z - _finite_vector(prior_offset, "prior_offset")
            if level is not None:
                z = z - _finite_vector(level, "level")
        if not np.all(np.isfinite(z)):
            raise ValueError("adjusted response z must be finite")

        snap_days = sorted({_ord(d) for d in snapshots_at})
        # Season in effect at each snapshot day (start of day): the season of
        # that day's rows if it has any, else the last row strictly before it
        # (the first row's season before the first row, where all variances
        # are the entry prior s0 and the season term is inert).
        snap_season: dict[int, int] = {}
        for day in snap_days:
            pos = int(np.searchsorted(days_i, day, side="left"))
            if pos < n_rows and int(days_i[pos]) == day:
                snap_season[day] = int(seasons_i[pos])
            elif pos > 0:
                snap_season[day] = int(seasons_i[pos - 1])
            else:
                snap_season[day] = int(seasons_i[0])

        params = self.params
        d_off = [0.0] * n_players
        d_def = [0.0] * n_players
        p_off = [0.0] * n_players
        p_def = [0.0] * n_players
        seen = [False] * n_players
        last_day = [0] * n_players
        last_season = [0] * n_players

        def capture(day: int, season_at: int) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
            seen_a = np.asarray(seen, dtype=bool)
            delta = np.array([d_off, d_def], dtype=np.float64)
            var = np.empty((2, n_players), dtype=np.float64)
            drift_days = np.maximum(day - np.asarray(last_day, dtype=np.float64), 0.0)
            drift_seasons = np.maximum(season_at - np.asarray(last_season, dtype=np.float64), 0.0)
            var[0] = np.where(
                seen_a,
                np.asarray(p_off) + params.q_off * drift_days + params.q_season_off * drift_seasons,
                params.s0_off,
            )
            var[1] = np.where(
                seen_a,
                np.asarray(p_def) + params.q_def * drift_days + params.q_season_def * drift_seasons,
                params.s0_def,
            )
            if not (np.all(np.isfinite(delta)) and np.all(np.isfinite(var))):
                raise ValueError(
                    "Kalman filter produced non-finite delta/var (check sigma2/s0/q scale)"
                )
            return delta, var

        # Compact C arrays: indexing them from Python is much faster than
        # numpy scalar indexing over millions of entries, at CSR-sized memory.
        indptr = array("l", matrix.indptr)
        indices = array("l", matrix.indices)
        data = array("d", matrix.data)
        z_list = z.tolist()
        sigma2_loc = params.sigma2
        s0_off_loc = params.s0_off
        s0_def_loc = params.s0_def
        q_off_loc = params.q_off
        q_def_loc = params.q_def
        q_season_off_loc = params.q_season_off
        q_season_def_loc = params.q_season_def
        snapshots: dict[int, tuple[NDArray[np.float64], NDArray[np.float64]]] = {}
        snap_pos = 0
        row = 0
        while row < n_rows:
            day = int(days_i[row])
            end = row + 1
            while end < n_rows and int(days_i[end]) == day:
                end += 1
            season_day = int(seasons_i[row])
            if int(seasons_i[end - 1]) != season_day:
                raise ValueError("season must be constant within a day")
            # Strictly-earlier snapshots due on/before this day.
            while snap_pos < len(snap_days) and snap_days[snap_pos] <= day:
                snap_day = snap_days[snap_pos]
                snapshots[snap_day] = capture(snap_day, snap_season[snap_day])
                snap_pos += 1
            # Lazy entry/drift for every player appearing today, both sides.
            todays_players: set[int] = set()
            for r in range(row, end):
                for k in range(indptr[r], indptr[r + 1]):
                    col = indices[k]
                    if col == 0 or data[k] == 0.0:
                        continue
                    todays_players.add(col - 1 if col <= n_players else col - 1 - n_players)
            for player in todays_players:
                if not seen[player]:
                    seen[player] = True
                    p_off[player] = s0_off_loc
                    p_def[player] = s0_def_loc
                elif last_day[player] != day:
                    delta_days = day - last_day[player]
                    delta_seasons = season_day - last_season[player]
                    p_off[player] += q_off_loc * delta_days + q_season_off_loc * delta_seasons
                    p_def[player] += q_def_loc * delta_days + q_season_def_loc * delta_seasons
                last_day[player] = day
                last_season[player] = season_day
            # Sequential scalar updates, one possession row at a time.
            for r in range(row, end):
                agg: dict[int, float] = {}
                for k in range(indptr[r], indptr[r + 1]):
                    col = indices[k]
                    h = data[k]
                    if col == 0 or h == 0.0:
                        continue
                    agg[col] = agg.get(col, 0.0) + h
                var_s = sigma2_loc
                pred = 0.0
                for col, h in agg.items():
                    if col <= n_players:
                        idx = col - 1
                        pred += h * d_off[idx]
                        var_s += h * h * p_off[idx]
                    else:
                        idx = col - 1 - n_players
                        pred += h * d_def[idx]
                        var_s += h * h * p_def[idx]
                gain = (z_list[r] - pred) / var_s
                for col, h in agg.items():
                    if col <= n_players:
                        idx = col - 1
                        p_i = p_off[idx]
                        d_off[idx] += h * p_i * gain
                        p_off[idx] = p_i - h * h * p_i * p_i / var_s
                    else:
                        idx = col - 1 - n_players
                        p_i = p_def[idx]
                        d_def[idx] += h * p_i * gain
                        p_def[idx] = p_i - h * h * p_i * p_i / var_s
            row = end
        last_day_ord = int(days_i[-1])
        delta_final, var_final = capture(last_day_ord, int(seasons_i[-1]))
        while snap_pos < len(snap_days):
            snap_day = snap_days[snap_pos]
            snapshots[snap_day] = capture(snap_day, snap_season[snap_day])
            snap_pos += 1
        return KalmanResult(
            delta=delta_final,
            var=var_final,
            snapshots=snapshots,
            n_observations=n_rows,
            params=params,
        )


def level_from_checkpoints(
    known_ord: NDArray[np.int64] | Sequence[int],
    Z: NDArray[np.float64] | None,
    checkpoints: Sequence[tuple[int | date, float, NDArray[np.float64] | Sequence[float] | None]],
) -> NDArray[np.float64]:
    """Per-row ``a + Z.gamma`` from the latest checkpoint at or before the row.

    Each checkpoint is ``(checkpoint_ord, intercept, gamma)`` and is admissible
    for a row only when ``checkpoint_ord <= known_ord`` (the checkpoint fit
    itself must use rows with ``known_ord < checkpoint_ord`` -- the caller's
    responsibility, enforced by construction in a weekly walk).  Rows before
    the first checkpoint fail closed.
    """
    if not checkpoints:
        raise ValueError("at least one checkpoint is required")
    chk_ords = np.asarray([_ord(c[0]) for c in checkpoints], dtype=np.int64)
    if np.any(np.diff(chk_ords) <= 0):
        raise ValueError("checkpoint ordinals must be strictly increasing")
    intercepts = np.asarray([float(c[1]) for c in checkpoints], dtype=np.float64)
    if not np.all(np.isfinite(intercepts)):
        raise ValueError("checkpoint intercepts must be finite")
    known = np.asarray(known_ord)
    if known.dtype.kind not in "iu":
        raise ValueError("known_ord must hold integer ordinals")
    known_i = known.astype(np.int64).ravel()
    if Z is None:
        gammas = np.zeros((len(checkpoints), 0), dtype=np.float64)
        context = np.empty((len(known_i), 0), dtype=np.float64)
        for chk in checkpoints:
            if chk[2] is not None and len(chk[2]):
                raise ValueError("checkpoints carry gamma but Z is None")
    else:
        context = np.asarray(Z, dtype=np.float64)
        if context.ndim == 1:
            context = context.reshape(-1, 1)
        if context.shape[0] != len(known_i):
            raise ValueError("Z must align with known_ord")
        if not np.all(np.isfinite(context)):
            raise ValueError("Z must be finite")
        gamma_rows = []
        for chk in checkpoints:
            if chk[2] is None:
                raise ValueError("checkpoints must carry gamma when Z is supplied")
            gamma_rows.append(_finite_vector(chk[2], "checkpoint gamma"))
        gammas = np.vstack(gamma_rows)
        if gammas.shape[1] != context.shape[1]:
            raise ValueError("checkpoint gamma length must match Z columns")
    pick = np.searchsorted(chk_ords, known_i, side="right") - 1
    if np.any(pick < 0):
        raise ValueError("some rows precede the first checkpoint (no strictly-earlier level)")
    levels = intercepts[pick].copy()
    if context.shape[1]:
        levels = levels + np.einsum("ij,ij->i", context, gammas[pick])
    return levels.reshape(np.asarray(known_ord).shape)
