"""Unit, holdout-guard, causality, and attribution tests for PRISM v3 (#1067)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd  # type: ignore[import-untyped]
import pytest

from bil.models import epm_daily as ed
from bil.models.prism.v3_eval import prepare_eval_context
from bil.models.prism.v3_inputs import (
    ALL_SKILLS,
    EPOCH_1990,
    PrismV3Config,
    PrismV3Sources,
    PrismV3Store,
    causal_unit_scale,
)
from bil.models.prism.v3_skills import PrismV3SkillModel
from bil.models.prism.v3_solver import (
    build_prior_features,
    run_prism_v3,
)

REAL_ROWS = Path("/Volumes/Mini SSD/bil-epm2-out/extra5/rows.npz")


def test_holdout_guards_reject_disallowed_seasons() -> None:
    """Every PRISM v3 entry point rejects seasons beyond the active EvalPhase."""
    with pytest.raises(ValueError, match="exceeds admissible ceiling"):
        PrismV3Config(phase="dev", max_season_end=2025)
    with pytest.raises(ValueError, match="exceeds admissible ceiling"):
        PrismV3Config(phase="dev", max_season_end=2027)
    with pytest.raises(ValueError, match="exceeds admissible ceiling"):
        PrismV3Config(phase="prefinal", max_season_end=2027)
    with pytest.raises(ValueError, match="exceeds admissible ceiling"):
        prepare_eval_context(phase="dev", max_season_end=2027)
    with pytest.raises(ValueError, match="exceeds admissible ceiling"):
        prepare_eval_context(phase="prefinal", max_season_end=2027)

    # Admissible configs construct cleanly
    assert PrismV3Config(phase="dev", max_season_end=2024).max_season_end == 2024
    assert PrismV3Config(phase="prefinal", max_season_end=2026).max_season_end == 2026
    assert PrismV3Config(phase="final", max_season_end=2027).max_season_end == 2027


def test_causal_unit_scale_future_invariance_and_correction() -> None:
    """causal_unit_scale never peeks at day >= d and corrects a 2x feed shift causally."""
    rng = np.random.default_rng(7)
    # 2 seasons, 40 days each, 20 rows/day; Season 2 feed counts at 2.0x Season 1 rate
    days_s1 = np.repeat(np.arange(100, 140, dtype=np.int64), 20)
    days_s2 = np.repeat(np.arange(460, 500, dtype=np.int64), 20)
    day = np.concatenate([days_s1, days_s2])
    season = np.concatenate([np.full(len(days_s1), 2020), np.full(len(days_s2), 2021)])
    den = rng.uniform(20.0, 60.0, size=len(day))
    num = np.where(season == 2020, 0.20 * den, 0.40 * den)

    sc_base = causal_unit_scale(num, den, day, season, prior_games_den=2_000.0)

    # Corrupt all rows strictly AFTER day 480 (10x spike!)
    num_corrupt = num.copy()
    num_corrupt[day > 480] *= 10.0
    sc_corrupt = causal_unit_scale(num_corrupt, den, day, season, prior_games_den=2_000.0)

    # Every row on day <= 480 MUST be bit-for-bit identical!
    np.testing.assert_array_equal(sc_base[day <= 480], sc_corrupt[day <= 480])
    # Rows after day 480 MUST reflect the new data
    assert not np.allclose(sc_base[day > 485], sc_corrupt[day > 485])

    # Late in Season 2, rescaled rate should converge close to Season 1's 0.20 rate
    late_ratio = float(sc_base[day >= 490].sum() / den[day >= 490].sum())
    assert abs(late_ratio - 0.20) < 0.03


def _make_synthetic_store_and_panels(
    tmp_path: Path,
    *,
    corrupt_from_day: int | None = None,
    drop_half_on_day: int | None = None,
) -> tuple[PrismV3Store, dict[int, dict[int, ed.Day]], np.ndarray]:
    """Create a self-contained 3-season synthetic rows.npz + panels store for leak testing."""
    rng = np.random.default_rng(1067)
    n_players = 30
    pids = np.arange(1001, 1001 + n_players, dtype=np.int64)
    # Last 4 players are 2021 rookies (never play in 2019-20; 2 stay pre-debut on d_cut!)
    true_o = rng.normal(0.0, 2.5, size=n_players)
    true_d = rng.normal(0.0, 2.0, size=n_players)
    traits_p = rng.normal(0.0, 1.0, size=(n_players, 12))
    traits_p[:, 7:] = 0.0
    born_day = 10_000 - rng.integers(20, 34, size=n_players) * 365

    rows_list: list[dict[str, object]] = []
    panels_dir = tmp_path / "panels"
    panels_dir.mkdir(parents=True, exist_ok=True)

    gid = 1
    for s_idx, season_end in enumerate((2019, 2020, 2021)):
        base_day = 10_500 + s_idx * 365
        panel_days: list[int] = []
        panel_off: list[np.ndarray] = []
        panel_def: list[np.ndarray] = []
        panel_y: list[np.ndarray] = []
        panel_ctx: list[np.ndarray] = []
        panel_reg: list[bool] = []

        active_pool = pids[:26] if season_end < 2021 else pids[:28]
        for g_day_off in range(0, 40, 2):
            d = base_day + g_day_off
            perm = rng.permutation(active_pool)
            home_p = perm[:10]
            away_p = perm[10:20]
            gid += 1
            for side_i, (tm_id, opp_id, roster_p, is_h) in enumerate(
                [(1, 2, home_p, 1.0), (2, 1, away_p, 0.0)]
            ):
                for slot_i, pid in enumerate(roster_p):
                    p_i = int(pid - 1001)
                    played = True
                    if drop_half_on_day is not None and d == drop_half_on_day and slot_i >= 5:
                        played = False
                    # Emit roster row (m=0 if DNP on d_cut) so rostered_on_window stays identical
                    m_val = 28.0 if (played and slot_i < 8) else 0.0
                    mult = 5.0 if (corrupt_from_day is not None and d >= corrupt_from_day) else 1.0
                    off_p = 55.0 if m_val > 0 else 0.0
                    dfn_p = 55.0 if m_val > 0 else 0.0
                    t_row = traits_p[p_i].copy()
                    since_s = max(0, season_end - (2021 if p_i >= 26 else 2019))
                    t_row[7] = 1.0 if since_s == 0 else 0.0
                    t_row[8] = 1.0 if since_s == 1 else 0.0
                    t_row[9] = float(np.log1p(since_s) - 1.5)
                    rows_list.append(
                        {
                            "player": int(pid),
                            "day": int(d),
                            "season": int(season_end),
                            "game": int(gid),
                            "team": int(tm_id),
                            "opponent": int(opp_id),
                            "home": is_h,
                            "playoffs": 0.0,
                            "m": m_val,
                            "age": (d - born_day[p_i]) / 365.25,
                            "traits": t_row,
                            "n_two_rate": 6.0 * mult if m_val > 0 else 0.0,
                            "d_two_rate": off_p,
                            "n_two_pct": 3.2 * mult if m_val > 0 else 0.0,
                            "d_two_pct": 6.0 * mult if m_val > 0 else 0.0,
                            "n_three_rate": 4.0 * mult if m_val > 0 else 0.0,
                            "d_three_rate": off_p,
                            "n_three_pct": 1.4 * mult if m_val > 0 else 0.0,
                            "d_three_pct": 4.0 * mult if m_val > 0 else 0.0,
                            "n_ft_rate": 2.5 * mult if m_val > 0 else 0.0,
                            "d_ft_rate": off_p,
                            "n_ft_pct": 2.0 * mult if m_val > 0 else 0.0,
                            "d_ft_pct": 2.5 * mult if m_val > 0 else 0.0,
                            "n_oreb_rate": 1.2 * mult if m_val > 0 else 0.0,
                            "d_oreb_rate": off_p,
                            "n_dreb_rate": 4.0 * mult if m_val > 0 else 0.0,
                            "d_dreb_rate": dfn_p,
                            "n_assists": (2.5 + 0.3 * true_o[p_i]) * mult if m_val > 0 else 0.0,
                            "d_assists": off_p,
                            "n_turnovers": 1.5 * mult if m_val > 0 else 0.0,
                            "d_turnovers": off_p,
                            "n_steals": (0.8 + 0.1 * true_d[p_i]) * mult if m_val > 0 else 0.0,
                            "d_steals": dfn_p,
                            "n_blocks": max(0.2, 0.7 + 0.2 * true_d[p_i]) * mult
                            if m_val > 0
                            else 0.0,
                            "d_blocks": dfn_p,
                            "n_rim_rate": 2.0 * mult if m_val > 0 else 0.0,
                            "d_rim_rate": off_p,
                            "n_rim_pct": 1.3 * mult if m_val > 0 else 0.0,
                            "d_rim_pct": 2.0 * mult if m_val > 0 else 0.0,
                            "n_mid_rate": 2.0 * mult if m_val > 0 else 0.0,
                            "d_mid_rate": off_p,
                            "n_mid_pct": 0.9 * mult if m_val > 0 else 0.0,
                            "d_mid_pct": 2.0 * mult if m_val > 0 else 0.0,
                            "n_fouls": 2.0 * mult if m_val > 0 else 0.0,
                            "d_fouls": dfn_p,
                        }
                    )

            # Also add 2 pre-debut rookies (1029, 1030) to 2021 roster with m=0 so they never play
            if season_end == 2021 and g_day_off == 0:
                for p_i in (28, 29):
                    t_row = traits_p[p_i].copy()
                    t_row[0] = 1.5 if p_i == 28 else -1.5
                    t_row[5] = 2.0 if p_i == 28 else -2.0
                    t_row[7] = 1.0
                    t_row[9] = -1.5
                    rows_list.append(
                        {
                            "player": int(pids[p_i]),
                            "day": int(d),
                            "season": int(season_end),
                            "game": int(gid),
                            "team": 1,
                            "opponent": 2,
                            "home": 1.0,
                            "playoffs": 0.0,
                            "m": 0.0,
                            "age": 19.5,
                            "traits": t_row,
                            **{
                                f"{k}_{nm}": 0.0
                                for nm in (
                                    "two_rate",
                                    "two_pct",
                                    "three_rate",
                                    "three_pct",
                                    "ft_rate",
                                    "ft_pct",
                                    "oreb_rate",
                                    "dreb_rate",
                                    "assists",
                                    "turnovers",
                                    "steals",
                                    "blocks",
                                    "rim_rate",
                                    "rim_pct",
                                    "mid_rate",
                                    "mid_pct",
                                    "fouls",
                                )
                                for k in ("n", "d")
                            },
                        }
                    )

            # Generate 40 possessions per game (home off vs away def and vice versa)
            for o5, d5, is_h in ((home_p[:5], away_p[:5], 1.0), (away_p[:5], home_p[:5], 0.0)):
                for _ in range(20):
                    oi = o5 - 1001
                    di = d5 - 1001
                    mu_y = 110.0 + 2.5 * (is_h - 0.5) + float(true_o[oi].sum() - true_d[di].sum())
                    if corrupt_from_day is not None and d >= corrupt_from_day:
                        mu_y += 50.0
                    y0 = mu_y + float(rng.normal(0.0, 20.0))
                    y1 = mu_y + float(rng.normal(0.0, 15.0))
                    panel_days.append(d + EPOCH_1990)
                    panel_off.append(o5)
                    panel_def.append(d5)
                    panel_y.append(np.array([y0, y1, y1], dtype=np.float32))
                    panel_ctx.append(np.array([is_h, 0.0], dtype=np.float32))
                    panel_reg.append(True)

        n_p = len(panel_days)
        np.savez(
            panels_dir / f"{season_end - 1}.npz",
            day=np.array(panel_days, dtype=np.int32),
            idx=np.arange(n_p, dtype=np.int64),
            base=np.ones(n_p, dtype=np.float32),
            off=np.asarray(panel_off, dtype=np.int64),
            defn=np.asarray(panel_def, dtype=np.int64),
            Y=np.asarray(panel_y, dtype=np.float32),
            ctx=np.asarray(panel_ctx, dtype=np.float32),
            reg=np.asarray(panel_reg, dtype=bool),
        )

    # Sort rows by (player, day) as rows.npz requires
    rows_list.sort(key=lambda r: (int(r["player"]), int(r["day"])))  # type: ignore[arg-type]
    npz_dict: dict[str, np.ndarray] = {}
    for k in rows_list[0]:
        if k == "traits":
            npz_dict[k] = np.stack([r[k] for r in rows_list]).astype(np.float32)  # type: ignore[arg-type]
        elif k in ("player", "day", "season", "game", "team", "opponent"):
            npz_dict[k] = np.array([r[k] for r in rows_list], dtype=np.int64)
        else:
            npz_dict[k] = np.array([r[k] for r in rows_list], dtype=np.float32)
    rows_p = tmp_path / "rows.npz"
    np.savez(rows_p, **npz_dict)

    # Create synthetic enrich_v2_2027.parquet to test enrichment causality (no backdating leak!)
    enrich_rows: list[dict[str, object]] = []
    from bil.models.prism.v3_inputs import ENRICH_PRENBA_COLS, ENRICH_PRIOR_TRACKING_COLS

    enr_cols = [*ENRICH_PRENBA_COLS, *(c for c, _ in ENRICH_PRIOR_TRACKING_COLS)]
    for s_idx, season_end in enumerate((2019, 2020, 2021)):
        base_day = 10_500 + s_idx * 365
        for p_i in range(n_players):
            pid = int(pids[p_i])
            # Player 27 is a late call-up in 2021 whose first enrich row appears ON/AFTER d_cut!
            if season_end == 2021 and p_i == 27:
                e_day = int(corrupt_from_day) if corrupt_from_day is not None else (base_day + 20)
            else:
                e_day = base_day
            is_corrupt_e = corrupt_from_day is not None and e_day >= corrupt_from_day
            val_scale = 50.0 if is_corrupt_e else 1.0
            row_e: dict[str, object] = {
                "season_end": season_end,
                "player_id": pid,
                "game_date": pd.Timestamp("1990-01-01") + pd.Timedelta(days=e_day),
            }
            for ci, cname in enumerate(enr_cols):
                row_e[cname] = float(val_scale * (0.5 + ((p_i + ci) % 7) * 0.2))
            enrich_rows.append(row_e)
    pd.DataFrame(enrich_rows).to_parquet(tmp_path / "enrich_v2_2027.parquet", index=False)

    missing = tmp_path / "nonexistent"
    sources = PrismV3Sources(
        rows_path=rows_p,
        panels_dir=panels_dir,
        plays_path=missing,
        pairs_path=missing,
        hustle_path=missing,
        late_tracking_dir=missing,
        contracts_path=missing,
        upstream_dir=tmp_path,
    )
    cfg = PrismV3Config(
        phase="dev",
        first_season_end=2019,
        max_season_end=2021,
        use_company_kept=True,
        use_enrich_block=True,
        daily_stride_pass1=2,
        daily_stride_pass2=1,
    )
    store = PrismV3Store(sources, cfg)
    ids_u = store.all_panel_player_ids()
    dp_map = {y: store.load_season_panel_days(y, ids_u) for y in (2019, 2020, 2021)}
    return store, dp_map, ids_u


def test_end_to_end_zero_leakage_and_attribution(tmp_path: Path) -> None:
    """Full Pass1+Pass2 pipeline is invariant to future corruption & same-day participation."""
    d_cut = 10_500 + 2 * 365 + 20  # Mid-2021 cutoff day
    store_clean, dp_clean, ids_clean = _make_synthetic_store_and_panels(tmp_path / "clean")
    store_dirty, dp_dirty, ids_dirty = _make_synthetic_store_and_panels(
        tmp_path / "dirty", corrupt_from_day=d_cut, drop_half_on_day=d_cut
    )

    sm_clean = PrismV3SkillModel.fit_walk_forward(store_clean)
    sm_dirty = PrismV3SkillModel.fit_walk_forward(store_dirty)

    # 1. Stage-1 Expected Skills on d_cut MUST be identical (zero same-day or future leak!)
    f_c = sm_clean.predict_at(ids_clean, d_cut, eval_season=2021, use_tonight=False)
    f_d = sm_dirty.predict_at(ids_dirty, d_cut, eval_season=2021, use_tonight=False)
    for sk in ALL_SKILLS:
        np.testing.assert_allclose(f_c[sk], f_d[sk], atol=1e-10, rtol=0.0)

    # 2. Full Pass-1 + Pass-2 PRISM v3 ratings on day <= d_cut MUST be identical!
    res_c = run_prism_v3(
        store_clean, [2021], skill_model=sm_clean, day_pieces_by_season=dp_clean, all_ids=ids_clean
    )
    res_d = run_prism_v3(
        store_dirty, [2021], skill_model=sm_dirty, day_pieces_by_season=dp_dirty, all_ids=ids_dirty
    )
    rc = res_c.ratings.sort_values(["day", "player_id"]).reset_index(drop=True)
    rd = res_d.ratings.sort_values(["day", "player_id"]).reset_index(drop=True)

    pre_c = rc[rc["day"] <= d_cut].reset_index(drop=True)
    pre_d = rd[rd["day"] <= d_cut].reset_index(drop=True)
    np.testing.assert_array_equal(pre_c["player_id"].to_numpy(), pre_d["player_id"].to_numpy())
    np.testing.assert_array_equal(pre_c["day"].to_numpy(), pre_d["day"].to_numpy())
    for col in ("off", "def", "off_prior", "def_prior", "off_rapm", "def_rapm"):
        np.testing.assert_allclose(
            pre_c[col].to_numpy(), pre_d[col].to_numpy(), atol=1e-9, rtol=0.0
        )

    # 3. Ratings strictly AFTER d_cut MUST diverge (proving corruption took effect!)
    post_c = rc[rc["day"] > d_cut]
    post_d = rd[rd["day"] > d_cut]
    merged = post_c.merge(post_d, on=["day", "player_id"], suffixes=("_c", "_d"))
    assert float(np.max(np.abs(merged["off_c"] - merged["off_d"]))) > 0.1

    # 4. Exact 5-block attribution on EVERY row (including pre-debut rookies 1029 & 1030!)
    sum_o = (
        rc["off_blk_skills"]
        + rc["off_blk_counts"]
        + rc["off_blk_matchups"]
        + rc["off_blk_enrich"]
        + rc["off_blk_company"]
        - rc["off_center"]
    )
    sum_d = (
        rc["def_blk_skills"]
        + rc["def_blk_counts"]
        + rc["def_blk_matchups"]
        + rc["def_blk_enrich"]
        + rc["def_blk_company"]
        - rc["def_center"]
    )
    np.testing.assert_allclose(rc["off_prior"], sum_o, atol=1e-10)
    np.testing.assert_allclose(rc["def_prior"], sum_d, atol=1e-10)
    np.testing.assert_allclose(rc["off"], rc["off_prior"] + rc["off_rapm"], atol=1e-10)
    np.testing.assert_allclose(rc["def"], rc["def_prior"] + rc["def_rapm"], atol=1e-10)

    # 5. Pre-debut rookies (1029 vs 1030) are emitted with zero RAPM & distinct draft/size priors!
    r_open = rc[(rc["day"] == rc["day"].min()) & (rc["player_id"].isin([1029, 1030]))]
    assert len(r_open) == 2
    assert np.allclose(r_open["off_rapm"].to_numpy(), 0.0)
    assert np.allclose(r_open["def_rapm"].to_numpy(), 0.0)
    assert abs(float(r_open["off_prior"].iloc[0] - r_open["off_prior"].iloc[1])) > 1e-4


@pytest.mark.skipif(not REAL_ROWS.exists(), reason="Real extra5/rows.npz not present")
def test_real_data_no_duplicate_prior_columns() -> None:
    """No two active prior columns on real 2021 data are identical (guards against v2 bug)."""
    cfg = PrismV3Config(
        phase="dev", first_season_end=2019, max_season_end=2021, use_company_kept=False
    )
    store = PrismV3Store(PrismV3Sources(), cfg)
    sm = PrismV3SkillModel.fit_walk_forward(store)
    d21 = int(store.day[store.season == 2021].max())
    pids = np.unique(store.player[store.season == 2021])
    z_mat, spec, _ = build_prior_features(
        store, sm, pids, d21, eval_season=2021, include_company=False
    )
    assert np.isfinite(z_mat).all()
    # Check active non-constant columns have no exact correlation == 1.0 duplicates
    stds = z_mat.std(axis=0)
    active = np.flatnonzero(stds > 1e-9)
    zn = (z_mat[:, active] - z_mat[:, active].mean(axis=0)) / stds[active]
    corr = (zn.T @ zn) / len(zn)
    np.fill_diagonal(corr, 0.0)
    max_corr = float(np.max(np.abs(corr)))
    if max_corr > 0.9999:
        i_m, j_m = np.unravel_index(int(np.argmax(np.abs(corr))), corr.shape)
        pytest.fail(
            f"Duplicate prior columns detected: {spec.feature_names[active[i_m]]} vs "
            f"{spec.feature_names[active[j_m]]} (r={max_corr:.6f})"
        )
