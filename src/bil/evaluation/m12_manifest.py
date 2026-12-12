"""Point-in-time evidence manifest for M12 historical forecasts (#537).

An entry maps one dated canonical revision to its game, team and player
keys and records the source rights, content hash, release/capture clocks,
freshness rule, units, quality tier, fallback and missing reason. Entries
without traceable evidence are quarantined, never silently dropped.
Strict forecast selection admits witnessed sources only. A distinct,
explicitly labelled retrospective selector follows ADR-0040 for pinned
historical replays: retrospective date proxies may enter there, but the
selection is marked ``retrospective`` with a caller-supplied label and is
never silently promoted to strict. In both modes, entries carrying a
missing reason, postgame fields or disallowed paths are never measured
forecast inputs, whatever clocks their revision carries.
"""

import json
import re
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from typing import Literal

from bil.evaluation.eligibility import (
    EASTERN,
    Revision,
    ValidationError,
    digest,
    eastern_origin,
    require,
    resolve_revisions,
)

TimeBasis = Literal["witnessed_availability", "retrospective_date_proxy", "unknown"]
QualityTier = Literal[
    "gold",
    "silver",
    "gold_silver_by_season_pin",
    "bronze_historical_pbp",
    "regular_only_extension",
    "box_only",
    "unknown_by_season_pin",
]

POSTGAME_FIELD_NAMES = frozenset(
    {
        "actual_tip",
        "actual_tip_at",
        "attendance",
        "away_final",
        "away_score",
        "final_away_points",
        "final_home_points",
        "final_margin",
        "final_score",
        "final_total_points",
        "finalized_at",
        "home_final",
        "home_score",
        "home_win_final",
        "margin_final",
        "overtime_periods_final",
        "played",
        "postgame_attendance",
        "result_final",
        "total_final",
        "win_final",
    }
)
POSTGAME_FIELD_PREFIXES = ("actual_", "final_", "finalized", "outcome_", "postgame_")
DISALLOWED_PATH_PARTS = frozenset({"grading", "held_out", "outcomes", "postgame", "scorer"})


def is_postgame_field(field: str) -> bool:
    name = field.strip().lower()
    return (
        name in POSTGAME_FIELD_NAMES
        or name.startswith(POSTGAME_FIELD_PREFIXES)
        or name.endswith("_final")
    )


def is_disallowed_path(path: str) -> bool:
    lowered = path.replace("\\", "/").lower()
    if "postgame_" in lowered:
        return True
    tokens = {token for token in re.split(r"[^a-z0-9]+", lowered) if token}
    return bool(tokens & (DISALLOWED_PATH_PARTS | {"outcome"}))


SCHEDULE_FAMILIES = frozenset({"schedule_pregame_context", "pregame_availability"})
SelectionMode = Literal["strict_rolling", "retrospective"]


def forecast_excluded_fields(columns: Iterable[str]) -> tuple[str, ...]:
    """Columns that must never enter a forecast: postgame outcomes and coaches."""
    return tuple(
        sorted(
            {column for column in columns if is_postgame_field(column) or "coach" in column.lower()}
        )
    )


def pregame_field_names(columns: Iterable[str]) -> tuple[str, ...]:
    """Forecast-usable columns: everything except the excluded postgame/coach fields."""
    excluded = set(forecast_excluded_fields(columns))
    return tuple(column for column in columns if column not in excluded)


def assert_forecast_fields(fields: Iterable[str]) -> None:
    for field in fields:
        require(not is_postgame_field(field), f"postgame field is not a forecast input: {field}")


@dataclass(frozen=True)
class EvidenceSource:
    """Pinned source declaration shared by entries from one artifact family."""

    source_id: str
    family: str
    version: str
    rights: str
    quality_tier: QualityTier
    time_basis: TimeBasis
    units: tuple[tuple[str, str], ...]
    fallback: str
    freshness_rule: str
    release_clock: str
    required_for_core: bool = False
    artifact_path: str | None = None

    def validate(self) -> tuple[str, ...]:
        reasons = []
        for label, value in (
            ("source_id", self.source_id),
            ("family", self.family),
            ("version", self.version),
            ("rights", self.rights),
            ("fallback", self.fallback),
            ("freshness_rule", self.freshness_rule),
            ("release_clock", self.release_clock),
        ):
            if not (isinstance(value, str) and value):
                reasons.append(f"missing_{label}")
        if self.time_basis not in {"witnessed_availability", "retrospective_date_proxy", "unknown"}:
            reasons.append("invalid_time_basis")
        if not self.units:
            reasons.append("missing_units")
        return tuple(reasons)


