"""Tests for the #382 development comparison helpers."""

from __future__ import annotations

import numpy as np

from bil.models.lebron import penalty, rapm, upstream
from bil.models.rapm.multiseason import build_matrix


def test_with_target_replaces_one_fit_target_and_leaves_the_rest() -> None:
    off = np.array([[1, 2, 3, 4, 5]], dtype=np.int64)
    dfn = np.array([[6, 7, 8, 9, 10]], dtype=np.int64)
    rows = rapm.Rows(
        season=np.array([2020]),
        day=np.array([1]),
        y={"team:asof": np.array([100.0]), "none:asof": np.array([90.0])},
        design=build_matrix(off, dfn),
    )
    swapped = upstream.with_target(rows, "team:asof", np.array([80.0]))
    assert swapped.y["team:asof"][0] == 80.0
    assert rows.y["team:asof"][0] == 100.0  # the original rows are not modified
    assert swapped.y["none:asof"] is rows.y["none:asof"]


def test_design_is_fixed_in_advance() -> None:
    """Nothing is selected: the arms, contrasts and seasons are constants of the module."""
    assert set(upstream.PRIOR_SETS) == {
        f"{b}_{v}" for b in ("v3", "v4") for v in ("ii", "i", "iii")
    }
    for a, b in upstream.CONTRASTS:
        assert a in {*upstream.PRIOR_SETS, *upstream.LUCK_ARMS} and b in upstream.PRIOR_SETS
    for config, seasons in upstream.SEASONS.items():
        assert set(penalty.TEST) <= set(seasons)
        assert max(seasons) < rapm.DEV_END.year
