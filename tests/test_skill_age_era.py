import numpy as np
import pytest

from bil.models.skill_age_era import design, fit_correction, forecast


def test_missing_corrections_preserve_exact_baseline_and_other_effect():
    terms = design(
        np.array([np.nan, 22.0, np.nan]),
        np.array([0.5, np.nan, np.nan]),
        np.array([0.4, 0.4, 0.4]),
        np.array([1000.0, 1000.0, 0.0]),
        fraction=True,
    )
    assert terms[0, 0] == terms[0, 4] == 0
    assert terms[0, 3] == pytest.approx(0.5 * np.log(1.5))
    assert terms[1, 3] == 0
    baseline = np.array([0.4, 0.3, 0.0])
    result = forecast(baseline, terms, np.array([0.5]), "era", fraction=True)
    assert result[0] > baseline[0]
    np.testing.assert_array_equal(result[1:], baseline[1:])


@pytest.mark.parametrize("fraction, rate, observed", [(True, 0.5, 75.0), (False, 2.0, 350.0)])
def test_likelihood_fits_positive_signal_and_respects_bounds(fraction, rate, observed):
    terms = np.tile([0.0, 0.0, 0.0, 0.5, 0.0], (8, 1))
    base = np.full(8, rate)
    beta = fit_correction(
        base, terms, np.full(8, observed), np.full(8, 100.0), "era", fraction=fraction
    )
    assert 0 < beta[0] <= 1
    assert (forecast(base, terms, beta, "era", fraction=fraction) > base).all()
