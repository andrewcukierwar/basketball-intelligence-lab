"""Clock alignment, lagging and pre-archive isolation."""

from pathlib import Path

import numpy as np
import pandas as pd
import pytest


@pytest.fixture
def model(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import tip_clock

    return tip_clock


def test_directions_and_reset(model):
    tips = np.array([0, 24, 48, 240])
    offsets = np.array([-8, -5, -5, -8])
    miles = np.array([np.nan, 1250.0, 0.0, 1250.0])
    gaps = np.array([7, 1, 1, 8])
    x = model.itinerary(tips, offsets, miles, gaps)
    assert not x[0].any() and not x[-1].any()
    np.testing.assert_allclose(x[1, [0, 1, 3, 4, 5]], [2.75, 0, 4, 4, 3])
    assert x[2, 0] == pytest.approx(2.375)
    assert x[2, 4] == pytest.approx(4 / np.sqrt(2))
    y = model.itinerary(tips, -offsets, miles, gaps)
    assert y[1, 0] == 0 and y[1, 1] == pytest.approx(3 - 1.25 / 3)
    with pytest.raises(ValueError, match="leg"):
        model.itinerary(tips[::-1], offsets, miles, gaps)


def test_calendar_features_and_prefix(model):
    t = pd.DataFrame(
        dict(
            team_id=[1, 2] * 3,
            year=2015,
            home=[True, False] * 3,
            neutral=[False] * 4 + [True] * 2,
            day=pd.date_range("2015-01-01", periods=3).repeat(2),
            tip=pd.date_range("2015-01-02", periods=3, tz="UTC").repeat(2),
            zone=["America/Denver"] * 2 + ["America/Chicago"] * 4,
            miles=[np.nan, np.nan, 1000, 0, 0, 0],
        )
    )
    c, x = model.features(t)
    assert c[:, 0].tolist() == [1, 1, 0] and x[1, 3] == 3.5
    t.loc[4:, "zone"] = "America/Denver"
    t.loc[4, "miles"] = 1200
    later = model.features(t)[1]
    np.testing.assert_array_equal(x[:2], later[:2])
    assert x[2, 3] != later[2, 3]


def test_pre_archive_estimation_only(model):
    rng = np.random.default_rng(2014)
    teams = pd.DataFrame(
        dict(year=[2014] * 100 + [2015] * 20, team_id=[1, 2] * 60, scores=rng.normal(100, 10, 120))
    )
    c = rng.normal(size=(60, 5))
    x = rng.normal(size=(60, 6))
    first = model.correction(teams, c, x)
    teams.loc[100:, "scores"] = 0
    x[-1] *= 10
    other = model.correction(teams, c, x)
    np.testing.assert_allclose(first[:-1], other[:-1])
    assert first[-1] != other[-1]
    teams.loc[0, "scores"] += 100
    assert not np.allclose(first[:-1], model.correction(teams, c, x)[:-1])
