"""#1029: second chances versus quick counters, from earlier player tracking."""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd  # type: ignore[import-untyped]
from tip_network import PARENT


def counters(db: duckdb.DuckDBPyConnection, root: Path, year: int) -> pd.DataFrame:
    """Proxy for a quick counter allowed: empty miss then a short opposing possession."""
    folder = root / "stint-split-history-v1/ftaware" / f"{year - 1}-{year % 100:02d}"
    return db.execute(
        """
    with shots as (
      select game_id,stream_revision,possession_seq,
        countif(shot_class in ('fg2','fg3'))>0 and countif(shot_class like 'ft%')=0 as attempt
      from read_parquet(?) where left(game_id,3)='002' group by all
    ), possessions as (
      select game_id,stream_revision,possession_seq,period,game_date,offense_team_id,
        sum(exposure_ms) duration, sum(control_points) pts
      from read_parquet(?) where season_type='regular' group by all
    ), following as (
      select *,lead(duration) over w as next_ms,lead(offense_team_id) over w as next_team
      from possessions window w as (partition by game_id,stream_revision,period order by possession_seq)
    ) select game_id,game_date::date as day,offense_team_id::bigint team,
        countif(attempt and pts=0 and next_team<>offense_team_id and next_ms between 1 and 7000) as quick
    from following left join shots using(game_id,stream_revision,possession_seq) group by all
    """,
        [str(folder / "attempt_ledger.parquet"), str(folder / "possession_segment.parquet")],
    ).df()


def observations(build: Path, root: Path, end: int) -> pd.DataFrame:
    with duckdb.connect(config={"threads": 2}) as db:
        frame = db.execute(
            """
        with calendar as (
          select lpad(g::varchar,10,'0') game_id,t team,opp,d::date as day,s as year,hm as home
          from read_parquet(?) where not po and s between 2014 and ?
        ), boards as (
          select lpad(game_id::varchar,10,'0') game_id,team_id team,game_date::date as day,
            sum(oreb) offensive,sum(dreb) defensive
          from read_parquet(?) where not is_playoffs and season_end between 2014 and ? group by all
        ), players as (
          select game_id,game_date::date as day,team_id team,person_id,
           trk_rebound_chances_offensive o,trk_rebound_chances_defensive d,trk_touches touches,
           least(4.,(trk_touches+8.)*60/(trk_seconds+300.)) handle
          from read_parquet(?) where left(game_id,5) between '00213' and ? and trk_seconds>0
        ), tracking as (
          select game_id,day,team,sum(o) oc,sum(d) dc,
           sum(o*o)/sum(o)^2 oh,sum(d*d)/sum(d)^2 dh,
           sum(o*handle)/sum(o) ot,sum(d*handle)/sum(d) dt
          from players group by all having sum(o)>0 and sum(d)>0 and sum(touches)>=200
            and count(distinct person_id)=count(*)
        ) select * from calendar left join boards using(game_id,day,team)
          left join tracking using(game_id,day,team) order by day,game_id,home desc
        """,
            [
                str(build) + "-replay/apex_v3_calendar_2027.parquet",
                end,
                str(build / "logs_2027.parquet"),
                end,
                str(root / "boxscore-tracking-672/mirror-v3/player_game.parquet"),
                f"002{end - 2001:02d}",
            ],
        ).df()
        quick = pd.concat([counters(db, root, y) for y in range(2014, end + 1)])
    frame = frame.merge(quick, on=["game_id", "day", "team"], how="left", validate="1:1")
    if (
        frame[["offensive", "defensive", "home", "day"]].isna().any().any()
        or frame.duplicated(["day", "team"]).any()
    ):
        raise ValueError("missing boxes or invalid calendar")
    print(
        "team games without tracking or counters", frame.oc.isna().sum(), frame.quick.isna().sum()
    )
    return frame


