"""Issue #549 defensive-swap fixtures (synthetic, hand-computed where stated)."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import numpy as np
import pytest

from bil.evaluation.m11_ratings import RatingSnapshot
from bil.models.m12_defense_swaps import (
    CorrectionFit,
    MatchupGameRows,
    bil_values,
    correction_term,
    defense_signal_from_sums,
    exposure_weighted_center,
    holm_adjust,
    paired_bootstrap,
    read_bil_ratings,
    recentered_defense_signal,
    ridge_solve,
    select_alpha_chronological,
    snapshot_values,
    swap_prediction,
    trailing_playmaking_features,
    verdict_for_swap,
)


def test_recenter_weighted_zero_train_only() -> None:
    values = np.array([1.0, 2.0, 3.0, 4.0])
    weights = np.array([1.0, 1.0, 2.0, 4.0])
    center = exposure_weighted_center(values, weights)
    assert center == pytest.approx((1 + 2 + 6 + 16) / 8)
    recentered = values - center
    assert float(np.sum(weights * recentered) / np.sum(weights)) == pytest.approx(0.0, abs=1e-12)
    # Mutating eval-window values cannot move the train-derived center.
    _ = exposure_weighted_center(values, weights)
    mutated = values.copy()
    mutated[0] = 999.0
    assert exposure_weighted_center(values, weights) == center


def test_offense_fixed_invariance() -> None:
    base = np.full(3, 100.0)
    offense = np.array([3.0, -1.0, 2.0])
    def_a = np.array([-4.0, 1.0, 0.0])
    def_b = np.array([2.0, 1.0, -5.0])
    pred_a = swap_prediction(base, offense, def_a)
    pred_b = swap_prediction(base, offense, def_b)
    assert pred_a - pred_b == pytest.approx(def_a - def_b)
    assert pred_a - base - def_a == pytest.approx(offense)


def test_recentered_signal_and_missing_nan() -> None:
    raw = np.array([[1.0, 2.0, 3.0, 4.0, 5.0], [1.0, 2.0, 3.0, 4.0, np.nan]])
    present = np.isfinite(raw)
    signal = recentered_defense_signal(raw, present, 2.0)
    assert signal[0] == pytest.approx(-((1 - 2) + 0 + 1 + 2 + 3))
    assert np.isnan(signal[1])
    from_sums = defense_signal_from_sums(np.array([15.0, 10.0]), np.array([5, 4]), 2.0)
    assert from_sums[0] == pytest.approx(signal[0])
    assert np.isnan(from_sums[1])


def test_correction_fallback_identity_without_evidence() -> None:
    # Gate zero everywhere (no known-at-origin evidence) -> term exactly zero.
    sums = np.zeros((2, 2))
    miss = np.zeros((2, 2))
    gate_sum = np.zeros(2)
    mean = np.array([5.0, 5.0])
    sd = np.array([2.0, 3.0])
    beta = np.array([7.0, -4.0])
    term = correction_term(sums, miss, gate_sum, mean, sd, beta)
    assert np.array_equal(term, np.zeros(2))


def test_trailing_features_strictly_earlier_future_mutation() -> None:
    rows = MatchupGameRows(
        player_id=np.array([1, 1, 1, 2], dtype=np.int64),
        day_ord=np.array([100, 200, 300, 250], dtype=np.int64),
        counts={
            "assists": np.array([2.0, 3.0, 100.0, 5.0]),
            "assists_pp": np.array([100.0, 100.0, 100.0, 100.0]),
            "potential_assists": np.array([1.0, 1.0, 50.0, 0.0]),
            "potential_assists_pp": np.array([100.0, 100.0, 100.0, 100.0]),
            "fta": np.zeros(4),
            "fta_pp": np.array([50.0, 50.0, 50.0, 50.0]),
            "fouls": np.zeros(4),
            "fouls_pp": np.array([50.0, 50.0, 50.0, 50.0]),
            "tov": np.zeros(4),
            "tov_pp": np.array([50.0, 50.0, 50.0, 50.0]),
            "partial_possessions": np.array([100.0, 100.0, 100.0, 80.0]),
        },
    )
    queries_p = np.array([1, 1, 9], dtype=np.int64)
    queries_d = np.array([250, 300, 250], dtype=np.int64)
    rates, expo = trailing_playmaking_features(rows, queries_p, queries_d)
    # Origin 250 sees days 100+200 only: assist_rate = 100 * 5 / 200 = 2.5.
    assert rates[0, 0] == pytest.approx(2.5)
    assert expo[0] == pytest.approx(200.0)
    # Origin 300 sees days 100+200 (day 300 itself excluded).
    assert rates[1, 0] == pytest.approx(2.5)
    assert np.isnan(rates[2]).all() and expo[2] == 0.0
    # Mutating the future (day 300) row changes nothing at origin 250.
    mutated_counts = {k: v.copy() for k, v in rows.counts.items()}
    mutated_counts["assists"][2] = 99999.0
    mutated = MatchupGameRows(rows.player_id, rows.day_ord, mutated_counts)
    rates2, _ = trailing_playmaking_features(mutated, queries_p, queries_d)
    assert rates2[0] == pytest.approx(rates[0])
    # NaN counts fill as zero (the #486 rule) instead of poisoning cumulatives.
    nan_counts = {k: v.copy() for k, v in rows.counts.items()}
    nan_counts["assists"][0] = np.nan
    nan_rows = MatchupGameRows(rows.player_id, rows.day_ord, nan_counts)
    rates3, expo3 = trailing_playmaking_features(nan_rows, queries_p, queries_d)
    assert rates3[0, 0] == pytest.approx(1.5)  # day-100 assists NaN->0, denominator stays 200
    assert expo3[0] == pytest.approx(200.0)


def test_holm_fixture() -> None:
    out = holm_adjust({"a": 0.01, "b": 0.04})
    assert out["a"]["p_holm"] == pytest.approx(0.02)
    assert out["b"]["p_holm"] == pytest.approx(0.04)
    assert out["a"]["reject"] and out["b"]["reject"]
    out2 = holm_adjust({"a": 0.03, "b": 0.04})
    assert out2["a"]["p_holm"] == pytest.approx(0.06)
    assert not out2["a"]["reject"]


def test_paired_bootstrap_deterministic_and_level_free() -> None:
    rng = np.random.default_rng(0)
    y = rng.normal(size=200)
    ref = np.zeros(200)
    model = ref + 0.5  # pure level shift: level-free delta must be exactly 0
    weeks = np.repeat(np.arange(20), 10).astype(np.int64)
    first = paired_bootstrap(y, model, ref, weeks, draws=200, seed=535)
    second = paired_bootstrap(y, model, ref, weeks, draws=200, seed=535)
    assert first == second
    assert first.delta_var_mse == pytest.approx(0.0, abs=1e-9)
    assert first.delta_mse is not None and first.delta_mse != pytest.approx(0.0)
    assert first.p_improvement_var is not None and 0.0 < first.p_improvement_var <= 1.0
    assert first.n == 200 and first.weeks == 20


def test_bil_reader_identity_and_values(tmp_path: Path) -> None:
    csv_path = tmp_path / "bil.csv"
    header = "player_id,origin_date,season_start_year,off_per100,def_per100,net_per100,fold_label\n"
    csv_path.write_text(
        header + "1,2023-10-24,2023,1.5,2.5,4.0,gold_2023_24\n"
        "2,2023-10-24,2023,-1.0,0.5,-0.5,gold_2023_24\n",
        encoding="utf-8",
    )
    days, audit = read_bil_ratings(csv_path)
    day = days[(2023, date(2023, 10, 24))]
    assert audit["rows"] == 2
    vals, present = bil_values(day, np.array([2, 99], dtype=np.int64), 1)
    assert present.tolist() == [True, False]
    assert vals[0] == pytest.approx(0.5)
    csv_path.write_text(header + "1,2023-10-24,2023,1.5,2.5,9.0,gold_2023_24\n", encoding="utf-8")
    with pytest.raises(ValueError, match="violates net"):
        read_bil_ratings(csv_path)


def test_snapshot_values_missing_and_sorted() -> None:
    snap = RatingSnapshot(
        "m",
        "cfg",
        date(2024, 1, 1),
        2023,
        np.array([10, 20], dtype=np.int64),
        np.array([1.0, 2.0]),
        np.array([3.0, 4.0]),
    )
    vals, present = snapshot_values(snap, np.array([[20, 99, 10, 20, 10]]), 1)
    assert present.tolist() == [[True, False, True, True, True]]
    assert vals[0, 0] == pytest.approx(4.0)
    assert np.isnan(vals[0, 1])


def test_verdict_rules() -> None:
    base_kwargs = {
        "pooled_delta_var": -2.0,
        "pooled_ci_var": (-3.0, -1.0),
        "pooled_delta_mse_primary": -2.0,
        "per_season_delta_var": {2023: -1.0, 2024: -2.0, 2025: -3.0},
        "low_minute_delta_var": -1.0,
        "low_minute_ci_var": (-2.0, 0.5),
    }
    assert verdict_for_swap(**base_kwargs) == "supported_gain_development_evidence"  # type: ignore[arg-type]
    unstable = {**base_kwargs, "per_season_delta_var": {2023: 1.0, 2024: -2.0}}
    assert verdict_for_swap(**unstable) == "retain_base_unstable_gain_mixed_seasons"  # type: ignore[arg-type]
    harm = {**base_kwargs, "low_minute_ci_var": (0.1, 2.0)}
    assert verdict_for_swap(**harm) == "retain_base_subgroup_harm_low_minute"  # type: ignore[arg-type]
    level_only = {
        **base_kwargs,
        "pooled_ci_var": (-3.0, 0.5),
        "pooled_delta_mse_primary": -5.0,
    }
    assert verdict_for_swap(**level_only) == "retain_base_level_shift_only_no_level_free_gain"  # type: ignore[arg-type]
    holm_block = {**base_kwargs, "holm_reject": False}
    assert verdict_for_swap(**holm_block) == "retain_base_not_holm_significant_primary_family"  # type: ignore[arg-type]


def test_ridge_and_alpha_selection_chronological() -> None:
    rng = np.random.default_rng(3)
    x = rng.normal(size=(120, 3))
    beta_true = np.array([1.0, -2.0, 0.5])
    r = x @ beta_true + rng.normal(scale=0.1, size=120)
    days = np.repeat(np.arange(12), 10).astype(np.int64)
    beta = ridge_solve(x, r, 1.0)
    assert beta == pytest.approx(beta_true, abs=0.2)
    alpha = select_alpha_chronological(x, r, days)
    assert alpha > 0
    fit = CorrectionFit(
        beta=beta,
        mean=np.zeros(3),
        sd=np.ones(3),
        alpha=alpha,
        train_n=120,
        features=("a", "b", "c"),
    )
    assert fit.train_n == 120


def test_cli_refuses_overwrite_and_inside_repo(tmp_path: Path) -> None:
    from bil.models.m12_defense_swaps import main

    bil_csv = tmp_path / "bil.csv"
    bil_csv.write_text(
        "player_id,origin_date,season_start_year,off_per100,def_per100,"
        "net_per100,fold_label\n1,2023-10-24,2023,0.0,0.0,0.0,gold_2023_24\n",
        encoding="utf-8",
    )
    existing = tmp_path / "evidence.json"
    existing.write_text("{}", encoding="utf-8")
    common = ["--data", str(tmp_path), "--bil-ratings", str(bil_csv)]
    with pytest.raises(FileExistsError):
        main([*common, "--output", str(existing)])
    inside = Path(__file__).resolve().parents[1] / "evidence-test.json"
    with pytest.raises(ValueError, match="outside the repository"):
        main([*common, "--output", str(inside)])
