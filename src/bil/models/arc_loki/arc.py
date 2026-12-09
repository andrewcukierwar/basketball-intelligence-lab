"""ARC (Adjusted Regularized Contribution / EBV-RAPM) model (M11c.3 / #365).

Implements ``docs/research/arc-loki-methodology.md`` §4 and ADR-0060:
- Prior-centered offensive/defensive weighted ridge RAPM regularized directly toward
  #364's bottom-up Expected Box Value (EBV) prior.
- Joint prior scaling (s_O, s_D) fit inside descriptive and pre-2023 development solves;
  frozen (s_O*, s_D*, lambda_O*, lambda_D*, k_ebv*, h_box*, h_lineup*) for 2023+ daily
  evaluation snapshots.
- Exact additive tree decomposition (verified < 1e-9):
  o_shot_selection + o_shot_conversion + o_poss_generation + o_poss_retention + o_rapm_residual == o_arc
  d_shot_selection + d_shot_conversion + d_poss_generation + d_poss_retention + d_rapm_residual == d_arc
- Matched-design comparator arm ``arc_box_reg`` replacing bottom-up EBV with a strictly
  pre-2023 Ridge-regressed box-to-RAPM linear prior on identical RAPM rows/penalties.

Usage:
    uv run python -m bil.models.arc_loki.arc data data/processed/arc_loki/action_ev data/processed/arc_loki/arc
"""

from __future__ import annotations

import argparse
import hashlib
import json
import resource
import subprocess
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
from scipy.sparse import csr_matrix, diags  # type: ignore[import-untyped]

from bil.evaluation.m11_inputs import load_rows
from bil.evaluation.m11_ratings import DailyRatings, from_records
from bil.models.lebron.luck import BOX_PINS
from bil.models.rapm.multiseason import Rows

FloatArray = NDArray[np.float64]
IntArray = NDArray[np.int64]

CONTRACT = "arc-ebv-rapm-issue-460-v2"
DEV_END_ORD = date(2023, 7, 1).toordinal()
DEV_HISTORY_SEASONS: tuple[int, ...] = (2018, 2019, 2020, 2021, 2022)
ALL_RAPM_SEASONS: tuple[int, ...] = (2018, 2019, 2020, 2021, 2022, 2023, 2024, 2025)
DEV_SCORED_SEASONS: tuple[int, ...] = (2021, 2022)
ASOF_OUTPUT_SEASONS: tuple[int, ...] = (2021, 2022, 2023, 2024, 2025)

SEASON_DAYS = 365.25
# Causal activity pruning rule (Original, outcome-informed, #460): emit a player on
# `as_of_date` iff they have played strictly before `as_of_date` within the last 365 days.
ACTIVITY_WINDOW_DAYS = 365
H_LINEUP_GRID: tuple[float, ...] = (0.75, 1.0, 1.5, 2.0, 3.0)
H_BOX_GRID: tuple[float, ...] = (1.5, 2.0, 3.0, 6.0)
K_PRIOR_GRID: tuple[float, ...] = (250.0, 500.0, 1000.0, 2000.0, 4000.0)
LAMBDA_GRID: tuple[float, ...] = (1000.0, 2000.0, 4000.0, 8000.0, 16000.0)
BOX_FEATURES: tuple[str, ...] = (
    "pts",
    "fga",
    "fg3a",
    "fta",
    "oreb",
    "dreb",
    "ast",
    "tov",
    "stl",
    "blk",
    "pf",
)
ADDITIVITY_TOL = 1e-9


@dataclass(frozen=True)
class ARCFit:
    """Solved ARC (EBV-RAPM) snapshot with exact 8-leaf + residual tree decomposition."""

    player_ids: IntArray
    intercept: float
    gamma: FloatArray
    s_o: float
    s_d: float
    o_arc: FloatArray
    d_arc: FloatArray
    o_shot_selection: FloatArray
    o_shot_conversion: FloatArray
    o_poss_generation: FloatArray
    o_poss_retention: FloatArray
    o_rapm_residual: FloatArray
    d_shot_selection: FloatArray
    d_shot_conversion: FloatArray
    d_poss_generation: FloatArray
    d_poss_retention: FloatArray
    d_rapm_residual: FloatArray
    uncertainty_std: FloatArray
    raw_o_mean: float
    raw_d_mean: float

    def check_additivity(self) -> float:
        arrays = (
            self.o_arc,
            self.d_arc,
            self.o_shot_selection,
            self.o_shot_conversion,
            self.o_poss_generation,
            self.o_poss_retention,
            self.o_rapm_residual,
            self.d_shot_selection,
            self.d_shot_conversion,
            self.d_poss_generation,
            self.d_poss_retention,
            self.d_rapm_residual,
            self.uncertainty_std,
        )
        for arr in arrays:
            if not np.all(np.isfinite(arr)):
                raise ValueError("ARC fit contains non-finite values")
        o_sum = (
            self.o_shot_selection
            + self.o_shot_conversion
            + self.o_poss_generation
            + self.o_poss_retention
            + self.o_rapm_residual
        )
        d_sum = (
            self.d_shot_selection
            + self.d_shot_conversion
            + self.d_poss_generation
            + self.d_poss_retention
            + self.d_rapm_residual
        )
        err = float(
            max(
                np.max(np.abs(o_sum - self.o_arc)),
                np.max(np.abs(d_sum - self.d_arc)),
            )
        )
        if not np.isfinite(err) or not (err < ADDITIVITY_TOL):
            raise ValueError(f"ARC tree additivity violated: max_err={err:.3e}")
        return err


@dataclass(frozen=True)
class EBVDailyTable:
    """In-memory sorted player-game EBV leaf totals for fast daily as-of aggregation."""

    day: IntArray
    player_id: IntArray
    o_poss: FloatArray
    d_poss: FloatArray
    leaves: FloatArray  # shape (N, 8): O(sel, conv, gen, ret), D(sel, conv, gen, ret)


@dataclass(frozen=True)
class BoxDailyTable:
    """In-memory sorted player-game box stats for the matched arc_box_reg comparator."""

    day: IntArray
    player_id: IntArray
    poss: FloatArray
    stats: FloatArray  # shape (N, len(BOX_FEATURES))


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def arc_loki_code_hashes(pkg_dir: Path | None = None) -> dict[str, str]:
    """Return SHA-256 digests of all Python modules under ``src/bil/models/arc_loki``."""
    base = pkg_dir or Path(__file__).resolve().parent
    return {f"src/bil/models/arc_loki/{p.name}": _sha256_file(p) for p in sorted(base.glob("*.py"))}


def git_head_sha(cwd: Path | None = None) -> str:
    """Resolve current git HEAD SHA for build-manifest provenance."""
    target = cwd or Path(__file__).resolve().parent
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=target, text=True, stderr=subprocess.DEVNULL
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def build_design_matrix(
    offense: IntArray,
    defense: IntArray,
    context: FloatArray,
    player_ids: IntArray,
) -> csr_matrix:
    """Build sparse design M = [1, context, +X_O, -X_D] with shape (N, 1 + C + 2P)."""
    n_rows = offense.shape[0]
    n_ctx = context.shape[1]
    n_players = player_ids.size
    n_cols = 1 + n_ctx + 2 * n_players

    off_idx = np.searchsorted(player_ids, offense)
    def_idx = np.searchsorted(player_ids, defense)
    if (
        np.any(off_idx >= n_players)
        or np.any(player_ids[off_idx] != offense)
        or np.any(def_idx >= n_players)
        or np.any(player_ids[def_idx] != defense)
    ):
        raise ValueError("Design matrix contains player IDs missing from player_ids index")

    width = 1 + n_ctx + 10
    rows_idx = np.repeat(np.arange(n_rows, dtype=np.int64), width)
    cols = np.empty((n_rows, width), dtype=np.int64)
    vals = np.empty((n_rows, width), dtype=np.float64)

    cols[:, 0] = 0
    vals[:, 0] = 1.0
    if n_ctx > 0:
        cols[:, 1 : 1 + n_ctx] = np.arange(1, 1 + n_ctx, dtype=np.int64)
        vals[:, 1 : 1 + n_ctx] = context
    cols[:, 1 + n_ctx : 1 + n_ctx + 5] = 1 + n_ctx + off_idx
    vals[:, 1 + n_ctx : 1 + n_ctx + 5] = 1.0
    cols[:, 1 + n_ctx + 5 :] = 1 + n_ctx + n_players + def_idx
    vals[:, 1 + n_ctx + 5 :] = -1.0

    return csr_matrix((vals.ravel(), (rows_idx, cols.ravel())), shape=(n_rows, n_cols))


def _solve_spd(h_mat: FloatArray, rhs: FloatArray) -> FloatArray:
    """Solve symmetric positive-definite linear system using NumPy LAPACK."""
    return np.asarray(np.linalg.solve(h_mat, rhs), dtype=np.float64)


def _solve_from_cholesky(chol_lower: FloatArray, rhs: FloatArray) -> FloatArray:
    """Solve (L L^T) x = rhs given lower-triangular Cholesky factor L."""
    y = np.linalg.solve(chol_lower, rhs)
    return np.asarray(np.linalg.solve(chol_lower.T, y), dtype=np.float64)


