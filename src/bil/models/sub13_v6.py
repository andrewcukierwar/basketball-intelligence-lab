"""Issue #748 M12 v3-xRAPM-v6: Extended 2018-2026 SDV Injury Ledger, T-30 Gap Backfill
& Long-Term Absence-Shock Head.

Strictly causal, fail-closed SHA-256 verified on all external SDV injury reports, crosswalks,
and ESPN tipoff schedules, and #691-compliant (reuses ``sub13_v4.compute_v4_xrapm_suite``
without modifying any RAPM decay/regularization hyperparameters).
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Mapping, Sequence
from datetime import date, datetime, timedelta, timezone
from itertools import groupby
from pathlib import Path
from zoneinfo import ZoneInfo

import duckdb
import numpy as np

from bil.data.sub13_reports import Report, _Block
from bil.evaluation.sub13_baseline import DEV, Forecast, require_keys
from bil.evaluation.sub13_rotation import Game
from bil.evaluation.sub13_workload import Panel
from bil.models import m12_direct_margin_v2 as v2
from bil.models import sub13_consensus as cons
from bil.models import sub13_v4 as v4
from bil.models.team_outcomes import TEAM_MINUTES, BoxIndex

V6_VERSION = "sub13-v6-issue-748-v1"
V6_AVAIL_FIRST_SEASON = 2018
V6_LT_OUT_MIN_AVG = 12.0
V6_LT_OUT_MAX_DAYS = 450
V6_LT_OUT_PENALTY = 250.0

ET = ZoneInfo("America/New_York")
UTC = timezone.utc

SDV_INJURY_REL_DIR = Path("raw/sdv-injury-reports-748")

SDV_INJURY_SHA256: dict[int, str] = {
    2018: "adb988a85b4592f456574c57e472aceb6c8e0461eea4b9f6e34b6476d04f9209",
    2019: "f5c08c6fe71f914433e8633de9da60a86add1cd99e4eace62c0397d85d5e42bc",
    2020: "3a0d8b546ee36231e4717c0f01b49f56d3ffe982525ac0c26943c27cca091770",
    2021: "9788575c97862f931a55e6582c0e6b2a5c0e0b49af2d34b4d364e73992485dc4",
    2022: "a11e69bbd37ae8e9f77cd5b39b52177e6c0a46a9813558d5fe1b3f01f1516dff",
    2023: "884da7cfacefaafa8be7e54f98fffa80b11b9dcc328a9a822fb3450f6534539c",
    2024: "b48be65101c922683a745f6b81c87f019c9b6c990fa41dfc24863492037d1cf8",
    2025: "c81116b17c0059c70d3592a83b8869b34aa5e56c9a5072628ab31c828ab501fa",
}

SDV_CROSSWALK_SHA256: dict[int, str] = {
    2018: "e61a6eacb444730b66af6ce8192b9cbd5588b300d91eb9532025fd8809e67ced",
    2019: "a383b281e8bf39a02000631f35db7d04b9c12b5f9a1cb5f2301071143c6ad147",
    2020: "dd0822f9342cfa7e49776a06e1f329253ad2a69da18d2e4a61ee9daebef4824f",
    2021: "6b8a0681692f36741180af7e4e1654c5a9cdbdd4bef9670bf3f7f5cd5aa41dbb",
    2022: "ea65e8504a45fb47e9098ee67f603e92a69a1f2c71001beb1bb9d6c9190de071",
    2023: "7ff7392cb6598eb87d3f88b2f1fd578d80075f9dcd55d61fe8edf52233aa9f18",
    2024: "7a7e2b43625d289c4f72a59ee9e9e1a5299a22dec85744d05896872e487ff103",
    2025: "cbe868988744cda22b0297bf3368ec1129e94b670f0a21e9da2ae5ea5aee7757",
}

SDV_ESPN_SCHED_SHA256: dict[int, str] = {
    2018: "f00e6ac49c47ac34168f0b932fad74b0b17f03230b39e67eaf02424e3109eae3",
    2019: "402485c4c3638838eade99aeba795bc0dda869c29089a5062baa28a34bd3b752",
    2020: "0c2eab5b22cc956646ac0351ddf6110d9527e46f4ee4d9200bf2945051688392",
    2021: "e3a764147f108c6fb3883eaa5617234ab41aa95e668dd7eb9506616c8a953d2f",
    2022: "9532db81a254b2ea9982111fbea970bb61ea34b6aa3fc4607b2cad17ba55c60b",
    2023: "2069783562b531b91ee9ad6a85358761ad6a611ce3291a60ed124bb978969b63",
    2024: "239829fdcf99629ee682bca4d6d0a6709b3c095be39c39f425664754ae1a979e",
    2025: "b3884aa4aa276d1fcafc71b69394675904a968902068bff634932e5d7afacae4",
}

_STATUS_NORM: dict[str, str] = {
    "out": "out",
    "doubtful": "doubtful",
    "questionable": "questionable",
    "probable": "probable",
    "available": "available",
}


def _parse_utc_iso(raw: str) -> datetime:
    s = str(raw).strip()
    if s.endswith("Z"):
        return datetime.fromisoformat(s[:-1]).replace(tzinfo=UTC)
    return datetime.fromisoformat(s).astimezone(UTC)


def load_sdv_reports_t30(
    data_root: Path,
    games: Sequence[Game],
    *,
    lead_minutes: int = 30,
    origin_overrides: Mapping[int, datetime] | None = None,
) -> tuple[dict[int, Report], dict[tuple[int, int], str], dict[str, int]]:
    """Load strictly T-30 official NBA injury reports from SHA-256-pinned SDV parquets.

    Each team within a game selects its own latest submitted report timestamp satisfying
    ``report_datetime_utc <= origin`` (excluding placeholder ``NOT YET SUBMITTED`` rows),
    where ``origin = min(espn_tip_utc - lead_minutes, origin_overrides[gid])`` when an
    override is supplied.
    """
    if not games:
        return {}, {}, {"games_loaded": 0, "teams_reported": 0}
    seasons = sorted({g.season for g in games if g.season >= V6_AVAIL_FIRST_SEASON})
    if not seasons:
        return {}, {}, {"games_loaded": 0, "teams_reported": 0}

    tip_map: dict[int, datetime] = {}
    with duckdb.connect() as db:
        for yr in seasons:
            yr_end = yr + 1
            cw_path = data_root / f"raw/m12-sdv/crosswalk/nba_schedule_crosswalk_{yr_end}.parquet"
            es_path = data_root / f"raw/m12-sdv/espn/nba_schedule_{yr_end}.parquet"
            if yr not in SDV_CROSSWALK_SHA256 or yr not in SDV_ESPN_SCHED_SHA256:
                raise ValueError(f"no pinned SDV schedule/crosswalk for season {yr}")
            v4._verify_sha256(cw_path, SDV_CROSSWALK_SHA256[yr])
            v4._verify_sha256(es_path, SDV_ESPN_SCHED_SHA256[yr])
            rows = db.execute(
                """
                SELECT CAST(c.nba_game_id AS BIGINT), e.start_date
                FROM read_parquet(?) c
                JOIN read_parquet(?) e
                  ON CAST(c.espn_game_id AS BIGINT) = CAST(e.game_id AS BIGINT)
                WHERE c.nba_game_id LIKE '002%' AND e.start_date IS NOT NULL
                """,
                [str(cw_path), str(es_path)],
            ).fetchall()
            for gid, sd_str in rows:
                tip_map[int(gid)] = _parse_utc_iso(str(sd_str))

    games_by_id = {g.game_id: g for g in games if g.season >= V6_AVAIL_FIRST_SEASON}
    team_latest_ts: dict[tuple[int, str], datetime] = {}
    team_rows_at_ts: dict[
        tuple[int, str, datetime], list[tuple[int | None, str | None, str | None]]
    ] = defaultdict(list)

    with duckdb.connect() as db:
        for yr in seasons:
            yr_end = yr + 1
            inj_path = data_root / SDV_INJURY_REL_DIR / f"injury_report_{yr_end}.parquet"
            if yr not in SDV_INJURY_SHA256:
                raise ValueError(f"no pinned SDV injury report for season {yr}")
            v4._verify_sha256(inj_path, SDV_INJURY_SHA256[yr])
            rows = db.execute(
                """
                SELECT CAST(game_id AS BIGINT), report_datetime, CAST(team_id AS VARCHAR),
                       person_id, current_status, reason
                FROM read_parquet(?)
                WHERE game_id LIKE '002%'
                """,
                [str(inj_path)],
            ).fetchall()
            for gid, rdt, tid, pid, st, rsn in rows:
                gid_i = int(gid)
                g = games_by_id.get(gid_i)
                if g is None or gid_i not in tip_map or tid is None:
                    continue
                tm = str(tid)
                if tm not in (g.home_team, g.away_team):
                    continue
                if rsn is not None and "NOT YET SUBMITTED" in str(rsn).upper():
                    continue
                espn_origin = tip_map[gid_i] - timedelta(minutes=lead_minutes)
                if origin_overrides is not None and gid_i in origin_overrides:
                    origin = min(espn_origin, origin_overrides[gid_i])
                else:
                    origin = espn_origin
                rdt_utc = rdt.replace(tzinfo=ET).astimezone(UTC)
                if rdt_utc > origin:
                    continue
                key_t = (gid_i, tm)
                prev = team_latest_ts.get(key_t)
                if prev is None or rdt_utc > prev:
                    team_latest_ts[key_t] = rdt_utc
                team_rows_at_ts[(gid_i, tm, rdt_utc)].append(
                    (
                        int(pid) if pid is not None else None,
                        str(st).lower() if st is not None else None,
                        str(rsn) if rsn is not None else None,
                    )
                )

    out_reports: dict[int, Report] = {}
    out_reasons: dict[tuple[int, int], str] = {}
    teams_reported = 0

    gids_with_any = sorted({gid_i for gid_i, _ in team_latest_ts})
    for gid_i in gids_with_any:
        g = games_by_id[gid_i]
        espn_origin = tip_map[gid_i] - timedelta(minutes=lead_minutes)
        origin = (
            min(espn_origin, origin_overrides[gid_i])
            if (origin_overrides is not None and gid_i in origin_overrides)
            else espn_origin
        )
        teams_ord = (g.away_team, g.home_team)
        blocks: list[_Block] = []
        pub_ts_list: list[datetime] = []
        for tm in teams_ord:
            ts = team_latest_ts.get((gid_i, tm))
            if ts is None:
                blocks.append(_Block(reason="missing_team", statuses=None, unmatched=0))
                continue
            pub_ts_list.append(ts)
            per_player: dict[int, str] = {}
            unmatched = 0
            for pid, st, rsn in team_rows_at_ts[(gid_i, tm, ts)]:
                if st is None or st not in _STATUS_NORM:
                    continue
                if pid is None:
                    unmatched += 1
                    continue
                norm_st = _STATUS_NORM[st]
                per_player[pid] = norm_st
                if norm_st in cons.EB_STATUSES:
                    out_reasons[(gid_i, pid)] = v4.classify_injury_reason(rsn or "")
            blocks.append(
                _Block(
                    reason="reported",
                    statuses=tuple(sorted(per_player.items())),
                    unmatched=unmatched,
                )
            )
            teams_reported += 1
        published = max(pub_ts_list)
        if published > origin:
            raise ValueError(f"SDV report clock violation at game {gid_i}")
        out_reports[gid_i] = Report(
            day=g.day,
            origin=origin,
            published=published,
            teams=teams_ord,
            _blocks=(blocks[0], blocks[1]),
        )

    audit = {"games_loaded": len(out_reports), "teams_reported": teams_reported}
    return out_reports, out_reasons, audit


def merge_reports_with_sdv_backfill(
    games_18_plus: Sequence[Game],
    reports_669: Mapping[int, Report],
    reasons_669: Mapping[tuple[int, int], str],
    sdv_reports: Mapping[int, Report],
    sdv_reasons: Mapping[tuple[int, int], str],
) -> tuple[dict[int, Report], dict[tuple[int, int], str], dict[str, int]]:
    """Combine pre-2021 SDV reports with #669 primary (2021+) and fail-closed SDV gap backfill."""
    merged_reports: dict[int, Report] = {}
    merged_reasons: dict[tuple[int, int], str] = {}
    pre2021_games = 0
    backfilled_teams = 0

    for g in games_18_plus:
        gid = g.game_id
        if g.season < DEV[0]:
            rs = sdv_reports.get(gid)
            if rs is not None:
                if rs.day != g.day or (rs.published is not None and rs.published > rs.origin):
                    raise ValueError(f"invalid pre-2021 SDV report clock at {gid}")
                merged_reports[gid] = rs
                pre2021_games += 1
                for tm in rs.teams:
                    sts = rs.team_statuses(tm)
                    if sts:
                        for pid, st in sts.items():
                            if st in cons.EB_STATUSES and (gid, pid) in sdv_reasons:
                                merged_reasons[(gid, pid)] = sdv_reasons[(gid, pid)]
            continue

        r6 = reports_669.get(gid)
        rs = sdv_reports.get(gid)
        if r6 is None:
            if rs is not None:
                if rs.day != g.day or (rs.published is not None and rs.published > rs.origin):
                    raise ValueError(f"invalid SDV backfill report clock at {gid}")
                merged_reports[gid] = rs
                for tm in rs.teams:
                    sts = rs.team_statuses(tm)
                    if sts is not None:
                        backfilled_teams += 1
                        for pid, st in sts.items():
                            if st in cons.EB_STATUSES and (gid, pid) in sdv_reasons:
                                merged_reasons[(gid, pid)] = sdv_reasons[(gid, pid)]
            continue

        new_blocks: list[_Block] = []
        changed = False
        pub_candidates: list[datetime] = []
        if r6.published is not None:
            pub_candidates.append(r6.published)
        for idx_t, tm in enumerate(r6.teams):
            sts6 = r6.team_statuses(tm)
            if r6.reason(tm) == "reported" and sts6 is not None:
                new_blocks.append(r6._blocks[idx_t])
                for pid, st in sts6.items():
                    if st in cons.EB_STATUSES and (gid, pid) in reasons_669:
                        merged_reasons[(gid, pid)] = reasons_669[(gid, pid)]
            elif (
                rs is not None
                and rs.day == g.day
                and rs.reason(tm) == "reported"
                and rs.team_statuses(tm) is not None
            ):
                if rs.published is None or rs.published > r6.origin or rs.published > rs.origin:
                    raise ValueError(f"SDV backfill exceeds #669 T-30 clock at {gid}")
                idx_s = rs.teams.index(tm)
                new_blocks.append(rs._blocks[idx_s])
                pub_candidates.append(rs.published)
                changed = True
                backfilled_teams += 1
                sts_s = rs.team_statuses(tm)
                assert sts_s is not None
                for pid, st in sts_s.items():
                    if st in cons.EB_STATUSES and (gid, pid) in sdv_reasons:
                        merged_reasons[(gid, pid)] = sdv_reasons[(gid, pid)]
            else:
                new_blocks.append(r6._blocks[idx_t])
        if changed:
            new_pub = max(pub_candidates)
            if new_pub > r6.origin:
                raise ValueError(f"merged report exceeds T-30 origin at {gid}")
            merged_reports[gid] = Report(
                day=r6.day,
                origin=r6.origin,
                published=new_pub,
                teams=r6.teams,
                _blocks=(new_blocks[0], new_blocks[1]),
            )
        else:
            merged_reports[gid] = r6

    audit = {
        "pre2021_sdv_games": pre2021_games,
        "backfilled_2021_plus_teams": backfilled_teams,
    }
    return merged_reports, merged_reasons, audit


