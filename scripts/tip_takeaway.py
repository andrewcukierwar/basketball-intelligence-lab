"""#1029: opponent-adjusted live turnovers and scoring on the ensuing possession."""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd  # type: ignore[import-untyped]
from tip_delay import event_folder
from tip_network import PARENT


def season(db: duckdb.DuckDBPyConnection, root: Path, year: int) -> pd.DataFrame:
    """Historical only. One record for the club losing possession, not the stealing team."""
    folder = event_folder(root, year)
    for name in ("game", "event", "event_actor", "possession"):
        db.read_parquet(str(folder / (name + ".parquet"))).filter(
            "game_id like '002%'"
        ).create_view(name, replace=True)
    db.execute("""create or replace temp table steals as
      select game_id,stream_revision,seq,period,e.team_id as ball,a.team_id as thief,
             a.player_id::bigint pid,e.elapsed_ms as clock_ms,e.remaining_ms,game_date::date as day
      from event e join event_actor a using(game_id,stream_revision,seq) join game using(game_id)
      where season_type='regular' and kind='turnover' and a.slot=2 and a.role='other'
        and e.team_id<>a.team_id""")
    return db.execute(
        """with tally as (
      select game_id,day,thief::bigint as team,pid,count(*) n from steals group by all
    ), bad as (
      select distinct game_id from tally full join (select * from boxes where year=?)
        using(game_id,day,team,pid) where coalesce(n,0) is distinct from stl
      union select game_id from steals group by game_id,stream_revision,seq having count(*)<>1
    ), sides as (
      select game_id,offense_team_id as ball,count(*) as poss,countif(end_reason='turnover') as losses
      from possession where status='accepted' and period<=4 group by all
    ), changes as (
      select s.*,n.end_seq,g.home_team_id
      from steals s join game g using(game_id)
      join possession p on s.game_id=p.game_id and s.stream_revision=p.stream_revision
        and p.period=s.period and p.end_seq=s.seq+1 and p.end_reason='turnover'
        and p.status='accepted' and p.offense_team_id=s.ball and p.defense_team_id=s.thief
      join possession n on n.game_id=p.game_id and n.stream_revision=p.stream_revision
        and n.period=p.period and n.possession_seq=p.possession_seq+1 and n.start_seq=p.end_seq
        and n.offense_team_id=s.thief and n.defense_team_id=s.ball and n.status='accepted'
      where s.period<=4 and s.remaining_ms>=8000
    ), baskets as (
      select c.game_id,c.ball,c.seq,e.elapsed_ms-c.clock_ms as ms,
        if(c.thief=c.home_team_id,e.home_delta,e.away_delta) as pts
      from changes c join event e on c.game_id=e.game_id and c.stream_revision=e.stream_revision
        and c.period=e.period and e.seq>c.seq and e.seq<c.end_seq
    ), runs as (
      select game_id,ball,seq,sum(pts) as points,sum(if(ms<=8000,pts,0)) as quick
      from baskets group by all having min(ms)>=0 and sum(pts) between 0 and 5
    ), totals as (
      select game_id,ball,count(*) as live,sum(quick) as fast,sum(points) as following
      from runs group by all
    ) select game_id,game_date::date as day,ball::bigint as team,poss,losses,
        coalesce(live,0) as live,coalesce(fast,0) as fast,coalesce(following,0) as following
      from sides join game using(game_id) left join totals using(game_id,ball)
      anti join bad using(game_id) where season_type='regular' and poss>=60
      qualify count(*) over(partition by game_id)=2 order by game_id,team""",
        [year],
    ).df()


def games(build: Path, root: Path, end: int) -> pd.DataFrame:
    with duckdb.connect(config={"threads": 2}) as db:
        db.execute(
            """create temp table boxes as select lpad(game_id::varchar,10,'0') game_id,
         game_date::date as day, season_end as year,team_id team,player_id pid,stl,home
         from read_parquet(?) where not is_playoffs and season_end between 2010 and ?""",
            [str(build / "logs_2027.parquet"), end],
        )
        schedule = db.execute(
            """with old as (select game_id,day,year,team,bool_and(home) as home
          from boxes where year<2015 group by all)
          select * from old union all select lpad(g::varchar,10,'0'),d::date,s,t,hm
          from read_parquet(?) where not po and s between 2015 and ? order by day,game_id,home desc""",
            [str(build) + "-replay/apex_v3_calendar_2027.parquet", end],
        ).df()
        past = pd.concat([season(db, root, s) for s in range(2010, end + 1)], ignore_index=True)
    f = schedule.merge(past, on=["game_id", "day", "team"], how="left", validate="1:1")
    expected = {
        s: {2012: 990, 2013: 1229, 2020: 1059, 2021: 1080}.get(s, 1230)
        for s in range(2010, end + 1)
    }
    if (
        f.groupby("year").game_id.nunique().to_dict() != expected
        or f.home.isna().any()
        or f.poss.count() != len(past)
        or (f.live > f.losses).any()
        or (f.fast > f.following).any()
        or (f.poss.notna().groupby(f.year).mean() < 0.95).any()
    ):
        raise ValueError("invalid calendar or transition coverage")
    return f


