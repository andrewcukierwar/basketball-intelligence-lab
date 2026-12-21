"""M12 v3 Iteration 7 (#752): Joint Hierarchical Team+Player Possession RAPM, Playoff
Possessions, Actual-Target xSPM, Early-Season/3-in-4 Physics & Hardened HetPlatt3 (v3-xRAPM-v8).

Strictly causal, fail-closed SHA-256 verified, and #691-compliant
(uses numpy.linalg.cholesky + scipy.linalg.solve_triangular via sub13_v4._cho_solve_691).
"""

from __future__ import annotations

import json
import math
from collections import defaultdict
from collections.abc import Mapping, Sequence
from datetime import date
from itertools import groupby
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray
from scipy import sparse  # type: ignore[import-untyped]
from scipy.optimize import minimize  # type: ignore[import-untyped]

from bil.evaluation.sub13_baseline import DEV, Forecast, require_keys
from bil.evaluation.sub13_rotation import Game
from bil.evaluation.sub13_shotquality import PANEL_CACHE_MANIFEST_SHA256
from bil.evaluation.sub13_workload import Panel
from bil.models import m12_direct_margin_v2 as v2
from bil.models import sub13_consensus as cons
from bil.models import sub13_v4 as v4
from bil.models import sub13_v6 as v6
from bil.models import sub13_v7 as v7
from bil.models import sub13_xrapm as xrapm_base
from bil.models.team_outcomes import BoxIndex, project_minutes

FloatArray = NDArray[np.float64]

V8_VERSION = "m12-v3-xrapm-v8-issue-752-v1"

V8_TEAM_LAM = 10_000.0
V8_PLAYOFF_WEIGHT = 1.0
V8_EARLY_TAU = 8.0
V8_PENALTY_EARLY = 200.0
V8_PENALTY_3IN4 = 150.0
V8_LATE_START_GAME = 65.0
V8_LATE_SPAN_GAMES = 17.0
V8_PACE_SCALE = 5.0
V8_HET_PLATT_L2 = 5.0
V8_HET_PLATT_CLIP = 0.5
V8_HET_PLATT_GTOL = 1e-6
V8_HET_PLATT_FTOL = 1e-10
V8_HET_PLATT_GRAD_TOL = 1e-3

V8_XRAPM_ARMS: tuple[str, ...] = (
    "v3_xrapm_luck",
    "v3_xrapm_actual",
    "v3_xrapm_blend50",
    "v3_xspm_actual",
)
V8_ALL10_ARMS: tuple[str, ...] = (*cons.CORE6_ARMS, *V8_XRAPM_ARMS)
V8_FAMBAL_WEIGHTS: dict[str, float] = {
    **{arm: 0.5 / len(cons.CORE6_ARMS) for arm in cons.CORE6_ARMS},
    **{arm: 0.5 / len(V8_XRAPM_ARMS) for arm in V8_XRAPM_ARMS},
}


def compute_season_schedule_features(
    pool: Sequence[Game],
) -> tuple[dict[int, float], dict[int, float]]:
    """Compute strictly causal day-by-day ``team_game_num`` and ``dens34_diff`` over ``pool``.

    Games on the same calendar date are scored using only strictly earlier regular-season games
    (``prior_day < g.day``), ensuring zero same-day leakage and deterministic day-level ordering.
    """
    ordered = sorted(pool, key=lambda g: (g.day, g.game_id))
    team_cnt: dict[tuple[int, str], int] = defaultdict(int)
    team_days: dict[tuple[int, str], list[int]] = defaultdict(list)
    gnum_map: dict[int, float] = {}
    dens34_map: dict[int, float] = {}

    for day_val, grp in groupby(ordered, key=lambda g: g.day):
        day_games = list(grp)
        d_ord = day_val.toordinal()
        for g in day_games:
            hc = team_cnt[(g.season, g.home_team)]
            ac = team_cnt[(g.season, g.away_team)]
            gnum_map[g.game_id] = 0.5 * float(hc + ac) + 1.0
            h34 = (
                1.0
                if sum(1 for d in team_days[(g.season, g.home_team)][-4:] if d_ord - 3 <= d < d_ord)
                >= 2
                else 0.0
            )
            a34 = (
                1.0
                if sum(1 for d in team_days[(g.season, g.away_team)][-4:] if d_ord - 3 <= d < d_ord)
                >= 2
                else 0.0
            )
            dens34_map[g.game_id] = a34 - h34
        for g in day_games:
            team_cnt[(g.season, g.home_team)] += 1
            team_cnt[(g.season, g.away_team)] += 1
            team_days[(g.season, g.home_team)].append(d_ord)
            team_days[(g.season, g.away_team)].append(d_ord)

    return gnum_map, dens34_map