def solve_ebv_rapm_from_gram(
    gram: FloatArray,
    rhs: FloatArray,
    y_sq_sum: float,
    w_sum: float,
    player_ids: IntArray,
    n_ctx: int,
    ebv_leaves: FloatArray,  # shape (P, 8)
    player_o_weights: FloatArray,  # shape (P,)
    player_d_weights: FloatArray,  # shape (P,)
    *,
    lambda_o: float,
    lambda_d: float,
    fixed_scales: tuple[float, float] | None = None,
    precomputed_chol: FloatArray | None = None,
) -> ARCFit:
    """Solve EBV-RAPM from accumulated Gram matrix G = M^T W M and RHS b = M^T W y.

    When ``fixed_scales is None``, jointly solves for unpenalized prior scales ``(s_O, s_D)``
    inside the same linear system (descriptive & development parent fits).
    When ``fixed_scales = (s_O, s_D)``, holds prior scales fixed (strict daily evaluation fits).
    """
    n_players = player_ids.size
    n_base = 1 + n_ctx + 2 * n_players
    if gram.shape != (n_base, n_base):
        raise ValueError(f"Expected Gram shape {(n_base, n_base)}, got {gram.shape}")
    if ebv_leaves.shape != (n_players, 8):
        raise ValueError(f"Expected ebv_leaves shape {(n_players, 8)}, got {ebv_leaves.shape}")

    ebv_o = ebv_leaves[:, 0:4].sum(axis=1)
    ebv_d = ebv_leaves[:, 4:8].sum(axis=1)

    p_o = np.zeros(n_base, dtype=np.float64)
    p_d = np.zeros(n_base, dtype=np.float64)
    p_o[1 + n_ctx : 1 + n_ctx + n_players] = ebv_o
    p_d[1 + n_ctx + n_players :] = ebv_d

    diag_pen = np.zeros(n_base, dtype=np.float64)
    # Tiny numerical stabilizer on unpenalized intercept/context for rank safety
    diag_pen[0] = 1e-8
    if n_ctx > 0:
        diag_pen[1 : 1 + n_ctx] = 1e-6
    diag_pen[1 + n_ctx : 1 + n_ctx + n_players] = lambda_o
    diag_pen[1 + n_ctx + n_players :] = lambda_d

    if fixed_scales is None:
        # Joint solve over [theta_base (delta), s_O, s_D] with unpenalized s_O, s_D (§4.1)
        gp_o = gram @ p_o
        gp_d = gram @ p_d
        p_oo = float(p_o @ gp_o)
        p_dd = float(p_d @ gp_d)
        n_full = n_base + 2
        h_mat = np.empty((n_full, n_full), dtype=np.float64)
        h_mat[:n_base, :n_base] = gram
        h_mat[np.arange(n_base), np.arange(n_base)] += diag_pen
        h_mat[:n_base, n_base] = gp_o
        h_mat[n_base, :n_base] = gp_o
        h_mat[:n_base, n_base + 1] = gp_d
        h_mat[n_base + 1, :n_base] = gp_d
        # Strictly unpenalized when identifiable; tiny guard only if prior is identically zero
        h_mat[n_base, n_base] = p_oo if p_oo > 1e-12 else 1.0
        h_mat[n_base, n_base + 1] = float(p_o @ gp_d)
        h_mat[n_base + 1, n_base] = h_mat[n_base, n_base + 1]
        h_mat[n_base + 1, n_base + 1] = p_dd if p_dd > 1e-12 else 1.0

        rhs_full = np.empty(n_full, dtype=np.float64)
        rhs_full[:n_base] = rhs
        rhs_full[n_base] = float(p_o @ rhs) if p_oo > 1e-12 else 0.0
        rhs_full[n_base + 1] = float(p_d @ rhs) if p_dd > 1e-12 else 0.0

        sol = _solve_spd(h_mat, rhs_full)
        delta_all = sol[:n_base]
        s_o = float(sol[n_base]) if p_oo > 1e-12 else 0.0
        s_d = float(sol[n_base + 1]) if p_dd > 1e-12 else 0.0
    else:
        s_o, s_d = float(fixed_scales[0]), float(fixed_scales[1])
        p_vec = s_o * p_o + s_d * p_d
        rhs_res = rhs - gram @ p_vec
        if precomputed_chol is not None:
            delta_all = _solve_from_cholesky(precomputed_chol, rhs_res)
        else:
            h_mat = gram.copy()
            h_mat[np.arange(n_base), np.arange(n_base)] += diag_pen
            delta_all = _solve_spd(h_mat, rhs_res)

    intercept = float(delta_all[0])
    gamma = delta_all[1 : 1 + n_ctx].copy()
    delta_o = delta_all[1 + n_ctx : 1 + n_ctx + n_players].copy()
    delta_d = delta_all[1 + n_ctx + n_players :].copy()

    # Raw ratings before neutral-rotation centering
    o_raw = s_o * ebv_o + delta_o
    d_raw = s_d * ebv_d + delta_d

    w_o_sum = float(player_o_weights.sum())
    w_d_sum = float(player_d_weights.sum())
    o_bar = float((player_o_weights @ o_raw) / w_o_sum) if w_o_sum > 0 else float(o_raw.mean())
    d_bar = float((player_d_weights @ d_raw) / w_d_sum) if w_d_sum > 0 else float(d_raw.mean())

    # Assign centering shift to rapm_residual and absorb 5*(o_bar - d_bar) into intercept (§4.2)
    delta_o_c = delta_o - o_bar
    delta_d_c = delta_d - d_bar
    intercept_c = intercept + 5.0 * (o_bar - d_bar)

    o_sel = s_o * ebv_leaves[:, 0]
    o_conv = s_o * ebv_leaves[:, 1]
    o_gen = s_o * ebv_leaves[:, 2]
    o_ret = s_o * ebv_leaves[:, 3]
    d_sel = s_d * ebv_leaves[:, 4]
    d_conv = s_d * ebv_leaves[:, 5]
    d_gen = s_d * ebv_leaves[:, 6]
    d_ret = s_d * ebv_leaves[:, 7]

    o_arc = o_sel + o_conv + o_gen + o_ret + delta_o_c
    d_arc = d_sel + d_conv + d_gen + d_ret + delta_d_c

    # Fast posterior uncertainty proxy: sigma_y * sqrt(1/(g_oo + lam_o) + 1/(g_dd + lam_d))
    sigma_sq = max(y_sq_sum / max(w_sum, 1.0) - intercept_c**2, 100.0)
    g_diag_o = np.diag(gram)[1 + n_ctx : 1 + n_ctx + n_players]
    g_diag_d = np.diag(gram)[1 + n_ctx + n_players :]
    unc = np.sqrt(sigma_sq * (1.0 / (g_diag_o + lambda_o) + 1.0 / (g_diag_d + lambda_d)))

    fit = ARCFit(
        player_ids=player_ids.copy(),
        intercept=intercept_c,
        gamma=gamma,
        s_o=s_o,
        s_d=s_d,
        o_arc=o_arc,
        d_arc=d_arc,
        o_shot_selection=o_sel,
        o_shot_conversion=o_conv,
        o_poss_generation=o_gen,
        o_poss_retention=o_ret,
        o_rapm_residual=delta_o_c,
        d_shot_selection=d_sel,
        d_shot_conversion=d_conv,
        d_poss_generation=d_gen,
        d_poss_retention=d_ret,
        d_rapm_residual=delta_d_c,
        uncertainty_std=unc,
        raw_o_mean=o_bar,
        raw_d_mean=d_bar,
    )
    fit.check_additivity()
    return fit


def load_ebv_daily_table(ebv_dir: Path, seasons: Sequence[int]) -> EBVDailyTable:
    """Load player-game EBV leaf totals sorted by game_date across seasons."""
    paths = [str(ebv_dir / f"{s}.parquet") for s in seasons if (ebv_dir / f"{s}.parquet").exists()]
    if not paths:
        raise FileNotFoundError(f"No EBV parquet files found in {ebv_dir} for seasons {seasons}")
    sql_paths = ", ".join(f"'{p}'" for p in paths)
    with duckdb.connect() as con:
        rows = con.execute(
            f"""
            SELECT game_date, player_id, o_poss, d_poss,
                   o_shot_selection, o_shot_conversion, o_poss_generation, o_poss_retention,
                   d_shot_selection, d_shot_conversion, d_poss_generation, d_poss_retention
            FROM read_parquet([{sql_paths}])
            ORDER BY game_date, player_id
            """
        ).fetchall()
    n = len(rows)
    day = np.empty(n, dtype=np.int64)
    pid = np.empty(n, dtype=np.int64)
    o_poss = np.empty(n, dtype=np.float64)
    d_poss = np.empty(n, dtype=np.float64)
    leaves = np.empty((n, 8), dtype=np.float64)
    for i, r in enumerate(rows):
        day[i] = r[0].toordinal()
        pid[i] = int(r[1])
        o_poss[i] = float(r[2])
        d_poss[i] = float(r[3])
        leaves[i, :] = r[4:12]
    return EBVDailyTable(day=day, player_id=pid, o_poss=o_poss, d_poss=d_poss, leaves=leaves)


