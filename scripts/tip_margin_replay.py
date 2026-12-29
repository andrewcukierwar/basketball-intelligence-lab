"""Generate the private #1029 forecast ledger, without loading prices."""

from __future__ import annotations

import argparse
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd  # type: ignore[import-untyped]

from bil.models.tip_margin import replay, rotation_delta


def calendar(db: duckdb.DuckDBPyConnection, build: Path, end: int) -> pd.DataFrame:
    archive = Path(str(build) + "-replay")
    games = db.execute(
        """
        WITH shooting AS (
            SELECT game_id, team_id, sum(3*(fg3m-.36*fg3a)) AS three, sum(ftm-.77*fta) AS ft
            FROM read_parquet(?) WHERE season_end BETWEEN 2013 AND ? AND NOT is_playoffs
            GROUP BY ALL
        ), sides AS (
            SELECT s,g,t,d,hm,pts,neutral,covid,back,rest,altitude,three,ft
            FROM read_parquet(?) c LEFT JOIN shooting b ON c.g=b.game_id AND c.t=b.team_id
            WHERE s BETWEEN 2013 AND ? AND NOT po
        )
        SELECT s AS year, d AS day, lpad(g::varchar,10,'0') AS game_id,
               a.t AS home, b.t AS away, a.pts-b.pts AS margin,
               a.three-b.three AS three, a.ft-b.ft AS ft,
               (1-a.neutral)*(2.6-1.2*a.covid)+1.45*(b.back-a.back)
                 +.23*greatest(-3,least(3,a.rest-b.rest))+.5*a.altitude AS schedule,
               h2_margin AS h2, v1_margin AS v1
        FROM sides a JOIN sides b USING(g,s,d)
        LEFT JOIN read_parquet(?) f ON g=f.game_id AND s=f.season_end AND d=f.game_date
            AND a.t=f.home_team_id AND b.t=f.away_team_id AND NOT f.is_playoffs
        WHERE a.hm AND NOT b.hm
    """,
        [
            str(build / "logs_2027.parquet"),
            end,
            str(archive / "apex_v3_calendar_2027.parquet"),
            end,
            str(archive / "apex_v3_forecasts_2027.parquet"),
        ],
    ).df()
    expected = {y: {2013: 1229, 2020: 1059, 2021: 1080}.get(y, 1230) for y in range(2013, end + 1)}
    if games.groupby("year").size().to_dict() != expected or games.game_id.duplicated().any():
        raise ValueError("calendar coverage")
    if not games.h2.notna().equals(games.year.ge(2016)):
        raise ValueError("H2 coverage")
    expected_v1 = {y: (1225 if y >= 2025 else n) for y, n in expected.items() if y >= 2019}
    if games[games.v1.notna()].groupby("year").size().to_dict() != expected_v1:
        raise ValueError("JALEN coverage")
    return games


def revisions(db: duckdb.DuckDBPyConnection) -> pd.DataFrame:
    """Pick the last reported *list* per side in each window before matching names."""
    return db.execute("""
        WITH reports AS (
            SELECT game_id,team_id,source,published_at,
                   published_at>tip-interval '30 minutes' AS late
            FROM tips JOIN submissions USING(game_id,team_id)
            WHERE state='reported' AND published_at<tip
            QUALIFY row_number() OVER (PARTITION BY game_id,team_id,late
                ORDER BY published_at DESC, (source='official_pdf') DESC)=1
        ), statuses AS (
            SELECT game_id,team_id,player_id,late,status
            FROM reports JOIN players USING(game_id,team_id,source,published_at)
            WHERE player_id IS NOT NULL
        )
        SELECT l.game_id,l.team_id,l.player_id,l.status
        FROM statuses l LEFT JOIN statuses e ON l.game_id=e.game_id AND l.team_id=e.team_id
            AND l.player_id=e.player_id AND NOT e.late
        WHERE l.late AND l.status IN ('out','available') AND l.status IS DISTINCT FROM e.status
        ORDER BY 1,2,3
    """).df()


