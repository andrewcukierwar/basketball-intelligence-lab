"""Unit, governance, anti-leakage, and exact-closure tests for APEX (src/bil/models/apex)."""

from __future__ import annotations

import datetime as dt
import json
import shutil
from functools import partial
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from bil.live import tipoff as live_tipoff
from bil.models import bil_joint as bj
from bil.models.apex import (
    AUTHORIZED_LIVE_SEASON_END,
    ENSEMBLE_PO_WEIGHTS,
    FOUR_FACTOR_RULES,
    H4_PENALTIES,
    H4_PLAYER_RATE_NAMES,
    MAX_SEASON_END,
    PLAYOFF_RAPM_CONFIG,
    BoxSummary,
    GameFeatureFrame,
    PriorStage,
    ScalarKalman,
    build_h4_totals_features,
    combine_playoff_arms,
    combine_totals,
    combine_two_arm_rs,
    extract_snapshot,
    fast_block,
    fit_fives_prior_from_panels,
    fit_h2_head,
    fit_h2_head_with_states,
    fit_h4_totals,
    fit_playoff_rapm_head,
    fit_pre_playoff_rapm,
    fit_pre_playoff_rapm_from_arrays,
    reconcile_four_factors,
    require_admissible_game_id,
    require_admissible_season,
    rescore_game_tipoff,
    score_h2_game_from_state,
    step_state_clock,
    verify_ledger_closure,
    write_tipoff_receipt,
)
from bil.models.apex import preregistration as prereg
from bil.models.apex.history import format_historical_top15_markdown, validate_historical_table
from bil.models.apex.ratings import FIXED, TEAMS, C
from bil.models.apex.runner import read_live_slate, rescore_live_lineups_file, seal_daily_slate
from bil.models.apex.tipoff import DEF_SK, FACTORS, OFF_SK, PRESS_SK
from bil.models.starting_fives import Fives


def test_rejects_2026_27_by_default_and_allows_only_explicit_authorization() -> None:
    require_admissible_season(2024)
    require_admissible_season(2026)
    with pytest.raises(ValueError, match="Inadmissible season_end=2027"):
        require_admissible_season(2027)
    with pytest.raises(ValueError, match="exceeds hard ceiling"):
        require_admissible_season(2025, max_season_end=2027)

    # Authorized 2026-27 opt-in succeeds for 2027, still hard-rejects 2028
    require_admissible_season(
        2027, max_season_end=AUTHORIZED_LIVE_SEASON_END, allow_authorized_2027=True
    )
    with pytest.raises(ValueError, match="Inadmissible season_end=2028"):
        require_admissible_season(
            2028, max_season_end=AUTHORIZED_LIVE_SEASON_END, allow_authorized_2027=True
        )
    with pytest.raises(ValueError, match="exceeds hard ceiling"):
        require_admissible_season(2027, max_season_end=2028, allow_authorized_2027=True)

    require_admissible_game_id("0022501230")
    require_admissible_game_id("0042500407")
    require_admissible_game_id("0062500001")
    with pytest.raises(ValueError, match="Inadmissible game_id=0022600001"):
        require_admissible_game_id("0022600001")
    with pytest.raises(ValueError, match="Inadmissible game_id=0042600101"):
        require_admissible_game_id("0042600101")
    with pytest.raises(ValueError, match="Inadmissible game_id=0062600001"):
        require_admissible_game_id("0062600001")
    with pytest.raises(ValueError, match="Inadmissible game_id=0032600001"):
        require_admissible_game_id("0032600001")
    require_admissible_game_id(
        "0022600001", max_season_end=AUTHORIZED_LIVE_SEASON_END, allow_authorized_2027=True
    )
    require_admissible_game_id(
        "0062600001", max_season_end=AUTHORIZED_LIVE_SEASON_END, allow_authorized_2027=True
    )
    with pytest.raises(ValueError, match="Inadmissible game_id=0022700001"):
        require_admissible_game_id(
            "0022700001", max_season_end=AUTHORIZED_LIVE_SEASON_END, allow_authorized_2027=True
        )
    with pytest.raises(ValueError, match="Inadmissible game_id=0062700001"):
        require_admissible_game_id(
            "0062700001", max_season_end=AUTHORIZED_LIVE_SEASON_END, allow_authorized_2027=True
        )


def test_predetermined_four_factor_reconciliation_closes_exactly() -> None:
    rng = np.random.default_rng(535)
    assert FOUR_FACTOR_RULES.size == ((1.0, 1.0, 1.0, 1.0), (1.0, 1.0, 1.0, 1.0))
    totals = rng.normal(0.0, 2.5, size=200)
    raw = rng.normal(0.0, 1.0, size=(200, 4))
    for side in (0, 1):
        rec = reconcile_four_factors(totals, raw, side)
        assert rec.shape == (200, 4)
        assert np.max(np.abs(rec.sum(axis=1) - totals)) < 1e-12


def test_step_state_clock_prevents_offseason_double_drift_and_enforces_season_guard() -> None:
    s_filt = bj.SETTINGS.filter
    shape = bj.skill_shape()
    st1 = bj._start(s_filt, shape)
    ff1 = [ScalarKalman(i) for i in range(4)]
    last_seen = np.zeros(10, dtype=np.int64)

    # Default guard blocks 2026-27 (season_year=2026 -> season_end=2027)
    with pytest.raises(ValueError, match="Inadmissible season_end=2027"):
        step_state_clock(st1, ff1, 2026, 2000, None, None, last_seen, s_filt, shape)
    # Explicit authorization permits season_year=2026
    st_auth, _, _, kind_auth = step_state_clock(
        st1,
        ff1,
        2026,
        2000,
        None,
        None,
        last_seen,
        s_filt,
        shape,
        max_season_end=2027,
        allow_authorized_2027=True,
    )
    assert kind_auth == "init" and st_auth.players.size == 0

    st1 = bj._start(s_filt, shape)
    ff1 = [ScalarKalman(i) for i in range(4)]
    st1, cur_s, prev_d, kind = step_state_clock(
        st1, ff1, 2022, 1000, None, None, last_seen, s_filt, shape
    )
    assert kind == "init"
    st1, cur_s, prev_d, kind = step_state_clock(
        st1, ff1, 2022, 1005, cur_s, prev_d, last_seen, s_filt, shape
    )
    assert kind == "drift"
    cov_before = st1.cov.copy()
    st_ref = bj._new_season(
        bj._State(st1.players.copy(), st1.mean.copy(), cov_before), 1135, last_seen, s_filt, shape
    )
    st1, cur_s, prev_d, kind = step_state_clock(
        st1, ff1, 2023, 1135, cur_s, prev_d, last_seen, s_filt, shape
    )
    assert kind == "new_season"
    assert np.allclose(st1.cov, st_ref.cov, atol=1e-12)
    st2 = bj._new_season(
        bj._State(st1.players.copy(), st1.mean.copy(), cov_before), 1135, last_seen, s_filt, shape
    )
    bj._drift(st2, 130, s_filt, shape)
    assert np.max(np.diag(st2.cov) - np.diag(st1.cov)) > 0.05


