"""Capture 2026-27 from GitHub mirrors and present it to the frozen season build (#861).

The pinned archive stops at 2025-26. SportsDataverse publishes the same NBA play-by-play every
night, and the usual box-log host publishes the same box logs. ``capture`` keeps immutable copies
with receipts. ``convert`` rewrites play-by-play and shots in the archive's own file format, so the
revision-4 parser, its checks and every later step run unchanged. ``admit`` tells the frozen
modules that the season exists, in this process only; no frozen file is edited.
"""

from __future__ import annotations

import csv
import io
import json
import lzma
import math
import tarfile
import urllib.request
from collections.abc import Mapping, Sequence
from datetime import date
from pathlib import Path
from typing import Any

import duckdb

from bil.data import pilot_sources as ps

YEAR = 2026
LABEL = "2026-27"
BUILD = "issue-861-v3r4"
SDV = "https://github.com/sportsdataverse/sportsdataverse-data/releases/download"
# File kept in a capture -> where it is published. ``{end}`` is the season's ending year.
ASSETS: dict[str, str] = {
    "pbp": f"{SDV}/nba_stats_pbp/nba_play_by_play_{{end}}.parquet",
    "schedule": f"{SDV}/nba_stats_schedules/nba_schedule_{{end}}.parquet",
    "espn_schedule": f"{SDV}/espn_nba_schedules/nba_schedule_{{end}}.parquet",
    "schedule_crosswalk": f"{SDV}/nba_crosswalk/nba_schedule_crosswalk_{{end}}.parquet",
    "injury_report": f"{SDV}/nba_stats_injury_report/injury_report_{{end}}.parquet",
    "player_bio": f"{SDV}/nba_stats_leaguedash/player_bio_{{end}}.parquet",
    "rosters": f"{SDV}/nba_stats_rosters/rosters_{{end}}.parquet",
    "matchups": f"{SDV}/nba_stats_game_matchups/game_matchups_{{end}}.parquet",
    "current_impact": f"{SDV}/nba_current_impact/nba_current_impact_{{end}}.parquet",
    "team_logs": f"{ps.BOX_BASE}/team_game_logs/season={{end}}/data.parquet",
    "player_logs": f"{ps.BOX_BASE}/player_game_logs/season={{end}}/data.parquet",
}
V3_COLUMNS: dict[str, str] = {
    "actionNumber": "action_number",
    "clock": "clock",
    "period": "period",
    "teamId": "team_id",
    "teamTricode": "team_tricode",
    "personId": "person_id",
    "playerName": "player_name",
    "playerNameI": "player_name_i",
    "xLegacy": "x_legacy",
    "yLegacy": "y_legacy",
    "shotDistance": "shot_distance",
    "shotResult": "shot_result",
    "isFieldGoal": "is_field_goal",
    "scoreHome": "score_home",
    "scoreAway": "score_away",
    "pointsTotal": "points_total",
    "location": "location",
    "description": "description",
    "actionType": "action_type",
    "subType": "sub_type",
    "videoAvailable": "video_available",
    "shotValue": "shot_value",
    "actionId": "action_id",
    "gameId": "game_id",
}
SHOT_COLUMNS = (
    "GRID_TYPE GAME_ID GAME_EVENT_ID PLAYER_ID PLAYER_NAME TEAM_ID TEAM_NAME PERIOD "
    "MINUTES_REMAINING SECONDS_REMAINING EVENT_TYPE ACTION_TYPE SHOT_TYPE SHOT_ZONE_BASIC "
    "SHOT_ZONE_AREA SHOT_ZONE_RANGE SHOT_DISTANCE LOC_X LOC_Y SHOT_ATTEMPTED_FLAG "
    "SHOT_MADE_FLAG GAME_DATE HTM VTM"
).split()


def capture(folder: Path, end: int = YEAR + 1) -> dict[str, Any]:
    """Download every asset once into a new folder, with a receipt for each."""
    folder.mkdir(parents=True)
    receipts = {}
    for name, url in ASSETS.items():
        request = urllib.request.Request(  # noqa: S310 - fixed https hosts above
            url.format(end=end), headers={"User-Agent": "python-urllib"}
        )
        with urllib.request.urlopen(request, timeout=120) as reply:  # noqa: S310
            body, modified = reply.read(), reply.headers.get("Last-Modified")
        if body[:4] != b"PAR1":
            raise ValueError(f"{name} is not a parquet file")
        path = folder / f"{name}.parquet"
        path.write_bytes(body)
        receipts[name] = {
            "url": url.format(end=end),
            "sha256": ps.sha256_file(path),
            "size_bytes": len(body),
            "last_modified": modified,
            "retrieved_at": ps.utc_now(),
        }
    ps.write_json(folder / "capture.json", receipts)
    return receipts


