"""BILL's read-only API. Every answer is a file made by ``python -m bil.site.build``."""

import os
import re
import sys
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Annotated, Any

import loader
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from loader import SCHEMA, NoData, draws, live, newest, page, past, salaries

# The what-if arithmetic is one stdlib-only file, shared with the model's own checks.
sys.path.append(str(Path(__file__).parents[1] / "src"))
import sleeper  # noqa: E402

from bil.site import inplay, props, roster, scale, scenario  # noqa: E402

app = FastAPI(
    title="BILL",
    version=SCHEMA,
    summary="Read-only NBA ratings and forecasts of the experimental JALEN model.",
    description=(Path(__file__).parent / "llms.md").read_text(encoding="utf-8"),
    openapi_url="/api/openapi.json",
    docs_url=None,  # both would load scripts from another site
    redoc_url=None,
)


@app.get("/llms.txt", response_class=PlainTextResponse, include_in_schema=False)
def for_assistants() -> str:
    """What an AI assistant should know, and every address with its first line of help."""
    lines = [
        f"- `GET {path}`: {' '.join(call['get']['description'].split())}"
        for path, call in app.openapi()["paths"].items()
    ]
    return (
        f"# BILL\n\n> {app.summary}\n\n{app.description}\n## Addresses\n\n"
        + "\n".join(lines)
        + "\n"
    )


@app.exception_handler(NoData)
def no_data(_: Request, error: NoData) -> JSONResponse:
    return JSONResponse({"detail": str(error)}, 503)


@app.get("/api/edition")
def edition() -> object:
    """Which nightly edition this is: id, day, cutoff, model, code version, signature and sources."""
    return page("edition")


Started = Annotated[
    int | None,
    Query(alias="season", ge=1946, le=2100, description="Year a finished season began"),
]


@app.get("/api/seasons")
def seasons() -> object:
    """Finished seasons, by the year each began: ``2025`` is 2025-26. Add ``season=2025`` to
    players, teams, record, fantasy or movers. ``record`` has them from ``forecasts_from`` on."""
    try:
        held = past("index")
    except (NoData, KeyError):  # the site can do without
        return {"seasons": [], "forecasts_from": None}
    assert isinstance(held, dict)
    return {k: held[k] for k in ("seasons", "forecasts_from")}


def _then(name: str, season: int) -> object:
    try:
        return past(f"{season}/{name}")
    except KeyError as error:
        raise HTTPException(404, f"Nothing here for {season}-{(season + 1) % 100:02d}") from error


@app.get("/api/players")
def players(edition: str | None = None, season: Started = None) -> object:
    """Every rated player: offense, defense and net (points per 100 possessions), net_sd, WAR.

    WAR is projected, or for a finished ``season`` it counts the possessions really played.
    """
    return page("players", edition) if season is None else _then("players", season)


@app.get("/api/players/{player_id}")
def player(player_id: int, edition: str | None = None, season: Started = None) -> object:
    """One profile: rating by day, its parts, rates, style, matchups; ``happened`` is hindsight.

    A finished ``season`` has no parts, matchups or hindsight.
    """
    if season is not None:
        return _then(f"players/{player_id}", season)
    try:
        return page(f"players/{player_id}", edition)
    except KeyError as error:
        raise HTTPException(404, "No rating for this player") from error


@app.get("/api/games")
def games(edition: str | None = None) -> object:
    """Today's games with JALEN's margin, win probability and total."""
    return page("games", edition)


@app.get("/api/games/{game}")
def game(game: str, edition: str | None = None) -> object:
    """One of today's games: forecast, ranges, injury report, player lines and squads."""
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
    return [scale.shown({k: p[k] for k in keep}) for p in team["players"]]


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
        made = {
            "before": scenario.forecast(held["game"], errors),
            "after": scenario.forecast(held["game"], errors, changes),
        }
        # Only the ratings are shown on another scale: the forecast is already made.
        return {
            k: {**v, **{side: scale.shown(v[side]) for side in ("home", "away")}}
            for k, v in made.items()
        }
    except (scenario.Impossible, ValueError) as error:
        raise HTTPException(422, str(error)) from error


def _now(day: str, now: datetime) -> dict[str, Any]:
    """The live file, with how much each game's forecast can be trusted now."""
    held = live("now")
    if not isinstance(held, dict) or held["day"] != day:
        return {"watching": False, "games": {}, "unread": {}}
    checked = datetime.fromisoformat(held["checked"])

    def ago(time: str) -> int:
        return round((now - datetime.fromisoformat(time)).total_seconds())

    return {
        "watching": ago(held["checked"]) <= inplay.STALE,
        "games": {
            i: g
            | {
                "status": inplay.status(g, checked, now),
                "age": max(ago(g["received"]), ago(held["checked"])),
                "quiet": ago(g["happened"]),
            }
            for i, g in held["games"].items()
        },
        "unread": held["unread"],
    }


