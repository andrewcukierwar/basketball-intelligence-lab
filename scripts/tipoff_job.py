"""One look at the announced fives, a tip-off forecast for each, and its signature (#932).

    PYTHONPATH=RUNTIME/src python -B tipoff_job.py --config FILE --lineups DIR

launchd runs this every five minutes with the code and environment of the live runner, so it always
reads passes made by the same code. It runs ``bil.data.tipoff_lineups`` and ``bil.live.tipoff`` one
after the other, then has an outside service sign the hash of each new receipt before tip.

It says that it is a program: it never pretends to be a browser. cdn.nba.com may refuse that. After a refusal
it waits ``WAIT``, stops for the day after ``DAILY`` and altogether after ``DAYS`` days on which every
answer was a refusal. ``DIR/answers.json`` counts the answers. Delete it to try again.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from collections.abc import Callable, Mapping
from datetime import UTC, date, datetime, timedelta
from http.client import HTTPException
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError

from bil.data import local_capture, tipoff_lineups
from bil.evaluation import rfc3161_receipts
from bil.live import tipoff
from bil.live.steps import Config

HEADERS = {
    "User-Agent": "lineup-reader/1.0 (automated; private research)",
    "Accept": "application/json",
}
REFUSED = frozenset({401, 403, 429, 451})  # a file that is not there yet may also answer 403
WAIT, DAILY, DAYS = timedelta(minutes=20), 3, 3
Clock = Callable[[], datetime]


class StateError(RuntimeError):
    """The count of answers cannot be read or kept. Nobody is asked then."""


def state(path: Path) -> dict[str, dict[str, Any]]:
    """The answers and refusals of each day, checked in full."""
    if not path.exists():
        return {}
    try:
        held: dict[str, dict[str, Any]] = json.loads(path.read_text())
        for day, d in held.items():
            date.fromisoformat(day)
            if type(d["answers"]) is not int or d["answers"] < 0 or type(d["refusals"]) is not list:
                raise TypeError(f"{day} is malformed")
            for r in d["refusals"]:
                if datetime.fromisoformat(r["at"]).tzinfo is None:
                    raise ValueError(f"{day} has a time without a zone")
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        raise StateError(f"{path} is damaged: {error!r}") from error
    return dict(sorted(held.items()))


class Door:
    """Sends the requests, and stops asking when the host refuses."""

    def __init__(self, path: Path, day: date, clock: Clock, fetch: local_capture.Fetcher) -> None:
        self.path, self.clock, self.fetch, self.held = path, clock, fetch, state(path)
        self.today = self.held.setdefault(day.isoformat(), {"answers": 0, "refusals": []})

    def over(self) -> bool:
        days = [d for d in self.held.values() if d["answers"] or d["refusals"]][-DAYS:]
        return len(days) == DAYS and not any(d["answers"] for d in days)

    def shut(self) -> str | None:
        if self.over():
            return f"stopped: only refusals on the last {DAYS} days"
        said = self.today["refusals"]
        if len(said) >= DAILY:
            return "stopped for today: refused"
        if said and self.clock() - datetime.fromisoformat(said[-1]["at"]) < WAIT:
            return "waiting after a refusal"
        return None

    def __call__(
        self, url: str, headers: Mapping[str, str], timeout: int
    ) -> local_capture.FetchResponse:
        if reason := self.shut():
            raise URLError(reason)
        # Until the host has answered, the request counts as refused. So a crash, or a count that
        # cannot be kept, makes the job ask less and never more.
        row: dict[str, Any] = {"at": self.clock().isoformat(), "url": url, "status": None}
        self.today["refusals"].append(row)
        self.save()
        try:
            found = self.fetch(url, HEADERS, timeout)
        except HTTPError as error:
            if error.code not in REFUSED:
                self.today["refusals"].remove(row)
                self.save()
                raise
            row["status"] = error.code
            row["server"] = error.headers.get("Server") if error.headers else None
            self.save()  # before reading the page, which can hang
            if self.over():  # the one refusal that needs the maintainer
                print(
                    f"the job has stopped: only refusals on {DAYS} days, last {url}",
                    file=sys.stderr,
                )
            try:
                row["body"] = error.read(600).decode("utf-8", "replace")
            except (OSError, HTTPException) as broken:
                row["body"] = f"not read: {broken}"
            self.save()
            raise
        except (OSError, HTTPException):  # no connection: the host said nothing
            self.today["refusals"].remove(row)
            self.save()
            raise
        self.today["refusals"].remove(row)
        self.today["answers"] += 1
        self.save()
        return found

    def save(self) -> None:
        new = self.path.with_suffix(".new")
        try:
            new.write_text(json.dumps(self.held, indent=1) + "\n")
            os.replace(new, self.path)
        except OSError as error:  # not an OSError: the collector takes those for a lost connection
            raise StateError(f"{self.path} cannot be written: {error}") from error


def sign(folder: Path, clock: Clock, witness: Callable[..., Any]) -> dict[str, str]:
    """Sign every receipt that has no signature yet and whose game has not begun."""
    said = {}
    for path in sorted(folder.glob("*.json")):
        done = path.with_suffix(".tsr")
        tip = datetime.fromisoformat(json.loads(path.read_text())["tip_utc"])
        if done.exists() or clock() >= tip:
            continue
        try:
            with tempfile.TemporaryDirectory(prefix=".signing-", dir=folder) as name:
                at, authority, _ = witness(Path(name), path)
                if at >= tip:
                    raise ValueError(f"the signature came after tip: {at.isoformat()}")
                for suffix in (".tsq", ".tsr"):  # the signature last: it marks the pair as whole
                    os.replace(Path(name) / f"{path.stem}{suffix}", path.with_suffix(suffix))
            said[path.name] = f"{authority} {at.isoformat()}"
        except Exception as error:  # the next look tries again
            said[path.name] = f"not signed: {error}"
            print(f"{path.name} was not signed: {error}", file=sys.stderr)
    return said


def look(
    c: Config,
    lineups: Path,
    clock: Clock = lambda: datetime.now(UTC),
    fetch: local_capture.Fetcher = local_capture.urllib_fetch,
    witness: Callable[..., Any] = rfc3161_receipts.timestamp_with_fallback,
) -> dict[str, Any]:
    """What was seen, written and signed. Without a game near its tip it asks nobody."""
    day = clock().astimezone(tipoff.ET).date()
    slate = tipoff.todays(tipoff.newest_pass(c.output, day)[0])
    door = Door(lineups / "answers.json", day, clock, fetch)
    client = local_capture.PoliteClient(fetcher=door, max_retries=1)
    seen = tipoff_lineups.collect(slate, day, lineups, client, clock)
    out: dict[str, Any] = {"at": clock().isoformat(timespec="seconds"), "seen": seen}
    if "both fives" in seen.values():
        out |= tipoff.run(c, lineups, clock(), clock)
    out["signed"] = sign(c.output / "tipoff" / day.isoformat(), clock, witness)
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--lineups", type=Path, required=True)
    parser.add_argument("--check", action="store_true", help="only read the config")
    a = parser.parse_args()
    if a.check:
        Config.load(a.config)
        return 0
    try:
        with tipoff.alone(a.lineups):
            said = look(Config.load(a.config), a.lineups)
    except (tipoff.TipoffError, StateError) as reason:
        if "no finished nightly build" in str(reason):  # every night until about 8:40
            return 0
        print(reason, file=sys.stderr)
        return 1
    if said["seen"] or said["signed"]:
        print(json.dumps(said))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
