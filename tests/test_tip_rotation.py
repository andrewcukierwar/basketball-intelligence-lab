"""Temporal isolation of the #1029 player arm."""

from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest


@pytest.fixture
def model(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import tip_rotation

    return tip_rotation


def test_transfer_never_removes_from_same_date_pool(model):
    history = [
        (1, 1, 5, 8, 31, 2012),
        (2, 2, 6, 8, 30, 2013),
        (3, 2, 5, 9, 15, 2013),
        (4, 3, 5, 9, 12, 2013),
    ]
    pre = [(0, 1, 5, 9, 10, 2013), (0, 2, 5, 10, 25, 2013)]
    frame = model.past_minutes(history, pre)
    assert frame.loc[frame.gid == 3, "player_id"].tolist() == [8, 9]
    assert frame.loc[frame.gid == 4, "player_id"].tolist() == [9]
    assert frame.loc[frame.gid == 4, "recent"].tolist() == [15]
    changed = model.past_minutes(history[:2] + [(3, 2, 5, 11, 42, 2013)], pre)
    pd.testing.assert_frame_equal(
        frame[frame.gid == 3].drop(columns="actual"),
        changed[changed.gid == 3].drop(columns="actual"),
    )


def test_rapm_month_is_predicted_before_its_possessions(model, tmp_path):
    panel = tmp_path / "panels"
    panel.mkdir()

    def write(year, points=200.0, weights=(0.25, 0.75, 1.0)):
        np.savez(
            panel / f"{year}.npz",
            reg=np.array([True, True]),
            off=np.array([[1, 2, 3, 4, 5], [1, 2, 3, 4, 6], [1, 2, 3, 4, 5]]),
            defn=np.tile(np.arange(7, 12), (3, 1)),
            idx=[0, 0, 1],
            ft=weights,
            day=[date(year, m, 5).toordinal() for m in [10, 11]],
            ctx=np.zeros((2, 8)),
            Y=np.full((2, 2), points),
        )

    for y in range(2009, 2013):
        write(y)
    original = model.rapm(tmp_path, 2013, 2013)
    write(2012, 0.0)
    changed = model.rapm(tmp_path, 2013, 2013)
    first = original.month.min()
    pd.testing.assert_frame_equal(
        original[original.month == first], changed[changed.month == first]
    )
    assert original[original.month > first].raw.iloc[0] > changed[changed.month > first].raw.iloc[0]
    write(2012, weights=(0.25, 0.8, 1.0))
    with pytest.raises(ValueError, match="segment weights"):
        model.rapm(tmp_path, 2013, 2013)
