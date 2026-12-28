"""APEX player and team snapshots from the daily Kalman replay (issue #996, stage 4.2).

Possessions advance the filter after snapshot emission. The requested snapshots
come from the pre-tip skeleton and rotations, even on dates with no possessions.
"""

from __future__ import annotations

import datetime as dt
import time
from typing import Any

import duckdb
import numpy as np
import pandas as pd  # type: ignore[import-untyped]
import pyarrow as pa  # type: ignore[import-untyped]
import pyarrow.parquet as pq  # type: ignore[import-untyped]
from numpy.typing import NDArray

from bil.models import bil_joint as bj
from bil.models import bil_xrapm_pure as pure
from bil.models import jalen_v2 as j2
from bil.models import role_982 as r982
from bil.models.apex.config import (
    AUTHORIZED_LIVE_SEASON_END,
    FOUR_FACTOR_RULES,
    PRIOR_PENALTIES,
    ROOKIE_GATED_COLS,
    TRACKING_CURATED_COLS,
    require_admissible_season,
)
from bil.models.apex.ratings import (
    FIXED,
    TEAMS,
    C,
    PriorStage,
    ScalarKalman,
    extract_snapshot,
    fast_block,
    step_state_clock,
)
from bil.models.apex.runner import _load_box_logs

from .config import BuildConfig

MAX_S = AUTHORIZED_LIVE_SEASON_END


def _weekly_ranges(step_days: list[int], days: NDArray[np.int64]) -> dict[int, tuple[int, int]]:
    """Flush after the last scheduled snapshot of each nonempty Monday week."""
    spans = {}
    lo = 0
    for i, day in enumerate(step_days):
        if i + 1 < len(step_days) and (step_days[i + 1] - 1) // 7 == (day - 1) // 7:
            continue
        hi = int(np.searchsorted(days, day, side="right"))
        if hi > lo:
            spans[day] = (lo, hi)
        lo = hi
    return spans


def _schedule(
    cfg: BuildConfig,
    con: duckdb.DuckDBPyConnection,
) -> tuple[dict[int, list[int]], dict[tuple[int, int], NDArray[np.int64]]]:
    """Join pre-tip snapshot days to the observed possession clock, with no box-log union."""
    season_days: dict[int, set[int]] = {}
    for y in range(1996, MAX_S):
        require_admissible_season(y + 1, max_season_end=MAX_S, allow_authorized_2027=True)
        with np.load(cfg.out / "panels" / f"{y}.npz") as panel:
            days = panel["day"]
            if np.any(np.diff(days) < 0) or np.any(days > cfg.day.toordinal()):
                raise ValueError(f"Unsorted or future dates in {y} possession panel")
            if cfg.standins and np.isin(panel["gid"], [int(g) for g in cfg.standins]).any():
                raise ValueError(f"Stand-in outcomes found in {y} possession panel")
            dates = np.unique(days).astype(int).tolist()
        # Phase 4 uses weekly blocks through 2004-05 and daily steps thereafter.
        season_days[y] = {d - (d - 1) % 7 for d in dates} if y < 2005 else set(dates)

    rows = con.execute(
        """
        SELECT season_end, game_date::DATE AS game_date, player_id::BIGINT AS player_id
        FROM read_parquet(?) WHERE season_end BETWEEN 2016 AND 2027 AND game_date::DATE <= ?
        UNION
        SELECT season_end, game_date::DATE AS game_date, player_id::BIGINT AS player_id
        FROM read_parquet(?) WHERE season_end BETWEEN 2016 AND 2027 AND game_date::DATE <= ?
        ORDER BY 1,2,3
    """,
        [
            str(cfg.out / "skeleton_2027.parquet"),
            cfg.day,
            str(cfg.out / "rotation_2027.parquet"),
            cfg.day,
        ],
    ).fetchdf()
    snapshots = {}
    for (season_end, game_date), grp in rows.groupby(["season_end", "game_date"], sort=False):
        day = game_date.toordinal()
        snapshots[(int(season_end), day)] = grp["player_id"].to_numpy(dtype=np.int64)
        season_days[int(season_end) - 1].add(day)
    if any(not days for days in season_days.values()):
        raise ValueError("Missing APEX season data")
    return {y: sorted(days) for y, days in season_days.items()}, snapshots


