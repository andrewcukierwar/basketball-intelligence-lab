"""#730 calibrations and mapping to the #637 prospective power simulator."""

import runpy
from datetime import date
from pathlib import Path

import pytest

plan = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts/sub13_planning.py"))


def sample(day, y):
    return {
        "day": day,
        "margin": y,
        "forecasts": {
            "candidate": [4.0, 0.6],
            "matched": [5.0, 0.5],
            "ten": [6.0, 0.4],
        },
    }


def test_matched_control_is_base_and_weeks_cross_years():
    data = [
        sample("2024-12-30", 4),
        sample("2025-01-05", -5),
        sample("2025-01-06", 8),
    ]
    t = plan["series"](data)
    assert t.margin.tolist() == [4, -5, 8]
    assert t.pred_a.tolist() == [5] * 3
    assert t.pred_b.tolist() == [6] * 3
    assert t.pred_proxy.tolist() == [4] * 3
    monday = date(2024, 12, 30).toordinal()
    assert t.week_ords.tolist() == [monday, monday, monday + 7]
    assert not t.slice_mask.any()


def test_fixed_interval_and_calibration_cover_the_same_games():
    data = [sample("2024-12-30", 4), sample("2025-01-05", -5)]
    result = plan["calibration"](data, 1.0)
    assert result["candidate"]["coverage_common_sigma"]["0.9"] == 0.5
    assert result["ten"]["coverage_common_sigma"]["0.9"] == 0
    for arm in result.values():
        assert sum(b["n"] for b in arm["bins"]) == 2
        assert [b["observed_home_win_rate"] for b in arm["bins"] if b["n"]] == [0.5]


def test_unknown_decision_cannot_launch_simulation(tmp_path):
    (tmp_path / "decision.json").write_text("{}")
    with pytest.raises(ValueError, match="sealed"):
        plan["run"](tmp_path)
