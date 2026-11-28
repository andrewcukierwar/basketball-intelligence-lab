"""Synthetic cases for the development heave mapping (#191)."""

from __future__ import annotations

import pytest
from test_pilot_v3_events import AWAY, GAME, HOME, LIVE, ROSTER, v3

from bil.data.pilot_inputs import GameIssue
from bil.data.pilot_v3_events import rebuild_game
from bil.data.pilot_v3_heave import map_heaves, team_nicknames

TEAMS = (HOME, AWAY)
CLOCK = "PT00M00.40S"


def _with_heave(text: str, rebound: str = "Celtics Rebound") -> list:
    return [
        *GAME,
        v3(90, 90, "Heave", "Team Field Goal Attempt", 0, 0, text, CLOCK),
        v3(91, 91, "Rebound", "Unknown", HOME, 0, rebound, "PT00M00.10S"),
        v3(92, 92, "Timeout", "Regular", AWAY, 0, "Grizzlies Timeout: Regular", CLOCK),
    ]


def test_nicknames_come_from_the_games_own_team_rows() -> None:
    names = team_nicknames(_with_heave("CELTICS Heave"), TEAMS)
    assert {"celtics": HOME, "grizzlies": AWAY}.items() <= names.items()


def test_heave_becomes_a_team_missed_shot_that_rebuild_game_reads() -> None:
    mapped = map_heaves(_with_heave("CELTICS Heave"), TEAMS)
    heave = next(a for a in mapped if a.number("actionNumber") == 90)
    assert (heave.fields["actionType"], heave.fields["subType"]) == ("Missed Shot", "Heave")
    assert (heave.number("personId"), heave.number("teamId")) == (HOME, 0)
    rows = rebuild_game("0022500001", mapped, LIVE, TEAMS, HOME, ROSTER)
    row = next(e.fields for e in rows if e.fields["EVENTNUM"] == "90")
    assert (row["EVENTMSGTYPE"], row["EVENTMSGACTIONTYPE"]) == ("2", "0")
    # The V2 team-actor form: PERSON1TYPE 2 (home team), PLAYER1_ID the team, no team id.
    assert (row["PERSON1TYPE"], row["PLAYER1_ID"], row["PLAYER1_TEAM_ID"]) == (
        "2",
        str(HOME),
        "",
    )
    assert row["HOMEDESCRIPTION"] == "CELTICS Heave"


def test_unnamed_or_unknown_heave_team_quarantines() -> None:
    for text in ("Team Field Goal Attempt", "LAKERS Heave"):
        with pytest.raises(GameIssue) as excinfo:
            map_heaves(_with_heave(text), TEAMS)
        assert excinfo.value.code == "v3_heave_unresolved"


def test_games_without_heaves_are_unchanged() -> None:
    assert map_heaves(GAME, TEAMS) == list(GAME)


def test_check_counts_team_attempts_that_are_not_v3_heaves() -> None:
    import duckdb

    from bil.data.pilot_check import TEAM_ATTEMPTS_SQL

    with duckdb.connect() as c:
        c.execute(
            "create table event as select * from (values "
            "('g', 1, 'shot', '10', 0, 0, '90'), ('g', 2, 'shot', '10', 0, 0, '91'), "
            "('g', 3, 'shot', '10', 0, 2, '92')) "
            "t(game_id, seq, kind, team_id, home_delta, away_delta, source_event_id)"
        )
        c.execute(
            "create table event_actor as select * from (values "
            "('g', 1, 'shooter', null, '10'), ('g', 2, 'shooter', null, '10'), "
            "('g', 3, 'shooter', '7', '7')) t(game_id, seq, role, player_id, raw_actor_id)"
        )
        c.execute("create table v3_heave as select 'g' game_id, '90' event_id")
        # seq 1 is a recorded V3 heave; seq 2 is a team attempt V3 does not record as one.
        assert c.execute(TEAM_ATTEMPTS_SQL).fetchone() == (1,)