def load_capture(folder: Path) -> dict[str, Any]:
    """A capture's receipts, after checking that every file still matches."""
    receipts: dict[str, Any] = json.loads((folder / "capture.json").read_text())
    if receipts.keys() != ASSETS.keys():
        raise ValueError("incomplete capture")
    for name, receipt in receipts.items():
        if ps.sha256_file(folder / f"{name}.parquet") != receipt["sha256"]:
            raise ValueError(f"{name} changed after it was captured")
    return receipts


def zone(x: int, y: int, three: bool) -> tuple[str, str]:
    """The NBA's shot zone and distance band from the shot's place on the court.

    The rule was read off 657,388 archive shots; ``docs/research/m12-season-2026.md`` has the test.
    """
    far = math.hypot(x, y)
    band = (
        "Less Than 8 ft."
        if far <= 80
        else "8-16 ft."
        if far <= 160
        else "16-24 ft."
        if far <= 237.5
        else "24+ ft."
    )
    if y > 419:
        return "Backcourt", "Back Court Shot"
    if y >= 398:
        return "Above the Break 3", "Back Court Shot"
    if far < 40:
        return "Restricted Area", band
    if abs(x) <= 80 and y <= 138:
        return "In The Paint (Non-RA)", band
    if three and abs(x) >= 220 and y <= 87:
        return ("Left Corner 3" if x < 0 else "Right Corner 3"), "24+ ft."
    if far > 237.5:
        return "Above the Break 3", band
    return "Mid-Range", band


def _clock(text: str) -> tuple[int, int]:
    minutes, seconds = text.removeprefix("PT").removesuffix("S").split("M")
    return int(minutes), int(float(seconds))


def shot_row(play: Mapping[str, Any], day: str, home: str, away: str) -> list[Any]:
    """One field-goal attempt in the archive's shot-detail columns. ``SHOT_ZONE_AREA`` is blank."""
    x, y, three = int(play["x_legacy"]), int(play["y_legacy"]), int(play["shot_value"]) == 3
    basic, band = zone(x, y, three)
    made = play["shot_result"] == "Made"
    if not made and play["shot_result"] != "Missed":
        raise ValueError(f"shot without a result in game {play['game_id']}")
    return [
        "Shot Chart Detail", play["game_id"].lstrip("0"), play["action_number"],
        play["person_id"], play["player_name"], play["team_id"], play["team_tricode"],
        play["period"], *_clock(play["clock"]), "Made Shot" if made else "Missed Shot",
        play["sub_type"], "3PT Field Goal" if three else "2PT Field Goal", basic, "", band,
        math.isqrt(x * x + y * y) // 10, x, y, 1, int(made), day, home, away,
    ]  # fmt: skip


def _archive(path: Path, header: Sequence[str], rows: Any) -> None:
    """A one-file ``tar.xz`` whose bytes depend only on its contents."""
    text = io.StringIO(newline="")
    writer = csv.writer(text, lineterminator="\n")
    writer.writerow(header)
    writer.writerows(rows)
    body = text.getvalue().encode()
    info = tarfile.TarInfo(path.name.replace(".tar.xz", ".csv"))
    info.size = len(body)
    with lzma.open(path, "xb") as raw, tarfile.open(fileobj=raw, mode="w") as archive:
        archive.addfile(info, io.BytesIO(body))