def _gold_rows(
    players: NDArray[np.int64],
    z: dict[str, Any],
    season_end: int,
    playoffs: bool,
    snapshot: tuple[NDArray[np.float64], ...],
) -> list[dict[str, Any]]:
    """End-of-regular-season or playoff ratings for players who appeared in that segment."""
    o_f, d_f, o_sd, d_sd, n_sd, o_ff, d_ff, _, _ = snapshot
    mask = z["reg"][z["idx"]] != playoffs
    ids = np.unique(np.concatenate([z[side][mask].ravel() for side in ("off", "defn")]))
    return [
        {
            "season_end": season_end,
            "is_playoffs": playoffs,
            "player_id": int(players[idx_p]),
            "o_rating": float(o_f[idx_p]),
            "d_rating": float(d_f[idx_p]),
            "net_rating": float(o_f[idx_p] + d_f[idx_p]),
            "o_sd": float(o_sd[idx_p]),
            "d_sd": float(d_sd[idx_p]),
            "net_sd": float(n_sd[idx_p]),
            "o_shooting": float(o_ff[idx_p, 0]),
            "o_turnovers": float(o_ff[idx_p, 1]),
            "o_rebounding": float(o_ff[idx_p, 2]),
            "o_free_throws": float(o_ff[idx_p, 3]),
            "d_shooting": float(d_ff[idx_p, 0]),
            "d_turnovers": float(d_ff[idx_p, 1]),
            "d_rebounding": float(d_ff[idx_p, 2]),
            "d_free_throws": float(d_ff[idx_p, 3]),
        }
        for idx_p in np.searchsorted(players, ids)
    ]


def _scale_features(values: NDArray[np.float64], pool: NDArray[np.bool_]) -> NDArray[np.float64]:
    """A later game's T-30 candidates must not move an earlier game's daily scale."""
    if not pool.any():
        raise ValueError("Empty pre-day enrichment scale pool")
    sc = np.sqrt(np.maximum(np.mean(values[pool] ** 2, axis=0), 1e-12))
    return np.clip(values / sc, -4.0, 4.0)


def build_ratings(cfg: BuildConfig) -> None:
    """Replay 1996-97 through 2026-27 using the tracked APEX priors and state clock."""
    with duckdb.connect() as con:
        _replay(cfg, con)


