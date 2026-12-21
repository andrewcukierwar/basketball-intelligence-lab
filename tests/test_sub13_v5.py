"""Tests for M12 v3 Iteration 4 (#746): Age-Adaptive v3-xRAPM-v5 & Competitive-Leverage Return-EB-v4."""

from __future__ import annotations

import math
from datetime import date, datetime, timezone
from typing import Any

import numpy as np
import pytest

from bil.data.sub13_reports import Report, _Block
from bil.evaluation.m12_panels import paired_bootstrap
from bil.evaluation.sub13_baseline import Forecast
from bil.evaluation.sub13_comparison import compare as compare_stress
from bil.evaluation.sub13_consensus_eval import evaluate_three_control_decision
from bil.evaluation.sub13_rotation import Game
from bil.evaluation.sub13_v5_eval import V5_MODES, select_v5_dev_candidate
from bil.models.sub13_minutes import Workload
from bil.models.sub13_v5 import (
    V5_FAMBAL50_WEIGHTS,
    V5_FAMBAL60_WEIGHTS,
    age_adaptive_lambda_multipliers,
    competitive_leverage_weight,
    return_eb_v4_minutes,
)
from bil.models.team_outcomes import BoxIndex


def _make_game(
    gid: int, season: int, day: date, margin: float, home: str = "H", away: str = "A"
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
        netdiff_slots=0.0,
        prior_netdiff_slots=0.0,
        pace_rolling=100.0,
    )


def test_competitive_leverage_weight_and_arm_weights() -> None:
    assert math.isclose(competitive_leverage_weight(0.0), 1.0, abs_tol=1e-12)
    assert math.isclose(competitive_leverage_weight(16.0), 0.5, abs_tol=1e-12)
    assert math.isclose(competitive_leverage_weight(-16.0), 0.5, abs_tol=1e-12)
    assert math.isclose(competitive_leverage_weight(32.0), 0.2, abs_tol=1e-12)
    with pytest.raises(ValueError, match="scale"):
        competitive_leverage_weight(5.0, scale=0.0)
    assert math.isclose(sum(V5_FAMBAL50_WEIGHTS.values()), 1.0, abs_tol=1e-12)
    assert math.isclose(sum(V5_FAMBAL60_WEIGHTS.values()), 1.0, abs_tol=1e-12)


def test_age_adaptive_lambda_multipliers_regimes_and_cap() -> None:
    cutoff = date(2022, 1, 1).toordinal()

    def birth_for_age(years: float) -> int:
        return round(cutoff - years * 365.25)

    pids = [1, 2, 3, 4, 5, 6]
    births = {
        1: birth_for_age(19.5),  # young: 4 yrs below 23.5 -> 1 + 4*(4/4) = 5.0
        2: cutoff - math.ceil(23.5 * 365.25),  # prime lower boundary (>= 23.5) -> 0.25
        3: birth_for_age(27.0),  # prime -> 0.25
        4: cutoff - math.floor(31.0 * 365.25),  # prime upper boundary (<= 31.0) -> 0.25
        5: birth_for_age(36.0),  # old: 5 yrs above 31 -> 1 + 3.5*(5/5) = 4.5
        6: birth_for_age(41.0),  # old capped at 6 yrs -> 1 + 3.5*(6/5) = 5.2
    }
    # Add player 7 with missing birthdate -> 1.0
    m = age_adaptive_lambda_multipliers([*pids, 7], births, cutoff)
    assert math.isclose(m[0], 5.0, abs_tol=0.02)
    assert math.isclose(m[1], 0.25, abs_tol=1e-9)
    assert math.isclose(m[2], 0.25, abs_tol=1e-9)
    assert math.isclose(m[3], 0.25, abs_tol=1e-9)
    assert math.isclose(m[4], 4.5, abs_tol=0.02)
    assert math.isclose(m[5], 5.2, abs_tol=1e-9)
    assert math.isclose(m[6], 1.0, abs_tol=1e-9)


