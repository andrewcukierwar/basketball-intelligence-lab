"""The scheduled tip-off job: how it asks, when it stops and what it signs (#932)."""

from __future__ import annotations

import importlib.util
import io
import json
import os
from collections.abc import Mapping
from datetime import UTC, date, datetime, timedelta
from email.message import Message
from http.client import IncompleteRead
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.error import HTTPError, URLError

import pytest

from bil.data.local_capture import FetchResponse

SCRIPT = Path(__file__).parents[1] / "scripts/tipoff_job.py"
spec = importlib.util.spec_from_file_location("tipoff_job", SCRIPT)
assert spec is not None and spec.loader is not None
job: Any = importlib.util.module_from_spec(spec)
spec.loader.exec_module(job)

GAME = "0022600423"
TIP = datetime(2026, 12, 24, 0, 0, tzinfo=UTC)
NOW = TIP - timedelta(minutes=50)
TODAY = date(2026, 12, 23)
SLATE = [{"game_id": GAME, "home": "1", "away": "2", "tip": TIP.isoformat()}]


def side(team: int, status: str = "Confirmed") -> dict[str, Any]:
    """Five starters, four others and, once confirmed, one inactive player."""
    players = [
        {"personId": team * 100 + i, "lineupStatus": status, "position": "PG" if i < 5 else "",
         "rosterStatus": "Inactive" if i == 9 else "Active", "timestamp": "2026-12-23T18:32:00"}
        for i in range(10 if status == "Confirmed" else 5)
    ]  # fmt: skip
    return {"teamId": team, "players": players}


def day_file(home: Any = None, away: Any = None, **change: Any) -> bytes:
    game = {
        "gameId": GAME,
        "gameStatus": 1,
        "homeTeam": home or side(1),
        "awayTeam": away or side(2),
    }
    return json.dumps({"games": [{**game, **change}]}).encode()


class Host:
    """Answers with the day's lineups, or refuses."""

    def __init__(self, status: int = 200, body: bytes | None = None) -> None:
        self.status, self.body = status, body or day_file()
        self.asked: list[Mapping[str, str]] = []
        self.urls: list[str] = []

    def __call__(self, url: str, headers: Mapping[str, str], timeout: int) -> FetchResponse:
        self.asked.append(headers)
        self.urls.append(url)
        if self.status != 200:
            raise HTTPError(url, self.status, "no", Message(), io.BytesIO(b"Access Denied"))
        return FetchResponse(200, self.body, {}, url)


