"""Synthetic tests for #569 reconciled player-line simulation."""

from dataclasses import replace

import numpy as np
import pytest

from bil.models import m12_player_sim as ps
from bil.models.m12_player_lines import poisson_log_score
from bil.models.m12_simulation import ScriptedUniforms, synthetic_game_input


def _shares(pid, *, shot=1.0, ft=1.0, oreb=1.0, dreb=1.0, tov=1.0, ast=1.0):
    return ps.PlayerShares(
        player_id=pid,
        shot2_weight=shot,
        shot3_weight=shot,
        ft_weight=ft,
        oreb_weight=oreb,
        dreb_weight=dreb,
        tov_weight=tov,
        ast_weight=ast,
    )


def _attrib(home_pids, away_pids, *, home_kw=None, away_kw=None, params=None, absent=()):
    home_kw = home_kw or {}
    away_kw = away_kw or {}
    params = params or ps.TeamAttributionParams()
    return ps.GameAttributionInputs(
        shares_by_side=(
            {pid: _shares(pid, **home_kw.get(pid, {})) for pid in home_pids},
            {pid: _shares(pid, **away_kw.get(pid, {})) for pid in away_pids},
        ),
        params_by_side=(params, params),
        absent_by_side=absent or (frozenset(), frozenset()),
    )


def _lineups(home=(1, 2, 3, 4, 5), away=(11, 12, 13, 14, 15), n_slices=48, home_slices=None):
    out = []
    for idx in range(n_slices):
        home_slice = frozenset(home_slices[idx]) if home_slices is not None else frozenset(home)
        out.append((home_slice, frozenset(away)))
    return tuple(out)


def _event(kind, side, slice_index, trip_id, **kw):
    trip_kind = kw.pop("trip_kind", "shot" if kind in ("shot", "free_throw") else kind)
    return ps.SimEvent(
        kind=kind,
        side=side,
        slice_index=slice_index,
        trip_id=trip_id,
        trip_kind=trip_kind,
        **kw,
    )


def _shot_made_three():
    # Shooter pick 0.99 -> pid 5 (equal weights); assisted 0.0; assister pick 0.0 -> pid 1.
    events = (
        _event("shot", 0, 0, 0, attempt_seq=0, is_three=True, made=True),
        _event("shot", 1, 0, 1, attempt_seq=1, is_three=False, made=False),
        _event("turnover", 0, 0, 2, trip_kind="turnover", live=True),
    )
    uniforms = ScriptedUniforms([0.99, 0.0, 0.0, 0.0, 0.99, 0.0])
    return events, uniforms


def test_shot_points_conservation_assist_eligibility_and_inactive_zero():
    attrib = _attrib([1, 2, 3, 4, 5, 99], [11, 12, 13, 14, 15])
    events, uniforms = _shot_made_three()
    draw = ps.attribute_events(events, _lineups(), attrib=attrib, uniforms=uniforms, game_id="t1")
    # Points reconcile to the scoreboard exactly.
    assert draw.home_points == 3
    assert sum(line.points for line in draw.lines_for(0)) == draw.home_points
    assert draw.line(0, 5).three_pm == 1 and draw.line(0, 5).points == 3
    # Assist: eligible teammate, never the scorer himself.
    assert draw.line(0, 1).assists == 1
    assert draw.line(0, 5).assists == 0
    assert sum(line.assists for line in draw.lines_for(0)) == 1
    # Turnover attributed (team uniform 0.99 >= team_tov_share, pick 0.0 -> pid 1).
    assert draw.line(0, 1).turnovers == 1
    # Away miss attributed to pid 11.
    assert draw.line(1, 11).two_pa == 1 and draw.line(1, 11).two_pm == 0
    # Inactive pool player: exactly zero everywhere.
    inactive = draw.line(0, 99)
    assert inactive.minutes_total == 0.0
    assert inactive.points == inactive.attempts == inactive.rebounds == 0
    assert inactive.assists == inactive.turnovers == 0
    assert np.isfinite(inactive.points)


