"""M12 v3 Iteration 8 (#754, v3-xRAPM-v9): Anthropometric/Age-Spline/BPM-2.0 xSPM,
Causal 3-Point Rate Style Matchup, Home-Underdog HCA Asymmetry, HetPlatt4, and
Clean Capacity+Height Return-EB-v6 Minutes.

Uses numpy Cholesky + scipy solve_triangular via ``sub13_v4._cho_solve_691`` (#691 guard).
"""

from __future__ import annotations

import hashlib
import math
from bisect import bisect_right
from collections import defaultdict
from collections.abc import Mapping, Sequence
from datetime import date
from itertools import groupby
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pyarrow.parquet as pq  # type: ignore[import-untyped]
from numpy.typing import NDArray
from scipy import sparse  # type: ignore[import-untyped]

from bil.data.sub13_reports import Report
from bil.evaluation.sub13_baseline import DEV, Forecast, require_keys
from bil.evaluation.sub13_rotation import Game
from bil.evaluation.sub13_shotquality import TEAM_LOG_PATHS, TEAM_LOG_SHA256
from bil.evaluation.sub13_workload import Panel
from bil.models import m12_direct_margin_v2 as v2
from bil.models import sub13_consensus as cons
from bil.models import sub13_v4 as v4
from bil.models import sub13_v5 as v5
from bil.models import sub13_v6 as v6
from bil.models import sub13_v7 as v7
from bil.models import sub13_v8 as v8
from bil.models import sub13_xrapm as xrapm_base
from bil.models.availability_minutes import WEIGHTS as BASE_WEIGHTS
from bil.models.availability_minutes import _earlier
from bil.models.team_outcomes import TEAM_MINUTES, BoxIndex, project_minutes

FloatArray = NDArray[np.float64]

V9_VERSION = "m12-v3-xrapm-v9-issue-754-v1"

# Prespecified constants for #754 v3-xRAPM-v9
V9_N_SPM_FEATURES = 82
V9_HEIGHT_DEFAULT = 78.5
V9_HEIGHT_SCALE = 3.5
V9_WEIGHT_DEFAULT = 215.0
V9_WEIGHT_SCALE = 25.0
V9_AGE_YOUNG_KNOT = 23.5
V9_AGE_YOUNG_SCALE = 3.0
V9_AGE_OLD_KNOT = 29.5
V9_AGE_OLD_SCALE = 4.0

V9_M3P_RIDGE_LAM = 12.0
V9_M3P_HL_DAYS = 60.0
V9_M3P_CARRYOVER = 0.45
V9_PENALTY_M3P = 300.0
V9_PENALTY_HCA_DOG = 100.0

V9_CAP_ALPHA = 1.0
V9_HEIGHT_BETA = 0.5
V9_HEIGHT_SIGMA = 3.5

# Fail-closed SHA-256 pins for static player height/weight captures (2012-13..2025-26)
PLAYER_BIO_SHA256: dict[int, str] = {
    2013: "62aa14d0f693dc26ba83f6b36dc27b1ad2ce137c1f35a6d9561e1ba9336638b2",
    2014: "70aa0c33dc5adcf87e2020f3fefde68287bef2786236b88f25bb951c385a4a87",
    2015: "de573f20a5a82d946e7b6dda4f47afd0540da9e698765b817b8047d76c2d9a88",
    2016: "3262c67028e938cd6772db9c31896d5df1e1443051d6edb400020cf3f0c3e0e9",
    2017: "90076584f17bd48963dc6ec51f117e81246b6afda0fc2c010693e91d400fda55",
    2018: "f135776c6cab4d433abe2aff8e9f32148ee403fe5ee26ff7ca128fe43a28439e",
    2019: "64cdd6d9678ae1325ac0bac0b626fba7a9699fd38e1987ed215f968bb3139d52",
    2020: "c3a3ab9cbba4a0cac70ae2e2f9ac3c8bb01dd111cf3aecd8e3340e561798c063",
    2021: "b1a75e84994f33e28efe245d62dfb6c39b69679969d942c0076001bc0007811b",
    2022: "07329084c44f0b072200e116a77d1c1badef8aa743a32fa340650b8d7b4da988",
    2023: "2e70b1bc922b9ecc1b504d8fc7d808fec8d2f60e1fdf72b90feadc65b7589aae",
    2024: "f0a9a3d38ce9cd00b4aec36479f23d46b04c2c319201afe08c19e956ff43700a",
    2025: "1ec5416b490213bd0b65d851ab36f7a84decfe7a52bbb19e10f4022fa4d2eaed",
    2026: "50e8da677ac3aa7b800a771708b94e0f74ae405b4d0b73740fde9fb697c0c960",
}


def _verify_sha256(path: Path, expected: str, label: str) -> None:
    if not path.exists():
        raise FileNotFoundError(f"missing pinned #754 input ({label}): {path}")
    actual = hashlib.sha256(path.read_bytes()).hexdigest()
    if actual != expected:
        raise ValueError(f"SHA-256 mismatch for {label}: got {actual}, expected {expected}")


