"""Thin slice of the skills challenger: does adjusting players to tonight's game beat their sum? (#1038)

Skills from ``skills_1031`` become a rating in two steps. ``fit_prior`` learns from the possessions of
earlier seasons what the skills of the ten players on the floor are worth. ``Residual`` adds what each
player's own possessions say beyond that, once a week.

``Load`` then asks what changes tonight. A team uses a fixed number of possessions, so when a player
who takes many is out, the others take more. The change is measured against the teammates each of them
usually has. ``conditioned`` turns the predicted change into tonight's skills, and these into a
shift of the rating. Nothing a player did tonight enters.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray
from scipy import sparse  # type: ignore[import-untyped]

Array = NDArray[np.float64]
Index = NDArray[np.int64]
Mask = NDArray[np.bool_]
Skills = Mapping[str, Array]

COUNTS = ("two_rate", "three_rate", "ft_rate", "turnovers", "assists", "oreb_rate", "dreb_rate",
          "steals", "blocks", "fouls")  # fmt: skip
SHARES = ("two_pct", "three_pct", "ft_pct")
STATS = (*COUNTS, *SHARES)
#: What tonight's load can move, and what an opponent can move
LOADED = ("two_rate", "three_rate", "ft_rate", "turnovers", "assists", *SHARES)
FACED = ("two_rate", "three_rate", "ft_rate", "turnovers", "two_pct", "three_pct")
#: Possessions used by one of each
USES = {"two_rate": 1.0, "three_rate": 1.0, "ft_rate": 0.44, "turnovers": 1.0}
LOAD_LIFE, LOAD_PAD = 60.0, 3.0  # days, games


def use(s: Skills) -> Array:
    out: Array = sum((s[k] * v for k, v in USES.items()), np.zeros(1))
    return out


def features(s: Skills, league: Skills) -> Array:
    """What a rating is made of, against the league of the day. Points above average come first.

    They multiply volume by accuracy. With volume alone, handing a star's shots to his teammates
    would make the teammates look better.
    """
    made = [
        200 * s["two_rate"] * (s["two_pct"] - league["two_pct"]),
        300 * s["three_rate"] * (s["three_pct"] - league["three_pct"]),
        100 * s["ft_rate"] * (s["ft_pct"] - league["ft_pct"]),
    ]
    return np.column_stack(made + [100 * (s[k] - league[k]) for k in COUNTS])


# --- Rating ------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Panel:
    """Possessions of one season; lineups refer to rows of the player-games (-1 if unknown)."""

    day: Index
    context: Array
    weight: Array
    y: Array
    possession: Index  # of each lineup stint
    share: Array
    offense: Index  # stints by five
    defense: Index


def lineup_sum(p: Panel, values: Array, side: Index) -> Array:
    """The players' values added up for every possession."""
    known = np.vstack([values, np.zeros(values.shape[1])])[side].sum(1) * p.share[:, None]
    return np.column_stack(
        [np.bincount(p.possession, known[:, i], len(p.y)) for i in range(values.shape[1])]
    )


def prior_sums(p: Panel, x: Array) -> tuple[Array, Array]:
    """Normal equations of points on context, offense and defense."""
    design = np.column_stack(
        [np.ones(len(p.y)), p.context, lineup_sum(p, x, p.offense), -lineup_sum(p, x, p.defense)]
    )
    heavy = design * p.weight[:, None]
    return heavy.T @ design, heavy.T @ p.y


def fit_prior(
    sums: list[tuple[Array, Array]], width: int, fade: float = 0.9, pull: float = 5000.0
) -> Array:
    """Weights from the seasons in ``sums``, oldest first."""
    gram, right = np.zeros_like(sums[0][0]), np.zeros_like(sums[0][1])
    for g, h in sums:
        gram, right = gram * fade + g, right * fade + h
    n = len(gram)
    scale = np.sqrt(np.maximum(np.diag(gram) / gram[0, 0], 1e-12))
    ridge = np.r_[np.full(n - 2 * width, 1e-6), np.full(2 * width, pull)] * scale**2
    out: Array = np.linalg.solve(gram + np.diag(ridge + 1e-9), right)
    return out