def compute_long_term_out_diff(
    games: Sequence[Game],
    panel: Panel,
    reports: Mapping[int, Report],
    index_warm: BoxIndex,
    *,
    min_avg_minutes: float = V6_LT_OUT_MIN_AVG,
    max_lookback_days: int = V6_LT_OUT_MAX_DAYS,
) -> dict[int, float]:
    """Compute strictly-causal long-term OUT minutes differential ``(away - home) / 30.0``.

    For each reported team, sums prior regular-season average minutes (``dt < g.day``, within
    ``max_lookback_days``, up to 10 most recent prior games, included iff ``est >= min_avg_minutes``)
    for players listed ``"out"`` on the T-30 report who are absent from ``pure39``.
    """
    if min_avg_minutes < 0.0 or not math.isfinite(min_avg_minutes):
        raise ValueError("min_avg_minutes must be nonnegative and finite")
    if max_lookback_days <= 0:
        raise ValueError("max_lookback_days must be positive")

    player_hist_all: dict[int, list[tuple[date, float]]] = defaultdict(list)
    for (_s_yr, tm), tlist in index_warm.team_games.items():
        for dt, gid_s in tlist:
            if not gid_s.startswith("002"):
                continue
            mp = index_warm.minutes.get((gid_s, tm), {})
            tot = math.fsum(mp.values())
            if tot > 0.0:
                for p, m in mp.items():
                    player_hist_all[p].append((dt, m * TEAM_MINUTES / tot))
    for p in player_hist_all:
        player_hist_all[p].sort(key=lambda x: x[0])

    out: dict[int, float] = {}
    for g in games:
        if g.game_id not in panel:
            out[g.game_id] = 0.0
            continue
        rep = reports.get(g.game_id)
        hw, aw = panel[g.game_id]
        vals: dict[str, float] = {}
        for tm, sw in ((g.home_team, hw), (g.away_team, aw)):
            sts = rep.team_statuses(tm) if (rep and sw.reason == "reported") else None
            lt_sum = 0.0
            if sts:
                p39 = sw.minutes["pure39"]
                for pid, st in sts.items():
                    if st == "out" and pid not in p39:
                        ph = [
                            m
                            for dt, m in player_hist_all.get(pid, [])
                            if dt < g.day and (g.day - dt).days <= max_lookback_days
                        ]
                        if ph:
                            rec = ph[-10:]
                            est = math.fsum(rec) / len(rec)
                            if est >= min_avg_minutes:
                                lt_sum += est
            vals[tm] = lt_sum / 30.0
        out[g.game_id] = vals[g.away_team] - vals[g.home_team]
    return out


