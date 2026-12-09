"""LOKI (Predicted ARC): Covariant Subskill Projection & Predictive EBV-RAPM (M11c.4 / #366).

Implements ``docs/research/arc-loki-methodology.md`` §5 and ADR-0060:
- 24 bounded PBP + shot-chart subskills with stat-specific recency decay fit strictly < 2023-07-01.
- Piecewise-linear delta-method empirical aging curves (knots at ages 21, 24, 27, 30, 33, 36)
  from ``player-age-v2-2026-11-29/player_age.parquet``, fit strictly < 2023-07-01.
- Linear teammate-context adjustment (strictly pre-cutoff teammate usage & 3PT spacing).
- Regularized Ledoit-Wolf cross-skill covariance matrix (24x24 SPD) with empirical Bayes
  multivariate normal posterior shrinkage, plus diagonal-covariance (``loki_diag``),
  no-aging (``loki_no_aging``), and no-context (``loki_no_context``) ablation arms.
- Deterministic pricing of projected subskills through #364's dated ``ActionPricing`` tree
  into predictive 8-leaf EBV priors blended natively inside #365's time-decayed EBV-RAPM.

Usage:
    uv run python -m bil.models.arc_loki.loki data data/processed/arc_loki/action_ev data/processed/arc_loki/arc data/processed/arc_loki/loki
"""

from __future__ import annotations

import argparse
import hashlib
import json
import resource
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import duckdb
import numpy as np
from numpy.typing import NDArray
from scipy.sparse import diags  # type: ignore[import-untyped]

from bil.evaluation.m11_inputs import load_rows
from bil.evaluation.m11_ratings import DailyRatings
from bil.models.arc_loki.action_ev import (
    DEFAULT_ALPHA_AST,
    DEFAULT_ALPHA_FOUL,
    FROZEN_PARENT_YEAR,
    SUBSKILL_COUNT_COLUMNS,
    ActionPricing,
)
from bil.models.arc_loki.arc import (
    ACTIVITY_WINDOW_DAYS,
    ALL_RAPM_SEASONS,
    ASOF_OUTPUT_SEASONS,
    DEV_END_ORD,
    SEASON_DAYS,
    _write_asof_partition,
    active_player_mask,
    arc_loki_code_hashes,
    build_design_matrix,
    git_head_sha,
    load_arc_daily_ratings,
    solve_ebv_rapm_from_gram,
)
from bil.models.rapm.multiseason import Rows

FloatArray = NDArray[np.float64]
IntArray = NDArray[np.int64]

CONTRACT = "loki-covariant-ebv-rapm-issue-460-v2"
PLAYER_AGE_RELPATH = "processed/player-age-v2-2026-11-29/player_age.parquet"
DEFAULT_AGE = 26.0
AGE_KNOTS: tuple[float, ...] = (21.0, 24.0, 27.0, 30.0, 33.0, 36.0)
DECAY_GRID: tuple[float, ...] = (0.5, 1.0, 2.0, 4.0, 8.0)
MIN_EXPOSURE_100 = 4.0  # >= 400 O-poss and >= 400 D-poss
NOISE_DEBIAS_FRAC = 0.5
NOISE_DIAG_FLOOR = 0.15
AGING_RIDGE = 50.0
CONTEXT_RIDGE = 500.0
CONTEXT_WINDOW_DAYS = 180  # Matches ~175-day NBA regular season length

SUBSKILL_NAMES: tuple[str, ...] = (
    # 0..5: Shot-zone frequency per 100 O-poss
    "rim_att_100",
    "paint_att_100",
    "mid_att_100",
    "c3_att_100",
    "atb3_att_100",
    "ft_trips_100",
    # 6..11: Shot-zone efficiency (make rate)
    "rim_fg_pct",
    "paint_fg_pct",
    "mid_fg_pct",
    "c3_fg_pct",
    "atb3_fg_pct",
    "ft_pct",
    # 12..15: Playmaking & ball security per 100 O-poss
    "ast_100",
    "live_tov_100",
    "dead_tov_100",
    "oreb_100",
    # 16..23: Defensive box & on-court channels
    "stl_100",
    "blk_100",
    "dreb_100",
    "pf_100",
    "d_opp_rim_freq_100",
    "d_opp_3p_freq_100",
    "d_opp_efg_diff",
    "d_team_tov_forced_100",
)
N_SUBSKILLS = len(SUBSKILL_NAMES)
EFFICIENCY_IDXS: tuple[int, ...] = (6, 7, 8, 9, 10, 11, 22)
RATE_IDXS: tuple[int, ...] = tuple(i for i in range(N_SUBSKILLS) if i not in EFFICIENCY_IDXS)

SUB_COL_IDX: dict[str, int] = {c: i for i, c in enumerate(SUBSKILL_COUNT_COLUMNS)}
LOKI_ARMS: tuple[str, ...] = ("loki", "loki_diag", "loki_no_aging", "loki_no_context")


@dataclass(frozen=True)
class SubskillDailyTable:
    """In-memory sorted player-game raw subskill counts for fast daily as-of projection."""

    season: IntArray
    day: IntArray
    player_id: IntArray
    team_id: tuple[str, ...]
    counts: FloatArray  # shape (N, len(SUBSKILL_COUNT_COLUMNS))


@dataclass(frozen=True)
class LokiSubskillModel:
    """Fitted pre-cutoff covariant subskill projection model (24 subskills)."""

    half_lives: FloatArray  # shape (24,) in seasons
    pop_mean: FloatArray  # shape (24,)
    within_var: FloatArray  # shape (24,) per unit denominator (poss/100 or attempts)
    sigma_cov: FloatArray  # shape (24, 24) Ledoit-Wolf shrunk between-player covariance
    sigma_diag: FloatArray  # shape (24, 24) diagonal ablation covariance
    lw_shrinkage: float
    aging_slopes: FloatArray  # shape (24, len(AGE_KNOTS) - 1)
    ctx_mean: FloatArray  # shape (3,) [teammate_fga_100, teammate_3pa_100, team_pace]
    ctx_weights: FloatArray  # shape (24, 3)
    league_opp_fga_100: float
    foul_ft_share: float
    cov_dev_mse: float
    diag_dev_mse: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "subskills": list(SUBSKILL_NAMES),
            "half_lives": self.half_lives.tolist(),
            "pop_mean": self.pop_mean.tolist(),
            "within_var": self.within_var.tolist(),
            "lw_shrinkage": self.lw_shrinkage,
            "league_opp_fga_100": self.league_opp_fga_100,
            "foul_ft_share": self.foul_ft_share,
            "cov_dev_mse": self.cov_dev_mse,
            "diag_dev_mse": self.diag_dev_mse,
            "aging_knots": list(AGE_KNOTS),
            "aging_slopes": self.aging_slopes.tolist(),
            "ctx_features": ["teammate_fga_100", "teammate_3pa_100", "team_pace"],
            "ctx_mean": self.ctx_mean.tolist(),
            "ctx_weights": self.ctx_weights.tolist(),
        }


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_player_birthdates(data_root: Path) -> dict[int, date]:
    """Load player_id -> birth_date from verified player-age-v2 parquet."""
    path = data_root / PLAYER_AGE_RELPATH
    if not path.exists():
        return {}
    out: dict[int, date] = {}
    with duckdb.connect() as con:
        for pid, bdate in con.execute(
            f"SELECT player_id, birth_date FROM read_parquet('{path}') WHERE birth_date IS NOT NULL"
        ).fetchall():
            out[int(pid)] = bdate
    return out


def player_age_on(pid: int, asof_date: date, birthdates: Mapping[int, date]) -> float:
    bdate = birthdates.get(pid)
    if bdate is None:
        return DEFAULT_AGE
    return float(np.clip((asof_date - bdate).days / SEASON_DAYS, 18.0, 44.0))


