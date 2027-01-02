"""Run PRISM Arm 1 (Pass 1 + Pass 2 causal company-kept) strictly on 2021-24 DEV (#1067).

Never reads 2026-27 outcomes or EPM exports. Compares PRISM directly against APEX daily
ratings through the identical walk-forward minutes_v3 + lean game margin head.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import pickle
import time
from dataclasses import asdict
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

from bil.models.prism.config import MAX_DEV_SEASON_END, PrismConfig
from bil.models.prism.features import attach_causal_company_kept, build_causal_features
from bil.models.prism.game_eval import evaluate_walk_forward_margins, prepare_minutes_panel
from bil.models.prism.solver import solve_daily_prism


def _paired_weekly_ci(
    df_a: pd.DataFrame,
    df_b: pd.DataFrame,
    *,
    n_boot: int = 4000,
    seed: int = 42,
) -> dict[str, float]:
    """Paired weekly-cluster bootstrap CI for RMSE(A) - RMSE(B) (negative favors A)."""
    m = df_a[["game_id", "game_date", "actual_margin", "pred_margin"]].merge(
        df_b[["game_id", "pred_margin"]], on="game_id", suffixes=("_a", "_b")
    )
    ea = (m["actual_margin"] - m["pred_margin_a"]).to_numpy(np.float64) ** 2
    eb = (m["actual_margin"] - m["pred_margin_b"]).to_numpy(np.float64) ** 2
    weeks = pd.to_datetime(m["game_date"]).dt.to_period("W").astype(str).to_numpy()
    _, inv = np.unique(weeks, return_inverse=True)
    n_w = int(inv.max()) + 1
    w_ea = np.bincount(inv, weights=ea, minlength=n_w)
    w_eb = np.bincount(inv, weights=eb, minlength=n_w)
    w_n = np.bincount(inv, minlength=n_w).astype(np.float64)

    point = float(np.sqrt(ea.mean()) - np.sqrt(eb.mean()))
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, n_w, size=(n_boot, n_w))
    tot_n = w_n[idx].sum(axis=1)
    ra = np.sqrt(w_ea[idx].sum(axis=1) / tot_n)
    rb = np.sqrt(w_eb[idx].sum(axis=1) / tot_n)
    diffs = ra - rb
    return {
        "n_paired": int(len(m)),
        "diff": point,
        "ci_lo": float(np.quantile(diffs, 0.025)),
        "ci_hi": float(np.quantile(diffs, 0.975)),
    }


def _cfg_hash(cfg: PrismConfig) -> str:
    payload = json.dumps(asdict(cfg), sort_keys=True).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()[:10]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--upstream",
        type=Path,
        default=Path("artifacts/apex-upstream/check-1000-82e80533"),
    )
    parser.add_argument("--max-season", type=int, default=MAX_DEV_SEASON_END)
    parser.add_argument("--stride", type=int, default=1)
    parser.add_argument("--no-company-kept", action="store_true")
    parser.add_argument("--no-enrich", action="store_true")
    parser.add_argument("--no-rookie", action="store_true")
    parser.add_argument("--enrich-pull", type=float, default=None)
    parser.add_argument("--cache-dir", type=Path, default=None)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()

    repo_root = Path(__file__).resolve().parents[1]
    cfg = PrismConfig(
        phase="dev",
        max_season_end=args.max_season,
        use_enrich=not args.no_enrich,
        use_rookie=not args.no_rookie,
        pull_b_enrich_off_share=args.enrich_pull if args.enrich_pull is not None else 1.5,
        pull_b_enrich_def_share=(args.enrich_pull * 1.25)
        if args.enrich_pull is not None
        else 1.875,
    )
    tag = _cfg_hash(cfg)
    if args.cache_dir is not None:
        args.cache_dir.mkdir(parents=True, exist_ok=True)
    feats_cache = (
        args.cache_dir / f"feats_v2_{args.max_season}_{tag}.pkl" if args.cache_dir else None
    )
    precomp_cache = args.cache_dir / f"precomp_v3_{args.max_season}.pkl" if args.cache_dir else None

    t0 = time.perf_counter()
    if feats_cache is not None and feats_cache.exists():
        print(f"[1/4] Loading cached causal features from {feats_cache}...")
        feats = pickle.loads(feats_cache.read_bytes())
    else:
        print(f"[1/4] Building causal features (1996-97 .. {cfg.max_season_end})...")
        feats = build_causal_features(args.upstream, repo_root, cfg)
        if feats_cache is not None:
            feats_cache.write_bytes(pickle.dumps(feats))
    print(
        f"      Ready {len(feats.player_id):,} skill rows x {feats.n_features} features "
        f"in {time.perf_counter() - t0:.1f}s"
    )

    emit_all = tuple(range(1998, args.max_season + 1))
    emit_eval = tuple(range(2018, args.max_season + 1))

    t1 = time.perf_counter()
    if args.no_company_kept:
        print(
            f"[2/4] Solving Pass-1 daily joint piRAPM (emit={emit_eval}, stride={args.stride})..."
        )
        res = solve_daily_prism(
            args.upstream / "panels",
            feats,
            cfg,
            emit_seasons=emit_eval,
            solve_stride_days=args.stride,
        )
    else:
        print("[2/4] Solving Pass 1 (1998..2024, stride=10) -> causal company-kept -> Pass 2...")
        res_p1 = solve_daily_prism(
            args.upstream / "panels",
            feats,
            cfg,
            emit_seasons=emit_all,
            solve_stride_days=10,
            compute_oos_poss_mse=False,
        )
        feats_ck = attach_causal_company_kept(feats, args.upstream / "panels", res_p1.ratings, cfg)
        res = solve_daily_prism(
            args.upstream / "panels",
            feats_ck,
            cfg,
            emit_seasons=emit_eval,
            solve_stride_days=args.stride,
        )
    print(f"      Emitted {len(res.ratings):,} daily ratings in {time.perf_counter() - t1:.1f}s")
    print("      OOS Possession MSE (pooled 2018-24):", res.possession_metrics.get("pooled"))

    t2 = time.perf_counter()
    print("[3/4] Running walk-forward 2021-24 DEV game margins (PRISM vs APEX)...")
    if precomp_cache is not None and precomp_cache.exists():
        precomp = pickle.loads(precomp_cache.read_bytes())
    else:
        precomp = prepare_minutes_panel(
            args.upstream,
            min_train_season=2018,
            max_season_end=args.max_season,
            phase="dev",
            use_minutes_v3=True,
        )
        if precomp_cache is not None:
            precomp_cache.write_bytes(pickle.dumps(precomp))

    prism_eval = evaluate_walk_forward_margins(
        args.upstream,
        res.ratings,
        eval_seasons=(2022, 2023, 2024),
        min_train_season=2018,
        phase="dev",
        use_minutes_v3=True,
        use_pressure=True,
        precomputed=precomp,
    )

    with duckdb.connect(config={"threads": 4}) as db:
        apex_r = db.execute(
            """
            SELECT season_end::INT AS season_end,
                   game_date::DATE AS game_date,
                   player_id::BIGINT AS player_id,
                   o_rating::DOUBLE AS off,
                   d_rating::DOUBLE AS def
            FROM read_parquet(?)
            WHERE season_end >= 2018 AND season_end <= ?
            """,
            [str(args.upstream / "ratings_apex_daily_2027.parquet"), args.max_season],
        ).df()

    apex_eval = evaluate_walk_forward_margins(
        args.upstream,
        apex_r,
        eval_seasons=(2022, 2023, 2024),
        min_train_season=2018,
        phase="dev",
        use_minutes_v3=True,
        use_pressure=True,
        precomputed=precomp,
    )

    ci = _paired_weekly_ci(prism_eval["predictions"], apex_eval["predictions"])
    # 50/50 blend on DEV
    m_pa = prism_eval["predictions"].merge(
        apex_eval["predictions"][["game_id", "pred_margin", "pred_win_prob"]],
        on="game_id",
        suffixes=("_p", "_a"),
    )
    blend_df = m_pa[["game_id", "game_date", "actual_margin"]].copy()
    blend_df["pred_margin"] = 0.5 * m_pa["pred_margin_p"] + 0.5 * m_pa["pred_margin_a"]
    ci_blend = _paired_weekly_ci(blend_df, apex_eval["predictions"])
    y_b = blend_df["actual_margin"].to_numpy(np.float64)
    p_b = blend_df["pred_margin"].to_numpy(np.float64)
    blend_rmse = float(np.sqrt(np.mean((y_b - p_b) ** 2)))

    print(f"      Evaluated in {time.perf_counter() - t2:.1f}s")
    print("\n=== 2021-24 DEV Walk-Forward Game Margins (RS, minutes_v3 + lean head) ===")
    print("PRISM:", json.dumps(prism_eval["by_season"], indent=2))
    print("APEX :", json.dumps(apex_eval["by_season"], indent=2))
    print("Paired PRISM - APEX RMSE (95% weekly CI):", json.dumps(ci))
    print(f"50/50 PRISM+APEX Blend RMSE={blend_rmse:.4f}, vs APEX:", json.dumps(ci_blend))

    wdf = res.final_feature_weights.copy()
    wdf["abs_tot"] = wdf["b_off"].abs() + wdf["b_def"].abs()
    print("\n=== Top 12 Joint Prior Weights (Off / Def) ===")
    print(
        wdf.sort_values("abs_tot", ascending=False)
        .head(12)[["feature", "group", "b_off", "b_def"]]
        .to_string(index=False)
    )

    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "config": asdict(cfg),
            "possession_metrics": res.possession_metrics,
            "prism_dev": prism_eval["by_season"],
            "apex_dev": apex_eval["by_season"],
            "paired_vs_apex": ci,
            "blend_5050_rmse": blend_rmse,
            "blend_5050_vs_apex": ci_blend,
        }
        args.out.write_text(json.dumps(payload, indent=2) + "\n")


if __name__ == "__main__":
    main()
