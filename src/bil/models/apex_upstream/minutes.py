"""T-30 availability and minutes (stage 4.1a), via season-wise walk-forward fitting.

Use the team's schedule to emit predictions even for unplayed games. Absorb
box scores only after emitting all features for a day. Official reports are
eligible up to 30 minutes before tip, with both publication and capture
times enforced for capture-bound availability snapshots.
"""

from __future__ import annotations

import json
import math
import re
import time
import unicodedata
from collections import defaultdict
from datetime import datetime, timedelta

import duckdb
import lightgbm as lgb
import numpy as np
import pandas as pd  # type: ignore[import-untyped]

from bil.data.availability_report import load_snapshot
from bil.data.injury_ledger import reason_severity
from bil.evaluation.m12_live_season import load as load_live
from bil.models.apex.config import AUTHORIZED_LIVE_SEASON_END
from bil.models.apex.runner import read_live_slate
from bil.models.sub13_minutes import allocate

from .config import BuildConfig

MAX_SEASON_END = AUTHORIZED_LIVE_SEASON_END
MIN_SEASON_END = 2015


def _norm_key(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("ascii")
    s = re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()
    return s


def pos_group(pos: str | None, height_in: float | None) -> int:
    p = (pos or "").upper().strip()
    if p in ("C", "C-F", "F-C"):
        return 2
    if p in ("G", "PG", "SG"):
        return 0
    if p in ("F", "G-F", "F-G", "SF", "PF"):
        if height_in is not None and height_in >= 82.0:
            return 2
        return 1
    if height_in is not None:
        if height_in <= 76.5:
            return 0
        if height_in >= 81.5:
            return 2
    return 1


def load_2026_27_live_injuries(
    cfg: BuildConfig, con: duckdb.DuckDBPyConnection, games_27: pd.DataFrame
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Load strictly pre-tip (<= tip - 30 min) 2026-27 official injury PDFs from full-v6 + availability-55."""
    # Build team_name -> team_id and printed_name / full_name -> player_id crosswalks
    tmap_rows = con.execute(
        f"SELECT DISTINCT team_name, CAST(team_id AS BIGINT) FROM '{cfg.root}/data/processed/injury-ledger-669/full-v6/submissions.parquet' WHERE team_id IS NOT NULL"
    ).fetchall()
    team_name_map = {_norm_key(str(n)): int(tid) for n, tid in tmap_rows}

    # Player name crosswalk: full-v6 printed_name + player_index + stats-mirror box player names
    name_to_pids: dict[str, set[int]] = defaultdict(set)
    for pn, pid in con.execute(
        f"SELECT DISTINCT printed_name, CAST(player_id AS BIGINT) FROM '{cfg.root}/data/processed/injury-ledger-669/full-v6/players.parquet' WHERE player_id IS NOT NULL AND printed_name IS NOT NULL"
    ).fetchall():
        name_to_pids[_norm_key(str(pn))].add(int(pid))
    for fn, ln, pid in con.execute(
        f"SELECT first_name, last_name, CAST(player_id AS BIGINT) FROM '{cfg.root}/data/processed/nba-enrich-v2/player_index.parquet' WHERE player_id IS NOT NULL"
    ).fetchall():
        f_s, l_s = str(fn or "").strip(), str(ln or "").strip()
        if f_s and l_s:
            name_to_pids[_norm_key(f"{l_s}, {f_s}")].add(int(pid))
            name_to_pids[_norm_key(f"{f_s} {l_s}")].add(int(pid))
    for pl, pid in con.execute(
        f"SELECT DISTINCT player, CAST(player_id AS BIGINT) FROM '{cfg.root}/data/raw/stats-mirror-936-v2/box.parquet' WHERE season_end BETWEEN 2025 AND 2026 AND player_id IS NOT NULL AND player IS NOT NULL"
    ).fetchall():
        pl_s = str(pl).strip()
        name_to_pids[_norm_key(pl_s)].add(int(pid))
        parts = pl_s.split()
        if len(parts) >= 2:
            name_to_pids[_norm_key(f"{' '.join(parts[1:])}, {parts[0]}")].add(int(pid))
    pre_box_27 = cfg.root / "data/processed/preseason-nba-stats-938-v2/box.parquet"
    if pre_box_27.exists():
        for pl, pid in con.execute(
            f"SELECT DISTINCT player, CAST(player_id AS BIGINT) FROM '{pre_box_27}' WHERE season_end = 2027 AND player_id IS NOT NULL AND player IS NOT NULL"
        ).fetchall():
            pl_s = str(pl).strip()
            name_to_pids[_norm_key(pl_s)].add(int(pid))
            parts = pl_s.split()
            if len(parts) >= 2:
                name_to_pids[_norm_key(f"{' '.join(parts[1:])}, {parts[0]}")].add(int(pid))

    # Disambiguate rare duplicate names using team roster from 2025-27 logs
    team_players: dict[tuple[int, int], str] = {}
    for tid, pid, first_date in con.execute(
        f"""
        SELECT tid, pid, min(d)::VARCHAR FROM (
          SELECT team_id::BIGINT tid, player_id::BIGINT pid, DATE '2025-10-01' d
          FROM '{cfg.root}/data/raw/stats-mirror-936-v2/box.parquet'
          WHERE season_end = 2026 AND player_id IS NOT NULL
          UNION ALL
          SELECT team_id::BIGINT, player_id::BIGINT, game_date::DATE
          FROM live_boxes
        ) GROUP BY tid, pid
        """
    ).fetchall():
        team_players[int(tid), int(pid)] = first_date

    def _resolve_pid(printed: str, tid: int, game_date: str) -> int | None:
        raw_k = _norm_key(printed)
        cands = set(name_to_pids.get(raw_k, set()))
        if not cands and "," in printed:
            p_last, p_first = [x.strip() for x in printed.split(",", 1)]
            cands = set(name_to_pids.get(_norm_key(f"{p_first} {p_last}"), set()))
        if not cands:
            # Strip Jr./III/II suffixes
            stripped = re.sub(r"\b(jr|sr|ii|iii|iv)\b", "", raw_k).strip()
            cands = set(name_to_pids.get(re.sub(r"\s+", " ", stripped), set()))
        if len(cands) == 1:
            return next(iter(cands))
        if len(cands) > 1:
            on_tm = {p for p in cands if team_players.get((tid, p), "9999") < game_date}
            if len(on_tm) == 1:
                return next(iter(on_tm))
        return None

    # 1. full-v6 (Oct 20 .. Nov 28, 2026): strictly publication_utc <= tip - 30 min
    con.register("g27_v", games_27[["game_id", "tip_utc"]])
    sub_v6 = con.execute(
        f"""
        SELECT s.game_id, CAST(s.team_id AS BIGINT) AS team_id,
               CAST(s.publication_utc AS TIMESTAMPTZ) AS published_at
        FROM '{cfg.root}/data/processed/injury-ledger-669/full-v6/submissions.parquet' s
        JOIN g27_v g USING (game_id)
        WHERE s.game_date >= '2026-10-01'
          AND g.tip_utc IS NOT NULL
          AND CAST(s.publication_utc AS TIMESTAMPTZ) <= g.tip_utc - INTERVAL '30 minutes'
          AND LOWER(COALESCE(s.status, '')) IN ('reported', 'no_injuries')
        """
    ).fetchdf()
    pl_v6 = con.execute(
        f"""
        SELECT p.game_id, CAST(p.team_id AS BIGINT) AS team_id,
               CAST(p.publication_utc AS TIMESTAMPTZ) AS published_at,
               CAST(p.player_id AS BIGINT) AS player_id,
               LOWER(COALESCE(p.status, '')) AS status,
               LOWER(COALESCE(p.severity, 'unknown')) AS severity,
               COALESCE(p.reason, '') AS reason
        FROM '{cfg.root}/data/processed/injury-ledger-669/full-v6/players.parquet' p
        JOIN g27_v g USING (game_id)
        WHERE p.game_date >= '2026-10-01'
          AND g.tip_utc IS NOT NULL
          AND CAST(p.publication_utc AS TIMESTAMPTZ) <= g.tip_utc - INTERVAL '30 minutes'
          AND p.player_id IS NOT NULL
        """
    ).fetchdf()

    # Track best (latest <= tip - 30 min) submission per (game_id, team_id) across BOTH full-v6 and availability-55!
    best_pub: dict[tuple[str, int], datetime] = {}
    best_players: dict[tuple[str, int], list[tuple[int, str, str, str]]] = {}

    # Seed from full-v6
    for r in sub_v6.itertuples(index=False):
        key = (str(r.game_id), int(r.team_id))
        pub = r.published_at.to_pydatetime()
        if key not in best_pub or pub > best_pub[key]:
            best_pub[key] = pub
            best_players[key] = []
    pl_v6_grp: dict[tuple[str, int, datetime], list[tuple[int, str, str, str]]] = defaultdict(list)
    for r in pl_v6.itertuples(index=False):
        pl_v6_grp[(str(r.game_id), int(r.team_id), r.published_at.to_pydatetime())].append(
            (int(r.player_id), str(r.status), str(r.severity), str(r.reason))
        )
    for key, pub in best_pub.items():
        best_players[key] = pl_v6_grp.get((key[0], key[1], pub), [])

    # 2. availability-55/snapshots
    g27_tip: dict[str, datetime] = {
        str(r.game_id): r.tip_utc.to_pydatetime()
        for r in games_27.itertuples(index=False)
        if pd.notna(r.tip_utc)
    }
    snap_dirs = sorted(p.parent for p in cfg.snapshots.glob("*/*/matchups.json"))
    parsed_slots = 0
    matched_p, unmatched_p = 0, 0
    if not snap_dirs:
        raise ValueError(f"No availability-55 reports in {cfg.snapshots}")
    for sdir in snap_dirs:
        m_list = json.loads((sdir / "matchups.json").read_text())
        if not any(str(item.get("game_id")) in g27_tip for item in m_list):
            continue
        rep = load_snapshot(sdir)
        parsed_slots += 1
        pub = rep.published_at
        if pub is None:
            continue
        # Map (game_date_str, matchup) -> (game_id, tip_dt)
        m_idx: dict[tuple[str, str], tuple[str, datetime]] = {}
        for item in m_list:
            gid = str(item.get("game_id") or "")
            if gid not in g27_tip:
                continue
            tip_dt = g27_tip[gid]
            if item.get("scheduled_tip_at"):
                sched_dt = datetime.fromisoformat(str(item["scheduled_tip_at"]))
                tip_dt = min(tip_dt, sched_dt)
            m_idx[(str(item.get("game_date", "")), str(item.get("matchup", "")))] = (gid, tip_dt)

        for sub in rep.submissions:
            if sub.status not in ("reported", "no_injuries"):
                continue
            gd_s = sub.game_date.isoformat()
            hit = m_idx.get((gd_s, str(sub.matchup)))
            if hit is None:
                continue
            gid, tip_dt = hit
            if max(pub, rep.available_at) > tip_dt - timedelta(minutes=30):
                continue
            tid = team_name_map.get(_norm_key(str(sub.team)))
            if tid is None:
                continue
            key = (gid, tid)
            if key in best_pub and pub <= best_pub[key]:
                continue
            best_pub[key] = pub
            plist: list[tuple[int, str, str, str]] = []
            for pl in sub.players:
                pid = _resolve_pid(pl.name, tid, gd_s)
                if pid is None:
                    unmatched_p += 1
                    continue
                matched_p += 1
                sev = str(reason_severity(pl.reason or "") or "unknown").lower()
                plist.append((pid, str(pl.status or "").lower(), sev, str(pl.reason or "")))
            best_players[key] = plist

    rep_rows = [{"game_id": g, "team_id": t} for g, t in best_pub]
    inj_rows = [
        {"game_id": g, "team_id": t, "player_id": pid, "status": st, "severity": sev, "reason": rsn}
        for (g, t), plist in best_players.items()
        for (pid, st, sev, rsn) in plist
    ]
    print(
        f"Loaded 2026-27 T-30 official injuries: {len(best_pub)}/{2 * len(games_27)} team-games across "
        f"{len({g for g, _ in best_pub})}/{len(games_27)} games (slots={parsed_slots}, "
        f"snap players matched={matched_p}, unmatched={unmatched_p})",
        flush=True,
    )
    return pd.DataFrame(inj_rows), pd.DataFrame(rep_rows)


def _regular_and_playoff_games(cfg: BuildConfig, con: duckdb.DuckDBPyConnection) -> pd.DataFrame:
    """Rescheduled games can retain an obsolete ESPN tip. Require the played ET date
    for historical injury cutoffs, leaving the tip unknown if neither source matches.
    """
    # 1. Canonical RS + PO schedule from v4 and live game context
    #    merged with stats-mirror-936-v3/schedule.parquet & ESPN tip_utc, PLUS preseason from stats-mirror + preseason-v2!
    gc_path = cfg.context
    espn_query = " UNION ALL ".join(
        f"SELECT cw.nba_game_id, e.start_date FROM read_parquet('{cfg.root}/data/raw/m12-sdv/crosswalk/nba_schedule_crosswalk_{y}.parquet') cw "
        f"JOIN read_parquet('{cfg.root}/data/raw/m12-sdv/espn/nba_schedule_{y}.parquet') e ON CAST(cw.espn_game_id AS BIGINT) = CAST(e.game_id AS BIGINT)"
        for y in range(2015, MAX_SEASON_END + 1)
        if (cfg.root / f"data/raw/m12-sdv/crosswalk/nba_schedule_crosswalk_{y}.parquet").exists()
    )
    return con.execute(
        f"""
        WITH gc AS (
            SELECT lpad(game_id::VARCHAR, 10, '0') AS game_id,
                   (season + 1)::INT AS season_end,
                   MIN(CAST(game_date AS DATE)) AS game_date,
                   MAX(CASE WHEN designated_home THEN CAST(team_id AS BIGINT) END) AS home_team_id,
                   MAX(CASE WHEN NOT designated_home THEN CAST(team_id AS BIGINT) END) AS away_team_id
            FROM read_parquet('{gc_path}')
            WHERE season BETWEEN {MIN_SEASON_END - 1} AND {MAX_SEASON_END - 1}
              AND (lpad(game_id::VARCHAR, 10, '0') LIKE '002%' OR lpad(game_id::VARCHAR, 10, '0') LIKE '004%')
            GROUP BY 1, 2
        ),
        s AS (
            SELECT game_id, MIN(CAST(tip_utc AS TIMESTAMPTZ)) AS tip_utc
            FROM read_parquet('{cfg.root}/data/raw/stats-mirror-936-v3/schedule.parquet')
            WHERE season_end BETWEEN {MIN_SEASON_END} AND {MAX_SEASON_END}
            GROUP BY game_id
        ),
        espn_tips AS (
            SELECT nba_game_id AS game_id, MIN(CAST(start_date AS TIMESTAMPTZ)) AS espn_tip
            FROM (
                {espn_query}
            )
            GROUP BY nba_game_id
        )
        SELECT gc.game_id, gc.season_end, gc.game_date, gc.home_team_id, gc.away_team_id,
               CASE
                   WHEN gc.season_end > 2026 THEN COALESCE(e.espn_tip, s.tip_utc)
                   WHEN (e.espn_tip AT TIME ZONE 'America/New_York')::DATE = gc.game_date
                       THEN e.espn_tip
                   WHEN (s.tip_utc AT TIME ZONE 'America/New_York')::DATE = gc.game_date
                       THEN s.tip_utc
               END AS tip_utc,
               CASE WHEN gc.game_id LIKE '004%' THEN 'playoffs' ELSE 'regular' END AS seg
        FROM gc
        LEFT JOIN s USING (game_id)
        LEFT JOIN espn_tips e USING (game_id)
        WHERE gc.home_team_id IS NOT NULL AND gc.away_team_id IS NOT NULL
        """
    ).fetchdf()


def _load_players_with_draft(con: duckdb.DuckDBPyConnection, cfg: BuildConfig) -> pd.DataFrame:
    """Load player bio from nba-enrich-v2 (+ newcomers players.parquet), coalescing draft picks
    from player_index.parquet and newcomers/draft.parquet (overall_pick) when configured.
    """
    pidx = con.execute(
        f"""
        SELECT player_id, position, height_in
        FROM {cfg.with_newcomers("player_index.parquet", "players.parquet", "player_id, position, height_in")}
        """
    ).fetchdf()
    draft_parts = [
        f"SELECT CAST(player_id AS BIGINT) AS player_id, TRY_CAST(draft_number AS DOUBLE) AS draft_number "
        f"FROM read_parquet('{cfg.root}/data/processed/nba-enrich-v2/player_index.parquet') "
        f"WHERE player_id IS NOT NULL AND TRY_CAST(draft_number AS DOUBLE) > 0"
    ]
    if cfg.newcomers is not None and (cfg.newcomers / "draft.parquet").exists():
        draft_parts.append(
            f"SELECT CAST(player_id AS BIGINT) AS player_id, TRY_CAST(overall_pick AS DOUBLE) AS draft_number "
            f"FROM read_parquet('{cfg.newcomers / 'draft.parquet'}') "
            f"WHERE player_id IS NOT NULL AND TRY_CAST(overall_pick AS DOUBLE) > 0"
        )
    draft_df = con.execute(
        f"SELECT player_id, MIN(draft_number) AS draft_number FROM ({' UNION ALL '.join(draft_parts)}) GROUP BY 1"
    ).fetchdf()
    return pidx.merge(draft_df, on="player_id", how="left")


def load_all_inputs(cfg: BuildConfig) -> dict[str, pd.DataFrame]:
    con = duckdb.connect()
    live_log = cfg.refresh / "season/data/raw/2026-27/issue-861-v3r4/player_game_logs.parquet"
    con.execute(
        """CREATE TEMP TABLE live_boxes AS
        SELECT * FROM read_parquet(?)
        WHERE player_id IS NOT NULL AND game_date::DATE <= ?
          AND lpad(game_id::VARCHAR, 10, '0') NOT IN (SELECT unnest(?::VARCHAR[]))""",
        [str(live_log), cfg.day, sorted(cfg.standins)],
    )

    games_rs_po = _regular_and_playoff_games(cfg, con)

    # Preseason games from stats-mirror-936-v3 (2015..2026) + preseason-nba-stats-938-v2 (2020 Oct + 2027 Oct!)
    pre_m = con.execute(
        f"""
        SELECT game_id, season_end, CAST(game_date AS DATE) AS game_date,
               CAST(home_team_id AS BIGINT) AS home_team_id,
               CAST(away_team_id AS BIGINT) AS away_team_id,
               CAST(NULL AS TIMESTAMPTZ) AS tip_utc,
               'preseason' AS seg
        FROM read_parquet('{cfg.root}/data/raw/stats-mirror-936-v3/game.parquet')
        WHERE season_end BETWEEN {MIN_SEASON_END} AND {MAX_SEASON_END}
          AND game_id LIKE '001%' AND home_team_id IS NOT NULL AND away_team_id IS NOT NULL
        """
    ).fetchdf()
    pre_v2 = con.execute(
        f"""
        SELECT g.game_id, b.season_end, CAST(g.game_date AS DATE) AS game_date,
               MAX(CASE WHEN b.side = 'home' THEN CAST(b.team_id AS BIGINT) END) AS home_team_id,
               MAX(CASE WHEN b.side = 'away' THEN CAST(b.team_id AS BIGINT) END) AS away_team_id,
               CAST(NULL AS TIMESTAMPTZ) AS tip_utc,
               'preseason' AS seg
        FROM read_parquet('{cfg.root}/data/processed/preseason-nba-stats-938-v2/game.parquet') g
        JOIN read_parquet('{cfg.root}/data/processed/preseason-nba-stats-938-v2/box.parquet') b USING (game_id)
        WHERE b.season_end IN (2020, 2027) AND g.game_id LIKE '001%'
        GROUP BY g.game_id, b.season_end, g.game_date
        """
    ).fetchdf()
    # Keep only Oct preseason warmups (exclude July 2020 Orlando scrimmages)
    pre_v2 = pre_v2[pd.to_datetime(pre_v2["game_date"]).dt.month == 10]
    games = pd.concat([games_rs_po, pre_m, pre_v2], ignore_index=True).drop_duplicates("game_id")
    games = games.dropna(subset=["home_team_id", "away_team_id"])
    games["home_team_id"] = games["home_team_id"].astype(np.int64)
    games["away_team_id"] = games["away_team_id"].astype(np.int64)
    games["game_date"] = pd.to_datetime(games["game_date"])
    games = games.loc[games["game_date"] <= pd.Timestamp(cfg.day)].copy()
    # Refresh tips supersede the static preseason schedule for rescheduled games.
    _, tips = read_live_slate(cfg.refresh)
    live = games["game_id"].isin(cfg.standins)
    games.loc[live, "tip_utc"] = pd.to_datetime(games.loc[live, "game_id"].map(tips), utc=True)
    if games.loc[live, "tip_utc"].isna().any():
        raise ValueError("Missing tip for a stand-in game")
    games = games.sort_values(["game_date", "game_id"]).reset_index(drop=True)

    # 2. Box minutes: stats-mirror (2015..2026) + preseason-v2 (2020 & 2027) + live 2026-27 player_game_logs
    box = con.execute(
        f"""
        WITH b1 AS (
            SELECT game_id, season_end, CAST(team_id AS BIGINT) AS team_id,
                   CAST(player_id AS BIGINT) AS player_id,
                   played_ms / 60000.0 AS minutes
            FROM read_parquet('{cfg.root}/data/raw/stats-mirror-936-v2/box.parquet')
            WHERE season_end BETWEEN {MIN_SEASON_END} AND 2026
              AND (game_id LIKE '001%' OR game_id LIKE '002%' OR game_id LIKE '004%')
              AND played_ms > 0 AND player_id IS NOT NULL
        ),
        b2 AS (
            SELECT game_id, season_end, CAST(team_id AS BIGINT) AS team_id,
                   CAST(player_id AS BIGINT) AS player_id,
                   played_ms / 60000.0 AS minutes
            FROM read_parquet('{cfg.root}/data/processed/preseason-nba-stats-938-v2/box.parquet')
            WHERE season_end IN (2020, 2027) AND game_id LIKE '001%'
              AND played_ms > 0 AND player_id IS NOT NULL
        ),
        b3 AS (
            SELECT lpad(game_id::VARCHAR, 10, '0') AS game_id, 2027 AS season_end,
                   CAST(team_id AS BIGINT) AS team_id, CAST(player_id AS BIGINT) AS player_id,
                   CAST(min AS DOUBLE) AS minutes
            FROM live_boxes
            WHERE min > 0 AND player_id IS NOT NULL AND lpad(game_id::VARCHAR, 10, '0') LIKE '002%'
        )
        SELECT * FROM b1 UNION ALL SELECT * FROM b2 UNION ALL SELECT * FROM b3
        """
    ).fetchdf()

    # 3. Starters from appearance-670 (2015..2026; strictly lagged < game_date for features!)
    app = con.execute(
        f"""
        SELECT game_id, season_end, CAST(team_id AS BIGINT) AS team_id,
               CAST(player_id AS BIGINT) AS player_id,
               CAST(started AS BOOLEAN) AS started,
               CAST(canonical_played AS BOOLEAN) AS played,
               COALESCE(minutes, 0.0) AS app_min,
               status AS post_status
        FROM read_parquet('{cfg.root}/data/processed/appearance-670/v2/appearances.parquet')
        WHERE season_end BETWEEN {MIN_SEASON_END} AND 2026
          AND (game_id LIKE '002%' OR game_id LIKE '004%')
        """
    ).fetchdf()

    # 4. Strict T-30 pre-tip injury reports: injury-unified-v1 (2019..2026) + full-v6 & availability-55 (2027)!
    con.register("games_v", games[["game_id", "season_end", "tip_utc", "seg"]])
    inj_hist = con.execute(
        f"""
        WITH subs AS (
            SELECT s.game_id, CAST(s.team_id AS BIGINT) AS team_id,
                   s.source, s.published_at, s.state, g.tip_utc
            FROM read_parquet('{cfg.root}/data/processed/injury-unified-v1/submissions.parquet') s
            JOIN games_v g USING (game_id)
            WHERE s.season_end BETWEEN 2019 AND 2026
              AND g.tip_utc IS NOT NULL
              AND s.published_at <= g.tip_utc - INTERVAL '30 minutes'
              AND s.state = 'reported'
        ),
        latest AS (
            SELECT game_id, team_id, source, published_at
            FROM subs
            QUALIFY ROW_NUMBER() OVER (
                PARTITION BY game_id, team_id
                ORDER BY published_at DESC, (source = 'official_pdf') DESC
            ) = 1
        )
        SELECT l.game_id, l.team_id, CAST(p.player_id AS BIGINT) AS player_id,
               p.status, p.severity, p.reason
        FROM latest l
        JOIN read_parquet('{cfg.root}/data/processed/injury-unified-v1/players.parquet') p
          ON l.game_id = p.game_id AND l.team_id = CAST(p.team_id AS BIGINT)
         AND l.source = p.source AND l.published_at = p.published_at
        WHERE p.player_id IS NOT NULL
        """
    ).fetchdf()
    rep_hist = con.execute(
        f"""
        SELECT DISTINCT s.game_id, CAST(s.team_id AS BIGINT) AS team_id
        FROM read_parquet('{cfg.root}/data/processed/injury-unified-v1/submissions.parquet') s
        JOIN games_v g USING (game_id)
        WHERE s.season_end BETWEEN 2019 AND 2026
          AND g.tip_utc IS NOT NULL
          AND s.published_at <= g.tip_utc - INTERVAL '30 minutes'
          AND s.state = 'reported'
        """
    ).fetchdf()

    inj_27, rep_27 = load_2026_27_live_injuries(
        cfg, con, games[(games["season_end"] == 2027) & (games["seg"] == "regular")]
    )
    inj = pd.concat([inj_hist, inj_27], ignore_index=True)
    reported_teams = pd.concat([rep_hist, rep_27], ignore_index=True).drop_duplicates(
        ["game_id", "team_id"]
    )

    # 5. Contract two-way marks strictly <= tip - 30 min (through 2026; 2027 defaults 0 cleanly)
    contracts = con.execute(
        f"""
        SELECT c.game_id, CAST(c.team_id AS BIGINT) AS team_id,
               CAST(c.player_id AS BIGINT) AS player_id,
               MAX(CASE WHEN LOWER(COALESCE(c.mark, '')) LIKE '%two%' THEN 1 ELSE 0 END) AS is_two_way
        FROM read_parquet('{cfg.root}/data/processed/contract-ledger-939-v2/marks.parquet') c
        JOIN games_v g USING (game_id)
        WHERE c.season_end BETWEEN {MIN_SEASON_END} AND 2026
          AND c.published_at <= g.tip_utc - INTERVAL '30 minutes'
          AND c.player_id IS NOT NULL
        GROUP BY 1, 2, 3
        """
    ).fetchdf()

    # 6. Player bio from nba-enrich-v2 (+ newcomers players.parquet), with draft picks from
    #    player_index.parquet coalesced with newcomers/draft.parquet (overall_pick) when set.
    pidx = _load_players_with_draft(con, cfg)

    # 7. Game context from v4 and live context with coach IDs
    ctx = con.execute(
        f"""
        SELECT lpad(game_id::VARCHAR, 10, '0') AS game_id, CAST(team_id AS BIGINT) AS team_id,
               (season + 1) AS season_end,
               designated_home, rest_days, b2b, three_in_four,
               pregame_wins, pregame_losses, conference_seed,
               games_back_cutoff, eliminated_by_wins_bound,
               head_coach_id
        FROM read_parquet('{cfg.context}')
        WHERE season BETWEEN {MIN_SEASON_END - 1} AND {MAX_SEASON_END - 1}
        """
    ).fetchdf()

    # 8. Pick protections (2015..2026)
    picks = con.execute(
        f"""
        SELECT draft AS season_end, CAST(team_id AS BIGINT) AS team_id,
               MAX(CASE WHEN protected THEN 1 ELSE 0 END) AS has_protected_pick,
               MAX(CASE WHEN traded AND NOT protected THEN 1 ELSE 0 END) AS pick_traded_unprot
        FROM read_parquet('{cfg.root}/data/processed/pick-protections-939-v3/spring.parquet')
        WHERE draft BETWEEN {MIN_SEASON_END} AND {MAX_SEASON_END}
        GROUP BY 1, 2
        """
    ).fetchdf()

    # 9. Birth dates (from refresh player-age-v2 which includes 2026-27 rookies!)
    age_p = f"{cfg.refresh}/season/data/processed/player-age-v2-2026-11-29/player_age.parquet"
    birth = con.execute(
        f"SELECT DISTINCT CAST(player_id AS BIGINT) AS player_id, CAST(birth_date AS DATE) AS birth_date "
        f"FROM read_parquet('{age_p}') WHERE birth_date IS NOT NULL AND first_season <= {MAX_SEASON_END}"
    ).fetchdf()
    con.close()

    return {
        "games": games,
        "box": box,
        "app": app,
        "inj": inj,
        "reported_teams": reported_teams,
        "contracts": contracts,
        "pidx": pidx,
        "ctx": ctx,
        "picks": picks,
        "birth": birth,
    }


def load_shared_minutes_2027(cfg: BuildConfig) -> dict[tuple[str, int], dict[int, float]]:
    """Load strictly causal T-30 shared.minutes through 2026-27 from live refresh shared.pkl."""
    # Only consume the trusted local shared cache produced by m12_live_season.
    shared = load_live(cfg.refresh / "shared.pkl")
    valid_gids = {str(g.game_id).zfill(10) for g in shared.pool if int(g.season) <= 2026}
    out: dict[tuple[str, int], dict[int, float]] = {}
    for (gid, team), mp in shared.minutes.items():
        gs = str(gid).zfill(10)
        if gs in valid_gids:
            out[(gs, int(team))] = {int(p): float(v) for p, v in mp.items()}
    return out


STATUS_PRIOR = {
    "out": 0.01,
    "doubtful": 0.08,
    "questionable": 0.55,
    "probable": 0.88,
    "available": 0.96,
    "": 0.92,
}


def build_feature_panel(
    data: dict[str, pd.DataFrame],
    shared_min: dict[tuple[str, int], dict[int, float]],
    standins: frozenset[str],
) -> pd.DataFrame:
    t0 = time.time()
    games = data["games"]
    box = data["box"]
    app = data["app"]
    inj = data["inj"]
    rep = set(
        zip(data["reported_teams"]["game_id"], data["reported_teams"]["team_id"], strict=True)
    )

    box_map: dict[tuple[str, int], dict[int, float]] = defaultdict(dict)
    for row in box.itertuples(index=False):
        if row.game_id in standins:
            continue
        box_map[(row.game_id, int(row.team_id))][int(row.player_id)] = float(row.minutes)

    starters_map: dict[tuple[str, int], set[int]] = defaultdict(set)
    inactives_map: dict[tuple[str, int], set[int]] = defaultdict(set)
    for row in app.itertuples(index=False):
        key = (row.game_id, int(row.team_id))
        if bool(row.started):
            starters_map[key].add(int(row.player_id))
        if str(row.post_status or "").lower() in ("inactive", "inactive_list"):
            inactives_map[key].add(int(row.player_id))

    inj_map: dict[tuple[str, int], dict[int, tuple[str, str]]] = defaultdict(dict)
    for row in inj.itertuples(index=False):
        inj_map[(row.game_id, int(row.team_id))][int(row.player_id)] = (
            str(row.status or "").lower(),
            str(row.severity or "unknown").lower(),
        )

    twoway_map: dict[tuple[str, int, int], int] = {
        (row.game_id, int(row.team_id), int(row.player_id)): int(row.is_two_way)
        for row in data["contracts"].itertuples(index=False)
    }

    pos_map: dict[int, int] = {}
    height_map: dict[int, float] = {}
    draft_map: dict[int, float] = {}
    has_draft_col = "draft_number" in data["pidx"].columns
    for row in data["pidx"].itertuples(index=False):
        pid = int(row.player_id)
        h = float(row.height_in) if pd.notna(row.height_in) else None
        pos_map[pid] = pos_group(row.position if pd.notna(row.position) else None, h)
        if h is not None:
            height_map[pid] = h
        if has_draft_col and pd.notna(row.draft_number):
            dn = float(row.draft_number)
            if dn > 0:
                draft_map[pid] = min(dn, 61.0)
    birth_ord: dict[int, int] = {
        int(r.player_id): pd.Timestamp(r.birth_date).toordinal()
        for r in data["birth"].itertuples(index=False)
        if pd.notna(r.birth_date)
    }
    ctx_map: dict[tuple[str, int], tuple[float, float, float, float, float, str]] = {}
    for r in data["ctx"].itertuples(index=False):
        ctx_map[(r.game_id, int(r.team_id))] = (
            float(r.rest_days) if pd.notna(r.rest_days) else 2.0,
            float(bool(r.b2b)) if pd.notna(r.b2b) else 0.0,
            float(bool(r.three_in_four)) if pd.notna(r.three_in_four) else 0.0,
            float(r.conference_seed) if pd.notna(r.conference_seed) else 8.0,
            float(bool(r.eliminated_by_wins_bound))
            if pd.notna(r.eliminated_by_wins_bound)
            else 0.0,
            str(int(r.head_coach_id))
            if pd.notna(r.head_coach_id) and int(r.head_coach_id) > 0
            else "",
        )
    picks_map: dict[tuple[int, int], tuple[int, int]] = {
        (int(r.season_end), int(r.team_id)): (int(r.has_protected_pick), int(r.pick_traded_unprot))
        for r in data["picks"].itertuples(index=False)
    }

    team_hist: dict[tuple[int, int], list[tuple[int, dict[int, float], set[int], str]]] = (
        defaultdict(list)
    )
    team_hist_clean: dict[tuple[int, int], list[tuple[int, dict[int, float], set[int], str]]] = (
        defaultdict(list)
    )
    pre_hist: dict[tuple[int, int], list[dict[int, float]]] = defaultdict(list)
    player_last_team: dict[tuple[int, int], int] = {}
    player_last_day: dict[int, int] = {}
    player_career_min: dict[int, float] = defaultdict(float)
    player_career_gp: dict[int, int] = defaultdict(int)
    player_prev_season_min: dict[tuple[int, int], float] = {}
    player_prev_season_gp: dict[tuple[int, int], float] = {}
    season_p_min: dict[tuple[int, int], list[float]] = defaultdict(list)
    season_p_min_na: dict[tuple[int, int], list[float]] = defaultdict(list)
    coach_top5: dict[str, list[float]] = defaultdict(list)
    coach_top7: dict[str, list[float]] = defaultdict(list)

    records: list[dict[str, object]] = []
    cur_season = None

    for gdate, day_df in games.groupby("game_date", sort=True):
        day_ord = pd.Timestamp(gdate).toordinal()
        month = pd.Timestamp(gdate).month

        for row in day_df.itertuples(index=False):
            gid = str(row.game_id)
            s_end = int(row.season_end)
            seg = str(row.seg)
            if cur_season is not None and s_end != cur_season:
                for (ps, pid), mins in season_p_min.items():
                    if ps == cur_season and mins:
                        na = season_p_min_na.get((cur_season, pid), [])
                        if len(na) >= 10:
                            player_prev_season_min[(cur_season, pid)] = sum(na) / len(na)
                            player_prev_season_gp[(cur_season, pid)] = float(len(na))
                        else:
                            player_prev_season_min[(cur_season, pid)] = sum(mins) / len(mins)
                            player_prev_season_gp[(cur_season, pid)] = float(len(mins))
            cur_season = s_end

            if seg == "preseason" or s_end < 2016:
                continue

            is_po = 1 if seg == "playoffs" else 0
            po_round = int(gid[7]) if is_po and len(gid) >= 8 and gid[7].isdigit() else 0

            for tid in (int(row.home_team_id), int(row.away_team_id)):
                actual_raw = box_map.get((gid, tid), {})
                tot_act = sum(actual_raw.values())
                if tot_act < 200.0 and gid not in standins:
                    continue
                actual_norm = {p: m * 240.0 / tot_act for p, m in actual_raw.items()}
                act_starters = starters_map.get((gid, tid), set())
                act_inactives = inactives_map.get((gid, tid), set())

                th = team_hist[(s_end, tid)]
                prev_th = team_hist_clean[(s_end - 1, tid)] or team_hist[(s_end - 1, tid)]
                pre_games = pre_hist[(s_end, tid)]
                t_gnum = len(th)

                sh = shared_min.get((gid, tid), {})
                t_inj = inj_map.get((gid, tid), {})
                has_rep = 1 if (gid, tid) in rep else 0

                # Strictly pre-tip candidate pool (ZERO same-day actual box players!)
                cands: set[int] = set(sh.keys()) | set(t_inj.keys())
                for _, md, _, _ in th[-25:]:
                    cands.update(md.keys())
                for md in pre_games:
                    cands.update(md.keys())
                if t_gnum < 12:
                    for _, md, _, _ in prev_th[-20:]:
                        for p in md:
                            lt = player_last_team.get((s_end, p))
                            if lt is None or lt == tid:
                                cands.add(p)
                if not cands:
                    continue

                rest_d, is_b2b, is_3in4, seed, is_elim, coach_id = ctx_map.get(
                    (gid, tid), (2.0, 0.0, 0.0, 8.0, 0.0, "")
                )
                prot_pick, traded_pick = picks_map.get((s_end, tid), (0, 0))
                is_spring = 1 if (not is_po and month in (3, 4)) else 0
                c_t5_hist = coach_top5.get(coach_id, [])
                c_t7_hist = coach_top7.get(coach_id, [])
                c_top5 = sum(c_t5_hist[-40:]) / len(c_t5_hist[-40:]) if c_t5_hist else 0.66
                c_top7 = sum(c_t7_hist[-40:]) / len(c_t7_hist[-40:]) if c_t7_hist else 0.835

                hist_win = (prev_th[-15:] if t_gnum < 15 else []) + th[-30:]
                po_win = [x for x in th[-16:] if x[3] == "playoffs"]

                p_stats: dict[int, dict[str, float | str]] = {}
                for pid in cands:
                    lt = player_last_team.get((s_end, pid))
                    played_other = 1.0 if (lt is not None and lt != tid) else 0.0

                    cond_vals, uncond_vals, starts_vals, played_flags = [], [], [], []
                    for _, md, st, _ in hist_win:
                        m = md.get(pid, 0.0)
                        uncond_vals.append(m)
                        played_flags.append(1.0 if m > 0 else 0.0)
                        starts_vals.append(1.0 if pid in st else 0.0)
                        if m > 0:
                            cond_vals.append(m)

                    def _ewma(vals: list[float], hl: float, default: float = 0.0) -> float:
                        if not vals:
                            return default
                        n = len(vals)
                        w = [0.5 ** ((n - 1 - i) / hl) for i in range(n)]
                        return float(sum(v * wi for v, wi in zip(vals, w, strict=True)) / sum(w))

                    # 2-season lookback for returning injured stars (non-April clean RS avg)
                    prev_lag = 0.0
                    prev_gp = 0.0
                    prev_avg = 10.0
                    if (s_end - 1, pid) in player_prev_season_min and player_prev_season_gp.get(
                        (s_end - 1, pid), 0.0
                    ) >= 8.0:
                        prev_avg = player_prev_season_min[(s_end - 1, pid)]
                        prev_gp = player_prev_season_gp[(s_end - 1, pid)]
                        prev_lag = 1.0
                    elif (s_end - 2, pid) in player_prev_season_min and player_prev_season_gp.get(
                        (s_end - 2, pid), 0.0
                    ) >= 8.0:
                        prev_avg = player_prev_season_min[(s_end - 2, pid)] * 0.92
                        prev_gp = player_prev_season_gp[(s_end - 2, pid)]
                        prev_lag = 2.0
                    elif (s_end - 1, pid) in player_prev_season_min:
                        prev_avg = player_prev_season_min[(s_end - 1, pid)]
                        prev_gp = player_prev_season_gp.get((s_end - 1, pid), 0.0)
                        prev_lag = 1.0
                    career_gp = player_career_gp.get(pid, 0)
                    career_mpg = (
                        player_career_min.get(pid, 0.0) / float(career_gp) if career_gp > 0 else 0.0
                    )
                    ewma_c3 = _ewma(cond_vals[-10:], 2.5, prev_avg)
                    ewma_c10 = _ewma(cond_vals[-25:], 8.0, prev_avg)
                    ewma_c25 = _ewma(cond_vals, 20.0, prev_avg)
                    ewma_u3 = _ewma(uncond_vals[-10:], 2.5, 0.0)
                    ewma_u10 = _ewma(uncond_vals[-25:], 8.0, 0.0)
                    ewma_u25 = _ewma(uncond_vals, 20.0, 0.0)

                    # Current-season-only missed streak so prior-season April rest never
                    # penalizes healthy stars on Opening Night!
                    cur_flags = [1.0 if md.get(pid, 0.0) > 0 else 0.0 for _, md, _, _ in th[-30:]]
                    act3 = (
                        sum(cur_flags[-3:]) / len(cur_flags[-3:])
                        if cur_flags
                        else (
                            sum(played_flags[-3:]) / len(played_flags[-3:]) if played_flags else 0.0
                        )
                    )
                    act10 = (
                        sum(played_flags[-10:]) / len(played_flags[-10:]) if played_flags else 0.0
                    )
                    act25 = (
                        sum(played_flags[-25:]) / len(played_flags[-25:]) if played_flags else 0.0
                    )
                    st5 = sum(starts_vals[-5:]) / len(starts_vals[-5:]) if starts_vals else 0.0
                    st15 = sum(starts_vals[-15:]) / len(starts_vals[-15:]) if starts_vals else 0.0
                    last_m = uncond_vals[-1] if uncond_vals else 0.0

                    po_m, po_gp = 0.0, 0
                    if po_win:
                        pm_list = [md.get(pid, 0.0) for _, md, _, _ in po_win]
                        po_gp = sum(1 for v in pm_list if v > 0)
                        po_m = sum(pm_list) / len(pm_list)

                    missed_streak = 0
                    for fl in reversed(cur_flags):
                        if fl == 0.0:
                            missed_streak += 1
                        else:
                            break
                    last_d = player_last_day.get(pid, 0)
                    days_since = min(180.0, float(day_ord - last_d)) if last_d > 0 else 180.0

                    pre_ms = [md.get(pid, 0.0) for md in pre_games]
                    pre_pos = [v for v in pre_ms if v > 0]
                    pre_avg = sum(pre_pos) / len(pre_pos) if pre_pos else 0.0
                    pre_uncond = sum(pre_ms) / len(pre_ms) if pre_ms else 0.0
                    pre_gp = float(len(pre_pos))

                    status, sev = t_inj.get(pid, ("", "none"))
                    p_prior = STATUS_PRIOR.get(status, 0.90)
                    if played_other > 0.5:
                        p_prior = 0.02
                    elif status == "" and missed_streak >= 3 and t_gnum >= 3:
                        p_prior *= max(0.15, act3)

                    sh_m = sh.get(pid, 0.0)
                    base_role = (
                        ewma_c10
                        if cond_vals
                        else (pre_avg if pre_pos else (sh_m if sh_m > 0 else prev_avg))
                    )
                    b_ord = birth_ord.get(pid, 0)
                    age = (day_ord - b_ord) / 365.25 if b_ord > 0 else 26.0
                    pg = pos_map.get(pid, 1)

                    p_stats[pid] = {
                        "sh_m": sh_m,
                        "ewma_c3": ewma_c3,
                        "ewma_c10": ewma_c10,
                        "ewma_c25": ewma_c25,
                        "ewma_u3": ewma_u3,
                        "ewma_u10": ewma_u10,
                        "ewma_u25": ewma_u25,
                        "act3": act3,
                        "act10": act10,
                        "act25": act25,
                        "st5": st5,
                        "st15": st15,
                        "last_m": last_m,
                        "po_m": po_m,
                        "po_gp": float(po_gp),
                        "missed_streak": float(missed_streak),
                        "days_since": days_since,
                        "n_cond": float(len(cond_vals)),
                        "pre_avg": pre_avg,
                        "pre_uncond": pre_uncond,
                        "pre_gp": pre_gp,
                        "prev_avg": prev_avg,
                        "prev_gp": prev_gp,
                        "prev_lag": prev_lag,
                        "career_mpg": career_mpg,
                        "draft_number": draft_map.get(pid, 61.0),
                        "played_other": played_other,
                        "p_prior": p_prior,
                        "base_role": base_role,
                        "status": status,
                        "sev": sev,
                        "age": age,
                        "pg": pg,
                        "height_in": height_map.get(pid, 78.0),
                        "two_way": float(twoway_map.get((gid, tid, pid), 0)),
                        "career_min": math.log1p(player_career_min.get(pid, 0.0)),
                    }

                early_blend = min(1.0, float(t_gnum) / 6.0)
                ordered_team = sorted(
                    cands,
                    key=lambda p: (
                        -(
                            early_blend * float(p_stats[p]["ewma_u10"])
                            + (1.0 - early_blend)
                            * max(
                                float(p_stats[p]["prev_avg"])
                                if float(p_stats[p]["prev_gp"]) >= 8.0
                                else 0.0,
                                float(p_stats[p]["sh_m"]),
                                float(p_stats[p]["ewma_u10"]),
                            )
                        ),
                        -float(p_stats[p]["base_role"]),
                        p,
                    ),
                )
                team_rank = {p: idx + 1 for idx, p in enumerate(ordered_team)}
                by_pos: dict[int, list[int]] = defaultdict(list)
                for p in ordered_team:
                    by_pos[int(p_stats[p]["pg"])].append(p)
                pos_rank: dict[int, int] = {}
                for plist in by_pos.values():
                    for idx, p in enumerate(plist):
                        pos_rank[p] = idx + 1

                vac_pos = {0: 0.0, 1: 0.0, 2: 0.0}
                vac_start_pos = {0: 0.0, 1: 0.0, 2: 0.0}
                active_pos_cnt = {0: 0.0, 1: 0.0, 2: 0.0}
                active_team_exp_min = 0.0
                for p in cands:
                    st_p = p_stats[p]
                    pg_k = int(st_p["pg"])
                    usual = (
                        float(st_p["ewma_u10"])
                        if t_gnum >= 3
                        else max(
                            float(st_p["ewma_u10"]), float(st_p["pre_uncond"]), float(st_p["sh_m"])
                        )
                    )
                    if st_p["status"] in ("out", "doubtful", "questionable"):
                        miss = usual * (1.0 - float(st_p["p_prior"]))
                        vac_pos[pg_k] += miss
                        vac_start_pos[pg_k] += miss * float(st_p["st5"])
                    if float(st_p["p_prior"]) >= 0.4:
                        active_pos_cnt[pg_k] += float(st_p["p_prior"])
                    active_team_exp_min += float(st_p["p_prior"]) * float(st_p["base_role"])
                vac_tot = sum(vac_pos.values())

                for pid in cands:
                    st_p = p_stats[pid]
                    pg_k = int(st_p["pg"])
                    status = str(st_p["status"])
                    sev = str(st_p["sev"])
                    self_miss = (
                        (
                            float(st_p["ewma_u10"])
                            if t_gnum >= 3
                            else max(
                                float(st_p["ewma_u10"]),
                                float(st_p["pre_uncond"]),
                                float(st_p["sh_m"]),
                            )
                        )
                        * (1.0 - float(st_p["p_prior"]))
                        if status in ("out", "doubtful", "questionable")
                        else 0.0
                    )
                    v_same = max(0.0, vac_pos[pg_k] - self_miss)
                    v_tot = max(0.0, vac_tot - self_miss)
                    v_other = max(0.0, v_tot - v_same)
                    v_st_same = max(0.0, vac_start_pos[pg_k] - self_miss * float(st_p["st5"]))
                    act_m = np.nan if gid in standins else actual_norm.get(pid, 0.0)
                    records.append(
                        {
                            "season_end": s_end,
                            "game_id": gid,
                            "game_date": gdate,
                            "team_id": tid,
                            "player_id": pid,
                            "seg": seg,
                            "is_playoffs": is_po,
                            "po_round": po_round,
                            "team_gnum": t_gnum,
                            "has_shared": 1 if sh else 0,
                            "shared_min": st_p["sh_m"],
                            "ewma_c3": st_p["ewma_c3"],
                            "ewma_c10": st_p["ewma_c10"],
                            "ewma_c25": st_p["ewma_c25"],
                            "ewma_u3": st_p["ewma_u3"],
                            "ewma_u10": st_p["ewma_u10"],
                            "ewma_u25": st_p["ewma_u25"],
                            "act3": st_p["act3"],
                            "act10": st_p["act10"],
                            "act25": st_p["act25"],
                            "st5": st_p["st5"],
                            "st15": st_p["st15"],
                            "last_m": st_p["last_m"],
                            "po_m": st_p["po_m"],
                            "po_gp": st_p["po_gp"],
                            "missed_streak": st_p["missed_streak"],
                            "days_since": st_p["days_since"],
                            "n_cond": st_p["n_cond"],
                            "pre_avg": st_p["pre_avg"],
                            "pre_uncond": st_p["pre_uncond"],
                            "pre_gp": st_p["pre_gp"],
                            "pre_early_w": float(st_p["pre_uncond"]) * max(0.0, 1.0 - t_gnum / 6.0),
                            "prev_avg": st_p["prev_avg"],
                            "prev_gp": st_p["prev_gp"],
                            "prev_lag": st_p["prev_lag"],
                            "career_mpg": st_p["career_mpg"],
                            "draft_number": st_p["draft_number"],
                            "played_other": st_p["played_other"],
                            "base_role": st_p["base_role"],
                            "has_report": has_rep,
                            "st_out": 1 if status == "out" else 0,
                            "st_doubtful": 1 if status == "doubtful" else 0,
                            "st_questionable": 1 if status == "questionable" else 0,
                            "st_probable": 1 if status == "probable" else 0,
                            "st_available": 1 if status == "available" else 0,
                            "st_unlisted": 1 if status == "" else 0,
                            "sev_gleague": 1 if sev == "g_league_two_way" else 0,
                            "sev_minor": 1 if sev == "minor_soft_tissue" else 0,
                            "sev_major": 1 if sev == "major_surgery_return" else 0,
                            "sev_illness": 1 if sev == "illness" else 0,
                            "sev_rest": 1 if sev == "rest_load_mgmt" else 0,
                            "sev_personal": 1 if sev == "personal_suspension" else 0,
                            "q_x_illness": 1
                            if (status == "questionable" and sev == "illness")
                            else 0,
                            "q_x_rest": 1
                            if (status == "questionable" and sev == "rest_load_mgmt")
                            else 0,
                            "q_x_gleague": 1
                            if (status == "questionable" and sev == "g_league_two_way")
                            else 0,
                            "q_x_minor": 1
                            if (status == "questionable" and sev == "minor_soft_tissue")
                            else 0,
                            "two_way": st_p["two_way"],
                            "pos_group": pg_k,
                            "height_in": st_p["height_in"],
                            "team_rank": team_rank[pid],
                            "pos_rank": pos_rank[pid],
                            "rank_x_playoffs": team_rank[pid] * is_po,
                            "vac_same_pos": v_same,
                            "vac_other_pos": v_other,
                            "vac_tot": v_tot,
                            "vac_st_same_pos": v_st_same,
                            "active_same_pos": active_pos_cnt[pg_k],
                            "active_team_exp_min": active_team_exp_min,
                            "rest_days": rest_d,
                            "is_b2b": is_b2b,
                            "is_3in4": is_3in4,
                            "age": st_p["age"],
                            "age_x_b2b": max(0.0, float(st_p["age"]) - 28.0) * is_b2b,
                            "career_min": st_p["career_min"],
                            "is_spring": is_spring,
                            "seed": seed,
                            "is_elim": is_elim,
                            "spring_prot_pick": is_spring * prot_pick * (1 if seed >= 10 else 0),
                            "spring_traded_pick": is_spring
                            * traded_pick
                            * (1 if seed >= 10 else 0),
                            "coach_top5": c_top5,
                            "coach_top7": c_top7,
                            "actual_min": act_m,
                            "actual_played": np.nan if gid in standins else int(act_m > 0.0),
                            "actual_started": 1 if pid in act_starters else 0,
                            "actual_inactive": 1 if pid in act_inactives else 0,
                        }
                    )

        # Absorb today's completed games strictly AFTER emitting!
        for row in day_df.itertuples(index=False):
            gid = str(row.game_id)
            s_end = int(row.season_end)
            seg = str(row.seg)
            for tid in (int(row.home_team_id), int(row.away_team_id)):
                raw_m = box_map.get((gid, tid), {})
                tot = sum(raw_m.values())
                if tot < (235.0 if seg == "preseason" else 200.0):
                    continue
                norm = {p: m * 240.0 / tot for p, m in raw_m.items()}
                if seg == "preseason":
                    pre_hist[(s_end, tid)].append(norm)
                else:
                    st = starters_map.get((gid, tid), set())
                    # For 2026-27 (where appearance-670 ends at 2026), approximate prior-game starters
                    # strictly AFTER completion from top-5 minutes of completed game (never target game!)
                    if not st and s_end == 2027:
                        st = set(sorted(norm, key=lambda p: -norm[p])[:5])
                    team_hist[(s_end, tid)].append((day_ord, norm, st, seg))
                    if seg == "regular" and month != 4:
                        team_hist_clean[(s_end, tid)].append((day_ord, norm, st, seg))
                    for p, m in norm.items():
                        player_last_team[(s_end, p)] = tid
                        player_last_day[p] = day_ord
                        player_career_min[p] += m
                        player_career_gp[p] += 1
                        if seg == "regular":
                            season_p_min[(s_end, p)].append(m)
                            if month != 4:
                                season_p_min_na[(s_end, p)].append(m)
                    _, _, _, _, _, coach_id = ctx_map.get((gid, tid), (2.0, 0.0, 0.0, 8.0, 0.0, ""))
                    if coach_id:
                        svals = sorted(norm.values(), reverse=True)
                        coach_top5[coach_id].append(sum(svals[:5]) / 240.0)
                        coach_top7[coach_id].append(sum(svals[:7]) / 240.0)

    df = pd.DataFrame(records)
    print(
        f"Built candidate panel: {len(df):,} rows across {df['game_id'].nunique():,} games (2016..2027) in {time.time() - t0:.1f}s",
        flush=True,
    )
    return df


FEATURES = [
    "is_playoffs",
    "po_round",
    "team_gnum",
    "has_shared",
    "shared_min",
    "ewma_c3",
    "ewma_c10",
    "ewma_c25",
    "ewma_u3",
    "ewma_u10",
    "ewma_u25",
    "act3",
    "act10",
    "act25",
    "st5",
    "st15",
    "last_m",
    "po_m",
    "po_gp",
    "missed_streak",
    "days_since",
    "n_cond",
    "pre_avg",
    "pre_uncond",
    "pre_gp",
    "pre_early_w",
    "prev_avg",
    "prev_gp",
    "prev_lag",
    "career_mpg",
    "draft_number",
    "played_other",
    "base_role",
    "has_report",
    "st_out",
    "st_doubtful",
    "st_questionable",
    "st_probable",
    "st_available",
    "st_unlisted",
    "sev_gleague",
    "sev_minor",
    "sev_major",
    "sev_illness",
    "sev_rest",
    "sev_personal",
    "q_x_illness",
    "q_x_rest",
    "q_x_gleague",
    "q_x_minor",
    "two_way",
    "pos_group",
    "height_in",
    "team_rank",
    "pos_rank",
    "rank_x_playoffs",
    "vac_same_pos",
    "vac_other_pos",
    "vac_tot",
    "vac_st_same_pos",
    "active_same_pos",
    "active_team_exp_min",
    "rest_days",
    "is_b2b",
    "is_3in4",
    "age",
    "age_x_b2b",
    "career_min",
    "is_spring",
    "seed",
    "is_elim",
    "spring_prot_pick",
    "spring_traded_pick",
    "coach_top5",
    "coach_top7",
]


def alloc_group_240(pids: np.ndarray, weights: np.ndarray) -> np.ndarray:
    wmap = {int(p): max(0.0, float(w)) for p, w in zip(pids, weights, strict=True) if w > 1e-6}
    if len(pids) < 5 or not np.isfinite(weights).all():
        raise ValueError("Cannot allocate 240 minutes to an invalid roster")
    if len(wmap) < 5:
        top5 = np.argsort(-weights)[:5]
        out = np.zeros(len(pids), dtype=np.float64)
        out[top5] = 48.0
        return out
    res = allocate(wmap)
    if res is None:
        raise ValueError("T-30 allocation failed")
    return np.array([res.get(int(p), 0.0) for p in pids], dtype=np.float64)


def run_walk_forward(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df["p_play"] = np.nan
    df["cond_min"] = np.nan
    df["p_start"] = np.nan
    df["min_t30"] = np.nan

    for eval_s in range(2017, MAX_SEASON_END + 1):
        tr = (df["season_end"] < eval_s) & df["actual_played"].notna()
        te = df["season_end"] == eval_s
        X_tr = df.loc[tr, FEATURES]
        X_te = df.loc[te, FEATURES]

        clf_play = lgb.LGBMClassifier(
            n_estimators=350,
            learning_rate=0.04,
            num_leaves=31,
            min_child_samples=80,
            subsample=0.8,
            colsample_bytree=0.8,
            reg_lambda=5.0,
            random_state=42,
            n_jobs=4,
            verbose=-1,
        )
        clf_play.fit(X_tr, df.loc[tr, "actual_played"].values)
        p_play = np.asarray(clf_play.predict_proba(X_te))[:, 1]
        p_play = np.where(df.loc[te, "st_out"].to_numpy() == 1, 0.0, p_play)

        tr_pos = tr & (df["actual_played"] == 1)
        reg_min = lgb.LGBMRegressor(
            objective="regression_l1",
            n_estimators=400,
            learning_rate=0.04,
            num_leaves=31,
            min_child_samples=80,
            subsample=0.8,
            colsample_bytree=0.8,
            reg_lambda=5.0,
            random_state=42,
            n_jobs=4,
            verbose=-1,
        )
        reg_min.fit(df.loc[tr_pos, FEATURES], df.loc[tr_pos, "actual_min"].values)
        cond_min = np.clip(reg_min.predict(X_te), 0.0, 48.0)

        clf_start = lgb.LGBMClassifier(
            n_estimators=300,
            learning_rate=0.04,
            num_leaves=31,
            min_child_samples=80,
            subsample=0.8,
            colsample_bytree=0.8,
            reg_lambda=5.0,
            random_state=42,
            n_jobs=4,
            verbose=-1,
        )
        clf_start.fit(X_tr, df.loc[tr, "actual_started"].values)
        p_start = np.asarray(clf_start.predict_proba(X_te))[:, 1]

        df.loc[te, "p_play"] = p_play
        df.loc[te, "cond_min"] = cond_min
        df.loc[te, "p_start"] = p_start

        sub = df.loc[te, ["game_id", "team_id", "player_id"]].copy()
        sub["p_play"] = p_play
        sub["cond_min"] = cond_min
        sub["_pos"] = np.arange(len(sub))
        alloc_t30 = np.zeros(len(sub), dtype=np.float64)
        for _, grp in sub.groupby(["game_id", "team_id"], sort=False):
            idxs = grp["_pos"].values
            pids = grp["player_id"].values
            pp = grp["p_play"].values
            cm = grp["cond_min"].values
            w_t30 = np.where(pp < 0.04, 0.0, pp * cm)
            alloc_t30[idxs] = alloc_group_240(pids, w_t30)
        df.loc[te, "min_t30"] = alloc_t30
        n_g = int(df.loc[te, "game_id"].nunique())
        print(
            f"  Walk-forward season_end={eval_s}: rows={int(te.sum()):,}, games={n_g:,}", flush=True
        )

    return df


def build_minutes(cfg: BuildConfig) -> None:
    data = load_all_inputs(cfg)
    shared_min = load_shared_minutes_2027(cfg)
    panel = build_feature_panel(data, shared_min, cfg.standins)
    scored = run_walk_forward(panel)

    # Verify 100% coverage of all 17 previously missing games!
    miss17 = {
        "0042400112",
        "0042400121",
        "0042400223",
        "0042400233",
        "0042400303",
        "0042400312",
        "0042500401",
        "0042500402",
        "0042500403",
        "0042500404",
        "0042500405",
        "0022501201",
        "0022501202",
        "0022501203",
        "0022501204",
        "0022501229",
        "0022501230",
    }
    have_gids = set(scored["game_id"].unique())
    still_missing = sorted(miss17 - have_gids)
    if still_missing:
        raise ValueError(f"Still missing games from #996: {still_missing}")
    keep = scored[scored["season_end"] >= 2017][
        [
            "season_end",
            "game_id",
            "game_date",
            "team_id",
            "player_id",
            "seg",
            "is_playoffs",
            "coach_top5",
            "coach_top7",
            "shared_min",
            "p_play",
            "cond_min",
            "p_start",
            "min_t30",
            "actual_min",
            "actual_played",
            "st_out",
            "st_doubtful",
            "st_questionable",
            "st_probable",
            "st_available",
            "st_unlisted",
            "has_report",
            "sev_gleague",
            "sev_minor",
            "sev_major",
            "sev_illness",
            "sev_rest",
            "sev_personal",
            "missed_streak",
            "days_since",
            "act3",
            "act10",
            "act25",
            "st5",
            "st15",
            "ewma_u3",
            "ewma_u10",
            "pre_uncond",
            "pre_avg",
            "pre_gp",
            "two_way",
            "draft_number",
            "career_mpg",
            "base_role",
            "rest_days",
            "is_b2b",
            "is_3in4",
            "age",
            "pos_group",
        ]
    ]
    out_p = cfg.out / "minutes_v2_2027.parquet"
    keep.to_parquet(out_p, index=False, compression="zstd")
    print(f"Saved {len(keep):,} rows to {out_p}", flush=True)
