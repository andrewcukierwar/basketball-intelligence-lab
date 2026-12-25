"""Revision-5 V3 event source (#933): ``v3r4`` with fewer games lost to the feed's gaps.

A 2026-27 game has no V2 rows and no liveData, so everything comes from V3's text. When the text
is blank or ambiguous, ``v3r4`` quarantines the game. This source asks for other evidence first:

- **Names.** "SUB: Johnson FOR Porter" with two Johnsons on the bench is settled by the NBA's
  ``gamerotation`` feed (:mod:`bil.data.stats_mirror`): the one of them who came in, or was on
  court, at that moment. The same feed names the incoming players when V3 lost the text. "Tip to
  White" with a White on each side is the one whose team had the next play.
- **Blank jump balls.** :func:`next_play_shows` extends rule D3 beyond field-goal attempts to the
  next turnover, foul or jump-ball violation. On 2020-26 liveData it was right for 343 of the
  344 blank jump balls it decided, and left 44 undecided, which still quarantine. A jump ball
  after a coach's challenge has no text of its own and is read as blank.
- **Double fouls.** Two rows without names at one clock name each other. The row's own player is
  one of the two, and the other is an opponent. A coach is not a player, so a double technical
  with one has a single player.
- **Repeats.** The same jump ball entered again and replay rows, which have no team and stop the
  parser, are dropped. Two rebounds by one player at one clock are both kept: in all three such
  games up to 2026-12-23 the official box counts both, so a miss was lost instead.
- **Labels.** Free throws without a number are numbered by their order in the trip, a content-free
  violation row is dropped, and the single throw of a clear path gets the code of a clear path's
  last throw, which keeps the ball and scores for the possession.

Each change is returned as a line of text for the build's manifest.

Every hard check of the build still applies to every game.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterator, Mapping, MutableMapping, Sequence
from pathlib import Path
from typing import Any

import duckdb

from bil.data import pilot_v3_r4, stats_mirror
from bil.data.pilot_inputs import GameIssue, RawEvent
from bil.data.pilot_v3_events import SUB_NAMES, Action, live_actions, rebuild_game
from bil.data.pilot_v3_heave import map_heaves
from bil.data.pilot_v3_native import (
    DOUBLE_NAMES,
    FOUL_COUNT,
    JUMP_SKIPPED,
    REFEREE,
    SUFFIX,
    Hints,
    clock_seconds,
    fold,
)
from bil.data.pilot_v3_r4 import R4_VERSION, ClockOffer, livedata_clocks, map_bench, provenance

R5_VERSION = f"{R4_VERSION}+v3-r5-3"
# (player, in, out) in elapsed game milliseconds, by team.
Rotation = Mapping[int, Sequence[tuple[int, int, int]]]
MAX_ROTATION_GAP_MS = 2_000
SHOTS = ("Made Shot", "Missed Shot")
DEFENSIVE_FOULS = frozenset({
    "Loose Ball", "Shooting", "Personal", "Personal Take", "Personal Block", "Away From Play",
    "Transition Take",
})  # fmt: skip
JUMP_VIOLATIONS = frozenset({("Violation", "Jump Ball"), ("Turnover", "Jump Ball Violation")})
OFFENSIVE_FOULS = frozenset({"Offensive", "Offensive Charge"})
# Seconds after a jump ball: a lost ball this soon is the jump's own result.
JUMP_RESULT_S = 2
# A turnover later than this belongs to a new play by the team that gained the jump.
NEW_PLAY_S = 5


def _kind(action: Action) -> tuple[str, str]:
    return action.fields["actionType"].strip(), action.fields["subType"].strip()


def _seconds(action: Action) -> float | None:
    return clock_seconds(action.fields["clock"])


def elapsed_ms(action: Action) -> int | None:
    left, period = _seconds(action), action.number("period")
    if left is None:
        return None
    before = 720 * min(period, 5) - 720 if period <= 5 else 2880 + 300 * (period - 5)
    return round((before + (720 if period <= 4 else 300) - left) * 1000)


def _team(action: Action, teams: Sequence[int]) -> int:
    """The acting team. A team's own turnover has it as the person."""
    team = action.number("teamId")
    return team if team in teams else action.number("personId")


