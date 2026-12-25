"""Run a night's build, refresh it before tip-off, and check its health (#865).

    python -m bil.live.run tick --config FILE       # what the scheduled job calls
    python -m bil.live.run nightly|refresh|status --config FILE
    python -m bil.live.run replay --folder RUN --output NEW

``tick`` does whatever is due, has the newest export signed, rebuilds the site and checks the health
of what is published. It is safe to repeat. Every step is a separate process, so memory is returned
between them. If one fails, the rest stop, nothing is published, the last good export
stays in place and ``alerts.jsonl`` gets a line. ``live.log`` tells the whole story. See docs/refresh.md for recovery.
"""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from bil.data import live_reports
from bil.data.pilot_sources import sha256_file
from bil.evaluation import rfc3161_receipts
from bil.evaluation.sub13_development import private_output, write
from bil.live import export, prune
from bil.live.export import REPORT_AGE
from bil.live.steps import MOVEMENT_AGE, NO_GAMES, NOT_READY, Config, sealed_manifest

ET = ZoneInfo("America/New_York")
LIMIT = 3600.0  # seconds for one step
AT_ONCE = 3
SAMPLE = 3.0  # seconds between looks at the memory in use
THREADS = "2"
UNFINISHED = "today's nightly build has not finished"
TRIES = 3  # failed nightly builds in a morning, or since ``SOURCE_DUE``, before ``tick`` stops
FIRST_TRY = 8  # New York hour of the main build; the job builds nothing earlier
#: New York hour of the fallback. The sources have updated between 7:30 and 13:50. A build that did
#: not finish by now is late, and gets new tries whatever happened in the morning.
SOURCE_DUE = 14
SITE_LIMIT = 900.0  # seconds
ROOM = 40.0  # GB that must stay free; a day of runs takes up to 13

NIGHTLY: dict[str, tuple[str, ...]] = {
    "season": (), "ratings": ("season",), "shared": ("ratings",), "prepare": ("shared",),
    "v10": ("shared",), "minutes": ("shared",), "played": ("shared",), "joint": ("prepare",),
    "totals": ("v10", "minutes"), "downstream": ("joint", "totals", "played"),
    "impact": ("v10",), "attribution": ("joint", "v10"), "whatif": ("joint", "totals"),
    "outlook": ("ratings",), "playout": ("prepare",), "props": ("downstream",),
    "replays": ("joint", "totals"),
    "export": ("impact", "attribution", "whatif", "outlook", "playout", "props", "replays"),
}  # fmt: skip
REFRESH: dict[str, tuple[str, ...]] = {
    "reports": (), "shared": ("reports",), "v10": ("shared",), "minutes": ("shared",),
    "played": ("shared",), "joint": ("shared",), "totals": ("v10", "minutes"),
    "downstream": ("joint", "totals", "played"), "whatif": ("joint", "totals"),
    "props": ("downstream",), "export": ("whatif", "props"),
}  # fmt: skip


#: The steps that are hindsight have their own program, which no forecasting code imports.
PROGRAM = {"impact": "bil.live.postgame_step", "attribution": "bil.live.postgame_step"}


class RunError(RuntimeError):
    pass


class Waiting(RunError):
    """Nothing is wrong yet: the source is late."""


class Busy(RunError):
    """Another run holds the lock."""


@dataclass
class _Running:
    process: subprocess.Popen[bytes]
    started: float


@dataclass
class Result:
    timings: dict[str, dict[str, float]] = field(default_factory=dict)
    no_games: bool = False
    peak_gb_together: float = 0.0  # all steps and their helpers at one moment, sampled


def _memory() -> float:
    """Memory of every process this one started, in GB. Shared pages count more than once."""
    listed = subprocess.run(
        ["/bin/ps", "-axo", "pid=,ppid=,rss="], check=True, capture_output=True, text=True
    ).stdout
    children: dict[int, list[tuple[int, int]]] = {}
    for line in listed.splitlines():
        pid, parent, size = map(int, line.split())
        children.setdefault(parent, []).append((pid, size))
    found, left = 0, [os.getpid()]
    while left:
        for pid, size in children.get(left.pop(), []):
            found += size
            left.append(pid)
    return found / 2**20


