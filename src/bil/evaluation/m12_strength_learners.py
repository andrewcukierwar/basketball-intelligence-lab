"""Second-round #831 arms: roster shape and gradient-boosted trees."""

from __future__ import annotations

import argparse
import json
import pickle
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np

from bil.evaluation import m12_frontier as fr
from bil.evaluation import m12_pure_families as pure
from bil.evaluation import m12_strength as st
from bil.evaluation import m12_strength_run as run
from bil.evaluation.m12_strength import CHOOSE, Design, FloatArray, Head
from bil.evaluation.sub13_baseline import STRESS

FIRST = 2016  # v10's own ratings start here
ARMS = {"shape": "N1", "boost_residual": "N2", "boost_blend": "N3"}
TREES: dict[str, Any] = {
    "objective": "regression", "learning_rate": 0.02, "num_leaves": 7, "min_data_in_leaf": 200,
    "feature_fraction": 0.5, "bagging_fraction": 0.7, "bagging_freq": 1, "lambda_l2": 10.0,
    "verbosity": -1, "deterministic": True, "force_row_wise": True, "num_threads": 4,
}  # fmt: skip


def profile(minutes: Mapping[int, float], rating: Mapping[int, float], cold: float) -> FloatArray:
    """Best player, top three, bench, spread and top-three minute share for one team."""
    m = np.array([v for v in minutes.values() if v > 0])
    r = np.array([rating.get(p, cold) for p, v in minutes.items() if v > 0])
    value = np.sort(m / 48 * r)[::-1]
    by_minutes = np.argsort(-m, kind="stable")
    mean = float(m @ r / m.sum())
    return np.array([
        value[0], value[:3].sum(), (m / 48 * r)[by_minutes[8:]].sum(),
        np.sqrt(m @ (r - mean) ** 2 / m.sum()), 10 * m[np.argsort(-r, kind="stable")[:3]].sum() / m.sum(),
    ])  # noqa: E501  # fmt: skip


def shape(shared: fr.Shared, inputs: st.Inputs, made: Mapping[int, Any]) -> FloatArray:
    ids = {g.game_id: i for i, g in enumerate(shared.pool)}
    out = np.zeros((len(ids), 5))
    for week in inputs.weeks:
        _, _, o, dfn = next(r for c, r in made[week.season] if c == week.cutoff)
        net = (o + dfn).mean(1)
        rating = {int(inputs.pids[p]): float(v) for p, v in zip(week.active, net, strict=True)}
        cold = float(np.percentile(net, 15))
        for game in week.games:
            home, away = (profile(inputs.minutes[game, t], rating, cold) for t in inputs.sides[game])  # noqa: E501  # fmt: skip
            out[ids[game]] = home - away
    return out


def boosted(d: Design, x: FloatArray, target: FloatArray) -> FloatArray:
    """Season-ahead forecasts from trees fitted on finished seasons only."""
    import lightgbm as lgb  # type: ignore[import-not-found,import-untyped,unused-ignore]

    out = np.zeros(target.size)
    for season in range(FIRST + 1, int(np.max(d.season)) + 1):
        now = d.season == season
        train = (d.season >= FIRST) & (d.season < season) & (d.known < int(np.min(d.day[now])))
        data = lgb.Dataset(x[train], target[train], free_raw_data=False)
        for seed in range(5):
            made = lgb.train({**TREES, "seed": seed}, data, 300).predict(x[now])
            out[now] += np.asarray(made, dtype=np.float64) / 5
    return out


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("shared", "suite", "core", "solver", "output"):
        parser.add_argument(f"--{flag}", type=Path, required=True)
    args = parser.parse_args(argv)
    shared = fr.load_shared(args.shared, args.shared, args.shared, args.shared)
    with args.core.open("rb") as stream:
        core = pickle.load(stream)  # noqa: S301 - private cache of v10's older arms
    solver = st.Solver(args.solver)
    try:
        made = solver.ratings(st.Settings())
    finally:
        solver.close()
    d = st.design(shared, pure.load_suite(args.suite), core)
    v10 = st.margins(d, Head())
    extra = shape(shared, solver.inputs, made)
    x = np.column_stack([d.x[:, 1:], extra])
    arms = {
        "shape": st.margins(d, Head(), extra),
        "boost_residual": v10 + boosted(d, x, d.margin - v10),
        "boost_blend": 0.5 * (v10 + boosted(d, x, d.margin)),
    }
    scores = {n: run.gap(d, m, v10, CHOOSE) for n, m in arms.items()}
    kept = run.passing(scores, ARMS)
    args.output.mkdir(parents=True)
    with (args.output / "margins.pkl").open("xb") as stream:
        pickle.dump({"v10": v10, **arms}, stream)
    with (args.output / "choice.json").open("x", encoding="utf-8") as text:
        json.dump({"passing": kept, "scores": scores}, text, indent=1)
    later = {n: run.gap(d, m, v10, STRESS) for n, m in arms.items()}
    with (args.output / "report.json").open("x", encoding="utf-8") as text:
        json.dump(later, text, indent=1)
    print("passing", kept)
    for n in arms:
        print(n, "choose", scores[n], "later", later[n])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
