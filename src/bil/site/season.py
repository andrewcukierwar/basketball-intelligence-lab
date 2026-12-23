"""The season page: win totals, playoff chances, lottery and award races (#801)."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from typing import Any

from bil.site.source import Edition, SourceError


def page(
    e: Edition, listed: Iterable[Mapping[str, Any]], teams: Mapping[int, Mapping[str, str]],
    results: Mapping[int, Mapping[str, Any]],
) -> dict[str, Any]:  # fmt: skip
    held = json.loads(e.file("playout", "playout.json").read_text())
    if held["day"] != e.day.isoformat():
        raise SourceError("the season was played out for another day")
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
