"""Win chance, margin and total while a game is on, from its events so far (#803).

``Tracker`` reads one event at a time and never looks ahead, so a replay and a live feed go through
the same code. ``forecast`` is #796's selected model: the pregame forecast, score, clock, who has
the ball and the bonus. ``bil.evaluation.m13_inplay`` fits ``inplay.json`` and tests this very file.
The web server imports it, so it uses only the standard library.
"""

from __future__ import annotations

import json
from bisect import bisect_right
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from math import erf, exp, sqrt
from pathlib import Path
from typing import Any

FIT = Path(__file__).with_name("inplay.json")
GAME, QUARTER, OVERTIME = 2880.0, 720.0, 300.0
#: team fouls after which the next one sends the opponent to the line: in a quarter, in overtime,
#: and in the last two minutes of either
BONUS, BONUS_OVERTIME, BONUS_LATE = 4, 3, 1
LATE = 120.0
MOST_POINTS = 3  # from one event to the next
CLUTCH_SECONDS, CLUTCH_MARGIN = 300.0, 5
WIDE = 1.2816  # standard deviations to the edge of an 80% range
HOME, AWAY = 0, 1
STALE = 60.0  # seconds without news after which a forecast is not live
PARTS = (
    "First quarter",
    "Second quarter",
    "Third quarter",
    "Fourth quarter",
    "Last two minutes",
    "Overtime",
)


@dataclass(frozen=True)
class Event:
    """One line of play-by-play, whatever feed it came from.

    ``left`` is seconds left in the period and ``score`` the score after the event, if it says so.
    ``side`` is the team that acted. ``kind`` is one of ``KINDS`` or anything else, which only
    moves the clock.
    """

    number: int
    period: int
    left: float
    kind: str
    side: int | None = None
    score: tuple[int, int] | None = None
    team_foul: bool = False  # counts toward the bonus
    keeps_ball: bool = False  # a free throw that is not the last or came with possession; a miss
    worth: int | None = None  # points this event must add, if the feed says what it was


KINDS = ("period_start", "made_shot", "missed_shot", "free_throw", "rebound", "turnover",
         "foul", "jump_ball", "final")  # fmt: skip


class Broken(ValueError):
    """The feed contradicts itself, so no forecast can be given."""


@dataclass
class Tracker:
    """The state of a game after the events so far."""

    period: int = 1
    left: float = QUARTER  # in this period
    score: tuple[int, int] = (0, 0)
    ball: int | None = None
    fouls: list[int] = field(default_factory=lambda: [0, 0])
    late: list[int] = field(default_factory=lambda: [0, 0])
    first: int | None = None  # who won the opening tip
    number: int = -1
    doubt: tuple[int, int] | None = None  # a score that has not been confirmed
    basket: tuple[int, float] | None = None  # the newest made shot, until the clock moves
    over: bool = False

    def add(self, e: Event) -> None:
        if self.over:
            if e.kind in ("final", "other") and e.score in (None, self.score):
                return  # said twice
            raise Broken(f"event {e.number} comes after the end")
        if not 0 <= e.left <= (QUARTER if e.period <= 4 else OVERTIME):
            raise Broken(f"event {e.number} has an impossible clock")
        if e.period < self.period or (e.period == self.period and e.left > self.left + 0.05):
            raise Broken(f"event {e.number} goes back in time")
        if e.kind == "final":
            self._end(e)
        if e.period > self.period:
            if e.period > self.period + 1:
                raise Broken(f"event {e.number} skips a period")
            if e.period > 4 and self.doubt is None and self.score[0] != self.score[1]:
                raise Broken("overtime without a tie")
            self.period, self.fouls, self.late = e.period, [0, 0], [0, 0]
            # The team that lost the tip starts the second and third quarters.
            self.ball = self.basket = None
            if self.first is not None and e.period <= 4:
                self.ball = self.first if e.period == 4 else 1 - self.first
        self.left, self.number = e.left, e.number
        if e.score is not None:
            self._points(e.score, e.side, e.worth)
        if e.kind == "foul" and e.team_foul and e.side is not None:
            self.fouls[e.side] += 1
            self.late[e.side] += e.left <= LATE
        self._ball(e)

    def _end(self, e: Event) -> None:
        """The end must follow from what came before it."""
        if e.period != self.period or e.period < 4 or e.left > 0:
            raise Broken("the game ends too early")
        if self.doubt is not None or (e.score is not None and e.score != self.score):
            raise Broken("the final score does not follow from the plays")
        if self.score[0] == self.score[1]:
            raise Broken("the game ends in a tie")
        self.over = True

    def _points(self, new: tuple[int, int], side: int | None, worth: int | None) -> None:
        """Take a score that one basket can explain. Hold any other until the next one agrees.

        So one wrong line changes nothing, while a corrected score is taken one event late.
        """

        def near(old: tuple[int, int]) -> bool:
            gain = [b - a for a, b in zip(old, new, strict=True)]
            if side is None:
                return min(gain) == 0 and max(gain) <= MOST_POINTS
            fits = gain[side] == worth if worth else 1 <= gain[side] <= MOST_POINTS
            return gain[1 - side] == 0 and fits

        fits = near(self.score) or (self.doubt is not None and near(self.doubt))
        self.score, self.doubt = (new, None) if fits else (self.score, new)

    def _ball(self, e: Event) -> None:
        if e.kind == "jump_ball":
            self.ball = e.side  # None if the feed does not say who got it
        if e.side is None:
            return
        if e.kind in ("missed_shot", "rebound"):
            self.ball = e.side
        elif e.kind in ("made_shot", "turnover"):
            self.ball = 1 - e.side
        elif e.kind == "free_throw" and not e.keeps_ball:
            self.ball = 1 - e.side
        if e.kind == "made_shot":
            self.basket = e.side, e.left
        elif e.kind == "foul" and e.team_foul and self.basket == (1 - e.side, e.left):
            self.ball = 1 - e.side  # fouled on the made shot, so a free throw follows
        if self.first is None and self.period == 1 and self.ball is not None:
            # A shot or a turnover shows who had the ball first; a jump ball says it outright.
            self.first = e.side

    def seconds(self) -> float:
        """Seconds left in regulation, or in the current overtime."""
        return self.left + QUARTER * max(4 - self.period, 0)

    def state(self) -> dict[str, float]:
        """#796's state."""
        return {
            "period": self.period, "left": self.seconds(), "margin": self.score[0] - self.score[1],
            "total": sum(self.score), "home_ball": {None: 0.0, HOME: 1.0, AWAY: -1.0}[self.ball],
            "home_fouls": self.fouls[0], "away_fouls": self.fouls[1],
            "home_late_fouls": self.late[0], "away_late_fouls": self.late[1],
        }  # fmt: skip


