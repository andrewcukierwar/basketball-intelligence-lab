"""The address check, without a network (#944)."""

from __future__ import annotations

import gzip
import http.server
import json
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from bil.data import nba_paths_944 as n
from bil.data.boxscore_tracking import HUSTLE

ROBOTS = b"User-agent: *\nDisallow: /private/"
#: Good answers as the hosts give them, by a part of the address
GOOD = {
    "playermovement": {"NBA_Player_Movement": {"columns": ["a"], "rows": [{"a": 1}]}},
    "todaysScoreboard": {"meta": {}, "scoreboard": {"gameDate": "2026-12-25", "games": []}},
    "/liveData/": {"meta": {}, "game": {"gameId": n.GAME}},
    "boxscorehustlev2": {"meta": {}, HUSTLE.root: {"gameId": n.GAME}},
    "/stats/": {"resource": "x", "resultSets": [{"name": "x", "headers": ["A"], "rowSet": [[1]]}]},
}


def answer(status: int = 200, body: bytes = b"{}", code: int = 0, spoke: str = "2") -> dict[str, Any]:  # noqa: E501  # fmt: skip
    return {"status": status, "spoke": spoke, "curl_exit": code, "times": {"time_total": 0.5}, "headers": {}, "body": body}  # noqa: E501  # fmt: skip


def good(url: str, protocol: str) -> dict[str, Any]:
    spoke = {"HTTP/2": "2", "HTTP/1.1": "1.1"}[protocol]
    if url.endswith("robots.txt"):
        return answer(body=ROBOTS, spoke=spoke)
    return answer(body=json.dumps(next(v for k, v in GOOD.items() if k in url)).encode(), spoke=spoke)  # noqa: E501  # fmt: skip


def run(reply: Any, **more: Any) -> tuple[list[dict[str, Any]], list[tuple[str, str]], list[float]]:
    asked: list[tuple[str, str]] = []
    waits: list[float] = []

    def ask(url: str, protocol: str) -> dict[str, Any]:
        asked.append((url, protocol))
        found: dict[str, Any] = reply(url, protocol)
        return found

    return n.matrix(ask, waits.append, **more), asked, waits


def live(asked: list[tuple[str, str]], protocol: str) -> int:
    return sum("/liveData/" in u and p == protocol for u, p in asked)


def test_each_address_is_asked_once_per_protocol_and_spaced() -> None:
    rows, asked, waits = run(good)
    assert len(asked) == len(set(asked)) == 2 + 2 * len(n.ADDRESSES) == 20
    assert waits == [n.SPACE] * (len(asked) - 1) and n.SPACE >= 3
    assert [r["verdict"] for r in rows[2:]] == ["works"] * 2 * len(n.ADDRESSES)
    assert not any("body" in r for r in rows) and "works" in n.show(rows)


def test_a_429_stops_the_host_over_both_protocols() -> None:
    def reply(url: str, protocol: str) -> dict[str, Any]:
        return answer(429, b"Slow down") if "/liveData/" in url else good(url, protocol)

    rows, asked, _ = run(reply)
    assert (live(asked, "HTTP/2"), live(asked, "HTTP/1.1")) == (1, 0)
    assert sum(r["verdict"] == "not asked: rate limited" for r in rows) == 5
    assert sum(r["verdict"] == "works" for r in rows) == 12  # the other host goes on


@pytest.mark.parametrize("status", [401, 403])
def test_401_and_403_are_recorded_without_aborting_the_matrix(status: int) -> None:
    def reply(url: str, protocol: str) -> dict[str, Any]:
        return answer(status, b"Access Denied") if "/liveData/" in url else good(url, protocol)

    rows, asked, _ = run(reply)
    assert (live(asked, "HTTP/2"), live(asked, "HTTP/1.1")) == (3, 3)
    assert sum(r["verdict"] == "refused" for r in rows) == 6
    assert sum(r["verdict"] == "works" for r in rows) == 12


def test_timeouts_end_one_protocol_only() -> None:
    def reply(url: str, protocol: str) -> dict[str, Any]:
        late = "/liveData/" in url and protocol == "HTTP/2"
        return answer(0, b"", 28) if late else good(url, protocol)

    rows, asked, _ = run(reply)
    assert (live(asked, "HTTP/2"), live(asked, "HTTP/1.1")) == (2, 3)


