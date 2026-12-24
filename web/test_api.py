import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

import api
import loader
import pytest
from fastapi.testclient import TestClient
from invented import drawn

client = TestClient(api.app)


def test_synthetic_pages_say_so(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BILL_LIVE", "synthetic")
    assert client.get("/api/edition").json()["synthetic"] is True
    listed = client.get("/api/players").json()
    for p in listed["players"]:
        assert len(p["spark"]) == len(listed["days"]) == 30
        assert p["spark"][-1] == p["net"] == round(p["offense"] + p["defense"], 2)
    assert client.get("/api/players/3").json()["history"][-1]["net"] == 3.4
    assert client.get("/api/players/99").status_code == 404
    assert client.get("/api/record").json()["games"] == 42
    assert len(client.get("/api/teams").json()["teams"]) == 3
    assert client.post("/api/edition").status_code == 405


def test_explore_tables(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BILL_LIVE", "synthetic")
    tables = client.get("/api/explore").json()["tables"]
    for t in tables:
        held = client.get(f"/api/explore/{t['name']}").json()
        assert held["columns"] == [c["name"] for c in t["columns"]]
        assert {len(v) for v in held["values"]} == {t["rows"]}
    for bad in ("nothing", "..%2Fedition", "PLAYERS"):
        assert client.get(f"/api/explore/{bad}").status_code == 404


def test_what_if(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BILL_LIVE", "synthetic")
    games = client.get("/api/games").json()["games"]
    url = f"/api/games/{games[0]['id']}"
    page = client.get(url).json()
    assert "whatif" not in page and len(page["squads"]["home"]) == 9
    held = api._game(games[0]["id"], None)["whatif"]
    raw = held["game"]["home"]["players"][0]
    assert page["squads"]["home"][0]["offense"] == pytest.approx(raw["offense"] * api.scale.OFFENSE)
    same = client.get(url + "/whatif").json()
    plain = api.scenario.forecast(held["game"], held["margin_errors"])
    assert same["before"]["margin"] == plain["margin"]  # only the ratings are rescaled
    assert same["before"]["home"]["defense"] == pytest.approx(
        plain["home"]["defense"] * api.scale.DEFENSE
    )
    assert same["before"] == same["after"]
    made = client.get(url + "/whatif?status=100:out&cap=101:20").json()
    assert made["after"]["margin"] < made["before"]["margin"]
    assert "100" not in made["after"]["home"]["minutes"]
    assert made["after"]["home"]["minutes"]["101"] == 20
    assert sum(made["after"]["home"]["minutes"].values()) == pytest.approx(240)
    everyone = "&".join(f"status={100 + k}:out" for k in range(5))
    for bad in (
        "status=100",
        "cap=100:",
        "status=999:out",
        "status=100:asleep",
        "cap=100:x",
        "cap=100:60",
        everyone,
    ):
        assert client.get(f"{url}/whatif?{bad}").status_code == 422
    assert client.get("/api/games/0022600999").status_code == 404
    assert client.get("/api/games/..%2Fedition").status_code == 404


def seal(folder: Path, **about: object) -> None:
    """List the files of a hand-made edition, as ``bil.site.build`` does."""
    files = {
        str(p.relative_to(folder)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in folder.rglob("*.*")
        if p.name not in ("edition.json", "files.json")
    }
    listed = json.dumps(files)
    (folder / "files.json").write_text(listed)
    head = {"schema": loader.SCHEMA, "id": folder.name, **about}
    head["files_sha256"] = hashlib.sha256(listed.encode()).hexdigest()
    (folder / "edition.json").write_text(json.dumps(head))


def test_missing_data_is_an_error(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("BILL_LIVE", raising=False)
    assert client.get("/api/edition").status_code == 503
    monkeypatch.setenv("BILL_LIVE", str(tmp_path))
    assert client.get("/api/players").status_code == 503


def test_serves_the_newest_build(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("BILL_LIVE", str(tmp_path))
    folder = tmp_path / "site/20261222T000000Z"
    folder.mkdir(parents=True)
    (tmp_path / "site/latest.json").write_text('{"folder": "20261222T000000Z"}')
    seal(folder, synthetic=False)
    assert client.get("/api/edition").json()["synthetic"] is False
    (folder / "edition.json").write_text(json.dumps({"schema": "1.0"}))
    assert client.get("/api/edition").status_code == 503
    old = tmp_path / "site/20261221T000000Z"
    old.mkdir()
    (old / "players.json").write_text('{"day": "old"}')
    seal(old)
    assert client.get("/api/players?edition=20261221T000000Z").json() == {"day": "old"}
    assert client.get("/api/players?edition=../20261221T000000Z").status_code == 503
    assert client.get("/api/impact?edition=20261221T000000Z").json() == {"board": None}  # not made
    (old / "impact.json").write_text('{"board": 1}')  # not in the list
    assert client.get("/api/impact?edition=20261221T000000Z").json() == {"board": None}
    (old / "players.json").write_text('{"day": "new"}')
    changed = client.get("/api/players?edition=20261221T000000Z")
    assert changed.status_code == 503 and "changed" in changed.json()["detail"]
    seal(old)
    assert client.get("/api/players?edition=20261221T000000Z").status_code == 200
    (old / "players.json").unlink()
    assert client.get("/api/players?edition=20261221T000000Z").status_code == 503
    seal(old, id="20261222T000000Z")
    assert client.get("/api/edition?edition=20261221T000000Z").status_code == 503


def test_props(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BILL_LIVE", "synthetic")
    url = "/api/props/0022600500"
    listed = client.get(url).json()
    assert "order" not in listed and len(listed["players"]) == 18
    made = client.get(url + "/chance?leg=100:pts:over:25&leg=101:pts:over:20").json()
    assert abs(made["all"] - made["each"][0] * made["each"][1]) < 1e-9  # two players
    assert made["draws"] == 1200  # the second plays four games in five
    linked = client.get(url + "/chance?leg=100:pts:over:25&leg=100:pra:over:38").json()
    assert linked["all"] > linked["unrelated"] + 0.1
    assert client.get(url + "/chance?leg=total:under:225").json()["all"] > 0.3
    assert client.get(url + "/stack?player=100&player=101").json()["p90"] > 50
    for bad in ("chance", "chance?leg=100:pts:over", "chance?leg=999:pts:over:5",
                "chance?leg=100:win:over:5", "chance?leg=100:pts:over:nan", "chance?leg=x:pts:over:5",
                "chance?leg=100:ra:over:10", "chance?leg=100:total:over:9", "chance?leg=total:total:over:220",
                "chance?leg=total:pts:over:220", "chance?leg=100:pts:over:2e1", "chance?leg=:pts:over:20",
                "chance?leg=100:pts:over:90",
                "stack?player=100", "stack?player=100&player=100"):  # fmt: skip
        assert client.get(f"{url}/{bad}").status_code == 422, bad
    assert client.get("/api/props/..%2f").status_code == 404


def test_roster_tools(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("BILL_LIVE", "synthetic")
    listed = client.get("/api/roster").json()
    first, second = listed["players"][:2]
    assert (first["team"], first["pay"], listed["salaries"]) == ("NYK", [], None)
    move = f"/api/roster/trade?move={first['id']}:{second['team']}"
    made = client.get(move).json()
    assert {t["team"] for t in made["teams"]} == {"NYK", second["team"]} and not made["payrolls"]
    file = tmp_path / "pay.csv"
    file.write_text(f"player_id,2026-27\n{first['id']},30000000\n")
    monkeypatch.setenv("BILL_CONTRACTS", str(file))
    assert client.get(move).json()["payrolls"][0]["before"] == 30
    assert client.get("/api/roster").json()["players"][0]["pay"] == [30]
    monkeypatch.delenv("BILL_CONTRACTS")
    held = {"season": 2026, "source": "Somewhere", "as_of": "2026-11-18", "fixed": {"NYK": 2.0},
            "players": {str(first["id"]): {"team": "NYK", "pay": [40.0]}}}  # fmt: skip
    monkeypatch.setattr(api, "salaries", lambda: held)
    listed = client.get("/api/roster").json()
    assert listed["salaries"] == "Somewhere, as of November 18, 2026"
    assert listed["payrolls"]["NYK"] == 42 == client.get(move).json()["payrolls"][0]["before"]
    deal = client.get(f"/api/roster/deal?player={first['id']}&pay=30&pay=32").json()
    assert len(deal["years"]) == 2
    assert client.get(f"/api/roster/rest?player={first['id']}&days=1").json()["rested"] == 1
    for bad in ("trade", "trade?move=1:nyk", f"trade?move={first['id']}:NYK", "deal?player=999&pay=3",
                f"deal?player={first['id']}&pay=nan", f"deal?player={first['id']}&pay=3&spend=nan",
                f"rest?player={first['id']}&days=1&first=x", "trade?sign=NYK:99:20", "rest?player=1&days=-1"):  # fmt: skip
        assert client.get(f"/api/roster/{bad}").status_code == 422, bad


def test_props_reads_the_list_and_the_draws_of_one_edition(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A build that lands between the two reads must not mix two nights."""
    monkeypatch.setenv("BILL_LIVE", str(tmp_path))
    listed, data = drawn("NOR", "SOU")
    latest = tmp_path / "site/latest.json"
    for name in ("20261221T000000Z", "20261222T000000Z"):
        folder = tmp_path / "site" / name
        (folder / "props").mkdir(parents=True)
        (folder / "props/0022600500.json").write_text(json.dumps(listed))
    (tmp_path / "site/20261221T000000Z/props/0022600500.bin").write_bytes(data)
    (tmp_path / "site/20261222T000000Z/props/0022600500.bin").write_bytes(b"other")
    for name in ("20261221T000000Z", "20261222T000000Z"):
        seal(tmp_path / "site" / name)
    latest.write_text('{"folder": "20261221T000000Z"}')
    real = loader.page

    def then_a_new_build(name: str, edition: str | None = None) -> object:
        found = real(name, edition)
        latest.write_text('{"folder": "20261222T000000Z"}')
        return found

    monkeypatch.setattr(api, "page", then_a_new_build)
    assert client.get("/api/props/0022600500/chance?leg=100:pts:over:25").status_code == 200


def test_in_play(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("BILL_LIVE", "synthetic")
    found = client.get("/api/inplay").json()
    now, waiting = (g["now"] for g in found["games"])
    assert now["status"] == "delayed" and now["age"] > 60 and waiting is None
    assert len(now["points"]) == 87 and found["watching"] is False
    assert client.get("/api/inplay/0022600500").status_code == 404  # only finished games
    assert client.get("/api/inplay/0022600400").json()["home"] == "NYK"
    for bad in ("0022600501", "x", "..%2fedition"):
        assert client.get(f"/api/inplay/{bad}").status_code == 404
    # Without a watcher, or with another day's file, the page has only its own forecasts.
    folder = tmp_path / "site/20261222T000000Z"
    folder.mkdir(parents=True)
    (tmp_path / "site/latest.json").write_text('{"folder": "20261222T000000Z"}')
    (folder / "inplay.json").write_text(json.dumps({"games": [{"id": "0022600500"}]}))
    seal(folder, day="2026-12-22")
    held = loader.live("now")
    monkeypatch.setenv("BILL_LIVE", str(tmp_path))
    nothing = {"id": "0022600500", "now": None, "unread": None}
    assert client.get("/api/inplay").json() == {"watching": False, "games": [nothing]}
    (tmp_path / "inplay").mkdir()
    (tmp_path / "inplay/now.json").write_text(json.dumps(held))
    assert client.get("/api/inplay").json()["games"][0]["now"] is None
    seal(folder, day="2026-12-21")
    assert client.get("/api/inplay").json()["games"][0]["now"]["status"] == "delayed"
    # A watcher at work, with a file it cannot read.
    checked = datetime.now(UTC).isoformat()
    broken = {"day": "2026-12-21", "checked": checked, "games": {}, "unread": {"0022600500": "x"}}
    (tmp_path / "inplay/now.json").write_text(json.dumps(broken))
    found = client.get("/api/inplay").json()
    assert found["watching"] is True and found["games"][0]["unread"] == "x"


def test_finished_seasons(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("BILL_LIVE", "synthetic")
    assert client.get("/api/seasons").json() == {"seasons": [2025, 2017], "forecasts_from": 2018}
    for name in ("players", "teams", "fantasy", "movers", "players/1"):
        assert client.get(f"/api/{name}?season=2025").status_code == 200, name
    then = client.get("/api/players?season=2025").json()["players"]
    assert then != client.get("/api/players").json()["players"]
    assert client.get("/api/record?season=2017").status_code == 404
    assert client.get("/api/players?season=1999").status_code == 404
    listed = client.get("/api/explore").json()["tables"][-1]
    assert listed["name"] == "past_seasons"
    assert len(client.get("/api/explore/past_seasons").json()["values"][0]) == listed["rows"]

    monkeypatch.setenv("BILL_LIVE", str(tmp_path))
    assert client.get("/api/seasons").json()["seasons"] == []  # the site can do without
    assert client.get("/api/players?season=2025").status_code == 503
    folder = tmp_path / "seasons"
    (folder / "2025").mkdir(parents=True)
    page = b'{"players": []}'
    (folder / "2025/players.json").write_bytes(page)
    files = {"2025/players.json": hashlib.sha256(page).hexdigest()}
    index = {"schema": "1", "seasons": [2025], "forecasts_from": 2018, "files": files}
    (folder / "index.json").write_text(json.dumps(index))
    assert client.get("/api/players?season=2025").json() == {"players": []}
    assert client.get("/api/teams?season=2025").status_code == 404
    (folder / "2025/players.json").write_text('{"players": [1]}')
    assert client.get("/api/players?season=2025").status_code == 503  # changed since