def _load_panel_blocks_v8(
    panel_cache_dir: Path,
    xpts_by_yr: Mapping[int, Mapping[tuple[int, int], float]],
    seasons: Sequence[int],
    all_teams: Sequence[str],
) -> tuple[
    list[int],
    dict[int, int],
    dict[int, int],
    dict[tuple[int, int], tuple[Any, FloatArray, FloatArray, FloatArray, int]],
    dict[tuple[int, int], tuple[Any, FloatArray, FloatArray, FloatArray, int]],
    dict[int, tuple[Any, FloatArray, FloatArray, FloatArray, int]],
    set[tuple[int, int]],
]:
    """Load SHA-256-verified ``panel-cache-v2`` regular, hierarchical (Team+Player), and playoff blocks."""
    manifest_path = panel_cache_dir / "manifest.json"
    v4._verify_sha256(manifest_path, PANEL_CACHE_MANIFEST_SHA256)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    season_meta = manifest.get("seasons", {})

    yrs = sorted(int(y) for y in seasons)
    season_paths: dict[int, Path] = {}
    all_pid_set: set[int] = set()
    for yr in yrs:
        entry = season_meta.get(str(yr))
        if not isinstance(entry, dict):
            raise ValueError(f"missing panel-cache-v2 manifest entry for {yr}")
        p = panel_cache_dir / str(entry["file"])
        v4._verify_sha256(p, str(entry["sha256"]))
        season_paths[yr] = p
        z = np.load(p, allow_pickle=False)
        all_pid_set.update(int(x) for x in np.unique(z["seg_offense"]) if int(x) > 0)
        all_pid_set.update(int(x) for x in np.unique(z["seg_defense"]) if int(x) > 0)

    all_pids = sorted(all_pid_set)
    pid_to_idx = {p: i for i, p in enumerate(all_pids)}
    tm_to_idx = {t: i for i, t in enumerate(all_teams)}
    n_p = len(all_pids)
    n_tm = len(all_teams)
    dim = 2 * n_p + 9
    off_base, def_base = 9, 9 + n_p

    dim_h = 9 + 2 * n_tm + 2 * n_p
    tm_o_base, tm_d_base = 9, 9 + n_tm
    pl_o_base, pl_d_base = 9 + 2 * n_tm, 9 + 2 * n_tm + n_p

    lut = np.full(max(all_pids) + 1, -1, dtype=np.int64)
    for idx_p, pid_val in enumerate(all_pids):
        lut[pid_val] = idx_p

    reg_blocks: dict[tuple[int, int], tuple[Any, FloatArray, FloatArray, FloatArray, int]] = {}
    hier_blocks: dict[tuple[int, int], tuple[Any, FloatArray, FloatArray, FloatArray, int]] = {}
    po_blocks: dict[int, tuple[Any, FloatArray, FloatArray, FloatArray, int]] = {}
    starters: set[tuple[int, int]] = set()
    first_seen_mature: dict[int, int] = {}

    for yr in yrs:
        z = np.load(season_paths[yr], allow_pickle=False)
        reg = z["regular"].astype(bool)
        seg_pos_all = z["seg_possession"]
        seg_share_all = z["seg_share"]
        seg_off_all = z["seg_offense"]
        seg_def_all = z["seg_defense"]

        # 1. Playoff block (~regular), strictly prior completed seasons' possessions
        po_m = ~reg
        if np.any(po_m):
            ko_po = z["known_ord"][po_m].astype(np.int64)
            yl_po = z["y_luck_pp100"][po_m].astype(np.float64)
            ya_po = z["y_pp100"][po_m].astype(np.float64)
            yb_po = 0.5 * (yl_po + ya_po)
            ctx_po = z["context"][po_m].astype(np.float64)
            mc_po = np.abs(ctx_po[:, 1])
            p4_po = ctx_po[:, 4] > 0.5
            ot_po = ctx_po[:, 5] > 0.5
            lw_po = np.where(
                p4_po,
                1.0 / (1.0 + (mc_po / 14.0) ** 2),
                1.0 / (1.0 + (mc_po / 22.0) ** 2),
            )
            lw_po = np.where(ot_po, 1.0, lw_po)

            n_po = int(po_m.sum())
            po_idx = np.flatnonzero(po_m)
            o2n_po = np.full(len(reg), -1, dtype=np.int64)
            o2n_po[po_idx] = np.arange(n_po, dtype=np.int64)
            sp_po = o2n_po[seg_pos_all]
            keep_po = sp_po >= 0
            sp_po = sp_po[keep_po]
            sh_po = seg_share_all[keep_po].astype(np.float64)
            so_po_i = lut[seg_off_all[keep_po]]
            sd_po_i = lut[seg_def_all[keep_po]]

            rl_p: list[NDArray[np.int64]] = []
            cl_p: list[NDArray[np.int64]] = []
            vl_p: list[FloatArray] = []
            all_r_po = np.arange(n_po, dtype=np.int64)
            rl_p.append(all_r_po)
            cl_p.append(np.zeros(n_po, dtype=np.int64))
            vl_p.append(np.ones(n_po, dtype=np.float64))
            for c in range(8):
                nz = ctx_po[:, c] != 0.0
                rl_p.append(all_r_po[nz])
                cl_p.append(np.full(int(nz.sum()), 1 + c, dtype=np.int64))
                vl_p.append(ctx_po[nz, c])
            for j in range(5):
                mo = so_po_i[:, j] >= 0
                rl_p.append(sp_po[mo])
                cl_p.append(off_base + so_po_i[mo, j])
                vl_p.append(sh_po[mo])
                md = sd_po_i[:, j] >= 0
                rl_p.append(sp_po[md])
                cl_p.append(def_base + sd_po_i[md, j])
                vl_p.append(-sh_po[md])

            x_po = sparse.csr_matrix(
                (np.concatenate(vl_p), (np.concatenate(rl_p), np.concatenate(cl_p))),
                shape=(n_po, dim),
            )
            x_po_s = x_po.multiply(np.sqrt(lw_po)[:, None])
            po_blocks[yr] = (
                (x_po_s.T @ x_po_s).tocsr(),
                np.asarray(x_po.T @ (lw_po * yl_po)).ravel(),
                np.asarray(x_po.T @ (lw_po * ya_po)).ravel(),
                np.asarray(x_po.T @ (lw_po * yb_po)).ravel(),
                int(ko_po.max()) + 1,
            )

        # 2. Regular-season blocks (identical to v4._load_panel_blocks_3target)
        ko = z["known_ord"][reg].astype(np.int64)
        gc = z["game_code"][reg].astype(np.int64)
        pseq = z["possession_seq"][reg].astype(np.int64)
        y_luck = z["y_luck_pp100"][reg].astype(np.float64)
        y_act = z["y_pp100"][reg].astype(np.float64)
        ctx = z["context"][reg].astype(np.float64)
        mc = np.abs(ctx[:, 1])
        p4 = ctx[:, 4] > 0.5
        ot = ctx[:, 5] > 0.5
        lw = np.where(p4, 1.0 / (1.0 + (mc / 14.0) ** 2), 1.0 / (1.0 + (mc / 22.0) ** 2))
        lw = np.where(ot, 1.0, lw)

        xmap = xpts_by_yr.get(yr, {})
        sk_deltas = np.array(
            [xmap.get((int(gc[i]), int(pseq[i])), 0.0) for i in range(len(y_act))],
            dtype=np.float64,
        )
        y_blend = y_act + 0.5 * sk_deltas

        reg_idx = np.flatnonzero(reg)
        old_to_new = np.full(len(reg), -1, dtype=np.int64)
        old_to_new[reg_idx] = np.arange(len(reg_idx), dtype=np.int64)
        sp = old_to_new[seg_pos_all]
        keep = sp >= 0
        sp = sp[keep]
        sh = seg_share_all[keep].astype(np.float64)
        so = seg_off_all[keep]
        sd = seg_def_all[keep]

        first_seg = pseq[sp] == 1
        for g_code, o5, d5 in zip(
            gc[sp[first_seg]].tolist(),
            so[first_seg].tolist(),
            sd[first_seg].tolist(),
            strict=True,
        ):
            for p in o5:
                starters.add((int(g_code), int(p)))
            for p in d5:
                starters.add((int(g_code), int(p)))

        seg_mature = ko[sp] + 1
        for arr_p in (so, sd):
            for j in range(5):
                col_p = arr_p[:, j]
                order = np.argsort(col_p, kind="mergesort")
                sp_sorted = col_p[order]
                sm_sorted = seg_mature[order]
                uniq_p, starts = np.unique(sp_sorted, return_index=True)
                mins = np.minimum.reduceat(sm_sorted, starts)
                for p_val, m_val in zip(uniq_p.tolist(), mins.tolist(), strict=True):
                    prev = first_seen_mature.get(int(p_val))
                    if prev is None or int(m_val) < prev:
                        first_seen_mature[int(p_val)] = int(m_val)

        n_pos = len(y_luck)
        so_i = lut[so]
        sd_i = lut[sd]

        rows_list: list[NDArray[np.int64]] = []
        cols_list: list[NDArray[np.int64]] = []
        vals_list: list[FloatArray] = []
        for j in range(5):
            mo = so_i[:, j] >= 0
            rows_list.append(sp[mo])
            cols_list.append(off_base + so_i[mo, j])
            vals_list.append(sh[mo])
            md = sd_i[:, j] >= 0
            rows_list.append(sp[md])
            cols_list.append(def_base + sd_i[md, j])
            vals_list.append(-sh[md])

        all_r = np.arange(n_pos, dtype=np.int64)
        rows_list.append(all_r)
        cols_list.append(np.zeros(n_pos, dtype=np.int64))
        vals_list.append(np.ones(n_pos, dtype=np.float64))
        for c in range(8):
            nz = ctx[:, c] != 0.0
            rows_list.append(all_r[nz])
            cols_list.append(np.full(int(nz.sum()), 1 + c, dtype=np.int64))
            vals_list.append(ctx[nz, c])

        x_sp = sparse.csr_matrix(
            (np.concatenate(vals_list), (np.concatenate(rows_list), np.concatenate(cols_list))),
            shape=(n_pos, dim),
        )
        wk_ord = ko - ((ko - 1) % 7)
        for wk in np.unique(wk_ord).tolist():
            m = wk_ord == wk
            xw = x_sp[m]
            ww = lw[m]
            xw_sqrt = xw.multiply(np.sqrt(ww)[:, None])
            reg_blocks[(yr, int(wk))] = (
                (xw_sqrt.T @ xw_sqrt).tocsr(),
                np.asarray(xw.T @ (ww * y_luck[m])).ravel(),
                np.asarray(xw.T @ (ww * y_act[m])).ravel(),
                np.asarray(xw.T @ (ww * y_blend[m])).ravel(),
                int(ko[m].max()) + 1,
            )

        # 3. Current-season hierarchical (Team O/D + Player O/D) weekly blocks for warm+ seasons
        if yr >= v4.V4_WARM_FIRST_SEASON:
            off_t = z["offense_team"][reg]
            def_t = z["defense_team"][reg]
            ot_i = np.fromiter(
                (tm_to_idx.get(str(int(t)), -1) for t in off_t), dtype=np.int64, count=n_pos
            )
            dt_i = np.fromiter(
                (tm_to_idx.get(str(int(t)), -1) for t in def_t), dtype=np.int64, count=n_pos
            )
            if np.any(ot_i < 0) or np.any(dt_i < 0):
                raise ValueError(f"unmapped team ID in panel-cache-v2 for season {yr}")

            rh: list[NDArray[np.int64]] = [all_r]
            ch: list[NDArray[np.int64]] = [np.zeros(n_pos, dtype=np.int64)]
            vh: list[FloatArray] = [np.ones(n_pos, dtype=np.float64)]
            for c in range(8):
                nz = ctx[:, c] != 0.0
                rh.append(all_r[nz])
                ch.append(np.full(int(nz.sum()), 1 + c, dtype=np.int64))
                vh.append(ctx[nz, c])
            rh.append(all_r)
            ch.append(tm_o_base + ot_i)
            vh.append(np.ones(n_pos, dtype=np.float64))
            rh.append(all_r)
            ch.append(tm_d_base + dt_i)
            vh.append(-np.ones(n_pos, dtype=np.float64))
            for j in range(5):
                mo = so_i[:, j] >= 0
                rh.append(sp[mo])
                ch.append(pl_o_base + so_i[mo, j])
                vh.append(sh[mo])
                md = sd_i[:, j] >= 0
                rh.append(sp[md])
                ch.append(pl_d_base + sd_i[md, j])
                vh.append(-sh[md])

            x_h = sparse.csr_matrix(
                (np.concatenate(vh), (np.concatenate(rh), np.concatenate(ch))),
                shape=(n_pos, dim_h),
            )
            for wk in np.unique(wk_ord).tolist():
                m = wk_ord == wk
                xw = x_h[m]
                ww = lw[m]
                xw_sqrt = xw.multiply(np.sqrt(ww)[:, None])
                hier_blocks[(yr, int(wk))] = (
                    (xw_sqrt.T @ xw_sqrt).tocsr(),
                    np.asarray(xw.T @ (ww * y_luck[m])).ravel(),
                    np.asarray(xw.T @ (ww * y_act[m])).ravel(),
                    np.asarray(xw.T @ (ww * y_blend[m])).ravel(),
                    int(ko[m].max()) + 1,
                )

    return all_pids, pid_to_idx, first_seen_mature, reg_blocks, hier_blocks, po_blocks, starters


