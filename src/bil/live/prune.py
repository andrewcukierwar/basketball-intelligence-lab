"""Remove the large files of old runs, so that the disk does not fill up (#907, ADR-0115).

The runner calls this after each finished nightly build. The last ``KEEP`` days with a whole build
stay, or ``KEEP_IF_FULL`` when the disk is short of room. From an older run only ``LARGE`` goes:
named files that the run can make again. Everything else stays for good, above all

* ``exports/``: the sealed forecasts, their manifests and signatures. Nothing here touches it.
* ``done.json``, which ties a run to its export, and all receipts, settings and logs;
* the download, transactions page and injury reports the run used, so a night can be replayed.

In doubt a run stays: a folder that the runner did not make, and the whole day of a run whose export
is missing or changed, because only the run and its night could make it again. The day on show stays
too. Of the site's old editions, the last one of each day stays.

    python -m bil.live.prune --live OUTPUT      # lists what would go; removes nothing
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from bil.data.pilot_sources import sha256_file
from bil.live import export

KEEP, KEEP_IF_FULL = 14, 7  # days with a whole nightly build
#: What a run can make again from what stays. A new large file must be added here to be removed.
LARGE = frozenset({
    "asked.pkl", "attribution.parquet", "day.pkl", "debuts.parquet", "filter.pkl", "impact.json",
    "inplay.json", "isolated", "joint.json", "kept.pkl", "learned.pkl", "no-environment",
    "outlook.json", "parts.parquet", "played.pkl", "playout.json", "prepared.pkl", "props.pkl",
    "ratings.parquet", "roster.json", "rows.npz", "season", "shared.pkl", "suite.pkl",
    "totals.json", "usage.json", "v10.json", "whatif.json",
})  # fmt: skip
#: What stays, apart from receipts. Any other name is reported and stays too.
SMALL = frozenset({
    "capture", "inputs", "logs", "steps", "run.json", "config.json", "done.json", "done.new",
    "failed.json", "waiting.json", "pruned.json",
})  # fmt: skip
NAME = re.compile(r"(nightly|refresh)-(\d{8}T\d{6}Z)")
EDITION = re.compile(r"\d{8}T\d{6}Z")
GOING = ".pruned-"  # an edition gets this prefix first, so half of one is never left on the site
UNREADABLE = (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError)


class PruneError(RuntimeError):
    pass


@dataclass
class Plan:
    """What may go. ``remove`` lists each old run's large files and folders."""

    before: str | None = None  # days before this one are old
    remove: dict[Path, list[Path]] = field(default_factory=dict)
    editions: list[Path] = field(default_factory=list)
    damaged: list[str] = field(default_factory=list)
    unknown: set[str] = field(default_factory=set)  # names in old runs that are in neither list


def _json(path: Path) -> Any:
    return json.loads(path.read_text())


def pruned(run: Path) -> bool:
    return os.path.lexists(run / "pruned.json")


def _real(folder: Path) -> bool:
    return folder.is_dir() and not folder.is_symlink()


def _days(root: Path) -> Iterator[tuple[str, Path]]:
    for folder in sorted((root / "runs").glob("*-*-*")):
        try:
            day = date.fromisoformat(folder.name).isoformat()
        except ValueError:
            continue
        if _real(folder) and day == folder.name:
            yield day, folder


def _ours(run: Path) -> bool:
    """Whether the runner made this folder: its name, day and clock agree with its record."""
    name = NAME.fullmatch(run.name)
    if not name or not _real(run) or (run / "pruned.json").is_symlink():
        return False
    try:
        record = _json(run / "run.json")
        stamp = datetime.fromisoformat(record["now"]).astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
        return bool((record["kind"], record["day"], stamp) == (name[1], run.parent.name, name[2]))
    except UNREADABLE:
        return False


def _export(root: Path, run: Path) -> Path:
    kind, stamp = run.name.split("-")
    return root / "exports" / run.parent.name / f"{stamp}-{kind}"


def _sealed(root: Path, run: Path) -> dict[str, Any] | None:
    """The manifest of a finished run's export, if every file is still what it was."""
    try:
        made = _json(run / "done.json")["export"]
        folder = _export(root, run)
        if folder.parts[-2:] != Path(made["folder"]).parts[-2:]:
            return None
        if sha256_file(folder / "manifest.json") != made["manifest_sha256"]:
            return None
        return export.verify(folder)
    except (*UNREADABLE, export.ExportError):
        return None


def _intact(root: Path, run: Path) -> bool:
    """Whether a run's export is safe, or it never made one. One cut off at the very end may have."""
    if not os.path.lexists(run / "done.json"):
        traces = [run / "done.new", run / "steps/export.json"]
        if NAME.fullmatch(run.name):
            traces.append(_export(root, run))
        return not any(map(os.path.lexists, traces))
    try:
        record = _json(run / "done.json")
        if record["export"] is None and record["no_games"] is True:
            return True
    except UNREADABLE:
        return False
    return _sealed(root, run) is not None


def _whole(root: Path, run: Path) -> bool:
    """Whether a night still has its export and every file as its receipts list them."""
    if pruned(run) or not _ours(run) or (manifest := _sealed(root, run)) is None:
        return False
    try:
        if not manifest["steps"]:
            return False
        for step, digest in manifest["steps"].items():
            receipt = run / f"steps/{step}.json"
            if sha256_file(receipt) != digest:
                return False
            if any(sha256_file(run / k) != v for k, v in _json(receipt)["files"].items()):
                return False
    except UNREADABLE:
        return False
    return True


