"""Synthetic tests for the M12 v2 solver (#683); no data files are read."""

from __future__ import annotations

import numpy as np
import pytest
from numpy.typing import NDArray
from scipy.sparse import csr_matrix

from bil.models.m12_luck import build_fractional_design, fit_effects, predict_effects
from bil.models.m12_v2_solver import (
    KalmanDiag,
    KalmanParams,
    decay_weights,
    fit_context_ridge,
    kalman_grid_params,
    level_from_checkpoints,
    predict_ridge,
    v1_centered,
)


def _segment_players(
    rng: np.random.Generator, n_segments: int, pool: NDArray[np.int64], skewed: bool
) -> NDArray[np.int64]:
    """(n_segments, 10) distinct player ids drawn from ``pool``."""
    if len(pool) < 10:
        raise ValueError("pool must contain at least 10 players")
    uniforms = np.maximum(rng.random((n_segments, len(pool))), 1e-300)
    if skewed:
        # Exponential race: smallest clocks are a weighted sample without replacement.
        weights = 1.0 / (np.arange(len(pool), dtype=np.float64) + 1.0)
        order = np.argsort(-np.log(uniforms) / weights[None, :], axis=1)
    else:
        order = np.argsort(uniforms, axis=1)
    return pool[order[:, :10]]


def _design(
    rng: np.random.Generator,
    *,
    n: int,
    n_players: int,
    n_active: int,
    two_segment_prob: float = 0.0,
    skewed: bool = False,
) -> csr_matrix:
    counts = 1 + (rng.random(n) < two_segment_prob).astype(np.int64)
    seg_possession = np.repeat(np.arange(n), counts)
    shares = np.ones(int(counts.sum()), dtype=np.float64)
    starts = np.zeros(n, dtype=np.int64)
    starts[1:] = np.cumsum(counts)[:-1]
    first = starts[counts == 2]
    if len(first):
        u = rng.uniform(0.25, 0.75, size=len(first))
        shares[first] = u
        shares[first + 1] = 1.0 - u
    pool = np.arange(1, n_active + 1, dtype=np.int64)
    vals = _segment_players(rng, len(seg_possession), pool, skewed)
    return build_fractional_design(
        seg_possession,
        shares,
        vals[:, :5],
        vals[:, 5:],
        tuple(range(1, n_players + 1)),
        n,
    )


def _response(
    rng: np.random.Generator, X: csr_matrix, *, intercept: float = 104.0, noise: float = 10.0
) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    n_players = (X.shape[1] - 1) // 2
    true = rng.normal(0.0, 2.0, size=2 * n_players)
    y = intercept + np.asarray(X[:, 1:] @ true).ravel() + rng.normal(0.0, noise, size=X.shape[0])
    return y, true


@pytest.mark.parametrize(
    ("seed", "n", "n_players", "n_active", "two_segment_prob", "skewed"),
    [
        (0, 2500, 34, 30, 0.3, False),
        (1, 2500, 30, 26, 0.3, True),
        (2, 900, 12, 10, 0.0, False),
        (3, 1800, 24, 24, 0.45, True),
    ],
)
def test_matches_v1_predictions_and_centered_effects(
    seed: int, n: int, n_players: int, n_active: int, two_segment_prob: float, skewed: bool
) -> None:
    rng = np.random.default_rng(seed)
    X = _design(
        rng,
        n=n,
        n_players=n_players,
        n_active=n_active,
        two_segment_prob=two_segment_prob,
        skewed=skewed,
    )
    y, _ = _response(rng, X)
    player_ids = tuple(range(1, n_players + 1))
    intercept_v1, eff_v1 = fit_effects(X, player_ids, y)
    pred_v1 = predict_effects(intercept_v1, eff_v1, X)

    fit = fit_context_ridge(X, y)
    # Raw predictions reproduce v1 on training rows.
    pred = predict_ridge(fit, X)
    assert np.max(np.abs(pred - pred_v1)) <= 1e-6
    # Effects reproduce v1 after the documented centering convention.
    centered = v1_centered(fit)
    eff_centered = np.concatenate([centered.eff_off, centered.eff_def])
    assert np.max(np.abs(eff_centered - eff_v1)) <= 1e-6
    assert abs(centered.intercept - intercept_v1) <= 1e-6
    # Inactive players (ids beyond the active pool) are exactly zero everywhere.
    if n_active < n_players:
        assert np.all(fit.eff_off[n_active:] == 0.0)
        assert np.all(fit.eff_def[n_active:] == 0.0)
        assert np.all(eff_v1[:n_players][n_active:] == 0.0)
    # Fresh rows using only training-active players: raw predictions match v1.
    active_ids = np.flatnonzero((fit.exposure_off > 0) | (fit.exposure_def > 0)) + 1
    vals = _segment_players(rng, 300, active_ids.astype(np.int64), False)
    score = build_fractional_design(
        np.arange(300), np.ones(300), vals[:, :5], vals[:, 5:], player_ids, 300
    )
    pred_score_v1 = predict_effects(intercept_v1, eff_v1, score)
    assert np.max(np.abs(predict_ridge(fit, score) - pred_score_v1)) <= 1e-6


