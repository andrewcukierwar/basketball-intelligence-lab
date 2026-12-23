"""Chances of player stats, alone and together, from the simulator's draws (#800).

The nightly ``props`` step simulates each game 5,000 times and saves every draw. A chance is the
share of draws in which a leg happens, among the draws in which its player appears. One player's
legs, and one player and the game's total, are counted together. Different players are multiplied:
on past seasons, counting them together forecast no better, so the simulator's links between
players are not used.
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
#: rebounds + assists is missing because its chances were too high by a point on average
SUMS = {"pra": (0, 1, 2), "pr": (0, 1), "pa": (0, 2), "stocks": (4, 5)}
#: DraftKings' published scoring in quarter points, so that every value is a whole number
DFS, FANTASY, TOTAL = (4, 5, 6, 2, 8, 8, -2, 0), "fantasy", "total"
ASKED = (*STATS, *SUMS, FANTASY)
TENS = (0, 1, 2, 4, 5)
MOST_LEGS = 5  # the most that was tested
FEWEST = 0.2  # share of draws in which each player must appear
RARE = 0.03  # a leg must have at least this chance of happening, and of not happening
PLAYS = 12.0  # projected minutes of the players that were tested
OUT = 255  # what every stat says in a draw the player sits out


class Unanswerable(ValueError):
    """The question names no player, asks a kind that was not tested, or has too few draws."""


def fantasy(box: Sequence[int]) -> int:
    """Fantasy points of a box score, in quarters. Two tens add 1.5 points and three add 4.5."""
    tens = sum(box[i] >= 10 for i in TENS)
    return sum(map(int.__mul__, box, DFS)) + 6 * (tens >= 2) + 12 * (tens >= 3)


class Draws:
    """One game's draws, one byte a number: home points, away points, then each player's stats.

    ``people`` are the player ids in the file's order. ``bil.live.heads.packed`` writes the bytes.
    """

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
        boxes = zip(*(self._stat(player, s) for s in range(len(STATS))), strict=True)
        return array.array("i", map(fantasy, boxes))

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
    """The chance of each leg and of all legs, if every named player appears.

    A leg has ``stat``, ``at`` and ``over`` (at least ``at``, or fewer) and a ``player``. The stat
    ``total`` is both teams' points and has no player. Given the total, players and
    their appearances are taken as unrelated. With one player nothing is assumed.
    """
    if not 1 <= len(legs) <= MOST_LEGS:
        raise Unanswerable(f"give 1 to {MOST_LEGS} legs")
    if any((leg["stat"] == TOTAL) == ("player" in leg) for leg in legs):
        raise Unanswerable("the total has no player, and every other stat has one")
    if len({(leg.get("player"), leg["stat"]) for leg in legs}) < len(legs):
        raise Unanswerable("each stat of a player can be used once")
    everyone = _bits(b"\1" * d.draws)
    there = {who: d.there(who) for who in {leg["player"] for leg in legs if "player" in leg}}
    for seen in there.values():
        _enough(seen.bit_count(), d)
    # With one player, everything is a share of that player's games, the total too.
    base = next(iter(there.values())) if len(there) == 1 else everyone
    hits: list[tuple[int | None, int]] = []
    each = []
    for place, leg in enumerate(legs, 1):
        k, who = leg["at"], leg.get("player")
        if not 0 < k < 1000:  # also refuses NaN
            raise Unanswerable("the number must be above 0")
        if who is None:
            hit = _at_least(d.total(), k)
        else:
            hit = _at_least(d.values(who, leg["stat"]), 4 * k if leg["stat"] == FANTASY else k)
        hit = hit if leg["over"] else everyone ^ hit
        hits.append((who, hit))
        chance = _share(hit, base if who is None else there[who])
        if not RARE <= chance <= 1 - RARE:
            raise Unanswerable(
                f"number {place} is almost {'certain' if chance > 0.5 else 'impossible'}, "
                "and chances that extreme were not tested"
            )
        each.append(chance)
    given = next((hit for who, hit in hits if who is None), everyone)
    every = scored = _share(given, base)
    for who, seen in there.items():
        mine = given
        for other, hit in hits:
            mine &= hit if other == who else everyone
        every *= _share(mine, seen) / scored
    every = min(every, *each)  # no change with one player; with more, the product approximates
    apart = 1.0
    for chance in each:
        apart *= chance
    fewest = min((s.bit_count() for s in there.values()), default=d.draws)
    return {"each": each, "all": every, "unrelated": apart, "draws": fewest}


def _share(hit: int, among: int) -> float:
    return (hit & among).bit_count() / among.bit_count()


def _enough(n: int, d: Draws) -> int:
    if n < FEWEST * d.draws:
        raise Unanswerable("this player rarely appears, so there is no answer")
    return n


LEVELS = (5, 10, 25, 50, 75, 90, 95)


def _levels(ordered: Sequence[float]) -> dict[str, float]:
    last = len(ordered) - 1
    return {f"p{q:02d}": ordered[round(last * q / 100)] for q in LEVELS}


def _sums(d: Draws, players: Sequence[int]) -> list[float]:
    """The players' fantasy points added up, in order, each from separate nights.

    Moving one player's nights against another's breaks the link between them.
    """
    if not 2 <= len(set(players)) == len(players) <= 3:
        raise Unanswerable("choose two or three different players")
    nights = []
    for who in sorted(
        players, key=d.people.__getitem__
    ):  # so the order of the question changes nothing
        seen = d._stat(who, 0).translate(_table(lambda v: v != OUT))
        _enough(sum(seen), d)
        nights.append(list(compress(d.values(who, FANTASY), seen)))
    n = min(map(len, nights))
    moved = [(night * 2)[i * n // 7 : i * n // 7 + n] for i, night in enumerate(nights)]
    return sorted(sum(v) / 4 for v in zip(*moved, strict=True))


def stack(d: Draws, players: Sequence[int]) -> dict[str, Any]:
    """The spread of the players' fantasy points added up, if all appear."""
    found = _sums(d, players)
    return {"mean": sum(found) / len(found), **_levels(found), "draws": len(found)}


def above(d: Draws, players: Sequence[int], edge: float) -> float:
    """The chance that the sum reaches ``edge``."""
    found = _sums(d, players)
    return sum(v >= edge for v in found) / len(found)


def ordered(d: Draws, player: int, stat: str) -> list[float]:
    """The stat in the draws in which the player appears, from low to high."""
    scale = 4 if stat == FANTASY else 1
    seen = d._stat(player, 0).translate(_table(lambda v: v != OUT))
    return sorted(v / scale for v in compress(d.values(player, stat), seen))


def summary(d: Draws, player: int) -> dict[str, Any]:
    """For the list: chance of appearing, and mean and range of every stat if the player appears."""
    out: dict[str, Any] = {}
    for stat in ASKED:
        found = ordered(d, player, stat)
        out["active"] = len(found) / d.draws
        out[stat] = {"mean": round(sum(found) / len(found), 2), **_levels(found)}
    return out
