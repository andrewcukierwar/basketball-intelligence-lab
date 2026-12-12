"""Fixtures for coach-tendency forecasts (#562, M12.6.2).

Hand-computed units: leave-current-team-season-out shrinkage, the blended
prior centre, identical-keys/no-history fallbacks, same-day-change and
post-cutoff-absence masking from ``pregame_coach``, future-record poisoning
invariance at the runner level, OT 240-scaling of the bench proxy, the
tenure-30 slice boundary, the pinned-ledger hash fail-closed rule, and an
installed-layout import check (no filesystem access at import time, the
#541 CI lesson).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest

from bil.models.m12_coach_tendencies import (
    COACH_LEDGER_SHA256,
    K_COACH,
    CoachEntry,
    TeamGameObs,
    bench_and_starter_shares,
    blended_prior_dev,
    coach_at,
    leave_team_season_out,
    load_coach_ledger,
    predict_pace_coach,
    shrunk_coach_deviation,
    slice_for,
    sweep_team_games,
)
from bil.models.team_outcomes import BoxIndex, oracle_minutes

REPO = Path(__file__).resolve().parents[1]


def appt(
    team: int,
    coach_id: str | None,
    *,
    effective_from: str = "2021-01-01",
    effective_until: str = "2030-01-01",
    known_on: str = "2021-01-01",
    tenure_from: str | None = None,
    midseason: bool = False,
    interim: bool = False,
    offseason_change: bool = False,
    coach_name: str = "Coach",
    excluded_dates: dict[str, str] | None = None,
    acting_coaches: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "team_id": team,
        "head_coach_id": coach_id,
        "coach_name": coach_name,
        "identity_season_end_year": 2022 if coach_id else None,
        "identity_gap": None if coach_id else "no season file",
        "effective_from": effective_from,
        "effective_until": effective_until,
        "known_on": known_on,
        "tenure_from": tenure_from or effective_from,
        "source": "https://example.invalid/report",
        "end_source": "https://example.invalid/end",
        "midseason": midseason,
        "interim": interim,
        "offseason_change": offseason_change,
        "excluded_dates": excluded_dates or {},
        "acting_coaches": acting_coaches or {},
    }


def acting_entry(coach_id: str | None, *, known_on: str, name: str = "Stand-In") -> dict[str, Any]:
    return {
        "head_coach_id": coach_id,
        "coach_name": name,
        "identity_season_end_year": 2022 if coach_id else None,
        "known_on": known_on,
        "source": "https://example.invalid/acting",
    }


# --- hand-computed shrinkage, leave-team-season-out -------------------------------


def test_leave_team_season_out_and_shrinkage_hand_computed() -> None:
    entries = [
        CoachEntry("A", 2021, 10.0),  # current team-season: excluded below
        CoachEntry("A", 2021, 30.0),  # current team-season: excluded below
        CoachEntry("B", 2020, 2.0),
        CoachEntry("B", 2021, 4.0),
        CoachEntry("C", 2021, 6.0),
    ]
    mean_dev, n = leave_team_season_out(entries, "A", 2021)
    assert n == 3
    assert mean_dev == pytest.approx((2.0 + 4.0 + 6.0) / 3)
    # n/(n+K) shrinkage at K_COACH=10.
    assert shrunk_coach_deviation(mean_dev, n) == pytest.approx(3 / 13 * 4.0)
    assert shrunk_coach_deviation(99.0, 0) == 0.0
    # Same-team prior seasons count (only the current team-SEASON is left out).
    mean_a2020, n_a = leave_team_season_out(entries, "A", 2022)
    assert n_a == 5


def test_blended_prior_dev_hand_computed() -> None:
    # No coach history: carried team prior deviation 0.5 * raw.
    assert blended_prior_dev(4.0, None) == pytest.approx(2.0)
    assert blended_prior_dev(None, None) == 0.0
    # With coach history: 0.5 * carried + 0.5 * shrunk coach dev.
    assert blended_prior_dev(4.0, 6.0) == pytest.approx(0.5 * 2.0 + 0.5 * 6.0)
    assert blended_prior_dev(None, 6.0) == pytest.approx(3.0)
    assert K_COACH == 10.0


# --- pregame masking: same-day change, post-cutoff absence -------------------------


def test_same_day_successor_masked_outgoing_coach_kept() -> None:
    day = date(2022, 2, 10)
    incumbent = appt(1, "111", effective_until="2022-02-10")
    successor = appt(1, "222", effective_from="2022-02-10", known_on="2022-02-10", midseason=True)
    coaches = {1: [incumbent, successor]}
    info = coach_at(coaches, 1, day)
    # known_on == game date is not yet public pregame: outgoing coach stands.
    assert info.role == "appointed"
    assert info.coach_id == "111"
    next_day = coach_at(coaches, 1, day + timedelta(days=1))
    assert next_day.coach_id == "222"
    assert next_day.slice == "midseason_change"


def test_post_cutoff_absence_masking() -> None:
    day = date(2022, 3, 1)
    # Absence first reported ON the game date: appointed coach still expected.
    late = appt(
        2,
        "333",
        excluded_dates={"2022-03-01": "https://example.invalid/abs"},
        acting_coaches={"2022-03-01": acting_entry("999", known_on="2022-03-01")},
    )
    info = coach_at({2: [late]}, 2, day)
    assert info.role == "appointed"
    assert info.coach_id == "333"
    assert not info.fallback
    # Absence public BEFORE the game date: acting stand-in, fallback, interim slice.
    early = appt(
        2,
        "333",
        excluded_dates={"2022-03-01": "https://example.invalid/abs"},
        acting_coaches={"2022-03-01": acting_entry("999", known_on="2022-02-28")},
    )
    info2 = coach_at({2: [early]}, 2, day)
    assert info2.role == "acting"
    assert info2.slice == "interim"
    assert info2.fallback == "coach:acting_fallback"
    assert not info2.eligible


def test_null_id_and_unknown_fallbacks_never_imputed() -> None:
    day = date(2022, 1, 5)
    null_id = coach_at({3: [appt(3, None)]}, 3, day)
    assert null_id.fallback == "coach:null_id_fallback"
    assert not null_id.eligible
    unknown = coach_at({}, 3, day)
    assert unknown.slice == "unknown"
    assert unknown.fallback == "coach:unknown_pregame"


def test_slice_tenure_30_boundary() -> None:
    assert slice_for(interim=False, midseason=True, tenure_days=30) == "midseason_change"
    assert slice_for(interim=False, midseason=True, tenure_days=31) == "stable"
    assert slice_for(interim=True, midseason=True, tenure_days=0) == "interim"
    assert slice_for(interim=False, midseason=False, tenure_days=0) == "stable"


# --- hash pin fail-closed ------------------------------------------------------------


def test_coach_ledger_hash_pin_fail_closed(tmp_path: Path) -> None:
    real = REPO / "docs/research/game-context-coach-appointments.json"
    digest = load_coach_ledger(real)  # must verify against the pin
    assert len(digest) == 30
    wrong = tmp_path / "appointments.json"
    wrong.write_bytes(b"[]")
    with pytest.raises(ValueError, match="differs from the pin"):
        load_coach_ledger(wrong)
    assert COACH_LEDGER_SHA256 == "6f1044dad34e52a51b9b984a137615def79f2b73688448cdcf60fd0a1ead2e3b"


# --- generic sweep: identical keys, no-history == control exactly --------------------


def _team_obs(day0: date, n_days: int, value_a: float, value_b: float) -> list[TeamGameObs]:
    obs = []
    for i in range(n_days):
        day = day0 + timedelta(days=2 * i)
        obs.append(TeamGameObs(f"g{i}a", "1", 2021, day, value_a))
        obs.append(TeamGameObs(f"g{i}b", "2", 2021, day, value_b))
    return obs


def test_sweep_no_coach_history_equals_control_exactly() -> None:
    day0 = date(2021, 10, 19)
    coaches = {1: [appt(1, "111")], 2: [appt(2, "222")]}
    # Team ids in obs are strings; coach dict keys are ints (16106... in prod).
    obs = _team_obs(day0, 6, 40.0, 30.0)
    preds = sweep_team_games(obs, coaches, eval_seasons=(2021,), minutes_mode=False)
    assert len(preds) == len(obs)  # identical keys for both arms
    for p in preds:
        assert p.coach == p.control
        assert p.coach_n == 0
    # Minutes mode with no history likewise reproduces the control exactly.
    mpreds = sweep_team_games(
        [replace(o, value=0.3, control_value=0.25) for o in obs],
        coaches,
        eval_seasons=(2021,),
        minutes_mode=True,
    )
    for p in mpreds:
        assert p.coach == p.control == pytest.approx(0.25)


def test_sweep_future_poisoning_invariance() -> None:
    day0 = date(2021, 10, 19)
    coaches = {1: [appt(1, "111")], 2: [appt(2, "222")]}
    obs = _team_obs(day0, 6, 40.0, 30.0)
    base = {
        p.game_id: p
        for p in sweep_team_games(obs, coaches, eval_seasons=(2021,), minutes_mode=False)
    }
    poisoned_obs = obs + [
        TeamGameObs("future1", "1", 2021, day0 + timedelta(days=90), 999.0),
        TeamGameObs("future2", "2", 2021, day0 + timedelta(days=100), -999.0),
    ]
    after = {
        p.game_id: p
        for p in sweep_team_games(poisoned_obs, coaches, eval_seasons=(2021,), minutes_mode=False)
    }
    for gid, pred in base.items():
        assert after[gid].coach == pred.coach
        assert after[gid].control == pred.control
    # Mutating a FUTURE appointment's known_on cannot move earlier predictions.
    future_appt = appt(1, "777", effective_from="2022-06-01", known_on="2025-01-01")
    coaches2 = {1: [appt(1, "111", effective_until="2022-06-01"), future_appt], 2: [appt(2, "222")]}
    again = {
        p.game_id: p
        for p in sweep_team_games(obs, coaches2, eval_seasons=(2021,), minutes_mode=False)
    }
    for gid, pred in base.items():
        assert again[gid].coach == pred.coach


def test_sweep_coach_history_from_other_team_moves_prior_centre() -> None:
    # Coach 111 ran team "2" hot (value 60) in 2020; in 2021 he coaches "1".
    # Team "1" has no 2020 prior season, so the coach term is the only signal.
    day0 = date(2020, 10, 19)
    hist = [replace(o, season=2020) for o in _team_obs(day0, 10, 30.0, 60.0)]
    day1 = date(2021, 10, 19)
    target = _team_obs(day1, 3, 30.0, 30.0)
    coaches = {
        1: [appt(1, "111", effective_from="2021-06-01", known_on="2021-06-01")],
        2: [
            appt(
                2,
                "111",
                effective_from="2020-01-01",
                effective_until="2021-06-01",
                known_on="2020-01-01",
            ),
            appt(2, "222", effective_from="2021-06-01", known_on="2021-06-01"),
        ],
    }
    preds = sweep_team_games(hist + target, coaches, eval_seasons=(2021,), minutes_mode=False)
    a_preds = [p for p in preds if p.team_id == "1"]
    assert a_preds and a_preds[0].coach_id == "111"
    assert a_preds[0].coach_n == 10  # ten 2020 team-"2" games, all outside team "1"'s 2021
    assert a_preds[0].coach_dev_shrunk is not None and a_preds[0].coach_dev_shrunk > 0
    assert a_preds[0].coach != a_preds[0].control


# --- pace sweep parity with the frozen m12_pace candidate -------------------------------


def _shared(game_id: str, season: int, day: date, home: str, away: str, poss: float) -> Any:
    from bil.models.m12_pace import SharedGameTarget

    return SharedGameTarget(
        game_id=game_id,
        season_start_year=season,
        game_date=day,
        team_ids=(home, away),
        home_team_id=home,
        away_team_id=away,
        minutes=48.0,
        poss_by_team=(poss, poss),
        pts_by_team=(110, 100),
    )


def _scheduled(game_id: str, season: int, day: date, home: str, away: str) -> Any:
    from bil.models.m12_pace import ScheduledGame

    return ScheduledGame(
        game_id=game_id,
        season_start_year=season,
        game_date=day,
        team_ids=(home, away),
        home_team_id=home,
        away_team_id=away,
    )


def test_pace_no_coach_history_matches_m12_candidate() -> None:
    from bil.models.m12_pace import FixedControls, predict_schedule

    fixed = FixedControls(
        pace48_true_refit=98.0,
        pace48_reported_refit=99.0,
        reported_per_team_game_mean=99.93,
        level_ppp_dev=1.13,
        pace48_sd_dev=4.5,
        dev_shared_games=2212,
        dev_reported_team_games=4920,
    )
    day0 = date(2021, 10, 19)
    pairs = [("1", "2"), ("1", "3"), ("2", "3")]
    shared, sched = [], []
    for i in range(9):
        home, away = pairs[i % 3]
        day = day0 + timedelta(days=3 * i)
        gid = f"00221000{i:02d}"
        shared.append(_shared(gid, 2021, day, home, away, 95.0 + i))
        sched.append(_scheduled(gid, 2021, day, home, away))
    target_day = day0 + timedelta(days=30)
    sched.append(_scheduled("0022100099", 2021, target_day, "1", "2"))
    coaches: dict[int, list[dict[str, Any]]] = {}  # no coach evidence at all
    mine = predict_pace_coach(sched, shared, coaches, fixed_fallback=fixed.pace48_true_refit)
    theirs = {p.game_id: p for p in predict_schedule(sched, shared, fixed)}
    pred = [p for p in mine if p.game_id == "0022100099"][0]
    assert pred.coach == pred.control_candidate
    assert pred.coach == pytest.approx(theirs["0022100099"].pace_by_arm["candidate"], abs=1e-9)
    assert all(any("coach:unknown_pregame" in f for f in p.fallback_flags) for p in mine)


def test_pace_future_poisoning_invariance() -> None:
    day0 = date(2021, 10, 19)
    pairs = [("1", "2"), ("1", "3"), ("2", "3")]
    shared, sched = [], []
    for i in range(6):
        home, away = pairs[i % 3]
        day = day0 + timedelta(days=3 * i)
        gid = f"00221000{i:02d}"
        shared.append(_shared(gid, 2021, day, home, away, 100.0 + i))
        sched.append(_scheduled(gid, 2021, day, home, away))
    sched.append(_scheduled("0022100098", 2021, day0 + timedelta(days=20), "1", "2"))
    base = {p.game_id: p for p in predict_pace_coach(sched, shared, {}, fixed_fallback=98.0)}
    poisoned = shared + [
        _shared("0022100098", 2021, day0 + timedelta(days=20), "1", "2", 250.0),  # same-date
        _shared("0022100099", 2021, day0 + timedelta(days=60), "1", "2", 10.0),  # future
    ]
    after = {p.game_id: p for p in predict_pace_coach(sched, poisoned, {}, fixed_fallback=98.0)}
    assert after["0022100098"].coach == base["0022100098"].coach
    assert after["0022100098"].control_candidate == base["0022100098"].control_candidate


# --- top-5 / bench proxy incl. OT 240 scaling ------------------------------------------


def test_bench_proxy_ot_240_scaling() -> None:
    from bil.features.box import Appearance

    def line(pid: int, minutes: float, team: str = "A") -> Appearance:
        return Appearance(
            game_id="0022100001",
            player_id=str(pid),
            team_id=team,
            opp_team_id="B",
            season_type="regular",
            game_date=date(2021, 10, 19),
            minutes_ms=round(minutes * 60_000),
            fgm=1,
            fga=2,
            fg3m=0,
            fg3a=0,
            ftm=0,
            fta=0,
            pts=2,
            oreb=0,
            dreb=0,
            ast=0,
            tov=0,
            stl=0,
            blk=0,
            pf=0,
        )

    # One-OT game: team minutes sum to 265 (53 * 5). Top-5 raw = 48*5 = 240ish.
    rows = [
        line(1, 50.0),
        line(2, 50.0),
        line(3, 50.0),
        line(4, 50.0),
        line(5, 40.0),
        line(6, 25.0),
    ]
    assert sum(r.minutes_ms / 60_000 for r in rows) == pytest.approx(265.0)
    index = BoxIndex.build({2021: rows})
    oracle = oracle_minutes(index, "0022100001", "A")
    assert sum(oracle.values()) == pytest.approx(240.0)  # rescaled incl OT
    bench, starter = bench_and_starter_shares(oracle)
    top5_raw = 50 * 4 + 40
    assert starter == pytest.approx(top5_raw / 265.0)
    assert bench == pytest.approx(1 - top5_raw / 265.0)
    assert bench + starter == pytest.approx(1.0)


# --- installed-layout import (no filesystem access at import time) -----------------------


def test_installed_layout_import_without_filesystem_access(tmp_path: Path) -> None:
    site = tmp_path / "site-packages"
    site.mkdir()
    shutil.copytree(REPO / "src/bil", site / "bil")
    neutral = tmp_path / "neutral"
    neutral.mkdir()
    env = dict(os.environ)
    env["PYTHONPATH"] = str(site)
    env.pop("PYTHONPATH_ORIG", None)
    code = (
        "import bil.models.m12_coach_tendencies as m; "
        "assert m.COACH_LEDGER_SHA256.startswith('6f1044'); print('import-ok')"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=neutral,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert "import-ok" in proc.stdout
    # The copy is importable with no repo data/, docs/ or PYTHONPATH=src present,
    # and importing must not have created anything in the neutral cwd.
    assert list(neutral.iterdir()) == []
