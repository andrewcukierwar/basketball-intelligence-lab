"""Strictly-earlier Lineup-Controlled Spatial Shot-Quality Daily Team SRS (#740).

1. Estimates spatial expected FG% by ``(SHOT_ZONE_BASIC, SHOT_ZONE_RANGE, action_bucket)``
   from completed prior seasons ONLY (``< season``, seasonal decay 0.80) using pinned
   ``shotdetail_YYYY.tar.xz`` archives. Zero same-season lookahead.
2. Combines spatial ``xPTS_fg + 0.775 * FTA`` per possession (``team_game_logs.parquet``)
   with exact on-court 5-man lineup expected talent (pregame ``#684`` ratings mapped onto
   ``panel-cache-v2`` regular-season possessions, leverage-weighted) to isolate team shot-
   creation and defensive-scheme residuals unconfounded by injuries or shooting luck.
3. Solves daily strictly-earlier opponent-adjusted O/D Ridge SRS (``known_ord < game_day``).
"""

from __future__ import annotations

import csv
import io
import tarfile
from collections import defaultdict
from collections.abc import Sequence
from datetime import date
from itertools import groupby
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
from numpy.typing import NDArray

from bil.evaluation.sub13_rotation import Game
from bil.models import m12_direct_margin_v2 as v2

FloatArray = NDArray[np.float64]

# Deterministic canonical paths relative to data_root for 2011..2025 (zero glob ambiguity).
SHOTDETAIL_PATHS: dict[int, str] = {
    2011: "raw/2011-12/issue-111-v1/shotdetail_2011.tar.xz",
    2012: "raw/2012-13/issue-98-v1/shotdetail_2012.tar.xz",
    2013: "raw/2013-14/issue-98-v1/shotdetail_2013.tar.xz",
    2014: "raw/2014-15/issue-98-v1/shotdetail_2014.tar.xz",
    2015: "raw/2015-16/issue-98-v1/shotdetail_2015.tar.xz",
    2016: "raw/2016-17/issue-96-v1/shotdetail_2016.tar.xz",
    2017: "raw/2017-18/issue-25-v1/shotdetail_2017.tar.xz",
    2018: "raw/2018-19/issue-25-v1/shotdetail_2018.tar.xz",
    2019: "raw/2019-20/issue-25-v1/shotdetail_2019.tar.xz",
    2020: "raw/2020-21/issue-25-v1/shotdetail_2020.tar.xz",
    2021: "raw/2021-22/issue-25-v1/shotdetail_2021.tar.xz",
    2022: "raw/2022-23/issue-5-v2/shotdetail_2022.tar.xz",
    2023: "raw/2023-24/issue-52-v1/shotdetail_2023.tar.xz",
    2024: "raw/2024-25/issue-52-v1/shotdetail_2024.tar.xz",
    2025: "raw/2025-26/issue-133-r3-v1/shotdetail_2025.tar.xz",
}
TEAM_LOG_PATHS: dict[int, str] = {
    2012: "raw/2012-13/issue-98-v1/team_game_logs.parquet",
    2013: "raw/2013-14/issue-98-v1/team_game_logs.parquet",
    2014: "raw/2014-15/issue-98-v1/team_game_logs.parquet",
    2015: "raw/2015-16/issue-98-v1/team_game_logs.parquet",
    2016: "raw/2016-17/issue-96-v1/team_game_logs.parquet",
    2017: "raw/2017-18/issue-25-v1/team_game_logs.parquet",
    2018: "raw/2018-19/issue-25-v1/team_game_logs.parquet",
    2019: "raw/2019-20/issue-25-v1/team_game_logs.parquet",
    2020: "raw/2020-21/issue-25-v1/team_game_logs.parquet",
    2021: "raw/2021-22/issue-25-v1/team_game_logs.parquet",
    2022: "raw/2022-23/issue-5-v2/team_game_logs.parquet",
    2023: "raw/2023-24/issue-52-v1/team_game_logs.parquet",
    2024: "raw/2024-25/issue-52-v1/team_game_logs.parquet",
    2025: "raw/2025-26/issue-133-r3-v1/team_game_logs.parquet",
}

