"""Check the live LaunchAgents, the latest live season and free space, and alert on trouble (#931).

It reads only. It needs nothing but the standard library, so a broken virtual environment, which
stopped ``availability-170-daily`` unnoticed for five days, cannot stop it. Each job's schedule
comes from its own plist and how often it ran from launchd, so a new job is watched without a
change here.

    python3 -I scripts/ops_watchdog.py --state DIR [--live DIR] [--disk DIR] [--notify]

``DIR/status.json`` holds the full result and ``DIR/alerts.log`` every change. With ``--notify``
macOS shows a notification when the set of problems changes, and once a day while any remain.
The exit status is 0 even with problems: it says that the watchdog itself worked.
"""

from __future__ import annotations

import argparse
import json
import os
import plistlib
import re
import shutil
import subprocess
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

PREFIX = "com.basketball-intelligence-lab."
OWN = PREFIX + "ops-watchdog"
AGENTS = Path.home() / "Library/LaunchAgents"
# A job may still be running, or start late after the Mac wakes.
GRACE = timedelta(minutes=45)
MIN_FREE_GB = 100.0
# The Gold limits (ADR-0022). A live season below them is worse data, not a failed job.
MIN_ACCEPTED, MAX_MATCHUPS_MISSING = 0.97, 0.01
DAY = re.compile(r"\d{4}-\d{2}-\d{2}")


def read_plist(path: Path) -> dict[str, Any]:
    """Through ``plutil``, which reads what launchd reads. Python's parser is stricter."""
    done = subprocess.run(
        ["/usr/bin/plutil", "-convert", "xml1", "-o", "-", str(path)],
        check=True,
        capture_output=True,
    )
    plist: dict[str, Any] = plistlib.loads(done.stdout)
    return plist


def last_due(plist: dict[str, Any], now: datetime) -> datetime | None:
    """The latest time the job should have started. None: it has no schedule."""
    if seconds := plist.get("StartInterval"):
        return now - timedelta(seconds=int(seconds))
    slots = plist.get("StartCalendarInterval")
    if slots is None:
        return None
    slots = slots if isinstance(slots, list) else [slots]
    # launchd numbers Sunday 0 or 7; Python's isoweekday gives it 7.
    moment = now.replace(second=0, microsecond=0)
    for back in range(0, 8 * 24 * 60):
        at = moment - timedelta(minutes=back)
        for slot in slots:
            if (
                slot.get("Minute", at.minute) == at.minute
                and slot.get("Hour", at.hour) == at.hour
                and slot.get("Day", at.day) == at.day
                and slot.get("Month", at.month) == at.month
                and slot.get("Weekday", at.isoweekday()) % 7 == at.isoweekday() % 7
            ):
                return at
    return None


def expired(arguments: list[str], today: date) -> str | None:
    """The end date in a job's own arguments, if it has passed."""
    for flag, value in zip(arguments, arguments[1:]):
        if flag in ("--until", "--end") and DAY.fullmatch(value):
            if date.fromisoformat(value) < today:
                return value
    return None


def _written(path: str | None) -> tuple[datetime | None, int]:
    if not path or not os.path.exists(path):
        return None, 0
    found = os.stat(path)
    return datetime.fromtimestamp(found.st_mtime), found.st_size


def _last_line(path: str) -> str:
    with open(path, "rb") as handle:
        handle.seek(0, os.SEEK_END)
        handle.seek(max(0, handle.tell() - 4096))
        lines = handle.read().decode("utf-8", "replace").strip().splitlines()
    return lines[-1][:300] if lines else ""


def check_job(
    label: str,
    plist: dict[str, Any],
    loaded: dict[str, int],
    before: dict[str, Any],
    now: datetime,
    runs: int | None = None,
) -> tuple[dict[str, Any], list[str]]:
    """One job's facts and its problems.

    ``before`` is what the last check recorded. ``runs`` is launchd's own count of the job's starts.
    A log says less: some jobs print nothing when there is nothing to do. ``runs_since`` is when a
    check first saw this count, so a start missed after it stays a problem until the job runs. A
    count that cannot be read leaves both as they were.
    """
    arguments = [str(a) for a in plist.get("ProgramArguments", [])]
    problems = []
    over = expired(arguments, now.date())
    if over:
        if label in loaded:
            problems.append(f"is still loaded, but ended on {over}")
    out, _ = _written(plist.get("StandardOutPath"))
    err_path = plist.get("StandardErrorPath")
    _, err_size = _written(err_path)
    due = last_due(plist, now)
    facts: dict[str, Any] = {
        "loaded": label in loaded,
        "last_exit": loaded.get(label),
        "last_output": out.isoformat(timespec="seconds") if out else None,
        "last_due": due.isoformat(timespec="seconds") if due else None,
        "stderr_bytes": err_size,
        "runs": before.get("runs") if runs is None else runs,
        "runs_readable": runs is not None,
        "runs_since": now.isoformat(timespec="seconds"),
    }
    if facts["runs"] == before.get("runs") and "runs_since" in before:
        facts["runs_since"] = before["runs_since"]
    if over:
        return facts, problems
    if label not in loaded:
        return facts, ["is not loaded"]
    if loaded[label] != 0:
        problems.append(f"last ended with status {loaded[label]}")
    if arguments and arguments[0].startswith("/") and not os.access(arguments[0], os.X_OK):
        problems.append(f"cannot run: {arguments[0]} is missing")
    if err_path and err_size > int(before.get("stderr_bytes", err_size)):
        problems.append(f"wrote an error: {_last_line(err_path)}")
    due, since = last_due(plist, now - GRACE), datetime.fromisoformat(facts["runs_since"])
    if due and runs is None:
        problems.append("has no readable count of its starts")
    if due and facts["runs"] is not None and due > since:
        problems.append(f"has not started since {since:%b %d %H:%M}; it was due {due:%b %d %H:%M}")
    return facts, problems


