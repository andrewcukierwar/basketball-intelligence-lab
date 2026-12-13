"""Synthetic tests for #568 possession-level game simulation."""

from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from bil.models import m12_simulation as sim
from bil.models.m12_rotations import RotationDraw
from bil.models.m12_team_counts import Rates, team_line


def _rotation_draw(minutes: dict[int, float], *, ot_periods: int = 0) -> RotationDraw:
    total_slices = 48 + 5 * ot_periods
    lineups = tuple(
        frozenset(pid for pid, mins in sorted(minutes.items()) if mins > 0) for _ in range(48)
    )
    # regulation_minutes is the accounting consumed by the simulator; the
    # lineups tuple here is only a shape placeholder for manual fixtures.
    return RotationDraw(
        minutes=dict(minutes),
        regulation_minutes=dict(minutes),
        normalized_minutes=dict(minutes),
        active=frozenset(minutes),
        starters=frozenset(list(minutes)[:5]),
        ot_periods=ot_periods,
        lineups=lineups[:total_slices] if total_slices <= 48 else lineups,
    )


def test_neutral_lineup_parity_exact():
    game = sim.synthetic_game_input()
    assert game.home_rotation is not None
    expected = sim.expected_rotation_minutes(game.home_rotation)
    effects = dict(game.home_effects)
    off_delta, def_delta = sim.personnel_deltas(effects, dict(expected), expected)
    assert off_delta == 0.0
    assert def_delta == 0.0
    adjusted = sim.adjusted_conversions(game.home_rates, off_delta, 0.0)
    assert adjusted.shift == 0.0
    line = team_line(99.0, game.home_rates.rates)
    assert adjusted.conv_two == pytest.approx(
        game.home_rates.rates.made_two_per_fga / (1.0 - game.home_rates.rates.three_share)
    )
    assert adjusted.conv_three == pytest.approx(
        game.home_rates.rates.made_three_per_fga / game.home_rates.rates.three_share
    )
    converted_points = (
        2.0 * adjusted.conv_two * (1.0 - game.home_rates.rates.three_share)
        + 3.0 * adjusted.conv_three * game.home_rates.rates.three_share
    )
    assert converted_points == pytest.approx(
        2.0 * line.made_twos / line.fga + 3.0 * line.made_threes / line.fga, rel=1e-12
    )


def test_creator_absence_moves_efficiency_without_bonus_term():
    game = sim.synthetic_game_input()
    assert game.home_rotation is not None and game.away_rotation is not None
    expected = sim.expected_rotation_minutes(game.home_rotation)
    # Seeded draw: top creator (player 1) absent; his minutes go to player 12.
    draw_minutes = dict(expected)
    creator_minutes = draw_minutes.pop(1)
    draw_minutes[12] = draw_minutes.get(12, 0.0) + creator_minutes
    off_delta, _def_delta = sim.personnel_deltas(game.home_effects, draw_minutes, expected)
    assert off_delta < 0.0  # creator off +8 vs replacement off -1
    # B1 magnitude: full swap of creator (expected m minutes) to player 12
    # changes the delta by exactly (m/48) * (eff_12 - eff_1) = (m/48) * -9.
    assert off_delta == pytest.approx((expected[1] / 48.0) * (-1.0 - 8.0), rel=1e-12)
    assert off_delta == pytest.approx(-6.92, abs=0.01)
    neutral = sim.adjusted_conversions(game.home_rates, 0.0, 0.0)
    absent = sim.adjusted_conversions(game.home_rates, off_delta, 0.0)
    assert absent.conv_two < neutral.conv_two
    assert absent.conv_three < neutral.conv_three

    # End-to-end with the same seed: absent-creator means score less.
    away_expected = sim.expected_rotation_minutes(game.away_rotation)
    override = (
        _rotation_draw(draw_minutes),
        _rotation_draw(dict(away_expected)),
    )
    cfg = sim.SimulationConfig(n_draws=2500, seed=42, skill_mode="fixed")
    with_creator = sim.simulate_games(
        game,
        cfg,
        rotation_override=(_rotation_draw(dict(expected)), _rotation_draw(dict(away_expected))),
    )
    without = sim.simulate_games(game, cfg, rotation_override=override)
    assert np.mean([d.home_points for d in without.draws]) < np.mean(
        [d.home_points for d in with_creator.draws]
    )
    assert np.mean([d.margin for d in without.draws]) < np.mean(
        [d.margin for d in with_creator.draws]
    )
    assert all(d.home_off_delta < 0 for d in without.draws)


def test_no_additive_margin_bonus_path_in_source():
    source = Path(sim.__file__).read_text(encoding="utf-8")
    assert "margin_bonus" not in source
    assert "BONUS_MARGIN" not in source
    assert "margin +=" not in source
    # The only personnel effect on scoring is through conversion shifts.
    assert "adjusted_conversions" in source


