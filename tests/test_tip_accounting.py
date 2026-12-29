"""Chronology, game accounting and attribution for the integrated margin model."""

from pathlib import Path

import numpy as np
import pandas as pd
import pytest


@pytest.fixture
def model(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import tip_accounting

    return tip_accounting


@pytest.fixture
def games():
    return pd.DataFrame(
        dict(
            day=pd.date_range("2014-12-30", periods=5).repeat(4),
            gid=np.arange(10).repeat(2),
            year=[2014] * 8 + [2015] * 12,
            team=[1, 2, 3, 4] * 5,
            home=[True, False] * 10,
            neutral=True,
            ot=0,
            points=[113, 103] * 10,
            plays=100.0,
            extra=-4.0,
            two=-3.0,
            three=[11.0, 1.0] * 10,
            line=9.0,
        )
    )


def test_direction_and_offseason(model, games):
    x, pace, _ = model.states(games)
    assert np.all(x[:2] == 0)
    # Offense and opposing defense both get credit for the ten excess 3pt points.
    assert pace[2] == pytest.approx(94 + 2 * 0.045 * 6 + 2 * 0.004 * 6)
    assert x[2, 6] == pytest.approx(0.45 * pace[2] / 100)
    assert x[2, 11] == pytest.approx(x[2, 6])
    assert np.all(x[:, 13:] == 0)
    games.loc[games.index >= 4, "year"] = 2015
    z, adj, _ = model.states(games)
    assert z[2, 6] / adj[2] == pytest.approx(0.6 * x[2, 6] / pace[2])


def test_no_current_scores_or_tempo(model, games):
    early = model.forecasts(games)
    games.loc[12:, "ot"] = 1
    games.loc[12:, "plays"] = 99
    games.loc[12:, "points"] = [55, 66] * 4
    games.loc[12:, "extra"] = [1, -9] * 4
    late = model.forecasts(games)
    keys = ["total", "split", "pace_hat"]
    pd.testing.assert_frame_equal(early.loc[:3, keys], late.loc[:3, keys])
    assert not np.allclose(early.loc[4:, keys], late.loc[4:, keys])
    assert model.states(games)[2][-1] == pytest.approx(99 * 48 / 53)


def test_daily_integration_only_after_slate(model):
    f = pd.DataFrame(
        dict(day=[1, 1, 2, 3], margin=[2.0, -5.0, 4.0, 1.0], anchor=1.0, total=2.0, split=3.0)
    )
    early = model.integrate(f)
    f.loc[1, "margin"] = 70.0
    later = model.integrate(f)
    assert early[:2].tolist() == later[:2].tolist() == [1.0, 1.0]
    assert later[2] > early[2]
    np.testing.assert_allclose(later, model.integrate(f.iloc[[1, 0, 2, 3]]))


def test_incomplete_or_inconsistent_sides(model, games):
    for key, value in [("home", None), ("neutral", False), ("team", 2), ("gid", 77), ("ot", 1)]:
        f = games.copy()
        if key == "home":
            f[key] = f[key].astype("boolean")
        f.loc[0, key] = value
        with pytest.raises(ValueError, match="calendar"):
            model.states(f)


def test_playoff_rows_affect_history_not_ridge_labels(model, games):
    games.loc[games.gid < 8, "year"] = 2014
    games["postseason"] = games.gid.isin([6, 7])
    f = model.forecasts(games)
    assert f.game_id.astype(int).tolist() == [8, 9]
    games.loc[games.postseason, "points"] = 999
    pd.testing.assert_frame_equal(model.forecasts(games), f)
    games.loc[games.gid == 6, "three"] = 44.0
    g = model.forecasts(games)
    assert not np.allclose(f.split, g.split)
    games.loc[0, "postseason"] = True
    with pytest.raises(ValueError, match="postseason"):
        model.forecasts(games)


def test_carryover_only_learns_after_date(model):
    f = pd.DataFrame(
        dict(
            day=[1, 1, 2, 3],
            margin=[2.0, -5.0, 4.0, 1.0],
            anchor=1.0,
            split=3.0,
            with_playoffs=[5.0, 1.0, 4.0, 3.0],
        )
    )
    early = model.carryover(f)
    assert early[:2].tolist() == [2.0, 0.0]
    f.loc[0, "margin"] = 50.0
    later = model.carryover(f)
    np.testing.assert_array_equal(early[:2], later[:2])
    assert later[2] > early[2] and later[3] == early[3] == 1.0
