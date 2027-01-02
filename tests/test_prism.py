"""Focused unit tests for PRISM (#1067): holdout guards, causality, era masks, and solver math."""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from bil.models.prism.config import (
    MAX_DEV_SEASON_END,
    PrismConfig,
    require_admissible_season,
)
from bil.models.prism.features import (
    CausalFeatureTable,
    _apply_enrich_era_masks,
    _causal_expanding_league_rate,
    _causal_standardize_per_season,
    _ewma_post_game,
    attach_causal_company_kept,
    build_causal_features,
)
from bil.models.prism.game_eval import (
    _compute_causal_standings_pressure,
    evaluate_walk_forward_margins,
    prepare_minutes_panel,
)
from bil.models.prism.solver import solve_daily_prism


def test_holdout_season_guard_blocks_2027_across_all_entry_points(tmp_path: Path) -> None:
    """2026-27 must be rejected by PrismConfig and every public entry point under dev/prefinal."""
    require_admissible_season(2024, phase="dev")
    require_admissible_season(2026, phase="prefinal")

    with pytest.raises(ValueError, match="exceeds admissible ceiling"):
        PrismConfig(phase="dev", max_season_end=2025)
    with pytest.raises(ValueError, match="exceeds admissible ceiling"):
        PrismConfig(phase="dev", max_season_end=2027)
    with pytest.raises(ValueError, match="exceeds admissible ceiling"):
        PrismConfig(phase="prefinal", max_season_end=2027)

    with pytest.raises(ValueError, match="exceeds admissible ceiling"):
        prepare_minutes_panel(tmp_path, max_season_end=2027, phase="prefinal")
    with pytest.raises(ValueError, match="exceeds admissible ceiling"):
        evaluate_walk_forward_margins(
            tmp_path,
            pd.DataFrame(columns=["season_end", "game_date", "player_id", "off", "def"]),
            eval_seasons=(2027,),
            phase="prefinal",
        )
    # Even if someone bypasses PrismConfig.__post_init__, entry points still guard
    bad_cfg = object.__new__(PrismConfig)
    object.__setattr__(bad_cfg, "phase", "prefinal")
    object.__setattr__(bad_cfg, "first_season_end", 2020)
    object.__setattr__(bad_cfg, "max_season_end", 2027)
    with pytest.raises(ValueError, match="exceeds admissible ceiling"):
        build_causal_features(tmp_path, tmp_path, bad_cfg)
    empty_feats = CausalFeatureTable(
        player_id=np.empty(0, dtype=np.int64),
        valid_from_day=np.empty(0, dtype=np.int32),
        key=np.empty(0, dtype=np.int64),
        z_skills=np.empty((0, 1), dtype=np.float32),
        rookie_decay=np.empty(0, dtype=np.float32),
        skills_names=("f0",),
        skills_group_id=np.array([0], dtype=np.int8),
        enrich_pid=np.empty(0, dtype=np.int64),
        enrich_day=np.empty(0, dtype=np.int32),
        enrich_key=np.empty(0, dtype=np.int64),
        z_enrich=np.empty((0, 0), dtype=np.float32),
        enrich_names=(),
        enrich_group_id=np.empty(0, dtype=np.int8),
        game_pid=np.empty(0, dtype=np.int64),
        game_day=np.empty(0, dtype=np.int32),
        game_season=np.empty(0, dtype=np.int32),
        game_key=np.empty(0, dtype=np.int64),
    )
    with pytest.raises(ValueError, match="exceeds admissible ceiling"):
        solve_daily_prism(tmp_path, empty_feats, bad_cfg)