def _day(edition: str | None) -> str:
    about = page("edition", edition)
    assert isinstance(about, dict)
    return str(about["day"])


@app.get("/api/inplay")
def in_play(edition: str | None = None) -> object:
    """Forecasts of first quarters and halves, games being played, and a list of finished games."""
    found, now = page("inplay", edition), _now(_day(edition), datetime.now(UTC))
    assert isinstance(found, dict)
    return found | {
        "watching": now["watching"],
        "games": [
            g | {"now": now["games"].get(g["id"]), "unread": now["unread"].get(g["id"])}
            for g in found["games"]
        ],
    }


@app.get("/api/inplay/{game}")
def replay(game: str, edition: str | None = None) -> object:
    """Every point of a finished game."""
    if not re.fullmatch(r"\d{10}", game):
        raise HTTPException(404, "No such game")
    try:
        return page(f"replays/{game}", edition)
    except KeyError as error:
        raise HTTPException(404, "No play-by-play for this game") from error


@app.get("/api/props/{game}")
def prop_list(game: str, edition: str | None = None) -> object:
    """Players of one of today's games with ranges of their stats, from ``draws`` simulated games."""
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
    """The chance of ``leg=203999:pts:over:25`` (25 or more) and ``leg=total:under:220``.

    ``draws`` counts the simulated games in which the least likely of these players plays.
    """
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
def fantasy(edition: str | None = None, season: Started = None) -> object:
    """Rest-of-season per-36 rates, minutes and availability, and who gains from today's injuries.

    For a finished ``season``, the rates and minutes that really happened; ``left`` is games played.
    """
    return page("fantasy", edition) if season is None else _then("fantasy", season)


@app.get("/api/sleeper")
def sleeper_league(
    league: str | None = None, username: str | None = None, edition: str | None = None
) -> object:
    """Lock-or-wait advice and pickups for a Sleeper Lock-In league. It only reads."""
    invented = os.environ.get("BILL_LIVE") == "synthetic"
    known = loader.sleeper()
    league, username = league or known.get("league"), username or known.get("username")
    if not invented and not (league and username):
        raise HTTPException(404, "Which league? Give its id and your user name in Sleeper.")
    names = ("edition", "fantasy", "schedule")
    held: dict[str, Any] = {k: page(k, edition) for k in names}
    try:
        if invented:
            made = loader.synthetic()["sleeper"]
            now = datetime.fromisoformat(made["now"])
            return sleeper.advise(made["raw"], held, username or "tester", now)
        assert league and username
        return sleeper.advise(sleeper.gather(league), held, username, datetime.now(UTC))
    except sleeper.SleeperError as error:
        raise HTTPException(502, str(error)) from error


@app.get("/api/teams")
def teams(edition: str | None = None, season: Started = None) -> object:
    """Every team: results, strength from ratings, rotation and lineups."""
    return page("teams", edition) if season is None else _then("teams", season)


@app.get("/api/record")
def record(edition: str | None = None, season: Started = None) -> object:
    """How good the forecasts were, against simple rivals and closing lines, with calibration.

    Forecasts of a finished ``season`` were all made later, and have no closing line.
    """
    return page("record", edition) if season is None else _then("record", season)


def _night(edition: str | None) -> dict[str, Any]:
    found = page("roster", edition)
    assert isinstance(found, dict)
    return found


def _salaries(held: dict[str, Any]) -> tuple[dict[int, list[float]], dict[str, float], str | None]:
    """Contracts, what each team pays others, and the source.

    The reader's own file, if ``BILL_CONTRACTS`` names one, or else the one that
    ``bil.data.contracts_802`` fetched.
    """
    if path := os.environ.get("BILL_CONTRACTS"):
        return roster.contracts(Path(path), roster.season(held)), {}, "your own file"
    file = salaries()
    if file is None:
        return {}, {}, None
    at = date.fromisoformat(file["as_of"])
    return *roster.salaries(file, held), f"{file['source']}, as of {at:%B} {at.day}, {at.year}"


@app.get("/api/roster")
def rosters(edition: str | None = None) -> object:
    """What each player is worth in wins now and in five seasons, with 80% ranges, and contracts."""
    held = _night(edition)
    return roster.listing(held, *_salaries(held))


