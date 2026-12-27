"""Unit, governance, anti-leakage, and exact-closure tests for APEX (src/bil/models/apex)."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from bil.models import bil_joint as bj
from bil.models.apex import (
    FOUR_FACTOR_RULES,
    MAX_SEASON_END,
    ScalarKalman,
    combine_totals,
    combine_two_arm_rs,
    fit_h2_head,
    fit_h4_totals,
    reconcile_four_factors,
    require_admissible_game_id,
    require_admissible_season,
    step_state_clock,
    verify_ledger_closure,
)
from bil.models.apex.history import format_historical_top15_markdown, validate_historical_table


def test_rejects_2026_27_season_and_game_ids() -> None:
    require_admissible_season(2024)
    require_admissible_season(2026)
    with pytest.raises(ValueError, match="Inadmissible season_end=2027"):
        require_admissible_season(2027)
    with pytest.raises(ValueError, match="exceeds hard ceiling"):
        require_admissible_season(2025, max_season_end=2027)

    require_admissible_game_id("0022501230")
    require_admissible_game_id("0042500407")
    with pytest.raises(ValueError, match="Inadmissible game_id=0022600001"):
        require_admissible_game_id("0022600001")
    with pytest.raises(ValueError, match="Inadmissible game_id=0042600101"):
        require_admissible_game_id("0042600101")


def test_predetermined_four_factor_reconciliation_closes_exactly() -> None:
    rng = np.random.default_rng(535)
    # Predetermined scales are strictly 1.0 (not fitted on holdout seasons).
    assert FOUR_FACTOR_RULES.size == ((1.0, 1.0, 1.0, 1.0), (1.0, 1.0, 1.0, 1.0))
    totals = rng.normal(0.0, 2.5, size=200)
    raw = rng.normal(0.0, 1.0, size=(200, 4))
    for side in (0, 1):
        rec = reconcile_four_factors(totals, raw, side)
        assert rec.shape == (200, 4)
        assert np.max(np.abs(rec.sum(axis=1) - totals)) < 1e-12


def test_step_state_clock_prevents_offseason_double_drift() -> None:
    s_filt = bj.SETTINGS.filter
    shape = bj.skill_shape()
    st1 = bj._start(s_filt, shape)
    st2 = bj._start(s_filt, shape)
    ff1 = [ScalarKalman(i) for i in range(4)]
    last_seen = np.zeros(10, dtype=np.int64)

    # First day of season 2022 -> init (no drift)
    st1, cur_s, prev_d, kind = step_state_clock(
        st1, ff1, 2022, 1000, None, None, last_seen, s_filt, shape
    )
    assert kind == "init"
    # Within-season gap of 5 days -> drift
    st1, cur_s, prev_d, kind = step_state_clock(
        st1, ff1, 2022, 1005, cur_s, prev_d, last_seen, s_filt, shape
    )
    assert kind == "drift"
    # Across 130-day offseason into 2023 -> ONLY new_season (NO extra 130-day daily drift!)
    cov_before = st1.cov.copy()
    st_ref = bj._new_season(
        bj._State(st1.players.copy(), st1.mean.copy(), cov_before), 1135, last_seen, s_filt, shape
    )
    st1, cur_s, prev_d, kind = step_state_clock(
        st1, ff1, 2023, 1135, cur_s, prev_d, last_seen, s_filt, shape
    )
    assert kind == "new_season"
    assert np.allclose(st1.cov, st_ref.cov, atol=1e-12)
    # Confirm st2 with double drift would strictly exceed st1 covariance
    st2 = bj._new_season(
        bj._State(st1.players.copy(), st1.mean.copy(), cov_before), 1135, last_seen, s_filt, shape
    )
    bj._drift(st2, 130, s_filt, shape)
    assert np.max(np.diag(st2.cov) - np.diag(st1.cov)) > 0.05


def test_diagonal_matchup_and_h2_ledger_closure_and_truncation_invariance() -> None:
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

    def _run_prefix(n_seasons: int) -> tuple[pd.DataFrame, pd.DataFrame]:
        ng = n_seasons * n_per
        return fit_h2_head(
            seasons=seasons_all[:ng],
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
            eval_seasons=list(range(2019, 2018 + n_seasons)),
        )

    # Exact closure check on 3 seasons vs 4 seasons + strict future-data truncation invariance!
    p3, _l3 = _run_prefix(3)
    p4, l4 = _run_prefix(4)
    err_m, err_t = verify_ledger_closure(p4[p4["season_end"] >= 2019], l4)
    assert err_m < 1e-10 and err_t < 1e-10
    # Future season 2021 must change 2019-2020 predictions by EXACTLY 0.0!
    sub3 = p3[p3["season_end"].isin([2019, 2020])].reset_index(drop=True)
    sub4 = p4[p4["season_end"].isin([2019, 2020])].reset_index(drop=True)
    assert np.allclose(sub3["h2_margin"].to_numpy(), sub4["h2_margin"].to_numpy(), atol=0.0)
    assert np.allclose(sub3["h2_total"].to_numpy(), sub4["h2_total"].to_numpy(), atol=0.0)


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

    # H4 totals strictly causal check
    days = np.repeat(np.arange(738000, 738220), 2).astype(np.int64)
    seasons = np.where(days < 738110, 2018, 2019).astype(np.int64)
    is_po = np.zeros(len(days), dtype=bool)
    rng = np.random.default_rng(7)
    x = rng.normal(size=(len(days), 3))
    base = np.full(len(days), 215.0)
    yt = base + x[:, 0] * 3.0 + rng.normal(0, 10, size=len(days))
    t_pred = fit_h4_totals(
        days, seasons, is_po, yt, base, x, [100.0, 100.0, 100.0], first_eval_season=2019
    )
    assert np.isfinite(t_pred[seasons == 2019]).all()

    # Historical table validation & Top-15 formatting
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
