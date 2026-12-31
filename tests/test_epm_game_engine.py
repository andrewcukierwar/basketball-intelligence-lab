"""Unit tests for the tightened EPM / Replica minutes & game margin engine (#1047)."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from bil.models.epm_game_engine import (
    build_causal_player_mpg_history,
    compute_causal_team_residual,
    fit_predict_game_margin,
    normalize_team_minutes_240,
    weekly_bootstrap_rmse_diff,
)


def test_build_causal_player_mpg_history_excludes_april_and_handles_two_year_return() -> None:
    rows = []
    for i in range(12):
        rows.append((2025, f"2024-11-{10 + i:02d}", 1, False, 32.0))
    for i in range(6):
        rows.append((2025, f"2025-04-{1 + i:02d}", 1, False, 10.0))
    rows.append((2027, "2026-10-20", 1, False, 34.0))
    rows.append((2027, "2026-10-22", 1, False, 36.0))
    logs = pd.DataFrame(rows, columns=["season_end", "game_date", "player_id", "is_playoffs", "m"])

    cur_df, prior_df = build_causal_player_mpg_history(
        logs, min_target_season=2026, max_target_season=2027, two_year_decay=0.92
    )
    p26 = prior_df[(prior_df["season_end"] == 2026) & (prior_df["player_id"] == 1)].iloc[0]
    assert np.isclose(p26["prior_clean_mpg"], 32.0)
    assert int(p26["prior_lag"]) == 1

    p27 = prior_df[(prior_df["season_end"] == 2027) & (prior_df["player_id"] == 1)].iloc[0]
    assert np.isclose(p27["prior_clean_mpg"], 32.0 * 0.92)
    assert int(p27["prior_lag"]) == 2

    c27 = cur_df[cur_df["season_end"] == 2027].sort_values("day")
    assert list(c27["cur_gp"]) == [1, 2]
    assert c27["cur_e5"].iloc[0] > 32.0 * 0.92


def test_normalize_team_minutes_240_respects_sum_cap_and_edge_cases() -> None:
    # 1. Normal water-filling cap
    df = pd.DataFrame(
        {"game": [1] * 6, "team_id": [10] * 6, "min_t30": [40.0, 40.0, 40.0, 40.0, 40.0, 40.0]}
    )
    out = normalize_team_minutes_240(df, np.array([100.0, 20.0, 20.0, 20.0, 20.0, 20.0]))
    assert np.isclose(out.sum(), 240.0)
    assert out.max() <= 48.0 + 1e-8
    assert np.isclose(out[0], 48.0)

    # 2. B6 counterexample 1: 6 players, only 4 positive weights -> falls back to capped fallback
    out_4pos = normalize_team_minutes_240(df, np.array([30.0, 30.0, 30.0, 30.0, 0.0, 0.0]))
    assert np.isclose(out_4pos.sum(), 240.0)
    assert out_4pos.max() <= 48.0 + 1e-8

    # 3. B6 counterexample 2: all weights zero, concentrated fallback -> fallback still capped at 48!
    df_conc = pd.DataFrame(
        {"game": [1] * 6, "team_id": [10] * 6, "min_t30": [200.0, 10.0, 10.0, 10.0, 10.0, 10.0]}
    )
    out_zero = normalize_team_minutes_240(df_conc, np.zeros(6))
    assert np.isclose(out_zero.sum(), 240.0)
    assert out_zero.max() <= 48.0 + 1e-8

    # 4. B6 eligibility regression: 6 players, 5 initially 48m each, 1 becomes newly OUT ->
    #    4 positive weights remain, fallback MUST NOT resurrect the OUT player!
    df_elig = pd.DataFrame(
        {"game": [1] * 6, "team_id": [10] * 6, "min_t30": [48.0, 48.0, 48.0, 48.0, 48.0, 0.0]}
    )
    elig = np.array([False, True, True, True, True, True])
    out_elig = normalize_team_minutes_240(
        df_elig, np.array([0.0, 48.0, 48.0, 48.0, 48.0, 0.0]), eligible_mask=elig
    )
    assert out_elig[0] == 0.0
    assert np.isclose(out_elig.sum(), 240.0)
    assert out_elig.max() <= 48.0 + 1e-8

    # 5. Infeasible roster (< 5 eligible players) raises ValueError
    df_bad = pd.DataFrame({"game": [1] * 4, "team_id": [10] * 4, "min_t30": [48.0] * 4})
    with pytest.raises(ValueError, match="Infeasible eligible roster"):
        normalize_team_minutes_240(df_bad, np.ones(4))


def test_compute_causal_team_residual_zero_same_day_shared_team_or_future_leakage() -> None:
    # Include two games on the same date sharing team 1 (verifies strict date-batched emission!)
    g = pd.DataFrame(
        {
            "game": [1, 2, 3, 4],
            "season_end": [2025, 2025, 2025, 2026],
            "gd": pd.to_datetime(["2024-10-22", "2024-10-22", "2024-10-24", "2025-10-22"]),
            "home_id": [1, 1, 1, 1],
            "away_id": [2, 3, 3, 2],
            "o_diff": [0.0, 0.0, 0.0, 0.0],
            "d_diff": [0.0, 0.0, 0.0, 0.0],
            "court_clean": [0.0, 0.0, 0.0, 0.0],
            "b2b_diff": [0.0, 0.0, 0.0, 0.0],
            "y": [20.0, -10.0, 5.0, 0.0],
        }
    )
    res = compute_causal_team_residual(g, prior_k=20.0, decay=1.0, offseason_carry=0.15)
    assert res[0] == 0.0
    assert res[1] == 0.0  # Team 1's second same-day game must not see game 1's outcome!
    # Day 2: Team 1 has (+20 - 10) over 2 games (10/22); Team 3 has +10 over 1 game (10/21)
    assert np.isclose(res[2], 10.0 / 22.0 - 10.0 / 21.0)
    # New season shrinks carry by 0.15: team 1 has (15*0.15, 3*0.15), team 2 has (-20*0.15, 1*0.15)
    expected_s2 = (15.0 * 0.15) / (3.0 * 0.15 + 20.0) - (-20.0 * 0.15) / (1.0 * 0.15 + 20.0)
    assert np.isclose(res[3], expected_s2)


def test_fit_predict_game_margin_standardized_ridge_scale_invariance() -> None:
    """Verify standardized ridge penalty (lam * sd^2) is invariant to scaling extra features."""
    rng = np.random.default_rng(7)
    n = 300
    seasons = np.repeat([2020, 2021, 2022], 100)
    o_diff = rng.normal(0, 4, n)
    d_diff = rng.normal(0, 3, n)
    court_clean = np.where(seasons == 2021, 0.0, 1.0)
    court_covid = np.where(seasons == 2021, 1.0, 0.0)
    hb2b = rng.binomial(1, 0.15, n).astype(float)
    ab2b = rng.binomial(1, 0.15, n).astype(float)
    extra = rng.normal(0, 1, n)
    y = (
        0.72 * o_diff
        + 1.0 * d_diff
        + 2.0 * court_clean
        + 0.5 * court_covid
        - 1.5 * hb2b
        + 1.5 * ab2b
        + 0.8 * extra
        + rng.normal(0, 1.0, n)
    )

    g1 = pd.DataFrame(
        {
            "season_end": seasons,
            "o_diff": o_diff,
            "d_diff": d_diff,
            "court_clean": court_clean,
            "court_covid": court_covid,
            "hb2b": hb2b,
            "ab2b": ab2b,
            "extra": extra,
            "y": y,
        }
    )
    g2 = g1.copy()
    g2["extra"] = g2["extra"] * 100.0  # Scale extra feature by 100x

    p1, _ = fit_predict_game_margin(
        g1,
        eval_seasons=(2022,),
        core_cols=("o_diff", "d_diff", "court_clean", "court_covid", "hb2b", "ab2b"),
        extra_cols=("extra",),
        extra_ridge=200.0,
    )
    p2, _ = fit_predict_game_margin(
        g2,
        eval_seasons=(2022,),
        core_cols=("o_diff", "d_diff", "court_clean", "court_covid", "hb2b", "ab2b"),
        extra_cols=("extra",),
        extra_ridge=200.0,
    )
    assert np.isnan(p1[:200]).all()
    assert np.allclose(p1[200:], p2[200:], atol=1e-9)


def test_weekly_bootstrap_rmse_diff_deterministic_and_nonempty_guard() -> None:
    y = np.array([10.0, -5.0, 8.0, -12.0, 3.0, -2.0])
    pa = np.array([8.0, -4.0, 7.0, -10.0, 2.0, -1.0])
    pb = np.array([2.0, 1.0, 1.0, -2.0, 0.0, 1.0])
    dates = pd.Series(pd.date_range("2026-10-20", periods=6, freq="5D"))
    d1, lo1, hi1 = weekly_bootstrap_rmse_diff(y, pa, pb, dates, draws=500, seed=42)
    d2, lo2, hi2 = weekly_bootstrap_rmse_diff(y, pa, pb, dates, draws=500, seed=42)
    assert d1 == d2 and lo1 == lo2 and hi1 == hi2
    assert d1 < 0.0 and lo1 <= d1 <= hi1

    with pytest.raises(ValueError, match="empty cohort"):
        weekly_bootstrap_rmse_diff(
            np.array([]), np.array([]), np.array([]), pd.Series([], dtype="datetime64[ns]")
        )
