"""One pregame injury ledger for 2018-19 to 2025-26 (#937).

    python -m bil.data.injury_unified --output NEW

2021-22 onward comes from the league's own PDFs (#669). SportsDataverse rows (#748) give 2018-19 to
2020-21 and the later reports that the PDF set lacks. Some of their players have no NBA id. Most rows without an id name nobody:
they say that a team has not submitted its report. Those become ``submissions``, not players.

**Clock.** ``published_at`` is the time printed on the report, in UTC. A forecast may use a row only if
that is at or before its own time. Nothing here is chosen by what happened in the game.

**Identity (Inferred).** A name without an id is compared with every player whom the NBA listed, as
playing, inactive or on a roster, within two seasons. One match is needed. These lists were published
later, so they say who a name is and nothing about whether that player was available.
"""

from __future__ import annotations

import argparse
import json
import unicodedata
from collections import defaultdict
from pathlib import Path
from typing import Any

import duckdb

from bil.data.injury_ledger import fold_name_key, reason_severity
from bil.data.pilot_sources import sha256_file

VERSION = "injury-unified-v1"
SDV = "raw/sdv-injury-reports-748"
OFFICIAL = "processed/injury-ledger-669/full-v6"
MIRROR = "raw/stats-mirror-936-v2"
ROSTERS = "raw/player-identity-2026-11-29/sportsdataverse-rosters"
OFFICIAL_SEASONS = (2022, 2023, 2024, 2025, 2026)
SEASONS = (2019, 2020, 2021, *OFFICIAL_SEASONS)
NEAR = 2
# Reports print these under a name that no NBA list uses.
PRINTED = {
    "hilario,nene": "nene",
    "louzada silva,marcos": "didi louzada",
    "kanter,enes": "enes freedom",
    "brown,charles": "charlie brown",
}


def folded(name: str) -> str:
    """``First Last`` without accents, suffixes and punctuation. Reports print ``Last, First``."""
    plain = unicodedata.normalize("NFKD", name)
    plain = "".join(c for c in plain if not unicodedata.combining(c))
    key = plain if "," in plain else f"{plain},"
    last, _, first = fold_name_key(key.replace("-", " ")).partition(",")
    return PRINTED.get(f"{last},{first}", f"{first} {last}".strip())


def listed_players(db: duckdb.DuckDBPyConnection, data: Path) -> dict[str, dict[int, set[int]]]:
    """Folded name, then player, then the seasons in which the NBA listed that player."""
    found: dict[str, dict[int, set[int]]] = defaultdict(lambda: defaultdict(set))
    rows = db.execute(
        """
        SELECT DISTINCT player, player_id::BIGINT, season_end::INTEGER FROM read_parquet(?)
        UNION SELECT DISTINCT player, player_id::BIGINT, season_end::INTEGER FROM read_parquet(?)
        UNION SELECT DISTINCT player, player_id::BIGINT,
              regexp_extract(filename, 'rosters_(\\d+)', 1)::INTEGER
              FROM read_parquet(?, filename = true, union_by_name = true)
        """,
        [
            str(data / MIRROR / "box.parquet"),
            str(data / MIRROR / "inactive.parquet"),
            str(data / ROSTERS / "rosters_*.parquet"),
        ],
    ).fetchall()
    for name, player, season in rows:
        if name and player and season <= SEASONS[-1]:
            found[folded(name)][player].add(season)
    return found


def who(names: dict[str, dict[int, set[int]]], printed: str, season: int) -> int | None:
    """The only listed player of that name within ``NEAR`` seasons."""
    near = [
        player
        for player, seasons in names.get(folded(printed), {}).items()
        if any(abs(s - season) <= NEAR for s in seasons)
    ]
    return near[0] if len(near) == 1 else None


