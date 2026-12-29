"""#1029: standalone margin regression with a rotation-conditioned history kernel."""

from __future__ import annotations

import argparse
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd  # type: ignore[import-untyped]


def history(build: Path, end: int) -> pd.DataFrame:
    with duckdb.connect(config={"threads": 2}) as db:
        games = db.execute(
            """
        with stats as (
          select season_end as year, game_date::date as day,game_id as gid,team_id as team,
            bool_and(home) as host,sum(pts) as box_pts,sum(fg3m)*3-1.08*sum(fg3a) as threes,
            sum(ftm)-.76*sum(fta) as stripe, sum(oreb)-sum(tov) as extra,
            list(player_id order by player_id) as ids,list(m order by player_id) as mins
          from read_parquet(?) where not is_playoffs and season_end between 1997 and ?
          group by all
        ), calendar as (
          select g as gid,s as year,d::date as day,t as team,hm,neutral,pts as team_pts
          from read_parquet(?) where not po and s between 2015 and ?
        ) select stats.* exclude(host,box_pts),
            case when year<2015 then box_pts else team_pts end as pts,case when year<2015 then host else hm end as home,
            case when year<2015 then false else neutral end as neutral
          from stats left join calendar using(year,gid,day,team)
          order by day,gid,home desc""",
            [
                str(build / "logs_2027.parquet"),
                end,
                str(build) + "-replay/apex_v3_calendar_2027.parquet",
                end,
            ],
        ).df()
    expected = {
        y: {1999: 725, 2012: 990, 2013: 1229, 2020: 1059, 2021: 1080}.get(
            y, 1189 if y < 2005 else 1230
        )
        for y in range(1997, end + 1)
    }
    if (
        games.groupby("year").gid.nunique().to_dict() != expected
        or games[["home", "neutral", "pts"]].isna().any().any()
    ):
        raise ValueError("missing games or sides")
    return games


def recall(day: np.ndarray, rotation: np.ndarray, obs: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Long and short histories, plus deviation when similar lineups get extra weight."""
    if (np.diff(day) <= 0).any():
        raise ValueError("dates must increase")
    base = np.zeros((len(day), obs.shape[1] * 2))
    analog = np.zeros_like(base)
    for i in range(1, len(day)):
        start = max(0, i - 160)
        past = rotation[start:i]
        past = np.ascontiguousarray(past[:, past.any(axis=0)])
        # Predict minute shares from earlier appearances only, favoring the most recent.
        n = min(len(past), 8)
        expected = np.average(past[-n:], axis=0, weights=0.65 ** np.arange(n - 1, -1, -1))
        distance = np.abs(past - expected).sum(axis=1) / 2
        kernel = np.exp(-6 * distance)
        age = day[i] - day[start:i]
        weight = np.exp2(-age[None, :] / np.array([[32.0], [210.0]]))
        matched = weight * kernel

        def estimate(w: np.ndarray, prior: float) -> np.ndarray:
            return np.asarray((w @ obs[start:i]) / (w.sum(axis=1, keepdims=True) + prior)).ravel()

        base[i] = estimate(weight, 4)
        analog[i] = estimate(matched, 1) - base[i]
    return base, analog


def design(g: pd.DataFrame) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    other = np.arange(len(g)) ^ 1
    if (
        len(g) % 2
        or not g.day.is_monotonic_increasing
        or g.duplicated(["team", "day"]).any()
        or not np.array_equal(g.home.to_numpy(), np.arange(len(g)) % 2 == 0)
        or not np.array_equal(g.gid.to_numpy(), g.gid.to_numpy()[other])
        or not np.array_equal(g.day.to_numpy(), g.day.to_numpy()[other])
        or g.gid.nunique() * 2 != len(g)
    ):
        raise ValueError("invalid paired calendar")
    days = g.day.to_numpy(dtype="datetime64[D]").astype(int)
    groups = g.groupby("team").indices.values()
    gap = np.full(len(g), 4.0)
    for rows in groups:
        gap[rows[1:]] = np.minimum(4, np.diff(days[rows]))
    site = np.where(g.neutral, 0.0, np.where(g.home, 1.0, -1.0))
    features = np.column_stack([site, (gap == 1).astype(float), gap])
    diff = features - features[other]
    margin = (g.pts.to_numpy() - g.pts.to_numpy()[other]).astype(float)
    adjusted = margin - 2.6 * site + 1.45 * diff[:, 1] - 0.2 * diff[:, 2]
    # Opponent quality proxy from each team's preceding 45 games, before each meeting.
    strength = np.zeros(len(g))
    for rows in groups:
        z = np.r_[0, np.cumsum(adjusted[rows].clip(-25, 25))]
        now = np.arange(len(rows))
        first = np.maximum(0, now - 45)
        strength[rows] = (z[now] - z[first]) / (now - first + 12)
    stats = g[["threes", "stripe", "extra"]].to_numpy(dtype=float)
    obs = np.column_stack([adjusted, adjusted.clip(-15, 15), stats - stats[other], strength[other]])
    basic = np.empty((len(g), 2 * obs.shape[1]))
    analog = np.empty_like(basic)
    for rows in groups:
        team = g.iloc[rows]
        ids = np.concatenate(team.ids.to_list())
        minutes = np.concatenate(team.mins.to_list())
        # Player indices serve only as equality keys. Unseen columns are all zero in the past.
        players, cols = np.unique(ids, return_inverse=True)
        membership = np.repeat(np.arange(len(rows)), team.ids.str.len().to_numpy(dtype=int))
        matrix = np.zeros((len(rows), len(players)))
        matrix[membership, cols] = minutes
        if (matrix.sum(axis=1) < 230).any():
            raise ValueError("incomplete player minutes")
        matrix /= np.add.reduceat(minutes, np.r_[0, np.flatnonzero(np.diff(membership)) + 1])[
            :, None
        ]
        basic[rows], analog[rows] = recall(days[rows], matrix, obs[rows])
    baseline = np.column_stack([diff[::2], basic[::2] - basic[1::2]])
    return baseline, analog[::2] - analog[1::2], margin[::2]


def fit(year: np.ndarray, x: np.ndarray, y: np.ndarray) -> np.ndarray:
    pred = np.full(len(x), np.nan)
    for season in np.unique(year[year >= 2015]):
        train = (year >= 1998) & (year < season)
        rows = year == season
        weights = np.exp2((year[train] - season) / 6)
        z = x[train]
        scale = np.sqrt(np.average(z * z, weights=weights, axis=0)).clip(min=0.05)
        z = z / scale
        gram = z.T @ (weights[:, None] * z) + 100 * np.eye(z.shape[1])
        beta = np.linalg.solve(gram, z.T @ (weights * y[train]))
        pred[rows] = (x[rows] / scale) @ beta
    return pred


def replay(build: Path, end: int) -> pd.DataFrame:
    games = history(build, end)
    x, a, y = design(games)
    out = games.iloc[::2][["gid", "day", "year"]].copy()
    out.insert(0, "game_id", out.pop("gid").astype(str).str.zfill(10))
    out["margin"] = y
    year = out.year.to_numpy()
    out["anchor"] = fit(year, x, y)
    out["candidate"] = fit(year, np.column_stack([x, a]), y)
    return out[out.year >= 2015]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("build", "output"):
        parser.add_argument(arg, type=Path)
    parser.add_argument("--end", type=int, choices=[2024, 2026], default=2026)
    args = parser.parse_args()
    replay(args.build, args.end).to_csv(args.output, index=False, float_format="%.9f", mode="x")