def load_causal_player_bio(
    data_root: Path,
    max_season: int,
) -> dict[int, dict[int, tuple[float | None, float | None]]]:
    """Load SHA-256-pinned static height/weight captures with ``end_yr <= max_season + 1``."""
    sdv = data_root / "raw/m12-sdv"
    out: dict[int, dict[int, tuple[float | None, float | None]]] = {}
    for ey in sorted(PLAYER_BIO_SHA256):
        if ey > max_season + 1:
            break
        p = sdv / f"player_bio_{ey}.parquet"
        _verify_sha256(p, PLAYER_BIO_SHA256[ey], f"player_bio_{ey}.parquet")
        tbl = pq.read_table(p, columns=["player_id", "player_height_inches", "player_weight"])
        d_ey: dict[int, tuple[float | None, float | None]] = {}
        for pid, h_raw, w_raw in zip(
            tbl["player_id"].to_pylist(),
            tbl["player_height_inches"].to_pylist(),
            tbl["player_weight"].to_pylist(),
            strict=True,
        ):
            if pid is None:
                continue
            hf: float | None = None
            wf: float | None = None
            if h_raw is not None:
                try:
                    hv = float(h_raw)
                    if 65.0 <= hv <= 92.0:
                        hf = hv
                except (ValueError, TypeError):
                    pass
            if w_raw is not None:
                try:
                    wv = float(w_raw)
                    if 140.0 <= wv <= 340.0:
                        wf = wv
                except (ValueError, TypeError):
                    pass
            d_ey[int(pid)] = (hf, wf)
        out[ey] = d_ey
    return out


def causal_hw_for_season(
    bio_by_ey: Mapping[int, Mapping[int, tuple[float | None, float | None]]],
    season: int,
) -> tuple[dict[int, float], dict[int, float]]:
    """Return ``(height_map, weight_map)`` using strictly ``end_yr <= season + 1``."""
    h_map: dict[int, float] = {}
    w_map: dict[int, float] = {}
    for ey in sorted(bio_by_ey):
        if ey > season + 1:
            break
        for pid, (hf, wf) in bio_by_ey[ey].items():
            if hf is not None:
                h_map[pid] = hf
            if wf is not None:
                w_map[pid] = wf
    return h_map, w_map


def allocate_capacity_height(
    weights: Mapping[int, float],
    out_weights: Mapping[int, float],
    height_map: Mapping[int, float],
    *,
    cap: float = v4.V4_CAP_MINUTES,
    cap_alpha: float = V9_CAP_ALPHA,
    height_beta: float = V9_HEIGHT_BETA,
    height_sigma: float = V9_HEIGHT_SIGMA,
) -> dict[int, float] | None:
    """Zero-scrub-floor headroom capacity + causal height-similarity deficit allocation."""
    pos = {p: float(w) for p, w in weights.items() if float(w) > 0.0}
    if not pos:
        return None
    tot_pos = math.fsum(pos.values())
    if tot_pos >= TEAM_MINUTES or (cap_alpha <= 0.0 and height_beta <= 0.0):
        return v4.allocate_capped(pos, cap=cap)

    deficit = TEAM_MINUTES - tot_pos
    bonus: dict[int, float] = {p: 0.0 for p in pos}
    out_pos = {q: float(mq) for q, mq in out_weights.items() if float(mq) > 0.0}
    out_tot = math.fsum(out_pos.values())

    if height_beta > 0.0 and out_tot > 0.0:
        for q, mq in out_pos.items():
            hq = height_map.get(q)
            scores_q: dict[int, float] = {}
            for p, wp in pos.items():
                headroom = max(0.0, cap - wp) ** cap_alpha if cap_alpha > 0.0 else 1.0
                hp = height_map.get(p)
                if hq is not None and hp is not None:
                    kern = (1.0 - height_beta) + height_beta * math.exp(
                        -(((hp - hq) / height_sigma) ** 2)
                    )
                else:
                    kern = 1.0
                scores_q[p] = wp * headroom * kern
            ss = math.fsum(scores_q.values())
            if ss > 0.0:
                alloc_q = deficit * (mq / out_tot)
                for p, sc in scores_q.items():
                    bonus[p] += alloc_q * (sc / ss)
    else:
        scores_all = {
            p: wp * (max(0.0, cap - wp) ** cap_alpha if cap_alpha > 0.0 else 1.0)
            for p, wp in pos.items()
        }
        ss = math.fsum(scores_all.values())
        if ss > 0.0:
            for p, sc in scores_all.items():
                bonus[p] += deficit * (sc / ss)

    new_w = {p: pos[p] + bonus[p] for p in pos}
    return v4.allocate_capped(new_w, cap=cap)


