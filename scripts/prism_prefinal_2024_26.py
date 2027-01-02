"""Frozen PRISM Arm 1 pre-final evaluation on 2024-26 + 30-season PBP-era historical check (#1067).

Strictly enforces ``max_season_end <= 2026`` — 2026-27 is NEVER read or scored.
Market/EPM columns from ``epm_vs_vegas_2024_27.csv`` (filtered strictly to 2024-25 & 2025-26)
are read strictly post-hoc as read-only benchmarks (ADR-0084 / ADR-0148).
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

from bil.models.prism.config import MAX_PREFINAL_SEASON_END, PrismConfig
from bil.models.prism.features import attach_causal_company_kept, build_causal_features
from bil.models.prism.game_eval import evaluate_walk_forward_margins, prepare_minutes_panel
from bil.models.prism.solver import solve_daily_prism
from scripts.prism_dev import _paired_weekly_ci


def _top_players_snapshot(
    ratings: pd.DataFrame,
    names_map: dict[int, str],
    season_end: int,
    active_season_pids: set[int] | None = None,
    top_n: int = 5,
) -> list[dict[str, object]]:
    sub = ratings[ratings["season_end"] == season_end]
    if active_season_pids is not None:
        sub = sub[sub["player_id"].isin(active_season_pids)]
    if sub.empty:
        return []
    last_day = int(sub["day_ord"].max())
    snap = sub[sub["day_ord"] == last_day].copy()
    snap["net"] = snap["off"] + snap["def"]
    snap = snap.sort_values("net", ascending=False).head(top_n)
    out = []
    for r in snap.to_dict("records"):
        pid = int(r["player_id"])
        out.append(
            {
                "player": names_map.get(pid, str(pid)),
                "net": round(float(r["net"]), 2),
                "off": round(float(r["off"]), 2),
                "def": round(float(r["def"]), 2),
                "off_prior": round(float(r["off_prior"]), 2),
                "off_rapm": round(float(r["off_rapm"]), 2),
                "def_prior": round(float(r["def_prior"]), 2),
                "def_rapm": round(float(r["def_rapm"]), 2),
            }
        )
    return out


def main() -> None:
    repo_root = Path(__file__).resolve().parents[1]
    upstream = repo_root / "artifacts/apex-upstream/check-1000-82e80533"
    out_dir = Path(
        "/Users/andrewcukierwar/.gemini/antigravity-cli/brain/413b8df0-afcc-4629-ba4c-bdffd6e11678/scratch"
    )
    out_dir.mkdir(parents=True, exist_ok=True)

    # Frozen DEV-selected PrismConfig, extended strictly to 2025-26 (NEVER 2026-27!)
    cfg = PrismConfig(phase="prefinal", max_season_end=MAX_PREFINAL_SEASON_END)

    t0 = time.perf_counter()
    print(
        f"[1/5] Building causal features across full PBP era (1996-97 .. {cfg.max_season_end})..."
    )
    feats = build_causal_features(upstream, repo_root, cfg)
    print(
        f"      Built {len(feats.player_id):,} rows x {feats.n_features} features in {time.perf_counter() - t0:.1f}s"
    )

    t1 = time.perf_counter()
    emit_hist = tuple(range(1998, MAX_PREFINAL_SEASON_END + 1))
    print(
        "[2/5] Pass 1 (1998..2026, stride=10) for causal company-kept + 30-season historical coverage..."
    )
    res_p1 = solve_daily_prism(
        upstream / "panels",
        feats,
        cfg,
        emit_seasons=emit_hist,
        solve_stride_days=10,
        compute_oos_poss_mse=False,
    )
    print(f"      Pass 1 emitted {len(res_p1.ratings):,} rows in {time.perf_counter() - t1:.1f}s")

    t2 = time.perf_counter()
    feats_ck = attach_causal_company_kept(feats, upstream / "panels", res_p1.ratings, cfg)
    print(
        f"      Attached causal company-kept ({feats_ck.n_features} total features) in {time.perf_counter() - t2:.1f}s"
    )

    t3 = time.perf_counter()
    emit_eval = tuple(range(2018, MAX_PREFINAL_SEASON_END + 1))
    print("[3/5] Pass 2 (2018..2026, daily stride=1) for frozen PRISM Arm 1 ratings...")
    res_p2 = solve_daily_prism(
        upstream / "panels",
        feats_ck,
        cfg,
        emit_seasons=emit_eval,
        solve_stride_days=1,
        compute_oos_poss_mse=True,
    )
    print(f"      Pass 2 emitted {len(res_p2.ratings):,} rows in {time.perf_counter() - t3:.1f}s")
    print(
        "      OOS Possession MSE (2025/2026):",
        res_p2.possession_metrics.get("2025"),
        res_p2.possession_metrics.get("2026"),
    )

    # Historical PBP-era snapshots
    pidx = pd.read_parquet(repo_root / "data/processed/nba-enrich-v2/player_index.parquet")
    name_col = (
        "player_name"
        if "player_name" in pidx.columns
        else ("full_name" if "full_name" in pidx.columns else pidx.columns[1])
    )
    names_map = dict(zip(pidx["player_id"].astype(int), pidx[name_col].astype(str), strict=False))
    with duckdb.connect(config={"threads": 4}) as db:
        season_active_df = db.execute(
            """
            SELECT DISTINCT season_end::INT AS season_end, player_id::BIGINT AS player_id
            FROM read_parquet(?)
            WHERE season_end IN (1998, 2009, 2016, 2024, 2026) AND m > 0
            """,
            [str(upstream / "logs_2027.parquet")],
        ).df()
    active_by_yr = {
        int(yr): set(grp["player_id"].astype(int).tolist())
        for yr, grp in season_active_df.groupby("season_end")
    }
    hist_snaps: dict[str, list[dict[str, object]]] = {}
    for yr in (1998, 2009, 2016, 2024, 2026):
        src_r = res_p2.ratings if yr >= 2018 else res_p1.ratings
        hist_snaps[str(yr)] = _top_players_snapshot(
            src_r, names_map, yr, active_season_pids=active_by_yr.get(yr), top_n=5
        )

    t4 = time.perf_counter()
    print("[4/5] Running locked 2024-26 walk-forward game margin evaluation (PRISM vs APEX)...")
    precomp = prepare_minutes_panel(
        upstream,
        min_train_season=2018,
        max_season_end=MAX_PREFINAL_SEASON_END,
        phase="prefinal",
        use_minutes_v3=True,
    )
    prism_eval = evaluate_walk_forward_margins(
        upstream,
        res_p2.ratings,
        features=feats_ck,
        eval_seasons=(2025, 2026),
        min_train_season=2018,
        phase="prefinal",
        use_minutes_v3=True,
        use_pressure=True,
        use_prior_rapm_split=False,
        use_lineup_skills=True,
        use_extra_schedule=True,
        precomputed=precomp,
    )
    with duckdb.connect(config={"threads": 4}) as db:
        apex_r = db.execute(
            """
            SELECT season_end::INT AS season_end, game_date::DATE AS game_date,
                   player_id::BIGINT AS player_id, o_rating::DOUBLE AS off, d_rating::DOUBLE AS def
            FROM read_parquet(?) WHERE season_end >= 2018 AND season_end <= ?
            """,
            [str(upstream / "ratings_apex_daily_2027.parquet"), MAX_PREFINAL_SEASON_END],
        ).df()
    apex_eval = evaluate_walk_forward_margins(
        upstream,
        apex_r,
        features=feats_ck,
        eval_seasons=(2025, 2026),
        min_train_season=2018,
        phase="prefinal",
        use_minutes_v3=True,
        use_pressure=True,
        use_prior_rapm_split=False,
        use_lineup_skills=True,
        use_extra_schedule=True,
        precomputed=precomp,
    )
    ci_vs_apex = _paired_weekly_ci(prism_eval["predictions"], apex_eval["predictions"])

    # 50/50 PRISM + APEX blend
    m_pa = prism_eval["predictions"].merge(
        apex_eval["predictions"][["game_id", "pred_margin", "pred_win_prob"]],
        on="game_id",
        suffixes=("_p", "_a"),
    )
    blend_df = m_pa[["season_end", "game_id", "game_date", "actual_margin"]].copy()
    blend_df["pred_margin"] = 0.5 * m_pa["pred_margin_p"] + 0.5 * m_pa["pred_margin_a"]
    blend_df["pred_win_prob"] = np.clip(
        0.5 * m_pa["pred_win_prob_p"] + 0.5 * m_pa["pred_win_prob_a"], 1e-6, 1.0 - 1e-6
    )
    ci_blend_vs_apex = _paired_weekly_ci(blend_df, apex_eval["predictions"])
    print(f"      Evaluated in {time.perf_counter() - t4:.1f}s")

    # Post-hoc read-only benchmark against Vegas Close, EPM Published, JALEN v1, APEX v3 (2024-26 ONLY!)
    print(
        "[5/5] Post-hoc read-only benchmark on 2024-26 common games (strictly excluding 2026-27)..."
    )
    ref_csv = repo_root / "data/processed/epm_vs_vegas_2024_27.csv"
    with duckdb.connect(config={"threads": 4}) as db:
        ref = db.execute(
            """
            SELECT game_id::BIGINT AS game_id,
                   season,
                   vegas_close_pred_home_margin::DOUBLE AS vegas_close_pred_home_margin,
                   epm_pred_home_margin::DOUBLE AS epm_pred_home_margin,
                   jalen_v1_pred_home_margin::DOUBLE AS jalen_v1_pred_home_margin,
                   apex_v3_pred_home_margin::DOUBLE AS apex_v3_pred_home_margin,
                   apex_jalen_blend_pred_home_margin::DOUBLE AS apex_jalen_blend_pred_home_margin
            FROM read_csv_auto(?)
            WHERE season IN ('2024-25', '2025-26') AND game_type = 'regular_season'
            """,
            [str(ref_csv)],
        ).df()

    joined = (
        blend_df.rename(
            columns={"pred_margin": "prism_apex_5050", "pred_win_prob": "prism_apex_wp"}
        )
        .merge(
            prism_eval["predictions"][["game_id", "pred_margin", "pred_win_prob"]].rename(
                columns={"pred_margin": "prism_solo", "pred_win_prob": "prism_wp"}
            ),
            on="game_id",
        )
        .merge(
            apex_eval["predictions"][["game_id", "pred_margin", "pred_win_prob"]].rename(
                columns={"pred_margin": "apex_lean", "pred_win_prob": "apex_lean_wp"}
            ),
            on="game_id",
        )
        .merge(
            ref[
                [
                    "game_id",
                    "season",
                    "vegas_close_pred_home_margin",
                    "epm_pred_home_margin",
                    "jalen_v1_pred_home_margin",
                    "apex_v3_pred_home_margin",
                    "apex_jalen_blend_pred_home_margin",
                ]
            ],
            on="game_id",
            how="inner",
        )
    )

    bench_cols = [
        "prism_solo",
        "apex_lean",
        "prism_apex_5050",
        "vegas_close_pred_home_margin",
        "epm_pred_home_margin",
        "jalen_v1_pred_home_margin",
        "apex_v3_pred_home_margin",
        "apex_jalen_blend_pred_home_margin",
    ]
    valid_mask = joined[bench_cols].notna().all(axis=1)
    j = joined[valid_mask].reset_index(drop=True)
    y = j["actual_margin"].to_numpy(np.float64)

    bench_summary: dict[str, dict[str, float]] = {}
    for col in bench_cols:
        p_all = j[col].to_numpy(np.float64)
        s25 = j["season"] == "2024-25"
        s26 = j["season"] == "2025-26"
        bench_summary[col] = {
            "n": int(len(j)),
            "rmse_pooled": float(np.sqrt(np.mean((y - p_all) ** 2))),
            "rmse_2025": float(np.sqrt(np.mean((y[s25] - p_all[s25]) ** 2))),
            "rmse_2026": float(np.sqrt(np.mean((y[s26] - p_all[s26]) ** 2))),
        }

    # Paired weekly CIs vs Vegas Close and EPM Published on 2024-26
    veg_df = j[["game_id", "game_date", "actual_margin", "vegas_close_pred_home_margin"]].rename(
        columns={"vegas_close_pred_home_margin": "pred_margin"}
    )
    epm_df = j[["game_id", "game_date", "actual_margin", "epm_pred_home_margin"]].rename(
        columns={"epm_pred_home_margin": "pred_margin"}
    )
    prism_j = j[["game_id", "game_date", "actual_margin", "prism_solo"]].rename(
        columns={"prism_solo": "pred_margin"}
    )
    blend_j = j[["game_id", "game_date", "actual_margin", "prism_apex_5050"]].rename(
        columns={"prism_apex_5050": "pred_margin"}
    )

    cis = {
        "prism_vs_apex_lean": ci_vs_apex,
        "blend_vs_apex_lean": ci_blend_vs_apex,
        "prism_vs_vegas_close": _paired_weekly_ci(prism_j, veg_df),
        "prism_vs_epm_pub": _paired_weekly_ci(prism_j, epm_df),
        "blend_vs_vegas_close": _paired_weekly_ci(blend_j, veg_df),
        "blend_vs_epm_pub": _paired_weekly_ci(blend_j, epm_df),
    }

    print("\n=== LOCKED 2024-26 PRE-FINAL BENCHMARK (common RS games, ZERO 2026-27) ===")
    for k, v in bench_summary.items():
        print(
            f"  {k:34s} | n={v['n']} | 24-25={v['rmse_2025']:.4f} | 25-26={v['rmse_2026']:.4f} | pooled={v['rmse_pooled']:.4f}"
        )
    print("\n=== Paired 95% Weekly CIs (2024-26) ===")
    print(json.dumps(cis, indent=2))
    print("\n=== 30-Season PBP-Era Historical Top-5 Snapshots ===")
    for yr, rows in hist_snaps.items():
        print(f"  Season {int(yr) - 1}-{yr[-2:]}:")
        for r in rows:
            print(
                f"    {r['player']:22s} net={r['net']:+5.2f} (off={r['off']:+5.2f} [{r['off_prior']:+.2f} prior, {r['off_rapm']:+.2f} rapm] | def={r['def']:+5.2f} [{r['def_prior']:+.2f} prior, {r['def_rapm']:+.2f} rapm])"
            )

    payload = {
        "config": cfg.__dict__,
        "possession_metrics_2025_26": {
            k: res_p2.possession_metrics[k]
            for k in ("2025", "2026", "pooled")
            if k in res_p2.possession_metrics
        },
        "prism_2024_26": prism_eval["by_season"],
        "apex_lean_2024_26": apex_eval["by_season"],
        "benchmark_2024_26": bench_summary,
        "paired_cis_2024_26": cis,
        "historical_snapshots": hist_snaps,
    }
    (out_dir / "prism_prefinal_2024_26.json").write_text(json.dumps(payload, indent=2) + "\n")
    print(f"\nSaved -> {out_dir / 'prism_prefinal_2024_26.json'}")


if __name__ == "__main__":
    main()
