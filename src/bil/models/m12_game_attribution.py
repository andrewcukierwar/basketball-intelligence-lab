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
Throw = tuple[int, int, str]  # which, of how many, and its kind
NORMAL, TECHNICAL, KEPT = "normal", "technical", "kept"  # kept: flagrant or clear path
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
    board: float  # share of rebounds of missed shots taken by the offence
    board_free_throw: float

    def shot(self, shot: Shot) -> float:
        value, cell = shot
        return self.make.get(cell, self.make[value])

    def trip(self, throws: int, kept: bool) -> float:
        """Points still expected with ``throws`` free throws left."""
        after = self.possession if kept else 0.0
        if not kept and throws:
            after = (1 - self.free_throw) * self.board_free_throw * self.second
        return throws * self.free_throw + after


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
        # Straight lines between even scores, so the chance never leaves its bounds.
        step = int(e // 2)
        low = self.win(m + s * (extra + 2 * step), self.left, -s, self.bonus)
        if e == 2 * step:
            return low
        high = self.win(m + s * (extra + 2 * step + 2), self.left, -s, self.bonus)
        return low + (e / 2 - step) * (high - low)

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
    throws: Mapping[int, Throw],
    technicals: Mapping[int, bool],
    final: int,
    rates: Rates,
    win: WinModel,
    bonuses: Mapping[int, float],
) -> GameAttribution:
    """Walk one reviewed game. ``possessions`` rows are number, period, first and stop event,
    offence and status, as in ``m12_live_states.read_tables``. ``technicals`` holds technical
    fouls and whether they give a free throw. ``final`` is the recorded home margin."""
    book = _Ledger(win, rates)
    starts = [s[0] for s in stints]
    sides = {home: 0, away: 1}
    owed: list[tuple[int, int | None, tuple[int, int]]] = []  # technicals: side, player, clock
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

    def kept_after(at: int, stop: int, team: str, again: bool) -> bool:
        """Did the offence keep the ball after the free throw at ``at``?"""
        if throws[events[at][0]][2] == KEPT:
            return True
        for seq, _, _, kind, who, _, _ in events[at + 1 :]:
            if seq >= stop:
                break
            if who == team and kind == "rebound":
                return False
            if who == team and (kind in ("shot", "turnover") or throws.get(seq, (0, 0, ""))[2] in (NORMAL, KEPT)):  # noqa: E501  # fmt: skip
                return True
        return again

    for row, (number, part, _, stop, team, status) in enumerate(possessions):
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
        after = possessions[row + 1] if row + 1 < len(possessions) else None
        again = after is not None and after[1] == part and after[4] == team and after[5] == "accepted"  # noqa: E501  # fmt: skip
        loose, trip, kept = False, 0, False
        flagrant: tuple[int, tuple[int, int]] | None = None  # last foul by the offence
        charge: tuple[int, int] | None = None  # clock and player who drew an offensive foul
        while index < len(events) and events[index][0] < stop:
            event = events[index]
            seq, period, remaining, kind, who, up, down = event
            index += 1
            clock(event)
            scored = up - down
            who_side = sides.get(who or "", -1)
            role = actors.get(seq, {})
            now = (period, remaining)
            throw = throws.get(seq)
            if seq in technicals:
                if technicals[seq] and who_side >= 0:
                    owed.append((who_side, role.get(1), now))
                continue
            if not known:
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
                if role.get(1) is not None:
                    flagrant = (role[1], now)
            elif kind == "foul" and who_side == other:
                opened = _trip_after(events, index, stop, now, team, who, throws, technicals)
                if opened is not None:
                    at, trip = opened
                    kept, loose = kept_after(at, stop, team or "", again), False
                    book.e = rates.trip(trip, kept)
                    fouler, fouled = role.get(1), role.get(2)
                    drawn: list[Part] = [(own, fouled, "foul", True, 0.5)] if fouled is not None else spread(own, seq, "foul", True, 0.5)  # noqa: E501  # fmt: skip
                    against: list[Part] = [(other, fouler, "foul", False, 0.5)] if fouler is not None else spread(other, seq, "foul", False, 0.5)  # noqa: E501  # fmt: skip
                    book.move([*drawn, *against])
            elif throw is not None and who_side == own and throw[2] != TECHNICAL and role.get(1) is not None:  # noqa: E501  # fmt: skip
                if trip != throw[1] - throw[0] + 1:  # no foul was found for this trip
                    trip = throw[1] - throw[0] + 1
                    last = next((i for i in range(index - 1, len(events)) if events[i][0] < stop and throws.get(events[i][0], (0, 1, ""))[:2] == (throw[1], throw[1])), index - 1)  # noqa: E501  # fmt: skip
                    kept = kept_after(last, stop, team or "", again)
                    book.e = rates.trip(trip, kept)
                    book.move("unresolved")
                trip -= 1
                book.margin += scored
                if trip or kept:
                    book.e, loose = rates.trip(trip, kept), False
                else:
                    missed = not scored
                    book.e, loose = (rates.board_free_throw * rates.second if missed else 0.0), missed  # noqa: E501  # fmt: skip
                book.move([(own, role[1], "free_throw", True, 1.0)])
            elif throw is not None and who_side >= 0 and role.get(1) is not None:
                # A technical, or the defence's trip after the offence's flagrant: the possession
                # is worth what it was, and each throw is charged to whoever gave it away.
                sign, giver = 1 if who_side == 0 else -1, None
                if throw[2] == TECHNICAL:
                    debt = next((d for d in owed if d[0] == 1 - who_side and d[2] == now), None)
                    if debt is not None:
                        owed.remove(debt)
                        giver = debt[1]
                elif flagrant is not None and flagrant[1] == now:
                    giver = flagrant[0]
                before = book.chance
                book.margin += sign
                full = book.chance_at(0, book.e)
                book.margin -= sign
                level = before + rates.free_throw * (full - before)
                to: list[Part] | str = "technical"
                if giver is not None:
                    to = [(1 - who_side, giver, "foul", who_side != own, 1.0)]
                _fractional(book, to, sign * rates.free_throw, level)
                book.margin += scored
                book.move([(who_side, role[1], "free_throw", who_side == own, 1.0)])
            elif scored:
                book.margin += scored
                book.move("unresolved")
        if known and book.e and not (kept and again):
            book.e = 0.0
            if after is None or after[1] != part:  # the period ran out
                seq = stop - 1
                book.move([*spread(own, seq, "expired", True, 0.5), *spread(other, seq, "expired", False, 0.5)])  # noqa: E501  # fmt: skip
            else:
                book.move("unresolved")
    book.side, book.e = 0, 0.0
    for event in events[index:]:
        book.margin += event[5] - event[6]
    if round(book.margin) != final:
        raise ValueError(f"{game_id}: events give {book.margin}, the record says {final}")
    book.move("end", 1.0 if final > 0 else 0.0)
    return GameAttribution(
        game_id, final,
        {k: (v[0], v[1]) for k, v in book.credits.items()},
        {k: (v[0], v[1]) for k, v in book.buckets.items()},
    )  # fmt: skip


def _trip_after(
    events: Sequence[Event], index: int, stop: int, now: tuple[int, int], team: str | None,
    fouling: str | None, throws: Mapping[int, Throw], technicals: Mapping[int, bool],
) -> tuple[int, int] | None:  # fmt: skip
    """The last throw's position and the length of the trip a foul leads to, if any."""
    length = 0
    for i in range(index, len(events)):
        seq, period, remaining, kind, who, _, _ = events[i]
        if seq >= stop or (period, remaining) != now or kind in ("shot", "turnover"):
            return None
        if kind == "foul" and who == fouling and seq not in technicals and not length:
            return None  # the later foul owns the throws
        throw = throws.get(seq)
        if throw is None or throw[2] == TECHNICAL or who != team:
            continue
        if not length and throw[0] != 1:
            return None
        length = throw[1]
        if throw[0] == length:
            return i, length
    return None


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
