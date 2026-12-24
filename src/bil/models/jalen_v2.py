"""JALEN v2 (#909, #915, #916): BIL-Joint with two additions. Its filter is unchanged.

1. ``corrected_prior`` moves the box prior by age, playing time, its trend, experience and time
   missed. An online ridge learns the weights from earlier possessions only.
2. ``stacking`` learns, from earlier seasons, that five players do not add up exactly. Good
   offensive players are worth less together, the best one is worth more, and good offense gains
   less against good defense. ``stacked_side`` carries that to a team's projected minutes.

Protocol: docs/research/jalen-v2-protocol.md. Evidence: Original model, Experimental result.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bil.models import bil_xrapm_pure as pure
from bil.models.bil_joint import Prior, leverage

FloatArray = NDArray[np.float64]
IntArray = NDArray[np.int64]
Moments = tuple[FloatArray, FloatArray]

FIRST_SIGNALS = 2010  # the correction learns from this season's possessions on
FIRST_STACKING = 2016  # the first season with ratings before every game
SIGNALS = (
    "past 32", "past 35", "under 23", "low minutes", "high minutes", "no recent game",
    "minutes up this month", "minutes up this season", "new to the league", "veteran mileage",
    "missed time",
)  # fmt: skip
_C = pure.CONTEXT


@dataclass(frozen=True)
class Settings:
    penalty: float = 4e5  # possessions of pull toward no correction, on each signal
    context_penalty: float = 10.0
    stacking_pull: float = 0.002  # ridge on the three stacking terms, as a share of their size


SETTINGS = Settings()


# --- Player signals ---------------------------------------------------------------------------------


def signals(
    logs: pure.BoxLogs,
    players: IntArray,
    steps: Sequence[tuple[int, int]],
    birth: Mapping[int, int],
    first: int = FIRST_SIGNALS - 1,
) -> dict[int, FloatArray]:
    """``SIGNALS`` for every player before each ``(season, day)`` from ``first`` on."""
    minutes = logs.values[:, pure._C["min"]]
    who = np.searchsorted(players, logs.player)
    n = players.size
    born = np.array([birth.get(int(p), 0) for p in players], dtype=np.float64)
    lives = (10.0, 60.0, 365.0)
    recent = [np.zeros((n, 2)) for _ in lives]  # decayed minutes and games
    career, missed, last = np.zeros(n), np.zeros(n), np.zeros(n)
    used, at = 0, None
    out = {}
    for season, day in steps:
        end = int(np.searchsorted(logs.day, day))
        rows = slice(used, end)
        for k, life in enumerate(lives):
            if at is not None:
                recent[k] *= 0.5 ** ((day - at) / life)
            weight = 0.5 ** ((day - logs.day[rows]) / life)
            np.add.at(
                recent[k], who[rows], np.column_stack([minutes[rows], np.ones(end - used)]) * weight[:, None]
            )  # fmt: skip
        if at is not None:
            missed *= 0.5 ** ((day - at) / 30)
        for p, played in zip(who[rows].tolist(), logs.day[rows].tolist(), strict=True):
            gap = played - last[p]
            if last[p] and 14 <= gap <= 120:
                missed[p] = max(missed[p], min(gap, 60) / 30)
            last[p] = max(last[p], played)
        np.add.at(career, who[rows], minutes[rows])
        used, at = end, day
        if season < first:
            continue
        month, form, year = recent

        def average(total: FloatArray, pad: int, level: float = 10.0) -> FloatArray:
            mean: FloatArray = (total[:, 0] + pad * level) / (total[:, 1] + pad)
            return mean

        age = np.where(born > 0, (day - born) / 365.25, 26.0)
        load = average(form, 3)
        out[day] = np.column_stack(
            [
                2 * np.clip(age - 32, 0, 9) / 3,
                np.clip(age - 35, 0, 6),
                np.clip(23 - age, 0, 4),
                np.clip(16 - load, 0, 12) / 3,
                2 * np.clip(load - 28, 0, 10) / 5,
                2.0 * (form[:, 1] < 1),
                np.clip((average(month, 1) - average(form, 1)) / 3, -4, 4),
                np.clip((average(form, 2) - average(year, 2)) / 4, -4, 4),
                2 * np.exp(-career / 1500),
                np.log1p(career / 1000) * (age > 30),
                2 * missed,
            ]
        )
    return out


def _free_intercept(gram: FloatArray, moment: FloatArray) -> Moments:
    """One season's sums with its own league average taken out."""
    if gram[0, 0] <= 0:
        return gram[1:, 1:], moment[1:]
    row = gram[1:, 0] / gram[0, 0]
    return gram[1:, 1:] - np.outer(row, gram[0, 1:]), moment[1:] - np.outer(row, moment[0])


