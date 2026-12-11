"""Synthetic tests for the era-bridge validation script (#507). No private data."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import numpy as np
import pytest

_spec = importlib.util.spec_from_file_location(
    "historical_bridge_validate",
    Path(__file__).parents[1] / "scripts" / "historical_bridge_validate.py",
)
assert _spec is not None and _spec.loader is not None
bridge = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bridge)


def test_side_metrics_weighted_exact_case() -> None:
    # x = head, y = ref, weights: mean diff = (1*(2-1) + 3*(4-1))/4 = 2.5
    m = bridge.side_metrics(
        np.array([2.0, 4.0]),
        np.array([1.0, 1.0]),
        np.array([1.0, 3.0]),
        np.array([10, 20]),
    )
    assert m["weighted_mean_diff_head_minus_ref"] == pytest.approx(2.5)
    assert m["weighted_mean_head"] == pytest.approx(3.5)
    assert m["weighted_mean_ref"] == pytest.approx(1.0)
    # head weighted var: (1*(2-3.5)^2 + 3*(4-3.5)^2)/4 = 0.75; ref var = 0 -> sd ratio nan-safe
    assert m["weighted_sd_head"] == pytest.approx(np.sqrt(0.75))
    assert m["rmse_head_vs_ref_unweighted"] == pytest.approx(np.sqrt(5.0))
    assert m["rmse_zero_vs_ref_unweighted"] == pytest.approx(1.0)


def test_side_metrics_perfect_agreement() -> None:
    x = np.array([-2.0, 0.0, 2.0, 4.0])
    m = bridge.side_metrics(x, x.copy(), np.ones(4), np.array([1, 2, 3, 4]), bootstrap=True)
    assert m["weighted_mean_diff_head_minus_ref"] == 0.0
    assert m["weighted_sd_ratio_head_over_ref"] == pytest.approx(1.0)
    assert m["weighted_pearson_r"] == pytest.approx(1.0)
    assert m["ols_slope_head_on_ref"] == pytest.approx(1.0)
    assert m["rmse_head_vs_ref_unweighted"] == 0.0
    boot = m["bootstrap_player_cluster"]
    assert boot["weighted_sd_ratio_ci95"][0] <= 1.0 <= boot["weighted_sd_ratio_ci95"][1]


def test_bootstrap_is_deterministic_and_clustered() -> None:
    rng = np.random.default_rng(7)
    players = np.repeat(np.arange(30), 4)
    x = rng.normal(size=120) + np.repeat(rng.normal(size=30), 4)
    y = x + rng.normal(scale=0.1, size=120)
    w = np.ones(120)
    first = bridge._bootstrap_statistics(players, w, x, y, draws=200, seed=2023)
    second = bridge._bootstrap_statistics(players, w, x, y, draws=200, seed=2023)
    assert first["weighted_mean_diff"] == second["weighted_mean_diff"]
    assert first["weighted_sd_ratio"]["ci95"][0] < first["weighted_sd_ratio"]["ci95"][1]


def test_band_table_deciles_and_coverage() -> None:
    diff = np.array([0.0] * 50 + [3.0] * 50)
    exposure = np.arange(100, dtype=float)
    table = bridge.band_table(diff, exposure)
    assert [c["n"] for c in table["cells"]] == [10] * 10
    # First five deciles are exact (band 0, covered); last five miss by 3 (band >0 covers? |3| <= 1.96*3 yes)
    assert table["coverage_pm196_pooled"] == pytest.approx(1.0)
    assert table["cells"][0]["rmse_band"] == 0.0
    assert table["cells"][-1]["rmse_band"] == pytest.approx(3.0)


def test_band_table_zero_diff_coverage_is_one() -> None:
    table = bridge.band_table(np.zeros(20), np.arange(20, dtype=float))
    assert table["rmse_pooled"] == 0.0
    assert table["coverage_pm196_pooled"] == 1.0


def test_decile_assignment_clips_to_range() -> None:
    idx, edges = bridge.decile_assignment(np.arange(100, dtype=float))
    assert idx.min() == 0 and idx.max() == 9
    assert len(edges) == 11


def test_bridge_comparison_pooled_and_per_season() -> None:
    players = np.array([1, 1, 2, 2])
    seasons = np.array([2004, 2004, 2005, 2005])
    head = {s: np.array([1.0, 3.0, 2.0, 4.0]) for s in bridge.SIDES}
    ref = {s: np.array([1.0, 1.0, 2.0, 2.0]) for s in bridge.SIDES}
    weights = {s: np.ones(4) for s in bridge.SIDES}
    comp = bridge.bridge_comparison(head, ref, weights, players, seasons, bootstrap_pooled=False)
    assert comp["n_player_seasons"] == 4
    assert comp["n_unique_players"] == 2
    assert set(comp["per_season"]) == {"2004-05", "2005-06"}
    # pooled mean diff = mean([0,2,0,2]) = 1
    assert comp["pooled"]["offense"]["weighted_mean_diff_head_minus_ref"] == pytest.approx(1.0)


def test_threshold_assessment_gates() -> None:
    sides = {
        side: {
            "weighted_mean_diff_head_minus_ref": 0.1,
            "weighted_sd_ratio_head_over_ref": 0.55,
            "weighted_pearson_r": 0.9,
            "rmse_head_vs_ref_unweighted": 1.0,
            "rmse_zero_vs_ref_unweighted": 2.0,
        }
        for side in bridge.SIDES
    }
    result = bridge.threshold_assessment(sides)
    assert result["defense"]["all_three_stated_thresholds_pass"] is False
    assert result["offense"]["sd_ratio_in_[0.85,1.18]"]["pass"] is False


def test_k0_contrasts_identical_errors_give_zero_delta() -> None:
    errors = {
        "box": np.array([[1.0, 2.0, 3.0], [-1.0, 0.5, -0.5]]),
        "shrunk": np.array([[1.0, 2.0, 3.0], [-1.0, 0.5, -0.5]]),
    }
    out = bridge._k0_contrasts(errors, np.array([10, 20]))
    assert out["minus_box"]["shrunk"][1]["delta"] == 0.0
    assert out["minus_box"]["shrunk"][1]["interval"] == [0.0, 0.0]
    assert out["rmse"]["box"] == pytest.approx([1.0, np.sqrt(2.125), np.sqrt(4.625)])


def test_band_ratio_pooled_and_cells() -> None:
    num = {
        s: {
            "rmse_pooled": 2.0,
            "cells": [{"decile": 0, "exposure_max": 1500.0, "rmse_band": 1.0}],
        }
        for s in bridge.SIDES
    }
    den = {
        s: {
            "rmse_pooled": 4.0,
            "cells": [{"decile": 0, "exposure_max": 500.0, "rmse_band": 0.5}],
        }
        for s in bridge.SIDES
    }
    ratio = bridge._band_ratio(num, den)
    assert ratio["defense"]["pooled_ratio"] == pytest.approx(0.5)
    assert ratio["defense"]["cells"][0]["ratio"] == pytest.approx(2.0)


def test_joined_arrays_primary_cohort_filter() -> None:
    bpm = {
        (2004, 1): {"poss": 500.0, "offense": 1.0, "defense": 1.0, "total": 2.0},
        (2004, 2): {"poss": 1500.0, "offense": 2.0, "defense": 2.0, "total": 4.0},
        (2004, 3): {"poss": 2000.0, "offense": None, "defense": 1.0, "total": 1.0},
    }
    ref = {
        (2004, 1): {
            "offense": 0.0,
            "defense": 0.0,
            "total": 0.0,
            "poss_off": 400.0,
            "poss_def": 400.0,
        },
        (2004, 2): {
            "offense": 1.0,
            "defense": 1.0,
            "total": 2.0,
            "poss_off": 1400.0,
            "poss_def": 1400.0,
        },
        (2004, 3): {"offense": 0.0, "defense": 0.0, "total": 0.0, "poss_off": 1.0, "poss_def": 1.0},
    }
    joined = bridge.joined_arrays(bpm, ref, [2004])
    assert joined["n_sensitivity"] == 2  # player 3 excluded (null offense)
    assert joined["players"].tolist() == [2]  # player 1 below the 1,000-possession floor
    assert joined["head"]["offense"].tolist() == [2.0]


def test_w2_fold_errors_eligibility_and_cold_fallback(tmp_path: Path) -> None:
    from bil.models.spm_build import Label

    bundle = tmp_path / "processed" / "tracking_spm" / "issue-249-shrinkage-v2" / "contiguous-2019"
    bundle.mkdir(parents=True)
    players = np.array([10, 20], dtype=np.int64)
    np.savez_compressed(
        bundle / "opening.npz",
        players=players,
        box=np.array([[1.0, 2.0], [3.0, 4.0]]),
        unshrunk=np.array([[1.5, 2.5], [3.5, 4.5]]),
        shrunk=np.array([[1.2, 2.2], [3.2, 4.2]]),
        minutes=np.array([500.0, 600.0]),
        cold=np.array([0.0, 0.0]),
    )
    labels = {
        (2019, 10): Label((1.0, 2.0), (300.0, 300.0), False),  # eligible, in opening
        (2019, 20): Label((0.0, 0.0), (100.0, 300.0), False),  # ineligible: min exposure < 250
        (2019, 30): Label((0.0, 0.0), (300.0, 300.0), False),  # eligible, cold fallback
    }
    manifest = bridge.InputManifest(tmp_path)
    fold = bridge.w2_fold_errors(tmp_path, manifest, labels, 2019)
    assert fold["players"].tolist() == [10, 30]
    # Player 10 scored against its opening prior; player 30 against the cold fallback (0).
    assert fold["priors"]["box"].tolist() == [[1.0, 2.0], [0.0, 0.0]]
    assert fold["errors"]["box"][0].tolist() == [0.0, 0.0, 0.0]
    assert fold["errors"]["box"][1].tolist() == [0.0, 0.0, 0.0]


def test_band_table_loso_coverage_detects_season_scale_shift() -> None:
    # Season 0 residuals are tiny, season 1 residuals are 30x larger, exposures interleaved
    # so in-sample decile bands mix both seasons and trivially "cover" everything, while
    # leave-one-season-out bands (fit on one season, evaluated on the other) expose it.
    diff = np.array([0.1, -3.0] * 25 + [-0.1, 3.0] * 25)
    exposure = np.arange(100, dtype=float)
    seasons = np.array([0, 1] * 50)
    table = bridge.band_table(diff, exposure, seasons)
    assert table["coverage_pm196_pooled_in_sample"] == pytest.approx(1.0)
    # Held-out season 1: band fit on season 0 (~0.1) covers none of its +-3 residuals.
    # Held-out season 0: band fit on season 1 (~3) covers all of its +-0.1 residuals.
    assert table["coverage_pm196_pooled_loso"] == pytest.approx(0.5)


def test_band_table_without_seasons_has_no_loso() -> None:
    table = bridge.band_table(np.array([0.0, 1.0]), np.array([10.0, 20.0]))
    assert table["coverage_pm196_pooled_loso"] is None
    assert table["coverage_pm196_pooled"] == table["coverage_pm196_pooled_in_sample"]


def test_common_target_arrays_cohort_and_target() -> None:
    from bil.models.spm_build import Label

    bpm = {
        (2005, 1): {"poss": 1500.0, "offense": 2.0, "defense": 2.0, "total": 4.0},
        (2005, 2): {"poss": 500.0, "offense": 9.0, "defense": 9.0, "total": 18.0},
        (2005, 3): {"poss": 2000.0, "offense": 1.0, "defense": 1.0, "total": 2.0},
    }
    ref = {
        (2005, 1): {"offense": 1.0, "defense": 1.0, "total": 2.0},
        (2005, 2): {"offense": 0.0, "defense": 0.0, "total": 0.0},
        (2005, 3): {"offense": 0.0, "defense": 0.0, "total": 0.0},
    }
    labels = {
        (2005, 1): Label((1.5, 0.5), (800.0, 900.0), False),
        (2005, 2): Label((0.0, 0.0), (800.0, 800.0), False),  # BPM poss < 1000: excluded
        (2005, 3): Label((0.0, 0.0), (100.0, 900.0), False),  # K0 ineligible: excluded
    }
    ct = bridge.common_target_arrays(bpm, ref, labels)
    assert ct["players"].tolist() == [1]
    assert ct["box"]["offense"].tolist() == [2.0]
    assert ct["pbp"]["offense"].tolist() == [1.0]
    assert ct["target"]["total"].tolist() == [2.0]
    assert ct["exposures"]["total"].tolist() == [800.0]
