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
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from datetime import date
from pathlib import Path
from typing import Any

import duckdb

from bil.data import pilot_sources as ps
from bil.data import pilot_v3_native as native
from bil.data import pilot_v3_r4 as parser
from bil.data.pilot_inputs import GameIssue
from bil.data.pilot_v3_events import SUB_NAMES, Action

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
    "lineups": f"{SDV}/nba_stats_game_lineups/nba_lineups_{{end}}.parquet",
    "matchups": f"{SDV}/nba_stats_game_matchups/game_matchups_{{end}}.parquet",
    "current_impact": f"{SDV}/nba_current_impact/nba_current_impact_{{end}}.parquet",
    "draft": f"{SDV}/nba_stats_draft/draft_{{end}}.parquet",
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


# Labels the 2026-27 feed uses again after years without them. The frozen parser knows them only
# in games before 2020. Each maps to a label in the same class that it accepts now.
LABELS: dict[tuple[str, str], str] = {
    ("Ejection", "Second Technical"): "Other",
    ("Ejection", "Second Flagrant Type 1"): "Other",
    ("Ejection", "First Flagrant Type 2"): "Other",
    ("Timeout", "Short"): "Regular",
    ("Timeout", "Official"): "Regular",
}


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


Lineups = Mapping[tuple[str, int], tuple[frozenset[int], frozenset[int]]]


def incoming(plays: Sequence[Mapping[str, Any]], at: int, lineups: Lineups) -> frozenset[int]:
    """Everyone who came on for the team of substitution ``at`` in its run of substitutions.

    Compares the five listed when the run starts with the five in the first row after it.
    """

    def in_run(i: int) -> bool:
        return (
            0 <= i < len(plays)
            and plays[i]["action_type"] == "Substitution"
            and all(plays[i][k] == plays[at][k] for k in ("game_id", "period", "clock"))
        )

    start, end = at, at
    while in_run(start - 1):
        start -= 1
    while in_run(end):
        end += 1
    if end == len(plays) or plays[end]["game_id"] != plays[at]["game_id"]:
        return frozenset()
    before, after = (
        lineups.get((p["game_id"], p["action_number"])) for p in (plays[start], plays[end])
    )
    if before is None or after is None:
        return frozenset()
    for old, new in zip(before, after, strict=True):
        if plays[at]["person_id"] in old - new:
            return new - old
    return frozenset()


_ORIGINALS: dict[str, Any] = {}  # the frozen parser's functions that ``admit`` wraps


class NamesByDay:
    """The printed names the frozen parser may use for a game: those known by its own date.

    The parser learns names from the whole archive, so a later game could make an earlier one
    readable and add possessions to the past. Here a game sees only names printed up to its date,
    plus every listed player's own name. A player is listed from the first game he plays, so
    everyone in a game's box score is listed by then, and later games change nothing.
    """

    def __init__(
        self,
        actions: Iterable[Action],
        days: Mapping[str, str],
        listed: Mapping[int, str],
    ) -> None:
        self.days = days
        known: dict[int, set[str]] = {}
        for person, name in listed.items():
            first, _, last = native.fold(name).partition(" ")
            forms = {f"{first} {last}", last, f"{first[0]}. {last}"} if last else {first}
            known[person] = forms | {native.SUFFIX.sub("", f) for f in forms}
        by_day: dict[str, list[Action]] = defaultdict(list)
        for action in actions:
            by_day[days[action.fields["gameId"].zfill(10)]].append(action)
        self.on: dict[str, dict[int, set[str]]] = {}
        for day in sorted(by_day):
            fresh = native.name_forms(by_day[day])
            known = {**known, **{p: known.get(p, set()) | f for p, f in fresh.items()}}
            self.on[day] = known

    def of(self, game_id: str) -> dict[int, set[str]]:
        return self.on[self.days[game_id.zfill(10)]]


