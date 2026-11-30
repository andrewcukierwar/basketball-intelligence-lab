"""Checks for the registered outer pairing and opening player bootstrap."""

from types import SimpleNamespace

import numpy as np
import pytest

from bil.models.rapm.final_history_outer import COHORTS
from bil.models.rapm.final_history_outer_score import _losses, _open_forecasts
from bil.models.rapm.final_history_player_score import _summarize


def test_refuses_incomplete_frozen_outer_index_before_projecting():
    with pytest.raises(ValueError, match="registered origins and cohorts"):
        _open_forecasts(None, None, {"forecasts": []}, {})


def test_pooled_delta_preserves_possession_denominators_and_pairing():
    reference = dict.fromkeys(
        ("W2-fixed", "W2-tuned", "W5", "same-penalty-W5", "scaled-W5"), np.zeros(3)
    )
    blocks = [
        SimpleNamespace(
            origin="one",
            view=SimpleNamespace(
                data={
                    "game_id": np.array(["a", "a", "b"]),
                    "game_date": np.array(
                        ["2023-10-08", "2023-10-08", "2023-10-09"], dtype="datetime64[D]"
                    ),
                }
            ),
            predictions={
                COHORTS[0]: {**reference, "CAREER-H365": np.array([2.0, 2.0, 0.0])},
                COHORTS[1]: {"selected-career": np.zeros(3)},
                COHORTS[2]: {"selected-career": np.zeros(3)},
            },
        )
    ]
    result = _losses(blocks, {"one": np.zeros(3)}, "CAREER-H365")
    assert result["arms"]["CAREER-H365"]["mse"] == pytest.approx(8 / 3)
    pair = result["pairs"]["CAREER-H365 vs W2-fixed"]
    assert pair["mse"]["delta"] == pytest.approx(8 / 3)
    assert pair["mse"]["ci95_game"] == [0, 4]
    assert pair["mse"]["ci95_week"] == [0, 4]


def test_player_bootstrap_uses_same_id_across_both_seasons():
    players = np.array([1, 2, 1])
    errors = {
        "W2-fixed": np.zeros((3, 3)),
        "candidate": np.array([[1, 0, 1], [0, 0, 0], [-1, 0, -1]], dtype=float),
    }
    result = _summarize(players, errors, errors)
    assert result["player_seasons"] == 3
    assert result["unique_players"] == 2
    pair = result["pairs_vs_W2_fixed"]["candidate"]
    assert pair["offense"]["rmse_delta"] == pytest.approx(np.sqrt(2 / 3))
    assert pair["offense"]["ci95_player"] == [0, 1]
    assert pair["defense"]["ci95_player"] == [0, 0]
