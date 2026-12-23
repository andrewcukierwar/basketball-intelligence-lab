"""Remove the large files of old runs, so that the disk does not fill up (#907, ADR-0115).

The runner calls this after each finished nightly build. The last ``KEEP`` days with a full build
stay whole, or ``KEEP_IF_FULL`` when the disk is short of room. From an older run only what can be
made again goes. Everything that proves or repeats a forecast stays for good:

* ``exports/``: the sealed forecasts, their manifests and signatures. Nothing here touches it.
* ``done.json``, which ties a run to its export, and all receipts, settings and logs;
* the download, transactions page and injury reports the run used, so a night can be replayed.

A run whose export is missing or changed stays whole, because only the run could make it again.
Of the site's old editions, the last one of each day stays.

    python -m bil.live.prune --live OUTPUT      # lists what would go; removes nothing
"""

from __future__ import annotations

import argparse
import json
import shutil
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path

from bil.data.pilot_sources import sha256_file
from bil.live import export

KEEP, KEEP_IF_FULL = 14, 7  # days with a full nightly build
FOLDERS = frozenset({"capture", "inputs", "logs", "steps"})
FILES = frozenset(
    {"run.json", "config.json", "done.json", "failed.json", "waiting.json", "pruned.json"}
)


@dataclass
class Plan:
    """What may go. ``remove`` lists each old run's large files and folders."""

    before: str | None = None  # days before this one are old
    remove: dict[Path, list[Path]] = field(default_factory=dict)
    editions: list[Path] = field(default_factory=list)
    damaged: list[str] = field(default_factory=list)


def _days(root: Path) -> Iterator[tuple[str, Path]]:
    for folder in sorted((root / "runs").glob("*-*-*")):
        try:
            day = date.fromisoformat(folder.name).isoformat()
        except ValueError:
            continue
        if folder.is_dir() and not folder.is_symlink():
            yield day, folder


def _made(run: Path) -> dict[str, str] | None:
    """The export that a finished run recorded."""
    try:
        made: dict[str, str] | None = json.loads((run / "done.json").read_text())["export"]
        return made
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _intact(root: Path, run: Path) -> bool:
    """Whether a run's export is still what it was. A run that did not finish has none to lose."""
    if not (run / "done.json").exists():
        return True
    try:
        made = json.loads((run / "done.json").read_text())["export"]
        if made is None:  # a day without games
            return True
        day, name = Path(made["folder"]).parts[
            -2:
        ]  # its place under ``root``, as the site reads it
        folder = root / "exports" / day / name
        if sha256_file(folder / "manifest.json") != made["manifest_sha256"]:
            return False
        export.verify(folder)
    except (OSError, ValueError, KeyError, TypeError):
        return False
    return True


def _large(run: Path) -> list[Path]:
    return sorted(
        p for p in run.iterdir()
        if p.name not in FOLDERS | FILES and not p.name.endswith("-receipt.json")
    )  # fmt: skip


def _editions(root: Path, before: str) -> list[Path]:
    """Old site folders, without the last of each day and the one on show."""
    try:
        shown = json.loads((root / "site/latest.json").read_text())["folder"]
    except (OSError, ValueError, KeyError, TypeError):
        return []
    days: dict[str, list[Path]] = {}
    for folder in sorted((root / "site").glob("2*T*Z")):
        try:
            day = date.fromisoformat(json.loads((folder / "edition.json").read_text())["day"])
        except (OSError, ValueError, KeyError, TypeError):
            continue  # not something this knows
        days.setdefault(day.isoformat(), []).append(folder)
    return [
        f for day, held in days.items() if day < before
        for f in held[:-1] if f.name != shown and not f.is_symlink()
    ]  # fmt: skip


def plan(root: Path, keep: int) -> Plan:
    if keep < 1:
        raise ValueError("keep at least one day")
    days = list(_days(root))
    full = [day for day, folder in days if any(_made(r) for r in folder.glob("nightly-*"))]
    if len(full) <= keep:
        return Plan()
    out = Plan(before=full[-keep])
    # Usually today. It can be an old day if someone put an earlier export back.
    pointer = root / "latest.json"
    served = json.loads(pointer.read_text())["day"] if pointer.exists() else None
    for day, folder in days:
        if day >= full[-keep] or day == served:
            continue
        for run in sorted([*folder.glob("nightly-*"), *folder.glob("refresh-*")]):
            if run.is_symlink() or not run.is_dir() or not (large := _large(run)):
                continue
            if _intact(root, run):
                out.remove[run] = large
            else:
                out.damaged.append(run.name)
    out.editions = _editions(root, full[-keep])
    return out


def _delete(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink()


def prune(root: Path, keep: int) -> Plan:
    """Carry out the plan. Ask only while holding the runner's lock. One cut off goes on later."""
    made = plan(root, keep)
    for run, large in made.remove.items():
        marker = run / "pruned.json"
        if not marker.exists():  # written first, so nobody mistakes the run for a whole one
            marker.write_text(json.dumps({
                "at": datetime.now(UTC).isoformat(timespec="seconds"), "days_kept": keep,
                "removed": [p.name for p in large],
            }, indent=1) + "\n")  # fmt: skip
        for path in large:
            _delete(path)
    for folder in made.editions:
        _delete(folder)
    return made


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", type=Path, required=True, help="the nightly runner's output")
    parser.add_argument("--keep", type=int, default=KEEP, help="days with a full build")
    a = parser.parse_args()
    made = plan(a.live, a.keep)
    for run, large in made.remove.items():
        print(f"{run.relative_to(a.live)}: {', '.join(p.name for p in large)}")
    for folder in made.editions:
        print(folder.relative_to(a.live))
    for name in made.damaged:
        print(f"{name}: kept, because its export is missing or changed")
    print(
        f"{len(made.remove)} old runs and {len(made.editions)} old site editions. Nothing was removed."
    )  # noqa: E501


if __name__ == "__main__":
    main()
