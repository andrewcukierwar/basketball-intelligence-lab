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


def job(tmp_path: Path, *arguments: str, **more: Any) -> dict[str, Any]:
    """A job due every ten minutes."""
    out, err = tmp_path / "out.log", tmp_path / "err.log"
    out.write_text("done\n")
    err.touch()
    return {
        "Label": LABEL, "ProgramArguments": [sys.executable, *arguments], "StartInterval": 600,
        "StandardOutPath": str(out), "StandardErrorPath": str(err), **more,
    }  # fmt: skip


def problems(plist: dict[str, Any], loaded: dict[str, int] | None = None, **before: Any) -> str:
    """What the watchdog says of a job that launchd has started nine times."""
    jobs = {LABEL: 0} if loaded is None else loaded
    before = {"runs": 3, "runs_since": "2026-12-24T14:30:00", **before}
    return "; ".join(watchdog.check_job(LABEL, plist, jobs, before, NOW, 9)[1])


def test_a_healthy_job_has_no_problem_even_if_it_prints_nothing(tmp_path: Path) -> None:
    quiet = job(tmp_path)
    os.utime(quiet["StandardOutPath"], (0, 0))
    assert problems(quiet) == ""


def test_each_way_to_fail_is_named(tmp_path: Path) -> None:
    good = job(tmp_path)
    assert problems(good, {}) == "is not loaded"
    assert "status 1" in problems(good, {LABEL: 1})
    assert "missing" in problems({**good, "ProgramArguments": ["/no/such/python"]})
    # An old error is not news; a longer error file is, and its last line is shown.
    Path(good["StandardErrorPath"]).write_text("old\nModuleNotFoundError: numpy\n")
    assert "ModuleNotFoundError: numpy" in problems(good, stderr_bytes=4)
    assert problems(good, stderr_bytes=10_000) == ""


def test_a_job_that_was_due_and_did_not_start_is_named(tmp_path: Path) -> None:
    assert "has not started since Dec 24 14:30" in problems(job(tmp_path), runs=9)
    # Not due since then, or reloaded in between: nothing to say.
    monday = {"StartInterval": None, "StartCalendarInterval": {"Weekday": 1, "Hour": 9}}
    assert problems(job(tmp_path, **monday), runs=9) == ""
    assert problems(job(tmp_path), runs=500) == ""


def test_a_missed_start_stays_a_problem_until_the_job_runs(tmp_path: Path) -> None:
    weekly = job(tmp_path, StartInterval=None,
                 StartCalendarInterval={"Weekday": 1, "Hour": 15, "Minute": 35})  # fmt: skip
    said, before = [], {}
    for day, hour, runs in ((21, 9, 4), (21, 17, 4), (21, 22, 4), (24, 9, 4), (24, 17, 5)):
        now = datetime(2026, 12, day, hour, 40)
        before, found = watchdog.check_job(LABEL, weekly, {LABEL: 0}, before, now, runs)
        said.append(bool(found))
    assert said == [False, True, True, True, False]
    assert "no readable count" in watchdog.check_job(LABEL, weekly, {LABEL: 0}, {}, NOW, None)[1][0]


def test_an_unreadable_count_does_not_forget_a_missed_start(tmp_path: Path) -> None:
    weekly = job(tmp_path)
    del weekly["StartInterval"]
    weekly["StartCalendarInterval"] = {"Weekday": 1, "Hour": 15, "Minute": 35}
    before: dict[str, Any] = {}
    seen = []
    for day, hour, runs in ((21, 9, 4), (21, 17, 4), (21, 22, None), (22, 9, 4), (22, 10, 5)):
        now = datetime(2026, 12, day, hour, 40)
        before, found = watchdog.check_job(LABEL, weekly, {LABEL: 0}, before, now, runs)
        seen.append("; ".join(found))
    assert not seen[0] and not seen[4]
    assert "no readable count" in seen[2]
    assert all("has not started since Dec 21 09:40" in found for found in seen[1:4])


@pytest.mark.skipif(sys.platform != "darwin", reason="plutil is part of macOS")
def test_a_failed_check_or_a_damaged_record_is_reported_and_survived(tmp_path: Path) -> None:
    state, agents = tmp_path / "state", tmp_path / "agents"
    state.mkdir()
    agents.mkdir()
    plist = agents / f"{LABEL}.plist"
    listing = f"PID\tStatus\tLabel\n-\t0\t{LABEL}\n"
    old = {"runs": 4, "runs_since": "2026-12-21T09:40:00", "stderr_bytes": 0}
    record = json.dumps({"jobs": {LABEL: old}})
    (state / "status.json").write_text(record)
    plist.write_text("not a plist")
    assert watchdog.run(state, agents, listing, NOW)[0]["jobs"][LABEL] == old
    plist.write_bytes(plistlib.dumps(job(tmp_path)))
    for bad in ("{", "[]", '{"jobs": {"a": 3}}', '{"jobs": {"a": {"runs_since": 1}}}',
                '{"subjects": 7}'):  # fmt: skip
        (state / "status.json").write_text(bad)
        result, alert = watchdog.run(state, agents, listing, NOW, runs={LABEL: 4})
        assert alert is not None and "record was damaged" in alert
        assert result["jobs"][LABEL]["runs"] == 4


