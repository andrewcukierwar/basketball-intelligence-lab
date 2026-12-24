"""BILL for AI assistants: the site's lookups and what-if tools over the Model Context Protocol (#891).

    BILL_LIVE=/path/to/live-output .venv/bin/python mcp_server.py          # started by the assistant
    BILL_LIVE=/path/to/live-output .venv/bin/python mcp_server.py --http   # http://127.0.0.1:8875/mcp

Every tool calls the function behind a web page in ``api.py``, so it gives the same numbers and
refuses the same questions. Nothing here writes, fits or reaches the network. Each answer names its
edition. Hindsight sits under ``hindsight`` and nowhere else.
"""

import argparse
import os
import unicodedata
from collections.abc import Callable
from typing import Annotated, Any, Literal

import api
from fastapi import HTTPException
from loader import NoData, newest, page
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field

HINDSIGHT = "What happened in finished games. Not a rating and not a forecast: never use it as one."
PRIVATE = "For private use only: the salary file has no license. Do not publish it or pass it on."
WITHHELD = "Payrolls are not shared with assistants unless BILL_SHARE_PAYROLLS=1 is set."
NAMED = ("id", "day", "as_of", "model", "version", "label", "synthetic")
#: What every edition states; a made-up one has no export to name
PROVEN = ("manifest_sha256", *NAMED)
READ_ONLY = ToolAnnotations(read_only_hint=True, open_world_hint=False)

server = MCPServer(
    "BILL",
    title="BILL: NBA ratings and forecasts",
    instructions=(
        "Read-only NBA numbers from the experimental JALEN model. Ratings are points per 100 "
        "possessions; 0 is the average rated player. Find ids with search_players and list_games. "
        "Always mention the edition's day and the uncertainty (net_sd, ranges). Anything under "
        "`hindsight` says what happened and must not be presented as a forecast. If `synthetic` "
        "is true, every number is invented."
    ),
)

Player = Annotated[int, Field(description="The player's id, from search_players")]
Game = Annotated[str, Field(description="One of today's games: ten digits, from list_games")]


def answer(made: Callable[[str | None], dict[str, Any]]) -> dict[str, Any]:
    """``made`` with one edition for all it reads, and that edition's name on the answer."""
    try:
        edition = newest()  # a newer one may appear while a question is being answered
        about: Any = page("edition", edition)
        if not all(about.get(k) is not None for k in PROVEN[about.get("synthetic") is True :]):
            raise NoData("Site data does not say where it came from: rebuild it")
        found = {"edition": {k: about[k] for k in NAMED}, **made(edition)}
        if page("edition", edition) != about:
            raise NoData("The edition was replaced while this was being answered: ask again")
        return found
    except HTTPException as error:
        raise ToolError(str(error.detail)) from error
    except NoData as error:
        raise ToolError(str(error)) from error


def _plain(text: str) -> str:
    """Without accents or case, so that Jokic finds Jokić."""
    split = unicodedata.normalize("NFKD", text.casefold())
    return "".join(c for c in split if not unicodedata.combining(c))


def _listed(edition: str | None) -> list[dict[str, Any]]:
    found: Any = api.players(edition)
    keep = ("id", "name", "team", "position", "type", "games", "minutes", "offense", "defense",
            "net", "net_sd", "war", "projection")  # fmt: skip
    return [{k: p[k] for k in keep} for p in found["players"]]


def _profile(player: int, edition: str | None) -> dict[str, Any]:
    row = next((p for p in _listed(edition) if p["id"] == player), None)
    held: Any = api.player(player, edition)
    if row is None:
        raise ToolError("No rating for this player")
    history = held["history"]
    return {
        "player": row,
        "forward_looking": {
            "projected_war": held["war"],
            "four_factors": held["factors"],
            "parts_of_the_rating": held["parts"],
            "rating_by_week": history[-1::-7][::-1],
        },
        "this_season_rates": held["skills"],
        "style_types": held["types"],
        "similar_past_seasons": held["similar"],
        "last_season_play_types": held["play_types"],
        "hindsight": held["happened"] and {
            "warning": HINDSIGHT,
            **{k: v if k != "credit" else {n: x for n, x in v.items() if n != "log"}
               for k, v in held["happened"].items()},
        },
    }  # fmt: skip


@server.tool(annotations=READ_ONLY)
def search_players(
    query: Annotated[str, Field(description="Part of a name, a team such as NYK, or a style type")],
    limit: Annotated[int, Field(ge=1, le=50)] = 10,
) -> dict[str, Any]:
    """Find rated players and their ids, best rating first. An empty query lists the best."""

    def made(edition: str | None) -> dict[str, Any]:
        wanted = _plain(query).split()
        found = [
            p for p in _listed(edition)
            if all(w in _plain(f"{p['name']} {p['team']} {p['type']}") for w in wanted)
        ]  # fmt: skip
        found.sort(key=lambda p: -p["net"])
        return {"found": len(found), "players": found[:limit]}

    return answer(made)


@server.tool(annotations=READ_ONLY)
def get_player_profile(player: Player) -> dict[str, Any]:
    """A player's rating, what it is made of, projected wins above replacement, this season's
    rates with percentiles, style, similar past seasons and, apart from those, hindsight."""
    return answer(lambda edition: _profile(player, edition))


