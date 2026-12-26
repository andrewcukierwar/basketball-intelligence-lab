"""Forecast games while they are played, from play-by-play files that something else saves (#803).

``python -m bil.live.watch --live DIR --feed FOLDER`` looks at ``FOLDER/<game id>.json`` every few
seconds and writes to ``DIR/inplay``:

* ``now.json``: each game's newest forecast and chart, in one file so that they always agree;
* ``<day>/<game id>.jsonl``: a log of every forecast with its times, to be scored later.

It asks no web site for anything. The files are in the league's live format, and whoever saves them
must save or touch each one at every check, since a file's age is how we know that the feed lives.
A file that cannot be read, contradicts itself or is older than one already seen changes nothing:
the last good forecast stays, marked as held. ``--score`` scores the logs of finished games.
docs/research/m13-inplay.md has the details.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from bil.live import feed, replay
from bil.site import inplay
from bil.site.source import Edition

EVERY = 5.0  # seconds between looks
BACK = 60.0  # seconds of play a correction may take back
ABANDON = timedelta(hours=12)  # after the first forecast of a game that never ends
RECENT = timedelta(days=2)  # logs of older days are not looked at
#: What a bad file can raise. It must not stop the other games.
PROBLEMS = (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError, ArithmeticError)
CHART = "points"


def now_utc() -> datetime:
    return datetime.now(UTC)


def _text(at: datetime) -> str:
    return at.astimezone(UTC).isoformat(timespec="milliseconds")


@dataclass
class Game:
    """One game. ``row`` is the newest forecast that made sense, with its chart."""

    id: str
    day: str
    home: int
    away: int
    margin: float
    total: float
    row: dict[str, Any] | None = None
    began: datetime | None = None
    trouble: str | None = None  # why the newest file was not used
    stamp: int = 0  # the file as last read

    @property
    def shown(self) -> dict[str, Any] | None:
        return self.row and {CHART: [], **self.row, "problem": self.trouble}

    def line(self, row: Mapping[str, Any]) -> str:
        """For the log, with all that a new watcher needs to go on."""
        before = {"margin": self.margin, "total": self.total, "home": self.home, "away": self.away}
        held = {k: v for k, v in row.items() if k != CHART}
        return json.dumps({"game": self.id, "before": before, **held}, allow_nan=False)

    @classmethod
    def resumed(cls, id_: str, day: str, said: Sequence[Mapping[str, Any]]) -> Game:
        """A game from its log, after the watcher was started again."""
        b = said[0]["before"]
        g = cls(id_, day, b["home"], b["away"], b["margin"], b["total"])
        g.row = {k: v for k, v in said[-1].items() if k not in ("game", "before")}
        g.began = datetime.fromisoformat(said[0]["made"])
        return g

    def digest(self, events: Sequence[inplay.Event]) -> str:
        held = repr((list(events), self.margin, self.total))
        return hashlib.sha256(held.encode()).hexdigest()[:16]

    def read(self, path: Path, clock: Callable[[], datetime], log: Path) -> bool:
        """Take the file if it is new and good. Returns whether the forecast changed.

        A forecast counts only once it is in the log, so what was shown can be scored.
        """
        try:
            stamp = path.stat().st_mtime_ns
            if stamp == self.stamp:
                return False
            text = path.read_bytes().decode()
            self.stamp = stamp
            made = self._made(json.loads(text)["game"], datetime.fromtimestamp(stamp / 1e9, UTC))
            self.trouble = None
            if made is None:
                return False
            if self.row and self.row["revision"] == made["revision"]:
                self.row = {**made, "made": self.row["made"]}
                return False
            row = {**made, "made": _text(clock())}
        except FileNotFoundError:
            return False
        except PROBLEMS as error:
            self.trouble = f"{type(error).__name__}: {error}"[:200]
            return False
        try:
            _append(log, self.line(row))
        except OSError as error:
            self.trouble, self.stamp = f"the log: {error}"[:200], 0  # tried again at the next look
            return False
        self.row, self.began = row, self.began or clock()
        return True

    def _made(self, sent: Mapping[str, Any], received: datetime) -> dict[str, Any] | None:
        if str(sent["gameId"]) != self.id:
            raise ValueError(f"the file is about game {sent['gameId']}")
        actions = sent["actions"]
        newest = feed.happened(actions)
        if not actions or newest is None:
            if self.row:
                raise ValueError("the feed lost its plays")
            return None
        version = feed.version(actions)
        events = feed.events(actions, self.home, self.away)
        rows = list(inplay.timeline(events, self.margin, self.total, inplay.load()))
        last = rows[-1]
        if last["checking"]:
            raise inplay.Broken("a new score does not follow from the one before it")
        digest = self.digest(events)
        if self.row:
            # A correction carries a new time. Without one, a file may only add lines at the end
            # or transition an unfinished game to ended at the final play's clock.
            seen = datetime.fromisoformat(self.row["version"])
            grown = self.digest(events[: self.row["events"]]) == self.row["revision"]
            finished = not self.row["over"] and last["over"]
            if version < seen or (version == seen and not grown and not finished):
                raise ValueError("the feed sent an older file")
            if last["played"] < self.row["played"] - BACK or (self.row["over"] and not last["over"]):  # noqa: E501  # fmt: skip
                raise ValueError("the game went back")
        return {
            **last, "events": len(events), "revision": digest, "version": version.isoformat(),
            "received": _text(received), "happened": newest.isoformat(), CHART: replay.points(rows),
        }  # fmt: skip


@dataclass
class Watch:
    live: Path
    feed: Path
    clock: Callable[[], datetime] = now_utc
    games: dict[str, Game] = field(default_factory=dict)
    day: str = ""
    pointer: str = ""

    @property
    def folder(self) -> Path:
        return self.live / "inplay"

    def log(self, g: Game) -> Path:
        return self.folder / g.day / f"{g.id}.jsonl"

    def slate(self) -> None:
        """The newest export's games. One that has begun keeps its forecast and is followed to its
        end, even past a new day."""
        text = (self.live / "latest.json").read_text()
        if text == self.pointer:
            return
        e = Edition.open(self.live)
        self.day = e.day.isoformat()
        (self.folder / self.day).mkdir(parents=True, exist_ok=True)
        held = self.games if self.pointer else self.unfinished()
        going = {i: g for i, g in held.items() if g.row and not g.row["over"]}
        today = {}
        for r in e.table("games"):
            i = r["game_id"]
            kept = self.games.get(i)
            if kept and kept.row:
                today[i] = kept
                continue
            g = Game(i, self.day, r["home_team_id"], r["away_team_id"], r["margin"], r["total"])
            said = records(self.log(g))
            today[i] = Game.resumed(i, self.day, said) if said else g
        self.games, self.pointer = going | today, text

    def unfinished(self) -> dict[str, Game]:
        """Games of earlier days that a stopped watcher was following."""
        out = {}
        for path in self.folder.glob("*/*.jsonl"):
            day = path.parent.name
            if day < self.day and day >= (date.fromisoformat(self.day) - RECENT).isoformat():
                said = records(path)
                if said and self.clock() - datetime.fromisoformat(said[0]["made"]) <= ABANDON:
                    out[path.stem] = Game.resumed(path.stem, day, said)
        return out

    def look(self) -> int:
        """One look at every file. Returns how many forecasts changed."""
        self.slate()
        news = 0
        for g in list(self.games.values()):
            news += g.read(self.feed / f"{g.id}.json", self.clock, self.log(g))
            if g.day != self.day and g.row and (
                g.row["over"] or (g.began and self.clock() - g.began > ABANDON)
            ):  # fmt: skip
                del self.games[g.id]
        mine = [g for g in self.games.values() if g.day == self.day]
        _replace(self.folder / "now.json", {
            "day": self.day, "checked": _text(self.clock()),
            "games": {g.id: g.shown for g in mine if g.row},
            "unread": {g.id: g.trouble for g in mine if g.trouble and not g.row},
        })  # fmt: skip
        return news


def records(path: Path) -> list[dict[str, Any]]:
    """A log's whole lines. A crash can leave part of one."""
    out = []
    try:
        lines = path.read_bytes().splitlines()
    except FileNotFoundError:
        return []
    for text in lines:
        try:
            out.append(json.loads(text))
        except ValueError:
            continue
    return [r for r in out if isinstance(r, dict) and "revision" in r and "home" in r["before"]]