def test_no_eligible_assister_is_explicit_unallocated_never_forced():
    home_kw = {1: {"ast": 0.0}, 2: {"ast": 0.0}, 3: {"ast": 0.0}, 4: {"ast": 0.0}, 5: {"ast": 7.0}}
    attrib = _attrib([1, 2, 3, 4, 5], [11, 12, 13, 14, 15], home_kw=home_kw)
    events = (_event("shot", 0, 0, 0, attempt_seq=0, is_three=True, made=True),)
    # Shooter pick 0.99 -> pid 5; assisted 0.0; teammates all zero-weight -> unallocated.
    draw = ps.attribute_events(
        events,
        _lineups(),
        attrib=attrib,
        uniforms=ScriptedUniforms([0.99, 0.0]),
        game_id="t2",
    )
    assert draw.line(0, 5).points == 3
    assert sum(line.assists for line in draw.lines_for(0)) == 0
    assert draw.team_categories[0].assist_unallocated == 1
    assert draw.team_categories[0].unassisted_makes == 0
    assert "assist_no_eligible_assister" in draw.flags


def test_rebound_chances_resolve_exactly_once_player_or_team():
    attrib = _attrib([1, 2, 3, 4, 5], [11, 12, 13, 14, 15])
    events = (
        _event("shot", 0, 0, 0, attempt_seq=0, made=False),
        _event("rebound_chance", 0, 0, 0, rebound_offensive=False),
        _event("shot", 0, 0, 1, attempt_seq=1, made=False),
        _event("rebound_chance", 0, 0, 1, rebound_offensive=True),
    )
    # Shooter picks 0.0/0.0; defensive chance: team uniform 0.99 -> player pick 0.0 (pid 11);
    # offensive chance: team uniform 0.0 < team_oreb_share -> team category, no pick.
    uniforms = ScriptedUniforms([0.0, 0.99, 0.0, 0.0, 0.0])
    draw = ps.attribute_events(events, _lineups(), attrib=attrib, uniforms=uniforms, game_id="t3")
    away_cats = draw.team_categories[1]
    home_cats = draw.team_categories[0]
    assert away_cats.dreb_chances == 1 and away_cats.dreb_team == 0
    assert draw.line(1, 11).dreb == 1
    assert home_cats.oreb_chances == 1 and home_cats.oreb_team == 1
    assert sum(line.oreb for line in draw.lines_for(0)) == 0
    # Exactly-once identities (also asserted inside attribute_events).
    assert (
        sum(line.dreb for line in draw.lines_for(1)) + away_cats.dreb_team == away_cats.dreb_chances
    )
    assert (
        sum(line.oreb for line in draw.lines_for(0)) + home_cats.oreb_team == home_cats.oreb_chances
    )


def test_turnover_team_violations_explicit():
    attrib = _attrib([1, 2, 3, 4, 5], [11, 12, 13, 14, 15])
    events = (_event("turnover", 0, 0, 0, trip_kind="turnover", live=False),)
    draw = ps.attribute_events(
        events,
        _lineups(),
        attrib=attrib,
        uniforms=ScriptedUniforms([0.0]),  # 0.0 < team_tov_share -> violations
        game_id="t4",
    )
    assert draw.team_categories[0].tov_team == 1
    assert sum(line.turnovers for line in draw.lines_for(0)) == 0


def test_slice_renormalization_when_player_sits():
    # Direct helper: absent player's share redistributed exactly once.
    shares = ps.renormalized_shares(
        {1: 100.0, 2: 1.0, 3: 1.0, 4: 1.0, 5: 1.0, 6: 1.0}, [2, 3, 4, 5, 6]
    )
    assert 1 not in shares
    assert sum(shares.values()) == pytest.approx(1.0)
    assert all(value == pytest.approx(0.2) for value in shares.values())

    home_kw = {1: {"shot": 100.0}}
    attrib = _attrib([1, 2, 3, 4, 5, 6], [11, 12, 13, 14, 15], home_kw=home_kw)
    home_slices = [(1, 2, 3, 4, 5)] + [(2, 3, 4, 5, 6)] * 47
    events = (_event("shot", 0, 1, 0, attempt_seq=0, made=False),)
    draw = ps.attribute_events(
        events,
        _lineups(home_slices=home_slices),
        attrib=attrib,
        uniforms=ScriptedUniforms([0.99]),
        game_id="t5",
    )
    # Renormalised over the slice without player 1: pick 0.99 -> last eligible (pid 6).
    assert draw.line(0, 6).two_pa == 1
    assert draw.line(0, 1).two_pa == 0
    assert draw.line(0, 1).minutes_regulation == 1.0
    assert draw.line(0, 6).minutes_regulation == 47.0


