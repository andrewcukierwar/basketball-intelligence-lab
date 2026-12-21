"""Grade a single prior-season passing hypothesis on the #728 development panel (#738)."""

from __future__ import annotations

import argparse
import json
from collections.abc import Mapping, Sequence
from itertools import combinations
from pathlib import Path
from typing import Any

import numpy as np

from bil.data.sub13_reports import load_reports
from bil.evaluation.m12_panels import paired_bootstrap
from bil.evaluation.sub13_baseline import DEV, Forecast, load_pool, score_b
from bil.evaluation.sub13_development import (
    digest,
    metrics,
    private_output,
    provenance,
    subset,
    write,
)
from bil.evaluation.sub13_passing import ARMS, corrections, design, load_priors
from bil.evaluation.sub13_rotation import Game, rotation, substitute
from bil.evaluation.sub13_stress import LOCK, PIN, read_decision
from bil.evaluation.sub13_workload import minute_report, workloads
from bil.models import m12_direct_margin_v2 as v2
from bil.models.rapm.multiseason import REPO_ROOT
from bil.models.team_outcomes import BoxIndex

SOURCES = (
    "docs/research/sub13-passing-protocol.md",
    "src/bil/evaluation/sub13_passing.py",
    "src/bil/evaluation/sub13_passing_screen.py",
    "src/bil/evaluation/m12_panels.py",
    "src/bil/evaluation/sub13_stress.py",
    "src/bil/features/lagged_tracking.py",
    "src/bil/features/box.py",
    "src/bil/features/box_build.py",
    "src/bil/models/lebron/luck.py",
    "tests/test_sub13_passing.py",
)


def paired(
    games: Sequence[Game], forecasts: Mapping[str, Mapping[int, Forecast]]
) -> dict[str, Any]:
    actual = np.array([g.margin for g in games])
    weeks = np.array([g.week_monday_ord for g in games], dtype=np.int64)
    pred = {k: np.array([f[g.game_id].margin for g in games]) for k, f in forecasts.items()}
    return {
        f"{arm}_minus_{control}": paired_bootstrap(
            actual, pred[arm], pred[control], weeks, draws=10000, seed=535
        )
        for control, arm in combinations(("rotation", *ARMS), 2)
    }


def gates(
    scores: Mapping[str, Any], coverage: Mapping[str, Any], contrasts: Mapping[str, Any]
) -> dict[str, bool]:
    periods = {"2021", "2022", "pooled"}
    if any(set(data) != periods for data in (scores, coverage, contrasts)):
        raise ValueError("expected both development seasons and pooled only")
    pooled = scores["pooled"]
    candidate = pooled["secondary"]
    checks = {
        "coverage": all(coverage[str(y)]["tracking_share"] >= 0.8 for y in DEV),
        "beat_box": candidate["margin_rmse"] < pooled["box"]["margin_rmse"],
        "bias": abs(candidate["bias_pred_minus_actual"]) <= 1,
        "win_bias": abs(candidate["win_bias"]) <= 0.02,
    }
    for control, gain in (("rotation", 0.05), ("volume", 0.01)):
        checks[f"both_seasons_{control}"] = all(
            scores[str(y)]["secondary"]["margin_rmse"] < scores[str(y)][control]["margin_rmse"]
            for y in DEV
        )
        checks[f"practical_{control}"] = (
            candidate["margin_rmse"] <= pooled[control]["margin_rmse"] - gain
        )
        bounds = contrasts["pooled"][f"secondary_minus_{control}"]["ci95"]
        checks[f"interval_{control}"] = bounds is not None and bounds[1] < 0
        checks[f"log_loss_{control}"] = (
            candidate["win_log_loss"] <= pooled[control]["win_log_loss"] + 0.001
        )
    return checks


def run(data: Path, ratings_csv: Path, output: Path) -> None:
    private_output(output)
    manifest = provenance()
    dev = read_decision(LOCK, manifest)
    if dev["workload"] != "return" or dev["selected"] != "rotation":
        raise ValueError("expected amended Return and Rotation")
    manifest["sources"].update({k: digest(REPO_ROOT / k) for k in SOURCES})
    pool, ratings = load_pool(data, ratings_csv, DEV[-1])
    games = [g for g in pool if g.season in DEV]
    _, logs, _ = v2.load_extended_games_and_logs(data, range(2012, DEV[-1] + 1))
    index = BoxIndex.build(logs)
    panel = workloads(games, index, load_reports(data / "processed/injury-ledger-669/full-v6"))
    if minute_report(games, panel, index) != dev["minutes"]:
        raise ValueError("changed development minutes")
    updated = substitute(pool, ratings, panel, "return")
    original = rotation(pool, updated, score_b(updated), panel)
    scopes = {str(y): [g for g in games if g.season == y] for y in DEV}
    scopes["pooled"] = games
    for k, rows in scopes.items():
        if metrics(rows, subset(rows, original)) != dev["scores"][k]["rotation"]:
            raise ValueError("changed Rotation control")
    priors, hashes = load_priors(data / "raw/m12-sdv", pool, logs)
    x, coverage = design(pool, index, panel, priors)
    forecasts = {"rotation": original, **corrections(pool, original, x)}
    scores = {
        k: {a: metrics(rows, subset(rows, f)) for a, f in forecasts.items()}
        for k, rows in scopes.items()
    }
    contrasts = {k: paired(rows, forecasts) for k, rows in scopes.items()}
    checks = gates(scores, coverage, contrasts)
    decision = "consider_fresh_evaluation" if all(checks.values()) else "stop"
    private_rows = [
        {
            "game_id": g.game_id,
            "day": g.day.isoformat(),
            "season": g.season,
            "margin": g.margin,
            "forecasts": {
                a: [f[g.game_id].margin, f[g.game_id].probability] for a, f in forecasts.items()
            },
        }
        for g in games
    ]
    output.mkdir(mode=0o700)
    write(output / "predictions.json", {"rows": private_rows})
    write(
        output / "decision.json",
        {
            "study": "738-development-only",
            "manifest": manifest,
            "development_sha256": PIN,
            "predictions_sha256": digest(output / "predictions.json"),
            "passing_sha256": hashes,
            "prior_join": {str(year): p.audit for year, p in priors.items()},
            "coverage": coverage,
            "scores": scores,
            "contrasts": contrasts,
            "checks": checks,
            "decision": decision,
        },
    )
    print(json.dumps({"decision": decision, "sha256": digest(output / "decision.json")}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("data", "ratings", "output"):
        parser.add_argument("--" + option, required=True, type=Path)
    args = parser.parse_args()
    run(args.data, args.ratings, args.output)
