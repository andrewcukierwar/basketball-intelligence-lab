"""The nightly fetch of the mirror's evidence (#933)."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from datetime import UTC, date, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from bil.data import season_evidence as ev
from bil.data import season_extension as extension
from bil.data.pilot_sources import sha256_file
from bil.live import prune, steps


def _tables(folder: Path, commit: str) -> Path:
    folder.mkdir(parents=True)
    for table in ev.TABLES:
        (folder / f"{table}.parquet").write_bytes(f"{table} {commit}".encode())
        digest = sha256_file(folder / f"{table}.parquet")
        (folder / f"{table}.manifest.json").write_text(
            json.dumps({"commit": commit, "output_sha256": digest})
        )
    return folder


def _mirror(monkeypatch: pytest.MonkeyPatch, problem: str | None = None) -> None:
    def run(folder: Path) -> None:
        if problem:
            raise ev.EvidenceError(problem)
        _tables(folder / "tables", "new")

    monkeypatch.setattr(ev, "_run", run)


def _spoil(tables: Path, how: str) -> None:
    if how == "a table is missing":
        (tables / "box.parquet").unlink()
    elif how == "a manifest is cut off":
        (tables / "box.manifest.json").write_text('{"commit": "ol')
    elif how == "a table changed":
        (tables / "rotation.parquet").write_bytes(b"other")
    else:
        about = json.loads((tables / "box.manifest.json").read_text())
        (tables / "box.manifest.json").write_text(json.dumps(about | {"commit": "another"}))


SPOILED = ("a table is missing", "a manifest is cut off", "a table changed", "two commits")


def test_the_mirror_comes_first(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _mirror(monkeypatch)
    made = ev.tonight(tmp_path / "out", _tables(tmp_path / "old", "old"))
    assert (made["from"], made["commit"], made["errors"]) == ("mirror", "new", [])
    assert made["sha256"] == ev.check(tmp_path / "out")["sha256"]


def test_without_the_mirror_the_night_before_serves(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _mirror(monkeypatch, "no network")
    made = ev.tonight(tmp_path / "out", _tables(tmp_path / "old", "old"))
    assert (made["from"], made["commit"]) == ("the night before", "old")
    assert made["errors"] == ["no network"]


@pytest.mark.parametrize("how", SPOILED)
def test_a_set_that_is_not_whole_is_not_used(
    how: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _mirror(monkeypatch, "no network")
    old = _tables(tmp_path / "old", "old")
    _spoil(old, how)
    made = ev.tonight(tmp_path / "out", old)
    assert made["from"] is None and len(made["errors"]) == 2
    assert not (tmp_path / "out").exists()


def test_a_stalled_fetch_ends_with_its_children(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    child = tmp_path / "child"
    code = (
        "import subprocess,sys,time;"
        "p=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)']);"
        f"open({str(child)!r},'w').write(str(p.pid));time.sleep(60)"
    )
    real = subprocess.Popen
    monkeypatch.setattr(
        ev.subprocess, "Popen", lambda _, **k: real([sys.executable, "-c", code], **k)
    )
    monkeypatch.setattr(ev, "LIMIT", 3.0)
    assert "longer than 3 seconds" in ev.tonight(tmp_path / "out", None)["errors"][0]
    for _ in range(50):
        try:
            os.kill(int(child.read_text()), 0)
        except ProcessLookupError:
            return
        time.sleep(0.1)
    pytest.fail("the child still runs")


def _night(folder: Path, evidence: dict[str, Any] | None) -> Path:
    (folder / "steps").mkdir(parents=True)
    checks = {} if evidence is None else {"evidence": evidence}
    (folder / "steps/season.json").write_text(json.dumps({"checks": checks}))
    return folder


@pytest.mark.parametrize("evidence", [None, {"from": None, "errors": ["no network"]}])
def test_a_v3r4_night_is_replayed_without_evidence(
    evidence: dict[str, Any] | None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ev, "_run", lambda _: pytest.fail("it asked the mirror"))
    assert ev.replayed(tmp_path / "out", _night(tmp_path / "n", evidence))["from"] is None
    assert ev.replayed(tmp_path / "out", tmp_path / "no-run")["from"] is None


def test_a_v3r5_night_is_replayed_with_its_own_evidence(tmp_path: Path) -> None:
    about = ev.check(_tables(tmp_path / "n/evidence", "that night"))
    night = _night(tmp_path / "n", {"from": "mirror", **about})
    assert ev.replayed(tmp_path / "out", night)["commit"] == "that night"


@pytest.mark.parametrize("how", (*SPOILED[:3], "replaced"))
def test_a_replay_refuses_other_evidence(how: str, tmp_path: Path) -> None:
    tables = _tables(tmp_path / "n/evidence", "that night")
    night = _night(tmp_path / "n", {"from": "mirror", **ev.check(tables)})
    if how == "replaced":
        for path in tables.iterdir():
            path.unlink()
        tables.rmdir()
        _tables(tables, "another")
    else:
        _spoil(tables, how)
    with pytest.raises(ev.EvidenceError):
        ev.replayed(tmp_path / "out", night)


@pytest.mark.parametrize("replay", [True, False])
def test_the_season_step_asks_the_mirror_only_for_a_new_night(
    replay: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[Any] = []

    class Done(Exception):
        pass

    def build(*given: Any) -> None:
        asked.append(given[-1])
        raise Done

    monkeypatch.setattr(ev, "tonight", lambda *a: asked.append(a) or {"from": "mirror"})
    monkeypatch.setattr(ev, "replayed", lambda *a: asked.append(a) or {"from": None})
    monkeypatch.setattr(steps, "copy", lambda *_: None)
    monkeypatch.setattr(steps.sdv_live, "capture", lambda *_: None)
    monkeypatch.setattr(steps.live_slate, "scheduled", lambda *_: True)
    monkeypatch.setattr(steps, "missing_games", lambda *_: {})
    monkeypatch.setattr(steps, "newest_movement", lambda *_: (tmp_path, datetime.now(UTC)))
    monkeypatch.setattr(extension, "build", build)
    night, before = tmp_path / "night", tmp_path / "before"
    arguments = argparse.Namespace(
        day=date(2026, 12, 25), now=datetime.now(UTC), folder=tmp_path / "new",
        capture=night / "capture" if replay else None, previous=before / "season",
        allow_missing=[], accept_stale_movements=True,
    )  # fmt: skip
    with pytest.raises(Done):
        steps.season(SimpleNamespace(movements=None, main=None, panel=None), arguments)  # type: ignore[arg-type]
    new = tmp_path / "new/evidence"
    assert asked == ([(new, night), None] if replay else [(new, before / "evidence"), new])


def test_pruning_keeps_the_evidence() -> None:
    assert "evidence" in prune.SMALL and "evidence" not in prune.LARGE


@pytest.mark.parametrize(("evidence", "source"), [(None, "v3r4"), (Path("e"), "v3r5")])
def test_the_build_takes_v3r5_only_with_evidence(
    evidence: Path | None, source: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: dict[str, Any] = {}
    out = tmp_path / extension.PILOT
    out.mkdir(parents=True)
    (out / "manifest.json").write_text("{}")

    def build(*_: Any, **options: Any) -> dict[str, Any]:
        asked.update(options)
        return {"coverage": {}, "quarantine_reasons": {}}

    monkeypatch.setattr(extension.sdv_live, "admit", lambda *_: None)
    monkeypatch.setattr(extension.pilot, "build_pilot", build)
    monkeypatch.setattr(extension.rapm_rows, "build_rows", lambda *_, **__: None)
    monkeypatch.setattr(extension, "check_recovered_build", lambda *_, **__: {"fine": 0})
    made = extension._possessions(tmp_path, "0" * 40, evidence)
    assert (made["event_source"], asked["event_source"]) == (source, source)
    assert asked["recovery"] == evidence


def test_possessions_checks_use_recovered_build_verifier(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[tuple[Path, Path, Path | None, bool]] = []
    out = tmp_path / extension.PILOT
    out.mkdir(parents=True)
    (out / "manifest.json").write_text("{}")

    def fake_check(
        output: Path, snapshot: Path, tables: Path | None = None, *, conditional: bool = False
    ) -> dict[str, int]:
        seen.append((output, snapshot, tables, conditional))
        return {"fine": 0}

    monkeypatch.setattr(extension.sdv_live, "admit", lambda *_: None)
    monkeypatch.setattr(
        extension.pilot,
        "build_pilot",
        lambda *_, **__: {"coverage": {}, "quarantine_reasons": {}},
    )
    monkeypatch.setattr(extension.rapm_rows, "build_rows", lambda *_, **__: None)
    monkeypatch.setattr(extension, "check_recovered_build", fake_check)
    ev = tmp_path / "evidence"
    extension._possessions(tmp_path, "0" * 40, ev)
    assert seen == [(out, tmp_path / extension.SNAPSHOT, ev, True)]
