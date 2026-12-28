"""Extend the frozen model inputs by one live season, without touching them (#861).

The M12 candidates read a fixed set of files whose SHA-256 hashes are pinned in frozen
modules, and all of those pins stop at 2025-26. :func:`build` writes the 2026-27 counterpart of
every such file into an *overlay* data folder: symlinks to the existing files plus new ones made
by the same builders. :func:`register` then adds the new pins to the frozen modules in memory, for
the current process only. No frozen source file and no existing data file changes.

``extension.json`` in the overlay lists every new file with its hash, and :func:`register`
verifies them all before a model can read one.
"""

from __future__ import annotations

import csv
import itertools
import json
import os
import sys
from collections.abc import Mapping
from concurrent.futures import ProcessPoolExecutor
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import FunctionType
from typing import Any

import duckdb

from bil.data import game_context, pilot, player_identity, rapm_rows, sdv_live
from bil.data import pilot_sources as ps
from bil.data.pilot_recovery import check_recovered_build
from bil.data.stint_split import build_season as build_splits
from bil.features import defensive_tracking_v2, pbp
from bil.models.lebron import luck

VERSION = "season-extension-v1"
YEAR, LABEL, BUILD = sdv_live.YEAR, sdv_live.LABEL, sdv_live.BUILD
END = YEAR + 1
SNAPSHOT = f"raw/{LABEL}/{BUILD}"
PILOT = f"processed/{LABEL}/{BUILD}"
ROWS = f"{PILOT}-rows"
SPLITS = "processed/stint-split-v1-reviewed"
FEATURES = "processed/features-v2-1-audited"
MATCHUPS = "processed/matchups-v2-reviewed"
CONTEXT = "processed/game-context-v3-release"
ROSTER = "processed/roster-events-v2-2026-11-29"
AGES = "processed/player-age-v2-2026-11-29"
DRAFT = "raw/nba-draft-2026-12-07"
SDV = "raw/m12-sdv"
PRIOR_MATCHUPS = "raw/defensive-tracking-refresh-2026-11-29/game_matchups_2026.parquet"
FIELDS = "processed/season-fields-v1"
PANEL_CACHE = "panel-cache-v2"
# Copied from the capture as they are; name -> path below the data folder.
COPIES = {
    "injury_report": f"raw/sdv-injury-reports-748/injury_report_{END}.parquet",
    "current_impact": f"raw/sdv-current-impact-756/nba_current_impact_{END}.parquet",
    "player_bio": f"{SDV}/player_bio_{END}.parquet",
    "schedule": f"{SDV}/nba_schedule_{END}.parquet",
    "schedule_crosswalk": f"{SDV}/crosswalk/nba_schedule_crosswalk_{END}.parquet",
    "espn_schedule": f"{SDV}/espn/nba_schedule_{END}.parquet",
    "draft": f"{DRAFT}/draft_{END}.parquet",
}


class ExtensionError(ValueError):
    pass


def _q(path: Path) -> str:
    return "'" + str(path).replace("'", "''") + "'"


# --- overlay ----------------------------------------------------------------


def overlay(main: Path, data: Path) -> None:
    """Mirror ``main`` as symlinks, with real folders wherever this season adds a file."""
    data.mkdir(parents=True)
    ours = {SNAPSHOT, PILOT, SPLITS, FEATURES, MATCHUPS, CONTEXT, ROSTER, AGES, FIELDS}
    real = {Path(p).parent for p in (*COPIES.values(), SNAPSHOT, PILOT)}
    real |= {Path(p) for p in ours - {SNAPSHOT, PILOT}}
    real |= {parent for p in real for parent in p.parents}
    for folder in sorted(real):
        (data / folder).mkdir(exist_ok=True)
        source = main / folder
        if not source.is_dir():
            continue
        for item in source.iterdir():
            relative = folder / item.name
            if relative in real or str(relative) in ours or item.name == ".DS_Store":
                continue
            if str(folder) == DRAFT:  # its loader refuses links that leave the folder
                (data / relative).write_bytes(item.read_bytes())
            else:
                (data / relative).symlink_to(item.resolve())


def _place(data: Path, relative: str) -> Path:
    """A path to write in the overlay; drops the symlink there, never what it points at."""
    path = data / relative
    if any(p.is_symlink() for p in path.parents if p.is_relative_to(data)):
        raise ExtensionError(f"{relative} would be written into the original data folder")
    if path.is_symlink():
        path.unlink()
    elif path.exists() and path.parent != data / DRAFT:
        raise FileExistsError(path)
    return path


# --- pieces -----------------------------------------------------------------


