"""#1029: does a coach's response to opponent styles travel between clubs?"""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd  # type: ignore[import-untyped]
from tip_network import PARENT


def history(build: Path, data: Path, parent: Path, end: int) -> pd.DataFrame:
    if hashlib.sha256(parent.read_bytes()).hexdigest() != PARENT:
        raise ValueError("expected schedule-corrected round eight")
    frame = pd.read_csv(parent, dtype={"game_id": str}, parse_dates=["day"])
    frame = frame[frame.year <= end].copy()
    frame["anchor"] = frame.candidate
    with duckdb.connect() as db:
        sides = db.execute(
            """with b as (
          select game_id::bigint gid,team_id team,game_date::date as day,season_end as year,
            sum(pts) pts,sum(fga) shots,sum(fg3a) arc,sum(fta) ft,sum(tov) lost,
            sum(oreb) offboard,sum(dreb) defboard,round(sum(m),3) as minutes
          from read_parquet(?) where season_end between 2005 and ? and not is_playoffs group by all
        ), c as (
          select game_id,game_id::bigint gid,team_id team,game_date::date as day,season+1 as year,
            designated_home as home, neutral_site as neutral,game_night_coach_id as coach
          from read_parquet(?) where game_id like '002%' and season between 2004 and ?
        ) select c.*, b.* exclude(gid,team,day,year) from c left join b using(gid,team,day,year)
          order by day,game_id,home desc""",
            [
                str(build / "logs_2027.parquet"),
                end,
                str(data / "game-context-v4-coach-two-column-r3/game_context.parquet"),
                end - 1,
            ],
        ).df()
    if (
        sides.duplicated(["day", "team"]).any()
        or sides.duplicated(["game_id", "home"]).any()
        or sides.drop(columns="coach").isna().any().any()
        or (sides.minutes < 230).any()
        or not np.array_equal(sides.home.to_numpy(), np.arange(len(sides)) % 2 == 0)
    ):
        raise ValueError("incomplete schedule or boxes")
    home = sides.iloc[::2].reset_index(drop=True)
    away = sides.iloc[1::2].reset_index(drop=True)
    keys = ["game_id", "day", "year", "neutral"]
    if not home[keys].equals(away[keys]) or (home.year < 2015).sum() != 12059:
        raise ValueError("unpaired schedule")
    games = home[keys].copy()
    games["margin"] = home.pts - away.pts
    for name, team in [("h", home), ("a", away)]:
        for col in (
            "team",
            "coach",
            "shots",
            "arc",
            "ft",
            "lost",
            "offboard",
            "defboard",
            "minutes",
        ):
            games[name + "_" + col] = team[col]
    # Only the historical warmup uses point sums. Keep the parent's exact labels thereafter.
    games = games.merge(
        frame[["game_id", "year", "day", "margin", "anchor"]].rename(columns={"margin": "label"}),
        on=["game_id", "year", "day"],
        how="left",
        validate="1:1",
    )
    if games.anchor.count() != len(frame) or not games.anchor.notna().equals(games.year >= 2015):
        raise ValueError("incomplete parent alignment")
    games["margin"] = games.label.fillna(games.margin)
    return games


def styles(g: pd.DataFrame) -> np.ndarray:
    """Postgame observations, inserted only after scoring that date."""

    def pair(col: str) -> np.ndarray:
        return np.asarray(g[["h_" + col, "a_" + col]], dtype=float)

    shots, ft, lost, reb = (pair(k) for k in ("shots", "ft", "lost", "offboard"))
    poss = shots + 0.44 * ft + lost - reb
    pace = (240 * poss / pair("minutes")).mean(axis=1, keepdims=True)
    obs = np.stack(
        [
            pair("arc") / shots,
            ft / shots,
            lost / poss,
            reb / (reb + pair("defboard")[:, ::-1]),
            np.broadcast_to(pace, shots.shape),
        ],
        axis=2,
    )
    if not np.isfinite(obs).all():
        raise ValueError("invalid rate")
    return obs


def response(m: np.ndarray, x: np.ndarray) -> float:
    """Regularized linear similarity to past opponents, removing mean error and style."""
    n = m[0]
    if n < 1.01:
        return 0.0
    mean = m[2:7] / n
    return float((x - mean) @ (m[7:] - mean * m[1]) / (n + 100))


