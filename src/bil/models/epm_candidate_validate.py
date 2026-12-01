"""Independently verify and consolidate #226 frozen EPM reference candidate validation."""

from __future__ import annotations

from math import isfinite
from pathlib import Path
from typing import Any

from bil.data.pilot_sources import sha256_file, write_json
from bil.models.rapm.multiseason import REPO_ROOT
from bil.models.spm_build import checked_file, read_json

MANIFEST_PATH = REPO_ROOT / "docs/research/epm-candidate-manifest-v1.json"


def _check_parity(a: float, b: float, tol: float, label: str) -> float:
    gap = abs(a - b)
    if not isfinite(gap) or gap > tol:
        raise ValueError(f"{label} parity gap {gap:.3e} exceeds tolerance {tol:.3e}")
    return gap


def _team_parity(result: dict[str, Any], max_delta: float) -> bool:
    delta = float(result["delta"])
    intervals = [result["ci95_game"], result["ci95_week"]]
    for interval in intervals:
        lower, upper = map(float, interval)
        if not (isfinite(lower) and isfinite(upper) and lower <= upper):
            raise ValueError("invalid paired team parity confidence interval")
    return (
        isfinite(delta)
        and delta <= max_delta
        and all(float(interval[0]) <= 0 for interval in intervals)
    )


