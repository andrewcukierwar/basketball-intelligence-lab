"""Stage 2 of the skills challenger: ratings from all skills and a daily prior-centered RAPM (#1038).

``features`` turns the skills of ``skills_1031`` into what a rating is made of. ``fit_layer`` learns
their worth from the possessions of earlier seasons: first box skills since 1997-98, then, starting
from those weights, everything recorded since 2013-14. ``Rapm`` adds what each player's possessions
say beyond that prior.

``adjusted`` is the second reading of the prior: every lineup's shots, free throws and turnovers are
scaled to one team's possessions before they are weighed. The design is registered on #1038.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray
from scipy import sparse  # type: ignore[import-untyped]
from scipy.linalg import solve_triangular  # type: ignore[import-untyped]

from bil.models import skills_1031
from bil.models import slice_1038 as sl

Array = NDArray[np.float64]
Index = NDArray[np.int64]
Mask = NDArray[np.bool_]

#: Newer skills by the side they serve. A pair is a volume and the share that goes with it.
OFFENSE: tuple[str | tuple[str, str], ...] = (
    "touches", "passes", "second_assists", "screen_assists", "oreb_chances", ("oreb_chances", "oreb_won"),
)  # fmt: skip
DEFENSE: tuple[str | tuple[str, str], ...] = (
    "rim_defended", ("rim_defended", "rim_allowed"), "contested", "deflections", "box_outs",
    "dreb_chances", ("dreb_chances", "dreb_won"), "guarded_usage", ("guarded_usage", "guarded_two_pct"),
    "guarded_turnovers",
)  # fmt: skip
NEW = tuple(
    dict.fromkeys(s for k in OFFENSE + DEFENSE for s in ((k,) if isinstance(k, str) else k))
)
BOX = len(sl.STATS) + 1  # and playing time
MEMORY, START, TYPICAL = 10.0, 3.0, 10.0  # games, games, minutes
THIN = 1500.0  # possessions behind a player at which his prior is half as uncertain as at none
LOAD_LIFE, LOAD_PAD, LOAD_MOST = 60.0, 3.0, 0.5


# --- Features ----------------------------------------------------------------------------------------


def playing_time(player: Index, minutes: Array) -> Array:
    """Average minutes in a player's earlier games; rows in order of player and day, 0 if out."""
    out = np.zeros(len(minutes))
    fade = 2.0 ** (-1 / MEMORY)
    top = base = 0.0
    for i in range(len(minutes)):
        if i == 0 or player[i] != player[i - 1]:
            top = base = 0.0
        out[i] = (top + START * TYPICAL) / (base + START)
        if minutes[i] > 0:
            top, base = top * fade + minutes[i], base * fade + 1
    return out


def features(s: sl.Skills, league: sl.Skills, time: Array) -> Array:
    """Box skills and playing time, then newer skills of offense and of defense, against the league.

    A skill without a forecast counts as average.
    """

    def one(k: str | tuple[str, str]) -> Array:
        if isinstance(k, str):
            return 100 * (s[k] - league[k])
        volume, share = k
        return 100 * s[volume] * (s[share] - league[share])

    out = [sl.features(s, league), 10 * np.log(time / TYPICAL)]
    known: Array = np.nan_to_num(np.column_stack(out + [one(k) for k in OFFENSE + DEFENSE]))
    return known


def columns(layer: int) -> tuple[Index, Index]:
    """The features that count on offense and on defense."""
    box = np.arange(BOX)
    if layer == 1:
        return box, box
    first = BOX + len(OFFENSE)
    return np.r_[box, np.arange(BOX, first)], np.r_[box, np.arange(first, first + len(DEFENSE))]


# --- Prior -------------------------------------------------------------------------------------------


def design(p: sl.Panel, offense: Array, defense: Array) -> Array:
    """Intercept, context and the lineups' sums; ``offense`` and ``defense`` are those sums."""
    return np.column_stack([np.ones(len(p.y)), p.context, offense, -defense])