def return_eb_v6_minutes(
    games: Sequence[Game],
    panel: Panel,
    reports: Mapping[int, Report],
    index: BoxIndex,
    reason_map: Mapping[tuple[int, int], str],
    game_abs_margins: Mapping[str, float],
    by_pid_ev: Mapping[int, Sequence[tuple[date, str, str | None, str | None]]],
    arrivals_by_team: Mapping[str, Sequence[tuple[date, int, str]]],
    intraday_dir: Mapping[tuple[int, int], str],
    bio_by_ey: Mapping[int, Mapping[int, tuple[float | None, float | None]]],
    *,
    blowout_scale: float = v7.V7_BLOWOUT_SCALE,
    cap: float = v4.V4_CAP_MINUTES,
    prior_n: float = cons.EB_PRIOR_N,
    reason_shrink_n0: float = v4.V4_REASON_SHRINK_N0,
    cap_alpha: float = V9_CAP_ALPHA,
    height_beta: float = V9_HEIGHT_BETA,
    height_sigma: float = V9_HEIGHT_SIGMA,
) -> tuple[dict[tuple[int, str], dict[int, float]], dict[str, Any]]:
    """Strictly walk-forward Return-EB-v6 projected minutes.

    Identical to Return-EB-v5 (#750/#752) except deficit redistribution uses zero-scrub-floor
    headroom capacity (``cap_alpha = 1.0``) and causal static height similarity
    (``height_beta = 0.5``, ``height_sigma = 3.5`` inches).
    """
    if prior_n <= 0.0 or not math.isfinite(prior_n):
        raise ValueError("prior_n must be positive and finite")
    if reason_shrink_n0 <= 0.0 or not math.isfinite(reason_shrink_n0):
        raise ValueError("reason_shrink_n0 must be positive and finite")
    if blowout_scale <= 0.0 or not math.isfinite(blowout_scale):
        raise ValueError("blowout_scale must be positive and finite")
    if height_sigma <= 0.0 or not math.isfinite(height_sigma):
        raise ValueError("height_sigma must be positive and finite")

    hw_by_season: dict[int, dict[int, float]] = {}
    for g in games:
        if g.season not in hw_by_season:
            hw_by_season[g.season], _ = causal_hw_for_season(bio_by_ey, g.season)

    player_hist_all: dict[int, list[tuple[date, str, float, float]]] = defaultdict(list)
    for (_s_yr, tm), tlist in index.team_games.items():
        for dt, gid_s in tlist:
            if not gid_s.startswith("002"):
                continue
            mp = index.minutes.get((gid_s, tm), {})
            tot = math.fsum(mp.values())
            if tot > 0.0:
                w_g = v5.competitive_leverage_weight(
                    game_abs_margins.get(gid_s, v5.V5_DEFAULT_MARGIN), blowout_scale
                )
                for p, m in mp.items():
                    player_hist_all[p].append((dt, tm, m * TEAM_MINUTES / tot, w_g))
    for p in player_hist_all:
        player_hist_all[p].sort(key=lambda x: x[0])

    ev_dates_by_pid: dict[int, list[date]] = {
        p: [x[0] for x in lst] for p, lst in by_pid_ev.items()
    }

    def latest_roster_state_before(
        pid: int, g_day: date
    ) -> tuple[date, str, str | None, str | None] | None:
        lst = by_pid_ev.get(pid)
        if not lst:
            return None
        ds = ev_dates_by_pid[pid]
        idx = bisect_right(ds, date.fromordinal(g_day.toordinal() - 1)) - 1
        return lst[idx] if idx >= 0 else None

    base_counts = {s: float(prior_n) for s in cons.EB_STATUSES}
    base_plays = {s: float(prior_n) * BASE_WEIGHTS[s] for s in cons.EB_STATUSES}
    sub_counts: dict[tuple[str, str], float] = defaultdict(float)
    sub_plays: dict[tuple[str, str], float] = defaultdict(float)

    by_day: dict[int, list[Game]] = defaultdict(list)
    for g in games:
        by_day[g.day.toordinal()].append(g)

    matured_queue: dict[int, list[tuple[str, str, float]]] = defaultdict(list)
    minutes_out: dict[tuple[int, str], dict[int, float]] = {}
    dep_removed = 0
    arr_seeded = 0
    arr_unpadded = 0
    out_denom_fixed = 0
    recovered_total = 0
    deficit_redistributed = 0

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
            h_map = hw_by_season[g.season]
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
                    v5.competitive_leverage_weight(
                        game_abs_margins.get(gid_s, v5.V5_DEFAULT_MARGIN), blowout_scale
                    )
                    for _, gid_s in earlier
                ]
                prev_mp = lines[-1] if lines else {}
                cand_base: dict[int, float] = dict(base_p39)

                for pid in list(cand_base):
                    if pid in statuses:
                        continue
                    ev = latest_roster_state_before(pid, g.day)
                    if ev is None:
                        continue
                    ev_d, ev_kind, _f_tm, d_tm = ev
                    if (
                        ev_kind in ("Trade", "Signing", "AwardOnWaivers")
                        and d_tm is not None
                        and d_tm != team
                    ):
                        last_played: date | None = None
                        for (dt_e, _), ln_e in zip(earlier, lines, strict=True):
                            if ln_e.get(pid, 0.0) > 0.0:
                                last_played = dt_e
                        if last_played is None or ev_d > last_played:
                            del cand_base[pid]
                            dep_removed += 1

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
                        for dt, _tm, m, w_g in player_hist_all.get(pid_r, [])
                        if dt < g.day and (g.day - dt).days <= v4.V4_RECOVER_MAX_DAYS
                    ]
                    if ph:
                        rec = ph[-10:]
                        w_sum = math.fsum(w_g for _, w_g in rec)
                        est_m = math.fsum(m * w_g for m, w_g in rec) / w_sum
                        if est_m >= v4.V4_RECOVER_MIN_AVG:
                            cand_base[pid_r] = est_m * v4.V4_RECOVER_RAMP
                            recovered_total += 1

                new_arrival_info: dict[int, tuple[date, float]] = {}
                for arr_d, pid_a, arr_kind in arrivals_by_team.get(team, ()):
                    days_since = (g.day - arr_d).days
                    if days_since < 1 or days_since > v7.V7_ARRIVAL_MAX_DAYS:
                        continue
                    ev_now = latest_roster_state_before(pid_a, g.day)
                    if ev_now is None or ev_now[1] == "SameDayConflict" or ev_now[3] != team:
                        continue
                    games_since = sum(1 for dt_e, _ in earlier if dt_e >= arr_d)
                    if games_since >= v7.V7_ARRIVAL_WINDOW_GAMES:
                        continue
                    ph_pre = [
                        (tm_h, m, w_g)
                        for dt, tm_h, m, w_g in player_hist_all.get(pid_a, [])
                        if dt < arr_d and (g.day - dt).days <= v4.V4_RECOVER_MAX_DAYS
                    ]
                    if not ph_pre or ph_pre[-1][0] == team:
                        continue
                    rec_pre = ph_pre[-10:]
                    w_sum = math.fsum(w_g for _, _, w_g in rec_pre)
                    prior_m = math.fsum(m * w_g for _, m, w_g in rec_pre) / w_sum
                    if prior_m < v7.V7_ARRIVAL_MIN_AVG:
                        continue
                    ramp = (
                        v7.V7_ARRIVAL_RAMP_TRADE
                        if arr_kind == "Trade"
                        else v7.V7_ARRIVAL_RAMP_SIGNING
                    )
                    new_arrival_info[pid_a] = (arr_d, prior_m * ramp)
                    if pid_a not in cand_base and statuses.get(pid_a) != "out":
                        played_since = sum(
                            1
                            for (dt_e, _), ln_e in zip(earlier, lines, strict=True)
                            if dt_e >= arr_d and ln_e.get(pid_a, 0.0) > 0.0
                        )
                        if games_since == 0 or played_since > 0:
                            cand_base[pid_a] = prior_m * ramp
                            arr_seeded += 1

                def _bucket(pid_b: int, st_b: str | None) -> str:
                    if st_b not in cons.EB_STATUSES:
                        return ""
                    base_r = reason_map.get((g.game_id, pid_b), "injury")
                    if st_b == "questionable":
                        return f"{base_r}_{intraday_dir.get((g.game_id, pid_b), 'steady')}"
                    pp_tag = "P" if prev_mp.get(pid_b, 0.0) > 0.0 else "M"
                    return f"{base_r}_{pp_tag}"

                weights: dict[int, float] = {}
                out_weights: dict[int, float] = {}
                for pid, baseline_m in cand_base.items():
                    st_cur = statuses.get(pid)
                    bkt = _bucket(pid, st_cur)

                    if pid in new_arrival_info:
                        arr_d, prior_est = new_arrival_info[pid]
                        post_pairs = [
                            (ln.get(pid, 0.0) * TEAM_MINUTES / tot, lw)
                            for (dt_e, _), ln, tot, lw in zip(
                                earlier, lines, totals, prior_lw, strict=True
                            )
                            if dt_e >= arr_d and tot > 0.0 and ln.get(pid, 0.0) > 0.0
                        ]
                        post_games = sum(1 for dt_e, _ in earlier if dt_e >= arr_d)
                        fac = play_prob(st_cur, bkt) if st_cur is not None else 1.0
                        if post_pairs:
                            pw_s = math.fsum(w_g for _, w_g in post_pairs)
                            new_cond = math.fsum(m * w_g for m, w_g in post_pairs) / pw_s
                            n_p_arr = float(len(post_pairs))
                            est_arr = (
                                n_p_arr * new_cond + v7.V7_ARRIVAL_PRIOR_GAMES * prior_est
                            ) / (n_p_arr + v7.V7_ARRIVAL_PRIOR_GAMES)
                            act_arr = n_p_arr / max(1, post_games)
                            if st_cur is None and post_games >= 2 and act_arr < 1.0:
                                est_arr *= 0.5 + 0.5 * act_arr
                            weights[pid] = est_arr * fac
                            if fac < 1.0:
                                out_weights[pid] = est_arr * (1.0 - fac)
                            arr_unpadded += 1
                        elif post_games == 0 or st_cur is not None:
                            weights[pid] = prior_est * fac
                            if fac < 1.0:
                                out_weights[pid] = prior_est * (1.0 - fac)
                        else:
                            weights[pid] = (
                                prior_est * (v7.V7_ARRIVAL_NOPLAY_DECAY**post_games) * fac
                            )
                        continue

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

                    if pid not in base_p39:
                        fac = play_prob(st_cur, bkt) if st_cur is not None else 1.0
                        weights[pid] = baseline_m * fac
                        if fac < 1.0:
                            out_weights[pid] = baseline_m * (1.0 - fac)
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
                    else:
                        is_returner = recent_zero

                    if st_cur is not None or is_returner:
                        fac = play_prob(st_cur, bkt) if st_cur is not None else 1.0
                        est_w = 0.75 * cond_m + 0.25 * baseline_m
                        weights[pid] = est_w * fac
                        if fac < 1.0:
                            out_weights[pid] = est_w * (1.0 - fac)
                    elif hist_m:
                        elig_all: list[float] = []
                        for pr, m_val in zip(prior_reps, hist_m, strict=True):
                            if m_val > 0.0:
                                elig_all.append(1.0)
                            else:
                                psts = pr.team_statuses(team) if pr is not None else None
                                if psts and pid in psts:
                                    out_denom_fixed += 1
                                    continue
                                elig_all.append(0.0)
                        if elig_all:
                            elig_rec = elig_all[-3:]
                            act = 0.5 * (sum(elig_all) / len(elig_all)) + 0.5 * (
                                sum(elig_rec) / len(elig_rec)
                            )
                            if act >= 0.99 and len(elig_all) < len(hist_m):
                                weights[pid] = cond_m
                            else:
                                weights[pid] = 0.75 * cond_m * act + 0.25 * baseline_m
                        else:
                            weights[pid] = cond_m
                    else:
                        weights[pid] = baseline_m

                tot_pos = math.fsum(w for w in weights.values() if w > 0.0)
                if 0.0 < tot_pos < TEAM_MINUTES:
                    deficit_redistributed += 1
                alloc = allocate_capacity_height(
                    weights,
                    out_weights,
                    h_map,
                    cap=cap,
                    cap_alpha=cap_alpha,
                    height_beta=height_beta,
                    height_sigma=height_sigma,
                )
                minutes_out[(g.game_id, team)] = (
                    alloc if alloc is not None else dict(side_w.minutes["return"])
                )

                actual = index.minutes.get((g.game_id_str, team), {})
                if actual:
                    for pid, st in statuses.items():
                        if st in cons.EB_STATUSES:
                            matured_queue[g.known_ord].append(
                                (st, _bucket(pid, st), 1.0 if actual.get(pid, 0.0) > 0.0 else 0.0)
                            )

    audit: dict[str, Any] = {
        "version": V9_VERSION,
        "blowout_scale": blowout_scale,
        "cap_minutes": cap,
        "cap_alpha": cap_alpha,
        "height_beta": height_beta,
        "height_sigma": height_sigma,
        "departures_removed": dep_removed,
        "arrivals_seeded": arr_seeded,
        "arrivals_unpadded": arr_unpadded,
        "out_denom_fixed": out_denom_fixed,
        "recovered_player_games": recovered_total,
        "deficit_team_games_redistributed": deficit_redistributed,
        "final_base_rates": {s: base_plays[s] / base_counts[s] for s in cons.EB_STATUSES},
    }
    return minutes_out, audit


