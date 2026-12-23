"""Today's win totals, playoff and title chances, lottery and award races (#801).

``bil.evaluation.m13_season`` fitted ``season.json`` on finished seasons and scored the method.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
from numpy.typing import NDArray

from bil.data import season_extension as extension
from bil.evaluation import m13_outlook as outlook
from bil.evaluation import m13_season as study
from bil.live import heads
from bil.live.outlook import teams as rosters
from bil.models import season_awards as awards
from bil.models import season_sim as sim
from bil.site import library

FloatArray = NDArray[np.float64]
SETTINGS = Path(__file__).with_name("season.json")
FIRST_LOGS = 2010  # a rookie has no game since then
SHOWN = 0.005  # smallest award chance to publish


def schedule(capture: Path, day: date) -> tuple[dict[str, NDArray[Any]], FloatArray]:
    """The regular season as ``m13_season.schedule`` gives past ones, and each game's rest edge.

    A game of an earlier day without a score was postponed. Nobody knows its new date, so it is
    played in the first week without a rest edge. Games without teams yet, such as those that wait
    for the Cup's group stage, go to random teams that miss games, in the second week.
    """
    with duckdb.connect() as db:
        found = db.execute(
            "SELECT game_id, CAST(game_date AS DATE) AS day, home_team_id AS home, "
            "away_team_id AS away, coalesce(home_pts, 0) AS hp, coalesce(away_pts, 0) AS ap, "
            "'2' AS kind FROM read_parquet(?) WHERE game_id LIKE '002%' "
            "AND home_team_id BETWEEN ? AND ? AND away_team_id BETWEEN ? AND ? "
            "ORDER BY day, game_id",
            [str(capture / "schedule.parquet"), *(sim.TEAMS[0], sim.TEAMS[-1]) * 2],
        ).fetchnumpy()
    g: dict[str, NDArray[Any]] = {k: np.ma.filled(v) for k, v in found.items()}
    g["day"] = g["day"].astype("datetime64[D]")
    for side in ("home", "away"):
        g[side] = g[side].astype(np.int64) - sim.FIRST_TEAM
    today = np.datetime64(day)
    late = (g["day"] < today) & (g["hp"] == g["ap"])
    rest = np.zeros(len(late))
    rest[~late] = study.tired({k: v[~late] for k, v in g.items()})  # dates are still in order
    g["day"] = np.where(late, today, g["day"])
    rng = np.random.default_rng((801, day.toordinal()))
    more = sim.fill(g["home"], g["away"], awards.SEASON, rng)
    if len(more):
        n = len(more)
        added = {"game_id": np.array(["unknown"] * n), "day": np.full(n, today + np.timedelta64(7, "D")),
                 "home": more[:, 0], "away": more[:, 1], "hp": np.zeros(n, dtype=np.int64),
                 "ap": np.zeros(n, dtype=np.int64), "kind": np.array(["2"] * n)}  # fmt: skip
        g = {k: np.concatenate([v, added[k]]) for k, v in g.items()}
        rest = np.append(rest, np.zeros(n))
    return g, rest


def finalists(capture: Path, day: date) -> tuple[int, ...]:
    """The two teams of a Cup final played before ``day``."""
    with duckdb.connect() as db:
        found = db.execute(
            "SELECT home_team_id, away_team_id FROM read_parquet(?) WHERE game_id LIKE '006%' "
            "AND CAST(game_date AS DATE) < ? AND home_pts > 0", [str(capture / "schedule.parquet"), day],
        ).fetchall()  # fmt: skip
    return tuple(int(t) for r in found for t in r)


def spread(values: NDArray[np.int64], low: int, high: int) -> list[float]:
    """The chance of every whole number from ``low`` to ``high``."""
    return [round(float((values == v).mean()), 4) for v in range(low, high + 1)]


def build(
    season: Path, capture: Path, darko: Path, snap: Any, day: date, draws: int = study.DRAWS
) -> dict[str, Any]:
    """The page's numbers. ``snap`` holds the ratings before today's games."""
    held: Mapping[str, Any] = json.loads(SETTINGS.read_text())
    if held["columns"] != {
        "minutes": list(outlook.MINUTES),
        "share": [*outlook.SHARE, *study.DURABLE],
    }:
        raise ValueError("season.json was fitted on other columns")
    if snap.cutoff != day.toordinal():
        raise ValueError("the ratings are not today's")
    k = sim.Settings.of(held["settings"])
    beta = {w: {n: np.array(v) for n, v in b.items()} for w, b in held["players"].items()}
    db = outlook.load(season / "data", extension.YEAR, FIRST_LOGS)
    f = outlook.facts(db, extension.YEAR, day)
    now = rosters(capture)
    on = np.array([int(p) in now for p in f["player_id"]])  # waived players help nobody
    f = {n: v[on] for n, v in f.items()}
    ids = f["player_id"].astype(int).tolist()
    f["team_id"] = np.array([now[p] for p in ids], dtype=np.float64)
    regular = (f["season"] >= outlook.REGULAR) | (f["last8"] >= outlook.REGULAR)
    x = outlook.inputs(f)
    born = {p: float(date.fromisoformat(b).toordinal())
            for p, b in library.people(season / "data")[2].items()}  # fmt: skip
    wide = np.hstack([x[1], study.durable(db, f, born, extension.YEAR)])
    minutes, share = study.expected((x[0], wide), regular, beta)
    rating = dict(zip(snap.players.tolist(), (snap.offense + snap.defense).tolist(), strict=True))
    g, rest = schedule(capture, day)
    s, ahead = study.start(f, minutes, share, rating, g, day, True)
    pace, _, _ = study.so_far(g, day)
    edge = k.home + k.tired * rest[ahead]
    extra = k.team * (snap.team_offense + snap.team_defense) + k.record * pace
    s = replace(s, edge=edge, extra=extra)
    o = sim.simulate(s, k, draws, day.toordinal())
    # Only award candidates need a projected box score. Someone with a few minutes may have none.
    asked = np.flatnonzero(f["season"] >= awards.MINUTES)
    skills = heads.day_skills(season / "data", season / extension.PANEL_CACHE, darko, day,
                              extension.YEAR, [ids[i] for i in asked])  # fmt: skip
    ahead_ = {n: np.zeros(len(ids)) for n in (*outlook.COUNTS, *outlook.SHOTS)}
    for n, v in outlook.rates(skills).items():
        ahead_[n][asked] = v * minutes[asked] / 36
    return {
        "day": day.isoformat(), "draws": draws, "games_left": int(ahead.sum()),
        "teams": _teams(s, k, o), "awards": _awards(
            s, o, f, snap, held["awards"], db, ahead_,
            study.full_games(db, f, extension.YEAR, day, finalists(capture, day)),
        ),
    }  # fmt: skip


def _teams(s: sim.Season, k: sim.Settings, o: sim.Outcome) -> list[dict[str, Any]]:
    won, lost = np.zeros(30, dtype=int), np.zeros(30, dtype=int)
    for home, away, first in s.done:
        won[home if first else away] += 1
        lost[away if first else home] += 1
    everyone = np.ones((1, len(s.team), s.weeks + sim.PLAYOFF_WEEKS), dtype=bool)
    full = sim.strengths(s, k, everyone)[0]
    out = []
    for t, team in enumerate(sim.TEAMS):
        w = o.wins[:, t]
        low, high = int(np.min(w)), int(np.max(w))
        out.append({
            "team_id": team, "conference": ("East", "West")[sim.CONFERENCE[t]],
            "won": int(won[t]), "lost": int(lost[t]),
            "strength": round(float(full[t, 0]), 2),
            "wins": {"mean": round(float(w.mean()), 1),
                     **{f"p{q}": int(np.quantile(w, q / 100)) for q in (10, 50, 90)}},
            "win_spread": {"from": low, "chances": spread(w, low, high)},
            "seeds": spread(o.seed[:, t], 1, 15),
            "top_six": round(float((o.seed[:, t] <= 6).mean()), 4),
            "play_in": round(float(((o.seed[:, t] > 6) & (o.seed[:, t] <= 10)).mean()), 4),
            # playoffs, then each round won
            "reached": [round(float((o.reached[:, t] >= r).mean()), 4) for r in range(5)],
            "picks": spread(o.pick[:, t], 1, 16),
        })  # fmt: skip
    return out


def _awards(
    s: sim.Season, o: sim.Outcome, f: dict[str, FloatArray], snap: Any,
    weights: Mapping[str, Mapping[str, float]], db: Any,
    ahead: dict[str, FloatArray], counted: FloatArray,
) -> dict[str, Any]:  # fmt: skip
    first = {int(p): int(y) for p, y in db.execute(
        "SELECT player_id, min(season) FROM logs GROUP BY 1").fetchall()}  # fmt: skip
    r = study.race(f, snap, first, extension.YEAR, counted, ahead)
    left = o.games.astype(float)
    noise = np.random.default_rng((801, snap.cutoff)).normal(size=left.shape)
    out: dict[str, Any] = {}
    for a in awards.AWARDS:
        weight = np.array([weights[a][n] for n in awards.INPUTS[a]])
        limit = awards.needed(a, extension.YEAR)
        p = awards.forecast(
            a, weight, r["now"], r["ahead"], left, o.wins[:, s.team].astype(float),
            limit, noise, study.candidates(a, r),
        )  # fmt: skip
        enough = awards.eligible(r["now"], left, limit).mean(0)
        out[a] = [
            {"player_id": int(f["player_id"][i]), "chance": round(float(p[i]), 4),
             "games": int(counted[i]), "eligible": round(float(enough[i]), 3)}
            for i in np.argsort(-p)[:10] if p[i] >= SHOWN
        ]  # fmt: skip
    return out
