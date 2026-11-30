"""Diagnose why the frozen V3-native fallback rejects exposed games (#253, development).

Revision 4 (``v3r4``, frozen) takes a game's secondary players from liveData when the game has
liveData, and otherwise from V3 text (``v3-native-1`` with rule D3). This script measures the
fallback on every exposed game by withholding liveData, classifies each rejection, and tests
candidate liveData-free repairs. It changes no adapter file. Every build below runs the frozen
``build_pilot``; the diagnostic replaces module attributes only for the duration of the call.

``build`` (``without_livedata``): liveData is never read.
  - ``pilot_v3_r4.live_actions`` returns no games, so every game takes the fallback path.
  - ``pilot.cross_feeds`` gets no liveData archive: no liveData starters or period-defect
    adjudication (every game carries ``no_livedata``).

``build --reference``: the same frozen build with nothing replaced (the liveData build).

``classify``: each rejected game of a fallback build, by its first failing hard check
(``game_review.reason``). For a game that stopped on a V3-text slot (``v3_native_unresolved``)
it lists *every* slot the fallback cannot resolve (the frozen code stops at the first), with a
cause and the outcome of the proposed liveData-free rules below.

``simulate``: the fallback build again, with the proposed rules supplying only the slots the
frozen fallback leaves unresolved, through the frozen ``live_from_v3`` and ``rebuild_game``.
Every hard check still applies. It is a measurement of the rules' ceiling, not an adapter.

``compare``: per game, whether two builds' event, actor, possession and stint tables are
identical, over the games both accept.

The proposed rules read only V3 actions, the game's box roster and box minutes:

- **S0, exact form first.** A name that is some candidate's own form (``Smith``) beats candidates
  that match only once a generational suffix is removed (``Smith Jr.``), and the reverse.
- **S2, season-wide forms.** Name forms learned from both of the season's V3 archives; the frozen
  build learns them per archive, so a traded player can be unknown in the playoff archive.
- **S3, display forms.** The leading words of a player's own action text when they differ from
  his ``playerName`` (``Hansen`` for ``playerName`` ``Yang``).
- **S1, lineup.** An incoming substitute must have box minutes, differ from the outgoing player
  and be off court: his last known appearance earlier in the period (an action or an entry)
  puts him on court, and an entry of his later in the period with no exit between means he
  was not brought in here. Resolved entries feed later ones until nothing changes.
- **J1, on court.** A jumper or recoverer whose last appearance earlier in the period is an
  exit, or whose next later appearance is an entry, is excluded.
- **J2, recovering team.** A recoverer's team must match rule D3's team when D3 gives one.
- **J3, team only.** Candidates left on one team give that team, without a player, as rule D3
  writes a blank jump ball. The frozen code needs a player here, so the simulation inserts the
  lowest-numbered candidate (``min(feasible)``); a real adapter would write the team only.
- **J4, challenge stub.** A jump ball whose text is ``Coach Challenge`` is treated as blank.
- **S4, formless player.** A name no form matches can mean only a team player with no form at all.
- **E1–E4, E6–E8, blank jump balls D3 leaves open.** By the first action that blocks D3
  (``implied_teams``). The simulation adopts only ``EXTENSIONS`` (E3, E4, E6, E7).
- **F1, double fouls.** The two names are resolved one per team, if exactly one assignment works.
- **F2, double technicals.** Otherwise a double technical gets no second party, which is how the
  liveData builds record it. A double technical changes no possession, lineup or score. The
  simulation hides the pair from the frozen ``live_from_v3`` by rewriting the action's
  ``subType`` (``_prepared``); a real adapter would handle the action directly.

``--reference`` names the liveData build of the same season. No rule reads it when it runs, but
the rules were developed against it on these exposed seasons: E3, E4, E6 and E7 were adopted
because they agree with liveData on at least 99% of 2023-26 jump balls, a bar chosen while those
rates were being examined, and defects found by comparison with liveData were fixed. Agreement
figures are therefore development measurements, not an independent check.

``bentes`` reads Bentes play-by-play (corroboration source C2) only to measure whether it would
decide the material jump balls. No rule reads it.

    python scripts/v3_fallback_diagnosis.py build SNAPSHOT OUT [--reference] [--conditional-v3]
    python scripts/v3_fallback_diagnosis.py simulate SNAPSHOT OUT [--conditional-v3]
    python scripts/v3_fallback_diagnosis.py classify SNAPSHOT BUILD OUT_JSON \
        [--reference LIVEDATA_BUILD] [--conditional-v3]
    python scripts/v3_fallback_diagnosis.py compare BUILD_A BUILD_B OUT_JSON
    python scripts/v3_fallback_diagnosis.py simulate SNAPSHOT OUT --trial {0,1} [--conditional-v3]
    python scripts/v3_fallback_diagnosis.py trials SIMULATED TRIAL0 TRIAL1 LIVEDATA_BUILD OUT_JSON
    python scripts/v3_fallback_diagnosis.py bentes RUN_DIR SEASON SNAPSHOT PBP_REGULAR PBP_PLAYOFFS OUT_JSON
    python scripts/v3_fallback_diagnosis.py report RUN_DIR OUT_JSON

``build`` and ``simulate`` take ``--code-commit SHA`` to record the commit in each manifest.

``simulate --trial`` fills each jump ball the rules leave open with one team (0: the first of
the game's two teams, 1: the second), so ``trials`` can ask whether that choice matters.
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, cast
from unittest import mock

from bil.data.pilot_inputs import GameIssue
from bil.data.pilot_v3_events import SUB_NAMES, Action
from bil.data.pilot_v3_native import (
    DOUBLE_NAMES,
    DOUBLE_PAIRS,
    FOUL_COUNT,
    JUMP,
    JUMP_SKIPPED,
    MAX_DISPLAY_PREFIX,
    REFEREE,
    SUFFIX,
    _Names,
    clock_seconds,
    fold,
    recovering_team,
)

PLACEHOLDER_COMMIT = "0" * 40
SLOT_FAILURE = "v3_native_unresolved"
# V3 action types whose actor is on court at that moment. Technical fouls and ejections are
# left out: a bench player can draw either.
ON_COURT_TYPES = {"Made Shot", "Missed Shot", "Free Throw", "Rebound", "Turnover", "Jump Ball"}
OFF_COURT_FOULS = ("Technical", "Bench", "Non-Unsportsmanlike", "Flagrant")
SUBTYPED_BLOCKERS = ("Foul", "Turnover", "Violation")
OWN_TEXT_TYPES = {"Made Shot", "Missed Shot", "Free Throw", "Rebound", "Turnover", "Foul"}
CHALLENGE_STUB = "Coach Challenge"
# S3: a display form needs this many own actions and this share of them.
DISPLAY_MIN_ACTIONS, DISPLAY_SHARE = 3, 0.9


# --- builds -------------------------------------------------------------------------------


@contextmanager
def without_livedata() -> Iterator[None]:
    """Run the frozen v3r4 build as if no game had liveData (diagnostic only)."""
    from bil.data import pilot, pilot_v3_r4

    original = pilot.cross_feeds

    def no_live(livedata: Path | None, datanba: Path | None, expect_order: bool = False) -> Any:
        return original(None, datanba, expect_order)

    with (
        mock.patch.object(pilot_v3_r4, "live_actions", lambda path: {}),
        mock.patch.object(pilot, "cross_feeds", no_live),
    ):
        yield


def run_build(
    snapshot: Path,
    out: Path,
    conditional: bool,
    mode: str,
    trial: int | None = None,
    code_commit: str = PLACEHOLDER_COMMIT,
) -> dict[str, Any]:
    """``mode`` is ``fallback``, ``reference`` or ``simulate``. Returns the manifest coverage.

    ``code_commit`` is recorded in the manifest: the commit of this script and the frozen code.
    """
    from bil.data.pilot import build_pilot

    def build() -> dict[str, Any]:
        manifest = build_pilot(
            snapshot, out, code_commit, event_source="v3r4", conditional=conditional
        )
        return cast(dict[str, Any], manifest["coverage"])

    if mode == "reference":
        return build()
    with without_livedata():
        if mode == "fallback":
            return build()
        with with_repairs(precompute_repairs(snapshot, conditional, trial)):
            return build()


# --- names ----------------------------------------------------------------------------------


def raw_forms(actions: Iterable[Action]) -> dict[int, set[str]]:
    """``name_forms`` without the suffix-free variants it adds (for rule S0)."""
    forms: dict[int, set[str]] = defaultdict(set)
    for action in actions:
        person, team = action.number("personId"), action.number("teamId")
        if not person or not team or person == team:
            continue
        forms[person] |= {fold(action.fields[f]) for f in ("playerName", "playerNameI")} - {""}
        surname = fold(action.fields["playerName"])
        text = fold(action.fields["description"])
        if surname and (cut := text.find(surname)) != -1 and cut <= MAX_DISPLAY_PREFIX:
            forms[person].add(text[: cut + len(surname)].strip())
    return forms


def display_forms(actions: Iterable[Action]) -> dict[int, set[str]]:
    """Rule S3: the leading words that open nearly all of a player's own action texts."""
    texts: dict[int, list[list[str]]] = defaultdict(list)
    for action in actions:
        person, team = action.number("personId"), action.number("teamId")
        if not person or not team or person == team:
            continue
        if action.fields["actionType"].strip() not in OWN_TEXT_TYPES:
            continue
        words = fold(action.fields["description"]).split()
        if words[:1] == ["miss"]:
            words = words[1:]
        if words:
            texts[person].append(words)
    out: dict[int, set[str]] = {}
    for person, rows in texts.items():
        if len(rows) < DISPLAY_MIN_ACTIONS:
            continue
        best = ""
        for size in (1, 2, 3):
            counts = Counter(" ".join(w[:size]) for w in rows if len(w) > size)
            if not counts:
                break
            prefix, count = counts.most_common(1)[0]
            if count < DISPLAY_SHARE * len(rows) or re.search(r"\d", prefix):
                break
            best = prefix
        if best:
            out[person] = {best}
    return out


