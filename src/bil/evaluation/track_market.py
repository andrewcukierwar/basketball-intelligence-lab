"""How the season's closing lines did on the Track Record's games, as totals only (#895, ADR-0114).

Runs after the games are over. Reads #861's DraftKings open and close for private evaluation and
writes a few sums over many games: never a line, a price or anything about one game. The site reads
that file and never the lines. Nothing here reaches a rating, a forecast or a choice between models.

    python -m bil.evaluation.track_market --live OUTPUT     # writes OUTPUT/benchmarks/market.json

A closing line can use news up to tip-off, while the forecasts use reports from at least 30 minutes
before it. So the line is a hard yardstick, and not a like-for-like race.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import duckdb
import numpy as np

from bil.data import market_eval_season as stored
from bil.data.pilot_sources import sha256_file
from bil.site import build, impact_bench, record
from bil.site.source import Edition

FRESH = timedelta(hours=3)
#: with fewer games a total would say too much about single lines
FEWEST = 50
FEWEST_IN_A_BIN = 10
FEWEST_IN_A_WINDOW = 20  # the last 7 days have about 50 (#899)
#: two overlapping totals say as much about the games between them as a total of only those
FEWEST_APART = 10
DIGITS = {"rmse": 2, "log_loss": 3, "brier": 3, "winners": 3}

Lines = Mapping[str, Mapping[str, Mapping[str, float | None]]]


def chance(home: float, away: float) -> float:
    """The home team's chance in a pair of American moneylines, with the bookmaker's cut shared in
    proportion."""

    def raw(price: float) -> float:
        if abs(price) < 100:
            raise ValueError("not an American moneyline")
        return 100 / (price + 100) if price > 0 else -price / (100 - price)

    return raw(home) / (raw(home) + raw(away))


def closing(lines: Lines) -> dict[str, tuple[float, float]]:
    """Expected home margin and home win chance of every game with a whole close."""
    out = {}
    for game, phases in lines.items():
        close = phases["close"]
        spread, home, away = (close[k] for k in ("spread", "home_moneyline", "away_moneyline"))
        if spread is not None and home is not None and away is not None:
            out[game] = (-spread, chance(home, away))  # the home line is negative for a favourite
    return out


def whole(folder: Path) -> bool:
    """Whether a stored file can be read and is the one that was captured."""
    try:
        datetime.fromisoformat(json.loads((folder / "capture.json").read_text())["retrieved_at"])
        return bool(stored.lines(folder))
    except (OSError, ValueError, KeyError, duckdb.Error):
        return False


def newest_lines(root: Path, now: datetime, last_game: str, get: Callable[..., Any] = stored.capture) -> tuple[Path, str | None]:  # noqa: E501  # fmt: skip
    """The last stored file, after asking for a newer one if it is old. Keeps two."""
    folder = root / "benchmarks/market-eval-lines"  # a name that the lineage test guards
    held = [p for p in sorted(folder.glob("2*")) if whole(p)]
    failed = None
    if held:
        at = json.loads((held[-1] / "capture.json").read_text())["retrieved_at"]
        if now - datetime.fromisoformat(at) <= FRESH and last_game in stored.lines(held[-1]):
            return held[-1], None
    fresh = folder / ".new"  # gets its name once it is whole
    shutil.rmtree(fresh, ignore_errors=True)
    try:
        get(fresh, record_end(now))
        if len(stored.lines(fresh)) < (len(stored.lines(held[-1])) if held else 0):
            raise ValueError("the new line file has fewer games than the last")
        held.append(fresh.rename(folder / now.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")))
    except (OSError, ValueError) as error:
        shutil.rmtree(fresh, ignore_errors=True)
        if not held:
            raise
        failed = str(error)
    for old in held[:-2]:
        shutil.rmtree(old)
    return held[-1], failed


def record_end(now: datetime) -> int:
    return now.year + (now.month >= 7)


def gap(both: Sequence[record.Final], model: record.Made, close: record.Made) -> dict[str, float]:
    """The model's RMSE less the close's. The 95% range redraws whole days."""
    miss = np.array([[(m[g.game][0] - g.margin) ** 2 for m in (model, close)] for g in both])
    _, day = np.unique([g.day.toordinal() for g in both], return_inverse=True)
    sums = np.stack([np.bincount(day, v) for v in (*miss.T, np.ones(len(both)))])
    pick = np.random.default_rng(895).integers(0, sums.shape[1], (4000, sums.shape[1]))
    ours, theirs, count = sums[:, pick].sum(2)
    low, high = np.quantile(np.sqrt(ours / count) - np.sqrt(theirs / count), [0.025, 0.975])
    value = float(np.subtract(*np.sqrt(miss.mean(0))))
    return {"rmse": round(value, 2), "low": round(float(low), 2), "high": round(float(high), 2)}


def totals(done: Sequence[record.Final], arms: Mapping[str, record.Made], close: record.Made) -> dict[str, Any]:  # noqa: E501  # fmt: skip
    """The same scores for every forecaster on the games that have a closing line."""
    both = [g for g in done if g.game in close]
    out: dict[str, Any] = {"games": len(both), "without_line": len(done) - len(both),
                           "last": both[-1].day.isoformat() if both else None,
                           "rows": [], "calibration": [], "gap": None}  # fmt: skip
    if len(both) < FEWEST:
        return out
    for name, made in {**arms, "close": close}.items():
        scores = record.score(both, made)
        out["rows"].append({"key": name, **{k: round(scores[k], n) for k, n in DIGITS.items()}})
    out["gap"] = gap(both, arms["jalen"], close)
    out["calibration"] = [
        {**b, "forecast": round(b["forecast"], 2), "actual": round(b["actual"], 2)}
        for b in record.calibration(both, close) if b["games"] >= FEWEST_IN_A_BIN
    ]  # fmt: skip
    return out


class Published:
    """The samples whose closing-line totals the site shows. Refuses one that is small, or that
    differs from another in so few games that subtracting the two would tell about those."""

    def __init__(self) -> None:
        self.samples: list[set[str]] = []

    def __call__(self, sample: set[str]) -> bool:
        apart = [len(sample ^ other) for other in self.samples]
        if len(sample) < FEWEST_IN_A_WINDOW or any(0 < n < FEWEST_APART for n in apart):
            return False
        self.samples.append(sample)
        return True


def by_window(done: Sequence[record.Final], arms: Mapping[str, record.Made], close: record.Made, allowed: Published) -> dict[str, Any]:  # noqa: E501  # fmt: skip
    """The Track Record's windows with the close, on the games that have one."""
    days = {g.game: g.day for g in done}
    out = {}
    for name in reversed(record.WINDOWS):  # the season first
        # The window is set by the last game day of all games, not of those with a line.
        held = set(record.within(days, name))
        mine = [g for g in done if g.game in held and g.game in close]
        shown = {**arms, "close": close} if allowed({g.game for g in mine}) else {}
        made = record.windows(mine, shown)["season"]
        rows = [{"key": r["key"], "right": r["right"], **{k: round(r[k], n) for k, n in DIGITS.items()}}
                for r in made["rows"]]  # fmt: skip
        unpriced = sorted(held - close.keys())
        out[name] = {**made, "rows": rows, "without_line": len(unpriced), "unpriced": unpriced}
    return {name: out[name] for name in record.WINDOWS}


