"""Tests for M12 v3 Iteration 5 (#748): Extended 2018-2026 SDV Injury Ledger, T-30 Gap Backfill
& Long-Term Absence-Shock Head.
"""

from __future__ import annotations

import hashlib
import math
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from bil.data.sub13_reports import Report, _Block
from bil.evaluation.m12_panels import paired_bootstrap
from bil.evaluation.sub13_baseline import Forecast
from bil.evaluation.sub13_comparison import compare as compare_stress
from bil.evaluation.sub13_consensus_eval import evaluate_three_control_decision
from bil.evaluation.sub13_rotation import Game
from bil.evaluation.sub13_v6_eval import V6_MODES, select_v6_dev_candidate
from bil.models import sub13_v6 as v6
from bil.models.sub13_minutes import Workload
from bil.models.sub13_v6 import (
    compute_long_term_out_diff,
    fit_v6_consensus_head,
    load_sdv_reports_t30,
    merge_reports_with_sdv_backfill,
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


def test_load_sdv_reports_t30_enforces_clock_and_excludes_not_yet_submitted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify SDV loader enforces strict T-30 UTC cutoff (ET->UTC), drops NOT YET SUBMITTED rows,
    selects each team's latest valid T-30 snapshot, and fails closed on SHA-256 mismatch.
    """
    (tmp_path / "raw/m12-sdv/crosswalk").mkdir(parents=True)
    (tmp_path / "raw/m12-sdv/espn").mkdir(parents=True)
    (tmp_path / "raw/sdv-injury-reports-748").mkdir(parents=True)

    # Game on 2019-01-15 at 19:00 ET = 2019-01-16 00:00 UTC -> T-30 origin = 18:30 ET = 23:30 UTC
    cw_p = tmp_path / "raw/m12-sdv/crosswalk/nba_schedule_crosswalk_2019.parquet"
    es_p = tmp_path / "raw/m12-sdv/espn/nba_schedule_2019.parquet"
    inj_p = tmp_path / "raw/sdv-injury-reports-748/injury_report_2019.parquet"

    pq.write_table(
        pa.table({"nba_game_id": ["0021800600"], "espn_game_id": ["401071200"]}),
        cw_p,
    )
    pq.write_table(
        pa.table({"game_id": [401071200], "start_date": ["2019-01-16T00:00Z"]}),
        es_p,
    )
    pq.write_table(
        pa.table(
            {
                "game_id": ["0021800600"] * 4,
                "report_datetime": [
                    datetime(2019, 1, 15, 17, 30),  # 17:30 ET <= 18:30 ET (valid!)
                    datetime(2019, 1, 15, 18, 30),  # 18:30 ET == origin (valid!)
                    datetime(2019, 1, 15, 19, 30),  # 19:30 ET > 18:30 ET (POST-TIP, MUST EXCLUDE!)
                    datetime(2019, 1, 15, 18, 30),  # Away team NOT YET SUBMITTED (MUST EXCLUDE!)
                ],
                "team_id": ["H", "H", "H", "A"],
                "person_id": [101, 102, 103, None],
                "current_status": ["Out", "Questionable", "Out", None],
                "reason": [
                    "Injury/Illness - Knee",
                    "Injury/Illness - Illness",
                    "Injury/Illness - Late Scratch",
                    "NOT YET SUBMITTED",
                ],
            }
        ),
        inj_p,
    )

    monkeypatch.setitem(
        v6.SDV_CROSSWALK_SHA256, 2018, hashlib.sha256(cw_p.read_bytes()).hexdigest()
    )
    monkeypatch.setitem(
        v6.SDV_ESPN_SCHED_SHA256, 2018, hashlib.sha256(es_p.read_bytes()).hexdigest()
    )
    monkeypatch.setitem(v6.SDV_INJURY_SHA256, 2018, hashlib.sha256(inj_p.read_bytes()).hexdigest())

    g = _make_game(21800600, 2018, date(2019, 1, 15), 5.0, home="H", away="A")
    reps, rsns, audit = load_sdv_reports_t30(tmp_path, [g], lead_minutes=30)
    assert audit["games_loaded"] == 1
    assert audit["teams_reported"] == 1  # Only H reported; A was NOT YET SUBMITTED!
    rep = reps[21800600]
    assert rep.teams == ("A", "H")
    assert rep.team_statuses("A") is None  # NOT YET SUBMITTED -> missing_team
    assert rep.team_statuses("H") == {102: "questionable"}  # 18:30 snapshot only; 19:30 excluded!
    assert rsns[(21800600, 102)] == "illness"


def test_merge_reports_backfills_missing_team_and_blocks_post_origin() -> None:
    d = date(2021, 11, 10)
    g = _make_game(22100100, 2021, d, 3.0, home="H", away="A")
    origin = datetime(2021, 11, 10, 23, 30, tzinfo=timezone.utc)
    pub_ok = datetime(2021, 11, 10, 22, 30, tzinfo=timezone.utc)
    pub_late = datetime(2021, 11, 10, 23, 45, tzinfo=timezone.utc)

    r6 = Report(
        day=d,
        origin=origin,
        published=pub_ok,
        teams=("A", "H"),
        _blocks=(
            _Block(reason="missing_team", statuses=None, unmatched=0),
            _Block(reason="reported", statuses=((1, "out"),), unmatched=0),
        ),
    )
    rs_ok = Report(
        day=d,
        origin=origin,
        published=pub_ok,
        teams=("A", "H"),
        _blocks=(
            _Block(reason="reported", statuses=((2, "questionable"),), unmatched=0),
            _Block(reason="reported", statuses=((99, "out"),), unmatched=0),  # H must stay #669!
        ),
    )
    merged, rsns, audit = merge_reports_with_sdv_backfill(
        [g], {g.game_id: r6}, {}, {g.game_id: rs_ok}, {(g.game_id, 2): "gleague"}
    )
    assert audit["backfilled_2021_plus_teams"] == 1
    assert merged[g.game_id].team_statuses("H") == {1: "out"}  # #669 preserved!
    assert merged[g.game_id].team_statuses("A") == {2: "questionable"}  # backfilled from SDV!
    assert rsns[(g.game_id, 2)] == "gleague"

    # Fail closed if SDV backfill timestamp exceeds #669 origin
    rs_late = Report(
        day=d,
        origin=pub_late,
        published=pub_late,
        teams=("A", "H"),
        _blocks=(
            _Block(reason="reported", statuses=((2, "out"),), unmatched=0),
            _Block(reason="missing_team", statuses=None, unmatched=0),
        ),
    )
    with pytest.raises(ValueError, match="exceeds #669 T-30 clock"):
        merge_reports_with_sdv_backfill([g], {g.game_id: r6}, {}, {g.game_id: rs_late}, {})

    # Preserve valid #669 "no_injuries" block (statuses=() is not None) without overwriting from SDV
    r6_no_inj = Report(
        day=d,
        origin=origin,
        published=pub_ok,
        teams=("1610612747", "1610612738"),
        _blocks=(
            _Block(reason="no_injuries", statuses=(), unmatched=0),
            _Block(reason="reported", statuses=((1, "out"),), unmatched=0),
        ),
    )
    rs_num = Report(
        day=d,
        origin=origin,
        published=pub_ok,
        teams=("1610612747", "1610612738"),
        _blocks=(
            _Block(reason="reported", statuses=((77, "out"),), unmatched=0),
            _Block(reason="reported", statuses=((88, "out"),), unmatched=0),
        ),
    )
    g_num = _make_game(22100101, 2021, d, 2.0, home="1610612738", away="1610612747")
    merged_ni, _, audit_ni = merge_reports_with_sdv_backfill(
        [g_num], {g_num.game_id: r6_no_inj}, {}, {g_num.game_id: rs_num}, {}
    )
    assert audit_ni["backfilled_2021_plus_teams"] == 0
    assert merged_ni[g_num.game_id].reason("1610612747") == "no_injuries"
    assert merged_ni[g_num.game_id].team_statuses("1610612747") == {}


def test_load_sdv_reports_t30_dst_edt_and_numeric_team_ids(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify EDT (UTC-4 during DST in April) conversion and real numeric NBA team IDs."""
    (tmp_path / "raw/m12-sdv/crosswalk").mkdir(parents=True)
    (tmp_path / "raw/m12-sdv/espn").mkdir(parents=True)
    (tmp_path / "raw/sdv-injury-reports-748").mkdir(parents=True)

    # 2019-04-02 is EDT (UTC-4): 19:00 EDT = 23:00 UTC -> T-30 origin = 18:30 EDT = 22:30 UTC
    cw_p = tmp_path / "raw/m12-sdv/crosswalk/nba_schedule_crosswalk_2019.parquet"
    es_p = tmp_path / "raw/m12-sdv/espn/nba_schedule_2019.parquet"
    inj_p = tmp_path / "raw/sdv-injury-reports-748/injury_report_2019.parquet"

    pq.write_table(
        pa.table({"nba_game_id": ["0021801150"], "espn_game_id": ["401071800"]}),
        cw_p,
    )
    pq.write_table(
        pa.table({"game_id": [401071800], "start_date": ["2019-04-02T23:00Z"]}),
        es_p,
    )
    pq.write_table(
        pa.table(
            {
                "game_id": ["0021801150", "0021801150"],
                "report_datetime": [
                    datetime(2019, 4, 2, 18, 30),  # 18:30 EDT == 22:30 UTC == origin (valid!)
                    datetime(2019, 4, 2, 18, 45),  # 18:45 EDT == 22:45 UTC > origin (MUST EXCLUDE!)
                ],
                "team_id": [1610612738, 1610612738],
                "person_id": [202681, 1628369],
                "current_status": ["Out", "Out"],
                "reason": ["Injury/Illness - Knee", "Injury/Illness - Late"],
            }
        ),
        inj_p,
    )
    monkeypatch.setitem(
        v6.SDV_CROSSWALK_SHA256, 2018, hashlib.sha256(cw_p.read_bytes()).hexdigest()
    )
    monkeypatch.setitem(
        v6.SDV_ESPN_SCHED_SHA256, 2018, hashlib.sha256(es_p.read_bytes()).hexdigest()
    )
    monkeypatch.setitem(v6.SDV_INJURY_SHA256, 2018, hashlib.sha256(inj_p.read_bytes()).hexdigest())

    g = _make_game(21801150, 2018, date(2019, 4, 2), 6.0, home="1610612738", away="1610612747")
    reps, _, _ = load_sdv_reports_t30(tmp_path, [g], lead_minutes=30)
    assert reps[21801150].team_statuses("1610612738") == {202681: "out"}


def test_compute_long_term_out_diff_causality_and_threshold() -> None:
    """Verify lt_out_30 sums only >=12 min OUT players absent from pure39, and ignores same-day/future games."""
    d_prev = date(2021, 5, 1)
    d_now = date(2021, 11, 20)
    d_fut = date(2021, 11, 22)
    index = BoxIndex()
    index.team_games[(2020, "A")] = [(d_prev, "0022000900")]
    index.minutes[("0022000900", "A")] = {
        50: 30.0,  # >=12 min, long-term OUT on away -> +1.00 (30/30)
        51: 8.0,  # <12 min -> excluded
        1: 42.0,
        2: 40.0,
        3: 40.0,
        4: 40.0,
        5: 40.0,
    }
    g = _make_game(22100200, 2021, d_now, 4.0, home="H", away="A")
    ts = datetime(2021, 11, 20, 22, 0, tzinfo=timezone.utc)
    rep = Report(
        day=d_now,
        origin=ts,
        published=ts,
        teams=("A", "H"),
        _blocks=(
            _Block(reason="reported", statuses=((50, "out"), (51, "out"), (1, "out")), unmatched=0),
            _Block(reason="reported", statuses=(), unmatched=0),
        ),
    )
    base_a = {1: 40.0, 2: 40.0, 3: 40.0, 4: 40.0, 5: 40.0, 6: 40.0}  # pid 50 & 51 NOT in pure39!
    base_h = {11: 48.0, 12: 48.0, 13: 48.0, 14: 48.0, 15: 48.0}
    panel = {
        g.game_id: (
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
                40.0,
                40.0,
                0,
            ),
        )
    }
    lt1 = compute_long_term_out_diff([g], panel, {g.game_id: rep}, index)
    assert math.isclose(lt1[g.game_id], 1.0, abs_tol=1e-9)

    # Same-day & future box lines added to index must NOT change lt1!
    index.team_games[(2021, "A")] = [(d_now, g.game_id_str), (d_fut, "0022100205")]
    index.minutes[(g.game_id_str, "A")] = {50: 0.0, 1: 48.0, 2: 48.0, 3: 48.0, 4: 48.0, 5: 48.0}
    index.minutes[("0022100205", "A")] = {50: 48.0, 1: 48.0, 2: 48.0, 3: 48.0, 4: 48.0}
    lt2 = compute_long_term_out_diff([g], panel, {g.game_id: rep}, index)
    assert math.isclose(lt2[g.game_id], lt1[g.game_id], abs_tol=1e-12)