def test_prior_stage_ridge_residual_chaining_and_end_season() -> None:
    rng = np.random.default_rng(99)
    n_poss = 120
    m = 10
    k = 3
    x_feat = rng.normal(size=(m, k))
    ctx = np.column_stack([np.ones(n_poss), rng.normal(size=(n_poss, C - 1))])
    a_off = np.zeros((n_poss, m))
    a_def = np.zeros((n_poss, m))
    for i in range(n_poss):
        a_off[i, rng.choice(m, 5, replace=False)] = 1.0
        a_def[i, rng.choice(m, 5, replace=False)] = -1.0
    design_p = np.hstack([ctx, a_off, a_def])
    w_o_true = np.array([[1.2, 0.8, 1.0], [-0.5, -0.4, -0.6], [0.7, 0.9, 0.6]])
    w_d_true = np.array([[-0.6, -0.5, -0.4], [0.9, 1.1, 0.8], [0.3, 0.2, 0.4]])
    y = (
        105.0
        + a_off @ (x_feat @ w_o_true)
        + a_def @ (x_feat @ w_d_true)
        + rng.normal(0.0, 0.05, size=(n_poss, 3))
    )
    gram_sub = design_p.T @ design_p
    mom_sub = design_p.T @ y

    stage = PriorStage(k=k, pen_o=1e-2, pen_d=1e-2, n_tgt=3)
    # Before learning, predictions are identically zero
    p0_o, p0_d = stage.predict(x_feat)
    assert np.allclose(p0_o, 0.0) and np.allclose(p0_d, 0.0)

    stage.learn(gram_sub, mom_sub, x_feat)
    pred_o, pred_d = stage.predict(x_feat)
    assert np.allclose(pred_o, x_feat @ w_o_true, atol=0.15)
    assert np.allclose(pred_d, x_feat @ w_d_true, atol=0.15)

    # Residual-chaining stage against known_o / known_d must learn near-zero delta
    stage_res = PriorStage(k=k, pen_o=10.0, pen_d=10.0, n_tgt=3)
    stage_res.learn(gram_sub, mom_sub, x_feat, known_o=pred_o, known_d=pred_d)
    res_o, res_d = stage_res.predict(x_feat)
    assert float(np.max(np.abs(res_o))) < 0.05 and float(np.max(np.abs(res_d))) < 0.05

    # end_season preserves accumulated weights identically before new season starts
    stage.end_season()
    pred_o_after, pred_d_after = stage.predict(x_feat)
    assert np.allclose(pred_o_after, pred_o, atol=1e-12)
    assert np.allclose(pred_d_after, pred_d, atol=1e-12)


def test_fast_block_exact_gram_and_ftaware_moment() -> None:
    # 2 possessions: possession 0 split across 2 FT-aware segments (0.6 / 0.4), possession 1 unsplit (1.0)
    seg_p = np.array([0, 0, 1], dtype=np.int32)
    s_w = np.array([0.6, 0.4, 1.0], dtype=np.float64)
    s_off = np.array([[0, 1, 2, 3, 4], [0, 1, 2, 3, 5], [6, 7, 8, 9, 10]], dtype=np.int64)
    s_def = np.array([[6, 7, 8, 9, 10], [6, 7, 8, 9, 11], [0, 1, 2, 3, 4]], dtype=np.int64)
    ctx = np.array(
        [[1.0, 2.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0], [-1.0, -3.0, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0]],
        dtype=np.float64,
    )
    ot = np.array([0, 1], dtype=np.int64)
    dt_ = np.array([1, 0], dtype=np.int64)
    w_lev = np.array([1.25, 0.80], dtype=np.float64)
    sqrt_w = np.sqrt(w_lev)
    y_all = np.arange(14, dtype=np.float64).reshape(2, 7)

    active, gram, mom, team_of = fast_block(
        0, 2, 0, 3, seg_p, s_w, s_off, s_def, ctx, ot, dt_, w_lev, sqrt_w, y_all
    )
    assert np.array_equal(active, np.arange(12, dtype=np.int64))
    assert team_of[5] == 0 and team_of[11] == 1 and team_of[6] == 1

    # Independent dense reference check
    m = active.size
    x_dense = np.zeros((2, FIXED + 2 * m), dtype=np.float64)
    for i in range(2):
        x_dense[i, 0] = 1.0
        x_dense[i, 1:C] = ctx[i]
        x_dense[i, C + ot[i]] = 1.0
        x_dense[i, C + TEAMS + dt_[i]] = -1.0
    for s_idx in range(3):
        p_i = int(seg_p[s_idx])
        for pid in s_off[s_idx]:
            x_dense[p_i, FIXED + int(pid)] += s_w[s_idx]
        for pid in s_def[s_idx]:
            x_dense[p_i, FIXED + m + int(pid)] -= s_w[s_idx]
    gram_ref = (x_dense * w_lev[:, None]).T @ x_dense
    mom_ref = x_dense.T @ (y_all * w_lev[:, None])
    assert np.allclose(gram, gram_ref, atol=1e-12)
    assert np.allclose(mom, mom_ref, atol=1e-12)


def test_extract_snapshot_exact_reconciliation_and_centering() -> None:
    s_filt = bj.SETTINGS.filter
    shape = bj.skill_shape()
    players = np.arange(20, dtype=np.int64)
    active = np.arange(10, dtype=np.int64)
    state = bj._enter(bj._start(s_filt, shape), active, s_filt, shape)
    rng = np.random.default_rng(17)
    state.mean[0, C:FIXED] = rng.normal(0.0, 0.5, size=2 * TEAMS)
    state.mean[0, FIXED : FIXED + 10] = rng.normal(0.0, 1.5, size=10)
    state.mean[0, FIXED + 10 : FIXED + 20] = rng.normal(0.0, 1.2, size=10)
    ff_filters = [ScalarKalman(i) for i in range(4)]
    for flt in ff_filters:
        flt.enter_and_trade(active, set())
        flt.mean[FIXED:] = rng.normal(0.0, 0.4, size=20)

    prior_o = rng.normal(0.0, 0.8, size=(20, 3))
    prior_d = rng.normal(0.0, 0.8, size=(20, 3))
    ff_po = rng.normal(0.0, 0.3, size=(20, 4))
    ff_pd = rng.normal(0.0, 0.3, size=(20, 4))

    o_f, d_f, o_sd, d_sd, n_sd, o_ff, d_ff, t_o, t_d = extract_snapshot(
        state, ff_filters, players, prior_o, prior_d, ff_po, ff_pd
    )
    # Active players must be centered at zero on both O and D
    assert abs(float(o_f[active].mean())) < 1e-12
    assert abs(float(d_f[active].mean())) < 1e-12
    # Positive posterior SDs
    assert (o_sd > 0).all() and (d_sd > 0).all() and (n_sd > 0).all()
    # Exact Four-Factor closure for every player
    assert np.max(np.abs(o_ff.sum(axis=1) - o_f)) < 1e-12
    assert np.max(np.abs(d_ff.sum(axis=1) - d_f)) < 1e-12
    # Team residuals match state mean slice
    assert np.allclose(t_o, state.mean[0, C : C + TEAMS])
    assert np.allclose(t_d, state.mean[0, C + TEAMS : FIXED])


