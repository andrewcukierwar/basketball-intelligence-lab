"""Second design of Stage 2: SPMs fitted to multi-season RAPM labels, and a RAPM on mixed targets (#1038).

A label is a player's zero-prior RAPM over a window of whole seasons. ``Spm`` learns what his stats of
the same window are worth, once for box stats and once for defensive tracking. Applied to this
morning's Estimated Skills they give the prior. ``Mixed`` is the daily RAPM around it: its player
effects follow a mix of actual, luck-adjusted and expected points, its context follows actual points.

Everything is made from sums by season, so that a setting can be tried without the possessions.
The design is registered on #1038.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from itertools import product
from typing import Any

import numpy as np
from numpy.typing import NDArray
from scipy import sparse  # type: ignore[import-untyped]
from scipy.linalg import solve_triangular  # type: ignore[import-untyped]

Array = NDArray[np.float64]
Index = NDArray[np.int64]
CONTEXT = 9  # intercept and the panel's eight columns
#: Shares of actual, luck-adjusted and expected points
MIXES = tuple((a / 4, b / 4, (4 - a - b) / 4) for a, b in product(range(5), range(5)) if a + b <= 4)


def targets(y: Array) -> Array:
    """Actual, luck-adjusted and expected points from the panel, whose third column is half and half."""
    return np.column_stack([y[:, 0], y[:, 1], 2 * y[:, 2] - y[:, 0]])


def spd(a: Array, b: Array) -> Array:
    """Solve a positive definite system. Not scipy's Cholesky, which can fail silently (#691)."""
    unit = 1 / np.sqrt(np.diag(a))
    lower = np.linalg.cholesky(a * np.outer(unit, unit))
    scaled = (b.T * unit).T
    half = solve_triangular(lower, scaled, lower=True)
    out: Array = (solve_triangular(lower, half, lower=True, trans="T").T * unit).T
    return out


# --- Labels ------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Season:
    """Sums of one season: context, then offense and (negative) defense of ``players``."""

    players: Index
    gram: Array
    right: Array  # one column per target


def season_sums(
    context: Array, y: Array, weight: Array, offense: Index, defense: Index, share: Array, of: Index
) -> Season:
    """``offense`` and ``defense`` hold player ids by stint, ``of`` the possession of each stint."""
    players = np.unique(np.r_[offense.ravel(), defense.ravel()])
    n, k, c = len(y), len(players), context.shape[1] + 1
    row = np.repeat(of, 5)
    size = np.repeat(share, 5)
    on = np.searchsorted(players, offense.ravel()) + c
    off = np.searchsorted(players, defense.ravel()) + c + k
    who = sparse.csr_matrix((np.r_[size, -size], (np.r_[row, row], np.r_[on, off])), (n, c + 2 * k))
    known = sparse.csr_matrix(np.column_stack([np.ones(n), context]))
    known.resize((n, c + 2 * k))
    x = (who + known).tocsr()
    heavy = x.multiply(weight[:, None]).tocsr()
    return Season(players, (heavy.T @ x).toarray(), heavy.T @ y)


def label(parts: Sequence[Season], pull: float) -> tuple[Index, Array, Array]:
    """Players, their offense and defense by target, and their possessions, over the seasons in ``parts``.

    Each season has its own scoring level. Both sides are centered by possessions.
    """
    players = np.unique(np.concatenate([p.players for p in parts]))
    k, c = len(players), CONTEXT - 1
    gram = np.zeros((c + 2 * k, c + 2 * k))
    right = np.zeros((c + 2 * k, parts[0].right.shape[1]))
    mass = np.zeros((2, k))  # weighted possessions on each side
    for p in parts:
        first = p.gram[0]
        g = p.gram[1:, 1:] - np.outer(first[1:], first[1:]) / first[0]
        h = p.right[1:] - np.outer(first[1:], p.right[0]) / first[0]
        spot = np.searchsorted(players, p.players)
        to = np.r_[np.arange(c), c + spot, c + k + spot]
        gram[np.ix_(to, to)] += g
        right[to] += h
        mass[:, spot] += np.abs(first[CONTEXT:]).reshape(2, -1)
    ridge = np.r_[np.full(c, 1e-6 * float(np.max(np.diag(gram)[:c])) + 1e-9), np.full(2 * k, pull)]
    gram[np.diag_indices(len(gram))] += ridge
    value = spd(gram, right)[c:].reshape(2, k, -1)
    value -= (value * mass[:, :, None]).sum(1, keepdims=True) / mass.sum(1)[:, None, None]
    return players, value, mass