def compute_v8_xrapm_suite(
    pool: Sequence[Game],
    avail_games: Sequence[Game],
    minutes: Mapping[tuple[int, str], Mapping[int, float]],
    index: BoxIndex,
    data_root: Path,
    panel_cache_dir: Path,
    *,
    playoff_weights: Sequence[float] = (0.0, V8_PLAYOFF_WEIGHT),
    team_lam: float = V8_TEAM_LAM,
) -> tuple[
    dict[float, dict[str, FloatArray]],
    dict[float, dict[int, float]],
    dict[float, dict[int, float]],
    dict[str, object],
]:
    """Compute strictly-causal v8 hierarchical Team+Player xRAPM suite for one or more ``playoff_weights``."""
    pw_tuple = tuple(float(w) for w in playoff_weights)
    if not avail_games:
        empty_sl = {
            w: {arm: np.empty(0, dtype=np.float64) for arm in V8_XRAPM_ARMS} for w in pw_tuple
        }
        empty_m: dict[float, dict[int, float]] = {w: {} for w in pw_tuple}
        return empty_sl, empty_m, empty_m, {"games": 0}

    all_teams = sorted({g.home_team for g in pool} | {g.away_team for g in pool})
    n_tm = len(all_teams)

    last_season = max(g.season for g in avail_games)
    seasons = list(range(xrapm_base.XRAPM_FIRST_SEASON, last_season + 1))

    xpts_by_yr = v4._build_shooter_skill_xpts_deltas(data_root, seasons)
    (
        all_pids,
        pid_to_idx,
        first_seen,
        reg_blocks,
        hier_blocks,
        po_blocks,
        starters,
    ) = _load_panel_blocks_v8(panel_cache_dir, xpts_by_yr, seasons, all_teams)

    p_shots = xrapm_base.build_player_spatial_shots(data_root, seasons)
    birth_ord, draft_info, ncaa_by_pid, syn_by_pid_yr, matchup_map = (
        xrapm_base._load_auxiliary_priors(data_root, last_season)
    )
    events = xrapm_base._load_player_events(
        data_root, seasons, pid_to_idx, starters, p_shots, matchup_map
    )
    m_full = v4._load_full_matchups_11(data_root, last_season)
    pg_map = v7._load_audited_player_game(data_root, seasons)

    pool_warm = [g for g in pool if g.season >= v4.V4_WARM_FIRST_SEASON]
    by_wk: dict[tuple[int, int], list[int]] = defaultdict(list)
    for i, g in enumerate(pool_warm):
        by_wk[(g.season, g.week_monday_ord)].append(i)
    sorted_wks = sorted(by_wk.items())

    week_cutoffs = [
        (s, min(pool_warm[i].day.toordinal() for i in idxs)) for (s, _wk), idxs in sorted_wks
    ]
    train_cutoffs = [
        (yr, date(yr, 10, 1).toordinal())
        for yr in range(xrapm_base.XRAPM_SPM_FIRST_TRAIN, last_season + 1)
    ]
    all_cutoffs = train_cutoffs + week_cutoffs

    base_snaps = xrapm_base._build_causal_feature_snapshots(
        all_pids,
        pid_to_idx,
        first_seen,
        events,
        all_cutoffs,
        birth_ord,
        draft_info,
        ncaa_by_pid,
        syn_by_pid_yr,
    )
    snaps_65 = v4._append_unit_matchups_11(
        all_pids, pid_to_idx, base_snaps, events, all_cutoffs, m_full
    )
    del base_snaps
    feat_snaps = v7._append_audited_pg_5(
        all_pids, pid_to_idx, snaps_65, events, all_cutoffs, pg_map
    )
    del snaps_65

    n_p = len(all_pids)
    dim = 2 * n_p + 9
    off_base, def_base = 9, 9 + n_p
    pl_o_base, pl_d_base = 9 + 2 * n_tm, 9 + 2 * n_tm + n_p
    sorted_reg = sorted(reg_blocks.items())
    sorted_hier = sorted(hier_blocks.items())
    sorted_po = sorted(po_blocks.items())

    season_g: dict[int, Any] = {}
    season_hl: dict[int, FloatArray] = {}
    season_ha: dict[int, FloatArray] = {}
    season_hb: dict[int, FloatArray] = {}
    for yr in range(xrapm_base.XRAPM_SPM_FIRST_TRAIN, last_season):
        gy: Any = sparse.csr_matrix((dim, dim), dtype=np.float64)
        hly = np.zeros(dim, dtype=np.float64)
        hay = np.zeros(dim, dtype=np.float64)
        hby = np.zeros(dim, dtype=np.float64)
        for (y_, _wk), (gw, hlw, haw, hbw, _mm) in sorted_reg:
            if y_ == yr:
                gy = gy + gw
                hly += hlw
                hay += haw
                hby += hbw
        season_g[yr] = gy.tocsr()
        season_hl[yr] = hly
        season_ha[yr] = hay
        season_hb[yr] = hby

    spm_l: dict[int, tuple[FloatArray, FloatArray]] = {}
    spm_a: dict[int, tuple[FloatArray, FloatArray]] = {}
    spm_b: dict[int, tuple[FloatArray, FloatArray]] = {}
    for s in range(v4.V4_WARM_FIRST_SEASON, last_season + 1):
        spm_l[s] = xrapm_base._fit_xspm_weights_for_season(
            s, feat_snaps, season_g, season_hl, off_base, def_base
        )
        spm_a[s] = xrapm_base._fit_xspm_weights_for_season(
            s, feat_snaps, season_g, season_ha, off_base, def_base
        )
        spm_b[s] = xrapm_base._fit_xspm_weights_for_season(
            s, feat_snaps, season_g, season_hb, off_base, def_base
        )
    del season_g, season_hl, season_ha, season_hb

    av_idx_by_gid = {g.game_id: i for i, g in enumerate(avail_games)}
    n_av = len(avail_games)
    avail_slots: dict[float, dict[str, FloatArray]] = {
        w_po: {arm: np.zeros(n_av, dtype=np.float64) for arm in V8_XRAPM_ARMS} for w_po in pw_tuple
    }
    warm_v8_net: dict[float, dict[int, float]] = {w_po: {} for w_po in pw_tuple}
    warm_v8_od: dict[float, dict[int, float]] = {w_po: {} for w_po in pw_tuple}

    def _agg(m_dict: Mapping[int, float], r_map: Mapping[int, float], cold_v: float) -> float:
        return math.fsum((m / 48.0) * r_map.get(p, cold_v) for p, m in m_dict.items())

    for (season, _wk), idxs in sorted_wks:
        cutoff = min(pool_warm[i].day.toordinal() for i in idxs)
        f_mat, active_mask = feat_snaps[(season, cutoff)]
        act_idx = np.flatnonzero(active_mask)
        n_act = len(act_idx)
        f_act = f_mat[act_idx]

        priors: list[tuple[FloatArray, FloatArray]] = []
        for spm in (spm_l, spm_a, spm_b):
            po = f_act @ spm[season][0]
            pd = f_act @ spm[season][1]
            po = po - float(np.mean(po))
            pd = pd - float(np.mean(pd))
            priors.append((po, pd))

        xspm_act_vec = priors[1][0] + priors[1][1]
        xspm_act_map = {int(all_pids[act_idx[j]]): float(xspm_act_vec[j]) for j in range(n_act)}
        xspm_act_cold = float(np.percentile(xspm_act_vec, 15))

        keep_cols = np.concatenate(
            [np.arange(9, dtype=np.int64), off_base + act_idx, def_base + act_idx]
        )
        keep_h = np.concatenate(
            [np.arange(9 + 2 * n_tm, dtype=np.int64), pl_o_base + act_idx, pl_d_base + act_idx]
        )
        dim_ha = len(keep_h)
        p_idx_in_h = np.concatenate(
            [np.arange(9, dtype=np.int64), np.arange(9 + 2 * n_tm, dim_ha, dtype=np.int64)]
        )

        # Base regular-season + current-season hierarchical accumulation (w_po = 0)
        gh_base = np.zeros((dim_ha, dim_ha), dtype=np.float64)
        hl_base = np.zeros(dim_ha, dtype=np.float64)
        ha_base = np.zeros(dim_ha, dtype=np.float64)
        hb_base = np.zeros(dim_ha, dtype=np.float64)

        for (yr, _w), (gw, hlw, haw, hbw, max_m) in sorted_reg:
            if max_m > cutoff or yr >= season:
                continue
            age_s = season - yr
            if age_s < 0 or age_s > xrapm_base.XRAPM_MAX_SEASON_AGE:
                continue
            w = (xrapm_base.XRAPM_SEASON_DECAY**age_s) * (
                2.0 ** (-max(0, cutoff - max_m) / xrapm_base.XRAPM_DAY_HL)
            )
            g_sub = gw[keep_cols, :][:, keep_cols].tocoo()
            gh_base[p_idx_in_h[g_sub.row], p_idx_in_h[g_sub.col]] += w * g_sub.data
            hl_base[p_idx_in_h] += w * hlw[keep_cols]
            ha_base[p_idx_in_h] += w * haw[keep_cols]
            hb_base[p_idx_in_h] += w * hbw[keep_cols]

        for (yr, _w), (gw, hlw, haw, hbw, max_m) in sorted_hier:
            if yr != season or max_m > cutoff:
                continue
            w = 2.0 ** (-max(0, cutoff - max_m) / xrapm_base.XRAPM_DAY_HL)
            g_sub = gw[keep_h, :][:, keep_h].tocoo()
            gh_base[g_sub.row, g_sub.col] += w * g_sub.data
            hl_base += w * hlw[keep_h]
            ha_base += w * haw[keep_h]
            hb_base += w * hbw[keep_h]

        # Prior-season playoff accumulation (unit weight; scaled by w_po below)
        need_po = any(w_po > 0.0 for w_po in pw_tuple)
        if need_po:
            gh_po = np.zeros((dim_ha, dim_ha), dtype=np.float64)
            hl_po_acc = np.zeros(dim_ha, dtype=np.float64)
            ha_po_acc = np.zeros(dim_ha, dtype=np.float64)
            hb_po_acc = np.zeros(dim_ha, dtype=np.float64)
            for yr, (gpo, hlpo, hapo, hbpo, max_m) in sorted_po:
                if max_m > cutoff or yr >= season:
                    continue
                age_s = season - yr
                if age_s < 0 or age_s > xrapm_base.XRAPM_MAX_SEASON_AGE:
                    continue
                w = (xrapm_base.XRAPM_SEASON_DECAY**age_s) * (
                    2.0 ** (-max(0, cutoff - max_m) / xrapm_base.XRAPM_DAY_HL)
                )
                g_sub = gpo[keep_cols, :][:, keep_cols].tocoo()
                gh_po[p_idx_in_h[g_sub.row], p_idx_in_h[g_sub.col]] += w * g_sub.data
                hl_po_acc[p_idx_in_h] += w * hlpo[keep_cols]
                ha_po_acc[p_idx_in_h] += w * hapo[keep_cols]
                hb_po_acc[p_idx_in_h] += w * hbpo[keep_cols]

        pen = np.concatenate(
            [
                np.full(9, 10.0),
                np.full(2 * n_tm, float(team_lam)),
                np.full(n_act, xrapm_base.XRAPM_LAM_O),
                np.full(n_act, xrapm_base.XRAPM_LAM_D),
            ]
        )
        pen[0] = 1e-6

        for w_po in pw_tuple:
            if w_po > 0.0:
                lhs_wk = gh_base + w_po * gh_po + np.diag(pen)
                h_vecs = (
                    hl_base + w_po * hl_po_acc,
                    ha_base + w_po * ha_po_acc,
                    hb_base + w_po * hb_po_acc,
                )
            else:
                lhs_wk = gh_base + np.diag(pen)
                h_vecs = (hl_base, ha_base, hb_base)

            h_p: list[tuple[FloatArray, FloatArray]] = []
            h_t: list[tuple[FloatArray, FloatArray]] = []
            for h_vec, (po, pd) in zip(h_vecs, priors, strict=True):
                rhs_wk = h_vec.copy()
                rhs_wk[9 + 2 * n_tm : 9 + 2 * n_tm + n_act] += xrapm_base.XRAPM_LAM_O * po
                rhs_wk[9 + 2 * n_tm + n_act :] += xrapm_base.XRAPM_LAM_D * pd
                sol = v4._cho_solve_691(lhs_wk, rhs_wk)
                to = sol[9 : 9 + n_tm]
                td = sol[9 + n_tm : 9 + 2 * n_tm]
                to = to - float(np.mean(to))
                td = td - float(np.mean(td))
                ov = sol[9 + 2 * n_tm : 9 + 2 * n_tm + n_act]
                dv = sol[9 + 2 * n_tm + n_act :]
                ov = ov - float(np.mean(ov))
                dv = dv - float(np.mean(dv))
                h_p.append((ov, dv))
                h_t.append((to, td))

            (lo, ld), (ao, ad_), (bo, bd) = h_p
            (tlo, tld), (tao, tad), (tbo, tbd) = h_t

            p_maps = {
                "v3_xrapm_luck": (
                    {int(all_pids[act_idx[j]]): float((lo + ld)[j]) for j in range(n_act)},
                    float(np.percentile(lo + ld, 15)),
                ),
                "v3_xrapm_actual": (
                    {int(all_pids[act_idx[j]]): float((ao + ad_)[j]) for j in range(n_act)},
                    float(np.percentile(ao + ad_, 15)),
                ),
                "v3_xrapm_blend50": (
                    {int(all_pids[act_idx[j]]): float((bo + bd)[j]) for j in range(n_act)},
                    float(np.percentile(bo + bd, 15)),
                ),
            }
            t_maps = {
                "v3_xrapm_luck": {all_teams[j]: float(tlo[j] + tld[j]) for j in range(n_tm)},
                "v3_xrapm_actual": {all_teams[j]: float(tao[j] + tad[j]) for j in range(n_tm)},
                "v3_xrapm_blend50": {all_teams[j]: float(tbo[j] + tbd[j]) for j in range(n_tm)},
            }

            o_avg = (lo + ao + bo) / 3.0
            d_avg = (ld + ad_ + bd) / 3.0
            to_avg = (tlo + tao + tbo) / 3.0
            td_avg = (tld + tad + tbd) / 3.0
            om = {int(all_pids[act_idx[j]]): float(o_avg[j]) for j in range(n_act)}
            co = float(np.percentile(o_avg, 15))
            dm = {int(all_pids[act_idx[j]]): float(d_avg[j]) for j in range(n_act)}
            cd = float(np.percentile(d_avg, 15))
            tm_o = {all_teams[j]: float(to_avg[j]) for j in range(n_tm)}
            tm_d = {all_teams[j]: float(td_avg[j]) for j in range(n_tm)}

            for i in idxs:
                g = pool_warm[i]
                if g.game_id in av_idx_by_gid:
                    hm: Mapping[int, float] = minutes[(g.game_id, g.home_team)]
                    am: Mapping[int, float] = minutes[(g.game_id, g.away_team)]
                    ai = av_idx_by_gid[g.game_id]
                    for arm in ("v3_xrapm_luck", "v3_xrapm_actual", "v3_xrapm_blend50"):
                        mp, cl = p_maps[arm]
                        tm_diff = t_maps[arm][g.home_team] - t_maps[arm][g.away_team]
                        avail_slots[w_po][arm][ai] = (_agg(hm, mp, cl) - _agg(am, mp, cl)) + tm_diff
                    avail_slots[w_po]["v3_xspm_actual"][ai] = _agg(
                        hm, xspm_act_map, xspm_act_cold
                    ) - _agg(am, xspm_act_map, xspm_act_cold)
                else:
                    hm = project_minutes(index, g.season, g.home_team, g.day).minutes
                    am = project_minutes(index, g.season, g.away_team, g.day).minutes
                ho = _agg(hm, om, co) + tm_o[g.home_team]
                ao_ = _agg(am, om, co) + tm_o[g.away_team]
                hd = _agg(hm, dm, cd) + tm_d[g.home_team]
                ad__ = _agg(am, dm, cd) + tm_d[g.away_team]
                warm_v8_net[w_po][g.game_id] = (ho + hd) - (ao_ + ad__)
                warm_v8_od[w_po][g.game_id] = (ho - ao_) - (hd - ad__)

    for w_po, arm_dict in avail_slots.items():
        for arm, arr in arm_dict.items():
            if not np.isfinite(arr).all():
                raise ValueError(f"nonfinite v8 xRAPM slot diffs for w_po={w_po}, arm={arm}")

    audit: dict[str, object] = {
        "version": V8_VERSION,
        "seasons_loaded": seasons,
        "players_total": n_p,
        "teams_total": n_tm,
        "events_loaded": len(events),
        "weeks_solved": len(sorted_wks),
        "playoff_seasons_loaded": sorted(po_blocks.keys()),
        "n_spm_features": 70,
        "audited_pg_seasons": [yr for yr in seasons if yr in v7.AUDITED_PG_SHA256],
        "team_lam": float(team_lam),
        "lam_o": xrapm_base.XRAPM_LAM_O,
        "lam_d": xrapm_base.XRAPM_LAM_D,
        "playoff_weights": list(pw_tuple),
    }
    return avail_slots, warm_v8_net, warm_v8_od, audit


