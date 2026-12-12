"""Timestamped pregame referee-assignment receipts and observed officials (#563).

Three evidence layers are kept in separate types and must never be blended:

* **Pregame assignments** (``AssignmentRecord``): an officiating crew published before a game,
  with substitution and alternate notices as separate kinds. Only these records enter the
  point-in-time lookup, and only when both ``published_at`` and ``captured_at`` are at or
  before the forecast origin.
* **Observed event officials** (``ObservedOfficialSet``): IDs credited on foul, turnover and
  violation events in a final event feed. These are retrospective diagnostics. They are
  audited after the game with ``reconcile_after_game`` and are never a pregame crew.
* **Identity crosswalk** (``IdentityCrosswalk``): the only source of official display names.
  An ID without a verified crosswalk entry is ``unresolved`` however often it recurs, and a
  name conflict is ``conflict``. No name is ever inferred from event text or ID magnitude.

Nothing here collects anything. A maintainer-run capture must first pass the source audit
recorded in ``docs/research/referee-assignment-evidence.md`` (rights, retention, timestamps
and stable IDs); until then pregame coverage from local receipts is missing, by design.
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import Any, Literal

VERSION = "official-assignments-issue-563-v1"
ASSIGNMENT_KINDS = ("assignment", "substitution", "alternate")
_DIGEST = re.compile(r"[0-9a-f]{64}")
_DIGITS = re.compile(r"[0-9]+")
# Descriptive review flag only. Pinned feeds carry most official IDs below 10 million;
# 11629177 and the 196xxxxxx values seen locally exceed that and stay unresolved (never
# rejected, renamed, or dropped) until a verified crosswalk explains them.
ANOMALY_THRESHOLD = 10_000_000

AssignmentKind = Literal["assignment", "substitution", "alternate"]
IdentityStatus = Literal["verified", "unresolved", "conflict"]
LookupStatus = Literal["assigned", "incomplete_crew", "unresolved_identity", "missing_crew"]
ObservedCountStatus = Literal["three_ids", "four_ids", "other_count", "missing"]
ReconciliationStatus = Literal["match", "crew_mismatch", "missing_assignment", "missing_observed"]


class OfficialAssignmentError(ValueError):
    """Raised when an assignment receipt, identity or lookup input fails closed."""


def _aware(value: object, name: str) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise OfficialAssignmentError(f"{name} must be a timezone-aware datetime")
    return value


def _whole_id(value: object, name: str) -> int:
    if isinstance(value, bool):
        raise OfficialAssignmentError(f"{name} must be a positive whole number")
    if isinstance(value, int):
        result = value
    elif isinstance(value, float):
        if not math.isfinite(value) or value != int(value):
            raise OfficialAssignmentError(f"{name} must be a positive whole number")
        result = int(value)
    elif isinstance(value, str) and _DIGITS.fullmatch(value.strip()):
        result = int(value.strip())
    else:
        raise OfficialAssignmentError(f"{name} must be a positive whole number")
    if result <= 0:
        raise OfficialAssignmentError(f"{name} must be a positive whole number")
    return result


def normalize_game_id(value: object) -> str:
    """Canonical 10-digit NBA game ID from a string or a zero-stripped feed integer."""
    number = _whole_id(value, "game_id")
    if number > 9_999_999_999:
        raise OfficialAssignmentError("game_id has more than 10 digits")
    return f"{number:010d}"


def normalize_official_id(value: object) -> int:
    """Positive official/person ID, accepting the integral floats used for Parquet DOUBLEs."""
    return _whole_id(value, "official_id")


def season_end_year(game_id: str) -> int:
    """Season ending year encoded in an NBA game ID (``00225...`` -> 2026)."""
    canonical = normalize_game_id(game_id)
    start_two_digit = int(canonical[3:5])
    start_year = 1900 + start_two_digit if start_two_digit >= 90 else 2000 + start_two_digit
    return start_year + 1


def official_id_anomaly(official_id: int) -> str | None:
    """Magnitude review flag for IDs far outside the blocks dominating pinned feeds.

    This is never evidence of error and never changes identity status: normal-looking IDs
    without a crosswalk entry are equally unresolved.
    """
    if official_id > ANOMALY_THRESHOLD:
        return "magnitude_outlier_vs_pinned_feeds"
    return None


@dataclass(frozen=True)
class OfficialIdentity:
    official_id: int
    status: IdentityStatus
    display_name: str | None

    def __post_init__(self) -> None:
        object.__setattr__(self, "official_id", normalize_official_id(self.official_id))
        if self.status not in ("verified", "unresolved", "conflict"):
            raise OfficialAssignmentError(f"unknown identity status: {self.status!r}")
        if self.status == "verified":
            if not self.display_name or not self.display_name.strip():
                raise OfficialAssignmentError("verified identity needs a display name")
            object.__setattr__(self, "display_name", self.display_name.strip())
        elif self.display_name is not None:
            raise OfficialAssignmentError("unresolved or conflict identity must not carry a name")


@dataclass(frozen=True)
class IdentityCrosswalk:
    """Explicit official ID -> name receipt. Absence means unresolved, never a guess."""

    identities: Mapping[int, OfficialIdentity] = field(default_factory=dict)
    conflicts: tuple[int, ...] = ()

    def resolve(self, official_id: int) -> OfficialIdentity:
        normalized = normalize_official_id(official_id)
        found = self.identities.get(normalized)
        if found is not None:
            return found
        return OfficialIdentity(normalized, "conflict" if normalized in self.conflicts else "unresolved", None)


def build_identity_crosswalk(
    rows: Iterable[tuple[object, object]],
) -> IdentityCrosswalk:
    """Build identities from curated ``(official_id, display_name)`` rows.

    Blank names never verify an ID. Two distinct non-blank names for one ID are a conflict
    and resolve to no name; the conflicting names themselves are not retained as truth.
    """
    names: dict[int, set[str]] = defaultdict(set)
    seen: set[int] = set()
    for raw_id, raw_name in rows:
        official_id = normalize_official_id(raw_id)
        seen.add(official_id)
        if raw_name is None:
            continue
        if not isinstance(raw_name, str):
            raise OfficialAssignmentError("official display name must be text or None")
        if raw_name.strip():
            names[official_id].add(raw_name.strip())
    identities: dict[int, OfficialIdentity] = {}
    conflicts: list[int] = []
    for official_id in sorted(seen):
        found = names.get(official_id, set())
        if len(found) == 1:
            identities[official_id] = OfficialIdentity(official_id, "verified", next(iter(found)))
        elif len(found) > 1:
            conflicts.append(official_id)
            identities[official_id] = OfficialIdentity(official_id, "conflict", None)
        else:
            identities[official_id] = OfficialIdentity(official_id, "unresolved", None)
    return IdentityCrosswalk(dict(sorted(identities.items())), tuple(conflicts))


@dataclass(frozen=True)
class AssignmentRecord:
    """One immutable pregame assignment, substitution or alternate receipt row."""

    game_id: str
    official_id: int
    kind: AssignmentKind
    published_at: datetime
    captured_at: datetime
    source: str
    source_sha256: str
    revision: int = 1
    role: str | None = None
    replaces_official_id: int | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "game_id", normalize_game_id(self.game_id))
        object.__setattr__(self, "official_id", normalize_official_id(self.official_id))
        if self.kind not in ASSIGNMENT_KINDS:
            raise OfficialAssignmentError(f"unknown assignment kind: {self.kind!r}")
        published = _aware(self.published_at, "published_at")
        captured = _aware(self.captured_at, "captured_at")
        if published > captured:
            raise OfficialAssignmentError("published_at must not follow captured_at")
        object.__setattr__(self, "published_at", published)
        object.__setattr__(self, "captured_at", captured)
        if not isinstance(self.source, str) or not self.source.strip():
            raise OfficialAssignmentError("assignment source must be non-empty text")
        object.__setattr__(self, "source", self.source.strip())
        digest = self.source_sha256.strip().lower() if isinstance(self.source_sha256, str) else ""
        if _DIGEST.fullmatch(digest) is None:
            raise OfficialAssignmentError("source_sha256 must be a SHA-256 hex digest")
        object.__setattr__(self, "source_sha256", digest)
        object.__setattr__(self, "revision", _whole_id(self.revision, "revision"))
        if self.role is not None:
            if not isinstance(self.role, str):
                raise OfficialAssignmentError("role must be text or None")
            object.__setattr__(self, "role", self.role.strip() or None)
        if self.replaces_official_id is not None:
            object.__setattr__(
                self,
                "replaces_official_id",
                normalize_official_id(self.replaces_official_id),
            )
            if self.kind != "substitution":
                raise OfficialAssignmentError("replaces_official_id is only for substitutions")


@dataclass(frozen=True)
class ScheduledGame:
    game_id: str
    tip_at: datetime

    def __post_init__(self) -> None:
        object.__setattr__(self, "game_id", normalize_game_id(self.game_id))
        object.__setattr__(self, "tip_at", _aware(self.tip_at, "tip_at"))


@dataclass(frozen=True)
class CrewMember:
    official_id: int
    kind: AssignmentKind
    identity_status: IdentityStatus
    display_name: str | None
    role: str | None
    revision: int
    anomaly: str | None

    def __post_init__(self) -> None:
        object.__setattr__(self, "official_id", normalize_official_id(self.official_id))


@dataclass(frozen=True)
class PregameCrewLookup:
    """Point-in-time result. Future receipts contribute nothing, not even their IDs."""

    game_id: str
    origin: datetime
    status: LookupStatus
    crew: tuple[CrewMember, ...]
    substitutions: tuple[CrewMember, ...]
    alternates: tuple[CrewMember, ...]
    assignment_revision: int | None
    unresolved_ids: tuple[int, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "game_id", normalize_game_id(self.game_id))
        object.__setattr__(self, "origin", _aware(self.origin, "origin"))

    @property
    def assigned_ids(self) -> tuple[int, ...]:
        return tuple(member.official_id for member in self.crew)


def _checked_records(records: Iterable[AssignmentRecord]) -> list[AssignmentRecord]:
    checked: list[AssignmentRecord] = []
    for record in records:
        if not isinstance(record, AssignmentRecord):
            raise TypeError(
                "pregame lookup accepts AssignmentRecord receipts only; observed event "
                "officials must never be presented as a pregame crew"
            )
        checked.append(record)
    return checked


def _member(record: AssignmentRecord, crosswalk: IdentityCrosswalk) -> CrewMember:
    identity = crosswalk.resolve(record.official_id)
    return CrewMember(
        official_id=record.official_id,
        kind=record.kind,
        identity_status=identity.status,
        display_name=identity.display_name,
        role=record.role,
        revision=record.revision,
        anomaly=official_id_anomaly(record.official_id),
    )


def _latest_by_official(
    records: list[AssignmentRecord], kind: AssignmentKind
) -> tuple[int | None, tuple[AssignmentRecord, ...]]:
    selected = [record for record in records if record.kind == kind]
    if not selected:
        return None, ()
    revision = max(record.revision for record in selected)
    current = [record for record in selected if record.revision == revision]
    by_id: dict[int, AssignmentRecord] = {}
    for record in sorted(current, key=lambda r: (r.official_id, r.role or "", r.replaces_official_id or 0)):
        prior = by_id.get(record.official_id)
        if prior is not None and (prior.role, prior.replaces_official_id) != (
            record.role,
            record.replaces_official_id,
        ):
            raise OfficialAssignmentError(
                f"conflicting {kind} receipts for official {record.official_id} "
                f"at revision {revision} in game {record.game_id}"
            )
        by_id.setdefault(record.official_id, record)
    return revision, tuple(by_id[official_id] for official_id in sorted(by_id))


def lookup_pregame_crew(
    records: Iterable[AssignmentRecord],
    crosswalk: IdentityCrosswalk,
    game_id: object,
    origin: datetime,
    *,
    scheduled_tip_at: datetime | None = None,
    expected_crew_size: int = 3,
) -> PregameCrewLookup:
    """Effective pregame crew visible at ``origin`` from assignment receipts only.

    A record is visible only when ``published_at <= origin`` **and**
    ``captured_at <= origin``. The highest visible assignment revision per kind wins;
    visible substitutions with ``replaces_official_id`` replace that crew member, while
    alternates are reported separately and never join the crew. A substitution without a
    replacement target leaves the crew unchanged and is still reported. ``assigned`` is
    returned only for a full-size crew whose every member has a verified identity.
    """
    moment = _aware(origin, "origin")
    if scheduled_tip_at is not None and moment >= _aware(scheduled_tip_at, "scheduled_tip_at"):
        raise OfficialAssignmentError("pregame lookup origin must precede scheduled tip-off")
    if isinstance(expected_crew_size, bool) or not isinstance(expected_crew_size, int):
        raise OfficialAssignmentError("expected_crew_size must be a positive integer")
    if expected_crew_size <= 0:
        raise OfficialAssignmentError("expected_crew_size must be a positive integer")
    canonical_game = normalize_game_id(game_id)
    visible = [
        record
        for record in _checked_records(records)
        if record.game_id == canonical_game
        and record.published_at <= moment
        and record.captured_at <= moment
    ]
    assignment_revision, assignment_records = _latest_by_official(visible, "assignment")
    _, substitution_records = _latest_by_official(visible, "substitution")
    _, alternate_records = _latest_by_official(visible, "alternate")
    substitutions = tuple(_member(record, crosswalk) for record in substitution_records)
    alternates = tuple(_member(record, crosswalk) for record in alternate_records)
    if assignment_revision is None:
        return PregameCrewLookup(
            canonical_game, moment, "missing_crew", (), substitutions, alternates, None, ()
        )
    effective: dict[int, AssignmentRecord] = {r.official_id: r for r in assignment_records}
    for record in sorted(
        substitution_records, key=lambda r: (r.published_at, r.captured_at, r.official_id)
    ):
        if record.replaces_official_id is not None and record.replaces_official_id in effective:
            del effective[record.replaces_official_id]
            effective[record.official_id] = record
    crew_records = tuple(effective[official_id] for official_id in sorted(effective))
    crew = tuple(_member(record, crosswalk) for record in crew_records)
    unresolved = tuple(m.official_id for m in crew if m.identity_status != "verified")
    if len(crew) != expected_crew_size:
        status: LookupStatus = "incomplete_crew"
    elif unresolved:
        status = "unresolved_identity"
    else:
        status = "assigned"
    return PregameCrewLookup(
        canonical_game,
        moment,
        status,
        crew,
        substitutions,
        alternates,
        assignment_revision,
        unresolved,
    )


@dataclass(frozen=True)
class ObservedOfficialSet:
    """Retrospective distinct officials credited on events in one final feed (audit only)."""

    game_id: str
    official_ids: tuple[int, ...]
    positive_event_count: int
    count_status: ObservedCountStatus

    def __post_init__(self) -> None:
        object.__setattr__(self, "game_id", normalize_game_id(self.game_id))
        ids = tuple(normalize_official_id(value) for value in self.official_ids)
        if ids != tuple(sorted(set(ids))):
            raise OfficialAssignmentError("observed official IDs must be sorted and distinct")
        if isinstance(self.positive_event_count, bool) or self.positive_event_count < 0:
            raise OfficialAssignmentError("positive_event_count must be nonnegative")
        if (self.positive_event_count == 0) != (not ids):
            raise OfficialAssignmentError("positive_event_count and official IDs disagree")
        expected: ObservedCountStatus = (
            "missing" if not ids else "three_ids" if len(ids) == 3 else "four_ids" if len(ids) == 4 else "other_count"
        )
        if self.count_status != expected:
            raise OfficialAssignmentError(f"count_status must be {expected} for this observed set")
        object.__setattr__(self, "official_ids", ids)


@dataclass(frozen=True)
class ObservedBuild:
    per_game: tuple[ObservedOfficialSet, ...]
    total_events: int
    quarantined_events: int


def _row_value(row: Mapping[str, object], canonical: str, alias: str) -> object:
    if canonical in row:
        return row[canonical]
    if alias in row:
        return row[alias]
    raise OfficialAssignmentError(f"observed row lacks {canonical}/{alias}")


def _observed_id(value: object) -> tuple[int | None, bool]:
    """Return ``(id, quarantined)``; null/zero means the event credits no official."""
    if value is None:
        return None, False
    if isinstance(value, bool):
        return None, True
    try:
        number = _whole_id(value, "official_id")
    except OfficialAssignmentError:
        numeric_zero = (isinstance(value, float) and value == 0.0) or value == 0 or value == "0"
        return None, not numeric_zero
    return number, False


def build_observed_officials(rows: Iterable[Mapping[str, object]]) -> ObservedBuild:
    """Aggregate final-feed rows into per-game observed sets, quarantining bad IDs.

    Fractional, negative or non-numeric positive-event IDs are counted as quarantined
    instead of being attributed to anyone. An unusable game ID fails the whole build.
    """
    by_game: dict[str, set[int]] = defaultdict(set)
    positive: Counter[str] = Counter()
    total = quarantined = 0
    for row in rows:
        total += 1
        game_id = normalize_game_id(_row_value(row, "game_id", "gameId"))
        by_game.setdefault(game_id, set())
        official_id, bad = _observed_id(_row_value(row, "official_id", "officialId"))
        if bad:
            quarantined += 1
        elif official_id is not None:
            by_game[game_id].add(official_id)
            positive[game_id] += 1
    per_game: list[ObservedOfficialSet] = []
    for game_id in sorted(by_game):
        ids = tuple(sorted(by_game[game_id]))
        count_status: ObservedCountStatus = (
            "missing"
            if not ids
            else "three_ids"
            if len(ids) == 3
            else "four_ids"
            if len(ids) == 4
            else "other_count"
        )
        per_game.append(ObservedOfficialSet(game_id, ids, positive[game_id], count_status))
    return ObservedBuild(tuple(per_game), total, quarantined)


@dataclass(frozen=True)
class Reconciliation:
    """Postgame audit of a frozen pregame lookup against the observed final-feed set."""

    game_id: str
    status: ReconciliationStatus
    assigned_ids: tuple[int, ...]
    observed_ids: tuple[int, ...]
    only_assigned: tuple[int, ...]
    only_observed: tuple[int, ...]


def reconcile_after_game(
    lookup: PregameCrewLookup, observed: ObservedOfficialSet
) -> Reconciliation:
    """Compare, after the game, a pregame lookup with observed officials. Audit only."""
    if lookup.game_id != observed.game_id:
        raise OfficialAssignmentError("pregame lookup and observed set are for different games")
    assigned = lookup.assigned_ids
    if lookup.status == "missing_crew" or not assigned:
        return Reconciliation(lookup.game_id, "missing_assignment", assigned, observed.official_ids, (), observed.official_ids)
    if not observed.official_ids:
        return Reconciliation(lookup.game_id, "missing_observed", assigned, (), assigned, ())
    only_assigned = tuple(sorted(set(assigned) - set(observed.official_ids)))
    only_observed = tuple(sorted(set(observed.official_ids) - set(assigned)))
    status: ReconciliationStatus = (
        "match" if not only_assigned and not only_observed else "crew_mismatch"
    )
    return Reconciliation(lookup.game_id, status, assigned, observed.official_ids, only_assigned, only_observed)


@dataclass(frozen=True)
class CoverageRow:
    era_season_end_year: int
    lead: timedelta
    scheduled: int
    assigned: int
    incomplete_crew: int
    unresolved_identity: int
    missing_crew: int


def coverage_report(
    records: Iterable[AssignmentRecord],
    crosswalk: IdentityCrosswalk,
    scheduled: Iterable[ScheduledGame],
    *,
    leads: tuple[timedelta, ...] = (timedelta(hours=24), timedelta(hours=1), timedelta(minutes=30)),
) -> tuple[CoverageRow, ...]:
    """Scheduled-game pregame coverage by season era and pre-tip lead clock.

    Each scheduled game is looked up at ``tip_at - lead``. Rows are sorted by era, then by
    descending lead. This reports assignment-receipt coverage only; observed final-feed
    coverage is a separate retrospective quantity and is never counted here.
    """
    checked = _checked_records(records)
    games = list(scheduled)
    for game in games:
        if not isinstance(game, ScheduledGame):
            raise TypeError("coverage_report accepts ScheduledGame rows only")
    if not leads or any(not isinstance(lead, timedelta) or lead <= timedelta(0) for lead in leads):
        raise OfficialAssignmentError("leads must be positive timedeltas")
    if len(set(leads)) != len(leads):
        raise OfficialAssignmentError("leads must be distinct")
    tallies: dict[tuple[int, timedelta], Counter[str]] = defaultdict(Counter)
    for game in games:
        era = season_end_year(game.game_id)
        for lead in leads:
            result = lookup_pregame_crew(
                checked, crosswalk, game.game_id, game.tip_at - lead, scheduled_tip_at=game.tip_at
            )
            tallies[era, lead][result.status] += 1
            tallies[era, lead]["scheduled"] += 1
    rows = [
        CoverageRow(
            era,
            lead,
            tally["scheduled"],
            tally["assigned"],
            tally["incomplete_crew"],
            tally["unresolved_identity"],
            tally["missing_crew"],
        )
        for (era, lead), tally in tallies.items()
    ]
    return tuple(sorted(rows, key=lambda r: (r.era_season_end_year, -r.lead.total_seconds())))


def _canonical_record(record: AssignmentRecord) -> dict[str, Any]:
    return {
        "game_id": record.game_id,
        "official_id": record.official_id,
        "kind": record.kind,
        "role": record.role,
        "replaces_official_id": record.replaces_official_id,
        "revision": record.revision,
        "published_at": record.published_at.astimezone(UTC).isoformat(),
        "captured_at": record.captured_at.astimezone(UTC).isoformat(),
        "source": record.source,
        "source_sha256": record.source_sha256,
    }


def receipt_manifest(records: Iterable[AssignmentRecord]) -> dict[str, Any]:
    """Deterministic receipt for a set of assignment records (content digest included)."""
    checked = _checked_records(records)
    ordered = sorted(
        checked,
        key=lambda r: (
            r.game_id,
            r.kind,
            r.official_id,
            r.revision,
            r.published_at,
            r.captured_at,
            r.source,
        ),
    )
    lines = [
        json.dumps(_canonical_record(record), sort_keys=True, separators=(",", ":"))
        for record in ordered
    ]
    digest = sha256(("\n".join(lines) + ("\n" if lines else "")).encode()).hexdigest()
    return {
        "version": VERSION,
        "evidence_tier": "pregame_assignment_capture_bound",
        "records": len(ordered),
        "games": len({record.game_id for record in ordered}),
        "by_kind": dict(sorted(Counter(record.kind for record in ordered).items())),
        "sources": {
            source: sorted({r.source_sha256 for r in ordered if r.source == source})
            for source in sorted({record.source for record in ordered})
        },
        "records_sha256": digest,
        "restrictions": [
            "Assignment receipts only; observed event officials are retrospective diagnostics.",
            "Point-in-time use requires published_at and captured_at both at or before origin.",
            "Unresolved or conflict identities fail closed in pregame lookup.",
        ],
    }