def _possessions(data: Path, commit: str, evidence: Path | None) -> dict[str, Any]:
    """Pilot build, RAPM rows and accounting checks, in the 2025-26 silver configuration.

    With the mirror's ``evidence`` it is the ``v3r5`` recovery build (ADR-0124), else ``v3r4``.
    ``BUILD`` keeps its first name, because it is a path in every earlier night.
    """
    snapshot, out = data / SNAPSHOT, data / PILOT
    sdv_live.admit(snapshot)
    manifest = pilot.build_pilot(
        snapshot,
        out,
        commit,
        event_source="v3r5" if evidence else "v3r4",
        recovery=evidence,
        control_ownership=True,
        same_clock_rule=True,
        free_throw_miss_rule=True,
        conditional=True,
    )
    rapm_rows.build_rows(
        out, data / ROWS, commit, ps.sha256_file(out / "manifest.json"), conditional=True
    )
    checks = check_recovered_build(out, snapshot, evidence, conditional=True)
    failed = {name: count for name, count in checks.items() if count}
    if failed:
        raise ExtensionError(f"accounting checks failed: {failed}")
    return {
        "event_source": "v3r5" if evidence else "v3r4",
        "coverage": manifest["coverage"],
        "quarantine_reasons": manifest["quarantine_reasons"],
        "checks": checks,
    }


def season_source(data: Path) -> luck.SeasonSource:
    return luck.SeasonSource(
        YEAR,
        LABEL,
        BUILD,
        ps.sha256_file(data / PILOT / "manifest.json"),
        f"{BUILD}-rows",
        ps.sha256_file(data / ROWS / "manifest.json"),
    )


def _splits(data: Path) -> dict[str, Any]:
    receipt = build_splits(season_source(data), data, data / SPLITS)
    return dict(receipt["counts"])


def _features(data: Path, cutoff: date) -> dict[str, Any]:
    training = [s for s in luck.season_sources() if s.year < 2023][-3:]
    receipt = pbp.build_season(season_source(data), data, data / FEATURES, cutoff, training)
    return {k: receipt[k] for k in ("calibration", "shot_coverage", "foul_coverage")}


# The source publishes matchups after the box scores, and once was a whole night late (2026-12-28).
# This many of the newest nights may be wholly absent; the audit measures the gap on the others.
LATE_NIGHTS = 2


def unpublished(db: duckdb.DuckDBPyConnection, source: str) -> list[date]:
    """The newest nights for which the source has no matchup at all."""
    nights = db.sql(f"""
        SELECT game_date::DATE AS d, bool_and(status = 'missing') AS absent
        FROM {source} GROUP BY 1 ORDER BY 1 DESC
    """).fetchall()
    return sorted(d for d, _ in itertools.takewhile(lambda night: night[1], nights))


def _matchups(data: Path, capture: Path, cutoff: date) -> dict[str, Any]:
    out = _place(data, f"{MATCHUPS}/{YEAR}.parquet")
    previous, _ = luck._box_paths(data / "raw", YEAR - 1)
    with duckdb.connect() as db:
        db.execute("SET threads = 2")
        defensive_tracking_v2.build(
            db,
            capture / "matchups.parquet",
            data / SNAPSHOT / "player_game_logs.parquet",
            previous,
            cutoff,
            previous_matchups=data / PRIOR_MATCHUPS,
        )
        db.execute(
            "COPY (SELECT * FROM defender_game ORDER BY game_date, game_id, player_id) "
            f"TO {_q(out)}"
        )
        rows = db.sql("SELECT status, count(*) FROM defender_game GROUP BY 1").fetchall()
        absent = unpublished(db, "defender_game")
        newest = db.sql("SELECT max(game_date::DATE) FROM defender_game").fetchall()[0][0]
        # Of a longer outage only the newest night is excused, so that the watchdog reports it.
        excused = {newest, *(absent if len(absent) <= LATE_NIGHTS else ())}
        late = db.execute(
            "SELECT count(*) FROM defender_game WHERE status = 'missing' "
            "AND list_contains(?::DATE[], game_date::DATE)",
            [sorted(excused)],
        ).fetchall()[0][0]
    counts: dict[str, Any] = {str(k): int(v) for k, v in sorted(rows)}
    return counts | {"not_yet_published": {"missing": int(late)}}


