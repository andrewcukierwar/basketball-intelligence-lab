"""Schedule-graph invariants, #1029."""

from pathlib import Path

import numpy as np
import pandas as pd
import pytest


@pytest.fixture
def model(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import tip_network

    return tip_network


def slate(model, rows):
    games = pd.DataFrame(rows, columns=["day", "home", "away", "neutral", "margin"])
    games.day = pd.to_datetime(games.day, unit="D")
    games[["home", "away"]] += model.FIRST
    games["anchor"] = 0.0
    return games


def test_reverse_edge_and_venue(model):
    g = slate(model, [(0, 1, 2, 0, 10), (55, 2, 1, 0, 0)])
    # A 55-day-old edge has half weight. No third team, so no indirect effect.
    x = model.exposures(g)
    np.testing.assert_array_equal(x[0], np.zeros(5))
    w = 0.5 ** (55 / 365)
    np.testing.assert_allclose(x[1], [-10 / 15.5, 0, -5 / 3.5, 0, 10 * w / (50 + w)])
    g.loc[1, "neutral"] = 1
    assert not model.exposures(g)[1, 3:].any()
    g.loc[0, "neutral"] = 1
    g.loc[1, "neutral"] = 0
    assert not model.exposures(g)[1, 3:].any()


def test_two_hop_effect(model):
    g = slate(model, [(0, 1, 2, 0, 0), (55, 2, 3, 0, 10), (110, 1, 4, 0, 0)])
    assert model.exposures(g)[2, 1] == pytest.approx((5 / 15.5) * 0.25 / 5.25)


def test_day_boundary(model):
    g = slate(
        model,
        [(0, 1, 2, 0, 10), (0, 3, 4, 0, -4), (1, 1, 3, 0, -7), (1, 2, 4, 0, 2), (2, 1, 2, 0, 5)],
    )
    pred = model.predict(g)
    assert pred[2] == pytest.approx(0.25 * 10 * 0.5 ** (1 / 365) / (50 + 0.5 ** (1 / 365)))
    g.loc[2:, "margin"] += 30
    after = model.predict(g)
    np.testing.assert_array_equal(pred[:4], after[:4])
    assert pred[4] != after[4]
    with pytest.raises(ValueError, match="chronological"):
        model.predict(g.iloc[::-1])
    g.loc[1, "home"] = g.loc[0, "home"]
    with pytest.raises(ValueError, match="repeated"):
        model.predict(g)
