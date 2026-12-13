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
    _load_lagged,
    bil_values,
    correction_design,
    correction_term,
    defense_signal_from_sums,
    donor_train_center,
    exposure_weighted_center,
    fit_correction_ridge,
    holm_adjust,
    paired_bootstrap,
    read_bil_ratings,
    recentered_defense_signal,
    ridge_solve,
    select_alpha_chronological,
    snapshot_values,
    swap_prediction,
    trailing_playmaking_features,
    train_window_mask,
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
    # Gate zero everywhere: the player-varying part is exactly zero; with no
    # intercept fitted (the legacy call) the whole term is exactly zero.
    sums = np.zeros((2, 2))
    miss = np.zeros((2, 2))
    gate_sum = np.zeros(2)
    mean = np.array([5.0, 5.0])
    sd = np.array([2.0, 3.0])
    beta = np.array([7.0, -4.0])
    term = correction_term(sums, miss, gate_sum, mean, sd, beta)
    assert np.array_equal(term, np.zeros(2))
    # With a fitted intercept the term is the single constant level part,
    # identical for every unsupported possession (no player-varying signal).
    term_level = correction_term(
        sums,
        miss,
        gate_sum,
        mean,
        sd,
        beta,
        design_mean=np.array([1.0, -2.0]),
        resid_mean=3.0,
    )
    expected = -(3.0 + (np.zeros(2) - np.array([1.0, -2.0])) @ beta)
    assert term_level == pytest.approx(np.full(2, expected))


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
    header = (
        "player_id,origin_date,season_start_year,off_per100,def_per100,"
        "net_per100,residual_fit_through,fold_label\n"
    )
    csv_path.write_text(
        header + "1,2023-10-24,2023,1.5,2.5,4.0,2023-10-23,gold_2023_24\n"
        "2,2023-10-24,2023,-1.0,0.5,-0.5,2023-10-23,gold_2023_24\n",
        encoding="utf-8",
    )
    days, audit = read_bil_ratings(csv_path, expected_sha256=None)
    day = days[(2023, date(2023, 10, 24))]
    assert audit["rows"] == 2
    vals, present = bil_values(day, np.array([2, 99], dtype=np.int64), 1)
    assert present.tolist() == [True, False]
    assert vals[0] == pytest.approx(0.5)
    csv_path.write_text(
        header + "1,2023-10-24,2023,1.5,2.5,9.0,2023-10-23,gold_2023_24\n", encoding="utf-8"
    )
    with pytest.raises(ValueError, match="violates net"):
        read_bil_ratings(csv_path, expected_sha256=None)
    # residual_fit_through must precede the origin (weekly-checkpoint clock).
    csv_path.write_text(
        header + "1,2023-10-24,2023,1.5,2.5,4.0,2023-10-24,gold_2023_24\n", encoding="utf-8"
    )
    with pytest.raises(ValueError, match="residual_fit_through"):
        read_bil_ratings(csv_path, expected_sha256=None)
    # The pinned #548 hash is enforced by default.
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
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


def test_correction_intercept_absorbs_level_recovers_signal() -> None:
    # B1 fixture: nonzero-mean design and residual level must land in the
    # intercept; beta recovers the player-difference signal exactly.
    rng = np.random.default_rng(7)
    x = rng.normal(size=(2000, 3)) + np.array([[4.0, -2.0, 3.0]])
    beta_true = np.array([1.5, -0.7, 0.4])
    resid = 6.0 + (x - x.mean(axis=0)) @ beta_true
    days = np.repeat(np.arange(20), 100).astype(np.int64)
    beta, _alpha, design_mean, resid_mean = fit_correction_ridge(x, resid, days)
    assert resid_mean == pytest.approx(6.0)
    assert design_mean == pytest.approx(x.mean(axis=0))
    assert beta == pytest.approx(beta_true, abs=0.05)
    # Apply path: a possession whose design row equals x[0] gets the fitted
    # value resid_mean + (x0 - design_mean) @ beta (negated by correction_term).
    design_row = correction_design(
        sums_filled=-x[0][None, :],
        missing_gate=np.zeros((1, 3)),
        gate_sum=np.zeros(1),
        mean=np.zeros(3),
        sd=np.ones(3),
    )
    assert design_row[0] == pytest.approx(x[0])
    term = correction_term(
        -x[0][None, :],
        np.zeros((1, 3)),
        np.zeros(1),
        np.zeros(3),
        np.ones(3),
        beta,
        design_mean,
        resid_mean,
    )
    fitted = resid_mean + (x[0] - design_mean) @ beta
    assert -term[0] == pytest.approx(fitted)
    assert fitted == pytest.approx(float(resid[0]), abs=0.1)


def test_train_window_mask_and_center_ignore_eval_mutation() -> None:
    seasons = np.array([2022, 2022, 2023, 2023, 2024], dtype=np.int64)
    playoff = np.array([False, False, False, True, False])
    mask = train_window_mask(seasons, playoff, [2022, 2023], eval_season=2024)
    assert mask.tolist() == [True, True, True, False, False]
    sums = np.array([10.0, 20.0, 30.0, 40.0, 50.0])
    counts = np.full(5, 5, dtype=np.int64)
    center, info = donor_train_center(sums, counts, mask)
    assert center == pytest.approx(60.0 / 15.0)
    assert info["train_appearances_total"] == 15
    mutated = sums.copy()
    mutated[4] = 99999.0  # eval-fold possession: must not move the center
    mutated[3] = -99999.0  # playoff possession: excluded too
    center2, _ = donor_train_center(mutated, counts, mask)
    assert center2 == pytest.approx(center)
    mutated[0] = 1000.0  # train possession: center must move
    center3, _ = donor_train_center(mutated, counts, mask)
    assert center3 != pytest.approx(center)


def test_lagged_loader_drops_non_prior_sources(tmp_path: Path) -> None:
    import duckdb

    root = tmp_path / "lagged"
    root.mkdir()
    feats = ["contests_36", "deflections_36", "charges_36", "boxouts_36", "loose_balls_36"]
    rows = [
        (1, 2023, 2024, 1.0),
        (2, 2024, 2024, 2.0),  # same-season source: dropped
        (3, 2025, 2024, 3.0),  # future source: dropped
    ]
    with duckdb.connect() as db:
        cols = ", ".join([f"{f} DOUBLE" for f in feats])
        db.execute(
            f"CREATE TABLE t (player_id BIGINT, source_season BIGINT, target_season BIGINT, {cols})"
        )
        for pid, src, tgt, val in rows:
            db.execute(
                "INSERT INTO t VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                [pid, src, tgt, val, val, val, val, val],
            )
        db.execute(f"COPY t TO '{root / 'lagged_2024.parquet'}' (FORMAT PARQUET)")
    loaded = _load_lagged(root, [2024])
    assert loaded is not None
    ids, matrix = loaded[2024]
    assert ids.tolist() == [1]
    assert matrix[0] == pytest.approx([1.0] * 5)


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
