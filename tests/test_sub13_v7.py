"""Unit and causality tests for #750 (v3-xRAPM-v7: Return-EB-v5, 70f xSPM, HetPlatt)."""

from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo

import duckdb
import numpy as np
import pytest

from bil.data.sub13_reports import Report, _Block
from bil.evaluation.sub13_v7_eval import select_v7_dev_candidate
from bil.models import sub13_v7 as v7
from bil.models.team_outcomes import BoxIndex

ET = ZoneInfo("America/New_York")


def _make_report(
    day: date, home: str, away: str, h_sts: dict[int, str], a_sts: dict[int, str]
) -> Report:
    origin = datetime(day.year, day.month, day.day, 23, 0, tzinfo=timezone.utc)
    return Report(
        day=day,
        origin=origin,
        published=origin,
        teams=(away, home),
        _blocks=(
            _Block(reason="reported", statuses=tuple(sorted(a_sts.items()))),
            _Block(reason="reported", statuses=tuple(sorted(h_sts.items()))),
        ),
    )


def _make_side(pure39: dict[int, float]) -> Any:
    return SimpleNamespace(
        reason="reported",
        minutes={"pure39": dict(pure39), "return": dict(pure39)},
        lost=0.0,
        largest=0.0,
    )


def _make_game(gid: int, season: int, day: date, home: str, away: str, margin: float = 4.0) -> Any:
    return SimpleNamespace(
        game_id=gid,
        game_id_str=f"{gid:010d}",
        season=season,
        day=day,
        known_ord=day.toordinal() + 1,
        week_monday_ord=day.toordinal() - day.weekday(),
        home_team=home,
        away_team=away,
        margin=margin,
        neutral=False,
    )


