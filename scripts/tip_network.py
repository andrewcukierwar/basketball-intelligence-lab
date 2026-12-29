"""#1029 round 9: learn signed propagation of errors on the schedule graph."""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd  # type: ignore[import-untyped]

PARENT = "7ded4658b3c8e4de9bbf6c662695a0df47b0ad4db89ea0e9b4e020433c92b738"
FIRST = 1610612737


def exposures(games: pd.DataFrame) -> np.ndarray:
    """Retain directed error flows and undirected meeting counts, never today's slate."""
    if not games.day.is_monotonic_increasing or games.day.isna().any():
        raise ValueError("chronological games required")
    h = games.home.to_numpy(dtype=int) - FIRST
    a = games.away.to_numpy(dtype=int) - FIRST
    if (
        min(h.min(), a.min()) < 0
        or max(h.max(), a.max()) >= 30
        or (h == a).any()
        or games.neutral.isna().any()
    ):
        raise ValueError("missing or invalid schedule side")
    site = 1.0 - games.neutral.to_numpy(dtype=float)
    miss = (games.margin - games.anchor).to_numpy().clip(-30, 30)
    out = np.empty((len(games), 5))
    flow = np.zeros((30, 30))
    meetings = np.zeros_like(flow)
    venues = np.zeros(30)
    hosted = np.zeros(30)
    previous = games.day.iloc[0]
    for day, rows in games.groupby("day", sort=False).indices.items():
        dt = (day - previous).days
        previous = day
        flow *= 0.5 ** (dt / 55)
        meetings *= 0.5 ** (dt / 55)
        venues *= 0.5 ** (dt / 365)
        hosted *= 0.5 ** (dt / 365)
        i, j = h[rows], a[rows]
        if np.unique(np.r_[i, j]).size != 2 * len(i):
            raise ValueError("team repeated on same day")
        # An opponent's subsequent results can revise the quality of a past effort.
        # Remove the immediate reverse edge so one's own misses do not echo back.
        total = flow.sum(axis=1)
        count = meetings.sum(axis=1)
        strength = total / (count + 15)
        peers = (total[None, :] - flow.T) / (count[None, :] - meetings + 15)
        schedule = (meetings * peers).sum(axis=1) / (count + 5)
        home_effect = venues / (hosted + 50)
        out[rows] = np.column_stack(
            (
                strength[i] - strength[j],
                schedule[i] - schedule[j],
                flow[i, j] / (meetings[i, j] + 3),
                site[rows] * home_effect[i],
                site[rows] * home_effect[j],
            )
        )
        flow[i, j] += miss[rows]
        flow[j, i] -= miss[rows]
        meetings[i, j] += 1
        meetings[j, i] += 1
        venues[i] += miss[rows] * site[rows]
        hosted[i] += site[rows]
    return out


def predict(games: pd.DataFrame) -> np.ndarray:
    """Bayesian linear update after each slate. Allow persistence or reversal."""
    x = exposures(games)
    # Prior standard deviations of regression coefficients in natural units;
    # approximate 13-point game noise. Give only host persistence a positive mean.
    gram = np.diag((13 / np.array([0.12, 0.45, 0.14, 0.35, 0.25])) ** 2)
    rhs = gram @ np.array([0.0, 0.0, 0.0, 0.25, 0.0])
    target = (games.margin - games.anchor).to_numpy()
    predictions = games.anchor.to_numpy(dtype=float, copy=True)
    for rows in games.groupby("day", sort=False).indices.values():
        z = x[rows]
        predictions[rows] += z @ np.linalg.solve(gram, rhs)
        gram += z.T @ z
        rhs += z.T @ target[rows]
    return np.asarray(predictions)


def replay(build: Path, parent: Path, end: int) -> pd.DataFrame:
    if hashlib.sha256(parent.read_bytes()).hexdigest() != PARENT:
        raise ValueError("expected schedule-corrected round 8")
    base = pd.read_csv(parent, dtype={"game_id": str}, parse_dates=["day"])
    frame = base[base.year <= end].copy()
    frame["anchor"] = frame.candidate
    with duckdb.connect() as db:
        schedule = db.execute(
            """
        WITH teams AS (SELECT s,g,d,hm,t,neutral FROM read_parquet(?)
          WHERE NOT po AND s BETWEEN 2015 AND ?)
        SELECT lpad(g::varchar,10,'0') AS game_id, s AS year,d::DATE AS day,
               h.t AS home,a.t AS away,h.neutral AS neutral
        FROM teams h JOIN teams a USING(s,g,d)
        WHERE h.hm AND NOT a.hm AND h.neutral=a.neutral""",
            [str(build) + "-replay/apex_v3_calendar_2027.parquet", end],
        ).df()
    games = frame.merge(schedule, on=["game_id", "day", "year"], how="left", validate="1:1")
    if len(games) != len(schedule) or games[["home", "away", "neutral"]].isna().any().any():
        raise ValueError("schedule coverage")
    frame["candidate"] = predict(games)
    return frame


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("build", "parent", "output"):
        parser.add_argument(arg, type=Path)
    parser.add_argument("--end", choices=[2024, 2026], default=2026, type=int)
    args = parser.parse_args()
    replay(args.build, args.parent, args.end).to_csv(
        args.output, index=False, float_format="%.9f", mode="x"
    )