def design(f: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
    """Center two latent effects per club: ball security and opponent pressure."""
    if (
        not f.day.is_monotonic_increasing
        or f.duplicated(["team", "day"]).any()
        or len(f) % 2
        or not np.array_equal(f.home.to_numpy(), np.arange(len(f)) % 2 == 0)
        or not np.array_equal(f.game_id.to_numpy()[::2], f.game_id.to_numpy()[1::2])
    ):
        raise ValueError("expected chronological paired sides")
    teams = f.team.to_numpy()
    # Per 100 offensive possessions. Last column: surplus over one point on a normal trip.
    y = f[["losses", "live", "fast", "following"]].to_numpy(dtype=float, copy=True)
    y[:, 3] -= y[:, 1]
    y *= 100 / f.poss.to_numpy()[:, None]
    league = np.array([15.0, 8.0, 6.0, 2.0])
    state: dict[int, np.ndarray] = {}
    zero = np.zeros((2, 4))
    x = np.zeros((len(f), 9))
    year = 0
    for rows in f.groupby("day", sort=False).indices.values():
        if year != f.year.iloc[rows[0]]:
            year = f.year.iloc[rows[0]]
            for profile in state.values():
                profile *= 0.5
        for i in rows:
            off = state.get(teams[i], zero)[0]
            defense = state.get(teams[i ^ 1], zero)[1]
            x[i, 0] = 1 if i % 2 == 0 else -1
            x[i, 1::2] = off
            x[i, 2::2] = defense
        good = rows[np.isfinite(y[rows]).all(axis=1)]
        for i in good:
            residual = y[i] - league - x[i, 1::2] - x[i, 2::2]
            state.setdefault(teams[i], zero.copy())[0] += 0.035 * residual
            state.setdefault(teams[i ^ 1], zero.copy())[1] += 0.035 * residual
        if len(good):
            league += 0.001 * len(good) * (y[good].mean(axis=0) - league)
    return x, y


def fit(year: np.ndarray, x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Prior-season calibration: total turnover profiles versus separate live and scoring profiles."""
    out = np.zeros((len(x), 2, 4))
    for s in np.unique(year[year >= 2015]):
        train = (year < s) & np.isfinite(y).all(axis=1)
        test = year == s
        for k, width in enumerate((3, 9)):
            z = x[train, :width]
            mu = z.mean(axis=0)
            scale = z.std(axis=0).clip(min=0.01)
            z = (z - mu) / scale
            coef = np.linalg.solve(z.T @ z + 1500 * np.eye(width), z.T @ y[train])
            out[test, k] = y[train].mean(axis=0) + (x[test, :width] - mu) / scale @ coef
    return out


def adjustment(pred: np.ndarray) -> np.ndarray:
    # Cost to the side losing possession: a forgone scoring chance plus excess
    # opponent points on the next possession. Don't count early points twice.
    delta = pred[:, 1] - pred[:, 0]
    cost = 1.05 * delta[:, 0] + delta[:, 3]
    return np.asarray(cost[1::2] - cost[::2])


def replay(build: Path, root: Path, parent: Path, end: int) -> pd.DataFrame:
    if hashlib.sha256(parent.read_bytes()).hexdigest() != PARENT:
        raise ValueError("expected schedule-corrected round eight")
    frame = pd.read_csv(parent, dtype={"game_id": str}, parse_dates=["day"])
    out = frame[frame.year <= end].copy()
    f = games(build, root, end)
    x, y = design(f)
    year = f.year.to_numpy()
    pred = fit(year, x, y)
    evaluation = year >= 2015
    for col in ("game_id", "year", "day"):
        if not np.array_equal(out[col].to_numpy(), f[col].to_numpy()[evaluation][::2]):
            raise ValueError("parent mismatch")
    out["anchor"] = out.candidate
    out["candidate"] = out.anchor + adjustment(pred[evaluation])
    valid = evaluation & np.isfinite(y).all(axis=1)
    print("team-games and steals", valid.sum(), int(f.live[valid].sum()))
    print(
        "RMSE turnover, live, early points, surplus",
        np.sqrt(np.mean((pred[valid] - y[valid, None]) ** 2, axis=0)),
    )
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
