"""M12 v3 Iteration 6 (#750): Roster-Events & Injury-Unpadded Return-EB-v5, 70f Audited xSPM,
Physical Availability/Continuity Interactions & Heteroskedastic Calibration (v3-xRAPM-v7).

Strictly causal, fail-closed SHA-256 verified, and #691-compliant
(uses numpy.linalg.cholesky + scipy.linalg.solve_triangular via sub13_v4._cho_solve_691).
"""

from __future__ import annotations

import hashlib
import math
from bisect import bisect_right
from collections import defaultdict
from collections.abc import Mapping, Sequence
from datetime import date, datetime, timezone
from itertools import groupby
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import duckdb
import numpy as np
from numpy.typing import NDArray
from scipy import sparse  # type: ignore[import-untyped]
from scipy.optimize import minimize  # type: ignore[import-untyped]

from bil.data.sub13_reports import Report
from bil.evaluation.sub13_baseline import DEV, Forecast, require_keys
from bil.evaluation.sub13_rotation import Game
from bil.evaluation.sub13_workload import Panel
from bil.models import m12_direct_margin_v2 as v2
from bil.models import sub13_consensus as cons
from bil.models import sub13_v4 as v4
from bil.models import sub13_v5 as v5
from bil.models import sub13_v6 as v6
from bil.models import sub13_xrapm as xrapm_base
from bil.models.availability_minutes import WEIGHTS as BASE_WEIGHTS
from bil.models.availability_minutes import _earlier
from bil.models.team_outcomes import TEAM_MINUTES, BoxIndex, project_minutes

FloatArray = NDArray[np.float64]

V7_VERSION = "m12-v3-xrapm-v7-issue-750-v1"
V7_BLOWOUT_SCALE = 30.0
V7_ARRIVAL_MAX_DAYS = 180
V7_ARRIVAL_WINDOW_GAMES = 10
V7_ARRIVAL_MIN_AVG = 8.0
V7_ARRIVAL_RAMP_TRADE = 0.90
V7_ARRIVAL_RAMP_SIGNING = 0.80
V7_ARRIVAL_PRIOR_GAMES = 2.0
V7_ARRIVAL_NOPLAY_DECAY = 0.40

V7_HCA_INJ_CENTER = 55.0
V7_PENALTY_HCA_INJ = 150.0
V7_PENALTY_B2B_LOST = 150.0
V7_PENALTY_NEW_TM = 100.0
V7_NEW_TM_MAX_GAMES = 5
V7_HET_PLATT_L2 = 5.0
V7_HET_PLATT_CLIP = 0.5

ET = ZoneInfo("America/New_York")

ROSTER_EVENTS_RELPATH = "processed/roster-events-v2-2026-11-29/roster_events.parquet"
ROSTER_EVENTS_SHA256 = "50336832465a7957b1b5f422620bbf14a446ec5bd102879a545e9b5a0ce81b29"

AUDITED_PG_SHA256: dict[int, str] = {
    2014: "55abcc8e92e3a1f0994d7dc522626953abc6c219ac2375c84b095d8672aace88",
    2015: "699ea94fc0e679095828a1d2ab100e27abe71a7ec44e6c9ae075404921911d8b",
    2016: "36dc2a5142126f413473ae3ea2e4c4cf55e9e7d292699869acdd9fa95229227e",
    2018: "089f6333ab91efad4db2880e42bdc2dc5cffbb06eb2058ab42536576a1168f72",
    2019: "f13a6208aad608fc79f52e98eadb99bcd5655a5687954b0538a3ad99b30f62ac",
    2020: "26454041b0e4c01044b77644bd7c7bd61165e54a6fe643bc67fc5db4cc8c968c",
    2021: "8db95ba5e94a735651a80fa3844c4af7ce1856f5e0a3067b91297883fe5301e0",
    2022: "4621370e460f1c449ef77c304ddf6c588361a9249644f869ca2e61708fb6649e",
    2023: "e75a54f476a668bb8776e095503c1b44630263fa54c3703a3a7fdd9ce9f2c06f",
    2024: "33106de69842daa0b5bdc2faf1b00e3d5925e283682945a04f6c1d4ecf24f1d9",
    2025: "72995dd0fcece1b13656d11c0ec406471a59d247fc7f0e09fbbd9bfa256f6837",
}

