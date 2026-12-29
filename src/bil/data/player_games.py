"""One table of player-games: every skill of the M15 challenger as a count and its opportunities (#1031).

    python -m bil.data.player_games history CLONE OUT
    python -m bil.data.player_games morning UPSTREAM HISTORY CLONE OUT

``history`` is made once: the matchup pairs of the finished seasons. ``morning`` reads the daily
source bundle of the APEX builder (box scores and possessions), fetches this season's tracking,
hustle and matchup files from the publisher's repository on GitHub, and writes the whole table with
a hashed manifest. No NBA host is contacted and no job is installed.

**Columns.** ``n_<stat>`` is what a player did, ``d_<stat>`` how often he could have. Both are null
when the league did not record the stat; a zero always means none. ``STATS`` lists them.

**Possessions** are those the player was on the floor for. Where the lineups of a game are unknown
they are estimated from his minutes and the pace, and ``measured`` is false.

**Games** are those of the regular season and the playoffs, as in APEX.

**Levels.** Several tracking and hustle rates drift over the years, and some jump in the first week of
2026-27. Compare a player with the league of the same time, never raw values across seasons.

**Clock.** Past values are what the NBA serves today, so history is retrospective. A row may be used
only for later days. ``n_guarded_usage`` needs earlier games of the players guarded, and takes none
from the same day or after.
"""

from __future__ import annotations

import argparse
import json
import tempfile
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pyarrow as pa  # type: ignore[import-untyped]

from bil.data import hustle_games_946 as hustle_games
from bil.data import stats_mirror as sm
from bil.data.mirror_capture import sha256_path
from bil.models.apex_upstream.config import HUSTLE as FROZEN
from bil.models.apex_upstream.sources import SEASON

VERSION = "player-games-1031-v1"
FIRST_MATCHUPS = 2018
FOLDERS = {
    "tracking": "boxscoreplayertrackv3",
    "hustle": "hustlestatsboxscore",
    "matchups": "boxscorematchupsv3",
    "box": "boxscoretraditionalv3",
}
#: Stat -> (count, opportunities, the source both need)
STATS: dict[str, tuple[str, str, str]] = {
    "two_rate": ("fg2a", "off_poss", "box"),
    "three_rate": ("fg3a", "off_poss", "box"),
    "ft_rate": ("fta", "off_poss", "box"),
    "two_pct": ("fg2m", "fg2a", "box"),
    "three_pct": ("fg3m", "fg3a", "box"),
    "ft_pct": ("ftm", "fta", "box"),
    "assists": ("ast", "off_poss", "box"),
    "turnovers": ("tov", "off_poss", "box"),
    "touches": ("touches", "off_poss", "touches"),
    "passes": ("passes", "off_poss", "passes"),
    "second_assists": ("second_assists", "off_poss", "passes"),
    "screen_assists": ("screen_assists", "off_poss", "screens"),
    "oreb_chances": ("oreb_chances", "off_poss", "chances"),
    "dreb_chances": ("dreb_chances", "def_poss", "chances"),
    "oreb_won": ("oreb", "oreb_chances", "chances"),
    "dreb_won": ("dreb", "dreb_chances", "chances"),
    "steals": ("stl", "def_poss", "box"),
    "fouls": ("pf", "def_poss", "box"),
    "blocks": ("blk", "opp_twos", "box"),
    "rim_defended": ("rim_fga", "def_poss", "rim"),
    "rim_allowed": ("rim_fgm", "rim_fga", "rim"),
    "contested": ("contested", "def_poss", "contests"),
    "deflections": ("deflections", "def_poss", "deflections"),
    "box_outs": ("box_outs", "def_poss", "box_outs"),
    "guarded_two_pct": ("guarded_fg2m", "guarded_fg2a", "matchups"),
    "guarded_three_pct": ("guarded_fg3m", "guarded_fg3a", "matchups"),
    "guarded_turnovers": ("guarded_tov", "guarded_poss", "matchups"),
    "guarded_usage": ("guarded_use", "guarded_poss", "matchups"),
    # Only for the seasons without rebound chances
    "oreb_rate": ("oreb", "off_poss", "box"),
    "dreb_rate": ("dreb", "def_poss", "box"),
}
#: Both teams together have about 830 touches, 590 passes, 170 chances and 50 rim shots a game. The
#: few games below these were recorded in part. Fixed numbers, so that no later game moves a flag.
FLOORS = {"touches": 450, "passes": 330, "chances": 90, "rim": 15}
#: Possessions of all pairs over those on the floor are 0.99 in a normal game. The NBA counts them
#: twice, but not the shots, in 65 games running of March 2019 and in three later ones.
TWICE, PLAUSIBLE = (1.9, 2.1), (0.7, 1.3)
#: Possessions counted over those estimated from the box score: 0.976 to 0.984 in each of 31 seasons
COUNTED = 0.98
USAGE_DAYS, USAGE_PRIOR = 365, 200.0
#: Stats that are a part of their opportunities
SHARES = ("two_pct", "three_pct", "ft_pct", "oreb_won", "dreb_won", "rim_allowed", "guarded_two_pct",
          "guarded_three_pct")  # fmt: skip
