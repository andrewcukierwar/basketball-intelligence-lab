"""The assistant's tools give what the web API gives, and refuse what it refuses (#891)."""

import asyncio
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import api
import loader
import mcp_server
import pytest
from fastapi.testclient import TestClient
from mcp import Client, StdioServerParameters
from test_api import seal

web = TestClient(api.app)
GAME = "0022600500"


def call(name: str, server: Any = mcp_server.server, **given: Any) -> dict[str, Any]:
    async def ask() -> Any:
        async with Client(server) as client:
            return await client.call_tool(name, given)

    found = asyncio.run(ask())
    if found.is_error:
        raise RuntimeError(found.content[0].text)
    made: dict[str, Any] = json.loads(found.content[0].text)
    return made


@pytest.fixture(autouse=True)
def invented(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BILL_LIVE", "synthetic")


def test_tools_are_described_and_read_only() -> None:
    async def ask() -> Any:
        async with Client(mcp_server.server) as client:
            return (await client.list_tools()).tools

    tools = {t.name: t for t in asyncio.run(ask())}
    assert set(tools) == {
        "search_players", "get_player_profile", "compare_players", "list_games", "run_what_if",
        "simulate_trade", "query_prop_chances", "get_track_record",
    }  # fmt: skip
    for t in tools.values():
        assert t.description and t.annotations and t.annotations.read_only_hint
        assert "edition" not in t.input_schema["properties"]
        for field in t.input_schema["properties"].values():
            assert "description" in field or "default" in field
    leg = tools["query_prop_chances"].input_schema["$defs"]["Leg"]["properties"]["stat"]["enum"]
    assert leg == [*api.props.ASKED, api.props.TOTAL]


def test_answers_match_the_web_api() -> None:
    def get(url: str) -> Any:
        return web.get(url).json()

    listed = get("/api/players")["players"]
    found = call("search_players", query="nyk", limit=1)
    assert found["found"] == sum(p["team"] == "NYK" for p in listed)
    best = max((p for p in listed if p["team"] == "NYK"), key=lambda p: p["net"])
    assert found["players"][0].items() <= best.items()
    held, page = call("get_player_profile", player=0), get("/api/players/0")
    assert held["forward_looking"]["parts_of_the_rating"] == page["parts"]
    assert held["forward_looking"]["projected_war"] == page["war"]
    assert held["forward_looking"]["rating_by_week"][-1] == page["history"][-1]
    assert held["hindsight"]["raw"] == page["happened"]["raw"]
    both = call("compare_players", players=[1, 0, 1])["players"]
    assert [p["player"]["id"] for p in both] == [1, 0]
    assert call("list_games")["games"] == get("/api/games")["games"]
    made = call("run_what_if", game=GAME,
                changes=[{"player": 100, "status": "out"}, {"player": 101, "most_minutes": 20}])  # fmt: skip
    del made["edition"]
    assert made == get(f"/api/games/{GAME}/whatif?status=100:out&cap=101:20")
    assert (
        call("run_what_if", game=GAME, changes=[])["players"] == get(f"/api/games/{GAME}")["squads"]
    )
    swap = [{"player": 0, "team": "DEN"}, {"player": 1, "team": ""}]
    assert (
        call("simulate_trade", moves=swap)["teams"]
        == get("/api/roster/trade?move=0:DEN&move=1:")["teams"]
    )
    legs = [
        {"stat": "pts", "player": 100, "at": 22.5},
        {"stat": "total", "side": "under", "at": 230},
    ]
    asked = f"/api/props/{GAME}/chance?leg=100:pts:over:22.5&leg=total:under:230"
    assert call("query_prop_chances", game=GAME, legs=legs)["all"] == get(asked)["all"]
    assert len(call("query_prop_chances", game=GAME, legs=[])["players"]) == 18
    assert call("get_track_record")["rows"] == get("/api/record")["rows"]


def test_hindsight_stays_in_its_own_place() -> None:
    def places(found: Any, name: str) -> list[str]:
        if isinstance(found, dict):
            return [name] * ("raw" in found) + [x for k, v in found.items() for x in places(v, k)]
        return [x for v in found for x in places(v, name)] if isinstance(found, list) else []

    held = call("get_player_profile", player=0)
    assert set(places(held, "")) == {"hindsight", "war"} and "raw" not in str(
        held["forward_looking"]
    )
    assert held["hindsight"]["warning"] == mcp_server.HINDSIGHT
    assert "hindsight" not in str(call("compare_players", players=[0, 1]))
    assert call("get_player_profile", player=4)["hindsight"] is None


def test_refuses_what_the_site_refuses(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for name, given, said in (
        ("get_player_profile", {"player": 99}, "No rating"),
        ("run_what_if", {"game": "0022600999", "changes": []}, "No such game"),
        ("run_what_if", {"game": "../edition", "changes": []}, "No such game"),
        ("run_what_if", {"game": GAME, "changes": [{"player": 999, "status": "out"}]}, "999"),
        ("simulate_trade", {"moves": [{"player": 0, "team": "ZZZ"}]}, "ZZZ"),
        ("query_prop_chances", {"game": GAME, "legs": [{"stat": "pts", "at": 20}]}, "."),
        ("compare_players", {"players": [0]}, "2"),
    ):  # fmt: skip
        with pytest.raises(RuntimeError, match=said):
            call(name, **given)
    monkeypatch.delenv("BILL_LIVE")
    with pytest.raises(RuntimeError, match="BILL_LIVE"):
        call("search_players", query="")
    monkeypatch.setenv("BILL_LIVE", str(tmp_path))
    with pytest.raises(RuntimeError, match="No site data"):
        call("get_track_record")
    folder = tmp_path / "site/20261222T100000Z"
    folder.mkdir(parents=True)
    (tmp_path / "site/latest.json").write_text(json.dumps({"folder": folder.name}))
    (folder / "edition.json").write_text(json.dumps({"schema": "0.9"}))
    with pytest.raises(RuntimeError, match="0.9"):
        call("search_players", query="")
    (folder / "edition.json").write_text(json.dumps({"schema": loader.SCHEMA}))
    with pytest.raises(RuntimeError, match="damaged"):  # half an edition
        call("search_players", query="")


def test_refuses_an_edition_that_changed(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    folder = tmp_path / "site/20261222T100000Z"
    folder.mkdir(parents=True)
    (tmp_path / "site/latest.json").write_text(json.dumps({"folder": folder.name}))
    about, players = (json.dumps(loader.page(n)) for n in ("edition", "players"))
    (folder / "players.json").write_text(players)
    named = {k: v for k, v in json.loads(about).items() if k not in ("schema", "id")}
    named |= {"synthetic": False, "manifest_sha256": "0" * 64}
    seal(folder, **named)
    monkeypatch.setenv("BILL_LIVE", str(tmp_path))
    assert call("search_players", query="ellis")["edition"]["id"] == folder.name
    (folder / "players.json").write_text(players.replace("Ellis", "Alice"))
    with pytest.raises(RuntimeError, match="changed"):
        call("search_players", query="")
    (folder / "players.json").write_text(players)
    for missing in ("manifest_sha256", "as_of", "synthetic"):
        seal(folder, **{k: v for k, v in named.items() if k != missing})
        with pytest.raises(RuntimeError, match="where it came from"):
            call("search_players", query="")
    seal(folder, **named)
    real = api.players

    def replaced(edition: str | None = None) -> object:  # between the edition and its players
        (folder / "players.json").write_text(players.replace("Ellis", "Alice"))
        if resealed:
            seal(folder, **named)
        return real(edition)

    monkeypatch.setattr(api, "players", replaced)
    for resealed, said in ((False, "changed"), (True, "replaced")):
        with pytest.raises(RuntimeError, match=said):
            call("search_players", query="")
        (folder / "players.json").write_text(players)
        seal(folder, **named)


def test_payrolls_are_shared_by_default_and_can_be_withheld(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    file = tmp_path / "pay.csv"
    file.write_text("player_id,2026-27\n0,30000000\n")
    held = {"season": 2026, "source": "Somewhere", "as_of": "2026-11-18", "fixed": {"NYK": 2.0},
            "players": {"0": {"team": "NYK", "pay": [40.0]}}}  # fmt: skip
    moves = [{"player": 0, "team": "DEN"}]
    assert call("simulate_trade", moves=moves)["salaries"] is None
    monkeypatch.setattr(api, "salaries", lambda: held)
    for own, source in ((None, "Somewhere"), (str(file), "your own file")):
        if own:
            monkeypatch.setenv("BILL_CONTRACTS", own)
        monkeypatch.delenv("BILL_SHARE_PAYROLLS", raising=False)
        found = call("simulate_trade", moves=moves)
        assert found["payrolls"] and found["salaries"].startswith(source)
        assert "private use" in found["salaries"]
        monkeypatch.setenv("BILL_SHARE_PAYROLLS", "0")
        found = call("simulate_trade", moves=moves)
        assert (found["payrolls"], found["salaries"]) == ([], mcp_server.WITHHELD)


def test_http_answers_only_this_machine() -> None:
    ask = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "test", "version": "0"},
        },
    }
    kinds = {"accept": "application/json, text/event-stream"}
    app = mcp_server.server.streamable_http_app(host="127.0.0.1")
    with TestClient(app, base_url="http://127.0.0.1:8875") as client:
        assert client.post("/mcp", json=ask, headers=kinds).status_code == 200
        for bad in ({"host": "evil.example"}, {"origin": "http://evil.example"}):
            assert client.post("/mcp", json=ask, headers=kinds | bad).status_code in (403, 421)


def test_starts_as_a_program() -> None:
    server = StdioServerParameters(
        command=sys.executable,
        args=[str(Path(mcp_server.__file__))],
        env={"BILL_LIVE": "synthetic"},
    )
    found = call("search_players", server, query="ellis")
    assert found["edition"]["synthetic"] is True and found["players"][0]["name"] == "Ellis Cole"
    helped = subprocess.run([sys.executable, mcp_server.__file__, "--help"], capture_output=True, text=True, check=True)  # noqa: E501  # fmt: skip
    assert "--http" in helped.stdout


def test_llms_txt_and_openapi_name_every_address() -> None:
    schema = web.get("/api/openapi.json").json()
    text = web.get("/llms.txt")
    assert text.headers["content-type"].startswith("text/plain")
    served = {r.path for r in api.app.routes if getattr(r, "path", "").startswith("/api/")}
    assert set(schema["paths"]) == served - {"/api/openapi.json"}
    for path, calls in schema["paths"].items():
        assert set(calls) == {"get"} and calls["get"]["description"], path
        assert f"`GET {path}`" in text.text
    listed = web.get("/api/players").json()["players"][0]
    profile = web.get("/api/players/0").json()
    for word in ("offense", "defense", "net", "net_sd", "projection", "war"):
        assert word in listed and f"`{word}`" in text.text
    assert "parts" in profile and "happened" in profile and "hindsight" in text.text
    assert web.get("/docs").status_code == 404  # it would load scripts from another site
