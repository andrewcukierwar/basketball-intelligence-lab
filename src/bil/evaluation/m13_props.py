"""Are player-stat chances, alone and together, right often enough to publish? (#800)

``python -m bil.evaluation.m13_props --config FILE --night DIR --inputs FILE --output DIR``.
``--night`` is a finished nightly folder: it holds the live pipeline's walk-forward inputs for
every past game. ``--inputs`` is #839's file, for the skills the simulator needs.

For each game of 2021-22 to 2025-26 it makes the stat lines and simulator draws the site would
have shown, picks random over and under questions, and scores four answers:

* ``apart``: each leg's own line, multiplied as if the legs were unrelated;
* ``drawn``: how often the simulator's draws have all legs;
* ``matched``: the same after giving each player's draws the exact spread of the stat line, so the
  draws only supply the order;
* ``linked``: ``apart`` times what the draws say the link between the legs is worth, kept inside
  what the legs' own chances allow. One leg alone always has the line's chance.

The first two seasons choose one answer for questions made of legs and one for sums. ``GATES`` were
set before any later season was scored. The first run had no unders, five legs, stacks or
``linked``, and everything passed; no gate has changed since.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from datetime import date
from multiprocessing import get_context
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bil.data import season_extension as extension
from bil.evaluation import m12_anchored as anchored
from bil.evaluation import m12_line_minutes as lm
from bil.evaluation import m12_lines as ml
from bil.evaluation import m12_live_season as live
from bil.evaluation import m12_pure_families as pure
from bil.evaluation.sub13_development import private_output, write
from bil.live import heads
from bil.live.steps import Config, enter
from bil.models.m12_anchored_sim import Constants

FloatArray = NDArray[np.float64]
SEASONS, CHOOSE = (2021, 2022, 2023, 2024, 2025), (2021, 2022)
DRAWS = 2000
PLAYS = 12.0  # projected minutes that make a player worth a question
SUMS = {"pra": (0, 1, 2), "pr": (0, 1), "pa": (0, 2), "ra": (1, 2), "stocks": (4, 5)}
#: DraftKings' published scoring, in the order of ``STATS``
DFS = np.array([1.0, 1.25, 1.5, 0.5, 2.0, 2.0, -0.5, 0.0])
TENS = [0, 1, 2, 4, 5]  # two of these at 10 or more add 1.5 points, and three add 3 more
LEGS = ("one leg", "same player", "teammates", "opponents", "player and win", "player and total",
        "three legs", "five legs")  # fmt: skip
ADDED = ("sum", "fantasy points", "stack")
KINDS = (*LEGS, *ADDED)
ARMS = ("apart", "drawn", "matched", "linked")
#: a kind is shown only if the later seasons stay inside these
GATES = {"average": 0.01, "bin": 0.03, "bins": 10, "smallest_bin": 1000}


def matched(draws: NDArray[Any], active: NDArray[np.bool_], cdf: Sequence[FloatArray],
            rng: np.random.Generator) -> NDArray[np.int64]:  # fmt: skip
    """``draws`` (draws x players x stats) with each stat's spread replaced by the line's.

    The order of a player's draws is kept, and ties are broken at random. Draws in which the
    player sits out stay zero: a line only speaks about games the player appears in.
    """
    out = np.zeros(draws.shape, dtype=np.int64)
    for p in range(draws.shape[1]):
        at = np.flatnonzero(active[:, p])
        if not at.size:
            continue
        u = (np.arange(at.size) + 0.5) / at.size
        for s, table in enumerate(cdf):
            order = np.lexsort((rng.random(at.size), draws[at, p, s]))
            out[at[order], p, s] = np.searchsorted(table[p], u, side="left")
    return out


def fantasy(x: NDArray[Any]) -> FloatArray:
    """DraftKings points of box scores (last axis ``STATS``)."""
    tens = (x[..., TENS] >= 10).sum(-1)
    return np.asarray(x @ DFS + 1.5 * (tens >= 2) + 3.0 * (tens >= 3))


def linked(own: Sequence[float], single: Sequence[float], both: float) -> float:
    """The lines' chances ``own``, joined as the draws join ``single`` into ``both``."""
    p = float(np.prod(own) * both / max(float(np.prod(single)), 1e-9))
    return float(np.clip(p, max(0.0, sum(own) - len(own) + 1), min(own)))


def reach(cdf: FloatArray, share: float) -> tuple[int, float]:
    """The count that is reached with a chance closest to ``share``, and that chance."""
    chance = 1 - np.concatenate([[0.0], cdf[:-1]])  # of at least 0, 1, 2, ...
    k = 1 + int(np.argmin(np.abs(chance[1:] - share)))
    return k, float(chance[k])


_HELD: dict[str, Any] = {}