def load_subskill_daily_table(sub_dir: Path, seasons: Sequence[int]) -> SubskillDailyTable:
    """Load player-game raw subskill counts sorted by game_date across seasons."""
    paths = [str(sub_dir / f"{s}.parquet") for s in seasons if (sub_dir / f"{s}.parquet").exists()]
    if not paths:
        raise FileNotFoundError(f"No subskill parquets in {sub_dir} for seasons {seasons}")
    sql_paths = ", ".join(f"'{p}'" for p in paths)
    cols_sql = ", ".join(SUBSKILL_COUNT_COLUMNS)
    with duckdb.connect() as con:
        rows = con.execute(
            f"""
            SELECT season, game_date, player_id, team_id, {cols_sql}
            FROM read_parquet([{sql_paths}])
            ORDER BY game_date, player_id
            """
        ).fetchall()
    n = len(rows)
    season = np.empty(n, dtype=np.int64)
    day = np.empty(n, dtype=np.int64)
    pid = np.empty(n, dtype=np.int64)
    tids: list[str] = []
    counts = np.empty((n, len(SUBSKILL_COUNT_COLUMNS)), dtype=np.float64)
    for i, r in enumerate(rows):
        season[i] = int(r[0])
        day[i] = r[1].toordinal()
        pid[i] = int(r[2])
        tids.append(str(r[3]))
        counts[i, :] = r[4:]
    return SubskillDailyTable(
        season=season, day=day, player_id=pid, team_id=tuple(tids), counts=counts
    )


def counts_to_subskills_and_denoms(
    counts: FloatArray,
    league_opp_efg: float = 0.54,
) -> tuple[FloatArray, FloatArray]:
    """Convert aggregated raw counts (P, 29) -> (observed subskills (P, 24), effective denoms (P, 24)).

    Denominators are in units of 100 possessions (for rate stats) or shot/FT attempts (for
    efficiency stats) so sampling variance scales cleanly as ``within_var / denom``.
    """
    n_p = counts.shape[0]
    vals = np.zeros((n_p, N_SUBSKILLS), dtype=np.float64)
    denoms = np.zeros((n_p, N_SUBSKILLS), dtype=np.float64)

    o_poss = counts[:, SUB_COL_IDX["o_poss"]]
    d_poss = counts[:, SUB_COL_IDX["d_poss"]]
    o_100 = o_poss / 100.0
    d_100 = d_poss / 100.0

    def _safe_div(num: FloatArray, den: FloatArray) -> FloatArray:
        return np.where(den > 1e-9, num / np.maximum(den, 1e-9), 0.0)

    # 0..5: Shot-zone frequencies per 100 O-poss
    for j, col in enumerate(("rim_fga", "paint_fga", "mid_fga", "c3_fga", "atb3_fga", "ft_trips")):
        vals[:, j] = _safe_div(counts[:, SUB_COL_IDX[col]], o_100)
        denoms[:, j] = o_100

    # 6..11: Shot-zone efficiencies (make rates)
    eff_pairs = (
        ("rim_fgm", "rim_fga"),
        ("paint_fgm", "paint_fga"),
        ("mid_fgm", "mid_fga"),
        ("c3_fgm", "c3_fga"),
        ("atb3_fgm", "atb3_fga"),
        ("ftm", "fta"),
    )
    for offset, (num_c, den_c) in enumerate(eff_pairs):
        d = counts[:, SUB_COL_IDX[den_c]]
        vals[:, 6 + offset] = _safe_div(counts[:, SUB_COL_IDX[num_c]], d)
        denoms[:, 6 + offset] = d

    # 12..15: Playmaking & ball security per 100 O-poss
    for offset, col in enumerate(("ast", "live_tov", "dead_tov", "oreb")):
        vals[:, 12 + offset] = _safe_div(counts[:, SUB_COL_IDX[col]], o_100)
        denoms[:, 12 + offset] = o_100

    # 16..19: Individual defensive box rates per 100 D-poss
    for offset, col in enumerate(("stl", "blk", "dreb", "pf")):
        vals[:, 16 + offset] = _safe_div(counts[:, SUB_COL_IDX[col]], d_100)
        denoms[:, 16 + offset] = d_100

    # 20..21: On-court opponent rim & 3PT frequency per 100 D-poss
    vals[:, 20] = _safe_div(counts[:, SUB_COL_IDX["d_opp_rim_fga"]], d_100)
    denoms[:, 20] = d_100
    vals[:, 21] = _safe_div(counts[:, SUB_COL_IDX["d_opp_3p_fga"]], d_100)
    denoms[:, 21] = d_100

    # 22: On-court opponent eFG% differential vs league average
    opp_fga = counts[:, SUB_COL_IDX["d_opp_fga"]]
    opp_efg = _safe_div(
        counts[:, SUB_COL_IDX["d_opp_fgm"]] + 0.5 * counts[:, SUB_COL_IDX["d_opp_fg3m"]],
        opp_fga,
    )
    vals[:, 22] = np.where(opp_fga > 1e-9, opp_efg - league_opp_efg, 0.0)
    denoms[:, 22] = opp_fga

    # 23: Team forced non-steal turnovers per 100 D-poss
    vals[:, 23] = _safe_div(counts[:, SUB_COL_IDX["d_team_tov_forced"]], d_100)
    denoms[:, 23] = d_100

    return vals, denoms


def ledoit_wolf_covariance(x_centered: FloatArray, weights: FloatArray) -> tuple[FloatArray, float]:
    """Weighted Ledoit-Wolf shrinkage of sample covariance toward its diagonal target."""
    w = weights / max(float(weights.sum()), 1e-9)
    n_eff = 1.0 / max(float(np.sum(w * w)), 1e-9)
    s_mat = (x_centered.T * w) @ x_centered
    diag_s = np.diag(np.diag(s_mat))
    diff = s_mat - diag_s
    delta = float(np.sum(diff * diff))
    if delta <= 1e-12 or n_eff <= 2.0:
        return diag_s + 1e-6 * np.eye(x_centered.shape[1]), 1.0

    # Analytical Ledoit-Wolf shrinkage intensity toward diagonal
    z2 = x_centered * x_centered
    # Sum of squared off-diagonal estimation variances
    phi_mat = ((z2.T * w) @ z2) - s_mat * s_mat
    np.fill_diagonal(phi_mat, 0.0)
    phi = float(np.sum(np.maximum(phi_mat, 0.0))) / n_eff
    alpha = float(np.clip(phi / delta, 0.05, 0.95))
    shrunk = (1.0 - alpha) * s_mat + alpha * diag_s
    # Ensure strict positive-definiteness
    eigvals, eigvecs = np.linalg.eigh(shrunk)
    eigvals = np.maximum(eigvals, 1e-5 * np.maximum(np.max(eigvals), 1.0))
    spd = (eigvecs * eigvals) @ eigvecs.T
    spd = 0.5 * (spd + spd.T)
    return spd, alpha


def _aging_basis(age: float) -> FloatArray:
    """Piecewise-linear aging delta basis over AGE_KNOTS relative to DEFAULT_AGE."""
    n_seg = len(AGE_KNOTS) - 1
    out = np.zeros(n_seg, dtype=np.float64)
    for k in range(n_seg):
        lo, hi = AGE_KNOTS[k], AGE_KNOTS[k + 1]
        a_clamped = float(np.clip(age, lo, hi))
        ref_clamped = float(np.clip(DEFAULT_AGE, lo, hi))
        out[k] = a_clamped - ref_clamped
    return out


def _aging_step_basis(age_from: float, age_to: float) -> FloatArray:
    return _aging_basis(age_to) - _aging_basis(age_from)


