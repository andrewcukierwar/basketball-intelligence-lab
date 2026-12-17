from dataclasses import replace
from datetime import date, datetime, timedelta

import pytest

from bil.data.availability_report import PlayerStatus, Report, TeamSubmission
from bil.features.box import Appearance
from bil.models.availability_minutes import (
    BoxGameCapture,
    Member,
    Pregame,
    ReportParent,
    RosterEvent,
    RosterSnapshot,
    box_at,
    forecast_minutes,
    retrospective_roster,
    roster_at,
    roster_minutes,
)
from bil.models.team_outcomes import project_minutes

ORIGIN = datetime.fromisoformat("2026-01-03T18:30:00-05:00")
DAY = date(2026, 1, 3)


def line(game, player, team, mins, played="2026-01-02"):
    return Appearance.from_record(
        {
            "game_id": game,
            "player_id": player,
            "team_id": team,
            "opp_team_id": "opp",
            "game_date": played,
            "min": mins,
        }
    )


def census():
    return RosterSnapshot(
        ORIGIN - timedelta(days=3),
        ORIGIN - timedelta(days=2),
        "a" * 64,
        frozenset(("h", "a")),
        (
            Member(1, "h", "One, Test"),
            Member(2, "h", "Two, Test"),
            Member(3, "a", "Three, Test"),
            Member(4, "a", "Four, Test"),
        ),
    )


def game():
    return Pregame(
        2025,
        "0022500040",
        "AAA@BBB",
        ORIGIN + timedelta(minutes=30),
        ORIGIN - timedelta(days=1),
        "b" * 64,
        "h",
        "a",
        "Home",
        "Away",
    )


def box():
    game_id = "0022500030"
    captures = [
        BoxGameCapture(
            2025,
            game_id,
            ORIGIN - timedelta(hours=12),
            "c" * 64,
            (
                line(game_id, 1, "h", 30),
                line(game_id, 2, "h", 20),
                line(game_id, 3, "a", 25),
                line(game_id, 4, "a", 15),
            ),
        ),
        BoxGameCapture(
            2025, game_id, ORIGIN + timedelta(minutes=1), "d" * 64, (line(game_id, 1, "h", 48),)
        ),
        BoxGameCapture(
            2025,
            "0022500031",
            ORIGIN - timedelta(hours=1),
            "e" * 64,
            (line("0022500031", 5, "h", 48, "2026-01-03"),),
        ),
    ]
    return box_at(captures, ORIGIN)


def test_frozen_last_ten_parity_and_box_cutoff():
    parent = box()
    assert parent.source_sha256 == ("c" * 64,)
    incumbent = project_minutes(parent.index, 2025, "h", DAY)
    actual, trades, cold = roster_minutes(
        parent.index, 2025, "h", DAY, retrospective_roster(parent.index, DAY), seed_trades=False
    )
    assert actual == incumbent.minutes == {1: 144, 2: 96}
    assert trades == cold == 0


def test_verified_trade_and_rookie_use_only_earlier_known_records():
    roster = roster_at(
        census(),
        [
            RosterEvent(
                4,
                "h",
                "Four, Test",
                ORIGIN - timedelta(hours=3),
                ORIGIN - timedelta(hours=2),
                "e" * 64,
            ),
            RosterEvent(
                5,
                "h",
                "Five, Test",
                ORIGIN - timedelta(hours=2),
                ORIGIN - timedelta(hours=1),
                "f" * 64,
            ),
            RosterEvent(
                2,
                "a",
                "Two, Test",
                ORIGIN - timedelta(hours=1),
                ORIGIN + timedelta(minutes=1),
                "d" * 64,
            ),
        ],
        ORIGIN,
    )
    result = forecast_minutes(game(), roster, box(), [], ORIGIN)
    home = result.teams["h"]
    assert home.trade_seeds == home.cold_roster_players == 1
    assert set(home.baseline) == {1, 2, 4}
    assert set(result.teams["a"].baseline) == {3}
    assert sum(home.baseline.values()) == pytest.approx(240)
    assert home.candidate == home.baseline
    assert "d" * 64 not in result.roster_sha256


def test_adjusted_minutes_redistribute_and_ignore_late_scratch():
    old = ORIGIN - timedelta(hours=1)
    home = TeamSubmission(
        DAY, "AAA@BBB", "Home", "reported", (PlayerStatus("One, Test", "out", 1, 21),), ()
    )
    away = TeamSubmission(DAY, "AAA@BBB", "Away", "not_submitted", (), ())
    report = Report("f" * 64, old, old, (home, away))
    late = Report("d" * 64, ORIGIN + timedelta(minutes=1), ORIGIN, (home,))
    parents = [ReportParent(x, game().game_id, "b" * 64, "a" * 64) for x in (report, late)]
    result = forecast_minutes(game(), roster_at(census(), [], ORIGIN), box(), parents, ORIGIN)
    assert result.pdf_sha256 == report.pdf_sha256
    assert result.teams["h"].candidate == {2: 240}
    assert result.teams["a"].coverage == "unusable_team_submission"
    assert result.teams["a"].candidate == result.teams["a"].baseline
    with pytest.raises(ValueError, match="outside"):
        forecast_minutes(
            game(), roster_at(census(), [], ORIGIN), box(), parents, ORIGIN + timedelta(minutes=6)
        )


