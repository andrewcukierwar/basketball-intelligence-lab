"""Estimated Skills: decayed, padded per-stat estimates tuned to predict the next game.

Each stat has its own per-game decay and padding, chosen on 2013-14 to 2016-17 games, which
precede both the label tuning and development seasons. This is EPM's published construction
rebuilt on box logs; the grid replaces its differential-evolution search.
"""

from __future__ import annotations

import bisect

import numpy as np
from numpy.typing import NDArray

from bil.models.plus2.features import BOX, Store

FloatArray = NDArray[np.float64]

# name -> (numerator, denominator) from [games, minutes, box...]
_AT = {name: 2 + i for i, name in enumerate(BOX)}
STATS: tuple[tuple[str, str], ...] = (
    ("fg2_pct", "fg2a"),
    ("fg3_pct", "fg3a"),
    ("ft_pct", "fta"),
    ("fg2a", "minutes"),
    ("fg3a", "minutes"),
    ("fta", "minutes"),
    ("oreb", "minutes"),
    ("dreb", "minutes"),
    ("ast", "minutes"),
    ("tov", "minutes"),
    ("stl", "minutes"),
    ("blk", "minutes"),
    ("pf", "minutes"),
    ("minutes", "games"),
)
DECAYS = (0.97, 0.985, 0.995, 1.0)
PADS = {"fga": (20.0, 60.0, 150.0, 400.0), "minutes": (25.0, 100.0, 300.0, 900.0),
        "games": (0.25, 1.0, 3.0, 8.0)}  # fmt: skip
TUNE = (2013, 2016)
SEASON_GAP_GAMES = 15


def _counts(values: list[float]) -> tuple[FloatArray, FloatArray]:
    fg2m = values[_AT["fgm"]] - values[_AT["fg3m"]]
    fg2a = values[_AT["fga"]] - values[_AT["fg3a"]]
    minutes = values[1]
    top = [fg2m, values[_AT["fg3m"]], values[_AT["ftm"]], fg2a]
    top += [values[_AT[n]] for n in ("fg3a", "fta", "oreb", "dreb", "ast", "tov", "stl", "blk", "pf")]  # noqa: E501  # fmt: skip
    top.append(minutes)
    bottom = [fg2a, values[_AT["fg3a"]], values[_AT["fta"]], *([minutes] * 10), 1.0]
    return np.array(top), np.array(bottom)


class Skills:
    def __init__(self, store: Store) -> None:
        lines: dict[int, list[tuple[int, int, FloatArray, FloatArray]]] = {}
        league: dict[int, list[FloatArray]] = {}
        for player, season, day, values, _ in store.lines:
            top, bottom = _counts(values)
            lines.setdefault(player, []).append((day, season, top, bottom))
            total = league.setdefault(season, [np.zeros(len(STATS)), np.zeros(len(STATS))])
            total[0] += top
            total[1] += bottom
        self.league = {s: t / np.maximum(b, 1.0) for s, (t, b) in league.items()}
        self.decay, self.pad = self._tune(lines)
        #: player -> (days, seasons, numerators, denominators) after each game
        self.state: dict[int, tuple[list[int], list[int], FloatArray, FloatArray]] = {}
        for player, games in lines.items():
            top, bottom = np.zeros(len(STATS)), np.zeros(len(STATS))
            tops, bottoms, last = [], [], None
            for _, season, num, den in games:
                if last is not None and season != last:
                    factor = self.decay ** (SEASON_GAP_GAMES * (season - last))
                    top, bottom = top * factor, bottom * factor
                top, bottom, last = top * self.decay + num, bottom * self.decay + den, season
                tops.append(top)
                bottoms.append(bottom)
            self.state[player] = (
                [g[0] for g in games],
                [g[1] for g in games],
                np.array(tops),
                np.array(bottoms),
            )

    def _mean(self, season: int) -> FloatArray:
        """The previous season's league rates."""
        return self.league.get(season - 1, self.league[min(self.league)])

    def _tune(
        self, lines: dict[int, list[tuple[int, int, FloatArray, FloatArray]]]
    ) -> tuple[FloatArray, FloatArray]:
        decays = np.array(DECAYS)[:, None]
        pads = np.array([PADS[d if d in PADS else "fga"] for _, d in STATS])  # stats x pads
        loss = np.zeros((len(DECAYS), len(STATS), pads.shape[1]))
        for games in lines.values():
            top = np.zeros((len(DECAYS), len(STATS)))
            bottom = np.zeros_like(top)
            last = None
            for _, season, num, den in games:
                if season > TUNE[1]:
                    break
                if last is not None and season != last:
                    factor = decays ** (SEASON_GAP_GAMES * (season - last))
                    top, bottom = top * factor, bottom * factor
                last = season
                if season >= TUNE[0]:
                    pred = (top[:, :, None] + pads * self._mean(season)[:, None]) / (
                        bottom[:, :, None] + pads
                    )
                    actual = num / np.maximum(den, 1e-9)
                    loss += (den[:, None] * (actual[:, None] - pred) ** 2) * (den[:, None] > 0)
                top = top * decays + num
                bottom = bottom * decays + den
        flat = loss.transpose(1, 0, 2).reshape(len(STATS), -1)
        best = np.argmin(flat, axis=1)
        which_decay, which_pad = np.unravel_index(best, (len(DECAYS), pads.shape[1]))
        return np.array(DECAYS)[which_decay], pads[np.arange(len(STATS)), which_pad]

    def estimate(self, player: int, season: int, day: int) -> tuple[FloatArray, float]:
        """Skill vector from games before ``day`` and the evidence weight in minutes."""
        mean = self._mean(season)
        found = self.state.get(player)
        k = bisect.bisect_left(found[0], day) if found else 0
        if found is None or k == 0:
            return mean.copy() * 0.0 + mean, 0.0
        top, bottom = found[2][k - 1], found[3][k - 1]
        if found[1][k - 1] != season:
            factor = self.decay ** (SEASON_GAP_GAMES * (season - found[1][k - 1]))
            top, bottom = top * factor, bottom * factor
        return (top + self.pad * mean) / (bottom + self.pad), float(bottom[3])
