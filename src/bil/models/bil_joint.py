"""BIL-Joint: one daily state-space model of player and team skill behind three targets (#863).

Protocol: docs/research/m12-bil-joint-protocol.md. Every possession has three readings of the same
play: actual points, luck-adjusted points, and points with half of each shot's result replaced by
its expected value. All three measure one scoring impact. The last two also carry a lasting gap of
their own, because they miss some real skill. The readings' noise is correlated, so counting them
as separate evidence would count each possession up to three times.

The filter tracks every player and team at all three targets together, with the full covariance.
Where a target was not observed, it learns only from the other two. The rating is skill at actual
points: ``shrink * box prior + state``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
from numpy.typing import NDArray
from scipy.linalg import solve_triangular  # type: ignore[import-untyped]
from scipy.linalg.blas import dsyrk  # type: ignore[import-untyped]

from bil.models import bil_xrapm_pure as pure

FloatArray = NDArray[np.float64]
IntArray = NDArray[np.int64]

TARGETS = ("actual", "luck", "shots")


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


def skill_shape(s: Settings = SETTINGS) -> FloatArray:
    """Covariance of one player's skill at the three targets, for a variance of one at actual points."""
    return np.ones((3, 3)) + np.diag(s.gap)


def evidence(seen: Sequence[int], s: Settings = SETTINGS) -> FloatArray:
    """``F`` with ``F F'`` the information one possession gives, from the targets in ``seen``."""
    noise = np.array(s.noise)[np.ix_(seen, seen)]
    half = solve_triangular(np.linalg.cholesky(noise), np.eye(len(seen)), lower=True)
    out = np.zeros((3, len(seen)))
    out[list(seen)] = half.T
    return out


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
    """Daily sums against the three targets. ``shots`` is xRAPM's expected minus actual points.

    Without shot data the third column is the average of the other two, as in v10's playoffs. Only
    the box prior's fit reads it. The filter does not.
    """
    actual, luck = (z[k].astype(np.float64) for k in ("y_pp100", "y_luck_pp100"))
    third = 0.5 * (actual + luck)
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


# --- Filter -----------------------------------------------------------------------------------------


@dataclass
class _State:
    """Means are targets by states. The covariance stacks the targets: all states at actual points,
    then at luck-adjusted points, then at the shot-quality target."""

    players: IntArray
    mean: FloatArray
    cov: FloatArray


def _spread_out(at: IntArray, size: int) -> IntArray:
    """The same states at all three targets."""
    out: IntArray = np.concatenate([t * size + at for t in range(3)])
    return out


def _widen(state: _State, at: IntArray, added: FloatArray, shape: FloatArray) -> None:
    size = state.mean.shape[1]
    for i in range(3):
        for j in range(3):
            state.cov[i * size + at, j * size + at] += shape[i, j] * added


def _start(s: pure.Settings, shape: FloatArray) -> _State:
    size = pure.FIXED
    state = _State(np.zeros(0, dtype=np.int64), np.zeros((3, size)), np.zeros((3 * size,) * 2))
    first = np.r_[1e4, np.full(pure.CONTEXT - 1, 100.0), np.full(2 * pure.TEAMS, s.entry_team)]
    _widen(state, np.arange(size), first, shape)
    return state


def _new_season(
    state: _State, day: int, last_seen: IntArray, s: pure.Settings, shape: FloatArray
) -> _State:
    k, size = state.players.size, state.mean.shape[1]
    stay = np.flatnonzero(day - last_seen[state.players] <= s.forget_days)
    keep = np.r_[np.arange(pure.FIXED), pure.FIXED + stay, pure.FIXED + k + stay]
    m = stay.size
    fade = np.r_[
        0.0, np.ones(pure.CONTEXT - 1), np.full(2 * pure.TEAMS, s.keep_team),
        np.full(2 * m, s.keep_player),
    ]  # fmt: skip
    added = np.r_[
        25.0, np.ones(pure.CONTEXT - 1), np.full(2 * pure.TEAMS, s.season_team),
        np.full(m, s.season_offense), np.full(m, s.season_defense),
    ]  # fmt: skip
    every = _spread_out(keep, size)
    fades = np.tile(fade, 3)
    out = _State(
        state.players[stay],
        state.mean[:, keep] * np.r_[1.0, fade[1:]],  # the league average carries over
        state.cov[np.ix_(every, every)] * fades[:, None] * fades,
    )
    _widen(out, np.arange(keep.size), added, shape)
    return out


def _drift(state: _State, days: int, s: pure.Settings, shape: FloatArray) -> None:
    k = state.players.size
    added = np.r_[
        0.05, np.zeros(pure.CONTEXT - 1), np.full(2 * pure.TEAMS, s.day_team * days),
        np.full(k, s.day_offense * days), np.full(k, s.day_defense * days),
    ]  # fmt: skip
    _widen(state, np.arange(added.size), added, shape)


def _enter(state: _State, present: IntArray, s: pure.Settings, shape: FloatArray) -> _State:
    new = np.setdiff1d(present, state.players)
    if not new.size:
        return state
    k, m = state.players.size, new.size
    old = np.r_[np.arange(pure.FIXED + k), np.arange(pure.FIXED + k + m, pure.FIXED + 2 * k + m)]
    size = pure.FIXED + 2 * (k + m)
    mean = np.zeros((3, size))
    mean[:, old] = state.mean
    cov = np.zeros((3 * size, 3 * size))
    every = _spread_out(old, size)
    cov[np.ix_(every, every)] = state.cov
    out = _State(np.r_[state.players, new], mean, cov)
    fresh = np.arange(m)
    _widen(out, pure.FIXED + k + fresh, np.full(m, s.entry_offense), shape)
    _widen(out, pure.FIXED + 2 * k + m + fresh, np.full(m, s.entry_defense), shape)
    return out