def test_lookup_invariant_to_same_day_participation() -> None:
    """Features on day d must be identical whether or not the player plays on day d."""
    pids = np.array([1, 1, 1], dtype=np.int64)
    days = np.array([10, 12, 15], dtype=np.int32)
    mins = np.array([30.0, 32.0, 28.0])
    pts = np.array([20.0, 24.0, 18.0])

    # Scenario A: player plays on days 10, 12, 15
    n_a, d_a = _ewma_post_game(pids, mins, pts, mins, half=200.0, is_days=False, day_ord=days)
    vf_a = days + 1
    tbl_a = CausalFeatureTable(
        player_id=pids,
        valid_from_day=vf_a,
        key=pids * 1_000_000 + vf_a.astype(np.int64),
        z_skills=(n_a / np.maximum(d_a, 1.0))[:, None].astype(np.float32),
        rookie_decay=np.ones(3, dtype=np.float32),
        skills_names=("pts_pm",),
        skills_group_id=np.array([0], dtype=np.int8),
        enrich_pid=np.empty(0, dtype=np.int64),
        enrich_day=np.empty(0, dtype=np.int32),
        enrich_key=np.empty(0, dtype=np.int64),
        z_enrich=np.empty((0, 0), dtype=np.float32),
        enrich_names=(),
        enrich_group_id=np.empty(0, dtype=np.int8),
        game_pid=pids,
        game_day=days,
        game_season=np.full(3, 2022, dtype=np.int32),
        game_key=pids * 1_000_000 + days.astype(np.int64),
    )

    # Scenario B: player sits out day 12 (only plays days 10 and 15)
    keep = np.array([True, False, True])
    n_b, d_b = _ewma_post_game(
        pids[keep], mins[keep], pts[keep], mins[keep], half=200.0, is_days=False, day_ord=days[keep]
    )
    vf_b = days[keep] + 1
    tbl_b = CausalFeatureTable(
        player_id=pids[keep],
        valid_from_day=vf_b,
        key=pids[keep] * 1_000_000 + vf_b.astype(np.int64),
        z_skills=(n_b / np.maximum(d_b, 1.0))[:, None].astype(np.float32),
        rookie_decay=np.ones(2, dtype=np.float32),
        skills_names=("pts_pm",),
        skills_group_id=np.array([0], dtype=np.int8),
        enrich_pid=np.empty(0, dtype=np.int64),
        enrich_day=np.empty(0, dtype=np.int32),
        enrich_key=np.empty(0, dtype=np.int64),
        z_enrich=np.empty((0, 0), dtype=np.float32),
        enrich_names=(),
        enrich_group_id=np.empty(0, dtype=np.int8),
        game_pid=pids[keep],
        game_day=days[keep],
        game_season=np.full(2, 2022, dtype=np.int32),
        game_key=pids[keep] * 1_000_000 + days[keep].astype(np.int64),
    )

    # On day 12, BOTH scenarios must return the exact post-day-10 state!
    q = np.array([1], dtype=np.int64)
    np.testing.assert_array_equal(tbl_a.lookup_at_day(q, 12), tbl_b.lookup_at_day(q, 12))
    assert float(tbl_a.lookup_at_day(q, 12)[0, 0]) == pytest.approx(20.0 / 30.0)


def test_missing_era_enrichment_stays_neutral_and_does_not_pollute_tracking_era() -> None:
    """Pre-tracking zeros must be masked to NaN before per-season causal z-scoring."""
    rng = np.random.default_rng(12)
    n_pre = 600  # 2012 (pre-annual-tracking, all zeros from upstream coalesce)
    n_trk = 600  # 2016 (annual tracking available, drives_creation ~ 12 +/- 4)
    edf = pd.DataFrame(
        {
            "season_end": np.r_[np.full(n_pre, 2012), np.full(n_trk, 2016)],
            "day_ord": np.r_[
                np.repeat(np.arange(1, 7), 100),
                np.repeat(np.arange(1001, 1007), 100),
            ],
            "tracked_games": np.r_[np.zeros(n_pre), np.full(n_trk, 10.0)],
            "prior_seasons": np.ones(n_pre + n_trk),
            "hustle_games": np.zeros(n_pre + n_trk),
            "xpts_games": np.zeros(n_pre + n_trk),
            "combine_flag": np.zeros(n_pre + n_trk),
            "eu_min": np.zeros(n_pre + n_trk),
            "gl_min": np.zeros(n_pre + n_trk),
            "college_min": np.zeros(n_pre + n_trk),
            "drives_creation": np.r_[np.zeros(n_pre), rng.normal(12.0, 4.0, size=n_trk)],
        }
    )
    masked = _apply_enrich_era_masks(edf, ("drives_creation",))
    assert np.isnan(masked[:n_pre, 0]).all()
    assert np.isfinite(masked[n_pre:, 0]).all()

    z = _causal_standardize_per_season(
        masked,
        edf["day_ord"].to_numpy(np.int32),
        edf["season_end"].to_numpy(np.int32),
        clip=5.0,
        min_obs=100,
    )
    # Pre-tracking era must be identically 0.0
    np.testing.assert_array_equal(z[:n_pre, 0], 0.0)
    # Tracking era (after min_obs warm-up) must be centered near 0, NOT shifted to +4!
    late_trk = z[n_pre + 200 :, 0]
    assert abs(float(late_trk.mean())) < 0.25


