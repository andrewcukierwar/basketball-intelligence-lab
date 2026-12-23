"""How good are win totals and playoff and title odds from playing the season out? (#801)

``python -m bil.evaluation.m13_season --night DIR --output DIR``. ``--night`` is a finished nightly
folder: ``prepared.pkl`` has the live model's walk-forward ratings for every past date.

At four dates of 2016-17 to 2025-26 it builds the season as it was known that morning, fits the
simulator's settings on **earlier seasons only**, plays the season out and scores it. The rival
arm runs the same simulator with one number a team: its average margin so far. 2019-20 is left
out: it stopped in March.

2016-17 and 2017-18 only train. 2018-19 to 2022-23 chose what strength is made of; 2023-24 to
2025-26 are ``later``. The separate playoff scale was added after a look at all seasons.

What a morning could not know about the schedule is taken away. Games that depended on the Cup's
group stage become games against random teams (``CUP``). The first two dates of 2020-21 are not
scored, because the second half of that schedule was not out yet (``UNKNOWN``). **Experimental**, ``retrospective_exposed``.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Iterable, Sequence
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
from bil.evaluation.m12_skill_horizons import age_curve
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
CUP = 1200  # since 2023-24, game numbers above this wait for the Cup's group stage
CUP_KNOWN = (12, 10)  # by then those games had teams
UNKNOWN = {(2020, 0), (2020, 1)}
#: ``ours``: rosters and ratings. "team" adds the rating model's own term for each team, "record"
#: the team's average margin so far. ``record`` alone is the rival. Both choices were made on
#: the likelihood of margins up to 2022-23.
ARMS = ("ours", "ours team", "ours record", "record")
CHOSEN, RIVAL = "ours record", "record"
DRAWS = 10000
FLOOR = 1e-6  # the smallest chance the award scores can tell from zero
DURABLE = ("three_seasons", "young", "prime", "old", "old_squared")  # #793's, see ``durable``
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
    weekly: FloatArray  # and as a share of the team's games in each week, NaN if it had none
    due: FloatArray  # games left for the player's team
    final: dict[str, Any]
    today: dict[str, FloatArray]  # each team's share of games won
    names: NDArray[np.int64]  # player ids
    race: dict[str, Any]  # for the awards: ``season_awards.forecast``'s facts, and rookies
    hidden: NDArray[np.bool_]  # games left whose teams were not known yet
    usual: FloatArray  # share of games from #799's inputs alone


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


def hidden(g: dict[str, NDArray[Any]], season: int, cut: date) -> NDArray[np.bool_]:
    """Games whose teams nobody knew yet on the morning of ``cut``."""
    if season < 2023 or cut >= date(season, *CUP_KNOWN):
        return np.zeros(len(g["day"]), dtype=bool)
    return np.array([k == "2" and int(i[-5:]) > CUP
                     for k, i in zip(g["kind"], g["game_id"], strict=True)])  # fmt: skip


def finalists(folder: Path, season: int, cut: date) -> tuple[int, ...]:
    """The two teams of a Cup final played before ``cut``: it counts for awards only."""
    file = folder / f"raw/m12-sdv/nba_schedule_{season + 1}.parquet"
    with duckdb.connect() as db:
        found = db.execute(
            "SELECT home_team_id, away_team_id FROM read_parquet(?) WHERE game_id LIKE '006%' "
            "AND CAST(game_date AS DATE) < ? AND home_pts > 0", [str(file), cut],
        ).fetchall()  # fmt: skip
    return tuple(int(t) for r in found for t in r)


def durable(db: Any, f: dict[str, FloatArray], birth: dict[int, float], season: int) -> FloatArray:
    """#793's inputs for games played: three past seasons and age, beside ``outlook.SHARE``."""
    past = {(int(p), int(y)): n / 82 for p, y, n in db.execute(
        "SELECT player_id, season, count(*) FROM logs WHERE season BETWEEN ? AND ? GROUP BY ALL",
        [season - 3, season - 1]).fetchall()}  # fmt: skip
    ids = [int(p) for p in f["player_id"]]
    weight, total = np.zeros(len(ids)), np.zeros(len(ids))
    for back, w in ((1, 1.0), (2, 0.6), (3, 0.36)):
        seen = np.array([any((p, season - b) in past for b in range(back, 4)) for p in ids])
        weight += w * seen
        total += w * np.array([min(past.get((p, season - back), 0.0), 1.0) for p in ids])
    curve = age_curve(np.array([birth.get(p, np.nan) for p in ids]), season)
    return np.column_stack([total / np.maximum(weight, 1e-9), curve, curve[:, 2] ** 2])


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


