"""#729 decision thresholds, score identity, control margins and power calculations."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import numpy as np
import pytest

from bil.evaluation.sub13_baseline import Forecast
from bil.evaluation.sub13_comparison import absolute, compare, hurdles, precision
from bil.evaluation.sub13_stress import read_decision
from bil.models.m12_direct_margin_v2 import GameExampleV2
from bil.models.sub13_minutes import Workload

DOCS = Path(__file__).resolve().parents[1] / "docs/research"


def test_freeze_rejects_superseded_result_and_changed_code():
    current = DOCS / "sub13-development-a1.json"
    manifest = json.loads(current.read_bytes())["manifest"]
    assert read_decision(current, {**manifest, "commit": "new"})["workload"] == "return"
    with pytest.raises(ValueError, match="freeze mismatch"):
        read_decision(DOCS / "sub13-development.json", manifest)
    with pytest.raises(ValueError, match="changed"):
        read_decision(current, {**manifest, "sources": {}})


def test_week_bootstrap_target_is_unrounded_and_reproducible():
    weeks = np.repeat([0, 7], 3)
    y = np.zeros(6)
    assert not absolute(y, np.full(6, 13.0), weeks)["point_below_13"]
    result = absolute(y, np.array([12.0] * 3 + [13.99] * 3), weeks)
    assert result["week_ci95"] == pytest.approx([12.0, 13.99])
    near = absolute(y, np.array([12.9] * 3 + [13.01] * 3), weeks)
    assert near["point_below_13"] and not near["upper_below_13"]
    assert absolute(y, np.full(6, 12.99999), weeks)["upper_below_13"]
    with pytest.raises(ValueError, match="cluster"):
        absolute(y, y, np.zeros(6))


def test_precision_groups_entire_weeks_and_retains_threshold():
    y = np.array([0.0] * 6)
    pred = np.array([8.0, 10.0, 8.0, 10.0, 8.0, 10.0])
    ctrl = pred + 8.0
    # Identical distributions inside each week yield no resolvable between-week spread.
    p = precision(y, pred, ctrl, np.repeat([0, 7, 14], 2))
    assert p["paired_se"] == pytest.approx(0.0)
    p = precision(y, pred, ctrl, np.tile([0, 7], 3))
    assert p["paired_se"] > 0.0
    assert p["paired_n80_by_true_gain"]["0.15"] is None
    assert p["absolute_n80_by_true_rmse"]["12.9"] > p["absolute_n80_by_true_rmse"]["12.8"]
    with pytest.raises(ValueError):
        precision(y, y, pred, np.tile([0, 7], 3))


def test_superiority_is_required_against_each_control():
    ctrl = {"margin_rmse": 14.0, "win_log_loss": 0.6}
    candidate = {
        "margin_rmse": 14.0 - 0.14,
        "win_log_loss": 0.601,
        "bias_pred_minus_actual": 1.0,
        "win_bias": -0.02,
    }
    assert all(hurdles(candidate, ctrl, -0.0001, 0.95).values())
    matched = {**ctrl, "margin_rmse": 13.9}
    assert not hurdles(candidate, matched, -0.01, 0.95)["relative_gain"]
    assert not hurdles(candidate, ctrl, 0, 0.95)["paired_week_interval"]
    assert not hurdles(candidate, ctrl, -0.1, 0.94999)["support"]
    for key, value in (
        ("win_log_loss", 0.6011),
        ("bias_pred_minus_actual", -1.01),
        ("win_bias", 0.021),
    ):
        assert not all(hurdles({**candidate, key: value}, ctrl, -0.1, 0.99).values())


def test_decision_requires_development_and_each_control_in_each_cohort(monkeypatch):
    monkeypatch.setattr("bil.evaluation.sub13_comparison.DRAWS", 64)
    rows = [
        GameExampleV2(
            year * 10 + j,
            f"{year}{j}",
            year,
            date(year, 11, 1 + 7 * j),
            "H",
            "A",
            False,
            (-1.0) ** j * (5 + j),
            0,
            0,
            100,
        )
        for year in (2023, 2024, 2025)
        for j in range(4)
    ]
    side = Workload({}, "reported", 0.0, 0.0, 0)
    panel = {g.game_id: (side, side) for g in rows}
    forecasts = {
        key: {g.game_id: Forecast(g.margin * multiplier, 0.5) for g in rows}
        for key, multiplier in (("candidate", 0.5), ("b", 0), ("ten", 0), ("matched", 0))
    }
    assert compare(rows, forecasts, panel, eligible=True)["decision"] == "offline_advance"
    assert compare(rows, forecasts, panel, eligible=False)["decision"] == "retain"
    for cohort in ({2023, 2024}, {2025}):
        for arm in ("ten", "matched"):
            tied = {k: dict(v) for k, v in forecasts.items()}
            for g in rows:
                if g.season in cohort:
                    tied[arm][g.game_id] = forecasts["candidate"][g.game_id]
            assert compare(rows, tied, panel, eligible=True)["decision"] == "retain"
    with pytest.raises(ValueError, match="coverage"):
        compare(rows, forecasts, {}, eligible=True)
    forecasts["ten"].pop(rows[0].game_id)
    with pytest.raises(ValueError, match="keys"):
        compare(rows, forecasts, panel, eligible=True)
