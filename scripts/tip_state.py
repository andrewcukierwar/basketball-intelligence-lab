"""#1029 round two: possession, tracking and schedule observations for a team-state filter."""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd  # type: ignore[import-untyped]
from tip_margin_replay import calendar

from bil.models.tip_state import forecast

ORIGINAL = "7f2052d127e534be846b0e2bab3a2474e9ff9a1c04f88e37f4d40966a1baac22"


def possessions(path: Path) -> pd.DataFrame:
    """Downweight possessions in lopsided games, especially after the third period."""
    with np.load(path) as z:
        regular = z["reg"]
        ctx = z["ctx"][regular]
        y = z["Y"][regular, :2].astype(float)
        # The third, archived expected-shot target is deliberately excluded.
        game, idx = np.unique(z["gid"][regular], return_inverse=True)
        offense = z["ot"][regular]
    late = ctx[:, 4] + ctx[:, 5]
    excess = np.maximum(0, np.abs(ctx[:, 1]) - 20 + late * 10)
    w = 1 / (1 + (excess / 8) ** 2)

    def mean(mask: np.ndarray, values: np.ndarray) -> np.ndarray:
        return np.bincount(idx, weights=mask * w * values) / np.bincount(idx, weights=mask * w)

    home = ctx[:, 0] > 0
    first = np.flatnonzero(home)
    return pd.DataFrame(
        {
            "game_id": np.char.zfill(game.astype(str), 10),
            "panel_home": offense[first[np.unique(idx[first], return_index=True)[1]]],
            "live": mean(home, y[:, 0]) - mean(~home, y[:, 0]),
            "stable": mean(home, y[:, 1]) - mean(~home, y[:, 1]),
        }
    )


def observations(db: duckdb.DuckDBPyConnection, build: Path, data: Path, end: int) -> pd.DataFrame:
    games = calendar(db, build, end).drop(columns=["h2", "v1"])
    db.register("calendar", games)
    frame = db.execute(
        """
    WITH factors AS (
        SELECT game_id,team_id,coalesce(three_in_four,false)::int AS dense,
            coalesce(four_in_six,false)::int AS heavy,
            greatest(0,least(1,(coalesce(pregame_wins+pregame_losses,0)-50)/24.))
            *(abs(coalesce(games_back_cutoff,0))<=3)::int AS race
        FROM read_parquet(?) WHERE season BETWEEN 2012 AND ?
            AND (standings_through IS NULL OR standings_through<game_date)
    )
    SELECT c.*, a.heavy-h.heavy AS heavy, a.dense-h.dense AS dense,h.race-a.race AS race
    FROM calendar c JOIN factors h ON c.game_id=h.game_id AND c.home=h.team_id
    JOIN factors a ON c.game_id=a.game_id AND c.away=a.team_id ORDER BY day,c.game_id
    """,
        [str(data / "game-context-v4-coach-two-column-r3/game_context.parquet"), end - 1],
    ).df()
    if len(frame) != len(games) or frame.game_id.duplicated().any():
        raise ValueError("incomplete team context")
    panels = pd.concat([possessions(build / f"panels/{s}.npz") for s in range(2012, end)])
    frame = frame.merge(panels, how="left", on="game_id", validate="1:1")
    frame.loc[frame.panel_home != frame.home, ["live", "stable"]] = np.nan
    return frame


def tracking(
    db: duckdb.DuckDBPyConnection, data: Path, games: pd.DataFrame, end: int
) -> pd.DataFrame:
    """Historical box tracking (#672). Only windows ending yesterday become features."""
    db.register("schedule", games[["game_id", "home", "away", "day"]])
    return db.execute(
        """
    WITH team AS (
        SELECT game_id,game_date,team_id,
            sum(trk_seconds)/60. AS minutes_played,
            sum(trk_distance*trk_seconds)/60 AS strain,
            sum(trk_contested_field_goals_attempted) AS contested,
            sum(trk_uncontested_field_goals_attempted) AS open_shots
        FROM read_parquet(?) WHERE game_id LIKE '002%' AND game_id<? GROUP BY ALL
        HAVING sum(trk_seconds)>13500 AND sum(trk_distance)>10
    ), paired AS (
        SELECT a.*,a.open_shots/nullif(a.open_shots+a.contested,0)
             - b.open_shots/nullif(b.open_shots+b.contested,0) AS quality
        FROM team a JOIN team b USING(game_id,game_date) WHERE a.team_id<>b.team_id
    ), calendar_sides AS (
        SELECT game_id,day AS game_date, unnest([home,away]) AS team_id,unnest([1,-1]) AS side
        FROM schedule WHERE day>=date '2013-10-01'
    ), history AS (
        SELECT game_id, side, avg(quality) OVER recent AS spacing,
            sum((strain-465)/50) OVER acute AS exertion,
            sum(greatest(0,minutes_played-241)) OVER acute AS overtime
        FROM calendar_sides LEFT JOIN paired USING(game_date,game_id,team_id)
        WINDOW recent AS (PARTITION BY team_id ORDER BY game_date RANGE BETWEEN INTERVAL 60 DAY PRECEDING AND INTERVAL 1 DAY PRECEDING),
            acute AS (PARTITION BY team_id ORDER BY game_date RANGE BETWEEN INTERVAL 4 DAY PRECEDING AND INTERVAL 1 DAY PRECEDING)
    )
    SELECT game_id, sum(side*coalesce(exertion,0)) AS exertion,
        sum(side*coalesce(overtime,0)) AS overtime,
        if(count(spacing)=2,sum(side*spacing),0) AS spacing
    FROM history GROUP BY game_id
    """,
        [str(data / "boxscore-tracking-672/mirror-v3/player_game.parquet"), f"002{end - 2000:02d}"],
    ).df()


def inputs(build: Path, data: Path, ledger: Path, end: int) -> pd.DataFrame:
    if hashlib.sha256(ledger.read_bytes()).hexdigest() != ORIGINAL:
        raise ValueError("unexpected starting ledger")
    with duckdb.connect(config={"threads": 2}) as db:
        df = observations(db, build, data, end)
        history = tracking(db, data, df, end)
        df = df.merge(history, how="left", on="game_id", validate="1:1")
    original = pd.read_csv(ledger, dtype={"game_id": str}, parse_dates=["day"])
    df = df.merge(original[["day", "game_id", "margin", "candidate"]], how="left", validate="1:1")
    if df.candidate.notna().sum() != df.year.ge(2015).sum():
        raise ValueError("forecast coverage")
    return df


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("build", "data", "ledger", "output"):
        p.add_argument(name, type=Path)
    p.add_argument("--end", type=int, choices=(2024, 2026), default=2024)
    args = p.parse_args()
    games = forecast(inputs(args.build, args.data, args.ledger, args.end))
    cols = ["anchor", "physical", "candidate"]
    print(np.sqrt(games[cols].sub(games.margin, axis=0).pow(2).groupby(games.year).mean()))
    games.to_csv(args.output, index=False, mode="x", float_format="%.9f")


if __name__ == "__main__":
    main()