FT_EXP_RATE = 0.775
SRS_HALF_LIFE_DAYS = 35.0
SRS_RIDGE = 14.0
SRS_SEASON_CARRY = 0.35


def simplify_action(action: str) -> str:
    """Bucket NBA shot action_type into stable spatial mechanics categories."""
    a = action.lower()
    if "dunk" in a:
        return "dunk"
    if "alley oop" in a:
        return "oop"
    if "driving" in a and ("layup" in a or "finger" in a):
        return "drive_layup"
    if "cutting" in a and "layup" in a:
        return "cut_layup"
    if "putback" in a or "tip" in a:
        return "putback"
    if "layup" in a or "finger roll" in a:
        return "layup"
    if "floating" in a or "floater" in a:
        return "floater"
    if "hook" in a:
        return "hook"
    if "pullup" in a or "pull-up" in a:
        return "pullup"
    if "step back" in a:
        return "stepback"
    if "fadeaway" in a or "turnaround" in a:
        return "fadeaway"
    if "running" in a:
        return "running"
    return "jump"


def build_spatial_xpts(data_root: Path, seasons: Sequence[int]) -> dict[int, dict[str, float]]:
    """Compute strictly prior-season spatial expected FG points per (game_id, team_id)."""
    target = set(int(s) for s in seasons)
    first_yr = min(target)
    load_years = list(range(first_yr - 1, max(target) + 1))

    prior_zra_m: dict[tuple[str, str, str], float] = defaultdict(float)
    prior_zra_a: dict[tuple[str, str, str], float] = defaultdict(float)
    prior_zr_m: dict[tuple[str, str], float] = defaultdict(float)
    prior_zr_a: dict[tuple[str, str], float] = defaultdict(float)
    prior_z_m: dict[str, float] = defaultdict(float)
    prior_z_a: dict[str, float] = defaultdict(float)

    game_xpts: dict[int, dict[str, float]] = {}

    for yr in load_years:
        rel = SHOTDETAIL_PATHS.get(yr)
        if rel is None:
            raise ValueError(f"no pinned shotdetail path for season {yr}")
        path = data_root / rel
        if not path.is_file():
            raise FileNotFoundError(f"missing shotdetail archive: {path}")

        def expected_fg(z: str, r: str, a: str) -> float:
            p_z = (prior_z_m.get(z, 0.0) + 5.0 * 0.45) / (prior_z_a.get(z, 0.0) + 5.0)
            p_zr = (prior_zr_m.get((z, r), 0.0) + 30.0 * p_z) / (prior_zr_a.get((z, r), 0.0) + 30.0)
            return (prior_zra_m.get((z, r, a), 0.0) + 80.0 * p_zr) / (
                prior_zra_a.get((z, r, a), 0.0) + 80.0
            )

        cur_zra_m: dict[tuple[str, str, str], float] = defaultdict(float)
        cur_zra_a: dict[tuple[str, str, str], float] = defaultdict(float)
        cur_zr_m: dict[tuple[str, str], float] = defaultdict(float)
        cur_zr_a: dict[tuple[str, str], float] = defaultdict(float)
        cur_z_m: dict[str, float] = defaultdict(float)
        cur_z_a: dict[str, float] = defaultdict(float)

        with tarfile.open(path, "r:xz") as tf:
            for member in tf.getmembers():
                if not member.isfile():
                    continue
                stream = tf.extractfile(member)
                if stream is None:
                    continue
                reader = csv.DictReader(
                    io.TextIOWrapper(stream, encoding="utf-8", errors="replace")
                )
                for row in reader:
                    gid = int(row["GAME_ID"])
                    tid = str(row["TEAM_ID"])
                    z = row["SHOT_ZONE_BASIC"]
                    r = row["SHOT_ZONE_RANGE"]
                    a = simplify_action(row["ACTION_TYPE"])
                    val = 3.0 if "3PT" in row["SHOT_TYPE"] else 2.0
                    made = float(row["SHOT_MADE_FLAG"])
                    if yr in target:
                        xp = expected_fg(z, r, a) * val
                        gdict = game_xpts.setdefault(gid, {})
                        gdict[tid] = gdict.get(tid, 0.0) + xp
                    cur_zra_m[(z, r, a)] += made
                    cur_zra_a[(z, r, a)] += 1.0
                    cur_zr_m[(z, r)] += made
                    cur_zr_a[(z, r)] += 1.0
                    cur_z_m[z] += made
                    cur_z_a[z] += 1.0

        for k3 in list(prior_zra_m):
            prior_zra_m[k3] *= 0.80
        for k3 in list(prior_zra_a):
            prior_zra_a[k3] *= 0.80
        for k2 in list(prior_zr_m):
            prior_zr_m[k2] *= 0.80
        for k2 in list(prior_zr_a):
            prior_zr_a[k2] *= 0.80
        for k1 in list(prior_z_m):
            prior_z_m[k1] *= 0.80
        for k1 in list(prior_z_a):
            prior_z_a[k1] *= 0.80
        for k3, v in cur_zra_m.items():
            prior_zra_m[k3] += v
        for k3, v in cur_zra_a.items():
            prior_zra_a[k3] += v
        for k2, v in cur_zr_m.items():
            prior_zr_m[k2] += v
        for k2, v in cur_zr_a.items():
            prior_zr_a[k2] += v
        for k1, v in cur_z_m.items():
            prior_z_m[k1] += v
        for k1, v in cur_z_a.items():
            prior_z_a[k1] += v

    return game_xpts


