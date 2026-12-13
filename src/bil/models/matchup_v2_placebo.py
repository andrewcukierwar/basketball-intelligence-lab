"""Retrospective leakage/placebo study for the #486 shooting-conversion arm.

Runs on the already-exposed 2019-2022 folds. The permuted tracking frames are
fed through the same training and as-of scoring path as the original cohort,
so a surviving gain under a placebo that destroys the player/date alignment
would indicate a pipeline artifact rather than a genuine matchup signal.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import duckdb
import pandas as pd  # type: ignore[import-untyped]
from threadpoolctl import threadpool_limits  # type: ignore[import-untyped]

from bil.data.mirror_capture import sha256_path
from bil.features.defensive_tracking_v2 import (
    permute_dates_within_player,
    permute_feature_vectors,
    permute_feature_vectors_within_date,
)
from bil.models.matchup_v2_validate import run

SEED = 20261213
STUDY_ARMS: dict[str, list[str]] = {
    "shooting_conversion": ["two_fg_pct", "three_fg_pct"],
    "two_only": ["two_fg_pct"],
    "three_only": ["three_fg_pct"],
}


def load_tracking(matchup: Path) -> dict[int, pd.DataFrame]:
    files = {e["season"]: e for e in json.loads((matchup / "manifest.json").read_bytes())}
    tracking: dict[int, pd.DataFrame] = {}
    for year, item in files.items():
        path = matchup / f"{year}.parquet"
        if sha256_path(path) != item["output_sha256"]:
            raise ValueError(f"{path}: feature pin differs")
        frame = duckdb.read_parquet(str(path)).df()
        frame["game_date"] = pd.to_datetime(frame["game_date"])
        tracking[year] = frame
    return tracking


def permuted_tracking(
    tracking: Mapping[int, pd.DataFrame], mode: str, seed: int = SEED
) -> dict[int, pd.DataFrame]:
    """Apply one placebo mode independently within each season frame."""
    output: dict[int, pd.DataFrame] = {}
    for year, frame in tracking.items():
        if mode == "date_shuffle_within_player":
            output[year] = permute_dates_within_player(frame, seed=seed + year)
        elif mode == "feature_shuffle_across_player_dates":
            output[year] = permute_feature_vectors(frame, seed=seed + year)
        elif mode == "feature_shuffle_within_date":
            output[year] = permute_feature_vectors_within_date(frame, seed=seed + year)
        else:
            raise ValueError(f"unknown placebo mode: {mode}")
    return output


def _summarize(result: Mapping[str, Any], arm: str) -> dict[str, Any]:
    court = result["court"]
    return {
        "court_regular": court["regular"][arm],
        "court_playoffs": court["playoffs"][arm],
        "k0_all": result["k0"]["all"][arm],
        "k0_under15": result["k0"]["under15"][arm],
        "k0_chronologically_tuned_all": result["k0_chronologically_tuned_seasons"]["all"][arm],
        "k0_chronologically_tuned_under15": result["k0_chronologically_tuned_seasons"]["under15"][
            arm
        ],
        "training_tuning": {
            key: value
            for key, value in result["training_only_tuning"].items()
            if key.endswith(f"/{arm}")
        },
        "opening_tuning": {
            key: value for key, value in result["opening_tuning"].items() if key.endswith(f"/{arm}")
        },
    }


def run_study(data: Path, matchup: Path) -> dict[str, Any]:
    tracking = load_tracking(matchup)
    variants: dict[str, dict[str, Any]] = {}

    control = run(
        data,
        matchup,
        arms=STUDY_ARMS,
        tracking_override=tracking,
    )
    for arm in STUDY_ARMS:
        variants[f"original/{arm}"] = _summarize(control, arm)

    for pseudo in (0.0, 10.0, 200.0):
        ablation = run(
            data,
            matchup,
            arms={"shooting_conversion": STUDY_ARMS["shooting_conversion"]},
            tracking_override=tracking,
            league_pseudo=pseudo,
        )
        variants[f"league_pseudo_{int(pseudo)}/shooting_conversion"] = _summarize(
            ablation, "shooting_conversion"
        )

    for mode in (
        "date_shuffle_within_player",
        "feature_shuffle_across_player_dates",
        "feature_shuffle_within_date",
    ):
        placebo = run(
            data,
            matchup,
            arms={"shooting_conversion": STUDY_ARMS["shooting_conversion"]},
            tracking_override=permuted_tracking(tracking, mode),
        )
        variants[f"placebo_{mode}/shooting_conversion"] = _summarize(placebo, "shooting_conversion")

    committed_path = data / "processed/m12-audit-remediation-evidence/matchup-chronological-k0.json"
    control_matches: bool | None = None
    if committed_path.exists():
        committed = json.loads(committed_path.read_bytes())
        control_matches = (
            _summarize(control, "shooting_conversion")["court_regular"]
            == committed["court"]["regular"]["shooting_conversion"]
            and _summarize(control, "shooting_conversion")["k0_all"]
            == committed["k0"]["all"]["shooting_conversion"]
        )
    return {
        "issue": 486,
        "cohort": "2019-2022 retrospective folds (already exposed)",
        "evidence_tier": "retrospective",
        "seed": SEED,
        "arms": STUDY_ARMS,
        "placebo_modes": [
            "date_shuffle_within_player",
            "feature_shuffle_across_player_dates",
            "feature_shuffle_within_date",
        ],
        "league_pseudo_variants": [0, 10, 50, 200],
        "variants": variants,
        "control_matches_committed_shooting_conversion": control_matches,
        "note": "placebo/confound variants reuse the frozen #221 anchor and training labels; only the tracking count frames are permuted or re-shrunk",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--matchups", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    with threadpool_limits(limits=1):
        result = run_study(args.data, args.matchups)
    args.output.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")


if __name__ == "__main__":
    main()