@server.tool(annotations=READ_ONLY)
def compare_players(
    players: Annotated[list[int], Field(min_length=2, max_length=5, description="Player ids")],
) -> dict[str, Any]:
    """Ratings, their parts, projected WAR and rates of 2 to 5 players side by side. A rating gap
    smaller than about twice the combined net_sd is not a clear difference. No hindsight."""

    def made(edition: str | None) -> dict[str, Any]:
        keep = ("player", "forward_looking", "this_season_rates", "style_types")
        out = []
        for who in dict.fromkeys(players):
            held = _profile(who, edition)
            held["forward_looking"].pop("rating_by_week")
            out.append({k: held[k] for k in keep})
        return {"players": out}

    return answer(made)


@server.tool(annotations=READ_ONLY)
def list_games() -> dict[str, Any]:
    """The edition's games with ids, tip-off times and forecasts."""
    return answer(lambda edition: dict(_dict(api.games(edition))))


def _dict(found: object) -> dict[str, Any]:
    assert isinstance(found, dict)
    return found


class Change(BaseModel):
    player: Player
    status: Annotated[
        Literal["available", "probable", "questionable", "doubtful", "out"] | None,
        Field(description="A new injury status"),
    ] = None
    most_minutes: Annotated[float | None, Field(ge=0, le=48, description="A minutes limit")] = None


@server.tool(annotations=READ_ONLY)
def run_what_if(
    game: Game,
    changes: Annotated[
        list[Change], Field(max_length=40, description="Changes; empty lists the players")
    ],
) -> dict[str, Any]:
    """Redo a game's forecast after changes to injuries or minutes. Without changes it returns the
    players whom you can change. `before` is the real forecast; `after` is hypothetical. Ranges
    keep their width, and minutes limits were never tested on past games."""

    def made(edition: str | None) -> dict[str, Any]:
        held = _dict(api.game(game, edition))
        if not changes:
            return {"players": held["squads"]}
        status = [f"{c.player}:{c.status}" for c in changes if c.status]
        cap = [f"{c.player}:{c.most_minutes}" for c in changes if c.most_minutes is not None]
        return _dict(api.what_if(game, edition, status, cap))

    return answer(made)


class Move(BaseModel):
    player: Player
    team: Annotated[
        str, Field(pattern="^([A-Z]{3}|)$", description="New team, or empty to release")
    ]


@server.tool(annotations=READ_ONLY)
def simulate_trade(
    moves: Annotated[
        list[Move],
        Field(min_length=1, max_length=api.roster.MOST_MOVES, description="Who goes where"),
    ],
) -> dict[str, Any]:
    """What a trade does to each team's wins now and in the next five seasons, with 80% ranges, and
    to payrolls if this computer's owner shares them. Every move of the trade must be listed. Past trades moved
    only about three quarters of what ratings say, and less lately; the numbers allow for the first."""

    def made(edition: str | None) -> dict[str, Any]:
        found = _dict(api.trade([f"{m.player}:{m.team}" for m in moves], [], edition))
        if not found["payrolls"]:
            return found
        if os.environ.get("BILL_SHARE_PAYROLLS") != "1":
            return found | {"payrolls": [], "salaries": WITHHELD}
        return found | {"salaries": f"{found['salaries']}. {PRIVATE}"}

    return answer(made)


class Leg(BaseModel):
    stat: Annotated[
        Literal[
            "pts",
            "reb",
            "ast",
            "fg3m",
            "stl",
            "blk",
            "tov",
            "pf",
            "pra",
            "pr",
            "pa",
            "stocks",
            "fantasy",
            "total",
        ],
        Field(
            description="pra is points + rebounds + assists, stocks steals + blocks, fantasy "
            "DraftKings points, and total the points of both teams"
        ),
    ]
    player: Annotated[int | None, Field(description="Player id; none for total")] = None
    side: Literal["over", "under"] = "over"
    at: Annotated[float, Field(ge=0, lt=1000, description="over 25 means 25 or more")]


@server.tool(annotations=READ_ONLY)
def query_prop_chances(
    game: Game,
    legs: Annotated[
        list[Leg], Field(max_length=api.props.MOST_LEGS, description="One line for each player")
    ],
) -> dict[str, Any]:
    """The chance of each stat line and of all together, from simulated games, if the players play.
    `draws` is the number of those games in which the least likely of them plays. Without legs it returns the players and their ranges. Model estimates, not betting
    advice; it knows no prices."""

    def made(edition: str | None) -> dict[str, Any]:
        if not legs:
            return _dict(api.prop_list(game, edition))
        asked = [
            f"{'' if x.player is None else f'{x.player}:'}{x.stat}:{x.side}:{x.at:g}" for x in legs
        ]
        return _dict(api.chance(game, asked, edition))

    return answer(made)


@server.tool(annotations=READ_ONLY)
def get_track_record() -> dict[str, Any]:
    """How good the forecasts were: errors against simple rivals and closing lines, for the
    season and its last 7 and 30 days (`windows`), calibration, and how many forecasts were saved and signed before tip-off instead of replayed later."""

    def made(edition: str | None) -> dict[str, Any]:
        found = _dict(api.record(edition))
        about: Any = page("edition", edition)
        signed = {k: about[k] for k in ("signed", "manifest_sha256", "receipt_sha256")}
        return {k: v for k, v in found.items() if k not in ("log", "running")} | {"receipt": signed}

    return answer(made)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--http", action="store_true", help="serve on this machine only")
    parser.add_argument("--port", type=int, default=8875)
    given = parser.parse_args()
    if given.http:
        server.run("streamable-http", host="127.0.0.1", port=given.port)
    else:
        server.run("stdio")


if __name__ == "__main__":
    main()
