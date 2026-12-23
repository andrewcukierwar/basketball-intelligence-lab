"""How good are win totals and playoff and title odds from playing the season out? (#801)

``python -m bil.evaluation.m13_season --night DIR --output DIR``. ``--night`` is a finished nightly
folder: ``prepared.pkl`` has the live model's walk-forward ratings for every past date.

At four dates of 2016-17 to 2025-26 it builds the season as it was known that morning, fits the
simulator's settings on **earlier seasons only**, plays the season out and scores it. The rival
arm runs the same simulator with one number a team: its average margin so far. 2019-20 is left
out: it stopped in March.

2016-17 and 2017-18 only train. 2018-19 to 2022-23 made every choice; 2023-24 to 2025-26 are
``later``. **Experimental**, ``retrospective_exposed``.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
from numpy.typing import NDArray
from scipy import linalg  # type: ignore[import-untyped]
from scipy.optimize import minimize  # type: ignore[import-untyped]
from scipy.special import betaln  # type: ignore[import-untyped]

from bil.data import season_extension as extension
from bil.evaluation import m12_lines_rows as lr
from bil.evaluation import m12_live_season as live
from bil.evaluation import m13_outlook as outlook
from bil.evaluation.sub13_development import private_output, write
from bil.models import season_awards as awards
from bil.models import season_sim as sim
from bil.models.plus2 import darko
from bil.models.plus2.data import Players, load_possessions

FloatArray = NDArray[np.float64]
TAUGHT, FIRST, SCORED, LATER = 2013, 2016, 2018, 2023  # minutes, ratings, scores, held-out
STOPPED = 2019
PLAY_IN = 2020  # the first season of today's play-in; 2019-20 had a one-off version
DATES, MOVED = outlook.DATES, outlook.MOVED
#: ``ours``: rosters and ratings. "team" adds the rating model's own term for each team, "record"
#: the team's average margin so far. ``record`` alone is the rival. Both choices were made on
#: the likelihood of margins up to 2022-23.
ARMS = ("ours", "ours team", "ours record", "record")
CHOSEN, RIVAL = "ours record", "record"
DRAWS = 10000
#: Real winners, 2016-17 to 2025-26, by NBA player id. They are public record.
WINNERS = {
    "mvp": (201566, 201935, 203507, 203507, 203999, 203999, 203954, 203999, 1628983, 1628983),
    "dpoy": (203110, 203497, 203497, 203507, 203497, 203935, 1628991, 203497, 1630596, 1641705),
    "roy": (1627763, 1627732, 1629029, 1629630, 1630163, 1630567, 1631094, 1641705, 1642264, 1642843),
}  # fmt: skip


@dataclass(frozen=True)
class Case:
    """One season on one morning, and how it ended."""

    season: int
    place: int  # which of ``DATES``
    start: sim.Season  # ``edge`` and ``extra`` are filled in by ``ready``
    host: FloatArray  # 1 for a game at the home team's arena, 0 at a neutral one
    tired: FloatArray  # away team on a second night less home team
    margin: FloatArray  # real margins of the games left
    pace: FloatArray  # average margin of each team so far
    games: FloatArray  # and how many games
    team_term: FloatArray  # the rating model's own term for each team
    played: FloatArray  # real games of each player from here on, with this team or another
    due: FloatArray  # games left for the player's team
    final: dict[str, Any]
    names: NDArray[np.int64]  # player ids
    race: dict[str, Any]  # for the awards: ``season_awards.forecast``'s facts, and rookies


def schedule(folder: Path, season: int) -> dict[str, NDArray[Any]]:
    """Every game that counts, in order: day, teams as places, points, and the kind of game."""
    file = folder / f"raw/m12-sdv/nba_schedule_{season + 1}.parquet"
    with duckdb.connect() as db:
        found = db.execute(
            "SELECT game_id, CAST(game_date AS DATE) AS day, home_team_id AS home, "
            "away_team_id AS away, coalesce(home_pts, 0) AS hp, coalesce(away_pts, 0) AS ap, "
            "substr(game_id, 3, 1) AS kind FROM read_parquet(?) "
            "WHERE substr(game_id, 1, 3) IN ('002', '004', '005') ORDER BY day, game_id",
            [str(file)],
        ).fetchnumpy()
    out = {k: np.ma.filled(v) for k, v in found.items()}
    out["day"] = out["day"].astype("datetime64[D]")
    for side in ("home", "away"):
        out[side] = out[side].astype(np.int64) - sim.FIRST_TEAM
    return out


def tired(g: dict[str, NDArray[Any]]) -> FloatArray:
    """Away team on the second night of two, less the same for the home team."""
    last: dict[int, Any] = {}
    out = np.zeros(len(g["day"]))
    day = np.timedelta64(1, "D")
    for i, (d, h, a) in enumerate(zip(g["day"], g["home"], g["away"], strict=True)):
        out[i] = float(last.get(int(a)) == d - day) - float(last.get(int(h)) == d - day)
        last[int(h)] = last[int(a)] = d
    return out


def reached(g: dict[str, NDArray[Any]]) -> tuple[NDArray[np.int64], NDArray[np.int64]]:
    """Rounds won by every team in the real playoffs, and wins in the regular season."""
    out, wins = np.full(30, -1), np.zeros(30, dtype=np.int64)
    first = np.where(g["hp"] > g["ap"], g["home"], g["away"])
    regular = g["kind"] == "2"
    np.add.at(wins, first[regular], 1)
    for i in np.flatnonzero(g["kind"] == "4"):
        for t in (g["home"][i], g["away"][i]):
            out[t] = max(out[t], int(g["game_id"][i][7]) - 1)  # the eighth digit is the round
    last = np.flatnonzero(g["kind"] == "4")[-1]
    out[first[last]] = sim.ROUNDS
    return out, wins


def start(
    f: dict[str, FloatArray], minutes: FloatArray, share: FloatArray, rating: dict[int, float],
    g: dict[str, NDArray[Any]], cut: date, play_in: bool,
) -> tuple[sim.Season, NDArray[np.bool_]]:  # fmt: skip
    """The simulator's season for the morning of ``cut``, without its edges."""
    regular = g["kind"] == "2"
    before = g["day"] < np.datetime64(cut)
    ahead = regular & ~before
    past = regular & before
    week = (g["day"][ahead] - np.datetime64(cut)).astype(int) // 7
    order = f["team_id"].astype(np.int64) - sim.FIRST_TEAM
    known = np.array([rating.get(int(p), sim.SPARE) for p in f["player_id"]])
    return sim.Season(
        team=order, rating=known, minutes=minutes, share=share, out_now=f["streak"] > 0,
        extra=np.zeros(30),
        done=np.column_stack([g["home"][past], g["away"][past], g["hp"][past] > g["ap"][past]]),
        left=np.column_stack([week, g["home"][ahead], g["away"][ahead]]),
        edge=np.zeros(int(ahead.sum())), play_in=play_in,
    ), ahead  # fmt: skip