def _compute_3p_style_matchup_from_rates(
    pool: Sequence[Game],
    team_3pr: Mapping[tuple[str, str], float],
    *,
    ridge_lam: float = V9_M3P_RIDGE_LAM,
    hl_days: float = V9_M3P_HL_DAYS,
    carryover: float = V9_M3P_CARRYOVER,
) -> dict[int, float]:
    """Solve daily strictly-causal opponent-adjusted 3P-rate style matchup from preloaded rates."""
    if not pool:
        return {}
    all_teams = sorted({g.home_team for g in pool} | {g.away_team for g in pool})
    t_idx = {t: i for i, t in enumerate(all_teams)}
    nt = len(all_teams)
    dim = 2 * nt + 2  # [intercept, hca, off_0..nt-1, def_0..nt-1]
    pen = np.full(dim, float(ridge_lam), dtype=np.float64)
    pen[0] = 1e-6
    pen[1] = 1.0
    p_mat = np.diag(pen)

    by_day: dict[int, list[int]] = defaultdict(list)
    for i, g in enumerate(pool):
        by_day[g.day.toordinal()].append(i)

    g_mat = np.zeros((dim, dim), dtype=np.float64)
    rhs = np.zeros(dim, dtype=np.float64)
    last_d: int | None = None
    last_s: int | None = None
    prev_off = np.zeros(nt, dtype=np.float64)
    prev_def = np.zeros(nt, dtype=np.float64)
    out: dict[int, float] = {}

    for d in sorted(by_day):
        idxs = by_day[d]
        cur_s = pool[idxs[0]].season
        if last_d is not None:
            if cur_s != last_s:
                g_mat[:] = 0.0
                rhs[:] = 0.0
            else:
                dec = math.exp(-math.log(2.0) * max(0, d - last_d) / hl_days)
                g_mat *= dec
                rhs *= dec

        if g_mat[0, 0] > 1.0:
            prior_vec = np.zeros(dim, dtype=np.float64)
            prior_vec[2 : 2 + nt] = carryover * prev_off
            prior_vec[2 + nt :] = carryover * prev_def
            sol = v4._cho_solve_691(g_mat + p_mat, rhs + pen * prior_vec)
            off_v = sol[2 : 2 + nt] - float(np.mean(sol[2 : 2 + nt]))
            def_v = sol[2 + nt :] - float(np.mean(sol[2 + nt :]))
        else:
            off_v = carryover * prev_off
            def_v = carryover * prev_def

        for i in idxs:
            g = pool[i]
            hi = t_idx[g.home_team]
            ai = t_idx[g.away_team]
            out[g.game_id] = float(off_v[hi] * (-def_v[ai]) - off_v[ai] * (-def_v[hi])) / 10.0

        for i in idxs:
            g = pool[i]
            hv = team_3pr.get((g.game_id_str, g.home_team))
            av = team_3pr.get((g.game_id_str, g.away_team))
            if hv is None or av is None:
                continue
            hi = t_idx[g.home_team]
            ai = t_idx[g.away_team]
            hca = 0.0 if g.neutral else 0.5
            x1 = np.zeros(dim, dtype=np.float64)
            x1[0] = 1.0
            x1[1] = hca
            x1[2 + hi] = 1.0
            x1[2 + nt + ai] = -1.0
            x2 = np.zeros(dim, dtype=np.float64)
            x2[0] = 1.0
            x2[1] = -hca
            x2[2 + ai] = 1.0
            x2[2 + nt + hi] = -1.0
            g_mat += np.outer(x1, x1) + np.outer(x2, x2)
            rhs += x1 * hv + x2 * av

        if g_mat[0, 0] > 50.0:
            sol_e = v4._cho_solve_691(g_mat + p_mat, rhs)
            prev_off = sol_e[2 : 2 + nt] - float(np.mean(sol_e[2 : 2 + nt]))
            prev_def = sol_e[2 + nt :] - float(np.mean(sol_e[2 + nt :]))

        last_d = d
        last_s = cur_s

    return out


