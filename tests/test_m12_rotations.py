"""Synthetic tests for issue #567 joint rotation sampler (no live data)."""

from __future__ import annotations

import math
from datetime import date, timedelta
from pathlib import Path

import pytest

from bil.models import m12_rotations as rot
from bil.models.availability_calibration import (
    CalibrationRow,
    HistoryFeatures,
    label_outcome,
    train_stats,
)


def _cfg(**kw: object) -> rot.SamplerConfig:
    base: dict[str, object] = {
        "n_draws": 120,
        "seed": 567,
        "ot_probability": 0.0,
        "store_lineups": True,
    }
    base.update(kw)
    return rot.SamplerConfig(**base)  # type: ignore[arg-type]


def test_scenario_invariants_all_fixtures() -> None:
    games = rot.synthetic_scenario_games()
    assert set(games) == {
        "base",
        "two_absences",
        "questionable_creator",
        "minutes_limit",
        "short_roster",
    }
    for name, game in games.items():
        result = rot.sample_rotations(game, _cfg(n_draws=150))
        assert result.n_succeeded == 150, name
        assert result.infeasible_rate == 0.0
        for draw in result.draws:
            assert rot.invariant_violations(draw, game) == (), name
            assert math.fsum(draw.regulation_minutes.values()) == 240.0
            assert math.fsum(draw.minutes.values()) == 240.0
            assert len(draw.lineups) == 48
            assert all(len(lineup) == 5 for lineup in draw.lineups)
            assert draw.lineups[0] == draw.starters
            assert len(draw.starters) == 5
        summary = rot.scenario_summary(
            name, game, result, rot.deterministic_control(game), seed=567
        )
        assert summary["starter_count_values"] == [5]
        assert summary["max_regulation_sum_deviation"] == 0.0


def test_ot_adds_exactly_25_team_minutes_per_period() -> None:
    game = rot.synthetic_scenario_games()["base"]
    for periods, raw_total, slices in ((1, 265.0, 53), (2, 290.0, 58)):
        result = rot.sample_rotations(game, _cfg(n_draws=40, fixed_ot_periods=periods))
        assert result.n_succeeded == 40
        for draw in result.draws:
            assert draw.ot_periods == periods
            assert math.fsum(draw.minutes.values()) == raw_total
            assert math.fsum(draw.regulation_minutes.values()) == 240.0
            assert len(draw.lineups) == slices
            assert rot.invariant_violations(draw, game) == ()


def test_confirmed_outs_and_minutes_limit_respected() -> None:
    games = rot.synthetic_scenario_games()
    two = rot.sample_rotations(games["two_absences"], _cfg(n_draws=120))
    for draw in two.draws:
        assert draw.minutes[1] == 0.0 and draw.minutes[2] == 0.0
        assert 1 not in draw.active and 2 not in draw.starters
        assert all(1 not in lineup and 2 not in lineup for lineup in draw.lineups)
    limited = rot.sample_rotations(games["minutes_limit"], _cfg(n_draws=120))
    for draw in limited.draws:
        assert draw.minutes[3] <= 20.0
        assert draw.regulation_minutes[3] <= 20.0


def test_short_roster_eight_eligible() -> None:
    game = rot.synthetic_scenario_games()["short_roster"]
    assert len(game.players) == 8
    result = rot.sample_rotations(game, _cfg(n_draws=100))
    eligible = set(game.player_ids())
    for draw in result.draws:
        assert set(draw.active) <= eligible
        assert rot.invariant_violations(draw, game) == ()


def test_seed_reproducibility_and_seed_sensitivity() -> None:
    game = rot.synthetic_scenario_games()["base"]
    a = rot.sample_rotations(game, _cfg(n_draws=60, seed=11))
    b = rot.sample_rotations(game, _cfg(n_draws=60, seed=11))
    c = rot.sample_rotations(game, _cfg(n_draws=60, seed=12))
    assert [(d.minutes, d.starters, d.lineups) for d in a.draws] == [
        (d.minutes, d.starters, d.lineups) for d in b.draws
    ]
    assert [(d.minutes, d.starters) for d in a.draws] != [(d.minutes, d.starters) for d in c.draws]


