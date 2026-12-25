"""The nightly fetch of the mirror's evidence (#933)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from bil.data import season_evidence as ev
from bil.data import season_extension as extension


def _tables(folder: Path, commit: str) -> Path:
    folder.mkdir(parents=True)
    for table in ev.TABLES:
        (folder / f"{table}.parquet").write_bytes(b"x")
        (folder / f"{table}.manifest.json").write_text(json.dumps({"commit": commit}))
    return folder


def _answer(monkeypatch: pytest.MonkeyPatch, code: int, tables: int = 4) -> None:
    def run(command: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        out = Path(command[-1])
        _tables(out, "new")
        for table in ev.TABLES[tables:]:
            (out / f"{table}.parquet").unlink()
        return subprocess.CompletedProcess(command, code, "", "no network" if code else "")

    monkeypatch.setattr(ev.subprocess, "run", run)


def test_tonights_tables_come_first(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _answer(monkeypatch, 0)
    made = ev.refresh(tmp_path / "out", _tables(tmp_path / "old", "old"))
    assert made == {"from": "mirror", "commit": "new", "error": None}


@pytest.mark.parametrize(("code", "tables"), [(1, 4), (0, 3)])
def test_a_failed_or_partial_fetch_uses_the_night_before(
    code: int, tables: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _answer(monkeypatch, code, tables)
    made = ev.refresh(tmp_path / "out", _tables(tmp_path / "old", "old"))
    assert (made["from"], made["commit"]) == ("the night before", "old")
    assert ev.whole(tmp_path / "out")


def test_a_fetch_that_hangs_leaves_nothing_behind(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def run(command: list[str], **limits: Any) -> None:
        Path(command[-1]).mkdir()
        raise subprocess.TimeoutExpired(command, limits["timeout"])

    monkeypatch.setattr(ev.subprocess, "run", run)
    made = ev.refresh(tmp_path / "out", tmp_path / "none")
    assert made["from"] is None and "timed out" in made["error"]
    assert not (tmp_path / "out").exists()


def test_a_replayed_night_reads_its_own_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ev.subprocess, "run", lambda *_, **__: pytest.fail("it asked the mirror"))
    made = ev.refresh(tmp_path / "out", None, _tables(tmp_path / "given", "that night"))
    assert (made["from"], made["commit"]) == ("the given night", "that night")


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
    monkeypatch.setattr(extension.pilot_check, "check_build", lambda *_, **__: {"fine": 0})
    made = extension._possessions(tmp_path, "0" * 40, evidence)
    assert (made["event_source"], asked["event_source"], asked["recovery"]) == (source, source, evidence)  # noqa: E501  # fmt: skip