def test_diagonal_matchup_h2_closure_truncation_and_internal_season_guard() -> None:
    n_per = 60
    n_s = 4
    n_g_full = n_s * n_per
    p_rng = np.random.default_rng(1234)
    seasons_all = np.repeat(np.arange(2018, 2018 + n_s), n_per).astype(np.int64)
    is_po_all = np.zeros(n_g_full, dtype=bool)
    game_ids_all = np.arange(1, n_g_full + 1, dtype=np.int64)
    p_side_all = np.repeat(np.arange(2 * n_g_full), 2).astype(np.int64)
    p_share_all = np.full(4 * n_g_full, 0.5, dtype=np.float64)
    p_df_all = pd.DataFrame(
        {
            "game_id": np.repeat(game_ids_all, 4),
            "player_id": np.tile([101, 102, 201, 202], n_g_full).astype(np.int64),
            "team_id": np.repeat(np.tile([1, 2], n_g_full), 2).astype(np.int64),
            "minutes": np.full(4 * n_g_full, 120.0),
        }
    )
    off_p_all = p_rng.normal(size=(4 * n_g_full, 5))
    def_p_all = p_rng.normal(size=(4 * n_g_full, 5))
    off_t_all = (off_p_all * p_share_all[:, None]).reshape(2 * n_g_full, 2, 5).sum(axis=1)
    def_t_all = (def_p_all * p_share_all[:, None]).reshape(2 * n_g_full, 2, 5).sum(axis=1)
    x_ctx_all = p_rng.normal(size=(n_g_full, 2, 2))
    p_o_all = p_rng.normal(size=4 * n_g_full) * p_share_all
    sign_all = np.where(p_side_all % 2 == 0, 1.0, -1.0)
    p_m_all = p_o_all * sign_all
    p_t_all = p_o_all
    g_m_all = p_m_all.reshape(n_g_full, 4).sum(axis=1)
    g_t_all = p_t_all.reshape(n_g_full, 4).sum(axis=1)
    x_design_all = np.concatenate(
        [x_ctx_all, np.stack([g_m_all, g_t_all], axis=1)[:, :, None]], axis=2
    )
    y_all = p_rng.normal(size=(n_g_full, 2)) * np.array([13.0, 18.0])
    b0 = np.array([[1.0, 0.0, 1.0], [1.0, 0.0, 1.0]])
    prior_sd = np.array([0.5, 0.5, 0.2])

    def _run_prefix(
        n_seasons: int,
        seasons_override: np.ndarray | None = None,
        eval_override: list[int] | None = None,
        allow_2027: bool = False,
    ) -> tuple[pd.DataFrame, pd.DataFrame]:
        ng = n_seasons * n_per
        s_use = seasons_override if seasons_override is not None else seasons_all[:ng]
        e_use = eval_override if eval_override is not None else list(range(2019, 2018 + n_seasons))
        return fit_h2_head(
            seasons=s_use,
            is_playoffs=is_po_all[:ng],
            y=y_all[:ng],
            x_design=x_design_all[:ng],
            b0=b0,
            prior_sd=prior_sd,
            names=["home", "pace", "o_shooting"],
            scale_by_sd_names={"pace"},
            off_team=off_t_all[: 2 * ng],
            def_team=def_t_all[: 2 * ng],
            off_player=off_p_all[: 4 * ng],
            def_player=def_p_all[: 4 * ng],
            player_side_idx=p_side_all[: 4 * ng],
            player_share=p_share_all[: 4 * ng],
            player_raw={"o_shooting": (p_m_all[: 4 * ng], p_t_all[: 4 * ng])},
            player_ids_df=p_df_all.iloc[: 4 * ng].reset_index(drop=True),
            game_ids=game_ids_all[:ng],
            warm_var=170.0,
            eval_seasons=e_use,
            max_season_end=2027 if allow_2027 else MAX_SEASON_END,
            allow_authorized_2027=allow_2027,
        )

    p3, _l3 = _run_prefix(3)
    p4, l4 = _run_prefix(4)
    err_m, err_t = verify_ledger_closure(p4[p4["season_end"] >= 2019], l4)
    assert err_m < 1e-10 and err_t < 1e-10
    sub3 = p3[p3["season_end"].isin([2019, 2020])].reset_index(drop=True)
    sub4 = p4[p4["season_end"].isin([2019, 2020])].reset_index(drop=True)
    assert np.allclose(sub3["h2_margin"].to_numpy(), sub4["h2_margin"].to_numpy(), atol=0.0)
    assert np.allclose(sub3["h2_total"].to_numpy(), sub4["h2_total"].to_numpy(), atol=0.0)

    # Internal season guard inside fit_h2_head rejects 2027 by default
    s_2027 = np.where(seasons_all == 2021, 2027, seasons_all)
    with pytest.raises(ValueError, match="Inadmissible season_end=2027"):
        _run_prefix(4, seasons_override=s_2027, eval_override=[2019, 2020, 2027], allow_2027=False)
    # Succeeds ONLY with explicit allow_authorized_2027=True
    p_auth, _ = _run_prefix(
        4, seasons_override=s_2027, eval_override=[2019, 2020, 2027], allow_2027=True
    )
    assert int(p_auth["season_end"].max()) == 2027


