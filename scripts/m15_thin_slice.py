"""The thin slice of the skills challenger: static against conditioned players, 2018-21 (#1038).

    python scripts/m15_thin_slice.py {skills,ratings,games,score,why} TABLE UPSTREAM OUT

``skills`` forecasts 13 box skills for everyone listed for a game, ``ratings`` fits the prior and the
weekly RAPM, ``games`` makes the shifts and forecasts, and only ``score`` looks at how they did. The
design is registered on #1038. ``why`` was added after the score and describes the result. No EPM output and no market data is read.
"""

from __future__ import annotations

import argparse
import json
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

import duckdb
import m15_skills_stage1 as stage1
import numpy as np

from bil.data.player_games import SHARES
from bil.models import bil_joint, skills_1031
from bil.models import slice_1038 as sl

ROOT = Path(__file__).resolve().parents[1]
CONTEXT = Path("data/processed/game-context-v4-coach-two-column-r3/game_context.parquet")
FIRST, LAST = 1998, 2021  # the first season with a season before it, and the last one scored
T30 = 2017  # the first season with projected minutes
CHOOSE = (2019, 2020, 2021)
RAPM_FROM, TUNE = 2009, (2015, 2018)  # possessions kept, and the seasons that set the RAPM
LIVES, PULLS = (200.0, 400.0, 800.0), (1000.0, 2000.0, 4000.0, 8000.0)
EPOCH = 726468  # January 1, 1990 as a proleptic ordinal, the panels' day count
SPREAD = 13.2  # points: what a game misses by, and so what one unit of doubt about a shift is worth
TARGET = 2  # of the panel: actual points per 100, half of each shot's result replaced by its expected value


def rows(table: Path, upstream: Path, root: Path, stats: tuple[str, ...] = sl.STATS,
         last: int = LAST) -> dict[str, np.ndarray]:  # fmt: skip
    """Everyone who played, and everyone listed at T-30 from 2016-17 on, in order of player and day."""
    db = duckdb.connect()
    n = ", ".join(f"p.n_{s}, p.d_{s}" for s in stats)
    db.execute(f"""CREATE TABLE listed AS SELECT season_end, game_id::BIGINT game_id, game_date::DATE
            game_date, team_id, player_id, min_t30 FROM '{upstream}/minutes_v2_2027.parquet'
        WHERE season_end <= {last}
        -- A traded player can still be on his old team's list when he meets it
        QUALIFY row_number() OVER (PARTITION BY game_id, player_id ORDER BY min_t30 DESC, team_id) = 1""")
    db.execute(f"""CREATE TABLE played AS SELECT * FROM '{table}' WHERE season_end <= {last}
        QUALIFY row_number() OVER (PARTITION BY player_id, game_date ORDER BY m DESC) = 1""")
    db.execute("""CREATE TABLE game AS SELECT DISTINCT game_id, team_id, opponent_id, home, is_playoffs
        FROM played""")
    db.execute(f"""CREATE TABLE r AS
        SELECT coalesce(p.season_end, l.season_end) AS season, coalesce(p.game_date, l.game_date) AS day,
            coalesce(p.game_id, l.game_id) AS game, coalesce(p.team_id, l.team_id) AS team,
            coalesce(p.player_id, l.player_id) AS player, coalesce(p.m, 0) AS m, l.min_t30,
            coalesce(p.off_poss + p.def_poss, 0) AS poss, {n}
        FROM played p FULL JOIN listed l ON p.game_id = l.game_id AND p.player_id = l.player_id""")
    index = root / stage1.ENRICH
    c = db.execute(f"""SELECT r.*, date_diff('day', DATE '1990-01-01', r.day) AS day_no, g.opponent_id,
            g.home, g.is_playoffs, coalesce(date_diff('day', a.birth_date::DATE, r.day) / 365.25,
                22.5 + r.season - 1 - coalesce(i.from_year::INT, r.season - 1)) AS age,
            coalesce(i.height_in, 78)::DOUBLE height, coalesce(try_cast(i.weight_lb AS DOUBLE), 215) weight,
            coalesce(i.position, '') AS position, coalesce(d.pick, 0) AS pick,
            least(greatest(r.season - 1 - coalesce(i.from_year::INT, r.season - 1), 0), 10) AS exp
        FROM r JOIN game g ON g.game_id = r.game AND g.team_id = r.team
        LEFT JOIN '{root / stage1.AGES}' a ON a.player_id = r.player
        LEFT JOIN '{index / "player_index.parquet"}' i ON i.player_id = r.player
        LEFT JOIN (SELECT player_id, min(overall_pick) pick FROM '{index / "draft_history.parquet"}'
            WHERE overall_pick > 0 GROUP BY 1) d ON d.player_id = r.player
        QUALIFY row_number() OVER (PARTITION BY r.player, r.day ORDER BY r.m DESC, r.min_t30 DESC, r.game) = 1
        ORDER BY r.player, r.day""").fetchnumpy()
    out = {k: np.ma.filled(v.astype(float), np.nan) for k, v in c.items()
           if k[:2] in ("n_", "d_") or k in ("m", "min_t30", "poss", "age")}  # fmt: skip
    whole = {"player": "player", "day": "day_no", "season": "season", "game": "game", "team": "team",
             "opponent": "opponent_id"}  # fmt: skip
    out |= {k: np.asarray(c[v]).astype(np.int64) for k, v in whole.items()}
    out |= {
        k: np.asarray(c[v]).astype(bool)
        for k, v in {"home": "home", "playoffs": "is_playoffs"}.items()
    }
    out["traits"] = stage1.traits(c)
    return out