#: More than a night of games. A source without half of the latest ones is broken, not late.
LATEST = 30


class PlayerGamesError(ValueError):
    """A source does not have the layout or the rows this table needs."""


def possessions(panel: Path, season_end: int) -> pa.Table:
    """Possessions on the floor per player-game, on both ends; a possession may have several lineups."""
    with np.load(panel) as z:
        gid, idx, share = z["gid"], z["idx"], z["base"].astype(float)
        ends = {"off_poss": z["off"].astype(np.int64), "def_poss": z["defn"].astype(np.int64)}
    total = np.bincount(idx, share, len(gid))
    if not np.allclose(total, 1, atol=1e-4):
        raise PlayerGamesError(f"{panel.name}: the lineups of a possession do not add up to one")
    games = np.repeat(gid[idx].astype(np.int64), 5)
    parts = [
        pa.table({"game_id": games, "player_id": who.ravel(), "side": [side] * who.size,
                  "share": np.repeat(share, 5)})
        for side, who in ends.items()
    ]  # fmt: skip
    with duckdb.connect() as db:
        db.register("lineups", pa.concat_tables(parts))
        return db.sql(
            """SELECT ?::INT season_end, game_id, player_id,
                coalesce(sum(share) FILTER (side = 'off_poss'), 0) off_poss,
                coalesce(sum(share) FILTER (side = 'def_poss'), 0) def_poss
            FROM lineups GROUP BY game_id, player_id""",
            params=[season_end],
        ).to_arrow_table()


def _need(db: duckdb.DuckDBPyConnection, table: str, columns: Iterable[str], rows: str) -> None:
    """Stop if the publisher renamed or dropped a field: the parser would leave it out or null."""
    held = {r[0] for r in db.execute(f"DESCRIBE {table}").fetchall()}
    if lost := sorted(set(columns) - held):
        raise PlayerGamesError(f"{table} has no {lost}")
    empty = " OR ".join(f"{c} IS NULL" for c in columns)
    n = db.execute(f"SELECT count(*) FROM {table} WHERE ({rows}) AND ({empty})").fetchall()[0][0]
    if n:
        raise PlayerGamesError(f"{table}: {n} rows lack one of {sorted(columns)}")


#: Name here -> column of the mirror table; the frozen table has the same with ``trk_`` before it
TRACKING = {
    "distance": "distance",
    "touches": "touches",
    "passes": "passes",
    "second_assists": "secondary_assists",
    "oreb_chances": "rebound_chances_offensive",
    "dreb_chances": "rebound_chances_defensive",
    "rim_fgm": "defended_at_rim_field_goals_made",
    "rim_fga": "defended_at_rim_field_goals_attempted",
}
HUSTLED = ("contested_shots", "deflections", "screen_assists", "box_outs")


