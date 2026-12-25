"""Does an up-to-date hustle rating improve v10's margins? (#946)

Protocol: docs/research/hustle-margin-946-protocol.md.
"""

from __future__ import annotations

import argparse
import json
import pickle
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import date
from itertools import groupby
from pathlib import Path
from typing import Any

import duckdb
import numpy as np

from bil.evaluation import m12_frontier as fr
from bil.evaluation.m12_strength import FloatArray
from bil.evaluation.pick_incentive_939 import compare, solve

STATS = ("contested_shots", "deflections", "loose_balls_recovered_total", "screen_assists", "box_outs")  # fmt: skip
HALF_LIFE, PRIOR = 180, 500.0  # days, minutes
FIRST = 2019  # season end: the first with v10 and a season of hustle before it
JUDGE, LATER = range(2020, 2024), range(2024, 2027)

#: day, season, player, minutes, events (NaN where not recorded)
Line = tuple[date, int, int, float, FloatArray]


def lines(table: Path) -> list[Line]:
    """Every player's hustle line of 2016-17 to 2025-26, in order of date."""
    named = ", ".join(f"hus_{s}" for s in STATS)
    with duckdb.connect() as db:
        rows = db.execute(
            f"""SELECT game_date, 2001 + substr(game_id, 4, 2)::INT AS season, person_id, hus_seconds / 60, {named}
            FROM read_parquet(?) WHERE hus_seconds > 0 AND season BETWEEN 2017 AND ?
            ORDER BY game_date, game_id, person_id""",  # noqa: S608
            [str(table), max(LATER)],
        ).fetchall()
    return [
        (d, s, p, m, np.array([np.nan if v is None else v for v in seen], dtype=float))
        for d, s, p, m, *seen in rows
    ]


class Ratings:
    """Events above average per 36 minutes, from the days added so far."""

    def __init__(self) -> None:
        self.over: dict[int, FloatArray] = defaultdict(lambda: np.zeros(len(STATS)))
        self.minutes: dict[int, FloatArray] = defaultdict(lambda: np.zeros(len(STATS)))
        self.last: dict[int, date] = {}
        self.season = 0

    def add(self, day: date, season: int, played: Sequence[Line]) -> None:
        if season != self.season:
            self.season = season
            self.events, self.time = np.zeros(len(STATS)), np.zeros(len(STATS))
        seen = np.array([line[4] for line in played])
        known = np.isfinite(seen) * np.array([line[3] for line in played])[:, None]
        seen = np.nan_to_num(seen)
        self.events += seen.sum(0)
        self.time += known.sum(0)
        rate = np.divide(self.events, self.time, out=np.zeros(len(STATS)), where=self.time > 0)
        for line, events, minutes in zip(played, seen, known, strict=True):
            fade = self._fade(line[2], day)
            self.over[line[2]] = self.over[line[2]] * fade + events - minutes * rate
            self.minutes[line[2]] = self.minutes[line[2]] * fade + minutes
            self.last[line[2]] = day

    def _fade(self, player: int, day: date) -> float:
        return float(0.5 ** ((day - self.last.get(player, day)).days / HALF_LIFE))

    def of(self, player: int, day: date) -> FloatArray:
        if player not in self.last:
            return np.zeros(len(STATS))
        fade = self._fade(player, day)
        value: FloatArray = 36 * self.over[player] * fade / (self.minutes[player] * fade + PRIOR)
        return value


def by_day(
    played: Iterable[Line], days: Iterable[date], use: Callable[[date, Ratings], None]
) -> None:  # noqa: E501
    """Call ``use`` for each day with the ratings from earlier days only."""
    ratings = Ratings()
    past = [(d, list(rows)) for d, rows in groupby(played, key=lambda r: r[0])]
    at = 0
    for day in sorted(set(days)):
        while at < len(past) and past[at][0] < day:
            ratings.add(past[at][0], past[at][1][0][1], past[at][1])
            at += 1
        use(day, ratings)