def so_far(g: dict[str, NDArray[Any]], cut: date) -> tuple[FloatArray, FloatArray, FloatArray]:
    """Each team's average margin, home edge aside, its games, and the share it won."""
    at = (g["kind"] == "2") & (g["day"] < np.datetime64(cut))
    gap = (g["hp"] - g["ap"])[at].astype(float)
    first = gap > 0
    gap -= gap.mean()
    total, games, won = np.zeros(30), np.zeros(30), np.zeros(30)
    for side, sign in (("home", 1), ("away", -1)):
        np.add.at(total, g[side][at], sign * gap)
        np.add.at(games, g[side][at], 1)
        np.add.at(won, g[side][at], first == (side == "home"))
    return total / np.maximum(games, 1), games, won / np.maximum(games, 1)


def weekly(
    db: Any, g: dict[str, NDArray[Any]], f: dict[str, FloatArray], season: int, cut: date
) -> FloatArray:  # fmt: skip
    """Players x weeks from ``cut``: games played over the team's games."""
    ahead = (g["kind"] == "2") & (g["day"] >= np.datetime64(cut))
    week = (g["day"][ahead] - np.datetime64(cut)).astype(int) // 7
    due = np.zeros((30, int(np.max(week)) + 1))
    for side in ("home", "away"):
        np.add.at(due, (g[side][ahead], week), 1)
    at = {int(p): i for i, p in enumerate(f["player_id"])}
    out = np.zeros((len(at), due.shape[1]))
    for p, w, n in db.execute(
        "SELECT player_id, date_diff('day', ?::DATE, day) // 7, count(*) FROM logs "
        "WHERE season = ? AND day >= ? GROUP BY ALL", [cut, season, cut]).fetchall():  # fmt: skip
        if int(p) in at and w < out.shape[1]:
            out[at[int(p)], int(w)] = n
    of = due[f["team_id"].astype(np.int64) - sim.FIRST_TEAM]
    return np.asarray(np.where(of > 0, np.minimum(out / np.maximum(of, 1), 1), np.nan))


