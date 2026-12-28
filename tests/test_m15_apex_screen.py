"""Synthetic period guards for M15 development comparisons."""

import numpy as np
import pandas as pd
import pytest

from bil.evaluation.m15_apex_screen import drift


@pytest.mark.parametrize("freq", ["D", "W-SUN", "M"])
def test_no_update_from_same_period_or_future(freq: str) -> None:
    days = pd.Series(pd.to_datetime(["2023-01-02", "2023-01-02", "2023-02-06", "2023-02-06"]))
    residual = np.array([101, 101, 300, 300])
    np.testing.assert_allclose(drift(residual, days, freq), [0, 0, 1, 1])
    residual[2:] = -1000
    np.testing.assert_allclose(drift(residual, days, freq), [0, 0, 1, 1])


def test_week_rolls_over_monday() -> None:
    days = pd.Series(pd.to_datetime(["2023-01-07", "2023-01-08", "2023-01-09"]))
    np.testing.assert_allclose(drift(np.array([101, 101, 4]), days, "W-SUN"), [0, 0, 1])


def test_future_season_cannot_move_earlier_tree_or_drift_results() -> None:
    from bil.evaluation.m15_apex_screen import GROUPS, score

    rng = np.random.default_rng(319)
    years = np.repeat([2021, 2022, 2023, 2024], 400)
    n = len(years)
    frame = pd.DataFrame(
        {
            "game_date": pd.to_datetime(years.astype(str) + "-01-01")
            + pd.to_timedelta(np.arange(n) % 100, unit="D"),
            "season_end": years,
            **{
                k: rng.normal(size=n)
                for k in [
                    *GROUPS,
                    "actual_margin",
                    "actual_total",
                    "h2_margin",
                    "h2_total",
                    "apex_total",
                    "v1_margin",
                    "apex_ens_v1_margin",
                ]
            },
        }
    )
    before = score(frame)
    frame.loc[frame.season_end == 2024, ["actual_margin", "actual_total", "h2_margin", "team"]] += (
        100
    )
    after = score(frame)
    for target in ("margin", "total"):
        for k, v in before[target]["annual"].items():
            assert v[2022] == after[target]["annual"][k][2022]
            assert v[2023] == after[target]["annual"][k][2023]