def test_weighted_context_fit_kkt_and_summaries() -> None:
    rng = np.random.default_rng(7)
    n, n_players, n_active = 4000, 28, 25
    X = _design(rng, n=n, n_players=n_players, n_active=n_active, two_segment_prob=0.3)
    _, true = _response(rng, X, noise=0.0)
    # Zero-mean true effects over the active pool identify the intercept.
    true = true.copy()
    true[:n_active] -= np.mean(true[:n_active])
    true[n_players : n_players + n_active] -= np.mean(true[n_players : n_players + n_active])
    Z = np.column_stack(
        [rng.normal(0.0, 5.0, n), rng.integers(0, 2, n).astype(np.float64), (rng.random(n) < 0.1)]
    )
    gamma_true = np.array([0.4, 1.5, -8.0])
    y = 103.0 + Z @ gamma_true + np.asarray(X[:, 1:] @ true).ravel() + rng.normal(0.0, 5.0, n)
    w = decay_weights(np.arange(1000, 1000 + n), 1000 + n, 900.0)
    fit = fit_context_ridge(X, y, weights=w, Z=Z, ridge_off=60.0, ridge_def=120.0)

    assert fit.gamma.shape == (3,)
    assert np.allclose(fit.gamma, gamma_true, atol=0.75)
    assert abs(fit.intercept - 103.0) <= 1.0
    assert np.all(fit.eff_off[n_active:] == 0.0)
    assert np.all(fit.eff_def[n_active:] == 0.0)

    # Weighted exposures/diag/sigma2/n_eff agree with manual computation.
    xp = X[:, 1:].toarray()
    exp_off = np.sum(np.abs(xp[:, :n_players]) * w[:, None], axis=0)
    exp_def = np.sum(np.abs(xp[:, n_players:]) * w[:, None], axis=0)
    diag_off = np.sum((xp[:, :n_players] ** 2) * w[:, None], axis=0)
    diag_def = np.sum((xp[:, n_players:] ** 2) * w[:, None], axis=0)
    assert np.allclose(fit.exposure_off, exp_off)
    assert np.allclose(fit.exposure_def, exp_def)
    assert np.allclose(fit.diag_off, diag_off)
    assert np.allclose(fit.diag_def, diag_def)
    resid = y - predict_ridge(fit, X, Z)
    assert fit.sigma2 == pytest.approx(float(np.sum(w * resid**2) / np.sum(w)))
    assert fit.n_eff == pytest.approx(float(np.sum(w) ** 2 / np.sum(w**2)))
    assert fit.n_eff < n  # decayed weights concentrate the sample

    # KKT conditions of the stated objective on the active set.
    active_off = fit.exposure_off > 0
    active_def = fit.exposure_def > 0
    grad_off = xp[:, :n_players].T @ (w * resid)
    grad_def = xp[:, n_players:].T @ (w * resid)
    assert np.allclose(grad_off[active_off], 60.0 * fit.eff_off[active_off], atol=1e-6)
    assert np.allclose(grad_def[active_def], 120.0 * fit.eff_def[active_def], atol=1e-6)
    assert np.allclose(np.column_stack([np.ones(n), Z]).T @ (w * resid), 0.0, atol=1e-6)