@pytest.mark.parametrize(
    ("bad", "asked_count", "first_verdict"),
    [
        (answer(403, b"Access Denied"), 20, "no rules (refused)"),
        (answer(401), 20, "no rules (refused)"),
        (answer(404), 20, "no such file"),
        (answer(429), 2, "not readable"),
        (answer(503), 2, "not readable"),
        (answer(0, b"", 28), 2, "not readable"),
        (answer(200, ROBOTS, 28), 2, "not readable"),
        (answer(403, b"", 28), 2, "not readable"),
        (answer(200, b"<title>Access Denied</title>"), 2, "not readable"),
        (answer(302), 2, "not readable"),
        ({**answer(200, b"Access Denied"), "headers": {"content-type": "text/html"}}, 2, "not readable"),
    ],
)  # fmt: skip
def test_robots_status_follows_rfc_9309(
    bad: dict[str, Any], asked_count: int, first_verdict: str
) -> None:
    def reply(url: str, protocol: str) -> dict[str, Any]:
        return dict(bad) if url.endswith("robots.txt") else good(url, protocol)

    rows, asked, _ = run(reply)
    assert len(asked) == asked_count
    assert rows[0]["verdict"] == first_verdict


def test_missing_rules_and_closed_addresses() -> None:
    def reply(url: str, protocol: str) -> dict[str, Any]:
        if url.endswith("robots.txt"):
            return (
                answer(404) if "cdn" in url else answer(body=b"User-agent: *\nDisallow: /stats/*")
            )
        return good(url, protocol)

    rows, asked, _ = run(reply)
    assert not any("/stats/" in u for u, _ in asked) and live(asked, "HTTP/2") == 3
    assert sum(r["verdict"] == "closed by robots.txt" for r in rows) == 10


@pytest.mark.parametrize(
    ("text", "open_"),
    [
        ("", True), ("User-agent: *\nDisallow:", True), ("User-agent: *\nDisallow: /", False),
        ("\ufeffUser-agent: *\nDisallow: /", False), ("user-agent:*\ndisallow:/stats/*log # x", False),
        ("User-agent: Bot\nDisallow: /", True), ("User-agent: Bot\nUser-agent: *\nDisallow: /", False),
        ("User-agent: *\nDisallow: /stats\nAllow: /stats/league", True),
        ("User-agent: *\nDisallow: /stats/a\nAllow: /", True), ("User-agent: *\nDisallow: /*Season=", False),
        ("User-agent: *\nDisallow: /stats/leaguegamelog$", True), ("User-agent: *\nAllow: /x\n\nUser-agent: Bot\nDisallow: /", True),
    ],
)  # fmt: skip
def test_robots_rules(text: str, open_: bool) -> None:
    assert n.Rules(text).allow("https://h/stats/leaguegamelog?Season=1960-61") is open_


@pytest.mark.parametrize(
    ("text", "open_"),
    [
        ("User-agent: *\nDisallow: /%73tats/*", False), ("User-agent: *\nDisallow: /a%2fb", True),
        ("User-agent: Mozilla\nDisallow: /stats/", False), ("User-agent: Chrome/131\nDisallow: /", False),
        ("User-agent: *\nDisallow: /stats/\n\nUser-agent: Mozilla\nAllow: /", False),
        ("User-agent: ClaudeBot\nDisallow: /", True), ("User-agent:\nDisallow: /", True),
    ],
)  # fmt: skip
def test_robots_rules_for_this_client(text: str, open_: bool) -> None:
    agent = "Mozilla/5.0 (Macintosh) Chrome/131.0.0.0 Safari/537.36"
    assert n.Rules(text, agent).allow("https://h/stats/leaguegamelog?Season=1960-61") is open_


def test_encoded_marks_are_compared_as_written() -> None:
    assert not n.Rules("User-agent: *\nDisallow: /a%2fb").allow("https://h/a%2Fb")
    assert not n.Rules("User-agent: *\nDisallow: /~x").allow("https://h/%7Ex/y")


def test_another_protocol_is_named() -> None:
    rows, _, _ = run(lambda url, protocol: {**good(url, protocol), "spoke": "1.1"})
    assert {r["verdict"] for r in rows[2:11]} == {"works, but over another protocol"}
    assert {r["verdict"] for r in rows[11:]} == {"works"}


TABLE = b'{"resultSets": [{"rowSet": [[1]]}]}'
SETS, PLAY = ("resultSets", "rowSet"), ("game", "gameId")


