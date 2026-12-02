"""As-of roster and availability minutes for a separately registered pregame forecast."""

from __future__ import annotations

import json
import math
import re
import unicodedata
from bisect import bisect_left
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo

from bil.data.availability_report import Report, TeamSubmission, load_snapshot
from bil.features.box import Appearance
from bil.models.team_outcomes import HISTORY_GAMES, TEAM_MINUTES, BoxIndex

VERSION = "availability-minutes-issue-170-v1"
EASTERN = ZoneInfo("America/New_York")
WEIGHTS = {"available": 1.0, "probable": 0.85, "questionable": 0.50, "doubtful": 0.25, "out": 0.0}
DIGEST = re.compile(r"[0-9a-f]{64}")


def _clock(value: datetime) -> datetime:
    if value.utcoffset() is None:
        raise ValueError("pregame clocks must include a timezone")
    return value


def _pin(value: str) -> str:
    if not DIGEST.fullmatch(value):
        raise ValueError("pregame source must have a SHA-256 pin")
    return value


def _name(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).split()).casefold()


def _report_player_key(value: str) -> str:
    """Match report spelling variants without reordering or dropping name components."""
    decomposed = unicodedata.normalize("NFD", _name(value))
    unaccented = "".join(char for char in decomposed if not unicodedata.combining(char))
    return re.sub(r" *- *", "-", unaccented)


@dataclass(frozen=True)
class Member:
    player_id: int
    team_id: str
    report_name: str


@dataclass(frozen=True)
class RosterSnapshot:
    """Verified membership effective at a source snapshot and known at its receipt."""

    effective_at: datetime
    available_at: datetime
    sha256: str
    complete_teams: frozenset[str]
    members: tuple[Member, ...]


@dataclass(frozen=True)
class RosterEvent:
    """Verified effective and availability clocks for a membership change."""

    player_id: int
    destination: str | None
    report_name: str | None
    effective_at: datetime
    available_at: datetime
    sha256: str


@dataclass(frozen=True)
class RosterAt:
    origin: datetime
    teams: frozenset[str]
    members: Mapping[int, Member]
    source_sha256: tuple[str, ...]


def roster_at(
    snapshot: RosterSnapshot, events: Sequence[RosterEvent], origin: datetime
) -> RosterAt:
    origin = _clock(origin)
    effective, available = _clock(snapshot.effective_at), _clock(snapshot.available_at)
    if effective > origin or available > origin:
        raise ValueError("no eligible roster snapshot before this game")
    roster = {member.player_id: member for member in snapshot.members}
    if len(roster) != len(snapshot.members) or any(
        player <= 0 or not member.team_id or not _name(member.report_name)
        for player, member in roster.items()
    ):
        raise ValueError("invalid or duplicate roster members")
    changes: dict[tuple[int, datetime], list[RosterEvent]] = defaultdict(list)
    for event in events:
        known = _clock(event.available_at)
        applies = _clock(event.effective_at)
        if known <= origin and effective < applies <= origin:
            changes[event.player_id, applies].append(event)
    sources = {_pin(snapshot.sha256)}
    for (player, _), items in sorted(changes.items(), key=lambda item: item[0][1]):
        outcomes = {(item.destination, _name(item.report_name or "")) for item in items}
        if player <= 0 or len(outcomes) != 1:
            raise ValueError("ambiguous as-of transaction")
        sources.update(_pin(item.sha256) for item in items)
        event = items[0]
        if event.destination is None:
            roster.pop(player, None)
        elif event.destination and event.report_name and _name(event.report_name):
            roster[player] = Member(player, event.destination, event.report_name)
        else:
            raise ValueError("arrival lacks a verified report identity")
    return RosterAt(origin, snapshot.complete_teams, roster, tuple(sorted(sources)))


@dataclass(frozen=True)
class BoxGameCapture:
    """Complete postgame box rows at a verified, immutable observation."""

    season: int
    game_id: str
    available_at: datetime
    sha256: str
    rows: tuple[Appearance, ...]


