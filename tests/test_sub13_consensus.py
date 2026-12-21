"""Synthetic unit, invariant, and future-leakage mutation tests for #740 v3 consensus."""

from __future__ import annotations

import math
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pytest

from bil.data.sub13_reports import Report, _Block
from bil.evaluation.m11_ratings import RatingSnapshot
from bil.evaluation.m12_panels import paired_bootstrap
from bil.evaluation.sub13_comparison import compare
from bil.evaluation.sub13_consensus_eval import (
    evaluate_three_control_decision,
    select_dev_candidate,
)
from bil.evaluation.sub13_rotation import Forecast, Game
from bil.evaluation.sub13_shotquality import _verify_sha256, simplify_action, solve_daily_od_srs
from bil.models.sub13_consensus import (
    compute_arm_slot_diffs,
    consensus_netdiff,
    fit_unified_consensus_head,
    return_eb_minutes,
)
from bil.models.sub13_minutes import Workload
from bil.models.team_outcomes import BoxIndex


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


def _make_report(
    day: date, away: str, home: str, away_st: dict[int, str], home_st: dict[int, str]
) -> Report:
    ts = datetime(day.year, day.month, day.day, 22, 0, tzinfo=timezone.utc)
    return Report(
        day=day,
        origin=ts,
        published=ts,
        teams=(away, home),
        _blocks=(
            _Block("reported", tuple(sorted(away_st.items())), 0),
            _Block("reported", tuple(sorted(home_st.items())), 0),
        ),
    )


def test_return_eb_minutes_sum_to_240_and_strictly_causal() -> None:
    """Changing future box outcomes must not change earlier Return-EB minutes."""
    h_players = [1, 2, 3, 4, 5, 6]
    a_players = [11, 12, 13, 14, 15, 16]
    g1 = _make_game(22100001, 2021, date(2021, 11, 1), "H", "A", 5.0)
    g2 = _make_game(22100002, 2021, date(2021, 11, 2), "H", "A", -3.0)
    g3 = _make_game(22100003, 2021, date(2021, 11, 5), "H", "A", 7.0)
    games = [g1, g2, g3]
    panel = {g.game_id: (_make_workload(h_players), _make_workload(a_players)) for g in games}
    reports = {
        g.game_id: _make_report(
            g.day, "A", "H", {11: "probable"}, {1: "doubtful", 2: "questionable"}
        )
        for g in games
    }

    idx1 = BoxIndex(
        team_games={},
        minutes={
            (g1.game_id_str, "H"): {2: 30.0, 3: 30.0},  # player 1 (doubtful) did NOT play
            (g1.game_id_str, "A"): {11: 30.0, 12: 30.0},
            (g2.game_id_str, "H"): {1: 30.0, 2: 30.0},  # day 2 outcome
            (g2.game_id_str, "A"): {11: 30.0},
            (g3.game_id_str, "H"): {1: 30.0},
            (g3.game_id_str, "A"): {11: 30.0},
        },
        player_days={},
        player_teams={},
    )
    # Mutate g2 and g3 box outcomes completely — g1 and g2 predictions must NOT change for g1!
    idx2 = BoxIndex(
        team_games={},
        minutes={
            (g1.game_id_str, "H"): {2: 30.0, 3: 30.0},
            (g1.game_id_str, "A"): {11: 30.0, 12: 30.0},
            (g2.game_id_str, "H"): {},  # flipped g2
            (g2.game_id_str, "A"): {},
            (g3.game_id_str, "H"): {},  # flipped g3
            (g3.game_id_str, "A"): {},
        },
        player_days={},
        player_teams={},
    )
    m1, rates1 = return_eb_minutes(games, panel, reports, idx1, prior_n=10.0)
    m2, _ = return_eb_minutes(games, panel, reports, idx2, prior_n=10.0)

    # Every team-game must sum to 240 and obey 48-minute cap.
    for rot in m1.values():
        assert math.isclose(math.fsum(rot.values()), 240.0, abs_tol=1e-8)
        assert all(0.0 <= v <= 48.0 + 1e-9 for v in rot.values())

    # Strict causality: g1 (day 1) and g2 (day 2, since g1 matures on day 2 so known_ord == day2 is NOT < day2)
    # must be identical under future mutations!
    assert m1[(g1.game_id, "H")] == m2[(g1.game_id, "H")]
    assert m1[(g2.game_id, "H")] == m2[(g2.game_id, "H")]
    # g3 (day 5) MUST reflect the g2 mutation!
    assert m1[(g3.game_id, "H")][1] != m2[(g3.game_id, "H")][1]
    assert rates1["doubtful"] < 0.4