def one_skill(job: tuple[str, Path, int]) -> str:
    stat, out, last = job
    r = np.load(out / "rows.npz")
    g = skills_1031.Games(*(r[k] for k in ("player", "day", "season", "playoffs", "opponent", "poss",
                                           "age", "traits")))  # fmt: skip
    s = skills_1031.Stat(r[f"n_{stat}"], r[f"d_{stat}"], stat in SHARES)
    lg = skills_1031.league(g, s)
    opp = skills_1031.opponent(g, s, lg)
    rate = np.full(len(lg), np.nan)
    # A fit needs one earlier season
    for season in range(max(FIRST, int(g.season[s.held].min()) + 1), last + 1):
        p = skills_1031.prepare(g, s, lg, opp, season)
        fit = skills_1031.tune(g, s, lg, p, season)
        at, value, _ = skills_1031.apply(g, s, p, fit, season)
        rate[at] = value
    np.savez(out / f"skill-{stat}.npz", rate=rate, league=lg, opponent=opp)
    return stat


def held(
    out: Path, stats: tuple[str, ...] = sl.STATS
) -> tuple[dict[str, np.ndarray], dict[str, dict[str, np.ndarray]]]:
    r = dict(np.load(out / "rows.npz"))
    kinds: dict[str, dict[str, np.ndarray]] = {"rate": {}, "league": {}, "opponent": {}}
    for s in stats:
        with np.load(out / f"skill-{s}.npz") as z:
            for k in kinds:
                kinds[k][s] = z[k]
    return r, kinds


def panel(upstream: Path, season: int, r: dict[str, np.ndarray]) -> sl.Panel:
    """A season's possessions, with each player as his row of that game."""
    with np.load(upstream / "panels" / f"{season - 1}.npz") as z:
        p = {k: z[k] for k in z.files}
    at = np.flatnonzero(r["season"] == season)
    key = r["player"][at] * 100_000 + r["day"][at]
    order = np.argsort(key)
    key = key[order]
    day = p["day"].astype(np.int64) - EPOCH

    def find(who: np.ndarray) -> np.ndarray:
        want = who.astype(np.int64) * 100_000 + day[p["idx"]][:, None]
        spot = np.minimum(np.searchsorted(key, want), len(key) - 1)
        return np.where(key[spot] == want, at[order][spot], -1)

    context = p["ctx"].astype(float)
    return sl.Panel(
        day, context, bil_joint.leverage(context), p["Y"][:, TARGET].astype(float), p["idx"].astype(np.int64),
        p["base"].astype(float), find(p["off"]), find(p["defn"]),
    )  # fmt: skip


def missed(p: sl.Panel, x: np.ndarray, w: np.ndarray, width: int) -> np.ndarray:
    """Points beyond context and prior, for every possession."""
    c = len(w) - 2 * width
    good = np.column_stack([np.ones(len(p.y)), p.context]) @ w[:c]
    good += sl.lineup_sum(p, x, p.offense) @ w[c : c + width]
    good -= sl.lineup_sum(p, x, p.defense) @ w[c + width :]
    return p.y - good


