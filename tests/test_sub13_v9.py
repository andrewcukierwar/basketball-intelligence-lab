"""Unit tests for #754 v3-xRAPM-v9 (BPM2/HW/Age xSPM, 3P style matchup, Return-EB-v6, v9 head & dev selector)."""

from __future__ import annotations

import math
from datetime import date, timedelta
from typing import Any

import numpy as np

from bil.evaluation.sub13_rotation import Game
from bil.evaluation.sub13_v9_eval import select_v9_dev_candidate
from bil.models import sub13_v4 as v4
from bil.models import sub13_v7 as v7
from bil.models import sub13_v9 as v9
from bil.models import sub13_xrapm as xrapm_base


def test_allocate_capacity_height_zero_scrub_floor_and_positional_bias() -> None:
    """Zero-weight players stay 0; headroom + height kernel routes absent center minutes to backup big."""
    # Center (pid 10, 84 in) is Out (32 min lost); active roster has:
    # - 1: star guard (36 min, 74 in) -> low headroom (4) & far height
    # - 2: backup guard (18 min, 75 in) -> high headroom (22) & far height
    # - 3: backup center (18 min, 83 in) -> high headroom (22) & matching height!
    # - 4..7: other rotation players totaling 136 min
    # - 99: 0-minute scrub
    weights = {1: 36.0, 2: 18.0, 3: 18.0, 4: 34.0, 5: 34.0, 6: 34.0, 7: 34.0, 99: 0.0}
    out_weights = {10: 32.0}
    heights = {10: 84.0, 1: 74.0, 2: 75.0, 3: 83.0, 4: 78.0, 5: 79.0, 6: 80.0, 7: 77.0, 99: 84.0}

    alloc = v9.allocate_capacity_height(
        weights, out_weights, heights, cap=40.0, cap_alpha=1.0, height_beta=0.5, height_sigma=3.5
    )
    assert alloc is not None
    assert math.isclose(sum(alloc.values()), 240.0, abs_tol=1e-9)
    assert 99 not in alloc  # zero scrub floor enforced!
    assert all(m <= 40.0 + 1e-9 for m in alloc.values())
    # Backup center (pid 3) gains strictly more than backup guard (pid 2) at equal baseline minutes
    assert alloc[3] > alloc[2] + 2.0
    # Backup guard (pid 2, headroom 22) gains strictly more than star guard (pid 1, headroom 4)
    assert (alloc[2] - 18.0) > (alloc[1] - 36.0) + 1.0


def test_allocate_capacity_height_all_at_cap_edge_case() -> None:
    """When all active weights are already >= cap, allocation stays finite and sums to 240."""
    weights = {1: 40.0, 2: 40.0, 3: 40.0, 4: 40.0, 5: 40.0, 6: 35.0}
    alloc = v9.allocate_capacity_height(weights, {10: 5.0}, {10: 80.0, 6: 80.0}, cap=40.0)
    assert alloc is not None
    assert math.isclose(sum(alloc.values()), 240.0, abs_tol=1e-9)
    assert all(math.isfinite(v) for v in alloc.values())


def test_causal_hw_for_season_blocks_future_bio_files() -> None:
    """Loading bio for season s ignores any end_yr > s + 1 (exact dev-to-stress parity)."""
    bio = {
        2022: {101: (78.0, 210.0)},
        2023: {101: (79.0, 215.0), 102: (82.0, 240.0)},
        2024: {101: (80.0, 225.0), 103: (85.0, 250.0)},
    }
    h21, w21 = v9.causal_hw_for_season(bio, 2021)
    assert h21 == {101: 78.0}
    assert w21 == {101: 210.0}

    h22, w22 = v9.causal_hw_for_season(bio, 2022)
    assert h22 == {101: 79.0, 102: 82.0}
    assert w22 == {101: 215.0, 102: 240.0}
    assert 103 not in h22