@dataclass(frozen=True)
class EvidenceEntry:
    """One revision mapped to canonical keys, with its evidence clocks."""

    source: EvidenceSource
    revision: Revision
    game_id: str
    team_ids: tuple[str, ...]
    player_ids: tuple[str, ...]
    field_names: tuple[str, ...] = ()
    artifact_path: str | None = None
    missing_reason: str | None = None

    @property
    def resolution_key(self) -> str:
        """Namespaced canonical key so distinct families never compete for one slot."""
        return "\x1f".join((self.source.family, self.source.source_id, self.revision.key))

    @property
    def identity(self) -> tuple[str, int]:
        return self.resolution_key, self.revision.revision

    @property
    def path(self) -> str | None:
        return self.artifact_path or self.source.artifact_path

    def quarantine_reasons(self) -> tuple[str, ...]:
        reasons = list(self.source.validate())
        try:
            self.revision.validate()
        except ValidationError as exc:
            reasons.append(str(exc))
        if not self.game_id:
            reasons.append("missing_canonical_game_key")
        if not self.team_ids and not self.player_ids:
            reasons.append("missing_canonical_team_or_player_key")
        if any(not key for key in (*self.team_ids, *self.player_ids)):
            reasons.append("empty_canonical_key")
        if self.source.time_basis == "witnessed_availability" and (
            self.revision.availability_basis == "unknown" or self.revision.available_at is None
        ):
            reasons.append("witnessed_availability_requires_availability_evidence")
        if (
            self.source.time_basis == "retrospective_date_proxy"
            and self.revision.observed_date is None
        ):
            reasons.append("retrospective_proxy_requires_observed_date_proxy")
        return tuple(reasons)

    def forecast_rejection(self, *, allow_retrospective: bool = False) -> str | None:
        if self.source.time_basis not in {
            "witnessed_availability",
            "retrospective_date_proxy",
            "unknown",
        }:
            return "invalid_time_basis"
        if not allow_retrospective and self.source.time_basis != "witnessed_availability":
            return f"time_basis_not_witnessed:{self.source.time_basis}"
        if self.revision.kind == "schedule" and self.source.family not in SCHEDULE_FAMILIES:
            return "schedule_kind_family_mismatch"
        if self.missing_reason:
            return "missing_reason_entry_not_measured"
        if not allow_retrospective and (
            self.revision.availability_basis == "unknown" or self.revision.available_at is None
        ):
            return "availability_unknown_not_measured"
        declared = (*self.field_names, *(name for name, _unit in self.source.units))
        bad_fields = [field for field in declared if is_postgame_field(field)]
        if bad_fields:
            return f"postgame_field:{bad_fields[0]}"
        paths = [self.artifact_path, self.source.artifact_path]
        artifact_id = self.revision.source_artifact_id
        if isinstance(artifact_id, str) and ("/" in artifact_id or "\\" in artifact_id):
            paths.append(artifact_id)
        if any(path is not None and is_disallowed_path(path) for path in paths):
            return "disallowed_data_path"
        return None

    def record(self) -> dict[str, object]:
        revision = self.revision
        return {
            "source_id": self.source.source_id,
            "family": self.source.family,
            "version": self.source.version,
            "rights": self.source.rights,
            "quality_tier": self.source.quality_tier,
            "time_basis": self.source.time_basis,
            "release_clock": self.source.release_clock,
            "freshness_rule": self.source.freshness_rule,
            "fallback": self.source.fallback,
            "required_for_core": self.source.required_for_core,
            "units": dict(self.source.units),
            "artifact_path": self.path,
            "canonical_key": revision.key,
            "resolution_key": self.resolution_key.replace("\x1f", "|"),
            "revision": revision.revision,
            "source_artifact_id": revision.source_artifact_id,
            "content_sha256": revision.content_sha256,
            "kind": revision.kind,
            "availability_basis": revision.availability_basis,
            "available_at": revision.available_at.isoformat()
            if revision.available_at is not None
            else None,
            "evidence_ref": revision.evidence_ref,
            "observed_date": revision.observed_date.isoformat()
            if revision.observed_date is not None
            else None,
            "observed_at": revision.observed_at.isoformat()
            if revision.observed_at is not None
            else None,
            "finalized_at": revision.finalized_at.isoformat()
            if revision.finalized_at is not None
            else None,
            "game_id": self.game_id,
            "team_ids": list(self.team_ids),
            "player_ids": list(self.player_ids),
            "field_names": list(self.field_names),
            "missing_reason": self.missing_reason,
        }


