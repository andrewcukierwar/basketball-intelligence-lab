"""#1029: recent defensive finishing above prior-season shooter/location expectations."""

from __future__ import annotations

import argparse
import hashlib
import io
import tarfile
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd  # type: ignore[import-untyped]

from bil.evaluation import sub13_shotquality as charts

PARENT = "24444448c6a538703247f6cafd3e7b868f8158e8fab3747efd76d10d307bd0ce"
FEATURES = ["rim_over", "mid_over", "three_over", "quality", "ability"]


def chart(path: Path) -> pd.DataFrame:
    cols = "GAME_ID TEAM_ID GAME_DATE SHOT_ZONE_BASIC ACTION_TYPE SHOT_MADE_FLAG PLAYER_ID SHOT_TYPE SHOT_DISTANCE PERIOD MINUTES_REMAINING SECONDS_REMAINING".split()
    with tarfile.open(path, "r|xz") as archive:
        frames = []
        for item in archive:
            if not item.name.endswith(".csv"):
                continue
            handle = archive.extractfile(item)
            if handle is None:
                raise ValueError("missing chart")
            frames.append(pd.read_csv(io.BytesIO(handle.read()), usecols=cols))
    if len(frames) != 1:
        raise ValueError("expected one shot chart")
    d = frames[0].rename(columns=str.lower)
    return d[(d.game_id // 10000000 == 2) & (d.period <= 4)].copy()


def summarize(d: pd.DataFrame, pool: dict[tuple[str, ...], pd.DataFrame]) -> pd.DataFrame:
    """One complete season. Only the unshifted *labels* incorporate its makes."""

    def rates(keys: list[str], prior: float | np.ndarray, n: int) -> np.ndarray:
        table = d.groupby(keys).shot_made_flag.agg(["sum", "size"])
        old = pool.get(tuple(keys), table * 0)
        aligned = old.reindex(pd.MultiIndex.from_frame(d[keys]), fill_value=0)
        pool[tuple(keys)] = (0.75 * old).add(table, fill_value=0)
        return np.asarray(
            (aligned["sum"].to_numpy() + n * prior) / (aligned["size"].to_numpy() + n)
        )

    d = d.copy()
    d["val"] = d.shot_type.str[0].astype(int)
    d["dist"] = d.shot_distance.clip(0, 33) // 3
    d["act"] = d.action_type.map({k: charts.simplify_action(k) for k in d.action_type.unique()})
    d["corner"] = d.shot_zone_basic.str.contains("Corner")
    d["rush"] = (d.minutes_remaining == 0) & (d.seconds_remaining < 4)
    rim = d.shot_zone_basic == "Restricted Area"
    three = d.val == 3
    d["zone"] = rim * 1 + three * 2
    base = rates(["val", "dist"], 0.43, 50)
    d["quality"] = d.val * rates(["val", "dist", "act", "corner", "rush"], base, 35)
    prior = np.where(rim, 0.63, np.where(three, 0.355, 0.405))
    d["ability"] = d.val * (
        rates(["player_id", "zone"], prior, 130) - rates(["zone", "val"], prior, 50)
    )
    delta = d.val * d.shot_made_flag - d.quality - d.ability
    d["rim_over"] = rim * delta
    d["mid_over"] = ~(rim | three) * delta
    d["three_over"] = three * delta
    d["day"] = pd.to_datetime(d.game_date, format="%Y%m%d")
    grouped = d.groupby(["game_id", "team_id", "day"])
    return grouped[FEATURES].sum().div(grouped.size(), axis=0).mul(100).reset_index()


def history(calendar: pd.DataFrame, shots: pd.DataFrame) -> pd.DataFrame:
    """Attach each offense's shooting to its opponent, then shift one team game."""
    pairs = (
        calendar.merge(shots, on=["game_id", "day", "team_id"], how="left", validate="1:1")
        .sort_values(["day", "game_id", "home"], ascending=[True, True, False])
        .reset_index(drop=True)
    )
    h, a = pairs.iloc[::2], pairs.iloc[1::2]
    if (
        pairs.duplicated(["day", "team_id"]).any()
        or pairs[FEATURES].isna().any().any()
        or pairs.home.isna().any()
        or not h.home.all()
        or a.home.any()
        or not np.array_equal(h.game_id, a.game_id)
    ):
        raise ValueError("incomplete or ambiguous shot history")
    defense = pairs[FEATURES].iloc[np.arange(len(pairs)) ^ 1].reset_index(drop=True)
    states = (
        defense.groupby(pairs.team_id)
        .transform(lambda v: v.shift().ewm(halflife=5).mean())
        .fillna(0)
    )
    values = states.iloc[::2].to_numpy() - states.iloc[1::2].to_numpy()
    return pd.DataFrame(values, index=h.game_id, columns=FEATURES)


def correction(games: pd.DataFrame, x: pd.DataFrame) -> np.ndarray:
    out = np.zeros(len(games))
    target = games.margin - games.candidate
    for year in sorted(games.year.unique())[1:]:
        train = games.year < year
        test = games.year == year
        scale = x.loc[train].std().clip(0.01)
        z = (x.loc[train] / scale).to_numpy()
        beta = np.linalg.solve(z.T @ z + 7500 * np.eye(z.shape[1]), z.T @ target[train].to_numpy())
        out[test] = (x.loc[test] / scale).to_numpy() @ beta
    return out


def replay(data: Path, build: Path, parent: Path, end: int) -> pd.DataFrame:
    if hashlib.sha256(parent.read_bytes()).hexdigest() != PARENT:
        raise ValueError("expected locked round six")
    frame = pd.read_csv(parent, parse_dates=["day"])
    frame = frame[frame.year <= end].set_index("game_id")
    with duckdb.connect() as db:
        calendar = db.execute(
            """SELECT DISTINCT game_id,team_id,game_date::DATE AS day,home
        FROM read_parquet(?) WHERE NOT is_playoffs AND season_end = 2012
        UNION ALL
        SELECT g, t, d::DATE, hm FROM read_parquet(?) WHERE NOT po AND s BETWEEN 2013 AND ?""",
            # The replay calendar gives designated sides even for neutral-site games.
            [
                str(build / "logs_2027.parquet"),
                str(build) + "-replay/apex_v3_calendar_2027.parquet",
                end,
            ],
        ).df()
    pool: dict[tuple[str, ...], pd.DataFrame] = {}
    shots = []
    for year in range(2011, end):
        path = data / charts.SHOTDETAIL_PATHS[year]
        charts._verify_sha256(path, charts.SHOTDETAIL_SHA256[year], "shot detail")
        shots.append(summarize(chart(path), pool))
    x = history(calendar, pd.concat(shots)).loc[frame.index]
    frame["anchor"] = frame.candidate
    frame["candidate"] += correction(frame, x)
    out = frame.reset_index()
    out["game_id"] = out.game_id.astype(str).str.zfill(10)
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("data", "build", "parent", "output"):
        parser.add_argument(arg, type=Path)
    parser.add_argument("--end", choices=[2024, 2026], type=int, default=2026)
    args = parser.parse_args()
    replay(args.data, args.build, args.parent, args.end).to_csv(
        args.output, index=False, float_format="%.9f", mode="x"
    )