_EVENT_KIND_ORDER: dict[str, int] = {
    "Waive": 0,
    "Trade": 1,
    "Signing": 2,
    "AwardOnWaivers": 3,
}

_STATUS_RANK: dict[str, int] = {
    "out": 0,
    "doubtful": 1,
    "questionable": 2,
    "probable": 3,
    "available": 4,
}


def _verify_sha256(path: Path, expected: str) -> None:
    if not path.is_file():
        raise FileNotFoundError(f"missing pinned #750 input: {path}")
    actual = hashlib.sha256(path.read_bytes()).hexdigest()
    if actual != expected:
        raise ValueError(f"SHA-256 mismatch for {path}: expected {expected}, got {actual}")


def load_roster_events_index(
    data_root: Path,
    *,
    expected_sha256: str | None = ROSTER_EVENTS_SHA256,
) -> tuple[
    dict[int, list[tuple[date, str, str | None, str | None]]],
    dict[str, list[tuple[date, int, str]]],
]:
    """Load SHA-256-verified ``roster_events.parquet`` respecting the #217 ``block`` contract.

    Any ``(player_id, eff_date)`` group containing ``block == 'same_day_conflict'`` is collapsed
    into a single ``('SameDayConflict', None, None)`` sentinel that triggers neither a departure
    nor an arrival (until superseded by a later clean transaction). ``report_name_unverified``
    rows are retained because ``v7`` matches strictly on integer ``player_id``.
    """
    path = data_root / ROSTER_EVENTS_RELPATH
    if expected_sha256 is not None:
        _verify_sha256(path, expected_sha256)
    con = duckdb.connect()
    try:
        rows = con.execute(
            """
            SELECT CAST(player_id AS BIGINT), effective_at, kind, from_team_id,
                   destination_team_id, COALESCE(CAST(block AS VARCHAR), '')
            FROM read_parquet(?)
            WHERE player_id IS NOT NULL AND CAST(player_id AS BIGINT) > 0
            """,
            [str(path)],
        ).fetchall()
    finally:
        con.close()

    grouped: dict[tuple[int, date], list[tuple[str, str | None, str | None, str]]] = defaultdict(
        list
    )
    for pid, eff_at, kind, from_tm, dest_tm, block_str in rows:
        p_i = int(pid)
        if isinstance(eff_at, datetime):
            d_eff = eff_at.astimezone(ET).date()
        elif isinstance(eff_at, date):
            d_eff = eff_at
        else:
            continue
        k_s = str(kind)
        f_s = str(from_tm) if from_tm is not None else None
        d_s = str(dest_tm) if dest_tm is not None else None
        b_s = str(block_str).strip()
        grouped[(p_i, d_eff)].append((k_s, f_s, d_s, b_s))

    by_pid: dict[int, list[tuple[date, str, str | None, str | None]]] = defaultdict(list)
    arrivals_by_team: dict[str, list[tuple[date, int, str]]] = defaultdict(list)
    for (p_i, d_eff), items in grouped.items():
        if any("same_day_conflict" in b_s for _, _, _, b_s in items):
            by_pid[p_i].append((d_eff, "SameDayConflict", None, None))
            continue
        for k_s, f_s, d_s, _b_s in items:
            by_pid[p_i].append((d_eff, k_s, f_s, d_s))
            if d_s is not None and k_s in ("Trade", "Signing", "AwardOnWaivers"):
                arrivals_by_team[d_s].append((d_eff, p_i, k_s))

    for p_i in by_pid:
        by_pid[p_i].sort(
            key=lambda x: (x[0], _EVENT_KIND_ORDER.get(x[1], 99), x[2] or "", x[3] or "")
        )
    for tm in arrivals_by_team:
        arrivals_by_team[tm].sort(key=lambda x: (x[0], x[1], _EVENT_KIND_ORDER.get(x[2], 99)))
    return dict(by_pid), dict(arrivals_by_team)