def name_substitutes(
    plays: list[dict[str, Any]],
    lineups: Lineups,
    rosters: Mapping[str, Mapping[int, int]],
    names: NamesByDay,
) -> int:
    """Give a substitute whose printed name fits two teammates a longer name that fits only one.

    Only a name the frozen parser cannot settle is touched. The on-court lists decide who it was,
    and the printed name must be one of that player's own forms. Returns the number changed.
    """
    by_game = {g: native._Names(names.of(g), r) for g, r in rosters.items()}
    changed = 0
    for i, play in enumerate(plays):
        if play["action_type"] != "Substitution":
            continue
        match = SUB_NAMES.fullmatch((play["description"] or "").strip())
        if match is None:
            continue
        game = play["game_id"]
        try:
            by_game[game].resolve(match[1], [play["team_id"]], 0)
        except GameIssue:
            surname, forms = native.fold(match[1]), names.of(game)
            fits = [
                p
                for p in incoming(plays, i, lineups)
                if any(surname in f for f in forms.get(p, ()))
            ]
            if len(fits) != 1:
                continue
            own = [
                f
                for f in forms[fits[0]]
                if surname in f and by_game[game].by_team.get((play["team_id"], f)) == fits[0]
            ]
            if not own:
                continue
            play["description"] = play["description"].replace(match[1], min(own, key=len), 1)
            changed += 1
    return changed


def _fields(play: Mapping[str, Any]) -> dict[str, str]:
    return {k: "" if play[c] is None else str(play[c]) for k, c in V3_COLUMNS.items()}


def _clock(text: str) -> tuple[int, int]:
    minutes, seconds = text.removeprefix("PT").removesuffix("S").split("M")
    return int(minutes), int(float(seconds))


# Where each distance band is cut, in degrees counterclockwise from the shooter's right.
_AREAS = {
    "8-16 ft.": ((60, "Right Side(R)"), (120, "Center(C)")),
    "16-24 ft.": ((36, "Right Side(R)"), (72, "Right Side Center(RC)"), (108, "Center(C)"),
                  (144, "Left Side Center(LC)")),
    "24+ ft.": ((72, "Right Side Center(RC)"), (108, "Center(C)"), (181, "Left Side Center(LC)")),
}  # fmt: skip


def area(x: int, y: int, basic: str, band: str) -> str:
    """The NBA's shot area. The rule gave the archive's own area for all 858,967 shots tested."""
    if band == "Back Court Shot":
        return "Back Court(BC)"
    if basic in ("Left Corner 3", "Right Corner 3"):
        return "Left Side(L)" if basic == "Left Corner 3" else "Right Side(R)"
    if band == "Less Than 8 ft.":
        return "Center(C)"
    angle = math.degrees(math.atan2(y, x)) if y >= 0 else 0.0 if x > 0 else 180.0
    return next((name for cut, name in _AREAS[band] if angle < cut), "Left Side(L)")


