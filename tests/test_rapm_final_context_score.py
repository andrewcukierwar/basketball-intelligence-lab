"""Test the #223 slice decomposition and separate per-season support floor."""

from types import SimpleNamespace

import numpy as np
import pytest

from bil.models.rapm.final_context_score import ARMS, _metrics


def test_disjoint_slices_sum_to_overall_mse_and_sparse_strata_are_descriptive():
    view = SimpleNamespace(
        data={
            "game_id": np.array(["a", "a", "b", "b"]),
            "offense_team_id": np.array(["home", "away", "home", "away"]),
            "game_date": np.array(
                ["2023-10-01", "2023-10-01", "2024-10-01", "2024-10-01"], dtype="datetime64[D]"
            ),
            "season_start_year": np.array([2023, 2023, 2024, 2024]),
            "offense_home": np.array([True, False, True, False]),
            "home_before": np.array([20, 20, 10, 10]),
            "away_before": np.array([0, 0, 20, 20]),
            "period": np.array([4, 4, 4, 4]),
            "neutral_unknown": np.ones(4, dtype=bool),
        }
    )
    forecasts = {arm: np.ones(4) for arm in ARMS}
    forecasts["rolling_offset"] = np.zeros(4)
    block = SimpleNamespace(origin="test", view=view, predictions={"primary": forecasts})
    data = dict.fromkeys(
        (
            "period_end",
            "v2",
            "context_late",
            "offense_cold",
            "defense_cold",
            "offense_exposure_lt_1000",
            "defense_exposure_lt_1000",
            "no_livedata",
        ),
        np.zeros(4, dtype=bool),
    )
    data.update(
        {
            "points": np.zeros(4),
            "no_action": np.array([False, True, False, True]),
            "garbage": np.array([True, True, False, False]),
        }
    )
    result = _metrics([block], {"test": data})["pairs"]["rolling_offset vs no_context"]
    disjoint = [
        result["slices"][name]
        for name in (
            "action_competitive",
            "action_garbage",
            "no_action_competitive",
            "no_action_garbage",
        )
    ]
    assert sum(r["mse_contribution"] for r in disjoint) == pytest.approx(result["mse"]["delta"])
    assert all(r["mse"] == {"delta": -1} for r in disjoint)
