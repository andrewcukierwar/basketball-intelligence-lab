"""What waiting is worth in a Lock-In league, and the best lineup (#927).

Pure arithmetic on the standard library, because the web server runs it. ``lockin.json`` was fitted
on past seasons by ``bil.evaluation.lock_in``.
"""

from __future__ import annotations

import json
import math
from collections.abc import Iterable, Mapping, Sequence
from datetime import date
from pathlib import Path
from typing import Any

SETTINGS = Path(__file__).with_name("lockin.json")

#: which listed positions may fill a slot
SLOTS = {
    "PG": {"PG"}, "SG": {"SG"}, "G": {"PG", "SG"}, "SF": {"SF"}, "PF": {"PF"},
    "F": {"SF", "PF"}, "C": {"C"}, "UTIL": {"PG", "SG", "SF", "PF", "C"},
}  # fmt: skip


def settings() -> dict[str, Any]:
    found: dict[str, Any] = json.loads(SETTINGS.read_text(encoding="utf-8"))
    return found


def results(mean: float, fitted: Mapping[str, Any]) -> list[float]:
    """Equally likely scores of a game that the player plays."""
    a, b = fitted["variance"]
    spread = math.sqrt(max(a + b * mean, 1.0))
    return [mean + spread * z for z in fitted["shape"]]


def plays(streak: int, rested: bool, fitted: Mapping[str, Any]) -> float:
    """The chance that a player plays, by the team games missed in a row until now."""
    known = fitted["plays"]
    if streak == 0:
        return float(known["played" if rested else "played_yesterday"])
    return float(known["missed_1" if streak == 1 else "missed_2_4" if streak < 5 else "missed_5"])


def waiting(
    means: Sequence[float],
    days: Sequence[date],
    before: date | None,
    streak: int,
    fitted: Mapping[str, Any],
    first: float | None = None,
) -> float:
    """Expected points from the games still to come, if every lock is chosen well.

    ``means`` are the projected points in each game if the player plays. ``before`` is the day of
    the team's last game and ``streak`` the games missed in a row since the player's last.
    ``first`` replaces the chance of playing the first game, when there is news about it.
    """
    known: dict[tuple[int, int], float] = {}

    def value(k: int, missed: int) -> float:
        if k == len(means):
            return 0.0
        if (k, missed) not in known:
            last = days[k - 1] if k else before
            rested = last is None or (days[k] - last).days != 1
            p = first if k == 0 and first is not None else plays(missed, rested, fitted)
            # after a game the score can be kept or given up; after the last one it counts
            on = value(k + 1, 0) if k + 1 < len(means) else -math.inf
            got = results(means[k], fitted)
            known[k, missed] = p * sum(max(x, on) for x in got) / len(got) + (1 - p) * value(
                k + 1, missed + 1
            )
        return known[k, missed]

    return value(0, streak)


def fits(positions: Iterable[str], slot: str) -> bool:
    return bool(SLOTS.get(slot, set()) & set(positions))


Player = tuple[str, Sequence[str], float]  # id, positions, value


def _lineups(
    players: Iterable[Player], slots: Sequence[str]
) -> dict[int, tuple[float, dict[int, str]]]:
    """The best total for every set of filled slots."""
    best: dict[int, tuple[float, dict[int, str]]] = {0: (0.0, {})}
    for who, positions, worth in players:
        able = [i for i, s in enumerate(slots) if fits(positions, s)]
        after = dict(best)
        for filled, (total, chosen) in best.items():
            for i in able:
                if filled >> i & 1:
                    continue
                mask = filled | 1 << i
                if mask not in after or total + worth > after[mask][0]:
                    after[mask] = (total + worth, {**chosen, i: who})
        best = after
    return best


def lineup(players: Iterable[Player], slots: Sequence[str]) -> tuple[float, dict[int, str]]:
    """The legal lineup with the most points, as slot numbers and player ids."""
    return max(_lineups(players, slots).values(), key=lambda v: v[0])


def with_one_more(
    players: Iterable[Player], slots: Sequence[str], others: Iterable[Player]
) -> dict[str, float]:
    """The best total with each of ``others`` added alone."""
    known = _lineups(players, slots)
    open_at = [
        max((total for m, (total, _) in known.items() if not m >> i & 1), default=0.0)
        for i in range(len(slots))
    ]
    base = max(total for total, _ in known.values())
    return {
        who: max([base, *(open_at[i] + worth for i, s in enumerate(slots) if fits(positions, s))])
        for who, positions, worth in others
    }