@dataclass
class SeasonNames:
    """Name forms for one season, from both of its V3 archives."""

    forms: dict[int, set[str]]  # name_forms over both archives (rule S2)
    raw: dict[int, set[str]]  # without suffix-free variants (rule S0)
    display: dict[int, set[str]]  # rule S3


def season_names(archives: Iterable[Mapping[str, Sequence[Action]]]) -> SeasonNames:
    from bil.data.pilot_v3_native import name_forms

    every = [a for archive in archives for game in archive.values() for a in game]
    return SeasonNames(name_forms(every), raw_forms(every), display_forms(every))


class Resolver:
    """The frozen fallback's names, and the proposed liveData-free pools for what it misses."""

    def __init__(
        self,
        frozen_forms: Mapping[int, set[str]],
        season: SeasonNames,
        roster: Mapping[int, int],
        minutes: Mapping[int, int],
    ) -> None:
        self.unique = _Names(frozen_forms, roster)
        self.frozen = frozen_forms
        self.season = season
        self.roster = dict(roster)
        self.minutes = dict(minutes)
        self.teams = sorted(set(roster.values()))

    def resolve(self, name: str, teams: Sequence[int]) -> int | None:
        """The frozen fallback's answer, or None where it would quarantine."""
        try:
            return self.unique.resolve(name, teams, 0)
        except GameIssue:
            return None

    def frozen_candidates(self, name: str, teams: Sequence[int]) -> set[int]:
        keys = _keys(name)
        return {
            p for p, t in self.roster.items() if t in teams and keys & self.frozen.get(p, set())
        }

    def pool(self, name: str, teams: Sequence[int]) -> tuple[set[int], list[str]]:
        """Players of ``teams`` the name could mean under rules S2, S3 and S0, with the rules used."""
        keys, key = _keys(name), fold(name)
        mine = [p for p, t in self.roster.items() if t in teams]
        rules: list[str] = []
        found = {p for p in mine if keys & self.season.forms.get(p, set())}
        if found and not self.frozen_candidates(name, teams):
            rules.append("S2")
        if not found:
            found = {p for p in mine if keys & self.season.display.get(p, set())}
            if found:
                rules.append("S3")
        exact = {
            p
            for p in found
            if key in self.season.raw.get(p, set()) or key in self.season.display.get(p, set())
        }
        if exact and len(exact) < len(found):
            found, rules = exact, [*rules, "S0"]
        return found, rules


def _keys(name: str) -> set[str]:
    key = fold(name)
    return {key, SUFFIX.sub("", key)}


# --- slots ----------------------------------------------------------------------------------


@dataclass
class Slot:
    """One V3-text slot the frozen fallback cannot resolve, and what the proposed rules give."""

    action_number: int
    period: str
    clock: str
    kind: str  # substitution, jump_ball or double_foul
    cause: str
    text: str
    team: int
    person: int
    name: str = ""  # the unresolved name as written
    candidates: list[int] = field(default_factory=list)  # under the frozen forms
    blocker: str = ""  # blank jump balls: the action that blocks D3
    feasible: list[int] = field(default_factory=list)  # left after the proposed rules
    rules: list[str] = field(default_factory=list)
    recovered: int | None = None  # a player, or for J3 and E rules a team
    recovered_team_only: bool = False
    implied: dict[str, int] = field(default_factory=dict)  # blank jump balls: every E rule's team
    reference: Any = None  # what liveData recorded (measurement only)
    agrees: bool | None = None


def _name_cause(found: set[int]) -> str:
    return "name_unknown" if not found else "name_ambiguous"


def d3_blocker(ordered: Sequence[Action], index: int, teams: Sequence[int]) -> tuple[str, Action]:
    """Why rule D3 finds no recovering team for the jump ball at ``index``.

    Returns a label and the blocking action. ``resolved`` means D3 would succeed.
    """
    jump = ordered[index]
    start = clock_seconds(jump.fields["clock"])
    for action in ordered[index + 1 :]:
        kind = action.fields["actionType"].strip()
        if action.fields["period"] != jump.fields["period"]:
            return "period_end", action
        if kind in JUMP_SKIPPED:
            continue
        clock = clock_seconds(action.fields["clock"])
        later = start is not None and clock is not None and clock < start
        if kind not in ("Made Shot", "Missed Shot"):
            sub = action.fields["subType"].strip()
            label = f"{kind}:{sub}" if kind in SUBTYPED_BLOCKERS else kind
            return f"{label}:{'later' if later else 'same_clock'}", action
        if not later:
            return "shot_same_clock", action
        if action.number("teamId") not in teams:
            return "shot_without_team", action
        return "resolved", action
    return "no_later_action", jump


def implied_teams(blocker: str, action: Action, teams: Sequence[int]) -> dict[str, int]:
    """The recovering team each candidate extension of D3 would assign.

    - E1: a shot at the jump ball's own clock gives the shooter's team.
    - E2: a turnover at a later clock, other than a lost ball, gives the turnover's team.
    - E3: a foul at a later clock gives the other team, or the fouling team for an offensive foul.
    - E4: a violation gives the other team.
    - E6: a foul at the jump ball's own clock, as E3.
    - E7: a turnover at the jump ball's own clock gives the other team.
    - E8: a lost-ball turnover at a later clock gives the turnover's team.
    """
    team = action.number("teamId")
    parts = blocker.split(":")
    kind, later = parts[0], parts[-1] == "later"
    other = next((t for t in teams if t != team), 0)
    out: dict[str, int] = {}
    if team not in teams:
        return out
    if blocker == "shot_same_clock":
        out["E1"] = team
    elif kind == "Turnover" and later:
        out["E8" if parts[1] == "Lost Ball" else "E2"] = team
    elif kind == "Turnover":
        out["E7"] = other
    elif kind == "Foul" and not _technical(parts[1]):
        out["E3" if later else "E6"] = team if parts[1].startswith("Offensive") else other
    elif kind == "Violation":
        out["E4"] = other
    return out


def _technical(sub: str) -> bool:
    return any(s in sub for s in OFF_COURT_FOULS)


# Extensions adopted in the simulation: those that met 99% agreement with liveData on 2023–26
# jump balls (classify's ``jump_extension_agreement``). E1 (90%), E2 (98.3%) and E8 (45%) are
# left out. Development on exposed data: the choice and the bar were made while these rates were
# being measured, not registered beforehand.
EXTENSIONS = ("E3", "E4", "E6", "E7")


def blank_jump_team(ordered: Sequence[Action], index: int, teams: Sequence[int]) -> int | None:
    """D3, then the adopted extensions. 0 means a jump ball with no recovering team."""
    found = recovering_team(ordered, index, teams)
    if found is not None:
        return found
    label, blocking = d3_blocker(ordered, index, teams)
    implied = implied_teams(label, blocking, teams)
    for rule in EXTENSIONS:
        if rule in implied:
            return implied[rule]
    return None


def game_slots(actions: Sequence[Action], names: Resolver) -> list[Slot]:
    """Every slot ``live_from_v3(..., blank_jumps=True)`` would quarantine on, in V3 order."""
    ordered = sorted(actions, key=lambda a: a.number("actionId"))
    teams = names.teams
    slots: list[Slot] = []
    for index, action in enumerate(ordered):
        kind = action.fields["actionType"].strip()
        sub = action.fields["subType"].strip()
        text = action.fields["description"].strip()
        person, team = action.number("personId"), action.number("teamId")

        def add(slot_kind: str, cause: str, name: str = "", found: Iterable[int] = ()) -> Slot:
            slot = Slot(
                action.number("actionNumber"),
                action.fields["period"],
                action.fields["clock"],
                slot_kind,
                cause,
                text,
                team,
                person,
                name,
                sorted(found),
            )
            slots.append(slot)
            return slot

        if kind == "Substitution":
            match = SUB_NAMES.fullmatch(text)
            if match is None:
                add("substitution", "unreadable")
            elif names.resolve(match[1], [team]) is None:
                found = names.frozen_candidates(match[1], [team])
                add("substitution", _name_cause(found), match[1], found)
        elif kind == "Jump Ball":
            match = JUMP.search(text)
            if match is None:
                blank = not text or text == CHALLENGE_STUB
                if not blank:
                    add("jump_ball", "unreadable")
                elif names.roster.get(person) != team:
                    add("jump_ball", "without_jumper")
                elif text or recovering_team(ordered, index, teams) is None:
                    slot = add("jump_ball", "challenge_stub" if text else "blank_d3_open")
                    slot.blocker = d3_blocker(ordered, index, teams)[0]
                continue
            if names.roster.get(person) != team:
                add("jump_ball", "without_jumper")
                continue
            others = [t for t in teams if t != team]
            if names.resolve(match[2], others) is None:
                found = names.frozen_candidates(match[2], others)
                add("jump_ball", f"lost_{_name_cause(found)}", match[2], found)
            if match[3] and names.resolve(match[3], teams) is None:
                found = names.frozen_candidates(match[3], teams)
                add("jump_ball", f"recovered_{_name_cause(found)}", match[3], found)
        elif (kind, sub) in DOUBLE_PAIRS:
            match = DOUBLE_NAMES.search(REFEREE.sub("", text))
            if match is None:
                add("double_foul", "unreadable")
                continue
            pair = [FOUL_COUNT.sub("", n).strip() for n in match[1].split(",")]
            ids = [names.resolve(n, teams) for n in pair]
            if len(ids) != 2 or None in ids or ids[0] == ids[1]:
                add("double_foul", "names_no_pair", ", ".join(pair))
    return slots


