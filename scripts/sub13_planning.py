"""Exposed #729 forecast diagnostics and hypothetical two-control precision (#730)."""

from __future__ import annotations

import argparse
import hashlib
import json
from datetime import date
from pathlib import Path
from statistics import NormalDist
from typing import Any

import numpy as np

from bil.evaluation.m12_panels import PowerSeries, simulate_joint_passage
from bil.evaluation.sub13_baseline import SCOPES
from bil.models.m12_direct_margin_v2 import calibration_bins

DECISION = "4288c84547e69cd0937825ce04d998d84c8b019a454a56fc9c3ba8382145a15a"
Row = dict[str, Any]


def series(rows: list[Row]) -> PowerSeries:
    """Use the harder historical control as a and keep each triple together."""
    days = [date.fromisoformat(r["day"]) for r in rows]

    def pred(arm: str) -> np.ndarray[Any, np.dtype[np.float64]]:
        return np.array([r["forecasts"][arm][0] for r in rows], dtype=float)

    return PowerSeries(
        margin=np.array([r["margin"] for r in rows], dtype=float),
        pred_a=pred("matched"),
        pred_b=pred("ten"),
        pred_proxy=pred("candidate"),
        week_ords=np.array([d.toordinal() - d.weekday() for d in days], dtype=np.int64),
        # The simulation below isolates both margin hurdles only. It cannot
        # establish power for bias, probability, operational or slice gates.
        slice_mask=np.zeros(len(rows), dtype=bool),
    )


def calibration(rows: list[Row], sigma: float) -> Row:
    """Common fixed-width normal intervals for scale diagnostics only."""
    y = np.array([r["margin"] for r in rows])
    report = {}
    for arm in ("candidate", "ten", "matched"):
        pred, p = np.array([r["forecasts"][arm] for r in rows]).T
        report[arm] = {
            "bins": calibration_bins(y > 0, p),
            "coverage_common_sigma": {
                str(level): float(
                    np.mean(np.abs(y - pred) <= NormalDist().inv_cdf((1 + level) / 2) * sigma)
                )
                for level in (0.5, 0.8, 0.9, 0.95)
            },
        }
    return report


def run(stress: Path) -> Row:
    saved = (stress / "decision.json").read_bytes()
    if hashlib.sha256(saved).hexdigest() != DECISION:
        raise ValueError("expected sealed #729 decision")
    decision = json.loads(saved)
    data = (stress / "predictions.json").read_bytes()
    if hashlib.sha256(data).hexdigest() != decision["predictions_sha256"]:
        raise ValueError("changed #729 predictions")
    rows = json.loads(data)["rows"]
    triples = series(rows)
    scores = decision["scopes"]["all"]["scores"]
    observed = scores["matched"]["margin_rmse"] - scores["candidate"]["margin_rmse"]
    return {
        "decision_sha256": DECISION,
        "planning_only": True,
        "sigma": decision["control_sigma"],
        "calibration": {
            name: calibration([r for r in rows if r["season"] in years], decision["control_sigma"])
            for name, years in SCOPES.items()
        },
        "conditional_margin_only": [
            simulate_joint_passage(
                triples,
                effect_a=effect,
                n_weeks=n,
                draws=5000,
                seed=535,
                base="a",
            )
            for effect in (observed, 0.15, 0.20, 0.35)
            for n in (25, 50, 75, 100)
        ],
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stress", required=True, type=Path)
    print(json.dumps(run(parser.parse_args().stress), indent=2, allow_nan=False))
