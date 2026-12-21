"""M12 v3 Iteration 3 (#744): Return-EB-v3 Minutes, v3-xRAPM-v4 Suite & Warm O/D Consensus.

Strictly causal, fail-closed SHA-256 verified, and #691-compliant
(uses numpy.linalg.cholesky + scipy.linalg.solve_triangular exclusively).
"""

from __future__ import annotations

import hashlib
import json
import math
from collections import defaultdict
from collections.abc import Mapping, Sequence
from datetime import date
from itertools import groupby
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
from numpy.typing import NDArray
from scipy import linalg, sparse  # type: ignore[import-untyped]

from bil.data.sub13_reports import Report
from bil.evaluation.sub13_baseline import DEV, Forecast, require_keys
from bil.evaluation.sub13_rotation import Game
from bil.evaluation.sub13_workload import Panel
from bil.models import m12_direct_margin_v2 as v2
from bil.models import sub13_consensus as cons
from bil.models import sub13_xrapm as xrapm_base
from bil.models.availability_minutes import WEIGHTS as BASE_WEIGHTS
from bil.models.availability_minutes import _earlier
from bil.models.team_outcomes import TEAM_MINUTES, BoxIndex, project_minutes

FloatArray = NDArray[np.float64]

V4_VERSION = "m12-v3-xrapm-v4-issue-744-v1"
V4_CAP_MINUTES = 40.0
V4_RECOVER_RAMP = 0.80
V4_RECOVER_MIN_AVG = 8.0
V4_RECOVER_MAX_DAYS = 450
V4_REASON_SHRINK_N0 = 20.0
V4_SKILL_HL_DAYS = 500.0
V4_SKILL_SHRINK_FGA = 200.0
V4_WARM_FIRST_SEASON = 2016
V4_OD_PENALTY = 300.0
V4_SLOPE_HL_DAYS = 250.0

V4_XRAPM_ARMS: tuple[str, ...] = (
    "v3_xrapm_luck",
    "v3_xrapm_actual",
    "v3_xrapm_blend50",
    "v3_xspm_prior",
)
V4_ALL10_ARMS: tuple[str, ...] = (*cons.CORE6_ARMS, *V4_XRAPM_ARMS)
V4_FAMBAL_WEIGHTS: dict[str, float] = {
    **{arm: 0.5 / len(cons.CORE6_ARMS) for arm in cons.CORE6_ARMS},
    "v3_xrapm_luck": 0.15,
    "v3_xrapm_actual": 0.15,
    "v3_xrapm_blend50": 0.10,
    "v3_xspm_prior": 0.10,
}

# Fail-closed SHA-256 pins for features-v2-1-audited/{season}/{shot,possession_context}.parquet
# (all 11 available seasons 2014..2016, 2018..2025; 2017-18 is absent and falls back to y_pp100).
AUDITED_SHOT_SHA256: dict[int, str] = {
    2014: "3176af1018976d872c59db29f76a581a8c75a748e7bf1ead8af57d4ec0679c42",
    2015: "be2f056db55dfa2270780029bcc54c1d4e9418c5a78a0c483cd221ce772e9764",
    2016: "8eedbb675ef96491b21b2c8bae6001f56caec96056d27ef86d44c30b36324573",
    2018: "3a3225290972f1a4ce9d40a090904778ff68c808cce5fcb3a428b99bfcdafb20",
    2019: "366d0846e0dbcf968cff2bff72d50eff85e28d261ae35ba532f98f5cfd01502f",
    2020: "0c33308c63931fed50b4123db5366165751fc73c31ce0be97b38f28d0bceec1c",
    2021: "3297dbc984450e735d7ee9fc5c7ce5c4f17f676f3f647152a2a2a20f371eda11",
    2022: "3f98634419b970cade73adfb3eb8dc6f53be16023b9b9038dc4ae9151c1844b3",
    2023: "0eda7117d6d68029a5e0dbaa94fef5753169b96f105f421ad9cb7a3e1804174f",
    2024: "54d986210b50642f7649a966c341f6e4992f9bfc8bf53cabb0b4aa28779ad8d5",
    2025: "68397e726bfedffe5c178989fa3102f26ec377cf0e86fa7d3de86bfa260ce34a",
}