def _exact_marginal_game() -> rot.TeamGameInput:
    # sum(P(start)) = 5*0.9 + 0.4 + 0.1 = 5 exactly, so pi == P(start).
    players = [rot.PlayerInput(i, 0.9, 1.0, 30.0) for i in range(1, 6)]
    players.append(rot.PlayerInput(6, 0.8, 0.5, 20.0))
    players.append(rot.PlayerInput(7, 0.5, 0.2, 18.0))
    for pid, pp in ((8, 0.7), (9, 0.6), (10, 0.4), (11, 0.3), (12, 0.2)):
        players.append(rot.PlayerInput(pid, pp, 0.01, 15.0))
    return rot.make_team_game(game_id="marg", team_id="T", players=players)


def test_starter_inclusion_targets_preserve_marginals_algebraically() -> None:
    game = _exact_marginal_game()
    pi, q = rot.starter_inclusion_probabilities(game.players)
    assert math.fsum(pi.values()) == pytest.approx(5.0)
    for player in game.players:
        assert 0.0 <= pi[player.player_id] <= player.p_play
        implied = pi[player.player_id] + (1.0 - pi[player.player_id]) * q[player.player_id]
        if pi[player.player_id] < 1.0:
            assert implied == pytest.approx(player.p_play)


def test_marginal_reproduction_within_mc_tolerance() -> None:
    game = _exact_marginal_game()
    result = rot.sample_rotations(game, _cfg(n_draws=2000, seed=42, store_lineups=False))
    summary = rot.scenario_summary("marg", game, result, rot.deterministic_control(game), seed=42)
    # MC se ~0.009 at n=2000; frozen tolerance 0.04 is >4x the max se.
    assert summary["marginal_max_play"] <= 0.04
    assert summary["marginal_mae_play"] <= 0.02
    for row in summary["per_player"]:
        assert row["sim_play_freq"] == pytest.approx(row["p_play_input"], abs=0.04)


def test_independent_mode_marginal_reproduction() -> None:
    # All players startable with small bench start probs: the <5-active
    # conditioning event is negligible, so Bernoulli marginals hold.
    players = [rot.PlayerInput(i, 0.9, 0.9, 30.0) for i in range(1, 6)]
    players.append(rot.PlayerInput(6, 0.8, 0.10, 20.0))
    players.append(rot.PlayerInput(7, 0.6, 0.05, 18.0))
    for pid, pp in ((8, 0.7), (9, 0.6), (10, 0.5), (11, 0.4), (12, 0.3)):
        players.append(rot.PlayerInput(pid, pp, 0.02, 15.0))
    game = rot.make_team_game(game_id="ind", team_id="T", players=players)
    result = rot.sample_rotations(
        game,
        _cfg(n_draws=2000, seed=43, active_mode=rot.ACTIVE_MODE_INDEPENDENT, store_lineups=False),
    )
    summary = rot.scenario_summary("ind", game, result, rot.deterministic_control(game), seed=43)
    assert summary["infeasible_rate"] == 0.0
    assert summary["marginal_max_play"] <= 0.05


def test_absence_conditioning_raises_backup_minutes() -> None:
    games = rot.synthetic_scenario_games()
    base = rot.sample_rotations(games["base"], _cfg(n_draws=800, seed=7, store_lineups=False))
    two = rot.sample_rotations(
        games["two_absences"], _cfg(n_draws=800, seed=7, store_lineups=False)
    )
    base_means = {
        row["player_id"]: row["sim_mean_minutes_norm"]
        for row in rot.scenario_summary(
            "base", games["base"], base, rot.deterministic_control(games["base"]), seed=7
        )["per_player"]
    }
    two_means = {
        row["player_id"]: row["sim_mean_minutes_norm"]
        for row in rot.scenario_summary(
            "two",
            games["two_absences"],
            two,
            rot.deterministic_control(games["two_absences"]),
            seed=7,
        )["per_player"]
    }
    bench_ids = list(range(6, 13))
    base_bench = math.fsum(base_means[i] for i in bench_ids) / len(bench_ids)
    two_bench = math.fsum(two_means[i] for i in bench_ids) / len(bench_ids)
    assert two_bench > base_bench + 2.0
    assert two_means[1] == 0.0 and two_means[2] == 0.0