class Residual:
    """What players add beyond the prior: a ridge on what the prior missed, refitted by week."""

    def __init__(self, players: int, life: float, pull: float) -> None:
        self.n, self.life, self.pull = players, life, pull
        self.gram = np.zeros((2 * players, 2 * players))
        self.right = np.zeros(2 * players)
        self.at: int | None = None

    def add(self, day: int, offense: Index, defense: Index, share: Array, of: Index,
            weight: Array, missed: Array) -> None:  # fmt: skip
        """A week of possessions that began on ``day``."""
        if self.at is not None:
            fade = 2.0 ** (-(day - self.at) / self.life)
            self.gram *= fade
            self.right *= fade
        self.at = day
        rows = np.repeat(of, 10)
        who = np.concatenate([offense, defense + self.n], axis=1).ravel()
        sign = np.tile(np.r_[np.ones(5), -np.ones(5)], len(of))
        x = sparse.csr_matrix((sign * np.repeat(share, 10), (rows, who)), (len(missed), 2 * self.n))
        centered = missed - np.average(missed, weights=weight)
        heavy = x.multiply(weight[:, None]).tocsr()
        small = (heavy.T @ x).tocoo()
        self.gram[small.row, small.col] += small.data
        self.right += heavy.T @ centered

    def solve(self) -> Array:
        """Offense and defense by player; nobody without possessions moves."""
        seen = np.flatnonzero(np.diag(self.gram) > 1e-6)
        out = np.zeros(2 * self.n)
        if len(seen):
            part = self.gram[np.ix_(seen, seen)]
            part[np.diag_indices(len(seen))] += self.pull
            out[seen] = np.linalg.solve(part, self.right[seen])
        return out.reshape(2, self.n)


# --- Tonight -----------------------------------------------------------------------------------------


def load(
    player: Index, day: Index, team: Index, minutes: Array, played: Mask, usual_use: Array, league_use: Array
) -> Array:  # fmt: skip
    """The predicted change in each player's use of possessions, as a logarithm.

    ``minutes`` are those projected before the game. On a team whose players usually use more than
    there is, all give up some; what counts for a player is the difference from his recent games.
    ``played`` only decides which past games enter that memory.
    """
    out = np.zeros(len(day))
    n = int(np.max(player)) + 1
    top, base, last = np.zeros(n), np.zeros(n), np.zeros(n)
    order = np.argsort(day, kind="stable")
    cuts = np.flatnonzero(np.r_[True, np.diff(day[order]) != 0, True])
    for a, b in zip(cuts[:-1], cuts[1:], strict=True):
        at = order[a:b]
        who, today = player[at], day[at[0]]
        fade = 2.0 ** (-(today - last[who]) / LOAD_LIFE)
        usual = top[who] * fade / (base[who] * fade + LOAD_PAD)
        _, side = np.unique(team[at], return_inverse=True)
        total = np.bincount(side, minutes[at])
        weight = 5 * minutes[at] / np.maximum(total, 1e-9)[side]
        asked = np.bincount(side, weight * usual_use[at] * np.exp(-usual))
        # Weighted by minutes, a team uses five times the league's rate per player
        change = np.log(np.maximum(5 * league_use[at], 1e-9) / np.maximum(asked, 1e-9)[side])
        change = np.where(total[side] > 0, np.clip(change, -1.5, 1.5), 0.0)
        out[at] = np.clip(change - usual, -0.5, 0.5)
        p = played[at]
        w = who[p]
        top[w] = top[w] * fade[p] + change[p]
        base[w] = base[w] * fade[p] + 1
        last[w] = today
    return out


