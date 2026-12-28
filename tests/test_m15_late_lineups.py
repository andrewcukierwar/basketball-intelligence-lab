"""The late-lineup arms keep 240 minutes and learn only what they say they learn."""

import importlib.util
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from bil.models.starting_fives import Fives

_spec = importlib.util.spec_from_file_location(
    "m15_late_lineups", Path(__file__).parents[1] / "scripts/m15_late_lineups.py"
)
assert _spec and _spec.loader
late = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(late)

PROJECTED = {p: 24.0 for p in range(1, 11)}
FIVE = {1, 2, 3, 4, 5}


def _taught() -> tuple[Fives, Fives]:
    """Player 6 starts three games, so he is a regular. Then the five without him starts."""
    models = Fives(), Fives()
    for _ in range(3):
        late.learn(models, "A", PROJECTED, {2, 3, 4, 5, 6}, set(), set(PROJECTED))
    return models


def test_every_arm_keeps_240_minutes_and_drops_inactives() -> None:
    arms = late.arms_for_day(_taught(), "A", PROJECTED, FIVE, {6, 7})
    for minutes in arms.values():
        assert sum(minutes.values()) == pytest.approx(240)
    assert arms["t30"] == PROJECTED
    assert arms["fives"][6] < arms["fives"][8]  # a benched regular
    assert arms["fives"][7] == arms["fives"][8]  # that arm does not see the inactive list
    assert not {6, 7} & set(arms["inactives"])
    assert arms["both"][6] == arms["both"][7] == 0


def test_only_the_new_odds_leave_out_an_inactive_regular() -> None:
    models = _taught()
    before = models[0].odds
    late.learn(models, "A", PROJECTED, FIVE, {6}, set(PROJECTED) - {6})
    assert models[0].odds < before == models[1].odds
    models = _taught()
    late.learn(models, "A", PROJECTED, FIVE, set(), set(PROJECTED))
    assert models[0].odds == models[1].odds > before


def test_omitted_players_count_as_errors() -> None:
    assert late.half_l1({1: 240.0}, {1: 200.0, 2: 40.0}) == 40.0


def test_a_better_arm_shows_as_a_negative_difference() -> None:
    frame = pd.DataFrame({"week": np.repeat(["a", "b", "c"], 4)})
    for name in late.FIELDS:
        frame[f"{name}:new"], frame[f"{name}:old"] = 4.0, 9.0
    found = late.compare(frame, "new", "old")
    assert found["margin"] == [-1.0, -1.0, -1.0]  # square roots of the mean squared errors
    assert found["minutes"] == [-5.0, -5.0, -5.0]