def weekly(job: tuple[float, tuple[float, ...], Path, Path, int, int, bool]) -> dict[str, Any]:
    """The RAPM beyond the prior, by week. With ``keep`` its values are stored, else its loss."""
    life, pulls, upstream, out, first, last, keep = job
    r, kinds = held(out)
    x = np.nan_to_num(sl.features(kinds["rate"], kinds["league"]))
    weights = np.load(out / "prior.npz")
    width = x.shape[1]
    ids, who = np.unique(r["player"][r["season"] >= first], return_inverse=True)
    number = np.zeros(len(r["player"]) + 1, dtype=np.int64)  # an unknown player is the last, unused
    number[:-1][r["season"] >= first] = who
    number[-1] = len(ids)
    sums = sl.Residual(len(ids) + 1, life, 0.0)
    loss = dict.fromkeys(pulls, 0.0)
    size, made = 0.0, {}
    for season in range(first, last + 1):
        p = panel(upstream, season, r)
        left = missed(p, x, weights[str(season)], width)
        week = p.day // 7
        of_week = week[p.possession]
        for w in np.unique(week):
            stint, at = np.flatnonzero(of_week == w), np.flatnonzero(week == w)
            back = np.searchsorted(at, p.possession[stint])
            off, dfn = number[p.offense[stint]], number[p.defense[stint]]
            if keep or season >= TUNE[0]:
                for pull in pulls:
                    sums.pull = pull
                    extra = sums.solve()
                    if keep:
                        made[int(w)] = extra
                        continue
                    gain = (extra[0][off].sum(1) - extra[1][dfn].sum(1)) * p.share[stint]
                    miss = left[at] - np.bincount(back, gain, len(at))
                    miss = miss - np.average(miss, weights=p.weight[at])
                    loss[pull] += float(p.weight[at] @ miss**2)
                size += float(p.weight[at].sum())
            sums.add(int(w) * 7, off, dfn, p.share[stint], back, p.weight[at], left[at])
    if keep:
        np.savez(out / "extra.npz", ids=ids, weeks=np.array(sorted(made)),
                 value=np.stack([made[w][:, :-1] for w in sorted(made)]).astype(np.float32))  # fmt: skip
        return {}
    return {str(k): v / size for k, v in loss.items()}


def season_sums(job: tuple[int, Path, Path]) -> tuple[np.ndarray, np.ndarray]:
    season, upstream, out = job
    r, kinds = held(out)
    x = np.nan_to_num(sl.features(kinds["rate"], kinds["league"]))
    return sl.prior_sums(panel(upstream, season, r), x)


def ratings(upstream: Path, out: Path, workers: int) -> dict[str, Any]:
    r, kinds = held(out)
    width = sl.features({k: v[:1] for k, v in kinds["rate"].items()},
                        {k: v[:1] for k, v in kinds["league"].items()}).shape[1]  # fmt: skip
    with ProcessPoolExecutor(workers) as pool:
        seasons = range(FIRST, LAST)
        sums = list(pool.map(season_sums, [(s, upstream, out) for s in seasons]))
        fits = {str(s): sl.fit_prior(sums[: s - FIRST], width) for s in range(FIRST + 5, LAST + 1)}
        np.savez(out / "prior.npz", **fits)
        jobs = [(life, PULLS, upstream, out, RAPM_FROM, TUNE[1], False) for life in LIVES]
        found = dict(zip(LIVES, pool.map(weekly, jobs), strict=True))
    life, pull = min(
        ((a, float(b)) for a in found for b in found[a]), key=lambda k: found[k[0]][str(k[1])]
    )
    weekly((life, (pull,), upstream, out, RAPM_FROM, LAST, True))
    said = {
        "loss before 2018-19": {str(k): v for k, v in found.items()},
        "life": life,
        "pull": pull,
    }
    (out / "rapm.json").write_text(json.dumps(said, indent=1))
    return said


