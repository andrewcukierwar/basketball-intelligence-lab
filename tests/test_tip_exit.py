"""Causality and support for the lagged exit model."""

from pathlib import Path

import numpy as np
import pandas as pd
import pytest


@pytest.fixture
def model(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import tip_exit

    return tip_exit


def test_order_uses_possessions_and_both_lineups(model, tmp_path):
    path = tmp_path / "tiny.npz"
    np.savez(
        path,
        idx=[0, 0, 1, 2],
        reg=[True, True, False],
        gid=[101, 101, 102],
        day=[20, 20, 21],
        off=[[1, 2, 3, 4, 5], [11, 2, 3, 4, 5], [6, 7, 8, 9, 10], [99, 2, 3, 4, 5]],
        defn=[[6, 7, 8, 9, 10], [6, 7, 8, 9, 10], [11, 2, 3, 4, 5], [6, 7, 8, 9, 10]],
        ctx=[[1, -5], [-1, 3], [1, 0]],
    )
    e = model.exits(path).set_index("pid")
    assert 99 not in e.index and e.loc[1, "last"] == 0.5 and e.loc[1, "exit_margin"] == 5
    assert e.loc[11, "last"] == 1 and e.loc[11, "first"] == 0 and e.loc[11, "exit_margin"] == 3


@pytest.fixture
def data():
    day = pd.date_range("2015-01-01", periods=6)
    schedule = pd.DataFrame(dict(day=day, year=2015, team=1, gid=range(6), home=True))
    boxes = schedule.drop(columns="home").assign(
        pid=22, minutes=[30, 28, 32, 8, 26, 27], usage=12, pf=2
    )
    events = pd.DataFrame(
        dict(
            gid=range(6),
            pid=22,
            ordinal=day.map(pd.Timestamp.toordinal),
            first=0,
            last=[1, 1, 1, 0.2, 1, 1],
            exit_margin=4,
        )
    )
    return schedule, boxes, events


def test_missing_today_is_still_forecast(model, data):
    schedule, boxes, events = data
    original = model.pairs(schedule, boxes, events)
    x = model.pairs(schedule, boxes.iloc[:4], events.iloc[:4])
    pd.testing.assert_frame_equal(
        original.iloc[:1].reset_index(drop=True), x.reset_index(drop=True)
    )
    assert x.gid.tolist() == [4] and x.role.item() == 30 and x.shortfall.item() == 22
    assert x["last"].item() == 0.2
    assert model.targets(x, boxes.iloc[:4]).item() == 0
    assert model.targets(x, boxes).item() == 26


def test_future_changes_only_move_later_estimates(model, data):
    schedule, boxes, events = data
    x = model.pairs(schedule, boxes, events)
    boxes.loc[4:, "minutes"] = 40
    events.loc[4:, "last"] = 0.5
    y = model.pairs(schedule, boxes.sample(frac=1, random_state=5), events)
    pd.testing.assert_frame_equal(x.iloc[:1], y.iloc[:1])
    assert x.iloc[1].minutes != y.iloc[1].minutes and x.iloc[1]["last"] != y.iloc[1]["last"]
    events.loc[3, "ordinal"] += 1
    with pytest.raises(ValueError, match="date mismatch"):
        model.pairs(schedule, boxes, events)
