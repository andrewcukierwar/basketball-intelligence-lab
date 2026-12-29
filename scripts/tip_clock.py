"""#1029: transfer pre-2015 estimates of time-zone adaptation and short recovery."""

from __future__ import annotations

import argparse
import hashlib
import math
from pathlib import Path
from zoneinfo import ZoneInfo

import duckdb
import numpy as np
import pandas as pd  # type: ignore[import-untyped]
from tip_network import PARENT


def history(build: Path, data: Path, end: int) -> pd.DataFrame:
    with duckdb.connect(config={"threads": 2}) as db:
        teams = db.execute(
            """with past as (
          select lpad(game_id::varchar,10,'0') game_id,team_id,sum(pts) scores
          from read_parquet(?) where season_end between 2005 and 2014 and not is_playoffs group by all
        ), venues as (
          select game_id,team_id,game_date,season+1 as year,designated_home as home,
          neutral_site as neutral,timezone as zone,travel_miles as miles from read_parquet(?)
          where season between 2004 and ?-1 and game_id like '002%'
        ), clocks as (
          select game_id,season_end as year,game_date,tip_utc::timestamptz tip,home_team_id,away_team_id
          from read_parquet(?) where season_end between 2005 and ? and game_id like '002%'
        ) select game_id,team_id,year,game_date::date as day,home,neutral,zone,miles,tip,scores
          from venues join clocks using(game_id,year,game_date) left join past using(game_id,team_id)
          where team_id=if(home,home_team_id,away_team_id) and
          (tip at time zone 'America/New_York')::date=game_date::date order by day,game_id,home desc""",
            [
                str(build / "logs_2027.parquet"),
                str(build / "game_context.parquet"),
                end,
                str(data.parent / "raw/stats-mirror-936-v3/schedule.parquet"),
                end,
            ],
        ).df()
    if (
        teams[teams.year < 2015].scores.count() != 2 * 12059
        or teams[["day", "tip", "zone", "home", "neutral"]].isna().any().any()
        or teams.duplicated(["team_id", "day"]).any()
        or teams.duplicated(["game_id", "home"]).any()
        or not np.array_equal(teams.home.to_numpy(), np.arange(len(teams)) % 2 == 0)
        or not np.array_equal(teams.game_id.to_numpy()[::2], teams.game_id.to_numpy()[1::2])
    ):
        raise ValueError("incomplete site, score or schedule")
    return teams


def itinerary(
    tips: np.ndarray, offsets: np.ndarray, miles: np.ndarray, gaps: np.ndarray
) -> np.ndarray:
    """UTC hours, east-positive local offsets; assume partial adjustment on travel days."""
    out = np.zeros((len(tips), 6))
    phase = offsets[0]
    debt = 0.0
    for i in range(1, len(tips)):
        hours = tips[i] - tips[i - 1]
        if hours <= 0 or gaps[i] <= 0 or not np.isfinite(miles[i]):
            raise ValueError("invalid leg")
        if gaps[i] > 6:
            phase = offsets[i]
            debt = 0.0
            continue
        travel = 0.0 if miles[i] < 50 else 1.5 + miles[i] / 500
        window = hours - travel
        # Eastbound adaptation is assumed slower. No actual flight or sleep data.
        delta = offsets[i] - phase
        rate = 0.75 if delta > 0 else 1.25
        remaining = math.copysign(max(0, abs(delta) - rate * max(0, window - 12) / 24), delta)
        phase = offsets[i] - remaining
        local = (tips[i] + offsets[i]) % 24
        # Difference from an acclimatized team at this same scheduled tip.
        peak = 2 * math.pi / 24
        alignment = math.cos(peak * (local - remaining - 18)) - math.cos(peak * (local - 18))
        debt = debt * 2 ** (-hours / 48) + max(0.0, 24 - window)
        out[i] = (
            max(0, remaining),
            max(0, -remaining),
            alignment,
            max(0, 24 - window),
            debt,
            abs(delta),
        )
    return out


def features(teams: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
    tips = teams.tip.to_numpy(dtype="datetime64[s]").astype(float) / 3600
    offsets = np.array(
        [
            t.tz_convert(ZoneInfo(z)).utcoffset().total_seconds() / 3600
            for t, z in zip(teams.tip, teams.zone)
        ]
    )
    days = teams.day.to_numpy(dtype="datetime64[D]").astype(int)
    legs = np.zeros((len(days), 6))
    gaps = np.full(len(days), 7)
    miles = teams.miles.to_numpy(dtype=float)
    for rows in teams.groupby(["year", "team_id"]).indices.values():
        gaps[rows[1:]] = np.diff(days[rows])
        legs[rows] = itinerary(tips[rows], offsets[rows], miles[rows], gaps[rows])
    controls = np.column_stack(
        [
            np.where(teams.neutral, 0, teams.home.to_numpy(dtype=float)),
            gaps == 1,
            gaps == 2,
            gaps == 3,
            np.nan_to_num(miles) / 1000,
        ]
    )
    return controls[::2] - controls[1::2], legs[::2] - legs[1::2]


def correction(teams: pd.DataFrame, controls: np.ndarray, x: np.ndarray) -> np.ndarray:
    """Remove club-season quality from the training regression, not a forecast input."""
    old = (teams.year < 2015).to_numpy()
    rows = old[::2]
    history = teams[old]
    labels = pd.get_dummies(
        history.year.astype(str) + "/" + history.team_id.astype(str), dtype=float
    ).to_numpy()
    quality = labels[::2] - labels[1::2]
    scores = history.scores.to_numpy(dtype=float)
    margin = scores[::2] - scores[1::2]
    # Remove variation already explained by standard rest, miles and home court.
    net = x - controls @ np.linalg.lstsq(controls[rows], x[rows], rcond=None)[0]
    nuisance = np.column_stack([quality, controls[rows]])
    z = np.column_stack([net[rows], margin])
    z -= nuisance @ np.linalg.lstsq(nuisance, z, rcond=None)[0]
    a, y = z[:, :-1], z[:, -1]
    penalty = np.diag((13 / np.array([0.35, 0.35, 1, 0.20, 0.12, 0.20])) ** 2)
    beta = np.linalg.solve(a.T @ a + penalty, a.T @ y)
    print("pre-2015 coefficients", beta)
    return np.asarray(net[~rows] @ beta)


def replay(build: Path, data: Path, parent: Path, end: int) -> pd.DataFrame:
    if hashlib.sha256(parent.read_bytes()).hexdigest() != PARENT:
        raise ValueError("expected corrected R8")
    base = pd.read_csv(parent, dtype={"game_id": str}, parse_dates=["day"])
    frame = base[base.year <= end].copy()
    teams = history(build, data, end)
    games = teams[teams.home & (teams.year >= 2015)].copy()
    games["delta"] = correction(teams, *features(teams))
    keys = ["game_id", "day", "year"]
    out = frame.merge(games[keys + ["delta"]], on=keys, validate="1:1", how="left")
    if len(games) != len(out) or not np.isfinite(out.delta).all():
        raise ValueError("missing scheduled game")
    out["anchor"] = out.candidate
    out["candidate"] += out.pop("delta")
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("build", "data", "parent", "output"):
        parser.add_argument(arg, type=Path)
    parser.add_argument("--end", choices=[2024, 2026], type=int, default=2026)
    args = parser.parse_args()
    replay(args.build, args.data, args.parent, args.end).to_csv(
        args.output, index=False, float_format="%.9f", mode="x"
    )
