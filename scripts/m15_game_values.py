"""Third design of the ratings: player values learned from game margins (#1038).

    python scripts/m15_game_values.py {lists,centers,tune,values,games} UPSTREAM JALEN SKILLS SECOND OUT

SKILLS is the output of ``m15_stage2.py skills``, SECOND that of ``m15_stage2_spm.py``. ``lists``
writes who was expected to play and with which prior, ``centers`` replays the second design's daily
ratings for arm MP. ``tune`` reads margins up to 2017-18, ``values`` rates every listed player, and
only ``games`` compares with APEX, once. The design is registered on #1038.
No EPM output and no market data is read.
"""

from __future__ import annotations

import argparse
import json
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict
from functools import lru_cache
from pathlib import Path
from typing import Any

import duckdb
import m15_stage2 as first
import m15_stage2_spm as second
import m15_thin_slice as thin
import numpy as np

from bil.models import game_values_1038 as gv
from bil.models import slice_1038 as sl
from bil.models import spm_1038 as sp
from bil.models import stage2_1038 as s2

SCALED, WARM, LAST = 2008, 2009, 2024
TUNED = tuple(range(2010, 2019))
LATE = (2017, 2018)
TRACKED = np.arange(s2.BOX + len(s2.OFFENSE), s2.BOX + len(s2.OFFENSE) + len(s2.DEFENSE))
FEATURES = np.r_[np.arange(s2.BOX), TRACKED]
GRIDS = (
    sp.Grid("player", (0.0, *sp.doubling(0.25, 8.0, 0.25, 8.0)["values"]), (), (16.0, 32.0, 64.0, 128.0)),
    sp.Grid("player_life", **sp.doubling(100.0, 3200.0, 6.25, 51_200.0)),
    sp.Grid("feature", (0.0, *sp.doubling(0.025, 1.6, 0.025, 1.6)["values"]), (), (3.2, 6.4, 12.8, 25.6)),
    sp.Grid("feature_life", **sp.doubling(200.0, 6400.0, 12.5, 102_400.0)),
)  # fmt: skip
Table = dict[str, np.ndarray]


# --- Who was expected to play ------------------------------------------------------------------------


