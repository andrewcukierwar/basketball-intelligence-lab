"""BIL-Joint game context (#868). No change to #863's player or team states.

A bounded-by-construction race index, plus rotation risk measured on projected
minutes. The coefficients are fixed; no fitting on the replay path.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict, deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from functools import cache
from itertools import groupby

import numpy as np
from numpy.typing import NDArray

from bil.data.game_context import conference
from bil.models.m12_direct_margin_v2 import GameExampleV2 as Game

Minutes = Mapping[tuple[int, str], Mapping[int, float]]
History = Mapping[int, deque[tuple[int, float]]]


@cache
def _wins(games: int) -> NDArray[np.float64]:
    return np.array([math.comb(games, i) / 2**games for i in range(games + 1)])


def pressure(team: str, season: int, wins: Counter[str], played: Counter[str]) -> float:
    """How much can winning rather than losing change conference seeding?

    Model other games as independent coin flips, including rivals' games,
    and split pairwise ties equally. This is a feature, not playoff odds.
    """
    total = 72 if season == 2020 else 82
    left = total - played[team]
    if season == 2019 or left >= 30:  # no standard finish in the bubble
        return 0.0
    side = conference(int(team), season)
    rivals = [t for t in played if t != team and conference(int(t), season) == side]
    if len(rivals) != 14 or left < 1:
        raise ValueError("incomplete conference or invalid games remaining")
    # For each possible final win count, convolve the indicators of finishing
    # behind each rival. Column zero is first place, column one second, etc.
    scores = wins[team] + np.arange(left + 1)
    ranks = np.ones((left + 1, 1))
    for rival in rivals:
        cdf = np.r_[0.0, np.cumsum(_wins(total - played[rival]))]
        gap = scores - wins[rival]
        ahead = (cdf[gap.clip(0, cdf.size - 1)] + cdf[(gap + 1).clip(0, cdf.size - 1)]) / 2
        updated = np.zeros((left + 1, ranks.shape[1] + 1))
        updated[:, :-1] = ranks * ahead[:, None]
        updated[:, 1:] += ranks * (1 - ahead[:, None])
        ranks = updated
    rest = _wins(left - 1)
    gains = np.cumsum(rest @ ranks[1:] - rest @ ranks[:-1])
    weights = (
        (1, 0.6, 0.5, 1, 0.5, 1, 0.6, 1, 0.6, 1)
        if season >= 2020
        else (1, 0.6, 0.5, 1, 0.5, 0.5, 0.5, 1)
    )
    return (1 - left / 30) * math.sqrt(max(0.0, float(gains[: len(weights)] @ weights)))


def rotation(
    day: int, minutes: Mapping[int, float], sd: Mapping[int, float], history: History
) -> tuple[float, float]:
    """Average player net SD (not team SD) and extra workload per projected minute."""
    if not sd or not math.isclose(sum(minutes.values()), 240, abs_tol=1e-5):
        raise ValueError("missing ratings or incomplete minutes")
    uncertainty = extra = 0.0
    for player, amount in minutes.items():
        spread = sd.get(player, 1.8)
        if not (math.isfinite(spread) and spread > 0 and amount >= 0):
            raise ValueError("invalid spread or minutes")
        prior = [v for d, v in history.get(player, ()) if d >= day - 365]
        typical = sum(prior) / len(prior) if prior else 12.0
        uncertainty += amount * spread / 240
        extra += amount * max(0.0, amount - typical) / 240
    return uncertainty, extra


@dataclass(frozen=True)
class Adjustment:
    stakes: float
    uncertainty: float
    workload: float

    @property
    def points(self) -> float:
        return self.stakes + self.uncertainty + self.workload


def adjustments(
    games: Sequence[Game], minutes: Minutes, spreads: Mapping[date, Mapping[int, float]]
) -> dict[int, Adjustment]:
    """Apply at T−30. Only earlier matured games can enter either running history."""
    history: defaultdict[int, deque[tuple[int, float]]] = defaultdict(lambda: deque(maxlen=8))
    result = {}
    ordered = sorted(games, key=lambda g: (g.day, g.game_id))
    cursor = 0
    for season, group in groupby(ordered, key=lambda g: g.season):
        wins: Counter[str] = Counter()
        played: Counter[str] = Counter()
        for g in group:
            day = g.day.toordinal()
            while ordered[cursor].known_ord < day:
                past = ordered[cursor]
                cursor += 1
                for team in (past.home_team, past.away_team):
                    for player, value in minutes[past.game_id, team].items():
                        history[player].append((past.day.toordinal(), value))
                    if past.season == season:
                        played[team] += 1
                if past.season == season:
                    wins[past.home_team if past.margin > 0 else past.away_team] += 1
            home, away = g.home_team, g.away_team
            race = pressure(home, season, wins, played) - pressure(away, season, wins, played)
            (hu, hw), (au, aw) = (
                rotation(day, minutes[g.game_id, t], spreads[g.day], history) for t in (home, away)
            )
            result[g.game_id] = Adjustment(2.5 * race, 6 * (au - hu), 0.05 * (aw - hw))
    return result


def shift_probability(probability: float, points: float) -> float:
    """Retain the original calibration at zero change, tilt odds for the additional points."""
    return probability / (probability + (1 - probability) * math.exp(-0.12 * points))