def load_team_poss_fta(
    data_root: Path, seasons: Sequence[int]
) -> dict[int, dict[str, tuple[float, float]]]:
    """Return ``{game_id: {team_id: (poss, fta)}}`` from canonical team_game_logs."""
    out: dict[int, dict[str, tuple[float, float]]] = {}
    with duckdb.connect() as db:
        for yr in sorted(set(int(s) for s in seasons)):
            rel = TEAM_LOG_PATHS.get(yr)
            if rel is None:
                raise ValueError(f"no pinned team_game_logs path for season {yr}")
            path = data_root / rel
            if not path.is_file():
                raise FileNotFoundError(f"missing team_game_logs: {path}")
            rows = db.execute(
                "SELECT game_id, team_id, fga, fta, oreb, tov, poss FROM read_parquet(?)",
                [str(path)],
            ).fetchall()
            for gid, tid, fga, fta, oreb, tov, poss in rows:
                gid_i = int(str(gid).strip())
                if not (20_000_000 <= gid_i < 30_000_000):
                    continue
                fga_f = float(fga or 0.0)
                fta_f = float(fta or 0.0)
                oreb_f = float(oreb or 0.0)
                tov_f = float(tov or 0.0)
                poss_f = float(poss or (fga_f + 0.44 * fta_f - oreb_f + tov_f))
                if poss_f <= 0.0:
                    continue
                out.setdefault(gid_i, {})[str(tid)] = (poss_f, fta_f)
    return out