AUDITED_PC_SHA256: dict[int, str] = {
    2014: "623e72c3df0151677e1a901f27edf185447ed80d13111705c6864437340aaf58",
    2015: "94ce16ab83dce705e9c09491b47601f56784530374521c673a44cf67d49dc8f1",
    2016: "c6889a7166a9171fcc0d1bba3a30907b157ad7f1c3bb427ab8d239debcbb5fb0",
    2018: "e45fa4154e8af9a8cfaae88c299d0c11e3b138c93277f7e149cae49ab8b87626",
    2019: "6b8b9cd94c46cd739cf4a93825041b1ea13aff04dab5ebbd7f22528b36dff711",
    2020: "a1f7e3115f741739a5cc6ad6b01963406b261f4409ce88a301afe8aec7da002f",
    2021: "eba7c6ca2fd7510b63639c9490d404e636d8ab36ccded8632377adc121a19c7a",
    2022: "3b463bc02ecc83403eca77bf13aef302f1cae742eac6755823b6a5f5e91c095b",
    2023: "2a16052140c1d463344d1906a5352ba373daee62b4aeae9bdf6298e4f6abd120",
    2024: "be373b34da8a675348f93c1e4c1297610f6cd7973f95bb7a09a97476d6a3d7af",
    2025: "4973df3ec1535adf9b8b08643dbf34acf50e7c49511fb9e2f4a38c5023c1dc90",
}


def _verify_sha256(path: Path, expected: str) -> None:
    if not path.is_file():
        raise FileNotFoundError(f"missing pinned #744 input: {path}")
    actual = hashlib.sha256(path.read_bytes()).hexdigest()
    if actual != expected:
        raise ValueError(f"SHA-256 mismatch for {path}: expected {expected}, got {actual}")


def _cho_solve_691(g_mat: FloatArray, rhs: FloatArray) -> FloatArray:
    """Solve SPD system via numpy.linalg.cholesky + scipy.linalg.solve_triangular (#691)."""
    chol = np.linalg.cholesky(g_mat)
    y_tmp = linalg.solve_triangular(chol, rhs, lower=True, check_finite=False)
    out = linalg.solve_triangular(chol, y_tmp, lower=True, trans="T", check_finite=False)
    return np.asarray(out, dtype=np.float64)


def allocate_capped(
    weights: Mapping[int, float], cap: float = V4_CAP_MINUTES
) -> dict[int, float] | None:
    """Water-filling minute allocation with a realistic per-player cap (default 40.0 min)."""
    if not all(math.isfinite(w) and w >= 0.0 for w in weights.values()):
        raise ValueError("invalid workload weight")
    remaining = {pid: float(w) for pid, w in weights.items() if w > 0.0}
    if len(remaining) < 5:
        return None
    eff_cap = max(float(cap), TEAM_MINUTES / len(remaining) + 1e-6)
    assigned: dict[int, float] = {}
    while remaining:
        scale = (TEAM_MINUTES - eff_cap * len(assigned)) / math.fsum(remaining.values())
        capped = [p for p, w in remaining.items() if w * scale > eff_cap]
        if not capped:
            assigned.update({p: w * scale for p, w in remaining.items()})
            break
        for p in capped:
            assigned[p] = eff_cap
            del remaining[p]
    if not math.isclose(math.fsum(assigned.values()), TEAM_MINUTES, abs_tol=1e-8):
        raise ValueError("capped minutes do not sum to 240")
    return assigned


def classify_injury_reason(reason: str) -> str:
    """Map raw NBA injury report reason string to one of five pre-specified buckets."""
    rsn = reason.lower().replace("injury/illness", "")
    if "g league" in rsn or "two-way" in rsn or "on assignment" in rsn:
        return "gleague"
    if "management" in rsn or "rest" in rsn or "reconditioning" in rsn:
        return "mgmt_rest"
    if "not with team" in rsn or "personal" in rsn or "suspension" in rsn:
        return "personal"
    if "illness" in rsn or "health and safety" in rsn:
        return "illness"
    return "injury"