def compute_3p_style_matchup_diff(
    pool: Sequence[Game],
    data_root: Path,
    *,
    ridge_lam: float = V9_M3P_RIDGE_LAM,
    hl_days: float = V9_M3P_HL_DAYS,
    carryover: float = V9_M3P_CARRYOVER,
) -> dict[int, float]:
    """Build strictly-causal daily opponent-adjusted 3P-rate style matchup feature ``m_3p``.

    Uses only SHA-256-pinned ``TEAM_LOG_PATHS`` regular-season games (``002*``), updating
    the daily O/D ridge strictly AFTER scoring all games on day ``d``.
    """
    if not pool:
        return {}
    min_s = min(g.season for g in pool)
    max_s = max(g.season for g in pool)
    team_3pr: dict[tuple[str, str], float] = {}
    with duckdb.connect() as con:
        for yr in range(min_s, max_s + 1):
            rel = TEAM_LOG_PATHS[yr]
            p = data_root / rel
            _verify_sha256(p, TEAM_LOG_SHA256[yr], rel)
            rows = con.execute(
                f"""
                SELECT CAST(game_id AS VARCHAR), CAST(team_id AS VARCHAR), fga, fg3a
                FROM read_parquet('{p}')
                """
            ).fetchall()
            for gid, tid, fga, fg3a in rows:
                gid_s = str(gid).zfill(10)
                if gid_s.startswith("002") and fga is not None and float(fga) > 0.0:
                    team_3pr[(gid_s, str(tid))] = float(fg3a or 0.0) / float(fga) * 100.0
    return _compute_3p_style_matchup_from_rates(
        pool, team_3pr, ridge_lam=ridge_lam, hl_days=hl_days, carryover=carryover
    )


