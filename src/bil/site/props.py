"""Chances of player stats, alone and together, from the simulator's draws (#800).

The nightly ``props`` step simulates each game 5,000 times and saves every draw. A chance is the
share of draws in which all legs happen, among the draws in which every named player appears.
``bil.evaluation.m13_props`` tested these chances on past seasons, kind by kind. A kind that failed
is refused here. The web server imports this file, so it uses only the standard library.
"""

from __future__ import annotations

import array
import sys
from collections.abc import Mapping, Sequence
from itertools import compress
from typing import Any

STATS = ("pts", "reb", "ast", "fg3m", "stl", "blk", "tov", "pf")
SUMS = {"pra": (0, 1, 2), "pr": (0, 1), "pa": (0, 2), "ra": (1, 2), "stocks": (4, 5)}
#: DraftKings' published scoring in quarter points, so that every value is a whole number
DFS, FANTASY = (4, 5, 6, 2, 8, 8, -2, 0), "fantasy"
TENS = (0, 1, 2, 4, 5)
MOST_LEGS = 5  # the most that was tested
FEWEST = 1000  # draws in which all named players appear
OUT = 255  # what every stat says in a draw the player sits out


class Unanswerable(ValueError):
    """The question names no player, asks a kind that was not tested, or has too few draws."""


def pack(points: Any, active: Any, players: Any) -> bytes:
    """One game's draws as bytes: home points, away points, then each player's eight stats.

    ``points`` is draws x 2; ``active`` and ``players`` hold one array per side, as in ``Draws``.
    """
    import numpy as np

    parts = [points.T]
    for there, stats in zip(active, players, strict=True):
        wide = np.where(there[:, :, None], np.minimum(stats, OUT - 1), OUT)
        parts.append(wide.transpose(1, 2, 0).reshape(-1, len(points)))
    return bytes(np.concatenate(parts).astype(np.uint8).tobytes())


class Draws:
    """One game's draws. ``people`` are the player ids in the file's order."""

    def __init__(self, data: bytes, people: Sequence[int], draws: int) -> None:
        if len(data) != draws * (2 + len(STATS) * len(people)):
            raise ValueError("the draws do not fit the list of players")
        self.data, self.people, self.draws = data, {p: i for i, p in enumerate(people)}, draws

    def _column(self, at: int) -> bytes:
        return self.data[at * self.draws : (at + 1) * self.draws]

    def _stat(self, player: int, stat: int) -> bytes:
        if player not in self.people:
            raise Unanswerable(f"no such player in this game: {player}")
        return self._column(2 + len(STATS) * self.people[player] + stat)

    def there(self, player: int) -> int:
        """The draws in which the player appears, one bit each."""
        return _bits(self._stat(player, 0).translate(_table(lambda v: v != OUT)))

    def values(self, player: int, stat: str) -> Sequence[int]:
        """The stat in every draw. Fantasy points are in quarters. Draws without the player lie."""
        if stat in STATS:
            return self._stat(player, STATS.index(stat))
        if stat in SUMS:
            return [sum(v) for v in zip(*(self._stat(player, s) for s in SUMS[stat]), strict=True)]
        if stat != FANTASY:
            raise Unanswerable(f"no such stat: {stat}")
        out = array.array("i")
        for box in zip(*(self._stat(player, s) for s in range(len(STATS))), strict=True):
            tens = sum(box[i] >= 10 for i in TENS)
            out.append(sum(map(int.__mul__, box, DFS)) + 6 * (tens >= 2) + 12 * (tens >= 3))
        return out

    def total(self) -> list[int]:
        return [h + a for h, a in zip(self._column(0), self._column(1), strict=True)]


def _table(test: Any) -> bytes:
    return bytes(bool(test(v)) for v in range(256))


def _bits(flags: bytes) -> int:
    return int.from_bytes(flags, sys.byteorder)


def _at_least(values: Sequence[int], k: float) -> int:
    if isinstance(values, bytes):
        return _bits(values.translate(_table(lambda v: v >= k)))
    return _bits(bytes(v >= k for v in values))


def together(d: Draws, legs: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """The chance of each leg and of all legs.

    A leg has ``stat``, ``at`` and ``over`` (at least ``at``, or fewer) and a ``player``. The stat
    ``total`` is both teams' points and has no player.
    """
    if not 1 <= len(legs) <= MOST_LEGS:
        raise Unanswerable(f"give 1 to {MOST_LEGS} legs")
    if len({(leg.get("player"), leg["stat"]) for leg in legs}) < len(legs):
        raise Unanswerable("each stat of a player can be used once")
    everyone = _bits(b"\1" * d.draws)
    seen, hits = everyone, []
    for leg in legs:
        k = leg["at"]
        if not 0 < k < 1000:  # also refuses NaN
            raise Unanswerable("the number must be above 0")
        if leg["stat"] == "total":
            values: Sequence[int] = d.total()
        else:
            seen &= d.there(leg["player"])
            values = d.values(leg["player"], leg["stat"])
            k = 4 * k if leg["stat"] == FANTASY else k
        hit = _at_least(values, k)
        hits.append(hit if leg["over"] else everyone ^ hit)
    n = seen.bit_count()
    if n < FEWEST:
        raise Unanswerable("these players rarely appear together, so there is no answer")
    each = [(h & seen).bit_count() / n for h in hits]
    both, apart = seen, 1.0
    for h, chance in zip(hits, each, strict=True):
        both &= h
        apart *= chance
    return {"each": each, "all": both.bit_count() / n, "unrelated": apart, "draws": n}


LEVELS = (5, 10, 25, 50, 75, 90, 95)


def _levels(ordered: Sequence[float]) -> dict[str, float]:
    last = len(ordered) - 1
    return {f"p{q:02d}": ordered[round(last * q / 100)] for q in LEVELS}


def stack(d: Draws, players: Sequence[int]) -> dict[str, Any]:
    """The spread of the players' fantasy points added up, given that all appear.

    ``unrelated`` gives the same players' ranges if one's night said nothing about another's.
    """
    if not 2 <= len(set(players)) == len(players) <= 3:
        raise Unanswerable("choose two or three different players")
    seen = bytes(d._stat(players[0], 0).translate(_table(lambda v: v != OUT)))
    for p in players[1:]:
        other = d._stat(p, 0).translate(_table(lambda v: v != OUT))
        seen = bytes(a & b for a, b in zip(seen, other, strict=True))
    if sum(seen) < FEWEST:
        raise Unanswerable("these players rarely appear together, so there is no answer")
    nights = [list(compress(d.values(p, FANTASY), seen)) for p in players]
    n = len(nights[0])
    # Pairing each player's draw with a later draw of the next player breaks the link.
    moved = [night[i * n // 7 :] + night[: i * n // 7] for i, night in enumerate(nights)]
    summed, loose = (
        sorted(sum(v) / 4 for v in zip(*x, strict=True)) for x in (nights, moved)
    )
    return {
        "mean": sum(summed) / n, **_levels(summed), "unrelated": _levels(loose), "draws": n,
    }  # fmt: skip


def summary(d: Draws, player: int) -> dict[str, Any]:
    """For the list: chance of appearing, and mean and range of every stat if the player appears."""
    seen = [v != OUT for v in d._stat(player, 0)]
    n = sum(seen)
    out: dict[str, Any] = {"active": n / d.draws}
    for stat in (*STATS, *SUMS, FANTASY):
        scale = 4 if stat == FANTASY else 1
        found = sorted(v / scale for v in compress(d.values(player, stat), seen))
        out[stat] = {"mean": round(sum(found) / n, 2), **_levels(found)}
    return out
