"""Temporal and attribution checks on learned scoring modes."""

from pathlib import Path

import numpy as np
import pandas as pd
import pytest


@pytest.fixture
def model(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import tip_persistence

    return tip_persistence


def test_learned_credit_and_carry(model):
    params = model.Dynamics(np.eye(1), np.array([0.2]), np.array([0.9]), np.array([0.5]))
    t = np.array([[0, 1], [2, 3], [1, 0]])
    y = np.array([1, 1, 2])
    d = np.array([1, 1, 2])
    obs = np.array([[10.0], [70.0], [-50.0]])
    p = model.track(t, y, d, obs, params)
    np.testing.assert_array_equal(p[:2], np.zeros((2, 2)))
    np.testing.assert_allclose(p[2], [-2 * 10 * 0.045 * 0.6, -2 * 10 * 0.2 * 0.5 * 0.9])
    t[1, 0] = 0
    with pytest.raises(ValueError, match="repeated team"):
        model.track(t, y, d, obs, params)


def test_same_opponent_not_evidence(model):
    t = np.tile([[0, 1], [1, 0]], (60, 1))
    with pytest.raises(ValueError, match="eligible history"):
        model.dynamics(t, np.arange(len(t)) // 60, np.ones((len(t), 1)))


def test_future_components_cannot_change_fitted_modes_or_state(model):
    rng = np.random.default_rng(1029)
    n = 150
    f = pd.DataFrame(
        dict(
            team=np.tile([1, 2, 3, 4, 1, 3, 4, 2, 1, 4, 2, 3], n // 3),
            gid=np.arange(2 * n).repeat(2),
            home=np.tile([True, False], 2 * n),
            year=(2012 + np.arange(n) // 50).repeat(4),
            neutral=False,
            postseason=False,
            day=pd.date_range("2012-01-01", periods=n).repeat(4),
            points=rng.normal(100, 10, 4 * n),
        )
    )
    f[model.ACCOUNTS] = rng.normal(size=(len(f), 5))
    original = model.standalone(f, 2013)
    f.loc[480:, model.ACCOUNTS] = rng.normal(size=(120, 5))
    f.loc[480:, "points"] = 0.0
    changed = model.standalone(f, 2013)
    assert len(original) == 100
    for name in ("fixed", "learned"):
        np.testing.assert_allclose(original[name][:42], changed[name][:42], atol=1e-12)
        assert not np.allclose(original[name][42:], changed[name][42:])


def test_daily_increment(model):
    f = pd.DataFrame(
        dict(
            day=[1, 1, 2, 3],
            fixed=1.0,
            learned=[3.0, 2.0, 2.0, 1.0],
            margin=[3.0, 2.0, 1.0, 0.0],
            anchor=1.0,
        )
    )
    pred = model.incremental(f)
    np.testing.assert_allclose(pred, [1, 1, 1 + 5 / ((13 / 0.35) ** 2 + 5), 1])
    with pytest.raises(ValueError, match="unordered"):
        model.incremental(f.iloc[::-1])
