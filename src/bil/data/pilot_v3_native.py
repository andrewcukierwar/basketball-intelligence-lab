"""V3 events with secondary players resolved from V3 text alone (#191, development).

``v3-live-events-3`` takes the secondary players V3 lacks from NBA liveData. The schema
inventory (docs/research/v3-schema-inventory.md) shows V3 carries no secondary-player IDs in
any season. Steals and blocks are their own V3 rows, which ``rebuild_game`` already reads.
Assisters, double-foul pairs, incoming substitutes and jump-ball players appear only in the
V3 description. This experimental source, ``v3-native-2``, synthesizes liveData-shaped
actions from those descriptions, resolving each name against the same game's own V3 actors.
The frozen ``rebuild_game`` then consumes them unchanged.

A name that does not resolve to exactly one player of the expected team quarantines the
game (``v3_native_unresolved``). Nothing falls back silently. One slot has no V3 source at
all: the player who drew a foul. V3 foul descriptions name only the referee, so that slot is
always empty. Development checks must show it changes no possession, lineup or reconciliation.
"""

from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from collections.abc import Iterable, Iterator, Mapping, Sequence
from pathlib import Path

from bil.data.pilot_inputs import GameIssue, RawEvent
from bil.data.pilot_v3_events import (
    LIVE_FIELDS,
    SUB_NAMES,
    Action,
    rebuild_game,
    v3_actions,
)

V3_NATIVE_VERSION = "v3-native-2"
MAX_DISPLAY_PREFIX = 6  # characters of first-name prefix before the surname, as in "Jal. "
ASSIST = re.compile(r"\(([^()]+?) \d+ AST\)")
JUMP = re.compile(r"Jump Ball(?: \(CC\))? (.+?) vs\. (.+?)(?:: Tip to (.+))?$")
REFEREE = re.compile(r"\s*\([A-Z][^()]*\)\s*$")
FOUL_COUNT = re.compile(r"\s*\(\d+ [A-Z]+\)")
DOUBLE_NAMES = re.compile(r"Double (?:Personal|Technical)\s*-\s*(.+)$")
CLOCK = re.compile(r"PT(\d+)M([\d.]+)S")
JUMP_SKIPPED = {"", "Substitution", "Timeout", "Instant Replay", "Stoppage"}
DOUBLE_PAIRS = {
    ("Foul", "Double Personal"),
    ("Foul", "Double Technical"),
}


def fold(name: str) -> str:
    """Casefolded, accents removed: 2024–25 V3 names carry diacritics that descriptions drop."""
    decomposed = unicodedata.normalize("NFKD", name.strip())
    return "".join(c for c in decomposed if not unicodedata.combining(c)).casefold()


SUFFIX = re.compile(r"\s+(?:jr\.?|sr\.?|ii|iii|iv)$")


def name_forms(actions: Iterable[Action]) -> dict[int, set[str]]:
    """Each actor's accent-folded name forms across the given V3 actions.

    The forms are ``playerName``, ``playerNameI``, each without a generational suffix, and the
    display form the actor's own action text opens with (``Jal. Williams`` for ``Williams``).
    """
    forms: dict[int, set[str]] = defaultdict(set)
    for action in actions:
        person, team = action.number("personId"), action.number("teamId")
        if not person or not team or person == team:
            continue
        found = {fold(action.fields[f]) for f in ("playerName", "playerNameI")} - {""}
        surname = fold(action.fields["playerName"])
        text = fold(action.fields["description"])
        if surname and (cut := text.find(surname)) != -1 and cut <= MAX_DISPLAY_PREFIX:
            found.add(text[: cut + len(surname)].strip())
        forms[person] |= found | {SUFFIX.sub("", f) for f in found}
    return forms