@dataclass(frozen=True)
class Slope:
    value: float
    error: float


def slope(n: Array, d: Array, rate: Array, change: Array, share: bool, cluster: Index) -> Slope:
    """How a stat moves with the predicted change in use, beside a constant; errors by game."""
    x = np.column_stack([np.ones(len(n)), change])
    beta = np.zeros(2)
    for _ in range(1 if share else 25):
        if share:
            miss, heavy = n - d * rate, x * d[:, None]
        else:
            mu = d * rate * np.exp(x @ beta)
            miss, heavy = n - mu, x * mu[:, None]
        gram = heavy.T @ x if share else (x * mu[:, None]).T @ x
        right = x.T @ miss
        step = np.linalg.solve(gram, right)
        beta = beta + step
        if np.abs(step).max() < 1e-9:
            break
    left = n - d * (rate + x @ beta) if share else n - d * rate * np.exp(x @ beta)
    _, group = np.unique(cluster, return_inverse=True)
    score = np.column_stack([np.bincount(group, left * x[:, i]) for i in range(2)])
    inverse = np.linalg.inv(gram)
    cov = inverse @ (score.T @ score) @ inverse
    return Slope(float(beta[1]), float(np.sqrt(cov[1, 1])))


def choose(long: Slope, late: Slope) -> float:
    """The slope of the long history, unless the seasons with real T-30 minutes contradict it."""
    gap = abs(long.value - late.value) / np.hypot(long.error, late.error)
    return long.value if gap < 2 else late.value


def loaded(s: Skills, change: Array, slopes: Mapping[str, float], team: Index, weight: Array,
           league_use: Array) -> dict[str, Array]:  # fmt: skip
    """Tonight's skills with these teammates; each team's use is kept at one full team."""
    out = {k: np.asarray(v) for k, v in s.items()}
    for k in LOADED:
        if k in SHARES:
            out[k] = np.clip(s[k] + slopes[k] * change, 0.05, 0.98)
        else:
            out[k] = s[k] * np.exp(slopes[k] * change)
    _, side = np.unique(team, return_inverse=True)
    total = np.bincount(side, weight)
    full = np.bincount(side, weight * use(out)) / np.maximum(total, 1e-9)
    fix = np.where(full[side] > 0, league_use / np.maximum(full, 1e-9)[side], 1.0)
    for k in USES:
        out[k] = out[k] * fix
    return out


def faced(s: Skills, league: Skills, opponent: Skills, x: Array, prior: Array) -> Array:
    """The part of an opponent's effect that differs between players.

    What the same opponent does to an average player is ordinary defensive strength. It is taken
    off, because the opponents' own ratings already hold it.
    """

    def moved(v: Skills) -> dict[str, Array]:
        out = {k: np.asarray(a) for k, a in v.items()}
        for k in FACED:
            out[k] = np.clip(v[k] + opponent[k], 0.05, 0.98) if k in SHARES else v[k] * opponent[k]
        return out

    own = (features(moved(s), league) - x) @ prior
    average: Array = features(moved(league), league) @ prior
    out: Array = own - average
    return out


# --- Games -------------------------------------------------------------------------------------------


def head(x: Array, y: Array, week: Index, start: int, shifts: int, pull: float) -> Array:
    """Forecasts of ``y`` for weeks from ``start`` on, each from all games of earlier weeks.

    The first column of ``x`` is the static sum plus all shifts, the last ``shifts`` columns are the
    shifts alone. ``pull`` draws the latter to none, that is, to a shift worth what it says.
    """
    out = np.full(len(y), np.nan)
    ridge = np.diag(np.r_[np.full(x.shape[1] - shifts, 1e-6), np.full(shifts, pull)])
    for w in np.unique(week[week >= start]):
        old, now = week < w, week == w
        out[now] = x[now] @ np.linalg.solve(x[old].T @ x[old] + ridge, x[old].T @ y[old])
    return out
