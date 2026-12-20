"""Issue #746 M12 v3-xRAPM-v5: Age-Adaptive Prime-Horizon xRAPM & Competitive-Leverage Return-EB-v4.

Strictly-causal upgrades over #744 (`sub13_v4`):
  1. ``return_eb_v4_minutes``: weights strictly-prior conditional player minutes (`dt < g.day`)
     by competitive leverage ``1 / (1 + (|margin| / 16.0)^2)`` so blowout garbage time does not
     depress starters' projected minutes or inflate bench scrubs.
  2. ``compute_v5_xrapm_suite``: extends #744's 65-feature 3-target `v3-xRAPM-v4` with
     slow prime-horizon temporal decay (`day_hl = 3200.0`, `season_decay = 0.97`) and
     age-adaptive prior shrinkage (`prime_mult = 0.25` for `23.5 <= age <= 31.0`, higher
     shrinkage toward fast-updating `xSPM` for young risers `< 23.5` and aging vets `> 31.0`).

Uses only `#691`-compliant `numpy.linalg.cholesky` + `scipy.linalg.solve_triangular` via
`sub13_v4._cho_solve_691`, and reuses every SHA-256-verified loader from `sub13_v4` / `sub13_xrapm`.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Mapping, Sequence
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray
from scipy import sparse  # type: ignore[import-untyped]

from bil.data.sub13_reports import Report
from bil.evaluation.sub13_rotation import Game
from bil.evaluation.sub13_workload import Panel
from bil.models import sub13_consensus as cons
from bil.models import sub13_v4 as v4
from bil.models import sub13_xrapm as xrapm_base
from bil.models.availability_minutes import WEIGHTS as BASE_WEIGHTS
from bil.models.availability_minutes import _earlier
from bil.models.team_outcomes import TEAM_MINUTES, BoxIndex, project_minutes

FloatArray = NDArray[np.float64]

V5_VERSION = "sub13-v5-issue-746-v1"
V5_BLOWOUT_SCALE = 16.0
V5_DEFAULT_MARGIN = 10.0

V5_DAY_HL = 3200.0
V5_SEASON_DECAY = 0.97
V5_PRIME_MULT = 0.25
V5_YOUNG_AGE = 23.5
V5_YOUNG_SLOPE = 4.0
V5_OLD_AGE = 31.0
V5_OLD_SLOPE = 3.5
V5_OLD_CAP_YEARS = 6.0

V5_FAMBAL50_WEIGHTS: dict[str, float] = dict(v4.V4_FAMBAL_WEIGHTS)
V5_FAMBAL60_WEIGHTS: dict[str, float] = {
    **{arm: 0.40 / len(cons.CORE6_ARMS) for arm in cons.CORE6_ARMS},
    "v3_xrapm_luck": 0.18,
    "v3_xrapm_actual": 0.18,
    "v3_xrapm_blend50": 0.12,
    "v3_xspm_prior": 0.12,
}


def competitive_leverage_weight(abs_margin: float, scale: float = V5_BLOWOUT_SCALE) -> float:
    """Smooth competitive-leverage weight ``1 / (1 + (|margin| / scale)^2)``."""
    if scale <= 0.0 or not math.isfinite(scale):
        raise ValueError("scale must be positive and finite")
    m = abs(float(abs_margin))
    return 1.0 / (1.0 + (m / scale) ** 2)


def age_adaptive_lambda_multipliers(
    all_pids: Sequence[int],
    birth_ord: Mapping[int, int],
    cutoff_ord: int,
    *,
    prime_mult: float = V5_PRIME_MULT,
    young_age: float = V5_YOUNG_AGE,
    young_slope: float = V5_YOUNG_SLOPE,
    old_age: float = V5_OLD_AGE,
    old_slope: float = V5_OLD_SLOPE,
    old_cap_years: float = V5_OLD_CAP_YEARS,
) -> FloatArray:
    """Compute per-player age-adaptive prior-shrinkage multipliers at ``cutoff_ord``.

    - Young players (``age < young_age``): ``1.0 + young_slope * (young_age - age) / 4.0``.
    - Aging veterans (``age > old_age``): ``1.0 + old_slope * min(old_cap_years, age - old_age) / 5.0``.
    - Prime players (``young_age <= age <= old_age``): ``prime_mult``.
    - Missing birthdate: ``1.0`` (conservative default).
    """
    if prime_mult <= 0.0 or not math.isfinite(prime_mult):
        raise ValueError("prime_mult must be positive and finite")
    mult = np.ones(len(all_pids), dtype=np.float64)
    for i, pid in enumerate(all_pids):
        bo = birth_ord.get(pid)
        if bo is None:
            continue
        age = (cutoff_ord - bo) / 365.25
        if age < young_age:
            mult[i] = 1.0 + young_slope * max(0.0, young_age - age) / 4.0
        elif age > old_age:
            mult[i] = 1.0 + old_slope * min(old_cap_years, age - old_age) / 5.0
        else:
            mult[i] = prime_mult
    return mult


def return_eb_v4_minutes(
    games: Sequence[Game],
    panel: Panel,
    reports: Mapping[int, Report],
    index: BoxIndex,
    reason_map: Mapping[tuple[int, int], str],
    game_abs_margins: Mapping[str, float],
    *,
    blowout_scale: float = V5_BLOWOUT_SCALE,
    cap: float = v4.V4_CAP_MINUTES,
    prior_n: float = cons.EB_PRIOR_N,
    reason_shrink_n0: float = v4.V4_REASON_SHRINK_N0,
) -> tuple[dict[tuple[int, str], dict[int, float]], dict[str, Any]]:
    """Compute strictly walk-forward Return-EB-v4 projected minutes with blowout deweighting.

    Identical to ``return_eb_v3_minutes`` except strictly-prior positive-minute observations
    (``dt < g.day``) are weighted by ``1 / (1 + (|margin| / blowout_scale)^2)`` when forming
    both ``cond_m`` (last 5 positive team games) and recovery averages (last 10 cross-team
    positive regular-season games).
    """
    if prior_n <= 0.0 or not math.isfinite(prior_n):
        raise ValueError("prior_n must be positive and finite")
    if reason_shrink_n0 <= 0.0 or not math.isfinite(reason_shrink_n0):
        raise ValueError("reason_shrink_n0 must be positive and finite")
    if blowout_scale <= 0.0 or not math.isfinite(blowout_scale):
        raise ValueError("blowout_scale must be positive and finite")

    # Pre-index normalized prior regular-season player minutes + leverage weight sorted by date.
    player_hist_all: dict[int, list[tuple[date, float, float]]] = defaultdict(list)
    for (_s_yr, tm), tlist in index.team_games.items():
        for dt, gid_s in tlist:
            if not gid_s.startswith("002"):
                continue
            mp = index.minutes.get((gid_s, tm), {})
            tot = math.fsum(mp.values())
            if tot > 0.0:
                w_g = competitive_leverage_weight(
                    game_abs_margins.get(gid_s, V5_DEFAULT_MARGIN), blowout_scale
                )
                for p, m in mp.items():
                    player_hist_all[p].append((dt, m * TEAM_MINUTES / tot, w_g))
    for p in player_hist_all:
        player_hist_all[p].sort(key=lambda x: x[0])

    base_counts = {s: float(prior_n) for s in cons.EB_STATUSES}
    base_plays = {s: float(prior_n) * BASE_WEIGHTS[s] for s in cons.EB_STATUSES}
    sub_counts: dict[tuple[str, str], float] = defaultdict(float)
    sub_plays: dict[tuple[str, str], float] = defaultdict(float)

    by_day: dict[int, list[Game]] = defaultdict(list)
    for g in games:
        by_day[g.day.toordinal()].append(g)

    matured_queue: dict[int, list[tuple[str, str, float]]] = defaultdict(list)
    minutes_out: dict[tuple[int, str], dict[int, float]] = {}
    recovered_total = 0
    dnp_suppressed_total = 0

    for day_ord in sorted(by_day):
        for k_ord in sorted(k for k in matured_queue if k < day_ord):
            for st, bkt, played in matured_queue.pop(k_ord):
                base_counts[st] += 1.0
                base_plays[st] += played
                if bkt:
                    sub_counts[(st, bkt)] += 1.0
                    sub_plays[(st, bkt)] += played

        cur_base = {s: base_plays[s] / base_counts[s] for s in cons.EB_STATUSES}

        def play_prob(st: str, bkt: str) -> float:
            if st == "out":
                return 0.0
            if st == "available":
                return 1.0
            p0 = float(cur_base[st])
            if not bkt:
                return p0
            c = sub_counts.get((st, bkt), 0.0)
            pl = sub_plays.get((st, bkt), 0.0)
            return float((pl + reason_shrink_n0 * p0) / (c + reason_shrink_n0))

        for g in by_day[day_ord]:
            if g.game_id not in panel:
                raise ValueError(f"missing panel entry for game {g.game_id}")
            rep = reports.get(g.game_id)
            home_w, away_w = panel[g.game_id]
            for team, side_w in ((g.home_team, home_w), (g.away_team, away_w)):
                base_p39 = side_w.minutes["pure39"]
                statuses = (
                    rep.team_statuses(team) if (rep and side_w.reason == "reported") else None
                )
                if statuses is None:
                    minutes_out[(g.game_id, team)] = dict(side_w.minutes["return"])
                    continue
                if rep is not None and (
                    rep.day != g.day or (rep.published and rep.published > rep.origin)
                ):
                    raise ValueError(f"invalid report clock for game {g.game_id}")

                earlier = _earlier(index, g.season, team, g.day) or _earlier(
                    index, g.season - 1, team, g.day
                )
                lines = [index.minutes.get((gid_s, team), {}) for _, gid_s in earlier]
                totals = [math.fsum(ln.values()) for ln in lines]
                prior_reps = [reports.get(int(gid_s)) for _, gid_s in earlier]
                prior_lw = [
                    competitive_leverage_weight(
                        game_abs_margins.get(gid_s, V5_DEFAULT_MARGIN), blowout_scale
                    )
                    for _, gid_s in earlier
                ]

                cand_base: dict[int, float] = dict(base_p39)
                recent_out_pids: set[int] = set()
                for pr in prior_reps[-3:]:
                    if pr is not None:
                        psts = pr.team_statuses(team)
                        if psts:
                            for pid_r, st_r in psts.items():
                                if st_r == "out":
                                    recent_out_pids.add(pid_r)
                listed_active = {p for p, st in statuses.items() if st in cons.EB_STATUSES}
                for pid_r in sorted((recent_out_pids | listed_active) - set(cand_base)):
                    if statuses.get(pid_r) == "out":
                        continue
                    ph = [
                        (m, w_g)
                        for dt, m, w_g in player_hist_all.get(pid_r, [])
                        if dt < g.day and (g.day - dt).days <= v4.V4_RECOVER_MAX_DAYS
                    ]
                    if ph:
                        rec = ph[-10:]
                        w_sum = math.fsum(w_g for _, w_g in rec)
                        est_m = math.fsum(m * w_g for m, w_g in rec) / w_sum
                        if est_m >= v4.V4_RECOVER_MIN_AVG:
                            cand_base[pid_r] = est_m * v4.V4_RECOVER_RAMP
                            recovered_total += 1

                weights: dict[int, float] = {}
                for pid, baseline_m in cand_base.items():
                    hist_m = [
                        ln.get(pid, 0.0) * TEAM_MINUTES / tot
                        for ln, tot in zip(lines, totals, strict=True)
                    ]
                    pos_pairs = [
                        (m, w_g) for m, w_g in zip(hist_m, prior_lw, strict=True) if m > 0.0
                    ][-5:]
                    if pos_pairs:
                        pw_sum = math.fsum(w_g for _, w_g in pos_pairs)
                        cond_m = math.fsum(m * w_g for m, w_g in pos_pairs) / pw_sum
                    else:
                        cond_m = baseline_m

                    st_cur = statuses.get(pid)
                    bkt = (
                        reason_map.get((g.game_id, pid), "injury")
                        if st_cur in cons.EB_STATUSES
                        else ""
                    )

                    if pid not in base_p39:
                        fac = play_prob(st_cur, bkt) if st_cur is not None else 1.0
                        weights[pid] = baseline_m * fac
                        continue

                    recent_zero = 0.0 in hist_m[-3:]
                    if recent_zero and st_cur is None:
                        was_listed_recent = False
                        for pr, m_val in zip(prior_reps[-3:], hist_m[-3:], strict=True):
                            if m_val == 0.0 and pr is not None:
                                psts = pr.team_statuses(team)
                                if psts and pid in psts:
                                    was_listed_recent = True
                                    break
                        is_returner = was_listed_recent
                        if not is_returner:
                            dnp_suppressed_total += 1
                    else:
                        is_returner = recent_zero

                    if st_cur is not None or is_returner:
                        fac = play_prob(st_cur, bkt) if st_cur is not None else 1.0
                        weights[pid] = (0.75 * cond_m + 0.25 * baseline_m) * fac
                    elif hist_m:
                        act = 0.5 * sum(m > 0.0 for m in hist_m) / len(hist_m) + 0.5 * sum(
                            m > 0.0 for m in hist_m[-3:]
                        ) / len(hist_m[-3:])
                        weights[pid] = 0.75 * cond_m * act + 0.25 * baseline_m
                    else:
                        weights[pid] = baseline_m

                alloc = v4.allocate_capped(weights, cap=cap)
                minutes_out[(g.game_id, team)] = (
                    alloc if alloc is not None else dict(side_w.minutes["return"])
                )

                actual = index.minutes.get((g.game_id_str, team), {})
                if actual:
                    for pid, st in statuses.items():
                        if st in cons.EB_STATUSES:
                            bkt = reason_map.get((g.game_id, pid), "injury")
                            matured_queue[g.known_ord].append(
                                (st, bkt, 1.0 if actual.get(pid, 0.0) > 0.0 else 0.0)
                            )

    audit = {
        "cap_minutes": cap,
        "blowout_scale": blowout_scale,
        "recovered_player_games": recovered_total,
        "dnp_cd_suppressed": dnp_suppressed_total,
        "final_base_rates": {s: base_plays[s] / base_counts[s] for s in cons.EB_STATUSES},
    }
    return minutes_out, audit


def compute_v5_xrapm_suite(
    pool: Sequence[Game],
    avail_games: Sequence[Game],
    avail_minutes: Mapping[tuple[int, str], Mapping[int, float]],
    index_warm: BoxIndex,
    data_root: Path,
    panel_cache_dir: Path,
    *,
    day_hl: float = V5_DAY_HL,
    season_decay: float = V5_SEASON_DECAY,
    max_season_age: int | None = None,
    prime_mult: float = V5_PRIME_MULT,
    young_age: float = V5_YOUNG_AGE,
    young_slope: float = V5_YOUNG_SLOPE,
    old_age: float = V5_OLD_AGE,
    old_slope: float = V5_OLD_SLOPE,
    old_cap_years: float = V5_OLD_CAP_YEARS,
) -> tuple[
    dict[str, FloatArray],
    dict[int, float],
    dict[int, float],
    dict[str, object],
]:
    """Compute strictly-causal Age-Adaptive Prime-Horizon v3-xRAPM-v5 suite across 2016..last_season.

    Exact structural generalization of ``sub13_v4.compute_v4_xrapm_suite`` (identical context ridge
    ``1e-6 / 10.0``, active-player weekly solve, 15th-percentile net cold priors, ``/ 48.0``
    aggregation, and nonfinite check), differing only in ``day_hl``, ``season_decay``,
    ``max_season_age`` (``None`` = uncapped from 2014-15), and per-player age-adaptive lambda
    multipliers. Passing ``day_hl=700.0, season_decay=0.80, max_season_age=6, prime_mult=1.0,
    young_slope=0.0, old_slope=0.0`` reproduces ``compute_v4_xrapm_suite`` identically.
    """
    if not avail_games:
        empty = {arm: np.empty(0, dtype=np.float64) for arm in v4.V4_XRAPM_ARMS}
        return empty, {}, {}, {"games": 0}

    last_season = max(g.season for g in avail_games)
    seasons = list(range(xrapm_base.XRAPM_FIRST_SEASON, last_season + 1))

    xpts_by_yr = v4._build_shooter_skill_xpts_deltas(data_root, seasons)
    all_pids, pid_to_idx, first_seen, blocks, starters = v4._load_panel_blocks_3target(
        panel_cache_dir, xpts_by_yr, seasons
    )
    p_shots = xrapm_base.build_player_spatial_shots(data_root, seasons)
    birth_ord, draft_info, ncaa_by_pid, syn_by_pid_yr, matchup_map = (
        xrapm_base._load_auxiliary_priors(data_root, last_season)
    )
    events = xrapm_base._load_player_events(
        data_root, seasons, pid_to_idx, starters, p_shots, matchup_map
    )
    m_full = v4._load_full_matchups_11(data_root, last_season)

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
    feat_snaps = v4._append_unit_matchups_11(
        all_pids, pid_to_idx, base_snaps, events, all_cutoffs, m_full
    )
    del base_snaps

    n_p = len(all_pids)
    dim = 2 * n_p + 9
    off_base, def_base = 9, 9 + n_p
    sorted_blocks = sorted(blocks.items())

    season_g: dict[int, Any] = {}
    season_hl: dict[int, FloatArray] = {}
    season_ha: dict[int, FloatArray] = {}
    season_hb: dict[int, FloatArray] = {}
    for yr in range(xrapm_base.XRAPM_SPM_FIRST_TRAIN, last_season):
        gy: Any = sparse.csr_matrix((dim, dim), dtype=np.float64)
        hly = np.zeros(dim, dtype=np.float64)
        hay = np.zeros(dim, dtype=np.float64)
        hby = np.zeros(dim, dtype=np.float64)
        for (y_, _wk), (gw, hlw, haw, hbw, _mm) in sorted_blocks:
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
    avail_slots = {arm: np.zeros(n_av, dtype=np.float64) for arm in v4.V4_XRAPM_ARMS}
    warm_v5_net: dict[int, float] = {}
    warm_v5_od_asym: dict[int, float] = {}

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

        keep_cols = np.concatenate(
            [np.arange(9, dtype=np.int64), off_base + act_idx, def_base + act_idx]
        )
        dim_a = len(keep_cols)
        g_acc = np.zeros((dim_a, dim_a), dtype=np.float64)
        hl_acc = np.zeros(dim_a, dtype=np.float64)
        ha_acc = np.zeros(dim_a, dtype=np.float64)
        hb_acc = np.zeros(dim_a, dtype=np.float64)

        for (yr, _w), (gw, hlw, haw, hbw, max_m) in sorted_blocks:
            if max_m > cutoff:
                continue
            age_s = season - yr
            if age_s < 0 or (max_season_age is not None and age_s > max_season_age):
                continue
            w = (season_decay**age_s) * (2.0 ** (-max(0, cutoff - max_m) / day_hl))
            g_sub = gw[keep_cols, :][:, keep_cols].tocoo()
            g_acc[g_sub.row, g_sub.col] += w * g_sub.data
            hl_acc += w * hlw[keep_cols]
            ha_acc += w * haw[keep_cols]
            hb_acc += w * hbw[keep_cols]

        act_pids = [int(all_pids[j]) for j in act_idx]
        age_mult = age_adaptive_lambda_multipliers(
            act_pids,
            birth_ord,
            cutoff,
            prime_mult=prime_mult,
            young_age=young_age,
            young_slope=young_slope,
            old_age=old_age,
            old_slope=old_slope,
            old_cap_years=old_cap_years,
        )
        pen = np.concatenate(
            [
                np.full(9, 10.0),
                xrapm_base.XRAPM_LAM_O * age_mult,
                xrapm_base.XRAPM_LAM_D * age_mult,
            ]
        )
        pen[0] = 1e-6
        g_acc[np.diag_indices(dim_a)] += pen
        rhs = np.column_stack(
            [
                hl_acc + pen * np.concatenate([np.zeros(9), priors[0][0], priors[0][1]]),
                ha_acc + pen * np.concatenate([np.zeros(9), priors[1][0], priors[1][1]]),
                hb_acc + pen * np.concatenate([np.zeros(9), priors[2][0], priors[2][1]]),
            ]
        )
        sol = v4._cho_solve_691(g_acc, rhs)
        lo, ld = sol[9 : 9 + n_act, 0], sol[9 + n_act :, 0]
        ao, ad_ = sol[9 : 9 + n_act, 1], sol[9 + n_act :, 1]
        bo, bd = sol[9 : 9 + n_act, 2], sol[9 + n_act :, 2]

        vecs = {
            "v3_xrapm_luck": lo + ld,
            "v3_xrapm_actual": ao + ad_,
            "v3_xrapm_blend50": bo + bd,
            "v3_xspm_prior": priors[0][0] + priors[0][1],
            "off": (lo + ao + bo) / 3.0,
            "def": (ld + ad_ + bd) / 3.0,
        }
        maps = {
            k: (
                {act_pids[j]: float(v[j]) for j in range(n_act)},
                float(np.percentile(v, 15)),
            )
            for k, v in vecs.items()
        }
        om, co = maps["off"]
        dm, cd = maps["def"]

        for i in idxs:
            g = pool_warm[i]
            if g.game_id in av_idx_by_gid:
                hm: Mapping[int, float] = avail_minutes[(g.game_id, g.home_team)]
                am: Mapping[int, float] = avail_minutes[(g.game_id, g.away_team)]
                ai = av_idx_by_gid[g.game_id]
                for arm in v4.V4_XRAPM_ARMS:
                    mp, cl = maps[arm]
                    avail_slots[arm][ai] = math.fsum(
                        (m / 48.0) * mp.get(p, cl) for p, m in hm.items()
                    ) - math.fsum((m / 48.0) * mp.get(p, cl) for p, m in am.items())
            else:
                hm = project_minutes(index_warm, g.season, g.home_team, g.day).minutes
                am = project_minutes(index_warm, g.season, g.away_team, g.day).minutes
            ho = math.fsum((m / 48.0) * om.get(p, co) for p, m in hm.items())
            ao_ = math.fsum((m / 48.0) * om.get(p, co) for p, m in am.items())
            hd = math.fsum((m / 48.0) * dm.get(p, cd) for p, m in hm.items())
            ad__ = math.fsum((m / 48.0) * dm.get(p, cd) for p, m in am.items())
            warm_v5_net[g.game_id] = (ho + hd) - (ao_ + ad__)
            warm_v5_od_asym[g.game_id] = (ho - ao_) - (hd - ad__)

    for arm, arr in avail_slots.items():
        if not np.isfinite(arr).all():
            raise ValueError(f"nonfinite v5 xRAPM slot diffs for {arm}")

    audit: dict[str, object] = {
        "version": V5_VERSION,
        "seasons_loaded": seasons,
        "warm_first_season": v4.V4_WARM_FIRST_SEASON,
        "players_total": n_p,
        "events_loaded": len(events),
        "weeks_solved": len(sorted_wks),
        "n_spm_features": 65,
        "skill_xpts_seasons": [yr for yr in seasons if yr in v4.AUDITED_SHOT_SHA256],
        "lam_o": xrapm_base.XRAPM_LAM_O,
        "lam_d": xrapm_base.XRAPM_LAM_D,
        "day_hl": day_hl,
        "season_decay": season_decay,
        "max_season_age": max_season_age,
        "prime_mult": prime_mult,
        "young_age": young_age,
        "young_slope": young_slope,
        "old_age": old_age,
        "old_slope": old_slope,
        "old_cap_years": old_cap_years,
    }
    return avail_slots, warm_v5_net, warm_v5_od_asym, audit