def convert(capture_dir: Path, snapshot_dir: Path, through: date, year: int = YEAR) -> dict[str, Any]:  # noqa: E501
    """Write one capture as an archive snapshot holding regular-season games up to ``through``."""
    receipts = load_capture(capture_dir)
    snapshot_dir.mkdir(parents=True)
    names = {k: str(capture_dir / f"{k}.parquet") for k in ASSETS}
    with duckdb.connect() as db:
        db.execute("SET threads = 2")
        for kind in ("team", "player"):
            out = str(snapshot_dir / f"{kind}_game_logs.parquet").replace("'", "''")
            db.execute(
                f"COPY (SELECT * FROM read_parquet(?) WHERE game_id LIKE '002%' AND game_date <= ? "
                f"ORDER BY game_date, game_id, team_id{', player_id' if kind == 'player' else ''}) "
                f"TO '{out}' (FORMAT parquet)",
                [names[f"{kind}_logs"], through],
            )
        games = {
            g: (d, h, a)
            for g, d, h, a in db.execute(
                "SELECT game_id, strftime(CAST(game_date AS DATE), '%Y%m%d'), "
                "home_team_abbreviation, away_team_abbreviation FROM read_parquet(?) "
                "WHERE game_id LIKE '002%'",
                [names["schedule"]],
            ).fetchall()
        }
        played = {
            g
            for (g,) in db.execute(
                "SELECT DISTINCT game_id FROM read_parquet(?)",
                [str(snapshot_dir / "team_game_logs.parquet")],
            ).fetchall()
        }
        cursor = db.execute(
            "SELECT * FROM read_parquet(?) WHERE game_id LIKE '002%' ORDER BY game_id, action_id",
            [names["pbp"]],
        )
        columns = [c[0] for c in cursor.description or []]
        plays = [dict(zip(columns, r, strict=True)) for r in cursor.fetchall()]
    plays = [p for p in plays if p["game_id"] in played]
    if missing := played - {p["game_id"] for p in plays}:
        raise ValueError(f"box games without play-by-play: {sorted(missing)}")
    if len({(p["game_id"], p["action_id"]) for p in plays}) != len(plays):
        raise ValueError("an action appears twice")
    made: dict[str, tuple[str, Any]] = {}
    for stem, header, rows in (
        (
            "nbastatsv3",
            list(V3_COLUMNS),
            (
                [
                    p[c].lstrip("0") if c == "game_id" else "" if p[c] is None else p[c]
                    for c in V3_COLUMNS.values()
                ]
                for p in plays
            ),
        ),
        (
            "shotdetail",
            SHOT_COLUMNS,
            (shot_row(p, *games[p["game_id"]]) for p in plays if int(p["is_field_goal"]) == 1),
        ),
    ):
        _archive(snapshot_dir / f"{stem}_{year}.tar.xz", header, rows)
        made[f"{stem}_{year}.tar.xz"] = ("sportsdataverse", receipts["pbp"])
    made["team_game_logs.parquet"] = ("billmill", receipts["team_logs"])
    made["player_game_logs.parquet"] = ("billmill", receipts["player_logs"])
    artifacts = []
    for name, (publisher, receipt) in sorted(made.items()):
        sha = ps.sha256_file(snapshot_dir / name)
        artifacts.append(
            {
                "artifact_id": f"{name}@{sha}",
                "name": name,
                "retrieved_at": receipt["retrieved_at"],
                "rights_ref": ps.RIGHTS_REF,
                "sha256": sha,
                "size_bytes": (snapshot_dir / name).stat().st_size,
                "source_id": publisher,
                "source_revision": f"derived-from-{receipt['sha256']}",
                "upstream_namespace": "nba",
                "uri": receipt["url"],
            }
        )
    snapshot = {
        "schema_version": 1,
        "season_start_year": year,
        "attribution": ps.ATTRIBUTION,
        "terms": ps.NBA_TERMS,
        "conditional_research": ps.CONDITIONAL_MARKER,
        "through": through.isoformat(),
        "artifacts": artifacts,
    }
    ps.write_json(snapshot_dir / "snapshot.json", snapshot)
    return snapshot


def admit(snapshot_dir: Path) -> None:
    """Let the frozen source registry accept this snapshot's season, in this process only."""
    snapshot = json.loads((snapshot_dir / "snapshot.json").read_text())
    year = snapshot["season_start_year"]
    sources = tuple(
        ps.Source(
            a["name"], a["uri"], a["sha256"], a["size_bytes"], a["source_id"], a["source_revision"]
        )
        for a in snapshot["artifacts"]
    )
    ps._CONDITIONAL_ARCHIVE_PINS[year] = {
        s.name.rsplit("_", 1)[0]: (s.sha256, s.size_bytes)
        for s in sources
        if s.name.endswith(".tar.xz")
    }
    original = getattr(ps.season_sources, "original", ps.season_sources)

    def season_sources(start_year: int, *, conditional: bool = False) -> tuple[ps.Source, ...]:
        if start_year == year and conditional:
            return sources
        return original(start_year, conditional=conditional)  # type: ignore[no-any-return]

    season_sources.original = original  # type: ignore[attr-defined]
    ps.season_sources = season_sources
    if year not in ps.CONDITIONAL_YEARS:
        ps.CONDITIONAL_YEARS = (*ps.CONDITIONAL_YEARS, year)  # type: ignore[assignment]
