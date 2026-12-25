"""One look at the announced fives, a tip-off forecast for each, and its signature (#932).

    PYTHONPATH=RUNTIME/src python -B tipoff_job.py --config FILE --lineups DIR

launchd runs this every five minutes with the code and environment of the live runner, so it always
reads passes made by the same code. It saves the fives of the NBA's daily lineups file, runs
``bil.live.tipoff``, then has an outside service sign the hash of each new receipt before tip.

One file on stats.nba.com has the lineups of all games of a day. A team's lineup is first
"Expected", a guess that is not used, and later "Confirmed", then with every player marked active or
inactive. ``DIR/<day>.json`` keeps the confirmed fives and the inactive players, and ``DIR/objects``
every answer unchanged. The forecast uses the fives only.

It says that it is a program: it never pretends to be a browser. The host may refuse that. After a refusal
it waits ``WAIT``, stops for the day after ``DAILY`` and altogether after ``DAYS`` days on which every
answer was a refusal. ``DIR/answers-stats.json`` counts the answers. Delete it to try again.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from http.client import HTTPException
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError

from bil.data import local_capture
from bil.evaluation import rfc3161_receipts
from bil.live import tipoff
from bil.live.steps import Config

HEADERS = {
    "User-Agent": "lineup-reader/1.0 (automated; private research)",
    "Accept": "application/json",
}
REFUSED = frozenset({401, 403, 429, 451})  # a file that is not there yet may also answer 403
WAIT, DAILY, DAYS = timedelta(minutes=20), 3, 3
DAILY_FILE = "https://stats.nba.com/js/data/leaders/00_daily_lineups_{day:%Y%m%d}.json"
SOURCE = "stats.nba.com daily lineups"
AHEAD = timedelta(minutes=60)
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


def confirmed(
    payload: bytes, slate: Sequence[Mapping[str, Any]]
) -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
    """The fives and inactive players of games not yet begun, and why others have none."""
    listed = {str(g["gameId"]): g for g in json.loads(payload)["games"]}
    found: dict[str, dict[str, Any]] = {}
    said: dict[str, str] = {}
    for g in slate:
        game = g["game_id"]
        if game not in listed:
            said[game] = "not in the file"
            continue
        row = listed[game]
        if row["gameStatus"] != 1:
            said[game] = "it has started"
            continue
        five: dict[str, list[int]] = {}
        out: dict[str, list[int]] = {}
        stamps: dict[str, list[str]] = {}
        sure = True
        for side in (row["homeTeam"], row["awayTeam"]):
            team, players = str(side["teamId"]), side["players"]
            sure &= bool(players) and all(p["lineupStatus"] == "Confirmed" for p in players)
            five[team] = [p["personId"] for p in players if p["position"]]
            out[team] = sorted(p["personId"] for p in players if p["rosterStatus"] == "Inactive")
            stamps[team] = sorted({str(p["timestamp"]) for p in players})
        if not sure:
            said[game] = "not confirmed yet"
        elif tipoff.fives(five, g["home"], g["away"]) is None or any(
            set(five[t]) & set(out[t]) for t in five
        ):
            said[game] = "confirmed, but without five active starters for both teams"
        else:
            said[game] = "both fives"
            found[game] = {"fives": five, "inactive": out, "stamps": stamps}
    return found, said


def collect(
    slate: Sequence[Mapping[str, Any]],
    day: date,
    folder: Path,
    client: local_capture.PoliteClient,
    clock: Clock,
) -> dict[str, str]:
    """What the file says of each game near its tip. One request, or none without such a game."""
    tips = {g["game_id"]: datetime.fromisoformat(g["tip"]) for g in slate}
    near = [g for g in slate if timedelta(0) < tips[g["game_id"]] - clock() <= AHEAD]
    if not near:
        return {}
    began = clock()  # the lineups are as old as the request
    found: dict[str, dict[str, Any]] = {}
    try:
        answer = client.get(DAILY_FILE.format(day=day))
        local_capture.write_immutable_object(folder, answer.body)
        found, said = confirmed(answer.body, near)
    except (OSError, HTTPException) as error:  # refused, not there yet, or cut off
        said = {g["game_id"]: f"no answer: {error}" for g in near}
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        said = {g["game_id"]: f"the file cannot be read: {error!r}" for g in near}
    # Each look replaces the last one, even without an answer, so that no older five is carried over.
    while True:
        for game in [g for g in found if clock() >= tips[g]]:
            del found[game]
            said[game] = "it started before its five was saved"
        row = {"observed_utc": began.isoformat(), "source": SOURCE} | {
            name: {game: seen[key] for game, seen in found.items()}
            for name, key in (("games", "fives"), ("inactive", "inactive"), ("stamps", "stamps"))
        }
        new = folder / ".day.new"
        new.write_text(json.dumps(row, indent=1, sort_keys=True) + "\n")
        now = clock()
        if all(now < tips[g] for g in found):  # else a game began meanwhile: leave it out
            os.replace(new, folder / f"{day.isoformat()}.json")
            return said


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
    door = Door(lineups / "answers-stats.json", day, clock, fetch)
    client = local_capture.PoliteClient(fetcher=door, max_retries=1)
    seen = collect(slate, day, lineups, client, clock)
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