def test_causal_expanding_league_rate_and_standings_pressure_no_future_leakage() -> None:
    """Perturbing future games must have zero effect on earlier league rates or pressure."""
    days = np.array([10, 10, 12, 12, 15, 15], dtype=np.int32)
    pts = np.array([20.0, 10.0, 24.0, 12.0, 18.0, 30.0])
    mins = np.array([30.0, 25.0, 32.0, 20.0, 28.0, 35.0])
    pts_p = pts.copy()
    pts_p[days >= 15] = 999.0
    r1 = _causal_expanding_league_rate(days, pts, mins, prior_rate=0.5, prior_den=100.0)
    r2 = _causal_expanding_league_rate(days, pts_p, mins, prior_rate=0.5, prior_den=100.0)
    np.testing.assert_array_equal(r1[days < 15], r2[days < 15])

    # Standings pressure perturbation on last day
    g = pd.DataFrame(
        {
            "season_end": [2023, 2023],
            "game_date": [dt.date(2023, 3, 1), dt.date(2023, 3, 2)],
            "game_id": [22200901, 22200902],
            "home_tid": [1610612738, 1610612738],
            "away_tid": [1610612747, 1610612747],
            "is_playoffs": [0, 0],
            "actual_margin": [10.0, -5.0],
        }
    )
    g2 = g.copy()
    g2.loc[1, "actual_margin"] = 50.0
    p1 = _compute_causal_standings_pressure(g)
    p2 = _compute_causal_standings_pressure(g2)
    np.testing.assert_array_equal(p1["pressure_diff"].to_numpy(), p2["pressure_diff"].to_numpy())