def test_h4_totals_online_recursion_and_head_strict_causality_and_guards() -> None:
    rng = np.random.default_rng(77)
    n_days = 160
    start_d = dt.date(2017, 10, 20)
    rows = []
    box_map: dict[tuple[str, int], BoxSummary] = {}
    for i in range(n_days * 2):
        day = start_d + dt.timedelta(days=i // 2)
        s_end = 2018 if i < 180 else 2019
        gid = f"002{s_end - 2001:02d}{i + 1:05d}"
        ht = 1610612737 + (i % 6)
        at = 1610612737 + ((i + 3) % 6)
        hp = float(rng.normal(112.0, 9.0))
        ap = float(rng.normal(110.0, 9.0))
        row = {
            "game_id_str": gid,
            "season_end": s_end,
            "game_date": pd.Timestamp(day),
            "is_playoffs": False,
            "home_team_id": ht,
            "away_team_id": at,
            "actual_total": hp + ap,
            "altitude": float(i % 10 == 0),
            "neutral": 0.0,
            "b2b_sum": float(i % 5 == 0),
            "lg_pace_cal": 99.0,
            "h_coach": 100 + (ht % 6),
            "a_coach": 100 + (at % 6),
            "pl_od_sum": float(rng.normal(0.0, 1.5)),
            "tm_od_sum": float(rng.normal(0.0, 1.0)),
            "pl_poss36_sum": float(rng.normal(150.0, 3.0)),
            "pl_pts36_sum": float(rng.normal(31.0, 2.0)),
            "pl_fta36_sum": float(rng.normal(6.5, 0.8)),
            "pl_3pa36_sum": float(rng.normal(9.5, 1.2)),
            "pl_tov36_sum": float(rng.normal(4.0, 0.5)),
            "pl_orb36_sum": float(rng.normal(3.0, 0.5)),
            "pl_pf36_sum": float(rng.normal(6.0, 0.6)),
        }
        rows.append(row)
        box_map[(gid, ht)] = BoxSummary(hp, 88.0, 34.0, 22.0, 10.0, 13.0, 240.0)
        box_map[(gid, at)] = BoxSummary(ap, 87.0, 33.0, 21.0, 9.0, 14.0, 240.0)

    df_full = pd.DataFrame(rows)
    cut = 240  # strictly inside 2019 season
    df_trunc = df_full.iloc[:cut].copy()

    # Exact future-truncation invariance for BOTH build_h4_totals_features AND fit_h4_totals (atol=0.0!)
    pb_full, xf_full = build_h4_totals_features(df_full, box_map)
    pb_trunc, xf_trunc = build_h4_totals_features(df_trunc, box_map)
    assert np.allclose(pb_full[:cut], pb_trunc, atol=0.0)
    assert np.allclose(xf_full[:cut], xf_trunc, atol=0.0)

    days_full = df_full["game_date"].map(lambda d: d.toordinal()).to_numpy(dtype=np.int64)
    s_full = df_full["season_end"].to_numpy(dtype=np.int64)
    po_full = df_full["is_playoffs"].to_numpy(dtype=bool)
    yt_full = df_full["actual_total"].to_numpy(dtype=np.float64)

    pred_full = fit_h4_totals(
        days_full, s_full, po_full, yt_full, pb_full, xf_full, H4_PENALTIES, first_eval_season=2019
    )
    pred_trunc = fit_h4_totals(
        days_full[:cut],
        s_full[:cut],
        po_full[:cut],
        yt_full[:cut],
        pb_trunc,
        xf_trunc,
        H4_PENALTIES,
        first_eval_season=2019,
    )
    mask_19 = s_full[:cut] == 2019
    assert np.isfinite(pred_trunc[mask_19]).all()
    assert np.allclose(pred_full[:cut][mask_19], pred_trunc[mask_19], atol=0.0)

    # Zero-filled (two-team or single-team) missing player minutes & rates must be rejected loudly!
    bad_zero = df_trunc.copy()
    bad_zero.loc[10, "pl_poss36_sum"] = 0.0
    with pytest.raises(ValueError, match="missing minutes detected"):
        build_h4_totals_features(bad_zero, box_map)

    bad_one_side = df_trunc.copy()
    bad_one_side.loc[10, "pl_poss36_sum"] = 75.0
    with pytest.raises(ValueError, match="one- or two-team missing rows"):
        build_h4_totals_features(bad_one_side, box_map)

    bad_rate_zero = df_trunc.copy()
    bad_rate_zero.loc[10, "pl_pts36_sum"] = 0.0
    with pytest.raises(ValueError, match="non-positive rows"):
        build_h4_totals_features(bad_rate_zero, box_map)

    # Non-finite input columns must raise rather than silently fill
    for col in ("pl_od_sum", "tm_od_sum", "lg_pace_cal"):
        bad_col = df_trunc.copy()
        bad_col.loc[5, col] = np.nan
        with pytest.raises(ValueError, match="non-finite"):
            build_h4_totals_features(bad_col, box_map)

    # All-missing or partially missing (>10%) coach IDs must fail loudly unless opted in
    bad_coach = df_trunc.copy()
    bad_coach["h_coach"] = -1
    bad_coach["a_coach"] = -1
    with pytest.raises(ValueError, match="Coach IDs are missing"):
        build_h4_totals_features(bad_coach, box_map)
    partial_coach = df_trunc.copy()
    partial_coach.loc[: int(0.3 * len(partial_coach)), "h_coach"] = -1
    with pytest.raises(ValueError, match="Coach IDs are missing"):
        build_h4_totals_features(partial_coach, box_map)
    pb_nc, xf_nc = build_h4_totals_features(bad_coach, box_map, allow_missing_coaches=True)
    assert np.allclose(xf_nc[:, 7], 0.0) and pb_nc.shape == pb_trunc.shape

    # Non-finite x_feats rejected inside fit_h4_totals
    bad_xf = xf_trunc.copy()
    bad_xf[0, 0] = np.nan
    with pytest.raises(ValueError, match="non-finite"):
        fit_h4_totals(
            days_full[:cut],
            s_full[:cut],
            po_full[:cut],
            yt_full[:cut],
            pb_trunc,
            bad_xf,
            H4_PENALTIES,
        )

    # Internal 2027 season guard inside build_h4_totals_features & fit_h4_totals
    df_2027 = df_trunc.copy()
    df_2027["season_end"] = 2027
    df_2027["game_id_str"] = [f"00226{i + 1:05d}" for i in range(len(df_2027))]
    with pytest.raises(ValueError, match="Inadmissible season_end=2027"):
        build_h4_totals_features(df_2027, box_map)
    with pytest.raises(ValueError, match="Inadmissible season_end=2027"):
        fit_h4_totals(
            days_full[:cut],
            np.full(cut, 2027, dtype=np.int64),
            po_full[:cut],
            yt_full[:cut],
            pb_trunc,
            xf_trunc,
            H4_PENALTIES,
        )
    assert len(H4_PLAYER_RATE_NAMES) == 7 and len(H4_PENALTIES) == 18


def test_ensemble_totals_and_historical_validation() -> None:
    h2_m = np.array([4.0, -2.0, 0.5])
    v2_m = np.array([3.0, -1.0, 0.0])
    v2_p = np.array([0.62, 0.45, 0.50])
    ens_m, ens_p = combine_two_arm_rs(h2_m, v2_m, v2_p)
    assert np.allclose(ens_m, np.array([3.5, -1.5, 0.25]))
    assert np.all((ens_p > 0.0) & (ens_p < 1.0))
    assert ens_p[0] > v2_p[0] and ens_p[1] < v2_p[1]

    t_ens = combine_totals(np.array([220.0, 210.0]), np.array([224.0, 206.0]))
    assert np.allclose(t_ens, np.array([221.0, 209.0]))

    hist = pd.DataFrame(
        [
            {
                "season_end": 1986,
                "is_playoffs": False,
                "player_id": 1449,
                "player_name": "Larry Bird",
                "minutes": 3110.0,
                "source": "1979_four",
                "o_rating": 3.82,
                "d_rating": 1.95,
                "net_rating": 5.77,
                "net_sd": 1.89,
                "o_shooting": 2.63,
                "o_turnovers": 0.65,
                "o_rebounding": 0.01,
                "o_free_throws": 0.53,
                "d_shooting": 1.06,
                "d_turnovers": -0.18,
                "d_rebounding": 0.68,
                "d_free_throws": 0.39,
            }
        ]
    )
    validate_historical_table(hist)
    md = format_historical_top15_markdown(hist, seasons=(1986,))
    assert "Larry Bird" in md and "1985–86" in md

    bad_hist = hist.copy()
    bad_hist["season_end"] = MAX_SEASON_END + 1
    with pytest.raises(ValueError, match="Inadmissible season_end=2027"):
        validate_historical_table(bad_hist)
    validate_historical_table(bad_hist, max_season_end=2027, allow_authorized_2027=True)


def test_playoff_rapm_arm_strict_causality_guards_and_blending(tmp_path: Path) -> None:
    rng = np.random.default_rng(42)
    players = np.arange(100, 120, dtype=np.int64)
    n_poss = 160
    days_early = np.arange(1000, 1000 + n_poss, dtype=np.int64)
    days_future = np.arange(1200, 1240, dtype=np.int64)

    def _make_panel(days_arr: np.ndarray) -> dict[str, np.ndarray]:
        m = days_arr.size
        off = np.array(
            [rng.choice(players[:10], 5, replace=False) for _ in range(m)], dtype=np.int64
        )
        defn = np.array(
            [rng.choice(players[10:], 5, replace=False) for _ in range(m)], dtype=np.int64
        )
        y = np.column_stack([rng.normal(110.0, 20.0, size=m), rng.normal(110.0, 15.0, size=m)])
        ctx = np.zeros((m, 6), dtype=np.float64)
        return {
            "day": days_arr,
            "Y": y,
            "ctx": ctx,
            "reg": np.ones(m, dtype=bool),
            "idx": np.arange(m, dtype=np.int64),
            "ft": np.ones(m, dtype=np.float64),
            "off": off,
            "defn": defn,
        }

    p_early = _make_panel(days_early)
    p_plus_future = _make_panel(np.concatenate([days_early, days_future]))
    for k in ("Y", "ctx", "reg", "off", "defn"):
        p_plus_future[k][:n_poss] = p_early[k]

    po_start = 1190
    o1, d1 = fit_pre_playoff_rapm_from_arrays([(2023, p_early)], players, 2023, po_start)
    o2, d2 = fit_pre_playoff_rapm_from_arrays([(2023, p_plus_future)], players, 2023, po_start)
    assert np.allclose(o1, o2, atol=0.0) and np.allclose(d1, d2, atol=0.0)
    assert PLAYOFF_RAPM_CONFIG.ridge_lambda == 3500.0 and ENSEMBLE_PO_WEIGHTS == (0.75, 0.25)

    with pytest.raises(ValueError, match="Inadmissible season_end=2027"):
        fit_pre_playoff_rapm_from_arrays([(2027, p_early)], players, 2027, po_start)

    # Missing panel files must fail loudly rather than skip silently
    with pytest.raises(FileNotFoundError, match="Required Playoff RAPM panel missing"):
        fit_pre_playoff_rapm(tmp_path, players, 2023, po_start)

    # Expanding-season Playoff RAPM head strict truncation invariance + guard
    s_arr = np.repeat([2019, 2020, 2021, 2022], 20).astype(np.int64)
    y_m = rng.normal(2.5, 12.0, size=80)
    hm = np.ones(80, dtype=np.float64)
    rd = rng.normal(0.0, 3.0, size=80)
    rest = rng.normal(0.0, 1.0, size=80)
    alt = np.zeros(80, dtype=np.float64)
    p3, _ = fit_playoff_rapm_head(
        s_arr[:60], y_m[:60], hm[:60], rd[:60], rest[:60], alt[:60], [2020, 2021]
    )
    p4, _ = fit_playoff_rapm_head(s_arr, y_m, hm, rd, rest, alt, [2020, 2021, 2022])
    assert np.allclose(p3[20:60], p4[20:60], atol=0.0)

    em, ep = combine_playoff_arms(
        np.array([4.0, -4.0]), np.array([2.0, -2.0]), np.array([14.0, 14.0])
    )
    assert np.allclose(em, np.array([3.5, -3.5]))
    assert ep[0] > 0.5 and ep[1] < 0.5 and abs(ep[0] + ep[1] - 1.0) < 1e-12


def test_tipoff_rescore_exact_closure_and_pretip_guards(tmp_path: Path) -> None:
    # Build a synthetic season state and confirm score_h2_game_from_state matches fit_h2_head_with_states
    rng = np.random.default_rng(314)
    all_sk = list(
        dict.fromkeys(
            list(FACTORS)
            + list(OFF_SK)
            + list(DEF_SK)
            + list(PRESS_SK)
            + ["o_rating", "d_rating", "net_sd", "pace_impact", "clutch_o", "clutch_d"]
        )
    )
    names = [
        "basketball_base",
        *FACTORS,
        "pace_impact",
        "uncertainty",
        "extra_load",
        *PRESS_SK,
        "star_max",
        "crowding",
        "o_clutch",
        "d_clutch",
    ]
    coeff = np.zeros((2, len(names)), dtype=np.float64)
    coeff[0, 0] = 1.0
    coeff[1, 0] = 1.0
    for i, nm in enumerate(names):
        if nm in FACTORS:
            coeff[0, i] = 1.0
            coeff[1, i] = 1.0
    off_pl = rng.normal(size=(8, len(OFF_SK)))
    def_pl = rng.normal(size=(8, len(DEF_SK)))
    off_tm = (off_pl * 0.5).reshape(4, 2, len(OFF_SK)).sum(axis=1)
    def_tm = (def_pl * 0.5).reshape(4, 2, len(DEF_SK)).sum(axis=1)
    state_obj = fit_h2_head_with_states(
        seasons=np.array([2024, 2025], dtype=np.int64),
        is_playoffs=np.array([False, False]),
        y=np.array([[3.0, 220.0], [-2.0, 215.0]]),
        x_design=np.ones((2, 2, len(names)), dtype=np.float64),
        b0=coeff,
        prior_sd=np.full(len(names), 1e-6),
        names=names,
        scale_by_sd_names=set(),
        off_team=off_tm,
        def_team=def_tm,
        off_player=off_pl,
        def_player=def_pl,
        player_side_idx=np.array([0, 0, 1, 1, 2, 2, 3, 3], dtype=np.int64),
        player_share=np.full(8, 0.5),
        player_raw={},
        player_ids_df=pd.DataFrame(
            {
                "game_id": [22300001] * 4 + [22400001] * 4,
                "player_id": [1, 2, 3, 4] * 2,
                "team_id": [10, 10, 20, 20] * 2,
                "minutes": [120.0] * 8,
            }
        ),
        game_ids=np.array([22300001, 22400001], dtype=np.int64),
        warm_var=170.0,
        eval_seasons=[2025],
    )[2][2025]

    rows = []
    # Home team 10: star player 101 (+6 O, +4 D), 4 solid starters, 3 bench
    for pid, mins, o_r, d_r in [
        (101, 36.0, 6.0, 4.0),
        (102, 34.0, 1.0, 1.0),
        (103, 32.0, 0.5, 0.5),
        (104, 30.0, 0.0, 0.0),
        (105, 28.0, 0.0, 0.0),
        (106, 28.0, -1.5, -1.0),
        (107, 26.0, -1.5, -1.0),
        (108, 26.0, -2.0, -1.5),
    ]:
        row = {c: 0.0 for c in all_sk}
        row.update(
            {
                "player_id": pid,
                "team_id": 10,
                "minutes": mins,
                "o_rating": o_r,
                "d_rating": d_r,
                "o_shooting": o_r,
                "d_shooting": d_r,
                "net_sd": 1.6,
            }
        )
        rows.append(row)
    for pid, mins in [
        (201, 36.0),
        (202, 34.0),
        (203, 32.0),
        (204, 30.0),
        (205, 28.0),
        (206, 28.0),
        (207, 26.0),
        (208, 26.0),
    ]:
        row = {c: 0.0 for c in all_sk}
        row.update(
            {
                "player_id": pid,
                "team_id": 20,
                "minutes": mins,
                "o_rating": 0.0,
                "d_rating": 0.0,
                "net_sd": 1.6,
            }
        )
        rows.append(row)

    tip = dt.datetime(2026, 12, 26, 23, 0, tzinfo=dt.UTC)
    frame = GameFeatureFrame(
        game_id="0022600438",
        season_end=2027,
        game_date="2026-12-26",
        tip_utc=tip,
        home_team_id=10,
        away_team_id=20,
        is_playoffs=False,
        q_tempo=1.0,
        ctx_margin_base=2.5,
        ctx_total_base=220.0,
        players_df=pd.DataFrame(rows),
    )

    t30 = score_h2_game_from_state(frame, state_obj)
    assert t30.closure_err_margin < 1e-12 and t30.closure_err_total < 1e-12

    # Star 101 ruled inactive and replaced by bench 106 in confirmed five
    fives_raw = {"10": [102, 103, 104, 105, 106], "20": [201, 202, 203, 204, 205]}
    inact_raw = {"10": [101], "20": []}
    obs_ok = tip - dt.timedelta(minutes=25)
    now_ok = tip - dt.timedelta(minutes=20)
    rec = rescore_game_tipoff(
        frame,
        state_obj,
        Fives(),
        fives_raw,
        inact_raw,
        obs_ok,
        "stats.nba.com daily lineups",
        "deadbeef",
        now_utc=now_ok,
        enforce_live_freshness=True,
        jalen_v1_t0_margin=1.5,
        jalen_v1_t0_prob=0.55,
    )
    assert rec.delta_h2_margin < -5.0  # losing +10 star drops home margin substantially
    assert rec.minutes_l1_shift > 20.0
    assert rec.t0_closure_err < 1e-12 and rec.t0_closure_err_total < 1e-12
    assert rec.t30_closure_err_total < 1e-12 and rec.t0_ens_v1_margin is not None

    out_p, meta = write_tipoff_receipt(rec, tmp_path / "tipoff")
    assert out_p.is_file() and len(meta["sha256"]) == 64
    written_j = json.loads(out_p.read_text(encoding="utf-8"))
    assert "closure_err_total" in written_j["t30"] and "closure_err_total" in written_j["t0"]

    # Atomic late-signature refusal: neither receipt nor slate leaves unsigned JSON behind
    def _late_witness(sign_dir: Path, payload_path: Path) -> tuple[dt.datetime, str, None]:
        (sign_dir / f"{payload_path.stem}.tsq").write_bytes(b"q")
        (sign_dir / f"{payload_path.stem}.tsr").write_bytes(b"r")
        return tip + dt.timedelta(seconds=5), "mock-tsa", None

    late_tip_dir = tmp_path / "tipoff-late"
    with pytest.raises(ValueError, match="after tip"):
        write_tipoff_receipt(rec, late_tip_dir, sign_rfc3161=True, witness=_late_witness)
    assert list(late_tip_dir.glob("*.json")) == [] and list(late_tip_dir.glob("*.tsr")) == []

    def _full_seal_row(gid_v: str, tip_dt: dt.datetime) -> dict[str, object]:
        return {
            "game_id": gid_v,
            "tip_utc": tip_dt.isoformat(),
            "home_team_id": 10,
            "away_team_id": 20,
            "h2_margin": 1.0,
            "h2_win_prob": 0.53,
            "h2_total": 220.0,
            "apex_total": 221.0,
            "jalen_v1_margin": 0.8,
            "jalen_v1_prob": 0.52,
            "apex_ens_v1_margin": 0.9,
            "apex_ens_v1_prob": 0.525,
        }

    late_slate_dir = tmp_path / "slate-late"
    with pytest.raises(ValueError, match="after earliest tip"):
        seal_daily_slate(
            "2026-12-26",
            [_full_seal_row("0022600438", tip)],
            late_slate_dir,
            now_utc=now_ok,
            sign_rfc3161=True,
            witness=_late_witness,
        )
    assert list((late_slate_dir / "2026-12-26").glob("*.json")) == []

    # Missing primary-arm or control field must be refused loudly
    bad_row = _full_seal_row("0022600438", tip)
    bad_row["apex_ens_v1_prob"] = None
    with pytest.raises(ValueError, match="missing or non-finite required field"):
        seal_daily_slate("2026-12-26", [bad_row], tmp_path / "slate-bad", now_utc=now_ok)

    # Wave / per-game T-30 sealing: early game tipped, target game in window, late game too early
    early_tip = now_ok - dt.timedelta(minutes=30)
    target_tip = now_ok + dt.timedelta(minutes=30)
    later_tip = now_ok + dt.timedelta(hours=4)
    multi_rows = [
        _full_seal_row("0022600438", early_tip),
        _full_seal_row("0022600441", target_tip),
        _full_seal_row("0022600445", later_tip),
    ]
    w_path, w_meta = seal_daily_slate(
        "2026-12-26",
        multi_rows,
        tmp_path / "slate-wave",
        now_utc=now_ok,
        max_lead_minutes=60.0,
    )
    assert w_path.is_file() and w_meta["sealed_game_ids"] == ["0022600441"]
    assert w_meta["skipped"] == {"0022600438": "already_tipped", "0022600445": "too_early"}
    w_json = json.loads(w_path.read_text(encoding="utf-8"))
    assert w_json["games"][0]["apex_ens_v1_prob"] == 0.525
    assert w_json["games"][0]["jalen_v1_margin"] == 0.8

    # Per-game sealing via game_ids succeeds on a late game even after an early game tipped
    g_path, g_meta = seal_daily_slate(
        "2026-12-26",
        multi_rows,
        tmp_path / "slate-single",
        now_utc=now_ok,
        game_ids={"0022600445"},
    )
    assert g_path.is_file() and g_meta["sealed_game_ids"] == ["0022600445"]

    # Live lineups file: strict freshness + player_lookup scores unlisted starter with real rating
    live_lu_p = tmp_path / "2026-12-26.json"
    live_lu_payload = {
        "observed_utc": obs_ok.isoformat(),
        "source": "stats.nba.com/daily_lineups",
        "games": {"0022600438": {"10": [102, 103, 104, 105, 109], "20": [201, 202, 203, 204, 205]}},
        "inactive": {"0022600438": {"10": [101], "20": []}},
    }
    live_lu_p.write_text(json.dumps(live_lu_payload), encoding="utf-8")
    recs_unk, skip_unk = rescore_live_lineups_file(
        live_lu_p, {"0022600438": frame}, state_obj, Fives(), tmp_path / "live-unk", now_utc=now_ok
    )
    recs_lu, skip_lu = rescore_live_lineups_file(
        live_lu_p,
        {"0022600438": frame},
        state_obj,
        Fives(),
        tmp_path / "live-lu",
        now_utc=now_ok,
        player_lookup={
            109: {
                "o_rating": 5.0,
                "d_rating": 3.0,
                "o_shooting": 5.0,
                "d_shooting": 3.0,
                "net_sd": 1.5,
            }
        },
    )
    assert len(recs_unk) == 1 and skip_unk == {} and len(recs_lu) == 1 and skip_lu == {}
    assert recs_lu[0].t0_h2_margin > recs_unk[0].t0_h2_margin + 3.0

    # One malformed inactive list skips ONLY that game instead of aborting the batch
    frame2 = GameFeatureFrame(
        game_id="0022600439",
        season_end=frame.season_end,
        game_date=frame.game_date,
        tip_utc=frame.tip_utc,
        home_team_id=frame.home_team_id,
        away_team_id=frame.away_team_id,
        is_playoffs=frame.is_playoffs,
        q_tempo=frame.q_tempo,
        ctx_margin_base=frame.ctx_margin_base,
        ctx_total_base=frame.ctx_total_base,
        players_df=frame.players_df,
    )
    mixed_lu_p = tmp_path / "2026-12-26-mixed.json"
    mixed_lu_p.write_text(
        json.dumps(
            {
                "observed_utc": obs_ok.isoformat(),
                "source": "stats.nba.com/daily_lineups",
                "games": {
                    "0022600438": {
                        "10": [102, 103, 104, 105, 106],
                        "20": [201, 202, 203, 204, 205],
                    },
                    "0022600439": {
                        "10": [102, 103, 104, 105, 106],
                        "20": [201, 202, 203, 204, 205],
                    },
                },
                "inactive": {
                    # 102 is both starting and inactive -> invalid for 0022600438 only
                    "0022600438": {"10": [102], "20": []},
                    "0022600439": {"10": [101], "20": []},
                },
            }
        ),
        encoding="utf-8",
    )
    recs_mix, skip_mix = rescore_live_lineups_file(
        mixed_lu_p,
        {"0022600438": frame, "0022600439": frame2},
        state_obj,
        Fives(),
        tmp_path / "live-mixed",
        now_utc=now_ok,
    )
    assert [r.game_id for r in recs_mix] == ["0022600439"]
    assert "0022600438" in skip_mix and skip_mix["0022600438"].startswith("invalid:")

    # Stale lineup (> 20 min old) rejected fail-closed by live_tipoff.usable
    stale_now = obs_ok + dt.timedelta(minutes=25)
    with pytest.raises(live_tipoff.TipoffError):
        rescore_live_lineups_file(
            live_lu_p,
            {"0022600438": frame},
            state_obj,
            Fives(),
            tmp_path / "live-stale",
            now_utc=stale_now,
        )
    # Already-tipped game with fresh observation is skipped cleanly
    fresh_post_tip_p = tmp_path / "2026-12-26-post.json"
    fresh_post_tip_p.write_text(
        json.dumps(
            {**live_lu_payload, "observed_utc": (tip - dt.timedelta(minutes=1)).isoformat()}
        ),
        encoding="utf-8",
    )
    recs_post, skip_post = rescore_live_lineups_file(
        fresh_post_tip_p,
        {"0022600438": frame},
        state_obj,
        Fives(),
        tmp_path / "live-post",
        now_utc=tip + dt.timedelta(minutes=2),
    )
    assert recs_post == [] and "0022600438" in skip_post

    # read_live_slate extracts stand-in game IDs and tip timestamps from season/extension.json
    ext_dir = tmp_path / "refresh" / "season"
    ext_dir.mkdir(parents=True)
    (ext_dir / "extension.json").write_text(
        json.dumps({"slate": {"games": [{"game_id": "22600438", "tip": tip.isoformat()}]}}),
        encoding="utf-8",
    )
    s_gids, s_tips = read_live_slate(tmp_path / "refresh")
    assert s_gids == {"0022600438"} and s_tips["0022600438"] == tip.isoformat()

    # Post-tip lineup refused
    with pytest.raises(ValueError, match="post-tip"):
        rescore_game_tipoff(
            frame, state_obj, Fives(), fives_raw, inact_raw, tip, "src", "sha", now_utc=now_ok
        )
    # Already-tipped game refused in live mode
    with pytest.raises(ValueError, match="already tipped"):
        rescore_game_tipoff(
            frame, state_obj, Fives(), fives_raw, inact_raw, obs_ok, "src", "sha", now_utc=tip
        )
    # Pre-tip slate sealing refuses post-tip games when skip_tipped=False
    with pytest.raises(ValueError, match="after tip"):
        seal_daily_slate(
            "2026-12-26",
            [_full_seal_row("0022600438", tip)],
            tmp_path / "slate",
            now_utc=tip,
        )
    s_path, s_meta = seal_daily_slate(
        "2026-12-26",
        [_full_seal_row("0022600438", tip)],
        tmp_path / "slate",
        now_utc=now_ok,
    )
    assert s_path.is_file() and s_meta["games"] == 1

    # fit_fives_prior_from_panels ignores games on or after before_day
    panels_dir = tmp_path / "panels"
    panels_dir.mkdir()
    d_prev = dt.date(2026, 12, 20).toordinal()
    d_same = dt.date(2026, 12, 26).toordinal()
    np.savez(
        panels_dir / "2026.npz",
        day=np.array([d_prev, d_same], dtype=np.int64),
        gid=np.array([22600100, 22600438], dtype=np.int64),
        reg=np.array([True, True]),
        ot=np.array([10, 10], dtype=np.int64),
        dt=np.array([20, 20], dtype=np.int64),
        idx=np.array([0, 1], dtype=np.int64),
        off=np.array([[101, 102, 103, 104, 105], [102, 103, 104, 105, 106]], dtype=np.int64),
        defn=np.array([[201, 202, 203, 204, 205], [201, 202, 203, 204, 205]], dtype=np.int64),
    )
    fives_trained = fit_fives_prior_from_panels(
        panels_dir, {}, dt.date(2026, 12, 26), first_season_start=2026
    )
    assert list(fives_trained.history[("10", 101)]) == [True]
    assert ("10", 106) not in fives_trained.history


def test_preregistration_freeze_verify_and_tamper_detection(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parents[1]
    # The day before the window: a freeze refuses once the first enrolled game has tipped off
    freeze = partial(prereg.freeze, now_utc=dt.datetime(2026, 12, 31, 18, tzinfo=dt.UTC))
    pin_dir = tmp_path / "pin"
    pin_dir.mkdir()
    sched = pd.DataFrame(
        {
            "game_id": ["0022600486", "0022600487"],
            "game_date": [dt.date(2027, 1, 1), dt.date(2027, 1, 2)],
        }
    )
    sched_p = pin_dir / "schedule.parquet"
    sched.to_parquet(sched_p, index=False)
    sched_sha = prereg._sha256_file(sched_p)
    (pin_dir / "pin.json").write_text(
        json.dumps(
            {
                "pin_kind": "baseline",
                "pinned_at_utc": "2026-12-14T18:00:00+00:00",
                "files": {"schedule.parquet": sched_sha},
            }
        )
        + "\n",
        encoding="utf-8",
    )

    freeze_dir = tmp_path / "freeze-out"
    # Non-dry freeze with --no-tsa must refuse
    with pytest.raises(ValueError, match="--no-tsa is forbidden"):
        freeze(repo_root, pin_dir, freeze_dir, dry_run=False, no_tsa=True)
    # Invalid or in-window last_inspected_game_date must fail loudly
    with pytest.raises(ValueError, match="Invalid last_inspected_game_date"):
        freeze(
            repo_root,
            pin_dir,
            freeze_dir,
            dry_run=True,
            no_tsa=True,
            enforce_window_gates=False,
            last_inspected_game_date="banana",
        )
    with pytest.raises(ValueError, match="must precede window start"):
        freeze(
            repo_root,
            pin_dir,
            freeze_dir,
            dry_run=True,
            no_tsa=True,
            enforce_window_gates=False,
            last_inspected_game_date="2027-02-01",
        )
    # Short denominator (< MIN_PAIRED_GAMES) must fail when enforce_window_gates=True
    with pytest.raises(ValueError, match="MIN_PAIRED_GAMES"):
        freeze(
            repo_root,
            pin_dir,
            freeze_dir,
            dry_run=True,
            no_tsa=True,
            enforce_window_gates=True,
        )
    # Passing baseline as its own re-pin must fail loudly
    with pytest.raises(ValueError, match="repin_dir must differ"):
        freeze(
            repo_root,
            pin_dir,
            freeze_dir,
            repin_dir=pin_dir,
            dry_run=True,
            no_tsa=True,
            enforce_window_gates=False,
        )
    # Rehearsal Dec 15 pin passed as enrollment-eve re-pin must fail M12 v2 validation
    bad_repin_dir = tmp_path / "bad-repin"
    bad_repin_dir.mkdir()
    sched.to_parquet(bad_repin_dir / "schedule.parquet", index=False)
    (bad_repin_dir / "pin.json").write_text(
        json.dumps(
            {
                "pin_kind": "rehearsal",
                "pinned_at_utc": "2026-12-15T18:00:00+00:00",
                "files": {"schedule.parquet": sched_sha},
            }
        )
        + "\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="Invalid enrollment-eve re-pin"):
        freeze(
            repo_root,
            pin_dir,
            freeze_dir,
            repin_dir=bad_repin_dir,
            dry_run=True,
            no_tsa=True,
            enforce_window_gates=False,
        )
    # Freeze at/after first enrolled tip must refuse
    with pytest.raises(ValueError, match="first enrolled tip"):
        freeze(
            repo_root,
            pin_dir,
            freeze_dir,
            dry_run=True,
            no_tsa=True,
            enforce_window_gates=False,
            now_utc=prereg.FIRST_ENROLLED_TIP_UTC,
        )
    # Freeze inside repo_root must refuse
    with pytest.raises(ValueError, match="outside repo_root"):
        freeze(
            repo_root,
            pin_dir,
            repo_root / ".tmp-bad-freeze",
            dry_run=True,
            no_tsa=True,
            enforce_window_gates=False,
        )

    # Copy the pinned modules to a temp repo to test both clean verify & module-hash drift
    fake_repo = tmp_path / "fake-repo"
    for rel in prereg.PINNED_APEX_MODULES:
        dst = fake_repo / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(repo_root / rel, dst)

    rec = freeze(
        fake_repo, pin_dir, freeze_dir, dry_run=True, no_tsa=True, enforce_window_gates=False
    )
    assert rec["status"] == "dry_run_not_enrollable"
    ver = prereg.verify(freeze_dir, fake_repo, allow_no_tsa=True, enforce_window_gates=False)
    assert ver["ok"] is True and ver["window_games"] == 2 and ver["pinned_modules_verified"] == 26

    # Mutating a single pinned module must fail verify loudly
    mut_p = fake_repo / "src/bil/models/apex/runner.py"
    mut_p.write_text(mut_p.read_text(encoding="utf-8") + "\n# drift\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Pinned code modules drifted"):
        prereg.verify(freeze_dir, fake_repo, allow_no_tsa=True, enforce_window_gates=False)

    # Restore module and confirm manifest tampering fails verify loudly
    shutil.copy2(repo_root / "src/bil/models/apex/runner.py", mut_p)
    m_p = freeze_dir / "manifest.json"
    m_p.write_text(m_p.read_text(encoding="utf-8") + " ", encoding="utf-8")
    with pytest.raises(ValueError, match="mismatch"):
        prereg.verify(freeze_dir, fake_repo, allow_no_tsa=True, enforce_window_gates=False)
