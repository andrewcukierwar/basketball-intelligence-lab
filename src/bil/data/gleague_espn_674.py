"""G League player box scores from ESPN's site API, a maintainer-run capture (#674).

The official route (``stats.nba.com/stats/leaguegamelog?LeagueID=20``) is unavailable: the
``/stats/`` API refuses the maintainer's requests. ESPN serves the G League under the
``nba-development`` slug of the same undocumented site API that the #55 pregame capture already
reads (``site.api.espn.com`` is on the ADR-0051 allow-list):

* ``scoreboard?dates=YYYYMMDD`` lists one day's games. For a date ESPN has no data for, it
  returns no events and reports the current season, which is how :func:`probe_report` finds the
  first covered season.
* ``summary?event=ID`` returns the player box score of one game, keyed by ESPN athlete ID.

The capture is guarded like every ADR-0051 maintainer capture (``BIL_MAINTAINER_CAPTURE=1`` plus
``--confirm-maintainer-run``), resumable and content-addressed. ESPN's terms caution (Disney,
recorded in ADR-0085) applies: private, noncommercial research and zero redistribution.

The build maps ESPN athlete IDs to NBA ``player_id`` through the pinned SportsDataverse
``nba_crosswalk`` (#674 mirror, ``exact_name`` and ``espn_id_carry`` rows only). Players who never
reached the NBA keep a null ``nba_player_id``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import stat
import sys
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, TextIO
from zoneinfo import ZoneInfo

from bil.data.local_capture import PayloadValidator, PoliteClient, object_path
from bil.data.maintainer_capture import (
    CaptureRequest,
    check_interval,
    first_valid_observations,
    guard,
    parse_utc,
    run_capture,
)
from bil.data.pre_nba_priors import MIRROR_PINS, _write_parquet, identity_maps, verify_mirror

VERSION = "gleague-espn-674-v1"
ATTRIBUTION = "ESPN (site.api.espn.com, NBA G League); NBA IDs via SportsDataverse nba_crosswalk"
BASE = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba-development"
LEAGUE_SLUG = "nba-development"
FIRST_SEASON = 2017  # 2016-17; the probe decides where coverage really starts
LAST_SEASON = 2026  # 2025-26, the last complete season
DEFAULT_MAX_REQUESTS = 500
DEFAULT_MIN_INTERVAL = 2.5
EASTERN = ZoneInfo("America/New_York")
SEASON_TYPES = {1: "preseason", 2: "regular-season", 3: "playoffs"}
BOX_KEYS = (
    "minutes",
    "points",
    "fieldGoalsMade-fieldGoalsAttempted",
    "threePointFieldGoalsMade-threePointFieldGoalsAttempted",
    "freeThrowsMade-freeThrowsAttempted",
    "rebounds",
    "assists",
    "turnovers",
    "steals",
    "blocks",
    "offensiveRebounds",
    "defensiveRebounds",
    "fouls",
    "plusMinus",
)
COUNT_COLUMNS = (
    "minutes",
    "pts",
    "fgm",
    "fga",
    "fg3m",
    "fg3a",
    "ftm",
    "fta",
    "reb",
    "ast",
    "tov",
    "stl",
    "blk",
    "oreb",
    "dreb",
    "pf",
)


class GLeagueEspnError(RuntimeError):
    """Raised when a payload, a store or a build fails validation."""


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# --- Requests -------------------------------------------------------------------------------


def season_window(season_end: int) -> tuple[date, date]:
    """Calendar days searched for a season's games: 15 October to 30 April.

    The window covers every G League season since 2016-17, including the February-March 2021
    bubble and the 2019-20 season that stopped in March.
    """
    return date(season_end - 1, 10, 15), date(season_end, 4, 30)


def season_days(season_end: int) -> list[date]:
    first, last = season_window(season_end)
    return [first + timedelta(days=n) for n in range((last - first).days + 1)]


def probe_day(season_end: int) -> date:
    """One day per season that should have games: the third Saturday of January.

    2020-21 played only in the February-March bubble, so its probe day is 2021-02-20.
    """
    if season_end == 2021:
        return date(2021, 2, 20)
    first = date(season_end, 1, 1)
    first_saturday = first + timedelta(days=(5 - first.weekday()) % 7)
    return first_saturday + timedelta(days=14)


def scoreboard_url(day: date) -> str:
    return f"{BASE}/scoreboard?dates={day:%Y%m%d}"


def summary_url(event_id: str) -> str:
    return f"{BASE}/summary?event={event_id}"


def scoreboard_key(day: date) -> str:
    return f"scoreboard:{day:%Y%m%d}"


# --- Scoreboards ----------------------------------------------------------------------------


@dataclass(frozen=True)
class Event:
    event_id: str
    start_utc: str
    season_end: int
    season_type: int
    completed: bool


def _league_slug(payload: Mapping[str, Any]) -> str | None:
    leagues = payload.get("leagues") or []
    return leagues[0].get("slug") if leagues and isinstance(leagues[0], dict) else None


def parse_scoreboard(day: date, raw: bytes) -> tuple[int | None, list[Event]]:
    """(season ESPN reports for the day, the completed games it lists for the day).

    Unfinished events (postponed, cancelled, in progress) are skipped before any check, so a
    missing date on one of them cannot reject the day's other games.
    """
    payload = json.loads(raw)
    if not isinstance(payload, dict) or _league_slug(payload) != LEAGUE_SLUG:
        raise GLeagueEspnError(f"{day}: not a G League scoreboard")
    season = (payload["leagues"][0].get("season") or {}).get("year")
    events: list[Event] = []
    for item in payload.get("events") or []:
        if not isinstance(item, dict):
            raise GLeagueEspnError(f"{day}: event is not an object")
        status = ((item.get("status") or {}).get("type")) or {}
        if not status.get("completed"):
            continue  # postponed, cancelled or unfinished: never requested, so not validated
        event_id = str(item.get("id") or "")
        if not event_id.isdigit():
            raise GLeagueEspnError(f"{day}: event without a numeric id")
        start = parse_utc(str(item.get("date") or "").replace("Z", "+00:00"))
        # ESPN groups a day's games in US time; a late Pacific tip can fall past midnight
        # Eastern, so the next day is accepted too. Duplicates across days are merged.
        if start.astimezone(EASTERN).date() not in (day, day + timedelta(days=1)):
            raise GLeagueEspnError(f"{day}: event {event_id} starts {start}, not on the day")
        info = item.get("season") or {}
        events.append(
            Event(
                event_id=event_id,
                start_utc=start.astimezone(UTC).isoformat().replace("+00:00", "Z"),
                season_end=int(info["year"]),
                season_type=int(info["type"]),
                completed=True,
            )
        )
    if len({e.event_id for e in events}) != len(events):
        raise GLeagueEspnError(f"{day}: duplicate events")
    return (int(season) if season is not None else None), events


def validate_scoreboard(day: date) -> PayloadValidator:
    def check(raw: bytes) -> tuple[bool, str | None]:
        try:
            parse_scoreboard(day, raw)
        except Exception as exc:  # any malformed payload is a rejection, never a crash
            return False, f"{type(exc).__name__}: {exc}"
        return True, None

    return check


def scoreboard_requests(days: Iterable[date]) -> list[CaptureRequest]:
    return [
        CaptureRequest(
            key=scoreboard_key(day),
            url=scoreboard_url(day),
            validator=validate_scoreboard(day),
            meta={"kind": "scoreboard", "day": day.isoformat()},
        )
        for day in days
    ]


def _raw(store: Path, obs: Mapping[str, Any]) -> bytes:
    raw = object_path(store, str(obs["sha256"])).read_bytes()
    if _sha256(raw) != obs["sha256"]:
        raise GLeagueEspnError(f"corrupt object for {obs['key']}")
    return raw


def captured_events(store: Path) -> dict[str, Event]:
    """Every game listed on a validly captured scoreboard, by ESPN event ID."""
    events: dict[str, Event] = {}
    for key, obs in sorted(first_valid_observations(store).items()):
        if not key.startswith("scoreboard:"):
            continue
        day = date.fromisoformat(str(obs["day"]))
        if scoreboard_key(day) != key:
            raise GLeagueEspnError(f"observation key {key!r} contradicts its day")
        for event in parse_scoreboard(day, _raw(store, obs))[1]:
            events.setdefault(event.event_id, event)
    return events


# --- Summaries ------------------------------------------------------------------------------


def _int(text: Any, label: str, *, signed: bool = False) -> int:
    value = str(text).strip()
    if signed and value.startswith("+"):
        value = value[1:]
    body = value[1:] if signed and value.startswith("-") else value
    if not body.isdigit():
        raise GLeagueEspnError(f"{label}: not a whole number {text!r}")
    return int(value)


BLANK = ("--", "", "-")


def _optional_int(text: Any, label: str, *, signed: bool = False) -> int | None:
    """A whole number, or None where ESPN leaves the column blank ("--")."""
    if text is None or str(text).strip() in BLANK:
        return None
    return _int(text, label, signed=signed)


def _made_attempted(text: Any, label: str) -> tuple[int, int]:
    parts = str(text).split("-")
    if len(parts) != 2:
        raise GLeagueEspnError(f"{label}: not made-attempted {text!r}")
    made, attempted = _int(parts[0], label), _int(parts[1], label)
    if made > attempted:
        raise GLeagueEspnError(f"{label}: makes exceed attempts {text!r}")
    return made, attempted


# Narrower than BLANK on purpose: "-" is not a placeholder value seen in the captures, so a
# row using it is not skipped and still fails on its missing id.
EMPTY_STAT_VALUES = frozenset({"", "--", "0", "0-0"})


def _anonymous_empty(athlete: Mapping[str, Any]) -> bool:
    """A row with no athlete id or name and a full line of blank or zero stats.

    That is the ESPN placeholder seen in three captured games. A row with an id, a name, a
    short stat line or any recorded stat is not skipped, so its game still fails.
    """
    person = athlete.get("athlete") or {}
    if person.get("id") not in (None, "") or person.get("displayName") not in (None, ""):
        return False
    stats = athlete.get("stats") or []
    return len(stats) == len(BOX_KEYS) and all(str(v).strip() in EMPTY_STAT_VALUES for v in stats)


def parse_summary(event_id: str, raw: bytes) -> list[dict[str, Any]]:
    """One row per player who played in a completed G League game."""
    payload = json.loads(raw)
    if not isinstance(payload, dict):
        raise GLeagueEspnError(f"summary:{event_id}: payload is not an object")
    header = payload.get("header") or {}
    label = f"summary:{event_id}"
    if str(header.get("id")) != event_id:
        raise GLeagueEspnError(f"{label}: header id is {header.get('id')!r}")
    if (header.get("league") or {}).get("slug") != LEAGUE_SLUG:
        raise GLeagueEspnError(f"{label}: not a G League game")
    competitions = header.get("competitions") or []
    if len(competitions) != 1:
        raise GLeagueEspnError(f"{label}: expected one competition")
    competition = competitions[0]
    if not ((competition.get("status") or {}).get("type") or {}).get("completed"):
        raise GLeagueEspnError(f"{label}: game not completed")
    sides = {str(c["team"]["id"]): c for c in competition.get("competitors") or []}
    if len(sides) != 2:
        raise GLeagueEspnError(f"{label}: expected two teams")
    start = parse_utc(str(competition.get("date") or "").replace("Z", "+00:00"))
    season = header.get("season") or {}
    season_type = SEASON_TYPES.get(int(season["type"]), f"type-{season['type']}")
    blocks = (payload.get("boxscore") or {}).get("players") or []
    if {str(b["team"]["id"]) for b in blocks} != set(sides) or len(blocks) != 2:
        raise GLeagueEspnError(f"{label}: box score teams differ from the competitors")
    rows: list[dict[str, Any]] = []
    seen: set[int] = set()
    for block in blocks:
        team_id = str(block["team"]["id"])
        opponent = next(t for t in sides if t != team_id)
        stats = block.get("statistics") or []
        if len(stats) != 1 or tuple(stats[0].get("keys") or ()) != BOX_KEYS:
            raise GLeagueEspnError(f"{label}: unexpected box score columns")
        for athlete in stats[0].get("athletes") or []:
            values = athlete.get("stats") or []
            if athlete.get("didNotPlay") or not values:
                continue
            if _anonymous_empty(athlete):
                continue  # ESPN placeholder: no athlete and nothing recorded
            athlete_id = _int((athlete.get("athlete") or {}).get("id"), f"{label}: athlete id")
            if athlete_id <= 0 or athlete_id in seen:
                raise GLeagueEspnError(f"{label}: bad or duplicate athlete {athlete_id}")
            seen.add(athlete_id)
            where = f"{label}:{athlete_id}"
            if len(values) != len(BOX_KEYS):
                raise GLeagueEspnError(f"{where}: stats length differs from columns")
            fgm, fga = _made_attempted(values[2], where)
            fg3m, fg3a = _made_attempted(values[3], where)
            ftm, fta = _made_attempted(values[4], where)
            if fg3m > fgm or fg3a > fga:
                raise GLeagueEspnError(f"{where}: threes exceed field goals")
            row: dict[str, Any] = {
                "event_id": int(event_id),
                "start_utc": start.astimezone(UTC).isoformat().replace("+00:00", "Z"),
                "game_date": start.astimezone(EASTERN).date().isoformat(),
                "season_end": int(season["year"]),
                "season_type": season_type,
                "team_espn_id": int(team_id),
                "opponent_espn_id": int(opponent),
                "home": sides[team_id].get("homeAway") == "home",
                "espn_athlete_id": athlete_id,
                "athlete_name": (athlete.get("athlete") or {}).get("displayName"),
                "starter": bool(athlete.get("starter")),
                "minutes": _optional_int(values[0], f"{where}:MIN"),
                "pts": _int(values[1], f"{where}:PTS"),
                "fgm": fgm,
                "fga": fga,
                "fg3m": fg3m,
                "fg3a": fg3a,
                "ftm": ftm,
                "fta": fta,
                "reb": _int(values[5], f"{where}:REB"),
                "ast": _int(values[6], f"{where}:AST"),
                "tov": _int(values[7], f"{where}:TO"),
                "stl": _int(values[8], f"{where}:STL"),
                "blk": _int(values[9], f"{where}:BLK"),
                "oreb": _int(values[10], f"{where}:OREB"),
                "dreb": _int(values[11], f"{where}:DREB"),
                "pf": _int(values[12], f"{where}:PF"),
                "plus_minus": _optional_int(values[13], f"{where}:+/-", signed=True),
            }
            row["ft_points"] = ft_points(row)
            rows.append(row)
    if not rows:
        raise GLeagueEspnError(f"{label}: no players")
    return rows


def validate_summary(event_id: str) -> PayloadValidator:
    def check(raw: bytes) -> tuple[bool, str | None]:
        try:
            parse_summary(event_id, raw)
        except Exception as exc:  # any malformed payload is a rejection, never a crash
            return False, f"{type(exc).__name__}: {exc}"
        return True, None

    return check


def summary_requests(events: Mapping[str, Event], seasons: Sequence[int]) -> list[CaptureRequest]:
    """Box-score requests for completed regular-season and playoff games in ``seasons``."""
    wanted = set(seasons)
    return [
        CaptureRequest(
            key=f"summary:{e.event_id}",
            url=summary_url(e.event_id),
            validator=validate_summary(e.event_id),
            meta={"kind": "summary", "event_id": e.event_id, "season_end": e.season_end},
        )
        for e in sorted(events.values(), key=lambda e: (e.start_utc, e.event_id))
        if e.completed and e.season_end in wanted and e.season_type in (2, 3)
    ]


# --- Probe ----------------------------------------------------------------------------------


def _probe_event(store: Path, season_end: int) -> Event | None:
    """The first completed regular-season game on a season's captured probe day."""
    obs = first_valid_observations(store).get(scoreboard_key(probe_day(season_end)))
    if obs is None:
        return None
    events = parse_scoreboard(probe_day(season_end), _raw(store, obs))[1]
    eligible = [e for e in events if e.season_end == season_end and e.season_type == 2]
    return min(eligible, key=lambda e: (e.start_utc, e.event_id)) if eligible else None