def _fields(data: Path, capture: Path, through: date) -> dict[str, Any]:
    """Facts that the frozen tables have no place for: ``game_flags`` and ``fouls_drawn`` (#933).

    ESPN's schedule names the neutral sites and the NBA Cup's stages. The official box score has
    each player's fouls drawn, but no source says which foul it was.
    """
    flags = _place(data, f"{FIELDS}/game_flags.parquet")
    flags.parent.mkdir(parents=True, exist_ok=True)
    drawn = _place(data, f"{FIELDS}/fouls_drawn.parquet")
    logs = _q(data / SNAPSHOT / "player_game_logs.parquet")
    with duckdb.connect() as db:
        db.read_parquet(str(capture / "schedule.parquet")).create_view("schedule")
        db.read_parquet(str(capture / "espn_schedule.parquet")).create_view("espn")
        db.read_parquet(str(data / COPIES["schedule_crosswalk"])).create_view("x")
        db.execute(
            """
            CREATE TABLE flags AS
            WITH played AS (
                SELECT DISTINCT game_id, game_date::DATE AS game_date FROM schedule
                WHERE left(game_id, 3) IN ('002', '004', '005', '006') AND home_pts IS NOT NULL
            ),
            match AS (
                SELECT x.nba_game_id AS game_id, bool_or(e.neutral_site) AS neutral_site,
                       max(e.notes_headline) AS headline
                FROM x JOIN espn e ON e.game_id::VARCHAR = x.espn_game_id::VARCHAR
                WHERE x.match_confidence = 1
                GROUP BY 1 HAVING count(DISTINCT e.game_id) = 1
            )
            SELECT game_id, game_date, neutral_site, nullif(headline, '') AS event,
                   CASE WHEN headline LIKE 'NBA Cup%' THEN
                       CASE WHEN headline LIKE '%Group%' THEN 'group'
                            WHEN headline LIKE '%Quarterfinal%' THEN 'quarterfinal'
                            WHEN headline LIKE '%Semifinal%' THEN 'semifinal'
                            WHEN headline LIKE '%Championship%' THEN 'final' END
                   END AS cup_stage
            FROM played LEFT JOIN match USING (game_id) WHERE game_date <= ? ORDER BY game_id
            """,
            [through],
        )
        db.execute(
            f"CREATE TABLE drawn AS SELECT game_id, player_id, team_id, pfd::INTEGER AS fouls_drawn,"
            f" pf::INTEGER AS fouls_committed FROM {logs} ORDER BY game_id, team_id, player_id"
        )
        # A new headline must not stop the nightly build: no forecast reads these flags.
        unnamed = db.sql(
            "SELECT game_id FROM flags WHERE event LIKE 'NBA Cup%' AND cup_stage IS NULL ORDER BY 1"
        ).fetchall()
        db.execute(f"COPY flags TO {_q(flags)}")
        db.execute(f"COPY drawn TO {_q(drawn)}")
        games, unknown, neutral, cup = db.sql(
            "SELECT count(*), count(*) - count(neutral_site), count_if(neutral_site), "
            "count(cup_stage) FROM flags"
        ).fetchall()[0]
        rows, blank, total, committed = db.sql(
            "SELECT count(*), count(*) - count(fouls_drawn), sum(fouls_drawn), "
            "sum(fouls_committed) FROM drawn"
        ).fetchall()[0]
    return {
        "games": games, "games_without_flags": unknown, "neutral": neutral, "cup": cup,
        "cup_games_with_unknown_stage": [g for (g,) in unnamed],
        "player_games": rows, "without_fouls_drawn": blank, "fouls_drawn": int(total or 0),
        "fouls_committed": int(committed or 0),
    }  # fmt: skip


def fill_crosswalk(crosswalk: Path, capture: Path, through: date) -> list[str]:
    """Match finished games that the source's list of ESPN game numbers does not have yet.

    That list is updated later in the day than the results. A game is matched on its date and both
    teams, whose ESPN numbers come from the games already matched. Returns the games added; one
    without a single match stays out, and the context check then stops the build.
    """
    with duckdb.connect() as db:
        for view in ("schedule", "espn_schedule"):
            db.read_parquet(str(capture / f"{view}.parquet")).create_view(view)
        db.execute(f"CREATE TABLE x AS SELECT * FROM read_parquet({_q(crosswalk)})")
        found = db.execute(
            """
            WITH team AS (
                SELECT DISTINCT nba_home_team_id AS nba, home_espn_team_id AS espn
                FROM x WHERE nba_home_team_id IS NOT NULL
                UNION SELECT DISTINCT nba_away_team_id, away_espn_team_id
                FROM x WHERE nba_away_team_id IS NOT NULL
            )
            SELECT g.game_id, any_value(h.nba), any_value(a.nba), any_value(e.game_id::VARCHAR)
            FROM (SELECT DISTINCT game_id, game_date, home_team_id, away_team_id FROM schedule
                  WHERE left(game_id, 3) IN ('002', '004', '005', '006') AND game_date::DATE <= ?) g
            JOIN team h ON h.nba = g.home_team_id::VARCHAR
            JOIN team a ON a.nba = g.away_team_id::VARCHAR
            JOIN espn_schedule e
              ON e.game_date = g.game_date::DATE AND e.home_id = h.espn AND e.away_id = a.espn
            WHERE g.game_id NOT IN (SELECT nba_game_id FROM x WHERE nba_game_id IS NOT NULL)
            GROUP BY 1 HAVING count(DISTINCT e.game_id) = 1 ORDER BY 1
            """,
            [through],
        ).fetchall()
        added = []
        for game, home, away, espn in found:
            changed = db.execute(
                "UPDATE x SET nba_game_id = ?, nba_home_team_id = ?, nba_away_team_id = ?, "
                "match_method = 'both', match_confidence = 1 "
                "WHERE espn_game_id = ? AND nba_game_id IS NULL",
                [game, home, away, espn],
            ).fetchall()[0][0]
            if changed:
                added.append(str(game))
        if added:
            temporary = crosswalk.with_suffix(".new")
            db.execute(f"COPY x TO {_q(temporary)} (FORMAT parquet)")
            temporary.replace(crosswalk)
    return added