def extract_era_invariant_intraday(
    data_root: Path,
    games: Sequence[Game],
    reports: Mapping[int, Report],
    *,
    verify_pins: bool = True,
) -> dict[tuple[int, int], str]:
    """Extract era-invariant strictly ``<= report.origin`` intraday trajectory ('up'|'steady'|'down').

    Uses each game's fail-closed T-30 UTC cutoff ``reports[g.game_id].origin``, tracks each
    ``(game_id, team_id)``'s earliest valid submitted report timestamp (excluding
    ``NOT YET SUBMITTED``), and classifies every reported ``(game_id, player_id)`` strictly
    without lookahead.
    """
    sdv_dir = data_root / "raw/sdv-injury-reports-748"
    seasons = sorted({g.season for g in games})
    cutoff_utc: dict[int, datetime] = {
        g.game_id: reports[g.game_id].origin for g in games if g.game_id in reports
    }
    team_first_ts: dict[tuple[int, str], datetime] = {}
    player_snaps: dict[tuple[int, str, int], list[tuple[datetime, str, str | None]]] = defaultdict(
        list
    )

    con = duckdb.connect()
    try:
        for yr in seasons:
            if yr not in v6.SDV_INJURY_SHA256:
                continue
            p = sdv_dir / f"injury_report_{yr + 1}.parquet"
            if verify_pins:
                _verify_sha256(p, v6.SDV_INJURY_SHA256[yr])
            rows = con.execute(
                """
                SELECT CAST(game_id AS BIGINT), CAST(team_id AS VARCHAR), CAST(person_id AS BIGINT),
                       report_datetime, current_status, previous_status, reason
                FROM read_parquet(?)
                WHERE game_id IS NOT NULL AND team_id IS NOT NULL
                  AND CAST(game_id AS BIGINT) BETWEEN 20000000 AND 29999999
                ORDER BY 1, 4
                """,
                [str(p)],
            ).fetchall()
            for gid, tid, pid, rdt, cur_s, prev_s, rsn in rows:
                gi = int(gid)
                cut = cutoff_utc.get(gi)
                if cut is None or rdt is None or not isinstance(rdt, datetime):
                    continue
                rdt_utc = rdt.replace(tzinfo=ET).astimezone(timezone.utc)
                if rdt_utc > cut:
                    continue
                if rsn and "NOT YET SUBMITTED" in str(rsn).upper():
                    continue
                tm = str(tid)
                k_tm = (gi, tm)
                if k_tm not in team_first_ts or rdt_utc < team_first_ts[k_tm]:
                    team_first_ts[k_tm] = rdt_utc
                if pid is not None and cur_s is not None:
                    player_snaps[(gi, tm, int(pid))].append(
                        (
                            rdt_utc,
                            str(cur_s).strip().lower(),
                            str(prev_s).strip().lower() if prev_s else None,
                        )
                    )
    finally:
        con.close()

    out: dict[tuple[int, int], str] = {}
    for (gi, tm, pid), lst in player_snaps.items():
        lst.sort(key=lambda x: x[0])
        r_last = _STATUS_RANK.get(lst[-1][1])
        r_first = _STATUS_RANK.get(lst[0][1])
        if r_last is None or r_first is None:
            continue
        ps = lst[-1][2]
        r_prev = _STATUS_RANK.get(ps) if ps else None
        t_first = team_first_ts.get((gi, tm))
        late_added = t_first is not None and lst[0][0] > t_first
        if r_last > r_first or (r_prev is not None and r_last > r_prev):
            out[(gi, pid)] = "up"
        elif r_last < r_first or (r_prev is not None and r_last < r_prev) or late_added:
            out[(gi, pid)] = "down"
        else:
            out[(gi, pid)] = "steady"
    return out