def test_consensus_netdiff_and_head_strictly_causal() -> None:
    """Mutating future margins must not change earlier consensus netdiffs or head forecasts."""
    rng = np.random.default_rng(7)
    pool: list[Game] = []
    panel: dict[int, tuple[Workload, Workload]] = {}
    h_p, a_p = [1, 2, 3, 4, 5], [6, 7, 8, 9, 10]
    gid = 21900001
    for season in (2019, 2020, 2021, 2022):
        base_day = date(season, 11, 1)
        for k in range(60):
            day = date.fromordinal(base_day.toordinal() + k)
            nd = float(rng.normal(0.0, 5.0))
            margin = 0.85 * nd + 2.0 + float(rng.normal(0.0, 8.0))
            g = _make_game(
                gid, season, day, "H" if k % 2 == 0 else "A", "A" if k % 2 == 0 else "H", margin, nd
            )
            pool.append(g)
            if season >= 2021:
                panel[g.game_id] = (_make_workload(h_p, lost=10.0), _make_workload(a_p, lost=20.0))
            gid += 1

    avail_a = [g for g in pool if g.season >= 2021]
    arm_diffs = {
        "a1": np.array([g.netdiff_slots * 1.1 + float(rng.normal(0, 0.5)) for g in avail_a]),
        "a2": np.array([g.netdiff_slots * 0.9 + float(rng.normal(0, 0.5)) for g in avail_a]),
    }

    # Mutate all 2022 margins drastically
    pool_mut = [replace(g, margin=-g.margin + 50.0) if g.season == 2022 else g for g in pool]
    avail_mut = [g for g in pool_mut if g.season >= 2021]

    c1 = consensus_netdiff(pool, avail_a, arm_diffs, ("a1", "a2"), w684=0.15, precision_gamma=0.25)
    c2 = consensus_netdiff(
        pool_mut, avail_mut, arm_diffs, ("a1", "a2"), w684=0.15, precision_gamma=0.25
    )
    for g in pool:
        if g.season <= 2021:
            assert math.isclose(c1[g.game_id], c2[g.game_id], abs_tol=1e-12)

    lc_map = {g.game_id: float(rng.normal(0.0, 1.0)) for g in pool}
    fc1 = fit_unified_consensus_head(pool, panel, c1, lc_map)
    fc2 = fit_unified_consensus_head(pool_mut, panel, c2, lc_map)
    for g in pool:
        if g.season <= 2021:
            assert math.isclose(fc1[g.game_id].margin, fc2[g.game_id].margin, abs_tol=1e-12)
            assert math.isclose(
                fc1[g.game_id].probability, fc2[g.game_id].probability, abs_tol=1e-12
            )


def test_solve_daily_od_srs_strictly_causal_and_recovers_strong_team() -> None:
    """Daily O/D SRS uses strictly earlier matured games and ranks stronger teams higher."""
    true_off = {"T0": 8.0, "T1": 2.0, "T2": -2.0, "T3": -8.0}
    games: list[Game] = []
    y_ho: list[float] = []
    y_ao: list[float] = []
    gid = 22100001
    day0 = date(2021, 11, 1).toordinal()
    for d in range(30):
        day = date.fromordinal(day0 + d)
        for h, a in (("T0", "T3"), ("T1", "T2")):
            games.append(_make_game(gid, 2021, day, h, a, true_off[h] - true_off[a]))
            y_ho.append(110.0 + true_off[h])
            y_ao.append(110.0 + true_off[a])
            gid += 1
    srs = solve_daily_od_srs(games, np.array(y_ho), np.array(y_ao))
    # First day must be 0.0 (no prior games)
    assert srs[games[0].game_id] == 0.0
    # Final day must clearly favor T0 over T3
    assert srs[games[-2].game_id] > 5.0

    # Mutate final day targets -> earlier day predictions must be byte-identical
    y_ho_mut = list(y_ho)
    y_ho_mut[-1] = -999.0
    y_ho_mut[-2] = -999.0
    srs_mut = solve_daily_od_srs(games, np.array(y_ho_mut), np.array(y_ao))
    for g in games[:-2]:
        assert srs[g.game_id] == srs_mut[g.game_id]


