"""Run #727 and #728 on exposed development years and freeze the decision before stress."""

from __future__ import annotations

import argparse
import hashlib
import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np

from bil.data.sub13_reports import PINS, load_reports
from bil.evaluation import sub13_baseline as baseline
from bil.evaluation.sub13_baseline import DEV, Forecast, require_keys, score_b
from bil.evaluation.sub13_rotation import Game, rotation, substitute
from bil.evaluation.sub13_workload import minute_report, select_minutes, workloads
from bil.models import m12_direct_margin_v2 as v2
from bil.models.rapm.multiseason import REPO_ROOT, _git_head
from bil.models.sub13_minutes import ARMS
from bil.models.team_outcomes import BoxIndex

VERSION = "sub13-historical-v1-amendment1"
PROTOCOL = "docs/research/sub13-protocol.md"
SOURCES = (
    PROTOCOL,
    "docs/research/sub13-model.md",
    "src/bil/data/sub13_reports.py",
    "src/bil/models/sub13_minutes.py",
    "src/bil/evaluation/sub13_baseline.py",
    "src/bil/evaluation/sub13_workload.py",
    "src/bil/evaluation/sub13_rotation.py",
    "src/bil/evaluation/sub13_development.py",
    "src/bil/models/m12_direct_margin_v2.py",
    "src/bil/models/m12_direct_margin.py",
    "src/bil/models/team_outcomes.py",
    "src/bil/models/availability_minutes.py",
)


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def provenance() -> dict[str, Any]:
    head, clean = _git_head()
    if not clean:
        raise ValueError("commit the experiment before scoring")
    return {
        "version": VERSION,
        "commit": head,
        "sources": {f: digest(REPO_ROOT / f) for f in SOURCES},
        "ledger": PINS,
        "ratings": baseline.RATINGS,
        "reference": baseline.REFERENCE,
        "tier": "retrospective_exposed",
        "seed": 535,
        "draws": 10000,
    }


def private_output(path: Path) -> None:
    v2._require_outside_repo(path)
    if path.exists():
        raise FileExistsError(path)


def write(path: Path, record: Mapping[str, Any]) -> None:
    private_output(path)
    payload = json.dumps(record, sort_keys=True, indent=2, allow_nan=False)
    with path.open("x", encoding="utf-8") as stream:
        stream.write(payload + "\n")


def subset(rows: Sequence[Game], fc: Mapping[int, Forecast]) -> dict[int, Forecast]:
    return {g.game_id: fc[g.game_id] for g in rows}


def metrics(rows: Sequence[Game], fc: Mapping[int, Forecast]) -> dict[str, Any]:
    require_keys(rows, fc)
    y = np.array([g.margin for g in rows])
    margins = np.array([fc[g.game_id].margin for g in rows])
    prob = np.array([fc[g.game_id].probability for g in rows])
    result = v2.arm_metrics_v2(y, margins, prob)
    result.pop("calibration_bins")
    result["win_bias"] = float(np.mean(prob - (y > 0)))
    result["mse_minus_169"] = result["margin_mse"] - 169
    return result


def select_margin(scores: Mapping[str, Any]) -> str:
    """Choose on development only. The relative superiority gate is applied separately."""
    if set(scores) != {"2021", "2022", "pooled"}:
        raise ValueError("development periods only")
    pooled = scores["pooled"]
    eligible = [
        a
        for a in ("minutes", "rotation")
        if all(scores[str(y)][a]["margin_rmse"] < scores[str(y)]["b"]["margin_rmse"] for y in DEV)
        and pooled[a]["win_log_loss"] <= pooled["b"]["win_log_loss"] + 0.001
    ]
    return min(eligible, key=lambda a: float(pooled[a]["margin_rmse"]), default="b")


def run(data: Path, ratings_csv: Path) -> dict[str, Any]:
    manifest = provenance()
    pool, ratings = baseline.load_pool(data, ratings_csv, DEV[-1])
    games = [g for g in pool if g.season in DEV]
    _, logs, _ = v2.load_extended_games_and_logs(data, DEV)
    index = BoxIndex.build(logs)
    reports = load_reports(data / "processed/injury-ledger-669/full-v6")
    panel = workloads(games, index, reports)
    minutes = minute_report(games, panel, index)
    chosen = select_minutes(minutes)
    # Reuse pure39 B for the fallback. Do not allow the diagnostics to select minutes.
    forecasts = {"b": score_b(pool)}
    for arm in ARMS:
        if arm != "pure39" or arm == chosen:
            updated = substitute(pool, ratings, panel, arm)
            base = forecasts["b"] if arm == "pure39" else score_b(updated)
            forecasts[arm] = base
            if arm == chosen:
                forecasts["minutes"] = base
                forecasts["rotation"] = rotation(pool, updated, base, panel)
    periods = {str(year): [g for g in games if g.season == year] for year in DEV}
    periods["pooled"] = games
    scores = {
        period: {a: metrics(rows, subset(rows, fc)) for a, fc in forecasts.items()}
        for period, rows in periods.items()
    }
    selection = select_margin(scores)
    return {
        "manifest": manifest,
        "minutes": minutes,
        "workload": chosen,
        "scores": scores,
        "selected": selection,
        "stress_arm": selection if selection != "b" else "rotation",
        "eligible": selection != "b",
        "origin_lead_minutes": 30,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("data", "ratings", "output"):
        parser.add_argument("--" + key, required=True, type=Path)
    args = parser.parse_args()
    private_output(args.output)
    result = run(args.data, args.ratings)
    write(args.output, result)
    print(
        json.dumps(
            {
                "sha256": digest(args.output),
                "workload": result["workload"],
                "selected": result["selected"],
            }
        )
    )


if __name__ == "__main__":
    main()