def load_ledger_reason_buckets(
    ledger_dir: Path,
    game_ids: set[int],
    *,
    lead_minutes: int = 30,
    expected_pins: Mapping[str, str] | None = None,
) -> dict[tuple[int, int], str]:
    """Load last pre-tip (T-lead_minutes) reason bucket per (game_id, player_id) from #669 ledger."""
    g_path = ledger_dir / "games.parquet"
    p_path = ledger_dir / "players.parquet"
    if expected_pins is not None:
        _verify_sha256(g_path, expected_pins["games.parquet"])
        _verify_sha256(p_path, expected_pins["players.parquet"])
    con = duckdb.connect()
    try:
        rows = con.execute(
            """
            WITH g AS (
                SELECT CAST(game_id AS BIGINT) AS gid, url, publication_utc
                FROM read_parquet(?)
                WHERE join_status = 'matched'
                  AND CAST(minutes_before_printed_tip AS DOUBLE) >= ?
            ),
            p AS (
                SELECT CAST(game_id AS BIGINT) AS gid, url, CAST(player_id AS BIGINT) AS pid,
                       COALESCE(reason, '') AS rsn
                FROM read_parquet(?)
                WHERE player_id IS NOT NULL AND player_id != '' AND submission_status = 'reported'
            )
            SELECT p.gid, p.pid, g.publication_utc, p.rsn
            FROM p JOIN g ON p.gid = g.gid AND p.url = g.url
            ORDER BY p.gid, p.pid, g.publication_utc
            """,
            [str(g_path), float(lead_minutes), str(p_path)],
        ).fetchall()
    finally:
        con.close()
    out: dict[tuple[int, int], str] = {}
    for gid, pid, _pub, rsn in rows:
        gi = int(gid)
        if gi in game_ids:
            out[(gi, int(pid))] = classify_injury_reason(str(rsn))
    return out


def return_eb_v3_minutes(
    games: Sequence[Game],
    panel: Panel,
    reports: Mapping[int, Report],
    index: BoxIndex,
    reason_map: Mapping[tuple[int, int], str],
    *,
    cap: float = V4_CAP_MINUTES,
    prior_n: float = cons.EB_PRIOR_N,
    reason_shrink_n0: float = V4_REASON_SHRINK_N0,
) -> tuple[dict[tuple[int, str], dict[int, float]], dict[str, Any]]:
    """Compute strictly walk-forward Return-EB-v3 projected minutes.

    Combines:
      1. Long-term returner & newly active player recovery (>10 games missed);
      2. Report-verified DNP-CD vs injury separation (strictly prior #669 reports);
      3. Realistic starter cap (40.0 min) in water-filling allocation;
      4. Hierarchical #669 reason-bucket walk-forward Empirical Bayes play rates.

    Strictly causal: every player-history lookup requires ``dt < g.day`` and every
    EB update requires ``known_ord < g.day.toordinal()``.
    """
    if prior_n <= 0.0 or not math.isfinite(prior_n):
        raise ValueError("prior_n must be positive and finite")
    if reason_shrink_n0 <= 0.0 or not math.isfinite(reason_shrink_n0):
        raise ValueError("reason_shrink_n0 must be positive and finite")

    # Pre-index normalized prior regular-season player minutes across all teams sorted by game_date.
    player_hist_all: dict[int, list[tuple[date, float]]] = defaultdict(list)
    for (_s_yr, tm), tlist in index.team_games.items():
        for dt, gid_s in tlist:
            if not gid_s.startswith("002"):
                continue
            mp = index.minutes.get((gid_s, tm), {})
            tot = math.fsum(mp.values())
            if tot > 0.0:
                for p, m in mp.items():
                    player_hist_all[p].append((dt, m * TEAM_MINUTES / tot))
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
            p0 = cur_base[st]
            if not bkt:
                return p0
            c = sub_counts.get((st, bkt), 0.0)
            pl = sub_plays.get((st, bkt), 0.0)
            return (pl + reason_shrink_n0 * p0) / (c + reason_shrink_n0)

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
                        m
                        for dt, m in player_hist_all.get(pid_r, [])
                        if dt < g.day and (g.day - dt).days <= V4_RECOVER_MAX_DAYS
                    ]
                    if ph:
                        recent_m = ph[-10:]
                        est_m = math.fsum(recent_m) / len(recent_m)
                        if est_m >= V4_RECOVER_MIN_AVG:
                            cand_base[pid_r] = est_m * V4_RECOVER_RAMP
                            recovered_total += 1

                weights: dict[int, float] = {}
                for pid, baseline_m in cand_base.items():
                    hist_m = [
                        ln.get(pid, 0.0) * TEAM_MINUTES / tot
                        for ln, tot in zip(lines, totals, strict=True)
                    ]
                    pos_m = [m for m in hist_m if m > 0.0][-5:]
                    cond_m = math.fsum(pos_m) / len(pos_m) if pos_m else baseline_m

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

                alloc = allocate_capped(weights, cap=cap)
                minutes_out[(g.game_id, team)] = (
                    alloc if alloc is not None else dict(side_w.minutes["return"])
                )

                # Enqueue strictly matured observations for future days (> known_ord).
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
        "recovered_player_games": recovered_total,
        "dnp_cd_suppressed": dnp_suppressed_total,
        "final_base_rates": {s: base_plays[s] / base_counts[s] for s in cons.EB_STATUSES},
    }
    return minutes_out, audit


