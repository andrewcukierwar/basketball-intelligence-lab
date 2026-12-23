"""Read the league's live play-by-play file as events for ``bil.site.inplay`` (#803).

A file lists every action of a game so far and is sent again in full after each one. Scorers add
and correct earlier lines, so every new file is read from the start. Nothing here asks any site for
anything: it reads files that something else saved.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

from bil.site.inplay import AWAY, HOME, Event

CLOCK = re.compile(r"PT(\d+)M(\d+(?:\.\d+)?)S")
SLACK = 10.0  # seconds
WORTH = {"2pt": 2, "3pt": 3, "heave": 3, "freethrow": 1}
#: Free throws after which the shooting team often keeps the ball, so the last shot does not say
KEEPS = ("technical", "flagrant", "clear-path", "away-from-play", "transition take")
KINDS = {"rebound": "rebound", "turnover": "turnover", "foul": "foul", "jumpball": "jump_ball"}


def _side(team: Any, home: int, away: int) -> int | None:
    return {home: HOME, away: AWAY}.get(int(team or 0))


def event(a: Mapping[str, Any], home: int, away: int) -> Event:
    clock = CLOCK.fullmatch(str(a["clock"]))
    if not clock:
        raise ValueError(f"action {a['actionNumber']} has no clock")
    action, sub, about = a["actionType"], a.get("subType") or "", a.get("descriptor") or ""
    side = _side(a.get("teamId"), home, away)
    made = a.get("shotResult") == "Made"
    kind, keeps, foul = KINDS.get(action, "other"), False, False
    if action == "freethrow":
        kind = "free_throw"
        shot, _, of = sub.partition(" of ")
        keeps = not made or shot != of or about in KEEPS
    elif action in WORTH:
        kind = "made_shot" if made else "missed_shot"
    elif action == "foul":
        foul = sub == "personal" and about != "double"
    elif action == "jumpball":
        side = _side(a.get("possession"), home, away)  # who got it, not who jumped
    elif action == "period" and sub == "start":
        kind = "period_start"
    elif action == "game" and sub == "end":
        kind = "final"
    scored = kind == "final" or (kind in ("made_shot", "free_throw") and made)
    return Event(
        number=int(a["actionNumber"]), period=int(a["period"]), left=60 * int(clock[1]) + float(clock[2]),
        kind=kind, side=side, score=(int(a["scoreHome"]), int(a["scoreAway"])) if scored else None,
        team_foul=foul, keeps_ball=keeps, worth=WORTH.get(action),
    )  # fmt: skip


def events(actions: Sequence[Mapping[str, Any]], home: int, away: int) -> list[Event]:
    """Every action in the order of the game.

    Scorers sometimes add a line with a clock a few seconds earlier than the line above it. It gets
    the later clock. A bigger step back is left for the tracker to refuse.
    """
    out: list[Event] = []
    for a in sorted(actions, key=lambda a: int(a["orderNumber"])):
        e = event(a, home, away)
        if out and out[-1].period == e.period and 0 < e.left - out[-1].left <= SLACK:
            e = replace(e, left=out[-1].left)
        out.append(e)
    return out


def _time(text: Any) -> datetime:
    at = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    if at.tzinfo is None:
        raise ValueError(f"{text} has no time zone")
    return at.astimezone(UTC)


def version(actions: Sequence[Mapping[str, Any]]) -> datetime:
    """When the file was last changed: its newest action or correction."""
    return max(_time(a[k]) for a in actions for k in ("timeActual", "edited") if a.get(k))


def happened(actions: Sequence[Mapping[str, Any]]) -> datetime | None:
    """When the newest action took place, by the scorer's clock."""
    return max((_time(a["timeActual"]) for a in actions if a.get("timeActual")), default=None)