def run_probe(
    store: Path,
    seasons: Sequence[int],
    *,
    client: PoliteClient,
    confirmed: bool,
    env: Mapping[str, str] | None = None,
    now_fn: Callable[[], datetime] = lambda: datetime.now(UTC),
    sleep_fn: Callable[[float], None] = time.sleep,
    log: TextIO | None = None,
) -> dict[str, Any]:
    """One scoreboard per season, then one box score per covered season (about 20 requests)."""
    common: dict[str, Any] = {
        "client": client,
        "version": VERSION,
        "attribution": ATTRIBUTION,
        "confirmed": confirmed,
        "env": env,
        "now_fn": now_fn,
        "log": log,
    }
    days = [probe_day(s) for s in seasons]
    run_capture(store, scoreboard_requests(days), max_requests=len(days), **common)
    picks = [e for e in (_probe_event(store, s) for s in seasons) if e is not None]
    if picks:
        sleep_fn(1.1)  # run directories are stamped to the second
        events = {e.event_id: e for e in picks}
        run_capture(store, summary_requests(events, seasons), max_requests=len(picks), **common)
    return probe_report(store, seasons)


def probe_report(store: Path, seasons: Sequence[int]) -> dict[str, Any]:
    """For each season's probe day: games found, the season ESPN reported and whether one of
    its box scores passed validation (the column set is the one this parser expects)."""
    done = first_valid_observations(store)
    report: dict[str, Any] = {}
    for season_end in seasons:
        day = probe_day(season_end)
        obs = done.get(scoreboard_key(day))
        if obs is None:
            report[str(season_end)] = {"day": day.isoformat(), "captured": False}
            continue
        reported, events = parse_scoreboard(day, _raw(store, obs))
        report[str(season_end)] = {
            "day": day.isoformat(),
            "captured": True,
            "games": len(events),
            "reported_season": reported,
            "covered": bool(events) and reported == season_end,
        }
        pick = _probe_event(store, season_end)
        if pick is not None:
            report[str(season_end)]["box_score_event"] = pick.event_id
            report[str(season_end)]["box_score_ok"] = f"summary:{pick.event_id}" in done
    return report


