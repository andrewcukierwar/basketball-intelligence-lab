"""This season's official evidence for the ``v3r5`` build, fetched each night (#933).

``python -m bil.data.season_evidence OUT`` reads four endpoints of the SportsDataverse mirror
(:mod:`bil.data.stats_mirror`, CC-BY-4.0) and leaves their tables in ``OUT``. Only GitHub is
contacted. :func:`refresh` runs it in a process of its own with a time limit. When that fails, the
last night's tables serve again: they lack the newest games only.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from bil.data import sdv_live, stats_mirror

TABLES = ("line_score", "period_start", "box", "rotation")
SEASON = sdv_live.YEAR + 1  # the mirror names a season by its last year
LIMIT = 300  # seconds; it takes about ten


def fetch(out: Path) -> None:
    with TemporaryDirectory() as temp:
        clone = Path(temp) / "clone"
        stats_mirror.fetch(clone, [f"{stats_mirror.TABLES[t][0]}/{SEASON}" for t in TABLES])
        for table in TABLES:
            stats_mirror.build(clone, table, out, [SEASON])


def whole(tables: Path) -> bool:
    """Whether every table is there, with its manifest."""
    return all((tables / f"{t}{end}").is_file() for t in TABLES for end in (".parquet", ".manifest.json"))  # noqa: E501  # fmt: skip


def refresh(out: Path, previous: Path | None, given: Path | None = None) -> dict[str, Any]:
    """Tables in ``out``: tonight's, or a copy of ``previous``. ``from`` is None without either.

    ``given`` are the tables of the night whose download is used again. They come first.
    """
    if given is not None and whole(given):
        shutil.copytree(given, out)
        return _record(out, "the given night")
    said = None
    try:
        done = subprocess.run(
            [sys.executable, "-m", "bil.data.season_evidence", str(out)],
            capture_output=True, text=True, timeout=LIMIT, check=False,
        )  # fmt: skip
        if done.returncode:
            said = done.stderr.strip()[-300:] or f"exit {done.returncode}"
    except (OSError, subprocess.SubprocessError) as error:
        said = str(error)
    if said is None and whole(out):
        source = "mirror"
    else:
        shutil.rmtree(out, ignore_errors=True)  # a half-made set must not be read
        if previous is None or not whole(previous):
            return {"from": None, "error": said}
        shutil.copytree(previous, out)
        source = "the night before"
    return _record(out, source, said)


def _record(out: Path, source: str, error: str | None = None) -> dict[str, Any]:
    commit = json.loads((out / "box.manifest.json").read_text())["commit"]
    return {"from": source, "commit": commit, "error": error}


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("out", type=Path)
    fetch(parser.parse_args().out)


if __name__ == "__main__":
    main()