def run_steps(graph: Mapping[str, Sequence[str]], folder: Path, arguments: Sequence[str]) -> Result:
    """Run a graph of steps, at most ``AT_ONCE`` together. Any failure stops all of them."""
    logs = folder / "logs"
    logs.mkdir(parents=True)
    environment = {**os.environ, "VECLIB_MAXIMUM_THREADS": THREADS, "OMP_NUM_THREADS": THREADS}
    waiting, result = dict(graph), Result()
    running: dict[str, _Running] = {}
    looked = 0.0
    try:
        while waiting or running:
            if time.monotonic() - looked > SAMPLE:
                looked = time.monotonic()
                result.peak_gb_together = max(result.peak_gb_together, round(_memory(), 2))
            ready = [s for s, needs in waiting.items() if all(n in result.timings for n in needs)]
            for step in ready[: AT_ONCE - len(running)]:
                del waiting[step]
                with (logs / f"{step}.log").open("xb") as log:
                    process = subprocess.Popen(
                        [sys.executable, "-m", PROGRAM.get(step, "bil.live.steps"), step, *arguments],
                        stdout=log, stderr=subprocess.STDOUT, env=environment,
                    )  # fmt: skip
                running[step] = _Running(process, time.monotonic())
            if not running:
                raise RunError(f"steps wait on each other: {sorted(waiting)}")
            for step, now in list(running.items()):
                pid, status, usage = os.wait4(now.process.pid, os.WNOHANG)
                spent = time.monotonic() - now.started
                if pid == 0:
                    if spent > LIMIT:
                        raise RunError(f"{step} took over {LIMIT:.0f} seconds")
                    continue
                now.process.returncode = code = os.waitstatus_to_exitcode(status)
                del running[step]
                if code == NO_GAMES:
                    result.no_games = True
                    return result
                if code == NOT_READY:
                    raise Waiting((logs / f"{step}.log").read_text().strip())
                if code:
                    tail = (logs / f"{step}.log").read_text(errors="replace").strip()[-400:]
                    raise RunError(f"{step} failed with exit code {code}: {tail}")
                result.timings[step] = {
                    "seconds": round(spent, 1), "peak_gb": round(usage.ru_maxrss / 2**30, 2),
                }  # fmt: skip
            time.sleep(0.2)
    finally:
        for left in running.values():
            left.process.kill()
            left.process.wait()
    return result


@contextmanager
def only_one(root: Path) -> Iterator[None]:
    root.mkdir(parents=True, exist_ok=True)
    with (root / "lock").open("w") as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Busy("another run is still going") from None
        yield


def note(root: Path, message: str) -> None:
    """One line for people, in New York time."""
    with (root / "live.log").open("a", encoding="utf-8") as stream:
        stream.write(f"{datetime.now(ET):%Y-%m-%d %H:%M %Z}  {' '.join(message.split())}\n")


def alert(root: Path, message: str) -> None:
    line = json.dumps({"at": datetime.now(UTC).isoformat(timespec="seconds"), "message": message})
    with (root / "alerts.jsonl").open("a") as stream:
        stream.write(line + "\n")
    note(root, f"ALERT {message}")
    print(line, file=sys.stderr)


def ended(folder: Path) -> bool:
    """True if the run wrote its whole completion record."""
    try:
        record = json.loads((folder / "done.json").read_text())
        made = record["export"]
        return isinstance(record["no_games"], bool) and (
            made is None or {"folder", "manifest_sha256"} <= made.keys()
        )
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return False