@pytest.mark.parametrize(
    "make_z",
    [
        lambda n: np.zeros((n, 2)),
        lambda n: np.ones((n, 1)),
        lambda n: np.column_stack([np.arange(n, dtype=np.float64), 2.0 * np.arange(n)]),
    ],
)
def test_context_rank_deficiency_fails_closed(make_z: object) -> None:
    rng = np.random.default_rng(11)
    X = _design(rng, n=300, n_players=14, n_active=12)
    y, _ = _response(rng, X)
    with pytest.raises(ValueError, match="rank deficient"):
        fit_context_ridge(X, y, Z=make_z(300))  # type: ignore[operator]


def test_active_mask_and_validation() -> None:
    rng = np.random.default_rng(13)
    X = _design(rng, n=1200, n_players=20, n_active=18)
    y, _ = _response(rng, X)
    mask = np.ones(20, dtype=bool)
    mask[[0, 3]] = False
    fit = fit_context_ridge(X, y, active=mask)
    assert fit.eff_off[0] == 0.0 and fit.eff_def[0] == 0.0
    assert fit.eff_off[3] == 0.0 and fit.eff_def[3] == 0.0
    mask2 = np.ones(40, dtype=bool)
    mask2[20] = False  # player 0 defense only
    fit2 = fit_context_ridge(X, y, active=mask2)
    assert fit2.eff_def[0] == 0.0
    with pytest.raises(ValueError, match="active"):
        fit_context_ridge(X, y, active=np.ones(7, dtype=bool))
    with pytest.raises(ValueError, match="weights must be nonnegative"):
        fit_context_ridge(X, y, weights=-np.ones(len(y)))
    with pytest.raises(ValueError, match="ridge"):
        fit_context_ridge(X, y, ridge_off=0.0)
    with pytest.raises(ValueError, match="width 1"):
        fit_context_ridge(X[:, :6].tocsr(), y)
    # No active players: intercept/context-only fit.
    fit3 = fit_context_ridge(X, y, active=np.zeros(20, dtype=bool))
    assert np.all(fit3.eff_off == 0.0) and np.all(fit3.eff_def == 0.0)
    assert fit3.intercept == pytest.approx(float(np.mean(y)))


def test_decay_weights() -> None:
    known = np.array([100, 465, 830, 1000])
    w = decay_weights(known, 1000 + 100, 365.0)
    ages = np.array([1000, 635, 270, 100], dtype=np.float64)
    assert np.allclose(w, 0.5 ** (ages / 365.0))
    assert decay_weights(np.array([999]), 1000, 365.0)[0] == pytest.approx(0.5 ** (1 / 365))
    ones = decay_weights(known, 1100, None)
    assert np.array_equal(ones, np.ones(4))
    with pytest.raises(ValueError, match="age must be >= 1"):
        decay_weights(np.array([1100]), 1100, 365.0)
    with pytest.raises(ValueError, match="age must be >= 1"):
        decay_weights(np.array([1200]), 1100, None)
    for bad in (0.0, -1.0, np.inf, np.nan):
        with pytest.raises(ValueError, match="half_life_days"):
            decay_weights(known, 1100, float(bad))


def _kalman_design(
    rng: np.random.Generator, *, days: int, per_day: int, drift_scale: float
) -> tuple[
    csr_matrix, NDArray[np.float64], NDArray[np.int64], NDArray[np.float64], NDArray[np.float64]
]:
    n_players = 50
    n = days * per_day
    X = _design(rng, n=n, n_players=n_players, n_active=n_players)
    base_off = rng.normal(0.0, 3.0, n_players)
    base_def = rng.normal(0.0, 3.0, n_players)
    dir_off = rng.normal(0.0, 1.0, n_players)
    dir_def = rng.normal(0.0, 1.0, n_players)
    dir_off /= np.std(dir_off)
    dir_def /= np.std(dir_def)
    t = np.repeat(np.linspace(0.0, 1.0, days), per_day)
    xp = X[:, 1:].toarray()
    off_truth = base_off[None, :] + t[:, None] * drift_scale * dir_off[None, :]
    def_truth = base_def[None, :] + t[:, None] * drift_scale * dir_def[None, :]
    # Row prediction uses the day's truth: rebuild via slot gather is exact here
    # because xp entries reconstruct shares; use per-player truth matrices.
    pred = np.sum(xp[:, :n_players] * off_truth, axis=1) - np.sum(
        np.abs(xp[:, n_players:]) * def_truth, axis=1
    )
    y = 105.0 + pred + rng.normal(0.0, 12.0, n)
    known = np.repeat(np.arange(738000, 738000 + days), per_day).astype(np.int64)
    return X, y, known, off_truth[-1].copy(), def_truth[-1].copy()


