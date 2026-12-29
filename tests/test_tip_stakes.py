"""Schedule isolation for #1029 playoff incentives."""

from pathlib import Path

import numpy as np
import pandas as pd
import pytest


@pytest.fixture
def model(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import tip_stakes

    return tip_stakes


def test_same_conference_head_to_head(model):
    # Seventh and eighth are separated by <1 win; losing gives the other side a win.
    table = np.array([[44.8, 44.1] + [47.5] * 6 + [35.1] * 7 + [42.3]])
    peers = np.arange(1, 15)
    np.testing.assert_array_equal(model.stakes(table, peers, 0, 1), [0, 0])
    np.testing.assert_array_equal(model.stakes(table, peers, 0, 15), [0, 1])
    table[0, 0] = 29.3
    np.testing.assert_array_equal(model.stakes(table, peers, 0, 1), [1, 0])


def test_same_slate_isolation(model):
    rows = []
    for day in range(82):
        for team in range(0, 30, 2):
            rows.append(
                (
                    2015,
                    day,
                    len(rows),
                    model.FIRST + team,
                    model.FIRST + team + 1,
                    3 if (day + team) % 4 else -6,
                )
            )
    games = pd.DataFrame(rows, columns=["year", "day", "game_id", "home", "away", "diff"])
    design, _ = model.features(games)
    games.loc[games.day >= 65, "diff"] *= -1
    altered, _ = model.features(games)
    np.testing.assert_array_equal(design[games.day <= 65], altered[games.day <= 65])
    assert np.any(design[games.day > 65] != altered[games.day > 65])
    assert not design[games.day < 54].any()
    with pytest.raises(ValueError):
        model.features(games.iloc[::-1])
