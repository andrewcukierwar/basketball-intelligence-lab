"""Tests for the experimental fixed-α LEBRON ridge (#381)."""

from __future__ import annotations

from datetime import date

import numpy as np
import pytest

from bil.models.lebron import penalty, rapm
from bil.models.rapm.multiseason import build_matrix

START = date(2020, 12, 22).toordinal()


def _rows(n_days: int, per_day: int = 40, seed: int = 0, copies: int = 1) -> rapm.Rows:
    rng = np.random.default_rng(seed)
    n = n_days * per_day
    draws = np.array([rng.permutation(np.arange(1, 15))[:10] for _ in range(n)], dtype=np.int64)
    off, dfn = np.sort(draws[:, :5], axis=1), np.sort(draws[:, 5:], axis=1)
    noise = rng.normal(0, 25, n)
    y = {f"{t}:{c}": 100.0 + noise for t in rapm.TARGETS for c in ("season", "asof")}
    for c in ("season", "asof"):
        y[f"shooter:{c}"] = y[f"shooter:{c}"] + 6.0 * (off == 2).any(axis=1)
        y[f"team:{c}"] = y[f"team:{c}"] - 6.0 * (dfn == 11).any(axis=1)
    day = np.repeat(np.arange(START, START + n_days), per_day).astype(np.int64)
    rep = np.tile(np.arange(n), copies)  # each possession `copies` times
    return rapm.Rows(
        season=np.full(n * copies, 2020, dtype=np.int64),
        day=day[rep],
        y={k: v[rep] for k, v in y.items()},
        design=build_matrix(off[rep], dfn[rep]),
    )


def _prior(m: int) -> tuple[np.ndarray, np.ndarray]:
    return np.linspace(-1.5, 1.5, m), np.linspace(1.0, -1.0, m)


def test_exact_solve_matches_the_reference_fit() -> None:
    rows = _rows(20)
    index = np.flatnonzero(rows.day < START + 15).astype(np.int64)
    weights = 0.5 ** ((START + 15 - rows.day[index]) / 30.0)
    po, pd = _prior(rows.design.size)
    for lam in (0.01, 0.3):
        alpha = lam * float(weights.sum()) / 2
        (_, o, d), = penalty.ratings(rows, index, weights, po, pd, [alpha])  # fmt: skip
        ref_o = rapm.fit_window(rows, index, weights, "shooter:asof", po, pd, lam)
        ref_d = rapm.fit_window(rows, index, weights, "team:asof", po, pd, lam)
        np.testing.assert_allclose(o, rapm.centered(ref_o.offense, ref_o.off_weight), atol=1e-6)
        np.testing.assert_allclose(d, rapm.centered(ref_d.defense, ref_d.def_weight), atol=1e-6)


def test_fixed_alpha_lets_more_data_move_the_prior_and_scaled_alpha_does_not() -> None:
    once, twice = _rows(10, seed=1), _rows(10, seed=1, copies=2)
    po, pd = _prior(once.design.size)

    def movement(rows: rapm.Rows, alpha: float) -> float:
        index = np.arange(rows.day.size, dtype=np.int64)
        weights = np.ones(index.size)
        exposure = np.asarray(weights @ rows.design.on_court[index]).ravel()
        m = rows.design.size
        prior = rapm.centered(po, exposure[:m]) + rapm.centered(pd, exposure[m:])
        (_, o, d), = penalty.ratings(rows, index, weights, po, pd, [alpha])  # fmt: skip
        return float(np.abs(o + d - prior).max())

    n = float(once.day.size)
    # Fixed α: doubling the evidence moves ratings further from the prior.
    assert movement(twice, 500.0) > 1.2 * movement(once, 500.0)
    # α = λ·n/2: data and penalty double together, so nothing changes.
    assert movement(twice, 0.1 * 2 * n / 2) == pytest.approx(movement(once, 0.1 * n / 2))


def test_holdouts_score_each_regular_season_possession_once_after_its_cutoff() -> None:
    rows = _rows(60, per_day=10)
    playoff = rows.day >= START + 50
    cuts = penalty.cutoffs(rows, 2020)
    assert cuts[: len(penalty.EARLY_DAYS)] == [START + k for k in penalty.EARLY_DAYS]
    late = cuts[len(penalty.EARLY_DAYS) - 1 :]  # from day 14 on
    assert all(b - a == penalty.STEP_DAYS for a, b in zip(late, late[1:], strict=False))
    held = penalty.holdouts(rows, playoff, 2020)
    scored = np.concatenate([h for _, h in held])
    assert np.array_equal(np.sort(scored), np.flatnonzero(~playoff))
    for cutoff, hold in held:
        assert rows.day[hold].min() >= cutoff
        assert rapm.season_window(rows, 2020, cutoff).size == int((rows.day < cutoff).sum())


def test_holdouts_stop_at_the_development_cutoff() -> None:
    rows = _rows(30, per_day=5)
    rows.day = rows.day - START + rapm.DEV_END.toordinal() - 10
    held = penalty.holdouts(rows, np.zeros(rows.day.size, dtype=bool), 2020)
    assert all(int(rows.day[h].max()) < rapm.DEV_END.toordinal() for _, h in held)


def test_recent_level_is_a_decayed_mean_across_seasons() -> None:
    rows = _rows(10, per_day=5)
    rows.season[rows.day >= START + 5] = 2021
    cutoff = START + 5
    index = rapm.season_window(rows, 2021, cutoff)  # empty: first day of 2021
    early = rows.day < cutoff
    w = 0.5 ** ((cutoff - rows.day[early]) / 30.0)
    expected = float(np.average(rows.y["none:asof"][early], weights=w))
    assert penalty.level(rows, "recent:30", index, np.ones(0), cutoff) == pytest.approx(expected)


def test_reference_fit_window_supports_the_fixed_penalty() -> None:
    rows = _rows(12, seed=2)
    index = np.arange(rows.day.size, dtype=np.int64)
    weights = np.ones(index.size)
    po, pd = _prior(rows.design.size)
    fit = rapm.fit_window(rows, index, weights, "shooter:asof", po, pd, 800.0, penalty="fixed")
    (_, o, _), = penalty.ratings(rows, index, weights, po, pd, [800.0])  # fmt: skip
    np.testing.assert_allclose(rapm.centered(fit.offense, fit.off_weight), o, atol=1e-6)
    scaled = rapm.fit_window(rows, index, weights, "shooter:asof", po, pd, 0.2)
    same = rapm.fit_window(
        rows, index, weights, "shooter:asof", po, pd, 0.2 * index.size / 2, penalty="fixed"
    )
    np.testing.assert_allclose(scaled.offense, same.offense, atol=1e-9)
    with pytest.raises(ValueError, match="unknown penalty"):
        rapm.fit_window(rows, index, weights, "shooter:asof", po, pd, 1.0, penalty="other")