def return_eb_v5_minutes(
    games: Sequence[Game],
    panel: Panel,
    reports: Mapping[int, Report],
    index: BoxIndex,
    reason_map: Mapping[tuple[int, int], str],
    game_abs_margins: Mapping[str, float],
    by_pid_ev: Mapping[int, Sequence[tuple[date, str, str | None, str | None]]],
    arrivals_by_team: Mapping[str, Sequence[tuple[date, int, str]]],
    intraday_dir: Mapping[tuple[int, int], str],
    *,
    blowout_scale: float = V7_BLOWOUT_SCALE,
    cap: float = v4.V4_CAP_MINUTES,
    prior_n: float = cons.EB_PRIOR_N,
    reason_shrink_n0: float = v4.V4_REASON_SHRINK_N0,
) -> tuple[dict[tuple[int, str], dict[int, float]], dict[str, Any]]:
    """Strictly walk-forward Return-EB-v5 projected minutes.

    Combines:
      1. Clean strictly-prior (``eff_date < g.day``) roster departures & arrivals with
         post-arrival unpadding across the first 10 team games;
      2. Injury-report ``"out"`` exclusion from the ``act`` denominator;
      3. Competitive-leverage blowout weighting (``blowout_scale = 30.0``);
      4. Era-invariant T-30 intraday SDV ``Q`` trajectory & prior-team-game ``P``/``D`` split.
    """
    if prior_n <= 0.0 or not math.isfinite(prior_n):
        raise ValueError("prior_n must be positive and finite")
    if reason_shrink_n0 <= 0.0 or not math.isfinite(reason_shrink_n0):
        raise ValueError("reason_shrink_n0 must be positive and finite")
    if blowout_scale <= 0.0 or not math.isfinite(blowout_scale):
        raise ValueError("blowout_scale must be positive and finite")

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
                    v5.competitive_leverage_weight(
                        game_abs_margins.get(gid_s, v5.V5_DEFAULT_MARGIN), blowout_scale
                    )
                    for _, gid_s in earlier
                ]
                prev_mp = lines[-1] if lines else {}
                cand_base: dict[int, float] = dict(base_p39)

                # 1. Clean departures: unambiguous Trade/Signing/AwardOnWaivers to another team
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

                # Standard #744/#748 long-term returner recovery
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

                # 2. Clean external arrivals strictly before g.day (1 <= days_since <= 180)
                # Excludes same-team re-signings/extensions by requiring last regular-season
                # appearance strictly before arr_d to be for a different team (!= team).
                new_arrival_info: dict[int, tuple[date, float]] = {}
                for arr_d, pid_a, arr_kind in arrivals_by_team.get(team, ()):
                    days_since = (g.day - arr_d).days
                    if days_since < 1 or days_since > V7_ARRIVAL_MAX_DAYS:
                        continue
                    ev_now = latest_roster_state_before(pid_a, g.day)
                    if ev_now is None or ev_now[1] == "SameDayConflict" or ev_now[3] != team:
                        continue
                    games_since = sum(1 for dt_e, _ in earlier if dt_e >= arr_d)
                    if games_since >= V7_ARRIVAL_WINDOW_GAMES:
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
                    if prior_m < V7_ARRIVAL_MIN_AVG:
                        continue
                    ramp = V7_ARRIVAL_RAMP_TRADE if arr_kind == "Trade" else V7_ARRIVAL_RAMP_SIGNING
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
                            n_p = float(len(post_pairs))
                            est_arr = (n_p * new_cond + V7_ARRIVAL_PRIOR_GAMES * prior_est) / (
                                n_p + V7_ARRIVAL_PRIOR_GAMES
                            )
                            act_arr = n_p / max(1, post_games)
                            if st_cur is None and post_games >= 2 and act_arr < 1.0:
                                est_arr *= 0.5 + 0.5 * act_arr
                            weights[pid] = est_arr * fac
                            arr_unpadded += 1
                        elif post_games == 0 or st_cur is not None:
                            weights[pid] = prior_est * fac
                        else:
                            weights[pid] = prior_est * (V7_ARRIVAL_NOPLAY_DECAY**post_games) * fac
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
                        weights[pid] = (0.75 * cond_m + 0.25 * baseline_m) * fac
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

                alloc = v4.allocate_capped(weights, cap=cap)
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
        "version": V7_VERSION,
        "blowout_scale": blowout_scale,
        "cap_minutes": cap,
        "departures_removed": dep_removed,
        "arrivals_seeded": arr_seeded,
        "arrivals_unpadded": arr_unpadded,
        "out_denom_fixed": out_denom_fixed,
        "recovered_player_games": recovered_total,
        "final_base_rates": {s: base_plays[s] / base_counts[s] for s in cons.EB_STATUSES},
    }
    return minutes_out, audit