def write_lists(upstream: Path, skills: Path, before: Path, root: Path, out: Path) -> None:
    """One entry per expected player: from the T-30 lists, before 2016-17 from earlier games.

    ``played.npz`` has the same for those who took part, to learn from in the diagnostic arm.
    """
    out.mkdir(parents=True)
    with np.load(skills / "rows.npz") as z:
        r = {k: z[k] for k in ("player", "day", "season", "game", "team", "home", "m")}
    key = r["player"] * 100_000 + r["day"]
    weights, n = np.zeros((LAST + 1, len(FEATURES))), len(s2.columns(2)[0])
    with np.load(before / "weights.npz") as z:
        for s in range(WARM, LAST + 1):
            w = z[str(s)]
            weights[s] = np.r_[w[: s2.BOX, 0] + w[n : n + s2.BOX, 1], w[n + s2.BOX :, 1]]
    skill = np.load(skills / "x.npy", mmap_mode="r")

    def save(name: str, t: Table) -> None:
        order = np.lexsort((t["player"], t["game"], t["day"]))
        t = {k: v[order] for k, v in t.items()}
        if len(np.unique(np.column_stack([t["game"], t["player"]]), axis=0)) != len(order):
            raise ValueError("a player is expected twice in a game")
        if not (r["player"][t["skills"]] == t["player"]).all():
            raise ValueError("skills of someone else")
        x = np.asarray(skill[:, FEATURES])[t["skills"]]
        np.savez(out / name, **t, x=x, prior=(x * weights[t["season"]]).sum(1), weights=weights)

    # Sides as in the score: from the T-30 table, which does not know who played for whom
    c = duckdb.execute(f"""WITH l AS (SELECT season_end season, game_id::BIGINT game, team_id team,
            player_id player, date_diff('day', DATE '1990-01-01', game_date::DATE) AS day, min_t30 AS minutes
            FROM '{upstream}/minutes_v2_2027.parquet' WHERE season_end <= {LAST}
            QUALIFY row_number() OVER (PARTITION BY game_id, player_id ORDER BY min_t30 DESC, team_id) = 1)
        SELECT l.*, h.designated_home home FROM l JOIN (SELECT game_id::BIGINT game, team_id team,
            designated_home FROM '{root / thin.CONTEXT}') h USING (game, team)""").fetchnumpy()
    t = {k: np.asarray(v) for k, v in c.items()}
    t["skills"] = np.searchsorted(key, t["player"] * 100_000 + t["day"])
    if not (key[t["skills"]] == t["player"] * 100_000 + t["day"]).all():
        raise ValueError("listed players without skills")
    t["row"] = t["skills"]
    past = np.flatnonzero((r["season"] >= SCALED - 1) & (r["season"] < thin.T30) & (r["m"] > 0))
    row, who, size = gv.recent_minutes(r["team"][past], r["day"][past], r["player"][past], r["m"][past])  # fmt: skip
    row = past[row]
    keep = r["season"][row] >= SCALED
    row, who, size = row[keep], who[keep], size[keep]
    early = {k: r[k][row] for k in ("day", "season", "game", "team", "home")}
    # His last skills from an earlier day: today's row would say that he played
    early |= {"player": who, "minutes": size, "row": np.full(len(row), -1),
              "skills": np.searchsorted(key, who * 100_000 + r["day"][row]) - 1}  # fmt: skip
    save("lists.npz", {k: np.concatenate([early[k], t[k]]) for k in t})
    at = np.flatnonzero((r["season"] >= WARM) & (r["season"] <= LAST) & (r["m"] > 0))
    t = {k: r[k][at] for k in ("day", "season", "game", "team", "home", "player")}
    _, side = np.unique(t["game"] * 2 + t["home"], return_inverse=True)
    minutes = r["m"][at] * 240 / np.bincount(side, r["m"][at])[side]
    save("played.npz", t | {"minutes": minutes, "skills": at, "row": at})


def centers(upstream: Path, skills: Path, before: Path, out: Path) -> None:
    """The second design's ratings on the mornings of all entries, its possessions from 2008-09 on."""
    best = json.loads((before / "rapm.json").read_text())["best"]
    play = second.Replay(upstream, skills, before, best["life"], LAST)
    with np.load(out / "lists.npz") as z:
        day_of, player, prior = z["day"], z["player"], z["prior"]
    number = np.searchsorted(play.ids, player)
    known = play.ids[np.minimum(number, len(play.ids) - 1)] == player
    made = np.full(len(player), np.nan)
    for season, day, *_ in play.days():
        at = np.arange(*np.searchsorted(day_of, [day, day + 1]))
        if not len(at):
            continue
        beta = play.rapm.solve(play.mu(day, season), best["offense"], best["defense"], best["thin"],
                               [tuple(best["mix"])])[sp.CONTEXT :, 0].reshape(2, -1)  # fmt: skip
        spot = at[known[at]]
        made[spot] = beta[:, number[spot]].sum(0)
    # Nobody without a possession since 2008-09 has a number
    made = np.where(known, made, prior)
    with np.load(out / "lists.npz") as z:
        late = z["season"] >= WARM
    if np.isnan(made[late]).any():
        raise ValueError("entries without a rating")
    np.save(out / "center.npy", made)


# --- The model's games -------------------------------------------------------------------------------