# --- liveData-free recovery -------------------------------------------------------------------


def _on_court_actor(action: Action) -> bool:
    kind = action.fields["actionType"].strip()
    if kind in ON_COURT_TYPES:
        return True
    if kind == "Foul":
        return not _technical(action.fields["subType"])
    # Steals and blocks are untyped rows that name their player.
    text = action.fields["description"]
    return not kind and ("STEAL" in text or "BLOCK" in text)


def _timelines(ordered: Sequence[Action], known: Mapping[int, int]) -> dict[int, list[Any]]:
    """Each player's known appearances: (index, period, 'act' | 'in' | 'out')."""
    out: dict[int, list[Any]] = defaultdict(list)
    for index, action in enumerate(ordered):
        period = action.fields["period"]
        person = action.number("personId")
        if action.fields["actionType"].strip() == "Substitution":
            out[person].append((index, period, "out"))
            incoming = known.get(action.number("actionNumber"))
            if incoming is not None:
                out[incoming].append((index, period, "in"))
        elif person and _on_court_actor(action):
            out[person].append((index, period, "act"))
    return out


def _around(events: Sequence[Any], index: int, period: str) -> tuple[str | None, str | None]:
    """A player's last appearance before ``index`` and first after it, within the period."""
    before = [kind for i, p, kind in events if p == period and i < index]
    after = [kind for i, p, kind in events if p == period and i > index]
    return (before[-1] if before else None), (after[0] if after else None)


def lineup_candidates(
    ordered: Sequence[Action], names: Resolver
) -> dict[int, tuple[set[int], list[str]]]:
    """Rule S1: feasible incoming players for each substitution the frozen fallback cannot name.

    Keys are action numbers; values the candidates left and the rules used. A substitution is
    recovered when exactly one candidate remains.
    """
    known: dict[int, int] = {}
    open_subs: dict[int, tuple[set[int], list[str]]] = {}
    position: dict[int, int] = {}
    for index, action in enumerate(ordered):
        if action.fields["actionType"].strip() != "Substitution":
            continue
        match = SUB_NAMES.fullmatch(action.fields["description"].strip())
        if match is None:
            continue
        team, number = action.number("teamId"), action.number("actionNumber")
        resolved = names.resolve(match[1], [team])
        if resolved is not None:
            known[number] = resolved
            continue
        pool, rules = names.pool(match[1], [team])
        if not pool:
            # S4: an unknown form can mean only a player of the team with no form at all.
            pool = {
                p
                for p, t in names.roster.items()
                if t == team and not names.season.forms.get(p) and not names.season.display.get(p)
            }
            rules = ["S4"]
        pool = {p for p in pool if names.minutes.get(p, 0) > 0 and p != action.number("personId")}
        open_subs[number] = (pool, rules)
        position[number] = index
    # Every pool is checked against the lineup evidence, a single candidate too: evidence that
    # he was on court leaves the substitution unresolved. Pools only shrink, so this ends.
    changed = True
    while changed:
        changed = False
        timeline = _timelines(ordered, known)
        for number, (pool, rules) in open_subs.items():
            index = position[number]
            period = ordered[index].fields["period"]
            kept = set()
            for person in pool:
                before, after = _around(timeline.get(person, []), index, period)
                if before not in ("act", "in") and after != "in":
                    kept.add(person)
            if kept != pool:
                open_subs[number] = (kept, rules if "S1" in rules else [*rules, "S1"])
                changed = True
            if len(kept) == 1 and known.get(number) not in kept:
                known[number] = next(iter(kept))
                changed = True
            elif len(kept) != 1 and number in known:
                del known[number]
                changed = True
    return open_subs


def on_court_possible(
    ordered: Sequence[Action], names: Resolver, index: int, candidates: Iterable[int]
) -> set[int]:
    """Rule J1: candidates whose own appearances allow them on court at ``index``."""
    timeline = _timelines(ordered, _resolved_entries(ordered, names))
    period = ordered[index].fields["period"]
    kept = set()
    for person in candidates:
        before, after = _around(timeline.get(person, []), index, period)
        if before != "out" and after != "in":
            kept.add(person)
    return kept


def _resolved_entries(ordered: Sequence[Action], names: Resolver) -> dict[int, int]:
    known: dict[int, int] = {}
    for action in ordered:
        if action.fields["actionType"].strip() != "Substitution":
            continue
        match = SUB_NAMES.fullmatch(action.fields["description"].strip())
        if match is not None:
            resolved = names.resolve(match[1], [action.number("teamId")])
            if resolved is not None:
                known[action.number("actionNumber")] = resolved
    return known


def double_pair(names: Resolver, pair: Sequence[str]) -> tuple[int, int] | None:
    """Rule F1: the two names, one per team, if exactly one assignment resolves both."""
    if len(pair) != 2 or len(names.teams) != 2:
        return None
    found = set()
    for first, second in (names.teams, names.teams[::-1]):
        one, _ = names.pool(pair[0], [first])
        two, _ = names.pool(pair[1], [second])
        if len(one) == 1 and len(two) == 1:
            found.add((next(iter(one)), next(iter(two))))
    return found.pop() if len(found) == 1 else None


def recover_slots(actions: Sequence[Action], names: Resolver, slots: Sequence[Slot]) -> None:
    """Apply the proposed rules to each slot in place (``recovered``, ``feasible``, ``rules``)."""
    ordered = sorted(actions, key=lambda a: a.number("actionId"))
    index_of = {
        a.number("actionNumber"): i for i, a in enumerate(ordered) if a.fields["actionType"]
    }
    subs = lineup_candidates(ordered, names) if any(s.kind == "substitution" for s in slots) else {}
    for slot in slots:
        index = index_of[slot.action_number]
        if slot.kind == "substitution" and slot.action_number in subs:
            pool, rules = subs[slot.action_number]
            slot.feasible, slot.rules = sorted(pool), rules
            if len(pool) == 1:
                slot.recovered = next(iter(pool))
        elif slot.kind == "jump_ball" and slot.cause in ("blank_d3_open", "challenge_stub"):
            label, blocking = d3_blocker(ordered, index, names.teams)
            rules = ["J4"] if slot.cause == "challenge_stub" else []
            if label == "resolved":
                slot.recovered, slot.rules = blocking.number("teamId"), [*rules, "D3"]
            else:
                implied = implied_teams(label, blocking, names.teams)
                slot.implied = implied
                rule = next((r for r in EXTENSIONS if r in implied), None)
                if rule is not None:
                    slot.recovered, slot.rules = implied[rule], [*rules, rule]
            slot.recovered_team_only = slot.recovered is not None
        elif slot.kind == "jump_ball" and slot.cause.startswith(("lost_", "recovered_")):
            lost = slot.cause.startswith("lost_")
            teams = [t for t in names.teams if t != slot.team] if lost else names.teams
            pool, rules = names.pool(slot.name, teams)
            kept = on_court_possible(ordered, names, index, pool)
            if kept != pool:
                rules = [*rules, "J1"]
            if not lost and len(kept) > 1:
                d3 = recovering_team(ordered, index, names.teams)
                same = {p for p in kept if names.roster.get(p) == d3}
                if d3 is not None and same and same != kept:
                    kept, rules = same, [*rules, "J2"]
            slot.feasible, slot.rules = sorted(kept), rules
            if len(kept) == 1:
                slot.recovered = next(iter(kept))
            elif not lost and kept and len({names.roster[p] for p in kept}) == 1:
                slot.recovered, slot.recovered_team_only = names.roster[min(kept)], True
                slot.rules = [*rules, "J3"]
        elif slot.kind == "double_foul":
            pair = double_pair(names, slot.name.split(", ")) if slot.name else None
            if pair is not None:
                slot.feasible, slot.rules, slot.recovered = list(pair), ["F1"], pair[1]
            elif "TECHNICAL" in slot.text.upper():
                # F2: no second party, as the liveData builds record double technicals.
                slot.rules, slot.recovered = ["F2"], 0


# --- simulation -------------------------------------------------------------------------------


@dataclass
class Repairs:
    """What the proposed rules supply for one game's unresolved slots."""

    names: dict[tuple[int, str], int] = field(default_factory=dict)  # (action, folded name)
    jumps: dict[int, int] = field(default_factory=dict)  # blank jump ball -> team (0: none)
    stubs: set[int] = field(default_factory=set)  # J4 jump balls to read as blank
    no_pair: set[int] = field(default_factory=set)  # F2 double technicals left without a pair


