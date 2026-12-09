"""Unit tests for M11c.4 LOKI covariant subskill projection & predictive EBV-RAPM (#366)."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import numpy as np
import pytest

import bil.models.arc_loki.loki as loki_mod
from bil.models.arc_loki.action_ev import SUBSKILL_COUNT_COLUMNS, ZONES, ActionPricing
from bil.models.arc_loki.loki import (
    AGE_KNOTS,
    N_SUBSKILLS,
    LokiSubskillModel,
    SubskillDailyTable,
    _compute_daily_subskills,
    _fit_subskill_priors_and_half_lives,
    _season_player_aggregates,
    ledoit_wolf_covariance,
    project_subskills_to_ebv_leaves,
    shrink_subskills_mvn,
)
from bil.models.rapm.multiseason import Rows


def _sample_pricing() -> ActionPricing:
    return ActionPricing(
        season=2022,
        n_possessions=1000,
        mu=1.12,
        mu_trans=1.30,
        delta_trans=0.18,
        v_oreb=1.11,
        p_ft=0.78,
        p_oreb_ft=0.13,
        v_miss_ft=0.1443,
        xpts_ft_trip={"1": 0.81, "2": 1.60, "3": 2.38},
        xpts_and1=0.81,
        ft_avg_k=1.80,
        ft_and1_share=0.20,
        ft_avg_xpts=1.43,
        p_make={z: (0.66 if z == "rim" else 0.37 if "3" in z else 0.44) for z in ZONES},
        p_oreb={z: 0.26 for z in ZONES},
        v_miss={z: 0.29 for z in ZONES},
        xpts={
            z: (
                0.66 * 2.0 + 0.34 * 0.29
                if z == "rim"
                else 0.37 * 3.0 + 0.63 * 0.29
                if "3" in z
                else 0.44 * 2.0 + 0.56 * 0.29
            )
            for z in ZONES
        },
        ast_share={z: 0.60 for z in ZONES},
        v_ast_sel=0.15,
        v_ast_conv=1.05,
        v_miss_avg=0.29,
        p_make_2pt_avg=0.55,
        ft_sel_avg=0.40,
        league_opp_efg=0.55,
    )


def test_covariant_mvn_borrows_strength_and_cold_start_is_finite() -> None:
    # Two strongly correlated subskills (0 and 1): player 0 has high obs on skill 0, zero sample on skill 1
    m = 4
    sigma_0 = np.array(
        [
            [1.0, 0.85, 0.0, 0.0],
            [0.85, 1.0, 0.0, 0.0],
            [0.0, 0.0, 1.0, 0.0],
            [0.0, 0.0, 0.0, 1.0],
        ],
        dtype=np.float64,
    )
    sigma_diag = np.diag(np.diag(sigma_0))
    within_var = np.ones(m, dtype=np.float64)
    prior_mean = np.zeros((2, m), dtype=np.float64)
    # Player 0: strong evidence on skill 0 (+2.0, n=20), zero evidence on skill 1
    # Player 1: complete rookie cold-start (all denoms == 0)
    z_obs = np.array([[2.0, 0.0, 0.0, 0.0], [999.0, -999.0, 0.0, 0.0]], dtype=np.float64)
    denoms = np.array([[20.0, 0.0, 5.0, 5.0], [0.0, 0.0, 0.0, 0.0]], dtype=np.float64)

    post_cov = shrink_subskills_mvn(z_obs, denoms, prior_mean, sigma_0, within_var)
    post_diag = shrink_subskills_mvn(z_obs, denoms, prior_mean, sigma_diag, within_var)

    # Covariant posterior borrows strength from skill 0 -> positive posterior on unobserved skill 1
    assert post_cov[0, 1] > 1.0
    # Diagonal posterior cannot borrow strength -> stays at prior mean 0.0
    assert post_diag[0, 1] == pytest.approx(0.0, abs=1e-12)
    # Cold-start rookie smoothly receives exact prior mean with finite outputs
    assert np.all(np.isfinite(post_cov[1]))
    np.testing.assert_allclose(post_cov[1], prior_mean[1], atol=1e-12)


def test_ledoit_wolf_spd_and_subskill_pricing_centering() -> None:
    rng = np.random.default_rng(7)
    x = rng.normal(0.0, 1.0, size=(200, N_SUBSKILLS))
    w = rng.uniform(1.0, 10.0, size=200)
    cov, alpha = ledoit_wolf_covariance(x, w)
    assert 0.05 <= alpha <= 0.95
    eigvals = np.linalg.eigvalsh(cov)
    assert np.all(eigvals > 0.0)

    pricing = _sample_pricing()
    theta = np.tile(
        np.array(
            [
                5.0,
                3.0,
                3.0,
                2.0,
                5.0,
                2.5,
                0.66,
                0.44,
                0.44,
                0.37,
                0.37,
                0.78,
                4.0,
                1.0,
                1.0,
                1.5,
                1.2,
                0.8,
                5.0,
                3.0,
                5.0,
                7.0,
                0.0,
                1.5,
            ],
            dtype=np.float64,
        ),
        (10, 1),
    )
    theta[:, 0] += rng.normal(0.0, 1.0, size=10)
    o_w = rng.uniform(100.0, 1000.0, size=10)
    d_w = rng.uniform(100.0, 1000.0, size=10)
    leaves = project_subskills_to_ebv_leaves(theta, pricing, o_w, d_w)
    assert leaves.shape == (10, 8)
    assert np.all(np.isfinite(leaves))
    # Possession-weighted centering holds for every leaf
    for c in range(4):
        assert float((o_w @ leaves[:, c]) / o_w.sum()) == pytest.approx(0.0, abs=1e-12)
    for c in range(4, 8):
        assert float((d_w @ leaves[:, c]) / d_w.sum()) == pytest.approx(0.0, abs=1e-12)


def test_pricing_map_balances_at_league_means() -> None:
    pricing = _sample_pricing()
    # Construct exact league-average subskill vector consistent with pricing
    atts = {"rim": 5.0, "paint": 3.0, "midrange": 3.0, "corner3": 2.0, "atb3": 5.0}
    vals_z = {"rim": 2.0, "paint": 2.0, "midrange": 2.0, "corner3": 3.0, "atb3": 3.0}
    tot_ast = sum(atts[z] * pricing.p_make[z] * pricing.ast_share[z] for z in atts)
    v_ast_conv_exact = (
        sum(
            atts[z] * pricing.p_make[z] * pricing.ast_share[z] * (vals_z[z] - pricing.xpts[z])
            for z in atts
        )
        / tot_ast
    )
    exact_pricing = ActionPricing(
        **{**pricing.to_dict(), "v_ast_conv": v_ast_conv_exact},
    )
    theta_lg = np.array(
        [
            [
                atts["rim"],
                atts["paint"],
                atts["midrange"],
                atts["corner3"],
                atts["atb3"],
                2.5,
                pricing.p_make["rim"],
                pricing.p_make["paint"],
                pricing.p_make["midrange"],
                pricing.p_make["corner3"],
                pricing.p_make["atb3"],
                pricing.p_ft,
                tot_ast,
                1.0,
                1.0,
                1.5,
                1.2,
                0.8,
                5.0,
                3.0,
                5.0,
                7.0,
                0.0,
                1.5,
            ]
        ],
        dtype=np.float64,
    )
    # Uncentered o_shot_conversion balances to 0.0 at exact league means (shooter + passer + FT)
    raw_leaves = project_subskills_to_ebv_leaves(
        theta_lg, exact_pricing, np.ones(1), np.ones(1), center=False
    )
    assert raw_leaves[0, 1] == pytest.approx(0.0, abs=1e-12)
    # Centered leaves balance to 0.0 across all 8 leaves
    centered = project_subskills_to_ebv_leaves(
        theta_lg, exact_pricing, np.ones(1), np.ones(1), center=True
    )
    np.testing.assert_allclose(centered[0], np.zeros(8), atol=1e-12)


def test_aging_and_context_switch_off_cleanly() -> None:
    d_game = date(2022, 11, 10).toordinal()
    cutoff = date(2022, 11, 20).toordinal()
    n_cols = len(SUBSKILL_COUNT_COLUMNS)
    col_i = {c: i for i, c in enumerate(SUBSKILL_COUNT_COLUMNS)}

    counts = np.zeros((2, n_cols), dtype=np.float64)
    # Player 1 and teammate 2 on team "T1" with extreme teammate FGA/3PA and pace
    counts[:, col_i["o_poss"]] = [100.0, 400.0]
    counts[:, col_i["d_poss"]] = [100.0, 400.0]
    counts[:, col_i["rim_fga"]] = [6.0, 60.0]
    counts[:, col_i["c3_fga"]] = [3.0, 40.0]
    table = SubskillDailyTable(
        season=np.array([2022, 2022], dtype=np.int64),
        day=np.array([d_game, d_game], dtype=np.int64),
        player_id=np.array([1, 2], dtype=np.int64),
        team_id=("T1", "T1"),
        counts=counts,
    )
    pids = np.array([1, 2], dtype=np.int64)
    # Player 1 is 21 years old (far from DEFAULT_AGE = 26)
    birthdates = {1: date(2001, 11, 20), 2: date(1996, 11, 20)}

    model = LokiSubskillModel(
        half_lives=np.full(N_SUBSKILLS, 2.0, dtype=np.float64),
        pop_mean=np.ones(N_SUBSKILLS, dtype=np.float64),
        within_var=np.ones(N_SUBSKILLS, dtype=np.float64),
        sigma_cov=np.eye(N_SUBSKILLS, dtype=np.float64),
        sigma_diag=np.eye(N_SUBSKILLS, dtype=np.float64),
        lw_shrinkage=0.2,
        aging_slopes=np.full((N_SUBSKILLS, len(AGE_KNOTS) - 1), 0.5, dtype=np.float64),
        ctx_mean=np.array([10.0, 5.0, 95.0], dtype=np.float64),
        ctx_weights=np.full((N_SUBSKILLS, 3), 0.1, dtype=np.float64),
        league_opp_fga_100=90.0,
        foul_ft_share=0.65,
        cov_dev_mse=0.7,
        diag_dev_mse=0.8,
    )

    z_both, _, pm_both = _compute_daily_subskills(
        table, pids, cutoff, model, birthdates, 0.54, use_aging=True, use_context=True
    )
    z_noage, _, pm_noage = _compute_daily_subskills(
        table, pids, cutoff, model, birthdates, 0.54, use_aging=False, use_context=True
    )
    z_noctx, _, pm_noctx = _compute_daily_subskills(
        table, pids, cutoff, model, birthdates, 0.54, use_aging=True, use_context=False
    )

    # Aging off -> prior_mean == pop_mean identically; aging on -> shifts 21-year-old prior
    np.testing.assert_allclose(pm_noage[0], model.pop_mean, atol=1e-12)
    assert not np.allclose(pm_both[0], model.pop_mean)
    np.testing.assert_allclose(pm_both, pm_noctx, atol=1e-12)

    # Context off -> z_obs unchanged by teammate stats; context on -> shifts rate subskills
    assert not np.allclose(z_both[0, 0], z_noctx[0, 0])
    np.testing.assert_allclose(z_both, z_noage, atol=1e-12)


def test_oos_covariant_priors_exclude_target_season() -> None:
    rng = np.random.default_rng(11)
    n_cols = len(SUBSKILL_COUNT_COLUMNS)
    col_i = {c: i for i, c in enumerate(SUBSKILL_COUNT_COLUMNS)}
    seasons_list = [2019, 2020, 2021, 2022]
    n_p = 15
    rows_s, rows_d, rows_p, rows_t, rows_c = [], [], [], [], []
    for s in seasons_list:
        d = date(s, 11, 15).toordinal()
        for p in range(1, n_p + 1):
            c = np.zeros(n_cols, dtype=np.float64)
            c[col_i["o_poss"]] = 500.0
            c[col_i["d_poss"]] = 500.0
            c[col_i["rim_fga"]] = float(rng.uniform(10.0, 30.0))
            c[col_i["rim_fgm"]] = 0.6 * c[col_i["rim_fga"]]
            c[col_i["d_opp_fga"]] = 450.0
            c[col_i["d_opp_fgm"]] = 200.0
            c[col_i["pf"]] = 15.0
            c[col_i["ft_trips"]] = 10.0
            rows_s.append(s)
            rows_d.append(d)
            rows_p.append(p)
            rows_t.append("T1" if p <= 8 else "T2")
            rows_c.append(c)

    tab_a = SubskillDailyTable(
        season=np.array(rows_s, dtype=np.int64),
        day=np.array(rows_d, dtype=np.int64),
        player_id=np.array(rows_p, dtype=np.int64),
        team_id=tuple(rows_t),
        counts=np.vstack(rows_c),
    )
    counts_b = tab_a.counts.copy()
    counts_b[tab_a.season == 2022] *= 100.0
    tab_b = SubskillDailyTable(
        season=tab_a.season,
        day=tab_a.day,
        player_id=tab_a.player_id,
        team_id=tab_a.team_id,
        counts=counts_b,
    )
    cutoff = date(2023, 7, 1).toordinal()
    aggs_a = _season_player_aggregates(tab_a, cutoff, 0.54)
    aggs_b = _season_player_aggregates(tab_b, cutoff, 0.54)
    prior_seasons = [2019, 2020, 2021]
    res_a = _fit_subskill_priors_and_half_lives(aggs_a, prior_seasons)
    res_b = _fit_subskill_priors_and_half_lives(aggs_b, prior_seasons)
    for arr_a, arr_b in zip(res_a, res_b, strict=True):
        np.testing.assert_array_equal(arr_a, arr_b)


def test_materialize_loki_rejects_mid_build_code_or_head_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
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
    n_cols = len(SUBSKILL_COUNT_COLUMNS)
    sub_table = SubskillDailyTable(
        season=np.array([2020], dtype=np.int64),
        day=np.array([d_pre], dtype=np.int64),
        player_id=np.array([1], dtype=np.int64),
        team_id=("T1",),
        counts=np.zeros((1, n_cols), dtype=np.float64),
    )
    model = LokiSubskillModel(
        half_lives=np.full(N_SUBSKILLS, 2.0, dtype=np.float64),
        pop_mean=np.zeros(N_SUBSKILLS, dtype=np.float64),
        within_var=np.ones(N_SUBSKILLS, dtype=np.float64),
        sigma_cov=np.eye(N_SUBSKILLS, dtype=np.float64),
        sigma_diag=np.eye(N_SUBSKILLS, dtype=np.float64),
        lw_shrinkage=0.2,
        aging_slopes=np.zeros((N_SUBSKILLS, len(AGE_KNOTS) - 1), dtype=np.float64),
        ctx_mean=np.zeros(3, dtype=np.float64),
        ctx_weights=np.zeros((N_SUBSKILLS, 3), dtype=np.float64),
        league_opp_fga_100=90.0,
        foul_ft_share=0.65,
        cov_dev_mse=0.8,
        diag_dev_mse=0.9,
    )
    pr = _sample_pricing()
    models_by_cutoff = {2021: model, 2022: model, 2023: model}
    pricings = {2020: pr, 2021: pr, 2022: pr}

    monkeypatch.setattr(loki_mod, "ASOF_OUTPUT_SEASONS", ())
    monkeypatch.setattr(loki_mod, "_write_asof_partition", lambda *_a, **_k: ("0" * 64, "0" * 64))

    def _run(end_hashes: dict[str, str], end_head: str) -> None:
        monkeypatch.setattr(loki_mod, "arc_loki_code_hashes", lambda: end_hashes)
        monkeypatch.setattr(loki_mod, "git_head_sha", lambda: end_head)
        loki_mod._materialize_loki(
            all_rows=rows,
            sub_table=sub_table,
            birthdates={},
            models_by_cutoff=models_by_cutoff,
            pricings=pricings,
            action_ev_dir=tmp_path,
            arc_dir=tmp_path,
            out_dir=tmp_path / "out",
            h_lineup=1.5,
            lam_o=2000.0,
            lam_d=8000.0,
            cold_o=-1.0,
            cold_d=-0.5,
            fit_meta={
                "cov_beats_diag_pre2023": True,
                "cov_dev_mse": 0.8,
                "diag_dev_mse": 0.9,
            },
            artifacts={"loki_fit.json": "0" * 64},
            t0=0.0,
            start_code_hashes={"src/bil/models/arc_loki/loki.py": "a" * 64},
            start_git_head="1" * 40,
        )

    # 1. Code hash changes mid-build -> RuntimeError
    with pytest.raises(RuntimeError, match="changed during build"):
        _run({"src/bil/models/arc_loki/loki.py": "b" * 64}, "1" * 40)

    # 2. Git HEAD changes mid-build -> RuntimeError
    with pytest.raises(RuntimeError, match="changed during build"):
        _run({"src/bil/models/arc_loki/loki.py": "a" * 64}, "2" * 40)
