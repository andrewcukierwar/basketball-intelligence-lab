"""Tightened minutes/availability refiner and walk-forward game margin engine (#1047).

Provides strictly causal, walk-forward components to map daily player impact ratings (either
actual EPM exports or the daily EPM replica) and pre-game availability reports to game margin
forecasts:

1. ``build_causal_player_mpg_history``: Computes non-April (``month != 4``) prior-season
   regular-season MPG with a 2-season lookback (falling back to all regular-season games when
   fewer than 10 non-April games exist) plus strictly within-season played-minute EWMAs.
2. ``fit_predict_minutes_v3``: Strictly walk-forward LightGBM refiner over ``minutes_v2``
   outputs, clean prior/current MPG history, and causal pre-game player quality, with exact
   240-minute team normalization (capped at 48 min/player) and optional strictly incremental
   post-T-30 (``tip - 30 min < published_at <= tip``) late-scratch overlay.
3. ``compute_causal_team_residual``: Day-by-day strictly causal shrunk within-season team
   residual (actual margin minus fixed-prior player expectation), updated strictly after each
   game date.
4. ``fit_predict_game_margin``: Strictly walk-forward ridge-regularized game margin engine with
   separate offense/defense weights, COVID-adjusted HCA, separate home/away B2B penalties,
   causal team residual, lineup skill terms (usage, TOV, 3PA), and elimination stakes, using
   properly scaled standardized ridge penalties (``lambda * sd^2``).
"""

from __future__ import annotations

from collections.abc import Sequence

import lightgbm as lgb
import numpy as np
import pandas as pd  # type: ignore[import-untyped]
from numpy.typing import NDArray

FloatArray = NDArray[np.float64]

MINUTES_V3_FEATURES: tuple[str, ...] = (
    "team_gnum",
    "is_po",
    "early_flag",
    "coach_top5",
    "coach_top7",
    "shared_min",
    "p_play",
    "cond_min",
    "p_start",
    "min_t30",
    "st_out",
    "st_doubtful",
    "st_questionable",
    "has_report",
    "prior_clean_mpg",
    "prior_clean_gp",
    "prior_lag",
    "cur_gp",
    "cur_e5",
    "cur_e15",
    "cur_last_m",
    "clean_mpg",
    "cmin_minus_clean",
    "apex_o",
    "apex_d",
    "apex_net",
    "rel_net",
    "team_sum_clean",
    "share_clean",
    "team_out_clean",
    "rank_clean",
    "rank_net",
    "pos_g",
    "vac_same_pos_clean",
    "vac_other_pos_clean",
    "pos_rank_clean",
    "pre_spread_abs",
)

GAME_ENGINE_CORE_COLS: tuple[str, ...] = (
    "o_diff",
    "d_diff",
    "causal_hca",
    "court_covid",
    "hb2b",
    "ab2b",
)

GAME_ENGINE_EXTRA_COLS: tuple[str, ...] = (
    "team_resid",
    "s_usg",
    "s_tov",
    "s_3pa",
    "elim_diff",
)


def rmse(y_true: FloatArray, y_pred: FloatArray) -> float:
    """Root mean squared error."""
    diff = np.asarray(y_true, dtype=np.float64) - np.asarray(y_pred, dtype=np.float64)
    return float(np.sqrt(np.mean(diff**2)))


