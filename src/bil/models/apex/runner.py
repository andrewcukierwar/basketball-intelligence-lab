"""Tracked APEX game-head, H4 Totals, Playoff RAPM diagnostic, slate-sealing & live T-0 runner.

Consumes upstream ``minutes_v2``, ``ratings_apex_daily``, ``team_apex_daily``, and ``enrich_v2``
tables and performs all downstream modeling, sealing, and T-0 confirmed-lineups re-scoring in
tracked, market-free library code:

  - Restores ``game-context-v4-coach-two-column-r3`` coach IDs with strictly causal forward-carry
    for post-Dec-8 dates, reporting observed vs. forward-carried coach coverage explicitly.
  - Reads ``season/extension.json`` from ``live_refresh_dir`` and flags every unplayed stand-in
    slate game (``live_slate.py``) with ``is_standin = True``, nulling ``pts`` / ``actual_margin``
    / ``actual_total`` and excluding stand-ins from box logs, H2 training, and H4 online updates.
  - Runs H2 Four-Factor + diagonal matchup scoring, tracked H4 Totals (``env_halflife_games = 30.0``,
    strict ``>= 90%`` coach guard, zero silent ``pl_od``/``tm_od`` fills), and Playoff 4-season
    (3-year lookback) PBP Ridge RAPM diagnostic (75/25).
  - Provides atomic pre-tip daily slate sealing (``seal_daily_slate``) and live T-0
    confirmed-lineups re-scoring (``rescore_live_lineups_file`` with ``enforce_live_freshness=True``
    and full ``player_lookup`` for unlisted starters).
"""

from __future__ import annotations

import glob
import hashlib
import json
import os
import tempfile
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pandas as pd  # type: ignore[import-untyped]

from bil.evaluation import rfc3161_receipts
from bil.live import tipoff as live_tipoff
from bil.models import bil_xrapm_pure as pure
from bil.models.apex.config import (
    APEX_VERSION,
    AUTHORIZED_LIVE_SEASON_END,
    ENSEMBLE_PO_WEIGHTS,
    ENSEMBLE_RS_WEIGHTS,
    H4_PENALTIES,
    H4_PLAYER_RATE_NAMES,
    H4_RECURSION,
    MAX_SEASON_END,
    PLAYOFF_RAPM_CONFIG,
    TOTALS_WEIGHTS,
    require_admissible_season,
)
from bil.models.apex.head import (
    H2SeasonState,
    combine_totals,
    combine_two_arm_rs,
    fit_h2_head_with_states,
    fit_h4_totals,
    verify_ledger_closure,
)
from bil.models.apex.playoffs import (
    combine_playoff_arms,
    fit_playoff_rapm_head,
    fit_pre_playoff_rapm,
)
from bil.models.apex.tipoff import (
    DEF_SK,
    FACTORS,
    OFF_SK,
    PLAYER_FEATURE_NAMES,
    PRESS_SK,
    UNKNOWN_PLAYER_DEFAULTS,
    GameFeatureFrame,
    TipoffReceipt,
    rescore_game_tipoff,
    write_tipoff_receipt,
)
from bil.models.apex.totals import BoxSummary, build_h4_totals_features
from bil.models.bil_joint_context import pressure
from bil.models.starting_fives import Fives

ALL_SKILL_COLS: tuple[str, ...] = tuple(
    dict.fromkeys(
        list(FACTORS)
        + list(OFF_SK)
        + list(DEF_SK)
        + list(PRESS_SK)
        + ["o_rating", "d_rating", "net_sd", "pace_impact", "clutch_o", "clutch_d"]
    )
)


@dataclass(frozen=True)
class RunnerPaths:
    """Filesystem layout for an APEX replay or live daily run (strictly market-free)."""

    repo_root: Path
    artifacts_dir: Path  # contains minutes_v2, ratings, team, enrich, rotation, panels, players
    out_dir: Path
    live_refresh_dir: Path | None = None  # optional live refresh/nightly dir for 2026-27 logs
    jalen_v1_json: Path | None = (
        None  # optional explicit joint.json override (else live_refresh_dir/joint.json)
    )
    jalen_v2_json: Path | None = None  # optional scored JALEN v2 JSON
    minutes_filename: str = "minutes_v2_2027.parquet"
    rotation_filename: str = "rotation_2027.parquet"
    ratings_filename: str = "ratings_apex_daily_2027.parquet"
    team_filename: str = "team_apex_daily_2027.parquet"
    enrich_filename: str = "enrich_v2_2027.parquet"
    players_filename: str = "players_2027.npy"
    shot_clock: Path | None = None  # this morning's shots.parquet, else the frozen file


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_live_slate(live_refresh_dir: Path | None) -> tuple[set[str], dict[str, str]]:
    """Return ``(standin_game_ids, tip_utc_by_game_id)`` from ``season/extension.json``.

    Every game listed under ``slate.games`` in a live refresh/nightly directory has copied
    stand-in box scores (``bil.data.live_slate``) rather than real final outcomes.
    """
    if live_refresh_dir is None:
        return set(), {}
    ext_path = live_refresh_dir / "season/extension.json"
    if not ext_path.is_file():
        return set(), {}
    ext = json.loads(ext_path.read_text(encoding="utf-8"))
    slate_games = ext.get("slate", {}).get("games", [])
    gids: set[str] = set()
    tips: dict[str, str] = {}
    for g in slate_games:
        gid = str(g["game_id"]).zfill(10)
        gids.add(gid)
        if g.get("tip"):
            tips[gid] = str(g["tip"])
    return gids, tips


