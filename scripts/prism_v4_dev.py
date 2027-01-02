"""High-power 6-season (2019-24, ~7,300 games) pre-holdout DEV selection for PRISM v4 (#1067).

Strictly ``phase="dev"`` (``max_season_end = 2024``): ZERO 2025-27 data ever enters memory.
Evaluates every candidate on ALL 6 pre-holdout seasons ``2019-24`` (pure walk-forward
``minutes_v3``, ~7,300 games, >2x the sample size of 2022-24 DEV!) PLUS Opening-Month early-season
RMSE (``team_gnum <= 12``) AND 2022-24 apples-to-apples comparisons against APEX, Actual EPM
exports, and Opus's 4th-gen EPM Replica (read-only benchmarks).
"""

from __future__ import annotations

import argparse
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
    prepare_eval_context,
    score_ratings_on_engine,
)
from bil.models.prism.v3_inputs import PrismV3Sources, PrismV3Store
from bil.models.prism.v3_solver import BlockEquations
from bil.models.prism.v4_model import (
    PrismV4Config,
    PrismV4SkillModel,
    build_v4_prior_features,
    compute_v4_season_block_equations,
    run_prism_v4,
    solve_v4_prior_weights,
)

CACHE_DIR = Path(
    "/Users/andrewcukierwar/.gemini/antigravity-cli/brain/413b8df0-afcc-4629-ba4c-bdffd6e11678/scratch/prism_v3_cache"
)
EVAL_SEASONS = [2018, 2019, 2020, 2021, 2022, 2023, 2024]
SCORE_SEASONS_6Y = [2019, 2020, 2021, 2022, 2023, 2024]
SCORE_SEASONS_3Y = [2022, 2023, 2024]
SKILL_FALLBACKS = {"p_usg": 0.18, "p_tov_100": 2.5, "p_fg3a_100": 5.5}


def _load_6y_eval_panel() -> tuple[pd.DataFrame, pd.DataFrame, set[int]]:
    mins = pd.read_parquet(CACHE_DIR / "mins_v3_dev2018_24.parquet")
    mins = mins[mins["season_end"] >= 2018].copy()
    early_games = set(
        mins.loc[(mins["team_gnum"] <= 12) & (mins["is_po"] == 0), "game"].astype(np.int64).unique()
    )
    with duckdb.connect(config={"threads": 4}) as db:
        gc = db.execute(f"""
            WITH g AS (
                SELECT game_id::BIGINT AS game, season + 1 AS season_end, game_date::DATE AS gd,
                       team_id::BIGINT AS team_id, designated_home::BOOL AS home,
                       coalesce(neutral_site, false)::INT AS neutral,
                       coalesce(covid_era, false)::INT AS covid,
                       coalesce(b2b, false)::INT AS b2b,
                       coalesce(rest_days, 2)::DOUBLE AS rest_days,
                       coalesce(denver_or_salt_lake, false)::INT AS alt,
                       coalesce(eliminated_by_wins_bound, false)::INT AS elim
                FROM '{DEFAULT_UPSTREAM_DIR}/game_context.parquet' WHERE season BETWEEN 2017 AND 2023
            ),
            y AS (
                SELECT l.game_id::BIGINT AS game,
                       sum(CASE WHEN g.home THEN l.pts ELSE -l.pts END)::DOUBLE AS y
                FROM '{DEFAULT_UPSTREAM_DIR}/logs_2027.parquet' l
                JOIN g ON g.game = l.game_id::BIGINT AND g.team_id = l.team_id::BIGINT
                WHERE l.season_end BETWEEN 2018 AND 2024
                GROUP BY 1
            )
            SELECT h.game, h.season_end, h.gd, h.team_id AS home_id, a.team_id AS away_id,
                   1 - h.neutral AS court,
                   (1 - h.neutral) * (1 - h.covid) AS court_clean,
                   (1 - h.neutral) * h.covid AS court_covid,
                   a.b2b - h.b2b AS b2b_diff,
                   h.b2b::DOUBLE AS hb2b, a.b2b::DOUBLE AS ab2b,
                   least(h.rest_days, 4) - least(a.rest_days, 4) AS rest_diff,
                   h.alt * (1 - h.neutral) AS home_alt,
                   a.elim - h.elim AS elim_diff, y.y
            FROM g h JOIN g a ON a.game = h.game AND NOT a.home JOIN y ON y.game = h.game WHERE h.home
        """).df()
    return mins, gc, early_games


