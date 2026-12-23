"""Forecast games while they are played, from play-by-play files that something else saves (#803).

``python -m bil.live.watch --live DIR --feed FOLDER`` looks at ``FOLDER/<game id>.json`` every few
seconds and writes to ``DIR/inplay``:

* ``now.json``: the newest forecast of each game, which the site reads;
* ``<day>/<game id>.json``: the game's chart so far;
* ``<day>/<game id>.jsonl``: a log of every forecast with its times, to be scored later.

It asks no web site for anything. The files are in the league's live format, and whoever saves them
must save or touch each one at every check, since a file's age is how we know that the feed lives.
``--score`` scores the logs of finished games. docs/research/m13-inplay.md has the details.
"""

from __future__ import annotations

import argparse
import json
import os
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from bil.live import feed, replay
from bil.site import inplay
from bil.site.source import Edition

EVERY = 5.0  # seconds between looks
PROBLEMS = (inplay.Broken, ValueError, KeyError, TypeError, AttributeError)


@dataclass
class Game:
    """One of the day's games. ``row`` is the newest forecast that made sense."""

    id: str
    home: int
    away: int
    margin: float
    total: float
    row: dict[str, Any] | None = None
    stamp: int = 0  # the file as last read
    seen: tuple[datetime, int] | None = None  # the newest action read, and how many there were

    def read(self, path: Path, now: datetime) -> list[dict[str, Any]] | None:
        """The whole game so far, if the file has news. Otherwise only the times change."""
        try:
            stamp = path.stat().st_mtime_ns
            if stamp == self.stamp:
                return None
            text = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        self.stamp = stamp
        received = datetime.fromtimestamp(stamp / 1e9, UTC).isoformat(timespec="milliseconds")
        try:
            sent = json.loads(text)["game"]
            if str(sent["gameId"]) != self.id:
                raise ValueError(f"the file is about game {sent['gameId']}")
            actions = sent["actions"]
            newest = feed.happened(actions)
            if not actions or newest is None:
                return None
            if self.seen and newest < self.seen[0] and len(actions) < self.seen[1]:
                raise ValueError("the feed sent an older file")
            events = feed.events(actions, self.home, self.away)
            rows = list(inplay.timeline(events, self.margin, self.total, inplay.load()))
        except PROBLEMS as error:
            if self.row:
                self.row |= {"problem": str(error)[:200]}
            return None
        self.seen = newest, len(actions)
        self.row = {
            **rows[-1], "problem": None, "received": received, "happened": newest.isoformat(),
            "made": now.isoformat(timespec="milliseconds"),
        }  # fmt: skip
        return rows


@dataclass
class Watch:
    live: Path
    feed: Path
    games: dict[str, Game] = field(default_factory=dict)
    day: str = ""
    pointer: str = ""

    @property
    def folder(self) -> Path:
        return self.live / "inplay"

    def slate(self) -> None:
        """The day's games from the newest export. A game that has begun keeps its forecast."""
        text = (self.live / "latest.json").read_text()
        if text == self.pointer:
            return
        e = Edition.open(self.live)
        day = e.day.isoformat()
        if day != self.day:
            self.games, self.day = {}, day
            (self.folder / day).mkdir(parents=True, exist_ok=True)
        for g in e.table("games"):
            i = g["game_id"]
            if i in self.games and self.games[i].row:
                continue
            margin, total = g["margin"], g["total"]
            log = self.folder / day / f"{i}.jsonl"
            if log.exists():  # the watcher was started again during the game
                first = json.loads(log.read_text().partition("\n")[0])
                margin, total = first["before"]["margin"], first["before"]["total"]
            self.games[i] = Game(i, g["home_team_id"], g["away_team_id"], margin, total)
        self.pointer = text

    def look(self, now: datetime) -> int:
        """One look at every file. Returns how many games had news."""
        self.slate()
        news = 0
        for g in self.games.values():
            before = g.row and g.row["number"], g.row and g.row["over"]
            rows = g.read(self.feed / f"{g.id}.json", now)
            if rows is None or g.row is None:
                continue
            _replace(self.folder / self.day / f"{g.id}.json", {"points": replay.points(rows)})
            if (g.row["number"], g.row["over"]) == before:
                continue
            news += 1
            line = {"game": g.id, "before": {"margin": g.margin, "total": g.total}, **g.row}
            with (self.folder / self.day / f"{g.id}.jsonl").open("a", encoding="utf-8") as log:
                log.write(json.dumps(line, allow_nan=False) + "\n")
        _replace(self.folder / "now.json", {
            "day": self.day, "checked": now.isoformat(timespec="milliseconds"),
            "games": {g.id: g.row for g in self.games.values() if g.row},
        })  # fmt: skip
        return news


def _replace(path: Path, made: Mapping[str, Any]) -> None:
    temporary = path.with_suffix(".new")
    temporary.write_text(json.dumps(made, allow_nan=False) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def score(folder: Path) -> dict[str, Any]:
    """Every logged forecast of the games that ended, and how late the feed was."""
    rows: list[tuple[str, float, bool]] = []
    late: list[float] = []
    ours: list[float] = []
    games = 0
    for path in sorted(folder.glob("*/*.jsonl")):
        lines = [json.loads(text) for text in path.read_text(encoding="utf-8").splitlines()]
        if not lines[-1]["over"]:
            continue
        games += 1
        won = lines[-1]["home"] > lines[-1]["away"]
        minute = -1.0
        for r in lines:
            happened, received, made = (datetime.fromisoformat(r[k]) for k in ("happened", "received", "made"))  # noqa: E501  # fmt: skip
            late.append((received - happened).total_seconds())
            ours.append((made - received).total_seconds())
            if not r["over"] and r["left"] > 0 and r["played"] // 60 > minute:
                minute = r["played"] // 60
                rows.append((inplay.part(r["state"]), r["win"], won))
    return {"games": games, "feed_seconds": _spread(late), "our_seconds": _spread(ours),
            **replay.report(rows)}  # fmt: skip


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
        print(json.dumps(score(a.live / "inplay"), indent=1))
        return
    if not a.feed or not a.feed.is_dir():
        parser.error("--feed must be a folder")
    watch = Watch(a.live, a.feed)
    while True:
        watch.look(datetime.now(UTC))
        time.sleep(a.every)


if __name__ == "__main__":
    main()
