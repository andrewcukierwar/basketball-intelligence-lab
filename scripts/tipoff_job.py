"""One look at the announced fives, a tip-off forecast for each, and its signature (#932).

    PYTHONPATH=RUNTIME/src python -B tipoff_job.py --config FILE --lineups DIR

launchd runs this every five minutes with the code and environment of the live runner, so it always
reads passes made by the same code. It saves the fives of the NBA's daily lineups file, runs
``bil.live.tipoff``, then has an outside service sign the hash of each new receipt before tip.

One file on stats.nba.com has the lineups of all games of a day. A team's lineup is first
"Expected", a guess that is not used, and later "Confirmed", then with every player marked active or
inactive. ``DIR/<day>.json`` keeps the confirmed fives and the inactive players, and ``DIR/objects``
every answer unchanged. The forecast uses both the confirmed fives and the inactive list.

Requests go through ``bil.data.local_capture.PoliteClient`` with the repository's shared headers
(ADR-0051). A missing or failed answer clears stale fives for this look and is tried again on the
next five-minute tick.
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

from bil.data import local_capture
from bil.evaluation import rfc3161_receipts
from bil.live import tipoff
from bil.live.steps import Config

DAILY_FILE = "https://stats.nba.com/js/data/leaders/00_daily_lineups_{day:%Y%m%d}.json"
SOURCE = "stats.nba.com daily lineups"
AHEAD = timedelta(minutes=60)
Clock = Callable[[], datetime]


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
    client = local_capture.PoliteClient(fetcher=fetch, max_retries=1)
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
    except tipoff.TipoffError as reason:
        if "no finished nightly build" in str(reason):  # every night until about 8:40
            return 0
        print(reason, file=sys.stderr)
        return 1
    if said["seen"] or said["signed"]:
        print(json.dumps(said))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
