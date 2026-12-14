"""Prospective readiness and power decision for a new two-control trial (#649).

Readiness DECISION only: this module enrolls nothing, registers nothing,
captures nothing and deploys nothing. It recomputes, from SHA-pinned
predecessor artifacts, whether the selected challenger and both ten-arm
controls could make verifiable prospective forecasts with enough data for
the joint promotion claim. On the bound evidence the answer is NO-GO, on
several independently sufficient grounds:

* no eligible challenger — the #648 selection is ``None`` (no earned
  block, no combination fabricated), so the "exact independently
  reproduced finalist" acceptance item fails by construction;
* live controls not qualified — the #638 inventory qualifies 0/10 arms
  (``ei_daily`` ``blocked_identity`` on hash-domain grounds, the other
  nine ``blocked_missing_producer``), and the matched-minutes ten-arm
  control is withheld (no eligible full-season vintage, no challenger
  minutes vector);
* stochastic power infeasible within the remaining schedule at every
  plausible effect — recomputed here from the imported #572 paired-error
  anchors and the actual paired errors behind the #637 empirical
  joint-passage scans, under the fixed promotion thresholds;
* no currently dated schedule denominator — the last dated source in the
  sealed evidence is the #541 preliminary crosswalk through 2026-11-30,
  so the old 927-game bound is stale provenance, never a current
  availability claim;
* witnessed-tip prerequisites unmet — only archived/synthetic offline
  rehearsal exists (#638), labelled rehearsal, with live producers,
  independent denominator timestamps and witnessed actual tips absent.

Machinery is reused by import, never forked: sample-size anchors and
threshold constants from ``m12_preregistration`` (#572), the two-control
analytic illustration and week-resample joint-passage simulator from
``m12_panels`` (#637), rights/parity/verdict recomputation from
``m12_live_qualification`` (#638), the #648 freeze-manifest verifier and
promotion rule from ``m12_challenger_selection``, and the
decision builder/verifier pattern (canonical ``records_digest`` sealing,
fail-closed bound-input checks, synthetic fixtures capped at no-go) from
``m12_decision`` (#574). Predecessor modules and frozen artifacts are
read/imported only (ADR-0051); nothing here edits them.

Importing this module reads no files and makes no network or subprocess
calls: file loading happens only inside the CLI ``main``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime
from pathlib import Path
from statistics import NormalDist
from typing import Any

import numpy as np

from bil.evaluation.m12_challenger_selection import (
    MATCHED_MINUTES_WITHHELD_REASON,
    PROMOTION_RULE,
    verify_freeze_manifest,
)
from bil.evaluation.m12_live_qualification import (
    FAILURE_CASES,
    overall_verdict,
    parity_gaps,
    rights_posture,
)
from bil.evaluation.m12_panels import (
    BOOTSTRAP_SEED,
    PowerSeries,
    analytic_illustration,
    required_weeks_scan,
)
from bil.evaluation.m12_preregistration import (
    CONTRACT_FLOOR_POINTS,
    FREEZE_DEADLINE_MINUTES_BEFORE_TIP,
    FULL_REGULAR_SEASON_GAMES,
    GAMES_PLAYED_THROUGH_2026_11_30,
    MAX_ABS_HOME_WIN_BIAS,
    MAX_ABS_MEAN_MARGIN_ERROR,
    MAX_WIN_LOGLOSS_DEGRADATION,
    MIN_PAIRED_COVERAGE,
    ORIGIN_MINUTES_BEFORE_TIP,
    POWER,
    REGULAR_SEASON_WEEKS_ASSUMPTION,
    SAFETY_SLICE_MAX_RELATIVE_INCREASE,
    required_games,
    sample_size_plan,
)
from bil.evaluation.m12_reference import records_digest
from bil.models.m12_frozen_candidate import MIN_NONEMPTY_WEEKS, MIN_REL_IMPROVEMENT

VERSION = "m12-prospective-readiness-issue-649-v1"
ISSUE = 649
EVIDENCE_LABEL = "prospective_readiness_decision_only_no_enrollment_no_registration"
AS_OF_DATE = "2026-12-14"
DECISION_GO = "prospective_go"
DECISION_NOGO = "prospective_no_go"

# --- bound real-artifact pins (non-synthetic records must match exactly) ----------
# #648 selection: manifest content/file hashes, sealed evidence file hash and
# the committed challenger-selection module hash (docs/research/
# m12-challenger-selection-issue-648.md).
EXPECTED_648_MANIFEST_CONTENT_SHA256 = (
    "3cadb869e0b44ac994cf329157e9b3f9178f6be409dbc040f29dd91bfa9864c7"
)
EXPECTED_648_MANIFEST_FILE_SHA256 = (
    "ce759378c2e9d48b4bce9061a4bf5a35ddf9a6871eb612a5b137adc776a425ff"
)
EXPECTED_648_EVIDENCE_FILE_SHA256 = (
    "c75a4698b9c34337d49034f2c0b80c0b47cac38766cba5e07f4bd76bb42f737d"
)
EXPECTED_648_MODULE_SHA256 = "f7311966c131398e361684c243ff020a4abf589f7a247a287907b092f5d49950"
# #638 live-qualification evidence: canonical (records_digest) seal pin from
# the issue doc; the file hash varies with timing fields, the canonical
# digest does not (verified through m12_live_qualification.read_evidence).
EXPECTED_638_EVIDENCE_SHA256 = "37dfcca18e1010ac4a8a350e2f9797cfca59e77910010d918ad26ef72d0536ae"
# #572 rebuilt manifest (current-code canonical input, #573/#574) and the
# certified record it supersedes (known six-field drift, minutes pin only
# breaks verification).
EXPECTED_572_REBUILT_MANIFEST_SHA256 = (
    "4f701783fab51ad10a9606103270465682f21266d0e60221c7da6d6f44ae42c1"
)
EXPECTED_572_CERTIFIED_MANIFEST_SHA256 = (
    "7a50c1d366019bf811c9e7f193308655466cc8cc4fdd13620869af80e6d2c517"
)
# #573 skipped-trial record and #574 published decision.
EXPECTED_573_RECORD_SHA256 = "254543a762cd932d2056936f275b1786eec71e28e1110e0df9fd44e1aadfc2ce"
EXPECTED_574_DECISION_SHA256 = "8813d7e5a0a8342e94e96d47df9e18d69378a8c14c1cca020ead458a687e84a0"
# #637 panel evidence file (dev empirical power scan source), file hash.
EXPECTED_637_EVIDENCE_FILE_SHA256 = (
    "de9d00e56cc2e6b476878fa4dc05ee9d0d1c9b9da561f89acdf41e22d020733d"
)

# Plausible planning effects (points of margin-RMSE reduction vs the stronger
# control). 0.35 is the roadmap's one-season planning-target neighbourhood
# (0.35-0.37 including the standing 0.159 direct deficit); larger effects have
# no supporting evidence on this record and are not used to claim feasibility.
PLANNING_EFFECTS_POINTS: tuple[float, ...] = (0.20, 0.30, 0.35)
MAX_PLAUSIBLE_EFFECT_POINTS = 0.35
PLANNING_RECEIPT_LOSS_RATES: tuple[float, ...] = (0.0, 0.02, 0.05, 0.10)
GROUND_CODES: frozenset[str] = frozenset(
    {
        "no_eligible_challenger",
        "live_controls_not_qualified",
        "matched_minutes_control_missing",
        "power_infeasible_within_remaining_schedule",
        "schedule_denominator_not_currently_pinned",
        "witnessed_tip_prerequisites_unmet_rehearsal_only",
    }
)
_SCHEDULE_SOURCE_DATE = date(2026, 11, 30)
_SHA256_CHARS = frozenset("0123456789abcdef")


class ReadinessInconsistentError(ValueError):
    """Bound inputs disagree: no readiness record is emitted."""


def _is_sha256(value: Any) -> bool:
    text = str(value or "")
    return len(text) == 64 and all(char in _SHA256_CHARS for char in text)


def _nested(payload: Mapping[str, Any], *keys: str) -> Any:
    current: Any = payload
    for key in keys:
        if not isinstance(current, Mapping):
            return None
        current = current.get(key)
    return current


def _require_eq(label: str, actual: Any, expected: Any) -> None:
    if actual != expected:
        raise ReadinessInconsistentError(f"{label} differs: {actual!r} != {expected!r}")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _float(value: Any, label: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ReadinessInconsistentError(f"{label} is not numeric: {value!r}") from exc
    if not math.isfinite(number):
        raise ReadinessInconsistentError(f"{label} is not finite: {value!r}")
    return number


# --- remaining schedule (current-date derivation; 927 is stale provenance) --------


def remaining_schedule(
    *,
    decision_day: date,
    source_day: date = _SCHEDULE_SOURCE_DATE,
    games_played_through_source: int = GAMES_PLAYED_THROUGH_2026_11_30,
    full_season_games: int = FULL_REGULAR_SEASON_GAMES,
    season_weeks_assumption: int = REGULAR_SEASON_WEEKS_ASSUMPTION,
) -> dict[str, Any]:
    """Remaining-schedule estimate on a stated current-date basis.

    The only dated schedule source in the sealed evidence is the #541
    preliminary crosswalk (303 games through 2026-11-30, carried by #572).
    ``full - played`` at that source date (927) is retained ONLY as the
    labelled stale hard upper bound at the source date — issue #649 forbids
    using it as the current bound. The current estimate additionally
    removes the pro-rata games expected between the source date and the
    decision date at the #572 full-season density assumption
    (1230 games / 26 Monday weeks, a labelled assumption, not a dated
    denominator). It is an estimate with density uncertainty, and the
    absence of any dated denominator after the source date is itself
    recorded (``current_denominator_pinned`` is False by construction).
    """
    if decision_day < source_day:
        raise ReadinessInconsistentError(
            f"decision date {decision_day} precedes schedule source date {source_day}"
        )
    if season_weeks_assumption <= 0 or full_season_games <= 0:
        raise ReadinessInconsistentError("schedule assumptions must be positive")
    stale_upper = int(full_season_games) - int(games_played_through_source)
    if stale_upper < 0:
        raise ReadinessInconsistentError("games played through source exceed a full season")
    games_per_week = float(full_season_games) / float(season_weeks_assumption)
    elapsed_days = (decision_day - source_day).days
    elapsed_weeks = elapsed_days / 7.0
    expected_elapsed_games = elapsed_weeks * games_per_week
    remaining_games_estimate = stale_upper - expected_elapsed_games
    if remaining_games_estimate < 0:
        raise ReadinessInconsistentError("remaining-schedule estimate is negative")
    remaining_weeks_estimate = remaining_games_estimate / games_per_week
    return {
        "decision_date_basis": decision_day.isoformat(),
        "schedule_denominator_source": (
            "#541 preliminary 2026-27 box crosswalk via #572 "
            f"(GAMES_PLAYED_THROUGH_2026_11_30={int(games_played_through_source)} "
            f"through {source_day.isoformat()}); no dated denominator after "
            "the source date exists in the sealed evidence"
        ),
        "schedule_source_date": source_day.isoformat(),
        "games_played_through_source": int(games_played_through_source),
        "full_regular_season_games": int(full_season_games),
        "season_weeks_assumption": int(season_weeks_assumption),
        "games_per_week_assumption": games_per_week,
        "elapsed_days_since_source": int(elapsed_days),
        "elapsed_weeks_since_source": elapsed_weeks,
        "expected_games_elapsed_since_source": expected_elapsed_games,
        "stale_hard_upper_bound_games_at_source_date": int(stale_upper),
        "stale_bound_note": (
            "927 = 1230 - 303 at the 2026-11-30 source date, retained for "
            "provenance only; per issue #649 it is NOT the current bound "
            "and is never used as current availability in this record"
        ),
        "remaining_games_estimate_current": remaining_games_estimate,
        "remaining_games_estimate_current_floor": int(math.floor(remaining_games_estimate)),
        "remaining_weeks_estimate_current": remaining_weeks_estimate,
        "remaining_weeks_estimate_current_floor": int(math.floor(remaining_weeks_estimate)),
        "density_uncertainty_note": (
            "games/week uses the #572 26-week assumption; at 40-55 games/week "
            "the week estimate ranges roughly 15-21 weeks, so the week-gate "
            "reading is estimate-sensitive — but no dated denominator pins "
            "either figure, and the game-count bound binds at plausible "
            "effects regardless (see analytic_power)"
        ),
        "min_nonempty_weeks_gate": MIN_NONEMPTY_WEEKS,
        "weeks_gate_met_on_estimate": bool(remaining_weeks_estimate >= MIN_NONEMPTY_WEEKS),
        "current_denominator_pinned": False,
        "independent_denominator_timestamp_before_first_origin": False,
    }


# --- analytic power from the imported #572 anchors --------------------------------


def analytic_power(
    *,
    remaining_games: int,
    effects_points: Sequence[float],
) -> dict[str, Any]:
    """One-control analytic power per effect (adopted #572 anchor) + joint bounds.

    Required games use the imported #572 ``required_games`` (95% interval
    upper bound below zero at 80% power, normal delta-method). The joint
    statement uses the roadmap union bound: 90% per control suffices for
    >=80% joint passage of the two margin tests. Equal-scale controls are
    an optimistic planning approximation — the matched-minutes control has
    no actual paired-error vintage (withheld), so its SD/RMSE here borrow
    the adopted ten-arm scale and are labelled as such.
    """
    if int(remaining_games) < 1:
        raise ReadinessInconsistentError("remaining_games must be positive")
    plan = sample_size_plan()
    sd = float(plan["adopted_sd_paired_sqerr_diff"])
    rmse = float(plan["adopted_control_rmse"])
    illustration = analytic_illustration(sd, rmse, sd, rmse, int(remaining_games))
    side = illustration["control_a"]
    se = float(side["se_delta_rmse"])
    gate_g = float(side["gate_g"])
    games_per_week = float(plan["games_per_week_full_season_assumption"])
    normal = NormalDist()
    rows: list[dict[str, Any]] = []
    for effect in effects_points:
        p_one = float(normal.cdf((float(effect) - gate_g) / se)) if se > 0 else 0.0
        req_games = int(required_games(sd, rmse, float(effect)))
        rows.append(
            {
                "effect_points_vs_control": float(effect),
                "effect_label": (
                    "contract_floor"
                    if float(effect) == CONTRACT_FLOOR_POINTS
                    else "one_percent_relative"
                    if abs(float(effect) - MIN_REL_IMPROVEMENT * rmse) < 1e-12
                    else "planning_larger_effect"
                ),
                "required_games_one_control_ci80": req_games,
                "required_weeks_at_full_season_density": int(math.ceil(req_games / games_per_week)),
                "required_games_fits_remaining_estimate": bool(req_games <= int(remaining_games)),
                "analytic_at_remaining_n": {
                    "se_delta_rmse": se,
                    "gate_g_max_floor_1pct_1p96se": gate_g,
                    "req_effect_80pct_one_control": float(side["req_effect_80pct_one_control"]),
                    "req_effect_90pct_one_control": float(side["req_effect_90pct_one_control"]),
                    "p_one_control_at_effect": p_one,
                    "joint_union_lower_bound": max(0.0, 2.0 * p_one - 1.0),
                    "joint_independence_approx": p_one * p_one,
                    "one_control_90pct_ok": bool(p_one >= 0.90),
                },
            }
        )
    return {
        "method": (
            "imported #572 sample_size_plan adopted anchor (largest-SD "
            "direct-vs-ten-arm paired squared-error SD from published paired "
            "intervals) + imported #637 analytic_illustration at the current "
            "remaining-games estimate; equal-scale second control labelled "
            "optimistic because the matched-minutes vintage is withheld"
        ),
        "adopted_anchor_source": str(plan["adopted_anchor_source"]),
        "adopted_sd_paired_sqerr_diff": sd,
        "adopted_control_rmse": rmse,
        "anchors": [dict(a) for a in plan["anchors"]],
        "required_games_at_contract_floor": int(plan["required_games_at_contract_floor"]),
        "required_games_at_1pct_relative": int(plan["required_games_at_1pct_relative"]),
        "required_weeks_at_contract_floor": int(plan["required_weeks_at_contract_floor"]),
        "required_weeks_at_1pct_relative": int(plan["required_weeks_at_1pct_relative"]),
        "power": float(plan["power"]),
        "alpha": float(plan["alpha"]),
        "remaining_games_used": int(remaining_games),
        "rows": rows,
    }


# --- receipt-loss sensitivity -------------------------------------------------------


def receipt_loss_table(
    *,
    required_paired_games: int,
    remaining_scheduled_games: int,
    observed_rates: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Scheduled games needed after receipt losses; coverage gate is binding.

    A lost receipt removes the whole game bundle (all arms) from paired
    scoring (#638/#540 semantics: a failure counts against coverage, never
    shrinks the denominator). Paired coverage therefore equals
    ``1 - loss_rate`` and any sustained loss above 5% fails the >=95%
    paired-coverage gate regardless of sample size. The #638 single-case
    battery loses exactly 1 of 15 games in every failure variant
    (93.3% coverage), i.e. one such failure per slate sustained at that
    rate is already infeasible. No prospective empirical loss rate exists:
    #573 collected zero forecasts.
    """
    rows: list[dict[str, Any]] = []
    seen: set[float] = set()
    entries: list[dict[str, Any]] = [
        {
            "loss_rate": float(r["loss_rate"]),
            "provenance": str(r.get("provenance", "planning_scenario")),
        }
        for r in observed_rates
    ]
    entries += [
        {"loss_rate": rate, "provenance": "planning_scenario"}
        for rate in PLANNING_RECEIPT_LOSS_RATES
    ]
    for entry in entries:
        rate = float(entry["loss_rate"])
        if rate in seen or not 0.0 <= rate < 1.0:
            continue
        seen.add(rate)
        coverage = 1.0 - rate
        required_scheduled = (
            int(math.ceil(int(required_paired_games) / coverage)) if coverage > 0 else None
        )
        rows.append(
            {
                "loss_rate": rate,
                "provenance": entry["provenance"],
                "implied_paired_coverage": coverage,
                "coverage_gate_95pct_met": bool(coverage >= MIN_PAIRED_COVERAGE),
                "required_paired_games": int(required_paired_games),
                "required_scheduled_games": required_scheduled,
                "fits_remaining_schedule_estimate": bool(
                    required_scheduled is not None
                    and required_scheduled <= int(remaining_scheduled_games)
                ),
            }
        )
    rows.sort(key=lambda r: float(r["loss_rate"]))
    return {
        "rows": rows,
        "prospective_empirical_loss_rate": None,
        "prospective_empirical_note": (
            "#573 skipped trial collected zero forecasts/receipts, so no "
            "prospective receipt-loss rate exists; rates here are the #638 "
            "rehearsal single-case observation plus labelled scenarios"
        ),
        "min_paired_coverage_gate": MIN_PAIRED_COVERAGE,
    }


# --- empirical joint passage (actual paired errors, week resampling) -----------------


def empirical_feasibility(
    scans: Sequence[Mapping[str, Any]],
    *,
    remaining_games: int,
    remaining_weeks_estimate: float,
) -> dict[str, Any]:
    """Recompute first-80%-joint weeks/games per effect from scan cells.

    Stored ``first80`` summaries are never trusted: the first grid week at
    which the recomputed joint-passage rate reaches 0.80 is derived from
    the cells. Feasibility requires that week count and its game count to
    fit the current remaining-schedule estimate in EVERY supplied series
    (binding series governs). Weeks below the 20-week gate can never be
    feasible, matching the imported simulator's structure gate.
    """
    series_rows: list[dict[str, Any]] = []
    for scan in scans:
        label = str(scan.get("series_label", ""))
        if not label:
            raise ReadinessInconsistentError("empirical scan lacks series_label")
        games_per_week = _float(scan.get("games_per_week"), f"{label} games_per_week")
        if games_per_week <= 0:
            raise ReadinessInconsistentError(f"{label} games_per_week must be positive")
        effect_rows: list[dict[str, Any]] = []
        raw_scan = scan.get("scan")
        if not isinstance(raw_scan, Sequence) or isinstance(raw_scan, (str, bytes)):
            raise ReadinessInconsistentError(f"{label} scan is not a sequence")
        for entry in raw_scan:
            if not isinstance(entry, Mapping):
                raise ReadinessInconsistentError(f"{label} scan entry is not a mapping")
            effect = _float(entry.get("effect_vs_base_points"), f"{label} effect")
            cells = entry.get("cells")
            if not isinstance(cells, Sequence) or isinstance(cells, (str, bytes)):
                raise ReadinessInconsistentError(f"{label} cells missing for effect {effect}")
            parsed_cells: list[dict[str, Any]] = []
            for cell in cells:
                if not isinstance(cell, Mapping):
                    raise ReadinessInconsistentError(f"{label} cell is not a mapping")
                parsed_cells.append(
                    {
                        "n_weeks": int(cell["n_weeks"]),
                        "joint_passage_rate": _float(
                            cell["joint_passage_rate"], f"{label} joint rate"
                        ),
                        "pass_vs_base_rate": _float(
                            cell.get("pass_vs_base_rate"), f"{label} base rate"
                        ),
                        "pass_vs_other_rate": _float(
                            cell.get("pass_vs_other_rate"), f"{label} other rate"
                        ),
                        "draws": int(cell.get("draws", 0)),
                    }
                )
            # Sort by weeks before scanning so first-80% is the SMALLEST grid
            # week reaching 80%, never input order; a sub-gate week (<20
            # nonempty weeks) can never establish feasibility.
            parsed_cells.sort(key=lambda c: int(c["n_weeks"]))
            first80: int | None = None
            for cell in parsed_cells:
                weeks = int(cell["n_weeks"])
                if weeks < MIN_NONEMPTY_WEEKS:
                    continue
                if float(cell["joint_passage_rate"]) >= 0.80:
                    first80 = weeks
                    break
            required_games_first80 = (
                int(round(first80 * games_per_week)) if first80 is not None else None
            )
            effect_rows.append(
                {
                    "effect_points_vs_base": effect,
                    "cells": parsed_cells,
                    "first_weeks_at_or_above_80pct_joint_recomputed": first80,
                    "games_at_first80_approx_recomputed": required_games_first80,
                    "feasible_within_remaining": bool(
                        first80 is not None
                        and first80 >= MIN_NONEMPTY_WEEKS
                        and first80 <= remaining_weeks_estimate
                        and required_games_first80 is not None
                        and required_games_first80 <= int(remaining_games)
                    ),
                }
            )
        series_rows.append(
            {
                "series_label": label,
                "source": str(scan.get("source", "")),
                "control_note": str(scan.get("control_note", "")),
                "games_per_week": games_per_week,
                "effects": effect_rows,
            }
        )
    return {
        "series": series_rows,
        "remaining_games_used": int(remaining_games),
        "remaining_weeks_estimate_used": float(remaining_weeks_estimate),
        "method_note": (
            "week-resample joint passage over actual paired errors (imported "
            "#637 simulate_joint_passage; 10,000-draw decisions use seed 535 "
            "week bootstrap at scoring time, planning scans here are bounded "
            "draws labelled per cell); binding = worst series per effect"
        ),
    }


def feasible_joint_case(
    analytic: Mapping[str, Any],
    empirical: Mapping[str, Any],
    *,
    remaining_games: int,
    remaining_weeks_estimate: float,
) -> bool:
    """True only if a plausible effect (<=0.35) passes analytically AND empirically."""
    del remaining_games, remaining_weeks_estimate  # feasibility already encoded per row
    analytic_ok: set[float] = set()
    rows = analytic.get("rows")
    if isinstance(rows, Sequence):
        for row in rows:
            if not isinstance(row, Mapping):
                continue
            effect = _float(row.get("effect_points_vs_control"), "analytic effect")
            cell = row.get("analytic_at_remaining_n")
            if effect <= MAX_PLAUSIBLE_EFFECT_POINTS and isinstance(cell, Mapping):
                if bool(cell.get("one_control_90pct_ok")):
                    analytic_ok.add(effect)
    if not analytic_ok:
        return False
    series = empirical.get("series")
    if not isinstance(series, Sequence) or not series:
        return False
    for effect in analytic_ok:
        all_series_ok = True
        for entry in series:
            if not isinstance(entry, Mapping):
                all_series_ok = False
                break
            effects = entry.get("effects")
            matched = [
                e
                for e in (effects if isinstance(effects, Sequence) else [])
                if isinstance(e, Mapping)
                and abs(_float(e.get("effect_points_vs_base"), "empirical effect") - effect) < 1e-9
            ]
            if not matched or not bool(matched[0].get("feasible_within_remaining")):
                all_series_ok = False
                break
        if all_series_ok:
            return True
    return False


# --- parity matrix from the pinned #638 inventory ------------------------------------


def _expected_arm_verdict(row: Mapping[str, Any]) -> str:
    """Primitive verdict recomputation (producer/identity) for one #638 row."""
    if not bool(row.get("live_producer_2026_27")):
        return "blocked_missing_producer"
    identity = row.get("config_identity")
    if not isinstance(identity, Mapping):
        raise ReadinessInconsistentError(f"{row.get('arm')} lacks config_identity")
    if identity.get("digest_equal_to_frozen_pin") is not True:
        return "blocked_identity"
    return "qualified"


def build_parity_matrix(
    live_inventory: Sequence[Mapping[str, Any]],
    readiness_verdicts: Mapping[str, Any],
    *,
    selected_candidate: str | None,
    matched_minutes_status: str,
) -> dict[str, Any]:
    """Per-arm parity rows recomputed from #638 primitives + control rows.

    Rights are recomputed through the imported #638 ``rights_posture`` and
    parity gaps through the imported #638 ``parity_gaps``; verdicts are
    recomputed from producer/identity primitives and cross-checked against
    the stored verdicts and the imported ``overall_verdict``. Any drift
    fails closed — rows are updated only by this recomputation.
    """
    if len(live_inventory) != 10:
        raise ReadinessInconsistentError("live inventory must contain exactly ten arms")
    arms: list[dict[str, Any]] = []
    for row in live_inventory:
        if not isinstance(row, Mapping):
            raise ReadinessInconsistentError("live inventory row is not a mapping")
        arm = str(row.get("arm", ""))
        if not arm:
            raise ReadinessInconsistentError("live inventory row lacks arm")
        rights = rights_posture(arm, str(row.get("source_kind", "")))
        stored_rights = row.get("source_rights")
        if not isinstance(stored_rights, Mapping):
            raise ReadinessInconsistentError(f"{arm} lacks source_rights")
        _require_eq(
            f"{arm} rights permitted_live_private",
            stored_rights.get("permitted_live_private"),
            rights["permitted_live_private"],
        )
        _require_eq(
            f"{arm} rights tier_if_live", stored_rights.get("tier_if_live"), rights["tier_if_live"]
        )
        availability = row.get("as_of_availability")
        if not isinstance(availability, Mapping):
            raise ReadinessInconsistentError(f"{arm} lacks as_of_availability")
        recomputed_gaps = parity_gaps(row, {"max_season": availability.get("coverage_end_season")})
        _require_eq(f"{arm} parity_gaps", list(row.get("parity_gaps") or []), recomputed_gaps)
        verdict_row = readiness_verdicts.get(arm)
        if not isinstance(verdict_row, Mapping):
            raise ReadinessInconsistentError(f"{arm} lacks a readiness verdict")
        expected = _expected_arm_verdict(row)
        _require_eq(f"{arm} verdict", str(verdict_row.get("verdict")), expected)
        blocker = row.get("producer_blocker")
        if not isinstance(blocker, Mapping):
            raise ReadinessInconsistentError(f"{arm} lacks producer_blocker")
        identity = row.get("config_identity")
        arms.append(
            {
                "arm": arm,
                "qualified": bool(verdict_row.get("qualified")),
                "verdict": expected,
                "diagnostic_status": verdict_row.get("diagnostic_status"),
                "reasons": [str(r) for r in (verdict_row.get("reasons") or [])],
                "owner_module": str(blocker.get("owner_module", "")),
                "producer_missing_piece": str(blocker.get("missing_piece", "")),
                "live_producer_2026_27": bool(row.get("live_producer_2026_27")),
                "rights": {
                    "permitted_live_private": rights["permitted_live_private"],
                    "tier_if_live": rights["tier_if_live"],
                    "admitted_as_gold_or_silver": rights["admitted_as_gold_or_silver"],
                    "adr0051_posture": rights["adr0051_posture"],
                },
                "as_of": {
                    "snapshot_clock": str(availability.get("snapshot_clock", "")),
                    "coverage_end_season": availability.get("coverage_end_season"),
                    "as_of_min": availability.get("as_of_min"),
                    "as_of_max": availability.get("as_of_max"),
                    "live_2026_coverage": bool(availability.get("live_2026_coverage")),
                },
                "config_identity": {
                    "frozen_config_hash": identity.get("frozen_config_hash")
                    if isinstance(identity, Mapping)
                    else None,
                    "live_config_digest": identity.get("live_config_digest")
                    if isinstance(identity, Mapping)
                    else None,
                    "digest_equal_to_frozen_pin": identity.get("digest_equal_to_frozen_pin")
                    if isinstance(identity, Mapping)
                    else None,
                    "identity_status": identity.get("identity_status")
                    if isinstance(identity, Mapping)
                    else None,
                },
                "expected_latency_memory": dict(row.get("expected_latency_memory") or {}),
                "parity_gaps": recomputed_gaps,
            }
        )
    recomputed_overall = overall_verdict(dict(readiness_verdicts))
    qualified = sorted(a["arm"] for a in arms if a["qualified"])
    blocked = {a["arm"]: a["verdict"] for a in arms if not a["qualified"]}
    _require_eq("qualified arms recomputed", qualified, list(recomputed_overall["qualified_arms"]))
    _require_eq(
        "blocked arms recomputed",
        blocked,
        dict(recomputed_overall["blocked_arms"]),
    )
    controls = [
        {
            "forecast": "challenger",
            "status": "eligible" if selected_candidate is not None else "no_candidate",
            "selected_candidate": selected_candidate,
            "independent_reproduction": False,
            "note": (
                "no challenger minutes/config/producer exists to seal at "
                "T-30; a finalist must never be manufactured"
                if selected_candidate is None
                else "selected candidate present (synthetic path only on tests)"
            ),
        },
        {
            "forecast": "full_ten_arm_reference",
            "status": "qualified" if len(qualified) == 10 else "not_qualified",
            "qualified_arms": qualified,
            "n_qualified": len(qualified),
            "blocked_arms": blocked,
            "note": "all ten members must be live-qualified for the full reference claim",
        },
        {
            "forecast": "matched_minutes_ten_arm",
            "status": matched_minutes_status,
            "reason": MATCHED_MINUTES_WITHHELD_REASON,
            "inherits_blockers": (
                "same 0/10 live producers as the full reference, plus no "
                "challenger minutes vector to match"
            ),
        },
    ]
    return {
        "arms": arms,
        "controls": controls,
        "summary": {
            "n_arms": len(arms),
            "n_qualified": len(qualified),
            "qualified_arms": qualified,
            "ei_daily_verdict": next((a["verdict"] for a in arms if a["arm"] == "ei_daily"), None),
            "n_blocked_missing_producer": sum(
                1 for a in arms if a["verdict"] == "blocked_missing_producer"
            ),
            "n_blocked_identity": sum(1 for a in arms if a["verdict"] == "blocked_identity"),
            "full_reference_qualified": len(qualified) == 10,
        },
        "source": (
            "pinned #638 live_inventory/readiness_verdicts; rights, parity "
            "gaps, verdict primitives and overall recomputed by import"
        ),
    }


def _failure_case_derivation(*, expected_games: int, variants: Mapping[str, Any]) -> dict[str, Any]:
    """Derive single-failure loss fields from a variants payload (never hardcode).

    Recovered variants (``*_recovered``) are excluded. The single-case loss
    rate is the worst per-variant loss; ``each_single_failure...`` holds only
    when at least one failure variant exists and every one loses exactly
    one game. A clean variant (admitted == expected) yields rate 0.0/False.
    """
    expected = int(expected_games)
    loss_rates: list[float] = []
    each_single = True
    seen_failure = False
    for name, counts in variants.items():
        if str(name).endswith("_recovered") or not isinstance(counts, Mapping):
            continue
        admitted = int(counts.get("admitted", expected))
        if admitted >= expected:
            continue
        seen_failure = True
        if admitted != expected - 1:
            each_single = False
        loss_rates.append((expected - admitted) / expected if expected > 0 else 0.0)
    return {
        "expected_games": expected,
        "each_single_failure_variant_loses_one_game": bool(seen_failure and each_single),
        "single_case_loss_rate": max(loss_rates) if loss_rates else 0.0,
    }


def _observed_receipt_rates(rehearsal: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Receipt-loss observed entry derived from the rehearsal block (shared)."""
    fc = rehearsal.get("failure_cases")
    rate = 0.0
    if isinstance(fc, Mapping) and fc.get("single_case_loss_rate") is not None:
        rate = float(fc["single_case_loss_rate"])
    return [
        {
            "loss_rate": rate,
            "provenance": "#638 delivery battery worst single-failure variant (derived from variants payload)",
        }
    ]


def offline_rehearsal_assessment(live_638: Mapping[str, Any]) -> dict[str, Any]:
    """Rehearsal-only clock/latency/denominator assessment from #638 evidence.

    The live prerequisites (independent denominator timestamp, witnessed
    actual tip with ``frozen < witnessed tip``, reliable final labels,
    live-producer latency) are unmet by construction on a rehearsal-only
    record: no live captures were taken for #649 and the #638 battery is
    archived/synthetic on a single host clock.
    """
    timing = live_638.get("timing_battery")
    if not isinstance(timing, Mapping):
        raise ReadinessInconsistentError("#638 payload lacks timing_battery")
    battery = timing.get("delivery_battery")
    if not isinstance(battery, Mapping):
        raise ReadinessInconsistentError("#638 timing_battery lacks delivery_battery")
    variants = battery.get("variants")
    if not isinstance(variants, Mapping):
        raise ReadinessInconsistentError("#638 delivery battery lacks variants")
    budgets = timing.get("budgets")
    cases_exercised = battery.get("cases_exercised")
    expected_games = int(battery.get("games") or 0)
    if expected_games <= 0:
        admitted_values = [
            int(c["admitted"])
            for c in variants.values()
            if isinstance(c, Mapping) and c.get("admitted") is not None
        ]
        expected_games = max(admitted_values) if admitted_values else 0
    failure_derivation = _failure_case_derivation(expected_games=expected_games, variants=variants)
    return {
        "evidence_label": str(live_638.get("label", "")),
        "mode": "offline_rehearsal_only",
        "live_captures_taken_for_649": False,
        "clock_rule": (
            f"origin T-{ORIGIN_MINUTES_BEFORE_TIP} <= generated <= frozen <= "
            f"tip-{FREEZE_DEADLINE_MINUTES_BEFORE_TIP} and frozen < witnessed actual tip"
        ),
        "budgets_rehearsal": dict(budgets) if isinstance(budgets, Mapping) else {},
        "budgets_note": (
            "archived/synthetic timings inside budget cannot establish live "
            "readiness; no live producer refit exists to time (#638)"
        ),
        "failure_cases": {
            "cases_required": list(FAILURE_CASES),
            "cases_exercised": dict(cases_exercised)
            if isinstance(cases_exercised, Mapping)
            else {},
            "variants_admitted_of_15": {
                str(k): dict(v) if isinstance(v, Mapping) else v for k, v in variants.items()
            },
            **failure_derivation,
        },
        "prerequisites_live": {
            "independent_denominator_timestamp": False,
            "prediction_timestamps_independent": False,
            "witnessed_actual_tip": False,
            "corrections_live": False,
            "unknown_player_identities_resolved": False,
            "reliable_final_labels_live": False,
            "live_producer_latency_measured": False,
        },
        "prerequisites_note": (
            "prerequisites are recorded unmet, not waived: #638 rehearsal "
            "used local clocks on archived exports; unknown VARCHAR->int "
            "identities persist for the nine unwired arms; no prospective "
            "receipts exist (#573 collected zero)"
        ),
    }


# --- promotion thresholds + conditional (NOT AUTHORIZED) template ---------------------


def promotion_thresholds(control_rmse: float) -> dict[str, Any]:
    return {
        "rule_verbatim": PROMOTION_RULE,
        "per_control_reduction_min_points": max(
            CONTRACT_FLOOR_POINTS, MIN_REL_IMPROVEMENT * float(control_rmse)
        ),
        "contract_floor_points": CONTRACT_FLOOR_POINTS,
        "min_relative_reduction_vs_each_control": MIN_REL_IMPROVEMENT,
        "control_rmse_reference": float(control_rmse),
        "upper_95pct_paired_week_bound_below_zero": True,
        "week_bootstrap": {
            "draws": 10000,
            "seed": BOOTSTRAP_SEED,
            "cluster": "monday_sunday_eastern",
        },
        "min_paired_coverage": MIN_PAIRED_COVERAGE,
        "min_nonempty_weeks": MIN_NONEMPTY_WEEKS,
        "max_safety_slice_relative_loss_increase": SAFETY_SLICE_MAX_RELATIVE_INCREASE,
        "max_win_logloss_degradation": MAX_WIN_LOGLOSS_DEGRADATION,
        "max_abs_mean_margin_error": MAX_ABS_MEAN_MARGIN_ERROR,
        "max_abs_home_win_bias": MAX_ABS_HOME_WIN_BIAS,
        "power_planning_standard": POWER,
        "joint_pass_standard": 0.80,
    }


def conditional_template() -> dict[str, Any]:
    """Would-be registration template, labelled NOT AUTHORIZED (no registration)."""
    return {
        "label": "CONDITIONAL_ANNEX_NOT_AUTHORIZED",
        "authorized": False,
        "registration_created": False,
        "note": (
            "Template only, specified for the record. It creates no "
            "registration, enrollment, schedule pin or authorization; a GO "
            "would still require a separately authorized registration after "
            "all inspected dates, with every pin below re-derived then"
        ),
        "primary_claim": "final margin RMSE reduction vs EACH of both ten-arm controls on paired prospective regular-season games",
        "controls": ["full_ten_arm_reference", "matched_minutes_ten_arm"],
        "schedule_denominator": "every scheduled regular-season game in the enrolled window from an independently timestamped schedule snapshot pinned before the first origin (to be pinned then; playoffs/play-in/exhibitions excluded from the primary denominator)",
        "eligibility": "scheduled regular-season games in window; unknown identities, post-origin orientation changes and missing arms counted in the denominator/funnel with reasons, never silently dropped",
        "cadence": {
            "daily_cutoff": "midnight America/New_York on game date D, strictly-before observations",
            "origin": f"T-{ORIGIN_MINUTES_BEFORE_TIP}",
            "freeze_by": f"T-{FREEZE_DEADLINE_MINUTES_BEFORE_TIP} and strictly before witnessed actual tip",
            "training": "weights/heads/calibration frozen for the window; only permitted daily snapshot refits under frozen config",
        },
        "stopping": {
            "fixed_window": "preregistered required weeks/games at enrollment",
            "early_stopping": False,
            "extension": False,
            "interim_outcome_access": False,
            "interim_monitoring": "receipt counts only",
        },
        "hashes_to_pin_at_registration": [
            "selected challenger identity + config + module SHA-256",
            "both control pins/weights/freeze",
            "schedule denominator snapshot hash",
            "scorer code SHA-256",
            "manifest content SHA-256 (records_digest)",
        ],
        "grader": "independent scorer (m12-cohort scorer pattern): sealed receipts + verified outcomes only, no forecast-generation calls",
        "harm_slices": "prespecified safety slices with <=2% relative loss increase vs each control; support prechecked before adoption as mandatory",
        "safeguards": {
            "max_win_logloss_degradation": MAX_WIN_LOGLOSS_DEGRADATION,
            "max_abs_mean_margin_error": MAX_ABS_MEAN_MARGIN_ERROR,
            "max_abs_home_win_bias": MAX_ABS_HOME_WIN_BIAS,
        },
        "separate_authorizations_required": [
            "#44 untouched",
            "#544 untouched/separate",
            "product referral #49",
        ],
    }


# --- bound-input checks --------------------------------------------------------------


def _check_selection_648(
    *,
    manifest_648: Mapping[str, Any],
    manifest_648_file_sha256: str,
    evidence_648: Mapping[str, Any],
    evidence_648_file_sha256: str,
    evidence_648_module_sha256: str,
    verify_now: datetime,
    synthetic: bool,
) -> dict[str, Any]:
    selected = _nested(evidence_648, "dev_selection", "selected_candidate")
    if selected is not None and not isinstance(selected, str):
        raise ReadinessInconsistentError("648 selected_candidate has unexpected type")
    # Imported #648 verifier: content hash + candidate identity + freeze order.
    content_sha = verify_freeze_manifest(manifest_648, expected_candidate=selected, now=verify_now)
    _require_eq("648 manifest candidate", manifest_648.get("candidate"), selected)
    matched_status = str(
        _nested(evidence_648, "exposed_stress", "controls", "matched_minutes_ten_arm", "status")
        or ""
    )
    if selected is None and matched_status != "withheld":
        raise ReadinessInconsistentError(
            "648 matched-minutes control must be withheld when candidate is None"
        )
    if "module_sha256" in evidence_648:
        _require_eq(
            "648 evidence module_sha256 vs supplied module sha256",
            str(evidence_648["module_sha256"]),
            evidence_648_module_sha256,
        )
    freeze = evidence_648.get("freeze")
    if isinstance(freeze, Mapping):
        _require_eq(
            "648 evidence freeze content sha", freeze.get("manifest_content_sha256"), content_sha
        )
        _require_eq("648 evidence freeze candidate", freeze.get("candidate_in_manifest"), selected)
    if not synthetic:
        _require_eq(
            "648 manifest content sha256", content_sha, EXPECTED_648_MANIFEST_CONTENT_SHA256
        )
        _require_eq(
            "648 manifest file sha256", manifest_648_file_sha256, EXPECTED_648_MANIFEST_FILE_SHA256
        )
        _require_eq(
            "648 evidence file sha256", evidence_648_file_sha256, EXPECTED_648_EVIDENCE_FILE_SHA256
        )
        _require_eq("648 module sha256", evidence_648_module_sha256, EXPECTED_648_MODULE_SHA256)
        if selected is not None:
            raise ReadinessInconsistentError(
                "pinned #648 selection is NONE; a candidate here is not the pinned finalist"
            )
    return {
        "selected_candidate": selected,
        "manifest_content_sha256": content_sha,
        "manifest_file_sha256": manifest_648_file_sha256,
        "evidence_file_sha256": evidence_648_file_sha256,
        "module_sha256": evidence_648_module_sha256,
        "earned_blocks": list(_nested(evidence_648, "dev_selection", "earned_blocks") or []),
        "matched_minutes_status": matched_status,
        "historical_veto_overall": str(_nested(evidence_648, "historical_veto", "overall") or ""),
    }


def _check_live_638(live_638: Mapping[str, Any], *, synthetic: bool) -> dict[str, Any]:
    stored = live_638.get("evidence_sha256")
    if not _is_sha256(stored):
        raise ReadinessInconsistentError("638 evidence lacks a canonical evidence_sha256")
    body = {str(k): v for k, v in live_638.items() if k != "evidence_sha256"}
    _require_eq("638 canonical evidence sha256", records_digest(body), str(stored))
    if not synthetic:
        _require_eq("638 evidence sha256 pin", str(stored), EXPECTED_638_EVIDENCE_SHA256)
    if int(live_638.get("issue", -1)) != 638:
        raise ReadinessInconsistentError("638 payload issue field is not 638")
    return {"evidence_sha256": str(stored)}


def _check_bound_summaries(
    *,
    bound_572: Mapping[str, Any],
    bound_573: Mapping[str, Any],
    bound_574: Mapping[str, Any],
    synthetic: bool,
) -> dict[str, Any]:
    # Internal relations recomputed here; canonical hashes/pins were verified
    # by the CLI through the imported #572/#573/#574 verifiers.
    _require_eq("572 decision", str(bound_572.get("decision")), "readiness_no_go")
    if bound_572.get("enroll") is not False:
        raise ReadinessInconsistentError("572 bound summary must record enroll=false")
    _require_eq(
        "573 manifest cross-bind",
        str(bound_573.get("manifest_sha256")),
        str(bound_572.get("manifest_sha256")),
    )
    _require_eq("573 forecasts collected", int(bound_573.get("forecasts_collected", -1)), 0)
    _require_eq("573 receipts written", int(bound_573.get("receipts_written", -1)), 0)
    dates_enrolled = bound_573.get("dates_enrolled")
    if dates_enrolled is None or list(dates_enrolled) != []:
        raise ReadinessInconsistentError("573 dates_enrolled must be empty")
    _require_eq("574 primary verdict", str(bound_574.get("primary_verdict")), "inconclusive_no_go")
    for label, value in (
        ("572 manifest sha256", bound_572.get("manifest_sha256")),
        ("573 record sha256", bound_573.get("record_sha256")),
        ("574 decision sha256", bound_574.get("decision_sha256")),
    ):
        if not _is_sha256(value):
            raise ReadinessInconsistentError(f"{label} is not a SHA-256")
    if not synthetic:
        _require_eq(
            "572 rebuilt manifest pin",
            str(bound_572["manifest_sha256"]),
            EXPECTED_572_REBUILT_MANIFEST_SHA256,
        )
        _require_eq("573 record pin", str(bound_573["record_sha256"]), EXPECTED_573_RECORD_SHA256)
        _require_eq(
            "574 decision pin", str(bound_574["decision_sha256"]), EXPECTED_574_DECISION_SHA256
        )
    return {
        "manifest_572_rebuilt": {
            "manifest_sha256": str(bound_572["manifest_sha256"]),
            "decision": "readiness_no_go",
            "enroll": False,
            "certified_manifest_sha256_reference": EXPECTED_572_CERTIFIED_MANIFEST_SHA256,
        },
        "skipped_record_573": {
            "record_sha256": str(bound_573["record_sha256"]),
            "manifest_sha256": str(bound_573["manifest_sha256"]),
            "forecasts_collected": 0,
            "receipts_written": 0,
            "dates_enrolled": [],
        },
        "decision_574": {
            "decision_sha256": str(bound_574["decision_sha256"]),
            "primary_verdict": "inconclusive_no_go",
        },
    }


# --- builder / verifier ----------------------------------------------------------------


def build_readiness_record(
    *,
    manifest_648: Mapping[str, Any],
    manifest_648_file_sha256: str,
    evidence_648: Mapping[str, Any],
    evidence_648_file_sha256: str,
    evidence_648_module_sha256: str,
    live_638: Mapping[str, Any],
    evidence_637_file_sha256: str,
    bound_572: Mapping[str, Any],
    bound_573: Mapping[str, Any],
    bound_574: Mapping[str, Any],
    empirical_scans: Sequence[Mapping[str, Any]],
    verify_now: datetime,
    as_of_date: str = AS_OF_DATE,
    schedule: Mapping[str, Any] | None = None,
    module_sha256: Mapping[str, str] | None = None,
    bounded_compute: Mapping[str, Any] | None = None,
    synthetic_fixture: bool = False,
) -> dict[str, Any]:
    """Recompute the #649 readiness decision from bound artifacts and seal it.

    Raises ``ReadinessInconsistentError`` (a ``ValueError``) without
    emitting any record when a bound hash/field disagrees, when parity
    primitives drift from the pinned #638 recomputation, or when a stored
    go/enroll claim is supplied. Synthetic fixtures are capped at NO-GO:
    only the imported machinery logic (feasibility functions) can produce
    a feasible case in tests, never a sealed GO record.
    """
    try:
        decision_day = date.fromisoformat(as_of_date)
    except ValueError as exc:
        raise ReadinessInconsistentError(f"as_of_date is not an ISO date: {as_of_date!r}") from exc
    if verify_now.tzinfo is None:
        raise ReadinessInconsistentError("verify_now must be timezone-aware")
    # #637 evidence pin enforced first so a tampered dev scan can never seal.
    if not _is_sha256(evidence_637_file_sha256):
        raise ReadinessInconsistentError("637 evidence file sha256 is not a SHA-256")
    if not synthetic_fixture:
        _require_eq(
            "637 evidence file sha256",
            evidence_637_file_sha256,
            EXPECTED_637_EVIDENCE_FILE_SHA256,
        )
    for label, bound in (("572", bound_572), ("574", bound_574)):
        if str(bound.get("decision", "")) == "enroll_go" or bound.get("enroll") is True:
            raise ReadinessInconsistentError(f"bound {label} input claims go; refusing to build")
    selection = _check_selection_648(
        manifest_648=manifest_648,
        manifest_648_file_sha256=manifest_648_file_sha256,
        evidence_648=evidence_648,
        evidence_648_file_sha256=evidence_648_file_sha256,
        evidence_648_module_sha256=evidence_648_module_sha256,
        verify_now=verify_now,
        synthetic=synthetic_fixture,
    )
    live_bound = _check_live_638(live_638, synthetic=synthetic_fixture)
    bound = _check_bound_summaries(
        bound_572=bound_572, bound_573=bound_573, bound_574=bound_574, synthetic=synthetic_fixture
    )
    selected = selection["selected_candidate"]
    inventory = live_638.get("live_inventory")
    verdicts = live_638.get("readiness_verdicts")
    if not isinstance(inventory, Sequence) or isinstance(inventory, (str, bytes)):
        raise ReadinessInconsistentError("638 live_inventory missing")
    if not isinstance(verdicts, Mapping):
        raise ReadinessInconsistentError("638 readiness_verdicts missing")
    parity = build_parity_matrix(
        [dict(r) for r in inventory if isinstance(r, Mapping)],
        {str(k): dict(v) for k, v in verdicts.items() if isinstance(v, Mapping)},
        selected_candidate=selected,
        matched_minutes_status=selection["matched_minutes_status"] or "withheld",
    )
    if not synthetic_fixture:
        stored_overall = live_638.get("overall")
        if isinstance(stored_overall, Mapping):
            _require_eq(
                "638 overall qualified arms",
                list(stored_overall.get("qualified_arms") or []),
                parity["summary"]["qualified_arms"],
            )
    rehearsal = offline_rehearsal_assessment(live_638)
    sched = (
        dict(schedule) if schedule is not None else remaining_schedule(decision_day=decision_day)
    )
    # Schedule outputs are recomputed from recorded inputs (never trusted).
    recomputed_sched = remaining_schedule(
        decision_day=date.fromisoformat(str(sched["decision_date_basis"])),
        source_day=date.fromisoformat(str(sched["schedule_source_date"])),
        games_played_through_source=int(sched["games_played_through_source"]),
        full_season_games=int(sched["full_regular_season_games"]),
        season_weeks_assumption=int(sched["season_weeks_assumption"]),
    )
    _require_eq("remaining schedule recomputed", sched, recomputed_sched)
    remaining_games = int(recomputed_sched["remaining_games_estimate_current_floor"])
    remaining_weeks = float(recomputed_sched["remaining_weeks_estimate_current"])
    public_effects = [
        CONTRACT_FLOOR_POINTS,
        MIN_REL_IMPROVEMENT * float(sample_size_plan()["adopted_control_rmse"]),
        *PLANNING_EFFECTS_POINTS,
    ]
    analytic = analytic_power(remaining_games=remaining_games, effects_points=public_effects)
    empirical = empirical_feasibility(
        empirical_scans, remaining_games=remaining_games, remaining_weeks_estimate=remaining_weeks
    )
    joint_feasible = feasible_joint_case(
        analytic,
        empirical,
        remaining_games=remaining_games,
        remaining_weeks_estimate=remaining_weeks,
    )
    observed_rates = _observed_receipt_rates(rehearsal)
    receipt = receipt_loss_table(
        required_paired_games=int(analytic["required_games_at_1pct_relative"]),
        remaining_scheduled_games=remaining_games,
        observed_rates=observed_rates,
    )
    summary = parity["summary"]
    challenger_ok = selected is not None and not synthetic_fixture
    controls_ok = bool(summary["full_reference_qualified"]) and not synthetic_fixture
    matched_ok = selection["matched_minutes_status"] != "withheld" and challenger_ok
    denominator_ok = bool(recomputed_sched["current_denominator_pinned"]) and not synthetic_fixture
    witnessed_ok = False  # rehearsal-only record by construction (see assessment)
    grounds = [
        {
            "code": "no_eligible_challenger",
            "blocks": not challenger_ok,
            "summary": (
                "#648 selected_candidate is None (no earned block, no combination); "
                "the independently reproduced finalist prerequisite fails by construction"
                if selected is None
                else "challenger present (synthetic-capped at no-go in this builder)"
            ),
        },
        {
            "code": "live_controls_not_qualified",
            "blocks": not controls_ok,
            "summary": (
                f"#638 qualifies {summary['n_qualified']}/10 arms "
                f"(ei_daily {summary['ei_daily_verdict']}; "
                f"{summary['n_blocked_missing_producer']} blocked_missing_producer, "
                f"{summary['n_blocked_identity']} blocked_identity), recomputed from primitives"
            ),
        },
        {
            "code": "matched_minutes_control_missing",
            "blocks": not matched_ok,
            "summary": "matched-minutes ten-arm withheld: no eligible full-season vintage and no challenger minutes vector (#648/#638)",
        },
        {
            "code": "power_infeasible_within_remaining_schedule",
            "blocks": not joint_feasible,
            "summary": (
                "no plausible effect (<=0.35pt) delivers an 80% joint pass within the "
                "current remaining-schedule estimate under both the analytic anchor "
                "and the empirical actual-paired-error scans (binding series governs); "
                f"required at floor = {analytic['required_games_at_contract_floor']} games, "
                f"at 1% = {analytic['required_games_at_1pct_relative']} games, "
                f"remaining estimate = {remaining_games} games / {remaining_weeks:.1f} weeks"
            ),
        },
        {
            "code": "schedule_denominator_not_currently_pinned",
            "blocks": not denominator_ok,
            "summary": (
                "last dated denominator source is 2026-11-30 (#541 via #572); no "
                "independently timestamped denominator after that date exists in "
                "the sealed evidence (927-game bound is stale provenance, not current)"
            ),
        },
        {
            "code": "witnessed_tip_prerequisites_unmet_rehearsal_only",
            "blocks": not witnessed_ok,
            "summary": (
                "only archived/synthetic offline rehearsal exists (#638, labelled "
                "rehearsal, local clocks); witnessed actual tips, independent "
                "denominator/prediction timestamps and live final labels are unmet"
            ),
        },
    ]
    go = (
        challenger_ok
        and controls_ok
        and matched_ok
        and joint_feasible
        and denominator_ok
        and witnessed_ok
        and not synthetic_fixture
    )
    record: dict[str, Any] = {
        "version": VERSION,
        "issue": ISSUE,
        "evidence_label": EVIDENCE_LABEL,
        "as_of_date": as_of_date,
        "synthetic_fixture": bool(synthetic_fixture),
        "decision": DECISION_GO if go else DECISION_NOGO,
        "authorized": {
            "enrollment_authorized": False,
            "registration_created": False,
            "live_capture_authorized": False,
            "deployment_authorized": False,
        },
        "bound_inputs": {
            "selection_648": selection,
            "live_638": live_bound,
            "panel_637": {"evidence_file_sha256": evidence_637_file_sha256},
            **bound,
        },
        "module_sha256": dict(module_sha256 or {}),
        "challenger": {
            "selected_candidate": selected,
            "independently_reproduced_finalist": bool(
                selected is not None and not synthetic_fixture
            ),
            "earned_blocks": selection["earned_blocks"],
        },
        "parity_matrix": parity,
        "offline_rehearsal": rehearsal,
        "promotion_thresholds": promotion_thresholds(float(analytic["adopted_control_rmse"])),
        "remaining_schedule": recomputed_sched,
        "analytic_power": analytic,
        "empirical_power": empirical,
        "feasible_80pct_joint_case_within_remaining": bool(joint_feasible),
        "receipt_loss_sensitivity": receipt,
        "grounds": grounds,
        "conditional_annex_not_authorized": conditional_template(),
        "bounded_compute": dict(bounded_compute or {}),
        "limitations": [
            "power challengers are labelled planning hypotheticals (proxy-series error scaling in the imported #637 simulator), not candidates; no candidate exists",
            "matched-minutes control has no actual paired-error vintage; equal-scale analytic borrowing is optimistic and labelled",
            "remaining-schedule figures are pro-rata estimates on the #572 density assumption, not a dated denominator",
            "receipt-loss sensitivity is a gate/scaling model; the imported simulator does not thin weekly clusters per game",
            "verifier re-derives analytic_power, receipt_loss_sensitivity and empirical feasibility arithmetic from recorded cells; empirical cell values bind via CLI-time recomputation from pinned inputs (#637 file pin enforced; fixture series recomputed by the CLI)",
            "previous #574 NO-GO stands; this record decides readiness only and authorizes no registration",
        ],
        "keep_separate": {"issue_44": "unchanged", "issue_544": "unchanged_separate_experiment"},
    }
    record["readiness_sha256"] = records_digest(record)
    return record


def verify_readiness_record(record: Mapping[str, Any]) -> dict[str, Any]:
    """Verify a sealed readiness record (hash, recomputed blocks, no-go caps)."""
    payload = {str(k): v for k, v in record.items()}
    stored = payload.pop("readiness_sha256", None)
    if stored is None or records_digest(payload) != stored:
        raise ReadinessInconsistentError("readiness record differs from its canonical digest")
    if payload.get("version") != VERSION or payload.get("issue") != ISSUE:
        raise ReadinessInconsistentError("record version/issue differ from registered constants")
    authorized = payload.get("authorized")
    if not isinstance(authorized, Mapping) or any(authorized.values()):
        raise ReadinessInconsistentError("record must authorize nothing (all flags false)")
    synthetic = bool(payload.get("synthetic_fixture"))
    if payload.get("decision") != DECISION_NOGO:
        raise ReadinessInconsistentError(
            "record decision is not prospective_no_go (GO is never emitted here)"
        )
    challenger = payload.get("challenger")
    if not isinstance(challenger, Mapping) or challenger.get("selected_candidate") is not None:
        raise ReadinessInconsistentError(
            "record challenger must be None on the pinned #648 selection"
        )
    template = payload.get("conditional_annex_not_authorized")
    if (
        not isinstance(template, Mapping)
        or template.get("authorized") is not False
        or template.get("registration_created") is not False
    ):
        raise ReadinessInconsistentError("conditional annex must remain NOT AUTHORIZED")
    if template.get("label") != "CONDITIONAL_ANNEX_NOT_AUTHORIZED":
        raise ReadinessInconsistentError("conditional annex label missing")
    # Recompute schedule + analytic required games from code constants.
    sched = payload.get("remaining_schedule")
    if not isinstance(sched, Mapping):
        raise ReadinessInconsistentError("record lacks remaining_schedule")
    recomputed_sched = remaining_schedule(
        decision_day=date.fromisoformat(str(sched["decision_date_basis"])),
        source_day=date.fromisoformat(str(sched["schedule_source_date"])),
        games_played_through_source=int(sched["games_played_through_source"]),
        full_season_games=int(sched["full_regular_season_games"]),
        season_weeks_assumption=int(sched["season_weeks_assumption"]),
    )
    _require_eq("record remaining_schedule recomputed", dict(sched), recomputed_sched)
    if sched.get("current_denominator_pinned") is not False:
        raise ReadinessInconsistentError("schedule denominator must remain unpinned on this record")
    analytic = payload.get("analytic_power")
    if not isinstance(analytic, Mapping):
        raise ReadinessInconsistentError("record lacks analytic_power")
    # NB2: full re-derivation (not spot fields). Analytic power re-derives
    # entirely from code constants + the recomputed schedule; receipt loss
    # re-derives from the recomputed analytic requirement + the recorded
    # rehearsal derivation. Empirical *cell values* originate from external
    # series files (fixture arrays / #637 evidence) that are not stored in
    # the record, so the verifier re-derives the feasibility arithmetic
    # (sorting, >=20-week gate, first-80%, feasible flags) from the recorded
    # cells and binds cell provenance via the CLI-time recomputation and
    # the #637 file pin below — stated bound, not a silent gap.
    remaining_games = int(recomputed_sched["remaining_games_estimate_current_floor"])
    recorded_rows = analytic.get("rows")
    if not isinstance(recorded_rows, Sequence):
        raise ReadinessInconsistentError("record analytic_power lacks rows")
    recomputed_analytic = analytic_power(
        remaining_games=remaining_games,
        effects_points=[
            float(r["effect_points_vs_control"]) for r in recorded_rows if isinstance(r, Mapping)
        ],
    )
    _require_eq("record analytic_power recomputed", dict(analytic), recomputed_analytic)
    rehearsal_block = payload.get("offline_rehearsal")
    if not isinstance(rehearsal_block, Mapping):
        raise ReadinessInconsistentError("record lacks offline_rehearsal")
    failure_cases = rehearsal_block.get("failure_cases")
    if not isinstance(failure_cases, Mapping):
        raise ReadinessInconsistentError("record offline_rehearsal lacks failure_cases")
    recomputed_failure = _failure_case_derivation(
        expected_games=int(failure_cases.get("expected_games", 0)),
        variants=failure_cases.get("variants_admitted_of_15") or {},
    )
    for field in (
        "expected_games",
        "each_single_failure_variant_loses_one_game",
        "single_case_loss_rate",
    ):
        _require_eq(
            f"record failure_cases {field} recomputed",
            failure_cases.get(field),
            recomputed_failure[field],
        )
    recomputed_receipt = receipt_loss_table(
        required_paired_games=int(recomputed_analytic["required_games_at_1pct_relative"]),
        remaining_scheduled_games=remaining_games,
        observed_rates=_observed_receipt_rates(rehearsal_block),
    )
    _require_eq(
        "record receipt_loss_sensitivity recomputed",
        dict(payload.get("receipt_loss_sensitivity") or {}),
        recomputed_receipt,
    )
    empirical_block = payload.get("empirical_power")
    if not isinstance(empirical_block, Mapping):
        raise ReadinessInconsistentError("record lacks empirical_power")
    recorded_series = empirical_block.get("series")
    if not isinstance(recorded_series, Sequence):
        raise ReadinessInconsistentError("record empirical_power lacks series")
    scans_from_record: list[dict[str, Any]] = []
    for entry in recorded_series:
        if not isinstance(entry, Mapping):
            raise ReadinessInconsistentError("record empirical series entry is not a mapping")
        effects_in = entry.get("effects")
        if not isinstance(effects_in, Sequence):
            raise ReadinessInconsistentError("record empirical series lacks effects")
        scans_from_record.append(
            {
                "series_label": str(entry.get("series_label", "")),
                "source": str(entry.get("source", "")),
                "control_note": str(entry.get("control_note", "")),
                "games_per_week": entry.get("games_per_week"),
                "scan": [
                    {
                        "effect_vs_base_points": e.get("effect_points_vs_base"),
                        "cells": list(e.get("cells") or []),
                    }
                    for e in effects_in
                    if isinstance(e, Mapping)
                ],
            }
        )
    recomputed_empirical = empirical_feasibility(
        scans_from_record,
        remaining_games=remaining_games,
        remaining_weeks_estimate=float(recomputed_sched["remaining_weeks_estimate_current"]),
    )
    _require_eq("record empirical_power recomputed", dict(empirical_block), recomputed_empirical)
    recomputed_feasible = feasible_joint_case(
        recomputed_analytic,
        recomputed_empirical,
        remaining_games=remaining_games,
        remaining_weeks_estimate=float(recomputed_sched["remaining_weeks_estimate_current"]),
    )
    _require_eq(
        "record feasible flag recomputed",
        payload.get("feasible_80pct_joint_case_within_remaining"),
        recomputed_feasible,
    )
    # Parity primitives recompute to the recorded verdicts/summary.
    parity = payload.get("parity_matrix")
    if not isinstance(parity, Mapping):
        raise ReadinessInconsistentError("record lacks parity_matrix")
    arms = parity.get("arms")
    if not isinstance(arms, Sequence) or len(arms) != 10:
        raise ReadinessInconsistentError("parity matrix must contain exactly ten arms")
    for arm_row in arms:
        if not isinstance(arm_row, Mapping):
            raise ReadinessInconsistentError("parity arm row is not a mapping")
        expected = _expected_arm_verdict(
            {
                "live_producer_2026_27": arm_row.get("live_producer_2026_27"),
                "config_identity": arm_row.get("config_identity"),
            }
        )
        _require_eq(
            f"{arm_row.get('arm')} recorded verdict recomputed",
            str(arm_row.get("verdict")),
            expected,
        )
    summary = parity.get("summary")
    if (
        not isinstance(summary, Mapping)
        or int(summary.get("n_qualified", -1)) != 0
        or summary.get("qualified_arms") != []
    ):
        raise ReadinessInconsistentError("parity summary must record 0/10 qualified on this record")
    if summary.get("ei_daily_verdict") != "blocked_identity":
        raise ReadinessInconsistentError("ei_daily must recompute to blocked_identity")
    if int(summary.get("n_blocked_missing_producer", -1)) != 9:
        raise ReadinessInconsistentError("nine arms must recompute to blocked_missing_producer")
    grounds = payload.get("grounds")
    if not isinstance(grounds, Sequence):
        raise ReadinessInconsistentError("record lacks grounds")
    codes = {str(g.get("code")) for g in grounds if isinstance(g, Mapping)}
    if codes != set(GROUND_CODES):
        raise ReadinessInconsistentError(f"grounds {sorted(codes)} != expected complete set")
    for ground in grounds:
        if not isinstance(ground, Mapping) or ground.get("blocks") is not True:
            raise ReadinessInconsistentError("every ground must block on a NO-GO record")
    if payload.get("feasible_80pct_joint_case_within_remaining") is not False:
        raise ReadinessInconsistentError("record must not claim a feasible 80% joint case")
    bound = payload.get("bound_inputs")
    if not isinstance(bound, Mapping):
        raise ReadinessInconsistentError("record lacks bound_inputs")
    panel_637 = bound.get("panel_637")
    if not isinstance(panel_637, Mapping):
        raise ReadinessInconsistentError("bound panel_637 missing")
    if not _is_sha256(panel_637.get("evidence_file_sha256")):
        raise ReadinessInconsistentError("bound 637 evidence file sha256 is not a SHA-256")
    if not synthetic:
        _require_eq(
            "bound 637 evidence file sha256",
            panel_637.get("evidence_file_sha256"),
            EXPECTED_637_EVIDENCE_FILE_SHA256,
        )
        selection = bound.get("selection_648")
        if not isinstance(selection, Mapping):
            raise ReadinessInconsistentError("bound selection_648 missing")
        _require_eq(
            "bound 648 content pin",
            selection.get("manifest_content_sha256"),
            EXPECTED_648_MANIFEST_CONTENT_SHA256,
        )
        _require_eq(
            "bound 648 file pin",
            selection.get("manifest_file_sha256"),
            EXPECTED_648_MANIFEST_FILE_SHA256,
        )
        _require_eq(
            "bound 648 evidence pin",
            selection.get("evidence_file_sha256"),
            EXPECTED_648_EVIDENCE_FILE_SHA256,
        )
        _require_eq(
            "bound 648 module pin", selection.get("module_sha256"), EXPECTED_648_MODULE_SHA256
        )
        live = bound.get("live_638")
        if not isinstance(live, Mapping):
            raise ReadinessInconsistentError("bound live_638 missing")
        _require_eq("bound 638 pin", live.get("evidence_sha256"), EXPECTED_638_EVIDENCE_SHA256)
        _require_eq(
            "bound 572 pin",
            _nested(bound, "manifest_572_rebuilt", "manifest_sha256"),
            EXPECTED_572_REBUILT_MANIFEST_SHA256,
        )
        _require_eq(
            "bound 573 pin",
            _nested(bound, "skipped_record_573", "record_sha256"),
            EXPECTED_573_RECORD_SHA256,
        )
        _require_eq(
            "bound 574 pin",
            _nested(bound, "decision_574", "decision_sha256"),
            EXPECTED_574_DECISION_SHA256,
        )
    return dict(record)


# --- CLI (sealed evidence; exclusive-create outside the repository) --------------------

# Imported #637 required-weeks scan used by the CLI fixture scan below.
_REQUIRED_SCAN = required_weeks_scan


def _output_refusal_roots() -> tuple[Path, ...]:
    """Trees an evidence output must stay outside (layout-robust #639/#648 pattern).

    The module-file repo root (``parents[3]``) is only a refusal root when
    the layout actually looks like a source tree: ``parents[2].name ==
    "src"`` **or** a ``pyproject.toml`` at ``parents[3]``. A shallow
    ``--target`` install (``<target>/bil/evaluation/...`` with no
    pyproject at the parent of ``<target>``) must not refuse ``/tmp``
    outputs that merely sit under that shallow parent.
    """
    import bil

    roots = [
        Path.cwd().resolve(),
        Path(bil.__file__).resolve().parent.parent,
    ]
    module_path = Path(__file__).resolve()
    try:
        candidate_root = module_path.parents[3]
        src_layout = module_path.parents[2].name == "src"
    except IndexError:
        candidate_root, src_layout = None, False
    if candidate_root is not None and (src_layout or (candidate_root / "pyproject.toml").is_file()):
        roots.append(candidate_root)
    seen: list[Path] = []
    for root in roots:
        if root not in seen:
            seen.append(root)
    return tuple(seen)


def _guard_output(path: Path) -> None:
    resolved = path.resolve()
    for root in _output_refusal_roots():
        try:
            resolved.relative_to(root)
        except ValueError:
            continue
        raise SystemExit(f"output must stay outside the repository: {path}")


def write_readiness_record(record: Mapping[str, Any], output: Path) -> Path:
    """Write a verified record refuse-overwrite, outside the repository."""
    verify_readiness_record(record)
    resolved = output.resolve()
    roots = _output_refusal_roots()
    if any(resolved.is_relative_to(root) for root in roots):
        raise ValueError(f"readiness output must be outside the repository: {resolved}")
    if resolved.exists():
        raise ValueError(f"refusing to overwrite readiness record: {resolved}")
    resolved.parent.mkdir(parents=True, exist_ok=True)
    try:
        with resolved.open("x", encoding="utf-8") as handle:
            handle.write(json.dumps(dict(record), indent=2, sort_keys=True) + "\n")
    except FileExistsError:
        raise ValueError(f"refusing to overwrite readiness record: {resolved}") from None
    return resolved


def _load_json(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"expected a JSON object in {path}")
    return payload


def fixture_empirical_scan(fixture_dir: Path, *, draws: int) -> dict[str, Any]:
    """Empirical scan over ACTUAL #536-fixture paired errors (imported #637 path).

    Control A is the full ten-arm ``ensemble_all_projected``; control B is
    ``projected_team_daily`` — a scale/dependence proxy series, NOT the
    withheld matched-minutes ten-arm (labelled in ``control_note``). The
    proxy challenger series is ``projected_darko_dpm``, exactly as #637
    constructed its fixture power series. This is a planning hypothetical
    over actual paired errors, not a candidate.
    """
    from bil.evaluation import m12_reference as ref

    fixture = ref.read_fixture(fixture_dir)
    games = fixture.games
    gold_code = ref.COHORT_LABELS.index(ref.GOLD)
    mask = (np.asarray(games["cohort"]) == gold_code) & ~np.asarray(games["playoff"], dtype=bool)
    y = np.asarray(games["margin"])[mask].astype(np.float64)
    p_ten = np.asarray(games["ensemble_all_projected"])[mask].astype(np.float64)
    p_team = np.asarray(games["projected_team_daily"])[mask].astype(np.float64)
    p_proxy = np.asarray(games["projected_darko_dpm"])[mask].astype(np.float64)
    days = np.asarray(games["day"])[mask].astype(np.int64)
    week_ords = np.array(
        [int(d) - date.fromordinal(int(d)).weekday() for d in days], dtype=np.int64
    )
    slice_mask = np.abs(p_ten - p_team) > float(np.median(np.abs(p_ten - p_team)))
    series = PowerSeries(y, p_ten, p_team, week_ords, slice_mask, pred_proxy=p_proxy)
    effects = [0.0, CONTRACT_FLOOR_POINTS, 0.20, 0.30, 0.35]
    scan = _REQUIRED_SCAN(
        series, effects=effects, weeks_grid=(20, 26), draws=int(draws), seed=BOOTSTRAP_SEED
    )
    n_weeks_emp = len(set(week_ords.tolist()))
    return {
        "series_label": "fixture_gold_536_actual_paired_errors",
        "source": "#536 fixture Gold regular-season actual paired errors (ten-arm vs team_daily scale proxy, darko proxy challenger error scaling)",
        "control_note": "control_b_projected_team_daily_is_NOT_matched_minutes_ten_arm_withheld; planning series only",
        "games_per_week": float(y.size) / float(n_weeks_emp),
        "n_games": int(y.size),
        "n_weeks_empirical": int(n_weeks_emp),
        "rmse_full_ten_arm": float(np.sqrt(np.mean((y - p_ten) ** 2))),
        "scan": scan,
    }


def extract_dev_scan(evidence_637: Mapping[str, Any]) -> dict[str, Any]:
    """Extract the stored #637 dev-fold scan (actual paired errors, seed 535)."""
    power_dev = evidence_637.get("power_dev")
    if not isinstance(power_dev, Mapping):
        raise ValueError("#637 evidence lacks power_dev scan")
    scan = power_dev.get("scan")
    if not isinstance(scan, Sequence):
        raise ValueError("#637 power_dev lacks scan cells")
    games_per_week: float | None = None
    for entry in scan:
        if isinstance(entry, Mapping) and entry.get("first_weeks_at_or_above_80pct_joint"):
            first80 = int(entry["first_weeks_at_or_above_80pct_joint"])
            approx = entry.get("games_at_first80_approx")
            if approx:
                games_per_week = float(approx) / float(first80)
                break
    if games_per_week is None:
        games_per_week = 2455.0 / 50.0
    return {
        "series_label": "dev_panel_637_actual_paired_errors",
        "source": str(power_dev.get("source", "#637 dev panel")),
        "control_note": "dev controls are earlier-only fits (b2b stronger base, prior-only weaker); planning inputs only, binding series",
        "games_per_week": games_per_week,
        "scan": [dict(e) for e in scan if isinstance(e, Mapping)],
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="M12 prospective readiness (#649)")
    parser.add_argument("--manifest-648", type=Path, required=True)
    parser.add_argument("--evidence-648", type=Path, required=True)
    parser.add_argument("--live-638", type=Path, required=True)
    parser.add_argument(
        "--manifest-572", type=Path, required=True, help="rebuilt #572 manifest JSON"
    )
    parser.add_argument("--record-573", type=Path, required=True)
    parser.add_argument("--decision-574", type=Path, required=True)
    parser.add_argument("--evidence-637", type=Path, required=True)
    parser.add_argument("--fixture", type=Path, required=True, help="#536 fixture directory")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--as-of-date", type=str, default=AS_OF_DATE)
    parser.add_argument("--power-draws", type=int, default=1000)
    args = parser.parse_args(argv)
    # Fail fast on output location before any input loading (both layouts).
    _guard_output(args.output)
    try:
        import importlib.util

        from bil.evaluation.m12_decision import verify_decision
        from bil.evaluation.m12_live_qualification import read_evidence as read_638
        from bil.evaluation.m12_preregistration import verify_manifest

        def _module_sha(modname: str) -> str:
            spec = importlib.util.find_spec(modname)
            if spec is None or spec.origin is None:
                raise ValueError(f"cannot locate module {modname}")
            return _sha256_file(Path(spec.origin))

        started = datetime.now(UTC)
        manifest_648 = _load_json(args.manifest_648)
        evidence_648 = _load_json(args.evidence_648)
        live_638 = read_638(Path(args.live_638))
        verified_572 = verify_manifest(_load_json(args.manifest_572))
        record_573 = _load_json(args.record_573)
        body_573 = {k: v for k, v in record_573.items() if k != "record_sha256"}
        _require_eq(
            "573 canonical record sha256",
            records_digest(body_573),
            str(record_573.get("record_sha256")),
        )
        decision_574_payload = _load_json(args.decision_574)
        verified_574 = verify_decision(decision_574_payload)
        evidence_637 = _load_json(args.evidence_637)
        scans = [
            fixture_empirical_scan(Path(args.fixture), draws=int(args.power_draws)),
            extract_dev_scan(evidence_637),
        ]
        readiness = verified_572.get("readiness") if isinstance(verified_572, Mapping) else {}
        summary_574 = (
            verified_574.get("decision_summary") if isinstance(verified_574, Mapping) else {}
        )
        record = build_readiness_record(
            manifest_648=manifest_648,
            manifest_648_file_sha256=_sha256_file(Path(args.manifest_648)),
            evidence_648=evidence_648,
            evidence_648_file_sha256=_sha256_file(Path(args.evidence_648)),
            evidence_648_module_sha256=_module_sha("bil.evaluation.m12_challenger_selection"),
            live_638=live_638,
            evidence_637_file_sha256=_sha256_file(Path(args.evidence_637)),
            bound_572={
                "manifest_sha256": str(verified_572.get("manifest_sha256")),
                "decision": str((readiness or {}).get("decision")),
                "enroll": (readiness or {}).get("enroll"),
            },
            bound_573={
                "record_sha256": str(record_573.get("record_sha256")),
                "manifest_sha256": str(record_573.get("manifest_sha256")),
                "forecasts_collected": record_573.get("forecasts_collected"),
                "receipts_written": record_573.get("receipts_written"),
                "dates_enrolled": record_573.get("dates_enrolled"),
            },
            bound_574={
                "decision_sha256": str(decision_574_payload.get("decision_sha256")),
                "primary_verdict": str((summary_574 or {}).get("primary_verdict")),
            },
            empirical_scans=scans,
            verify_now=started,
            as_of_date=str(args.as_of_date),
            module_sha256={
                "m12_prospective_readiness_self": _module_sha(
                    "bil.evaluation.m12_prospective_readiness"
                ),
                "m12_challenger_selection_648": _module_sha(
                    "bil.evaluation.m12_challenger_selection"
                ),
                "m12_live_qualification_638": _module_sha("bil.evaluation.m12_live_qualification"),
                "m12_preregistration_572": _module_sha("bil.evaluation.m12_preregistration"),
                "m12_panels_637": _module_sha("bil.evaluation.m12_panels"),
                "m12_decision_574": _module_sha("bil.evaluation.m12_decision"),
            },
            bounded_compute={
                "fixture_empirical_draws_per_cell": int(args.power_draws),
                "fixture_effects_points": [0.0, CONTRACT_FLOOR_POINTS, 0.20, 0.30, 0.35],
                "fixture_weeks_grid": [20, 26],
                "dev_scan_source_draws": "stored #637 cells (1500 draws, seed 535)",
                "evidence_637_file_sha256": _sha256_file(Path(args.evidence_637)),
            },
        )
        written = write_readiness_record(record, Path(args.output))
    except SystemExit:
        raise
    except (ValueError, OSError, KeyError) as exc:
        print(f"readiness refused: {exc}", file=sys.stderr)
        return 2
    print(
        json.dumps(
            {
                "output": str(written),
                "readiness_sha256": record["readiness_sha256"],
                "decision": record["decision"],
                "selected_candidate": record["challenger"]["selected_candidate"],
                "n_qualified": record["parity_matrix"]["summary"]["n_qualified"],
                "remaining_games_estimate_floor": record["remaining_schedule"][
                    "remaining_games_estimate_current_floor"
                ],
            }
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