def context(upstream: Path, root: Path, game: np.ndarray, last: int) -> Table:
    """Margins up to season ``last``, home court and rest."""
    db = duckdb.connect()
    g = db.execute(f"""SELECT h.game_id::BIGINT game, h.neutral_site neutral, a.b2b::INT - h.b2b::INT rest
        FROM '{root / thin.CONTEXT}' h JOIN '{root / thin.CONTEXT}' a
            ON a.game_id = h.game_id AND NOT a.designated_home
        WHERE h.designated_home ORDER BY 1""").fetchnumpy()
    p = db.execute(f"""SELECT game_id::BIGINT game, sum(CASE WHEN home THEN 1 ELSE -1 END * pts) y
        FROM '{upstream}/logs_2027.parquet' WHERE season_end <= {last} GROUP BY 1 ORDER BY 1""").fetchnumpy()
    a, b = np.searchsorted(g["game"], game), np.searchsorted(p["game"], game)
    if not (g["game"][a] == game).all() or not (p["game"][b] == game).all():
        raise ValueError("games without context or result")
    return {"y": np.asarray(p["y"])[b].astype(float), "home": np.where(g["neutral"][a], 0.0, 1.0),
            "rest": np.asarray(g["rest"])[a].astype(float)}  # fmt: skip


def scaled(
    t: Table, weights: np.ndarray, size: np.ndarray, start: np.ndarray, arm: str
) -> np.ndarray:
    """Features in units of their scale, for M without the part along the prior."""
    x = np.zeros_like(t["x"])
    for s in np.unique(t["season"]):
        at, on = t["season"] == s, start <= s
        part = t["x"][at][:, on] / size[on]
        x[np.ix_(at, on)] = gv.without(part, weights[s][on] * size[on]) if arm == "M" else part
    return x


def games_of(
    upstream: Path, root: Path, out: Path, arm: str, last: int, actual: bool = False
) -> gv.Games:
    """The model's games up to season ``last``. No later margin is read."""

    def entries(name: str) -> tuple[Table, np.ndarray]:
        with np.load(out / name) as z:
            some = z["season"] <= last
            return {k: z[k][some] for k in z.files if k != "weights"}, z["weights"]

    t, weights = entries("lists.npz")
    if arm == "MP":
        t["prior"] = np.load(out / "center.npy")[: len(t["day"])]
    _, begin, index = np.unique(t["game"], return_index=True, return_inverse=True)
    sums = np.zeros((len(begin), len(FEATURES)))
    np.add.at(sums, index, t["x"] * (np.where(t["home"], 1.0, -1.0) * t["minutes"] / 48)[:, None])
    size, start = gv.scales(sums, t["season"][begin], range(SCALED, last + 1))
    parts = [{k: v[t["season"] >= WARM] for k, v in t.items()}]
    if actual:
        if arm != "M":
            raise ValueError("actual minutes are a diagnostic of arm M")
        parts.append(entries("played.npz")[0])
    # Games and players numbered by time
    game, begin = np.unique(parts[0]["game"], return_index=True)
    order = np.argsort(begin)
    game, begin = game[order], begin[order]
    place = np.argsort(game)
    who = np.concatenate([p["player"] for p in parts])
    names, back = np.unique(who, return_inverse=True)
    seen = np.full(len(names), 1_000_000)
    np.minimum.at(seen, back, np.concatenate([p["day"] for p in parts]))
    number = np.empty(len(names), dtype=np.int64)
    number[np.argsort(seen, kind="stable")] = np.arange(len(names))
    c = context(upstream, root, game, last)
    made: gv.Games | None = None
    for p in reversed(parts):
        index = place[np.searchsorted(game[place], p["game"])]
        if not (game[index] == p["game"]).all() or (np.diff(index) < 0).any():
            raise ValueError("entries are not in the order of the games")
        made = gv.Games(
            parts[0]["day"][begin], parts[0]["season"][begin], c["y"], c["home"], c["rest"], index,
            number[np.searchsorted(names, p["player"])], np.where(p["home"], 1.0, -1.0) * p["minutes"] / 48,
            p["prior"], scaled(p, weights, size, start, arm), made,
        )  # fmt: skip
    assert made is not None
    return made


@lru_cache(1)
def tuning_games(upstream: Path, root: Path, out: Path, arm: str) -> gv.Games:
    return games_of(upstream, root, out, arm, max(TUNED))