def so_far(g: dict[str, NDArray[Any]], cut: date) -> tuple[FloatArray, FloatArray]:
    """Each team's average margin, home edge aside, and games."""
    at = (g["kind"] == "2") & (g["day"] < np.datetime64(cut))
    gap = (g["hp"] - g["ap"])[at].astype(float)
    gap -= gap.mean()
    total, games = np.zeros(30), np.zeros(30)
    for side, sign in (("home", 1), ("away", -1)):
        np.add.at(total, g[side][at], sign * gap)
        np.add.at(games, g[side][at], 1)
    return total / np.maximum(games, 1), games


def regressions(rows: Sequence[dict[str, Any]]) -> dict[str, dict[str, FloatArray]]:
    """#799's two regressions, for regulars and for everyone else."""
    out = {}
    for who in ("regular", "spare"):
        picked = []
        for r in rows:
            m = r["regular"] if who == "regular" else ~r["regular"]
            picked.append(r | {k: r[k][m] for k in ("minutes", "share", "left")}
                          | {"real": {k: v[m] for k, v in r["real"].items()}})  # fmt: skip
        out[who] = outlook.coefficients(picked)
    return out


def expected(
    x: tuple[FloatArray, FloatArray], regular: NDArray[np.bool_],
    beta: dict[str, dict[str, FloatArray]],
) -> tuple[FloatArray, FloatArray]:  # fmt: skip
    m, s = np.zeros(len(regular)), np.zeros(len(regular))
    for who, at in (("regular", regular), ("spare", ~regular)):
        m[at], s[at] = outlook.clip(x[0][at] @ beta[who]["minutes"], x[1][at] @ beta[who]["share"])
    return m, s


