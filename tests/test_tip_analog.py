"""Timing, feature alignment and training boundaries for rotation analogues."""

from pathlib import Path

import numpy as np
import pandas as pd
import pytest


@pytest.fixture
def model(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import tip_analog

    return tip_analog


def test_matching_rotation_outweighs_disjoint(model):
    obs = np.array([[1.0], [-1.0], [0.0]])
    day = np.arange(3)
    shared = np.array([[1.0, 0], [1.0, 0], [1.0, 0]])
    changed = shared.copy()
    changed[0] = [0, 1]
    x, a = model.recall(day, shared, obs)
    y, b = model.recall(day, changed, obs)
    np.testing.assert_array_equal(x, y)
    assert np.all(b[-1] < a[-1])
    assert np.all(x[0] == 0) and x[1, 0] == pytest.approx(2 ** (-1 / 32) / (4 + 2 ** (-1 / 32)))


def test_no_future_ids_or_minutes(model):
    g = pd.DataFrame(
        dict(
            team=[1, 2] * 5,
            home=[True, False] * 5,
            neutral=False,
            gid=np.arange(5).repeat(2),
            day=pd.date_range("2014-01-01", periods=5).repeat(2),
            pts=[102.0, 96.0] * 5,
            threes=0.0,
            stripe=0.0,
            extra=0.0,
            ids=[[4, 6], [8, 10]] * 5,
            mins=[[100.0, 140.0]] * 10,
        )
    )
    x, a, y = model.design(g)
    assert y.tolist() == [6] * 5 and x[0, 0] == 2
    g.at[6, "ids"] = [1, 3]
    g.at[6, "mins"] = [120.0, 120.0]
    g.loc[6, "pts"] = 145.0
    z, b, _ = model.design(g)
    np.testing.assert_array_equal(x[:4], z[:4])
    np.testing.assert_array_equal(a[:4], b[:4])
    assert not np.allclose(a[4], b[4])
    g.loc[0, "home"] = False
    with pytest.raises(ValueError, match="calendar"):
        model.design(g)


def test_offseason_fit(model):
    year = np.repeat([2014, 2015, 2016], 3)
    x = np.ones((9, 2))
    y = np.ones(9)
    p = model.fit(year, x, y)
    y[3] = -80
    q = model.fit(year, x, y)
    np.testing.assert_array_equal(p[3:6], q[3:6])
    assert p[6] != q[6]
