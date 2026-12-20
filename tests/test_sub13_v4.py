"""Tests for M12 v3 Iteration 3 (#744): Return-EB-v3, v3-xRAPM-v4 & Warm O/D Consensus."""

from __future__ import annotations

import math
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from bil.data.sub13_reports import Report, _Block
from bil.evaluation.m12_panels import paired_bootstrap
from bil.evaluation.sub13_baseline import Forecast
from bil.evaluation.sub13_comparison import compare as compare_stress
from bil.evaluation.sub13_consensus_eval import evaluate_three_control_decision
from bil.evaluation.sub13_rotation import Game
from bil.evaluation.sub13_v4_eval import (
    V4_MODES,
    select_v4_dev_candidate,
)
from bil.models.sub13_minutes import Workload
from bil.models.sub13_v4 import (
    V4_FAMBAL_WEIGHTS,
    _append_unit_matchups_11,
    _cho_solve_691,
    _verify_sha256,
    allocate_capped,
    classify_injury_reason,
    fit_v4_consensus_head,
    return_eb_v3_minutes,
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


def test_allocate_capped_enforces_40_minute_cap_and_sums_to_240() -> None:
    weights = {1: 38.0, 2: 36.0, 3: 34.0, 4: 26.0, 5: 22.0, 6: 18.0, 7: 14.0}
    alloc = allocate_capped(weights, cap=40.0)
    assert alloc is not None
    assert math.isclose(sum(alloc.values()), 240.0, abs_tol=1e-8)
    assert max(alloc.values()) <= 40.0 + 1e-9
    # Verify top player is capped at 40 instead of scaling linearly to ~48.5
    assert math.isclose(alloc[1], 40.0, abs_tol=1e-6)
    assert math.isclose(alloc[2], 40.0, abs_tol=1e-6)
    assert alloc[7] > 14.0


def test_classify_injury_reason_buckets() -> None:
    assert classify_injury_reason("G League - Two-Way") == "gleague"
    assert classify_injury_reason("G League - On Assignment") == "gleague"
    assert classify_injury_reason("Injury/Illness - N/A; Illness") == "illness"
    assert classify_injury_reason("Injury/Illness - Left Knee; Injury Management") == "mgmt_rest"
    assert classify_injury_reason("Return to Competition Reconditioning") == "mgmt_rest"
    assert classify_injury_reason("Not With Team") == "personal"
    assert classify_injury_reason("Injury/Illness - Left Ankle; Sprain") == "injury"


def test_return_eb_v3_causality_and_long_term_recovery() -> None:
    """Verify strictly causal EB updates (future games cannot alter earlier projections)
    and verify long-term returner recovery (>10 games missed) + DNP-CD suppression.
    """
    d0 = date(2021, 10, 20)
    index = BoxIndex()
    # Player 99 played 32 min/g in 2020 (within 450 days) but missed all of 2021's first 10 games.
    index.team_games[(2020, "H")] = [(date(2021, 5, 1), "0022000900")]
    index.minutes[("0022000900", "H")] = {
        99: 32.0,
        1: 30.0,
        2: 30.0,
        3: 30.0,
        4: 30.0,
        5: 30.0,
        6: 30.0,
        7: 28.0,
    }
    # 10 games in 2021 for H and A (player 7 missed last 2 games as healthy DNP-CD!)
    h_games, a_games = [], []
    reports: dict[int, Report] = {}
    for k in range(10):
        day_k = date.fromordinal(d0.toordinal() + k * 2)
        gid_k = 22100001 + k
        gs = f"{gid_k:010d}"
        h_games.append((day_k, gs))
        a_games.append((day_k, gs))
        # Player 7 sat games 8 & 9 without injury report (healthy DNP-CD)
        line_h = {1: 35.0, 2: 35.0, 3: 35.0, 4: 35.0, 5: 35.0, 6: 35.0}
        if k < 8:
            line_h[7] = 30.0
        else:
            line_h[6] = 65.0  # keep total 240
        index.minutes[(gs, "H")] = line_h
        index.minutes[(gs, "A")] = {11: 40.0, 12: 40.0, 13: 40.0, 14: 40.0, 15: 40.0, 16: 40.0}
        # Player 99 was listed 'out' on game 9's prior report!
        ts = datetime(day_k.year, day_k.month, day_k.day, 18, 0, tzinfo=timezone.utc)
        h_block = _Block(
            reason="reported",
            statuses=((99, "out"),) if k == 9 else (),
            unmatched=0,
        )
        a_block = _Block(reason="reported", statuses=(), unmatched=0)
        reports[gid_k] = Report(
            day=day_k,
            origin=ts,
            published=ts,
            teams=("A", "H"),
            _blocks=(a_block, h_block),
        )
    index.team_games[(2021, "H")] = h_games
    index.team_games[(2021, "A")] = a_games

    # Today's game (k=10): player 99 cleared (no longer 'out'!), player 1 is 'questionable'
    day_now = date.fromordinal(d0.toordinal() + 20)
    gid_now = 22100050
    g_now = _make_game(gid_now, 2021, day_now, 5.0)
    ts_now = datetime(day_now.year, day_now.month, day_now.day, 18, 0, tzinfo=timezone.utc)
    reports[gid_now] = Report(
        day=day_now,
        origin=ts_now,
        published=ts_now,
        teams=("A", "H"),
        _blocks=(
            _Block(reason="reported", statuses=(), unmatched=0),
            _Block(reason="reported", statuses=((1, "questionable"),), unmatched=0),
        ),
    )
    base_h = {1: 35.0, 2: 35.0, 3: 35.0, 4: 35.0, 5: 35.0, 6: 41.0, 7: 24.0}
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

    mins1, audit1 = return_eb_v3_minutes([g_now], panel, reports, index, {(gid_now, 1): "injury"})
    # Player 99 must be recovered into active minutes, and player 7 suppressed as DNP-CD!
    assert 99 in mins1[(gid_now, "H")] and mins1[(gid_now, "H")][99] > 15.0
    assert audit1["recovered_player_games"] == 1
    assert audit1["dnp_cd_suppressed"] >= 1
    assert math.isclose(sum(mins1[(gid_now, "H")].values()), 240.0, abs_tol=1e-8)

    # Causality check: adding a future game with mutated actual minutes must NOT change g_now!
    day_fut = date.fromordinal(day_now.toordinal() + 2)
    gid_fut = 22100051
    g_fut = _make_game(gid_fut, 2021, day_fut, -8.0)
    ts_fut = datetime(day_fut.year, day_fut.month, day_fut.day, 18, 0, tzinfo=timezone.utc)
    reports[gid_fut] = Report(
        day=day_fut,
        origin=ts_fut,
        published=ts_fut,
        teams=("A", "H"),
        _blocks=(
            _Block(reason="reported", statuses=(), unmatched=0),
            _Block(reason="reported", statuses=((1, "questionable"),), unmatched=0),
        ),
    )
    panel[gid_fut] = panel[gid_now]
    index.minutes[(g_fut.game_id_str, "H")] = {2: 48.0, 3: 48.0, 4: 48.0, 5: 48.0, 6: 48.0}
    mins2, _ = return_eb_v3_minutes(
        [g_now, g_fut], panel, reports, index, {(gid_now, 1): "injury", (gid_fut, 1): "gleague"}
    )
    assert mins1[(gid_now, "H")] == mins2[(gid_now, "H")]


def test_cho_solve_691_matches_dense_solve_and_fambal_weights_sum_to_one() -> None:
    rng = np.random.default_rng(535)
    a = rng.standard_normal((24, 24))
    g = a.T @ a + 5.0 * np.eye(24)
    rhs = rng.standard_normal((24, 3))
    sol_691 = _cho_solve_691(g, rhs)
    sol_ref = np.linalg.solve(g, rhs)
    assert np.max(np.abs(sol_691 - sol_ref)) < 1e-11
    assert math.isclose(sum(V4_FAMBAL_WEIGHTS.values()), 1.0, abs_tol=1e-12)


def test_unit_matchups_active_parity_and_sha_fail_closed(tmp_path: Path) -> None:
    # Active-player standardization must be invariant to adding inactive future players.
    n_act = 25
    pids_dev = list(range(1, n_act + 1))
    pids_str = list(range(1, n_act + 11))
    p2i_dev = {p: i for i, p in enumerate(pids_dev)}
    p2i_str = {p: i for i, p in enumerate(pids_str)}
    cutoff = date(2022, 1, 15).toordinal()
    d_ev = date(2022, 1, 10).toordinal()

    base_dev = {(2021, cutoff): (np.ones((n_act, 2)), np.ones(n_act, dtype=bool))}
    act_str = np.array([True] * n_act + [False] * 10, dtype=bool)
    base_str = {(2021, cutoff): (np.ones((n_act + 10, 2)), act_str)}
    events = [(2021, d_ev, 100 + p, p, (50.0,) * 33) for p in pids_dev]
    m_full = {
        (100 + p, p): np.array(
            [
                40.0,
                40.0 * (105.0 + p),
                40.0,
                40.0 * (0.15 + 0.005 * p),
                40.0,
                40.0 * (0.10 + 0.004 * p),
                40.0,
                10.0,
                15.0,
                15.0,
                10.0,
                5.0,
                10.0,
                3.0,
                8.0,
                2.0,
                40.0,
                4.0,
                40.0,
                3.0,
                40.0,
            ],
            dtype=np.float64,
        )
        for p in pids_dev
    }
    out_dev = _append_unit_matchups_11(
        pids_dev, p2i_dev, base_dev, events, [(2021, cutoff)], m_full
    )
    out_str = _append_unit_matchups_11(
        pids_str, p2i_str, base_str, events, [(2021, cutoff)], m_full
    )
    assert np.allclose(out_dev[(2021, cutoff)][0], out_str[(2021, cutoff)][0][:n_act], atol=1e-12)
    assert np.all(out_str[(2021, cutoff)][0][n_act:, 2:] == 0.0)

    bad = tmp_path / "bad.bin"
    bad.write_bytes(b"corrupted")
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        _verify_sha256(bad, "0" * 64)


def test_select_v4_dev_candidate_and_three_control_stress_gate() -> None:
    rng = np.random.default_rng(744)
    n = 400
    y = rng.normal(2.0, 13.0, size=n)
    wks = np.repeat(np.arange(25), n // 25)
    p_rot = y + rng.normal(0.0, 13.20, size=n)
    p_740 = y + rng.normal(0.0, 13.09, size=n)
    p_742 = y + rng.normal(0.0, 13.06, size=n)
    p_fb = y + rng.normal(0.0, 12.90, size=n)
    p_eq = y + rng.normal(0.0, 12.95, size=n)

    def mk_sc(rmse: float, ll: float) -> dict[str, Any]:
        return {
            "margin_rmse": rmse,
            "win_log_loss": ll,
            "bias_pred_minus_actual": 0.15,
            "win_bias": 0.002,
        }

    scores = {
        "2021": {
            "rotation": mk_sc(13.77, 0.61),
            "v3_740": mk_sc(13.66, 0.60),
            "v3_742": mk_sc(13.63, 0.60),
            "v4_fambal_od": mk_sc(13.55, 0.59),
            "v4_equal10_od": mk_sc(13.56, 0.59),
        },
        "2022": {
            "rotation": mk_sc(12.56, 0.63),
            "v3_740": mk_sc(12.48, 0.62),
            "v3_742": mk_sc(12.47, 0.62),
            "v4_fambal_od": mk_sc(12.49, 0.62),
            "v4_equal10_od": mk_sc(12.49, 0.62),
        },
        "pooled": {
            "rotation": mk_sc(13.18, 0.620),
            "v3_740": mk_sc(13.085, 0.615),
            "v3_742": mk_sc(13.065, 0.614),
            "v4_fambal_od": mk_sc(13.032, 0.611),
            "v4_equal10_od": mk_sc(13.034, 0.612),
        },
    }
    contrasts = {
        "pooled": {
            "v4_fambal_od_minus_rotation": paired_bootstrap(
                y, p_fb, p_rot, wks, draws=500, seed=535
            ),
            "v4_fambal_od_minus_v3_740": paired_bootstrap(y, p_fb, p_740, wks, draws=500, seed=535),
            "v4_fambal_od_minus_v3_742": paired_bootstrap(y, p_fb, p_742, wks, draws=500, seed=535),
            "v4_equal10_od_minus_rotation": paired_bootstrap(
                y, p_eq, p_rot, wks, draws=500, seed=535
            ),
            "v4_equal10_od_minus_v3_740": paired_bootstrap(
                y, p_eq, p_740, wks, draws=500, seed=535
            ),
            "v4_equal10_od_minus_v3_742": paired_bootstrap(
                y, p_eq, p_742, wks, draws=500, seed=535
            ),
        }
    }
    # Force deterministic negative upper CI using synthetic contrast from real paired_bootstrap schema
    for m in V4_MODES:
        contrasts["pooled"][f"{m}_minus_rotation"]["ci95"] = [-0.20, -0.05]
        contrasts["pooled"][f"{m}_minus_v3_740"]["ci95"] = [-0.09, -0.01]
    winner, checks = select_v4_dev_candidate(scores, contrasts)
    assert winner == "v4_fambal_od"
    assert checks["v4_fambal_od"]["passed"] is True
    assert checks["v4_equal10_od"]["passed"] is True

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
    ctrl_names = ("ten", "matched", "ten_return", "rotation", "v3_740", "v3_742", "candidate", "b")
    ctrls: dict[str, dict[int, Forecast]] = {k: {} for k in ctrl_names}
    gid = 1
    for yr in (2023, 2024, 2025):
        for w in range(10):
            for k in range(4):
                day = date(yr, 11, 1)
                day = date.fromordinal(day.toordinal() + w * 7 + k)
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


def test_fit_v4_consensus_head_runs_with_warm_net_and_od() -> None:
    rng = np.random.default_rng(744)
    pool: list[Game] = []
    panel: dict[int, tuple[Workload, Workload]] = {}
    wk_w = Workload(
        {"pure39": {1: 240.0}, "out": {1: 240.0}, "weighted": {1: 240.0}, "return": {1: 240.0}},
        "reported",
        10.0,
        10.0,
        0,
    )
    cons_net: dict[int, float] = {}
    warm_net: dict[int, float] = {}
    warm_od: dict[int, float] = {}
    lc_net: dict[int, float] = {}
    gid = 1
    for yr in (2015, 2016, 2021):
        for k in range(30):
            day = date.fromordinal(date(yr, 11, 1).toordinal() + k * 2)
            nd = float(rng.normal(0.0, 4.0))
            g = _make_game(gid, yr, day, nd + float(rng.normal(2.0, 10.0)))
            pool.append(g)
            if yr >= 2021:
                panel[gid] = (wk_w, wk_w)
            cons_net[gid] = nd
            if yr >= 2016:
                warm_net[gid] = nd * 1.05
                warm_od[gid] = float(rng.normal(0.0, 2.0))
            lc_net[gid] = float(rng.normal(0.0, 1.0))
            gid += 1
    fcs = fit_v4_consensus_head(
        pool, panel, cons_net, lc_net, warm_v3_net=warm_net, warm_v3_od_asym=warm_od
    )
    assert len(fcs) == len(pool)
    assert all(math.isfinite(f.margin) and 0.0 < f.probability < 1.0 for f in fcs.values())


def test_load_panel_blocks_3target_real_manifest_key_format(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exercise _load_panel_blocks_3target with the real panel-cache-v2 '2014' string key format."""
    import hashlib
    import json

    import bil.evaluation.sub13_shotquality as sq
    from bil.models.sub13_v4 import _load_panel_blocks_3target

    npz_path = tmp_path / "season_2014.npz"
    n_seg = 4
    np.savez(
        npz_path,
        regular=np.array([True, True, True, True]),
        known_ord=np.array([735550, 735550, 735552, 735552], dtype=np.int64),
        game_code=np.array([21400001, 21400001, 21400002, 21400002], dtype=np.int64),
        possession_seq=np.array([1, 2, 1, 2], dtype=np.int64),
        seg_offense=np.array(
            [
                [10, 11, 12, 13, 14],
                [20, 21, 22, 23, 24],
                [10, 11, 12, 13, 14],
                [20, 21, 22, 23, 24],
            ],
            dtype=np.int64,
        ),
        seg_defense=np.array(
            [
                [20, 21, 22, 23, 24],
                [10, 11, 12, 13, 14],
                [20, 21, 22, 23, 24],
                [10, 11, 12, 13, 14],
            ],
            dtype=np.int64,
        ),
        seg_possession=np.arange(n_seg, dtype=np.int64),
        seg_share=np.array([1.0, 1.0, 1.0, 1.0], dtype=np.float64),
        y_pp100=np.array([200.0, 0.0, 300.0, 100.0], dtype=np.float64),
        y_luck_pp100=np.array([180.0, 10.0, 270.0, 110.0], dtype=np.float64),
        context=np.zeros((n_seg, 8), dtype=np.float64),
    )
    npz_sha = hashlib.sha256(npz_path.read_bytes()).hexdigest()
    manifest_bytes = json.dumps(
        {"seasons": {"2014": {"file": "season_2014.npz", "sha256": npz_sha}}}
    ).encode("utf-8")
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_bytes(manifest_bytes)
    manifest_sha = hashlib.sha256(manifest_bytes).hexdigest()
    monkeypatch.setattr(sq, "PANEL_CACHE_MANIFEST_SHA256", manifest_sha)

    xpts = {2014: {(21400001, 1): -50.0, (21400002, 1): 40.0}}
    pids, p2i, first_seen, blocks, starters = _load_panel_blocks_3target(tmp_path, xpts, [2014])
    assert len(pids) == 10
    assert p2i[10] == 0
    assert first_seen[10] == 735551
    assert len(blocks) == 1
    assert (21400001, 10) in starters
    g_sp, b_luck, b_act, b_blend, max_m = next(iter(blocks.values()))
    assert g_sp.shape == (2 * len(pids) + 9, 2 * len(pids) + 9)
    assert max_m == 735553
    # Verify y_blend50 incorporates xpts delta (differs from actual RHS)
    assert not np.allclose(b_act, b_blend)
    assert not np.allclose(b_luck, b_act)
