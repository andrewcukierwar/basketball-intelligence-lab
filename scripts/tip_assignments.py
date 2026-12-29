"""Retrospective #1029 correction: who could defend the opponent's primary creators?"""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd  # type: ignore[import-untyped]

PARENT = "24444448c6a538703247f6cafd3e7b868f8158e8fab3747efd76d10d307bd0ce"
CLOCK_CONFLICTS = {"0022200503", "0022400703"}


def history(build: Path, data: Path, end: int) -> pd.DataFrame:
    """Prior records only; publication times are not available for historical assignments."""
    paths = [str(data / "matchups-v2-remediation" / f"{year}.parquet") for year in range(2017, end)]
    with duckdb.connect() as db:
        return db.execute(
            """WITH expected AS (
         SELECT game_id AS gid,team_id AS team,player_id,game_date::date AS dt,min_t30 AS minutes
         FROM read_parquet(?) WHERE season_end BETWEEN 2019 AND ? AND NOT is_playoffs AND min_t30>0
        ), counts AS (
         SELECT player_id,game_date AS dt,usage_pp AS seen,star_pp AS stars,center_pp AS centers,
          guard_pp AS guards,position_pp AS pos,two_fga,two_fgm,three_fga,tov AS take,fta AS foul,
          partial_possessions AS poss FROM read_parquet(?) WHERE status='observed' AND left(game_id,3)='002'
        ), box AS (
         SELECT player_id,game_date::date AS dt,m,fga+.44*fta+tov AS uses,ast,oreb,dreb,blk
         FROM read_parquet(?) WHERE season_end BETWEEN 2017 AND ? AND m>0 AND NOT is_playoffs
        ), stack AS (
         SELECT * FROM expected UNION ALL BY NAME SELECT * FROM counts UNION ALL BY NAME SELECT * FROM box
        )
        SELECT lpad(gid::varchar,10,'0') AS game_id,team,player_id,dt,minutes,
          sum(seen) OVER past AS seen,sum(stars) OVER past AS stars,sum(guards) OVER past AS guards,
          sum(centers) OVER past AS centers,sum(pos) OVER past AS pos,sum(two_fga) OVER past AS twos,
          sum(two_fgm) OVER past AS made,sum(three_fga) OVER past AS threes,sum(take) OVER past AS take,
          sum(foul) OVER past AS foul,sum(poss) OVER past AS poss,sum(m) OVER past AS played,
          sum(uses) OVER past AS uses,sum(ast) OVER past AS ast,sum(oreb) OVER past AS oreb,
          sum(dreb) OVER past AS dreb,sum(blk) OVER past AS blk FROM stack
         WINDOW past AS (PARTITION BY player_id ORDER BY dt RANGE BETWEEN INTERVAL 520 DAYS PRECEDING AND INTERVAL 3 DAYS PRECEDING)
         QUALIFY gid IS NOT NULL ORDER BY game_id,team,player_id""",
            [
                str(build / "minutes_v2_2027.parquet"),
                end,
                paths,
                str(build / "logs_2027.parquet"),
                end,
            ],
        ).df()


def profiles(raw: pd.DataFrame) -> dict[tuple[str, int], np.ndarray]:
    """Minutes share; offensive size and load; defensive role and six assignment traits."""
    if raw.duplicated(["game_id", "team", "player_id"]).any():
        raise ValueError("duplicate within a rotation")
    conflicts = raw.loc[raw.duplicated(["game_id", "player_id"]), "game_id"]
    x = raw.loc[~raw.game_id.isin(conflicts)].fillna(0).copy()
    x["mass"] = x.minutes / x.groupby(["game_id", "team"]).minutes.transform("sum")
    x["size_proxy"] = np.clip(
        ((x.oreb + 0.3 * x.dreb + 2 * x.blk + 30) / (x.played + 240) - 0.125) / 0.08, -1.2, 1.2
    )
    x["load"] = ((x.uses + 0.5 * x.ast + 120) / (x.played + 240) - 0.52) / 0.16
    x["role"] = ((x.centers - x.guards - 60) / (x.pos + 300) + 0.2) * 2
    x["hard"] = ((x.stars + 80) / (x.seen + 400) - 0.2) / 0.08
    x["eff2"] = ((x.made + 80) / (x.twos + 150) - 0.53) / 0.024
    x["takeaway"] = ((x["take"] + 24) / (x.poss + 800) - 0.03) / 0.007
    x["contact"] = ((x.foul + 40) / (x.poss + 800) - 0.05) / 0.01
    x["volume"] = ((x.twos + x.threes + 180) / (x.poss + 1000) - 0.18) / 0.02
    x["combined"] = x.eff2 + x.contact - x.takeaway + x.volume + x.hard
    cols = "mass size_proxy load role hard eff2 takeaway contact volume combined".split()
    return {(g, t): row[cols].to_numpy(float) for (g, t), row in x.groupby(["game_id", "team"])}


