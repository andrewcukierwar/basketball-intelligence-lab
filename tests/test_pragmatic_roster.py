"""Unit tests for ADR-0051 pragmatic roster, alias ledger, movement intake, and #170 benchmark."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
from pathlib import Path

import pytest

from bil.data.availability_report import PlayerStatus, Report, TeamSubmission
from bil.data.local_capture import (
    NBA_PLAYER_MOVEMENT_URL,
    FetchResponse,
    PoliteClient,
    run_pregame_capture,
)
from bil.data.pragmatic_roster import (
    APPROVED_ALIASES_ADR51,
    build_snapshot_from_bill_mill,
    load_local_capture_movements,
    parse_movement_payload,
    pragmatic_roster_at,
    resolve_report_name,
)
from bil.features.box import Appearance
from bil.models.availability_benchmark import benchmark_forecasts
from bil.models.availability_minutes import (
    BoxAt,
    Member,
    Pregame,
    ReportParent,
    RosterEvent,
    RosterSnapshot,
    _adjust,
    forecast_minutes,
)
from bil.models.team_outcomes import BoxIndex

PIN = "a" * 64


def test_approved_aliases_resolve_all_five_players() -> None:
    assert len(APPROVED_ALIASES_ADR51) == 5
    for alias in APPROVED_ALIASES_ADR51:
        assert (
            resolve_report_name(alias.player_id, alias.team_id, alias.native_display)
            == alias.report_name
        )
    # Standard two-token names still work via player_identity.report_name.
    assert resolve_report_name(999999, "1610612738", "Jayson Tatum") == "Tatum, Jayson"


def test_parse_movement_and_load_from_local_capture(tmp_path: Path) -> None:
    mv_payload = json.dumps(
        {
            "NBA_Player_Movement": {
                "rows": [
                    {
                        "TRANSACTION_DATE": "2026-12-01T00:00:00",
                        "Transaction_Type": "Signing",
                        "PLAYER_ID": 1642905,
                        "TEAM_ID": 1610612757,
                        "PLAYER_SLUG": "yang-hansen",
                    },
                    {
                        "TRANSACTION_DATE": "2026-12-01T00:00:00",
                        "Transaction_Type": "Waive",
                        "PLAYER_ID": 203458,
                        "TEAM_ID": 1610612762,
                        "PLAYER_SLUG": "alex-len",
                    },
                    {
                        "TRANSACTION_DATE": "2026-12-01T00:00:00",
                        "Transaction_Type": "ContractConverted",
                        "PLAYER_ID": 1642949,
                        "TEAM_ID": 1610612746,
                        "PLAYER_SLUG": "yanic-konan-niederhauser",
                    },
                ]
            }
        }
    ).encode("utf-8")

    def fake_fetch(url: str, headers: object, timeout: int) -> FetchResponse:
        if url == NBA_PLAYER_MOVEMENT_URL:
            return FetchResponse(200, mv_payload, {}, url)
        return FetchResponse(200, b'{"scoreboard": {"games": []}}', {}, url)

    client = PoliteClient(fetcher=fake_fetch, min_interval=0.0, jitter=0.0, max_retries=1)
    run_pregame_capture(
        tmp_path,
        client=client,
        now_fn=lambda: datetime(2026, 12, 1, 16, 0, tzinfo=UTC),
        include_espn=False,
    )

    events, skipped = load_local_capture_movements(tmp_path, since_date=date(2026, 11, 25))
    assert skipped == []
    assert len(events) == 2
    by_pid = {e.player_id: e for e in events}
    assert by_pid[1642905].destination == "1610612757"
    assert by_pid[1642905].report_name == "Yang, Hansen"
    assert by_pid[203458].destination is None


def test_pragmatic_roster_at_logs_ambiguous_move_without_dropping_team() -> None:
    snap_time = datetime(2026, 12, 1, 12, 45, tzinfo=UTC)
    origin = datetime(2026, 12, 1, 23, 30, tzinfo=UTC)
    snap = RosterSnapshot(
        effective_at=snap_time,
        available_at=snap_time,
        sha256=PIN,
        complete_teams=frozenset({"1610612738", "1610612747"}),
        members=(
            Member(1, "1610612738", "Tatum, Jayson"),
            Member(2, "1610612747", "James, LeBron"),
        ),
    )
    # Ambiguous same-clock events for player 99 + one valid waiver for player 2.
    ev_time = datetime(2026, 12, 1, 16, 0, tzinfo=UTC)
    events = [
        RosterEvent(99, "1610612738", "Doe, John", ev_time, ev_time, PIN),
        RosterEvent(99, "1610612747", "Doe, John", ev_time, ev_time, PIN),
        RosterEvent(3, "1610612738", "Brown, Jaylen", ev_time, ev_time, PIN),
    ]
    res = pragmatic_roster_at(snap, events, origin)
    assert res.roster.teams == frozenset({"1610612738", "1610612747"})
    assert res.applied_movements == 1
    assert 3 in res.roster.members
    assert len(res.unmatched_movements) == 1
    assert res.unmatched_movements[0]["player_id"] == 99


def test_adjust_allow_unmatched_players_applies_known_injuries() -> None:
    baseline = {1: 36.0, 2: 34.0, 3: 30.0}
    players = {
        1: Member(1, "1610612738", "Tatum, Jayson"),
        2: Member(2, "1610612738", "Brown, Jaylen"),
        3: Member(3, "1610612738", "White, Derrick"),
    }
    sub = TeamSubmission(
        game_date=date(2026, 12, 1),
        matchup="BOS@LAL",
        team="Boston Celtics",
        status="reported",
        players=(
            PlayerStatus(name="Tatum, Jayson", status="out", page=1, ordinate=100.0),
            PlayerStatus(name="Rookie, TwoWay", status="out", page=1, ordinate=120.0),
        ),
        issues=(),
    )
    # Default strict mode rejects the whole team.
    strict_cand, strict_cov, strict_unm = _adjust(baseline, players, sub)
    assert strict_cov == "ambiguous_player_crosswalk"
    assert strict_cand == baseline
    assert strict_unm == ()

    # ADR-0051 pragmatic mode applies Tatum=Out and logs Rookie, TwoWay as unmatched.
    prag_cand, prag_cov, prag_unm = _adjust(baseline, players, sub, allow_unmatched_players=True)
    assert prag_cov == "availability_with_unmatched"
    assert prag_unm == ("Rookie, TwoWay",)
    assert 1 not in prag_cand
    assert round(sum(prag_cand.values()), 6) == 240.0


def test_benchmark_forecasts_improves_mae_when_out_player_zeroed() -> None:
    tip = datetime(2026, 12, 2, 0, 0, tzinfo=UTC)
    origin = tip - timedelta(minutes=30)
    gen = origin + timedelta(minutes=1)
    snap_time = origin - timedelta(hours=4)

    # Historical appearances for BOS (1,2,3) and LAL (10,11,12) on Nov 29.
    apps = [
        Appearance.from_record(
            {
                "season": 2026,
                "game_id": "0022600200",
                "player_id": pid,
                "team_id": tid,
                "opp_team_id": opp,
                "game_date": date(2026, 11, 29),
                "min": mins,
                "fga": 10,
                "fgm": 5,
                "fg3a": 3,
                "fg3m": 1,
                "fta": 2,
                "ftm": 2,
                "oreb": 1,
                "dreb": 4,
                "reb": 5,
                "ast": 3,
                "stl": 1,
                "blk": 0,
                "tov": 1,
                "pf": 2,
                "pts": 13,
            }
        )
        for pid, tid, opp, mins in (
            (1, "1610612738", "1610612747", 100.0),
            (2, "1610612738", "1610612747", 80.0),
            (3, "1610612738", "1610612747", 60.0),
            (10, "1610612747", "1610612738", 100.0),
            (11, "1610612747", "1610612738", 80.0),
            (12, "1610612747", "1610612738", 60.0),
        )
    ]
    box = BoxAt(origin=origin, index=BoxIndex.build({2026: apps}), source_sha256=(PIN,))
    roster = pragmatic_roster_at(
        RosterSnapshot(
            effective_at=snap_time,
            available_at=snap_time,
            sha256=PIN,
            complete_teams=frozenset({"1610612738", "1610612747"}),
            members=(
                Member(1, "1610612738", "Tatum, Jayson"),
                Member(2, "1610612738", "Brown, Jaylen"),
                Member(3, "1610612738", "White, Derrick"),
                Member(10, "1610612747", "James, LeBron"),
                Member(11, "1610612747", "Davis, Anthony"),
                Member(12, "1610612747", "Reaves, Austin"),
            ),
        ),
        [],
        origin,
    ).roster
    game = Pregame(
        season=2026,
        game_id="0022600301",
        matchup="BOS@LAL",
        scheduled_tip=tip,
        schedule_available_at=snap_time,
        schedule_sha256=PIN,
        home_id="1610612747",
        away_id="1610612738",
        home_report_name="Los Angeles Lakers",
        away_report_name="Boston Celtics",
    )
    rep = Report(
        published_at=origin - timedelta(minutes=30),
        available_at=origin - timedelta(minutes=15),
        pdf_sha256=PIN,
        submissions=(
            TeamSubmission(
                game_date=date(2026, 12, 1),
                matchup="BOS@LAL",
                team="Boston Celtics",
                status="reported",
                players=(PlayerStatus("Tatum, Jayson", "out", 1, 100.0),),
                issues=(),
            ),
            TeamSubmission(
                game_date=date(2026, 12, 1),
                matchup="BOS@LAL",
                team="Los Angeles Lakers",
                status="no_injuries",
                players=(),
                issues=(),
            ),
        ),
    )
    parent = ReportParent(rep, "0022600301", PIN, PIN)
    fc = forecast_minutes(game, roster, box, [parent], gen, allow_unmatched_players=True)

    actual = {
        ("0022600301", "1610612738"): {2: 140.0, 3: 100.0},
        ("0022600301", "1610612747"): {10: 100.0, 11: 80.0, 12: 60.0},
    }
    summary = benchmark_forecasts([fc], actual)
    assert summary["both_teams_usable_games"] == 1
    assert summary["both_teams_usable_rate"] == 1.0
    assert summary["delta_mae"] < 0
    assert summary["delta_rmse"] < 0


def test_parse_movement_payload_skips_playerless_rows() -> None:
    payload = json.dumps(
        {
            "NBA_Player_Movement": {
                "rows": [
                    {
                        "TRANSACTION_DATE": "2026-12-01",
                        "Transaction_Type": "Trade",
                        "PLAYER_ID": 0,
                        "TEAM_ID": 1610612738,
                    }
                ]
            }
        }
    ).encode("utf-8")
    events, skipped = parse_movement_payload(
        payload,
        observed_at=datetime(2026, 12, 1, 16, 0, tzinfo=UTC),
        sha256_hex=sha256(payload).hexdigest(),
    )
    assert events == []
    assert len(skipped) == 1
    assert skipped[0]["reason"] == "missing_player_id"


def test_real_pinned_bill_mill_objects_achieve_30_of_30_teams() -> None:
    """If the pinned Nov 27-30 Bill Mill objects are present locally, verify 30/30 complete teams."""
    repo = Path(__file__).resolve().parents[1]
    base = repo / "data/raw/bill-mill-roster-observations/alias-study-v1"
    if not base.exists():
        return
    pins = {
        "2026-11-27": (
            "cc868b2572ee678b4d4ea3c3602f1c729c72b607420567ecffb139a12365be7d",
            datetime(2026, 11, 27, 12, 45, 41, tzinfo=UTC),
        ),
        "2026-11-28": (
            "6b3d1dd0af9aabda8d4426ab1ef27b79134f6f4b0d5f96fbeefca154fde1013e",
            datetime(2026, 11, 28, 12, 45, 44, tzinfo=UTC),
        ),
        "2026-11-29": (
            "1ed79b30653ea5478a931e9e1bc0701c33b189713e5ba0f1a1f2c3c5f1118855",
            datetime(2026, 11, 29, 12, 46, 4, tzinfo=UTC),
        ),
        "2026-11-30": (
            "81f3b18dae2d7e6c7414125dad60a1f4b22e4e3bf1ccd05c0376fec8938a9185",
            datetime(2026, 11, 30, 12, 45, 59, tzinfo=UTC),
        ),
    }
    checked = 0
    for day_str, (digest, pub) in pins.items():
        candidate = base / f"{day_str}.json.gz"
        if not candidate.exists():
            continue
        build = build_snapshot_from_bill_mill(
            candidate.read_bytes(),
            expected_sha256=digest,
            season_end_year=2027,
            published_at=pub,
            observed_at=pub,
        )
        assert len(build.snapshot.complete_teams) == 30
        assert build.unresolved_players == frozenset()
        assert len(build.aliases_applied) == 5
        checked += 1
    assert checked in (0, 4)


def test_same_day_waive_and_signing_apply_after_morning_snapshot() -> None:
    snap_time = datetime(2026, 12, 1, 12, 45, tzinfo=UTC)
    obs_time = datetime(2026, 12, 1, 21, 30, tzinfo=UTC)
    origin = datetime(2026, 12, 1, 23, 30, tzinfo=UTC)

    snap = RosterSnapshot(
        effective_at=snap_time,
        available_at=snap_time,
        sha256=PIN,
        complete_teams=frozenset({"1610612757", "1610612762"}),
        members=(Member(203458, "1610612762", "Len, Alex"),),
    )
    payload = json.dumps(
        {
            "NBA_Player_Movement": {
                "rows": [
                    {
                        "TRANSACTION_DATE": "2026-12-01T00:00:00",
                        "Transaction_Type": "Waive",
                        "PLAYER_ID": 203458,
                        "TEAM_ID": 1610612762,
                        "PLAYER_SLUG": "alex-len",
                    },
                    {
                        "TRANSACTION_DATE": "2026-12-01T00:00:00",
                        "Transaction_Type": "Signing",
                        "PLAYER_ID": 1642905,
                        "TEAM_ID": 1610612757,
                        "PLAYER_SLUG": "yang-hansen",
                    },
                ]
            }
        }
    ).encode("utf-8")
    events, skipped = parse_movement_payload(
        payload, observed_at=obs_time, sha256_hex=sha256(payload).hexdigest()
    )
    assert skipped == []
    res = pragmatic_roster_at(snap, events, origin)
    assert res.applied_movements == 2
    assert 203458 not in res.roster.members
    assert res.roster.members[1642905].team_id == "1610612757"


def test_pragmatic_roster_at_rejects_future_snapshot_and_ignores_future_events() -> None:
    origin = datetime(2026, 12, 1, 23, 30, tzinfo=UTC)
    future_snap = RosterSnapshot(
        effective_at=origin - timedelta(hours=2),
        available_at=origin + timedelta(minutes=5),
        sha256=PIN,
        complete_teams=frozenset({"1610612738"}),
        members=(Member(1, "1610612738", "Tatum, Jayson"),),
    )
    with pytest.raises(ValueError, match="no eligible roster snapshot"):
        pragmatic_roster_at(future_snap, [], origin)

    ok_snap = RosterSnapshot(
        effective_at=origin - timedelta(hours=4),
        available_at=origin - timedelta(hours=4),
        sha256=PIN,
        complete_teams=frozenset({"1610612738"}),
        members=(Member(1, "1610612738", "Tatum, Jayson"),),
    )
    future_events = [
        RosterEvent(
            2,
            "1610612738",
            "Brown, Jaylen",
            origin - timedelta(hours=1),
            origin + timedelta(minutes=1),
            PIN,
        ),
        RosterEvent(
            3,
            "1610612738",
            "White, Derrick",
            origin + timedelta(minutes=1),
            origin - timedelta(hours=1),
            PIN,
        ),
    ]
    res = pragmatic_roster_at(ok_snap, future_events, origin)
    assert res.applied_movements == 0
    assert set(res.roster.members) == {1}
