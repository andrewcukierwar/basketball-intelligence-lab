"""Prospective-comparison preregistration and forecast-freeze certification (#572, M12.9.3).

This module registers, before any future outcome is touched, exactly what would
establish an original game-model improvement over the live reference, and certifies
whether enrollment may proceed. It enrolls nothing: no prospective dates are
selected here (that is #573, after a go decision). The earlier availability/minutes
experiment (#170/#542-#544) keeps its own T-30 protocol and remains separate; the
upgraded-minutes deterministic control (#545/#567) appears here only as a pinned
matched-minutes comparator identity, never as a minutes claim.

Frozen primary decision (contract ``m12-contract.md`` integrated game decision,
#572-#574, reusing the #571 selection constants by import):

* Primary loss: final margin RMSE (home minus away, overtime included).
* Against *both* controls (the full ten-arm M11 reference and its matched-minutes
  variant) a challenger must show, on the paired prospective set: an estimated
  reduction of at least the contract floor of 0.05 points *and* at least
  ``MIN_REL_IMPROVEMENT`` (1%, #571) relative RMSE improvement, a Monday-week
  cluster 95% interval wholly below zero (10,000 draws, seed 535), at least 95%
  of the expected schedule paired and verifiably scored across all primary arms,
  and at least 20 nonempty weeks. Safeguards: win log-loss degradation <= 0.001,
  |mean margin error| <= 1 point, |home-win probability bias| <= 0.02. Calibration
  bins (10 equal-width win-probability bins), margin predictive-interval coverage
  at nominal 50/80/90/95% and the 5/50/95 predictive quantiles are frozen reporting
  requirements; a calibration improvement alone cannot rescue the margin claim.

Sample size is derived (not asserted) from the paired development errors: each
published paired delta-RMSE interval is converted, by the delta method on the
per-game squared-error difference, to an implied SD of that difference, and the
normal power formula for a two-sided 95% interval at 80% power gives the games
required at the 0.05-point floor and at a 1% relative effect. The adopted SD is
the most conservative (largest) direct-vs-ten-arm anchor. See
``docs/research/m12-preregistration-issue-572.md`` for the arithmetic.

Readiness is evidence-based and machine-readable. Enrollment is a go only if
*all* of: a qualifying challenger exists (#571 selected none), comparable on-time
forecasts are available for every primary arm (#541 qualified the ten-arm
``retrospective_only`` for nine arms and ``ei_daily`` only ``conditionally_ready``
with ``refresh_config_equivalence_unconfirmed`` blocking), sample precision is
adequate for the remaining schedule, and the structural leakage checks pass. On
the inputs in hand the honest outcome is a readiness no-go with the missing
prerequisites enumerated; this module never manufactures a candidate. If a future
narrowed diagnostic is ever named, it inherits the #541 reduced-diagnostic
disclaimer verbatim (imported below) and cannot support a beat-ten-arm claim.

Leakage structure: forecast features are an allowlist (``ALLOWED_FEATURES``); the
builder rejects every unknown name and every market/external-live field name.
The only external-derived inputs are the frozen #349 M11 export pins inside the
#541 comparator manifest, hashed before the window; changing them changes the
manifest hash. The scorer reads only sealed forecast receipts plus outcomes
supplied after window close and rejects receipts carrying outcome/market fields.

Importing this module reads no files: real-data loading (comparator build, source
file hashes, the #540 delivery rehearsal) happens inside functions.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import resource
import sys
import tempfile
import time
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from statistics import NormalDist
from typing import Any

from bil.evaluation.m12_qualify import (
    EI_REFRESH_CONFIG_ID_PIN,
    EI_REFRESH_EQUIVALENCE_REASON,
    REDUCED_DIAGNOSTIC_DISCLAIMER,
    REDUCED_DIAGNOSTIC_NAME,
)
from bil.evaluation.m12_reference import EXPECTED_PACE, records_digest
from bil.models.m12_frozen_candidate import (
    BOOTSTRAP_DRAWS,
    BOOTSTRAP_SEED,
    MIN_NONEMPTY_WEEKS,
    MIN_REL_IMPROVEMENT,
    PRIMARY_METRIC,
    SELECTED_NONE,
    SIM_DRAWS_PER_GAME,
    SIM_SEED,
)

VERSION = "m12-preregistration-issue-572-v1"
SCORER_VERSION = "m12-preregistration-scorer-v1"
ISSUE = 572
EVIDENCE_LABEL = "preregistration_protocol_no_enrollment_retrospective_rehearsal_only"

# --- frozen decision constants (contract #535 integrated game decision) ----------
CONTRACT_FLOOR_POINTS = 0.05  # minimum estimated margin-RMSE reduction (points)
MIN_PAIRED_COVERAGE = 0.95  # of the expected schedule, all primary arms paired
MAX_WIN_LOGLOSS_DEGRADATION = 0.001
MAX_ABS_MEAN_MARGIN_ERROR = 1.0
MAX_ABS_HOME_WIN_BIAS = 0.02
CALIBRATION_N_BINS = 10
MARGIN_COVERAGE_LEVELS: tuple[float, ...] = (0.50, 0.80, 0.90, 0.95)
PREDICTIVE_QUANTILES: tuple[float, ...] = (0.05, 0.50, 0.95)
POWER = 0.80
ALPHA = 0.05
ORIGIN_MINUTES_BEFORE_TIP = 30  # pregame origin T-30 (contract Pregame clock)
FREEZE_DEADLINE_MINUTES_BEFORE_TIP = 25  # freeze by T-25 (origin + 5 minutes)
DAILY_CUTOFF = "midnight America/New_York on game date D, observations strictly before cutoff"
COMPUTE_CAPS: dict[str, Any] = {
    "peak_aggregate_resident_memory_gib": 4,
    "cold_daily_update_seconds": 120,
    "early_origin_to_sealed_batch_seconds": 240,
    "deadline_slack_seconds": 60,
    "basis": "m12-contract.md first-rehearsal budget (refresh budget), measured worst case",
}
SAFETY_SLICE_MAX_RELATIVE_INCREASE = 0.02  # contract 'Other outputs' safety slice rule

# --- code-owned pins for verify_manifest (never trusted from the manifest) ----------
# Freeze/report digests of the committed M11 inputs (also re-derived at verify time
# via verified_frozen_inputs when the loader/files are available; these constants
# are the fallback for installed layouts without docs/research). Comparator pins /
# weights digests are deterministic records_digest values over the committed
# freeze/report. The comparator *manifest* hash itself is run-dependent (timing
# fields inside its rehearsals) and is therefore format-checked only.
EXPECTED_FREEZE_SHA256 = "cd692f286d21642d0acbf492088b5fd3002ccee783de6c983aa2264190a230f7"
EXPECTED_REPORT_SHA256 = "e2c3b3838f3071e1de483d4fc6d50310c05795b11ae52867fc99a594aca4cb14"
EXPECTED_COMPARATOR_PINS_SHA256 = "148eeb0c79802433050fa6730ab361fdaa62cfd604c1957c997e47a271f3150f"
EXPECTED_COMPARATOR_WEIGHTS_SHA256 = (
    "fdfc91601cc89878330147199817e8c2556d29e86d9f63f5fad582807a0cf42e"
)
SYNTHETIC_PIN_SOURCE = "synthetic_fixture"
# Readiness ordering for status ceilings: a stored arm status may never claim to
# be more ready than the code-owned default_ten_arm_statuses() classification.
STATUS_ORDER: dict[str, int] = {
    "not_ready": 0,
    "retrospective_only": 1,
    "conditionally_ready": 2,
    "prospective_ready": 3,
}
EXPECTED_LEAKAGE_CHECKS: dict[str, Any] = {
    "pass": True,
    "checks": {
        "features_on_allowlist": True,
        "no_forbidden_external_or_market_fields": True,
        "scorer_reads_sealed_receipts_and_post_close_outcomes_only": True,
        "external_fields_dropped_by_allowlist_projection": True,
    },
}

# --- feature allowlist (leakage structure) ----------------------------------------
# Forecast-time input families only. The frozen #349 pins are comparator identity
# (hashed in the #541 manifest before any window), not a live external feed: no
# live external rating, market quote, closing line or outcome field is admissible.
ALLOWED_FEATURES: tuple[str, ...] = (
    "game_identity_schedule_tip_designated_home",
    "player_ratings_548_net_at_daily_cutoff",
    "projected_minutes_slots_strictly_earlier_last10",
    "pace_553_candidate_at_daily_cutoff",
    "prior_season_netdiff_slots",
    "team_form_strictly_earlier_games",
    "availability_report_snapshot_at_Tminus30",
    "frozen_m11_export_pins_349",
)
FORBIDDEN_FEATURE_SUBSTRINGS: tuple[str, ...] = (
    "market",
    "closing",
    "quote",
    "odds",
    "moneyline",
    "bookmaker",
    "sportsbook",
    "betting",
    "vegas",
    "external_live",
    "live_external",
    "live_rating",
    "outcome",
    "actual_margin",
    "final_score",
    "home_score",
    "away_score",
)


def validate_features(features: Sequence[str]) -> tuple[str, ...]:
    """Fail closed unless every feature is allowlisted and none is forbidden."""
    names = [str(f) for f in features]
    if not names:
        raise ValueError("feature list must be nonempty")
    if len(set(names)) != len(names):
        raise ValueError("feature list contains duplicates")
    for name in names:
        lowered = name.lower()
        for needle in FORBIDDEN_FEATURE_SUBSTRINGS:
            if needle in lowered:
                raise ValueError(f"forbidden external/market/outcome feature: {name}")
        if name not in ALLOWED_FEATURES:
            raise ValueError(f"unknown feature not on the allowlist: {name}")
    return tuple(names)


def project_allowlisted_features(raw_fields: Mapping[str, Any]) -> tuple[str, ...]:
    """Allowlisted keys present in a raw input mapping, in allowlist order.

    Extra fields in an input directory (external ratings, quotes, anything else)
    are dropped by projection and therefore cannot change a manifest built from
    the projection or any forecast that consumes only projected fields.
    """
    return tuple(name for name in ALLOWED_FEATURES if name in raw_fields)


# --- sample size from paired development errors -----------------------------------
# Each anchor is a published paired delta-RMSE interval (candidate minus ten-arm).
# For per-game d_i = sqerr_cand - sqerr_control, delta-RMSE ~= mean(d)/(2*RMSE),
# so SE(delta-RMSE) ~= sd(d) / (2*RMSE*sqrt(n)) and sd(d) is recoverable from the
# interval width: sd(d) = width/(2*z_0.975) * 2*RMSE*sqrt(n).
SAMPLE_ANCHORS: tuple[dict[str, Any], ...] = (
    {
        "source": "#571 week-cluster direct_game_trained vs ten-arm, 300-game common set",
        "cluster": "monday_week",
        "n_games": 300,
        "n_nonempty_weeks": 25,
        "ci_width_points": 0.3388789657788883 - (-0.0351672421152025),
        "control_rmse": 14.117640128799623,
    },
    {
        "source": "#570 pooled-Gold game-cluster direct_game_trained vs ten-arm",
        "cluster": "game",
        "n_games": 2455,
        "n_nonempty_weeks": None,
        "ci_width_points": 0.23775875383873787 - 0.0790816409796614,
        "control_rmse": 13.934452356396376,
    },
    {
        "source": "#570 Gold-2024-25 game-cluster direct_game_trained vs ten-arm",
        "cluster": "game",
        "n_games": 1225,
        "n_nonempty_weeks": None,
        "ci_width_points": 0.23239615077853804 - 0.02876059263251687,
        "control_rmse": 13.863156824084365,
    },
)
FULL_REGULAR_SEASON_GAMES = 1230  # 82 games x 30 teams / 2
GAMES_PLAYED_THROUGH_2026_11_30 = 303  # #541 preliminary 2026-27 box crosswalk
REMAINING_GAMES_UPPER_BOUND = FULL_REGULAR_SEASON_GAMES - GAMES_PLAYED_THROUGH_2026_11_30
REGULAR_SEASON_WEEKS_ASSUMPTION = 26  # Monday-Sunday ET weeks, Oct-Apr (labelled assumption)


def _finite_positive(name: str, value: float) -> float:
    number = float(value)
    if not math.isfinite(number) or number <= 0.0:
        raise ValueError(f"{name} must be a positive finite number, got {value!r}")
    return number


def _z(probability: float) -> float:
    if not 0.0 < float(probability) < 1.0:
        raise ValueError(f"probability must lie in (0, 1), got {probability!r}")
    return float(NormalDist().inv_cdf(float(probability)))


def sd_paired_sqerr_from_width(ci_width: float, n_games: int, control_rmse: float) -> float:
    """Implied SD of the per-game squared-error difference behind a paired CI."""
    width = _finite_positive("ci_width", ci_width)
    rmse = _finite_positive("control_rmse", control_rmse)
    if int(n_games) < 2:
        raise ValueError("n_games must be at least 2 to recover a paired SD")
    se = width / (2.0 * _z(1.0 - ALPHA / 2.0))
    return float(se * 2.0 * rmse * math.sqrt(int(n_games)))


def required_games(
    sd_paired_sqerr: float,
    control_rmse: float,
    effect_points: float,
    *,
    power: float = POWER,
    alpha: float = ALPHA,
) -> int:
    """Games for the 95% paired interval upper bound to clear zero with `power`.

    Normal approximation on the delta-RMSE scale: required SE is
    effect / (z_{1-alpha/2} + z_{power}); SE scales as sd / (2*RMSE*sqrt(n)).
    """
    sd = _finite_positive("sd_paired_sqerr", sd_paired_sqerr)
    rmse = _finite_positive("control_rmse", control_rmse)
    effect = _finite_positive("effect_points", effect_points)
    if not 0.0 < float(alpha) < 1.0:
        raise ValueError(f"alpha must lie in (0, 1), got {alpha!r}")
    se_required = effect / (_z(1.0 - float(alpha) / 2.0) + _z(float(power)))
    return int(math.ceil((sd / (2.0 * rmse * se_required)) ** 2))


def sample_size_plan(
    anchors: Sequence[Mapping[str, Any]] = SAMPLE_ANCHORS,
    *,
    remaining_games_upper_bound: int = REMAINING_GAMES_UPPER_BOUND,
    power: float = POWER,
) -> dict[str, Any]:
    """Required prospective sample from the paired development anchors (conservative max)."""
    if not anchors:
        raise ValueError("at least one paired development anchor is required")
    if int(remaining_games_upper_bound) < 0:
        raise ValueError("remaining_games_upper_bound cannot be negative")
    rows: list[dict[str, Any]] = []
    for anchor in anchors:
        sd = sd_paired_sqerr_from_width(
            float(anchor["ci_width_points"]),
            int(anchor["n_games"]),
            float(anchor["control_rmse"]),
        )
        rmse = float(anchor["control_rmse"])
        rows.append(
            {
                "source": str(anchor["source"]),
                "cluster": str(anchor.get("cluster", "game")),
                "n_games": int(anchor["n_games"]),
                "n_nonempty_weeks": anchor.get("n_nonempty_weeks"),
                "ci_width_points": float(anchor["ci_width_points"]),
                "control_rmse": rmse,
                "sd_paired_sqerr_diff": sd,
                "required_games_at_contract_floor": required_games(
                    sd, rmse, CONTRACT_FLOOR_POINTS, power=float(power)
                ),
                "required_games_at_1pct_relative": required_games(
                    sd, rmse, MIN_REL_IMPROVEMENT * rmse, power=float(power)
                ),
            }
        )
    adopted = max(rows, key=lambda r: float(r["sd_paired_sqerr_diff"]))
    games_per_week = FULL_REGULAR_SEASON_GAMES / REGULAR_SEASON_WEEKS_ASSUMPTION
    required_floor = int(adopted["required_games_at_contract_floor"])
    required_1pct = int(adopted["required_games_at_1pct_relative"])
    return {
        "method": (
            "delta method on per-game squared-error differences: SD recovered from each "
            "published paired CI width, required n for a two-sided 95% interval upper "
            "bound below zero at the stated power; adopted anchor is the conservative "
            "(largest-SD) direct-vs-ten-arm anchor"
        ),
        "anchors": rows,
        "adopted_anchor_source": str(adopted["source"]),
        "adopted_sd_paired_sqerr_diff": float(adopted["sd_paired_sqerr_diff"]),
        "adopted_control_rmse": float(adopted["control_rmse"]),
        "power": float(power),
        "alpha": ALPHA,
        "required_games_at_contract_floor": required_floor,
        "required_games_at_1pct_relative": required_1pct,
        "games_per_week_full_season_assumption": games_per_week,
        "required_weeks_at_contract_floor": int(math.ceil(required_floor / games_per_week)),
        "required_weeks_at_1pct_relative": int(math.ceil(required_1pct / games_per_week)),
        "min_nonempty_weeks_gate": MIN_NONEMPTY_WEEKS,
        "remaining_games_upper_bound": int(remaining_games_upper_bound),
        "remaining_games_basis": (
            "hard upper bound: 1230-game regular season minus the 303 preliminary "
            "2026-27 games through 2026-11-30 (#541); a window starting after "
            "registration on/after 2026-12-12 can only be smaller"
        ),
        "precision_adequate_at_contract_floor": bool(
            required_floor <= int(remaining_games_upper_bound)
        ),
        "precision_adequate_at_1pct_relative": bool(
            required_1pct <= int(remaining_games_upper_bound)
        ),
        "precision_adequate": bool(required_floor <= int(remaining_games_upper_bound)),
        "note": (
            "powering at the 0.05-point floor is the contract requirement (80% power at "
            "the stated practical change); the 1% figures are the #571 selection "
            "sensitivity. Note the joint gate additionally requires the point estimate "
            "<= -0.05, whose probability is at most 50% when the true effect equals "
            "the floor exactly, so the floor-based requirement is optimistic as a "
            "joint-gate power statement."
        ),
    }


# --- frozen evidence blocks ---------------------------------------------------------
CANDIDATE_EVIDENCE_571: dict[str, Any] = {
    "source": "#571 common-set comparison (300 games, 25 nonempty weeks, Gold 2024-25 stride)",
    "evidence_sha256": "503fb704a93200257b29edca3d0289186452d523cbdbf714e17a15cf9e415f6c",
    "selected_candidate": SELECTED_NONE,
    "retained_reference": "ten_arm_reference",
    "reproduction_status": "pending_external_reproduction",
    "ten_arm_rmse": 14.117640128799623,
    "evaluated": {
        "direct_game_trained": {
            "margin_rmse": 14.272205049719656,
            "delta_rmse_vs_ten_arm": 0.15456492092003238,
            "delta_rmse_week_ci95": [-0.0351672421152025, 0.3388789657788883],
            "relative_improvement": -0.01094835393946074,
            "passes_all_computable_gates": False,
        },
        "simulated": {
            "margin_rmse": 15.764462938309485,
            "delta_rmse_vs_ten_arm": 1.646822809509862,
            "delta_rmse_week_ci95": [1.0517241281877827, 2.2237529983262565],
            "relative_improvement": -0.11665000626771792,
            "passes_all_computable_gates": False,
        },
    },
    "n_games": 300,
    "n_nonempty_weeks": 25,
}

INSPECTED_WINDOWS: dict[str, Any] = {
    "last_inspected_game_date": "2026-12-01",
    "basis": (
        "#541 preliminary 2026-27 silver inspected through 2026-11-30 (303 games); "
        "#545 strict slice inspected the 2026-12-01 snapshot date. Gold 2023-24 and "
        "2024-25 are previously inspected; Silver 2025-26 is development-exposed."
    ),
    "windows": [
        "#570 folds: Gold 2023-24, Gold 2024-25, Silver 2025-26 (3680 games)",
        "#571 common set: 300-game stride subset of Gold 2024-25, 25 nonempty weeks",
        "#568 slice: 40-game stride subset of Gold 2024-25 (inside the #571 stride)",
        "#541 rehearsal days in 2023/2024/2025 plus EI origins 2026-11-15 and 2026-12-01",
        "#545 slices including 2026-11-27..30 scenario and 2026-12-01 strict dates",
    ],
    "exclusion_rule": (
        "a prospective window must start strictly after the registration timestamp "
        "and strictly after the last inspected game date at enrollment time; every "
        "game listed above is excluded. No game on or before 2026-12-01 is eligible."
    ),
    "preserve_44": True,
}

SECONDARY_CLAIMS: dict[str, Any] = {
    "status": "development_only_unless_separately_registered",
    "generic_gate_for_separate_registration": {
        "min_relative_loss_reduction": MIN_REL_IMPROVEMENT,
        "paired_week_interval_upper_below_zero": True,
        "max_relative_loss_increase_in_prespecified_safety_slice": SAFETY_SLICE_MAX_RELATIVE_INCREASE,
        "min_paired_coverage_fraction": MIN_PAIRED_COVERAGE,
        "min_nonempty_weeks_overall_and_each_required_slice": MIN_NONEMPTY_WEEKS,
        "positive_control_loss_required": True,
    },
    "claims": {
        "player_line": {
            "denominator": "eligible-roster team-games plus conditional-on-playing panel",
            "metric": "MAE per stat count (points, rebounds, assists, turnovers, supported defensive events)",
            "controls": "#309 recent-rate comparator at matched minutes and pace",
            "status": "development_only",
        },
        "pace": {
            "denominator": "eligible team-games",
            "metric": "MAE of shared possessions per 48 minutes",
            "controls": "prior team and league rolling rates",
            "status": "development_only",
        },
        "team_factor_rates": {
            "denominator": "eligible team-games",
            "metric": "absolute rate error per eligible team-game (eFG, TOV/oPoss, OREB share, FTA/FGA)",
            "controls": "prior team and league rates, rolling pace per 48",
            "status": "development_only",
        },
        "predictive_player_rating": {
            "denominator": "eligible player game-days",
            "metric": "possession MSE on actual points (mean error and level-free/calibrated views shown)",
            "controls": "frozen possession ensemble",
            "status": "development_only",
        },
        "minutes": {
            "denominator": "scheduled games in the separate #544 window",
            "metric": "regulation-normalized player-minute MAE on the common union",
            "controls": "#170 proportional redistribution and rolling baseline",
            "status": "separate_experiment_not_enrolled_here",
            "boundary": "the #542-#544 minutes protocol governs; this registration makes no minutes claim",
        },
    },
}

SCHEDULE_POLICY: dict[str, Any] = {
    "denominator": (
        "every scheduled regular-season game in the enrolled window, from the "
        "independently timestamped schedule snapshot pinned before the first origin"
    ),
    "regular_season_only": True,
    "playoffs_playin_exhibitions": "excluded from the primary denominator and reported separately if played",
    "corrections": [
        "a same-ID revision known by the forecast origin governs that origin; the first valid freeze stands (one forecast per game)",
        "a post-origin tip, team or orientation change invalidates the game: it stays in the denominator and counts against paired coverage",
        "a cancelled or postponed game that moves out of the window stays in the denominator and out of paired scoring",
        "an in-window same-ID reschedule keeps its single enrollment under the revised witnessed tip",
    ],
    "missing_arm_treatment": {
        "arm_missing_or_late_on_game": (
            "the game is excluded from that arm's pairs and counted in the funnel with "
            "its reason; it remains in the expected denominator"
        ),
        "paired_coverage_gate": MIN_PAIRED_COVERAGE,
        "forecast_missingness_no_go": (
            "if paired coverage across all primary arms would fall below 95% of the "
            "expected schedule, or any primary arm lacks a comparable on-time producer, "
            "the trial is inconclusive/no-go; fallbacks are decided on the full eligible "
            "schedule and the supported-only set is diagnostic only"
        ),
    },
    "stopping_rule": {
        "window_length": "fixed at enrollment: the preregistered required number of nonempty Monday weeks",
        "end": "the Monday-week block containing the fixed end date; no early stopping",
        "extension": "none without a fresh registration and a fresh window (amendment protocol)",
        "interim_looks": "receipt counts only; no outcome or delta peeking, no interim tuning",
    },
}


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _require_sha256(label: str, value: str | None) -> str | None:
    if value is None:
        return None
    if len(value) != 64 or any(char not in "0123456789abcdef" for char in value):
        raise ValueError(f"{label} is not a SHA-256 digest: {value!r}")
    return value


def minutes_control_identity() -> dict[str, Any]:
    """Pinned identity of the upgraded-minutes deterministic control (#545/#567).

    Versions are imported (never retyped drift) and source-file hashes are computed
    from the actual files at build time; importing this module computes nothing.
    """
    from bil.models import availability_calibration, m12_rotations

    sources = {
        Path(availability_calibration.__file__).name: _sha256_file(
            Path(availability_calibration.__file__)
        ),
        Path(m12_rotations.__file__).name: _sha256_file(Path(m12_rotations.__file__)),
    }
    return {
        "availability_calibration_version": availability_calibration.VERSION,
        "rotations_version": m12_rotations.VERSION,
        "deterministic_control": "bil.models.m12_rotations.deterministic_control",
        "control_form": (
            "#545 raw P(play)*conditional-minutes expectations renormalized "
            "#170-style proportionally to 240 regulation team minutes (no caps); "
            "unavailable (None) when every raw expectation is zero"
        ),
        "source_sha256": sources,
        "source_sha256_digest": records_digest(sources),
    }


def default_ten_arm_statuses() -> dict[str, dict[str, Any]]:
    """#541-consistent statuses derived from the code-owned PRODUCERS table alone.

    The real-data builder passes the full #541 ``readiness_decisions`` output
    (coverage + rehearsal backed); this default is the classification the code
    itself guarantees: only ``ei_daily`` has a live 2026-27 producer, and it is
    gated to ``conditionally_ready`` by the equivalence blocking reason.
    """
    from bil.evaluation.m12_qualify import PRODUCERS
    from bil.evaluation.m12_reference import ARMS

    out: dict[str, dict[str, Any]] = {}
    for arm in ARMS:
        live = bool(PRODUCERS[arm].live_producer_2026_27)
        if arm == "ei_daily" and live:
            out[arm] = {
                "decision": "conditionally_ready",
                "prospective_ready": False,
                "conditionally_ready": True,
                "reasons": [
                    EI_REFRESH_EQUIVALENCE_REASON,
                    "refresh_source_resolution_retrospective",
                    "refresh_working_tree_not_clean",
                ],
            }
        elif live:
            out[arm] = {
                "decision": "prospective_ready",
                "prospective_ready": True,
                "conditionally_ready": False,
                "reasons": [],
            }
        else:
            out[arm] = {
                "decision": "retrospective_only",
                "prospective_ready": False,
                "conditionally_ready": False,
                "reasons": ["no_live_2026_27_producer", "export_coverage_ends_season_2025"],
            }
    return out


def decide_readiness(
    *,
    candidate_id: str | None,
    candidate_qualifies: bool,
    candidate_reasons: Sequence[str],
    ten_arm_statuses: Mapping[str, Mapping[str, Any]],
    matched_minutes_qualified: bool,
    matched_minutes_reasons: Sequence[str],
    sample_precision: Mapping[str, Any],
    leakage_pass: bool,
    leakage_reasons: Sequence[str] = (),
) -> dict[str, Any]:
    """Evidence-based enroll/no-go decision; go requires every prerequisite."""
    decisions = {
        str(arm): str(row.get("decision", ""))
        for arm, row in ten_arm_statuses.items()
        if isinstance(row, Mapping)
    }
    all_prospective = bool(decisions) and all(d == "prospective_ready" for d in decisions.values())
    not_live = sorted(
        arm
        for arm, row in ten_arm_statuses.items()
        if "no_live_2026_27_producer" in row.get("reasons", [])
    )
    conditional = sorted(arm for arm, d in decisions.items() if d == "conditionally_ready")
    qualifying = bool(candidate_qualifies) and candidate_id not in (None, "", SELECTED_NONE)
    comparable = bool(all_prospective and matched_minutes_qualified)
    precision = bool(sample_precision.get("precision_adequate", False))
    prerequisites = {
        "qualifying_candidate": qualifying,
        "comparable_on_time_forecasts": comparable,
        "sample_precision_adequate": precision,
        "leakage_checks_pass": bool(leakage_pass),
    }
    missing: list[str] = []
    if not qualifying:
        missing.append("no_qualifying_challenger")
        missing.extend(str(r) for r in candidate_reasons)
    if not all_prospective:
        missing.append("ten_arm_not_prospectively_ready")
        if not_live:
            missing.append(f"no_live_2026_27_producer:{','.join(not_live)}")
        for arm in conditional:
            reasons = ten_arm_statuses[arm].get("reasons", [])
            blocking = [str(r) for r in reasons if isinstance(r, str)]
            missing.append(f"{arm}_conditionally_ready_only:{','.join(blocking)}")
    if not matched_minutes_qualified:
        missing.append("matched_minutes_variant_not_prospectively_qualified")
        missing.extend(str(r) for r in matched_minutes_reasons)
    if not precision:
        missing.append("sample_precision_inadequate_for_remaining_schedule")
    if not leakage_pass:
        missing.append("leakage_checks_failed")
        missing.extend(str(r) for r in leakage_reasons)
    go = all(prerequisites.values())
    return {
        "decision": "enroll_go" if go else "readiness_no_go",
        "enroll": go,
        "prerequisites": prerequisites,
        "missing_prerequisites": missing,
        "inputs": {
            "candidate_id": candidate_id,
            "candidate_qualifies": bool(candidate_qualifies),
            "ten_arm_decisions": decisions,
            "matched_minutes_qualified": bool(matched_minutes_qualified),
            "precision_adequate": precision,
            "leakage_pass": bool(leakage_pass),
        },
        "reduced_diagnostic": {
            "name": REDUCED_DIAGNOSTIC_NAME,
            "can_support_beat_m11_ensemble_claim": False,
            "disclaimer": REDUCED_DIAGNOSTIC_DISCLAIMER,
        },
        "note": (
            "a narrowed reduced diagnostic, if ever run, inherits the disclaimer above "
            "verbatim and cannot support a beat-the-ten-arm claim; independent review "
            "of the exact sealed version is still required before any enrollment"
        ),
    }


def build_preregistration_manifest(
    *,
    candidate_id: str | None = None,
    candidate_qualifies: bool = False,
    candidate_reasons: Sequence[str] = (
        "571 selection is null_insufficient_evidence: direct_game_trained and simulated "
        "both fail the >=1% relative and week-interval gates vs the ten-arm",
    ),
    candidate_evidence: Mapping[str, Any] | None = None,
    features: Sequence[str] = ALLOWED_FEATURES,
    comparator_manifest_sha256: str | None = None,
    comparator_pins_sha256: str | None = None,
    comparator_weights_sha256: str | None = None,
    freeze_sha256: str | None = None,
    report_sha256: str | None = None,
    pace: float | None = None,
    ten_arm_statuses: Mapping[str, Mapping[str, Any]] | None = None,
    matched_minutes_qualified: bool = False,
    matched_minutes_reasons: Sequence[str] = (
        "the #542-#544 prospective minutes window has not been enrolled; no live "
        "T-30 availability producer is qualified for the ten-arm minutes variant",
    ),
    minutes_identity: Mapping[str, Any] | None = None,
    sample_anchors: Sequence[Mapping[str, Any]] = SAMPLE_ANCHORS,
    remaining_games_upper_bound: int = REMAINING_GAMES_UPPER_BOUND,
    scorer_code_sha256: str | None = None,
    rehearsal: Mapping[str, Any] | None = None,
    pin_source: str = "injected",
) -> dict[str, Any]:
    """Assemble the unsealed preregistration manifest (pure; synthetic-testable)."""
    validated = validate_features(features)
    statuses: Mapping[str, Mapping[str, Any]] = (
        ten_arm_statuses if ten_arm_statuses is not None else default_ten_arm_statuses()
    )
    precision = sample_size_plan(
        sample_anchors, remaining_games_upper_bound=int(remaining_games_upper_bound)
    )
    minutes_block: dict[str, Any] = (
        dict(minutes_identity) if minutes_identity is not None else minutes_control_identity()
    )
    if scorer_code_sha256 is None:
        scorer_code_sha256 = _sha256_file(Path(__file__))
    scorer = {
        "module": "bil.evaluation.m12_preregistration",
        "function": "score_sealed_forecasts",
        "version": SCORER_VERSION,
        "code_sha256": _require_sha256("scorer_code", scorer_code_sha256),
        "reads": "sealed forecast receipts only, plus outcomes supplied after window close",
        "rejects_receipt_fields": sorted(FORBIDDEN_FEATURE_SUBSTRINGS),
    }
    leakage = {
        "pass": True,
        "checks": {
            "features_on_allowlist": True,
            "no_forbidden_external_or_market_fields": True,
            "scorer_reads_sealed_receipts_and_post_close_outcomes_only": True,
            "external_fields_dropped_by_allowlist_projection": True,
        },
    }
    readiness = decide_readiness(
        candidate_id=candidate_id,
        candidate_qualifies=candidate_qualifies,
        candidate_reasons=candidate_reasons,
        ten_arm_statuses=statuses,
        matched_minutes_qualified=matched_minutes_qualified,
        matched_minutes_reasons=matched_minutes_reasons,
        sample_precision=precision,
        leakage_pass=True,
    )
    evidence_block = (
        dict(candidate_evidence) if candidate_evidence is not None else dict(CANDIDATE_EVIDENCE_571)
    )
    return {
        "version": VERSION,
        "issue": ISSUE,
        "evidence_label": EVIDENCE_LABEL,
        "evidence_note": (
            "Preregistration protocol and freeze certification only. No prospective "
            "dates are enrolled by this manifest (enrollment is #573 after a go "
            "decision). Development evidence is retrospective replay; the rehearsal "
            "block proves machinery, not prospective readiness of any arm."
        ),
        "primary": {
            "metric": PRIMARY_METRIC,
            "loss_definition": (
                "final margin RMSE: sqrt(mean((actual home-minus-away margin including "
                "overtime - predicted margin)^2)) on paired prospective games"
            ),
            "justification": (
                "the contract integrated game decision (#572-#574) names final margin "
                "RMSE as the single primary game loss; #571 applied the same loss to "
                "direct-vs-simulated selection on the common set"
            ),
            "practical_thresholds": {
                "contract_floor_points": CONTRACT_FLOOR_POINTS,
                "min_relative_improvement": MIN_REL_IMPROVEMENT,
                "min_relative_source": "m12_frozen_candidate.MIN_REL_IMPROVEMENT (#571)",
                "effective_required_reduction_points_vs_both_controls": (
                    "max(contract floor 0.05, 1% of that control's prospective RMSE) on "
                    "the point estimate, against each control separately"
                ),
                "controls": ["ten_arm_reference", "matched_minutes_variant"],
            },
            "interval": {
                "method": "paired Monday-Sunday Eastern week-cluster bootstrap, 95% percentile",
                "draws": BOOTSTRAP_DRAWS,
                "seed": BOOTSTRAP_SEED,
                "required": "interval wholly below zero (upper bound strictly < 0) vs each control",
                "sensitivity": "whole-game paired bootstrap reported alongside",
            },
            "coverage_and_weeks": {
                "min_paired_fraction_of_expected_schedule": MIN_PAIRED_COVERAGE,
                "min_nonempty_weeks": MIN_NONEMPTY_WEEKS,
            },
            "safeguards": {
                "max_win_log_loss_degradation_vs_each_control": MAX_WIN_LOGLOSS_DEGRADATION,
                "max_abs_mean_margin_error_points": MAX_ABS_MEAN_MARGIN_ERROR,
                "max_abs_home_win_probability_bias": MAX_ABS_HOME_WIN_BIAS,
                "calibration_bins": {
                    "n_bins": CALIBRATION_N_BINS,
                    "edges": "equal width on [0,1], left-closed, last bin right-closed",
                    "report_per_bin": ["n", "mean_prob", "observed_home_win_rate"],
                },
                "margin_coverage_nominal_levels": list(MARGIN_COVERAGE_LEVELS),
                "predictive_quantiles_required": list(PREDICTIVE_QUANTILES),
                "also_report": [
                    "Brier",
                    "calibration slope/intercept",
                    "90% interval coverage",
                    "total MAE",
                ],
                "calibration_alone_cannot_rescue_margin_claim": True,
            },
        },
        "sample_size": precision,
        "scope_and_schedule": {
            **SCHEDULE_POLICY,
            "enrollment": {
                "enrolled": False,
                "window_start_date": None,
                "window_end_date": None,
                "status": "not_enrolled_no_dates_selected",
                "earliest_start_rule": (
                    "a Monday strictly after independent review of the exact sealed "
                    "version and strictly after the last inspected game date; the "
                    "denominator snapshot is pinned and timestamped before its origin"
                ),
            },
            "inspected_windows": INSPECTED_WINDOWS,
        },
        "candidate": {
            "identity": candidate_id,
            "identity_label": candidate_id if candidate_id is not None else SELECTED_NONE,
            "qualifies": bool(
                candidate_qualifies and candidate_id not in (None, "", SELECTED_NONE)
            ),
            "reasons": [str(r) for r in candidate_reasons],
            "selection_evidence_571": evidence_block,
        },
        "controls": {
            "ten_arm_reference": {
                "name": "m12-reference-v1-ten-arm",
                "comparator_manifest_sha256": _require_sha256(
                    "comparator_manifest", comparator_manifest_sha256
                ),
                "pins_sha256": _require_sha256("comparator_pins", comparator_pins_sha256),
                "weights_sha256": _require_sha256("comparator_weights", comparator_weights_sha256),
                "freeze_sha256": _require_sha256("freeze", freeze_sha256),
                "report_sha256": _require_sha256("report", report_sha256),
                "pace": pace,
                "pin_source": pin_source,
                "statuses": {str(k): dict(v) for k, v in statuses.items()},
                "ei_refresh_config_id_pin": EI_REFRESH_CONFIG_ID_PIN,
                "ei_blocking_reason": EI_REFRESH_EQUIVALENCE_REASON,
            },
            "matched_minutes_variant": {
                "name": "ten-arm with upgraded-minutes deterministic control minutes",
                "definition": (
                    "the full ten-arm ensemble (identical frozen heads, weights and pace) "
                    "scored with #545/#567 deterministic-control minutes in place of the "
                    "#536 projected minutes; the minutes substitution is the only change"
                ),
                "minutes_control_identity": minutes_block,
                "qualified_for_prospective_enrollment": bool(matched_minutes_qualified),
                "qualification_reasons": [str(r) for r in matched_minutes_reasons],
                "separation": (
                    "comparator arm only; the minutes experiment itself stays under the "
                    "#542-#544 protocol and its T-30 clock is not enrolled here"
                ),
            },
            "reduced_diagnostic": {
                "name": REDUCED_DIAGNOSTIC_NAME,
                "arms": ["ei_daily"],
                "status": "diagnostic_only",
                "can_support_beat_m11_ensemble_claim": False,
                "disclaimer": REDUCED_DIAGNOSTIC_DISCLAIMER,
            },
            "baselines": ["team_daily", "hca"],
        },
        "secondary_claims": SECONDARY_CLAIMS,
        "features": {
            "allowlist": list(validated),
            "forbidden_substrings": list(FORBIDDEN_FEATURE_SUBSTRINGS),
            "note": (
                "live external ratings and closing/market quotes are not admissible "
                "features at any origin; the frozen #349 pins are pre-window hashed "
                "comparator identity, so any change invalidates this manifest"
            ),
        },
        "clocks": {
            "daily_rating_cutoff": DAILY_CUTOFF,
            "game_forecast_origin": f"T-{ORIGIN_MINUTES_BEFORE_TIP} minutes (scheduled tip)",
            "freeze_deadline": f"T-{FREEZE_DEADLINE_MINUTES_BEFORE_TIP} minutes (origin + 5)",
            "verification": "origin <= generated <= freeze <= T-25 and freeze < witnessed actual tip",
            "minutes_control_clock": (
                "T-30 availability snapshot for the matched-minutes variant inputs only; "
                "the separate minutes experiment keeps its own clock and enrollment"
            ),
            "origin_note": (
                "#571 retrospective selection used daily-cutoff examples; the prospective "
                "protocol freezes the contract pregame clock (T-30/T-25, the #540 delivery "
                "clock). A future challenger must be re-pinned at this origin before "
                "enrollment; no challenger is pinned here because none qualified."
            ),
        },
        "retraining_policy": {
            "frozen_weights_no_refit_during_window": True,
            "challenger": "no weight, calibration or feature refit during the window",
            "comparator_arms": (
                "daily snapshot refits under each arm's frozen config/heads are the "
                "arms' own permitted update (#541); heads, weights and preprocessing "
                "never refit"
            ),
            "configuration_change": "any change requires a fresh registration and a fresh window",
        },
        "uncertainty_draws": {
            "simulated_arm_draws_per_game": SIM_DRAWS_PER_GAME,
            "simulated_arm_seed": SIM_SEED,
            "simulated_arm_status": "not_selected_control_only_from_571",
            "margin_coverage_levels": list(MARGIN_COVERAGE_LEVELS),
            "predictive_quantiles": list(PREDICTIVE_QUANTILES),
        },
        "compute_caps": COMPUTE_CAPS,
        "scorer": scorer,
        "leakage_checks": leakage,
        "readiness": readiness,
        "rehearsal": dict(rehearsal) if rehearsal is not None else {"status": "not_run"},
    }


def seal_manifest(manifest: Mapping[str, Any]) -> dict[str, Any]:
    """Return a copy carrying ``manifest_sha256`` over its canonical encoding."""
    sealed = {str(k): v for k, v in manifest.items() if k != "manifest_sha256"}
    sealed["manifest_sha256"] = records_digest(sealed)
    return sealed


def _require_eq(label: str, actual: Any, expected: Any) -> None:
    if actual != expected:
        raise ValueError(
            f"{label} differs from the code-owned constant: {actual!r} != {expected!r}"
        )


def _expected_freeze_report_hashes() -> tuple[str, str]:
    """Committed freeze/report digests: loader-derived when available, else constants."""
    try:
        from bil.evaluation.m12_qualify import verified_frozen_inputs

        _freeze, _report, freeze_sha, report_sha = verified_frozen_inputs()
        return str(freeze_sha), str(report_sha)
    except Exception:
        return EXPECTED_FREEZE_SHA256, EXPECTED_REPORT_SHA256


def verify_manifest(manifest: Mapping[str, Any]) -> dict[str, Any]:
    """Verify a sealed manifest against code-owned constants and re-derivations.

    Nothing readiness-bearing is trusted from the manifest itself: candidate
    identity must match the #571 selection evidence, arm statuses may not exceed
    the code-owned ``default_ten_arm_statuses()`` ceilings (EI can never exceed
    ``conditionally_ready`` while its refresh equivalence is unconfirmed), sample
    anchors/bound are pinned to module constants, leakage is recomputed from the
    allowlist, and enrollment/clocks/caps/pins must equal module constants (or
    be re-derived from committed files when the loader is available). Synthetic
    fixtures (``pin_source == "synthetic_fixture"``) may carry fabricated pins
    but verify **refuses** any ``enroll_go`` decision for them.
    """
    payload = {str(k): v for k, v in manifest.items()}
    stored = payload.pop("manifest_sha256", None)
    if stored is None or records_digest(payload) != stored:
        raise ValueError("preregistration manifest differs from its canonical digest")
    if payload.get("version") != VERSION or payload.get("issue") != ISSUE:
        raise ValueError("preregistration manifest version/issue differ from registered constants")
    primary = payload.get("primary")
    if not isinstance(primary, Mapping) or primary.get("metric") != PRIMARY_METRIC:
        raise ValueError("preregistration primary metric differs from the frozen margin RMSE")
    thresholds = primary["practical_thresholds"]
    _require_eq("contract floor", float(thresholds["contract_floor_points"]), CONTRACT_FLOOR_POINTS)
    _require_eq(
        "relative-improvement threshold",
        float(thresholds["min_relative_improvement"]),
        MIN_REL_IMPROVEMENT,
    )
    _require_eq(
        "primary controls",
        list(thresholds.get("controls", [])),
        ["ten_arm_reference", "matched_minutes_variant"],
    )
    interval = primary.get("interval", {})
    _require_eq("bootstrap draws", int(interval.get("draws", -1)), BOOTSTRAP_DRAWS)
    _require_eq("bootstrap seed", int(interval.get("seed", -1)), BOOTSTRAP_SEED)
    coverage_block = primary.get("coverage_and_weeks", {})
    _require_eq(
        "min paired coverage",
        float(coverage_block.get("min_paired_fraction_of_expected_schedule", -1)),
        MIN_PAIRED_COVERAGE,
    )
    _require_eq(
        "min nonempty weeks", int(coverage_block.get("min_nonempty_weeks", -1)), MIN_NONEMPTY_WEEKS
    )
    safeguards = primary.get("safeguards", {})
    _require_eq(
        "max win log-loss degradation",
        float(safeguards.get("max_win_log_loss_degradation_vs_each_control", -1)),
        MAX_WIN_LOGLOSS_DEGRADATION,
    )
    _require_eq(
        "max abs mean margin error",
        float(safeguards.get("max_abs_mean_margin_error_points", -1)),
        MAX_ABS_MEAN_MARGIN_ERROR,
    )
    _require_eq(
        "max abs home-win bias",
        float(safeguards.get("max_abs_home_win_probability_bias", -1)),
        MAX_ABS_HOME_WIN_BIAS,
    )
    _require_eq(
        "calibration bins",
        int(safeguards.get("calibration_bins", {}).get("n_bins", -1)),
        CALIBRATION_N_BINS,
    )
    _require_eq(
        "margin coverage levels",
        list(safeguards.get("margin_coverage_nominal_levels", [])),
        list(MARGIN_COVERAGE_LEVELS),
    )
    _require_eq(
        "predictive quantiles",
        list(safeguards.get("predictive_quantiles_required", [])),
        list(PREDICTIVE_QUANTILES),
    )
    # Features + leakage: recomputed from the allowlist, never from stored flags.
    features_block = payload.get("features")
    if not isinstance(features_block, Mapping):
        raise ValueError("preregistration manifest is missing its feature allowlist block")
    validate_features([str(f) for f in features_block.get("allowlist", [])])
    _require_eq(
        "forbidden substrings",
        list(features_block.get("forbidden_substrings", [])),
        list(FORBIDDEN_FEATURE_SUBSTRINGS),
    )
    _require_eq("leakage checks block", payload.get("leakage_checks"), EXPECTED_LEAKAGE_CHECKS)
    leakage_pass_recomputed = True  # validate_features above fails closed otherwise
    controls = payload.get("controls")
    if not isinstance(controls, Mapping):
        raise ValueError("preregistration manifest is missing its controls block")
    ten_block = controls.get("ten_arm_reference")
    if not isinstance(ten_block, Mapping):
        raise ValueError("preregistration manifest is missing the ten-arm control block")
    synthetic = ten_block.get("pin_source") == SYNTHETIC_PIN_SOURCE
    # Sample size: anchors/bound pinned to code constants (non-synthetic).
    sample_block = payload.get("sample_size")
    if not isinstance(sample_block, Mapping):
        raise ValueError("preregistration manifest is missing its sample-size block")
    if not synthetic:
        _require_eq(
            "remaining games upper bound",
            int(sample_block["remaining_games_upper_bound"]),
            REMAINING_GAMES_UPPER_BOUND,
        )
        _require_eq("sample-size power", float(sample_block["power"]), POWER)
        stored_anchors = [dict(a) for a in sample_block["anchors"]]
        _require_eq("sample anchor count", len(stored_anchors), len(SAMPLE_ANCHORS))
        for stored_anchor, expected_anchor in zip(stored_anchors, SAMPLE_ANCHORS, strict=True):
            for field in ("source", "cluster", "n_games", "n_nonempty_weeks", "control_rmse"):
                _require_eq(
                    f"sample anchor {field}",
                    stored_anchor.get(field),
                    expected_anchor.get(field),
                )
            _require_eq(
                "sample anchor ci_width_points",
                float(stored_anchor["ci_width_points"]),
                float(expected_anchor["ci_width_points"]),
            )
        anchor_inputs: Sequence[Mapping[str, Any]] = SAMPLE_ANCHORS
        bound_inputs = REMAINING_GAMES_UPPER_BOUND
    else:
        anchor_inputs = [dict(a) for a in sample_block["anchors"]]
        bound_inputs = int(sample_block["remaining_games_upper_bound"])
    recomputed = sample_size_plan(
        anchor_inputs,
        remaining_games_upper_bound=bound_inputs,
        power=float(sample_block["power"]),
    )
    for key in (
        "adopted_sd_paired_sqerr_diff",
        "required_games_at_contract_floor",
        "required_games_at_1pct_relative",
        "precision_adequate",
        "precision_adequate_at_contract_floor",
        "precision_adequate_at_1pct_relative",
    ):
        if sample_block.get(key) != recomputed[key]:
            raise ValueError(f"sample-size block differs from recomputation at {key}")
    # Reduced diagnostic: full block equality incl. the verbatim disclaimer.
    _require_eq(
        "reduced diagnostic block",
        controls.get("reduced_diagnostic"),
        {
            "name": REDUCED_DIAGNOSTIC_NAME,
            "arms": ["ei_daily"],
            "status": "diagnostic_only",
            "can_support_beat_m11_ensemble_claim": False,
            "disclaimer": REDUCED_DIAGNOSTIC_DISCLAIMER,
        },
    )
    _require_eq("baselines", list(controls.get("baselines", [])), ["team_daily", "hca"])
    _require_eq("ten-arm name", ten_block.get("name"), "m12-reference-v1-ten-arm")
    _require_eq(
        "EI refresh config pin", ten_block.get("ei_refresh_config_id_pin"), EI_REFRESH_CONFIG_ID_PIN
    )
    _require_eq(
        "EI blocking reason", ten_block.get("ei_blocking_reason"), EI_REFRESH_EQUIVALENCE_REASON
    )
    readiness = payload.get("readiness")
    if not isinstance(readiness, Mapping) or not isinstance(readiness.get("inputs"), Mapping):
        raise ValueError("preregistration manifest is missing its readiness block")
    inputs = readiness["inputs"]
    ten = ten_block["statuses"]
    if not isinstance(ten, Mapping) or not ten:
        raise ValueError("ten-arm statuses block is missing or empty")
    # Candidate consistency: inputs flag, candidate block and #571 evidence must agree.
    candidate_block = payload.get("candidate")
    if not isinstance(candidate_block, Mapping) or not isinstance(
        candidate_block.get("selection_evidence_571"), Mapping
    ):
        raise ValueError("preregistration manifest is missing its candidate block")
    evidence = candidate_block["selection_evidence_571"]
    identity = candidate_block.get("identity")
    selected = evidence.get("selected_candidate")
    expected_identity = None if selected in (None, SELECTED_NONE) else selected
    if identity != expected_identity:
        raise ValueError("candidate identity differs from the selection evidence outcome")
    if inputs.get("candidate_id") != identity:
        raise ValueError("readiness candidate_id differs from the candidate identity")
    _require_eq(
        "candidate identity label",
        candidate_block.get("identity_label"),
        identity if identity is not None else SELECTED_NONE,
    )
    qualifies_formula = bool(
        inputs.get("candidate_qualifies", False) and identity not in (None, "", SELECTED_NONE)
    )
    if (
        candidate_block.get("qualifies") != qualifies_formula
        or bool(inputs.get("candidate_qualifies", False)) != qualifies_formula
    ):
        raise ValueError("candidate qualifies flags are inconsistent with the identity/evidence")
    if not synthetic:
        # Code-owned #571 outcome pin: the real #571 evidence file encodes its
        # selection as selected_candidate == SELECTED_NONE (null_insufficient_
        # evidence; CANDIDATE_EVIDENCE_571["selected_candidate"] carries the same
        # value, though the extracted evidence block differs from the constant
        # in prose fields such as "source"). No evidence-file path is pinned in
        # the manifest to re-extract from, so the outcome is pinned by constant:
        # a future qualifying candidate requires a code/version change here,
        # exactly like the producer ceilings. This blocks the consistent-
        # forgery attack (identity/label/qualifies/selected flipped together).
        _require_eq(
            "selection evidence selected_candidate",
            selected,
            SELECTED_NONE,
        )
        _require_eq("retained reference", evidence.get("retained_reference"), "ten_arm_reference")
        _require_eq(
            "reproduction status",
            evidence.get("reproduction_status"),
            "pending_external_reproduction",
        )
        _require_eq(
            "candidate evidence sha256",
            evidence.get("evidence_sha256"),
            str(CANDIDATE_EVIDENCE_571["evidence_sha256"]),
        )
        evaluated_block = evidence.get("evaluated")
        if not isinstance(evaluated_block, Mapping):
            raise ValueError("selection evidence is missing its evaluated-candidate block")
        for evaluated_arm in ("direct_game_trained", "simulated"):
            entry = evaluated_block.get(evaluated_arm)
            if (
                not isinstance(entry, Mapping)
                or entry.get("passes_all_computable_gates") is not False
            ):
                raise ValueError(
                    f"selection evidence for {evaluated_arm} does not record a failing "
                    "gate outcome under the #571 selection"
                )
    # Arm-status ceilings against the code-owned producer classification.
    ceilings = default_ten_arm_statuses()
    if not synthetic:
        _require_eq("ten-arm status arms", sorted(str(a) for a in ten), sorted(ceilings))
    decisions: dict[str, str] = {}
    for arm, row in ten.items():
        if not isinstance(row, Mapping):
            raise ValueError(f"status for {arm} is not a mapping")
        decision = str(row.get("decision", ""))
        if decision not in STATUS_ORDER:
            raise ValueError(f"status for {arm} carries unknown decision {decision!r}")
        decisions[str(arm)] = decision
        if row.get("prospective_ready") != (decision == "prospective_ready"):
            raise ValueError(f"status for {arm}: prospective_ready flag inconsistent with decision")
        if row.get("conditionally_ready") != (decision == "conditionally_ready"):
            raise ValueError(
                f"status for {arm}: conditionally_ready flag inconsistent with decision"
            )
        if not synthetic:
            ceiling_decision = str(ceilings[str(arm)]["decision"])
            if STATUS_ORDER[decision] > STATUS_ORDER[ceiling_decision]:
                raise ValueError(
                    f"status for {arm} ({decision}) exceeds the code-owned ceiling "
                    f"({ceiling_decision}) from the producer classification"
                )
    if not synthetic:
        ei_reasons = [str(r) for r in ten["ei_daily"].get("reasons", [])]
        if EI_REFRESH_EQUIVALENCE_REASON not in ei_reasons:
            raise ValueError(
                "ei_daily status is missing the refresh-config equivalence blocking reason"
            )
    _require_eq("readiness ten-arm decisions", inputs.get("ten_arm_decisions"), decisions)
    # Matched-minutes qualification: cross-checked; code-owned ceiling is False
    # (no qualified live producer exists in code) for every non-synthetic manifest.
    matched_block = controls.get("matched_minutes_variant")
    if not isinstance(matched_block, Mapping):
        raise ValueError("preregistration manifest is missing the matched-minutes control block")
    matched_flag = bool(matched_block.get("qualified_for_prospective_enrollment", False))
    if bool(inputs.get("matched_minutes_qualified", False)) != matched_flag:
        raise ValueError("readiness matched-minutes flag differs from the control block")
    if not synthetic and matched_flag:
        raise ValueError(
            "matched-minutes variant claims prospective qualification, but no qualified "
            "live producer exists in code (ceiling: not qualified)"
        )
    # Enrollment, clocks, caps, retraining, uncertainty: module-constant equality.
    scope = payload.get("scope_and_schedule")
    if not isinstance(scope, Mapping):
        raise ValueError("preregistration manifest is missing its scope block")
    for key, expected_value in SCHEDULE_POLICY.items():
        _require_eq(f"schedule policy {key}", scope.get(key), expected_value)
    _require_eq("inspected windows", scope.get("inspected_windows"), INSPECTED_WINDOWS)
    enrollment = scope.get("enrollment", {})
    if enrollment.get("enrolled") is not False:
        raise ValueError("enrollment block must stay not-enrolled in a preregistration manifest")
    if (
        enrollment.get("window_start_date") is not None
        or enrollment.get("window_end_date") is not None
    ):
        raise ValueError("enrollment window dates must be null (no dates selected)")
    _require_eq("enrollment status", enrollment.get("status"), "not_enrolled_no_dates_selected")
    clocks = payload.get("clocks", {})
    _require_eq("daily cutoff", clocks.get("daily_rating_cutoff"), DAILY_CUTOFF)
    _require_eq(
        "game forecast origin",
        clocks.get("game_forecast_origin"),
        f"T-{ORIGIN_MINUTES_BEFORE_TIP} minutes (scheduled tip)",
    )
    _require_eq(
        "freeze deadline",
        clocks.get("freeze_deadline"),
        f"T-{FREEZE_DEADLINE_MINUTES_BEFORE_TIP} minutes (origin + 5)",
    )
    _require_eq(
        "clock verification",
        clocks.get("verification"),
        "origin <= generated <= freeze <= T-25 and freeze < witnessed actual tip",
    )
    _require_eq("compute caps", payload.get("compute_caps"), COMPUTE_CAPS)
    retraining = payload.get("retraining_policy", {})
    if retraining.get("frozen_weights_no_refit_during_window") is not True:
        raise ValueError(
            "retraining policy must keep frozen weights with no refit during the window"
        )
    uncertainty = payload.get("uncertainty_draws", {})
    _require_eq(
        "sim draws per game",
        int(uncertainty.get("simulated_arm_draws_per_game", -1)),
        SIM_DRAWS_PER_GAME,
    )
    _require_eq("sim seed", int(uncertainty.get("simulated_arm_seed", -1)), SIM_SEED)
    _require_eq(
        "uncertainty coverage levels",
        list(uncertainty.get("margin_coverage_levels", [])),
        list(MARGIN_COVERAGE_LEVELS),
    )
    _require_eq(
        "uncertainty quantiles",
        list(uncertainty.get("predictive_quantiles", [])),
        list(PREDICTIVE_QUANTILES),
    )
    _require_eq("secondary claims block", payload.get("secondary_claims"), SECONDARY_CLAIMS)
    # Pins: committed-file constants (loader-derived when available) + scorer/minutes
    # recomputation. Synthetic fixtures may carry fabricated pins (capped below).
    scorer_block = payload.get("scorer", {})
    _require_eq("scorer module", scorer_block.get("module"), "bil.evaluation.m12_preregistration")
    _require_eq("scorer function", scorer_block.get("function"), "score_sealed_forecasts")
    _require_eq("scorer version", scorer_block.get("version"), SCORER_VERSION)
    _require_eq(
        "scorer rejected fields",
        list(scorer_block.get("rejects_receipt_fields", [])),
        sorted(FORBIDDEN_FEATURE_SUBSTRINGS),
    )
    if synthetic:
        for label, value in (
            ("freeze", ten_block.get("freeze_sha256")),
            ("report", ten_block.get("report_sha256")),
            ("comparator pins", ten_block.get("pins_sha256")),
            ("comparator weights", ten_block.get("weights_sha256")),
            ("comparator manifest", ten_block.get("comparator_manifest_sha256")),
            ("scorer code", scorer_block.get("code_sha256")),
        ):
            if value is not None:
                _require_sha256(label, str(value))
    else:
        expected_freeze, expected_report = _expected_freeze_report_hashes()
        _require_eq("freeze sha256", ten_block.get("freeze_sha256"), expected_freeze)
        _require_eq("report sha256", ten_block.get("report_sha256"), expected_report)
        _require_eq(
            "comparator pins sha256", ten_block.get("pins_sha256"), EXPECTED_COMPARATOR_PINS_SHA256
        )
        _require_eq(
            "comparator weights sha256",
            ten_block.get("weights_sha256"),
            EXPECTED_COMPARATOR_WEIGHTS_SHA256,
        )
        pace_raw = ten_block.get("pace")
        if pace_raw is None:
            raise ValueError("comparator pace pin is missing")
        _require_eq("pace", float(pace_raw), EXPECTED_PACE)
        if (
            _require_sha256("comparator manifest", ten_block.get("comparator_manifest_sha256"))
            is None
        ):
            raise ValueError("comparator manifest sha256 must be present (format-checked pin)")
        try:
            expected_scorer_sha = _sha256_file(Path(__file__))
        except OSError:
            _require_sha256("scorer code", scorer_block.get("code_sha256"))
        else:
            _require_eq("scorer code sha256", scorer_block.get("code_sha256"), expected_scorer_sha)
        minutes_identity_block = matched_block.get("minutes_control_identity", {})
        try:
            expected_minutes = minutes_control_identity()
        except (OSError, ImportError):
            for key, value in dict(minutes_identity_block.get("source_sha256", {})).items():
                _require_sha256(f"minutes source {key}", str(value))
        else:
            _require_eq(
                "minutes availability-calibration version",
                minutes_identity_block.get("availability_calibration_version"),
                expected_minutes["availability_calibration_version"],
            )
            _require_eq(
                "minutes rotations version",
                minutes_identity_block.get("rotations_version"),
                expected_minutes["rotations_version"],
            )
            _require_eq(
                "minutes deterministic control",
                minutes_identity_block.get("deterministic_control"),
                expected_minutes["deterministic_control"],
            )
            _require_eq(
                "minutes source sha256",
                minutes_identity_block.get("source_sha256"),
                expected_minutes["source_sha256"],
            )
    # Readiness: re-derived from cross-checked fields + recomputed precision/leakage.
    expected_inputs = {
        "candidate_id": identity,
        "candidate_qualifies": qualifies_formula,
        "ten_arm_decisions": decisions,
        "matched_minutes_qualified": matched_flag,
        "precision_adequate": bool(recomputed["precision_adequate"]),
        "leakage_pass": leakage_pass_recomputed,
    }
    _require_eq("readiness inputs", dict(inputs), expected_inputs)
    rederived = decide_readiness(
        candidate_id=identity,
        candidate_qualifies=qualifies_formula,
        candidate_reasons=(
            [str(r) for r in candidate_block.get("reasons", [])] if not qualifies_formula else []
        ),
        ten_arm_statuses={str(k): v for k, v in ten.items()},
        matched_minutes_qualified=matched_flag,
        matched_minutes_reasons=(
            [str(r) for r in matched_block.get("qualification_reasons", [])]
            if not matched_flag
            else []
        ),
        sample_precision={"precision_adequate": bool(recomputed["precision_adequate"])},
        leakage_pass=leakage_pass_recomputed,
        leakage_reasons=[],
    )
    # Entire-block equality: downstream readers (#573) may consume enroll /
    # reduced_diagnostic / note fields that a decision-only comparison would
    # let a reseal forge while keeping decision == readiness_no_go.
    if dict(readiness) != rederived:
        differing = sorted(
            key
            for key in set(readiness) | set(rederived)
            if readiness.get(key) != rederived.get(key)
        )
        raise ValueError(f"readiness block differs from the re-derived block at {differing}")
    if synthetic and rederived["decision"] == "enroll_go":
        raise ValueError(
            "synthetic-fixture manifests cannot verify as enroll_go "
            "(fabricated pins are capped at readiness_no_go)"
        )
    return payload | {"manifest_sha256": stored}


def write_manifest(manifest: Mapping[str, Any], output: Path) -> Path:
    """Write the sealed manifest refuse-overwrite, under a temp dir outside the repo."""
    resolved = output.resolve()
    if resolved.exists():
        raise ValueError(f"Refusing to overwrite existing preregistration manifest: {resolved}")
    temp_roots = {
        Path(tempfile.gettempdir()).resolve(),
        Path("/tmp").resolve(),
        Path("/private/tmp").resolve(),
    }
    if not any(resolved.is_relative_to(root) for root in temp_roots):
        raise ValueError("preregistration output must be under a temp directory (/tmp)")
    for parent in Path(__file__).resolve().parents:
        if (parent / "pyproject.toml").is_file():
            if resolved.is_relative_to(parent):
                raise ValueError("preregistration output must be outside the repository (use /tmp)")
            break
    sealed = seal_manifest(manifest)
    verify_manifest(sealed)
    resolved.parent.mkdir(parents=True, exist_ok=True)
    try:
        with resolved.open("x", encoding="utf-8") as handle:
            handle.write(json.dumps(sealed, indent=2, sort_keys=True) + "\n")
    except FileExistsError:
        raise ValueError(
            f"Refusing to overwrite existing preregistration manifest: {resolved}"
        ) from None
    return resolved


def read_manifest(path: Path) -> dict[str, Any]:
    """Load a preregistration manifest file and verify it (fail closed)."""
    return verify_manifest(dict(json.loads(path.read_text(encoding="utf-8"))))


# --- independent scorer (sealed receipts + post-close outcomes only) ----------------

_FORBIDDEN_RECEIPT_KEYS = {
    "actual_margin",
    "margin",
    "home_win",
    "outcome",
    "actual_home",
    "actual_away",
    "closing_spread",
    "market_spread",
    "moneyline",
}


def score_sealed_forecasts(
    sealed_rows: Sequence[Mapping[str, Any]],
    outcomes: Mapping[Any, Mapping[str, Any]],
    *,
    control_arms: Sequence[str] = ("ten_arm_reference", "matched_minutes_variant"),
    expected_games: int | None = None,
    draws: int = BOOTSTRAP_DRAWS,
    seed: int = BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """Score sealed margin/win-probability forecasts against post-close outcomes.

    Rows must be sealed receipts: ``{game_id, arm, margin_pred, win_prob, day}``
    (``day`` may be a date or ISO string, on the receipt or the outcome; a
    receipt with neither ``day`` nor ``week_monday`` is rejected). Receipt keys
    containing any forbidden substring (market/closing/quote/odds/…) or matching
    the exact outcome-key denylist are rejected. Outcomes are read only here,
    after every receipt is sealed. Per-contrast ``passes_primary_gates`` mirrors
    the decision gates: contract floor + 1% relative + week interval < 0 +
    ≥20 nonempty weeks + win-log-loss / mean-error / home-win-bias safeguards,
    all computed on the paired subset (the relative gate uses paired-subset
    RMSEs for both arms, never full-arm RMSEs over unpaired rows); paired
    coverage is reported globally.
    """
    import numpy as np

    from bil.models.m12_direct_margin import arm_scoring, calibration_bins
    from bil.models.m12_frozen_candidate import paired_week_bootstrap

    seen: set[tuple[Any, str]] = set()
    by_arm: dict[str, list[Mapping[str, Any]]] = {}
    for row in sealed_rows:
        forbidden = sorted(
            str(key)
            for key in row
            if str(key) in _FORBIDDEN_RECEIPT_KEYS
            or any(needle in str(key).lower() for needle in FORBIDDEN_FEATURE_SUBSTRINGS)
        )
        if forbidden:
            raise ValueError(f"sealed receipt carries forbidden fields: {forbidden}")
        key = (row["game_id"], str(row["arm"]))
        if key in seen:
            raise ValueError(f"duplicate sealed receipt for game/arm {key}")
        seen.add(key)
        prob = float(row["win_prob"])
        if not math.isfinite(float(row["margin_pred"])) or not 0.0 <= prob <= 1.0:
            raise ValueError(f"sealed receipt for {key} has non-finite or out-of-range values")
        by_arm.setdefault(str(row["arm"]), []).append(row)
    if not by_arm:
        raise ValueError("no sealed forecasts supplied to the scorer")
    games = sorted({row["game_id"] for rows in by_arm.values() for row in rows}, key=str)
    missing_outcomes = [g for g in games if g not in outcomes]
    if missing_outcomes:
        raise ValueError(f"outcomes missing for sealed games: {missing_outcomes[:5]}")

    def _arrays(arm: str) -> tuple[Any, Any, Any, list[int], list[Any]]:
        rows = sorted(by_arm.get(arm, []), key=lambda r: str(r["game_id"]))
        margin = np.array([float(outcomes[r["game_id"]]["margin"]) for r in rows], dtype=np.float64)
        home_win = np.array([float(outcomes[r["game_id"]]["margin"]) > 0 for r in rows], dtype=bool)
        pred = np.array([float(r["margin_pred"]) for r in rows], dtype=np.float64)
        prob = np.array([float(r["win_prob"]) for r in rows], dtype=np.float64)
        weeks: list[int] = []
        for r in rows:
            raw_day = r.get("day") or outcomes[r["game_id"]].get("day")
            if raw_day is None:
                if "week_monday" not in r:
                    raise ValueError(
                        f"sealed receipt for game {r['game_id']!r} arm {arm!r} has no day "
                        "(or week_monday); week clustering would be undefined"
                    )
                weeks.append(int(r["week_monday"]))
            elif isinstance(raw_day, date):
                weeks.append(raw_day.toordinal() - raw_day.weekday())
            else:
                day = date.fromisoformat(str(raw_day)[:10])
                weeks.append(day.toordinal() - day.weekday())
        return margin, home_win, (pred, prob), weeks, [r["game_id"] for r in rows]

    arms_out: dict[str, Any] = {}
    arrays: dict[str, tuple[Any, Any, Any, list[int], list[Any]]] = {}
    for arm in sorted(by_arm):
        margin, home_win, (pred, prob), weeks, _game_ids = _arrays(arm)
        arrays[arm] = (margin, home_win, (pred, prob), weeks, _game_ids)
        arms_out[arm] = {
            **arm_scoring(margin, home_win, pred, prob),
            "win_brier": float(np.mean((prob - home_win.astype(np.float64)) ** 2))
            if len(prob)
            else None,
            "home_win_bias": (
                float(np.mean(prob) - float(np.mean(home_win))) if len(prob) else None
            ),
            "calibration_bins": calibration_bins(home_win, prob, n_bins=CALIBRATION_N_BINS),
            "n_nonempty_weeks": len(set(weeks)),
        }
    contrasts: dict[str, Any] = {}
    for arm in sorted(by_arm):
        for control in control_arms:
            if arm == control or control not in by_arm:
                continue
            margin_a, hw_a, (pred_a, prob_a), weeks_a, games_a = arrays[arm]
            _margin_b, _hw_b, (pred_b, prob_b), _weeks_b, games_b = arrays[control]
            pos_b = {g: i for i, g in enumerate(games_b)}
            common = [g for g in games_a if g in pos_b]
            if not common:
                continue
            pos_a = {g: i for i, g in enumerate(games_a)}
            idx_a = np.array([pos_a[g] for g in common], dtype=int)
            idx_b = np.array([pos_b[g] for g in common], dtype=int)
            boot = paired_week_bootstrap(
                margin_a[idx_a],
                hw_a[idx_a],
                pred_a[idx_a],
                prob_a[idx_a],
                pred_b[idx_b],
                prob_b[idx_b],
                [weeks_a[pos_a[g]] for g in common],
                draws=int(draws),
                seed=int(seed),
            )
            # Relative gate on the PAIRED subset only (same games both arms):
            # full-arm RMSEs would credit unpaired rows the control never faced.
            paired_margin = margin_a[idx_a]
            paired_candidate_rmse = float(np.sqrt(np.mean((paired_margin - pred_a[idx_a]) ** 2)))
            paired_control_rmse = float(np.sqrt(np.mean((paired_margin - pred_b[idx_b]) ** 2)))
            rel = (
                (paired_control_rmse - paired_candidate_rmse) / paired_control_rmse
                if paired_control_rmse > 0
                else None
            )
            ci = boot.get("delta_rmse_ci95")
            reasons: list[str] = []
            if boot.get("delta_rmse") is None or float(boot["delta_rmse"]) > -CONTRACT_FLOOR_POINTS:
                reasons.append("point_estimate_above_contract_floor")
            if rel is None or rel < MIN_REL_IMPROVEMENT:
                reasons.append("relative_improvement_below_1pct")
            if not (isinstance(ci, list) and float(ci[1]) < 0.0):
                reasons.append("week_interval_upper_not_below_zero")
            if int(boot.get("n_nonempty_weeks") or 0) < MIN_NONEMPTY_WEEKS:
                reasons.append("fewer_than_20_nonempty_weeks")

            def _logloss(prob: Any, hw: Any) -> float:
                p = np.clip(np.asarray(prob, dtype=np.float64), 1e-15, 1.0 - 1e-15)
                y = np.asarray(hw, dtype=np.float64)
                return float(np.mean(-(y * np.log(p) + (1.0 - y) * np.log(1.0 - p))))

            paired_hw = hw_a[idx_a]
            ll_degradation = _logloss(prob_a[idx_a], paired_hw) - _logloss(prob_b[idx_b], paired_hw)
            mean_margin_error = float(np.mean(pred_a[idx_a] - paired_margin))
            home_win_bias = float(np.mean(prob_a[idx_a]) - np.mean(paired_hw))
            if ll_degradation > MAX_WIN_LOGLOSS_DEGRADATION:
                reasons.append("win_log_loss_degradation_above_max")
            if abs(mean_margin_error) > MAX_ABS_MEAN_MARGIN_ERROR:
                reasons.append("abs_mean_margin_error_above_max")
            if abs(home_win_bias) > MAX_ABS_HOME_WIN_BIAS:
                reasons.append("abs_home_win_probability_bias_above_max")
            contrasts[f"{arm}_minus_{control}"] = {
                **boot,
                "relative_improvement": rel,
                "paired_candidate_rmse": paired_candidate_rmse,
                "paired_control_rmse": paired_control_rmse,
                "required_reduction_points": max(
                    CONTRACT_FLOOR_POINTS, MIN_REL_IMPROVEMENT * paired_control_rmse
                ),
                "safeguards_on_paired_subset": {
                    "win_log_loss_degradation": ll_degradation,
                    "mean_margin_error": mean_margin_error,
                    "home_win_probability_bias": home_win_bias,
                },
                "passes_primary_gates": not reasons,
                "gate_reasons": reasons,
            }
    paired_game_sets = [{row["game_id"] for row in rows} for rows in by_arm.values() if rows]
    paired_games = set.intersection(*paired_game_sets) if paired_game_sets else set()
    paired = len(paired_games)
    denominator = int(expected_games) if expected_games is not None else len(games)
    coverage = (paired / denominator) if denominator else 0.0
    return {
        "scorer_version": SCORER_VERSION,
        "primary_metric": PRIMARY_METRIC,
        "n_expected_games": denominator,
        "n_paired_games": int(paired),
        "paired_coverage_fraction": coverage,
        "coverage_gate_pass": bool(coverage >= MIN_PAIRED_COVERAGE),
        "arms": arms_out,
        "contrasts_vs_controls": contrasts,
        "note": (
            "outcomes were read only by this scorer after sealing; delta is candidate "
            "minus control (negative favours the candidate)"
        ),
    }


# --- blind rehearsal through the #540 delivery machinery ----------------------------


def summarize_rehearsal(attempts: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Count rehearsal attempts; failures keep their reason codes, never raise."""
    counts: dict[str, int] = {}
    failures: list[dict[str, Any]] = []
    for attempt in attempts:
        status = str(attempt.get("status", "failure"))
        counts[status] = counts.get(status, 0) + 1
        if status != "success":
            failures.append(
                {
                    "game_id": attempt.get("game_id"),
                    "arm": attempt.get("arm"),
                    "status": status,
                    "reason_code": str(attempt.get("reason_code", status)),
                }
            )
    return {"counts": counts, "failures": failures, "n_attempts": len(attempts)}


def _minutes_mae(
    predicted: Mapping[str, Mapping[str, float]], actual: Mapping[str, Mapping[str, float]]
) -> float:
    errors: list[float] = []
    for team, rows in predicted.items():
        actual_rows = actual.get(team, {})
        for player in set(rows) | set(actual_rows):
            errors.append(abs(float(rows.get(player, 0.0)) - float(actual_rows.get(player, 0.0))))
    return float(sum(errors) / len(errors)) if errors else 0.0


def run_blind_rehearsal(root: Path, *, n_games: int = 6) -> dict[str, Any]:
    """Outcome-blind delivery rehearsal on the #540 machinery (simulated clocks).

    Seals candidate+control minutes bundles through the witness/delivery path,
    admits them with the independent reader, then scores the sealed minutes
    against synthetic actuals supplied only after every seal is admitted.
    Faults (missing, duplicate, truncated, invalid correction, partial inputs)
    are recorded with reason codes. Fixture games/dates/clocks are synthetic:
    this proves machinery, never prospective readiness of any arm. The
    ``scoring_reproduced`` flag is a deterministic re-run of the same scoring
    function over the same receipts; the synthetic actuals are the fixture
    arm's own minutes (fixture MAE 0.0 by construction); and the external-field
    probe fields are never read by the scorer — those flags check projection
    and determinism mechanics only.
    """
    from bil.evaluation.m12_delivery import (
        Evidence,
        input_pin,
        make_bundle,
        read_delivery,
    )
    from bil.evaluation.m12_delivery import (
        counts as delivery_counts,
    )
    from bil.evaluation.m12_rehearsal import candidate as fixture_candidate
    from bil.evaluation.m12_rehearsal import controls_for, slate
    from bil.evaluation.m12_witness import digest, encode, initialize, open_receipt, submit

    started = time.perf_counter()
    public = initialize(root)
    start = datetime.now(UTC) + timedelta(seconds=3)
    plan = slate(start, size=int(n_games))
    denominator = submit(root, "denominator", plan.payload())
    time.sleep(max(0.0, (start - datetime.now(UTC)).total_seconds()))
    deliveries: dict[str, list[bytes]] = {}
    payloads: dict[str, bytes] = {}
    for game in plan.games:
        snapshot, projection = controls_for(game)
        fixture = fixture_candidate(projection)
        projection = replace(projection, generated_at=datetime.now(UTC))
        payload = make_bundle(plan, denominator, game, snapshot, projection, fixture)
        payloads[game.game_id] = payload
        deliveries[game.game_id] = [submit(root, game.game_id, payload)]
    evidence = {
        game.game_id: Evidence(
            game, input_pin(game, *controls_for(game)), game.scheduled_tip + timedelta(minutes=7)
        )
        for game in plan.games
    }
    verified = read_delivery(public, plan, denominator, deliveries, evidence)
    # Fault pass: missing + duplicate + truncated + invalid correction, recorded.
    first = plan.games[0]
    changed = replace(
        first,
        scheduled_tip=first.scheduled_tip + timedelta(hours=1),
        schedule_sha256=digest(b"correction"),
        schedule_available_at=start + timedelta(seconds=1),
    )
    faults = dict(deliveries)
    keys = list(faults)
    if len(keys) >= 4:
        del faults[keys[1]]
        faults[keys[2]] = faults[keys[2]] * 2
        faults[keys[3]] = [faults[keys[3]][0][:-1]]
    fault_rows = read_delivery(
        public,
        plan,
        denominator,
        faults,
        {**evidence, first.game_id: replace(evidence[first.game_id], latest=changed)},
    )
    # Partial-input rejection is a recorded failure, not an exception out of here.
    partial_rejected = False
    try:
        input_pin(first, *controls_for(first, partial=True))
    except ValueError:
        partial_rejected = True

    # Scoring after all seals: decode admitted receipts, score minutes twice.
    def _score_once() -> dict[str, Any]:
        per_arm: dict[str, list[float]] = {}
        for game in plan.games:
            _seen, body = open_receipt(public, game.game_id, deliveries[game.game_id][0])
            # Synthetic actuals stand in for post-close outcomes (fixture minutes).
            actual = {
                team: {str(p): float(v) for p, v in rows.items()}
                for team, rows in body["arms"]["fixture"]["minutes"].items()
            }
            for arm, row in body["arms"].items():
                predicted = {
                    team: {str(p): float(v) for p, v in minutes.items()}
                    for team, minutes in row["minutes"].items()
                }
                per_arm.setdefault(arm, []).append(_minutes_mae(predicted, actual))
        return {
            arm: float(sum(values) / len(values)) if values else None
            for arm, values in sorted(per_arm.items())
        }

    scores_first = _score_once()
    # External-field probe (machinery check only, by construction): the probe
    # fields are never passed to _score_once — they exist only in this throwaway
    # mapping, where allowlist projection drops them. "Unchanged" therefore
    # asserts projection + determinism of the scoring function, not a causal
    # containment proof against a live input path (the manifest allowlist and
    # the scorer's receipt-key rejection are the structural checks).
    probe_fields = {"closing_spread": 3.5, "external_live_rating": 99.0}
    projected = project_allowlisted_features({**probe_fields, **{f: 1 for f in ALLOWED_FEATURES}})
    external_probe_unchanged = projected == ALLOWED_FEATURES and _score_once() == scores_first
    attempts = [
        {
            "game_id": gid,
            "status": "success" if disp.reason == "admitted" else "failure",
            "reason_code": disp.reason,
        }
        for gid, disp in sorted(verified.items())
    ]
    summary = summarize_rehearsal(attempts)
    payload_digest = records_digest({gid: digest(payloads[gid]) for gid in sorted(payloads)})
    try:
        peak = sum(
            resource.getrusage(kind).ru_maxrss
            for kind in (resource.RUSAGE_SELF, resource.RUSAGE_CHILDREN)
        )
        peak_mib = peak / (1024**2 if sys.platform == "darwin" else 1024)
    except (ValueError, OSError):
        peak_mib = None
    return {
        "label": "blind_delivery_rehearsal_simulated_clocks_retrospective_fixture",
        "mode": "offline_fixture_540_machinery",
        "proven_scope": "delivery receipts + independent admission + post-seal scoring reproduction only",
        "not_prospective_readiness": True,
        "n_games": len(plan.games),
        "admitted_counts": delivery_counts(verified),
        "fault_counts": delivery_counts(fault_rows),
        "attempt_summary": summary,
        "partial_input_rejected": partial_rejected,
        # Deterministic re-run of the same pure scoring function over the same
        # sealed receipts (a reproducibility check, not independent rescoring).
        "scoring_reproduced": bool(_score_once() == scores_first),
        # Synthetic actuals ARE the fixture arm's own sealed minutes, so the
        # fixture MAE is 0.0 by construction; the other arms' MAEs are distances
        # from that planted reference, not forecast skill.
        "minutes_mae_vs_synthetic_actuals": scores_first,
        "external_field_probe_unchanged": bool(external_probe_unchanged),
        "sealed_payloads_digest": payload_digest,
        "bundle_encoding_probe": digest(encode([VERSION, payload_digest])),
        "seconds_to_last_ack": float((datetime.now(UTC) - start).total_seconds()),
        "runtime_seconds": float(time.perf_counter() - started),
        "process_peak_mib_at_attempt": peak_mib,
    }


def _timing_free(payload: Any) -> Any:
    """Drop wall-time/RSS fields so the sealed rehearsal block is reproducible."""
    if isinstance(payload, Mapping):
        return {
            str(k): _timing_free(v)
            for k, v in payload.items()
            if "wall_seconds" not in str(k)
            and "peak_rss" not in str(k)
            and "peak_mib" not in str(k)
            and "runtime_seconds" not in str(k)
            and "seconds_to_last" not in str(k)
        }
    if isinstance(payload, (list, tuple)):
        return [_timing_free(item) for item in payload]
    return payload


def _candidate_evidence_from_file(path: Path) -> dict[str, Any]:
    """Extract the #571 headline selection block from its evidence JSON (fail closed)."""
    data = dict(json.loads(path.read_text(encoding="utf-8")))
    core = data.get("core", {})
    selection = core.get("selection", {})
    gates = core.get("gate_table", {})
    if not selection or not gates:
        raise ValueError("candidate evidence file lacks the core selection/gate blocks")
    evaluated: dict[str, Any] = {}
    for arm in ("direct_game_trained", "simulated"):
        gate = gates.get(arm, {})
        contrast = core.get("contrasts_vs_ten_arm_week_primary", {}).get(
            f"{arm}_minus_ten_arm_reference", {}
        )
        evaluated[arm] = {
            "margin_rmse": gate.get("candidate_rmse"),
            "delta_rmse_vs_ten_arm": contrast.get("delta_rmse"),
            "delta_rmse_week_ci95": contrast.get("delta_rmse_ci95"),
            "relative_improvement": gate.get("relative_improvement"),
            "passes_all_computable_gates": bool(gate.get("passes_all_computable_gates", False)),
        }
    return {
        "source": f"#571 evidence JSON ({path.name})",
        "evidence_sha256": _sha256_file(path),
        "selected_candidate": selection.get("selected_candidate"),
        "retained_reference": selection.get("retained_reference"),
        "reproduction_status": selection.get("reproduction_status"),
        "ten_arm_rmse": gates.get("ten_arm_reference", {}).get("candidate_rmse"),
        "evaluated": evaluated,
        "n_games": core.get("n_games"),
        "n_nonempty_weeks": core.get("n_nonempty_weeks"),
    }


def build_real_preregistration(
    data_root: Path,
    *,
    per_season_days: int = 2,
    rehearsal_games: int = 6,
    run_rehearsal: bool = True,
    candidate_evidence_path: Path | None = None,
) -> dict[str, Any]:
    """Real-data builder: #541 comparator pins/statuses + #540 blind rehearsal."""
    from bil.evaluation.m12_qualify import (
        _real_rehearsals,
        build_arm_inventory,
        build_comparator_manifest,
        frozen_heads_intercepts,
        frozen_weights,
        probe_coverage,
        seal_comparator_manifest,
        timing_free_projection,
        verified_frozen_inputs,
    )

    freeze, report, freeze_sha, report_sha = verified_frozen_inputs()
    inventory = build_arm_inventory(freeze, report)
    heads, intercepts = frozen_heads_intercepts(report)
    game_weights, poss_weights, members = frozen_weights(report)
    coverage = probe_coverage(data_root, freeze)
    rehearsals = _real_rehearsals(
        data_root,
        freeze,
        heads,
        game_weights,
        members,
        per_season_days=int(per_season_days),
    )
    comparator = seal_comparator_manifest(
        build_comparator_manifest(
            inventory=inventory,
            coverage=coverage,
            rehearsals=rehearsals,
            heads_projected=heads,
            intercepts=intercepts,
            game_weights=game_weights,
            possession_weights=poss_weights,
            members=members,
            freeze=freeze,
            freeze_sha256=freeze_sha,
            report_sha256=report_sha,
        )
    )
    if run_rehearsal:
        with tempfile.TemporaryDirectory(prefix="bil572-rehearsal-") as tmp:
            blind = run_blind_rehearsal(Path(tmp) / "witness", n_games=int(rehearsal_games))
    else:
        blind = {"status": "skipped_by_flag", "label": "blind_delivery_rehearsal_not_run"}
    # Timing-free projection of the (large) #541 rehearsal evidence: pin its digest
    # plus per-arm summary counts only, keeping the sealed manifest loadable.
    rehearsal_summary: dict[str, Any] = {"delivery": _timing_free(blind)}
    for run in rehearsals:
        rehearsal_summary.setdefault("comparator_rehearsals", []).append(
            {
                "label": run.get("label"),
                "per_arm_summary": timing_free_projection(run.get("per_arm_summary", {})),
            }
        )
    rehearsal_summary["comparator_rehearsal_digest"] = comparator["rehearsal_digest"]
    candidate_evidence: Mapping[str, Any] | None = None
    if candidate_evidence_path is not None:
        candidate_evidence = _candidate_evidence_from_file(candidate_evidence_path)
    selected = None
    if candidate_evidence is not None:
        selected_value = candidate_evidence.get("selected_candidate")
        selected = str(selected_value) if selected_value not in (None, SELECTED_NONE) else None
    return build_preregistration_manifest(
        candidate_id=selected,
        candidate_qualifies=selected is not None,
        candidate_evidence=candidate_evidence,
        comparator_manifest_sha256=str(comparator["manifest_sha256"]),
        comparator_pins_sha256=str(comparator["pins_sha256"]),
        comparator_weights_sha256=str(comparator["weights"]["sha256"]),
        freeze_sha256=freeze_sha,
        report_sha256=report_sha,
        pace=float(comparator["pace"]),
        ten_arm_statuses={str(k): dict(v) for k, v in comparator["readiness"].items()},
        rehearsal=rehearsal_summary,
        pin_source="real_541_build_comparator_manifest_plus_verified_frozen_inputs",
    )


def _validate_output(output: Path) -> Path:
    resolved = output.resolve()
    if resolved.exists():
        raise FileExistsError(f"refusing to overwrite preregistration manifest {resolved}")
    temp_roots = {
        Path(tempfile.gettempdir()).resolve(),
        Path("/tmp").resolve(),
        Path("/private/tmp").resolve(),
    }
    if not any(resolved.is_relative_to(root) for root in temp_roots):
        raise ValueError("output must be under a temp directory (/tmp)")
    for parent in Path(__file__).resolve().parents:
        if (parent / "pyproject.toml").is_file():
            if resolved.is_relative_to(parent):
                raise ValueError("output must be outside the repository (use /tmp)")
            break
    return resolved


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data"), help="data root (read-only)")
    parser.add_argument(
        "--output", type=Path, required=True, help="manifest JSON under /tmp, must not exist"
    )
    parser.add_argument(
        "--per-season-days", type=int, default=2, help="bounded #541 rehearsal days per season"
    )
    parser.add_argument("--rehearsal-games", type=int, default=6, help="bounded #540 fixture games")
    parser.add_argument(
        "--candidate-evidence", type=Path, default=None, help="#571 evidence JSON (optional)"
    )
    parser.add_argument("--skip-blind-rehearsal", action="store_true")
    args = parser.parse_args(argv)
    output = _validate_output(Path(args.output))
    started = time.perf_counter()
    manifest = build_real_preregistration(
        Path(args.data).resolve(),
        per_season_days=int(args.per_season_days),
        rehearsal_games=int(args.rehearsal_games),
        run_rehearsal=not bool(args.skip_blind_rehearsal),
        candidate_evidence_path=Path(args.candidate_evidence).resolve()
        if args.candidate_evidence
        else None,
    )
    sealed = write_manifest(manifest, output)
    verified = read_manifest(sealed)
    sample = verified["sample_size"]
    print(
        json.dumps(
            {
                "output": str(sealed),
                "manifest_sha256": verified["manifest_sha256"],
                "decision": verified["readiness"]["decision"],
                "missing_prerequisites": verified["readiness"]["missing_prerequisites"],
                "required_games_at_contract_floor": sample["required_games_at_contract_floor"],
                "required_games_at_1pct_relative": sample["required_games_at_1pct_relative"],
                "remaining_games_upper_bound": sample["remaining_games_upper_bound"],
                "runtime_seconds": round(time.perf_counter() - started, 3),
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
