"""Synthetic unit, causality, active-player invariance, and real compare() tests for #742."""

from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pytest
from scipy import sparse  # type: ignore[import-untyped]

from bil.evaluation.m12_panels import paired_bootstrap
from bil.evaluation.sub13_comparison import compare
from bil.evaluation.sub13_consensus_eval import evaluate_three_control_decision
from bil.evaluation.sub13_rotation import Forecast, Game
from bil.evaluation.sub13_xrapm_eval import select_xrapm_dev_candidate
from bil.models.sub13_consensus import consensus_netdiff, fit_unified_consensus_head
from bil.models.sub13_minutes import Workload
from bil.models.sub13_xrapm import _build_causal_feature_snapshots, _fit_xspm_weights_for_season


def _make_game(
    gid: int,
    season: int,
    day: date,
    home: str,
    away: str,
    margin: float,
    netdiff: float = 0.0,
) -> Game:
    return Game(
        game_id=gid,
        game_id_str=f"{gid:010d}",
        season=season,
        day=day,
        home_team=home,
        away_team=away,
        neutral=False,
        margin=margin,
        netdiff_slots=netdiff,
        prior_netdiff_slots=netdiff,
        pace_rolling=100.0,
    )


def _make_workload(players: list[int], lost: float = 0.0, largest: float = 0.0) -> Workload:
    mins = {p: 240.0 / len(players) for p in players}
    return Workload(
        minutes={"pure39": mins, "out": mins, "weighted": mins, "return": mins},
        reason="reported",
        lost=lost,
        largest=largest,
        unmatched=0,
    )


def _synthetic_event(
    yr: int, known_ord: int, gid: int, pid: int, pts: float = 15.0, opp_ortg: float = 112.0
) -> tuple[int, int, int, int, tuple[float, ...]]:
    poss = 50.0
    mn = 24.0
    pp = 40.0
    vals = (
        poss,
        mn,
        pts,
        4.0,  # ast
        2.0,  # tov
        1.0,  # stl
        1.0,  # blk
        1.0,  # oreb
        5.0,  # dreb
        2.0,  # pf
        12.0,  # fga
        4.0,  # fg3a
        3.0,  # fta
        8.0,  # fg2a
        4.0,  # fg2m
        2.0,  # fg3m
        2.0,  # ftm
        3.0,  # pm
        0.22 * poss,
        0.18 * poss,
        12.0,
        12.0,
        11.5,
        3.0,
        opp_ortg * pp,  # rating_weighted = sum(pp * opp_ortg)
        0.20 * pp,  # usage_weighted = sum(pp * opp_usg)
        pp,  # rating_pp
        1.0,
        1.0,
        0.12 * poss,
        4.0 * poss,
        2.0,
        pp,  # usage_pp
    )
    return (yr, known_ord, gid, pid, vals)