def tried(job: tuple[Path, Path, Path, str, gv.Settings]) -> dict[str, float]:
    """Errors and likelihood of the model's own forecasts of 2009-10 to 2017-18."""
    g = tuning_games(*job[:4])
    made = gv.run(g, job[4])
    square, on, late = (g.y - made.mean) ** 2, np.isin(g.season, TUNED), np.isin(g.season, LATE)
    return {"mse": float(square[on].mean()), "mse 2016-18": float(square[late].mean()),
            "log likelihood": float(made.likelihood[on].sum())}  # fmt: skip


def tune(upstream: Path, root: Path, out: Path, arm: str, workers: int) -> dict[str, Any]:
    known: dict[gv.Settings, dict[str, float]] = {}
    said: dict[str, Any] = {}
    with ProcessPoolExecutor(workers) as pool:

        def loss(some: list[gv.Settings]) -> list[float]:
            new = [s for s in dict.fromkeys(some) if s not in known]
            jobs = [(upstream, root, out, arm, s) for s in new]
            known.update(zip(new, pool.map(tried, jobs), strict=True))
            return [known[s]["mse"] for s in some]

        for name, start, skip in (
            ("best", gv.Settings(), ()),
            ("no player values", gv.Settings(player=0.0), ("player", "player_life")),
            ("no feature corrections", gv.Settings(feature=0.0), ("feature", "feature_life")),
        ):
            grids = tuple(g for g in GRIDS if g.name not in skip)
            best, how = sp.search(start, grids, loss)
            said[name] = {"settings": asdict(best)} | known[best] | {"search": how}
        plain = gv.Settings(player=0.0, feature=0.0)
        loss([plain])
        said["neither"] = known[plain]
    said["settings tried"] = len(known)
    (out / f"tune-{arm}.json").write_text(json.dumps(said, indent=1))
    return said


# --- Ratings and score -------------------------------------------------------------------------------


def values(upstream: Path, skills: Path, root: Path, out: Path, name: str) -> None:
    """Ratings of everyone listed from 2016-17 on, and the model's own forecasts of the games."""
    arm = name.split()[0]
    best = json.loads((out / f"tune-{arm}.json").read_text())["best"]["settings"]
    g = games_of(upstream, root, out, arm, LAST, actual="actual" in name)
    made = gv.run(g, gv.Settings(**best), values=True)
    with np.load(out / "lists.npz") as z:
        late = z["season"] >= WARM
        row, game = z["row"][late], z["game"][late]
    key = first.keys(skills)
    value = np.full((len(key["player"]), 4), np.nan)
    on = row >= 0
    # As the second design: offense, defense, and both of the prior. A margin has only one side
    value[row[on]] = np.column_stack(
        [made.value[on], 0 * made.value[on], g.prior[on], 0 * g.prior[on]]
    )
    folder = out / name
    folder.mkdir()
    np.savez(folder / "ratings.npz", player=key["player"], day=key["day"], value=value)
    of = np.zeros(len(g.y), dtype=np.int64)
    of[g.game] = game
    np.savez(folder / "forecast.npz", game=of, mean=made.mean, spread=made.spread)