def _load_audited_player_game(
    data_root: Path,
    seasons: Sequence[int],
    *,
    verify_pins: bool = True,
) -> dict[tuple[int, int], FloatArray]:
    """Load 5 daily causal features from SHA-256-pinned audited player_game parquets."""
    out: dict[tuple[int, int], FloatArray] = {}
    con = duckdb.connect()
    try:
        for yr in sorted(set(int(s) for s in seasons)):
            if yr not in AUDITED_PG_SHA256:
                continue
            s_str = f"{yr}-{str(yr + 1)[-2:]}"
            p = data_root / "processed/features-v2-1-audited" / s_str / "player_game.parquet"
            if verify_pins:
                _verify_sha256(p, AUDITED_PG_SHA256[yr])
            rows = con.execute(
                """
                SELECT CAST(game_id AS BIGINT), CAST(player_id AS BIGINT),
                       COALESCE(CAST(xfg_fga AS DOUBLE), 0.0),
                       COALESCE(CAST(xpts_sum AS DOUBLE), 0.0),
                       COALESCE(CAST(live_ball_turnovers AS DOUBLE), 0.0),
                       COALESCE(CAST(dead_ball_turnovers AS DOUBLE), 0.0),
                       COALESCE(CAST(shooting_fouls_drawn AS DOUBLE), 0.0),
                       COALESCE(CAST(rim_contest_fouls_drawn AS DOUBLE), 0.0)
                FROM read_parquet(?)
                WHERE CAST(game_id AS BIGINT) BETWEEN 20000000 AND 29999999
                """,
                [str(p)],
            ).fetchall()
            for r in rows:
                out[(int(r[0]), int(r[1]))] = np.array(
                    [float(r[2]), float(r[3]), float(r[4]), float(r[5]), float(r[6]), float(r[7])],
                    dtype=np.float64,
                )
    finally:
        con.close()
    return out


def _append_audited_pg_5(
    all_pids: Sequence[int],
    pid_to_idx: Mapping[int, int],
    snaps: Mapping[tuple[int, int], tuple[FloatArray, NDArray[np.bool_]]],
    events: Sequence[tuple[int, int, int, int, tuple[float, ...]]],
    cutoffs: Sequence[tuple[int, int]],
    pg_map: Mapping[tuple[int, int], FloatArray],
) -> dict[tuple[int, int], tuple[FloatArray, NDArray[np.bool_]]]:
    """Append 5 active-standardized daily causal audited player_game features (< cutoff)."""
    n_p = len(all_pids)
    hl = xrapm_base.XRAPM_SLOW_HL
    acc = np.zeros((n_p, 7), dtype=np.float64)
    last = np.zeros(n_p, dtype=np.int64)
    out: dict[tuple[int, int], tuple[FloatArray, NDArray[np.bool_]]] = {}
    ev_i = 0
    n_ev = len(events)

    for season, cutoff in sorted(set(cutoffs)):
        while ev_i < n_ev and events[ev_i][1] < cutoff:
            _yr, ko, gid, pid, vals = events[ev_i]
            idx = pid_to_idx[pid]
            pv = pg_map.get((gid, pid))
            if pv is not None:
                if last[idx] > 0 and ko > last[idx]:
                    acc[idx] *= 2.0 ** (-(ko - last[idx]) / hl)
                acc[idx, 0] += float(vals[0])
                acc[idx, 1:] += pv
                last[idx] = ko
            ev_i += 1

        fb, active = snaps[(season, cutoff)]
        dt = np.maximum(0, cutoff - last)
        a = acc * np.where(last > 0, np.power(2.0, -dt / hl), 0.0)[:, None]
        raw = np.full((n_p, 5), np.nan, dtype=np.float64)
        has_p = a[:, 0] > 30.0
        raw[:, 0] = np.where(a[:, 1] > 15.0, (a[:, 2] + 30.0 * 1.05) / (a[:, 1] + 30.0), np.nan)
        for j in range(4):
            raw[:, 1 + j] = np.where(has_p, 100.0 * a[:, 3 + j] / (a[:, 0] + 150.0), np.nan)
        std = np.zeros_like(raw)
        for j in range(5):
            ok = active & np.isfinite(raw[:, j])
            if int(np.count_nonzero(ok)) >= 20:
                mu = float(np.mean(raw[ok, j]))
                sd = float(np.std(raw[ok, j]))
                if sd > 1e-6:
                    std[ok, j] = np.clip((raw[ok, j] - mu) / sd, -4.0, 4.0)
        out[(season, cutoff)] = (np.concatenate([fb, std], axis=1), active)
    return out