def _build_shooter_skill_xpts_deltas(
    data_root: Path, seasons: Sequence[int]
) -> dict[int, dict[tuple[int, int], float]]:
    """Build strictly-causal shooter-skill spatial xPTS deltas per (season -> (gc, pseq) -> delta_pp100).

    Verifies SHA-256 pins on every loaded shot.parquet and possession_context.parquet.
    Processes seasons chronologically and updates shooter skill strictly AFTER scoring all
    shots on each game_date so dev (2014..2022) matches stress (2014..2025) bit-for-bit.
    """
    con = duckdb.connect()
    p_state: dict[int, list[float]] = {}  # pid -> [fga, diff_pts_minus_xpts, last_ord]
    out: dict[int, dict[tuple[int, int], float]] = {}
    try:
        for yr in sorted(seasons):
            if yr not in AUDITED_SHOT_SHA256:
                out[yr] = {}
                continue
            lbl = f"{yr}-{str(yr + 1)[-2:]}"
            sp = data_root / "processed" / "features-v2-1-audited" / lbl / "shot.parquet"
            pp = (
                data_root
                / "processed"
                / "features-v2-1-audited"
                / lbl
                / "possession_context.parquet"
            )
            _verify_sha256(sp, AUDITED_SHOT_SHA256[yr])
            _verify_sha256(pp, AUDITED_PC_SHA256[yr])
            rows = con.execute(
                """
                WITH s AS (
                    SELECT CAST(game_id AS BIGINT) AS gc, stream_revision, seq, team_id,
                           CAST(player_id AS BIGINT) AS pid, game_date,
                           COALESCE(xpts, CAST(made * (2 + three) AS DOUBLE)) AS xp,
                           COALESCE(CAST(made * (2 + three) AS DOUBLE), 0.0) AS ap
                    FROM read_parquet(?)
                    WHERE season_type = 'regular'
                ),
                pc AS (
                    SELECT CAST(game_id AS BIGINT) AS gc, stream_revision, possession_seq,
                           start_seq, end_seq, offense_team_id
                    FROM read_parquet(?)
                    WHERE season_type = 'regular'
                )
                SELECT s.game_date, pc.gc, pc.possession_seq, s.pid, s.xp, s.ap
                FROM s JOIN pc
                  ON s.gc = pc.gc AND s.stream_revision = pc.stream_revision
                 AND s.team_id = pc.offense_team_id
                 AND s.seq >= pc.start_seq AND s.seq <= pc.end_seq
                ORDER BY s.game_date, pc.gc, pc.possession_seq, s.seq, s.pid
                """,
                [str(sp), str(pp)],
            ).fetchall()

            by_day: dict[int, list[tuple[int, int, int, float, float]]] = defaultdict(list)
            for gdt, gc, pseq, pid, xp, ap in rows:
                if xp is None or ap is None:
                    continue
                by_day[gdt.toordinal()].append((int(gc), int(pseq), int(pid), float(xp), float(ap)))

            yr_map: dict[tuple[int, int], float] = {}
            for d_ord in sorted(by_day):
                day_shots = by_day[d_ord]
                for gc, pseq, pid, xp, ap in day_shots:
                    st = p_state.get(pid)
                    if st is not None and st[0] > 0.0:
                        dec = 2.0 ** (-max(0, d_ord - int(st[2])) / V4_SKILL_HL_DAYS)
                        bonus = (st[1] * dec) / (st[0] * dec + V4_SKILL_SHRINK_FGA)
                    else:
                        bonus = 0.0
                    key = (gc, pseq)
                    yr_map[key] = yr_map.get(key, 0.0) + (xp + bonus - ap) * 100.0
                for _gc, _pseq, pid, xp, ap in day_shots:
                    st = p_state.get(pid)
                    if st is None:
                        p_state[pid] = [1.0, ap - xp, float(d_ord)]
                    else:
                        dec = 2.0 ** (-max(0, d_ord - int(st[2])) / V4_SKILL_HL_DAYS)
                        st[0] = st[0] * dec + 1.0
                        st[1] = st[1] * dec + (ap - xp)
                        st[2] = float(d_ord)
            out[yr] = yr_map
    finally:
        con.close()
    return out


