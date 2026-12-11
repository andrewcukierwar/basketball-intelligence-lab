"""Revision-4 V3 event source candidate (#191, development on exposed seasons).

``v3-r4-1`` is the ``v3heavefb`` source (team heaves as team missed shots, with the
``v3-native-2`` per-game fallback for games without liveData) plus three general rules
developed on 2023–26, all ahead of the frozen ``rebuild_game``:

- **Bench technicals.** V3 records a bench non-unsportsmanlike technical as
  ``('Foul', 'Bench')`` with the team as actor and the text ``... Non-Unsportsmanlike Tech Foul
  - Bench``. It becomes ``('Foul', 'Non-Unsportsmanlike Technical')``, which the frozen table
  maps to a non-unsportsmanlike technical ``(6, 12)``. V2 codes it as foul action 33, which
  pbpstats does not classify, as with flopping (ADR-0044). Any other ``Bench`` text stays
  unmapped, so its game quarantines.
- **Blank jump balls (rule D3).** In a fallback game a blank V3 jump ball takes its
  recovering team from the next field-goal attempt (``recovering_team``). Otherwise it
  quarantines, as before.
- **liveData clocks (retry only).** For a liveData game whose V3 and liveData clocks differ
  on some action other than a jump ball, by at most ``MAX_CLOCK_SHIFT_S``, the stream also
  offers a rebuild with liveData's clocks for those actions. The build tries the offer only
  as its last resort: after every other order and opt-in retry has failed, and only when the
  first failure was ``unsupported_reorder``. So no game that would
  otherwise be accepted can change, and every hard check still applies to the offered stream.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping, MutableMapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from bil.data.pilot_inputs import GameIssue, RawEvent
from bil.data.pilot_v3_events import Action, live_actions, rebuild_game, v3_actions
from bil.data.pilot_v3_heave import FALLBACK_VERSION, HEAVE, map_heaves
from bil.data.pilot_v3_native import clock_seconds, live_from_v3, name_forms

R4_VERSION = f"{FALLBACK_VERSION}+v3-r4-1"
BENCH = ("Foul", "Bench")
BENCH_TEXT = re.compile(r"\bNon-Unsportsmanlike Tech Foul - Bench$", re.IGNORECASE)
MAX_CLOCK_SHIFT_S = 24.0


@dataclass(frozen=True)
class ClockOffer:
    """A rebuild with liveData clocks, and each changed action: number, V3 clock, liveData."""

    events: list[RawEvent]
    changes: tuple[tuple[int, str, str], ...]


def map_bench(actions: Sequence[Action]) -> list[Action]:
    """The game's actions with each bench non-unsportsmanlike technical renamed."""
    out = []
    for action in actions:
        key = (action.fields["actionType"].strip(), action.fields["subType"].strip())
        if key == BENCH and BENCH_TEXT.search(action.fields["description"].strip()):
            action = Action(
                action.line, {**action.fields, "subType": "Non-Unsportsmanlike Technical"}
            )
        out.append(action)
    return out


def provenance(actions: Sequence[Action], fallback: bool) -> tuple[str, ...]:
    """Strata naming each revision-4 rule that changed this game's V3 input."""
    keys = {(a.fields["actionType"].strip(), a.fields["subType"].strip()) for a in actions}
    blank_jump = any(
        a.fields["actionType"].strip() == "Jump Ball" and not a.fields["description"].strip()
        for a in actions
    )
    return tuple(
        label
        for label, applies in (
            ("v3_team_heave", HEAVE in keys),
            ("v3_bench_technical", any(map_bench([a]) != [a] for a in actions)),
            ("v3_native_fallback", fallback),
            ("v3_blank_jump_rule", fallback and blank_jump),
        )
        if applies
    )


def livedata_clocks(
    actions: Sequence[Action], live: Sequence[Action]
) -> tuple[list[Action], tuple[tuple[int, str, str], ...]]:
    """V3 actions with liveData's clock wherever it differs by at most the bound.

    Jump balls are left out: V3 files every opening tip at the period's start, and liveData
    a few seconds later, so their clocks differ systematically.
    """
    by_number = {(a.fields["actionNumber"], a.fields["period"]): a for a in live}
    moved: dict[tuple[str, str], str] = {}
    for action in actions:
        if action.fields["actionType"].strip() in ("", "Jump Ball"):
            continue
        key = (action.fields["actionNumber"], action.fields["period"])
        other = by_number.get(key)
        if other is None:
            continue
        mine, theirs = clock_seconds(action.fields["clock"]), clock_seconds(other.fields["clock"])
        if mine is None or theirs is None or mine == theirs:
            continue
        if abs(mine - theirs) <= MAX_CLOCK_SHIFT_S:
            moved[key] = other.fields["clock"]
    changes = tuple(
        sorted(
            (a.number("actionNumber"), a.fields["clock"], moved[k])
            for a in actions
            if a.fields["actionType"].strip()
            and (k := (a.fields["actionNumber"], a.fields["period"])) in moved
        )
    )
    reclocked = [
        Action(a.line, {**a.fields, "clock": moved[k]})
        if (k := (a.fields["actionNumber"], a.fields["period"])) in moved
        else a
        for a in actions
    ]
    return reclocked, changes


def r4_games(
    v3_path: Path,
    live_path: Path | None,
    boxes: Mapping[str, tuple[tuple[int, int], int | None, Mapping[int, int]]],
    offers: MutableMapping[str, ClockOffer] | None = None,
    labels: MutableMapping[str, tuple[str, ...]] | None = None,
) -> Iterator[tuple[str, list[RawEvent] | GameIssue]]:
    """Each box game's rebuilt V2 rows under ``v3-r4-1``, or the GameIssue that stopped it.

    ``offers`` receives, by game, the liveData-clock rebuild that the build may retry.
    ``labels`` receives, by game, the provenance strata of the rules that touched it.
    A game without liveData takes the ``v3-native-2`` fallback with rule D3 and carries the
    build's ``no_livedata`` stratum. ``live_path=None`` (a season with no liveData archive)
    makes every game take that fallback, with no liveData-clock offers.
    """
    actions = v3_actions(v3_path)
    live = live_actions(live_path) if live_path is not None else {}
    forms: dict[int, set[str]] | None = None
    for game_id in sorted(actions):
        if game_id not in boxes:
            continue
        teams, home, roster = boxes[game_id]
        try:
            if game_id in live:
                secondary = live[game_id]
            else:
                if forms is None:
                    forms = name_forms(a for game in actions.values() for a in game)
                secondary = live_from_v3(actions[game_id], forms, roster, blank_jumps=True)
            mapped = map_bench(map_heaves(actions[game_id], teams))
            rows = rebuild_game(game_id, mapped, secondary, teams, home, roster)
        except GameIssue as issue:
            yield game_id, issue
            continue
        if labels is not None:
            labels[game_id] = provenance(actions[game_id], fallback=game_id not in live)
        if offers is not None and game_id in live:
            reclocked, changes = livedata_clocks(mapped, secondary)
            if changes:
                try:
                    offered = rebuild_game(game_id, reclocked, secondary, teams, home, roster)
                    offers[game_id] = ClockOffer(offered, changes)
                except GameIssue:
                    pass
        yield game_id, rows
