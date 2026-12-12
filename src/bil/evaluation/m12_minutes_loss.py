"""Offline #544 calculations for already paired, verified games (#542 §6).

This layer has no enrollment, receipt, trial-decision or live I/O path. Inputs
are complete, post-admission actuals and the *emitted* forecast for each arm.
Coverage and scheduled-but-unpaired games must remain in the separate funnel.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta

import numpy as np

Minutes = Mapping[int, float]


@dataclass(frozen=True)
class TeamPair:
    team_id: str
    actual: Minutes
    proportional: Minutes
    role: Minutes


@dataclass(frozen=True)
class PairedGame:
    game_id: str
    eastern_date: date
    home: TeamPair
    away: TeamPair


@dataclass(frozen=True)
class TeamLoss:
    players: int
    mae: float
    mse: float
    minutes_on_participants: float
    projected_nonparticipants: int


def _positive(row: Minutes) -> set[int]:
    if any(
        type(p) is not int or p <= 0 or type(m) not in (int, float) or not math.isfinite(m) or m < 0
        for p, m in row.items()
    ):
        raise ValueError("invalid player minutes")
    return {p for p, m in row.items() if m > 0}


def team_losses(team: TeamPair) -> tuple[TeamLoss, TeamLoss]:
    """Return proportional then role, always on exactly the same player union."""
    participants = _positive(team.actual)
    if not participants:
        raise ValueError("missing actual participants")
    players = sorted(participants | _positive(team.proportional) | _positive(team.role))
    scale = 240 / math.fsum(team.actual.values())
    actual = {p: team.actual.get(p, 0) * scale for p in players}

    def loss(row: Minutes) -> TeamLoss:
        # A capped candidate can legitimately fall back to an uncapped #170 arm.
        if abs(math.fsum(row.values()) - 240) > 1e-6:
            raise ValueError("incomplete projected budget")
        errors = [abs(row.get(p, 0) - actual[p]) for p in players]
        return TeamLoss(
            len(players),
            math.fsum(errors) / len(players),
            math.fsum(e * e for e in errors) / len(players),
            math.fsum(row.get(p, 0) for p in participants),
            sum(p not in participants and row[p] > 0 for p in row),
        )

    return loss(team.proportional), loss(team.role)


@dataclass(frozen=True)
class ArmSummary:
    mae: float
    rmse: float
    participant_fraction: float
    projected_nonparticipants: int


@dataclass(frozen=True)
class PairedSummary:
    games: int
    weeks: int
    proportional: ArmSummary
    role: ArmSummary
    delta_mae: float
    week_interval: tuple[float, float]
    game_interval: tuple[float, float]


def _interval(blocks: Sequence[Sequence[float]]) -> tuple[float, float]:
    """Resample clusters together. Each sampled game still gets one vote per copy."""
    sums = np.array([math.fsum(block) for block in blocks])
    sizes = np.array([len(block) for block in blocks])
    rng = np.random.default_rng(170)
    draws = rng.integers(len(blocks), size=(10_000, len(blocks)))
    estimates = sums[draws].sum(axis=1) / sizes[draws].sum(axis=1)
    lower, upper = np.percentile(estimates, [2.5, 97.5])
    return float(lower), float(upper)


def paired_minutes(games: Sequence[PairedGame]) -> PairedSummary:
    """Descriptive scores with paired bootstrap intervals. No eligibility decision."""
    if not games or len({g.game_id for g in games}) != len(games):
        raise ValueError("need nonempty distinct games")
    arms: tuple[list[TeamLoss], list[TeamLoss]] = ([], [])
    weeks: dict[date, list[float]] = {}
    differences = []
    for game in sorted(games, key=lambda g: (g.eastern_date, g.game_id)):
        if (
            not game.game_id
            or not game.home.team_id
            or not game.away.team_id
            or game.home.team_id == game.away.team_id
            or type(game.eastern_date) is not date
        ):
            raise ValueError("invalid game")
        home = team_losses(game.home)
        away = team_losses(game.away)
        for i in (0, 1):
            arms[i].extend((home[i], away[i]))
        delta = ((home[1].mae - home[0].mae) + (away[1].mae - away[0].mae)) / 2
        differences.append(delta)
        monday = game.eastern_date - timedelta(days=game.eastern_date.weekday())
        weeks.setdefault(monday, []).append(delta)

    def summarize(rows: list[TeamLoss]) -> ArmSummary:
        return ArmSummary(
            math.fsum(r.mae for r in rows) / len(rows),
            math.sqrt(math.fsum(r.mse for r in rows) / len(rows)),
            math.fsum(r.minutes_on_participants for r in rows) / (len(rows) * 240),
            sum(r.projected_nonparticipants for r in rows),
        )

    return PairedSummary(
        len(games),
        len(weeks),
        summarize(arms[0]),
        summarize(arms[1]),
        math.fsum(differences) / len(games),
        _interval(list(weeks.values())),
        _interval([[d] for d in differences]),
    )
