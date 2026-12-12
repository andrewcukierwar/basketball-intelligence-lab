"""Offline fixtures for #563: pregame assignment lookup and observed-official audit."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from bil.data.official_assignments import (
    AssignmentRecord,
    IdentityCrosswalk,
    ObservedOfficialSet,
    OfficialAssignmentError,
    PregameCrewLookup,
    ScheduledGame,
    asof_manifest,
    build_identity_crosswalk,
    build_observed_officials,
    coverage_report,
    lookup_pregame_crew,
    normalize_game_id,
    normalize_official_id,
    official_id_anomaly,
    receipt_manifest,
    reconcile_after_game,
    season_end_year,
)

PROBE_SHA = "a" * 64
OTHER_SHA = "b" * 64
TIP = datetime(2026, 10, 21, 23, 30, tzinfo=UTC)
CW_AVAILABLE = datetime(2025, 1, 1, tzinfo=UTC)
NAMES = [(1146, "A"), (2534, "B"), (200833, "C"), (2882, "D"), (9999, "Alt")]


def crosswalk(
    rows: object = (),
    *,
    available_at: datetime = CW_AVAILABLE,
    version: str = "fixture-v1",
) -> IdentityCrosswalk:
    return build_identity_crosswalk(
        rows,  # type: ignore[arg-type]
        available_at=available_at,
        version=version,
    )


def record(
    official_id: object,
    *,
    game_id: object = "0022600001",
    kind: str = "assignment",
    published_at: datetime = TIP - timedelta(days=1),
    captured_at: datetime = TIP - timedelta(hours=23),
    revision: int = 1,
    role: str | None = None,
    replaces: object = None,
    source_sha256: str = PROBE_SHA,
) -> AssignmentRecord:
    return AssignmentRecord(
        game_id=game_id,  # type: ignore[arg-type]
        official_id=official_id,  # type: ignore[arg-type]
        kind=kind,  # type: ignore[arg-type]
        published_at=published_at,
        captured_at=captured_at,
        source="fixture assignment page",
        source_sha256=source_sha256,
        revision=revision,
        role=role,
        replaces_official_id=replaces,  # type: ignore[arg-type]
    )


def crew_records(game_id: str = "0022600001", **kwargs: object) -> list[AssignmentRecord]:
    return [record(oid, game_id=game_id, **kwargs) for oid in (1146, 2534, 200833)]  # type: ignore[arg-type]


def lookup(
    records: object,
    cw: object,
    origin: datetime,
    *,
    tip: datetime | None = TIP,
    game: object = "0022600001",
) -> PregameCrewLookup:
    return lookup_pregame_crew(
        records,  # type: ignore[arg-type]
        cw,  # type: ignore[arg-type]
        game,  # type: ignore[arg-type]
        origin,
        scheduled_tip_at=tip,  # type: ignore[arg-type]
    )


def test_id_normalization_matches_pinned_feed_shapes() -> None:
    assert normalize_game_id(22500001) == "0022500001"  # CDN integer form
    assert normalize_game_id("0022500621") == "0022500621"  # Bentes string form
    assert normalize_official_id(11629177.0) == 11629177  # Parquet DOUBLE form
    assert normalize_official_id("2534") == 2534
    assert season_end_year("0022500621") == 2026
    assert season_end_year("0042500207") == 2026
    for bad in (0, -1, 1.5, True, None, "12a"):
        with pytest.raises(OfficialAssignmentError):
            normalize_official_id(bad)  # type: ignore[arg-type]


def test_anomaly_flag_is_advisory_never_a_rejection() -> None:
    assert official_id_anomaly(11629177) == "magnitude_outlier_vs_pinned_feeds"
    assert official_id_anomaly(196700040) == "magnitude_outlier_vs_pinned_feeds"
    assert official_id_anomaly(623127) is None
    assert official_id_anomaly(204059) is None


def test_identity_crosswalk_verified_unresolved_conflict() -> None:
    cw = crosswalk(
        [
            (1146, " Ref A "),
            (2534, None),
            (200833, "Ref C"),
            (200833, "Ref C"),
            (999, "One"),
            (999, "Two"),
        ]
    )
    assert cw.resolve(1146).display_name == "Ref A"
    assert cw.resolve(2534).status == "unresolved"
    assert cw.resolve(200833).status == "verified"
    assert cw.resolve(999).display_name is None
    assert cw.resolve(999).status == "conflict"
    assert cw.resolve(424242).status == "unresolved"  # absent means unresolved
    assert cw.conflicts == (999,)
    assert cw.version == "fixture-v1"
    assert len(cw.digest) == 64


def test_crosswalk_receipt_requires_utc_availability_version_and_digest() -> None:
    rows = [(1146, "Ref A")]
    with pytest.raises(TypeError):
        build_identity_crosswalk(rows)  # type: ignore[call-arg]
    with pytest.raises(OfficialAssignmentError, match="timezone-aware"):
        crosswalk(rows, available_at=CW_AVAILABLE.replace(tzinfo=None))  # type: ignore[arg-type]
    non_utc = datetime(2025, 1, 1, 12, tzinfo=ZoneInfo("America/New_York"))
    with pytest.raises(OfficialAssignmentError, match="must be UTC"):
        crosswalk(rows, available_at=non_utc)
    with pytest.raises(OfficialAssignmentError, match="version"):
        crosswalk(rows, version="  ")
    with pytest.raises(OfficialAssignmentError, match="digest"):
        build_identity_crosswalk(rows, available_at=CW_AVAILABLE, version="v1", digest="nope")
    with pytest.raises(OfficialAssignmentError, match="does not match"):
        build_identity_crosswalk(rows, available_at=CW_AVAILABLE, version="v1", digest=OTHER_SHA)
    built = build_identity_crosswalk(rows, available_at=CW_AVAILABLE, version="v1")
    again = build_identity_crosswalk(
        rows, available_at=CW_AVAILABLE, version="v1", digest=built.digest
    )
    assert again.digest == built.digest
    other_version = build_identity_crosswalk(rows, available_at=CW_AVAILABLE, version="v2")
    assert other_version.digest != built.digest
    with pytest.raises(TypeError):
        IdentityCrosswalk()  # type: ignore[call-arg]


def test_late_crosswalk_joins_no_names_and_unknown_crosswalk_is_rejected() -> None:
    records = crew_records()
    late = crosswalk(NAMES, available_at=TIP - timedelta(minutes=10))
    early = lookup(records, late, TIP - timedelta(hours=1))
    assert early.status == "unresolved_identity"
    assert [m.display_name for m in early.crew] == [None, None, None]
    assert early.unresolved_ids == (1146, 2534, 200833)
    assert "A" not in {m.display_name for m in early.crew}
    assert early.crosswalk_version == "fixture-v1"
    assert early.crosswalk_digest == late.digest
    assert early.crosswalk_available_at == late.available_at
    assert early.scheduled_tip_at == TIP
    ready = lookup(records, late, TIP - timedelta(minutes=5))
    assert ready.status == "assigned"
    with pytest.raises(TypeError, match="explicit IdentityCrosswalk"):
        lookup(records, None, TIP - timedelta(minutes=5))


def test_scheduled_tip_is_required_and_origin_must_precede_it() -> None:
    cw = crosswalk(NAMES)
    with pytest.raises(TypeError):
        lookup_pregame_crew(crew_records(), cw, "0022600001", TIP - timedelta(minutes=30))
    with pytest.raises(OfficialAssignmentError, match="scheduled_tip_at is required"):
        lookup_pregame_crew(
            crew_records(),
            cw,
            "0022600001",
            TIP - timedelta(minutes=30),
            scheduled_tip_at=None,  # type: ignore[arg-type]
        )
    with pytest.raises(OfficialAssignmentError, match="precede scheduled tip"):
        lookup(crew_records(), cw, TIP)


def test_point_in_time_lookup_requires_publish_and_capture() -> None:
    cw = crosswalk(NAMES)
    records = crew_records()
    early = lookup(records, cw, TIP - timedelta(days=2))
    assert early.status == "missing_crew"
    assert early.crew == ()
    published_only = lookup(records, cw, TIP - timedelta(hours=23, minutes=30))
    assert published_only.status == "missing_crew"
    assert "1146" not in repr(published_only)
    ready = lookup(records, cw, TIP - timedelta(minutes=30))
    assert ready.status == "assigned"
    assert ready.assigned_ids == (1146, 2534, 200833)
    assert [m.display_name for m in ready.crew] == ["A", "B", "C"]


def test_revision_supersedes_only_once_visible() -> None:
    cw = crosswalk(NAMES)
    rev1 = crew_records()
    rev2 = [
        record(oid, revision=2, captured_at=TIP - timedelta(hours=2))
        for oid in (1146, 2882, 200833)
    ]
    between = lookup(rev1 + rev2, cw, TIP - timedelta(hours=3))
    assert between.assignment_revision == 1
    assert between.assigned_ids == (1146, 2534, 200833)
    later = lookup(rev1 + rev2, cw, TIP - timedelta(hours=1))
    assert later.assignment_revision == 2
    assert later.assigned_ids == (1146, 2882, 200833)


def test_mixed_snapshot_same_revision_is_rejected_atomically() -> None:
    cw = crosswalk(NAMES)
    mixed_capture = crew_records() + [
        record(2882, captured_at=TIP - timedelta(hours=22))  # same revision, other capture
    ]
    with pytest.raises(OfficialAssignmentError, match="mixed assignment snapshot"):
        lookup(mixed_capture, cw, TIP - timedelta(minutes=30))
    mixed_hash = [record(1146), record(2534, source_sha256=OTHER_SHA), record(200833)]
    with pytest.raises(OfficialAssignmentError, match="mixed assignment snapshot"):
        lookup(mixed_hash, cw, TIP - timedelta(minutes=30))
    with pytest.raises(OfficialAssignmentError, match="mixed assignment snapshot"):
        receipt_manifest(mixed_hash)
    # Identical duplicate rows in one binding are one snapshot, not a conflict.
    duplicated = crew_records() + crew_records()
    assert lookup(duplicated, cw, TIP - timedelta(minutes=30)).status == "assigned"


def test_substitution_replaces_and_alternate_never_joins_crew() -> None:
    cw = crosswalk(NAMES)
    records = crew_records() + [
        record(
            2882,
            kind="substitution",
            replaces=2534,
            published_at=TIP - timedelta(hours=5),
            captured_at=TIP - timedelta(hours=4),
        ),
        record(
            9999,
            kind="alternate",
            published_at=TIP - timedelta(hours=5),
            captured_at=TIP - timedelta(hours=4),
        ),
    ]
    before = lookup(records, cw, TIP - timedelta(hours=6))
    assert before.assigned_ids == (1146, 2534, 200833)
    after = lookup(records, cw, TIP - timedelta(minutes=30))
    assert after.assigned_ids == (1146, 2882, 200833)
    assert [m.official_id for m in after.substitutions] == [2882]
    assert [m.official_id for m in after.alternates] == [9999]
    assert 9999 not in after.assigned_ids


def test_older_substitution_expires_at_newer_complete_assignment_including_reinstatement() -> None:
    cw = crosswalk(NAMES)
    rev1 = crew_records(published_at=TIP - timedelta(days=2), captured_at=TIP - timedelta(hours=47))
    substitution = record(
        2882,
        kind="substitution",
        replaces=2534,
        published_at=TIP - timedelta(days=1),
        captured_at=TIP - timedelta(hours=20),
    )
    # Newer complete assignment reinstates 2534 (and keeps the original crew).
    rev2 = [
        record(
            oid,
            revision=2,
            published_at=TIP - timedelta(hours=18),
            captured_at=TIP - timedelta(hours=17),
        )
        for oid in (1146, 2534, 200833)
    ]
    during_substitution = lookup(rev1 + [substitution], cw, TIP - timedelta(hours=19))
    assert during_substitution.assigned_ids == (1146, 2882, 200833)
    assert [m.official_id for m in during_substitution.substitutions] == [2882]
    after_rev2 = lookup(rev1 + [substitution] + rev2, cw, TIP - timedelta(minutes=30))
    assert after_rev2.assignment_revision == 2
    assert after_rev2.assigned_ids == (1146, 2534, 200833)  # 2534 reinstated
    assert after_rev2.substitutions == ()  # older substitution did not survive rev2
    assert after_rev2.status == "assigned"
    # A substitution published/captured after rev2 binds to rev2 and applies again.
    late_substitution = record(
        2882,
        kind="substitution",
        replaces=2534,
        revision=2,
        published_at=TIP - timedelta(hours=10),
        captured_at=TIP - timedelta(hours=9),
    )
    applied = lookup(
        rev1 + [substitution] + rev2 + [late_substitution], cw, TIP - timedelta(minutes=30)
    )
    assert applied.assigned_ids == (1146, 2882, 200833)
    assert [m.official_id for m in applied.substitutions] == [2882]


def test_substitution_binding_orders_by_publication_not_capture() -> None:
    cw = crosswalk(NAMES)
    # Rev2 was published before the substitution but captured long after it. Publication
    # orders versions, so the substitution binds to rev2 once both are visible.
    rev2 = [
        record(
            oid,
            revision=2,
            published_at=TIP - timedelta(hours=18),
            captured_at=TIP - timedelta(hours=2),
        )
        for oid in (1146, 2534, 200833)
    ]
    substitution = record(
        2882,
        kind="substitution",
        replaces=2534,
        published_at=TIP - timedelta(hours=16),
        captured_at=TIP - timedelta(hours=15),
    )
    result = lookup(rev2 + [substitution], cw, TIP - timedelta(minutes=30))
    assert result.assigned_ids == (1146, 2882, 200833)
    assert [m.official_id for m in result.substitutions] == [2882]


def test_conflicting_or_unverifiable_substitutions_are_rejected() -> None:
    cw = crosswalk(NAMES + [(9998, "E")])
    base_kwargs = {
        "kind": "substitution",
        "published_at": TIP - timedelta(hours=5),
        "captured_at": TIP - timedelta(hours=4),
    }
    with pytest.raises(OfficialAssignmentError, match="cannot replace itself"):
        record(
            2534,
            kind="substitution",
            replaces=2534,
            published_at=TIP - timedelta(hours=5),
            captured_at=TIP - timedelta(hours=4),
        )
    duplicate_target = crew_records() + [
        record(2882, replaces=2534, **base_kwargs),
        record(9998, replaces=2534, **base_kwargs),
    ]
    with pytest.raises(OfficialAssignmentError, match="same official"):
        lookup(duplicate_target, cw, TIP - timedelta(minutes=30))
    duplicate_replacement = crew_records() + [
        record(2882, replaces=2534, **base_kwargs),
        record(2882, replaces=1146, **base_kwargs),
    ]
    with pytest.raises(OfficialAssignmentError, match="conflicting substitution"):
        lookup(duplicate_replacement, cw, TIP - timedelta(minutes=30))
    targetless = crew_records() + [record(2882, **base_kwargs)]
    with pytest.raises(OfficialAssignmentError, match="without replaces_official_id"):
        lookup(targetless, cw, TIP - timedelta(minutes=30))
    absent_target = crew_records() + [record(2882, replaces=999999, **base_kwargs)]
    with pytest.raises(OfficialAssignmentError, match="not in the effective crew"):
        lookup(absent_target, cw, TIP - timedelta(minutes=30))
    replacement_already_crew = crew_records() + [record(200833, replaces=2534, **base_kwargs)]
    with pytest.raises(OfficialAssignmentError, match="already in the effective crew"):
        lookup(replacement_already_crew, cw, TIP - timedelta(minutes=30))


def test_unresolved_identity_and_incomplete_crew_fail_closed() -> None:
    records = crew_records()
    empty = crosswalk([])
    unresolved = lookup(records, empty, TIP - timedelta(minutes=30))
    assert unresolved.status == "unresolved_identity"
    assert unresolved.unresolved_ids == (1146, 2534, 200833)
    assert all(m.display_name is None for m in unresolved.crew)
    partial = lookup(records[:2], empty, TIP - timedelta(minutes=30))
    assert partial.status == "incomplete_crew"
    assert len(partial.crew) == 2


def test_lookup_rejects_observed_sets() -> None:
    observed = ObservedOfficialSet("0022600001", (1146, 2534, 200833), 51, "three_ids")
    with pytest.raises(TypeError, match="never be presented as a pregame crew"):
        lookup([observed], crosswalk([]), TIP - timedelta(hours=1))


def test_record_validation_is_strict() -> None:
    with pytest.raises(OfficialAssignmentError, match="published_at must not follow"):
        record(1146, published_at=TIP, captured_at=TIP - timedelta(hours=1))
    with pytest.raises(OfficialAssignmentError, match="timezone-aware"):
        record(1146, published_at=TIP.replace(tzinfo=None))  # type: ignore[arg-type]
    bad = record(1146)
    with pytest.raises(OfficialAssignmentError, match="SHA-256"):
        AssignmentRecord(**{**bad.__dict__, "source_sha256": "not-a-digest"})
    with pytest.raises(OfficialAssignmentError, match="only for substitutions"):
        record(1146, kind="assignment", replaces=2534)


def test_observed_build_quarantines_bad_ids_and_counts_sets() -> None:
    rows = [
        {"game_id": "0022600087", "official_id": 1162.0},
        {"game_id": "0022600087", "official_id": None},
        {"game_id": "0022600087", "official_id": 196700065.0},
        {"game_id": "0022600087", "official_id": 1641518.0},
        {"game_id": "0022600087", "official_id": 1162.0},
        {"gameId": 22600122, "officialId": 201639},
        {"gameId": 22600122, "officialId": 1.5},  # quarantined, attributed to nobody
        {"gameId": 22600122, "officialId": 0},
    ]
    build = build_observed_officials(rows)
    assert build.total_events == 8
    assert build.quarantined_events == 1
    first, second = build.per_game
    assert first.official_ids == (1162, 1641518, 196700065)
    assert first.positive_event_count == 4
    assert first.count_status == "three_ids"
    assert second.game_id == "0022600122"
    assert second.official_ids == (201639,)
    assert second.count_status == "other_count"
    assert official_id_anomaly(first.official_ids[-1]) is not None


def test_reconcile_after_game_never_backfills_missing_assignment() -> None:
    cw = crosswalk(NAMES)
    assigned = lookup(crew_records(), cw, TIP - timedelta(minutes=30))
    match = reconcile_after_game(
        assigned, ObservedOfficialSet("0022600001", (1146, 2534, 200833), 40, "three_ids")
    )
    assert match.status == "match"
    mismatch = reconcile_after_game(
        assigned, ObservedOfficialSet("0022600001", (1146, 2534, 2882, 200833), 41, "four_ids")
    )
    assert mismatch.status == "crew_mismatch"
    assert mismatch.only_observed == (2882,)
    missing = lookup([], cw, TIP - timedelta(minutes=30))
    audit = reconcile_after_game(
        missing, ObservedOfficialSet("0022600001", (1146, 2534, 200833), 40, "three_ids")
    )
    assert audit.status == "missing_assignment"
    assert audit.assigned_ids == ()


def test_coverage_by_era_and_lead_clock() -> None:
    cw = crosswalk(NAMES)
    tip26 = datetime(2026, 10, 21, 23, 30, tzinfo=UTC)
    tip25 = datetime(2025, 10, 21, 23, 30, tzinfo=UTC)
    records = [
        record(
            oid,
            game_id="0022500001",
            published_at=tip25 - timedelta(days=2),
            captured_at=tip25 - timedelta(hours=23),
        )
        for oid in (1146, 2534, 200833)
    ] + [
        record(
            oid,
            game_id="0022600001",
            published_at=tip26 - timedelta(days=40),
            captured_at=tip26 - timedelta(days=39),
        )
        for oid in (1146, 2534, 200833)
    ]
    rows = coverage_report(
        records,
        cw,
        [ScheduledGame("0022500001", tip25), ScheduledGame("0022600001", tip26)],
    )
    by_key = {(r.era_season_end_year, r.lead): r for r in rows}
    assert by_key[(2026, timedelta(hours=24))].missing_crew == 1
    assert by_key[(2026, timedelta(hours=1))].assigned == 1
    assert by_key[(2026, timedelta(minutes=30))].assigned == 1
    assert by_key[(2027, timedelta(hours=24))].assigned == 1
    assert all(r.scheduled == 1 for r in rows)


def test_receipt_manifest_is_deterministic_and_assignment_only() -> None:
    records = crew_records()
    first = receipt_manifest(records)
    assert first == receipt_manifest(list(reversed(records)))
    assert first["version"] == "official-assignments-issue-563-v2"
    assert first["records"] == 3
    assert first["games"] == 1
    assert first["by_kind"] == {"assignment": 3}
    assert len(first["records_sha256"]) == 64
    altered = receipt_manifest(records[:2])
    assert altered["records_sha256"] != first["records_sha256"]
    with pytest.raises(TypeError):
        receipt_manifest([ObservedOfficialSet("0022600001", (1146,), 1, "other_count")])  # type: ignore[list-item]


def test_future_conflict_cannot_veto_a_visible_crew() -> None:
    cw = crosswalk(NAMES)
    origin = TIP - timedelta(minutes=30)
    rows = crew_records()
    future = record(2882, captured_at=TIP - timedelta(minutes=10))
    assert lookup(rows + [future], cw, origin) == lookup(rows, cw, origin)
    with pytest.raises(OfficialAssignmentError, match="mixed assignment snapshot"):
        receipt_manifest(rows + [future])


def test_crosswalk_is_immutable_and_binds_its_clock() -> None:
    cw = crosswalk(NAMES)
    with pytest.raises(TypeError):
        cw.identities[1146] = cw.identities[1146]
    with pytest.raises(OfficialAssignmentError, match="digest"):
        replace(cw, available_at=cw.available_at - timedelta(days=1))


def test_sequential_substitutions_apply_cumulatively_including_chains() -> None:
    cw = crosswalk(NAMES + [(9998, "E")])
    base = crew_records(published_at=TIP - timedelta(days=2), captured_at=TIP - timedelta(hours=47))
    sub1 = record(
        2882,
        kind="substitution",
        replaces=2534,
        published_at=TIP - timedelta(days=1),
        captured_at=TIP - timedelta(hours=20),
    )
    chain = record(
        9998,
        kind="substitution",
        replaces=2882,
        revision=2,
        published_at=TIP - timedelta(hours=12),
        captured_at=TIP - timedelta(hours=11),
    )
    after_first = lookup(base + [sub1], cw, TIP - timedelta(hours=19))
    assert after_first.assigned_ids == (1146, 2882, 200833)
    chained = lookup(base + [sub1, chain], cw, TIP - timedelta(minutes=30))
    assert chained.assigned_ids == (1146, 9998, 200833)
    assert [m.official_id for m in chained.substitutions] == [2882, 9998]
    assert chained.status == "assigned"
    # Reinstatement by a later sequential substitution snapshot.
    reinstate = record(
        2534,
        kind="substitution",
        replaces=2882,
        revision=2,
        published_at=TIP - timedelta(hours=12),
        captured_at=TIP - timedelta(hours=11),
    )
    reinstated = lookup(base + [sub1, reinstate], cw, TIP - timedelta(minutes=30))
    assert reinstated.assigned_ids == (1146, 2534, 200833)
    assert [m.official_id for m in reinstated.substitutions] == [2882, 2534]
    # A chain inside one snapshot is simultaneous and ambiguous: rejected.
    intra = [
        record(
            2882,
            kind="substitution",
            replaces=2534,
            published_at=TIP - timedelta(hours=12),
            captured_at=TIP - timedelta(hours=11),
        ),
        record(
            9998,
            kind="substitution",
            replaces=2882,
            published_at=TIP - timedelta(hours=12),
            captured_at=TIP - timedelta(hours=11),
        ),
    ]
    with pytest.raises(OfficialAssignmentError, match="within one snapshot"):
        lookup(base + intra, cw, TIP - timedelta(minutes=30))
    # Repeating an already-applied substitution as a later snapshot cannot join.
    repeat = record(
        2882,
        kind="substitution",
        replaces=2534,
        revision=2,
        published_at=TIP - timedelta(hours=12),
        captured_at=TIP - timedelta(hours=11),
    )
    with pytest.raises(OfficialAssignmentError, match="not in the effective crew"):
        lookup(base + [sub1, repeat], cw, TIP - timedelta(minutes=30))


def test_revision_number_must_not_reverse_publication_order() -> None:
    cw = crosswalk(NAMES)
    rev1 = crew_records(published_at=TIP - timedelta(days=2), captured_at=TIP - timedelta(hours=47))
    reversed_rev2 = [
        record(
            oid,
            revision=2,
            published_at=TIP - timedelta(days=3),
            captured_at=TIP - timedelta(hours=12),
        )
        for oid in (1146, 2534, 200833)
    ]
    with pytest.raises(OfficialAssignmentError, match="reverse publication order"):
        lookup(rev1 + reversed_rev2, cw, TIP - timedelta(minutes=30))
    with pytest.raises(OfficialAssignmentError, match="reverse publication order"):
        receipt_manifest(rev1 + reversed_rev2)


def test_future_revision_reversal_cannot_veto_earlier_asof_prediction() -> None:
    cw = crosswalk(NAMES)
    origin = TIP - timedelta(minutes=30)
    rev1 = crew_records()
    future_reversed = [
        record(
            oid,
            revision=2,
            published_at=TIP - timedelta(days=3),
            captured_at=TIP - timedelta(minutes=10),
        )
        for oid in (1146, 2882, 200833)
    ]
    rows = rev1 + future_reversed
    assert lookup(rows, cw, origin) == lookup(rev1, cw, origin)
    assert asof_manifest(rows, game_id="0022600001", origin=origin) == receipt_manifest(rev1)
    with pytest.raises(OfficialAssignmentError, match="reverse publication order"):
        receipt_manifest(rows)
    with pytest.raises(OfficialAssignmentError, match="reverse publication order"):
        asof_manifest(rows, game_id="0022600001", origin=TIP - timedelta(minutes=5))


def test_observed_handles_numpy_scalars_and_nan_as_null() -> None:
    np = pytest.importorskip("numpy")
    rows = [
        {"game_id": "0022600001", "official_id": np.int64(2534)},
        {"game_id": "0022600001", "official_id": np.float64(200833.0)},
        {"game_id": "0022600001", "official_id": np.float64("nan")},
        {"game_id": "0022600001", "official_id": float("nan")},
        {"game_id": "0022600001", "official_id": np.int64(0)},
        {"game_id": "0022600001", "official_id": np.bool_(True)},
    ]
    build = build_observed_officials(rows)
    assert build.total_events == 6
    assert build.quarantined_events == 1  # only the numpy bool; NaN counts as null
    assert build.per_game[0].official_ids == (2534, 200833)
    assert build.per_game[0].positive_event_count == 2
    assert normalize_official_id(np.int64(2534)) == 2534
    assert normalize_official_id(np.float64(200833.0)) == 200833
    with pytest.raises(OfficialAssignmentError):
        normalize_official_id(np.float64("nan"))
    with pytest.raises(OfficialAssignmentError):
        normalize_official_id(np.bool_(True))