def moments(x: Array, weight: Array, y: Array) -> tuple[Array, Array]:
    heavy = x * weight[:, None]
    return heavy.T @ x, heavy.T @ y


def fit_layer(sums: list[tuple[Array, Array]], free: int, pull: float, start: Array | None = None,
              fade: float = 0.9) -> Array:  # fmt: skip
    """Weights from the seasons in ``sums``, oldest first, pulled to ``start``.

    The first ``free`` columns have no pull. The others are pulled by the variance of their sum
    around the mean. A column that never varied keeps its start.
    """
    gram, right = np.zeros_like(sums[0][0]), np.zeros_like(sums[0][1])
    for g, h in sums:
        gram, right = gram * fade + g, right * fade + h
    start = np.zeros(len(right)) if start is None else start
    variance = np.diag(gram) / gram[0, 0] - (gram[0] / gram[0, 0]) ** 2
    active = np.r_[np.ones(free, dtype=bool), variance[free:] > 1e-8]
    ridge = np.r_[np.zeros(free), pull * variance[free:]][active]
    part = gram[np.ix_(active, active)] + np.diag(ridge)
    unit = 1 / np.sqrt(np.diag(part))  # touches and log minutes on one scale for the solver
    out = start.copy()
    left = (right - gram @ start)[active]
    out[active] += unit * np.linalg.solve(part * np.outer(unit, unit), unit * left)
    return out


# --- RAPM --------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Settings:
    life: float  # days
    pull: float  # possessions
    thin: float  # extra uncertainty of the prior for players with few possessions
    then: bool  # center old possessions on the prior of their time, not today's


def lineups(players: int, context: Array, offense: Index, defense: Index, share: Array,
            of: Index) -> sparse.csr_matrix:  # fmt: skip
    """Possessions by context (after an intercept), offense and, with a minus sign, defense."""
    free = context.shape[1] + 1
    rows = np.repeat(of, 10)
    who = np.concatenate([offense, defense + players], axis=1).ravel() + free
    sign = np.tile(np.r_[np.ones(5), -np.ones(5)], len(of)) * np.repeat(share, 10)
    size = (len(context), 2 * players + free)
    known = np.column_stack([np.ones(len(context)), context])
    r, c = np.indices(known.shape)
    out = sparse.csr_matrix((sign, (rows, who)), size)
    return (out + sparse.csr_matrix((known.ravel(), (r.ravel(), c.ravel())), size)).tocsr()


class Rapm:
    """Players beyond a prior: ``beta = mu + (G + L)^-1 (what mu misses)``.

    Columns are intercept and context, then offense and defense of every player. The first have no
    pull. ``G`` fades by the days up to the forecast.
    """

    def __init__(self, players: int, context: int, life: float) -> None:
        self.n, self.free, self.life = players, context + 1, life
        size = self.free + 2 * players
        self.gram = np.zeros((size, size))
        self.points = np.zeros(size)
        self.missed = np.zeros(size)
        self.at: int | None = None

    def move(self, day: int) -> None:
        """Let the sums fade up to ``day``."""
        if self.at is not None:
            if day < self.at:
                raise ValueError("days must not go back")
            fade = 2.0 ** (-(day - self.at) / self.life)
            self.gram *= fade
            self.points *= fade
            self.missed *= fade
        self.at = day

    def lineups(self, context: Array, offense: Index, defense: Index, share: Array,
                of: Index) -> sparse.csr_matrix:  # fmt: skip
        return lineups(self.n, context, offense, defense, share, of)

    def add(self, x: sparse.csr_matrix, weight: Array, y: Array, prior: Array) -> None:
        """Possessions of the current day; ``prior`` is what the prior of the time said of each."""
        heavy = x.multiply(weight[:, None]).tocsr()
        small = (heavy.T @ x).tocoo()
        self.gram[small.row, small.col] += small.data
        self.points += heavy.T @ y
        self.missed += heavy.T @ (y - prior)

    def solve(self, mu: Array, pull: float, thin: float) -> dict[bool, Array]:
        """Context and player effects beyond ``mu`` (offense, then defense), by ``Settings.then``."""
        mass = np.diag(self.gram)
        seen = np.flatnonzero(mass > 1e-6)
        out = {k: np.zeros(len(mass)) for k in (False, True)}
        if not len(seen):
            return out
        # Possessions here are weighted, and a part of one counts by its square, as in G
        both = mass[self.free :].reshape(2, self.n).mean(0)
        by_player = pull / (1 + thin * THIN / (both + THIN))
        ridge = np.r_[np.full(self.free, 1e-6), by_player, by_player]
        part = self.gram[np.ix_(seen, seen)]
        part[np.diag_indices(len(seen))] += ridge[seen]
        today = self.points - self.gram @ np.r_[np.zeros(self.free), mu]
        right = np.column_stack([today, self.missed])[seen]
        # Not scipy's Cholesky, which can fail silently on macOS (#691)
        lower = np.linalg.cholesky(part)
        half = solve_triangular(lower, right, lower=True)
        found = solve_triangular(lower, half, lower=True, trans="T")
        if not np.allclose(part @ found, right, rtol=1e-6, atol=1e-6 * np.abs(right).max()):
            raise ArithmeticError("the solution does not satisfy its equations")
        out[False][seen], out[True][seen] = found.T
        return out


