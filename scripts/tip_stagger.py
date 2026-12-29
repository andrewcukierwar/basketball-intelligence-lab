"""#1029: previous offensive rotations relative to individual possession shares."""

from __future__ import annotations

import argparse
import hashlib
from collections import defaultdict, deque
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pandas as pd  # type: ignore[import-untyped]
from tip_network import PARENT


def stagger(ids: np.ndarray, weights: np.ndarray, leaders: list[int]) -> np.ndarray:
    """Excess coverage by either of first two, or any of first three, vs independence."""
    present = (ids[:, :, None] == np.asarray(leaders)).any(axis=1)
    w = weights / weights.sum()
    absent = ~present
    empty = w @ np.logical_and.accumulate(absent, axis=1)
    return np.asarray((np.cumprod(w @ absent) - empty)[1:])


def segments(build: Path, year: int) -> dict[tuple[int, int], tuple[int, np.ndarray, np.ndarray]]:
    with np.load(build / f"panels/{year - 1}.npz") as z:
        ix = z["idx"]
        mask = z["reg"][ix]
        index = ix[mask]
        gid, team, day = (z[k][index] for k in ("gid", "ot", "day"))
        ft, off = z["ft"][mask], z["off"][mask]
        if (ft < 0).any() or not np.allclose(np.bincount(ix, weights=z["ft"]), 1):
            raise ValueError("invalid possession fractions")
    order = np.lexsort((team, gid))
    g, t, d, w, players = (x[order] for x in (gid, team, day, ft, off))
    bounds = np.r_[0, np.flatnonzero((np.diff(g) != 0) | (np.diff(t) != 0)) + 1, len(g)]
    out = {}
    for i, j in zip(bounds[:-1], bounds[1:]):
        if (d[i:j] != d[i]).any():
            raise ValueError("inconsistent segment date")
        out[int(g[i]), int(t[i])] = (int(d[i]), players[i:j], w[i:j])
    return out


def features(
    games: pd.DataFrame,
    panel: dict[tuple[int, int], tuple[int, np.ndarray, np.ndarray]],
    boxes: dict[tuple[int, int], list[tuple[int, float]]],
) -> np.ndarray:
    """Within-season, withhold each team's entire game before recording its evidence."""
    if not games.day.is_monotonic_increasing or games.day.isna().any():
        raise ValueError("invalid dates")
    previous: dict[int, Any] = {}
    roles: dict[int, deque[list[tuple[int, float]]]] = defaultdict(lambda: deque(maxlen=20))
    history: dict[int, deque[np.ndarray]] = defaultdict(lambda: deque(maxlen=20))
    result = np.zeros((len(games), 2))
    for row, game in enumerate(games.itertuples()):
        for sign, team in ((1, game.home), (-1, game.away)):
            if team in previous and previous[team] >= game.day:
                raise ValueError("duplicate team on same day")
            previous[team] = game.day
            past = history[team]
            if past:
                result[row] += sign * np.sum(past, axis=0) / (len(past) + 5)
            key = int(game.game_id), team
            if key in panel:
                date, players, w = panel[key]
                if date != game.day.toordinal():
                    raise ValueError("panel date mismatch")
                if roles[team] and w.sum() >= 60:
                    totals: dict[int, float] = defaultdict(float)
                    for box in roles[team]:
                        for pid, load in box:
                            totals[pid] += load
                    leaders = sorted(totals, key=lambda p: (-totals[p], p))[:3]
                    if len(leaders) == 3:
                        past.append(stagger(players, w, leaders))
            roles[team].append(boxes[key])
    return result


def fit(games: pd.DataFrame, x: np.ndarray) -> np.ndarray:
    """Calibrate once each offseason, ~0.35 pt prior SD per 5% excess coverage."""
    gram = np.eye(2) * (13 / 7) ** 2
    rhs = np.zeros(2)
    pred = games.anchor.to_numpy(dtype=float, copy=True)
    error = (games.margin - games.anchor).to_numpy()
    for rows in games.groupby("year", sort=True).indices.values():
        z = x[rows]
        pred[rows] += z @ np.linalg.solve(gram, rhs)
        gram += z.T @ z
        rhs += z.T @ error[rows]
    return np.asarray(pred)


def replay(build: Path, parent: Path, end: int) -> pd.DataFrame:
    if hashlib.sha256(parent.read_bytes()).hexdigest() != PARENT:
        raise ValueError("expected corrected round eight")
    data = pd.read_csv(parent, dtype={"game_id": str}, parse_dates=["day"])
    frame = data[data.year <= end].copy()
    frame["anchor"] = frame.candidate
    with duckdb.connect() as db:
        schedule = db.execute(
            """select lpad(g::varchar,10,'0') game_id,d::date as day,s as year,
        max(t) filter(where hm) as home,max(t) filter(where not hm) as away
        from read_parquet(?) where not po and s between 2015 and ? group by all having count(*)=2""",
            [str(build) + "-replay/apex_v3_calendar_2027.parquet", end],
        ).df()
        rows = db.execute(
            """select game_id::bigint,team_id,player_id,game_date::date,
        fga+0.44*fta+ast+tov from read_parquet(?) where not is_playoffs and m>0
        and season_end between 2015 and ? order by 1,2,3""",
            [str(build / "logs_2027.parquet"), end],
        ).fetchall()
    games = frame.merge(schedule, on=["game_id", "day", "year"], how="left", validate="1:1")
    if len(games) != len(schedule) or games[["home", "away"]].isna().any().any():
        raise ValueError("missing schedule side")
    dates = dict(zip(games.game_id.astype(int), games.day.dt.date))
    boxes: dict[tuple[int, int], list[tuple[int, float]]] = defaultdict(list)
    for gid, team, pid, day, load in rows:
        if dates[gid] != day:
            raise ValueError("box date mismatch")
        boxes[gid, team].append((pid, float(load)))
    x = np.zeros((len(games), 2))
    for year, group in games.groupby("year"):
        panel = segments(build, year)
        expected = {(int(g.game_id), team) for g in group.itertuples() for team in (g.home, g.away)}
        if not panel.keys() <= expected <= boxes.keys():
            raise ValueError("invalid team or game")
        x[group.index] = features(group, panel, boxes)
        print(year, len(expected) - len(panel), "missing team histories")
    frame["candidate"] = fit(games, x)
    return frame


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("build", "parent", "output"):
        parser.add_argument(arg, type=Path)
    parser.add_argument("--end", type=int, choices=[2024, 2026], default=2026)
    args = parser.parse_args()
    replay(args.build, args.parent, args.end).to_csv(
        args.output, index=False, float_format="%.9f", mode="x"
    )
