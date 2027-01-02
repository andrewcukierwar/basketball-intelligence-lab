"""Walk-forward game margin & win log-loss evaluation for PRISM (#1067).

Reuses the validated ``epm_game_engine`` + ``minutes_v3`` pipeline and adds JALEN's
bounded standings-pressure index (``bil_joint_context.pressure``). Strictly enforces
admissible season bounds so 2026-27 cannot be touched during development.
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pandas as pd  # type: ignore[import-untyped]
from scipy.special import ndtr  # type: ignore[import-untyped]

from bil.models import bil_joint_context as bjc
from bil.models import epm_game_engine as ege

from .config import MAX_DEV_SEASON_END, EvalPhase, require_admissible_season


def _compute_causal_standings_pressure(games_df: pd.DataFrame) -> pd.DataFrame:
    """Compute strictly pre-game JALEN bounded standings-pressure diff (home - away)."""
    g = games_df.sort_values(["season_end", "game_date", "game_id"]).reset_index(drop=True)
    p_diff = np.zeros(len(g), dtype=np.float64)
    for season_end, sub_idx in g.groupby("season_end", sort=True).groups.items():
        season_start = int(season_end) - 1
        total_rs = 72 if season_start == 2020 else 82
        wins: Counter[str] = Counter()
        played: Counter[str] = Counter()
        # Group by game_date so same-day games never update standings before other games that day
        sub = g.loc[sub_idx]
        # Only standard regular-season games (002...) count toward RS standings
        for _, day_df in sub.groupby("game_date", sort=True):
            for idx_row, row in day_df.iterrows():
                gid_str = str(int(row["game_id"])).zfill(10)
                if int(row.get("is_playoffs", 0)) == 1 or not gid_str.startswith("002"):
                    p_diff[idx_row] = 0.0
                    continue
                ht = str(int(row["home_tid"]))
                at = str(int(row["away_tid"]))
                if (
                    len(played) < 30
                    or played[ht] >= total_rs
                    or played[at] >= total_rs
                    or season_start == 2019
                ):
                    p_diff[idx_row] = 0.0
                    continue
                try:
                    hp = bjc.pressure(ht, season_start, wins, played)
                    ap = bjc.pressure(at, season_start, wins, played)
                    p_diff[idx_row] = hp - ap
                except ValueError:
                    p_diff[idx_row] = 0.0
            # Update standings AFTER all games on game_date
            for _, row in day_df.iterrows():
                gid_str = str(int(row["game_id"])).zfill(10)
                if int(row.get("is_playoffs", 0)) == 1 or not gid_str.startswith("002"):
                    continue
                ht = str(int(row["home_tid"]))
                at = str(int(row["away_tid"]))
                played[ht] += 1
                played[at] += 1
                if float(row["actual_margin"]) > 0:
                    wins[ht] += 1
                else:
                    wins[at] += 1
    out = g[["game_id"]].copy()
    out["pressure_diff"] = p_diff
    return out


def prepare_minutes_panel(
    upstream_dir: Path,
    *,
    min_train_season: int = 2018,
    max_season_end: int = MAX_DEV_SEASON_END,
    phase: EvalPhase = "dev",
    use_minutes_v3: bool = True,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, str]:
    """Load logs, context, and T-30 / minutes_v3 once so multiple rating models share them."""
    require_admissible_season(max_season_end, phase=phase)

    logs_p = upstream_dir / "logs_2027.parquet"
    min_p = upstream_dir / "minutes_v2_2027.parquet"
    ctx_p = upstream_dir / "game_context.parquet"
    apex_r_p = upstream_dir / "ratings_apex_daily_2027.parquet"

    with duckdb.connect(config={"threads": 4}) as db:
        logs = db.execute(
            """
            SELECT season_end::INT AS season_end,
                   game_date::DATE AS game_date,
                   game_id::BIGINT AS game,
                   team_id::BIGINT AS team_id,
                   player_id::BIGINT AS player_id,
                   home::INT AS home,
                   is_playoffs::INT AS is_playoffs,
                   m::DOUBLE AS m,
                   pts::DOUBLE AS pts
            FROM read_parquet(?)
            WHERE season_end >= 2015 AND season_end <= ?
            """,
            [str(logs_p), max_season_end],
        ).df()

        min_df = db.execute(
            """
            SELECT *
            FROM read_parquet(?)
            WHERE season_end >= 2017 AND season_end <= ?
            """,
            [str(min_p), max_season_end],
        ).df()

        ctx = db.execute(
            """
            SELECT game_id::BIGINT AS game,
                   game_date::DATE AS game_date,
                   team_id::BIGINT AS team_id,
                   designated_home::INT AS designated_home,
                   neutral_site::INT AS neutral_site,
                   covid_era::INT AS covid_era,
                   b2b::INT AS b2b
            FROM read_parquet(?)
            WHERE season <= ?
            """,
            [str(ctx_p), max_season_end],
        ).df()

    min_df["game"] = min_df["game_id"].astype(np.int64)
    min_df["game_date"] = pd.to_datetime(min_df["game_date"]).dt.date
    min_df["day"] = (
        pd.to_datetime(min_df["game_date"]) - pd.Timestamp("1990-01-01")
    ).dt.days.astype(np.int64)
    min_df["is_po"] = min_df["is_playoffs"].astype(np.int64)
    # Compute causal team game number within season
    tg = (
        min_df[["season_end", "team_id", "day", "game"]]
        .drop_duplicates()
        .sort_values(["season_end", "team_id", "day", "game"])
    )
    tg["team_gnum"] = tg.groupby(["season_end", "team_id"]).cumcount() + 1
    min_df = min_df.merge(
        tg[["season_end", "team_id", "game", "team_gnum"]],
        on=["season_end", "team_id", "game"],
        how="left",
    )
    logs["game_date"] = pd.to_datetime(logs["game_date"]).dt.date
    ctx["game_date"] = pd.to_datetime(ctx["game_date"]).dt.date

    min_col = "min_t30"
    if use_minutes_v3:
        cur_df, prior_df = ege.build_causal_player_mpg_history(
            logs, min_target_season=2017, max_target_season=max_season_end
        )
        with duckdb.connect(config={"threads": 4}) as db:
            apex_q = db.execute(
                """
                SELECT date_diff('day', DATE '1990-01-01', game_date::DATE)::BIGINT AS day,
                       player_id::BIGINT AS player_id,
                       o_rating::DOUBLE AS apex_o,
                       d_rating::DOUBLE AS apex_d
                FROM read_parquet(?)
                WHERE season_end >= 2017 AND season_end <= ?
                """,
                [str(apex_r_p), max_season_end],
            ).df()
        panel = ege.attach_minutes_v3_features(min_df, cur_df, prior_df, apex_q)
        eval_seasons = list(range(max(2018, min_train_season), max_season_end + 1))
        min_df = ege.fit_predict_minutes_v3(
            panel,
            eval_seasons,
            min_train_season=2017,
            model_type="catboost",
            seeds=(42, 7, 11),
            tau=6.0,
            p_play_cut=0.10,
        )
        min_col = "min_v3"
    return min_df, logs, ctx, min_col


def _build_game_panel(
    upstream_dir: Path,
    ratings_df: pd.DataFrame,
    *,
    min_train_season: int = 2018,
    max_season_end: int = MAX_DEV_SEASON_END,
    phase: EvalPhase = "dev",
    use_minutes_v3: bool = True,
    precomputed: tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, str] | None = None,
) -> tuple[pd.DataFrame, dict[str, dict[str, float]]]:
    """Aggregate player ratings onto T-30 minutes and join game context + outcomes."""
    require_admissible_season(max_season_end, phase=phase)
    if precomputed is not None:
        min_df, logs, ctx, min_col = precomputed
    else:
        min_df, logs, ctx, min_col = prepare_minutes_panel(
            upstream_dir,
            min_train_season=min_train_season,
            max_season_end=max_season_end,
            phase=phase,
            use_minutes_v3=use_minutes_v3,
        )
    min_metrics: dict[str, dict[str, float]] = {}

    # Join daily player ratings onto minutes rows (as-of latest rating <= game_date per player)
    r = ratings_df[["season_end", "game_date", "player_id", "off", "def"]].copy()
    r["game_date"] = pd.to_datetime(r["game_date"]).dt.date
    r = r.sort_values(["player_id", "game_date"]).reset_index(drop=True)

    # Exact (player_id, game_date) join first, fallback to latest prior date in same season
    m_sub = min_df[min_df["season_end"] >= min_train_season].copy()
    m_sub["day_ord"] = (
        pd.to_datetime(m_sub["game_date"]).to_numpy(dtype="datetime64[D]").astype(np.int64) + 719163
    ).astype(np.int32)
    r["day_ord"] = (
        pd.to_datetime(r["game_date"]).to_numpy(dtype="datetime64[D]").astype(np.int64) + 719163
    ).astype(np.int32)
    r_key = r["player_id"].to_numpy(np.int64) * 1_000_000 + r["day_ord"].to_numpy(np.int64)
    r_ord = np.argsort(r_key, kind="stable")
    r_key_s = r_key[r_ord]
    r_pid_s = r["player_id"].to_numpy(np.int64)[r_ord]
    r_off_s = r["off"].to_numpy(np.float64)[r_ord]
    r_def_s = r["def"].to_numpy(np.float64)[r_ord]

    want = m_sub["player_id"].to_numpy(np.int64) * 1_000_000 + m_sub["day_ord"].to_numpy(np.int64)
    at = np.searchsorted(r_key_s, want, side="right") - 1
    valid = (at >= 0) & (r_pid_s[np.maximum(at, 0)] == m_sub["player_id"].to_numpy(np.int64))
    m_sub["off"] = np.where(valid, r_off_s[np.maximum(at, 0)], -1.8)
    m_sub["def"] = np.where(valid, r_def_s[np.maximum(at, 0)], -0.4)

    # Aggregate team-level minute-weighted off/def (normalized to 240 min -> / 48.0 per 5 players)
    w = m_sub[min_col].to_numpy(np.float64)
    m_sub["w_off"] = w * m_sub["off"].to_numpy(np.float64)
    m_sub["w_def"] = w * m_sub["def"].to_numpy(np.float64)
    m_sub["w_min"] = w

    tm = m_sub.groupby(["season_end", "game_date", "game", "team_id"], as_index=False).agg(
        w_off=("w_off", "sum"),
        w_def=("w_def", "sum"),
        w_min=("w_min", "sum"),
        is_playoffs=("is_playoffs", "max"),
    )
    denom = np.maximum(tm["w_min"].to_numpy(np.float64), 1.0) / 5.0
    tm["team_off"] = tm["w_off"] / denom
    tm["team_def"] = tm["w_def"] / denom

    # Actual game points from box logs
    pts_tm = logs.groupby(["game", "team_id"], as_index=False)["pts"].sum()
    tm = tm.merge(pts_tm, on=["game", "team_id"], how="inner")
    tm = tm.merge(
        ctx[
            ["game", "team_id", "designated_home", "neutral_site", "covid_era", "b2b"]
        ].drop_duplicates(["game", "team_id"]),
        on=["game", "team_id"],
        how="inner",
    )

    home_df = tm[tm["designated_home"] == 1].copy()
    away_df = tm[tm["designated_home"] == 0].copy()
    g = home_df.merge(
        away_df,
        on=["season_end", "game_date", "game", "is_playoffs", "neutral_site", "covid_era"],
        suffixes=("_h", "_a"),
        how="inner",
    )
    g["home_tid"] = g["team_id_h"]
    g["away_tid"] = g["team_id_a"]
    g["game_id"] = g["game"]
    g["o_diff"] = g["team_off_h"] - g["team_off_a"]
    g["d_diff"] = g["team_def_h"] - g["team_def_a"]
    g["actual_margin"] = g["pts_h"] - g["pts_a"]
    g["home_b2b"] = g["b2b_h"].astype(np.float64)
    g["away_b2b"] = g["b2b_a"].astype(np.float64)
    g["is_neutral"] = g["neutral_site"].astype(np.float64)
    g["is_covid"] = g["covid_era"].astype(np.float64)

    # Causal rolling HCA + causal team residual + JALEN standings pressure
    g = g.sort_values(["season_end", "game_date", "game"]).reset_index(drop=True)
    # Causal rolling HCA from prior non-neutral non-COVID games
    hca_vals = np.zeros(len(g), dtype=np.float64)
    num_hca = 400.0 * 2.2
    den_hca = 400.0
    decay_hca = 0.9992
    for _, day_df in g.groupby("game_date", sort=True):
        cur_hca = num_hca / den_hca
        for idx_r, row in day_df.iterrows():
            hca_vals[idx_r] = 0.0 if row["is_neutral"] == 1.0 else cur_hca
        for _, row in day_df.iterrows():
            if row["is_neutral"] == 0.0 and row["is_covid"] == 0.0:
                num_hca = num_hca * decay_hca + float(row["actual_margin"])
                den_hca = den_hca * decay_hca + 1.0
    g["causal_hca"] = hca_vals

    # Causal shrunk within-season team residual (actual margin minus raw rating diff + hca)
    resid_diff = np.zeros(len(g), dtype=np.float64)
    for _, sub_idx in g.groupby("season_end", sort=True).groups.items():
        sub = g.loc[sub_idx]
        t_sum: dict[int, float] = {}
        t_cnt: dict[int, float] = {}
        k_shrink = 20.0
        for _, day_df in sub.groupby("game_date", sort=True):
            for idx_r, row in day_df.iterrows():
                ht = int(row["home_tid"])
                at = int(row["away_tid"])
                hr = t_sum.get(ht, 0.0) / (t_cnt.get(ht, 0.0) + k_shrink)
                ar = t_sum.get(at, 0.0) / (t_cnt.get(at, 0.0) + k_shrink)
                resid_diff[idx_r] = hr - ar
            for _, row in day_df.iterrows():
                ht = int(row["home_tid"])
                at = int(row["away_tid"])
                raw_pred = 0.85 * (float(row["o_diff"]) + float(row["d_diff"])) + float(
                    row["causal_hca"]
                )
                err = float(row["actual_margin"]) - raw_pred
                t_sum[ht] = t_sum.get(ht, 0.0) + err
                t_cnt[ht] = t_cnt.get(ht, 0.0) + 1.0
                t_sum[at] = t_sum.get(at, 0.0) - err
                t_cnt[at] = t_cnt.get(at, 0.0) + 1.0
    g["team_resid_diff"] = resid_diff

    p_df = _compute_causal_standings_pressure(g)
    g = g.merge(p_df, on="game_id", how="left")
    return g, min_metrics


def evaluate_walk_forward_margins(
    upstream_dir: Path,
    ratings_df: pd.DataFrame,
    *,
    eval_seasons: tuple[int, ...] = (2022, 2023, 2024),
    min_train_season: int = 2018,
    phase: EvalPhase = "dev",
    use_minutes_v3: bool = True,
    use_pressure: bool = True,
    extra_ridge: float = 1500.0,
    regular_season_only: bool = True,
    precomputed: tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, str] | None = None,
) -> dict[str, Any]:
    """Walk-forward lean standardized ridge game margin & win log-loss evaluation."""
    max_s = max(eval_seasons)
    require_admissible_season(max_s, phase=phase)

    g, min_metrics = _build_game_panel(
        upstream_dir,
        ratings_df,
        min_train_season=min_train_season,
        max_season_end=max_s,
        phase=phase,
        use_minutes_v3=use_minutes_v3,
        precomputed=precomputed,
    )
    if regular_season_only:
        g = g[g["is_playoffs"] == 0].reset_index(drop=True)

    core_cols = ["o_diff", "d_diff", "causal_hca", "is_covid", "home_b2b", "away_b2b"]
    extra_cols = ["team_resid_diff"] + (["pressure_diff"] if use_pressure else [])
    feat_cols = core_cols + extra_cols

    preds_list: list[pd.DataFrame] = []
    by_season: dict[str, dict[str, float]] = {}

    for s in eval_seasons:
        tr = g[g["season_end"] < s]
        te = g[g["season_end"] == s].copy()
        if len(tr) == 0 or len(te) == 0:
            continue

        x_tr = tr[feat_cols].to_numpy(np.float64)
        y_tr = tr["actual_margin"].to_numpy(np.float64)
        x_te = te[feat_cols].to_numpy(np.float64)
        y_te = te["actual_margin"].to_numpy(np.float64)

        # Add intercept + standardized ridge on extra features
        sd = np.std(x_tr, axis=0)
        sd = np.where(sd < 1e-6, 1.0, sd)
        x_tr_i = np.column_stack([np.ones(len(tr)), x_tr])
        x_te_i = np.column_stack([np.ones(len(te)), x_te])

        pen = np.zeros(x_tr_i.shape[1], dtype=np.float64)
        pen[1 : 1 + len(core_cols)] = 1e-3
        for j in range(len(extra_cols)):
            pen[1 + len(core_cols) + j] = extra_ridge * (sd[len(core_cols) + j] ** 2)

        beta = np.linalg.solve(x_tr_i.T @ x_tr_i + np.diag(pen), x_tr_i.T @ y_tr)
        pred = x_te_i @ beta

        # Win probability via normal CDF with training residual sigma
        tr_err = y_tr - x_tr_i @ beta
        sigma = float(np.std(tr_err))

        p_win = np.clip(ndtr(pred / max(sigma, 1.0)), 1e-6, 1.0 - 1e-6)
        y_win = (y_te > 0).astype(np.float64)
        ll = -float(np.mean(y_win * np.log(p_win) + (1.0 - y_win) * np.log(1.0 - p_win)))
        rmse = float(np.sqrt(np.mean((y_te - pred) ** 2)))
        mae = float(np.mean(np.abs(y_te - pred)))
        bias = float(np.mean(pred - y_te))

        te["pred_margin"] = pred
        te["pred_win_prob"] = p_win
        preds_list.append(
            te[
                [
                    "season_end",
                    "game_date",
                    "game_id",
                    "actual_margin",
                    "pred_margin",
                    "pred_win_prob",
                ]
            ]
        )
        by_season[str(s)] = {
            "n": int(len(te)),
            "rmse": rmse,
            "mae": mae,
            "logloss": ll,
            "bias": bias,
            "w_o": float(beta[1]),
            "w_d": float(beta[2]),
        }

    all_preds = pd.concat(preds_list, ignore_index=True) if preds_list else pd.DataFrame()
    if len(all_preds) > 0:
        y_all = all_preds["actual_margin"].to_numpy(np.float64)
        p_all = all_preds["pred_margin"].to_numpy(np.float64)
        pw_all = all_preds["pred_win_prob"].to_numpy(np.float64)
        yw_all = (y_all > 0).astype(np.float64)
        by_season["pooled"] = {
            "n": int(len(all_preds)),
            "rmse": float(np.sqrt(np.mean((y_all - p_all) ** 2))),
            "mae": float(np.mean(np.abs(y_all - p_all))),
            "logloss": -float(
                np.mean(yw_all * np.log(pw_all) + (1.0 - yw_all) * np.log(1.0 - pw_all))
            ),
            "bias": float(np.mean(p_all - y_all)),
        }

    return {
        "by_season": by_season,
        "predictions": all_preds,
        "minutes_metrics": min_metrics,
    }
