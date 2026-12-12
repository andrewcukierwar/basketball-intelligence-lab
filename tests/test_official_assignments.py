"""Offline fixtures for #563: pregame assignment lookup and observed-official audit."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from bil.data.official_assignments import (
    AssignmentRecord,
    IdentityCrosswalk,
    ObservedOfficialSet,
    OfficialAssignmentError,
    ScheduledGame,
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
TIP = datetime(2026, 10, 21, 23, 30, tzinfo=UTC)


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
) -> AssignmentRecord:
    return AssignmentRecord(
        game_id=game_id,  # type: ignore[arg-type]
        official_id=official_id,  # type: ignore[arg-type]
        kind=kind,  # type: ignore[arg-type]
        published_at=published_at,
        captured_at=captured_at,
        source="fixture assignment page",
        source_sha256=PROBE_SHA,
        revision=revision,
        role=role,
        replaces_official_id=replaces,  # type: ignore[arg-type]
    )


def crew_records(game_id: str = "0022600001", **kwargs: object) -> list[AssignmentRecord]:
    return [record(oid, game_id=game_id, **kwargs) for oid in (1146, 2534, 200833)]  # type: ignore[arg-type]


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
    crosswalk = build_identity_crosswalk(
        [(1146, " Ref A "), (2534, None), (200833, "Ref C"), (200833, "Ref C"), (999, "One"), (999, "Two")]
    )
    assert crosswalk.resolve(1146).display_name == "Ref A"
    assert crosswalk.resolve(2534).status == "unresolved"
    assert crosswalk.resolve(200833).status == "verified"
    assert crosswalk.resolve(999).display_name is None
    assert crosswalk.resolve(999).status == "conflict"
    assert crosswalk.resolve(424242).status == "unresolved"  # absent means unresolved
    assert crosswalk.conflicts == (999,)


def test_point_in_time_lookup_requires_publish_and_capture() -> None:
    crosswalk = build_identity_crosswalk(
        [(1146, "Ref A"), (2534, "Ref B"), (200833, "Ref C")]
    )
    records = crew_records()
    early = lookup_pregame_crew(records, crosswalk, "0022600001", TIP - timedelta(days=2))
    assert early.status == "missing_crew"
    assert early.crew == ()
    # Published but not yet captured: still missing, and the future crew must not leak.
    published_only = lookup_pregame_crew(
        records, crosswalk, "0022600001", TIP - timedelta(hours=23, minutes=30)
    )
    assert published_only.status == "missing_crew"
    assert "1146" not in repr(published_only)
    ready = lookup_pregame_crew(
        records, crosswalk, "0022600001", TIP - timedelta(minutes=30), scheduled_tip_at=TIP
    )
    assert ready.status == "assigned"
    assert ready.assigned_ids == (1146, 2534, 200833)
    assert [m.display_name for m in ready.crew] == ["Ref A", "Ref B", "Ref C"]


def test_revision_supersedes_only_once_visible() -> None:
    crosswalk = build_identity_crosswalk(
        [(1146, "A"), (2534, "B"), (200833, "C"), (2882, "D")]
    )
    rev1 = crew_records()
    rev2 = [record(1146, revision=2), record(2882, revision=2), record(200833, revision=2)]
    # Rev2 published a day before tip but captured only two hours before tip.
    rev2 = [
        AssignmentRecord(
            **{**r.__dict__, "published_at": TIP - timedelta(days=1), "captured_at": TIP - timedelta(hours=2)}
        )
        for r in rev2
    ]
    between = lookup_pregame_crew(rev1 + rev2, crosswalk, "0022600001", TIP - timedelta(hours=3))
    assert between.assignment_revision == 1
    assert between.assigned_ids == (1146, 2534, 200833)
    later = lookup_pregame_crew(rev1 + rev2, crosswalk, "0022600001", TIP - timedelta(hours=1))
    assert later.assignment_revision == 2
    assert later.assigned_ids == (1146, 2882, 200833)


def test_substitution_replaces_and_alternate_never_joins_crew() -> None:
    crosswalk = build_identity_crosswalk(
        [(1146, "A"), (2534, "B"), (200833, "C"), (2882, "D"), (9999, "Alt")]
    )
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
    before = lookup_pregame_crew(records, crosswalk, "0022600001", TIP - timedelta(hours=6))
    assert before.assigned_ids == (1146, 2534, 200833)
    after = lookup_pregame_crew(records, crosswalk, "0022600001", TIP - timedelta(minutes=30))
    assert after.assigned_ids == (1146, 2882, 200833)
    assert [m.official_id for m in after.substitutions] == [2882]
    assert [m.official_id for m in after.alternates] == [9999]
    assert 9999 not in after.assigned_ids


def test_unresolved_identity_and_incomplete_crew_fail_closed() -> None:
    records = crew_records()
    nobody = IdentityCrosswalk()
    unresolved = lookup_pregame_crew(records, nobody, "0022600001", TIP - timedelta(minutes=30))
    assert unresolved.status == "unresolved_identity"
    assert unresolved.unresolved_ids == (1146, 2534, 200833)
    assert all(m.display_name is None for m in unresolved.crew)
    partial = lookup_pregame_crew(records[:2], IdentityCrosswalk(), "0022600001", TIP - timedelta(minutes=30))
    assert partial.status == "incomplete_crew"
    assert len(partial.crew) == 2


def test_lookup_rejects_observed_sets_and_post_tip_origin() -> None:
    observed = ObservedOfficialSet("0022600001", (1146, 2534, 200833), 51, "three_ids")
    with pytest.raises(TypeError, match="never be presented as a pregame crew"):
        lookup_pregame_crew([observed], IdentityCrosswalk(), "0022600001", TIP - timedelta(hours=1))  # type: ignore[list-item]
    with pytest.raises(OfficialAssignmentError, match="precede scheduled tip"):
        lookup_pregame_crew([], IdentityCrosswalk(), "0022600001", TIP, scheduled_tip_at=TIP)


def test_record_validation_is_strict() -> None:
    with pytest.raises(OfficialAssignmentError, match="published_at must not follow"):
        record(1146, published_at=TIP, captured_at=TIP - timedelta(hours=1))
    with pytest.raises(OfficialAssignmentError, match="timezone-aware"):
        record(1146, published_at=TIP.replace(tzinfo=None))  # type: ignore[arg-type]
    bad = record(1146)
    with pytest.raises(OfficialAssignmentError, match="SHA-256"):
        AssignmentRecord(
            **{**bad.__dict__, "source_sha256": "not-a-digest"}
        )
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
    assert first.count_status == "three_ids"  # count status describes IDs, not crew size truth
    assert second.game_id == "0022600122"
    assert second.official_ids == (201639,)
    assert second.count_status == "other_count"
    assert official_id_anomaly(first.official_ids[-1]) is not None


def test_reconcile_after_game_never_backfills_missing_assignment() -> None:
    crosswalk = build_identity_crosswalk([(1146, "A"), (2534, "B"), (200833, "C"), (2882, "D")])
    assigned = lookup_pregame_crew(crew_records(), crosswalk, "0022600001", TIP - timedelta(minutes=30))
    match = reconcile_after_game(
        assigned, ObservedOfficialSet("0022600001", (1146, 2534, 200833), 40, "three_ids")
    )
    assert match.status == "match"
    mismatch = reconcile_after_game(
        assigned, ObservedOfficialSet("0022600001", (1146, 2534, 2882, 200833), 41, "four_ids")
    )
    assert mismatch.status == "crew_mismatch"
    assert mismatch.only_observed == (2882,)
    missing = lookup_pregame_crew([], crosswalk, "0022600001", TIP - timedelta(minutes=30))
    audit = reconcile_after_game(
        missing, ObservedOfficialSet("0022600001", (1146, 2534, 200833), 40, "three_ids")
    )
    assert audit.status == "missing_assignment"
    assert audit.assigned_ids == ()


def test_coverage_by_era_and_lead_clock() -> None:
    crosswalk = build_identity_crosswalk(
        [(1146, "A"), (2534, "B"), (200833, "C")]
    )
    tip26 = datetime(2026, 10, 21, 23, 30, tzinfo=UTC)
    tip25 = datetime(2025, 10, 21, 23, 30, tzinfo=UTC)
    # 2025-26 crew captured 23h before tip: visible at 24h lead? No (capture after origin).
    # Visible at 1h and 30m leads. 2026-27 crew captured 30 days before tip: always visible.
    records = [
        record(oid, game_id="0022500001", published_at=tip25 - timedelta(days=2), captured_at=tip25 - timedelta(hours=23))
        for oid in (1146, 2534, 200833)
    ] + [
        record(oid, game_id="0022600001", published_at=tip26 - timedelta(days=40), captured_at=tip26 - timedelta(days=39))
        for oid in (1146, 2534, 200833)
    ]
    rows = coverage_report(
        records,
        crosswalk,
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
    assert first["records"] == 3
    assert first["games"] == 1
    assert first["by_kind"] == {"assignment": 3}
    assert len(first["records_sha256"]) == 64
    altered = receipt_manifest(records[:2])
    assert altered["records_sha256"] != first["records_sha256"]
    with pytest.raises(TypeError):
        receipt_manifest([ObservedOfficialSet("0022600001", (1146,), 1, "other_count")])  # type: ignore[list-item]