@pytest.mark.parametrize(
    ("result", "expected", "verdict"),
    [
        (answer(0, b"", 28), PLAY, "timeout"), (answer(200, TABLE, 28), SETS, "timeout"),
        (answer(0, b"", 6), PLAY, "no whole answer"), (answer(200, TABLE, 18), SETS, "no whole answer"),
        (answer(429), PLAY, "refused"), (answer(500), PLAY, "error"), (answer(302), PLAY, "error"),
        (answer(200, b"<html>"), PLAY, "not JSON"), (answer(200, b"[1]"), PLAY, "empty"),
        (answer(200, b'{"game": {"a": 1}}'), PLAY, "empty"), (answer(200, b'{"game": [{"gameId": "1"}]}'), PLAY, "empty"), (answer(200, b'{"game": {"gameId": "1"}}'), PLAY, "empty"),
        (answer(200, b'{"game": {"gameId": "0022500001"}}'), PLAY, "works"),
        (answer(200, TABLE), SETS, "works"), (answer(200, b'{"resultSets": [1]}'), SETS, "empty"),
        (answer(200, b'{"resultSets": [{"rowSet": []}]}'), SETS, "empty"),
    ],
)  # fmt: skip
def test_verdicts(result: dict[str, Any], expected: tuple[str, str], verdict: str) -> None:
    assert n.judge(result, *expected) == verdict


@pytest.fixture
def server() -> Iterator[str]:
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            if self.path == "/robots-redir":
                self.send_response(301)
                self.send_header("Server", "proxy")
                self.send_header("Location", "/robots-ok")
                self.end_headers()
                return
            if self.path == "/robots-ok":
                self.send_response(200)
                self.send_header("Server", "origin")
                self.send_header("Content-Type", "text/plain")
                self.end_headers()
                self.wfile.write(ROBOTS)
                return
            if self.path == "/robots-403":
                self.send_response(301)
                self.send_header("Server", "proxy")
                self.send_header("Location", "/denied")
                self.end_headers()
                return
            if self.path == "/denied":
                self.send_response(403)
                self.send_header("Server", "edge")
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(b"<html>Access Denied</html>")
                return
            if self.path == "/robots-loop":
                self.send_response(301)
                self.send_header("Location", "/robots-loop")
                self.end_headers()
                return
            self.send_response(302 if self.path == "/moved" else 200)
            self.send_header("Set-Cookie", "secret=1")
            self.send_header("X-Client-IP", "203.0.113.9")
            self.send_header("Location", "/x")
            self.send_header("Server", "test")
            self.send_header("Content-Encoding", "gzip")
            self.end_headers()
            self.wfile.write(gzip.compress(b'{"a": 1}'))

        def log_message(self, *_: Any) -> None:
            pass

    made = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=made.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{made.server_port}"
    made.shutdown()
    made.server_close()


def test_curl_unpacks_the_answer_and_keeps_only_harmless_headers(server: str) -> None:
    r = n.ask(f"{server}/x", "HTTP/1.1")
    assert (r["status"], r["body"], r["curl_exit"]) == (200, b'{"a": 1}', 0)
    assert r["headers"] == {"server": "test", "content-encoding": "gzip"}
    kept = str({k: v for k, v in r.items() if k != "body"})
    assert "secret" not in kept and "203.0.113.9" not in kept and "127.0.0.1" not in kept
    assert n.ask(f"{server}/moved", "HTTP/1.1")["status"] == 302


def test_robots_follows_redirects_and_keeps_final_headers(server: str) -> None:
    ok = n.ask(f"{server}/robots-redir", "HTTP/1.1", follow_redirects=True)
    assert (ok["status"], ok["body"], ok["curl_exit"]) == (200, ROBOTS, 0)
    assert ok["headers"] == {"server": "origin", "content-type": "text/plain"}
    parsed, verdict = n.rules(ok)
    assert parsed is not None and verdict == "read" and not parsed.allow("https://h/private/a")

    refused = n.ask(f"{server}/robots-403", "HTTP/1.1", follow_redirects=True)
    assert (refused["status"], refused["curl_exit"]) == (403, 0)
    assert refused["headers"] == {"server": "edge", "content-type": "text/html"}
    parsed_403, verdict_403 = n.rules(refused)
    assert parsed_403 is not None and verdict_403 == "no rules (refused)"

    loop = n.ask(f"{server}/robots-loop", "HTTP/1.1", follow_redirects=True)
    assert loop["curl_exit"] == 47
    assert n.rules(loop) == (None, "not readable")


def test_agents_and_vpns_are_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(n, "matrix", lambda **_: pytest.fail("asked"))
    monkeypatch.delenv("BIL_MAINTAINER_CAPTURE", raising=False)
    with pytest.raises(SystemExit, match="maintainer-run"):
        n.main([str(tmp_path / "o"), "--confirm-maintainer-run"])
    monkeypatch.setenv("BIL_MAINTAINER_CAPTURE", "1")
    monkeypatch.setattr(n, "route", lambda: "utun4")
    with pytest.raises(SystemExit, match="VPN"):
        n.main([str(tmp_path / "o"), "--confirm-maintainer-run"])
    assert not (tmp_path / "o").exists()
