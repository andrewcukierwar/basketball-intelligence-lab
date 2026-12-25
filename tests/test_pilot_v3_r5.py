"""Synthetic tests of the revision-5 V3 event source (#933)."""

from __future__ import annotations

import pytest

from bil.data.pilot_inputs import GameIssue
from bil.data.pilot_v3_events import Action
from bil.data.pilot_v3_native import Hints, live_from_v3
from bil.data.pilot_v3_r5 import Evidence, clean_labels, elapsed_ms, next_play_shows

HOME, AWAY = 1610612738, 1610612766
TEAMS = [HOME, AWAY]
ROSTER = {1: HOME, 2: HOME, 3: HOME, 4: HOME, 21: AWAY, 22: AWAY, 23: AWAY}
FORMS = {
    1: {"davis"}, 2: {"white"}, 3: {"carter", "j. carter"}, 4: {"carter", "w. carter"},
    21: {"queta"}, 22: {"white"}, 23: {"brooks"},
}  # fmt: skip


def act(num: int, clock: str, kind: str, sub: str = "", text: str = "", *, team: int = 0,
        person: int = 0, period: int = 1) -> Action:  # fmt: skip
    minutes, seconds = clock.split(":")
    fields = {
        "actionId": str(num), "actionNumber": str(num), "period": str(period),
        "clock": f"PT{int(minutes):02d}M{float(seconds):05.2f}S", "actionType": kind,
        "subType": sub, "description": text, "teamId": str(team), "personId": str(person),
        "playerName": "", "playerNameI": "",
    }  # fmt: skip
    return Action(num, fields)


def gained(*after: Action) -> int | None:
    return next_play_shows([act(1, "5:00", "Jump Ball", team=HOME, person=1), *after], 0, TEAMS)


def test_the_next_play_shows_who_gained_a_blank_jump_ball() -> None:
    shot = act(2, "4:50", "Missed Shot", "Jump Shot", team=AWAY, person=21)
    assert gained(shot) == AWAY
    assert gained(act(2, "5:00", "Made Shot", "Dunk", team=AWAY, person=21)) is None
    # A ball lost at once is the jump's own result; much later it is a new play.
    assert gained(act(2, "4:58", "Turnover", "Lost Ball", team=AWAY, person=21)) == HOME
    assert gained(act(2, "4:56", "Turnover", "Lost Ball", team=AWAY, person=21)) is None
    assert gained(act(2, "4:40", "Turnover", "Traveling", team=AWAY, person=21)) == AWAY
    assert gained(act(2, "4:58", "Foul", "Personal", team=AWAY, person=21)) == HOME
    assert gained(act(2, "4:50", "Foul", "Offensive", team=AWAY, person=21)) == AWAY
    # A team's own turnover has the team as its person.
    assert gained(act(2, "4:40", "Turnover", "Shot Clock Turnover", person=AWAY)) == AWAY
    violation = act(2, "5:00", "Violation", "Jump Ball", team=AWAY, person=21)
    assert gained(violation, shot) == HOME
    assert gained(act(2, "5:00", "Jump Ball", team=HOME, person=1), shot) == AWAY
    assert gained(act(2, "4:50", "Missed Shot", team=AWAY, person=21, period=2)) is None


def test_labels_are_cleaned_without_inventing_plays() -> None:
    throws = [
        act(n, "5:00", "Free Throw", "", "Davis Free Throw (3 PTS)", team=HOME, person=1)
        for n in (1, 2)
    ]
    assert [a.fields["subType"] for a in clean_labels(throws)] == [
        "Free Throw 1 of 2",
        "Free Throw 2 of 2",
    ]
    clear = act(
        3,
        "4:00",
        "Free Throw",
        "Free Throw Clear Path 1 of 1",
        "Davis Free Throw Clear Path 1 of 1",
    )
    assert clean_labels([clear])[0].fields["subType"] == "Free Throw Flagrant 1 of 1"
    empty, lane = act(4, "3:00", "Violation"), act(5, "3:00", "Violation", "Lane", "Davis Lane")
    replay = act(6, "3:00", "Instant Replay", "Overturn Ruling")
    assert clean_labels([empty, lane, replay]) == [lane]
    challenge = act(7, "3:00", "Jump Ball", "Coach Challenge", "Coach Challenge   ")
    assert clean_labels([challenge])[0].fields["description"] == ""