def build(data: Path, output: Path) -> dict[str, Any]:
    output.mkdir(parents=True)
    with duckdb.connect() as db:
        db.execute("SET threads = 4")
        db.execute("SET TimeZone = 'UTC'")
        names = listed_players(db, data)
        db.execute(
            f"""
            CREATE TABLE early AS SELECT season::INTEGER AS season_end,
                (report_datetime AT TIME ZONE 'America/New_York') AS published_at,
                game_date::DATE AS game_date, nullif(game_id, '') AS game_id, team_id::BIGINT AS team_id,
                team AS team_name, report_matchup AS matchup, nullif(trim(report_player_name, ' ,'), '') AS printed_name,
                person_id::BIGINT AS player_id, lower(current_status) AS status,
                nullif(concat_ws(' - ', nullif(category, '-'), nullif(reason, '-')), '') AS reason,
                match_method AS match
            FROM read_parquet('{data / SDV}/injury_report_*.parquet')
            WHERE season IN {SEASONS} AND team <> 'Non-NBA Team'
            """
        )
        db.execute(
            f"""
            DELETE FROM early WHERE season_end IN {OFFICIAL_SEASONS} AND published_at IN (
                SELECT publication_utc::TIMESTAMPTZ FROM read_parquet('{data / OFFICIAL}/players.parquet')
                UNION SELECT publication_utc::TIMESTAMPTZ
                FROM read_parquet('{data / OFFICIAL}/submissions.parquet'))
            """
        )
        db.create_function(  # type: ignore[call-overload]
            "severity",
            lambda reason: reason_severity(reason or ""),
            ["VARCHAR"],
            "VARCHAR",
            null_handling="special",
        )
        db.execute(
            f"""
            CREATE TABLE printed AS
            SELECT season_end, published_at, game_date, game_id, team_id, printed_name, player_id, match,
                   status, reason, 'sportsdataverse' AS source
            FROM early
            WHERE printed_name IS NOT NULL
            UNION ALL BY NAME
            SELECT CASE WHEN month(game_date::DATE) >= 8 THEN year(game_date::DATE) + 1
                        ELSE year(game_date::DATE) END::INTEGER AS season_end,
                   publication_utc::TIMESTAMPTZ AS published_at, game_date::DATE AS game_date,
                   nullif(game_id, '') AS game_id, team_id::BIGINT AS team_id, printed_name,
                   player_id::BIGINT AS player_id, match_scope AS match, lower(status) AS status,
                   reason, 'official_pdf' AS source
            FROM read_parquet('{data / OFFICIAL}/players.parquet')
            """
        )
        db.execute(f"DELETE FROM printed WHERE season_end NOT IN {SEASONS}")
        lost = db.sql(
            "SELECT DISTINCT season_end, printed_name FROM printed WHERE player_id IS NULL"
        ).fetchall()
        fixes = [(s, n, who(names, n, s)) for s, n in lost]
        db.execute("CREATE TABLE repaired (season_end INTEGER, printed_name VARCHAR, own BIGINT)")
        db.executemany("INSERT INTO repaired VALUES (?, ?, ?)", fixes)
        # The PDF set stores the tiers of its own day, before ADR-0094. Every row is classified again.
        db.execute("""
            CREATE TABLE tiers AS SELECT reason, severity(reason) AS severity
            FROM (SELECT DISTINCT reason FROM printed)
        """)
        db.execute("""
            CREATE TABLE players AS SELECT p.* REPLACE (
                coalesce(player_id, own) AS player_id,
                CASE WHEN player_id IS NULL AND own IS NOT NULL THEN 'listed_near' ELSE match END
                    AS match), severity
            FROM printed p LEFT JOIN repaired USING (season_end, printed_name)
            LEFT JOIN tiers ON tiers.reason IS NOT DISTINCT FROM p.reason
        """)
        db.execute(
            f"""
            CREATE TABLE submissions AS
            SELECT DISTINCT season_end, published_at, game_date, game_id, team_id, team_name,
                   CASE WHEN bool_or(upper(coalesce(reason, '')) LIKE '%NOT YET SUBMITTED%') OVER w
                        THEN 'not_submitted' ELSE 'reported' END AS state,
                   'sportsdataverse' AS source
            FROM early WINDOW w AS (PARTITION BY published_at, game_date, matchup, team_name)
            UNION ALL BY NAME
            SELECT CASE WHEN month(game_date::DATE) >= 8 THEN year(game_date::DATE) + 1
                        ELSE year(game_date::DATE) END::INTEGER AS season_end,
                   publication_utc::TIMESTAMPTZ AS published_at, game_date::DATE AS game_date,
                   nullif(game_id, '') AS game_id, try_cast(team_id AS BIGINT) AS team_id, team_name,
                   status AS state, 'official_pdf' AS source
            FROM read_parquet('{data / OFFICIAL}/submissions.parquet')
            """
        )
        db.execute(f"DELETE FROM submissions WHERE season_end NOT IN {SEASONS}")
        files = {}
        for table, order in (
            ("players", "published_at, game_date, team_id, printed_name, status"),
            ("submissions", "published_at, game_date, team_name, game_id"),
        ):
            path = output / f"{table}.parquet"
            db.execute(f"COPY (SELECT * FROM {table} ORDER BY {order}) TO '{path}'")
            files[path.name] = sha256_file(path)
        seasons = {
            int(r[0]): dict(
                zip(("rows", "without_id", "games", "repaired", "sdv"), r[1:], strict=True)
            )
            for r in db.sql(
                "SELECT season_end, count(*), count(*) - count(player_id), count(DISTINCT game_id), "
                "count(*) FILTER (WHERE match = 'listed_near'), "
                "count(*) FILTER (WHERE source = 'sportsdataverse') FROM players GROUP BY 1 ORDER BY 1"
            ).fetchall()
        }
        manifest = {
            "version": VERSION,
            "seasons": seasons,
            "unmatched": sorted(f"{s} {n}" for s, n, own in fixes if own is None),
            "files": files,
            "inputs": {
                str(p.relative_to(data)): sha256_file(p)
                for p in [
                    *(data / SDV / f"injury_report_{s}.parquet" for s in SEASONS),
                    data / OFFICIAL / "players.parquet",
                    data / OFFICIAL / "submissions.parquet",
                    data / MIRROR / "box.parquet",
                    data / MIRROR / "inactive.parquet",
                    *sorted((data / ROSTERS).glob("rosters_*.parquet")),
                ]
            },
        }
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


def main() -> None:
    cli = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    cli.add_argument("--data", type=Path, default=Path("data"))
    cli.add_argument("--output", type=Path, required=True)
    args = cli.parse_args()
    made = build(args.data, args.output)
    print(json.dumps({"seasons": made["seasons"], "unmatched": made["unmatched"]}))


if __name__ == "__main__":
    main()