def _load_full_matchups_11(data_root: Path, last_season: int) -> dict[tuple[int, int], FloatArray]:
    """Load full 11-feature numerator/denominator vectors from SHA-256-pinned matchups-v2-reviewed."""
    con = duckdb.connect()
    out: dict[tuple[int, int], FloatArray] = {}
    try:
        for yr in range(2017, last_season + 1):
            p = data_root / "processed" / "matchups-v2-reviewed" / f"{yr}.parquet"
            if yr not in xrapm_base.MATCHUPS_SHA256:
                raise ValueError(f"missing matchups-v2 SHA-256 pin for {yr}")
            _verify_sha256(p, xrapm_base.MATCHUPS_SHA256[yr])
            rows = con.execute(
                """
                SELECT CAST(game_id AS BIGINT), CAST(player_id AS BIGINT),
                       COALESCE(CAST(partial_possessions AS DOUBLE), 0.0),
                       COALESCE(CAST(rating_weighted AS DOUBLE), 0.0), COALESCE(CAST(rating_pp AS DOUBLE), 0.0),
                       COALESCE(CAST(usage_weighted AS DOUBLE), 0.0), COALESCE(CAST(usage_pp AS DOUBLE), 0.0),
                       COALESCE(CAST(creation_weighted AS DOUBLE), 0.0), COALESCE(CAST(creation_pp AS DOUBLE), 0.0),
                       COALESCE(CAST(star_pp AS DOUBLE), 0.0),
                       COALESCE(CAST(guard_pp AS DOUBLE), 0.0), COALESCE(CAST(forward_pp AS DOUBLE), 0.0), COALESCE(CAST(center_pp AS DOUBLE), 0.0),
                       COALESCE(CAST(two_fgm AS DOUBLE), 0.0), COALESCE(CAST(two_fga AS DOUBLE), 0.0),
                       COALESCE(CAST(three_fgm AS DOUBLE), 0.0), COALESCE(CAST(three_fga AS DOUBLE), 0.0),
                       COALESCE(CAST(help_blocks AS DOUBLE), 0.0), COALESCE(CAST(help_blocks_pp AS DOUBLE), 0.0),
                       COALESCE(CAST(switches AS DOUBLE), 0.0), COALESCE(CAST(switches_pp AS DOUBLE), 0.0),
                       COALESCE(CAST(tov AS DOUBLE), 0.0), COALESCE(CAST(tov_pp AS DOUBLE), 0.0)
                FROM read_parquet(?)
                """,
                [str(p)],
            ).fetchall()
            for r in rows:
                out[(int(r[0]), int(r[1]))] = np.array([float(x) for x in r[2:]], dtype=np.float64)
    finally:
        con.close()
    return out


