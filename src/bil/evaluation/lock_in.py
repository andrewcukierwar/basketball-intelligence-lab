"""Lock a fantasy score in or wait: fitted and scored on past seasons (#927).

``python -m bil.evaluation.lock_in --season DIR --darko DIR --output DIR``. In a Lock-In league one
game a week counts for each starter. The manager locks a finished game before the next one starts,
or gives it up. Without a lock the team's last game counts, also when the player missed it.

Every Monday of each season this projects the regular players' fantasy points per game from what
was known that morning, with the rates and minutes of ``m13_outlook``. It measures

* how far single games land from that projection,
* how often a player plays the next game, after playing or missing the last ones,

and then plays the weeks out under four rules: our threshold, "lock anything above the
projection", never locking, and the best game in hindsight. **Experimental**,
``retrospective_exposed``.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Mapping
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bil.data import season_extension as extension
from bil.evaluation import m12_lines_rows as lr
from bil.evaluation import m13_outlook as study
from bil.evaluation.sub13_development import private_output, write
from bil.models.plus2 import darko
from bil.models.plus2.data import Players, load_possessions
from bil.site import lockin

FloatArray = NDArray[np.float64]
FIRST, LATER = 2019, 2023  # the first season with weeks, and the first held-out one
#: points of the maintainer's league, but for its quarter point per offensive rebound
SCORING = {
    "pts": 1.0, "reb": 1.25, "ast": 1.5, "stl": 3.0, "blk": 3.0, "tov": -1.5, "fg3m": 0.5,
    "fgm": 0.5, "fga": -0.5, "ftm": 0.5, "fta": -0.5,
}  # fmt: skip
ROSTERED = 130  # players in a league of ten
POINTS = 25  # equally likely results that stand for a game
STATES = ("played", "missed_1", "missed_2_4", "missed_5")
WEEK = """
SELECT g.team_id, g.day, l.player_id, {points} AS points
FROM (SELECT DISTINCT team_id, game_id, day FROM logs
      WHERE season = $season AND day >= $cut AND day < $cut + 7) g
LEFT JOIN logs l ON l.game_id = g.game_id AND l.team_id = g.team_id AND l.season = $season
ORDER BY g.day"""

Week = dict[str, Any]


def fantasy(line: Mapping[str, Any]) -> Any:
    return sum(line[k] * w for k, w in SCORING.items())


def state_of(streak: int) -> str:
    return STATES[0 if streak == 0 else 1 if streak == 1 else 2 if streak < 5 else 3]


def weeks(season: Path, darko_run: Path) -> list[Week]:
    """Each regular player's week: the Monday projection, and what every team game brought."""
    data, last = season / "data", extension.YEAR - 1
    extension.register(season)
    db = study.load(data, last)
    players = Players(data, load_possessions(season / extension.PANEL_CACHE))
    seen = darko.observations(players)
    record = json.loads((darko_run / "results.json").read_text())
    state = darko.Filter(
        seen, lr.saved_dynamics(record), darko.starting_state(players, seen), players.birth,
        darko.ageing_curves(seen, players.birth), 0,
    )  # fmt: skip
    level = lr.league_levels(players)
    totals = "sum(m) AS minutes, count(*) AS games"
    origins: list[tuple[int, FloatArray, FloatArray, FloatArray]] = []
    out: list[Week] = []
    points = " + ".join(f"({w}) * l.{k}" for k, w in SCORING.items())
    for year in range(study.FIRST, last + 1):
        if year >= FIRST:
            x, y, w = (np.concatenate([o[i] for o in origins]) for i in (1, 2, 3))
            beta = study.fit(x, y, w)  # earlier seasons only
            first, end = db.execute(
                "SELECT min(day), max(day) FROM logs WHERE season = ?", [year]
            ).fetchall()[0]
            cut = first - timedelta(days=first.weekday()) + timedelta(days=21)
            while cut <= end:
                f = study.facts(db, year, cut)
                keep = (f["season"] >= study.REGULAR) | (f["last8"] >= study.REGULAR)
                f = {k: v[keep] for k, v in f.items()}
                ids = f["player_id"].astype(int)
                minutes = np.clip(study.inputs(f)[0] @ beta, 3.0, 40.0)
                mean, _ = state.skills(cut.toordinal())
                rate = study.rates(np.asarray(mean[[players.index[p] for p in ids]] + level[year]))
                projected = fantasy(rate) * minutes / 36
                days: dict[int, dict[date, dict[int, float]]] = {}
                for team, day, who, got in db.execute(
                    WEEK.replace("{points}", points), {"season": year, "cut": cut}
                ).fetchall():
                    game = days.setdefault(int(team), {}).setdefault(day, {})
                    if who is not None:
                        game[int(who)] = float(got)
                for i, p in enumerate(ids):
                    slate = days.get(int(f["team_id"][i]), {})
                    if slate:
                        out.append({
                            "season": year, "monday": cut, "player": int(p),
                            "mean": float(projected[i]), "streak": int(f["streak"][i]),
                            "days": list(slate), "points": [g.get(int(p)) for g in slate.values()],
                        })  # fmt: skip
                cut += timedelta(days=7)
        for month, day in study.MOVED.get(year, study.DATES):
            at = date(year + (month < 9), month, day)
            f = study.facts(db, year, at)
            keep = (f["season"] >= study.REGULAR) | (f["last8"] >= study.REGULAR)
            f = {k: v[keep] for k, v in f.items()}
            future = {int(p): (m, g) for p, m, g in db.execute(
                f"SELECT player_id, {totals} FROM logs WHERE season = ? AND day >= ? GROUP BY 1",
                [year, at]).fetchall()}  # fmt: skip
            real = np.array([future.get(int(p), (0.0, 0)) for p in f["player_id"]], dtype=float)
            origins.append((
                year, study.inputs(f)[0], real[:, 0] / np.maximum(real[:, 1], 1), real[:, 1],
            ))  # fmt: skip
    return out


