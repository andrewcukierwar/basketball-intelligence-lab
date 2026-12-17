"""Does a dated transaction precede a player's first game with a new team? (#674 audit)

#674 asks for historical transaction dates so that pregame roster eligibility can fire on a
player's first game with a new team, rather than after it. The #217 capture of the official
``NBA_Player_Movement.json`` (2015-07-01 onward, calendar dates only) is already pinned and
built into ``roster-events-v2`` with a next-Eastern-midnight effective time. This audit measures
how much of the need that build, and the raw snapshot behind it, meets.

For every NBA team change in the #670 appearance sidecar, an arrival for that player and team
**covers** the change when it is:

* dated strictly before the first game and on or after the player's previous game;
* not voided by a later departure (a waive) dated before the game;
* not blocked. In ``roster-events-v2`` a blocking event (for example, an arrival whose
  injury-report name is unverified) makes the player's membership unknown at later origins
  (``player_identity.blocked_players``; ``roster_at`` raises). A change with a blocking event
  for the player since his previous game counts as ``blocked``, even if a clean arrival exists.

A same-day arrival cannot be used by a date-only clock. Those are counted separately.
``ContractConverted`` is not an arrival, because the #217 build treats it as no membership change.

Both inputs are checked against the SHA-256 digests recorded by #217. Nothing is fetched.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import stat
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

VERSION = "transaction-coverage-674-v2"
# NBA_Player_Movement.json captured 2026-11-29 (#217 manifest, data/raw/player-identity-2026-11-29).
MOVEMENT_SHA256 = "9de0625c9a14d94df2a1dc991d807d8d498b5c3fdd9a6ee24c1cc7238437ddfe"
# roster_events.parquet in data/processed/roster-events-v2-2026-11-29 (its manifest "files").
ROSTER_EVENTS_SHA256 = "50336832465a7957b1b5f422620bbf14a446ec5bd102879a545e9b5a0ce81b29"
RAW_ARRIVALS = frozenset({"signing", "trade", "awardonwaivers"})
RAW_DEPARTURES = frozenset({"waive"})
FIRST_AUDITED_SEASON = 2016  # 2015-16: the snapshot starts 2015-07-01
EASTERN = ZoneInfo("America/New_York")


class TransactionCoverageError(RuntimeError):
    """Raised when an input fails its integrity check."""


@dataclass(frozen=True)
class Event:
    player_id: int
    team_id: int | None  # None: a departure that names no team (roster-events waives)
    tx_date: date
    arrival: bool
    blocked: bool = False


@dataclass(frozen=True)
class Appearance:
    player_id: int
    team_id: int
    game_date: date
    season_end: int


def _check_digest(data: bytes, expected: str | None, what: str) -> None:
    if expected is not None and hashlib.sha256(data).hexdigest() != expected:
        raise TransactionCoverageError(f"{what} does not match the #217 digest")


def parse_raw_movement(
    payload: bytes, expected_sha256: str | None = MOVEMENT_SHA256
) -> list[Event]:
    """Arrivals and waives from the snapshot; rows without a player (picks, cash) are skipped."""
    _check_digest(payload, expected_sha256, "movement snapshot")
    rows = json.loads(payload.decode("utf-8"))["NBA_Player_Movement"]["rows"]
    events = []
    for row in rows:
        kind = str(row.get("Transaction_Type") or "").strip().casefold()
        player, team = row.get("PLAYER_ID"), row.get("TEAM_ID")
        if kind not in RAW_ARRIVALS | RAW_DEPARTURES or not player or int(player) <= 0:
            continue
        if not team:
            continue
        tx_date = date.fromisoformat(str(row["TRANSACTION_DATE"])[:10])
        events.append(Event(int(player), int(team), tx_date, kind in RAW_ARRIVALS))
    return events


def load_roster_events(
    path: Path, expected_sha256: str | None = ROSTER_EVENTS_SHA256
) -> list[Event]:
    """Events from the #217 build. The transaction date is the day before ``effective_at``."""
    import duckdb

    _check_digest(path.read_bytes(), expected_sha256, "roster_events.parquet")
    result = duckdb.connect().execute(
        "select player_id, effective_at, kind, destination_team_id, coalesce(block, '') "
        "from read_parquet(?)",
        [str(path)],
    )
    events = []
    for player, effective, kind, destination, block in result.fetchall():
        if not isinstance(effective, datetime) or effective.utcoffset() is None:
            raise TransactionCoverageError("effective_at without a timezone")
        tx_date = effective.astimezone(EASTERN).date() - timedelta(days=1)
        arrival = destination is not None
        if not arrival and kind != "Waive":
            raise TransactionCoverageError(f"unexpected event without a destination: {kind}")
        team = int(destination) if arrival else None
        events.append(Event(int(player), team, tx_date, arrival, blocked=bool(block)))
    return events