def team(ratings: Ratings, minutes: Mapping[int, float], day: date) -> FloatArray:
    total = sum(minutes.values())
    value: FloatArray = 5 * sum((m * ratings.of(p, day) for p, m in minutes.items()), np.zeros(len(STATS))) / total  # noqa: E501  # fmt: skip
    return value


def persistence(played: Sequence[Line]) -> dict[str, float]:
    """Correlation of the rating with the player's rate on the day, over 20 minutes or more."""
    of_day: dict[date, list[Line]] = defaultdict(list)
    for r in played:
        if r[1] >= FIRST and r[3] >= 20:
            of_day[r[0]].append(r)
    pairs: list[tuple[FloatArray, FloatArray]] = []

    def look(day: date, ratings: Ratings) -> None:
        pairs.extend((ratings.of(r[2], day), r[4] / r[3]) for r in of_day[day])

    by_day(played, of_day, look)
    told, real = np.array([p[0] for p in pairs]), np.array([p[1] for p in pairs])
    out = {}
    for i, name in enumerate(STATS):
        ok = np.isfinite(real[:, i])
        out[name] = float(np.corrcoef(told[ok, i], real[ok, i])[0, 1])
    return out


def score(a: argparse.Namespace) -> dict[str, Any]:
    pool = fr.load_shared(a.shared, a.shared, a.shared, a.shared).pool
    with a.known.open("rb") as stream:
        v10 = pickle.load(stream)["margins"]["base"]  # noqa: S301 - #937's own output
    with a.minutes.open("rb") as stream:
        minutes = pickle.load(stream)["projected"]["base"]  # noqa: S301 - #835's own output
    games = []
    for g, m in zip(pool, v10, strict=True):
        sides = [minutes.get((g.game_id, t)) for t in (g.home_team, g.away_team)]
        if FIRST <= g.season + 1 <= max(LATER) and np.isfinite(m) and all(sides):
            games.append((g, float(m), sides))
    played = lines(a.hustle)
    x = np.zeros((len(games), len(STATS)))
    of_day: dict[date, list[int]] = defaultdict(list)
    for i, (g, _, _) in enumerate(games):
        of_day[g.day].append(i)

    def look(day: date, ratings: Ratings) -> None:
        for i in of_day[day]:
            home, away = games[i][2]
            x[i] = team(ratings, home, day) - team(ratings, away, day)

    by_day(played, of_day, look)
    season = np.array([g.season + 1 for g, _, _ in games])
    week = np.array(
        [g.day.isocalendar().year * 100 + g.day.isocalendar().week for g, _, _ in games]
    )  # noqa: E501
    error = np.array([g.margin - m for g, m, _ in games])
    moved = {"five": np.zeros(error.size), "one": np.zeros(error.size)}
    for y in (*JUDGE, *LATER):
        past, now = season < y, season == y
        spread = x[past].std(0)
        total = (x / spread).sum(1, keepdims=True)
        moved["five"][now] = x[now] @ solve(x[past], error[past])[0]
        moved["one"][now] = total[now] @ solve(total[past], error[past])[0]
    report: dict[str, Any] = {
        "games_by_season": {str(y): int((season == y).sum()) for y in np.unique(season)},
        "persistence": persistence(played),
        "feature_sd": dict(zip(STATS, x.std(0).round(3).tolist(), strict=True)),
    }
    before = season < LATER.start
    beta, se = solve(x[before], error[before])
    report["coefficients_to_2023"] = {
        n: [round(float(b), 3), round(float(s), 3)] for n, b, s in zip(STATS, beta, se, strict=True)
    }
    for label, years in (("judge", JUDGE), ("later", LATER)):
        at = np.isin(season, years)
        report[label] = {
            "games": int(at.sum()),
            "v10_rmse": float(np.sqrt(np.mean(error[at] ** 2))),
            **{n: compare(error[at] - v[at], error[at], week[at]) for n, v in moved.items()},
        }
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    for name in ("hustle", "known", "minutes", "shared"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    print(json.dumps(score(parser.parse_args()), indent=1))


if __name__ == "__main__":
    main()