# --- One team's possessions --------------------------------------------------------------------------


def lineup_factor(p: sl.Panel, use: Array, league: Array) -> Array:
    """Log of what every attacking lineup's use must be multiplied by to make one team's."""
    known = p.offense >= 0
    mine = np.where(known, np.nan_to_num(use, nan=0.0)[p.offense], 0.0)
    usual = np.where(known, league[p.offense], np.nan)
    average = np.nanmean(np.where(known.any(1)[:, None], usual, 0.03), axis=1)
    asked = np.where(known & (mine > 0), mine, average[:, None]).sum(
        1
    )  # an unknown player is average
    out: Array = np.log(5 * average / asked)
    return out


def by_game(p: sl.Panel, factor: Array, rows: int) -> tuple[Array, Array]:
    """Each player-game's mean factor over his attacking possessions, and their number."""
    who, share = p.offense.ravel(), np.repeat(p.share, 5)
    ok = who >= 0
    base = np.bincount(who[ok], share[ok], rows)
    top = np.bincount(who[ok], (share * np.repeat(factor, 5))[ok], rows)
    return np.divide(top, base, out=np.zeros(rows), where=base > 0), base


def habit(player: Index, day: Index, mean: Array, base: Array) -> Array:
    """What each player is used to, from days before."""
    played = (base > 0).astype(float)
    top, count, _ = skills_1031.before(day, player, mean * played, played, LOAD_LIFE)
    out: Array = top / (count + LOAD_PAD)
    return out


def adjusted(p: sl.Panel, s: sl.Skills, league: sl.Skills, x: Array, factor: Array, usual: Array,
             slopes: Mapping[str, float]) -> Array:  # fmt: skip
    """The attacking lineups' box features with volumes scaled to one team's possessions.

    ``x`` holds the plain features by player-game; everything after the box skills stays as it is.
    """
    n = len(p.y)
    out = np.zeros((n, x.shape[1]))
    for j in range(5):
        who = p.offense[:, j]
        ok = who >= 0
        at = who[ok]
        load = np.clip(factor[ok] - usual[at], -LOAD_MOST, LOAD_MOST)
        mine = {k: v[at] for k, v in s.items() if k in sl.STATS}
        average = {k: v[at] for k, v in league.items() if k in sl.STATS}
        for k in sl.USES:
            mine[k] = mine[k] * np.exp(factor[ok])
        mine["assists"] = mine["assists"] * np.exp(slopes["assists"] * load)
        for k in sl.SHARES:
            mine[k] = np.clip(mine[k] + slopes[k] * load, 0.05, 0.98)
        now = np.nan_to_num(np.column_stack([sl.features(mine, average), x[at, len(sl.STATS) :]]))
        for i in range(x.shape[1]):
            out[:, i] += np.bincount(p.possession[ok], now[:, i] * p.share[ok], n)
    return out