def race(
    f: dict[str, FloatArray], snap: Any, first: dict[int, int], season: int,
    ahead: dict[str, FloatArray] | None = None,
) -> dict[str, Any]:  # fmt: skip
    """What the awards look at, for every player of ``f``. ``ahead`` is the projected box score."""
    games = np.maximum(f["games"], 1)
    now = {k: f[k] / games for k in (*outlook.COUNTS, *outlook.SHOTS)}
    at = {int(p): i for i, p in enumerate(snap.players)}
    ids = [int(p) for p in f["player_id"]]
    pick = [at.get(p, -1) for p in ids]
    offense, defense = (np.append(v, sim.SPARE / 2)[pick] for v in (snap.offense, snap.defense))
    out: dict[str, Any] = {
        "now": {"production": awards.production(now), "stops": awards.stops(now),
                "games": f["games"], "net": offense + defense, "defense": defense},
        "rookie": np.array([first[p] == season for p in ids]),
        "minutes": f["season"],
    }  # fmt: skip
    if ahead is not None:
        out["ahead"] = {"production": awards.production(ahead), "stops": awards.stops(ahead)}
    return out


def candidates(award: str, r: dict[str, Any]) -> NDArray[np.bool_]:
    good = np.asarray(r["minutes"] >= awards.MINUTES)
    return good & r["rookie"] if award == "roy" else good


def endings(
    db: Any, folder: Path, snapshots: Sequence[Any], cutoffs: NDArray[np.int64],
    first: dict[int, int], last: int,
) -> dict[int, dict[str, Any]]:  # fmt: skip
    """The awards' facts at the end of every regular season, and who won."""
    out = {}
    for year in range(FIRST, last + 1):
        g = schedule(folder, year)
        regular = g["kind"] == "2"
        end = date.fromisoformat(str(g["day"][regular].max())).toordinal() + 1
        f = outlook.facts(db, year, date.fromordinal(end))
        r = race(f, snapshots[int(np.searchsorted(cutoffs, end, side="right")) - 1], first, year)
        wins = np.bincount(np.where(g["hp"] > g["ap"], g["home"], g["away"])[regular], minlength=30)
        games = np.bincount(np.concatenate([g["home"][regular], g["away"][regular]]), minlength=30)
        team = f["team_id"].astype(np.int64) - sim.FIRST_TEAM
        ids = f["player_id"].astype(int).tolist()
        length = float(np.max(games))
        out[year] = {"length": length, "races": {
            a: ({**r["now"], "team_wins": (wins / games * awards.SEASON)[team]},
                candidates(a, r) & (f["games"] >= awards.needed(a, year, int(length))),
                ids.index(WINNERS[a][year - FIRST]))
            for a in awards.AWARDS
        }}  # fmt: skip
    return out