def game_repairs(actions: Sequence[Action], names: Resolver, trial: int | None = None) -> Repairs:
    """The repairs for one game's slots.

    ``trial`` (0 or 1) also fills each jump-ball slot the rules leave open with the game's
    first or second team (``names.teams``), to measure whether the choice is material: a game
    accepted under both trials with identical tables does not depend on it.
    """
    slots = game_slots(actions, names)
    recover_slots(actions, names, slots)
    out = Repairs()
    for slot in slots:
        number = slot.action_number
        if slot.recovered is None and trial is not None and slot.kind == "jump_ball":
            team = names.teams[trial]
            if slot.cause in ("blank_d3_open", "challenge_stub"):
                out.jumps[number] = team
                if slot.cause == "challenge_stub":
                    out.stubs.add(number)
            elif slot.cause.startswith("recovered_"):
                pool = slot.feasible or slot.candidates
                same = sorted(p for p in pool if names.roster.get(p) == team)
                if same:
                    out.names[(number, fold(slot.name))] = same[0]
            continue
        if slot.recovered is None:
            continue
        if slot.kind == "jump_ball" and slot.cause in ("blank_d3_open", "challenge_stub"):
            out.jumps[number] = slot.recovered
            if slot.cause == "challenge_stub":
                out.stubs.add(number)
        elif slot.kind == "jump_ball" and slot.recovered_team_only:
            # J3 writes the team only; the frozen code needs a player, so the simulation takes
            # one of the team's candidates. Possession reads the team. The actor table differs.
            out.names[(number, fold(slot.name))] = min(slot.feasible)
        elif slot.kind == "double_foul" and "F2" in slot.rules:
            out.no_pair.add(number)
        elif slot.kind == "double_foul":
            for name, person in zip(slot.name.split(", "), slot.feasible, strict=True):
                out.names[(number, fold(name))] = person
        else:
            out.names[(number, fold(slot.name))] = slot.recovered
    return out


def _archives(snapshot: Path, year: int) -> dict[str, dict[str, list[Action]]]:
    from bil.data.pilot_v3_events import v3_actions

    return {s: v3_actions(snapshot / f"nbastatsv3{s}_{year}.tar.xz") for s in ("", "_po")}


def _boxes(snapshot: Path) -> tuple[Any, Any]:
    import duckdb

    from bil.data.pilot_inputs import box_scores

    with duckdb.connect() as connection:
        return box_scores(connection, snapshot)


def precompute_repairs(
    snapshot: Path, conditional: bool, trial: int | None = None
) -> dict[str, Repairs]:
    """Each game's repairs, keyed by game ID. Reads V3 and the box logs only."""
    from bil.data.pilot_sources import load_snapshot
    from bil.data.pilot_v3_native import name_forms

    year = int(load_snapshot(snapshot, conditional=conditional)["season_start_year"])
    archives = _archives(snapshot, year)
    season = season_names(list(archives.values()))
    games, players = _boxes(snapshot)
    out: dict[str, Repairs] = {}
    for actions in archives.values():
        frozen = name_forms(a for game in actions.values() for a in game)
        for game_id, game in actions.items():
            if game_id not in games:
                continue
            roster = {p: box.team_id for p, box in players[game_id].items()}
            minutes = {p: box.minutes_ms for p, box in players[game_id].items()}
            out[game_id] = game_repairs(game, Resolver(frozen, season, roster, minutes), trial)
    return out


def _prepared(actions: Sequence[Action], repairs: Repairs) -> list[Action]:
    """The actions the frozen ``live_from_v3`` reads: J4 stubs blanked, F2 pairs hidden.

    ``rebuild_game`` still reads the original actions, so an F2 double technical keeps its
    type and simply finds no second party, as in the liveData builds.
    """
    out = []
    for action in actions:
        number, kind = action.number("actionNumber"), action.fields["actionType"].strip()
        if number in repairs.stubs and kind == "Jump Ball":
            action = Action(action.line, {**action.fields, "description": ""})
        elif number in repairs.no_pair and kind == "Foul":
            action = Action(action.line, {**action.fields, "subType": "F2"})
        out.append(action)
    return out


@contextmanager
def with_repairs(repairs: Mapping[str, Repairs]) -> Iterator[None]:
    """Supply the proposed rules' answers to the frozen ``live_from_v3`` (simulation only).

    The frozen function still resolves every name first; a repair is used only where it fails.
    A game the build passes to ``live_from_v3`` without precomputed repairs, or a list of actions
    the patched ``v3_actions`` did not load, raises: the simulation never falls back silently.
    """
    from bil.data import pilot_v3_native, pilot_v3_r4

    current: list[Repairs] = [Repairs()]
    game_of: dict[int, str] = {}
    load, live_from_v3, frozen_team = (
        pilot_v3_r4.v3_actions,
        pilot_v3_native.live_from_v3,
        pilot_v3_native.recovering_team,
    )

    def recorded(path: Path) -> dict[str, list[Action]]:
        loaded = load(path)
        game_of.clear()
        game_of.update({id(actions): game_id for game_id, actions in loaded.items()})
        return loaded

    class Names(_Names):
        def resolve(self, name: str, teams: Sequence[int], number: int) -> int:
            try:
                return super().resolve(name, teams, number)
            except GameIssue:
                hit = current[0].names.get((number, fold(name)))
                if hit is None or self.team_of.get(hit) not in teams:
                    raise
                return hit

    def team(ordered: Sequence[Action], index: int, teams: Sequence[int]) -> int | None:
        found = frozen_team(ordered, index, teams)
        return (
            found
            if found is not None
            else current[0].jumps.get(ordered[index].number("actionNumber"))
        )

    def live(
        actions: Sequence[Action],
        forms: Mapping[int, set[str]],
        roster: Mapping[int, int],
        blank_jumps: bool = False,
    ) -> list[Action]:
        game_id = game_of.get(id(actions))
        if game_id is None:
            raise RuntimeError("live_from_v3 got actions that v3_actions did not load")
        if game_id not in repairs:
            raise RuntimeError(f"no precomputed repairs for game {game_id}")
        current[0] = repairs[game_id]
        try:
            return live_from_v3(_prepared(actions, current[0]), forms, roster, blank_jumps)
        finally:
            current[0] = Repairs()

    with (
        mock.patch.object(pilot_v3_r4, "v3_actions", recorded),
        mock.patch.object(pilot_v3_r4, "live_from_v3", live),
        mock.patch.object(pilot_v3_native, "_Names", Names),
        mock.patch.object(pilot_v3_native, "recovering_team", team),
    ):
        yield


# --- classification -----------------------------------------------------------------------


@dataclass
class Reference:
    """What the unchanged liveData build recorded. Read to measure agreement only."""

    accepted: dict[str, bool] = field(default_factory=dict)
    reason: dict[str, str | None] = field(default_factory=dict)
    incoming: dict[tuple[str, int], int] = field(default_factory=dict)
    jump_team: dict[tuple[str, int], int] = field(default_factory=dict)
    jump_players: dict[tuple[str, int], tuple[int, int, int]] = field(default_factory=dict)
    double: dict[tuple[str, int], tuple[int, int]] = field(default_factory=dict)


def load_reference(connection: Any, build: Path) -> Reference:
    ref = Reference()
    for game_id, accepted, reason in connection.execute(
        "SELECT game_id, accepted, reason FROM read_parquet(?)",
        [str(build / "game_review.parquet")],
    ).fetchall():
        ref.accepted[game_id] = bool(accepted)
        ref.reason[game_id] = reason
    rows = connection.execute(
        """
        SELECT e.game_id, e.kind, e.source_event_id, a.slot, a.player_id, a.team_id,
            a.raw_actor_id
        FROM read_parquet(?) e JOIN read_parquet(?) a USING (game_id, seq)
        WHERE e.kind IN ('substitution', 'jump_ball', 'foul')
        """,
        [str(build / "event.parquet"), str(build / "event_actor.parquet")],
    ).fetchall()
    jumps: dict[tuple[str, int], list[int]] = defaultdict(lambda: [0, 0, 0])
    fouls: dict[tuple[str, int], list[int]] = defaultdict(lambda: [0, 0])
    for game_id, kind, number, slot, player, team, raw in rows:
        key = (game_id, int(number))
        player_id = int(player) if player and player.isdigit() else 0
        if kind == "jump_ball" and slot == 3 and not player and raw and raw.isdigit():
            team = raw  # a team recovery: the actor is the team itself
        if kind == "substitution" and slot == 2 and player_id:
            ref.incoming[key] = player_id
        elif kind == "jump_ball":
            if slot == 3 and team:
                ref.jump_team[key] = int(team)
            if 1 <= slot <= 3:
                jumps[key][slot - 1] = player_id
        elif kind == "foul" and slot in (1, 2):
            fouls[key][slot - 1] = player_id
    ref.jump_players = {k: (v[0], v[1], v[2]) for k, v in jumps.items()}
    ref.double = {k: (v[0], v[1]) for k, v in fouls.items()}
    return ref


