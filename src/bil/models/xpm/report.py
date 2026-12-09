"""Summarize a frozen #355/#428 xPM validation run into a committed machine-readable record.

Reads `native/native.json`, `shared/benchmark.json` and `shared/manifest.json` written by
`bil.models.xpm.validation` (`score` then `shared`) and the committed freeze record. It adds no
scoring of its own and keeps aggregates only. This module is not part of the frozen code
closure: `bil.models.xpm.validation` must never import it.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from bil.data.pilot_sources import sha256_file
from bil.models.xpm.validation import (
    BPM_COMPARATORS,
    COMPARATORS,
    FREEZE,
    XPM_MODELS,
    variant_id,
)

REFERENCES = ("team_daily", "darko_dpm", "ei_daily", "hca")
KEY_MODELS = (
    *XPM_MODELS,
    *BPM_COMPARATORS,
    "lebron",
    "darko_dpm",
    "ei_daily",
    "openrapm",
    "team_daily",
    "hca",
)
SEGMENTS = ("rookie", "low_minute", "established", "traded")
SLOTS = ("projected", "actual", "actual_established")
# context_calibrated exists only in harness runs after ADR-0058 (the v2 run); v1 has the other two.
VIEWS = ("context_matched", "context_calibrated", "context_free")
PAIRED_VIEWS = ("context_matched", "context_calibrated")


def _round(obj: Any, digits: int = 6) -> Any:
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
        for m in XPM_MODELS
        for r in REFERENCES
        if f"{m}_minus_{r}" in paired
    }


def _shared_cohort(cohort: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {"exposure": cohort["exposure"], "possessions": {}, "games": {}}
    for view in VIEWS:
        if view not in cohort["possessions"]:
            continue
        scored = cohort["possessions"][view]
        block: dict[str, Any] = {"mse": {m: v for m, v in scored["mse"].items() if m in KEY_MODELS}}
        if view in PAIRED_VIEWS:
            block["paired"] = _pairs(scored["paired"])
            block["segments"] = {
                seg: {
                    "possessions": scored["segments"][seg]["possessions"],
                    "mse": {
                        m: v for m, v in scored["segments"][seg]["mse"].items() if m in KEY_MODELS
                    },
                    "paired": _pairs(scored["segments"][seg]["paired"]),
                }
                for seg in SEGMENTS
                if seg in scored.get("segments", {})
            }
        out["possessions"][view] = block
    for slot in SLOTS:
        if slot not in cohort["games"]:
            continue
        scored = cohort["games"][slot]
        out["games"][slot] = {
            "arms": {m: v for m, v in scored["arms"].items() if m in KEY_MODELS},
            "paired": _pairs(scored["paired"]),
        }
    return out


def _pearson(pairs: dict[str, Any], key: str) -> dict[str, Any]:
    return {k: v[key]["pearson"] for k, v in pairs.items()}


def _next_season(diagnostics: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for season, block in diagnostics.items():
        pairs = block.get("next_season_rapm", {}).get("pairs", {})
        row: dict[str, Any] = {}
        for key, value in pairs.items():
            a, b = key.split("__")
            if "independent_rapm" in (a, b):
                model = b if a == "independent_rapm" else a
                if model in KEY_MODELS:
                    row[model] = {role: value[role]["pearson"] for role in value}
        if row:
            out[season] = {"players": block["next_season_rapm"]["players"], "pearson": row}
    return out


def _year_to_year(diagnostics: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for season, block in diagnostics.items():
        row = {
            model: {
                role: entry["pairs"]["current__previous"][role]["pearson"]
                for role in ("offense", "defense", "total")
            }
            | {"players": entry["players"]}
            for model, entry in block.get("year_to_year", {}).items()
            if model in KEY_MODELS
        }
        if row:
            out[season] = row
    return out


def _frozen_parameters(freeze: dict[str, Any]) -> dict[str, Any]:
    """The final-parent weights, h, b-hat, gamma and gamma-prime of every arm."""
    out: dict[str, Any] = {}
    for arm, entry in freeze["arm_parameters"].items():
        row: dict[str, Any] = {
            key: entry[key]
            for key in (
                "gamma_load",
                "gamma_load_unconstrained",
                "gamma_cos",
                "gamma_cos_unconstrained",
                "gamma_games",
                "plain_parents",
            )
        }
        for kind in ("ahead", "inseason"):
            block = entry.get(kind)
            if not isinstance(block, dict):
                continue
            row[kind] = {"kappa": block["kappa"]}
            for variant in ("plain", "ridge"):
                if block.get(variant):
                    final = block[variant][max(block[variant], key=int)]
                    row[kind][variant] = {
                        k: final[k] for k in ("weights", "h", "b_hat", "ridge_lambda")
                    }
        out[arm] = row
    return out


def summarize(run: Path, freeze_path: Path = FREEZE) -> Any:
    native = json.loads((run / "native" / "native.json").read_text())
    bench = json.loads((run / "shared" / "benchmark.json").read_text())
    manifest = json.loads((run / "shared" / "manifest.json").read_text())
    if native["freeze_sha256"] != sha256_file(freeze_path):
        raise ValueError("The run was made under a different freeze record")
    freeze = json.loads(freeze_path.read_text())
    diagnostics = bench["player_diagnostics"]
    return _round(
        {
            "version": freeze.get("version"),
            "freeze_sha256": native["freeze_sha256"],
            "git_commit": native["git_commit"],
            "arms": freeze["arms"],
            "game_variants": [variant_id(v) for v in freeze["game_variants"]],
            "native_comparators": [*COMPARATORS, *BPM_COMPARATORS],
            "omitted_arms": freeze["omitted_arms"]["arms"],
            "substitution_arms": freeze.get("substitution_arms", {}).get("arms", []),
            "b2b_matched": freeze.get("b2b_matched", {}).get("pairs", {}),
            "selected_parameters": freeze["selected_parameters"],
            "frozen_parameters": _frozen_parameters(freeze),
            "stability_flagged": freeze["stability_flagged"],
            "luck_drift_per_100": native["luck_drift"],
            "native": {
                "results": native["results"],
                "coverage": native["coverage"],
                "runtime_seconds": native["runtime_seconds"],
                "peak_memory_mib": native["peak_memory_mib"],
            },
            "shared": {
                "cohorts": {k: _shared_cohort(v) for k, v in bench["cohorts"].items()},
                "next_season_rapm": _next_season(diagnostics),
                "year_to_year": _year_to_year(diagnostics),
                "runtime_seconds": manifest.get("runtime_seconds"),
                "peak_memory_mib": manifest.get("peak_memory_mib"),
                "outputs_sha256": manifest.get("outputs_sha256"),
                "adapter_config_hashes": manifest.get("adapter_config_hashes"),
            },
            "external_diagnostic": "not run (optional, specification §6)",
        }
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, default=Path("data/processed/xpm-validation-v2"))
    parser.add_argument("--freeze", type=Path, default=FREEZE)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.write_text(
        json.dumps(summarize(args.run, args.freeze), indent=1, sort_keys=True, allow_nan=False)
        + "\n"
    )


if __name__ == "__main__":
    main()