def build_calendar(
    repo_root: Path,
    max_season_end: int = MAX_SEASON_END,
    *,
    live_refresh_dir: Path | None = None,
    allow_authorized_2027: bool = False,
    max_game_date: str | None = None,
    shot_clock: Path | None = None,
) -> pd.DataFrame:
    """Build strictly causal 2013..max_season_end calendar with ``game-context-v4`` coaches.

    Reads ``season/extension.json`` from ``live_refresh_dir`` so any unplayed stand-in slate
    games are explicitly flagged ``is_standin = True`` and have ``pts = NaN`` (never scored as
    real finals and never fed into lagged team/league features or win counters).
    """
    require_admissible_season(
        max_season_end,
        max_season_end=max_season_end,
        allow_authorized_2027=allow_authorized_2027,
    )
    slate_gids, _ = read_live_slate(live_refresh_dir)

    shots = shot_clock or repo_root / "data/processed/shot-clock-946-v1/shots.parquet"
    con = duckdb.connect()
    hist_max = min(2026, max_season_end)
    files = [
        sorted(glob.glob(f"{repo_root}/data/raw/{y - 1}-{y % 100:02d}/*/team_game_logs.parquet"))[
            -1
        ]
        for y in range(2013, hist_max + 1)
    ]
    if max_season_end == AUTHORIZED_LIVE_SEASON_END:
        if live_refresh_dir is None:
            raise ValueError("live_refresh_dir is required when max_season_end == 2027")
        live_tlogs = (
            live_refresh_dir / "season/data/raw/2026-27/issue-861-v3r4/team_game_logs.parquet"
        )
        if not live_tlogs.is_file():
            raise FileNotFoundError(f"Live 2026-27 team_game_logs not found: {live_tlogs}")
        files.append(str(live_tlogs))

    gc_v4 = repo_root / "data/processed/game-context-v4-coach-two-column-r3/game_context.parquet"
    if not gc_v4.is_file():
        raise FileNotFoundError(f"Canonical coach game-context v4 not found: {gc_v4}")

    gc_v3_sql = ""
    if live_refresh_dir is not None:
        gc_v3 = (
            live_refresh_dir / "season/data/processed/game-context-v3-release/game_context.parquet"
        )
        if gc_v3.is_file():
            gc_v3_sql = f"""
            UNION ALL
            SELECT game_id::INT g, team_id::BIGINT t, game_date::DATE d, (season + 1)::INT s,
                   designated_home hm, neutral_site::INT neutral,
                   least(4, coalesce(rest_days, 3)) AS rest, coalesce(b2b::INT, 0) AS back,
                   coalesce(three_in_four::INT, 0) AS dense, ln(1 + coalesce(travel_miles, 0)) miles,
                   denver_or_salt_lake::INT altitude, covid_era::INT covid,
                   postgame_attendance fans, head_coach_id, 2 AS prio
            FROM '{gc_v3}'
            WHERE season BETWEEN 2012 AND {max_season_end - 1}
            """

    max_rs_gid = 20000000 + (max_season_end - 2001) * 100000 + 99999
    max_po_gid = 40000000 + (min(2026, max_season_end) - 2001) * 100000 + 99999
    date_filter = f"AND game_date::DATE <= DATE '{max_game_date}'" if max_game_date else ""
    v = con.sql(
        f"""
        WITH games AS (
            SELECT game_id::INT g, team_id::BIGINT t, game_date::DATE d, season::INT s, pts, pace,
                   fg3a/NULLIF(fga, 0) rate3, fg3m - .36*fg3a luck, off_rating ortg, def_rating drtg,
                   (game_id::INT > 40000000)::INT po
            FROM read_parquet({files}, union_by_name=true)
            WHERE season BETWEEN 2013 AND {max_season_end}
              {date_filter}
              AND (game_id::INT BETWEEN 21200000 AND {max_rs_gid}
                   OR game_id::INT BETWEEN 41200000 AND {max_po_gid})
        ), ctx_all AS (
            SELECT game_id::INT g, team_id::BIGINT t, game_date::DATE d, (season + 1)::INT s,
                   designated_home hm, neutral_site::INT neutral,
                   least(4, coalesce(rest_days, 3)) AS rest, coalesce(b2b::INT, 0) AS back,
                   coalesce(three_in_four::INT, 0) AS dense, ln(1 + coalesce(travel_miles, 0)) miles,
                   denver_or_salt_lake::INT altitude, covid_era::INT covid,
                   postgame_attendance fans, head_coach_id, 1 AS prio
            FROM '{gc_v4}'
            WHERE season BETWEEN 2012 AND {max_season_end - 1}
            {gc_v3_sql}
        ), ctx AS (
            SELECT g, t, d, s, hm, neutral, rest, back, dense, miles, altitude, covid, fans,
                   head_coach_id
            FROM (
                SELECT *, ROW_NUMBER() OVER (PARTITION BY g, t ORDER BY prio ASC) AS rn
                FROM ctx_all
            )
            WHERE rn = 1
        ), clk AS (
            SELECT game_id::INT g, team_id::BIGINT t, countif(shot_clock <= 7) late
            FROM '{shots}'
            WHERE season_end BETWEEN 2013 AND {max_season_end} GROUP BY ALL
        )
        SELECT * FROM games JOIN ctx USING(g, t, d, s) LEFT JOIN clk USING(g, t)
        ORDER BY d, g, hm DESC
        """
    ).df()
    con.close()

    if v.duplicated(["d", "t"]).any():
        raise ValueError("Duplicate (date, team) rows in calendar")
    if not (v.iloc[::2].hm.all() and not v.iloc[1::2].hm.any()):
        raise ValueError("Calendar rows are not cleanly home/away interleaved")
    if not (v.g.to_numpy()[::2] == v.g.to_numpy()[1::2]).all():
        raise ValueError("Calendar rows have mismatched home/away game IDs")

    # Flag stand-in slate rows and null their copied outcomes BEFORE any rolling features
    g_strs = pd.Series([f"{int(g):010d}" for g in v["g"].tolist()], index=v.index)
    v["is_standin"] = g_strs.isin(slate_gids).to_numpy(dtype=bool)
    if v["is_standin"].any():
        for col in ("pts", "pace", "rate3", "luck", "ortg", "drtg", "fans", "late"):
            v.loc[v["is_standin"], col] = np.nan

    # Chronologically forward-carry each team's latest observed coach ID (strictly causal)
    coach_num = pd.to_numeric(v["head_coach_id"], errors="coerce")
    v["coach_observed"] = coach_num.notna().to_numpy(dtype=bool)
    v["coach_id_int"] = coach_num.groupby(v["t"]).ffill().fillna(-1).astype(np.int64)
    coach_cov = float((v.loc[v["s"] >= 2016, "coach_id_int"] > 0).mean())
    if coach_cov < 0.90:
        raise ValueError(f"Calendar coach coverage too low: {coach_cov:.3f} < 0.90")

    v["opp"] = v.t.to_numpy().reshape(-1, 2)[:, ::-1].ravel()
    v["opp_pts"] = v.pts.to_numpy().reshape(-1, 2)[:, ::-1].ravel()
    v["win"] = (v.pts > v.opp_pts) & (~v["is_standin"])
    for k in ("pace", "rate3", "ortg", "drtg"):
        v["lag_" + k] = v.groupby("t")[k].transform(lambda x: x.shift().ewm(halflife=16).mean())
    v["lag_fans"] = v.groupby(["t", "hm", "s"]).fans.transform(
        lambda x: x.shift().rolling(5, min_periods=1).mean()
    )
    done_v = v.loc[~v["is_standin"]]
    all_days = np.sort(v["d"].unique())
    for k in ("pts", "pace", "ortg", "rate3"):
        by_day = done_v.groupby("d", sort=True)[k].agg(["sum", "count"])
        done_days = by_day.index.to_numpy()
        ewm_vals = (
            by_day["sum"].ewm(halflife=24).mean() / by_day["count"].ewm(halflife=24).mean()
        ).to_numpy(dtype=np.float64)
        pos = np.searchsorted(done_days, all_days, side="left") - 1
        mapped = {
            d_val: (float(ewm_vals[idx]) if idx >= 0 else np.nan)
            for d_val, idx in zip(all_days, pos.tolist(), strict=True)
        }
        v["lg_" + k] = v["d"].map(mapped)

    v["race"] = 0.0
    v["press_late"] = 0.0
    v["press_threes"] = 0.0
    history: dict[int, tuple[pd.Timestamp, np.ndarray]] = {}
    current: int | None = None
    played: Counter[str] = Counter()
    wins: Counter[str] = Counter()
    for (s, day), rows in v.groupby(["s", "d"], sort=True):
        s_int = int(s)
        if current != s_int:
            current = s_int
            played = Counter()
            wins = Counter()
        for r in rows.itertuples():
            if s_int >= 2016 and not r.po:
                v.at[r.Index, "race"] = pressure(str(r.t), s_int - 1, wins, played)
            d0, z = history.get(int(r.t), (day, np.zeros(3)))
            z = z * 0.5 ** ((day - d0).days / 2.0)
            v.at[r.Index, "press_late"] = z[1] / (8.0 + z[0])
            v.at[r.Index, "press_threes"] = z[2] / (8.0 + z[0])
        amounts = rows[["late", "luck"]].fillna(0.0).to_numpy()
        for i, r in enumerate(rows.itertuples()):
            if bool(r.is_standin):
                continue
            if not r.po:
                played[str(r.t)] += 1
                wins[str(r.t)] += int(r.win)
            d0, z = history.get(int(r.t), (day, np.zeros(3)))
            history[int(r.t)] = (
                day,
                z * 0.5 ** ((day - d0).days / 2.0) + np.r_[1.0, amounts[i] - amounts[i ^ 1]],
            )

    return v.drop(
        columns=["pace", "rate3", "luck", "ortg", "drtg", "fans", "late", "win", "opp_pts"]
    )


def _load_box_logs(
    repo_root: Path,
    max_season_end: int,
    live_refresh_dir: Path | None,
    *,
    exclude_game_ids: set[str] | None = None,
    max_game_date: str | None = None,
) -> pure.BoxLogs:
    """Load strictly chronological completed-game box logs through ``max_season_end``."""
    base = pure.load_box_logs(repo_root / "data", min(2025, max_season_end - 1))
    if max_season_end < AUTHORIZED_LIVE_SEASON_END:
        return base
    if live_refresh_dir is None:
        raise ValueError("live_refresh_dir required for 2026-27 box logs")
    p27 = str(live_refresh_dir / "season/data/raw/2026-27/issue-861-v3r4/player_game_logs.parquet")
    excl_sql = ""
    if exclude_game_ids:
        quoted = ", ".join(f"'{g}'" for g in sorted(exclude_game_ids))
        excl_sql = f"AND lpad(CAST(game_id AS VARCHAR), 10, '0') NOT IN ({quoted})"
    date_sql = f"AND CAST(game_date AS DATE) <= DATE '{max_game_date}'" if max_game_date else ""
    query = f"""
        WITH g AS (
            SELECT CAST(game_id AS BIGINT) gid, CAST(player_id AS BIGINT) pid,
                   CAST(team_id AS BIGINT) tid, CAST(game_date AS DATE) AS played, *
            FROM read_parquet(?)
            WHERE min > 0
              AND substr(lpad(CAST(game_id AS VARCHAR), 10, '0'), 1, 3) IN ('002', '004')
              {excl_sql}
              {date_sql}
        ), score AS (SELECT gid, tid, sum(pts) pts FROM g GROUP BY ALL),
        margin AS (
            SELECT a.gid, a.tid, a.pts - b.pts AS m
            FROM score a JOIN score b ON a.gid = b.gid AND a.tid <> b.tid
        )
        SELECT g.pid, date_diff('day', DATE '1970-01-01', g.played) AS day, g.poss, g.min, g.pts,
               g.ast, g.tov, g.stl, g.blk, g.oreb, g.dreb, g.pf, g.fga, g.fg3a, g.fta, g.fgm,
               g.fg3m, g.ftm, g.plus_minus, g.usg_pct, g.ast_pct, g.pie, g.e_net_rating, m.m
        FROM g LEFT JOIN margin m ON g.gid = m.gid AND g.tid = m.tid
        ORDER BY g.played, g.gid, g.pid
    """
    with duckdb.connect() as db:
        got = db.execute(query, [p27]).fetchnumpy()
    if not len(got["pid"]):
        return base
    raw27 = {k: np.ma.filled(np.ma.asarray(v).astype(np.float64), np.nan) for k, v in got.items()}
    epoch = 719163
    b27 = pure.BoxLogs(
        player=raw27["pid"].astype(np.int64),
        day=raw27["day"].astype(np.int64) + epoch,
        values=pure._values(raw27),
    )
    return pure.BoxLogs(
        player=np.concatenate([base.player, b27.player]),
        day=np.concatenate([base.day, b27.day]),
        values=np.vstack([base.values, b27.values]),
    )


