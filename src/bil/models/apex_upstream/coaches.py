"""As-of head coaches for minutes and the unchanged APEX H4 calendar."""

from __future__ import annotations

import json
import shutil
import tempfile
from datetime import UTC, date, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.request import urlopen
from zoneinfo import ZoneInfo

import duckdb

from bil.data.mirror_capture import sha256_path

from .config import CONTEXT, RAW, V4, BuildConfig

URL = "https://github.com/sportsdataverse/sportsdataverse-data/releases/download/nba_stats_coaches/coaches_2027.parquet"
ET = ZoneInfo("America/New_York")


def read_roster(path: Path) -> dict[int, int]:
    with duckdb.connect() as con:
        rows = con.execute(
            """SELECT team_id, coach_id FROM read_parquet(?)
               WHERE season = 2027 AND coach_type IN ('Head Coach','Interim Head Coach')""",
            [str(path)],
        ).fetchall()
    coaches = dict(rows)
    if (
        len(rows) != 30
        or set(coaches) != set(range(1610612737, 1610612767))
        or len(set(coaches.values())) != 30
        or any(not c or c <= 0 for c in coaches.values())
    ):
        raise ValueError("Expected exactly one head or interim coach per NBA team")
    return coaches


def capture(cache: Path) -> None:
    """Save each published vintage once. Never relabel older games from a newer roster."""
    cache.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=cache) as temp:
        path = Path(temp) / "coaches.parquet"
        with urlopen(URL, timeout=30) as response, path.open("wb") as dest:
            published = parsedate_to_datetime(response.headers["Last-Modified"]).astimezone(UTC)
            if published > datetime.now(UTC):
                raise ValueError("Future coach publication")
            shutil.copyfileobj(response, dest)
        read_roster(path)
        digest = sha256_path(path)
        target = cache / published.strftime("%Y%m%dT%H%M%SZ")
        if target.exists():
            if sha256_path(target / path.name) != digest:
                raise ValueError("Conflicting coach releases at the same timestamp")
            return
        (path.parent / "source.json").write_text(
            json.dumps(
                {
                    "url": URL,
                    "published": published.isoformat(),
                    "sha256": digest,
                    "retrieved": datetime.now(UTC).isoformat(),
                },
                indent=2,
            )
        )
        path.parent.rename(target)


def roster_history(cache: Path, day: date) -> tuple[list[tuple[date, int, int]], dict[str, str]]:
    rows: list[tuple[date, int, int]] = []
    sources: dict[str, str] = {}
    for source in sorted(cache.glob("????????T??????Z/source.json")):
        meta = json.loads(source.read_text())
        stamp = datetime.fromisoformat(meta["published"])
        path = source.parent / "coaches.parquet"
        if (
            stamp.tzinfo is None
            or source.parent.name != stamp.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
            or meta["url"] != URL
            or sha256_path(path) != meta["sha256"]
        ):
            raise ValueError(f"Invalid coach receipt {source}")
        known = stamp.astimezone(ET).date()
        if known < day:
            sources[stamp.isoformat()] = meta["sha256"]
            rows.extend((known, t, c) for t, c in read_roster(path).items())
    if not sources:
        raise ValueError("Need a coach snapshot published before target ET date")
    return rows, sources


def prepare_context(cfg: BuildConfig, cache: Path) -> dict[str, object]:
    # Runner reads only these files. Keep the source JALEN refresh and v4 pin untouched.
    view = cfg.out / "refresh"
    for rel in (
        Path("season/extension.json"),
        RAW / "player_game_logs.parquet",
        RAW / "team_game_logs.parquet",
        Path("joint.json"),
    ):
        (view / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(cfg.refresh / rel, view / rel)
    (view / CONTEXT).parent.mkdir(parents=True, exist_ok=True)
    rows, sources = roster_history(cache, cfg.day)
    with duckdb.connect() as con:
        con.execute("CREATE TABLE coaches(known DATE, t BIGINT, c BIGINT)")
        con.executemany("INSERT INTO coaches VALUES (?, ?, ?)", rows)
        con.execute(
            """
        CREATE TABLE ctx AS
        WITH all_games AS (
          SELECT *, 1 AS priority FROM read_parquet(?)
          UNION ALL BY NAME SELECT *, 2 AS priority FROM read_parquet(?)
        ), games AS (
          SELECT * FROM all_games WHERE game_date <= ? AND season <= 2026
            AND (game_id LIKE '002%' OR (season < 2026 AND game_id LIKE '004%'))
          QUALIFY row_number() OVER (PARTITION BY game_id,team_id ORDER BY priority) = 1
        )
        SELECT g.* EXCLUDE (priority, head_coach_id),
               coalesce(g.head_coach_id, c.c::VARCHAR) AS head_coach_id,
               CASE WHEN g.head_coach_id IS NOT NULL THEN if(priority=1,'v4','live')
                    WHEN c.c IS NOT NULL THEN 'roster' ELSE 'missing' END AS apex_coach_source,
               c.known AS roster_date
        FROM games g ASOF LEFT JOIN (
          SELECT known,t,last(c ORDER BY rowid) AS c FROM coaches GROUP BY known,t
        ) c ON g.team_id=c.t AND g.game_date > c.known
        """,
            [str(cfg.root / V4), str(cfg.refresh / CONTEXT), cfg.day],
        )
        if con.execute("""SELECT 1 FROM ctx WHERE try_cast(head_coach_id AS BIGINT) <= 0
            OR (head_coach_id IS NOT NULL AND try_cast(head_coach_id AS BIGINT) IS NULL)
            UNION ALL SELECT 1 FROM ctx GROUP BY game_id HAVING count(*)<>2 OR countif(designated_home)<>1
            """).fetchone():
            raise ValueError("Invalid coach or context pair")
        con.table("ctx").write_parquet(str(view / CONTEXT))
        con.sql("""SELECT * EXCLUDE(head_coach_id), last_value(head_coach_id IGNORE NULLS)
                OVER (PARTITION BY team_id ORDER BY game_date,game_id ROWS BETWEEN
                UNBOUNDED PRECEDING AND CURRENT ROW) AS head_coach_id
                FROM ctx ORDER BY game_date, game_id, team_id""").write_parquet(str(cfg.context))
        counts = con.execute(
            """SELECT apex_coach_source, count(*) FROM ctx WHERE season=2026 GROUP BY 1"""
        ).fetchall()
    return {"rosters": sources, "coach_sources_2027": dict(counts)}
