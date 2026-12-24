"""How far apart offense and defense ratings are, each against what teams did (#921).

``python -m bil.evaluation.side_scales --run RUN --shared shared.pkl --out FILE`` reads a night's
daily ratings for 2018-19 to 2025-26. Every rating is from before the game it is compared with. Two
measurements:

- **teams:** a season's offense and defense, adjusted for opponents and home court, against the
  minute-weighted sum of its players' ratings. The slope through zero is the scale.
- **possessions:** points against the ten players' ratings, both sides at once, with standard errors
  that keep each game together.

``compare`` then scores scales learned only on earlier seasons. No 2026-27 result is read.
**Original** method, **Experimental** result.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
from numpy.typing import NDArray

from bil.models import bil_xrapm_pure as pure
from bil.site import impact_bench as bench

Floats = NDArray[np.float64]
Pair = tuple[float, float]
#: ordinal day -> player ids in order, and their offense and defense
Days = Mapping[int, tuple[Any, Floats, Floats]]
SEASONS = range(2018, 2026)
UNRATED = 0.15  # an unrated player sits at this quantile of the day's ratings, as in the forecasts
APPEARANCES = Path("processed/appearance-670/v2/appearances.parquet")


@dataclass(frozen=True)
class Teams:
    """One season of 30 teams, each column centered: ratings summed over five players, and results."""

    offense: Floats
    defense: Floats
    scored: Floats
    stopped: Floats


@dataclass(frozen=True)
class Possessions:
    points: Floats  # per 100
    weight: Floats
    offense: Floats  # the five with the ball
    defense: Floats  # the five without it
    game: NDArray[np.int64]


def slope(x: Floats, y: Floats) -> float:
    return float(x @ y / (x @ x))


def centered(x: Floats) -> Floats:
    return np.asarray(x - x.mean(), dtype=np.float64)


def adjusted(
    team: Any, opponent: Any, home: Any, points: Floats, weight: Floats
) -> tuple[Floats, Floats]:
    """Each team's scoring and stopping per 100, given its opponents and home court.

    One row per team and game. More is better on both sides.
    """
    n, count = points.size, int(team.max()) + 1
    every, design = np.arange(n), np.zeros((n, 2 * count + 2))
    design[every, team], design[every, count + opponent] = 1.0, -1.0
    design[:, -2], design[:, -1] = np.where(home, 0.5, -0.5), 1.0
    root = np.sqrt(weight)
    found = np.linalg.lstsq(design * root[:, None], points * root, rcond=None)[0]
    return centered(found[:count]), centered(found[count : 2 * count])


def ratings(run: Path) -> Days:
    with duckdb.connect() as db:
        r = db.execute(
            "SELECT date_diff('day', DATE '1970-01-01', before_games_on) + 719163 AS day, player_id, "
            "offense, defense FROM read_parquet(?) ORDER BY day, player_id",
            [str(run / "ratings.parquet")],
        ).fetchnumpy()
    days, starts = np.unique(r["day"], return_index=True)
    return {
        int(d): (r["player_id"][at], r["offense"][at], r["defense"][at])
        for d, at in zip(days, np.split(np.arange(r["day"].size), starts[1:]), strict=True)
    }


def look_up(held: tuple[Any, Floats, Floats], side: int, players: Any) -> Floats:
    ids, value = held[0], held[1 + side]
    at = np.searchsorted(ids, players).clip(0, ids.size - 1)
    return np.where(ids[at] == players, value[at], np.quantile(value, UNRATED))


def team_season(data: Path, season: int, days: Days) -> Teams:
    path = data / pure.log_path(season)[0]
    with duckdb.connect() as db:
        g = db.execute(
            "SELECT CAST(game_id AS BIGINT) AS game, CAST(team_id AS BIGINT) AS team, "
            "any_value(home) AS home, sum(pts)::DOUBLE AS points, "
            "sum(CASE WHEN poss >= 1 THEN poss ELSE min * 2.05 END) / 5 AS possessions "
            "FROM read_parquet(?) WHERE CAST(game_id AS VARCHAR) LIKE '002%' AND min > 0 "
            "GROUP BY 1, 2 ORDER BY 1, 2", [str(path)],
        ).fetchnumpy()  # fmt: skip
        p = db.execute(
            "SELECT CAST(player_id AS BIGINT) AS player, CAST(team_id AS BIGINT) AS team, min, "
            "date_diff('day', DATE '1970-01-01', CAST(game_date AS DATE)) + 719163 AS day "
            "FROM read_parquet(?) WHERE CAST(game_id AS VARCHAR) LIKE '002%' AND min > 0",
            [str(path)],
        ).fetchnumpy()
    if (g["game"][::2] != g["game"][1::2]).any():
        raise ValueError(f"{path.name} has a game without two teams")
    ids, team = np.unique(g["team"], return_inverse=True)
    both = g["possessions"].reshape(-1, 2).mean(1).repeat(2)
    scored, stopped = adjusted(
        team, team.reshape(-1, 2)[:, ::-1].ravel(), g["home"], 100 * g["points"] / both, both
    )
    rated = np.isin(p["day"], list(days))  # December 14, 2024 has no ratings
    p = {k: v[rated] for k, v in p.items()}
    of, minutes, sums = np.searchsorted(ids, p["team"]), p["min"].astype(np.float64), []
    for side in (0, 1):
        value = np.empty(minutes.size)
        for d in np.unique(p["day"]).tolist():
            at = np.flatnonzero(p["day"] == d)
            value[at] = look_up(days[d], side, p["player"][at])
        sums.append(centered(5 * np.bincount(of, value * minutes) / np.bincount(of, minutes)))
    return Teams(sums[0], sums[1], scored, stopped)


def possession_season(data: Path, run: Path, season: int, days: Days) -> Possessions:
    z = np.load(run / f"season/panel-cache-v2/{season}-{(season + 1) % 100:02d}.npz")
    with duckdb.connect() as db:
        dates = dict(db.execute(
            "SELECT DISTINCT CAST(game_id AS BIGINT), "
            "date_diff('day', DATE '1970-01-01', CAST(game_date AS DATE)) + 719163 "
            "FROM read_parquet(?)", [str(data / pure.log_path(season)[0])],
        ).fetchall())  # fmt: skip
    at = z["seg_possession"]
    day = np.array([dates.get(int(g), 0) for g in z["game_id"]])[at]
    keep = z["regular"][at] & np.isin(day, list(days))
    sums = [np.zeros(at.size), np.zeros(at.size)]
    for d in np.unique(day[keep]).tolist():
        here = np.flatnonzero(day == d)
        for side, five in enumerate((z["seg_offense"], z["seg_defense"])):
            sums[side][here] = look_up(days[d], side, five[here]).sum(1)
    return Possessions(z["y_pp100"][at][keep], z["seg_share"][keep], sums[0][keep], sums[1][keep],
                       np.unique(z["game_code"][at][keep], return_inverse=True)[1])  # fmt: skip


def team_scales(seasons: Sequence[Teams]) -> Pair:
    o, d, scored, stopped = (np.concatenate([getattr(s, k) for s in seasons])
                             for k in ("offense", "defense", "scored", "stopped"))  # fmt: skip
    return slope(o, scored), slope(d, stopped)


def one_scale(seasons: Sequence[Teams]) -> Pair:
    """The single scale of ADR-0118: net ratings against net results."""
    both = slope(np.concatenate([s.offense + s.defense for s in seasons]),
                 np.concatenate([s.scored + s.stopped for s in seasons]))  # fmt: skip
    return both, both


def possession_scales(seasons: Sequence[Possessions]) -> tuple[Pair, Pair]:
    """Both slopes with a level for each season, and their standard errors by game."""
    parts = []
    for s in seasons:
        columns = np.column_stack([s.offense, -s.defense, s.points])
        parts.append((columns - np.average(columns, axis=0, weights=s.weight), s))
    gram = sum((c * s.weight[:, None]).T @ c for c, s in parts)
    assert isinstance(gram, np.ndarray)
    inverse = np.linalg.inv(gram[:2, :2])
    found = inverse @ gram[:2, 2]
    middle = np.zeros((2, 2))
    for c, s in parts:
        left = (c[:, 2] - c[:, :2] @ found) * s.weight
        score = np.column_stack([np.bincount(s.game, left * c[:, k]) for k in (0, 1)])
        middle += score.T @ score
    error = np.sqrt(np.diag(inverse @ middle @ inverse))
    return (float(found[0]), float(found[1])), (float(error[0]), float(error[1]))


def bootstrap(seasons: Sequence[Teams], draws: int = 2000, seed: int = 921) -> dict[str, Any]:
    """95% ranges over whole seasons, and how often offense needed the larger scale."""
    rng = np.random.default_rng(seed)
    made = np.array([
        team_scales([seasons[i] for i in rng.integers(0, len(seasons), len(seasons))])
        for _ in range(draws)
    ])  # fmt: skip
    low, high = np.quantile(made, [0.025, 0.975], axis=0).round(3).tolist()
    return {"offense": [low[0], high[0]], "defense": [low[1], high[1]],
            "offense_larger": round(float((made[:, 0] > made[:, 1]).mean()), 3)}  # fmt: skip


def rmse(x: Floats) -> float:
    return float(np.sqrt(np.mean(x**2)))


def compare(
    teams: Mapping[int, Teams], held: Mapping[int, Possessions], shared: Path, data: Path, days: Days
) -> dict[str, Any]:  # fmt: skip
    """Errors of each choice in each season, with scales from the seasons before it."""
    from bil.evaluation import jalen_v2_run as past
    from bil.evaluation.m12_live_season import load

    seen = past.played(data / APPEARANCES)
    pool = [g for g in load(shared).pool if g.season in teams]
    sides = [{d: (r[0], r[1 + k]) for d, r in days.items()} for k in (0, 1)]
    out: dict[str, Any] = {}
    for season in sorted(teams)[1:]:
        before = [y for y in teams if y < season]
        s = past.bench_season([g for g in pool if g.season == season], seen)
        offense, defense = (past.rating_values(s, side) for side in sides)
        now = teams[season]
        for name, (o, d) in {
            "raw": (1.0, 1.0),
            "one scale": one_scale([teams[y] for y in before]),
            "teams": team_scales([teams[y] for y in before]),
            "possessions": possession_scales([held[y] for y in before])[0],
        }.items():
            value = o * offense + d * defense
            rated, target = past.team_values(s, value)
            fit = np.corrcoef(bench.game_gap(s, value), s.margin)[0, 1]
            out.setdefault(name, {})[str(season)] = {
                "scales": [round(o, 3), round(d, 3)],
                "offense_rmse": round(rmse(o * now.offense - now.scored), 4),
                "defense_rmse": round(rmse(d * now.defense - now.stopped), 4),
                "net_rmse": round(rmse(rated - target), 4), "game_r2": round(float(fit**2), 4),
            }  # fmt: skip
    for rows in out.values():
        rows["mean"] = {k: round(float(np.mean([r[k] for r in rows.values()])), 4)
                        for k in ("offense_rmse", "defense_rmse", "net_rmse", "game_r2")}  # fmt: skip
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--run", type=Path, required=True, help="a finished nightly run")
    parser.add_argument("--shared", type=Path, required=True, help="the pool of past games")
    parser.add_argument("--out", type=Path, required=True)
    a = parser.parse_args()
    days = ratings(a.run)
    teams = {y: team_season(a.data, y, days) for y in SEASONS}
    held = {y: possession_season(a.data, a.run, y, days) for y in SEASONS}
    every, error = possession_scales(list(held.values()))
    page: dict[str, Any] = {
        "seasons": [SEASONS[0], SEASONS[-1]],
        "teams": {"scales": [round(v, 3) for v in team_scales(list(teams.values()))],
                  "one_scale": round(one_scale(list(teams.values()))[0], 3),
                  "range": bootstrap(list(teams.values()))},
        "possessions": {"scales": [round(v, 3) for v in every], "error": [round(v, 3) for v in error],
                        "by_season": {str(y): [round(v, 3) for v in possession_scales([s])[0]]
                                      for y, s in held.items()}},
        "past_only": compare(teams, held, a.shared, a.data, days),
    }  # fmt: skip
    a.out.write_text(json.dumps(page, indent=1) + "\n")
    print(json.dumps({k: page[k] for k in ("teams", "possessions")}, indent=1))
    for name, rows in page["past_only"].items():
        print(name.ljust(12), rows["mean"])


if __name__ == "__main__":
    main()