class _Names:
    """Each (team, name) that identifies exactly one player of that team's box roster.

    Candidates are the game's box players; their name forms come from the whole season's
    V3 actions, so a player with no action of his own in this game still resolves.
    """

    def __init__(self, forms: Mapping[int, set[str]], roster: Mapping[int, int]) -> None:
        by_team: dict[tuple[int, str], set[int]] = defaultdict(set)
        for person, team in roster.items():
            for form in forms.get(person, ()):
                by_team[(team, form)].add(person)
        self.by_team = {k: next(iter(v)) for k, v in by_team.items() if len(v) == 1}
        self.team_of = dict(roster)
        self.teams = sorted(set(roster.values()))

    def resolve(self, name: str, teams: Sequence[int], number: int) -> int:
        """The one roster player of ``teams`` the name identifies, or GameIssue."""
        key = fold(name)
        found = {
            p
            for t in teams
            for k in (key, SUFFIX.sub("", key))
            if (p := self.by_team.get((t, k))) is not None
        }
        if len(found) != 1:
            raise GameIssue(
                "v3_native_unresolved",
                f"V3 name {name!r} does not identify exactly one player",
                number,
            )
        return found.pop()


def clock_seconds(clock: str) -> float | None:
    match = CLOCK.fullmatch(clock.strip())
    return int(match[1]) * 60 + float(match[2]) if match else None


def recovering_team(ordered: Sequence[Action], index: int, teams: Sequence[int]) -> int | None:
    """The team that gained a blank V3 jump ball, or None (development rule D3, #191).

    The team of the first later field-goal attempt in the same period, provided that it comes
    at a strictly later clock and that only substitutions, timeouts, replays, stoppages and
    untyped rows lie between. Any other action first (a foul, turnover, violation, heave,
    another jump ball or the period's end) leaves it unknown. ``ordered`` is in V3 action order.
    """
    jump = ordered[index]
    start = clock_seconds(jump.fields["clock"])
    for action in ordered[index + 1 :]:
        kind = action.fields["actionType"].strip()
        if action.fields["period"] != jump.fields["period"]:
            return None
        if kind in JUMP_SKIPPED:
            continue
        if kind not in ("Made Shot", "Missed Shot"):
            return None
        clock, team = clock_seconds(action.fields["clock"]), action.number("teamId")
        if start is None or clock is None or clock >= start or team not in teams:
            return None
        return team
    return None


class Hints:
    """Answers from outside the text, asked only when the text has none (#933). None: unknown."""

    def player(self, action: Action, name: str, role: str, teams: Sequence[int]) -> int | None:
        """Who ``name`` is: ``role`` is ``in`` for an incoming substitute, else ``on`` court."""
        return None

    def gained(self, ordered: Sequence[Action], index: int, teams: Sequence[int]) -> int | None:
        """The team that gained the blank jump ball at ``index``."""
        return None

    def pair(self, ordered: Sequence[Action], index: int) -> list[int] | None:
        """The players of the double foul at ``index``, whoever of them is a player."""
        return None


