"""Incremental daily single-stage joint piRAPM solver for PRISM (#1067).

Combines:
- VORP.app's single-stage joint estimation of feature prior weights (b_off, b_def) and
  player random effects (u_off, u_def) directly on multi-season possessions (no noisy
  intermediate two-stage RAPM labels).
- EPM v4's daily incremental normal equations, exponential time decay (default 900-day
  half-life selected on 2021-24 DEV), scale-invariant possession-share penalties, and
  asymmetric targets (raw points for offense, luck-adjusted points for defense) solved
  simultaneously via a single Cholesky factorization.
- Linear interpretability: ``off = off_prior + off_rapm`` and ``off_prior = off_skills +
  off_enrich + off_rookie - off_center`` (and identically for defense).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd  # type: ignore[import-untyped]
from scipy import sparse  # type: ignore[import-untyped]
from scipy.linalg import cho_factor, cho_solve  # type: ignore[import-untyped]

from .config import PrismConfig, require_admissible_season
from .features import CausalFeatureTable


@dataclass
class PrismDailyResult:
    """Output of a daily PRISM run: daily player ratings, OOS possession metrics, and final weights."""

    ratings: pd.DataFrame
    possession_metrics: dict[str, dict[str, float]]
    final_feature_weights: pd.DataFrame


def _sparse_indicators(codes: np.ndarray, width: int) -> sparse.csr_matrix:
    """Build CSR indicator matrix where row i has 1.0 at each non-negative column in codes[i]."""
    n, k = codes.shape
    flat = codes.ravel()
    valid = flat >= 0
    rows = np.repeat(np.arange(n, dtype=np.int32), k)[valid]
    cols = flat[valid].astype(np.int32)
    data = np.ones(len(cols), dtype=np.float64)
    return sparse.csr_matrix((data, (rows, cols)), shape=(n, width))


def _load_season_panel(panels_dir: Path, season_end: int) -> dict[str, np.ndarray]:
    """Load one season's possession panel (season_end=2025 -> 2024.npz)."""
    path = panels_dir / f"{season_end - 1}.npz"
    with np.load(path) as z:
        return {k: z[k] for k in z.files}


def _build_team_vocab(panels_dir: Path, first_season: int, max_season: int) -> dict[int, int]:
    """Collect sorted unique team IDs across admissible seasons for team HCA random effects."""
    teams: set[int] = set()
    for s in range(first_season, max_season + 1):
        p = panels_dir / f"{s - 1}.npz"
        if p.exists():
            with np.load(p) as z:
                teams.update(int(t) for t in np.unique(z["ot"]) if t > 0)
                teams.update(int(t) for t in np.unique(z["dt"]) if t > 0)
    return {t: i for i, t in enumerate(sorted(teams))}


def _season_players(panels_dir: Path, first_season: int, max_season: int) -> dict[int, np.ndarray]:
    """Unique player IDs appearing in each season's possession panel."""
    out: dict[int, np.ndarray] = {}
    for s in range(first_season, max_season + 1):
        p = panels_dir / f"{s - 1}.npz"
        if p.exists():
            with np.load(p) as z:
                pids = np.unique(np.concatenate([z["off"].ravel(), z["defn"].ravel()]))
                out[s] = pids[pids > 0].astype(np.int64)
        else:
            out[s] = np.empty(0, dtype=np.int64)
    return out


