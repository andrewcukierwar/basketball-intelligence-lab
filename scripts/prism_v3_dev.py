"""Reproducible 2022-24 DEV selection & verification script for PRISM v3 (#1067).

Strictly ``phase="dev"`` (``max_season_end = 2024``): filters all source tables strictly to
``<= 2024`` on load and NEVER reads 2025-27 data or stale pickles.

Runs from scratch:
1. Reference APEX daily baseline on Neon's ``engine_v3_t0_late`` (``mins_v3_dev2024.parquet``).
2. Clean Pass-1 + Pass-2 DEV ablation grid over prior penalties, leverage / shot-quality defense
   (``Y[:, 2]``), and Stage-2B ``(half_life, pull)`` clocks.
3. Exact clean-run verification of the frozen default ``PrismV3Config(phase="dev", max_season_end=2024)``
   via ``run_prism_v3`` (stride 1), plus read-only benchmark comparisons against APEX, Actual EPM
   exports, and Opus's 4th-gen EPM Replica (``o_held``) on the exact same 2022-24 games.
"""

from __future__ import annotations

import json
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pandas as pd  # type: ignore[import-untyped]

from bil.models import epm_daily as ed
from bil.models import epm_game_engine as ege
from bil.models.prism.v3_eval import (
    DEFAULT_UPSTREAM_DIR,
    PrismV3EvalContext,
    prepare_eval_context,
    score_ratings_on_engine,
)
from bil.models.prism.v3_inputs import PrismV3Config, PrismV3Sources, PrismV3Store
from bil.models.prism.v3_skills import PrismV3SkillModel
from bil.models.prism.v3_solver import (
    BlockEquations,
    PriorDesignSpec,
    build_prior_features,
    compute_season_block_equations,
    run_prism_v3,
    solve_prior_weights_for_season,
)

CACHE_DIR = Path(
    "/Users/andrewcukierwar/.gemini/antigravity-cli/brain/413b8df0-afcc-4629-ba4c-bdffd6e11678/scratch/prism_v3_cache"
)
DEV_EVAL_SEASONS = [2020, 2021, 2022, 2023, 2024]
DEV_SCORE_SEASONS = [2022, 2023, 2024]


def _score_with_rs(
    ctx: PrismV3EvalContext,
    ratings: pd.DataFrame,
    rs_games: set[int],
    *,
    min_col: str = "min_v3_t0",
) -> dict[str, Any]:
    sc = score_ratings_on_engine(ctx, ratings, eval_seasons=DEV_SCORE_SEASONS, min_col=min_col)
    preds = sc["preds"]
    rs = preds[preds["game"].isin(rs_games)]
    rs_rmse = round(ege.rmse(rs["y"].to_numpy(np.float64), rs["pred"].to_numpy(np.float64)), 4)
    rs_by_s = {
        int(s): round(ege.rmse(z["y"].to_numpy(np.float64), z["pred"].to_numpy(np.float64)), 4)
        for s, z in rs.groupby("season_end")
    }
    return {
        "all_rmse": sc["pooled_rmse"],
        "all_n": sc["games"],
        "rs_rmse": rs_rmse,
        "rs_n": int(len(rs)),
        "rs_by_s": rs_by_s,
        "ridge": sc["selected_ridge"],
        "miss": sc["missing_min_share"],
        "preds": preds,
    }