def _season_player_aggregates(
    table: SubskillDailyTable,
    max_day_ord: int,
    league_opp_efg: float,
) -> dict[int, tuple[IntArray, FloatArray, FloatArray, FloatArray]]:
    """Aggregate per-season (player_ids, vals, denoms, ctx_features) strictly < max_day_ord."""
    mask = table.day < max_day_ord
    seasons = np.unique(table.season[mask])
    out: dict[int, tuple[IntArray, FloatArray, FloatArray, FloatArray]] = {}
    for s in seasons:
        sm = mask & (table.season == s)
        pids_s = table.player_id[sm]
        uniq_p = np.unique(pids_s)
        idx = np.searchsorted(uniq_p, pids_s)
        agg = np.zeros((uniq_p.size, len(SUBSKILL_COUNT_COLUMNS)), dtype=np.float64)
        for c in range(len(SUBSKILL_COUNT_COLUMNS)):
            np.add.at(agg[:, c], idx, table.counts[sm, c])
        vals, denoms = counts_to_subskills_and_denoms(agg, league_opp_efg=league_opp_efg)

        # Teammate context per player in season s: average team FGA/100, 3PA/100 (excluding self),
        # and team pace (average team offensive possessions per game = sum(o_poss) / (5 * n_games)).
        team_tot_fga: dict[str, float] = {}
        team_tot_3pa: dict[str, float] = {}
        team_tot_oposs: dict[str, float] = {}
        team_game_days: dict[str, set[int]] = {}
        sm_indices = np.flatnonzero(sm)
        player_primary_team: dict[int, tuple[str, float]] = {}
        for r_i in sm_indices:
            tid = table.team_id[int(r_i)]
            op = float(table.counts[int(r_i), SUB_COL_IDX["o_poss"]])
            fga = float(
                table.counts[int(r_i), SUB_COL_IDX["rim_fga"]]
                + table.counts[int(r_i), SUB_COL_IDX["paint_fga"]]
                + table.counts[int(r_i), SUB_COL_IDX["mid_fga"]]
                + table.counts[int(r_i), SUB_COL_IDX["c3_fga"]]
                + table.counts[int(r_i), SUB_COL_IDX["atb3_fga"]]
            )
            tpa = float(
                table.counts[int(r_i), SUB_COL_IDX["c3_fga"]]
                + table.counts[int(r_i), SUB_COL_IDX["atb3_fga"]]
            )
            team_tot_fga[tid] = team_tot_fga.get(tid, 0.0) + fga
            team_tot_3pa[tid] = team_tot_3pa.get(tid, 0.0) + tpa
            team_tot_oposs[tid] = team_tot_oposs.get(tid, 0.0) + op
            team_game_days.setdefault(tid, set()).add(int(table.day[int(r_i)]))
            p_int = int(table.player_id[int(r_i)])
            prev = player_primary_team.get(p_int)
            if prev is None or op > prev[1]:
                player_primary_team[p_int] = (tid, op)

        ctx = np.zeros((uniq_p.size, 3), dtype=np.float64)
        for k_i, p_int in enumerate(uniq_p):
            tid = player_primary_team[int(p_int)][0]
            self_fga = float(
                agg[k_i, SUB_COL_IDX["rim_fga"]]
                + agg[k_i, SUB_COL_IDX["paint_fga"]]
                + agg[k_i, SUB_COL_IDX["mid_fga"]]
                + agg[k_i, SUB_COL_IDX["c3_fga"]]
                + agg[k_i, SUB_COL_IDX["atb3_fga"]]
            )
            self_3pa = float(agg[k_i, SUB_COL_IDX["c3_fga"]] + agg[k_i, SUB_COL_IDX["atb3_fga"]])
            self_op = float(agg[k_i, SUB_COL_IDX["o_poss"]])
            rem_op = max(team_tot_oposs[tid] - self_op, 100.0)
            n_games = max(len(team_game_days.get(tid, set())), 1)
            ctx[k_i, 0] = 100.0 * max(team_tot_fga[tid] - self_fga, 0.0) / rem_op
            ctx[k_i, 1] = 100.0 * max(team_tot_3pa[tid] - self_3pa, 0.0) / rem_op
            ctx[k_i, 2] = team_tot_oposs[tid] / (5.0 * n_games)

        out[int(s)] = (uniq_p, vals, denoms, ctx)
    return out


def shrink_subskills_mvn(
    z_obs: FloatArray,  # shape (P, 24)
    denoms: FloatArray,  # shape (P, 24)
    prior_mean: FloatArray,  # shape (P, 24)
    sigma_0: FloatArray,  # shape (24, 24) SPD
    within_var: FloatArray,  # shape (24,)
) -> FloatArray:
    """Empirical Bayes Multivariate Normal posterior shrinkage for all players.

    For each player i:
      theta_i = (Sigma_0^{-1} + D_i^{-1})^{-1} (Sigma_0^{-1} mu_i + D_i^{-1} z_i)
    where D_i^{-1} = diag(denoms_i / within_var). Cold-start players (denoms_i == 0)
    smoothly receive ``prior_mean[i]``.
    """
    n_p, m = z_obs.shape
    sigma_inv = np.linalg.inv(sigma_0)
    out = np.empty((n_p, m), dtype=np.float64)
    d_inv_all = np.maximum(denoms, 0.0) / np.maximum(within_var[None, :], 1e-8)

    for i in range(n_p):
        d_inv = d_inv_all[i]
        if not np.any(d_inv > 0.0):
            out[i] = prior_mean[i]
            continue
        prec = sigma_inv.copy()
        prec[np.arange(m), np.arange(m)] += d_inv
        rhs = sigma_inv @ prior_mean[i] + d_inv * z_obs[i]
        out[i] = np.linalg.solve(prec, rhs)
    return out


def _fit_subskill_priors_and_half_lives(
    season_aggs: Mapping[int, tuple[IntArray, FloatArray, FloatArray, FloatArray]],
    train_seasons: Sequence[int],
) -> tuple[FloatArray, FloatArray, FloatArray, FloatArray, float, FloatArray]:
    """Fit pop_mean, within_var, Sigma_cov, Sigma_diag, lw_alpha, and half_lives strictly on ``train_seasons``."""
    all_vals = np.vstack([season_aggs[s][1] for s in train_seasons])
    all_denoms = np.vstack([season_aggs[s][2] for s in train_seasons])

    pop_mean = np.zeros(N_SUBSKILLS, dtype=np.float64)
    within_var = np.zeros(N_SUBSKILLS, dtype=np.float64)
    for m in range(N_SUBSKILLS):
        w = all_denoms[:, m]
        w_sum = float(w.sum())
        mu_m = float((w @ all_vals[:, m]) / w_sum) if w_sum > 0 else 0.0
        pop_mean[m] = mu_m
        if m in (6, 7, 8, 9, 10, 11):
            p_clip = float(np.clip(mu_m, 0.05, 0.95))
            within_var[m] = p_clip * (1.0 - p_clip)
        elif m == 22:
            within_var[m] = 0.30
        else:
            within_var[m] = max(mu_m * 1.15, 0.5)

    # Exposure-weighted player-seasons with >= 4.0 (400 O-poss & 400 D-poss)
    exp_w = np.minimum(all_denoms[:, 0], all_denoms[:, 16])
    valid = exp_w >= MIN_EXPOSURE_100
    if np.sum(valid) < 50:
        valid = exp_w > 0.0

    x_c = all_vals[valid] - pop_mean[None, :]
    s_shrunk, lw_alpha = ledoit_wolf_covariance(x_c, exp_w[valid])
    avg_noise = np.zeros(N_SUBSKILLS, dtype=np.float64)
    for m in range(N_SUBSKILLS):
        d_v = all_denoms[valid, m]
        pos = d_v > 0
        if np.any(pos):
            avg_noise[m] = float(np.median(within_var[m] / d_v[pos]))
    diag_raw = np.diag(s_shrunk)
    diag_true = np.maximum(diag_raw - NOISE_DEBIAS_FRAC * avg_noise, NOISE_DIAG_FLOOR * diag_raw)
    scale_ratio = np.sqrt(diag_true / np.maximum(diag_raw, 1e-12))
    sigma_cov = s_shrunk * np.outer(scale_ratio, scale_ratio)
    eigvals, eigvecs = np.linalg.eigh(sigma_cov)
    eigvals = np.maximum(eigvals, 1e-6 * np.maximum(np.max(eigvals), 1.0))
    sigma_cov = (eigvecs * eigvals) @ eigvecs.T
    sigma_cov = 0.5 * (sigma_cov + sigma_cov.T)
    sigma_diag = np.diag(np.diag(sigma_cov))

    # Stat-specific recency decay selection strictly within train_seasons
    half_lives = np.full(N_SUBSKILLS, 2.0, dtype=np.float64)
    if len(train_seasons) >= 2:
        inner_eval = list(train_seasons[max(1, len(train_seasons) - 4) :])
        for m in range(N_SUBSKILLS):
            best_h = 2.0
            best_err = float("inf")
            for h in DECAY_GRID:
                err_sum = 0.0
                w_tot = 0.0
                for s_t in inner_eval:
                    pt, vt, dt, _ = season_aggs[s_t]
                    prior_s = [s for s in train_seasons if s < s_t]
                    if not prior_s:
                        continue
                    num_acc = np.zeros(pt.size, dtype=np.float64)
                    den_acc = np.zeros(pt.size, dtype=np.float64)
                    for s_p in prior_s:
                        dec = 0.5 ** ((s_t - s_p) / h)
                        pp, vp, dp, _ = season_aggs[s_p]
                        idx = np.searchsorted(pp, pt)
                        hit = (idx < pp.size) & (pp[np.minimum(idx, pp.size - 1)] == pt)
                        if np.any(hit):
                            hi = idx[hit]
                            num_acc[hit] += dec * dp[hi, m] * vp[hi, m]
                            den_acc[hit] += dec * dp[hi, m]
                    obs = np.where(den_acc > 1e-9, num_acc / np.maximum(den_acc, 1e-9), pop_mean[m])
                    k_m = within_var[m] / max(float(sigma_diag[m, m]), 1e-8)
                    pred = (den_acc * obs + k_m * pop_mean[m]) / (den_acc + k_m)
                    diff = vt[:, m] - pred
                    err_sum += float(np.sum(dt[:, m] * diff * diff))
                    w_tot += float(np.sum(dt[:, m]))
                mse_m = err_sum / max(w_tot, 1.0)
                if mse_m < best_err:
                    best_err = mse_m
                    best_h = h
            half_lives[m] = best_h

    return pop_mean, within_var, sigma_cov, sigma_diag, lw_alpha, half_lives


