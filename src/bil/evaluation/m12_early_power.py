"""How many games the early-line test needs (#783). Scoring only; reads no line as an input.

Compares #833's saved 24-hour forecasts with stored opening and closing spreads (ADR-0084).
Exploratory: seen after #833's results, and used only to size a future sealed test.
"""

from __future__ import annotations

import argparse
import json
import pickle
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bil.evaluation import m12_early as early
from bil.evaluation import m12_frontier as fr
from bil.evaluation.m12_strength import CHOOSE, FloatArray
from bil.evaluation.sub13_baseline import STRESS

POWER_80 = 1.959964 + 0.841621  # two-sided 95% interval, detected 80% of the time


def spread_per_game(value: FloatArray, week: NDArray[Any]) -> float:
    """Per-game standard deviation that allows games in one week to move together."""
    _, at = np.unique(week, return_inverse=True)
    weekly = np.bincount(at, value - value.mean())
    return float(np.sqrt((weekly**2).sum() / value.size))


def toward(forecast: FloatArray, opening: FloatArray, closing: FloatArray, least: float) -> tuple[NDArray[np.bool_], FloatArray]:  # noqa: E501  # fmt: skip
    """Points the line moved toward the forecast, on games at least ``least`` apart."""
    gap = forecast - opening
    at = (np.abs(gap) >= least) & (gap != 0)
    return at, (np.sign(gap) * (closing - opening))[at]


def movement(forecast: FloatArray, opening: FloatArray, closing: FloatArray, week: NDArray[Any], least: float) -> dict[str, float]:  # noqa: E501  # fmt: skip
    at, moved = toward(forecast, opening, closing, least)
    sd, mean = spread_per_game(moved, week[at]), float(moved.mean())
    half = 1.959964 * sd / np.sqrt(moved.size)
    return {
        "games": int(moved.size), "mean": mean, "low": mean - half, "high": mean + half, "sd": sd,
        "toward": float((moved > 0).mean()), "away": float((moved < 0).mean()),
        "games_for_half": float((POWER_80 * sd / (mean / 2)) ** 2),
    }  # fmt: skip


def error_gap(y: FloatArray, forecast: FloatArray, line: FloatArray, week: NDArray[Any]) -> dict[str, float]:  # noqa: E501  # fmt: skip
    """RMSE of the forecast minus the line's, and the games needed to detect that gap."""
    sd = spread_per_game((forecast - y) ** 2 - (line - y) ** 2, week)
    level = float(np.sqrt(np.mean((line - y) ** 2)))
    gap = float(np.sqrt(np.mean((forecast - y) ** 2))) - level
    return {
        "games": int(y.size), "gap": gap, "games_needed": (POWER_80 * sd / (2 * level * gap)) ** 2,
        "smallest_in_850": POWER_80 * sd / np.sqrt(850) / (2 * level),
    }  # fmt: skip


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("shared", "early", "lines"):
        parser.add_argument(f"--{flag}", type=Path, required=True)
    args = parser.parse_args(argv)
    pool = fr.load_shared(args.shared, args.shared, args.shared, args.shared).pool
    with (args.early / "lead-1440.pkl").open("rb") as stream:
        forecast = pickle.load(stream)["margin"]  # noqa: S301 - #833's own output
    stored = early.lines(args.lines)
    opening, closing = (np.array([stored[k].get(g.game_id, np.nan) for g in pool]) for k in ("open", "close"))  # noqa: E501  # fmt: skip
    y = np.array([g.margin for g in pool], dtype=np.float64)
    season = np.array([g.season for g in pool])
    week = np.array([g.season * 10_000_000 + g.week_monday_ord for g in pool])
    rested = np.array([not (g.b2b_home or g.b2b_away) for g in pool])
    ready = rested & np.isfinite(opening) & np.isfinite(closing) & np.isfinite(forecast)
    every = (*CHOOSE, *STRESS)
    for label, years in (("choose", CHOOSE), ("later", STRESS), ("both", every), *((str(s), (s,)) for s in every)):  # noqa: E501  # fmt: skip
        at = ready & np.isin(season, np.array(years))
        if not at.any():
            continue
        f, o, c, w = forecast[at], opening[at], closing[at], week[at]
        print(label, json.dumps({
            "all": movement(f, o, c, w, 0.0), "two": movement(f, o, c, w, 2.0),
            "error": error_gap(y[at], f, o, w),
        }))  # fmt: skip
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
