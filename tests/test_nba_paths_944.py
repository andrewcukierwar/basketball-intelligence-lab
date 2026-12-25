"""The address check, without a network (#944)."""

from __future__ import annotations

import http.server
import json
import threading
from pathlib import Path
from typing import Any

import pytest

from bil.data import nba_paths_944 as n


def answer(status: int = 200, body: bytes = b"{}", code: int = 0) -> dict[str, Any]:
    return {"status": status, "spoke": "2", "curl_exit": code, "times": {"time_total": 0.5}, "headers": [], "body": body}  # noqa: E501  # fmt: skip


def run(reply: Any) -> tuple[list[dict[str, Any]], list[tuple[str, str]], list[float]]:
    asked: list[tuple[str, str]] = []
    waits: list[float] = []

    def ask(url: str, protocol: str) -> dict[str, Any]:
        asked.append((url, protocol))
        found: dict[str, Any] = reply(url, protocol)
        return found

    return n.matrix(ask, waits.append), asked, waits


def good(url: str, protocol: str) -> dict[str, Any]:
    if url.endswith("robots.txt"):
        return answer(body=b"User-agent: *\nDisallow: /private/")
    return answer(body=json.dumps({e: [1] for _, e in n.ADDRESSES.values()}).encode())


def test_each_address_is_asked_once_per_protocol_and_spaced() -> None:
    rows, asked, waits = run(good)
    assert len(asked) == len(set(asked)) == 2 + 2 * len(n.ADDRESSES)
    assert waits == [n.SPACE] * (len(asked) - 1) and n.SPACE >= 3
    assert [r["verdict"] for r in rows[2:]] == ["works"] * 2 * len(n.ADDRESSES)
    assert not any("body" in r for r in rows) and "works" in n.show(rows)


@pytest.mark.parametrize("bad", [answer(403, b"Access Denied"), answer(0, b"", 28)])
def test_a_host_that_refuses_is_left_alone(bad: dict[str, Any]) -> None:
    def reply(url: str, protocol: str) -> dict[str, Any]:
        return dict(bad) if "/liveData/" in url and protocol == "HTTP/2" else good(url, protocol)

    rows, asked, _ = run(reply)
    assert sum("/liveData/" in u and p == "HTTP/2" for u, p in asked) == n.ENOUGH
    assert sum("/liveData/" in u and p == "HTTP/1.1" for u, p in asked) == 3
    assert [r["verdict"] for r in rows if "/liveData/" in r["url"]][2] == "not asked"


def test_robots_rules_are_kept() -> None:
    def reply(url: str, protocol: str) -> dict[str, Any]:
        if url.endswith("robots.txt"):
            return answer(body=b"User-agent: *\nDisallow: /stats/")
        return good(url, protocol)

    rows, asked, _ = run(reply)
    assert not any("/stats/" in u for u, _ in asked)
    assert sum(r["verdict"] == "closed by robots.txt" for r in rows) == 10


@pytest.mark.parametrize(
    ("result", "verdict"),
    [(answer(0, b"", 28), "timeout"), (answer(0, b"", 6), "no connection"), (answer(429), "refused"),
     (answer(500), "error"), (answer(200, b"<html>"), "not JSON"), (answer(200, b'{"game": {}}'), "empty"),
     (answer(200, b"[1]"), "empty"), (answer(200, b'{"game": {"a": 1}}'), "works")],
)  # fmt: skip
def test_verdicts(result: dict[str, Any], verdict: str) -> None:
    assert n.judge(result, "game") == verdict


def test_curl_reports_status_and_headers_but_no_cookies() -> None:
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            self.send_response(403)
            self.send_header("Set-Cookie", "secret=1")
            self.send_header("X-Why", "test")
            self.end_headers()
            self.wfile.write(b"no")

        def log_message(self, *_: Any) -> None:
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        r = n.ask(f"http://127.0.0.1:{server.server_port}/x", "HTTP/1.1")
    finally:
        server.shutdown()
    assert (r["status"], r["body"], r["spoke"][0]) == (403, b"no", "1")
    assert any("X-Why" in h for h in r["headers"]) and "secret" not in str(r["headers"])


def test_agents_and_vpns_are_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(n, "matrix", lambda: pytest.fail("asked"))
    monkeypatch.delenv("BIL_MAINTAINER_CAPTURE", raising=False)
    with pytest.raises(SystemExit, match="maintainer-run"):
        n.main([str(tmp_path / "o"), "--confirm-maintainer-run"])
    monkeypatch.setenv("BIL_MAINTAINER_CAPTURE", "1")
    monkeypatch.setattr(n, "route", lambda: "utun4")
    with pytest.raises(SystemExit, match="VPN"):
        n.main([str(tmp_path / "o"), "--confirm-maintainer-run"])
    assert not (tmp_path / "o").exists()
