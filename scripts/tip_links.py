"""#1029: lost creator-to-finisher connections versus within-game recipient swaps."""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd  # type: ignore[import-untyped]
from tip_delay import event_folder
from tip_network import PARENT


def links(db: duckdb.DuckDBPyConnection, data: Path, year: int) -> pd.DataFrame:
    """Keep a historical game only if individual FGM, 3PM and AST reconcile on both sides."""
    folder = event_folder(data, year)
    for table in ("event", "event_actor", "game"):
        db.read_parquet(str(folder / (table + ".parquet"))).create_view(table, replace=True)
    db.execute("""create or replace temp table made as
      select game_id::bigint gid, game_date::date as day,e.team_id::bigint team,seq,
        s.player_id::bigint finisher,a.player_id::bigint creator,home_delta+away_delta pts
      from event e join game using(game_id)
      left join (select * from event_actor where role='shooter' and slot=1) s
        using(game_id,stream_revision,seq,team_id)
      left join (select * from event_actor where role='other' and slot=2) a
        using(game_id,stream_revision,seq,team_id)
      where season_type='regular' and kind='shot' and home_delta+away_delta in (2,3)""")
    return db.execute(
        """with scoring as (
      select gid,day,team,finisher as pid,count(*) fg,countif(pts=3) threes from made group by all
    ), passing as (
      select gid,day,team,creator as pid,count(*) assists from made where creator is not null group by all
    ), totals as (
      select * from scoring full join passing using(gid,day,team,pid)
    ), bad as (
      select gid from totals full join (select * from boxes where year=?) using(gid,day,team,pid)
      where coalesce(fg,0) is distinct from fgm or coalesce(threes,0) is distinct from fg3m
         or coalesce(assists,0) is distinct from ast
      union select gid from made where finisher is null or finisher=creator
      union select gid from made group by gid,seq having count(*)!=1
    ) select gid,team,list(creator order by seq) filter (where creator is not null) as creators,
      list(finisher order by seq) filter (where creator is not null) as finishers
      from made anti join bad using(gid) group by all order by gid,team""",
        [year],
    ).df()


def history(build: Path, data: Path, end: int) -> pd.DataFrame:
    with duckdb.connect(config={"threads": 2}) as db:
        db.execute(
            """create temp table boxes as select game_id::bigint gid,game_date::date as day,
          season_end as year,team_id team,player_id pid,m,pts,fgm,fg3m,ast,home
          from read_parquet(?) where season_end between 2010 and ? and not is_playoffs""",
            [str(build / "logs_2027.parquet"), end],
        )
        teams = db.execute(
            """with b as (
          select year,gid,day,team,list(pid order by pid) ids,list(m order by pid) mins,
          sum(pts) pts,sum(ast) assists,bool_and(home) as host from boxes group by all
        ), cal as (
          select s as year,g as gid,d::date as day,t as team,hm from read_parquet(?) where not po and s between 2015 and ?
        ) select b.*,if(year<2015,host,hm) as home from b left join cal using(year,gid,day,team)
          order by year,team,day""",
            [str(build) + "-replay/apex_v3_calendar_2027.parquet", end],
        ).df()
        pairs = pd.concat([links(db, data, y) for y in range(2010, end + 1)], ignore_index=True)
    f = teams.merge(pairs, how="left", on=["gid", "team"], validate="1:1")
    expected = {
        y: {2012: 990, 2013: 1229, 2020: 1059, 2021: 1080}.get(y, 1230)
        for y in range(2010, end + 1)
    }
    if (
        f.duplicated(["team", "day"]).any()
        or f.home.isna().any()
        or f.duplicated(["gid", "home"]).any()
        or (f.groupby("gid").size() != 2).any()
        or f.groupby("year").gid.nunique().to_dict() != expected
        or (f.groupby("gid").creators.count() == 1).any()
        or (f.creators.notna().groupby(f.year).mean() < 0.95).any()
    ):
        raise ValueError("incomplete or ambiguous calendar or assist history")
    return f


def rewired(a: np.ndarray) -> np.ndarray:
    """Expected graph after each edge trades finishers with a uniform edge if neither becomes a self-pass."""
    if np.any(np.diag(a)) or (a < 0).any() or a.sum() == 0:
        raise ValueError("invalid assist graph")
    incoming, outgoing = a.sum(axis=0), a.sum(axis=1)
    # For new edge i -> j exclude i -> k paired with k -> j. Retain both
    # original edges if a proposed swap would create either kind of self-pass.
    b = np.outer(outgoing, incoming) - a @ a
    np.fill_diagonal(b, 0)
    return np.asarray((b + a * (incoming[:, None] + outgoing[None, :] - a.T)) / a.sum())


def disruption(a: np.ndarray, lost: np.ndarray) -> np.ndarray:
    """Broken links and concentration of lost partners among retained players."""
    keep = 1 - lost
    creators = lost @ a
    finishers = a @ lost
    return np.array(
        [
            creators @ keep,
            (creators**2 / (a.sum(axis=0) + 5)) @ keep,
            (finishers**2 / (a.sum(axis=1) + 5)) @ keep,
        ]
    )