def test_append_bpm2_anthropometrics_12_values_and_real_snapshot_columns() -> None:
    """Verify 82f snapshot reads true slow-block columns from real _build_causal_feature_snapshots."""
    pids = [10, 20]
    pid_to_idx = {10: 0, 20: 1}
    d_ev = date(2022, 10, 20).toordinal()
    cutoff = date(2022, 11, 1).toordinal()
    first_seen = {10: d_ev, 20: d_ev}
    birth_ord = {
        10: date(2002, 5, 1).toordinal(),  # ~20.5 yrs -> age_young > 0, age_old == 0
        20: date(1989, 5, 1).toordinal(),  # ~33.5 yrs -> age_young == 0, age_old > 0
    }
    bio = {2023: {10: (82.0, 240.0), 20: (75.0, 190.0)}}

    def _ev(
        pid: int,
        *,
        pts: float = 20.0,
        ast: float = 6.0,
        tov: float = 2.0,
        blk: float = 2.0,
        orb: float = 2.0,
        drb: float = 6.0,
        fga: float = 15.0,
        fg3a: float = 5.0,
        fta: float = 4.0,
        usg: float = 0.25,
    ) -> tuple[int, int, int, int, tuple[float, ...]]:
        poss = 60.0
        return (
            2022,
            d_ev,
            22200001,
            pid,
            (
                poss,
                30.0,
                pts,
                ast,
                tov,
                1.0,
                blk,
                orb,
                drb,
                2.0,
                fga,
                fg3a,
                fta,
                fga - fg3a,
                5.0,
                2.0,
                3.0,
                4.0,
                usg * poss,
                0.20 * poss,
                fga,
                pts,
                pts,
                4.0,
                0.0,
                0.0,
                0.0,
                1.0,
                1.0,
                0.12 * poss,
                2.0 * poss,
                2.0,
                0.0,
            ),
        )

    def _build_f82(**p0_overrides: float) -> np.ndarray:
        events = [_ev(10, **p0_overrides), _ev(20)]
        cutoffs = [(2022, cutoff)]
        s54 = xrapm_base._build_causal_feature_snapshots(
            pids, pid_to_idx, first_seen, events, cutoffs, birth_ord, {}, {}, {}
        )
        s65 = v4._append_unit_matchups_11(pids, pid_to_idx, s54, events, cutoffs, {})
        s70 = v7._append_audited_pg_5(pids, pid_to_idx, s65, events, cutoffs, {})
        s82 = v9._append_bpm2_anthropometrics_12(pids, s70, birth_ord, bio)
        f82, act = s82[(2022, cutoff)]
        assert f82.shape == (2, 82)
        assert bool(act.all())
        assert np.isfinite(f82).all()
        return f82

    base = _build_f82()
    h0 = (82.0 - v9.V9_HEIGHT_DEFAULT) / v9.V9_HEIGHT_SCALE
    w0 = (240.0 - v9.V9_WEIGHT_DEFAULT) / v9.V9_WEIGHT_SCALE
    assert math.isclose(base[0, 70], h0, abs_tol=1e-12)
    assert math.isclose(base[0, 71], w0, abs_tol=1e-12)
    assert base[0, 72] > 0.5 and base[0, 73] == 0.0
    assert base[1, 72] == 0.0 and base[1, 73] > 0.5

    # Perturb raw box stats one at a time and verify exact column mapping into base_snaps & cols 74..81
    assert not math.isclose(_build_f82(ast=12.0)[0, 2], base[0, 2], abs_tol=1e-9)
    assert not math.isclose(_build_f82(tov=8.0)[0, 3], base[0, 3], abs_tol=1e-9)
    assert not math.isclose(_build_f82(blk=8.0)[0, 5], base[0, 5], abs_tol=1e-9)
    assert not math.isclose(_build_f82(orb=8.0)[0, 6], base[0, 6], abs_tol=1e-9)
    assert not math.isclose(_build_f82(drb=14.0)[0, 7], base[0, 7], abs_tol=1e-9)
    assert not math.isclose(_build_f82(fga=25.0)[0, 9], base[0, 9], abs_tol=1e-9)
    assert not math.isclose(_build_f82(fg3a=12.0)[0, 10], base[0, 10], abs_tol=1e-9)
    assert not math.isclose(_build_f82(fta=12.0)[0, 11], base[0, 11], abs_tol=1e-9)
    assert not math.isclose(_build_f82(usg=0.35)[0, 13], base[0, 13], abs_tol=1e-9)
    assert not math.isclose(_build_f82(pts=35.0)[0, 15], base[0, 15], abs_tol=1e-9)

    # Check exact interaction identities against the verified slow-block columns
    f = _build_f82(
        pts=28.0,
        ast=10.0,
        tov=4.0,
        blk=5.0,
        orb=4.0,
        drb=9.0,
        fga=20.0,
        fg3a=8.0,
        fta=7.0,
        usg=0.30,
    )
    assert math.isclose(f[0, 74], (f[0, 9] + 0.22 * f[0, 11]) * f[0, 15], abs_tol=1e-12)
    assert math.isclose(f[0, 75], f[0, 13] * f[0, 15], abs_tol=1e-12)
    assert math.isclose(f[0, 76], f[0, 13] * f[0, 2], abs_tol=1e-12)
    assert math.isclose(f[0, 77], f[0, 2] * f[0, 3], abs_tol=1e-12)
    assert math.isclose(f[0, 78], h0 * f[0, 2], abs_tol=1e-12)
    assert math.isclose(f[0, 79], h0 * f[0, 5], abs_tol=1e-12)
    assert math.isclose(f[0, 80], h0 * f[0, 10], abs_tol=1e-12)
    assert math.isclose(f[0, 81], h0 * (f[0, 6] + f[0, 7]), abs_tol=1e-12)


