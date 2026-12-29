"""#1029: value rotation disruption from projected early foul trouble, not live fouls."""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd  # type: ignore[import-untyped]
from tip_network import PARENT

CALLS = "2729bde0f188d96aaa8fc170f7bfd43ed9baa0e5e082a552391641c23a9a67de"
KEY = ["gid", "day", "team"]
ROLE = ["minutes", "usage", "big", "pf", "trouble"]
PRESSURE = ["fta", "drawn", "forced"]


def reconcile(box: pd.DataFrame, calls: pd.DataFrame) -> pd.DataFrame:
    b = box.merge(calls, how="left", on=KEY + ["pid"], validate="1:1")
    ok = b.gid.isin(calls.gid) & b.n.fillna(0).eq(b.pf)
    b["trouble"] = ((b.q1 >= 2) | (b.half1 >= 3)).astype(float).where(ok)
    return b


def features(schedule: pd.DataFrame, b: pd.DataFrame) -> pd.DataFrame:
    """Project regulars from the previous game and pressure from prior opponents."""
    if (
        schedule.duplicated(["team", "day"]).any()
        or schedule.duplicated(["gid", "home"]).any()
        or schedule[["day", "home"]].isna().any().any()
    ):
        raise ValueError("invalid schedule")
    games = schedule.sort_values(["team", "day"]).reset_index(drop=True)
    if games.groupby("gid").size().ne(2).any():
        raise ValueError("missing side")
    games["opp"] = games.groupby("gid").team.transform("sum") - games.team
    games["prev"] = games.groupby(["team", "year"]).gid.shift()
    b = b.sort_values(["team", "day", "pid"]).reset_index(drop=True)
    totals = b.groupby(KEY, as_index=False).agg(
        fta=("fta", "sum"),
        drawn=("pf", "sum"),
        forced=("trouble", "sum"),
        valid=("trouble", "count"),
    )
    totals.loc[totals.valid < 6, "forced"] = np.nan
    # Opponent FTA, and fouls and early trouble committed AGAINST that opponent.
    g = games.merge(totals[KEY + ["fta"]], on=KEY, how="left", validate="1:1")
    g = g.merge(
        totals.rename(columns={"team": "opp"})[["gid", "day", "opp", "drawn", "forced"]],
        on=["gid", "day", "opp"],
        how="left",
        validate="1:1",
    )
    pressure = (
        g.groupby(["team", "year"])[PRESSURE]
        .rolling(20, min_periods=5, closed="left")
        .mean()
        .droplevel([0, 1])
    )
    g[PRESSURE] = pressure
    g = games.merge(
        g[["gid", "team", *PRESSURE]].rename(columns={"team": "opp"}),
        on=["gid", "opp"],
        validate="1:1",
    )
    # The row to be joined is the LAST appearance, inclusive, never today's player list.
    profile = (
        b.groupby(["team", "year", "pid"])[ROLE]
        .rolling(20, min_periods=5)
        .mean()
        .droplevel([0, 1, 2])
    )
    prev = (
        b[["gid", "team", "year", "pid", "day"]]
        .join(profile)
        .rename(columns={"gid": "prev", "day": "last"})
    )
    x = g.merge(prev, on=["year", "team", "prev"], validate="1:m").dropna(subset=ROLE + PRESSURE)
    if (x["last"] >= x.day).any():
        raise ValueError("invalid lag")
    x = x.loc[x.minutes >= 15].sort_values(["day", "gid", "team", "pid"])
    return x.merge(
        b[KEY + ["pid", "minutes", "trouble"]].rename(
            columns={"minutes": "actual", "trouble": "label"}
        ),
        on=KEY + ["pid"],
        how="left",
        validate="1:1",
    )