def load_box_daily_table(data_root: Path, seasons: Sequence[int]) -> BoxDailyTable:
    """Load player-game box stats sorted by game_date for the arc_box_reg comparator."""
    paths: list[str] = []
    for s in seasons:
        label = f"{s}-{str(s + 1)[-2:]}"
        box_sub = BOX_PINS[s][0]
        p = data_root / "raw" / label / box_sub / "player_game_logs.parquet"
        if p.exists():
            paths.append(str(p))
    if not paths:
        raise FileNotFoundError(f"No player_game_logs.parquet found for seasons {seasons}")
    sql_paths = ", ".join(f"'{p}'" for p in paths)
    feat_sql = ", ".join(f"COALESCE(CAST({c} AS DOUBLE), 0.0)" for c in BOX_FEATURES)
    with duckdb.connect() as con:
        rows = con.execute(
            f"""
            SELECT game_date, CAST(player_id AS BIGINT) AS pid,
                   COALESCE(CAST(poss AS DOUBLE), COALESCE(min, 0.0) * 2.05) AS poss,
                   {feat_sql}
            FROM read_parquet([{sql_paths}])
            WHERE game_date IS NOT NULL
            ORDER BY game_date, pid
            """
        ).fetchall()
    n = len(rows)
    day = np.empty(n, dtype=np.int64)
    pid = np.empty(n, dtype=np.int64)
    poss = np.empty(n, dtype=np.float64)
    stats = np.empty((n, len(BOX_FEATURES)), dtype=np.float64)
    for i, r in enumerate(rows):
        day[i] = r[0].toordinal()
        pid[i] = int(r[1])
        poss[i] = max(float(r[2]), 0.0)
        stats[i, :] = r[3:]
    return BoxDailyTable(day=day, player_id=pid, poss=poss, stats=stats)


def compute_decayed_ebv_leaves(
    table: EBVDailyTable,
    player_ids: IntArray,
    cutoff_ord: int,
    *,
    h_box_seasons: float,
    k_ebv: float,
) -> tuple[FloatArray, FloatArray, FloatArray]:
    """Compute exponentially time-decayed EBV leaves strictly for game_date < cutoff_ord."""
    end = int(np.searchsorted(table.day, cutoff_ord, side="left"))
    n_players = player_ids.size
    leaves_out = np.zeros((n_players, 8), dtype=np.float64)
    o_w = np.zeros(n_players, dtype=np.float64)
    d_w = np.zeros(n_players, dtype=np.float64)
    if end == 0:
        return leaves_out, o_w, d_w

    days = table.day[:end]
    pids = table.player_id[:end]
    idx = np.searchsorted(player_ids, pids)
    valid = (idx < n_players) & (player_ids[np.minimum(idx, n_players - 1)] == pids)
    if not np.any(valid):
        return leaves_out, o_w, d_w

    v_idx = idx[valid]
    age_seasons = (cutoff_ord - days[valid]).astype(np.float64) / SEASON_DAYS
    decay = np.power(0.5, age_seasons / h_box_seasons)

    np.add.at(o_w, v_idx, table.o_poss[:end][valid] * decay)
    np.add.at(d_w, v_idx, table.d_poss[:end][valid] * decay)
    weighted_leaves = table.leaves[:end][valid] * decay[:, None]
    for c in range(8):
        np.add.at(leaves_out[:, c], v_idx, weighted_leaves[:, c])

    o_scale = np.where(o_w > 0.0, 100.0 / (o_w + k_ebv), 0.0)
    d_scale = np.where(d_w > 0.0, 100.0 / (d_w + k_ebv), 0.0)
    leaves_out[:, 0:4] *= o_scale[:, None]
    leaves_out[:, 4:8] *= d_scale[:, None]

    # Center each leaf on the neutral-rotation (possession-weighted) baseline = 0.0
    # so the EBV prior enters RAPM without shrinkage-induced level drift.
    o_w_sum = float(o_w.sum())
    d_w_sum = float(d_w.sum())
    if o_w_sum > 0.0:
        o_active = o_w > 0.0
        o_leaf_means = (o_w @ leaves_out[:, 0:4]) / o_w_sum
        leaves_out[o_active, 0:4] -= o_leaf_means[None, :]
    if d_w_sum > 0.0:
        d_active = d_w > 0.0
        d_leaf_means = (d_w @ leaves_out[:, 4:8]) / d_w_sum
        leaves_out[d_active, 4:8] -= d_leaf_means[None, :]
    return leaves_out, o_w, d_w


def compute_decayed_box_rates(
    table: BoxDailyTable,
    player_ids: IntArray,
    cutoff_ord: int,
    *,
    h_box_seasons: float,
    k_box: float,
) -> FloatArray:
    """Compute time-decayed per-100 box features strictly for game_date < cutoff_ord."""
    end = int(np.searchsorted(table.day, cutoff_ord, side="left"))
    n_players = player_ids.size
    n_feat = len(BOX_FEATURES)
    rates = np.zeros((n_players, n_feat), dtype=np.float64)
    if end == 0:
        return rates

    days = table.day[:end]
    pids = table.player_id[:end]
    idx = np.searchsorted(player_ids, pids)
    valid = (idx < n_players) & (player_ids[np.minimum(idx, n_players - 1)] == pids)
    if not np.any(valid):
        return rates

    v_idx = idx[valid]
    age_seasons = (cutoff_ord - days[valid]).astype(np.float64) / SEASON_DAYS
    decay = np.power(0.5, age_seasons / h_box_seasons)

    w_poss = np.zeros(n_players, dtype=np.float64)
    np.add.at(w_poss, v_idx, table.poss[:end][valid] * decay)
    w_stats = table.stats[:end][valid] * decay[:, None]
    for c in range(n_feat):
        np.add.at(rates[:, c], v_idx, w_stats[:, c])

    # Shrink raw per-100 rates toward league mean rate using k_box pseudocount
    tot_poss = float(w_poss.sum())
    if tot_poss <= 0:
        return np.zeros((n_players, n_feat), dtype=np.float64)
    lg_rate = 100.0 * rates.sum(axis=0) / tot_poss
    raw_rate = np.where(
        w_poss[:, None] > 0.0, 100.0 * rates / np.maximum(w_poss[:, None], 1e-9), 0.0
    )
    shrink = w_poss / (w_poss + k_box)
    return shrink[:, None] * raw_rate + (1.0 - shrink[:, None]) * lg_rate[None, :]


def active_player_mask(
    last_played_day: IntArray,
    day_int: int,
    has_history: NDArray[np.bool_],
    *,
    window_days: int = ACTIVITY_WINDOW_DAYS,
) -> NDArray[np.bool_]:
    """Causal activity filter: player has prior history and played within ``window_days``."""
    return np.asarray(
        has_history & (last_played_day < day_int) & (last_played_day >= day_int - window_days),
        dtype=np.bool_,
    )


def _fit_box_reg_from_target(
    box_table: BoxDailyTable,
    player_ids: IntArray,
    o_w: FloatArray,
    d_w: FloatArray,
    target_o: FloatArray,
    target_d: FloatArray,
    *,
    h_box_seasons: float,
    k_box: float,
    cutoff_ord: int,
    lambda_o: float,
    lambda_d: float,
    ridge_box: float,
) -> dict[str, Any]:
    x_raw = compute_decayed_box_rates(
        box_table, player_ids, cutoff_ord, h_box_seasons=h_box_seasons, k_box=k_box
    )
    active = (o_w >= 250.0) & (d_w >= 250.0)
    if int(np.sum(active)) < 10:
        active = (o_w > 0.0) & (d_w > 0.0)
    x_mean = np.average(x_raw[active], axis=0, weights=o_w[active])
    x_std = np.sqrt(np.average((x_raw[active] - x_mean) ** 2, axis=0, weights=o_w[active]))
    x_std = np.where(x_std > 1e-6, x_std, 1.0)
    z = (x_raw[active] - x_mean) / x_std
    z_aug = np.column_stack([np.ones(z.shape[0]), z])
    wt = o_w[active]

    ztz = (z_aug.T * wt) @ z_aug
    pen = np.diag([0.0] + [ridge_box] * z.shape[1])
    w_o = np.linalg.solve(ztz + pen, (z_aug.T * wt) @ target_o[active])
    w_d = np.linalg.solve(ztz + pen, (z_aug.T * wt) @ target_d[active])

    return {
        "features": list(BOX_FEATURES),
        "x_mean": x_mean.tolist(),
        "x_std": x_std.tolist(),
        "w_o": w_o.tolist(),
        "w_d": w_d.tolist(),
        "h_box_seasons": h_box_seasons,
        "k_box": k_box,
        "ridge_box": ridge_box,
        "lambda_o": lambda_o,
        "lambda_d": lambda_d,
    }


