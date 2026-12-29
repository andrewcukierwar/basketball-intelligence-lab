"""#1029: split points into pace-adjusted scoring accounts before forecasting margin."""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd  # type: ignore[import-untyped]
from tip_analog import fit
from tip_network import PARENT

ACCOUNTS = ["plays", "extra", "two", "three", "line"]


def history(build: Path, end: int, playoffs: bool = False) -> pd.DataFrame:
    if not 2015 <= end <= 2026:
        raise ValueError("historical seasons only")
    with duckdb.connect() as db:
        f = db.execute(
            """
        with boxes as (
          select season_end as year,game_date::date as day,game_id gid,team_id team,is_playoffs as postseason,
            if(count(home)=count(*) and min(home)=max(home),min(home),null) as host,
            sum(pts) as box_points, round((sum(m)-240)/25) as ot,
            sum(fga+tov-oreb)+0.44*sum(fta) as plays, sum(oreb-tov) as extra,
            sum(2*(fgm-fg3m)-(fga-fg3a)) as two, sum(3*fg3m-fg3a) as three,
            sum(ftm)-0.44*sum(fta) as line
          from read_parquet(?) where season_end between 1997 and ?
          and (not is_playoffs or (? and season_end < ?)) group by all
        ), schedule as (
          select s as year,d::date as day,g as gid,t as team,hm,neutral,pts
          from read_parquet(?) where s between 2015 and ? and (not po or (? and s < ?))
        ) select boxes.*,if(year<2015,host,hm) as home,if(year<2015,false,neutral) as neutral,
            if(year<2015,box_points,pts) as points
          from boxes left join schedule using(year,day,gid,team) order by day,gid,home desc
        """,
            [
                str(build / "logs_2027.parquet"),
                end,
                playoffs,
                end,
                str(build) + "-replay/apex_v3_calendar_2027.parquet",
                end,
                playoffs,
                end,
            ],
        ).df()
    if ((f.year < 2015) & ~f.postseason).sum() != 2 * 21107 or not np.allclose(
        f[ACCOUNTS].sum(axis=1, skipna=False), f.box_points, rtol=0, atol=1e-7
    ):
        raise ValueError("incomplete historical accounting")
    if playoffs:
        post = f[f.postseason].groupby("year").day
        regular = f[~f.postseason].groupby("year").day
        if (
            set(post.groups) != set(range(1997, end))
            or (post.min() <= regular.max().reindex(post.groups)).any()
            or (post.max() >= regular.min().shift(-1).reindex(post.groups)).any()
        ):
            raise ValueError("missing or overlapping postseason")
    return f


def states(f: pd.DataFrame) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """One row per game. Learn offensive production and opponent allowance separately."""
    pair = ["year", "day", "gid", "neutral", "ot"]
    if (
        len(f) % 2
        or f.gid.nunique() * 2 != len(f)
        or not f.day.is_monotonic_increasing
        or f.duplicated(["day", "team"]).any()
        or f[pair + ["team", "home", "points"]].isna().any().any()
        or not np.array_equal(f.home.to_numpy(), np.arange(len(f)) % 2 == 0)
        or not f.iloc[::2][pair]
        .reset_index(drop=True)
        .equals(f.iloc[1::2][pair].reset_index(drop=True))
    ):
        raise ValueError("invalid paired calendar")
    raw = f[ACCOUNTS].to_numpy(dtype=float).reshape(-1, 2, len(ACCOUNTS))
    if not np.isfinite(raw).all() or (raw[:, :, 0] <= 0).any() or (f.ot < 0).any():
        raise ValueError("invalid game totals")
    g = f.iloc[::2]
    volume = raw[:, :, 0].mean(axis=1)
    # Both sides use the same denominator, preserving the possession imbalance.
    rates = raw * 100 / volume[:, None, None]
    pace = volume * 48 / (48 + 5 * g.ot.to_numpy(float))
    ids, clubs = pd.factorize(f.team, sort=True)
    teams = ids.reshape(-1, 2)
    daynum = g.day.to_numpy("datetime64[D]").astype(int)
    year = g.year.to_numpy()
    site = 1 - g.neutral.to_numpy(float)
    last = np.full(len(clubs), daynum[0] - 4)
    tempo = np.zeros(len(clubs))
    mean_pace = 94.0
    # Each account has its own scoring environment and drifting home effect.
    mean = np.array([100.0, -4.0, -3.0, 1.0, 9.0])
    home = np.array([0.0, 0.5, 0.35, 0.15, 0.5])
    offense = np.zeros((len(clubs), len(mean)))
    allowed = np.zeros_like(offense)
    features = np.empty((len(g), 3 + 3 * len(mean)))
    pace_hat = np.empty(len(g))
    for rows in g.groupby("day", sort=False).indices.values():
        first = rows[0]
        if first and year[first] != year[first - 1]:
            tempo *= 0.6
            offense *= 0.6
            allowed *= 0.6
        sides = teams[rows]
        other = sides[:, ::-1]
        gap = np.minimum(4, daynum[rows, None] - last[sides])
        pace_hat[rows] = mean_pace + tempo[sides].sum(axis=1)
        scale = pace_hat[rows, None] / 100
        venue = site[rows, None] * home
        attack = offense[sides[:, 0]] - offense[sides[:, 1]]
        defense = allowed[sides[:, 1]] - allowed[sides[:, 0]]
        features[rows] = np.column_stack(
            [
                site[rows],
                (gap[:, 1] == 1) * 1.0 - (gap[:, 0] == 1),
                gap[:, 0] - gap[:, 1],
                attack * scale,
                defense * scale,
                2 * venue * scale,
            ]
        )
        # No result from this date enters its features. A club occurs at most once a day.
        err = pace[rows] - pace_hat[rows]
        tempo[sides] += 0.045 * err[:, None]
        mean_pace += 0.004 * err.sum()
        resid = (
            rates[rows] - mean - offense[sides] - allowed[other] - np.stack([venue, -venue], axis=1)
        )
        offense[sides] += 0.045 * resid
        allowed[other] += 0.045 * resid
        home += 0.0005 * ((resid[:, 0] - resid[:, 1]) * site[rows, None]).sum(axis=0)
        mean += 0.002 * resid.sum(axis=(0, 1))
        last[sides] = daynum[rows, None]
    return features, pace_hat, pace