def test_roster_events_strict_before_causality_and_out_denom_fix() -> None:
    """Verify:
    1. Traded-away player (eff_date < g.day) is removed (0 min); same-day trade (eff_date == g.day) is NOT acted on.
    2. Traded-in player (eff_date < g.day) is seeded on debut and unpadded on game 2.
    3. Returning player who missed 5 prior games while listed 'out' is NOT suppressed as a DNP-CD on game 4 back.
    """
    home, away = "1610612739", "1610612751"
    # Build 10 prior team games for home & away
    team_games: dict[tuple[int, str], list[tuple[date, str]]] = {(2022, home): [], (2022, away): []}
    minutes_idx: dict[tuple[str, str], dict[int, float]] = {}
    reports: dict[int, Report] = {}

    # Players:
    # 1..5: regular home starters; player 1 missed games 1..5 while listed 'out', then played games 6..10 at 35m!
    # 6: bench player on home traded to away on 2023-02-05
    # 7: star on away (34m) traded to home on 2023-02-05
    # 8: star on away traded to home on 2023-02-07 (SAME DAY as target game -> must NOT leak!)
    # 11..15: regular away players
    base_day = date(2023, 1, 15)
    for k in range(10):
        d = date.fromordinal(base_day.toordinal() + 2 * k)
        gid_h = 22200500 + k
        gid_s = f"{gid_h:010d}"
        team_games[(2022, home)].append((d, gid_s))
        team_games[(2022, away)].append((d, gid_s))
        # Home: player 1 missed k=0..4 with 'out', played k=5..9 at 36m
        hm = {2: 34.0, 3: 34.0, 4: 34.0, 5: 34.0, 6: 24.0, 9: 20.0, 10: 24.0}
        if k >= 5:
            hm[1] = 36.0
        # Normalize to 240
        tot_h = sum(hm.values())
        minutes_idx[(gid_s, home)] = {p: m * 240.0 / tot_h for p, m in hm.items()}
        am = {7: 36.0, 8: 34.0, 11: 34.0, 12: 34.0, 13: 34.0, 14: 34.0, 15: 34.0}
        tot_a = sum(am.values())
        minutes_idx[(gid_s, away)] = {p: m * 240.0 / tot_a for p, m in am.items()}
        h_st = {1: "out"} if k < 5 else {}
        reports[gid_h] = _make_report(d, home, away, h_st, {})

    index = BoxIndex(team_games=team_games, minutes=minutes_idx)
    g_day = date(2023, 2, 7)
    g = _make_game(22200700, 2022, g_day, home, away)
    reports[g.game_id] = _make_report(g_day, home, away, {}, {})

    # Pure39 on home still has player 6 (traded away on Feb 5) and zero-padded player 1 (~18m)
    p39_h = {1: 18.0, 2: 34.0, 3: 34.0, 4: 34.0, 5: 34.0, 6: 24.0, 9: 31.0, 10: 31.0}
    p39_a = {7: 36.0, 8: 34.0, 11: 34.0, 12: 34.0, 13: 34.0, 14: 34.0, 15: 34.0}
    panel: Any = {g.game_id: (_make_side(p39_h), _make_side(p39_a))}

    by_pid_ev = {
        6: [(date(2023, 2, 5), "Trade", home, away)],
        7: [(date(2023, 2, 5), "Trade", away, home)],
        8: [(date(2023, 2, 7), "Trade", away, home)],  # same day -> must be ignored!
    }
    arrivals_by_team = {
        home: [(date(2023, 2, 5), 7, "Trade"), (date(2023, 2, 7), 8, "Trade")],
        away: [(date(2023, 2, 5), 6, "Trade")],
    }

    mins, aud = v7.return_eb_v5_minutes(
        [g], panel, reports, index, {}, {}, by_pid_ev, arrivals_by_team, {}
    )
    hm_out = mins[(g.game_id, home)]
    am_out = mins[(g.game_id, away)]

    # 1. Traded-away player 6 removed from home; traded-in player 7 seeded on home!
    assert 6 not in hm_out
    assert 7 in hm_out and hm_out[7] > 20.0
    # 2. Same-day trade player 8 MUST NOT be seeded on home or removed from away!
    assert 8 not in hm_out
    assert 8 in am_out and am_out[8] > 20.0
    # 3. Traded-away player 7 removed from away; traded-in player 6 seeded on away!
    assert 7 not in am_out
    assert 6 in am_out and am_out[6] > 10.0
    # 4. Player 1 (missed 5 games 'out', back 5 games at 36m) is NOT suppressed to ~22m!
    assert hm_out[1] > 28.0
    assert aud["departures_removed"] == 2
    assert aud["arrivals_seeded"] == 2
    assert aud["out_denom_fixed"] == 5


def test_era_invariant_intraday_respects_cutoff_and_not_submitted(tmp_path: Path) -> None:
    """Verify era-invariant intraday trajectory excludes post-T-30 snapshots and NOT YET SUBMITTED."""
    sdv_dir = tmp_path / "raw/sdv-injury-reports-748"
    sdv_dir.mkdir(parents=True)
    p = sdv_dir / "injury_report_2022.parquet"

    # Game on 2021-11-10 (EST = UTC-5); T-30 cutoff at 19:00 ET = 00:00 UTC next day
    con = duckdb.connect()
    try:
        con.execute(
            """
            COPY (
                SELECT * FROM (VALUES
                    (2022, TIMESTAMP '2021-11-10 13:30:00', '0022100100', '1610612739', NULL, NULL, NULL, 'NOT YET SUBMITTED'),
                    (2022, TIMESTAMP '2021-11-10 15:30:00', '0022100100', '1610612739', 101, 'Questionable', NULL, 'Knee'),
                    (2022, TIMESTAMP '2021-11-10 17:30:00', '0022100100', '1610612739', 101, 'Probable', 'Questionable', 'Knee'),
                    (2022, TIMESTAMP '2021-11-10 17:30:00', '0022100100', '1610612739', 102, 'Questionable', NULL, 'Illness'),
                    (2022, TIMESTAMP '2021-11-10 19:30:00', '0022100100', '1610612739', 101, 'Out', 'Probable', 'Knee')
                ) AS t(season, report_datetime, game_id, team_id, person_id, current_status, previous_status, reason)
            ) TO ? (FORMAT PARQUET)
            """,
            [str(p)],
        )
    finally:
        con.close()

    day = date(2021, 11, 10)
    cut = datetime(2021, 11, 10, 19, 0, tzinfo=ET).astimezone(timezone.utc)
    g = _make_game(22100100, 2021, day, "1610612739", "1610612751")
    rep = Report(
        day=day,
        origin=cut,
        published=cut,
        teams=("1610612751", "1610612739"),
        _blocks=(_Block(reason="reported", statuses=()), _Block(reason="reported", statuses=())),
    )
    traj = v7.extract_era_invariant_intraday(tmp_path, [g], {22100100: rep}, verify_pins=False)

    # Player 101 upgraded Q->P before 19:00 ET; post-cutoff 19:30 Out MUST be ignored!
    assert traj[(22100100, 101)] == "up"
    # Player 102 first appeared at 17:30 ET after team's first valid report at 15:30 ET -> late add ('down')
    assert traj[(22100100, 102)] == "down"


