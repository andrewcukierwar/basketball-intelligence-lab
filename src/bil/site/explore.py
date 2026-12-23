"""Flat tables for the explore page: one row per thing, with every column explained (#890).

They hold the numbers of the player and team pages again and nothing new. The browser loads them,
draws them and runs SQL on them; the server only hands out the files. Standard library only, for ``web/invented.py``. No betting line and no salary
is in them.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

Made = dict[str, Any]
Columns = tuple[tuple[str, str, str], ...]  # name, type (text, number or date), meaning


@dataclass(frozen=True)
class Table:
    name: str
    about: str
    columns: Columns
    hindsight: bool = False


WHO: Columns = (
    ("player_id", "number", "The league's id for the player; joins the player tables"),
    ("name", "text", "Player"),
    ("team", "text", "Team abbreviation now; empty for a player on no single roster"),
)
PLAYERS = Table(
    "players", "One row per rated player, before today's games",
    (
        *WHO,
        ("position", "text", "Listed position, such as G or F-C"),
        ("position_group", "text", "First listed position: G, F or C"),
        ("type", "text", "Style type, such as Lead creator; empty under 100 minutes"),
        ("age", "number", "Age in years"),
        ("height", "number", "Height in inches"),
        ("games", "number", "Games played this regular season"),
        ("minutes", "number", "Minutes played this regular season"),
        ("offense", "number", "JALEN offense, points per 100 possessions"),
        ("defense", "number", "JALEN defense, points per 100 possessions; higher is better"),
        ("impact", "number", "JALEN rating: offense plus defense"),
        ("impact_sd", "number", "Standard deviation of impact; the 95% range is 1.96 times this"),
        ("box_prior", "number", "Part of impact that comes from the box score"),
        ("on_court", "number", "Part of impact from results with the player on court, beyond the box score"),
        ("preseason", "number", "Impact before opening night, or before the first game of a later starter"),
        ("change", "number", "Impact minus preseason"),
        ("change_14", "number", "Impact minus impact 14 days ago, or on the next game day"),
        ("change_30", "number", "Impact minus impact 30 days ago, or on the next game day"),
        ("war", "number", "Projected wins above replacement over a full 82 games"),
        ("minutes_ahead", "number", "Expected minutes in a game the player plays"),
        ("share_ahead", "number", "Expected share of games played, 0 to 1"),
    ),
)  # fmt: skip
HISTORY = Table(
    "history", "One row per rated player and day: the rating before that day's games",
    (
        *WHO,
        ("day", "date", "Date"),
        ("offense", "number", "JALEN offense that morning"),
        ("defense", "number", "JALEN defense that morning"),
        ("impact", "number", "JALEN rating that morning"),
        ("impact_sd", "number", "Its standard deviation"),
    ),
)  # fmt: skip
PLAY_TYPES = Table(
    "play_types", "One row per player, side and play type, LAST season (no current data exists)",
    (
        *WHO,
        ("side", "text", "offense or defense"),
        ("play_type", "text", "Such as Isolation or Spot-up"),
        ("share", "number", "Share of the player's possessions on that side, 0 to 1"),
        ("possessions", "number", "Possessions"),
        ("points", "number", "Points per possession"),
        ("percentile", "number", "0 to 100; higher is better on both sides"),
    ),
)  # fmt: skip
MATCHUPS = Table(
    "matchups", "One row per defender and one of the opponents this player guarded most this season",
    (
        *WHO,
        ("opponent", "text", "Player guarded"),
        ("opponent_id", "number", "That player's id"),
        ("possessions", "number", "Possessions guarded"),
        ("points", "number", "Points the opponent scored in them"),
    ),
)  # fmt: skip
HINDSIGHT = Table(
    "hindsight", "One row per player: what happened in finished games. Not a rating and not a forecast",
    (
        *WHO,
        ("possessions", "number", "Possessions with usable play-by-play"),
        ("raw_impact", "number", "Effect on results, points per 100 possessions"),
        ("luck", "number", "Part of raw_impact from luck, mostly how others shot threes and free throws"),
        ("skill_impact", "number", "raw_impact without the luck"),
        ("impact_sd", "number", "Standard deviation of raw_impact; large for most players"),
        ("war_so_far", "number", "raw_impact as wins above replacement in the games played"),
        ("credit_games", "number", "Games in the play-by-play credit"),
        ("credit_points", "number", "Points credited for plays, above average"),
        ("credit_wins", "number", "Wins credited for plays (win probability added)"),
    ),
    hindsight=True,
)  # fmt: skip
TEAMS = Table(
    "teams", "One row per team",
    (
        ("team", "text", "Abbreviation; joins the player tables"),
        ("name", "text", "Team"),
        ("wins", "number", "Wins"),
        ("losses", "number", "Losses"),
        ("margin", "number", "Average point margin"),
        ("strength", "number", "Ratings by minutes in the last 10 games, against the average team"),
    ),
)  # fmt: skip


def slug(label: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", label.lower().replace("%", "pct")).strip("_")


def _skills(people: Mapping[int, Made]) -> tuple[Table, list[str]]:
    """Its columns are the profile's skills, whatever those are."""
    names = [r["name"] for r in max((p["skills"] for p in people.values()), key=len, default=[])]
    columns = [
        c for n in names for c in (
            (slug(n), "number", f"{n}, this season"),
            (f"{slug(n)}_rank", "number", f"Percentile of {n} among regular players; 100 is best"),
        )
    ]  # fmt: skip
    minutes = ("minutes", "number", "Minutes played this regular season")
    about = (
        "One row per player with minutes this season: raw rates and percentiles. Filter on minutes"
    )
    return Table("skills", about, (*WHO, minutes, *columns)), names


