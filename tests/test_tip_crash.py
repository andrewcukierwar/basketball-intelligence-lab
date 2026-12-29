"""Check historical side pairing, rolling cutoffs and season-level fitting."""

from pathlib import Path

import numpy as np
import pandas as pd
import pytest


@pytest.fixture
def model(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import tip_crash

    return tip_crash


@pytest.fixture
def sample():
    return pd.DataFrame(
        dict(
            team=[1, 2] * 6,
            opp=[2, 1] * 6,
            home=[True, False] * 6,
            year=2014,
            game_id=np.arange(6).repeat(2),
            day=pd.date_range("2014-01-01", periods=6).repeat(2),
            offensive=[10, 12] * 6,
            defensive=[28, 40] * 6,
            quick=[4, 5] * 6,
            oc=[30, 25] * 6,
            dc=[60, 65] * 6,
            oh=[0.2, 0.3] * 6,
            dh=[0.4, 0.5] * 6,
            ot=[2.0, 3.0] * 6,
            dt=[1.2, 1.3] * 6,
        )
    )


def test_opposing_defender_and_counters(model, sample):
    x, y = model.matchup(sample)
    assert np.isnan(x[:6]).all()
    np.testing.assert_allclose(y[0], [0.2, 0.08])
    np.testing.assert_allclose(y[1], [0.3, 0.125])
    np.testing.assert_allclose(x[6], [0.2, 0.08, 0.2, 0.08, 0.6, 0.2, 2.0, 1.3, 0.5, 1.3])
    sample.loc[6:, "offensive"] = 50
    sample.loc[6:, "dc"] = np.nan
    changed, _ = model.matchup(sample)
    np.testing.assert_allclose(changed[:8], x[:8])
    assert changed[8, 0] != x[8, 0]


def test_invalid_pair(model, sample):
    sample.loc[0, "opp"] = 3
    with pytest.raises(ValueError, match="sides"):
        model.matchup(sample)


def test_training_excludes_current_year_even_when_targets_missing(model):
    rng = np.random.default_rng(1029)
    x = rng.normal(size=(30, 10))
    y = rng.normal(size=(30, 2))
    year = np.repeat([2014, 2015, 2016], 10)
    a = model.predict(year, x, y)
    y[10:] = np.nan
    b = model.predict(year, x, y)
    assert np.isnan(a[:10]).all() and np.isfinite(b[10:]).all()
    np.testing.assert_array_equal(a[10:20], b[10:20])
    assert not np.allclose(a[20:], b[20:])
