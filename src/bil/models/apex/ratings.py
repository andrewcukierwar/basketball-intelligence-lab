"""APEX Daily 3-Channel Correlated Kalman Filter + Predetermined Four-Factor Reconciliation.

Fixes all Phase 2.5 audit findings:
  1. Uses strictly predetermined ``FOUR_FACTOR_RULES`` (zero 2024-25 fitted constants).
  2. Mutually exclusive offseason transition vs daily drift (``step_state_clock``), matching
     ``bil_joint.py`` and eliminating offseason double-drift covariance inflation.
  3. Hard season admissibility guard (``season_end <= MAX_SEASON_END = 2026``, zero 2026-27).
"""

from __future__ import annotations

import numpy as np
from numpy.typing import NDArray
from scipy import sparse  # type: ignore[import-untyped]
from scipy.linalg import solve_triangular  # type: ignore[import-untyped]
from scipy.linalg.blas import dsyrk  # type: ignore[import-untyped]

from bil.models import bil_joint as bj
from bil.models import bil_xrapm_pure as pure
from bil.models import four_factors as ff
from bil.models.apex.config import (
    FOUR_FACTOR_RULES,
    MAX_SEASON_END,
    SPREAD_MULTIPLIER,
    FourFactorRules,
    require_admissible_season,
)

FloatArray = NDArray[np.float64]
IntArray = NDArray[np.int64]

C = pure.CONTEXT  # 9
TEAMS = pure.TEAMS  # 30
FIXED = pure.FIXED  # 69


def reconcile_four_factors(
    total: FloatArray,
    raw_factors: FloatArray,
    side: int,
    rules: FourFactorRules = FOUR_FACTOR_RULES,
) -> FloatArray:
    """Reconcile raw 4-factor estimates so they sum EXACTLY to ``total`` using predetermined rules."""
    if raw_factors.ndim != 2 or raw_factors.shape[1] != 4:
        raise ValueError(f"Expected (N, 4) raw_factors, got {raw_factors.shape}")
    if side not in (0, 1):
        raise ValueError(f"side must be 0 (offense) or 1 (defense), got {side}")
    size = np.asarray(rules.size[side], dtype=np.float64)
    share = np.asarray(rules.share[side], dtype=np.float64)
    scaled = raw_factors * size[None, :]
    residual = total - scaled.sum(axis=1)
    reconciled: FloatArray = scaled + residual[:, None] * share[None, :]
    return reconciled


class PriorStage:
    """Online ridge regression for one feature block onto multi-target possession sums."""

    def __init__(self, k: int, pen_o: float, pen_d: float, n_tgt: int = 3) -> None:
        self.k = k
        self.n_tgt = n_tgt
        n = C + 2 * k
        self.done_g: FloatArray = np.zeros((n - 1, n - 1), dtype=np.float64)
        self.done_m: FloatArray = np.zeros((n - 1, n_tgt), dtype=np.float64)
        self.g: FloatArray = np.zeros((n, n), dtype=np.float64)
        self.m: FloatArray = np.zeros((n, n_tgt), dtype=np.float64)
        self.pen: FloatArray = np.diag(
            np.r_[np.full(C - 1, 10.0), np.full(k, pen_o), np.full(k, pen_d)]
        )
        self._w_cache: FloatArray | None = None

    def _sums(self) -> tuple[FloatArray, FloatArray]:
        a, b = pure._without_intercept(self.g, self.m)
        return self.done_g + a, self.done_m + b

    def end_season(self) -> None:
        a, b = pure._without_intercept(self.g, self.m)
        self.done_g += a
        self.done_m += b
        self.g.fill(0.0)
        self.m.fill(0.0)
        self._w_cache = None

    def refresh_weights(self) -> None:
        a, b = self._sums()
        if np.max(np.abs(b)) < 1e-12:
            self._w_cache = np.zeros((2 * self.k, self.n_tgt), dtype=np.float64)
        else:
            self._w_cache = pure._solve(a + self.pen, b)[C - 1 :]

    def predict(self, x: FloatArray) -> tuple[FloatArray, FloatArray]:
        if self._w_cache is None:
            self.refresh_weights()
        assert self._w_cache is not None
        return x @ self._w_cache[: self.k], x @ self._w_cache[self.k :]

    def learn(
        self,
        gram_sub: FloatArray,
        mom_sub: FloatArray,
        x_act: FloatArray,
        known_o: FloatArray | None = None,
        known_d: FloatArray | None = None,
    ) -> None:
        m = len(x_act)
        if known_o is not None and known_d is not None:
            known = np.vstack([np.zeros((C, self.n_tgt)), known_o, known_d])
            mom_use = mom_sub - gram_sub @ known
        else:
            mom_use = mom_sub
        g_cc = gram_sub[:C, :C]
        g_co = gram_sub[:C, C : C + m] @ x_act
        g_cd = gram_sub[:C, C + m :] @ x_act
        g_oo = x_act.T @ gram_sub[C : C + m, C : C + m] @ x_act
        g_od = x_act.T @ gram_sub[C : C + m, C + m :] @ x_act
        g_dd = x_act.T @ gram_sub[C + m :, C + m :] @ x_act
        k = self.k
        self.g[:C, :C] += g_cc
        self.g[:C, C : C + k] += g_co
        self.g[C : C + k, :C] += g_co.T
        self.g[:C, C + k :] += g_cd
        self.g[C + k :, :C] += g_cd.T
        self.g[C : C + k, C : C + k] += g_oo
        self.g[C : C + k, C + k :] += g_od
        self.g[C + k :, C : C + k] += g_od.T
        self.g[C + k :, C + k :] += g_dd
        self.m[:C] += mom_use[:C]
        self.m[C : C + k] += x_act.T @ mom_use[C : C + m]
        self.m[C + k :] += x_act.T @ mom_use[C + m :]
        self._w_cache = None