def _schedule(capture: Path, crosswalk: Path, through: date) -> list[dict[str, Any]]:
    """``game_context.schedules`` for the captured season, limited to completed days."""
    with duckdb.connect() as db:
        for view in ("schedule", "espn_schedule"):
            db.read_parquet(str(capture / f"{view}.parquet")).create_view(view)
        db.read_parquet(str(crosswalk)).create_view("schedule_crosswalk")
        rows = db.execute(
            """
            WITH xwalk AS (
                SELECT nba_game_id, min(espn_game_id) AS espn_game_id FROM schedule_crosswalk
                WHERE nba_game_id IS NOT NULL AND match_confidence = 1
                GROUP BY 1 HAVING count(DISTINCT espn_game_id) = 1
            ), venue AS (
                SELECT DISTINCT game_id::VARCHAR AS id, venue_id::VARCHAR AS venue_id,
                       venue_full_name AS venue, venue_address_city AS city,
                       venue_address_state AS state, neutral_site AS espn_neutral,
                       try_cast(attendance AS BIGINT) AS attendance
                FROM espn_schedule
            )
            SELECT DISTINCT g.game_id, g.season::INTEGER - 1 AS season,
                   g.game_date::DATE AS game_date, g.home_team_id, g.away_team_id,
                   try_cast(g.home_pts AS INTEGER) AS home_pts,
                   try_cast(g.away_pts AS INTEGER) AS away_pts, v.* EXCLUDE (id)
            FROM schedule g LEFT JOIN xwalk x ON g.game_id = x.nba_game_id
            LEFT JOIN venue v ON v.id = x.espn_game_id
            WHERE left(g.game_id, 3) IN ('002', '004', '005', '006') AND g.game_date::DATE <= ?
              AND g.home_team_id IS NOT NULL AND g.away_team_id IS NOT NULL
            ORDER BY 2, 3, 1
            """,
            [through],
        )
        keys = [c[0] for c in rows.description]
        games = [dict(zip(keys, row, strict=True)) for row in rows.fetchall()]
    if len({g["game_id"] for g in games}) != len(games):
        raise ExtensionError("ambiguous schedule or venue match")
    return games


def _coordinates(data: Path, root: Path) -> dict[str, tuple[float, float]]:
    points: dict[str, tuple[float, float]] = {}
    for path in (
        data / SDV / "arena-coordinates.csv",
        root / game_context.VENUE_COORDINATES,
    ):
        with path.open() as handle:
            for row in csv.DictReader(handle):
                if row["latitude"] and row["longitude"]:
                    key = row["arena_name"].strip().lower()
                    point = float(row["latitude"]), float(row["longitude"])
                    if points.setdefault(key, point) != point:
                        raise ExtensionError(f"conflicting coordinates for {key}")
    return points


