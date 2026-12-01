"""Content-bound calibration feasibility for #283.

The archived #129 comparison is development evidence. A prospective witness and verified
actual tip must be supplied independently before the pre-tip check can establish eligibility.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

import numpy as np

from bil.evaluation.eligibility import ValidationError, digest, instant, require
from bil.evaluation.manifest import json_record, number
from bil.features.box_build import TEAM_LOG
from bil.models.calibration_lineage import Example, Parent, fit_post_freeze
from bil.models.expected_impact_outer import ADDENDUM, parse_config
from bil.models.rapm.multiseason import REPO_ROOT, SEASON_PINS
from bil.models.spm_build import checked_file, read_json
from bil.models.team_outcomes import PROBABILITY_FLOOR, normal_cdf, team_games

DEVELOPMENT_SEASON = 2023
SELECTION_THROUGH = date(2023, 6, 30)
FIT_CUTOFF = date(2024, 7, 1)
CANDIDATE_MANIFEST = REPO_ROOT / "docs/research/epm-candidate-manifest-v1.json"
CANDIDATE_DIGEST = "9a4a60be9bfbdf580153aac75557780b3cc38a7970c4d79f2159cb1164f8caf0"
RUN = "team_outcomes/issue-129-v1"


@dataclass(frozen=True)
class ProspectivePin:
    """Expected inputs and known clocks from the registration and independent sources."""

    game_id: str
    registered_at: datetime
    origin_at: datetime
    deadline_at: datetime
    actual_tip_at: datetime
    witness_at: datetime
    witness_sha256: str
    parent_sha256: str
    calibration_sha256: str
    schedule_sha256: str


def verify_pretip_parent(
    forecast: bytes, parent: bytes, calibration: bytes, pin: ProspectivePin
) -> None:
    """Check the exact declared ancestry at one target's pre-tip boundary.

    The caller verifies the independent witness, actual tip and expected parent before
    constructing the pin. Hashes or clocks copied from the forecast would not establish
    prospective evidence. The parent contains the raw same-origin forecast, produced before
    the calibrated forecast. Its state may deliberately use older on-court rows.
    """
    for clock in (
        pin.registered_at,
        pin.origin_at,
        pin.deadline_at,
        pin.actual_tip_at,
        pin.witness_at,
    ):
        require(clock.utcoffset() is not None, "Naive clock in prospective pin")
    require(pin.registered_at < pin.origin_at, "Registration did not precede the origin")
    require(digest(forecast) == pin.witness_sha256, "Forecast differs from witnessed bytes")
    require(digest(parent) == pin.parent_sha256, "Exact registered parent differs")
    require(digest(calibration) == pin.calibration_sha256, "Exact registered calibration differs")
    child = json_record(forecast)
    raw = json_record(parent)
    fit = json_record(calibration)
    require(
        child["game_id"] == raw["game_id"] == pin.game_id
        and child["schedule_sha256"] == raw["schedule_sha256"] == pin.schedule_sha256,
        "Forecast and parent do not match the registered target",
    )
    require(
        child["parent_sha256"] == pin.parent_sha256
        and child["calibration_sha256"] == pin.calibration_sha256,
        "Forecast does not name the registered ancestry",
    )
    require(
        instant(child["origin_at"]) == instant(raw["origin_at"]) == pin.origin_at,
        "Forecast and parent must share the registered origin",
    )
    require(
        instant(raw["fit_outcomes_through_at"]) < instant(raw["fit_as_of_at"]) <= pin.origin_at,
        "Parent used an ineligible fit or outcome",
    )
    require(
        instant(raw["inputs_known_through_at"]) <= pin.origin_at,
        "Parent used inputs after the registered origin",
    )
    require(
        instant(fit["labels_known_through_at"])
        < instant(fit["fit_cutoff_at"])
        <= instant(fit["generated_at"])
        <= pin.origin_at,
        "Calibration fit or its labels were unavailable at the registered cutoff",
    )
    require(
        pin.origin_at
        <= instant(raw["generated_at"])
        <= instant(child["generated_at"])
        <= pin.witness_at
        <= pin.deadline_at
        and pin.witness_at < pin.actual_tip_at,
        "Parent, forecast or witness violates the pre-tip clocks",
    )
    number(raw["raw_margin"], "parent raw margin")


def verify_pretip_head(
    forecast: bytes, parent: bytes, calibration: bytes, pin: ProspectivePin, *, source: str
) -> None:
    """Verify that the witnessed predictions apply the selected head to the pinned raw margin."""
    verify_pretip_parent(forecast, parent, calibration, pin)
    child = json_record(forecast)
    fit = json_record(calibration)
    sources = fit.get("sources")
    if not isinstance(sources, dict):
        raise ValidationError("Calibration lacks its registered sources")
    coefficients = sources.get(source)
    if not isinstance(coefficients, dict):
        raise ValidationError("Calibration lacks the registered head")
    require(child.get("source") == source, "Forecast uses another calibration source")

    sigma = number(coefficients.get("sigma"), "calibration sigma")
    require(sigma > 0, "Calibration sigma must be positive")
    raw = number(json_record(parent)["raw_margin"], "parent raw margin")
    a = number(coefficients.get("a"), "calibration intercept")
    b = number(coefficients.get("b"), "calibration multiplier")
    margin = number(a + b * raw, "calibrated margin")
    probability = float(normal_cdf(np.asarray([margin / sigma]))[0])
    observed_margin = number(child.get("margin"), "witnessed margin")
    observed_probability = number(child.get("home_win_prob"), "witnessed win probability")
    require(
        math.isclose(observed_margin, margin, rel_tol=0, abs_tol=1e-12)
        and PROBABILITY_FLOOR <= observed_probability <= 1 - PROBABILITY_FLOOR
        and math.isclose(observed_probability, probability, rel_tol=1e-12, abs_tol=0)
        and math.isclose(1 - observed_probability, 1 - probability, rel_tol=1e-12, abs_tol=0),
        "Witnessed predictions do not reproduce the pinned forecast head",
    )


def development_fit(data: Path) -> dict[str, Any]:
    """Refit archived 2023–24 daily-box inputs with exact forecast and outcome pins."""
    candidate = read_json(checked_file(CANDIDATE_MANIFEST, CANDIDATE_DIGEST))
    frozen = candidate["pinned_private_artifacts"]
    processed = data / "processed"
    manifest_sha = frozen[f"{RUN}/manifest.json"]
    manifest = read_json(checked_file(processed / RUN / "manifest.json", manifest_sha))
    archived = read_json(
        checked_file(processed / RUN / "results.json", frozen[f"{RUN}/results.json"])
    )
    forecast_sha = manifest["outputs"]["predictions.csv"]
    forecasts = checked_file(processed / RUN / "predictions.csv", forecast_sha)

    addendum = parse_config(ADDENDUM.read_text(encoding="utf-8"))
    season = DEVELOPMENT_SEASON
    snapshot_pin = addendum["box_logs"][str(season)]
    directory = data / "raw" / SEASON_PINS[season].label / snapshot_pin["snapshot"]
    snapshot = read_json(checked_file(directory / "snapshot.json", snapshot_pin["sha256"]))
    team_sha = next(row["sha256"] for row in snapshot["artifacts"] if row["name"] == TEAM_LOG)
    checked_file(directory / TEAM_LOG, team_sha)
    games = {
        game.game_id: game
        for game in team_games(directory, season, before=FIT_CUTOFF)[0]
        if not game.playoff and game.home is not None and game.away is not None
    }

    columns = {"ei": "ei_daily_box_raw", "team_rating": "team_daily_raw"}
    parents = {
        f"{source}:{column}": Parent(
            f"{source}:{column}", RUN, manifest_sha, column, SELECTION_THROUGH
        )
        for source, column in columns.items()
    }
    seen: set[str] = set()
    examples = []
    with forecasts.open(newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            if row["season"] != str(season) or row["playoff"] != "False":
                continue
            key = row["game_id"]
            game = games.get(key)
            if (
                key in seen
                or game is None
                or game.margin is None
                or (row["date"], row["home"], row["away"])
                != (game.day.isoformat(), game.home, game.away)
            ):
                raise ValueError(f"Duplicate or mismatched development forecast for {key}")
            seen.add(key)
            for source, column in columns.items():
                raw = number(float(row[column]), column)
                examples.append(
                    Example(
                        source,
                        key,
                        game.day,
                        raw,
                        game.margin,
                        f"{source}:{column}",
                        game.day,
                        f"{forecast_sha}:{key}:{column}",
                        forecast_sha,
                    )
                )
    if seen != games.keys() or len(seen) != 1230:
        raise ValueError("Development days do not reproduce the registered game denominator")
    calibration = fit_post_freeze(examples, parents, FIT_CUTOFF)
    for source in columns:
        for name in ("a", "b", "sigma"):
            if not math.isclose(
                calibration["sources"][source][name],
                archived["strict_calibration"]["daily_box"][source][name],
                rel_tol=0,
                abs_tol=1e-6,
            ):
                raise ValueError(f"Rounded development refit disagrees for {source} {name}")
    return {
        "evidence": "retrospective_development",
        "parent_policy": "daily box prior and latest #129 on-court block",
        "parent_manifest_sha256": manifest_sha,
        "parent_forecasts_sha256": forecast_sha,
        "outcome_snapshot_sha256": snapshot_pin["sha256"],
        "outcome_team_log_sha256": team_sha,
        "expected_games": len(games),
        "fit": calibration,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data", type=Path, help="Authorized private data archive")
    args = parser.parse_args()
    print(json.dumps(development_fit(args.data), indent=2, sort_keys=True, allow_nan=False))


if __name__ == "__main__":
    main()
