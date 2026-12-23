"""Why a player has his rating today, in parts that add up to it exactly (#797).

BIL-Joint's rating is ``box part + on-court part``. The on-court part is what the filter learned
from possessions beyond the box score. The box part is a prior from 43 known quantities per
player. Half of that prior is a regression on these quantities, and the other half is v10's own
box prior, so today's values are split by a new regression on the same 43. What it misses is
shown as ``other``. The split describes the model. It does not claim that a skill causes points.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import numpy as np

from bil.models import bil_xrapm_pure as pure
from bil.models.bil_joint import FloatArray, IntArray

#: Places in ``pure._rates``: 0 points, 1 assists, 2 turnovers, 3 steals, 4 blocks, 5-6 rebounds,
#: 7 fouls, 8-10 shots, threes and free throws tried, 11 plus-minus, 12 usage, 13 assist share,
#: 14 true shooting, 15-17 shooting by type, 18 minutes, 19 PIE, 20 net rating, 21 on-off,
#: 22-27 products of two of these.
RATES = {
    "scoring": (0, 8, 10, 12, 14, 16, 17, 19, 22, 27),
    "threes": (9, 15),
    "playmaking": (1, 2, 13, 23),
    "rebounding": (5, 6, 26),
    "defensive_plays": (3, 4, 7, 24, 25),
    "team_results": (11, 20, 21),
    "minutes": (18,),
}
PARTS = (*RATES, "experience", "other", "on_court")
SIDES = ("offense", "defense")
Table = dict[str, Any]


def columns() -> dict[str, IntArray]:
    """The places of each skill's numbers in ``pure.stream_box_features``, long form and trend."""
    trend = {rate: 29 + i for i, rate in enumerate(pure._TRENDS)}
    out = {
        name: np.array([1 + r for r in rates] + [trend[r] for r in rates if r in trend])
        for name, rates in RATES.items()
    }
    out["experience"] = np.arange(29 + len(pure._TRENDS), pure.FEATURES)
    if sorted(np.concatenate(list(out.values())).tolist()) != list(range(1, pure.FEATURES)):
        raise ValueError("every box quantity must belong to one skill")
    return out


def split(features: FloatArray, prior: FloatArray, rating: FloatArray) -> dict[str, FloatArray]:
    """Parts of ``rating``, each averaging zero, as the ratings do. One row per rated player."""
    x = features[:, 1:] - features[:, 1:].mean(0)
    box = prior - prior.mean()
    # The small ridge only settles which of two nearly equal quantities gets the credit.
    beta = np.linalg.solve(x.T @ x + np.eye(x.shape[1]), x.T @ box)
    parts = {name: x[:, at - 1] @ beta[at - 1] for name, at in columns().items()}
    parts["other"] = box - np.sum(list(parts.values()), axis=0)
    parts["on_court"] = rating - box
    return parts


def table(
    snapshot: pure.Snapshot, features: FloatArray, prior: tuple[FloatArray, FloatArray],
    players: IntArray,
) -> Table:  # fmt: skip
    """Long form: one row per player, side and part. ``prior`` is already shrunk."""
    at = np.searchsorted(players, snapshot.players)
    x = features[at].astype(np.float64)
    out: Table = {"player_id": [], "side": [], "part": [], "points": []}
    for side, box, rating in zip(SIDES, prior, (snapshot.offense, snapshot.defense), strict=True):
        parts = split(x, box[at, 0], rating)
        if np.abs(np.sum(list(parts.values()), axis=0) - rating).max() > 1e-9:
            raise ValueError("the parts do not add up to the rating")
        for name in PARTS:
            out["player_id"].append(snapshot.players)
            out["side"].append(np.full(at.size, side))
            out["part"].append(np.full(at.size, name))
            out["points"].append(parts[name])
    return {k: np.concatenate(v) for k, v in out.items()}


def debuts(entered: Mapping[int, tuple[int, float, float]]) -> Table:
    """Ratings from before the first game of players whom the filter did not follow yet."""
    rows = sorted((p, *v) for p, v in entered.items())
    player, day, offense, defense = zip(*rows, strict=True) if rows else ((),) * 4
    return {
        "player_id": np.array(player, dtype=np.int64), "day": np.array(day, dtype=np.int64),
        "offense": np.array(offense, dtype=float), "defense": np.array(defense, dtype=float),
    }  # fmt: skip