def cases(
    night: Path,
) -> tuple[list[Case], dict[int, dict[str, Any]], dict[str, dict[str, FloatArray]]]:
    """Every scored morning, the awards' season ends, and today's minutes regressions."""
    season = night / "season"
    data, last = season / "data", extension.YEAR - 1
    extension.register(season)
    db = outlook.load(data, last, TAUGHT - 1)
    prepared = live.load(night / "prepared.pkl")
    snapshots = [prepared.snapshots[c] for c in sorted(prepared.snapshots)]
    cutoffs = np.array([s.cutoff for s in snapshots])
    first = {int(p): int(y) for p, y in db.execute(
        "SELECT player_id, min(season) FROM logs GROUP BY 1").fetchall()}  # fmt: skip
    config = json.loads((night / "config.json").read_text())
    record = json.loads((Path(config["sealed"]["darko"]) / "results.json").read_text())
    players = Players(data, load_possessions(season / extension.PANEL_CACHE))
    seen = darko.observations(players)
    state = darko.Filter(
        seen, lr.saved_dynamics(record), darko.starting_state(players, seen), players.birth,
        darko.ageing_curves(seen, players.birth), 0,
    )  # fmt: skip
    base = lr.league_levels(players)
    rows: list[dict[str, Any]] = []
    out: list[Case] = []
    for year in range(TAUGHT, last + 1):
        made: list[dict[str, Any]] = []
        for place, (month, day) in enumerate(MOVED.get(year, DATES)):
            cut = date(year + (month < 9), month, day)
            f = outlook.facts(db, year, cut)
            real = outlook._fetch(db, outlook.FUTURE, year, cut)
            at = {int(p): i for i, p in enumerate(real["player_id"])}
            ids = f["player_id"].astype(int)
            truth = {k: np.array([v[at[p]] if p in at else 0.0 for p in ids])
                     for k, v in real.items()}  # fmt: skip
            left = {int(t): int(n) for t, n in db.execute(
                outlook.LEFT, {"season": year, "cut": cut}).fetchall()}  # fmt: skip
            x = outlook.inputs(f)
            made.append({
                "season": year, "place": place, "cut": cut, "facts": f, "real": truth,
                "minutes": x[0], "share": x[1],
                "regular": (f["season"] >= outlook.REGULAR) | (f["last8"] >= outlook.REGULAR),
                "left": np.array([left.get(int(t), 0) for t in f["team_id"]], dtype=float),
            })  # fmt: skip
        if year >= FIRST and year != STOPPED:
            g = schedule(data, year)
            rest = tired(g)
            beta = regressions(rows)
            for r in made:
                m, share = expected((r["minutes"], r["share"]), r["regular"], beta)
                snap = snapshots[
                    int(np.searchsorted(cutoffs, r["cut"].toordinal(), side="right")) - 1
                ]
                total = snap.offense + snap.defense
                rating = dict(zip(snap.players.tolist(), total.tolist(), strict=True))
                s, ahead = start(r["facts"], m, share, rating, g, r["cut"], year >= PLAY_IN)
                skill, _ = state.skills(r["cut"].toordinal())
                here = [players.index[int(p)] for p in r["facts"]["player_id"]]
                rate = outlook.rates(np.asarray(skill[here]) + base[year])
                ahead_ = {n: v * m / 36 for n, v in rate.items()}
                pace, games = so_far(g, r["cut"])
                rounds, wins = reached(g)
                out.append(Case(
                    year, r["place"], s, np.ones(int(ahead.sum())), rest[ahead],
                    (g["hp"] - g["ap"])[ahead].astype(float), pace, games,
                    snap.team_offense + snap.team_defense, r["real"]["games"], r["left"],
                    {"reached": rounds, "wins": wins, "playoffs": np.column_stack(
                        [g["home"], g["away"], g["hp"] - g["ap"]])[g["kind"] == "4"]}, r["facts"]["player_id"].astype(np.int64),
                    race(r["facts"], snap, first, year, ahead_),
                ))  # fmt: skip
        if year != STOPPED:
            rows += made
    return out, endings(db, data, snapshots, cutoffs, first, last), regressions(rows)


@dataclass(frozen=True)
class Design:
    """A case as a regression of the margins still to come."""

    x: FloatArray  # columns: arena, tired, strength, then what the arm adds
    y: FloatArray
    week: NDArray[np.int64]
    sides: FloatArray  # games x teams, 1 for home and -1 for away
    spread: FloatArray  # covariance of the margins from who will be missing, before scaling


UNIT = sim.Settings(1.0, 0.0, 0.0, 1.0, 0.0, 0.0, 1.0)


def streakiness(rows: Sequence[Case]) -> float:
    """Beta size of a player's share of the games left, by maximum likelihood."""
    k = np.concatenate([np.minimum(c.played, c.due) for c in rows])
    n = np.concatenate([c.due for c in rows])
    p = np.clip(np.concatenate([c.start.share for c in rows]), 0.02, 0.98)

    def loss(log_size: float) -> float:
        a, b = p * np.exp(log_size), (1 - p) * np.exp(log_size)
        return -float((betaln(a + k, b + n - k) - betaln(a, b)).sum())

    grid = np.linspace(-1.5, 4, 111)
    return float(np.exp(grid[int(np.argmin([loss(v) for v in grid]))]))


