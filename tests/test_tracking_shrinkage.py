"""Check opportunity units, the forecast clock and explicit fallback conditions."""

from datetime import date, timedelta

import numpy as np

from bil.models.tracking_shrinkage import estimate_tracking_rates
from bil.models.tracking_spm import TrackingGame

CUTOFF = date(2023, 10, 1)


def test_shrinkage_uses_pooled_opportunities_and_keeps_observed_zero():
    games = [
        TrackingGame(CUTOFF - timedelta(days=1), 1, False, (100, 0, 10, 0)),
        TrackingGame(CUTOFF - timedelta(days=2), 2, True, (400, 20, 40, 20)),
        TrackingGame(CUTOFF - timedelta(days=3), 3, False, (0, 0, 0, 0)),
        TrackingGame(CUTOFF - timedelta(days=3), 4, False, (2, -2, 0, 0)),
        TrackingGame(CUTOFF, 1, False, (500, 100, 200, 200)),
        TrackingGame(CUTOFF + timedelta(days=1), 5, False, (500, 100, 200, 200)),
    ]
    estimate = estimate_tracking_rates(games, [1, 2, 3, 4, 5], CUTOFF)
    np.testing.assert_allclose(estimate.league_rate, [4, 10, 0.4])
    np.testing.assert_allclose(estimate.raw[0], [0, 10, 0])
    np.testing.assert_allclose(estimate.shrunk[0], [500 * 4 / 600, 10, 50 * 0.4 / 60])
    assert np.isnan(estimate.shrunk[2:]).all()
    assert estimate.observed_games.tolist() == [1, 1, 1, 0, 0]
    assert estimate.invalid_games.tolist() == [0, 0, 0, 1, 0]
    regular = estimate_tracking_rates(games, [1, 2], CUTOFF, regular_only=True)
    np.testing.assert_allclose(regular.league_rate, [0, 10, 0])
    assert np.isnan(regular.raw[1]).all()


def test_recency_uses_distinct_role_opportunity_clocks():
    games = [TrackingGame(CUTOFF - timedelta(days=730), 1, False, (100, 2, 20, 5))]
    result = estimate_tracking_rates(games, [1], CUTOFF, recency=True)
    np.testing.assert_allclose(result.exposure[0], [50, 25, 5])
    np.testing.assert_allclose(result.raw[0], [2, 20, 0.25])
    np.testing.assert_allclose(result.shrunk[0], result.raw[0])


def test_empty_earlier_opportunities_leave_all_rates_missing():
    result = estimate_tracking_rates([], [4, 19], CUTOFF, recency=True)
    assert np.isnan(result.raw).all()
    assert np.isnan(result.shrunk).all()
    assert np.isnan(result.league_rate).all()
    np.testing.assert_array_equal(result.observed_games, [0, 0])


def test_any_unavailable_tracking_component_uses_exact_box_defense():
    from bil.models.spm import CODES, LinearPrior
    from bil.models.tracking_shrinkage_fit import SCORE_MODELS, predict_tracking_models

    box_model = LinearPrior((), np.zeros(0), np.zeros(0), np.zeros(0), 3.0)
    tracking_defense = LinearPrior((len(CODES),), np.zeros(1), np.ones(1), np.ones(1), -2.0)
    models = {
        name: (box_model, box_model if name.startswith("box") else tracking_defense)
        for name in SCORE_MODELS
    }
    tracking = np.array([[0.0, 4.0, 0.30], [2.0, 19.0, np.nan]])
    predictions, matched = predict_tracking_models(
        models, np.zeros((2, len(CODES))), tracking, tracking, tracking
    )
    assert matched.tolist() == [True, False]
    for name in ("unshrunk", "shrunk", "recency"):
        np.testing.assert_array_equal(predictions[name], [[3.0, -2.0], [3.0, 3.0]])