def _mse(a: NDArray[np.float64], b: NDArray[np.float64]) -> float:
    return float(np.mean((a - b) ** 2))


def test_kalman_static_truth_like_ridge_and_drifting_tracked_better() -> None:
    sigma2, ridge = 144.0, 100.0
    # Static truth: no-drift Kalman is comparable to the static ridge.
    rng = np.random.default_rng(0)
    X, y, known, true_off, true_def = _kalman_design(rng, days=200, per_day=40, drift_scale=0.0)
    season = np.full(len(y), 2020, dtype=np.int64)
    ridge_fit = fit_context_ridge(X, y, ridge_off=ridge, ridge_def=ridge)
    mse_ridge_static = 0.5 * (_mse(ridge_fit.eff_off, true_off) + _mse(ridge_fit.eff_def, true_def))
    static = KalmanDiag.from_ridge(sigma2, ridge, ridge, q_mult=0.0).fit(
        X, y, known, season, level=np.full(len(y), 105.0)
    )
    mse_kalman_static = 0.5 * (_mse(static.delta[0], true_off) + _mse(static.delta[1], true_def))
    assert mse_kalman_static <= 1.5 * mse_ridge_static
    assert mse_kalman_static < 1.0  # both recover a static truth far below its variance (9)

    # Drifting truth: the drifting Kalman tracks the end truth far better.
    rng = np.random.default_rng(0)
    X, y, known, true_off, true_def = _kalman_design(rng, days=200, per_day=40, drift_scale=10.0)
    ridge_fit = fit_context_ridge(X, y, ridge_off=ridge, ridge_def=ridge)
    mse_ridge_drift = 0.5 * (_mse(ridge_fit.eff_off, true_off) + _mse(ridge_fit.eff_def, true_def))
    drifting = KalmanDiag.from_ridge(sigma2, ridge, ridge, q_mult=4.0).fit(
        X, y, known, season, level=np.full(len(y), 105.0)
    )
    mse_kalman_drift = 0.5 * (_mse(drifting.delta[0], true_off) + _mse(drifting.delta[1], true_def))
    assert mse_kalman_drift < 0.5 * mse_ridge_drift


def test_kalman_snapshot_strictly_earlier_and_deterministic() -> None:
    rng = np.random.default_rng(21)
    days = np.array([100, 100, 101, 101, 102, 102, 103, 103], dtype=np.int64)
    n = len(days)
    X = _design(rng, n=n, n_players=14, n_active=12, two_segment_prob=0.25)
    y, _ = _response(rng, X, noise=5.0)
    season = np.where(days < 103, 2020, 2021).astype(np.int64)
    filt = KalmanDiag.from_ridge(100.0, 50.0, 80.0, q_mult=1.0, q_season_mult=1.0)
    base = filt.fit(X, y, days, season, snapshots_at=[99, 102, 105])
    delta_before, var_before = base.snapshot(102)

    y_mut = y.copy()
    y_mut[days >= 102] = y_mut[days >= 102] + 500.0  # same-day and future rows
    mutated_same_day = filt.fit(X, y_mut, days, season, snapshots_at=[102])
    delta_after, var_after = mutated_same_day.snapshot(102)
    assert np.array_equal(delta_before, delta_after)
    assert np.array_equal(var_before, var_after)

    y_past = y.copy()
    y_past[days == 101] += 500.0
    mutated_past = filt.fit(X, y_past, days, season, snapshots_at=[102])
    delta_past, _ = mutated_past.snapshot(102)
    assert not np.array_equal(delta_before, delta_past)

    # Determinism: identical inputs give bit-identical snapshots and finals.
    again = filt.fit(X, y, days, season, snapshots_at=[99, 102, 105])
    assert np.array_equal(base.delta, again.delta)
    assert np.array_equal(base.var, again.var)
    for day in (99, 102, 105):
        d1, v1 = base.snapshot(day)
        d2, v2 = again.snapshot(day)
        assert np.array_equal(d1, d2) and np.array_equal(v1, v2)

    # Before any touch: delta 0, var = s0 per side.
    d0, v0 = base.snapshot(99)
    assert np.all(d0 == 0.0)
    p = filt.params
    assert np.all(v0[0] == p.s0_off) and np.all(v0[1] == p.s0_def)
    with pytest.raises(KeyError, match="no snapshot"):
        base.snapshot(101)
    with pytest.raises(ValueError, match="nondecreasing"):
        filt.fit(X, y, days[::-1].copy(), season)


