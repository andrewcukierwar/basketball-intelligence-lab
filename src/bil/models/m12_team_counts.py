"""Expected regulation counts for #556. No current-game inputs, OT or fitted constants."""

from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class Rates:
    """Both made rates and all trip rates use *all* FGA as their denominator."""

    three_share: float
    made_two_per_fga: float
    made_three_per_fga: float
    turnovers_per_possession: float
    free_throws_per_fga: float  # All attempts, including retained dead-ball attempts.
    ft_conversion: float
    separate_trips_per_fga: float  # Ordinary, excluding and-ones.
    and_ones_per_fga: float
    continuation: float  # Conditional on a reboundable miss.


@dataclass(frozen=True)
class TeamLine:
    possessions: float
    turnovers: float
    fga: float
    three_attempts: float
    made_twos: float
    made_threes: float
    free_throws: float
    made_free_throws: float
    separate_trips: float
    and_ones: float
    reboundable_misses: float
    offensive_rebounds: float
    points: float


def team_line(pace48: float, rates: Rates) -> TeamLine:
    """Solve the expected possession budget, including repeated continuations.

    Assume each field-goal miss and each missed final ordinary FT offers a
    rebound. Each extra offensive rebound restarts the same opportunity mix.
    Dead-ball attempts can score but cannot start a possession or rebound.
    """
    r = rates
    if not math.isfinite(pace48) or pace48 <= 0:
        raise ValueError("invalid regulation pace")
    if not all(
        0 <= x <= 1
        for x in (
            r.three_share,
            r.made_two_per_fga,
            r.made_three_per_fga,
            r.turnovers_per_possession,
            r.ft_conversion,
            r.continuation,
        )
    ):
        raise ValueError("invalid probability")
    if not all(
        math.isfinite(x) and x >= 0
        for x in (r.separate_trips_per_fga, r.and_ones_per_fga, r.free_throws_per_fga)
    ):
        raise ValueError("invalid free throw rate")
    makes = r.made_two_per_fga + r.made_three_per_fga
    trips = r.separate_trips_per_fga + r.and_ones_per_fga
    if (
        r.made_three_per_fga > r.three_share + 1e-12
        or r.made_two_per_fga > 1 - r.three_share + 1e-12
        or r.and_ones_per_fga > makes
        or trips > r.free_throws_per_fga
    ):
        raise ValueError("incoherent makes or trips")
    misses = max(0.0, 1 - makes) + trips * (1 - r.ft_conversion)
    # P = turnovers + FGA + ordinary trips without a made FG - continuations.
    cost = 1 + r.separate_trips_per_fga - r.continuation * misses
    if cost <= 0:
        raise ValueError("no terminating opportunity")
    turnovers = pace48 * r.turnovers_per_possession
    fga = (pace48 - turnovers) / cost
    twos = fga * r.made_two_per_fga
    threes = fga * r.made_three_per_fga
    fta = fga * r.free_throws_per_fga
    ftm = fta * r.ft_conversion
    points = 2 * twos + 3 * threes + ftm
    rebounds = fga * misses * r.continuation
    used = turnovers + fga + fga * r.separate_trips_per_fga - rebounds
    if not math.isfinite(points) or not math.isclose(used, pace48, abs_tol=1e-9):
        raise ValueError("invalid expected count budget")
    return TeamLine(
        pace48,
        turnovers,
        fga,
        fga * r.three_share,
        twos,
        threes,
        fta,
        ftm,
        fga * r.separate_trips_per_fga,
        fga * r.and_ones_per_fga,
        fga * misses,
        rebounds,
        points,
    )


@dataclass(frozen=True)
class RegulationGame:
    home: TeamLine
    away: TeamLine

    @property
    def total(self) -> float:
        return self.home.points + self.away.points

    @property
    def margin(self) -> float:
        return self.home.points - self.away.points


def regulation_game(pace48: float, home: Rates, away: Rates) -> RegulationGame:
    return RegulationGame(team_line(pace48, home), team_line(pace48, away))
