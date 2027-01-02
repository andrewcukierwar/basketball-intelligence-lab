"""Zero-reinvention game evaluation wrapper for PRISM v3 (#1067).

Directly reuses Neon's audited ``bil.models.epm_game_engine`` (non-April 2-year returning-star
MPG history, 3-seed CatBoost ``minutes_v3`` with all 26 ``EXTRA_T30_MINUTES_V3_FEATURES`` and
``bench_trim_team_minutes_240``, strictly incremental post-T-30 pre-tip T-0 late scratches +
confirmed starters/inactives, ``compute_causal_hca``, ``compute_causal_team_residual``, and
``fit_predict_game_margin``) with hard ``EvalPhase`` holdout guards so DEV runs NEVER read any
2025-27 rows.

Zero EPM exports or Vegas/market columns are read in model fitting (ADR-0084, ADR-0148, ADR-0149).
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import duckdb
import numpy as np
import pandas as pd  # type: ignore[import-untyped]
from numpy.typing import NDArray

from bil.data.availability_report import _pages, load_snapshot, parse_pages
from bil.models import epm_game_engine as ege

from .config import MAX_DEV_SEASON_END, EvalPhase, require_admissible_season

Floats = NDArray[np.float64]

REPO_ROOT = Path(__file__).resolve().parents[4]
DEFAULT_UPSTREAM_DIR = Path(
    "/Users/andrewcukierwar/.gemini/antigravity-cli/brain/413b8df0-afcc-4629-ba4c-bdffd6e11678/scratch/prism_v3_upstream"
)
DEFAULT_APP_SUPPORT = Path.home() / "Library/Application Support/Basketball Intelligence Lab"
DEFAULT_SNAPSHOTS_DIR = DEFAULT_APP_SUPPORT / "availability-55/snapshots"
DEFAULT_INJURY_QUARTERS_DIR = DEFAULT_APP_SUPPORT / "injury-quarters/reports"
DEFAULT_LINEUPS_DIR = DEFAULT_APP_SUPPORT / "tipoff/lineups"

SKILL_FALLBACKS: dict[str, float] = {
    "p_usg": 0.18,
    "p_tov_100": 2.5,
    "p_fg3a_100": 5.5,
}
DEV_RIDGE_GRID: tuple[float, ...] = (50.0, 200.0, 500.0, 1500.0)


@dataclass(frozen=True)
class PrismV3EvalContext:
    """Strictly holdout-guarded minutes_v3_t0 panel and game context for evaluation."""

    phase: EvalPhase
    max_season_end: int
    mins_panel: pd.DataFrame
    game_context: pd.DataFrame
    t0_summary: dict[str, int]


def _norm_key(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def _build_name_resolver_2027(
    db: duckdb.DuckDBPyConnection, repo_root: Path
) -> tuple[dict[str, int], Any]:
    tmap = {
        _norm_key(str(n)): int(tid)
        for n, tid in db.execute(
            f"SELECT DISTINCT team_name, CAST(team_id AS BIGINT) "
            f"FROM '{repo_root}/data/processed/injury-ledger-669/full-v6/submissions.parquet' "
            f"WHERE team_id IS NOT NULL"
        ).fetchall()
    }
    name_to_pids: dict[str, set[int]] = defaultdict(set)
    for pn, pid in db.execute(
        f"SELECT DISTINCT printed_name, CAST(player_id AS BIGINT) "
        f"FROM '{repo_root}/data/processed/injury-ledger-669/full-v6/players.parquet' "
        f"WHERE player_id IS NOT NULL AND printed_name IS NOT NULL"
    ).fetchall():
        name_to_pids[_norm_key(str(pn))].add(int(pid))
    for fn, ln, pid in db.execute(
        f"SELECT first_name, last_name, CAST(player_id AS BIGINT) "
        f"FROM '{repo_root}/data/processed/nba-enrich-v2/player_index.parquet' "
        f"WHERE player_id IS NOT NULL"
    ).fetchall():
        f_s, l_s = str(fn or "").strip(), str(ln or "").strip()
        if f_s and l_s:
            name_to_pids[_norm_key(f"{l_s}, {f_s}")].add(int(pid))
            name_to_pids[_norm_key(f"{f_s} {l_s}")].add(int(pid))
    pre_box_27 = repo_root / "data/processed/preseason-nba-stats-938-v2/box.parquet"
    if pre_box_27.exists():
        for pl, pid in db.execute(
            f"SELECT DISTINCT player, CAST(player_id AS BIGINT) FROM '{pre_box_27}' "
            f"WHERE season_end = 2027 AND player_id IS NOT NULL AND player IS NOT NULL"
        ).fetchall():
            pl_s = str(pl).strip()
            name_to_pids[_norm_key(pl_s)].add(int(pid))
            parts = pl_s.split()
            if len(parts) >= 2:
                name_to_pids[_norm_key(f"{' '.join(parts[1:])}, {parts[0]}")].add(int(pid))

    def _resolve(printed: str) -> int | None:
        raw_k = _norm_key(printed)
        cands = set(name_to_pids.get(raw_k, set()))
        if not cands and "," in printed:
            p_last, p_first = [x.strip() for x in printed.split(",", 1)]
            cands = set(name_to_pids.get(_norm_key(f"{p_first} {p_last}"), set()))
        if not cands:
            stripped = re.sub(r"\b(jr|sr|ii|iii|iv)\b", "", raw_k).strip()
            cands = set(name_to_pids.get(re.sub(r"\s+", " ", stripped), set()))
        return next(iter(cands)) if len(cands) == 1 else None

    return tmap, _resolve


def _load_t0_late_feeds(
    db: duckdb.DuckDBPyConnection,
    repo_root: Path,
    upstream: Path,
    max_season_end: int,
    *,
    snapshots: Path | None = None,
    injury_quarters: Path | None = None,
    lineups: Path | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Load strictly incremental post-T-30 pre-tip T-0 late scratches & lineups <= max_season_end."""
    sched = repo_root / "data/raw/stats-mirror-936-v3/schedule.parquet"
    gc_p = upstream / "game_context.parquet"
    sub_hist = repo_root / "data/processed/injury-unified-v1/submissions.parquet"
    pl_hist = repo_root / "data/processed/injury-unified-v1/players.parquet"
    sub_27 = repo_root / "data/processed/injury-ledger-669/full-v6/submissions.parquet"
    pl_27 = repo_root / "data/processed/injury-ledger-669/full-v6/players.parquet"

    espn_parts = [
        f"SELECT cw.nba_game_id AS game_id, e.start_date "
        f"FROM read_parquet('{repo_root}/data/raw/m12-sdv/crosswalk/nba_schedule_crosswalk_{y}.parquet') cw "
        f"JOIN read_parquet('{repo_root}/data/raw/m12-sdv/espn/nba_schedule_{y}.parquet') e "
        f"  ON CAST(cw.espn_game_id AS BIGINT) = CAST(e.game_id AS BIGINT)"
        for y in range(2020, min(max_season_end, 2027) + 1)
        if (repo_root / f"data/raw/m12-sdv/crosswalk/nba_schedule_crosswalk_{y}.parquet").exists()
    ]
    espn_sql = " UNION ALL ".join(espn_parts)
    gc_max_s = max_season_end - 1
    valid_tips_cte = f"""
        WITH gc AS (
            SELECT lpad(game_id::VARCHAR, 10, '0') AS game_id,
                   (season + 1)::INT AS season_end,
                   MIN(CAST(game_date AS DATE)) AS game_date
            FROM '{gc_p}' WHERE season BETWEEN 2019 AND {gc_max_s} GROUP BY 1, 2
        ),
        s AS (
            SELECT game_id, MIN(CAST(tip_utc AS TIMESTAMPTZ)) AS tip_utc
            FROM '{sched}' WHERE season_end BETWEEN 2020 AND {max_season_end} GROUP BY 1
        ),
        e AS (
            SELECT game_id, MIN(CAST(start_date AS TIMESTAMPTZ)) AS espn_tip
            FROM ({espn_sql}) GROUP BY 1
        ),
        valid_tips AS (
            SELECT gc.game_id, gc.season_end,
                   CASE
                       WHEN (e.espn_tip AT TIME ZONE 'America/New_York')::DATE = gc.game_date
                           THEN e.espn_tip
                       WHEN (s.tip_utc AT TIME ZONE 'America/New_York')::DATE = gc.game_date
                           THEN s.tip_utc
                   END AS tip_utc
            FROM gc LEFT JOIN s USING (game_id) LEFT JOIN e USING (game_id)
        )
    """
    hist_hi = min(max_season_end, 2026)
    t0_hist = db.execute(f"""
        {valid_tips_cte},
        subs AS (
            SELECT s.game_id, CAST(s.team_id AS BIGINT) AS team_id, s.source, s.published_at
            FROM '{sub_hist}' s JOIN valid_tips g USING (game_id)
            WHERE s.season_end BETWEEN 2020 AND {hist_hi}
              AND g.tip_utc IS NOT NULL
              AND s.published_at > g.tip_utc - INTERVAL '30 minutes'
              AND s.published_at <= g.tip_utc
              AND s.state = 'reported'
        ),
        latest AS (
            SELECT game_id, team_id, source, published_at FROM subs
            QUALIFY ROW_NUMBER() OVER (
                PARTITION BY game_id, team_id ORDER BY published_at DESC, (source = 'official_pdf') DESC
            ) = 1
        )
        SELECT l.game_id::BIGINT AS game, l.team_id, CAST(p.player_id AS BIGINT) AS player_id,
               LOWER(COALESCE(p.status, '')) AS t0_status
        FROM latest l
        JOIN '{pl_hist}' p
          ON l.game_id = p.game_id AND l.team_id = CAST(p.team_id AS BIGINT)
         AND l.source = p.source AND l.published_at = p.published_at
        WHERE p.player_id IS NOT NULL
          AND LOWER(COALESCE(p.status, '')) IN ('out', 'doubtful', 'available')
    """).df()

    parts = [t0_hist]
    t0_lineups_df = pd.DataFrame(columns=["game", "team_id", "player_id", "lu_role"])

    # Only read 2026-27 live feeds when max_season_end >= 2027 (ZERO 2027 touch in DEV/prefinal!)
    if max_season_end >= 2027:
        t0_27 = db.execute(f"""
            {valid_tips_cte},
            subs AS (
                SELECT s.game_id, CAST(s.team_id AS BIGINT) AS team_id,
                       CAST(s.publication_utc AS TIMESTAMPTZ) AS pub
                FROM '{sub_27}' s JOIN valid_tips g USING (game_id)
                WHERE g.season_end = 2027 AND g.tip_utc IS NOT NULL
                  AND CAST(s.publication_utc AS TIMESTAMPTZ) > g.tip_utc - INTERVAL '30 minutes'
                  AND CAST(s.publication_utc AS TIMESTAMPTZ) <= g.tip_utc
                  AND LOWER(COALESCE(s.status, '')) IN ('reported', 'no_injuries')
            ),
            latest AS (SELECT game_id, team_id, MAX(pub) AS pub FROM subs GROUP BY 1, 2)
            SELECT l.game_id::BIGINT AS game, l.team_id, CAST(p.player_id AS BIGINT) AS player_id,
                   LOWER(COALESCE(p.status, '')) AS t0_status
            FROM latest l
            JOIN '{pl_27}' p
              ON l.game_id = p.game_id AND CAST(p.team_id AS BIGINT) = l.team_id
             AND CAST(p.publication_utc AS TIMESTAMPTZ) = l.pub
            WHERE p.player_id IS NOT NULL
              AND LOWER(COALESCE(p.status, '')) IN ('out', 'doubtful', 'available')
        """).df()
        parts.append(t0_27)

        tips_rows = db.execute(
            f"{valid_tips_cte} SELECT game_id, tip_utc FROM valid_tips "
            f"WHERE season_end = 2027 AND tip_utc IS NOT NULL"
        ).fetchall()
        tips_27 = {str(g): t for g, t in tips_rows}
        tmap, _resolve = _build_name_resolver_2027(db, repo_root)

        if snapshots is not None and snapshots.exists():
            best_pub: dict[tuple[str, int], datetime] = {}
            best_players: dict[tuple[str, int], list[tuple[int, str]]] = {}
            for sdir in sorted(p.parent for p in snapshots.glob("*/*/matchups.json")):
                m_list = json.loads((sdir / "matchups.json").read_text())
                if not any(str(item.get("game_id")) in tips_27 for item in m_list):
                    continue
                rep = load_snapshot(sdir)
                pub = rep.published_at
                if pub is None:
                    continue
                seen_at = max(pub, rep.available_at)
                m_idx: dict[tuple[str, str], tuple[str, datetime]] = {}
                for item in m_list:
                    gid = str(item.get("game_id") or "")
                    if gid not in tips_27:
                        continue
                    tip_dt = tips_27[gid]
                    if item.get("scheduled_tip_at"):
                        tip_dt = min(tip_dt, datetime.fromisoformat(str(item["scheduled_tip_at"])))
                    m_idx[(str(item.get("game_date", "")), str(item.get("matchup", "")))] = (
                        gid,
                        tip_dt,
                    )
                for sub in rep.submissions:
                    if sub.status not in ("reported", "no_injuries"):
                        continue
                    hit = m_idx.get((sub.game_date.isoformat(), str(sub.matchup)))
                    if hit is None:
                        continue
                    gid, tip_dt = hit
                    if seen_at <= tip_dt - timedelta(minutes=30) or seen_at > tip_dt:
                        continue
                    tid = tmap.get(_norm_key(str(sub.team)))
                    if tid is None:
                        continue
                    key = (gid, tid)
                    if key in best_pub and pub <= best_pub[key]:
                        continue
                    best_pub[key] = pub
                    plist = [
                        (pid, str(pl.status or "").lower())
                        for pl in sub.players
                        if str(pl.status or "").lower() in ("out", "doubtful", "available")
                        for pid in (_resolve(pl.name),)
                        if pid is not None
                    ]
                    best_players[key] = plist
            parts.append(
                pd.DataFrame(
                    [
                        {"game": int(g), "team_id": t, "player_id": pid, "t0_status": st}
                        for (g, t), plist in best_players.items()
                        for (pid, st) in plist
                    ],
                    columns=["game", "team_id", "player_id", "t0_status"],
                )
            )

        if injury_quarters is not None and injury_quarters.exists():
            gc_rows = db.execute(
                f"SELECT lpad(game_id::VARCHAR, 10, '0') AS game_id, CAST(game_date AS DATE)::VARCHAR AS gd, "
                f"CAST(team_id AS BIGINT) AS team_id FROM '{upstream}/game_context.parquet' WHERE season = 2026"
            ).fetchall()
            gd_tid_to_game = {
                (str(gd)[:10], int(tid)): (str(gid), tips_27[str(gid)])
                for gid, gd, tid in gc_rows
                if str(gid) in tips_27
            }
            best_pub_q: dict[tuple[str, int], datetime] = {}
            best_pl_q: dict[tuple[str, int], list[tuple[int, str]]] = {}
            for rfile in sorted(injury_quarters.glob("*/*/receipt.json")):
                pdf_p = rfile.parent / "report.pdf"
                if not pdf_p.exists():
                    continue
                rec = json.loads(rfile.read_text())
                pub = datetime.fromisoformat(rec["published_at"])
                ret = datetime.fromisoformat(rec["retrieved_at"])
                seen_q = max(pub, ret)
                for sub in parse_pages(_pages(pdf_p.read_bytes()), pub):
                    if sub.status not in ("reported", "no_injuries"):
                        continue
                    tid = tmap.get(_norm_key(str(sub.team)))
                    if tid is None:
                        continue
                    hit = gd_tid_to_game.get((sub.game_date.isoformat(), tid))
                    if hit is None:
                        continue
                    gid, tip_dt = hit
                    if seen_q <= tip_dt - timedelta(minutes=30) or seen_q > tip_dt:
                        continue
                    key = (gid, tid)
                    if key in best_pub_q and pub <= best_pub_q[key]:
                        continue
                    best_pub_q[key] = pub
                    best_pl_q[key] = [
                        (pid, str(pl.status or "").lower())
                        for pl in sub.players
                        if str(pl.status or "").lower() in ("out", "doubtful", "available")
                        for pid in (_resolve(pl.name),)
                        if pid is not None
                    ]
            parts.append(
                pd.DataFrame(
                    [
                        {"game": int(g), "team_id": t, "player_id": pid, "t0_status": st}
                        for (g, t), plist in best_pl_q.items()
                        for (pid, st) in plist
                    ],
                    columns=["game", "team_id", "player_id", "t0_status"],
                )
            )

        if lineups is not None and lineups.exists():
            et_tz = ZoneInfo("America/New_York")
            l_rows: list[dict[str, Any]] = []
            for lp in sorted(lineups.glob("202*-*.json")):
                d = json.loads(lp.read_text())
                if not isinstance(d, dict) or "games" not in d:
                    continue
                stamps = d.get("stamps", {})
                for role_key, role_val in (("games", "starter"), ("inactive", "inactive")):
                    for gid_str, tdict in d.get(role_key, {}).items():
                        if gid_str not in tips_27:
                            continue
                        tip_dt = tips_27[gid_str]
                        for tid_str, pids in tdict.items():
                            st_list = stamps.get(gid_str, {}).get(tid_str, [])
                            if not st_list:
                                continue
                            st_dt = datetime.fromisoformat(str(st_list[-1]))
                            if st_dt.tzinfo is None:
                                st_dt = st_dt.replace(tzinfo=et_tz)
                            if st_dt > tip_dt:
                                continue
                            for pid in pids:
                                l_rows.append(
                                    {
                                        "game": int(gid_str),
                                        "team_id": int(tid_str),
                                        "player_id": int(pid),
                                        "lu_role": role_val,
                                    }
                                )
            t0_lineups_df = pd.DataFrame(
                l_rows, columns=["game", "team_id", "player_id", "lu_role"]
            ).drop_duplicates(["game", "team_id", "player_id"], keep="last")

    t0_status_df = pd.concat(parts, ignore_index=True).drop_duplicates(
        ["game", "team_id", "player_id"], keep="last"
    )
    return t0_status_df, t0_lineups_df