@dataclass(frozen=True)
class BoxAt:
    origin: datetime
    index: BoxIndex
    source_sha256: tuple[str, ...]


def box_at(captures: Sequence[BoxGameCapture], origin: datetime) -> BoxAt:
    origin = _clock(origin)
    day = origin.astimezone(EASTERN).date()
    newest: dict[str, BoxGameCapture] = {}
    for capture in captures:
        seen = _clock(capture.available_at)
        if seen > origin:
            continue
        if not capture.rows or any(row.game_id != capture.game_id for row in capture.rows):
            raise ValueError("invalid final box capture")
        days = {row.game_date for row in capture.rows}
        if len(days) != 1 or len({row.key for row in capture.rows}) != len(capture.rows):
            raise ValueError("ambiguous final box rows")
        _pin(capture.sha256)
        current = newest.get(capture.game_id)
        if current is None or capture.available_at > current.available_at:
            newest[capture.game_id] = capture
        elif capture.available_at == current.available_at and capture != current:
            raise ValueError("conflicting versions at the same box receipt clock")
    logs: dict[int, list[Appearance]] = defaultdict(list)
    eligible = [item for item in newest.values() if item.rows[0].game_date < day]
    for selected in eligible:
        logs[selected.season].extend(selected.rows)
    return BoxAt(origin, BoxIndex.build(logs), tuple(sorted({item.sha256 for item in eligible})))


def retrospective_roster(index: BoxIndex, day: date) -> dict[int, str]:
    """Recorded membership through the preceding official date for development parity."""
    return {
        player: team
        for player in index.player_days
        if (team := index.last_team(player, day)) is not None
    }


def _earlier(index: BoxIndex, season: int, team: str, day: date) -> list[tuple[date, str]]:
    history = index.team_games.get((season, team), [])
    return history[: bisect_left(history, (day, ""))][-HISTORY_GAMES:]


def _scale(minutes: Mapping[int, float]) -> dict[int, float]:
    total = math.fsum(minutes.values())
    return (
        {player: value * TEAM_MINUTES / total for player, value in minutes.items() if value > 0}
        if total
        else {}
    )


def roster_minutes(
    index: BoxIndex,
    season: int,
    team: str,
    day: date,
    membership: Mapping[int, str],
    *,
    seed_trades: bool,
) -> tuple[dict[int, float], int, int]:
    games = _earlier(index, season, team, day) or _earlier(index, season - 1, team, day)
    if not games:
        return {}, 0, 0
    weights: dict[int, float] = defaultdict(float)
    for _, key in games:
        for player, value in index.minutes.get((key, team), {}).items():
            if membership.get(player) == team:
                weights[player] += value / len(games)
    seeded = 0
    eligible = {p for p, member_team in membership.items() if member_team == team}
    if seed_trades:
        for player in sorted(eligible):
            previous = index.last_team(player, day)
            if previous is None or previous == team:
                continue
            earlier = _earlier(index, season, previous, day) or _earlier(
                index, season - 1, previous, day
            )
            if earlier:
                value = math.fsum(
                    index.minutes.get((key, previous), {}).get(player, 0) for _, key in earlier
                ) / len(earlier)
                if value > 0:
                    weights[player] = value
                    seeded += 1
    return _scale(weights), seeded, len(eligible - set(weights))


@dataclass(frozen=True)
class Pregame:
    season: int
    game_id: str
    matchup: str
    scheduled_tip: datetime
    schedule_available_at: datetime
    schedule_sha256: str
    home_id: str
    away_id: str
    home_report_name: str
    away_report_name: str


@dataclass(frozen=True)
class ReportParent:
    report: Report
    game_id: str
    schedule_sha256: str
    crosswalk_sha256: str


