"""Estimated skills with their context: the skills package of the EPM replica (#1047, gaps 3 and 4).

Three additions to ``skills_1031``, whose clocks, league rates, opponents and age curves stay.

- **Context.** Home, a second game in two days, and the teammates of a game move a stat. ``slopes``
  learns by how much from the *change* against a player's usual games, since his past already holds
  the usual. ``prepare`` then takes the *level* out of every past game, so that a skill means:
  at an average place, among average teammates.
- **Related skills.** A player is pulled to what players like him do. "Like him" now also covers what
  he does elsewhere: a good free-throw shooter who takes many threes probably makes them.
- **Twos at the rim and elsewhere** are separate skills (``split``).

Teammates are weighted by minutes known before the game. All fits use earlier seasons only.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace

import numpy as np

from bil.models import skills_1031 as sk

Array = sk.Array
Index = sk.Index
Mask = sk.Mask

USUAL_LIFE, USUAL_PAD = 60.0, 3.0  # days, games
SEASONS = 10  # of games behind the slopes
LEAST = 2000  # games with a forecast; with fewer, as for a new stat, context moves nothing yet
RIDGE = 200.0  # events, or attempts over four
#: Teammates' skills that may move any stat, beside the stat itself
MATES = ("usage", "three_rate", "assists")
RELATED = ("ft_pct", "three_rate", "two_rate", "assists", "oreb_rate", "blocks")


def split(twos: Array, made: Array, seen: Array) -> dict[str, Array]:
    """Rim and other twos, nothing where shot file and box score disagree by more than one shot.

    ``seen`` holds, from the shot file: rim shots, rim makes, all twos, all makes. Other twos are
    counted in the shot file too, never as a remainder of the box score.
    """
    rim, rim_made, other, other_made = seen[:, 0], seen[:, 1], seen[:, 2] - seen[:, 0], seen[:, 3] - seen[:, 1]  # fmt: skip
    good = (np.abs(seen[:, 2] - twos) <= 1) & (np.abs(seen[:, 3] - made) <= 1)
    good &= (rim_made >= 0) & (rim_made <= rim) & (other_made >= 0) & (other_made <= other)
    parts = {"rim": rim, "rim_made": rim_made, "other": other, "other_made": other_made}
    return {k: np.where(good, v, np.nan) for k, v in parts.items()}


@dataclass(frozen=True)
class Lists:
    """Who was expected in each team's game, from what was known before it."""

    side: Index  # a team's game, as a number
    player: Index
    minutes: Array


def mates(expected: Lists, value: Array, side: Index, player: Index) -> Array:
    """The average of a player's expected teammates, without him, weighted by minutes; 0 if none.

    ``value`` belongs to the rows of ``expected`` and is measured against the league, so an unknown
    teammate counts as average. ``side`` and ``player`` are the rows asked for.
    """
    v = np.nan_to_num(value)
    sides, at = np.unique(expected.side, return_inverse=True)
    top, base = np.bincount(at, expected.minutes * v), np.bincount(at, expected.minutes)
    spot = np.minimum(np.searchsorted(sides, side), len(sides) - 1)
    there = sides[spot] == side
    key = expected.side * 10_000_000 + expected.player
    order = np.argsort(key)
    want = side * 10_000_000 + player
    mine = order[np.minimum(np.searchsorted(key[order], want), len(key) - 1)]
    own = np.where(key[mine] == want, expected.minutes[mine], 0.0)
    left = np.where(there, base[spot] - own, 0.0)
    out: Array = np.where(left > 1e-9, (top[spot] - own * v[mine]) / np.maximum(left, 1e-9), 0.0)
    return out


def usual(player: Index, day: Index, x: Array, played: Mask) -> Array:
    """The context a player had in his recent earlier games, pulled to an average one."""
    out = np.zeros_like(x)
    top, base = np.zeros(x.shape[1]), 0.0
    last = 0
    for i in range(len(player)):
        if i == 0 or player[i] != player[i - 1]:
            top, base = np.zeros(x.shape[1]), 0.0
        else:
            fade = 2.0 ** (-(day[i] - last) / USUAL_LIFE)
            top, base = top * fade, base * fade
        out[i] = top / (base + USUAL_PAD)
        if played[i]:
            top, base = top + x[i], base + 1
        last = int(day[i])
    return out


