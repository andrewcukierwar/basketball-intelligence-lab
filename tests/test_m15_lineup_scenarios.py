"""The ratio rule and the draws over who plays, on invented rosters."""

import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))

import m15_lineup_scenarios as sc

FIVE, BENCHED = {1, 2, 3, 4, 5}, 6


def _game(day, five, benched_minutes, regular=True):
    played = {p: 24.0 for p in range(1, 11)} | {BENCHED: benched_minutes}
    total = sum(played.values())
    return {
        "day": day,
        "t30": {p: 24.0 for p in range(1, 11)},
        "five": five,
        "out": set(),
        "played": {p: m for p, m in played.items() if m},
        "regular": regular,
        "arms": {"actual": {p: m * 240 / total for p, m in played.items() if m}},
    }


def _season(last_minutes):
    """Player 6 starts three times, then is benched twice. Another team plays on the last day."""
    old = {2, 3, 4, 5, BENCHED}
    games = {(str(i), 7): _game(f"2024-01-0{i}", old, 24.0) for i in (1, 2, 3)}
    games["4", 7] = _game("2024-01-04", FIVE, 0.0)
    games["5", 7] = _game("2024-01-05", FIVE, last_minutes)
    return games


def test_the_ratio_is_learned_from_earlier_days_only():
    low, high = _season(0.0), _season(24.0)
    assert sc.add_ratio(low) < sc.add_ratio(high) < 1
    for key in low:
        assert low[key]["arms"]["ratio"] == high[key]["arms"]["ratio"]
    # On day 4 nothing is learned yet, so the ratio is 1. On day 5 it is lower.
    assert low["4", 7]["arms"]["ratio"][BENCHED] == pytest.approx(24.0)
    assert low["5", 7]["arms"]["ratio"][BENCHED] < 24.0


def test_playoff_games_teach_nothing():
    games = _season(0.0)
    for key in games:
        games[key]["regular"] = False
    assert sc.add_ratio(games) == 1.0


def test_draws_follow_the_chances_and_keep_240_minutes():
    chance = {p: 1.0 for p in range(1, 9)} | {9: 0.5, 10: 0.0}
    draws = sc.draw(np.random.default_rng(1), chance, {p: 20.0 for p in range(1, 11)})
    assert len(draws) == sc.DRAWS
    assert all(sum(d.values()) == pytest.approx(240) for d in draws)
    assert all(set(range(1, 9)) <= set(d) and 10 not in d for d in draws)
    assert 0 < sum(9 in d for d in draws) < sc.DRAWS


def test_a_thin_draw_is_filled_with_the_likeliest():
    chance = {p: p / 1000 for p in range(1, 13)}
    for d in sc.draw(np.random.default_rng(2), chance, dict.fromkeys(chance, 20.0)):
        assert len(d) >= sc.FEWEST and 12 in d


def test_at_tip_starters_play_and_inactives_do_not():
    chance, minutes = sc.at_tip({1: 0.4, 6: 0.9, 7: 0.3}, {1: 10.0, 6: 30.0, 7: 5.0}, FIVE, {6})
    assert chance == {1: 1.0, 2: 1.0, 3: 1.0, 4: 1.0, 5: 1.0, 7: 0.3}
    assert minutes[1] == sc.FLOOR and minutes[2] == sc.UNLISTED and minutes[7] == 5.0