def load_game_report(directory: Path, game: Pregame) -> ReportParent:
    report = load_snapshot(directory)
    manifest = json.loads((directory / "manifest.json").read_bytes())
    path = directory / "matchups.json"
    crosswalk = manifest["outputs"]["matchups.json"]
    body = path.read_bytes()
    if (
        sha256(body).hexdigest() != crosswalk
        or manifest["outputs"]["report.pdf"] != report.pdf_sha256
    ):
        raise ValueError("game report crosswalk is unpinned")
    schedule = manifest["schedule"]
    if (
        schedule["manifest_sha256"] != game.schedule_sha256
        or _clock(datetime.fromisoformat(schedule["retrieved_at"])) != game.schedule_available_at
    ):
        raise ValueError("report crosswalk uses a different schedule revision")
    links = [row for row in json.loads(body) if row.get("game_id") == game.game_id]
    if len(links) != 1:
        raise ValueError("report crosswalk lacks one exact game identity")
    item = links[0]
    if (
        item["game_date"] != game.scheduled_tip.astimezone(EASTERN).date().isoformat()
        or item["matchup"] != game.matchup
        or item["status"] != "before_scheduled_tip"
        or _clock(datetime.fromisoformat(item["scheduled_tip_at"])) != game.scheduled_tip
    ):
        raise ValueError("report crosswalk does not verify this game and schedule")
    return ReportParent(report, game.game_id, game.schedule_sha256, crosswalk)


@dataclass(frozen=True)
class TeamForecast:
    baseline: Mapping[int, float]
    candidate: Mapping[int, float]
    coverage: str
    trade_seeds: int
    cold_roster_players: int
    unmatched_players: tuple[str, ...] = ()


@dataclass(frozen=True)
class GameForecast:
    game_id: str
    origin: datetime
    generated_at: datetime
    schedule_sha256: str
    roster_sha256: tuple[str, ...]
    box_sha256: tuple[str, ...]
    pdf_sha256: str | None
    crosswalk_sha256: str | None
    teams: Mapping[str, TeamForecast]


def _adjust(
    baseline: dict[int, float],
    players: Mapping[int, Member],
    submission: TeamSubmission | None,
    *,
    allow_unmatched_players: bool = False,
) -> tuple[dict[int, float], str, tuple[str, ...]]:
    if (
        submission is None
        or submission.status not in ("reported", "no_injuries")
        or submission.issues
    ):
        return baseline, "unusable_team_submission", ()
    by_name: dict[str, list[int]] = defaultdict(list)
    for player, member in players.items():
        by_name[_report_player_key(member.report_name)].append(player)
    factors: dict[int, float] = {}
    unmatched: list[str] = []
    for entry in submission.players:
        matches = by_name[_report_player_key(entry.name)]
        if (
            entry.status not in WEIGHTS
            or len(matches) > 1
            or (len(matches) == 1 and matches[0] in factors)
        ):
            return baseline, "ambiguous_player_crosswalk", ()
        if len(matches) == 0:
            if not allow_unmatched_players:
                return baseline, "ambiguous_player_crosswalk", ()
            unmatched.append(entry.name)
            continue
        factors[matches[0]] = WEIGHTS[entry.status]
    candidate = _scale(
        {player: value * factors.get(player, 1.0) for player, value in baseline.items()}
    )
    if not candidate:
        return baseline, "all_adjusted_weights_zero", tuple(unmatched)
    label = "availability_with_unmatched" if unmatched else "availability"
    return candidate, label, tuple(unmatched)


