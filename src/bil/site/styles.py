"""A map of how players play, with every season since 2001-02 on it (#892).

The two directions are the first two principal components of the eleven style numbers in the
library of past seasons. The same library always gives the same map. Everything the page compares
comes from these numbers; ``web/styles.js`` does the comparing with the distance of
``bil.site.profiles.comparisons``. **Original** method, **Experimental** result.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np

from bil.site import library as lib
from bil.site import profiles

#: Key, name, unit, and what the raw rate is multiplied by for the page
NUMBERS: tuple[tuple[str, str, str, float], ...] = (
    ("usage", "Usage", "%", 100), ("threes", "Threes, share of shots", "%", 100),
    ("free_throws", "Free throw tries per 100 shots", "", 100), ("assists", "Assist rate", "%", 100),
    ("turnovers", "Turnovers per 75", "", 1), ("offensive_rebounds", "Offensive rebound rate", "%", 100),
    ("defensive_rebounds", "Defensive rebound rate", "%", 100), ("steals", "Steals per 75", "", 1),
    ("blocks", "Blocks per 75", "", 1), ("fouls", "Fouls per 75", "", 1), ("height", "Height", "in", 1),
)  # fmt: skip
#: Three groups of player types, because more colors cannot be told apart on a map
FAMILIES = {
    "Guards and creators": ("Lead creator", "Table-setting guard", "Off-ball guard"),
    "Wings and forwards": (
        "Scoring wing", "Disruptive wing", "Three-point specialist", "Stretch forward",
    ),
    "Bigs": ("Offensive big", "Inside big", "Rim-running center"),
}  # fmt: skip


def axes(z: lib.FloatArray) -> tuple[lib.FloatArray, lib.FloatArray, lib.FloatArray]:
    """The average style, the map's two directions, and each one's share of the differences.

    A component's sign is arbitrary, so taller players go right and busier ones go up.
    """
    middle = np.asarray(z.mean(0))
    _, size, found = np.linalg.svd(z - middle, full_matrices=False)
    two = found[:2].copy()
    for row, name in zip(two, ("height", "usage"), strict=True):
        if row[lib.STYLE.index(name)] < 0:
            row *= -1
    return middle, two, np.asarray(size[:2] ** 2 / max(float((size**2).sum()), 1e-12))


def page(
    library: profiles.Library, at: Mapping[int, int], z: lib.FloatArray,
    listed: Sequence[Mapping[str, Any]], people: Mapping[int, Mapping[str, Any]],
    teams: Mapping[int, str],
) -> dict[str, Any]:  # fmt: skip
    """Every past season and this one, column by column; style numbers are in hundredths."""
    past = library.seasons
    before = np.column_stack([past[f"z_{k}"] for k in lib.STYLE])
    now = [p for p in listed if p["id"] in at]
    every = np.vstack([before, *(z[at[p["id"]]][None] for p in now)])
    middle, two, share = axes(before)

    saved = json.loads(lib.TYPES.read_text())["types"]
    names = [t["name"] for t in saved]
    family = {name: group for group, held in FAMILIES.items() for name in held}
    spots = (every - middle) @ two.T
    centre = (np.array([t["centre"] for t in saved]) - middle) @ two.T

    last = past["season"] == library.last
    raw = lib.style({k: past[k][last] for k in lib.SUMS}, past["height"][last])

    def known(values: Any, digits: int) -> list[float | None]:
        return [None if np.isnan(v) else round(float(v), digits) for v in values]

    return {
        "season": library.last + 1,
        "style": [
            {"key": key, "name": name, "unit": unit, "mean": round(float(m * scale), 3),
             "sd": round(float(s * scale), 3)}
            for (key, name, unit, scale), m, s in zip(NUMBERS, raw.mean(0), raw.std(0), strict=True)
        ],
        "middle": [round(float(v), 4) for v in middle],
        "axes": [
            {"share": round(float(s), 3), "weights": [round(float(w), 4) for w in row]}
            for row, s in zip(two, share, strict=True)
        ],
        "types": [
            {"name": t["name"], "about": t["about"], "family": family[t["name"]],
             "x": round(float(x), 2), "y": round(float(y), 2)}
            for t, (x, y) in zip(saved, centre, strict=True)
        ],
        "families": list(FAMILIES),
        "names": {str(i): str(n) for i, n in zip(past["player_id"].tolist(), past["name"], strict=True)}
        | {str(p["id"]): p["name"] for p in now},
        "rows": {
            "id": past["player_id"].tolist() + [p["id"] for p in now],
            "season": past["season"].tolist() + [library.last + 1] * len(now),
            "team": [teams.get(t) for t in past["team_id"].tolist()] + [p["team"] for p in now],
            "age": known(past["age"], 1) + [people[p["id"]]["age"] for p in now],
            "minutes": np.rint(past["minutes"]).astype(int).tolist() + [p["minutes"] for p in now],
            "net": known(past["net"], 2) + [p["net"] for p in now],
            "type": [names.index(t[0]["name"]) for t in lib.player_types(every)],
            "x": known(spots[:, 0], 3), "y": known(spots[:, 1], 3),
            "z": np.rint(100 * every).astype(int).T.tolist(),
        },
    }  # fmt: skip