@dataclass(frozen=True)
class Quarantine:
    source_id: str
    canonical_key: str
    revision: int | None
    reasons: tuple[str, ...]


@dataclass(frozen=True)
class Manifest:
    """Admitted entries plus every quarantined input with its reason."""

    entries: tuple[EvidenceEntry, ...]
    quarantined: tuple[Quarantine, ...]

    @property
    def digest_sha256(self) -> str:
        payload = "\n".join(
            json.dumps(entry.record(), sort_keys=True, separators=(",", ":"))
            for entry in self.entries
        )
        return digest(payload.encode())


def _quarantine(entry: EvidenceEntry, reasons: Iterable[str]) -> Quarantine:
    return Quarantine(
        entry.source.source_id or "unknown_source",
        entry.revision.key or "unknown_key",
        entry.revision.revision if isinstance(entry.revision.revision, int) else None,
        tuple(sorted(set(reasons))),
    )


def _sort_quarantined(items: list[Quarantine]) -> tuple[Quarantine, ...]:
    return tuple(
        sorted(
            items,
            key=lambda item: (item.canonical_key, item.revision or 0, item.source_id, item.reasons),
        )
    )


def build_manifest(entries: Iterable[EvidenceEntry]) -> Manifest:
    """Admit one entry per namespaced identity; conflicts admit none of them.

    Distinct entries claiming the same (family, source, key, revision) are
    all quarantined with ``conflicting_duplicate_canonical_revision`` — there
    is no first-wins winner, so the result does not depend on input order.
    Exact duplicates collapse to one admitted entry.
    """
    valid: list[EvidenceEntry] = []
    quarantined: list[Quarantine] = []
    for entry in entries:
        reasons = entry.quarantine_reasons()
        if reasons:
            quarantined.append(_quarantine(entry, reasons))
        else:
            valid.append(entry)
    groups: dict[tuple[str, int], list[EvidenceEntry]] = {}
    for entry in valid:
        groups.setdefault(entry.identity, []).append(entry)
    admitted: list[EvidenceEntry] = []
    for identity in sorted(groups):
        group = groups[identity]
        if len(set(group)) > 1:
            for entry in group:
                quarantined.append(
                    _quarantine(entry, ("conflicting_duplicate_canonical_revision",))
                )
            continue
        admitted.append(group[0])
        for _entry in group[1:]:
            quarantined.append(_quarantine(_entry, ("duplicate_canonical_revision",)))
    return Manifest(tuple(admitted), _sort_quarantined(quarantined))


def row_content_sha256(row: Mapping[str, object]) -> str:
    """Deterministic content hash for one pinned row (dates/instants via ``str``)."""
    payload = json.dumps(dict(row), sort_keys=True, separators=(",", ":"), default=str)
    return digest(payload.encode())


def _as_date(value: object) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str) and value:
        return date.fromisoformat(value[:10])
    raise ValidationError(f"expected a date, got {value!r}")


def _as_utc_instant(value: object) -> datetime | None:
    if value is None:
        return None
    parsed: datetime
    if isinstance(value, str):
        text = value[:-1] + "+00:00" if value.endswith("Z") else value
        parsed = datetime.fromisoformat(text)
    elif isinstance(value, datetime):
        parsed = value
    else:
        raise ValidationError(f"expected an instant, got {value!r}")
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _as_int(value: object, default: int) -> int:
    if value is None:
        return default
    if isinstance(value, bool):
        raise ValidationError(f"expected an integer, got {value!r}")
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        return int(value)
    raise ValidationError(f"expected an integer, got {value!r}")


def _required_text(row: Mapping[str, object], key: str) -> str:
    value = row.get(key)
    require(value is not None and str(value).strip(), f"pinned row missing {key}")
    return str(value).strip()


