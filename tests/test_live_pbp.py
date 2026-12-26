"""The live play-by-play collector, offline (#940)."""

from __future__ import annotations

import gzip
import json
import os
from datetime import UTC, datetime, timedelta
from http.client import IncompleteRead
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.error import HTTPError, URLError

import pytest

from bil.data import live_pbp as c
from bil.data.local_capture import FetchResponse, PoliteClient
from bil.live import feed
from bil.site import inplay

GAME = "0022600500"
HOME, AWAY = 1610612744, 1610612752
TIP = datetime(2026, 12, 25, 22, 0, tzinfo=UTC)


def play(n: int, clock: str, kind: str, team: str | None, score: tuple[int, int], period: int = 1, **more: Any) -> dict[str, Any]:  # noqa: E501  # fmt: skip
    return {
        "sequenceNumber": str(n), "type": {"text": kind}, "period": {"number": period},
        "clock": {"displayValue": clock}, "homeScore": score[0], "awayScore": score[1],
        "wallclock": (TIP + timedelta(seconds=n)).isoformat().replace("+00:00", "Z"),
        "scoringPlay": False, "scoreValue": 0, "shootingPlay": False, "pointsAttempted": 0,
        **({"team": {"id": team}} if team else {}), **more,
    }  # fmt: skip


def shot(worth: int, made: bool = True) -> dict[str, Any]:
    return {"shootingPlay": True, "scoringPlay": made, "scoreValue": worth * made, "pointsAttempted": worth}  # noqa: E501  # fmt: skip


def plays() -> list[dict[str, Any]]:
    return [
        play(4, "12:00", "Jumpball", "9", (0, 0)),
        play(7, "11:44", "Pullup Jump Shot", "9", (3, 0), **shot(3)),
        play(9, "11:30", "Shooting Foul", "9", (3, 0)),
        play(10, "11:30", "Free Throw - 1 of 2", "18", (3, 1), **shot(1)),
        play(11, "11:30", "Free Throw - 2 of 2", "18", (3, 1), **shot(1, False)),
        play(12, "11:28", "Defensive Rebound", "9", (3, 1)),
        play(20, "42.3", "Bad Pass\nTurnover", "9", (3, 1)),
        play(21, "0.0", "End Period", None, (3, 1)),
        play(30, "11:00", "Offensive Charge", "9", (3, 1), 2),
        play(31, "11:00", "Offensive Foul Turnover", "9", (3, 1), 2),
    ]


def summary(sent: list[dict[str, Any]], over: bool = False, event: str = "77") -> dict[str, Any]:
    def side(where: str, team: str, name: str, score: int) -> dict[str, Any]:
        return {"homeAway": where, "team": {"id": team, "abbreviation": name}, "score": str(score)}

    game = {"id": event, "competitors": [side("home", "9", "GS", 3), side("away", "18", "NY", 1)],
            "status": {"type": {"completed": over}}}  # fmt: skip
    return {"header": {"id": event, "competitions": [game]}, "plays": sent}


def state(sent: dict[str, Any]) -> inplay.Tracker:
    t = inplay.Tracker()
    for e in feed.events(sent["game"]["actions"], HOME, AWAY):
        t.add(e)
    return t


def test_espn_plays_become_the_league_format() -> None:
    made = c.league(summary(plays()), GAME, HOME, AWAY)
    actions = made["game"]["actions"]
    assert made["game"]["gameId"] == GAME
    assert [a["period"] for a in actions if a["actionType"] == "period"] == [1, 2]
    assert [a["clock"] for a in actions[-4:-2]] == ["PT00M00.00S", "PT12M00.00S"]
    t = state(made)
    assert (t.score, t.period, t.left) == ((3, 1), 2, 660.0)
    assert t.fouls == [0, 0] and t.ball == inplay.AWAY  # an offensive foul is not a team foul
    first = c.league(summary(plays()[:6]), GAME, HOME, AWAY)
    t = state(first)
    assert t.fouls == [1, 0] and t.ball == inplay.HOME and t.left == 688.0
    assert c.league(summary([]), GAME, HOME, AWAY)["game"]["actions"] == []