@pytest.fixture
def live(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """A slate of one game, and a forecast step that writes one receipt."""
    output = tmp_path / "out"
    folder = output / "tipoff/2026-12-23"

    def forecast(c: Any, lineups: Path, now: datetime, clock: Any) -> dict[str, Any]:
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{GAME}-a.json").write_text(json.dumps({"tip_utc": TIP.isoformat()}))
        return {"written": [f"{GAME}-a.json"], "skipped": {}}

    monkeypatch.setattr(job.tipoff, "newest_pass", lambda *_: (tmp_path, tmp_path))
    monkeypatch.setattr(job.tipoff, "todays", lambda _: SLATE)
    monkeypatch.setattr(job.tipoff, "run", forecast)
    lineups = tmp_path / "lineups"
    lineups.mkdir()
    return SimpleNamespace(config=SimpleNamespace(output=output), lineups=lineups, folder=folder)


def witness(folder: Path, manifest: Path) -> tuple[datetime, str, list[Any]]:
    for suffix in (".tsq", ".tsr"):
        (folder / f"{manifest.stem}{suffix}").write_bytes(b"signed")
    return NOW, "test", []


def look(live: SimpleNamespace, host: Host, at: datetime, sign: Any = witness) -> dict[str, Any]:
    found: dict[str, Any] = job.look(live.config, live.lineups, lambda: at, host, sign)
    return found


def test_fives_give_a_signed_receipt_and_the_job_says_it_is_a_program(
    live: SimpleNamespace,
) -> None:
    host = Host()
    found = look(live, host, NOW)
    assert found["seen"] == {GAME: "both fives"} and found["written"]
    assert found["signed"] == {f"{GAME}-a.json": f"test {NOW.isoformat()}"}
    assert {p.suffix for p in live.folder.iterdir()} == {".json", ".tsq", ".tsr"}
    (headers,) = host.asked
    assert "automated" in headers["User-Agent"] and "Mozilla" not in headers["User-Agent"]
    assert "Referer" not in headers
    assert look(live, host, NOW)["signed"] == {}  # once is enough


def test_the_days_file_keeps_fives_and_inactive_players(live: SimpleNamespace) -> None:
    host = Host()
    look(live, host, NOW)
    assert host.urls == [
        "https://stats.nba.com/js/data/leaders/00_daily_lineups_20261223.json"  # the Eastern day
    ]
    path = live.lineups / "2026-12-23.json"
    kept = json.loads(path.read_text())
    assert kept["games"] == {GAME: {"1": [100, 101, 102, 103, 104], "2": [200, 201, 202, 203, 204]}}
    assert kept["inactive"] == {GAME: {"1": [109], "2": [209]}}
    assert kept["stamps"][GAME]["1"] == ["2026-12-23T18:32:00"]
    read = job.tipoff.Lineups.read(path)  # the forecast can read it
    assert read.observed == NOW and read.source == job.SOURCE
    assert job.tipoff.usable(SLATE, read, NOW)[0].keys() == {GAME}


def starter_out() -> dict[str, Any]:
    team = side(1)
    team["players"][0]["rosterStatus"] = "Inactive"
    return team


def one_guess() -> dict[str, Any]:
    team = side(1)
    team["players"][7]["lineupStatus"] = "Expected"
    return team


@pytest.mark.parametrize(
    ("body", "said"),
    [
        (day_file(away=side(2, "Expected")), "not confirmed yet"),
        (day_file(home=one_guess()), "not confirmed yet"),
        (day_file(home={"teamId": 1, "players": []}), "not confirmed yet"),
        (day_file(gameStatus=2), "it has started"),
        (day_file(gameId="0022600424"), "not in the file"),
        (day_file(home=side(3)), "confirmed, but without five active starters for both teams"),
        (day_file(home=starter_out()), "confirmed, but without five active starters for both teams"),
        (b"<html>", "cannot be read"),
        (b"[]", "cannot be read"),
    ],
)  # fmt: skip
def test_anything_but_two_confirmed_fives_is_left_out(
    live: SimpleNamespace, body: bytes, said: str
) -> None:
    look(live, Host(), NOW)
    found = look(live, Host(body=body), NOW + timedelta(minutes=5))
    assert said in found["seen"][GAME] and "written" not in found
    assert saved(live) == {}  # an older five is not carried over


def saved(live: SimpleNamespace) -> Any:
    return json.loads((live.lineups / "2026-12-23.json").read_text())["games"]


@pytest.mark.parametrize("status", [403, 404])
def test_no_answer_clears_the_older_fives_too(live: SimpleNamespace, status: int) -> None:
    look(live, Host(), NOW)
    assert saved(live)
    look(live, Host(status), NOW + timedelta(minutes=5))
    assert saved(live) == {}


def test_an_answer_that_is_cut_off_clears_them_as_well(live: SimpleNamespace) -> None:
    def cut(*_: Any) -> Any:
        raise IncompleteRead(b"{")

    look(live, Host(), NOW)
    job.look(live.config, live.lineups, lambda: NOW + timedelta(minutes=5), cut, witness)
    assert saved(live) == {}


@pytest.mark.parametrize("ticks", range(1, 12))
def test_a_game_that_begins_during_the_look_is_left_out(live: SimpleNamespace, ticks: int) -> None:
    """The clock passes the first tip after ``ticks`` readings. The later game stays."""
    later = {**SLATE[0], "game_id": "0022600424", "tip": (TIP + timedelta(minutes=30)).isoformat()}
    both = json.loads(day_file())["games"] + json.loads(day_file(gameId="0022600424"))["games"]
    read: list[datetime] = []

    def clock() -> datetime:
        read.append(TIP + timedelta(seconds=len(read) - ticks))
        return read[-1]

    client = job.local_capture.PoliteClient(
        fetcher=Host(body=json.dumps({"games": both}).encode()), max_retries=1
    )
    replace = os.replace

    def checked(new: Path, path: Path) -> None:
        kept = json.loads(Path(new).read_text())["games"]
        assert GAME not in kept or read[-1] < TIP
        replace(new, path)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(job.os, "replace", checked)
        job.collect([*SLATE, later], TODAY, live.lineups, client, clock)
    assert "0022600424" in saved(live)


def test_no_game_near_its_tip_asks_nobody(live: SimpleNamespace) -> None:
    host = Host()
    assert look(live, host, TIP - timedelta(hours=2))["seen"] == {} and host.asked == []


def test_a_refusal_is_kept_and_slows_the_job_down(live: SimpleNamespace) -> None:
    host = Host(403)
    for minute in range(0, 50, 5):
        assert "written" not in look(live, host, NOW + timedelta(minutes=minute))
    assert len(host.asked) == 3  # minutes 0, 20 and 40
    look(live, host, NOW + timedelta(minutes=49))
    assert len(host.asked) == job.DAILY
    (day,) = json.loads((live.lineups / "answers-stats.json").read_text()).values()
    assert day["answers"] == 0 and day["refusals"][0]["body"] == "Access Denied"


@pytest.mark.parametrize("answers", [0, 1])
def test_it_stops_for_good_after_days_of_refusals(live: SimpleNamespace, answers: int) -> None:
    refused = [{"at": "2026-12-20T20:00:00+00:00"}]
    held = {f"2026-12-{d}": {"answers": 0, "refusals": refused} for d in (19, 20, 21)}
    held["2026-12-20"]["answers"] = answers
    (live.lineups / "answers-stats.json").write_text(json.dumps(held))
    host = Host()
    look(live, host, NOW)
    assert len(host.asked) == answers


def test_only_the_final_stop_raises_an_alert(
    live: SimpleNamespace, capsys: pytest.CaptureFixture[str]
) -> None:
    look(live, Host(403), NOW)
    assert capsys.readouterr().err == ""
    refused = [{"at": "2026-12-20T20:00:00+00:00"}]
    held = {f"2026-12-{d}": {"answers": 0, "refusals": refused} for d in (20, 21)}
    (live.lineups / "answers-stats.json").write_text(json.dumps(held))
    look(live, Host(403), NOW)
    assert "has stopped" in capsys.readouterr().err


def test_a_file_that_is_not_there_is_no_refusal(live: SimpleNamespace) -> None:
    host = Host(404)
    look(live, host, NOW)
    look(live, host, NOW + timedelta(minutes=5))
    assert len(host.asked) == 2


def test_a_refusal_counts_even_if_its_page_cannot_be_read(
    live: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    def hang(*_: Any) -> bytes:
        raise TimeoutError("slow")

    monkeypatch.setattr(HTTPError, "read", hang, raising=False)
    host = Host(403)
    look(live, host, NOW)
    look(live, host, NOW + timedelta(minutes=5))
    assert len(host.asked) == 1


@pytest.mark.parametrize(
    "text", ["", "[]", '{"2026-12-20": {"answers": "0", "refusals": []}}',
             '{"2026-12-20": {"answers": -1, "refusals": []}}',
             '{"2026-12-20": {"answers": 0, "refusals": [{"at": "2026-12-20T20:00:00"}]}}']
)  # fmt: skip
def test_a_damaged_count_asks_nobody(live: SimpleNamespace, text: str) -> None:
    (live.lineups / "answers-stats.json").write_text(text)
    host = Host()
    with pytest.raises(job.StateError, match="damaged"):
        look(live, host, NOW)
    assert host.asked == []


def test_a_count_that_cannot_be_kept_asks_nobody(live: SimpleNamespace) -> None:
    (live.lineups / "answers-stats.new").mkdir()
    host = Host()
    with pytest.raises(job.StateError, match="cannot be written"):
        look(live, host, NOW)
    assert host.asked == []


@pytest.mark.parametrize("status", [200, 403])
def test_a_crash_after_asking_counts_as_a_refusal(
    live: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, status: int
) -> None:
    real, saves = job.Door.save, []

    def full(self: Any) -> None:  # the disk fills up while the host answers
        saves.append(1)
        if len(saves) > 1:
            raise job.StateError("no space")
        real(self)

    host = Host(status)
    with monkeypatch.context() as patch:
        patch.setattr(job.Door, "save", full)
        with pytest.raises(job.StateError):
            look(live, host, NOW)
    look(live, host, NOW + timedelta(minutes=5))
    assert len(host.asked) == 1


def test_a_lost_connection_is_no_refusal(live: SimpleNamespace) -> None:
    def lost(*_: Any) -> Any:
        raise URLError("no network")

    job.look(live.config, live.lineups, lambda: NOW, lost, witness)
    (day,) = json.loads((live.lineups / "answers-stats.json").read_text()).values()
    assert day == {"answers": 0, "refusals": []}


def test_a_signature_from_after_tip_is_not_kept(live: SimpleNamespace) -> None:
    def slow(folder: Path, manifest: Path) -> Any:
        witness(folder, manifest)
        return TIP, "test", []

    found = look(live, Host(), TIP - timedelta(seconds=1), slow)
    assert "after tip" in found["signed"][f"{GAME}-a.json"]
    assert [p.suffix for p in live.folder.iterdir()] == [".json"]


def test_a_receipt_is_signed_later_but_never_after_tip(live: SimpleNamespace) -> None:
    def down(*_: Any) -> Any:
        raise URLError("no network")

    host = Host()
    assert "not signed" in look(live, host, NOW, down)["signed"][f"{GAME}-a.json"]
    assert [p.suffix for p in live.folder.iterdir()] == [".json"]
    assert look(live, host, TIP)["signed"] == {}
    assert look(live, host, TIP - timedelta(minutes=1))["signed"]
