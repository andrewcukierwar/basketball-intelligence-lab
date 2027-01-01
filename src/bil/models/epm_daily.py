"""The daily rating behind the second EPM replica (#1047): fading sums, the solve, and its prior.

A rating of a date is a ridge regression on the possessions before it, pulled toward a prior made of
skills. Offence is solved on points scored and defence on points without shooting luck, with the same
players on both sides. The prior is linear in the skills, so for a fixed date the published rating is
linear in the prior's weights: ``rating = pull @ prior + data``. The weights are read off that way,
without first inverting the ratings. Nothing here reads a file.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

Floats = NDArray[np.float64]
Ints = NDArray[np.int64]
CONTEXT = 3  # home, margin, playoffs; a level for each season follows
SEASONS = 9  # the season of the date and the eight before it
LIMIT = 400.0  # halvings one stretch of a running sum may span


@dataclass
class Games:
    """Player-games in order of player and day. ``poss`` moves the clock that counts possessions."""

    player: Ints
    day: Ints
    poss: Floats

    def __post_init__(self) -> None:
        self.key = self.player * 100_000 + self.day
        if (np.diff(self.key) <= 0).any():
            raise ValueError("player-games must be unique and sorted by player and day")
        self.first = np.flatnonzero(np.r_[True, self.player[1:] != self.player[:-1]])
        self.end = np.r_[self.first[1:], len(self.player)]

    def running(self, x: Floats, half: float, days: bool = False) -> Floats:
        """Sums up to and with each game, older games fading by ``half`` possessions or days.

        On the possession clock the game itself counts in full; what came after an older game is what
        fades it, so its own possessions do not.
        """
        x = np.asarray(x, float).reshape(len(self.key), -1)
        out = np.empty_like(x)
        for a, b in zip(self.first.tolist(), self.end.tolist(), strict=True):
            clock = (self.day[a:b] if days else np.cumsum(self.poss[a:b])) / half
            carry = np.zeros(x.shape[1])
            i = 0
            while i < b - a:
                j = i + int(np.searchsorted(clock[i:], clock[i] + LIMIT, side="right"))
                grow = np.exp2(clock[i:j] - clock[i])[:, None]
                part = np.cumsum(x[a + i : a + j] * grow, axis=0)
                out[a + i : a + j] = (part + carry) / grow
                if j < b - a:
                    carry = out[a + j - 1] * np.exp2(clock[j - 1] - clock[j])
                i = j
        return out

    def last(self, players: Ints, day: int | Ints) -> Ints:
        """The row of each player's last game before the day, -1 for none."""
        at = np.searchsorted(self.key, players * 100_000 + day) - 1
        return np.where((at >= 0) & (self.player[np.maximum(at, 0)] == players), at, -1)


def taken(sums: NDArray[np.floating], at: Ints) -> Floats:
    """Rows of running sums, zero where a player has no game yet."""
    out = np.asarray(sums[np.maximum(at, 0)], float)
    out[at < 0] = 0
    return out


def padded(made: Floats, of: Floats, league: Floats, pad: Floats) -> Floats:
    """Rates drawn to the league's, less the league's: ``pad`` is how much the league weighs."""
    drawn: Floats = (made + pad * league) / (of + pad) - league
    return drawn


@dataclass
class Day:
    """One day's normal equations over the columns it touches: X'X and X'y for both sides' points."""

    columns: Ints
    gram: Floats
    right: Floats


