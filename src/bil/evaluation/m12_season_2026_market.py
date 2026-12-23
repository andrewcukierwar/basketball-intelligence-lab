"""Betting-line diagnostics for #864, run only after the season is scored. Never a model input.

Reads the scored run's forecasts and #861's stored DraftKings open and close. Reports gaps and
shares, never a line. No choice between models depends on this file.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bil.data import market_eval_season as stored
from bil.data.pilot_sources import sha256_file
from bil.evaluation import m12_early as early
from bil.evaluation import m12_live_season as live
from bil.evaluation import m12_season_2026 as run
from bil.evaluation.m12_panels import paired_bootstrap
from bil.evaluation.sub13_development import write

FloatArray = NDArray[np.float64]
ARMS = (*run.CANDIDATES, "pure", "plain")


def movement(model: FloatArray, opened: FloatArray, closed: FloatArray, weeks: NDArray[np.int64]) -> dict[str, Any]:  # noqa: E501  # fmt: skip
    """Does the line move from open to close toward the model's forecast?

    ``signed`` is #783's measure: mean movement toward the model, in points, over every game where
    the two disagree, moved or not. ``slope`` is the points of movement per point of disagreement.
    ``toward`` is the share of moved games that moved the model's way.
    """
    gap, move = model - opened, closed - opened
    some, moved = gap != 0, (move != 0) & (gap != 0)
    return {
        "signed": ratio(np.sign(gap) * move, some, weeks),
        "slope": ratio(gap * move, gap**2, weeks),
        "toward": ratio(moved & (np.sign(gap) == np.sign(move)), moved, weeks),
    }


def ratio(top: Any, bottom: Any, weeks: NDArray[np.int64]) -> dict[str, Any]:
    """sum(top) / sum(bottom) with a week-clustered interval.

    A draw whose weeks hold no eligible game has no ratio and is left out of the interval.
    """
    _, at = np.unique(weeks, return_inverse=True)
    a = np.bincount(at, np.asarray(top, dtype=np.float64))
    b = np.bincount(at, np.asarray(bottom, dtype=np.float64))
    if not b.sum() > 0:
        return {"value": None, "ci95": None, "total": 0.0}
    pick = np.random.default_rng(535).integers(0, a.size, (10_000, a.size))
    x, y = a[pick].sum(1), b[pick].sum(1)
    draws = x[y > 0] / y[y > 0]
    return {
        "value": float(a.sum()) / float(b.sum()),
        "ci95": np.quantile(draws, [0.025, 0.975]).tolist(),
        "total": float(b.sum()),
    }


def block(games: Sequence[Any], made: Mapping[str, Mapping[int, Any]], quotes: Mapping[str, Mapping[int, float]]) -> dict[str, Any]:  # noqa: E501  # fmt: skip
    some = [g for g in games if all(g.game_id in q for q in quotes.values())]
    y = np.array([g.margin for g in some], dtype=np.float64)
    weeks = np.array([g.week_monday_ord for g in some], dtype=np.int64)
    line = {k: np.array([q[g.game_id] for g in some]) for k, q in quotes.items()}
    out: dict[str, Any] = {
        "games": len(some),
        "without_lines": len(games) - len(some),
        "line_rmse": {k: float(np.sqrt(np.mean((y - v) ** 2))) for k, v in line.items()},
        "arms": {},
    }
    for name in ARMS:
        p = np.array([made[name][g.game_id].margin for g in some])
        out["arms"][name] = {
            **{f"minus_{k}": dict(paired_bootstrap(y, p, v, weeks)) for k, v in line.items()},
            "movement": movement(p, line["open"], line["close"], weeks),
        }
    return out


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("forecasts", "lines", "history"):
        parser.add_argument(f"--{flag}", type=Path, required=True)
    a = parser.parse_args(argv)
    scored = json.loads((a.forecasts / "results.json").read_text())
    if run.check_seal(a.forecasts)["files"] != scored["files"]:
        raise ValueError("the scored forecasts are not the sealed ones")
    made, _ = run.load_forecasts(a.forecasts)
    pool = live.load(a.forecasts / "shared.pkl").pool
    held = stored.lines(a.lines)
    now: dict[str, dict[int, float]] = {"open": {}, "close": {}}
    for game, phases in held.items():
        for phase, values in now.items():
            spread = phases[phase]["spread"]  # the home line, negative for a favourite
            if spread is not None:
                values[int(game)] = -spread
    old = early.lines(a.history)
    last = max(g.day for g in pool)
    seasons = {s: run.through(pool, s, last) for s in run.HISTORY if s != 2020}
    have = {s: v for s, v in seasons.items() if sum(g.game_id in old["open"] for g in v) >= 200}
    record = {
        "issue": 864,
        "diagnostic_only": True,
        "results_sha256": sha256_file(a.forecasts / "results.json"),
        "lines_sha256": sha256_file(a.lines / "betting_lines.parquet"),
        "season": block([g for g in pool if g.season == run.YEAR], made, now),
        "same_dates": {str(s): block(v, made, old) for s, v in have.items()},
        "all_history": block([g for g in pool if g.season in run.HISTORY], made, old),
    }
    write(a.forecasts / "market.json", record)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
