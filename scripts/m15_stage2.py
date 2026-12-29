"""Stage 2 of the skills challenger: ratings from all skills and a daily RAPM, and its gates (#1038).

    python scripts/m15_stage2.py {skills,prior,tune,daily,gate1,check,gate2,why} TABLE UPSTREAM JALEN OUT

``skills`` forecasts 26 skills for everyone listed, ``prior`` learns their worth, ``tune`` picks the
RAPM on possessions up to 2017-18 and ``daily`` rates everyone on every game day. Only ``gate1``
(2018-21), ``check`` (2021-24, once, after gate 1) and ``gate2`` look at how they did. The design is
registered on #1038. ``why`` was added after the score. No EPM output and no market data is read.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Iterator
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

import duckdb
import m15_thin_slice as thin
import numpy as np

from bil.models import slice_1038 as sl
from bil.models import stage2_1038 as s2

ALL = (*sl.STATS, *s2.NEW)
LAST = 2024
NEWER_FROM = 2014  # layer 2
CONTEXT = 8  # the panel's game-state columns
FREE = CONTEXT + 1
BOX_PULL, PULLS = 5000.0, (5000.0, 20000.0, 80000.0, 320000.0)
PULL_SEASONS = (2016, 2017, 2018)
LIVES, RAPM_PULLS, THINS = (400.0, 800.0, 1600.0), (2000.0, 4000.0, 8000.0), (0.0, 2.0)
CHOOSE, CHECK = (2019, 2020, 2021), (2022, 2023, 2024)
BAR, DRAWS, GAMES = 0.02, 4000, 3619
Table = dict[str, np.ndarray]


def keys(out: Path) -> Table:
    with np.load(out / "rows.npz") as z:
        return {k: z[k] for k in ("player", "day", "season", "game", "m")}


# --- Prior -------------------------------------------------------------------------------------------


def write_features(out: Path) -> None:
    r, kinds = thin.held(out, ALL)
    time = s2.playing_time(r["player"], r["m"])
    x = s2.features(kinds["rate"], kinds["league"], time)
    # Without a forecast of the box skills nothing is known of him, his minutes included
    x[np.isnan(kinds["rate"]["two_rate"])] = 0
    np.save(out / "x.npy", x)


def sides(p: sl.Panel, x: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    attack, defend = s2.columns(2)
    return sl.lineup_sum(p, x[:, attack], p.offense), sl.lineup_sum(p, x[:, defend], p.defense)


def plain_sums(job: tuple[int, Path, Path]) -> tuple[np.ndarray, np.ndarray, float]:
    season, upstream, out = job
    p = thin.panel(upstream, season, keys(out))
    design = s2.design(p, *sides(p, np.load(out / "x.npy")))
    return *s2.moments(design, p.weight, p.y), float(p.weight @ p.y**2)


def fit(sums: dict[int, tuple[np.ndarray, np.ndarray]], season: int, pull: float) -> np.ndarray:
    """Both layers from the seasons before ``season``, in the columns of layer 2."""
    attack, defend = (len(c) for c in s2.columns(2))
    box = np.r_[np.arange(FREE + s2.BOX), np.arange(FREE + attack, FREE + attack + s2.BOX)]
    past = [s for s in sorted(sums) if s < season]
    first = s2.fit_layer(
        [(sums[s][0][np.ix_(box, box)], sums[s][1][box]) for s in past], FREE, BOX_PULL
    )
    start = np.zeros(FREE + attack + defend)
    start[box] = first
    late = [sums[s] for s in past if s >= NEWER_FROM]
    return s2.fit_layer(late, FREE, pull, start) if late else start


def prior(upstream: Path, out: Path, workers: int) -> dict[str, Any]:
    write_features(out)
    seasons = range(thin.FIRST, LAST)
    with ProcessPoolExecutor(workers) as pool:
        made = dict(
            zip(seasons, pool.map(plain_sums, [(s, upstream, out) for s in seasons]), strict=True)
        )
    sums = {s: (g, h) for s, (g, h, _) in made.items()}
    error = {}
    for pull in PULLS:
        lost = 0.0
        for s in PULL_SEASONS:
            w, (g, h, square) = fit(sums, s, pull), made[s]
            lost += square - 2 * w @ h + w @ g @ w
        error[pull] = lost / sum(made[s][0][0, 0] for s in PULL_SEASONS)
    pull = min(error, key=lambda k: error[k])
    np.savez(
        out / "prior.npz", **{str(s): fit(sums, s, pull) for s in range(thin.RAPM_FROM, LAST + 1)}
    )
    said = {"pull": pull, "error on 2015-18": {str(k): v for k, v in error.items()}}
    (out / "prior.json").write_text(json.dumps(said, indent=1))
    return said


# --- RAPM --------------------------------------------------------------------------------------------


class Replay:
    """The possessions day by day, with the prior of everyone at any time."""

    def __init__(self, upstream: Path, out: Path, life: float, last: int) -> None:
        self.upstream, self.last = upstream, last
        self.r = keys(out)
        x, attack, defend = np.load(out / "x.npy"), *s2.columns(2)
        weights = np.load(out / "prior.npz")
        n = FREE + len(attack)
        self.value = np.zeros((len(x), 2))  # points per 100 added and prevented
        for s in range(thin.RAPM_FROM, last + 1):
            at, w = self.r["season"] == s, weights[str(s)]
            self.value[at] = np.column_stack(
                [x[at][:, attack] @ w[FREE:n], x[at][:, defend] @ w[n:]]
            )
        self.x, self.weights, self.attack, self.defend, self.cut = x, weights, attack, defend, n
        late = self.r["season"] >= thin.RAPM_FROM
        self.ids = np.unique(self.r["player"][late])
        self.number = np.full(len(x) + 1, len(self.ids))
        self.number[:-1][late] = np.searchsorted(self.ids, self.r["player"][late])
        self.key = self.r["player"] * 100_000 + self.r["day"]
        self.rapm = s2.Rapm(len(self.ids) + 1, CONTEXT, life)

    def mu(self, day: int, season: int) -> np.ndarray:
        """This season's prior for everybody. An absent player's last skills are valued with its weights."""
        spot = np.searchsorted(self.key, self.ids * 100_000 + day, side="right") - 1
        known = (spot >= 0) & (self.r["player"][spot] == self.ids)
        w, x = self.weights[str(season)], self.x[spot] * known[:, None]
        out = np.zeros((2, len(self.ids) + 1))
        out[0, :-1] = x[:, self.attack] @ w[FREE : self.cut]
        out[1, :-1] = x[:, self.defend] @ w[self.cut :]
        return out.ravel()

    def days(self, first: int = thin.RAPM_FROM) -> Iterator[tuple[int, int, dict[str, Any]]]:
        """Each day before its possessions are added."""
        value = np.vstack([self.value, np.zeros(2)])
        for season in range(first, self.last + 1):
            p = thin.panel(self.upstream, season, self.r)
            stint_day = p.day[p.possession]
            # A few games have no possessions; their players are rated all the same
            for day in np.unique(np.r_[p.day, self.r["day"][self.r["season"] == season]]):
                at, stint = np.flatnonzero(p.day == day), np.flatnonzero(stint_day == day)
                back = np.searchsorted(at, p.possession[stint])
                off, dfn, share = p.offense[stint], p.defense[stint], p.share[stint]
                x = self.rapm.lineups(
                    p.context[at], self.number[off], self.number[dfn], share, back
                )
                gain = (value[off, 0].sum(1) - value[dfn, 1].sum(1)) * share
                said = np.bincount(back, gain, len(at))
                self.rapm.move(int(day))
                yield (
                    season,
                    int(day),
                    {"x": x, "y": p.y[at], "weight": p.weight[at], "prior": said},
                )
                self.rapm.add(x, p.weight[at], p.y[at], said)


def tune_life(job: tuple[float, Path, Path]) -> dict[str, float]:
    life, upstream, out = job
    play = Replay(upstream, out, life, thin.TUNE[1])
    lost: dict[str, float] = {}
    size, week, found = 0.0, -1, {}
    for season, day, p in play.days():
        if season < thin.TUNE[0]:
            continue
        if day // 7 != week:
            week = day // 7
            mu = play.mu(day, season)
            found = {(pull, thin_, then): v for pull in RAPM_PULLS for thin_ in THINS
                     for then, v in play.rapm.solve(mu, pull, thin_).items()}  # fmt: skip
        for (pull, thin_, then), v in found.items():
            miss = p["y"] - p["prior"] - p["x"] @ v
            name = json.dumps([life, pull, thin_, then])
            lost[name] = lost.get(name, 0.0) + float(p["weight"] @ miss**2)
        size += float(p["weight"].sum())
    return {k: v / size for k, v in lost.items()}


def tune(upstream: Path, out: Path, workers: int) -> dict[str, Any]:
    with ProcessPoolExecutor(workers) as pool:
        error = {k: v for part in pool.map(tune_life, [(x, upstream, out) for x in LIVES])
                 for k, v in part.items()}  # fmt: skip
    best = min(error, key=lambda k: error[k])
    said = {"best": dict(zip(("life", "pull", "thin", "then"), json.loads(best), strict=True)),
            "error on 2014-18": dict(sorted(error.items(), key=lambda k: k[1]))}  # fmt: skip
    (out / "rapm.json").write_text(json.dumps(said, indent=1))
    return said


def daily(upstream: Path, out: Path, last: int = LAST) -> None:
    """Offense, defense and their priors for every row from 2016-17 on, known that morning."""
    s = s2.Settings(**json.loads((out / "rapm.json").read_text())["best"])
    play = Replay(upstream, out, s.life, last)
    made = np.full((len(play.r["player"]), 4), np.nan)
    order = np.argsort(play.r["day"], kind="stable")
    day_of = play.r["day"][order]
    for season, day, _ in play.days():
        if season < thin.T30:
            continue
        mu = play.mu(day, season)
        extra = play.rapm.solve(mu, s.pull, s.thin)[s.then][FREE:]
        at = order[np.searchsorted(day_of, day) : np.searchsorted(day_of, day, side="right")]
        who, n = play.number[at], len(play.ids) + 1
        prior_now = mu.reshape(2, n)[:, who].T
        made[at] = np.column_stack([prior_now + extra.reshape(2, n)[:, who].T, prior_now])
    np.savez(out / "ratings.npz", player=play.r["player"], day=play.r["day"], value=made)


# --- Gate 1 ------------------------------------------------------------------------------------------


def listed(
    upstream: Path, jalen: Path, root: Path, out: Path, last: int, columns: slice = slice(0, 2)
) -> tuple[Table, dict[str, Any]]:
    """Each system's sum by game up to season ``last``, from the T-30 lists alone."""
    db = duckdb.connect()
    with np.load(out / "ratings.npz") as z:
        at = ~np.isnan(z["value"][:, 0])
        mine = {
            "player": z["player"][at],
            "day": z["day"][at],
            "net": z["value"][at, columns].sum(1),
        }
    db.execute("CREATE TABLE mine (player BIGINT, day BIGINT, net DOUBLE)")
    db.register("mine_now", {k: v for k, v in mine.items()})
    db.execute("INSERT INTO mine SELECT player, day, net FROM mine_now")
    c = db.execute(f"""WITH l AS (SELECT season_end season, game_id::BIGINT game, game_date::DATE d,
            team_id, player_id, min_t30 FROM '{upstream}/minutes_v2_2027.parquet'
            WHERE season_end <= {last}
            QUALIFY row_number() OVER (PARTITION BY game_id, player_id ORDER BY min_t30 DESC, team_id) = 1)
        SELECT l.season, l.game, date_diff('day', DATE '1990-01-01', l.d) AS day, l.min_t30 AS m,
            h.designated_home home, mine.net AS new, a.net_rating AS apex, j.net AS jalen
        FROM l JOIN (SELECT game_id::BIGINT game, team_id, designated_home FROM '{root / thin.CONTEXT}') h
            ON h.game = l.game AND h.team_id = l.team_id
        LEFT JOIN mine ON mine.player = l.player_id AND mine.day = date_diff('day', DATE '1990-01-01', l.d)
        LEFT JOIN '{upstream}/ratings_apex_daily_2027.parquet' a
            ON a.player_id = l.player_id AND a.game_date::DATE = l.d
        LEFT JOIN '{jalen}' j ON j.player_id = l.player_id AND j.before_games_on = l.d
        ORDER BY 1, 2""").fetchnumpy()
    want = db.execute(f"""SELECT count(DISTINCT (game_id, player_id)) FROM '{upstream}/minutes_v2_2027.parquet'
        WHERE season_end <= {last}""").fetchone()
    assert want is not None
    if len(c["game"]) != want[0]:
        raise ValueError(f"{want[0] - len(c['game'])} listed players lost or doubled")
    value = {k: np.ma.filled(c[k].astype(float), np.nan) for k in ("new", "apex", "jalen")}
    m, season = np.asarray(c["m"], dtype=float), np.asarray(c["season"]).astype(int)
    gone = {k: {int(s): round(float(m[(season == s) & np.isnan(v)].sum() / m[season == s].sum()), 5)
                for s in np.unique(season)} for k, v in value.items()}  # fmt: skip
    for k in ("new", "apex"):
        if np.isnan(value[k]).any():
            raise ValueError(f"{k} does not rate everyone: {gone[k]}")
    game, side = np.unique(np.asarray(c["game"]), return_inverse=True)
    sign = np.where(np.asarray(c["home"]).astype(bool), 1.0, -1.0) * m / 48
    t = {k: np.bincount(side, sign * np.nan_to_num(v)) for k, v in value.items()}
    t["regular"] = game // 10_000_000 == 2
    for k in ("season", "day"):
        t[k] = np.zeros(len(game), dtype=np.int64)
        t[k][side] = np.asarray(c[k])
    g = db.execute(f"""SELECT h.game_id::BIGINT game, h.neutral_site neutral, h.b2b::INT hb, a.b2b::INT ab
        FROM '{root / thin.CONTEXT}' h
        JOIN '{root / thin.CONTEXT}' a ON a.game_id = h.game_id AND NOT a.designated_home
        WHERE h.designated_home ORDER BY 1""").fetchnumpy()
    spot = np.searchsorted(g["game"], game)
    if not (g["game"][spot] == game).all():
        raise ValueError("games without context")
    t |= {"game": game, "at home": np.where(g["neutral"][spot], 0.0, 1.0),
          "rest": (g["ab"][spot] - g["hb"][spot]).astype(float)}  # fmt: skip
    order = np.argsort(t["day"], kind="stable")
    return {k: v[order] for k, v in t.items()}, gone