def next_play_shows(ordered: Sequence[Action], index: int, teams: Sequence[int]) -> int | None:
    """The team that gained the blank jump ball at ``index``, from the next play of the period.

    A shot at a later clock is taken by that team. A ball lost or thrown away within two seconds
    is the jump's own result, so the other team gained it; a turnover after more than five
    seconds is a new play. A defensive foul is committed by the other team, an offensive one more
    than two seconds later by the team itself. A jump-ball violation gives the ball to the other
    team. Anything else decides nothing.
    """
    jump, start = ordered[index], _seconds(ordered[index])
    if start is None or len(teams) != 2:
        return None
    for action in ordered[index + 1 :]:
        kind, sub = _kind(action)
        if action.fields["period"] != jump.fields["period"]:
            return None
        if kind in JUMP_SKIPPED or kind == "Ejection" or "Technical" in sub:
            continue
        clock, team = _seconds(action), _team(action, teams)
        if kind == "Jump Ball" and clock == start:
            continue  # the same jump ball, entered twice
        if clock is None or team not in teams:
            return None
        other = teams[1 - list(teams).index(team)]
        gap = start - clock
        if (kind, sub) in JUMP_VIOLATIONS:
            return other if gap == 0 else None
        if kind in SHOTS:
            return team if gap > 0 else None
        if kind == "Turnover":
            if gap <= JUMP_RESULT_S and sub in ("Lost Ball", "Bad Pass"):
                return other
            return team if gap > NEW_PLAY_S else None
        if kind == "Foul" and sub in DEFENSIVE_FOULS:
            return other
        if kind == "Foul" and sub in OFFENSIVE_FOULS:
            return team if gap > JUMP_RESULT_S else None
        return None
    return None


def _repeats(ordered: Sequence[Action]) -> set[int]:
    """Positions of named jump balls already entered with the same text and clock."""
    out: set[int] = set()
    seen: set[tuple[str, ...]] = set()
    for i, action in enumerate(ordered):
        text = action.fields["description"].strip()
        if _kind(action)[0] == "Jump Ball" and text not in ("", "Coach Challenge"):
            key = (*(action.fields[f] for f in ("period", "clock", "personId")), text)
            out |= {i} if key in seen else set()
            seen.add(key)
    return out


def clean_labels(actions: Sequence[Action]) -> tuple[list[Action], list[str]]:
    """The game's actions with these repairs, and what was repaired.

    Free throws are numbered. Empty violations, repeated jump balls and replays are dropped; a
    replay says nothing about the game, so it is not listed.
    """
    trips: dict[tuple[str, str, str], list[int]] = defaultdict(list)
    flagrant = set()
    ordered = sorted(actions, key=lambda a: a.number("actionId"))
    for i, action in enumerate(ordered):
        moment = action.fields["period"], action.fields["clock"]
        kind = _kind(action)
        if kind == ("Free Throw", ""):
            trips[(*moment, action.fields["personId"])].append(i)
        if kind[0] == "Foul" and kind[1].startswith("Flagrant"):
            flagrant.add(moment)
    renamed: dict[int, str] = {}
    for (period, clock, _), at in trips.items():
        if len(at) <= 3:
            style = "Free Throw Flagrant" if (period, clock) in flagrant else "Free Throw"
            renamed |= {i: f"{style} {n} of {len(at)}" for n, i in enumerate(at, 1)}
    out, repairs = [], []
    repeated = _repeats(ordered)
    for i, action in enumerate(ordered):
        kind = _kind(action)
        number = action.fields["actionNumber"]
        if kind[0] == "Instant Replay":
            continue
        if i in repeated:
            repairs.append(f"{number} repeats a jump ball")
            continue
        text = action.fields["description"].strip()
        if kind[0] == "Violation" and kind[1] in ("", "Violation") and text in ("", "Violation"):
            repairs.append(f"{number} is an empty violation")
            continue
        if kind == ("Jump Ball", "Coach Challenge") and text == "Coach Challenge":
            repairs.append(f"{number} is a jump ball without text")
            action = Action(action.line, {**action.fields, "subType": "", "description": ""})
        label = renamed.get(i)
        if kind == ("Free Throw", "Free Throw Clear Path 1 of 1"):
            # The text still says "1 of 1". Read as a flagrant, its point would leave the possession.
            label = "Free Throw Clear Path 2 of 2"
        elif label is not None:
            text = text.replace("Free Throw", label)
        if label is not None:
            single = " (one throw, coded as a trip's last)" if "Clear Path" in label else ""
            repairs.append(f"{number} is {label}{single}")
            fields = {**action.fields, "subType": label, "description": text}
            action = Action(action.line, fields)
        out.append(action)
    return out, repairs


