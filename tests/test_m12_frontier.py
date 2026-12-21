from datetime import date

import numpy as np

from bil.evaluation import m12_frontier as fr
from bil.evaluation import m12_player_scorecard as player


def test_calibration_slope_recovers_generating_slope() -> None:
    rng = np.random.default_rng(0)
    logit = rng.normal(0.0, 1.0, 20000)
    outcome = (rng.random(20000) < 1.0 / (1.0 + np.exp(-2.0 * logit))).astype(float)
    slope = fr.calibration_slope(outcome, 1.0 / (1.0 + np.exp(-logit)))
    assert abs(slope - 2.0) < 0.1


def test_paired_weeks_is_zero_for_identical_errors_and_signed() -> None:
    week = np.repeat(np.arange(10), 20)
    errors = np.random.default_rng(1).random(200) + 1.0
    same = player.paired_weeks(errors, errors, week, draws=200)
    assert same["delta_rmse"] == 0.0 and same["ci95"] == [0.0, 0.0]
    better = player.paired_weeks(errors * 0.5, errors, week, draws=200)
    assert better["delta_rmse"] < 0 and better["ci95"][1] < 0
    assert better["clusters"] == 10 and better["n"] == 200


def test_squared_errors_uses_only_earlier_seasons() -> None:
    n = 50
    season = np.repeat(np.array(player.SEASONS), n)
    rng = np.random.default_rng(2)

    class Rows:
        y = rng.normal(size=season.size)
        context = np.zeros((season.size, 1))

    panel = player.Panel(
        Rows(),  # type: ignore[arg-type]
        np.arange(season.size),
        season,
        season,
        {},
        {},
        {s: date(2021, 1, 1) for s in player.SEASONS},
    )
    offense, defense = rng.normal(size=season.size), rng.normal(size=season.size)
    base = player.squared_errors(panel, offense, defense)
    assert np.isnan(base[season == player.SEASONS[0]]).all()
    Rows.y = np.where(season == player.SEASONS[-1], Rows.y + 100.0, Rows.y)
    changed = player.squared_errors(panel, offense, defense)
    early = (season > player.SEASONS[0]) & (season < player.SEASONS[-1])
    np.testing.assert_allclose(changed[early], base[early])


def test_scorecard_periods_follow_games() -> None:
    class Game:
        def __init__(self, season: int) -> None:
            self.season = season

    periods = fr.scopes([Game(2023), Game(2025)])  # type: ignore[list-item]
    assert set(periods) == {"2023", "2025", "gold", "silver", "combined"}
