"""Estimated skills: what each player will do per opportunity in his next game (#1031, stage 1 of #1038).

Every skill is read from the table of ``bil.data.player_games`` as a count and its opportunities.
For the seasons before a summer the engine learns, per stat, how fast old games fade, how much a
player is pulled to the mean of players like him, and how the stat moves with age. It then forecasts
the next season day by day.

**Counts per possession** are compared with what an average player would have had:
``index = (sum w n + k m) / (sum w e + k)``, with ``e = d x league x opponent x age``. The forecast
is ``index x league now x age now``. ``k`` counts expected events.
**Shares** such as three-point percentage use differences instead of ratios, and ``k`` counts attempts.

``w = 2^(-days / a - possessions / b)``: one search decides how much each clock matters. ``m`` is what
players of the same size, position, draft slot and experience do. The league rate, opponent and all
sums for a day use earlier days only.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray
from scipy.optimize import differential_evolution  # type: ignore[import-untyped]

Array = NDArray[np.float64]
Index = NDArray[np.int64]
Mask = NDArray[np.bool_]

#: log10 of the half-life in days, in possessions on the floor, and of the pull to the mean
BOUNDS = ((np.log10(20), 4.0), (3.0, 6.0), (-1.0, 3.5))
WINDOW = 5  # seasons whose games are forecast while tuning
LEAGUE_LIFE = 14.0  # days
SUMMER = 0.25  # of the league's sums are kept into a new season
OPPONENT_LIFE, OPPONENT_GAMES = 60.0, 15.0
AGES = (19.0, 40.0)
RIDGE = 20.0
SEARCH = {"popsize": 8, "maxiter": 25, "tol": 1e-4, "polish": False, "seed": 1031}
TINY = 1e-9


@dataclass(frozen=True)
class Games:
    """Player-games in order of player, then day; one row per player and day."""

    player: Index
    day: Index
    season: Index
    playoffs: Mask
    opponent: Index
    possessions: Array  # both ends
    age: Array
    traits: Array  # what is known of a player before his season: size, position, draft, experience

    def __post_init__(self) -> None:
        later = np.diff(self.player) * 1_000_000 + np.diff(self.day)
        if (later <= 0).any():
            raise ValueError("games must be in order of player and day, one a day")


@dataclass(frozen=True)
class Stat:
    n: Array  # nan where not recorded
    d: Array
    share: bool

    @property
    def held(self) -> Mask:
        return ~np.isnan(self.n) & (np.nan_to_num(self.d) > 0)


@dataclass(frozen=True)
class Fit:
    params: Array  # as BOUNDS
    age: Array  # slope and curve of the yearly change
    mean: Array  # weights of the traits
    loss: float


def before(day: Index, key: Index, n: Array, d: Array, life: float) -> tuple[Array, Array, Index]:
    """Decayed sums per ``key`` over strictly earlier days, for each row."""
    order = np.lexsort((day, key))
    k, t = key[order], day[order]
    first = np.r_[True, (np.diff(k) != 0) | (np.diff(t) != 0)]
    group = np.cumsum(first) - 1
    top, base = (np.bincount(group, x[order]) for x in (n, d))
    keys, days = k[first], t[first]
    out = np.zeros((2, len(keys)))
    a = b = 0.0
    for i in range(1, len(keys)):
        if keys[i] != keys[i - 1]:
            a = b = 0.0
            continue
        w = 2.0 ** (-(days[i] - days[i - 1]) / life)
        a, b = (a + top[i - 1]) * w, (b + base[i - 1]) * w
        out[0, i], out[1, i] = a, b
    back = np.empty(len(day), dtype=np.int64)
    back[order] = group
    return out[0][back], out[1][back], back


def league(g: Games, s: Stat) -> Array:
    """The league rate known on the morning of each row's day.

    A season starts from the last regular-season rate, with the weight of about five days of games.
    Playoffs start from the regular season times the change seen in the last three playoffs.
    """
    n, d = np.where(s.held, s.n, 0.0), np.where(s.held, s.d, 0.0)
    days, back = np.unique(g.day, return_inverse=True)
    late = np.zeros(len(days), dtype=bool)
    late[back[g.playoffs]] = True
    year = np.zeros(len(days), dtype=np.int64)
    year[back] = g.season
    top, base = np.bincount(back, n), np.bincount(back, d)
    out = np.full(len(days), np.nan)
    a = b = 0.0
    changes: list[float] = []
    regular = post = 0.0
    p = q = 0.0
    for i in range(len(days)):
        if i and year[i] != year[i - 1]:
            if q > 0 and regular > 0:
                changes.append(p / q / regular)
            p = q = 0.0
            a, b = a * SUMMER, b * SUMMER
        if late[i]:
            change = float(np.mean(changes[-3:])) if changes else 1.0
            # The first days of a playoff lean on the usual change, worth three days of games
            post = regular * change
            pad = 3 * b / max(LEAGUE_LIFE, 1)
            out[i] = (p + pad * post) / (q + pad) if q + pad > 0 else np.nan
            p, q = p + top[i], q + base[i]
            continue
        if i and year[i] == year[i - 1]:
            fade = 2.0 ** (-(days[i] - days[i - 1]) / LEAGUE_LIFE)
            a, b = a * fade, b * fade
        out[i] = a / b if b > 0 else np.nan
        a, b = a + top[i], b + base[i]
        regular = a / b if b > 0 else 0.0
    rate: Array = out[back]
    return rate


def expected(s: Stat, lg: Array, factor: Array) -> tuple[Array, Array]:
    """What is summed for a past game: the count, or its excess for a share, and the opportunities."""
    ok = s.held & ~np.isnan(lg)
    n, d = np.where(ok, s.n, 0.0), np.where(ok, s.d, 0.0)
    lg = np.where(ok, lg, 0.0)
    if s.share:
        return n - d * (lg + factor), d
    return n, d * lg * factor


def opponent(g: Games, s: Stat, lg: Array) -> Array:
    """How an opponent moves the stat, from its earlier games: a factor, or a difference for a share."""
    n, e = expected(s, lg, np.zeros(len(lg)) if s.share else np.ones(len(lg)))
    top, base, group = before(g.day, g.opponent, n, e, OPPONENT_LIFE)
    # The size of a usual game, from earlier days only
    days, back = np.unique(g.day, return_inverse=True)
    size = np.bincount(group, e)
    when = np.zeros(len(size), dtype=np.int64)
    when[group] = back
    total = np.cumsum(np.bincount(when, size, len(days)))
    games = np.cumsum(np.bincount(when, size > 0, len(days)))
    usual = np.r_[1.0, total[:-1] / np.maximum(games[:-1], 1)]
    pad = OPPONENT_GAMES * np.maximum(usual, 1e-3)[back]
    out: Array = top / (base + pad) if s.share else (top + pad) / (base + pad)
    return out


def _seasons(g: Games, use: Mask) -> tuple[Index, Index]:
    """The first row of each player-season among ``use``, and the group of every row of ``use``."""
    key = g.player[use] * 10_000 + g.season[use]
    _, first, group = np.unique(key, return_index=True, return_inverse=True)
    return np.flatnonzero(use)[first], group


def age_change(age: Array, curve: Array) -> Array:
    """The level at an age against age 27, from a yearly change that is a line in age."""
    x = np.clip(age, *AGES) - 27.0
    out: Array = curve[0] * x + curve[1] * x**2 / 2
    return out


def fit_age(g: Games, n: Array, e: Array, share: bool, use: Mask) -> Array:
    """The yearly change from players' own consecutive seasons, pulled to none."""
    first, group = _seasons(g, use)
    top, base = np.bincount(group, n[use]), np.bincount(group, e[use])
    who, year = g.player[first], g.season[first]
    pair = np.flatnonzero((who[1:] == who[:-1]) & (year[1:] == year[:-1] + 1))
    a, b = pair, pair + 1
    if share:
        ok = (base[a] > 0) & (base[b] > 0)
        a, b = a[ok], b[ok]
        change = top[b] / base[b] - top[a] / base[a]
        w = base[a] * base[b] / (base[a] + base[b]) / 0.25
    else:
        # Half an event keeps empty seasons finite and is the same on both sides
        rate = (top + 0.5) / (base + 0.5)
        change = np.log(rate[b] / rate[a])
        w = 1 / (1 / (top[a] + 0.5) + 1 / (top[b] + 0.5) + 0.02)
    x = np.clip((g.age[first][a] + g.age[first][b]) / 2, *AGES) - 27.0
    design = np.column_stack([np.ones(len(x)), x])
    gram = (design * w[:, None]).T @ design + np.diag([1.0, 25.0]) * RIDGE
    out: Array = np.linalg.solve(gram, (design * w[:, None]).T @ change)
    return out