def test_compute_arm_slot_diffs_applies_game_cold_prior() -> None:
    class _DummyAdapter:
        model_id = "dummy"
        config_hash = "0" * 64

        def snapshot(self, season: int, day: date) -> RatingSnapshot:
            return RatingSnapshot(
                model_id=self.model_id,
                config_hash=self.config_hash,
                as_of_date=day,
                season=season,
                player_id=np.array([1], dtype=np.int64),
                o_impact=np.array([2.0]),
                d_impact=np.array([1.0]),
                cold=(-1.0, -1.0),
                game_cold=-3.0,
            )

    g = _make_game(22100001, 2021, date(2021, 11, 1), "H", "A", 4.0)
    mins = {(g.game_id, "H"): {1: 48.0, 2: 192.0}, (g.game_id, "A"): {9: 240.0}}
    diffs = compute_arm_slot_diffs([g], mins, {"dummy": _DummyAdapter()}, ("dummy",))
    # Uses sn.team().cold == game_cold == -3.0: H = 1*3 + 4*(-3) = -9; A = 5*(-3) = -15; diff = +6.0
    assert math.isclose(float(diffs["dummy"][0]), 6.0, abs_tol=1e-12)


def test_simplify_action_and_dev_selection_with_real_bootstrap(tmp_path) -> None:
    assert simplify_action("Driving Finger Roll Layup Shot") == "drive_layup"
    assert simplify_action("Step Back Jump shot") == "stepback"
    assert simplify_action("Cutting Dunk Shot") == "dunk"

    # Verify _verify_sha256 fails closed on mismatch
    f = tmp_path / "pin.bin"
    f.write_bytes(b"hello")
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        _verify_sha256(f, "0" * 64, "test_pin")

    # Build real paired_bootstrap outputs (catches any key-schema mismatch like B1)
    rng = np.random.default_rng(11)
    y = rng.normal(0.0, 12.0, size=200)
    weeks = np.repeat(np.arange(20, dtype=np.int64), 10)
    p_rot = y + rng.normal(0.0, 12.0, size=200)
    p_core6 = y + rng.normal(0.0, 9.0, size=200)
    p_all10 = y + rng.normal(0.0, 9.5, size=200)
    boot_core6 = paired_bootstrap(y, p_core6, p_rot, weeks, draws=500, seed=535)
    boot_all10 = paired_bootstrap(y, p_all10, p_rot, weeks, draws=500, seed=535)
    assert boot_core6["ci95"][1] < 0.0

    scores = {
        "2021": {
            "rotation": {"margin_rmse": 13.77},
            "core6_eb_lc": {"margin_rmse": 13.66},
            "all10_prec_eb_lc": {"margin_rmse": 13.67},
        },
        "2022": {
            "rotation": {"margin_rmse": 12.56},
            "core6_eb_lc": {"margin_rmse": 12.48},
            "all10_prec_eb_lc": {"margin_rmse": 12.49},
        },
        "pooled": {
            "rotation": {
                "margin_rmse": 13.18,
                "win_log_loss": 0.620,
                "bias_pred_minus_actual": 0.2,
                "win_bias": 0.002,
            },
            "core6_eb_lc": {
                "margin_rmse": 13.08,
                "win_log_loss": 0.615,
                "bias_pred_minus_actual": 0.2,
                "win_bias": 0.001,
            },
            "all10_prec_eb_lc": {
                "margin_rmse": 13.09,
                "win_log_loss": 0.616,
                "bias_pred_minus_actual": 0.2,
                "win_bias": 0.001,
            },
        },
    }
    contrasts = {
        "pooled": {
            "core6_eb_lc_minus_rotation": boot_core6,
            "all10_prec_eb_lc_minus_rotation": boot_all10,
        }
    }
    chosen, checks = select_dev_candidate(scores, contrasts)
    assert chosen == "core6_eb_lc"
    assert checks["core6_eb_lc"]["passed"] is True
    assert checks["all10_prec_eb_lc"]["passed"] is True

    # Fail CI check -> excluded
    contrasts["pooled"]["core6_eb_lc_minus_rotation"] = {
        **boot_core6,
        "ci95": [-0.05, 0.001],
    }
    chosen2, checks2 = select_dev_candidate(scores, contrasts)
    assert chosen2 == "all10_prec_eb_lc"
    assert checks2["core6_eb_lc"]["passed"] is False

    # Invalid prior_n fails closed
    with pytest.raises(ValueError):
        return_eb_minutes([], {}, {}, BoxIndex({}, {}, {}, {}), prior_n=0.0)


