"""#1029: forecast a rotation shock from the previous game's exit pattern."""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd  # type: ignore[import-untyped]
from sklearn.ensemble import HistGradientBoostingRegressor  # type: ignore[import-untyped]
from tip_network import PARENT

BOX = ["role", "load", "samples", "span", "minutes", "pf", "shortfall", "gap"]
EXIT = ["last", "first", "exit_margin"]


def exits(path: Path) -> pd.DataFrame:
    """Use possession order (not elapsed clock time); include offense and defense."""
    with np.load(path) as z:
        ix = z["idx"]
        use = z["reg"][ix]
        ids = np.column_stack([z["off"][use], z["defn"][use]])
        p = ix[use]
        game = z["gid"][p]
        day = z["day"][p]
        margin = abs(z["ctx"][p, 1])
    if np.any(np.diff(p) < 0) or np.any(ids <= 0):
        raise ValueError("invalid segment order or player")
    bounds = np.r_[0, np.flatnonzero(np.diff(game)) + 1, len(game)]
    if len(np.unique(game)) != len(bounds) - 1:
        raise ValueError("non-contiguous game")
    out = []
    for i, j in zip(bounds[:-1], bounds[1:]):
        if day[i:j].min() != day[i:j].max():
            raise ValueError("inconsistent game day")
        pid, first, inv = np.unique(ids[i:j].ravel(), return_index=True, return_inverse=True)
        last = np.zeros(len(pid), dtype=int)
        np.maximum.at(last, inv, np.arange(inv.size) // 10)
        n = p[j - 1] - p[i] + 1
        for player, a, b in zip(pid, first // 10, last):
            out.append(
                (
                    game[i],
                    day[i],
                    player,
                    (p[i + a] - p[i]) / n,
                    (p[i + b] - p[i] + 1) / n,
                    margin[i + b],
                )
            )
    return pd.DataFrame(out, columns=["gid", "ordinal", "pid", "first", "last", "exit_margin"])


def pairs(schedule: pd.DataFrame, boxes: pd.DataFrame, events: pd.DataFrame) -> pd.DataFrame:
    """One row per *previous* participant, even if absent or traded today."""
    if schedule.duplicated(["team", "day"]).any() or schedule.day.isna().any():
        raise ValueError("invalid schedule")
    games = schedule.sort_values(["team", "day"]).copy()
    prev = games.groupby(["team", "year"])[["gid", "day"]].shift()
    games["gap"] = (games.day - prev.day).dt.days
    games["prev_gid"] = prev.gid
    games["prev_day"] = prev.day
    b = boxes.sort_values(["team", "day", "pid"]).copy()
    if b.duplicated(["team", "day", "pid"]).any():
        raise ValueError("duplicate player")
    # Role before the potential exit, not including the shortened appearance itself.
    hist = b.groupby(["team", "year", "pid"], sort=False)
    for col, name in [("minutes", "role"), ("usage", "load")]:
        rolling = (
            hist[col].rolling(12, min_periods=1).mean().reset_index(level=[0, 1, 2], drop=True)
        )
        b[name] = rolling.groupby([b.team, b.year, b.pid]).shift()
    b["samples"] = hist.cumcount().clip(upper=12)
    b["span"] = (b.day - hist.day.shift()).dt.days
    b["shortfall"] = b.role - b.minutes
    b = b.merge(events, on=["gid", "pid"], how="left", validate="1:1")
    if (b.ordinal.notna() & (b.ordinal != b.day.map(pd.Timestamp.toordinal))).any():
        raise ValueError("exit date mismatch")
    lag = b.rename(columns={"gid": "prev_gid", "day": "prev_day"})
    x = games.merge(lag, on=["team", "year", "prev_gid", "prev_day"], how="inner", validate="1:m")
    if (x.gap <= 0).any():
        raise ValueError("invalid lag")
    return x[(x.samples >= 3) & (x.role >= 15) & x["last"].notna()].sort_values(
        ["day", "gid", "team", "pid"]
    )


def targets(x: pd.DataFrame, boxes: pd.DataFrame) -> np.ndarray:
    keys = ["gid", "day", "team", "pid", "year"]
    return np.asarray(
        x[keys]
        .merge(boxes[keys + ["minutes"]], how="left", on=keys, validate="1:1")
        .minutes.fillna(0)
        .to_numpy()
    )


def forecast(x: pd.DataFrame, boxes: pd.DataFrame) -> pd.DataFrame:
    train = x[x.year <= 2014]
    test = x[x.year >= 2015].copy()
    if train.day.max() >= test.day.min():
        raise ValueError("overlapping dates")
    y = targets(train, boxes[boxes.year <= 2014])
    for cols, name in [(BOX, "baseline"), (BOX + EXIT, "timed")]:
        model = HistGradientBoostingRegressor(
            max_iter=100,
            max_leaf_nodes=12,
            min_samples_leaf=100,
            learning_rate=0.08,
            early_stopping=False,
            random_state=1029,
        )
        model.fit(train[cols], y)
        test[name] = model.predict(test[cols])
    # Relative to the replacement player, 3 points/48 for a 28-minute, 14-load role.
    impact = (3 + 0.18 * (test.role - 28) + 0.16 * (test.load - 14)).clip(0, 9)
    test["change"] = (test.timed - test.baseline) * impact / 48
    return test


def replay(build: Path, parent: Path, end: int) -> pd.DataFrame:
    if hashlib.sha256(parent.read_bytes()).hexdigest() != PARENT:
        raise ValueError("expected schedule-corrected round eight")
    frame = pd.read_csv(parent, dtype={"game_id": str}, parse_dates=["day"])
    frame = frame[frame.year <= end].copy()
    frame["anchor"] = frame.candidate
    with duckdb.connect() as db:
        boxes = db.execute(
            """select season_end as year,game_id::bigint gid,game_date::date as day,team_id team,player_id pid,m as minutes,pf,
        fga+.44*fta+.5*ast+tov as usage from read_parquet(?) where season_end between 2007 and ? and not is_playoffs and m>0 order by day,gid,team,pid""",
            [str(build / "logs_2027.parquet"), end],
        ).df()
        schedule = db.execute(
            """select s as year,g::bigint gid,d::date as day,t team,hm as home from read_parquet(?) where not po and s between 2015 and ?""",
            [str(build) + "-replay/apex_v3_calendar_2027.parquet", end],
        ).df()
    expected = frame.assign(gid=frame.game_id.astype(int))[["year", "gid", "day"]]
    check = schedule.merge(expected, on=["year", "gid", "day"], validate="m:1")
    if (
        len(check) != len(schedule)
        or len(check) != 2 * len(frame)
        or check.home.isna().any()
        or check.duplicated(["gid", "home"]).any()
    ):
        raise ValueError("invalid schedule sides")
    history = boxes.loc[boxes.year <= 2014, ["year", "gid", "day", "team"]].drop_duplicates()
    calendar = pd.concat([history, schedule], ignore_index=True)
    events = pd.concat(
        [exits(build / f"panels/{year - 1}.npz") for year in range(2007, end + 1)],
        ignore_index=True,
    )
    x = pairs(calendar, boxes, events)
    test = forecast(x, boxes)
    # Report player-level diagnostic only after predicting; not a fit or a selection criterion.
    actual = targets(test, boxes)
    for arm in ("baseline", "timed"):
        print(arm, len(test), np.sqrt(np.mean((actual - test[arm]) ** 2)))
    print("history games", test.gid.nunique())
    delta = (test.change * np.where(test.home, 1, -1)).groupby(test.gid).sum()
    # Dampen the independent signal when official injury lists already inform R8.
    frame["candidate"] = frame.anchor + frame.game_id.astype(int).map(delta).fillna(0) * np.where(
        frame.year < 2019, 1.0, 0.25
    )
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
