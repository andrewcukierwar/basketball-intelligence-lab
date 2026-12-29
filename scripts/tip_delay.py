"""#1029: forecast first-attempt timing and conversion from earlier possessions."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd  # type: ignore[import-untyped]
from tip_network import PARENT


def event_folder(root: Path, year: int) -> Path:
    label = f"{year - 1}-{year % 100:02d}"
    ledger = root / "stint-split-history-v1/v1" / label
    pin = json.loads((ledger / "manifest.json").read_text())["pilot_manifest_sha256"]
    matches = [
        m.parent
        for m in (root / label).glob("*/manifest.json")
        if hashlib.sha256(m.read_bytes()).hexdigest() == pin
    ]
    if len(matches) != 1:
        raise ValueError("ambiguous event source")
    return matches[0]


def attempts(db: duckdb.DuckDBPyConnection, root: Path, year: int) -> pd.DataFrame:
    """Elapsed game time, not an inferred shot clock. No calibration on later years."""
    label = f"{year - 1}-{year % 100:02d}"
    ledger = root / "stint-split-history-v1/v1" / label
    folder = event_folder(root, year)
    return db.execute(
        """with shots as (
        select game_id,stream_revision,seq,team_id,possession_seq,points_delta as points
        from read_parquet(?) where left(game_id,3)='002' and shot_class in ('fg2','fg3')
        qualify row_number() over(partition by game_id,stream_revision,possession_seq order by seq)=1
    ), events as (
        select game_id,stream_revision,seq,elapsed_ms,period,remaining_ms from read_parquet(?)
        where left(game_id,3)='002'
    ), people as (
        select game_id,stream_revision,seq,team_id,player_id::bigint as player from read_parquet(?)
        where role='shooter' and left(game_id,3)='002'
    ), starts as (
        select game_id,stream_revision,possession_seq,period,offense_team_id as team_id,
            start_seq-1 as prior_seq from read_parquet(?) where status='accepted' and period<=4
    ), games as (
        select game_id,game_date::date as day from read_parquet(?) where season_type='regular'
    ) select game_id,day,team_id::bigint as team,player,points,seq,
      e.elapsed_ms-coalesce(b.ms,(s.period-1)*720000) as duration
      from shots join starts s using(game_id,stream_revision,possession_seq,team_id)
      join events e using(game_id,stream_revision,seq,period)
      join people using(game_id,stream_revision,seq,team_id) join games using(game_id)
      left join (select game_id,stream_revision,period,seq as prior_seq,elapsed_ms ms from events) b
        using(game_id,stream_revision,period,prior_seq)
      where (prior_seq=0 or b.ms is not null or s.period>1) and e.remaining_ms>=24000
      order by day,game_id,team,seq""",
        [str(ledger / "attempt_ledger.parquet")]
        + [
            str(folder / (name + ".parquet"))
            for name in ["event", "event_actor", "possession", "game"]
        ],
    ).df()


def summarize(d: pd.DataFrame, prior: pd.DataFrame) -> pd.DataFrame:
    """Historical labels and shooter profiles. Shift team totals before using them."""
    if (
        d.duplicated(["game_id", "seq"]).any()
        or not d.points.isin([0, 2, 3]).all()
        or (d.duration < 0).any()
    ):
        raise ValueError("invalid shot history")
    if prior.day.max() >= d.day.min():
        raise ValueError("overlapping seasons")
    # Regress each player's prior split toward his overall rate plus league split effect.
    rates = prior.groupby("player").points.agg(["size", "sum"])
    rates["ability"] = (rates["sum"] + 100 * prior.points.mean()) / (rates["size"] + 100)
    shots = d.copy()
    shots["ability"] = shots.player.map(rates.ability).fillna(prior.points.mean())
    shots["late"] = (shots.duration >= 18000).astype(int)
    for group, name in [(0, "early"), (1, "slow")]:
        sub = prior[(prior.duration >= 18000) == bool(group)]
        offset = sub.points.mean() - prior.points.mean()
        totals = sub.groupby("player").points.agg(["size", "sum"])
        profile = (totals["sum"] + 80 * (rates.ability + offset)) / (totals["size"] + 80)
        shots[name] = shots.player.map(profile).fillna(shots.ability + offset)
    shots["late_pts"] = shots.points * shots.late
    shots["late_skill"] = shots.late * shots.slow
    shots["early_skill"] = (1 - shots.late) * shots.early
    g = shots.groupby(["game_id", "day", "team"]).agg(
        n=("points", "size"),
        points=("points", "sum"),
        late=("late", "sum"),
        late_pts=("late_pts", "sum"),
        ability=("ability", "sum"),
        late_skill=("late_skill", "sum"),
        early_skill=("early_skill", "sum"),
    )
    return g.reset_index()


def history(build: Path, root: Path, end: int) -> pd.DataFrame:
    with duckdb.connect(config={"threads": 2}) as db:
        schedule = db.execute(
            """select lpad(g::varchar,10,'0') game_id,d::date as day,s as year,t team,hm as home,opp
            from read_parquet(?) where not po and s between 2014 and ? order by day,game_id,home desc""",
            [str(build) + "-replay/apex_v3_calendar_2027.parquet", end],
        ).df()
        prior = attempts(db, root, 2013)
        parts = []
        for y in range(2014, end + 1):
            d = attempts(db, root, y)
            parts.append(summarize(d, prior))
            prior = d
    totals = pd.concat(parts, ignore_index=True)
    keys = ["game_id", "day", "team"]
    games = schedule.merge(totals, on=keys, how="left", validate="1:1")
    if games.n.count() != len(totals) or games.groupby("year").n.count().min() < 1800:
        raise ValueError("calendar or history coverage")
    print(
        "team games missing prior evidence source by year",
        games.n.isna().groupby(games.year).sum().to_dict(),
    )
    return games


def matchup(games: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
    other = np.arange(len(games)) ^ 1
    if (
        len(games) % 2
        or games.home.isna().any()
        or not games.day.is_monotonic_increasing
        or games.duplicated(["team", "day"]).any()
        or not np.array_equal(games.home, np.arange(len(games)) % 2 == 0)
        or not np.array_equal(games.opp, games.team.to_numpy()[other])
        or not np.array_equal(games.game_id, games.game_id.to_numpy()[other])
        or not np.array_equal(games.day, games.day.to_numpy()[other])
    ):
        raise ValueError("invalid calendar")
    totals = games[
        ["n", "points", "late", "late_pts", "ability", "late_skill", "early_skill"]
    ].to_numpy(dtype=float)
    past = (
        pd.DataFrame(np.column_stack([totals, totals[other]]))
        .groupby([games.year.to_numpy(), games.team.to_numpy()])
        .rolling(25, closed="left", min_periods=4)
        .sum()
        .droplevel([0, 1])
        .sort_index()
        .to_numpy()
    )

    def rates(t: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        n, p, late, q, a, ls, es = t.T
        return np.column_stack([p / n, a / n]), np.column_stack(
            [late / n, q / late, (p - q) / (n - late), ls / late, es / (n - late)]
        )

    with np.errstate(divide="ignore", invalid="ignore"):
        base, off = rates(past[:, :7])
        other_base, allowed = rates(past[other, 7:])
        # First four columns omit timing. The last column pairs excess defensive delay
        # with the offense's estimated shooter-specific penalty for taking longer.
        cross = (allowed[:, 0] - 0.3) * (off[:, 3] - off[:, 4])
        x = np.column_stack([base, other_base, off, allowed, cross])
        n, p, late, q = totals[:, :4].T
        y = np.column_stack([late / n, q / late, (p - q) / (n - late), p / n])
    return x, y


def forecast(year: np.ndarray, x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Compare matched joint predictions with and without elapsed-time features."""
    out = np.full((len(x), 2, 4), np.nan)
    supported = np.isfinite(x).all(axis=1)
    for season in np.unique(year[year >= 2015]):
        train = (year < season) & supported & np.isfinite(y).all(axis=1)
        test = (year == season) & supported
        if not train.any():
            raise ValueError("no calibration games")
        mu = y[train, :3].mean(axis=0)
        z = (x - x[train].mean(axis=0)) / x[train].std(axis=0).clip(min=1e-6)
        for arm, k in enumerate((4, x.shape[1])):
            a = z[train, :k]
            slopes = np.linalg.solve(a.T @ a + 500 * np.eye(k), a.T @ (y[train, :3] - mu))
            pred = mu + z[test, :k] @ slopes
            frac = pred[:, 0].clip(0, 1)
            out[test, arm, 0] = frac
            out[test, arm, 1:3] = pred[:, 1:]
            out[test, arm, 3] = frac * pred[:, 1] + (1 - frac) * pred[:, 2]
    return out