def bonus(s: Mapping[str, float]) -> tuple[bool, bool]:
    """Whether the home and the away team shoot free throws at the other's next foul."""
    limit = BONUS if s["period"] <= 4 else BONUS_OVERTIME
    home, away = (
        bool(s[f"{other}_fouls"] >= limit or s[f"{other}_late_fouls"] >= BONUS_LATE)
        for other in ("away", "home")
    )
    return home, away


def features(s: Mapping[str, float], margin: float, total: float) -> dict[str, float]:
    """``m12_live.columns`` for one state. ``margin`` and ``total`` are the pregame forecasts."""
    left, period = s["left"] / GAME, s["period"]
    done = 1.0 - min(left, 1.0)
    quarter = (s["left"] - QUARTER * max(4 - period, 0)) / (QUARTER if period <= 4 else OVERTIME)
    m, points = s["margin"] / 10, s["total"] / 100
    late = exp(-s["left"] / LATE)
    close = exp(-abs(s["margin"]) / 4)
    free = bonus(s)
    pre, both, ball = margin / 10, total / 200, s["home_ball"]
    return {
        "time": left, "time2": left**2, "m_time": m * left, "m_time2": m * left**2,
        "m_late": m * late, "m3_late": max(-1.0, min(1.0, m)) ** 3 * late,
        "pre_time": pre * left, "pre_time2": pre * left**2,
        "ball": ball, "ball_time": ball * left, "ball_late": ball * late,
        "bonus": (free[0] - free[1]) * quarter, "both_bonus": sum(free) * quarter,
        "total_time": points * left, "total_time2": points * left**2, "close_late": close * late,
        "close": close * done, "pre_total": both * left, "pre_total2": both * left**2, "late": late,
    }  # fmt: skip


def normal(z: float) -> float:
    return 0.5 * (1 + erf(z / sqrt(2)))


def forecast(
    s: Mapping[str, float], margin: float, total: float, fit: Mapping[str, Any], over: bool = False
) -> dict[str, float]:
    """Home win chance, final margin and total, with 80% ranges."""
    if over:
        win = float(s["margin"] > 0)
        return {"win": win, "margin": s["margin"], "margin_low": s["margin"], "margin_high": s["margin"],
                "total": s["total"], "total_low": s["total"], "total_high": s["total"]}  # fmt: skip
    x = features(s, margin, total)
    slot = bisect_right(fit["edges"], s["left"]) - 1
    out: dict[str, float] = {}
    for name in ("margin", "total"):
        part = fit[name]
        mid = s[name] + sum(b * x[n] for n, b in part["beta"].items())
        sd = sqrt(max(part["variance"][slot], 0.25))
        # What is on the board cannot be taken off again.
        low = mid - WIDE * sd if name == "margin" else max(mid - WIDE * sd, s["total"])
        out |= {name: max(mid, low), f"{name}_low": low, f"{name}_high": mid + WIDE * sd}
        if name == "margin":
            out["win"] = normal(mid / sd)
    return out


