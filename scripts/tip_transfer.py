"""#1029: transport past forecast misses with projected players and teammate pairs."""

from __future__ import annotations

import argparse
import hashlib
from collections import defaultdict
from itertools import combinations, groupby
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pandas as pd  # type: ignore[import-untyped]
from tip_network import PARENT
from tip_rotation import warmups

Rotation = dict[int, float]
Key = tuple[int, ...]


def preseason(db: duckdb.DuckDBPyConnection, data: Path, end: int) -> pd.DataFrame:
    rows = warmups(db, data.parent / "raw", end)
    gap = data / "preseason-nba-stats-938-v2"
    # The supplement includes July restart games. Apply the calendar cutoff below.
    rows += db.execute(
        """select game_id,game_date::date,team_id,player_id,played_ms/60000.,season_end
        from read_parquet(?) b join read_parquet(?) g using(game_id)
        where season_end=2020 and played_ms>0 and team_id between 1610612737 and 1610612766
        qualify sum(played_ms) over(partition by game_id,team_id)>=235*60000""",
        [str(gap / "box.parquet"), str(gap / "game.parquet")],
    ).fetchall()
    return pd.DataFrame(rows, columns=["gid", "day", "team", "pid", "minutes", "year"])


def seeds(old: pd.DataFrame, warm: pd.DataFrame, opening: pd.Timestamp) -> dict[int, Rotation]:
    """Use the last club seen and discount incumbents missing throughout preseason."""
    if (old.day >= opening).any():
        raise ValueError("regular history crosses opener")
    pre = warm[pd.to_datetime(warm.day) < opening].copy()
    if pre.duplicated(["day", "pid"]).any() or old.duplicated(["day", "pid"]).any():
        raise ValueError("ambiguous player history")
    prior = (
        old.sort_values(["day", "pid"])
        .groupby("pid")
        .agg(team=("team", "last"), role=("minutes", "mean"))
    )
    seen = (
        pre.sort_values(["day", "pid"])
        .groupby("pid")
        .agg(club=("team", "last"), usage=("minutes", "mean"))
    )
    result: dict[int, Rotation] = defaultdict(dict)
    for p, r in prior.join(seen, how="outer").sort_index().iterrows():
        if pd.isna(r.club):
            result[int(r.team)][int(p)] = r.role * (0.25 if len(pre) else 1)
        else:
            role = 12 if pd.isna(r.role) else r.role
            result[int(r.club)][int(p)] = 0.6 * role + 0.4 * r.usage
    return {t: normalize(v) for t, v in result.items()}


def normalize(v: Rotation) -> Rotation:
    total = sum(v.values())
    if not total > 0:
        raise ValueError("empty rotation")
    return {p: 5 * m / total for p, m in sorted(v.items())}


def shares(v: Rotation, team: int, last: dict[int, int]) -> Rotation:
    return normalize({p: m for p, m in v.items() if last.get(p, team) == team and m > 0.01})


def design(home: Rotation, away: Rotation, pairs: bool) -> dict[Key, float]:
    """Signed individual exposure and a co-membership proxy, not actual shared minutes."""
    if home.keys() & away.keys():
        raise ValueError("player on both teams")
    x: dict[Key, float] = {}
    for v, sign in [(home, 1.0), (away, -1.0)]:
        for p, m in v.items():
            x[p,] = sign * m
        if pairs:
            for p, q in combinations(sorted(v), 2):
                x[p, q] = sign * v[p] * v[q]
    return x