def validate_candidate(
    data: Path,
    output: Path,
    manifest_path: Path = MANIFEST_PATH,
    expected_manifest_sha256: str | None = None,
) -> tuple[str, dict[str, Any]]:
    """Verify all pinned #226 private artifacts, cross-check #129/#218 parity, and emit receipt."""
    if output.exists():
        raise FileExistsError(output)
    if expected_manifest_sha256 is not None:
        checked_file(manifest_path, expected_manifest_sha256)
    manifest_sha = sha256_file(manifest_path)
    manifest = read_json(manifest_path)
    if manifest.get("candidate_id") != "ei-v1-daily-r1pp-frozen":
        raise ValueError("unexpected candidate_id in #226 manifest")

    processed = data / "processed"
    pins: dict[str, str] = manifest["pinned_private_artifacts"]
    loaded: dict[str, dict[str, Any]] = {}
    for rel, digest in pins.items():
        path = checked_file(processed / rel, digest)
        loaded[rel] = read_json(path)

    r39 = loaded["team_outcomes/issue-39-v1/results.json"]
    r129 = loaded["team_outcomes/issue-129-v1/results.json"]
    r218 = loaded["expected_impact/issue-218-v1/scores.json"]

    # Cross-check exact #129 vs #218 daily EI parity on Tier A (2023-25)
    g129_reg = r129["evaluation_frozen_calibration"]["regular"]["pooled"]
    g218_reg = r218["games"]["regular_pooled"]
    p129 = r129["possession"]
    p218_reg = r218["possessions"]["regular_by_season"]

    parity = {
        "regular_margin_rmse_gap": _check_parity(
            float(g129_reg["ei_daily"]["margin_rmse"]),
            float(g218_reg["arms"]["incumbent"]["margin_rmse"]),
            1e-4,
            "regular_margin_rmse",
        ),
        "regular_log_loss_gap": _check_parity(
            float(g129_reg["ei_daily"]["log_loss"]),
            float(g218_reg["arms"]["incumbent"]["log_loss"]),
            1e-5,
            "regular_log_loss",
        ),
        "regular_2023_poss_mse_gap": _check_parity(
            float(p129["2023_regular"]["mse"]["daily"]),
            float(p218_reg["2023"]["arms"]["incumbent"]["mse"]),
            1e-6,
            "2023_regular_poss_mse",
        ),
        "regular_2024_poss_mse_gap": _check_parity(
            float(p129["2024_regular"]["mse"]["daily"]),
            float(p218_reg["2024"]["arms"]["incumbent"]["mse"]),
            1e-6,
            "2024_regular_poss_mse",
        ),
    }

    ei_daily = g218_reg["arms"]["incumbent"]
    team_daily = g218_reg["arms"]["team_daily"]
    ei_block = g129_reg["ei_block"]
    ei_oracle = r39["evaluation"]["regular"]["pooled"]["ei_oracle"]
    pair_team = g218_reg["pairs"]["incumbent_minus_team_daily"]

    rmse_delta = float(pair_team["margin_rmse"]["delta"])
    ll_delta = float(pair_team["log_loss"]["delta"])
    slope = float(ei_daily["calibration"]["slope"])
    g4_tier_a = {
        "rmse_delta_vs_team_daily": rmse_delta,
        "rmse_ci95_game": pair_team["margin_rmse"]["ci95_game"],
        "rmse_ci95_week": pair_team["margin_rmse"]["ci95_week"],
        "log_loss_delta_vs_team_daily": ll_delta,
        "log_loss_ci95_game": pair_team["log_loss"]["ci95_game"],
        "log_loss_ci95_week": pair_team["log_loss"]["ci95_week"],
        "calibration_slope": slope,
        "calibration_intercept": float(ei_daily["calibration"]["intercept"]),
        "team_daily_calibration_slope": float(team_daily["calibration"]["slope"]),
        "rmse_parity_ok": _team_parity(pair_team["margin_rmse"], 0.05),
        "log_loss_parity_ok": _team_parity(pair_team["log_loss"], 0.0025),
        "calibration_slope_in_085_115": 0.85 <= slope <= 1.15,
    }

    payload: dict[str, Any] = {
        "candidate_id": manifest["candidate_id"],
        "manifest_sha256": manifest_sha,
        "verified_artifact_digests": pins,
        "parity_checks": parity,
        "tier_a_2023_25": {
            "regular_games": int(g218_reg["games"]),
            "playoff_games": int(r218["games"]["playoffs_pooled"]["games"]),
            "regular_possessions": int(r218["possessions"]["regular_pooled"]["possessions"]),
            "playoff_possessions": int(r218["possessions"]["playoffs_pooled"]["possessions"]),
            "k0_player_seasons": int(r218["k0_players"]["pooled"]["player_seasons"]),
            "k0_unique_players": int(r218["k0_players"]["pooled"]["unique_players"]),
            "regular_arms": {
                "ei_v1_daily": {
                    "margin_rmse": float(ei_daily["margin_rmse"]),
                    "margin_mae": float(ei_daily["margin_mae"]),
                    "log_loss": float(ei_daily["log_loss"]),
                    "brier": float(ei_daily["brier"]),
                    "accuracy": float(ei_daily["accuracy"]),
                    "calibration_slope": slope,
                    "calibration_intercept": float(ei_daily["calibration"]["intercept"]),
                },
                "ei_v1_block": {
                    "margin_rmse": float(ei_block["margin_rmse"]),
                    "margin_mae": float(ei_block["margin_mae"]),
                    "log_loss": float(ei_block["log_loss"]),
                    "brier": float(ei_block["brier"]),
                    "accuracy": float(ei_block["accuracy"]),
                    "calibration_slope": float(ei_block["calibration"]["slope"]),
                    "calibration_intercept": float(ei_block["calibration"]["intercept"]),
                },
                "team_daily": {
                    "margin_rmse": float(team_daily["margin_rmse"]),
                    "margin_mae": float(team_daily["margin_mae"]),
                    "log_loss": float(team_daily["log_loss"]),
                    "brier": float(team_daily["brier"]),
                    "accuracy": float(team_daily["accuracy"]),
                    "calibration_slope": float(team_daily["calibration"]["slope"]),
                    "calibration_intercept": float(team_daily["calibration"]["intercept"]),
                },
                "ei_block_oracle_minutes_diagnostic": {
                    "margin_rmse": float(ei_oracle["margin_rmse"]),
                    "margin_mae": float(ei_oracle["margin_mae"]),
                    "log_loss": float(ei_oracle["log_loss"]),
                    "brier": float(ei_oracle["brier"]),
                    "accuracy": float(ei_oracle["accuracy"]),
                    "calibration_slope": float(ei_oracle["calibration"]["slope"]),
                    "calibration_intercept": float(ei_oracle["calibration"]["intercept"]),
                },
            },
            "daily_vs_block_possession_delta_pooled": p129["pooled"]["delta_vs_block"]["daily"],
            "g4_tier_a_checks": g4_tier_a,
        },
        "tier_b_2025_26_on_court": {"status": "UNAVAILABLE", "blocker": "#133/#191/#219 -> #166"},
        "tier_c_2026_27_prospective": {
            "status": "UNAVAILABLE",
            "blocker": "#167/#170 and <300 prospective games in #44/#55",
        },
    }
    output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    write_json(output, payload)
    return sha256_file(output), payload
