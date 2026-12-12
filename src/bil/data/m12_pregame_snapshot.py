"""Reusable T-30 per-game input snapshot for BIL v1 (#539, M12.1.2).

This module joins the witnessed schedule revision, the as-of roster (snapshot
plus timestamped movements, including trades and call-ups) and the #55 injury
report into one immutable per-game snapshot at the registered pregame origin
``origin = scheduled_tip - 30 minutes`` (freeze deadline ``tip - 25``), per
``docs/research/m12-contract.md``. It is an input snapshot only: it fits no
minutes, reads no outcomes, ratings, market quotes or later starter news, and
never reconstructs eligibility from a final box. Later starter information
belongs to the separate #489 snapshot at its own registered origin and has no
field here.

Eligibility mirrors the frozen #170 paths in
``bil.models.availability_minutes`` (report publication/receipt < 24h and
``<= origin``, exact schedule-revision pin, latest publication wins, ties
fail closed; team submission usable only when ``reported``/``no_injuries``
with no issues; report spelling matched only within the reported team with
the frozen ``_report_player_key`` normalization; ambiguous, stale, missing
or unsubmitted evidence falls back for that team) and the ADR-0051 pragmatic
roster path in ``bil.data.pragmatic_roster`` (movements applied only when
known and effective by origin; unmatched movements logged, never silently
dropped). A roster snapshot is usable strictly only with a witnessed local
receipt basis (``RosterInput`` with published *and* captured clocks, captured
== the snapshot's available clock); a publisher-clock proxy or a bare
``RosterSnapshot`` is unwitnessed and is rejected by default. Passing
``allow_publisher_proxy_roster=True`` runs an explicitly labelled
``retrospective_scenario`` that never counts as strict usable. An ADR-0051
alias spelling is trusted only when its approval time
is at or before the origin; before that the player is recorded unknown and
the team falls back. ``weight`` is the fixed #170 status mapping, exposed for
reuse; unlisted players in a verified complete submission are recorded
``unlisted`` with weight 1.0, never as a printed status.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal
from zoneinfo import ZoneInfo

from bil.data.pragmatic_roster import (
    APPROVED_ALIASES_ADR51,
    ApprovedAlias,
    pragmatic_roster_at,
)
from bil.models.availability_minutes import (
    WEIGHTS,
    Member,
    ReportParent,
    RosterEvent,
    RosterSnapshot,
    _name,
    _report_player_key,
)

VERSION = "m12-pregame-input-snapshot-v1"
ORIGIN_LEAD = timedelta(minutes=30)
FREEZE_LEAD = timedelta(minutes=25)
REPORT_MAX_AGE = timedelta(hours=24)
_DIGEST = re.compile(r"[0-9a-f]{64}")


def _clock(value: datetime) -> datetime:
    if value.utcoffset() is None:
        raise ValueError("snapshot clocks must include a timezone")
    return value


def _pin(value: str) -> str:
    if not _DIGEST.fullmatch(value):
        raise ValueError("snapshot source must have a SHA-256 pin")
    return value


@dataclass(frozen=True)
class ScheduleRevision:
    """One witnessed schedule version for a game (available_at <= its own origin to be usable)."""

    game_id: str
    season: int
    matchup: str
    scheduled_tip: datetime
    available_at: datetime
    sha256: str
    home_id: str
    away_id: str
    home_report_name: str
    away_report_name: str


@dataclass(frozen=True)
class RosterInput:
    """A roster snapshot with its evidence basis.

    ``local_receipt`` requires both clocks: ``published_at`` (when the
    publisher posted the bytes) and ``captured_at`` (when this project
    locally received them, equal to ``snapshot.available_at``).
    ``publisher_proxy`` has only the publisher clock (``captured_at`` must be
    ``None`` and equal to the snapshot's available bound) and is unwitnessed.
    ``unwitnessed`` is assigned by the builder to a bare ``RosterSnapshot``.
    """

    snapshot: RosterSnapshot
    evidence_basis: Literal["local_receipt", "publisher_proxy", "unwitnessed"]
    published_at: datetime | None = None
    captured_at: datetime | None = None

    def __post_init__(self) -> None:
        effective = _clock(self.snapshot.effective_at)
        available = _clock(self.snapshot.available_at)
        for clock in (self.published_at, self.captured_at):
            if clock is not None:
                _clock(clock)
        if self.evidence_basis == "local_receipt":
            if self.published_at is None or self.captured_at is None:
                raise ValueError("local receipt roster requires published and captured clocks")
            if self.published_at > self.captured_at:
                raise ValueError("roster published_at cannot follow its local capture")
            if self.captured_at != available:
                raise ValueError("roster captured_at must equal the snapshot available clock")
            if effective > self.captured_at:
                raise ValueError("roster effective clock cannot follow its local capture")
        elif self.evidence_basis == "publisher_proxy":
            if self.published_at is None:
                raise ValueError("publisher proxy roster requires a published clock")
            if self.captured_at is not None:
                raise ValueError("publisher proxy roster cannot claim a local capture clock")
            if available != self.published_at:
                raise ValueError("publisher proxy available clock must be the published clock")
            if effective > self.published_at:
                raise ValueError("roster effective clock cannot follow its publication")
        elif self.published_at is not None or self.captured_at is not None:
            raise ValueError("unwitnessed roster cannot claim published or captured clocks")


def _as_roster_input(item: RosterInput | RosterSnapshot) -> RosterInput:
    if isinstance(item, RosterInput):
        return item
    return RosterInput(item, "unwitnessed")


@dataclass(frozen=True)
class ScheduleAudit:
    sha256: str
    available_at: datetime
    scheduled_tip: datetime
    disposition: str


@dataclass(frozen=True)
class ReportAudit:
    pdf_sha256: str
    published_at: datetime
    available_at: datetime
    disposition: str


@dataclass(frozen=True)
class UnmatchedMovement:
    player_id: int
    effective_at: datetime
    reason: str
    candidate_count: int | None = None


@dataclass(frozen=True)
class PlayerSnapshot:
    player_id: int
    team_id: str
    report_name: str
    status: str
    weight: float | None
    report_reason: str = ""
    alias_applied: bool = False


@dataclass(frozen=True)
class UnknownReportPlayer:
    name: str
    status: str
    reason: str


@dataclass(frozen=True)
class TeamInputSnapshot:
    team_id: str
    report_name: str
    roster_status: str
    fallback_reason: str | None
    usable: bool
    members: tuple[PlayerSnapshot, ...]
    unknown_report_players: tuple[UnknownReportPlayer, ...]
    roster_unknown_player_ids: tuple[int, ...]
    submission_status: str | None
    submission_issues: tuple[str, ...]
    report_published_at: datetime | None
    report_available_at: datetime | None
    report_pdf_sha256: str | None
    report_crosswalk_sha256: str | None
    aliases_applied: tuple[int, ...]
    strict_usable: bool = False
    scenario_usable: bool = False


@dataclass(frozen=True)
class GameInputSnapshot:
    version: str
    game_id: str
    season: int | None
    origin: datetime | None
    freeze_deadline: datetime | None
    scheduled_tip: datetime | None
    schedule_sha256: str | None
    schedule_available_at: datetime | None
    schedule_audit: tuple[ScheduleAudit, ...]
    report_audit: tuple[ReportAudit, ...]
    roster_sha256s: tuple[str, ...]
    roster_effective_at: datetime | None
    roster_available_at: datetime | None
    roster_unknown_player_ids: tuple[int, ...]
    applied_movements: int
    unmatched_movements: tuple[UnmatchedMovement, ...]
    teams: tuple[TeamInputSnapshot, ...]
    usable: bool
    fallback_reasons: tuple[str, ...]
    evidence_tier: str = "strict"
    strict_usable: bool = False
    scenario_usable: bool = False
    roster_evidence_basis: str | None = None
    roster_published_at: datetime | None = None
    roster_captured_at: datetime | None = None


def _select_schedule(
    revisions: Sequence[ScheduleRevision],
) -> tuple[ScheduleRevision | None, tuple[ScheduleAudit, ...], tuple[str, ...]]:
    reasons: list[str] = []
    # Walk the schedule as the operator would see it. Each timely revision
    # moves the next deadline. A postponement first published after an
    # origin cannot reopen that origin, even when it proposes a later tip.
    selected: ScheduleRevision | None = None
    seen: list[ScheduleRevision] = []
    for rev in sorted(revisions, key=lambda r: (_clock(r.available_at), r.sha256)):
        if selected is not None and rev.available_at > selected.scheduled_tip - ORIGIN_LEAD:
            break
        _clock(rev.scheduled_tip)
        _pin(rev.sha256)
        if rev == selected:
            continue
        seen.append(rev)
        if selected is not None and rev.available_at == selected.available_at:
            reasons.append("ambiguous_schedule_revision")
            selected = None
            break
        if rev.available_at > rev.scheduled_tip - ORIGIN_LEAD:
            reasons.append("schedule_not_available_at_origin")
            selected = None
            break
        selected = rev
    audit = [
        ScheduleAudit(
            rev.sha256,
            rev.available_at,
            rev.scheduled_tip,
            "selected"
            if rev is selected
            else (reasons[0] if reasons and rev is seen[-1] else "superseded_visible"),
        )
        for rev in seen
    ]
    return selected, tuple(audit), tuple(reasons)


def _select_roster_snapshot(
    inputs: Sequence[RosterInput], origin: datetime, *, allow_publisher_proxy: bool
) -> tuple[RosterInput | None, str | None]:
    eligible = [
        item
        for item in inputs
        if _clock(item.snapshot.effective_at) <= origin
        and _clock(item.snapshot.available_at) <= origin
    ]
    if not eligible:
        return None, "no_roster_snapshot_at_origin"
    if not allow_publisher_proxy:
        eligible = [item for item in eligible if item.evidence_basis == "local_receipt"]
        if not eligible:
            return None, "roster_unwitnessed_publisher_proxy"
    newest = max(item.snapshot.available_at for item in eligible)
    tied = [item for item in eligible if item.snapshot.available_at == newest]
    if len({item.snapshot.sha256 for item in tied}) != 1:
        return None, "ambiguous_roster_snapshot_tie"
    return sorted(tied, key=lambda item: item.snapshot.sha256)[0], None


def _report_outcome(parent: ReportParent, selected: ScheduleRevision, origin: datetime) -> str:
    if parent.schedule_sha256 != selected.sha256:
        return "schedule_revision_mismatch"
    if parent.report.published_at <= origin - REPORT_MAX_AGE:
        return "stale_report"
    if parent.report.published_at > origin:
        return "published_after_origin"
    if parent.report.available_at > origin:
        return "received_after_origin"
    if parent.report.published_at > parent.report.available_at:
        return "publication_after_receipt"
    return "eligible"


def _select_report(
    parents: Sequence[ReportParent],
    selected: ScheduleRevision,
    origin: datetime,
) -> tuple[ReportParent | None, tuple[ReportAudit, ...], str | None]:
    audit: list[ReportAudit] = []
    eligible: list[ReportParent] = []
    for parent in parents:
        if parent.game_id != selected.game_id or parent.report.available_at > origin:
            continue
        outcome = _report_outcome(parent, selected, origin)
        audit.append(
            ReportAudit(
                parent.report.pdf_sha256,
                parent.report.published_at,
                parent.report.available_at,
                outcome,
            )
        )
        if outcome == "eligible":
            eligible.append(parent)
    fallback: str | None = None
    chosen: ReportParent | None = None
    if eligible:

        def _key(p: ReportParent) -> tuple[datetime, datetime]:
            return (p.report.published_at, p.report.available_at)

        newest = max(eligible, key=_key)
        tied = {
            (p.report.pdf_sha256, p.crosswalk_sha256) for p in eligible if _key(p) == _key(newest)
        }
        if len(tied) == 1:
            chosen = newest
        else:
            fallback = "ambiguous_report_tie"
    elif audit:
        fallback = "no_eligible_report"
    else:
        fallback = "missing_report"
    return chosen, tuple(audit), fallback


def build_game_snapshot(
    *,
    revisions: Sequence[ScheduleRevision],
    roster_inputs: Sequence[RosterInput | RosterSnapshot],
    roster_events: Sequence[RosterEvent],
    reports: Sequence[ReportParent],
    aliases: Sequence[ApprovedAlias] = APPROVED_ALIASES_ADR51,
    unknown_players_by_snapshot: Mapping[str, Sequence[int]] | None = None,
    allow_unmatched_report_players: bool = False,
    allow_publisher_proxy_roster: bool = False,
) -> GameInputSnapshot:
    """Resolve one game's schedule, roster and report inputs at its T-30 origin.

    Every expected game yields a snapshot row; ineligible inputs fall back per
    team with a named reason instead of dropping the game from coverage.
    By default only ``local_receipt`` rosters are accepted (strict); with
    ``allow_publisher_proxy_roster=True`` a publisher-proxy roster may be
    used only as a labelled ``retrospective_scenario`` (``usable`` and
    ``strict_usable`` stay False, ``scenario_usable`` reports the scenario).
    """
    if not revisions:
        raise ValueError("snapshot needs at least one schedule revision")
    game_ids = {r.game_id for r in revisions}
    if len(game_ids) != 1:
        raise ValueError("schedule revisions must belong to one game")
    game_id = revisions[0].game_id
    selected, schedule_audit, schedule_reasons = _select_schedule(revisions)
    alias_by_key = {(a.player_id, a.team_id): a for a in aliases}
    unknown_by_sha = unknown_players_by_snapshot or {}

    if selected is None:
        last = schedule_audit[-1]
        rejected = next(
            r for r in revisions if r.sha256 == last.sha256 and r.available_at == last.available_at
        )
        audit_tip = last.scheduled_tip
        teams = tuple(
            TeamInputSnapshot(
                team_id=team_id,
                report_name=report_name,
                roster_status="unavailable",
                fallback_reason=schedule_reasons[0],
                usable=False,
                members=(),
                unknown_report_players=(),
                roster_unknown_player_ids=(),
                submission_status=None,
                submission_issues=(),
                report_published_at=None,
                report_available_at=None,
                report_pdf_sha256=None,
                report_crosswalk_sha256=None,
                aliases_applied=(),
            )
            for team_id, report_name in (
                (rejected.home_id, rejected.home_report_name),
                (rejected.away_id, rejected.away_report_name),
            )
        )
        return GameInputSnapshot(
            version=VERSION,
            game_id=game_id,
            season=rejected.season,
            origin=audit_tip - ORIGIN_LEAD,
            freeze_deadline=audit_tip - FREEZE_LEAD,
            scheduled_tip=audit_tip,
            schedule_sha256=None,
            schedule_available_at=None,
            schedule_audit=schedule_audit,
            report_audit=(),
            roster_sha256s=(),
            roster_effective_at=None,
            roster_available_at=None,
            roster_unknown_player_ids=(),
            applied_movements=0,
            unmatched_movements=(),
            teams=teams,
            usable=False,
            fallback_reasons=schedule_reasons,
        )

    if not selected.home_id or not selected.away_id or selected.home_id == selected.away_id:
        raise ValueError("schedule revision needs two distinct teams")
    if len({_name(selected.home_report_name), _name(selected.away_report_name)} - {""}) != 2:
        raise ValueError("schedule revision needs two distinct report teams")

    tip = selected.scheduled_tip
    origin = tip - ORIGIN_LEAD
    day = tip.astimezone(ZoneInfo("America/New_York")).date()
    report_parent, report_audit, report_fallback = _select_report(reports, selected, origin)

    selected_input, roster_reject = _select_roster_snapshot(
        [_as_roster_input(item) for item in roster_inputs],
        origin,
        allow_publisher_proxy=allow_publisher_proxy_roster,
    )
    snapshot = selected_input.snapshot if selected_input is not None else None
    evidence_tier = (
        "strict"
        if selected_input is None or selected_input.evidence_basis == "local_receipt"
        else "retrospective_scenario"
    )
    roster_members: dict[int, Member] = {}
    complete_teams: frozenset[str] = frozenset()
    roster_sha256s: tuple[str, ...] = ()
    applied = 0
    unmatched_movements: tuple[UnmatchedMovement, ...] = ()
    roster_unknown_ids: tuple[int, ...] = ()
    if snapshot is not None:
        try:
            resolved = pragmatic_roster_at(snapshot, roster_events, origin)
        except ValueError:
            snapshot, roster_reject = None, "roster_resolution_failed"
        else:
            roster_members = dict(resolved.roster.members)
            complete_teams = resolved.roster.teams
            roster_sha256s = resolved.roster.source_sha256
            applied = resolved.applied_movements
            unmatched_movements = tuple(
                UnmatchedMovement(
                    player_id=int(item["player_id"]),
                    effective_at=datetime.fromisoformat(str(item["effective_at"])),
                    reason=str(item["reason"]),
                    candidate_count=int(item["candidate_count"])
                    if item.get("candidate_count") is not None
                    else None,
                )
                for item in resolved.unmatched_movements
            )
            known_unknown = set(unknown_by_sha.get(snapshot.sha256, ()))
            known_unknown.update(m.player_id for m in unmatched_movements)
            roster_unknown_ids = tuple(sorted(known_unknown))

    game_reasons: list[str] = list(schedule_reasons)
    if roster_reject is not None:
        game_reasons.append(roster_reject)
    if report_fallback is not None:
        game_reasons.append(report_fallback)

    teams_out: list[TeamInputSnapshot] = []
    for team_id, report_name in (
        (selected.home_id, selected.home_report_name),
        (selected.away_id, selected.away_report_name),
    ):
        submission = None
        submission_status: str | None = None
        submission_issues: tuple[str, ...] = ()
        if report_parent is not None:
            matches = [
                item
                for item in report_parent.report.submissions
                if item.game_date == day
                and item.matchup == selected.matchup
                and _name(item.team) == _name(report_name)
            ]
            if len(matches) == 1:
                submission = matches[0]
                submission_status = submission.status
                submission_issues = submission.issues

        members = sorted(
            (m for m in roster_members.values() if m.team_id == team_id),
            key=lambda m: m.player_id,
        )
        alias_gated: set[int] = set()
        aliases_applied: list[int] = []
        for member in members:
            alias = alias_by_key.get((member.player_id, member.team_id))
            if alias is not None:
                if _clock(alias.approved_at) <= origin:
                    aliases_applied.append(member.player_id)
                else:
                    alias_gated.add(member.player_id)
        team_roster_unknown = tuple(
            sorted(
                alias_gated | {m.player_id for m in members if m.player_id in roster_unknown_ids}
            )
        )

        fallback_reason: str | None = None
        roster_status = "complete"
        if snapshot is None:
            roster_status, fallback_reason = "unavailable", roster_reject or "no_roster_snapshot"
        elif team_id not in complete_teams:
            roster_status, fallback_reason = "incomplete_team", "roster_incomplete_team"
        elif team_roster_unknown:
            roster_status = "complete_with_unknown_players"
            fallback_reason = "roster_unknown_players"

        unknown_rows: list[UnknownReportPlayer] = []
        resolved_status: dict[int, tuple[str, float, str]] = {}
        if fallback_reason is None:
            if report_parent is None:
                fallback_reason = report_fallback or "missing_report"
            elif submission is None:
                fallback_reason = "missing_team_submission"
            elif submission.status == "not_submitted":
                fallback_reason = "team_not_submitted"
            elif submission.status not in ("reported", "no_injuries") or submission.issues:
                fallback_reason = "unusable_team_submission"
            else:
                by_key: dict[str, list[int]] = {}
                for member in members:
                    if member.player_id in alias_gated:
                        continue
                    by_key.setdefault(_report_player_key(member.report_name), []).append(
                        member.player_id
                    )
                for entry in submission.players:
                    matches_for = by_key.get(_report_player_key(entry.name), [])
                    if entry.status not in WEIGHTS:
                        fallback_reason = "ambiguous_player_crosswalk"
                        unknown_rows.append(
                            UnknownReportPlayer(entry.name, entry.status, "unrecognized_status")
                        )
                        break
                    if len(matches_for) > 1 or (
                        len(matches_for) == 1 and matches_for[0] in resolved_status
                    ):
                        fallback_reason = "ambiguous_player_crosswalk"
                        unknown_rows.append(
                            UnknownReportPlayer(entry.name, entry.status, "ambiguous_match")
                        )
                        break
                    if not matches_for:
                        if not allow_unmatched_report_players:
                            fallback_reason = "ambiguous_player_crosswalk"
                            unknown_rows.append(
                                UnknownReportPlayer(entry.name, entry.status, "unmatched_player")
                            )
                            break
                        unknown_rows.append(
                            UnknownReportPlayer(entry.name, entry.status, "unmatched_player")
                        )
                        continue
                    resolved_status[matches_for[0]] = (
                        entry.status,
                        WEIGHTS[entry.status],
                        entry.reason,
                    )
                if fallback_reason is not None:
                    if fallback_reason == "ambiguous_player_crosswalk" and not unknown_rows:
                        unknown_rows.append(
                            UnknownReportPlayer("", "", "ambiguous_player_crosswalk")
                        )
                    resolved_status = {}

        player_rows: list[PlayerSnapshot] = []
        for member in members:
            listed = resolved_status.get(member.player_id)
            if fallback_reason is not None or member.player_id in alias_gated:
                player_rows.append(
                    PlayerSnapshot(
                        member.player_id,
                        member.team_id,
                        "" if member.player_id in alias_gated else member.report_name,
                        "unknown",
                        None,
                        "",
                        member.player_id in aliases_applied,
                    )
                )
            elif listed is not None:
                status, weight, reason = listed
                player_rows.append(
                    PlayerSnapshot(
                        member.player_id,
                        member.team_id,
                        member.report_name,
                        status,
                        weight,
                        reason,
                        member.player_id in aliases_applied,
                    )
                )
            else:
                player_rows.append(
                    PlayerSnapshot(
                        member.player_id,
                        member.team_id,
                        member.report_name,
                        "unlisted",
                        WEIGHTS["available"],
                        "",
                        member.player_id in aliases_applied,
                    )
                )
        if fallback_reason is not None and fallback_reason not in game_reasons:
            game_reasons.append(fallback_reason)
        teams_out.append(
            TeamInputSnapshot(
                team_id=team_id,
                report_name=report_name,
                roster_status=roster_status,
                fallback_reason=fallback_reason,
                usable=fallback_reason is None and evidence_tier == "strict",
                members=tuple(player_rows),
                unknown_report_players=tuple(unknown_rows),
                roster_unknown_player_ids=team_roster_unknown,
                submission_status=submission_status,
                submission_issues=submission_issues,
                report_published_at=report_parent.report.published_at
                if report_parent is not None
                else None,
                report_available_at=report_parent.report.available_at
                if report_parent is not None
                else None,
                report_pdf_sha256=report_parent.report.pdf_sha256
                if report_parent is not None
                else None,
                report_crosswalk_sha256=report_parent.crosswalk_sha256
                if report_parent is not None
                else None,
                aliases_applied=tuple(sorted(aliases_applied)),
                strict_usable=fallback_reason is None and evidence_tier == "strict",
                scenario_usable=fallback_reason is None,
            )
        )

    return GameInputSnapshot(
        version=VERSION,
        game_id=game_id,
        season=selected.season,
        origin=origin,
        freeze_deadline=tip - FREEZE_LEAD,
        scheduled_tip=tip,
        schedule_sha256=selected.sha256,
        schedule_available_at=selected.available_at,
        schedule_audit=schedule_audit,
        report_audit=report_audit,
        roster_sha256s=roster_sha256s,
        roster_effective_at=snapshot.effective_at if snapshot is not None else None,
        roster_available_at=snapshot.available_at if snapshot is not None else None,
        roster_unknown_player_ids=roster_unknown_ids,
        applied_movements=applied,
        unmatched_movements=unmatched_movements,
        teams=tuple(teams_out),
        usable=all(t.strict_usable for t in teams_out),
        fallback_reasons=tuple(dict.fromkeys(game_reasons)),
        evidence_tier=evidence_tier,
        strict_usable=all(t.strict_usable for t in teams_out),
        scenario_usable=all(t.scenario_usable for t in teams_out),
        roster_evidence_basis=selected_input.evidence_basis if selected_input else None,
        roster_published_at=selected_input.published_at if selected_input else None,
        roster_captured_at=selected_input.captured_at if selected_input else None,
    )


@dataclass(frozen=True)
class CoverageSummary:
    expected_games: int
    schedule_available_games: int
    both_teams_usable_games: int
    team_games: int
    usable_team_games: int
    fallback_reasons: dict[str, int]
    game_reasons: dict[str, int]
    strict_both_teams_usable_games: int = 0
    scenario_both_teams_usable_games: int = 0
    strict_usable_team_games: int = 0
    scenario_usable_team_games: int = 0
    retrospective_scenario_games: int = 0
    strict_games: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "expected_games": self.expected_games,
            "schedule_available_games": self.schedule_available_games,
            "both_teams_usable_games": self.both_teams_usable_games,
            "strict_both_teams_usable_games": self.strict_both_teams_usable_games,
            "scenario_both_teams_usable_games": self.scenario_both_teams_usable_games,
            "team_games": self.team_games,
            "usable_team_games": self.usable_team_games,
            "strict_usable_team_games": self.strict_usable_team_games,
            "scenario_usable_team_games": self.scenario_usable_team_games,
            "retrospective_scenario_games": self.retrospective_scenario_games,
            "strict_games": self.strict_games,
            "fallback_reasons": dict(sorted(self.fallback_reasons.items())),
            "game_reasons": dict(sorted(self.game_reasons.items())),
        }


def summarize_coverage(snapshots: Sequence[GameInputSnapshot]) -> CoverageSummary:
    """Coverage over the complete expected schedule, with a reason per fallback.

    ``both_teams_usable_games``/``usable_team_games`` are strict counts only;
    retrospective-scenario games are reported separately and never added.
    """
    team_reasons: Counter[str] = Counter()
    game_reasons: Counter[str] = Counter()
    for snap in snapshots:
        for reason in snap.fallback_reasons:
            game_reasons[reason] += 1
        for team in snap.teams:
            if team.fallback_reason is not None:
                team_reasons[team.fallback_reason] += 1
    strict_both = sum(1 for s in snapshots if s.strict_usable)
    return CoverageSummary(
        expected_games=len(snapshots),
        schedule_available_games=sum(1 for s in snapshots if s.schedule_sha256 is not None),
        both_teams_usable_games=strict_both,
        team_games=sum(len(s.teams) for s in snapshots),
        usable_team_games=sum(1 for s in snapshots for t in s.teams if t.strict_usable),
        fallback_reasons=dict(team_reasons),
        game_reasons=dict(game_reasons),
        strict_both_teams_usable_games=strict_both,
        scenario_both_teams_usable_games=sum(
            1
            for s in snapshots
            if s.evidence_tier == "retrospective_scenario" and s.scenario_usable
        ),
        strict_usable_team_games=sum(1 for s in snapshots for t in s.teams if t.strict_usable),
        scenario_usable_team_games=sum(
            1
            for s in snapshots
            if s.evidence_tier == "retrospective_scenario"
            for t in s.teams
            if t.scenario_usable
        ),
        retrospective_scenario_games=sum(
            1 for s in snapshots if s.evidence_tier == "retrospective_scenario"
        ),
        strict_games=sum(1 for s in snapshots if s.evidence_tier == "strict"),
    )


def earliest_complete_roster_snapshot(
    inputs: Sequence[RosterInput | RosterSnapshot],
    *,
    after: datetime,
    required_teams: frozenset[str] | None = None,
    require_local_receipt: bool = False,
) -> RosterInput | None:
    """Earliest complete roster capture strictly after ``after``, by timestamp only.

    Selection uses receipt timestamps and declared team completeness only;
    outcomes are not an input, so a validation capture cannot be chosen by
    result. Ties break on the snapshot digest for determinism. With
    ``require_local_receipt`` only witnessed local receipts qualify.
    """
    cutoff = _clock(after)
    wrapped = [_as_roster_input(item) for item in inputs]
    eligible = [
        item
        for item in wrapped
        if _clock(item.snapshot.available_at) > cutoff
        and _clock(item.snapshot.effective_at) <= _clock(item.snapshot.available_at)
        and (required_teams is None or required_teams <= item.snapshot.complete_teams)
        and (not require_local_receipt or item.evidence_basis == "local_receipt")
    ]
    if not eligible:
        return None
    return sorted(
        eligible, key=lambda item: (_clock(item.snapshot.available_at), item.snapshot.sha256)
    )[0]