def fit_v6_consensus_head(
    pool: Sequence[Game],
    panel_avail: Panel,
    cons_net: Mapping[int, float],
    lc_xortg_net: Mapping[int, float],
    *,
    warm_v3_net: Mapping[int, float],
    warm_v3_od_asym: Mapping[int, float],
    lt_out_diff: Mapping[int, float],
    avail_first_season: int = V6_AVAIL_FIRST_SEASON,
    od_penalty: float = v4.V4_OD_PENALTY,
    lt_out_penalty: float = V6_LT_OUT_PENALTY,
) -> dict[int, Forecast]:
    """Fit unified consensus head extending #744 to 2018+ availability-era training + ``lt_out_30``."""
    n = len(pool)
    if n == 0:
        raise ValueError("empty game pool")
    if od_penalty <= 0.0 or not math.isfinite(od_penalty):
        raise ValueError("od_penalty must be positive and finite")
    if lt_out_penalty <= 0.0 or not math.isfinite(lt_out_penalty):
        raise ValueError("lt_out_penalty must be positive and finite")

    y = np.array([g.margin for g in pool], dtype=np.float64)
    known = np.array([g.known_ord for g in pool], dtype=np.int64)
    days = np.array([g.day.toordinal() for g in pool], dtype=np.int64)
    years = np.array([g.season for g in pool], dtype=np.int64)

    x_rows = np.empty((n, 16), dtype=np.float64)
    for i, g in enumerate(pool):
        if g.season >= DEV[0]:
            nd = float(cons_net[g.game_id])
        elif g.season >= v4.V4_WARM_FIRST_SEASON:
            nd = float(warm_v3_net[g.game_id])
        else:
            nd = float(cons_net[g.game_id])
        pace_dev = float(g.pace_rolling) - v2.PACE_CENTER
        lost_30 = largest_30 = lt_30 = 0.0
        is_avail = False
        if g.season >= avail_first_season and g.game_id in panel_avail:
            h_w, a_w = panel_avail[g.game_id]
            if h_w.reason == "reported" or a_w.reason == "reported":
                is_avail = True
                lost_30 = (a_w.lost - h_w.lost) / 30.0
                largest_30 = (a_w.largest - h_w.largest) / 30.0
                lt_30 = float(lt_out_diff.get(g.game_id, 0.0))
        home_ind = 0.0 if g.neutral else 1.0
        od_val = float(warm_v3_od_asym[g.game_id]) if g.season >= v4.V4_WARM_FIRST_SEASON else 0.0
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
        )

    if not np.isfinite(x_rows).all():
        raise ValueError("nonfinite design matrix in v6 consensus head")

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