class ScalarKalman:
    """1D Gaussian state-space filter for one Dean Oliver Four-Factor channel."""

    def __init__(self, factor_idx: int) -> None:
        self.s = ff.settings(factor_idx)
        self.players: IntArray = np.zeros(0, dtype=np.int64)
        self.mean: FloatArray = np.zeros(FIXED, dtype=np.float64)
        first = np.r_[1e4, np.full(C - 1, 100.0), np.full(2 * TEAMS, self.s.entry_team)]
        self.cov: FloatArray = np.diag(first)

    def new_season(self, day: int, last_seen: IntArray) -> None:
        s = self.s
        k = self.players.size
        stay = np.flatnonzero(day - last_seen[self.players] <= s.forget_days)
        keep = np.r_[np.arange(FIXED), FIXED + stay, FIXED + k + stay]
        m = stay.size
        fade = np.r_[
            0.0,
            np.ones(C - 1),
            np.full(2 * TEAMS, s.keep_team),
            np.full(2 * m, s.keep_player),
        ]
        added = np.r_[
            25.0,
            np.ones(C - 1),
            np.full(2 * TEAMS, s.season_team),
            np.full(m, s.season_offense),
            np.full(m, s.season_defense),
        ]
        self.players = self.players[stay]
        self.mean = self.mean[keep] * np.r_[1.0, fade[1:]]
        self.cov = self.cov[np.ix_(keep, keep)] * fade[:, None] * fade
        self.cov[np.arange(keep.size), np.arange(keep.size)] += added

    def drift(self, days: int) -> None:
        if days <= 0:
            return
        s = self.s
        k = self.players.size
        added = np.r_[
            0.05,
            np.zeros(C - 1),
            np.full(2 * TEAMS, s.day_team * days),
            np.full(k, s.day_offense * days),
            np.full(k, s.day_defense * days),
        ]
        idx = np.arange(added.size)
        self.cov[idx, idx] += added

    def enter_and_trade(self, present: IntArray, moved_pids: set[int]) -> None:
        s = self.s
        new = np.setdiff1d(present, self.players)
        if new.size:
            k, m = self.players.size, new.size
            old = np.r_[np.arange(FIXED + k), np.arange(FIXED + k + m, FIXED + 2 * k + m)]
            size = FIXED + 2 * (k + m)
            mean = np.zeros(size, dtype=np.float64)
            mean[old] = self.mean
            cov = np.zeros((size, size), dtype=np.float64)
            cov[np.ix_(old, old)] = self.cov
            fresh = np.arange(m)
            cov[FIXED + k + fresh, FIXED + k + fresh] += s.entry_offense
            cov[FIXED + 2 * k + m + fresh, FIXED + 2 * k + m + fresh] += s.entry_defense
            self.players = np.r_[self.players, new]
            self.mean = mean
            self.cov = cov
        if moved_pids:
            k = self.players.size
            moved = [i for i, p in enumerate(self.players.tolist()) if p in moved_pids]
            if moved:
                at = FIXED + np.array(moved)
                self.cov[at, at] += s.trade_offense
                self.cov[at + k, at + k] += s.trade_defense

    def absorb(
        self,
        active: IntArray,
        gram: FloatArray,
        moment_1d: FloatArray,
        prior_o: FloatArray,
        prior_d: FloatArray,
    ) -> None:
        where = np.full(prior_o.shape[0], -1, dtype=np.int64)
        where[self.players] = np.arange(self.players.size)
        at = where[active]
        k, m = self.players.size, active.size
        cols = np.r_[np.arange(FIXED), FIXED + at, FIXED + k + at]
        now = self.mean[cols].copy()
        now[FIXED : FIXED + m] += prior_o[active]
        now[FIXED + m :] += prior_d[active]
        used = np.flatnonzero(np.diag(gram) > 0)
        cols = cols[used]
        g = gram[np.ix_(used, used)]
        n = cols.size
        inv_sqrt = 1.0 / np.sqrt(self.s.noise)
        slope = (moment_1d[used] - g @ now[used]) * inv_sqrt
        half = np.linalg.cholesky(g + 1e-6 * np.eye(n))
        part = (self.cov[:, cols] @ half) * inv_sqrt
        inner = np.eye(n) + (half.T @ part[cols]) * inv_sqrt
        lower = np.linalg.cholesky(inner)
        gain = solve_triangular(lower, part.T, lower=True, check_finite=False)
        white = solve_triangular(half, slope, lower=True, check_finite=False)
        z = solve_triangular(lower, white, lower=True, check_finite=False)
        self.mean = self.mean + gain.T @ z
        cov = dsyrk(-1.0, gain, beta=1.0, c=np.asfortranarray(self.cov), trans=1, lower=1)
        cov = np.tril(cov)
        self.cov = cov + np.tril(cov, -1).T

    def read(self, prior_o: FloatArray, prior_d: FloatArray) -> tuple[FloatArray, FloatArray]:
        k = self.players.size
        off, defn = prior_o.copy(), prior_d.copy()
        if k:
            off[self.players] += self.mean[FIXED : FIXED + k]
            defn[self.players] += self.mean[FIXED + k : FIXED + 2 * k]
            off -= off[self.players].mean()
            defn -= defn[self.players].mean()
        return off, defn