def games(upstream: Path, jalen: Path, root: Path, before: Path, out: Path) -> dict[str, Any]:
    """The registered comparison, once: every rating through the same small game model."""
    if (out / "games.json").exists():
        raise SystemExit("the games are scored once")
    folders = {"M": out / "M", "MP": out / "MP", "M actual": out / "M actual", "second": before}
    sums: dict[str, np.ndarray] = {}
    same: np.ndarray | None = None
    for name, folder in folders.items():
        t, _ = first.listed(upstream, jalen, root, folder, LAST)
        same = same if same is not None else t["game"]
        if not (t["game"] == same).all():
            raise ValueError("the arms' games differ")
        sums[name] = t["new"]
        sums.setdefault("apex", t["apex"])
    sums["prior"] = first.listed(upstream, jalen, root, before, LAST, slice(2, 4))[0]["new"]
    both = second.WINDOWS["both"]
    y, week, scored = first.results(upstream, t, both)
    for label, count in (("2018-21", first.GAMES), ("2021-24", second.GAMES)):
        if np.isin(t["season"], second.WINDOWS[label]).sum() != count:
            raise ValueError(f"{label} does not have its {count} games")
    start = int(week[scored].min())
    parts = {k: (k,) for k in sums} | {f"{k} with apex": ("apex", k) for k in ("M", "MP", "M actual", "second")}  # fmt: skip
    forecast = {}
    for name, use in parts.items():
        x = np.column_stack([*(sums[k] for k in use), t["at home"], t["rest"]])
        forecast[name] = sl.head(x, y, week, start, 0, 0.0)
    for name in ("M", "MP"):
        with np.load(folders[name] / "forecast.npz") as z:
            order = np.argsort(z["game"])
            forecast[f"{name} direct"] = z["mean"][order][
                np.searchsorted(z["game"][order], t["game"])
            ]
    opening = np.zeros(len(y), dtype=bool)
    for s in both:
        at = t["season"] == s
        opening |= at & (t["day"] < t["day"][at].min() + 60)
    windows = {k: np.isin(t["season"], v) for k, v in second.WINDOWS.items()}
    windows |= {f"{s - 1}-{s % 100}": t["season"] == s for s in both}
    windows |= {"first 60 days": scored & opening, "later": scored & ~opening}
    said: dict[str, Any] = {}
    for label, some in windows.items():
        square = {k: (y - f)[some] ** 2 for k, f in forecast.items()}
        many = first.drawn(week[some], square, np.ones(int(some.sum())))
        part: dict[str, Any] = {"games": int(some.sum())}
        for k, v in square.items():
            part[k] = {"rmse": float(np.sqrt(v.mean()))}
            for base in ("apex", "second", "prior"):
                gap = np.sqrt(many[k]) - np.sqrt(many[base])
                part[k][f"against {base}"] = [float(np.sqrt(v.mean()) - np.sqrt(square[base].mean())),
                                              *np.quantile(gap, [0.025, 0.975]).tolist()]  # fmt: skip
            part[k]["calibration"] = second.calibration(y[some], forecast[k][some], week[some])
        said[label] = part
    said["routes of M, which decide"] = routes(said, "M")
    said["routes of MP, exploratory"] = routes(said, "MP")
    (out / "games.json").write_text(json.dumps(said, indent=1))
    return said


def routes(said: dict[str, Any], arm: str) -> dict[str, bool]:
    """The registered bars: 2021-24 decides, the other window and both together must agree."""
    alone = {k: said[k][arm]["against apex"] for k in second.WINDOWS}
    blend = {k: said[k][f"{arm} with apex"]["against apex"] for k in second.WINDOWS}
    lead = blend["2021-24"]
    return {
        "alone": all(v[0] <= second.BAR for v in alone.values()),
        "blend": lead[0] <= -second.BAR and lead[2] < 0 and all(v[0] < 0 for v in blend.values()),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--repo-root", type=Path, default=thin.ROOT)
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--arm", default="M", help="M, MP, or for values also 'M actual'")
    parser.add_argument("mode", choices=("lists", "centers", "tune", "values", "games"))
    for name in ("upstream", "jalen", "skills", "second", "out"):
        parser.add_argument(name, type=Path)
    a = parser.parse_args()
    if a.mode == "lists":
        write_lists(a.upstream, a.skills, a.second, a.repo_root, a.out)
    elif a.mode == "centers":
        centers(a.upstream, a.skills, a.second, a.out)
    elif a.mode == "tune":
        print(json.dumps(tune(a.upstream, a.repo_root, a.out, a.arm, a.workers), indent=1))
    elif a.mode == "values":
        values(a.upstream, a.skills, a.repo_root, a.out, a.arm)
    else:
        print(json.dumps(games(a.upstream, a.jalen, a.repo_root, a.second, a.out), indent=1))


if __name__ == "__main__":
    main()