def test_solver_decomposition_company_kept_and_no_future_leakage(tmp_path: Path) -> None:
    """Synthetic 2-season test: exact block decomposition, company-kept causality, zero future leak."""
    rng = np.random.default_rng(7)
    n_players = 20
    pids = np.arange(101, 101 + n_players, dtype=np.int64)
    true_z = rng.normal(size=(n_players, 4)).astype(np.float32)

    panels_dir = tmp_path / "panels"
    panels_dir.mkdir()
    for s_idx, s_end in enumerate((2021, 2022)):
        n_poss = 600
        days = np.repeat(
            np.arange(738000 + s_idx * 100, 738000 + s_idx * 100 + 6, dtype=np.int32), 100
        )
        off = np.zeros((n_poss, 5), dtype=np.int32)
        defn = np.zeros((n_poss, 5), dtype=np.int32)
        for i in range(n_poss):
            perm = rng.choice(pids, size=10, replace=False)
            off[i] = perm[:5]
            defn[i] = perm[5:]
        ctx = np.zeros((n_poss, 8), dtype=np.float32)
        ctx[:, 0] = rng.choice([-1.0, 1.0], size=n_poss)
        y = np.zeros((n_poss, 7), dtype=np.float32)
        y[:, 0] = 110.0 + 2.0 * ctx[:, 0] + rng.normal(0.0, 15.0, size=n_poss)
        y[:, 1] = 110.0 + 2.0 * ctx[:, 0] + rng.normal(0.0, 12.0, size=n_poss)
        np.savez(
            panels_dir / f"{s_end - 1}.npz",
            day=days,
            gid=np.arange(n_poss, dtype=np.int32),
            reg=np.ones(n_poss, dtype=bool),
            ctx=ctx,
            ot=np.full(n_poss, 1610612738, dtype=np.int64),
            dt=np.full(n_poss, 1610612747, dtype=np.int64),
            idx=np.arange(n_poss, dtype=np.int32),
            ft=np.ones(n_poss, dtype=np.float64),
            base=np.ones(n_poss, dtype=np.float64),
            Y=y,
            off=off,
            defn=defn,
        )

    all_p = np.repeat(pids, 2)
    all_d = np.tile(np.array([738000, 738100], dtype=np.int32), n_players)
    vf = all_d + 1
    z_mat = np.repeat(true_z, 2, axis=0)
    feats = CausalFeatureTable(
        player_id=all_p,
        valid_from_day=vf,
        key=all_p * 1_000_000 + vf.astype(np.int64),
        z_skills=z_mat[:, :2],
        rookie_decay=np.ones(len(all_p), dtype=np.float32),
        skills_names=("f0", "f1"),
        skills_group_id=np.array([0, 0], dtype=np.int8),
        enrich_pid=all_p,
        enrich_day=all_d,
        enrich_key=all_p * 1_000_000 + all_d.astype(np.int64),
        z_enrich=z_mat[:, 2:],
        enrich_names=("f2", "f3"),
        enrich_group_id=np.array([1, 2], dtype=np.int8),
        game_pid=all_p,
        game_day=all_d,
        game_season=np.where(all_d < 738050, 2021, 2022).astype(np.int32),
        game_key=all_p * 1_000_000 + all_d.astype(np.int64),
    )

    cfg = PrismConfig(
        phase="dev",
        first_season_end=2021,
        max_season_end=2022,
        min_total_poss=100.0,
    )
    res1 = solve_daily_prism(panels_dir, feats, cfg, emit_seasons=(2022,))
    r1 = res1.ratings
    assert len(r1) > 0
    # Exact linear decomposition including centering term and all 5 feature blocks
    np.testing.assert_allclose(r1["off"], r1["off_prior"] + r1["off_rapm"], atol=1e-5)
    np.testing.assert_allclose(r1["def"], r1["def_prior"] + r1["def_rapm"], atol=1e-5)
    np.testing.assert_allclose(
        r1["off_prior"],
        r1["off_skills"]
        + r1["off_enrich"]
        + r1["off_rookie"]
        + r1["off_matchup"]
        + r1["off_company"]
        - r1["off_center"],
        atol=1e-5,
    )
    np.testing.assert_allclose(
        r1["def_prior"],
        r1["def_skills"]
        + r1["def_enrich"]
        + r1["def_rookie"]
        + r1["def_matchup"]
        + r1["def_company"]
        - r1["def_center"],
        atol=1e-5,
    )

    # Company-kept attachment (adds 8 columns: opp/tm off/def at 1k/4k)
    ck1 = attach_causal_company_kept(feats, panels_dir, r1, cfg)
    assert ck1.n_features == feats.n_features + 8

    with np.load(panels_dir / "2021.npz") as z:
        d2 = {k: z[k].copy() for k in z.files}
    last_day = int(d2["day"].max())
    d2["Y"][d2["day"] == last_day, :2] += 500.0
    np.savez(panels_dir / "2021.npz", **d2)

    res2 = solve_daily_prism(panels_dir, feats, cfg, emit_seasons=(2022,))
    r2 = res2.ratings
    # Pre-game ratings on all days including last_day must be bit-for-bit identical
    np.testing.assert_allclose(r1["off"].to_numpy(), r2["off"].to_numpy(), atol=0.0)
    np.testing.assert_allclose(r1["def"].to_numpy(), r2["def"].to_numpy(), atol=0.0)
    assert MAX_DEV_SEASON_END == 2024