def _on_show(root: Path) -> set[str]:
    """The days that the served export needs. It can be an old one that someone put back."""
    if not (root / "latest.json").exists():
        return set()
    try:
        pointer = _json(root / "latest.json")
        folder = (root / pointer["folder"]).resolve()
        if folder.parents[1] != root / "exports":
            raise PruneError("latest.json names a folder outside the exports")
        if sha256_file(folder / "manifest.json") != pointer["manifest_sha256"]:
            raise PruneError("latest.json does not match its export")
        return {pointer["day"], folder.parent.name, export.verify(folder)["day"]}
    except (*UNREADABLE, export.ExportError) as error:
        raise PruneError(f"the export on show cannot be read: {error}") from None


def _editions(root: Path, before: str) -> list[Path]:
    """Old site folders, without the last of each day and the one on show."""
    try:
        shown = _json(root / "site/latest.json")["folder"]
    except UNREADABLE:
        return []
    days: dict[str, list[Path]] = {}
    for folder in sorted((root / "site").glob("2*T*Z")):
        try:
            day = date.fromisoformat(_json(folder / "edition.json")["day"])
        except UNREADABLE:
            continue  # not something this knows
        if EDITION.fullmatch(folder.name) and _real(folder):
            days.setdefault(day.isoformat(), []).append(folder)
    return [f for day, held in days.items() if day < before
            for f in held[:-1] if f.name != shown]  # fmt: skip


def plan(root: Path, keep: int) -> Plan:
    if keep < 1:
        raise ValueError("keep at least one day")
    root = root.resolve()
    for name in ("runs", "site", "exports"):
        if (root / name).is_symlink():  # what lies behind it is not this job's
            raise PruneError(f"{name} is a link")

    def stop(error: OSError) -> None:
        raise PruneError(f"the exports cannot be read: {error}")

    for above, folders, names in os.walk(root / "exports", onerror=stop):
        for path in (Path(above, name) for name in (*folders, *names)):
            if path.is_symlink():  # the export may really lie inside a run
                raise PruneError(f"{path.relative_to(root)} is a link")
    days, whole = list(_days(root)), []
    for day, folder in reversed(days):  # the newest first; older ones need no check
        if any(_whole(root, r) for r in folder.glob("nightly-*")):
            whole.append(day)
        if len(whole) == keep:
            break
    if len(whole) < keep:
        return Plan()
    out, shown = Plan(before=whole[-1]), _on_show(root)
    for day, folder in days:
        if day >= whole[-1] or day in shown:
            continue
        found = sorted([*folder.glob("nightly-*"), *folder.glob("refresh-*")])
        left = [r for r in found if _ours(r) and any(p.name in LARGE for p in r.iterdir())]
        bad = [r for r in found if not _intact(root, r)]
        out.damaged += [r.name for r in bad if r in left]
        if bad:  # making an export again takes the day's night as well
            continue
        for run in left:
            out.remove[run] = sorted(p for p in run.iterdir() if p.name in LARGE)
            out.unknown |= {p.name for p in run.iterdir()
                            if p.name not in LARGE | SMALL and not p.name.endswith("-receipt.json")}  # noqa: E501  # fmt: skip
    cut_off = [p for p in sorted((root / "site").glob(f"{GOING}*"))
               if EDITION.fullmatch(p.name.removeprefix(GOING)) and _real(p)]  # fmt: skip
    out.editions = [*cut_off, *_editions(root, whole[-1])]
    return out


def _delete(path: Path) -> None:
    if path.parent.resolve() != path.parent:
        raise PruneError(f"{path} is behind a link")
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)  # removes links inside and never follows them
    else:
        path.unlink()


def prune(root: Path, keep: int) -> Plan:
    """Carry out the plan. Ask only while holding the runner's lock. One cut off goes on later."""
    root = root.resolve()
    made = plan(root, keep)
    for run, large in made.remove.items():
        if not pruned(run):  # written first, so nobody mistakes the run for a whole one
            with (run / "pruned.json").open("x") as stream:
                stream.write(json.dumps({
                    "at": datetime.now(UTC).isoformat(timespec="seconds"), "days_kept": keep,
                    "removed": [p.name for p in large],
                }, indent=1) + "\n")  # fmt: skip
        for path in large:
            _delete(path)
    for folder in made.editions:
        going = folder
        if not folder.name.startswith(GOING):
            going = folder.with_name(GOING + folder.name)
            os.rename(folder, going)
        _delete(going)
    return made


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", type=Path, required=True, help="the nightly runner's output")
    parser.add_argument("--keep", type=int, default=KEEP, help="days with a whole build")
    a = parser.parse_args()
    root = a.live.resolve()
    made = plan(root, a.keep)
    for run, large in made.remove.items():
        print(f"{run.relative_to(root)}: {', '.join(p.name for p in large)}")
    for folder in made.editions:
        print(folder.relative_to(root))
    for name in made.damaged:
        print(f"{name}: kept with its day, because its export is missing or changed")
    if made.unknown:
        print(
            f"kept, because the list of large files lacks them: {', '.join(sorted(made.unknown))}"
        )
    print(f"{len(made.remove)} old runs and {len(made.editions)} old site editions. "
          "Nothing was removed.")  # fmt: skip


if __name__ == "__main__":
    main()