def test_plays_entered_twice_are_kept_once() -> None:
    text = "Jump Ball Davis vs. Queta: Tip to Brooks"
    jumps = [act(n, "7:21", "Jump Ball", "", text, team=HOME, person=1) for n in (1, 2, 3)]
    assert clean_labels(jumps) == jumps[:1]
    early = act(
        4, "7:03", "Rebound", "Unknown", "Queta REBOUND (Off:0 Def:1)", team=AWAY, person=21
    )
    miss = act(5, "7:03", "Missed Shot", "Jump Shot", "MISS Davis", team=HOME, person=1)
    late = act(6, "7:03", "Rebound", "Unknown", "Queta REBOUND (Off:0 Def:2)", team=AWAY, person=21)
    assert clean_labels([early, miss, late]) == [miss, late]
    # Two misses may have two rebounds by one player.
    tip = act(7, "7:03", "Missed Shot", "Tip Shot", "MISS Queta", team=AWAY, person=21)
    assert clean_labels([early, miss, late, tip]) == [early, miss, late, tip]


def test_rotation_names_the_one_who_came_in() -> None:
    now = elapsed_ms(act(1, "5:00", "Substitution"))
    assert now == 420_000
    rotation = {HOME: [(3, now, 700_000), (4, 0, 400_000), (1, 0, now)]}
    sub = act(1, "5:00", "Substitution", "", "SUB: Carter FOR Davis", team=HOME, person=1)
    assert Evidence(rotation, FORMS, ROSTER, [sub]).player(sub, "Carter", "in", [HOME]) == 3
    # Both Carters came in, but the text sends in one: unknown.
    both = {HOME: [(3, now, 700_000), (4, now, 700_000)]}
    assert Evidence(both, FORMS, ROSTER, [sub]).player(sub, "Carter", "in", [HOME]) is None
    # It sends in two: each row takes one of them.
    again = act(2, "5:00", "Substitution", "", "SUB: Carter FOR White", team=HOME, person=2)
    hints = Evidence(both, FORMS, ROSTER, [sub, again])
    assert {hints.player(a, "Carter", "in", [HOME]) for a in (sub, again)} == {3, 4}


def test_tip_to_a_name_on_both_teams_goes_to_the_team_with_the_next_play() -> None:
    jump = act(1, "5:00", "Jump Ball", "", "Jump Ball Davis vs. Queta: Tip to White", team=HOME,
               person=1)  # fmt: skip
    shot = act(2, "4:50", "Missed Shot", "Jump Shot", "MISS Brooks", team=AWAY, person=23)
    rotation = {HOME: [(2, 0, 700_000)], AWAY: [(22, 0, 700_000)]}
    hints = Evidence(rotation, FORMS, ROSTER, [jump, shot])
    live = live_from_v3([jump, shot], FORMS, ROSTER, blank_jumps=True, hints=hints)
    assert live[0].fields["jumpBallRecoverdPersonId"] == "22"
    # Without hints, or without a deciding play, the game still quarantines.
    with pytest.raises(GameIssue, match="exactly one player"):
        live_from_v3([jump, shot], FORMS, ROSTER, blank_jumps=True)
    with pytest.raises(GameIssue, match="exactly one player"):
        alone = Evidence(rotation, FORMS, ROSTER, [jump])
        live_from_v3([jump], FORMS, ROSTER, blank_jumps=True, hints=alone)


def test_double_technical_pairs_opponents_or_a_player_with_a_coach() -> None:
    hints = Evidence({}, FORMS, ROSTER)
    pair = act(1, "5:00", "Foul", "Double Technical", "Double Technical - Davis, White", team=HOME,
               person=1)  # fmt: skip
    assert hints.pair([pair], 0) == [1, 22]
    coach = act(1, "5:00", "Foul", "Double Technical", "Double Technical - Davis, Finch",
                team=HOME, person=1)  # fmt: skip
    assert hints.pair([coach], 0) == [1]


def test_hints_are_not_asked_when_the_text_settles_it() -> None:
    class Loud(Hints):
        def player(self, *args: object) -> int | None:  # type: ignore[override]
            raise AssertionError

        gained = pair = player  # type: ignore[assignment]

    jump = act(1, "5:00", "Jump Ball", "", "Jump Ball Davis vs. Queta: Tip to Brooks", team=HOME,
               person=1)  # fmt: skip
    pair = act(2, "4:00", "Foul", "Double Technical", "Double Technical - Davis, Queta", team=HOME,
               person=1)  # fmt: skip
    assert len(live_from_v3([jump, pair], FORMS, ROSTER, hints=Loud())) == 2