def test_build_causal_features_end_to_end_same_day_and_future_invariance(tmp_path: Path) -> None:
    """End-to-end build_causal_features test: corrupting/dropping games >= d never alters day d."""
    rng = np.random.default_rng(99)
    n_players = 20
    pids = np.arange(1001, 1001 + n_players, dtype=np.int64)

    # Create minimal synthetic repo + upstream files
    up_a = tmp_path / "up_a"
    up_b = tmp_path / "up_b"
    repo_root = tmp_path / "repo"
    (up_a / "panels").mkdir(parents=True)
    (up_b / "panels").mkdir(parents=True)
    (repo_root / "data/processed/nba-enrich-v2").mkdir(parents=True)
    (repo_root / "data/processed/player-age-v2-2026-11-29").mkdir(parents=True)

    pd.DataFrame(
        {"player_id": pids, "height_in": np.full(n_players, 79.0), "position": ["G"] * n_players}
    ).to_parquet(repo_root / "data/processed/nba-enrich-v2/player_index.parquet", index=False)
    pd.DataFrame({"player_id": pids, "birth_date": ["1996-05-01"] * n_players}).to_parquet(
        repo_root / "data/processed/player-age-v2-2026-11-29/player_age.parquet", index=False
    )

    dates = [dt.date(2022, 11, 1) + dt.timedelta(days=2 * i) for i in range(25)]
    rows = []
    gid = 22200001
    for d in dates:
        for p in pids:
            rows.append(
                {
                    "season_end": 2023,
                    "game_date": d,
                    "game_id": gid,
                    "team_id": 1610612738,
                    "player_id": int(p),
                    "home": 1,
                    "is_playoffs": 0,
                    "m": float(rng.uniform(18.0, 36.0)),
                    "pts": float(rng.integers(5, 30)),
                    "fg3a": float(rng.integers(0, 10)),
                    "fg3m": float(rng.integers(0, 4)),
                    "fga": float(rng.integers(6, 22)),
                    "fgm": float(rng.integers(3, 12)),
                    "ftm": float(rng.integers(0, 8)),
                    "fta": float(rng.integers(0, 10)),
                    "oreb": float(rng.integers(0, 4)),
                    "dreb": float(rng.integers(1, 9)),
                    "tov": float(rng.integers(0, 5)),
                    "ast": float(rng.integers(0, 9)),
                    "stl": float(rng.integers(0, 4)),
                    "blk": float(rng.integers(0, 3)),
                    "pf": float(rng.integers(0, 5)),
                }
            )
        gid += 1
    logs_a = pd.DataFrame(rows)
    logs_a.to_parquet(up_a / "logs_2027.parquet", index=False)

    # Scenario B: drop half of players on cutoff_date AND heavily corrupt all games >= cutoff_date
    cutoff_date = dates[20]
    logs_b = logs_a.copy()
    drop_mask = (logs_b["game_date"] == cutoff_date) & (logs_b["player_id"].isin(pids[:10]))
    logs_b = logs_b[~drop_mask].copy()
    logs_b.loc[logs_b["game_date"] >= cutoff_date, "pts"] = 999.0
    logs_b.to_parquet(up_b / "logs_2027.parquet", index=False)

    cfg = PrismConfig(
        phase="dev",
        first_season_end=2023,
        max_season_end=2023,
        use_enrich=False,
        use_game_tracking=False,
        use_matchups=False,
        use_rookie=False,
    )
    fa = build_causal_features(up_a, repo_root, cfg)
    fb = build_causal_features(up_b, repo_root, cfg)

    cutoff_ord = cutoff_date.toordinal()
    za = fa.lookup_at_day(pids, cutoff_ord)
    zb = fb.lookup_at_day(pids, cutoff_ord)
    # Every player — including the 10 dropped on cutoff_date — must have identical features!
    np.testing.assert_array_equal(za, zb)
    # Later day MUST differ so corruption took effect
    za_later = fa.lookup_at_day(pids, cutoff_ord + 2)
    zb_later = fb.lookup_at_day(pids, cutoff_ord + 2)
    assert not np.allclose(za_later, zb_later)