def bench(e: Edition, close: record.Made, allowed: Published) -> dict[str, Any] | None:
    """The close's margin error on Hoop Impact Bench's games, next to every rating's."""
    folder = e.root / "benchmarks/hib"
    try:
        held = impact_bench.bundle(folder)
        games, made = impact_bench.with_pregame(e, folder)
        priced = {**made, "close": {k: v[0] for k, v in close.items()}}
        return {"hib_sha256": held, "windows": impact_bench.margin_windows(games, priced, allowed)}
    except (OSError, ValueError):  # that page then goes without the close
        return None


def make(root: Path, now: datetime, get: Callable[..., Any] = stored.capture) -> dict[str, Any]:
    e = Edition.open(root)
    capture = e.capture()
    s = build.season(capture, e.day)
    done, arms = build.scored(e, s, capture)
    if not done:
        raise ValueError("no finished games yet")
    folder, failed = newest_lines(root, now, done[-1].game, get)
    close = closing(stored.lines(folder))
    allowed = Published()
    page = {
        "edition": sha256_file(e.export / "manifest.json"),
        "windows": by_window(done, arms, close, allowed), "bench": bench(e, close, allowed), "season": s.start, "retrieved_at": json.loads((folder / "capture.json").read_text())["retrieved_at"],  # noqa: E501
        "lines_sha256": sha256_file(folder / "betting_lines.parquet"), "fetch_failed": failed,
        **totals(done, arms, close),
    }  # fmt: skip
    path = root / "benchmarks/market.json"
    path.with_suffix(".new").write_text(json.dumps(page, allow_nan=False, indent=1) + "\n")
    os.replace(path.with_suffix(".new"), path)
    return page


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", type=Path, required=True, help="the nightly runner's output")
    page = make(parser.parse_args(argv).live, datetime.now(UTC))
    print(f"{page['games']} games, {page['without_line']} without a line"
          + (f"; kept old lines: {page['fetch_failed']}" if page["fetch_failed"] else ""))  # fmt: skip
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
