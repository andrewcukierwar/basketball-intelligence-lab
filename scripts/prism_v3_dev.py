"""Strict 2022-24 DEV ablation & calibration suite for PRISM v3 (#1067).

Strictly ``phase="dev"`` (``max_season_end = 2024``): ZERO 2025-27 data ever enters memory.
Evaluates every candidate apples-to-apples against APEX daily on Neon's cached
``minutes_v3_t0`` game engine (reporting BOTH all games ``n=3943`` and RS-only ``n=3690``),
using batched 3D solves in ``bil.models.epm_daily.ratings`` for fast, exact sweeps.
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
    o_col: str = "off",
    d_col: str = "def",
    min_col: str = "min_v3_t0",
) -> dict[str, Any]:
    sc = score_ratings_on_engine(
        ctx, ratings, eval_seasons=DEV_SCORE_SEASONS, min_col=min_col, o_col=o_col, d_col=d_col
    )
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


def _batched_eval_configs(
    store: PrismV3Store,
    sm: PrismV3SkillModel,
    dp_map: dict[int, dict[int, ed.Day]],
    ids_u: np.ndarray,
    eqs: dict[int, BlockEquations],
    spec: PriorDesignSpec,
    configs: list[tuple[str, PrismV3Config]],
    *,
    include_company: bool,
    stride: int = 1,
    half_fast: float = 220.0,
    pull_fast: tuple[float, float] = (0.022, 0.024),
    use_tonight: bool = False,
) -> dict[str, pd.DataFrame]:
    """Evaluate K prior-weight / prior-scale configs simultaneously via batched 3D RAPM solves!"""
    k_cfg = len(configs)
    weights_by_cfg: list[dict[int, tuple[np.ndarray, np.ndarray]]] = []
    for _, c in configs:
        old_cfg = store.cfg
        store.cfg = c
        w_map = {
            es: solve_prior_weights_for_season(store, eqs, spec, es) for es in DEV_EVAL_SEASONS
        }
        store.cfg = old_cfg
        weights_by_cfg.append(w_map)

    frames_by_cfg: dict[str, list[pd.DataFrame]] = {nm: [] for nm, _ in configs}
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
            rostered = store.rostered_on_window(day, lookback_days=45)
            extra = np.setdiff1d(rostered, who_pids)
            cand = np.concatenate([who_pids, extra]) if len(extra) else who_pids
            z_mat, _, f_dict = build_prior_features(
                store,
                sm,
                cand,
                day,
                eval_season=es,
                include_company=include_company,
                use_tonight=use_tonight,
            )
            n_c = len(cand)
            prior_3d = np.zeros((n_c, 2, k_cfg), dtype=np.float64)
            for ci, (_, c) in enumerate(configs):
                bo, bd = weights_by_cfg[ci][es]
                prior_3d[:, 0, ci] = c.prior_scale_off * (z_mat @ bo)
                prior_3d[:, 1, ci] = c.prior_scale_def * (z_mat @ bd)

            raw_3d = prior_3d.copy()
            if n_who > 0:
                raw_3d[:n_who] = ed.ratings(g_mat, right, prior_3d[:n_who], pull_fast)

            active_c = (f_dict["seen"] > 0.0) & (f_dict["gap"] <= 45.0)
            if not active_c.any():
                active_c = np.ones(n_c, dtype=bool)
            w_c = np.maximum(f_dict["minutes_30"][active_c], 1.0)
            emit_mask = np.isin(cand, rostered) | active_c
            em = np.flatnonzero(emit_mask)

            p_usg = f_dict["p_usg"][em]
            p_tov = f_dict["p_tov_100"][em]
            p_3pa = f_dict["p_fg3a_100"][em]
            day_arr = np.full(len(em), day, dtype=np.int64)
            pids_em = cand[em]

            for ci, (nm, _) in enumerate(configs):
                oc = float(np.average(raw_3d[active_c, 0, ci], weights=w_c))
                dc = float(np.average(raw_3d[active_c, 1, ci], weights=w_c))
                frames_by_cfg[nm].append(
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

    return {nm: pd.concat(fs, ignore_index=True) for nm, fs in frames_by_cfg.items()}


def main() -> None:
    t0 = time.time()
    cache_mins = CACHE_DIR / "mins_v3_dev2024.parquet"
    ctx = prepare_eval_context(phase="dev", max_season_end=2024, cache_path=cache_mins)
    rs_games = set(
        ctx.mins_panel.loc[ctx.mins_panel["is_po"] == 0, "game"].astype(np.int64).unique()
    )

    # 0. Apples-to-apples APEX daily baseline on exact same Neon engine_v3_t0_late!
    with duckdb.connect(config={"threads": 4}) as db:
        apex_r = db.execute(f"""
            SELECT player_id::BIGINT AS player_id,
                   date_diff('day', DATE '1990-01-01', game_date::DATE)::BIGINT AS day,
                   o_rating::DOUBLE AS off, d_rating::DOUBLE AS def
            FROM '{DEFAULT_UPSTREAM_DIR}/ratings_apex_daily_2027.parquet'
            WHERE season_end BETWEEN 2020 AND 2024
        """).df()
    apex_sc = _score_with_rs(ctx, apex_r, rs_games)
    print(
        f"[BASELINE] APEX daily on Neon engine_v3_t0_late: ALL={apex_sc['all_rmse']} (n={apex_sc['all_n']}) | RS={apex_sc['rs_rmse']} (n={apex_sc['rs_n']}) by_s={apex_sc['rs_by_s']}",
        flush=True,
    )

    # 1. Load Store, Stage-1 Expected Skills, and Panel Day Pieces ONCE!
    base_cfg = PrismV3Config(phase="dev", max_season_end=2024, use_company_kept=True)
    store = PrismV3Store(PrismV3Sources(), base_cfg)
    sm = PrismV3SkillModel.fit_walk_forward(store)
    ids_u = store.all_panel_player_ids()
    dp_map = {y: store.load_season_panel_days(y, ids_u) for y in range(1997, 2025)}
    print(f"[SETUP] Store + Stage-1 + 28y day_pieces ready in {time.time() - t0:.1f}s", flush=True)

    # Build Pass-1 equations & attach Pass-2 company ONCE
    p1_eqs: dict[int, BlockEquations] = {}
    p1_spec: PriorDesignSpec | None = None
    for y in range(1997, 2024):
        if y in dp_map and dp_map[y]:
            eq_y, spec_y = compute_season_block_equations(
                store, sm, y, dp_map[y], ids_u, include_company=False
            )
            p1_eqs[y] = eq_y
            p1_spec = spec_y
    assert p1_spec is not None

    # Emit Pass-1 stride-6 ratings using mildly regularized defense prior to build clean company-kept
    p1_clean_cfg = replace(
        base_cfg,
        pull_b_skills_def=0.25,
        pull_b_curves_def=1.50,
        pull_b_counts_def=2.50,
        pull_b_matchup_def=2.00,
        pull_b_enrich_def=2.50,
    )
    store.cfg = p1_clean_cfg
    p1_res = run_prism_v3(
        store,
        eval_seasons=list(range(1997, 2025)),
        skill_model=sm,
        day_pieces_by_season=dp_map,
        all_ids=ids_u,
    )
    # Note: run_prism_v3 with use_company_kept=True ALREADY attached Pass-1 company to store!
    # Also compute p2_eqs cleanly from store (which now has company-kept attached!)
    p2_eqs = p1_res.season_eqs
    p2_spec = p1_res.spec
    store.cfg = base_cfg
    print(
        f"[PASS1+2] Equations ready in {time.time() - t0:.1f}s (p2_dim={len(p2_spec.feature_names)})",
        flush=True,
    )

    results: dict[str, Any] = {"apex_baseline": {k: v for k, v in apex_sc.items() if k != "preds"}}

    def _report(name: str, sc: dict[str, Any]) -> None:
        d_all, lo_a, hi_a = ege.weekly_bootstrap_rmse_diff(
            sc["preds"]["y"].to_numpy(np.float64),
            sc["preds"]["pred"].to_numpy(np.float64),
            apex_sc["preds"]["pred"].to_numpy(np.float64),
            sc["preds"]["gd"],
        )
        m_rs = sc["preds"]["game"].isin(rs_games).to_numpy()
        d_rs, lo_r, hi_r = ege.weekly_bootstrap_rmse_diff(
            sc["preds"].loc[m_rs, "y"].to_numpy(np.float64),
            sc["preds"].loc[m_rs, "pred"].to_numpy(np.float64),
            apex_sc["preds"].loc[m_rs, "pred"].to_numpy(np.float64),
            sc["preds"].loc[m_rs, "gd"],
        )
        print(
            f"  {name:34s} | ALL={sc['all_rmse']:.4f} ({d_all:+.4f} [{lo_a:+.4f},{hi_a:+.4f}]) | RS={sc['rs_rmse']:.4f} ({d_rs:+.4f} [{lo_r:+.4f},{hi_r:+.4f}]) | ridge={sc['ridge']}",
            flush=True,
        )
        results[name] = {
            "all_rmse": sc["all_rmse"],
            "rs_rmse": sc["rs_rmse"],
            "rs_by_s": sc["rs_by_s"],
            "vs_apex_all": round(d_all, 4),
            "ci_apex_all": [round(lo_a, 4), round(hi_a, 4)],
            "vs_apex_rs": round(d_rs, 4),
            "ci_apex_rs": [round(lo_r, 4), round(hi_r, 4)],
            "ridge": sc["ridge"],
        }

    # --- SWEEP 1: Stage-2A Prior Regularization & Prior Scale (batched 3D, stride=2) ---
    print("\n=== SWEEP 1: Stage-2A Prior Regularization & O/D Scale (stride=2) ===", flush=True)
    sweep1_cfgs: list[tuple[str, PrismV3Config]] = [
        ("s1_default_loose", base_cfg),
        (
            "s1_mod_pen",
            replace(
                base_cfg,
                pull_b_skills_off=0.06,
                pull_b_skills_def=0.25,
                pull_b_curves_off=0.80,
                pull_b_curves_def=2.00,
                pull_b_counts_off=1.50,
                pull_b_counts_def=3.00,
                pull_b_matchup_off=4.00,
                pull_b_matchup_def=2.00,
                pull_b_enrich_off=2.00,
                pull_b_enrich_def=3.00,
                pull_b_company_off=0.80,
                pull_b_company_def=1.50,
                prior_scale_def=1.0,
            ),
        ),
        (
            "s1_tight_def",
            replace(
                base_cfg,
                pull_b_skills_off=0.08,
                pull_b_skills_def=0.50,
                pull_b_curves_off=1.50,
                pull_b_curves_def=5.00,
                pull_b_counts_off=2.50,
                pull_b_counts_def=6.00,
                pull_b_matchup_off=8.00,
                pull_b_matchup_def=4.00,
                pull_b_enrich_off=4.00,
                pull_b_enrich_def=6.00,
                pull_b_company_off=1.20,
                pull_b_company_def=3.00,
                prior_scale_def=1.0,
            ),
        ),
        (
            "s1_very_tight",
            replace(
                base_cfg,
                pull_b_skills_off=0.15,
                pull_b_skills_def=1.00,
                pull_b_curves_off=4.00,
                pull_b_curves_def=12.0,
                pull_b_counts_off=6.00,
                pull_b_counts_def=15.0,
                pull_b_matchup_off=15.0,
                pull_b_matchup_def=10.0,
                pull_b_enrich_off=10.0,
                pull_b_enrich_def=15.0,
                pull_b_company_off=3.00,
                pull_b_company_def=8.00,
                prior_scale_def=1.0,
            ),
        ),
        (
            "s1_ultra_tight",
            replace(
                base_cfg,
                pull_b_skills_off=0.30,
                pull_b_skills_def=2.00,
                pull_b_curves_off=10.0,
                pull_b_curves_def=30.0,
                pull_b_counts_off=15.0,
                pull_b_counts_def=35.0,
                pull_b_matchup_off=30.0,
                pull_b_matchup_def=20.0,
                pull_b_enrich_off=25.0,
                pull_b_enrich_def=35.0,
                pull_b_company_off=8.00,
                pull_b_company_def=18.0,
                prior_scale_def=1.0,
            ),
        ),
        (
            "s1_tight_def_no_enrich",
            replace(
                base_cfg,
                pull_b_skills_off=0.08,
                pull_b_skills_def=0.50,
                pull_b_curves_off=1.50,
                pull_b_curves_def=5.00,
                pull_b_counts_off=2.50,
                pull_b_counts_def=6.00,
                pull_b_matchup_off=8.00,
                pull_b_matchup_def=4.00,
                pull_b_enrich_off=1e6,
                pull_b_enrich_def=1e6,
                pull_b_company_off=1.20,
                pull_b_company_def=3.00,
                prior_scale_def=1.0,
            ),
        ),
        (
            "s1_tight_def_no_company",
            replace(
                base_cfg,
                pull_b_skills_off=0.08,
                pull_b_skills_def=0.50,
                pull_b_curves_off=1.50,
                pull_b_curves_def=5.00,
                pull_b_counts_off=2.50,
                pull_b_counts_def=6.00,
                pull_b_matchup_off=8.00,
                pull_b_matchup_def=4.00,
                pull_b_enrich_off=4.00,
                pull_b_enrich_def=6.00,
                pull_b_company_off=1e6,
                pull_b_company_def=1e6,
                prior_scale_def=1.0,
            ),
        ),
        (
            "s1_tight_def_hl_inf",
            replace(
                base_cfg,
                prior_season_half_life=0.0,
                pull_b_skills_off=0.08,
                pull_b_skills_def=0.50,
                pull_b_curves_off=1.50,
                pull_b_curves_def=5.00,
                pull_b_counts_off=2.50,
                pull_b_counts_def=6.00,
                pull_b_matchup_off=8.00,
                pull_b_matchup_def=4.00,
                pull_b_enrich_off=4.00,
                pull_b_enrich_def=6.00,
                pull_b_company_off=1.20,
                pull_b_company_def=3.00,
                prior_scale_def=1.0,
            ),
        ),
        (
            "s1_tight_def_hl6",
            replace(
                base_cfg,
                prior_season_half_life=6.0,
                pull_b_skills_off=0.08,
                pull_b_skills_def=0.50,
                pull_b_curves_off=1.50,
                pull_b_curves_def=5.00,
                pull_b_counts_off=2.50,
                pull_b_counts_def=6.00,
                pull_b_matchup_off=8.00,
                pull_b_matchup_def=4.00,
                pull_b_enrich_off=4.00,
                pull_b_enrich_def=6.00,
                pull_b_company_off=1.20,
                pull_b_company_def=3.00,
                prior_scale_def=1.0,
            ),
        ),
    ]
    dfs1 = _batched_eval_configs(
        store, sm, dp_map, ids_u, p2_eqs, p2_spec, sweep1_cfgs, include_company=True, stride=2
    )
    best_s1_nm, best_s1_cfg, best_s1_rmse = "", base_cfg, float("inf")
    for nm, cfg_i in sweep1_cfgs:
        sc = _score_with_rs(ctx, dfs1[nm], rs_games)
        _report(nm, sc)
        # Inspect O/D SD on 2024
        d24 = dfs1[nm][dfs1[nm]["day"] >= int(store.opening.loc[2024])]
        print(
            f"      -> 2024 sd(O)={d24['off'].std():.2f} sd(D)={d24['def'].std():.2f}", flush=True
        )
        if sc["all_rmse"] < best_s1_rmse:
            best_s1_rmse = sc["all_rmse"]
            best_s1_nm = nm
            best_s1_cfg = cfg_i
    print(f"  [BEST SWEEP 1]: {best_s1_nm} ({best_s1_rmse:.4f})", flush=True)

    # --- SWEEP 2: Stage-2B Fast Pull, Half-Life, and Prior Scale (stride=2) ---
    print("\n=== SWEEP 2: Stage-2B Fast Pull, Half-Life & Prior Scale (stride=2) ===", flush=True)
    # First sweep prior_scale_o/d around best_s1_cfg in one batched call
    scale_cfgs = [
        (f"s2_scale_o{so}_d{sd}", replace(best_s1_cfg, prior_scale_off=so, prior_scale_def=sd))
        for so, sd in [
            (1.0, 1.0),
            (1.0, 0.85),
            (1.0, 0.70),
            (0.90, 0.80),
            (1.10, 0.90),
            (1.10, 1.0),
        ]
    ]
    dfs_sc = _batched_eval_configs(
        store, sm, dp_map, ids_u, p2_eqs, p2_spec, scale_cfgs, include_company=True, stride=2
    )
    best_sc_cfg, best_sc_rmse = best_s1_cfg, float("inf")
    for nm, cfg_i in scale_cfgs:
        sc = _score_with_rs(ctx, dfs_sc[nm], rs_games)
        _report(nm, sc)
        if sc["all_rmse"] < best_sc_rmse:
            best_sc_rmse = sc["all_rmse"]
            best_sc_cfg = cfg_i

    # Now sweep Stage-2B (half_fast, pull_o, pull_d) + tonight conditioning!
    best_s2_cfg, best_s2_rmse = best_sc_cfg, float("inf")
    for tag, hf, po, pd_v, ton in [
        ("s2_h220_p015_018", 220.0, 0.015, 0.018, False),
        ("s2_h220_p022_024", 220.0, 0.022, 0.024, False),
        ("s2_h220_p032_035", 220.0, 0.032, 0.035, False),
        ("s2_h220_p045_045", 220.0, 0.045, 0.045, False),
        ("s2_h320_p022_024", 320.0, 0.022, 0.024, False),
        ("s2_h450_p018_020", 450.0, 0.018, 0.020, False),
        ("s2_h160_p025_028", 160.0, 0.025, 0.028, False),
        ("s2_h220_p022_024_TONIGHT", 220.0, 0.022, 0.024, True),
    ]:
        c_try = replace(
            best_sc_cfg,
            half_life_fast_days=hf,
            pull_u_fast_off_share=po,
            pull_u_fast_def_share=pd_v,
            use_tonight_in_prior=ton,
        )
        d_map = _batched_eval_configs(
            store,
            sm,
            dp_map,
            ids_u,
            p2_eqs,
            p2_spec,
            [(tag, c_try)],
            include_company=True,
            stride=2,
            half_fast=hf,
            pull_fast=(po, pd_v),
            use_tonight=ton,
        )
        sc = _score_with_rs(ctx, d_map[tag], rs_games)
        _report(tag, sc)
        if sc["all_rmse"] < best_s2_rmse:
            best_s2_rmse = sc["all_rmse"]
            best_s2_cfg = c_try

    # --- SWEEP 3: Dual-horizon blend (fast 220d + slow 700d) & defense_xpts_blend & exact stride-1! ---
    print("\n=== SWEEP 3: Exact Stride-1 Verification + Dual-Horizon Check ===", flush=True)
    d_fast = _batched_eval_configs(
        store,
        sm,
        dp_map,
        ids_u,
        p2_eqs,
        p2_spec,
        [("final_fast_s1", best_s2_cfg)],
        include_company=True,
        stride=1,
        half_fast=best_s2_cfg.half_life_fast_days,
        pull_fast=(best_s2_cfg.pull_u_fast_off_share, best_s2_cfg.pull_u_fast_def_share),
        use_tonight=best_s2_cfg.use_tonight_in_prior,
    )["final_fast_s1"]
    sc_fast = _score_with_rs(ctx, d_fast, rs_games)
    _report("s3_winner_stride1", sc_fast)

    d_slow = _batched_eval_configs(
        store,
        sm,
        dp_map,
        ids_u,
        p2_eqs,
        p2_spec,
        [("slow_700d", best_s2_cfg)],
        include_company=True,
        stride=1,
        half_fast=700.0,
        pull_fast=(0.012, 0.015),
        use_tonight=best_s2_cfg.use_tonight_in_prior,
    )["slow_700d"]
    sc_slow = _score_with_rs(ctx, d_slow, rs_games)
    _report("s3_slow700d_stride1", sc_slow)

    for wf in (0.75, 0.60, 0.50):
        bl = d_fast.copy()
        bl["off"] = wf * d_fast["off"].to_numpy() + (1.0 - wf) * d_slow["off"].to_numpy()
        bl["def"] = wf * d_fast["def"].to_numpy() + (1.0 - wf) * d_slow["def"].to_numpy()
        _report(f"s3_dual_wf{wf:.2f}_stride1", _score_with_rs(ctx, bl, rs_games))

    # Also test PRISM v3 + APEX 50/50 blend on DEV
    ap_m = d_fast[["day", "player_id", "off", "def", "p_usg", "p_tov_100", "p_fg3a_100"]].merge(
        apex_r.rename(columns={"off": "ao", "def": "ad"}), on=["day", "player_id"], how="left"
    )
    ap_m["off"] = np.where(ap_m["ao"].notna(), 0.5 * ap_m["off"] + 0.5 * ap_m["ao"], ap_m["off"])
    ap_m["def"] = np.where(ap_m["ad"].notna(), 0.5 * ap_m["def"] + 0.5 * ap_m["ad"], ap_m["def"])
    _report("s3_blend50_prism3_apex", _score_with_rs(ctx, ap_m, rs_games))

    # Save summary JSON
    out_p = CACHE_DIR / "prism_v3_dev_ablations.json"
    out_p.write_text(
        json.dumps(
            {
                "best_cfg": {
                    k: getattr(best_s2_cfg, k)
                    for k in best_s2_cfg.__dataclass_fields__
                    if isinstance(getattr(best_s2_cfg, k), (int, float, str, bool))
                },
                "results": results,
            },
            indent=2,
        )
    )
    print(f"\nSaved DEV ablation summary to {out_p} in {time.time() - t0:.1f}s!", flush=True)


if __name__ == "__main__":
    main()
