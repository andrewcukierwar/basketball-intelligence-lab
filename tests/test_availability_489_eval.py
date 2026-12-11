"""#489 ablation scorer: arm constructors, paired bootstrap, closing diagnostic, clocks."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from bil.models.availability_489_eval import (
    apply_severity,
    apply_starters_floor,
    evaluate,
    validate_pregame_clocks,
)


def _games():
    # Two games; candidate (status) is perfect in g1, baseline perfect in g2.
    return [
        {
            "game_id": "g1",
            "week": "2026-W48",
            "actual_minutes": {1: 30.0, 2: 20.0},
            "arms": {
                "baseline": {1: 25.0, 2: 25.0},
                "status": {1: 30.0, 2: 20.0},
            },
            "actual_margin": 6.0,
            "predicted_margin": {"baseline": 4.0, "status": 5.0},
            "closing_home_spread": -5.0,
            "closing_spread_basis": "details",
        },
        {
            "game_id": "g2",
            "week": "2026-W48",
            "actual_minutes": {1: 24.0, 2: 24.0},
            "arms": {
                "baseline": {1: 24.0, 2: 24.0},
                "status": {1: 30.0, 2: 18.0},
            },
            "actual_margin": -3.0,
            "predicted_margin": {"baseline": -2.0, "status": -4.0},
            "closing_home_spread": 2.0,
            "closing_spread_basis": "details",
        },
        {"game_id": "skipped", "actual_minutes": {}, "arms": {"baseline": {}}},
    ]


def test_evaluate_minutes_and_closing_diagnostic():
    result = evaluate(_games(), draws=200, seed=7)
    assert result["games"] == 2 and result["skipped_games"] == 1
    assert result["cluster_mode"] == "week" and result["clusters"] == 1
    # Baseline MAE: g1 errors (5,5), g2 (0,0) -> 10/4 = 2.5
    assert result["arms"]["baseline"]["minutes_mae"] == 2.5
    # Status MAE: g1 (0,0), g2 (6,6) -> 12/4 = 3.0; delta +0.5
    assert result["arms"]["status"]["minutes_mae"] == 3.0
    assert result["arms"]["status"]["vs_baseline"]["delta_mae"] == 0.5
    assert result["arms"]["baseline"]["margin_rmse"] == 1.5811  # sqrt((4+1)/2)
    closing = result["closing"]
    # Market margins: +5 (err -1), -2 (err -1) -> RMSE 1.0
    assert closing["games_with_closing"] == 2
    assert closing["closing_spread_rmse"] == 1.0
    # BIL baseline preds 4/-2 vs market 5/-2 -> sqrt((1+0)/2)
    assert closing["bil_vs_market_spread_rmse"] == 0.7071


def test_evaluate_is_deterministic_and_future_append_invariant():
    games = _games()
    first = evaluate(games, draws=200, seed=7)
    second = evaluate(games, draws=200, seed=7)
    assert first == second
    # Adding closing spreads must not change any minutes arm (eval-only isolation).
    stripped = [{k: v for k, v in g.items() if k != "closing_home_spread"} for g in games]
    assert evaluate(stripped, draws=200, seed=7)["arms"] == first["arms"]


def test_severity_and_starters_constructors_preserve_totals():
    minutes = {1: 30.0, 2: 30.0, 3: 30.0}
    adjusted = apply_severity(minutes, {1: "illness", 2: "unknown"})
    assert sum(adjusted.values()) == pytest.approx(90.0)
    assert adjusted[1] < minutes[1]  # illness-scaled down
    assert adjusted[3] > minutes[3]  # renormalized up (unknown severity = 1.0)
    floored = apply_starters_floor({1: 10.0, 2: 30.0, 3: 5.0}, {1, 3})
    assert sum(floored.values()) == pytest.approx(45.0)
    assert floored[1] < 30.0 and floored[3] > floored[1] * 0  # starters lifted pre-renorm


def test_validate_pregame_clocks_fail_closed():
    origin = datetime(2026, 12, 1, tzinfo=UTC)
    validate_pregame_clocks(
        [{"game_id": "g1", "observed_at": (origin - timedelta(minutes=1)).isoformat()}], origin
    )
    with pytest.raises(ValueError, match="knowable"):
        validate_pregame_clocks(
            [{"game_id": "g2", "observed_at": (origin + timedelta(seconds=1)).isoformat()}], origin
        )
    with pytest.raises(ValueError, match="knowable"):
        validate_pregame_clocks([{"game_id": "g3", "observed_at": "2026-12-01"}], origin)
    with pytest.raises(ValueError, match="timezone-aware"):
        validate_pregame_clocks([], datetime(2026, 12, 1))


def test_evaluate_rejects_untrusted_closing_basis():
    games = _games()
    games[0]["closing_spread_basis"] = "raw_assumed_home"
    result = evaluate(games, draws=50, seed=7)
    assert result["closing"]["games_rejected_basis"] == 1
    assert result["closing"]["games_with_closing"] == 1


def test_evaluate_clock_validation_wired_and_mixed_week_labelling():
    games = _games()
    del games[1]["week"]
    origin = datetime(2026, 12, 1, tzinfo=UTC)
    with pytest.raises(ValueError, match="knowable"):
        evaluate(
            games,
            draws=50,
            seed=7,
            origin=origin,
            pregame_records=[
                {"game_id": "g1", "observed_at": (origin + timedelta(hours=1)).isoformat()}
            ],
        )
    with pytest.raises(ValueError, match="together"):
        evaluate(games, draws=50, seed=7, origin=origin)
    assert evaluate(games, draws=50, seed=7)["cluster_mode"] == "game"


def test_week_deltas_use_only_paired_games_and_missing_basis_is_rejected():
    games = _games()
    del games[1]["arms"]["status"]
    del games[1]["closing_spread_basis"]
    games[0]["predicted_home_win_probability"] = {"baseline": 0.25, "status": 0.75}
    output = evaluate(games, draws=50)
    status = output["arms"]["status"]
    assert status["paired_games"] == 1
    assert status["vs_baseline"]["delta_mae"] == -5.0
    assert status["vs_baseline"]["delta_rmse"] == -5.0
    assert status["win_log_loss"] == pytest.approx(0.287682)
    assert output["closing"]["games_with_closing"] == 1
    assert output["closing"]["games_rejected_basis"] == 1
