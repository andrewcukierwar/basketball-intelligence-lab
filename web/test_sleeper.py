import copy
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import api
import loader
import pytest
import sleeper
from fastapi.testclient import TestClient
from invented import synthetic

client = TestClient(api.app)
NOW = datetime(2026, 12, 24, 17, tzinfo=UTC)


def advise(raw: Any, now: datetime = NOW, name: str = "tester") -> dict[str, Any]:
    pages: Any = synthetic()
    return sleeper.advise(raw, {k: pages[k] for k in ("edition", "fantasy", "schedule")}, name, now)


def raw() -> Any:
    made: Any = synthetic()["sleeper"]
    return copy.deepcopy(made["raw"])


def who(found: dict[str, Any], name: str) -> dict[str, Any]:
    row: dict[str, Any] = next(r for r in found["squad"] if r["name"] == name)
    return row


def test_the_page(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BILL_LIVE", "synthetic")
    found = client.get("/api/sleeper").json()
    assert found["knows_locks"] and found["you"]["locks"] == 1 and found["budget"] == 90
    ellis = who(found, "Ellis Cole")
    assert (ellis["advice"], ellis["last"]["points"]) == ("lock", 52 + 4 * 1.25 + 2 * 1.5)
    assert ellis["edge"] == pytest.approx(60 - ellis["waiting"], abs=0.11)
    assert who(found, "Miles Wells")["advice"] == "wait"
    assert who(found, "Leon West")["worth"] == 41
    assert client.get("/api/sleeper?username=nobody").status_code == 502


def test_a_score_is_lost_at_the_next_tip() -> None:
    tipped = datetime(2026, 12, 25, 23, 1, tzinfo=UTC)
    assert who(advise(raw(), tipped), "Ellis Cole")["advice"] == "playing"
    data = raw()
    data["schedule"][2]["status"] = "complete"  # and the player sat that game out
    found = who(advise(data, tipped), "Ellis Cole")
    assert found["last"]["points"] is None and found["advice"] == "ahead"


def test_the_last_game_counts_even_when_missed() -> None:
    data = raw()
    for g in data["schedule"]:
        if g["week"] == 10:
            g["status"] = "complete"
    found = who(advise(data, datetime(2026, 12, 28, 6, tzinfo=UTC)), "Ellis Cole")
    assert (found["advice"], found["worth"]) == ("over", 0)


def test_injuries_lower_what_waiting_is_worth() -> None:
    healthy = who(advise(raw()), "Ellis Cole")["waiting"]
    data = raw()
    data["players"]["100"]["injury_status"] = "DTD"
    doubtful = who(advise(data), "Ellis Cole")["waiting"]
    data["players"]["100"]["injury_status"] = "Out"
    out = who(advise(data), "Ellis Cole")["waiting"]
    assert healthy > doubtful > out > 0  # out of the next game, maybe back for the last


def test_without_a_key_nothing_counts_as_locked() -> None:
    found = advise(raw() | {"locks": None})
    assert not found["knows_locks"] and found["you"]["locks"] == 0
    assert who(found, "Leon West")["advice"] in ("lock", "wait")


def test_pickups_are_free_and_count_only_what_they_add() -> None:
    found = advise(raw())
    names = {p["name"] for p in found["pickups"]["players"]}
    assert names == {"Max Wade", "Toby Moss", "Sam Lane"}
    drops = [d["sid"] for d in found["pickups"]["drops"]]
    assert "102" not in drops  # locked this week
    for p in found["pickups"]["players"]:
        assert set(p["gains"]) == set(drops)
        assert all(g["week"] <= p["week"] + 0.1 for g in p["gains"].values())
    data = raw()
    data["league"]["roster_positions"].append("BN")
    assert "" in advise(data)["pickups"]["players"][0]["gains"]


def test_other_kinds_of_league_are_refused() -> None:
    data = raw()
    data["league"]["settings"]["game_mode"] = 0
    with pytest.raises(sleeper.SleeperError, match="Lock-In"):
        advise(data)
    data = raw()
    data["league"]["roster_positions"][0] = "FLEX"
    with pytest.raises(sleeper.SleeperError, match="FLEX"):
        advise(data)
    data = raw()
    data["league"]["scoring_settings"]["dd"] = 2.0
    assert advise(data)["unscored"] == ["dd"]


def test_names_need_the_team_when_two_share_one() -> None:
    ours = [
        dict(name="Jalen Williams", team="OKC", id=1),
        dict(name="Nikola Jokić", team="DEN", id=2),
    ]
    players = {
        "7": dict(full_name="Jalen Williams", team="OKC"),
        "8": dict(full_name="Jalen Williams", team="LAL"),
        "9": dict(full_name="Nikola Jokic", team="DEN"),
        "10": dict(full_name="Nikola Jokic", team=None),
    }
    assert {k: v["id"] for k, v in sleeper.matched(players, ours).items()} == {"7": 1, "9": 2}


def test_the_key_goes_only_to_sleeper(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SLEEPER_AUTHORIZATION", " secret-key ")
    asked: list[Any] = []

    class Answer:
        def __init__(self, body: Any) -> None:
            self.body = body

        def __enter__(self) -> "Answer":
            return self

        def __exit__(self, *_: object) -> None:
            pass

        def read(self) -> bytes:
            return json.dumps(self.body).encode()

    def open_(request: Any, timeout: float) -> Answer:
        asked.append(request)
        made = raw()
        for name in ("users", "rosters", "matchups", "schedule", "trending"):
            if name in request.full_url:
                return Answer(made[name])
        if request.full_url == sleeper.MEMBERS:
            return Answer({"data": {"matchup_legs": made["locks"]}})
        if "state" in request.full_url:
            return Answer({"week": 10, "season": "2026", "season_type": "regular"})
        return Answer(made["stats" if "stats" in request.full_url else
                           "players" if "players" in request.full_url else "league"])  # fmt: skip

    monkeypatch.setattr(sleeper.urllib.request, "urlopen", open_)
    monkeypatch.setattr(sleeper, "_kept", {})
    found = sleeper.gather("42")
    assert "secret-key" not in json.dumps(found)
    held = [r.full_url for r in asked if r.has_header("Authorization")]
    assert held == [sleeper.MEMBERS]
    assert all("Authorization" not in r.headers for r in asked)  # a redirect would copy these
    assert all("mutation" not in (r.data or b"").decode() for r in asked)
    count = len(asked)
    sleeper.gather("42")
    assert len(asked) == count  # kept for a while
    with pytest.raises(sleeper.SleeperError, match="digits"):
        sleeper.gather('1") { x } #')


def test_the_saved_league(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("BILL_LIVE", str(tmp_path))
    assert loader.sleeper() == {}
    assert client.get("/api/sleeper").status_code == 404
    (tmp_path / "sleeper.json").write_text('{"league": 42, "username": "me"}')
    assert loader.sleeper() == {"league": "42", "username": "me"}


def test_postponed_games_are_not_being_played() -> None:
    data = raw()
    data["schedule"].insert(0, {**data["schedule"][0], "game_id": "899", "status": "postponed"})
    assert who(advise(data), "Ellis Cole")["advice"] == "lock"


def test_a_player_ruled_out_brings_nothing_during_the_game() -> None:
    data = raw()
    data["schedule"][2]["status"] = "in_game"
    data["players"]["100"]["injury_status"] = "Out"
    data["schedule"] = [g for g in data["schedule"] if g["game_id"] != "906"]
    found = who(advise(data), "Ellis Cole")
    assert (found["advice"], found["worth"]) == ("ahead", 0)


def test_a_trade_keeps_the_score() -> None:
    data = raw()
    tuesday = {**data["schedule"][0], "game_id": "950", "date": "2026-12-23"}
    data["schedule"].append(tuesday | {"home": {"team": "OKC"}, "away": {"team": "MIA"}})
    data["players"]["100"]["team"] = "OKC"  # whose game on the 23rd came before the trade
    found = who(advise(data), "Ellis Cole")
    assert found["advice"] == "lock"
    assert found["last"] == {"day": "2026-12-22", "opponent": "vs BOS", "points": 60}
    data["stats"].append(dict(player_id="100", game_id="950", team="OKC", stats={}))
    assert who(advise(data), "Ellis Cole")["last"]["points"] is None  # already there, and sat out


def test_a_trade_to_the_opponent_counts_the_game_once() -> None:
    data = raw()
    data["players"]["100"]["team"] = "BOS"
    row = sleeper.League(data, {k: synthetic()[k] for k in ("edition", "fantasy", "schedule")}, NOW)  # type: ignore[misc]
    assert [g["opponent"] for g in row.sheet("100")["games"]] == ["vs BOS", "vs DEN", "vs DAL"]


def test_an_injury_during_the_game_keeps_the_points() -> None:
    data = raw()
    data["schedule"][2]["status"] = "in_game"
    data["schedule"] = [g for g in data["schedule"] if g["game_id"] != "906"]
    data["players"]["100"]["injury_status"] = "Out"
    data["stats"].append(
        dict(player_id="100", game_id="902", team="NYK", stats=dict(min=9.0, pts=14))
    )
    found = who(advise(data), "Ellis Cole")
    assert (found["advice"], found["worth"]) == ("playing", 14)


def test_back_on_the_court_is_back() -> None:
    pages: Any = copy.deepcopy(
        {k: v for k, v in synthetic().items() if k in ("edition", "fantasy", "schedule")}
    )
    pages["fantasy"]["players"][0]["missed"] = 3
    data = raw()
    data["stats"] = [s for s in data["stats"] if s["player_id"] != "100"]
    data["schedule"][2]["status"] = "in_game"
    away = sleeper.League(data, pages, NOW).sheet("100")["waiting"]
    data["stats"].append(dict(player_id="100", game_id="902", stats=dict(min=12.0, pts=8)))
    assert sleeper.League(data, pages, NOW).sheet("100")["waiting"] > 2 * away


def test_a_cut_off_answer_is_said_plainly(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*_: object, **__: object) -> None:
        raise sleeper.http.client.IncompleteRead(b"")

    monkeypatch.setattr(sleeper.urllib.request, "urlopen", broken)
    monkeypatch.setattr(sleeper, "_kept", {})
    with pytest.raises(sleeper.SleeperError, match="did not answer"):
        sleeper.gather("42")
