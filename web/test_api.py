import json
from pathlib import Path

import pytest
from api import app
from fastapi.testclient import TestClient

client = TestClient(app)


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
    assert client.post("/api/edition").status_code == 405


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
    (folder / "edition.json").write_text('{"schema": "1.1", "synthetic": false}')
    assert client.get("/api/edition").json()["synthetic"] is False
    (folder / "edition.json").write_text(json.dumps({"schema": "1.0"}))
    assert client.get("/api/edition").status_code == 503
    old = tmp_path / "site/20261221T000000Z"
    old.mkdir()
    (old / "edition.json").write_text('{"schema": "1.1"}')
    (old / "players.json").write_text('{"day": "old"}')
    assert client.get("/api/players?edition=20261221T000000Z").json() == {"day": "old"}
    assert client.get("/api/players?edition=../20261221T000000Z").status_code == 503