def day_pieces(
    day: Ints, context: Floats, points: Floats, lineup: Ints, share: Floats, seats: Ints
) -> dict[int, Day]:
    """The days of a season. Columns are the context, the season's level, then the ``seats``.

    ``lineup`` names the possession of each row of ``seats``: five players on offence, then five on
    defence. Possessions during which a team changed players have several rows whose ``share`` adds
    to one.
    """
    if (np.diff(day) < 0).any() or (np.diff(lineup) < 0).any():
        raise ValueError("possessions must be sorted by day")
    out = {}
    weight = share[:, None] * np.r_[np.ones(5), -np.ones(5)]
    edges = np.flatnonzero(np.r_[True, np.diff(day) > 0, True])
    for a, b in zip(edges[:-1], edges[1:], strict=True):
        lo, hi = np.searchsorted(lineup, [a, b])
        who, at = np.unique(seats[lo:hi], return_inverse=True)
        x = np.zeros((b - a, CONTEXT + 1 + len(who)))
        x[:, :CONTEXT] = context[a:b]
        x[:, CONTEXT] = 1
        flat = np.repeat(lineup[lo:hi] - a, 10) * x.shape[1] + CONTEXT + 1 + at.ravel()
        x += np.bincount(flat, weight[lo:hi].ravel(), x.size).reshape(x.shape)
        columns = np.r_[np.arange(CONTEXT + 1), CONTEXT + 1 + who]
        out[int(day[a])] = Day(columns, x.T @ x, x.T @ points[a:b])
    return out


def walk(
    seasons: dict[int, dict[int, Day]],
    dates: Sequence[int],
    season: int,
    players: int,
    half: float,
    summer: float,
) -> tuple[Ints, Iterator[tuple[int, Floats, Floats]]]:
    """Who played in the seasons given, and the equations at each date from the days before it.

    ``players`` is how many the seats count; the players returned are positions among them. Every
    array is reused by the next step. ``summer`` is how many days each break between seasons counts
    less than the calendar says.
    """
    first = CONTEXT + 1
    seen = np.zeros(first + 2 * players, bool)
    for days in seasons.values():
        for p in days.values():
            seen[p.columns] = True
    who = np.flatnonzero(seen[first : first + players] | seen[first + players :])
    n, wide = len(who), CONTEXT + SEASONS
    size = wide + 2 * n
    place = np.full(first + 2 * players, -1)
    place[:CONTEXT] = np.arange(CONTEXT)
    place[first + who] = wide + np.arange(n)
    place[first + players + who] = wide + n + np.arange(n)
    order = sorted((d, s) for s, days in seasons.items() for d in days)

    def steps() -> Iterator[tuple[int, Floats, Floats]]:
        g, right = np.zeros((size, size)), np.zeros((size, 2))
        done, last = 0, None
        for t in dates:
            if last is not None:
                fade = 2.0 ** (-(t - last) / half)
                g[:] *= fade
                right[:] *= fade
            while done < len(order) and order[done][0] < t:
                d, s = order[done]
                p = seasons[s][d]
                at = place[p.columns]
                at[CONTEXT] = CONTEXT + season - s
                w = 2.0 ** (-(t - d - (season - s) * summer) / half)
                g[np.ix_(at, at)] += w * p.gram
                right[at] += w * p.right
                done += 1
            last = t
            yield t, g, right

    return who, steps()


def penalty(g: Floats, pull: tuple[float, float]) -> Floats:
    """What holds each coefficient: next to nothing for the context; for the players ``pull``, a
    share of all possessions in the fit at their present weight."""
    wide = CONTEXT + SEASONS
    n = (len(g) - wide) // 2
    # Each possession has one season's level
    weight = max(float(np.diag(g)[CONTEXT:wide].sum()), 1.0)
    held: Floats = np.repeat([1e-3, pull[0] * weight, pull[1] * weight], [wide, n, n])
    return held


def ratings(g: Floats, right: Floats, prior: Floats, pull: tuple[float, float]) -> Floats:
    """Offence and defence of all players from their priors, a column each.

    A third axis of ``prior`` holds several priors, which share the work of one solve.
    """
    several = prior.reshape(len(prior), 2, -1)
    n, k = len(prior), several.shape[2]
    r = penalty(g, pull)
    m = g.copy()
    m[np.diag_indices(len(m))] += r
    held = r[:, None] * np.vstack([np.zeros((CONTEXT + SEASONS, k)), several[:, 0], several[:, 1]])
    b = np.linalg.solve(m, np.hstack([right[:, :1] + held, right[:, 1:] + held]))
    b = b[CONTEXT + SEASONS :]
    out = np.stack([b[:n, :k], b[n:, k:]], axis=1)
    return out.reshape(prior.shape)


