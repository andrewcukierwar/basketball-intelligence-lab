"""#1029: estimate rest incentives in the four years without archived injury reports."""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd  # type: ignore[import-untyped]

from bil.data.game_context import conference

PARENT = "ebf54c26b836da5517c206af17f02975270080b6ab1e3166c2cdfe944d439efc"
FIRST = 1610612737


def stakes(finish: np.ndarray, peers: np.ndarray, team: int, opponent: int) -> np.ndarray:
    """Estimated eliminated / safely in with little seeding leverage. Random tie breaks."""
    own = finish[:, team]
    rivals = finish[:, peers]
    win = (rivals > own[:, None] + 1).sum(1) + 1
    loss = (rivals > own[:, None]).sum(1) + 1
    if opponent in peers:
        other = finish[:, opponent]
        loss += ((other + 1 > own) & (other < own)).astype(int)
    return np.array([(win > 8).mean() ** 4, (loss <= 8).mean() * (loss == win).mean()])


def simulate(
    home: int,
    away: int,
    wins: np.ndarray,
    left: np.ndarray,
    limit: int,
    peers: np.ndarray,
    rng: np.random.Generator,
) -> np.ndarray:
    """Forecast from current records, not the future calendar or realized tiebreakers."""
    if max(left[home], left[away]) > 28:
        return np.zeros(2)
    remaining = left.copy()
    remaining[[home, away]] -= 1
    probability = (wins + 14) / (limit - left + 28)
    finish = wins + rng.binomial(remaining, probability, size=(512, 30)) + rng.random((512, 30))

    def side(team: int, opponent: int) -> np.ndarray:
        return np.asarray(
            stakes(finish, peers[team], team, opponent) * min(1, (29 - left[team]) / 12)
        )

    return np.asarray(side(home, away) - side(away, home))


def features(games: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
    """One slate at a time. The simple strength baseline is for training only."""
    if not games.day.is_monotonic_increasing or games.game_id.duplicated().any():
        raise ValueError("expected chronological, unique games")
    strength = np.zeros(30)
    design = []
    residual = []
    for year, season in games.groupby("year", sort=False):
        limit = 66 if year == 2012 else 82
        wins = np.zeros(30, int)
        left = np.full(30, limit)
        rng = np.random.default_rng(year)
        strength *= 0.68
        groups = np.array([conference(t + FIRST, year - 1) for t in range(30)])
        peers = np.array(
            [
                np.flatnonzero((groups == group) & (np.arange(30) != t))
                for t, group in enumerate(groups)
            ]
        )
        for _, slate in season.groupby("day", sort=False):
            updates = []
            for row in slate.itertuples():
                h, a = row.home - FIRST, row.away - FIRST
                design.append(simulate(h, a, wins, left, limit, peers, rng))
                error = row.diff - (strength[h] - strength[a] + 3)
                residual.append(error)
                updates.append((h, a, row.diff, 0.052 * np.clip(error, -25, 25)))
            for h, a, margin, move in updates:
                left[[h, a]] -= 1
                wins[h if margin > 0 else a] += 1
                strength[h] += move
                strength[a] -= move
    return np.vstack(design), np.array(residual)


def adjustment(games: pd.DataFrame) -> pd.DataFrame:
    design, y = features(games)
    train = games.year.to_numpy() < 2015
    x = design[train]
    beta = np.linalg.solve(x.T @ x + 100 * np.eye(2), x.T @ y[train])
    print("Prior-year effects (out, low stakes):", beta)
    result = games.loc[~train, ["game_id", "day", "diff"]].copy()
    result["change"] = design[~train] @ beta
    return result


def replay(build: Path, parent: Path) -> pd.DataFrame:
    if hashlib.sha256(parent.read_bytes()).hexdigest() != PARENT:
        raise ValueError("expected locked round 5")
    frame = pd.read_csv(parent, dtype={"game_id": str}, parse_dates=["day"])
    with duckdb.connect() as db:
        games = db.execute(
            """WITH t AS (
            SELECT season_end AS year,game_date::DATE AS day,game_id,home,team_id,sum(pts) AS pts
            FROM read_parquet(?) WHERE season_end BETWEEN 2005 AND 2018 AND NOT is_playoffs GROUP BY ALL)
            SELECT h.year,h.day,lpad(h.game_id::varchar,10,'0') AS game_id,h.team_id AS home,
                   a.team_id AS away,h.pts-a.pts AS diff FROM t h JOIN t a USING(game_id)
            WHERE h.home AND NOT a.home ORDER BY day,game_id""",
            [str(build / "logs_2027.parquet")],
        ).df()
    if games.groupby("year").size().to_dict() != {
        s: {2012: 990, 2013: 1229}.get(s, 1230) for s in range(2005, 2019)
    }:
        raise ValueError("incomplete historical coverage")
    # Player point sums can omit team baskets. Use official margins where available.
    games = games.merge(
        frame[["game_id", "day", "margin"]], how="left", on=["game_id", "day"], validate="1:1"
    )
    if not games.margin.notna().equals(games.year >= 2015):
        raise ValueError("misaligned games")
    games["diff"] = games.margin.fillna(games["diff"])
    if (games["diff"] == 0).any():
        raise ValueError("tied historical game")
    out = frame.merge(adjustment(games), on=["game_id", "day"], how="left", validate="1:1")
    out["anchor"] = out.candidate
    out["candidate"] += out.change.fillna(0)
    return out[["game_id", "day", "year", "margin", "anchor", "candidate"]]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("build", "parent", "output"):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    replay(args.build, args.parent).to_csv(args.output, index=False, float_format="%.9f", mode="x")