def load_day_player_lookup(
    paths: RunnerPaths,
    season_end: int,
    day_str: str,
) -> dict[int, dict[str, float]]:
    """Load all player ratings & enrichment skills for ``day_str`` to score unlisted starters."""
    rat_p = paths.artifacts_dir / paths.ratings_filename
    enr_p = paths.artifacts_dir / paths.enrich_filename
    enr_cols = [k for k in ALL_SKILL_COLS if k not in ("o_rating", "d_rating", "net_sd", *FACTORS)]
    sel_e = ", ".join(f"COALESCE(e.{k}, 0.0) AS {k}" for k in enr_cols)
    con = duckdb.connect()
    df = con.execute(
        f"""
        SELECT r.player_id::BIGINT AS player_id,
               r.o_rating, r.d_rating, r.net_sd / 1.4 AS net_sd,
               r.o_shooting, r.o_turnovers, r.o_rebounding, r.o_free_throws,
               r.d_shooting, r.d_turnovers, r.d_rebounding, r.d_free_throws,
               {sel_e}
        FROM '{rat_p}' r
        LEFT JOIN '{enr_p}' e
          ON r.season_end = e.season_end AND r.game_date::DATE = e.game_date::DATE
             AND r.player_id = e.player_id
        WHERE r.season_end = {int(season_end)} AND r.game_date::DATE = DATE '{day_str}'
        """
    ).fetchdf()
    con.close()
    out: dict[int, dict[str, float]] = {}
    cols = [c for c in df.columns if c != "player_id"]
    for row in df.itertuples(index=False):
        pid = int(row[0])
        out[pid] = {c: float(v) for c, v in zip(cols, row[1:], strict=True) if pd.notna(v)}
    return out


