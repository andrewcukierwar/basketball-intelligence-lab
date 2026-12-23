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
from bil.evaluation import m12_impact_horizons as horizons
from bil.evaluation import m13_outlook as outlook
from bil.evaluation import m13_season as study
from bil.evaluation.m12_skill_horizons import age_curve
from bil.live import heads
from bil.live.outlook import teams as rosters
from bil.models import season_awards as awards
from bil.models import season_sim as sim
from bil.site import library

FloatArray = NDArray[np.float64]
SETTINGS = Path(__file__).with_name("season.json")
POSSESSIONS = 2.06  # a team's, a minute
FIRST_LOGS = 2010  # a rookie has no game since then
VALUES = Path(__file__).with_name("values.json")  # fitted by bil.evaluation.m13_values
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
) -> tuple[dict[str, Any], dict[str, Any]]:
    """The season page's numbers, and what ``bil.site.roster`` needs.

    ``snap`` holds the ratings before today's games.
    """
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
    page = {
        "day": day.isoformat(), "draws": draws, "games_left": int(ahead.sum()),
        "teams": _teams(s, k, o), "awards": _awards(
            s, o, f, snap, held["awards"], db, ahead_,
            study.full_games(db, f, extension.YEAR, day, finalists(capture, day)),
        ),
    }  # fmt: skip
    dates = np.datetime_as_string(g["day"][ahead]).tolist()
    known = g["game_id"][ahead] != "unknown"
    late = [d if ok else None for d, ok in zip(dates, known, strict=True)]
    return page, {"day": day.isoformat(), **_roster(s, k, late, f, snap, db, born, capture)}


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


def _roster(
    s: sim.Season, k: sim.Settings, dates: list[str | None], f: dict[str, FloatArray], snap: Any,
    db: Any, born: dict[int, float], capture: Path,
) -> dict[str, Any]:  # fmt: skip
    """Every player's worth now and up to five seasons ahead, and the games left."""
    fitted = json.loads(VALUES.read_text())
    if fitted["last_season"] != extension.YEAR - 1:
        raise ValueError("values.json was not fitted on the last finished season")
    everyone = np.ones((1, len(s.team), s.weeks + sim.PLAYOFF_WEEKS), dtype=bool)
    usual = replace(s, minutes=s.minutes * s.share)  # expected minutes, absences included
    level = sim.strengths(usual, k, everyone)[0, :, 0]
    # What one game's margin varies by, with the doubt about both teams
    week = s.left[:, 0]
    spread = np.sqrt(k.game**2 + 2 * (k.start**2 + week * k.drift**2))
    edge = level[s.left[:, 1]] - level[s.left[:, 2]] + s.edge
    ids = f["player_id"].astype(np.int64)
    at = np.searchsorted(snap.players, ids)
    rated = snap.players[np.minimum(at, len(snap.players) - 1)] == ids
    ids, at, here = ids[rated], at[rated], np.flatnonzero(rated)
    now = np.column_stack([snap.offense[at], snap.defense[at]])
    # Offence's variance, defence's, and twice their covariance
    doubt = np.sqrt(np.maximum(snap.spread[at, 0] + snap.spread[at, 1] + 2 * snap.spread[at, 2], 0))
    recent = _recent(db, ids)
    share = recent / (recent + horizons.VETERAN)
    birth = np.array([born.get(int(p), np.nan) for p in ids])
    group = np.where(recent >= horizons.VETERAN, 0, 1)
    played = (s.minutes * s.share)[here]
    today = (now * played[:, None]).sum(0) / played.sum()
    nets, sds = [now.sum(1)], [doubt]
    sides = [now]
    for h in horizons.HORIZONS:
        beta = np.array(fitted["horizons"][str(h)]["beta"]).reshape(2, -1)
        sd = np.array(fitted["horizons"][str(h)]["sd"]).reshape(2, 3)
        curve = age_curve(birth, extension.YEAR + h)
        one = np.ones(len(ids))
        moved = [
            now[:, i] + np.column_stack([now[:, i] / 3, one, 0 * one, *curve.T,
                                         now[:, i] / 3 * share, share]) @ beta[i]
            for i in (0, 1)
        ]  # fmt: skip
        # Ratings only mean something against the league, whose average moves with the horizon.
        away = today - np.array(fitted["horizons"][str(h)]["level"])
        sides.append(np.column_stack(moved) + away)
        nets.append(sides[-1].sum(1))
        sds.append(np.sqrt(sd[0][group] ** 2 + sd[1][group] ** 2))
    with duckdb.connect() as con:
        served = dict(con.execute(
            "SELECT player_id, any_value(CASE WHEN exp = 'R' THEN 0 ELSE TRY_CAST(exp AS INTEGER) END) "
            "FROM read_parquet(?) GROUP BY 1", [str(capture / "rosters.parquet")]).fetchall())  # fmt: skip
    return {
        "spare": sim.SPARE, "move": fitted["move"], "move_sd": fitted["move_sd"],
        "win_per_point": 1 / (k.game**2 + 2 * k.start**2) ** 0.5 / (2 * np.pi) ** 0.5,
        "picks": fitted["picks"],
        "players": [
            {"id": int(ids[i]), "team": int(s.team[j]), "minutes": round(float(s.minutes[j]), 1),
             "share": round(float(s.share[j]), 3), "experience": int(served.get(int(ids[i])) or 0),
             "offense": [round(float(v[i, 0]), 2) for v in sides],
             "defense": [round(float(v[i, 1]), 2) for v in sides],
             "net": [round(float(v[i]), 2) for v in nets], "sd": [round(float(v[i]), 2) for v in sds]}
            for i, j in enumerate(here)
        ],
        "games": [
            {"date": d, "home": int(h), "away": int(a), "edge": round(float(e), 2),
             "spread": round(float(w), 2)}
            for d, (_, h, a), e, w in zip(dates, s.left, edge, spread, strict=True)
        ],
    }  # fmt: skip


def _recent(db: Any, ids: NDArray[np.int64]) -> FloatArray:
    """#793's exposure: possessions with older seasons halved, taken from minutes."""
    found = dict(db.execute(
        "SELECT player_id, sum(m * pow(0.5, ? - season)) FROM logs GROUP BY 1", [extension.YEAR]
    ).fetchall())  # fmt: skip
    return np.array([found.get(int(p), 0.0) for p in ids]) * POSSESSIONS