def fit_loki_subskill_model(
    table: SubskillDailyTable,
    birthdates: Mapping[int, date],
    *,
    cutoff_ord: int = DEV_END_ORD,
    league_opp_efg: float = 0.54,
) -> LokiSubskillModel:
    """Fit stat-specific decay, aging curves, team-context weights, and Ledoit-Wolf covariance.

    Uses strictly games with ``game_date < cutoff_ord``. The covariant vs. diagonal
    diagnostic is computed strictly out-of-sample per target season.
    """
    season_aggs = _season_player_aggregates(table, cutoff_ord, league_opp_efg)
    seasons = sorted(season_aggs.keys())
    if len(seasons) < 3:
        raise ValueError(f"Need at least 3 historical seasons before {cutoff_ord}, got {seasons}")

    # Derive pricing-aligned empirical constants strictly from pre-cutoff subskill counts
    pre_mask = table.day < cutoff_ord
    pre_counts = table.counts[pre_mask]
    tot_d_poss = float(pre_counts[:, SUB_COL_IDX["d_poss"]].sum())
    tot_opp_fga = float(pre_counts[:, SUB_COL_IDX["d_opp_fga"]].sum())
    league_opp_fga_100 = 100.0 * tot_opp_fga / tot_d_poss if tot_d_poss > 0.0 else 88.0
    tot_pf = float(pre_counts[:, SUB_COL_IDX["pf"]].sum())
    tot_ft_trips = float(pre_counts[:, SUB_COL_IDX["ft_trips"]].sum())
    foul_ft_share = float(np.clip(tot_ft_trips / tot_pf, 0.10, 1.0)) if tot_pf > 0.0 else 0.50

    # 1-2. Final pre-cutoff priors, Ledoit-Wolf covariance, and stat-specific half-lives
    pop_mean, within_var, sigma_cov, sigma_diag, lw_alpha, half_lives = (
        _fit_subskill_priors_and_half_lives(season_aggs, seasons)
    )

    all_vals = np.vstack([season_aggs[s][1] for s in seasons])
    all_denoms = np.vstack([season_aggs[s][2] for s in seasons])
    all_ctx = np.vstack([season_aggs[s][3] for s in seasons])
    exp_w = np.minimum(all_denoms[:, 0], all_denoms[:, 16])
    valid = exp_w >= MIN_EXPOSURE_100
    if np.sum(valid) < 50:
        valid = exp_w > 0.0

    # 3. Empirical delta-method aging curves on consecutive pre-cutoff seasons
    n_seg = len(AGE_KNOTS) - 1
    x_age_rows: list[FloatArray] = []
    y_age_rows: list[FloatArray] = []
    w_age_rows: list[FloatArray] = []
    for s_i in range(len(seasons) - 1):
        s0, s1 = seasons[s_i], seasons[s_i + 1]
        if s1 - s0 != 1:
            continue
        p0, v0, d0, _ = season_aggs[s0]
        p1, v1, d1, _ = season_aggs[s1]
        common = np.intersect1d(p0, p1)
        if common.size == 0:
            continue
        i0 = np.searchsorted(p0, common)
        i1 = np.searchsorted(p1, common)
        mid_d0 = date(s0 + 1, 2, 1)
        mid_d1 = date(s1 + 1, 2, 1)
        for k_i, pid in enumerate(common):
            if int(pid) not in birthdates:
                continue
            a0 = player_age_on(int(pid), mid_d0, birthdates)
            a1 = player_age_on(int(pid), mid_d1, birthdates)
            harm_w = (d0[i0[k_i]] * d1[i1[k_i]]) / np.maximum(d0[i0[k_i]] + d1[i1[k_i]], 1e-9)
            x_age_rows.append(_aging_step_basis(a0, a1))
            y_age_rows.append(v1[i1[k_i]] - v0[i0[k_i]])
            w_age_rows.append(harm_w)

    aging_slopes = np.zeros((N_SUBSKILLS, n_seg), dtype=np.float64)
    if x_age_rows:
        xa = np.vstack(x_age_rows)
        ya = np.vstack(y_age_rows)
        wa = np.vstack(w_age_rows)
        for m in range(N_SUBSKILLS):
            wm = wa[:, m]
            if float(wm.sum()) > 10.0:
                xtx = (xa.T * wm) @ xa + AGING_RIDGE * np.eye(n_seg)
                xty = (xa.T * wm) @ ya[:, m]
                aging_slopes[m] = np.linalg.solve(xtx, xty)

    # 4. Team-context linear weights on rate subskills (3 features: teammate FGA, 3PA, team pace)
    ctx_w = exp_w[valid]
    ctx_mean = np.average(all_ctx[valid], axis=0, weights=ctx_w)
    ctx_c = all_ctx[valid] - ctx_mean[None, :]
    n_ctx_feat = all_ctx.shape[1]
    ctx_weights = np.zeros((N_SUBSKILLS, n_ctx_feat), dtype=np.float64)
    ctc = (ctx_c.T * ctx_w) @ ctx_c + CONTEXT_RIDGE * np.eye(n_ctx_feat)
    for m in RATE_IDXS:
        cty = (ctx_c.T * ctx_w) @ (all_vals[valid, m] - pop_mean[m])
        ctx_weights[m] = np.linalg.solve(ctc, cty)

    # 5. Strictly out-of-sample pre-cutoff check: covariant MVN vs diagonal next-season MSE.
    # For each target season s_t, fit pop_mean, within_var, Sigma_cov, Sigma_diag, and half_lives
    # exclusively on prior seasons (< s_t).
    eval_seasons = [s for s in seasons if s >= max(seasons[-4], seasons[2])]
    cov_err_sum = 0.0
    diag_err_sum = 0.0
    tot_eval_w = 0.0
    for s_t in eval_seasons:
        prior_s = [s for s in seasons if s < s_t]
        if len(prior_s) < 2:
            continue
        pm_t, wv_t, sc_t, sd_t, _, hl_t = _fit_subskill_priors_and_half_lives(season_aggs, prior_s)
        inv_std_t = 1.0 / np.sqrt(np.maximum(np.diag(sc_t), 1e-8))
        pt, vt, dt, _ = season_aggs[s_t]
        obs_mat = np.zeros((pt.size, N_SUBSKILLS), dtype=np.float64)
        den_mat = np.zeros((pt.size, N_SUBSKILLS), dtype=np.float64)
        for m in range(N_SUBSKILLS):
            num_acc = np.zeros(pt.size, dtype=np.float64)
            den_acc = np.zeros(pt.size, dtype=np.float64)
            for s_p in prior_s:
                dec = 0.5 ** ((s_t - s_p) / hl_t[m])
                pp, vp, dp, _ = season_aggs[s_p]
                idx = np.searchsorted(pp, pt)
                hit = (idx < pp.size) & (pp[np.minimum(idx, pp.size - 1)] == pt)
                if np.any(hit):
                    hi = idx[hit]
                    num_acc[hit] += dec * dp[hi, m] * vp[hi, m]
                    den_acc[hit] += dec * dp[hi, m]
            obs_mat[:, m] = np.where(den_acc > 1e-9, num_acc / np.maximum(den_acc, 1e-9), pm_t[m])
            den_mat[:, m] = den_acc
        prior_mat = np.broadcast_to(pm_t[None, :], (pt.size, N_SUBSKILLS)).copy()
        pred_cov = shrink_subskills_mvn(obs_mat, den_mat, prior_mat, sc_t, wv_t)
        pred_diag = shrink_subskills_mvn(obs_mat, den_mat, prior_mat, sd_t, wv_t)
        w_row = dt[:, 0]
        cov_err_sum += float(np.sum(w_row[:, None] * ((vt - pred_cov) * inv_std_t[None, :]) ** 2))
        diag_err_sum += float(np.sum(w_row[:, None] * ((vt - pred_diag) * inv_std_t[None, :]) ** 2))
        tot_eval_w += float(w_row.sum()) * N_SUBSKILLS

    return LokiSubskillModel(
        half_lives=half_lives,
        pop_mean=pop_mean,
        within_var=within_var,
        sigma_cov=sigma_cov,
        sigma_diag=sigma_diag,
        lw_shrinkage=lw_alpha,
        aging_slopes=aging_slopes,
        ctx_mean=ctx_mean,
        ctx_weights=ctx_weights,
        league_opp_fga_100=league_opp_fga_100,
        foul_ft_share=foul_ft_share,
        cov_dev_mse=cov_err_sum / max(tot_eval_w, 1.0),
        diag_dev_mse=diag_err_sum / max(tot_eval_w, 1.0),
    )