# --- Build ----------------------------------------------------------------------------------


def read_rows(store: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for key, obs in sorted(first_valid_observations(store).items()):
        if not key.startswith("summary:"):
            continue
        event_id = key.removeprefix("summary:")
        if str(obs.get("event_id")) != event_id:
            raise GLeagueEspnError(f"observation key {key!r} contradicts its event")
        for row in parse_summary(event_id, _raw(store, obs)):
            row.update(
                observed_utc=obs["observed_utc"],
                received_utc=obs["received_utc"],
                sha256=obs["sha256"],
            )
            rows.append(row)
    return rows


def schema() -> dict[str, str]:
    columns = {
        "event_id": "BIGINT",
        "start_utc": "VARCHAR",
        "game_date": "DATE",
        "season_end": "INTEGER",
        "season_type": "VARCHAR",
        "team_espn_id": "BIGINT",
        "opponent_espn_id": "BIGINT",
        "home": "BOOLEAN",
        "espn_athlete_id": "BIGINT",
        "nba_player_id": "BIGINT",
        "athlete_name": "VARCHAR",
        "starter": "BOOLEAN",
    }
    columns.update({c: "INTEGER" for c in COUNT_COLUMNS})
    columns.update(
        {
            "plus_minus": "INTEGER",
            "ft_points": "INTEGER",
            "observed_utc": "VARCHAR",
            "received_utc": "VARCHAR",
            "sha256": "VARCHAR",
        }
    )
    return columns


def ft_points(row: Mapping[str, Any]) -> int:
    """Points not explained by field goals.

    The G League's single-free-throw rule makes one free throw worth one to three points
    (Inferred from the box scores), so this is not ``ftm``.
    """
    return int(row["pts"]) - 2 * (int(row["fgm"]) - int(row["fg3m"])) - 3 * int(row["fg3m"])


def consistency(rows: Iterable[Mapping[str, Any]]) -> dict[str, int]:
    """Counts of box-score identities that fail (reported, not raised: ESPN data errors).

    ``ft_points_out_of_range``: free-throw points outside one to three per make.
    ``ft_points_above_ftm``: rows where a free throw was worth more than one point.
    """
    counts = {
        "rows": 0,
        "ft_points_out_of_range": 0,
        "ft_points_above_ftm": 0,
        "rebounds_mismatch": 0,
    }
    for row in rows:
        counts["rows"] += 1
        free = ft_points(row)
        counts["ft_points_out_of_range"] += int(not row["ftm"] <= free <= 3 * row["ftm"])
        counts["ft_points_above_ftm"] += int(free > row["ftm"])
        counts["rebounds_mismatch"] += int(row["oreb"] + row["dreb"] != row["reb"])
    return counts


def build(
    output: Path,
    *,
    store: Path,
    mirror_dir: Path,
    pins: Mapping[tuple[str, int], tuple[str, int, int]] = MIRROR_PINS,
) -> dict[str, Any]:
    """Write ``gleague_espn_player_game.parquet`` and ``coverage.json`` into a new directory."""
    if output.exists():
        raise GLeagueEspnError(f"output already exists: {output}")
    rows = read_rows(store)
    if not rows:
        raise GLeagueEspnError("no valid box scores in the store")
    espn_to_nba = identity_maps(verify_mirror(mirror_dir, pins)).espn_to_nba
    for row in rows:
        link = espn_to_nba.get(str(row["espn_athlete_id"]))
        row["nba_player_id"] = link[0] if link else None
    events = captured_events(store)
    captured = {int(r["event_id"]) for r in rows}
    by_season: dict[str, dict[str, Any]] = {}
    for row in rows:
        entry = by_season.setdefault(
            f"{row['season_end']}:{row['season_type']}",
            {"games": set(), "player_games": 0, "athletes": set(), "linked": set(), "listed": 0},
        )
        entry["games"].add(row["event_id"])
        entry["player_games"] += 1
        entry["athletes"].add(row["espn_athlete_id"])
        if row["nba_player_id"] is not None:
            entry["linked"].add(row["espn_athlete_id"])
    for event in events.values():
        if event.completed and event.season_type in (2, 3):
            kind = SEASON_TYPES[event.season_type]
            entry = by_season.setdefault(
                f"{event.season_end}:{kind}",
                {
                    "games": set(),
                    "player_games": 0,
                    "athletes": set(),
                    "linked": set(),
                    "listed": 0,
                },
            )
            entry["listed"] += 1
    record: dict[str, Any] = {
        "version": VERSION,
        "attribution": ATTRIBUTION,
        "rows": len(rows),
        "games": len(captured),
        "completed_games_listed": sum(
            1 for e in events.values() if e.completed and e.season_type in (2, 3)
        ),
        "by_season": {
            k: {
                "games": len(v["games"]),
                "completed_games_listed": v["listed"],
                "player_games": v["player_games"],
                "athletes": len(v["athletes"]),
                "athletes_with_nba_id": len(v["linked"]),
            }
            for k, v in sorted(by_season.items())
        },
        "consistency": consistency(rows),
        "files": {},
    }
    staging = output.with_name(f".{output.name}.staging-{os.getpid()}")
    staging.mkdir(parents=True)
    try:
        table = staging / "gleague_espn_player_game.parquet"
        _write_parquet(rows, schema(), table, "event_id, espn_athlete_id")
        record["files"][table.name] = _sha256(table.read_bytes())
        (staging / "coverage.json").write_text(
            json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        (staging / "coverage.json").chmod(stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    staging.rename(output)
    return record


# --- Clock ----------------------------------------------------------------------------------


def rows_as_of(
    rows: Iterable[Mapping[str, Any]], origin_date: date, origin_utc: datetime | None = None
) -> list[Mapping[str, Any]]:
    """Games played strictly before the origin date and, if given, received before it."""
    if origin_utc is not None and origin_utc.utcoffset() is None:
        raise GLeagueEspnError("origin_utc must be timezone-aware")
    if origin_utc is not None and not (
        origin_date <= origin_utc.astimezone(UTC).date() <= origin_date + timedelta(days=1)
    ):
        raise GLeagueEspnError("origin_utc must fall on origin_date or the next UTC day")
    out: list[Mapping[str, Any]] = []
    for row in rows:
        played = row["game_date"]
        if (date.fromisoformat(played) if isinstance(played, str) else played) >= origin_date:
            continue
        if origin_utc is not None and parse_utc(str(row["received_utc"])) >= origin_utc:
            continue
        out.append(row)
    return out


# --- Capture loop ---------------------------------------------------------------------------


def capture_all(
    store: Path,
    seasons: Sequence[int],
    *,
    client: PoliteClient,
    max_requests: int,
    confirmed: bool,
    env: Mapping[str, str] | None = None,
    now_fn: Callable[[], datetime] = lambda: datetime.now(UTC),
    sleep_fn: Callable[[float], None] = time.sleep,
    log: TextIO | None = None,
) -> list[dict[str, Any]]:
    """Capture scoreboards, then box scores of the games they list, within one budget.

    Each pass requests every pending scoreboard and every box score known so far. A new pass
    starts only when the previous pass finished and its scoreboards listed games not requested
    before. A request cap or a run of failures ends the loop. A request that keeps failing is
    tried once per pass, never more within a run, and again only on a later invocation.
    """
    days = [d for s in seasons for d in season_days(s)]
    budget = max_requests
    passes: list[dict[str, Any]] = []
    known: set[str] = set()
    while budget > 0:
        requests = scoreboard_requests(days) + summary_requests(captured_events(store), seasons)
        keys = {r.key for r in requests}
        if passes and keys <= known:
            break  # no new games were listed; only earlier failures remain
        known = keys
        manifest = run_capture(
            store,
            requests,
            client=client,
            version=VERSION,
            attribution=ATTRIBUTION,
            max_requests=budget,
            confirmed=confirmed,
            env=env,
            now_fn=now_fn,
            log=log,
        )
        passes.append(manifest)
        budget -= int(manifest["counts"]["attempted"])
        if manifest["stop_reason"] != "complete":
            break
        sleep_fn(1.1)  # run directories are stamped to the second
    return passes


# --- CLI ------------------------------------------------------------------------------------


def _seasons(first: int, last: int) -> list[int]:
    if first > last or last > LAST_SEASON:
        raise SystemExit(f"seasons must run from first to at most {LAST_SEASON}")
    return list(range(first, last + 1))


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ESPN G League box scores (#674).")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("probe", "capture"):
        p = sub.add_parser(name)
        p.add_argument("store", type=Path)
        p.add_argument("--first-season", type=int, default=FIRST_SEASON)
        p.add_argument("--last-season", type=int, default=LAST_SEASON)
        p.add_argument("--min-interval", type=float, default=DEFAULT_MIN_INTERVAL)
        p.add_argument("--confirm-maintainer-run", action="store_true")
        if name == "capture":
            p.add_argument("--max-requests", type=int, default=DEFAULT_MAX_REQUESTS)
    bld = sub.add_parser("build")
    bld.add_argument("output", type=Path)
    bld.add_argument("--store", type=Path, required=True)
    bld.add_argument("--mirror", type=Path, required=True)
    args = parser.parse_args(argv)

    if args.command == "build":
        record = build(args.output, store=args.store, mirror_dir=args.mirror)
        summary = {k: record[k] for k in ("rows", "games", "completed_games_listed", "files")}
        print(json.dumps(summary, indent=2, sort_keys=True))
        return 0

    guard(os.environ, args.confirm_maintainer_run, what=VERSION, hosts="ESPN (site.api.espn.com)")
    check_interval(args.min_interval)
    seasons = _seasons(args.first_season, args.last_season)
    client = PoliteClient(min_interval=args.min_interval)
    if args.command == "probe":
        report = run_probe(
            args.store,
            seasons,
            client=client,
            confirmed=args.confirm_maintainer_run,
            log=sys.stderr,
        )
        print(json.dumps(report, indent=2))
        return 0

    passes = capture_all(
        args.store,
        seasons,
        client=client,
        max_requests=args.max_requests,
        confirmed=args.confirm_maintainer_run,
        log=sys.stderr,
    )
    print(json.dumps(passes[-1] if passes else {}, indent=2, sort_keys=True))
    return 2 if passes and passes[-1]["stop_reason"] == "consecutive_failures" else 0


if __name__ == "__main__":
    sys.exit(main())
