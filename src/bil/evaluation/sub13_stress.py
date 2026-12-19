"""Score the locked #728 decision on previously exposed regular games (#729)."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
from typing import Any

from bil.data.sub13_reports import load_reports
from bil.evaluation import sub13_baseline as baseline
from bil.evaluation.sub13_baseline import DEV, STRESS, Forecast, score_b
from bil.evaluation.sub13_comparison import compare
from bil.evaluation.sub13_development import (
    digest,
    metrics,
    private_output,
    provenance,
    select_margin,
    subset,
    write,
)
from bil.evaluation.sub13_reference import matched_reference
from bil.evaluation.sub13_rotation import rotation, substitute
from bil.evaluation.sub13_workload import minute_report, select_minutes, workloads
from bil.models import m12_direct_margin_v2 as v2
from bil.models.rapm.multiseason import REPO_ROOT
from bil.models.team_outcomes import BoxIndex

PIN = "23eada988d6cd11486b871a111ad5c6bd984f92bea85a29abe87405b140c39cc"
LOCK = REPO_ROOT / "docs/research/sub13-development-a1.json"


def read_decision(path: Path, manifest: dict[str, Any]) -> dict[str, Any]:
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != PIN:
        raise ValueError("development freeze mismatch")
    dev: dict[str, Any] = json.loads(raw)
    # A later commit may add scoring code but cannot change a fitted input or protocol.
    if {**manifest, "commit": dev["manifest"]["commit"]} != dev["manifest"]:
        raise ValueError("changed development inputs or code")
    choice = select_margin(dev["scores"])
    if (
        select_minutes(dev["minutes"]) != dev["workload"]
        or choice != dev["selected"]
        or dev["stress_arm"] != ("rotation" if choice == "b" else choice)
        or dev["eligible"] != (choice != "b")
    ):
        raise ValueError("inconsistent development selection")
    return dev


def run(data: Path, ratings_csv: Path, fixture: Path, output: Path) -> None:
    private_output(output)
    manifest = provenance()
    dev = read_decision(LOCK, manifest)
    pool, ratings = baseline.load_pool(data, ratings_csv, STRESS[-1])
    earlier = [g for g in pool if g.season in DEV]
    games = [g for g in pool if g.season in STRESS]
    controls, sigma = baseline.stress_controls(fixture, games)
    b = score_b(pool)
    controls["b"] = subset(games, b)
    pins = baseline.baseline_check(games, controls["b"], controls["ten"])
    _, logs, _ = v2.load_extended_games_and_logs(data, (*DEV, *STRESS))
    index = BoxIndex.build(logs)
    del logs
    ledger = data / "processed/injury-ledger-669/full-v6"
    panel = workloads(earlier + games, index, load_reports(ledger))
    if minute_report(earlier, panel, index) != dev["minutes"]:
        raise ValueError("development workloads changed under history extension")
    chosen = dev["workload"]
    updated = substitute(pool, ratings, panel, chosen)
    minutes = score_b(updated)
    predictions = rotation(pool, updated, minutes, panel)
    for key, fc in (("b", b), ("minutes", minutes), ("rotation", predictions)):
        for period in ("2021", "2022", "pooled"):
            rows = [g for g in earlier if period == "pooled" or str(g.season) == period]
            res = metrics(rows, subset(rows, fc))
            for stat in ("margin_rmse", "win_log_loss"):
                if not math.isclose(
                    res[stat], dev["scores"][period][key][stat], rel_tol=0, abs_tol=1e-9
                ):
                    raise ValueError("development margin or probability drift")
    controls["minutes"] = subset(games, minutes)
    controls["rotation"] = subset(games, predictions)
    candidate = controls[dev["stress_arm"]]
    controls["candidate"] = candidate
    matched = {
        (g.game_id, team): side.minutes[chosen]
        for g in games
        for side, team in zip(panel[g.game_id], (g.home_team, g.away_team), strict=True)
    }
    # Repeat the identical fixed path with information cut off an hour earlier.
    # This diagnostic can never supply the candidate or the matched rotations.
    early = workloads(earlier + games, index, load_reports(ledger, lead_minutes=90))
    early_pool = substitute(pool, ratings, early, chosen)
    early_fc = score_b(early_pool)
    if dev["stress_arm"] == "rotation":
        early_fc = rotation(pool, early_pool, early_fc, early)
    controls["t90_diagnostic"] = subset(games, early_fc)
    early_report = minute_report(games, early, index)
    del ratings, early, early_pool
    margins = matched_reference(data, fixture, matched)
    controls["matched"] = baseline.normal_forecasts(margins, sigma)
    controls["half_diagnostic"] = {
        key: Forecast(
            (fc.margin + margins[key]) / 2,
            (fc.probability + controls["matched"][key].probability) / 2,
        )
        for key, fc in candidate.items()
    }
    scores = compare(
        games, controls, {g.game_id: panel[g.game_id] for g in games}, eligible=dev["eligible"]
    )
    minutes_report = minute_report(games, panel, index)
    rows_out = [
        {
            "game_id": g.game_id,
            "season": g.season,
            "day": g.day.isoformat(),
            "margin": g.margin,
            "forecasts": {
                k: [fc[g.game_id].margin, fc[g.game_id].probability] for k, fc in controls.items()
            },
        }
        for g in games
    ]
    # Persist the complete private forecast ledger before any external diagnostics.
    output.mkdir(mode=0o700)
    write(output / "predictions.json", {"rows": rows_out})
    write(
        output / "decision.json",
        {
            "manifest": manifest,
            "development_sha256": PIN,
            "predictions_sha256": digest(output / "predictions.json"),
            "selected": dev["stress_arm"],
            "workload": chosen,
            "control_sigma": sigma,
            "baselines": pins,
            "minutes": minutes_report,
            "minutes_t90": early_report,
            **scores,
        },
    )
    print(
        json.dumps({"decision": scores["decision"], "sha256": digest(output / "decision.json")}),
        flush=True,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("data", "ratings", "fixture", "output"):
        parser.add_argument("--" + key, required=True, type=Path)
    args = parser.parse_args()
    run(args.data, args.ratings, args.fixture, args.output)


if __name__ == "__main__":
    main()