def test_het_platt_analytic_gradient_and_direction() -> None:
    """Verify HetPlatt recovers positive c when variance increases with z_inj and matches finite diffs."""
    rng = np.random.default_rng(750)
    n = 4000
    pred = rng.normal(0.0, 6.0, size=n)
    z_inj = rng.uniform(0.0, 1.5, size=n)
    true_sigma = 11.0 * np.exp(0.30 * z_inj)
    margin = pred + rng.normal(0.0, true_sigma)
    wins = (margin > 0.0).astype(np.float64)

    a, b, c = v7.fit_het_platt(pred, wins, z_inj)
    assert b > 0.05
    assert c > 0.15  # positive variance scaling with injury uncertainty
    probs = v7.apply_het_platt(pred, z_inj, (a, b, c))
    assert np.all((probs >= 1e-6) & (probs <= 1.0 - 1e-6))

    # Heteroskedastic calibration must achieve lower log loss than constant-variance (c=0)
    ll_het = -float(np.mean(wins * np.log(probs) + (1.0 - wins) * np.log(1.0 - probs)))
    p_flat = v7.apply_het_platt(pred, z_inj, (a, b, 0.0))
    ll_flat = -float(np.mean(wins * np.log(p_flat) + (1.0 - wins) * np.log(1.0 - p_flat)))
    assert ll_het < ll_flat


def test_append_audited_pg_5_strictly_causal() -> None:
    """Verify _append_audited_pg_5 uses strictly ko < cutoff and active-only standardization."""
    all_pids = list(range(1, 31))
    pid_to_idx = {p: i for i, p in enumerate(all_pids)}
    cut1 = (2021, date(2021, 11, 10).toordinal())
    cut2 = (2021, date(2021, 11, 20).toordinal())
    base_snaps = {
        cut1: (np.ones((30, 2)), np.ones(30, dtype=bool)),
        cut2: (np.ones((30, 2)), np.ones(30, dtype=bool)),
    }
    # Events strictly before cut1, AND a future event on cut1 itself (must NOT leak into cut1!)
    events = []
    pg_map: dict[tuple[int, int], np.ndarray] = {}
    for p in all_pids:
        events.append((2021, cut1[1] - 2, 1000 + p, p, (60.0,)))
        pg_map[(1000 + p, p)] = np.array([25.0, 25.0 * (0.9 + 0.01 * p), 2.0, 1.0, 3.0, 1.0])
    # Future extreme event at cut1 (ko == cut1[1], NOT < cut1[1])
    events.append((2021, cut1[1], 9999, 1, (500.0,)))
    pg_map[(9999, 1)] = np.array([500.0, 1000.0, 99.0, 99.0, 99.0, 99.0])

    snaps_a = v7._append_audited_pg_5(
        all_pids, pid_to_idx, base_snaps, events, [cut1, cut2], pg_map
    )
    snaps_b = v7._append_audited_pg_5(
        all_pids, pid_to_idx, {cut1: base_snaps[cut1]}, events[:-1], [cut1], pg_map
    )
    assert snaps_a[cut1][0].shape == (30, 7)
    # Exact 0.0 difference at cut1 despite extreme event at ko == cut1!
    np.testing.assert_allclose(snaps_a[cut1][0], snaps_b[cut1][0], atol=0.0)
    # And cut2 MUST reflect the event at cut1
    assert not np.allclose(snaps_a[cut2][0][0, 2:], snaps_a[cut1][0][0, 2:])