def test_minutes_including_ot_reconcile_to_slices():
    attrib = _attrib([1, 2, 3, 4, 5], [11, 12, 13, 14, 15])
    events = (_event("shot", 0, 52, 0, attempt_seq=0, made=True),)
    # Shooter pick 0.0 -> pid 1; assisted uniform 0.99 >= share -> unassisted.
    draw = ps.attribute_events(
        events,
        _lineups(n_slices=53),
        attrib=attrib,
        uniforms=ScriptedUniforms([0.0, 0.99]),
        game_id="t6",
        ot_periods=1,
    )
    assert draw.ot_periods == 1
    assert sum(line.minutes_regulation for line in draw.lines_for(0)) == 240.0
    assert sum(line.minutes_total for line in draw.lines_for(0)) == 265.0
    assert draw.line(0, 1).minutes_total == 53.0
    assert draw.line(0, 1).minutes_regulation == 48.0
    assert draw.team_categories[0].unassisted_makes == 1


def test_tampered_draw_rejected():
    attrib = _attrib([1, 2, 3, 4, 5], [11, 12, 13, 14, 15])
    events, uniforms = _shot_made_three()
    draw = ps.attribute_events(events, _lineups(), attrib=attrib, uniforms=uniforms, game_id="t7")
    ps.validate_player_draw(draw)  # clean draw passes
    bad_lines = tuple(
        replace(line, points=line.points + 1) if (line.side, line.player_id) == (0, 5) else line
        for line in draw.lines
    )
    with pytest.raises(ps.PlayerReconciliationError):
        ps.validate_player_draw(replace(draw, lines=bad_lines))
    bad_minutes = tuple(
        replace(line, minutes_total=line.minutes_total - 1.0)
        if (line.side, line.player_id) == (0, 5)
        else line
        for line in draw.lines
    )
    with pytest.raises(ps.PlayerReconciliationError):
        ps.validate_player_draw(replace(draw, lines=bad_minutes))
    # Tampered scoreboard counter also rejected.
    with pytest.raises(ps.PlayerReconciliationError):
        ps.validate_player_draw(replace(draw, home_points=draw.home_points + 2))


def test_absent_player_on_court_rejected():
    attrib = _attrib(
        [1, 2, 3, 4, 5],
        [11, 12, 13, 14, 15],
        absent=(frozenset({1}), frozenset()),
    )
    with pytest.raises(ps.PlayerReconciliationError):
        ps.attribute_events(
            (),
            _lineups(),
            attrib=attrib,
            uniforms=ScriptedUniforms([0.0]),
            game_id="t8",
        )


def test_withheld_stat_flags():
    for stat in ("steals", "blocks", "personal_fouls"):
        assert ps.STAT_AVAILABILITY[stat]["available"] is False
        assert "#560" in ps.WITHHELD_STATS[stat]
    for stat in ps.CORE_STATS:
        assert ps.STAT_AVAILABILITY[stat]["available"] is True
    assert "steals" not in ps.CORE_STATS


def test_nb_and_poisson_scoring_helpers():
    assert ps.nb_log_score(5.0, 3.0, None) == pytest.approx(poisson_log_score(5.0, 3.0))
    assert np.isfinite(ps.nb_log_score(5.0, 3.0, 2.0))
    r = ps.estimate_nb_r([10.0, 10.0], [30.0, 30.0])
    assert r is not None and 0.5 <= r <= 50.0
    assert ps.estimate_nb_r([10.0], [5.0]) is None


