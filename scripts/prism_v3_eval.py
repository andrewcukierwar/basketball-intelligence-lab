"""Evaluation & 31-season historical snapshot runner for approved PRISM v3 (#1067).

Strictly gated by ``--phase`` (``dev`` <= 2024, ``prefinal`` <= 2026, ``final`` <= 2027).
Scores frozen PRISM v3 apples-to-apples on Neon's live-parity ``engine_v3_t0_late`` alongside
post-hoc read-only benchmarks (Opus 4th-gen EPM Replica, Actual EPM exports, EPM Published,
Vegas Close, APEX, and JALEN) on BOTH ``n=465`` (through Dec 26) and full ``n=477`` (through
Dec 30) 2026-27 cohorts plus 2024-26, and emits 31-season historical top-5 snapshots (1997-2027).

NEVER fits any weight or feature on EPM exports, EPM replica ratings, or betting lines
(ADR-0084, ADR-0148, ADR-0149). Prints aggregate diagnostics only.
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pandas as pd  # type: ignore[import-untyped]

from bil.models import epm_game_engine as ege
from bil.models.prism.config import EvalPhase, require_admissible_season
from bil.models.prism.v3_eval import (
    DEFAULT_UPSTREAM_DIR,
    REPO_ROOT,
    prepare_eval_context,
    score_ratings_on_engine,
)
from bil.models.prism.v3_inputs import PrismV3Config, PrismV3Sources, PrismV3Store
from bil.models.prism.v3_skills import PrismV3SkillModel
from bil.models.prism.v3_solver import (
    run_prism_v3,
    solve_prior_weights_for_season,
    solve_season_daily,
)

CACHE_DIR = Path(
    "/Users/andrewcukierwar/.gemini/antigravity-cli/brain/413b8df0-afcc-4629-ba4c-bdffd6e11678/scratch/prism_v3_cache"
)
FORECASTS_CSV = REPO_ROOT / "data/benchmarks/live_forecasts_2025_2027_with_epm_and_vegas.csv"
OPUS_REPLICA_PARQUET = Path("/Volumes/Mini SSD/bil-epm2-out/final/daily.parquet")
ACTUAL_EPM_PARQUET = Path("/Volumes/Mini SSD/bil-epm2-out/final/exports.parquet")


def _load_player_names(repo_root: Path) -> dict[int, str]:
    with duckdb.connect(config={"threads": 4}) as db:
        rows = db.execute(
            f"SELECT CAST(player_id AS BIGINT), TRIM(COALESCE(first_name, '') || ' ' || COALESCE(last_name, '')) "
            f"FROM '{repo_root}/data/processed/nba-enrich-v2/player_index.parquet' "
            f"WHERE player_id IS NOT NULL"
        ).fetchall()
        names = {int(pid): str(nm).strip() for pid, nm in rows if str(nm).strip()}
        nc = repo_root / "data/processed/m15-newcomers-2027-v1/players.parquet"
        if nc.exists():
            for pid, fn, ln in db.execute(
                f"SELECT CAST(player_id AS BIGINT), first_name, last_name FROM '{nc}' WHERE player_id IS NOT NULL"
            ).fetchall():
                nm = f"{fn or ''} {ln or ''}".strip()
                if nm and int(pid) not in names:
                    names[int(pid)] = nm
    return names


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--phase", choices=("dev", "prefinal", "final"), default="dev")
    parser.add_argument("--max-season", type=int, default=2024)
    parser.add_argument("--out", type=Path, default=CACHE_DIR / "prism_v3_eval_out.json")
    parser.add_argument("--ratings-out", type=Path, default=None)
    parser.add_argument("--history", action="store_true", help="Emit 31-season historical top-5")
    args = parser.parse_args()

    phase: EvalPhase = args.phase
    max_s = int(args.max_season)
    require_admissible_season(max_s, phase=phase)

    t0 = time.time()
    cfg = PrismV3Config(phase=phase, max_season_end=max_s)
    store = PrismV3Store(PrismV3Sources(), cfg)
    sm = PrismV3SkillModel.fit_walk_forward(store)
    ids_u = store.all_panel_player_ids()
    dp_map = {
        y: store.load_season_panel_days(y, ids_u) for y in range(cfg.first_season_end, max_s + 1)
    }

    eval_seasons = list(range(2020, max_s + 1))
    res = run_prism_v3(
        store,
        eval_seasons=eval_seasons,
        skill_model=sm,
        day_pieces_by_season=dp_map,
        all_ids=ids_u,
    )
    ratings = res.ratings
    if args.ratings_out is not None:
        args.ratings_out.parent.mkdir(parents=True, exist_ok=True)
        ratings.to_parquet(args.ratings_out, index=False)
    print(
        f"[PRISM v3] Built {len(ratings)} daily ratings (2020..{max_s}) in {time.time() - t0:.1f}s",
        flush=True,
    )

    # Exact 5-block attribution verification
    err_tot = float(
        max(
            np.max(np.abs(ratings["off"] - (ratings["off_prior"] + ratings["off_rapm"]))),
            np.max(np.abs(ratings["def"] - (ratings["def_prior"] + ratings["def_rapm"]))),
        )
    )
    sum_o = (
        ratings["off_blk_skills"]
        + ratings["off_blk_counts"]
        + ratings["off_blk_matchups"]
        + ratings["off_blk_enrich"]
        + ratings["off_blk_company"]
        - ratings["off_center"]
    )
    sum_d = (
        ratings["def_blk_skills"]
        + ratings["def_blk_counts"]
        + ratings["def_blk_matchups"]
        + ratings["def_blk_enrich"]
        + ratings["def_blk_company"]
        - ratings["def_center"]
    )
    err_blk = float(
        max(
            np.max(np.abs(ratings["off_prior"] - sum_o)),
            np.max(np.abs(ratings["def_prior"] - sum_d)),
        )
    )
    print(
        f"[ATTR] max |tot - (prior+rapm)|={err_tot:.2e} | max |prior - sum(5 blks)|={err_blk:.2e}",
        flush=True,
    )

    # Build/load holdout-guarded Neon minutes_v3_t0 context
    mins_cache = CACHE_DIR / f"mins_v3_{phase}_{max_s}.parquet"
    ctx = prepare_eval_context(phase=phase, max_season_end=max_s, cache_path=mins_cache)
    score_seasons = [s for s in range(2022, max_s + 1)]
    print(f"[EVAL] Neon minutes_v3_t0 ready (t0={ctx.t0_summary})", flush=True)

    # Evaluate PRISM v3, APEX, Opus 4th-gen EPM Replica, and Actual EPM on EXACT same engine!
    p3_sc = score_ratings_on_engine(ctx, ratings, eval_seasons=score_seasons, min_col="min_v3_t0")
    p3_t30 = score_ratings_on_engine(
        ctx,
        ratings,
        eval_seasons=score_seasons,
        min_col="min_v3",
        extra_ridge=p3_sc["selected_ridge"],
    )

    with duckdb.connect(config={"threads": 4}) as db:
        apex_r = db.execute(f"""
            SELECT player_id::BIGINT AS player_id,
                   date_diff('day', DATE '1990-01-01', game_date::DATE)::BIGINT AS day,
                   o_rating::DOUBLE AS off, d_rating::DOUBLE AS def
            FROM '{DEFAULT_UPSTREAM_DIR}/ratings_apex_daily_2027.parquet'
            WHERE season_end BETWEEN 2020 AND {max_s}
        """).df()
        rep_r = db.execute(f"""
            SELECT nba_id::BIGINT AS player_id, day::BIGINT AS day,
                   CASE WHEN season = 2027 THEN o ELSE o_held END AS off,
                   CASE WHEN season = 2027 THEN d ELSE d_held END AS def,
                   p_usg, p_tov_100, p_fg3a_100
            FROM '{OPUS_REPLICA_PARQUET}'
            WHERE season BETWEEN 2020 AND {max_s}
        """).df()
        exp_r = db.execute(f"""
            SELECT nba_id::BIGINT AS player_id, day::BIGINT AS day,
                   oepm AS off, depm AS def, p_usg, p_tov_100, p_fg3a_100
            FROM '{ACTUAL_EPM_PARQUET}'
            WHERE season BETWEEN 2020 AND {max_s}
        """).df()

    apx_sc = score_ratings_on_engine(ctx, apex_r, eval_seasons=score_seasons, min_col="min_v3_t0")
    rep_sc = score_ratings_on_engine(ctx, rep_r, eval_seasons=score_seasons, min_col="min_v3_t0")
    exp_sc = score_ratings_on_engine(ctx, exp_r, eval_seasons=score_seasons, min_col="min_v3_t0")

    # Assemble game-level comparison table
    comp = (
        p3_sc["preds"][["game", "season_end", "gd", "y", "pred"]]
        .rename(columns={"pred": "prism_v3_t0"})
        .merge(
            p3_t30["preds"][["game", "pred"]].rename(columns={"pred": "prism_v3_t30"}), on="game"
        )
        .merge(apx_sc["preds"][["game", "pred"]].rename(columns={"pred": "apex_t0"}), on="game")
        .merge(
            rep_sc["preds"][["game", "pred"]].rename(columns={"pred": "opus_replica_t0"}), on="game"
        )
        .merge(
            exp_sc["preds"][["game", "pred"]].rename(columns={"pred": "actual_epm_t0"}), on="game"
        )
    )

    # Read-only post-hoc benchmark join (EPM Published, Vegas Close, APEX+JALEN) when available
    if max_s >= 2025 and FORECASTS_CSV.exists():
        pub = pd.read_csv(FORECASTS_CSV)
        pub["game"] = pub["game_id"].astype(np.int64)
        pub = pub[pub["season"].astype(str).str[:4].astype(int) + 1 <= max_s].copy()
        keep_p = ["game"] + [
            c
            for c in (
                "epm_pred_home_margin_exact",
                "vegas_close_pred_home_margin",
                "apex_v3_pred_home_margin",
                "jalen_v1_pred_home_margin",
                "apex_jalen_blend_pred_home_margin",
            )
            if c in pub.columns
        ]
        comp = comp.merge(pub[keep_p].drop_duplicates("game"), on="game", how="left")

    summary: dict[str, Any] = {
        "phase": phase,
        "max_season_end": max_s,
        "attribution_max_err": {"tot": err_tot, "blk": err_blk},
        "prism_v3_ridge": p3_sc["selected_ridge"],
        "prism_v3_missing_min_share": p3_sc["missing_min_share"],
        "cohorts": {},
    }

    def _eval_cohort(tag: str, sub: pd.DataFrame) -> dict[str, Any]:
        if sub.empty:
            return {}
        y = sub["y"].to_numpy(np.float64)
        gd = sub["gd"]
        p3 = sub["prism_v3_t0"].to_numpy(np.float64)
        row: dict[str, Any] = {"games": int(len(sub))}
        for col in (
            "prism_v3_t0",
            "prism_v3_t30",
            "opus_replica_t0",
            "actual_epm_t0",
            "apex_t0",
            "epm_pred_home_margin_exact",
            "vegas_close_pred_home_margin",
            "apex_jalen_blend_pred_home_margin",
        ):
            if col in sub.columns and sub[col].notna().all():
                pr = sub[col].to_numpy(np.float64)
                row[col] = round(ege.rmse(y, pr), 4)
                if col != "prism_v3_t0":
                    d_v, lo, hi = ege.weekly_bootstrap_rmse_diff(y, p3, pr, gd)
                    row[f"p3_vs_{col}"] = {
                        "diff": round(d_v, 4),
                        "ci95": [round(lo, 4), round(hi, 4)],
                    }
        print(f"\n--- COHORT: {tag} (n={len(sub)}) ---", flush=True)
        for k, v in row.items():
            if not k.startswith("p3_vs_") and k != "games":
                extra = (
                    f" | PRISM v3 diff: {row[f'p3_vs_{k}']['diff']:+.4f} {row[f'p3_vs_{k}']['ci95']}"
                    if f"p3_vs_{k}" in row
                    else ""
                )
                print(f"  {k:34s}: {v:.4f}{extra}", flush=True)
        return row

    summary["cohorts"]["dev_2022_24"] = _eval_cohort(
        "2022-24 DEV (all)", comp[comp["season_end"].isin([2022, 2023, 2024])]
    )
    if max_s >= 2026:
        c2526 = comp[comp["season_end"].isin([2025, 2026])]
        if "epm_pred_home_margin_exact" in c2526.columns:
            c2526_pub = c2526[c2526["epm_pred_home_margin_exact"].notna()]
            summary["cohorts"]["2024_26_matched_epm"] = _eval_cohort(
                "2024-26 (matched EPM Pub)", c2526_pub
            )
        summary["cohorts"]["2024_26_all"] = _eval_cohort("2024-26 (all)", c2526)

    if max_s >= 2027:
        c27 = comp[comp["season_end"] == 2027].copy()
        if "epm_pred_home_margin_exact" in c27.columns:
            c27_pub = c27[c27["epm_pred_home_margin_exact"].notna()]
            summary["cohorts"]["2026_27_matched_epm"] = _eval_cohort(
                "2026-27 (matched EPM Pub)", c27_pub
            )
            c27_veg = c27_pub[c27_pub["vegas_close_pred_home_margin"].notna()]
            if len(c27_veg) != len(c27_pub):
                summary["cohorts"]["2026_27_matched_vegas"] = _eval_cohort(
                    "2026-27 (matched EPM+Vegas)", c27_veg
                )
            # Monthly breakdown on matched EPM cohort
            c27_pub = c27_pub.assign(month=pd.to_datetime(c27_pub["gd"]).dt.month)
            monthly = {}
            for m_num, m_sub in c27_pub.groupby("month"):
                monthly[int(m_num)] = _eval_cohort(f"2026-27 Month {m_num}", m_sub)
            summary["cohorts"]["2026_27_monthly"] = monthly
        summary["cohorts"]["2026_27_all"] = _eval_cohort("2026-27 (all games)", c27)

        # Aggregate-only rating fidelity diagnostics vs Actual EPM & Opus Replica on 2026-27
        r27 = ratings[ratings["season_end"] == 2027].merge(
            exp_r.rename(columns={"off": "e_o", "def": "e_d"}), on=["player_id", "day"], how="inner"
        )
        if not r27.empty:
            r27["p3_net"] = r27["off"] + r27["def"]
            r27["e_net"] = r27["e_o"] + r27["e_d"]
            rook = r27["seen"] == 0.0
            first_s = pd.Series(store.season).groupby(store.player).min()
            is_rook27 = ~(r27["player_id"].map(first_s).fillna(2027) < 2027)
            fid = {
                "n_rows": int(len(r27)),
                "rO_vs_epm": round(float(np.corrcoef(r27["off"], r27["e_o"])[0, 1]), 4),
                "rD_vs_epm": round(float(np.corrcoef(r27["def"], r27["e_d"])[0, 1]), 4),
                "rNet_vs_epm": round(float(np.corrcoef(r27["p3_net"], r27["e_net"])[0, 1]), 4),
                "sd_O": round(float(r27["off"].std()), 3),
                "sd_D": round(float(r27["def"].std()), 3),
                "epm_sd_O": round(float(r27["e_o"].std()), 3),
                "epm_sd_D": round(float(r27["e_d"].std()), 3),
                "rookie_all_n": int(is_rook27.sum()),
                "rookie_rO": round(
                    float(np.corrcoef(r27.loc[is_rook27, "off"], r27.loc[is_rook27, "e_o"])[0, 1]),
                    4,
                ),
                "rookie_rD": round(
                    float(np.corrcoef(r27.loc[is_rook27, "def"], r27.loc[is_rook27, "e_d"])[0, 1]),
                    4,
                ),
                "rookie_rNet": round(
                    float(
                        np.corrcoef(r27.loc[is_rook27, "p3_net"], r27.loc[is_rook27, "e_net"])[0, 1]
                    ),
                    4,
                ),
                "rookie_bias_O": round(
                    float((r27.loc[is_rook27, "off"] - r27.loc[is_rook27, "e_o"]).mean()), 3
                ),
                "rookie_bias_D": round(
                    float((r27.loc[is_rook27, "def"] - r27.loc[is_rook27, "e_d"]).mean()), 3
                ),
                "pre_debut_n": int(rook.sum()),
            }
            summary["fidelity_2026_27_aggregates"] = fid
            print(f"\n[FIDELITY 2026-27 AGGREGATES vs ACTUAL EPM]: {fid}", flush=True)

            names = _load_player_names(REPO_ROOT)
            last_d27 = int(ratings.loc[ratings["season_end"] == 2027, "day"].max())
            top15 = (
                ratings[(ratings["season_end"] == 2027) & (ratings["day"] == last_d27)]
                .nlargest(15, "net")
                .copy()
            )
            top15["name"] = top15["player_id"].map(lambda x: names.get(int(x), str(x)))
            print("\n=== PRISM v3 2026-27 TOP-15 (Final Date) ===", flush=True)
            print(
                top15[
                    ["name", "off", "def", "net", "off_prior", "def_prior", "off_rapm", "def_rapm"]
                ].to_string(index=False),
                flush=True,
            )
            summary["top15_2026_27"] = top15[
                [
                    "player_id",
                    "name",
                    "off",
                    "def",
                    "net",
                    "off_prior",
                    "def_prior",
                    "off_rapm",
                    "def_rapm",
                ]
            ].to_dict(orient="records")

    # Optional 31-season historical snapshots (final date of every season 1997..max_s)
    if args.history:
        names = _load_player_names(REPO_ROOT)
        hist_snaps: dict[int, list[dict[str, Any]]] = {}
        print("\n=== 31-SEASON HISTORICAL TOP-5 SNAPSHOTS (End of Each Season) ===", flush=True)
        for y in range(cfg.first_season_end, max_s + 1):
            if y not in dp_map or not dp_map[y]:
                continue
            last_dy = max(dp_map[y])
            bo_y, bd_y = solve_prior_weights_for_season(store, res.season_eqs, res.spec, y)
            df_y = solve_season_daily(
                store,
                sm,
                dp_map,
                ids_u,
                y,
                bo_y,
                bd_y,
                include_company=cfg.use_company_kept,
                dates_override=[last_dy],
            )
            t5 = df_y.nlargest(5, "net").copy()
            t5["name"] = t5["player_id"].map(lambda x: names.get(int(x), str(x)))
            hist_snaps[y] = [
                {
                    "player_id": int(r.player_id),
                    "name": str(r.name),
                    "off": round(float(r.off), 2),
                    "def": round(float(r._asdict()["def"]), 2),
                    "net": round(float(r.net), 2),
                }
                for r in t5.itertuples(index=False)
            ]
            s_str = ", ".join(f"{r['name']} ({r['net']:+.1f})" for r in hist_snaps[y])
            print(f"  {y - 1}-{str(y)[-2:]}: {s_str}", flush=True)
        summary["historical_top5"] = hist_snaps

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(summary, indent=2))
    print(f"\nSaved evaluation report to {args.out} in {time.time() - t0:.1f}s", flush=True)


if __name__ == "__main__":
    main()
