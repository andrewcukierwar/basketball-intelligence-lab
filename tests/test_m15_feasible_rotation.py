"""Outcome-free mathematical tests on invented rosters."""

import runpy
from pathlib import Path

import numpy as np
import pytest

project = runpy.run_path(str(Path(__file__).parents[1] / "scripts/m15_feasible_rotation.py"))[
    "project"
]


def test_unchanged():
    teams = np.repeat([1, 2], 6)
    forecast = np.tile([0.95, 5 / 6, 5 / 6], (12, 1))
    np.testing.assert_allclose(project(teams, np.arange(12), forecast), forecast, atol=1e-8)


def test_opposing_player_and_permutation():
    teams = np.repeat([1, 2], 7)
    players = np.arange(14)
    players[7] = players[0]
    forecast = np.tile([0.9, 0.91, 0.8], (14, 1))
    forecast[6, 2] = 0
    original = forecast.copy()
    x = project(teams, players, forecast)
    np.testing.assert_array_equal(forecast, original)
    assert x[0, 0] + x[7, 0] <= 1 + 1e-7
    assert (x[:, 1:] <= x[:, 0, None] + 1e-7).all()
    assert x[6, 2] == 0
    for team in (1, 2):
        np.testing.assert_allclose(x[teams == team, 1:].sum(axis=0), 5, atol=1e-7)
    np.testing.assert_allclose(
        project(teams[::-1], players[::-1], forecast[::-1]), x[::-1], atol=1e-7
    )
    np.testing.assert_allclose(project(teams, players, x), x, atol=1e-7)


def test_reject_duplicates_and_impossible():
    teams = np.repeat([1, 2], 5)
    forecast = np.ones((10, 3))
    with pytest.raises(ValueError, match="rosters"):
        project(teams, np.zeros(10), forecast)
    with pytest.raises(ValueError, match="infeasible"):
        project(teams, np.tile(np.arange(5), 2), forecast)