def loaded_jobs(listing: str) -> dict[str, int]:
    """Label and last exit status, from ``launchctl list``."""
    jobs = {}
    for line in listing.splitlines()[1:]:
        fields = line.split("\t")
        if len(fields) == 3 and fields[2].startswith(PREFIX):
            jobs[fields[2]] = int(fields[1]) if fields[1].lstrip("-").isdigit() else 0
    return jobs


def run_counts(labels: list[str]) -> dict[str, int]:
    """How often launchd has started each job since it was loaded."""
    counts = {}
    for label in labels:
        printed = subprocess.run(
            ["/bin/launchctl", "print", f"gui/{os.getuid()}/{label}"],
            check=False,
            capture_output=True,
            text=True,
        ).stdout
        if match := re.search(r"^\s*runs = (\d+)$", printed, re.MULTILINE):
            counts[label] = int(match[1])
    return counts


def _find(value: Any, name: str) -> Any:
    """The first ``name`` anywhere in nested JSON."""
    if isinstance(value, dict):
        if name in value:
            return value[name]
        value = list(value.values())
    if isinstance(value, list):
        for item in value:
            if (found := _find(item, name)) is not None:
                return found
    return None


def _no_games(night: Path) -> bool | None:
    """Whether a finished night had no games. None: its record cannot be read."""
    try:
        said = json.loads((night / "done.json").read_text(encoding="utf-8"))["no_games"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return said if isinstance(said, bool) else None


def check_live(runs: Path, now: datetime) -> tuple[dict[str, Any], list[str]]:
    """The newest finished night: whether there is one, and how good its season data is.

    A night without games builds no season, so the last night with games is judged then.
    """
    # List explicitly so PermissionError (e.g. macOS TCC on an external volume) is raised and
    # reported instead of being swallowed silently by Path.glob() as "no finished night".
    os.listdir(runs)
    nights = sorted(p.parent for p in runs.glob("*/nightly-*/done.json"))
    if not nights:
        return {}, ["the live season has no finished night"]
    newest = nights[-1]
    facts: dict[str, Any] = {"night": newest.name, "day": newest.parent.name}
    problems = []
    if date.fromisoformat(newest.parent.name) < (now - timedelta(hours=12)).date():
        problems.append(f"the last finished night is {newest.parent.name}")
    if _no_games(newest) is None:
        return facts, [*problems, f"the record of night {newest.name} cannot be read"]
    played = [n for n in nights if _no_games(n) is False]
    if not played:
        return facts, problems
    facts["judged"] = played[-1].name
    try:
        text = (played[-1] / "season/extension.json").read_text(encoding="utf-8")
        summary = json.loads(text)["summary"]
        coverage = _find(summary["possessions"], "regular")
        share = coverage["accepted"] / coverage["expected"]
        counts = {k: v for k, v in summary["matchups"].items() if isinstance(v, int)}
        # The newest night's matchups are often published later, which is not a fault.
        late = summary["matchups"].get("not_yet_published", {}).get("missing", 0)
        missing = (counts["missing"] - late) / sum(counts.values())
    except (OSError, ValueError, KeyError, TypeError, AttributeError, ZeroDivisionError) as error:
        return facts, [*problems, f"the season of {played[-1].name} has no summary: {error!r}"]
    facts.update(games_accepted=round(share, 4), matchups_missing=round(missing, 4))
    if share < MIN_ACCEPTED:
        problems.append(f"only {share:.1%} of this season's games have accepted possessions")
    if missing > MAX_MATCHUPS_MISSING:
        problems.append(f"{missing:.1%} of player-games have no matchup rows")
    return facts, problems


def notify(text: str) -> None:
    script = (
        "on run argv\ndisplay notification (item 1 of argv) with title (item 2 of argv)\nend run"
    )
    subprocess.run(
        ["/usr/bin/osascript", "-e", script, text, "Basketball Intelligence Lab"], check=False
    )


def _guarded(what: str, check: Any, *args: Any) -> tuple[dict[str, Any], list[str]]:
    """One check's result. Damaged input must never stop the other checks or the alert."""
    try:
        facts, problems = check(*args)
    except Exception as error:  # noqa: BLE001 - see above
        return {}, [f"{what} could not be checked: {error!r}"]
    return facts, problems


def last_check(status: Path) -> tuple[dict[str, Any], list[str]]:
    """What the last check recorded. A damaged record is reported and starts afresh."""
    if not status.exists():
        return {}, []
    try:
        before = json.loads(status.read_text(encoding="utf-8"))
        for job in before.get("jobs", {}).values():
            int(job.get("stderr_bytes", 0))
            if "runs_since" in job:
                datetime.fromisoformat(job["runs_since"])
        if not all(isinstance(s, str) for s in before.get("subjects", [])):
            raise ValueError("malformed subjects")
    except (OSError, ValueError, TypeError, AttributeError) as error:
        return {}, [f"the watchdog's record was damaged and starts afresh: {error!r}"]
    return before, []


def run(
    state: Path,
    agents: Path,
    listing: str,
    now: datetime,
    live: Path | None = None,
    disk: Path | None = None,
    runs: dict[str, int] | None = None,
) -> tuple[dict[str, Any], str | None]:
    """Check everything, record it, and return the result and the alert to show, if any."""
    status = state / "status.json"
    before, problems = last_check(status)
    loaded, jobs = loaded_jobs(listing), {}
    for path in sorted(agents.glob(PREFIX + "*.plist")):
        label = path.stem
        old = before.get("jobs", {}).get(label, {})
        try:
            plist = read_plist(path)
        except (OSError, ValueError, subprocess.CalledProcessError) as error:
            problems.append(f"{label[len(PREFIX) :]} has an unreadable plist: {error!r}")
            jobs[label] = old
            continue
        if label == OWN:
            continue
        count = (runs or {}).get(label)
        facts, found = _guarded(label, check_job, label, plist, loaded, old, now, count)
        jobs[label] = facts or old  # a check that failed must not forget a missed start
        problems += [f"{label[len(PREFIX) :]} {problem}" for problem in found]
    result: dict[str, Any] = {"checked_at": now.isoformat(timespec="seconds"), "jobs": jobs}
    if live is not None:
        result["live"], found = _guarded("the live season", check_live, live, now)
        problems += found
    if disk is not None:
        try:
            free = shutil.disk_usage(disk).free / 1e9
        except OSError as error:
            # Most jobs live on this disk, so this is the alert that matters most.
            problems.insert(0, f"the disk of {disk} is not there: {error}")
        else:
            result["free_gb"] = round(free, 1)
            if free < MIN_FREE_GB:
                problems.append(f"only {free:.0f} GB free on {disk}")
    result["problems"] = problems
    # An error line or a time in the text changes every run, so the alert goes by its subject.
    subjects = sorted({" ".join(p.split()[:3]) for p in problems})
    result["subjects"] = subjects
    alerted = before.get("alerted_on")
    fresh = sorted(set(subjects) - set(before.get("subjects", [])))
    alert = None
    if problems and (fresh or alerted != now.date().isoformat()):
        alert = "; ".join(problems)[:900]
        result["alerted_on"] = now.date().isoformat()
    elif problems:
        result["alerted_on"] = alerted
    elif before.get("subjects"):
        alert = "All live jobs are healthy again."
    state.mkdir(parents=True, exist_ok=True)
    temporary = status.with_suffix(".new")
    temporary.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    temporary.replace(status)
    if alert:
        with (state / "alerts.log").open("a", encoding="utf-8") as handle:
            handle.write(f"{result['checked_at']} {alert}\n")
    return result, alert


def main() -> None:
    cli = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    cli.add_argument("--state", type=Path, required=True)
    cli.add_argument("--live", type=Path, help="the live runner's runs folder")
    cli.add_argument("--disk", type=Path, help="a folder on the disk to check")
    cli.add_argument("--notify", action="store_true")
    args = cli.parse_args()
    listing = subprocess.run(
        ["/bin/launchctl", "list"], check=True, capture_output=True, text=True
    ).stdout
    counts = run_counts(sorted(loaded_jobs(listing)))
    now = datetime.now()
    result, alert = run(args.state, AGENTS, listing, now, args.live, args.disk, counts)
    print(json.dumps({"at": result["checked_at"], "problems": result["problems"]}))
    if alert and args.notify:
        notify(alert)


if __name__ == "__main__":
    main()
