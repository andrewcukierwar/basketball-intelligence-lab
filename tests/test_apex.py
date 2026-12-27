"""Unit, governance, anti-leakage, and exact-closure tests for APEX (src/bil/models/apex)."""

from __future__ import annotations

import datetime as dt

import numpy as np
import pandas as pd
import pytest

from bil.models import bil_joint as bj
from bil.models.apex import (
    AUTHORIZED_LIVE_SEASON_END,
    FOUR_FACTOR_RULES,
    H4_PENALTIES,
    H4_PLAYER_RATE_NAMES,
    MAX_SEASON_END,
    BoxSummary,
    PriorStage,
    ScalarKalman,
    build_h4_totals_features,
    combine_totals,
    combine_two_arm_rs,
    extract_snapshot,
    fast_block,
    fit_h2_head,
    fit_h4_totals,
    reconcile_four_factors,
    require_admissible_game_id,
    require_admissible_season,
    step_state_clock,
    verify_ledger_closure,
)
from bil.models.apex.history import format_historical_top15_markdown, validate_historical_table
from bil.models.apex.ratings import FIXED, TEAMS, C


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

    # All-missing coach IDs must fail loudly unless allow_missing_coaches=True
    bad_coach = df_trunc.copy()
    bad_coach["h_coach"] = -1
    bad_coach["a_coach"] = -1
    with pytest.raises(ValueError, match="Coach IDs are missing"):
        build_h4_totals_features(bad_coach, box_map)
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