def fit_mean(g: Games, n: Array, e: Array, share: bool, use: Mask) -> Array:
    """What players with given traits do, from player-seasons; no player counts for too much."""
    first, group = _seasons(g, use)
    top, base = np.bincount(group, n[use]), np.bincount(group, e[use])
    x = np.column_stack([np.ones(len(first)), g.traits[first]])
    pull = RIDGE * np.r_[0.0, np.ones(x.shape[1] - 1)]
    typical = np.median(base[base > 0]) if (base > 0).any() else 1.0
    scale = 1 / (1 + base / typical)
    top, base = top * scale, base * scale
    if share:
        gram = (x * base[:, None]).T @ x + np.diag(pull + TINY)
        out: Array = np.linalg.solve(gram, x.T @ top)
        return out
    beta = np.zeros(x.shape[1])
    beta[0] = np.log(max(top.sum(), 0.5) / max(base.sum(), 0.5))
    for _ in range(30):
        mu = base * np.exp(np.clip(x @ beta, -6, 4))
        step = np.linalg.solve(
            (x * mu[:, None]).T @ x + np.diag(pull + TINY), x.T @ (top - mu) - pull * beta
        )
        beta += np.clip(step, -1, 1)
        if np.abs(step).max() < 1e-8:
            break
    return beta


