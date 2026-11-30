"""Dated player birthdate and roster-transaction inputs for pregame forecasts (#217).

Two independent artifacts come out of one verified capture directory:

* **Age.** A birthdate ledger keyed by the NBA player ID. A birthdate is a static fact, but the
  receipt still records when this project could first have known it, so a strict origin check
  can refuse a value captured after the origin and a retrospective check says so explicitly.
* **Roster events.** Official player-movement rows converted to the ``RosterEvent`` contract of
  ``bil.models.availability_minutes`` (#170). Effective and known times are separate fields. The
  feed carries only calendar dates, so a movement becomes effective at the *end* of its Eastern
  day, never earlier. Anything ambiguous is quarantined and reported instead of guessed.

Nothing here infers pregame membership from later box scores. The source is a single-pass
capture, so every known-at time is capture bound (``retrospective_capture_bound``). The
``official_date`` basis implements the retrospective rule of ADR-0040 and cannot exclude
corrections published after the official date.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Literal
from zoneinfo import ZoneInfo

import duckdb

from bil.data.pilot_sources import sha256_file
from bil.models.availability_minutes import RosterEvent

VERSION = "player-identity-issue-217-v1"
AGE_ARTIFACT_MANIFEST_SHA256 = "a80e0ca8a246ed630c9ab1217a27f6ad3a6d2274032b75327a68bc07f3cc368e"
AGE_ARTIFACT_PARQUET_SHA256 = "0bdae03bcf8c40354e3bda6b8946b74a0f2d74fdd2674e3667fcfbf0ca80e88a"
EASTERN = ZoneInfo("America/New_York")
ATTRIBUTION = "NBA.com"
BIRTH_FORMAT = "%b %d, %Y"
EARLIEST_BIRTH = date(1950, 1, 1)
LATEST_BIRTH = date(2010, 12, 31)
DIGEST = re.compile(r"[0-9a-f]{64}")
SUFFIXES = {"jr.", "jr", "sr.", "sr", "ii", "iii", "iv", "v"}
MOVEMENT_COLUMNS = {
    "Transaction_Type",
    "TRANSACTION_DATE",
    "TRANSACTION_DESCRIPTION",
    "TEAM_ID",
    "PLAYER_ID",
    "Additional_Sort",
}
ARRIVALS = {"Signing", "Trade", "AwardOnWaivers"}
DEPARTURES = {"Waive"}
NO_MEMBERSHIP_CHANGE = {"ContractConverted"}
KINDS = {"roster_release", "player_movement", "release_listing", "robots"}
Basis = Literal["capture_bound", "official_date"]


class IdentityError(ValueError):
    """Raised when an identity, birthdate or timestamp cannot be verified (fail closed)."""


# --- Capture receipts -------------------------------------------------------------------------


@dataclass(frozen=True)
class Asset:
    path: str
    sha256: str
    size_bytes: int
    retrieved_at: datetime
    kind: str
    season_end_year: int | None


@dataclass(frozen=True)
class Capture:
    directory: Path
    manifest_sha256: str
    assets: tuple[Asset, ...]

    def of_kind(self, kind: str) -> tuple[Asset, ...]:
        return tuple(asset for asset in self.assets if asset.kind == kind)


def load_capture(directory: Path, *, expected_manifest_sha256: str | None = None) -> Capture:
    """Verify every asset's bytes and clock against the immutable capture manifest.

    ``expected_manifest_sha256`` pins the manifest itself when the caller knows the receipt.
    """
    raw = (directory / "manifest.json").read_bytes()
    if expected_manifest_sha256 and sha256(raw).hexdigest() != expected_manifest_sha256:
        raise IdentityError("capture manifest differs from the pinned receipt")
    manifest = json.loads(raw)
    if manifest.get("schema_version") != 1 or manifest.get("attribution") != ATTRIBUTION:
        raise IdentityError("capture manifest schema or attribution mismatch")
    root = directory.resolve()
    assets, seen = [], set()
    for item in manifest["assets"]:
        path = (directory / item["path"]).resolve()
        if not path.is_relative_to(root) or item["path"] in seen:
            raise IdentityError("capture asset path escapes the directory or repeats")
        seen.add(item["path"])
        if not DIGEST.fullmatch(item["sha256"]):
            raise IdentityError("capture asset has no SHA-256 pin")
        if not path.is_file():
            raise IdentityError(f"capture asset is missing: {item['path']}")
        if path.stat().st_size != item["size_bytes"] or sha256_file(path) != item["sha256"]:
            raise IdentityError(f"asset bytes differ from the receipt: {item['path']}")
        retrieved = datetime.fromisoformat(item["retrieved_at"])
        if retrieved.utcoffset() is None:
            raise IdentityError("capture clocks must include a timezone")
        kind, season = item["kind"], item.get("season_end_year")
        if kind not in KINDS:
            raise IdentityError(f"unknown capture asset kind: {kind}")
        if (kind == "roster_release") != (isinstance(season, int) and 1997 <= season <= 2100):
            raise IdentityError("roster releases need a plausible season_end_year, others none")
        assets.append(
            Asset(
                item["path"],
                item["sha256"],
                item["size_bytes"],
                retrieved,
                kind,
                season,
            )
        )
    return Capture(directory, sha256(raw).hexdigest(), tuple(assets))


# --- Age ------------------------------------------------------------------------------------


def parse_birth_date(text: str | None) -> date | None:
    """Parse the captured ``MMM DD, YYYY`` text. Unparsable or implausible dates are unknown."""
    if not text:
        return None
    try:
        parsed = datetime.strptime(text.strip(), BIRTH_FORMAT).date()
    except ValueError:
        return None
    return parsed if EARLIEST_BIRTH <= parsed <= LATEST_BIRTH else None


@dataclass(frozen=True)
class AgeRecord:
    player_id: int
    status: Literal["verified", "conflict", "missing"]
    birth_date: date | None
    known_at: datetime | None
    seasons: tuple[int, ...]
    source_sha256: tuple[str, ...]


@dataclass(frozen=True)
class AgeBuild:
    records: tuple[AgeRecord, ...]
    names: Mapping[int, str]
    profile: Mapping[str, Any]


def load_pinned_age_records(
    artifact_dir: Path,
    *,
    expected_manifest_sha256: str = AGE_ARTIFACT_MANIFEST_SHA256,
    expected_parquet_sha256: str = AGE_ARTIFACT_PARQUET_SHA256,
) -> dict[int, AgeRecord]:
    """Load the processed age ledger only after verifying its two immutable receipts.

    This is a retrospective static-fact lookup: the artifact receipt is not evidence that
    the birthdate was published before a historical origin.  Callers choose that policy via
    ``age_years(..., strict=False)`` and label the result ``retrospective_capture_bound``.
    """
    manifest_path = artifact_dir / "manifest.json"
    parquet_path = artifact_dir / "player_age.parquet"
    if not manifest_path.is_file() or not parquet_path.is_file():
        raise IdentityError("age artifact is missing its manifest or parquet")
    manifest_bytes = manifest_path.read_bytes()
    if sha256(manifest_bytes).hexdigest() != expected_manifest_sha256:
        raise IdentityError("age artifact manifest differs from the pinned receipt")
    parquet_bytes = parquet_path.read_bytes()
    if sha256(parquet_bytes).hexdigest() != expected_parquet_sha256:
        raise IdentityError("age artifact parquet differs from the pinned receipt")
    try:
        manifest = json.loads(manifest_bytes)
        if (
            not isinstance(manifest, dict)
            or manifest.get("artifact") != "player_age"
            or manifest.get("evidence_tier") != "retrospective_capture_bound"
        ):
            raise IdentityError("age artifact manifest has an unexpected identity")
        if manifest.get("files", {}).get("player_age.parquet") != expected_parquet_sha256:
            raise IdentityError("age artifact manifest does not pin its parquet")
        # Query the exact verified bytes even if the source path changes later.
        with TemporaryDirectory(prefix="bil-age-ledger-") as temporary:
            verified = Path(temporary) / "player_age.parquet"
            verified.write_bytes(parquet_bytes)
            with duckdb.connect() as connection:
                rows = connection.execute(
                    "SELECT player_id, status, birth_date, known_at, first_season, last_season, "
                    "source_sha256 FROM read_parquet(?) ORDER BY player_id",
                    [str(verified)],
                ).fetchall()
    except IdentityError:
        raise
    except (AttributeError, TypeError, ValueError, OSError, duckdb.Error) as exc:
        raise IdentityError("age artifact cannot be read") from exc
    if manifest.get("rows") != len(rows):
        raise IdentityError("age artifact row count differs from its receipt")
    records: dict[int, AgeRecord] = {}
    for player, status, born, known, first, last, sources in rows:
        if (
            type(player) is not int
            or player <= 0
            or player in records
            or status not in {"verified", "missing", "conflict"}
            or type(first) is not int
            or type(last) is not int
            or first > last
            or not isinstance(sources, str)
        ):
            raise IdentityError("age artifact contains invalid or duplicate records")
        digests = tuple(sources.split(",")) if sources else ()
        if any(DIGEST.fullmatch(source) is None for source in digests):
            raise IdentityError("age artifact contains invalid evidence digests")
        if status == "verified" and (
            type(born) is not date
            or not EARLIEST_BIRTH <= born <= LATEST_BIRTH
            or not isinstance(known, datetime)
            or known.utcoffset() is None
            or not digests
        ):
            raise IdentityError("verified age record lacks valid birthdate evidence")
        if status != "verified" and (born is not None or known is not None):
            raise IdentityError("unverified age record contains a birthdate or known time")
        # The processed parquet only records bounds, so it cannot attest intermediate years.
        seasons = (first,) if first == last else (first, last)
        records[player] = AgeRecord(player, status, born, known, seasons, digests)
    return records


def build_age_records(capture: Capture) -> AgeBuild:
    """Merge every roster release into one ledger, refusing disagreeing birthdates."""
    dates: dict[int, dict[date, list[Asset]]] = defaultdict(lambda: defaultdict(list))
    seasons: dict[int, set[int]] = defaultdict(set)
    latest_name: dict[int, tuple[int, str]] = {}
    seen_ids: set[int] = set()
    rows = unidentified = unparsable = 0
    bad: set[int] = set()
    with duckdb.connect() as connection:
        for asset in capture.of_kind("roster_release"):
            path = str(capture.directory / asset.path)
            for player, name, text in connection.execute(
                "SELECT try_cast(player_id AS BIGINT), player, birth_date FROM read_parquet(?)",
                [path],
            ).fetchall():
                rows += 1
                if player is None or player <= 0:
                    unidentified += 1
                    continue
                seen_ids.add(player)
                year = asset.season_end_year or 0
                seasons[player].add(year)
                if name and (player not in latest_name or year >= latest_name[player][0]):
                    latest_name[player] = (year, name)
                born = parse_birth_date(text)
                if born is None:
                    unparsable += bool(text)
                    if text:
                        bad.add(player)
                else:
                    dates[player][born].append(asset)
    records = []
    for player in sorted(seen_ids):
        found = dates.get(player, {})
        used = sorted({a for items in found.values() for a in items}, key=lambda a: a.path)
        if len(found) == 1 and player not in bad:
            ((born, items),) = found.items()
            known = min(item.retrieved_at for item in items)
            digests = tuple(sorted({item.sha256 for item in items}))
            records.append(
                AgeRecord(player, "verified", born, known, tuple(sorted(seasons[player])), digests)
            )
        else:
            status: Literal["conflict", "missing"] = "conflict" if found else "missing"
            records.append(
                AgeRecord(
                    player,
                    status,
                    None,
                    None,
                    tuple(sorted(seasons[player])),
                    tuple(sorted({a.sha256 for a in used})),
                )
            )
    profile = {
        "roster_rows": rows,
        "unidentified_rows": unidentified,
        "unparsable_birth_rows": unparsable,
        "players": len(records),
        "verified": sum(r.status == "verified" for r in records),
        "conflict": sum(r.status == "conflict" for r in records),
        "missing": sum(r.status == "missing" for r in records),
    }
    return AgeBuild(tuple(records), {p: n for p, (_, n) in latest_name.items()}, profile)


def age_years(
    records: Mapping[int, AgeRecord],
    player_id: int,
    on: date,
    origin: datetime,
    *,
    strict: bool,
) -> float:
    """Age on a game date. Missing, conflicting or unverifiable identity fails closed.

    The result is continuous (days / 365.25), not a calendar age in whole years.
    ``strict`` also refuses a birthdate first captured after the forecast origin. The
    retrospective mode returns the same value and is the only one available for historical
    origins, where every receipt post-dates the origin (``retrospective_capture_bound``).
    """
    if origin.utcoffset() is None:
        raise IdentityError("forecast origins must include a timezone")
    record = records.get(player_id)
    if record is None or record.status != "verified" or record.birth_date is None:
        raise IdentityError(f"no verified birthdate for player {player_id}")
    if record.known_at is None or (strict and record.known_at > origin):
        raise IdentityError(f"birthdate for player {player_id} was not yet known at the origin")
    if on <= record.birth_date:
        raise IdentityError("game date must follow the birthdate")
    return (on - record.birth_date).days / 365.25


def age_at_origin(
    records: Mapping[int, AgeRecord],
    player_id: int,
    origin: datetime,
    *,
    strict: bool,
) -> float:
    """Compute continuous age on the Eastern forecast date."""
    if origin.utcoffset() is None:
        raise IdentityError("forecast origins must include a timezone")
    return age_years(records, player_id, origin.astimezone(EASTERN).date(), origin, strict=strict)


# --- Roster events ----------------------------------------------------------------------------


@dataclass(frozen=True)
class Transaction:
    kind: str
    effective_date: date
    team_id: str
    player_id: int
    from_team_id: str | None
    description: str
    flags: tuple[str, ...]
    row_sha256: str


@dataclass(frozen=True)
class Quarantined:
    reason: str
    kind: str
    effective_date: date | None
    player_id: int | None
    row_sha256: str


@dataclass(frozen=True)
class RosterBuild:
    events: tuple[RosterEvent, ...]
    blocks: tuple[str, ...]  # per event: "" or the quarantine reason it carries
    origins: tuple[Transaction, ...]
    transactions: tuple[Transaction, ...]
    quarantined: tuple[Quarantined, ...]
    profile: Mapping[str, Any]


def report_name(display: str | None) -> str | None:
    """Return the injury-report spelling ``Last[ Suffix], First`` or None when not provable."""
    tokens = (display or "").split()
    if len(tokens) == 2:
        return f"{tokens[1]}, {tokens[0]}"
    if len(tokens) == 3 and tokens[2].casefold() in SUFFIXES:
        return f"{tokens[1]} {tokens[2]}, {tokens[0]}"
    return None


def _flags(description: str) -> tuple[str, ...]:
    lowered = description.casefold()
    found = {
        "two_way": "two-way" in lowered,
        "ten_day": "10-day" in lowered,
        "exhibit": "exhibit" in lowered,
        "rookie_scale": "rookie scale" in lowered,
    }
    return tuple(name for name, hit in found.items() if hit)


def _whole(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)) and value == value and value > 0 and value == int(value):
        return int(value)
    return None


def effective_instant(day: date) -> datetime:
    """The feed has no clock time, so a movement counts only from the next Eastern midnight."""
    return datetime.combine(day + timedelta(days=1), time(0), tzinfo=EASTERN)


def parse_movement(payload: bytes) -> tuple[list[Transaction], list[Quarantined], dict[str, int]]:
    """Normalize official player-movement rows.

    Only the audited no-player form (a ``Trade`` row with ``PLAYER_ID`` exactly 0, used for
    picks and cash) cannot be attached to anyone and is quarantined (``no_player_id``). Any
    other ``PLAYER_ID`` that is not a positive whole number (null, string, negative,
    fractional, bool) raises ``IdentityError``, as does every other defect in a row that
    names a player: dropping it would let ``roster_at`` return a stale roster.
    """
    document = json.loads(payload)
    rows = document["NBA_Player_Movement"]["rows"]
    if not rows or not MOVEMENT_COLUMNS <= set(rows[0]):
        raise IdentityError("player-movement schema differs from the audited contract")
    parsed: list[Transaction] = []
    held: list[Quarantined] = []
    counts: dict[str, int] = defaultdict(int)
    for row in rows:
        if not MOVEMENT_COLUMNS <= set(row):
            raise IdentityError("player-movement row lacks audited columns")
        digest = sha256(json.dumps(row, sort_keys=True).encode()).hexdigest()
        kind = str(row["Transaction_Type"])
        counts[kind] += 1
        if kind in NO_MEMBERSHIP_CHANGE:
            continue
        player, team = _whole(row["PLAYER_ID"]), _whole(row["TEAM_ID"])
        stamp = str(row["TRANSACTION_DATE"])
        day: date | None
        try:
            moment = datetime.fromisoformat(stamp)
            day = moment.date()
        except ValueError:
            moment, day = None, None
        if player is None:
            raw = row["PLAYER_ID"]
            if kind == "Trade" and not isinstance(raw, bool) and raw in (0, 0.0):
                held.append(Quarantined("no_player_id", kind, day, None, digest))
                continue
            raise IdentityError(
                f"player-movement row has an unusable PLAYER_ID {raw!r} ({kind} on {stamp})"
            )
        origin = _whole(row.get("Additional_Sort")) if kind == "Trade" else None
        reason = (
            "unknown_transaction_type"
            if kind not in ARRIVALS | DEPARTURES
            else "unparsable_date"
            if moment is None or day is None
            else "unexpected_clock_time"
            if moment.time() != time(0) or moment.tzinfo is not None
            else "no_team_id"
            if team is None
            else "trade_with_self"
            if origin is not None and origin == team
            else None
        )
        if reason is not None or day is None or team is None:
            raise IdentityError(f"unusable movement for player {player}: {reason} ({digest})")
        description = str(row["TRANSACTION_DESCRIPTION"])
        parsed.append(
            Transaction(
                kind,
                day,
                str(team),
                player,
                None if origin is None else str(origin),
                description,
                _flags(description),
                digest,
            )
        )
    return parsed, held, dict(counts)


def build_roster_events(
    capture: Capture, names: Mapping[int, str], *, basis: Basis = "capture_bound"
) -> RosterBuild:
    """Convert the pinned player-movement capture to #170 ``RosterEvent`` objects.

    ``capture_bound`` stamps each event with the capture time, so no historical origin may use
    it (strict). ``official_date`` stamps it with its own effective instant: the retrospective
    replay rule, which cannot exclude later corrections and assumes no row was back-dated.

    Same-day conflicts and unverifiable names are quarantined *and* emitted as blocking events
    (see ``RosterBuild.blocks``) so ``roster_at`` raises instead of returning a stale roster.
    Any other defective row that names a player makes ``parse_movement`` raise. Only rows with
    no player ID stay quarantine-only, because they cannot be attached to anyone.
    """
    (asset,) = capture.of_kind("player_movement")
    payload = (capture.directory / asset.path).read_bytes()
    if sha256(payload).hexdigest() != asset.sha256:
        raise IdentityError("player-movement bytes changed after verification")
    transactions, held, counts = parse_movement(payload)
    groups: dict[tuple[int, date], list[Transaction]] = defaultdict(list)
    for item in transactions:
        groups[item.player_id, item.effective_date].append(item)
    events: list[RosterEvent] = []
    blocks: list[str] = []
    origins: list[Transaction] = []

    def emit(item: Transaction, destination: str | None, name: str | None, block: str) -> None:
        effective = effective_instant(item.effective_date)
        known = effective if basis == "official_date" else asset.retrieved_at
        events.append(
            RosterEvent(item.player_id, destination, name, effective, known, asset.sha256)
        )
        blocks.append(block)
        origins.append(item)

    for (player, day), items in sorted(groups.items()):
        by_outcome: dict[str | None, Transaction] = {}
        for i in items:
            by_outcome.setdefault(i.team_id if i.kind in ARRIVALS else None, i)
        if len(by_outcome) != 1:
            # Both outcomes stay in the feed so #170 roster_at raises ("ambiguous transaction")
            # for any origin at or after the date instead of returning a stale roster.
            held.extend(
                Quarantined("same_day_conflict", i.kind, day, player, i.row_sha256) for i in items
            )
            for destination, item in by_outcome.items():
                emit(item, destination, report_name(names.get(player)), "same_day_conflict")
            continue
        ((destination, item),) = by_outcome.items()
        name = report_name(names.get(player)) if destination else None
        if destination and name is None:
            # report_name=None makes roster_at raise ("arrival lacks a verified report identity").
            held.extend(
                Quarantined("report_name_unverified", i.kind, day, player, i.row_sha256)
                for i in items
            )
            emit(item, destination, None, "report_name_unverified")
            continue
        emit(item, destination, name, "")
    profile = {
        "rows_by_type": counts,
        "usable_transactions": len(transactions),
        "events": len(events),
        "blocking_events": sum(bool(b) for b in blocks),
        "quarantined": len(held),
        "quarantine_reasons": dict(sorted(Counter(h.reason for h in held).items())),
        "basis": basis,
    }
    return RosterBuild(
        tuple(events), tuple(blocks), tuple(origins), tuple(transactions), tuple(held), profile
    )


def blocked_players(
    build: RosterBuild, origin: datetime, snapshot_effective_at: datetime | None = None
) -> frozenset[int]:
    """Players whose membership at ``origin`` is unknown because a blocking event applies.

    ``roster_at`` fails the whole call when one applies. Callers wanting per-player unknowns
    must drop these players from the snapshot *and* the events, and treat them as unknown in
    the result, otherwise the stale-roster problem returns. Pass the snapshot's effective
    time to ignore blocks the snapshot already supersedes, matching ``roster_at``; without
    it every earlier block counts (conservative).
    """
    return frozenset(
        event.player_id
        for event, block in zip(build.events, build.blocks, strict=True)
        if block
        and event.effective_at <= origin
        and event.available_at <= origin
        and (snapshot_effective_at is None or snapshot_effective_at < event.effective_at)
    )


# --- Builder ----------------------------------------------------------------------------------


@dataclass
class Audit:
    """Coverage measurements against already captured box logs (audit only, never an input)."""

    age_by_season: dict[str, dict[str, float | int]] = field(default_factory=dict)
    transactions: dict[str, int] = field(default_factory=dict)


def audit_against_box(
    box_logs: Mapping[str, Sequence[Path]],
    ages: Mapping[int, AgeRecord],
    transactions: Sequence[Transaction],
) -> Audit:
    """Measure birthdate coverage and look for contradictions with recorded appearances."""
    audit = Audit()
    appearances: dict[tuple[int, str], list[date]] = defaultdict(list)
    with duckdb.connect() as connection:
        for season, paths in sorted(box_logs.items()):
            query = " UNION ALL ".join(
                "SELECT cast(player_id AS BIGINT) p, cast(team_id AS VARCHAR) t, game_date d, "
                f"min m FROM read_parquet('{path}')"
                for path in paths
            )
            rows = connection.execute(
                f"SELECT p, t, d, max(m) FROM ({query}) GROUP BY 1, 2, 3"
            ).fetchall()
            players: dict[int, float] = defaultdict(float)
            for player, team, day, minutes in rows:
                players[player] += minutes or 0.0
                appearances[player, team].append(day)
            known = [p for p in players if (r := ages.get(p)) and r.status == "verified"]
            total = sum(players.values())
            audit.age_by_season[season] = {
                "players": len(players),
                "players_with_birthdate": len(known),
                "player_coverage": round(len(known) / len(players), 4),
                "minutes_coverage": round(sum(players[p] for p in known) / total, 4),
            }
    tally: dict[str, int] = defaultdict(int)
    for item in transactions:
        if item.effective_date < date(2015, 10, 1):
            continue
        days = appearances.get((item.player_id, item.team_id), [])
        if item.kind in ARRIVALS:
            tally["arrivals_audited"] += 1
            tally["arrival_appearance_on_dated_day"] += item.effective_date in days
            tally["arrival_with_later_appearance"] += any(d > item.effective_date for d in days)
        else:
            tally["departures_audited"] += 1
            tally["departure_followed_by_appearance_same_team"] += any(
                d > item.effective_date + timedelta(days=1) for d in days
            )
    audit.transactions = dict(tally)
    return audit


def _write_parquet(rows: Sequence[tuple[Any, ...]], schema: str, path: Path) -> None:
    with duckdb.connect() as connection:
        connection.execute(f"CREATE TABLE t ({schema})")
        if rows:
            marks = ",".join("?" * len(schema.split(",")))
            connection.executemany(f"INSERT INTO t VALUES ({marks})", list(rows))
        connection.execute(
            "COPY (SELECT * FROM t ORDER BY 1, 2) TO ? (FORMAT PARQUET)", [str(path)]
        )


def _publish(target: Path, write: Any) -> None:
    if target.exists():
        raise IdentityError(f"refusing to overwrite an existing output directory: {target}")
    stage = target.with_name(f".{target.name}.staging")
    shutil.rmtree(stage, ignore_errors=True)
    stage.mkdir(parents=True)
    write(stage)
    os.rename(stage, target)


AGE_SCHEMA = (
    "player_id BIGINT, status VARCHAR, birth_date DATE, known_at TIMESTAMPTZ, "
    "first_season INTEGER, last_season INTEGER, source_sha256 VARCHAR"
)
QUARANTINE_SCHEMA = (
    "player_id BIGINT, effective_date DATE, reason VARCHAR, kind VARCHAR, row_sha256 VARCHAR"
)
EVENT_SCHEMA = (
    "player_id BIGINT, effective_at TIMESTAMPTZ, kind VARCHAR, destination_team_id VARCHAR, "
    "from_team_id VARCHAR, report_name VARCHAR, available_at TIMESTAMPTZ, "
    "available_basis VARCHAR, block VARCHAR, flags VARCHAR, row_sha256 VARCHAR, source_sha256 VARCHAR"
)


def build(
    capture_dir: Path,
    age_dir: Path,
    roster_dir: Path,
    box_logs: Mapping[str, Sequence[Path]],
    *,
    expected_manifest_sha256: str | None = None,
) -> dict[str, Any]:
    """Build the separate age and roster-event artifacts from one verified capture."""
    capture = load_capture(capture_dir, expected_manifest_sha256=expected_manifest_sha256)
    ages = build_age_records(capture)
    roster = build_roster_events(capture, ages.names)
    by_player = {r.player_id: r for r in ages.records}
    audit = audit_against_box(box_logs, by_player, roster.transactions)
    first_known = min(a.retrieved_at for a in capture.of_kind("roster_release")).date()
    moved = capture.of_kind("player_movement")[0].retrieved_at.date()
    first_move = min((t.effective_date for t in roster.transactions), default=None)
    receipt = {
        "version": VERSION,
        "capture_manifest_sha256": capture.manifest_sha256,
        "evidence_tier": "retrospective_capture_bound",
        "attribution": ATTRIBUTION,
        "use": "private noncommercial research; rows stay under data/",
    }
    first = {r.player_id: (min(r.seasons), max(r.seasons)) for r in ages.records}

    def write_age(stage: Path) -> None:
        rows = [
            (
                r.player_id,
                r.status,
                r.birth_date,
                r.known_at,
                first[r.player_id][0],
                first[r.player_id][1],
                ",".join(r.source_sha256),
            )
            for r in ages.records
        ]
        _write_parquet(rows, AGE_SCHEMA, stage / "player_age.parquet")
        record = {
            **receipt,
            "artifact": "player_age",
            "files": {"player_age.parquet": sha256_file(stage / "player_age.parquet")},
            "rows": len(rows),
            "profile": ages.profile,
            "coverage_by_season": audit.age_by_season,
            "gaps": [
                "Players absent from every end-of-season roster release have no birthdate.",
                f"Every known_at is a capture time, so strict origins before {first_known} are refused.",
            ],
        }
        (stage / "manifest.json").write_text(json.dumps(record, indent=2, sort_keys=True))

    def write_roster(stage: Path) -> None:
        rows = []
        for event, item, block in zip(roster.events, roster.origins, roster.blocks, strict=True):
            rows.append(
                (
                    event.player_id,
                    event.effective_at,
                    item.kind,
                    event.destination,
                    item.from_team_id,
                    event.report_name,
                    event.available_at,
                    roster.profile["basis"],
                    block,
                    ",".join(item.flags),
                    item.row_sha256,
                    event.sha256,
                )
            )
        _write_parquet(rows, EVENT_SCHEMA, stage / "roster_events.parquet")
        held = [
            (h.player_id or 0, h.effective_date, h.reason, h.kind, h.row_sha256)
            for h in roster.quarantined
        ]
        _write_parquet(held, QUARANTINE_SCHEMA, stage / "quarantine.parquet")
        record = {
            **receipt,
            "artifact": "roster_events",
            "files": {
                name: sha256_file(stage / name)
                for name in ("roster_events.parquet", "quarantine.parquet")
            },
            "rows": len(rows),
            "profile": roster.profile,
            "box_audit": audit.transactions,
            "gaps": [
                "No point-in-time roster census exists in any audited source (events only).",
                "Effective times are next Eastern midnight after the dated movement.",
                f"Events are known only from the {moved} capture: strict origins before it "
                "must treat the roster as unavailable.",
                f"Movement history starts {first_move}.",
            ],
        }
        (stage / "manifest.json").write_text(json.dumps(record, indent=2, sort_keys=True))

    _publish(age_dir, write_age)
    _publish(roster_dir, write_roster)
    return {"age": ages.profile, "roster": roster.profile, "audit": audit.transactions}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    parser.add_argument("age_out", type=Path)
    parser.add_argument("roster_out", type=Path)
    parser.add_argument("--manifest-sha256", help="expected SHA-256 of the capture manifest")
    parser.add_argument("--raw-root", type=Path, required=True, help="data/raw with box logs")
    args = parser.parse_args()
    logs: dict[str, list[Path]] = defaultdict(list)
    for path in sorted(args.raw_root.glob("*/*/player_game_logs.parquet")):
        logs[path.parents[1].name].append(path)
    print(
        json.dumps(
            build(
                args.capture,
                args.age_out,
                args.roster_out,
                logs,
                expected_manifest_sha256=args.manifest_sha256,
            ),
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    main()