def day_ago(people: Mapping[int, Made], today: str, days: int) -> str:
    """The day whose ratings stand for "so many days ago".

    A day without games has no ratings of its own. The next game day's stand in: they too are from
    before that day's games, and no game that the model uses was played in between. A day before the season's first
    ratings is given back as it is, and matches none.
    """
    then = (date.fromisoformat(today) - timedelta(days=days)).isoformat()
    known = {h["day"] for d in people.values() for h in d["history"]}
    if not known or then < min(known):
        return then
    return min((d for d in known if d >= then), default=then)


def rating_on(history: Sequence[Made], day: str) -> float | None:
    """The rating before that day's games. A player without one, such as a rookie, has no change."""
    return next((h["net"] for h in history if h["day"] == day), None)


def _inches(height: str | None) -> int | None:
    feet, _, rest = (height or "").partition("-")
    return 12 * int(feet) + int(rest) if feet.isdigit() and rest.isdigit() else None


def _less(a: float, b: float | None) -> float | None:
    return None if b is None else round(a - b, 2)


def tables(
    listed: Sequence[Made], people: Mapping[int, Made], teams: Sequence[Made], today: str
) -> dict[str, tuple[Table, list[list[Any]]]]:
    """Every table with its rows, in the order of its columns."""
    name = {p["id"]: p["name"] for p in listed}
    skills, labels = _skills(people)
    made: dict[str, tuple[Table, list[list[Any]]]] = {
        t.name: (t, []) for t in (PLAYERS, skills, HISTORY, PLAY_TYPES, MATCHUPS, HINDSIGHT, TEAMS)
    }

    def add(table: str, *row: Any) -> None:
        made[table][1].append(list(row))

    fortnight, month = (day_ago(people, today, days) for days in (14, 30))
    for p in listed:
        d = people[p["id"]]
        who = (p["id"], p["name"], p["team"])
        ahead = d["war"] or {}
        add("players", *who, p["position"], (p["position"] or "")[:1] or None, p["type"],
            None if d["age"] is None else round(d["age"], 1), _inches(d["height"]),
            p["games"], p["minutes"], p["offense"], p["defense"], p["net"], p["net_sd"],
            round(p["net"] - d["on_court"], 2), d["on_court"], p["projection"],
            _less(p["net"], p["projection"]), _less(p["net"], rating_on(d["history"], fortnight)),
            _less(p["net"], rating_on(d["history"], month)), p["war"], ahead.get("minutes"),
            ahead.get("share"))  # fmt: skip
        for h in d["history"]:
            add("history", *who, h["day"], h["offense"], h["defense"], h["net"], h["net_sd"])
        if d["skills"]:
            got = {r["name"]: r for r in d["skills"]}
            add("skills", *who, p["minutes"], *(got[n][k] if n in got else None for n in labels
                                  for k in ("value", "percentile")))  # fmt: skip
        for side, plays in (d["play_types"] or {}).items():
            for r in plays:
                add("play_types", *who, side,
                    *(r[k] for k in ("name", "share", "possessions", "points", "percentile")))  # fmt: skip
        for r in (d["matchups"] or {}).get("most", []):
            add("matchups", *who, name.get(r["id"]), r["id"], r["possessions"], r["points"])
        if h := d["happened"]:
            credit = h.get("credit") or {}
            rated = (h["possessions"], h["raw"]["net"], h["luck"]["net"], h["adjusted"]["net"], h["sd"],
                     h["war"]["raw"]) if "raw" in h else (None,) * 6  # fmt: skip
            add("hindsight", *who, *rated, *(credit.get(k) for k in ("games", "points", "wpa")))
    for t in teams:
        add(
            "teams",
            *(t[k] for k in ("abbreviation", "name", "wins", "losses", "margin", "strength")),
        )
    return made


def pages(
    listed: Sequence[Made], people: Mapping[int, Made], teams: Sequence[Made], today: str
) -> dict[str, Any]:
    """``explore`` describes the tables; ``explore/<name>`` holds the values, column by column."""
    made = tables(listed, people, teams, today)
    out: dict[str, Any] = {"explore": {"tables": [
        {"name": t.name, "about": t.about, "hindsight": t.hindsight, "rows": len(rows),
         "columns": [{"name": n, "type": kind, "about": about} for n, kind, about in t.columns],
         "sample": rows[:3]}
        for t, rows in made.values()
    ]}}  # fmt: skip
    for t, rows in made.values():
        out[f"explore/{t.name}"] = {
            "columns": [c[0] for c in t.columns],
            "values": [list(v) for v in zip(*rows, strict=True)]
            if rows
            else [[] for _ in t.columns],
        }
    return out
