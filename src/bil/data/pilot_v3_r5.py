"""Revision-5 V3 event source (#933): ``v3r4`` with fewer games lost to the feed's gaps.

A 2026-27 game has no V2 rows and no liveData, so everything comes from V3's text. When the text
is blank or ambiguous, ``v3r4`` quarantines the game. This source asks for other evidence first:

- **Names.** "SUB: Johnson FOR Porter" with two Johnsons on the bench is settled by the NBA's
  ``gamerotation`` feed (:mod:`bil.data.stats_mirror`): the one of them who came in, or was on
  court, at that moment. The same feed names the incoming players when V3 lost the text.
- **Blank jump balls.** :func:`next_play_shows` extends rule D3 beyond field-goal attempts to the
  next turnover or foul. On 2020-26 liveData it was right for 332 of 333 blank jump balls it
  decided, and left 52 undecided, which still quarantine.
- **Double fouls.** Two rows without names at one clock name each other. A coach is not a player,
  so a double technical with one has a single player.
- **Labels.** Free throws without a number are numbered by their order in the trip, a content-free
  violation row is dropped, and a one-shot clear path is read as a one-shot flagrant, which
  likewise keeps the ball.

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
from bil.data.pilot_v3_events import Action, live_actions, rebuild_game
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

R5_VERSION = f"{R4_VERSION}+v3-r5-1"
# (player, in, out) in elapsed game milliseconds, by team.
Rotation = Mapping[int, Sequence[tuple[int, int, int]]]
MAX_ROTATION_GAP_MS = 2_000
SHOTS = ("Made Shot", "Missed Shot")
DEFENSIVE_FOULS = frozenset({
    "Loose Ball", "Shooting", "Personal", "Personal Take", "Personal Block", "Away From Play",
    "Transition Take",
})  # fmt: skip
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


def next_play_shows(ordered: Sequence[Action], index: int, teams: Sequence[int]) -> int | None:
    """The team that gained the blank jump ball at ``index``, from the next play of the period.

    A shot at a later clock is taken by that team. A ball lost or thrown away within two seconds
    is the jump's own result, so the other team gained it; a turnover after more than five
    seconds is a new play. A defensive foul is committed by the other team, an offensive one more
    than two seconds later by the team itself. Anything else decides nothing.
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
        clock, team = _seconds(action), action.number("teamId")
        if clock is None or team not in teams:
            return None
        other = teams[1 - list(teams).index(team)]
        gap = start - clock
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


def clean_labels(actions: Sequence[Action]) -> list[Action]:
    """The game's actions with unnumbered free throws numbered and empty violations dropped."""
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
    out = []
    for i, action in enumerate(ordered):
        kind = _kind(action)
        text = action.fields["description"].strip()
        if kind[0] == "Violation" and kind[1] in ("", "Violation") and text in ("", "Violation"):
            continue
        label = renamed.get(i)
        if kind == ("Free Throw", "Free Throw Clear Path 1 of 1"):
            label = "Free Throw Flagrant 1 of 1"
        if label is not None:
            old = kind[1] or "Free Throw"
            fields = {**action.fields, "subType": label, "description": text.replace(old, label)}
            action = Action(action.line, fields)
        out.append(action)
    return out


class Evidence(Hints):
    """Hints for one game, from its rotation and its own neighbouring rows."""

    def __init__(
        self, rotation: Rotation, forms: Mapping[int, set[str]], roster: Mapping[int, int]
    ) -> None:
        self.rotation, self.forms, self.roster = rotation, forms, roster
        self.used: set[str] = set()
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
        # Substitutes who came in together may be paired with either outgoing player.
        if not found or (len(found) > 1 and name):
            return None
        player, start = min(found)
        if role == "in":
            self.entered.add((player, start))
        self.used.add("v3_rotation_name")
        return player

    def gained(self, ordered: Sequence[Action], index: int, teams: Sequence[int]) -> int | None:
        team = next_play_shows(ordered, index, teams)
        if team is not None:
            self.used.add("v3_blank_jump_next_play")
        return team

    def pair(self, ordered: Sequence[Action], index: int) -> list[int] | None:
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
) -> Iterator[tuple[str, list[RawEvent] | GameIssue]]:
    """Each box game's rebuilt V2 rows, or the GameIssue that stopped it. See ``r4_games``."""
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
        hints = Evidence(rotations.get(game_id, {}), known, roster)
        try:
            cleaned = clean_labels(actions[game_id])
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
            relabeled = len(cleaned) != len(actions[game_id]) or any(
                a.fields["subType"] != b.fields["subType"]
                for a, b in zip(
                    cleaned, sorted(actions[game_id], key=lambda a: a.number("actionId")),
                    strict=False,
                )
            )  # fmt: skip
            labels[game_id] = (
                *provenance(actions[game_id], fallback=game_id not in live),
                *(("v3_label_repair",) if relabeled else ()),
                *sorted(hints.used),
            )
        if offers is not None and game_id in live:
            reclocked, changes = livedata_clocks(mapped, secondary)
            if changes:
                try:
                    offered = rebuild_game(game_id, reclocked, secondary, teams, home, roster)
                    offers[game_id] = ClockOffer(offered, changes)
                except GameIssue:
                    pass
        yield game_id, rows