def updates(
    db: duckdb.DuckDBPyConnection, data: Path, build: Path, games: pd.DataFrame, end: int
) -> pd.Series:
    db.register("games", games[["game_id", "year", "day", "home", "away"]])
    # The archived H2 injury cutoff used ESPN first, including a few stale
    # postponed dates. Never let that cutoff reach the earlier scheduled tip.
    raw = data / "raw/m12-sdv"
    years = range(2019, end + 1)
    db.execute(
        """CREATE TEMP TABLE clocks AS
        WITH espn AS (
            SELECT nba_game_id AS game_id, min(start_date::timestamptz) AS origin
            FROM read_parquet(?) cw JOIN read_parquet(?) e
            ON cw.espn_game_id::bigint=e.game_id::bigint GROUP BY 1
        )
        SELECT g.game_id, home,away, least(tip_utc::timestamptz,
            CASE WHEN (origin AT TIME ZONE 'America/New_York')::date=g.day THEN origin END) AS tip,
            coalesce(origin,tip_utc::timestamptz)-interval '30 minutes' AS cutoff
        FROM games g JOIN read_parquet(?) USING(game_id) LEFT JOIN espn USING(game_id)
        WHERE g.year BETWEEN 2019 AND ? AND g.year=season_end
            AND (tip_utc::timestamptz AT TIME ZONE 'America/New_York')::date=g.day
        """,
        [
            [str(raw / f"crosswalk/nba_schedule_crosswalk_{y}.parquet") for y in years],
            [str(raw / f"espn/nba_schedule_{y}.parquet") for y in years],
            str(data / "raw/stats-mirror-936-v3/schedule.parquet"),
            end,
        ],
    )
    n, unique = db.sql("SELECT count(*),count(distinct game_id) FROM clocks").fetchall()[0]
    if n != unique or n != games.year.ge(2019).sum():
        raise ValueError("missing or duplicated scheduled tips")
    db.execute("""CREATE TEMP TABLE tips AS SELECT game_id, unnest([home,away]) AS team_id,
        tip FROM clocks WHERE cutoff<tip""")
    unsafe = db.sql("SELECT game_id FROM clocks WHERE cutoff>=tip").df()
    print("Team-only clock fallbacks:", sorted(unsafe.game_id))
    games.loc[games.game_id.isin(unsafe.game_id), ["h2", "v1"]] = np.nan
    for table in ("submissions", "players"):
        db.read_parquet(str(data / f"processed/injury-unified-v1/{table}.parquet")).filter(
            f"season_end BETWEEN 2019 AND {end}"
        ).create_view(table)
    news = revisions(db)
    if news.duplicated(["game_id", "team_id", "player_id"]).any():
        raise ValueError("ambiguous availability")
    db.register("news", news)
    sides = db.execute(
        """
        SELECT m.game_id,m.team_id,m.player_id,m.p_play,m.cond_min,m.min_t30,r.net_rating,
            coalesce(n.status,'') AS status
        FROM read_parquet(?) m JOIN (SELECT DISTINCT game_id, team_id FROM news) USING(game_id,team_id)
        LEFT JOIN news n USING(game_id,team_id,player_id)
        LEFT JOIN read_parquet(?) r USING(season_end,game_date,player_id)
        WHERE m.season_end BETWEEN 2019 AND ? AND NOT m.is_playoffs
        ORDER BY 1,2,3
    """,
        [
            str(build / "minutes_v2_2027.parquet"),
            str(build / "ratings_apex_daily_2027.parquet"),
            end,
        ],
    ).df()
    print(f"{len(news)} explicit late changes; {sum(sides.status != '')} in candidate pool")
    result = pd.Series(0.0, index=games.index)
    positions = dict(zip(games.game_id, games.index, strict=True))
    for (game, team), side in sides.groupby(["game_id", "team_id"]):
        i = positions[game]
        result[i] += (1 if games.at[i, "home"] == team else -1) * rotation_delta(side)
    return result


def run(data: Path, build: Path, output: Path, end: int) -> None:
    with duckdb.connect() as db:
        games = calendar(db, build, end)
        games["delta"] = updates(db, data, build, games, end)
    pred = replay(games).query("year>=2015")
    cols = ["team", "reference", "prior", "candidate"]
    keep = ["year", "day", "game_id", "margin", "delta", *cols]
    pred[keep].to_csv(output, index=False, mode="x")
    print(np.sqrt(pred[cols].sub(pred.margin, axis=0).pow(2).groupby(pred.year).mean()))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("data", "build", "output"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--end", choices=(2024, 2026), type=int, default=2024)
    run(**vars(parser.parse_args()))