def sources(db: duckdb.DuckDBPyConnection, frozen: Path, season: int) -> None:
    """``track`` and ``effort``: the frozen seasons, with ``season`` from the mirror's tables."""
    _need(db, "tracking", TRACKING.values(), "filled")
    old = f"substr(game_id, 4, 2)::INT <> {season - 2001}"
    db.execute(f"""CREATE TABLE track AS
        SELECT game_id::BIGINT game_id, person_id player_id,
            {", ".join(f"trk_{c} AS {n}" for n, c in TRACKING.items())}
        FROM read_parquet('{frozen}') WHERE {old} AND trk_seconds IS NOT NULL
        UNION ALL BY NAME
        SELECT game_id::BIGINT game_id, player_id,
            {", ".join(f"{c}::DOUBLE AS {n}" for n, c in TRACKING.items())}
        FROM tracking WHERE filled""")
    hustle_games.prepare(db, "hustle", "box", "schedule")
    report = hustle_games.reconcile(db, "hustle", "box")
    if report["games_not_in_table"] or report["feed_rows_without_box"]:
        raise PlayerGamesError(f"hustle rows are lost: {report}")
    fields = ", ".join(f"hus_{c} AS {c}" for c in HUSTLED)
    db.execute(f"""CREATE TABLE effort AS
        SELECT game_id::BIGINT game_id, person_id player_id, {fields}
        FROM read_parquet('{frozen}') WHERE {old} AND hus_seconds IS NOT NULL
        UNION ALL BY NAME
        SELECT game_id::BIGINT game_id, person_id player_id, {fields} FROM filled""")
    for table in ("track", "effort"):
        n = db.execute(
            f"SELECT count(*) - count(DISTINCT (game_id, player_id)) FROM {table}"
        ).fetchall()[0][0]
        if n:
            raise PlayerGamesError(f"{table} lists {n} player-games twice")