def shot_row(play: Mapping[str, Any], day: str, home: str, away: str) -> list[Any]:
    """One field-goal attempt in the archive's shot-detail columns."""
    x, y, three = int(play["x_legacy"]), int(play["y_legacy"]), int(play["shot_value"]) == 3
    basic, band = zone(x, y, three)
    made = play["shot_result"] == "Made"
    if not made and play["shot_result"] != "Missed":
        raise ValueError(f"shot without a result in game {play['game_id']}")
    return [
        "Shot Chart Detail", play["game_id"].lstrip("0"), play["action_number"],
        play["person_id"], play["player_name"], play["team_id"], play["team_tricode"],
        play["period"], *_clock(play["clock"]), "Made Shot" if made else "Missed Shot",
        play["sub_type"], "3PT Field Goal" if three else "2PT Field Goal", basic,
        area(x, y, basic, band), band,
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


def _days(db: duckdb.DuckDBPyConnection, snapshot_dir: Path) -> dict[str, str]:
    logs = str(snapshot_dir / "team_game_logs.parquet")
    return dict(
        db.execute(
            "SELECT DISTINCT game_id, CAST(CAST(game_date AS DATE) AS VARCHAR) "
            "FROM read_parquet(?)",
            [logs],
        ).fetchall()
    )


def convert(
    capture_dir: Path, snapshot_dir: Path, through: date, year: int = YEAR
) -> dict[str, Any]:  # noqa: E501
    """Write one capture as an archive snapshot holding regular-season games up to ``through``."""
    receipts = load_capture(capture_dir)
    snapshot_dir.mkdir(parents=True)
    names_of = {k: str(capture_dir / f"{k}.parquet") for k in ASSETS}
    with duckdb.connect() as db:
        db.execute("SET threads = 2")
        for kind in ("team", "player"):
            out = str(snapshot_dir / f"{kind}_game_logs.parquet").replace("'", "''")
            db.execute(
                f"COPY (SELECT * FROM read_parquet(?) WHERE game_id LIKE '002%' AND game_date <= ? "
                f"ORDER BY game_date, game_id, team_id{', player_id' if kind == 'player' else ''}) "
                f"TO '{out}' (FORMAT parquet)",
                [names_of[f"{kind}_logs"], through],
            )
        games = {
            g: (d, h, a)
            for g, d, h, a in db.execute(
                "SELECT game_id, strftime(CAST(game_date AS DATE), '%Y%m%d'), "
                "home_team_abbreviation, away_team_abbreviation FROM read_parquet(?) "
                "WHERE game_id LIKE '002%'",
                [names_of["schedule"]],
            ).fetchall()
        }
        days = _days(db, snapshot_dir)
        played = set(days)
        listed = dict(
            db.execute(
                "SELECT DISTINCT CAST(player_id AS BIGINT), player_name FROM read_parquet(?) "
                "WHERE player_name IS NOT NULL",
                [names_of["player_bio"]],
            ).fetchall()
        )
        rosters: dict[str, dict[int, int]] = defaultdict(dict)
        for g, player, team in db.execute(
            "SELECT game_id, CAST(player_id AS BIGINT), CAST(team_id AS BIGINT) "
            "FROM read_parquet(?)",
            [str(snapshot_dir / "player_game_logs.parquet")],
        ).fetchall():
            rosters[g][player] = team
        lineups = {
            (r[0], r[1]): (frozenset(r[2:7]), frozenset(r[7:12]))
            for r in db.execute(
                "SELECT game_id, action_number, home_player_1, home_player_2, home_player_3, "
                "home_player_4, home_player_5, away_player_1, away_player_2, away_player_3, "
                "away_player_4, away_player_5 FROM read_parquet(?)",
                [names_of["lineups"]],
            ).fetchall()
        }
        cursor = db.execute(
            "SELECT * FROM read_parquet(?) WHERE game_id LIKE '002%' ORDER BY game_id, action_id",
            [names_of["pbp"]],
        )
        columns = [c[0] for c in cursor.description or []]
        plays = [dict(zip(columns, r, strict=True)) for r in cursor.fetchall()]
    plays = [p for p in plays if p["game_id"] in played]
    if missing := played - {p["game_id"] for p in plays}:
        raise ValueError(f"box games without play-by-play: {sorted(missing)}")
    for p in plays:
        p["sub_type"] = LABELS.get((p["action_type"], p["sub_type"]), p["sub_type"])
    if len({(p["game_id"], p["action_id"]) for p in plays}) != len(plays):
        raise ValueError("an action appears twice")
    names = NamesByDay((Action(i, _fields(p)) for i, p in enumerate(plays)), days, listed)
    renamed = name_substitutes(plays, lineups, rosters, names)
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
        "substitutes_named": renamed,
        "listed_players": {str(p): n for p, n in sorted(listed.items())},
        "artifacts": artifacts,
    }
    ps.write_json(snapshot_dir / "snapshot.json", snapshot)
    return snapshot


def admit(snapshot_dir: Path) -> None:
    """Let the frozen source registry accept this snapshot's season, in this process only.

    Its parser also gets :class:`NamesByDay` in place of names learned from the whole season.
    """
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
        return original(start_year, conditional=conditional)

    season_sources.original = original  # type: ignore[attr-defined]
    ps.season_sources = season_sources
    if year not in ps.CONDITIONAL_YEARS:
        ps.CONDITIONAL_YEARS = (*ps.CONDITIONAL_YEARS, year)  # type: ignore[assignment]
    with duckdb.connect() as db:
        days = _days(db, snapshot_dir)
    listed = {int(p): n for p, n in snapshot["listed_players"].items()}
    for name in ("v3_actions", "live_from_v3"):
        _ORIGINALS.setdefault(name, vars(parser)[name])

    def v3_actions(path: Path) -> dict[str, list[Action]]:
        actions: dict[str, list[Action]] = _ORIGINALS["v3_actions"](path)
        for game, rows in actions.items():
            for action in rows:
                action.fields["gameId"] = game  # the parser's own reader leaves it out
        return actions

    def live_from_v3(
        actions: Any, forms: NamesByDay, roster: Any, blank_jumps: bool, hints: Any = None
    ) -> Any:
        known = forms.of(actions[0].fields["gameId"])
        return _ORIGINALS["live_from_v3"](
            actions, known, roster, blank_jumps=blank_jumps, hints=hints
        )

    def name_forms(actions: Iterable[Action]) -> NamesByDay:
        return NamesByDay((a for a in actions if a.fields["gameId"] in days), days, listed)

    vars(parser).update(v3_actions=v3_actions, live_from_v3=live_from_v3, name_forms=name_forms)
