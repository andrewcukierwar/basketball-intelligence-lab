"""Unit tests for M11c.3 ARC (EBV-RAPM) solver and tree decomposition (#365)."""

from __future__ import annotations

from datetime import date

import numpy as np
import pytest
from scipy.sparse import diags  # type: ignore[import-untyped]

from bil.models.arc_loki.arc import (
    EBVDailyTable,
    build_design_matrix,
    compute_decayed_ebv_leaves,
    solve_ebv_rapm_from_gram,
)


def test_ebv_rapm_exact_additivity_centering_and_joint_vs_fixed_scales() -> None:
    rng = np.random.default_rng(42)
    n_players = 20
    n_poss = 600
    player_ids = np.arange(101, 101 + n_players, dtype=np.int64)

    # Synthetic true skills split into EBV prior + RAPM residual
    ebv_leaves = rng.normal(0.0, 0.8, size=(n_players, 8))
    true_o_ebv = ebv_leaves[:, 0:4].sum(axis=1)
    true_d_ebv = ebv_leaves[:, 4:8].sum(axis=1)
    true_o = 0.85 * true_o_ebv + rng.normal(0.0, 0.5, size=n_players)
    true_d = 0.70 * true_d_ebv + rng.normal(0.0, 0.5, size=n_players)

    offense = np.empty((n_poss, 5), dtype=np.int64)
    defense = np.empty((n_poss, 5), dtype=np.int64)
    for r in range(n_poss):
        perm = rng.choice(player_ids, size=10, replace=False)
        offense[r] = perm[:5]
        defense[r] = perm[5:]

    ctx = rng.normal(0.0, 1.0, size=(n_poss, 2))
    off_i = np.searchsorted(player_ids, offense)
    def_i = np.searchsorted(player_ids, defense)
    y = (
        112.0
        + 1.5 * ctx[:, 0]
        - 0.8 * ctx[:, 1]
        + true_o[off_i].sum(axis=1)
        - true_d[def_i].sum(axis=1)
        + rng.normal(0.0, 10.0, size=n_poss)
    )
    w = rng.uniform(0.5, 1.5, size=n_poss)

    m_mat = build_design_matrix(offense, defense, ctx, player_ids)
    gram = (m_mat.T @ diags(w) @ m_mat).toarray()
    rhs = np.asarray(m_mat.T @ (w * y), dtype=np.float64)
    o_w = np.zeros(n_players, dtype=np.float64)
    d_w = np.zeros(n_players, dtype=np.float64)
    for col in range(5):
        np.add.at(o_w, off_i[:, col], w)
        np.add.at(d_w, def_i[:, col], w)

    # 1. Joint-scale fit
    fit_joint = solve_ebv_rapm_from_gram(
        gram,
        rhs,
        float(np.sum(w * y * y)),
        float(np.sum(w)),
        player_ids,
        2,
        ebv_leaves,
        o_w,
        d_w,
        lambda_o=50.0,
        lambda_d=60.0,
        fixed_scales=None,
    )
    assert fit_joint.check_additivity() < 1e-12
    # Possession-weighted neutral-rotation centering == 0.0
    assert float((o_w @ fit_joint.o_arc) / o_w.sum()) == pytest.approx(0.0, abs=1e-12)
    assert float((d_w @ fit_joint.d_arc) / d_w.sum()) == pytest.approx(0.0, abs=1e-12)
    assert fit_joint.s_o > 0.3
    assert fit_joint.s_d > 0.2

    # 2. Fixed-scale fit using exact joint scales must reproduce identical ratings & predictions
    fit_fixed = solve_ebv_rapm_from_gram(
        gram,
        rhs,
        float(np.sum(w * y * y)),
        float(np.sum(w)),
        player_ids,
        2,
        ebv_leaves,
        o_w,
        d_w,
        lambda_o=50.0,
        lambda_d=60.0,
        fixed_scales=(fit_joint.s_o, fit_joint.s_d),
    )
    assert fit_fixed.check_additivity() < 1e-12
    np.testing.assert_allclose(fit_fixed.o_arc, fit_joint.o_arc, atol=1e-8)
    np.testing.assert_allclose(fit_fixed.d_arc, fit_joint.d_arc, atol=1e-8)
    assert fit_fixed.intercept == pytest.approx(fit_joint.intercept, abs=1e-8)


def test_decayed_ebv_leaves_strict_zero_leakage() -> None:
    d1 = date(2022, 10, 20).toordinal()
    d2 = date(2022, 10, 25).toordinal()
    table = EBVDailyTable(
        day=np.array([d1, d2], dtype=np.int64),
        player_id=np.array([101, 101], dtype=np.int64),
        o_poss=np.array([50.0, 50.0], dtype=np.float64),
        d_poss=np.array([50.0, 50.0], dtype=np.float64),
        leaves=np.array(
            [
                [1.0, 2.0, 0.5, -0.5, 0.2, 0.3, 0.4, 0.1],
                [10.0, 20.0, 5.0, -5.0, 2.0, 3.0, 4.0, 1.0],
            ],
            dtype=np.float64,
        ),
    )
    pids = np.array([101, 102], dtype=np.int64)
    # Cutoff on d2 must exclude d2 strictly
    leaves, o_w, d_w = compute_decayed_ebv_leaves(table, pids, d2, h_box_seasons=6.0, k_ebv=50.0)
    assert o_w[0] < 50.0  # decayed slightly over 5 days, only day 1 included
    assert o_w[1] == 0.0
    # Day 2's 10x values must not leak into day 2 pregame snapshot
    # With 1 active player, leaf centering sets single player to 0.0; add a 2nd player to test!
    assert o_w[0] < 50.0
    assert o_w[1] == 0.0
    assert np.all(leaves[1] == 0.0)

    # Perturbing day 2 (same-day) and day 3 (future) must leave day 2 snapshot bit-for-bit identical
    d3 = date(2022, 10, 26).toordinal()
    table_a = EBVDailyTable(
        day=np.array([d1, d1, d2, d3], dtype=np.int64),
        player_id=np.array([101, 102, 101, 102], dtype=np.int64),
        o_poss=np.array([50.0, 50.0, 50.0, 50.0], dtype=np.float64),
        d_poss=np.array([50.0, 50.0, 50.0, 50.0], dtype=np.float64),
        leaves=np.array(
            [
                [1.0, 2.0, 0.5, -0.5, 0.2, 0.3, 0.4, 0.1],
                [-1.0, -2.0, -0.5, 0.5, -0.2, -0.3, -0.4, -0.1],
                [10.0, 20.0, 5.0, -5.0, 2.0, 3.0, 4.0, 1.0],
                [-10.0, -20.0, -5.0, 5.0, -2.0, -3.0, -4.0, -1.0],
            ],
            dtype=np.float64,
        ),
    )
    table_b = EBVDailyTable(
        day=table_a.day.copy(),
        player_id=table_a.player_id.copy(),
        o_poss=table_a.o_poss.copy(),
        d_poss=table_a.d_poss.copy(),
        leaves=np.where((table_a.day >= d2)[:, None], table_a.leaves * 999.0, table_a.leaves),
    )
    la, oa, da = compute_decayed_ebv_leaves(table_a, pids, d2, h_box_seasons=6.0, k_ebv=50.0)
    lb, ob, db = compute_decayed_ebv_leaves(table_b, pids, d2, h_box_seasons=6.0, k_ebv=50.0)
    np.testing.assert_array_equal(la, lb)
    np.testing.assert_array_equal(oa, ob)
    np.testing.assert_array_equal(da, db)