def step_state_clock(
    state: bj._State,
    ff_filters: list[ScalarKalman],
    season_year: int,
    day: int,
    current_season: int | None,
    previous_day: int | None,
    last_seen: IntArray,
    s_filter: pure.Settings,
    shape: FloatArray,
    *,
    max_season_end: int = MAX_SEASON_END,
    allow_authorized_2027: bool = False,
) -> tuple[bj._State, int, int, str]:
    """Advance both 3-channel and 4-factor filters cleanly with mutually exclusive transitions.

    Matches ``bil_joint.joint_ratings``: on a new season boundary, applies ONLY ``_new_season``
    (never stacking offseason daily drift on top of season variance inflation). Within a season,
    applies ``_drift(day - previous_day)``. Enforces ``season_year + 1 <= max_season_end``.
    """
    require_admissible_season(
        season_year + 1,
        max_season_end=max_season_end,
        allow_authorized_2027=allow_authorized_2027,
    )
    if current_season is not None and season_year != current_season:
        state = bj._new_season(state, day, last_seen, s_filter, shape)
        for flt in ff_filters:
            flt.new_season(day, last_seen)
        return state, season_year, day, "new_season"
    if previous_day is not None and day > previous_day:
        delta = day - previous_day
        bj._drift(state, delta, s_filter, shape)
        for flt in ff_filters:
            flt.drift(delta)
        return state, season_year, day, "drift"
    return state, season_year, day, "init"


