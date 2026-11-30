"""Registered game score splits and paired difference checks."""

from datetime import date

import numpy as np

from bil.models.rapm.final_history_outer_games import _score
from bil.models.team_outcomes import Game


def test_game_scores_pair_identical_arms_and_keep_playoffs_separate():
    games = [
        Game(str(i), season, date(season, 10, 1 + i), playoff, "a", "b", ("a", "b"), margin)
        for i, (season, playoff, margin) in enumerate(
            [(2023, False, 9), (2024, False, -2), (2024, True, 7)]
        )
    ]
    forecast = (np.array([10.0, -1.0, 6.0]), np.array([0.75, 0.42, 0.68]))
    teams = (np.zeros(3), np.full(3, 0.5))
    scores = _score(
        games, {"W2-fixed": forecast, "career": forecast, "team_rating": teams}, "career"
    )
    regular = scores["regular"]["pooled"]
    assert regular["arms"]["career"]["games"] == 2
    assert regular["arms"]["career"]["margin_rmse"] == 1
    intervals = regular["pairs_vs_W2_fixed"]["career"]
    assert all(v == [0, 0] for k, v in intervals.items() if "_ci95_" in k)
    assert set(scores["playoffs"]) == {"pooled", "2024"}