def _append(path: Path, line: str) -> None:
    whole = not path.exists() or path.stat().st_size == 0 or path.read_bytes().endswith(b"\n")
    with path.open("a", encoding="utf-8") as log:
        log.write(("" if whole else "\n") + line + "\n")


def _replace(path: Path, made: Mapping[str, Any]) -> None:
    temporary = path.with_suffix(".new")
    temporary.write_text(json.dumps(made, allow_nan=False) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def score(folder: Path, finals: Mapping[str, tuple[int, int]] | None = None) -> dict[str, Any]:
    """Logged forecasts of the games that ended, and how late they were.

    ``finals`` are both teams' points from another source. A game that is not in it, or that ended
    otherwise in the log, is left out and counted. ``feed_seconds`` runs from the play to the saved
    file, and ``our_seconds`` from there to the forecast, both for the first file with that content. A reader's page asks every 10 seconds.
    """
    rows: list[tuple[str, float, bool]] = []
    late: list[float] = []
    ours: list[float] = []
    count = {"games": 0, "unfinished": 0, "unconfirmed": 0}
    for path in sorted(folder.glob("*/*.jsonl")):
        said = records(path)
        if not said or not said[-1]["over"]:
            count["unfinished"] += 1
            continue
        end = said[-1]["home"], said[-1]["away"]
        if finals is not None and finals.get(path.stem) != end:
            count["unconfirmed"] += 1
            continue
        count["games"] += 1
        for r in said:
            happened, received, made = (datetime.fromisoformat(r[k]) for k in ("happened", "received", "made"))  # noqa: E501  # fmt: skip
            late.append((received - happened).total_seconds())
            ours.append((made - received).total_seconds())
        rows += [(inplay.part(r["state"]), r["win"], end[0] > end[1]) for r in inplay.marks(said)]
    return {**count, "confirmed": finals is not None, "feed_seconds": _spread(late),
            "our_seconds": _spread(ours), **replay.report(rows)}  # fmt: skip


def _spread(values: Sequence[float]) -> dict[str, float]:
    order = sorted(values)
    return {
        f"p{q}": round(order[min(len(order) * q // 100, len(order) - 1)], 2) for q in (50, 90, 99)
    } if order else {}  # fmt: skip


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", type=Path, required=True, help="the nightly runner's output")
    parser.add_argument("--feed", type=Path, help="the folder of saved play-by-play files")
    parser.add_argument("--every", type=float, default=EVERY)
    parser.add_argument("--score", action="store_true", help="score the logs and stop")
    a = parser.parse_args()
    if a.score:
        finals = replay.finals(Edition.open(a.live).capture())
        print(json.dumps(score(a.live / "inplay", finals), indent=1))
        return
    if not a.feed or not a.feed.is_dir():
        parser.error("--feed must be a folder")
    watch = Watch(a.live, a.feed)
    while True:
        try:
            watch.look()
        except PROBLEMS as error:  # an export that is being written; the next look tries again
            print(f"{now_utc():%H:%M:%S} {type(error).__name__}: {error}", file=sys.stderr)
        time.sleep(a.every)


if __name__ == "__main__":
    main()
