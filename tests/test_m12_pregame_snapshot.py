"""#539: T-30 per-game input snapshot (schedule + roster + #55 report), no outcomes/#489."""

from __future__ import annotations

import dataclasses
from datetime import date, datetime, timedelta

import pytest

from bil.data.availability_report import PlayerStatus, Report, TeamSubmission
from bil.data.m12_pregame_snapshot import (
    RosterInput,
    ScheduleRevision,
    build_game_snapshot,
    earliest_complete_roster_snapshot,
    summarize_coverage,
)
from bil.data.pragmatic_roster import ApprovedAlias
from bil.models.availability_minutes import (
    Member,
    ReportParent,
    RosterEvent,
    RosterSnapshot,
)

TIP = datetime.fromisoformat("2026-01-03T19:00:00-05:00")
ORIGIN = TIP - timedelta(minutes=30)
DAY = date(2026, 1, 3)
GAME = "0022500040"
SCHED = "b" * 64
PDF = "f" * 64


def revision(tip=TIP, available=None, sha=SCHED, game_id=GAME):  # type: ignore[no-untyped-def]
    return ScheduleRevision(
        game_id=game_id,
        season=2025,
        matchup="AAA@BBB",
        scheduled_tip=tip,
        available_at=available or (ORIGIN - timedelta(days=1)),
        sha256=sha,
        home_id="h",
        away_id="a",
        home_report_name="Home",
        away_report_name="Away",
    )


def census(effective=None, available=None, sha="a" * 64, complete=frozenset({"h", "a"})):  # type: ignore[no-untyped-def]
    return RosterSnapshot(
        effective_at=effective or (ORIGIN - timedelta(days=3)),
        available_at=available or (ORIGIN - timedelta(days=2)),
        sha256=sha,
        complete_teams=complete,
        members=(
            Member(1, "h", "One, Test"),
            Member(2, "h", "Two, Test"),
            Member(3, "a", "Three, Test"),
            Member(4, "a", "Four, Test"),
        ),
    )


def submission(team, status="reported", players=(), issues=()):  # type: ignore[no-untyped-def]
    return TeamSubmission(DAY, "AAA@BBB", team, status, tuple(players), tuple(issues))


def parent(home=None, report_at=None, pdf=PDF, sched=SCHED, game_id=GAME):  # type: ignore[no-untyped-def]
    at = report_at or (ORIGIN - timedelta(hours=1))
    report = Report(
        pdf_sha256=pdf,
        available_at=at,
        published_at=at,
        submissions=(
            home
            if home is not None
            else submission("Home", players=(PlayerStatus("One, Test", "out", 1, 21.0),)),
            submission("Away", status="no_injuries"),
        ),
    )
    return ReportParent(report, game_id, sched, "c" * 64)


def local(snap):  # type: ignore[no-untyped-def]
    return RosterInput(
        snap, "local_receipt", published_at=snap.effective_at, captured_at=snap.available_at
    )


def proxy():  # type: ignore[no-untyped-def]
    snap = census()
    snap = dataclasses.replace(snap, available_at=snap.effective_at)
    return RosterInput(snap, "publisher_proxy", published_at=snap.effective_at)


def build(revisions=None, snapshots=None, events=(), reports=None, **kw):  # type: ignore[no-untyped-def]
    items = snapshots if snapshots is not None else [census()]
    inputs = [item if isinstance(item, RosterInput) else local(item) for item in items]
    return build_game_snapshot(
        revisions=revisions or [revision()],
        roster_inputs=inputs,
        roster_events=list(events),
        reports=reports if reports is not None else [parent()],
        **kw,
    )


def test_happy_path_origin_weights_and_clocks_logged() -> None:
    snap = build()
    assert snap.origin == ORIGIN
    assert snap.freeze_deadline == TIP - timedelta(minutes=25)
    assert snap.usable
    home, away = snap.teams
    by_id = {m.player_id: m for m in home.members}
    assert by_id[1].status == "out" and by_id[1].weight == 0.0
    assert by_id[2].status == "unlisted" and by_id[2].weight == 1.0
    assert home.report_published_at == ORIGIN - timedelta(hours=1)
    assert home.report_pdf_sha256 == PDF
    assert home.submission_status == "reported"
    assert away.members[0].status == "unlisted"
    assert snap.schedule_audit[0].disposition == "selected"
    assert snap.report_audit[0].disposition == "eligible"
    assert snap.fallback_reasons == ()


def test_stale_report_falls_back_per_team_with_reason() -> None:
    stale_at = ORIGIN - timedelta(hours=25)
    snap = build(reports=[parent(report_at=stale_at)])
    assert not snap.usable
    assert snap.report_audit[0].disposition == "stale_report"
    assert all(t.fallback_reason == "no_eligible_report" for t in snap.teams)
    assert all(m.weight is None for t in snap.teams for m in t.members)


