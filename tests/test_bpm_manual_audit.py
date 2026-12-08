"""#339 audit helpers: aggregate statistics and the baseline-B attribution check."""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import bpm_manual_audit as audit  # noqa: E402


def _rows(delta_b: float) -> list[dict[str, float]]:
    rng = np.random.default_rng(0)
    rows = []
    for x in rng.normal(0.0, 8.0, 50):
        ref_b, ref_o = rng.normal(2.0, 3.0), rng.normal(1.0, 2.0)
        shift_b = audit.ADJ_PTS["bpm"] * delta_b * x
        shift_o = audit.ADJ_PTS["obpm"] * delta_b * x
        rows.append(
            {
                "x": float(x),
                "position": 3.0,
                "bref_bpm": ref_b,
                "bil_bpm": ref_b + shift_b,
                "bref_obpm": ref_o,
                "bil_obpm": ref_o + shift_o,
                "bref_dbpm": ref_b - ref_o,
                "bil_dbpm": ref_b - ref_o + shift_b - shift_o,
            }
        )
    return rows


def test_attribution_recovers_one_adjusted_points_shift_from_bpm_and_obpm() -> None:
    rows = _rows(0.05)
    bpm = audit._attribution(rows, "bpm")
    obpm = audit._attribution(rows, "obpm")
    assert bpm["implied_delta_b_bil_minus_bref"] == pytest.approx(0.05, abs=1e-4)
    assert obpm["implied_delta_b_bil_minus_bref"] == pytest.approx(0.05, abs=1e-4)
    assert bpm["r2_uncentered"] == pytest.approx(1.0)
    assert bpm["share_resid_gt_0_3"] == 0.0
    ratio = bpm["slope_through_origin"] / obpm["slope_through_origin"]
    assert ratio == pytest.approx(
        audit.ADJ_PTS["bpm"] / audit.ADJ_PTS["obpm"], rel=5e-3
    )  # slopes rounded to 4 dp


def test_stats_reports_aggregates_only() -> None:
    rows = [{"bil_bpm": b, "bref_bpm": r} for b, r in ((1.0, 1.2), (2.0, 1.5), (3.0, 3.0))]
    out = audit._stats(rows, "bpm")
    assert out == {
        "n": 3,
        "mae": pytest.approx(0.233, abs=1e-3),
        "mean_diff_bil_minus_bref": pytest.approx(0.1, abs=1e-3),
        "max_abs_diff": 0.5,
        "share_abs_diff_gt_0_3": pytest.approx(0.333, abs=1e-3),
        "corr": out["corr"],
    }
    assert set(out) == {"n", "mae", "mean_diff_bil_minus_bref", "max_abs_diff",
                        "share_abs_diff_gt_0_3", "corr"}  # fmt: skip


def test_team_codes_cover_relocations() -> None:
    assert audit.BREF_TEAM_IDS["NOK"] == audit.BREF_TEAM_IDS["NOP"]
    assert audit.BREF_TEAM_IDS["SEA"] == audit.BREF_TEAM_IDS["OKC"]
    assert audit.BREF_TEAM_IDS["CHA"] == audit.BREF_TEAM_IDS["CHO"]
    assert audit.BREF_TEAM_IDS["NJN"] == audit.BREF_TEAM_IDS["BRK"]
