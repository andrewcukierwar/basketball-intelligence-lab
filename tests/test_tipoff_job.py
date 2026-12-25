"""The scheduled tip-off job: how it asks, when it stops and what it signs (#932)."""

from __future__ import annotations

import importlib.util
import io
import json
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from email.message import Message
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
SLATE = [{"game_id": GAME, "home": "1", "away": "2", "tip": TIP.isoformat()}]


class Host:
    """Answers with a box score, or refuses."""

    def __init__(self, status: int = 200) -> None:
        self.status = status
        self.asked: list[Mapping[str, str]] = []

    def __call__(self, url: str, headers: Mapping[str, str], timeout: int) -> FetchResponse:
        self.asked.append(headers)
        if self.status != 200:
            raise HTTPError(url, self.status, "no", Message(), io.BytesIO(b"Access Denied"))
        sides = {
            side: {"teamId": team, "players": [
                {"personId": team * 100 + i, "starter": "1" if i < 5 else "0"} for i in range(9)]}
            for side, team in (("homeTeam", 1), ("awayTeam", 2))
        }  # fmt: skip
        body = json.dumps({"game": {"gameId": GAME, "gameStatus": 1, **sides}}).encode()
        return FetchResponse(200, body, {}, url)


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
    (day,) = json.loads((live.lineups / "answers.json").read_text()).values()
    assert day["answers"] == 0 and day["refusals"][0]["body"] == "Access Denied"


@pytest.mark.parametrize("answers", [0, 1])
def test_it_stops_for_good_after_days_of_refusals(live: SimpleNamespace, answers: int) -> None:
    refused = [{"at": "2026-12-20T20:00:00+00:00"}]
    held = {f"2026-12-{d}": {"answers": 0, "refusals": refused} for d in (19, 20, 21)}
    held["2026-12-20"]["answers"] = answers
    (live.lineups / "answers.json").write_text(json.dumps(held))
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
    (live.lineups / "answers.json").write_text(json.dumps(held))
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
    (live.lineups / "answers.json").write_text(text)
    host = Host()
    with pytest.raises(job.StateError, match="damaged"):
        look(live, host, NOW)
    assert host.asked == []


def test_a_count_that_cannot_be_kept_asks_nobody(live: SimpleNamespace) -> None:
    (live.lineups / "answers.new").mkdir()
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
    (day,) = json.loads((live.lineups / "answers.json").read_text()).values()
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