def _append_bpm2_anthropometrics_12(
    all_pids: Sequence[int],
    snaps_70: Mapping[tuple[int, int], tuple[FloatArray, NDArray[np.bool_]]],
    birth_ord: Mapping[int, int],
    bio_by_ey: Mapping[int, Mapping[int, tuple[float | None, float | None]]],
) -> dict[tuple[int, int], tuple[FloatArray, NDArray[np.bool_]]]:
    """Append 12 strictly-causal anthropometric, age-spline, and BPM 2.0 interaction columns to 70f snapshots."""
    hw_cache: dict[int, tuple[FloatArray, FloatArray]] = {}
    out: dict[tuple[int, int], tuple[FloatArray, NDArray[np.bool_]]] = {}
    for (season, cutoff), (f70, act_m) in snaps_70.items():
        if f70.shape[1] != 70:
            raise ValueError(f"expected 70-feature snapshot, got {f70.shape[1]}")
        if season not in hw_cache:
            hm_s, wm_s = causal_hw_for_season(bio_by_ey, season)
            h_arr = np.array(
                [
                    (hm_s.get(p, V9_HEIGHT_DEFAULT) - V9_HEIGHT_DEFAULT) / V9_HEIGHT_SCALE
                    for p in all_pids
                ],
                dtype=np.float64,
            )
            w_arr = np.array(
                [
                    (wm_s.get(p, V9_WEIGHT_DEFAULT) - V9_WEIGHT_DEFAULT) / V9_WEIGHT_SCALE
                    for p in all_pids
                ],
                dtype=np.float64,
            )
            hw_cache[season] = (h_arr, w_arr)
        h_arr, w_arr = hw_cache[season]

        # Slow-block (700d) causal box columns in base_snaps (offset 26)
        ast_s = f70[:, 26 + 1]
        tov_s = f70[:, 26 + 2]
        blk_s = f70[:, 26 + 4]
        orb_s = f70[:, 26 + 5]
        drb_s = f70[:, 26 + 6]
        fga_s = f70[:, 26 + 8]
        fg3a_s = f70[:, 26 + 9]
        fta_s = f70[:, 26 + 10]
        usg_s = f70[:, 26 + 12]
        ts_s = f70[:, 26 + 14]

        ages = np.array(
            [(cutoff - birth_ord.get(p, cutoff - 9500)) / 365.25 for p in all_pids],
            dtype=np.float64,
        )
        age_young = np.maximum(0.0, V9_AGE_YOUNG_KNOT - ages) / V9_AGE_YOUNG_SCALE
        age_old = np.maximum(0.0, ages - V9_AGE_OLD_KNOT) / V9_AGE_OLD_SCALE

        c12 = np.column_stack(
            [
                h_arr,
                w_arr,
                age_young,
                age_old,
                (fga_s + 0.22 * fta_s) * ts_s,
                usg_s * ts_s,
                usg_s * ast_s,
                ast_s * tov_s,
                h_arr * ast_s,
                h_arr * blk_s,
                h_arr * fg3a_s,
                h_arr * (orb_s + drb_s),
            ]
        )
        f82 = np.hstack([f70, c12])
        if not np.isfinite(f82).all():
            raise ValueError(
                f"nonfinite 82-feature xSPM snapshot for season={season}, cutoff={cutoff}"
            )
        out[(season, cutoff)] = (f82, act_m)
    return out


