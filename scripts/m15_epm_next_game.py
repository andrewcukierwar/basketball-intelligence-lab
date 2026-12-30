"""Which game do EPM's exported skills and ratings belong to? (#1047)

Diagnosis only (ADR-0148): how much of the change in a player's exported numbers from file to file
follows the opponent and venue of his team's next game, the one after it, and the last one.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pandas as pd

SHOWN = ("p_fg2pct", "p_tspct", "p_fg3pct", "p_ftpct", "p_usg", "p_tov_100", "p_stl_100", "oepm", "depm")  # fmt: skip
RATES = ("two", "three", "points", "turnovers")
MEMORY = 25  # games in which a team's past counts half
NEAR = pd.Timedelta(12, "D")


def teams(table: Path) -> pd.DataFrame:
    """One row a team and game with what its opponents have done against it so far, that game included."""
    t = duckdb.sql(f"""WITH t AS (SELECT season_end season, game_date::TIMESTAMP gd, game_id, team_id team, opponent_id opponent,
                max(home::INT) home, sum(n_two_pct) n2, sum(d_two_pct) d2, sum(n_three_pct) n3, sum(d_three_pct) d3,
                sum(2 * n_two_pct + 3 * n_three_pct + n_ft_pct) pts, sum(n_turnovers) tov, sum(off_poss) / 5 poss
            FROM '{table}' WHERE season_end >= 2022 GROUP BY ALL)
        SELECT t.season, t.gd, t.game_id, t.team, t.opponent, t.home::DOUBLE home, t.poss,
            o.n2, o.d2, o.n3, o.d3, o.pts, o.tov
        FROM t JOIN t o ON o.game_id = t.game_id AND o.team = t.opponent ORDER BY t.gd, t.game_id""").df()  # fmt: skip
    r = {c: t.groupby("team")[c].transform(lambda v: v.ewm(halflife=MEMORY).mean()) for c in ("poss", "n2", "d2", "n3", "d3", "pts", "tov")}  # fmt: skip
    return t.assign(two=100 * r["n2"] / r["d2"], three=100 * r["n3"] / r["d3"], points=100 * r["pts"] / r["poss"], turnovers=100 * r["tov"] / r["poss"])  # fmt: skip


def current(table: Path) -> pd.DataFrame:
    return duckdb.sql(f"SELECT player_id nba_id, team_id team, game_date::TIMESTAMP gd FROM '{table}' WHERE season_end >= 2022 AND m > 0 ORDER BY gd, nba_id").df()  # fmt: skip


def around(e: pd.DataFrame, day: pd.Timestamp, played: pd.DataFrame, t: pd.DataFrame) -> pd.DataFrame:  # fmt: skip
    """The players of one file with their team's next game, the one after and the last.

    The opponent is described by games before the file, the last one included. A player's team is that
    of his last game; in October and after a break it is that of his next game, which is only known
    later.
    """
    season = t.gd[(t.gd >= day - NEAR) & (t.gd < day)]
    fresh = len(season) == 0 or day.month == 10
    span = played[(played.gd >= day) & (played.gd < day + 2 * NEAR)] if fresh else played[(played.gd < day) & (played.gd > day - 12 * NEAR)]  # fmt: skip
    team = span.groupby("nba_id").team.agg("first" if fresh else "last")
    e = e.assign(file=day, team=e.nba_id.map(team))
    state = t[t.gd < day].groupby("team")[list(RATES)].last()
    state = state - state.mean()
    late, early = t[t.gd >= day].groupby("team"), t[t.gd < day].groupby("team")
    for name, g in {"next": late.nth(0), "after": late.nth(1), "last": early.nth(-1)}.items():
        g = g[(g.gd - day).abs() < NEAR].set_index("team")
        e[f"{name} home"] = e.team.map(g.home)
        for c in RATES:
            e[f"{name} {c}"] = e.team.map(g.opponent.map(state[c]))
    return e


def explained(e: pd.DataFrame, y: str, x: list[str]) -> tuple[float, int]:
    """Share of what is left of ``y`` after each player's season and each file that ``x`` explains."""
    e = e.dropna(subset=[y, *x])
    who = e.groupby(["nba_id", "season"]).ngroup().to_numpy()
    e = e[np.bincount(who)[who] > 1]
    who, file = e.groupby(["nba_id", "season"]).ngroup().to_numpy(), e.file.to_numpy()
    m = e[[y, *x]].astype(float).reset_index(drop=True)
    for _ in range(30):
        for key in (file, who):
            m = m - m.groupby(key).transform("mean")
    v = m.to_numpy()
    left = v[:, 0] - v[:, 1:] @ np.linalg.lstsq(v[:, 1:], v[:, 0], rcond=None)[0]
    return float(1 - (left**2).sum() / (v[:, 0] ** 2).sum()), len(e)