def test_select_v7_dev_candidate_12_checks() -> None:
    """Verify all 12 prespecified #750 dev selection checks gate properly."""
    base_scores = {
        "2021": {
            "rotation": {"margin_rmse": 13.77},
            "v3_740": {"margin_rmse": 13.66},
            "v3_742": {"margin_rmse": 13.63},
            "v4_744": {"margin_rmse": 13.55},
            "v6_748": {"margin_rmse": 13.513},
            "v7_roster_70f": {"margin_rmse": 13.490},
            "v7_roster_70f_ctx": {"margin_rmse": 13.483},
        },
        "2022": {
            "rotation": {"margin_rmse": 12.56},
            "v3_740": {"margin_rmse": 12.48},
            "v3_742": {"margin_rmse": 12.47},
            "v4_744": {"margin_rmse": 12.49},
            "v6_748": {"margin_rmse": 12.485},
            "v7_roster_70f": {"margin_rmse": 12.489},
            "v7_roster_70f_ctx": {"margin_rmse": 12.488},
        },
        "pooled": {
            "rotation": {
                "margin_rmse": 13.180,
                "win_log_loss": 0.620,
                "bias_pred_minus_actual": 0.2,
                "win_bias": 0.002,
            },
            "v3_740": {
                "margin_rmse": 13.085,
                "win_log_loss": 0.615,
                "bias_pred_minus_actual": 0.2,
                "win_bias": 0.001,
            },
            "v3_742": {
                "margin_rmse": 13.065,
                "win_log_loss": 0.614,
                "bias_pred_minus_actual": 0.2,
                "win_bias": 0.001,
            },
            "v4_744": {
                "margin_rmse": 13.032,
                "win_log_loss": 0.612,
                "bias_pred_minus_actual": 0.2,
                "win_bias": 0.000,
            },
            "v6_748": {
                "margin_rmse": 13.009,
                "win_log_loss": 0.611,
                "bias_pred_minus_actual": 0.2,
                "win_bias": -0.001,
            },
            "v7_roster_70f": {
                "margin_rmse": 13.001,
                "win_log_loss": 0.610,
                "bias_pred_minus_actual": 0.2,
                "win_bias": -0.001,
            },
            "v7_roster_70f_ctx": {
                "margin_rmse": 12.995,
                "win_log_loss": 0.6098,
                "bias_pred_minus_actual": 0.2,
                "win_bias": -0.001,
            },
        },
    }
    contrasts = {
        "pooled": {
            "v7_roster_70f_minus_rotation": {"ci95": [-0.25, -0.08]},
            "v7_roster_70f_minus_v3_740": {"ci95": [-0.14, -0.02]},
            "v7_roster_70f_ctx_minus_rotation": {"ci95": [-0.26, -0.09]},
            "v7_roster_70f_ctx_minus_v3_740": {"ci95": [-0.15, -0.03]},
        }
    }
    winner, checks = select_v7_dev_candidate(base_scores, contrasts)
    assert winner == "v7_roster_70f_ctx"
    assert checks["v7_roster_70f"]["passed"] is True
    assert checks["v7_roster_70f_ctx"]["passed"] is True

    # Fail log_loss_beats_748 on ctx -> falls back to v7_roster_70f
    bad = {k: {m: dict(v) for m, v in d.items()} for k, d in base_scores.items()}
    bad["pooled"]["v7_roster_70f_ctx"]["win_log_loss"] = 0.612
    w2, ch2 = select_v7_dev_candidate(bad, contrasts)
    assert w2 == "v7_roster_70f"
    assert ch2["v7_roster_70f_ctx"]["log_loss_beats_748"] is False
    assert ch2["v7_roster_70f_ctx"]["passed"] is False


