"""Synthetic unit tests for #218 daily scorer decision rules and verification guards."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from bil.data.pilot_sources import sha256_file
from bil.features.box import Appearance
from bil.models import impact_daily_score
from bil.models.impact_daily_run import _player_covariates
from bil.models.impact_daily_score import (
    _paired_mean_ci,
    _score_possessions_slice,
    decide,
    verified_daily,
)


def test_paired_mean_ci_is_deterministic_with_seed_218() -> None:
    cand = np.array([1.0, 2.0, 3.0, 4.0, 5.0, 6.0])
    ref = np.array([2.0, 3.0, 4.0, 5.0, 6.0, 7.0])
    clusters = {"game": np.array(["g1", "g1", "g2", "g2", "g3", "g3"])}
    first = _paired_mean_ci(cand, ref, clusters)
    second = _paired_mean_ci(cand, ref, clusters)
    assert first == second
    assert first["delta"] == pytest.approx(-1.0)
    assert first["ci95_game"] == [-1.0, -1.0]


def test_score_possessions_slice_reports_exact_deltas() -> None:
    y = np.array([100.0, 110.0, 95.0, 105.0])
    pred = np.column_stack(
        [
            np.array([102.0, 108.0, 97.0, 103.0]),  # err = 2 -> MSE = 4
            np.array([101.0, 109.0, 96.0, 104.0]),  # err = 1 -> MSE = 1
            np.array([102.0, 108.0, 97.0, 103.0]),  # identical to incumbent
        ]
    )
    gids = np.array(["g1", "g1", "g2", "g2"])
    gdates = np.array(
        ["2024-01-01", "2024-01-01", "2024-01-08", "2024-01-08"], dtype="datetime64[D]"
    )
    res = _score_possessions_slice(y, pred, gids, gdates)
    assert res["possessions"] == 4
    assert res["games"] == 2
    assert res["arms"]["incumbent"]["mse"] == pytest.approx(4.0)
    assert res["arms"]["shrinkage"]["mse"] == pytest.approx(1.0)
    assert res["pairs"]["shrinkage_minus_incumbent"]["mse"]["delta"] == pytest.approx(-3.0)
    assert res["pairs"]["cold_minus_incumbent"]["mse"]["delta"] == pytest.approx(0.0)


def test_decide_enforces_thresholds_support_floor_and_harm_guardrail() -> None:
    poss_regular = {
        "games": 2400,
        "pairs": {
            "shrinkage_minus_incumbent": {
                "mse": {"delta": -0.40, "ci95_game": [-0.60, -0.20], "ci95_week": [-0.65, -0.15]}
            },
            "cold_minus_incumbent": {
                "mse": {"delta": -0.05, "ci95_game": [-0.10, 0.01], "ci95_week": [-0.12, 0.02]}
            },
        },
    }
    poss_seasons = {
        "2023": {
            "games": 1200,
            "pairs": {
                "shrinkage_minus_incumbent": {"mse": {"delta": -0.35}},
                "cold_minus_incumbent": {"mse": {"delta": -0.04}},
            },
        },
        "2024": {
            "games": 1200,
            "pairs": {
                "shrinkage_minus_incumbent": {"mse": {"delta": -0.45}},
                "cold_minus_incumbent": {"mse": {"delta": -0.06}},
            },
        },
    }
    cold_pooled = {
        "possessions": 500,
        "games": 180,
        "pairs": {
            "cold_minus_incumbent": {
                "mse": {"delta": -0.50, "ci95_game": [-0.80, -0.20], "ci95_week": [-0.85, -0.15]}
            }
        },
    }
    # 2024 has only 80 treated games (< 100 floor) -> cold must retain incumbent
    cold_seasons = {
        "2023": {
            "possessions": 300,
            "games": 100,
            "pairs": {"cold_minus_incumbent": {"mse": {"delta": -0.40}}},
        },
        "2024": {
            "possessions": 200,
            "games": 80,
            "pairs": {"cold_minus_incumbent": {"mse": {"delta": -0.60}}},
        },
    }
    games_regular = {
        "pairs": {
            "shrinkage_minus_incumbent": {
                "margin_rmse": {"delta": -0.002, "ci95_week": [-0.005, 0.002]},
                "log_loss": {"delta": -0.0001, "ci95_week": [-0.0003, 0.0001]},
            },
            "cold_minus_incumbent": {
                "margin_rmse": {"delta": 0.0, "ci95_week": [0.0, 0.0]},
                "log_loss": {"delta": 0.0, "ci95_week": [0.0, 0.0]},
            },
        }
    }
    out = decide(poss_regular, poss_seasons, cold_pooled, cold_seasons, games_regular)
    assert out["shrinkage"]["verdict"] == "advance_to_226"
    assert out["cold"]["verdict"] == "retain_incumbent"
    assert out["cold"]["support_ok"] is False

    # Material harm guardrail on margin RMSE week CI lower bound > +0.01 blocks advancement
    harmed_games = {
        "pairs": {
            "shrinkage_minus_incumbent": {
                "margin_rmse": {"delta": 0.02, "ci95_week": [0.011, 0.03]},
                "log_loss": {"delta": 0.0, "ci95_week": [-0.0001, 0.0001]},
            },
            "cold_minus_incumbent": games_regular["pairs"]["cold_minus_incumbent"],
        }
    }
    harmed = decide(poss_regular, poss_seasons, cold_pooled, cold_seasons, harmed_games)
    assert harmed["shrinkage"]["verdict"] == "retain_incumbent"
    assert harmed["shrinkage"]["material_harm"]["flagged"] is True


def test_verified_daily_refuses_tampered_index_protocol(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        impact_daily_score,
        "verify_protocol",
        lambda *_args, **_kwargs: {
            "head_commit": "0" * 40,
            "sha256": impact_daily_score.PROTOCOL_PIN,
        },
    )
    index_path = tmp_path / "index.json"
    index_path.write_text(
        json.dumps(
            {
                "protocol": {"head_commit": "wrong"},
                "daily_reference_sha256": "bad",
                "registration_sha256": "bad",
                "arms": ["incumbent", "shrinkage", "cold"],
                "seasons": {"2023": [], "2024": []},
            }
        ),
        encoding="utf-8",
    )
    pin = sha256_file(index_path)
    with pytest.raises(ValueError, match="differs from the registered #218 protocol"):
        verified_daily(tmp_path, tmp_path, pin, "0" * 40, tmp_path)


def test_player_covariates_refuse_same_day_and_future_appearances() -> None:
    from datetime import date

    def _app(game_id: str, game_date: date) -> Appearance:
        return Appearance(
            game_id=game_id,
            player_id="101",
            team_id="1",
            opp_team_id="2",
            season_type="regular",
            game_date=game_date,
            minutes_ms=20 * 60_000,
            fgm=4,
            fga=8,
            fg3m=1,
            fg3a=3,
            ftm=2,
            fta=2,
            pts=11,
            oreb=1,
            dreb=3,
            ast=2,
            tov=1,
            stl=1,
            blk=0,
            pf=2,
        )

    same_day = _app("g1", date(2023, 10, 24))
    future = _app("g2", date(2023, 10, 25))
    with pytest.raises(ValueError, match="strictly earlier"):
        _player_covariates([101], {}, date(2023, 10, 24), (), (same_day,))
    with pytest.raises(ValueError, match="strictly earlier"):
        _player_covariates([101], {}, date(2023, 10, 24), (), (future,))