def compute_v9_xrapm_suite(
    pool: Sequence[Game],
    avail_games: Sequence[Game],
    minutes_by_mode: Mapping[str, Mapping[tuple[int, str], Mapping[int, float]]],
    index: BoxIndex,
    data_root: Path,
    panel_cache_dir: Path,
    bio_by_ey: Mapping[int, Mapping[int, tuple[float | None, float | None]]],
    *,
    playoff_weight: float = v8.V8_PLAYOFF_WEIGHT,
    team_lam: float = v8.V8_TEAM_LAM,
) -> tuple[
    dict[str, dict[str, FloatArray]],
    dict[str, dict[int, float]],
    dict[str, dict[int, float]],
    dict[str, object],
]:
    """Compute strictly-causal v9 hierarchical Team+Player xRAPM suite with 82-feature BPM2/HW/Age xSPM.

    Solves the weekly possession Cholesky systems once and projects slots across every
    minutes variant in ``minutes_by_mode`` (guaranteeing exact single-solve dev-to-stress parity).
    """
    mode_names = tuple(minutes_by_mode.keys())
    if not avail_games or not mode_names:
        empty_sl = {
            m: {arm: np.empty(0, dtype=np.float64) for arm in v8.V8_XRAPM_ARMS} for m in mode_names
        }
        empty_m: dict[str, dict[int, float]] = {m: {} for m in mode_names}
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
    ) = v8._load_panel_blocks_v8(panel_cache_dir, xpts_by_yr, seasons, all_teams)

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
    snaps_70 = v7._append_audited_pg_5(all_pids, pid_to_idx, snaps_65, events, all_cutoffs, pg_map)
    del snaps_65
    feat_snaps = _append_bpm2_anthropometrics_12(all_pids, snaps_70, birth_ord, bio_by_ey)
    del snaps_70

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
    avail_slots: dict[str, dict[str, FloatArray]] = {
        m: {arm: np.zeros(n_av, dtype=np.float64) for arm in v8.V8_XRAPM_ARMS} for m in mode_names
    }
    warm_v9_net: dict[str, dict[int, float]] = {m: {} for m in mode_names}
    warm_v9_od: dict[str, dict[int, float]] = {m: {} for m in mode_names}

    # Pre-cache pure39 warm minutes for pre-2018 games (shared across all modes)
    warm_p39_cache: dict[tuple[int, str], Mapping[int, float]] = {}
    for g in pool_warm:
        if g.game_id not in av_idx_by_gid:
            warm_p39_cache[(g.game_id, g.home_team)] = project_minutes(
                index, g.season, g.home_team, g.day
            ).minutes
            warm_p39_cache[(g.game_id, g.away_team)] = project_minutes(
                index, g.season, g.away_team, g.day
            ).minutes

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

        gh = np.zeros((dim_ha, dim_ha), dtype=np.float64)
        hl_acc = np.zeros(dim_ha, dtype=np.float64)
        ha_acc = np.zeros(dim_ha, dtype=np.float64)
        hb_acc = np.zeros(dim_ha, dtype=np.float64)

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
            gh[p_idx_in_h[g_sub.row], p_idx_in_h[g_sub.col]] += w * g_sub.data
            hl_acc[p_idx_in_h] += w * hlw[keep_cols]
            ha_acc[p_idx_in_h] += w * haw[keep_cols]
            hb_acc[p_idx_in_h] += w * hbw[keep_cols]

        for (yr, _w), (gw, hlw, haw, hbw, max_m) in sorted_hier:
            if yr != season or max_m > cutoff:
                continue
            w = 2.0 ** (-max(0, cutoff - max_m) / xrapm_base.XRAPM_DAY_HL)
            g_sub = gw[keep_h, :][:, keep_h].tocoo()
            gh[g_sub.row, g_sub.col] += w * g_sub.data
            hl_acc += w * hlw[keep_h]
            ha_acc += w * haw[keep_h]
            hb_acc += w * hbw[keep_h]

        if playoff_weight > 0.0:
            for yr, (gpo, hlpo, hapo, hbpo, max_m) in sorted_po:
                if max_m > cutoff or yr >= season:
                    continue
                age_s = season - yr
                if age_s < 0 or age_s > xrapm_base.XRAPM_MAX_SEASON_AGE:
                    continue
                w = (
                    float(playoff_weight)
                    * (xrapm_base.XRAPM_SEASON_DECAY**age_s)
                    * (2.0 ** (-max(0, cutoff - max_m) / xrapm_base.XRAPM_DAY_HL))
                )
                g_sub = gpo[keep_cols, :][:, keep_cols].tocoo()
                gh[p_idx_in_h[g_sub.row], p_idx_in_h[g_sub.col]] += w * g_sub.data
                hl_acc[p_idx_in_h] += w * hlpo[keep_cols]
                ha_acc[p_idx_in_h] += w * hapo[keep_cols]
                hb_acc[p_idx_in_h] += w * hbpo[keep_cols]

        pen = np.concatenate(
            [
                np.full(9, 10.0),
                np.full(2 * n_tm, float(team_lam)),
                np.full(n_act, xrapm_base.XRAPM_LAM_O),
                np.full(n_act, xrapm_base.XRAPM_LAM_D),
            ]
        )
        pen[0] = 1e-6
        lhs_wk = gh + np.diag(pen)

        h_p: list[tuple[FloatArray, FloatArray]] = []
        h_t: list[tuple[FloatArray, FloatArray]] = []
        for h_vec, (po, pd) in zip((hl_acc, ha_acc, hb_acc), priors, strict=True):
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
        dm = {int(all_pids[act_idx[j]]): float(d_avg[j]) for j in range(n_act)}
        co = float(np.percentile(o_avg, 15))
        cd = float(np.percentile(d_avg, 15))
        tm_o = {all_teams[j]: float(to_avg[j]) for j in range(n_tm)}
        tm_d = {all_teams[j]: float(td_avg[j]) for j in range(n_tm)}

        for m_name in mode_names:
            m_mins = minutes_by_mode[m_name]
            for i in idxs:
                g = pool_warm[i]
                if g.game_id in av_idx_by_gid:
                    hm = m_mins[(g.game_id, g.home_team)]
                    am = m_mins[(g.game_id, g.away_team)]
                    ai = av_idx_by_gid[g.game_id]
                    for arm in ("v3_xrapm_luck", "v3_xrapm_actual", "v3_xrapm_blend50"):
                        mp_r, cl = p_maps[arm]
                        tm_diff = t_maps[arm][g.home_team] - t_maps[arm][g.away_team]
                        avail_slots[m_name][arm][ai] = (
                            _agg(hm, mp_r, cl) - _agg(am, mp_r, cl)
                        ) + tm_diff
                    avail_slots[m_name]["v3_xspm_actual"][ai] = _agg(
                        hm, xspm_act_map, xspm_act_cold
                    ) - _agg(am, xspm_act_map, xspm_act_cold)
                else:
                    hm = warm_p39_cache[(g.game_id, g.home_team)]
                    am = warm_p39_cache[(g.game_id, g.away_team)]
                ho = _agg(hm, om, co) + tm_o[g.home_team]
                ao_ = _agg(am, om, co) + tm_o[g.away_team]
                hd = _agg(hm, dm, cd) + tm_d[g.home_team]
                ad__ = _agg(am, dm, cd) + tm_d[g.away_team]
                warm_v9_net[m_name][g.game_id] = (ho + hd) - (ao_ + ad__)
                warm_v9_od[m_name][g.game_id] = (ho - ao_) - (hd - ad__)

    for m_name, arm_dict in avail_slots.items():
        for arm, arr in arm_dict.items():
            if not np.isfinite(arr).all():
                raise ValueError(f"nonfinite v9 xRAPM slot diffs for mode={m_name}, arm={arm}")

    audit: dict[str, object] = {
        "version": V9_VERSION,
        "seasons_loaded": seasons,
        "players_total": n_p,
        "teams_total": n_tm,
        "events_loaded": len(events),
        "weeks_solved": len(sorted_wks),
        "playoff_seasons_loaded": sorted(po_blocks.keys()),
        "playoff_weight": float(playoff_weight),
        "n_spm_features": V9_N_SPM_FEATURES,
        "player_bio_seasons_loaded": sorted(bio_by_ey.keys()),
        "audited_pg_seasons": [yr for yr in seasons if yr in v7.AUDITED_PG_SHA256],
        "team_lam": float(team_lam),
        "lam_o": xrapm_base.XRAPM_LAM_O,
        "lam_d": xrapm_base.XRAPM_LAM_D,
    }
    return avail_slots, warm_v9_net, warm_v9_od, audit