def corrected_prior(
    blocks: Sequence[pure.Block],
    prior: Prior,
    given: Mapping[int, FloatArray],
    shrink: float,
    s: Settings = SETTINGS,
) -> dict[int, tuple[FloatArray, FloatArray]]:
    """``prior`` plus the signals' weights so far. ``shrink`` is what the filter multiplies it by.

    Each day's weights use possessions from earlier days. The day is absorbed after its prior is set.
    """
    size = len(SIGNALS)
    wide = _C + 2 * size
    penalty = np.diag(np.r_[np.full(_C - 1, s.context_penalty), np.full(2 * size, s.penalty)])
    done: Moments = np.zeros((wide - 1, wide - 1)), np.zeros((wide - 1, 3))
    gram, moment = np.zeros((wide, wide)), np.zeros((wide, 3))
    by_day: dict[int, list[pure.Block]] = {}
    for b in sorted(blocks, key=lambda b: (b.week, not b.regular)):
        by_day.setdefault(b.week, []).append(b)
    out = dict(prior)
    current: int | None = None
    for day in sorted(given.keys() & prior.keys()):
        today = by_day.get(day, [])
        season = today[0].season if today else current
        if season != current and current is not None:
            g, m = _free_intercept(gram, moment)
            done = done[0] + g, done[1] + m
            gram[:], moment[:] = 0, 0
        current = season
        g, m = _free_intercept(gram, moment)
        weights = pure._solve(done[0] + g + penalty, done[1] + m)[_C - 1 :]
        x = given[day]
        offense, defense = (shrink * p for p in prior[day])
        out[day] = (
            (offense + x @ weights[:size]) / shrink,
            (defense + x @ weights[size:]) / shrink,
        )
        for b in today:
            if b.season < FIRST_SIGNALS:
                continue
            k = b.players.size
            keep = np.r_[np.arange(_C), np.arange(pure.FIXED, pure.FIXED + 2 * k)]
            into = np.zeros((keep.size, wide))
            into[:_C, :_C] = np.eye(_C)
            into[_C : _C + k, _C : _C + size] = x[b.players]
            into[_C + k :, _C + size :] = x[b.players]
            part = b.gram[np.ix_(keep, keep)]
            # Against the uncorrected prior, so that the weights are the whole correction.
            known = np.vstack([np.zeros((_C, 3)), offense[b.players], defense[b.players]])
            left = b.moment[keep] - part @ known
            gram += into.T @ part @ into
            moment += into.T @ left
    return out


# --- Talent stacking ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Stacking:
    """Points per 100 possessions. The defaults are plain addition."""

    crowding: float = 0.0  # on the squared sum of offensive ratings on the floor
    star: float = 0.0  # on the best offensive rating on the floor
    clash: float = 0.0  # on the offense's sum times the defense's
    offense: float = 1.0  # what is left on the plain sums
    defense: float = 1.0


ADDITIVE = Stacking()
_BASE = 8 + 3  # game state, then offense, defense and team effects


def lineup_moments(z: Mapping[str, Any], snapshots: Mapping[int, pure.Snapshot]) -> Moments:
    """One season's regular possessions against as-of ratings, with each day's average removed."""
    day = z["known_ord"].astype(np.int64)
    regular = z["regular"].astype(bool)
    segment, share = z["seg_possession"], z["seg_share"].astype(np.float64)
    five = [z["seg_offense"], z["seg_defense"]]
    full = (five[0] > 0).all(1) & (five[1] > 0).all(1) & regular[segment]
    team = [z[k].astype(np.int64) - pure.FIRST_TEAM_ID for k in ("offense_team", "defense_team")]
    x, covered = np.zeros((day.size, 6)), np.zeros(day.size)
    of = day[segment]
    order = np.flatnonzero(full)
    order = order[np.argsort(of[order], kind="stable")]
    nothing = np.zeros((_BASE + 3, _BASE + 3)), np.zeros(_BASE + 3)
    if not order.size:
        return nothing
    days, starts = np.unique(of[order], return_index=True)
    for d, rows in zip(days.tolist(), np.split(order, starts[1:]), strict=True):
        if d not in snapshots:
            continue
        snap = snapshots[d]
        rated = []
        for ids, values in zip(five, (snap.offense, snap.defense), strict=True):
            i = np.searchsorted(snap.players, ids[rows]).clip(0, snap.players.size - 1)
            known = snap.players[i] == ids[rows]
            rated.append(np.where(known, values[i], np.percentile(values, 15)))
        o, against = rated[0].sum(1), rated[1].sum(1)
        own = snap.team_offense[team[0][segment[rows]]]
        other = snap.team_defense[team[1][segment[rows]]]
        columns = [o, -against, own - other, o**2, rated[0].max(1), o * against]
        np.add.at(x, segment[rows], np.column_stack(columns) * share[rows, None])
        np.add.at(covered, segment[rows], share[rows])
    use = covered > 0.999
    if not use.any():
        return nothing
    context = z["context"].astype(np.float64)
    points = 0.5 * (z["y_pp100"] + z["y_luck_pp100"]).astype(np.float64)
    weight = leverage(context)[use]
    values = np.column_stack([context, x, points])[use]
    _, which = np.unique(day[use], return_inverse=True)
    total = np.bincount(which, weight)
    for j in range(values.shape[1]):
        values[:, j] -= (np.bincount(which, weight * values[:, j]) / total)[which]
    a, y = values[:, :-1], values[:, -1]
    return a.T @ (a * weight[:, None]), a.T @ (weight * y)


