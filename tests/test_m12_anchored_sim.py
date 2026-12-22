"""Anchored simulator: accounting, anchors, minutes and the scripts it claims to follow (#795)."""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest

from bil.evaluation import m12_anchored as ev
from bil.models import m12_anchored_sim as sim
from bil.models.m12_anchored_sim import AST, FG3M, KNOTS, PF, PTS, REB, Constants, Side

MINUTES = np.array([36.0, 34, 32, 30, 28, 22, 18, 15, 11, 8, 4, 2])
RATES = np.array([0.55, 0.18, 0.11, 0.055, 0.033, 0.022, 0.06, 0.085])


def side(points: float, minutes: np.ndarray = MINUTES) -> Side:
    n = minutes.size
    lines = np.outer(minutes / np.interp(minutes, KNOTS, Constants().play), RATES)
    lines[0, AST] *= 3  # a playmaker who also scores
    return Side(
        points, minutes, np.zeros(n, dtype=bool), lines, np.full(n, 0.54), np.full(n, 0.36),
        np.full(n, 0.78), np.full(n, 0.25), np.full(n, 0.25),
    )  # fmt: skip


SCRIPT = replace(Constants(), minutes_margin=np.interp(KNOTS, [10, 32], [0.25, -0.25]))


@pytest.fixture(scope="module")
def game() -> sim.Draws:
    return sim.simulate(side(116), side(110), 99.0, SCRIPT, 6000, 1)


def test_same_seed_gives_the_same_draws_and_another_does_not() -> None:
    a, b, c = (sim.simulate(side(112), side(111), 99.0, SCRIPT, 200, s) for s in (3, 3, 4))
    assert (a.players[0] == b.players[0]).all() and (a.points == b.points).all()
    assert (a.points != c.points).any()


def test_verify_catches_each_broken_total(game: sim.Draws) -> None:
    sim.verify(game)
    for stat, message in ((PTS, "scoring"), (REB, "rebounds"), (PF, "fouls|pf"), (FG3M, "fg3m")):
        lines = game.players[0].copy()
        who = int(np.argmax(game.active[0][0]))
        lines[0, who, stat] += 1
        with pytest.raises(sim.AccountingError, match=message):
            sim.verify(replace(game, players=(lines, game.players[1])))


def test_scores_and_player_means_follow_the_anchors(game: sim.Draws) -> None:
    assert game.points.mean(0) == pytest.approx([116, 110], abs=0.8)
    s, active = side(116), game.active[0]
    mean = game.players[0].sum(0) / active.sum(0)[:, None]
    chance = active.mean(0)
    scale = 116 / float(chance @ s.lines[:, PTS])
    regular = slice(0, 7)
    assert mean[regular, PTS] == pytest.approx(scale * s.lines[regular, PTS], rel=0.05)
    assert mean[0, AST] == pytest.approx(scale * s.lines[0, AST], rel=0.06)
    assert mean[regular, REB] == pytest.approx(s.lines[regular, REB], rel=0.06)


def test_minutes_are_centred_on_todays_projection_not_a_reference(game: sim.Draws) -> None:
    assert game.minutes[0].mean(0) == pytest.approx(MINUTES, abs=0.8)
    changed = MINUTES.copy()
    changed[[0, 7]] = [15.0, 36.0]
    d = sim.simulate(side(116, changed), side(110), 99.0, SCRIPT, 3000, 1)
    assert d.minutes[0].mean(0) == pytest.approx(changed, abs=0.9)


def test_regulars_sit_in_blowouts_and_play_more_in_overtime(game: sim.Draws) -> None:
    gap = np.abs(game.points[:, 0] - game.points[:, 1])
    star = game.minutes[0][:, 0]
    regulation = game.overtimes == 0
    assert star[regulation & (gap >= 20)].mean() < star[regulation & (gap <= 5)].mean() - 2
    assert star[~regulation].mean() > star[regulation & (gap <= 5)].mean()
    flat = sim.simulate(side(116), side(110), 99.0, SCRIPT.without_script(), 6000, 1)
    gap, star = np.abs(flat.points[:, 0] - flat.points[:, 1]), flat.minutes[0][:, 0]
    regulation = flat.overtimes == 0
    assert star[regulation & (gap >= 20)].mean() == pytest.approx(star[regulation & (gap <= 5)].mean(), abs=1)  # noqa: E501  # fmt: skip


def test_leads_shrink_and_shared_pace_links_the_scores() -> None:
    free = replace(SCRIPT, revert=0.0, pace_sd=0.0, whistle_sd=0.0)
    wide = sim.simulate(side(112), side(112), 99.0, free, 6000, 2).points
    tight = sim.simulate(side(112), side(112), 99.0, replace(free, revert=0.25), 6000, 2).points
    assert np.std(tight[:, 0] - tight[:, 1]) < 0.9 * np.std(wide[:, 0] - wide[:, 1])
    paced = replace(free, pace_sd=0.06, pace_drag=0.0)
    linked = sim.simulate(side(112), side(112), 99.0, paced, 6000, 2).points
    assert np.corrcoef(linked.T)[0, 1] > np.corrcoef(wide.T)[0, 1] + 0.1


def test_short_bench_and_extreme_fouls_still_balance() -> None:
    few = np.array([40.0, 38, 36, 36, 34, 32, 24])
    foul = replace(SCRIPT, whistle_sd=0.3, late_tie=0.9)
    d = sim.simulate(side(105, few), side(108), 99.0, foul, 3000, 5)
    assert d.players[0][..., PF].max() <= 6 and d.overtimes.max() >= 2


def test_a_side_with_a_bad_input_is_refused() -> None:
    with pytest.raises(ValueError, match="positive"):
        side(110, np.r_[MINUTES[:-1], 0.0])
    with pytest.raises(ValueError, match="five players"):
        side(110, MINUTES[:4])


def test_real_and_simulated_games_use_the_same_moments() -> None:
    err = np.array([[1.0, 2.0, -1.0]])
    on = np.array([[True, True, True]])
    assert ev.pair_sums(err, on)[:2] == pytest.approx([2 * (2 - 1 - 2), 6.0])
    first = np.array([[True, False, False]])
    assert ev.pair_sums(err, first, ~first)[:2] == pytest.approx([1.0, 2.0])
    draws = np.random.default_rng(0).multivariate_normal([5, 3], [[2, 0.7], [0.7, 1]], 200000)
    both = np.ones((200000, 2), dtype=bool)
    assert ev.covariance(ev.pair_sums(draws, both)) == pytest.approx(0.7 - 1.0, abs=0.03)
    left, right = np.array([[True, False]]), np.array([[False, True]])
    assert ev.covariance(ev.pair_sums(draws, both & left, both & right)) == pytest.approx(
        0.7, abs=0.02
    )
    assert ev.crps(np.array([0.0, 2.0]), 1.0) == pytest.approx(0.5)


def test_constants_survive_a_round_trip() -> None:
    again = Constants.load(SCRIPT.record())
    assert again.record() == SCRIPT.record()


def test_free_throws_belong_to_the_player_fouled(game: sim.Draws) -> None:
    for team, f, lines in zip(game.team, game.scoring, game.players, strict=True):
        assert (f["ands"] <= f["fg2"] + f["fg3"]).all()
        odd = (lines[..., PTS] - 3 * lines[..., FG3M]) % 2 == 1
        split_trips = team["ftm_first"] + team["ftm_last"] - 2 * f["two"].sum(1)
        assert (odd.sum(1) <= split_trips + team["ftm_and"]).all()
