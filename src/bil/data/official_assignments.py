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
  It is itself a versioned, digested receipt with a UTC ``available_at``; a crosswalk that
  was not yet available at the lookup origin contributes no names (identities resolve as
  ``unresolved`` as of that origin). An ID without a verified crosswalk entry is
  ``unresolved`` however often it recurs, and a name conflict is ``conflict``. No name is
  ever inferred from event text or ID magnitude.

Assignment snapshots are atomic: every record at one revision must share one binding of
publication time, capture time, source and source digest, and revision numbers must not
reverse publication order. Substitutions bound to the current assignment snapshot apply
cumulatively in revision order (chains and reinstatement included); a substitution older
than a newer complete assignment expires and cannot survive it. Validation is scoped:
as-of lookup validates only the visible subset, while ``receipt_manifest`` over the whole
archive is a separate publishing precondition. Ambiguous joins — mixed snapshots,
conflicting or unverifiable substitutions, a missing scheduled tip — fail closed instead
of returning a misleading status.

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
from numbers import Integral, Real
from types import MappingProxyType
from typing import Any, Literal

VERSION = "official-assignments-issue-563-v2"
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


def _utc(value: object, name: str) -> datetime:
    moment = _aware(value, name)
    if moment.utcoffset() != timedelta(0):
        raise OfficialAssignmentError(f"{name} must be UTC")
    return moment.astimezone(UTC)


def _digest(value: object, name: str = "source_sha256") -> str:
    digest = value.strip().lower() if isinstance(value, str) else ""
    if _DIGEST.fullmatch(digest) is None:
        raise OfficialAssignmentError(f"{name} must be a SHA-256 hex digest")
    return digest