def fit(rows: list[Week]) -> dict[str, Any]:
    """The spread of single games and the chance of playing."""
    games = [(r["mean"], p) for r in rows for p in r["points"] if p is not None]
    mean, got = np.array(games).T
    miss = got - mean
    x = np.column_stack([np.ones_like(mean), mean])
    a, b = np.linalg.lstsq(x, miss**2, rcond=None)[0]
    z = miss / np.sqrt(np.maximum(a + b * mean, 1.0))
    middle = (np.arange(POINTS) + 0.5) / POINTS
    shape = np.quantile(z, middle)
    count: dict[str, list[int]] = {}
    for r in rows:
        streak, before = r["streak"], None
        for day, got_ in zip(r["days"], r["points"], strict=True):
            name = state_of(streak)
            if streak == 0 and before is not None and (day - before).days == 1:
                name = "played_yesterday"
            tally = count.setdefault(name, [0, 0])
            tally[0] += got_ is not None
            tally[1] += 1
            streak, before = (0 if got_ is not None else streak + 1), day
    return {
        "variance": [float(a), float(b)],
        "shape": [round(float(v), 4) for v in (shape - shape.mean())],
        "plays": {k: round(v[0] / v[1], 4) for k, v in sorted(count.items())},
        "games": len(games),
        "bias": float(miss.mean()),
    }


def played_out(r: Week, settings: Mapping[str, Any]) -> dict[str, float]:
    """The week's score under each rule, and what we expected of ours on Monday."""
    days, got, mean = r["days"], r["points"], r["mean"]
    means = [mean] * len(days)
    result: dict[str, float] = {
        "expected": lockin.waiting(means, days, None, r["streak"], settings),
        "never": got[-1] or 0.0,
        "hindsight": max(p or 0.0 for p in got),
    }
    for rule in ("ours", "average"):
        result[rule] = got[-1] or 0.0
        for k, p in enumerate(got[:-1]):
            if p is None:
                continue
            bar = mean if rule == "average" else lockin.waiting(
                means[k + 1:], days[k + 1:], days[k], 0, settings)  # fmt: skip
            if p >= bar:
                result[rule] = p
                break
    return result


def score(rows: list[Week], settings: Mapping[str, Any]) -> dict[str, Any]:
    """Mean weekly points of the players a league would hold, by games in the week."""
    held: list[Week] = []
    by: dict[tuple[int, date], list[Week]] = {}
    for r in rows:
        by.setdefault((r["season"], r["monday"]), []).append(r)
    for group in by.values():
        healthy = [r for r in group if r["streak"] == 0]
        held += sorted(healthy, key=lambda r: -r["mean"])[:ROSTERED]
    made = [(len(r["days"]), r["season"], played_out(r, settings)) for r in held]
    rules = ("expected", "ours", "average", "never", "hindsight")

    def card(some: list[tuple[int, int, dict[str, float]]]) -> dict[str, float]:
        table = {k: float(np.mean([m[k] for _, _, m in some])) for k in rules}
        edge = np.array([m["ours"] - m["average"] for _, _, m in some])
        return {
            "weeks": len(some), **table,
            "edge": float(edge.mean()), "edge_se": float(edge.std() / np.sqrt(len(edge))),
        }  # fmt: skip

    return {
        "all": card(made),
        **{f"games_{n}": card(s) for n in range(1, 5) if (s := [m for m in made if m[0] == n])},
        **{f"season_{y}": card([m for m in made if m[1] == y]) for y in sorted({m[1] for m in made})},
    }  # fmt: skip


def run(season: Path, darko_run: Path, output: Path) -> dict[str, Any]:
    private_output(output)
    rows = weeks(season, darko_run)
    early = fit([r for r in rows if r["season"] < LATER])
    made = {
        "seasons": [FIRST, extension.YEAR - 1], "later": LATER, "scoring": SCORING,
        "fitted_before_later": early, "scores": score([r for r in rows if r["season"] >= LATER], early),
        "settings": fit(rows),
    }  # fmt: skip
    output.mkdir(parents=True)
    write(output / "results.json", made)
    return made


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("--season", "--darko", "--output"):
        parser.add_argument(name, type=Path, required=True)
    a = parser.parse_args()
    made = run(a.season, a.darko, a.output)
    for name, row in made["scores"].items():
        print(name, {k: round(v, 2) for k, v in row.items()})
    print(json.dumps(made["fitted_before_later"]), json.dumps(made["settings"]), sep="\n")


if __name__ == "__main__":
    main()