def test_kalman_season_boundary_drift_in_snapshot() -> None:
    rng = np.random.default_rng(31)
    # One lineup repeated on day 100 (season 2020) and day 200 (season 2021).
    n_players = 12
    pool = np.arange(1, n_players + 1)
    vals = _segment_players(rng, 4, pool, False)
    X = build_fractional_design(
        np.arange(4), np.ones(4), vals[:, :5], vals[:, 5:], tuple(range(1, n_players + 1)), 4
    )
    y = np.full(4, 100.0)
    days = np.array([100, 100, 200, 200], dtype=np.int64)
    season = np.array([2020, 2020, 2021, 2021], dtype=np.int64)
    filt = KalmanDiag.from_ridge(120.0, 60.0, 60.0, q_mult=1.0, q_season_mult=1.0)
    res = filt.fit(X, y, days, season, snapshots_at=[101, 200])
    _, var101 = res.snapshot(101)
    _, var200 = res.snapshot(200)
    p = filt.params
    touched = np.flatnonzero(var101[0] != p.s0_off)
    assert len(touched) > 0
    # From day 101 to day 200: +q*99 days and +q_season*1 boundary, per side.
    assert np.allclose(var200[0, touched] - var101[0, touched], p.q_off * 99 + p.q_season_off)
    assert np.allclose(var200[1, touched] - var101[1, touched], p.q_def * 99 + p.q_season_def)


def test_kalman_grid_and_params() -> None:
    grid = kalman_grid_params(200.0, 4000.0, 8000.0)
    assert len(grid) == 6
    first = grid[0]
    assert first.s0_off == pytest.approx(200.0 / 4000.0)
    assert first.s0_def == pytest.approx(200.0 / 8000.0)
    assert first.q_off == pytest.approx(first.s0_off / 365.0 * 0.25)
    assert first.q_season_off == 0.0
    last = grid[-1]
    assert last.q_off == pytest.approx(last.s0_off / 365.0 * 4.0)
    assert last.q_season_def == pytest.approx(last.s0_def)
    with pytest.raises(ValueError, match="sigma2"):
        KalmanParams.from_ridge(0.0)
    # Explicit-parameter construction agrees with params construction.
    a = KalmanDiag(KalmanParams(sigma2=10.0, s0_off=1.0, s0_def=2.0, q_off=0.1, q_def=0.2))
    b = KalmanDiag(sigma2=10.0, s0_off=1.0, s0_def=2.0, q_off=0.1, q_def=0.2)
    assert a.params == b.params


def _large_design(
    rng: np.random.Generator, *, n: int = 150_000, n_players: int = 2000, n_active: int = 1800
) -> csr_matrix:
    """150k-row design with a 3600-column active Schur block (review r1 B1 shape)."""
    counts = 1 + (rng.random(n) < 0.3).astype(np.int64)
    seg_possession = np.repeat(np.arange(n), counts)
    shares = np.ones(int(counts.sum()), dtype=np.float64)
    starts = np.zeros(n, dtype=np.int64)
    starts[1:] = np.cumsum(counts)[:-1]
    first = starts[counts == 2]
    u = rng.uniform(0.2, 0.8, size=len(first))
    shares[first] = u
    shares[first + 1] = 1.0 - u
    vals = rng.integers(0, n_active, size=(len(seg_possession), 10))
    for _ in range(20):
        dup = np.any(np.diff(np.sort(vals, axis=1), axis=1) == 0, axis=1)
        if not np.any(dup):
            break
        vals[dup] = rng.integers(0, n_active, size=(int(dup.sum()), 10))
    return build_fractional_design(
        seg_possession,
        shares,
        vals[:, :5] + 1,
        vals[:, 5:] + 1,
        tuple(range(1, n_players + 1)),
        n,
    )


