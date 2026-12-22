"""Score the #831 arms, choose on 2018-19 to 2022-23, then report later seasons once.

``choose`` never prints or stores a later-season score. ``report`` needs the written choice.
"""

from __future__ import annotations

import argparse
import json
import pickle
from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np

from bil.evaluation import m12_frontier as fr
from bil.evaluation import m12_pure_families as pure
from bil.evaluation import m12_strength as st
from bil.evaluation.m12_strength import CHOOSE, Design, FloatArray, Head, Settings
from bil.evaluation.sub13_baseline import STRESS

BASE = Settings()
RATING_ARMS: dict[str, tuple[str, dict[str, float]]] = {
    "day_350": ("R1", {"day": 350.0}),
    "day_175": ("R1", {"day": 175.0}),
    "day_90": ("R1", {"day": 90.0}),
    "past_350": ("R2", {"past_day": 350.0}),
    "past_1400": ("R2", {"past_day": 1400.0}),
    "season_065": ("R3", {"season": 0.65}),
    "season_090": ("R3", {"season": 0.90}),
    "ridge_half": ("R4", {"offense": 2000.0, "defense": 2500.0}),
    "ridge_double": ("R4", {"offense": 8000.0, "defense": 10000.0}),
    "team_2500": ("R5", {"team": 2500.0}),
    "team_40000": ("R5", {"team": 40000.0}),
    "playoff_half": ("R6", {"playoff": 0.5}),
    "playoff_double": ("R6", {"playoff": 2.0}),
}
HEAD_ARMS: dict[str, tuple[str, dict[str, float]]] = {
    "recency_3": ("H1", {"recency": 3.0}),
    "recency_6": ("H1", {"recency": 6.0}),
    "clip_35": ("H2", {"clip": 35.0}),
    "clip_25": ("H2", {"clip": 25.0}),
    "side_ridge_03": ("H3", {"ridge": 0.3}),
    "side_ridge_3": ("H3", {"ridge": 3.0}),
}
EXTRA_ARMS = {"families": "H4", "form_10": "H5", "form_30": "H5", "fast": "H6"}
FACTOR = {**{k: f for k, (f, _) in {**RATING_ARMS, **HEAD_ARMS}.items()}, **EXTRA_ARMS}


def extras(shared: fr.Shared, suite: pure.Suite, fast: Mapping[int, float], v10: FloatArray, names: Sequence[str]) -> FloatArray | None:  # noqa: E501  # fmt: skip
    """The added head columns, in points of home margin."""
    ids = [g.game_id for g in shared.pool]
    error = np.array([g.margin for g in shared.pool]) - v10

    def column(name: str) -> FloatArray:
        if name == "families":
            return np.array([suite.ci_warm_net[i] - suite.warm_net[i] if i in suite.ci_warm_net and i in suite.warm_net else 0.0 for i in ids])  # noqa: E501  # fmt: skip
        if name == "fast":
            return np.array([fast[i] - suite.warm_net[i] if i in fast else 0.0 for i in ids])
        return st.form(shared, error, float(name.split("_")[1]))

    made = [column(n) for n in names if n in EXTRA_ARMS]
    return np.column_stack(made) if made else None


def gap(d: Design, a: FloatArray, b: FloatArray, seasons: Sequence[int]) -> dict[str, Any]:
    """RMSE of ``a`` minus RMSE of ``b``, resampling weeks."""
    at = np.isin(d.season, seasons)
    _, week = np.unique(d.season[at] * 10_000_000 + d.week[at], return_inverse=True)
    n = np.bincount(week).astype(np.float64)
    ea, eb = (np.bincount(week, (m[at] - d.margin[at]) ** 2) for m in (a, b))
    draw = np.random.default_rng(535).integers(0, n.size, (10_000, n.size))
    games = n[draw].sum(1)
    moved = np.sqrt(ea[draw].sum(1) / games) - np.sqrt(eb[draw].sum(1) / games)
    low, high = np.quantile(moved, [0.025, 0.975])
    return {
        "delta": float(np.sqrt(ea.sum() / n.sum()) - np.sqrt(eb.sum() / n.sum())),
        "ci95": [float(low), float(high)],
        "upper99": float(np.quantile(moved, 0.995)),
    }


def rmse(d: Design, m: FloatArray, seasons: Sequence[int]) -> float:
    at = np.isin(d.season, seasons)
    return float(np.sqrt(np.mean((m[at] - d.margin[at]) ** 2)))


def log_loss(d: Design, p: FloatArray, seasons: Sequence[int]) -> float:
    at = np.isin(d.season, seasons)
    q = np.clip(p[at], 1e-12, 1 - 1e-12)
    won = d.margin[at] > 0
    return float(-np.mean(np.where(won, np.log(q), np.log(1 - q))))


