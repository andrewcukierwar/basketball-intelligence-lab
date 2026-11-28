"""Synthetic cases for the development V3-native secondary-player source (#191)."""

from __future__ import annotations

from pathlib import Path

import pytest
from test_pilot_v3_events import A1, A3, AWAY, GAME, H1, H2, H3, HOME, LIVE, ROSTER

from bil.data.pilot import _season_games
from bil.data.pilot_inputs import GameIssue
from bil.data.pilot_v3_events import Action, rebuild_game
from bil.data.pilot_v3_native import fold, live_from_v3, name_forms

TEXT = {
    4: "Jump Ball Hone vs. Aone: Tip to Hthree",
    12: "A2 Jump Shot (2 PTS) (Athree 1 AST)",
    17: "SUB: Athree FOR Aone",
}


def _game(text: dict[int, str]) -> list[Action]:
    out = []
    for action in GAME:
        number = action.number("actionNumber")
        if number in text and action.fields["actionType"]:
            action = Action(action.line, {**action.fields, "description": text[number]})
        out.append(action)
    return out


# Season-wide forms: A3 and H3 have no action of their own in the fixture game.
FORMS = {
    **name_forms(GAME),
    H1: {"hone"},
    A1: {"aone"},
    A3: {"athree"},
    H2: {"htwo"},
    H3: {"hthree"},
}


def rows(game: list[Action], live: list[Action]) -> list[dict[str, str]]:
    return [e.fields for e in rebuild_game("0022200001", game, live, (HOME, AWAY), HOME, ROSTER)]


def test_v3_text_reproduces_the_livedata_rebuild_except_the_fouled_player() -> None:
    game = _game(TEXT)
    native = rows(game, live_from_v3(game, FORMS, ROSTER))
    reference = rows(game, LIVE)
    differ = [
        (n["EVENTNUM"], key)
        for n, r in zip(native, reference, strict=True)
        for key in n
        if n[key] != r[key]
    ]
    # V3 foul text names only the referee, so the foul's PLAYER2 (and its team) stay empty.
    assert {number for number, _ in differ} == {"14"}
    assert {key for _, key in differ} <= {"PLAYER2_ID", "PLAYER2_TEAM_ID", "PERSON2TYPE"}


def test_ambiguous_substitute_quarantines_but_ambiguous_assister_is_left_empty() -> None:
    forms = {**FORMS, A1: {"aone", "athree"}}  # two away players answer to "Athree"
    game = _game(TEXT)
    with pytest.raises(GameIssue) as excinfo:
        live_from_v3(game, forms, ROSTER)
    assert excinfo.value.code == "v3_native_unresolved"
    no_sub = [a for a in game if a.fields["actionType"] != "Substitution"]
    live = live_from_v3(no_sub, forms, ROSTER)
    assert not any(a.fields["assistPersonId"] for a in live)


def test_blank_jump_ball_and_unreadable_text_quarantine() -> None:
    with pytest.raises(GameIssue) as excinfo:
        live_from_v3(_game({**TEXT, 4: ""}), FORMS, ROSTER)
    assert excinfo.value.code == "v3_native_unresolved"


def test_accents_and_suffixes_fold() -> None:
    assert fold(" Jokić ") == "jokic"
    forms = name_forms(
        [
            Action(
                1,
                {
                    "personId": "7",
                    "teamId": "9",
                    "playerName": "Porter Jr.",
                    "playerNameI": "M. Porter Jr.",
                    "description": "Porter Jr. 3PT Jump Shot",
                },
            )
        ]
    )
    assert {"porter", "porter jr.", "m. porter"} <= forms[7]


def _action(number: int, kind: str, sub: str, text: str, person: int, team: int) -> Action:
    return Action(
        number,
        {
            "actionNumber": str(number),
            "actionId": str(number),
            "actionType": kind,
            "subType": sub,
            "description": text,
            "personId": str(person),
            "teamId": str(team),
            "period": "1",
            "clock": "PT05M00.00S",
        },
    )


def _quarantines(action: Action) -> bool:
    try:
        live_from_v3([action], FORMS, ROSTER)
    except GameIssue as issue:
        assert issue.code == "v3_native_unresolved"
        return True
    return False


def test_double_foul_needs_two_distinct_resolved_players() -> None:
    def foul(text: str) -> Action:
        return _action(5, "Foul", "Double Personal", text, H1, HOME)

    live = live_from_v3([foul("Double Personal - Hone (1 PF), Aone (1 PF) (J.Doe)")], FORMS, ROSTER)
    assert live[0].fields["personIdsFilter"] == f"[{H1}, {A1}]"
    assert _quarantines(foul("Double Personal - Hone (1 PF) (J.Doe)"))
    assert _quarantines(foul("Double Personal - Hone (1 PF), Hone (1 PF)"))
    assert _quarantines(foul("Double Personal - Hone (1 PF), Nobody (1 PF)"))


def test_names_resolve_only_within_the_expected_team() -> None:
    # Hone plays for the home team, so he cannot come in for the away team.
    assert _quarantines(_action(6, "Substitution", "", "SUB: Hone FOR Aone", A1, AWAY))
    assert _quarantines(_action(6, "Substitution", "", "SUB: Nobody FOR Aone", A1, AWAY))
    # An unknown assister leaves the slot empty.
    shot = _action(7, "Made Shot", "Jump Shot", "Hone Jump Shot (2 PTS) (Aone 1 AST)", H1, HOME)
    assert live_from_v3([shot], FORMS, ROSTER) == []


def test_jump_ball_loser_recoverer_and_jumper_must_resolve() -> None:
    def jump(text: str, person: int = H1, team: int = HOME) -> Action:
        return _action(2, "Jump Ball", "", text, person, team)

    assert not _quarantines(jump("Jump Ball Hone vs. Aone: Tip to Athree"))
    assert _quarantines(jump("Jump Ball Hone vs. Htwo: Tip to Athree"))  # loser on own team
    assert _quarantines(jump("Jump Ball Hone vs. Aone: Tip to Nobody"))
    assert _quarantines(jump("Jump Ball Hone vs. Aone: Tip to Athree", 0, HOME))
    assert _quarantines(jump("Jump Ball Hone vs. Aone: Tip to Athree", H1, AWAY))


def test_conditional_season_still_requires_the_v3_event_source(tmp_path: Path) -> None:
    rows = _season_games(
        None,  # type: ignore[arg-type]
        tmp_path,
        {},
        set(),
        tmp_path,
        "0" * 64,
        "2026-01-01T00:00:00Z",
        season_start_year=2025,
        event_source="v3native",
        conditional=True,
    )
    with pytest.raises(ValueError, match="use --event-source v3"):
        next(iter(rows))