def test_team_omitted_from_a_single_team_matchup_is_unknown_not_healthy():
    # #709: the report lists only the home team; the away team has no submission at all.
    old = ORIGIN - timedelta(hours=1)
    home = TeamSubmission(
        DAY, "AAA@BBB", "Home", "reported", (PlayerStatus("One, Test", "out", 1, 21),), ()
    )
    report = Report("f" * 64, old, old, (home,))
    parents = [ReportParent(report, game().game_id, "b" * 64, "a" * 64)]
    result = forecast_minutes(game(), roster_at(census(), [], ORIGIN), box(), parents, ORIGIN)
    assert result.teams["h"].candidate == {2: 240}
    assert result.teams["a"].coverage == "unusable_team_submission"
    assert result.teams["a"].candidate == result.teams["a"].baseline


def test_unverified_report_identity_falls_back_to_same_roster_baseline():
    old = ORIGIN - timedelta(hours=1)
    row = TeamSubmission(
        DAY, "AAA@BBB", "Home", "reported", (PlayerStatus("Ambiguous, Test", "out", 1, 21),), ()
    )
    parent = ReportParent(Report("f" * 64, old, old, (row,)), game().game_id, "b" * 64, "a" * 64)
    result = forecast_minutes(game(), roster_at(census(), [], ORIGIN), box(), [parent], ORIGIN)
    assert result.teams["h"].coverage == "ambiguous_player_crosswalk"
    assert result.teams["h"].candidate == result.teams["h"].baseline


@pytest.mark.parametrize(
    ("roster_name", "report_name"),
    [
        ("Schröder, Dennis", "Schroder, Dennis"),
        ("Caldwell-Pope, Kentavious", "Caldwell- Pope, Kentavious"),
    ],
)
def test_same_team_report_spelling_variants_keep_the_player_id(roster_name, report_name):
    snapshot = census()
    snapshot = replace(snapshot, members=(Member(1, "h", roster_name), *snapshot.members[1:]))
    old = ORIGIN - timedelta(hours=1)
    row = TeamSubmission(
        DAY, "AAA@BBB", "Home", "reported", (PlayerStatus(report_name, "out", 1, 21),), ()
    )
    parent = ReportParent(Report("f" * 64, old, old, (row,)), game().game_id, "b" * 64, "a" * 64)
    result = forecast_minutes(game(), roster_at(snapshot, [], ORIGIN), box(), [parent], ORIGIN)
    home = result.teams["h"]
    assert home.coverage == "availability"
    assert home.baseline == {1: 144, 2: 96}
    assert home.candidate == {2: 240}


@pytest.mark.parametrize("duplicate_roster_key", [True, False])
def test_report_spelling_collisions_fail_closed(duplicate_roster_key):
    snapshot = census()
    first = Member(1, "h", "Schröder, Dennis")
    second = Member(2, "h", "Schroder, Dennis") if duplicate_roster_key else snapshot.members[1]
    snapshot = replace(snapshot, members=(first, second, *snapshot.members[2:]))
    old = ORIGIN - timedelta(hours=1)
    entries = (PlayerStatus("Schroder, Dennis", "out", 1, 21),)
    if not duplicate_roster_key:
        entries += (PlayerStatus("Schröder, Dennis", "available", 1, 22),)
    row = TeamSubmission(DAY, "AAA@BBB", "Home", "reported", entries, ())
    parent = ReportParent(Report("f" * 64, old, old, (row,)), game().game_id, "b" * 64, "a" * 64)
    result = forecast_minutes(game(), roster_at(snapshot, [], ORIGIN), box(), [parent], ORIGIN)
    assert result.teams["h"].coverage == "ambiguous_player_crosswalk"
    assert result.teams["h"].candidate == result.teams["h"].baseline


def test_publication_rejects_late_forecast_and_preserves_a_frozen_receipt(tmp_path):
    from hashlib import sha256

    from bil.models.availability_minutes import freeze_forecast

    result = forecast_minutes(game(), roster_at(census(), [], ORIGIN), box(), [], ORIGIN)
    target = tmp_path / "forecast"
    with pytest.raises(ValueError, match="deadline"):
        freeze_forecast(result, target, ORIGIN + timedelta(minutes=6))
    digest = freeze_forecast(result, target, ORIGIN + timedelta(minutes=4))
    assert sha256((target / "forecast.json").read_bytes()).hexdigest() == digest
    with pytest.raises(FileExistsError):
        freeze_forecast(result, target, ORIGIN + timedelta(minutes=5))


def test_visible_box_date_correction_never_revives_a_superseded_game():
    game_id = "0022500030"
    old = BoxGameCapture(
        2025, game_id, ORIGIN - timedelta(hours=2), "c" * 64, (line(game_id, 1, "h", 30),)
    )
    correction = BoxGameCapture(
        2025, game_id, ORIGIN, "d" * 64, (line(game_id, 1, "h", 35, "2026-01-03"),)
    )
    assert box_at([old, correction], ORIGIN).source_sha256 == ()


def test_cutoff_observation_and_distinct_teams():
    from dataclasses import replace

    roster = roster_at(census(), [], ORIGIN)
    item = replace(game(), schedule_available_at=ORIGIN)
    reports = TeamSubmission(DAY, "AAA@BBB", "Home", "no_injuries", (), ())
    parent = ReportParent(
        Report("f" * 64, ORIGIN, ORIGIN, (reports,)), item.game_id, "b" * 64, "a" * 64
    )
    assert forecast_minutes(item, roster, box(), [parent], ORIGIN).pdf_sha256 == "f" * 64
    for invalid in (replace(item, away_id=item.home_id), replace(item, away_report_name=" HOME ")):
        with pytest.raises(ValueError, match="two distinct"):
            forecast_minutes(invalid, roster, box(), [parent], ORIGIN)