def _append_unit_matchups_11(
    all_pids: Sequence[int],
    pid_to_idx: Mapping[int, int],
    base_snaps: Mapping[tuple[int, int], tuple[FloatArray, NDArray[np.bool_]]],
    events: Sequence[tuple[int, int, int, int, tuple[float, ...]]],
    cutoffs: Sequence[tuple[int, int]],
    m_full: Mapping[tuple[int, int], FloatArray],
) -> dict[tuple[int, int], tuple[FloatArray, NDArray[np.bool_]]]:
    """Append 11 active-standardized matchup features strictly before each cutoff."""
    n_p = len(all_pids)
    hl = xrapm_base.XRAPM_SLOW_HL
    m_acc = np.zeros((n_p, 21), dtype=np.float64)
    m_last = np.zeros(n_p, dtype=np.int64)
    out: dict[tuple[int, int], tuple[FloatArray, NDArray[np.bool_]]] = {}
    ev_i = 0
    n_ev = len(events)

    for season, cutoff in sorted(set(cutoffs)):
        while ev_i < n_ev and events[ev_i][1] < cutoff:
            _yr, ko, gid, pid, _vals = events[ev_i]
            idx = pid_to_idx[pid]
            mv = m_full.get((gid, pid))
            if mv is not None and mv[0] > 0.0:
                if m_last[idx] > 0 and ko > m_last[idx]:
                    m_acc[idx] *= 2.0 ** (-(ko - m_last[idx]) / hl)
                m_acc[idx] += mv
                m_last[idx] = ko
            ev_i += 1

        fb, active = base_snaps[(season, cutoff)]
        dt_m = np.maximum(0, cutoff - m_last)
        ma = m_acc * np.where(m_last > 0, np.power(2.0, -dt_m / hl), 0.0)[:, None]
        pp = ma[:, 0]
        has_m = pp > 10.0
        raw_m = np.full((n_p, 11), np.nan, dtype=np.float64)
        raw_m[:, 0] = np.where(ma[:, 2] > 5.0, ma[:, 1] / np.maximum(ma[:, 2], 1e-6), np.nan)
        raw_m[:, 1] = np.where(ma[:, 4] > 5.0, ma[:, 3] / np.maximum(ma[:, 4], 1e-6), np.nan)
        raw_m[:, 2] = np.where(ma[:, 6] > 5.0, ma[:, 5] / np.maximum(ma[:, 6], 1e-6), np.nan)
        raw_m[:, 3] = np.where(has_m, ma[:, 7] / np.maximum(pp, 1e-6), np.nan)
        raw_m[:, 4] = np.where(has_m, ma[:, 8] / np.maximum(pp, 1e-6), np.nan)
        raw_m[:, 5] = np.where(has_m, ma[:, 10] / np.maximum(pp, 1e-6), np.nan)
        raw_m[:, 6] = np.where(ma[:, 12] > 1.0, (ma[:, 11] + 15.6) / (ma[:, 12] + 30.0), np.nan)
        raw_m[:, 7] = np.where(ma[:, 14] > 1.0, (ma[:, 13] + 10.8) / (ma[:, 14] + 30.0), np.nan)
        raw_m[:, 8] = np.where(ma[:, 16] > 10.0, 100.0 * ma[:, 15] / (ma[:, 16] + 100.0), np.nan)
        raw_m[:, 9] = np.where(ma[:, 18] > 10.0, 100.0 * ma[:, 17] / (ma[:, 18] + 100.0), np.nan)
        raw_m[:, 10] = np.where(ma[:, 20] > 10.0, 100.0 * ma[:, 19] / (ma[:, 20] + 100.0), np.nan)

        m_std = np.zeros_like(raw_m)
        for j in range(11):
            ok = active & np.isfinite(raw_m[:, j])
            if int(np.count_nonzero(ok)) >= 20:
                mu = float(np.mean(raw_m[ok, j]))
                sd = float(np.std(raw_m[ok, j]))
                if sd > 1e-6:
                    m_std[ok, j] = np.clip((raw_m[ok, j] - mu) / sd, -4.0, 4.0)
        out[(season, cutoff)] = (np.concatenate([fb, m_std], axis=1), active)
    return out