def mean_of(traits: Array, weights: Array, share: bool) -> Array:
    x: Array = weights[0] + traits @ weights[1:]
    out: Array = x if share else np.exp(np.clip(x, -6, 4))
    return out


class Matrix:
    """Rows of chosen players laid out as player by game, so that decayed sums are running sums."""

    def __init__(self, g: Games, use: Mask) -> None:
        self.rows = np.flatnonzero(use)
        player = g.player[self.rows]
        start = np.r_[0, np.flatnonzero(np.diff(player)) + 1]
        size = np.diff(np.r_[start, len(player)])
        # Players of like length share a block, or the longest career would set the width of all
        self.blocks: list[tuple[Index, Mask]] = []
        order = np.argsort(size)
        for part in np.array_split(order, min(6, len(order))):
            width = int(size[part].max())
            at = np.arange(width)[None, :]
            real = at < size[part][:, None]
            where = np.where(real, start[part][:, None] + at, 0)
            self.blocks.append((where, real))
        played = np.cumsum(g.possessions[self.rows])
        played -= np.repeat(played[start] - g.possessions[self.rows][start], size)
        played -= g.possessions[self.rows]  # before the game
        day = g.day[self.rows].astype(float)
        self.days = day - np.repeat(day[start], size)
        self.played = played
        self.start, self.size = start, size

    def sums(self, values: tuple[Array, ...], days: float, played: float) -> list[Array]:
        """Decayed sums over each player's earlier games, one array for each of ``values``."""
        out = [np.zeros(len(self.rows)) for _ in values]
        clock = np.log(2) * (self.days / days + self.played / played)
        # Halfway through each career is zero, so that no power overflows
        clock -= np.repeat(clock[self.start + self.size - 1] / 2, self.size)
        for where, real in self.blocks:
            up = np.exp(clock[where]) * real
            for result, value in zip(out, values, strict=True):
                total = np.cumsum(value[where] * up, axis=1)
                shifted = np.zeros_like(total)
                shifted[:, 1:] = total[:, :-1]
                result[where[real]] = (shifted[real]) / up[real]
        return out


def forecast(top: Array, base: Array, k: float, mean: Array, now: Array, share: bool) -> Array:
    """The rate expected next: ``now`` is the league rate with the player's age change."""
    level = (top + k * mean) / (base + k)
    out: Array = np.clip(now + level, 0.01, 0.99) if share else np.maximum(now * level, 1e-6)
    return out


def loss(n: Array, d: Array, rate: Array, share: bool) -> Array:
    """Negative log likelihood of each game, without the terms that no forecast changes."""
    if share:
        out: Array = -(n * np.log(rate) + (d - n) * np.log1p(-rate))
        return out
    out = d * rate - n * np.log(rate)
    return out


@dataclass
class Prepared:
    """One stat before a summer: past games on the scale of an average player of that age."""

    n: Array
    e: Array
    now: Array
    mean: Array
    curve: Array
    weights: Array


def prepare(g: Games, s: Stat, lg: Array, opp: Array, season: int) -> Prepared:
    """Age curve and mean from the seasons before ``season``; the scaled games of all seasons."""
    past = g.season < season
    n, e = expected(s, lg, opp)
    curve = fit_age(g, n, e, s.share, past)
    change = age_change(g.age, curve)
    factor = opp + change if s.share else opp * np.exp(change)
    n, e = expected(s, lg, factor)
    weights = fit_mean(g, n, e, s.share, past)
    now = np.nan_to_num(lg) + change if s.share else np.nan_to_num(lg) * np.exp(change)
    return Prepared(n, e, now, mean_of(g.traits, weights, s.share), curve, weights)