def pregame(margin: float, total: float, fit: Mapping[str, Any]) -> dict[str, dict[str, float]]:
    """First quarter, first half, and how likely a close finish is."""
    out = {}
    for part in ("first_quarter", "first_half"):
        p = fit["periods"][part]
        m, t = margin * p["margin"]["share"], total * p["total"]["share"]
        out[part] = {
            "margin": m, "margin_low": m - WIDE * p["margin"]["sd"], "margin_high": m + WIDE * p["margin"]["sd"],
            "total": t, "total_low": t - WIDE * p["total"]["sd"], "total_high": t + WIDE * p["total"]["sd"],
            "lead": normal(m / p["margin"]["sd"]),
        }  # fmt: skip
    c = fit["clutch"]
    odds = exp(c["base"] + c["gap"] * abs(margin) / 10)
    out["clutch"] = {"chance": odds / (1 + odds), "win": normal(c["win"] * margin / 10)}
    return out


def in_clutch(s: Mapping[str, float]) -> bool:
    return s["period"] >= 4 and s["left"] <= CLUTCH_SECONDS and abs(s["margin"]) <= CLUTCH_MARGIN


def part(s: Mapping[str, float]) -> str:
    """The part of the game that a check counts this state in."""
    if s["period"] > 4:
        return "Overtime"
    if s["period"] == 4 and s["left"] <= LATE:
        return "Last two minutes"
    return PARTS[int(s["period"]) - 1]


def row(t: Tracker, margin: float, total: float, fit: Mapping[str, Any]) -> dict[str, Any]:
    """What a viewer sees now: the game and its forecast."""
    s = t.state()
    length = QUARTER if t.period <= 4 else OVERTIME
    before = min(t.period - 1, 4) * QUARTER + max(t.period - 5, 0) * OVERTIME
    return {
        "state": s, "number": t.number, "period": t.period, "left": t.left,
        "played": round(before + length - t.left, 1), "home": t.score[0], "away": t.score[1],
        "ball": None if t.ball is None else ("home", "away")[t.ball],
        "bonus": dict(zip(("home", "away"), bonus(s), strict=True)),
        "close": in_clutch(s), "checking": t.doubt is not None, "over": t.over,
        **forecast(s, margin, total, fit, t.over),
    }  # fmt: skip


def timeline(
    events: Iterable[Event], margin: float, total: float, fit: Mapping[str, Any]
) -> Iterator[dict[str, Any]]:
    """The game and its forecast after every event."""
    t = Tracker()
    for e in events:
        t.add(e)
        yield row(t, margin, total, fit)


def marks(rows: Iterable[Mapping[str, Any]]) -> Iterator[Mapping[str, Any]]:
    """The first state of each minute of play, so that a busy minute does not count more."""
    minute = -1.0
    for r in rows:
        if not r["over"] and r["left"] > 0 and r["played"] // 60 > minute:
            minute = r["played"] // 60
            yield r


def silence(period: int, left: float) -> float:
    """Seconds without a play after which the feed may be stuck. Stoppages were almost never longer
    in 2025-26: 222 seconds during play at the 99.9th percentile, 16.6 minutes at half-time at the
    99th."""
    if left > 0:
        return 300.0
    return 1200.0 if period == 2 else 420.0


def status(found: Mapping[str, Any] | None, checked: datetime, now: datetime) -> str:
    """How far one line of the live file can be trusted.

    ``waiting``: no play yet. ``held``: the feed made no sense, and this is the last state that did.
    ``delayed``: the watcher or the feed's files have stopped. ``quiet``: the files still arrive but
    hold no new play for longer than a stoppage lasts. Only ``live`` and ``final`` are current.
    """
    if found is None:
        return "waiting"
    if found["problem"]:
        return "held"
    if found["over"]:
        return "final"
    if (now - min(checked, datetime.fromisoformat(found["received"]))).total_seconds() > STALE:
        return "delayed"
    since = (now - datetime.fromisoformat(found["happened"])).total_seconds()
    return "quiet" if since > silence(found["period"], found["left"]) else "live"


def load() -> dict[str, Any]:
    found = json.loads(FIT.read_text())
    assert isinstance(found, dict)
    return found