def test_and_one_fixture():
    draw = sim.and_one_fixture_draw()
    assert (draw.home_points, draw.away_points) == (30, 0)
    assert draw.home.and_one_trips == 10
    assert draw.home.fta == 10 and draw.home.ftm == 10
    assert draw.home.made_two == 10
    sim.reconcile_draw(draw)


def test_oreb_continuation_and_live_turnover_fixtures():
    draw = sim.oreb_continuation_fixture_draw()
    assert draw.home.fga == 2
    assert draw.home.shot_starts == 1
    assert draw.home.continuation_attempts == 1
    assert draw.home.points == 2
    assert draw.away.turnovers_live == 1
    assert draw.away.turnovers_dead == 0

    live = sim.live_turnover_fixture_draw()
    assert live.home.turnovers_live == 1
    assert (live.home_points, live.away_points) == (0, 2)


def test_tied_regulation_goes_to_overtime():
    draw = sim.tied_regulation_ot_fixture_draw()
    assert draw.ot_periods == 1
    assert (draw.home_points, draw.away_points) == (4, 2)
    assert draw.home.trips == draw.away.trips == 3  # 2 reg + 1 OT per team
    # Regulation-only pace 2 would tie 2-2; OT trips are max(1, round(2*5/48))=1.
    assert draw.possessions_ot_per_team_per_period == 1
    sim.reconcile_draw(draw)


def test_nontermination_guards_fire():
    assert sim.nonterminating_fixture()["error"] == "NonterminatingSequenceError"
    assert sim.ot_cap_fixture()["error"] == "NonterminatingSequenceError"
    assert sim.MAX_OT_PERIODS == 4
    assert sim.MAX_ATTEMPTS_PER_TRIP == 12


def test_reconciliation_rejects_tampered_draws():
    draw = sim.and_one_fixture_draw()
    tampered_points = replace(draw, home_points=draw.home_points + 1)
    with pytest.raises(sim.ReconciliationError):
        sim.reconcile_draw(tampered_points)
    tampered_fta = replace(draw, home=replace(draw.home, fta=draw.home.fta + 1))
    with pytest.raises(sim.ReconciliationError):
        sim.reconcile_draw(tampered_fta)
    tampered_trips = replace(draw, home=replace(draw.home, trips=draw.home.trips - 1))
    with pytest.raises(sim.ReconciliationError):
        sim.reconcile_draw(tampered_trips)
    # NB7: attempts-per-trip cap is re-asserted post-play, not only in-play.
    tampered_attempts = replace(draw, max_attempts_in_trip=draw.max_attempts_in_trip + 99)
    with pytest.raises(sim.ReconciliationError):
        sim.reconcile_draw(tampered_attempts)
    assert draw.max_attempts_in_trip <= sim.MAX_ATTEMPTS_PER_TRIP


def test_seeded_reproducibility_and_pace_coupling():
    game = sim.synthetic_game_input()
    cfg = sim.SimulationConfig(n_draws=400, seed=7)
    first = sim.simulate_games(game, cfg)
    second = sim.simulate_games(game, cfg)
    assert [d.home_points for d in first.draws] == [d.home_points for d in second.draws]
    assert [d.pace_draw for d in first.draws] == [d.pace_draw for d in second.draws]
    different = sim.simulate_games(game, replace(cfg, seed=8))
    assert [d.home_points for d in different.draws] != [d.home_points for d in first.draws]
    # Shared pace couples team totals positively.
    coupled = replace(game, pace_sd=12.0)
    result = sim.simulate_games(coupled, replace(cfg, seed=11))
    arr = result.arrays()
    corr = float(np.corrcoef(arr["home"], arr["away"])[0, 1])
    assert corr > 0.2
    # Both teams always receive the same number of trips on every draw.
    for draw in result.draws:
        assert draw.home.trips == draw.away.trips


def test_fixed_vs_sampled_skill_states_separable():
    game = sim.synthetic_game_input()
    assert game.home_rotation is not None and game.away_rotation is not None
    expected = sim.expected_rotation_minutes(game.home_rotation)
    draw_minutes = dict(expected)
    draw_minutes[1] = draw_minutes.get(1, 0.0) + 6.0
    draw_minutes[6] = draw_minutes.get(6, 0.0) - 6.0  # player 6 expects ~21 minutes
    override = (
        _rotation_draw(draw_minutes),
        _rotation_draw(dict(sim.expected_rotation_minutes(game.away_rotation))),
    )
    fixed = sim.simulate_games(
        game,
        sim.SimulationConfig(n_draws=200, seed=3, skill_mode="fixed"),
        rotation_override=override,
    )
    sampled = sim.simulate_games(
        game,
        sim.SimulationConfig(n_draws=200, seed=3, skill_mode="sampled"),
        rotation_override=override,
    )
    fixed_deltas = {d.home_off_delta for d in fixed.draws}
    sampled_deltas = [d.home_off_delta for d in sampled.draws]
    assert len(fixed_deltas) == 1
    assert float(np.std(sampled_deltas)) > 0.0