def _observed_proxy_instant(observed_date: date | None) -> datetime | None:
    """Eastern-midnight proxy instant for a retrospective observed date.

    This is a date proxy, not a witnessed observation time; sources built
    with it must declare ``retrospective_date_proxy`` time basis.
    """
    return eastern_origin(observed_date) if observed_date is not None else None


def feature_entry_from_row(
    row: Mapping[str, object],
    *,
    source: EvidenceSource,
    field_names: Iterable[str],
    source_artifact_id: str,
) -> EvidenceEntry:
    """Map one features-v2 ``player_game`` row to a keyed retrospective entry."""
    game_id = _required_text(row, "game_id")
    team_id = _required_text(row, "team_id")
    player_id = _required_text(row, "player_id")
    observed_date = _as_date(row.get("observed_date"))
    revision = Revision(
        key=f"{source.family}:{game_id}:{team_id}:{player_id}",
        revision=_as_int(row.get("stream_revision"), 1),
        source_artifact_id=source_artifact_id,
        content_sha256=row_content_sha256(row),
        kind="observation",
        availability_basis="unknown",
        available_at=None,
        evidence_ref=None,
        observed_date=observed_date,
        observed_at=_observed_proxy_instant(observed_date),
    )
    return EvidenceEntry(
        source,
        revision,
        game_id,
        (team_id,),
        (player_id,),
        tuple(field_names),
    )


def bronze_entry_from_row(
    row: Mapping[str, object],
    *,
    source: EvidenceSource,
    field_names: Iterable[str],
    source_artifact_id: str,
    missing_reason: str | None = None,
) -> EvidenceEntry:
    """Map one bronze game/game-stream row (joined) to a keyed entry.

    ``actual_tip_at``/``finalized_at`` may be present in the row as clocks;
    they are not forecast fields unless the caller lists them in
    ``field_names``, in which case selection rejects them fail-closed.
    """
    game_id = _required_text(row, "game_id")
    observed_date = _as_date(row.get("observed_date")) or _as_date(row.get("game_date"))
    basis_value = row.get("availability_basis")
    basis: Literal["published", "capture_bound", "unknown"] = "unknown"
    if basis_value == "published":
        basis = "published"
    elif basis_value == "capture_bound":
        basis = "capture_bound"
    available_at = _as_utc_instant(row.get("available_at")) if basis != "unknown" else None
    teams = tuple(
        text
        for text in (
            _required_text(row, "home_team_id") if row.get("home_team_id") else "",
            _required_text(row, "away_team_id") if row.get("away_team_id") else "",
        )
        if text
    )
    ingested = row.get("ingested_at")
    revision = Revision(
        key=f"bronze:{game_id}",
        revision=_as_int(row.get("revision"), 1),
        source_artifact_id=source_artifact_id,
        content_sha256=row_content_sha256(row),
        kind="observation",
        availability_basis=basis,
        available_at=available_at,
        evidence_ref=f"bronze-ingest:{ingested}" if ingested is not None else source.source_id,
        observed_date=observed_date,
        observed_at=_observed_proxy_instant(observed_date),
        finalized_at=_as_utc_instant(row.get("finalized_at")),
    )
    return EvidenceEntry(
        source,
        revision,
        game_id,
        teams,
        (),
        tuple(field_names),
        missing_reason=missing_reason,
    )


def schedule_entry_from_row(
    row: Mapping[str, object],
    *,
    source: EvidenceSource,
    field_names: Iterable[str],
    source_artifact_id: str,
) -> EvidenceEntry:
    """Map one game-context team-game row to a keyed schedule entry."""
    game_id = _required_text(row, "game_id")
    team_id = _required_text(row, "team_id")
    teams = tuple(
        dict.fromkeys(
            text
            for text in (
                team_id,
                str(row["opponent_id"]).strip() if row.get("opponent_id") else "",
            )
            if text
        )
    )
    game_day = _as_date(row.get("game_date"))
    # These summaries must precede the game even when the row is selected
    # for the current day. Null is valid at the start of a season.
    for key in ("standings_through", "previous_game_date"):
        through = _as_date(row.get(key))
        if through is not None and (game_day is None or through >= game_day):
            raise ValidationError(f"{key} must precede the scheduled game")
    revision = Revision(
        key=f"schedule:{game_id}:{team_id}",
        revision=1,
        source_artifact_id=source_artifact_id,
        content_sha256=row_content_sha256(row),
        kind="schedule",
        availability_basis="unknown",
        available_at=None,
        evidence_ref=None,
        observed_date=game_day,
    )
    return EvidenceEntry(source, revision, game_id, teams, (), tuple(field_names))