def compute_v7_xrapm_suite(
    pool: Sequence[Game],
    avail_games: Sequence[Game],
    minutes: Mapping[tuple[int, str], Mapping[int, float]],
    index: BoxIndex,
    data_root: Path,
    panel_cache_dir: Path,
) -> tuple[
    dict[str, FloatArray],
    dict[int, float],
    dict[int, float],
    dict[str, object],
]:
    """Compute strictly-causal 70-feature v3-xRAPM-v7 suite (identical to #744 + 5 audited pg features)."""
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
    pg_map = _load_audited_player_game(data_root, seasons)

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
    feat_snaps = _append_audited_pg_5(all_pids, pid_to_idx, snaps_65, events, all_cutoffs, pg_map)
    del snaps_65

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
    warm_v3_net: dict[int, float] = {}
    warm_v3_od_asym: dict[int, float] = {}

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
            if age_s < 0 or age_s > xrapm_base.XRAPM_MAX_SEASON_AGE:
                continue
            w = (xrapm_base.XRAPM_SEASON_DECAY**age_s) * (
                2.0 ** (-max(0, cutoff - max_m) / xrapm_base.XRAPM_DAY_HL)
            )
            g_sub = gw[keep_cols, :][:, keep_cols].tocoo()
            g_acc[g_sub.row, g_sub.col] += w * g_sub.data
            hl_acc += w * hlw[keep_cols]
            ha_acc += w * haw[keep_cols]
            hb_acc += w * hbw[keep_cols]

        pen = np.concatenate(
            [
                np.full(9, 10.0),
                np.full(n_act, xrapm_base.XRAPM_LAM_O),
                np.full(n_act, xrapm_base.XRAPM_LAM_D),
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
                {int(all_pids[act_idx[j]]): float(v[j]) for j in range(n_act)},
                float(np.percentile(v, 15)),
            )
            for k, v in vecs.items()
        }
        om, co = maps["off"]
        dm, cd = maps["def"]

        for i in idxs:
            g = pool_warm[i]
            if g.game_id in av_idx_by_gid:
                hm: Mapping[int, float] = minutes[(g.game_id, g.home_team)]
                am: Mapping[int, float] = minutes[(g.game_id, g.away_team)]
                ai = av_idx_by_gid[g.game_id]
                for arm in v4.V4_XRAPM_ARMS:
                    mp, cl = maps[arm]
                    avail_slots[arm][ai] = math.fsum(
                        (m / 48.0) * mp.get(p, cl) for p, m in hm.items()
                    ) - math.fsum((m / 48.0) * mp.get(p, cl) for p, m in am.items())
            else:
                hm = project_minutes(index, g.season, g.home_team, g.day).minutes
                am = project_minutes(index, g.season, g.away_team, g.day).minutes
            ho = math.fsum((m / 48.0) * om.get(p, co) for p, m in hm.items())
            ao_ = math.fsum((m / 48.0) * om.get(p, co) for p, m in am.items())
            hd = math.fsum((m / 48.0) * dm.get(p, cd) for p, m in hm.items())
            ad__ = math.fsum((m / 48.0) * dm.get(p, cd) for p, m in am.items())
            warm_v3_net[g.game_id] = (ho + hd) - (ao_ + ad__)
            warm_v3_od_asym[g.game_id] = (ho - ao_) - (hd - ad__)

    for arm, arr in avail_slots.items():
        if not np.isfinite(arr).all():
            raise ValueError(f"nonfinite v7 xRAPM slot diffs for {arm}")

    audit: dict[str, object] = {
        "version": V7_VERSION,
        "seasons_loaded": seasons,
        "players_total": n_p,
        "events_loaded": len(events),
        "weeks_solved": len(sorted_wks),
        "n_spm_features": 70,
        "audited_pg_seasons": [yr for yr in seasons if yr in AUDITED_PG_SHA256],
        "lam_o": xrapm_base.XRAPM_LAM_O,
        "lam_d": xrapm_base.XRAPM_LAM_D,
    }
    return avail_slots, warm_v3_net, warm_v3_od_asym, audit