def test_summary_probabilities_from_same_draws():
    game = sim.synthetic_game_input()
    result = sim.simulate_games(game, sim.SimulationConfig(n_draws=500, seed=5))
    metrics = sim.summarize_result(result)
    assert 0.0 <= metrics.win_prob_home <= 1.0
    assert 0.0 <= metrics.ot_prob <= 1.0
    assert 0.0 <= metrics.blowout_prob <= 1.0
    assert metrics.blowout_home_prob <= metrics.blowout_prob + 1e-12
    margin_tail = metrics.quantiles["margin"]
    assert margin_tail["q05"] <= margin_tail["q50"] <= margin_tail["q95"]
    line = sim.deterministic_game(game)
    assert metrics.home_mean == pytest.approx(line.home.points, rel=0.05)
    assert metrics.away_mean == pytest.approx(line.away.points, rel=0.05)


def test_invalid_inputs_fail_loudly():
    with pytest.raises(sim.SimulationInputError):
        sim.SimulationRates.from_team_rates(
            Rates(0.4, 0.3, 0.2, 0.1, 0.3, 0.75, 0.1, 0.0, 0.0), tov_live_share=1.5
        )
    with pytest.raises(sim.SimulationInputError):
        sim.SimulationRates.from_team_rates(Rates(0.4, 0.9, 0.2, 0.1, 0.3, 0.75, 0.1, 0.0, 0.0))
    game = sim.synthetic_game_input()
    with pytest.raises(sim.SimulationInputError):
        replace(game, pace_mean=0.0)
    with pytest.raises(sim.SimulationInputError):
        sim.SimulationConfig(n_draws=0)
    with pytest.raises(sim.SimulationInputError):
        sim.personnel_deltas({}, {1: 100.0}, {1: 240.0})


def test_player_effect_adapter_from_impact_rating_shape():
    class FakeRating:
        player_id = "203507"
        off_per100 = 3.5
        def_per100 = -1.0
        uncertainty_off_per100 = 2.0
        uncertainty_def_per100 = 1.0

    effect = sim.PlayerEffect.from_impact_rating(FakeRating())
    assert effect.player_id == 203507
    assert effect.off_per100 == 3.5


def test_full_swap_magnitude_is_minutes_over_48():
    # B1: swapping m minutes from a to b changes delta by (m/48)*(eff_b-eff_a).
    game = sim.synthetic_game_input()
    assert game.home_rotation is not None
    expected = sim.expected_rotation_minutes(game.home_rotation)
    draw_minutes = dict(expected)
    moved = draw_minutes[2]
    draw_minutes[2] = 0.0
    draw_minutes[7] = draw_minutes.get(7, 0.0) + moved
    off_delta, def_delta = sim.personnel_deltas(game.home_effects, draw_minutes, expected)
    eff2 = game.home_effects[2]
    eff7 = game.home_effects[7]
    assert off_delta == pytest.approx((moved / 48.0) * (eff7.off_per100 - eff2.off_per100))
    assert def_delta == pytest.approx((moved / 48.0) * (eff7.def_per100 - eff2.def_per100))


def test_poisson_control_ties_split_half():
    home = np.array([10.0, 10.0, 5.0, 9.0])
    away = np.array([10.0, 5.0, 5.0, 9.0])
    plain = sim.summarize_arrays(home, away)
    split = sim.summarize_arrays(home, away, tie_split=True)
    assert plain.tie_prob == pytest.approx(0.75)
    assert plain.win_prob_home == pytest.approx(0.25)
    assert split.win_prob_home == pytest.approx(0.625)


def test_deadball_residual_diagnostics():
    game = sim.synthetic_game_input()
    diag = sim.deadball_diagnostics(game.home_rates)
    assert diag["clipped"] is False
    assert diag["residual_per_fga"] == pytest.approx(0.02, abs=1e-9)
    clipped = sim.SimulationRates.from_team_rates(
        Rates(
            three_share=0.4,
            made_two_per_fga=0.3,
            made_three_per_fga=0.2,
            turnovers_per_possession=0.1,
            free_throws_per_fga=0.05,
            ft_conversion=0.75,
            separate_trips_per_fga=0.05,
            and_ones_per_fga=0.0,
            continuation=0.0,
        )
    )
    diag2 = sim.deadball_diagnostics(clipped)
    assert diag2["clipped"] is True
    assert diag2["per_fga_used"] == 0.0


def test_verdict_is_labelled_provisional():
    calibration = {
        "aggregates": {
            "n_games": 40,
            "coverage": {"margin_80": 0.80},
            "pit_margin": {"ks": 0.10},
            "win_logloss_sim": 0.65,
            "win_logloss_control": 0.67,
        }
    }
    verdict, reasons = sim.verdict_from_calibration(calibration)
    assert verdict == "retain_simulation_for_distribution_use_PROVISIONAL"
    assert any("PROVISIONAL" in reason for reason in reasons)


def test_output_dir_refuses_overwrite(tmp_path):
    existing = tmp_path / "already"
    existing.mkdir()
    with pytest.raises(FileExistsError):
        sim._validate_output_dir(existing)  # noqa: SLF001 - CLI guard under test