def compute_lineup_expected_off(
    panel_cache_dir: Path,
    ratings: v2.RatingsSource,
    seasons: Sequence[int],
) -> dict[int, dict[str, float]]:
    """Compute leverage-weighted on-court 5-man lineup expected pp100 differential per (game, offense_team).

    Uses strictly pregame ``#684`` ratings for each game's date (``known_ord - 1``).
    """
    out: dict[int, dict[str, float]] = {}
    for yr in sorted(set(int(s) for s in seasons)):
        path = panel_cache_dir / f"{yr}-{str(yr + 1)[-2:]}.npz"
        if not path.is_file():
            raise FileNotFoundError(f"missing panel-cache-v2 file: {path}")
        z = np.load(path, allow_pickle=False)
        reg = z["regular"].astype(bool)
        gids = z["game_id"][reg]
        known = z["known_ord"][reg]
        off_t = z["offense_team"][reg]
        ctx = z["context"][reg]
        margin_c = np.abs(ctx[:, 1])
        p4 = ctx[:, 4] > 0.5
        ot = ctx[:, 5] > 0.5
        lev_w = np.where(
            p4,
            1.0 / (1.0 + (margin_c / 14.0) ** 2),
            1.0 / (1.0 + (margin_c / 22.0) ** 2),
        )
        lev_w = np.where(ot, 1.0, lev_w)

        n_total = len(z["regular"])
        seg_pos = z["seg_possession"]
        seg_share = z["seg_share"].astype(np.float64)
        seg_off = z["seg_offense"]
        seg_def = z["seg_defense"]
        seg_keep = z["regular"][seg_pos].astype(bool)

        reg_idx_map = np.full(n_total, -1, dtype=np.int64)
        reg_idx_map[reg] = np.arange(int(reg.sum()), dtype=np.int64)
        sp = reg_idx_map[seg_pos[seg_keep]]
        ss = seg_share[seg_keep]
        so = seg_off[seg_keep]
        sd = seg_def[seg_keep]

        pos_day_ord = known - 1
        day_net: dict[int, dict[int, float]] = {}
        for d_ord in np.unique(pos_day_ord).tolist():
            found = ratings.table_for(yr, date.fromordinal(int(d_ord)))
            day_net[int(d_ord)] = (
                {pid: r.net for pid, r in found[0].items()} if found is not None else {}
            )

        seg_day = pos_day_ord[sp]
        s_ord = np.argsort(seg_day, kind="mergesort")
        sd_sorted = seg_day[s_ord]
        ud, d_starts, d_cnts = np.unique(sd_sorted, return_index=True, return_counts=True)
        seg_val = np.zeros(len(sp), dtype=np.float64)
        for d_val, ds, dc in zip(ud.tolist(), d_starts.tolist(), d_cnts.tolist(), strict=True):
            nmap = day_net.get(int(d_val), {})
            if not nmap:
                continue
            sl = s_ord[ds : ds + dc]
            o_arr = so[sl]
            d_arr = sd[sl]
            o_sum = np.zeros(dc, dtype=np.float64)
            d_sum = np.zeros(dc, dtype=np.float64)
            for col in range(5):
                o_sum += np.fromiter(
                    (nmap.get(int(p), 0.0) for p in o_arr[:, col]), dtype=np.float64, count=dc
                )
                d_sum += np.fromiter(
                    (nmap.get(int(p), 0.0) for p in d_arr[:, col]), dtype=np.float64, count=dc
                )
            seg_val[sl] = ss[sl] * 0.5 * (o_sum - d_sum)

        exp_diff = np.zeros(len(gids), dtype=np.float64)
        np.add.at(exp_diff, sp, seg_val)

        order = np.argsort(gids, kind="mergesort")
        gids_s = gids[order]
        uniq, starts, cnts = np.unique(gids_s, return_index=True, return_counts=True)
        for u, st_i, cnt in zip(uniq.tolist(), starts.tolist(), cnts.tolist(), strict=True):
            sl = order[st_i : st_i + cnt]
            teams = np.unique(off_t[sl])
            if len(teams) != 2:
                continue
            row: dict[str, float] = {}
            for tid in teams:
                m_off = off_t[sl] == tid
                if m_off.any():
                    row[str(tid)] = float(np.average(exp_diff[sl][m_off], weights=lev_w[sl][m_off]))
            out[int(u)] = row
    return out