def design(c: Case, arm: str, streaky: float) -> Design:
    s = c.start
    sides = np.zeros((len(s.left), 30))
    at = np.arange(len(s.left))
    sides[at, s.left[:, 1]], sides[at, s.left[:, 2]] = 1, -1
    week = s.left[:, 0]
    record = sides @ c.pace
    if arm == "record":
        cols = [c.host, c.tired, sides @ (c.pace * c.games / (c.games + RECORD_GAMES))]
        spread = np.zeros((len(at), len(at)))
    else:
        rng = np.random.default_rng((801, c.season, c.place))
        k = replace(UNIT, streaky=streaky)
        draws = sim.strengths(s, k, sim.absences(s, k, 600, rng))[:, :, : s.weeks]
        mean = draws.mean(0)
        away = draws - mean
        cover = np.einsum("dtw,dtv->twv", away, away) / len(away)
        spread = np.zeros((len(at), len(at)))
        for t in range(30):
            spread += np.outer(sides[:, t], sides[:, t]) * cover[t][np.ix_(week, week)]
        level = mean[s.left[:, 1], week] - mean[s.left[:, 2], week]
        cols = [c.host, c.tired, level]
        if "team" in arm:
            cols.append(sides @ c.team_term)
        if "record" in arm:
            cols.append(record)
    return Design(np.column_stack(cols), c.margin, week, sides, spread)


RECORD_GAMES = 10.0  # games of an average team added to the rival's record


def likelihood(theta: FloatArray, rows: Sequence[Design]) -> tuple[float, FloatArray]:
    """Minus the log likelihood with the best coefficients, and those coefficients.

    ``theta`` holds the logs of the game, start and drift deviations, and the scale that carries
    who-is-missing into points.
    """
    game, begin, drift = np.exp(theta[:3])
    a = np.zeros((rows[0].x.shape[1],) * 2)
    b = np.zeros(len(a))
    total, square = 0.0, 0.0
    for d in rows:
        same = d.sides @ d.sides.T
        cover = same * (begin**2 + drift**2 * np.minimum.outer(d.week, d.week))
        cover = cover + theta[3] ** 2 * d.spread + game**2 * np.eye(len(d.y))
        low = linalg.cholesky(cover, lower=True, check_finite=False)
        z = linalg.solve_triangular(low, np.column_stack([d.x, d.y]), lower=True)
        a += z[:, :-1].T @ z[:, :-1]
        b += z[:, :-1].T @ z[:, -1]
        square += float(z[:, -1] @ z[:, -1])
        total += 2 * float(np.log(np.diag(low)).sum())
    beta = np.linalg.solve(a, b)
    return 0.5 * (total + square - float(b @ beta)), np.asarray(beta)


def fit(rows: Sequence[Case], arm: str, begin: FloatArray | None = None) -> dict[str, Any]:
    """Settings from the first and third date of every season in ``rows``."""
    streaky = streakiness(rows)
    made = [design(c, arm, streaky) for c in rows if c.place in (0, 2)]
    start_ = np.array([np.log(12.5), np.log(2.0), np.log(0.3), 1.0]) if begin is None else begin
    found = minimize(lambda t: likelihood(t, made)[0], start_, method="Nelder-Mead",
                     options={"xatol": 0.02, "fatol": 0.05, "maxiter": 160})  # fmt: skip
    beta = likelihood(found.x, made)[1]
    extra = dict(zip([w for w in ("team", "record") if w in arm and arm != "record"], beta[3:],
                     strict=True))  # fmt: skip
    k = sim.Settings(
        scale=float(beta[2]), home=float(beta[0]), tired=float(beta[1]),
        game=float(np.exp(found.x[0])), start=float(np.exp(found.x[1])),
        drift=float(np.exp(found.x[2])), streaky=streaky,
        **{a: float(b) for a, b in extra.items()},
    )  # fmt: skip
    games = sum(len(d.y) for d in made)
    return {"k": k, "theta": found.x, "loss": float(found.fun) / games}


def playoff_edges(rows: Sequence[Case], k: sim.Settings, arm: str) -> sim.Settings:
    """``k`` with the playoff scale and home edge of the real playoffs of ``rows``.

    About 80 games a year say little, so both start from what the regular season says: a scale of
    1 give or take 0.25, and the regular home edge give or take 1 point.
    """
    x, y = [], []
    for c in (c for c in rows if c.place == len(DATES) - 1):
        s, _ = ready(c, k, arm)
        rng = np.random.default_rng((801, c.season))
        level = sim.strengths(s, k, sim.absences(s, k, 600, rng))[:, :, s.weeks :].mean((0, 2))
        home, away, margin = c.final["playoffs"].T
        x.append(np.column_stack([level[home] - level[away], np.ones(len(home))]))
        y.append(margin.astype(float))
    a, b, prior = np.concatenate(x), np.concatenate(y), np.array([1.0, k.home])
    weight = np.diag([1 / 0.25**2, 1.0])
    noise = float((b - a @ prior).var())
    late = np.linalg.solve(a.T @ a / noise + weight, a.T @ b / noise + weight @ prior)
    return replace(k, late=float(late[0]), late_home=float(late[1]))


