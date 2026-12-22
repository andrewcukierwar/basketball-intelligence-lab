from __future__ import annotations

import numpy as np
import pytest

from bil.evaluation import m12_early_power as ep


def test_movement_is_signed_toward_the_forecast() -> None:
    forecast, opening = np.array([5.0, -5.0, 1.0, 2.0]), np.array([0.0, 0.0, 0.0, 2.0])
    closing = np.array([2.0, 1.0, 1.0, 9.0])
    at, moved = ep.toward(forecast, opening, closing, 0.0)
    # Toward by 2, away by 1, toward by 1; a forecast equal to the line has no side.
    assert at.tolist() == [True, True, True, False]
    assert moved.tolist() == [2.0, -1.0, 1.0]
    assert ep.toward(forecast, opening, closing, 2.0)[1].tolist() == [2.0, -1.0]


def test_games_in_one_week_moving_together_need_a_larger_sample() -> None:
    value = np.repeat([1.0, -1.0], 50)
    alone = ep.spread_per_game(value, np.arange(100))
    assert alone == pytest.approx(1.0)
    assert ep.spread_per_game(value, np.repeat([0, 1], 50)) == pytest.approx(np.sqrt(50))