def _start(folder: Path) -> None:
    _HELD["t"] = anchored.load(folder / "table.npz")
    _HELD["cdf"] = [np.load(folder / f"{s}.npy", mmap_mode="r") for s in ml.STATS]
    _HELD["k"] = Constants.load(json.loads((folder / "constants.json").read_text()))
    _HELD["games"] = {}
    for season in SEASONS:
        for g in anchored.games_of(_HELD["t"], [season]):
            _HELD["games"][g.game_id] = g


def one_game(i: int) -> list[tuple[Any, ...]]:
    """Questions about one game: kind, the three answers, and what happened."""
    g, t = _HELD["games"][i], _HELD["t"]
    d = heads.simulate(g, _HELD["k"], DRAWS)
    rng = np.random.default_rng((800, i))
    raw, new, tables = [], [], []
    for side in (0, 1):
        cdf = [np.asarray(c[g.rows[side]], dtype=np.float64) for c in _HELD["cdf"]]
        raw.append(d.players[side])
        new.append(matched(d.players[side], d.active[side], cdf, rng))
        tables.append(cdf)
    people = [
        (side, p) for side in (0, 1) for p, r in enumerate(g.rows[side])
        if t["played"][r] and t["minutes"][r] >= PLAYS
    ]  # fmt: skip
    real = {(s, p): t["actual"][g.rows[s][p]] for s, p in people}
    place = int(np.flatnonzero(t["g_id"] == i)[0])
    won, scored = t["g_result"][place]
    chance = float(t["g_chance"][place])
    margin = d.points[:, 0] - d.points[:, 1]
    total = d.points.sum(1)
    out: list[tuple[Any, ...]] = []

    def leg(who: tuple[int, int], stat: int) -> tuple[Any, ...]:
        """Draws in which the player appears, the leg in both kinds of draws, its chance, truth."""
        side, p = who
        k, own = reach(tables[side][stat][p], rng.uniform(0.15, 0.85))
        found = raw[side][:, p, stat] >= k, new[side][:, p, stat] >= k
        truth = bool(real[who][stat] >= k)
        if rng.random() < 0.5:  # fewer than k
            found, own, truth = (~found[0], ~found[1]), 1 - own, not truth
        return (d.active[side][:, p], *found, own, truth)

    def ask(kind: str, legs: Sequence[tuple[Any, ...]], apart: float | None = None) -> None:
        seen = np.all([x[0] for x in legs], axis=0)
        if seen.sum() < DRAWS / 4:
            return
        drawn, new_ = (float(np.all([x[j] for x in legs], axis=0)[seen].mean()) for j in (1, 2))
        own = [x[3] for x in legs]
        if apart is None:
            apart = float(np.prod(own))
            join = linked(own, [float(x[1][seen].mean()) for x in legs], drawn)
        else:
            join = drawn  # a sum has no line of its own
        out.append((KINDS.index(kind), apart, drawn, new_, join, all(x[4] for x in legs)))

    always = np.ones(DRAWS, dtype=bool)
    # A win is the draws' best margins, as many as the forecast's chance says.
    order = np.argsort(np.argsort(margin + 1e-3 * rng.random(DRAWS)))
    home_wins = order >= round(DRAWS * (1 - chance))
    for who in people:
        side, p = who
        there = d.active[side][:, p]
        for stat in range(len(ml.STATS)):
            ask("one leg", [leg(who, stat)])
        for parts in SUMS.values():
            x, y = raw[side][:, p, parts].sum(1), new[side][:, p, parts].sum(1)
            k = max(1, int(np.quantile(y[there], rng.uniform(0.15, 0.85), method="nearest")))
            apart = _unrelated([tables[side][s][p] for s in parts], k)
            ask(
                "sum",
                [(there, x >= k, y >= k, apart, bool(real[who][list(parts)].sum() >= k))],
                apart,
            )
        f, h = fantasy(raw[side][:, p]), fantasy(new[side][:, p])
        edge = float(np.quantile(h[there], rng.uniform(0.15, 0.95)))
        mix = fantasy(np.column_stack([rng.permutation(new[side][there, p, s]) for s in range(8)]))
        apart = float((mix >= edge).mean())
        ask("fantasy points",
            [(there, f >= edge, h >= edge, apart, bool(fantasy(real[who]) >= edge))], apart)  # fmt: skip
        a, b = rng.choice(4, 2, replace=False)
        ask("same player", [leg(who, int(a)), leg(who, int(b))])
        win = home_wins if side == 0 else ~home_wins
        own = chance if side == 0 else 1 - chance
        ask("player and win", [leg(who, int(rng.integers(4))),
                               (always, win, win, own, bool(won) == (side == 0))])  # fmt: skip
        edge = float(np.quantile(total, rng.uniform(0.2, 0.8)))
        over = total > edge
        ask("player and total",
            [leg(who, int(rng.integers(4))), (always, over, over, float(over.mean()), bool(scored > edge))])  # fmt: skip
    sides = [[w for w in people if w[0] == s] for s in (0, 1)]
    for _ in range(6):
        for mine in sides:
            if len(mine) >= 2:
                a, b = rng.choice(len(mine), 2, replace=False)
                ask("teammates", [leg(mine[a], int(rng.integers(4))), leg(mine[b], int(rng.integers(4)))])  # noqa: E501  # fmt: skip
        if sides[0] and sides[1]:
            pair = [m[int(rng.integers(len(m)))] for m in sides]
            ask("opponents", [leg(w, int(rng.integers(4))) for w in pair])
        for kind, size in (("three legs", 3), ("five legs", 5)):
            if len(people) >= size:
                some = rng.choice(len(people), size, replace=False)
                ask(kind, [leg(people[j], int(rng.integers(4))) for j in some])
        for pool in (*sides, people):  # the best nights of two or three players together
            if len(pool) < 3:
                continue
            who_ = [pool[j] for j in rng.choice(len(pool), int(rng.integers(2, 4)), replace=False)]
            seen = np.all([d.active[s][:, p] for s, p in who_], axis=0)
            if seen.sum() < DRAWS / 4:
                continue
            f, h = (np.sum([fantasy(v[s][:, p]) for s, p in who_], axis=0) for v in (raw, new))
            edge = float(np.quantile(h[seen], rng.uniform(0.5, 0.97)))
            parts_ = [rng.permutation(fantasy(new[s][:, p])[d.active[s][:, p]]) for s, p in who_]
            size = min(len(v) for v in parts_)
            apart = float((np.sum([v[:size] for v in parts_], axis=0) >= edge).mean())
            got = sum(float(fantasy(real[w])) for w in who_) >= edge
            ask("stack", [(seen, f >= edge, h >= edge, apart, got)], apart)
    return [(i, *r) for r in out]