@app.get("/api/roster/trade")
def trade(
    move: Annotated[list[str], Query(max_length=roster.MOST_MOVES)] = [],  # noqa: B006
    sign: Annotated[list[str], Query(max_length=roster.MOST_MOVES)] = [],  # noqa: B006
    edition: str | None = None,
) -> object:
    """``move=203999:LAL`` sends a player to a team, and ``move=203999:`` releases them.

    ``sign=LAL:1.5:24`` adds someone who is on no team: rating per 100, as shown, and minutes a game.
    """
    found = [re.fullmatch(r"(\d{1,10}):([A-Z]{3}|)", m) for m in move]
    moves = {int(m[1]): m[2] for m in found if m}
    if len(moves) < len(move):
        raise HTTPException(422, "a move is a player and a team, and each player moves once")
    new = [re.fullmatch(r"([A-Z]{3}):(-?\d{1,2}(?:\.\d{1,2})?):(\d{1,2})", s) for s in sign]
    if not all(new):
        raise HTTPException(422, "a signing is a team, a rating and minutes")
    held = _night(edition)
    pay, others, source = _salaries(held)
    try:
        out = roster.trade(held, moves, [(m[1], float(m[2]), float(m[3])) for m in new if m])
    except roster.Impossible as error:
        raise HTTPException(422, str(error)) from error
    paid = roster.payrolls(held, pay, moves, others) if pay else []
    return out | {"payrolls": paid, "salaries": source if paid else None}


@app.get("/api/roster/deal")
def deal(
    player: int,
    pay: Annotated[list[float], Query(min_length=1, max_length=6)],
    spend: float = roster.SPEND,
    growth: float = 0.07,
    others: float | None = None,
    edition: str | None = None,
) -> object:
    """A contract of ``pay`` millions a season, this season first."""
    try:
        return roster.deal(_night(edition), player, pay, spend, growth, others)
    except roster.Impossible as error:
        raise HTTPException(422, str(error)) from error


@app.get("/api/roster/rest")
def rest(player: int, days: int, first: str = "", edition: str | None = None) -> object:
    """The games in which a player's absence costs the fewest wins. No health gain is counted."""
    try:
        return roster.rest(_night(edition), player, days, first)
    except roster.Impossible as error:
        raise HTTPException(422, str(error)) from error


@app.get("/api/impact")
def impact(edition: str | None = None) -> object:
    """JALEN on Hoop Impact Bench's rules, next to its table (CC BY 4.0)."""
    try:
        return page("impact", edition)
    except KeyError:  # an edition from before this page
        return {"board": None}


@app.get("/api/movers")
def movers(edition: str | None = None, season: Started = None) -> object:
    """What stands out: rating changes over 14 and 30 days, players whose results beat or trail
    their box scores, and how much tonight's games depend on one player.

    ``hindsight`` alone says what happened: who had the most and least luck. A finished ``season``
    has only the changes from opening night to its end.
    """
    return page("movers", edition) if season is None else _then("movers", season)


@app.get("/api/styles")
def styles(edition: str | None = None) -> object:
    """The style map: eleven style numbers of every player-season since 2001-02, by column.

    ``rows.z`` has one list per entry of ``style``, in hundredths of a standard deviation from
    that season's average. ``net`` is the rating at the season's end, from
    2016-17 on, and this edition's rating for the season in progress. ``x`` and ``y`` are the map.
    """
    return page("styles", edition)


@app.get("/api/explore")
def explore(edition: str | None = None) -> object:
    """The flat tables of the explore page: columns, meanings and sample rows."""
    found = _explored("explore", edition)
    assert isinstance(found, dict)
    older = _older()
    return {**found, "tables": [*found["tables"], older["about"]]} if older else found


def _older() -> dict[str, Any] | None:
    """The one table of finished seasons, if they were built."""
    try:
        found = past("explore")
    except (NoData, KeyError):
        return None
    assert isinstance(found, dict)
    return found


@app.get("/api/explore/{table}")
def explore_table(table: str, edition: str | None = None) -> object:
    """One table, column by column."""
    if not re.fullmatch("[a-z_]{1,30}", table):
        raise HTTPException(404, "No such table")
    if table == "past_seasons" and (older := _older()):
        return older["table"]
    return _explored(f"explore/{table}", edition)


def _explored(name: str, edition: str | None) -> object:
    try:
        return page(name, edition)
    except KeyError as error:
        raise HTTPException(404, "This edition has no such table: rebuild the site data") from error


@app.get("/api/season")
def season(edition: str | None = None) -> object:
    """Win totals, places, playoff and title chances, picks and awards from 10,000 played-out seasons."""
    return page("season", edition)