def _solve_od_ridge(
    hi: NDArray[np.int64],
    ai: NDArray[np.int64],
    hind: FloatArray,
    y_ho: FloatArray,
    y_ao: FloatArray,
    w: FloatArray,
    n_teams: int,
    ridge: float,
    prior_o: FloatArray,
    prior_d: FloatArray,
) -> tuple[FloatArray, FloatArray]:
    mu = float(np.average(np.concatenate([y_ho, y_ao]), weights=np.concatenate([w, w])))
    yh_adj = (y_ho - mu) - (prior_o[hi] - prior_d[ai])
    ya_adj = (y_ao - mu) - (prior_o[ai] - prior_d[hi])

    p = 2 * n_teams + 2
    mat = np.zeros((p, p), dtype=np.float64)
    rhs = np.zeros(p, dtype=np.float64)
    i_ho, i_hd = 2 * n_teams, 2 * n_teams + 1

    oh, da = hi, n_teams + ai
    np.add.at(mat, (oh, oh), w)
    np.add.at(mat, (da, da), w)
    np.add.at(mat, (oh, da), -w)
    np.add.at(mat, (da, oh), -w)
    wh = w * hind
    np.add.at(mat, (oh, i_ho), wh)
    np.add.at(mat, (i_ho, oh), wh)
    np.add.at(mat, (da, i_ho), -wh)
    np.add.at(mat, (i_ho, da), -wh)
    mat[i_ho, i_ho] += float(np.sum(w * hind * hind)) + 1.0
    np.add.at(rhs, oh, w * yh_adj)
    np.add.at(rhs, da, -w * yh_adj)
    rhs[i_ho] += float(np.sum(wh * yh_adj))

    oa, dh = ai, n_teams + hi
    np.add.at(mat, (oa, oa), w)
    np.add.at(mat, (dh, dh), w)
    np.add.at(mat, (oa, dh), -w)
    np.add.at(mat, (dh, oa), -w)
    np.add.at(mat, (oa, i_hd), -wh)
    np.add.at(mat, (i_hd, oa), -wh)
    np.add.at(mat, (dh, i_hd), wh)
    np.add.at(mat, (i_hd, dh), wh)
    mat[i_hd, i_hd] += float(np.sum(w * hind * hind)) + 1.0
    np.add.at(rhs, oa, w * ya_adj)
    np.add.at(rhs, dh, -w * ya_adj)
    rhs[i_hd] += float(np.sum(-wh * ya_adj))

    idx_t = np.arange(2 * n_teams)
    mat[idx_t, idx_t] += ridge
    sol = np.linalg.solve(mat, rhs)
    off = prior_o + sol[:n_teams]
    dfn = prior_d + sol[n_teams : 2 * n_teams]
    return off - float(np.mean(off)), dfn - float(np.mean(dfn))