def prepare_eval_context(
    *,
    phase: EvalPhase = "dev",
    max_season_end: int = MAX_DEV_SEASON_END,
    upstream_dir: Path = DEFAULT_UPSTREAM_DIR,
    repo_root: Path = REPO_ROOT,
    cache_path: Path | None = None,
    use_t0_feeds: bool = True,
) -> PrismV3EvalContext:
    """Build (or load cached) strictly holdout-guarded Neon ``minutes_v3_t0`` + ``game_context``."""
    require_admissible_season(max_season_end, phase=phase)
    gc_max_s = max_season_end - 1

    with duckdb.connect(config={"threads": 4}) as db:
        gc = db.execute(f"""
            WITH g AS (
                SELECT game_id::BIGINT AS game, season + 1 AS season_end, game_date::DATE AS gd,
                       team_id::BIGINT AS team_id, designated_home::BOOL AS home,
                       coalesce(neutral_site, false)::INT AS neutral,
                       coalesce(covid_era, false)::INT AS covid,
                       coalesce(b2b, false)::INT AS b2b,
                       coalesce(rest_days, 2)::DOUBLE AS rest_days,
                       coalesce(denver_or_salt_lake, false)::INT AS alt,
                       coalesce(eliminated_by_wins_bound, false)::INT AS elim
                FROM '{upstream_dir}/game_context.parquet' WHERE season BETWEEN 2019 AND {gc_max_s}
            ),
            y AS (
                SELECT l.game_id::BIGINT AS game,
                       sum(CASE WHEN g.home THEN l.pts ELSE -l.pts END)::DOUBLE AS y
                FROM '{upstream_dir}/logs_2027.parquet' l
                JOIN g ON g.game = l.game_id::BIGINT AND g.team_id = l.team_id::BIGINT
                WHERE l.season_end BETWEEN 2020 AND {max_season_end}
                GROUP BY 1
            )
            SELECT h.game, h.season_end, h.gd, h.team_id AS home_id, a.team_id AS away_id,
                   1 - h.neutral AS court,
                   (1 - h.neutral) * (1 - h.covid) AS court_clean,
                   (1 - h.neutral) * h.covid AS court_covid,
                   a.b2b - h.b2b AS b2b_diff,
                   h.b2b::DOUBLE AS hb2b, a.b2b::DOUBLE AS ab2b,
                   least(h.rest_days, 4) - least(a.rest_days, 4) AS rest_diff,
                   h.alt * (1 - h.neutral) AS home_alt,
                   a.elim - h.elim AS elim_diff, y.y
            FROM g h JOIN g a ON a.game = h.game AND NOT a.home JOIN y ON y.game = h.game WHERE h.home
        """).df()

        if cache_path is not None and cache_path.exists():
            mins_scored = pd.read_parquet(cache_path)
            if int(mins_scored["season_end"].max()) == max_season_end:
                t0_sum = {
                    "newly_downgraded": int(mins_scored["t0_newly_downgraded"].sum()),
                    "newly_upgraded": int(mins_scored["t0_newly_upgraded"].sum()),
                    "confirmed_starters": int(mins_scored["t0_confirmed_starters"].sum()),
                    "confirmed_inactives": int(mins_scored["t0_confirmed_inactives"].sum()),
                }
                return PrismV3EvalContext(phase, max_season_end, mins_scored, gc, t0_sum)

        logs = db.execute(f"""
            SELECT season_end, game_id::BIGINT AS game, game_date::DATE AS game_date,
                   player_id::BIGINT AS player_id, is_playoffs, m::DOUBLE AS m
            FROM '{upstream_dir}/logs_2027.parquet'
            WHERE season_end BETWEEN 2015 AND {max_season_end} AND m > 0
            ORDER BY game_date, game_id
        """).df()
        cur_df, prior_df = ege.build_causal_player_mpg_history(
            logs, min_target_season=2017, max_target_season=max_season_end
        )

        avail_min_cols = {
            str(r[0])
            for r in db.execute(
                f"DESCRIBE SELECT * FROM '{upstream_dir}/minutes_v2_2027.parquet'"
            ).fetchall()
        }
        extra_sel = [c for c in ege.EXTRA_T30_MINUTES_V3_FEATURES if c in avail_min_cols]
        extra_sql = (", " + ", ".join(f"m.{c}" for c in extra_sel)) if extra_sel else ""
        mins = db.execute(f"""
            WITH tg AS (
                SELECT season_end, team_id::BIGINT AS team_id, game_id::BIGINT AS game,
                       row_number() OVER (PARTITION BY season_end, team_id ORDER BY game_date, game_id) AS team_gnum
                FROM (SELECT DISTINCT season_end, team_id, game_id, game_date
                      FROM '{upstream_dir}/minutes_v2_2027.parquet'
                      WHERE season_end BETWEEN 2017 AND {max_season_end})
            )
            SELECT m.season_end, m.game_id::BIGINT AS game, m.game_date::DATE AS gd,
                   m.team_id::BIGINT AS team_id, m.player_id::BIGINT AS player_id,
                   tg.team_gnum, m.is_playoffs::INT AS is_po,
                   m.coach_top5, m.coach_top7, m.shared_min,
                   m.p_play, m.cond_min, m.p_start, m.min_t30,
                   m.actual_min, m.actual_played,
                   m.st_out, m.st_doubtful, m.st_questionable, m.has_report{extra_sql}
            FROM '{upstream_dir}/minutes_v2_2027.parquet' m
            JOIN tg ON tg.season_end = m.season_end AND tg.team_id = m.team_id AND tg.game = m.game_id
            WHERE m.season_end BETWEEN 2017 AND {max_season_end}
        """).df()
        mins["day"] = (pd.to_datetime(mins["gd"]) - pd.Timestamp("1990-01-01")).dt.days.astype(
            np.int64
        )

        apex_daily = db.execute(f"""
            SELECT player_id::BIGINT AS player_id,
                   date_diff('day', DATE '1990-01-01', game_date::DATE)::BIGINT AS day,
                   o_rating::DOUBLE AS apex_o, d_rating::DOUBLE AS apex_d
            FROM '{upstream_dir}/ratings_apex_daily_2027.parquet'
            WHERE season_end BETWEEN 2017 AND {max_season_end}
        """).df()

        pos_parts = [
            f"SELECT CAST(player_id AS BIGINT) AS player_id, "
            f"CASE WHEN UPPER(COALESCE(position, '')) IN ('C', 'C-F', 'F-C') THEN 2 "
            f"WHEN UPPER(COALESCE(position, '')) IN ('G', 'PG', 'SG') THEN 0 ELSE 1 END AS pos_g "
            f"FROM '{repo_root}/data/processed/nba-enrich-v2/player_index.parquet' WHERE player_id IS NOT NULL"
        ]
        newcomers_players = repo_root / "data/processed/m15-newcomers-2027-v1/players.parquet"
        if newcomers_players.exists() and max_season_end >= 2027:
            pos_parts.append(
                f"SELECT CAST(player_id AS BIGINT) AS player_id, "
                f"CASE WHEN UPPER(COALESCE(position, '')) IN ('C', 'C-F', 'F-C') THEN 2 "
                f"WHEN UPPER(COALESCE(position, '')) IN ('G', 'PG', 'SG') THEN 0 ELSE 1 END AS pos_g "
                f"FROM '{newcomers_players}' WHERE player_id IS NOT NULL"
            )
        pos_df = db.execute(" UNION ALL ".join(pos_parts)).df().drop_duplicates("player_id")
        panel = ege.attach_minutes_v3_features(mins, cur_df, prior_df, apex_daily, pos_df=pos_df)

        t0_late: pd.DataFrame | None = None
        t0_lineups: pd.DataFrame | None = None
        if use_t0_feeds:
            t0_late, t0_lineups = _load_t0_late_feeds(
                db,
                repo_root,
                upstream_dir,
                max_season_end,
                snapshots=DEFAULT_SNAPSHOTS_DIR if max_season_end >= 2027 else None,
                injury_quarters=DEFAULT_INJURY_QUARTERS_DIR if max_season_end >= 2027 else None,
                lineups=DEFAULT_LINEUPS_DIR if max_season_end >= 2027 else None,
            )

        mins_scored = ege.fit_predict_minutes_v3(
            panel,
            eval_seasons=range(2020, max_season_end + 1),
            t0_late_scratches=t0_late,
            t0_lineups=t0_lineups,
        )
        mins_keep = mins_scored[mins_scored["season_end"] >= 2020].copy()
        if cache_path is not None:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            mins_keep.to_parquet(cache_path, index=False)

    t0_sum = {
        "newly_downgraded": int(mins_keep["t0_newly_downgraded"].sum()),
        "newly_upgraded": int(mins_keep["t0_newly_upgraded"].sum()),
        "confirmed_starters": int(mins_keep["t0_confirmed_starters"].sum()),
        "confirmed_inactives": int(mins_keep["t0_confirmed_inactives"].sum()),
    }
    return PrismV3EvalContext(phase, max_season_end, mins_keep, gc, t0_sum)


