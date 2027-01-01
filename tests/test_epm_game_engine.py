"""Unit tests for the tightened EPM / Replica minutes & game margin engine (#1047)."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from bil.models.epm_game_engine import (
    apply_confirmed_starters_minutes,
    attach_minutes_v3_features,
    bench_trim_team_minutes_240,
    build_causal_player_mpg_history,
    compute_causal_hca,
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


def test_apply_confirmed_starters_minutes_boosts_surprise_starter_and_keeps_out_zero() -> None:
    df = pd.DataFrame(
        {
            "game": [1] * 8,
            "team_id": [10] * 8,
            "player_id": [1, 2, 3, 4, 5, 6, 7, 8],
            "p_play_v3": [0.99, 0.99, 0.99, 0.99, 0.40, 0.95, 0.0, 0.95],
            "p_play_v3_t0": [0.99, 0.99, 0.99, 0.99, 0.40, 0.95, 0.0, 0.0],
            "cond_min_v3": [34.0, 32.0, 30.0, 28.0, 12.0, 24.0, 30.0, 32.0],
            "p_start": [0.95, 0.95, 0.90, 0.85, 0.10, 0.55, 0.0, 0.80],
            "min_v3_t0": [38.0, 36.0, 34.0, 32.0, 8.0, 30.0, 0.0, 0.0],
            "st_out": [0, 0, 0, 0, 0, 0, 1, 0],
            "t0_status": ["", "", "", "", "", "", "", "out"],
        }
    )
    # Player 5 is a surprise confirmed starter; player 7 is T-30 OUT; player 8 is T-0 OUT!
    starters = {(1, 10, 1), (1, 10, 2), (1, 10, 3), (1, 10, 4), (1, 10, 5)}
    out = apply_confirmed_starters_minutes(df, starters, surprise_starter_floor=22.0)
    assert np.isclose(out.sum(), 240.0)
    assert out.max() <= 48.0 + 1e-8
    assert out[6] == 0.0  # T-30 OUT player stays at 0
    assert out[7] == 0.0  # T-0 late-scratch OUT player stays at 0 (not resurrected!)
    assert out[4] > 25.0  # Surprise starter gets bumped significantly above 8.0 min

    # Explicit eligible_mask wins over confirmed_starters by default (starters_override_out=False)
    elig_strict = np.array([True, True, True, True, False, True, False, False])
    out_strict = apply_confirmed_starters_minutes(
        df, starters, eligible_mask=elig_strict, surprise_starter_floor=22.0
    )
    assert out_strict[4] == 0.0
    assert np.isclose(out_strict.sum(), 240.0)


def test_bench_trim_team_minutes_240_protects_stars_and_respects_eligibility() -> None:
    # 12 active players whose raw projections sum to 276 (> 240):
    # bench trimming should cut far more from deep-bench (10m) than stars (36m).
    raw = np.array([36.0, 34.0, 32.0, 30.0, 28.0, 22.0, 20.0, 18.0, 16.0, 14.0, 14.0, 12.0])
    df = pd.DataFrame({"game": [1] * 12, "team_id": [10] * 12, "min_t30": np.full(12, 20.0)})
    trimmed = bench_trim_team_minutes_240(df, raw, tau=12.0, cap_minutes=42.0)
    prop = normalize_team_minutes_240(df, raw, cap_minutes=42.0)
    assert np.isclose(trimmed.sum(), 240.0)
    assert trimmed.max() <= 42.0 + 1e-8
    assert trimmed[0] > prop[0]  # Star keeps more minutes under bench-first trimming
    assert trimmed[-1] < prop[-1]  # Deep bench absorbs more of the overflow

    # Exactly 5 eligible players (1 OUT): cap relaxes cleanly to 48.0, OUT stays 0.0!
    df5 = pd.DataFrame({"game": [1] * 6, "team_id": [10] * 6, "min_t30": [48.0] * 5 + [0.0]})
    elig5 = np.array([False, True, True, True, True, True])
    out5 = bench_trim_team_minutes_240(
        df5, np.array([36.0, 35.0, 34.0, 33.0, 32.0, 30.0]), eligible_mask=elig5, cap_minutes=42.0
    )
    assert out5[0] == 0.0
    assert np.isclose(out5.sum(), 240.0)
    assert np.allclose(out5[1:], 48.0)

    # 5 positive weights among 10 eligible players: cap relaxes cleanly to 48.0 instead of
    # falling back to uniform 24.0 across all 10!
    df10 = pd.DataFrame({"game": [1] * 10, "team_id": [10] * 10, "min_t30": np.full(10, 24.0)})
    out10 = bench_trim_team_minutes_240(
        df10, np.array([36.0, 34.0, 32.0, 30.0, 28.0, 0.0, 0.0, 0.0, 0.0, 0.0]), cap_minutes=42.0
    )
    assert np.isclose(out10.sum(), 240.0)
    assert np.allclose(out10[:5], 48.0)
    assert np.allclose(out10[5:], 0.0)


def test_t0_incremental_upgrades_boost_questionable_and_never_override_out() -> None:
    """Verify T-0 available upgrades boost T-30 questionable/doubtful without resurrecting OUT."""
    from bil.models.epm_game_engine import MINUTES_V3_FEATURES, fit_predict_minutes_v3

    rows = []
    for s_end in (2017, 2020):
        for g in range(1, 3):
            for p in range(1, 9):
                r = {c: 0.0 for c in MINUTES_V3_FEATURES}
                r.update(
                    {
                        "season_end": s_end,
                        "game": s_end * 10 + g,
                        "team_id": 10,
                        "player_id": p,
                        "team_gnum": 5,
                        "p_play": 0.0 if p == 8 else (0.5 if p == 7 else 0.95),
                        "cond_min": 30.0,
                        "min_t30": 0.0 if p == 8 else 34.0,
                        "clean_mpg": 30.0,
                        "st_out": 1 if p == 8 else 0,
                        "st_questionable": 1 if p == 7 else 0,
                        "st_doubtful": 0,
                        "actual_played": 0 if p == 8 else 1,
                        "actual_min": 0.0 if p == 8 else 34.0,
                    }
                )
                rows.append(r)
    panel = pd.DataFrame(rows)
    # Player 7 (T-30 questionable) upgraded to available; player 8 (T-30 OUT) also listed available!
    t0 = pd.DataFrame(
        [
            {"game": 20201, "team_id": 10, "player_id": 7, "t0_status": "available"},
            {"game": 20201, "team_id": 10, "player_id": 8, "t0_status": "available"},
        ]
    )
    scored = fit_predict_minutes_v3(panel, eval_seasons=(2020,), t0_late_scratches=t0)
    g1 = scored[scored["game"] == 20201].set_index("player_id")
    assert g1.loc[7, "t0_newly_upgraded"] == 1
    assert g1.loc[7, "p_play_v3_t0"] >= 0.90
    assert g1.loc[8, "t0_newly_upgraded"] == 0
    assert g1.loc[8, "p_play_v3_t0"] == 0.0
    assert g1.loc[8, "min_v3_t0"] == 0.0
    assert np.isclose(g1["min_v3_t0"].sum(), 240.0)


def test_attach_minutes_v3_positional_vacancy_excludes_self_and_computes_spread() -> None:
    mins = pd.DataFrame(
        [
            # Team 10: Guard 1 (OUT, 34m), Guard 2 (active, 20m), Center 3 (OUT, 26m)
            (2027, 1, 100, 10, 1, 5, 0.0, 34.0, 1),
            (2027, 1, 100, 10, 2, 5, 0.9, 20.0, 0),
            (2027, 1, 100, 10, 3, 5, 0.0, 26.0, 1),
            # Team 20: Guard 4 (active, 30m)
            (2027, 1, 100, 20, 4, 5, 0.9, 30.0, 0),
        ],
        columns=[
            "season_end",
            "day",
            "game",
            "team_id",
            "player_id",
            "team_gnum",
            "p_play",
            "cond_min",
            "st_out",
        ],
    )
    pos_df = pd.DataFrame([(1, 0), (2, 0), (3, 2), (4, 0)], columns=["player_id", "pos_g"])
    prior_df = pd.DataFrame(
        [(2027, 1, 34.0, 50.0, 1), (2027, 2, 20.0, 50.0, 1), (2027, 3, 26.0, 50.0, 1)],
        columns=["season_end", "player_id", "prior_clean_mpg", "prior_clean_gp", "prior_lag"],
    )
    cur_df = pd.DataFrame(
        columns=["season_end", "player_id", "day", "cur_gp", "cur_e5", "cur_e15", "cur_last_m"]
    )
    apex_daily = pd.DataFrame(
        [(2, 1, 2.0, 1.0), (4, 1, -1.0, 0.0)], columns=["player_id", "day", "apex_o", "apex_d"]
    )
    out = attach_minutes_v3_features(mins, cur_df, prior_df, apex_daily, pos_df=pos_df).set_index(
        "player_id"
    )
    # Active Guard 2 sees Guard 1's 34m same-pos vacancy and Center 3's 26m other-pos vacancy
    assert np.isclose(out.loc[2, "vac_same_pos_clean"], 34.0)
    assert np.isclose(out.loc[2, "vac_other_pos_clean"], 26.0)
    # OUT Guard 1 must NOT count its own 34m in vac_other_pos_clean (only Center 3's 26m!)
    assert np.isclose(out.loc[1, "vac_same_pos_clean"], 0.0)
    assert np.isclose(out.loc[1, "vac_other_pos_clean"], 26.0)
    # Team 10 net = +3.0 * 5 = +15.0, Team 20 net = -1.0 * 5 = -5.0 -> |spread| = 20.0
    assert np.isclose(out.loc[2, "pre_spread_abs"], 20.0)


def test_fit_predict_minutes_v3_early_season_blend_pulls_opening_night_toward_clean_mpg() -> None:
    from bil.models.epm_game_engine import MINUTES_V3_FEATURES, fit_predict_minutes_v3

    rows = []
    for s_end in (2017, 2020):
        for gnum in (1, 30):
            for p in range(1, 9):
                r = {c: 0.0 for c in MINUTES_V3_FEATURES}
                r.update(
                    {
                        "season_end": s_end,
                        "game": s_end * 100 + gnum,
                        "team_id": 10,
                        "player_id": p,
                        "team_gnum": gnum,
                        "p_play": 0.95,
                        "cond_min": 20.0,
                        "min_t30": 30.0,
                        "clean_mpg": 36.0 if p == 1 else 28.0,
                        "actual_played": 1,
                        "actual_min": 20.0,
                    }
                )
                rows.append(r)
    scored = fit_predict_minutes_v3(pd.DataFrame(rows), eval_seasons=(2020,))
    g1_p1 = scored[(scored["game"] == 202001) & (scored["player_id"] == 1)]["cond_min_v3"].iloc[0]
    g30_p1 = scored[(scored["game"] == 202030) & (scored["player_id"] == 1)]["cond_min_v3"].iloc[0]
    # On Game 1 (w_early=0.5), cond_min_v3 is pulled halfway from ~20 toward clean_mpg=36 (~28),
    # whereas on Game 30 (w_early~0), it stays near ~20!
    assert g1_p1 > g30_p1 + 5.0


def test_compute_causal_hca_strictly_prior_days_and_neutral_zero() -> None:
    g = pd.DataFrame(
        {
            "gd": pd.to_datetime(["2026-10-20", "2026-10-20", "2026-10-21", "2026-10-22"]),
            "court_clean": [1.0, 1.0, 0.0, 1.0],
            "y": [20.0, 20.0, 50.0, -10.0],
        }
    )
    hca = compute_causal_hca(g, decay=1.0, prior_k=10.0, prior_mean=2.0)
    assert np.isclose(hca[0], 2.0)
    assert np.isclose(hca[1], 2.0)  # Same-day game must not see game 0's +20!
    assert hca[2] == 0.0  # Neutral site gets 0
    # Day 3 sees two +20 clean home games from Day 1, ignoring neutral +50 on Day 2
    assert np.isclose(hca[3], (40.0 + 10.0 * 2.0) / 12.0)


def test_t0_rescore_lineups_and_unchanged_game_parity() -> None:
    """Verify T-0 re-scoring handles starters, inactives, OUT precedence, and unchanged games."""
    from bil.models.epm_game_engine import (
        EXTRA_T30_MINUTES_V3_FEATURES,
        MINUTES_V3_FEATURES,
        fit_predict_minutes_v3,
    )

    all_cols = list(MINUTES_V3_FEATURES) + list(EXTRA_T30_MINUTES_V3_FEATURES)
    rows = []
    for s_end in (2017, 2020):
        for g in (1, 2):
            for p in range(1, 9):
                r = {c: 0.0 for c in all_cols}
                r.update(
                    {
                        "season_end": s_end,
                        "game": s_end * 10 + g,
                        "team_id": 10,
                        "player_id": p,
                        "team_gnum": 10,
                        "p_play": 0.0 if p == 8 else (0.4 if p == 6 else 0.92),
                        "cond_min": 20.0 + float(p),
                        "min_t30": 0.0 if p == 8 else 34.0,
                        "clean_mpg": 20.0 + float(p),
                        "st_out": 1 if p == 8 else 0,
                        "st_questionable": 1 if p == 6 else 0,
                        "actual_played": 0 if p in (6, 8) else 1,
                        "actual_min": 0.0 if p in (6, 8) else (20.0 + float(p)),
                    }
                )
                rows.append(r)
    panel = pd.DataFrame(rows)
    # Game 20201: player 1 late OUT (even if also listed starter -> OUT wins!), player 6 confirmed
    # starter, player 7 confirmed inactive. Game 20202 has a REPEATED `available` T-0 status on a
    # player already `st_available == 1` at T-30 (with low p_play <= 0.15) -> must NOT trigger
    # re-scoring and must preserve exact T-30 parity!
    panel.loc[(panel["game"] == 20202) & (panel["player_id"] == 5), "st_available"] = 1.0
    panel.loc[(panel["game"] == 20202) & (panel["player_id"] == 5), "p_play"] = 0.08
    t0_st = pd.DataFrame(
        [
            {"game": 20201, "team_id": 10, "player_id": 1, "t0_status": "out"},
            {"game": 20202, "team_id": 10, "player_id": 5, "t0_status": "available"},
        ]
    )
    t0_lu = pd.DataFrame(
        [
            {"game": 20201, "team_id": 10, "player_id": 1, "lu_role": "starter"},
            {"game": 20201, "team_id": 10, "player_id": 6, "lu_role": "starter"},
            {"game": 20201, "team_id": 10, "player_id": 7, "lu_role": "inactive"},
        ]
    )
    scored = fit_predict_minutes_v3(
        panel,
        eval_seasons=(2020,),
        t0_late_scratches=t0_st,
        t0_lineups=t0_lu,
        model_type="catboost",
        seeds=(42, 7),
    )
    g1 = scored[scored["game"] == 20201].set_index("player_id")
    g2 = scored[scored["game"] == 20202].set_index("player_id")
    assert g1.loc[1, "p_play_v3_t0"] == 0.0
    assert g1.loc[1, "min_v3_t0"] == 0.0
    assert g1.loc[7, "p_play_v3_t0"] == 0.0
    assert g1.loc[7, "min_v3_t0"] == 0.0
    assert g1.loc[8, "min_v3_t0"] == 0.0
    assert g1.loc[6, "p_play_v3_t0"] == 1.0
    assert g1.loc[6, "min_v3_t0"] > 0.0
    assert np.isclose(g1["min_v3_t0"].sum(), 240.0)
    assert float(g1["min_v3_t0"].max()) <= 48.0 + 1e-6
    # Unchanged game 20202 preserves exact T-30 parity
    assert np.allclose(g2["min_v3_t0"].to_numpy(), g2["min_v3"].to_numpy())
    assert np.allclose(g2["p_play_v3_t0"].to_numpy(), g2["p_play_v3"].to_numpy())


def test_bench_trim_regular_season_vs_playoff_cap_and_starter_protection() -> None:
    """Verify RS 35m vs PO 42m caps and p_start-weighted starter protection."""
    # 8 healthy players on an injury-depleted roster summing to 200 (< 240) -> scales up to cap
    raw_short = np.array([34.0, 34.0, 34.0, 30.0, 26.0, 18.0, 14.0, 10.0])
    df_rs = pd.DataFrame(
        {"game": [1] * 8, "team_id": [10] * 8, "min_t30": np.full(8, 30.0), "is_po": [0] * 8}
    )
    df_po = df_rs.assign(is_po=1)
    out_rs = bench_trim_team_minutes_240(df_rs, raw_short)
    out_po = bench_trim_team_minutes_240(df_po, raw_short)
    assert np.isclose(out_rs.sum(), 240.0)
    assert np.isclose(out_po.sum(), 240.0)
    assert out_rs.max() <= 35.0 + 1e-8
    assert out_po[0] > 38.0  # Playoff cap allows > 35m
    assert out_po.max() <= 42.0 + 1e-8

    # Overflow (> 240): two players with identical raw=26.0, one starter (p_start=0.95) and one
    # bench (p_start=0.05) -> starter retains strictly more minutes under starter_protect=0.5.
    raw_over = np.array([26.0, 26.0, 26.0, 26.0, 26.0, 26.0, 26.0, 26.0, 26.0, 26.0, 26.0])
    df_over = pd.DataFrame(
        {
            "game": [1] * 11,
            "team_id": [10] * 11,
            "min_t30": np.full(11, 21.8),
            "p_start": [0.95, 0.95, 0.95, 0.95, 0.95, 0.05, 0.05, 0.05, 0.05, 0.05, 0.05],
        }
    )
    out_over = bench_trim_team_minutes_240(df_over, raw_over, tau=6.0, starter_protect=0.5)
    assert np.isclose(out_over.sum(), 240.0)
    assert out_over[0] > out_over[5] + 1.0
