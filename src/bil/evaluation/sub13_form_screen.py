"""Run the predeclared #734 screen without loading stress scores or prices."""

from __future__ import annotations

import argparse
import json
from collections.abc import Mapping, Sequence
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
from bil.evaluation.sub13_form import conversion, corrections, form
from bil.evaluation.sub13_rotation import Game, rotation, substitute
from bil.evaluation.sub13_stress import LOCK, PIN, read_decision
from bil.evaluation.sub13_workload import minute_report, workloads
from bil.models import m12_direct_margin_v2 as v2
from bil.models.rapm.multiseason import REPO_ROOT
from bil.models.team_outcomes import BoxIndex

SOURCES = (
    "docs/research/sub13-form-protocol.md",
    "src/bil/evaluation/sub13_form.py",
    "src/bil/evaluation/sub13_form_screen.py",
)


def gates(scores: Mapping[str, Any]) -> dict[str, bool]:
    if set(scores) != {"2021", "2022", "pooled"}:
        raise ValueError("development only")
    pooled = scores["pooled"]
    a, rotation = pooled["adjusted"], pooled["rotation"]
    return {
        "both_seasons": all(
            scores[str(y)]["adjusted"]["margin_rmse"] < scores[str(y)]["rotation"]["margin_rmse"]
            for y in DEV
        ),
        "practical": a["margin_rmse"] <= rotation["margin_rmse"] - 0.05,
        "beat_raw": a["margin_rmse"] < pooled["raw"]["margin_rmse"],
        "log_loss": a["win_log_loss"] <= rotation["win_log_loss"] + 0.001,
        "bias": abs(a["bias_pred_minus_actual"]) <= 1,
        "win_bias": abs(a["win_bias"]) <= 0.02,
    }


def paired(
    games: Sequence[Game], forecasts: Mapping[str, Mapping[int, Forecast]]
) -> dict[str, Any]:
    actual = np.array([g.margin for g in games])
    weeks = np.array([g.week_monday_ord for g in games], dtype=np.int64)
    pred = {k: np.array([f[g.game_id].margin for g in games]) for k, f in forecasts.items()}
    return {
        f"{a}_minus_{b}": paired_bootstrap(actual, pred[a], pred[b], weeks, draws=10000, seed=535)
        for a, b in (("adjusted", "rotation"), ("adjusted", "raw"), ("raw", "rotation"))
    }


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
    index = BoxIndex.build({s: logs[s] for s in (2020, *DEV)})
    panel = workloads(games, index, load_reports(data / "processed/injury-ledger-669/full-v6"))
    if minute_report(games, panel, index) != dev["minutes"]:
        raise ValueError("changed development minutes")
    updated = substitute(pool, ratings, panel, "return")
    minutes = score_b(updated)
    original = rotation(pool, updated, minutes, panel)
    scopes = {str(y): [g for g in games if g.season == y] for y in DEV}
    scopes["pooled"] = games
    for key, rows in scopes.items():
        result = metrics(rows, subset(rows, original))
        if result != dev["scores"][key]["rotation"]:
            raise ValueError("changed Rotation control")
    # Only completed-game labels in this auxiliary series use realized shots.
    noise = conversion(pool, logs)
    gap = form(pool, minutes, noise)
    forecasts = {"rotation": original, **corrections(pool, original, gap)}
    scores = {
        key: {arm: metrics(rows, subset(rows, f)) for arm, f in forecasts.items()}
        for key, rows in scopes.items()
    }
    checks = gates(scores)
    decision = "consider_fresh_evaluation" if all(checks.values()) else "stop"
    rows_out = [
        {
            "game_id": g.game_id,
            "day": g.day.isoformat(),
            "season": g.season,
            "margin": g.margin,
            "forecasts": {
                arm: [f[g.game_id].margin, f[g.game_id].probability] for arm, f in forecasts.items()
            },
        }
        for g in games
    ]
    output.mkdir(mode=0o700)
    write(output / "predictions.json", {"rows": rows_out})
    write(
        output / "decision.json",
        {
            "development_sha256": PIN,
            "manifest": manifest,
            "study": "734-development-only",
            "predictions_sha256": digest(output / "predictions.json"),
            "history_games": len(noise),
            "scores": scores,
            "checks": checks,
            "contrasts": {key: paired(rows, forecasts) for key, rows in scopes.items()},
            "decision": decision,
        },
    )
    print(json.dumps({"decision": decision, "sha256": digest(output / "decision.json")}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("data", "ratings", "output"):
        parser.add_argument("--" + option, type=Path, required=True)
    args = parser.parse_args()
    run(args.data, args.ratings, args.output)
