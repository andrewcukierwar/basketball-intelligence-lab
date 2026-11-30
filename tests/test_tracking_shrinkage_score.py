"""Bootstrap differences keep all observations from a selected whole cluster."""

import numpy as np
import pytest

from bil.models.tracking_shrinkage_score import _paired


def test_tracking_pair_uses_game_cluster_totals_and_common_denominator():
    first = np.array([4.0, 4.0, 0.0])
    second = np.zeros(3)
    game = np.array(["a", "a", "b"])
    linear = _paired(first, second, game)
    root = _paired(first, second, game, rmse=True)
    assert linear["delta"] == pytest.approx(8 / 3)
    assert linear["ci95"] == [0.0, 4.0]
    assert root["delta"] == pytest.approx(np.sqrt(8 / 3))
    assert root["ci95"] == [0.0, 2.0]
