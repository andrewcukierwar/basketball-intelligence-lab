"""Rest-of-season box-score projections, fitted and scored on past seasons (#799).

``python -m bil.evaluation.m13_outlook --season DIR --darko DIR --output DIR``. ``--season`` is a
nightly run's season folder. At fixed dates of each season it forecasts every regular player's
remaining games, minutes and stats from what was known that morning:

* per-36 rates: DARKO+'s filter, as #792 uses it;
* games left: the planned season length less the team's games so far;
* minutes when playing and share of games played: two small regressions, refitted each season on
  earlier seasons only.

It compares them with season averages carried forward. **Experimental**, ``retrospective_exposed``.
"""

from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
from numpy.typing import NDArray

from bil.data import season_extension as extension
from bil.evaluation import m12_lines_rows as lr
from bil.evaluation.sub13_development import private_output, write
from bil.models import bil_xrapm_pure as pure
from bil.models.plus2 import darko
from bil.models.plus2.data import Players, load_possessions

FloatArray = NDArray[np.float64]
FIRST, SCORED, LATER = 2016, 2019, 2023  # the first origin season, scored season and held-out one
DATES = ((12, 1), (12, 22), (1, 15), (2, 15))
MOVED = {2020: ((1, 20), (2, 10), (3, 1), (3, 20))}  # 2020-21 began on December 22
SHOTS = ("fgm", "fga", "ftm", "fta")
COUNTS = ("pts", "reb", "ast", "fg3m", "stl", "blk", "tov")
#: Games a team was due to play. 2019-20 was cut short in March, which no forecast could know.
PLANNED, SHORT, STOPPED = 82, {2020: 72}, 2019
REGULAR = 12.0  # minutes a game, this season or over the last eight games
RIDGE = 1e-3
#: what the two regressions read; docs/research/m13-outlook.md explains each
MINUTES = ("one", "season", "last8", "before", "had", "before_early", "had_early")
SHARE = ("one", "share", "share_before", "had", "missing", "log_streak", "last10", "role", "role_missing")  # noqa: E501  # fmt: skip

FACTS = """
WITH l AS (SELECT * FROM logs WHERE season = $season),
team_games AS (SELECT team_id, game_id, any_value(day) AS day FROM l GROUP BY ALL),
seen AS (SELECT player_id, arg_max(team_id, day) AS team_id, count(*) AS games, avg(m) AS season,
         {sums} FROM l WHERE day < $cut GROUP BY 1),
past AS (SELECT s.player_id, l.m, row_number() OVER (PARTITION BY s.player_id ORDER BY g.day DESC) AS k
         FROM seen s JOIN team_games g ON g.team_id = s.team_id AND g.day < $cut
         LEFT JOIN l ON l.game_id = g.game_id AND l.player_id = s.player_id),
lately AS (SELECT player_id, count(*) AS team_played, count(m) FILTER (k <= 10) AS last10,
           coalesce(min(k) FILTER (m IS NOT NULL) - 1, 99) AS streak FROM past GROUP BY 1),
form AS (SELECT player_id, avg(m) AS last8 FROM (SELECT player_id, m, row_number() OVER
         (PARTITION BY player_id ORDER BY day DESC) AS k FROM l WHERE day < $cut) WHERE k <= 8 GROUP BY 1),
old AS (SELECT player_id, count(*) AS games_before, avg(m) AS before FROM logs
        WHERE season = $season - 1 GROUP BY 1)
SELECT s.*, team_played, last10, streak, last8, coalesce(games_before, 0) AS games_before,
  coalesce(before, 0) AS before
FROM seen s JOIN lately USING (player_id) JOIN form USING (player_id) LEFT JOIN old USING (player_id)
ORDER BY player_id"""
FUTURE = """
SELECT player_id, count(*) AS games, sum(m) AS minutes, {sums} FROM logs
WHERE season = $season AND day >= $cut GROUP BY 1"""
LEFT = "SELECT team_id, count(DISTINCT game_id) FROM logs WHERE season = $season AND day >= $cut GROUP BY 1"  # noqa: E501


def load(data: Path, last: int, first: int = FIRST - 1) -> duckdb.DuckDBPyConnection:
    """Every regular-season line of ``first`` to ``last``, and Cup finals in ``finals``."""
    db = duckdb.connect()
    parts, files = [], []
    for season in range(first, last + 1):
        relative, _ = pure.log_path(season)
        files.append(str(data / relative))
        parts.append(
            f"SELECT {season} AS season, CAST(game_id AS VARCHAR) AS game_id, "
            "CAST(game_date AS DATE) AS day, CAST(team_id AS BIGINT) AS team_id, "
            "CAST(player_id AS BIGINT) AS player_id, CAST(min AS DOUBLE) AS m, "
            f"{', '.join((*COUNTS, *SHOTS))} FROM read_parquet(?) "
            "WHERE substr(CAST(game_id AS VARCHAR), 1, 3) IN ('002', '006') AND min > 0"
        )
    db.execute(f"CREATE TABLE lines AS {' UNION ALL '.join(parts)}", files)
    for name, kind in (("logs", "002"), ("finals", "006")):
        db.execute(f"CREATE TABLE {name} AS SELECT * FROM lines WHERE game_id LIKE '{kind}%'")
    db.execute("DROP TABLE lines")
    return db


