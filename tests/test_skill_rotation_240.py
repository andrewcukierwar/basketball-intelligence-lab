"""Offline unit tests for #240 expected-rotation skill context aggregation and bootstrap."""

from __future__ import annotations

import numpy as np
import pytest

from bil.features.box import FEATURES
from bil.models.skill_rotation_240 import _bootstrap_cluster_ci, rotation_weighted_link


def test_rotation_weighted_link_excludes_self_and_handles_cold_players() -> None:
    n_feat = len(FEATURES)
    league = np.zeros(n_feat, dtype=np.float64)
    p1 = np.full(n_feat, 1.0, dtype=np.float64)
    p2 = np.full(n_feat, -0.5, dtype=np.float64)
    links = {1: p1, 2: p2}

    # Excluding player 1 leaves player 2 (30 min, -0.5) and cold player 3 (10 min, 0.0)
    # Weighted mean = (30 * -0.5 + 10 * 0.0) / 40 = -0.375
    got = rotation_weighted_link({1: 35.0, 2: 30.0, 3: 10.0}, links, league, exclude_player=1)
    np.testing.assert_allclose(got, -0.375)

    # Empty rotation returns zero vector
    empty = rotation_weighted_link({}, links, league)
    np.testing.assert_allclose(empty, 0.0)


def test_bootstrap_cluster_ci_negative_signal() -> None:
    n_feat = len(FEATURES)
    deltas = {f"g{i}": np.full(n_feat, -0.005, dtype=np.float64) for i in range(10)}
    denoms = {f"g{i}": np.full(n_feat, 1.0, dtype=np.float64) for i in range(10)}
    pt, ci = _bootstrap_cluster_ci(deltas, denoms, draws=200, seed=42)
    assert pt < 0.0
    assert ci[0] == pytest.approx(pt)
    assert ci[1] == pytest.approx(pt)