def slopes(s: sk.Stat, rate: Array, change: Array, use: Mask) -> Array:
    """How a stat moves with the change of context, given its forecast ``rate``; an intercept leads."""
    ok = use & s.held & ~np.isnan(rate)
    if ok.sum() < LEAST:
        return np.zeros(change.shape[1] + 1)
    n, d, r = s.n[ok], s.d[ok], rate[ok]
    x = np.column_stack([np.ones(ok.sum()), change[ok]])
    pull = RIDGE * np.r_[0.0, np.ones(change.shape[1])] * np.maximum((x**2).mean(0), 1e-6)
    if s.share:
        w = d * 4 * np.clip(r * (1 - r), 0.01, None)
        out: Array = np.linalg.solve(
            (x * w[:, None]).T @ x + np.diag(pull), x.T @ (w * (n / d - r))
        )
        return out
    beta = np.zeros(x.shape[1])
    for _ in range(30):
        mu = d * r * np.exp(np.clip(x @ beta, -3, 3))
        step = np.linalg.solve((x * mu[:, None]).T @ x + np.diag(pull), x.T @ (n - mu) - pull * beta)  # fmt: skip
        beta += step
        if np.abs(step).max() < 1e-9:
            break
    return beta


def joined(opponent: Array, context: Array, share: bool) -> Array:
    """Opponent and context in one term, as ``skills_1031`` takes it."""
    out: Array = opponent + context if share else opponent * np.exp(np.clip(context, -1, 1))
    return out


def faced(rate: Array, term: Array, share: bool) -> Array:
    out: Array = np.clip(rate + term, 0.01, 0.99) if share else np.maximum(rate * term, 1e-6)
    return out


def fit_mean(x: Array, n: Array, e: Array, share: bool, who: Index) -> Array:
    """What players with some traits do, game by game; no player-season counts for too much.

    Traits may move within a season, unlike in ``skills_1031.fit_mean``. ``who`` numbers the
    player-seasons.
    """
    base = np.bincount(who, e)
    typical = np.median(base[base > 0]) if (base > 0).any() else 1.0
    scale = 1 / (1 + base / typical)[who]
    n, e = n * scale, e * scale
    x = np.column_stack([np.ones(len(x)), x])
    pull = sk.RIDGE * np.r_[0.0, np.ones(x.shape[1] - 1)]
    if share:
        out: Array = np.linalg.solve((x * e[:, None]).T @ x + np.diag(pull + sk.TINY), x.T @ n)
        return out
    beta = np.zeros(x.shape[1])
    beta[0] = np.log(max(n.sum(), 0.5) / max(e.sum(), 0.5))
    for _ in range(30):
        mu = e * np.exp(np.clip(x @ beta, -6, 4))
        step = np.linalg.solve((x * mu[:, None]).T @ x + np.diag(pull + sk.TINY), x.T @ (n - mu) - pull * beta)  # fmt: skip
        beta += np.clip(step, -1, 1)
        if np.abs(step).max() < 1e-8:
            break
    return beta


def prepare(g: sk.Games, s: sk.Stat, lg: Array, term: Array, traits: Array, season: int) -> sk.Prepared:  # fmt: skip
    """As ``skills_1031.prepare``, with context in ``term`` and related skills in ``traits``."""
    p = sk.prepare(g, s, lg, term, season)
    past = (g.season < season) & (p.e > 0)
    who = np.unique(g.player[past] * 10_000 + g.season[past], return_inverse=True)[1]
    weights = fit_mean(traits[past], p.n[past], p.e[past], s.share, who)
    return replace(p, mean=sk.mean_of(traits, weights, s.share), weights=weights)


@dataclass(frozen=True)
class Made:
    neutral: Array  # the skill, for the rows of the season
    known: Array  # with opponent and context of the game
    control: Array  # the old skill with the same opponent and context
    fit: sk.Fit
    slopes: Array


def season_of(
    g: sk.Games, s: sk.Stat, lg: Array, opponent: Array, old: Array, level: Array, before: Array,
    related: Mapping[str, Array], season: int, **search: object,
) -> tuple[Index, Made]:  # fmt: skip
    """One stat in one season. ``old`` is its present skill, ``level`` the context, ``before`` the usual.

    The control gets the *change* of context, because the old skill already holds the usual one. The
    new skill is that of an average place and gets the *level*.
    """
    use = (g.season < season) & (g.season >= season - SEASONS)
    change = level - before
    beta = slopes(s, faced(old, opponent, s.share), change, use)
    # Off the intercept: the level of the old skill is not at stake
    term = joined(opponent, level @ beta[1:], s.share)
    traits = np.column_stack([g.traits, *(np.nan_to_num(v) for v in related.values())])
    p = prepare(g, s, lg, term, traits, season)
    # Games are forecast with their context while the clocks are tuned
    aim = replace(p, now=p.now + term if s.share else p.now * term)
    fit = sk.tune(g, s, lg, aim, season, **search)
    row, neutral, _ = sk.apply(g, s, p, fit, season)
    control = faced(old, joined(opponent, change @ beta[1:], s.share), s.share)[row]
    return row, Made(neutral, faced(neutral, term[row], s.share), control, fit, beta)