def assemble(db: duckdb.DuckDBPyConnection) -> None:
    """``player_games`` from ``logs``, ``floor`` (possessions), ``track``, ``effort`` and ``pairs``."""
    db.execute(f"""CREATE TABLE played AS
        WITH team AS (
            SELECT game_id, team_id, sum(m) / 5 AS mins, sum(fga - fg3a) AS twos,
                sum(fga + 0.44 * fta - oreb + tov) AS poss FROM logs GROUP BY 1, 2
        ), game AS (SELECT game_id, {COUNTED} * sum(poss) / sum(mins) AS pace FROM team GROUP BY 1)
        SELECT l.*, o.team_id opponent_id, l.fga - l.fg3a fg2a, l.fgm - l.fg3m fg2m,
            p.off_poss IS NOT NULL AS measured,
            coalesce(p.off_poss, l.m * g.pace) off_poss, coalesce(p.def_poss, l.m * g.pace) def_poss,
            o.twos * l.m / t.mins AS opp_twos
        FROM logs l JOIN team t USING (game_id, team_id) JOIN game g USING (game_id)
        LEFT JOIN team o ON o.game_id = l.game_id AND o.team_id <> l.team_id
        LEFT JOIN floor p ON p.game_id = l.game_id AND p.player_id = l.player_id
        WHERE l.m > 0""")
    rows, players, alone = db.execute(
        "SELECT count(*), count(DISTINCT (game_id, player_id)), count(*) FILTER (opponent_id IS NULL)"
        " FROM played"
    ).fetchall()[0]
    if rows != players or alone:
        raise PlayerGamesError(
            f"{rows} rows for {players} player-games, {alone} without an opponent"
        )
    # What each player used per possession in the year before a day, for the players a defender guards
    db.execute(f"""CREATE TABLE used AS
        WITH daily AS (
            SELECT player_id, game_date, sum(fga + 0.44 * fta + tov) n, sum(off_poss) d
            FROM played GROUP BY 1, 2
        ), league AS (SELECT game_date, sum(n) n, sum(d) d FROM daily GROUP BY 1),
        usual AS (SELECT game_date, sum(n) OVER w / sum(d) OVER w rate FROM league WINDOW w AS (
            ORDER BY game_date RANGE BETWEEN INTERVAL {USAGE_DAYS} DAYS PRECEDING
            AND INTERVAL 1 DAY PRECEDING))
        SELECT player_id, game_date, (coalesce(sum(n) OVER w, 0) + {USAGE_PRIOR} * coalesce(rate, 0.2))
            / (coalesce(sum(d) OVER w, 0) + {USAGE_PRIOR}) usage
        FROM daily JOIN usual USING (game_date) WINDOW w AS (PARTITION BY player_id
            ORDER BY game_date RANGE BETWEEN INTERVAL {USAGE_DAYS} DAYS PRECEDING
            AND INTERVAL 1 DAY PRECEDING)""")
    db.execute(f"""CREATE TABLE guards AS
        WITH both_on AS (
            SELECT p.*, u.usage FROM pairs p JOIN played o
                ON o.game_id = p.game_id AND o.player_id = p.off_player_id
            JOIN played d ON d.game_id = p.game_id AND d.player_id = p.def_player_id
            JOIN used u ON u.player_id = o.player_id AND u.game_date = o.game_date
        ), scaled AS (
            SELECT game_id, n / d AS ratio,
                CASE WHEN ratio BETWEEN {TWICE[0]} AND {TWICE[1]} THEN 0.5 ELSE 1 END AS scale
            FROM (SELECT game_id, sum(possessions) n FROM both_on GROUP BY 1)
            JOIN (SELECT game_id, sum(def_poss) AS d FROM played GROUP BY 1) USING (game_id)
        ), fine AS (
            FROM scaled WHERE ratio * scale BETWEEN {PLAUSIBLE[0]} AND {PLAUSIBLE[1]}
        )
        SELECT game_id, def_player_id player_id, sum(possessions * scale) guarded_poss,
            sum(possessions * scale * usage) guarded_use, sum(turnovers) guarded_tov,
            sum(field_goals_attempted - threes_attempted) guarded_fg2a,
            sum(field_goals_made - threes_made) guarded_fg2m,
            sum(threes_attempted) guarded_fg3a, sum(threes_made) guarded_fg3m
        FROM both_on JOIN fine USING (game_id) GROUP BY 1, 2""")
    db.execute("""CREATE TABLE had AS SELECT game_id, sum(touches) touches, sum(passes) passes,
        sum(oreb_chances + dreb_chances) chances, sum(rim_fga) rim FROM track GROUP BY 1""")
    # A player who was on for over a minute without a touch or a step was missed by the cameras.
    seen = "t.player_id IS NOT NULL AND (t.touches > 0 OR t.distance > 0 OR p.m < 1)"
    flags = {k: f"coalesce({seen} AND h.{k} >= {floor}, false)" for k, floor in FLOORS.items()}
    flags |= {
        "contests": "e.contested_shots IS NOT NULL",
        "deflections": "e.deflections IS NOT NULL",
        "screens": "e.screen_assists IS NOT NULL",
        "box_outs": "e.box_outs IS NOT NULL",
        # In a game with matchups, a player without a pair guarded nobody
        "matchups": "p.game_id IN (SELECT game_id FROM guards)",
        "box": "true",
    }
    zero = [
        f"coalesce({c}, 0) {c}"
        for c in ("guarded_poss", "guarded_use", "guarded_tov", "guarded_fg2a", "guarded_fg2m",
                  "guarded_fg3a", "guarded_fg3m")
    ]  # fmt: skip
    db.execute(f"""CREATE TABLE wide AS
        SELECT p.*, t.touches, t.passes, t.second_assists, t.rim_fgm, t.rim_fga,
            t.oreb_chances < p.oreb OR t.dreb_chances < p.dreb chances_raised,
            greatest(t.oreb_chances, p.oreb) oreb_chances, greatest(t.dreb_chances, p.dreb) dreb_chances,
            e.contested_shots contested, e.deflections, e.screen_assists, e.box_outs,
            {", ".join(zero)}, {", ".join(f"{v} AS has_{k}" for k, v in flags.items())}
        FROM played p LEFT JOIN track t USING (game_id, player_id) LEFT JOIN had h USING (game_id)
        LEFT JOIN effort e USING (game_id, player_id) LEFT JOIN guards g USING (game_id, player_id)""")
    # Sums of fractions depend on their order in the last digits; rounded, equal inputs give equal files
    pairs = ", ".join(
        f"CASE WHEN has_{has} THEN round({n}::DOUBLE, 6) END AS n_{stat}, "
        f"CASE WHEN has_{has} THEN round({d}::DOUBLE, 6) END AS d_{stat}"
        for stat, (n, d, has) in STATS.items()
    )
    db.execute(f"""CREATE TABLE player_games AS
        SELECT season_end, game_date, game_id, team_id, opponent_id, player_id, home, is_playoffs, m,
            measured, round(off_poss, 6) off_poss, round(def_poss, 6) def_poss,
            coalesce(chances_raised AND has_chances, false) chances_raised,
            {pairs} FROM wide""")
    for stat in STATS:
        above = f"OR n_{stat} > d_{stat}" if stat in SHARES else ""
        n = db.execute(f"""SELECT count(*) FROM player_games WHERE n_{stat} < 0 OR d_{stat} < 0
            OR (n_{stat} IS NULL) <> (d_{stat} IS NULL) {above}""").fetchall()[0][0]
        if n:
            raise PlayerGamesError(f"{stat}: {n} rows are negative, half recorded or over 100%")


