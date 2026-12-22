"""Team ratings filtered day by day from earlier games, with uncertainty (#785).

One linear Gaussian filter serves both evidence types: closing lines give market-implied ratings
and final margins give results-only ratings. A game is worth home rating minus away rating plus
home court, rest, back-to-back, travel, altitude and lineup news. Only rating differences are
identified, so the 30 ratings are held to a zero sum.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from itertools import product
from typing import Any

import numpy as np
from numpy.typing import NDArray

FloatArray = NDArray[np.float64]
CONTEXT = ("home_court", "rest", "back_to_back", "travel", "altitude", "news")
PRIOR_MEAN = (2.0, 0.0, 0.0, 0.0, 0.0, 0.7)
PRIOR_SD = (1.5, 1.0, 1.5, 2.0, 1.5, 0.5)
START_SD = 5.0
CARRY = 0.6  # share of a rating kept into the next season
SEASON_SD = 3.0
MAX_IDLE_DAYS = 14
DRIFT = (0.05, 0.1, 0.2, 0.3, 0.45)
BREAK = (0.0, 5.0, 10.0)
NOISE = {"market": (0.75, 1.0, 1.5, 2.0, 2.5, 3.0), "results": (11.0, 12.0, 13.0, 14.0)}


@dataclass(frozen=True)
class Settings:
    """Rating drift per day, extra drift per unit of new-player minutes, and one-game noise."""

    drift: float
    roster_break: float
    noise: float


class Filter:
    """Ratings and context effects after every observation given so far."""

    def __init__(self, teams: Sequence[str], settings: Settings) -> None:
        self.teams = {t: i for i, t in enumerate(sorted(teams))}
        self.settings = settings
        n = len(self.teams)
        self.centre = np.eye(n) - 1.0 / n
        self.mean = np.concatenate([np.zeros(n), np.array(PRIOR_MEAN)])
        self.cov = np.zeros((n + len(CONTEXT),) * 2)
        self.cov[:n, :n] = START_SD**2 * self.centre
        self.cov[n:, n:] = np.diag(np.square(PRIOR_SD))
        self.day: int | None = None
        self.season: int | None = None

    def advance(self, day: int, season: int) -> None:
        """Move to a day: ratings drift, and partly reset when the season changes."""
        n = len(self.teams)
        if self.day is not None and day < self.day:
            raise ValueError("days must not go backwards")
        if self.season is not None and season != self.season:
            self.mean[:n] *= CARRY
            self.cov[:n, :] *= CARRY
            self.cov[:, :n] *= CARRY
            self.cov[:n, :n] += SEASON_SD**2 * self.centre
            self.cov[n:, n:] += np.diag(np.square(PRIOR_SD) / 16.0)
        elif self.day is not None:
            idle = min(day - self.day, MAX_IDLE_DAYS)
            self.cov[:n, :n] += self.settings.drift**2 * idle * self.centre
        self.day, self.season = day, season

    def row(self, game: Mapping[str, Any]) -> FloatArray:
        n = len(self.teams)
        x = np.zeros(n + len(CONTEXT))
        x[self.teams[game["home"]]], x[self.teams[game["away"]]] = 1.0, -1.0
        x[n:] = [game[name] for name in CONTEXT]
        return x

    def _break_variance(self, game: Mapping[str, Any]) -> list[tuple[int, float]]:
        k = self.settings.roster_break
        return [(self.teams[game[s]], (k * game[f"{s}_new"]) ** 2) for s in ("home", "away")]

    def predict(self, game: Mapping[str, Any]) -> tuple[float, float]:
        """Expected margin and the standard deviation of that expectation."""
        x = self.row(game)
        extra = sum(v * float(self.centre[i] @ x[: len(self.teams)]) ** 2 for i, v in self._break_variance(game))  # noqa: E501  # fmt: skip
        return float(x @ self.mean), math.sqrt(max(float(x @ self.cov @ x) + extra, 0.0))

    def update(self, game: Mapping[str, Any], observed: float | None) -> float:
        """Learn one finished game; returns its log predictive density.

        A game with no observation still widens the ratings of teams with new players.
        """
        n, x = len(self.teams), self.row(game)
        for i, variance in self._break_variance(game):
            if variance:
                self.cov[:n, :n] += variance * np.outer(self.centre[i], self.centre[i])
        if observed is None:
            return 0.0
        gain = self.cov @ x
        total = float(x @ gain) + self.settings.noise**2
        miss = observed - float(x @ self.mean)
        self.mean = self.mean + gain * (miss / total)
        self.cov = self.cov - np.outer(gain, gain) / total
        self.cov = (self.cov + self.cov.T) / 2.0
        return -0.5 * (math.log(2.0 * math.pi * total) + miss * miss / total)

    def ratings(self) -> dict[str, tuple[float, float]]:
        """Each team's rating and standard deviation, relative to the league average."""
        return {
            t: (float(self.mean[i]), math.sqrt(max(float(self.cov[i, i]), 0.0)))
            for t, i in self.teams.items()
        }

    def effects(self) -> dict[str, tuple[float, float]]:
        n = len(self.teams)
        return {
            c: (float(self.mean[n + j]), math.sqrt(max(float(self.cov[n + j, n + j]), 0.0)))
            for j, c in enumerate(CONTEXT)
        }


def choose(
    games: Sequence[Mapping[str, Any]], observed: Mapping[str, float], kind: str
) -> tuple[Settings, float]:
    """Settings with the best one-step-ahead density of the filter's own evidence.

    Give it warm-up games only. Results of scored seasons never reach this choice.
    """
    teams = {g["home"] for g in games} | {g["away"] for g in games}
    base = Settings(0.0, 0.0, 1.0)
    best: tuple[float, Settings] | None = None
    for drift, roster_break, noise in product(DRIFT, BREAK, NOISE[kind]):
        settings = replace(base, drift=drift, roster_break=roster_break, noise=noise)
        state, total = Filter(sorted(teams), settings), 0.0
        for g in games:
            state.advance(g["ordinal"], g["season"])
            total += state.update(g, observed.get(g["game_id"]))
        if best is None or total > best[0]:
            best = (total, settings)
    if best is None:
        raise ValueError("no settings")
    return best[1], best[0]
