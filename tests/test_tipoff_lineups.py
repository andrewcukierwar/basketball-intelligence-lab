"""The starting-five collector, offline (#915)."""

from __future__ import annotations

import fcntl
import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.error import URLError

import pytest

from bil.data import tipoff_lineups as c
from bil.data.local_capture import FetchResponse, PoliteClient
from bil.live import tipoff

GAME, LATER = "0022600423", "0022600424"
NOW = datetime(2026, 12, 23, 23, 30, tzinfo=UTC)
DAY = date(2026, 12, 23)


def box(status: int = 1, count: int = 5, game: str = GAME) -> bytes:
    def side(team: int) -> dict[str, Any]:
        return {
            "teamId": team,
            "players": [
                {"personId": team * 100 + i, "starter": "1" if i < count else "0"}
                for i in range(12)
            ],
        }

    return json.dumps(
        {"game": {"gameId": game, "gameStatus": status, "homeTeam": side(1), "awayTeam": side(2)}}
    ).encode()


@pytest.mark.parametrize(
    "bad",
    [
        b"",
        b"[]",
        b"{}",
        box(status=2),
        box(status=True),
        box(count=4),
        box(game=LATER),
        b'{"game": null}',
        box().replace(b"103", b"103.5"),
    ],
)
def test_no_five_from_a_bad_or_started_game(bad: bytes) -> None:
    assert c.starters(bad, GAME) is None


def client(answer: Any, asked: list[str]) -> PoliteClient:
    def fetch(url: str, headers: Any, timeout: int) -> FetchResponse:
        asked.append(url)
        if isinstance(answer, Exception):
            raise answer
        return FetchResponse(200, answer, {}, url)

    return PoliteClient(fetcher=fetch, sleep_fn=lambda _: None)


def slate(minutes: int = 25) -> list[dict[str, str]]:
    tips = {GAME: minutes, LATER: 180}
    return [
        {"game_id": g, "home": "1", "away": "2", "tip": (NOW + timedelta(minutes=m)).isoformat()}
        for g, m in tips.items()
    ]


def test_the_tipoff_step_reads_what_is_saved(tmp_path: Path) -> None:
    asked: list[str] = []
    said = c.collect(slate(), DAY, tmp_path, client(box(), asked), lambda: NOW)
    assert said == {GAME: "both fives"}
    assert len(asked) == 1 and GAME in asked[0]  # the later game is not asked for
    sent = tipoff.Lineups.read(tmp_path / f"{DAY}.json")
    take, _ = tipoff.usable(slate(), sent, NOW)
    assert take == {GAME: {"1": (100, 101, 102, 103, 104), "2": (200, 201, 202, 203, 204)}}
    assert [p.read_bytes() for p in (tmp_path / "objects").rglob("*.json")] == [box()]


@pytest.mark.parametrize("answer", [box(count=0), URLError("down")])
def test_a_withdrawn_five_is_not_carried_over(tmp_path: Path, answer: Any) -> None:
    c.collect(slate(), DAY, tmp_path, client(box(), []), lambda: NOW)
    c.collect(slate(), DAY, tmp_path, client(answer, []), lambda: NOW)
    assert tipoff.Lineups.read(tmp_path / f"{DAY}.json").games == {}


def test_an_answer_after_tip_is_dropped(tmp_path: Path) -> None:
    times = iter([NOW, NOW, *[NOW + timedelta(hours=1)] * 9])
    said = c.collect(slate(), DAY, tmp_path, client(box(), []), lambda: next(times))
    assert said == {GAME: "it started before the answer came"}
    assert list(tmp_path.iterdir()) == []


def test_a_game_that_begins_while_saving_is_left_out(tmp_path: Path) -> None:
    games = slate()
    games[1]["tip"] = (NOW + timedelta(minutes=50)).isoformat()
    box_of = {GAME: box(), LATER: box(game=LATER)}

    def fetch(url: str, headers: Any, timeout: int) -> FetchResponse:
        return FetchResponse(200, next(b for g, b in box_of.items() if g in url), {}, url)

    after = NOW + timedelta(minutes=30)
    times = iter([*[NOW] * 8, *[after] * 9])  # the first game tips as the file is staged
    polite = PoliteClient(fetcher=fetch, sleep_fn=lambda _: None)
    c.collect(games, DAY, tmp_path, polite, lambda: next(times))
    assert tipoff.Lineups.read(tmp_path / f"{DAY}.json").games.keys() == {LATER}


def test_only_one_look_runs_at_a_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("bil.live.steps.Config.load", lambda _: SimpleNamespace(output=tmp_path))
    monkeypatch.setattr(c, "newest_pass", lambda *_: (tmp_path, tmp_path))
    monkeypatch.setattr(c, "todays", lambda _: [])
    asked = ["--config", "x", "--lineups", str(tmp_path)]
    with (tmp_path / ".lock").open("w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        assert c.main(asked) == 1 and "still running" in capsys.readouterr().out
    assert c.main(asked) == 0


def test_a_started_game_is_not_asked_for(tmp_path: Path) -> None:
    asked: list[str] = []
    assert c.collect(slate(0), DAY, tmp_path, client(box(), asked), lambda: NOW) == {}
    assert asked == []