# --- SPM ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Rows:
    """Sums for a weighted regression with an intercept: weight, then the centered moments."""

    weight: float
    mean: Array
    gram: Array
    right: Array


def rows(x: Array, y: Array, weight: Array) -> Rows:
    total = float(weight.sum())
    mean = weight @ x / total
    level = weight @ y / total
    heavy = (x - mean) * weight[:, None]
    return Rows(total, mean, heavy.T @ (x - mean), heavy.T @ (y - level))


def spm(parts: Sequence[Rows], ridge: float, start: Array | None = None) -> Array:
    """Weights of the stats, pulled to ``start``; each window keeps its own level.

    ``ridge`` is a share of each stat's variance. A stat that never varied keeps its start.
    """
    gram = np.sum([p.gram for p in parts], axis=0)
    right = np.sum([p.right for p in parts], axis=0)
    out = np.zeros_like(right) if start is None else start.copy()
    on = np.diag(gram) > 1e-9 * sum(p.weight for p in parts)
    part = gram[np.ix_(on, on)] + np.diag(ridge * np.diag(gram)[on])
    out[on] += spd(part, (right - gram @ out)[on])
    return out


# --- What a prior says about possessions -------------------------------------------------------------


@dataclass(frozen=True)
class Held:
    """Actual points of a season on context and any lineup sums."""

    gram: Array
    right: Array
    square: float

    def onto(self, weights: Array) -> Held:
        """The same with lineup sums combined by the columns of ``weights``."""
        size = len(self.gram)
        to = np.zeros((size, CONTEXT + weights.shape[1]))
        to[:CONTEXT, :CONTEXT] = np.eye(CONTEXT)
        to[CONTEXT:, CONTEXT:] = weights
        return Held(to.T @ self.gram @ to, to.T @ self.right, self.square)


def scales(past: Sequence[Held]) -> Array:
    """Context and the size of each lineup sum on earlier seasons, each with its own scoring level.

    The level returned is that of the latest season.
    """
    n = len(past[0].gram)
    gram, right = np.zeros((n - 1, n - 1)), np.zeros(n - 1)
    for p in past:
        gram += p.gram[1:, 1:] - np.outer(p.gram[0, 1:], p.gram[0, 1:]) / p.gram[0, 0]
        right += p.right[1:] - p.gram[0, 1:] * p.right[0] / p.gram[0, 0]
    slope = spd(gram + np.diag(1e-9 * np.diag(gram) + 1e-9), right)
    last = past[-1]
    out: Array = np.r_[(last.right[0] - last.gram[0, 1:] @ slope) / last.gram[0, 0], slope]
    return out


def error(p: Held, beta: Array) -> float:
    return float(p.square - 2 * beta @ p.right + beta @ p.gram @ beta)


# --- Daily RAPM --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Settings:
    life: float = 400.0
    offense: float = 8000.0
    defense: float = 8000.0
    thin: float = 2.0
    mix: tuple[float, float, float] = (0.5, 0.0, 0.5)


THIN = 1500.0