def sitting(e: pd.DataFrame, played: pd.DataFrame, t: pd.DataFrame, y: str) -> dict[str, float]:
    """Changes overnight for players who sat out while their team played, by its new next game.

    Files a day apart only; each pair of days has its own level. ``mates`` is the correlation with the
    mean change of the others of his team who sat out.
    """
    x, parts = ["next home", *(f"next {c}" for c in RATES)], []
    days = sorted(e.file.unique())
    for a, b in zip(days, days[1:], strict=False):
        if b - a != pd.Timedelta(1, "D"):
            continue
        one, two = (e[e.file == k].set_index("nba_id") for k in (a, b))
        one, two = one.align(two, join="inner", axis=0)
        out = ~one.index.isin(played.nba_id[played.gd == a]) & one.team.isin(t.team[t.gd == a])
        d = (two[[y, *x]] - one[[y, *x]]).assign(team=one.team, day=a)
        parts.append(d[out & (one.team == two.team)])
    d = pd.concat(parts).dropna().reset_index(drop=True)
    d[[y, *x]] -= d.groupby("day")[[y, *x]].transform("mean")
    v = d[[y, *x]].to_numpy(float)
    left = v[:, 0] - v[:, 1:] @ np.linalg.lstsq(v[:, 1:], v[:, 0], rcond=None)[0]

    def mates(z: np.ndarray) -> float:
        g = pd.Series(z).groupby([d.day, d.team])
        n = g.transform("size").to_numpy()
        others = (g.transform("sum").to_numpy() - z) / np.maximum(n - 1, 1)
        return float(np.corrcoef(z[n > 1], others[n > 1])[0, 1])

    return {"explained": 1 - float((left**2).sum() / (v[:, 0] ** 2).sum()), "mates": mates(v[:, 0]), "mates, without it": mates(left),
            "players": len(d), "team days": int(d.groupby(["day", "team"]).ngroups), "pairs of files": int(d.day.nunique())}  # fmt: skip


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    for name in ("table", "exports", "out"):
        parser.add_argument(name, type=Path)
    a = parser.parse_args()
    t, played = teams(a.table), current(a.table)
    parts = []
    for f in sorted(a.exports.glob("*/*.csv")):
        day = pd.Timestamp(f.stem[-10:])
        e = pd.read_csv(f, usecols=["nba_id", "p_mpg", *SHOWN]).drop_duplicates("nba_id")
        parts.append(around(e, day, played, t).assign(season=day.year + (day.month > 8)))
    every = pd.concat(parts, ignore_index=True)
    x = {g: [f"{g} home", *(f"{g} {c}" for c in RATES)] for g in ("next", "after", "last")}
    # The same players for all three games
    e = every[every.p_mpg > 8].dropna(subset=[k for v in x.values() for k in v])
    x |= {"next, venue": x["next"][:1], "next, opponent": x["next"][1:]}
    said: dict[str, Any] = {}
    for era, q in {"2026-27": e[e.season == 2027], "earlier files": e[e.season < 2027]}.items():
        said[era] = {y: {g: round(explained(q, y, v)[0], 4) for g, v in x.items()} for y in SHOWN}
        said[era] |= {"files": int(q.file.nunique()), "players and files": len(q)}
    said["sat out"] = {y: sitting(every, played, t, y) for y in ("p_fg2pct", "p_tspct", "oepm")}
    a.out.write_text(json.dumps(said, indent=1))
    for era, v in said.items():
        print(era)
        for k, w in v.items():
            print("  ", k, w)


if __name__ == "__main__":
    main()