def test_a_job_past_its_end_date_should_be_unloaded(tmp_path: Path) -> None:
    ended = job(tmp_path, "--until", "2026-12-13")
    assert problems(ended, runs=9) == "is still loaded, but ended on 2026-12-13"
    assert problems(ended, {}) == ""


def test_launchctl_listing_keeps_only_this_projects_jobs() -> None:
    listing = f"PID\tStatus\tLabel\n-\t0\t{LABEL}\n12\t-9\t{LABEL}2\n-\t0\tcom.apple.x\n"
    assert watchdog.loaded_jobs(listing) == {LABEL: 0, LABEL + "2": -9}


def night(runs: Path, day: str, accepted: int | None, missing: int = 0) -> None:
    folder = runs / day / f"nightly-{day.replace('-', '')}T130806Z"
    (folder / "season").mkdir(parents=True)
    (folder / "done.json").write_text(json.dumps({"no_games": accepted is None}))
    if accepted is None:
        return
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


def test_matchups_that_are_not_published_yet_are_no_fault(tmp_path: Path) -> None:
    night(tmp_path, "2026-12-24", 99, missing=5)
    path = next(tmp_path.glob("*/*/season/extension.json"))
    record = json.loads(path.read_text())
    record["summary"]["matchups"]["not_yet_published"] = {"missing": 5}
    assert "no matchup rows" in watchdog.check_live(tmp_path, NOW)[1][0]
    path.write_text(json.dumps(record))
    facts, found = watchdog.check_live(tmp_path, NOW)
    assert facts["matchups_missing"] == 0 and not found


def test_only_a_night_without_games_may_lack_a_season(tmp_path: Path) -> None:
    night(tmp_path, "2026-12-23", 99)
    night(tmp_path, "2026-12-24", None)
    facts, found = watchdog.check_live(tmp_path, NOW)
    assert found == [] and facts["judged"].startswith("nightly-20261223")
    (tmp_path / "2026-12-23/nightly-20261223T130806Z/season/extension.json").unlink()
    assert "has no summary" in watchdog.check_live(tmp_path, NOW)[1][0]
    (tmp_path / "2026-12-24/nightly-20261224T130806Z/done.json").write_text("{}")
    assert "cannot be read" in watchdog.check_live(tmp_path, NOW)[1][0]


def test_damaged_input_stops_no_other_check(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    night(runs, "2026-12-24", 99)
    season = runs / "2026-12-24/nightly-20261224T130806Z/season/extension.json"
    for broken in ({"summary": {"possessions": {"regular": {}}, "matchups": None}}, [], {}):
        season.write_text(json.dumps(broken))
        assert "has no summary" in watchdog.check_live(runs, NOW)[1][0]
    (runs / "2026-12-24").rename(runs / "someday")
    (tmp_path / "agents").mkdir()
    result, alert = watchdog.run(
        tmp_path / "state", tmp_path / "agents", "PID\tStatus\tLabel\n", NOW, runs, tmp_path
    )
    assert alert is not None and "the live season could not be checked" in alert
    assert "free_gb" in result


def test_unreadable_live_runs_surfaces_permission_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runs = tmp_path / "runs"
    runs.mkdir()

    def denied(_: Path) -> list[str]:
        raise PermissionError(1, "Operation not permitted", str(runs))

    monkeypatch.setattr(watchdog.os, "listdir", denied)
    (tmp_path / "agents").mkdir()
    result, alert = watchdog.run(
        tmp_path / "state", tmp_path / "agents", "PID\tStatus\tLabel\n", NOW, runs, tmp_path
    )
    assert alert is not None and "PermissionError" in alert
    assert all("has no finished night" not in p for p in result["problems"])


def test_a_missing_disk_is_itself_an_alert(tmp_path: Path) -> None:
    (tmp_path / "agents").mkdir()
    gone = tmp_path / "unmounted"
    result, alert = watchdog.run(
        tmp_path / "state", tmp_path / "agents", "PID\tStatus\tLabel\n", NOW, gone / "runs", gone
    )
    assert alert is not None and "is not there" in alert.split(";")[0]
    assert (tmp_path / "state/status.json").exists() and "free_gb" not in result


@pytest.mark.skipif(sys.platform != "darwin", reason="plutil is part of macOS")
def test_alerts_come_on_change_and_once_a_day(tmp_path: Path) -> None:
    agents, state = tmp_path / "agents", tmp_path / "state"
    agents.mkdir()
    (agents / f"{LABEL}.plist").write_bytes(plistlib.dumps(job(tmp_path)))
    (agents / f"{watchdog.PREFIX}broken.plist").write_text("not a plist {")
    listing = f"PID\tStatus\tLabel\n-\t1\t{LABEL}\n"

    def check(text: str, now: datetime = NOW) -> str | None:
        starts = {LABEL: int(now.timestamp()) // 600}
        return watchdog.run(state, agents, text, now, runs=starts)[1]

    first = check(listing)
    assert first is not None and "status 1" in first and "broken" in first
    assert check(listing) is None
    assert check(listing, NOW + timedelta(days=1)) is not None
    (agents / f"{watchdog.PREFIX}broken.plist").unlink()
    fine = check(listing.replace("\t1\t", "\t0\t"))
    assert fine == "All live jobs are healthy again."
    assert len((state / "alerts.log").read_text().splitlines()) == 3