def forecast_minutes(
    game: Pregame,
    roster: RosterAt,
    box: BoxAt,
    parents: Sequence[ReportParent],
    generated_at: datetime,
    *,
    allow_unmatched_players: bool = False,
) -> GameForecast:
    if (
        not game.home_id
        or not game.away_id
        or game.home_id == game.away_id
        or len({_name(game.home_report_name), _name(game.away_report_name)} - {""}) != 2
    ):
        raise ValueError("pregame schedule needs two distinct official and report teams")
    tip = _clock(game.scheduled_tip)
    origin = tip - timedelta(minutes=30)
    if (
        _clock(game.schedule_available_at) > origin
        or roster.origin != origin
        or box.origin != origin
        or not origin <= _clock(generated_at) <= tip - timedelta(minutes=25)
    ):
        raise ValueError("schedule, roster or forecast is outside the registered pregame clock")
    _pin(game.schedule_sha256)
    if not roster.source_sha256:
        raise ValueError("roster forecast requires a pinned source")
    for source in (*roster.source_sha256, *box.source_sha256):
        _pin(source)
    day = tip.astimezone(EASTERN).date()
    eligible = [
        parent
        for parent in parents
        if parent.game_id == game.game_id
        and parent.schedule_sha256 == game.schedule_sha256
        and origin - timedelta(hours=24)
        < parent.report.published_at
        <= parent.report.available_at
        <= origin
    ]
    selected = max(
        eligible, key=lambda p: (p.report.published_at, p.report.available_at), default=None
    )
    if selected is not None:
        tied = {
            (parent.report.pdf_sha256, parent.crosswalk_sha256)
            for parent in eligible
            if (parent.report.published_at, parent.report.available_at)
            == (selected.report.published_at, selected.report.available_at)
        }
        if len(tied) != 1:
            selected = None
    if selected is not None:
        _pin(selected.report.pdf_sha256)
        _pin(selected.crosswalk_sha256)
    assignment = {player: member.team_id for player, member in roster.members.items()}
    teams = {}
    for team, report_name in (
        (game.home_id, game.home_report_name),
        (game.away_id, game.away_report_name),
    ):
        baseline, trades, cold = roster_minutes(
            box.index, game.season, team, day, assignment, seed_trades=True
        )
        if team not in roster.teams or not baseline:
            teams[team] = TeamForecast({}, {}, "unavailable_roster_or_history", trades, cold)
            continue
        unmatched: tuple[str, ...] = ()
        if selected is None:
            candidate, reason = baseline, "no_eligible_report"
        else:
            matches = [
                item
                for item in selected.report.submissions
                if item.game_date == day
                and item.matchup == game.matchup
                and _name(item.team) == _name(report_name)
            ]
            submission = matches[0] if len(matches) == 1 else None
            members = {p: m for p, m in roster.members.items() if m.team_id == team}
            candidate, reason, unmatched = _adjust(
                baseline,
                members,
                submission,
                allow_unmatched_players=allow_unmatched_players,
            )
        teams[team] = TeamForecast(baseline, candidate, reason, trades, cold, unmatched)
    return GameForecast(
        game.game_id,
        origin,
        generated_at,
        game.schedule_sha256,
        roster.source_sha256,
        box.source_sha256,
        selected.report.pdf_sha256 if selected else None,
        selected.crosswalk_sha256 if selected else None,
        teams,
    )


def freeze_forecast(forecast: GameForecast, target: Path, frozen_at: datetime) -> str:
    """Publish one immutable prediction and its input receipts at the registered deadline."""
    if (
        not forecast.origin
        <= forecast.generated_at
        <= _clock(frozen_at)
        <= (forecast.origin + timedelta(minutes=5))
    ):
        raise ValueError("the forecast missed its pregame publication deadline")
    if target.exists():
        raise FileExistsError(target)
    record = asdict(forecast)
    record["version"] = VERSION
    record["origin"] = forecast.origin.isoformat()
    record["generated_at"] = forecast.generated_at.isoformat()
    record["frozen_at"] = frozen_at.isoformat()
    payload = (json.dumps(record, sort_keys=True, allow_nan=False) + "\n").encode()
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".availability-forecast-", dir=target.parent) as temporary:
        stage = Path(temporary) / "forecast"
        stage.mkdir(mode=0o700)
        (stage / "forecast.json").write_bytes(payload)
        stage.rename(target)
    return sha256(payload).hexdigest()