def ready(c: Case, k: sim.Settings, arm: str) -> tuple[sim.Season, sim.Settings]:
    """The simulator's inputs with every known edge in points."""
    edge = k.home * c.host + k.tired * c.tired
    if arm == "record":
        level = k.scale * c.pace * c.games / (c.games + RECORD_GAMES)
        nobody = replace(c.start, team=np.zeros(0, dtype=np.int64), rating=np.zeros(0),
                         minutes=np.zeros(0), share=np.zeros(0), out_now=np.zeros(0, dtype=bool))  # fmt: skip
        return replace(nobody, extra=level, edge=edge), k
    return replace(c.start, extra=k.team * c.team_term + k.record * c.pace, edge=edge), k


def crps(draws: NDArray[np.int64], truth: FloatArray) -> FloatArray:
    """Of each column of ``draws``."""
    ordered = np.sort(draws, axis=0).astype(float)
    n = len(ordered)
    weight = (2 * np.arange(1, n + 1) - n - 1) / n**2
    return np.asarray(np.abs(draws - truth).mean(0) - weight @ ordered)


def score(c: Case, o: sim.Outcome) -> dict[str, Any]:
    wins, real = c.final["wins"].astype(float), c.final["reached"]
    low, high = np.quantile(o.wins, [0.1, 0.9], axis=0)
    chance = np.stack([(o.reached >= r).mean(0) for r in range(sim.ROUNDS + 1)])
    happened = np.stack([real >= r for r in range(sim.ROUNDS + 1)])
    title = (chance[-1] * len(o.wins) + 1 / 30) / (len(o.wins) + 1)
    return {
        "season": c.season, "place": c.place, "error": (o.wins.mean(0) - wins).tolist(),
        "crps": crps(o.wins, wins).tolist(), "inside": ((wins >= low) & (wins <= high)).tolist(),
        "chance": chance.tolist(), "happened": happened.tolist(),
        "title_loss": -float(np.log(title[int(np.argmax(real))])),
    }  # fmt: skip


def summary(rows: Sequence[dict[str, Any]]) -> dict[str, float]:
    def pool(name: str) -> FloatArray:
        return np.concatenate([np.asarray(r[name], dtype=float) for r in rows])

    p = np.stack([np.array(r["chance"]) for r in rows])
    y = np.stack([np.array(r["happened"]) for r in rows]).astype(float)
    q = np.clip(p, 1e-3, 1 - 1e-3)
    loss = -(y * np.log(q) + (1 - y) * np.log(1 - q))
    out = {
        "win_rmse": float(np.sqrt((pool("error") ** 2).mean())), "win_crps": float(pool("crps").mean()),
        "win_80": float(pool("inside").mean()), "title_loss": float(np.mean([r["title_loss"] for r in rows])),
    }  # fmt: skip
    for r, name in enumerate(("playoffs", "second_round", "third_round", "finals", "title")):
        out[f"{name}_brier"] = float(((p[:, r] - y[:, r]) ** 2).mean())
        out[f"{name}_log_loss"] = float(loss[:, r].mean())
    return out


def evaluate(all_cases: Sequence[Case], arms: Sequence[str], draws: int) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for arm in arms:
        cards, saved, begin = [], {}, None
        for year in sorted({c.season for c in all_cases if c.season >= SCORED}):
            past = [c for c in all_cases if c.season < year]
            made = fit(past, arm, begin)
            begin = made["theta"]
            made["k"] = playoff_edges(past, made["k"], arm)
            saved[year] = made["k"].saved() | {"loss": made["loss"]}
            for c in (c for c in all_cases if c.season == year):
                s, k = ready(c, made["k"], arm)
                cards.append(score(c, sim.simulate(s, k, draws, 10 * year + c.place)))
        parts = {"development": [r for r in cards if r["season"] < LATER],
                 "later": [r for r in cards if r["season"] >= LATER]}  # fmt: skip
        out[arm] = {"settings": saved, "cards": cards,
                    "scores": {n: summary(r) for n, r in parts.items() if r}}  # fmt: skip
        for n, r in out[arm]["scores"].items():
            print(arm, n, " ".join(f"{a}={b:.4f}" for a, b in r.items()), flush=True)
    return out