def _score_6y(
    mins: pd.DataFrame,
    gc: pd.DataFrame,
    early_games: set[int],
    ratings: pd.DataFrame,
    *,
    extra_ridge: float = 500.0,
) -> dict[str, Any]:
    need = ["player_id", "day", "off", "def"] + [c for c in SKILL_FALLBACKS if c in ratings.columns]
    rat = (
        ratings[need]
        .rename(columns={"off": "o", "def": "d"})
        .drop_duplicates(["player_id", "day"])
        .copy()
    )
    rat["day"] = rat["day"].astype(np.int64)
    rat["player_id"] = rat["player_id"].astype(np.int64)
    m = pd.merge_asof(
        mins.sort_values("day").reset_index(drop=True),
        rat.sort_values("day"),
        on="day",
        by="player_id",
        direction="backward",
        tolerance=14,
    )
    m["o"] = m["o"].fillna(-1.8)
    m["d"] = m["d"].fillna(-0.4)
    for sc, fb in SKILL_FALLBACKS.items():
        m[sc] = m[sc].fillna(fb) if sc in m.columns else fb
    m = m.merge(gc[["game", "home_id"]], on="game", how="inner")
    w = np.where(m["team_id"] == m["home_id"], 1.0, -1.0) * m["min_v3"].fillna(0.0) / 48.0
    tmp = (
        pd.DataFrame(
            {
                "game": m["game"],
                "o_diff": w * m["o"],
                "d_diff": w * m["d"],
                "s_usg": w * m["p_usg"],
                "s_tov": w * m["p_tov_100"],
                "s_3pa": w * m["p_fg3a_100"],
            }
        )
        .groupby("game", as_index=False)
        .sum()
    )
    g = (
        gc.merge(tmp, on="game", how="inner")
        .sort_values(["season_end", "gd", "game"])
        .reset_index(drop=True)
    )
    g["team_resid"] = ege.compute_causal_team_residual(g, prior_k=22.0, decay=0.96)
    g["causal_hca"] = ege.compute_causal_hca(g)

    preds, _ = ege.fit_predict_game_margin(
        g,
        eval_seasons=SCORE_SEASONS_6Y,
        core_cols=ege.GAME_ENGINE_CORE_COLS,
        extra_cols=ege.GAME_ENGINE_EXTRA_COLS,
        extra_ridge=extra_ridge,
        min_train_season=2018,
    )
    ev = g[["game", "season_end", "gd", "y"]].copy()
    ev["pred"] = preds
    ev = ev[ev["season_end"].isin(SCORE_SEASONS_6Y) & ev["pred"].notna()].copy()

    r_6y = round(ege.rmse(ev["y"].to_numpy(float), ev["pred"].to_numpy(float)), 4)
    ev_early = ev[ev["game"].isin(early_games)]
    r_early = round(ege.rmse(ev_early["y"].to_numpy(float), ev_early["pred"].to_numpy(float)), 4)
    ev_3y = ev[ev["season_end"].isin(SCORE_SEASONS_3Y)]
    r_3y = round(ege.rmse(ev_3y["y"].to_numpy(float), ev_3y["pred"].to_numpy(float)), 4)
    ev_1921 = ev[ev["season_end"].isin([2019, 2020, 2021])]
    r_1921 = round(ege.rmse(ev_1921["y"].to_numpy(float), ev_1921["pred"].to_numpy(float)), 4)
    return {
        "rmse_6y": r_6y,
        "n_6y": int(len(ev)),
        "rmse_19_21": r_1921,
        "rmse_22_24": r_3y,
        "rmse_early": r_early,
        "preds": ev,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument(
        "--verify-frozen",
        action="store_true",
        help="Run clean stride-1 verification of frozen default PrismV4Config on 6Y (2019-24) and 3Y (2022-24 T-0)",
    )
    cli_args = parser.parse_args()
    t0 = time.time()
    mins, gc, early_games = _load_6y_eval_panel()
    g_gnum = mins.groupby("game")["team_gnum"].min().to_dict()
    g_po = mins.groupby("game")["is_po"].max().to_dict()

    with duckdb.connect(config={"threads": 4}) as db:
        apex_r = db.execute(f"""
            SELECT player_id::BIGINT AS player_id,
                   date_diff('day', DATE '1990-01-01', game_date::DATE)::BIGINT AS day,
                   o_rating::DOUBLE AS off, d_rating::DOUBLE AS def
            FROM '{DEFAULT_UPSTREAM_DIR}/ratings_apex_daily_2027.parquet'
            WHERE season_end BETWEEN 2018 AND 2024
        """).df()
        rep_r = db.execute("""
            SELECT nba_id::BIGINT AS player_id, day::BIGINT AS day,
                   o_held AS off, d_held AS def, p_usg, p_tov_100, p_fg3a_100
            FROM '/Volumes/Mini SSD/bil-epm2-out/final/daily.parquet'
            WHERE season BETWEEN 2018 AND 2024
        """).df()
        exp_r = db.execute("""
            SELECT nba_id::BIGINT AS player_id, day::BIGINT AS day,
                   oepm AS off, depm AS def, p_usg, p_tov_100, p_fg3a_100
            FROM '/Volumes/Mini SSD/bil-epm2-out/final/exports.parquet'
            WHERE season BETWEEN 2018 AND 2024
        """).df()

    apx_sc = _score_6y(mins, gc, early_games, apex_r)
    rep_sc = _score_6y(mins, gc, early_games, rep_r)
    exp_sc = _score_6y(mins, gc, early_games, exp_r)
    print(
        f"[REF 6Y n={apx_sc['n_6y']}] APEX:         6Y={apx_sc['rmse_6y']:.4f} | 19-21={apx_sc['rmse_19_21']:.4f} | 22-24={apx_sc['rmse_22_24']:.4f} | Early={apx_sc['rmse_early']:.4f}",
        flush=True,
    )
    print(
        f"[REF 6Y n={rep_sc['n_6y']}] Opus Replica: 6Y={rep_sc['rmse_6y']:.4f} | 19-21={rep_sc['rmse_19_21']:.4f} | 22-24={rep_sc['rmse_22_24']:.4f} | Early={rep_sc['rmse_early']:.4f}",
        flush=True,
    )
    print(
        f"[REF 6Y n={exp_sc['n_6y']}] Actual EPM:   6Y={exp_sc['rmse_6y']:.4f} | 19-21={exp_sc['rmse_19_21']:.4f} | 22-24={exp_sc['rmse_22_24']:.4f} | Early={exp_sc['rmse_early']:.4f}",
        flush=True,
    )

    if cli_args.verify_frozen:
        frozen_cfg = PrismV4Config(phase="dev", max_season_end=2024)
        store = PrismV3Store(PrismV3Sources(), frozen_cfg.to_store_config())
        sm = PrismV4SkillModel.fit_walk_forward(store, skill_ridge=frozen_cfg.skill_ridge)
        res = run_prism_v4(store, frozen_cfg, eval_seasons=EVAL_SEASONS, skill_model=sm)
        df_v4 = res.ratings

        # 4-block attribution check
        err_tot = float(
            max(
                np.max(np.abs(df_v4["off"] - (df_v4["off_prior"] + df_v4["off_rapm"]))),
                np.max(np.abs(df_v4["def"] - (df_v4["def_prior"] + df_v4["def_rapm"]))),
            )
        )
        sum_o = (
            df_v4["off_blk_skills"]
            + df_v4["off_blk_counts"]
            + df_v4["off_blk_matchups"]
            + df_v4["off_blk_company"]
            - df_v4["off_center"]
        )
        sum_d = (
            df_v4["def_blk_skills"]
            + df_v4["def_blk_counts"]
            + df_v4["def_blk_matchups"]
            + df_v4["def_blk_company"]
            - df_v4["def_center"]
        )
        err_blk = float(
            max(
                np.max(np.abs(df_v4["off_prior"] - sum_o)),
                np.max(np.abs(df_v4["def_prior"] - sum_d)),
            )
        )

        # 6-year pre-holdout evaluation (n=7,562)
        sc6 = _score_6y(mins, gc, early_games, df_v4)
        p6 = sc6["preds"].assign(
            gnum=sc6["preds"]["game"].map(g_gnum), is_po=sc6["preds"]["game"].map(g_po)
        )
        b1 = p6[(p6["gnum"] <= 5) & (p6["is_po"] == 0)]
        b2 = p6[(p6["gnum"].between(6, 12)) & (p6["is_po"] == 0)]
        b3 = p6[(p6["gnum"] >= 13) | (p6["is_po"] == 1)]
        d6_a, lo6_a, hi6_a = ege.weekly_bootstrap_rmse_diff(
            p6["y"].to_numpy(float),
            p6["pred"].to_numpy(float),
            apx_sc["preds"]["pred"].to_numpy(float),
            p6["gd"],
        )
        d6_r, lo6_r, hi6_r = ege.weekly_bootstrap_rmse_diff(
            p6["y"].to_numpy(float),
            p6["pred"].to_numpy(float),
            rep_sc["preds"]["pred"].to_numpy(float),
            p6["gd"],
        )
        d6_e, lo6_e, hi6_e = ege.weekly_bootstrap_rmse_diff(
            p6["y"].to_numpy(float),
            p6["pred"].to_numpy(float),
            exp_sc["preds"]["pred"].to_numpy(float),
            p6["gd"],
        )
        print("\n=== CLEAN-RUN FROZEN PRISM v4 (stride=1, zero pickles) ===", flush=True)
        print(
            f"  6Y (2019-24, n={sc6['n_6y']}): {sc6['rmse_6y']:.4f} | 19-21={sc6['rmse_19_21']:.4f} | 22-24={sc6['rmse_22_24']:.4f} | "
            f"g1-5={ege.rmse(b1['y'], b1['pred']):.4f} g6-12={ege.rmse(b2['y'], b2['pred']):.4f} g13+={ege.rmse(b3['y'], b3['pred']):.4f}",
            flush=True,
        )
        print(
            f"  6Y diffs: vsAPEX={d6_a:+.4f} [{lo6_a:+.4f},{hi6_a:+.4f}] | vsRep={d6_r:+.4f} [{lo6_r:+.4f},{hi6_r:+.4f}] | vsEPM={d6_e:+.4f} [{lo6_e:+.4f},{hi6_e:+.4f}]",
            flush=True,
        )

        # Also score apples-to-apples on Neon 3Y 2022-24 engine_v3_t0_late (n=3,943 ALL / 3,690 RS)
        ctx3 = prepare_eval_context(
            phase="dev", max_season_end=2024, cache_path=CACHE_DIR / "mins_v3_dev2024.parquet"
        )
        rs_g = set(
            ctx3.mins_panel.loc[ctx3.mins_panel["is_po"] == 0, "game"].astype(np.int64).unique()
        )
        sc3 = score_ratings_on_engine(
            ctx3,
            df_v4[df_v4["season_end"] >= 2020],
            eval_seasons=[2022, 2023, 2024],
            min_col="min_v3_t0",
        )
        sc3_a = score_ratings_on_engine(
            ctx3,
            apex_r[apex_r["day"] >= 10_800],
            eval_seasons=[2022, 2023, 2024],
            min_col="min_v3_t0",
        )
        sc3_r = score_ratings_on_engine(
            ctx3,
            rep_r[rep_r["day"] >= 10_800],
            eval_seasons=[2022, 2023, 2024],
            min_col="min_v3_t0",
        )
        sc3_e = score_ratings_on_engine(
            ctx3,
            exp_r[exp_r["day"] >= 10_800],
            eval_seasons=[2022, 2023, 2024],
            min_col="min_v3_t0",
        )
        p3 = sc3["preds"]
        m_rs = p3["game"].isin(rs_g).to_numpy()
        r3_rs = round(
            ege.rmse(p3.loc[m_rs, "y"].to_numpy(float), p3.loc[m_rs, "pred"].to_numpy(float)), 4
        )
        d3_a, lo3_a, hi3_a = ege.weekly_bootstrap_rmse_diff(
            p3["y"].to_numpy(float),
            p3["pred"].to_numpy(float),
            sc3_a["preds"]["pred"].to_numpy(float),
            p3["gd"],
        )
        d3_r, lo3_r, hi3_r = ege.weekly_bootstrap_rmse_diff(
            p3["y"].to_numpy(float),
            p3["pred"].to_numpy(float),
            sc3_r["preds"]["pred"].to_numpy(float),
            p3["gd"],
        )
        d3_e, lo3_e, hi3_e = ege.weekly_bootstrap_rmse_diff(
            p3["y"].to_numpy(float),
            p3["pred"].to_numpy(float),
            sc3_e["preds"]["pred"].to_numpy(float),
            p3["gd"],
        )
        print(
            f"  3Y T-0 (2022-24, n={sc3['games']}): ALL={sc3['pooled_rmse']:.4f} | RS={r3_rs:.4f} | ridge={sc3['selected_ridge']} | miss={sc3['missing_min_share']:.5f}",
            flush=True,
        )
        print(
            f"  3Y T-0 diffs: vsAPEX={d3_a:+.4f} [{lo3_a:+.4f},{hi3_a:+.4f}] | vsRep={d3_r:+.4f} [{lo3_r:+.4f},{hi3_r:+.4f}] | vsEPM={d3_e:+.4f} [{lo3_e:+.4f},{hi3_e:+.4f}]",
            flush=True,
        )
        d24 = df_v4[df_v4["season_end"] == 2024]
        v24 = d24[d24["seen"] >= 1000.0]
        r24 = d24[d24["seen"] == 0.0]
        print(
            f"  2024 Vets (seen>=1k): O sd={v24['off'].std():.2f} (Or={v24['off_rapm'].std():.2f}) | D sd={v24['def'].std():.2f} (Dr={v24['def_rapm'].std():.2f})",
            flush=True,
        )
        print(
            f"  2024 Pre-debut (seen==0, n={len(r24)}): O mean={r24['off'].mean():.2f} sd={r24['off'].std():.2f} | D mean={r24['def'].mean():.2f} sd={r24['def'].std():.2f}",
            flush=True,
        )
        print(
            f"  Attribution max err: tot={err_tot:.2e} blk={err_blk:.2e} ({time.time() - t0:.1f}s)",
            flush=True,
        )
        out_v = CACHE_DIR / "prism_v4_clean_dev_verification.json"
        out_v.write_text(
            json.dumps(
                {
                    "rmse_6y": sc6["rmse_6y"],
                    "rmse_6y_vs_apex": [round(d6_a, 4), round(lo6_a, 4), round(hi6_a, 4)],
                    "rmse_6y_vs_rep": [round(d6_r, 4), round(lo6_r, 4), round(hi6_r, 4)],
                    "rmse_6y_vs_epm": [round(d6_e, 4), round(lo6_e, 4), round(hi6_e, 4)],
                    "g1_5": round(ege.rmse(b1["y"], b1["pred"]), 4),
                    "g6_12": round(ege.rmse(b2["y"], b2["pred"]), 4),
                    "g13_plus": round(ege.rmse(b3["y"], b3["pred"]), 4),
                    "rmse_3y_t0_all": sc3["pooled_rmse"],
                    "rmse_3y_t0_rs": r3_rs,
                    "rmse_3y_vs_apex": [round(d3_a, 4), round(lo3_a, 4), round(hi3_a, 4)],
                    "rmse_3y_vs_rep": [round(d3_r, 4), round(lo3_r, 4), round(hi3_r, 4)],
                    "rmse_3y_vs_epm": [round(d3_e, 4), round(lo3_e, 4), round(hi3_e, 4)],
                    "attribution_max_err": {"tot": err_tot, "blk": err_blk},
                },
                indent=2,
            )
        )
        return

    # Load native store + Stage-1 offseason-safe Expected Skills ONCE!
    base_cfg = PrismV4Config(phase="dev", max_season_end=2024)
    store = PrismV3Store(PrismV3Sources(), base_cfg.to_store_config())
    sm = PrismV4SkillModel.fit_walk_forward(store, skill_ridge=base_cfg.skill_ridge)
    ids_u = store.all_panel_player_ids()
    print(
        f"[SETUP] Native store + V4 offseason-safe Stage-1 ready in {time.time() - t0:.1f}s",
        flush=True,
    )

    # Build day_pieces for 3 clean target choices on 1997..2024
    dp_la = {
        y: store.load_season_panel_days(y, ids_u, use_leverage=False, defense_xpts_blend=0.0)
        for y in range(1997, 2025)
    }
    dp_la_lev = {
        y: store.load_season_panel_days(y, ids_u, use_leverage=True, defense_xpts_blend=0.0)
        for y in range(1997, 2025)
    }
    dp_mix25 = {
        y: store.load_season_panel_days(y, ids_u, use_leverage=True, defense_xpts_blend=0.25)
        for y in range(1997, 2025)
    }
    dp_mix50 = {
        y: store.load_season_panel_days(y, ids_u, use_leverage=True, defense_xpts_blend=0.50)
        for y in range(1997, 2025)
    }

    # Run Pass 1 ONCE on pure luck-adj Y[:, 1] (real RAPM h=220, pull=0.022/0.025) to attach Pass-2 company!
    p1_res = run_prism_v4(
        store,
        base_cfg,
        eval_seasons=[2024],
        skill_model=sm,
        day_pieces_by_season=dp_la,
        all_ids=ids_u,
    )
    p2_eqs_la = p1_res.season_eqs
    p2_spec = p1_res.spec
    print(
        f"[PASS1+2] Company attached & p2_eqs_la ready in {time.time() - t0:.1f}s (p_dim={len(p2_spec.feature_names)})",
        flush=True,
    )

    # Precompute Z_daily stride-2 across ALL 7 seasons 2018..2024 ONCE!
    z_cache: dict[
        int,
        list[
            tuple[
                int,
                np.ndarray,
                np.ndarray,
                np.ndarray,
                np.ndarray,
                np.ndarray,
                np.ndarray,
                np.ndarray,
                np.ndarray,
            ]
        ],
    ] = {}
    for es in EVAL_SEASONS:
        past_s = {
            y: dp_la[y]
            for y in range(max(1997, es - ed.SEASONS + 1), es + 1)
            if y in dp_la and dp_la[y]
        }
        s_days = sorted(past_s[es])
        dates = s_days[::2]
        if dates[-1] != s_days[-1]:
            dates.append(s_days[-1])
        who_idx, _ = ed.walk(past_s, dates, es, len(ids_u), 220.0, 0.0)
        who_pids = ids_u[who_idx]
        rows_es = []
        for d in dates:
            rostered = store.rostered_on_window(d, lookback_days=45)
            extra = np.setdiff1d(rostered, who_pids)
            cand = np.concatenate([who_pids, extra]) if len(extra) else who_pids
            z_mat, _, f_dict = build_v4_prior_features(
                store, sm, cand, d, eval_season=es, include_company=True, use_fast_count_memory=True
            )
            active_c = (f_dict["seen"] > 0.0) & (f_dict["gap"] <= 260.0)
            if not active_c.any():
                active_c = np.ones(len(cand), dtype=bool)
            w_c = np.maximum(f_dict["minutes_g40"][active_c], 1.0)
            em = np.flatnonzero(
                np.isin(cand, rostered) | ((f_dict["seen"] > 0.0) & (f_dict["gap"] <= 60.0))
            )
            rows_es.append(
                (
                    d,
                    cand,
                    z_mat.astype(np.float32),
                    active_c,
                    w_c,
                    em,
                    f_dict["p_usg"][em].astype(np.float32),
                    f_dict["p_tov_100"][em].astype(np.float32),
                    f_dict["p_fg3a_100"][em].astype(np.float32),
                )
            )
        z_cache[es] = rows_es
    print(f"[Z_CACHE] Precomputed 2018..2024 stride-2 Z in {time.time() - t0:.1f}s", flush=True)

    def eval_batch(
        cfgs: list[tuple[str, PrismV4Config]],
        eqs: dict[int, BlockEquations],
        dp_use: dict[int, dict[int, ed.Day]],
        *,
        half_fast: float = 220.0,
        pull_fast: tuple[float, float] = (0.022, 0.025),
        wf: float = 1.0,
        half_slow: float = 700.0,
        pull_slow: tuple[float, float] = (0.012, 0.016),
    ) -> tuple[dict[str, pd.DataFrame], dict[str, dict[str, float]]]:
        k_cfg = len(cfgs)
        w_by_cfg = [
            {es: solve_v4_prior_weights(c, eqs, p2_spec, es) for es in EVAL_SEASONS}
            for _, c in cfgs
        ]
        frames: dict[str, list[pd.DataFrame]] = {nm: [] for nm, _ in cfgs}
        stats: dict[str, list[tuple[float, float, float, float]]] = {nm: [] for nm, _ in cfgs}
        use_dual = wf < 0.999
        for es in EVAL_SEASONS:
            past_s = {
                y: dp_use[y]
                for y in range(max(1997, es - ed.SEASONS + 1), es + 1)
                if y in dp_use and dp_use[y]
            }
            dates = [r[0] for r in z_cache[es]]
            who_idx, steps_f = ed.walk(past_s, dates, es, len(ids_u), half_fast, 0.0)
            steps_s = (
                ed.walk(past_s, dates, es, len(ids_u), half_slow, 0.0)[1] if use_dual else None
            )
            n_who = len(who_idx)
            for (day, gf, rf), rec in zip(steps_f, z_cache[es], strict=True):
                gs, rs = next(steps_s)[1:] if (use_dual and steps_s is not None) else (None, None)
                _, cand, z32, active_c, w_c, em, p_usg, p_tov, p_3pa = rec
                z_mat = z32.astype(np.float64)
                n_c = len(cand)
                prior_3d = np.zeros((n_c, 2, k_cfg), dtype=np.float64)
                for ci, (_, c) in enumerate(cfgs):
                    bo, bd = w_by_cfg[ci][es]
                    prior_3d[:, 0, ci] = c.prior_scale_off * (z_mat @ bo)
                    prior_3d[:, 1, ci] = c.prior_scale_def * (z_mat @ bd)
                raw_3d = prior_3d.copy()
                if n_who > 0:
                    sf = ed.ratings(gf, rf, prior_3d[:n_who], pull_fast)
                    if use_dual and gs is not None and rs is not None:
                        ss = ed.ratings(gs, rs, prior_3d[:n_who], pull_slow)
                        raw_3d[:n_who] = wf * sf + (1.0 - wf) * ss
                    else:
                        raw_3d[:n_who] = sf
                day_arr = np.full(len(em), day, dtype=np.int64)
                pids_em = cand[em]
                for ci, (nm, _) in enumerate(cfgs):
                    oc = float(np.average(raw_3d[active_c, 0, ci], weights=w_c))
                    dc = float(np.average(raw_3d[active_c, 1, ci], weights=w_c))
                    o_v = raw_3d[em, 0, ci] - oc
                    d_v = raw_3d[em, 1, ci] - dc
                    if es == 2024:
                        or_v = raw_3d[em, 0, ci] - prior_3d[em, 0, ci]
                        dr_v = raw_3d[em, 1, ci] - prior_3d[em, 1, ci]
                        stats[nm].append(
                            (
                                float(o_v.std()),
                                float(d_v.std()),
                                float(or_v.std()),
                                float(dr_v.std()),
                            )
                        )
                    frames[nm].append(
                        pd.DataFrame(
                            {
                                "day": day_arr,
                                "player_id": pids_em,
                                "off": o_v,
                                "def": d_v,
                                "p_usg": p_usg,
                                "p_tov_100": p_tov,
                                "p_fg3a_100": p_3pa,
                            }
                        )
                    )
        stat_out = {
            nm: {
                "O_sd": round(float(np.mean([x[0] for x in v])), 2),
                "D_sd": round(float(np.mean([x[1] for x in v])), 2),
                "Or_sd": round(float(np.mean([x[2] for x in v])), 2),
                "Dr_sd": round(float(np.mean([x[3] for x in v])), 2),
            }
            for nm, v in stats.items()
        }
        return {nm: pd.concat(fs, ignore_index=True) for nm, fs in frames.items()}, stat_out

    results: dict[str, Any] = {}

    def _report(nm: str, sc: dict[str, Any], st_d: dict[str, float]) -> None:
        d6, lo6, hi6 = ege.weekly_bootstrap_rmse_diff(
            sc["preds"]["y"].to_numpy(float),
            sc["preds"]["pred"].to_numpy(float),
            rep_sc["preds"]["pred"].to_numpy(float),
            sc["preds"]["gd"],
        )
        print(
            f"  {nm:34s} | 6Y={sc['rmse_6y']:.4f} (vsRep {d6:+.4f} [{lo6:+.4f},{hi6:+.4f}]) | "
            f"19-21={sc['rmse_19_21']:.4f} | 22-24={sc['rmse_22_24']:.4f} | Early={sc['rmse_early']:.4f} | {st_d}",
            flush=True,
        )
        results[nm] = {
            "rmse_6y": sc["rmse_6y"],
            "vs_rep_6y": [round(d6, 4), round(lo6, 4), round(hi6, 4)],
            "rmse_19_21": sc["rmse_19_21"],
            "rmse_22_24": sc["rmse_22_24"],
            "rmse_early": sc["rmse_early"],
            "spread_2024": st_d,
        }

    # --- SWEEP 1: Prior Penalty Calibration on Pure Luck-Adj Y[:, 1] (real RAPM h=220, p=0.022/0.025) ---
    print(
        "\n=== SWEEP 1: V4 PRIOR PENALTIES (Y[:, 1] luck-adj, h=220, p=0.022/0.025) ===", flush=True
    )
    pen_cfgs = [
        ("v4_p1_base", base_cfg),
        (
            "v4_p1_clean_tight_def",
            replace(
                base_cfg,
                pull_b_skills_off=0.002,
                pull_b_skills_def=0.02,
                pull_b_curves_off=0.05,
                pull_b_curves_def=0.25,
                pull_b_products_off=0.50,
                pull_b_products_def=2.00,
                pull_b_counts_off=0.20,
                pull_b_counts_def=0.60,
                pull_b_matchup_off=1.50,
                pull_b_matchup_def=0.60,
                pull_b_company_off=0.20,
                pull_b_company_def=0.50,
            ),
        ),
        (
            "v4_p1_epm_like_wide",
            replace(
                base_cfg,
                pull_b_skills_off=0.0005,
                pull_b_skills_def=0.005,
                pull_b_curves_off=0.02,
                pull_b_curves_def=0.08,
                pull_b_products_off=1.00,
                pull_b_products_def=2.00,
                pull_b_counts_off=0.15,
                pull_b_counts_def=0.25,
                pull_b_matchup_off=1.00,
                pull_b_matchup_def=0.25,
                pull_b_company_off=0.20,
                pull_b_company_def=0.30,
            ),
        ),
        (
            "v4_p1_strong_reg",
            replace(
                base_cfg,
                pull_b_skills_off=0.005,
                pull_b_skills_def=0.05,
                pull_b_curves_off=0.20,
                pull_b_curves_def=0.60,
                pull_b_products_off=2.00,
                pull_b_products_def=5.00,
                pull_b_counts_off=0.60,
                pull_b_counts_def=1.50,
                pull_b_matchup_off=3.00,
                pull_b_matchup_def=1.50,
                pull_b_company_off=0.50,
                pull_b_company_def=1.00,
            ),
        ),
        (
            "v4_p1_very_strong_def",
            replace(
                base_cfg,
                pull_b_skills_off=0.002,
                pull_b_skills_def=0.08,
                pull_b_curves_off=0.10,
                pull_b_curves_def=1.50,
                pull_b_products_off=1.50,
                pull_b_products_def=8.00,
                pull_b_counts_off=0.30,
                pull_b_counts_def=2.50,
                pull_b_matchup_off=2.00,
                pull_b_matchup_def=2.00,
                pull_b_company_off=0.30,
                pull_b_company_def=1.50,
            ),
        ),
    ]
    dfs1, st1 = eval_batch(pen_cfgs, p2_eqs_la, dp_la)
    best_c, best_r6 = base_cfg, float("inf")
    for nm, ci in pen_cfgs:
        sc = _score_6y(mins, gc, early_games, dfs1[nm])
        _report(nm, sc, st1[nm])
        if sc["rmse_6y"] < best_r6:
            best_r6, best_c = sc["rmse_6y"], ci

    # --- SWEEP 2: Defense Target (pure Y[:,1] vs lev vs 25% xPts vs 50% xPts) on ALL 6Y! ---
    print("\n=== SWEEP 2: DEFENSE TARGET & LEVERAGE ON 6Y (19-24) ===", flush=True)
    p2_eqs_la_lev = {
        y: compute_v4_season_block_equations(
            store, sm, best_c, y, dp_la_lev[y], ids_u, include_company=True
        )[0]
        for y in range(1997, 2024)
    }
    p2_eqs_mix25 = {
        y: compute_v4_season_block_equations(
            store, sm, best_c, y, dp_mix25[y], ids_u, include_company=True
        )[0]
        for y in range(1997, 2024)
    }
    p2_eqs_mix50 = {
        y: compute_v4_season_block_equations(
            store, sm, best_c, y, dp_mix50[y], ids_u, include_company=True
        )[0]
        for y in range(1997, 2024)
    }

    best_tgt_nm, best_eqs, best_dp, best_t_r6 = "", p2_eqs_la, dp_la, float("inf")
    for tnm, eq_t, dp_t in [
        ("tgt_Y1_nolev", p2_eqs_la, dp_la),
        ("tgt_Y1_lev", p2_eqs_la_lev, dp_la_lev),
        ("tgt_75Y1_25Y2_lev", p2_eqs_mix25, dp_mix25),
        ("tgt_50Y1_50Y2_lev", p2_eqs_mix50, dp_mix50),
    ]:
        dfs_t, st_t = eval_batch([(tnm, best_c)], eq_t, dp_t)
        sc = _score_6y(mins, gc, early_games, dfs_t[tnm])
        _report(tnm, sc, st_t[tnm])
        if sc["rmse_6y"] < best_t_r6:
            best_t_r6, best_tgt_nm, best_eqs, best_dp = sc["rmse_6y"], tnm, eq_t, dp_t
    print(f"  [BEST TARGET 6Y]: {best_tgt_nm} ({best_t_r6:.4f})", flush=True)

    # --- SWEEP 3: Stage-2B REAL RAPM Clock + Dual-Horizon Blend on 6Y! ---
    print("\n=== SWEEP 3: STAGE-2B REAL RAPM CLOCK & DUAL-HORIZON ON 6Y (19-24) ===", flush=True)
    best_clk_nm, best_clk_r6, best_clk_params = "", float("inf"), (220.0, 0.022, 0.025, 1.0)
    for cnm, hf, po, pd_v, wf in [
        ("clk_h220_p018_020_pure", 220.0, 0.018, 0.020, 1.0),
        ("clk_h220_p022_025_pure", 220.0, 0.022, 0.025, 1.0),
        ("clk_h220_p030_035_pure", 220.0, 0.030, 0.035, 1.0),
        ("clk_h300_p020_024_pure", 300.0, 0.020, 0.024, 1.0),
        ("clk_h300_p028_032_pure", 300.0, 0.028, 0.032, 1.0),
        ("clk_h400_p022_025_pure", 400.0, 0.022, 0.025, 1.0),
        ("clk_h450_p030_035_pure", 450.0, 0.030, 0.035, 1.0),
        ("clk_dual_220_700_wf0.70", 220.0, 0.022, 0.025, 0.70),
        ("clk_dual_220_700_wf0.50", 220.0, 0.022, 0.025, 0.50),
        ("clk_dual_220_700_wf0.35", 220.0, 0.022, 0.025, 0.35),
        ("clk_dual_300_700_wf0.50", 300.0, 0.022, 0.025, 0.50),
    ]:
        dfs_k, st_k = eval_batch(
            [(cnm, best_c)], best_eqs, best_dp, half_fast=hf, pull_fast=(po, pd_v), wf=wf
        )
        sc = _score_6y(mins, gc, early_games, dfs_k[cnm])
        _report(cnm, sc, st_k[cnm])
        if sc["rmse_6y"] < best_clk_r6:
            best_clk_r6, best_clk_nm, best_clk_params = sc["rmse_6y"], cnm, (hf, po, pd_v, wf)

    print(
        f"\n[BEST OVERALL 6Y]: {best_tgt_nm} + {best_clk_nm} -> {best_clk_r6:.4f} (params={best_clk_params})",
        flush=True,
    )
    out_p = CACHE_DIR / "prism_v4_dev_6y_summary.json"
    out_p.write_text(
        json.dumps(
            {
                "refs": {
                    "apex": {k: v for k, v in apx_sc.items() if k != "preds"},
                    "opus_replica": {k: v for k, v in rep_sc.items() if k != "preds"},
                    "actual_epm": {k: v for k, v in exp_sc.items() if k != "preds"},
                },
                "best_target": best_tgt_nm,
                "best_clock": best_clk_nm,
                "best_clock_params": best_clk_params,
                "results": results,
            },
            indent=2,
        )
    )
    print(f"Saved 6Y V4 DEV summary to {out_p} in {time.time() - t0:.1f}s!", flush=True)


if __name__ == "__main__":
    main()