def test_the_end_needs_the_score_of_the_plays() -> None:
    last = [play(40 + p, "12:00", "Full Timeout", None, (3, 1), p) for p in (3, 4)]
    whole = [*plays(), *last, play(50, "0.0", "End Period", None, (3, 1), 4)]
    assert not state(c.league(summary(whole), GAME, HOME, AWAY)).over
    assert state(c.league(summary(whole, over=True), GAME, HOME, AWAY)).over
    said = [*whole, play(51, "0.0", "End Game", None, (3, 1), 4)]
    actions = c.league(summary(said, over=True), GAME, HOME, AWAY)["game"]["actions"]
    assert sum(a["actionType"] == "game" for a in actions) == 1
    wrong = [*whole, play(51, "0.0", "End Game", None, (5, 1), 4)]
    with pytest.raises(inplay.Broken):
        state(c.league(summary(wrong, over=True), GAME, HOME, AWAY))


@pytest.mark.parametrize(
    ("foul", "shot_", "keeps"),
    [
        ("Personal Foul", "Free Throw - 1 of 1", False),
        ("Transition Take Foul", "Free Throw - 1 of 1", True),
        ("Away from Play Foul", "Free Throw - 1 of 1", True),
        ("Flagrant Foul Type 1", "Free Throw - Flagrant 2 of 2", True),
        ("Clear Path Foul", "Free Throw - Clear Path 2 of 2", True),
        ("Technical Foul", "Free Throw - Technical", True),
        ("Shooting Foul", "Free Throw - 2 of 3", True),
    ],
)
def test_who_has_the_ball_after_free_throws(foul: str, shot_: str, keeps: bool) -> None:
    sent = [
        play(1, "5:00", foul, "9", (0, 0)),
        play(2, "5:00", shot_, "18", (0, 1), **shot(1)),
    ]
    a = c.league(summary(sent), GAME, HOME, AWAY)["game"]["actions"][-1]
    assert feed.event(a, HOME, AWAY).keeps_ball is keeps


class Rig:
    def __init__(self, root: Path, monkeypatch: pytest.MonkeyPatch, source: str = "espn") -> None:
        self.now, self.seconds = TIP - timedelta(minutes=30), 1000.0
        self.asked: list[str] = []
        self.sent: Any = summary(plays())
        self.listed = "GS", "NY"
        self.saved = 0
        row = {"game_id": GAME, "tip_utc": TIP.isoformat(), "home_team_id": HOME, "home": "GSW",
               "away_team_id": AWAY, "away": "NYK"}  # fmt: skip
        monkeypatch.setattr(c.Edition, "open", lambda _: SimpleNamespace(table=lambda _: [row]))
        (root / "latest.json").write_text("{}")
        self.feed = root / "feed"
        self.feed.mkdir()
        client = PoliteClient(fetcher=self.fetch, max_retries=1, sleep_fn=lambda _: None)
        self.c = c.Collector(root, self.feed, client, source, clock=lambda: self.now,
                             monotonic=lambda: self.seconds, changed=self.note)  # fmt: skip

    def note(self) -> None:
        self.saved += 1

    def fetch(self, url: str, headers: Any, timeout: int) -> FetchResponse:
        self.asked.append(url)
        if "scoreboard" in url:
            teams = [{"team": {"abbreviation": n}} for n in self.listed]
            event = {"id": "77", "date": "2026-12-25T22:00Z", "competitions": [{"competitors": teams}]}  # noqa: E501  # fmt: skip
            return FetchResponse(200, json.dumps({"events": [event]}).encode(), {}, url)
        if isinstance(self.sent, Exception):
            raise self.sent
        body = self.sent if isinstance(self.sent, bytes) else json.dumps(self.sent).encode()
        return FetchResponse(200, body, {}, url)

    def look(self, minutes: float) -> int:
        self.now += timedelta(minutes=minutes)
        self.seconds += 60 * minutes
        return self.c.look()

    @property
    def path(self) -> Path:
        return self.feed / f"{GAME}.json"