def solve_daily_od_srs(
    games: Sequence[Game],
    y_ho: FloatArray,
    y_ao: FloatArray,
    *,
    half_life_days: float = SRS_HALF_LIFE_DAYS,
    ridge: float = SRS_RIDGE,
    season_carry: float = SRS_SEASON_CARRY,
) -> dict[int, float]:
    """Daily strictly-earlier (``known_ord < day``) opponent-adjusted O/D Ridge SRS net diff."""
    all_teams = sorted({g.home_team for g in games} | {g.away_team for g in games})
    t_idx = {t: i for i, t in enumerate(all_teams)}
    n_teams = len(all_teams)
    n = len(games)
    g_known = np.array([g.known_ord for g in games], dtype=np.int64)
    g_day = np.array([g.day.toordinal() for g in games], dtype=np.int64)
    g_season = np.array([g.season for g in games], dtype=np.int64)
    g_hi = np.array([t_idx[g.home_team] for g in games], dtype=np.int64)
    g_ai = np.array([t_idx[g.away_team] for g in games], dtype=np.int64)
    g_hind = np.array([0.0 if g.neutral else 1.0 for g in games], dtype=np.float64)

    out: dict[int, float] = {}
    prev_o = np.zeros(n_teams, dtype=np.float64)
    prev_d = np.zeros(n_teams, dtype=np.float64)
    last_season: int | None = None

    for (season, day_o), grp in groupby(
        range(n), key=lambda i: (games[i].season, games[i].day.toordinal())
    ):
        idx = list(grp)
        if last_season is not None and season != last_season:
            tr_p = (
                (g_season == last_season)
                & (g_known < day_o)
                & np.isfinite(y_ho)
                & np.isfinite(y_ao)
            )
            if int(np.count_nonzero(tr_p)) >= 50:
                w = np.power(2.0, -(day_o - g_day[tr_p]) / max(half_life_days, 90.0))
                prev_o, prev_d = _solve_od_ridge(
                    g_hi[tr_p],
                    g_ai[tr_p],
                    g_hind[tr_p],
                    y_ho[tr_p],
                    y_ao[tr_p],
                    w,
                    n_teams,
                    ridge,
                    prev_o * season_carry,
                    prev_d * season_carry,
                )
        last_season = season

        tr = (g_season == season) & (g_known < day_o) & np.isfinite(y_ho) & np.isfinite(y_ao)
        if int(np.count_nonzero(tr)) >= 10:
            w = np.power(2.0, -(day_o - g_day[tr]) / half_life_days)
            co, cd = _solve_od_ridge(
                g_hi[tr],
                g_ai[tr],
                g_hind[tr],
                y_ho[tr],
                y_ao[tr],
                w,
                n_teams,
                ridge,
                prev_o * season_carry,
                prev_d * season_carry,
            )
        else:
            co, cd = prev_o * season_carry, prev_d * season_carry

        for i in idx:
            hi, ai = int(g_hi[i]), int(g_ai[i])
            out[games[i].game_id] = float((co[hi] + cd[hi]) - (co[ai] + cd[ai]))
    return out


def build_lc_xortg_srs(
    pool: Sequence[Game],
    data_root: Path,
    panel_cache_dir: Path,
    ratings: v2.RatingsSource,
) -> tuple[dict[int, float], dict[str, Any]]:
    """Build daily strictly-earlier Lineup-Controlled Spatial Shot-Quality SRS for ``pool``."""
    seasons = sorted({g.season for g in pool})
    xpts = build_spatial_xpts(data_root, seasons)
    poss_fta = load_team_poss_fta(data_root, seasons)
    lineup_exp = compute_lineup_expected_off(panel_cache_dir, ratings, seasons)

    n = len(pool)
    y_ho = np.full(n, np.nan, dtype=np.float64)
    y_ao = np.full(n, np.nan, dtype=np.float64)
    matched = 0
    for i, g in enumerate(pool):
        gx = xpts.get(g.game_id)
        gp = poss_fta.get(g.game_id)
        gl = lineup_exp.get(g.game_id)
        if (
            gx is not None
            and gp is not None
            and gl is not None
            and g.home_team in gx
            and g.away_team in gx
            and g.home_team in gp
            and g.away_team in gp
            and g.home_team in gl
            and g.away_team in gl
        ):
            hp, hfta = gp[g.home_team]
            ap, afta = gp[g.away_team]
            y_ho[i] = 100.0 * (gx[g.home_team] + FT_EXP_RATE * hfta) / hp - gl[g.home_team]
            y_ao[i] = 100.0 * (gx[g.away_team] + FT_EXP_RATE * afta) / ap - gl[g.away_team]
            matched += 1

    srs_net = solve_daily_od_srs(pool, y_ho, y_ao)
    audit = {
        "games_total": n,
        "games_with_lc_xortg": matched,
        "coverage": matched / max(1, n),
        "seasons": seasons,
    }
    return srs_net, audit