def predict(
    games: pd.DataFrame, boxes: pd.DataFrame, warm: pd.DataFrame, *, pairs: bool = True
) -> tuple[np.ndarray, np.ndarray]:
    """Normalized online updates with time decay. Hold the entire day out at a time."""
    if not games.day.is_monotonic_increasing or games.day.isna().any():
        raise ValueError("invalid calendar")
    # Weights are in points per unit exposure, stored at their last update date.
    state: dict[Key, tuple[int, float]] = {}
    predictions = []
    losses = []
    for year, season in games.groupby("year", sort=False):
        pre = warm[warm.year == year]
        opening = season.day.min()
        if len(warm) and pre[pd.to_datetime(pre.day) < opening].team.nunique() != 30:
            raise ValueError("incomplete preseason")
        rotation = seeds(boxes[boxes.year == year - 1], pre, opening)
        history = boxes[boxes.year == year].sort_values(["day", "team", "pid"])
        logged: dict[tuple[Any, int, str], Rotation] = defaultdict(dict)
        for b in history.itertuples():
            logged[b.day, b.team, b.gid][b.pid] = b.minutes
        last: dict[int, int] = {}
        counts: dict[int, int] = defaultdict(int)
        for day, slate in groupby(season.itertuples(), key=lambda g: g.day):
            stamp = day.toordinal()
            pending: dict[Key, tuple[int, float]] = {}
            played: dict[int, str] = {}
            for game in slate:
                h, a = game.home, game.away
                if h == a or h in played or a in played:
                    raise ValueError("team plays twice")
                played[h] = played[a] = game.game_id
                for t in (h, a):
                    rotation[t] = shares(rotation[t], t, last)
                x = design(rotation[h], rotation[a], pairs)
                if pending.keys() & x.keys():
                    raise ValueError("player in multiple projections")
                prior = {}
                variance = 13.0**2
                for key, m in x.items():
                    prev, w = state.get(key, (stamp, 0.0))
                    prior[key] = w * 2 ** ((prev - stamp) / (180 if len(key) == 1 else 90))
                    variance += m * m * (0.65 if len(key) == 1 else 0.2)
                y = game.anchor + sum(prior[k] * m for k, m in x.items())
                predictions.append(y)
                error = (game.margin - y) / variance
                for k, m in x.items():
                    pending[k] = (stamp, prior[k] + error * m * (0.65 if len(k) == 1 else 0.2))
            state.update(pending)
            # Only now reveal participation. Retain diminishing mass on the opening prior.
            for t, gid in played.items():
                actual = logged[day, t, gid]
                if sum(actual.values()) < 230:
                    raise ValueError("missing regular minutes")
                v = normalize(actual)
                last.update(dict.fromkeys(v, t))
                old = rotation[t]
                ids = sorted(old.keys() | v.keys())
                losses.append((counts[t], 24 * sum(abs(old.get(p, 0) - v.get(p, 0)) for p in ids)))
                rotation[t] = {p: 0.65 * old.get(p, 0) + 0.35 * v.get(p, 0) for p in ids}
                counts[t] += 1
    return np.array(predictions), np.array(losses)


def replay(
    build: Path, data: Path, parent: Path, end: int, diagnostics: bool = False
) -> pd.DataFrame:
    if hashlib.sha256(parent.read_bytes()).hexdigest() != PARENT:
        raise ValueError("expected corrected R8")
    base = pd.read_csv(parent, dtype={"game_id": str}, parse_dates=["day"])
    frame = base[base.year <= end].copy()
    frame["anchor"] = frame.candidate
    with duckdb.connect(config={"threads": 2}) as db:
        schedule = db.execute(
            """select lpad(g::varchar,10,'0') game_id,d::date as day,s as year,
            max(t) filter(where hm) as home,max(t) filter(where not hm) as away
            from read_parquet(?) where not po and s between 2015 and ? group by all having count(*)=2""",
            [str(build) + "-replay/apex_v3_calendar_2027.parquet", end],
        ).df()
        boxes = db.execute(
            """select lpad(game_id::varchar,10,'0') as gid, game_date::date as day, season_end as year,
            team_id as team,player_id as pid,m as minutes from read_parquet(?) where not is_playoffs
            and m>0 and season_end between 2014 and ?""",
            [str(build / "logs_2027.parquet"), end],
        ).df()
        warm = preseason(db, data, end)
    games = frame.merge(schedule, on=["game_id", "day", "year"], how="left", validate="1:1")
    if (
        len(games) != len(schedule)
        or games[["home", "away"]].isna().any().any()
        or boxes.duplicated(["pid", "day"]).any()
    ):
        raise ValueError("invalid calendar or box coverage")
    frame["candidate"], loss = predict(games, boxes, warm)
    if diagnostics:
        cold, without = predict(games, boxes, warm.iloc[:0])
        single, _ = predict(games, boxes, warm, pairs=False)
        for label, y in [
            ("R8", frame.anchor),
            ("no preseason", cold),
            ("no pairs", single),
            ("full", frame.candidate),
        ]:
            print(label, "all games (not priced subset)", np.sqrt(np.mean((frame.margin - y) ** 2)))
        for n in range(5):
            print(
                "game",
                n + 1,
                "misplaced minutes (without, with)",
                without[without[:, 0] == n, 1].mean(),
                loss[loss[:, 0] == n, 1].mean(),
            )
    return frame


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("build", "data", "parent", "output"):
        parser.add_argument(arg, type=Path)
    parser.add_argument("--end", choices=[2024, 2026], type=int, default=2026)
    parser.add_argument("--diagnostics", action="store_true")
    args = parser.parse_args()
    replay(args.build, args.data, args.parent, args.end, args.diagnostics).to_csv(
        args.output, index=False, float_format="%.9f", mode="x"
    )