def test_a_game_is_asked_for_from_shortly_before_its_tip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: E501  # fmt: skip
    rig = Rig(tmp_path, monkeypatch)
    assert rig.look(0) == 0 and rig.asked == [] and rig.c.wait() == c.IDLE
    assert rig.look(26) == 1 and rig.saved == 1
    assert "dates=20261225" in rig.asked[0] and rig.asked[1].endswith("event=77")
    assert json.loads(rig.path.read_text())["game"]["gameId"] == GAME
    assert rig.look(0.1) == 0 and 0.5 <= rig.c.wait() <= c.EVERY  # too soon
    os.utime(rig.path, (0, 0))
    assert rig.look(1) == 1 and len(rig.asked) == 3  # the event's id is known
    assert rig.path.stat().st_mtime > 0  # the same plays again still show that the feed lives
    rig.sent = summary([*plays(), play(51, "0.0", "End Game", None, (3, 1), 4)], over=True)
    assert rig.look(150) == 1 and rig.look(5) == 1
    assert rig.look(10) == 0  # ten minutes after the end


def test_an_end_that_is_taken_back(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rig = Rig(tmp_path, monkeypatch)
    rig.sent = summary(plays(), over=True)
    assert rig.look(60) == 1 and rig.c.games[GAME].ended
    rig.sent = summary(plays())
    assert rig.look(5) == 1 and rig.c.games[GAME].ended is None
    assert rig.look(30) == 1


@pytest.mark.parametrize(
    "bad",
    [b"", b"{", b"{}", b"[]", summary(plays(), event="78"), URLError("down"), IncompleteRead(b"{"),
     summary([play(1, "x", "Jumpball", "9", (0, 0))]), summary([play(1, "1:00", "Jumpball", "5", (0, 0))])],
)  # fmt: skip
def test_a_bad_answer_changes_no_file(bad: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: E501  # fmt: skip
    rig = Rig(tmp_path, monkeypatch)
    assert rig.look(30) == 1
    before = rig.path.read_bytes(), rig.path.stat().st_mtime_ns
    rig.sent = bad
    assert rig.look(1) == 0 and rig.c.trouble[GAME]
    assert (rig.path.read_bytes(), rig.path.stat().st_mtime_ns) == before
    rig.sent = summary(plays())
    assert rig.look(1) == 1 and rig.c.trouble == {}


def test_a_refusal_stops_the_requests_for_a_while(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: E501  # fmt: skip
    rig = Rig(tmp_path, monkeypatch)
    rig.sent = HTTPError("u", 403, "Forbidden", {}, None)  # type: ignore[arg-type]
    assert rig.look(30) == 0
    asked = len(rig.asked)
    assert rig.c.wait() == c.IDLE
    assert rig.look(5) == 0 and len(rig.asked) == asked
    rig.sent = summary(plays())
    assert rig.look(6) == 1


def test_a_game_that_espn_does_not_list(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rig = Rig(tmp_path, monkeypatch)
    rig.listed = "LAL", "NY"
    assert rig.look(30) == 0 and "does not list" in rig.c.trouble[GAME]


def test_the_leagues_own_file_is_kept_as_sent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: E501  # fmt: skip
    rig = Rig(tmp_path, monkeypatch, "nba")
    rig.sent = {"game": {"gameId": GAME, "actions": [{"actionType": "period"}]}}
    assert rig.look(30) == 1 and json.loads(rig.path.read_text()) == rig.sent
    assert rig.asked == [c.CDN_PBP_TEMPLATE.format(game_id=GAME)]


def test_a_compressed_answer_is_opened(monkeypatch: pytest.MonkeyPatch) -> None:
    def fetch(url: str, headers: Any, timeout: int) -> FetchResponse:
        assert headers["Accept-Encoding"] == "gzip"
        return FetchResponse(200, gzip.compress(b"{}"), {"content-encoding": "gzip"}, url)

    monkeypatch.setattr(c, "urllib_fetch", fetch)
    assert c.packed("https://x", {}, 1).body == b"{}"


def test_a_damaged_compressed_answer_is_a_failed_look(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: E501  # fmt: skip
    rig = Rig(tmp_path, monkeypatch)
    assert rig.look(30) == 1
    body = bytearray(gzip.compress(json.dumps(summary(plays())).encode()))
    body[40:60] = b"\xff" * 20

    def fetch(url: str, headers: Any, timeout: int) -> FetchResponse:
        return FetchResponse(200, bytes(body), {"content-encoding": "gzip"}, url)

    monkeypatch.setattr(c, "urllib_fetch", fetch)
    rig.c.client = PoliteClient(fetcher=c.packed, max_retries=1, sleep_fn=lambda _: None)
    assert rig.look(1) == 0 and rig.c.trouble[GAME].startswith("error")


def test_the_home_team_must_agree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rig = Rig(tmp_path, monkeypatch)
    for side in rig.sent["header"]["competitions"][0]["competitors"]:
        side["homeAway"] = {"home": "away", "away": "home"}[side["homeAway"]]
    assert rig.look(30) == 0 and "home team" in rig.c.trouble[GAME]


def test_requests_cannot_be_made_faster() -> None:
    with pytest.raises(SystemExit):
        c.main(["--live", "x", "--feed", "y", "--every", "2"])


def test_espn_correction_without_new_wallclock_stamps_edited_and_blocks_stale(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ESPN edits an earlier play without advancing wallclock; Collector stamps edited,
    preserves that stamp on identical repeats, and rejects a stale bounce-back (#940)."""
    rig = Rig(tmp_path, monkeypatch)
    base = plays()
    rig.sent = summary(base)
    assert rig.look(30) == 1
    first = json.loads(rig.path.read_text())["game"]["actions"]
    assert "edited" not in first[-1]
    v1 = feed.version(first)

    # ESPN edits an earlier shot (3pt -> 2pt) and ends the game at the SAME wallclock as the last play.
    edited = [dict(p) for p in base]
    edited[1] = play(7, "11:44", "Pullup Jump Shot", "9", (2, 0), **shot(2))
    for p in edited[2:]:
        p["homeScore"] = 2
    end_same_clock = play(32, "0.0", "End Period", None, (2, 1), 4)
    end_same_clock["wallclock"] = edited[-1]["wallclock"]
    rig.sent = summary([*edited, end_same_clock], over=True)
    assert rig.look(1) == 1
    second = json.loads(rig.path.read_text())["game"]["actions"]
    assert second[-1]["actionType"] == "game"
    assert "edited" in second[-1]
    v2 = feed.version(second)
    assert v2 > v1

    # Identical repeat keeps the exact same edited timestamp (no version regression or bump).
    assert rig.look(1) == 1
    repeat = json.loads(rig.path.read_text())["game"]["actions"]
    assert repeat[-1]["edited"] == second[-1]["edited"]

    # Stale CDN bounce-back to the earlier snapshot is rejected and leaves the saved file intact.
    before_bytes = rig.path.read_bytes()
    rig.sent = summary(base)
    assert rig.look(1) == 0 and "older snapshot" in rig.c.trouble[GAME]
    assert rig.path.read_bytes() == before_bytes


def test_espn_restart_preserves_version_from_disk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """After restart, Collector seeds last_version from disk so a same-clock edit still advances."""
    rig = Rig(tmp_path, monkeypatch)
    base = plays()
    rig.sent = summary(base)
    assert rig.look(30) == 1
    v1 = feed.version(json.loads(rig.path.read_text())["game"]["actions"])

    # Restart Collector pointing at the same feed folder.
    client = PoliteClient(fetcher=rig.fetch, max_retries=1, sleep_fn=lambda _: None)
    rig.c = c.Collector(
        tmp_path, rig.feed, client, "espn", clock=lambda: rig.now, monotonic=lambda: rig.seconds
    )
    edited = [dict(p) for p in base]
    edited[1] = play(7, "11:44", "Pullup Jump Shot", "9", (2, 0), **shot(2))
    for p in edited[2:]:
        p["homeScore"] = 2
    rig.sent = summary(edited)
    assert rig.look(1) == 1
    v2 = feed.version(json.loads(rig.path.read_text())["game"]["actions"])
    assert v2 > v1


def test_espn_rejects_unseen_older_snapshots_and_restart_rollbacks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Unseen older CDN snapshots, restart rollbacks, and post-final rollbacks are rejected."""
    rig = Rig(tmp_path, monkeypatch)
    full = plays()
    older_unseen = full[:-1]  # newer play at wallclock +01:10 missing; max wallclock is earlier

    # 1. Polling gap: Collector sees full first, then CDN returns an older snapshot it never saw.
    rig.sent = summary(full)
    assert rig.look(30) == 1
    saved_full = rig.path.read_bytes()

    rig.sent = summary(older_unseen)
    assert rig.look(1) == 0 and "older snapshot" in rig.c.trouble[GAME]
    assert rig.path.read_bytes() == saved_full

    # The correct snapshot is NOT locked out and refreshes cleanly.
    rig.sent = summary(full)
    assert rig.look(1) == 1 and GAME not in rig.c.trouble

    # 2. Restart: Collector restarts from disk and still rejects an older snapshot.
    client = PoliteClient(fetcher=rig.fetch, max_retries=1, sleep_fn=lambda _: None)
    rig.c = c.Collector(
        tmp_path, rig.feed, client, "espn", clock=lambda: rig.now, monotonic=lambda: rig.seconds
    )
    rig.sent = summary(older_unseen)
    assert rig.look(1) == 0 and "older snapshot" in rig.c.trouble[GAME]
    assert rig.path.read_bytes() == saved_full

    # 3. Same-wallclock earlier edit + End Game (shaped like real Dec 25 games 0022600012/0022600014),
    # followed by an older unseen snapshot, then the final again.
    end_q4 = play(90, "0.0", "End Period", None, (3, 1), period=4)
    end_q4["wallclock"] = "2026-12-26T00:10:00Z"
    near_final = [*full, end_q4]
    rig.sent = summary(near_final)
    assert rig.look(1) == 1
    v_near = feed.version(json.loads(rig.path.read_text())["game"]["actions"])

    final_edited = [dict(p) for p in near_final]
    final_edited[1] = {**final_edited[1], "text": "Edited earlier shot"}
    end_game = play(99, "0.0", "End Game", None, (3, 1), period=4)
    end_game["wallclock"] = end_q4["wallclock"]
    final_edited.append(end_game)
    rig.sent = summary(final_edited, over=True)
    assert rig.look(1) == 1
    saved_final = rig.path.read_bytes()
    final_actions = json.loads(saved_final)["game"]["actions"]
    assert final_actions[-1]["actionType"] == "game"
    assert feed.version(final_actions) > v_near
    ended_at = rig.c.games[GAME].ended
    assert ended_at is not None

    # Older unseen snapshot after final is rejected; ended timestamp and final file remain intact.
    rig.sent = summary(older_unseen)
    assert rig.look(1) == 0 and "older snapshot" in rig.c.trouble[GAME]
    assert rig.path.read_bytes() == saved_final
    assert rig.c.games[GAME].ended == ended_at

    # Subsequent copy of the final is accepted cleanly.
    rig.sent = summary(final_edited, over=True)
    assert rig.look(1) == 1 and GAME not in rig.c.trouble
    assert rig.c.games[GAME].ended == ended_at