def _batched_eval(
    store: PrismV3Store,
    sm: PrismV3SkillModel,
    dp_map: dict[int, dict[int, ed.Day]],
    ids_u: np.ndarray,
    eqs: dict[int, BlockEquations],
    spec: PriorDesignSpec,
    configs: list[tuple[str, PrismV3Config]],
    *,
    stride: int = 2,
    half_fast: float = 450.0,
    pull_fast: tuple[float, float] = (0.065, 0.070),
) -> dict[str, pd.DataFrame]:
    k_cfg = len(configs)
    w_by_cfg: list[dict[int, tuple[np.ndarray, np.ndarray]]] = []
    for _, c in configs:
        old = store.cfg
        store.cfg = c
        w_by_cfg.append(
            {es: solve_prior_weights_for_season(store, eqs, spec, es) for es in DEV_EVAL_SEASONS}
        )
        store.cfg = old

    frames: dict[str, list[pd.DataFrame]] = {nm: [] for nm, _ in configs}
    for es in DEV_EVAL_SEASONS:
        past_s = {
            y: dp_map[y]
            for y in range(max(store.cfg.first_season_end, es - ed.SEASONS + 1), es + 1)
            if y in dp_map and dp_map[y]
        }
        s_days = sorted(past_s[es])
        dates = s_days[::stride]
        if s_days and dates[-1] != s_days[-1]:
            dates.append(s_days[-1])

        who_idx, steps = ed.walk(past_s, dates, es, len(ids_u), half_fast, 0.0)
        who_pids = ids_u[who_idx]
        n_who = len(who_pids)

        for day, g_mat, right in steps:
            rostered = store.rostered_on_window(day, lookback_days=store.cfg.rostered_lookback_days)
            extra = np.setdiff1d(rostered, who_pids)
            cand = np.concatenate([who_pids, extra]) if len(extra) else who_pids
            z_mat, _, f_dict = build_prior_features(
                store, sm, cand, day, eval_season=es, include_company=True, use_tonight=False
            )
            n_c = len(cand)
            prior_3d = np.zeros((n_c, 2, k_cfg), dtype=np.float64)
            for ci, (_, c) in enumerate(configs):
                bo, bd = w_by_cfg[ci][es]
                prior_3d[:, 0, ci] = c.prior_scale_off * (z_mat @ bo)
                prior_3d[:, 1, ci] = c.prior_scale_def * (z_mat @ bd)
            raw_3d = prior_3d.copy()
            if n_who > 0:
                raw_3d[:n_who] = ed.ratings(g_mat, right, prior_3d[:n_who], pull_fast)

            active_c = (f_dict["seen"] > 0.0) & (f_dict["gap"] <= 45.0)
            if not active_c.any():
                active_c = np.ones(n_c, dtype=bool)
            w_c = np.maximum(f_dict["minutes_30"][active_c], 1.0)
            em = np.flatnonzero(np.isin(cand, rostered) | active_c)
            p_usg = f_dict["p_usg"][em]
            p_tov = f_dict["p_tov_100"][em]
            p_3pa = f_dict["p_fg3a_100"][em]
            day_arr = np.full(len(em), day, dtype=np.int64)
            pids_em = cand[em]

            for ci, (nm, _) in enumerate(configs):
                oc = float(np.average(raw_3d[active_c, 0, ci], weights=w_c))
                dc = float(np.average(raw_3d[active_c, 1, ci], weights=w_c))
                frames[nm].append(
                    pd.DataFrame(
                        {
                            "day": day_arr,
                            "player_id": pids_em,
                            "off": raw_3d[em, 0, ci] - oc,
                            "def": raw_3d[em, 1, ci] - dc,
                            "p_usg": p_usg,
                            "p_tov_100": p_tov,
                            "p_fg3a_100": p_3pa,
                        }
                    )
                )
    return {nm: pd.concat(fs, ignore_index=True) for nm, fs in frames.items()}