def test_rejection_accounting_independent_mode() -> None:
    players = tuple(rot.PlayerInput(i, 0.55, 0.6, 25.0) for i in range(1, 9))
    game = rot.make_team_game(game_id="low", team_id="T", players=players)
    result = rot.sample_rotations(
        game,
        _cfg(
            n_draws=60,
            seed=5,
            active_mode=rot.ACTIVE_MODE_INDEPENDENT,
            max_attempts_per_draw=3,
            store_lineups=False,
        ),
    )
    assert result.n_succeeded + result.infeasible_slots == 60
    assert result.infeasible_slots > 0
    assert result.rejected_attempts > 0
    assert result.total_attempts == result.n_succeeded + result.rejected_attempts
    assert sum(result.rejection_reason_map.values()) == result.rejected_attempts
    assert result.infeasible_rate == pytest.approx(result.infeasible_slots / 60)
    for draw in result.draws:
        assert len(draw.starters) == 5
        assert rot.invariant_violations(draw, game) == ()


def test_infeasible_and_invalid_inputs_fail_loudly() -> None:
    with pytest.raises(rot.InfeasibleRosterError):
        rot.make_team_game(game_id="g", team_id="T", players=())
    few = tuple(rot.PlayerInput(i, 0.9, 0.9, 30.0) for i in range(1, 5)) + (
        rot.PlayerInput(5, 0.0, 0.0, 20.0),
    )
    game = rot.make_team_game(game_id="g", team_id="T", players=few)
    with pytest.raises(rot.InfeasibleRosterError, match="at least five"):
        rot.sample_rotations(game, _cfg())
    # Only four players can ever start.
    no_starters = tuple(rot.PlayerInput(i, 0.9, 0.9 if i <= 4 else 0.0, 30.0) for i in range(1, 13))
    game = rot.make_team_game(game_id="g", team_id="T", players=no_starters)
    with pytest.raises(rot.InfeasibleRosterError, match="P\\(start\\)"):
        rot.sample_rotations(game, _cfg())
    # Impossible minutes caps (regulation-only).
    capped = tuple(rot.PlayerInput(i, 0.9, 0.5, 30.0, minutes_limit=10.0) for i in range(1, 13))
    game = rot.make_team_game(game_id="g", team_id="T", players=capped)
    with pytest.raises(rot.InfeasibleRosterError, match="caps"):
        rot.sample_rotations(game, _cfg())
    # Contradictory confirmed-out.
    bad = rot.PlayerInput(1, 0.8, 0.5, 30.0, confirmed_out=True)
    rest = tuple(rot.PlayerInput(i, 0.9, 0.9, 30.0) for i in range(2, 13))
    game = rot.make_team_game(game_id="g", team_id="T", players=(bad,) + rest)
    with pytest.raises(rot.RotationInputError, match="confirmed out"):
        rot.sample_rotations(game, _cfg())
    with pytest.raises(rot.RotationInputError):
        rot.PlayerInput(1, 1.2, 0.5, 30.0)
    with pytest.raises(rot.RotationInputError):
        rot.PlayerInput(1, 0.9, -0.1, 30.0)
    with pytest.raises(rot.RotationInputError):
        rot.make_team_game(
            game_id="g",
            team_id="T",
            players=(rot.PlayerInput(1, 0.9, 0.5, 30.0),) * 2,
        )


