"""The season page: win totals, playoff chances, lottery and award races (#801)."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from typing import Any

from bil.site.source import Edition, SourceError

CLOSE = 0.02  # the numbers are rounded to four places


def check(rows: list[dict[str, Any]], awards: Mapping[str, list[dict[str, Any]]]) -> None:
    """Every place, round and pick must add up over the league."""

    def total(values: Iterable[float], want: float, what: str) -> None:
        if abs(sum(values) - want) > CLOSE:
            raise SourceError(f"the season page's {what} do not add up")

    if len({r["team_id"] for r in rows}) != 30 or len(rows) != 30:
        raise SourceError("the season page does not have 30 teams")
    for r in rows:
        total(r["seeds"], 1, "places")
        total(r["win_spread"]["chances"], 1, "win totals")
        if sorted(r["reached"], reverse=True) != r["reached"]:
            raise SourceError("a later round is likelier than an earlier one")
    for i, n in enumerate((16, 8, 4, 2, 1)):
        total((r["reached"][i] for r in rows), n, "playoff rounds")
    for i in range(16):
        total((r["picks"][i] for r in rows), 1, "lottery picks")
    if any(sum(p["chance"] for p in race) > 1 + CLOSE for race in awards.values()):
        raise SourceError("an award's chances add up to more than one")


def page(
    e: Edition, listed: Iterable[Mapping[str, Any]], teams: Mapping[int, Mapping[str, str]],
    results: Mapping[int, Mapping[str, Any]],
) -> dict[str, Any]:  # fmt: skip
    held = json.loads(e.file("playout", "playout.json").read_text())
    if held["day"] != e.day.isoformat():
        raise SourceError("the season was played out for another day")
    check(held["teams"], held["awards"])
    names = {p["id"]: p for p in listed}
    rows = []
    for r in held["teams"]:
        known = results.get(r["team_id"], {"wins": 0, "losses": 0})
        if (r["won"], r["lost"]) != (known["wins"], known["losses"]):
            raise SourceError("the season page and the standings disagree")
        t = teams[r["team_id"]]
        rows.append({"id": t["abbreviation"], "name": t["name"],
                     **{k: v for k, v in r.items() if k != "team_id"}})  # fmt: skip
    return {
        "draws": held["draws"], "games_left": held["games_left"],
        "teams": sorted(rows, key=lambda r: -r["wins"]["mean"]),
        "awards": {
            a: [{"id": p["player_id"], "name": names[p["player_id"]]["name"],
                 "team": names[p["player_id"]]["team"],
                 **{k: p[k] for k in ("chance", "games", "eligible")}}
                for p in race if p["player_id"] in names]
            for a, race in held["awards"].items()
        },
    }  # fmt: skip
