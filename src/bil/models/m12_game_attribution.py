"""Postgame credit for points and win probability, event by event (#794).

Retrospective only: nothing here may feed a forecast. Protocol: docs/research/m12-actual-protocol.md.
"""

from __future__ import annotations

import math
from bisect import bisect_right
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

LABEL = "do_not_use_as_pregame_feature"
COMPONENTS = ("quality", "making", "passing", "rebound", "turnover", "foul", "free_throw", "expired")  # noqa: E501  # fmt: skip
BUCKETS = ("boundary", "clock", "pregame", "unresolved", "technical", "end")
ASSIST_SHARE = 1 / 3
GAME = 2880.0

Event = tuple[int, int, int, str, str | None, int, int]  # seq, period, ms left, kind, team, points
Shot = tuple[int, int]  # value, cell
Part = tuple[int, int, str, bool, float]  # side, player, component, on offence, share


def shot_cell(value: int, feet: int, corner: bool) -> int:
    """Distance bucket within twos, corner threes and other threes."""
    if value == 2:
        return 200 + min(feet, 23)
    if corner:
        return 300
    return 300 + (min(max(feet, 22), 30) if feet < 31 else 33 if feet < 40 else 40)


@dataclass(frozen=True)
class Rates:
    """League rates from the season before the one described."""

    make: Mapping[int, float]
    free_throw: float
    possession: float  # points per possession
    second: float  # points still to come after an offensive rebound
    board: float  # offensive rebounds per missed shot
    board_free_throw: float

    def shot(self, shot: Shot) -> float:
        value, cell = shot
        return self.make.get(cell, self.make[value])


@dataclass(frozen=True)
class WinModel:
    """One game's live model: coefficients, variance by time bin, and the pregame margin."""

    beta: Sequence[float]
    variance: Sequence[float]
    edges: Sequence[float]
    pregame: float

    def __call__(self, margin: float, left: float, ball: int, bonus: float) -> float:
        t, m, late = left / GAME, margin / 10, math.exp(-left / 120.0)
        pre = self.pregame / 10
        x = (t, m * t, m * t * t, m * late, max(-1.0, min(1.0, m)) ** 3 * late,
             pre * t, pre * t * t, ball, ball * t, ball * late, bonus)  # fmt: skip
        mean = margin + sum(b * v for b, v in zip(self.beta, x, strict=True))
        sd = math.sqrt(max(self.variance[bisect_right(self.edges, left) - 1], 0.25))
        return 0.5 * math.erfc(-mean / sd / math.sqrt(2))


@dataclass(frozen=True)
class GameAttribution:
    """One finished game. Home credits minus away credits plus buckets equal the outcome."""

    game_id: str
    margin: int
    credits: Mapping[tuple[int, int, str, bool], tuple[float, float]]  # points, win probability
    buckets: Mapping[str, tuple[float, float]]
    label: str = field(default=LABEL, init=False)

    def total(self, which: int) -> float:
        own = sum(v[which] * (1 if k[0] == 0 else -1) for k, v in self.credits.items())
        return own + sum(v[which] for v in self.buckets.values())

    def __post_init__(self) -> None:
        if abs(self.total(0) - self.margin) > 1e-9:
            raise ValueError(f"{self.game_id}: points do not reconcile")
        if abs(self.total(1) - (0.5 if self.margin > 0 else -0.5)) > 1e-9:
            raise ValueError(f"{self.game_id}: win probability does not reconcile")


class _Ledger:
    """The running position of a game and the credit for every move."""

    def __init__(self, win: WinModel, rates: Rates) -> None:
        self.win, self.rates = win, rates
        self.margin, self.side, self.e, self.left, self.bonus = 0.0, 0, 0.0, GAME, 0.0
        self.credits: dict[tuple[int, int, str, bool], list[float]] = defaultdict(lambda: [0.0, 0.0])  # noqa: E501  # fmt: skip
        self.buckets: dict[str, list[float]] = {b: [0.0, 0.0] for b in BUCKETS}
        self.points = 0.0
        self.chance = self.chance_at(0, 0.0)
        self.buckets["pregame"][1] = self.chance - 0.5

    def chance_at(self, extra: int, e: float) -> float:
        """Home win probability with ``extra`` points added for the team with the ball."""
        s, m = self.side, self.margin
        if s == 0:
            return self.win(m, self.left, 0, self.bonus)
        none = self.win(m + s * extra, self.left, -s, self.bonus)
        if e == 0:
            return none
        return none + e / 2 * (self.win(m + s * (extra + 2), self.left, -s, self.bonus) - none)

    def move(self, to: Sequence[Part] | str, chance: float | None = None) -> None:
        """Credit the change since the last move to players' shares, or to a bucket."""
        s = self.side
        points = self.margin + s * (self.e - self.rates.possession / 2)
        now = self.chance_at(0, self.e) if chance is None else chance
        change = (points - self.points, now - self.chance)
        self.points, self.chance = points, now
        if isinstance(to, str):
            for i in (0, 1):
                self.buckets[to][i] += change[i]
            return
        if abs(sum(p[4] for p in to) - 1) > 1e-9:
            raise ValueError("shares must add to one")
        for side, player, component, offence, share in to:
            cell = self.credits[side, player, component, offence]
            for i in (0, 1):
                cell[i] += share * change[i] * (1 if side == 0 else -1)