def coverage(db: duckdb.DuckDBPyConnection) -> list[dict[str, Any]]:
    """By season: rows, measured possessions, the recorded share and the league rate of each stat."""
    parts = ", ".join(
        f"round(avg((d_{s} IS NOT NULL)::INT), 4) AS has_{s}, "
        f"round(sum(n_{s}) / nullif(sum(d_{s}), 0), 5) AS rate_{s}"
        for s in STATS
    )
    found = db.execute(f"""SELECT season_end, count(DISTINCT game_id) games, count(*) player_games,
        round(sum(m) FILTER (measured) / sum(m), 4) measured, {parts}
        FROM player_games GROUP BY 1 ORDER BY 1""")
    names = [d[0] for d in found.description or []]
    return [dict(zip(names, row, strict=True)) for row in found.fetchall()]


def gaps(db: duckdb.DuckDBPyConnection, season: int) -> dict[str, list[int]]:
    """Games of ``season`` that a source lacks; the build goes on without them, but says so."""
    through = "(SELECT max(game_date) FROM player_games)"
    asked = {
        # Regular season and playoffs, as in APEX: its box scores leave out play-in and cup finals
        "box_scores": f"""SELECT game_id::BIGINT FROM schedule WHERE season_end = {season} AND status = 3
            AND substr(game_id, 3, 1) IN ('2', '4') AND game_date::DATE <= {through}
            AND game_id::BIGINT NOT IN (SELECT game_id FROM player_games)"""
    }
    for name, stat in (
        ("possessions", None), ("tracking", "touches"), ("hustle", "deflections"),
        ("matchups", "guarded_usage"),
    ):  # fmt: skip
        missing = "NOT measured" if stat is None else f"d_{stat} IS NULL"
        asked[name] = f"""SELECT game_id FROM player_games WHERE season_end = {season}
            GROUP BY 1 HAVING bool_and({missing})"""
    return {k: sorted(r[0] for r in db.execute(q).fetchall()) for k, q in asked.items()}


def stop_if_broken(db: duckdb.DuckDBPyConnection, season: int, lost: dict[str, list[int]]) -> None:
    """A layout that changes during a season leaves the new games empty without any other error."""
    latest = {
        r[0]
        for r in db.execute(
            f"""SELECT DISTINCT game_id, game_date FROM player_games WHERE season_end = {season}
            ORDER BY game_date DESC, game_id DESC LIMIT {LATEST}"""
        ).fetchall()
    }
    for source, games in lost.items():
        if len(latest) == LATEST and 2 * len(latest & set(games)) > LATEST:
            raise PlayerGamesError(f"{source} lacks most of the latest {LATEST} games")


