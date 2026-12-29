"""Temporal and roster checks for the portable residual experiment."""

from pathlib import Path

import numpy as np
import pandas as pd
import pytest


@pytest.fixture
def model(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import tip_transfer

    return tip_transfer


def test_transfers_and_no_restart(model):
    old = pd.DataFrame(
        dict(
            day=pd.to_datetime(["2019-04-01"] * 3),
            pid=[1, 2, 3],
            team=[1, 1, 2],
            minutes=[24, 32, 10],
        )
    )
    pre = pd.DataFrame(
        dict(
            day=pd.to_datetime(["2019-10-01", "2019-10-02", "2019-10-22", "2020-07-01"]),
            pid=[1, 4, 2, 1],
            team=[2, 1, 2, 1],
            minutes=[15, 18, 30, 10],
        )
    )
    opening = pd.Timestamp("2019-10-22")
    got = model.seeds(old, pre, opening)
    assert got == model.seeds(old, pre.iloc[:2], opening)
    assert set(got[2]) == {1, 3} and set(got[1]) == {2, 4}
    assert got[1][2] / got[1][4] == pytest.approx(8 / 14.4)
    assert sum(got[1].values()) == pytest.approx(5)
    with pytest.raises(ValueError, match="crosses"):
        model.seeds(old, pre, pd.Timestamp("2019-04-01"))


def test_pair_signs_and_transfer_removal(model):
    x = model.design({2: 0.25, 1: 0.5}, {3: 0.75, 4: 1}, True)
    assert x[1, 2] == 0.125 and x[3, 4] == -0.75 and x[3,] == -0.75
    assert model.shares({2: 2, 1: 3}, 1, {2: 4}) == {1: 5}
    with pytest.raises(ValueError, match="both teams"):
        model.design({1: 1}, {1: 1}, True)


def test_prior_only_and_hand_update(model):
    games = pd.DataFrame(
        dict(
            day=pd.date_range("2014-11-01", periods=3),
            game_id=list("abc"),
            home=[1, 2, 1],
            away=[2, 1, 2],
            anchor=0.0,
            year=2015,
            margin=[12.0, 0.0, 0.0],
        )
    )
    boxes = pd.DataFrame(
        [
            (season, gid, day, team, team * 10 + i, 48.0)
            for season, gid, day in [
                (2014, "x", pd.Timestamp("2014-04-01")),
                *zip(games.year, games.game_id, games.day),
            ]
            for team in (1, 2)
            for i in range(5)
        ],
        columns=["year", "gid", "day", "team", "pid", "minutes"],
    )
    empty = boxes.iloc[:0]
    a, _ = model.predict(games, boxes, empty)
    assert a[0] == 0
    assert a[1] == pytest.approx(
        -12 * (6.5 * 2 ** (-1 / 180) + 4 * 2 ** (-1 / 90)) / (169 + 6.5 + 4)
    )
    boxes.loc[boxes.gid == "b", "pid"] += 100
    b, _ = model.predict(games, boxes, empty)
    np.testing.assert_array_equal(a[:2], b[:2])
    assert a[2] != b[2]
    games.loc[1, "margin"] = 42
    c, _ = model.predict(games, boxes, empty)
    np.testing.assert_array_equal(b[:2], c[:2])
    assert b[2] != c[2]
    with pytest.raises(ValueError, match="incomplete preseason"):
        model.predict(games, boxes, boxes.iloc[[0]])