def fast_block(
    p_lo: int,
    p_hi: int,
    s_lo: int,
    s_hi: int,
    seg_p: NDArray[np.int32],
    s_w_all: FloatArray,
    s_off_all: IntArray,
    s_def_all: IntArray,
    ctx_all: FloatArray,
    ot_all: IntArray,
    dt_all: IntArray,
    w_lev_all: FloatArray,
    sqrt_w_all: FloatArray,
    y_all: FloatArray,
) -> tuple[IntArray, FloatArray, FloatArray, dict[int, int]]:
    """Vectorized sparse Gram & 7-target Moment for a contiguous possession slice."""
    n_p = p_hi - p_lo
    s_pos = seg_p[s_lo:s_hi] - p_lo
    s_w = s_w_all[s_lo:s_hi]
    so = s_off_all[s_lo:s_hi]
    sd = s_def_all[s_lo:s_hi]
    active = np.unique(np.concatenate([so.ravel(), sd.ravel()]))
    m = active.size
    ao = np.searchsorted(active, so)
    ad = np.searchsorted(active, sd)

    ot = ot_all[p_lo:p_hi]
    dt_ = dt_all[p_lo:p_hi]
    team_of: dict[int, int] = {}
    ot_seg = ot[s_pos]
    dt_seg = dt_[s_pos]
    for j in range(5):
        team_of.update(zip(so[:, j].tolist(), ot_seg.tolist(), strict=True))
        team_of.update(zip(sd[:, j].tolist(), dt_seg.tolist(), strict=True))

    r_idx = np.arange(n_p, dtype=np.int32)
    ctx_b = np.column_stack([np.ones(n_p), ctx_all[p_lo:p_hi]])
    rows_l = [np.repeat(r_idx, C), r_idx, r_idx, np.repeat(s_pos, 5), np.repeat(s_pos, 5)]
    cols_l = [
        np.tile(np.arange(C, dtype=np.int32), n_p),
        (C + ot).astype(np.int32),
        (C + TEAMS + dt_).astype(np.int32),
        (FIXED + ao.ravel()).astype(np.int32),
        (FIXED + m + ad.ravel()).astype(np.int32),
    ]
    vals_l = [ctx_b.ravel(), np.ones(n_p), -np.ones(n_p), np.repeat(s_w, 5), -np.repeat(s_w, 5)]
    x_mat = sparse.coo_matrix(
        (np.concatenate(vals_l), (np.concatenate(rows_l), np.concatenate(cols_l))),
        shape=(n_p, FIXED + 2 * m),
    ).tocsr()
    xw = x_mat.multiply(sqrt_w_all[p_lo:p_hi, None])
    gram: FloatArray = (xw.T @ xw).toarray()
    mom: FloatArray = x_mat.T @ (y_all[p_lo:p_hi] * w_lev_all[p_lo:p_hi, None])
    return active, gram, mom, team_of


def extract_snapshot(
    state: bj._State,
    ff_filters: list[ScalarKalman],
    players: IntArray,
    prior_o: FloatArray,
    prior_d: FloatArray,
    ff_prior_o: FloatArray,
    ff_prior_d: FloatArray,
    rules: FourFactorRules = FOUR_FACTOR_RULES,
) -> tuple[
    FloatArray,
    FloatArray,
    FloatArray,
    FloatArray,
    FloatArray,
    FloatArray,
    FloatArray,
    FloatArray,
    FloatArray,
]:
    """Extract centered O/D ratings, posterior SDs, exact closing 4-factors, and team residuals."""
    n = players.size
    k = state.players.size
    o_full = prior_o[:, 0].copy()
    d_full = prior_d[:, 0].copy()
    o_sd = np.full(n, 1.4 * SPREAD_MULTIPLIER, dtype=np.float64)
    d_sd = np.full(n, 1.4 * SPREAD_MULTIPLIER, dtype=np.float64)
    net_sd = np.full(n, 1.9 * SPREAD_MULTIPLIER, dtype=np.float64)
    if k:
        o_sl = slice(FIXED, FIXED + k)
        d_sl = slice(FIXED + k, FIXED + 2 * k)
        o_full[state.players] += state.mean[0, o_sl]
        d_full[state.players] += state.mean[0, d_sl]
        o_full -= o_full[state.players].mean()
        d_full -= d_full[state.players].mean()
        c_oo = state.cov[o_sl, o_sl]
        c_dd = state.cov[d_sl, d_sl]
        c_od = state.cov[o_sl, d_sl]
        vo = np.maximum(0.05, np.diag(c_oo) - c_oo.mean(1) - c_oo.mean(0) + c_oo.mean())
        vd = np.maximum(0.05, np.diag(c_dd) - c_dd.mean(1) - c_dd.mean(0) + c_dd.mean())
        cod = np.diag(c_od) - c_od.mean(1) - c_od.mean(0) + c_od.mean()
        vn = np.maximum(0.08, vo + vd + 2.0 * cod)
        o_sd[state.players] = SPREAD_MULTIPLIER * np.sqrt(vo)
        d_sd[state.players] = SPREAD_MULTIPLIER * np.sqrt(vd)
        net_sd[state.players] = SPREAD_MULTIPLIER * np.sqrt(vn)

    o_raw = np.zeros((n, 4), dtype=np.float64)
    d_raw = np.zeros((n, 4), dtype=np.float64)
    for fi in range(4):
        fo, fd = ff_filters[fi].read(ff_prior_o[:, fi], ff_prior_d[:, fi])
        o_raw[:, fi] = fo
        d_raw[:, fi] = fd
    o_ff = reconcile_four_factors(o_full, o_raw, 0, rules)
    d_ff = reconcile_four_factors(d_full, d_raw, 1, rules)

    teams = state.mean[0, C:FIXED]
    return (
        o_full,
        d_full,
        o_sd,
        d_sd,
        net_sd,
        o_ff,
        d_ff,
        teams[:TEAMS].copy(),
        teams[TEAMS:].copy(),
    )