def drawn(
    week: np.ndarray, square: dict[str, np.ndarray], size: np.ndarray
) -> dict[str, np.ndarray]:
    """Mean squared error in draws of whole weeks, the same for all."""
    _, group = np.unique(week, return_inverse=True)
    base = np.bincount(group, size)
    draw = np.random.default_rng(1038).integers(0, len(base), (DRAWS, len(base)))
    n = base[draw].sum(1)
    return {k: np.bincount(group, v * size)[draw].sum(1) / n for k, v in square.items()}


def why(
    upstream: Path, jalen: Path, root: Path, out: Path, seasons: tuple[int, ...] = CHOOSE
) -> dict[str, Any]:
    """After gate 1: its loss by part of the season, and that of the prior without the RAPM."""
    made = {}
    for name, columns in (("new", slice(0, 2)), ("prior alone", slice(2, 4))):
        t, _ = listed(upstream, jalen, root, out, max(seasons), columns)
        y, week, scored = results(upstream, t, seasons)
        start = int(week[scored].min())
        for k in ("new", "apex"):
            x = np.column_stack([t[k], t["at home"], t["rest"]])
            made[name if k == "new" else k] = (y - sl.head(x, y, week, start, 0, 0.0))[scored]
    t = {k: v[scored] for k, v in t.items()}
    opening = np.zeros(len(t["day"]), dtype=bool)
    for s in seasons:
        opening |= (t["season"] == s) & (t["day"] < t["day"][t["season"] == s].min() + 60)
    said: dict[str, Any] = {}
    for label, some in (("all", opening | True), ("first 60 days", opening), ("later", ~opening)):
        square = {k: e[some] ** 2 for k, e in made.items()}
        many = drawn(t["day"][some] // 7, square, np.ones(int(some.sum())))
        said[label] = {"games": int(some.sum())} | {
            k: [float(np.sqrt(square[k].mean()) - np.sqrt(square["apex"].mean())),
                *np.quantile(np.sqrt(many[k]) - np.sqrt(many["apex"]), [0.025, 0.975]).tolist()]
            for k in ("new", "prior alone")}  # fmt: skip
    return said


def results(
    upstream: Path, t: Table, seasons: tuple[int, ...]
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Margins, weeks and which games are scored."""
    db = duckdb.connect()
    p = db.execute(f"""SELECT game_id::BIGINT game, sum(CASE WHEN home THEN 1 ELSE -1 END * pts) margin
        FROM '{upstream}/logs_2027.parquet' WHERE season_end <= {max(seasons)}
        GROUP BY 1 ORDER BY 1""").fetchnumpy()
    if not np.isin(t["game"], p["game"]).all():
        raise ValueError("games without a result")
    y = np.asarray(p["margin"])[np.searchsorted(p["game"], t["game"])].astype(float)
    return y, t["day"] // 7, np.isin(t["season"], seasons)


def gate1(
    upstream: Path, jalen: Path, root: Path, out: Path, seasons: tuple[int, ...]
) -> dict[str, Any]:
    t, gone = listed(upstream, jalen, root, out, max(seasons))
    y, week, scored = results(upstream, t, seasons)
    if seasons == CHOOSE and scored.sum() != GAMES:
        raise ValueError(f"{scored.sum()} games, not the registered {GAMES}")
    arms = {"new": ("new",), "apex": ("apex",), "blend": ("apex", "new"), "jalen": ("jalen",)}
    error = {}
    for name, parts in arms.items():
        use = t["regular"] if name == "jalen" else np.ones(len(y), dtype=bool)
        x = np.column_stack([*(t[k] for k in parts), t["at home"], t["rest"]])
        e = np.full(len(y), np.nan)
        e[use] = y[use] - sl.head(x[use], y[use], week[use], int(week[scored].min()), 0, 0.0)
        error[name] = e
    said: dict[str, Any] = {"games": int(scored.sum()), "share of minutes without a rating": gone}
    for label, some, names in (("all games", scored, ("new", "apex", "blend")),
                               ("regular season", scored & t["regular"], ("new", "apex", "blend", "jalen"))):  # fmt: skip
        square = {k: error[k][some] ** 2 for k in names}
        many = drawn(week[some], square, np.ones(int(some.sum())))
        base = np.sqrt(square["apex"].mean())
        said[label] = {"games": int(some.sum())} | {
            k: {
                "rmse": float(np.sqrt(v.mean())),
                "against apex": float(np.sqrt(v.mean()) - base),
                "interval": np.quantile(np.sqrt(many[k]) - np.sqrt(many["apex"]), [0.025, 0.975]).tolist(),
                "by season": {int(s): round(float(np.sqrt(v[t["season"][some] == s].mean())
                              - np.sqrt(square["apex"][t["season"][some] == s].mean())), 4) for s in seasons},
            } for k, v in square.items()}  # fmt: skip
    alone, blend = said["all games"]["new"], said["all games"]["blend"]
    said["routes"] = {
        "alone": alone["against apex"] <= BAR,
        "blend": blend["against apex"] <= -BAR and blend["interval"][1] < 0,
    }
    said["same sign"] = {"alone": alone["against apex"] <= BAR, "blend": blend["against apex"] < 0}
    x = np.column_stack([t["apex"], t["new"], t["at home"], t["rest"]])[scored]
    said["weights in the scored seasons"] = (
        np.linalg.lstsq(x, y[scored], rcond=None)[0].round(3).tolist()
    )
    said["correlation with apex"] = round(float(np.corrcoef(x[:, 0], x[:, 1])[0, 1]), 4)
    return said


# --- Gate 2 ------------------------------------------------------------------------------------------


def factors(job: tuple[int, Path, Path]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    season, upstream, out = job
    r, kinds = thin.held(out)
    p = thin.panel(upstream, season, r)
    factor = s2.lineup_factor(p, sl.use(kinds["rate"]), sl.use(kinds["league"]))
    return factor, *s2.by_game(p, factor, len(r["player"]))


def load_sums(job: tuple[int, Path, Path, bool]) -> Any:
    """A season's sums with adjusted lineups; with ``test`` the possessions' own design instead."""
    season, upstream, out, test = job
    r, kinds = thin.held(out)
    p = thin.panel(upstream, season, r)
    x = np.load(out / "x.npy")
    with np.load(out / "load.npz") as z:
        factor, usual = z[f"factor {season}"], z["usual"]
    slopes = json.loads((out / "slopes.json").read_text())
    offense, defense = sides(p, x)
    changed = s2.adjusted(p, kinds["rate"], kinds["league"], x, factor, usual,
                          {k: v["value"] for k, v in slopes.items()})  # fmt: skip
    design = s2.design(p, changed[:, s2.columns(2)[0]], defense)
    if test:
        return s2.design(p, offense, defense), design, p.y, p.weight, p.day // 7
    return s2.moments(design, p.weight, p.y)


def gate2(upstream: Path, out: Path, workers: int) -> dict[str, Any]:
    r, kinds = thin.held(out)
    seasons = range(thin.FIRST, max(CHOOSE) + 1)
    with ProcessPoolExecutor(workers) as pool:
        made = dict(
            zip(seasons, pool.map(factors, [(s, upstream, out) for s in seasons]), strict=True)
        )
        mean = sum((m for _, m, _ in made.values()), np.zeros(len(r["m"])))
        base = sum((b for _, _, b in made.values()), np.zeros(len(r["m"])))
        usual = s2.habit(r["player"], r["day"], mean, base)
        np.savez(
            out / "load.npz", usual=usual, **{f"factor {s}": f for s, (f, _, _) in made.items()}
        )
        change = np.clip(mean - usual, -s2.LOAD_MOST, s2.LOAD_MOST)
        slopes = {}
        for k in ("assists", *sl.SHARES):
            n, d, rate = r[f"n_{k}"], r[f"d_{k}"], kinds["rate"][k]
            at = (np.nan_to_num(d) > 0) & ~np.isnan(rate) & (base > 0)
            at &= (r["season"] > thin.FIRST) & (r["season"] < thin.T30)
            slopes[k] = vars(
                sl.slope(n[at], d[at], rate[at], change[at], k in sl.SHARES, r["game"][at])
            )
        (out / "slopes.json").write_text(json.dumps(slopes, indent=1))
        past = range(thin.FIRST, max(CHOOSE))
        sums = dict(
            zip(past, pool.map(load_sums, [(s, upstream, out, False) for s in past]), strict=True)
        )
    pull = json.loads((out / "prior.json").read_text())["pull"]
    plain = np.load(out / "prior.npz")
    parts: dict[str, list[np.ndarray]] = {k: [] for k in ("plain", "adjusted", "weight", "week")}
    by_season = {}
    for s in CHOOSE:
        x, changed, y, weight, week = load_sums((s, upstream, out, True))
        lost = {
            "plain": (y - x @ plain[str(s)]) ** 2,
            "adjusted": (y - changed @ fit(sums, s, pull)) ** 2,
        }
        for k, v in (lost | {"weight": weight, "week": week}).items():
            parts[k].append(v)
        by_season[s] = float(weight @ (lost["adjusted"] - lost["plain"]) / weight.sum())
    t = {k: np.concatenate(v) for k, v in parts.items()}
    many = drawn(t["week"], {k: t[k] for k in ("plain", "adjusted")}, t["weight"])
    low, high = np.quantile(many["adjusted"] - many["plain"], [0.025, 0.975])
    return {
        "possessions": len(t["week"]),
        "plain": float(np.average(t["plain"], weights=t["weight"])),
        "change": float(np.average(t["adjusted"] - t["plain"], weights=t["weight"])),
        "interval": [float(low), float(high)], "passes": bool(high < 0), "by season": by_season,
        "slopes": slopes,
    }  # fmt: skip


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--repo-root", type=Path, default=thin.ROOT)
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument(
        "mode", choices=("skills", "prior", "tune", "daily", "gate1", "check", "gate2", "why")
    )
    for name in ("table", "upstream", "jalen", "out"):
        parser.add_argument(name, type=Path)
    a = parser.parse_args()
    if a.mode == "skills":
        a.out.mkdir(parents=True)
        np.savez(a.out / "rows.npz", **thin.rows(a.table, a.upstream, a.repo_root, ALL, LAST))
        with ProcessPoolExecutor(a.workers) as pool:
            for stat in pool.map(thin.one_skill, [(s, a.out, LAST) for s in ALL]):
                print(stat, flush=True)
        return
    if a.mode == "daily":
        daily(a.upstream, a.out)
        return
    if a.mode == "prior":
        said = prior(a.upstream, a.out, a.workers)
    elif a.mode == "tune":
        said = tune(a.upstream, a.out, a.workers)
    elif a.mode == "gate2":
        first = a.out / "check.json"
        if not first.exists() or not json.loads(first.read_text())["confirmed"]:
            print("Gate 1 is not confirmed: this describes the prior and decides nothing")
        said = gate2(a.upstream, a.out, a.workers)
    elif a.mode == "why":
        said = why(a.upstream, a.jalen, a.repo_root, a.out)
    else:
        if a.mode == "check":
            routes = json.loads((a.out / "gate1.json").read_text())["routes"]
            if not any(routes.values()):
                raise SystemExit("gate 1 failed: 2021-24 stays unscored")
            if (a.out / "check.json").exists():
                raise SystemExit("2021-24 is scored once")
        seasons = CHOOSE if a.mode == "gate1" else CHECK
        said = gate1(a.upstream, a.jalen, a.repo_root, a.out, seasons)
        if a.mode == "check":
            said["confirmed"] = [k for k, ok in routes.items() if ok and said["same sign"][k]]
    if a.mode in ("gate1", "check", "gate2", "why"):
        (a.out / f"{a.mode}.json").write_text(json.dumps(said, indent=1))
    print(json.dumps(said, indent=1))


if __name__ == "__main__":
    main()