def _compute_zero_prior_rapm_target(
    rows: Rows,
    player_ids: IntArray,
    *,
    h_lineup_seasons: float,
    cutoff_ord: int,
    lambda_o: float,
    lambda_d: float,
) -> tuple[FloatArray, FloatArray, FloatArray, FloatArray]:
    mask = rows.day < cutoff_ord
    if not np.any(mask):
        raise ValueError(f"No rows before ordinal {cutoff_ord} for box regression prior fit")

    m_mat = build_design_matrix(
        rows.offense[mask], rows.defense[mask], rows.context[mask], player_ids
    )
    age = (cutoff_ord - rows.day[mask]).astype(np.float64) / SEASON_DAYS
    w = np.power(0.5, age / h_lineup_seasons)
    y = rows.y[mask]
    gram = (m_mat.T @ diags(w) @ m_mat).toarray()
    rhs = np.asarray(m_mat.T @ (w * y), dtype=np.float64)
    y_sq = float(np.sum(w * y * y))
    w_sum = float(np.sum(w))

    zero_leaves = np.zeros((player_ids.size, 8), dtype=np.float64)
    o_w = np.zeros(player_ids.size, dtype=np.float64)
    d_w = np.zeros(player_ids.size, dtype=np.float64)
    off_idx = np.searchsorted(player_ids, rows.offense[mask])
    def_idx = np.searchsorted(player_ids, rows.defense[mask])
    for col in range(5):
        np.add.at(o_w, off_idx[:, col], w)
        np.add.at(d_w, def_idx[:, col], w)

    rapm_fit = solve_ebv_rapm_from_gram(
        gram,
        rhs,
        y_sq,
        w_sum,
        player_ids,
        rows.context.shape[1],
        zero_leaves,
        o_w,
        d_w,
        lambda_o=lambda_o,
        lambda_d=lambda_d,
        fixed_scales=(0.0, 0.0),
    )
    return o_w, d_w, rapm_fit.o_arc, rapm_fit.d_arc


def fit_box_regression_prior(
    rows: Rows,
    box_table: BoxDailyTable,
    player_ids: IntArray,
    *,
    h_lineup_seasons: float,
    h_box_seasons: float,
    k_box: float,
    cutoff_ord: int = DEV_END_ORD,
    lambda_o: float = 4000.0,
    lambda_d: float = 4000.0,
    ridge_box: float = 500.0,
) -> dict[str, Any]:
    """Fit matched box-to-RAPM linear prior strictly on game_date < cutoff_ord."""
    o_w, d_w, target_o, target_d = _compute_zero_prior_rapm_target(
        rows,
        player_ids,
        h_lineup_seasons=h_lineup_seasons,
        cutoff_ord=cutoff_ord,
        lambda_o=lambda_o,
        lambda_d=lambda_d,
    )
    return _fit_box_reg_from_target(
        box_table,
        player_ids,
        o_w,
        d_w,
        target_o,
        target_d,
        h_box_seasons=h_box_seasons,
        k_box=k_box,
        cutoff_ord=cutoff_ord,
        lambda_o=lambda_o,
        lambda_d=lambda_d,
        ridge_box=ridge_box,
    )


def predict_box_reg_prior(
    box_model: Mapping[str, Any],
    x_raw: FloatArray,
) -> FloatArray:
    """Map per-100 box features into an (P, 8) leaf array (put in col 0 for O, col 4 for D)."""
    x_mean = np.asarray(box_model["x_mean"], dtype=np.float64)
    x_std = np.asarray(box_model["x_std"], dtype=np.float64)
    w_o = np.asarray(box_model["w_o"], dtype=np.float64)
    w_d = np.asarray(box_model["w_d"], dtype=np.float64)
    z = (x_raw - x_mean) / x_std
    pred_o = w_o[0] + z @ w_o[1:]
    pred_d = w_d[0] + z @ w_d[1:]
    leaves = np.zeros((x_raw.shape[0], 8), dtype=np.float64)
    leaves[:, 0] = pred_o
    leaves[:, 4] = pred_d
    return leaves


@dataclass(frozen=True)
class _DevCheckpoint:
    day_int: int
    gram: FloatArray
    rhs: FloatArray
    o_w: FloatArray
    d_w: FloatArray
    y_sq_sum: float
    w_sum: float
    scored_idx: IntArray


def _precompute_dev_checkpoints(
    rows: Rows,
    player_ids: IntArray,
    *,
    h_lineup: float,
    checkpoint_stride: int = 18,
) -> list[_DevCheckpoint]:
    """Single Gram pass over pre-2023 rows caching chronological dev checkpoints."""
    n_ctx = rows.context.shape[1]
    n_base = 1 + n_ctx + 2 * player_ids.size
    m_all = build_design_matrix(rows.offense, rows.defense, rows.context, player_ids)
    off_idx_all = np.searchsorted(player_ids, rows.offense)
    def_idx_all = np.searchsorted(player_ids, rows.defense)

    unique_days = np.unique(rows.day)
    day_starts = np.searchsorted(rows.day, unique_days, side="left")
    day_ends = np.searchsorted(rows.day, unique_days, side="right")

    gram = np.zeros((n_base, n_base), dtype=np.float64)
    rhs = np.zeros(n_base, dtype=np.float64)
    o_w = np.zeros(player_ids.size, dtype=np.float64)
    d_w = np.zeros(player_ids.size, dtype=np.float64)
    y_sq_sum = 0.0
    w_sum = 0.0
    prev_day = int(unique_days[0])

    checkpoints: list[_DevCheckpoint] = []
    pending_idx: list[IntArray] = []
    ckpt_meta: tuple[int, FloatArray, FloatArray, FloatArray, FloatArray, float, float] | None = (
        None
    )
    last_ckpt_step = -999

    for d_i, (day_val, s_i, e_i) in enumerate(zip(unique_days, day_starts, day_ends, strict=True)):
        day_int = int(day_val)
        if day_int >= DEV_END_ORD:
            break
        if d_i > 0:
            decay = 0.5 ** ((day_int - prev_day) / (h_lineup * SEASON_DAYS))
            gram *= decay
            rhs *= decay
            o_w *= decay
            d_w *= decay
            y_sq_sum *= decay
            w_sum *= decay
            prev_day = day_int

        day_seasons = rows.season[s_i:e_i]
        day_reg = (~rows.playoff[s_i:e_i]) & np.isin(day_seasons, DEV_SCORED_SEASONS)
        if np.any(day_reg):
            if ckpt_meta is None or (d_i - last_ckpt_step) >= checkpoint_stride:
                if ckpt_meta is not None and pending_idx:
                    checkpoints.append(_DevCheckpoint(*ckpt_meta, np.concatenate(pending_idx)))
                    pending_idx = []
                ckpt_meta = (
                    day_int,
                    gram.copy(),
                    rhs.copy(),
                    o_w.copy(),
                    d_w.copy(),
                    y_sq_sum,
                    w_sum,
                )
                last_ckpt_step = d_i
            pending_idx.append(np.flatnonzero(day_reg) + s_i)

        m_day = m_all[s_i:e_i]
        y_day = rows.y[s_i:e_i]
        gram += (m_day.T @ m_day).toarray()
        rhs += np.asarray(m_day.T @ y_day, dtype=np.float64)
        y_sq_sum += float(np.dot(y_day, y_day))
        w_sum += float(e_i - s_i)
        for col in range(5):
            np.add.at(o_w, off_idx_all[s_i:e_i, col], 1.0)
            np.add.at(d_w, def_idx_all[s_i:e_i, col], 1.0)

    if ckpt_meta is not None and pending_idx:
        checkpoints.append(_DevCheckpoint(*ckpt_meta, np.concatenate(pending_idx)))
    return checkpoints


def _score_dev_checkpoints(
    rows: Rows,
    checkpoints: Sequence[_DevCheckpoint],
    ebv_table: EBVDailyTable,
    player_ids: IntArray,
    off_idx_all: IntArray,
    def_idx_all: IntArray,
    *,
    h_box: float,
    k_ebv: float,
    lambda_o: float,
    lambda_d: float,
) -> float:
    n_ctx = rows.context.shape[1]
    sq_err_sum = 0.0
    n_scored = 0
    for ckpt in checkpoints:
        leaves, _, _ = compute_decayed_ebv_leaves(
            ebv_table, player_ids, ckpt.day_int, h_box_seasons=h_box, k_ebv=k_ebv
        )
        fit = solve_ebv_rapm_from_gram(
            ckpt.gram,
            ckpt.rhs,
            ckpt.y_sq_sum,
            ckpt.w_sum,
            player_ids,
            n_ctx,
            leaves,
            ckpt.o_w,
            ckpt.d_w,
            lambda_o=lambda_o,
            lambda_d=lambda_d,
            fixed_scales=None,
        )
        idx = ckpt.scored_idx
        pred = (
            fit.intercept
            + rows.context[idx] @ fit.gamma
            + fit.o_arc[off_idx_all[idx]].sum(axis=1)
            - fit.d_arc[def_idx_all[idx]].sum(axis=1)
        )
        diff = rows.y[idx] - pred
        sq_err_sum += float(np.dot(diff, diff))
        n_scored += int(idx.size)
    return sq_err_sum / max(n_scored, 1)