def test_return_eb_v4_blowout_deweighting_and_strict_causality() -> None:
    """Blowouts should be downweighted in conditional minutes, and extending future games/margins
    must leave earlier projections bit-for-bit identical.
    """
    d0 = date(2021, 10, 20)
    index = BoxIndex()
    h_games, a_games = [], []
    reports: dict[int, Report] = {}
    margins_close_vs_blowout: dict[str, float] = {}
    for k in range(5):
        day_k = date.fromordinal(d0.toordinal() + k * 2)
        gid_k = 22100001 + k
        gs = f"{gid_k:010d}"
        h_games.append((day_k, gs))
        a_games.append((day_k, gs))
        # Games 0..2 are close (margin 4): starter pid=1 plays 38 min, bench pid=7 plays 8 min.
        # Games 3..4 are blowouts (margin 38): starter pid=1 plays 22 min, bench pid=7 plays 24 min.
        if k < 3:
            margins_close_vs_blowout[gs] = 4.0
            index.minutes[(gs, "H")] = {
                1: 38.0,
                2: 38.0,
                3: 38.0,
                4: 38.0,
                5: 38.0,
                6: 42.0,
                7: 8.0,
            }
        else:
            margins_close_vs_blowout[gs] = 38.0
            index.minutes[(gs, "H")] = {
                1: 22.0,
                2: 38.0,
                3: 38.0,
                4: 38.0,
                5: 38.0,
                6: 42.0,
                7: 24.0,
            }
        index.minutes[(gs, "A")] = {11: 40.0, 12: 40.0, 13: 40.0, 14: 40.0, 15: 40.0, 16: 40.0}
        ts = datetime(day_k.year, day_k.month, day_k.day, 18, 0, tzinfo=timezone.utc)
        reports[gid_k] = Report(
            day=day_k,
            origin=ts,
            published=ts,
            teams=("A", "H"),
            _blocks=(
                _Block(reason="reported", statuses=(), unmatched=0),
                _Block(reason="reported", statuses=(), unmatched=0),
            ),
        )
    index.team_games[(2021, "H")] = h_games
    index.team_games[(2021, "A")] = a_games

    day_now = date.fromordinal(d0.toordinal() + 10)
    gid_now = 22100050
    g_now = _make_game(gid_now, 2021, day_now, 3.0)
    ts_now = datetime(day_now.year, day_now.month, day_now.day, 18, 0, tzinfo=timezone.utc)
    reports[gid_now] = Report(
        day=day_now,
        origin=ts_now,
        published=ts_now,
        teams=("A", "H"),
        _blocks=(
            _Block(reason="reported", statuses=(), unmatched=0),
            _Block(reason="reported", statuses=((2, "probable"),), unmatched=0),
        ),
    )
    base_h = {1: 34.0, 2: 36.0, 3: 36.0, 4: 36.0, 5: 36.0, 6: 40.0, 7: 22.0}
    base_a = {11: 40.0, 12: 40.0, 13: 40.0, 14: 40.0, 15: 40.0, 16: 40.0}
    panel = {
        gid_now: (
            Workload(
                {"pure39": base_h, "out": base_h, "weighted": base_h, "return": base_h},
                "reported",
                0.0,
                0.0,
                0,
            ),
            Workload(
                {"pure39": base_a, "out": base_a, "weighted": base_a, "return": base_a},
                "reported",
                0.0,
                0.0,
                0,
            ),
        )
    }

    # Compare blowout-deweighted vs flat margins (uniform leverage)
    flat_margins = {gs: 10.0 for gs in margins_close_vs_blowout}
    mins_v4, _ = return_eb_v4_minutes(
        [g_now], panel, reports, index, {(gid_now, 2): "injury"}, margins_close_vs_blowout
    )
    mins_flat, _ = return_eb_v4_minutes(
        [g_now], panel, reports, index, {(gid_now, 2): "injury"}, flat_margins
    )
    # Starter pid=1 must get MORE projected minutes and garbage-time bench pid=7 LESS when blowouts are deweighted
    assert mins_v4[(gid_now, "H")][1] > mins_flat[(gid_now, "H")][1] + 2.0
    assert mins_v4[(gid_now, "H")][7] < mins_flat[(gid_now, "H")][7] - 2.0
    assert math.isclose(sum(mins_v4[(gid_now, "H")].values()), 240.0, abs_tol=1e-8)

    # Strict causality: even with box lines for g_now and g_fut present in the index,
    # mutating g_now's own margin and appending g_fut must NOT alter g_now's projected minutes!
    day_fut = date.fromordinal(day_now.toordinal() + 2)
    gid_fut = 22100051
    g_fut = _make_game(gid_fut, 2021, day_fut, 45.0)
    ts_fut = datetime(day_fut.year, day_fut.month, day_fut.day, 18, 0, tzinfo=timezone.utc)
    reports[gid_fut] = Report(
        day=day_fut,
        origin=ts_fut,
        published=ts_fut,
        teams=("A", "H"),
        _blocks=(
            _Block(reason="reported", statuses=(), unmatched=0),
            _Block(reason="reported", statuses=((2, "questionable"),), unmatched=0),
        ),
    )
    panel[gid_fut] = panel[gid_now]
    index.team_games[(2021, "H")].extend(
        [(day_now, g_now.game_id_str), (day_fut, g_fut.game_id_str)]
    )
    index.team_games[(2021, "A")].extend(
        [(day_now, g_now.game_id_str), (day_fut, g_fut.game_id_str)]
    )
    index.minutes[(g_now.game_id_str, "H")] = {
        1: 12.0,
        2: 38.0,
        3: 38.0,
        4: 38.0,
        5: 38.0,
        6: 38.0,
        7: 38.0,
    }
    index.minutes[(g_now.game_id_str, "A")] = {
        11: 40.0,
        12: 40.0,
        13: 40.0,
        14: 40.0,
        15: 40.0,
        16: 40.0,
    }
    index.minutes[(g_fut.game_id_str, "H")] = {1: 40.0, 2: 40.0, 3: 40.0, 4: 40.0, 5: 40.0, 6: 40.0}
    index.minutes[(g_fut.game_id_str, "A")] = {
        11: 40.0,
        12: 40.0,
        13: 40.0,
        14: 40.0,
        15: 40.0,
        16: 40.0,
    }
    ext_margins = {
        **margins_close_vs_blowout,
        g_now.game_id_str: 55.0,
        g_fut.game_id_str: 45.0,
    }
    mins_ext, _ = return_eb_v4_minutes(
        [g_now, g_fut],
        panel,
        reports,
        index,
        {(gid_now, 2): "injury", (gid_fut, 2): "gleague"},
        ext_margins,
    )
    assert mins_v4[(gid_now, "H")] == mins_ext[(gid_now, "H")]


