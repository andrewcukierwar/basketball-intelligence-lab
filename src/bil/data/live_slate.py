"""Add one day's unplayed games to a #861 season folder (#865).

The frozen builders only know finished games. Each forecast uses games that finished before its
own day, so a day's own results never reach its forecasts. A stand-in result therefore lets the
same code forecast a game that has not been played. ``add`` writes one per scheduled game,
copied from each team's latest box score. ``other=True`` copies an earlier one instead: tests and
the daily check use it to show that the stand-in changes nothing.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import duckdb
import numpy as np

from bil.data import pilot_sources as ps
from bil.data import season_extension as extension

ExtensionError = extension.ExtensionError


class NoGames(ExtensionError):
    """The day has no regular-season games, so there is nothing to forecast."""


@dataclass(frozen=True)
class Scheduled:
    game_id: str
    home: str
    away: str
    espn_id: str
    tip: str  # UTC, ISO 8601
    neutral: bool


def _rows(db: duckdb.DuckDBPyConnection, query: str, *values: Any) -> list[dict[str, Any]]:
    cursor = db.execute(query, list(values))
    names = [c[0] for c in cursor.description or []]
    return [dict(zip(names, row, strict=True)) for row in cursor.fetchall()]


def scheduled(capture: Path, day: date) -> list[Scheduled]:
    """The day's regular-season games with their ESPN tip times, matched on both teams.

    ESPN's team numbers come from the season's already matched games. Any game without exactly one
    match stops the run.
    """
    with duckdb.connect() as db:
        db.execute("SET TimeZone = 'UTC'")
        for name in ("schedule", "espn_schedule", "schedule_crosswalk"):
            db.read_parquet(str(capture / f"{name}.parquet")).create_view(name)
        rows = _rows(
            db,
            """
            WITH team AS (
                SELECT DISTINCT nba_home_team_id AS nba, home_espn_team_id AS espn
                FROM schedule_crosswalk WHERE nba_home_team_id IS NOT NULL
                UNION SELECT DISTINCT nba_away_team_id, away_espn_team_id
                FROM schedule_crosswalk WHERE nba_away_team_id IS NOT NULL
            )
            SELECT g.game_id, g.home_team_id::VARCHAR AS home, g.away_team_id::VARCHAR AS away,
                   e.game_id::VARCHAR AS espn_id, e.game_date_time::VARCHAR AS tip,
                   strftime(e.game_date_time, '%Y-%m-%dT%H:%M:%S+00:00') AS tip_iso,
                   e.neutral_site AS neutral
            FROM schedule g
            LEFT JOIN team h ON h.nba = g.home_team_id::VARCHAR
            LEFT JOIN team a ON a.nba = g.away_team_id::VARCHAR
            LEFT JOIN espn_schedule e
              ON e.game_date = g.game_date::DATE AND e.home_id = h.espn AND e.away_id = a.espn
            WHERE g.game_date::DATE = ? AND g.game_id LIKE '002%' ORDER BY g.game_id
            """,
            day,
        )
    if len({r["game_id"] for r in rows}) != len(rows) or any(not r["espn_id"] for r in rows):
        raise ExtensionError(f"a game on {day} has no single ESPN match")
    return [
        Scheduled(r["game_id"], r["home"], r["away"], r["espn_id"], r["tip_iso"], bool(r["neutral"]))  # noqa: E501
        for r in rows
    ]  # fmt: skip


def _stand_ins(
    db: duckdb.DuckDBPyConnection, games: Sequence[Scheduled], day: date, other: bool
) -> dict[str, tuple[int, int]]:
    """Put a copied box score for each game in tables ``team`` and ``player``."""
    finals = {}
    for g in games:
        recent = {
            t: db.execute(
                "SELECT game_id, pts FROM team WHERE team_id = ? AND game_date < ? "
                "ORDER BY game_date DESC, game_id LIMIT 6", [t, day],
            ).fetchall()
            for t in (g.home, g.away)
        }  # fmt: skip
        pairs = [(h, a) for h in recent[g.home] for a in recent[g.away] if h[1] != a[1]]
        if not pairs:
            raise ExtensionError(f"no earlier box scores for game {g.game_id}")
        (home_from, home_points), (away_from, away_points) = pairs[-1 if other else 0]
        finals[g.game_id] = home_points, away_points
        for team, source, against, home, margin in (
            (g.home, home_from, g.away, True, home_points - away_points),
            (g.away, away_from, g.home, False, away_points - home_points),
        ):
            for table in ("team", "player"):
                plus = f", {int(margin)} AS plus_minus" if table == "team" else ""
                db.execute(
                    f"INSERT INTO {table} BY NAME SELECT * REPLACE (? AS game_id, "
                    f"? AS opp_team_id, ?::DATE AS game_date, {home} AS home, "
                    f"{margin > 0} AS win{plus}) FROM {table} WHERE game_id = ? AND team_id = ?",
                    [g.game_id, against, day, source, team],
                )
    return finals


def _write(db: duckdb.DuckDBPyConnection, query: str, path: Path) -> None:
    temporary = path.with_suffix(".new")
    db.execute(f"COPY ({query}) TO {extension._q(temporary)} (FORMAT parquet)")
    temporary.replace(path)


def add(
    season: Path, main: Path, capture: Path, day: date, root: Path, *, other: bool = False
) -> dict[str, Any]:
    """Add ``day``'s games to ``season`` and refresh its record. Returns the slate.

    Call it before ``m12_live_ratings.build``, which writes one rating table per game day.
    A neutral-site game keeps the schedule's home team, and the context marks it neutral.
    """
    path = season / "extension.json"
    record: dict[str, Any] = json.loads(path.read_text())
    if "slate" in record or date.fromisoformat(record["through"]) >= day:
        raise ExtensionError(f"{season} already covers {day}")
    data = season / "data"
    games = scheduled(capture, day)
    if not games:
        raise NoGames(f"no regular-season games on {day}")
    logs = {k: data / extension.SNAPSHOT / f"{k}_game_logs.parquet" for k in ("team", "player")}
    crosswalk = data / extension.COPIES["schedule_crosswalk"]
    with duckdb.connect() as db, TemporaryDirectory() as folder:
        for name, file in logs.items():
            db.execute(f"CREATE TABLE {name} AS SELECT * FROM read_parquet({extension._q(file)})")
        finals = _stand_ins(db, games, day, other)
        _write(db, "SELECT * FROM team ORDER BY game_date, game_id, team_id", logs["team"])
        _write(db, "SELECT * FROM player ORDER BY game_date, game_id, team_id, player_id",
               logs["player"])  # fmt: skip
        # The report loader and the context ledger find a game's tip through the crosswalk.
        db.execute(f"CREATE TABLE x AS SELECT * FROM read_parquet({extension._q(crosswalk)})")
        for g in games:
            db.execute(
                "UPDATE x SET nba_game_id = ?, nba_home_team_id = ?, nba_away_team_id = ?, "
                "match_method = 'both', match_confidence = 1 WHERE espn_game_id = ?",
                [g.game_id, g.home, g.away, g.espn_id],
            )
        _write(db, "SELECT * FROM x", crosswalk)
        stand_in = Path(folder)
        for file in capture.glob("*.parquet"):
            (stand_in / file.name).symlink_to(file.resolve())
        (stand_in / "schedule_crosswalk.parquet").unlink()
        shutil.copy(crosswalk, stand_in / "schedule_crosswalk.parquet")
        schedule = capture / "schedule.parquet"
        db.execute(f"CREATE TABLE s AS SELECT * FROM read_parquet({extension._q(schedule)})")
        for game, (home_points, away_points) in finals.items():
            db.execute("UPDATE s SET home_pts = ?, away_pts = ? WHERE game_id = ?",
                       [home_points, away_points, game])  # fmt: skip
        (stand_in / "schedule.parquet").unlink()
        db.execute(f"COPY s TO {extension._q(stand_in / 'schedule.parquet')} (FORMAT parquet)")
        for name in ("game_context.parquet", "manifest.json"):
            (data / extension.CONTEXT / name).unlink()  # this season's own files, made by ``build``
        record["summary"]["context"] = extension._context(data, main, stand_in, day, root)
    record["slate"] = {"day": day.isoformat(), "games": [asdict(g) for g in games]}
    record["files"] = extension._files(data)
    path.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")
    return dict(record["slate"])


def rating_panel(season: Path, day: date, *, other: bool = False) -> Path:
    """A copy of ``season``'s possession panel with one stand-in game on ``day``.

    The #684 ratings write a table only for days with possessions. Without one, the game head
    would quietly use the table from the day before. The copied game is an earlier one of this
    season; its players and points cannot reach ``day``'s own table. Only the ratings read this
    panel. The caller must have registered ``season``; the copy's pin replaces that one here.
    """
    from bil.models import m12_v2_panel as panel

    record: dict[str, Any] = json.loads((season / "extension.json").read_text())
    source, out = season / extension.PANEL_CACHE, season / "684-panel"
    out.mkdir()
    manifest = json.loads((source / "manifest.json").read_text())
    entry = manifest["seasons"][str(extension.YEAR)]
    for name in (e["file"] for e in manifest["seasons"].values() if e is not entry):
        (out / name).symlink_to((source / name).resolve())
    with np.load(source / entry["file"], allow_pickle=False) as saved:
        old = {k: saved[k] for k in saved.files}
    if old["known_ord"].max() >= day.toordinal():
        raise ExtensionError(f"the panel already covers {day}")
    games = np.unique(old["game_code"])
    rows = np.flatnonzero(old["game_code"] == games[-2 if other else -1])
    held = np.flatnonzero(np.isin(old["seg_possession"], rows))
    size, new = old["known_ord"].size, {}
    for name, values in old.items():
        if values.ndim:
            added = values[held if name.startswith("seg_") else rows].copy()
            if name == "seg_possession":
                added = size + np.searchsorted(rows, added)
            elif name in ("known_ord", "game_code", "game_id"):
                first = record["slate"]["games"][0]["game_id"]
                added[:] = {
                    "known_ord": day.toordinal(), "game_code": int(first), "game_id": first
                }[name]  # fmt: skip
            values = np.concatenate([values, added])
        new[name] = values
    with (out / entry["file"]).open("xb") as stream:
        np.savez(stream, **new)
    entry["sha256"] = ps.sha256_file(out / entry["file"])
    for name, column in (
        ("possessions", "known_ord"), ("regular_possessions", "regular"),
        ("stable_possessions", "stable"),
    ):  # fmt: skip
        entry[name] = int(new[column].size if name == "possessions" else new[column].sum())
    entries = {int(y): e for y, e in manifest["seasons"].items()}
    panel._write_manifest(out, entries, with_luck=True)
    extension._swap(record["panel_manifest_sha256"], ps.sha256_file(out / "manifest.json"))
    return out