def test_three_control_stress_decision_gates_ten_return() -> None:
    """Real compare() + paired_bootstrap() output exercises exact schema and ten_return gate."""
    rng = np.random.default_rng(740)
    games: list[Game] = []
    panel: dict[int, tuple[Workload, Workload]] = {}
    forecasts: dict[str, dict[int, Forecast]] = {
        k: {} for k in ("candidate", "ten", "matched", "b", "ten_return")
    }
    gid = 22300001
    for season in (2023, 2024, 2025):
        base_day = date(season, 11, 1)
        for i in range(20):
            day = base_day + timedelta(days=i * 5)
            mag = float(abs(rng.normal(8.0, 4.0)) + 2.0)
            e_cand = float(rng.normal(0.0, 2.0))
            e_ctrl = float(rng.normal(0.0, 6.0))
            for sign in (1.0, -1.0):
                actual = sign * mag
                g = _make_game(gid, season, day, "H", "A", actual)
                games.append(g)
                panel[gid] = (
                    _make_workload([1, 2, 3, 4, 5]),
                    _make_workload([6, 7, 8, 9, 10]),
                )
                m_cand = actual + sign * e_cand
                m_ctrl = actual + sign * e_ctrl
                p_cand = float(1.0 / (1.0 + np.exp(-m_cand / 4.0)))
                p_ctrl = float(1.0 / (1.0 + np.exp(-m_ctrl / 4.0)))
                forecasts["candidate"][gid] = Forecast(margin=m_cand, probability=p_cand)
                for k in ("ten", "matched", "b", "ten_return"):
                    forecasts[k][gid] = Forecast(margin=m_ctrl, probability=p_ctrl)
                gid += 1

    base = compare(games, forecasts, panel, eligible=True)
    # Exercise exact stress-summary print path (B2)
    for k in ("candidate", "ten", "matched", "ten_return", "b"):
        assert isinstance(base["scopes"]["all"]["scores"][k]["margin_rmse"], float)

    extra_pass: dict[str, dict[str, object]] = {}
    for cohort, years in (("gold", (2023, 2024)), ("silver", (2025,))):
        rows = [g for g in games if g.season in years]
        y = np.array([g.margin for g in rows])
        weeks = np.array([g.week_monday_ord for g in rows], dtype=np.int64)
        c_arr = np.array([forecasts["candidate"][g.game_id].margin for g in rows])
        tr_arr = np.array([forecasts["ten_return"][g.game_id].margin for g in rows])
        extra_pass[cohort] = {
            "candidate_minus_ten_return": paired_bootstrap(
                y, c_arr, tr_arr, weeks, draws=400, seed=535
            )
        }

    dec_pass, gates_pass = evaluate_three_control_decision(base, extra_pass)
    assert dec_pass == "offline_advance"
    assert gates_pass["gold"]["ten_return"]["passed"] is True
    assert gates_pass["silver"]["ten_return"]["passed"] is True

    # Now make ten_return equal to candidate on silver -> ten_return hurdle fails alone
    forecasts_tie = {
        **forecasts,
        "ten_return": {
            g.game_id: (
                forecasts["candidate"][g.game_id]
                if g.season == 2025
                else forecasts["ten_return"][g.game_id]
            )
            for g in games
        },
    }
    base_tie = compare(games, forecasts_tie, panel, eligible=True)
    extra_tie = dict(extra_pass)
    silver_rows = [g for g in games if g.season == 2025]
    y_s = np.array([g.margin for g in silver_rows])
    w_s = np.array([g.week_monday_ord for g in silver_rows], dtype=np.int64)
    c_s = np.array([forecasts_tie["candidate"][g.game_id].margin for g in silver_rows])
    extra_tie["silver"] = {
        "candidate_minus_ten_return": paired_bootstrap(y_s, c_s, c_s, w_s, draws=400, seed=535)
    }
    dec_fail, gates_fail = evaluate_three_control_decision(base_tie, extra_tie)
    assert dec_fail == "retain"
    assert gates_fail["silver"]["ten"]["passed"] is True
    assert gates_fail["silver"]["matched"]["passed"] is True
    assert gates_fail["silver"]["ten_return"]["passed"] is False


def test_lc_xortg_key_mismatch_fails_closed() -> None:
    g = _make_game(22100001, 2021, date(2021, 11, 1), "H", "A", 4.0)
    panel = {g.game_id: (_make_workload([1, 2, 3, 4, 5]), _make_workload([6, 7, 8, 9, 10]))}
    with pytest.raises(ValueError, match="lc_xortg_net keys"):
        fit_unified_consensus_head([g], panel, {g.game_id: 0.0}, {})