def project_subskills_to_ebv_leaves(
    theta: FloatArray,  # shape (P, 24)
    pricing: ActionPricing,
    o_weights: FloatArray,
    d_weights: FloatArray,
    *,
    alpha_ast: float = DEFAULT_ALPHA_AST,
    alpha_foul: float = DEFAULT_ALPHA_FOUL,
    league_opp_fga_100: float = 88.0,
    foul_ft_share: float = 0.50,
    center: bool = True,
) -> FloatArray:
    """Deterministically price 24 projected subskills into 8 EBV leaves per §5.1."""
    n_p = theta.shape[0]
    leaves = np.zeros((n_p, 8), dtype=np.float64)

    mu = pricing.mu
    delta_trans = pricing.delta_trans
    v_oreb = pricing.v_oreb
    p_ft = pricing.p_ft
    v_miss_avg = pricing.v_miss_avg

    # 1. Offensive shot selection & conversion across 5 shot zones (with §5.1 assist split on makes)
    zone_specs = (
        (0, 6, "rim", 2.0),
        (1, 7, "paint", 2.0),
        (2, 8, "midrange", 2.0),
        (3, 9, "corner3", 3.0),
        (4, 10, "atb3", 3.0),
    )
    for att_i, pct_i, z, vz in zone_specs:
        att = np.maximum(theta[:, att_i], 0.0)
        p_hat = np.clip(theta[:, pct_i], 0.05, 0.95)
        xp_z = pricing.xpts[z]
        vm_z = pricing.v_miss[z]
        r_ast = pricing.ast_share[z]
        # Shooter selection: discount assisted makes only
        leaves[:, 0] += att * (1.0 - alpha_ast * p_hat * r_ast) * (xp_z - mu)
        # Shooter conversion: discount assisted makes; misses 100% shooter-credited
        leaves[:, 1] += att * (
            p_hat * (1.0 - alpha_ast * r_ast) * (vz - xp_z) + (1.0 - p_hat) * (vm_z - xp_z)
        )

    # Passer assist credit split into selection & conversion (§5.1)
    ast_100 = np.maximum(theta[:, 12], 0.0)
    leaves[:, 0] += ast_100 * alpha_ast * pricing.v_ast_sel
    leaves[:, 1] += ast_100 * alpha_ast * pricing.v_ast_conv

    # Free-throw trips selection & conversion (§5.1)
    ft_trips = np.maximum(theta[:, 5], 0.0)
    ft_pct = np.clip(theta[:, 11], 0.30, 0.99)
    leaves[:, 0] += ft_trips * (pricing.ft_avg_xpts - (1.0 - pricing.ft_and1_share) * mu)
    leaves[:, 1] += (
        ft_trips
        * (ft_pct - p_ft)
        * (pricing.ft_avg_k - (1.0 - pricing.ft_and1_share) * pricing.p_oreb_ft * v_oreb)
    )

    # 2. Offensive possession generation (OReb) & retention (live + dead TOV)
    leaves[:, 2] = np.maximum(theta[:, 15], 0.0) * (v_oreb - v_miss_avg)
    leaves[:, 3] = -(
        np.maximum(theta[:, 13], 0.0) * (mu + delta_trans) + np.maximum(theta[:, 14], 0.0) * mu
    )

    # 3. Defensive shot selection & conversion
    # Opponent rim & 3PT frequency differentials + fouls -> d_shot_selection
    pf_100 = np.maximum(theta[:, 19], 0.0)
    opp_rim_100 = np.maximum(theta[:, 20], 0.0)
    opp_3p_100 = np.maximum(theta[:, 21], 0.0)
    rim_edge = pricing.xpts["rim"] - mu
    three_edge = 0.5 * (pricing.xpts["corner3"] + pricing.xpts["atb3"]) - mu
    leaves[:, 4] = (
        -alpha_foul * pf_100 * foul_ft_share * pricing.ft_sel_avg
        - (opp_rim_100 * rim_edge + opp_3p_100 * three_edge) / 5.0
    )

    # Blocks + on-court opponent eFG% differential -> d_shot_conversion
    blk_100 = np.maximum(theta[:, 17], 0.0)
    opp_efg_diff = theta[:, 22]
    leaves[:, 5] = (
        blk_100 * pricing.p_make_2pt_avg * (2.0 - v_miss_avg)
        - (league_opp_fga_100 * 2.0 * opp_efg_diff) / 5.0
    )

    # 4. Defensive possession generation (steals + forced TOV) & retention (DReb)
    stl_100 = np.maximum(theta[:, 16], 0.0)
    team_tov_100 = np.maximum(theta[:, 23], 0.0)
    dreb_100 = np.maximum(theta[:, 18], 0.0)
    leaves[:, 6] = stl_100 * (mu + delta_trans) + team_tov_100 * mu
    leaves[:, 7] = dreb_100 * v_miss_avg

    # Center each leaf on neutral-rotation (possession-weighted) baseline = 0.0
    if center:
        ow_s = float(o_weights.sum())
        dw_s = float(d_weights.sum())
        if ow_s > 0.0:
            o_means = (o_weights @ leaves[:, 0:4]) / ow_s
            leaves[:, 0:4] -= o_means[None, :]
        if dw_s > 0.0:
            d_means = (d_weights @ leaves[:, 4:8]) / dw_s
            leaves[:, 4:8] -= d_means[None, :]
    return leaves


