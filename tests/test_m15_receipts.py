"""Exercise interrupted publication without any network or real signatures."""

import hashlib
import json
import runpy
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

mod = runpy.run_path(str(Path(__file__).parents[1] / "scripts/m15_receipts.py"))
audit = mod["audit"]
TIP = datetime(2024, 1, 1, 21, tzinfo=UTC)
TIPS = {"123": TIP}


def write(folder, made=TIP - timedelta(minutes=1), age=20):
    raw = json.dumps(
        dict(
            game_id="123",
            clock="T-0_confirmed_lineups",
            version=mod["APEX_VERSION"],
            observed_utc=(made - timedelta(minutes=age)).isoformat(),
            made_utc=made.isoformat(),
            tip_utc=TIP.isoformat(),
        )
    ).encode()
    path = folder / f"123-t0-{hashlib.sha256(raw).hexdigest()[:12]}.json"
    path.write_bytes(raw)
    for suffix in (".tsr", ".tsq"):
        path.with_suffix(suffix).write_bytes(b"fixture")
    return path


@pytest.fixture(autouse=True)
def fake(monkeypatch):
    monkeypatch.setitem(
        audit.__globals__, "verify_receipt", lambda *_: (TIP - timedelta(seconds=1), "fake")
    )


@pytest.mark.parametrize("suffix", [".json", ".tsq", ".tsr"])
def test_interrupted_retry_and_duplicate(tmp_path, suffix):
    assert audit(tmp_path, {}) == {}
    assert audit(tmp_path, TIPS) == {"game/123": "no_verified_timestamp"}
    p = write(tmp_path)
    p.with_suffix(suffix).unlink()
    assert audit(tmp_path, TIPS)[p.stem] == "incomplete"
    write(tmp_path)
    before = {f: f.read_bytes() for f in tmp_path.iterdir()}
    assert audit(tmp_path, TIPS) == audit(tmp_path, TIPS) == {p.stem: "timestamp_verified"}
    assert before == {f: f.read_bytes() for f in tmp_path.iterdir()}
    other = write(tmp_path, age=19)
    other.with_suffix(".tsr").write_bytes(b"")
    assert audit(tmp_path, TIPS) == {p.stem: "timestamp_verified", other.stem: "incomplete"}


def test_invalid_or_late(tmp_path, monkeypatch):
    p = write(tmp_path)
    assert audit(tmp_path, {})[p.stem] == "unexpected_game"
    assert audit(tmp_path, {"123": TIP + timedelta(hours=1)})[p.stem] == "tip_mismatch"
    for signed in (TIP, TIP - timedelta(minutes=2)):
        monkeypatch.setitem(audit.__globals__, "verify_receipt", lambda *_, at=signed: (at, "fake"))
        assert audit(tmp_path, TIPS)[p.stem] == "invalid_signature_time"

    def invalid(*_):
        raise ValueError("wrong receipt")

    monkeypatch.setitem(audit.__globals__, "verify_receipt", invalid)
    assert audit(tmp_path, TIPS)[p.stem] == "invalid_ValueError"
    p.write_bytes(p.read_bytes() + b" ")
    assert audit(tmp_path, TIPS)[p.stem] == "filename_mismatch"


@pytest.mark.parametrize("age", [-1, 21])
def test_invalid_observation(tmp_path, age):
    p = write(tmp_path, age=age)
    assert audit(tmp_path, TIPS)[p.stem] == "invalid_clock"


def test_cli(tmp_path, monkeypatch, capsys):
    import sys

    slate = tmp_path / "slate.json"
    folder = tmp_path / "day"
    folder.mkdir()
    monkeypatch.setattr(sys, "argv", ["audit", str(folder), str(slate)])
    row = {"game_id": "123", "tip_utc": TIP.isoformat()}
    slate.write_text("[]")
    assert mod["main"]() == 0
    assert json.loads(capsys.readouterr().out)["expected_games"] == 0
    slate.write_text(json.dumps([row, row]))
    with pytest.raises(ValueError, match="duplicate"):
        mod["main"]()
    slate.write_text(json.dumps([row]))
    assert mod["main"]() == 1
    write(folder)
    assert mod["main"]() == 0


def test_timeout_is_local(tmp_path, monkeypatch):
    from subprocess import TimeoutExpired

    a = write(tmp_path)
    b = write(tmp_path, age=19)

    def verify(_, p):
        if p == a:
            raise TimeoutExpired("openssl", 5)
        return TIP - timedelta(seconds=1), "fake"

    monkeypatch.setitem(audit.__globals__, "verify_receipt", verify)
    assert audit(tmp_path, TIPS) == {a.stem: "invalid_TimeoutExpired", b.stem: "timestamp_verified"}