def projected(r: dict[str, np.ndarray]) -> np.ndarray:
    """Minutes known before the game: T-30 where it exists; before that, what the players who took
    part had averaged, a memory of ten games, starting from ten minutes."""
    out = np.zeros(len(r["m"]))
    top = base = 0.0
    fade = 2.0 ** (-1 / 10)
    player, m = r["player"], r["m"]
    for i in range(len(m)):
        if i == 0 or player[i] != player[i - 1]:
            top, base = 0.0, 0.0
        if m[i] > 0:
            out[i] = (top + 3 * 10) / (base + 3)
            top, base = top * fade + m[i], base * fade + 1
    late = r["season"] >= T30
    out[late] = np.nan_to_num(r["min_t30"][late])
    return out


def slopes(r: dict[str, np.ndarray], kinds: dict[str, dict[str, np.ndarray]], change: np.ndarray,
           season: int) -> dict[str, dict[str, Any]]:  # fmt: skip
    """How each skill moves with load, from the long history and from the T-30 seasons alone."""
    made = {}
    for s in sl.LOADED:
        n, d, rate = r[f"n_{s}"], r[f"d_{s}"], kinds["rate"][s]
        ok = (np.nan_to_num(d) > 0) & ~np.isnan(rate) & (r["season"] < season)
        parts = []
        for at in (
            ok & (r["season"] >= FIRST + 1) & (r["season"] < T30),
            ok & (r["season"] >= T30),
        ):
            parts.append(
                sl.slope(n[at], d[at], rate[at], change[at], s in sl.SHARES, r["game"][at])
            )
        made[s] = {"long": vars(parts[0]), "T-30": vars(parts[1]), "used": sl.choose(*parts)}
    return made