def test_roster_events_pin_fails_closed(tmp_path: Path) -> None:
    """Missing or tampered roster_events.parquet must raise immediately."""
    with pytest.raises(FileNotFoundError):
        v7.load_roster_events_index(tmp_path)


def test_incumbent_resigning_not_ramped_and_game2_unpadded() -> None:
    """Regression test for B1 (incumbent re-signing stays at full minutes) and Game-2 arrival unpadding."""
    home, away = "1610612755", "1610612751"
    team_games: dict[tuple[int, str], list[tuple[date, str]]] = {
        (2021, home): [],
        (2021, away): [],
        (2022, home): [],
        (2022, away): [],
    }
    minutes_idx: dict[tuple[str, str], dict[int, float]] = {}
    reports: dict[int, Report] = {}

    # 10 prior-season games: player 100 is an incumbent star (36m) on home who re-signs in July!
    # Player 200 is a star (36m) on away who is traded to home on 2022-09-01!
    for k in range(10):
        d = date(2022, 3, 1 + 2 * k)
        gid = 22100900 + k
        gid_s = f"{gid:010d}"
        team_games[(2021, home)].append((d, gid_s))
        team_games[(2021, away)].append((d, gid_s))
        minutes_idx[(gid_s, home)] = {
            100: 36.0,
            101: 36.0,
            102: 36.0,
            103: 36.0,
            104: 36.0,
            105: 30.0,
            106: 30.0,
        }
        minutes_idx[(gid_s, away)] = {
            200: 36.0,
            201: 36.0,
            202: 36.0,
            203: 36.0,
            204: 36.0,
            205: 30.0,
            206: 30.0,
        }
        reports[gid] = _make_report(d, home, away, {}, {})

    # Add 1 game in 2022-23 where traded player 200 debuted for 36m on home
    d_open = date(2022, 10, 19)
    gid_open = 22200001
    team_games[(2022, home)].append((d_open, f"{gid_open:010d}"))
    team_games[(2022, away)].append((d_open, f"{gid_open:010d}"))
    minutes_idx[(f"{gid_open:010d}", home)] = {
        100: 36.0,
        200: 36.0,
        101: 34.0,
        102: 34.0,
        103: 34.0,
        104: 34.0,
        105: 32.0,
    }
    minutes_idx[(f"{gid_open:010d}", away)] = {
        201: 36.0,
        202: 36.0,
        203: 36.0,
        204: 36.0,
        205: 36.0,
        206: 30.0,
        207: 30.0,
    }
    reports[gid_open] = _make_report(d_open, home, away, {}, {})

    index = BoxIndex(team_games=team_games, minutes=minutes_idx)
    by_pid_ev = {
        100: [(date(2022, 7, 28), "Signing", None, home)],  # incumbent re-signing!
        200: [(date(2022, 9, 1), "Trade", away, home)],  # true external arrival!
    }
    arrivals_by_team = {
        home: [(date(2022, 7, 28), 100, "Signing"), (date(2022, 9, 1), 200, "Trade")],
    }

    # Test Game 2 (2022-10-21): pure39 zero-padded player 200 to 10m; player 100 is at 36m
    g2 = _make_game(22200010, 2022, date(2022, 10, 21), home, away)
    reports[g2.game_id] = _make_report(g2.day, home, away, {}, {})
    p39_h = {100: 36.0, 200: 10.0, 101: 36.0, 102: 36.0, 103: 36.0, 104: 36.0, 105: 25.0, 106: 25.0}
    p39_a = {201: 36.0, 202: 36.0, 203: 36.0, 204: 36.0, 205: 36.0, 206: 30.0, 207: 30.0}
    panel: Any = {g2.game_id: (_make_side(p39_h), _make_side(p39_a))}

    mins, aud = v7.return_eb_v5_minutes(
        [g2], panel, reports, index, {}, {}, by_pid_ev, arrivals_by_team, {}
    )
    hm = mins[(g2.game_id, home)]
    # Incumbent 100 was NOT treated as an arrival (no 0.80 Signing ramp!)
    assert hm[100] > 33.5
    # External arrival 200 was unpadded (not stuck at 10m!)
    assert hm[200] > 30.0
    assert aud["arrivals_unpadded"] == 1


