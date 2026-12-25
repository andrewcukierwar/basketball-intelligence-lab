"""This season's official evidence for the ``v3r5`` build, fetched each night (#933).

``python -m bil.data.season_evidence FOLDER`` reads four endpoints of the SportsDataverse mirror
(:mod:`bil.data.stats_mirror`, CC-BY-4.0) and leaves their tables in ``FOLDER/tables``. Only GitHub
is contacted. :func:`tonight` runs it with a time limit. When that fails, the last night's tables
serve again: they lack the newest games only. :func:`replayed` asks nobody.

A set of tables counts only whole: every file matches its manifest, and all come from one commit.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from bil.data import sdv_live, stats_mirror
from bil.data.pilot_sources import sha256_file

TABLES = ("line_score", "period_start", "box", "rotation")
SEASON = sdv_live.YEAR + 1  # the mirror names a season by its last year
LIMIT = 300.0  # seconds; it takes about ten


class EvidenceError(ValueError):
    """A set of tables that is not whole, or not the one a night used."""


def fetch(folder: Path) -> None:
    clone = folder / "clone"
    stats_mirror.fetch(clone, [f"{stats_mirror.TABLES[t][0]}/{SEASON}" for t in TABLES])
    for table in TABLES:
        stats_mirror.build(clone, table, folder / "tables", [SEASON])


def check(tables: Path) -> dict[str, Any]:
    """The commit and file hashes of a whole set."""
    hashes, commits = {}, set()
    try:
        for table in TABLES:
            manifest = json.loads((tables / f"{table}.manifest.json").read_text())
            hashes[table] = sha256_file(tables / f"{table}.parquet")
            if hashes[table] != manifest["output_sha256"]:
                raise EvidenceError(f"{table} differs from its manifest")
            commits.add(manifest["commit"])
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise EvidenceError(f"no whole evidence in {tables}: {error}") from error
    if len(commits) != 1:
        raise EvidenceError(f"the evidence in {tables} mixes {len(commits)} commits")
    return {"commit": commits.pop(), "sha256": hashes}


def _run(folder: Path) -> None:
    """:func:`fetch` in a process group of its own, so that a stalled git ends with it."""
    with (folder / "said.txt").open("w+") as said:
        process = subprocess.Popen(
            [sys.executable, "-m", "bil.data.season_evidence", str(folder)],
            stdin=subprocess.DEVNULL, stdout=said, stderr=said, start_new_session=True,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
        )  # fmt: skip
        try:
            code = process.wait(LIMIT)
        except subprocess.TimeoutExpired:
            raise EvidenceError(f"the mirror took longer than {LIMIT:.0f} seconds") from None
        finally:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):  # macOS says the latter of a dead group
                pass
            process.wait()
        if code:
            said.seek(0)
            raise EvidenceError(said.read().strip()[-300:] or f"exit {code}")


def tonight(out: Path, previous: Path | None) -> dict[str, Any]:
    """Tables in ``out``: from the mirror, or else those of ``previous``. ``from`` is None and
    ``out`` is not made when neither is whole."""
    errors = []
    with TemporaryDirectory(ignore_cleanup_errors=True) as temp:
        for source, tables in (("mirror", Path(temp) / "tables"), ("the night before", previous)):
            if tables is None:
                continue
            try:
                if source == "mirror":
                    _run(Path(temp))
                about = check(tables)
            except (EvidenceError, OSError) as error:
                errors.append(str(error))
                continue
            _keep(tables, out, about)
            return {"from": source, **about, "errors": errors}
    return {"from": None, "errors": errors}


def replayed(out: Path, night: Path) -> dict[str, Any]:
    """The evidence of the run ``night`` again, as its receipt records it, or none if it had none."""
    receipt = night / "steps/season.json"
    held = json.loads(receipt.read_text())["checks"].get("evidence") if receipt.is_file() else None
    if held is None or held["from"] is None:
        return {"from": None, "errors": []}
    about = check(night / "evidence")
    if (about["sha256"], about["commit"]) != (held["sha256"], held["commit"]):
        raise EvidenceError(f"the evidence of {night.name} changed after it was used")
    _keep(night / "evidence", out, about)
    return {"from": "the night itself", **about, "errors": []}


def _keep(tables: Path, out: Path, about: dict[str, Any]) -> None:
    out.mkdir()
    for table in TABLES:
        for name in (f"{table}.parquet", f"{table}.manifest.json"):
            shutil.copyfile(tables / name, out / name)
    if check(out) != about:
        raise EvidenceError(f"the copy in {out} is not whole")


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("folder", type=Path)
    fetch(parser.parse_args().folder)


if __name__ == "__main__":
    main()