def tonight(
    r: dict[str, np.ndarray], rate: dict[str, np.ndarray], league: dict[str, np.ndarray]
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Who has a forecast, his projected minutes and the predicted change in his load."""
    known = ~np.isnan(np.sum([rate[s] for s in sl.STATS], axis=0))
    minutes = np.where(known, projected(r), 0.0)
    who = np.unique(r["player"], return_inverse=True)[1]
    team, played = r["game"] * 2 + r["home"], (r["m"] > 0) & known
    uses = (np.nan_to_num(sl.use(rate)), np.nan_to_num(sl.use(league)))
    return known, minutes, sl.load(who, r["day"], team, minutes, played, *uses)


def games(upstream: Path, root: Path, out: Path) -> dict[str, Any]:
    r, kinds = held(out)
    rate, league = kinds["rate"], kinds["league"]
    known, minutes, change = tonight(r, rate, league)
    extra = np.load(out / "extra.npz")
    weights = np.load(out / "prior.npz")
    x_all = np.nan_to_num(sl.features(rate, league))
    width = x_all.shape[1]
    parts: dict[str, list[np.ndarray]] = {}
    said: dict[str, Any] = {}
    for season in range(T30, LAST + 1):
        fitted = slopes(r, kinds, change, max(season, T30 + 1))
        said[str(season)] = fitted
        at = np.flatnonzero((r["season"] == season) & known)
        own = {k: v[at] for k, v in rate.items()}
        lg = {k: v[at] for k, v in league.items()}
        opp = {k: v[at] for k, v in kinds["opponent"].items()}
        off, dfn = weights[str(season)][-2 * width : -width], weights[str(season)][-width:]
        week = np.searchsorted(extra["weeks"], r["day"][at] // 7, side="right") - 1
        spot = np.minimum(np.searchsorted(extra["ids"], r["player"][at]), len(extra["ids"]) - 1)
        beyond = extra["value"][week, :, spot] * (extra["ids"][spot] == r["player"][at])[:, None]
        with_mates = sl.loaded(own, change[at], {k: v["used"] for k, v in fitted.items()},
                               r["game"][at] * 2 + r["home"][at], minutes[at], sl.use(lg))  # fmt: skip
        value = {
            "static": x_all[at] @ (off + dfn) + beyond.sum(1),
            "mates": (sl.features(with_mates, lg) - x_all[at]) @ off,
            "opponent": sl.faced(own, lg, opp, x_all[at], off),
            "defense": x_all[at] @ dfn + beyond[:, 1],
        }
        game, side = np.unique(r["game"][at], return_inverse=True)
        sign = np.where(r["home"][at], 1.0, -1.0)
        for k, v in value.items():
            parts.setdefault(k, []).append(np.bincount(side, sign * v * minutes[at] / 48))
        parts.setdefault("game", []).append(game)
        for k in ("day", "season"):
            first = np.zeros(len(game), dtype=np.int64)
            first[side] = r[k][at]
            parts.setdefault(k, []).append(first)
        # Each side's own numbers, to see what the shifts follow
        both = side * 2 + r["home"][at]
        for k in ("mates", "opponent", "defense"):
            total = np.bincount(both, value[k] * minutes[at] / 48, 2 * len(game)).reshape(-1, 2)
            parts.setdefault(f"{k} by side", []).append(total)
    table = {k: np.concatenate(v) for k, v in parts.items()}
    db = duckdb.connect()
    c = db.execute(f"""SELECT h.game_id::BIGINT game, h.neutral_site neutral, h.b2b::INT hb, a.b2b::INT ab
        FROM '{root / CONTEXT}' h JOIN '{root / CONTEXT}' a ON a.game_id = h.game_id AND NOT a.designated_home
        WHERE h.designated_home ORDER BY 1""").fetchnumpy()
    spot = np.searchsorted(c["game"], table["game"])
    if not (c["game"][spot] == table["game"]).all():
        raise ValueError("games without context")
    table["at home"] = np.where(c["neutral"][spot], 0.0, 1.0)
    table["rest"] = (c["ab"][spot] - c["hb"][spot]).astype(float)
    order = np.argsort(table["day"], kind="stable")
    np.savez(out / "games.npz", **{k: v[order] for k, v in table.items()})
    (out / "slopes.json").write_text(json.dumps(said, indent=1))
    return said


ARMS = {"static": (), "mates": ("mates",), "opponent": ("opponent",), "both": ("mates", "opponent")}


def outcomes(
    upstream: Path, t: dict[str, np.ndarray]
) -> tuple[np.ndarray, np.ndarray, np.ndarray, int]:
    """Margins, weeks, which games are scored, and the first scored week."""
    db = duckdb.connect()
    p = db.execute(f"""SELECT game_id game, sum(CASE WHEN home THEN 1 ELSE -1 END * pts) margin
        FROM '{upstream}/logs_2027.parquet' GROUP BY 1 ORDER BY 1""").fetchnumpy()
    y = p["margin"][np.searchsorted(p["game"], t["game"])].astype(float)
    week, scored = t["day"] // 7, np.isin(t["season"], CHOOSE)
    return y, week, scored, int(week[scored].min())


def score(upstream: Path, out: Path) -> dict[str, Any]:
    t = dict(np.load(out / "games.npz"))
    y, week, scored, start = outcomes(upstream, t)
    made: dict[str, np.ndarray] = {}
    for name, shifts in ARMS.items():
        total = t["static"] + sum((t[k] for k in shifts), np.zeros(len(y)))
        base = [total, t["at home"], t["rest"]]
        made[name] = sl.head(np.column_stack(base), y, week, start, 0, 0.0)
        if shifts:
            x = np.column_stack([*base, *(t[k] for k in shifts)])
            made[f"{name}, fitted"] = sl.head(x, y, week, start, len(shifts), SPREAD**2)
    error = {k: (y - v)[scored] for k, v in made.items()}
    w, season = week[scored], t["season"][scored]
    rng = np.random.default_rng(1038)
    _, group = np.unique(w, return_inverse=True)
    count = np.bincount(group)
    draw = rng.integers(0, len(count), (4000, len(count)))
    n = count[draw].sum(1)
    square = {k: np.bincount(group, e**2)[draw].sum(1) for k, e in error.items()}
    said: dict[str, Any] = {"games": int(scored.sum()), "arms": {}}
    for k, e in error.items():
        gap = np.sqrt(square[k] / n) - np.sqrt(square["static"] / n)
        said["arms"][k] = {
            "rmse": float(np.sqrt((e**2).mean())),
            "change": float(np.sqrt((e**2).mean()) - np.sqrt((error["static"] ** 2).mean())),
            "interval": np.quantile(gap, [0.025, 0.975]).round(4).tolist(),
            "by season": {int(s): float(np.sqrt((e[season == s] ** 2).mean())
                                        - np.sqrt((error["static"][season == s] ** 2).mean()))
                          for s in CHOOSE},
        }  # fmt: skip
    # What the whole period says of each shift, and how far it repeats ordinary strength
    x = np.column_stack([t["static"], t["at home"], t["rest"], t["mates"], t["opponent"]])[scored]
    beta, *_ = np.linalg.lstsq(x, y[scored], rcond=None)
    left = y[scored] - x @ beta
    se = np.sqrt(np.diag(np.linalg.inv(x.T @ x)) * left.var())
    said["pooled weights"] = {
        k: [round(float(b), 3), round(float(s), 3)]
        for k, b, s in zip(("static", "home", "rest", "mates", "opponent"), beta, se, strict=True)
    }
    said["size of the shifts, points"] = {
        k: float(t[k][scored].std()) for k in ("static", "mates", "opponent")
    }
    facing = t["defense by side"][scored][:, ::-1].ravel()
    said["opponent shift against the opponent's defense, correlation"] = float(
        np.corrcoef(t["opponent by side"][scored].ravel(), facing)[0, 1]
    )
    return said


def why(upstream: Path, out: Path) -> dict[str, Any]:
    """After the score: what the plain sum misses in games of unequal load, and the most a shift of
    this size could gain."""
    r, kinds = held(out)
    _, minutes, change = tonight(r, kinds["rate"], kinds["league"])
    t = dict(np.load(out / "games.npz"))
    y, week, scored, start = outcomes(upstream, t)
    order = np.argsort(t["game"])
    at = (r["season"] >= T30) & (minutes > 0)
    game = order[np.searchsorted(t["game"][order], r["game"][at])]
    sign = np.where(r["home"][at], 1.0, -1.0)
    load = np.bincount(game, sign * change[at] * minutes[at] / 240, len(y))[scored]
    x = np.column_stack([t["static"], t["at home"], t["rest"]])
    miss = (y - sl.head(x, y, week, start, 0, 0.0))[scored]
    design = np.column_stack([np.ones(len(load)), load])
    inverse = np.linalg.inv(design.T @ design)
    beta = inverse @ design.T @ miss
    _, group = np.unique(week[scored], return_inverse=True)
    left = miss - design @ beta
    by_week = np.column_stack([np.bincount(group, left * design[:, i]) for i in range(2)])
    error = np.sqrt((inverse @ by_week.T @ by_week @ inverse)[1, 1])
    said: dict[str, Any] = {
        "points missed per 0.10 of load": [float(beta[1] / 10), float(error / 10)],
        "points the shift gives per 0.10": float(np.polyfit(load, t["mates"][scored], 1)[0] / 10),
        "spread of the load gap": float(load.std()),
    }
    rmse = float(np.sqrt((miss**2).mean()))
    for k in ("mates", "opponent"):
        said[f"most the {k} shift could gain"] = rmse - float(np.sqrt(rmse**2 - t[k][scored].var()))
    for low, high in ((0.0, 0.03), (0.03, 0.08), (0.08, 9.0)):
        some = (np.abs(load) >= low) & (np.abs(load) < high)
        toward = miss[some] * np.sign(load[some])
        said[f"load gap {low} to {high}"] = {
            "games": int(some.sum()), "missed": float(toward.mean()),
            "error": float(toward.std() / np.sqrt(some.sum())),
            "shift": float((t["mates"][scored][some] * np.sign(load[some])).mean()),
        }  # fmt: skip
    return said


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--repo-root", type=Path, default=ROOT)
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument("mode", choices=("skills", "ratings", "games", "score", "why"))
    parser.add_argument("table", type=Path)
    parser.add_argument("upstream", type=Path)
    parser.add_argument("out", type=Path)
    a = parser.parse_args()
    if a.mode == "skills":
        a.out.mkdir(parents=True)
        np.savez(a.out / "rows.npz", **rows(a.table, a.upstream, a.repo_root))
        with ProcessPoolExecutor(a.workers) as pool:
            for stat in pool.map(one_skill, [(s, a.out, LAST) for s in sl.STATS]):
                print(stat, flush=True)
    elif a.mode == "ratings":
        print(json.dumps(ratings(a.upstream, a.out, a.workers), indent=1))
    elif a.mode == "games":
        games(a.upstream, a.repo_root, a.out)
    elif a.mode == "why":
        print(json.dumps(why(a.upstream, a.out), indent=1))
    else:
        print(json.dumps(score(a.upstream, a.out), indent=1))


if __name__ == "__main__":
    main()
