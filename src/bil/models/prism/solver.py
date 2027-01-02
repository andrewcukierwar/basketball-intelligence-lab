"""Two-Horizon Incremental Daily Joint piRAPM Solver for PRISM v2 (#1067).

Combines the structural strengths of VORP.app and EPM v4 with zero EPM labels or features:
- **Stage A (Slow Multi-Season Joint Solve, ``half_life_slow_days = 900d``):**
  Simultaneously estimates structural prior weights ``(b_off, b_def)`` and slow player
  random effects directly on millions of multi-season possessions (zero noisy two-stage
  intermediate RAPM labels). Re-solved every ``slow_stride_days`` (default 7d).
- **Stage B (Fast Daily Pulled-Prior RAPM, ``half_life_fast_days = 300d``):**
  On every game day ``d`` (strictly pre-game), evaluates today's causal Stage-A prior
  ``p(d) = Z(d) @ b(d)`` (centered on active players), solves the pulled-prior daily
  possession system ``(G_fast + Lambda) theta = rhs_fast + Lambda @ p(d)`` via a single
  Cholesky factorization for both raw-offense and blended luck/xPts-defense targets, and
  blends slow/fast horizons via ``dual_horizon_weight_fast`` (default 0.50).
- **Exact Interpretability:**
  ``off = off_prior + off_rapm`` and ``off_prior = off_skills + off_enrich + off_matchup
  + off_company + off_rookie - off_center`` (and identically for defense).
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
    """Output of a daily PRISM v2 run: daily ratings, OOS possession metrics, and final weights."""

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


def _migrate_gram(
    g_old: np.ndarray,
    rhs_old: np.ndarray,
    p_poss_old: np.ndarray,
    n_fixed: int,
    k_old: int,
    k_new: int,
    ko: np.ndarray,
    kn: np.ndarray,
    g_uz_old: np.ndarray | None = None,
    nz: int = 0,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray | None]:
    """Migrate running normal equations across a season-boundary player-universe compaction."""
    n_new_u = n_fixed + 2 * k_new
    g_new = np.zeros((n_new_u, n_new_u), dtype=np.float64)
    rhs_new = np.zeros((n_new_u, 2), dtype=np.float64)
    p_poss_new = np.zeros(k_new, dtype=np.float64)
    g_uz_new = np.zeros((n_new_u, nz), dtype=np.float64) if g_uz_old is not None else None

    g_new[:n_fixed, :n_fixed] = g_old[:n_fixed, :n_fixed]
    rhs_new[:n_fixed, :] = rhs_old[:n_fixed, :]
    if g_uz_old is not None and g_uz_new is not None:
        g_uz_new[:n_fixed, :] = g_uz_old[:n_fixed, :]

    if len(ko) > 0:
        old_idx = np.concatenate([n_fixed + ko, n_fixed + k_old + ko])
        new_idx = np.concatenate([n_fixed + kn, n_fixed + k_new + kn])
        g_new[:n_fixed, new_idx] = g_old[:n_fixed, old_idx]
        g_new[new_idx, :n_fixed] = g_old[old_idx, :n_fixed]
        g_new[np.ix_(new_idx, new_idx)] = g_old[np.ix_(old_idx, old_idx)]
        rhs_new[new_idx, :] = rhs_old[old_idx, :]
        p_poss_new[kn] = p_poss_old[ko]
        if g_uz_old is not None and g_uz_new is not None:
            g_uz_new[new_idx, :] = g_uz_old[old_idx, :]
    return g_new, rhs_new, p_poss_new, g_uz_new


def _group_penalty_shares(grp: np.ndarray, cfg: PrismConfig) -> np.ndarray:
    """Map feature group_id (0=skills, 1=enrich, 2=rookie, 3=matchups, 4=company) to ridge shares."""
    off_map = {
        0: cfg.pull_b_skills_off_share,
        1: cfg.pull_b_enrich_off_share,
        2: cfg.pull_b_rookie_off_share,
        3: cfg.pull_b_matchup_off_share,
        4: cfg.pull_b_company_off_share,
    }
    def_map = {
        0: cfg.pull_b_skills_def_share,
        1: cfg.pull_b_enrich_def_share,
        2: cfg.pull_b_rookie_def_share,
        3: cfg.pull_b_matchup_def_share,
        4: cfg.pull_b_company_def_share,
    }
    b_off = np.array([off_map[int(g)] for g in grp.tolist()], dtype=np.float64)
    b_def = np.array([def_map[int(g)] for g in grp.tolist()], dtype=np.float64)
    return np.concatenate([b_off, b_def])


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

    In ``two_horizon=True`` mode (default):
    - Stage A maintains slow-decay joint normal equations (``half_life_slow_days``) and re-solves
      ``(b_off, b_def)`` every ``slow_stride_days``.
    - Stage B maintains fast-decay player+context normal equations (``half_life_fast_days``) and
      solves EPM's pulled-prior daily RAPM ``(G_fast + Lambda) theta = rhs_fast + Lambda @ p(d)``
      strictly before accumulating day ``d``'s possessions.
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
    n_ctx_scalar = 1 + (2 if cfg.use_playoffs_ctx else 0) + (1 if cfg.use_margin_ctx else 0)
    n_fixed = 1 + n_seasons_total + n_ctx_scalar + n_teams

    p_feat = features.n_features
    nz = 2 * p_feat
    grp = features.group_id
    b_share = _group_penalty_shares(grp, cfg)
    season_pids = _season_players(panels_dir, cfg.first_season_end, cfg.max_season_end)

    # Pre-index enrich_v2 roster dates by day for strictly causal pre-debut rookie emission
    e_day_order = (
        np.argsort(features.enrich_day, kind="stable")
        if len(features.enrich_day)
        else np.empty(0, dtype=np.int64)
    )
    e_days_sorted = (
        features.enrich_day[e_day_order] if len(e_day_order) else np.empty(0, dtype=np.int32)
    )
    e_pids_sorted = (
        features.enrich_pid[e_day_order] if len(e_day_order) else np.empty(0, dtype=np.int64)
    )

    # Running Stage-A (slow joint) state
    active_pids = np.empty(0, dtype=np.int64)
    pid_to_col: dict[int, int] = {}
    g_uu_s = np.zeros((n_fixed, n_fixed), dtype=np.float64)
    g_uz_s = np.zeros((n_fixed, nz), dtype=np.float64)
    g_zz_s = np.zeros((nz, nz), dtype=np.float64)
    rhs_u_s = np.zeros((n_fixed, 2), dtype=np.float64)
    rhs_z_s = np.zeros((nz, 2), dtype=np.float64)
    p_poss_s = np.zeros(0, dtype=np.float64)
    tot_poss_s = 0.0

    # Running Stage-B (fast daily pulled-prior RAPM) state
    g_uu_f = np.zeros((n_fixed, n_fixed), dtype=np.float64)
    rhs_u_f = np.zeros((n_fixed, 2), dtype=np.float64)
    p_poss_f = np.zeros(0, dtype=np.float64)
    tot_poss_f = 0.0

    prev_day: int | None = None
    last_slow_day: int | None = None
    last_fast_day: int | None = None
    b_off_cur: np.ndarray | None = None
    b_def_cur: np.ndarray | None = None
    u_slow_raw: np.ndarray | None = None
    u_slow_luck: np.ndarray | None = None
    theta_raw_cur: np.ndarray | None = None
    theta_luck_cur: np.ndarray | None = None
    p_off_cur: np.ndarray | None = None
    p_def_cur: np.ndarray | None = None

    rating_chunks: list[pd.DataFrame] = []
    oos_accum: dict[int, list[float]] = {}

    max_tid = max(team_vocab.keys(), default=0)
    team_lut = np.full(max_tid + 1, -1, dtype=np.int32)
    for tid, idx in team_vocab.items():
        team_lut[tid] = idx

    inv_h_slow = 1.0 / cfg.half_life_slow_days
    inv_h_fast = 1.0 / cfg.half_life_fast_days

    for s in range(cfg.first_season_end, cfg.max_season_end + 1):
        win_start = max(cfg.first_season_end, s - cfg.active_window_seasons + 1)
        new_pids = np.unique(
            np.concatenate([season_pids[y] for y in range(win_start, s + 1) if len(season_pids[y])])
        )
        k_old = len(active_pids)
        k_new = len(new_pids)
        new_pid_to_col = {int(p): i for i, p in enumerate(new_pids.tolist())}

        keep_old: list[int] = []
        keep_new: list[int] = []
        if k_old > 0:
            for oi, p in enumerate(active_pids.tolist()):
                ni = new_pid_to_col.get(p)
                if ni is not None:
                    keep_old.append(oi)
                    keep_new.append(ni)
        ko = np.array(keep_old, dtype=np.int64)
        kn = np.array(keep_new, dtype=np.int64)

        g_uu_s, rhs_u_s, p_poss_s, new_g_uz = _migrate_gram(
            g_uu_s, rhs_u_s, p_poss_s, n_fixed, k_old, k_new, ko, kn, g_uz_s, nz
        )
        assert new_g_uz is not None
        g_uz_s = new_g_uz
        if cfg.two_horizon:
            g_uu_f, rhs_u_f, p_poss_f, _ = _migrate_gram(
                g_uu_f, rhs_u_f, p_poss_f, n_fixed, k_old, k_new, ko, kn
            )

        active_pids = new_pids
        pid_to_col = new_pid_to_col
        k = k_new
        last_slow_day = None
        last_fast_day = None
        theta_raw_cur = None
        theta_luck_cur = None
        u_slow_raw = None
        u_slow_luck = None

        if prev_day is not None and cfg.summer_fade_days > 0.0:
            sf_s = float(np.exp2(-cfg.summer_fade_days * inv_h_slow))
            g_uu_s *= sf_s
            g_uz_s *= sf_s
            g_zz_s *= sf_s
            rhs_u_s *= sf_s
            rhs_z_s *= sf_s
            p_poss_s *= sf_s
            tot_poss_s *= sf_s
            if cfg.two_horizon:
                sf_f = float(np.exp2(-cfg.summer_fade_days * inv_h_fast))
                g_uu_f *= sf_f
                rhs_u_f *= sf_f
                p_poss_f *= sf_f
                tot_poss_f *= sf_f

        panel = _load_season_panel(panels_dir, s)
        p_idx = panel["idx"]
        days = panel["day"][p_idx]
        w_all = panel["ft"].astype(np.float64)
        ctx_all = panel["ctx"][p_idx]
        if cfg.use_leverage:
            margin_abs = np.abs(ctx_all[:, 1].astype(np.float64))
            late_q4 = ctx_all[:, 4] > 0.5
            is_ot = ctx_all[:, 5] > 0.5
            lev = 1.0 / (1.0 + (margin_abs / np.where(late_q4, 14.0, 22.0)) ** 2)
            w_all = w_all * np.where(is_ot, 1.0, lev)
        y0 = panel["Y"][p_idx, cfg.offense_target_col].astype(np.float64)
        y1 = panel["Y"][p_idx, cfg.defense_target_col].astype(np.float64)
        if cfg.offense_xpts_blend > 0.0 or cfg.defense_xpts_blend > 0.0:
            y2_xpts = panel["Y"][p_idx, 2].astype(np.float64)
            y_raw_all = (1.0 - cfg.offense_xpts_blend) * y0 + cfg.offense_xpts_blend * y2_xpts
            y_luck_all = (1.0 - cfg.defense_xpts_blend) * y1 + cfg.defense_xpts_blend * y2_xpts
        else:
            y_raw_all = y0
            y_luck_all = y1
        ot_all = panel["ot"][p_idx]
        dt_all = panel["dt"][p_idx]
        off_all = panel["off"].astype(np.int64)
        def_all = panel["defn"].astype(np.int64)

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
            # 1. Exponential time decay from previous game day
            if prev_day is not None:
                dt_days = d_val - prev_day
                if dt_days > 0:
                    f_s = float(np.exp2(-dt_days * inv_h_slow))
                    g_uu_s *= f_s
                    g_uz_s *= f_s
                    g_zz_s *= f_s
                    rhs_u_s *= f_s
                    rhs_z_s *= f_s
                    p_poss_s *= f_s
                    tot_poss_s *= f_s
                    if cfg.two_horizon:
                        f_f = float(np.exp2(-dt_days * inv_h_fast))
                        g_uu_f *= f_f
                        rhs_u_f *= f_f
                        p_poss_f *= f_f
                        tot_poss_f *= f_f

            w_d = w_all[a:b]
            y_raw_d = y_raw_all[a:b]
            y_luck_d = y_luck_all[a:b]
            ctx_d = ctx_all[a:b]
            off_d = off_all[a:b]
            def_d = def_all[a:b]
            m = b - a

            # Build strictly causal pre-game Z for today's possessions
            day_pids = np.unique(np.concatenate([off_d.ravel(), def_d.ravel()]))
            day_pids = day_pids[day_pids > 0]
            z_day_vals = features.lookup_at_day(day_pids, d_val)
            day_pos_off = np.searchsorted(day_pids, off_d)
            day_pos_def = np.searchsorted(day_pids, def_d)
            z_off_sum = z_day_vals[day_pos_off].sum(axis=1)
            z_def_sum = z_day_vals[day_pos_def].sum(axis=1)
            x_zb = np.hstack([z_off_sum, -z_def_sum])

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

            # 2. BEFORE accumulating day d, solve & emit pre-game ratings
            if s in emit_set and tot_poss_s >= cfg.min_total_poss:
                n_u = n_fixed + 2 * k
                slow_stride = cfg.slow_stride_days if cfg.two_horizon else solve_stride_days
                need_slow = (
                    b_off_cur is None
                    or last_slow_day is None
                    or (d_val - last_slow_day) >= slow_stride
                )
                if need_slow:
                    full_g = np.empty((n_u + nz, n_u + nz), dtype=np.float64)
                    full_g[:n_u, :n_u] = g_uu_s
                    full_g[:n_u, n_u:] = g_uz_s
                    full_g[n_u:, :n_u] = g_uz_s.T
                    full_g[n_u:, n_u:] = g_zz_s

                    reg_g0 = np.array([1e-4], dtype=np.float64)
                    reg_s = np.full(n_seasons_total, max(0.005 * tot_poss_s, 5000.0))
                    reg_ctx = np.full(n_ctx_scalar, max(cfg.pull_ctx_share * tot_poss_s, 1.0))
                    reg_thca = np.full(n_teams, max(cfg.pull_team_hca_share * tot_poss_s, 10.0))
                    reg_u_o = np.full(k, max(cfg.pull_u_slow_off_share * tot_poss_s, 10.0))
                    reg_u_d = np.full(k, max(cfg.pull_u_slow_def_share * tot_poss_s, 10.0))
                    reg_b = np.maximum(b_share * tot_poss_s, 10.0)
                    reg = np.concatenate(
                        [reg_g0, reg_s, reg_ctx, reg_thca, reg_u_o, reg_u_d, reg_b]
                    )
                    full_g[np.diag_indices_from(full_g)] += reg

                    rhs_full = np.vstack([rhs_u_s, rhs_z_s])
                    c_fac, low = cho_factor(full_g, overwrite_a=True, check_finite=False)
                    sol_s = cho_solve((c_fac, low), rhs_full, check_finite=False)
                    u_slow_raw = sol_s[:, 0]
                    u_slow_luck = sol_s[:, 1] if cfg.use_asymmetric_targets else sol_s[:, 0]
                    b_off_cur = u_slow_raw[n_u : n_u + p_feat]
                    b_def_cur = u_slow_luck[n_u + p_feat :]
                    last_slow_day = d_val

                assert b_off_cur is not None and b_def_cur is not None
                assert u_slow_raw is not None and u_slow_luck is not None

                if cfg.two_horizon:
                    need_fast = (
                        theta_raw_cur is None
                        or last_fast_day is None
                        or (d_val - last_fast_day) >= solve_stride_days
                    )
                    if need_fast:
                        # Compute today's strictly causal Stage-A prior for all active players
                        z_act = features.lookup_at_day(active_pids, d_val)
                        p_o_raw = cfg.prior_scale_off * (z_act @ b_off_cur)
                        p_d_raw = cfg.prior_scale_def * (z_act @ b_def_cur)

                        # Center prior across active players (fast poss >= threshold) before pull
                        act_mask = p_poss_f >= cfg.center_min_fast_poss
                        if not act_mask.any():
                            act_mask = p_poss_f > 0.0
                        if act_mask.any():
                            pw_a = p_poss_f[act_mask]
                            po_m = float(np.average(p_o_raw[act_mask], weights=pw_a))
                            pd_m = float(np.average(p_d_raw[act_mask], weights=pw_a))
                        else:
                            po_m, pd_m = 0.0, 0.0
                        p_off_cur = p_o_raw - po_m
                        p_def_cur = p_d_raw - pd_m

                        # Stage B: EPM-style fast daily pulled-prior RAPM (half_life_fast_days)
                        g_b = g_uu_f.copy()
                        reg_g0_f = np.array([1e-4], dtype=np.float64)
                        reg_s_f = np.full(n_seasons_total, max(0.005 * tot_poss_f, 3000.0))
                        reg_ctx_f = np.full(n_ctx_scalar, max(cfg.pull_ctx_share * tot_poss_f, 1.0))
                        reg_thca_f = np.full(
                            n_teams, max(cfg.pull_team_hca_share * tot_poss_f, 10.0)
                        )
                        lam_o = max(cfg.pull_u_fast_off_share * tot_poss_f, 10.0)
                        lam_d = max(cfg.pull_u_fast_def_share * tot_poss_f, 10.0)
                        reg_f = np.concatenate(
                            [
                                reg_g0_f,
                                reg_s_f,
                                reg_ctx_f,
                                reg_thca_f,
                                np.full(k, lam_o),
                                np.full(k, lam_d),
                            ]
                        )
                        g_b[np.diag_indices_from(g_b)] += reg_f

                        pull_vec = np.concatenate(
                            [np.zeros(n_fixed), lam_o * p_off_cur, lam_d * p_def_cur]
                        )
                        rhs_b = rhs_u_f + pull_vec[:, None]
                        c_f, low_f = cho_factor(g_b, overwrite_a=True, check_finite=False)
                        sol_f = cho_solve((c_f, low_f), rhs_b, check_finite=False)
                        theta_raw_cur = sol_f[:, 0]
                        theta_luck_cur = sol_f[:, 1] if cfg.use_asymmetric_targets else sol_f[:, 0]
                        last_fast_day = d_val

                    assert theta_raw_cur is not None and theta_luck_cur is not None
                    assert p_off_cur is not None and p_def_cur is not None

                    if compute_oos_poss_mse:
                        wf_m = float(cfg.dual_horizon_weight_fast)
                        ws_m = 1.0 - wf_m
                        pred_fast_raw = x_u @ theta_raw_cur
                        pred_fast_luck = x_u @ theta_luck_cur
                        if ws_m > 0.0:
                            pred_slow_raw = x_u @ u_slow_raw[:n_u] + x_zb @ u_slow_raw[n_u:]
                            pred_slow_luck = x_u @ u_slow_luck[:n_u] + x_zb @ u_slow_luck[n_u:]
                            pred_raw = ws_m * pred_slow_raw + wf_m * pred_fast_raw
                            pred_luck = ws_m * pred_slow_luck + wf_m * pred_fast_luck
                        else:
                            pred_raw = pred_fast_raw
                            pred_luck = pred_fast_luck
                        h_idx = 1 + n_seasons_total
                        base_fast_raw = (
                            theta_raw_cur[0] + theta_raw_cur[1 + s_col] + h_d * theta_raw_cur[h_idx]
                        )
                        base_fast_luck = (
                            theta_luck_cur[0]
                            + theta_luck_cur[1 + s_col]
                            + h_d * theta_luck_cur[h_idx]
                        )
                        if ws_m > 0.0:
                            base_slow_raw = (
                                u_slow_raw[0] + u_slow_raw[1 + s_col] + h_d * u_slow_raw[h_idx]
                            )
                            base_slow_luck = (
                                u_slow_luck[0] + u_slow_luck[1 + s_col] + h_d * u_slow_luck[h_idx]
                            )
                            base_raw = ws_m * base_slow_raw + wf_m * base_fast_raw
                            base_luck = ws_m * base_slow_luck + wf_m * base_fast_luck
                        else:
                            base_raw = base_fast_raw
                            base_luck = base_fast_luck
                        acc = oos_accum[s]
                        acc[0] += float(w_d.sum())
                        acc[1] += float(np.sum(w_d * (y_raw_d - pred_raw) ** 2))
                        acc[2] += float(np.sum(w_d * (y_luck_d - pred_luck) ** 2))
                        acc[3] += float(np.sum(w_d * (y_raw_d - base_raw) ** 2))
                        acc[4] += float(np.sum(w_d * (y_luck_d - base_luck) ** 2))

                    # Emit ratings ONLY for players seen strictly BEFORE day d_val
                    # (active NBA players with p_poss_s > 0 plus causal pre-debut roster players)
                    seen_cols = np.flatnonzero(p_poss_s > 0.0)
                    emit_pids = active_pids[seen_cols]
                    # Also include pre-debut rookies appearing on enrich_v2 rosters in [d_val-45, d_val]
                    predebut_pids = np.empty(0, dtype=np.int64)
                    if len(e_days_sorted) > 0:
                        lo_e = int(np.searchsorted(e_days_sorted, d_val - 45, side="left"))
                        hi_e = int(np.searchsorted(e_days_sorted, d_val, side="right"))
                        if hi_e > lo_e:
                            cand_e = np.unique(e_pids_sorted[lo_e:hi_e])
                            predebut_pids = np.setdiff1d(cand_e, emit_pids, assume_unique=True)

                    if len(emit_pids) > 0 or len(predebut_pids) > 0:
                        all_emit_pids = np.concatenate([emit_pids, predebut_pids])
                        z_emit = features.lookup_at_day(all_emit_pids, d_val)
                        n_seen = len(emit_pids)

                        wf = float(cfg.dual_horizon_weight_fast)
                        ws = 1.0 - wf
                        eff_off_scale = ws * 1.0 + wf * cfg.prior_scale_off
                        eff_def_scale = ws * 1.0 + wf * cfg.prior_scale_def

                        off_prior_raw = eff_off_scale * (z_emit @ b_off_cur)
                        def_prior_raw = eff_def_scale * (z_emit @ b_def_cur)

                        off_rapm = np.zeros(len(all_emit_pids), dtype=np.float64)
                        def_rapm = np.zeros(len(all_emit_pids), dtype=np.float64)
                        if n_seen > 0:
                            u_f_o = theta_raw_cur[n_fixed + seen_cols] - p_off_cur[seen_cols]
                            u_f_d = theta_luck_cur[n_fixed + k + seen_cols] - p_def_cur[seen_cols]
                            u_s_o = u_slow_raw[n_fixed + seen_cols]
                            u_s_d = u_slow_luck[n_fixed + k + seen_cols]
                            off_rapm[:n_seen] = ws * u_s_o + wf * u_f_o
                            def_rapm[:n_seen] = ws * u_s_d + wf * u_f_d

                        off_tot = off_prior_raw + off_rapm
                        def_tot = def_prior_raw + def_rapm

                        # Active-player-only centering (strictly players with recent fast exposure)
                        act_emit = np.zeros(len(all_emit_pids), dtype=bool)
                        if n_seen > 0:
                            act_emit[:n_seen] = p_poss_f[seen_cols] >= cfg.center_min_fast_poss
                            if not act_emit[:n_seen].any():
                                act_emit[:n_seen] = p_poss_f[seen_cols] > 0.0
                        if act_emit.any():
                            pw = p_poss_f[seen_cols[act_emit[:n_seen]]]
                            off_mean = float(np.average(off_tot[act_emit], weights=pw))
                            def_mean = float(np.average(def_tot[act_emit], weights=pw))
                        else:
                            off_mean = float(off_tot.mean())
                            def_mean = float(def_tot.mean())

                        def _blk(g_code: int, side_b: np.ndarray, scale: float) -> np.ndarray:
                            msk = grp == g_code
                            if not msk.any():
                                return np.zeros(len(all_emit_pids), dtype=np.float32)
                            val: np.ndarray = (scale * (z_emit[:, msk] @ side_b[msk])).astype(
                                np.float32
                            )
                            return val

                        rating_chunks.append(
                            pd.DataFrame(
                                {
                                    "season_end": np.full(len(all_emit_pids), s, dtype=np.int32),
                                    "day_ord": np.full(len(all_emit_pids), d_val, dtype=np.int32),
                                    "player_id": all_emit_pids,
                                    "off": (off_tot - off_mean).astype(np.float32),
                                    "def": (def_tot - def_mean).astype(np.float32),
                                    "off_prior": (off_prior_raw - off_mean).astype(np.float32),
                                    "def_prior": (def_prior_raw - def_mean).astype(np.float32),
                                    "off_rapm": off_rapm.astype(np.float32),
                                    "def_rapm": def_rapm.astype(np.float32),
                                    "off_skills": _blk(0, b_off_cur, eff_off_scale),
                                    "def_skills": _blk(0, b_def_cur, eff_def_scale),
                                    "off_enrich": _blk(1, b_off_cur, eff_off_scale),
                                    "def_enrich": _blk(1, b_def_cur, eff_def_scale),
                                    "off_rookie": _blk(2, b_off_cur, eff_off_scale),
                                    "def_rookie": _blk(2, b_def_cur, eff_def_scale),
                                    "off_matchup": _blk(3, b_off_cur, eff_off_scale),
                                    "def_matchup": _blk(3, b_def_cur, eff_def_scale),
                                    "off_company": _blk(4, b_off_cur, eff_off_scale),
                                    "def_company": _blk(4, b_def_cur, eff_def_scale),
                                    "off_center": np.full(
                                        len(all_emit_pids), off_mean, dtype=np.float32
                                    ),
                                    "def_center": np.full(
                                        len(all_emit_pids), def_mean, dtype=np.float32
                                    ),
                                }
                            )
                        )
                else:
                    # Single-horizon fallback mode (for DEV ablation comparisons)
                    if compute_oos_poss_mse:
                        pred_raw = x_u @ u_slow_raw[:n_u] + x_zb @ u_slow_raw[n_u:]
                        pred_luck = x_u @ u_slow_luck[:n_u] + x_zb @ u_slow_luck[n_u:]
                        h_idx = 1 + n_seasons_total
                        base_raw = u_slow_raw[0] + u_slow_raw[1 + s_col] + h_d * u_slow_raw[h_idx]
                        base_luck = (
                            u_slow_luck[0] + u_slow_luck[1 + s_col] + h_d * u_slow_luck[h_idx]
                        )
                        acc = oos_accum[s]
                        acc[0] += float(w_d.sum())
                        acc[1] += float(np.sum(w_d * (y_raw_d - pred_raw) ** 2))
                        acc[2] += float(np.sum(w_d * (y_luck_d - pred_luck) ** 2))
                        acc[3] += float(np.sum(w_d * (y_raw_d - base_raw) ** 2))
                        acc[4] += float(np.sum(w_d * (y_luck_d - base_luck) ** 2))

                    seen_cols = np.flatnonzero(p_poss_s > 0.0)
                    emit_pids = active_pids[seen_cols]
                    if len(emit_pids) > 0:
                        z_emit = features.lookup_at_day(emit_pids, d_val)
                        off_prior_raw = z_emit @ b_off_cur
                        def_prior_raw = z_emit @ b_def_cur
                        off_rapm = u_slow_raw[n_fixed + seen_cols]
                        def_rapm = u_slow_luck[n_fixed + k + seen_cols]
                        off_tot = off_prior_raw + off_rapm
                        def_tot = def_prior_raw + def_rapm
                        pw = np.maximum(p_poss_s[seen_cols], 0.0)
                        off_mean = float(np.average(off_tot, weights=pw))
                        def_mean = float(np.average(def_tot, weights=pw))
                        rating_chunks.append(
                            pd.DataFrame(
                                {
                                    "season_end": np.full(len(emit_pids), s, dtype=np.int32),
                                    "day_ord": np.full(len(emit_pids), d_val, dtype=np.int32),
                                    "player_id": emit_pids,
                                    "off": (off_tot - off_mean).astype(np.float32),
                                    "def": (def_tot - def_mean).astype(np.float32),
                                    "off_prior": (off_prior_raw - off_mean).astype(np.float32),
                                    "def_prior": (def_prior_raw - def_mean).astype(np.float32),
                                    "off_rapm": off_rapm.astype(np.float32),
                                    "def_rapm": def_rapm.astype(np.float32),
                                    "off_center": np.full(
                                        len(emit_pids), off_mean, dtype=np.float32
                                    ),
                                    "def_center": np.full(
                                        len(emit_pids), def_mean, dtype=np.float32
                                    ),
                                }
                            )
                        )

            # 3. Accumulate day d's possessions into running normal equations
            w_xu = x_u.multiply(w_d[:, None]).tocsr()
            day_gram_u = (x_u.T @ w_xu).toarray()
            y2 = np.column_stack([y_raw_d, y_luck_d])
            wy2 = w_d[:, None] * y2
            day_rhs_u = x_u.T @ wy2

            g_uu_s += day_gram_u
            g_uz_s += w_xu.T @ x_zb
            g_zz_s += x_zb.T @ (w_d[:, None] * x_zb)
            rhs_u_s += day_rhs_u
            rhs_z_s += x_zb.T @ wy2
            np.add.at(p_poss_s, off_cols, w_d[:, None])
            np.add.at(p_poss_s, def_cols, w_d[:, None])
            tot_poss_s += float(w_d.sum())

            if cfg.two_horizon:
                g_uu_f += day_gram_u
                rhs_u_f += day_rhs_u
                np.add.at(p_poss_f, off_cols, w_d[:, None])
                np.add.at(p_poss_f, def_cols, w_d[:, None])
                tot_poss_f += float(w_d.sum())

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

    if b_off_cur is not None and b_def_cur is not None:
        weights_df = pd.DataFrame(
            {
                "feature": list(features.feature_names),
                "group": grp.astype(int),
                "b_off": b_off_cur,
                "b_def": b_def_cur,
            }
        )
    else:
        weights_df = pd.DataFrame(columns=["feature", "group", "b_off", "b_def"])

    return PrismDailyResult(
        ratings=ratings_df,
        possession_metrics=poss_metrics,
        final_feature_weights=weights_df,
    )