def weekly_bootstrap_rmse_diff(
    y_true: FloatArray,
    pred_a: FloatArray,
    pred_b: FloatArray,
    game_dates: pd.Series,
    *,
    draws: int = 4000,
    seed: int = 1047,
) -> tuple[float, float, float]:
    """Paired RMSE(pred_a) - RMSE(pred_b) with a 95% weekly-cluster bootstrap interval."""
    if len(y_true) == 0:
        raise ValueError("Cannot compute weekly bootstrap RMSE diff on an empty cohort")
    dt = pd.to_datetime(game_dates)
    week = ((dt - dt.min()).dt.days // 7).to_numpy(dtype=np.int64)
    _, grp = np.unique(week, return_inverse=True)
    n_weeks = int(np.max(grp)) + 1
    rng = np.random.default_rng(seed)
    pick = rng.integers(0, n_weeks, size=(draws, n_weeks))
    counts = np.bincount(grp, minlength=n_weeks)
    sz = counts[pick].sum(axis=1)
    ea = (np.asarray(y_true, dtype=np.float64) - np.asarray(pred_a, dtype=np.float64)) ** 2
    eb = (np.asarray(y_true, dtype=np.float64) - np.asarray(pred_b, dtype=np.float64)) ** 2
    sa = np.bincount(grp, weights=ea, minlength=n_weeks)
    sb = np.bincount(grp, weights=eb, minlength=n_weeks)
    ra = np.sqrt(sa[pick].sum(axis=1) / sz)
    rb = np.sqrt(sb[pick].sum(axis=1) / sz)
    diff = float(np.sqrt(ea.mean()) - np.sqrt(eb.mean()))
    lo, hi = np.quantile(ra - rb, [0.025, 0.975])
    return diff, float(lo), float(hi)


def ridge_solve(x: FloatArray, y: FloatArray, penalty: FloatArray) -> FloatArray:
    """Solve (X'X + diag(penalty)) w = X'y, with lstsq fallback if singular."""
    gram = x.T @ x + np.diag(penalty)
    rhs = x.T @ y
    try:
        res: FloatArray = np.linalg.solve(gram, rhs)
    except np.linalg.LinAlgError:
        res = np.asarray(np.linalg.lstsq(gram, rhs, rcond=None)[0], dtype=np.float64)
    return res


def _waterfill_240(weights: FloatArray, cap_minutes: float) -> FloatArray | None:
    """Proportional allocation summing to 240.0 with a per-player cap, or None if infeasible."""
    w = np.maximum(weights, 0.0).copy()
    pos = w > 1e-9
    if int(pos.sum()) * cap_minutes < 240.0 - 1e-6:
        return None
    alloc = np.zeros_like(w, dtype=np.float64)
    alloc[pos] = w[pos] * (240.0 / float(w[pos].sum()))
    while float(np.max(alloc)) > cap_minutes + 1e-9:
        capped = alloc >= cap_minutes - 1e-12
        free = pos & (~capped)
        alloc[capped] = cap_minutes
        rem = 240.0 - float(alloc[capped].sum())
        free_sum = float(alloc[free].sum())
        if rem <= 1e-9:
            alloc[free] = 0.0
            break
        if free_sum <= 1e-9:
            return None
        alloc[free] *= rem / free_sum
    if not np.isclose(float(alloc.sum()), 240.0, atol=1e-6):
        return None
    return alloc


def normalize_team_minutes_240(
    df: pd.DataFrame,
    raw_weights: FloatArray,
    fallback_col: str = "min_t30",
    *,
    eligible_mask: NDArray[np.bool_] | None = None,
    cap_minutes: float = 48.0,
) -> FloatArray:
    """Normalize per-player weights to sum to 240.0 per (game, team_id), respecting cap_minutes.

    Enforces finite inputs, eligibility exclusions (``eligible_mask``), roster feasibility among
    eligible players (``n_eligible * cap_minutes >= 240``), the per-player cap, and exact 240.0
    team totals on every path (including fallback).
    """
    w = np.asarray(raw_weights, dtype=np.float64)
    if len(w) != len(df):
        raise ValueError("raw_weights length does not match df")
    if not np.isfinite(w).all():
        raise ValueError("Non-finite values in raw_weights")
    fallback = np.asarray(df[fallback_col].to_numpy(dtype=np.float64), dtype=np.float64)
    if not np.isfinite(fallback).all():
        raise ValueError(f"Non-finite values in fallback column {fallback_col!r}")
    if eligible_mask is None:
        elig = np.ones(len(df), dtype=np.bool_)
    else:
        elig = np.asarray(eligible_mask, dtype=np.bool_)
        if len(elig) != len(df):
            raise ValueError("eligible_mask length does not match df")

    out = np.zeros(len(df), dtype=np.float64)
    for (gid, tid), idx in df.groupby(["game", "team_id"], sort=False).indices.items():
        e_sub = elig[idx]
        n_elig = int(e_sub.sum())
        if n_elig * cap_minutes < 240.0 - 1e-6:
            raise ValueError(
                f"Infeasible eligible roster for game={gid}, team={tid}: "
                f"{n_elig} eligible players cannot reach 240.0 minutes under cap={cap_minutes}"
            )
        w_sub = np.where(e_sub, w[idx], 0.0)
        fb_sub = np.where(e_sub, fallback[idx], 0.0)
        alloc = _waterfill_240(w_sub, cap_minutes)
        if alloc is None:
            alloc = _waterfill_240(fb_sub, cap_minutes)
        if alloc is None:
            alloc = np.where(e_sub, 240.0 / float(n_elig), 0.0)
        out[idx] = alloc
    return out


def bench_trim_team_minutes_240(
    df: pd.DataFrame,
    raw_weights: FloatArray,
    fallback_col: str = "min_t30",
    *,
    tau: float = 12.0,
    cap_minutes: float = 42.0,
    eligible_mask: NDArray[np.bool_] | None = None,
) -> FloatArray:
    """Allocate 240.0 team minutes per (game, team_id) by trimming overflow from the bench first.

    When a team's eligible projected minutes sum above 240.0, subtracts ``cut * exp(-x / tau)``
    via bisection so deep-bench depth does not proportionally cannibalize star/starter minutes.
    When at or below 240.0, scales up via water-filling under ``cap_minutes`` (relaxing up to
    48.0 when 5 eligible or positive-weight players remain). Preserves hard eligibility exclusions
    throughout every primary and fallback path.
    """
    w = np.asarray(raw_weights, dtype=np.float64)
    if len(w) != len(df):
        raise ValueError("raw_weights length does not match df")
    if not np.isfinite(w).all():
        raise ValueError("Non-finite values in raw_weights")
    fallback = np.asarray(df[fallback_col].to_numpy(dtype=np.float64), dtype=np.float64)
    if not np.isfinite(fallback).all():
        raise ValueError(f"Non-finite values in fallback column {fallback_col!r}")
    if eligible_mask is None:
        elig = np.ones(len(df), dtype=np.bool_)
    else:
        elig = np.asarray(eligible_mask, dtype=np.bool_)
        if len(elig) != len(df):
            raise ValueError("eligible_mask length does not match df")

    out = np.zeros(len(df), dtype=np.float64)
    for (gid, tid), idx in df.groupby(["game", "team_id"], sort=False).indices.items():
        e_sub = elig[idx]
        n_elig = int(e_sub.sum())
        if n_elig * 48.0 < 240.0 - 1e-6:
            raise ValueError(
                f"Infeasible eligible roster for game={gid}, team={tid}: "
                f"{n_elig} eligible players cannot reach 240.0 minutes under 48.0 cap"
            )
        eff_cap = max(cap_minutes, 240.0 / float(n_elig))
        x = np.where(e_sub, np.maximum(w[idx], 0.0), 0.0)
        if float(x.sum()) > 240.0:
            bench = np.exp(-x / tau)
            lo, hi = 0.0, 48.0
            for _ in range(36):
                mid = 0.5 * (lo + hi)
                if float(np.maximum(x - mid * bench, 0.0).sum()) > 240.0:
                    lo = mid
                else:
                    hi = mid
            x = np.maximum(x - lo * bench, 0.0)
        n_pos = int((x > 1e-9).sum())
        cap_x = max(eff_cap, 240.0 / float(n_pos)) if n_pos >= 5 else eff_cap
        fb_sub = np.where(e_sub, fallback[idx], 0.0)
        alloc = _waterfill_240(x, min(cap_x, 48.0))
        if alloc is None:
            n_fb_pos = int((fb_sub > 1e-9).sum())
            cap_fb = max(eff_cap, 240.0 / float(n_fb_pos)) if n_fb_pos >= 5 else eff_cap
            alloc = _waterfill_240(fb_sub, min(cap_fb, 48.0))
        if alloc is None:
            alloc = np.where(e_sub, 240.0 / float(n_elig), 0.0)
        out[idx] = alloc
    return out


def build_causal_player_mpg_history(
    logs: pd.DataFrame,
    *,
    min_target_season: int = 2017,
    max_target_season: int = 2027,
    two_year_decay: float = 0.92,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Build strictly causal non-April prior MPG (2-season lookback) and within-season EWMA.

    ``logs`` must contain columns: ``season_end``, ``game_date`` (or ``gd``), ``player_id`` (or
    ``pid``), ``is_playoffs``, and ``m`` (played minutes > 0).

    Returns ``(cur_df, prior_df)`` where:
    - ``prior_df`` has ``(season_end, player_id, prior_clean_mpg, prior_clean_gp, prior_lag)``
      computed strictly from seasons ``< season_end`` (preferring ``month != 4`` regular-season
      games when ``gp >= 10``, else falling back to all regular-season games, and falling back to
      ``season_end - 2`` with ``two_year_decay`` for players returning from a full-season absence).
    - ``cur_df`` has ``(season_end, player_id, day, cur_gp, cur_e5, cur_e15, cur_last_m)``
      emitted AFTER each game day so ``merge_asof(..., allow_exact_matches=False)`` is strictly
      causal (zero same-day or future-day leakage).
    """
    df = logs.copy()
    if "gd" in df.columns and "game_date" not in df.columns:
        df = df.rename(columns={"gd": "game_date"})
    if "pid" in df.columns and "player_id" not in df.columns:
        df = df.rename(columns={"pid": "player_id"})
    df = df[df["m"] > 0].copy()
    df["game_date"] = pd.to_datetime(df["game_date"])
    df["month"] = df["game_date"].dt.month
    df["player_id"] = df["player_id"].astype(np.int64)
    df["season_end"] = df["season_end"].astype(np.int64)

    rs = df[~df["is_playoffs"].astype(bool)]
    non_apr = rs[rs["month"] != 4]
    s_na = non_apr.groupby(["season_end", "player_id"], as_index=False).agg(
        gp_na=("m", "count"), mpg_na=("m", "mean")
    )
    s_all = rs.groupby(["season_end", "player_id"], as_index=False).agg(
        gp_all=("m", "count"), mpg_all=("m", "mean")
    )
    ssum = s_all.merge(s_na, on=["season_end", "player_id"], how="left")
    ssum["gp_na"] = ssum["gp_na"].fillna(0.0)
    ssum["clean_mpg"] = np.where(ssum["gp_na"] >= 10, ssum["mpg_na"], ssum["mpg_all"])
    ssum["clean_gp"] = np.where(ssum["gp_na"] >= 10, ssum["gp_na"], ssum["gp_all"])

    by_pid: dict[int, dict[int, tuple[float, float]]] = {}
    for row in ssum.itertuples(index=False):
        by_pid.setdefault(int(row.player_id), {})[int(row.season_end)] = (
            float(row.clean_mpg),
            float(row.clean_gp),
        )

    prior_rows: list[tuple[int, int, float, float, int]] = []
    for pid, smap in by_pid.items():
        for target_s in range(min_target_season, max_target_season + 1):
            found: tuple[float, float, int] | None = None
            for lag in (1, 2):
                prev = smap.get(target_s - lag)
                if prev is not None and prev[1] >= 8.0:
                    decay = 1.0 if lag == 1 else two_year_decay
                    found = (prev[0] * decay, prev[1], lag)
                    break
            if found is None and (target_s - 1) in smap:
                prev = smap[target_s - 1]
                found = (prev[0], prev[1], 1)
            if found is not None:
                prior_rows.append((target_s, pid, found[0], found[1], found[2]))

    prior_df = pd.DataFrame(
        prior_rows,
        columns=["season_end", "player_id", "prior_clean_mpg", "prior_clean_gp", "prior_lag"],
    )

    df_cur = df[df["season_end"] >= min_target_season].copy()
    df_cur["day"] = (df_cur["game_date"] - pd.Timestamp("1990-01-01")).dt.days.astype(np.int64)
    df_cur = df_cur.sort_values(["season_end", "player_id", "day"])
    pmap = {
        (int(r.season_end), int(r.player_id)): float(r.prior_clean_mpg)
        for r in prior_df.itertuples(index=False)
    }
    a5 = 1.0 - 0.5 ** (1.0 / 4.0)
    a15 = 1.0 - 0.5 ** (1.0 / 12.0)

    cur_rows: list[tuple[int, int, int, int, float, float, float]] = []
    for (s_end, pid), grp in df_cur.groupby(["season_end", "player_id"], sort=False):
        s_i, p_i = int(s_end), int(pid)
        p0 = pmap.get((s_i, p_i), 10.0)
        e5, e15 = p0, p0
        gp = 0
        for d_val, m_val in zip(grp["day"].to_numpy(), grp["m"].to_numpy(), strict=True):
            gp += 1
            mf = float(m_val)
            e5 = (1.0 - a5) * e5 + a5 * mf
            e15 = (1.0 - a15) * e15 + a15 * mf
            cur_rows.append((s_i, p_i, int(d_val), gp, e5, e15, mf))

    cur_df = pd.DataFrame(
        cur_rows,
        columns=["season_end", "player_id", "day", "cur_gp", "cur_e5", "cur_e15", "cur_last_m"],
    )
    return cur_df, prior_df


def attach_minutes_v3_features(
    mins: pd.DataFrame,
    cur_df: pd.DataFrame,
    prior_df: pd.DataFrame,
    apex_daily: pd.DataFrame,
    pos_df: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """Attach strictly causal prior/current MPG, positional vacancy, and pre-game spread."""
    df = mins.copy()
    df["day"] = df["day"].astype(np.int64)
    df["player_id"] = df["player_id"].astype(np.int64)
    df["season_end"] = df["season_end"].astype(np.int64)

    df = df.merge(prior_df, on=["season_end", "player_id"], how="left")
    df = df.sort_values("day").reset_index(drop=True)
    if not cur_df.empty:
        df = pd.merge_asof(
            df,
            cur_df.sort_values("day"),
            on="day",
            by=["season_end", "player_id"],
            direction="backward",
            allow_exact_matches=False,
        )
    else:
        for col in ("cur_gp", "cur_e5", "cur_e15", "cur_last_m"):
            df[col] = np.nan

    apx = apex_daily.copy()
    apx["day"] = apx["day"].astype(np.int64)
    apx["player_id"] = apx["player_id"].astype(np.int64)
    apx = apx.drop_duplicates(["player_id", "day"]).sort_values("day")
    df = pd.merge_asof(df, apx, on="day", by="player_id", direction="backward", tolerance=30)

    df["prior_clean_mpg"] = df["prior_clean_mpg"].fillna(-1.0)
    df["prior_clean_gp"] = df["prior_clean_gp"].fillna(0.0)
    df["prior_lag"] = df["prior_lag"].fillna(0.0)
    df["cur_gp"] = df["cur_gp"].fillna(0.0)
    fallback_c = pd.Series(
        np.where(df["prior_clean_mpg"] > 0.0, df["prior_clean_mpg"], df["cond_min"]),
        index=df.index,
    )
    df["cur_e5"] = df["cur_e5"].fillna(fallback_c)
    df["cur_e15"] = df["cur_e15"].fillna(fallback_c)
    df["cur_last_m"] = df["cur_last_m"].fillna(-1.0)
    df["apex_o"] = df["apex_o"].fillna(-1.5)
    df["apex_d"] = df["apex_d"].fillna(-0.5)
    df["apex_net"] = df["apex_o"] + df["apex_d"]

    p_base = np.where(df["prior_clean_mpg"] > 0.0, df["prior_clean_mpg"], df["cond_min"])
    w_cur = df["cur_gp"] / (df["cur_gp"] + 6.0)
    df["clean_mpg"] = (1.0 - w_cur) * p_base + w_cur * df["cur_e15"]
    df["cmin_minus_clean"] = df["cond_min"] - df["clean_mpg"]
    df["early_flag"] = (df["team_gnum"] <= 8).astype(np.float64)

    active_flag = (df["st_out"] == 0).astype(np.float64)
    df["_act_clean"] = active_flag * df["clean_mpg"] * np.where(df["p_play"] > 0.15, 1.0, 0.0)
    df["team_sum_clean"] = df.groupby(["game", "team_id"])["_act_clean"].transform("sum")
    df["share_clean"] = df["_act_clean"] / np.maximum(df["team_sum_clean"], 1.0)
    df["_out_clean"] = (df["st_out"] == 1).astype(np.float64) * df["clean_mpg"]
    df["team_out_clean"] = df.groupby(["game", "team_id"])["_out_clean"].transform("sum")
    df["rank_clean"] = df.groupby(["game", "team_id"])["_act_clean"].rank(
        ascending=False, method="min"
    )
    df["rank_net"] = df.groupby(["game", "team_id"])["apex_net"].rank(ascending=False, method="min")
    df["team_mean_net"] = df.groupby(["game", "team_id"])["apex_net"].transform("mean")
    df["rel_net"] = df["apex_net"] - df["team_mean_net"]

    if pos_df is not None and not pos_df.empty:
        p_map = pos_df[["player_id", "pos_g"]].drop_duplicates("player_id").copy()
        p_map["player_id"] = p_map["player_id"].astype(np.int64)
        df = df.merge(p_map, on="player_id", how="left")
        df["pos_g"] = df["pos_g"].fillna(1).astype(np.int64)
    elif "pos_g" not in df.columns:
        df["pos_g"] = np.int64(1)

    df["_out_clean_pos"] = np.where(df["st_out"] == 1, df["clean_mpg"].clip(lower=0.0), 0.0)
    df["vac_same_pos_clean"] = (
        df.groupby(["game", "team_id", "pos_g"])["_out_clean_pos"].transform("sum")
        - df["_out_clean_pos"]
    )
    df["vac_other_pos_clean"] = np.maximum(
        df["team_out_clean"] - df["_out_clean_pos"] - df["vac_same_pos_clean"], 0.0
    )
    df["pos_rank_clean"] = df.groupby(["game", "team_id", "pos_g"])["_act_clean"].rank(
        ascending=False, method="min"
    )

    # Strictly pre-game expected spread magnitude (100% EPM-free: apex_net weighted by _act_clean)
    df["_apx_w"] = df["_act_clean"] * df["apex_net"]
    tm_apx = df.groupby(["game", "team_id"], as_index=False).agg(
        _apx_sum=("_apx_w", "sum"), _c_sum=("_act_clean", "sum")
    )
    tm_apx["_tm_str"] = tm_apx["_apx_sum"] / np.maximum(tm_apx["_c_sum"], 1.0) * 5.0
    opp_str = tm_apx.merge(tm_apx, on="game", suffixes=("", "_opp"))
    opp_str = opp_str[opp_str["team_id"] != opp_str["team_id_opp"]]
    opp_str["pre_spread_abs"] = (opp_str["_tm_str"] - opp_str["_tm_str_opp"]).abs()
    df = df.merge(
        opp_str[["game", "team_id", "pre_spread_abs"]].drop_duplicates(["game", "team_id"]),
        on=["game", "team_id"],
        how="left",
    )
    df["pre_spread_abs"] = df["pre_spread_abs"].fillna(5.0)

    return df.drop(
        columns=["_act_clean", "_out_clean", "team_mean_net", "_out_clean_pos", "_apx_w"]
    )


def fit_predict_minutes_v3(
    panel: pd.DataFrame,
    eval_seasons: Sequence[int],
    *,
    min_train_season: int = 2017,
    t0_late_scratches: pd.DataFrame | None = None,
    seed: int = 42,
) -> pd.DataFrame:
    """Strictly walk-forward LightGBM minutes refiner with proportional 240-min allocation.

    When ``t0_late_scratches`` is provided, it must contain ONLY incremental status updates
    published strictly AFTER T-30 and at or before tip (``tip - 30m < published_at <= tip``)
    with columns ``game, team_id, player_id, t0_status``. Only newly downgraded ``out`` or
    ``doubtful`` players are adjusted, isolating incremental late injury news without
    recalibrating unchanged T-30 statuses.
    """
    df = panel.copy()
    df["p_play_v3"] = np.nan
    df["cond_min_v3"] = np.nan
    df["min_v3"] = np.nan

    feat_cols = list(MINUTES_V3_FEATURES)
    for eval_s in eval_seasons:
        tr = (
            (df["season_end"] >= min_train_season)
            & (df["season_end"] < eval_s)
            & df["actual_played"].notna()
        )
        te = df["season_end"] == eval_s
        if not tr.any() or not te.any():
            continue

        x_tr = df.loc[tr, feat_cols]
        x_te = df.loc[te, feat_cols]

        clf = lgb.LGBMClassifier(
            n_estimators=250,
            learning_rate=0.04,
            num_leaves=31,
            min_child_samples=100,
            subsample=0.8,
            colsample_bytree=0.8,
            reg_lambda=10.0,
            random_state=seed,
            n_jobs=4,
            verbose=-1,
        )
        clf.fit(x_tr, df.loc[tr, "actual_played"].to_numpy())
        pp = np.asarray(clf.predict_proba(x_te), dtype=np.float64)[:, 1]
        pp = np.where(df.loc[te, "st_out"].to_numpy() == 1, 0.0, pp)

        tr_pos = tr & (df["actual_played"] == 1)
        reg = lgb.LGBMRegressor(
            objective="regression",
            n_estimators=300,
            learning_rate=0.04,
            num_leaves=31,
            min_child_samples=100,
            subsample=0.8,
            colsample_bytree=0.8,
            reg_lambda=10.0,
            random_state=seed,
            n_jobs=4,
            verbose=-1,
        )
        reg.fit(df.loc[tr_pos, feat_cols], df.loc[tr_pos, "actual_min"].to_numpy())
        cm = np.clip(np.asarray(reg.predict(x_te), dtype=np.float64), 0.0, 48.0)

        # Blend cond_min toward causal clean_mpg on a team's opening games (exponential decay).
        clean_raw = df.loc[te, "clean_mpg"].to_numpy(dtype=np.float64)
        clean_fill = np.where(np.isfinite(clean_raw), clean_raw, cm)
        before_g = np.maximum(df.loc[te, "team_gnum"].to_numpy(dtype=np.float64) - 1.0, 0.0)
        w_early = 0.5 * np.exp(-before_g / 3.0)
        cm = np.clip((1.0 - w_early) * cm + w_early * clean_fill, 0.0, 48.0)

        df.loc[te, "p_play_v3"] = pp
        df.loc[te, "cond_min_v3"] = cm
        w_prop = np.where(pp < 0.04, 0.0, pp * cm)
        elig_te = (df.loc[te, "st_out"].to_numpy() == 0).astype(np.bool_)
        df.loc[te, "min_v3"] = bench_trim_team_minutes_240(
            df.loc[te], w_prop, eligible_mask=elig_te
        )

    df["p_play_v3_t0"] = df["p_play_v3"]
    df["min_v3_t0"] = df["min_v3"]
    df["t0_newly_downgraded"] = 0
    df["t0_newly_upgraded"] = 0
    if t0_late_scratches is not None and not t0_late_scratches.empty:
        df = df.merge(
            t0_late_scratches[["game", "team_id", "player_id", "t0_status"]].drop_duplicates(
                ["game", "team_id", "player_id"]
            ),
            on=["game", "team_id", "player_id"],
            how="left",
        )
        pp_t0 = df["p_play_v3"].to_numpy(dtype=np.float64).copy()
        st = df["t0_status"].fillna("").to_numpy()
        st_out_arr = df["st_out"].to_numpy()
        is_new_out = (st == "out") & (st_out_arr == 0)
        is_new_dbt = (st == "doubtful") & (st_out_arr == 0) & (df["st_doubtful"].to_numpy() == 0)
        is_new_up = (
            (st == "available")
            & (st_out_arr == 0)
            & ((df["st_questionable"].to_numpy() == 1) | (df["st_doubtful"].to_numpy() == 1))
        )
        df["t0_newly_downgraded"] = (is_new_out | is_new_dbt).astype(np.int64)
        df["t0_newly_upgraded"] = is_new_up.astype(np.int64)
        pp_t0 = np.where(
            is_new_out,
            0.0,
            np.where(
                is_new_dbt,
                np.minimum(pp_t0, 0.05),
                np.where(is_new_up, np.maximum(pp_t0, 0.90), pp_t0),
            ),
        )
        df["p_play_v3_t0"] = pp_t0
        cm_v3 = df["cond_min_v3"].fillna(df["cond_min"]).to_numpy(dtype=np.float64)
        w_t0 = np.where(pp_t0 < 0.04, 0.0, pp_t0 * cm_v3)
        elig_t0 = ((st_out_arr == 0) & (~is_new_out)).astype(np.bool_)
        eval_mask = df["season_end"].isin(eval_seasons)
        if eval_mask.any():
            df.loc[eval_mask, "min_v3_t0"] = bench_trim_team_minutes_240(
                df.loc[eval_mask],
                w_t0[eval_mask],
                fallback_col="min_v3",
                eligible_mask=elig_t0[eval_mask],
            )

    return df


def apply_confirmed_starters_minutes(
    df: pd.DataFrame,
    confirmed_starters: set[tuple[int, int, int]],
    *,
    p_play_col: str | None = None,
    cond_min_col: str = "cond_min_v3",
    p_start_col: str = "p_start",
    fallback_col: str = "min_v3_t0",
    surprise_starter_floor: float = 22.0,
    eligible_mask: NDArray[np.bool_] | None = None,
    starters_override_out: bool = False,
) -> FloatArray:
    """Adjust pre-tip minute projections for confirmed starting lineups (strictly pre-tip T-0).

    ``confirmed_starters`` is a set of ``(game_id, team_id, player_id)`` tuples observed strictly
    before tipoff. Defaults to ``p_play_v3_t0`` (when present, else ``p_play_v3``) and excludes
    both T-30 ``st_out == 1`` and T-0 ``t0_status == 'out'`` players by default.

    Conflict rule: when ``starters_override_out`` is ``False`` (default), hard availability
    exclusions (``eligible_mask`` or OUT status) win and excluded players receive 0.0 minutes.
    Set ``starters_override_out=True`` only if the confirmed lineup feed is explicitly trusted to
    supersede an older injury report.
    """
    use_pp_col = (
        p_play_col
        if p_play_col is not None
        else ("p_play_v3_t0" if "p_play_v3_t0" in df.columns else "p_play_v3")
    )
    pp = df[use_pp_col].to_numpy(dtype=np.float64).copy()
    cm = df[cond_min_col].to_numpy(dtype=np.float64).copy()
    ps = df[p_start_col].to_numpy(dtype=np.float64)
    if eligible_mask is None:
        elig = (df["st_out"].to_numpy() == 0).astype(np.bool_)
        if "t0_status" in df.columns:
            elig = elig & (df["t0_status"].fillna("").to_numpy() != "out")
    else:
        elig = np.asarray(eligible_mask, dtype=np.bool_).copy()

    is_starter = np.array(
        [
            (int(g), int(t), int(p)) in confirmed_starters
            for g, t, p in zip(
                df["game"].to_numpy(),
                df["team_id"].to_numpy(),
                df["player_id"].to_numpy(),
                strict=True,
            )
        ],
        dtype=np.bool_,
    )
    if starters_override_out:
        elig = elig | is_starter
    active_starter = is_starter & elig
    pp = np.where(active_starter, 1.0, np.where(elig, pp, 0.0))
    cm = np.where(active_starter & (ps < 0.5), np.maximum(cm, surprise_starter_floor), cm)
    w = np.where(pp < 0.04, 0.0, pp * cm)
    return bench_trim_team_minutes_240(df, w, fallback_col=fallback_col, eligible_mask=elig)


def compute_causal_hca(
    g: pd.DataFrame,
    *,
    decay: float = 0.9992,
    prior_k: float = 400.0,
    prior_mean: float = 1.85,
) -> FloatArray:
    """Strictly causal day-by-day exponentially decayed league-wide Home Court Advantage.

    Emits ``est * court_clean`` for all games on date ``d`` strictly BEFORE updating the running
    mean with date ``d``'s non-neutral, non-COVID home margins.
    """
    dates = pd.to_datetime(g["gd"]).to_numpy()
    court = g["court_clean"].to_numpy(dtype=np.float64)
    y = g["y"].to_numpy(dtype=np.float64)
    out = np.zeros(len(g), dtype=np.float64)

    order = np.argsort(dates, kind="mergesort")
    run_sum, run_n = 0.0, 0.0
    i, n = 0, len(g)
    while i < n:
        d = dates[order[i]]
        j = i
        while j < n and dates[order[j]] == d:
            j += 1
        batch = order[i:j]
        est = (run_sum + prior_k * prior_mean) / (run_n + prior_k)
        for idx in batch:
            out[idx] = est * court[idx]
        for idx in batch:
            if court[idx] > 0.0 and np.isfinite(y[idx]):
                run_sum = run_sum * decay + float(y[idx])
                run_n = run_n * decay + 1.0
        i = j
    return out


def compute_causal_team_residual(
    g: pd.DataFrame,
    *,
    prior_k: float = 22.0,
    decay: float = 0.96,
    offseason_carry: float = 0.15,
    clip_resid: float = 25.0,
) -> FloatArray:
    """Strictly causal day-by-day shrunk within-season team residual (actual - player expectation).

    Uses a fixed basketball-theory baseline (0.72*O + 1.0*D + 1.7*court + 1.5*b2b) so zero
    future-season regression weights leak into the residual series. Updates team states strictly
    AFTER emitting all games on each date.
    """
    base_exp = (
        0.72 * g["o_diff"].to_numpy(dtype=np.float64)
        + 1.00 * g["d_diff"].to_numpy(dtype=np.float64)
        + 1.70 * g["court_clean"].to_numpy(dtype=np.float64)
        + 1.50 * g["b2b_diff"].to_numpy(dtype=np.float64)
    )
    y = g["y"].to_numpy(dtype=np.float64)
    res_raw = y - base_exp

    home_ids = g["home_id"].to_numpy(dtype=np.int64)
    away_ids = g["away_id"].to_numpy(dtype=np.int64)
    seasons = g["season_end"].to_numpy(dtype=np.int64)
    dates = pd.to_datetime(g["gd"]).to_numpy()

    out = np.zeros(len(g), dtype=np.float64)
    state: dict[int, tuple[float, float]] = {}
    cur_season: int | None = None

    order = np.argsort(dates, kind="mergesort")
    i, n = 0, len(g)
    while i < n:
        d = dates[order[i]]
        j = i
        while j < n and dates[order[j]] == d:
            j += 1
        batch = order[i:j]
        s_val = int(seasons[batch[0]])
        if cur_season is not None and s_val != cur_season:
            state = {
                tid: (ws * offseason_carry, wc * offseason_carry) for tid, (ws, wc) in state.items()
            }
        cur_season = s_val

        for idx in batch:
            hs, hc = state.get(int(home_ids[idx]), (0.0, 0.0))
            as_, ac = state.get(int(away_ids[idx]), (0.0, 0.0))
            out[idx] = hs / (hc + prior_k) - as_ / (ac + prior_k)

        for idx in batch:
            r = float(res_raw[idx])
            if not np.isfinite(r):
                continue
            r_c = float(np.clip(r, -clip_resid, clip_resid))
            hid, aid = int(home_ids[idx]), int(away_ids[idx])
            hs, hc = state.get(hid, (0.0, 0.0))
            as_, ac = state.get(aid, (0.0, 0.0))
            state[hid] = (hs * decay + r_c, hc * decay + 1.0)
            state[aid] = (as_ * decay - r_c, ac * decay + 1.0)
        i = j

    return out


def fit_predict_game_margin(
    g: pd.DataFrame,
    eval_seasons: Sequence[int],
    *,
    core_cols: Sequence[str] = GAME_ENGINE_CORE_COLS,
    extra_cols: Sequence[str] = GAME_ENGINE_EXTRA_COLS,
    extra_ridge: float = 200.0,
    min_train_season: int = 2020,
) -> tuple[FloatArray, dict[int, dict[str, float]]]:
    """Strictly walk-forward ridge-regularized game margin predictions.

    Trains on ``min_train_season <= season_end < eval_s`` for each ``eval_s`` in ``eval_seasons``.
    Applies standardized ridge penalty ``extra_ridge * sd^2`` (equivalent to penalizing
    ``extra_ridge * gamma^2`` on standardized predictors ``x / sd``) to ``extra_cols`` only.
    """
    cols = list(core_cols) + list(extra_cols)
    n_core = len(core_cols)
    preds = np.full(len(g), np.nan, dtype=np.float64)
    weights_by_season: dict[int, dict[str, float]] = {}

    seasons = g["season_end"].to_numpy(dtype=np.int64)
    y_all = g["y"].to_numpy(dtype=np.float64)
    x_all = g[cols].to_numpy(dtype=np.float64)

    for eval_s in eval_seasons:
        tr = (seasons >= min_train_season) & (seasons < eval_s) & np.isfinite(y_all)
        te = seasons == eval_s
        if not tr.any() or not te.any():
            continue
        x_tr = x_all[tr]
        y_tr = y_all[tr]
        x_te = x_all[te]

        pen = np.zeros(len(cols), dtype=np.float64)
        if extra_ridge > 0.0 and len(cols) > n_core:
            sd = x_tr.std(axis=0)
            sd = np.where(sd > 1e-7, sd, 1.0)
            pen[n_core:] = extra_ridge * (sd[n_core:] ** 2)

        w = ridge_solve(x_tr, y_tr, pen)
        preds[te] = x_te @ w
        weights_by_season[int(eval_s)] = {c: float(v) for c, v in zip(cols, w, strict=True)}

    return preds, weights_by_season
