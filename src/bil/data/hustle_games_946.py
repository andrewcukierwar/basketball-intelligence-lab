"""Hustle box scores by game, joined to the tracking box scores of #672 (#946).

    python -m bil.data.hustle_games_946 HUSTLE BOX SEASONS TRACKING OUT

``HUSTLE``, ``BOX`` and ``SEASONS`` (schedule, season hustle) are folders built by ``bil.data.stats_mirror``; ``TRACKING`` is the
``player_game.parquet`` of ``bil.data.boxscore_tracking``. ``OUT/player_game.parquet`` has its columns, with
``hus_*`` filled, and rows for games that have no tracking.

**No row.** The NBA leaves out a player without a single event. Such a player gets zeros and ``hus_no_row``.
**Not recorded.** Where both teams together have 0 in a category that no real game lacks, it was not
recorded: the values are null, never 0.

**Clock.** The files were first published on December 25, 2026, so for any earlier game this is what the
NBA serves today. Use a game's row only for later games.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import duckdb

from bil.data import stats_mirror as sm
from bil.data.pilot_sources import sha256_file, utc_now, write_json

VERSION = "hustle-games-946-v1"
#: Feed column -> column of the #672 table
COLUMNS = {
    "pts": "points", "contested_shots": "contested_shots", "contested_shots_2pt": "contested_shots_2pt",
    "contested_shots_3pt": "contested_shots_3pt", "deflections": "deflections", "charges_drawn": "charges_drawn",
    "screen_assists": "screen_assists", "screen_ast_pts": "screen_assist_points",
    "off_loose_balls_recovered": "loose_balls_recovered_offensive",
    "def_loose_balls_recovered": "loose_balls_recovered_defensive",
    "loose_balls_recovered": "loose_balls_recovered_total", "off_boxouts": "offensive_box_outs",
    "def_boxouts": "defensive_box_outs", "box_out_player_team_rebs": "box_out_player_team_rebounds",
    "box_out_player_rebs": "box_out_player_rebounds", "box_outs": "box_outs",
}  # fmt: skip
#: What a category is not recorded without: 0 for both teams together in the first means null in all
GROUPS = {
    "contested_shots": ("contested_shots", "contested_shots_2pt", "contested_shots_3pt", "charges_drawn"),
    "deflections": ("deflections",),
    "screen_assists": ("screen_assists", "screen_ast_pts"),
    "loose_balls_recovered": ("loose_balls_recovered",),
    "off_loose_balls_recovered + def_loose_balls_recovered": (
        "off_loose_balls_recovered", "def_loose_balls_recovered",
    ),
    "box_outs": ("off_boxouts", "def_boxouts", "box_out_player_team_rebs", "box_out_player_rebs", "box_outs"),
}  # fmt: skip
SECONDS = 1


class HustleError(ValueError):
    """The tables do not fit together."""


def prepare(db: duckdb.DuckDBPyConnection, hustle: str, box: str, schedule: str) -> None:
    """``filled``: one row per player who played in a game with a hustle box score."""
    if twice := db.execute(f"SELECT game_id, player_id FROM {hustle} GROUP BY ALL HAVING count(*) > 1").fetchall():  # noqa: E501, S608  # fmt: skip
        raise HustleError(f"players listed twice: {twice[:3]}")
    checks = ", ".join(f"sum({k}) > 0 AS g{i}" for i, k in enumerate(GROUPS))
    group = {c: f"g{i}" for i, columns in enumerate(GROUPS.values()) for c in columns}
    values = ", ".join(
        (f"CASE WHEN {group[c]} THEN coalesce(h.{c}, 0) END" if c in group else "b.points")
        + f"::DOUBLE AS hus_{name}"
        for c, name in COLUMNS.items()
    )
    db.execute(f"""CREATE TABLE filled AS
        WITH had AS (SELECT game_id, {checks} FROM {hustle} GROUP BY 1),
        played AS (
            SELECT game_id, team_id, player_id, points, played_ms FROM {box} WHERE played_ms > 0
        )
        SELECT b.game_id, b.player_id AS person_id, b.team_id,
            CASE WHEN b.team_id = s.home_team_id THEN s.away_team_id ELSE s.home_team_id END AS opponent_team_id,
            b.team_id = s.home_team_id AS is_home, s.game_date::DATE AS game_date,
            h.player_id IS NULL AS hus_no_row, (b.played_ms // 1000)::BIGINT AS hus_seconds, {values}
        FROM played b JOIN had USING (game_id) JOIN {schedule} s USING (game_id)
        LEFT JOIN {hustle} h USING (game_id, team_id, player_id)""")  # noqa: S608


def reconcile(db: duckdb.DuckDBPyConnection, hustle: str, box: str) -> dict[str, Any]:
    """What the feed's rows, the box scores and the season totals say of each other."""

    def one(query: str) -> Any:
        row = db.execute(query).fetchone()
        return row[0] if row else None

    listed = f"{hustle} h LEFT JOIN (SELECT * FROM {box} WHERE played_ms > 0) b USING (game_id, team_id, player_id)"  # noqa: E501, S608
    out = {
        "games": one(f"SELECT count(DISTINCT game_id) FROM {hustle}"),  # noqa: S608
        "games_not_in_table": one(f"SELECT count(*) FROM (SELECT DISTINCT game_id FROM {hustle}) ANTI JOIN filled USING (game_id)"),  # noqa: E501, S608
        "feed_rows": one(f"SELECT count(*) FROM {hustle}"),  # noqa: S608
        "feed_rows_without_box": one(f"SELECT count(*) FROM {listed} WHERE b.points IS NULL AND h.played_ms > 0"),  # noqa: E501, S608
        "minutes_differ": one(f"SELECT count(*) FROM {listed} WHERE abs(h.played_ms - b.played_ms) > {SECONDS * 1000}"),  # noqa: E501, S608
        "points_differ": one(f"SELECT count(*) FROM {listed} WHERE h.pts <> b.points"),  # noqa: S608
        "rows": one("SELECT count(*) FROM filled"),
        "rows_without_events": one("SELECT count(*) FROM filled WHERE hus_no_row"),
    }  # fmt: skip
    # A block is a contested shot, and most steals are deflections: hardly any without a row
    out["share_with_a_block_or_steal"] = {
        ("no row" if key else "row"): [round(v, 4) for v in (blocks, steals)]
        for key, blocks, steals in db.execute(
            f"SELECT hus_no_row, avg((blocks > 0)::INT), avg((steals > 0)::INT) FROM filled f JOIN {box} b"  # noqa: S608
            " ON f.game_id = b.game_id AND f.person_id = b.player_id GROUP BY 1 ORDER BY 1"
        ).fetchall()
    }
    named = ", ".join(f"round(avg((hus_{n} IS NULL)::INT), 4) AS {n}" for n in COLUMNS.values())
    found = db.execute(
        "SELECT CASE WHEN substr(game_id, 4, 2)::INT > 90 THEN 1901 ELSE 2001 END + substr(game_id, 4, 2)::INT"
        f" AS season, substr(game_id, 1, 3) AS kind, count(DISTINCT game_id) AS games, count(*) AS rows,"
        f" round(avg(hus_no_row::INT), 4) AS no_row, {named} FROM filled GROUP BY 1, 2 ORDER BY 1, 2"
    )
    head = [d[0] for d in found.description or []]
    out["by_season"] = [
        {k: v for k, v in zip(head, row, strict=True) if k in head[:5] or v}
        for row in found.fetchall()
    ]
    return out


def season_check(db: duckdb.DuckDBPyConnection, hustle: str, season: str) -> dict[str, float]:
    """Per category: summed differences to the NBA's own season totals, as a share of those totals."""
    names = [c for c in COLUMNS if c != "pts"]
    total = ", ".join(f"sum({c}) AS {c}" for c in names)
    share = ", ".join(f"sum(abs(coalesce(a.{c}, 0) - b.{c})) / sum(b.{c})" for c in names)
    row = db.execute(f"""SELECT {share} FROM
        (SELECT season_end, season_type, player_id, {total} FROM {season} WHERE season_end < 2027 GROUP BY ALL) b
        LEFT JOIN (SELECT season_end, player_id, CASE substr(game_id, 1, 3) WHEN '002' THEN 'regular-season'
            WHEN '004' THEN 'playoffs' END AS season_type, {total} FROM {hustle} GROUP BY ALL) a
        USING (season_end, season_type, player_id)""").fetchone()  # noqa: S608
    return {} if row is None else {c: round(v, 5) for c, v in zip(names, row, strict=True)}


def merge(db: duckdb.DuckDBPyConnection, tracking: str) -> str:
    """The #672 rows with ``hus_*`` filled, then the players of games without tracking."""
    values = ["seconds", *COLUMNS.values()]
    if known := db.execute(
        f"SELECT count(*) FROM {tracking} WHERE hus_received_utc IS NOT NULL"
    ).fetchone():  # noqa: E501, S608
        if known[0]:
            raise HustleError("the tracking table already has hustle rows")
    db.execute(f"""CREATE TABLE merged AS
        SELECT t.* REPLACE ({", ".join(f"f.hus_{v} AS hus_{v}" for v in values)}), f.hus_no_row
        FROM {tracking} t LEFT JOIN filled f USING (game_id, person_id, team_id)
        UNION ALL BY NAME
        SELECT f.* FROM filled f WHERE f.game_id NOT IN (SELECT game_id FROM {tracking})""")  # noqa: S608
    lost = db.execute(
        "SELECT count(*) FROM filled f ANTI JOIN merged m USING (game_id, person_id, team_id)"
    ).fetchone()
    if lost and lost[0]:
        raise HustleError(f"{lost[0]} players of tracked games are not in the tracking table")
    return "merged"


def build(hustle: Path, box: Path, seasons: Path, tracking: Path, out: Path) -> dict[str, Any]:
    if out.exists():
        raise FileExistsError(out)
    with duckdb.connect() as db:
        for folder, name in ((hustle, "hustle"), (box, "box"), (seasons, "schedule"), (seasons, "hustle_season")):  # noqa: E501  # fmt: skip
            sm.load(folder, name, db)
        db.read_parquet(str(tracking)).create_view("tracking")
        prepare(db, "hustle", "box", "schedule")
        report = reconcile(db, "hustle", "box")
        report["difference_to_season_totals"] = season_check(db, "hustle", "hustle_season")
        merge(db, "tracking")
        out.mkdir(parents=True)
        target = out / "player_game.parquet"
        db.execute(f"COPY (SELECT * FROM merged ORDER BY game_id, person_id) TO '{target}' (COMPRESSION zstd)")  # noqa: E501, S608  # fmt: skip
        found = db.execute("SELECT count(*), count(DISTINCT game_id) FROM merged").fetchone()
    source = json.loads((hustle / "hustle.manifest.json").read_text())
    made = {
        "version": VERSION, "attribution": sm.ATTRIBUTION, "commit": source["commit"], "built_at": utc_now(),
        "merged_rows_and_games": list(found or ()), **report,
        "inputs": {"hustle": source["output_sha256"], "tracking": sha256_file(tracking)},
        "output_sha256": sha256_file(target),
    }  # fmt: skip
    write_json(out / "manifest.json", made)
    return made


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    for name in ("hustle", "box", "seasons", "tracking", "out"):
        parser.add_argument(name, type=Path)
    a = parser.parse_args()
    print(json.dumps(build(a.hustle, a.box, a.seasons, a.tracking, a.out), indent=1))


if __name__ == "__main__":
    main()
