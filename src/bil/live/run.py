"""Run a night's build, refresh it before tip-off, and check its health (#865).

    python -m bil.live.run tick --config FILE       # what the scheduled job calls
    python -m bil.live.run nightly|refresh|status --config FILE
    python -m bil.live.run replay --config FILE --folder RUN --output NEW

``tick`` does whatever is due and is safe to repeat. Every step is a separate process, so memory is
returned between them. If one fails, the rest stop, nothing is published, the last good export
stays in place and ``alerts.jsonl`` gets a line. See docs/refresh.md for recovery.
"""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import subprocess
import sys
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
from bil.live import export
from bil.live.steps import NO_GAMES, NOT_READY, Config

ET = ZoneInfo("America/New_York")
LIMIT = 3600.0  # seconds for one step
AT_ONCE = 3
THREADS = "2"
TRIES = 3  # failed nightly builds in one day before ``tick`` stops repeating them
REPORT_AGE = timedelta(hours=2)  # the store adds a report every hour from 9:05 to 22:05
MOVEMENT_AGE = timedelta(hours=36)
FIRST_TRY = 9  # New York hour; the job does nothing earlier
SOURCE_DUE = 14  # New York hour; the sources have updated between 7:30 and 13:50

NIGHTLY: dict[str, tuple[str, ...]] = {
    "season": (), "ratings": ("season",), "shared": ("ratings",), "prepare": ("shared",),
    "v10": ("shared",), "minutes": ("shared",), "played": ("shared",), "joint": ("prepare",),
    "totals": ("v10", "minutes"), "downstream": ("joint", "totals", "played"),
    "impact": ("v10",), "export": ("downstream", "impact"),
}  # fmt: skip
REFRESH: dict[str, tuple[str, ...]] = {
    "reports": (), "shared": ("reports",), "v10": ("shared",), "minutes": ("shared",),
    "played": ("shared",), "joint": ("shared",), "totals": ("v10", "minutes"),
    "downstream": ("joint", "totals", "played"), "export": ("downstream",),
}  # fmt: skip


class RunError(RuntimeError):
    pass


class Waiting(RunError):
    """Nothing is wrong yet: the source is late, or another run holds the lock."""


@dataclass
class _Running:
    process: subprocess.Popen[bytes]
    started: float


@dataclass
class Result:
    timings: dict[str, dict[str, float]] = field(default_factory=dict)
    no_games: bool = False