def test_select_v9_dev_candidate_14_checks_and_tiebreak() -> None:
    """Verify all 14 checks (including v8_752 RMSE, drift, LL) and LL tie-breaking."""
    base_scores: dict[str, dict[str, Any]] = {
        "rotation": {
            "margin_rmse": 13.18,
            "win_log_loss": 0.6198,
            "bias_pred_minus_actual": 0.2,
            "win_bias": 0.002,
        },
        "v3_740": {
            "margin_rmse": 13.08,
            "win_log_loss": 0.6152,
            "bias_pred_minus_actual": 0.2,
            "win_bias": 0.001,
        },
        "v3_742": {
            "margin_rmse": 13.06,
            "win_log_loss": 0.6139,
            "bias_pred_minus_actual": 0.2,
            "win_bias": 0.001,
        },
        "v4_744": {
            "margin_rmse": 13.03,
            "win_log_loss": 0.6118,
            "bias_pred_minus_actual": 0.2,
            "win_bias": 0.000,
        },
        "v6_748": {
            "margin_rmse": 13.01,
            "win_log_loss": 0.6109,
            "bias_pred_minus_actual": 0.2,
            "win_bias": -0.001,
        },
        "v7_750": {
            "margin_rmse": 13.00,
            "win_log_loss": 0.6100,
            "bias_pred_minus_actual": 0.16,
            "win_bias": -0.006,
        },
        "v8_752": {
            "margin_rmse": 12.986,
            "win_log_loss": 0.6097,
            "bias_pred_minus_actual": 0.15,
            "win_bias": -0.006,
        },
        "v9_eb5_bpm2_phys": {
            "margin_rmse": 12.972,
            "win_log_loss": 0.6088,
            "bias_pred_minus_actual": 0.14,
            "win_bias": -0.005,
        },
        "v9_eb6_bpm2_phys": {
            "margin_rmse": 12.972,
            "win_log_loss": 0.6087,
            "bias_pred_minus_actual": 0.14,
            "win_bias": -0.005,
        },
    }
    scores = {"2021": base_scores, "2022": base_scores, "pooled": base_scores}
    contrasts = {
        "pooled": {
            f"{m}_minus_{c}": {"ci95": [-0.25, -0.05]}
            for m in ("v9_eb5_bpm2_phys", "v9_eb6_bpm2_phys")
            for c in ("rotation", "v3_740")
        }
    }
    winner, checks = select_v9_dev_candidate(scores, contrasts)
    assert winner == "v9_eb6_bpm2_phys"  # tie-broken by lower win_log_loss
    assert checks["v9_eb5_bpm2_phys"]["passed"]
    assert checks["v9_eb6_bpm2_phys"]["passed"]
    assert len(checks["v9_eb6_bpm2_phys"]) == 15  # 14 checks + passed

    # Fail v8_752 RMSE gate for eb6 -> eb5 wins
    s2 = {k: {m: dict(v) for m, v in sc.items()} for k, sc in scores.items()}
    s2["pooled"]["v9_eb6_bpm2_phys"]["margin_rmse"] = 12.986
    w2, ch2 = select_v9_dev_candidate(s2, contrasts)
    assert w2 == "v9_eb5_bpm2_phys"
    assert not ch2["v9_eb6_bpm2_phys"]["beat_pooled_v8_752"]
    assert not ch2["v9_eb6_bpm2_phys"]["passed"]


def _make_game(
    gid: int,
    season: int,
    day: date,
    home: str,
    away: str,
    margin: float = 0.0,
    nd: float = 0.0,
) -> Game:
    return Game(
        game_id=gid,
        game_id_str=f"00{gid}",
        season=season,
        day=day,
        home_team=home,
        away_team=away,
        neutral=False,
        margin=margin,
        netdiff_slots=nd,
        prior_netdiff_slots=nd,
        pace_rolling=98.0,
        travel_away_log1p_km=5.0,
    )