@dataclass(frozen=True)
class ForecastSelection:
    entries: tuple[EvidenceEntry, ...]
    exclusions: tuple[tuple[str, int], ...]
    quarantined: tuple[Quarantine, ...]
    mode: SelectionMode = "strict_rolling"
    label: str | None = None

    @property
    def is_retrospective(self) -> bool:
        return self.mode == "retrospective"


def _select(
    manifest: Manifest,
    *,
    cutoff: datetime,
    rating_date: date | None,
    families: Iterable[str] | None,
    mode: SelectionMode,
    label: str | None,
) -> ForecastSelection:
    require(cutoff.utcoffset() is not None, "cutoff must include a time zone")
    cutoff_day = cutoff.astimezone(EASTERN).date()
    schedule_limit = min(cutoff_day, rating_date or cutoff_day)
    allowed = None if families is None else set(families)
    candidates: list[EvidenceEntry] = []
    quarantined = list(manifest.quarantined)
    excluded: Counter[str] = Counter()
    for entry in manifest.entries:
        if allowed is not None and entry.source.family not in allowed:
            excluded["family_not_selected"] += 1
            continue
        reasons = entry.quarantine_reasons()
        if reasons:
            ordered = tuple(sorted(set(reasons)))
            quarantined.append(_quarantine(entry, ordered))
            excluded[ordered[0]] += 1
            continue
        rejection = entry.forecast_rejection(allow_retrospective=mode == "retrospective")
        if (
            rejection is None
            and rating_date is None
            and not (entry.revision.kind == "schedule" and entry.source.family in SCHEDULE_FAMILIES)
        ):
            rejection = "rating_date_required_for_forecast"
        # A historical schedule row contains derived standings and rest.
        # Unlike a witnessed upcoming fixture, its date bounds visibility.
        if rejection is None and mode == "retrospective" and entry.revision.kind == "schedule":
            game_day = entry.revision.observed_date
            if game_day is None or game_day > schedule_limit:
                excluded["schedule_outside_replay_date"] += 1
                continue
        if rejection is not None:
            quarantined.append(_quarantine(entry, (rejection,)))
            excluded[rejection] += 1
            continue
        candidates.append(entry)
    # Re-apply deterministic duplicate handling so a hand-built Manifest that
    # bypassed build_manifest cannot smuggle in a first-wins conflict.
    groups: dict[tuple[str, int], list[EvidenceEntry]] = {}
    for entry in candidates:
        groups.setdefault(entry.identity, []).append(entry)
    unique: list[EvidenceEntry] = []
    for identity in sorted(groups):
        group = groups[identity]
        if len(set(group)) > 1:
            for entry in group:
                quarantined.append(
                    _quarantine(entry, ("conflicting_duplicate_canonical_revision",))
                )
                excluded["conflicting_duplicate_canonical_revision"] += 1
            continue
        unique.append(group[0])
        for entry in group[1:]:
            quarantined.append(_quarantine(entry, ("duplicate_canonical_revision",)))
            excluded["duplicate_canonical_revision"] += 1
    namespaced = [replace(entry.revision, key=entry.resolution_key) for entry in unique]
    selection = resolve_revisions(
        namespaced,
        cutoff=cutoff,
        mode=mode,
        role="features",
        rating_date=rating_date,
    )
    by_identity = {entry.identity: entry for entry in unique}
    for reason, count in selection.exclusions:
        excluded[reason] += count
    return ForecastSelection(
        tuple(by_identity[(revision.key, revision.revision)] for revision in selection.rows),
        tuple(sorted(excluded.items())),
        _sort_quarantined(quarantined),
        mode,
        label,
    )


def select_for_forecast(
    manifest: Manifest,
    *,
    cutoff: datetime,
    rating_date: date | None = None,
    families: Iterable[str] | None = None,
) -> ForecastSelection:
    """Select strict-rolling forecast inputs; mutating later rows cannot leak in.

    Only witnessed, measured entries are admitted. Without a rating date the
    played-before gate cannot be enforced, so non-schedule rows are rejected
    rather than waved through on clocks alone. Revision resolution is
    namespaced by (family, source), preserving distinct families that share
    a canonical game key.
    """
    return _select(
        manifest,
        cutoff=cutoff,
        rating_date=rating_date,
        families=families,
        mode="strict_rolling",
        label=None,
    )