def fit_het_platt_multi(
    pred: FloatArray,
    wins: FloatArray,
    z_mat: FloatArray,
    *,
    l2_c: float = V8_HET_PLATT_L2,
    clip_scale: float = V8_HET_PLATT_CLIP,
    gtol: float = V8_HET_PLATT_GTOL,
    ftol: float = V8_HET_PLATT_FTOL,
    grad_tol: float = V8_HET_PLATT_GRAD_TOL,
) -> tuple[float, float, FloatArray]:
    """Fit hardened multi-factor heteroskedastic Platt ``lg = a + b * pred * exp(-clip*tanh(z@c/clip))``."""
    if z_mat.ndim != 2 or z_mat.shape[0] != len(pred):
        raise ValueError("z_mat must be 2D aligned with pred")
    k_var = z_mat.shape[1]

    def obj_and_grad(theta: FloatArray) -> tuple[float, FloatArray]:
        a = float(theta[0])
        b = float(theta[1])
        c = theta[2:]
        u = (z_mat @ c) / clip_scale
        th = np.tanh(u)
        scale = np.exp(-clip_scale * th)
        lg = a + b * pred * scale
        nll = float(np.sum(np.logaddexp(0.0, lg) - wins * lg)) + l2_c * float(np.dot(c, c))
        p_hat = 1.0 / (1.0 + np.exp(-np.clip(lg, -35.0, 35.0)))
        diff = p_hat - wins
        ga = float(np.sum(diff))
        gb = float(np.sum(diff * pred * scale))
        sech2 = 1.0 - th * th
        gc = (z_mat.T @ (diff * (-b * pred * scale * sech2))) + 2.0 * l2_c * c
        return nll, np.concatenate(([ga, gb], gc))

    x0 = np.array([0.0, 0.14, *([0.0] * k_var)], dtype=np.float64)
    bounds: list[tuple[float | None, float | None]] = [(None, None), (1e-4, 5.0)] + [
        (-1.0, 1.0)
    ] * k_var
    res = minimize(
        obj_and_grad,
        x0=x0,
        jac=True,
        method="L-BFGS-B",
        bounds=bounds,
        options={"maxiter": 250, "ftol": ftol, "gtol": gtol},
    )
    a, b = float(res.x[0]), float(res.x[1])
    c_vec = np.asarray(res.x[2:], dtype=np.float64)
    max_grad = float(np.max(np.abs(res.jac))) if res.jac is not None else float("inf")
    if (not res.success and max_grad > grad_tol) or not (
        math.isfinite(a) and math.isfinite(b) and b > 0.0 and np.isfinite(c_vec).all()
    ):
        raise ValueError(
            f"multi-factor HetPlatt optimization failed: {res.message} (max|grad|={max_grad:.3e})"
        )
    return a, b, c_vec


