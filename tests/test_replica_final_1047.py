"""Learned weights of the main test (#1047)."""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("lightgbm")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import m15_replica_final as final


def test_learned_weights_find_the_best_forecast_and_use_earlier_weeks_only() -> None:
    rng = np.random.default_rng(0)
    week = np.repeat(np.arange(100), 40)
    truth = rng.normal(size=4000) * 6
    parts = truth[:, None] + rng.normal(size=(4000, 3)) * [1.0, 6.0, 6.0]
    y = truth + rng.normal(size=4000)
    got = final.stacked(parts, y, week, 50)
    late = week >= 50
    assert np.isnan(got[~late]).all()
    assert ((y - got)[late] ** 2).mean() < ((y - parts.mean(1))[late] ** 2).mean() / 2
    changed = final.stacked(parts, np.where(week >= 70, 99.0, y), week, 50)
    np.testing.assert_array_equal(got[late & (week <= 70)], changed[late & (week <= 70)])


def test_without_evidence_the_weights_are_equal() -> None:
    parts, y = np.array([[1.0, 2.0, 6.0]] * 2), np.array([3.0, 0.0])
    np.testing.assert_allclose(final.stacked(parts, y, np.array([0, 1]), 1)[1], 3.0)