def replay(build: Path, root: Path, parent: Path, end: int) -> pd.DataFrame:
    if hashlib.sha256(parent.read_bytes()).hexdigest() != PARENT:
        raise ValueError("expected corrected R8")
    frame = pd.read_csv(parent, dtype={"game_id": str}, parse_dates=["day"])
    frame = frame[frame.year <= end].copy()
    frame["anchor"] = frame.candidate
    games = history(build, root, end)
    x, y = matchup(games)
    p = forecast(games.year.to_numpy(), x, y)
    # A nominal 72 first shots per attack, half weight for overlap with R8.
    value = 36 * (p[:, 1, 3] - p[:, 0, 3])
    keys = ["game_id", "day", "year"]
    home = games.iloc[::2][keys].copy()
    home["delta"] = value[::2] - value[1::2]
    valid = np.isfinite(home.delta.to_numpy()).repeat(2) & np.isfinite(y).all(axis=1)
    print(
        "diagnostic matched team games",
        valid.sum(),
        "RMSE rows base and full; columns late share, late PPS, earlier PPS, all PPS",
        np.sqrt(np.mean((p[valid] - y[valid, None, :]) ** 2, axis=0)),
    )
    home = home[home.year >= 2015]
    out = frame.merge(home, on=keys, validate="1:1")
    if len(out) != len(frame) or len(out) != len(home):
        raise ValueError("ledger mismatch")
    print("supported games", out.delta.notna().sum())
    out["candidate"] += out.pop("delta").fillna(0)
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("build", "root", "parent", "output"):
        parser.add_argument(arg, type=Path)
    parser.add_argument("--end", choices=[2024, 2026], type=int, default=2026)
    args = parser.parse_args()
    replay(args.build, args.root, args.parent, args.end).to_csv(
        args.output, index=False, float_format="%.9f", mode="x"
    )