def _replay(cfg: BuildConfig, con: duckdb.DuckDBPyConnection) -> None:
    t0 = time.monotonic()
    s_filter = bj.SETTINGS.filter
    shape = bj.skill_shape()
    full_f = bj.evidence((0, 1, 2), bj.SETTINGS)
    part_f = bj.evidence((0, 1), bj.SETTINGS)
    players = np.load(cfg.out / "players_2027.npy")
    n_p = players.size
    season_days_map, skel_by_s_day = _schedule(cfg, con)

    raw = _load_box_logs(
        cfg.root,
        MAX_S,
        cfg.refresh,
        exclude_game_ids=set(cfg.standins),
        max_game_date=cfg.day.isoformat(),
    )
    # Preserve stage 4.2's historical exclusion for backward compatibility.
    use = raw.day != dt.date(2007, 12, 19).toordinal()
    logs = pure.BoxLogs(raw.player[use], raw.day[use], raw.values[use])
    del raw

    age_p = f"{cfg.refresh}/season/data/processed/player-age-v2-2026-11-29/player_age.parquet"
    birth = {
        int(p): b.toordinal()
        for p, b in con.execute(
            "SELECT player_id::BIGINT, birth_date::DATE FROM read_parquet(?) "
            "WHERE first_season <= ? AND birth_date IS NOT NULL",
            [age_p, MAX_S],
        ).fetchall()
    }
    draft = {
        int(p): (int(yr) + 1, int(pk))
        for p, yr, pk in con.execute(
            "SELECT player_id::BIGINT, draft_year, overall_pick FROM "
            + cfg.with_newcomers(
                "draft_history.parquet", "draft.parquet", "draft_year, player_id, overall_pick"
            )
            + " WHERE draft_year <= ? AND player_id IS NOT NULL AND overall_pick > 0",
            [MAX_S - 1],
        ).fetchall()
    }

    all_steps = [(y, d) for y in range(1996, MAX_S) for d in season_days_map[y]]
    print(
        f"Prepared {len(all_steps):,} steps across 31 Gold seasons (1996-97..2026-27) for {n_p:,} players ({time.monotonic() - t0:.1f}s)",
        flush=True,
    )

    sig_map = j2.signals(logs, players, all_steps, birth)
    box_stream = pure.stream_box_features(logs, players, all_steps, birth, draft)
    r982_hist = r982.History(players, logs)
    enrich_cols = list(ROOKIE_GATED_COLS) + list(TRACKING_CURATED_COLS)

    reg_box = PriorStage(44, *PRIOR_PENALTIES["box44"], n_tgt=3)
    reg_sig = PriorStage(11, *PRIOR_PENALTIES["signals11"], n_tgt=3)
    reg_role = PriorStage(r982.WIDTH - r982.BASE, *PRIOR_PENALTIES["role982_51"], n_tgt=3)
    reg_rook = PriorStage(len(ROOKIE_GATED_COLS), *PRIOR_PENALTIES["rookie_gated14"], n_tgt=3)
    reg_trk = PriorStage(len(TRACKING_CURATED_COLS), *PRIOR_PENALTIES["tracking14"], n_tgt=3)
    reg_ff = PriorStage(44, *PRIOR_PENALTIES["four_factors_box44"], n_tgt=4)

    state = bj._start(s_filter, shape)
    ff_filters = [ScalarKalman(i) for i in range(4)]
    last_seen = np.zeros(n_p, dtype=np.int64)
    last_team = np.full(n_p, -1, dtype=np.int64)
    cur_filter_season: int | None = None
    prev_filter_day: int | None = None

    team_pace_resid = np.zeros(TEAMS, dtype=np.float64)
    pace_lg = 95.0

    rating_chunks: list[pd.DataFrame] = []
    team_rows: list[dict[str, Any]] = []
    gold_hist_rows: list[dict[str, Any]] = []

    for y in range(1996, MAX_S):
        s_end = y + 1
        require_admissible_season(s_end, max_season_end=MAX_S, allow_authorized_2027=True)
        ts = time.monotonic()
        with np.load(cfg.out / "panels" / f"{y}.npz") as pf:
            z = {k: pf[k] for k in pf.files}

        if s_end >= 2002:
            e_df = con.execute(
                "SELECT date_diff('day', DATE '1970-01-01', game_date::DATE) + 719163 AS d, player_id, "
                f"scale_pool, {','.join(enrich_cols)} FROM read_parquet(?) "
                "JOIN read_parquet(?) AS sk USING (season_end,game_date,player_id) "
                "WHERE season_end = ? AND game_date::DATE <= ? ORDER BY d, player_id",
                [
                    str(cfg.out / "enrich_v2_2027.parquet"),
                    str(cfg.out / "skeleton_2027.parquet"),
                    s_end,
                    cfg.day,
                ],
            ).fetchdf()
            scale_pool = e_df["scale_pool"].to_numpy(dtype=bool)
            e_days = e_df["d"].to_numpy(dtype=np.int64)
            e_pids = np.searchsorted(players, e_df["player_id"].to_numpy(dtype=np.int64))
            e_mat = e_df[enrich_cols].fillna(0.0).to_numpy(dtype=np.float64)
        else:
            e_days = np.zeros(0, dtype=np.int64)
            e_pids = np.zeros(0, dtype=np.int64)
            e_mat = np.zeros((0, len(enrich_cols)), dtype=np.float64)

        days_arr = z["day"].astype(np.int64)
        reg_arr = z["reg"].astype(bool)
        seg_p = z["idx"].astype(np.int32)
        s_w_all = z["ft"].astype(np.float64)
        s_off_all = np.searchsorted(players, z["off"])
        s_def_all = np.searchsorted(players, z["defn"])
        ctx_all = z["ctx"].astype(np.float64)
        ot_all = (z["ot"] - pure.FIRST_TEAM_ID).astype(np.int64)
        dt_all = (z["dt"] - pure.FIRST_TEAM_ID).astype(np.int64)
        w_lev_all = bj.leverage(ctx_all)
        sqrt_w_all = np.sqrt(w_lev_all)
        y_all = z["Y"].astype(np.float64)

        po_day = int(days_arr[~reg_arr].min()) if (~reg_arr).any() else None
        po_emitted = False

        if y > 1996:
            for rg in (reg_box, reg_sig, reg_role, reg_rook, reg_trk, reg_ff):
                rg.end_season()
            team_pace_resid *= 0.55

        step_days = season_days_map[y]
        weekly = _weekly_ranges(step_days, days_arr) if y >= 2005 else {}
        for day in step_days:
            yy, dd, f_box = next(box_stream)
            if (yy, dd) != (y, day):
                raise ValueError("Box stream out of sync with possession panel")
            f_box64 = f_box.astype(np.float64)
            f_sig = sig_map.pop(day, np.zeros((n_p, 11), dtype=np.float64))
            form982 = r982_hist.before(day)
            f_role = form982.x[:, r982.BASE :]
            new_wt = (1.0 / (1.0 + form982.career / 2500.0))[:, None]

            f_rook = np.zeros((n_p, len(ROOKIE_GATED_COLS)), dtype=np.float64)
            f_trk = np.zeros((n_p, len(TRACKING_CURATED_COLS)), dtype=np.float64)
            if len(e_days):
                lo_e = int(np.searchsorted(e_days, day, side="left"))
                hi_e = int(np.searchsorted(e_days, day, side="right"))
                if hi_e == lo_e and lo_e > 0:
                    last_d_e = e_days[lo_e - 1]
                    lo_e = int(np.searchsorted(e_days, last_d_e, side="left"))
                    hi_e = int(np.searchsorted(e_days, last_d_e, side="right"))
                if hi_e > lo_e:
                    ids_e = e_pids[lo_e:hi_e]
                    em = e_mat[lo_e:hi_e]
                    em_s = _scale_features(em, scale_pool[lo_e:hi_e])
                    f_rook[ids_e] = em_s[:, : len(ROOKIE_GATED_COLS)]
                    f_trk[ids_e] = em_s[:, len(ROOKIE_GATED_COLS) :]
            f_rook *= new_wt

            state, cur_filter_season, prev_filter_day, _ = step_state_clock(
                state,
                ff_filters,
                y,
                day,
                cur_filter_season,
                prev_filter_day,
                last_seen,
                s_filter,
                shape,
                max_season_end=MAX_S,
                allow_authorized_2027=True,
            )

            p0_o, p0_d = reg_box.predict(f_box64)
            p_o, p_d = p0_o * s_filter.shrink, p0_d * s_filter.shrink
            if y >= 2010:
                d1_o, d1_d = reg_sig.predict(f_sig)
                p_o, p_d = p_o + d1_o, p_d + d1_d
            if y >= 2005:
                d2_o, d2_d = reg_role.predict(f_role)
                p_o, p_d = p_o + d2_o, p_d + d2_d
                d3_o, d3_d = reg_rook.predict(f_rook)
                p_o, p_d = p_o + d3_o, p_d + d3_d
            if y >= 2014:
                d4_o, d4_d = reg_trk.predict(f_trk)
                p_o, p_d = p_o + d4_o, p_d + d4_d
            ff_po, ff_pd = reg_ff.predict(f_box64)
            ff_po *= s_filter.shrink
            ff_pd *= s_filter.shrink

            if po_day is not None and not po_emitted and day >= po_day:
                snapshot = extract_snapshot(
                    state, ff_filters, players, p_o, p_d, ff_po, ff_pd, FOUR_FACTOR_RULES
                )
                gold_hist_rows.extend(_gold_rows(players, z, s_end, False, snapshot))
                po_emitted = True

            if s_end >= 2016 and (s_end, day) in skel_by_s_day:
                o_f, d_f, o_sd, d_sd, n_sd, o_ff, d_ff, t_o, t_d = extract_snapshot(
                    state, ff_filters, players, p_o, p_d, ff_po, ff_pd, FOUR_FACTOR_RULES
                )
                g_date = dt.date.fromordinal(day)
                for ti in range(TEAMS):
                    team_rows.append(
                        {
                            "season_end": s_end,
                            "game_date": g_date,
                            "team_id": int(pure.FIRST_TEAM_ID + ti),
                            "team_o_resid": float(t_o[ti]),
                            "team_d_resid": float(t_d[ti]),
                            "team_pace_resid": float(team_pace_resid[ti]),
                        }
                    )
                pids_day = skel_by_s_day[(s_end, day)]
                loc = np.searchsorted(players, pids_day)
                valid = (loc < n_p) & (players[np.minimum(loc, n_p - 1)] == pids_day)
                if not np.all(valid):
                    raise ValueError("Snapshot player missing from APEX player index")
                rating_chunks.append(
                    pd.DataFrame(
                        {
                            "season_end": np.full(len(pids_day), s_end, dtype=np.int32),
                            "game_date": np.full(len(pids_day), g_date),
                            "player_id": pids_day,
                            "o_rating": o_f[loc].astype(np.float32),
                            "d_rating": d_f[loc].astype(np.float32),
                            "net_rating": (o_f[loc] + d_f[loc]).astype(np.float32),
                            "o_sd": o_sd[loc].astype(np.float32),
                            "d_sd": d_sd[loc].astype(np.float32),
                            "net_sd": n_sd[loc].astype(np.float32),
                            "o_shooting": o_ff[loc, 0].astype(np.float32),
                            "o_turnovers": o_ff[loc, 1].astype(np.float32),
                            "o_rebounding": o_ff[loc, 2].astype(np.float32),
                            "o_free_throws": o_ff[loc, 3].astype(np.float32),
                            "d_shooting": d_ff[loc, 0].astype(np.float32),
                            "d_turnovers": d_ff[loc, 1].astype(np.float32),
                            "d_rebounding": d_ff[loc, 2].astype(np.float32),
                            "d_free_throws": d_ff[loc, 3].astype(np.float32),
                        }
                    )
                )

            # Weekly snapshots are Mondays, including the final week of the season.
            day_hi = day + (7 if y < 2005 else 1)
            p_lo = int(np.searchsorted(days_arr, day, side="left"))
            p_hi = int(np.searchsorted(days_arr, day_hi, side="left"))
            moved_pids: set[int] = set()
            if p_hi > p_lo:
                s_lo = int(np.searchsorted(seg_p, p_lo, side="left"))
                s_hi = int(np.searchsorted(seg_p, p_hi, side="left"))
                is_reg_step = bool(reg_arr[p_lo])

                active, gram, moment, team_of = fast_block(
                    p_lo,
                    p_hi,
                    s_lo,
                    s_hi,
                    seg_p,
                    s_w_all,
                    s_off_all,
                    s_def_all,
                    ctx_all,
                    ot_all,
                    dt_all,
                    w_lev_all,
                    sqrt_w_all,
                    y_all,
                )

                if y >= 2003:
                    m_a = active.size
                    keep_p = np.r_[np.arange(C), np.arange(FIXED, FIXED + 2 * m_a)]
                    g_sub = gram[np.ix_(keep_p, keep_p)]
                    m_sub3 = moment[keep_p, :3]
                    reg_box.learn(g_sub, m_sub3, f_box64[active])
                    reg_ff.learn(g_sub, moment[keep_p, 3:7], f_box64[active])
                    cur_o = p0_o[active] * s_filter.shrink
                    cur_d = p0_d[active] * s_filter.shrink
                    if y >= 2010:
                        reg_sig.learn(g_sub, m_sub3, f_sig[active], cur_o, cur_d)
                        cur_o = cur_o + d1_o[active]
                        cur_d = cur_d + d1_d[active]
                    if y >= 2005:
                        reg_role.learn(g_sub, m_sub3, f_role[active], cur_o, cur_d)
                        cur_o = cur_o + d2_o[active]
                        cur_d = cur_d + d2_d[active]
                        reg_rook.learn(g_sub, m_sub3, f_rook[active], cur_o, cur_d)
                        cur_o = cur_o + d3_o[active]
                        cur_d = cur_d + d3_d[active]
                    if y >= 2014:
                        reg_trk.learn(g_sub, m_sub3, f_trk[active], cur_o, cur_d)

                for p_i, t_i in team_of.items():
                    if last_team[p_i] >= 0 and last_team[p_i] != t_i:
                        moved_pids.add(p_i)
                    last_team[p_i] = t_i
                last_seen[active] = day

                state = bj._enter(state, active, s_filter, shape)
                if moved_pids:
                    k_st = state.players.size
                    mv = [j for j, p_i in enumerate(state.players.tolist()) if p_i in moved_pids]
                    if mv:
                        at_m = FIXED + np.array(mv)
                        bj._widen(state, at_m, np.full(at_m.size, s_filter.trade_offense), shape)
                        bj._widen(
                            state, at_m + k_st, np.full(at_m.size, s_filter.trade_defense), shape
                        )

                blk = pure.Block(
                    y, day, day, active, gram, moment[:, :3], team_of, regular=is_reg_step
                )
                use_full = is_reg_step and (y >= 2004)
                bj._absorb(state, blk, (p_o, p_d), full_f if use_full else part_f)

                if y < 2005:
                    for fi in range(4):
                        ff_filters[fi].enter_and_trade(active, moved_pids)
                        ff_filters[fi].absorb(
                            active, gram, moment[:, 3 + fi], ff_po[:, fi], ff_pd[:, fi]
                        )

                if is_reg_step:
                    gids_b = z["gid"][p_lo:p_hi]
                    ots_b = ot_all[p_lo:p_hi]
                    dts_b = dt_all[p_lo:p_hi]
                    _, u_idx, u_cnt = np.unique(gids_b, return_index=True, return_counts=True)
                    for ui, cnt in zip(u_idx.tolist(), u_cnt.tolist(), strict=True):
                        p_est = 0.5 * cnt
                        if 70.0 <= p_est <= 120.0:
                            t1, t2 = int(ots_b[ui]), int(dts_b[ui])
                            ep = p_est - (pace_lg + team_pace_resid[t1] + team_pace_resid[t2])
                            pace_lg += 0.004 * ep
                            team_pace_resid[t1] += 0.05 * ep
                            team_pace_resid[t2] += 0.05 * ep
                    team_pace_resid -= team_pace_resid.mean()

            # A snapshot-only Friday must still close Wednesday's possessions.
            if day in weekly:
                ff_week_p_lo, p_hi = weekly[day]
                s_hi = int(np.searchsorted(seg_p, p_hi, side="left"))
                s_wlo = int(np.searchsorted(seg_p, ff_week_p_lo, side="left"))
                act_w, gr_w, mom_w, _ = fast_block(
                    ff_week_p_lo,
                    p_hi,
                    s_wlo,
                    s_hi,
                    seg_p,
                    s_w_all,
                    s_off_all,
                    s_def_all,
                    ctx_all,
                    ot_all,
                    dt_all,
                    w_lev_all,
                    sqrt_w_all,
                    y_all,
                )
                for fi in range(4):
                    ff_filters[fi].enter_and_trade(act_w, moved_pids)
                    ff_filters[fi].absorb(act_w, gr_w, mom_w[:, 3 + fi], ff_po[:, fi], ff_pd[:, fi])

        snapshot = extract_snapshot(
            state, ff_filters, players, p_o, p_d, ff_po, ff_pd, FOUR_FACTOR_RULES
        )
        gold_hist_rows.extend(_gold_rows(players, z, s_end, po_emitted, snapshot))
        print(
            f"  Season {y}-{str(s_end)[-2:]} done in {time.monotonic() - ts:.1f}s (steps={len(step_days)}, active={state.players.size})",
            flush=True,
        )

    tm_df = pd.DataFrame(team_rows).drop_duplicates(["season_end", "game_date", "team_id"])
    pq.write_table(
        pa.Table.from_pandas(tm_df, preserve_index=False),
        cfg.out / "team_apex_daily_2027.parquet",
        compression="zstd",
    )
    gh_df = pd.DataFrame(gold_hist_rows).drop_duplicates(["season_end", "is_playoffs", "player_id"])
    pq.write_table(
        pa.Table.from_pandas(gh_df, preserve_index=False),
        cfg.out / "gold_history_2027.parquet",
        compression="zstd",
    )
    rt_df = pd.concat(rating_chunks, ignore_index=True).drop_duplicates(
        ["season_end", "game_date", "player_id"]
    )
    pq.write_table(
        pa.Table.from_pandas(rt_df, preserve_index=False),
        cfg.out / "ratings_apex_daily_2027.parquet",
        compression="zstd",
    )

    o_err = float(
        np.max(
            np.abs(
                rt_df["o_rating"]
                - (
                    rt_df["o_shooting"]
                    + rt_df["o_turnovers"]
                    + rt_df["o_rebounding"]
                    + rt_df["o_free_throws"]
                )
            )
        )
    )
    d_err = float(
        np.max(
            np.abs(
                rt_df["d_rating"]
                - (
                    rt_df["d_shooting"]
                    + rt_df["d_turnovers"]
                    + rt_df["d_rebounding"]
                    + rt_df["d_free_throws"]
                )
            )
        )
    )
    print(
        f"\nAPEX ratings complete in {time.monotonic() - t0:.1f}s! ratings={len(rt_df):,} | team={len(tm_df):,} | gold_hist={len(gh_df):,} | ledger err o={o_err:.2e}, d={d_err:.2e} | max_season=2027",
        flush=True,
    )