def forecasts(f: pd.DataFrame) -> pd.DataFrame:
    x, expected, _ = states(f)
    if "postseason" in f:
        mask = f.postseason.to_numpy(dtype=bool)
        if not np.array_equal(mask[::2], mask[1::2]):
            raise ValueError("inconsistent postseason flag")
        # Only the daily ratings see playoffs. Both fit and output remain regular season.
        x, expected = x[~mask[::2]], expected[~mask[::2]]
        f = f.loc[~mask]
    g = f.iloc[::2]
    result = g[["day", "year"]].copy()
    result.insert(0, "game_id", g.gid.astype(str).str.zfill(10))
    points = f.points.to_numpy(float).reshape(-1, 2)
    y = points[:, 0] - points[:, 1]
    year = g.year.to_numpy()
    # Same chronology, pace, site, rest, decay and ridge. The control has one account.
    parts = x[:, 3:].reshape(len(x), 3, len(ACCOUNTS))
    result["total"] = fit(year, np.column_stack([x[:, :3], parts.sum(axis=2)]), y)
    result["split"] = fit(year, x, y)
    result["margin"] = y
    result["pace_hat"] = expected
    return result[result.year >= 2015].reset_index(drop=True)


def integrate(f: pd.DataFrame) -> np.ndarray:
    """Learn whether the decomposition adds anything beyond total strength and R8."""
    if not f.day.is_monotonic_increasing or f.day.isna().any():
        raise ValueError("unordered dates")
    x = np.column_stack([f.total - f.anchor, f.split - f.total])
    y = (f.margin - f.anchor).to_numpy(float)
    gram = np.diag((13 / np.array([0.15, 0.5])) ** 2)
    rhs = np.zeros(2)
    pred = f.anchor.to_numpy(float, copy=True)
    for rows in f.groupby("day", sort=False).indices.values():
        z = x[rows]
        pred[rows] += z @ np.linalg.solve(gram, rhs)
        gram += z.T @ z
        rhs += z.T @ y[rows]
    return np.asarray(pred)


def carryover(f: pd.DataFrame) -> np.ndarray:
    """One slope on the incremental forecast from adding earlier playoff histories."""
    if not f.day.is_monotonic_increasing or f.day.isna().any():
        raise ValueError("unordered dates")
    delta = (f.with_playoffs - f.split).to_numpy(float)
    errors = (f.margin - f.anchor).to_numpy(float)
    # Half transfer a priori; R8 could already include some of the same information.
    precision = (13 / 0.35) ** 2
    numerator = 0.5 * precision
    result = f.anchor.to_numpy(float, copy=True)
    for rows in f.groupby("day", sort=False).indices.values():
        z = delta[rows]
        result[rows] += z * (numerator / precision)
        precision += z @ z
        numerator += z @ errors[rows]
    return np.asarray(result)


def replay(build: Path, parent: Path, end: int, playoffs: bool = False) -> pd.DataFrame:
    if hashlib.sha256(parent.read_bytes()).hexdigest() != PARENT:
        raise ValueError("expected schedule-corrected round 8")
    base = pd.read_csv(parent, dtype={"game_id": str}, parse_dates=["day"])
    base = base[base.year <= end].reset_index(drop=True)
    games = history(build, end, playoffs)
    f = forecasts(games.loc[~games.postseason])
    for key in ["game_id", "day", "year", "margin"]:
        if not np.array_equal(f[key], base[key]):
            raise ValueError(f"calendar mismatch: {key}")
    f["anchor"] = base.candidate
    if playoffs:
        extended = forecasts(games)
        if not extended.game_id.equals(f.game_id):
            raise ValueError("misaligned regular season")
        f["with_playoffs"] = extended.split
        f["candidate"] = carryover(f)
    else:
        f["candidate"] = integrate(f)
    return f


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("build", "parent", "output"):
        parser.add_argument(arg, type=Path)
    parser.add_argument("--end", type=int, choices=[2024, 2026], default=2026)
    parser.add_argument(
        "--playoffs",
        action="store_true",
        help="R25: include earlier playoff games in team ratings only",
    )
    args = parser.parse_args()
    replay(args.build, args.parent, args.end, args.playoffs).to_csv(
        args.output, index=False, float_format="%.9f", mode="x"
    )
