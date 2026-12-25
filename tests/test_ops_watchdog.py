"""The live-job watchdog (#931), without launchd or any live folder."""

from __future__ import annotations

import importlib.util
import json
import os
import plistlib
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

SCRIPT = Path(__file__).parents[1] / "scripts/ops_watchdog.py"
spec = importlib.util.spec_from_file_location("ops_watchdog", SCRIPT)
assert spec is not None and spec.loader is not None
watchdog: Any = importlib.util.module_from_spec(spec)
spec.loader.exec_module(watchdog)

NOW = datetime(2026, 12, 24, 19, 30)  # a Thursday
LABEL = watchdog.PREFIX + "job"


def test_schedules_give_the_latest_start() -> None:
    due = watchdog.last_due
    assert due({"StartInterval": 600}, NOW) == NOW - timedelta(minutes=10)
    assert due({"StartCalendarInterval": {"Minute": 35}}, NOW) == datetime(2026, 12, 24, 18, 35)
    twice = {"StartCalendarInterval": [{"Hour": 11, "Minute": 0}, {"Hour": 16, "Minute": 30}]}
    assert due(twice, NOW) == datetime(2026, 12, 24, 16, 30)
    monday = {"StartCalendarInterval": {"Weekday": 1, "Hour": 15, "Minute": 35}}
    assert due(monday, NOW) == datetime(2026, 12, 21, 15, 35)
    for sunday in (0, 7):
        slot = {"StartCalendarInterval": {"Weekday": sunday, "Hour": 0, "Minute": 0}}
        assert due(slot, NOW) == datetime(2026, 12, 20)
    assert due({"StartCalendarInterval": {"Month": 1, "Day": 5}}, NOW) is None
    assert due({"RunAtLoad": True}, NOW) is None


def job(tmp_path: Path, *arguments: str, age: float = 5, **more: Any) -> dict[str, Any]:
    """A job due every ten minutes that last wrote ``age`` minutes ago."""
    out, err = tmp_path / "out.log", tmp_path / "err.log"
    out.write_text("done\n")
    err.touch()
    at = (NOW - timedelta(minutes=age)).timestamp()
    os.utime(out, (at, at))
    return {
        "Label": LABEL, "ProgramArguments": [sys.executable, *arguments], "StartInterval": 600,
        "StandardOutPath": str(out), "StandardErrorPath": str(err), **more,
    }  # fmt: skip


def problems(plist: dict[str, Any], loaded: dict[str, int] | None = None, **before: Any) -> str:
    found = watchdog.check_job(LABEL, plist, {LABEL: 0} if loaded is None else loaded, before, NOW)
    return "; ".join(found[1])


def test_a_healthy_job_has_no_problem(tmp_path: Path) -> None:
    assert problems(job(tmp_path), stderr_bytes=0) == ""


def test_each_way_to_fail_is_named(tmp_path: Path) -> None:
    good = job(tmp_path)
    assert problems(good, {}) == "is not loaded"
    assert "status 1" in problems(good, {LABEL: 1})
    assert "missing" in problems({**good, "ProgramArguments": ["/no/such/python"]})
    assert "has written nothing since Dec 24 15:30" in problems(job(tmp_path, age=240))
    # An old error is not news; a longer error file is, and its last line is shown.
    Path(good["StandardErrorPath"]).write_text("old\nModuleNotFoundError: numpy\n")
    assert "ModuleNotFoundError: numpy" in problems(job(tmp_path), stderr_bytes=4)
    assert problems(job(tmp_path), stderr_bytes=10_000) == ""


def test_dates_in_the_arguments_are_respected(tmp_path: Path) -> None:
    ended = job(tmp_path, "--until", "2026-12-13", age=99_999)
    assert problems(ended) == "is still loaded, but ended on 2026-12-13"
    assert problems(ended, {}) == ""
    assert problems(job(tmp_path, "--start", "2026-12-31", "--end", "2027-01-14", age=9999)) == ""


def test_launchctl_listing_keeps_only_this_projects_jobs() -> None:
    listing = f"PID\tStatus\tLabel\n-\t0\t{LABEL}\n12\t-9\t{LABEL}2\n-\t0\tcom.apple.x\n"
    assert watchdog.loaded_jobs(listing) == {LABEL: 0, LABEL + "2": -9}


def night(runs: Path, day: str, accepted: int, missing: int = 0) -> None:
    folder = runs / day / f"nightly-{day.replace('-', '')}T130806Z"
    (folder / "season").mkdir(parents=True)
    (folder / "done.json").write_text("{}")
    summary = {
        "possessions": {"coverage": {"regular": {"accepted": accepted, "expected": 100}}},
        "matchups": {"observed": 100 - missing, "missing": missing},
    }
    (folder / "season/extension.json").write_text(json.dumps({"summary": summary}))


def test_the_live_season_is_judged_by_its_newest_night(tmp_path: Path) -> None:
    assert watchdog.check_live(tmp_path, NOW)[1] == ["the live season has no finished night"]
    night(tmp_path, "2026-12-22", 99)
    assert watchdog.check_live(tmp_path, NOW)[1] == ["the last finished night is 2026-12-22"]
    night(tmp_path, "2026-12-24", 86, missing=2)
    found = "; ".join(watchdog.check_live(tmp_path, NOW)[1])
    assert "86.0%" in found and "2.0% of player-games" in found


@pytest.mark.skipif(sys.platform != "darwin", reason="plutil is part of macOS")
def test_alerts_come_on_change_and_once_a_day(tmp_path: Path) -> None:
    agents, state = tmp_path / "agents", tmp_path / "state"
    agents.mkdir()
    (agents / f"{LABEL}.plist").write_bytes(plistlib.dumps(job(tmp_path)))
    (agents / f"{watchdog.PREFIX}broken.plist").write_text("not a plist {")
    listing = f"PID\tStatus\tLabel\n-\t1\t{LABEL}\n"

    def check(text: str, now: datetime = NOW) -> str | None:
        return watchdog.run(state, agents, text, now)[1]

    first = check(listing)
    assert first is not None and "status 1" in first and "broken" in first
    assert check(listing) is None
    assert check(listing, NOW + timedelta(days=1)) is not None
    (agents / f"{watchdog.PREFIX}broken.plist").unlink()
    fine = check(listing.replace("\t1\t", "\t0\t"))
    assert fine == "All live jobs are healthy again."
    assert len((state / "alerts.log").read_text().splitlines()) == 3