def finished(root: Path, day: date, kind: str) -> list[Path]:
    """Folders of this kind that ran to the end, oldest first."""
    return sorted(p for p in (root / "runs" / day.isoformat()).glob(f"{kind}-*") if ended(p))


def clock(folder: Path) -> datetime:
    """The time whose information a run used."""
    return datetime.fromisoformat(json.loads((folder / "run.json").read_text())["now"])


def failures(root: Path, day: date, now: datetime) -> int:
    """Nightly builds that broke today, also those cut off by a crash. Waiting does not count.

    From ``SOURCE_DUE`` on, the morning's do not count either.

    Nor does one that broke during the download before the sources are due: that is the network or a
    file being replaced, and a new try is cheap. A build that is still going counts as well, so ask only while
    holding the lock.
    """
    late = now.astimezone(ET).hour >= SOURCE_DUE
    return sum(
        not ended(p) and not (p / "waiting.json").exists()
        and not (_in_the_morning(p) and (late or not (p / "capture/capture.json").exists()))
        for p in (root / "runs" / day.isoformat()).glob("nightly-*")
    )  # fmt: skip


def _in_the_morning(folder: Path) -> bool:
    try:
        at = clock(folder)
    except (OSError, ValueError, KeyError, TypeError):  # cut off before it wrote its record
        try:
            stamp = folder.name.partition("-")[2]
            at = datetime.strptime(stamp, "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
        except ValueError:
            return False
    return at.astimezone(ET).hour < SOURCE_DUE


def last_night(root: Path, before: date) -> Path | None:
    days = sorted((root / "runs").glob("*/nightly-*/season/684/ratings.csv"), reverse=True)
    for ratings in days:
        folder = ratings.parents[2]
        if (
            date.fromisoformat(folder.parent.name) < before
            and ended(folder)
            and not prune.pruned(folder)
        ):
            return folder / "season"
    return None


def start(c: Config, config: Path, day: date, now: datetime, kind: str, extra: Mapping[str, Any]) -> Path:  # noqa: E501  # fmt: skip
    """One whole run in a new folder, which keeps everything a replay needs."""
    stamp = now.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
    folder = c.output / "runs" / day.isoformat() / f"{kind}-{stamp}"
    private_output(folder)
    folder.mkdir(parents=True)
    settings = {"capture": None, "previous": None, "nightly": None, "allow_missing": [],
                "accept_lost_rows": False, "accept_stale_movements": False,
                "clock_given": False, **extra}  # fmt: skip
    write(folder / "run.json", {
        "kind": kind, "day": day.isoformat(), "now": now.isoformat(), "config": str(config),
        **settings,
    })  # fmt: skip
    used = folder / "config.json"  # every step reads this copy, so a later edit cannot mix settings
    used.write_bytes(config.read_bytes())
    arguments = ["--config", str(used), "--folder", str(folder), "--day", day.isoformat(),
                 "--now", now.isoformat()]  # fmt: skip
    for name in ("capture", "previous", "nightly"):
        if settings[name]:
            arguments += [f"--{name}", str(settings[name])]
    if settings["allow_missing"]:
        arguments += ["--allow-missing", *settings["allow_missing"]]
    if settings["accept_lost_rows"]:
        arguments += ["--accept-lost-rows"]
    if settings["accept_stale_movements"]:
        arguments += ["--accept-stale-movements"]
    began = time.monotonic()
    try:
        result = run_steps(NIGHTLY if kind == "nightly" else REFRESH, folder, arguments)
    except Waiting as reason:
        write(folder / "waiting.json", {"reason": str(reason)})
        raise
    except Exception as error:
        write(folder / "failed.json", {"error": str(error)})
        raise
    receipt = folder / "steps/export.json"  # a day without games has none
    made = json.loads(receipt.read_text())["checks"] if receipt.exists() else None
    half = folder / "done.new"  # renamed when whole, so a crash leaves no false finish
    write(half, {
        "export": made and {k: made[k] for k in ("folder", "manifest_sha256")},
        "no_games": result.no_games, "seconds": round(time.monotonic() - began, 1),
        "steps": result.timings,
        "peak_gb_of_one_step": max((t["peak_gb"] for t in result.timings.values()), default=0),
        "peak_gb_together": result.peak_gb_together,
    })  # fmt: skip
    os.replace(half, folder / "done.json")
    serve(c.output, folder)
    return folder


def serve(root: Path, folder: Path) -> None:
    """Point ``latest.json`` at a finished run's export, unless it already names a newer one."""
    made = json.loads((folder / "done.json").read_text())["export"]
    if made:
        export.point(root, Path(made["folder"]), made["manifest_sha256"])


def newest(root: Path, day: date) -> Path | None:
    """The finished run of the day that used the latest information."""
    passes = [*finished(root, day, "nightly"), *finished(root, day, "refresh")]
    return max(passes, key=clock, default=None)


def nightly(c: Config, config: Path, day: date, now: datetime, extra: Mapping[str, Any]) -> Path:
    previous = last_night(c.output, day)
    return start(c, config, day, now, "nightly", {
        "previous": str(previous) if previous else None, **extra,
    })  # fmt: skip


def refresh(c: Config, config: Path, day: date, now: datetime, clock_given: bool = False) -> Path:
    """Refresh the day's build. If its clock was set by hand, the refresh counts as such too."""
    nights = finished(c.output, day, "nightly")
    if not nights:
        raise RunError(f"no finished nightly build for {day}")
    if prune.pruned(nights[-1]):
        raise RunError(f"the nightly build for {day} was pruned; its forecasts are in exports/")
    clock_given |= json.loads((nights[-1] / "run.json").read_text()).get("clock_given", False)
    return start(c, config, day, now, "refresh", {
        "nightly": str(nights[-1]), "clock_given": clock_given,
    })  # fmt: skip


def last_export(root: Path) -> dict[str, Any] | None:
    path = root / "latest.json"
    if not path.exists():
        return None
    pointer = json.loads(path.read_text())
    folder = root / pointer["folder"]
    if sha256_file(folder / "manifest.json") != pointer["manifest_sha256"]:
        raise RunError("latest.json does not match its export")
    return {**export.verify(folder), "folder": str(folder)}


def due(c: Config, day: date, now: datetime) -> str | None:
    """The run that is needed now, if any."""
    nights = finished(c.output, day, "nightly")
    if not nights:
        ready = now.astimezone(ET).hour >= FIRST_TRY and failures(c.output, day, now) < TRIES
        return "nightly" if ready else None
    if prune.pruned(nights[-1]) or json.loads((nights[-1] / "done.json").read_text())["no_games"]:
        return None
    slate = json.loads((nights[-1] / "season/extension.json").read_text())["slate"]["games"]
    if not any(datetime.fromisoformat(g["tip"]) > now for g in slate):
        return None
    passes = [*nights, *finished(c.output, day, "refresh")]
    known = set(live_reports.captures(c.reports, day, max(map(clock, passes))))
    return "refresh" if set(live_reports.captures(c.reports, day, now)) - known else None


def problems(c: Config, now: datetime) -> tuple[list[str], dict[str, Any]]:
    """What is late or broken, for people and for the scheduled job's exit code."""
    day = now.astimezone(ET).date()
    found: list[str] = []
    state: dict[str, Any] = {"now": now.isoformat(), "day": day.isoformat()}
    if c.output.exists() and shutil.disk_usage(c.output).free < ROOM * 1e9:
        found.append(f"less than {ROOM:.0f} GB of disk space is free")
    nights = finished(c.output, day, "nightly")
    if not nights:
        found.append(UNFINISHED)
        if failures(c.output, day, now) >= TRIES:
            over = now.astimezone(ET).hour >= SOURCE_DUE
            until = "no longer starts it" if over else f"waits until {SOURCE_DUE}:00"
            found.append(f"it was tried {TRIES} times, so tick {until}")
    try:
        latest = last_export(c.output)
    except (RunError, export.ExportError, OSError) as error:
        return [*found, str(error)], state
    quiet = bool(nights) and json.loads((nights[-1] / "done.json").read_text())["no_games"]
    if latest is None:
        return found if quiet else [*found, "nothing has been published"], state
    state["latest"] = {
        k: latest[k] for k in ("folder", "day", "kind", "as_of", "data_through", "model")
    }  # noqa: E501
    if not nights or quiet:
        return found, state
    if latest["day"] != day.isoformat():
        found.append(f"the newest export is for {latest['day']}")
    if latest["data_through"] != (day - timedelta(days=1)).isoformat():
        found.append(f"game data stops at {latest['data_through']}")
    games = json.loads((Path(latest["folder"]) / "games.json").read_text())
    tips = [datetime.fromisoformat(g["tip_utc"]) for g in games]
    state["latest_report"] = latest["reports"]["latest_report"]
    soon = [g for g, t in zip(games, tips, strict=True) if now < t <= now + timedelta(hours=1)]
    late = [g["game_id"] for g in soon if not (g["home_report_in"] and g["away_report_in"])]
    if late:
        found.append(f"starts within an hour, a team's injury report is missing: {late}")
    old = [
        g["game_id"] for g in soon if g["game_id"] not in late
        and now - datetime.fromisoformat(g["report_published_utc"]) > REPORT_AGE
    ]  # fmt: skip
    if old:
        found.append(f"starts within an hour, the injury report is old: {old}")
    receipt = json.loads((nights[-1] / "steps/season.json").read_text())["checks"]
    moved = datetime.fromisoformat(receipt["movement"]["observed"])
    if now - moved > MOVEMENT_AGE:
        found.append(f"the transactions page was last captured {moved.isoformat()}")
    return found, state


def witness(folder: Path) -> str:
    """Have an outside service sign the export's hash and the time. Only the hash is sent."""
    with tempfile.TemporaryDirectory(prefix=".signing-", dir=folder.parent) as name:
        at, authority, _ = rfc3161_receipts.timestamp_with_fallback(
            Path(name), folder / "manifest.json"
        )
        for file in ("manifest.tsq", "manifest.tsr"):  # moved once checked, so a crash leaves none
            os.replace(Path(name) / file, folder / file)
    return f"{authority} {at.isoformat()}"


def site_due(root: Path, export_folder: Path) -> bool:
    """Whether the site shows another export, or this one without its newest signature."""
    receipt = export_folder / "manifest.tsr"
    want = [sha256_file(export_folder / "manifest.json"), sha256_file(receipt) if receipt.exists() else None]  # noqa: E501  # fmt: skip
    try:
        name = json.loads((root / "site/latest.json").read_text())["folder"]
        shown = json.loads((root / "site" / name / "edition.json").read_text())
        return [shown["manifest_sha256"], shown["receipt_sha256"]] != want
    except (OSError, ValueError, KeyError, TypeError):
        return True


#: outside yardsticks of the site; each writes a file that the site build reads
YARDSTICKS = ("bil.site.impact_bench", "bil.evaluation.track_market")


def yardsticks(root: Path) -> None:
    """Refresh them. The site can do without: a failure is noted, and the page shows older ones."""
    for name in YARDSTICKS:
        try:
            done = subprocess.run(
                [sys.executable, "-m", name, "--live", str(root)],
                capture_output=True, text=True, timeout=SITE_LIMIT, check=False,
            )  # fmt: skip
            said = done.stdout.strip() if not done.returncode else done.stderr.strip()[-300:]
        except (OSError, subprocess.SubprocessError) as error:
            said = str(error)
        note(root, f"{name}: {said or 'no answer'}")


def build_site(root: Path) -> None:
    """In a process of its own. The site's library of past seasons must be there."""
    yardsticks(root)
    done = subprocess.run(
        [sys.executable, "-m", "bil.site.build", "--live", str(root)],
        capture_output=True, text=True, timeout=SITE_LIMIT, check=False,
    )  # fmt: skip
    if done.returncode:
        raise RunError((done.stderr or done.stdout).strip()[-400:])


def newest_export(c: Config) -> dict[str, Any] | None:
    try:
        return last_export(c.output)
    except (RunError, export.ExportError, OSError):
        return None  # the health check reports it


def sign(c: Config, clock_given: bool) -> tuple[str | None, list[str]]:
    """Sign today's exports that are not, newest first. Returns the last new signature and what
    went wrong. Every tick asks again until the day ends, also for exports that newer ones replaced.

    An export counts only if neither it nor this command had its clock set by hand: a signature on
    a rebuilt or past day proves nothing about its forecasts.
    """
    if not c.witness or clock_given:
        return None, []
    day, signed, wrong = datetime.now(ET).date(), None, []
    runs = [p for kind in ("nightly", "refresh") for p in finished(c.output, day, kind)]
    for made in sorted(runs, key=clock, reverse=True):
        try:
            sealed = json.loads((made / "done.json").read_text())["export"]
            if not sealed or sealed_manifest(made)["clock_given"]:
                continue
            folder = Path(sealed["folder"])
            if (folder / "manifest.tsr").exists():
                rfc3161_receipts.verify_receipt(folder / "manifest.tsr", folder / "manifest.json")
                continue
        except Exception as error:
            note(c.output, f"checking the signature of {made.name} failed: {error}")
            wrong.append(f"the export of {made.name} or its signature is damaged")
            continue
        try:
            signed = witness(folder)
            note(c.output, f"signed {folder.name}: {signed}")
        except Exception as error:
            note(c.output, f"signing {folder.name} failed: {error}")
            wrong.append(f"no outside timestamp for {folder.name}")
            break  # the services are probably down; the next tick goes on
    return signed, wrong


def show(c: Config) -> list[str]:
    """Rebuild the site for the newest export unless that is done. Returns what went wrong."""
    latest = newest_export(c)
    if latest is None or not (c.output / "library").is_dir():
        return []
    folder = Path(latest["folder"])
    if not site_due(c.output, folder):
        return []
    try:
        build_site(c.output)
    except Exception as error:
        note(c.output, f"the site build for {folder.name} failed: {error}")
        return [f"the site was not rebuilt for {folder.name}"]
    note(c.output, f"the site shows {folder.name}")
    return []


def watch(c: Config, now: datetime, more: Sequence[str] = ()) -> bool:
    """Alert once about each new problem with what is published. True if anything is wrong."""
    found = [*more, *problems(c, now)[0]]
    if now.astimezone(ET).hour < SOURCE_DUE:  # the source may still be late without fault
        found = [p for p in found if p != UNFINISHED]
    path = c.output / "health.json"
    known = json.loads(path.read_text())["problems"] if path.exists() else []
    for problem in found:
        if problem not in known:
            alert(c.output, problem)
    temporary = path.with_suffix(".new")
    temporary.write_text(json.dumps({"at": now.isoformat(), "problems": found}, indent=1) + "\n")
    os.replace(temporary, path)
    return bool(found)


def tidy(root: Path) -> list[str]:
    """Remove the large files of old runs. Returns what went wrong; it never stops a forecast."""

    def say(message: str) -> None:
        try:
            note(root, message)
        except OSError:  # the disk is full
            print(message, file=sys.stderr)

    try:
        made = prune.prune(root, prune.KEEP)
        free = shutil.disk_usage(root).free / 1e9
    except Exception as error:
        say(f"pruning old runs failed: {error}")
        return ["old runs were not pruned"]
    if made.remove or made.editions:
        say(f"pruned {len(made.remove)} runs and {len(made.editions)} site editions from before {made.before}; {free:.0f} GB free")  # noqa: E501  # fmt: skip
    wrong = [f"{name} and its day were not pruned: its export is missing or changed" for name in made.damaged]  # noqa: E501  # fmt: skip
    if made.unknown:
        wrong.append(f"pruning keeps files it does not know: {', '.join(sorted(made.unknown))}")
    return wrong


def differences(a: Path, b: Path) -> list[str]:
    """Files that differ between two exports. Manifests hold clock times, so they are left out."""
    first, second = export.verify(a)["files"], export.verify(b)["files"]
    return sorted(k for k in first.keys() | second.keys() if first.get(k) != second.get(k))


def replay(folder: Path, output: Path, fresh: bool = False) -> dict[str, Any]:
    """Build a finished run again from what it kept. The export files must be the same.

    Settings, download, transactions page and injury reports come from the run's own folder, so
    their sources may change or disappear. The reviewed data and sealed runs that the settings
    name must still be there. The night before only saves time: without it, or with
    ``fresh``, the rating filter starts from the beginning.
    """
    run = json.loads((folder / "run.json").read_text())
    if run["nightly"] and prune.pruned(Path(run["nightly"])):
        raise RunError(f"the night behind {folder.name} was pruned; only its night can be replayed")
    sealed = sealed_manifest(folder)
    if sha256_file(folder / "config.json") != sealed["config_sha256"]:
        raise RunError(f"the settings of {folder.name} changed after it was made")
    if run["kind"] == "nightly":  # this receipt says which evidence the season was built with
        receipt = folder / "steps/season.json"
        if not receipt.is_file() or sha256_file(receipt) != sealed["steps"]["season"]:
            raise RunError(f"the season receipt of {folder.name} changed after it was made")
    output.mkdir(parents=True)
    config = output / "config.json"
    config.write_text(json.dumps({
        **json.loads((folder / "config.json").read_text()), "output": str(output), "reports": str(folder / "inputs/reports"),
        "movements": str(folder / "inputs/movements"),
    }, indent=1) + "\n")  # fmt: skip
    previous = run["previous"]
    if previous and (not Path(previous).exists() or prune.pruned(Path(previous).parent)):
        previous = None  # it may be half gone
    day, now = date.fromisoformat(run["day"]), datetime.fromisoformat(run["now"])
    made = start(Config.load(config), config, day, now, run["kind"], {
        "capture": str(folder / "capture") if run["kind"] == "nightly" else None,
        "previous": None if fresh else previous, "nightly": run["nightly"], "clock_given": True,
        "allow_missing": run["allow_missing"], "accept_lost_rows": True,
        "accept_stale_movements": True,
    })  # fmt: skip
    pair = [Path(json.loads((f / "steps/export.json").read_text())["checks"]["folder"]) for f in (folder, made)]  # noqa: E501  # fmt: skip
    return {"first": str(pair[0]), "again": str(pair[1]), "files_that_differ": differences(*pair)}


def broken(c: Config, command: str, day: date, error: Exception, now: datetime) -> int:
    """Report a failed command. A tick alerts once about a failure that repeats, and also checks
    what is still published. Every failure is in ``live.log``."""
    c.output.mkdir(parents=True, exist_ok=True)
    message = f"{command} for {day}: {error}"
    if command != "tick":
        alert(c.output, message)
        return 1
    note(c.output, message)
    try:
        with only_one(c.output):
            watch(c, now, [message])
    except Busy:  # the other run checks what is published
        alert(c.output, message)
    except Exception as worse:
        alert(c.output, message)
        alert(c.output, f"the health check failed: {worse}")
    return 1


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("tick", "nightly", "refresh", "status", "replay"))
    parser.add_argument("--config", type=Path, help="needed by all but replay")
    parser.add_argument("--day", type=date.fromisoformat, help="default: today in New York")
    parser.add_argument("--now", type=datetime.fromisoformat, help="default: the clock")
    parser.add_argument("--capture", type=Path, help="use this capture; download nothing")
    parser.add_argument("--allow-missing", nargs="*", default=[], metavar="GAME")
    parser.add_argument("--accept-lost-rows", action="store_true")
    parser.add_argument("--accept-stale-movements", action="store_true")
    parser.add_argument("--folder", type=Path, help="replay: the finished run")
    parser.add_argument("--fresh", action="store_true", help="replay: ignore the night before")
    parser.add_argument("--output", type=Path, help="replay: a new folder")
    a = parser.parse_args(argv)
    if a.command == "replay":
        if not a.folder or not a.output:
            parser.error("replay needs --folder and --output")
        result = replay(a.folder.resolve(), a.output.resolve(), a.fresh)
        print(json.dumps(result, indent=1))
        return bool(result["files_that_differ"])
    if a.config is None:
        parser.error("--config is needed")
    config = a.config.resolve()
    c = Config.load(config)
    now = a.now or datetime.now(UTC)
    if now.tzinfo is None:
        parser.error("--now needs a time zone")
    day = a.day or now.astimezone(ET).date()
    if a.command == "status":
        found, state = problems(c, now)
        print(json.dumps({**state, "problems": found}, indent=1))
        return bool(found)
    extra = {"capture": str(a.capture.resolve()) if a.capture else None,
             "allow_missing": a.allow_missing, "accept_lost_rows": a.accept_lost_rows,
             "accept_stale_movements": a.accept_stale_movements,
             "clock_given": a.now is not None or a.day is not None}  # fmt: skip
    try:
        with only_one(c.output):
            damaged = []
            last = newest(c.output, day)
            if last:  # in case it was cut off just before this
                try:
                    serve(c.output, last)
                except (OSError, ValueError) as error:  # it never stops a new build
                    damaged.append(str(error))
                    if a.command != "tick":  # a tick reports it with its health check
                        alert(c.output, damaged[0])
            # Before a new run, which can take until after the next tip-off.
            _, wrong = sign(c, extra["clock_given"])
            wanted = due(c, day, now) if a.command == "tick" else a.command
            if wanted is None:
                print("nothing is due")
                return watch(c, now, [*damaged, *wrong, *show(c)])
            show(c)  # in case the last try failed; it is tried again after the run
            note(c.output, f"{wanted} for {day} started")
            made = (
                nightly(c, config, day, now, extra) if wanted == "nightly"
                else refresh(c, config, day, now, extra["clock_given"])
            )  # fmt: skip
            record = json.loads((made / "done.json").read_text())
            note(c.output, f"{wanted} for {day} finished: " + ("no games today" if record["no_games"] else f"{made.name}, {record.get('seconds', 0) / 60:.0f} minutes"))  # noqa: E501  # fmt: skip
            signed, wrong = sign(c, extra["clock_given"])
            if not (c.output / "library").is_dir():
                note(c.output, "no site was built: the library of past seasons is missing")
            wrong += show(c)
            if wanted == "nightly":
                wrong += tidy(c.output)
            if a.command == "tick":
                bad = watch(c, a.now or datetime.now(UTC), [*damaged, *wrong])
            else:
                bad = False
                for problem in wrong:
                    alert(c.output, problem)
    except Busy as reason:
        if a.command != "tick":
            return broken(c, a.command, day, reason, now)
        note(c.output, f"skipped: {reason}")
        return 0
    except Waiting as reason:
        if a.command == "tick" and now.astimezone(ET).hour < SOURCE_DUE:
            note(c.output, f"waiting: {reason}")
            print(f"waiting: {reason}")
            return 0
        return broken(c, a.command, day, reason, now)
    except Exception as error:  # every failure must reach the alert file
        return broken(c, a.command, day, error, now)
    print(json.dumps({"folder": str(made), "witness": signed, **record}))
    return bad


if __name__ == "__main__":
    raise SystemExit(main())