def tune(g: Games, s: Stat, lg: Array, p: Prepared, season: int, **search: object) -> Fit:
    """Clocks and pull that best forecast the games of the ``WINDOW`` seasons before ``season``."""
    target = s.held & ~np.isnan(lg) & (g.season < season) & (g.season >= season - WINDOW)
    active = np.isin(g.player, np.unique(g.player[target])) & (g.season < season)
    m = Matrix(g, active)
    row = m.rows
    aim = target[row]
    n, d = s.n[row][aim], s.d[row][aim]
    now, mean = p.now[row][aim], p.mean[row][aim]
    held = (p.n[row], p.e[row])
    size = d.sum()

    def miss(x: Array) -> float:
        top, base = m.sums(held, 10 ** x[0], 10 ** x[1])
        rate = forecast(top[aim], base[aim], 10 ** x[2], mean, now, s.share)
        return float(loss(n, d, rate, s.share).sum() / size)

    found = differential_evolution(miss, BOUNDS, **(SEARCH | search))
    return Fit(np.asarray(found.x), p.curve, p.weights, float(found.fun))


def apply(g: Games, s: Stat, p: Prepared, fit: Fit, season: int) -> tuple[Index, Array, Array]:
    """The rows of ``season``, their forecasts and the effective sample behind each."""
    active = np.isin(g.player, np.unique(g.player[g.season == season])) & (g.season <= season)
    m = Matrix(g, active)
    days, played, k = 10**fit.params
    top, base = m.sums((p.n[m.rows], p.e[m.rows]), days, played)
    (square,) = m.sums((p.e[m.rows],), days / 2, played / 2)
    aim = g.season[m.rows] == season
    row = m.rows[aim]
    rate = forecast(top[aim], base[aim], k, p.mean[row], p.now[row], s.share)
    with np.errstate(invalid="ignore", divide="ignore"):
        effective = np.where(square[aim] > 0, base[aim] ** 2 / square[aim], 0.0)
    return row, rate, effective


# --- The forecasts to beat ---------------------------------------------------------------------------

PADS = tuple(10.0**x for x in np.arange(0.5, 3.6, 0.25))  # attempts for shares
OLD_LIVES = (1e9, 30.0, 90.0, 365.0)


def plain(
    g: Games, s: Stat, lg: Array, season: int, life: float, pad: float, this_season: bool = False,
    m: Matrix | None = None,
) -> tuple[Index, Array]:  # fmt: skip
    """Raw decayed rates pulled to the league rate of the day, for all rows of ``m``."""
    m = m or Matrix(g, g.season <= season)
    row = m.rows
    n, d = np.where(s.held, s.n, 0.0)[row], np.where(s.held, s.d, 0.0)[row]
    top, base = m.sums((n, d), life, 1e12)
    if this_season:
        # Sums of a season are the sums now less those at its start, which have no decay
        starts = np.r_[True, (np.diff(g.player[row]) != 0) | (np.diff(g.season[row]) != 0)]
        group = np.cumsum(starts) - 1
        top, base = top - top[starts][group], base - base[starts][group]
    rate = (top + pad * np.nan_to_num(lg[row])) / (base + pad)
    return row, np.clip(rate, 0.01, 0.99) if s.share else np.maximum(rate, 1e-6)


def controls(
    g: Games, s: Stat, lg: Array, season: int, apex: tuple[float, float] | None
) -> Iterator[tuple[str, Index, Array]]:
    """Season to date and our earlier engine's design, each tuned on the same games as the new one,
    and APEX's rates with their fixed half-life and pad."""
    unit = 1.0 if s.share else 75.0  # possessions in 36 minutes
    target = s.held & ~np.isnan(lg) & (g.season < season) & (g.season >= season - WINDOW)
    active = np.isin(g.player, np.unique(g.player[target | (g.season == season)]))
    m = Matrix(g, active & (g.season <= season))
    aim, now = target[m.rows], g.season[m.rows] == season
    row = m.rows
    designs = {
        "season to date": [(1e9, p * unit / (1 if s.share else 10), True) for p in PADS],
        "earlier engine": [
            (life, pad * unit, False)
            for life in OLD_LIVES
            for pad in ((10, 50, 200) if s.share else (2, 10, 50))
        ],
    }
    if apex:
        designs["APEX rates"] = [(*apex, False)]
    for name, grid in designs.items():
        best: tuple[float, Array] | None = None
        for life, pad, only in grid:
            _, rate = plain(g, s, lg, season, life, pad, only, m)
            miss = float(loss(s.n[row][aim], s.d[row][aim], rate[aim], s.share).sum())
            if best is None or miss < best[0]:
                best = miss, rate[now]
        assert best is not None
        yield name, row[now], best[1]
