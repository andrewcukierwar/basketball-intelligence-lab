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


def test_fractional_segments_and_defense_sign(tmp_path):
    from datetime import date

    panels = tmp_path / "panels"
    panels.mkdir()

    def write(shares):
        np.savez(
            panels / "2014.npz",
            reg=[True, True, False],
            off=[[1, 2, 3, 4, 5], [1, 2, 3, 4, 6], [7, 8, 9, 10, 11], [12, 13, 14, 15, 16]],
            defn=[[7, 8, 9, 10, 11], [7, 8, 9, 10, 11], [1, 2, 3, 4, 5], [1, 2, 3, 4, 5]],
            idx=[0, 0, 1, 2],
            ft=shares,
            day=[date(2014, 10, 1).toordinal()] * 3,
            ctx=np.zeros((3, 6)),
            Y=[[200.0, 150.0], [0.0, 50.0], [300.0, 300.0]],
        )

    write([0.25, 0.75, 1.0, 1.0])
    (row,) = split.monthly(tmp_path, 2015)
    _, players, gram, rhs = row
    np.testing.assert_array_equal(players, np.arange(1, 12))
    # Independent design, possessions as rows; playoffs are excluded.
    first = [1, 1, 1, 1, 0.25, 0.75, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, -1, -1, -1, -1, -1]
    second = [0, 0, 0, 0, 0, 0, 1, 1, 1, 1, 1, -1, -1, -1, -1, -1, 0, 0, 0, 0, 0, 0]
    x = np.array([first, second])
    x -= x.mean(axis=0)
    np.testing.assert_allclose(gram, x.T @ x)
    np.testing.assert_allclose(rhs, x.T @ np.array([[200, 150], [0, 50]]))
    write([0.25, 0.25, 1.0, 1.0])
    with pytest.raises(ValueError, match="incomplete"):
        list(split.monthly(tmp_path, 2015))
