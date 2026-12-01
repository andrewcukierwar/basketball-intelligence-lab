"""Prospective roster census from the SportsDataverse roster mirror (#256, ADR-0048).

Each verified ``roster`` asset in a mirror capture (``bil.data.mirror_capture``) becomes one
dated :class:`bil.models.availability_minutes.RosterSnapshot`, the #170 contract:

* ``effective_at == available_at == retrieved_at`` of the capture. The census is therefore known
  strictly from the moment this project retrieved it, never earlier. An explicit later
  ``effective_at`` is accepted; an earlier one is refused.
* ``sha256`` is the digest of the stored roster parquet, so every origin built from a census
  carries a pin to immutable bytes.
* ``complete_teams`` lists only teams whose rows look complete (at least ``MIN_TEAM_MEMBERS``).
  A mirror whose ``updated_at`` is older than ``MAX_MIRROR_LAG`` before retrieval, or whose
  ``updated_at`` is unknown, claims **no** team (fail closed), because the bytes then describe
  an earlier instant than the retrieval clock we stamp on them.
* Players that cannot be placed safely are not members. They are listed in ``unknown_players``:
  a player with no provable injury-report spelling (``report_name``) or with more than one row.
  Consumers must treat them as unknown, exactly like ``blocked_players``.

The mirror is **one row per player** with the current team and no dates. It is a census of the
state at the mirror's refresh, not a history. A traded player appears once, with the newer team.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import duckdb

from bil.data.mirror_capture import (
    CaptureError,
    MirrorCapture,
    list_captures,
    load_mirror_capture,
)
from bil.data.player_identity import (
    DEPARTURES,
    RosterBuild,
    blocked_players,
    effective_instant,
    report_name,
)
from bil.models.availability_minutes import Member, RosterAt, RosterEvent, RosterSnapshot, roster_at

MIN_TEAM_MEMBERS = 13
EXPECTED_TEAMS = 30
MAX_MIRROR_LAG = timedelta(hours=36)
REQUIRED_COLUMNS = {"team_id", "player_id", "player", "season"}


class CensusError(ValueError):
    """Raised when a roster capture cannot be turned into a trustworthy census."""


@dataclass(frozen=True)
class RosterCensus:
    capture: str
    snapshot: RosterSnapshot
    unknown_players: frozenset[int]
    flags: tuple[str, ...]
    rows: int
    mirror_lag: timedelta | None
    manifest_sha256: str
    updated_at: datetime | None = (
        None  # publisher asset ``updated_at``: when the bytes were uploaded
    )
    unknown_teams: frozenset[str] = frozenset()  # teams with a row we could not place


def _utc(value: datetime) -> datetime:
    if value.utcoffset() is None:
        raise CensusError("census clocks must include a timezone")
    return value.astimezone(UTC)


def build_roster_census(
    root: Path,
    capture: MirrorCapture,
    *,
    effective_at: datetime | None = None,
) -> RosterCensus:
    """Turn the roster asset of a verified capture into a dated ``RosterSnapshot``."""
    asset = capture.asset("roster")
    if asset is None:
        raise CensusError("capture has no roster asset (failed or not requested)")
    retrieved = _utc(asset.retrieved_at)
    effective = retrieved if effective_at is None else _utc(effective_at)
    if effective < retrieved:
        raise CensusError("a census cannot be effective before it was retrieved")
    flags: list[str] = []
    updated: datetime | None = None
    lag: timedelta | None = None
    if asset.release_updated_at is None:
        flags.append("mirror_updated_at_unknown")
    else:
        try:
            updated = _utc(datetime.fromisoformat(asset.release_updated_at.replace("Z", "+00:00")))
        except ValueError as error:
            raise CensusError(
                f"malformed release updated_at: {asset.release_updated_at!r}"
            ) from error
        lag = retrieved - updated
        if lag < timedelta(0):
            raise CensusError("the mirror claims an update after the capture was retrieved")
        if lag > MAX_MIRROR_LAG:
            flags.append("stale_mirror")
    with duckdb.connect() as connection:
        described = connection.execute(
            "DESCRIBE SELECT * FROM read_parquet(?)", [str(root / asset.path)]
        ).fetchall()
        missing = REQUIRED_COLUMNS - {str(r[0]) for r in described}
        if missing:
            raise CensusError(f"roster asset lacks columns: {sorted(missing)}")
        rows = connection.execute(
            "SELECT team_id, player_id, player, season FROM read_parquet(?)",
            [str(root / asset.path)],
        ).fetchall()
    seasons = {r[3] for r in rows}
    if seasons != {capture.season_end_year}:
        raise CensusError(
            f"roster seasons {sorted(map(str, seasons))} differ from the capture's "
            f"season_end_year {capture.season_end_year}"
        )
    seen = Counter(r[1] for r in rows)
    members: list[Member] = []
    unknown: set[int] = set()
    unknown_teams: set[str] = set()
    per_team: Counter[str] = Counter()
    for team_id, player_id, display, _ in rows:
        valid_player = player_id is not None and int(player_id) > 0
        if team_id is None:
            flags.append("row_without_team")
            continue
        team = str(int(team_id))
        if not valid_player:
            flags.append("row_without_identity")
            unknown_teams.add(team)
            continue
        player = int(player_id)
        spelling = report_name(display)
        if seen[player] > 1 or spelling is None:
            unknown.add(player)
            unknown_teams.add(team)
            continue
        members.append(Member(player, team, spelling))
        per_team[team] += 1
    members = [m for m in members if m.player_id not in unknown]
    # A team with a row we could not place is not complete: its roster would silently lack him.
    complete = frozenset(
        t for t, n in per_team.items() if n >= MIN_TEAM_MEMBERS and t not in unknown_teams
    )
    if len(complete) != EXPECTED_TEAMS:
        flags.append("fewer_than_30_complete_teams")
    if (
        "stale_mirror" in flags
        or "mirror_updated_at_unknown" in flags
        or "row_without_team" in flags
    ):
        complete = frozenset()
    if unknown:
        flags.append("unknown_players_present")
    snapshot = RosterSnapshot(
        effective_at=effective,
        available_at=retrieved,
        sha256=asset.sha256,
        complete_teams=complete,
        members=tuple(sorted(members, key=lambda m: m.player_id)),
    )
    return RosterCensus(
        capture=capture.directory.name,
        snapshot=snapshot,
        unknown_players=frozenset(unknown),
        flags=tuple(dict.fromkeys(flags)),
        rows=len(rows),
        mirror_lag=lag,
        manifest_sha256=capture.manifest_sha256,
        updated_at=updated,
        unknown_teams=frozenset(unknown_teams),
    )


def census_series(root: Path, rejected: dict[str, str] | None = None) -> list[RosterCensus]:
    """One census per verified capture that holds a roster asset, oldest first.

    A capture whose roster asset cannot become a trustworthy census is left out and, when
    ``rejected`` is given, listed there with the reason. Receipts that fail verification raise.
    """
    series = []
    for name in list_captures(root):
        capture = load_mirror_capture(root, name)
        if capture.asset("roster") is None:
            continue
        try:
            series.append(build_roster_census(root, capture))
        except CensusError as error:
            if rejected is not None:
                rejected[name] = str(error)
    return sorted(series, key=lambda c: c.snapshot.available_at)


def latest_census(series: Sequence[RosterCensus], origin: datetime) -> RosterCensus | None:
    """Newest census usable at ``origin`` (known and effective no later than it).

    Newest is best: every block or event it already reflects is superseded, which keeps
    ``blocked_players`` and ``roster_at`` small. Stale censuses (no complete teams) are skipped.
    """
    origin = _utc(origin)
    usable = [
        c
        for c in series
        if c.snapshot.complete_teams
        and _utc(c.snapshot.available_at) <= origin
        and _utc(c.snapshot.effective_at) <= origin
    ]
    return max(usable, key=lambda c: c.snapshot.available_at, default=None)


@dataclass(frozen=True)
class CensusRoster:
    roster: RosterAt
    unknown_players: frozenset[int]
    census: str


def roster_from_census(
    census: RosterCensus,
    build: RosterBuild,
    origin: datetime,
    extra_events: Sequence[RosterEvent] = (),
) -> CensusRoster:
    """Roster at ``origin`` from a census plus the #217 events, with per-player unknowns.

    The snapshot is dated at retrieval but its bytes reflect the mirror at ``updated_at``,
    possibly many hours earlier. So an event effective in (``updated_at``, ``effective_at``]
    is in neither the bytes nor ``roster_at``'s window (which only applies events strictly after
    the snapshot). Every event known by ``origin`` is therefore classified:

    * effective after ``census.effective_at``: ``roster_at`` applies it; a *blocking* one makes
      the player unknown (``blocked_players`` with ``snapshot_effective_at=updated_at``).
    * effective in the lag window: the player is unknown, blocking or not.
    * effective at or before ``updated_at`` and blocking: a later clean event can supersede
      it when the census agrees with that later outcome. Otherwise the census must agree
      with the block itself (destination equals the census team, or a departure and the
      player absent), or the player remains unknown.

    Unknown players leave the snapshot and the events. Their census team, and the destination
    team of each of their events, leave ``RosterAt.teams``, so a forecast cannot treat the team
    as fully known (it would otherwise redistribute the player's minutes). The census's own
    unknown teams are already excluded. Never read an unknown player's absence as "not on the
    roster".
    """
    snapshot = census.snapshot
    if census.updated_at is None or not snapshot.complete_teams:
        raise CensusError("census has no usable mirror clock or complete team")
    updated, effective = census.updated_at, snapshot.effective_at
    members = {m.player_id: m for m in snapshot.members}
    origin_utc = _utc(origin)
    unknown = set(census.unknown_players)
    teams_out = set(census.unknown_teams)

    departures: dict[tuple[int, datetime], set[str]] = defaultdict(set)
    for transaction in build.transactions:
        team = transaction.team_id if transaction.kind in DEPARTURES else transaction.from_team_id
        if team is not None:
            key = (transaction.player_id, _utc(effective_instant(transaction.effective_date)))
            departures[key].add(team)

    captured_events = set(build.events)

    def mark(event: RosterEvent) -> None:
        unknown.add(event.player_id)
        if event in captured_events:
            key = (event.player_id, _utc(event.effective_at))
            teams_out.update(departures.get(key, ()))
        if event.destination:
            teams_out.add(event.destination)
        if event.player_id in members:
            teams_out.add(members[event.player_id].team_id)

    unknown |= blocked_players(build, origin, updated)
    pairs = [*zip(build.events, build.blocks, strict=True), *((e, "") for e in extra_events)]
    visible: list[tuple[RosterEvent, str]] = []
    latest_clean: dict[int, RosterEvent] = {}
    conflicting_clean: set[int] = set()
    for event, block in pairs:
        if _utc(event.available_at) > origin_utc or _utc(event.effective_at) > origin_utc:
            continue
        visible.append((event, block))
        if block or _utc(event.effective_at) > _utc(updated):
            continue
        last = latest_clean.get(event.player_id)
        if last is None or last.effective_at < event.effective_at:
            latest_clean[event.player_id] = event
            conflicting_clean.discard(event.player_id)
        elif last.effective_at == event.effective_at and (
            last.destination != event.destination or last.report_name != event.report_name
        ):
            conflicting_clean.add(event.player_id)

    def census_agrees(event: RosterEvent) -> bool:
        member = members.get(event.player_id)
        if event.destination:
            return member is not None and member.team_id == event.destination
        return member is None and event.player_id not in census.unknown_players

    for event, block in visible:
        applies = _utc(event.effective_at)
        if applies > _utc(updated) and (applies <= _utc(effective) or block):
            mark(event)
        elif block and applies <= _utc(updated):
            later = latest_clean.get(event.player_id)
            superseded = (
                later is not None
                and event.effective_at < later.effective_at
                and event.player_id not in conflicting_clean
                and census_agrees(later)
            )
            if not superseded and not census_agrees(event):
                mark(event)
    for event, _ in visible:
        if event.player_id in unknown and event.destination:
            teams_out.add(event.destination)
    teams_out.update(members[p].team_id for p in unknown if p in members)
    kept = RosterSnapshot(
        snapshot.effective_at,
        snapshot.available_at,
        snapshot.sha256,
        snapshot.complete_teams - teams_out,
        tuple(m for m in snapshot.members if m.player_id not in unknown),
    )
    events = [e for e, _ in pairs if e.player_id not in unknown]
    roster = roster_at(kept, events, origin)
    sources = {census.manifest_sha256, *roster.source_sha256, *(e.sha256 for e, _ in visible)}
    return CensusRoster(
        replace(roster, source_sha256=tuple(sorted(sources))), frozenset(unknown), census.capture
    )


def summarize(series: Sequence[RosterCensus]) -> list[Mapping[str, Any]]:
    return [
        {
            "capture": c.capture,
            "effective_at": c.snapshot.effective_at.isoformat(),
            "available_at": c.snapshot.available_at.isoformat(),
            "sha256": c.snapshot.sha256,
            "rows": c.rows,
            "complete_teams": len(c.snapshot.complete_teams),
            "members": len(c.snapshot.members),
            "unknown_players": len(c.unknown_players),
            "mirror_lag_hours": None
            if c.mirror_lag is None
            else round(c.mirror_lag.total_seconds() / 3600, 2),
            "flags": list(c.flags),
        }
        for c in series
    ]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Summarize the roster census series.")
    parser.add_argument("root", type=Path)
    args = parser.parse_args(argv)
    try:
        print(json.dumps(summarize(census_series(args.root)), indent=2, sort_keys=True))
    except (CaptureError, CensusError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