def _check(slot: Slot, game_id: str, ref: Reference) -> None:
    """Record what liveData has for this slot, and whether the recovered value agrees."""
    key = (game_id, slot.action_number)
    if key not in ref.jump_players and key not in ref.incoming and key not in ref.double:
        return
    if slot.kind == "substitution":
        slot.reference = ref.incoming.get(key)
    elif slot.kind == "jump_ball" and (slot.recovered_team_only or slot.cause.startswith("blank")):
        slot.reference = ref.jump_team.get(key, 0)
    elif slot.kind == "jump_ball" and slot.cause.startswith("challenge"):
        slot.reference = ref.jump_team.get(key, 0)
    elif slot.kind == "jump_ball":
        players = ref.jump_players.get(key, (0, 0, 0))
        slot.reference = players[1] if slot.cause.startswith("lost_") else players[2]
    elif slot.kind == "double_foul":
        slot.reference = sorted(ref.double.get(key, (0, 0)))
        if "F2" in slot.rules:
            slot.agrees = 0 in slot.reference  # liveData too records no second party
        elif slot.recovered is not None:
            slot.agrees = sorted(slot.feasible) == slot.reference
        return
    if slot.recovered is not None and slot.reference is not None:
        slot.agrees = slot.recovered == slot.reference


def classify_season(
    snapshot: Path, build: Path, reference: Path | None, conditional: bool
) -> dict[str, Any]:
    """Every rejected game of the fallback build, classed and tested for recovery."""
    import duckdb

    from bil.data.pilot_sources import load_snapshot
    from bil.data.pilot_v3_native import name_forms

    year = int(load_snapshot(snapshot, conditional=conditional)["season_start_year"])
    with duckdb.connect() as connection:
        reviews = connection.execute(
            "SELECT game_id, season_type, accepted, reason FROM read_parquet(?) ORDER BY game_id",
            [str(build / "game_review.parquet")],
        ).fetchall()
        details = dict(
            connection.execute(
                "SELECT game_id, detail FROM read_parquet(?) WHERE severity = 'quarantine'",
                [str(build / "quality_issue.parquet")],
            ).fetchall()
        )
        ref = load_reference(connection, reference) if reference else Reference()
    games, players = _boxes(snapshot)
    archives = _archives(snapshot, year)
    season = season_names(list(archives.values()))

    jump_eval: Counter[str] = Counter()
    slot_records: dict[str, list[Slot]] = {}
    rejected = {row[0] for row in reviews if not row[2]}
    for actions in archives.values():
        frozen = name_forms(a for game in actions.values() for a in game)
        for game_id in sorted(actions):
            if game_id not in games:
                continue
            roster = {p: box.team_id for p, box in players[game_id].items()}
            if reference:
                evaluate_jumps(
                    game_id, actions[game_id], sorted(set(roster.values())), ref, jump_eval
                )
            if game_id in rejected:
                minutes = {p: box.minutes_ms for p, box in players[game_id].items()}
                names = Resolver(frozen, season, roster, minutes)
                slots = game_slots(actions[game_id], names)
                recover_slots(actions[game_id], names, slots)
                for slot in slots:
                    _check(slot, game_id, ref)
                slot_records[game_id] = slots

    out_games = []
    for game_id, season_type, accepted, reason in reviews:
        if accepted:
            continue
        slots = slot_records.get(game_id, []) if reason == SLOT_FAILURE else []
        record: dict[str, Any] = {
            "game_id": game_id,
            "season_type": season_type,
            "first_check": reason,
            "first_detail": details.get(game_id),
            "livedata_accepted": ref.accepted.get(game_id) if reference else None,
            "livedata_reason": ref.reason.get(game_id) if reference else None,
            "slots": [asdict(s) for s in slots],
        }
        record["root_cause"] = root_cause(record)
        record["recovery"] = recovery_class(record)
        out_games.append(record)

    def by_type(rows: Iterable[Any]) -> dict[str, int]:
        return dict(sorted(Counter(r[1] for r in rows).items()))

    return {
        "season_start_year": year,
        "expected": by_type(reviews),
        "accepted": by_type(r for r in reviews if r[2]),
        "livedata_accepted": by_type(r for r in reviews if ref.accepted.get(r[0]) is True),
        "fallback_only_accepted": by_type(
            r for r in reviews if r[2] and ref.accepted.get(r[0]) is False
        ),
        "jump_extension_agreement": dict(sorted(jump_eval.items())),
        "games": out_games,
    }


def evaluate_jumps(
    game_id: str,
    actions: Sequence[Action],
    teams: Sequence[int],
    ref: Reference,
    counter: Counter[str],
) -> None:
    """Agreement of D3 and each candidate extension with liveData, over every jump ball.

    A jump ball liveData records without a recovering team counts against every rule.
    """
    ordered = sorted(actions, key=lambda a: a.number("actionId"))
    for index, action in enumerate(ordered):
        if action.fields["actionType"].strip() != "Jump Ball":
            continue
        key = (game_id, action.number("actionNumber"))
        if key not in ref.jump_players:
            continue  # the liveData build did not accept the game
        truth = ref.jump_team.get(key, 0)
        label, blocking = d3_blocker(ordered, index, teams)
        if label == "resolved":
            counter[f"D3:{'agree' if blocking.number('teamId') == truth else 'disagree'}"] += 1
            continue
        implied = implied_teams(label, blocking, teams)
        if not implied:
            counter[f"open:{label}:{'no_team' if not truth else 'team'}"] += 1
        for rule, team in implied.items():
            counter[f"{rule}:{label}:{'agree' if team == truth else 'disagree'}"] += 1


ROOT_CAUSES = {
    "player_minutes_mismatch": "substitution_timing_minutes",
    "player_plus_minus_mismatch": "same_clock_score_credit",
    "unresolved_starters": "period_start_lineup",
    "parser_error": "event_order_parser",
    "unsupported_reorder": "event_order_clock",
    "v3_period_score_mismatch": "upstream_v3_period_score",
    "v3_box_final_mismatch": "upstream_v3_final_score",
    "v3_unmapped_action": "unmapped_v3_action",
    "v3_heave_unresolved": "heave_team_name",
    "unknown_possession_offense": "possession_ownership",
}


def root_cause(record: Mapping[str, Any]) -> str:
    """The event-level root cause of a rejection."""
    check = str(record["first_check"])
    if check != SLOT_FAILURE:
        return ROOT_CAUSES.get(check, check)
    kinds = {f"{s['kind']}:{s['cause']}" for s in record["slots"]}
    families = {k.split(":", 1)[0] for k in kinds}
    if families == {"substitution"}:
        return "substitution_name"
    if kinds <= {"jump_ball:blank_d3_open", "jump_ball:challenge_stub"}:
        return "blank_jump_ball"
    if families == {"jump_ball"}:
        return "jump_ball_name"
    if families == {"double_foul"}:
        return "double_foul_names"
    return "mixed:" + "+".join(sorted(families))


def recovery_class(record: Mapping[str, Any]) -> str:
    """How far the proposed liveData-free rules go for one rejected game.

    - ``shared``: the liveData build rejects the game too, so no slot repair admits it;
    - ``slots_recovered``: the rules recover every slot (whether the game then passes every
      hard check is what ``simulate`` measures);
    - ``slots_partial`` or ``slots_open``: some, or none, of the slots recovered;
    - ``livedata_evidence``: a non-slot check that only liveData evidence passed.
    """
    if record.get("livedata_accepted") is False:
        return "shared"
    if record["first_check"] != SLOT_FAILURE:
        return "livedata_evidence" if record.get("livedata_accepted") else "no_reference"
    slots = record["slots"]
    done = sum(s["recovered"] is not None for s in slots)
    if slots and done == len(slots):
        return "slots_recovered"
    return "slots_partial" if done else "slots_open"


# --- comparison -----------------------------------------------------------------------------

# Each compared table: its columns and the rows compared. The actor rows compared are those of
# substitutions and jump balls, the slots the rules repair. Other actor rows differ by design:
# V3 has no fouled player (v3-native-slots-development.md), so whole actor tables never match.
TABLES = {
    "event": (
        "seq, period, remaining_ms, elapsed_ms, kind, team_id, home_delta, away_delta, "
        "source_event_id",
        "read_parquet(?)",
    ),
    "substitution_actor": (
        "seq, slot, role, player_id, team_id, raw_actor_id",
        "(SELECT a.* FROM read_parquet(?) a JOIN read_parquet(?) e USING (game_id, seq) "
        "WHERE e.kind = 'substitution')",
    ),
    "jump_ball_actor": (
        "seq, slot, role, player_id, team_id, raw_actor_id",
        "(SELECT a.* FROM read_parquet(?) a JOIN read_parquet(?) e USING (game_id, seq) "
        "WHERE e.kind = 'jump_ball')",
    ),
    "possession": (
        "possession_seq, period, start_seq, end_seq, offense_team_id, defense_team_id, "
        "end_reason, status",
        "read_parquet(?)",
    ),
    "stint": (
        "stint_seq, period, start_seq, end_seq, start_elapsed_ms, end_elapsed_ms, "
        "home_lineup_id, away_lineup_id",
        "read_parquet(?)",
    ),
}


def _digests(connection: Any, build: Path, table: str) -> dict[str, str]:
    """Each game's digest of one table's rows, over the compared columns."""
    columns, source = TABLES[table]
    actor = table.endswith("_actor")
    files = [build / "event_actor.parquet", build / "event.parquet"] if actor else []
    return dict(
        connection.execute(
            f"SELECT game_id, md5(string_agg(row_text, '|' ORDER BY row_text)) "
            f"FROM (SELECT game_id, CAST(ROW({columns}) AS VARCHAR) AS row_text "
            f"FROM {source}) GROUP BY game_id",
            [str(f) for f in files or [build / f"{table}.parquet"]],
        ).fetchall()
    )


