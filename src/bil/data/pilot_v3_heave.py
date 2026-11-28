"""V3 heaves as team missed field goals (#191, development).

From 2025–26 the NBA records a missed end-of-period heave as a team field goal attempt,
not a player's (NBA.com/AP, 2025-09-12: a shot in the last 3 s of a quarter, from 36 ft or
more, on a play that starts in the backcourt). V3 writes it as ``('Heave', 'Team Field Goal
Attempt')`` with no person, team, result or score. Its only team evidence is the
description, such as ``ROCKETS Heave``. The frozen ``v3-live-events-2`` table has no such
pair, so revision 3 quarantined every game with one.

This experimental step, ``v3-heave-1``, rewrites each heave as a missed shot by the team,
in the V2 form for team actors (PERSON1TYPE 2 or 3, PLAYER1_ID the team). The frozen
``rebuild_game`` then consumes it unchanged. The team comes from the heave description's
nickname, which must match exactly one of the game's two teams. Each team's nickname is
learned from that team's own team-actor rows in the same game (``Rockets Rebound``, for
example). A heave that names no such team quarantines the game (``v3_heave_unresolved``).
A made heave is still a player's field goal and needs no mapping.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path

from bil.data.pilot_inputs import GameIssue, RawEvent
from bil.data.pilot_v3_events import Action, live_actions, rebuild_game, v3_actions
from bil.data.pilot_v3_native import V3_NATIVE_VERSION, live_from_v3, name_forms

HEAVE_VERSION = "v3-heave-1"
FALLBACK_VERSION = f"{HEAVE_VERSION}+{V3_NATIVE_VERSION}-fallback"
HEAVE = ("Heave", "Team Field Goal Attempt")
HEAVE_TEXT = re.compile(r"(.+?)\s+Heave", re.IGNORECASE)
TEAM_TEXT = re.compile(r"(.+?)\s+(?:Rebound|Turnover|Timeout)\b", re.IGNORECASE)


def team_nicknames(actions: Sequence[Action], teams: tuple[int, int]) -> dict[str, int]:
    """Each casefolded nickname that the game's team-actor rows give exactly one team."""
    seen: dict[str, set[int]] = defaultdict(set)
    for action in actions:
        person = action.number("personId")
        if person in teams and (match := TEAM_TEXT.match(action.fields["description"].strip())):
            seen[match[1].casefold()].add(person)
    return {name: next(iter(found)) for name, found in seen.items() if len(found) == 1}


def map_heaves(actions: Sequence[Action], teams: tuple[int, int]) -> list[Action]:
    """The game's actions with each heave rewritten as a team missed shot. Raises GameIssue."""
    if not any(_is_heave(a) for a in actions):
        return list(actions)
    names = team_nicknames(actions, teams)
    out = []
    for action in actions:
        if _is_heave(action):
            match = HEAVE_TEXT.fullmatch(action.fields["description"].strip())
            team = names.get(match[1].casefold()) if match else None
            if team is None:
                raise GameIssue(
                    "v3_heave_unresolved",
                    "V3 heave names none of the game's teams",
                    action.number("actionNumber"),
                )
            fields = {
                **action.fields,
                "actionType": "Missed Shot",
                "subType": "Heave",
                "personId": str(team),
                "teamId": "0",
            }
            action = Action(action.line, fields)
        out.append(action)
    return out


def _is_heave(action: Action) -> bool:
    return (action.fields["actionType"].strip(), action.fields["subType"].strip()) == HEAVE


def heave_games(
    v3_path: Path,
    live_path: Path,
    boxes: Mapping[str, tuple[tuple[int, int], int | None, Mapping[int, int]]],
    fallback: bool = False,
) -> Iterator[tuple[str, list[RawEvent] | GameIssue]]:
    """Each box game's rebuilt V2 rows with heaves mapped, or the GameIssue that stopped it.

    With ``fallback``, a game that has no liveData takes its secondary players from its V3
    text (``v3-native-1``) instead of quarantining. Such a game also has no liveData
    cross-checks, so the build labels it ``no_livedata``.
    """
    actions = v3_actions(v3_path)
    live = live_actions(live_path)
    forms: dict[int, set[str]] | None = None
    for game_id in sorted(actions):
        if game_id not in boxes:
            continue
        teams, home, roster = boxes[game_id]
        if game_id not in live and not fallback:
            yield game_id, GameIssue("v3_livedata_missing", "The game has no liveData actions")
            continue
        try:
            if game_id in live:
                secondary = live[game_id]
            else:
                if forms is None:
                    forms = name_forms(a for game in actions.values() for a in game)
                secondary = live_from_v3(actions[game_id], forms, roster)
            mapped = map_heaves(actions[game_id], teams)
            yield game_id, rebuild_game(game_id, mapped, secondary, teams, home, roster)
        except GameIssue as issue:
            yield game_id, issue
