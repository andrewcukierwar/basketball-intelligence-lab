"""Guard role selection, equivalent possession counts and forecast cutoffs."""

from pathlib import Path

import numpy as np
import pandas as pd
import pytest


@pytest.fixture
def model(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import tip_stagger

    return tip_stagger


def test_equal_individual_shares_different_cover(model):
    leaders = [1, 2, 3]
    w = np.array([0.25, 0.25, 0.50])
    together = np.array([[1, 2], [1, 2], [4, 5]])
    apart = np.array([[1, 4], [1, 4], [2, 5]])
    np.testing.assert_allclose(model.stagger(together, w, leaders), [-0.25, -0.25])
    np.testing.assert_allclose(model.stagger(apart, w, leaders), [0.25, 0.25])


def test_missing_panel_and_strict_lags(model):
    games = pd.DataFrame(
        dict(game_id=[1, 2, 3, 4], home=10, away=11, day=pd.date_range("2015-01-01", periods=4))
    )
    boxes = {(g, t): [(1, 10), (2, 8), (3, 5)] for g in games.game_id for t in (10, 11)}
    panel = {(2, 10): (games.day[1].toordinal(), np.array([[1, 4], [2, 5]]), np.array([50, 50]))}
    x = model.features(games, panel, boxes)
    np.testing.assert_allclose(x[:, 0], [0, 0, 0.25 / 6, 0.25 / 6])
    boxes[2, 10] = [(4, 100), (5, 100)]
    np.testing.assert_array_equal(model.features(games, panel, boxes), x)
    np.testing.assert_array_equal(model.features(games, {}, boxes)[:2], x[:2])
    games.loc[1, "day"] = games.day[0]
    with pytest.raises(ValueError, match="duplicate"):
        model.features(games, panel, boxes)


def test_no_same_season_calibration(model):
    games = pd.DataFrame(
        dict(year=[2015, 2016, 2016, 2017], anchor=[2] * 4, margin=[4.0, 6.0, 8.0, 4.0])
    )
    x = np.full((4, 2), 0.05)
    p = model.fit(games, x)
    games.loc[1, "margin"] = -100.0
    q = model.fit(games, x)
    assert p[0] == 2 and p[1] > 2 and q[3] != p[3]
    np.testing.assert_array_equal(p[:3], q[:3])