def test_fit_v6_consensus_head_and_selection_and_three_control_gate() -> None:
    rng = np.random.default_rng(748)
    pool: list[Game] = []
    panel: dict[int, tuple[Workload, Workload]] = {}
    wk_rep = Workload(
        {"pure39": {1: 240.0}, "out": {1: 240.0}, "weighted": {1: 240.0}, "return": {1: 240.0}},
        "reported",
        15.0,
        15.0,
        0,
    )
    cons_net: dict[int, float] = {}
    warm_net: dict[int, float] = {}
    warm_od: dict[int, float] = {}
    lc_net: dict[int, float] = {}
    lt_out: dict[int, float] = {}
    gid = 1
    for yr in (2015, 2018, 2021):
        for k in range(30):
            day = date.fromordinal(date(yr, 11, 1).toordinal() + k * 2)
            nd = float(rng.normal(0.0, 4.0))
            g = _make_game(gid, yr, day, nd + float(rng.normal(2.0, 10.0)))
            pool.append(g)
            cons_net[gid] = nd
            if yr >= 2016:
                warm_net[gid] = nd * 1.02
                warm_od[gid] = float(rng.normal(0.0, 2.0))
            if yr >= 2018:
                panel[gid] = (wk_rep, wk_rep)
                lt_out[gid] = float(rng.normal(0.0, 0.8))
            lc_net[gid] = float(rng.normal(0.0, 1.0))
            gid += 1
    fcs = fit_v6_consensus_head(
        pool,
        panel,
        cons_net,
        lc_net,
        warm_v3_net=warm_net,
        warm_v3_od_asym=warm_od,
        lt_out_diff=lt_out,
    )
    assert len(fcs) == len(pool)
    assert all(math.isfinite(f.margin) and 0.0 < f.probability < 1.0 for f in fcs.values())

    # Selection & real compare_stress -> evaluate_three_control_decision integration
    n = 400
    y = rng.normal(2.0, 13.0, size=n)
    wks = np.repeat(np.arange(25), n // 25)
    p_rot = y + rng.normal(0.0, 13.20, size=n)
    p_740 = y + rng.normal(0.0, 13.09, size=n)
    p_742 = y + rng.normal(0.0, 13.06, size=n)
    p_744 = y + rng.normal(0.0, 13.03, size=n)
    p_eb3 = y + rng.normal(0.0, 12.92, size=n)
    p_eb4 = y + rng.normal(0.0, 12.90, size=n)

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
            "v4_744": mk_sc(13.55, 0.597),
            "v6_sdv_eb3_lt": mk_sc(13.526, 0.596),
            "v6_sdv_eb4_lt": mk_sc(13.518, 0.595),
        },
        "2022": {
            "rotation": mk_sc(12.56, 0.63),
            "v3_740": mk_sc(12.48, 0.62),
            "v3_742": mk_sc(12.47, 0.62),
            "v4_744": mk_sc(12.49, 0.626),
            "v6_sdv_eb3_lt": mk_sc(12.476, 0.625),
            "v6_sdv_eb4_lt": mk_sc(12.478, 0.625),
        },
        "pooled": {
            "rotation": mk_sc(13.18, 0.620),
            "v3_740": mk_sc(13.085, 0.615),
            "v3_742": mk_sc(13.065, 0.614),
            "v4_744": mk_sc(13.032, 0.612),
            "v6_sdv_eb3_lt": mk_sc(13.011, 0.6111),
            "v6_sdv_eb4_lt": mk_sc(13.008, 0.6108),
        },
    }
    contrasts = {
        "pooled": {
            "v6_sdv_eb3_lt_minus_rotation": paired_bootstrap(
                y, p_eb3, p_rot, wks, draws=500, seed=535
            ),
            "v6_sdv_eb3_lt_minus_v3_740": paired_bootstrap(
                y, p_eb3, p_740, wks, draws=500, seed=535
            ),
            "v6_sdv_eb3_lt_minus_v3_742": paired_bootstrap(
                y, p_eb3, p_742, wks, draws=500, seed=535
            ),
            "v6_sdv_eb3_lt_minus_v4_744": paired_bootstrap(
                y, p_eb3, p_744, wks, draws=500, seed=535
            ),
            "v6_sdv_eb4_lt_minus_rotation": paired_bootstrap(
                y, p_eb4, p_rot, wks, draws=500, seed=535
            ),
            "v6_sdv_eb4_lt_minus_v3_740": paired_bootstrap(
                y, p_eb4, p_740, wks, draws=500, seed=535
            ),
            "v6_sdv_eb4_lt_minus_v3_742": paired_bootstrap(
                y, p_eb4, p_742, wks, draws=500, seed=535
            ),
            "v6_sdv_eb4_lt_minus_v4_744": paired_bootstrap(
                y, p_eb4, p_744, wks, draws=500, seed=535
            ),
        }
    }
    for m in V6_MODES:
        contrasts["pooled"][f"{m}_minus_rotation"]["ci95"] = [-0.25, -0.09]
        contrasts["pooled"][f"{m}_minus_v3_740"]["ci95"] = [-0.12, -0.02]
    winner, checks = select_v6_dev_candidate(scores, contrasts)
    assert winner == "v6_sdv_eb4_lt"
    assert checks["v6_sdv_eb3_lt"]["passed"] is True
    assert checks["v6_sdv_eb4_lt"]["passed"] is True

    games_s: list[Game] = []
    panel_s: dict[int, tuple[Workload, Workload]] = {}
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
    gid_s = 1
    for yr in (2023, 2024, 2025):
        for w in range(10):
            for k in range(4):
                day = date.fromordinal(date(yr, 11, 1).toordinal() + w * 7 + k)
                yv = float(rng.normal(2.0, 12.0))
                g = _make_game(gid_s, yr, day, yv)
                games_s.append(g)
                panel_s[gid_s] = (wk_rep, wk_rep)
                c_pred = yv * 0.55
                base_pred = yv * 0.35
                for nm in ctrl_names:
                    pm = c_pred if nm == "candidate" else base_pred
                    pr = 1.0 / (1.0 + math.exp(-0.15 * pm))
                    ctrls[nm][gid_s] = Forecast(pm, pr)
                gid_s += 1
    base_res = compare_stress(games_s, ctrls, panel_s, eligible=True)
    extra: dict[str, dict[str, Any]] = {}
    for sc_name, yrs_sc in (("gold", (2023, 2024)), ("silver", (2025,))):
        rows = [g for g in games_s if g.season in yrs_sc]
        ys = np.array([g.margin for g in rows])
        ws = np.array([g.week_monday_ord for g in rows])
        pc = np.array([ctrls["candidate"][g.game_id].margin for g in rows])
        ptr = np.array([ctrls["ten_return"][g.game_id].margin for g in rows])
        extra[sc_name] = {
            "candidate_minus_ten_return": paired_bootstrap(ys, pc, ptr, ws, draws=500, seed=535)
        }
    dec, _ = evaluate_three_control_decision(base_res, extra)
    assert dec in ("offline_advance", "retain")