class Evidence(Hints):
    """Hints for one game, from its rotation and its own neighbouring rows."""

    def __init__(
        self,
        rotation: Rotation,
        forms: Mapping[int, set[str]],
        roster: Mapping[int, int],
        ordered: Sequence[Action] = (),
    ) -> None:
        self.rotation, self.forms, self.roster = rotation, forms, roster
        self.ordered = ordered
        self.used: set[str] = set()
        # What each hint decided, for the build's manifest.
        self.found: list[str] = []
        self.entered: set[tuple[int, int]] = set()

    def _fits(self, name: str, player: int) -> bool:
        key = fold(name)
        return not name or bool({key, SUFFIX.sub("", key)} & self.forms.get(player, set()))

    def player(self, action: Action, name: str, role: str, teams: Sequence[int]) -> int | None:
        now = elapsed_ms(action)
        if now is None:
            return None
        found = set()
        for team in teams:
            for player, start, stop in self.rotation.get(team, ()):
                if self.roster.get(player) != team or not self._fits(name, player):
                    continue
                if role == "in":
                    near = abs(start - now) <= MAX_ROTATION_GAP_MS
                    if near and (player, start) not in self.entered:
                        found.add((player, start))
                elif start <= now <= stop:
                    found.add((player, 0))
        if len(found) > 1 and role == "on" and _kind(action)[0] == "Jump Ball":
            index = next(i for i, a in enumerate(self.ordered) if a.line == action.line)
            gained = next_play_shows(self.ordered, index, sorted(set(self.roster.values())))
            found = {(p, start) for p, start in found if self.roster[p] == gained}
            if len(found) == 1:
                self.used.add("v3_jump_name_next_play")
        if role == "in" and not name:
            found -= {(p, t) for p, t in found if self._named(action, p)}
        # Substitutes who came in together may be paired with either outgoing player: the lineup
        # after all of these rows is the same.
        if not found or (len(found) > 1 and len(found) != self._entering(action, name)):
            return None
        player, start = min(found)
        if role == "in":
            self.entered.add((player, start))
        self.used.add("v3_rotation_name")
        self.found.append(f"{action.fields['actionNumber']} names {player}")
        return player

    def _incoming(self, action: Action, after: int) -> list[str]:
        """Who the text sends in with ``action``, "" where unreadable, from row ``after`` on."""
        out = []
        for a in self.ordered:
            same = all(a.fields[f] == action.fields[f] for f in ("period", "clock", "teamId"))
            if _kind(a)[0] == "Substitution" and same and a.number("actionId") >= after:
                match = SUB_NAMES.fullmatch(a.fields["description"].strip())
                out.append(match[1] if match else "")
        return out

    def _named(self, action: Action, player: int) -> bool:
        """Whether another row of the same moment names ``player``."""
        return any(name and self._fits(name, player) for name in self._incoming(action, 0))

    def _entering(self, action: Action, name: str) -> int:
        """How many of ``name`` the text still sends in at this moment."""
        rows = self._incoming(action, action.number("actionId"))
        return sum(fold(other) == fold(name) for other in rows)

    def gained(self, ordered: Sequence[Action], index: int, teams: Sequence[int]) -> int | None:
        team = next_play_shows(ordered, index, teams)
        if team is not None:
            self.used.add("v3_blank_jump_next_play")
            self.found.append(f"{ordered[index].fields['actionNumber']} gained by {team}")
        return team

    def pair(self, ordered: Sequence[Action], index: int) -> list[int] | None:
        found = self._pair(ordered, index)
        if found is not None:
            names = " and ".join(map(str, found))
            self.found.append(f"{ordered[index].fields['actionNumber']} is on {names}")
        return found

    def _pair(self, ordered: Sequence[Action], index: int) -> list[int] | None:
        action = ordered[index]
        kind, person = _kind(action), action.number("personId")
        text = REFEREE.sub("", action.fields["description"].strip())
        match = DOUBLE_NAMES.search(text)
        if match is None:
            # Two rows without names: each is the other's half.
            twins = [
                a.number("personId")
                for a in ordered
                if _kind(a) == kind
                and a.fields["period"] == action.fields["period"]
                and a.fields["clock"] == action.fields["clock"]
            ]
            if len(twins) == 2 and len({self.roster.get(p) for p in twins} - {None}) == 2:
                self.used.add("v3_double_foul_rows")
                return twins
            return None
        names = [FOUL_COUNT.sub("", n).strip() for n in match[1].split(",")]
        own = [i for i, n in enumerate(names) if self._fits(n, person)]
        if len(names) == 2 and len(own) == 1 and person in self.roster:
            rivals = [
                p
                for p, team in self.roster.items()
                if team != self.roster[person] and self._fits(names[1 - own[0]], p)
            ]
            if len(rivals) == 1:
                self.used.add("v3_double_foul_opponent")
                return [person, rivals[0]] if own == [0] else [rivals[0], person]
        known = [any(self._fits(n, p) for p in self.roster) for n in names]
        if kind == ("Foul", "Double Technical") and sum(known) == 1 and person in self.roster:
            self.used.add("v3_coach_technical")
            return [person]
        return None


