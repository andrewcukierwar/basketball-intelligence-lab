"""The password-protected server for Render (#874)."""

import importlib
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

KEY = ("anyone", "a long password")


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[TestClient]:
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("the page")
    (tmp_path / "assets/a.js").write_text("code")
    monkeypatch.setenv("BILL_LIVE", "synthetic")
    monkeypatch.setenv("BILL_PASSWORD", KEY[1])
    real = Path.exists
    monkeypatch.setattr(Path, "exists", lambda p: p.name == "index.html" or real(p))
    for name in ("api", "hosted"):  # a fresh app, so that other tests keep theirs
        monkeypatch.delitem(sys.modules, name, raising=False)
    hosted = importlib.import_module("hosted")
    monkeypatch.setattr(hosted, "PAGES", tmp_path)
    yield TestClient(hosted.app)


def test_nothing_but_health_is_open(client: TestClient) -> None:
    for path in (
        "/",
        "/players/1",
        "/assets/a.js",
        "/api/players",
        "/api/openapi.json",
        "/llms.txt",
    ):
        assert client.get(path).status_code == 401
        assert client.get(path, auth=("anyone", "wrong")).status_code == 401
        assert client.get(path, auth=KEY).status_code == 200
    for path in (
        "/healthz%09",
        "/healthz%0A",
        "/healthz/",
        "//healthz",
        "/healthz/../",
        "/HEALTHZ",
        "/healthz%2F",
    ):
        assert client.get(path, follow_redirects=False).status_code == 401
    for header in ("Bearer x", "Basic %%%", "Basic", ""):
        assert client.get("/", headers={"Authorization": header}).status_code == 401
    assert set(client.get("/healthz").json()) == {"ok", "days_old", "stale"}


def test_pages_files_and_unknown_addresses(client: TestClient) -> None:
    assert client.get("/players/1", auth=KEY).text == "the page"
    assert client.get("/assets/a.js", auth=KEY).text == "code"
    assert client.get("/%2e%2e/%2e%2e/etc/passwd", auth=KEY).text == "the page"
    assert client.get("/api/nothing", auth=KEY).status_code == 404
    answer = client.get("/", auth=KEY)
    assert "noindex" in answer.headers["X-Robots-Tag"]
    assert answer.headers["Cache-Control"] == "private, no-cache"


@pytest.mark.parametrize("password", ["", "short"])
def test_no_password_no_server(monkeypatch: pytest.MonkeyPatch, password: str) -> None:
    monkeypatch.setenv("BILL_PASSWORD", password)
    monkeypatch.delitem(sys.modules, "hosted", raising=False)
    with pytest.raises(RuntimeError, match="BILL_PASSWORD"):
        importlib.import_module("hosted")