def select_retrospective(
    manifest: Manifest,
    *,
    cutoff: datetime,
    rating_date: date | None = None,
    families: Iterable[str] | None = None,
    label: str,
) -> ForecastSelection:
    """Select labelled retrospective inputs for pinned replays (ADR-0040).

    Distinct from strict selection: the caller must supply a non-empty
    ``label`` and the result carries ``mode="retrospective"`` so it can
    never be silently promoted to a strict forecast. Retrospective and
    unknown time bases are admitted under eligibility's retrospective
    resolution, but missing-reason, postgame-field, disallowed-path,
    schedule-kind and duplicate-conflict rejections still apply, and
    non-schedule rows still require a rating date.
    """
    require(bool(label), "retrospective selection requires an explicit label")
    return _select(
        manifest,
        cutoff=cutoff,
        rating_date=rating_date,
        families=families,
        mode="retrospective",
        label=label,
    )


@dataclass(frozen=True)
class CoverageCount:
    numerator: int
    denominator: int
    present_outside_denominator: int = 0

    @property
    def rate(self) -> float | None:
        """A null rate when there is no denominator; never a fabricated zero."""
        return None if self.denominator == 0 else self.numerator / self.denominator

    def record(self) -> dict[str, object]:
        return {
            "numerator": self.numerator,
            "denominator": self.denominator,
            "rate": self.rate,
            "present_outside_denominator": self.present_outside_denominator,
        }


def coverage(denominator: Iterable[str], present: Iterable[str]) -> CoverageCount:
    base = set(denominator)
    seen = set(present)
    return CoverageCount(len(base & seen), len(base), len(seen - base))


@dataclass(frozen=True)
class GameCoverage:
    game_id: str
    core_retained: bool
    present_families: tuple[str, ...]
    missing: tuple[tuple[str, str, str], ...]


def retain_core_games(
    core_game_ids: Iterable[str],
    optional_presence: Mapping[str, Iterable[str]],
    missing_reasons: Mapping[str, str],
    fallbacks: Mapping[str, str],
    *,
    required_presence: Mapping[str, Iterable[str]] | None = None,
) -> tuple[GameCoverage, ...]:
    """Keep every core (box+lineup) game; missing optional inputs get a fallback.

    With ``required_presence``, ``core_retained`` is measured rather than
    assumed: a game is retained only if present in every required family,
    and required absences are reported in ``missing`` like optional ones.
    """
    for family in optional_presence:
        require(bool(missing_reasons.get(family)), f"missing reason required for {family}")
        require(bool(fallbacks.get(family)), f"fallback required for {family}")
    presence = {family: set(games) for family, games in optional_presence.items()}
    required = (
        {family: set(games) for family, games in required_presence.items()}
        if required_presence is not None
        else {}
    )
    rows = []
    for game_id in sorted(set(core_game_ids)):
        missing = tuple(
            (family, missing_reasons[family], fallbacks[family])
            for family in sorted(presence)
            if game_id not in presence[family]
        ) + tuple(
            (
                family,
                missing_reasons.get(family, "required_family_absent"),
                fallbacks.get(family, "excluded_from_core_required_family_missing"),
            )
            for family in sorted(required)
            if game_id not in required[family]
        )
        present = tuple(
            sorted(
                {
                    *(family for family in presence if game_id in presence[family]),
                    *(family for family in required if game_id in required[family]),
                }
            )
        )
        retained = all(game_id in games for games in required.values()) if required else True
        rows.append(GameCoverage(game_id, retained, present, missing))
    return tuple(rows)


_PRIVATE_RIGHTS = "private_noncommercial_no_redistribution_upstream_unverified"


