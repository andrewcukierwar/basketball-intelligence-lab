"""Scales for offense and defense (#921), on made-up seasons with known answers."""

from __future__ import annotations

import numpy as np
import pytest

from bil.evaluation import side_scales as sides


def test_teams_are_compared_with_what_they_did_against_their_opponents() -> None:
    rng = np.random.default_rng(1)
    attack, stop = (sides.centered(rng.normal(0, 3, 6)) for _ in range(2))
    pairs = [(a, b) for a in range(6) for b in range(6) if a != b]
    team = np.array([t for pair in pairs for t in pair])
    other = np.array([t for a, b in pairs for t in (b, a)])
    home = np.tile([True, False], len(pairs))
    points = 110 + attack[team] - stop[other] + np.where(home, 1.0, -1.0)
    scored, stopped = sides.adjusted(team, other, home, points, np.full(points.size, 100.0))
    np.testing.assert_allclose(scored, attack, atol=1e-8)
    np.testing.assert_allclose(stopped, stop, atol=1e-8)
    season = sides.Teams(scored / 0.9, stopped / 0.8, scored, stopped)
    assert sides.team_scales([season]) == pytest.approx((0.9, 0.8))
    assert sides.bootstrap([season, season], 20)["offense_larger"] == 1.0


def test_possessions_give_both_scales_at_once() -> None:
    rng = np.random.default_rng(2)
    n = 60_000
    offense, defense = rng.normal(0, 4, n), rng.normal(0, 4, n)
    points = 112 + 1.0 * offense - 0.8 * defense + rng.normal(0, 20, n)
    held = sides.Possessions(points, np.ones(n), offense, defense, np.arange(n) // 200)
    (o, d), (o_error, d_error) = sides.possession_scales([held])
    assert abs(o - 1.0) < 4 * o_error and abs(d - 0.8) < 4 * d_error
    assert o_error == pytest.approx(20 / 4 / n**0.5, rel=0.2)


def test_an_unrated_player_sits_low() -> None:
    held = (np.array([3, 5, 9]), np.array([0.0, 1.0, 2.0]), np.array([5.0, 5.0, 5.0]))
    made = sides.look_up(held, 0, np.array([5, 4, 11]))
    assert made.tolist() == pytest.approx([1.0, 0.3, 0.3])