def load_rotation(
    tables: Path, games: Sequence[str]
) -> dict[str, dict[int, list[tuple[int, int, int]]]]:
    out: dict[str, dict[int, list[tuple[int, int, int]]]] = defaultdict(lambda: defaultdict(list))
    with duckdb.connect() as db:
        stats_mirror.load(tables, "rotation", db)
        for game, team, player, start, stop in db.execute(
            "SELECT game_id, team_id, player_id, in_ms, out_ms FROM rotation "
            "WHERE game_id IN (SELECT unnest(?::VARCHAR[])) AND out_ms > in_ms ORDER BY in_ms",
            [list(games)],
        ).fetchall():
            out[game][team].append((player, start, stop))
    return out


def r5_games(
    v3_path: Path,
    live_path: Path | None,
    boxes: Mapping[str, tuple[tuple[int, int], int | None, Mapping[int, int]]],
    tables: Path,
    offers: MutableMapping[str, ClockOffer] | None = None,
    labels: MutableMapping[str, tuple[str, ...]] | None = None,
    repairs: MutableMapping[str, list[str]] | None = None,
) -> Iterator[tuple[str, list[RawEvent] | GameIssue]]:
    """Each box game's rebuilt V2 rows, or the GameIssue that stopped it. See ``r4_games``.

    ``repairs`` receives what was changed or decided in a game's rows, by V3 action number.
    """
    # Read through r4's names: a live season replaces them there (sdv_live.admit), so that a game's
    # names come only from what was known on its day.
    r4 = vars(pilot_v3_r4)
    actions = r4["v3_actions"](v3_path)
    live = live_actions(live_path) if live_path is not None else {}
    forms: Any = r4["name_forms"](a for game in actions.values() for a in game)
    chosen = sorted(set(actions) & set(boxes))
    rotations = load_rotation(tables, chosen)
    for game_id in chosen:
        teams, home, roster = boxes[game_id]
        known = forms.of(game_id) if hasattr(forms, "of") else forms
        cleaned, changed = clean_labels(actions[game_id])
        hints = Evidence(rotations.get(game_id, {}), known, roster, cleaned)
        try:
            mapped = map_bench(map_heaves(cleaned, teams))
            secondary = (
                live[game_id]
                if game_id in live
                else r4["live_from_v3"](cleaned, forms, roster, blank_jumps=True, hints=hints)
            )
            rows = rebuild_game(game_id, mapped, secondary, teams, home, roster)
        except GameIssue as issue:
            yield game_id, issue
            continue
        if labels is not None:
            labels[game_id] = (
                *provenance(actions[game_id], fallback=game_id not in live),
                *(("v3_label_repair",) if changed else ()),
                *sorted(hints.used),
            )
        if repairs is not None and (changed or hints.found):
            repairs[game_id] = [*changed, *hints.found]
        if offers is not None and game_id in live:
            reclocked, changes = livedata_clocks(mapped, secondary)
            if changes:
                try:
                    offered = rebuild_game(game_id, reclocked, secondary, teams, home, roster)
                    offers[game_id] = ClockOffer(offered, changes)
                except GameIssue:
                    pass
        yield game_id, rows