def select_dev_hyperparams(
    dev_rows: Rows,
    ebv_table: EBVDailyTable,
    box_table: BoxDailyTable,
    player_ids: IntArray,
) -> dict[str, Any]:
    """Select ARC hyperparameters strictly on pre-2023-07-01 chronological dev folds."""
    off_idx_all = np.searchsorted(player_ids, dev_rows.offense)
    def_idx_all = np.searchsorted(player_ids, dev_rows.defense)

    # Stage 1: select (h_lineup, h_box, k_ebv) at baseline lambda=4000 (1 Gram pass per h_lineup)
    stage1_results: list[dict[str, Any]] = []
    best_s1 = (float("inf"), 2.0, 3.0, 1000.0)
    best_ckpts: list[_DevCheckpoint] = []
    for h_lineup in H_LINEUP_GRID:
        ckpts = _precompute_dev_checkpoints(
            dev_rows, player_ids, h_lineup=h_lineup, checkpoint_stride=18
        )
        for h_box in H_BOX_GRID:
            for k_ebv in K_PRIOR_GRID:
                mse = _score_dev_checkpoints(
                    dev_rows,
                    ckpts,
                    ebv_table,
                    player_ids,
                    off_idx_all,
                    def_idx_all,
                    h_box=h_box,
                    k_ebv=k_ebv,
                    lambda_o=4000.0,
                    lambda_d=4000.0,
                )
                stage1_results.append(
                    {
                        "h_lineup": h_lineup,
                        "h_box": h_box,
                        "k_ebv": k_ebv,
                        "mse": round(mse, 6),
                    }
                )
                if mse < best_s1[0]:
                    best_s1 = (mse, h_lineup, h_box, k_ebv)
                    best_ckpts = ckpts

    _, h_lineup_star, h_box_star, k_ebv_star = best_s1

    # Stage 2: select side-specific (lambda_o, lambda_d) reusing best_ckpts
    stage2_results: list[dict[str, Any]] = []
    best_s2 = (float("inf"), 4000.0, 4000.0)
    for lam_o in LAMBDA_GRID:
        for lam_d in LAMBDA_GRID:
            mse = _score_dev_checkpoints(
                dev_rows,
                best_ckpts,
                ebv_table,
                player_ids,
                off_idx_all,
                def_idx_all,
                h_box=h_box_star,
                k_ebv=k_ebv_star,
                lambda_o=lam_o,
                lambda_d=lam_d,
            )
            stage2_results.append({"lambda_o": lam_o, "lambda_d": lam_d, "mse": round(mse, 6)})
            if mse < best_s2[0]:
                best_s2 = (mse, lam_o, lam_d)

    best_mse, lam_o_star, lam_d_star = best_s2

    # Stage 3 (#460 matched ablation): select arc_box_reg's own (h_box, k_box) on the exact same
    # pre-2023 dev checkpoints and (lam_o_star, lam_d_star), with strictly causal pre-season
    # box-regression weights (< 2021-07-01 for 2021 checkpoints, < 2022-07-01 for 2022 checkpoints).
    n_ctx = dev_rows.context.shape[1]
    cut_2021 = date(2021, 7, 1).toordinal()
    cut_2022 = date(2022, 7, 1).toordinal()
    rapm_tgt_2021 = _compute_zero_prior_rapm_target(
        dev_rows,
        player_ids,
        h_lineup_seasons=h_lineup_star,
        cutoff_ord=cut_2021,
        lambda_o=lam_o_star,
        lambda_d=lam_d_star,
    )
    rapm_tgt_2022 = _compute_zero_prior_rapm_target(
        dev_rows,
        player_ids,
        h_lineup_seasons=h_lineup_star,
        cutoff_ord=cut_2022,
        lambda_o=lam_o_star,
        lambda_d=lam_d_star,
    )
    box_stage_results: list[dict[str, Any]] = []
    best_box = (float("inf"), h_box_star, k_ebv_star)
    for h_b in H_BOX_GRID:
        for k_b in K_PRIOR_GRID:
            bm_2021 = _fit_box_reg_from_target(
                box_table,
                player_ids,
                *rapm_tgt_2021,
                h_box_seasons=h_b,
                k_box=k_b,
                cutoff_ord=cut_2021,
                lambda_o=lam_o_star,
                lambda_d=lam_d_star,
                ridge_box=500.0,
            )
            bm_2022 = _fit_box_reg_from_target(
                box_table,
                player_ids,
                *rapm_tgt_2022,
                h_box_seasons=h_b,
                k_box=k_b,
                cutoff_ord=cut_2022,
                lambda_o=lam_o_star,
                lambda_d=lam_d_star,
                ridge_box=500.0,
            )
            sq_err = 0.0
            n_sc = 0
            for ckpt in best_ckpts:
                bm_c = bm_2021 if ckpt.day_int < cut_2022 else bm_2022
                b_rates = compute_decayed_box_rates(
                    box_table, player_ids, ckpt.day_int, h_box_seasons=h_b, k_box=k_b
                )
                b_leaves = predict_box_reg_prior(bm_c, b_rates)
                b_fit = solve_ebv_rapm_from_gram(
                    ckpt.gram,
                    ckpt.rhs,
                    ckpt.y_sq_sum,
                    ckpt.w_sum,
                    player_ids,
                    n_ctx,
                    b_leaves,
                    ckpt.o_w,
                    ckpt.d_w,
                    lambda_o=lam_o_star,
                    lambda_d=lam_d_star,
                    fixed_scales=None,
                )
                idx = ckpt.scored_idx
                pred = (
                    b_fit.intercept
                    + dev_rows.context[idx] @ b_fit.gamma
                    + b_fit.o_arc[off_idx_all[idx]].sum(axis=1)
                    - b_fit.d_arc[def_idx_all[idx]].sum(axis=1)
                )
                diff = dev_rows.y[idx] - pred
                sq_err += float(np.dot(diff, diff))
                n_sc += int(idx.size)
            mse_b = sq_err / max(n_sc, 1)
            box_stage_results.append({"h_box": h_b, "k_box": k_b, "mse": round(mse_b, 6)})
            if mse_b < best_box[0]:
                best_box = (mse_b, h_b, k_b)

    box_best_mse, box_h_box_star, box_k_box_star = best_box

    # Final pre-2023-07-01 parent fit to freeze (s_O*, s_D*, cold_o, cold_d)
    mask = dev_rows.day < DEV_END_ORD
    m_mat = build_design_matrix(
        dev_rows.offense[mask], dev_rows.defense[mask], dev_rows.context[mask], player_ids
    )
    age = (DEV_END_ORD - dev_rows.day[mask]).astype(np.float64) / SEASON_DAYS
    w = np.power(0.5, age / h_lineup_star)
    y = dev_rows.y[mask]
    gram = (m_mat.T @ diags(w) @ m_mat).toarray()
    rhs = np.asarray(m_mat.T @ (w * y), dtype=np.float64)
    y_sq = float(np.sum(w * y * y))
    w_sum = float(np.sum(w))
    o_w = np.zeros(player_ids.size, dtype=np.float64)
    d_w = np.zeros(player_ids.size, dtype=np.float64)
    off_idx = np.searchsorted(player_ids, dev_rows.offense[mask])
    def_idx = np.searchsorted(player_ids, dev_rows.defense[mask])
    for col in range(5):
        np.add.at(o_w, off_idx[:, col], w)
        np.add.at(d_w, def_idx[:, col], w)

    parent_leaves, _, _ = compute_decayed_ebv_leaves(
        ebv_table, player_ids, DEV_END_ORD, h_box_seasons=h_box_star, k_ebv=k_ebv_star
    )
    parent_fit = solve_ebv_rapm_from_gram(
        gram,
        rhs,
        y_sq,
        w_sum,
        player_ids,
        n_ctx,
        parent_leaves,
        o_w,
        d_w,
        lambda_o=lam_o_star,
        lambda_d=lam_d_star,
        fixed_scales=None,
    )

    # Cold-start prior: pre-2023 mean of low-exposure active players (100 <= poss < 1500)
    low_exp = (o_w >= 100.0) & (o_w < 1500.0)
    cold_o = float(parent_fit.o_arc[low_exp].mean()) if np.any(low_exp) else -0.75
    cold_d = float(parent_fit.d_arc[low_exp].mean()) if np.any(low_exp) else -0.25

    box_model = fit_box_regression_prior(
        dev_rows,
        box_table,
        player_ids,
        h_lineup_seasons=h_lineup_star,
        h_box_seasons=box_h_box_star,
        k_box=box_k_box_star,
        lambda_o=lam_o_star,
        lambda_d=lam_d_star,
    )
    parent_box_rates = compute_decayed_box_rates(
        box_table,
        player_ids,
        DEV_END_ORD,
        h_box_seasons=box_h_box_star,
        k_box=box_k_box_star,
    )
    parent_box_leaves = predict_box_reg_prior(box_model, parent_box_rates)
    parent_box_fit = solve_ebv_rapm_from_gram(
        gram,
        rhs,
        y_sq,
        w_sum,
        player_ids,
        n_ctx,
        parent_box_leaves,
        o_w,
        d_w,
        lambda_o=lam_o_star,
        lambda_d=lam_d_star,
        fixed_scales=None,
    )

    # Measure EBV prior level bias on RAPM possession weights before centering (#365 falsification)
    ebv_o_prior = parent_fit.s_o * parent_leaves[:, 0:4].sum(axis=1)
    ebv_d_prior = parent_fit.s_d * parent_leaves[:, 4:8].sum(axis=1)
    ebv_prior_o_bias = float((o_w @ ebv_o_prior) / max(float(o_w.sum()), 1.0))
    ebv_prior_d_bias = float((d_w @ ebv_d_prior) / max(float(d_w.sum()), 1.0))
    ebv_prior_net_bias = 5.0 * (ebv_prior_o_bias - ebv_prior_d_bias)
    if abs(ebv_prior_net_bias) >= 0.5:
        raise ValueError(
            f"EBV prior net bias {ebv_prior_net_bias:.4f} pts/100 exceeds 0.5 threshold"
        )

    return {
        "contract": CONTRACT,
        "dev_end": "2023-07-01",
        "activity_window_days": ACTIVITY_WINDOW_DAYS,
        "h_lineup_seasons": h_lineup_star,
        "h_box_seasons": h_box_star,
        "k_ebv": k_ebv_star,
        "lambda_o": lam_o_star,
        "lambda_d": lam_d_star,
        "best_dev_mse": round(best_mse, 6),
        "frozen_s_o": parent_fit.s_o,
        "frozen_s_d": parent_fit.s_d,
        "box_reg_h_box_seasons": box_h_box_star,
        "box_reg_k_box": box_k_box_star,
        "box_reg_best_dev_mse": round(box_best_mse, 6),
        "box_reg_frozen_s_o": parent_box_fit.s_o,
        "box_reg_frozen_s_d": parent_box_fit.s_d,
        "parent_raw_o_mean": parent_fit.raw_o_mean,
        "parent_raw_d_mean": parent_fit.raw_d_mean,
        "ebv_prior_o_bias_100": ebv_prior_o_bias,
        "ebv_prior_d_bias_100": ebv_prior_d_bias,
        "pre_centering_net_bias_100": ebv_prior_net_bias,
        "pre_centering_bias_gate_passed": abs(ebv_prior_net_bias) < 0.5,
        "cold_o": cold_o,
        "cold_d": cold_d,
        "box_reg_model": box_model,
        "stage1_grid": stage1_results,
        "stage2_grid": stage2_results,
        "box_reg_stage_grid": box_stage_results,
    }