def _compute_daily_subskills(
    table: SubskillDailyTable,
    player_ids: IntArray,
    cutoff_ord: int,
    model: LokiSubskillModel,
    birthdates: Mapping[int, date],
    league_opp_efg: float,
    *,
    use_aging: bool,
    use_context: bool,
) -> tuple[FloatArray, FloatArray, FloatArray]:
    """Compute strictly pre-cutoff (< cutoff_ord) decayed observed subskills, denoms, and priors."""
    end = int(np.searchsorted(table.day, cutoff_ord, side="left"))
    n_p = player_ids.size
    asof_date = date.fromordinal(cutoff_ord)

    prior_mean = np.broadcast_to(model.pop_mean[None, :], (n_p, N_SUBSKILLS)).copy()
    if use_aging:
        for i in range(n_p):
            age = player_age_on(int(player_ids[i]), asof_date, birthdates)
            prior_mean[i] += model.aging_slopes @ _aging_basis(age)

    if end == 0:
        return prior_mean.copy(), np.zeros((n_p, N_SUBSKILLS), dtype=np.float64), prior_mean

    days = table.day[:end]
    pids = table.player_id[:end]
    idx = np.searchsorted(player_ids, pids)
    valid = (idx < n_p) & (player_ids[np.minimum(idx, n_p - 1)] == pids)
    if not np.any(valid):
        return prior_mean.copy(), np.zeros((n_p, N_SUBSKILLS), dtype=np.float64), prior_mean

    v_idx = idx[valid]
    age_seasons = (cutoff_ord - days[valid]).astype(np.float64) / SEASON_DAYS
    v_counts = table.counts[:end][valid]

    # Fast per-half-life decay aggregation (only up to 5 distinct half-lives!)
    uniq_hl = np.unique(model.half_lives)
    z_obs = np.zeros((n_p, N_SUBSKILLS), dtype=np.float64)
    denoms = np.zeros((n_p, N_SUBSKILLS), dtype=np.float64)

    for hl in uniq_hl:
        dec = np.power(0.5, age_seasons / float(hl))
        agg_c = np.zeros((n_p, len(SUBSKILL_COUNT_COLUMNS)), dtype=np.float64)
        w_c = v_counts * dec[:, None]
        for c in range(len(SUBSKILL_COUNT_COLUMNS)):
            np.add.at(agg_c[:, c], v_idx, w_c[:, c])
        vals_hl, den_hl = counts_to_subskills_and_denoms(agg_c, league_opp_efg=league_opp_efg)
        cols_m = np.flatnonzero(model.half_lives == hl)
        z_obs[:, cols_m] = vals_hl[:, cols_m]
        denoms[:, cols_m] = den_hl[:, cols_m]

    if use_context:
        # Recent-window (< CONTEXT_WINDOW_DAYS = 180 days, ~1 regular season) team context:
        # teammate FGA/100, teammate 3PA/100 (excluding self), and team pace (poss/game).
        recent_start = int(np.searchsorted(days, cutoff_ord - CONTEXT_WINDOW_DAYS, side="left"))
        if recent_start < end:
            t_fga: dict[str, float] = {}
            t_3pa: dict[str, float] = {}
            t_op: dict[str, float] = {}
            t_days: dict[str, set[int]] = {}
            p_team: dict[int, str] = {}
            p_fga = np.zeros(n_p, dtype=np.float64)
            p_3pa = np.zeros(n_p, dtype=np.float64)
            p_op = np.zeros(n_p, dtype=np.float64)
            for r_i in range(recent_start, end):
                tid = table.team_id[r_i]
                c_row = table.counts[r_i]
                op = float(c_row[SUB_COL_IDX["o_poss"]])
                fga = float(
                    c_row[SUB_COL_IDX["rim_fga"]]
                    + c_row[SUB_COL_IDX["paint_fga"]]
                    + c_row[SUB_COL_IDX["mid_fga"]]
                    + c_row[SUB_COL_IDX["c3_fga"]]
                    + c_row[SUB_COL_IDX["atb3_fga"]]
                )
                tpa = float(c_row[SUB_COL_IDX["c3_fga"]] + c_row[SUB_COL_IDX["atb3_fga"]])
                t_fga[tid] = t_fga.get(tid, 0.0) + fga
                t_3pa[tid] = t_3pa.get(tid, 0.0) + tpa
                t_op[tid] = t_op.get(tid, 0.0) + op
                t_days.setdefault(tid, set()).add(int(table.day[r_i]))
                p_int = int(table.player_id[r_i])
                p_team[p_int] = tid
                pi = int(np.searchsorted(player_ids, p_int))
                if pi < n_p and int(player_ids[pi]) == p_int:
                    p_fga[pi] += fga
                    p_3pa[pi] += tpa
                    p_op[pi] += op
            for i in range(n_p):
                tid_i = p_team.get(int(player_ids[i]))
                if tid_i is None:
                    continue
                rem_op = max(t_op[tid_i] - p_op[i], 100.0)
                n_games = max(len(t_days.get(tid_i, set())), 1)
                tm_fga = 100.0 * max(t_fga[tid_i] - p_fga[i], 0.0) / rem_op
                tm_3pa = 100.0 * max(t_3pa[tid_i] - p_3pa[i], 0.0) / rem_op
                tm_pace = t_op[tid_i] / (5.0 * n_games)
                ctx_delta = np.array(
                    [
                        tm_fga - model.ctx_mean[0],
                        tm_3pa - model.ctx_mean[1],
                        tm_pace - model.ctx_mean[2],
                    ],
                    dtype=np.float64,
                )
                for m in RATE_IDXS:
                    if denoms[i, m] > 0.0:
                        z_obs[i, m] -= float(model.ctx_weights[m] @ ctx_delta)

    return z_obs, denoms, prior_mean


def load_loki_daily_ratings(
    loki_dir: Path,
    arm: str,
    seasons: Sequence[int],
    config_hash: str,
    *,
    model_id: str | None = None,
) -> DailyRatings:
    """Load materialized daily as-of LOKI Parquet outputs into M11's canonical DailyRatings."""
    return load_arc_daily_ratings(loki_dir, arm, seasons, config_hash, model_id=model_id or arm)


def build_loki(
    data_root: Path,
    action_ev_dir: Path,
    arc_dir: Path,
    out_dir: Path,
) -> dict[str, Any]:
    """Fit pre-cutoff LOKI covariant subskill models and materialize daily predictive EBV-RAPM."""
    t0 = time.perf_counter()
    start_code_hashes = arc_loki_code_hashes()
    start_git_head = git_head_sha()
    out_dir.mkdir(parents=True, exist_ok=True)

    arc_dev = json.loads((arc_dir / "dev_selection.json").read_text())
    h_lineup = float(arc_dev["h_lineup_seasons"])
    lam_o = float(arc_dev["lambda_o"])
    lam_d = float(arc_dev["lambda_d"])
    cold_o = float(arc_dev["cold_o"])
    cold_d = float(arc_dev["cold_d"])

    birthdates = load_player_birthdates(data_root)
    all_sub_seasons = sorted(
        int(p.stem) for p in (action_ev_dir / "player_game_subskills").glob("*.parquet")
    )
    sub_table = load_subskill_daily_table(action_ev_dir / "player_game_subskills", all_sub_seasons)

    # Load dated ActionPricing parents (2020 for 2021, 2021 for 2022, frozen 2022 for 2023-25)
    pricings: dict[int, ActionPricing] = {}
    for p_yr in (2020, 2021, FROZEN_PARENT_YEAR):
        p_path = action_ev_dir / "pricing" / f"{p_yr}.json"
        pricings[p_yr] = ActionPricing.from_dict(json.loads(p_path.read_text()))

    # Fit strictly causal pre-season subskill models for 2021, 2022, and frozen 2023+ (< 2023-07-01)
    models_by_cutoff: dict[int, LokiSubskillModel] = {
        2021: fit_loki_subskill_model(
            sub_table,
            birthdates,
            cutoff_ord=date(2021, 7, 1).toordinal(),
            league_opp_efg=pricings[2020].league_opp_efg,
        ),
        2022: fit_loki_subskill_model(
            sub_table,
            birthdates,
            cutoff_ord=date(2022, 7, 1).toordinal(),
            league_opp_efg=pricings[2021].league_opp_efg,
        ),
        2023: fit_loki_subskill_model(
            sub_table,
            birthdates,
            cutoff_ord=DEV_END_ORD,
            league_opp_efg=pricings[FROZEN_PARENT_YEAR].league_opp_efg,
        ),
    }

    fit_meta_path = out_dir / "loki_fit.json"
    fit_meta = {
        "contract": CONTRACT,
        "frozen_parent_cutoff": "2023-07-01",
        "frozen_pricing_year": FROZEN_PARENT_YEAR,
        "frozen_model": models_by_cutoff[2023].to_dict(),
        "cov_beats_diag_pre2023": (
            models_by_cutoff[2023].cov_dev_mse < models_by_cutoff[2023].diag_dev_mse
        ),
        "cov_dev_mse": models_by_cutoff[2023].cov_dev_mse,
        "diag_dev_mse": models_by_cutoff[2023].diag_dev_mse,
    }
    fit_meta_path.write_text(json.dumps(fit_meta, indent=2) + "\n")
    artifacts: dict[str, str] = {"loki_fit.json": _sha256_file(fit_meta_path)}

    with TemporaryDirectory(prefix="loki-all-") as tmp:
        all_rows = load_rows(data_root / "processed", ALL_RAPM_SEASONS, Path(tmp))
        return _materialize_loki(
            all_rows=all_rows,
            sub_table=sub_table,
            birthdates=birthdates,
            models_by_cutoff=models_by_cutoff,
            pricings=pricings,
            action_ev_dir=action_ev_dir,
            arc_dir=arc_dir,
            out_dir=out_dir,
            h_lineup=h_lineup,
            lam_o=lam_o,
            lam_d=lam_d,
            cold_o=cold_o,
            cold_d=cold_d,
            fit_meta=fit_meta,
            artifacts=artifacts,
            t0=t0,
            start_code_hashes=start_code_hashes,
            start_git_head=start_git_head,
        )


