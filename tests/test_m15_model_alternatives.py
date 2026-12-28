"""The alternatives learn from earlier games only, on invented seasons."""

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))

import m15_model_alternatives as alt


def games(n=600, seed=3):
    rng = np.random.default_rng(seed)
    base = pd.DataFrame(
        {
            "season_end": np.repeat([2019, 2020, 2021, 2022, 2023, 2024], n // 6),
            "home_team_id": rng.integers(0, 5, n),
            "away_team_id": rng.integers(5, 10, n),
        }
    )
    return base, rng.normal(2, 12, n), np.ones(n)


def test_a_later_result_moves_no_earlier_strength_forecast():
    base, margin, home = games()
    before = alt.strength(base, margin, home, 0.05, 2.0, 0.7)
    changed = margin.copy()
    changed[300:] += 50
    after = alt.strength(base, changed, home, 0.05, 2.0, 0.7)
    np.testing.assert_array_equal(after[:301], before[:301])  # game 300 is forecast before it ends
    assert not np.allclose(after[301:], before[301:])


def test_strength_settings_are_chosen_before_the_scored_seasons():
    base, margin, home = games()
    changed = np.where(base.season_end >= 2022, margin * 3 + 20, margin)
    assert alt.chosen_strength(base, margin, home)[1] == alt.chosen_strength(base, changed, home)[1]


def test_blend_weights_use_earlier_seasons_only():
    base, margin, _ = games()
    seasons = base.season_end.to_numpy()
    arms = np.stack([margin + 1, np.ones(len(margin))], 1)
    ok = np.ones(len(margin), bool)
    out, weights = alt.blended(arms, margin, seasons, ok)
    np.testing.assert_allclose(out[seasons >= 2022], margin[seasons >= 2022])
    assert np.isnan(out[seasons < 2022]).all() and weights[2024] == [1.0, -1.0]
    changed = np.where(seasons == 2024, -margin, margin)
    assert alt.blended(arms, changed, seasons, ok)[1] == weights


def test_calibration_finds_a_slope_and_a_home_shift():
    rng = np.random.default_rng(5)
    n = 24000
    seasons = np.repeat(np.arange(2017, 2025), n // 8)
    z = rng.normal(0, 0.6, n)
    home = np.ones(n)
    truth = 1 / (1 + np.exp(-(1.0 * z + 0.4)))
    found = alt.calibrated(z * 13, np.full(n, 13.0), home, rng.random(n) < truth, seasons)
    assert np.isnan(found[seasons < 2022]).all()
    np.testing.assert_allclose(found[seasons >= 2022], truth[seasons >= 2022], atol=0.03)