def _write_asof_partition(
    part_dir: Path,
    rating_rows: list[tuple[Any, ...]],
    head_rows: list[tuple[Any, ...]],
) -> tuple[str, str]:
    part_dir.mkdir(parents=True, exist_ok=True)
    r_path = part_dir / "ratings.parquet"
    h_path = part_dir / "heads.parquet"

    with duckdb.connect() as con:
        if rating_rows:
            with TemporaryDirectory(prefix="arc-csv-") as tmp:
                csv_path = Path(tmp) / "ratings.csv"
                lines = [
                    "as_of_date,player_id,o_impact,d_impact,total_impact,arc,uncertainty_std,"
                    "o_shot_selection,o_shot_conversion,o_poss_generation,o_poss_retention,"
                    "o_rapm_residual,d_shot_selection,d_shot_conversion,d_poss_generation,"
                    "d_poss_retention,d_rapm_residual"
                ]
                for row in rating_rows:
                    lines.append(
                        f"{row[0].isoformat()},{row[1]}," + ",".join(f"{x:.12g}" for x in row[2:])
                    )
                csv_path.write_text("\n".join(lines) + "\n")
                con.execute(
                    f"""
                    COPY (
                        SELECT CAST(as_of_date AS DATE) AS as_of_date,
                               CAST(player_id AS BIGINT) AS player_id,
                               CAST(o_impact AS DOUBLE) AS o_impact,
                               CAST(d_impact AS DOUBLE) AS d_impact,
                               CAST(total_impact AS DOUBLE) AS total_impact,
                               CAST(arc AS DOUBLE) AS arc,
                               CAST(uncertainty_std AS DOUBLE) AS uncertainty_std,
                               CAST(o_shot_selection AS DOUBLE) AS o_shot_selection,
                               CAST(o_shot_conversion AS DOUBLE) AS o_shot_conversion,
                               CAST(o_poss_generation AS DOUBLE) AS o_poss_generation,
                               CAST(o_poss_retention AS DOUBLE) AS o_poss_retention,
                               CAST(o_rapm_residual AS DOUBLE) AS o_rapm_residual,
                               CAST(d_shot_selection AS DOUBLE) AS d_shot_selection,
                               CAST(d_shot_conversion AS DOUBLE) AS d_shot_conversion,
                               CAST(d_poss_generation AS DOUBLE) AS d_poss_generation,
                               CAST(d_poss_retention AS DOUBLE) AS d_poss_retention,
                               CAST(d_rapm_residual AS DOUBLE) AS d_rapm_residual
                        FROM read_csv('{csv_path}', header=true)
                    ) TO '{r_path}' (FORMAT PARQUET, COMPRESSION ZSTD)
                    """
                )
        else:
            con.execute(
                f"""
                COPY (
                    SELECT CAST(NULL AS DATE) AS as_of_date,
                           CAST(NULL AS BIGINT) AS player_id,
                           CAST(NULL AS DOUBLE) AS o_impact,
                           CAST(NULL AS DOUBLE) AS d_impact,
                           CAST(NULL AS DOUBLE) AS total_impact,
                           CAST(NULL AS DOUBLE) AS arc,
                           CAST(NULL AS DOUBLE) AS uncertainty_std,
                           CAST(NULL AS DOUBLE) AS o_shot_selection,
                           CAST(NULL AS DOUBLE) AS o_shot_conversion,
                           CAST(NULL AS DOUBLE) AS o_poss_generation,
                           CAST(NULL AS DOUBLE) AS o_poss_retention,
                           CAST(NULL AS DOUBLE) AS o_rapm_residual,
                           CAST(NULL AS DOUBLE) AS d_shot_selection,
                           CAST(NULL AS DOUBLE) AS d_shot_conversion,
                           CAST(NULL AS DOUBLE) AS d_poss_generation,
                           CAST(NULL AS DOUBLE) AS d_poss_retention,
                           CAST(NULL AS DOUBLE) AS d_rapm_residual
                    WHERE false
                ) TO '{r_path}' (FORMAT PARQUET, COMPRESSION ZSTD)
                """
            )

        con.execute(
            """
            CREATE TABLE heads (
                as_of_date DATE,
                level DOUBLE,
                gamma DOUBLE[],
                cold_o DOUBLE,
                cold_d DOUBLE,
                s_o DOUBLE,
                s_d DOUBLE
            )
            """
        )
        if head_rows:
            con.executemany("INSERT INTO heads VALUES (?, ?, ?, ?, ?, ?, ?)", head_rows)
        con.execute(f"COPY heads TO '{h_path}' (FORMAT PARQUET, COMPRESSION ZSTD)")
    return _sha256_file(r_path), _sha256_file(h_path)


def _write_descriptive_season(path: Path, season: int, fit: ARCFit) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = [
        (
            season,
            int(fit.player_ids[i]),
            float(fit.o_arc[i]),
            float(fit.d_arc[i]),
            float(fit.o_arc[i] + fit.d_arc[i]),
            float(fit.uncertainty_std[i]),
            float(fit.o_shot_selection[i]),
            float(fit.o_shot_conversion[i]),
            float(fit.o_poss_generation[i]),
            float(fit.o_poss_retention[i]),
            float(fit.o_rapm_residual[i]),
            float(fit.d_shot_selection[i]),
            float(fit.d_shot_conversion[i]),
            float(fit.d_poss_generation[i]),
            float(fit.d_poss_retention[i]),
            float(fit.d_rapm_residual[i]),
        )
        for i in range(fit.player_ids.size)
    ]
    with duckdb.connect() as con:
        con.execute(
            """
            CREATE TABLE desc_arc (
                season INTEGER,
                player_id BIGINT,
                o_arc DOUBLE,
                d_arc DOUBLE,
                arc DOUBLE,
                uncertainty_std DOUBLE,
                o_shot_selection DOUBLE,
                o_shot_conversion DOUBLE,
                o_poss_generation DOUBLE,
                o_poss_retention DOUBLE,
                o_rapm_residual DOUBLE,
                d_shot_selection DOUBLE,
                d_shot_conversion DOUBLE,
                d_poss_generation DOUBLE,
                d_poss_retention DOUBLE,
                d_rapm_residual DOUBLE
            )
            """
        )
        if rows:
            con.executemany(
                "INSERT INTO desc_arc VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                rows,
            )
        con.execute(f"COPY desc_arc TO '{path}' (FORMAT PARQUET, COMPRESSION ZSTD)")
    return _sha256_file(path)