def forecast(x: pd.DataFrame) -> pd.DataFrame:
    train = ((x.year <= 2014) & x.label.notna()).to_numpy()
    test = (x.year >= 2015).to_numpy()
    if not train.any() or x.day[train].max() >= x.day[test].min():
        raise ValueError("invalid training dates")
    raw = x[ROLE + PRESSURE].to_numpy(float)
    z = (raw - raw[train].mean(axis=0)) / raw[train].std(axis=0).clip(min=1e-6)
    role = z[:, : len(ROLE)]
    opp = z[:, len(ROLE) :]
    simple = np.column_stack([role, role**2])
    full = np.column_stack([simple, opp, opp * role[:, 2:3], opp * role[:, 3:4]])
    out = x.loc[test].copy()

    def ridge(design: np.ndarray, y: np.ndarray) -> tuple[float, np.ndarray]:
        a = design[train]
        center = float(y.mean())
        slopes = np.linalg.solve(a.T @ a + 500 * np.eye(a.shape[1]), a.T @ (y - center))
        return center, slopes

    labels = x.label.to_numpy()[train]
    for name, design in [("base", simple), ("pressure", full)]:
        mu, beta = ridge(design, labels)
        out[name] = (mu + design[test] @ beta).clip(0, 1)
    # Learn the minutes association conditional on role and matchup, allowing
    # larger losses for regulars. The realized indicator only enters the training fit.
    t = labels - labels.mean()
    design = np.column_stack([full[train], t, t * role[train, 0]])
    loss = x.actual.to_numpy()[train] - x.minutes.to_numpy()[train]
    effect = np.linalg.solve(
        design.T @ design + 500 * np.eye(design.shape[1]), design.T @ (loss - loss.mean())
    )
    shift = effect[-2] + effect[-1] * role[test, 0]
    out["minutes_delta"] = (out.pressure - out.base) * shift
    # R11 replacement scale. Price only the difference from normal foul exposure.
    value = (3 + 0.18 * (out.minutes - 28) + 0.16 * (out.usage - 14)).clip(0, 9)
    out["delta"] = out.minutes_delta * value / 48
    print("training labels, minute effects", len(labels), effect[-2:])
    return out


def replay(build: Path, calls: Path, parent: Path, end: int) -> pd.DataFrame:
    if hashlib.sha256(parent.read_bytes()).hexdigest() != PARENT:
        raise ValueError("expected corrected R8")
    frame = pd.read_csv(parent, dtype={"game_id": str}, parse_dates=["day"])
    frame = frame.loc[frame.year <= end].copy()
    frame["anchor"] = frame.candidate
    with duckdb.connect() as db:
        b = db.execute(
            """select season_end as year,game_id::bigint gid,game_date::date as day,team_id team,player_id pid,m as minutes,pf,fta,home,
          fga+.44*fta+.5*ast+tov as usage,(oreb+dreb+2*blk)*36/(m+5) as big from read_parquet(?)
          where season_end between 2007 and ? and not is_playoffs and m>0 order by day,gid,team,pid""",
            [str(build / "logs_2027.parquet"), end],
        ).df()
        schedule = db.execute(
            """select s as year,g::bigint gid,d::date as day,t team,hm as home from read_parquet(?) where not po and s between 2013 and ?""",
            [str(build) + "-replay/apex_v3_calendar_2027.parquet", end],
        ).df()
    history = b.loc[b.year < 2013, schedule.columns].drop_duplicates()
    schedule = pd.concat([history, schedule], ignore_index=True)
    if hashlib.sha256(calls.read_bytes()).hexdigest() != CALLS:
        raise ValueError("unexpected historical whistle data")
    events = pd.read_csv(calls, parse_dates=["day"])
    box = reconcile(b, events)
    print(
        "matched player boxes",
        box.trouble.count(),
        "of",
        len(box),
        "games missing calls",
        b.loc[~b.gid.isin(events.gid), "gid"].nunique(),
    )
    out = forecast(features(schedule, box))
    for arm in ["base", "pressure"]:
        print(arm, "observations", out.label.count(), "Brier", ((out[arm] - out.label) ** 2).mean())
    adj = out.groupby(["gid", "home"]).delta.sum().unstack()
    delta = adj[True] - adj[False]
    expected = frame.assign(gid=frame.game_id.astype(int))
    check = schedule.loc[(schedule.year >= 2015) & schedule.home].merge(
        expected, on=["year", "gid", "day"], how="outer", indicator=True, validate="1:1"
    )
    if not check._merge.eq("both").all():
        raise ValueError("ledger mismatch")
    frame["candidate"] += expected.gid.map(delta).fillna(0)
    print(
        "supported games",
        delta.count(),
        "RMS adjustment",
        np.sqrt(((frame.candidate - frame.anchor) ** 2).mean()),
    )
    return frame


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("build", "calls", "parent", "output"):
        parser.add_argument(arg, type=Path)
    parser.add_argument("--end", choices=[2024, 2026], type=int, default=2026)
    args = parser.parse_args()
    replay(args.build, args.calls, args.parent, args.end).to_csv(
        args.output, index=False, float_format="%.9f", mode="x"
    )