def attribute(
    game_id: str,
    home: str,
    away: str,
    events: Sequence[Event],
    actors: Mapping[int, Mapping[int, int]],
    possessions: Sequence[tuple[int, int, int, int, str | None, str]],
    stints: Sequence[tuple[int, int, str, str, int, int, int]],
    lineups: Mapping[str, Sequence[int]],
    shots: Mapping[int, Shot],
    rates: Rates,
    win: WinModel,
    bonuses: Mapping[int, float],
) -> GameAttribution:
    """Walk one reviewed game. ``possessions`` rows are number, period, first and stop event,
    offence and status, as in ``m12_live_states.read_tables``."""
    book = _Ledger(win, rates)
    starts = [s[0] for s in stints]
    sides = {home: 0, away: 1}
    technical: tuple[int, int] | None = None  # side and player last called for a technical
    index = 0

    def five(side: int, seq: int) -> list[int]:
        stint = stints[max(bisect_right(starts, seq) - 1, 0)]
        return [int(p) for p in lineups[stint[3] if side else stint[2]]]

    def spread(side: int, seq: int, component: str, offence: bool, share: float) -> list[Part]:
        return [(side, p, component, offence, share / 5) for p in five(side, seq)]

    def clock(event: Event) -> None:
        left = event[2] / 1000 + 720.0 * max(4 - event[1], 0)
        if left != book.left:
            book.left = left
            book.move("clock")

    for number, _, first, stop, team, status in possessions:
        known = status == "accepted" and team in sides
        own = sides[team] if known and team is not None else -1
        other = 1 - own
        book.side = 0 if not known else 1 if own == 0 else -1
        book.e = rates.possession if known else 0.0
        book.bonus = bonuses.get(number, 0.0)
        if index < len(events):
            clock_first = events[index]
            left = clock_first[2] / 1000 + 720.0 * max(4 - clock_first[1], 0)
            # A new period starts its own clock; within one, time is charged to the clock bucket.
            if clock_first[3] == "period_start":
                book.left = left
        book.move("boundary")
        loose, trip = False, 0
        charge: tuple[int, int] | None = None  # clock and player who drew an offensive foul
        while index < len(events) and events[index][0] < stop:
            event = events[index]
            seq, period, remaining, kind, who, up, down = event
            index += 1
            clock(event)
            scored = up - down
            who_side = sides.get(who or "", -1)
            role = actors.get(seq, {})
            if not known:
                if kind == "foul" and role.get(2) is None and role.get(1) is not None:
                    technical = (who_side, role[1])
                if scored:
                    book.margin += scored
                    book.move("unresolved")
                continue
            if kind == "shot" and who_side == own and seq in shots and role.get(1) is not None:
                shooter, helper, blocker = role[1], role.get(2), role.get(3)
                value = shots[seq][0]
                p, miss = rates.shot(shots[seq]), rates.board * rates.second
                made = scored != 0
                hand = ASSIST_SHARE if made and helper is not None else 0.0

                def offence(component: str, share: float, s: int = shooter, h: int | None = helper, part: float = hand) -> list[Part]:  # noqa: E501  # fmt: skip
                    out: list[Part] = [(own, s, component, True, share * (1 - part))]
                    if part and h is not None:
                        out.append((own, h, "passing", True, share * part))
                    return out

                book.e = p * value + (1 - p) * miss
                expected = p * book.chance_at(value, 0.0) + (1 - p) * book.chance_at(0, miss)
                book.move([*offence("quality", 0.5), *spread(other, seq, "quality", False, 0.5)], expected)  # noqa: E501  # fmt: skip
                book.margin += scored
                book.e, loose = (0.0, False) if made else (miss, True)
                if not made and blocker is not None:
                    book.move([(own, shooter, "making", True, 0.5), (other, blocker, "making", False, 0.5)])  # noqa: E501  # fmt: skip
                else:
                    book.move(offence("making", 1.0))
                trip = 0
            elif kind == "rebound" and loose and trip == 0 and who_side >= 0:
                loose = False
                book.e = rates.second if who_side == own else 0.0
                name, got = role.get(1), who_side == own
                mine: list[Part] = [(who_side, name, "rebound", got, 0.5)] if name is not None else spread(who_side, seq, "rebound", got, 0.5)  # noqa: E501  # fmt: skip
                book.move([*mine, *spread(1 - who_side, seq, "rebound", not got, 0.5)])
            elif kind == "turnover" and who_side == own:
                loser, thief = role.get(1), role.get(2)
                if thief is None and charge is not None and charge[0] == remaining:
                    thief = charge[1]
                share = 1.0 if thief is None else 0.5
                parts: list[Part] = [(own, loser, "turnover", True, share)] if loser is not None else spread(own, seq, "turnover", True, share)  # noqa: E501  # fmt: skip
                if thief is not None:
                    parts.append((other, thief, "turnover", False, 0.5))
                book.e, loose = 0.0, False
                book.move(parts)
            elif kind == "foul" and who_side == own:
                if role.get(2) is not None:
                    charge = (remaining, role[2])
                elif role.get(1) is not None:
                    technical = (own, role[1])
            elif kind == "foul" and who_side == other:
                attempts = 0
                for later in events[index:]:
                    if later[0] >= stop or later[1:3] != (period, remaining) or later[3] in ("shot", "turnover", "foul"):  # noqa: E501  # fmt: skip
                        break
                    attempts += later[3] == "free_throw" and later[4] == who_other(home, away, who)
                fouler, fouled = role.get(1), role.get(2)
                if fouled is None:
                    if fouler is not None:
                        technical = (other, fouler)
                elif attempts:
                    tail = (1 - rates.free_throw) * rates.board_free_throw * rates.second
                    book.e = attempts * rates.free_throw + tail
                    trip, loose = attempts, False
                    against: list[Part] = [(other, fouler, "foul", False, 0.5)] if fouler is not None else spread(other, seq, "foul", False, 0.5)  # noqa: E501  # fmt: skip
                    book.move([(own, fouled, "foul", True, 0.5), *against])
            elif kind == "free_throw" and who_side == own and trip and role.get(1) is not None:
                trip -= 1
                book.margin += scored
                last = rates.board_free_throw * rates.second
                if trip:
                    book.e = trip * rates.free_throw + (1 - rates.free_throw) * last
                else:
                    book.e, loose = (0.0, False) if scored else (last, True)
                book.move([(own, role[1], "free_throw", True, 1.0)])
            elif kind == "free_throw" and who_side >= 0 and role.get(1) is not None:
                # No personal foul opened this trip: a technical, with the ball unaffected.
                sign = 1 if who_side == 0 else -1
                before = (book.points, book.chance)
                book.margin += sign
                full = book.chance_at(0, book.e)
                book.margin -= sign
                level = before[1] + rates.free_throw * (full - before[1])
                to: list[Part] | str = "technical"
                if technical is not None and technical[0] == 1 - who_side:
                    to = [(technical[0], technical[1], "foul", technical[0] == own, 1.0)]
                _fractional(book, to, sign * rates.free_throw, level)
                book.margin += scored
                book.move([(who_side, role[1], "free_throw", who_side == own, 1.0)])
            elif scored:
                book.margin += scored
                book.move("unresolved")
        if known and book.e:
            seq = max(stop - 1, first)
            book.e = 0.0
            book.move([*spread(own, seq, "expired", True, 0.5), *spread(other, seq, "expired", False, 0.5)])  # noqa: E501  # fmt: skip
    book.side, book.e = 0, 0.0
    for event in events[index:]:
        book.margin += event[5] - event[6]
    book.move("end", 1.0 if book.margin > 0 else 0.0)
    return GameAttribution(
        game_id, round(book.margin),
        {k: (v[0], v[1]) for k, v in book.credits.items()},
        {k: (v[0], v[1]) for k, v in book.buckets.items()},
    )  # fmt: skip


def who_other(home: str, away: str, team: str | None) -> str:
    return away if team == home else home


def _fractional(book: _Ledger, to: Sequence[Part] | str, points: float, chance: float) -> None:
    """Move to a level that is not a whole score, such as an expected free throw."""
    target = book.points + points
    offset = target - (book.margin + book.side * (book.e - book.rates.possession / 2))
    if book.side:
        kept = book.e
        book.e += book.side * offset
        book.move(to, chance)
        book.e = kept
    else:
        whole = book.margin
        book.margin = whole + offset
        book.move(to, chance)
        book.margin = whole
