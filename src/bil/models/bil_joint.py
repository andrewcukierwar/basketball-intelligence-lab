"""BIL-Joint: one daily state-space model of player and team skill behind three targets (#863).

Protocol: docs/research/m12-bil-joint-protocol.md. Every possession has three readings of the same
play: actual points, luck-adjusted points, and points with half of each shot's result replaced by
its expected value. All three measure one scoring impact. The last two also carry a lasting gap of
their own, because they miss some real skill. The readings' noise is correlated, so counting them
as separate evidence would count each possession up to three times.

With skill covariance ``S`` and noise covariance ``N`` across targets, one change of axes makes
both diagonal. The joint model is then three independent filters, and the rating is their fixed
combination for actual points. A player's offense or defense is ``shrink * box prior + state``.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from typing import Any

import numpy as np
from numpy.typing import NDArray
from scipy.linalg import solve_triangular  # type: ignore[import-untyped]

from bil.models import bil_xrapm_pure as pure

FloatArray = NDArray[np.float64]
IntArray = NDArray[np.int64]

TARGETS = ("actual", "luck", "shots")
STAND_IN = (0.5, 0.5, 0.0)  # what replaces ``shots`` where there is no shot data
FIRST_XSPM_SEASON = 2016


@dataclass(frozen=True)
class Settings:
    noise: tuple[tuple[float, ...], ...] = (
        (13_500.0, 7_300.0, 8_400.0),
        (7_300.0, 7_900.0, 5_350.0),
        (8_400.0, 5_350.0, 6_200.0),
    )  # one possession, squared points per 100
    gap: tuple[float, ...] = (0.0, 0.3, 0.3)  # each target's own part, as a share of skill variance
    xspm: float = 0.5  # weight on v10's box prior; the rest is on the running one
    filter: pure.Settings = pure.Settings(entry_offense=0.35, entry_defense=1.0, shrink=0.85)


SETTINGS = Settings()


@dataclass(frozen=True)
class Axes:
    """The change of axes. Column ``j`` of ``mix`` turns three targets into reading ``j``."""

    mix: FloatArray
    noise: FloatArray  # of each reading, with shot data
    noise_without: FloatArray  # with the stand-in, never understated
    back: FloatArray  # weights that turn the three states into skill at actual points


def axes(s: Settings = SETTINGS) -> Axes:
    noise = np.array(s.noise)
    skill = np.ones((3, 3)) + np.diag(s.gap)
    lower = np.linalg.cholesky(noise)
    half = solve_triangular(lower, np.eye(3), lower=True)
    ratio, turn = np.linalg.eigh(half @ skill @ half.T)
    mix = half.T @ turn / np.sqrt(ratio)  # mix' skill mix = 1 and mix' noise mix = 1 / ratio
    known = np.eye(3)
    known[2] = STAND_IN
    left = mix.T @ known @ noise @ known.T @ mix
    sd = np.sqrt(np.diag(left))
    # The stand-in leaves the readings' noise correlated. Scaling each variance by its row of
    # absolute correlations bounds the true covariance from above, so nothing is counted twice.
    bound = np.diag(left) * np.abs(left / np.outer(sd, sd)).sum(1)
    return Axes(mix, 1 / ratio, bound, (skill @ mix)[0])


def leverage(context: FloatArray) -> FloatArray:
    """xRAPM's possession weights: less for lopsided scores, least in the fourth quarter."""
    margin = np.abs(context[:, 1])
    late, overtime = context[:, 4] > 0.5, context[:, 5] > 0.5
    weight = 1.0 / (1.0 + (margin / np.where(late, 14.0, 22.0)) ** 2)
    return np.where(overtime, 1.0, weight)


def season_blocks(
    season: int,
    z: Mapping[str, Any],
    players: IntArray,
    shots: Mapping[tuple[int, int], float],
) -> list[pure.Block]:
    """Daily sums against the three targets. ``shots`` is xRAPM's expected minus actual points."""
    actual, luck = (z[k].astype(np.float64) for k in ("y_pp100", "y_luck_pp100"))
    third = STAND_IN[0] * actual + STAND_IN[1] * luck
    if shots:
        keys = zip(z["game_code"].tolist(), z["possession_seq"].tolist(), strict=True)
        change = np.array([shots.get((int(g), int(q)), 0.0) for g, q in keys])
        third = np.where(z["regular"].astype(bool), actual + 0.5 * change, third)
    y = np.column_stack([actual, luck, third])
    return pure.season_blocks(
        season, z, players, pure.daily, y, leverage(z["context"].astype(np.float64))
    )


Prior = Mapping[int, tuple[FloatArray, FloatArray]]


def mixed_prior(running: Prior, xspm: Prior, share: float) -> Prior:
    """The running box prior averaged with v10's, on days that have one."""
    out = dict(running)
    for day in running.keys() & xspm.keys():
        (o, d), (po, pd) = running[day], xspm[day]
        out[day] = (1 - share) * o + share * po, (1 - share) * d + share * pd
    return out


@dataclass(frozen=True)
class _Reading(Mapping[int, tuple[FloatArray, FloatArray]]):
    """The box prior for one reading."""

    prior: Prior
    mix: FloatArray

    def __getitem__(self, day: int) -> tuple[FloatArray, FloatArray]:
        o, d = self.prior[day]
        return o @ self.mix, d @ self.mix

    def __iter__(self) -> Iterator[int]:
        return iter(self.prior)

    def __len__(self) -> int:
        return len(self.prior)


def joint_ratings(
    blocks: Sequence[pure.Block],
    prior: Prior,
    players: IntArray,
    days: Sequence[tuple[int, int]],
    shot_seasons: Sequence[int],
    s: Settings = SETTINGS,
) -> dict[int, pure.Snapshot]:
    """Ratings before each ``(season, day)``, for actual points, with each player's variances."""
    turn = axes(s)
    shot = set(shot_seasons)

    def one(j: int) -> dict[int, pure.Snapshot]:
        mix = turn.mix[:, j]
        mine = [
            replace(
                b,
                moment=b.moment @ mix,
                noise=float(
                    turn.noise[j] if b.regular and b.season in shot else turn.noise_without[j]
                ),
            )
            for b in blocks
        ]
        return pure.filter_ratings(mine, _Reading(prior, mix), players, days, s.filter, pure.daily)

    with ThreadPoolExecutor(3) as pool:
        parts = list(pool.map(one, range(3)))
    return {day: _combine([p[day] for p in parts], turn.back) for _, day in days}


def _combine(parts: Sequence[pure.Snapshot], back: FloatArray) -> pure.Snapshot:
    first = parts[0]
    if any(not np.array_equal(p.players, first.players) for p in parts):
        raise ValueError("the three filters rate different players")

    def total(name: str, power: int = 1) -> FloatArray:
        out: FloatArray = np.sum(
            [w**power * getattr(p, name) for w, p in zip(back, parts, strict=True)], axis=0
        )
        return out

    return pure.Snapshot(
        first.cutoff,
        max(p.evidence_day for p in parts),
        first.players,
        total("offense"),
        total("defense"),
        total("team_offense"),
        total("team_defense"),
        total("spread", 2),
    )