def build_game_table(
    ctx: PrismV3EvalContext,
    ratings: pd.DataFrame,
    *,
    min_col: str = "min_v3_t0",
    o_col: str = "off",
    d_col: str = "def",
    tolerance_days: int = 14,
) -> tuple[pd.DataFrame, float]:
    """Attach daily ratings to ``ctx.mins_panel`` and aggregate to game level."""
    require_admissible_season(ctx.max_season_end, phase=ctx.phase)
    need_cols = ["player_id", "day", o_col, d_col]
    for sc in SKILL_FALLBACKS:
        if sc in ratings.columns:
            need_cols.append(sc)
    rat = (
        ratings[need_cols]
        .rename(columns={o_col: "o", d_col: "d"})
        .drop_duplicates(["player_id", "day"])
        .copy()
    )
    rat["day"] = rat["day"].astype(np.int64)
    rat["player_id"] = rat["player_id"].astype(np.int64)

    m = pd.merge_asof(
        ctx.mins_panel.sort_values("day").reset_index(drop=True),
        rat.sort_values("day"),
        on="day",
        by="player_id",
        direction="backward",
        tolerance=tolerance_days,
    )
    miss_share = float(m.loc[m["o"].isna(), min_col].sum() / max(float(m[min_col].sum()), 1.0))
    m["o"] = m["o"].fillna(-1.8)
    m["d"] = m["d"].fillna(-0.4)
    m["tot"] = m["o"] + m["d"]
    for sc, fb in SKILL_FALLBACKS.items():
        if sc in m.columns:
            m[sc] = m[sc].fillna(fb)
        else:
            m[sc] = fb
    m = m.merge(ctx.game_context[["game", "home_id"]], on="game", how="inner")
    m["sign"] = np.where(m["team_id"] == m["home_id"], 1.0, -1.0)
    w = m["sign"] * m[min_col].fillna(0.0) / 48.0
    tmp = (
        pd.DataFrame(
            {
                "game": m["game"],
                "tot_diff": w * m["tot"],
                "o_diff": w * m["o"],
                "d_diff": w * m["d"],
                "s_usg": w * m["p_usg"],
                "s_tov": w * m["p_tov_100"],
                "s_3pa": w * m["p_fg3a_100"],
            }
        )
        .groupby("game", as_index=False)
        .sum()
    )
    g = (
        ctx.game_context.merge(tmp, on="game", how="inner")
        .sort_values(["season_end", "gd", "game"])
        .reset_index(drop=True)
    )
    g["team_resid"] = ege.compute_causal_team_residual(g, prior_k=22.0, decay=0.96)
    g["causal_hca"] = ege.compute_causal_hca(g)
    return g, miss_share


