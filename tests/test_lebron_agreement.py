import json
from pathlib import Path

import numpy as np

from bil.models.lebron.agreement import published_rows, stats


def test_published_rows_skips_incomplete_and_zero_minute_players(tmp_path: Path) -> None:
    players = [
        {"nba_id": 1, "minutes": 1000, "o_lebron": 1.0, "d_lebron": -0.5, "lebron": 0.5},
        {"nba_id": 2, "minutes": 0, "o_lebron": 1.0, "d_lebron": 0.0, "lebron": 1.0},
        {"nba_id": None, "minutes": 900, "o_lebron": 1.0, "d_lebron": 0.0, "lebron": 1.0},
        {"nba_id": 3, "minutes": 800, "o_lebron": "", "d_lebron": 0.0, "lebron": 1.0},
    ]
    (tmp_path / "2022-23.json").write_text(json.dumps({"season": "2022-23", "players": players}))
    (tmp_path / "2022-23.receipt.json").write_text("{}")
    assert published_rows(tmp_path) == [(2022, 1, 1000.0, 1.0, -0.5, 0.5)]


def test_stats_on_a_scaled_copy() -> None:
    ours = np.array([1.0, 2.0, 3.0, 4.0])
    out = stats(ours, 0.5 * ours, np.ones(4))
    assert out["pearson"] == 1.0
    assert out["spearman"] == 1.0
    assert out["pearson_minutes_weighted"] == 1.0
    assert out["slope_published_on_ours"] == 0.5
    assert out["mean_difference"] == 1.25