def _materialize_loki(
    *,
    all_rows: Rows,
    sub_table: SubskillDailyTable,
    birthdates: Mapping[int, date],
    models_by_cutoff: Mapping[int, LokiSubskillModel],
    pricings: Mapping[int, ActionPricing],
    action_ev_dir: Path,
    arc_dir: Path,
    out_dir: Path,
    h_lineup: float,
    lam_o: float,
    lam_d: float,
    cold_o: float,
    cold_d: float,
    fit_meta: Mapping[str, Any],
    artifacts: dict[str, str],
    t0: float,
    start_code_hashes: Mapping[str, str],
    start_git_head: str,
) -> dict[str, Any]:
    all_pids = np.unique(np.concatenate([all_rows.offense.ravel(), all_rows.defense.ravel()]))
    n_ctx = all_rows.context.shape[1]
    n_base = 1 + n_ctx + 2 * all_pids.size
    m_all = build_design_matrix(all_rows.offense, all_rows.defense, all_rows.context, all_pids)
    off_idx_all = np.searchsorted(all_pids, all_rows.offense)
    def_idx_all = np.searchsorted(all_pids, all_rows.defense)

    # Fit strictly causal pre-season prior scales (s_O, s_D) separately for EACH arm (#460)
    loki_scales: dict[int, dict[str, tuple[float, float]]] = {}
    for s_cut in (2021, 2022, 2023):
        cut_ord = date(s_cut, 7, 1).toordinal()
        pre_mask = all_rows.day < cut_ord
        m_pre = build_design_matrix(
            all_rows.offense[pre_mask],
            all_rows.defense[pre_mask],
            all_rows.context[pre_mask],
            all_pids,
        )
        age_pre = (cut_ord - all_rows.day[pre_mask]).astype(np.float64) / SEASON_DAYS
        w_pre = np.power(0.5, age_pre / h_lineup)
        y_pre = all_rows.y[pre_mask]
        g_pre = (m_pre.T @ diags(w_pre) @ m_pre).toarray()
        r_pre = np.asarray(m_pre.T @ (w_pre * y_pre), dtype=np.float64)
        y_sq_pre = float(np.sum(w_pre * y_pre * y_pre))
        w_sum_pre = float(np.sum(w_pre))
        ow_pre = np.zeros(all_pids.size, dtype=np.float64)
        dw_pre = np.zeros(all_pids.size, dtype=np.float64)
        oi_pre = np.searchsorted(all_pids, all_rows.offense[pre_mask])
        di_pre = np.searchsorted(all_pids, all_rows.defense[pre_mask])
        for col in range(5):
            np.add.at(ow_pre, oi_pre[:, col], w_pre)
            np.add.at(dw_pre, di_pre[:, col], w_pre)
        pr = pricings[s_cut - 1]
        mdl = models_by_cutoff[s_cut]
        z_ctx_pre, den_ctx_pre, pm_age_pre = _compute_daily_subskills(
            sub_table,
            all_pids,
            cut_ord,
            mdl,
            birthdates,
            pr.league_opp_efg,
            use_aging=True,
            use_context=True,
        )
        z_noctx_pre, den_noctx_pre, _ = _compute_daily_subskills(
            sub_table,
            all_pids,
            cut_ord,
            mdl,
            birthdates,
            pr.league_opp_efg,
            use_aging=True,
            use_context=False,
        )
        pm_noage_pre = np.broadcast_to(mdl.pop_mean[None, :], (all_pids.size, N_SUBSKILLS))
        pre_arm_thetas: list[tuple[str, FloatArray]] = [
            (
                "loki",
                shrink_subskills_mvn(
                    z_ctx_pre, den_ctx_pre, pm_age_pre, mdl.sigma_cov, mdl.within_var
                ),
            ),
            (
                "loki_diag",
                shrink_subskills_mvn(
                    z_ctx_pre, den_ctx_pre, pm_age_pre, mdl.sigma_diag, mdl.within_var
                ),
            ),
            (
                "loki_no_aging",
                shrink_subskills_mvn(
                    z_ctx_pre, den_ctx_pre, pm_noage_pre, mdl.sigma_cov, mdl.within_var
                ),
            ),
            (
                "loki_no_context",
                shrink_subskills_mvn(
                    z_noctx_pre, den_noctx_pre, pm_age_pre, mdl.sigma_cov, mdl.within_var
                ),
            ),
        ]
        loki_scales[s_cut] = {}
        for arm_name, theta_pre in pre_arm_thetas:
            leaves_pre = project_subskills_to_ebv_leaves(
                theta_pre,
                pr,
                ow_pre,
                dw_pre,
                league_opp_fga_100=mdl.league_opp_fga_100,
                foul_ft_share=mdl.foul_ft_share,
            )
            fit_pre = solve_ebv_rapm_from_gram(
                g_pre,
                r_pre,
                y_sq_pre,
                w_sum_pre,
                all_pids,
                n_ctx,
                leaves_pre,
                ow_pre,
                dw_pre,
                lambda_o=lam_o,
                lambda_d=lam_d,
                fixed_scales=None,
            )
            loki_scales[s_cut][arm_name] = (fit_pre.s_o, fit_pre.s_d)

    unique_days = np.unique(all_rows.day)
    day_starts = np.searchsorted(all_rows.day, unique_days, side="left")
    day_ends = np.searchsorted(all_rows.day, unique_days, side="right")

    gram = np.zeros((n_base, n_base), dtype=np.float64)
    rhs = np.zeros(n_base, dtype=np.float64)
    o_w = np.zeros(all_pids.size, dtype=np.float64)
    d_w = np.zeros(all_pids.size, dtype=np.float64)
    last_played_day = np.full(all_pids.size, -(10**9), dtype=np.int64)
    y_sq_sum = 0.0
    w_sum = 0.0
    prev_day = int(unique_days[0])

    part_ratings: dict[tuple[str, int], list[tuple[Any, ...]]] = {
        (arm, s): [] for arm in LOKI_ARMS for s in ASOF_OUTPUT_SEASONS
    }
    part_heads: dict[tuple[str, int], list[tuple[Any, ...]]] = {
        (arm, s): [] for arm in LOKI_ARMS for s in ASOF_OUTPUT_SEASONS
    }

    max_additivity_err = 0.0
    for d_i, (day_val, s_i, e_i) in enumerate(zip(unique_days, day_starts, day_ends, strict=True)):
        day_int = int(day_val)
        if d_i > 0:
            decay = 0.5 ** ((day_int - prev_day) / (h_lineup * SEASON_DAYS))
            gram *= decay
            rhs *= decay
            o_w *= decay
            d_w *= decay
            y_sq_sum *= decay
            w_sum *= decay
            prev_day = day_int

        day_seasons = np.unique(all_rows.season[s_i:e_i])
        out_seasons_today = [int(s) for s in day_seasons if int(s) in ASOF_OUTPUT_SEASONS]
        if out_seasons_today:
            asof_date = date.fromordinal(day_int)
            diag_pen = np.zeros(n_base, dtype=np.float64)
            diag_pen[0] = 1e-8
            if n_ctx > 0:
                diag_pen[1 : 1 + n_ctx] = 1e-6
            diag_pen[1 + n_ctx : 1 + n_ctx + all_pids.size] = lam_o
            diag_pen[1 + n_ctx + all_pids.size :] = lam_d
            h_day = gram.copy()
            h_day[np.arange(n_base), np.arange(n_base)] += diag_pen
            day_chol = np.asarray(np.linalg.cholesky(h_day), dtype=np.float64)

            has_rapm = (o_w > 0.0) | (d_w > 0.0)

            for s_out in out_seasons_today:
                parent_key = min(s_out, 2023)
                mdl = models_by_cutoff[parent_key]
                pr = pricings[FROZEN_PARENT_YEAR if s_out >= 2023 else s_out - 1]
                arm_scales = loki_scales[parent_key]

                # Compute base observed subskills with context on and context off
                z_ctx, den_ctx, pm_age = _compute_daily_subskills(
                    sub_table,
                    all_pids,
                    day_int,
                    mdl,
                    birthdates,
                    pr.league_opp_efg,
                    use_aging=True,
                    use_context=True,
                )
                z_noctx, den_noctx, _ = _compute_daily_subskills(
                    sub_table,
                    all_pids,
                    day_int,
                    mdl,
                    birthdates,
                    pr.league_opp_efg,
                    use_aging=True,
                    use_context=False,
                )
                pm_noage = np.broadcast_to(mdl.pop_mean[None, :], (all_pids.size, N_SUBSKILLS))

                # Causal activity pruning (#460): emit only players active within ACTIVITY_WINDOW_DAYS
                has_sub = den_ctx[:, 0] > 0.0
                emit_mask = active_player_mask(last_played_day, day_int, has_rapm | has_sub)
                emit_idx = np.flatnonzero(emit_mask)

                arm_thetas: list[tuple[str, FloatArray]] = [
                    (
                        "loki",
                        shrink_subskills_mvn(z_ctx, den_ctx, pm_age, mdl.sigma_cov, mdl.within_var),
                    ),
                    (
                        "loki_diag",
                        shrink_subskills_mvn(
                            z_ctx, den_ctx, pm_age, mdl.sigma_diag, mdl.within_var
                        ),
                    ),
                    (
                        "loki_no_aging",
                        shrink_subskills_mvn(
                            z_ctx, den_ctx, pm_noage, mdl.sigma_cov, mdl.within_var
                        ),
                    ),
                    (
                        "loki_no_context",
                        shrink_subskills_mvn(
                            z_noctx, den_noctx, pm_age, mdl.sigma_cov, mdl.within_var
                        ),
                    ),
                ]
                for arm_name, theta_arm in arm_thetas:
                    leaves_arm = project_subskills_to_ebv_leaves(
                        theta_arm,
                        pr,
                        o_w,
                        d_w,
                        league_opp_fga_100=mdl.league_opp_fga_100,
                        foul_ft_share=mdl.foul_ft_share,
                    )
                    fit_d = solve_ebv_rapm_from_gram(
                        gram,
                        rhs,
                        y_sq_sum,
                        w_sum,
                        all_pids,
                        n_ctx,
                        leaves_arm,
                        o_w,
                        d_w,
                        lambda_o=lam_o,
                        lambda_d=lam_d,
                        fixed_scales=arm_scales[arm_name],
                        precomputed_chol=day_chol,
                    )
                    max_additivity_err = max(max_additivity_err, fit_d.check_additivity())
                    head_row = (
                        asof_date,
                        float(fit_d.intercept),
                        [float(x) for x in fit_d.gamma],
                        cold_o,
                        cold_d,
                        float(fit_d.s_o),
                        float(fit_d.s_d),
                    )
                    r_rows = [
                        (
                            asof_date,
                            int(fit_d.player_ids[k]),
                            float(fit_d.o_arc[k]),
                            float(fit_d.d_arc[k]),
                            float(fit_d.o_arc[k] + fit_d.d_arc[k]),
                            float(fit_d.o_arc[k] + fit_d.d_arc[k]),
                            float(fit_d.uncertainty_std[k]),
                            float(fit_d.o_shot_selection[k]),
                            float(fit_d.o_shot_conversion[k]),
                            float(fit_d.o_poss_generation[k]),
                            float(fit_d.o_poss_retention[k]),
                            float(fit_d.o_rapm_residual[k]),
                            float(fit_d.d_shot_selection[k]),
                            float(fit_d.d_shot_conversion[k]),
                            float(fit_d.d_poss_generation[k]),
                            float(fit_d.d_poss_retention[k]),
                            float(fit_d.d_rapm_residual[k]),
                        )
                        for k in emit_idx
                    ]
                    part_heads[(arm_name, s_out)].append(head_row)
                    part_ratings[(arm_name, s_out)].extend(r_rows)

        # Accumulate today's games strictly AFTER emitting today's pregame snapshot
        m_day = m_all[s_i:e_i]
        y_day = all_rows.y[s_i:e_i]
        gram += (m_day.T @ m_day).toarray()
        rhs += np.asarray(m_day.T @ y_day, dtype=np.float64)
        y_sq_sum += float(np.dot(y_day, y_day))
        w_sum += float(e_i - s_i)
        for col in range(5):
            o_col = off_idx_all[s_i:e_i, col]
            d_col = def_idx_all[s_i:e_i, col]
            np.add.at(o_w, o_col, 1.0)
            np.add.at(d_w, d_col, 1.0)
            last_played_day[o_col] = day_int
            last_played_day[d_col] = day_int

    for arm in LOKI_ARMS:
        for s in ASOF_OUTPUT_SEASONS:
            r_sha, h_sha = _write_asof_partition(
                out_dir / "asof" / arm / str(s),
                part_ratings[(arm, s)],
                part_heads[(arm, s)],
            )
            artifacts[f"asof/{arm}/{s}/ratings.parquet"] = r_sha
            artifacts[f"asof/{arm}/{s}/heads.parquet"] = h_sha

    if arc_loki_code_hashes() != start_code_hashes or git_head_sha() != start_git_head:
        raise RuntimeError(
            "LOKI source files or git HEAD changed during build; rerun from a dedicated worktree."
        )
    elapsed = time.perf_counter() - t0
    peak_mb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1024 * 1024)
    manifest: dict[str, Any] = {
        "contract": CONTRACT,
        "git_head": start_git_head,
        "code_sha256": dict(start_code_hashes),
        "activity_window_days": ACTIVITY_WINDOW_DAYS,
        "arms": list(LOKI_ARMS),
        "asof_seasons": list(ASOF_OUTPUT_SEASONS),
        "dev_diagnostic_seasons": [2021, 2022],
        "eval_seasons": [2023, 2024, 2025],
        "action_ev_manifest_sha256": _sha256_file(action_ev_dir / "manifest.json"),
        "arc_manifest_sha256": _sha256_file(arc_dir / "manifest.json"),
        "loki_fit_sha256": artifacts["loki_fit.json"],
        "frozen_loki_scales": {
            "s_o": loki_scales[2023]["loki"][0],
            "s_d": loki_scales[2023]["loki"][1],
        },
        "frozen_arm_scales": {
            arm: {"s_o": loki_scales[2023][arm][0], "s_d": loki_scales[2023][arm][1]}
            for arm in LOKI_ARMS
        },
        "cov_beats_diag_pre2023": fit_meta["cov_beats_diag_pre2023"],
        "cov_dev_mse": fit_meta["cov_dev_mse"],
        "diag_dev_mse": fit_meta["diag_dev_mse"],
        "max_additivity_err": max_additivity_err,
        "elapsed_seconds": round(elapsed, 2),
        "peak_rss_mib": round(peak_mb, 1),
        "artifacts": artifacts,
    }
    m_path = out_dir / "manifest.json"
    m_path.write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build LOKI predictive EBV-RAPM (#366).")
    parser.add_argument("data_root", type=Path)
    parser.add_argument("action_ev_dir", type=Path)
    parser.add_argument("arc_dir", type=Path)
    parser.add_argument("out_dir", type=Path)
    args = parser.parse_args(argv)
    manifest = build_loki(args.data_root, args.action_ev_dir, args.arc_dir, args.out_dir)
    print(json.dumps({k: v for k, v in manifest.items() if k != "artifacts"}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