def fit_v9_consensus_head(
    pool: Sequence[Game],
    panel_avail: Panel,
    cons_net: Mapping[int, float],
    lc_xortg_net: Mapping[int, float],
    *,
    warm_v9_net: Mapping[int, float],
    warm_v9_od_asym: Mapping[int, float],
    lt_out_diff: Mapping[int, float],
    new_tm_diff: Mapping[int, float],
    gnum_map: Mapping[int, float],
    dens34_diff: Mapping[int, float],
    m3p_diff: Mapping[int, float],
    avail_first_season: int = v6.V6_AVAIL_FIRST_SEASON,
    od_penalty: float = v4.V4_OD_PENALTY,
    lt_out_penalty: float = v6.V6_LT_OUT_PENALTY,
    early_tau: float = v8.V8_EARLY_TAU,
    early_penalty: float = v8.V8_PENALTY_EARLY,
    dens34_penalty: float = v8.V8_PENALTY_3IN4,
    m3p_penalty: float = V9_PENALTY_M3P,
    hca_dog_penalty: float = V9_PENALTY_HCA_DOG,
) -> dict[int, Forecast]:
    """Fit v9 unified consensus head (23 Stage-1 cols + LC xORTG Stage 2 + HetPlatt4)."""
    n = len(pool)
    if n == 0:
        raise ValueError("empty game pool")

    y = np.array([g.margin for g in pool], dtype=np.float64)
    known = np.array([g.known_ord for g in pool], dtype=np.int64)
    days = np.array([g.day.toordinal() for g in pool], dtype=np.int64)
    years = np.array([g.season for g in pool], dtype=np.int64)
    wins = (y > 0.0).astype(np.float64)

    x_rows = np.empty((n, 23), dtype=np.float64)
    z_var = np.zeros((n, 4), dtype=np.float64)

    for i, g in enumerate(pool):
        if g.season >= DEV[0]:
            nd = float(cons_net[g.game_id])
        elif g.season >= v4.V4_WARM_FIRST_SEASON:
            nd = float(warm_v9_net[g.game_id])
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
        early_decay = math.exp(-(gn - 1.0) / early_tau)
        early_nd = nd * early_decay
        d34 = float(dens34_diff[g.game_id])
        m3p = float(m3p_diff[g.game_id])
        hca_dog = home_ind * min(0.0, nd) / 10.0

        z_var[i, 1] = max(0.0, (gn - v8.V8_LATE_START_GAME) / v8.V8_LATE_SPAN_GAMES)
        z_var[i, 2] = pace_dev / v8.V8_PACE_SCALE
        z_var[i, 3] = early_decay

        od_val = float(warm_v9_od_asym[g.game_id]) if g.season >= v4.V4_WARM_FIRST_SEASON else 0.0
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
            m3p,
            hca_dog,
        )

    if not np.isfinite(x_rows).all() or not np.isfinite(z_var).all():
        raise ValueError("nonfinite design or variance matrix in v9 consensus head")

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
                float(m3p_penalty),
                float(hca_dog_penalty),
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
        params = v8.fit_het_platt_multi(pred[cal], wins[cal], z_var[cal])
        prob[idx] = v8.apply_het_platt_multi(pred[idx], z_var[idx], params)

    forecasts = {g.game_id: Forecast(float(pred[i]), float(prob[i])) for i, g in enumerate(pool)}
    require_keys(pool, forecasts)
    return forecasts