def run_h2_with_frames(
    paths: RunnerPaths,
    cal: pd.DataFrame,
    max_season_end: int = MAX_SEASON_END,
    *,
    allow_authorized_2027: bool = False,
    frame_dates: set[str] | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame, dict[int, H2SeasonState], dict[str, GameFeatureFrame]]:
    """Run walk-forward H2 [T-30] head, returning forecasts, ledger, fitted states, and optional frames."""
    _, slate_tips = read_live_slate(paths.live_refresh_dir)

    ar = cal[cal.s.between(2014, 2015)].reset_index(drop=True)
    av = ar.iloc[::2].reset_index(drop=True)
    am = ar.pts.to_numpy()[::2] - ar.pts.to_numpy()[1::2]
    at = ar.pts.to_numpy()[::2] + ar.pts.to_numpy()[1::2] - 2.0 * av.lg_pts.to_numpy()
    hca = np.array([am[(av.po == k) & (av.neutral == 0)].mean() for k in (0, 1)])
    delta = float(at[av.po == 1].mean() - at[av.po == 0].mean())
    hca[1] = 0.5 * hca[0] + 0.5 * hca[1]
    warm_var = float(np.mean((am - hca[av.po.to_numpy(int)]) ** 2))

    cal_e = cal[cal.s.between(2016, max_season_end)].reset_index(drop=True)
    c = cal_e.iloc[::2].reset_index(drop=True)
    a = cal_e.iloc[1::2].reset_index(drop=True)
    n = len(c)

    cal_h_df = pd.DataFrame(
        {
            "game_id": c["g"].to_numpy(dtype=np.int64),
            "home_team_id": c["t"].to_numpy(dtype=np.int64),
            "season_end": c["s"].to_numpy(dtype=np.int64),
        }
    )
    min_p = paths.artifacts_dir / paths.minutes_filename
    rot_p = paths.artifacts_dir / paths.rotation_filename
    rat_p = paths.artifacts_dir / paths.ratings_filename
    enr_p = paths.artifacts_dir / paths.enrich_filename
    tm_p = paths.artifacts_dir / paths.team_filename

    con = duckdb.connect()
    con.register("cal_h", cal_h_df)
    con.execute(
        f"""
        CREATE TEMP TABLE rot_raw AS
        SELECT season_end, game_date::DATE AS game_date, game_id::BIGINT AS game_id,
               team_id, player_id, home, minutes
        FROM '{rot_p}' WHERE season_end = 2016 AND minutes > 0
        UNION ALL
        SELECT m.season_end, m.game_date::DATE AS game_date, CAST(m.game_id AS BIGINT) AS game_id,
               m.team_id, m.player_id, (m.team_id = ch.home_team_id) AS home, m.min_t30 AS minutes
        FROM '{min_p}' m
        JOIN cal_h ch ON CAST(m.game_id AS BIGINT) = ch.game_id
        WHERE m.season_end BETWEEN 2017 AND {max_season_end} AND m.min_t30 > 0
        """
    )
    miss = con.execute(
        """
        WITH cov AS (SELECT DISTINCT game_id FROM rot_raw)
        SELECT ch.season_end, COUNT(*) FROM cal_h ch LEFT JOIN cov USING (game_id)
        WHERE ch.season_end >= 2017 AND cov.game_id IS NULL GROUP BY 1 ORDER BY 1
        """
    ).fetchall()
    if miss:
        raise ValueError(f"Missing calendar games in {min_p.name} (2017..{max_season_end}): {miss}")

    con.execute(
        """
        CREATE TEMP TABLE rot2 AS
        SELECT season_end, game_date, game_id, team_id, player_id, home,
               minutes * 240.0 / SUM(minutes) OVER (PARTITION BY game_id, team_id) AS minutes
        FROM rot_raw
        """
    )
    enr_cols = [k for k in ALL_SKILL_COLS if k not in ("o_rating", "d_rating", "net_sd", *FACTORS)]
    sel_e = ", ".join(f"COALESCE(e.{k}, 0.0) AS {k}" for k in enr_cols)
    r = con.execute(
        f"""
        SELECT l.*,
               r.o_rating, r.d_rating, r.net_sd / 1.4 AS net_sd,
               r.o_shooting, r.o_turnovers, r.o_rebounding, r.o_free_throws,
               r.d_shooting, r.d_turnovers, r.d_rebounding, r.d_free_throws,
               {sel_e},
               COALESCE(t.team_o_resid, 0.0) AS team_o_resid,
               COALESCE(t.team_d_resid, 0.0) AS team_d_resid,
               COALESCE(t.team_pace_resid, 0.0) AS team_pace_resid
        FROM rot2 l
        LEFT JOIN '{rat_p}' r
          ON l.season_end = r.season_end AND l.game_date = r.game_date::DATE
             AND l.player_id = r.player_id
        LEFT JOIN '{enr_p}' e
          ON l.season_end = e.season_end AND l.game_date = e.game_date::DATE
             AND l.player_id = e.player_id
        LEFT JOIN '{tm_p}' t
          ON l.season_end = t.season_end AND l.game_date = t.game_date::DATE
             AND l.team_id = t.team_id
        ORDER BY l.game_date, l.game_id, l.home DESC, l.player_id
        """
    ).fetchdf()
    con.close()

    unk = r["o_rating"].isna()
    for col, val in UNKNOWN_PLAYER_DEFAULTS.items():
        r.loc[unk, col] = val
    r[list(ALL_SKILL_COLS)] = r[list(ALL_SKILL_COLS)].fillna(0.0)

    sideidx = pd.MultiIndex.from_frame(cal_e[["g", "t"]]).get_indexer(
        pd.MultiIndex.from_frame(r[["game_id", "team_id"]])
    )
    keep_r = sideidx >= 0
    if not keep_r.all():
        r = r.loc[keep_r].reset_index(drop=True)
        sideidx = sideidx[keep_r]
    order = np.argsort(sideidx, kind="stable")
    r = r.iloc[order].reset_index(drop=True)
    sideidx = sideidx[order]
    if not (sideidx.min() == 0 and sideidx.max() == 2 * n - 1 and len(np.unique(sideidx)) == 2 * n):
        raise ValueError("Incomplete side alignment between calendar and minutes")
    first = np.r_[0, np.flatnonzero(np.diff(sideidx)) + 1]

    def agg(x: np.ndarray) -> np.ndarray:
        out_arr: np.ndarray = np.add.reduceat(np.asarray(x, dtype=np.float64), first, axis=0)
        return out_arr

    m = r["minutes"].to_numpy(dtype=np.float64).copy()
    for i_s in np.unique(sideidx[m > 48.0]):
        pos = sideidx == i_s
        z_m = m[pos]
        while z_m.max() > 48.0:
            free = z_m < 48.0
            z_m[z_m > 48.0] = 48.0
            z_m[free] *= (240.0 - z_m[~free].sum()) / z_m[free].sum()
        m[pos] = z_m
    if not np.allclose(agg(m), 240.0):
        raise ValueError("Team minutes did not normalize to 240.0")
    share = m / 240.0
    sign = np.where(np.arange(2 * n) % 2 == 0, 1.0, -1.0)

    off_p = r[list(OFF_SK)].to_numpy(dtype=np.float64)
    def_p = r[list(DEF_SK)].to_numpy(dtype=np.float64)
    o_team = agg(share[:, None] * off_p)
    d_team = agg(share[:, None] * def_p)

    po = c.po.to_numpy(int)
    fans = c.lag_fans.fillna(18000.0).to_numpy()
    home = (1.0 - c.neutral.to_numpy(float)) * np.where(
        c.covid == 1, 0.57 + 0.43 * np.clip(fans / 18000.0, 0.0, 1.0), 1.0
    )
    lg = c.lg_pts.to_numpy(float)
    pace = c.lg_pace.to_numpy(float)
    tempo = (c.lag_pace.to_numpy() + a.lag_pace.to_numpy()) / 2.0 - pace
    q = (pace + 0.9 * tempo - 1.9 * po) / 100.0
    b2 = (a.back - c.back).to_numpy(float)
    fatigue = (c.rest - a.rest).clip(-3, 3).to_numpy(float)
    lg_eff = c.lg_ortg.to_numpy(float)
    team_o = r["team_o_resid"].to_numpy(float)[first]
    team_d = r["team_d_resid"].to_numpy(float)[first]
    team_p = r["team_pace_resid"].to_numpy(float)[first]
    stakes = (c.race - a.race).to_numpy(float)

    feat: dict[str, np.ndarray] = {}
    f0: dict[str, np.ndarray] = {}
    pen: dict[str, float] = {}
    raw: dict[str, tuple[np.ndarray, np.ndarray]] = {}

    def add(nm: str, x0: np.ndarray, x1: np.ndarray, b0_v: float, b1_v: float, sd_v: float) -> None:
        xx = np.stack([np.asarray(x0, float), np.asarray(x1, float)], axis=-1)
        if not np.isfinite(xx).all():
            raise ValueError(f"Non-finite values in H2 feature {nm!r}")
        feat[nm] = xx
        f0[nm] = np.array([b0_v, b1_v])
        pen[nm] = sd_v

    zer = np.zeros(n)
    add("basketball_base", home * hca[po], lg * 2.0, 1.0, 1.0, 1e-6)
    add("regime", home * po, po, 0.0, delta, 0.9)
    add("calibration", home, np.ones(n), 0.0, 0.0, 1.0)
    add("pace", zer, tempo, 0.0, 1.7, 0.25)
    add("schedule", b2, c.back + a.back, 1.25, -0.5, 0.65)
    add("rest", fatigue, c.rest + a.rest - 3.0, 0.25, 0.2, 0.4)
    add("race", stakes, zer, 2.5, 0.0, 1.5)
    add("altitude", c.altitude * home, c.altitude, 0.4, 0.4, 0.8)
    add("travel", (a.miles - c.miles) / 6.0, (a.miles + c.miles - 8.0) / 6.0, 0.1, 0.0, 0.4)
    add("league", zer, lg_eff - 110.0, 0.0, 0.0, 0.1)
    for lab, xx, beta in [("team_o", team_o, 1.0), ("team_d", team_d, -1.0)]:
        add(lab, q * (xx[::2] - xx[1::2]), q * (xx[::2] + xx[1::2]) * beta, 1.0, 1.0, 0.25)
    add("team_pace", zer, team_p[::2] + team_p[1::2], 0.0, 0.0, 0.35)
    for lab, xx, beta in [
        ("form_o", cal_e.lag_ortg.to_numpy(), 1.0),
        ("form_d", -cal_e.lag_drtg.to_numpy(), -1.0),
    ]:
        add(lab, xx[::2] - xx[1::2], beta * (xx[::2] + xx[1::2]) - 2.0 * lg_eff, 0.0, 0.15, 0.06)
    for k in ("late", "threes"):
        zk = cal_e["press_" + k].to_numpy()
        add("pressure_" + k, zk[::2] - zk[1::2], zer, 0.0, 0.0, 0.45)

    def player_feat(k: str, xx: np.ndarray, bm: float, bt: float, sd_v: float) -> None:
        x1 = xx * sign[sideidx]
        x2 = -xx if k.startswith("d_") else xx
        if k == "pace_impact":
            x1 = x1 * 0.0
        raw[k] = (x1, x2)
        add(
            k,
            agg(x1).reshape(-1, 2).sum(axis=1),
            agg(x2).reshape(-1, 2).sum(axis=1),
            bm,
            bt,
            sd_v,
        )

    for k in FACTORS:
        player_feat(k, 5.0 * share * r[k].to_numpy() * q[sideidx // 2], 1.0, 1.0, 0.10)
    player_feat("pace_impact", share * r["pace_impact"].to_numpy(), 0.0, 0.0, 0.55)
    player_feat("uncertainty", share * (r["net_sd"].to_numpy() - 1.6), -5.0, 0.0, 2.0)
    player_feat(
        "extra_load",
        share * np.maximum(m - r["shot_pressure_load"].to_numpy(), 0.0),
        -0.05,
        0.0,
        0.045,
    )
    for k in PRESS_SK:
        player_feat(k, share * r[k].to_numpy(), 0.0, 0.0, 0.18)
    z_star = share * 5.0 * np.maximum(0.0, r["o_rating"].to_numpy() - 1.0)
    mx = np.maximum.reduceat(z_star, first)
    is_top = z_star == mx[sideidx]
    player_feat("star_max", z_star * is_top / agg(is_top)[sideidx], 0.0, 0.0, 0.20)
    player_feat("crowding", 0.5 * z_star * (agg(z_star)[sideidx] - z_star), 0.0, 0.0, 0.09)
    for k in ("o", "d"):
        player_feat(k + "_clutch", share * r["clutch_" + k].to_numpy(), 0.0, 0.0, 0.10)

    names = list(feat)
    x_design = np.stack(list(feat.values()), axis=2)
    b0 = np.stack(list(f0.values())).T
    prior_sd = np.array(list(pen.values()), dtype=np.float64)
    y = np.stack([c.pts - a.pts, c.pts + a.pts], axis=-1).astype(np.float64)
    p_ids = r[["player_id", "team_id", "game_id"]].copy()
    p_ids["minutes"] = m

    preds_df, ledger_df, states = fit_h2_head_with_states(
        seasons=c.s.to_numpy(dtype=np.int64),
        is_playoffs=po.astype(bool),
        y=y,
        x_design=x_design,
        b0=b0,
        prior_sd=prior_sd,
        names=names,
        scale_by_sd_names=set(PRESS_SK) | {"o_clutch", "d_clutch", "pace_impact"},
        off_team=o_team,
        def_team=d_team,
        off_player=off_p,
        def_player=def_p,
        player_side_idx=sideidx.astype(np.int64),
        player_share=share,
        player_raw=raw,
        player_ids_df=p_ids,
        game_ids=c.g.to_numpy(dtype=np.int64),
        warm_var=warm_var,
        eval_seasons=list(range(2016, max_season_end + 1)),
        max_season_end=max_season_end,
        allow_authorized_2027=allow_authorized_2027,
    )
    preds_df["game_id_str"] = [f"{int(g):010d}" for g in preds_df["game_id"]]
    preds_df["game_date"] = pd.to_datetime(c.d.to_numpy())
    preds_df["home_team_id"] = c.t.to_numpy(dtype=np.int64)
    preds_df["away_team_id"] = c.opp.to_numpy(dtype=np.int64)
    preds_df["is_standin"] = c["is_standin"].to_numpy(dtype=bool)
    preds_df["actual_margin"] = y[:, 0]
    preds_df["actual_total"] = y[:, 1]
    verify_ledger_closure(preds_df, ledger_df)

    frames: dict[str, GameFeatureFrame] = {}
    if frame_dates:
        ctx_indices = [i for i, nm in enumerate(names) if nm not in PLAYER_FEATURE_NAMES]
        r_with_m = r.copy()
        r_with_m["minutes"] = m
        keep_cols = ["player_id", "team_id", "minutes", *ALL_SKILL_COLS]
        d_strs = pd.to_datetime(c.d.to_numpy()).strftime("%Y-%m-%d").tolist()
        for g_i, d_str in enumerate(d_strs):
            if d_str not in frame_dates:
                continue
            s_end = int(c.s.iloc[g_i])
            st = states[s_end]
            ctx_m = float((x_design[g_i, 0, ctx_indices] * st.coeff[0, ctx_indices]).sum())
            ctx_t = float((x_design[g_i, 1, ctx_indices] * st.coeff[1, ctx_indices]).sum())
            gid_int = int(c.g.iloc[g_i])
            gid_str = f"{gid_int:010d}"
            tip_iso = slate_tips.get(gid_str)
            tip_dt = (
                datetime.fromisoformat(tip_iso)
                if tip_iso is not None
                else datetime(2099, 1, 1, tzinfo=UTC)
            )
            p_sub = r_with_m.loc[r_with_m["game_id"] == gid_int, keep_cols].reset_index(drop=True)
            frames[gid_str] = GameFeatureFrame(
                game_id=gid_str,
                season_end=s_end,
                game_date=d_str,
                tip_utc=tip_dt,
                home_team_id=int(c.t.iloc[g_i]),
                away_team_id=int(c.opp.iloc[g_i]),
                is_playoffs=bool(po[g_i]),
                q_tempo=float(q[g_i]),
                ctx_margin_base=ctx_m,
                ctx_total_base=ctx_t,
                players_df=p_sub,
            )
    return preds_df, ledger_df, states, frames


def run_h4_totals(
    paths: RunnerPaths,
    cal: pd.DataFrame,
    h2_df: pd.DataFrame,
    max_season_end: int = MAX_SEASON_END,
    *,
    allow_authorized_2027: bool = False,
    max_game_date: str | None = None,
) -> np.ndarray:
    """Run tracked H4 Totals with ``v4`` coaches active and stand-in box rows excluded."""
    slate_gids, _ = read_live_slate(paths.live_refresh_dir)
    con = duckdb.connect()
    hist_max = min(2026, max_season_end)
    live_box_sql = ""
    if max_season_end == AUTHORIZED_LIVE_SEASON_END:
        if paths.live_refresh_dir is None:
            raise ValueError("live_refresh_dir is required for 2026-27 H4 box totals")
        p27 = (
            paths.live_refresh_dir
            / "season/data/raw/2026-27/issue-861-v3r4/player_game_logs.parquet"
        )
        excl_sql = ""
        if slate_gids:
            quoted = ", ".join(f"'{g}'" for g in sorted(slate_gids))
            excl_sql = f"AND lpad(game_id::VARCHAR, 10, '0') NOT IN ({quoted})"
        date_sql = f"AND CAST(game_date AS DATE) <= DATE '{max_game_date}'" if max_game_date else ""
        live_box_sql = f"""
        UNION ALL
        SELECT lpad(game_id::VARCHAR, 10, '0') AS game_id, CAST(team_id AS BIGINT) AS team_id,
               SUM(pts) AS pts, SUM(fga) AS fga, SUM(fg3a) AS fg3a, SUM(fta) AS fta,
               SUM(oreb) AS oreb, SUM(tov) AS tov, SUM(min) AS tmin
        FROM read_parquet('{p27}')
        WHERE lpad(game_id::VARCHAR, 10, '0') LIKE '002%'
          {excl_sql}
          {date_sql}
        GROUP BY 1, 2
        """
    raw_box = con.execute(
        f"""
        SELECT game_id, CAST(team_id AS BIGINT) AS team_id,
               SUM(points) AS pts, SUM(field_goals_attempted) AS fga,
               SUM(threes_attempted) AS fg3a, SUM(free_throws_attempted) AS fta,
               SUM(offensive_rebounds) AS oreb, SUM(turnovers) AS tov,
               SUM(played_ms) / 60000.0 AS tmin
        FROM read_parquet('{paths.repo_root}/data/raw/stats-mirror-936-v2/box.parquet')
        WHERE season_end BETWEEN 2016 AND {hist_max}
          AND (game_id LIKE '002%' OR game_id LIKE '004%')
        GROUP BY 1, 2
        {live_box_sql}
        """
    ).fetchdf()
    box_map = {
        (str(r.game_id), int(r.team_id)): BoxSummary(
            float(r.pts),
            float(r.fga),
            float(r.fg3a),
            float(r.fta),
            float(r.oreb),
            float(r.tov),
            float(r.tmin),
        )
        for r in raw_box.itertuples(index=False)
    }

    players = np.load(paths.artifacts_dir / paths.players_filename)
    logs = _load_box_logs(
        paths.repo_root,
        max_season_end,
        paths.live_refresh_dir,
        exclude_game_ids=slate_gids,
        max_game_date=max_game_date,
    )
    c_i = pure._C
    who = np.searchsorted(players, logs.player)
    n_p = int(players.size)

    min_p = paths.artifacts_dir / paths.minutes_filename
    rot_p = paths.artifacts_dir / paths.rotation_filename
    rat_p = paths.artifacts_dir / paths.ratings_filename
    tm_p = paths.artifacts_dir / paths.team_filename

    m_df = con.execute(
        f"""
        SELECT season_end, game_id, game_date::DATE AS game_date, team_id, player_id,
               min_t30 AS minutes
        FROM '{min_p}' WHERE season_end BETWEEN 2017 AND {max_season_end}
        UNION ALL
        SELECT season_end, printf('%010d', game_id) AS game_id, game_date::DATE AS game_date,
               team_id, player_id, minutes
        FROM '{rot_p}' WHERE season_end = 2016
        """
    ).fetchdf()
    m_df["day_ord"] = pd.to_datetime(m_df["game_date"]).map(lambda d: d.toordinal())
    cols_idx = [c_i[k] for k in ("min", "poss", "pts", "fta", "fg3a", "tov", "oreb", "pf")]
    v_mat = logs.values[:, cols_idx]
    tot = np.zeros((n_p, len(cols_idx)), dtype=np.float64)
    used, prev_d = 0, 0
    priors = np.array([75.0, 15.5, 3.2, 4.8, 2.0, 1.5, 3.0], dtype=np.float64)
    pad = 220.0
    rate_by_day: dict[int, np.ndarray] = {}
    for day in sorted(m_df["day_ord"].unique().tolist()):
        end = int(np.searchsorted(logs.day, day, side="left"))
        if prev_d:
            tot *= 0.5 ** ((day - prev_d) / 160.0)
        if end > used:
            wt = 0.5 ** ((day - logs.day[used:end]) / 160.0)
            np.add.at(tot, who[used:end], v_mat[used:end] * wt[:, None])
        used, prev_d = end, day
        den = tot[:, 0] + pad
        rate_by_day[day] = np.column_stack(
            [(tot[:, j + 1] * 36.0 + pad * priors[j]) / den for j in range(7)]
        ).astype(np.float32)

    p_loc = np.searchsorted(players, m_df["player_id"].to_numpy(dtype=np.int64))
    valid_p = (p_loc < n_p) & (
        players[np.minimum(p_loc, n_p - 1)] == m_df["player_id"].to_numpy(dtype=np.int64)
    )
    p_loc_s = np.where(valid_p, p_loc, 0)
    feats = np.zeros((len(m_df), 7), dtype=np.float32)
    for day, grp_idx in m_df.groupby("day_ord").groups.items():
        idx = grp_idx.to_numpy()
        f_sub = rate_by_day[int(day)][p_loc_s[idx]]
        f_sub[~valid_p[idx]] = priors.astype(np.float32)
        feats[idx] = f_sub

    msum = m_df.groupby(["game_id", "team_id"])["minutes"].transform("sum").to_numpy()
    w_m = np.where(msum > 0, m_df["minutes"].to_numpy() / msum, 0.0)
    tmp = m_df[["game_id", "team_id"]].copy()
    for j, nm in enumerate(H4_PLAYER_RATE_NAMES):
        tmp[nm] = feats[:, j] * w_m
    tg = tmp.groupby(["game_id", "team_id"], as_index=False).sum()

    ap_tot = con.execute(
        f"""
        WITH m0 AS (
            SELECT season_end, game_id, game_date::DATE AS game_date, team_id, player_id,
                   min_t30 AS minutes
            FROM '{min_p}' WHERE season_end BETWEEN 2017 AND {max_season_end}
            UNION ALL
            SELECT season_end, printf('%010d', game_id) AS game_id, game_date::DATE AS game_date,
                   team_id, player_id, minutes
            FROM '{rot_p}' WHERE season_end = 2016
        )
        SELECT m0.game_id, m0.team_id,
               5.0 * SUM(m0.minutes * (COALESCE(r.o_rating, -1.5) - COALESCE(r.d_rating, -1.0)))
                 / NULLIF(SUM(m0.minutes), 0) AS pl_od
        FROM m0 LEFT JOIN '{rat_p}' r
          ON m0.season_end = r.season_end AND m0.game_date = r.game_date::DATE
             AND m0.player_id = r.player_id
        GROUP BY 1, 2
        """
    ).fetchdf()
    tm = pd.read_parquet(tm_p)
    tm = tm[tm["season_end"] <= max_season_end].copy()
    tm["game_date"] = pd.to_datetime(tm["game_date"])
    tm["tm_od"] = tm["team_o_resid"] - tm["team_d_resid"]
    con.close()

    cal_e = cal[cal.s.between(2016, max_season_end)].reset_index(drop=True)
    ch = cal_e.iloc[::2].reset_index(drop=True)
    ca = cal_e.iloc[1::2].reset_index(drop=True)
    df = h2_df[
        [
            "game_id",
            "game_id_str",
            "season_end",
            "game_date",
            "is_playoffs",
            "home_team_id",
            "away_team_id",
            "actual_total",
        ]
    ].copy()
    df["altitude"] = ch["altitude"].to_numpy(dtype=np.float64)
    df["neutral"] = ch["neutral"].to_numpy(dtype=np.float64)
    df["b2b_sum"] = (ch["back"] + ca["back"]).to_numpy(dtype=np.float64)
    df["lg_pace_cal"] = ch["lg_pace"].to_numpy(dtype=np.float64)
    df["h_coach"] = ch["coach_id_int"].to_numpy(dtype=np.int64)
    df["a_coach"] = ca["coach_id_int"].to_numpy(dtype=np.int64)

    df = df.merge(
        tg.rename(columns={k: k + "_h" for k in H4_PLAYER_RATE_NAMES}),
        left_on=["game_id_str", "home_team_id"],
        right_on=["game_id", "team_id"],
        how="left",
        suffixes=("", "_d"),
    ).drop(columns=["team_id", "game_id_d"], errors="ignore")
    df = df.merge(
        tg.rename(columns={k: k + "_a" for k in H4_PLAYER_RATE_NAMES}),
        left_on=["game_id_str", "away_team_id"],
        right_on=["game_id", "team_id"],
        how="left",
        suffixes=("", "_d"),
    ).drop(columns=["team_id", "game_id_d"], errors="ignore")
    df = df.merge(
        ap_tot.rename(columns={"pl_od": "pl_od_h"}),
        left_on=["game_id_str", "home_team_id"],
        right_on=["game_id", "team_id"],
        how="left",
        suffixes=("", "_d"),
    ).drop(columns=["team_id", "game_id_d"], errors="ignore")
    df = df.merge(
        ap_tot.rename(columns={"pl_od": "pl_od_a"}),
        left_on=["game_id_str", "away_team_id"],
        right_on=["game_id", "team_id"],
        how="left",
        suffixes=("", "_d"),
    ).drop(columns=["team_id", "game_id_d"], errors="ignore")
    df = df.merge(
        tm[["season_end", "game_date", "team_id", "tm_od"]].rename(columns={"tm_od": "tm_od_h"}),
        left_on=["season_end", "game_date", "home_team_id"],
        right_on=["season_end", "game_date", "team_id"],
        how="left",
    ).drop(columns=["team_id"])
    df = df.merge(
        tm[["season_end", "game_date", "team_id", "tm_od"]].rename(columns={"tm_od": "tm_od_a"}),
        left_on=["season_end", "game_date", "away_team_id"],
        right_on=["season_end", "game_date", "team_id"],
        how="left",
    ).drop(columns=["team_id"])

    if df["pl_od_h"].isna().any() or df["pl_od_a"].isna().any():
        bad = int(df["pl_od_h"].isna().sum() + df["pl_od_a"].isna().sum())
        raise ValueError(f"Missing pl_od on {bad} team-games; silent fill forbidden")
    if df["tm_od_h"].isna().any() or df["tm_od_a"].isna().any():
        bad_tm = int(df["tm_od_h"].isna().sum() + df["tm_od_a"].isna().sum())
        raise ValueError(f"Missing tm_od on {bad_tm} team-games; silent fill forbidden")

    df["pl_od_sum"] = df["pl_od_h"] + df["pl_od_a"]
    df["tm_od_sum"] = df["tm_od_h"] + df["tm_od_a"]
    for nm in H4_PLAYER_RATE_NAMES:
        df[f"{nm}_sum"] = df[f"{nm}_h"] + df[f"{nm}_a"]

    phys_base, x_feats = build_h4_totals_features(
        df,
        box_map,
        cfg=H4_RECURSION,
        max_season_end=max_season_end,
        allow_authorized_2027=allow_authorized_2027,
        allow_missing_coaches=False,
    )
    days = pd.to_datetime(df["game_date"]).map(lambda d: d.toordinal()).to_numpy(dtype=np.int64)
    return fit_h4_totals(
        days=days,
        seasons=df["season_end"].to_numpy(dtype=np.int64),
        is_playoffs=df["is_playoffs"].to_numpy(dtype=bool),
        y_total=df["actual_total"].to_numpy(dtype=np.float64),
        phys_base=phys_base,
        x_feats=x_feats,
        penalties=H4_PENALTIES,
        first_eval_season=2018,
        max_season_end=max_season_end,
        allow_authorized_2027=allow_authorized_2027,
    )


def run_playoff_rapm_ensemble(
    paths: RunnerPaths,
    cal: pd.DataFrame,
    h2_df: pd.DataFrame,
    max_season_end: int = MAX_SEASON_END,
    *,
    allow_authorized_2027: bool = False,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Run strictly causal Playoff 4-season (3-yr lookback) PBP Ridge RAPM diagnostic."""
    n = len(h2_df)
    rapm_m_full = np.full(n, np.nan, dtype=np.float64)
    ens_m_full = h2_df["h2_margin"].to_numpy(dtype=np.float64).copy()
    ens_p_full = h2_df["h2_win_prob"].to_numpy(dtype=np.float64).copy()

    po_mask = h2_df["is_playoffs"].to_numpy(dtype=bool)
    if not po_mask.any():
        return rapm_m_full, ens_m_full, ens_p_full

    po_df = h2_df.loc[po_mask].copy().reset_index(drop=True)
    players = np.load(paths.artifacts_dir / paths.players_filename)
    panels_dir = paths.artifacts_dir / "panels"
    po_seasons = sorted(int(s) for s in po_df["season_end"].unique().tolist())

    rapm_by_s: dict[int, tuple[np.ndarray, np.ndarray]] = {}
    for s_end in po_seasons:
        po_start_d = pd.Timestamp(
            po_df.loc[po_df["season_end"] == s_end, "game_date"].min()
        ).toordinal()
        rapm_by_s[s_end] = fit_pre_playoff_rapm(
            panels_dir,
            players,
            s_end,
            po_start_d,
            cfg=PLAYOFF_RAPM_CONFIG,
            max_season_end=max_season_end,
            allow_authorized_2027=allow_authorized_2027,
        )

    min_p = paths.artifacts_dir / paths.minutes_filename
    rot_p = paths.artifacts_dir / paths.rotation_filename
    con = duckdb.connect()
    m_po = con.execute(
        f"""
        SELECT season_end, game_id AS game_id_str, team_id, player_id, min_t30 AS minutes
        FROM '{min_p}'
        WHERE season_end BETWEEN 2017 AND {max_season_end} AND game_id LIKE '004%'
        UNION ALL
        SELECT season_end, printf('%010d', game_id) AS game_id_str, team_id, player_id, minutes
        FROM '{rot_p}'
        WHERE season_end = 2016 AND printf('%010d', game_id) LIKE '004%'
        """
    ).fetchdf()
    con.close()

    n_p = int(players.size)
    p_loc = np.searchsorted(players, m_po["player_id"].to_numpy(dtype=np.int64))
    valid = (p_loc < n_p) & (
        players[np.minimum(p_loc, n_p - 1)] == m_po["player_id"].to_numpy(dtype=np.int64)
    )
    net_vals = np.full(len(m_po), PLAYOFF_RAPM_CONFIG.unknown_player_net, dtype=np.float64)
    for s_end, (ro, rd) in rapm_by_s.items():
        sm = (m_po["season_end"].to_numpy() == s_end) & valid
        net_vals[sm] = ro[p_loc[sm]] + rd[p_loc[sm]]
    m_po["rnet"] = net_vals
    m_po["w_rnet"] = m_po["minutes"] * m_po["rnet"]
    tg = m_po.groupby(["game_id_str", "team_id"], as_index=False).agg(
        w_sum=("w_rnet", "sum"), m_sum=("minutes", "sum")
    )
    tg["rapm_net"] = 5.0 * tg["w_sum"] / np.maximum(tg["m_sum"], 1.0)

    cal_po = cal[(cal["s"].between(2016, max_season_end)) & (cal["po"] == 1)].reset_index(drop=True)
    ch = cal_po.iloc[::2].reset_index(drop=True)
    ca = cal_po.iloc[1::2].reset_index(drop=True)
    fans = ch["lag_fans"].fillna(18000.0).to_numpy(dtype=np.float64)
    home_eff = (1.0 - ch["neutral"].to_numpy(dtype=np.float64)) * np.where(
        ch["covid"].to_numpy() == 1, 0.57 + 0.43 * np.clip(fans / 18000.0, 0.0, 1.0), 1.0
    )
    rest_diff = (ch["rest"] - ca["rest"]).clip(-3, 3).to_numpy(dtype=np.float64)
    altitude = ch["altitude"].to_numpy(dtype=np.float64)
    q_po = (ch["lg_pace"].to_numpy(dtype=np.float64) - 1.9) / 100.0

    po_m = po_df.merge(
        tg[["game_id_str", "team_id", "rapm_net"]].rename(columns={"rapm_net": "rh"}),
        left_on=["game_id_str", "home_team_id"],
        right_on=["game_id_str", "team_id"],
        how="left",
    ).drop(columns=["team_id"])
    po_m = po_m.merge(
        tg[["game_id_str", "team_id", "rapm_net"]].rename(columns={"rapm_net": "ra"}),
        left_on=["game_id_str", "away_team_id"],
        right_on=["game_id_str", "team_id"],
        how="left",
    ).drop(columns=["team_id"])
    if po_m["rh"].isna().any() or po_m["ra"].isna().any():
        raise ValueError("Missing Playoff RAPM team-game aggregation")
    rapm_diff = q_po * (
        po_m["rh"].to_numpy(dtype=np.float64) - po_m["ra"].to_numpy(dtype=np.float64)
    )

    eval_po = [s for s in po_seasons if s >= 2018]
    rapm_pred, _ = fit_playoff_rapm_head(
        seasons=po_df["season_end"].to_numpy(dtype=np.int64),
        y_margin=po_df["actual_margin"].to_numpy(dtype=np.float64),
        home_eff=home_eff,
        rapm_diff=rapm_diff,
        rest_diff=rest_diff,
        altitude=altitude,
        eval_seasons=eval_po,
        cfg=PLAYOFF_RAPM_CONFIG,
        max_season_end=max_season_end,
        allow_authorized_2027=allow_authorized_2027,
    )
    valid_po = np.isfinite(rapm_pred)
    po_idx = np.flatnonzero(po_mask)
    rapm_m_full[po_idx] = rapm_pred
    if valid_po.any():
        em, ep = combine_playoff_arms(
            po_df["h2_margin"].to_numpy(dtype=np.float64)[valid_po],
            rapm_pred[valid_po],
            po_df["h2_sigma"].to_numpy(dtype=np.float64)[valid_po],
            weights=ENSEMBLE_PO_WEIGHTS,
        )
        ens_m_full[po_idx[valid_po]] = em
        ens_p_full[po_idx[valid_po]] = ep
    return rapm_m_full, ens_m_full, ens_p_full


def run_full_replay(
    paths: RunnerPaths,
    max_season_end: int = MAX_SEASON_END,
    *,
    allow_authorized_2027: bool = False,
    frame_dates: set[str] | None = None,
    max_game_date: str | None = None,
) -> tuple[pd.DataFrame, dict[int, H2SeasonState], dict[str, GameFeatureFrame], dict[str, Any]]:
    """Execute tracked APEX v3 replay (calendar + H2 + H4 + Playoff RAPM + ensembles)."""
    paths.out_dir.mkdir(parents=True, exist_ok=True)
    cal = build_calendar(
        paths.repo_root,
        max_season_end=max_season_end,
        live_refresh_dir=paths.live_refresh_dir,
        allow_authorized_2027=allow_authorized_2027,
        max_game_date=max_game_date,
        shot_clock=paths.shot_clock,
    )
    h2_df, ledger_df, states, frames = run_h2_with_frames(
        paths,
        cal,
        max_season_end=max_season_end,
        allow_authorized_2027=allow_authorized_2027,
        frame_dates=frame_dates,
    )
    h4_pred = run_h4_totals(
        paths,
        cal,
        h2_df,
        max_season_end=max_season_end,
        allow_authorized_2027=allow_authorized_2027,
        max_game_date=max_game_date,
    )
    rapm_po_m, po_ens_m, po_ens_p = run_playoff_rapm_ensemble(
        paths,
        cal,
        h2_df,
        max_season_end=max_season_end,
        allow_authorized_2027=allow_authorized_2027,
    )

    h2_df["h4_total"] = h4_pred
    h2_df["apex_total"] = combine_totals(
        h4_pred, h2_df["h2_total"].to_numpy(dtype=np.float64), weights=TOTALS_WEIGHTS
    )
    h2_df["po_rapm_margin"] = rapm_po_m
    h2_df["apex_po_ens_margin"] = po_ens_m
    h2_df["apex_po_ens_prob"] = po_ens_p

    def _extract_pair(raw_rec: Any) -> tuple[float, float] | None:
        if isinstance(raw_rec, list) and len(raw_rec) >= 2:
            return float(raw_rec[0]), float(raw_rec[1])
        if isinstance(raw_rec, dict) and "margin" in raw_rec:
            p_val = raw_rec.get("probability", raw_rec.get("win_probability", raw_rec.get("prob")))
            if p_val is not None:
                return float(raw_rec["margin"]), float(p_val)
        return None

    j1_path = (
        paths.jalen_v1_json
        if paths.jalen_v1_json is not None
        else (paths.live_refresh_dir / "joint.json" if paths.live_refresh_dir is not None else None)
    )
    if j1_path is not None and j1_path.is_file():
        jd = json.loads(j1_path.read_text(encoding="utf-8"))
        v1_rows = []
        for gid, rec in jd.get("joint_context", {}).items():
            pair = _extract_pair(rec)
            if pair is not None:
                v1_rows.append(
                    {"game_id_str": str(gid).zfill(10), "v1_margin": pair[0], "v1_prob": pair[1]}
                )
        if v1_rows:
            h2_df = h2_df.merge(pd.DataFrame(v1_rows), on="game_id_str", how="left")
            m_ok = h2_df["v1_margin"].notna() & (~h2_df["is_playoffs"])
            h2_df["apex_ens_v1_margin"] = np.nan
            h2_df["apex_ens_v1_prob"] = np.nan
            if m_ok.any():
                em, ep = combine_two_arm_rs(
                    h2_df.loc[m_ok, "h2_margin"].to_numpy(dtype=np.float64),
                    h2_df.loc[m_ok, "v1_margin"].to_numpy(dtype=np.float64),
                    h2_df.loc[m_ok, "v1_prob"].to_numpy(dtype=np.float64),
                    weights=ENSEMBLE_RS_WEIGHTS,
                )
                h2_df.loc[m_ok, "apex_ens_v1_margin"] = em
                h2_df.loc[m_ok, "apex_ens_v1_prob"] = ep

    if paths.jalen_v2_json is not None and paths.jalen_v2_json.is_file():
        v2d = json.loads(paths.jalen_v2_json.read_text(encoding="utf-8"))
        v2_rows = []
        src_v2 = v2d.get("v2", v2d) if isinstance(v2d, dict) else {}
        for gid, rec in src_v2.items():
            sub = rec.get("v2") if isinstance(rec, dict) and "v2" in rec else rec
            pair = _extract_pair(sub)
            if pair is not None:
                v2_rows.append(
                    {"game_id_str": str(gid).zfill(10), "v2_margin": pair[0], "v2_prob": pair[1]}
                )
        if v2_rows:
            h2_df = h2_df.merge(pd.DataFrame(v2_rows), on="game_id_str", how="left")
            m_ok = h2_df["v2_margin"].notna() & (~h2_df["is_playoffs"])
            h2_df["apex_ens_v2_margin"] = np.nan
            h2_df["apex_ens_v2_prob"] = np.nan
            if m_ok.any():
                em, ep = combine_two_arm_rs(
                    h2_df.loc[m_ok, "h2_margin"].to_numpy(dtype=np.float64),
                    h2_df.loc[m_ok, "v2_margin"].to_numpy(dtype=np.float64),
                    h2_df.loc[m_ok, "v2_prob"].to_numpy(dtype=np.float64),
                    weights=ENSEMBLE_RS_WEIGHTS,
                )
                h2_df.loc[m_ok, "apex_ens_v2_margin"] = em
                h2_df.loc[m_ok, "apex_ens_v2_prob"] = ep

    err_m, err_t = verify_ledger_closure(h2_df, ledger_df)
    f_out = paths.out_dir / f"apex_v3_forecasts_{max_season_end}.parquet"
    l_out = paths.out_dir / f"apex_v3_ledger_{max_season_end}.parquet"
    c_out = paths.out_dir / f"apex_v3_calendar_{max_season_end}.parquet"
    h2_df.to_parquet(f_out, index=False)
    ledger_df.to_parquet(l_out, index=False)
    cal.to_parquet(c_out, index=False)

    cal16 = cal[cal["s"] >= 2016]
    obs_coach_frac = float(cal16["coach_observed"].mean())
    ffill_coach_frac = float((cal16["coach_id_int"] > 0).mean())
    carried_rows = int(((~cal16["coach_observed"]) & (cal16["coach_id_int"] > 0)).sum())
    standin_games = int(h2_df["is_standin"].sum())

    manifest: dict[str, Any] = {
        "version": APEX_VERSION,
        "max_season_end": max_season_end,
        "max_game_date": max_game_date,
        "games": int(len(h2_df)),
        "completed_games": int((~h2_df["is_standin"]).sum()),
        "standin_unplayed_games": standin_games,
        "coaches_observed_frac_2016_plus": obs_coach_frac,
        "coaches_after_ffill_frac_2016_plus": ffill_coach_frac,
        "coaches_carried_forward_team_games": carried_rows,
        "h4_env_halflife_games": H4_RECURSION.env_halflife_games,
        "playoff_rapm_lambda": PLAYOFF_RAPM_CONFIG.ridge_lambda,
        "playoff_rapm_blend": list(ENSEMBLE_PO_WEIGHTS),
        "ledger_max_err_margin": err_m,
        "ledger_max_err_total": err_t,
        "sha256": {
            f_out.name: _sha256_file(f_out),
            l_out.name: _sha256_file(l_out),
            c_out.name: _sha256_file(c_out),
        },
    }
    (paths.out_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return h2_df, states, frames, manifest


REQUIRED_SEAL_NUMERIC_FIELDS: tuple[str, ...] = (
    "h2_margin",
    "h2_win_prob",
    "h2_total",
    "apex_total",
    "jalen_v1_margin",
    "jalen_v1_prob",
    "apex_ens_v1_margin",
    "apex_ens_v1_prob",
)


def seal_daily_slate(
    day_str: str,
    slate_rows: list[dict[str, Any]],
    out_dir: Path,
    *,
    now_utc: datetime | None = None,
    game_ids: set[str] | None = None,
    max_lead_minutes: float | None = None,
    skip_tipped: bool = False,
    sign_rfc3161: bool = False,
    witness: Callable[..., Any] = rfc3161_receipts.timestamp_with_fallback,
) -> tuple[Path, dict[str, Any]]:
    """Atomically seal strictly pre-tip T-30 forecasts for ``day_str`` with optional RFC 3161.

    Supports both full-slate and per-game / T-30 wave sealing so late tips can be sealed at
    their own T-30 window even after early tips on the same date have started:
      - ``game_ids`` restricts candidates to specific games.
      - ``max_lead_minutes`` (e.g., ``60.0``) seals only untipped games with
        ``0 < (tip - now) <= max_lead_minutes`` and records ``already_tipped`` / ``too_early``
        games in ``skipped``.
      - ``skip_tipped=True`` skips already-tipped games instead of failing the whole slate
        (still refusing if zero eligible games remain).
      - Every sealed game must carry finite values for all ``REQUIRED_SEAL_NUMERIC_FIELDS``
        (``h2_*``, ``apex_total``, ``jalen_v1_*``, and ``apex_ens_v1_*``).
      - When ``sign_rfc3161=True``, signs inside a temporary directory and asserts
        ``signed_at < earliest_sealed_tip`` BEFORE moving ``.json``, ``.tsq``, and ``.tsr`` into
        ``out_dir``, so a late or failed signature never leaves an unsigned file behind.
    """
    now = datetime.now(UTC) if now_utc is None else now_utc
    if now.tzinfo is None:
        raise ValueError("now_utc must be timezone-aware")
    if max_lead_minutes is not None and max_lead_minutes <= 0.0:
        raise ValueError(f"max_lead_minutes must be > 0, got {max_lead_minutes}")
    if not slate_rows:
        raise ValueError(f"No games to seal for {day_str}")

    candidates = slate_rows
    if game_ids is not None:
        wanted = {str(g).zfill(10) for g in game_ids}
        candidates = [r for r in slate_rows if str(r["game_id"]).zfill(10) in wanted]
        missing_gids = sorted(wanted - {str(r["game_id"]).zfill(10) for r in candidates})
        if missing_gids:
            raise ValueError(f"Requested game_ids not found on {day_str}: {missing_gids}")

    allow_skip_tipped = skip_tipped or (max_lead_minutes is not None)
    max_lead = timedelta(minutes=max_lead_minutes) if max_lead_minutes is not None else None
    sealed_rows: list[dict[str, Any]] = []
    tips: list[datetime] = []
    skipped: dict[str, str] = {}

    for row in sorted(candidates, key=lambda r: str(r["game_id"])):
        gid = str(row["game_id"]).zfill(10)
        tip = datetime.fromisoformat(str(row["tip_utc"]))
        if tip.tzinfo is None:
            raise ValueError(f"Game {gid} tip_utc lacks timezone")
        lead = tip - now
        if lead <= timedelta(0):
            if allow_skip_tipped:
                skipped[gid] = "already_tipped"
                continue
            raise ValueError(
                f"Refusing to seal game {gid} after tip "
                f"(now={now.isoformat()} >= tip={tip.isoformat()})"
            )
        if max_lead is not None and lead > max_lead:
            skipped[gid] = "too_early"
            continue
        for field in REQUIRED_SEAL_NUMERIC_FIELDS:
            val = row.get(field)
            if val is None or not np.isfinite(float(val)):
                raise ValueError(
                    f"Refusing to seal game {gid}: missing or non-finite required field {field!r}"
                )
        sealed_rows.append(dict(row, game_id=gid))
        tips.append(tip)

    if not sealed_rows:
        raise ValueError(f"No eligible pre-tip games to seal for {day_str} (skipped={skipped})")

    day_dir = out_dir / day_str
    day_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": APEX_VERSION,
        "clock": "T-30_pregame",
        "game_date": day_str,
        "sealed_at_utc": now.isoformat(),
        "max_lead_minutes": max_lead_minutes,
        "games": sealed_rows,
        "skipped": skipped,
    }
    raw = (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8")
    digest = hashlib.sha256(raw).hexdigest()
    filename = f"t30-slate-{digest[:12]}.json"
    path = day_dir / filename

    meta: dict[str, Any] = {
        "path": str(path),
        "sha256": digest,
        "games": len(sealed_rows),
        "sealed_game_ids": [str(r["game_id"]) for r in sealed_rows],
        "skipped": skipped,
        "signed": False,
    }
    with tempfile.TemporaryDirectory(prefix=".apex-slate-sign-", dir=day_dir) as name:
        tmp_dir = Path(name)
        tmp_json = tmp_dir / filename
        tmp_json.write_bytes(raw)
        if sign_rfc3161:
            earliest_tip = min(tips)
            at, authority, _ = witness(tmp_dir, tmp_json)
            if at >= earliest_tip:
                raise ValueError(
                    f"RFC 3161 signature after earliest tip: "
                    f"{at.isoformat()} >= {earliest_tip.isoformat()}"
                )
            os.replace(tmp_json, path)
            for sfx in (".tsq", ".tsr"):
                os.replace(tmp_dir / f"{path.stem}{sfx}", path.with_suffix(sfx))
            meta["signed"] = True
            meta["tsa_authority"] = authority
            meta["signed_at_utc"] = at.isoformat()
        else:
            os.replace(tmp_json, path)
    return path, meta


def rescore_live_lineups_file(
    lineups_path: Path,
    frames: Mapping[str, GameFeatureFrame],
    state: H2SeasonState,
    fives_model: Fives,
    out_dir: Path,
    *,
    now_utc: datetime | None = None,
    player_lookup: Mapping[int, Mapping[str, float]] | None = None,
    jalen_t0_by_game: Mapping[str, tuple[float, float]] | None = None,
    sign_rfc3161: bool = False,
) -> tuple[list[TipoffReceipt], dict[str, str]]:
    """Live T-0 re-scorer reading ``tipoff_job.py``'s ``<day>.json`` with strict freshness checks.

    Enforces ``enforce_live_freshness=True`` (``now < tip_utc`` and ``0 <= now - observed <= FRESH``)
    and skips any game that is already started, too early, or lacks five confirmed starters.
    """
    now = datetime.now(UTC) if now_utc is None else now_utc
    if now.tzinfo is None:
        raise ValueError("now_utc must be timezone-aware")
    lineups = live_tipoff.Lineups.read(lineups_path)
    slate = [
        {
            "game_id": fr.game_id,
            "home": str(fr.home_team_id),
            "away": str(fr.away_team_id),
            "tip": fr.tip_utc.isoformat(),
        }
        for fr in frames.values()
    ]
    take, skipped = live_tipoff.usable(slate, lineups, now)
    skipped_out = dict(skipped)
    receipts: list[TipoffReceipt] = []
    for gid in sorted(take):
        frame = frames[gid]
        j_pair = jalen_t0_by_game.get(gid) if jalen_t0_by_game is not None else None
        try:
            rec = rescore_game_tipoff(
                frame=frame,
                state=state,
                fives_model=fives_model,
                confirmed_fives_raw=lineups.games[gid],
                inactive_raw=lineups.inactive.get(gid),
                observed_utc=lineups.observed,
                lineup_source=lineups.source,
                lineup_sha256=lineups.sha256,
                now_utc=now,
                enforce_live_freshness=True,
                player_lookup=player_lookup,
                jalen_v1_t0_margin=j_pair[0] if j_pair is not None else None,
                jalen_v1_t0_prob=j_pair[1] if j_pair is not None else None,
            )
            write_tipoff_receipt(rec, out_dir, sign_rfc3161=sign_rfc3161)
        except ValueError as err:
            skipped_out[gid] = f"invalid: {err}"
            continue
        receipts.append(rec)
    return receipts, skipped_out


def rescore_from_live_tipoff_dir(
    tipoff_day_dir: Path,
    frames: Mapping[str, GameFeatureFrame],
    state: H2SeasonState,
    fives_model: Fives,
    out_dir: Path,
    *,
    now_utc: datetime | None = None,
    enforce_live_freshness: bool = False,
    player_lookup: Mapping[int, Mapping[str, float]] | None = None,
    sign_rfc3161: bool = False,
) -> list[TipoffReceipt]:
    """Re-score confirmed-lineup receipts in a ``bil-live-865/tipoff/<day>/`` directory."""
    latest_by_game: dict[str, tuple[datetime, dict[str, Any]]] = {}
    for p in sorted(tipoff_day_dir.glob("*.json")):
        rec = json.loads(p.read_text(encoding="utf-8"))
        gid = str(rec["game_id"]).zfill(10)
        obs = datetime.fromisoformat(str(rec["lineups"]["observed_utc"]))
        tip = datetime.fromisoformat(str(rec["tip_utc"]))
        if obs >= tip:
            continue
        if gid not in latest_by_game or obs > latest_by_game[gid][0]:
            latest_by_game[gid] = (obs, rec)

    receipts: list[TipoffReceipt] = []
    for gid, (obs, rec) in sorted(latest_by_game.items()):
        if gid not in frames:
            continue
        base_frame = frames[gid]
        tip = datetime.fromisoformat(str(rec["tip_utc"]))
        frame = GameFeatureFrame(
            game_id=base_frame.game_id,
            season_end=base_frame.season_end,
            game_date=base_frame.game_date,
            tip_utc=tip,
            home_team_id=base_frame.home_team_id,
            away_team_id=base_frame.away_team_id,
            is_playoffs=base_frame.is_playoffs,
            q_tempo=base_frame.q_tempo,
            ctx_margin_base=base_frame.ctx_margin_base,
            ctx_total_base=base_frame.ctx_total_base,
            players_df=base_frame.players_df,
        )
        v1_t0 = rec.get("tipoff", {})
        v1_m = float(v1_t0["margin"]) if isinstance(v1_t0, dict) and "margin" in v1_t0 else None
        v1_p_raw = v1_t0.get("probability", v1_t0.get("prob")) if isinstance(v1_t0, dict) else None
        v1_p = float(v1_p_raw) if v1_p_raw is not None else None
        receipt = rescore_game_tipoff(
            frame=frame,
            state=state,
            fives_model=fives_model,
            confirmed_fives_raw=rec["fives"],
            inactive_raw=rec.get("inactive"),
            observed_utc=obs,
            lineup_source=str(rec["lineups"]["source"]),
            lineup_sha256=str(rec["lineups"]["sha256"]),
            now_utc=now_utc,
            enforce_live_freshness=enforce_live_freshness,
            player_lookup=player_lookup,
            jalen_v1_t0_margin=v1_m,
            jalen_v1_t0_prob=v1_p,
        )
        write_tipoff_receipt(receipt, out_dir, sign_rfc3161=sign_rfc3161)
        receipts.append(receipt)
    return receipts