def _accepted(connection: Any, build: Path) -> dict[str, bool]:
    return {
        game_id: bool(accepted)
        for game_id, accepted in connection.execute(
            "SELECT game_id, accepted FROM read_parquet(?)", [str(build / "game_review.parquet")]
        ).fetchall()
    }


def compare_builds(first: Path, second: Path) -> dict[str, Any]:
    """Per table, the games both builds accept whose rows are identical, and those that differ."""
    import duckdb

    with duckdb.connect() as connection:
        a, b = _accepted(connection, first), _accepted(connection, second)
        both = sorted(g for g in a if a[g] and b.get(g))
        out: dict[str, Any] = {"games_accepted_by_both": len(both)}
        for table in TABLES:
            one, two = _digests(connection, first, table), _digests(connection, second, table)
            differ = [g for g in both if one.get(g) != two.get(g)]
            out[table] = {"identical": len(both) - len(differ), "differ": differ}
    return out


LINEUP_TABLES = ("possession", "stint")


def trial_outcomes(base: Path, first: Path, second: Path, reference: Path) -> dict[str, Any]:
    """For each game the simulation rejects: does filling its open jump balls matter?

    ``first`` and ``second`` are ``simulate --trial 0`` and ``--trial 1``. A game both accept
    with identical possession and stint tables does not depend on the choice (``immaterial``);
    one that exactly one accepts is chosen by the hard checks (``checks_select``). Where the
    liveData build accepts the game, the label says whether the immaterial or selected output
    matches it, or for ``both_accept_differ`` whether either trial does.
    """
    import duckdb

    with duckdb.connect() as connection:
        accepted = [_accepted(connection, b) for b in (base, first, second, reference)]
        digests = [
            {t: _digests(connection, b, t) for t in LINEUP_TABLES}
            for b in (first, second, reference)
        ]
        kinds = dict(
            connection.execute(
                "SELECT game_id, season_type FROM read_parquet(?)",
                [str(base / "game_review.parquet")],
            ).fetchall()
        )

    def same(game: str, i: int, j: int) -> bool:
        return all(digests[i][t].get(game) == digests[j][t].get(game) for t in LINEUP_TABLES)

    out: Counter[str] = Counter()
    games: dict[str, str] = {}
    for game in sorted(accepted[0]):
        if accepted[0][game]:
            continue
        ok = (accepted[1].get(game, False), accepted[2].get(game, False))
        live = accepted[3].get(game, False)
        if ok == (True, True):
            if same(game, 0, 1):
                label = "immaterial"
                if live:
                    label += ":matches_livedata" if same(game, 0, 2) else ":differs_from_livedata"
            else:
                label = "both_accept_differ"
                if live:
                    hits = same(game, 0, 2) or same(game, 1, 2)
                    label += ":one_matches_livedata" if hits else ":neither_matches_livedata"
        elif True in ok:
            label = "checks_select"
            if live:
                chosen = 0 if ok[0] else 1
                label += ":matches_livedata" if same(game, chosen, 2) else ":differs_from_livedata"
        else:
            label = "neither"
        out[f"{kinds[game]}|{label}"] += 1
        games[game] = label
    return {"outcomes": dict(sorted(out.items())), "games": games}


# --- report ---------------------------------------------------------------------------------

SEASONS = ("2023-24", "2024-25", "2025-26")
FLOOR = 0.97  # ADR-0022 / R2: accepted share of each season type's expected games