def live_from_v3(
    actions: Sequence[Action],
    forms: Mapping[int, set[str]],
    roster: Mapping[int, int],
    blank_jumps: bool = False,
    hints: Hints | None = None,
) -> list[Action]:
    """liveData-shaped actions for one game, from its V3 descriptions. Raises GameIssue.

    With ``blank_jumps`` (revision 4, rule D3), a blank V3 jump ball whose recovering team
    ``recovering_team`` finds takes that team alone, in the liveData form for a ball tipped
    out of bounds: no recovering player, the team in ``teamId``. Otherwise it quarantines.

    ``hints`` are asked before a game quarantines, never when the text settles the matter.
    """
    names = _Names(forms, roster)
    hints = hints or Hints()

    def who(action: Action, name: str, role: str, teams: Sequence[int]) -> int:
        number = action.number("actionNumber")
        try:
            return names.resolve(name, teams, number)
        except GameIssue:
            known = hints.player(action, name, role, teams)
            if known is None:
                raise
            return known

    live: list[Action] = []
    ordered = sorted(actions, key=lambda a: a.number("actionId"))

    def add(action: Action, kind: str, sub: str, **extra: str) -> None:
        fields = dict.fromkeys(LIVE_FIELDS, "")
        fields.update(
            actionNumber=action.fields["actionNumber"],
            actionType=kind,
            subType=sub,
            period=action.fields["period"],
            clock=action.fields["clock"],
            **extra,
        )
        live.append(Action(-len(live) - 1, fields))

    for index, action in enumerate(ordered):
        kind = action.fields["actionType"].strip()
        sub = action.fields["subType"].strip()
        text = action.fields["description"].strip()
        number = action.number("actionNumber")
        person, team = action.number("personId"), action.number("teamId")
        base = {"personId": str(person), "teamId": str(team)}
        if kind == "Made Shot":
            match = ASSIST.search(text)
            if match:
                # An assister changes no possession, lineup or score, so an ambiguous name
                # leaves the slot empty instead of quarantining the game (development rule D1).
                try:
                    assister = names.resolve(match[1], [team], number)
                except GameIssue:
                    continue
                add(action, "v3slot", "", assistPersonId=str(assister))
        elif kind == "Substitution":
            match = SUB_NAMES.fullmatch(text)
            known = None if match else hints.player(action, "", "in", [team])
            if match is None and known is None:
                raise GameIssue("v3_native_unresolved", "Unreadable V3 substitution", number)
            incoming = who(action, match[1], "in", [team]) if match else known
            add(action, "substitution", "out", **base)
            add(action, "substitution", "in", personId=str(incoming), teamId=str(team))
            add(action, "v3slot", "")  # ends the batch, so each substitution pairs alone
        elif kind == "Jump Ball":
            # A blank V3 jump ball names no one. Leaving its slots empty changed possessions
            # against liveData on 2023–25 (rejected development rule D2), so it quarantines.
            match = JUMP.search(text)
            gained = (
                recovering_team(ordered, index, names.teams)
                if blank_jumps and match is None and not text
                else None
            )
            if match is None and gained is None and not text:
                gained = hints.gained(ordered, index, names.teams)
            if match is None and gained is None:
                raise GameIssue("v3_native_unresolved", "Unreadable V3 jump ball", number)
            # The V3 actor is the first jumper; the other is on the opposing team.
            if names.team_of.get(person) != team:
                raise GameIssue("v3_native_unresolved", "V3 jump ball without a jumper", number)
            if match is None:
                add(action, "v3slot", "", jumpBallWonPersonId=str(person), teamId=str(gained))
                continue
            others = [t for t in names.teams if t != team]
            won = person
            lost = who(action, match[2], "on", others)
            recovered = who(action, match[3], "on", names.teams) if match[3] else 0
            add(
                action,
                "v3slot",
                "",
                jumpBallWonPersonId=str(won),
                jumpBallLostPersonId=str(lost),
                jumpBallRecoverdPersonId=str(recovered) if recovered else "",
                personId=str(recovered) if recovered else "",
                teamId=str(names.team_of.get(recovered, "")) if recovered else "",
            )
        elif (kind, sub) in DOUBLE_PAIRS:
            match = DOUBLE_NAMES.search(REFEREE.sub("", text))
            try:
                if match is None:
                    raise GameIssue("v3_native_unresolved", "Unreadable V3 double foul", number)
                pair = [FOUL_COUNT.sub("", n).strip() for n in match[1].split(",")]
                ids = [names.resolve(n, names.teams, number) for n in pair]
                if len(ids) != 2 or ids[0] == ids[1]:
                    raise GameIssue("v3_native_unresolved", "V3 double foul names no pair", number)
            except GameIssue:
                known_pair = hints.pair(ordered, index)
                if known_pair is None:
                    raise
                ids = known_pair
            add(action, "v3slot", "", personIdsFilter=f"[{', '.join(map(str, ids))}]", **base)
    return live


def native_games(
    v3_path: Path,
    boxes: Mapping[str, tuple[tuple[int, int], int | None, Mapping[int, int]]],
) -> Iterator[tuple[str, list[RawEvent] | GameIssue]]:
    """Each box game's rebuilt V2 rows, or the GameIssue that stopped the rebuild."""
    actions = v3_actions(v3_path)
    forms = name_forms(a for game in actions.values() for a in game)
    for game_id in sorted(actions):
        if game_id not in boxes:
            continue
        teams, home, roster = boxes[game_id]
        try:
            live = live_from_v3(actions[game_id], forms, roster)
            yield (
                game_id,
                rebuild_game(game_id, actions[game_id], live, teams, home, roster),
            )
        except GameIssue as issue:
            yield game_id, issue