def compute_new_teammate_share_diff(
    games: Sequence[Game],
    minutes: Mapping[tuple[int, str], Mapping[int, float]],
    index: BoxIndex,
    *,
    max_prior_games: int = V7_NEW_TM_MAX_GAMES,
) -> dict[int, float]:
    """Compute strictly-causal ``away_new_share - home_new_share`` for players with <5 prior team games."""
    out: dict[int, float] = {}
    for g in games:

        def _share(tm: str) -> float:
            mp = minutes.get((g.game_id, tm))
            if not mp:
                return 0.0
            tlist = index.team_games.get((g.season, tm), ())
            prior_cnt: dict[int, int] = defaultdict(int)
            for dt, gid_s in tlist:
                if dt < g.day and gid_s.startswith("002"):
                    for p_k, m_k in index.minutes.get((gid_s, tm), {}).items():
                        if m_k > 0.0:
                            prior_cnt[p_k] += 1
            return math.fsum(m for p, m in mp.items() if prior_cnt.get(p, 0) < max_prior_games) / (
                TEAM_MINUTES
            )

        out[g.game_id] = _share(g.away_team) - _share(g.home_team)
    return out


def fit_het_platt(
    pred: FloatArray,
    wins: FloatArray,
    z_inj: FloatArray,
    *,
    l2_c: float = V7_HET_PLATT_L2,
    clip_scale: float = V7_HET_PLATT_CLIP,
) -> tuple[float, float, float]:
    """Fit 1-parameter smooth heteroskedastic Platt calibration via deterministic L-BFGS-B.

    Uses smooth bounded ``clip_scale * tanh((c * z_inj) / clip_scale)`` (C-infinity everywhere)
    to eliminate clip-boundary kinks while bounding log-scale in ``(-clip_scale, +clip_scale)``.
    """

    def obj_and_grad(theta: FloatArray) -> tuple[float, FloatArray]:
        a, b, c = float(theta[0]), float(theta[1]), float(theta[2])
        u = (c * z_inj) / clip_scale
        th = np.tanh(u)
        bounded = clip_scale * th
        scale = np.exp(-bounded)
        ps = pred * scale
        lg = a + b * ps
        loss = float(np.sum(np.logaddexp(0.0, lg) - wins * lg) + l2_c * c * c)
        p_hat = 1.0 / (1.0 + np.exp(-np.clip(lg, -35.0, 35.0)))
        diff = p_hat - wins
        ga = float(np.sum(diff))
        gb = float(np.sum(diff * ps))
        d_bounded_dc = (1.0 - th * th) * z_inj
        gc = float(np.sum(diff * (-b * ps * d_bounded_dc)) + 2.0 * l2_c * c)
        return loss, np.array([ga, gb, gc], dtype=np.float64)

    res = minimize(
        obj_and_grad,
        np.array([0.0, 0.145, 0.0], dtype=np.float64),
        method="L-BFGS-B",
        jac=True,
        bounds=[(-5.0, 5.0), (1e-4, 5.0), (-1.0, 1.0)],
        options={"ftol": 1e-12, "gtol": 1e-10, "maxiter": 200},
    )
    a, b, c = float(res.x[0]), float(res.x[1]), float(res.x[2])
    if (
        not res.success
        or not (math.isfinite(a) and math.isfinite(b) and math.isfinite(c))
        or b <= 0.0
    ):
        raise ValueError(f"heteroskedastic Platt optimization failed: {res.message}")
    return a, b, c