def passing(scores: Mapping[str, Mapping[str, Any]], factors: Mapping[str, str]) -> list[str]:
    """Each factor's best arm, kept only if its own 99% interval is below zero."""
    best: dict[str, str] = {}
    for name in scores:
        held = best.get(factors[name])
        if held is None or scores[name]["delta"] < scores[held]["delta"]:
            best[factors[name]] = name
    return [n for n in best.values() if scores[n]["upper99"] < 0]


def choose(shared: fr.Shared, suite: pure.Suite, core: Mapping[str, FloatArray], solver: st.Solver, output: Path) -> None:  # noqa: E501  # fmt: skip
    output.mkdir(parents=True)

    def suite_for(s: Settings) -> pure.Suite:
        return st.rebuild(solver.inputs, solver.ratings(s), suite, shared.avail)

    base = st.design(shared, suite, core)
    v10 = st.margins(base, Head())
    made = {"v10": v10}
    scores: dict[str, Any] = {}

    def score(name: str, margin: FloatArray) -> None:
        made[name] = margin
        scores[name] = gap(base, margin, v10, CHOOSE)
        s = scores[name]
        print(f"{name:15s} {s['delta']:+.4f} [{s['ci95'][0]:+.4f}, {s['ci95'][1]:+.4f}] 99% {s['upper99']:+.4f}", flush=True)  # noqa: E501  # fmt: skip

    print("v10", round(rmse(base, v10, CHOOSE), 4), flush=True)
    for name, (_, change) in HEAD_ARMS.items():
        score(name, st.margins(base, replace(Head(), **change)))
    fast: dict[int, float] = {}
    for name, (_, change) in RATING_ARMS.items():
        other = suite_for(replace(BASE, **change))
        if name == "day_90":
            fast = dict(other.warm_net)
        score(name, st.margins(st.design(shared, other, core), Head()))
    for name in EXTRA_ARMS:
        score(name, st.margins(base, Head(), extras(shared, suite, fast, v10, [name])))
    kept = passing(scores, FACTOR)
    print("passing", kept)
    settings: dict[str, float] = {}
    head: dict[str, float] = {}
    for name in kept:
        settings |= RATING_ARMS.get(name, ("", {}))[1]
        head |= HEAD_ARMS.get(name, ("", {}))[1]
    accepted = False
    if kept:
        new = suite_for(replace(BASE, **settings)) if settings else suite
        d = st.design(shared, new, core)
        margin = st.margins(d, replace(Head(), **head), extras(shared, new, fast, v10, kept))
        score("combined", margin)
        loss = [log_loss(d, st.probabilities(x, m), CHOOSE) for x, m in ((d, margin), (base, v10))]
        scores["combined"]["log_loss"] = loss
        accepted = scores["combined"]["ci95"][1] < 0 and loss[0] <= loss[1] + 0.001
    with (output / "margins.pkl").open("xb") as stream:
        pickle.dump(made, stream)
    with (output / "choice.json").open("x", encoding="utf-8") as text:
        json.dump({"passing": kept, "settings": settings, "head": head, "accepted": bool(accepted),
                   "v10_rmse": rmse(base, v10, CHOOSE), "scores": scores}, text, indent=1)  # fmt: skip
    print("accepted", accepted)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("choose", "report"))
    for flag in ("shared", "suite", "core", "output"):
        parser.add_argument(f"--{flag}", type=Path, required=True)
    parser.add_argument("--solver", type=Path)
    args = parser.parse_args(argv)
    shared = fr.load_shared(args.shared, args.shared, args.shared, args.shared)
    suite = pure.load_suite(args.suite)
    with args.core.open("rb") as stream:
        core = pickle.load(stream)  # noqa: S301 - private cache of v10's older arms
    if args.command == "choose":
        solver = st.Solver(args.solver)
        try:
            choose(shared, suite, core, solver, args.output)
        finally:
            solver.close()
        return 0
    json.loads((args.output / "choice.json").read_text())
    with (args.output / "margins.pkl").open("rb") as stream:
        made = pickle.load(stream)  # noqa: S301 - written above
    d = st.design(shared, suite, core)
    report: dict[str, Any] = {n: {str(s): gap(d, m, made["v10"], s if isinstance(s, tuple) else (s,)) for s in (STRESS, *STRESS)} for n, m in made.items() if n != "v10"}  # noqa: E501  # fmt: skip
    report["rmse"] = {n: rmse(d, m, STRESS) for n, m in made.items()}
    with (args.output / "report.json").open("x", encoding="utf-8") as text:
        json.dump(report, text, indent=1)
    for n, block in report.items():
        if n != "rmse":
            print(n, *(f"{k}: {v['delta']:+.4f} [{v['ci95'][0]:+.4f},{v['ci95'][1]:+.4f}]" for k, v in block.items()))  # noqa: E501  # fmt: skip
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