def test_unsubmitted_and_invalid_submissions_are_distinct_fallbacks() -> None:
    home = submission("Home", status="not_submitted")
    snap = build(reports=[parent(home=home)])
    assert snap.teams[0].fallback_reason == "team_not_submitted"
    assert snap.teams[1].usable

    invalid = submission("Home", status="invalid", issues=("unattributed_reason_row",))
    snap2 = build(reports=[parent(home=invalid)])
    assert snap2.teams[0].fallback_reason == "unusable_team_submission"
    assert snap2.teams[0].submission_issues == ("unattributed_reason_row",)
    assert snap2.teams[0].submission_status == "invalid"


def test_moved_tip_uses_witnessed_revision_and_rejects_old_report() -> None:
    rev2 = revision(
        tip=TIP + timedelta(minutes=60),
        available=ORIGIN - timedelta(hours=1),
        sha="d" * 64,
    )
    snap = build(revisions=[revision(), rev2], reports=[parent()])  # report pins rev1
    assert snap.scheduled_tip == TIP + timedelta(minutes=60)
    assert snap.origin == TIP + timedelta(minutes=30)
    assert snap.schedule_sha256 == "d" * 64
    outcomes = {a.sha256: a.disposition for a in snap.schedule_audit}
    assert outcomes[SCHED] == "superseded_visible"
    assert outcomes["d" * 64] == "selected"
    assert snap.report_audit[0].disposition == "schedule_revision_mismatch"
    assert all(t.fallback_reason == "no_eligible_report" for t in snap.teams)


def test_post_origin_postponement_cannot_reopen_frozen_snapshot() -> None:
    delayed = revision(
        tip=TIP + timedelta(hours=2), available=ORIGIN + timedelta(minutes=1), sha="d" * 64
    )
    late = parent(report_at=ORIGIN + timedelta(minutes=5), pdf="e" * 64)
    assert build(revisions=[delayed, revision()], reports=[late, parent()]) == build()


def test_accelerated_tip_with_missed_origin_cannot_use_stale_schedule() -> None:
    earlier = revision(
        tip=TIP - timedelta(hours=1), available=ORIGIN - timedelta(minutes=10), sha="d" * 64
    )
    snap = build(revisions=[revision(), earlier])
    assert not snap.usable and snap.schedule_sha256 is None
    assert snap.scheduled_tip == earlier.scheduled_tip
    assert snap.fallback_reasons == ("schedule_not_available_at_origin",)


def test_late_schedule_still_emits_coverage_row() -> None:
    late = revision(available=TIP - timedelta(minutes=10))
    snap = build(revisions=[late], snapshots=[], reports=[])
    assert snap.schedule_sha256 is None
    assert snap.fallback_reasons == ("schedule_not_available_at_origin",)
    assert all(t.fallback_reason == "schedule_not_available_at_origin" for t in snap.teams)
    summary = summarize_coverage([snap])
    assert summary.expected_games == 1
    assert summary.schedule_available_games == 0
    assert summary.fallback_reasons == {"schedule_not_available_at_origin": 2}


def test_callup_applied_only_when_known_and_effective_by_origin() -> None:
    callup = RosterEvent(
        5, "h", "Five, Test", ORIGIN - timedelta(hours=1), ORIGIN - timedelta(hours=1), "e" * 64
    )
    home = submission(
        "Home",
        players=(
            PlayerStatus("One, Test", "available", 1, 21.0),
            PlayerStatus("Five, Test", "probable", 1, 22.0),
        ),
    )
    snap = build(events=[callup], reports=[parent(home=home)])
    assert snap.applied_movements == 1
    five = {m.player_id: m for m in snap.teams[0].members}[5]
    assert five.status == "probable" and five.weight == 0.85

    late_callup = RosterEvent(
        5, "h", "Five, Test", ORIGIN - timedelta(hours=1), ORIGIN + timedelta(minutes=1), "e" * 64
    )
    plain_home = submission("Home", players=(PlayerStatus("One, Test", "available", 1, 21.0),))
    snap2 = build(events=[late_callup], reports=[parent(home=plain_home)])
    assert snap2.applied_movements == 0
    assert 5 not in {m.player_id for m in snap2.teams[0].members}
    assert snap2.usable


def _alias(approved_at: datetime) -> ApprovedAlias:
    return ApprovedAlias(
        player_id=1,
        team_id="h",
        native_display="Test One",
        report_name="One, Test",
        approved_at=approved_at,
    )