def _unrelated(tables: Sequence[FloatArray], k: int) -> float:
    """The chance that unrelated counts add up to at least ``k``."""
    whole = np.ones(1)
    for c in tables:
        whole = np.convolve(whole, np.diff(np.concatenate([[0.0], c])))
    return float(whole[k:].sum())


def prepare(c: Config, night: Path, inputs: Path, folder: Path) -> None:
    """The live pipeline's lines, minutes and game forecasts for every past game."""
    season = enter(argparse.Namespace(folder=night))
    shared = live.load(night / "shared.pkl")
    saved = json.loads((night / "joint.json").read_text())[c.model]
    totals = json.loads((night / "totals.json").read_text())[c.totals]
    env = heads.environment(
        shared, pure.load_suite(night / "suite.pkl").weeks, season / "data",
        {int(k): v[0] for k, v in saved.items()}, {int(k): v for k, v in totals.items()},
    )  # fmt: skip
    rows: dict[str, Any] = ml.load_rows(night / "rows.npz")
    given = env.for_lines()
    rows["environment"] = np.array([given.get(int(i), [np.nan] * 4) for i in rows["game_id"]])
    minutes = lm.columns(rows, live.load(night / "learned.pkl")["projected"]["trees"], live.load(night / "played.pkl"))  # noqa: E501  # fmt: skip
    at = np.flatnonzero(np.isin(rows["season"], SEASONS))
    old = anchored.load(inputs)
    for name in ("game_id", "player_id"):
        if not np.array_equal(old[name], rows[name][at]):
            raise ValueError("the skills are for other rows")
    found = heads.lines(
        {**rows, "minutes": minutes["played"]}, json.loads(c.line_picks.read_text())["stats"], at
    )
    folder.mkdir(parents=True)
    for s, f in zip(ml.STATS, found, strict=True):
        np.save(folder / f"{s}.npy", f["cdf"].astype(np.float32))
    where = {g.game_id: i for i, g in enumerate(env.games)}
    ids = [int(i) for i in np.unique(rows["game_id"][at]) if np.isfinite(env.total[where[int(i)]])]
    places = [where[i] for i in ids]
    t: dict[str, Any] = {n: rows[n][at] for n in (
        "game_id", "season", "week", "home", "uncertain", "played", "actual", "player_id")}  # fmt: skip
    t |= {
        "minutes": minutes["trees"][at], "lines": np.column_stack([f["mean"] for f in found]),
        "skills": old["skills"], "g_id": np.array(ids),
        "g_anchor": np.array([((env.total[i] + env.margin[i]) / 2,
                               (env.total[i] - env.margin[i]) / 2, env.pace[i]) for i in places]),
        "g_chance": np.array([saved[str(i)][1] for i in ids]),
        "g_result": old["g_actual"][np.searchsorted(old["g_id"], ids)][:, :2] @ [[1, 1], [-1, 1]],
    }  # fmt: skip
    t["g_result"][:, 0] = t["g_result"][:, 0] > 0
    keep = np.isin(t["game_id"], ids)
    if not keep.all():
        raise ValueError("a past game has no totals")
    np.savez(folder / "table.npz", **t)
    constants = json.loads(c.sim_constants.read_text())["constants"]["anchored"]
    write(folder / "constants.json", constants)