def _load_panel_blocks_3target(
    panel_cache_dir: Path,
    xpts_by_yr: Mapping[int, Mapping[tuple[int, int], float]],
    seasons: Sequence[int],
) -> tuple[
    list[int],
    dict[int, int],
    dict[int, int],
    dict[tuple[int, int], tuple[Any, FloatArray, FloatArray, FloatArray, int]],
    set[tuple[int, int]],
]:
    """Load SHA-256-verified panel-cache-v2 sparse weekly Gram blocks with 3 RHS targets:
    ``y_luck_pp100``, ``y_pp100``, and ``y_blend50 = 0.5*y_pp100 + 0.5*y_skill_xpts``.
    """
    from bil.evaluation.sub13_shotquality import PANEL_CACHE_MANIFEST_SHA256

    manifest_path = panel_cache_dir / "manifest.json"
    _verify_sha256(manifest_path, PANEL_CACHE_MANIFEST_SHA256)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    season_meta = manifest["seasons"]

    yrs = sorted(seasons)
    season_paths: dict[int, Path] = {}
    all_pid_set: set[int] = set()
    for yr in yrs:
        entry = season_meta.get(str(yr))
        if not isinstance(entry, dict):
            raise ValueError(f"missing panel-cache-v2 manifest entry for {yr}")
        p = panel_cache_dir / str(entry["file"])
        _verify_sha256(p, str(entry["sha256"]))
        season_paths[yr] = p
        z = np.load(p, allow_pickle=False)
        all_pid_set.update(int(x) for x in np.unique(z["seg_offense"]) if int(x) > 0)
        all_pid_set.update(int(x) for x in np.unique(z["seg_defense"]) if int(x) > 0)

    all_pids = sorted(all_pid_set)
    pid_to_idx = {p: i for i, p in enumerate(all_pids)}
    n_p = len(all_pids)
    dim = 2 * n_p + 9
    off_base, def_base = 9, 9 + n_p
    lut = np.full(max(all_pids) + 1, -1, dtype=np.int64)
    for idx_p, pid_val in enumerate(all_pids):
        lut[pid_val] = idx_p

    blocks: dict[tuple[int, int], tuple[Any, FloatArray, FloatArray, FloatArray, int]] = {}
    starters: set[tuple[int, int]] = set()
    first_seen_mature: dict[int, int] = {}

    for yr in yrs:
        z = np.load(season_paths[yr], allow_pickle=False)
        reg = z["regular"].astype(bool)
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
        sp = old_to_new[z["seg_possession"]]
        keep = sp >= 0
        sp = sp[keep]
        sh = z["seg_share"][keep].astype(np.float64)
        so = z["seg_offense"][keep]
        sd = z["seg_defense"][keep]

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
            g_w = (xw_sqrt.T @ xw_sqrt).tocsr()
            hl_w = np.asarray(xw.T @ (ww * y_luck[m])).ravel()
            ha_w = np.asarray(xw.T @ (ww * y_act[m])).ravel()
            hb_w = np.asarray(xw.T @ (ww * y_blend[m])).ravel()
            blocks[(yr, int(wk))] = (g_w, hl_w, ha_w, hb_w, int(ko[m].max()) + 1)

    return all_pids, pid_to_idx, first_seen_mature, blocks, starters


