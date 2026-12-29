"""As-of timing and numerical checks for the box-informed player arm."""

import numpy as np
import pandas as pd
import pytest

from bil.models import tip_split as split


def test_separate_roles_shrink_to_specified_means():
    design = np.array([[1.0, 0, 0, -1], [0, 1, -1, 0], [1, 0, -1, 0]])
    gram = design.T @ design
    rhs = design.T @ np.array([[1.0, 2], [20, 30], [3, 4]])
    prior = np.arange(8, dtype=float).reshape(4, 2)
    result = split.fit(gram, rhs, prior)
    np.testing.assert_allclose(
        result, np.linalg.solve(gram + 4000 * np.eye(4), rhs + 4000 * prior), atol=1e-8
    )
    np.testing.assert_allclose(split.fit(gram * 0, rhs * 0, prior), prior)


def test_box_history_and_month_updates_are_strict(monkeypatch, tmp_path):
    players = np.array([2, 5])
    stats = np.ones((8, 15))
    stats[:, 0] = 30
    boxes = pd.DataFrame(stats)
    boxes.insert(0, "player_id", np.tile(players, 4))
    boxes.insert(0, "month_id", np.repeat([1, 2, 3, 4], 2))
    monkeypatch.setattr(split.BoxHistory, "load", lambda *args: split.BoxHistory(boxes))
    shock = 0.0

    def monthly(build, year):
        if year == 2014:
            yield 2, players, np.eye(4), np.ones((4, 2))
        if year == 2015:
            yield 3, players, np.eye(4), np.full((4, 2), shock)
            yield 4, players, np.eye(4), np.ones((4, 2))

    monkeypatch.setattr(split, "monthly", monthly)
    initial = split.split_ratings(tmp_path, 2015)
    shock = 1000.0
    boxes.loc[4, 2] = 90.0
    shocked = split.split_ratings(tmp_path, 2015)
    assert len(initial) == 4
    pd.testing.assert_frame_equal(initial[initial.month == 3], shocked[shocked.month == 3])
    assert not np.allclose(initial.raw[initial.month == 4], shocked.raw[shocked.month == 4])
    with pytest.raises(ValueError, match="unknown"):
        split.BoxHistory(boxes).before(np.array([4]), 3)