def load_arc_daily_ratings(
    arc_dir: Path,
    arm: str,
    seasons: Sequence[int],
    config_hash: str,
    *,
    model_id: str | None = None,
) -> DailyRatings:
    """Load materialized daily as-of ARC Parquet outputs into M11's canonical DailyRatings."""
    records: list[tuple[int, date, int, float, float, float]] = []
    heads: dict[tuple[int, date], tuple[float, list[float], float, float]] = {}
    with duckdb.connect() as con:
        for s in seasons:
            pdir = arc_dir / "asof" / arm / str(s)
            for asof_d, lvl, gam, co, cd in con.execute(
                f"SELECT as_of_date, level, gamma, cold_o, cold_d FROM read_parquet('{pdir}/heads.parquet')"
            ).fetchall():
                heads[(s, asof_d)] = (float(lvl), [float(x) for x in gam], float(co), float(cd))
            for asof_d, pid, o_imp, d_imp, unc in con.execute(
                f"""
                SELECT as_of_date, player_id, o_impact, d_impact, uncertainty_std
                FROM read_parquet('{pdir}/ratings.parquet')
                """
            ).fetchall():
                records.append((s, asof_d, int(pid), float(o_imp), float(d_imp), float(unc)))
    return from_records(model_id or arm, config_hash, records, heads)


def build_arc(
    data_root: Path,
    action_ev_dir: Path,
    out_dir: Path,
) -> dict[str, Any]:
    """Run pre-2023 dev selection, build descriptive ARC, and build strict daily as-of ARC arms."""
    t0 = time.perf_counter()
    start_code_hashes = arc_loki_code_hashes()
    start_git_head = git_head_sha()
    out_dir.mkdir(parents=True, exist_ok=True)

    with TemporaryDirectory(prefix="arc-rows-") as dev_tmp:
        dev_rows = load_rows(data_root / "processed", DEV_HISTORY_SEASONS, Path(dev_tmp))
        dev_pids = np.unique(np.concatenate([dev_rows.offense.ravel(), dev_rows.defense.ravel()]))
        ebv_dev_table = load_ebv_daily_table(
            action_ev_dir / "player_game_ebv_asof", DEV_HISTORY_SEASONS
        )
        box_dev_table = load_box_daily_table(data_root, DEV_HISTORY_SEASONS)
        dev_cfg = select_dev_hyperparams(dev_rows, ebv_dev_table, box_dev_table, dev_pids)

    dev_path = out_dir / "dev_selection.json"
    dev_path.write_text(json.dumps(dev_cfg, indent=2) + "\n")

    h_lineup = float(dev_cfg["h_lineup_seasons"])
    h_box = float(dev_cfg["h_box_seasons"])
    k_ebv = float(dev_cfg["k_ebv"])
    lam_o = float(dev_cfg["lambda_o"])
    lam_d = float(dev_cfg["lambda_d"])
    s_o_star = float(dev_cfg["frozen_s_o"])
    s_d_star = float(dev_cfg["frozen_s_d"])
    box_h_box = float(dev_cfg["box_reg_h_box_seasons"])
    box_k_box = float(dev_cfg["box_reg_k_box"])
    box_s_o_star = float(dev_cfg["box_reg_frozen_s_o"])
    box_s_d_star = float(dev_cfg["box_reg_frozen_s_d"])
    cold_o = float(dev_cfg["cold_o"])
    cold_d = float(dev_cfg["cold_d"])
    box_model = dev_cfg["box_reg_model"]

    artifacts: dict[str, str] = {"dev_selection.json": _sha256_file(dev_path)}

    # Load full 2018-2025 rows inside an active TemporaryDirectory
    with TemporaryDirectory(prefix="arc-all-") as all_tmp:
        all_rows = load_rows(data_root / "processed", ALL_RAPM_SEASONS, Path(all_tmp))
        return _materialize_arc(
            all_rows=all_rows,
            data_root=data_root,
            action_ev_dir=action_ev_dir,
            out_dir=out_dir,
            dev_cfg=dev_cfg,
            h_lineup=h_lineup,
            h_box=h_box,
            k_ebv=k_ebv,
            lam_o=lam_o,
            lam_d=lam_d,
            s_o_star=s_o_star,
            s_d_star=s_d_star,
            box_h_box=box_h_box,
            box_k_box=box_k_box,
            box_s_o_star=box_s_o_star,
            box_s_d_star=box_s_d_star,
            cold_o=cold_o,
            cold_d=cold_d,
            box_model=box_model,
            artifacts=artifacts,
            t0=t0,
            start_code_hashes=start_code_hashes,
            start_git_head=start_git_head,
        )