def pulls(g: Floats, right: Floats, seen: Ints, pull: tuple[float, float]) -> tuple[Floats, Floats]:
    """``pull`` and ``data`` of the players ``seen``, offence first: rating = pull @ prior + data."""
    wide = CONTEXT + SEASONS
    n = (len(g) - wide) // 2
    r = penalty(g, pull)
    m = g.copy()
    m[np.diag_indices(len(m))] += r
    rows = np.r_[wide + seen, wide + n + seen]
    unit = np.zeros((len(m), len(rows)))
    unit[rows, np.arange(len(rows))] = 1
    v = np.linalg.solve(m, unit)
    k = len(seen)
    data = v.T @ right
    return (v * r[:, None]).T[:, wide:], np.r_[data[:k, 0], data[k:, 1]]


@dataclass
class Side:
    """One side's ratings to explain: what the prior's inputs become in them, own and other side."""

    own: Floats
    other: Floats
    left: Floats  # the rating less the data's part


@dataclass(frozen=True)
class Equations:
    """Weighted normal equations of one side; equations of separate rows add up."""

    own: Floats
    cross: Floats
    left: Floats
    weight: float

    def __add__(self, other: Equations) -> Equations:
        return Equations(self.own + other.own, self.cross + other.cross, self.left + other.left,
                         self.weight + other.weight)  # fmt: skip

    def __sub__(self, other: Equations) -> Equations:
        return Equations(self.own - other.own, self.cross - other.cross, self.left - other.left,
                         self.weight - other.weight)  # fmt: skip

    def __mul__(self, by: float) -> Equations:
        return Equations(self.own * by, self.cross * by, self.left * by, self.weight * by)

    def after(self, own: Floats, other: Floats) -> Equations:
        """What is left to explain once both sides have these weights."""
        return Equations(self.own, self.cross, self.left - self.own @ own - self.cross @ other, self.weight)  # fmt: skip


def equations(side: Side, w: Floats) -> Equations:
    x = side.own * w[:, None]
    return Equations(x.T @ side.own, x.T @ side.other, x.T @ side.left, float(w.sum()))


def steps(player: Floats, day: Floats) -> tuple[Ints, Ints]:
    """Rows of the later date of each pair of dates, and each player's row on the date before it.

    ``day`` comes sorted in pairs: first, second, first, second. No row before is -1."""
    days, at = np.unique(day, return_inverse=True)
    if len(days) % 2:
        raise ValueError("dates must come in pairs")
    key = at * 10_000_000_000 + player.astype(np.int64)
    order = np.argsort(key)
    now = np.flatnonzero(at % 2 == 1)
    want = key[now] - 10_000_000_000
    i = np.minimum(np.searchsorted(key[order], want), len(key) - 1)
    back = order[i]
    return now, np.where(key[back] == want, back, -1)


def fit_prior(
    offense: Equations, defense: Equations, small: tuple[Floats, Floats], rounds: int = 12
) -> tuple[Floats, Floats]:
    """The weights of both priors. Each side's ratings lean a little on the other side's prior, so
    the two are fitted in turn until they agree. ``small`` is each input's penalty in units of its
    own mean square."""

    def factor(e: Equations, held: Floats) -> tuple[Floats, Floats]:
        scale = np.sqrt(np.maximum(np.diag(e.own), 0) / e.weight)
        inverse = np.where(scale > 1e-9, 1 / np.maximum(scale, 1e-9), 0.0)
        a = e.own * inverse[:, None] * inverse
        a[np.diag_indices(len(a))] += np.where(inverse > 0, held * e.weight, 1.0)
        return np.linalg.inv(a), inverse

    (ao, so), (ad, sd) = factor(offense, small[0]), factor(defense, small[1])
    a = np.zeros(len(offense.left))
    b = np.zeros(len(defense.left))
    for _ in range(rounds):
        a = so * (ao @ (so * (offense.left - offense.cross @ b)))
        b = sd * (ad @ (sd * (defense.left - defense.cross @ a)))
    return a, b