@dataclass(frozen=True)
class TeamChange:
    player_id: int
    team_id: int
    game_date: date
    season_end: int
    kind: str  # first_seen, in_season, offseason
    previous_game: date | None


def team_changes(appearances: Iterable[Appearance]) -> list[TeamChange]:
    """Each game where a player appears for a team other than his previous game's team."""
    by_player: dict[int, list[Appearance]] = {}
    for a in appearances:
        by_player.setdefault(a.player_id, []).append(a)
    changes = []
    for player_id, games in by_player.items():
        games.sort(key=lambda g: (g.game_date, g.team_id))
        previous: Appearance | None = None
        for game in games:
            if previous is None:
                changes.append(
                    TeamChange(player_id, game.team_id, game.game_date, game.season_end,
                               "first_seen", None)
                )  # fmt: skip
            elif game.team_id != previous.team_id:
                kind = "in_season" if game.season_end == previous.season_end else "offseason"
                changes.append(
                    TeamChange(player_id, game.team_id, game.game_date, game.season_end,
                               kind, previous.game_date)
                )  # fmt: skip
            previous = game
    return changes


def _classify(change: TeamChange, events: Sequence[Event]) -> str:
    floor = change.previous_game
    window = [e for e in events if floor is None or e.tx_date >= floor]
    departures = [
        e.tx_date
        for e in window
        if not e.arrival and e.tx_date < change.game_date and e.team_id in (None, change.team_id)
    ]
    arrivals = [e for e in window if e.arrival and e.team_id == change.team_id]
    # A block since the previous game makes membership unknown at the first game
    # (player_identity.blocked_players), whatever else is dated.
    if any(e.blocked and e.tx_date < change.game_date for e in window):
        return "blocked"
    for e in arrivals:
        if e.tx_date < change.game_date and not any(e.tx_date < d for d in departures):
            return "covered"
    if any(not e.blocked and e.tx_date == change.game_date for e in arrivals):
        return "same_day_only"
    return "uncovered"


def audit(
    changes: Sequence[TeamChange],
    events: Sequence[Event],
    first_season: int = FIRST_AUDITED_SEASON,
) -> dict[str, Any]:
    """Per kind and season: changes, covered, blocked, same-day only and uncovered."""
    index: dict[int, list[Event]] = {}
    for e in events:
        index.setdefault(e.player_id, []).append(e)
    outcomes = ("covered", "blocked", "same_day_only", "uncovered")
    table: dict[str, dict[str, dict[str, int]]] = {}
    for change in changes:
        if change.season_end < first_season:
            continue
        outcome = _classify(change, index.get(change.player_id, []))
        bucket = table.setdefault(change.kind, {}).setdefault(
            str(change.season_end), {"changes": 0, **{o: 0 for o in outcomes}}
        )
        bucket["changes"] += 1
        bucket[outcome] += 1
    totals = {
        kind: {k: sum(b[k] for b in seasons.values()) for k in ("changes", *outcomes)}
        for kind, seasons in table.items()
    }
    return {"by_kind": dict(sorted(table.items())), "totals": dict(sorted(totals.items()))}


def load_appearances(path: Path) -> list[Appearance]:
    import duckdb

    result = duckdb.connect().execute(
        "select player_id, team_id, game_date, season_end from read_parquet(?) "
        "where canonical_played group by all",
        [str(path)],
    )
    return [Appearance(int(p), int(t), d, int(s)) for p, t, d, s in result.fetchall()]


def run(movement: Path, roster_events: Path, appearances: Path) -> dict[str, Any]:
    changes = team_changes(load_appearances(appearances))
    return {
        "version": VERSION,
        "movement_sha256": MOVEMENT_SHA256,
        "roster_events_sha256": ROSTER_EVENTS_SHA256,
        "appearances_sha256": hashlib.sha256(appearances.read_bytes()).hexdigest(),
        "roster_events_v2": audit(changes, load_roster_events(roster_events)),
        "raw_snapshot": audit(changes, parse_raw_movement(movement.read_bytes())),
    }


def write_once(path: Path, text: str) -> None:
    """Write a new read-only file atomically; never overwrite."""
    if path.exists():
        raise TransactionCoverageError(f"output already exists: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.chmod(stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)
    os.link(tmp, path)  # fails if the path appeared meanwhile
    tmp.unlink()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="First-game transaction coverage (#674).")
    parser.add_argument("movement", type=Path, help="the #217 NBA_Player_Movement.json")
    parser.add_argument("roster_events", type=Path, help="the #217 roster_events.parquet")
    parser.add_argument("appearances", type=Path, help="the #670 appearances.parquet")
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args(argv)
    record = run(args.movement, args.roster_events, args.appearances)
    text = json.dumps(record, indent=2, sort_keys=True) + "\n"
    if args.output is not None:
        write_once(args.output, text)
    print(text, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