def canonical_sources() -> tuple[EvidenceSource, ...]:
    """Declared pins for the historical families (#537); live witnessed slots stay empty."""
    return (
        EvidenceSource(
            "features-v2.1:player_game",
            "box",
            "features-v2.1",
            _PRIVATE_RIGHTS,
            "gold_silver_by_season_pin",
            "retrospective_date_proxy",
            (("minutes", "minutes"), ("points", "points"), ("fga", "attempts")),
            "core_box_game_missing_means_no_core_row_reason_required",
            "observed_date_strictly_before_eastern_rating_date",
            "retrospective_cutoff_2026-07-01_not_witnessed_release",
            required_for_core=True,
        ),
        EvidenceSource(
            "features-v2.1:lineup_game",
            "lineup",
            "features-v2.1",
            _PRIVATE_RIGHTS,
            "gold_silver_by_season_pin",
            "retrospective_date_proxy",
            (("fga_for", "attempts"), ("fga_against", "attempts")),
            "core_lineup_game_missing_means_no_core_row_reason_required",
            "observed_date_strictly_before_eastern_rating_date",
            "retrospective_cutoff_2026-07-01_not_witnessed_release",
            required_for_core=True,
        ),
        EvidenceSource(
            "features-v2.1:shot",
            "shot",
            "features-v2.1",
            _PRIVATE_RIGHTS,
            "gold_silver_by_season_pin",
            "retrospective_date_proxy",
            (("xfg", "probability_0_1"), ("xpts", "expected_points")),
            "box_lineup_core_retained_missing_shot_explicit_never_zero",
            "observed_date_strictly_before_eastern_rating_date",
            "retrospective_cutoff_2026-07-01_not_witnessed_release",
        ),
        EvidenceSource(
            "matchups-v2-remediation",
            "matchup",
            "matchups-v2",
            _PRIVATE_RIGHTS,
            "unknown_by_season_pin",
            "retrospective_date_proxy",
            (("partial_possessions", "possessions"), ("fga_pp", "per_partial_possession")),
            "box_lineup_core_retained_missing_matchup_explicit_never_zero",
            "strictly_prior_trailing_365_day_history_only_visible_from_null_in_pin",
            "retrospective_cutoff_2026-07-01_not_witnessed_release",
        ),
        EvidenceSource(
            "lagged-tracking-v2.1",
            "lagged_tracking",
            "lagged-tracking-v2.1",
            _PRIVATE_RIGHTS,
            "unknown_by_season_pin",
            "retrospective_date_proxy",
            (("drives_36", "per_36_minutes"), ("usage_share", "share_0_1")),
            "box_lineup_core_retained_missing_tracking_explicit_never_zero",
            "prior_completed_season_file_only_never_same_season_totals",
            "retrospective_season_pin_not_witnessed_release",
        ),
        EvidenceSource(
            "game-context-v3",
            "schedule_pregame_context",
            "game-context-v3",
            _PRIVATE_RIGHTS,
            "unknown_by_season_pin",
            "retrospective_date_proxy",
            (("rest_days", "days"), ("travel_miles", "miles"), ("win_pct", "share_0_1")),
            "schedule_based_row_retained_even_when_pregame_batch_missing",
            "standings_and_schedule_through_prior_games_only_postgame_fields_excluded",
            "retrospective_cutoff_not_witnessed_schedule_version",
        ),
        EvidenceSource(
            "stint-split-v1-issue490",
            "lineup",
            "stint-split-v1",
            _PRIVATE_RIGHTS,
            "regular_only_extension",
            "retrospective_date_proxy",
            (("possession_weight", "possession_share"),),
            "regular_only_extension_never_pooled_as_playoffs_or_added_to_24304_base",
            "regular_season_only_observed_strictly_before_cutoff",
            "retrospective_cutoff_not_witnessed_release",
        ),
        EvidenceSource(
            "issue-491-bronze",
            "lineup",
            "issue-491-two-rules-v4",
            _PRIVATE_RIGHTS,
            "bronze_historical_pbp",
            "retrospective_date_proxy",
            (("possession_weight", "possession_share"),),
            "bronze_failure_falls_back_to_box_only_label_never_silent_upgrade",
            "observed_date_strictly_before_cutoff_capture_bound_is_2026_capture_not_1996_release",
            "capture_bound_2026_ingest_not_witnessed_1996_release",
        ),
        EvidenceSource(
            "pregame-availability-witnessed",
            "pregame_availability",
            "m12-contract-pregame-v1",
            "record_at_capture_no_historical_pin_in_this_manifest",
            "unknown_by_season_pin",
            "witnessed_availability",
            (("play_probability", "probability_0_1"),),
            "schedule_based_row_retained_missing_batch_explicit",
            "visible_by_T_minus_25_freeze_T_minus_30_update_only",
            "witnessed_schedule_version_required_no_retrospective_proxy",
        ),
    )
