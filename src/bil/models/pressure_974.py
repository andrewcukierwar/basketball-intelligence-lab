"""Short-memory shot pressure and projected rotation corrections to JALEN (#974)."""

from __future__ import annotations

import math
from collections import defaultdict, deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from itertools import groupby

import numpy as np
from numpy.typing import NDArray

from bil.models.bil_joint_context import Minutes
from bil.models.m12_direct_margin_v2 import GameExampleV2 as Game

Array = NDArray[np.float64]


@dataclass(frozen=True)
class Side:
    late: int
    threes_above: float
    # player -> minutes and screen assists
    played: Mapping[int, tuple[float, int]]


@dataclass
class Player:
    last: int = 0
    minutes: float = 0.0
    excess: float = 0.0
    recent: deque[tuple[int, float]] = field(default_factory=lambda: deque(maxlen=10))

    def fade(self, day: int) -> float:
        return float(0.5 ** ((day - self.last) / 130))

    def update(self, day: int, played: float, screens: int, rate: float) -> None:
        self.recent.append((day, played))
        self.minutes = self.minutes * self.fade(day) + played
        self.excess = self.excess * self.fade(day) + screens - rate * played
        self.last = day

    def project(self, day: int, projected: float) -> tuple[float, float]:
        recent = [m for d, m in self.recent if day - d <= 120]
        weight = self.fade(day)
        return (
            sum(recent) / len(recent) if recent else projected,
            36 * self.excess * weight / (400 + self.minutes * weight),
        )


@dataclass
class Team:
    last: int = 0
    late: float = 0.0
    threes: float = 0.0
    games: float = 0.0

    def fade(self, day: int) -> float:
        return float(0.5 ** ((day - self.last) / 2))

    def update(self, day: int, own: Side, other: Side) -> None:
        weight = self.fade(day)
        self.late = self.late * weight + own.late - other.late
        self.threes = self.threes * weight + own.threes_above - other.threes_above
        self.games = self.games * weight + 1
        self.last = day

    def project(
        self, day: int, minutes: Mapping[int, float], players: Mapping[int, Player]
    ) -> Array:
        if not math.isclose(sum(minutes.values()), 240, abs_tol=1e-5) or min(minutes.values()) < 0:
            raise ValueError("expected a projected 240-minute rotation")
        w = self.fade(day)
        scale = w / (8 + self.games * w)
        load = screens = 0.0
        for pid, m in minutes.items():
            usual, rate = players[pid].project(day, m)
            load += m * usual / 48
            screens += m * rate / 48
        return np.array([self.late * scale, self.threes * scale, load, screens])


def features(
    games: Sequence[Game], minutes: Minutes, history: Mapping[tuple[int, str], Side]
) -> Array:
    """Games in chronological order. The last date needs no observations at all."""
    teams: defaultdict[str, Team] = defaultdict(Team)
    players: defaultdict[int, Player] = defaultdict(Player)
    total_minutes = total_screens = 0.0
    rows = []
    last = 0
    for date, group in groupby(games, key=lambda g: g.day):
        day = date.toordinal()
        if day <= last:
            raise ValueError("unordered games")
        last = day
        today = list(group)
        for g in today:
            home, away = (
                teams[t].project(day, minutes[g.game_id, t], players)
                for t in (g.home_team, g.away_team)
            )
            rows.append(home - away)
        if date == games[-1].day:
            break
        played = []
        for g in today:
            h, a = g.home_team, g.away_team
            one, two = history[g.game_id, h], history[g.game_id, a]
            teams[h].update(day, one, two)
            teams[a].update(day, two, one)
            for side in (one, two):
                for pid, (m, s) in side.played.items():
                    played.append((pid, m, s))
                    total_minutes += m
                    total_screens += s
        for pid, m, s in played:
            players[pid].update(day, m, s, total_screens / total_minutes)
    return np.stack(rows)


def corrections(x: Array, seasons: NDArray[np.int64], residuals: Array) -> Array:
    """Each season gets a new scale and fit, using only earlier seasons."""
    out = np.zeros(len(seasons))
    for year in np.unique(seasons[seasons >= 2020]):
        train = seasons < year
        if not train.any():
            raise ValueError("no training games")
        scaled = (x / (x[train].std(axis=0) + 1e-6)).clip(-4, 4)
        prior = scaled[train]
        beta = np.linalg.solve(
            prior.T @ prior + 3000 * np.eye(x.shape[1]), prior.T @ residuals[train]
        )
        out[seasons == year] = scaled[seasons == year] @ beta
    return out
