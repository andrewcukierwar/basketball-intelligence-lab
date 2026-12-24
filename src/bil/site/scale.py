"""How ratings are shown: closer to zero than the model's own (#909, ADR-0118).

The model's ratings are too far apart: from 2018-19 to 2025-26 a team's margin moved 0.86 points for
each point of its players' ratings. So the site multiplies every rating, its range and the replacement
level by ``SHOWN``. It is a change of units on the page. Forecasts and trades keep their numbers,
and the exports keep the model's own ratings. The web server imports this file.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

SHOWN = 0.86
RATING = ("offense", "defense", "net", "net_sd")


def shown(row: Mapping[str, Any], names: tuple[str, ...] = RATING) -> dict[str, Any]:
    """``row`` with its ratings as the site shows them."""
    return {k: v * SHOWN if k in names and v is not None else v for k, v in row.items()}


def roster(held: Mapping[str, Any]) -> dict[str, Any]:
    """The night's trade file in shown points. ``move`` grows in turn, so trades keep their results."""
    picks = held["picks"]
    if "points" in picks:
        points = {y: [v * SHOWN for v in row] for y, row in picks["points"].items()}
        picks = {**picks, "points": points}
    return {
        **held,
        "spare": held["spare"] * SHOWN,
        "move": held["move"] / SHOWN,
        "move_sd": held["move_sd"] / SHOWN,
        "picks": picks,
        "players": [
            {**p, **{k: [v * SHOWN for v in p[k]] for k in ("net", "offense", "defense", "sd")}}
            for p in held["players"]
        ],
    }
