"""Unit tests for #166 2025-26 silver daily on-court EI replay helpers."""

from __future__ import annotations

from datetime import date

import numpy as np

from bil.models.ei_2025_silver_replay import SILVER_2025_PIN, _score_subset
from bil.models.team_outcomes import Game


def test_silver_2025_pin_metadata() -> None:
    assert SILVER_2025_PIN.label == "2025-26"
    assert SILVER_2025_PIN.pilot_build == "issue-166-silver-v1"
    assert SILVER_2025_PIN.row_set == "issue-166-silver-v1-rows"
    assert len(SILVER_2025_PIN.pilot_manifest_sha256) == 64
    assert len(SILVER_2025_PIN.row_manifest_sha256) == 64


def test_score_subset_computes_arms_and_contrasts() -> None:
    games = [
        Game(
            game_id=f"002250000{i}",
            season=2025,
            playoff=False,
            day=date(2025, 11, 1 + i),
            home="BOS",
            away="LAL",
            teams=("BOS", "LAL"),
            margin=float(5 if i % 2 == 0 else -4),
        )
        for i in range(6)
    ]
    n = len(games)
    preds = {
        "ei_daily_on_court": (np.array([4.0, -3.0, 4.0, -3.0, 4.0, -3.0]), np.full(n, 0.6)),
        "ei_daily_box": (np.array([2.0, -1.0, 2.0, -1.0, 2.0, -1.0]), np.full(n, 0.55)),
        "ei_stale_opening": (np.zeros(n), np.full(n, 0.5)),
        "team_daily": (np.array([3.5, -2.5, 3.5, -2.5, 3.5, -2.5]), np.full(n, 0.58)),
        "hca": (np.full(n, 2.0), np.full(n, 0.55)),
    }
    mask = np.ones(n, dtype=bool)
    out = _score_subset(games, preds, mask)
    assert out["games"] == 6
    assert (
        out["arms"]["ei_daily_on_court"]["margin_rmse"] < out["arms"]["ei_daily_box"]["margin_rmse"]
    )
    assert out["contrasts"]["daily_on_court_vs_daily_box"]["rmse_delta"] < 0