def _context(data: Path, main: Path, capture: Path, through: date, root: Path) -> dict[str, Any]:
    """Released context rows for past seasons plus this season's, made by the same ledger."""
    history, _ = game_context.schedules(main / SDV)
    crosswalk = data / COPIES["schedule_crosswalk"]
    games = [g for g in history if g["season"] < YEAR] + _schedule(capture, crosswalk, through)
    game_context.fill_missing_venues(games, root / game_context.VENUE_OVERRIDES)
    played = [
        g
        for g in games
        if g["home_pts"] is not None
        and g["away_pts"] is not None
        and g["home_pts"] != g["away_pts"]
    ]
    frame = game_context.ledger(played, _coordinates(data, root), {})
    frame = frame[frame["season"] == YEAR]
    old = main / CONTEXT
    released = json.loads((old / "manifest.json").read_text())
    if ps.sha256_file(old / "game_context.parquet") != released["output_sha256"]:
        raise ExtensionError("released game context differs from its manifest")
    out = _place(data, f"{CONTEXT}/game_context.parquet")
    with duckdb.connect() as db:
        db.register("fresh", frame)
        old_rows = f"read_parquet({_q(old / 'game_context.parquet')})"
        columns = db.sql(f"DESCRIBE SELECT * FROM {old_rows}").fetchall()
        casts = ", ".join(f'"{c[0]}"::{c[1]} AS "{c[0]}"' for c in columns)
        db.execute(f"CREATE TABLE current AS SELECT {casts} FROM fresh")
        # The release already holds this season's first weeks; the new rows must match them.
        overlap = db.sql(
            f"SELECT count(*) FROM {old_rows} o JOIN current c USING (game_id, team_id)"
        ).fetchall()[0][0]
        differ = {}
        for name, *_ in columns:
            count = db.sql(
                f"SELECT count(*) FROM {old_rows} o JOIN current c USING (game_id, team_id) "
                f'WHERE o."{name}" IS DISTINCT FROM c."{name}"'
                if name not in ("game_id", "team_id")
                else "SELECT 0"
            ).fetchall()[0][0]
            if count:
                differ[name] = int(count)
        db.execute(
            f"COPY (SELECT * FROM {old_rows} WHERE season < {YEAR} UNION ALL BY NAME "
            f"SELECT * FROM current ORDER BY season, game_date, game_id, team_id) TO {_q(out)}"
        )
        rows = db.sql(f"SELECT count(*) FROM read_parquet({_q(out)})").fetchall()[0][0]
    manifest = {
        **released,
        "output_sha256": ps.sha256_file(out),
        "rows": rows,
        "extended_by": VERSION,
        "extended_through": through.isoformat(),
    }
    _place(data, f"{CONTEXT}/manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return {"rows": len(frame), "released_overlap": overlap, "released_differences": differ}


def _ages(data: Path, main: Path, capture: Path) -> tuple[dict[str, Any], dict[int, str]]:
    """Add birth dates for players the reviewed table has never seen; change none it has."""
    old, out = main / AGES / "player_age.parquet", _place(data, f"{AGES}/player_age.parquet")
    roster = capture / "rosters.parquet"
    digest = ps.sha256_file(roster)
    retrieved = json.loads((capture / "capture.json").read_text())["rosters"]["retrieved_at"]
    with duckdb.connect() as db:
        db.execute("SET TimeZone = 'UTC'")
        db.execute(f"CREATE TABLE age AS SELECT * FROM read_parquet({_q(old)})")
        people = db.sql(
            f"SELECT player_id::BIGINT, any_value(player), min(birth_date), "
            f"count(DISTINCT birth_date) FROM read_parquet({_q(roster)}) GROUP BY 1 ORDER BY 1"
        ).fetchall()
        known = dict(
            db.sql("SELECT player_id, birth_date FROM age WHERE birth_date IS NOT NULL").fetchall()
        )
        added = conflicts = 0
        for player, _, text, distinct in people:
            born = player_identity.parse_birth_date(str(text)) if text is not None else None
            if born is None or distinct != 1:
                continue
            if player in known:
                conflicts += known[player] != born
                continue
            db.execute("DELETE FROM age WHERE player_id = ?", [player])
            db.execute(
                "INSERT INTO age VALUES (?, 'verified', ?, ?, ?, ?, ?)",
                [player, born, retrieved, YEAR, YEAR, digest],
            )
            added += 1
        db.execute(f"COPY (SELECT * FROM age ORDER BY 1, 2) TO {_q(out)} (FORMAT PARQUET)")
        rows = db.sql("SELECT count(*) FROM age").fetchall()[0][0]
    manifest = json.loads((main / AGES / "manifest.json").read_text())
    manifest |= {"files": {out.name: ps.sha256_file(out)}, "rows": rows, "extended_by": VERSION}
    _place(data, f"{AGES}/manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    names = {int(p): str(n) for p, n, *_ in people if n}
    return {"added": added, "conflicting_kept_as_reviewed": conflicts}, names


def _draft(data: Path, main: Path, capture: Path) -> None:
    """List this season's rookies' draft file in the draft manifest."""
    receipt = json.loads((capture / "capture.json").read_text())["draft"]
    manifest = json.loads((main / DRAFT / "manifest.json").read_text())
    path = data / COPIES["draft"]
    entry = {
        "kind": "draft_release",
        "path": path.name,
        "season_end_year": END,
        "draft_year": YEAR,
        "sha256": receipt["sha256"],
        "size_bytes": receipt["size_bytes"],
        "url": receipt["url"],
        "retrieved_at": receipt["retrieved_at"],
    }
    manifest["assets"] = [*manifest["assets"], entry]
    if "last_draft_year" in manifest:
        manifest["last_draft_year"] = YEAR
    _place(data, f"{DRAFT}/manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")


def _roster_events(
    data: Path, main: Path, movement: Path, retrieved: datetime, names: dict[int, str]
) -> dict[str, Any]:
    """Append the transactions dated after the reviewed table ends."""
    old = main / ROSTER / "roster_events.parquet"
    out = _place(data, f"{ROSTER}/roster_events.parquet")
    digest = ps.sha256_file(movement)
    size = movement.stat().st_size
    asset = player_identity.Asset(movement.name, digest, size, retrieved, "player_movement", None)
    capture = player_identity.Capture(movement.parent, "", (asset,))
    build = player_identity.build_roster_events(capture, names)
    rows = [
        (
            e.player_id,
            e.effective_at,
            i.kind,
            e.destination,
            i.from_team_id,
            e.report_name,
            e.available_at,
            build.profile["basis"],
            block,
            ",".join(i.flags),
            i.row_sha256,
            e.sha256,
        )
        for e, i, block in zip(build.events, build.origins, build.blocks, strict=True)
    ]
    with duckdb.connect() as db:
        db.execute("SET TimeZone = 'UTC'")
        db.execute(f"CREATE TABLE fresh ({player_identity.EVENT_SCHEMA})")
        db.executemany(f"INSERT INTO fresh VALUES ({','.join('?' * 12)})", rows)
        db.execute(f"CREATE TABLE old AS SELECT * FROM read_parquet({_q(old)})")
        last = db.sql("SELECT max(effective_at) FROM old").fetchall()[0][0]
        missing, extra = db.execute(
            "SELECT (SELECT count(*) FROM old ANTI JOIN fresh USING (row_sha256)), "
            "(SELECT count(*) FROM fresh ANTI JOIN old USING (row_sha256) WHERE effective_at <= ?)",
            [last],
        ).fetchall()[0]
        db.execute(
            "COPY (SELECT * FROM old UNION ALL SELECT * FROM fresh WHERE effective_at > ? "
            f"ORDER BY 1, 2) TO {_q(out)} (FORMAT PARQUET)",
            [last],
        )
        appended, unnamed = db.execute(
            "SELECT count(*), count(*) FILTER (WHERE block <> '') FROM fresh "
            "WHERE effective_at > ?",
            [last],
        ).fetchall()[0]
    return {
        "reviewed_through": last.isoformat(),
        "appended": appended,
        "appended_blocking": unnamed,
        "reviewed_rows_gone_from_feed": missing,
        "late_rows_not_added": extra,
    }


def _panel(data: Path, cache: Path, out: Path) -> dict[str, Any]:
    """The old per-season caches plus this season's, whose luck pools need 2025-26 first."""
    from bil.models import m12_v2_panel as panel

    out.mkdir()
    manifest = json.loads((cache / "manifest.json").read_text())
    for entry in manifest["seasons"].values():
        (out / entry["file"]).symlink_to((cache / entry["file"]).resolve())
    (block,) = panel._iter_season_blocks(data, [YEAR])
    entry = panel._write_block(block, out)
    entries = {int(y): e for y, e in manifest["seasons"].items()} | {YEAR: entry}
    panel._write_manifest(out, entries, with_luck=True)
    return {k: entry[k] for k in ("possessions", "regular_possessions", "stable_possessions")}


# --- build and register -----------------------------------------------------


def _files(data: Path) -> dict[str, str]:
    """Hash every regular file this season added; symlinks are the original data."""
    found = {}
    for folder, _, names in os.walk(data):
        for name in names:
            path = Path(folder) / name
            if not path.is_symlink() and name not in ("extension.json", ".DS_Store"):
                found[str(path.relative_to(data))] = ps.sha256_file(path)
    return dict(sorted(found.items()))


def build(
    main: Path,
    out: Path,
    capture: Path,
    movement: tuple[Path, datetime],
    cache: Path,
    through: date,
    commit: str,
    root: Path,
    evidence: Path | None = None,
) -> dict[str, Any]:
    """Build ``out/data`` and ``out/panel-cache-v2`` for games up to and including ``through``."""
    receipts = sdv_live.load_capture(capture)
    data, cutoff = out / "data", through + timedelta(days=1)
    out.mkdir(parents=True)
    overlay(main, data)
    summary: dict[str, Any] = {}
    sdv_live.convert(capture, data / SNAPSHOT, through, YEAR)
    for name, relative in COPIES.items():
        _place(data, relative).write_bytes((capture / f"{name}.parquet").read_bytes())
    summary["games_matched_here"] = fill_crosswalk(
        data / COPIES["schedule_crosswalk"], capture, through
    )
    summary["fields"] = _fields(data, capture, through)
    _draft(data, main, capture)
    summary["ages"], names = _ages(data, main, capture)
    with duckdb.connect() as db:
        bio = _q(capture / "player_bio.parquet")
        for player, text in db.sql(
            f"SELECT DISTINCT player_id::BIGINT, player_name FROM read_parquet({bio})"
        ).fetchall():
            names.setdefault(player, text)
    summary["roster_events"] = _roster_events(data, main, *movement, names)
    with ProcessPoolExecutor(2) as pool:
        context = pool.submit(_context, data, main, capture, through, root)
        matchups = pool.submit(_matchups, data, capture, cutoff)
        summary["possessions"] = pool.submit(_possessions, data, commit, evidence).result()
        splits = pool.submit(_splits, data)
        features = pool.submit(_features, data, cutoff)
        summary["context"], summary["matchups"] = context.result(), matchups.result()
        summary["splits"], summary["features"] = splits.result(), features.result()
    files = _files(data)
    record = {
        "version": VERSION,
        "season": LABEL,
        "through": through.isoformat(),
        "built_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "code_commit": commit,
        "capture": receipts,
        "movement_sha256": ps.sha256_file(movement[0]),
        "files": files,
        "summary": summary,
    }
    _register_data(data, record)
    summary["panel"] = _panel(data, cache, out / PANEL_CACHE)
    record["panel_manifest_sha256"] = ps.sha256_file(out / PANEL_CACHE / "manifest.json")
    (out / "extension.json").write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")
    return record


def _swap(old: str, new: str) -> None:
    """Replace a pin wherever a loaded module holds it: as a constant or a parameter's default."""
    for name, module in list(sys.modules.items()):
        if name.startswith("bil.") and module is not None and name != __name__:
            for attribute, value in list(vars(module).items()):
                if isinstance(value, str) and value == old:
                    setattr(module, attribute, new)
                elif isinstance(value, FunctionType):
                    if old in (value.__defaults__ or ()):
                        value.__defaults__ = tuple(
                            new if d == old else d for d in value.__defaults__ or ()
                        )
                    if old in (value.__kwdefaults__ or {}).values():
                        value.__kwdefaults__ = {
                            k: new if d == old else d
                            for k, d in (value.__kwdefaults__ or {}).items()
                        }


def _register_data(data: Path, record: dict[str, Any]) -> None:
    from bil.evaluation import m12_environment, sub13_shotquality
    from bil.models import (
        m12_direct_margin_v2,  # noqa: F401  (holds its own copy of the context pin)
        m12_v2_panel,
        sub13_v4,
        sub13_v6,
        sub13_v7,
        sub13_v9,
        sub13_v10,
        sub13_xrapm,
    )

    files = record["files"]
    for relative, digest in files.items():
        if ps.sha256_file(data / relative) != digest:
            raise ExtensionError(f"{relative} differs from extension.json")
    source = season_source(data)
    snapshot = {
        "team": f"{SNAPSHOT}/team_game_logs.parquet",
        "player": f"{SNAPSHOT}/player_game_logs.parquet",
        "shots": f"{SNAPSHOT}/shotdetail_{YEAR}.tar.xz",
    }
    features = f"{FEATURES}/{LABEL}"
    luck.BOX_PINS[YEAR] = (BUILD, files[snapshot["player"]], files[snapshot["team"]])
    sub13_shotquality.SHOTDETAIL_PATHS[YEAR] = snapshot["shots"]
    sub13_shotquality.SHOTDETAIL_SHA256[YEAR] = files[snapshot["shots"]]
    sub13_shotquality.TEAM_LOG_PATHS[YEAR] = snapshot["team"]
    sub13_shotquality.TEAM_LOG_SHA256[YEAR] = files[snapshot["team"]]
    sub13_xrapm.PLAYER_LOG_PATHS[YEAR] = snapshot["player"]
    sub13_xrapm.PLAYER_LOG_SHA256[YEAR] = files[snapshot["player"]]
    sub13_xrapm.MATCHUPS_PATHS[YEAR] = f"{MATCHUPS}/{YEAR}.parquet"
    sub13_xrapm.MATCHUPS_SHA256[YEAR] = files[f"{MATCHUPS}/{YEAR}.parquet"]
    sub13_v4.AUDITED_SHOT_SHA256[YEAR] = files[f"{features}/shot.parquet"]
    sub13_v4.AUDITED_PC_SHA256[YEAR] = files[f"{features}/possession_context.parquet"]
    sub13_v7.AUDITED_PG_SHA256[YEAR] = files[f"{features}/player_game.parquet"]
    sub13_v6.SDV_INJURY_SHA256[YEAR] = files[COPIES["injury_report"]]
    sub13_v6.SDV_CROSSWALK_SHA256[YEAR] = files[COPIES["schedule_crosswalk"]]
    sub13_v6.SDV_ESPN_SCHED_SHA256[YEAR] = files[COPIES["espn_schedule"]]
    sub13_v9.PLAYER_BIO_SHA256[END] = files[COPIES["player_bio"]]
    sub13_v10.SDV_CURRENT_IMPACT_SHA256[END] = files[COPIES["current_impact"]]
    _swap(player_identity.AGE_ARTIFACT_MANIFEST_SHA256, files[f"{AGES}/manifest.json"])
    _swap(player_identity.AGE_ARTIFACT_PARQUET_SHA256, files[f"{AGES}/player_age.parquet"])
    _swap(sub13_v7.ROSTER_EVENTS_SHA256, files[f"{ROSTER}/roster_events.parquet"])
    _swap(m12_environment.LEDGER_MANIFEST, files[f"{CONTEXT}/manifest.json"])
    m12_v2_panel._registrations_cached()[YEAR] = m12_v2_panel.SeasonRegistration(
        YEAR, LABEL, m12_v2_panel.STRATUM_SILVER, m12_v2_panel.SPLIT_ROOT_REVIEWED, source
    )
    if YEAR not in m12_v2_panel.SUPPORTED_SEASONS:
        m12_v2_panel.SUPPORTED_SEASONS = (*m12_v2_panel.SUPPORTED_SEASONS, YEAR)
    _extend_draft(sub13_xrapm, data, files[COPIES["draft"]])


def _extend_draft(module: Any, data: Path, digest: str) -> None:
    """The frozen loader stops at the 2025-26 rookies' draft file; add the next one the same way."""
    original = getattr(module._load_auxiliary_priors, "original", module._load_auxiliary_priors)

    def load(data_root: Path, last_season: int) -> Any:
        result = original(data_root, last_season)
        if last_season >= YEAR:
            path = data_root / COPIES["draft"]
            if ps.sha256_file(path) != digest:
                raise ExtensionError(f"{path} differs from extension.json")
            with duckdb.connect() as db:
                for player, season, pick in db.sql(
                    f"SELECT person_id, season, overall_pick FROM read_parquet({_q(path)}) "
                    "WHERE person_id IS NOT NULL AND overall_pick IS NOT NULL"
                ).fetchall():
                    result[1][int(player)] = int(season), int(pick)
        return result

    load.original = original  # type: ignore[attr-defined]
    module._load_auxiliary_priors = load


def verify_panel(out: Path, record: Mapping[str, Any]) -> None:
    """Check the panel manifest and every season file it lists."""
    folder = out / PANEL_CACHE
    if ps.sha256_file(folder / "manifest.json") != record["panel_manifest_sha256"]:
        raise ExtensionError("panel cache manifest differs from extension.json")
    for entry in json.loads((folder / "manifest.json").read_text())["seasons"].values():
        if ps.sha256_file(folder / entry["file"]) != entry["sha256"]:
            raise ExtensionError(f"panel file {entry['file']} differs from its manifest")


def register(out: Path, expected_sha256: str | None = None) -> dict[str, Any]:
    """Verify an extension and pin it for this process. Returns its record."""
    path = out / "extension.json"
    if expected_sha256 is not None and ps.sha256_file(path) != expected_sha256:
        raise ExtensionError(f"{path} differs from its pin")
    record: dict[str, Any] = json.loads(path.read_text())
    if record["version"] != VERSION:
        raise ExtensionError(f"unknown extension version {record['version']}")
    from bil.evaluation import sub13_shotquality
    from bil.models import (
        bil_xrapm_pure,  # noqa: F401  (these hold their own copies of the panel pin)
        m12_impact_v2,  # noqa: F401
        sub13_v8,  # noqa: F401
    )

    verify_panel(out, record)
    _register_data(out / "data", record)
    _swap(sub13_shotquality.PANEL_CACHE_MANIFEST_SHA256, record["panel_manifest_sha256"])
    return record
