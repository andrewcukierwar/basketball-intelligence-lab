"""How ratings are shown: closer to zero than the model's own, each side by its own amount.

The model's ratings are too far apart. From 2018-19 to 2025-26 a team scored 0.93 points for each
point of its players' offense and stopped 0.85 for each point of their defense (#921, ADR-0121;
``bil.evaluation.side_scales``). So the site multiplies offense by ``OFFENSE`` and defense by
``DEFENSE``, and a rating is their sum. It is a change of units on the page. Forecasts and trades
keep their numbers, and the exports keep the model's own ratings. The web server imports this file.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

OFFENSE, DEFENSE = 0.93, 0.85
SIDES = {"offense": OFFENSE, "defense": DEFENSE}
#: The pair as the benchmark files and the trade file carry it
PAIR = [OFFENSE, DEFENSE]
#: For a number with no sides, such as the replacement level: half of it is taken from each side
EVEN = (OFFENSE + DEFENSE) / 2


def net(offense: Any, defense: Any) -> Any:
    """The shown rating from the model's two sides, for numbers or arrays."""
    return OFFENSE * offense + DEFENSE * defense


def spread(offense_sd: Any, defense_sd: Any, net_sd: Any) -> Any:
    """The shown rating's standard deviation. How the sides move together comes from ``net_sd``."""
    both = net_sd**2 - offense_sd**2 - defense_sd**2  # twice the covariance
    found = (OFFENSE * offense_sd) ** 2 + (DEFENSE * defense_sd) ** 2 + OFFENSE * DEFENSE * both
    return found**0.5


def shown(row: Mapping[str, Any]) -> dict[str, Any]:
    """``row`` with its ratings as the site shows them. It needs both sides, and all three ranges
    if it has ``net_sd``."""
    out = dict(row)
    for side, size in SIDES.items():
        if row.get(side) is not None:
            out[side] = row[side] * size
    if row.get("net") is not None:
        out["net"] = net(row["offense"], row["defense"])
    if row.get("net_sd") is not None:
        out["net_sd"] = spread(row["offense_sd"], row["defense_sd"], row["net_sd"])
    return out


def roster(held: Mapping[str, Any]) -> dict[str, Any]:
    """The night's trade file in shown points. ``scales`` lets ``model`` undo it for trades.

    The file has one range per player and no sides for it, so ranges take ``EVEN``.
    """
    picks = held["picks"]
    if "points" in picks:
        points = {y: [v * EVEN for v in row] for y, row in picks["points"].items()}
        picks = {**picks, "points": points}
    return {
        **held,
        "scales": PAIR,
        "spare": held["spare"] * EVEN,
        "picks": picks,
        "players": [
            {
                **p,
                "offense": [v * OFFENSE for v in p["offense"]],
                "defense": [v * DEFENSE for v in p["defense"]],
                "net": [net(o, d) for o, d in zip(p["offense"], p["defense"], strict=True)],
                "sd": [v * EVEN for v in p["sd"]],
            }
            for p in held["players"]
        ],
    }


def model(held: Mapping[str, Any]) -> Mapping[str, Any]:
    """The trade file back in the model's own points, in which trades were tested (#801).

    A file without ``scales`` is already in one set of points, and stays as it is.
    """
    if "scales" not in held:
        return held
    offense, defense = held["scales"]
    even = (offense + defense) / 2
    players = []
    for p in held["players"]:
        o, d = [v / offense for v in p["offense"]], [v / defense for v in p["defense"]]
        both = [a + b for a, b in zip(o, d, strict=True)]
        players.append(
            {**p, "offense": o, "defense": d, "net": both, "sd": [v / even for v in p["sd"]]}
        )
    rest = {k: v for k, v in held.items() if k != "scales"}
    return {**rest, "spare": held["spare"] / even, "players": players}