def compute_v4_xrapm_suite(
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
    """Compute strictly-causal v3-xRAPM-v4 suite across 2016..last_season.

    Returns ``(avail_slots, warm_v3_net, warm_v3_od_asym, audit)`` where:
      - ``avail_slots`` maps each arm in ``V4_XRAPM_ARMS`` to a length-``len(avail_games)`` array.
      - ``warm_v3_net`` maps ``game_id`` (for ``season >= 2016``) to the 3-target average net diff.
      - ``warm_v3_od_asym`` maps ``game_id`` (for ``season >= 2016``) to ``(off_diff - def_diff)``.
    """
    if not avail_games:
        empty = {arm: np.empty(0, dtype=np.float64) for arm in V4_XRAPM_ARMS}
        return empty, {}, {}, {"games": 0}

    last_season = max(g.season for g in avail_games)
    seasons = list(range(xrapm_base.XRAPM_FIRST_SEASON, last_season + 1))

    xpts_by_yr = _build_shooter_skill_xpts_deltas(data_root, seasons)
    all_pids, pid_to_idx, first_seen, blocks, starters = _load_panel_blocks_3target(
        panel_cache_dir, xpts_by_yr, seasons
    )
    p_shots = xrapm_base.build_player_spatial_shots(data_root, seasons)
    birth_ord, draft_info, ncaa_by_pid, syn_by_pid_yr, matchup_map = (
        xrapm_base._load_auxiliary_priors(data_root, last_season)
    )
    events = xrapm_base._load_player_events(
        data_root, seasons, pid_to_idx, starters, p_shots, matchup_map
    )
    m_full = _load_full_matchups_11(data_root, last_season)

    pool_warm = [g for g in pool if g.season >= V4_WARM_FIRST_SEASON]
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
    feat_snaps = _append_unit_matchups_11(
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
    for s in range(V4_WARM_FIRST_SEASON, last_season + 1):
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
    avail_slots = {arm: np.zeros(n_av, dtype=np.float64) for arm in V4_XRAPM_ARMS}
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
        sol = _cho_solve_691(g_acc, rhs)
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
                for arm in V4_XRAPM_ARMS:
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
            raise ValueError(f"nonfinite v4 xRAPM slot diffs for {arm}")

    audit: dict[str, object] = {
        "version": V4_VERSION,
        "seasons_loaded": seasons,
        "warm_first_season": V4_WARM_FIRST_SEASON,
        "players_total": n_p,
        "events_loaded": len(events),
        "weeks_solved": len(sorted_wks),
        "n_spm_features": 65,
        "skill_xpts_seasons": [yr for yr in seasons if yr in AUDITED_SHOT_SHA256],
        "lam_o": xrapm_base.XRAPM_LAM_O,
        "lam_d": xrapm_base.XRAPM_LAM_D,
    }
    return avail_slots, warm_v3_net, warm_v3_od_asym, audit


def fit_v4_consensus_head(
    pool: Sequence[Game],
    panel: Panel,
    cons_net: Mapping[int, float],
    lc_xortg_net: Mapping[int, float] | None = None,
    *,
    warm_v3_net: Mapping[int, float] | None = None,
    warm_v3_od_asym: Mapping[int, float] | None = None,
    od_penalty: float = V4_OD_PENALTY,
) -> dict[int, Forecast]:
    """Fit unified consensus head with 2016-2020 warm v3-xRAPM + warm O/D asymmetry + LC xORTG."""
    n = len(pool)
    if n == 0:
        raise ValueError("empty game pool")
    if od_penalty <= 0.0 or not math.isfinite(od_penalty):
        raise ValueError("od_penalty must be positive and finite")

    y = np.array([g.margin for g in pool], dtype=np.float64)
    known = np.array([g.known_ord for g in pool], dtype=np.int64)
    days = np.array([g.day.toordinal() for g in pool], dtype=np.int64)
    years = np.array([g.season for g in pool], dtype=np.int64)
    use_od = warm_v3_od_asym is not None

    n_cols = 15 if use_od else 14
    x_rows = np.empty((n, n_cols), dtype=np.float64)
    for i, g in enumerate(pool):
        if g.season >= DEV[0]:
            nd = float(cons_net[g.game_id])
        elif warm_v3_net is not None and g.season >= V4_WARM_FIRST_SEASON:
            nd = float(warm_v3_net[g.game_id])
        else:
            nd = float(cons_net[g.game_id])
        pace_dev = float(g.pace_rolling) - v2.PACE_CENTER
        is_avail = g.season >= DEV[0]
        lost_30 = largest_30 = 0.0
        if is_avail:
            h_w, a_w = panel[g.game_id]
            lost_30 = (a_w.lost - h_w.lost) / 30.0
            largest_30 = (a_w.largest - h_w.largest) / 30.0
        home_ind = 0.0 if g.neutral else 1.0
        base_row = (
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
        )
        if use_od:
            assert warm_v3_od_asym is not None
            od_val = float(warm_v3_od_asym[g.game_id]) if g.season >= V4_WARM_FIRST_SEASON else 0.0
            x_rows[i] = (*base_row, od_val)
        else:
            x_rows[i] = base_row

    if not np.isfinite(x_rows).all():
        raise ValueError("nonfinite design matrix in v4 consensus head")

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
    ]
    if use_od:
        pen_vals.append(float(od_penalty))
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
        beta = np.linalg.solve(x_tr.T @ x_tr + pen, x_tr.T @ y[tr])
        pred1[idx] = x_rows[idx] @ beta

    pred = pred1.copy()
    if lc_xortg_net is not None:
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
        alpha, slope = v2.fit_platt(pred[cal], y[cal] > 0, 14.0)
        if slope <= 0.0:
            raise ValueError("nonpositive Platt calibration slope")
        prob[idx] = v2.platt_prob(pred[idx], 14.0, alpha, slope)

    forecasts = {g.game_id: Forecast(float(pred[i]), float(prob[i])) for i, g in enumerate(pool)}
    require_keys(pool, forecasts)
    return forecasts