def test_compute_v5_reproduces_v4_identically_under_v4_defaults(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify compute_v5_xrapm_suite reproduces compute_v4_xrapm_suite to 1e-12 when called
    with #744's defaults (day_hl=700, season_decay=0.80, max_season_age=6, unit age_mult).
    """
    from pathlib import Path

    from scipy import sparse

    from bil.models import sub13_v4 as v4
    from bil.models import sub13_v5 as v5
    from bil.models import sub13_xrapm as xrapm_base

    n_p = 10
    pids = list(range(101, 101 + n_p))
    p2i = {p: i for i, p in enumerate(pids)}
    dim = 2 * n_p + 9
    rng = np.random.default_rng(746)
    a_mat = rng.normal(0.0, 1.0, size=(60, dim))
    g_sp = sparse.csr_matrix(a_mat.T @ a_mat)
    bl = rng.normal(0.0, 2.0, size=dim)
    ba = rng.normal(0.0, 2.0, size=dim)
    bb = 0.5 * bl + 0.5 * ba
    d_blk = date(2020, 12, 20).toordinal()
    d_game = date(2021, 11, 15)
    first_seen = {p: d_blk for p in pids}
    blocks = {(2020, d_blk): (g_sp, bl, ba, bb, d_blk + 1)}

    monkeypatch.setattr(v4, "_build_shooter_skill_xpts_deltas", lambda _dr, _ss: {})
    monkeypatch.setattr(
        v4,
        "_load_panel_blocks_3target",
        lambda _pc, _x, _ss: (pids, p2i, first_seen, blocks, set()),
    )
    monkeypatch.setattr(xrapm_base, "build_player_spatial_shots", lambda _dr, _ss: {})
    monkeypatch.setattr(
        xrapm_base,
        "_load_auxiliary_priors",
        lambda _dr, _ls: ({p: date(1995, 1, 1).toordinal() for p in pids}, {}, {}, {}, {}),
    )
    monkeypatch.setattr(xrapm_base, "_load_player_events", lambda *_a, **_kw: [])
    monkeypatch.setattr(v4, "_load_full_matchups_11", lambda _dr, _ls: {})
    f_mat = rng.normal(0.0, 1.0, size=(n_p, 65))
    act_mask = np.ones(n_p, dtype=bool)
    monkeypatch.setattr(
        xrapm_base,
        "_build_causal_feature_snapshots",
        lambda _ap, _p2i, _fs, _ev, cutoffs, *_rest: {c: (f_mat, act_mask) for c in cutoffs},
    )
    monkeypatch.setattr(v4, "_append_unit_matchups_11", lambda _ap, _p2i, snaps, *_rest: snaps)
    w_o = rng.normal(0.0, 0.05, size=65)
    w_d = rng.normal(0.0, 0.05, size=65)
    monkeypatch.setattr(xrapm_base, "_fit_xspm_weights_for_season", lambda *_a, **_kw: (w_o, w_d))

    g = _make_game(22100100, 2021, d_game, 4.0)
    mins = {
        (g.game_id, "H"): {101: 48.0, 102: 48.0, 103: 48.0, 104: 48.0, 105: 48.0},
        (g.game_id, "A"): {106: 48.0, 107: 48.0, 108: 48.0, 109: 48.0, 110: 48.0},
    }
    idx = BoxIndex()
    s4, wn4, wo4, _ = v4.compute_v4_xrapm_suite([g], [g], mins, idx, Path("."), Path("."))
    s5_eq, wn5_eq, wo5_eq, _ = v5.compute_v5_xrapm_suite(
        [g],
        [g],
        mins,
        idx,
        Path("."),
        Path("."),
        day_hl=xrapm_base.XRAPM_DAY_HL,
        season_decay=xrapm_base.XRAPM_SEASON_DECAY,
        max_season_age=xrapm_base.XRAPM_MAX_SEASON_AGE,
        prime_mult=1.0,
        young_slope=0.0,
        old_slope=0.0,
    )
    for arm in v4.V4_XRAPM_ARMS:
        assert np.allclose(s4[arm], s5_eq[arm], atol=1e-12)
    assert math.isclose(wn4[g.game_id], wn5_eq[g.game_id], abs_tol=1e-12)
    assert math.isclose(wo4[g.game_id], wo5_eq[g.game_id], abs_tol=1e-12)

    # Also verify prime age-adaptive defaults (prime_mult=0.25) genuinely move the solution
    s5_age, _, _, _ = v5.compute_v5_xrapm_suite([g], [g], mins, idx, Path("."), Path("."))
    assert not np.allclose(s4["v3_xrapm_luck"], s5_age["v3_xrapm_luck"], atol=1e-6)


def test_select_v5_dev_candidate_and_three_control_stress_gate() -> None:
    rng = np.random.default_rng(746)
    n = 400
    y = rng.normal(2.0, 13.0, size=n)
    wks = np.repeat(np.arange(25), n // 25)
    p_rot = y + rng.normal(0.0, 13.20, size=n)
    p_740 = y + rng.normal(0.0, 13.09, size=n)
    p_742 = y + rng.normal(0.0, 13.06, size=n)
    p_744 = y + rng.normal(0.0, 13.03, size=n)
    p_50 = y + rng.normal(0.0, 12.92, size=n)
    p_60 = y + rng.normal(0.0, 12.90, size=n)

    def mk_sc(rmse: float, ll: float) -> dict[str, Any]:
        return {
            "margin_rmse": rmse,
            "win_log_loss": ll,
            "bias_pred_minus_actual": 0.12,
            "win_bias": 0.002,
        }

    scores = {
        "2021": {
            "rotation": mk_sc(13.77, 0.61),
            "v3_740": mk_sc(13.66, 0.60),
            "v3_742": mk_sc(13.63, 0.60),
            "v4_744": mk_sc(13.56, 0.595),
            "v5_fambal50_age": mk_sc(13.535, 0.593),
            "v5_fambal60_age": mk_sc(13.528, 0.592),
        },
        "2022": {
            "rotation": mk_sc(12.56, 0.63),
            "v3_740": mk_sc(12.48, 0.62),
            "v3_742": mk_sc(12.47, 0.62),
            "v4_744": mk_sc(12.48, 0.620),
            "v5_fambal50_age": mk_sc(12.475, 0.619),
            "v5_fambal60_age": mk_sc(12.478, 0.619),
        },
        "pooled": {
            "rotation": mk_sc(13.18, 0.620),
            "v3_740": mk_sc(13.085, 0.615),
            "v3_742": mk_sc(13.065, 0.614),
            "v4_744": mk_sc(13.032, 0.612),
            "v5_fambal50_age": mk_sc(13.016, 0.6104),
            "v5_fambal60_age": mk_sc(13.015, 0.6101),
        },
    }
    contrasts = {
        "pooled": {
            "v5_fambal50_age_minus_rotation": paired_bootstrap(
                y, p_50, p_rot, wks, draws=500, seed=535
            ),
            "v5_fambal50_age_minus_v3_740": paired_bootstrap(
                y, p_50, p_740, wks, draws=500, seed=535
            ),
            "v5_fambal50_age_minus_v3_742": paired_bootstrap(
                y, p_50, p_742, wks, draws=500, seed=535
            ),
            "v5_fambal50_age_minus_v4_744": paired_bootstrap(
                y, p_50, p_744, wks, draws=500, seed=535
            ),
            "v5_fambal60_age_minus_rotation": paired_bootstrap(
                y, p_60, p_rot, wks, draws=500, seed=535
            ),
            "v5_fambal60_age_minus_v3_740": paired_bootstrap(
                y, p_60, p_740, wks, draws=500, seed=535
            ),
            "v5_fambal60_age_minus_v3_742": paired_bootstrap(
                y, p_60, p_742, wks, draws=500, seed=535
            ),
            "v5_fambal60_age_minus_v4_744": paired_bootstrap(
                y, p_60, p_744, wks, draws=500, seed=535
            ),
        }
    }
    for m in V5_MODES:
        contrasts["pooled"][f"{m}_minus_rotation"]["ci95"] = [-0.24, -0.09]
        contrasts["pooled"][f"{m}_minus_v3_740"]["ci95"] = [-0.11, -0.02]
    winner, checks = select_v5_dev_candidate(scores, contrasts)
    assert winner == "v5_fambal60_age"
    assert checks["v5_fambal50_age"]["passed"] is True
    assert checks["v5_fambal60_age"]["passed"] is True

    # Real compare_stress -> evaluate_three_control_decision integration check (no synthetic keys!)
    games: list[Game] = []
    panel_s: dict[int, tuple[Workload, Workload]] = {}
    wk_w = Workload(
        {"pure39": {1: 240.0}, "out": {1: 240.0}, "weighted": {1: 240.0}, "return": {1: 240.0}},
        "reported",
        0.0,
        0.0,
        0,
    )
    ctrl_names = (
        "ten",
        "matched",
        "ten_return",
        "rotation",
        "v3_740",
        "v3_742",
        "v4_744",
        "candidate",
        "b",
    )
    ctrls: dict[str, dict[int, Forecast]] = {k: {} for k in ctrl_names}
    gid = 1
    for yr in (2023, 2024, 2025):
        for w in range(10):
            for k in range(4):
                day = date.fromordinal(date(yr, 11, 1).toordinal() + w * 7 + k)
                yv = float(rng.normal(2.0, 12.0))
                g = _make_game(gid, yr, day, yv)
                games.append(g)
                panel_s[gid] = (wk_w, wk_w)
                c_pred = yv * 0.55
                base_pred = yv * 0.35
                for nm in ctrl_names:
                    pm = c_pred if nm == "candidate" else base_pred
                    pr = 1.0 / (1.0 + math.exp(-0.15 * pm))
                    ctrls[nm][gid] = Forecast(pm, pr)
                gid += 1
    base_res = compare_stress(games, ctrls, panel_s, eligible=True)
    extra: dict[str, dict[str, Any]] = {}
    for sc_name, yrs_sc in (("gold", (2023, 2024)), ("silver", (2025,))):
        rows = [g for g in games if g.season in yrs_sc]
        ys = np.array([g.margin for g in rows])
        ws = np.array([g.week_monday_ord for g in rows])
        pc = np.array([ctrls["candidate"][g.game_id].margin for g in rows])
        ptr = np.array([ctrls["ten_return"][g.game_id].margin for g in rows])
        extra[sc_name] = {
            "candidate_minus_ten_return": paired_bootstrap(ys, pc, ptr, ws, draws=500, seed=535)
        }
    dec, _ = evaluate_three_control_decision(base_res, extra)
    assert dec in ("offline_advance", "retain")