def score_ratings_on_engine(
    ctx: PrismV3EvalContext,
    ratings: pd.DataFrame,
    eval_seasons: Sequence[int],
    *,
    min_col: str = "min_v3_t0",
    o_col: str = "off",
    d_col: str = "def",
    extra_ridge: float | None = None,
    min_train_season: int = 2020,
) -> dict[str, Any]:
    """Select standardized ridge strictly on 2022-24 DEV (when None) and score ``eval_seasons``."""
    for es in eval_seasons:
        require_admissible_season(int(es), phase=ctx.phase)
    g, miss_share = build_game_table(ctx, ratings, min_col=min_col, o_col=o_col, d_col=d_col)

    dev_seasons = [s for s in (2022, 2023, 2024) if s <= ctx.max_season_end]
    dev_grid_scores: dict[str, float] = {}
    if extra_ridge is None:
        best_lam = DEV_RIDGE_GRID[0]
        best_r = float("inf")
        dev_mask = g["season_end"].isin(dev_seasons).to_numpy()
        for lam in DEV_RIDGE_GRID:
            p_d, _ = ege.fit_predict_game_margin(
                g,
                eval_seasons=dev_seasons,
                core_cols=ege.GAME_ENGINE_CORE_COLS,
                extra_cols=ege.GAME_ENGINE_EXTRA_COLS,
                extra_ridge=lam,
                min_train_season=min_train_season,
            )
            r_d = ege.rmse(g.loc[dev_mask, "y"].to_numpy(dtype=np.float64), p_d[dev_mask])
            dev_grid_scores[str(lam)] = round(r_d, 4)
            if r_d < best_r:
                best_r = r_d
                best_lam = lam
        chosen_ridge = best_lam
    else:
        chosen_ridge = float(extra_ridge)

    preds, weights = ege.fit_predict_game_margin(
        g,
        eval_seasons=eval_seasons,
        core_cols=ege.GAME_ENGINE_CORE_COLS,
        extra_cols=ege.GAME_ENGINE_EXTRA_COLS,
        extra_ridge=chosen_ridge,
        min_train_season=min_train_season,
    )
    out_df = g[["game", "season_end", "gd", "y", "o_diff", "d_diff"]].copy()
    out_df["pred"] = preds
    ev_df = out_df[out_df["season_end"].isin(eval_seasons) & out_df["pred"].notna()].copy()
    per_season = {
        int(s): round(ege.rmse(z["y"].to_numpy(np.float64), z["pred"].to_numpy(np.float64)), 4)
        for s, z in ev_df.groupby("season_end")
    }
    pooled = round(ege.rmse(ev_df["y"].to_numpy(np.float64), ev_df["pred"].to_numpy(np.float64)), 4)
    return {
        "pooled_rmse": pooled,
        "games": int(len(ev_df)),
        "by_season": per_season,
        "selected_ridge": chosen_ridge,
        "dev_ridge_grid": dev_grid_scores,
        "missing_min_share": round(miss_share, 5),
        "weights": weights,
        "preds": ev_df,
    }
