"""How ESPN's plays compare with the league's own live file, offline (#940).

``python -m bil.evaluation.live_feed_940 --espn DIR --pairs FILE --league CSV`` reads finished
2025-26 games: ESPN's summaries (``<event id>.json``, from the hoopR-nba-raw copy on GitHub), lines
of ``event id, game id``, and the archived league files. It compares the state of each game every
30 seconds of play, and sends the summaries again as they grew, once a minute.
"""

from __future__ import annotations

import argparse
import csv
import json
from bisect import bisect_right
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np

from bil.data import live_pbp
from bil.evaluation.m13_inplay import _teams
from bil.live import feed
from bil.site import inplay

MARK = 30.0  # seconds of play between two comparisons
BEFORE = 4.0, 226.0  # an ordinary pregame margin and total
Seen = list[tuple[tuple[int, float], dict[str, float], float]]


def states(events: Sequence[inplay.Event], fit: Mapping[str, Any]) -> tuple[inplay.Tracker, Seen]:
    t, out = inplay.Tracker(), []
    for e in events:
        t.add(e)
        s = t.state()
        out.append(((t.period, -t.left), s, inplay.forecast(s, *BEFORE, fit, t.over)["win"]))
    return t, out


def polls(summary: dict[str, Any], count: Counter[str]) -> None:
    """The game as it grew, by the time ESPN gives each play."""
    plays = summary["plays"]
    at = [datetime.fromisoformat(p["wallclock"].replace("Z", "+00:00")) for p in plays]
    game = summary["header"]["competitions"][0] | {"status": {"type": {"completed": False}}}
    now = min(at) + timedelta(seconds=30)
    while now < max(at):
        sent = {"header": {"competitions": [game]}, "plays": [p for p, t in zip(plays, at, strict=True) if t <= now]}  # noqa: E501  # fmt: skip
        now += timedelta(minutes=1)
        count["polls"] += 1
        tracker = inplay.Tracker()
        try:
            for e in feed.events(live_pbp.league(sent, "", 1, 2)["game"]["actions"], 1, 2):
                tracker.add(e)
        except ValueError:
            count["refused_polls"] += 1
        else:
            count["held_polls"] += tracker.doubt is not None  # the watcher waits for the next play


def compare(espn: Path, pairs: Path, league: Path) -> dict[str, Any]:
    games = [line.split() for line in pairs.read_text().splitlines()]
    wanted = {g for _, g in games}
    sent: dict[str, list[dict[str, Any]]] = defaultdict(list)
    with league.open(newline="", encoding="utf-8") as handle:
        for r in csv.DictReader(handle):
            if (game := r["gameId"].zfill(10)) in wanted:
                sent[game].append({k: None if v in ("", "NA") else v for k, v in r.items()})
    fit = inplay.load()
    count: Counter[str] = Counter()
    same: Counter[str] = Counter()
    gaps: list[float] = []
    broken: list[str] = []
    for event, game in games:
        theirs = sorted(sent[game], key=lambda a: int(a["orderNumber"]))
        home, away = _teams(theirs)
        summary = json.loads((espn / f"{event}.json").read_text())
        count["games"] += 1
        if count["games"] % 2:
            polls(summary, count)
        real, there = states(feed.events(theirs, home, away), fit)
        try:
            actions = live_pbp.league(summary, game, home, away)["game"]["actions"]
            mine, here = states(feed.events(actions, home, away), fit)
        except inplay.Broken as error:
            broken.append(f"{game}: {error}")
            continue
        count["same_final"] += mine.over and real.over and mine.score == real.score
        times = [[k for k, _, _ in seen] for seen in (here, there)]
        for period in range(1, real.period + 1):
            length = inplay.QUARTER if period <= 4 else inplay.OVERTIME
            for left in np.arange(length - MARK - 0.5, 0, -MARK).tolist():
                i, j = (bisect_right(t, (period, -left)) - 1 for t in times)
                if min(i, j) < 0:
                    continue
                count["marks"] += 1
                same.update(k for k, v in here[i][1].items() if k != "left" and v == there[j][1][k])
                gaps.append(abs(here[i][2] - there[j][2]))
    return {
        **count, "broken": broken, "same": {k: v / count["marks"] for k, v in same.items()},
        "win_chance_gap": {f"p{q}": float(np.percentile(gaps, q)) for q in (50, 95, 99, 100)},
    }  # fmt: skip


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    for name in ("espn", "pairs", "league"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    a = parser.parse_args()
    print(json.dumps(compare(a.espn, a.pairs, a.league), indent=1))


if __name__ == "__main__":
    main()