def matchup(games: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
    """Pair each team's offensive history with the opposing defensive history."""
    if (
        not games.day.is_monotonic_increasing
        or len(games) % 2
        or games.duplicated(["team", "day"]).any()
    ):
        raise ValueError("invalid order or repeated team")
    other = np.arange(len(games)) ^ 1
    if not (
        np.array_equal(games.game_id, games.game_id.to_numpy()[other])
        and np.array_equal(games.opp, games.team.to_numpy()[other])
        and np.array_equal(games.home, np.arange(len(games)) % 2 == 0)
    ):
        raise ValueError("invalid sides")
    attempts = games.offensive.to_numpy() + games.defensive.to_numpy()[other]
    if (attempts <= 0).any():
        raise ValueError("empty rebound sample")
    y = games[["offensive", "quick"]].to_numpy() / attempts[:, None]
    offense = np.column_stack([y, games.oc / attempts, games.oh, games.ot])
    defense = np.column_stack([y[other], games.dc / attempts[other], games.dh, games.dt])
    values = pd.DataFrame(np.column_stack([offense, defense]))
    # Group includes every scheduled game, even when a source was absent. Closed left
    # excludes this game. A player's touches and chances enter together or not at all.
    lag = (
        values.groupby([games.year.to_numpy(), games.team.to_numpy()])
        .rolling(25, min_periods=3, closed="left")
        .mean()
    )
    z = lag.droplevel([0, 1]).sort_index().to_numpy()
    return np.column_stack([z[:, :2], z[other, 5:7], z[:, 2:5], z[other, 7:]]), y


def predict(year: np.ndarray, x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Paired regressions for ORB and counter rates. Only prior seasons fit or scale."""
    forecasts = np.full((len(x), 2, 2), np.nan)
    usable = np.isfinite(x).all(axis=1)
    for season in sorted(set(year) - {2014}):
        train = usable & (year < season) & np.isfinite(y).all(axis=1)
        test = usable & (year == season)
        if not train.any():
            raise ValueError("no prior observations")
        center = x[train].mean(axis=0)
        scale = x[train].std(axis=0).clip(min=1e-6)
        z = (x - center) / scale
        mu = y[train].mean(axis=0)
        for arm, k in enumerate([4, x.shape[1]]):
            a = z[train, :k]
            beta = np.linalg.solve(a.T @ a + 300 * np.eye(k), a.T @ (y[train] - mu))
            forecasts[test, arm] = mu + z[test, :k] @ beta
    return forecasts


def replay(build: Path, root: Path, parent: Path, end: int) -> pd.DataFrame:
    if hashlib.sha256(parent.read_bytes()).hexdigest() != PARENT:
        raise ValueError("expected corrected round eight")
    frame = pd.read_csv(parent, dtype={"game_id": str}, parse_dates=["day"])
    frame = frame[frame.year <= end].copy()
    frame["anchor"] = frame.candidate
    games = observations(build, root, end)
    x, y = matchup(games)
    p = predict(games.year.to_numpy(), x, y)
    print("rate RMSE by arm", np.sqrt(np.nanmean((p - y[:, None, :]) ** 2, axis=0)))
    # 42 rebound opportunities, 1.05 points per extra possession, 0.20 cost per
    # quick counter. Half-weight for possible overlap with existing team ratings.
    value = 21 * ((p[:, 1] - p[:, 0]) @ np.array([1.05, -0.20]))
    home = games.iloc[::2][["game_id", "day", "year"]].copy()
    home["delta"] = value[::2] - value[1::2]
    home = home[home.year >= 2015]
    out = frame.merge(home, on=["game_id", "day", "year"], how="inner", validate="1:1")
    if len(out) != len(frame) or len(out) != len(home):
        raise ValueError("calendar mismatch")
    print("games with support", out.delta.notna().sum())
    out["candidate"] = out.anchor + out.pop("delta").fillna(0)
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("build", "root", "parent", "output"):
        parser.add_argument(arg, type=Path)
    parser.add_argument("--end", type=int, choices=[2024, 2026], default=2026)
    args = parser.parse_args()
    replay(args.build, args.root, args.parent, args.end).to_csv(
        args.output, index=False, float_format="%.9f", mode="x"
    )
