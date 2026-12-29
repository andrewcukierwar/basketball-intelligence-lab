"""#1029: forecast returns from missed games separately from minutes on return."""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd  # type: ignore[import-untyped]
from sklearn.ensemble import HistGradientBoostingClassifier, HistGradientBoostingRegressor  # type: ignore[import-untyped]
from tip_network import PARENT

BASIC = ["missed", "role"]
BOX = BASIC + ["days", "gap", "played", "last_m", "load", "game_no", "prior_misses"]
NEWS = ["listed", "status", "previous_list", "previous_status"]


def reports(db: duckdb.DuckDBPyConnection) -> None:
    # Use the last entire list, not the last mention of each player. Ignore all
    # inferred report IDs. Match the printed name to an earlier game instead.
    db.execute("""
    create macro namekey(s) as regexp_replace(strip_accents(lower(s)), '[^a-z]', '', 'g');
    create temp table lists as
      select c.gid,c.team,s.source,s.published_at,s.game_id,s.team_id,s.game_date
      from calendar c join submissions s on s.game_id::bigint=c.gid and s.team_id=c.team
        and s.game_date=c.day and s.season_end=c.year
      where state='reported' and (published_at at time zone 'America/New_York')::date < c.day
      qualify row_number() over (partition by gid,team order by published_at desc,source)=1;
    create temp table news as
      select gid,team,namekey(split_part(printed_name,',',2)||split_part(printed_name,',',1)) as k,
        min(case status when 'out' then 0 when 'doubtful' then 1 when 'questionable' then 2
                        when 'probable' then 3 when 'available' then 4 end) as code
      from lists join players using(game_id,team_id,game_date,source,published_at)
      where contains(printed_name, ',') group by all having count(*)=1;
    """)


def spells(db: duckdb.DuckDBPyConnection) -> pd.DataFrame:
    """Carry each appearance forward only until the next appearance, including its date."""
    reports(db)
    return db.sql("""
    with cal as (
      select *,row_number() over w as game_no, lag(gid) over w as prev,day-lag(day) over w as gap
      from calendar window w as(partition by year,team order by day)
    ), history as (
      select year,gid,team,day,game_no,pid,m as last_m,
        count(*) over w as played,round(avg(m) over w,4) as role,round(avg(usage) over w,4) as load,
        game_no-min(game_no) over w+1-count(*) over w as prior_misses,
        lead(day) over(partition by year,pid order by day) as next_day,
        namekey(d.player) as k
      from cal join boxes using(gid,team,year,day)
      left join names d using(year,gid,team,pid)
      window w as(partition by year,team,pid order by day rows between 9 preceding and current row)
    ), pool as (
      select c.*,h.pid,h.k,h.played,h.role,h.load,h.last_m,h.prior_misses,
        c.game_no-h.game_no-1 as missed,c.day-h.day as days
      from cal c join history h on c.year=h.year and c.team=h.team
        and c.game_no between h.game_no+2 and h.game_no+11
        and (h.next_day is null or c.day<=h.next_day)
      where h.played>=5 and h.role>=20
    )
    select p.* exclude(k,prev), l.gid is not null as listed,n.code::double as status,
      b.gid is not null as previous_list,a.code::double as previous_status,
      coalesce(y.m,0) as actual
    from pool p left join lists l using(gid,team) left join news n using(gid,team,k)
    left join lists b on b.gid=p.prev and b.team=p.team
    left join news a on a.gid=p.prev and a.team=p.team and a.k=p.k
    left join boxes y on y.gid=p.gid and y.team=p.team and y.pid=p.pid
    order by p.day,p.gid,p.team,p.pid
    """).df()


def load(build: Path, data: Path, end: int, frame: pd.DataFrame) -> pd.DataFrame:
    with duckdb.connect(config={"threads": 2}) as db:
        db.execute(
            """create temp table boxes as select season_end as year,game_id::bigint gid,
            game_date::date as day, team_id team,player_id pid,m,fga+.44*fta+.5*ast+tov as usage
            from read_parquet(?) where season_end between 1997 and ? and not is_playoffs
              and m>0 and game_id<>20700367""",
            [str(build / "logs_2027.parquet"), end],
        )
        db.execute(
            """create temp table calendar as
          select distinct year,gid,day,team,false as home from boxes where year<=2014
          union all select s,g,d::date,t,hm from read_parquet(?) where not po and s between 2015 and ?""",
            [str(build) + "-replay/apex_v3_calendar_2027.parquet", end],
        )
        db.execute(
            """create temp table names as select season_end as year,game_id::bigint gid,
          team_id team,player_id pid,min(player) as player from read_parquet(?)
          where season_end between 2019 and ? and game_id like '002%' group by all having count(*)=1""",
            [str(data.parent / "raw/stats-mirror-936-v3/defense.parquet"), end],
        )
        for table in ("players", "submissions"):
            db.read_parquet(str(data / f"injury-unified-v1/{table}.parquet")).filter(
                f"season_end between 2019 and {end} and game_id like '002%'"
            ).create_view(table)
        db.register("ledger", frame[["year", "day", "gid"]])
        if (
            db.sql("""select team,day from calendar group by all having count(*)<>1 or day is null
          union all select pid,day from boxes group by all having count(*)<>1
          union all select gid,day from ledger full join (select * from calendar where year>=2015)
            using(year,day,gid) group by all having count(ledger.gid)<>2 or count(distinct home)<>2
            or count(distinct team)<>2""")
            .limit(1)
            .fetchall()
        ):
            raise ValueError("ambiguous calendar or appearances")
        x = spells(db)
    if x.duplicated(["gid", "team", "pid"]).any() or set(x.loc[x.status.notna(), "year"]) != set(
        range(2019, end + 1)
    ):
        raise ValueError("duplicate spells or missing report coverage")
    return x


