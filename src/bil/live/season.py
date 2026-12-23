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

FloatArray = NDArray[np.float64]
SETTINGS = Path(__file__).with_name("season.json")
SHOWN = 0.005  # smallest award chance to publish


def schedule(capture: Path, day: date) -> dict[str, NDArray[Any]]:
    """The regular season as ``m13_season.schedule`` gives past ones.

    A game of an earlier day without a score was postponed. It is played in the first week.
    """
    with duckdb.connect() as db:
        found = db.execute(
            "SELECT game_id, CAST(game_date AS DATE) AS day, home_team_id AS home, "
            "away_team_id AS away, coalesce(home_pts, 0) AS hp, coalesce(away_pts, 0) AS ap, "
            "'2' AS kind FROM read_parquet(?) WHERE game_id LIKE '002%' ORDER BY day, game_id",
            [str(capture / "schedule.parquet")],
        ).fetchnumpy()
    g: dict[str, NDArray[Any]] = {k: np.ma.filled(v) for k, v in found.items()}
    g["day"] = g["day"].astype("datetime64[D]")
    for side in ("home", "away"):
        g[side] = g[side].astype(np.int64) - sim.FIRST_TEAM
    today = np.datetime64(day)
    g["day"] = np.where((g["day"] < today) & (g["hp"] == g["ap"]), today, g["day"])
    games = np.bincount(np.concatenate([g["home"], g["away"]]), minlength=30)
    if len(games) != 30 or (games != awards.SEASON).any():
        raise ValueError("the schedule is not 82 games for each of 30 teams")
    return g


def spread(values: NDArray[np.int64], low: int, high: int) -> list[float]:
    """The chance of every whole number from ``low`` to ``high``."""
    return [round(float((values == v).mean()), 4) for v in range(low, high + 1)]


def build(
    season: Path, capture: Path, darko: Path, snap: Any, day: date, draws: int = study.DRAWS
) -> dict[str, Any]:
    """The page's numbers. ``snap`` holds the ratings before today's games."""
    held: Mapping[str, Any] = json.loads(SETTINGS.read_text())
    if held["columns"] != {"minutes": list(outlook.MINUTES), "share": list(outlook.SHARE)}:
        raise ValueError("season.json was fitted on other columns")
    if snap.cutoff != day.toordinal():
        raise ValueError("the ratings are not today's")
    k = sim.Settings.of(held["settings"])
    beta = {w: {n: np.array(v) for n, v in b.items()} for w, b in held["players"].items()}
    db = outlook.load(season / "data", extension.YEAR, 2012)
    f = outlook.facts(db, extension.YEAR, day)
    now = rosters(capture)
    on = np.array([int(p) in now for p in f["player_id"]])  # waived players help nobody
    f = {n: v[on] for n, v in f.items()}
    ids = f["player_id"].astype(int).tolist()
    f["team_id"] = np.array([now[p] for p in ids], dtype=np.float64)
    regular = (f["season"] >= outlook.REGULAR) | (f["last8"] >= outlook.REGULAR)
    minutes, share = study.expected(outlook.inputs(f), regular, beta)
    rating = dict(zip(snap.players.tolist(), (snap.offense + snap.defense).tolist(), strict=True))
    g = schedule(capture, day)
    s, ahead = study.start(f, minutes, share, rating, g, day, True)
    pace, _ = study.so_far(g, day)
    edge = k.home + k.tired * study.tired(g)[ahead]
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
        "teams": _teams(s, k, o), "awards": _awards(s, o, f, snap, held["awards"], db, ahead_),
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
    ahead: dict[str, FloatArray],
) -> dict[str, Any]:  # fmt: skip
    first = {int(p): int(y) for p, y in db.execute(
        "SELECT player_id, min(season) FROM logs GROUP BY 1").fetchall()}  # fmt: skip
    r = study.race(f, snap, first, extension.YEAR, ahead)
    left = np.bincount(s.left[:, 1:].ravel(), minlength=30)[s.team]
    noise = np.random.default_rng((801, snap.cutoff)).normal(size=o.share.shape)
    out: dict[str, Any] = {}
    for a in awards.AWARDS:
        weight = np.array([weights[a][n] for n in awards.INPUTS[a]])
        limit = awards.needed(a, extension.YEAR)
        p = awards.forecast(
            a, weight, r["now"], r["ahead"], o.share * left, o.wins[:, s.team].astype(float),
            limit, noise, study.candidates(a, r),
        )  # fmt: skip
        enough = (r["now"]["games"] + np.rint(o.share * left) >= limit).mean(0)
        out[a] = [
            {"player_id": int(f["player_id"][i]), "chance": round(float(p[i]), 4),
             "games": int(f["games"][i]), "eligible": round(float(enough[i]), 3)}
            for i in np.argsort(-p)[:10] if p[i] >= SHOWN
        ]  # fmt: skip
    return out