def bins(p: FloatArray, y: NDArray[np.bool_], n: int = GATES["bins"]) -> list[dict[str, float]]:  # type: ignore[assignment]  # noqa: E501
    """Forecast and actual rates in tenths of the scale."""
    at = np.minimum((p * n).astype(int), n - 1)
    return [
        {"from": j / n, "questions": int((at == j).sum()), "forecast": float(p[at == j].mean()),
         "actual": float(y[at == j].mean())}
        for j in range(n) if (at == j).any()
    ]  # fmt: skip


def card(p: FloatArray, y: NDArray[np.bool_]) -> dict[str, Any]:
    q = np.clip(p, 1e-3, 1 - 1e-3)
    table = bins(p, y)
    large = [
        abs(b["forecast"] - b["actual"]) for b in table if b["questions"] >= GATES["smallest_bin"]
    ]  # noqa: E501
    return {
        "questions": len(y), "log_loss": float(-np.log(np.where(y, q, 1 - q)).mean()),
        "brier": float(((p - y) ** 2).mean()), "forecast": float(p.mean()),
        "actual": float(y.mean()), "largest_bin_gap": max(large, default=0.0), "bins": table,
    }  # fmt: skip


def score(rows: NDArray[np.float64], seasons: Mapping[int, int]) -> dict[str, Any]:
    when = np.array([seasons[int(i)] for i in rows[:, 0]])
    early = np.isin(when, CHOOSE)
    cards: dict[str, Any] = {}
    for j, kind in enumerate(KINDS):
        at = rows[:, 1] == j
        cards[kind] = {
            period: {arm: card(rows[at & m, 2 + a], rows[at & m, 2 + len(ARMS)] > 0)
                     for a, arm in enumerate(ARMS)}
            for period, m in (("choose", early), ("later", ~early))
        }  # fmt: skip

    def chosen(kinds: Sequence[str], arms: Sequence[str]) -> str:
        """The answer with the lowest log loss, every kind counting the same."""
        return min(arms, key=lambda a: sum(cards[k]["choose"][a]["log_loss"] for k in kinds))

    arm = dict.fromkeys(LEGS, chosen(LEGS[1:], ARMS[1:]))
    arm |= dict.fromkeys(ADDED, chosen(ADDED, ARMS[1:3]))
    arm["one leg"] = "apart"  # the published line
    for kind, c in cards.items():
        later = c["later"][arm[kind]]
        c["arm"] = arm[kind]
        c["passes"] = bool(
            abs(later["forecast"] - later["actual"]) <= GATES["average"]
            and later["largest_bin_gap"] <= GATES["bin"]
            and (kind == "one leg" or later["log_loss"] < c["later"]["apart"]["log_loss"])
        )
    return cards


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("config", "night", "inputs", "output"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--workers", type=int, default=6)
    a = parser.parse_args()
    private_output(a.output / "results.json")  # the inputs may be there from an earlier run
    extension.register(a.night / "season")
    made = a.output / "inputs"
    if not (made / "constants.json").exists():
        prepare(Config.load(a.config), a.night, a.inputs, made)
    t = anchored.load(made / "table.npz")
    seasons = dict(zip(t["game_id"].tolist(), t["season"].tolist(), strict=True))
    with ProcessPoolExecutor(
        a.workers, mp_context=get_context("spawn"), initializer=_start, initargs=(made,)
    ) as pool:
        rows = np.array([r for rs in pool.map(one_game, t["g_id"].tolist(), chunksize=20) for r in rs],
                        dtype=np.float64)  # fmt: skip
    np.save(a.output / "questions.npy", rows)
    found = score(rows, seasons)
    write(a.output / "results.json", {
        "made": date.today().isoformat(), "draws": DRAWS, "gates": GATES, "kinds": found,
    })  # fmt: skip
    for kind, r in found.items():
        print(kind, r["arm"], "PASS" if r["passes"] else "FAIL")
        for period in ("choose", "later"):
            print("  ", period, {arm: tuple(round(c[k], 4) for k in ("log_loss", "forecast", "actual", "largest_bin_gap"))  # noqa: E501
                                 for arm, c in r[period].items()})  # fmt: skip


if __name__ == "__main__":
    main()