def _absorb(
    state: _State, b: pure.Block, prior: tuple[FloatArray, FloatArray], f: FloatArray
) -> None:
    """Exact Gaussian update from one block's sums at the observed targets."""
    where = np.full(prior[0].shape[0], -1)
    where[state.players] = np.arange(state.players.size)
    at = where[b.players]
    k, m = state.players.size, b.players.size
    cols = np.r_[np.arange(pure.FIXED), pure.FIXED + at, pure.FIXED + k + at]
    now = state.mean[:, cols].T
    now[pure.FIXED : pure.FIXED + m] += prior[0][b.players]
    now[pure.FIXED + m :] += prior[1][b.players]
    used = np.flatnonzero(np.diag(b.gram) > 0)  # leaves out teams that did not play
    cols, gram = cols[used], b.gram[np.ix_(used, used)]
    n, seen, size = cols.size, f.shape[1], state.mean.shape[1]
    slope = ((b.moment[used] - gram @ now[used]) @ f).T.ravel()
    half = np.linalg.cholesky(gram + 1e-6 * np.eye(n))  # possession counts, so 1e-6 is nothing
    # Covariance of every state with the day's evidence, one set of columns per observed reading.
    part = np.zeros((3 * size, seen * n), order="F")
    for t in range(3):
        block = state.cov[:, t * size + cols] @ half
        for j in range(seen):
            if f[t, j]:
                part[:, j * n : (j + 1) * n] += f[t, j] * block
    inner = np.eye(seen * n)
    for j in range(seen):
        for t in range(3):
            if f[t, j]:
                inner[j * n : (j + 1) * n] += f[t, j] * (half.T @ part[t * size + cols])
    lower = np.linalg.cholesky(inner)
    gain = solve_triangular(lower, part.T, lower=True, check_finite=False)
    white = np.concatenate(
        [
            solve_triangular(half, slope[j * n : (j + 1) * n], lower=True, check_finite=False)
            for j in range(seen)
        ]
    )
    z = solve_triangular(lower, white, lower=True, check_finite=False)
    state.mean = state.mean + (gain.T @ z).reshape(3, size)
    cov = dsyrk(-1.0, gain, beta=1.0, c=np.asfortranarray(state.cov), trans=1, lower=1)
    cov = np.tril(cov)
    state.cov = cov + np.tril(cov, -1).T


def joint_ratings(
    blocks: Sequence[pure.Block],
    prior: Prior,
    players: IntArray,
    days: Sequence[tuple[int, int]],
    shot_seasons: Sequence[int],
    s: Settings = SETTINGS,
) -> dict[int, pure.Snapshot]:
    """Ratings before each ``(season, day)``, for actual points, with each player's variances."""
    shape, shot, rules = skill_shape(s), set(shot_seasons), s.filter
    full, partial = evidence((0, 1, 2), s), evidence((0, 1), s)
    season_of = {day: season for season, day in days}
    wanted = set(season_of)
    by_day: dict[int, list[pure.Block]] = {}
    for b in sorted(blocks, key=lambda b: (b.week, not b.regular)):
        if b.season >= pure.FIRST_FILTER_SEASON:
            by_day.setdefault(b.week, []).append(b)
            season_of[b.week] = b.season
    state = _start(rules, shape)
    last_seen = np.zeros(players.size, dtype=np.int64)
    team = np.full(players.size, -1)
    previous: int | None = None
    current: int | None = None
    seen = 0
    out = {}
    for day in sorted(season_of):
        if current is not None and season_of[day] != current:
            state = _new_season(state, day, last_seen, rules, shape)
        elif previous is not None:
            _drift(state, day - previous, rules, shape)
        previous, current = day, season_of[day]
        o, d = (rules.shrink * p for p in prior[day])
        if day in wanted:
            if seen >= day:
                raise ValueError("a snapshot would include its own or later days")
            out[day] = _snapshot(state, players, (o, d), day, seen)
        for b in by_day.get(day, []):
            state = _enter(state, b.players, rules, shape)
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
                _widen(state, at, np.full(at.size, rules.trade_offense), shape)
                _widen(state, at + k, np.full(at.size, rules.trade_defense), shape)
            last_seen[b.players] = b.last_day
            _absorb(state, b, (o, d), full if b.regular and b.season in shot else partial)
            seen = max(seen, b.last_day)
    return out


def _snapshot(
    state: _State, players: IntArray, prior: tuple[FloatArray, FloatArray], cutoff: int, seen: int
) -> pure.Snapshot:
    """Skill at actual points. Ratings average zero, and so do the errors their variances describe."""
    k = state.players.size
    if not k:
        raise ValueError("no possessions before the first day")
    order = np.argsort(state.players)
    at = state.players[order]
    o, d = slice(pure.FIXED, pure.FIXED + k), slice(pure.FIXED + k, pure.FIXED + 2 * k)
    offense = prior[0][at, 0] + state.mean[0, o][order]
    defense = prior[1][at, 0] + state.mean[0, d][order]
    spread = []
    for a, b in ((o, o), (d, d), (o, d)):
        c = state.cov[a, b]
        spread.append((np.diag(c) - c.mean(1) - c.mean(0) + c.mean())[order])
    teams = state.mean[0, pure.CONTEXT : pure.FIXED]
    return pure.Snapshot(
        cutoff,
        seen,
        players[at],
        offense - offense.mean(),
        defense - defense.mean(),
        teams[: pure.TEAMS].copy(),
        teams[pure.TEAMS :].copy(),
        np.column_stack(spread),
    )
