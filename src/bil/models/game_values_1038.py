"""Player values learned from game margins, around a prior known that morning (#1038).

A home margin is home court, rest, a size times the prior's sum, corrections to what the prior's
features are worth, the players' own values and noise. Corrections and values fade to none, so a
player without evidence keeps his prior. The model is linear and Gaussian and is updated after each
day. The design is registered on #1038.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from bil.models.spm_1038 import spd

Array = NDArray[np.float64]
Index = NDArray[np.int64]
NOISE = 12.5
YEAR = 365.25
#: Home court, rest, and the size of the prior: known beforehand, and drift per square root of a year
KNOWN = np.array([3.0, 0.0, 1.0])
UNSURE = np.array([2.0, 1.0, 0.5])
DRIFT = np.array([0.5, 0.25, 0.1])
FREE = len(KNOWN)


@dataclass(frozen=True)
class Settings:
    """SDs in points, half-lives in days."""

    player: float = 2.0
    player_life: float = 800.0
    feature: float = 0.2
    feature_life: float = 1600.0


def recent_minutes(
    team: Index, order: Index, player: Index, minutes: Array, window: int = 10
) -> tuple[Index, Index, Array]:
    """Who should play in each team game and how much, from the team's earlier games alone.

    ``order`` numbers a team's games in time. A row is a player with minutes in a game. Returned are
    row numbers of a team game (any one row of it), players and minutes that add up to 240. Someone
    whose latest earlier game was for another team is left out; sitting out counts as nothing.
    """
    by_time = np.lexsort((player, team, order))
    last_team: dict[int, int] = {}
    past: dict[int, list[dict[int, float]]] = {}
    rows, who, size = [], [], []
    start = 0
    moments = order[by_time]
    while start < len(by_time):
        end = int(np.searchsorted(moments, moments[start], side="right"))
        now = by_time[start:end]
        games: dict[int, tuple[int, dict[int, float]]] = {}
        for i in now:
            games.setdefault(int(team[i]), (int(i), {}))[1][int(player[i])] = float(minutes[i])
        for t, (row, _) in games.items():
            total: dict[int, float] = {}
            for g in past.get(t, [])[-window:]:
                for p, m in g.items():
                    if last_team[p] == t:
                        total[p] = total.get(p, 0.0) + m
            whole = sum(total.values())
            if whole > 0:
                rows += [row] * len(total)
                who += list(total)
                size += [240 * m / whole for m in total.values()]
        for t, (_, played) in games.items():
            past.setdefault(t, []).append(played)
            last_team.update(dict.fromkeys(played, t))
        start = end
    return np.array(rows, dtype=np.int64), np.array(who, dtype=np.int64), np.array(size)


def without(x: Array, direction: Array) -> Array:
    """Rows of ``x`` with the part along ``direction`` taken out."""
    size = float(np.linalg.norm(direction))
    if size == 0:
        return x
    unit = direction / size
    out: Array = x - np.outer(x @ unit, unit)
    return out


class Filter:
    """What is known of the free terms, the features and the players, day after day.

    Players must be numbered in the order in which they first appear: those not yet seen are
    independent of everything and are left out of the sums.
    """

    def __init__(self, features: int, players: int, s: Settings) -> None:
        self.features, self.base, self.s = features, FREE + features, s
        size = self.base + players
        self.mean = np.zeros(size)
        self.mean[:FREE] = KNOWN
        self.start = np.r_[
            UNSURE**2, np.full(features, s.feature**2), np.full(players, s.player**2)
        ]
        self.cov = np.diag(self.start)
        self.seen = self.base
        self.day: int | None = None

    def move(self, day: int) -> None:
        if self.day is not None and day != self.day:
            gap, n = day - self.day, self.seen
            if gap < 0:
                raise ValueError("days must not go back")
            keep = np.r_[
                np.ones(FREE),
                np.full(self.features, 2.0 ** (-gap / self.s.feature_life)),
                np.full(n - self.base, 2.0 ** (-gap / self.s.player_life)),
            ]
            new = self.start[:n] * (1 - keep**2)
            new[:FREE] = DRIFT**2 * gap / YEAR
            self.mean[:n] *= keep
            part = self.cov[:n, :n]
            part *= keep[:, None]
            part *= keep
            part[np.diag_indices(n)] += new
        self.day = day

    def see(self, players: int) -> None:
        """The first ``players`` players may appear from now on."""
        self.seen = max(self.seen, self.base + players)

    def forecast(self, x: Array) -> tuple[Array, Array]:
        """Means of some games and their covariance, noise included. ``x`` covers those seen."""
        n = self.seen
        out: Array = x @ self.mean[:n]
        spread: Array = x @ self.cov[:n, :n] @ x.T + NOISE**2 * np.eye(len(x))
        return out, spread

    def learn(self, x: Array, y: Array) -> None:
        n = self.seen
        mean, spread = self.forecast(x)
        side = self.cov[:n, :n] @ x.T
        gain = spd(spread, side.T).T
        self.mean[:n] += gain @ (y - mean)
        self.cov[:n, :n] -= gain @ side.T


@dataclass(frozen=True)
class Games:
    """Games in the order of time, and who was expected to play in them (one entry per player)."""

    day: Index
    season: Index
    y: Array
    home: Array
    rest: Array
    game: Index  # of each entry, not falling
    player: Index  # of each entry, numbered by first appearance
    size: Array  # of each entry: minutes / 48, negative for the away team
    prior: Array  # of each entry: net points per 100
    x: Array  # of each entry: features scaled, the part along the prior taken out
    learn: Games | None = None  # the same games with other entries to learn from


@dataclass(frozen=True)
class Run:
    mean: Array  # forecast of each game
    spread: Array  # its variance
    likelihood: Array  # log density of each day's games, on the first game of the day
    value: Array  # value of each entry that morning, if asked for


def design(g: Games, at: slice, first: int, last: int, columns: int) -> Array:
    """Games ``first`` to ``last``, one row each, over the terms seen so far."""
    row = g.game[at] - first
    x = np.zeros((last - first, columns))
    x[:, 0], x[:, 1] = g.home[first:last], g.rest[first:last]
    part = np.column_stack([g.prior[at], g.x[at]]) * g.size[at][:, None]
    np.add.at(x[:, 2 : 3 + g.x.shape[1]], row, part)
    np.add.at(x, (row, FREE + g.x.shape[1] + g.player[at]), g.size[at])
    return x


def run(g: Games, s: Settings, values: bool = False) -> Run:
    """Forecast every day from the days before it."""
    n = len(g.y)
    players = max(int(np.max(p.player)) for p in (g, g.learn) if p is not None)
    f = Filter(g.x.shape[1], players + 1, s)
    mean, spread, likely = np.zeros(n), np.zeros(n), np.zeros(n)
    value = np.full(len(g.game), np.nan)
    cuts: Index = np.append(np.flatnonzero(np.diff(g.day, prepend=g.day[0] - 1)), n)
    bounds = np.searchsorted(g.game, cuts)
    for i in range(len(cuts) - 1):
        first, last = int(cuts[i]), int(cuts[i + 1])
        at = slice(int(bounds[i]), int(bounds[i + 1]))
        f.move(int(g.day[first]))
        f.see(int(np.max(g.player[at])) + 1)
        if g.learn is not None:
            known = slice(*np.searchsorted(g.learn.game, [first, last]).tolist())
            f.see(int(np.max(g.learn.player[known])) + 1)
        x = design(g, at, first, last, f.seen)
        mean[first:last], wide = f.forecast(x)
        spread[first:last] = np.diag(wide)
        miss = g.y[first:last] - mean[first:last]
        _, log = np.linalg.slogdet(wide)
        likely[first] = -0.5 * (
            miss @ np.linalg.solve(wide, miss) + log + len(miss) * np.log(2 * np.pi)
        )
        if values:
            value[at] = (
                f.mean[2] * g.prior[at]
                + g.x[at] @ f.mean[FREE : f.base]
                + f.mean[f.base + g.player[at]]
            )
        if g.learn is not None:
            x = design(g.learn, known, first, last, f.seen)
        f.learn(x, g.y[first:last])
    return Run(mean, spread, likely, value)


def scales(sums: Array, season: Index, seasons: Sequence[int]) -> tuple[Array, Index]:
    """SD of each feature's game sum in its first recorded season, and the season of first use."""
    size, start = np.full(sums.shape[1], np.nan), np.full(sums.shape[1], 9999)
    for s in seasons:
        part = sums[season == s]
        new = np.isnan(size) & ((part != 0).mean(0) > 0.5)
        size[new], start[new] = part.std(0)[new], s + 1
    return size, start