def _materialize_arc(
    *,
    all_rows: Rows,
    data_root: Path,
    action_ev_dir: Path,
    out_dir: Path,
    dev_cfg: Mapping[str, Any],
    h_lineup: float,
    h_box: float,
    k_ebv: float,
    lam_o: float,
    lam_d: float,
    s_o_star: float,
    s_d_star: float,
    box_h_box: float,
    box_k_box: float,
    box_s_o_star: float,
    box_s_d_star: float,
    cold_o: float,
    cold_d: float,
    box_model: Mapping[str, Any],
    artifacts: dict[str, str],
    t0: float,
    start_code_hashes: Mapping[str, str],
    start_git_head: str,
) -> dict[str, Any]:
    all_pids = np.unique(np.concatenate([all_rows.offense.ravel(), all_rows.defense.ravel()]))
    ebv_asof_table = load_ebv_daily_table(action_ev_dir / "player_game_ebv_asof", ALL_RAPM_SEASONS)
    ebv_desc_table = load_ebv_daily_table(action_ev_dir / "player_game_ebv_desc", ALL_RAPM_SEASONS)
    box_all_table = load_box_daily_table(data_root, ALL_RAPM_SEASONS)

    # 1. Descriptive single-season ARC (2018-2025)
    max_additivity_err = 0.0
    for s in ALL_RAPM_SEASONS:
        smask = all_rows.season == s
        s_pids = np.unique(
            np.concatenate([all_rows.offense[smask].ravel(), all_rows.defense[smask].ravel()])
        )
        m_s = build_design_matrix(
            all_rows.offense[smask], all_rows.defense[smask], all_rows.context[smask], s_pids
        )
        y_s = all_rows.y[smask]
        gram_s = (m_s.T @ m_s).toarray()
        rhs_s = np.asarray(m_s.T @ y_s, dtype=np.float64)
        y_sq_s = float(np.dot(y_s, y_s))
        w_sum_s = float(y_s.size)

        o_w_s = np.zeros(s_pids.size, dtype=np.float64)
        d_w_s = np.zeros(s_pids.size, dtype=np.float64)
        off_i = np.searchsorted(s_pids, all_rows.offense[smask])
        def_i = np.searchsorted(s_pids, all_rows.defense[smask])
        for col in range(5):
            np.add.at(o_w_s, off_i[:, col], 1.0)
            np.add.at(d_w_s, def_i[:, col], 1.0)

        # Single-season descriptive EBV (no cross-season decay)
        s_end_ord = int(all_rows.day[smask].max()) + 1
        s_start_ord = int(all_rows.day[smask].min())
        in_s = (ebv_desc_table.day >= s_start_ord) & (ebv_desc_table.day < s_end_ord)
        s_table = EBVDailyTable(
            day=ebv_desc_table.day[in_s],
            player_id=ebv_desc_table.player_id[in_s],
            o_poss=ebv_desc_table.o_poss[in_s],
            d_poss=ebv_desc_table.d_poss[in_s],
            leaves=ebv_desc_table.leaves[in_s],
        )
        s_leaves, _, _ = compute_decayed_ebv_leaves(
            s_table, s_pids, s_end_ord, h_box_seasons=1000.0, k_ebv=k_ebv
        )
        fit_s = solve_ebv_rapm_from_gram(
            gram_s,
            rhs_s,
            y_sq_s,
            w_sum_s,
            s_pids,
            all_rows.context.shape[1],
            s_leaves,
            o_w_s,
            d_w_s,
            lambda_o=lam_o,
            lambda_d=lam_d,
            fixed_scales=None,
        )
        max_additivity_err = max(max_additivity_err, fit_s.check_additivity())
        dp = out_dir / "descriptive" / f"{s}.parquet"
        artifacts[f"descriptive/{s}.parquet"] = _write_descriptive_season(dp, s, fit_s)

    # 2. Strict daily as-of replay across 2021-2025 for 3 arms: arc, arc_unit_scale, arc_box_reg
    n_ctx = all_rows.context.shape[1]
    n_base = 1 + n_ctx + 2 * all_pids.size
    m_all = build_design_matrix(all_rows.offense, all_rows.defense, all_rows.context, all_pids)
    off_idx_all = np.searchsorted(all_pids, all_rows.offense)
    def_idx_all = np.searchsorted(all_pids, all_rows.defense)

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

    arms = ("arc", "arc_unit_scale", "arc_box_reg")
    part_ratings: dict[tuple[str, int], list[tuple[Any, ...]]] = {
        (arm, s): [] for arm in arms for s in ASOF_OUTPUT_SEASONS
    }
    part_heads: dict[tuple[str, int], list[tuple[Any, ...]]] = {
        (arm, s): [] for arm in arms for s in ASOF_OUTPUT_SEASONS
    }

    # Fit strictly causal pre-season parents for 2021 (< 2021-07-01) and 2022 (< 2022-07-01);
    # 2023-2025 use the frozen < 2023-07-01 parent per ADR-0060.
    season_parents: dict[
        int, tuple[float, float, float, float, Mapping[str, Any], float, float]
    ] = {}
    for s_pre in (2021, 2022):
        pre_cut = date(s_pre, 7, 1).toordinal()
        pre_mask = all_rows.day < pre_cut
        m_pre = build_design_matrix(
            all_rows.offense[pre_mask],
            all_rows.defense[pre_mask],
            all_rows.context[pre_mask],
            all_pids,
        )
        age_pre = (pre_cut - all_rows.day[pre_mask]).astype(np.float64) / SEASON_DAYS
        w_pre = np.power(0.5, age_pre / h_lineup)
        y_pre = all_rows.y[pre_mask]
        g_pre = (m_pre.T @ diags(w_pre) @ m_pre).toarray()
        r_pre = np.asarray(m_pre.T @ (w_pre * y_pre), dtype=np.float64)
        ow_pre = np.zeros(all_pids.size, dtype=np.float64)
        dw_pre = np.zeros(all_pids.size, dtype=np.float64)
        oi_pre = np.searchsorted(all_pids, all_rows.offense[pre_mask])
        di_pre = np.searchsorted(all_pids, all_rows.defense[pre_mask])
        for col in range(5):
            np.add.at(ow_pre, oi_pre[:, col], w_pre)
            np.add.at(dw_pre, di_pre[:, col], w_pre)
        l_pre, _, _ = compute_decayed_ebv_leaves(
            ebv_asof_table, all_pids, pre_cut, h_box_seasons=h_box, k_ebv=k_ebv
        )
        f_pre = solve_ebv_rapm_from_gram(
            g_pre,
            r_pre,
            float(np.sum(w_pre * y_pre * y_pre)),
            float(np.sum(w_pre)),
            all_pids,
            n_ctx,
            l_pre,
            ow_pre,
            dw_pre,
            lambda_o=lam_o,
            lambda_d=lam_d,
            fixed_scales=None,
        )
        low_pre = (ow_pre >= 100.0) & (ow_pre < 1500.0)
        co_pre = float(f_pre.o_arc[low_pre].mean()) if np.any(low_pre) else -0.75
        cd_pre = float(f_pre.d_arc[low_pre].mean()) if np.any(low_pre) else -0.25
        bm_pre = fit_box_regression_prior(
            all_rows,
            box_all_table,
            all_pids,
            h_lineup_seasons=h_lineup,
            h_box_seasons=box_h_box,
            k_box=box_k_box,
            cutoff_ord=pre_cut,
            lambda_o=lam_o,
            lambda_d=lam_d,
        )
        b_rates_pre = compute_decayed_box_rates(
            box_all_table, all_pids, pre_cut, h_box_seasons=box_h_box, k_box=box_k_box
        )
        b_leaves_pre = predict_box_reg_prior(bm_pre, b_rates_pre)
        fb_pre = solve_ebv_rapm_from_gram(
            g_pre,
            r_pre,
            float(np.sum(w_pre * y_pre * y_pre)),
            float(np.sum(w_pre)),
            all_pids,
            n_ctx,
            b_leaves_pre,
            ow_pre,
            dw_pre,
            lambda_o=lam_o,
            lambda_d=lam_d,
            fixed_scales=None,
        )
        season_parents[s_pre] = (
            f_pre.s_o,
            f_pre.s_d,
            co_pre,
            cd_pre,
            bm_pre,
            fb_pre.s_o,
            fb_pre.s_d,
        )
    for s_eval in (2023, 2024, 2025):
        season_parents[s_eval] = (
            s_o_star,
            s_d_star,
            cold_o,
            cold_d,
            box_model,
            box_s_o_star,
            box_s_d_star,
        )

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
            # Active players with prior history strictly < asof_date within ACTIVITY_WINDOW_DAYS
            ebv_leaves, ebv_o_w, ebv_d_w = compute_decayed_ebv_leaves(
                ebv_asof_table, all_pids, day_int, h_box_seasons=h_box, k_ebv=k_ebv
            )
            box_rates = compute_decayed_box_rates(
                box_all_table, all_pids, day_int, h_box_seasons=box_h_box, k_box=box_k_box
            )
            has_hist = (o_w > 0.0) | (d_w > 0.0) | (ebv_o_w > 0.0) | (ebv_d_w > 0.0)
            active_mask = active_player_mask(last_played_day, day_int, has_hist)
            active_idx = np.flatnonzero(active_mask)

            # Factorize (gram + diag_pen) ONCE per day and reuse across all arms
            diag_pen = np.zeros(n_base, dtype=np.float64)
            diag_pen[0] = 1e-8
            if n_ctx > 0:
                diag_pen[1 : 1 + n_ctx] = 1e-6
            diag_pen[1 + n_ctx : 1 + n_ctx + all_pids.size] = lam_o
            diag_pen[1 + n_ctx + all_pids.size :] = lam_d
            h_day = gram.copy()
            h_day[np.arange(n_base), np.arange(n_base)] += diag_pen
            day_chol = np.asarray(np.linalg.cholesky(h_day), dtype=np.float64)

            for s_out in out_seasons_today:
                p_so, p_sd, p_co, p_cd, p_box_model, p_box_so, p_box_sd = season_parents[s_out]
                box_leaves = predict_box_reg_prior(p_box_model, box_rates)
                arm_configs: list[tuple[str, FloatArray, tuple[float, float]]] = [
                    ("arc", ebv_leaves, (p_so, p_sd)),
                    ("arc_unit_scale", ebv_leaves, (1.0, 1.0)),
                    ("arc_box_reg", box_leaves, (p_box_so, p_box_sd)),
                ]
                for arm_name, leaves_mat, scales in arm_configs:
                    fit_d = solve_ebv_rapm_from_gram(
                        gram,
                        rhs,
                        y_sq_sum,
                        w_sum,
                        all_pids,
                        n_ctx,
                        leaves_mat,
                        o_w,
                        d_w,
                        lambda_o=lam_o,
                        lambda_d=lam_d,
                        fixed_scales=scales,
                        precomputed_chol=day_chol,
                    )
                    max_additivity_err = max(max_additivity_err, fit_d.check_additivity())
                    head_row = (
                        asof_date,
                        float(fit_d.intercept),
                        [float(x) for x in fit_d.gamma],
                        p_co,
                        p_cd,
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
                        for k in active_idx
                    ]
                    part_heads[(arm_name, s_out)].append(head_row)
                    part_ratings[(arm_name, s_out)].extend(r_rows)

        # Accumulate today's games strictly AFTER emitting today's pre-game snapshot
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

    for arm in arms:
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
            "ARC source files or git HEAD changed during build; rerun from a dedicated worktree."
        )
    elapsed = time.perf_counter() - t0
    peak_mb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1024 * 1024)
    action_ev_manifest = action_ev_dir / "manifest.json"
    manifest: dict[str, Any] = {
        "contract": CONTRACT,
        "git_head": start_git_head,
        "code_sha256": dict(start_code_hashes),
        "arms": list(arms),
        "asof_seasons": list(ASOF_OUTPUT_SEASONS),
        "dev_diagnostic_seasons": [2021, 2022],
        "eval_seasons": [2023, 2024, 2025],
        "descriptive_seasons": list(ALL_RAPM_SEASONS),
        "action_ev_manifest_sha256": (
            _sha256_file(action_ev_manifest) if action_ev_manifest.exists() else None
        ),
        "config_sha256": artifacts["dev_selection.json"],
        "max_additivity_err": max_additivity_err,
        "elapsed_seconds": round(elapsed, 2),
        "peak_rss_mib": round(peak_mb, 1),
        "dev_selection_summary": {
            "activity_window_days": ACTIVITY_WINDOW_DAYS,
            "h_lineup_seasons": h_lineup,
            "h_box_seasons": h_box,
            "k_ebv": k_ebv,
            "lambda_o": lam_o,
            "lambda_d": lam_d,
            "frozen_s_o": s_o_star,
            "frozen_s_d": s_d_star,
            "box_reg_h_box_seasons": box_h_box,
            "box_reg_k_box": box_k_box,
            "box_reg_frozen_s_o": box_s_o_star,
            "box_reg_frozen_s_d": box_s_d_star,
            "pre_centering_net_bias_100": dev_cfg["pre_centering_net_bias_100"],
            "pre_centering_bias_gate_passed": dev_cfg["pre_centering_bias_gate_passed"],
            "best_dev_mse": dev_cfg["best_dev_mse"],
            "box_reg_best_dev_mse": dev_cfg["box_reg_best_dev_mse"],
            "cold_o": cold_o,
            "cold_d": cold_d,
        },
        "artifacts": artifacts,
    }
    m_path = out_dir / "manifest.json"
    m_path.write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build ARC (EBV-RAPM) ratings (#365).")
    parser.add_argument("data_root", type=Path)
    parser.add_argument("action_ev_dir", type=Path)
    parser.add_argument("out_dir", type=Path)
    args = parser.parse_args(argv)
    manifest = build_arc(args.data_root, args.action_ev_dir, args.out_dir)
    print(json.dumps({k: v for k, v in manifest.items() if k != "artifacts"}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
