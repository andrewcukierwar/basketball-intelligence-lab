"""Earlier game-night coaches only; distinguish club history from experience elsewhere."""

from pathlib import Path

import numpy as np
import pandas as pd
import pytest


@pytest.fixture
def model(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import tip_coach

    return tip_coach


@pytest.fixture
def slate():
    g = pd.DataFrame(
        dict(
            day=pd.date_range("2015-01-01", periods=6),
            year=2015,
            h_team=[1, 1, 1, 3, 3, 3],
            a_team=2,
            h_coach=["C", "C", "C", "C", None, "C"],
            a_coach="D",
            neutral=False,
            margin=[-12, 0, 12, 8, 10, 12],
            anchor=0.0,
        )
    )
    obs = np.tile([0.2, 0.3, 0.15, 0.28, 91.0], (6, 2, 1))
    obs[:, 1, 0] = 0.45
    return g, obs


def test_centered_similarity(model):
    x = np.eye(5)[0]
    moments = np.r_[2, 12, 2 * x, 20 * x]  # styles 0 and 2, errors 2 and 10
    assert model.response(moments, x) == 0
    assert model.response(moments, 2 * x) == pytest.approx(8 / 102)
    assert model.response(moments, np.zeros(5)) == pytest.approx(-8 / 102)


def test_transfer_only_after_observed_change_and_not_missing(model, slate):
    g, obs = slate
    x, _ = model.design(g, obs)
    assert np.all(x[:4, 2] == 0) and x[4, 2] > 0 and x[5, 2] == 0
    g.loc[4:, "year"] = 2016
    assert model.design(g, obs)[0][4, 2] == 0


def test_future_results_coach_and_styles_do_not_enter(model, slate):
    g, obs = slate
    x, _ = model.design(g, obs)
    g.loc[3:, ["margin", "h_coach"]] = [44, "X"]
    obs[3:] = 0
    changed, _ = model.design(g, obs)
    np.testing.assert_array_equal(x[:4], changed[:4])
    assert not np.allclose(x[4:], changed[4:])
    g.loc[1, "day"] = g.day.iloc[0]
    with pytest.raises(ValueError, match="twice"):
        model.design(g, obs)


def test_yearly_fit_and_rebound_denominator(model):
    year = np.array([2014, 2015, 2015, 2016])
    x = np.ones((4, 1))
    result = model.forecast(year, x, np.array([0.0, 50.0, 50.0, 10.0]))
    assert list(result[:3]) == [0, 0, 0] and result[3] > 0
    pair = dict(
        shots=[80, 90],
        arc=[30, 35],
        ft=[10, 20],
        lost=[9, 15],
        offboard=[10, 5],
        defboard=[20, 30],
        minutes=[240, 240],
    )
    g = pd.DataFrame(
        {side + "_" + k: [v[i]] for k, v in pair.items() for i, side in enumerate("ha")}
    )
    rates = model.styles(g)[0]
    np.testing.assert_allclose(rates[:, 3], [0.25, 0.2])
    assert rates[0, 4] == rates[1, 4] == pytest.approx((83.4 + 108.8) / 2)