def test_causal_snapshots_invariant_to_future_events_and_future_players() -> None:
    """Appending future-season players, events, drafts, NCAA, and Synergy must not alter past F_act."""
    d_early = date(2021, 11, 15).toordinal()
    d_future = date(2023, 11, 15).toordinal()
    cutoffs = [(2021, date(2021, 12, 1).toordinal())]

    base_pids = [101, 102, 103]
    base_idx = {p: i for i, p in enumerate(base_pids)}
    base_first = {101: d_early, 102: d_early, 103: d_early}
    base_events = [
        _synthetic_event(2021, d_early, 22100001, 101, pts=20.0),
        _synthetic_event(2021, d_early, 22100001, 102, pts=10.0),
        _synthetic_event(2021, d_early, 22100001, 103, pts=14.0),
    ]
    birth = {
        101: date(1996, 1, 1).toordinal(),
        102: date(1997, 1, 1).toordinal(),
        103: date(1999, 1, 1).toordinal(),
    }
    draft = {
        101: (2018, 3),
        103: (2022, 1),
    }  # 103 drafted in June 2021 -> draft_2022 -> eligible in 2021!
    ncaa = {103: [(2021, 20.0, 4.0, 2.5, 0.60)]}
    syn = {(101, 2021): (0.08, 0.15, 0.30, 0.20, 0.15)}

    s1 = _build_causal_feature_snapshots(
        base_pids, base_idx, base_first, base_events, cutoffs, birth, draft, ncaa, syn
    )
    f1, m1 = s1[cutoffs[0]]

    # Now append a 2023 rookie (999), future 2023 events, future draft, future NCAA, future Synergy!
    ext_pids = [101, 102, 103, 999]
    ext_idx = {p: i for i, p in enumerate(ext_pids)}
    ext_first = {**base_first, 999: d_future}
    ext_events = [
        *base_events,
        _synthetic_event(2023, d_future, 22300001, 101, pts=99.0),
        _synthetic_event(2023, d_future, 22300001, 999, pts=80.0),
    ]
    ext_birth = {**birth, 999: date(2004, 1, 1).toordinal()}
    ext_draft = {**draft, 999: (2024, 1)}
    ext_ncaa = {
        103: [(2021, 20.0, 4.0, 2.5, 0.60), (2023, 99.0, 99.0, 99.0, 0.99)],
        999: [(2023, 30.0, 6.0, 4.0, 0.65)],
    }
    ext_syn = {
        **syn,
        (101, 2022): (9.9, 0.9, 0.9, 0.9, 0.9),
        (999, 2024): (0.5, 0.2, 0.2, 0.2, 0.2),
    }

    s2 = _build_causal_feature_snapshots(
        ext_pids, ext_idx, ext_first, ext_events, cutoffs, ext_birth, ext_draft, ext_ncaa, ext_syn
    )
    f2, m2 = s2[cutoffs[0]]

    assert m1.tolist() == [True, True, True]
    assert m2.tolist() == [True, True, True, False]
    np.testing.assert_allclose(f1[m1], f2[m2], atol=1e-12, rtol=0.0)
    # Matchup rate columns (22=m_rat, 23=m_usg) must be centered O(1), never 10^3 totals!
    assert float(np.max(np.abs(f1[:, 22:24]))) < 5.0


def test_sparse_xspm_fit_invariant_to_appended_future_players() -> None:
    """Sparse-Gram _fit_xspm_weights_for_season yields bit-identical weights when future players are appended."""
    rng = np.random.default_rng(742)
    k_feat = 5
    f_base = rng.normal(0.0, 1.0, size=(10, k_feat))
    f_ext = np.vstack([f_base, rng.normal(0.0, 1.0, size=(6, k_feat))])
    m_base = np.ones(10, dtype=bool)
    m_ext = np.array([True] * 10 + [False] * 6, dtype=bool)

    # Synthetic design matrix with 10 players (off + def) and 9 intercept+context columns
    n_pos = 120
    x_base = np.zeros((n_pos, 9 + 2 * 10), dtype=np.float64)
    x_base[:, 0] = 1.0
    x_base[:, 1:9] = rng.normal(0.0, 0.5, size=(n_pos, 8))
    for i in range(n_pos):
        off5 = rng.choice(10, size=5, replace=False)
        def5 = rng.choice(10, size=5, replace=False)
        x_base[i, 9 + off5] = 1.0
        x_base[i, 9 + 10 + def5] = -1.0
    y = rng.normal(110.0, 15.0, size=n_pos)

    x_ext = np.zeros((n_pos, 9 + 2 * 16), dtype=np.float64)
    x_ext[:, :9] = x_base[:, :9]
    x_ext[:, 9 : 9 + 10] = x_base[:, 9 : 9 + 10]
    x_ext[:, 9 + 16 : 9 + 16 + 10] = x_base[:, 9 + 10 : 9 + 20]

    g_base = sparse.csr_matrix(x_base.T @ x_base)
    h_base = x_base.T @ y
    g_ext = sparse.csr_matrix(x_ext.T @ x_ext)
    h_ext = x_ext.T @ y

    cut = (2015, date(2015, 10, 1).toordinal())
    wo1, wd1 = _fit_xspm_weights_for_season(
        2016, {cut: (f_base, m_base)}, {2015: g_base}, {2015: h_base}, 9, 9 + 10
    )
    wo2, wd2 = _fit_xspm_weights_for_season(
        2016, {cut: (f_ext, m_ext)}, {2015: g_ext}, {2015: h_ext}, 9, 9 + 16
    )
    np.testing.assert_allclose(wo1, wo2, atol=1e-13, rtol=0.0)
    np.testing.assert_allclose(wd1, wd2, atol=1e-13, rtol=0.0)


