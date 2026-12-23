"""BILL's read-only API. Every answer is a file made by ``python -m bil.site.build``."""

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from loader import NoData, page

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


@app.get("/api/teams")
def teams(edition: str | None = None) -> object:
    return page("teams", edition)


@app.get("/api/record")
def record(edition: str | None = None) -> object:
    return page("record", edition)
