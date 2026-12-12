from dataclasses import replace

import pytest

from bil.models.m12_team_counts import Rates, regulation_game, team_line

BASE = Rates(0.4, 0.3, 0.2, 0.1, 0.3, 0.75, 0.1, 0.0, 0.0)


def test_by_hand_and_zero_offensive_rebounds():
    # 110 possessions less 11 turnovers = 90 FGA + 9 separate trips.
    # 27 twos, 18 threes, 27 FTA at 75%. Away makes 45 twos in 90 tries.
    away = Rates(0.0, 0.5, 0, 20 / 110, 0, 0, 0, 0, 0)
    game = regulation_game(110, BASE, away)
    assert game.home.fga == pytest.approx(90)
    assert game.home.offensive_rebounds == 0
    assert game.home.three_attempts == pytest.approx(36)
    assert game.home.separate_trips == pytest.approx(9)
    assert game.home.points == pytest.approx(128.25)
    assert game.away.points == pytest.approx(90)
    assert game.total == pytest.approx(218.25)
    assert game.margin == pytest.approx(38.25)


def test_repeated_continuations_and_retained_free_throws():
    # 50 misses per 100 shots, half recovered. 75 possessions fund 100 attempts.
    rates = Rates(0, 0.5, 0, 0, 0, 0.5, 0, 0, 0.5)
    row = team_line(75, rates)
    assert (row.fga, row.offensive_rebounds, row.points) == (100, 25, 100)
    extra = team_line(75, replace(rates, free_throws_per_fga=0.1))
    assert (extra.fga, extra.offensive_rebounds, extra.points) == (100, 25, 105)
    # Ten and-ones instead: five more misses, 2.5 more continuations.
    one = team_line(72.5, replace(rates, free_throws_per_fga=0.1, and_ones_per_fga=0.1))
    assert one.fga == pytest.approx(100)
    assert one.reboundable_misses == pytest.approx(55)
    assert one.points == pytest.approx(105)


@pytest.mark.parametrize(
    "patch",
    [
        {"made_three_per_fga": 0.41},
        {"made_two_per_fga": 0.7},
        {"and_ones_per_fga": 0.21},
        {"continuation": float("nan")},
        {"separate_trips_per_fga": -0.1},
        {
            "made_two_per_fga": 0,
            "made_three_per_fga": 0,
            "continuation": 1,
            "separate_trips_per_fga": 0,
        },
    ],
)
def test_impossible_channels_fail(patch):
    with pytest.raises(ValueError):
        team_line(100, replace(BASE, **patch))
