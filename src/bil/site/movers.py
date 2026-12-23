"""What changed and what stands out tonight (#894).

Sorts numbers that the edition already has: no fit, no language model, no chance. The same edition
always gives the same lists. **Original** choices, **Experimental** numbers. ``luck`` is #794's
hindsight and stays in its own part; everything else comes from ratings and forecasts made before
the day's games. Standard library only, for ``web/invented.py``.
"""

from __future__ import annotations

from collections.abc import Container, Iterable, Mapping, Sequence
from datetime import date, timedelta
from statistics import median
from typing import Any

from bil.site import scenario

Made = dict[str, Any]
WINDOWS = (14, 30)  # days
SHOWN = 5
SWINGS = 10
WIDE = 1.25  # a rating this many times less certain than the middle one is left out
UNDECIDED = ("probable", "questionable", "doubtful")


def _ends(rows: Iterable[Made], key: str, most: int = SHOWN) -> tuple[list[Made], list[Made]]:
    """The highest above zero and the lowest below it. Equal values go by id."""
    found = [r for r in rows if r[key] is not None]
    up = sorted((r for r in found if r[key] > 0), key=lambda r: (-r[key], r["id"]))
    down = sorted((r for r in found if r[key] < 0), key=lambda r: (r[key], r["id"]))
    return up[:most], down[:most]


def _typical(sds: Sequence[float]) -> float | None:
    """Half of the middle player's 95% range."""
    return round(1.96 * median(sds), 1) if sds else None


def settled(listed: Sequence[Made], regular: int) -> list[Made]:
    """Players with a regular's minutes and a rating about as certain as other regulars'."""
    enough = [p for p in listed if p["minutes"] >= regular]
    limit = WIDE * median(p["net_sd"] for p in enough) if enough else 0.0
    return [p for p in enough if p["net_sd"] <= limit]


def swings(
    games: Mapping[str, Mapping[str, Any]], rated: Container[int]
) -> tuple[list[Made], list[Made]]:
    """How much each game's forecast depends on one player: with them available less without them."""
    found = []
    for i, g in games.items():
        held = g["whatif"]
        for side, sign in (("home", 1), ("away", -1)):
            for p in held["game"][side]["players"]:
                try:
                    with_, without = (
                        scenario.forecast(held["game"], held["margin_errors"], {p["id"]: {"status": s}})
                        for s in ("available", "out")
                    )  # fmt: skip
                except scenario.Impossible:  # too few players without them
                    continue
                found.append({
                    "id": p["id"], "name": p["name"], "team": g[side], "status": p["status"],
                    "profile": p["id"] in rated, "reported": g["report"][f"{side}_in"],
                    "game": i, "home": g["home"], "away": g["away"], "made": g["made"],
                    "margin": round(sign * (with_["margin"] - without["margin"]), 1),
                    "chance": round(
                        sign * (with_["home_win_probability"] - without["home_win_probability"]), 3
                    ),
                })  # fmt: skip
    found.sort(key=lambda r: (-abs(r["margin"]), -abs(r["chance"]), r["id"]))
    open_ = [r for r in found if r["status"] in UNDECIDED and abs(r["margin"]) >= 0.1]
    return found[:SWINGS], open_[:SHOWN]


def page(
    listed: Sequence[Made], people: Mapping[int, Made], games: Mapping[str, Mapping[str, Any]],
    today: str,
) -> Made:  # fmt: skip
    regular = max((d["regular_minutes"] for d in people.values()), default=0)
    pool = settled(listed, regular)

    def about(p: Made, **more: Any) -> Made:
        return {k: p[k] for k in ("id", "name", "team", "minutes", "net", "net_sd")} | more

    moves = {}
    for days in WINDOWS:
        then = (date.fromisoformat(today) - timedelta(days=days)).isoformat()
        rows = []
        for p in pool:
            before = next((h["net"] for h in people[p["id"]]["history"] if h["day"] == then), None)
            if before is not None:
                rows.append(about(p, before=before, change=round(p["net"] - before, 2)))
        up, down = _ends(rows, "change")
        moves[str(days)] = {"since": then, "players": len(rows), "up": up, "down": down}

    gaps = [
        about(p, on_court=people[p["id"]]["on_court"], box=round(p["net"] - people[p["id"]]["on_court"], 2))
        for p in pool
    ]  # fmt: skip
    above, below = _ends(gaps, "on_court")

    past = []
    for p in pool:
        h = people[p["id"]]["happened"]
        if h and "luck" in h:
            past.append({
                **{k: p[k] for k in ("id", "name", "team", "minutes")},
                "raw": h["raw"]["net"], "luck": h["luck"]["net"], "adjusted": h["adjusted"]["net"],
                "sd": h["sd"],
            })  # fmt: skip
    lucky, unlucky = _ends(past, "luck")
    most, undecided = swings(games, people)
    return {
        "day": today, "regular": regular, "wide": WIDE, "players": len(pool), "moves": moves,
        "typical": _typical([p["net_sd"] for p in pool]),
        "box": {"above": above, "below": below},
        "swings": {"games": len(games), "most": most, "undecided": undecided},
        "hindsight": {"lucky": lucky, "unlucky": unlucky, "typical": _typical([r["sd"] for r in past])},
    }  # fmt: skip