def test_decayed_slope_consensus_adapts_to_arm_scale_jump_and_respects_weights() -> None:
    """slope_hl_days adapts to cross-era arm scale shifts and arm_weights sets exact mix."""
    rng = np.random.default_rng(742)
    games: list[Game] = []
    gid = 22100001
    for season in (2021, 2022, 2023):
        base_d = date(season, 10, 20)
        for i in range(400):
            nd = float(rng.normal(0.0, 5.0))
            margin = nd + float(rng.normal(0.0, 1.0))
            games.append(
                _make_game(gid, season, base_d + timedelta(days=i // 3), "H", "A", margin, nd)
            )
            gid += 1

    # Arm A has constant scale 1.0; Arm B jumps 2x in scale starting in 2023!
    nd_arr = np.array([g.netdiff_slots for g in games])
    arm_a = nd_arr.copy()
    arm_b = np.array([g.netdiff_slots * (2.0 if g.season == 2023 else 1.0) for g in games])

    cons_flat = consensus_netdiff(
        games, games, {"a": arm_a, "b": arm_b}, ("a", "b"), w684=0.0, slope_hl_days=None
    )
    cons_dec = consensus_netdiff(
        games, games, {"a": arm_a, "b": arm_b}, ("a", "b"), w684=0.0, slope_hl_days=120.0
    )

    # Late 2023 games: decayed slope tracks the 2x shift much closer to true nd than flat expanding!
    late = [g for g in games if g.season == 2023][-60:]
    err_flat = float(
        np.sqrt(np.mean([(cons_flat[g.game_id] - g.netdiff_slots) ** 2 for g in late]))
    )
    err_dec = float(np.sqrt(np.mean([(cons_dec[g.game_id] - g.netdiff_slots) ** 2 for g in late])))
    assert err_dec < err_flat * 0.9

    # Pure arm_weights check: weight 1.0 on arm_a gives arm_a scale
    cons_only_a = consensus_netdiff(
        games,
        games,
        {"a": arm_a, "b": arm_b * 5.0},
        ("a", "b"),
        w684=0.0,
        arm_weights={"a": 1.0, "b": 0.0},
    )
    cons_a_alone = consensus_netdiff(games, games, {"a": arm_a}, ("a",), w684=0.0)
    for g in games:
        assert abs(cons_only_a[g.game_id] - cons_a_alone[g.game_id]) < 1e-12

    # Invalid parameters fail closed
    with pytest.raises(ValueError, match="slope_hl_days"):
        consensus_netdiff(games, games, {"a": arm_a}, ("a",), slope_hl_days=0.0)
    with pytest.raises(ValueError, match="arm_weights"):
        consensus_netdiff(
            games, games, {"a": arm_a}, ("a",), precision_gamma=0.2, arm_weights={"a": 1.0}
        )


def test_hca_trend_head_runs_cleanly_and_preserves_default_parity() -> None:
    rng = np.random.default_rng(42)
    pool: list[Game] = []
    panel: dict[int, tuple[Workload, Workload]] = {}
    cons: dict[int, float] = {}
    lc: dict[int, float] = {}
    gid = 21200001
    for season in (2012, 2018, 2021):
        hca_true = 3.5 if season == 2012 else (2.8 if season == 2018 else 1.8)
        for i in range(120):
            nd = float(rng.normal(0.0, 5.0))
            m = nd + hca_true + float(rng.normal(0.0, 1.0))
            g = _make_game(gid, season, date(season, 11, 1) + timedelta(days=i), "H", "A", m, nd)
            pool.append(g)
            cons[gid] = nd
            lc[gid] = float(rng.normal(0.0, 1.0))
            if season >= 2021:
                panel[gid] = (_make_workload([1, 2, 3, 4, 5]), _make_workload([6, 7, 8, 9, 10]))
            gid += 1

    fc_base = fit_unified_consensus_head(pool, panel, cons, lc)
    fc_hca = fit_unified_consensus_head(pool, panel, cons, lc, hca_trend_penalty=500.0)
    assert fc_base.keys() == fc_hca.keys()
    # Predictions differ slightly on 2021 because HCA trend lowers 2021 home intercept
    mean_base_21 = float(np.mean([fc_base[g.game_id].margin for g in pool if g.season == 2021]))
    mean_hca_21 = float(np.mean([fc_hca[g.game_id].margin for g in pool if g.season == 2021]))
    assert mean_hca_21 < mean_base_21


def test_select_xrapm_dev_candidate_and_real_compare_gate() -> None:
    """Dev selector requires beating both rotation and v3_740; stress gate uses real compare()."""
    rng = np.random.default_rng(742)
    y = rng.normal(0.0, 13.0, size=200)
    wks = np.repeat(np.arange(20), 10)
    p_rot = y + rng.normal(0.0, 13.5, size=200)
    p_eq8 = y + rng.normal(0.0, 8.5, size=200)
    p_fam = y + rng.normal(0.0, 8.0, size=200)
    boot_eq8 = paired_bootstrap(y, p_eq8, p_rot, wks, draws=500, seed=535)
    boot_fam = paired_bootstrap(y, p_fam, p_rot, wks, draws=500, seed=535)

    def _sc(rmse: float) -> dict[str, float]:
        return {
            "margin_rmse": rmse,
            "win_log_loss": 0.610,
            "bias_pred_minus_actual": 0.1,
            "win_bias": 0.002,
        }

    scores = {
        "2021": {
            "rotation": _sc(13.77),
            "v3_740": _sc(13.66),
            "equal8_xrapm": _sc(13.64),
            "fambal_xrapm_hca": _sc(13.61),
        },
        "2022": {
            "rotation": _sc(12.56),
            "v3_740": _sc(12.48),
            "equal8_xrapm": _sc(12.46),
            "fambal_xrapm_hca": _sc(12.47),
        },
        "pooled": {
            "rotation": _sc(13.18),
            "v3_740": _sc(13.085),
            "equal8_xrapm": _sc(13.066),
            "fambal_xrapm_hca": _sc(13.056),
        },
    }
    contrasts = {
        "pooled": {
            "equal8_xrapm_minus_rotation": boot_eq8,
            "fambal_xrapm_hca_minus_rotation": boot_fam,
        }
    }
    chosen, checks = select_xrapm_dev_candidate(scores, contrasts)
    assert chosen == "fambal_xrapm_hca"
    assert checks["fambal_xrapm_hca"]["passed"] is True
    assert checks["equal8_xrapm"]["passed"] is True

    # If fambal fails to beat v3_740 in 2022, equal8_xrapm is chosen instead
    scores["2022"]["fambal_xrapm_hca"] = _sc(12.49)
    chosen2, checks2 = select_xrapm_dev_candidate(scores, contrasts)
    assert chosen2 == "equal8_xrapm"
    assert checks2["fambal_xrapm_hca"]["beat_2022_v3_740"] is False

    # Exercise real compare() + evaluate_three_control_decision schema
    games: list[Game] = []
    panel: dict[int, tuple[Workload, Workload]] = {}
    fcs: dict[str, dict[int, Forecast]] = {
        k: {} for k in ("candidate", "ten", "matched", "b", "ten_return", "v3_740", "rotation")
    }
    gid = 22300001
    for season in (2023, 2024, 2025):
        for i in range(16):
            day = date(season, 11, 1) + timedelta(days=i * 5)
            mag = float(abs(rng.normal(8.0, 3.0)) + 2.0)
            ec, er = float(rng.normal(0.0, 2.0)), float(rng.normal(0.0, 6.0))
            for sgn in (1.0, -1.0):
                act = sgn * mag
                games.append(_make_game(gid, season, day, "H", "A", act))
                panel[gid] = (_make_workload([1, 2, 3, 4, 5]), _make_workload([6, 7, 8, 9, 10]))
                mc, mr = act + sgn * ec, act + sgn * er
                fcs["candidate"][gid] = Forecast(mc, float(1.0 / (1.0 + np.exp(-mc / 4.0))))
                for k in ("ten", "matched", "b", "ten_return", "v3_740", "rotation"):
                    fcs[k][gid] = Forecast(mr, float(1.0 / (1.0 + np.exp(-mr / 4.0))))
                gid += 1
    base = compare(games, fcs, panel, eligible=True)
    extra = {}
    for cohort, yrs in (("gold", (2023, 2024)), ("silver", (2025,))):
        rows = [g for g in games if g.season in yrs]
        yy = np.array([g.margin for g in rows])
        ww = np.array([g.week_monday_ord for g in rows], dtype=np.int64)
        cc = np.array([fcs["candidate"][g.game_id].margin for g in rows])
        tt = np.array([fcs["ten_return"][g.game_id].margin for g in rows])
        extra[cohort] = {
            "candidate_minus_ten_return": paired_bootstrap(yy, cc, tt, ww, draws=300, seed=535)
        }
    dec, _ = evaluate_three_control_decision(base, extra)
    assert dec == "offline_advance"
