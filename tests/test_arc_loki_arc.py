"""Unit tests for M11c.3 ARC (EBV-RAPM) solver and tree decomposition (#365)."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import numpy as np
import pytest
from scipy.sparse import diags  # type: ignore[import-untyped]

import bil.models.arc_loki.arc as arc_mod
from bil.models.arc_loki.arc import (
    ACTIVITY_WINDOW_DAYS,
    BOX_FEATURES,
    BoxDailyTable,
    EBVDailyTable,
    active_player_mask,
    build_design_matrix,
    compute_decayed_ebv_leaves,
    fit_box_regression_prior,
    solve_ebv_rapm_from_gram,
)
from bil.models.rapm.multiseason import Rows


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


def test_activity_pruning_drops_inactive_players() -> None:
    day_int = date(2024, 11, 1).toordinal()
    last_played = np.array(
        [
            day_int - 10,  # active 10 days ago -> KEEP
            day_int - ACTIVITY_WINDOW_DAYS,  # active exactly at boundary -> KEEP
            day_int - ACTIVITY_WINDOW_DAYS - 1,  # inactive 366 days ago -> DROP
            day_int,  # played today (not strictly < day_int) -> DROP
            -(10**9),  # never played -> DROP
        ],
        dtype=np.int64,
    )
    has_hist = np.array([True, True, True, True, True], dtype=np.bool_)
    mask = active_player_mask(last_played, day_int, has_hist)
    np.testing.assert_array_equal(mask, np.array([True, True, False, False, False]))


def test_fit_box_regression_prior_strictly_pre_cutoff() -> None:
    rng = np.random.default_rng(99)
    n_players = 16
    pids = np.arange(1, n_players + 1, dtype=np.int64)
    cutoff_ord = date(2023, 7, 1).toordinal()

    # 120 possessions before cutoff, 40 possessions on/after cutoff
    n_pre, n_post = 120, 40
    n_tot = n_pre + n_post
    days = np.concatenate(
        [
            np.full(n_pre, cutoff_ord - 60, dtype=np.int64),
            np.full(n_post, cutoff_ord, dtype=np.int64),
        ]
    )
    off = np.empty((n_tot, 5), dtype=np.int64)
    dfn = np.empty((n_tot, 5), dtype=np.int64)
    for r in range(n_tot):
        perm = rng.choice(pids, size=10, replace=False)
        off[r] = perm[:5]
        dfn[r] = perm[5:]
    ctx = np.zeros((n_tot, 1), dtype=np.float64)
    y_base = rng.normal(110.0, 15.0, size=n_tot)
    seasons = np.where(days < cutoff_ord, 2022, 2023).astype(np.int64)
    playoff = np.zeros(n_tot, dtype=np.bool_)
    game_idx = np.arange(n_tot, dtype=np.int64)
    game_ids = tuple(f"G{i}" for i in range(n_tot))
    ones_i = np.ones(n_tot, dtype=np.int64)
    no_live = np.zeros(n_tot, dtype=np.bool_)

    rows_a = Rows(
        season=seasons,
        playoff=playoff,
        day=days,
        game=game_idx,
        game_ids=game_ids,
        team_game=game_idx,
        possession_seq=ones_i,
        period=ones_i,
        y=y_base.copy(),
        offense=off,
        defense=dfn,
        context=ctx,
        no_livedata=no_live,
    )
    y_perturbed = y_base.copy()
    y_perturbed[n_pre:] += 5000.0
    rows_b = Rows(
        season=seasons,
        playoff=playoff,
        day=days,
        game=game_idx,
        game_ids=game_ids,
        team_game=game_idx,
        possession_seq=ones_i,
        period=ones_i,
        y=y_perturbed,
        offense=off,
        defense=dfn,
        context=ctx,
        no_livedata=no_live,
    )

    n_feat = len(BOX_FEATURES)
    box_days = np.concatenate(
        [
            np.full(n_players, cutoff_ord - 30, dtype=np.int64),
            np.full(n_players, cutoff_ord, dtype=np.int64),
        ]
    )
    box_pids = np.concatenate([pids, pids])
    box_poss = np.full(2 * n_players, 50.0, dtype=np.float64)
    box_stats_a = rng.uniform(1.0, 10.0, size=(2 * n_players, n_feat))
    box_stats_b = box_stats_a.copy()
    box_stats_b[n_players:] *= 999.0

    bt_a = BoxDailyTable(day=box_days, player_id=box_pids, poss=box_poss, stats=box_stats_a)
    bt_b = BoxDailyTable(day=box_days, player_id=box_pids, poss=box_poss, stats=box_stats_b)

    m_a = fit_box_regression_prior(
        rows_a,
        bt_a,
        pids,
        h_lineup_seasons=2.0,
        h_box_seasons=3.0,
        k_box=500.0,
        cutoff_ord=cutoff_ord,
        lambda_o=2000.0,
        lambda_d=8000.0,
    )
    m_b = fit_box_regression_prior(
        rows_b,
        bt_b,
        pids,
        h_lineup_seasons=2.0,
        h_box_seasons=3.0,
        k_box=500.0,
        cutoff_ord=cutoff_ord,
        lambda_o=2000.0,
        lambda_d=8000.0,
    )
    assert m_a["lambda_o"] == 2000.0
    assert m_a["lambda_d"] == 8000.0
    np.testing.assert_array_equal(m_a["w_o"], m_b["w_o"])
    np.testing.assert_array_equal(m_a["w_d"], m_b["w_d"])
    np.testing.assert_array_equal(m_a["x_mean"], m_b["x_mean"])
    np.testing.assert_array_equal(m_a["x_std"], m_b["x_std"])


def test_materialize_arc_rejects_mid_build_code_or_head_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pids = np.arange(1, 11, dtype=np.int64)
    d_pre = date(2020, 11, 10).toordinal()
    off = np.array([[1, 2, 3, 4, 5], [6, 7, 8, 9, 10]], dtype=np.int64)
    dfn = np.array([[6, 7, 8, 9, 10], [1, 2, 3, 4, 5]], dtype=np.int64)
    rows = Rows(
        season=np.array([2020, 2020], dtype=np.int64),
        playoff=np.array([False, False], dtype=np.bool_),
        day=np.array([d_pre, d_pre], dtype=np.int64),
        game=np.array([0, 1], dtype=np.int64),
        game_ids=("G0", "G1"),
        team_game=np.array([0, 1], dtype=np.int64),
        possession_seq=np.array([1, 1], dtype=np.int64),
        period=np.array([1, 1], dtype=np.int64),
        y=np.array([100.0, 120.0], dtype=np.float64),
        offense=off,
        defense=dfn,
        context=np.zeros((2, 1), dtype=np.float64),
        no_livedata=np.array([False, False], dtype=np.bool_),
    )
    empty_ebv = EBVDailyTable(
        day=np.array([d_pre], dtype=np.int64),
        player_id=np.array([1], dtype=np.int64),
        o_poss=np.array([50.0], dtype=np.float64),
        d_poss=np.array([50.0], dtype=np.float64),
        leaves=np.zeros((1, 8), dtype=np.float64),
    )
    empty_box = BoxDailyTable(
        day=np.full(10, d_pre, dtype=np.int64),
        player_id=pids,
        poss=np.full(10, 50.0, dtype=np.float64),
        stats=np.ones((10, len(BOX_FEATURES)), dtype=np.float64),
    )

    monkeypatch.setattr(arc_mod, "ALL_RAPM_SEASONS", (2020,))
    monkeypatch.setattr(arc_mod, "ASOF_OUTPUT_SEASONS", ())
    monkeypatch.setattr(arc_mod, "load_ebv_daily_table", lambda *_a, **_k: empty_ebv)
    monkeypatch.setattr(arc_mod, "load_box_daily_table", lambda *_a, **_k: empty_box)
    monkeypatch.setattr(arc_mod, "_write_descriptive_season", lambda *_a, **_k: "0" * 64)
    monkeypatch.setattr(arc_mod, "_write_asof_partition", lambda *_a, **_k: ("0" * 64, "0" * 64))

    dummy_box_model = {
        "x_mean": [0.0] * len(BOX_FEATURES),
        "x_std": [1.0] * len(BOX_FEATURES),
        "w_o": [0.0] * (len(BOX_FEATURES) + 1),
        "w_d": [0.0] * (len(BOX_FEATURES) + 1),
    }
    dev_cfg = {
        "pre_centering_net_bias_100": 0.0,
        "pre_centering_bias_gate_passed": True,
        "best_dev_mse": 1.0,
        "box_reg_best_dev_mse": 1.0,
    }

    def _run(
        end_hashes: dict[str, str],
        end_head: str,
    ) -> None:
        monkeypatch.setattr(arc_mod, "arc_loki_code_hashes", lambda: end_hashes)
        monkeypatch.setattr(arc_mod, "git_head_sha", lambda: end_head)
        arc_mod._materialize_arc(
            all_rows=rows,
            data_root=tmp_path,
            action_ev_dir=tmp_path,
            out_dir=tmp_path / "out",
            dev_cfg=dev_cfg,
            h_lineup=1.5,
            h_box=1.5,
            k_ebv=1000.0,
            lam_o=2000.0,
            lam_d=8000.0,
            s_o_star=1.0,
            s_d_star=1.0,
            box_h_box=6.0,
            box_k_box=500.0,
            box_s_o_star=1.0,
            box_s_d_star=1.0,
            cold_o=-1.0,
            cold_d=-0.5,
            box_model=dummy_box_model,
            artifacts={"dev_selection.json": "0" * 64},
            t0=0.0,
            start_code_hashes={"src/bil/models/arc_loki/arc.py": "a" * 64},
            start_git_head="1" * 40,
        )

    # 1. Code hash changes mid-build -> RuntimeError
    with pytest.raises(RuntimeError, match="changed during build"):
        _run({"src/bil/models/arc_loki/arc.py": "b" * 64}, "1" * 40)

    # 2. Git HEAD changes mid-build -> RuntimeError
    with pytest.raises(RuntimeError, match="changed during build"):
        _run({"src/bil/models/arc_loki/arc.py": "a" * 64}, "2" * 40)