def _calibration_row(idx):
    zeros = {stat: 0.0 for stat in ps.CORE_STATS}
    actual = dict(zeros)
    actual["points"] = 10.0
    return ps.CalibrationRow569(
        game_id=f"g{idx}",
        team_id="H",
        side=0,
        player_id=100 + idx,
        role="starter_proxy",
        expected_minutes=30.0,
        actual=actual,
        sim_mean=dict(actual),
        det_mean=dict(actual),
        sim_variance={stat: 1.0 for stat in ps.CORE_STATS},
        sim_q10={stat: 0.0 for stat in ps.CORE_STATS},
        sim_q90={stat: 100.0 for stat in ps.CORE_STATS},
        sim_q25={stat: 0.0 for stat in ps.CORE_STATS},
        sim_q75={stat: 100.0 for stat in ps.CORE_STATS},
    )


def test_calibration_verdicts_adopt_on_exact_match():
    rows = [_calibration_row(i) for i in range(25)]
    scores = ps.score_calibration(rows)
    assert scores["overall"]["points"]["mae_sim"] == 0.0
    assert scores["overall"]["points"]["coverage80_sim"] == 1.0
    verdicts = ps.verdicts_from_scores(scores)
    assert verdicts["points"]["mean_verdict"] == "adopt_joint_sim_means"
    assert verdicts["steals"]["mean_verdict"] == "withheld"


def test_simulated_draws_conserve_and_are_seeded():
    game = synthetic_game_input()
    attrib = ps.synthetic_attribution(game)
    cfg = ps.PlayerSimConfig(n_draws=30, seed=569)
    first = ps.simulate_player_games(game, attrib, cfg)
    second = ps.simulate_player_games(game, attrib, cfg)
    assert first.n_succeeded == 30 and first.n_failed == 0
    assert [d.home_points for d in first.draws] == [d.home_points for d in second.draws]
    assert first.draws[0].lines == second.draws[0].lines
    other = ps.simulate_player_games(game, attrib, ps.PlayerSimConfig(n_draws=30, seed=570))
    assert [d.home_points for d in other.draws] != [d.home_points for d in first.draws]
    for draw in first.draws:
        ps.validate_player_draw(draw)
        assert sum(line.points for line in draw.lines_for(0)) == draw.home_points
        assert sum(line.points for line in draw.lines_for(1)) == draw.away_points
        for line in draw.lines:
            assert line.two_pm <= line.two_pa and line.three_pm <= line.three_pa
            assert line.ftm <= line.fta
            if line.minutes_total == 0.0:
                assert line.points == 0 and line.assists == 0 and line.rebounds == 0


def test_absence_scenario_and_covariance():
    game = synthetic_game_input()
    attrib = ps.synthetic_attribution(game)
    scenario_game, creator, scenario_attrib = ps.force_out_top_creator(
        game, attrib, side=ps.SIDE_HOME
    )
    assert creator == 1
    cfg = ps.PlayerSimConfig(n_draws=120, seed=569)
    base = ps.simulate_player_games(game, attrib, cfg)
    scen = ps.simulate_player_games(scenario_game, scenario_attrib, cfg)
    assert scen.n_failed == 0
    for draw in scen.draws:
        line = draw.line(0, creator)
        assert line.points == 0 and line.assists == 0 and line.minutes_total == 0.0
    base_summaries = ps.summarize_draws(base.draws, attrib.pools())
    scen_summaries = ps.summarize_draws(scen.draws, scenario_attrib.pools())
    delta = ps.scenario_delta(
        base_summaries,
        scen_summaries,
        side=ps.SIDE_HOME,
        absent_player_id=creator,
        named_player_ids=[2, 3, 4],
    )
    assert delta["absent_player"]["scenario_unconditional_means"]["points"] == 0.0
    # Teammate usage rises when the creator sits (more minutes + slice share).
    assert delta["named_teammates"][0]["delta"]["attempts"] > 0.0
    assert delta["named_teammates"][0]["delta"]["points"] > 0.0
    cov = ps.covariance_matrix(base.draws, 0, [1, 2, 3, 4, 5], stat="points")
    matrix = np.array(cov["covariance"])
    assert matrix.shape == (5, 5)
    assert all(matrix[i, i] > 0 for i in range(5))
    assert cov["independence_baseline_off_diagonal"] == 0.0
    assert cov["n_draws"] == 120