def _fetch(db: Any, sql: str, season: int, cut: date) -> dict[str, FloatArray]:
    sums = ", ".join(f"sum({n}) AS {n}" for n in (*COUNTS, *SHOTS))
    text = sql.replace("{sums}", sums)
    found = db.execute(text, {"season": season, "cut": cut}).fetchnumpy()
    return {k: np.ma.filled(v, 0).astype(np.float64) for k, v in found.items()}


def facts(db: Any, season: int, cut: date) -> dict[str, FloatArray]:
    """What was known about each player on the morning of ``cut``."""
    return _fetch(db, FACTS, season, cut)


def inputs(f: dict[str, FloatArray]) -> tuple[FloatArray, FloatArray]:
    """The columns ``MINUTES`` and ``SHARE``."""
    one, had = np.ones_like(f["games"]), (f["games_before"] > 0).astype(float)
    early = np.exp(-f["games"] / 15)
    streak = np.minimum(f["streak"], 30.0)
    missing, role = (streak > 0).astype(float), f["last8"] / 36
    minutes = (one, f["season"], f["last8"], had * f["before"], had,
               had * f["before"] * early, had * early)  # fmt: skip
    share = np.minimum(f["games"] / np.maximum(f["team_played"], 1), 1)
    return np.column_stack(minutes), np.column_stack((
        one, share, had * np.minimum(f["games_before"] / 82, 1), had, missing, np.log1p(streak),
        f["last10"] / 10, role, role * missing,
    ))  # fmt: skip


def fit(x: FloatArray, y: FloatArray, w: FloatArray) -> FloatArray:
    return np.asarray(np.linalg.solve((x.T * w) @ x + RIDGE * np.eye(x.shape[1]), x.T @ (w * y)))


def rates(skill: FloatArray) -> dict[str, FloatArray]:
    """Per-36 stats, with the shots behind the two percentages."""
    s = {n: skill[..., i] for i, n in enumerate(lr.SKILLS)}
    eight = lr.stat_rates(skill)
    share = np.clip(s["fg3_share"], 0, 1)
    fga, fta = np.maximum(s["fga"], 0.0), np.maximum(s["fta"], 0.0)
    out = {n: eight[..., lr.STATS.index(n)] for n in COUNTS}
    out["fgm"] = out["fg3m"] + fga * (1 - share) * np.clip(s["fg2_pct"], 0, 1)
    out["fga"], out["fta"] = fga, fta
    out["ftm"] = fta * np.clip(s["ft_pct"], 0, 1)
    return out


def clip(minutes: FloatArray, share: FloatArray) -> tuple[FloatArray, FloatArray]:
    return np.clip(minutes, 3.0, 40.0), np.clip(share, 0.02, 0.98)


def values(line: dict[str, FloatArray]) -> dict[str, FloatArray]:
    """The nine categories, percentages as makes above the group's average."""
    fg, ft = (line[a].sum() / line[b].sum() for a, b in (("fgm", "fga"), ("ftm", "fta")))
    return {
        **{k: line[k] for k in COUNTS},
        "fg": line["fgm"] - fg * line["fga"], "ft": line["ftm"] - ft * line["fta"],
    }  # fmt: skip


