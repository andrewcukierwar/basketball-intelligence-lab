"""Fixtures for dated pace/league-level forecasts (#553).

Hand-computed units: OT duration normalisation, the #39 fixed refit, strict
Eastern-midnight chronology, fallbacks on identical keys, the opening-
fortnight handoff, schedule-rest slices, pace-only vs level-only downstream
separation, and #535 week-paired bootstrap behaviour.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

import pytest

from bil.data.pace_four_factors import BoxTeamGame, PbpTeamGame, build_targets
from bil.models.m12_pace import (
    ARMS,
    Z90,
    FixedControls,
    PlayerSignalGame,
    ScheduledGame,
    SharedGameTarget,
    build_fixed_controls,
    coverage_accounting,
    downstream_arms,
    downstream_scores,
    eastern_midnight_iso,
    monday_week,
    ot_periods,
    pace48_from_possessions,
    paired_game_bootstrap,
    paired_week_bootstrap,
    player_signal_margin_at_pace,
    predict_schedule,
    regulation_scale,
    score_player_signal,
    score_predictions,
    season_label,
    shared_game_targets,
    verify_file_hash,
)

FIXED = FixedControls(
    pace48_true_refit=98.0,
    pace48_reported_refit=99.0,
    reported_per_team_game_mean=99.93,
    level_ppp_dev=1.13,
    pace48_sd_dev=4.5,
    dev_shared_games=2212,
    dev_reported_team_games=4920,
)


def shared(
    game_id: str,
    season: int,
    day: date,
    home: str,
    away: str,
    poss_home: float,
    poss_away: float,
    pts_home: int = 110,
    pts_away: int = 100,
    minutes: float = 48.0,
) -> SharedGameTarget:
    return SharedGameTarget(
        game_id=game_id,
        season_start_year=season,
        game_date=day,
        team_ids=(home, away),
        home_team_id=home,
        away_team_id=away,
        minutes=minutes,
        poss_by_team=(poss_home, poss_away),
        pts_by_team=(pts_home, pts_away),
    )


def scheduled(game_id: str, season: int, day: date, home: str, away: str) -> ScheduledGame:
    return ScheduledGame(
        game_id=game_id,
        season_start_year=season,
        game_date=day,
        team_ids=(home, away),
        home_team_id=home,
        away_team_id=away,
    )


def box_row(
    team: str,
    opp: str,
    *,
    game_id: str = "0022100001",
    minutes: float = 48.0,
    poss_rep: int | None = None,
    season: int = 2021,
    day: date | None = None,
) -> BoxTeamGame:
    return BoxTeamGame(
        game_id=game_id,
        team_id=team,
        opp_team_id=opp,
        season_start_year=season,
        season_type="regular",
        game_date=day or date(2021, 10, 19),
        minutes=minutes,
        fgm=40,
        fga=80,
        fg3m=10,
        fg3a=30,
        ftm=15,
        fta=20,
        oreb=10,
        dreb=30,
        reb=40,
        tov=12,
        pts=105,
        possession_reported=poss_rep,
        team_oreb=2,
        source="historical_box",
    )


# --- duration, clocks, keys ------------------------------------------------------


def test_ot_duration_and_regulation_pace() -> None:
    assert ot_periods(48.0) == 0
    assert ot_periods(48.4) == 0
    assert ot_periods(53.0) == 1
    assert ot_periods(58.0) == 2
    assert regulation_scale(48.0) == pytest.approx(1.0)
    assert regulation_scale(53.0) == pytest.approx(48 / 53)
    # 106 possessions in a 1-OT game is 96 per 48 regulation minutes.
    assert pace48_from_possessions(106, 53.0) == pytest.approx(96.0)


def test_eastern_midnight_cutoff_offsets() -> None:
    assert eastern_midnight_iso(date(2026, 1, 15)).endswith("-05:00")  # EST
    assert eastern_midnight_iso(date(2026, 7, 1)).endswith("-04:00")  # EDT
    assert eastern_midnight_iso(date(2026, 1, 15)).startswith("2026-01-15T00:00:00")


def test_monday_week_key() -> None:
    sunday = date(2026, 1, 4)
    assert sunday.weekday() == 6
    assert monday_week(sunday) == date(2025, 12, 29)
    assert monday_week(date(2025, 12, 29)) == date(2025, 12, 29)  # Monday itself


def test_season_label() -> None:
    assert season_label(2021) == "2021-22"
    assert season_label(2025) == "2025-26"


# --- shared targets from #552 rows ------------------------------------------------


def _true_pair(game_id: str, poss_a: int, poss_b: int) -> list[PbpTeamGame]:
    return [
        PbpTeamGame(game_id=game_id, team_id="A", accepted_possessions=poss_a),
        PbpTeamGame(game_id=game_id, team_id="B", accepted_possessions=poss_b),
    ]


def test_shared_target_reconciles_mean_possessions_over_ot_duration() -> None:
    gid = "0022100009"
    a = box_row("A", "B", game_id=gid, minutes=53.0)
    b = box_row("B", "A", game_id=gid, minutes=53.0)
    # est44t is 88.8 for these counts; true counts 90/90 stay within tolerance.
    targets = build_targets([a, b], _true_pair(gid, 90, 90))
    home = {(gid, "A"): True, (gid, "B"): False}
    shared_rows, accounting = shared_game_targets(targets, home)
    assert len(shared_rows) == 1
    row = shared_rows[0]
    assert row.poss_mean == pytest.approx(90.0)
    assert row.pace48 == pytest.approx(90 * 48 / 53)
    assert row.home_team_id == "A" and row.away_team_id == "B"
    assert accounting["2021"]["both_admitted_shared"] == 1


def test_shared_target_requires_two_admitted_sides() -> None:
    gid = "0022100010"
    a, b = box_row("A", "B", game_id=gid), box_row("B", "A", game_id=gid)
    # A's true count (100) is >3 from its estimate (88.8): A quarantined only.
    targets = build_targets([a, b], _true_pair(gid, 100, 89))
    home = {(gid, "A"): True, (gid, "B"): False}
    shared_rows, accounting = shared_game_targets(targets, home)
    assert shared_rows == []
    assert accounting["2021"]["one_side_admitted"] == 1


def test_shared_target_missing_pbp_and_playoffs_excluded() -> None:
    gid = "0022100011"
    a, b = box_row("A", "B", game_id=gid), box_row("B", "A", game_id=gid)
    targets = build_targets([a, b])  # no PBP at all
    home = {(gid, "A"): True, (gid, "B"): False}
    shared_rows, accounting = shared_game_targets(targets, home)
    assert shared_rows == []
    assert accounting["2021"]["neither_side_admitted"] == 1


# --- fixed #39 controls ------------------------------------------------------------


def test_fixed_controls_refit_formula_and_3993_unit() -> None:
    day = date(2021, 10, 20)
    dev_shared = [
        shared("0022100001", 2021, day, "A", "B", 100, 100),  # pace48 100
        shared("0022100002", 2021, day, "A", "B", 106, 104, minutes=53.0),  # 105*48/53
        shared("0022200001", 2022, day, "A", "B", 90, 90),  # pace48 90
    ]
    boxes = [
        box_row("A", "B", game_id="0022100001", poss_rep=100),
        box_row("B", "A", game_id="0022100001", poss_rep=102),
        box_row("A", "B", game_id="0022200001", minutes=53.0, poss_rep=106, season=2022),
        # 2023 box rows never enter the refit.
        box_row("A", "B", game_id="0022300001", poss_rep=50, season=2023),
    ]
    fixed = build_fixed_controls(dev_shared, boxes)
    assert fixed.pace48_true_refit == pytest.approx((100 + 105 * 48 / 53 + 90) / 3)
    # Per-team-game reported mean replicates #39's unit (99.93 in production).
    assert fixed.reported_per_team_game_mean == pytest.approx((100 + 102 + 106) / 3)
    assert fixed.pace48_reported_refit == pytest.approx((100 + 102 + 106 * 48 / 53) / 3)
    assert fixed.dev_shared_games == 3 and fixed.dev_reported_team_games == 3
    assert fixed.original_39_per_team_game == pytest.approx(99.93)


# --- prediction chronology and fallbacks ------------------------------------------


def _history_and_target() -> tuple[list[SharedGameTarget], list[ScheduledGame]]:
    hist = [
        shared("0022100001", 2021, date(2021, 10, 19), "A", "B", 95, 95),
        shared("0022100002", 2021, date(2021, 10, 21), "A", "C", 105, 105),
        shared("0022100003", 2021, date(2021, 10, 22), "B", "C", 100, 100),
    ]
    sched = [
        scheduled("0022100001", 2021, date(2021, 10, 19), "A", "B"),
        scheduled("0022100002", 2021, date(2021, 10, 21), "A", "C"),
        scheduled("0022100003", 2021, date(2021, 10, 22), "B", "C"),
        scheduled("0022100004", 2021, date(2021, 10, 23), "A", "B"),
    ]
    return hist, sched


def test_strictly_earlier_games_only_same_date_invisible() -> None:
    hist, sched = _history_and_target()
    base = {p.game_id: p for p in predict_schedule(sched, hist, FIXED)}
    poisoned = hist + [
        # Same-date and later games on 2021-10-23 must not move that day's forecast.
        shared("0022100004", 2021, date(2021, 10, 23), "A", "B", 250, 250),
        shared("0022100005", 2021, date(2021, 11, 1), "A", "B", 10, 10),
    ]
    after = {p.game_id: p for p in predict_schedule(sched, poisoned, FIXED)}
    assert after["0022100004"].pace_by_arm == base["0022100004"].pace_by_arm
    assert after["0022100004"].league_component_pace == base["0022100004"].league_component_pace
    assert after["0022100001"].pace_by_arm == base["0022100001"].pace_by_arm


def test_fallback_every_arm_same_keys_no_history() -> None:
    sched = [scheduled("0022100001", 2021, date(2021, 10, 19), "A", "B")]
    (pred,) = predict_schedule(sched, [], FIXED)
    assert set(pred.pace_by_arm) == set(ARMS)
    assert pred.pace_by_arm["candidate"] == pytest.approx(FIXED.pace48_true_refit)
    assert pred.pace_by_arm["fixed_39_per48"] == pytest.approx(FIXED.pace48_true_refit)
    assert pred.pace_by_arm["rolling_team"] == pytest.approx(FIXED.pace48_true_refit)
    assert "league:no_history_fixed_fallback" in pred.fallback_flags
    assert "level:fixed_fallback" in pred.fallback_flags
    assert pred.no_current_history
    assert pred.pace_p5 < pred.pace_p50 < pred.pace_p95
    assert pred.pace_p95 - pred.pace_p5 == pytest.approx(2 * Z90 * pred.pace_sd)


def test_opening_handoff_shrinks_to_prior_and_fortnight_slice() -> None:
    prior = [shared("0022000001", 2020, date(2021, 5, 1), "A", "B", 100, 100)]
    # One current-season game at pace 80, then a target the next day.
    current = [shared("0022100001", 2021, date(2021, 10, 19), "A", "B", 80, 80)]
    sched = [
        scheduled("0022100001", 2021, date(2021, 10, 19), "A", "B"),
        scheduled("0022100002", 2021, date(2021, 10, 20), "A", "B"),
        scheduled("0022100015", 2021, date(2021, 11, 2), "A", "B"),  # opening + 14
        scheduled("0022100016", 2021, date(2021, 11, 3), "A", "B"),  # opening + 15
    ]
    preds = {p.game_id: p for p in predict_schedule(sched, prior + current, FIXED)}
    day1 = preds["0022100002"]
    # (1*80 + 100*100)/101 with no recent-30 blend below 20 games.
    assert day1.league_component_pace == pytest.approx((80 + 100 * 100) / 101)
    assert day1.league_component_pace > 99.0  # handoff: prior dominates one game
    assert preds["0022100002"].opening_fortnight
    assert preds["0022100015"].opening_fortnight
    assert not preds["0022100016"].opening_fortnight


def test_no_current_history_uses_prior_carry_with_flag() -> None:
    prior = [
        shared("0022000001", 2020, date(2021, 5, 1), "A", "C", 110, 110),
        shared("0022000002", 2020, date(2021, 5, 2), "B", "C", 90, 90),
    ]
    sched = [scheduled("0022100001", 2021, date(2021, 10, 19), "A", "B")]
    (pred,) = predict_schedule(sched, prior, FIXED)
    assert pred.no_current_history
    assert "league:prior_only_handoff" in pred.fallback_flags
    assert any("no_current_season_history" in f for f in pred.fallback_flags)
    # Prior league mean is (110+90)/2 = 100; A's carried deviation is +5 (0.5*10).
    assert pred.home_tendency_pace is not None and pred.home_tendency_pace > 100.0


def test_rolling_control_is_simple_last10_average() -> None:
    hist = [
        shared("g1", 2021, date(2021, 10, 19), "A", "C", 90, 90),
        shared("g2", 2021, date(2021, 10, 20), "A", "C", 100, 100),
        shared("g3", 2021, date(2021, 10, 21), "B", "C", 110, 110),
    ]
    sched = [scheduled("g4", 2021, date(2021, 10, 22), "A", "B")]
    (pred,) = predict_schedule(sched, hist, FIXED)
    # A mean (90+100)/2 = 95, B mean 110 -> rolling control 102.5 exactly.
    assert pred.pace_by_arm["rolling_team"] == pytest.approx(102.5)
    assert pred.pace_by_arm["season_to_date"] == pytest.approx(102.5)


def test_opponent_adjustment_pulls_tendency_toward_league() -> None:
    # F plays at pace 120 against everyone; X's only current game is vs F at 110.
    hist = [
        shared("g1", 2021, date(2021, 10, 19), "F", "C", 120, 120),
        shared("g2", 2021, date(2021, 10, 20), "F", "D", 120, 120),
        shared("g3", 2021, date(2021, 10, 21), "X", "F", 110, 110),
    ]
    sched = [scheduled("g4", 2021, date(2021, 10, 22), "X", "C")]
    (pred,) = predict_schedule(sched, hist, FIXED)
    assert pred.home_tendency_pace is not None and pred.league_component_pace is not None
    # X's shrunk raw tendency (no opponent adjustment) would be
    # (110 + 8 * league_component) / 9; adjustment against fast F pulls the
    # tendency below that shrunk raw value.
    shrunk_raw = (110.0 + 8.0 * pred.league_component_pace) / 9.0
    assert pred.home_tendency_pace < shrunk_raw


def test_schedule_disruption_from_rest() -> None:
    hist = [shared("g1", 2021, date(2021, 10, 19), "A", "B", 100, 100)]
    sched = [
        scheduled("g1", 2021, date(2021, 10, 19), "A", "B"),
        scheduled("g2", 2021, date(2021, 10, 20), "A", "C"),  # A back-to-back
        scheduled("g3", 2021, date(2021, 10, 27), "B", "C"),  # B idle 8 days
    ]
    preds = {p.game_id: p for p in predict_schedule(sched, hist, FIXED)}
    assert preds["g2"].rest_home_days == 1
    assert preds["g2"].schedule_disruption
    assert preds["g3"].schedule_disruption
    assert not preds["g1"].schedule_disruption


def test_seasons_filter_keeps_rest_context_from_full_schedule() -> None:
    sched = [
        scheduled("g1", 2021, date(2022, 6, 1), "A", "B"),
        scheduled("g2", 2022, date(2022, 10, 20), "A", "C"),
    ]
    preds = predict_schedule(sched, [], FIXED, seasons=(2022,))
    assert [p.game_id for p in preds] == ["g2"]
    assert preds[0].rest_home_days == (date(2022, 10, 20) - date(2022, 6, 1)).days


# --- downstream separation ----------------------------------------------------------


def test_downstream_hand_computed() -> None:
    home, away, total, margin = downstream_scores(
        pace48=100.0,
        league_ppp=1.10,
        home_off_dev100=10.0,
        away_def_dev100=6.0,
        away_off_dev100=-4.0,
        home_def_dev100=2.0,
    )
    # home ppp100 = 110 + 0.5*(10+6) = 118; away = 110 + 0.5*(-4+2) = 109.
    assert (home, away) == (pytest.approx(118.0), pytest.approx(109.0))
    assert total == pytest.approx(227.0)
    assert margin == pytest.approx(9.0)


def test_level_alone_cannot_change_margin_pace_alone_scales_it() -> None:
    devs = dict(
        home_off_dev100=10.0, away_def_dev100=6.0, away_off_dev100=-4.0, home_def_dev100=2.0
    )
    _, _, total_fixed, margin_fixed = downstream_scores(100.0, 1.10, **devs)
    _, _, total_level, margin_level = downstream_scores(100.0, 1.20, **devs)
    _, _, total_pace, margin_pace = downstream_scores(110.0, 1.10, **devs)
    # League level cancels in the margin difference; pace scales both totals and margin.
    assert margin_level == pytest.approx(margin_fixed)
    assert total_level != pytest.approx(total_fixed)
    assert margin_pace == pytest.approx(margin_fixed * 1.10)
    assert total_pace == pytest.approx(total_fixed * 1.10)


def test_downstream_arms_orientation_flip() -> None:
    hist, sched = _history_and_target()
    preds = predict_schedule(sched, hist, FIXED)
    pred = preds[-1]
    arms = downstream_arms(pred, FIXED)
    assert arms["level_only"][1] == pytest.approx(arms["control"][1])  # type: ignore[arg-type]
    flipped = replace(
        pred,
        home_team_id=pred.away_team_id,
        away_team_id=pred.home_team_id,
        team_ids=(pred.team_ids[1], pred.team_ids[0]),
        off_dev100_by_team=(pred.off_dev100_by_team[1], pred.off_dev100_by_team[0]),
        def_dev100_by_team=(pred.def_dev100_by_team[1], pred.def_dev100_by_team[0]),
        home_off_dev100=pred.away_off_dev100,
        away_off_dev100=pred.home_off_dev100,
        home_def_dev100=pred.away_def_dev100,
        away_def_dev100=pred.home_def_dev100,
    )
    flipped_arms = downstream_arms(flipped, FIXED)
    assert flipped_arms["control"][0] == pytest.approx(arms["control"][0])
    assert flipped_arms["control"][1] == pytest.approx(-arms["control"][1])  # type: ignore[arg-type]


def test_regulation_actuals_are_ot_aware() -> None:
    ot = shared("g1", 2023, date(2023, 10, 24), "A", "B", 106, 104, 110, 104, minutes=53.0)
    assert ot.regulation_total() == pytest.approx(214 * 48 / 53)
    assert ot.regulation_margin_home_minus_away() == pytest.approx(6 * 48 / 53)
    reg = shared("g2", 2023, date(2023, 10, 25), "A", "B", 100, 100, 110, 104)
    assert reg.regulation_total() == pytest.approx(214.0)


# --- paired uncertainty ---------------------------------------------------------------


def test_paired_week_bootstrap_deterministic_and_monday_clusters() -> None:
    dates = [date(2026, 1, 5), date(2026, 1, 6), date(2026, 1, 12), date(2026, 1, 18)]
    actual = [100.0, 100.0, 100.0, 100.0]
    candidate = [101.0, 99.0, 102.0, 98.0]
    control = [110.0, 110.0, 110.0, 110.0]
    first = paired_week_bootstrap(actual, candidate, control, dates, draws=200)
    second = paired_week_bootstrap(actual, candidate, control, dates, draws=200)
    assert first == second  # seed 535 stream is reproducible
    assert first["method"] == "monday_sunday_week_resampling"
    assert first["n_weeks"] == 2  # Jan 18 (Sunday) joins the Jan 12 Monday week
    # Candidate abs errors are 1, 1, 2, 2 (mean 1.5); control errors are all 10.
    assert first["delta_mae"] == pytest.approx(1.5 - 10.0)
    lo, hi = first["ci95_mae"]
    assert lo <= hi


def test_paired_game_bootstrap_sensitivity_label() -> None:
    result = paired_game_bootstrap([100.0, 100.0], [101.0, 101.0], [103.0, 103.0], draws=50)
    assert result["method"] == "whole_game_resampling_sensitivity"
    assert result["delta_mae"] == pytest.approx(-2.0)


# --- scoring on identical keys --------------------------------------------------------


def _scoring_inputs() -> tuple[list[ScheduledGame], list[SharedGameTarget]]:
    games: list[SharedGameTarget] = []
    sched: list[ScheduledGame] = []
    day = date(2023, 10, 24)
    teams = [("A", "B"), ("C", "D"), ("A", "C"), ("B", "D"), ("A", "D"), ("B", "C")]
    for i in range(12):
        home, away = teams[i % len(teams)]
        pace = 96 + (i % 5)
        gid = f"00223000{i:02d}"
        games.append(shared(gid, 2023, day + timedelta(days=i * 3), home, away, pace, pace))
        sched.append(scheduled(gid, 2023, day + timedelta(days=i * 3), home, away))
    # One Silver game so both tiers appear.
    gid = "0022500001"
    games.append(shared(gid, 2025, date(2025, 10, 21), "A", "B", 102, 102))
    sched.append(scheduled(gid, 2025, date(2025, 10, 21), "A", "B"))
    # A scheduled-but-unscored Silver game: fallback prediction, no target.
    sched.append(scheduled("0022500002", 2025, date(2025, 10, 22), "A", "C"))
    return sched, games


def test_score_predictions_same_keys_and_sets() -> None:
    sched, games = _scoring_inputs()
    preds = predict_schedule(sched, games, FIXED, seasons=(2023, 2025))
    assert len(preds) == 14  # every scheduled game, fallback included
    scored = score_predictions(preds, games, FIXED, bootstrap_draws=50)
    gold = scored["sets"]["gold_2023_24"]
    assert gold["games_scored"] == 12
    for arm in ARMS:
        assert gold["pace"][arm]["n"] == 12  # identical keys for every arm
    assert 0.0 <= gold["interval_coverage_90"] <= 1.0
    effects = gold["downstream_regulation"]["effects_vs_control"]
    assert effects["level_only"]["mean_abs_margin_change"] == pytest.approx(0.0)
    assert effects["level_only"]["mean_abs_total_change"] >= 0.0
    silver = scored["sets"]["silver_2025_26"]
    assert silver["games_scored"] == 1
    assert scored["sets"]["gold_pooled"]["games_scored"] == 12
    assert scored["sets"]["development_2021_22"]["games_scored"] == 0
    opening = gold["slices"]["opening_fortnight"]
    assert opening["games"] > 0


def test_coverage_accounting_counts_fallback_predictions() -> None:
    sched, games = _scoring_inputs()
    preds = predict_schedule(sched, games, FIXED, seasons=(2023, 2025))
    accounting = coverage_accounting(sched, preds, games, {})
    silver = accounting["2025"]
    assert silver["eligible_scheduled_games"] == 2
    assert silver["predictions_issued"] == 2
    assert silver["scored_shared_games"] == 1
    assert silver["fallback_predictions"] == 1
    assert silver["paired_coverage_pct"] == pytest.approx(50.0)


# --- #536 frozen projected player signal -------------------------------------------


def test_player_signal_pace_scaling_hand_computed() -> None:
    # ensemble = intercept + raw, raw proportional to pace; intercept fixed.
    assert player_signal_margin_at_pace(10.0, 2.0, 100.0, 100.0) == pytest.approx(10.0)
    assert player_signal_margin_at_pace(10.0, 2.0, 100.0, 110.0) == pytest.approx(10.8)
    assert player_signal_margin_at_pace(10.0, 2.0, 100.0, 50.0) == pytest.approx(6.0)
    with pytest.raises(ValueError, match="positive"):
        player_signal_margin_at_pace(10.0, 2.0, 0.0, 100.0)


def test_player_signal_same_unit_arm_difference_hand_computed() -> None:
    # Both pace arms share the frozen per-game reconstruction denominator;
    # their difference uses only true per-48 numerators:
    # (110 - 98) / 100 * (12 - 2) = 1.2.
    candidate = player_signal_margin_at_pace(12.0, 2.0, 100.0, 110.0)
    fixed = player_signal_margin_at_pace(12.0, 2.0, 100.0, 98.0)
    assert candidate - fixed == pytest.approx(1.2)


def test_score_player_signal_matched_overlap_and_level_identity() -> None:
    sched, games = _scoring_inputs()
    preds = predict_schedule(sched, games, FIXED, seasons=(2023, 2025))
    signals = {
        g.game_id: PlayerSignalGame(
            game_id=g.game_id,
            season_start_year=g.season_start_year,
            projected_margin=12.0,
            fixture_margin=float(g.pts_by_team[0] - g.pts_by_team[1]),
        )
        for g in games
    }
    scored = score_player_signal(
        preds,
        games,
        signals,
        FIXED,
        ensemble_intercept=2.0,
        frozen_pace=100.0,
        bootstrap_draws=50,
    )
    gold = scored["sets"]["gold_2023_24"]
    assert gold["overlap_scored"] == 12
    assert gold["orientation_mismatches_vs_box"] == 0
    # Actual regulation margin is 110-100=10 in every synthetic game.
    assert gold["margin_regulation"]["control"]["mae"] == pytest.approx(2.0)
    assert gold["level_only_effect_vs_control"]["mean_abs_margin_change"] == 0.0
    assert gold["pace_only_effect_vs_control"]["mean_abs_margin_change"] > 0.0
    # Primary same-unit contrast (candidate per-48 vs fixed per-48), both intervals.
    contrast = gold["pace_only_vs_pace_only_fixed"]
    assert contrast["mean_abs_delta"] > 0.0
    assert contrast["week"]["delta_mae"] == pytest.approx(
        gold["margin_regulation"]["pace_only"]["mae"]
        - gold["margin_regulation"]["pace_only_fixed"]["mae"]
    )
    assert contrast["week"]["ci95_mae"] is not None
    assert contrast["game_sensitivity"]["ci95_mae"] is not None
    assert "diagnostic_pace_only_minus_control_unit_mixed" in gold
    assert "unavailable" in gold["totals"]
    assert scored["sets"]["silver_2025_26"]["overlap_scored"] == 1
    assert scored["sets"]["gold_pooled"]["overlap_scored"] == 12


def test_score_player_signal_no_overlap_is_reported_not_faked() -> None:
    sched, games = _scoring_inputs()
    preds = predict_schedule(sched, games, FIXED, seasons=(2023,))
    scored = score_player_signal(
        preds,
        games,
        {},
        FIXED,
        ensemble_intercept=2.0,
        frozen_pace=100.0,
        bootstrap_draws=10,
    )
    assert scored["sets"]["gold_2023_24"]["overlap_scored"] == 0
    assert scored["sets"]["gold_2023_24"]["fixture_regular_games"] == 0


def test_verify_file_hash_fail_closed(tmp_path: Path) -> None:
    path = tmp_path / "x.bin"
    path.write_bytes(b"abc")
    digest = verify_file_hash(
        path, "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    )
    assert len(digest) == 64
    with pytest.raises(ValueError, match="differs from the pin"):
        verify_file_hash(path, "0" * 64)