def test_large_weighted_fit_twice_weights_unchanged_and_identical() -> None:
    """Regression for review r1 B1 (scipy packed-Cholesky heap corruption).

    Fits twice with the *same* caller weights array at production shape
    (150k rows, 3600 active player columns, 8 context columns). On the
    corrupt path the first fit mutated the caller's weights and the second
    fit raised / returned different scalars. Runtime is ~1-2 s, so this runs
    unmarked in the normal CI suite.
    """
    rng = np.random.default_rng(683150)
    n = 150_000
    X = _large_design(rng, n=n)
    y = 105.0 + rng.normal(0.0, 15.0, n)
    known = np.sort(rng.integers(735000, 735000 + 1095, size=n))
    weights = decay_weights(known, 735000 + 1096, 365.0)
    Z = rng.normal(size=(n, 8))
    weights_before = weights.copy()

    fit1 = fit_context_ridge(X, y, weights=weights, Z=Z)
    assert np.array_equal(weights, weights_before)
    fit2 = fit_context_ridge(X, y, weights=weights, Z=Z)
    assert np.array_equal(weights, weights_before)
    assert fit1.intercept == fit2.intercept
    assert np.array_equal(fit1.gamma, fit2.gamma)
    assert np.array_equal(fit1.eff_off, fit2.eff_off)
    assert np.array_equal(fit1.eff_def, fit2.eff_def)
    assert fit1.sigma2 == fit2.sigma2 and fit1.n_eff == fit2.n_eff
    assert np.all(np.isfinite(fit1.eff_off)) and np.isfinite(fit1.sigma2)


def test_v1_centered_masked_fit_uses_stored_mask() -> None:
    rng = np.random.default_rng(41)
    X = _design(rng, n=1200, n_players=20, n_active=18)
    y, _ = _response(rng, X)
    mask = np.ones(20, dtype=bool)
    mask[0] = False
    fit = fit_context_ridge(X, y, active=mask)
    assert fit.active_off is not None and not fit.active_off[0]
    assert fit.exposure_off[0] > 0  # masked out of the solve, not unexposed
    centered = v1_centered(fit)  # defaults must use the stored solve-active mask
    assert centered.eff_off[0] == 0.0 and centered.eff_def[0] == 0.0
    # Explicit masks equal the stored solve-active set (mask AND exposure > 0).
    explicit = v1_centered(
        fit,
        active_off=mask & (fit.exposure_off > 0),
        active_def=mask & (fit.exposure_def > 0),
    )
    assert np.array_equal(centered.eff_off, explicit.eff_off)
    assert np.array_equal(centered.eff_def, explicit.eff_def)
    assert centered.intercept == pytest.approx(explicit.intercept)


def test_kalman_nonfinite_result_fails_closed() -> None:
    rng = np.random.default_rng(43)
    days = np.array([100, 100, 200, 200], dtype=np.int64)
    X = _design(rng, n=4, n_players=12, n_active=12)
    y = np.full(4, 100.0)
    season = np.array([2020, 2020, 2021, 2021], dtype=np.int64)
    filt = KalmanDiag(KalmanParams(sigma2=100.0, s0_off=1.0, s0_def=1.0, q_off=1e300, q_def=1e300))
    with pytest.raises(ValueError, match="non-finite"):
        filt.fit(X, y, days, season, snapshots_at=[200])


def test_level_from_checkpoints() -> None:
    known = np.array([105, 110, 115], dtype=np.int64)
    Z = np.array([[1.0, 2.0], [1.0, 1.0], [0.0, 3.0]])
    checkpoints = [(100, 10.0, [1.0, 2.0]), (110, 20.0, [3.0, 4.0])]
    levels = level_from_checkpoints(known, Z, checkpoints)
    assert np.allclose(levels, [10.0 + 1.0 + 4.0, 20.0 + 3.0 + 4.0, 20.0 + 12.0])
    # Z=None uses intercepts only.
    assert np.allclose(level_from_checkpoints(known, None, [(100, 7.0, None)]), [7.0, 7.0, 7.0])
    with pytest.raises(ValueError, match="precede the first checkpoint"):
        level_from_checkpoints(np.array([99]), None, [(100, 7.0, None)])
    with pytest.raises(ValueError, match="strictly increasing"):
        level_from_checkpoints(known, None, [(110, 7.0, None), (110, 8.0, None)])