def run(season: Path, darko_run: Path, output: Path) -> dict[str, Any]:
    private_output(output)
    data = season / "data"
    last = extension.YEAR - 1  # only finished seasons
    extension.register(season)
    db = load(data, last)
    players = Players(data, load_possessions(season / extension.PANEL_CACHE))
    seen = darko.observations(players)
    record = json.loads((darko_run / "results.json").read_text())
    state = darko.Filter(
        seen, lr.saved_dynamics(record), darko.starting_state(players, seen), players.birth,
        darko.ageing_curves(seen, players.birth), 0,
    )  # fmt: skip
    level = lr.league_levels(players)
    rows: list[dict[str, Any]] = []
    for year in range(FIRST, last + 1):
        for place, (month, day) in enumerate(MOVED.get(year, DATES)):
            cut = date(year + (month < 9), month, day)
            f = facts(db, year, cut)
            future = _fetch(db, FUTURE, year, cut)
            left = {int(t): int(n) for t, n in db.execute(LEFT, {"season": year, "cut": cut}).fetchall()}  # noqa: E501  # fmt: skip
            keep = (f["season"] >= REGULAR) | (f["last8"] >= REGULAR)
            f = {k: v[keep] for k, v in f.items()}
            ids = f["player_id"].astype(int)
            at = {int(p): i for i, p in enumerate(future["player_id"])}
            real = {
                k: np.array([v[at[p]] if p in at else 0.0 for p in ids]) for k, v in future.items()
            }
            mean, _ = state.skills(cut.toordinal())
            skill = mean[[players.index[p] for p in ids]] + level[year]
            x = inputs(f)
            rows.append({
                "season": year, "place": place, "facts": f, "real": real, "minutes": x[0],
                "share": x[1], "rates": rates(np.asarray(skill)),
                "left": np.array([left.get(int(t), 0) for t in f["team_id"]], dtype=float),
            })  # fmt: skip
    cards = score(rows, last)
    final = coefficients([r for r in rows if r["season"] <= last])
    made = {
        "seasons": [FIRST, last], "dates": [list(d) for d in DATES], "regular": REGULAR,
        "columns": {"minutes": MINUTES, "share": SHARE},
        "coefficients": {k: v.tolist() for k, v in final.items()}, "scores": cards,
    }  # fmt: skip
    output.mkdir(parents=True)
    write(output / "results.json", made)
    return made


def coefficients(rows: list[dict[str, Any]]) -> dict[str, FloatArray]:
    games = np.concatenate([r["real"]["games"] for r in rows])
    minutes = np.concatenate([r["real"]["minutes"] for r in rows])
    left = np.concatenate([r["left"] for r in rows])
    return {
        "minutes": fit(
            np.vstack([r["minutes"] for r in rows]), minutes / np.maximum(games, 1), games
        ),
        "share": fit(np.vstack([r["share"] for r in rows]), games / np.maximum(left, 1), left),
    }


def score(rows: list[dict[str, Any]], last: int) -> dict[str, Any]:
    """Errors of rest-of-season totals and per-game lines against carrying averages forward."""
    found: dict[str, list[Any]] = {}
    for year in range(SCORED, last + 1):
        beta = coefficients([r for r in rows if r["season"] < year])
        for r in (r for r in rows if r["season"] == year):
            f, real = r["facts"], r["real"]
            m, share = clip(r["minutes"] @ beta["minutes"], r["share"] @ beta["share"])
            due = np.maximum(SHORT.get(year, PLANNED) - f["team_played"], 0)
            simple = np.minimum(f["games"] / np.maximum(f["team_played"], 1), 1)
            ours = {k: v * m / 36 for k, v in r["rates"].items()}
            theirs = {k: f[k] / f["games"] for k in (*COUNTS, *SHOTS)}
            played = real["games"] > 0
            truth = {k: real[k] / np.maximum(real["games"], 1) for k in (*COUNTS, *SHOTS)}
            period = "later" if year >= LATER else "development"

            def add(name: str, a: FloatArray, b: FloatArray, y: FloatArray, w: FloatArray) -> None:
                found.setdefault(f"{period}/{name}", []).append(  # noqa: B023
                    (w * (a - y) ** 2, w * (b - y) ** 2, w)
                )

            add(
                "minutes",
                m[played],
                f["season"][played],
                (real["minutes"] / np.maximum(real["games"], 1))[played],
                real["games"][played],
            )
            per = [values({k: v[played] for k, v in x.items()}) for x in (ours, theirs, truth)]
            for k in per[0]:
                add(f"per_game_{k}", per[0][k], per[1][k], per[2][k], real["games"][played])
            if year == STOPPED:
                continue
            add("games", share * due, simple * due, real["games"], np.ones(len(m)))
            whole = [
                values({k: v * n for k, v in x.items()})
                for x, n in ((ours, share * due), (theirs, simple * due),
                             (truth, real["games"]))
            ]  # fmt: skip
            for k in whole[0]:
                add(f"total_{k}", whole[0][k], whole[1][k], whole[2][k], np.ones(len(m)))
    out: dict[str, Any] = {}
    for name, parts in sorted(found.items()):
        ours_sum, theirs_sum, weight = (float(sum(np.sum(p[i]) for p in parts)) for i in range(3))
        a, b = np.sqrt(ours_sum / weight), np.sqrt(theirs_sum / weight)
        out[name] = {"ours": float(a), "season_average": float(b), "change": float(a / b - 1)}
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--season", type=Path, required=True)
    parser.add_argument("--darko", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    a = parser.parse_args()
    made = run(a.season, a.darko, a.output)
    for name, row in made["scores"].items():
        print(f"{name:32} {row['ours']:8.3f} {row['season_average']:8.3f} {row['change']:+.1%}")
    print(json.dumps(made["coefficients"]))


if __name__ == "__main__":
    main()