def full_games(
    db: Any, f: dict[str, FloatArray], season: int, cut: date, finals: Sequence[int]
) -> FloatArray:  # fmt: skip
    """Games so far that count for the 65-game rule: 20 minutes, or 15 at most twice.

    The Cup final counts too. The box scores here leave it out, so everyone on its two teams who
    has played gets one game for it.
    """
    found = {int(p): (a, b) for p, a, b in db.execute(
        "SELECT player_id, count(*) FILTER (m >= 20), count(*) FILTER (m >= 15 AND m < 20) "
        "FROM logs WHERE season = ? AND day < ? GROUP BY 1", [season, cut]).fetchall()}  # fmt: skip
    extra = np.isin(f["team_id"], list(finals)).astype(float)
    games = [found[int(p)][0] + min(found[int(p)][1], 2) for p in f["player_id"]]
    return np.asarray(np.array(games, dtype=float) + extra)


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
    counted: FloatArray, ahead: dict[str, FloatArray] | None = None,
) -> dict[str, Any]:  # fmt: skip
    """What the awards look at, for every player of ``f``. ``counted`` are the games that count for
    the 65-game rule and ``ahead`` is the projected box score."""
    games = np.maximum(f["games"], 1)
    now = {k: f[k] / games for k in (*outlook.COUNTS, *outlook.SHOTS)}
    at = {int(p): i for i, p in enumerate(snap.players)}
    ids = [int(p) for p in f["player_id"]]
    pick = [at.get(p, -1) for p in ids]
    offense, defense = (np.append(v, sim.SPARE / 2)[pick] for v in (snap.offense, snap.defense))
    out: dict[str, Any] = {
        "now": {"production": awards.production(now), "stops": awards.stops(now),
                "games": f["games"], "counted": counted, "net": offense + defense, "defense": defense},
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
        day = date.fromordinal(end)
        counted = full_games(db, f, year, day, finalists(folder, year, day))
        snap = snapshots[int(np.searchsorted(cutoffs, end, side="right")) - 1]
        r = race(f, snap, first, year, counted)
        wins = np.bincount(np.where(g["hp"] > g["ap"], g["home"], g["away"])[regular], minlength=30)
        games = np.bincount(np.concatenate([g["home"][regular], g["away"][regular]]), minlength=30)
        team = f["team_id"].astype(np.int64) - sim.FIRST_TEAM
        ids = f["player_id"].astype(int).tolist()
        length = float(np.max(games))
        out[year] = {"length": length, "races": {
            a: ({**r["now"], "team_wins": (wins / games * awards.SEASON)[team]},
                candidates(a, r)
                & (r["now"]["counted"] >= awards.needed(a, year, int(length))),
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
    db = outlook.load(data, last, TAUGHT - 3)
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
    birth = dict(zip(players.ids.tolist(), players.birth.tolist(), strict=True))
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
                "minutes": x[0], "share": np.hstack([x[1], durable(db, f, birth, year)]),
                "regular": (f["season"] >= outlook.REGULAR) | (f["last8"] >= outlook.REGULAR),
                "left": np.array([left.get(int(t), 0) for t in f["team_id"]], dtype=float),
            })  # fmt: skip
        if year >= FIRST and year != STOPPED:
            g = schedule(data, year)
            rest = tired(g)
            beta = regressions(rows)
            plain = regressions([r | {"share": r["share"][:, : len(outlook.SHARE)]} for r in rows])
            for r in made:
                m, share = expected((r["minutes"], r["share"]), r["regular"], beta)
                snap = snapshots[
                    int(np.searchsorted(cutoffs, r["cut"].toordinal(), side="right")) - 1
                ]
                total = snap.offense + snap.defense
                rating = dict(zip(snap.players.tolist(), total.tolist(), strict=True))
                s, ahead = start(r["facts"], m, share, rating, g, r["cut"], year >= PLAY_IN)
                usual = expected(
                    (r["minutes"], r["share"][:, : len(outlook.SHARE)]), r["regular"], plain
                )[1]
                skill, _ = state.skills(r["cut"].toordinal())
                here = [players.index[int(p)] for p in r["facts"]["player_id"]]
                rate = outlook.rates(np.asarray(skill[here]) + base[year])
                ahead_ = {n: v * m / 36 for n, v in rate.items()}
                pace, games, won = so_far(g, r["cut"])
                rounds, wins = reached(g)
                out.append(Case(
                    year, r["place"], s, np.ones(int(ahead.sum())), rest[ahead],
                    (g["hp"] - g["ap"])[ahead].astype(float), pace, games,
                    snap.team_offense + snap.team_defense, r["real"]["games"],
                    weekly(db, g, r["facts"], year, r["cut"]), r["left"],
                    {"reached": rounds, "wins": wins, "playoffs": np.column_stack(
                        [g["home"], g["away"], g["hp"] - g["ap"]])[g["kind"] == "4"]}, {"won": won},
                    r["facts"]["player_id"].astype(np.int64),
                    race(r["facts"], snap, first, year,
                         full_games(db, r["facts"], year, r["cut"], finalists(data, year, r["cut"])),
                         ahead_),
                    hidden(g, year, r["cut"])[ahead], usual,
                ))  # fmt: skip
        if year != STOPPED:
            rows += made
    return out, endings(db, data, snapshots, cutoffs, first, last), regressions(rows)


@dataclass(frozen=True)
class Design:
    """A case as a regression of the margins still to come."""

    x: FloatArray  # columns: arena, tired, then what the arm adds
    level: FloatArray  # expected gap in player strength, unscaled
    y: FloatArray
    week: NDArray[np.int64]
    sides: FloatArray  # games x teams, 1 for home and -1 for away
    spread: FloatArray  # covariance of the margins from who will be missing, before scaling


UNIT = sim.Settings(1.0, 0.0, 0.0, 1.0, 0.0, 0.0, 1.0, 0.5)


def persistence(rows: Sequence[Case]) -> tuple[float, float]:
    """``streaky`` and ``lasting`` from how weeks of one player resemble each other.

    With ``p`` the forecast share, the average of ``(a - p)(b - p) / p(1 - p)`` over weeks ``m``
    apart should be ``c + (1 - c) * lasting ** m``: ``c`` never fades, so it is the scatter of the
    long-run share, ``1 / (streaky + 1)``. Games missed for a night or two add noise only at 0.
    """
    top, count = np.zeros(13), np.zeros(13)
    for c in rows:
        good = (c.start.share > 0.05) & (c.start.share < 0.95) & (c.start.minutes >= 12)
        p = c.start.share[good][:, None]
        a = (c.weekly[good] - p) / np.sqrt(p * (1 - p))
        for m in range(1, 13):
            both = a[:, m:] * a[:, :-m]
            top[m] += np.nansum(both)
            count[m] += np.isfinite(both).sum()
    alike, apart = top[1:] / count[1:], np.arange(1, 13)
    best = (np.inf, 0.0, 0.0)
    for lasting in np.linspace(0.3, 0.98, 69).tolist():
        fade = lasting**apart
        steady = float(((alike - fade) * (1 - fade)).sum() / ((1 - fade) ** 2).sum())
        steady = min(max(steady, 0.02), 0.9)
        miss = float(((steady + (1 - steady) * fade - alike) ** 2).sum())
        best = min(best, (miss, steady, lasting))
    return 1 / best[1] - 1, best[2]


def games_loss(rows: Sequence[Case], shares: Sequence[FloatArray]) -> float:
    """Average minus log likelihood of the games played, at the best scatter for ``shares``."""
    k = np.concatenate([np.minimum(c.played, c.due) for c in rows])
    n = np.concatenate([c.due for c in rows])
    p = np.clip(np.concatenate(list(shares)), 0.02, 0.98)
    sizes = np.exp(np.linspace(-1.5, 4, 56))
    return min(
        -float((betaln(p * z + k, (1 - p) * z + n - k) - betaln(p * z, (1 - p) * z)).mean())
        for z in sizes
    )


def design(c: Case, arm: str, lasting: tuple[float, float]) -> Design:
    s = c.start
    sides = np.zeros((len(s.left), 30))
    at = np.arange(len(s.left))
    sides[at, s.left[:, 1]], sides[at, s.left[:, 2]] = 1, -1
    week = s.left[:, 0]
    record = sides @ c.pace
    if arm == "record":
        cols = [c.host, c.tired]
        level = sides @ (c.pace * c.games / (c.games + RECORD_GAMES))
        spread = np.zeros((len(at), len(at)))
    else:
        rng = np.random.default_rng((801, c.season, c.place))
        k = replace(UNIT, streaky=lasting[0], lasting=lasting[1])
        draws = sim.strengths(s, k, sim.absences(s, k, 600, rng))[:, :, : s.weeks]
        mean = draws.mean(0)
        away = draws - mean
        cover = np.einsum("dtw,dtv->twv", away, away) / len(away)
        spread = np.zeros((len(at), len(at)))
        for t in range(30):
            spread += np.outer(sides[:, t], sides[:, t]) * cover[t][np.ix_(week, week)]
        level = mean[s.left[:, 1], week] - mean[s.left[:, 2], week]
        cols = [c.host, c.tired]
        if "team" in arm:
            cols.append(sides @ c.team_term)
        if "record" in arm:
            cols.append(record)
    return Design(np.column_stack(cols), level, c.margin, week, sides, spread)


RECORD_GAMES = 10.0  # games of an average team added to the rival's record


def likelihood(theta: FloatArray, rows: Sequence[Design]) -> tuple[float, FloatArray]:
    """Minus the log likelihood with the best coefficients, and those coefficients.

    ``theta`` holds the logs of the game, start and drift deviations, and the scale of player
    strength. The same scale carries the expected strength and who is missing, as in the simulator.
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
        left = d.y - theta[3] * d.level
        z = linalg.solve_triangular(low, np.column_stack([d.x, left]), lower=True)
        a += z[:, :-1].T @ z[:, :-1]
        b += z[:, :-1].T @ z[:, -1]
        square += float(z[:, -1] @ z[:, -1])
        total += 2 * float(np.log(np.diag(low)).sum())
    beta = np.linalg.solve(a, b)
    return 0.5 * (total + square - float(b @ beta)), np.asarray(beta)


def fit(rows: Sequence[Case], arm: str, begin: FloatArray | None = None) -> dict[str, Any]:
    """Settings from the first and third date of every season in ``rows``."""
    lasting = persistence(rows)
    made = [design(c, arm, lasting) for c in rows if c.place in (0, 2)]
    start_ = np.array([np.log(12.5), np.log(2.0), np.log(0.3), 1.0]) if begin is None else begin
    found = minimize(lambda t: likelihood(t, made)[0], start_, method="Nelder-Mead",
                     options={"xatol": 0.02, "fatol": 0.05, "maxiter": 160})  # fmt: skip
    beta = likelihood(found.x, made)[1]
    extra = dict(zip([w for w in ("team", "record") if w in arm and arm != "record"], beta[2:],
                     strict=True))  # fmt: skip
    k = sim.Settings(
        scale=float(found.x[3]), home=float(beta[0]), tired=float(beta[1]),
        game=float(np.exp(found.x[0])), start=float(np.exp(found.x[1])),
        drift=float(np.exp(found.x[2])), streaky=lasting[0], lasting=lasting[1],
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
    edge = k.home * c.host + k.tired * np.where(c.hidden, 0.0, c.tired)
    if c.hidden.any():
        left = c.start.left.copy()
        base = np.vstack([c.start.done[:, :2], left[~c.hidden, 1:]])
        length = int(np.max(np.bincount(base.ravel(), minlength=30))) + 2
        rng = np.random.default_rng((801, c.season))
        left[c.hidden, 1:] = sim.fill(base[:, 0], base[:, 1], length, rng)
        c = replace(c, start=replace(c.start, left=left))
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


def scored(rows: Iterable[Case]) -> list[Case]:
    return [c for c in rows if c.season >= SCORED and (c.season, c.place) not in UNKNOWN]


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
            for c in scored(c for c in all_cases if c.season == year):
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
    noise = np.random.default_rng((801, c.season, c.place)).normal(size=o.games.shape)
    out = {}
    for a in awards.AWARDS:
        allowed = candidates(a, c.race)
        limit = awards.needed(a, c.season, int(length))
        p = awards.forecast(
            a, weights[a], c.race["now"], c.race["ahead"], o.games.astype(float), wins, limit, noise,
            allowed,
        )  # fmt: skip
        names = c.names.tolist()
        winner = WINNERS[a][c.season - FIRST]
        # The rival: the same votes with everything at today's pace. It knows no simulation.
        now = c.race["now"]
        pace = length / np.maximum(c.games[c.start.team], 1)
        facts = {**now, "team_wins": c.today["won"][c.start.team] * awards.SEASON,
                 "games": now["games"] * pace}  # fmt: skip
        simple = awards.shares(
            awards.points(a, facts, weights[a]), allowed & (now["counted"] * pace >= limit)
        )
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
    for period, later in (("development", False), ("later", True)):
        use = [c for c in scored(made) if (c.season >= LATER) == later]
        print(period, "games played, loss with #793's inputs and without:",
              round(games_loss(use, [c.start.share for c in use]), 4),
              round(games_loss(use, [c.usual for c in use]), 4), flush=True)  # fmt: skip
    print("weeks:", persistence(made))
    found = evaluate(made, ARMS, a.draws)
    races: list[dict[str, Any]] = []
    for c in scored(made):
        k = sim.Settings.of(found[CHOSEN]["settings"][c.season])
        o = sim.simulate(ready(c, k, CHOSEN)[0], k, a.draws, 10 * c.season + c.place)
        races.append({"season": c.season, "place": c.place}
                     | award_cards(c, o, award_weights(ends, c.season), ends))  # fmt: skip
    for name in awards.AWARDS:
        for arm in ("ours", "today"):
            loss = -np.log(np.maximum([r[name][arm] for r in races], FLOOR))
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
        "columns": {"minutes": list(outlook.MINUTES), "share": [*outlook.SHARE, *DURABLE]},
        "players": {w: {n: v.tolist() for n, v in b.items()} for w, b in beta.items()},
        "awards": {n: dict(zip(awards.INPUTS[n], w.tolist(), strict=True))
                   for n, w in award_weights(ends, None).items()},
    })  # fmt: skip


if __name__ == "__main__":
    main()