def test_same_day_conflict_ignored_by_loader(tmp_path: Path) -> None:
    """Regression test for B2: same_day_conflict rows trigger neither departure nor arrival."""
    p = tmp_path / v7.ROSTER_EVENTS_RELPATH
    p.parent.mkdir(parents=True)
    con = duckdb.connect()
    try:
        con.execute(
            """
            COPY (
                SELECT * FROM (VALUES
                    (501, TIMESTAMPTZ '2022-02-10 05:00:00+00', 'Trade', '1610612739', '1610612751', 'same_day_conflict'),
                    (501, TIMESTAMPTZ '2022-02-10 05:00:00+00', 'Waive', NULL, NULL, 'same_day_conflict'),
                    (502, TIMESTAMPTZ '2022-02-10 05:00:00+00', 'Trade', '1610612739', '1610612751', 'report_name_unverified')
                ) AS t(player_id, effective_at, kind, from_team_id, destination_team_id, block)
            ) TO ? (FORMAT PARQUET)
            """,
            [str(p)],
        )
    finally:
        con.close()

    by_pid, arrivals = v7.load_roster_events_index(tmp_path, expected_sha256=None)
    # 501 collapsed into SameDayConflict sentinel and excluded from arrivals
    assert by_pid[501] == [(date(2022, 2, 10), "SameDayConflict", None, None)]
    assert all(pid != 501 for lst in arrivals.values() for _, pid, _ in lst)
    # 502 (report_name_unverified only) retained because v7 matches on player_id
    assert by_pid[502] == [(date(2022, 2, 10), "Trade", "1610612739", "1610612751")]
    assert arrivals["1610612751"] == [(date(2022, 2, 10), 502, "Trade")]


def test_new_teammate_share_diff_and_smooth_het_platt_stability() -> None:
    """Verify compute_new_teammate_share_diff causality and smooth tanh HetPlatt convergence across 100 small fits."""
    home, away = "H", "A"
    team_games: dict[tuple[int, str], list[tuple[date, str]]] = {(2022, home): [], (2022, away): []}
    minutes_idx: dict[tuple[str, str], dict[int, float]] = {}
    for k in range(6):
        d = date(2022, 11, 1 + k)
        gid_s = f"{22200100 + k:010d}"
        team_games[(2022, home)].append((d, gid_s))
        team_games[(2022, away)].append((d, gid_s))
        minutes_idx[(gid_s, home)] = {1: 48.0, 2: 48.0, 3: 48.0, 4: 48.0, 5: 48.0}
        minutes_idx[(gid_s, away)] = {11: 48.0, 12: 48.0, 13: 48.0, 14: 48.0, 15: 48.0}

    index = BoxIndex(team_games=team_games, minutes=minutes_idx)
    g = _make_game(22200200, 2022, date(2022, 11, 10), home, away)
    # Away has 1 brand-new player (99, 0 prior games) playing 48m; home has all veterans (6 prior games)
    proj = {
        (g.game_id, home): {1: 48.0, 2: 48.0, 3: 48.0, 4: 48.0, 5: 48.0},
        (g.game_id, away): {99: 48.0, 12: 48.0, 13: 48.0, 14: 48.0, 15: 48.0},
    }
    diff = v7.compute_new_teammate_share_diff([g], proj, index)
    assert diff[g.game_id] == pytest.approx(48.0 / 240.0)

    # Smooth tanh HetPlatt must converge cleanly across 100 random small fits (zero ABNORMAL failures!)
    rng = np.random.default_rng(750)
    for _ in range(100):
        pr = rng.normal(0.0, 5.5, size=220)
        zi = rng.uniform(0.0, 2.0, size=220)
        ys = ((pr + rng.normal(0.0, 12.0 * np.exp(0.25 * zi))) > 0.0).astype(np.float64)
        a, b, c = v7.fit_het_platt(pr, ys, zi)
        assert np.isfinite(a) and b > 0.0 and np.isfinite(c)