def predict(train: pd.DataFrame, test: pd.DataFrame, cols: list[str]) -> np.ndarray:
    if train.day.max() >= test.day.min():
        raise ValueError("overlapping dates")
    options = dict(
        max_iter=60, max_leaf_nodes=8, min_samples_leaf=65, early_stopping=False, random_state=1029
    )
    back = train.actual > 0
    prob = (
        HistGradientBoostingClassifier(**options)
        .fit(train[cols], back)
        .predict_proba(test[cols])[:, 1]
    )
    minutes = (
        HistGradientBoostingRegressor(**options)
        .fit(train.loc[back, cols], train.actual[back])
        .predict(test[cols])
    )
    return np.column_stack([prob, minutes, prob * minutes])


def forecast(x: pd.DataFrame) -> pd.DataFrame:
    train = x[x.year < 2015]
    f = x[x.year >= 2015].copy()
    for label, cols in [("base", BASIC), ("box", BOX)]:
        f[[label + s for s in ("_p", "_m", "")]] = predict(train, f, cols)
    # Separately isolate report information on identical training samples.
    later = []
    for year, test in f[f.year >= 2020].groupby("year"):
        past = f[(f.year >= 2019) & (f.year < year)]
        test = test.copy()
        for label, cols in [("matched", BOX), ("news", BOX + NEWS)]:
            test[[label + s for s in ("_p", "_m", "")]] = predict(past, test, cols)
        later.append(test)
    f = pd.concat([f[f.year < 2020], *later])
    value = (
        (3 + 0.18 * (f.role - 28) + 0.16 * (f.load - 14)).clip(0, 9) / 48 * np.where(f.home, 1, -1)
    )
    f["duration"] = (f.box - f.base) * value
    f["bulletin"] = (f.news - f.matched).fillna(0) * value
    return f


def correct(frame: pd.DataFrame, f: pd.DataFrame) -> pd.DataFrame:
    out = frame.copy()
    out["anchor"] = frame.candidate
    z = f.groupby("gid")[["duration", "bulletin"]].sum().reindex(frame.gid, fill_value=0).to_numpy()
    # Relearn incremental value after the parent itself starts using reports.
    for year in sorted(frame.year.unique()):
        train = (frame.year < year) & (frame.year >= (2019 if year >= 2019 else 2015))
        test = frame.year == year
        a = z[train]
        prior = np.array([0.5 if year < 2019 else 0.125, 0.0])
        coef = np.linalg.solve(
            a.T @ a + 400 * np.eye(2),
            a.T @ (out.margin - out.anchor)[train].to_numpy() + 400 * prior,
        )
        out.loc[test, "candidate"] = out.anchor[test] + z[test] @ coef
        print(year, coef)
    return out.drop(columns="gid")


def replay(build: Path, data: Path, parent: Path, end: int) -> pd.DataFrame:
    if hashlib.sha256(parent.read_bytes()).hexdigest() != PARENT:
        raise ValueError("expected schedule-corrected round eight")
    frame = pd.read_csv(parent, dtype={"game_id": str}, parse_dates=["day"])
    frame = frame[frame.year <= end].copy()
    frame["gid"] = frame.game_id.astype(int)
    f = forecast(load(build, data, end, frame))
    out = correct(frame, f)
    print(
        "spells, games, statuses, prior statuses",
        len(f),
        f.gid.nunique(),
        f.status.count(),
        f.previous_status.count(),
    )
    for label in ("base", "box", "matched", "news"):
        g = f[f[label].notna()]
        back = g.actual > 0
        print(
            label,
            len(g),
            "Brier",
            np.mean((g[label + "_p"] - back.astype(float)) ** 2),
            "conditional RMSE",
            np.sqrt(np.mean((g[label + "_m"][back] - g.actual[back]) ** 2)),
            "minutes RMSE",
            np.sqrt(np.mean((g[label] - g.actual) ** 2)),
        )
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("build", "data", "parent", "output"):
        parser.add_argument(arg, type=Path)
    parser.add_argument("--end", type=int, choices=[2024, 2026], default=2026)
    args = parser.parse_args()
    replay(args.build, args.data, args.parent, args.end).to_csv(
        args.output, index=False, float_format="%.9f", mode="x"
    )