def test_deterministic_control_raw_and_renormalized() -> None:
    game = rot.synthetic_scenario_games()["base"]
    control = rot.deterministic_control(game)
    expected_raw = {p.player_id: p.p_play * p.cond_minutes for p in game.players}
    assert control.raw_expected == pytest.approx(expected_raw)
    assert control.raw_team_total == pytest.approx(sum(expected_raw.values()))
    assert control.raw_team_total != pytest.approx(240.0)
    assert control.renormalized is not None
    assert math.fsum(control.renormalized.values()) == pytest.approx(240.0)
    for pid, raw in expected_raw.items():
        assert control.renormalized[pid] == pytest.approx(raw * 240.0 / control.raw_team_total)
    # Confirmed-out player: raw and renormalized both zero in the scenario.
    two_control = rot.deterministic_control(rot.synthetic_scenario_games()["two_absences"])
    assert two_control.raw_expected[1] == 0.0
    assert two_control.renormalized is not None
    assert two_control.renormalized[1] == 0.0


def test_questionable_creator_marginal() -> None:
    game = rot.synthetic_scenario_games()["questionable_creator"]
    result = rot.sample_rotations(game, _cfg(n_draws=2000, seed=3, store_lineups=False))
    summary = rot.scenario_summary("qc", game, result, rot.deterministic_control(game), seed=3)
    creator = summary["per_player"][0]
    assert creator["player_id"] == 1
    assert creator["p_play_input"] == 0.5
    assert creator["sim_play_freq"] == pytest.approx(0.5, abs=0.05)


def test_independent_mode_invariants_and_starter_count() -> None:
    game = rot.synthetic_scenario_games()["base"]
    result = rot.sample_rotations(game, _cfg(n_draws=120, active_mode=rot.ACTIVE_MODE_INDEPENDENT))
    for draw in result.draws:
        assert rot.invariant_violations(draw, game) == ()
        assert len(draw.starters) == 5
        assert draw.lineups[0] == draw.starters


def test_invariant_verification_catches_tampered_draw() -> None:
    game = rot.synthetic_scenario_games()["base"]
    result = rot.sample_rotations(game, _cfg(n_draws=5))
    good = result.draws[0]
    bad_minutes = dict(good.minutes)
    bad_minutes[1] = bad_minutes.get(1, 0.0) + 7.0
    bad = rot.RotationDraw(
        minutes=bad_minutes,
        regulation_minutes=good.regulation_minutes,
        normalized_minutes=good.normalized_minutes,
        active=good.active,
        starters=good.starters,
        ot_periods=good.ot_periods,
        lineups=good.lineups,
    )
    assert rot.invariant_violations(bad, game) != ()
    with pytest.raises(rot.RotationInvariantError):
        rot.assert_invariants(bad, game)


class _StubRng:
    """Mocked RNG replicating the reviewer NB2 boundary scenario."""

    def permutation(self, n: int) -> list[int]:
        return list(range(n))

    def random(self) -> float:
        return 1.0 - 1e-16


def test_systematic_pps_never_selects_zero_pi_player_at_boundary() -> None:
    pi = [1.0, 1.0, 1.0, 1.0, 1.0 - 1e-12, 0.0]
    selected = rot._systematic_pps(pi, _StubRng())  # type: ignore[arg-type]
    assert 5 not in selected
    assert set(selected) <= {0, 1, 2, 3, 4}
    assert all(pi[i] > 0.0 for i in selected)


def test_apply_scenario_chaining_preserves_confirmed_outs() -> None:
    base = rot.synthetic_scenario_games()["base"].players
    once = rot.apply_scenario(base, confirmed_outs=(1, 2))
    chained = rot.apply_scenario(once, minutes_limits={3: 20.0})
    by_id = {p.player_id: p for p in chained}
    assert by_id[1].confirmed_out and by_id[1].p_play == 0.0
    assert by_id[2].confirmed_out and by_id[2].p_play == 0.0
    assert by_id[3].minutes_limit == 20.0
    with pytest.raises(rot.RotationInputError, match="confirmed out"):
        rot.apply_scenario(once, p_play_overrides={1: 0.5})
    zeroed = rot.apply_scenario(once, p_play_overrides={1: 0.0})
    assert {p.player_id: p for p in zeroed}[1].confirmed_out


