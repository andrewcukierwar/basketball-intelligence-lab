"""Online shared-credit recurrence and calibration boundaries."""

from pathlib import Path

import numpy as np
import pandas as pd
import pytest


@pytest.fixture
def model(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import tip_credit

    return tip_credit


def slate():
    return pd.DataFrame(
        dict(
            gid=np.arange(4).repeat(2),
            team=[1, 2] * 4,
            day=pd.date_range("2010-01-01", periods=4).repeat(2),
            year=np.repeat([2010, 2010, 2010, 2011], 2),
            home=[True, False] * 4,
            neutral=False,
            pts=[110, 100, 105, 100, 90, 95, 80, 98],
            threes=0,
            stripe=0,
            extra=0,
            ids=[np.arange(5), np.arange(5, 10)] * 4,
            mins=[np.full(5, 48.0)] * 8,
        )
    )


def test_credit_and_season_carry(model):
    x, y = model.path(slate())
    assert np.array_equal(y, [10, 5, -5, -18])
    for k, (team, player, ct, cp) in enumerate(model.SYSTEMS):
        assert x[0, k, 3] == 0
        # Same ten players, 48 minutes each. Both sides contribute to the difference.
        rate = 2 * team + 10 * player
        assert x[1, k, 3] == pytest.approx(10 * rate)
        cumulative = 10 + (5 - 10 * rate)
        assert x[2, k, 3] == pytest.approx(cumulative * rate)
        cumulative += -5 - cumulative * rate
        assert x[3, k, 3] == pytest.approx(cumulative * (2 * team * ct + 10 * player * cp))


def test_current_lineup_not_used(model):
    g = slate()
    x, _ = model.path(g)
    g.at[2, "ids"] = np.arange(100, 105)
    changed, _ = model.path(g)
    np.testing.assert_equal(x[:2], changed[:2])
    np.testing.assert_equal(x[:, :3], changed[:, :3])
    assert not np.array_equal(x[2:, 3:], changed[2:, 3:])
    g.loc[2:, "pts"] = 0
    np.testing.assert_equal(x[:2], model.path(g)[0][:2])
    with pytest.raises(ValueError, match="calendar"):
        model.path(g.assign(home=True))


def test_same_day_cross_team_player(model):
    g = slate()
    g.loc[2:3, "team"] = [3, 4]
    g.loc[2:3, "day"] = g.loc[4, "day"]
    # Yesterday's two clubs expected the same players as another game today.
    x, _ = model.path(g)
    g.loc[2, "pts"] += 100
    y, _ = model.path(g)
    np.testing.assert_equal(x[:3], y[:3])
    assert not np.array_equal(x[3], y[3])


def test_no_evaluation_selection(model):
    rng = np.random.default_rng(19)
    year = np.repeat([2008, 2012, 2015], 25)
    x = rng.normal(size=(len(year), 6, 7))
    y = rng.normal(size=len(year))
    result = model.select(year, x, y)
    y[year >= 2015] = np.nan
    np.testing.assert_equal(result, model.select(year, x, y))