def run_steps(graph: Mapping[str, Sequence[str]], folder: Path, arguments: Sequence[str]) -> Result:
    """Run a graph of steps, at most ``AT_ONCE`` together. Any failure stops all of them."""
    logs = folder / "logs"
    logs.mkdir(parents=True)
    environment = {**os.environ, "VECLIB_MAXIMUM_THREADS": THREADS, "OMP_NUM_THREADS": THREADS}
    waiting, result = dict(graph), Result()
    running: dict[str, _Running] = {}
    try:
        while waiting or running:
            ready = [s for s, needs in waiting.items() if all(n in result.timings for n in needs)]
            for step in ready[: AT_ONCE - len(running)]:
                del waiting[step]
                with (logs / f"{step}.log").open("xb") as log:
                    process = subprocess.Popen(
                        [sys.executable, "-m", "bil.live.steps", step, *arguments],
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
            raise Waiting("another run is still going") from None
        yield


def alert(root: Path, message: str) -> None:
    line = json.dumps({"at": datetime.now(UTC).isoformat(timespec="seconds"), "message": message})
    with (root / "alerts.jsonl").open("a") as stream:
        stream.write(line + "\n")
    print(line, file=sys.stderr)


def finished(root: Path, day: date, kind: str) -> list[Path]:
    """Folders of this kind that ran to the end, oldest first."""
    return sorted(p.parent for p in (root / "runs" / day.isoformat()).glob(f"{kind}-*/done.json"))


def failures(root: Path, day: date) -> int:
    """Nightly builds that broke today. Waiting for a late source does not count."""
    return len(list((root / "runs" / day.isoformat()).glob("nightly-*/failed.json")))


def last_night(root: Path, before: date) -> Path | None:
    days = sorted((root / "runs").glob("*/nightly-*/season/684/ratings.csv"), reverse=True)
    for ratings in days:
        folder = ratings.parents[2]
        if date.fromisoformat(folder.parent.name) < before and (folder / "done.json").exists():
            return folder / "season"
    return None


def start(c: Config, config: Path, day: date, now: datetime, kind: str, extra: Mapping[str, Any]) -> Path:  # noqa: E501  # fmt: skip
    """One whole run in a new folder. ``run.json`` holds everything a replay needs."""
    stamp = now.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
    folder = c.output / "runs" / day.isoformat() / f"{kind}-{stamp}"
    private_output(folder)
    folder.mkdir(parents=True)
    settings = {"capture": None, "previous": None, "nightly": None, "allow_missing": [],
                "accept_lost_rows": False, **extra}  # fmt: skip
    write(folder / "run.json", {
        "kind": kind, "day": day.isoformat(), "now": now.isoformat(), "config": str(config),
        **settings,
    })  # fmt: skip
    arguments = ["--config", str(config), "--folder", str(folder), "--day", day.isoformat(),
                 "--now", now.isoformat()]  # fmt: skip
    for name in ("capture", "previous", "nightly"):
        if settings[name]:
            arguments += [f"--{name}", str(settings[name])]
    if settings["allow_missing"]:
        arguments += ["--allow-missing", *settings["allow_missing"]]
    if settings["accept_lost_rows"]:
        arguments += ["--accept-lost-rows"]
    began = time.monotonic()
    try:
        result = run_steps(NIGHTLY if kind == "nightly" else REFRESH, folder, arguments)
    except Waiting:
        raise
    except Exception as error:
        write(folder / "failed.json", {"error": str(error)})
        raise
    write(folder / "done.json", {
        "no_games": result.no_games, "seconds": round(time.monotonic() - began, 1),
        "steps": result.timings,
        "peak_gb_of_one_step": max((t["peak_gb"] for t in result.timings.values()), default=0),
    })  # fmt: skip
    return folder


def nightly(c: Config, config: Path, day: date, now: datetime, extra: Mapping[str, Any]) -> Path:
    previous = last_night(c.output, day)
    return start(c, config, day, now, "nightly", {
        "previous": str(previous) if previous else None, **extra,
    })  # fmt: skip


def refresh(c: Config, config: Path, day: date, now: datetime) -> Path:
    nights = finished(c.output, day, "nightly")
    if not nights:
        raise RunError(f"no finished nightly build for {day}")
    run = json.loads((nights[-1] / "run.json").read_text())
    return start(c, config, day, now, "refresh", {
        "nightly": str(nights[-1]), "capture": run["capture"],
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
        ready = now.astimezone(ET).hour >= FIRST_TRY and failures(c.output, day) < TRIES
        return "nightly" if ready else None
    if json.loads((nights[-1] / "done.json").read_text())["no_games"]:
        return None
    slate = json.loads((nights[-1] / "season/extension.json").read_text())["slate"]["games"]
    if not any(datetime.fromisoformat(g["tip"]) > now for g in slate):
        return None
    passes = [*nights, *finished(c.output, day, "refresh")]
    last = max(json.loads((p / "run.json").read_text())["now"] for p in passes)
    known = {p for p in live_reports.captures(c.reports, day, datetime.fromisoformat(last))}
    return "refresh" if set(live_reports.captures(c.reports, day, now)) - known else None


def problems(c: Config, now: datetime) -> tuple[list[str], dict[str, Any]]:
    """What is late or broken, for people and for the scheduled job's exit code."""
    day = now.astimezone(ET).date()
    found: list[str] = []
    state: dict[str, Any] = {"now": now.isoformat(), "day": day.isoformat()}
    nights = finished(c.output, day, "nightly")
    if not nights:
        found.append("today's nightly build has not finished")
        if failures(c.output, day) >= TRIES:
            found.append(f"it failed {TRIES} times, so tick no longer starts it")
    try:
        latest = last_export(c.output)
    except (RunError, export.ExportError, OSError) as error:
        return [*found, str(error)], state
    if latest is None:
        return [*found, "nothing has been published"], state
    state["latest"] = {
        k: latest[k] for k in ("folder", "day", "kind", "as_of", "data_through", "model")
    }  # noqa: E501
    if not nights or json.loads((nights[-1] / "done.json").read_text())["no_games"]:
        return found, state
    if latest["day"] != day.isoformat():
        found.append(f"the newest export is for {latest['day']}")
    if latest["data_through"] != (day - timedelta(days=1)).isoformat():
        found.append(f"game data stops at {latest['data_through']}")
    games = json.loads((Path(latest["folder"]) / "games.json").read_text())
    tips = [datetime.fromisoformat(g["tip_utc"]) for g in games]
    soon = [t for t in tips if now < t <= now + timedelta(hours=1)]
    seen = latest["reports"]["latest_report"]
    state["latest_report"] = seen
    if soon and (seen is None or now - datetime.fromisoformat(seen) > REPORT_AGE):
        found.append("a game starts within an hour and its injury report is old or missing")
    late = [g["game_id"] for g, t in zip(games, tips, strict=True)
            if t in soon and not (g["home_report_in"] and g["away_report_in"])]  # fmt: skip
    if late:
        found.append(f"a team has not submitted its report: {late}")
    receipt = json.loads((nights[-1] / "steps/season.json").read_text())["checks"]
    moved = datetime.fromisoformat(receipt["movement"]["observed"])
    if now - moved > MOVEMENT_AGE:
        found.append(f"the transactions page was last captured {moved.isoformat()}")
    return found, state


def witness(made: Path) -> str | None:
    """Have an outside service sign the export's hash and the time. Only the hash is sent."""
    receipt = made / "steps/export.json"
    if not receipt.exists():
        return None  # no games
    folder = Path(json.loads(receipt.read_text())["checks"]["folder"])
    at, authority, _ = rfc3161_receipts.timestamp_with_fallback(folder, folder / "manifest.json")
    return f"{authority} {at.isoformat()}"


def differences(a: Path, b: Path) -> list[str]:
    """Files that differ between two exports. Manifests hold clock times, so they are left out."""
    first, second = export.verify(a)["files"], export.verify(b)["files"]
    return sorted(k for k in first.keys() | second.keys() if first.get(k) != second.get(k))


def replay(c: Config, config: Path, folder: Path, output: Path) -> dict[str, Any]:
    """Build a finished nightly run again from its saved inputs. The files must be the same."""
    run = json.loads((folder / "run.json").read_text())
    if run["kind"] != "nightly":
        raise RunError("replay the nightly run that a refresh started from")
    settings = json.loads(config.read_text())
    output.mkdir(parents=True)
    copied = output / "config.json"
    copied.write_text(json.dumps({**settings, "output": str(output)}, indent=1) + "\n")
    day, now = date.fromisoformat(run["day"]), datetime.fromisoformat(run["now"])
    made = start(Config.load(copied), copied, day, now, "nightly", {
        "capture": run["capture"] or str(folder / "capture"), "previous": run["previous"],
        "allow_missing": run["allow_missing"], "accept_lost_rows": run["accept_lost_rows"],
    })  # fmt: skip
    pair = [Path(json.loads((f / "steps/export.json").read_text())["checks"]["folder"]) for f in (folder, made)]  # noqa: E501  # fmt: skip
    return {"first": str(pair[0]), "again": str(pair[1]), "files_that_differ": differences(*pair)}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("tick", "nightly", "refresh", "status", "replay"))
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--day", type=date.fromisoformat, help="default: today in New York")
    parser.add_argument("--now", type=datetime.fromisoformat, help="default: the clock")
    parser.add_argument("--capture", type=Path, help="use this capture; download nothing")
    parser.add_argument("--allow-missing", nargs="*", default=[], metavar="GAME")
    parser.add_argument("--accept-lost-rows", action="store_true")
    parser.add_argument("--folder", type=Path, help="replay: the finished run")
    parser.add_argument("--output", type=Path, help="replay: a new folder")
    a = parser.parse_args(argv)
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
    if a.command == "replay":
        if not a.folder or not a.output:
            parser.error("replay needs --folder and --output")
        result = replay(c, config, a.folder.resolve(), a.output.resolve())
        print(json.dumps(result, indent=1))
        return bool(result["files_that_differ"])
    extra = {"capture": str(a.capture.resolve()) if a.capture else None,
             "allow_missing": a.allow_missing, "accept_lost_rows": a.accept_lost_rows}  # fmt: skip
    try:
        with only_one(c.output):
            wanted = due(c, day, now) if a.command == "tick" else a.command
            if wanted is None:
                print("nothing is due")
                return 0
            made = nightly(c, config, day, now, extra) if wanted == "nightly" else refresh(c, config, day, now)  # noqa: E501  # fmt: skip
    except Waiting as reason:
        if a.command == "tick" and now.astimezone(ET).hour < SOURCE_DUE:
            print(f"waiting: {reason}")
            return 0
        alert(c.output, f"{a.command} for {day}: {reason}")
        return 1
    except Exception as error:  # every failure must reach the alert file
        c.output.mkdir(parents=True, exist_ok=True)
        alert(c.output, f"{a.command} for {day}: {error}")
        return 1
    signed = None
    if c.witness and a.now is None:  # a signature on a rebuilt past day would mean nothing
        try:
            signed = witness(made)
        except Exception as error:  # the export stands without it
            alert(c.output, f"no outside timestamp for {made.name} of {day}: {error}")
    print(
        json.dumps(
            {"folder": str(made), "witness": signed, **json.loads((made / "done.json").read_text())}
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
