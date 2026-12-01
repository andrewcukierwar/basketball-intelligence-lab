import numpy as np
import pytest

from bil.models.impact_daily_reference import _block_positions


def test_positional_anchor_reorders_exact_keys_and_refuses_duplicates():
    game = np.array(["earlier", "a", "b", "b"])
    seq = np.array([1, 3, 1, 4])
    ref = np.array(["b", "a", "b"])
    assert _block_positions(game, seq, ref, np.array([4, 3, 1]), 1).tolist() == [3, 1, 2]
    with pytest.raises(ValueError, match="exact outer"):
        _block_positions(game, seq, ref, np.array([4, 3, 4]), 1)
