"""BILL's read-only API. Every answer is a file made by ``python -m bil.site.build``."""

import re
import sys
from pathlib import Path
from typing import Annotated, Any

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from loader import NoData, draws, newest, page

# The what-if arithmetic is one stdlib-only file, shared with the model's own checks.
sys.path.append(str(Path(__file__).parents[1] / "src"))
from bil.site import props, scenario  # noqa: E402

app = FastAPI(title="BILL")


@app.exception_handler(NoData)
def no_data(_: Request, error: NoData) -> JSONResponse:
    return JSONResponse({"detail": str(error)}, 503)


@app.get("/api/edition")
def edition() -> object:
    return page("edition")


@app.get("/api/players")
def players(edition: str | None = None) -> object:
    return page("players", edition)


@app.get("/api/players/{player_id}")
def player(player_id: int, edition: str | None = None) -> object:
    try:
        return page(f"players/{player_id}", edition)
    except KeyError as error:
        raise HTTPException(404, "No rating for this player") from error


@app.get("/api/games")
def games(edition: str | None = None) -> object:
    return page("games", edition)


@app.get("/api/games/{game}")
def game(game: str, edition: str | None = None) -> object:
    found = _game(game, edition)
    return {k: v for k, v in found.items() if k != "whatif"} | {
        "squads": {s: _squad(found["whatif"]["game"][s]) for s in ("home", "away")}
    }


def _game(game: str, edition: str | None) -> dict[str, Any]:
    if not re.fullmatch(r"\d{10}", game):
        raise HTTPException(404, "No such game today")
    try:
        found = page(f"games/{game}", edition)
    except KeyError as error:
        raise HTTPException(404, "No such game today") from error
    assert isinstance(found, dict)
    return found


def _squad(team: dict[str, Any]) -> list[dict[str, Any]]:
    keep = ("id", "name", "status", "offense", "defense")
    return [{k: p[k] for k in keep} for p in team["players"]]


@app.get("/api/games/{game}/whatif")
def what_if(
    game: str,
    edition: str | None = None,
    status: Annotated[list[str] | None, Query(max_length=40)] = None,
    cap: Annotated[list[str] | None, Query(max_length=40)] = None,
) -> object:
    """The forecast before and after changes such as ``status=2544:out&cap=203999:24``."""
    held = _game(game, edition)["whatif"]
    changes: dict[int, dict[str, Any]] = {}
    try:
        for name, given in (("status", status), ("cap", cap)):
            for one in given or []:
                player, _, value = one.partition(":")
                if not value:
                    raise ValueError(f"{name}={one} has no value")
                changes.setdefault(int(player), {})[name] = (
                    value if name == "status" else float(value)
                )
        errors = held["margin_errors"]
        return {
            "before": scenario.forecast(held["game"], errors),
            "after": scenario.forecast(held["game"], errors, changes),
        }
    except (scenario.Impossible, ValueError) as error:
        raise HTTPException(422, str(error)) from error


@app.get("/api/props/{game}")
def prop_list(game: str, edition: str | None = None) -> object:
    return {k: v for k, v in _props(game, edition).items() if k != "order"}


def _props(game: str, edition: str | None) -> dict[str, Any]:
    if not re.fullmatch(r"\d{10}", game):
        raise HTTPException(404, "No such game today")
    try:
        found = page(f"props/{game}", edition)
    except KeyError as error:
        raise HTTPException(404, "No such game today") from error
    assert isinstance(found, dict)
    return found


def _draws(game: str, edition: str | None, players: list[int]) -> props.Draws:
    edition = edition or newest()  # the list and the draws must be from one edition
    held = _props(game, edition)
    shown = {p["id"] for p in held["players"]}
    if not shown.issuperset(players):
        raise props.Unanswerable("chances are only given for players with 12 or more minutes")
    return props.Draws(draws(game, edition), held["order"], held["draws"])


LEG = re.compile(
    rf"(?:(\d{{1,10}}):({'|'.join(props.ASKED)})|total):(over|under):(\d{{1,3}}(?:\.\d{{1,2}})?)"
)


@app.get("/api/props/{game}/chance")
def chance(
    game: str,
    leg: Annotated[list[str], Query(min_length=1, max_length=props.MOST_LEGS)],
    edition: str | None = None,
) -> object:
    """The chance of ``leg=203999:pts:over:25`` (25 or more) and ``leg=total:under:220``."""
    try:
        legs: list[dict[str, Any]] = []
        for one in leg:
            read = LEG.fullmatch(one)
            if not read:
                raise props.Unanswerable(f"cannot read {one}")
            player, stat, side, at = read.groups()
            who = {} if player is None else {"player": int(player)}
            legs.append(who | {"stat": stat or props.TOTAL, "over": side == "over",
                               "at": float(at)})  # fmt: skip
        named = [x["player"] for x in legs if "player" in x]
        return props.together(_draws(game, edition, named), legs)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@app.get("/api/props/{game}/stack")
def stack(
    game: str,
    player: Annotated[list[int], Query(min_length=2, max_length=3)],
    edition: str | None = None,
) -> object:
    """The spread of two or three players' fantasy points together."""
    try:
        return props.stack(_draws(game, edition, player), player)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@app.get("/api/fantasy")
def fantasy(edition: str | None = None) -> object:
    return page("fantasy", edition)


@app.get("/api/teams")
def teams(edition: str | None = None) -> object:
    return page("teams", edition)


@app.get("/api/record")
def record(edition: str | None = None) -> object:
    return page("record", edition)


@app.get("/api/season")
def season(edition: str | None = None) -> object:
    return page("season", edition)