def apply_het_platt_multi(
    pred: FloatArray,
    z_mat: FloatArray,
    params: tuple[float, float, FloatArray],
    *,
    clip_scale: float = V8_HET_PLATT_CLIP,
) -> FloatArray:
    """Apply multi-factor heteroskedastic Platt parameters ``(a, b, c_vec)`` to predictions."""
    a, b, c_vec = params
    bounded = clip_scale * np.tanh((z_mat @ c_vec) / clip_scale)
    scale = np.exp(-bounded)
    lg = np.clip(a + b * pred * scale, -35.0, 35.0)
    return np.clip(1.0 / (1.0 + np.exp(-lg)), 1e-6, 1.0 - 1e-6)


def fit_v8_consensus_head(
    pool: Sequence[Game],
    panel_avail: Panel,
    cons_net: Mapping[int, float],
    lc_xortg_net: Mapping[int, float],
    *,
    warm_v8_net: Mapping[int, float],
    warm_v8_od_asym: Mapping[int, float],
    lt_out_diff: Mapping[int, float],
    new_tm_diff: Mapping[int, float],
    gnum_map: Mapping[int, float],
    dens34_diff: Mapping[int, float],
    avail_first_season: int = v6.V6_AVAIL_FIRST_SEASON,
    od_penalty: float = v4.V4_OD_PENALTY,
    lt_out_penalty: float = v6.V6_LT_OUT_PENALTY,
    early_tau: float = V8_EARLY_TAU,
    early_penalty: float = V8_PENALTY_EARLY,
    dens34_penalty: float = V8_PENALTY_3IN4,
) -> dict[int, Forecast]:
    """Fit v8 unified consensus head (21 Stage-1 cols + LC xORTG Stage 2 + HetPlatt3)."""
    n = len(pool)
    if n == 0:
        raise ValueError("empty game pool")

    y = np.array([g.margin for g in pool], dtype=np.float64)
    known = np.array([g.known_ord for g in pool], dtype=np.int64)
    days = np.array([g.day.toordinal() for g in pool], dtype=np.int64)
    years = np.array([g.season for g in pool], dtype=np.int64)
    wins = (y > 0.0).astype(np.float64)

    x_rows = np.empty((n, 21), dtype=np.float64)
    z_var = np.zeros((n, 3), dtype=np.float64)

    for i, g in enumerate(pool):
        if g.season >= DEV[0]:
            nd = float(cons_net[g.game_id])
        elif g.season >= v4.V4_WARM_FIRST_SEASON:
            nd = float(warm_v8_net[g.game_id])
        else:
            nd = float(cons_net[g.game_id])
        pace_dev = float(g.pace_rolling) - v2.PACE_CENTER
        home_ind = 0.0 if g.neutral else 1.0
        lost_30 = largest_30 = lt_30 = 0.0
        hca_inj_c = b2b_lost = new_tm = 0.0
        is_avail = False
        if g.season >= avail_first_season and g.game_id in panel_avail:
            h_w, a_w = panel_avail[g.game_id]
            if h_w.reason == "reported" or a_w.reason == "reported":
                is_avail = True
                lost_30 = (a_w.lost - h_w.lost) / 30.0
                largest_30 = (a_w.largest - h_w.largest) / 30.0
                lt_30 = float(lt_out_diff.get(g.game_id, 0.0))
                z_var[i, 0] = float(h_w.lost + a_w.lost) / 100.0
                hca_inj_c = home_ind * (float(h_w.lost + a_w.lost) - v7.V7_HCA_INJ_CENTER) / 100.0
                b2b_lost = (
                    float(g.b2b_away) * float(a_w.lost) - float(g.b2b_home) * float(h_w.lost)
                ) / 30.0
                new_tm = float(new_tm_diff.get(g.game_id, 0.0))

        gn = float(gnum_map[g.game_id])
        early_nd = nd * math.exp(-(gn - 1.0) / early_tau)
        d34 = float(dens34_diff[g.game_id])
        z_var[i, 1] = max(0.0, (gn - V8_LATE_START_GAME) / V8_LATE_SPAN_GAMES)
        z_var[i, 2] = pace_dev / V8_PACE_SCALE

        od_val = float(warm_v8_od_asym[g.game_id]) if g.season >= v4.V4_WARM_FIRST_SEASON else 0.0
        x_rows[i] = (
            1.0,
            nd,
            home_ind,
            float(g.rest_diff_cap3),
            float(g.b2b_home),
            float(g.b2b_away),
            float(g.travel_away_log1p_km),
            float(g.tz_shift_away),
            float(g.altitude_flag),
            pace_dev,
            nd * pace_dev / 100.0,
            nd if is_avail else 0.0,
            lost_30,
            largest_30,
            od_val,
            lt_30,
            hca_inj_c,
            b2b_lost,
            new_tm,
            early_nd,
            d34,
        )

    if not np.isfinite(x_rows).all() or not np.isfinite(z_var).all():
        raise ValueError("nonfinite design or variance matrix in v8 consensus head")

    pen = np.diag(
        np.array(
            [
                1e-6,
                10.0,
                10.0,
                100.0,
                100.0,
                100.0,
                100.0,
                100.0,
                100.0,
                100.0,
                10.0,
                cons.PENALTY_ND_AVAIL_ERA,
                cons.PENALTY_ABSENCE,
                cons.PENALTY_ABSENCE,
                float(od_penalty),
                float(lt_out_penalty),
                v7.V7_PENALTY_HCA_INJ,
                v7.V7_PENALTY_B2B_LOST,
                v7.V7_PENALTY_NEW_TM,
                float(early_penalty),
                float(dens34_penalty),
            ],
            dtype=np.float64,
        )
    )

    pred1 = np.empty(n, dtype=np.float64)
    for (season, _), grp in groupby(
        range(n), key=lambda i: (pool[i].season, pool[i].week_monday_ord)
    ):
        idx = list(grp)
        cutoff = int(days[idx[0]])
        tr = (years <= season) & (known < cutoff)
        if int(np.count_nonzero(tr)) < v2.MIN_TRAIN_GAMES:
            pred1[idx] = x_rows[idx, 1] * 0.99 + 2.0 * x_rows[idx, 2]
            continue
        x_tr = x_rows[tr]
        beta = v4._cho_solve_691(x_tr.T @ x_tr + pen, x_tr.T @ y[tr])
        pred1[idx] = x_rows[idx] @ beta

    pred = pred1.copy()
    pool_ids = {g.game_id for g in pool}
    if lc_xortg_net.keys() != pool_ids:
        raise ValueError("lc_xortg_net keys must match pool exactly")
    lc_col = np.array([float(lc_xortg_net[g.game_id]) for g in pool], dtype=np.float64)
    if not np.isfinite(lc_col).all():
        raise ValueError("nonfinite LC xORTG column")
    for (season, _), grp in groupby(
        range(n), key=lambda i: (pool[i].season, pool[i].week_monday_ord)
    ):
        if season < 2013:
            continue
        idx = list(grp)
        cutoff = int(days[idx[0]])
        tr = (years >= 2013) & (years <= season) & (known < cutoff)
        if int(np.count_nonzero(tr)) < 50:
            continue
        x2 = lc_col[tr]
        denom = float(np.dot(x2, x2)) + cons.PENALTY_LC_XORTG
        b2 = float(np.dot(x2, y[tr] - pred1[tr])) / denom
        pred[idx] = pred1[idx] + b2 * lc_col[idx]

    prob = np.empty(n, dtype=np.float64)
    for (season, _), grp in groupby(
        range(n), key=lambda i: (pool[i].season, pool[i].week_monday_ord)
    ):
        idx = list(grp)
        cutoff = int(days[idx[0]])
        cal = (years < season) & (known < cutoff)
        if int(np.count_nonzero(cal)) < v2.MIN_CALIBRATION_GAMES:
            prob[idx] = v2.win_prob_phi(pred[idx], v2.FALLBACK_SIGMA)
            continue
        params = fit_het_platt_multi(pred[cal], wins[cal], z_var[cal])
        prob[idx] = apply_het_platt_multi(pred[idx], z_var[idx], params)

    forecasts = {g.game_id: Forecast(float(pred[i]), float(prob[i])) for i, g in enumerate(pool)}
    require_keys(pool, forecasts)
    return forecasts