def floor_games(expected: int) -> int:
    """The fewest accepted games that meet the 97% floor."""
    return -(-expected * 97 // 100)


# Proposed repairs, grouped as the research note ranks them. D3 is frozen revision-4 behaviour,
# not a repair, so a J4 stub that D3 then assigns counts for J4 alone.
RULE_FAMILIES = {
    "S0": "S0",
    "S1": "S1",
    "S2": "S2/S3/S4",
    "S3": "S2/S3/S4",
    "S4": "S2/S3/S4",
    "J1": "J1/J2",
    "J2": "J1/J2",
    "J3": "J3",
    "J4": "J4",
    "E3": "E3/E6",
    "E6": "E3/E6",
    "E4": "E4",
    "E7": "E7",
    "F1": "F1/F2",
    "F2": "F1/F2",
}
# Rule sets that would weaken a limit, tested on the material games (none is adopted).
WEAKENING_SETS = {"E2": ("E2",), "E2+E8": ("E2", "E8"), "E1+E2+E8": ("E1", "E2", "E8")}


def _material(label: str) -> bool:
    return label.startswith("both_accept_differ")


def stage_counts(
    classified: Mapping[str, Any],
    simulated: Sequence[tuple[str, str, bool, str]],
    outcome: Mapping[str, str],
    live: Mapping[str, tuple[bool, str | None]],
) -> dict[str, dict[str, Any]]:
    """Per season type: the ceiling arithmetic and how the games the rules leave are split."""
    out: dict[str, dict[str, Any]] = {}
    for kind, expected in classified["expected"].items():
        rows = [r for r in simulated if r[1] == kind]
        rules = sum(1 for r in rows if r[2])
        rejected = [r for r in rows if not r[2]]
        immaterial = sum(1 for r in rejected if outcome.get(r[0], "").startswith("immaterial"))
        left = [r for r in rejected if not outcome.get(r[0], "").startswith("immaterial")]
        material = sum(1 for r in left if _material(outcome.get(r[0], "")))
        shared = sum(1 for r in left if not _material(outcome.get(r[0], "")) and not live[r[0]][0])
        floor = floor_games(expected)
        out[kind] = {
            "expected": expected,
            "floor_games": floor,
            "frozen_fallback": classified["accepted"].get(kind, 0),
            "livedata_build": classified["livedata_accepted"].get(kind, 0),
            "rules": rules,
            "rules_plus_immaterial": rules + immaterial,
            "margin_rules_plus_immaterial": rules + immaterial - floor,
            "material": material,
            "oracle_upper_bound": rules + immaterial + material,
            "shared_with_livedata": shared,
            "livedata_only_evidence": len(left) - material - shared,
            "rules_accept_livedata_rejects": sorted(
                f"{r[0]}|{live[r[0]][1]}" for r in rows if r[2] and not live[r[0]][0]
            ),
            "residual_after_rules_plus_immaterial": _count(
                f"{r[3]}|{outcome.get(r[0], '')}" for r in left
            ),
        }
    return out


def rule_families(
    games: Sequence[Mapping[str, Any]], accepted: Mapping[str, bool]
) -> dict[str, dict[str, int]]:
    """Games the frozen fallback rejects and the rules recover, by the rule families they use.

    ``games`` counts every game using the family; ``alone`` the games that need only it.
    """
    used: Counter[str] = Counter()
    alone: Counter[str] = Counter()
    for game in games:
        if not accepted.get(game["game_id"]):
            continue
        families = {
            RULE_FAMILIES[r] for s in game["slots"] for r in s["rules"] if r in RULE_FAMILIES
        }
        used.update(families)
        if len(families) == 1:
            alone.update(families)
    return {f: {"games": used[f], "alone": alone[f]} for f in sorted(used)}


def weakening_candidates(
    games: Sequence[Mapping[str, Any]], outcome: Mapping[str, str]
) -> dict[str, dict[str, Any]]:
    """Per rule set and season type: material games whose every open slot the set would fill.

    ``agree`` counts those games where every filled slot matches the team liveData records.
    """
    out: dict[str, dict[str, Any]] = {}
    for name, rules in WEAKENING_SETS.items():
        filled: Counter[str] = Counter()
        agree: Counter[str] = Counter()
        for game in games:
            if not _material(outcome.get(game["game_id"], "")):
                continue
            open_slots = [s for s in game["slots"] if s["recovered"] is None]
            teams = [
                next((s["implied"][r] for r in rules if r in s["implied"]), None)
                for s in open_slots
            ]
            if not open_slots or None in teams:
                continue
            filled[game["season_type"]] += 1
            if all(t == s["reference"] for t, s in zip(teams, open_slots, strict=True)):
                agree[game["season_type"]] += 1
        out[name] = {"games": dict(sorted(filled.items())), "agree": dict(sorted(agree.items()))}
    return out


def open_jump_games(run: Path, season: str, games: Iterable[str]) -> dict[str, dict[str, Any]]:
    """Per season type: what the open jump balls of ``games`` change between the two trials.

    Trials are compared symmetrically via ``FULL OUTER JOIN`` on ``(game_id, start_seq)`` across
    all possession content columns (``period``, ``end_seq``, ``offense_team_id``,
    ``defense_team_id``, ``end_reason``, ``status``). A row is *affected* when it exists in only
    one trial or differs on any compared column. Identical rows that already have
    ``status = 'unresolved'`` are counted separately as ``existing_unresolved``. Stints are
    compared symmetrically over ``period``, ``end_seq``, ``start_elapsed_ms``,
    ``end_elapsed_ms``, ``home_lineup_id`` and ``away_lineup_id``.
    """
    import duckdb

    wanted = sorted(games)
    first, second = run / f"{season}-trial0", run / f"{season}-trial1"
    out: dict[str, dict[str, Any]] = {}
    if not wanted:
        return out
    with duckdb.connect() as connection:
        rows = connection.execute(
            """WITH a AS (SELECT game_id, period, start_seq, end_seq, offense_team_id,
                                 defense_team_id, end_reason, status
                          FROM read_parquet(?) WHERE game_id IN (SELECT unnest(?::VARCHAR[]))),
                    b AS (SELECT game_id, period, start_seq, end_seq, offense_team_id,
                                 defense_team_id, end_reason, status
                          FROM read_parquet(?) WHERE game_id IN (SELECT unnest(?::VARCHAR[]))),
                    pj AS (SELECT coalesce(a.game_id, b.game_id) AS game_id,
                                  (a.start_seq IS NULL OR b.start_seq IS NULL
                                      OR a.period IS DISTINCT FROM b.period
                                      OR a.end_seq IS DISTINCT FROM b.end_seq
                                      OR a.offense_team_id IS DISTINCT FROM b.offense_team_id
                                      OR a.defense_team_id IS DISTINCT FROM b.defense_team_id
                                      OR a.end_reason IS DISTINCT FROM b.end_reason
                                      OR a.status IS DISTINCT FROM b.status) AS diff,
                                  (a.status = 'unresolved' AND b.status = 'unresolved')
                                      AS both_unresolved
                           FROM a FULL OUTER JOIN b
                             ON a.game_id = b.game_id AND a.start_seq = b.start_seq),
                    p AS (SELECT game_id, count(*) AS possessions,
                                 count(*) FILTER (WHERE diff) AS affected,
                                 count(*) FILTER (WHERE NOT diff AND both_unresolved)
                                     AS existing_unresolved
                          FROM pj GROUP BY 1),
                    s0 AS (SELECT game_id, period, start_seq, end_seq, start_elapsed_ms,
                                  end_elapsed_ms, home_lineup_id, away_lineup_id
                           FROM read_parquet(?) WHERE game_id IN (SELECT unnest(?::VARCHAR[]))),
                    s1 AS (SELECT game_id, period, start_seq, end_seq, start_elapsed_ms,
                                  end_elapsed_ms, home_lineup_id, away_lineup_id
                           FROM read_parquet(?) WHERE game_id IN (SELECT unnest(?::VARCHAR[]))),
                    s AS (SELECT coalesce(s0.game_id, s1.game_id) AS game_id,
                                 count(*) FILTER (WHERE s0.start_seq IS NULL
                                     OR s1.start_seq IS NULL
                                     OR s0.period IS DISTINCT FROM s1.period
                                     OR s0.end_seq IS DISTINCT FROM s1.end_seq
                                     OR s0.start_elapsed_ms IS DISTINCT FROM s1.start_elapsed_ms
                                     OR s0.end_elapsed_ms IS DISTINCT FROM s1.end_elapsed_ms
                                     OR s0.home_lineup_id IS DISTINCT FROM s1.home_lineup_id
                                     OR s0.away_lineup_id IS DISTINCT FROM s1.away_lineup_id)
                                     AS stints
                          FROM s0 FULL OUTER JOIN s1
                            ON s0.game_id = s1.game_id AND s0.start_seq = s1.start_seq
                          GROUP BY 1)
               SELECT r.season_type, p.game_id, p.possessions, p.affected,
                      p.existing_unresolved, coalesce(s.stints, 0)
               FROM p JOIN read_parquet(?) r USING (game_id) LEFT JOIN s USING (game_id)
               ORDER BY 1, 2""",
            [
                str(first / "possession.parquet"),
                wanted,
                str(second / "possession.parquet"),
                wanted,
                str(first / "stint.parquet"),
                wanted,
                str(second / "stint.parquet"),
                wanted,
                str(first / "game_review.parquet"),
            ],
        ).fetchall()
    for kind, game, possessions, affected, existing_unresolved, stints in rows:
        stage = out.setdefault(
            kind,
            {
                "games": 0,
                "possessions": 0,
                "affected_possessions": 0,
                "existing_unresolved": 0,
                "stints_differ": 0,
            },
        )
        stage["games"] += 1
        stage["possessions"] += possessions
        stage["affected_possessions"] += affected
        stage["existing_unresolved"] += existing_unresolved
        stage["stints_differ"] += stints
        stage.setdefault("by_game", {})[game] = [possessions, affected, existing_unresolved]
    return out


def mark_unresolved(
    stage: Mapping[str, Any],
    simulated: Mapping[str, Any],
    material: Mapping[str, Any],
    immaterial: Mapping[str, Any],
) -> dict[str, Any]:
    """The option of accepting open-jump games with their affected possessions unresolved.

    Includes both newly affected possessions and untouched pre-existing ``unresolved``
    possessions in added immaterial and material games. ``all``: every material game.
    ``needed``: the fewest material games, those contributing the fewest unresolved
    possessions (affected + pre-existing), that reach the floor.
    """
    bad = simulated.get("unresolved", 0) + immaterial.get("existing_unresolved", 0)
    total = simulated.get("possessions", 0) + immaterial.get("possessions", 0)
    by_game = material.get("by_game", {})
    need = max(0, stage["floor_games"] - stage["rules_plus_immaterial"])

    def game_bad(entry: Sequence[int]) -> int:
        return entry[1] + (entry[2] if len(entry) > 2 else 0)

    taken = sorted(by_game.items(), key=lambda kv: (game_bad(kv[1]), kv[0]))[:need]

    def share(extra_bad: int, extra_total: int) -> float:
        whole = total + extra_total
        return round((bad + extra_bad) / whole, 6) if whole else 0.0

    return {
        "accepted_all": stage["rules_plus_immaterial"] + len(by_game),
        "unresolved_share_all": share(
            sum(game_bad(v) for v in by_game.values()), sum(v[0] for v in by_game.values())
        ),
        "games_needed": need,
        "unresolved_share_needed": share(
            sum(game_bad(v) for _, v in taken), sum(v[0] for _, v in taken)
        ),
        "limit": 0.001,
    }


def blank_slot_agreement(slots: Iterable[Mapping[str, Any]]) -> dict[str, int]:
    """Agreement with liveData where an adopted rule actually filled a slot."""
    return _count(
        f"{s['kind']}|{s['rules'][-1]}|"
        f"{'no_reference' if s['agrees'] is None else 'agree' if s['agrees'] else 'disagree'}"
        for s in slots
        if s["recovered"] is not None and s["rules"]
    )


def season_report(run: Path, season: str) -> dict[str, Any]:
    """The counts for one season, from the files ``classify``, ``trials`` and ``compare`` wrote."""
    import duckdb

    classified = json.loads((run / f"{season}-classify.json").read_text())
    trials = json.loads((run / f"{season}-trials.json").read_text())
    with duckdb.connect() as connection:
        simulated = connection.execute(
            "SELECT game_id, season_type, accepted, reason FROM read_parquet(?) ORDER BY game_id",
            [str(run / f"{season}-simulate" / "game_review.parquet")],
        ).fetchall()
        live = {
            g: (bool(ok), why)
            for g, ok, why in connection.execute(
                "SELECT game_id, accepted, reason FROM read_parquet(?)",
                [str(run / f"{season}-livedata" / "game_review.parquet")],
            ).fetchall()
        }
    games = classified["games"]
    outcome = trials["games"]
    slots = [s for g in games for s in g["slots"]]
    accepted = {g: bool(ok) for g, _, ok, _ in simulated}
    out = {
        "by_season_type": stage_counts(classified, simulated, outcome, live),
        "taxonomy": _count(
            f"{g['season_type']}|{g['first_check']}|{g['root_cause']}|{g['recovery']}"
            for g in games
        ),
        "slots": _count(
            f"{s['kind']}|{s['cause']}|{'+'.join(s['rules']) or '-'}|"
            f"{'recovered' if s['recovered'] is not None else 'open'}|agrees={s['agrees']}"
            for s in slots
        ),
        "blank_jump_blockers": _count(
            f"{s['blocker']}|{'+'.join(s['rules']) or 'open'}"
            for s in slots
            if s["cause"] in ("blank_d3_open", "challenge_stub")
        ),
        "rule_slot_agreement": blank_slot_agreement(slots),
        "rule_families": rule_families(games, accepted),
        "weakening_candidates": weakening_candidates(games, outcome),
        "jump_extension_agreement": classified["jump_extension_agreement"],
        "trials": trials["outcomes"],
        "compare_frozen_fallback_vs_livedata": _compare_counts(run, season, "fallback"),
        "compare_rules_vs_livedata": _compare_counts(run, season, "simulate"),
        "unresolved_possessions": {
            build: unresolved_possessions(run / f"{season}-{build}")
            for build in ("fallback", "simulate", "livedata")
        },
        "manifest_code_commits": sorted(
            {
                json.loads((run / f"{season}-{build}" / "manifest.json").read_text()).get(
                    "code_commit", ""
                )
                for build in ("fallback", "livedata", "simulate", "trial0", "trial1")
            }
        ),
    }
    material = open_jump_games(run, season, (g for g, x in outcome.items() if _material(x)))
    immaterial = open_jump_games(
        run, season, (g for g, x in outcome.items() if x.startswith("immaterial"))
    )
    out["material_differences"] = material
    for kind, stage in out["by_season_type"].items():
        stage["mark_unresolved_option"] = mark_unresolved(
            stage,
            out["unresolved_possessions"]["simulate"].get(kind, {}),
            material.get(kind, {}),
            immaterial.get(kind, {}),
        )
    bentes = run / f"{season}-bentes.json"
    if bentes.exists():
        out["bentes_on_material"] = json.loads(bentes.read_text())
    return out


def _bentes_seconds(clock: str) -> float | None:
    try:
        minutes, seconds = clock.split(":")
        return int(minutes) * 60 + float(seconds)
    except (AttributeError, ValueError):
        return None


def _bentes_person(name: str | None) -> int:
    head = (name or "").split(" ", 1)[0]
    return int(head) if head.isdigit() else 0


def bentes_on_material(
    classified: Mapping[str, Any],
    outcome: Mapping[str, str],
    pbp: Mapping[str, Path],
    rosters: Mapping[str, Mapping[int, int]],
) -> dict[str, Any]:
    """Would Bentes play-by-play (C2) decide the open jump balls of the material games?

    For each open slot: Bentes's jump-ball row at the same period and clock; its recoverer
    (``player2_name``) if it names one, else the offense team on Bentes's next row. Measurement
    only: feeding this into a build would make the C2 comparison circular.
    """
    import duckdb

    per_slot: Counter[str] = Counter()
    per_game: Counter[str] = Counter()
    material = [g for g in classified["games"] if _material(outcome.get(g["game_id"], ""))]
    with duckdb.connect() as connection:
        for game in material:
            game_id, kind = game["game_id"], game["season_type"]
            rows = connection.execute(
                """SELECT "order", period, clock, msg_type, team_abb, player1_name, player2_name,
                          off_team_abb
                   FROM read_parquet(?) WHERE game_id = ? ORDER BY 1""",
                [str(pbp[kind]), game_id],
            ).fetchall()
            roster = rosters[game_id]
            votes: Counter[tuple[str, int]] = Counter()
            for row in rows:
                person = _bentes_person(row[5])
                if row[4] and person in roster:
                    votes[(row[4], roster[person])] += 1
            team_of: dict[str, int] = {}
            for (abb, team), _ in votes.most_common():
                team_of.setdefault(abb, team)
            outcomes = []
            for slot in game["slots"]:
                if slot["recovered"] is not None or slot["kind"] != "jump_ball":
                    continue
                at = clock_seconds(slot["clock"])
                found = [
                    i
                    for i, r in enumerate(rows)
                    if r[3] == 10
                    and str(int(r[1])) == slot["period"]
                    and at is not None
                    and (s := _bentes_seconds(r[2])) is not None
                    and abs(s - at) < 0.05
                ]
                if len(found) != 1:
                    outcomes.append("no_unique_bentes_jump_ball")
                    continue
                index = found[0]
                recoverer = _bentes_person(rows[index][6])
                if recoverer in roster:
                    source, team = "recoverer", roster[recoverer]
                else:
                    later = next(
                        (r for r in rows[index + 1 :] if r[1] == rows[index][1] and r[7]), None
                    )
                    source, team = "next_offense", team_of.get(later[7], 0) if later else 0
                if not team:
                    outcomes.append("undecided")
                    continue
                truth = slot["reference"]
                if slot["cause"].startswith("recovered_"):
                    agrees = recoverer == truth if source == "recoverer" else None
                else:
                    agrees = team == truth
                verdict = "no_reference" if agrees is None else "agree" if agrees else "disagree"
                outcomes.append(f"{source}:{verdict}")
            per_slot.update(f"{kind}|{o}" for o in outcomes)
            if outcomes and all(o.endswith(":agree") for o in outcomes):
                per_game[f"{kind}|all_slots_agree_with_livedata"] += 1
            elif outcomes and all(":" in o for o in outcomes):
                per_game[f"{kind}|decided_not_all_agree"] += 1
            else:
                per_game[f"{kind}|not_decided"] += 1
    return {"slots": dict(sorted(per_slot.items())), "games": dict(sorted(per_game.items()))}


def bentes_season(
    run: Path, season: str, snapshot: Path, pbp: Mapping[str, Path]
) -> dict[str, Any]:
    classified = json.loads((run / f"{season}-classify.json").read_text())
    outcome = json.loads((run / f"{season}-trials.json").read_text())["games"]
    _, players = _boxes(snapshot)
    rosters = {g: {p: box.team_id for p, box in ps.items()} for g, ps in players.items()}
    return bentes_on_material(classified, outcome, pbp, rosters)


def unresolved_possessions(build: Path) -> dict[str, dict[str, Any]]:
    """Per season type, unresolved possessions in accepted games, as ADR-0022 counts them."""
    import duckdb

    with duckdb.connect() as connection:
        rows = connection.execute(
            """SELECT r.season_type, count(*), count(*) FILTER (WHERE p.status = 'unresolved')
               FROM read_parquet(?) p JOIN read_parquet(?) r USING (game_id)
               WHERE r.accepted GROUP BY 1 ORDER BY 1""",
            [str(build / "possession.parquet"), str(build / "game_review.parquet")],
        ).fetchall()
    return {
        kind: {"possessions": total, "unresolved": bad, "share": round(bad / total, 6)}
        for kind, total, bad in rows
    }


def _count(labels: Iterable[str]) -> dict[str, int]:
    return dict(sorted(Counter(labels).items()))


def _compare_counts(run: Path, season: str, build: str) -> dict[str, Any]:
    data = json.loads((run / f"{season}-compare-{build}.json").read_text())
    out: dict[str, Any] = {"games_accepted_by_both": data["games_accepted_by_both"]}
    for table in TABLES:
        found = data[table]
        out[table] = {"identical": found["identical"], "differ": len(found["differ"])}
        if table != "jump_ball_actor":
            out[table]["differ_games"] = found["differ"]
    return out


def report(run: Path) -> dict[str, Any]:
    """The deterministic counts the research note reports, for every exposed season."""
    seasons = {season: season_report(run, season) for season in SEASONS}
    agreement: Counter[str] = Counter()
    slot_agreement: Counter[str] = Counter()
    families: dict[str, Counter[str]] = defaultdict(Counter)
    for data in seasons.values():
        agreement.update(data["jump_extension_agreement"])
        slot_agreement.update(data["rule_slot_agreement"])
        for family, counts in data["rule_families"].items():
            families[family].update(counts)
    return {
        "issue": 253,
        "floor": FLOOR,
        "extensions_adopted": list(EXTENSIONS),
        "seasons": seasons,
        "jump_extension_agreement_2023_26": dict(sorted(agreement.items())),
        "rule_slot_agreement_2023_26": dict(sorted(slot_agreement.items())),
        "rule_families_2023_26": {f: dict(sorted(c.items())) for f, c in sorted(families.items())},
    }


def _write(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=1, sort_keys=True, default=str) + "\n")