def test_3p_style_matchup_causality_and_direction() -> None:
    """Verify m_3p uses strictly earlier days and has positive sign when home shoots 3s vs leaky away D."""
    d0 = date(2021, 10, 20)
    # Teams: A (high 3P offense, average 3P defense), B (average 3P offense, leaky 3P defense), C/D average
    pool = [
        _make_game(22100001, 2021, d0, "A", "C"),
        _make_game(22100002, 2021, d0, "D", "B"),
        _make_game(22100007, 2021, d0, "C", "D"),
        _make_game(22100003, 2021, d0 + timedelta(days=2), "A", "D"),
        _make_game(22100004, 2021, d0 + timedelta(days=2), "C", "B"),
        _make_game(22100008, 2021, d0 + timedelta(days=2), "D", "C"),
        _make_game(22100005, 2021, d0 + timedelta(days=4), "A", "B"),
        _make_game(22100006, 2021, d0 + timedelta(days=4), "B", "A"),
    ]
    rates = {
        ("0022100001", "A"): 52.0,  # A shoots high 3PR
        ("0022100001", "C"): 38.0,  # A allows league-avg 3PR
        ("0022100002", "D"): 52.0,  # B allows high 3PR
        ("0022100002", "B"): 38.0,  # B shoots league-avg 3PR
        ("0022100007", "C"): 38.0,
        ("0022100007", "D"): 38.0,
        ("0022100003", "A"): 54.0,
        ("0022100003", "D"): 38.0,
        ("0022100004", "C"): 54.0,
        ("0022100004", "B"): 38.0,
        ("0022100008", "D"): 38.0,
        ("0022100008", "C"): 38.0,
        ("0022100005", "A"): 10.0,  # extreme same-day values must NOT leak into day+4 predictions!
        ("0022100005", "B"): 90.0,
        ("0022100006", "B"): 90.0,
        ("0022100006", "A"): 10.0,
    }
    m1 = v9._compute_3p_style_matchup_from_rates(pool, rates)
    rates_perturbed = dict(rates)
    rates_perturbed[("0022100005", "A")] = 99.0
    rates_perturbed[("0022100005", "B")] = 1.0
    m2 = v9._compute_3p_style_matchup_from_rates(pool, rates_perturbed)
    # Day 0 has zero prior info -> exactly 0.0
    assert m1[22100001] == 0.0 and m1[22100002] == 0.0
    # Same-day perturbation cannot change day+4 predictions (strict < day causality)
    assert math.isclose(m1[22100005], m2[22100005], abs_tol=1e-15)
    assert math.isclose(m1[22100006], m2[22100006], abs_tol=1e-15)
    # A (high 3P off, stingy 3P def) at home vs B (low 3P off, leaky 3P def) -> positive m_3p, antisymmetric
    assert m1[22100005] > 0.0
    assert math.isclose(m1[22100005], -m1[22100006], abs_tol=1e-12)


def test_fit_v9_consensus_head_synthetic_smoke() -> None:
    """Synthetic walk-forward smoke test exercising 23 Stage-1 cols, Stage 2, and HetPlatt4."""
    rng = np.random.default_rng(754)
    pool: list[Game] = []
    gid = 21200001
    for season in (2012, 2013, 2016, 2021):
        for g_idx in range(120):
            d = date(season, 11, 1) + timedelta(days=g_idx // 2)
            nd = float(rng.normal(0.0, 5.0))
            margin = 2.0 + nd + float(rng.normal(0.0, 11.0))
            pool.append(_make_game(gid, season, d, "1610612738", "1610612747", margin, nd))
            gid += 1
    cons_nd = {g.game_id: g.netdiff_slots for g in pool}
    zeros = {g.game_id: 0.0 for g in pool}
    gnum = {g.game_id: float((i % 82) + 1) for i, g in enumerate(pool)}
    fc = v9.fit_v9_consensus_head(
        pool,
        {},
        cons_nd,
        zeros,
        warm_v9_net=cons_nd,
        warm_v9_od_asym=zeros,
        lt_out_diff=zeros,
        new_tm_diff=zeros,
        gnum_map=gnum,
        dens34_diff=zeros,
        m3p_diff=zeros,
    )
    assert len(fc) == len(pool)
    for g in pool:
        assert math.isfinite(fc[g.game_id].margin)
        assert 0.0 < fc[g.game_id].probability < 1.0
