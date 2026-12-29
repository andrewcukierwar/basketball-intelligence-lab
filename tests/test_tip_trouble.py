"""Ownership, lagged rotations, matchup signs and fixed training window."""

from pathlib import Path

import numpy as np
import pandas as pd
import pytest


@pytest.fixture
def model(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import tip_trouble

    return tip_trouble


def test_feed_filters(model):
    from tip_whistle import personal

    for code, keep in [("1", True), ("31", True), ("30", False), ("11", False), ("17", False)]:
        row = dict(GAME_ID="21300001", EVENTNUM="7", EVENTMSGTYPE="6", EVENTMSGACTIONTYPE=code)
        assert personal(row) == (("0021300001", "7") if keep else None)
    for kind, keep in [
        ("Shooting", True),
        ("Technical", False),
        ("Defense 3 Second", False),
        ("Double Personal", False),
    ]:
        row = dict(gameId="0022500001", actionNumber="9", actionType="Foul", subType=kind)
        assert personal(row) == (("0022500001", "9") if keep else None)


def test_thresholds_and_missing_labels(model):
    b = pd.DataFrame(
        dict(team=1, gid=[1, 1, 1, 1, 1, 2], day="d", pid=range(6), pf=[2, 4, 2, 0, 3, 0])
    )
    calls = (
        b.iloc[[0, 1, 2, 4]]
        .drop(columns="pf")
        .assign(n=[2, 4, 2, 2], q1=[2, 1, 1, 2], half1=[2, 3, 2, 2])
    )
    np.testing.assert_equal(
        model.reconcile(b, calls).trouble.to_numpy(), [1.0, 1.0, 0.0, 0.0, np.nan, np.nan]
    )


def test_lag_and_opponent_direction(model):
    games = pd.DataFrame(
        dict(
            day=pd.date_range("2015-01-01", periods=8).repeat(2),
            year=2015,
            gid=np.arange(8).repeat(2),
            team=[1, 2] * 8,
            home=[True, False] * 8,
        )
    )
    b = (
        games.loc[games.index.repeat(6)]
        .drop(columns="home")
        .assign(pid=list(range(6)) * 16, minutes=30, usage=10, big=7)
    )
    b = b.assign(fta=b.team + 1, pf=b.team, trouble=(b.team == 1).astype(float))
    x = model.features(games, b)
    assert x.gid.min() == 5
    home = x[x.home]
    assert (home.fta == 18).all() and (home.drawn == 6).all() and (home.forced == 6).all()
    changed = b.copy()
    changed.loc[changed.gid >= 6, ["minutes", "fta", "pf", "trouble"]] = 0
    y = model.features(games, changed.sample(frac=1, random_state=1))
    cols = model.ROLE + model.PRESSURE
    pd.testing.assert_frame_equal(x.loc[x.gid <= 6, cols], y.loc[y.gid <= 6, cols])
    assert not x.loc[x.gid == 7, cols].equals(y.loc[y.gid == 7, cols])
    missing = model.features(games, b[b.gid < 6])
    assert missing[missing.gid == 6].label.isna().sum() == 12
    with pytest.raises(ValueError, match="invalid schedule"):
        model.features(games.assign(home=True), b)


def test_fit_never_uses_evaluation_labels(model):
    rng = np.random.default_rng(13)
    x = pd.DataFrame(rng.normal(size=(300, 8)), columns=model.ROLE + model.PRESSURE)
    x.minutes += 30
    x.usage += 14
    x["day"] = pd.date_range("2014-07-01", periods=len(x))
    x["year"] = x.day.dt.year
    x["label"] = (x.fta > 0).astype(float)
    x["actual"] = x.minutes - 4 * x.label
    a = model.forecast(x)
    x.loc[x.year == 2015, ["actual", "label"]] = np.nan
    b = model.forecast(x)
    np.testing.assert_equal(a.delta.to_numpy(), b.delta.to_numpy())
    assert a.delta.abs().max() > 0