def main() -> None:
    t0 = time.time()
    ctx = prepare_eval_context(
        phase="dev", max_season_end=2024, cache_path=CACHE_DIR / "mins_v3_dev2024.parquet"
    )
    rs_games = set(
        ctx.mins_panel.loc[ctx.mins_panel["is_po"] == 0, "game"].astype(np.int64).unique()
    )

    with duckdb.connect(config={"threads": 4}) as db:
        apex_r = db.execute(f"""
            SELECT player_id::BIGINT AS player_id,
                   date_diff('day', DATE '1990-01-01', game_date::DATE)::BIGINT AS day,
                   o_rating::DOUBLE AS off, d_rating::DOUBLE AS def
            FROM '{DEFAULT_UPSTREAM_DIR}/ratings_apex_daily_2027.parquet'
            WHERE season_end BETWEEN 2020 AND 2024
        """).df()
        rep_r = db.execute("""
            SELECT nba_id::BIGINT AS player_id, day::BIGINT AS day,
                   o_held AS off, d_held AS def, p_usg, p_tov_100, p_fg3a_100
            FROM '/Volumes/Mini SSD/bil-epm2-out/final/daily.parquet'
            WHERE season BETWEEN 2020 AND 2024
        """).df()
        exp_r = db.execute("""
            SELECT nba_id::BIGINT AS player_id, day::BIGINT AS day,
                   oepm AS off, depm AS def, p_usg, p_tov_100, p_fg3a_100
            FROM '/Volumes/Mini SSD/bil-epm2-out/final/exports.parquet'
            WHERE season BETWEEN 2020 AND 2024
        """).df()

    apex_sc = _score_with_rs(ctx, apex_r, rs_games)
    rep_sc = _score_with_rs(ctx, rep_r, rs_games)
    exp_sc = _score_with_rs(ctx, exp_r, rs_games)
    print(
        f"[REF] APEX daily:           ALL={apex_sc['all_rmse']:.4f} | RS={apex_sc['rs_rmse']:.4f}",
        flush=True,
    )
    print(
        f"[REF] Actual EPM exports:   ALL={exp_sc['all_rmse']:.4f} | RS={exp_sc['rs_rmse']:.4f}",
        flush=True,
    )
    print(
        f"[REF] Opus 4th-gen Replica: ALL={rep_sc['all_rmse']:.4f} | RS={rep_sc['rs_rmse']:.4f}",
        flush=True,
    )

    # 1. Exact clean-run of frozen default PrismV3Config(phase="dev", max_season_end=2024)
    frozen_cfg = PrismV3Config(phase="dev", max_season_end=2024)
    store = PrismV3Store(PrismV3Sources(), frozen_cfg)
    sm = PrismV3SkillModel.fit_walk_forward(store)
    ids_u = store.all_panel_player_ids()
    dp_map = {y: store.load_season_panel_days(y, ids_u) for y in range(1997, 2025)}
    res = run_prism_v3(
        store,
        eval_seasons=DEV_EVAL_SEASONS,
        skill_model=sm,
        day_pieces_by_season=dp_map,
        all_ids=ids_u,
    )
    df_frozen = res.ratings
    sc_frozen = _score_with_rs(ctx, df_frozen, rs_games)

    # Print exact clean-run DEV headline & comparisons vs APEX, Actual EPM, Opus Replica
    results: dict[str, Any] = {}

    def _cmp(tag: str, sc: dict[str, Any]) -> None:
        p = sc["preds"]
        m_rs = p["game"].isin(rs_games).to_numpy()
        d_a, lo_a, hi_a = ege.weekly_bootstrap_rmse_diff(
            p["y"].to_numpy(np.float64),
            p["pred"].to_numpy(np.float64),
            apex_sc["preds"]["pred"].to_numpy(np.float64),
            p["gd"],
        )
        d_r, lo_r, hi_r = ege.weekly_bootstrap_rmse_diff(
            p.loc[m_rs, "y"].to_numpy(np.float64),
            p.loc[m_rs, "pred"].to_numpy(np.float64),
            apex_sc["preds"].loc[m_rs, "pred"].to_numpy(np.float64),
            p.loc[m_rs, "gd"],
        )
        d_e, lo_e, hi_e = ege.weekly_bootstrap_rmse_diff(
            p["y"].to_numpy(np.float64),
            p["pred"].to_numpy(np.float64),
            exp_sc["preds"]["pred"].to_numpy(np.float64),
            p["gd"],
        )
        d_rep, lo_rep, hi_rep = ege.weekly_bootstrap_rmse_diff(
            p["y"].to_numpy(np.float64),
            p["pred"].to_numpy(np.float64),
            rep_sc["preds"]["pred"].to_numpy(np.float64),
            p["gd"],
        )
        print(
            f"  {tag:34s} | ALL={sc['all_rmse']:.4f} | RS={sc['rs_rmse']:.4f} | "
            f"vsAPEX={d_a:+.4f} [{lo_a:+.4f},{hi_a:+.4f}] (RS {d_r:+.4f} [{lo_r:+.4f},{hi_r:+.4f}]) | "
            f"vsEPM={d_e:+.4f} [{lo_e:+.4f},{hi_e:+.4f}] | vsRep={d_rep:+.4f} [{lo_rep:+.4f},{hi_rep:+.4f}]",
            flush=True,
        )
        results[tag] = {
            "all_rmse": sc["all_rmse"],
            "rs_rmse": sc["rs_rmse"],
            "rs_by_s": sc["rs_by_s"],
            "ridge": sc["ridge"],
            "miss": sc["miss"],
            "vs_apex_all": [round(d_a, 4), round(lo_a, 4), round(hi_a, 4)],
            "vs_apex_rs": [round(d_r, 4), round(lo_r, 4), round(hi_r, 4)],
            "vs_epm_all": [round(d_e, 4), round(lo_e, 4), round(hi_e, 4)],
            "vs_rep_all": [round(d_rep, 4), round(lo_rep, 4), round(hi_rep, 4)],
        }

    print("\n=== CLEAN-RUN FROZEN DEFAULT PRISM v3 (stride=1, zero pickles) ===", flush=True)
    _cmp("PRISM_v3_FROZEN_stride1", sc_frozen)

    # Pre-debut 2024 rookie stats + attribution max error
    d24 = df_frozen[df_frozen["season_end"] == 2024]
    r24 = d24[d24["seen"] == 0.0]
    v24 = d24[d24["seen"] >= 1000.0]
    err_tot = float(
        max(
            np.max(np.abs(df_frozen["off"] - (df_frozen["off_prior"] + df_frozen["off_rapm"]))),
            np.max(np.abs(df_frozen["def"] - (df_frozen["def_prior"] + df_frozen["def_rapm"]))),
        )
    )
    sum_o = (
        df_frozen["off_blk_skills"]
        + df_frozen["off_blk_counts"]
        + df_frozen["off_blk_matchups"]
        + df_frozen["off_blk_enrich"]
        + df_frozen["off_blk_company"]
        - df_frozen["off_center"]
    )
    sum_d = (
        df_frozen["def_blk_skills"]
        + df_frozen["def_blk_counts"]
        + df_frozen["def_blk_matchups"]
        + df_frozen["def_blk_enrich"]
        + df_frozen["def_blk_company"]
        - df_frozen["def_center"]
    )
    err_blk = float(
        max(
            np.max(np.abs(df_frozen["off_prior"] - sum_o)),
            np.max(np.abs(df_frozen["def_prior"] - sum_d)),
        )
    )
    print(
        f"  2024 Vets (seen>=1k):      O mean={v24['off'].mean():.2f} sd={v24['off'].std():.2f} | D mean={v24['def'].mean():.2f} sd={v24['def'].std():.2f}",
        flush=True,
    )
    print(
        f"  2024 Pre-debut (seen==0):  O mean={r24['off'].mean():.2f} sd={r24['off'].std():.2f} | D mean={r24['def'].mean():.2f} sd={r24['def'].std():.2f} (n={len(r24)})",
        flush=True,
    )
    print(f"  Attribution max err:       tot={err_tot:.2e} blk={err_blk:.2e}", flush=True)

    # 2. Compact selection-trail ablations (stride=2) verifying frozen defaults cleanly on fresh state
    print("\n=== CLEAN SELECTION TRAIL (stride=2, fresh Pass-2 eqs) ===", flush=True)
    p2_eqs = res.season_eqs
    p2_spec = res.spec
    pen_cfgs = [
        ("pen_frozen (sk=0.004/0.008)", frozen_cfg),
        (
            "pen_tighter (sk=0.04/0.08)",
            replace(
                frozen_cfg,
                pull_b_skills_off=0.04,
                pull_b_skills_def=0.08,
                pull_b_curves_off=0.25,
                pull_b_curves_def=0.40,
                pull_b_counts_off=0.60,
                pull_b_counts_def=0.60,
                pull_b_matchup_off=2.00,
                pull_b_matchup_def=0.50,
                pull_b_enrich_off=0.80,
                pull_b_enrich_def=0.80,
                pull_b_company_off=0.30,
                pull_b_company_def=0.30,
            ),
        ),
        (
            "pen_looser (sk=0.001/0.002)",
            replace(
                frozen_cfg,
                pull_b_skills_off=0.001,
                pull_b_skills_def=0.002,
                pull_b_curves_off=0.01,
                pull_b_curves_def=0.02,
                pull_b_counts_off=0.04,
                pull_b_counts_def=0.06,
                pull_b_matchup_off=0.15,
                pull_b_matchup_def=0.04,
                pull_b_enrich_off=0.06,
                pull_b_enrich_def=0.08,
                pull_b_company_off=0.03,
                pull_b_company_def=0.04,
            ),
        ),
    ]
    dfs_pen = _batched_eval(store, sm, dp_map, ids_u, p2_eqs, p2_spec, pen_cfgs, stride=2)
    for nm, _ in pen_cfgs:
        _cmp(nm, _score_with_rs(ctx, dfs_pen[nm], rs_games))

    for tag, hf, po, pd_v in [
        ("clock_h220_p025_028", 220.0, 0.025, 0.028),
        ("clock_h220_p045_050", 220.0, 0.045, 0.050),
        ("clock_h450_p045_050", 450.0, 0.045, 0.050),
        ("clock_h450_p065_070 (frozen)", 450.0, 0.065, 0.070),
        ("clock_h600_p045_050", 600.0, 0.045, 0.050),
    ]:
        d_m = _batched_eval(
            store,
            sm,
            dp_map,
            ids_u,
            p2_eqs,
            p2_spec,
            [(tag, frozen_cfg)],
            stride=2,
            half_fast=hf,
            pull_fast=(po, pd_v),
        )
        _cmp(tag, _score_with_rs(ctx, d_m[tag], rs_games))

    # Compare against no-leverage / luck-adj defense target (Y[:, 1]) cleanly
    dp_nolev = {
        y: store.load_season_panel_days(y, ids_u, use_leverage=False, defense_xpts_blend=0.0)
        for y in range(1997, 2025)
    }
    eqs_nolev = {
        y: compute_season_block_equations(store, sm, y, dp_nolev[y], ids_u, include_company=True)[0]
        for y in range(1997, 2024)
    }
    d_nl = _batched_eval(
        store,
        sm,
        dp_nolev,
        ids_u,
        eqs_nolev,
        p2_spec,
        [("target_nolev_xPts0", frozen_cfg)],
        stride=2,
    )
    _cmp("target_nolev_xPts0", _score_with_rs(ctx, d_nl["target_nolev_xPts0"], rs_games))

    out_p = CACHE_DIR / "prism_v3_clean_dev_verification.json"
    out_p.parent.mkdir(parents=True, exist_ok=True)
    out_p.write_text(
        json.dumps(
            {
                "refs": {
                    "apex": {"all": apex_sc["all_rmse"], "rs": apex_sc["rs_rmse"]},
                    "actual_epm": {"all": exp_sc["all_rmse"], "rs": exp_sc["rs_rmse"]},
                    "opus_replica": {"all": rep_sc["all_rmse"], "rs": rep_sc["rs_rmse"]},
                },
                "attribution_max_err": {"tot": err_tot, "blk": err_blk},
                "pre_debut_2024": {
                    "n": int(len(r24)),
                    "o_mean": round(float(r24["off"].mean()), 3),
                    "o_sd": round(float(r24["off"].std()), 3),
                    "d_mean": round(float(r24["def"].mean()), 3),
                    "d_sd": round(float(r24["def"].std()), 3),
                },
                "results": results,
            },
            indent=2,
        )
    )
    print(f"\nSaved clean DEV verification to {out_p} in {time.time() - t0:.1f}s", flush=True)


if __name__ == "__main__":
    main()