def features(f: pd.DataFrame) -> np.ndarray:
    # Indices only: a new player adds zero rows/columns to every earlier observation.
    if not f.day.is_monotonic_increasing or f.day.duplicated().any():
        raise ValueError("expected one team game per date")
    ids = np.unique(np.concatenate(f.ids.to_list()))
    n = len(ids)
    mins = np.zeros((len(f), n))
    graph = np.zeros((len(f), 2, n, n))
    result = np.zeros((len(f), 12))
    valid: list[int] = []
    for i, r in enumerate(f.itertuples()):
        # Prior 20 reconciled team games; do not inspect today's support to forecast it.
        if len(valid) >= 10:
            window = valid[-20:]
            recent = mins[window[-3:]].T @ np.array([0.15, 0.25, 0.60])
            role = mins[window].mean(axis=0)
            lost = (1 - recent / role.clip(min=1)).clip(0, 1)
            a, b = graph[window].sum(axis=0)
            base = disruption(b, lost)
            result[i] = np.r_[
                1.0,
                float(r.home),
                float((r.day - f.day.iloc[i - 1]).days == 1),
                lost @ role / 48,
                lost @ a.sum(axis=1) / len(window),
                lost @ a.sum(axis=0) / len(window),
                base / len(window),
                (disruption(a, lost) - base) / len(window),
            ]
        if not isinstance(r.creators, np.ndarray):
            continue
        if len(np.unique(r.ids)) != len(r.ids) or len(r.creators) != r.assists:
            raise ValueError("ambiguous roster or links")
        mins[i, np.searchsorted(ids, r.ids)] = r.mins * 240 / sum(r.mins)
        np.add.at(
            graph[i, 0], (np.searchsorted(ids, r.creators), np.searchsorted(ids, r.finishers)), 1
        )
        graph[i, 1] = rewired(graph[i, 0])
        valid.append(i)
    return result


def predict(year: np.ndarray, x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Paired regressions: common features and degree-matched null versus added edge information."""
    out = np.zeros((len(x), 2, 2))
    for s in np.unique(year[year >= 2015]):
        train = (year < s) & (x[:, 0] > 0)
        test = (year == s) & (x[:, 0] > 0)
        for k, width in enumerate((9, 12)):
            z = x[train, :width].copy()
            mean = z.mean(axis=0)
            mean[0] = 0
            scale = z.std(axis=0).clip(min=0.001)
            scale[0] = 1
            z = (z - mean) / scale
            ridge = np.eye(width) * 2000
            ridge[0, 0] = 0
            coef = np.linalg.solve(z.T @ z + ridge, z.T @ y[train])
            out[test, k] = (x[test, :width] - mean) / scale @ coef
    return out


def replay(build: Path, data: Path, parent: Path, end: int) -> pd.DataFrame:
    if hashlib.sha256(parent.read_bytes()).hexdigest() != PARENT:
        raise ValueError("expected schedule-corrected round eight")
    frame = pd.read_csv(parent, dtype={"game_id": str}, parse_dates=["day"])
    frame = frame[frame.year <= end].copy()
    f = history(build, data, end)
    x = np.zeros((len(f), 12))
    for rows in f.groupby(["year", "team"]).indices.values():
        x[rows] = features(f.iloc[rows])
    # Targets are changes from a trailing team average, never today's observations as features.
    stats = f[["assists", "pts"]].astype(float)
    history_mean = stats.groupby([f.year, f.team]).transform(
        lambda v: v.shift().rolling(20, min_periods=1).mean()
    )
    y = (stats - history_mean).to_numpy()
    pred = predict(f.year.to_numpy(), x, y)
    test = (f.year.to_numpy() >= 2015) & (x[:, 0] > 0)
    print(
        "eligible sides", test.sum(), "reconciled sides", f.loc[f.year >= 2015, "creators"].count()
    )
    print(
        "assist and score RMSE, null then observed",
        np.sqrt(np.mean((pred[test] - y[test, None, :]) ** 2, axis=0)),
    )
    f["change"] = (pred[:, 1, 1] - pred[:, 0, 1]) * np.where(f.home, 1, -1)
    paired = f.loc[f.year >= 2015].groupby(["gid", "year", "day"], as_index=False).change.sum()
    out = frame.assign(gid=frame.game_id.astype(int)).merge(
        paired, on=["gid", "year", "day"], how="outer", validate="1:1"
    )
    if len(out) != len(frame) or out.change.isna().any():
        raise ValueError("missing paired games")
    out["anchor"] = out.candidate
    out["candidate"] = out.anchor + out.change
    return out.sort_values(["day", "game_id"]).drop(columns=["gid", "change"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("build", "data", "parent", "output"):
        parser.add_argument(arg, type=Path)
    parser.add_argument("--end", type=int, choices=[2024, 2026], default=2026)
    args = parser.parse_args()
    replay(args.build, args.data, args.parent, args.end).to_csv(
        args.output, index=False, float_format="%.9f", mode="x"
    )
