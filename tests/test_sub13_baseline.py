"""The sub-13 historical comparisons cannot change denominators (#725)."""

from dataclasses import replace
from datetime import date

import pytest

from bil.evaluation.sub13_baseline import (
    Forecast,
    align_fixture,
    normal_forecasts,
    require_keys,
    score_b,
)
from bil.models.m12_direct_margin_v2 import GameExampleV2

GAME = GameExampleV2(1, "0000000001", 2023, date(2024, 1, 7), "A", "B", False, 5.0, 2.0, 1.0, 100.0)


@pytest.mark.parametrize(
    "field,value", [("game_id", 2), ("season", 2022), ("day", date(2024, 1, 8)), ("margin", -5)]
)
def test_fixture_orientation_and_clocks(field, value):
    expected = {1: (GAME.season, GAME.day.toordinal(), GAME.margin)}
    align_fixture([GAME], expected)
    for rows in ([replace(GAME, **{field: value})], [GAME, GAME], []):
        with pytest.raises(ValueError, match="fixture"):
            align_fixture(rows, expected)


@pytest.mark.parametrize(
    "m,p", [(float("nan"), 0.4), (float("inf"), 0.5), (1.0, float("nan")), (2.0, 0.0), (3.0, 1.0)]
)
def test_invalid_forecasts(m, p):
    with pytest.raises(ValueError):
        Forecast(m, p)


def test_truncated_or_duplicate_predictions():
    predicted = score_b([GAME])
    assert set(predicted) == {1}
    for rows, fc in (
        ([GAME, GAME], predicted),
        ([GAME], {}),
        ([GAME], {2: predicted[1]}),
        ([], {}),
    ):
        with pytest.raises(ValueError, match="keys"):
            require_keys(rows, fc)


def test_frozen_sigma_and_order():
    forecasts = normal_forecasts({7: -4.0, 2: 4.0}, 14.0)
    assert forecasts[7].probability < 0.5 < forecasts[2].probability
    assert forecasts[7].probability + forecasts[2].probability == pytest.approx(1)
    with pytest.raises(ValueError):
        normal_forecasts({1: 0.0}, 0.0)