def award_cards(
    c: Case, o: sim.Outcome, weights: dict[str, FloatArray], ends: dict[int, dict[str, Any]]
) -> dict[str, Any]:
    """Chance given to the real winner, and to whoever led on the day's facts."""
    length = ends[c.season]["length"]
    wins = o.wins[:, c.start.team] * awards.SEASON / length
    noise = np.random.default_rng((801, c.season, c.place)).normal(size=o.share.shape)
    out = {}
    for a in awards.AWARDS:
        allowed = candidates(a, c.race)
        limit = awards.needed(a, c.season, int(length))
        p = awards.forecast(
            a, weights[a], c.race["now"], c.race["ahead"], o.share * c.due, wins, limit, noise,
            allowed,
        )  # fmt: skip
        names = c.names.tolist()
        winner = WINNERS[a][c.season - FIRST]
        # The rival: the same votes on today's facts, as if the season ended now.
        today = awards.points(a, {**c.race["now"], "team_wins": wins.mean(0)}, weights[a])
        simple = awards.shares(today, allowed & (c.start.share > 0.3))
        at = names.index(winner) if winner in names else -1
        out[a] = {
            "ours": float(p[at]) if at >= 0 else 0.0,
            "today": float(simple[at]) if at >= 0 else 0.0,
            "rank": int((p > p[at]).sum()) + 1 if at >= 0 else 99,
            "top": [(names[int(i)], round(float(p[i]), 3)) for i in np.argsort(-p)[:3]],
        }  # fmt: skip
    return out


def award_weights(ends: dict[int, dict[str, Any]], leave: int | None) -> dict[str, FloatArray]:
    """Fitted on every season but ``leave``: ten seasons are too few to look only backwards."""
    return {
        a: awards.fit(a, [e["races"][a] for y, e in ends.items() if y != leave])
        for a in awards.AWARDS
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--night", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--draws", type=int, default=DRAWS)
    a = parser.parse_args()
    private_output(a.output)
    made, ends, beta = cases(a.night)
    found = evaluate(made, ARMS, a.draws)
    races: list[dict[str, Any]] = []
    for c in (c for c in made if c.season >= SCORED):
        k = sim.Settings.of(found[CHOSEN]["settings"][c.season])
        o = sim.simulate(ready(c, k, CHOSEN)[0], k, a.draws, 10 * c.season + c.place)
        races.append({"season": c.season, "place": c.place}
                     | award_cards(c, o, award_weights(ends, c.season), ends))  # fmt: skip
    for name in awards.AWARDS:
        for arm in ("ours", "today"):
            loss = -np.log(np.maximum([r[name][arm] for r in races], 1 / 300))
            print(name, arm, [round(float(np.mean([v for v, r in zip(loss, races, strict=True)
                                                   if r["place"] == p])), 3) for p in range(4)])  # fmt: skip
    last = fit(made, CHOSEN)
    final = playoff_edges(made, last["k"], CHOSEN)
    a.output.mkdir(parents=True)
    write(a.output / "results.json", {
        "dates": [list(d) for d in DATES], "draws": a.draws, "arms": found, "awards": races,
    })  # fmt: skip
    write(a.output / "season.json", {
        "about": "Fitted by bil.evaluation.m13_season on finished seasons (#801).",
        "seasons": [FIRST, extension.YEAR - 1], "settings": final.saved(),
        "columns": {"minutes": list(outlook.MINUTES), "share": list(outlook.SHARE)},
        "players": {w: {n: v.tolist() for n, v in b.items()} for w, b in beta.items()},
        "awards": {n: dict(zip(awards.INPUTS[n], w.tolist(), strict=True))
                   for n, w in award_weights(ends, None).items()},
    })  # fmt: skip


if __name__ == "__main__":
    main()