def stacking(moments: Sequence[Moments], s: Settings = SETTINGS) -> Stacking:
    """The three terms from the given seasons. Pass only seasons before the one being forecast."""
    if not moments:
        return ADDITIVE
    gram = sum((g for g, _ in moments), np.zeros_like(moments[0][0]))
    right = sum((h for _, h in moments), np.zeros_like(moments[0][1]))
    if not gram[_BASE - 3, _BASE - 3] > 0:
        return ADDITIVE

    def fit(size: int) -> FloatArray:
        pull = np.full(size, 1e-6)
        pull[_BASE:] += s.stacking_pull * np.diag(gram)[_BASE:size]
        return pure._solve(gram[:size, :size] + np.diag(pull), right[:size, None])[:, 0]

    plain, full = fit(_BASE), fit(_BASE + 3)
    return Stacking(
        crowding=float(full[_BASE]),
        star=float(full[_BASE + 1]),
        clash=float(full[_BASE + 2]),
        offense=float(full[_BASE - 3] / plain[_BASE - 3]),
        defense=float(full[_BASE - 2] / plain[_BASE - 2]),
    )


def _best_on_floor(rating: FloatArray, on: FloatArray) -> float:
    """Average best rating on the floor, treating each player's presence as independent."""
    order = np.argsort(-rating)
    p = on[order]
    chance = p * np.r_[1.0, np.cumprod(1 - p)[:-1]]
    return float(chance @ rating[order] / max(chance.sum(), 1e-9))


def _squared_sum(rating: FloatArray, on: FloatArray) -> float:
    """Average squared sum when exactly five play, each with chance ``on``.

    Uses Hájek's variance for a draw of fixed size, exact when the chances are equal.
    """
    each = on * (1 - on)
    open_places = int((each > 0).sum())
    if open_places < 2:
        return float((on @ rating) ** 2)
    middle = each @ rating / each.sum()
    spread = each @ (rating - middle) ** 2 * open_places / (open_places - 1)
    return float((on @ rating) ** 2 + spread)


def stacked_sides(
    snapshot: pure.Snapshot,
    minutes: tuple[Mapping[int, float], Mapping[int, float]],
    teams: tuple[int, int],
    rule: Stacking,
) -> pure.Sides:
    """Home and away offense and defense on projected minutes. ``ADDITIVE`` gives ``pure.project``."""
    values = np.column_stack([snapshot.offense, snapshot.defense])
    cold = np.percentile(values, 15, axis=0)
    plain, extra = [], []
    for played, team_id in zip(minutes, teams, strict=True):
        ids = np.array(list(played), dtype=np.int64)
        share = np.array(list(played.values()), dtype=np.float64) / 48
        on = share.clip(0, 1)
        i = np.searchsorted(snapshot.players, ids).clip(0, snapshot.players.size - 1)
        rated = np.where((snapshot.players[i] == ids)[:, None], values[i], cold)
        plain.append(share @ rated)
        extra.append(
            rule.crowding * _squared_sum(rated[:, 0], on)
            + rule.star * _best_on_floor(rated[:, 0], on)
        )
    out = []
    for me, other in ((0, 1), (1, 0)):
        team = teams[me] - pure.FIRST_TEAM_ID
        mine, theirs = plain[me], plain[other]
        # The clash belongs to neither side, so half goes on the offense and half on the defense.
        out += [
            snapshot.team_offense[team] + rule.offense * mine[0] + extra[me]
            + rule.clash * mine[0] * theirs[1] / 2,
            snapshot.team_defense[team] + rule.defense * mine[1]
            - rule.clash * theirs[0] * mine[1] / 2,
        ]  # fmt: skip
    return float(out[0]), float(out[1]), float(out[2]), float(out[3])
