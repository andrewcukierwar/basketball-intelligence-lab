"""Are player-stat chances, alone and together, right often enough to publish? (#800)

``python -m bil.evaluation.m13_props --config FILE --night DIR --inputs FILE --output DIR``.
``--night`` is a finished nightly folder: it holds the live pipeline's walk-forward inputs for
every past game. ``--inputs`` is #839's file, for the skills the simulator needs.

For each game of 2021-22 to 2025-26 it makes the draws the nightly ``props`` step would have
saved, asks ``bil.site.props`` random questions, and compares the answers with what happened. So
the code and the draws are the published ones. The first two seasons decide what to correct or
leave out. ``GATES`` were set before the first run, and every kind of question must pass them on
the later three seasons to be offered.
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
from bil.live.steps import PROP_DRAWS, Config, enter
from bil.models.m12_anchored_sim import Constants
from bil.site import props

FloatArray = NDArray[np.float64]
SEASONS, CHOOSE = (2021, 2022, 2023, 2024, 2025), (2021, 2022)
TOGETHER = ("same player", "teammates", "opponents", "player and total", "three", "four", "five")
STACKS = ("stack of two", "stack of three")
#: kinds in which something is counted together, so that must forecast better than multiplying
LINKED = ("same player", "player and total", "three", "four", "five")
KINDS = (*props.ASKED, props.TOTAL, *TOGETHER, *STACKS)
#: a kind is offered only if the later seasons stay inside these
GATES = {"average": 0.01, "bin": 0.03, "bins": 10, "smallest_bin": 1000}

_HELD: dict[str, Any] = {}


def _start(folder: Path) -> None:
    _HELD["t"] = anchored.load(folder / "table.npz")
    _HELD["k"] = Constants.load(json.loads((folder / "constants.json").read_text()))
    _HELD["games"] = {
        g.game_id: g for season in SEASONS for g in anchored.games_of(_HELD["t"], [season])
    }


def truth(box: Sequence[int], stat: str) -> float:
    """The stat in a real box score."""
    if stat == props.FANTASY:
        return props.fantasy([int(v) for v in box]) / 4
    return float(sum(box[s] for s in props.SUMS.get(stat) or (props.STATS.index(stat),)))


def one_game(i: int) -> list[tuple[float, ...]]:
    """Random questions about one game: kind, answer, answer if unrelated, what happened."""
    g, t = _HELD["games"][i], _HELD["t"]
    order = np.concatenate(g.rows)
    d = props.Draws(
        heads.packed(heads.simulate(g, _HELD["k"], PROP_DRAWS), i), order.tolist(), PROP_DRAWS
    )
    rng = np.random.default_rng((800, i))
    home = set(g.rows[0].tolist())
    people = [int(r) for r in order if t["played"][r] and t["minutes"][r] >= props.PLAYS]
    sides = [[r for r in people if (r in home) == s] for s in (True, False)]
    scored = float(t["g_result"][int(np.flatnonzero(t["g_id"] == i)[0])][1])
    total = sorted(d.total())
    held: dict[tuple[int, str], list[float]] = {}
    out: list[tuple[float, ...]] = []

    def number(ordered: Sequence[float]) -> float:
        return max(0.5, ordered[int(rng.uniform(props.RARE, 1 - props.RARE) * len(ordered))])

    def leg(who: int | None, stat: str) -> dict[str, Any]:
        over = bool(rng.random() < 0.5)
        if who is None:
            return {"stat": props.TOTAL, "over": over, "at": number(total)}
        if (who, stat) not in held:
            held[who, stat] = props.ordered(d, who, stat)
        return {"player": who, "stat": stat, "over": over, "at": number(held[who, stat])}

    def any_stat() -> str:
        return str(rng.choice(props.ASKED))

    def ask(kind: str, legs: list[dict[str, Any]]) -> None:
        try:
            made = props.together(d, legs)
        except props.Unanswerable:
            return
        happened = all(
            ((scored if x["stat"] == props.TOTAL else truth(t["actual"][x["player"]], x["stat"]))
             >= x["at"]) == x["over"] for x in legs
        )  # fmt: skip
        out.append(
            (i, KINDS.index(kind), made["all"], made["unrelated"], happened, legs[0]["over"])
        )

    def some(pool: Sequence[int], n: int) -> list[int]:
        return [pool[j] for j in rng.choice(len(pool), n, replace=False)]

    for who in people:
        for stat in props.ASKED:
            ask(stat, [leg(who, stat)])
        for _ in range(2):
            two = rng.choice(props.ASKED, 2, replace=False)
            ask("same player", [leg(who, str(s)) for s in two])
        ask("player and total", [leg(who, any_stat()), leg(None, "")])
    for _ in range(4):
        ask(props.TOTAL, [leg(None, "")])
    for _ in range(12):
        for mine in sides:
            if len(mine) >= 2:
                ask("teammates", [leg(w, any_stat()) for w in some(mine, 2)])
        if all(sides):
            ask("opponents", [leg(some(m, 1)[0], any_stat()) for m in sides])
        if len(people) < 3:
            continue
        for kind, n in (("three", 3), ("four", 4), ("five", 5)):
            # Anything the page allows: a player may come back, and the total may join in.
            ask(kind, [leg(None, "") if rng.random() < 0.1 else leg(some(people, 1)[0], any_stat())
                       for _ in range(n)])  # fmt: skip
        for kind, n in zip(STACKS, (2, 3), strict=True):
            # Half of them teammates, as people stack; at the numbers the page shows.
            pool = sides[int(rng.integers(2))] if rng.random() < 0.5 else people
            if len(pool) < n:
                continue
            who_ = some(pool, n)
            try:
                made = props.stack(d, who_)
            except props.Unanswerable:
                continue
            level = int(rng.choice(props.LEVELS))
            edge = made[f"p{level:02d}"]
            got = sum(truth(t["actual"][w], props.FANTASY) for w in who_) >= edge
            chance = props.above(d, who_, edge)
            out.append((i, KINDS.index(kind), chance, chance, got, True))
    return out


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
        "g_result": old["g_actual"][np.searchsorted(old["g_id"], ids)][:, :2] @ [[1, 1], [-1, 1]],
    }  # fmt: skip
    t["g_result"][:, 0] = t["g_result"][:, 0] > 0
    keep = np.isin(t["game_id"], ids)
    if not keep.all():
        raise ValueError("a past game has no totals")
    np.savez(folder / "table.npz", **t)
    constants = json.loads(c.sim_constants.read_text())["constants"]["anchored"]
    write(folder / "constants.json", constants)


def bins(p: FloatArray, y: NDArray[np.bool_]) -> list[dict[str, float]]:
    """Forecast and actual rates in tenths of the scale."""
    n = int(GATES["bins"])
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
        "forecast": float(p.mean()), "actual": float(y.mean()),
        "largest_bin_gap": max(large, default=0.0), "bins": table,
        "largest_small_bin_gap": max(
            (abs(b["forecast"] - b["actual"]) for b in table
             if 100 <= b["questions"] < GATES["smallest_bin"]), default=0.0),
    }  # fmt: skip


def inside(c: Mapping[str, Any], alone: float | None) -> bool:
    """``alone`` is the log loss of multiplying the legs, where the page counts some together."""
    return bool(
        abs(c["forecast"] - c["actual"]) <= GATES["average"]
        and c["largest_bin_gap"] <= GATES["bin"]
        and (alone is None or c["log_loss"] < alone)
    )


def score(rows: NDArray[np.float64], seasons: Mapping[int, int]) -> dict[str, Any]:
    early = np.isin([seasons[int(i)] for i in rows[:, 0]], CHOOSE)
    out: dict[str, Any] = {}
    for j, kind in enumerate(KINDS):
        found: dict[str, Any] = {}
        for period, m in (("choose", early), ("later", ~early)):
            r = rows[m & (rows[:, 1] == j)]
            c = card(r[:, 2], r[:, 4] > 0)
            alone = card(r[:, 3], r[:, 4] > 0)["log_loss"] if kind in LINKED else None  # noqa: E501
            found[period] = c | {"unrelated_log_loss": alone, "passes": inside(c, alone)}
            if kind in props.ASKED:  # not a gate: errors that cancel between the two directions
                up = r[:, 5] > 0
                reach = card(np.where(up, r[:, 2], 1 - r[:, 2]), (r[:, 4] > 0) == up)
                found[period]["at_least"] = {k: reach[k] for k in ("largest_bin_gap", "bins")}
        out[kind] = found
    return out


def correction(rows: NDArray[np.float64], seasons: Mapping[int, int], stat: str) -> list[float]:
    """The two numbers of ``heads.MEND`` for ``stat``, fitted on the first two seasons."""
    early = np.isin([seasons[int(i)] for i in rows[:, 0]], CHOOSE)
    r = rows[early & (rows[:, 1] == KINDS.index(stat))]
    # Questions run both ways, but the correction is about reaching a number: see ``over``.
    p = np.clip(np.where(r[:, 5] > 0, r[:, 2], 1 - r[:, 2]), 1e-3, 1 - 1e-3)
    y = np.where(r[:, 5] > 0, r[:, 4], 1 - r[:, 4])
    x = np.column_stack([np.ones(len(p)), np.log(p / (1 - p))])
    beta = np.array([0.0, 1.0])
    for _ in range(30):
        q = 1 / (1 + np.exp(-x @ beta))
        beta += np.linalg.solve((x.T * (q * (1 - q))) @ x, x.T @ (y - q))
    return [round(float(b), 4) for b in beta]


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
        "made": date.today().isoformat(), "draws": PROP_DRAWS, "gates": GATES, "kinds": found,
        "mend": {k: list(v) for k, v in heads.MEND.items()},
        "correction_from_here": {s: correction(rows, seasons, s) for s in props.STATS},
    })  # fmt: skip
    for kind, r in found.items():
        for period, c in r.items():
            print(f"{kind:17} {period:7} {'pass' if c['passes'] else 'FAIL'} {c['questions']:7} "
                  + " ".join(f"{c[k]:.4f}" for k in ("forecast", "actual", "largest_bin_gap", "log_loss"))  # noqa: E501
                  + (f" {c['unrelated_log_loss']:.4f}" if c["unrelated_log_loss"] else ""))  # fmt: skip


if __name__ == "__main__":
    main()
