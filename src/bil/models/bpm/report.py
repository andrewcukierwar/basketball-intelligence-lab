"""Summarize a frozen #338 BPM 2.0 validation run into a committed machine-readable record.

Reads `native/native.json`, `shared/benchmark.json` and `shared/manifest.json` written by
`bil.models.bpm.validation` (`score` then `shared`) and the drift record in `bpm-rating-v4.json`.
It adds no scoring of its own and keeps aggregates only. This module is not part of the frozen
code closure: `bil.models.bpm.validation` must never import it.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from bil.data.pilot_sources import sha256_file
from bil.models.bpm.validation import ARMS, FREEZE, STRUCTURAL, model_id

RATING_RECORD = FREEZE.parent / "bpm-rating-v4.json"
BPM = [model_id(a) for a in ARMS]
KEY_MODELS = (
    *BPM,
    STRUCTURAL,
    "lebron",
    "lebron_native",
    "darko_dpm",
    "ei_daily",
    "openrapm",
    "team_daily",
    "hca",
)
REFERENCES = ("team_daily", "darko_dpm", "ei_daily", "hca")


def _round(obj: Any, digits: int = 4) -> Any:
    if isinstance(obj, float):
        return round(obj, digits)
    if isinstance(obj, dict):
        return {k: _round(v, digits) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_round(v, digits) for v in obj]
    return obj


def _pairs(paired: dict[str, Any]) -> dict[str, Any]:
    return {
        f"{m}_minus_{r}": paired[f"{m}_minus_{r}"]
        for m in BPM
        for r in REFERENCES
        if f"{m}_minus_{r}" in paired
    }


def _shared_cohort(cohort: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {"exposure": cohort["exposure"], "possessions": {}, "games": {}}
    for view in ("context_matched", "context_free", "context_calibrated"):
        if view not in cohort["possessions"]:  # context_calibrated arrived with #403
            continue
        scored = cohort["possessions"][view]
        out["possessions"][view] = {
            "mse": {m: v for m, v in scored["mse"].items() if m in KEY_MODELS}
        }
        if "decomposition" in scored:
            out["possessions"][view]["decomposition"] = {
                m: v for m, v in scored["decomposition"].items() if m in KEY_MODELS
            }
        if view == "context_matched":
            out["possessions"][view]["paired"] = _pairs(scored["paired"])
    for slot in ("projected", "actual"):
        scored = cohort["games"][slot]
        out["games"][slot] = {
            "arms": {m: v for m, v in scored["arms"].items() if m in KEY_MODELS},
            "paired": _pairs(scored["paired"]),
        }
    return out


def _next_season(diagnostics: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for season, block in diagnostics.items():
        pairs = block.get("next_season_rapm", {}).get("pairs", {})
        row = {}
        for key, value in pairs.items():
            a, b = key.split("__")
            if "independent_rapm" in (a, b):
                model = b if a == "independent_rapm" else a
                if model in KEY_MODELS:
                    row[model] = value["total"]["pearson"]
        if row:
            out[season] = row
    return out


def summarize(run: Path, rating_record: Path = RATING_RECORD) -> Any:
    native = json.loads((run / "native" / "native.json").read_text())
    bench = json.loads((run / "shared" / "benchmark.json").read_text())
    manifest = json.loads((run / "shared" / "manifest.json").read_text())
    if native["freeze_sha256"] != sha256_file(FREEZE):
        raise ValueError("The run was made under a different freeze record")
    drift = json.loads(rating_record.read_text())["raw_mean_drift"]
    return _round(
        {
            "freeze_sha256": native["freeze_sha256"],
            "git_commit": native["git_commit"],
            "raw_mean_drift_per_100": drift,
            "native": {
                "results": native["results"],
                "stability": native["stability"],
                "coverage": native["coverage"],
                "runtime_seconds": native["runtime_seconds"],
                "peak_memory_mib": native["peak_memory_mib"],
            },
            "shared": {
                "cohorts": {k: _shared_cohort(v) for k, v in bench["cohorts"].items()},
                "next_season_rapm_pearson": _next_season(bench["player_diagnostics"]),
                "runtime_seconds": manifest.get("runtime_seconds"),
                "peak_memory_mib": manifest.get("peak_memory_mib"),
                "outputs_sha256": manifest.get("outputs_sha256"),
            },
        }
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, default=Path("data/processed/bpm-validation-v2"))
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.write_text(
        json.dumps(summarize(args.run), indent=1, sort_keys=True, allow_nan=False) + "\n"
    )


if __name__ == "__main__":
    main()