def test_alias_trusted_only_at_or_after_its_approval_time() -> None:
    snap = build(aliases=[_alias(ORIGIN + timedelta(minutes=1))])
    assert snap.teams[0].fallback_reason == "roster_unknown_players"
    assert snap.teams[0].roster_unknown_player_ids == (1,)
    assert snap.teams[0].members[0].status == "unknown"
    assert snap.teams[0].members[0].report_name == ""

    snap2 = build(aliases=[_alias(ORIGIN - timedelta(minutes=1))])
    assert snap2.teams[0].usable
    assert snap2.teams[0].aliases_applied == (1,)
    assert snap2.teams[0].members[0].alias_applied


def test_unmatched_report_player_fallback_or_logged_when_allowed() -> None:
    home = submission(
        "Home",
        players=(
            PlayerStatus("One, Test", "available", 1, 21.0),
            PlayerStatus("Ghost, Test", "out", 1, 22.0),
        ),
    )
    strict = build(reports=[parent(home=home)])
    assert strict.teams[0].fallback_reason == "ambiguous_player_crosswalk"
    assert strict.teams[0].unknown_report_players[0].name == "Ghost, Test"

    allowed = build(reports=[parent(home=home)], allow_unmatched_report_players=True)
    assert allowed.teams[0].usable
    assert allowed.teams[0].unknown_report_players[0].reason == "unmatched_player"


def test_ambiguous_report_tie_fails_closed() -> None:
    tied = parent(pdf="e" * 64)
    snap = build(reports=[parent(), tied])
    assert "ambiguous_report_tie" in snap.fallback_reasons
    assert not snap.usable


def test_no_roster_snapshot_is_team_fallback_not_dropped_game() -> None:
    snap = build(snapshots=[])
    assert all(t.fallback_reason == "no_roster_snapshot_at_origin" for t in snap.teams)
    assert summarize_coverage([snap]).expected_games == 1


def test_later_records_do_not_change_selected_inputs() -> None:
    base = build()
    later_rev = revision(
        tip=TIP + timedelta(minutes=10),
        available=ORIGIN + timedelta(minutes=20),
        sha="d" * 64,
    )
    later_report = parent(report_at=ORIGIN + timedelta(minutes=5), pdf="e" * 64)
    later_event = RosterEvent(
        9, "h", "Late, Test", ORIGIN + timedelta(minutes=5), ORIGIN + timedelta(minutes=5), "e" * 64
    )
    after = build(
        revisions=[revision(), later_rev],
        events=[later_event],
        reports=[parent(), later_report],
    )
    assert after.origin == base.origin
    assert after.scheduled_tip == base.scheduled_tip
    assert after.schedule_sha256 == base.schedule_sha256
    assert [[(m.player_id, m.status, m.weight) for m in t.members] for t in after.teams] == [
        [(m.player_id, m.status, m.weight) for m in t.members] for t in base.teams
    ]
    assert after.usable == base.usable


def test_snapshot_type_carries_no_outcome_starter_or_market_fields() -> None:
    forbidden = ("starter", "score", "outcome", "margin", "market", "closing", "lineup")
    for cls in (ScheduleRevision,):
        names = [f.name for f in dataclasses.fields(cls)]
        assert not any(token in name for name in names for token in forbidden)
    import bil.data.m12_pregame_snapshot as module

    for obj_name in dir(module):
        obj = getattr(module, obj_name)
        if dataclasses.is_dataclass(obj):
            names = [f.name for f in dataclasses.fields(obj)]
            assert not any(token in name for name in names for token in forbidden), obj_name


def test_earliest_complete_snapshot_selected_by_timestamp_only() -> None:
    base = ORIGIN - timedelta(days=5)
    incomplete = census(
        effective=base, available=base + timedelta(hours=1), sha="a" * 64, complete=frozenset({"h"})
    )
    complete = census(effective=base, available=base + timedelta(hours=2), sha="b" * 64)
    later = census(effective=base, available=base + timedelta(hours=3), sha="c" * 64)
    picked = earliest_complete_roster_snapshot(
        [later, incomplete, complete], after=base, required_teams=frozenset({"h", "a"})
    )
    assert picked is not None and picked.snapshot.sha256 == "b" * 64
    assert (
        earliest_complete_roster_snapshot(
            [incomplete], after=base, required_teams=frozenset({"h", "a"})
        )
        is None
    )


def test_coverage_counts_both_teams_usable_rate() -> None:
    good = build()
    bad_home = submission("Home", status="not_submitted")
    bad = build(
        revisions=[revision(game_id="0022500041")],
        reports=[parent(home=bad_home, game_id="0022500041")],
    )
    summary = summarize_coverage([good, bad])
    assert summary.expected_games == 2
    assert summary.both_teams_usable_games == 1
    assert summary.usable_team_games == 3
    assert summary.fallback_reasons == {"team_not_submitted": 1}


