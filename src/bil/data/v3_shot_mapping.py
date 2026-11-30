"""Deterministic mapping from V3 shot events to the shot-detail rows the build reads (#254).

The frozen adapter (``pilot_inputs.shot_rows``) reads six ``shotdetail`` columns: ``GAME_ID``,
``TEAM_ID``, ``GAME_EVENT_ID``, ``LOC_X``, ``LOC_Y`` and ``SHOT_DISTANCE``. This module derives
the same six values from ``playbyplayv3`` actions in the archive's CSV-row form, with no other
input. It is a development artifact: nothing in the frozen build or any registered protocol
imports it (ADR-0048).

The rule, validated in ``docs/research/v3-shot-mapping.md`` (Experimental):

- **Which actions.** Those whose ``isFieldGoal`` is 1.
- **Key.** ``GAME_ID`` is the V3 ``gameId`` zero-padded to ten digits, as ``nba_game_id`` does for
  the archive, and ``GAME_EVENT_ID`` is ``actionNumber``.
- **Team.** ``TEAM_ID`` is ``teamId``.
- **Coordinates.** ``LOC_X`` and ``LOC_Y`` are ``xLegacy`` and ``yLegacy`` unchanged.
- **Distance.** ``SHOT_DISTANCE`` is never V3 ``shotDistance`` (it differs on about half of the
  shots). It is ``isqrt(LOC_X**2 + LOC_Y**2) // 10``, whole feet of coordinates in tenths of a foot.
  That rule reproduces ``SHOT_DISTANCE`` on every archive row of 2023–24 to 2025–26 (Inferred).

Malformed input, including a malformed `isFieldGoal`, raises ``ValueError`` and a repeated game and event raises as well, so no row is
silently dropped or replaced.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping

# The shot columns the build reads after the game and team keys, in adapter order.
SHOT_FIELDS = ("GAME_EVENT_ID", "LOC_X", "LOC_Y", "SHOT_DISTANCE")
# Coordinates V3 and shotdetail both write when a shot has no tracked location (Inferred).
SENTINEL_X = 223
SENTINEL_Y = 2

# The adapter's shape: game ID -> team ID -> [(GAME_EVENT_ID, LOC_X, LOC_Y, SHOT_DISTANCE)].
ShotChart = dict[str, dict[int, list[tuple[int, ...]]]]


def game_id(value: object) -> str:
    """A game ID zero-padded to ten digits, as ``pilot_inputs.nba_game_id``."""
    text = str(value)
    if not text.isascii() or not text.isdecimal() or len(text) > 10:
        raise ValueError("Malformed NBA game ID")
    return text.zfill(10)


def shot_distance(loc_x: int, loc_y: int) -> int:
    """Whole feet of legacy coordinates, which are in tenths of a foot."""
    return math.isqrt(loc_x * loc_x + loc_y * loc_y) // 10


def is_sentinel(loc_x: int, loc_y: int) -> bool:
    """Whether the coordinates are the no-location placeholder (a diagnostic, never a filter)."""
    return abs(loc_x) == SENTINEL_X and loc_y == SENTINEL_Y


def _integer(action: Mapping[str, object], key: str) -> int:
    value = action.get(key)
    if isinstance(value, bool) or value is None or str(value).strip() == "":
        raise ValueError(f"V3 shot action lacks an integer {key}")
    try:
        return int(str(value))
    except ValueError:
        raise ValueError(f"V3 shot action has a non-integer {key}: {value!r}") from None


def is_shot(action: Mapping[str, object]) -> bool:
    """Whether a V3 action is a field-goal attempt.

    The flag must be 1 or 0 (as a number, a boolean or text). A missing, empty or other value
    raises, so a malformed flag cannot silently drop a shot.
    """
    flag = action.get("isFieldGoal")
    text = "1" if flag is True else "0" if flag is False else str(flag).strip()
    if flag is None or text not in ("0", "1"):
        raise ValueError(f"V3 action has a malformed isFieldGoal: {flag!r}")
    return text == "1"


def map_action(action: Mapping[str, object]) -> tuple[str, int, tuple[int, ...]] | None:
    """One V3 action as ``(GAME_ID, TEAM_ID, (GAME_EVENT_ID, LOC_X, LOC_Y, SHOT_DISTANCE))``.

    Returns ``None`` for an action that is not a field-goal attempt.
    """
    if not is_shot(action):
        return None
    loc_x = _integer(action, "xLegacy")
    loc_y = _integer(action, "yLegacy")
    row = (_integer(action, "actionNumber"), loc_x, loc_y, shot_distance(loc_x, loc_y))
    return game_id(action.get("gameId")), _integer(action, "teamId"), row


def map_shots(actions: Iterable[Mapping[str, object]]) -> ShotChart:
    """V3 actions as the per-game, per-team shot lists ``pilot_inputs.shot_rows`` returns."""
    chart: ShotChart = {}
    seen: set[tuple[str, int]] = set()
    for action in actions:
        mapped = map_action(action)
        if mapped is None:
            continue
        game, team, row = mapped
        key = game, row[0]
        if key in seen:
            raise ValueError(f"Repeated V3 shot event {row[0]} in game {game}")
        seen.add(key)
        chart.setdefault(game, {}).setdefault(team, []).append(row)
    return chart
