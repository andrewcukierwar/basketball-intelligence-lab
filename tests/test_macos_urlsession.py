"""Offline & local-server tests for native macOS Foundation.URLSession transport (#944)."""

from __future__ import annotations

import gzip
import http.server
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from bil.data import macos_urlsession as mu


def test_allowlist_refuses_disallowed_hosts_before_helper(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mu, "ensure_helper_binary", lambda **_: pytest.fail("should not compile"))
    with pytest.raises(mu.URLSessionError, match="allow-list"):
        mu.urlsession_fetch("https://example.com/data.json")
    with pytest.raises(mu.URLSessionError, match="HTTPS required"):
        mu.urlsession_fetch("http://stats.nba.com/stats/leaguegamelog")
    with pytest.raises(mu.URLSessionError, match="unsupported URL scheme"):
        mu.urlsession_fetch("file:///etc/passwd", enforce_allowlist=False)


def test_unavailable_on_non_darwin(monkeypatch: pytest.MonkeyPatch) -> None:
    import sys

    monkeypatch.setattr(sys, "platform", "linux")
    assert not mu.is_available()
    with pytest.raises(mu.URLSessionUnavailableError):
        mu.ensure_helper_binary()


@pytest.fixture
def local_server() -> Iterator[str]:
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            if self.path == "/json":
                payload = gzip.compress(b'{"ok":true,"x":42}')
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Encoding", "gzip")
                self.send_header("X-Echo-Origin", self.headers.get("Origin", ""))
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
                return
            if self.path == "/denied":
                body = b"Access Denied"
                self.send_response(403)
                self.send_header("Content-Type", "text/plain")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if self.path == "/redir":
                self.send_response(301)
                self.send_header("Location", "/json")
                self.end_headers()
                return
            if self.path == "/redir-external":
                self.send_response(301)
                self.send_header("Location", "https://evil.example/steal")
                self.end_headers()
                return
            if self.path == "/loop":
                self.send_response(301)
                self.send_header("Location", "/loop")
                self.end_headers()
                return
            self.send_response(404)
            self.end_headers()

        def log_message(self, *_: Any) -> None:
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()
    srv.server_close()


@pytest.mark.skipif(not mu.is_available(), reason="requires macOS with swiftc")
def test_real_urlsession_against_local_http_server(local_server: str, tmp_path: Path) -> None:
    resp = mu.urlsession_fetch(
        f"{local_server}/json",
        headers={"Origin": "https://www.nba.com"},
        timeout=5.0,
        enforce_allowlist=False,
        cache_dir=tmp_path,
    )
    assert resp.status == 200
    assert resp.body == b'{"ok":true,"x":42}'
    assert resp.headers.get("x-echo-origin") == "https://www.nba.com"
    assert resp.redirects == 0

    denied = mu.urlsession_fetch(
        f"{local_server}/denied",
        timeout=5.0,
        enforce_allowlist=False,
        cache_dir=tmp_path,
    )
    assert denied.status == 403 and denied.body == b"Access Denied"

    no_redir = mu.urlsession_fetch(
        f"{local_server}/redir",
        timeout=5.0,
        follow_redirects=False,
        enforce_allowlist=False,
        cache_dir=tmp_path,
    )
    assert no_redir.status == 301 and no_redir.redirects == 0

    followed = mu.urlsession_fetch(
        f"{local_server}/redir",
        timeout=5.0,
        follow_redirects=True,
        enforce_allowlist=False,
        cache_dir=tmp_path,
    )
    assert (
        followed.status == 200
        and followed.body == b'{"ok":true,"x":42}'
        and followed.redirects == 1
    )

    with pytest.raises(mu.URLSessionError, match="too many redirects"):
        mu.urlsession_fetch(
            f"{local_server}/loop",
            timeout=5.0,
            follow_redirects=True,
            max_redirs=3,
            enforce_allowlist=False,
            cache_dir=tmp_path,
        )

    # Verify Swift RedirectDelegate refuses a redirect outside allowed hosts.
    with pytest.raises(mu.URLSessionError, match="outside allowed hosts") as exc_info:
        mu.urlsession_fetch(
            f"{local_server}/redir-external",
            timeout=5.0,
            follow_redirects=True,
            enforce_allowlist=True,
            https_only=False,
            extra_allowed_hosts=("127.0.0.1",),
            cache_dir=tmp_path,
        )
    assert exc_info.value.error_code == 47


def test_local_capture_urlsession_fetcher_status_and_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from urllib.error import HTTPError, URLError

    from bil.data import live_pbp
    from bil.data import local_capture as lc

    assert lc.fetcher_for_transport("urllib") is lc.urllib_fetch
    assert lc.fetcher_for_transport("urlsession") is lc.urlsession_fetcher
    with pytest.raises(ValueError, match="unknown transport"):
        lc.fetcher_for_transport("bogus")
    assert live_pbp.polite("urlsession").fetcher is lc.urlsession_fetcher
    assert live_pbp.polite("urllib").fetcher is live_pbp.packed

    def fake_ok(url: str, **_kw: Any) -> mu.URLSessionResponse:
        return mu.URLSessionResponse(
            200, b'{"ok":1}', {"content-type": "application/json"}, url, 0.1
        )

    monkeypatch.setattr(mu, "urlsession_fetch", fake_ok)
    resp = lc.urlsession_fetcher("https://stats.nba.com/stats/x", {}, 10)
    assert resp.status == 200 and resp.body == b'{"ok":1}'

    def fake_304(url: str, **_kw: Any) -> mu.URLSessionResponse:
        return mu.URLSessionResponse(304, b"", {"etag": '"abc"'}, url, 0.05)

    monkeypatch.setattr(mu, "urlsession_fetch", fake_304)
    resp304 = lc.urlsession_fetcher("https://stats.nba.com/stats/x", {}, 10)
    assert resp304.status == 304 and resp304.body == b""

    def fake_403(url: str, **_kw: Any) -> mu.URLSessionResponse:
        return mu.URLSessionResponse(403, b"no", {}, url, 0.05)

    monkeypatch.setattr(mu, "urlsession_fetch", fake_403)
    with pytest.raises(HTTPError) as http_exc:
        lc.urlsession_fetcher("https://cdn.nba.com/static/x.json", {}, 10)
    assert http_exc.value.code == 403

    def fake_err(_url: str, **_kw: Any) -> mu.URLSessionResponse:
        raise mu.URLSessionError("timed out", error_code=-1001)

    monkeypatch.setattr(mu, "urlsession_fetch", fake_err)
    with pytest.raises(URLError, match="timed out"):
        lc.urlsession_fetcher("https://stats.nba.com/stats/x", {}, 10)