def test_publisher_proxy_roster_rejected_strict_and_labelled_retrospective() -> None:
    strict = build(snapshots=[proxy()])
    assert strict.evidence_tier == "strict"
    assert not strict.usable and not strict.strict_usable and not strict.scenario_usable
    assert all(t.fallback_reason == "roster_unwitnessed_publisher_proxy" for t in strict.teams)

    scenario = build(snapshots=[proxy()], allow_publisher_proxy_roster=True)
    assert scenario.evidence_tier == "retrospective_scenario"
    assert scenario.roster_evidence_basis == "publisher_proxy"
    assert scenario.roster_published_at is not None and scenario.roster_captured_at is None
    assert not scenario.usable and not scenario.strict_usable
    assert scenario.scenario_usable
    assert all(not t.usable and t.scenario_usable and not t.strict_usable for t in scenario.teams)


def test_bare_snapshot_is_unwitnessed_in_strict_default() -> None:
    snap = build_game_snapshot(
        revisions=[revision()],
        roster_inputs=[census()],
        roster_events=[],
        reports=[parent()],
    )
    assert not snap.usable
    assert all(t.fallback_reason == "roster_unwitnessed_publisher_proxy" for t in snap.teams)


def test_roster_input_requires_matching_published_and_captured_clocks() -> None:
    snap = census()
    with pytest.raises(ValueError, match="published and captured"):
        RosterInput(snap, "local_receipt", published_at=snap.effective_at)
    with pytest.raises(ValueError, match="captured_at must equal"):
        RosterInput(
            snap,
            "local_receipt",
            published_at=snap.effective_at,
            captured_at=snap.available_at - timedelta(minutes=1),
        )
    with pytest.raises(ValueError, match="cannot claim a local capture"):
        RosterInput(
            snap,
            "publisher_proxy",
            published_at=snap.available_at,
            captured_at=snap.available_at,
        )
    with pytest.raises(ValueError, match="must be the published clock"):
        RosterInput(snap, "publisher_proxy", published_at=snap.effective_at)


def test_local_receipt_snapshot_is_strict_usable() -> None:
    snap = build()
    assert snap.evidence_tier == "strict"
    assert snap.strict_usable and snap.usable
    assert snap.roster_evidence_basis == "local_receipt"
    assert snap.roster_published_at == ORIGIN - timedelta(days=3)
    assert snap.roster_captured_at == ORIGIN - timedelta(days=2)
    assert all(t.strict_usable for t in snap.teams)


def test_coverage_separates_strict_and_scenario_denominators() -> None:
    strict_game = build()
    scenario_game = build(
        revisions=[revision(game_id="0022500041")],
        snapshots=[proxy()],
        reports=[parent(game_id="0022500041")],
        allow_publisher_proxy_roster=True,
    )
    summary = summarize_coverage([strict_game, scenario_game])
    assert summary.expected_games == 2
    assert summary.strict_both_teams_usable_games == 1
    assert summary.both_teams_usable_games == 1
    assert summary.scenario_both_teams_usable_games == 1
    assert summary.retrospective_scenario_games == 1
    assert summary.strict_games == 1
    assert summary.usable_team_games == 2
    assert summary.scenario_usable_team_games == 2


def test_earliest_complete_can_require_local_receipt() -> None:
    base = ORIGIN - timedelta(days=5)
    proxy_snap = dataclasses.replace(
        census(effective=base, available=base + timedelta(hours=1), sha="a" * 64),
        available_at=base + timedelta(hours=1),
    )
    proxy_input = RosterInput(proxy_snap, "publisher_proxy", published_at=base + timedelta(hours=1))
    local_snap = census(effective=base, available=base + timedelta(hours=2), sha="b" * 64)
    picked = earliest_complete_roster_snapshot(
        [proxy_input, local(local_snap)],
        after=base,
        required_teams=frozenset({"h", "a"}),
        require_local_receipt=True,
    )
    assert picked is not None and picked.snapshot.sha256 == "b" * 64
    assert picked.evidence_basis == "local_receipt"


def test_report_spelling_variant_resolves_within_team() -> None:
    snap_in = census()
    home = submission("Home", players=(PlayerStatus("One,  Test", "out", 1, 21.0),))
    snap = build(snapshots=[snap_in], reports=[parent(home=home)])
    # Frozen key only folds spacing around hyphens/accents, never reorder/drop
    # components; double-space is folded by the name normalizer in the key.
    assert snap.teams[0].members[0].status == "out"


def test_identical_schedule_receipt_is_idempotent():
    assert build(revisions=[revision(), revision()]) == build()