def build(
    upstream: Path, history: Path, tables: Path, frozen: Path, out: Path, season: int = SEASON,
    first: int = 1997, **more: Any,
) -> dict[str, Any]:  # fmt: skip
    """Write ``out/player_games.parquet``. ``tables`` holds this season's tables of the mirror."""
    if out.exists():
        raise FileExistsError(out)
    logs = upstream / f"logs_{season}.parquet"
    panels = {end: upstream / "panels" / f"{end - 1}.npz" for end in range(first, season + 1)}
    out.parent.mkdir(parents=True, exist_ok=True)
    with (
        tempfile.TemporaryDirectory(dir=out.parent, prefix=f".{out.name}-") as name,
        duckdb.connect() as db,
    ):
        made = Path(name) / "made"
        made.mkdir()
        db.execute("SET threads=4")
        db.execute(f"SET temp_directory='{name}'")
        for table in FOLDERS:
            sm.load(tables, table, db)
        sm.load(tables, "schedule", db)
        db.execute(f"""CREATE TABLE logs AS SELECT * REPLACE (game_id::BIGINT AS game_id)
            FROM read_parquet('{logs}') WHERE season_end >= {first}""")
        db.register("lineups", pa.concat_tables([possessions(p, s) for s, p in panels.items()]))
        db.execute("CREATE TABLE floor AS SELECT * FROM lineups")
        db.unregister("lineups")
        sources(db, frozen, season)
        db.execute("ALTER VIEW matchups RENAME TO matchups_now")
        sm.load(history, "matchups", db)
        db.execute(f"""CREATE TABLE pairs AS SELECT * REPLACE (game_id::BIGINT AS game_id) FROM (
            FROM matchups WHERE season_end < {season} UNION ALL BY NAME
            FROM matchups_now WHERE season_end = {season})""")
        assemble(db)
        lost = gaps(db, season)
        stop_if_broken(db, season, lost)
        target = made / "player_games.parquet"
        db.execute(f"""COPY (FROM player_games ORDER BY game_date, game_id, player_id)
            TO '{target}' (FORMAT parquet, COMPRESSION zstd)""")
        used = {str(p): p for p in (logs, frozen, *panels.values())}
        used |= {f"mirror/{t}.parquet": tables / f"{t}.parquet" for t in (*FOLDERS, "schedule")}
        used["history/matchups.parquet"] = history / "matchups.parquet"
        said = {
            "version": VERSION,
            "attribution": sm.ATTRIBUTION,
            "available_at": datetime.now(UTC).isoformat(),
            "evidence": "retrospective before this build",
            "through": str(db.execute("SELECT max(game_date) FROM player_games").fetchall()[0][0]),
            **more,
            "source_gaps": lost,
            "coverage": coverage(db),
            "input_sha256": {k: sha256_path(p) for k, p in used.items()},
            "outputs": {target.name: sha256_path(target)},
        }
        (made / "manifest.json").write_text(json.dumps(said, indent=1, sort_keys=True) + "\n")
        made.rename(out)
    return said


def morning(
    root: Path, upstream: Path, history: Path, clone: Path, out: Path, commit: str | None = None
) -> dict[str, Any]:
    folders = [*(f"{f}/{SEASON}" for f in FOLDERS.values()), "scheduleleaguev2"]
    fetched = sm.fetch(clone, folders, commit)
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent, prefix=f".{out.name}-tables-") as name:
        for table in (*FOLDERS, "schedule"):
            sm.build(clone, table, Path(name), [SEASON])
        return build(
            upstream, history, Path(name), root / FROZEN, out, commit=fetched["commit"]
        )  # fmt: skip


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[3])
    parser.add_argument("--commit", help="of the publisher's repository; the newest by default")
    sub = parser.add_subparsers(dest="mode", required=True)
    for mode, names in (
        ("history", ("clone", "out")),
        ("morning", ("upstream", "history", "clone", "out")),
    ):
        p = sub.add_parser(mode)
        for name in names:
            p.add_argument(name, type=Path)
    a = parser.parse_args()
    if a.mode == "history":
        seasons = range(FIRST_MATCHUPS, SEASON)
        sm.fetch(a.clone, [f"{FOLDERS['matchups']}/{s}" for s in seasons], a.commit)
        said = sm.build(a.clone, "matchups", a.out, seasons, workers=2)
    else:
        said = morning(a.repo_root, a.upstream, a.history, a.clone, a.out, a.commit)
        said = {k: said[k] for k in ("through", "commit", "source_gaps", "outputs")}
    print(json.dumps(said, indent=1))


if __name__ == "__main__":
    main()