def apply_het_platt(
    pred: FloatArray,
    z_inj: FloatArray,
    params: tuple[float, float, float],
    *,
    clip_scale: float = V7_HET_PLATT_CLIP,
) -> FloatArray:
    """Apply smooth heteroskedastic Platt parameters ``(a, b, c)`` to predictions."""
    a, b, c = params
    bounded = clip_scale * np.tanh((c * z_inj) / clip_scale)
    scale = np.exp(-bounded)
    lg = np.clip(a + b * pred * scale, -35.0, 35.0)
    return np.clip(1.0 / (1.0 + np.exp(-lg)), 1e-6, 1.0 - 1e-6)


def fit_v7_consensus_head(
    pool: Sequence[Game],
    panel_avail: Panel,
    cons_net: Mapping[int, float],
    lc_xortg_net: Mapping[int, float],
    *,
    warm_v3_net: Mapping[int, float],
    warm_v3_od_asym: Mapping[int, float],
    lt_out_diff: Mapping[int, float],
    new_tm_diff: Mapping[int, float] | None = None,
    use_ctx: bool = True,
    avail_first_season: int = v6.V6_AVAIL_FIRST_SEASON,
    od_penalty: float = v4.V4_OD_PENALTY,
    lt_out_penalty: float = v6.V6_LT_OUT_PENALTY,
) -> dict[int, Forecast]:
    """Fit v7 unified consensus head with optional 3 physical context interactions + HetPlatt(inj_tot)."""
    n = len(pool)
    if n == 0:
        raise ValueError("empty game pool")
    if use_ctx and new_tm_diff is None:
        raise ValueError("new_tm_diff required when use_ctx=True")

    y = np.array([g.margin for g in pool], dtype=np.float64)
    known = np.array([g.known_ord for g in pool], dtype=np.int64)
    days = np.array([g.day.toordinal() for g in pool], dtype=np.int64)
    years = np.array([g.season for g in pool], dtype=np.int64)
    wins = (y > 0.0).astype(np.float64)

    n_cols = 19 if use_ctx else 16
    x_rows = np.empty((n, n_cols), dtype=np.float64)
    z_inj = np.zeros(n, dtype=np.float64)

    for i, g in enumerate(pool):
        if g.season >= DEV[0]:
            nd = float(cons_net[g.game_id])
        elif g.season >= v4.V4_WARM_FIRST_SEASON:
            nd = float(warm_v3_net[g.game_id])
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
                z_inj[i] = float(h_w.lost + a_w.lost) / 100.0
                if use_ctx:
                    hca_inj_c = home_ind * (float(h_w.lost + a_w.lost) - V7_HCA_INJ_CENTER) / 100.0
                    b2b_lost = (
                        float(g.b2b_away) * float(a_w.lost) - float(g.b2b_home) * float(h_w.lost)
                    ) / 30.0
                    assert new_tm_diff is not None
                    new_tm = float(new_tm_diff.get(g.game_id, 0.0))

        od_val = float(warm_v3_od_asym[g.game_id]) if g.season >= v4.V4_WARM_FIRST_SEASON else 0.0
        base_vals = (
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
        )
        if use_ctx:
            x_rows[i] = (*base_vals, hca_inj_c, b2b_lost, new_tm)
        else:
            x_rows[i] = base_vals

    if not np.isfinite(x_rows).all():
        raise ValueError("nonfinite design matrix in v7 consensus head")

    pen_vals = [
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
    ]
    if use_ctx:
        pen_vals.extend([V7_PENALTY_HCA_INJ, V7_PENALTY_B2B_LOST, V7_PENALTY_NEW_TM])
    pen = np.diag(np.array(pen_vals, dtype=np.float64))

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
        params = fit_het_platt(pred[cal], wins[cal], z_inj[cal])
        prob[idx] = apply_het_platt(pred[idx], z_inj[idx], params)

    forecasts = {g.game_id: Forecast(float(pred[i]), float(prob[i])) for i, g in enumerate(pool)}
    require_keys(pool, forecasts)
    return forecasts