def interaction(offense: np.ndarray, defense: np.ndarray) -> np.ndarray:
    """Contrast size/load matching with random assignment under the same minutes budgets."""
    wt, big, load = offense[:, :3].T[:, :, None]
    opp, role, hard = defense[:, [0, 3, 4]].T[:, None, :]
    random = wt * opp
    matched = np.exp(-0.65 * (big - role) ** 2 + 0.32 * np.clip(load * hard, -4, 4)) * random
    for _ in range(10):
        matched *= wt / matched.sum(1, keepdims=True)
        matched *= opp / matched.sum(0, keepdims=True)
    return np.asarray((load * (matched - random)).sum(0) @ defense[:, 4:])


def corrections(frame: pd.DataFrame, x: np.ndarray) -> np.ndarray:
    change = np.zeros(len(frame))
    years = frame.year.to_numpy()
    residual = (frame.margin - frame.candidate).to_numpy()
    for year in range(2020, int(years.max()) + 1):
        tr = (years >= 2019) & (years < year)
        test = years == year
        scaled = x / x[tr].std(0).clip(min=1e-8)
        prior = scaled[tr]
        beta = np.linalg.solve(prior.T @ prior + 15000 * np.eye(x.shape[1]), prior.T @ residual[tr])
        change[test] = scaled[test] @ beta
    if not np.isfinite(change).all():
        raise ValueError("invalid corrections")
    return change


def replay(build: Path, data: Path, parent: Path, end: int) -> pd.DataFrame:
    if hashlib.sha256(parent.read_bytes()).hexdigest() != PARENT:
        raise ValueError("expected locked round 6")
    frame = (
        pd.read_csv(parent, dtype={"game_id": str}, parse_dates=["day"]).query("year<=@end").copy()
    )
    raw = history(build, data, end)
    pools = profiles(raw)
    ambiguous = set(raw.loc[raw.duplicated(["game_id", "player_id"]), "game_id"])
    print("Ambiguous rosters:", len(ambiguous))
    with duckdb.connect() as db:
        schedule = db.execute(
            """SELECT lpad(g::varchar,10,'0') AS game_id, d::date AS day,
        max(t) FILTER(WHERE hm) AS home,max(t) FILTER(WHERE NOT hm) AS away
        FROM read_parquet(?) WHERE NOT po AND s BETWEEN 2019 AND ? GROUP BY ALL""",
            [str(build) + "-replay/apex_v3_calendar_2027.parquet", end],
        ).df()
    if len(raw.merge(schedule, on="game_id", validate="m:1").query("day==dt")) != len(raw):
        raise ValueError("rotation date mismatch")
    frame = frame.merge(schedule, on=["game_id", "day"], how="left", validate="1:1")
    x = np.zeros((len(frame), 6))
    for row in frame.itertuples():
        if row.year < 2019 or row.game_id in CLOCK_CONFLICTS or row.game_id in ambiguous:
            continue
        home = pools[row.game_id, row.home]
        away = pools[row.game_id, row.away]
        x[row.Index] = interaction(home, away) - interaction(away, home)
    frame["anchor"] = frame.candidate
    frame["candidate"] += corrections(frame, x)
    return frame[["game_id", "day", "year", "margin", "anchor", "candidate"]]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("build", "data", "parent", "output"):
        parser.add_argument(arg, type=Path)
    parser.add_argument("--end", type=int, choices=[2024, 2026], default=2024)
    args = parser.parse_args()
    replay(args.build, args.data, args.parent, args.end).to_csv(
        args.output, index=False, float_format="%.9f", mode="x"
    )
