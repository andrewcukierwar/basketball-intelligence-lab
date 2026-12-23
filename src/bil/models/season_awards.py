"""Chances of the three big awards, from how voters chose in the past (#801).

A conditional logit: each eligible player gets points for a few season-end facts, and the chance of
winning is the share of ``exp(points)``. Season-end facts are not known yet, so ``forecast``
averages that share over the simulated seasons. Ten seasons of winners support only a few inputs.
**Original**, **Experimental**. No voter or betting data is used.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np
from numpy.typing import NDArray

FloatArray = NDArray[np.float64]
BoolArray = NDArray[np.bool_]

#: award -> what counts, each divided by a typical difference between candidates
INPUTS: dict[str, dict[str, float]] = {
    "mvp": {"production": 4.0, "team_wins": 8.0, "net": 2.0},
    "dpoy": {"defense": 1.0, "stops": 1.0, "team_wins": 8.0},
    "roy": {"production": 4.0, "games": 15.0},
}
AWARDS = tuple(INPUTS)
#: The league asks for 65 games since 2023-24, in a count that ``m13_season.full_games`` makes.
#: Rookies are exempt. The other two limits are ours: they only drop players no one would vote for.
NEEDED, NEEDED_BEFORE, RULE_FROM, NEEDED_ROOKIE = 65, 50, 2023, 33
SEASON = 82
PRIOR_MEAN, PRIOR_SD = 0.7, 1.0
MINUTES = 20.0  # a candidate's minutes a game


def production(s: Mapping[str, FloatArray]) -> FloatArray:
    """One number for a box score: points and plays made less shots and balls wasted."""
    return np.asarray(
        s["pts"] + 0.7 * s["reb"] + 0.9 * s["ast"] + 1.2 * s["stl"] + s["blk"] - s["tov"]
        - 0.7 * (s["fga"] - s["fgm"]) - 0.4 * (s["fta"] - s["ftm"])
    )  # fmt: skip


def stops(s: Mapping[str, FloatArray]) -> FloatArray:
    return np.asarray(s["stl"] + s["blk"] + 0.15 * s["reb"])


def needed(award: str, season: int, length: int = SEASON) -> float:
    """Games a winner must play."""
    if award == "roy":
        return NEEDED_ROOKIE * length / SEASON
    return (NEEDED if season >= RULE_FROM else NEEDED_BEFORE) * length / SEASON


def points(award: str, facts: Mapping[str, FloatArray], weight: FloatArray) -> FloatArray:
    return np.asarray(
        sum(w * facts[n] / scale
            for w, (n, scale) in zip(weight, INPUTS[award].items(), strict=True))
    )  # fmt: skip


def shares(value: FloatArray, allowed: BoolArray) -> FloatArray:
    """The last axis as chances. A row with nobody allowed is all zero."""
    top = np.where(allowed, value, -np.inf).max(-1, keepdims=True)
    raw = np.where(allowed, np.exp(np.minimum(value - np.where(np.isfinite(top), top, 0), 0)), 0.0)
    return np.asarray(raw / np.maximum(raw.sum(-1, keepdims=True), 1e-300))


def fit(
    award: str, seasons: Sequence[tuple[Mapping[str, FloatArray], BoolArray, int]]
) -> FloatArray:  # noqa: E501
    """Weights from past seasons: facts, who was eligible, and the winner's place."""
    scales = np.array(list(INPUTS[award].values()))
    xs = [np.column_stack([f[n] for n in INPUTS[award]]) / scales for f, _, _ in seasons]
    w = np.full(len(scales), PRIOR_MEAN)
    for _ in range(50):
        slope = (PRIOR_MEAN - w) / PRIOR_SD**2
        bend = np.eye(len(w)) / PRIOR_SD**2
        for x, (_, allowed, winner) in zip(xs, seasons, strict=True):
            p = shares(x @ w, allowed)
            middle = p @ x
            slope = slope + x[winner] - middle
            bend = bend + (x.T * p) @ x - np.outer(middle, middle)
        move = np.linalg.solve(bend, slope)
        w = w + move * min(1.0, 1.0 / max(float(np.abs(move).max()), 1e-9))
    return np.asarray(w)


def eligible(now: Mapping[str, FloatArray], games_left: FloatArray, limit: float) -> BoolArray:
    return np.asarray(now["counted"] + games_left >= limit)


def forecast(
    award: str, weight: FloatArray, now: Mapping[str, FloatArray], ahead: Mapping[str, FloatArray],
    games_left: FloatArray, wins: FloatArray, limit: float, noise: FloatArray, allowed: BoolArray,
) -> FloatArray:  # fmt: skip
    """Each player's chance. ``games_left`` and ``wins`` are draws x players.

    ``now`` has per-game ``production`` and ``stops`` so far, ``net``, ``defense``, ``games`` and
    ``counted``, the games that count for ``limit``. Every game to come counts.
    ``ahead`` has the first two for the games to come. ``noise`` is draws x players, unit normal.
    """
    games = now["games"] + games_left
    share = games_left / np.maximum(games, 1)
    facts: dict[str, Any] = {"games": games, "team_wins": wins}
    for name, size in (("production", 2.5), ("stops", 0.4)):
        facts[name] = now[name] * (1 - share) + share * (ahead[name] + size * noise)
    for name, size in (("net", 1.0), ("defense", 0.6)):
        facts[name] = now[name] + size * share * noise
    p = shares(points(award, facts, weight), allowed & eligible(now, games_left, limit))
    return np.asarray(p.mean(0))