def test_cap_precheck_raises_pre_draw() -> None:
    # 12 players x limit 10 under default (random) OT: regulation caps 120 < 240.
    players12 = tuple(rot.PlayerInput(i, 0.9, 0.5, 30.0, minutes_limit=10.0) for i in range(1, 13))
    game = rot.make_team_game(game_id="c1", team_id="T", players=players12)
    with pytest.raises(rot.InfeasibleRosterError, match="caps"):
        rot.sample_rotations(game, _cfg(n_draws=5, ot_probability=0.06))
    # 6 players x limit 40 with fixed OT=1: regulation caps 240 pass, OT caps 240 < 265.
    players6 = tuple(rot.PlayerInput(i, 0.9, 0.9, 30.0, minutes_limit=40.0) for i in range(1, 7))
    game = rot.make_team_game(game_id="c2", team_id="T", players=players6)
    with pytest.raises(rot.InfeasibleRosterError, match="caps"):
        rot.sample_rotations(game, _cfg(n_draws=5, fixed_ot_periods=1))
    # p_start=0 bench player misses slice 0 (cap 47): caps 48*3+47+1+47 = 239 < 240.
    players_mix = (
        rot.PlayerInput(1, 1.0, 0.9, 30.0, minutes_limit=48.0),
        rot.PlayerInput(2, 1.0, 0.9, 30.0, minutes_limit=48.0),
        rot.PlayerInput(3, 1.0, 0.9, 30.0, minutes_limit=48.0),
        rot.PlayerInput(4, 1.0, 0.9, 30.0, minutes_limit=47.0),
        rot.PlayerInput(5, 1.0, 0.9, 30.0, minutes_limit=1.0),
        rot.PlayerInput(6, 0.9, 0.0, 30.0, minutes_limit=48.0),
    )
    game = rot.make_team_game(game_id="c3", team_id="T", players=players_mix)
    with pytest.raises(rot.InfeasibleRosterError, match="caps"):
        rot.sample_rotations(game, _cfg(n_draws=5))


def test_invariant_new_checks_fire() -> None:
    from dataclasses import replace

    game = rot.synthetic_scenario_games()["base"]
    no_lineups = rot.sample_rotations(game, _cfg(n_draws=3, store_lineups=False)).draws[0]
    assert rot.invariant_violations(no_lineups, game) == ()
    bad_minutes = dict(no_lineups.minutes)
    bad_minutes[1] = -1.0
    violations = rot.invariant_violations(replace(no_lineups, minutes=bad_minutes), game)
    assert any("negative minutes" in v for v in violations)
    bad_norm = dict(no_lineups.normalized_minutes)
    bad_norm[1] = bad_norm.get(1, 0.0) + 1.0
    violations = rot.invariant_violations(replace(no_lineups, normalized_minutes=bad_norm), game)
    assert any("normalized_minutes disagree" in v for v in violations)
    # Starter with P(start)=0.
    players = tuple(
        [rot.PlayerInput(i, 0.95, 0.9, 30.0) for i in range(1, 6)]
        + [rot.PlayerInput(6, 0.8, 0.0, 20.0)]
        + [rot.PlayerInput(i, 0.7, 0.05, 18.0) for i in range(7, 11)]
    )
    game2 = rot.make_team_game(game_id="z", team_id="T", players=players)
    draw2 = rot.sample_rotations(game2, _cfg(n_draws=3, store_lineups=False)).draws[0]
    assert 6 not in draw2.starters
    tampered_starters = frozenset((set(draw2.starters) - {next(iter(draw2.starters))}) | {6})
    violations = rot.invariant_violations(replace(draw2, starters=tampered_starters), game2)
    assert any("has P(start)=0" in v for v in violations)
    # Regulation minutes vs first-48 lineups (sum preserved so only the new check fires).
    stored = rot.sample_rotations(game, _cfg(n_draws=3, store_lineups=True)).draws[0]
    reg = dict(stored.regulation_minutes)
    donor = next(pid for pid, v in reg.items() if v > 0)
    receiver = next(pid for pid, v in reg.items() if pid != donor and 0 < v < 48)
    reg[donor] -= 1.0
    reg[receiver] += 1.0
    violations = rot.invariant_violations(replace(stored, regulation_minutes=reg), game)
    assert any("regulation_minutes disagree with first-48" in v for v in violations)