def design(g: pd.DataFrame, obs: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    if not g.day.is_monotonic_increasing or g.day.isna().any() or obs.shape != (len(g), 2, 5):
        raise ValueError("chronological paired games required")
    teams = g[["h_team", "a_team"]].to_numpy()
    coaches = g[["h_coach", "a_coach"]].to_numpy()
    # A coach is projected from that club's previous game within this season.
    last: dict[int, str] = {}
    club: dict[int, np.ndarray] = {}
    career: dict[str, np.ndarray] = {}
    stint: dict[tuple[str, int], np.ndarray] = {}
    blank = np.zeros(12)
    rates: dict[int, np.ndarray] = {}
    ratings: dict[int, float] = {}
    played: dict[int, int] = {}
    league = np.array([0.2, 0.3, 0.15, 0.28, 91.0])
    scale = np.array([0.06, 0.06, 0.025, 0.05, 4.0])
    y = g.margin.to_numpy(dtype=float)
    anchor = g.anchor.to_numpy(dtype=float, copy=True)
    neutral = g.neutral.to_numpy()
    features = np.zeros((len(g), 3))
    previous = g.day.iloc[0]
    year = 0
    for day, rows in g.groupby("day", sort=False).indices.items():
        if np.unique(teams[rows]).size != 2 * len(rows):
            raise ValueError("team twice on one day")
        if year != g.year.iloc[rows[0]]:
            year = g.year.iloc[rows[0]]
            last.clear()
            for t in rates:
                rates[t] = (rates[t] + league) * 0.5
                ratings[t] *= 0.6
        decay = 2.0 ** (-(day - previous).days / 730.0)
        previous = day
        for store in (club, career, stint):
            for m in store.values():
                m *= decay
        ordinal = day.toordinal()
        scouting = {
            t: np.clip((rates.get(t, league) - league) / scale, -2, 2) for t in teams[rows].ravel()
        }
        for r in rows:
            h, a = teams[r]
            if year < 2015:
                anchor[r] = (
                    ratings.get(h, 0)
                    - ratings.get(a, 0)
                    + 3 * (not neutral[r])
                    + 1.5 * ((played.get(a) == ordinal - 1) - (played.get(h) == ordinal - 1))
                )
            for t, opp, sign in [(h, a, 1), (a, h, -1)]:
                x = scouting[opp]
                base = response(club.get(t, blank), x)
                features[r, 0] += sign * base
                if t not in last:
                    continue
                c = last[t]
                own = stint[c, t]
                other = career[c] - own
                features[r, 1] += sign * (response(own, x) - base)
                features[r, 2] += sign * response(other, x)
        # Update the whole batch after every prediction. Never use today's coach for projection.
        for r in rows:
            error = float(np.clip(y[r] - anchor[r], -30, 30))
            for side, t in enumerate(teams[r]):
                x = scouting[teams[r, 1 - side]]
                e = error if not side else -error
                rates[t] = 0.93 * rates.get(t, league) + 0.07 * obs[r, side]
                ratings[t] = ratings.get(t, 0) + 0.05 * e
                played[t] = ordinal
                moment = np.r_[1.0, e, x, x * e]
                club.setdefault(t, blank.copy())[:] += moment
                c = coaches[r, side]
                if pd.isna(c):
                    last.pop(t, None)
                    continue
                last[t] = c
                career.setdefault(c, blank.copy())[:] += moment
                stint.setdefault((c, t), blank.copy())[:] += moment
        league += 0.003 * len(rows) * (obs[rows].mean(axis=(0, 1)) - league)
    return features, anchor


def forecast(year: np.ndarray, x: np.ndarray, error: np.ndarray) -> np.ndarray:
    delta = np.zeros(len(year))
    for s in np.unique(year[year >= 2015]):
        train = (year >= 2006) & (year < s)
        z = x[train]
        weight = np.exp2((year[train] - s) / 6.0)
        coef = np.linalg.solve(
            z.T @ (weight[:, None] * z) + 4000 * np.eye(x.shape[1]), z.T @ (weight * error[train])
        )
        delta[year == s] = x[year == s] @ coef
    return delta


def replay(build: Path, data: Path, parent: Path, end: int) -> pd.DataFrame:
    g = history(build, data, parent, end)
    x, anchor = design(g, styles(g))
    y = g.margin.to_numpy() - anchor
    year = g.year.to_numpy()
    test = year >= 2015
    out = g.loc[test, ["game_id", "day", "year", "margin", "anchor"]].copy()
    for k in range(1, 4):
        change = forecast(year, x[:, :k], y)
        print(
            k,
            "nonzero feature",
            np.count_nonzero(x[test, k - 1]),
            "all-game RMSE",
            np.sqrt(np.mean((y[test] - change[test]) ** 2)),
            "RMS change",
            np.sqrt(np.mean(change[test] ** 2)),
        )
        out["candidate"] = anchor[test] + change[test]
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