def solve_daily_prism(
    panels_dir: Path,
    features: CausalFeatureTable,
    cfg: PrismConfig,
    *,
    emit_seasons: tuple[int, ...] | range | None = None,
    solve_stride_days: int = 1,
    compute_oos_poss_mse: bool = True,
) -> PrismDailyResult:
    """Stream possessions from ``first_season_end`` to ``max_season_end`` and emit pre-game ratings.

    On every game day ``d``:
    1. Decay running normal equations by ``2^(-(d - prev_d) / half_life_days)``.
    2. BEFORE accumulating day ``d``'s possessions (strictly causal):
       - If ``season_end`` is in ``emit_seasons`` and ``d`` is a solve day, solve the joint
         system with one Cholesky factorization for both raw and luck-adjusted targets.
       - Score day ``d``'s possessions out-of-sample (optional) using the pre-game solution.
       - Emit pre-game player ratings + decomposition for day ``d``.
    3. Accumulate day ``d``'s possessions into the running normal equations.
    """
    require_admissible_season(cfg.max_season_end, phase=cfg.phase)
    if emit_seasons is None:
        emit_set = set(range(cfg.first_season_end, cfg.max_season_end + 1))
    else:
        for s in emit_seasons:
            require_admissible_season(s, phase=cfg.phase, max_season_end=cfg.max_season_end)
        emit_set = set(emit_seasons)

    n_seasons_total = cfg.max_season_end - cfg.first_season_end + 1
    team_vocab = _build_team_vocab(panels_dir, cfg.first_season_end, cfg.max_season_end)
    n_teams = len(team_vocab) if cfg.use_team_hca else 0
    # 1 global intercept + n_seasons_total regularized season offsets + scalar ctx + team HCA
    n_ctx_scalar = 1 + (2 if cfg.use_playoffs_ctx else 0) + (1 if cfg.use_margin_ctx else 0)
    n_fixed = 1 + n_seasons_total + n_ctx_scalar + n_teams

    p_feat = features.n_features
    nz = 2 * p_feat
    grp = features.group_id

    # Precompute per-feature penalty shares (offense & defense)
    b_off_share = np.where(
        grp == 0,
        cfg.pull_b_skills_off_share,
        np.where(grp == 1, cfg.pull_b_enrich_off_share, cfg.pull_b_rookie_off_share),
    )
    b_def_share = np.where(
        grp == 0,
        cfg.pull_b_skills_def_share,
        np.where(grp == 1, cfg.pull_b_enrich_def_share, cfg.pull_b_rookie_def_share),
    )
    b_share = np.concatenate([b_off_share, b_def_share])

    season_pids = _season_players(panels_dir, cfg.first_season_end, cfg.max_season_end)

    # Running state
    active_pids = np.empty(0, dtype=np.int64)
    pid_to_col: dict[int, int] = {}
    g_uu = np.zeros((n_fixed, n_fixed), dtype=np.float64)
    g_uz = np.zeros((n_fixed, nz), dtype=np.float64)
    g_zz = np.zeros((nz, nz), dtype=np.float64)
    rhs_u = np.zeros((n_fixed, 2), dtype=np.float64)
    rhs_z = np.zeros((nz, 2), dtype=np.float64)
    player_poss = np.zeros(0, dtype=np.float64)
    total_poss = 0.0
    prev_day: int | None = None

    # Cached last solution for stride > 1
    last_solve_day: int | None = None
    cached_beta_raw: np.ndarray | None = None
    cached_beta_luck: np.ndarray | None = None

    rating_chunks: list[pd.DataFrame] = []
    oos_accum: dict[
        int, list[float]
    ] = {}  # season -> [w_sum, sq_raw, sq_luck, sq_raw_base, sq_luck_base]

    # Map team IDs via vectorized lookup array
    max_tid = max(team_vocab.keys(), default=0)
    team_lut = np.full(max_tid + 1, -1, dtype=np.int32)
    for tid, idx in team_vocab.items():
        team_lut[tid] = idx

    inv_half = 1.0 / cfg.half_life_days

    for s in range(cfg.first_season_end, cfg.max_season_end + 1):
        # Compact active player universe at season boundary to rolling window [s - W + 1, s]
        win_start = max(cfg.first_season_end, s - cfg.active_window_seasons + 1)
        new_pids = np.unique(
            np.concatenate([season_pids[y] for y in range(win_start, s + 1) if len(season_pids[y])])
        )
        k_old = len(active_pids)
        k_new = len(new_pids)
        new_pid_to_col = {int(p): i for i, p in enumerate(new_pids.tolist())}

        # Migrate running normal equations to new active player ordering
        n_new_u = n_fixed + 2 * k_new
        new_g_uu = np.zeros((n_new_u, n_new_u), dtype=np.float64)
        new_g_uz = np.zeros((n_new_u, nz), dtype=np.float64)
        new_rhs_u = np.zeros((n_new_u, 2), dtype=np.float64)
        new_p_poss = np.zeros(k_new, dtype=np.float64)

        # Copy fixed block
        new_g_uu[:n_fixed, :n_fixed] = g_uu[:n_fixed, :n_fixed]
        new_g_uz[:n_fixed, :] = g_uz[:n_fixed, :]
        new_rhs_u[:n_fixed, :] = rhs_u[:n_fixed, :]

        if k_old > 0:
            keep_old: list[int] = []
            keep_new: list[int] = []
            for oi, p in enumerate(active_pids.tolist()):
                ni = new_pid_to_col.get(p)
                if ni is not None:
                    keep_old.append(oi)
                    keep_new.append(ni)
            if keep_old:
                ko = np.array(keep_old, dtype=np.int64)
                kn = np.array(keep_new, dtype=np.int64)
                old_idx = np.concatenate([n_fixed + ko, n_fixed + k_old + ko])
                new_idx = np.concatenate([n_fixed + kn, n_fixed + k_new + kn])
                # Fixed <-> players
                new_g_uu[:n_fixed, new_idx] = g_uu[:n_fixed, old_idx]
                new_g_uu[new_idx, :n_fixed] = g_uu[old_idx, :n_fixed]
                # Players <-> players
                new_g_uu[np.ix_(new_idx, new_idx)] = g_uu[np.ix_(old_idx, old_idx)]
                # Players <-> Z and RHS
                new_g_uz[new_idx, :] = g_uz[old_idx, :]
                new_rhs_u[new_idx, :] = rhs_u[old_idx, :]
                new_p_poss[kn] = player_poss[ko]

        active_pids = new_pids
        pid_to_col = new_pid_to_col
        g_uu = new_g_uu
        g_uz = new_g_uz
        rhs_u = new_rhs_u
        player_poss = new_p_poss
        k = k_new
        cached_beta_raw = None
        cached_beta_luck = None
        last_solve_day = None

        # Apply optional extra summer fade at season boundary
        if prev_day is not None and cfg.summer_fade_days > 0.0:
            s_fade = float(np.exp2(-cfg.summer_fade_days * inv_half))
            g_uu *= s_fade
            g_uz *= s_fade
            g_zz *= s_fade
            rhs_u *= s_fade
            rhs_z *= s_fade
            player_poss *= s_fade
            total_poss *= s_fade

        # Load this season's possession panel
        panel = _load_season_panel(panels_dir, s)
        p_idx = panel["idx"]
        days = panel["day"][p_idx]
        w_all = panel["ft"].astype(np.float64)
        y_raw_all = panel["Y"][p_idx, cfg.offense_target_col].astype(np.float64)
        y_luck_all = panel["Y"][p_idx, cfg.defense_target_col].astype(np.float64)
        ctx_all = panel["ctx"][p_idx]
        ot_all = panel["ot"][p_idx]
        dt_all = panel["dt"][p_idx]
        off_all = panel["off"].astype(np.int64)
        def_all = panel["defn"].astype(np.int64)

        # Sort by day to ensure strictly chronological streaming
        order = np.argsort(days, kind="stable")
        days = days[order]
        w_all = w_all[order]
        y_raw_all = y_raw_all[order]
        y_luck_all = y_luck_all[order]
        ctx_all = ctx_all[order]
        ot_all = ot_all[order]
        dt_all = dt_all[order]
        off_all = off_all[order]
        def_all = def_all[order]

        # Vectorized player ID -> active column index mapping for this season
        max_off = int(np.max(off_all)) if off_all.size > 0 else 0
        max_def = int(np.max(def_all)) if def_all.size > 0 else 0
        season_max_pid = max(max_off, max_def)
        pid_lut = np.full(season_max_pid + 1, -1, dtype=np.int32)
        for p_id, col in pid_to_col.items():
            if p_id <= season_max_pid:
                pid_lut[p_id] = col

        uniq_days, day_starts = np.unique(days, return_index=True)
        day_ends = np.r_[day_starts[1:], len(days)]
        s_col = s - cfg.first_season_end

        if s in emit_set and compute_oos_poss_mse:
            oos_accum[s] = [0.0, 0.0, 0.0, 0.0, 0.0]

        for d_val, a, b in zip(
            uniq_days.tolist(), day_starts.tolist(), day_ends.tolist(), strict=True
        ):
            # 1. Time decay from previous game day
            if prev_day is not None:
                dt_days = d_val - prev_day
                if dt_days > 0:
                    fade = float(np.exp2(-dt_days * inv_half))
                    g_uu *= fade
                    g_uz *= fade
                    g_zz *= fade
                    rhs_u *= fade
                    rhs_z *= fade
                    player_poss *= fade
                    total_poss *= fade

            # Slice today's possessions
            w_d = w_all[a:b]
            y_raw_d = y_raw_all[a:b]
            y_luck_d = y_luck_all[a:b]
            ctx_d = ctx_all[a:b]
            off_d = off_all[a:b]
            def_d = def_all[a:b]
            m = b - a

            # Build strictly causal pre-game Z for today's players
            day_pids = np.unique(np.concatenate([off_d.ravel(), def_d.ravel()]))
            day_pids = day_pids[day_pids > 0]
            z_day_map_vals = features.lookup_at_day(day_pids, d_val)
            # Fast lookup from pid -> row in z_day_map_vals
            day_pos_off = np.searchsorted(day_pids, off_d)
            day_pos_def = np.searchsorted(day_pids, def_d)
            z_off_sum = z_day_map_vals[day_pos_off].sum(axis=1)  # (m, P)
            z_def_sum = z_day_map_vals[day_pos_def].sum(axis=1)  # (m, P)
            x_zb = np.hstack([z_off_sum, -z_def_sum])  # (m, 2*P)

            # Build sparse X_u for today's possessions
            off_cols = pid_lut[off_d]
            def_cols = pid_lut[def_d]
            h_d = ctx_d[:, 0].astype(np.float64)

            fixed_cols_list: list[sparse.csr_matrix] = [
                sparse.csr_matrix(np.ones((m, 1), dtype=np.float64)),
                sparse.csr_matrix(
                    (
                        np.ones(m, dtype=np.float64),
                        (np.arange(m), np.full(m, s_col, dtype=np.int32)),
                    ),
                    shape=(m, n_seasons_total),
                ),
            ]
            ctx_cols = [h_d]
            if cfg.use_playoffs_ctx:
                ctx_cols.extend([ctx_d[:, 6].astype(np.float64), ctx_d[:, 7].astype(np.float64)])
            if cfg.use_margin_ctx:
                ctx_cols.append(ctx_d[:, 1].astype(np.float64) * 0.05)
            fixed_cols_list.append(sparse.csr_matrix(np.column_stack(ctx_cols)))

            if cfg.use_team_hca:
                home_tid = np.where(h_d > 0, ot_all[a:b], np.where(h_d < 0, dt_all[a:b], 0))
                ht_col = np.where(
                    (home_tid > 0) & (home_tid <= max_tid),
                    team_lut[np.minimum(home_tid, max_tid)],
                    -1,
                )
                valid_ht = ht_col >= 0
                ht_mat = sparse.csr_matrix(
                    (h_d[valid_ht], (np.flatnonzero(valid_ht), ht_col[valid_ht])),
                    shape=(m, n_teams),
                )
                fixed_cols_list.append(ht_mat)

            x_u = sparse.hstack(
                [
                    *fixed_cols_list,
                    _sparse_indicators(off_cols, k),
                    -_sparse_indicators(def_cols, k),
                ],
                format="csr",
            )

            # 2. BEFORE accumulating day d, emit pre-game ratings & score OOS possessions
            if s in emit_set and total_poss >= cfg.min_total_poss:
                need_solve = (
                    cached_beta_raw is None
                    or last_solve_day is None
                    or (d_val - last_solve_day) >= solve_stride_days
                )
                if need_solve:
                    n_u = g_uu.shape[0]
                    full_g = np.empty((n_u + nz, n_u + nz), dtype=np.float64)
                    full_g[:n_u, :n_u] = g_uu
                    full_g[:n_u, n_u:] = g_uz
                    full_g[n_u:, :n_u] = g_uz.T
                    full_g[n_u:, n_u:] = g_zz

                    # Scale-invariant possession-share diagonal penalty
                    # Global intercept unpenalized; season offsets regularized so Day 2 of a new
                    # season smoothly shrinks toward the recent global mean instead of oscillating.
                    reg_g0 = np.array([1e-4], dtype=np.float64)
                    reg_s = np.full(n_seasons_total, max(0.005 * total_poss, 5000.0))
                    reg_ctx = np.full(n_ctx_scalar, max(cfg.pull_ctx_share * total_poss, 1.0))
                    reg_thca = np.full(n_teams, max(cfg.pull_team_hca_share * total_poss, 10.0))
                    reg_u_off = np.full(k, max(cfg.pull_u_off_share * total_poss, 10.0))
                    reg_u_def = np.full(k, max(cfg.pull_u_def_share * total_poss, 10.0))
                    reg_b = np.maximum(b_share * total_poss, 10.0)
                    reg = np.concatenate(
                        [reg_g0, reg_s, reg_ctx, reg_thca, reg_u_off, reg_u_def, reg_b]
                    )
                    full_g[np.diag_indices_from(full_g)] += reg

                    rhs_full = np.vstack([rhs_u, rhs_z])
                    c_fac, low = cho_factor(full_g, overwrite_a=True, check_finite=False)
                    sol = cho_solve((c_fac, low), rhs_full, check_finite=False)
                    cached_beta_raw = sol[:, 0]
                    cached_beta_luck = sol[:, 1] if cfg.use_asymmetric_targets else sol[:, 0]
                    last_solve_day = d_val

                assert cached_beta_raw is not None and cached_beta_luck is not None
                n_u = n_fixed + 2 * k
                u_off = cached_beta_raw[n_fixed : n_fixed + k]
                u_def = cached_beta_luck[n_fixed + k : n_u]
                b_off = cached_beta_raw[n_u : n_u + p_feat]
                b_def = cached_beta_luck[n_u + p_feat :]

                # Out-of-sample possession MSE on today's possessions (strictly pre-game,
                # including fitted playoff and team HCA terms)
                if compute_oos_poss_mse:
                    pred_raw = x_u @ cached_beta_raw[:n_u] + x_zb @ cached_beta_raw[n_u:]
                    pred_luck = x_u @ cached_beta_luck[:n_u] + x_zb @ cached_beta_luck[n_u:]
                    h_idx = 1 + n_seasons_total
                    base_raw = (
                        cached_beta_raw[0]
                        + cached_beta_raw[1 + s_col]
                        + h_d * cached_beta_raw[h_idx]
                    )
                    base_luck = (
                        cached_beta_luck[0]
                        + cached_beta_luck[1 + s_col]
                        + h_d * cached_beta_luck[h_idx]
                    )
                    acc = oos_accum[s]
                    acc[0] += float(w_d.sum())
                    acc[1] += float(np.sum(w_d * (y_raw_d - pred_raw) ** 2))
                    acc[2] += float(np.sum(w_d * (y_luck_d - pred_luck) ** 2))
                    acc[3] += float(np.sum(w_d * (y_raw_d - base_raw) ** 2))
                    acc[4] += float(np.sum(w_d * (y_luck_d - base_luck) ** 2))

                # Emit pre-game ratings ONLY for active players already seen strictly BEFORE day d_val
                # (never using future season_pids[s] knowledge)
                seen_mask = player_poss > 0.0
                emit_cols = np.flatnonzero(seen_mask)
                emit_pids = active_pids[emit_cols]
                if len(emit_pids) > 0:
                    z_emit = features.lookup_at_day(emit_pids, d_val)

                    off_prior = z_emit @ b_off
                    def_prior = z_emit @ b_def
                    off_rapm = u_off[emit_cols]
                    def_rapm = u_def[emit_cols]
                    off_tot = off_prior + off_rapm
                    def_tot = def_prior + def_rapm

                    pw = np.maximum(player_poss[emit_cols], 0.0)
                    off_mean = float(np.average(off_tot, weights=pw))
                    def_mean = float(np.average(def_tot, weights=pw))

                    m_sk = grp == 0
                    m_en = grp == 1
                    m_rk = grp == 2
                    rating_chunks.append(
                        pd.DataFrame(
                            {
                                "season_end": np.full(len(emit_pids), s, dtype=np.int32),
                                "day_ord": np.full(len(emit_pids), d_val, dtype=np.int32),
                                "player_id": emit_pids,
                                "off": (off_tot - off_mean).astype(np.float32),
                                "def": (def_tot - def_mean).astype(np.float32),
                                "off_prior": (off_prior - off_mean).astype(np.float32),
                                "def_prior": (def_prior - def_mean).astype(np.float32),
                                "off_rapm": off_rapm.astype(np.float32),
                                "def_rapm": def_rapm.astype(np.float32),
                                "off_skills": (z_emit[:, m_sk] @ b_off[m_sk]).astype(np.float32),
                                "def_skills": (z_emit[:, m_sk] @ b_def[m_sk]).astype(np.float32),
                                "off_enrich": (
                                    (z_emit[:, m_en] @ b_off[m_en]).astype(np.float32)
                                    if m_en.any()
                                    else np.zeros(len(emit_pids), dtype=np.float32)
                                ),
                                "def_enrich": (
                                    (z_emit[:, m_en] @ b_def[m_en]).astype(np.float32)
                                    if m_en.any()
                                    else np.zeros(len(emit_pids), dtype=np.float32)
                                ),
                                "off_rookie": (
                                    (z_emit[:, m_rk] @ b_off[m_rk]).astype(np.float32)
                                    if m_rk.any()
                                    else np.zeros(len(emit_pids), dtype=np.float32)
                                ),
                                "def_rookie": (
                                    (z_emit[:, m_rk] @ b_def[m_rk]).astype(np.float32)
                                    if m_rk.any()
                                    else np.zeros(len(emit_pids), dtype=np.float32)
                                ),
                                "off_center": np.full(len(emit_pids), off_mean, dtype=np.float32),
                                "def_center": np.full(len(emit_pids), def_mean, dtype=np.float32),
                            }
                        )
                    )

            # 3. Accumulate day d's possessions into running normal equations
            w_xu = x_u.multiply(w_d[:, None]).tocsr()
            g_uu += (x_u.T @ w_xu).toarray()
            g_uz += w_xu.T @ x_zb
            g_zz += x_zb.T @ (w_d[:, None] * x_zb)

            y2 = np.column_stack([y_raw_d, y_luck_d])
            wy2 = w_d[:, None] * y2
            rhs_u += x_u.T @ wy2
            rhs_z += x_zb.T @ wy2

            # Track decayed player possession exposure for centering
            np.add.at(player_poss, off_cols, w_d[:, None])
            np.add.at(player_poss, def_cols, w_d[:, None])
            total_poss += float(w_d.sum())
            prev_day = d_val

    ratings_df = (
        pd.concat(rating_chunks, ignore_index=True)
        if rating_chunks
        else pd.DataFrame(columns=["season_end", "day_ord", "player_id", "off", "def"])
    )
    if len(ratings_df) > 0:
        ratings_df["game_date"] = pd.to_datetime(
            ratings_df["day_ord"].to_numpy(np.int64) - 719163, unit="D"
        ).date

    poss_metrics: dict[str, dict[str, float]] = {}
    tot_w = 0.0
    tot_sr = tot_sl = tot_br = tot_bl = 0.0
    for s, (ws, sr, sl, br, bl) in sorted(oos_accum.items()):
        if ws > 0:
            poss_metrics[str(s)] = {
                "poss": ws,
                "raw_mse": sr / ws,
                "luck_mse": sl / ws,
                "raw_gain_vs_hca": (br - sr) / ws,
                "luck_gain_vs_hca": (bl - sl) / ws,
            }
            tot_w += ws
            tot_sr += sr
            tot_sl += sl
            tot_br += br
            tot_bl += bl
    if tot_w > 0:
        poss_metrics["pooled"] = {
            "poss": tot_w,
            "raw_mse": tot_sr / tot_w,
            "luck_mse": tot_sl / tot_w,
            "raw_gain_vs_hca": (tot_br - tot_sr) / tot_w,
            "luck_gain_vs_hca": (tot_bl - tot_sl) / tot_w,
        }

    # Final feature weights for interpretability inspection
    if cached_beta_raw is not None and cached_beta_luck is not None:
        n_u_fin = n_fixed + 2 * len(active_pids)
        weights_df = pd.DataFrame(
            {
                "feature": list(features.feature_names),
                "group": grp.astype(int),
                "b_off": cached_beta_raw[n_u_fin : n_u_fin + p_feat],
                "b_def": cached_beta_luck[n_u_fin + p_feat :],
            }
        )
    else:
        weights_df = pd.DataFrame(columns=["feature", "group", "b_off", "b_def"])

    return PrismDailyResult(
        ratings=ratings_df,
        possession_metrics=poss_metrics,
        final_feature_weights=weights_df,
    )
