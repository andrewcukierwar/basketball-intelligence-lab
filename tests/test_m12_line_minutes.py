from __future__ import annotations

from datetime import date
from typing import Any

import numpy as np
import pytest

from bil.evaluation import m12_expected_minutes as em
from bil.evaluation import m12_line_minutes as lm


def test_minutes_if_played_ignore_absences_and_the_future(monkeypatch: Any) -> None:
    seen: list[Any] = []

    def learner(x: Any, y: Any, now: Any) -> Any:
        seen.append(y.copy())
        return np.full(len(now), y.mean())

    monkeypatch.setattr(em, "trees", learner)
    monkeypatch.setattr(em, "FIRST_TEAM_GAMES", 1)
    jan, feb = date(2020, 1, 10).toordinal(), date(2020, 2, 10).toordinal()
    r = em.Rows(
        np.zeros((5, 2)), np.array([30.0, 0.0, 20.0, 40.0, np.nan]),
        np.array([jan, jan, jan, feb, feb]), np.array([jan, jan, feb + 1, feb, feb]),
        np.array([0, 0, 1, 2, 2]), np.arange(5), np.zeros(5, bool),
        tuple((i, "A") for i in range(3)),
    )  # fmt: skip
    got = lm.if_played(r)
    assert np.isnan(got[:3]).all()
    assert got[3:].tolist() == [30.0, 30.0]
    assert [v.tolist() for v in seen] == [[30.0]]


def test_columns_keep_row_order_and_limits() -> None:
    rows = {
        "minutes": np.array([10.0, 20.0, 30.0]), "game_id": np.array([1, 1, 1]),
        "team": np.array(["7", "7", "7"]), "player_id": np.array([3, 4, 5]),
    }  # fmt: skip
    got = lm.columns(rows, {(1, "7"): {5: 60.0, 3: 12.0}}, {(1, "7", 4): 0.2})
    assert got["trees"].tolist() == [12.0, 1.0, 48.0]
    assert got["played"].tolist() == [10.0, 1.0, 30.0]


def test_change_and_rule() -> None:
    rng = np.random.default_rng(0)
    b = [rng.uniform(1, 2, 4000) for _ in range(2)]
    week = np.repeat(np.arange(100), 40)
    got = lm.change([0.9 * v for v in b], b, week, False)
    assert got["change"] == pytest.approx(-0.1)
    assert got["ci99"][1] < 0
    assert lm.change([0.81 * v for v in b], b, week, True)["change"] == pytest.approx(-0.1)
    assert lm.passes(got, {"change": -0.1})
    assert not lm.passes(got, {"change": 0.1})
    mixed = lm.change([0.5 * b[0], 1.1 * b[1]], b, week, False)
    assert not lm.passes(mixed, {"change": -0.1})


def test_minutes_from_another_cutoff_are_refused() -> None:
    rows = {
        "minutes": np.array([10.0]), "game_id": np.array([1]),
        "team": np.array(["7"]), "player_id": np.array([3]),
    }  # fmt: skip
    lm.same_minutes(rows, {(1, "7"): {3: 10.0}})
    with pytest.raises(ValueError, match="different projections"):
        lm.same_minutes(rows, {(1, "7"): {3: 11.0}})