class Mixed:
    """Players beyond today's prior, on several targets at once; sums fade by calendar days."""

    def __init__(self, players: int, life: float) -> None:
        self.n, self.life = players, life
        size = CONTEXT + 2 * players
        self.gram, self.right = np.zeros((size, size)), np.zeros((size, 3))
        self.at: int | None = None

    def move(self, day: int) -> None:
        if self.at is not None:
            if day < self.at:
                raise ValueError("days must not go back")
            fade = 2.0 ** (-(day - self.at) / self.life)
            self.gram *= fade
            self.right *= fade
        self.at = day

    def add(self, x: sparse.csr_matrix, weight: Array, y: Array) -> None:
        heavy = x.multiply(weight[:, None]).tocsr()
        small = (heavy.T @ x).tocoo()
        self.gram[small.row, small.col] += small.data
        self.right += heavy.T @ y

    def solve(self, mu: Array, offense: float, defense: float, thin: float,
              mixes: Sequence[tuple[float, float, float]]) -> Array:  # fmt: skip
        """Context and players' whole ratings, one column per mix."""
        c = CONTEXT
        mass = np.diag(self.gram)
        out = np.zeros((len(mass), len(mixes)))
        out[c:] = mu[:, None]
        seen = np.flatnonzero(mass > 1e-6)
        if not len(seen):
            return out
        soft = 1 / (1 + thin * THIN / (mass[c:].reshape(2, self.n).mean(0) + THIN))
        ridge = np.r_[np.full(c, 1e-6), offense * soft, defense * soft]
        part = self.gram[np.ix_(seen, seen)]
        part[np.diag_indices(len(seen))] += ridge[seen]
        said = self.gram[:, c:] @ mu
        right = (self.right - said[:, None])[seen] @ np.array(mixes).T
        found = spd(part, right)
        if not np.allclose(part @ found, right, rtol=1e-6, atol=1e-6 * np.abs(right).max()):
            raise ArithmeticError("the solution does not satisfy its equations")
        beyond = np.zeros_like(out)
        beyond[seen] = found
        out[c:] += beyond[c:]
        known = self.gram[:c, :c] + 1e-6 * np.eye(c)
        out[:c] = np.linalg.solve(known, self.right[:c, :1] - self.gram[:c, c:] @ out[c:])
        return out


# --- Search ------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Grid:
    name: str
    values: tuple[Any, ...]
    below: tuple[Any, ...] = ()  # what the grid may be extended by, nearest first
    above: tuple[Any, ...] = ()


def doubling(low: float, high: float, lowest: float, highest: float) -> dict[str, tuple[Any, ...]]:
    """Values from ``low`` to ``high`` by factors of two, and the extension on both sides."""
    steps = [low * 2.0**i for i in range(-40, 41)]
    slack = 1e-9
    return {
        "values": tuple(s for s in steps if low * (1 - slack) <= s <= high * (1 + slack)),
        "below": tuple(s for s in reversed(steps) if lowest * (1 - slack) <= s < low * (1 - slack)),
        "above": tuple(s for s in steps if high * (1 + slack) < s <= highest * (1 + slack)),
    }


def search(start: Any, grids: Sequence[Grid], loss: Callable[[list[Any]], list[float]],
           least: float = 0.002, sweeps: int = 4) -> tuple[Any, dict[str, Any]]:  # fmt: skip
    """One setting after the other until a sweep changes nothing.

    While the best value of a grid is its first or last, the grid grows by a step, unless the limit
    is reached or the next value is no better. ``loss`` takes a list of settings.
    """
    best = start
    known: dict[Any, float] = {}

    def of(some: list[Any]) -> list[float]:
        new = [s for s in dict.fromkeys(some) if s not in known]
        if new:
            known.update(zip(new, loss(new), strict=True))
        return [known[s] for s in some]

    values = {g.name: list(g.values) for g in grids}
    more = {g.name: (list(g.below), list(g.above)) for g in grids}
    said: dict[str, Any] = {}
    for sweep in range(sweeps):
        before = best
        for g in grids:
            v, (below, above) = values[g.name], more[g.name]
            while True:
                lost = of([replace(best, **{g.name: a}) for a in v])
                here = of([best])[0]
                low = int(np.argmin(lost))
                pick = v[low] if lost[low] < here - least else getattr(best, g.name)
                at = v.index(pick)
                if at == 0 and below:
                    v.insert(0, below.pop(0))
                elif at == len(v) - 1 and above:
                    v.append(above.pop(0))
                else:
                    break
            best = replace(best, **{g.name: pick})
            edge = bool(g.below or g.above) and at in (0, len(v) - 1)
            said[g.name] = {"best": pick, "at a limit": edge,
                            "errors": {str(a): b for a, b in zip(v, lost, strict=True)}}  # fmt: skip
        if best == before:
            break
    return best, {"sweeps": sweep + 1, "tried": len(known), "error": known[best], "settings": said}