def main(argv: Sequence[str] | None = None) -> None:
    cli = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = cli.add_subparsers(dest="action", required=True)
    for name in ("build", "simulate"):
        command = sub.add_parser(name)
        command.add_argument("snapshot", type=Path)
        command.add_argument("out", type=Path)
        command.add_argument("--conditional-v3", action="store_true")
        command.add_argument("--code-commit", default=PLACEHOLDER_COMMIT)
        if name == "build":
            command.add_argument("--reference", action="store_true")
        else:
            command.add_argument("--trial", type=int, choices=(0, 1))
    classify = sub.add_parser("classify")
    classify.add_argument("snapshot", type=Path)
    classify.add_argument("build", type=Path)
    classify.add_argument("out", type=Path)
    classify.add_argument("--reference", type=Path)
    classify.add_argument("--conditional-v3", action="store_true")
    compare = sub.add_parser("compare")
    compare.add_argument("first", type=Path)
    compare.add_argument("second", type=Path)
    compare.add_argument("out", type=Path)
    trials = sub.add_parser("trials")
    for name in ("base", "first", "second", "reference", "out"):
        trials.add_argument(name, type=Path)
    bentes = sub.add_parser("bentes")
    bentes.add_argument("run", type=Path)
    bentes.add_argument("season", choices=SEASONS)
    bentes.add_argument("snapshot", type=Path)
    bentes.add_argument("pbp_regular", type=Path)
    bentes.add_argument("pbp_playoffs", type=Path)
    bentes.add_argument("out", type=Path)
    summary = sub.add_parser("report")
    summary.add_argument("run", type=Path, help="directory holding every season's outputs")
    summary.add_argument("out", type=Path)
    args = cli.parse_args(argv)
    if args.action == "build":
        mode = "reference" if args.reference else "fallback"
        coverage = run_build(
            args.snapshot, args.out, args.conditional_v3, mode, code_commit=args.code_commit
        )
        print(json.dumps(coverage))
    elif args.action == "simulate":
        coverage = run_build(
            args.snapshot,
            args.out,
            args.conditional_v3,
            "simulate",
            args.trial,
            code_commit=args.code_commit,
        )
        print(json.dumps(coverage))
    elif args.action == "classify":
        result = classify_season(args.snapshot, args.build, args.reference, args.conditional_v3)
        _write(args.out, result)
    elif args.action == "compare":
        _write(args.out, compare_builds(args.first, args.second))
    elif args.action == "trials":
        _write(args.out, trial_outcomes(args.base, args.first, args.second, args.reference))
    elif args.action == "bentes":
        pbp = {"regular": args.pbp_regular, "playoffs": args.pbp_playoffs}
        _write(args.out, bentes_season(args.run, args.season, args.snapshot, pbp))
    else:
        _write(args.out, report(args.run))


if __name__ == "__main__":
    main()
