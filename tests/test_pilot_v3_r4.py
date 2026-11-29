"""Synthetic cases for the revision-4 V3 source candidate (#191)."""

from __future__ import annotations

import pytest
from test_pilot_v3_events import AWAY, GAME, H1, HOME, LIVE, ROSTER, live, v3
from test_pilot_v3_native import FORMS, _game

from bil.data.pilot_inputs import GameIssue
from bil.data.pilot_v3_events import Action, rebuild_game
from bil.data.pilot_v3_native import live_from_v3, recovering_team
from bil.data.pilot_v3_r4 import livedata_clocks, map_bench

TEAMS = (HOME, AWAY)
BENCH_TEXT = "CELTICS Non-Unsportsmanlike Tech Foul - Bench"


def _bench(text: str) -> list[Action]:
    return [
        *GAME,
        v3(40, 40, "Foul", "Bench", HOME, 0, text, "PT00M20.00S"),
        v3(41, 41, "Free Throw", "Free Throw Technical", 21, AWAY, "A1 Free Throw Technical"),
    ]


def test_bench_technical_becomes_a_team_non_unsportsmanlike_technical() -> None:
    mapped = map_bench(_bench(BENCH_TEXT))
    rows = rebuild_game("0022500001", mapped, LIVE, TEAMS, HOME, ROSTER)
    row = next(e.fields for e in rows if e.fields["EVENTNUM"] == "40")
    assert (row["EVENTMSGTYPE"], row["EVENTMSGACTIONTYPE"]) == ("6", "12")
    # The V2 team-actor form, as for a delay-of-game technical.
    assert (row["PERSON1TYPE"], row["PLAYER1_ID"], row["PLAYER1_TEAM_ID"]) == ("2", str(HOME), "")


def test_other_bench_text_stays_unmapped() -> None:
    mapped = map_bench(_bench("CELTICS Bench Foul"))
    with pytest.raises(GameIssue) as excinfo:
        rebuild_game("0022500001", mapped, LIVE, TEAMS, HOME, ROSTER)
    assert excinfo.value.code == "v3_unmapped_action"


def _ordered(actions: list[Action]) -> list[Action]:
    return sorted(actions, key=lambda a: a.number("actionId"))


def test_recovering_team_is_the_next_later_shooter() -> None:
    ordered = _ordered(GAME)  # jump ball at 12:00, then an away miss at 11:00
    assert recovering_team(ordered, 1, TEAMS) == AWAY
    # A substitution in between is skipped.
    with_sub = _ordered(
        [*GAME, v3(2, 5, "Substitution", "", H1, HOME, "SUB: X FOR Y", "PT12M00.00S")]
    )
    assert recovering_team(with_sub, 1, TEAMS) == AWAY


@pytest.mark.parametrize(
    "between",
    [
        v3(2, 5, "Foul", "Loose Ball", H1, HOME, "H1 L.B.FOUL", "PT11M30.00S"),
        v3(2, 5, "Turnover", "Lost Ball", H1, HOME, "H1 Lost Ball Turnover", "PT11M30.00S"),
        v3(2, 5, "Missed Shot", "Layup", H1, HOME, "MISS H1 Layup", "PT12M00.00S"),  # same clock
    ],
)
def test_recovering_team_abstains_on_anything_else_first(between: Action) -> None:
    ordered = _ordered([*GAME, between])
    jump = next(i for i, a in enumerate(ordered) if a.fields["actionType"] == "Jump Ball")
    assert recovering_team(ordered, jump, TEAMS) is None


def test_blank_jump_ball_takes_the_recovering_team_only_under_the_rule() -> None:
    game = _game({4: ""})
    with pytest.raises(GameIssue):
        live_from_v3(game, FORMS, ROSTER)
    slots = live_from_v3(game, FORMS, ROSTER, blank_jumps=True)
    jump = next(a for a in slots if a.fields["actionNumber"] == "4")
    assert (jump.fields["teamId"], jump.fields["jumpBallRecoverdPersonId"]) == (str(AWAY), "")
    rows = rebuild_game("0022500001", game, slots, TEAMS, HOME, ROSTER)
    row = next(e.fields for e in rows if e.fields["EVENTNUM"] == "4")
    # The V2 form for a ball tipped out of bounds: PLAYER3 is the team, with no team id.
    assert (row["PLAYER1_ID"], row["PLAYER3_ID"], row["PLAYER3_TEAM_ID"]) == (
        str(H1),
        str(AWAY),
        "",
    )


def test_livedata_clocks_replace_only_bounded_non_jump_differences() -> None:
    feed = [
        live(4, "jumpball", "recovered", clock="PT11M55.00S"),
        live(9, "rebound", "defensive", clock="PT10M50.00S"),  # V3 11:00, within 24 s
        live(10, "turnover", "badpass", clock="PT10M00.00S"),  # V3 11:00, beyond 24 s
    ]
    reclocked, changes = livedata_clocks(GAME, feed)
    assert changes == ((9, "PT11M00.00S", "PT10M50.00S"),)
    clocks = {a.number("actionNumber"): a.fields["clock"] for a in reclocked}
    assert (clocks[4], clocks[9], clocks[10]) == ("PT12M00.00S", "PT10M50.00S", "PT11M00.00S")


def test_provenance_names_each_rule_that_touched_the_game() -> None:
    from bil.data.pilot_v3_r4 import provenance

    blank = _game({4: ""})
    assert provenance(_bench(BENCH_TEXT), fallback=False) == ("v3_bench_technical",)
    assert provenance(blank, fallback=True) == ("v3_native_fallback", "v3_blank_jump_rule")
    assert provenance(GAME, fallback=False) == ()


def test_existing_archive_sources_keep_their_revision_and_uri() -> None:
    from bil.data.pilot_sources import ARCHIVE_BASE, ARCHIVE_REVISION, SEASONS, season_sources

    for year in SEASONS:
        for source in season_sources(year):
            if source.publisher == "shufinskiy":
                assert source.revision == ARCHIVE_REVISION
                assert source.uri == f"{ARCHIVE_BASE}/{source.name}"
