"""BIL-Joint's filter continued from last night instead of from 2014 (#865).

The filter only moves forward in time, so its state after yesterday's games is all that today's
ratings need. ``ratings`` runs the same steps as ``bil_joint.joint_ratings`` with the same
functions, starting from the newest saved state whose whole past still reads the same: the last
night's, or the one at the start of the season when a source corrected an old game. If neither
fits, it starts from the beginning. ``tests/test_live_runner.py`` holds it to the full filter.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from hashlib import sha256

import numpy as np

from bil.models import bil_joint as joint
from bil.models import bil_xrapm_pure as pure
from bil.models.bil_joint import FloatArray, IntArray, Prior, Settings

TOLERANCE = 1e-9  # points per 100; a new player can move an old box prior by rounding error


@dataclass(frozen=True)
class Read:
    """What one day gave the filter: its possessions, and the box prior of everyone it rated."""

    season: int
    wanted: bool
    blocks: str
    ids: IntArray
    prior: FloatArray  # offense and defense by target


@dataclass(frozen=True)
class Point:
    """The filter after ``day``. Players are NBA ids, as positions change when someone debuts."""

    day: int
    season: int
    seen: int
    ids: IntArray
    mean: FloatArray
    cov: FloatArray
    last_seen: dict[int, int]
    team: dict[int, int]


@dataclass(frozen=True)
class Saved:
    settings: Settings
    shot_seasons: tuple[int, ...]
    points: tuple[Point, ...] = ()
    read: dict[int, Read] = field(default_factory=dict)
    snapshots: dict[int, pure.Snapshot] = field(default_factory=dict)
    # This season's newcomers to the filter: day, offense and defense before their first game
    entered: dict[int, tuple[int, float, float]] = field(default_factory=dict)


def _digest(blocks: Sequence[pure.Block], players: IntArray) -> str:
    found = sha256()
    for b in blocks:
        team = sorted((int(players[p]), t) for p, t in b.team_of.items())
        found.update(repr((b.season, b.week, b.last_day, b.regular, team)).encode())
        for values in (players[b.players], b.gram, b.moment):
            found.update(np.ascontiguousarray(values).tobytes())
    return found.hexdigest()


def _present(state: IntArray, blocks: Sequence[pure.Block]) -> IntArray:
    return np.unique(np.concatenate([state, *(b.players for b in blocks)]))


def _reading(
    season: int, wanted: bool, blocks: Sequence[pure.Block], who: IntArray,
    prior: tuple[FloatArray, FloatArray], players: IntArray,
) -> Read:  # fmt: skip
    return Read(
        season, wanted, _digest(blocks, players), players[who],
        np.column_stack([p[who] for p in prior]),
    )  # fmt: skip


def _same(
    old: Read, season: int, wanted: bool, blocks: Sequence[pure.Block],
    prior: tuple[FloatArray, FloatArray], players: IntArray,
) -> bool:  # fmt: skip
    who = np.searchsorted(players, old.ids)
    if (who >= players.size).any() or not np.array_equal(players[who], old.ids):
        return False
    new = _reading(season, wanted, blocks, who, prior, players)
    return (
        (new.season, new.wanted, new.blocks) == (old.season, old.wanted, old.blocks)
        and np.abs(new.prior - old.prior).max(initial=0.0) <= TOLERANCE
    )  # fmt: skip


def ratings(
    blocks: Sequence[pure.Block], prior: Prior, players: IntArray,
    days: Sequence[tuple[int, int]], shot_seasons: Sequence[int],
    saved: Saved | None = None, s: Settings = joint.SETTINGS,
) -> tuple[dict[int, pure.Snapshot], Saved, int | None]:  # fmt: skip
    """``joint_ratings``, what to save for tomorrow, and the day it continued after, if any.

    The newest day must have no possessions yet: it is the day being forecast.
    """
    shape, shot, rules = joint.skill_shape(s), set(shot_seasons), s.filter
    full, partial = joint.evidence((0, 1, 2), s), joint.evidence((0, 1), s)
    season_of = {day: season for season, day in days}
    wanted = set(season_of)
    by_day: dict[int, list[pure.Block]] = {}
    for b in sorted(blocks, key=lambda b: (b.week, not b.regular)):
        if b.season >= pure.FIRST_FILTER_SEASON:
            by_day.setdefault(b.week, []).append(b)
            season_of[b.week] = b.season
    order = sorted(season_of)
    today = order[-1]
    if today in by_day:
        raise ValueError("the newest day already has possessions")

    def shrunk(day: int) -> tuple[FloatArray, FloatArray]:
        o, d = prior[day]
        return rules.shrink * o, rules.shrink * d

    point = None
    if saved and saved.settings == s and set(saved.shot_seasons) == shot:
        good = -1
        for day in order:
            old = saved.read.get(day)
            if old is None or not _same(
                old, season_of[day], day in wanted, by_day.get(day, []), shrunk(day), players
            ):
                break
            good = day
        known = sorted(d for d in saved.read if d <= good)
        usable = [p for p in saved.points if p.day <= good and known[: _count(order, p.day)] == order[: _count(order, p.day)]]  # noqa: E501  # fmt: skip
        point = max(usable, key=lambda p: p.day, default=None)

    last_seen = np.zeros(players.size, dtype=np.int64)
    team = np.full(players.size, -1)
    out: dict[int, pure.Snapshot] = {}
    read: dict[int, Read] = {}
    points: list[Point] = []
    entered: dict[int, tuple[int, float, float]] = {}
    if point is None or saved is None:
        state = joint._start(rules, shape)
        previous: int | None = None
        current: int | None = None
        seen = 0
    else:
        state = joint._State(np.searchsorted(players, point.ids), point.mean, point.cov.copy())
        for values, held in ((last_seen, point.last_seen), (team, point.team)):
            values[np.searchsorted(players, list(held))] = list(held.values())
        previous, current, seen = point.day, point.season, point.seen
        out = {d: v for d, v in saved.snapshots.items() if d <= point.day}
        read = {d: v for d, v in saved.read.items() if d <= point.day}
        points = [p for p in saved.points if p.day <= point.day and p.season < season_of[today]]
        entered = {p: v for p, v in saved.entered.items() if v[0] <= point.day}

    def keep(day: int, season: int) -> Point:
        return Point(
            day, season, seen, players[state.players], state.mean.copy(), state.cov.copy(),
            {int(players[i]): int(last_seen[i]) for i in np.flatnonzero(last_seen)},
            {int(players[i]): int(team[i]) for i in np.flatnonzero(team >= 0)},
        )  # fmt: skip

    for day in order:
        if point is not None and day <= point.day:
            continue
        if day == today and previous is not None and current is not None:
            points = [*(p for p in points if p.day != previous), keep(previous, current)]
        elif season_of[day] == season_of[today] != current and previous is not None and current:
            points = [keep(previous, current)]
        if current is not None and season_of[day] != current:
            state = joint._new_season(state, day, last_seen, rules, shape)
            entered = {}
        elif previous is not None:
            joint._drift(state, day - previous, rules, shape)
        previous, current = day, season_of[day]
        o, d = shrunk(day)
        todays = by_day.get(day, [])
        if day != today:
            who = _present(state.players, todays)
            read[day] = _reading(current, day in wanted, todays, who, (o, d), players)
        if day in wanted:
            if seen >= day:
                raise ValueError("a snapshot would include its own or later days")
            out[day] = joint._snapshot(state, players, (o, d), day, seen)
        new = np.setdiff1d(_present(state.players, todays), state.players)
        if new.size and state.players.size:
            middle = _middle(state, o, 0), _middle(state, d, 1)
            for p in new.tolist():
                entered[int(players[p])] = (
                    day, float(o[p, 0] - middle[0]), float(d[p, 0] - middle[1]),
                )  # fmt: skip
        for b in todays:
            state = joint._enter(state, b.players, rules, shape)
            k = state.players.size
            moved = []
            for i, p in enumerate(state.players.tolist()):
                t = b.team_of.get(p)
                if t is None:
                    continue
                if team[p] >= 0 and team[p] != t:
                    moved.append(i)
                team[p] = t
            if moved:
                at = pure.FIXED + np.array(moved)
                joint._widen(state, at, np.full(at.size, rules.trade_offense), shape)
                joint._widen(state, at + k, np.full(at.size, rules.trade_defense), shape)
            last_seen[b.players] = b.last_day
            joint._absorb(state, b, (o, d), full if b.regular and b.season in shot else partial)
            seen = max(seen, b.last_day)
    before = {d: v for d, v in out.items() if d < today}
    kept = replace(
        saved or Saved(s, tuple(sorted(shot))), settings=s, shot_seasons=tuple(sorted(shot)),
        points=tuple(points), read=read, snapshots=before, entered=entered,
    )  # fmt: skip
    return out, kept, point.day if point else None


def _middle(state: joint._State, prior: FloatArray, side: int) -> float:
    """What ``joint._snapshot`` takes off every rating so that they average zero."""
    start = pure.FIXED + side * state.players.size
    known = state.mean[0, start : start + state.players.size]
    return float((prior[state.players, 0] + known).mean())


def _count(order: Sequence[int], day: int) -> int:
    return int(np.searchsorted(order, day, side="right"))