def _version(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise OfficialAssignmentError("version must be non-empty text")
    return value.strip()


def _is_bool(value: object) -> bool:
    """Python bool plus numpy bool scalars (whose type name varies by numpy version)."""
    if isinstance(value, bool):
        return True
    value_type = type(value)
    return value_type.__module__ not in ("builtins",) and value_type.__name__ in ("bool", "bool_")


def _whole_id(value: object, name: str) -> int:
    # Integral/Real cover numpy int64/float64 scalars from Parquet/pandas rows without
    # importing numpy; bool (including numpy bool) is never an ID.
    if _is_bool(value):
        raise OfficialAssignmentError(f"{name} must be a positive whole number")
    if isinstance(value, Integral):
        result = int(value)
    elif isinstance(value, Real):
        number = float(value)
        if not math.isfinite(number) or number != int(number):
            raise OfficialAssignmentError(f"{name} must be a positive whole number")
        result = int(number)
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
    """Versioned, digested official ID -> name receipt, available from ``available_at``.

    ``available_at`` must be UTC-aware, ``version`` non-empty text and ``digest`` a SHA-256
    hex digest (see ``build_identity_crosswalk``, which computes the digest over the
    canonical content). Absence of an ID means unresolved, never a guess.
    """

    identities: Mapping[int, OfficialIdentity] = field(default_factory=dict)
    conflicts: tuple[int, ...] = ()
    available_at: datetime = field(kw_only=True)
    version: str = field(kw_only=True)
    digest: str = field(kw_only=True)

    def __post_init__(self) -> None:
        object.__setattr__(self, "available_at", _utc(self.available_at, "available_at"))
        object.__setattr__(self, "version", _version(self.version))
        object.__setattr__(self, "digest", _digest(self.digest, "digest"))
        cleaned: dict[int, OfficialIdentity] = {}
        for key, identity in self.identities.items():
            if not isinstance(identity, OfficialIdentity):
                raise OfficialAssignmentError("crosswalk identities must be OfficialIdentity rows")
            normalized_key = normalize_official_id(key)
            if normalized_key != identity.official_id:
                raise OfficialAssignmentError(
                    "crosswalk identity key disagrees with its official_id"
                )
            cleaned[normalized_key] = identity
        object.__setattr__(self, "identities", MappingProxyType(dict(sorted(cleaned.items()))))
        conflict_ids = tuple(normalize_official_id(value) for value in self.conflicts)
        if len(set(conflict_ids)) != len(conflict_ids):
            raise OfficialAssignmentError("crosswalk conflicts must be distinct")
        conflict_set = set(conflict_ids)
        for official_id, identity in cleaned.items():
            if (identity.status == "conflict") != (official_id in conflict_set):
                raise OfficialAssignmentError("identity disagrees with conflicts")
        object.__setattr__(self, "conflicts", tuple(sorted(conflict_set)))

        if self.digest != _crosswalk_digest(
            self.identities, self.conflicts, self.available_at, self.version
        ):
            raise OfficialAssignmentError("crosswalk digest does not match its canonical content")

    def resolve(self, official_id: int) -> OfficialIdentity:
        """Stored identity, ignoring availability time. Not a point-in-time operation."""
        normalized = normalize_official_id(official_id)
        found = self.identities.get(normalized)
        if found is not None:
            return found
        return OfficialIdentity(
            normalized, "conflict" if normalized in self.conflicts else "unresolved", None
        )

    def resolve_at(self, official_id: int, origin: datetime) -> OfficialIdentity:
        """Identity as knowable at ``origin``; a not-yet-available crosswalk joins nothing."""
        moment = _aware(origin, "origin")
        normalized = normalize_official_id(official_id)
        if self.available_at > moment:
            return OfficialIdentity(normalized, "unresolved", None)
        return self.resolve(normalized)


def _crosswalk_digest(
    identities: Mapping[int, OfficialIdentity],
    conflicts: tuple[int, ...],
    available_at: datetime,
    version: str,
) -> str:
    canonical = {
        "version": version,
        "available_at": available_at.astimezone(UTC).isoformat(),
        "identities": [
            [identity.official_id, identity.status, identity.display_name]
            for identity in (identities[key] for key in sorted(identities))
        ],
        "conflicts": sorted(conflicts),
    }
    return sha256(json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def build_identity_crosswalk(
    rows: Iterable[tuple[object, object]],
    *,
    available_at: datetime,
    version: str,
    digest: str | None = None,
) -> IdentityCrosswalk:
    """Build identities from curated ``(official_id, display_name)`` rows.

    Blank names never verify an ID. Two distinct non-blank names for one ID are a conflict
    and resolve to no name; the conflicting names themselves are not retained as truth.
    The receipt digest is computed over the canonical content, version and UTC
    ``available_at``; a supplied ``digest`` must match it exactly.
    """
    available = _utc(available_at, "available_at")
    crosswalk_version = _version(version)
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
    computed = _crosswalk_digest(identities, tuple(conflicts), available, crosswalk_version)
    if digest is not None and _digest(digest, "digest") != computed:
        raise OfficialAssignmentError("crosswalk digest does not match its canonical content")
    return IdentityCrosswalk(
        dict(sorted(identities.items())),
        tuple(conflicts),
        available_at=available,
        version=crosswalk_version,
        digest=computed,
    )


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
        object.__setattr__(self, "source_sha256", _digest(self.source_sha256))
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
            if self.replaces_official_id == self.official_id:
                raise OfficialAssignmentError("a substitution cannot replace itself")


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
    scheduled_tip_at: datetime
    crosswalk_version: str
    crosswalk_digest: str
    crosswalk_available_at: datetime

    def __post_init__(self) -> None:
        object.__setattr__(self, "game_id", normalize_game_id(self.game_id))
        object.__setattr__(self, "origin", _aware(self.origin, "origin"))
        object.__setattr__(
            self, "scheduled_tip_at", _aware(self.scheduled_tip_at, "scheduled_tip_at")
        )
        object.__setattr__(self, "crosswalk_version", _version(self.crosswalk_version))
        object.__setattr__(self, "crosswalk_digest", _digest(self.crosswalk_digest, "digest"))
        object.__setattr__(
            self, "crosswalk_available_at", _utc(self.crosswalk_available_at, "available_at")
        )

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


def _member(record: AssignmentRecord, crosswalk: IdentityCrosswalk, origin: datetime) -> CrewMember:
    identity = crosswalk.resolve_at(record.official_id, origin)
    return CrewMember(
        official_id=record.official_id,
        kind=record.kind,
        identity_status=identity.status,
        display_name=identity.display_name,
        role=record.role,
        revision=record.revision,
        anomaly=official_id_anomaly(record.official_id),
    )


@dataclass(frozen=True)
class _Snapshot:
    revision: int
    records: tuple[AssignmentRecord, ...]
    published_at: datetime
    captured_at: datetime


def _binding(record: AssignmentRecord) -> tuple[datetime, datetime, str, str]:
    return (record.published_at, record.captured_at, record.source, record.source_sha256)


def _validate_snapshot_archive(records: list[AssignmentRecord], *, scope: str) -> None:
    """Atomicity plus revision/publication order for one record set.

    Every (game, kind, revision) group must share one binding, and revision numbers
    must not reverse publication order within a (game, kind): a higher revision may
    not be published before a lower one. ``scope`` labels the set being validated —
    the visible subset for an as-of lookup, or the whole archive for the manifest
    publishing gate. The two scopes are deliberately separate (see ``receipt_manifest``
    and ``asof_manifest``).
    """
    bindings: dict[tuple[str, AssignmentKind, int], set[tuple[datetime, datetime, str, str]]] = (
        defaultdict(set)
    )
    for record in records:
        bindings[record.game_id, record.kind, record.revision].add(_binding(record))
    published: dict[tuple[str, AssignmentKind], list[tuple[int, datetime]]] = defaultdict(list)
    for (game_id, kind, revision), group in sorted(bindings.items()):
        if len(group) != 1:
            raise OfficialAssignmentError(
                f"mixed {kind} snapshot at revision {revision} for game {game_id} "
                f"in {scope}: records must share one published_at, captured_at, "
                "source and source_sha256"
            )
        published[game_id, kind].append((revision, next(iter(group))[0]))
    for (game_id, kind), revisions in sorted(published.items()):
        ordered = sorted(revisions)
        for (previous_revision, previous_at), (revision, published_at) in zip(
            ordered, ordered[1:], strict=False
        ):
            if published_at < previous_at:
                raise OfficialAssignmentError(
                    f"revision {revision} published before revision {previous_revision} "
                    f"for {kind} in game {game_id} in {scope}: "
                    "revision numbers must not reverse publication order"
                )


def _snapshot(
    visible: list[AssignmentRecord],
    game_id: str,
    kind: AssignmentKind,
    revision: int,
) -> _Snapshot:
    """One atomic snapshot: all of its records share a single publication/capture/hash binding.

    Validate only visible rows. The manifest separately validates the entire archive.
    """
    bindings = {
        _binding(record)
        for record in visible
        if record.game_id == game_id and record.kind == kind and record.revision == revision
    }
    if len(bindings) != 1:
        raise OfficialAssignmentError(
            f"mixed {kind} snapshot at revision {revision} for game {game_id}: "
            "records must share one published_at, captured_at, source and source_sha256"
        )
    published_at, captured_at, _, _ = next(iter(bindings))
    by_id: dict[int, AssignmentRecord] = {}
    current = [
        record
        for record in visible
        if record.game_id == game_id and record.kind == kind and record.revision == revision
    ]
    for record in sorted(
        current, key=lambda r: (r.official_id, r.role or "", r.replaces_official_id or 0)
    ):
        prior = by_id.get(record.official_id)
        if prior is not None and (prior.role, prior.replaces_official_id) != (
            record.role,
            record.replaces_official_id,
        ):
            raise OfficialAssignmentError(
                f"conflicting {kind} receipts for official {record.official_id} "
                f"at revision {revision} in game {game_id}"
            )
        by_id.setdefault(record.official_id, record)
    return _Snapshot(
        revision,
        tuple(by_id[official_id] for official_id in sorted(by_id)),
        published_at,
        captured_at,
    )


def _visible_snapshots(
    visible: list[AssignmentRecord],
    game_id: str,
    kind: AssignmentKind,
) -> dict[int, _Snapshot]:
    revisions = sorted(
        {record.revision for record in visible if record.game_id == game_id and record.kind == kind}
    )
    return {revision: _snapshot(visible, game_id, kind, revision) for revision in revisions}


def _eligible_snapshots(
    snapshots: Mapping[int, _Snapshot], assignment: _Snapshot
) -> list[_Snapshot]:
    """Snapshots bound to ``assignment``, in revision order.

    Publication time orders versions; capture time only gates visibility and atomicity,
    so a late capture of the assignment cannot expire a logically newer snapshot. A
    snapshot published before a newer complete assignment — including one reinstating
    the substituted-out official — has expired and cannot survive it.
    """
    return [
        snapshots[revision]
        for revision in sorted(snapshots)
        if snapshots[revision].published_at >= assignment.published_at
    ]


def _bound_to_assignment(
    snapshots: Mapping[int, _Snapshot], assignment: _Snapshot
) -> _Snapshot | None:
    eligible = _eligible_snapshots(snapshots, assignment)
    return eligible[-1] if eligible else None


def _checked_crosswalk(crosswalk: IdentityCrosswalk) -> IdentityCrosswalk:
    if not isinstance(crosswalk, IdentityCrosswalk):
        raise TypeError("pregame lookup requires an explicit IdentityCrosswalk receipt")
    return crosswalk


def lookup_pregame_crew(
    records: Iterable[AssignmentRecord],
    crosswalk: IdentityCrosswalk,
    game_id: object,
    origin: datetime,
    *,
    scheduled_tip_at: datetime,
    expected_crew_size: int = 3,
) -> PregameCrewLookup:
    """Effective pregame crew visible at ``origin`` from assignment receipts only.

    A scheduled tip is required and the origin must precede it. A record is visible only
    when ``published_at <= origin`` **and** ``captured_at <= origin``. The manifest
    checks (atomic binding per revision, revision numbers not reversing publication
    order) run over this visible subset only, before any selection: a conflict in a
    future receipt can never veto an earlier prediction. (The whole-archive manifest
    is a separate publishing gate — see ``receipt_manifest``/``asof_manifest``.)
    Assignment, substitution and alternate snapshots are atomic (one
    publication/capture/source/hash binding per revision; mixed snapshots are
    rejected). Substitution snapshots bound to the current assignment snapshot —
    published no earlier than it — apply cumulatively in revision order: each
    snapshot replaces targets in the crew effective at its step, so chains and
    reinstatement by a later substitution work, while a substitution published
    before a newer complete assignment has expired and cannot survive it. Within
    one snapshot substitutions are simultaneous (distinct targets and replacements,
    no intra-snapshot chain); conflicting, self, targetless or unverifiable
    substitutions are rejected, never guessed. Alternates bound to the current
    assignment are reported separately and never join the crew.

    Identities join only through a crosswalk already available at the origin: a late or
    unknown identity contributes no name and the crew cannot be ``assigned``. The
    result binds the scheduled tip and the crosswalk version, digest and availability.
    ``assigned`` means a full-size crew whose every member has a verified identity as
    of the origin.
    """
    if scheduled_tip_at is None:
        raise OfficialAssignmentError("scheduled_tip_at is required for a pregame lookup")
    tip = _aware(scheduled_tip_at, "scheduled_tip_at")
    moment = _aware(origin, "origin")
    if moment >= tip:
        raise OfficialAssignmentError("pregame lookup origin must precede scheduled tip-off")
    checked_crosswalk = _checked_crosswalk(crosswalk)
    if isinstance(expected_crew_size, bool) or not isinstance(expected_crew_size, int):
        raise OfficialAssignmentError("expected_crew_size must be a positive integer")
    if expected_crew_size <= 0:
        raise OfficialAssignmentError("expected_crew_size must be a positive integer")
    canonical_game = normalize_game_id(game_id)
    universe = _checked_records(records)
    visible = [
        record
        for record in universe
        if record.game_id == canonical_game
        and record.published_at <= moment
        and record.captured_at <= moment
    ]
    # Manifest validation over the visible subset, before lookup: future receipts are
    # not in this set and therefore cannot veto this prediction.
    _validate_snapshot_archive(visible, scope="visible subset")

    def result(
        status: LookupStatus,
        crew: tuple[CrewMember, ...],
        substitutions: tuple[CrewMember, ...],
        alternates: tuple[CrewMember, ...],
        revision: int | None,
        unresolved: tuple[int, ...],
    ) -> PregameCrewLookup:
        return PregameCrewLookup(
            canonical_game,
            moment,
            status,
            crew,
            substitutions,
            alternates,
            revision,
            unresolved,
            tip,
            checked_crosswalk.version,
            checked_crosswalk.digest,
            checked_crosswalk.available_at,
        )

    assignment_snapshots = _visible_snapshots(visible, canonical_game, "assignment")
    alternate_snapshots = _visible_snapshots(visible, canonical_game, "alternate")
    if not assignment_snapshots:
        alternates = (
            tuple(
                _member(record, checked_crosswalk, moment)
                for record in alternate_snapshots[max(alternate_snapshots)].records
            )
            if alternate_snapshots
            else ()
        )
        # No base crew to bind a substitution to: none is reported or joined.
        return result("missing_crew", (), (), alternates, None, ())
    assignment = assignment_snapshots[max(assignment_snapshots)]
    substitution_snapshots = _eligible_snapshots(
        _visible_snapshots(visible, canonical_game, "substitution"), assignment
    )
    alternate_snapshot = _bound_to_assignment(alternate_snapshots, assignment)
    alternates = tuple(
        _member(record, checked_crosswalk, moment)
        for record in (alternate_snapshot.records if alternate_snapshot else ())
    )
    effective: dict[int, AssignmentRecord] = {r.official_id: r for r in assignment.records}
    applied_substitutions: list[AssignmentRecord] = []
    # Sequential cumulative application in revision order: each snapshot sees the crew
    # effective after the previous one, so chains (E replaces D, who replaced B) and
    # reinstatement by substitution (B replaces D) join against the effective crew.
    # Within one snapshot the substitutions are simultaneous and must be disjoint.
    for snapshot in substitution_snapshots:
        records = snapshot.records
        targets = [record.replaces_official_id for record in records]
        if any(target is None for target in targets):
            raise OfficialAssignmentError(
                "ambiguous substitution without replaces_official_id cannot be joined to a crew"
            )
        if len(set(targets)) != len(targets):
            raise OfficialAssignmentError("conflicting substitutions replace the same official")
        replacements = [record.official_id for record in records]
        if len(set(replacements)) != len(replacements):
            raise OfficialAssignmentError("conflicting substitutions name the same replacement")
        if set(replacements) & set(targets):
            raise OfficialAssignmentError(
                "conflicting substitutions chain within one snapshot; "
                "a chain must arrive as sequential snapshots"
            )
        for record in records:
            target = record.replaces_official_id
            assert target is not None  # narrowed by the check above
            if target not in effective:
                raise OfficialAssignmentError(
                    f"substitution target {target} is not in the effective crew; no unverified join"
                )
            if record.official_id in effective:
                raise OfficialAssignmentError(
                    f"substitution replacement {record.official_id} "
                    "is already in the effective crew"
                )
            if record.official_id == target:  # construction also rejects this
                raise OfficialAssignmentError("a substitution cannot replace itself")
        for record in records:
            target = record.replaces_official_id
            assert target is not None
            del effective[target]
            effective[record.official_id] = record
        applied_substitutions.extend(records)
    substitutions = tuple(
        _member(record, checked_crosswalk, moment) for record in applied_substitutions
    )
    crew = tuple(
        _member(effective[official_id], checked_crosswalk, moment)
        for official_id in sorted(effective)
    )
    unresolved = tuple(m.official_id for m in crew if m.identity_status != "verified")
    if len(crew) != expected_crew_size:
        status: LookupStatus = "incomplete_crew"
    elif unresolved:
        status = "unresolved_identity"
    else:
        status = "assigned"
    return result(status, crew, substitutions, alternates, assignment.revision, unresolved)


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
            "missing"
            if not ids
            else "three_ids"
            if len(ids) == 3
            else "four_ids"
            if len(ids) == 4
            else "other_count"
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
    """Return ``(id, quarantined)``; null/NaN/zero means the event credits no official.

    NaN (Python float or numpy floating scalar, as produced by Parquet DOUBLE columns)
    is treated exactly like null. Booleans and other unusable values are quarantined.
    """
    if value is None:
        return None, False
    if _is_bool(value):
        return None, True
    if isinstance(value, Real) and math.isnan(float(value)):
        return None, False
    try:
        number = _whole_id(value, "official_id")
    except OfficialAssignmentError:
        numeric_zero = (isinstance(value, Real) and float(value) == 0.0) or value == "0"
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
        return Reconciliation(
            lookup.game_id,
            "missing_assignment",
            assigned,
            observed.official_ids,
            (),
            observed.official_ids,
        )
    if not observed.official_ids:
        return Reconciliation(lookup.game_id, "missing_observed", assigned, (), assigned, ())
    only_assigned = tuple(sorted(set(assigned) - set(observed.official_ids)))
    only_observed = tuple(sorted(set(observed.official_ids) - set(assigned)))
    status: ReconciliationStatus = (
        "match" if not only_assigned and not only_observed else "crew_mismatch"
    )
    return Reconciliation(
        lookup.game_id, status, assigned, observed.official_ids, only_assigned, only_observed
    )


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
    """Deterministic receipt for an archive of assignment records (content digest included).

    This is the **archive gate**: a separate precondition for publishing an input
    archive. It validates every supplied record — each (game, kind, revision) group
    must be one atomic snapshot sharing a single publication/capture/source/hash
    binding, and revision numbers must not reverse publication order. A whole-archive
    failure rejects publishing that input; it must never veto an earlier as-of
    prediction, which validates only its visible subset (``asof_manifest`` and
    ``lookup_pregame_crew``).
    """
    checked = _checked_records(records)
    _validate_snapshot_archive(checked, scope="receipt manifest")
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
            "Each revision is one atomic snapshot bound by publication, capture, source and hash.",
            "Revision numbers must not reverse publication order within a (game, kind).",
            "Archive gate: whole-archive conflicts reject publishing this input; "
            "they do not veto an earlier as-of lookup over its visible subset.",
            "Unresolved, conflict or not-yet-available identities fail closed in pregame lookup.",
        ],
    }


def asof_manifest(
    records: Iterable[AssignmentRecord], *, game_id: object, origin: datetime
) -> dict[str, Any]:
    """Manifest over the subset visible at ``origin`` for one game — the lookup gate.

    Validates (and receipts) only records for ``game_id`` with ``published_at`` and
    ``captured_at`` at or before ``origin``. Future receipts are excluded before
    validation, so a future mixed snapshot or revision-order reversal in the wider
    archive cannot veto this as-of manifest or an earlier prediction. Contrastingly,
    ``receipt_manifest`` over the whole archive is the separate publishing gate.
    """
    moment = _aware(origin, "origin")
    canonical_game = normalize_game_id(game_id)
    visible = [
        record
        for record in _checked_records(records)
        if record.game_id == canonical_game
        and record.published_at <= moment
        and record.captured_at <= moment
    ]
    _validate_snapshot_archive(visible, scope="visible subset")
    return receipt_manifest(visible)
