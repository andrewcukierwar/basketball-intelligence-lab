"""Unit, holdout-guard, causality, offseason-safety, and attribution tests for PRISM v4 (#1067)."""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

from bil.models.prism.v3_inputs import ALL_SKILLS, PrismV3Sources, PrismV3Store
from bil.models.prism.v4_model import (
    PrismV4Config,
    PrismV4SkillModel,
    build_v4_prior_features,
    run_prism_v4,
)

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_prism_v3 import _make_synthetic_store_and_panels  # noqa: E402

REAL_ROWS = Path("/Volumes/Mini SSD/bil-epm2-out/extra5/rows.npz")


def test_v4_holdout_guards() -> None:
    with pytest.raises(ValueError, match="exceeds admissible ceiling"):
        PrismV4Config(phase="dev", max_season_end=2025)
    with pytest.raises(ValueError, match="exceeds admissible ceiling"):
        PrismV4Config(phase="dev", max_season_end=2027)
    with pytest.raises(ValueError, match="exceeds admissible ceiling"):
        PrismV4Config(phase="prefinal", max_season_end=2027)
    assert PrismV4Config(phase="final", max_season_end=2027).max_season_end == 2027


def test_v4_end_to_end_zero_leakage_offseason_safe_and_attribution(tmp_path: Path) -> None:
    """PRISM v4 is invariant to future/same-day corruption, offseason-safe on Opening Day,
    and preserves exact 4-block linear attribution including pre-debut rookies."""
    d_cut = 10_500 + 2 * 365 + 20
    store_clean, dp_clean, ids_clean = _make_synthetic_store_and_panels(tmp_path / "clean")
    store_dirty, dp_dirty, ids_dirty = _make_synthetic_store_and_panels(
        tmp_path / "dirty", corrupt_from_day=d_cut, drop_half_on_day=d_cut
    )

    cfg = PrismV4Config(
        phase="dev",
        first_season_end=2019,
        max_season_end=2021,
        use_company_kept=True,
        dual_horizon_weight_fast=0.65,
        daily_stride_pass1=2,
        daily_stride_pass2=1,
    )
    sm_c = PrismV4SkillModel.fit_walk_forward(store_clean)
    sm_d = PrismV4SkillModel.fit_walk_forward(store_dirty)

    # 1. Stage-1 Expected Skills on d_cut MUST be bit-for-bit identical!
    fc = sm_c.predict_at(ids_clean, d_cut, eval_season=2021)
    fd = sm_d.predict_at(ids_dirty, d_cut, eval_season=2021)
    for sk in ALL_SKILLS:
        np.testing.assert_allclose(fc[sk], fd[sk], atol=1e-10, rtol=0.0)

    # 2. Offseason-safety check: on Opening Day of 2021 (325+ day gap!), returning starters
    #    MUST keep full game-count minutes_g40 (~28 MPG) instead of collapsing toward 12!
    open21 = int(store_clean.opening.loc[2021])
    f_open = sm_c.predict_at(ids_clean[:10], open21, eval_season=2021)
    assert float(f_open["minutes_g40"].mean()) > 22.0

    # 3. Full Pass-1 + Pass-2 dual-horizon PRISM v4 ratings on day <= d_cut MUST be identical!
    res_c = run_prism_v4(
        store_clean, cfg, [2021], skill_model=sm_c, day_pieces_by_season=dp_clean, all_ids=ids_clean
    )
    res_d = run_prism_v4(
        store_dirty, cfg, [2021], skill_model=sm_d, day_pieces_by_season=dp_dirty, all_ids=ids_dirty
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

    # 4. Ratings strictly AFTER d_cut MUST diverge!
    post = rc[rc["day"] > d_cut].merge(
        rd[rd["day"] > d_cut], on=["day", "player_id"], suffixes=("_c", "_d")
    )
    assert float(np.max(np.abs(post["off_c"] - post["off_d"]))) > 0.1

    # 5. Exact 4-block attribution on every row (including pre-debut rookies 1029, 1030!)
    sum_o = (
        rc["off_blk_skills"]
        + rc["off_blk_counts"]
        + rc["off_blk_matchups"]
        + rc["off_blk_company"]
        - rc["off_center"]
    )
    sum_d = (
        rc["def_blk_skills"]
        + rc["def_blk_counts"]
        + rc["def_blk_matchups"]
        + rc["def_blk_company"]
        - rc["def_center"]
    )
    np.testing.assert_allclose(rc["off_prior"], sum_o, atol=1e-10)
    np.testing.assert_allclose(rc["def_prior"], sum_d, atol=1e-10)
    np.testing.assert_allclose(rc["off"], rc["off_prior"] + rc["off_rapm"], atol=1e-10)
    np.testing.assert_allclose(rc["def"], rc["def_prior"] + rc["def_rapm"], atol=1e-10)

    r_open = rc[(rc["day"] == rc["day"].min()) & (rc["player_id"].isin([1029, 1030]))]
    assert len(r_open) == 2
    assert np.allclose(r_open["off_rapm"].to_numpy(), 0.0)
    assert np.allclose(r_open["def_rapm"].to_numpy(), 0.0)
    assert abs(float(r_open["off_prior"].iloc[0] - r_open["off_prior"].iloc[1])) > 1e-4


@pytest.mark.skipif(not REAL_ROWS.exists(), reason="Real extra5/rows.npz not present")
def test_v4_real_data_no_duplicate_prior_columns() -> None:
    cfg = PrismV4Config(
        phase="dev", first_season_end=2019, max_season_end=2021, use_company_kept=False
    )
    store = PrismV3Store(PrismV3Sources(), cfg.to_store_config())
    sm = PrismV4SkillModel.fit_walk_forward(store)
    d21 = int(store.day[store.season == 2021].max())
    pids = np.unique(store.player[store.season == 2021])
    z_mat, spec, _ = build_v4_prior_features(
        store, sm, pids, d21, eval_season=2021, include_company=False
    )
    assert np.isfinite(z_mat).all()
    stds = z_mat.std(axis=0)
    active = np.flatnonzero(stds > 1e-9)
    zn = (z_mat[:, active] - z_mat[:, active].mean(axis=0)) / stds[active]
    corr = (zn.T @ zn) / len(zn)
    np.fill_diagonal(corr, 0.0)
    max_corr = float(np.max(np.abs(corr)))
    if max_corr > 0.9999:
        i_m, j_m = np.unravel_index(int(np.argmax(np.abs(corr))), corr.shape)
        pytest.fail(
            f"Duplicate V4 prior columns: {spec.feature_names[active[i_m]]} vs "
            f"{spec.feature_names[active[j_m]]} (r={max_corr:.6f})"
        )