def _feats(*, apps: int = 5) -> HistoryFeatures:
    return HistoryFeatures(
        team_games_considered=10,
        apps=apps,
        active_minutes_norm=(24.0,) * apps,
        pos_apps_covered=apps,
        starts_covered=2,
        covered_team_games=10,
        days_since_last_play=2,
        games_since_last_play=1,
        last_team="T1",
        moved=False,
        cold=apps == 0,
    )


def _row(player: int, *, day: date, played: bool) -> CalibrationRow:
    return CalibrationRow(
        game_id="G-train" if day.year == 2024 and day.month == 1 else "G-test",
        team_id="T1",
        player_id=player,
        game_date=day,
        season_start=2023,
        slice_name="train" if day.month == 1 else "test",
        basis="historical_proxy_recent_team",
        label_status="played" if played else "historical_proxy_nonappearance",
        outcome=label_outcome(
            "played" if played else "historical_proxy_nonappearance",
            (20.0 + (player % 4) * 4.0) if played else 0.0,
            True if played else False,
        ),
        features=_feats(),
    )


def test_545_panel_conversion_and_residual_sigma() -> None:
    train_rows = [
        _row(i + 1, day=date(2024, 1, 1) + timedelta(days=i), played=i % 3 != 2) for i in range(30)
    ]
    train = train_stats(train_rows)
    sigma, quantiles = rot.residual_sigma_from_545(train_rows, train)
    assert sigma > 0
    assert quantiles["90"]["pooled"][1] > quantiles["90"]["pooled"][0]
    test_rows = tuple(_row(100 + i, day=date(2024, 2, 1), played=True) for i in range(12))
    # Distinct player ids / same game-team through the conversion helper.
    rows = tuple(
        CalibrationRow(
            game_id="G-test",
            team_id="T1",
            player_id=r.player_id,
            game_date=r.game_date,
            season_start=r.season_start,
            slice_name="test",
            basis=r.basis,
            label_status=r.label_status,
            outcome=r.outcome,
            features=r.features,
        )
        for r in test_rows
    )
    game = rot.team_game_from_rows(rows, train)
    assert len(game.players) == 12
    first = game.players[0]
    # Frozen #545 history formulas: apps=5, G=10.
    assert first.p_play == pytest.approx((5 + 1) / (10 + 2))
    assert first.cond_minutes == pytest.approx((5 * 24.0 + 32.0) / (5 + 2))
    result = rot.sample_rotations(game, _cfg(n_draws=60, cond_sigma=sigma))
    assert result.n_succeeded == 60
    for draw in result.draws:
        assert rot.invariant_violations(draw, game) == ()


def test_cli_synthetic_refuses_overwrite(tmp_path: Path) -> None:
    out = tmp_path / "evidence-567"
    rc = rot.main(
        [
            "--output-dir",
            str(out),
            "--synthetic-only",
            "--scenario-draws",
            "25",
            "--seed",
            "567",
        ]
    )
    assert rc == 0
    assert (out / "evidence.json").is_file()
    with pytest.raises(FileExistsError):
        rot.main(
            [
                "--output-dir",
                str(out),
                "--synthetic-only",
                "--scenario-draws",
                "25",
            ]
        )
