"""Amended 2026-27 prospective preregistration v2 and versioned freeze manifest (#680).

Additive successor to the frozen #572 preregistration protocol
(``bil.evaluation.m12_preregistration``, imported and never modified). This
module registers the amended protocol for the remaining 2026-27 regular
season after the #649 NO-GO and the #668 lean-live-set decision, and provides
a fail-closed manifest builder/verifier. It enrolls nothing by itself: a
freeze manifest becomes enrollable only when the enrollment-eve schedule
re-pin exists, the freeze precedes the first enrolled tip, the epm_v2 digest
is final (not a placeholder), and the recorded challenger verdict passes.

Registered decisions (lead decisions for #680; see ADR-0080 and
``docs/research/m12-preregistration-v2-issue-680.md``):

1. Window: regular-season games (game_id prefix ``002``) with ET game_date in
   [2027-01-01 (Fri), 2027-04-11 (Sun)] = 15 Monday-Sunday weeks (1 partial
   opening week Jan 1-3 + 14 full weeks Jan 4-Apr 11). Fixed
   stopping at window end; no early stop, no extension, no interim outcome
   looks. Enrollment-eve re-pin on 2026-12-31 is a required pre-enrollment
   step (``repin`` subcommand); ``check-denominator`` diffs the re-pin against
   the 2026-12-14 pin. Schedule correction rules are the v2 rules in
   ``SCHEDULE_CORRECTIONS_V2`` below (they amend one #572 correction, stated
   explicitly there).
2. Gates: >=13 nonempty weeks AND >=500 paired verifiably scored games AND
   >=95% of the re-pinned expected denominator paired+scored across all
   retained primary arms (amends #572's >=20 weeks; 15 weeks remain).
3. Primary loss / decision rule unchanged from #572 (imported constants):
   final margin RMSE; estimate at least max(0.05 pt, 1% relative) reduction;
   Monday-week cluster 95% interval wholly below zero (10,000 draws, seed
   535); safeguards win log-loss degradation <=0.001, |mean margin error|
   <=1, |home-win prob bias| <=0.02; calibration/coverage reporting.
4. Primary controls are the lean arms (``ei_daily``, ``darko_dpm``,
   ``epm_v2``) forecast through the same frozen game layer, plus each arm's
   matched-minutes variant (#678 sealed vectors) as secondary. A control
   stays primary only with on-time sealed forecasts for >=95% of the
   denominator; below the floor it is demoted to diagnostic mechanically;
   zero remaining primary controls means readiness no-claim. The challenger
   must pass against EVERY retained primary control (intersection-union).
5. Power is derived in code from the #572/#649 paired anchors (see
   ``build_power_table``): minimum detectable effects at 80% power and power
   at fixed effects are computed, never asserted. A non-significant result
   is registered as "inconclusive", never "no improvement".
6. The closing-market diagnostic is eval-only, scored after window close,
   with zero decision weight, and structurally barred from forecast
   features (market field names are rejected by ``validate_no_market_fields``
   and by the imported #572 feature allowlist).
7. The manifest builder takes ``--challenger-verdict <json>`` (schema in
   ``CHALLENGER_VERDICT_SCHEMA``): passed -> scope
   ``challenger_vs_lean_controls``; absent or failed ->
   ``controls_only_diagnostic``. Validation is fail-closed.
8. ``freeze`` writes a canonical-JSON manifest exclusive-create outside the
   repo, hashes it, RFC3161-timestamps it (``--no-tsa`` only for tests and
   never for an enrollable manifest), and refuses at/after the first enrolled
   tip, when the validated enrollment-eve re-pin is missing/invalid
   (``--allow-missing-repin`` yields only a labelled
   ``dry_run_not_enrollable`` manifest), or when the epm digest is not the
   final digest recomputed from the producer module. Enrollable freezes use
   the system UTC clock; ``--now`` is dry-run/test-only and must be
   timezone-aware. ``verify`` is fail-closed: it requires the RFC3161
   receipt, cross-checks ``freeze-receipt.json``, reloads the denominator
   pins from disk, rebuilds the expected manifest field-by-field, and checks
   created_at <= signed_at <= created_at+24h < first tip.
9. Ratings/game layer are frozen at freeze except each producer's registered
   daily rolling update on strictly earlier-only data (clock rules cited in
   ``RETRAINING_POLICY``). No refits informed by window outcomes.

Lean identity constants below are copied registrations: the arm names must
equal #679's ``LEAN_ARMS`` (``bil.evaluation.m12_qualify_lean``, not yet on
main, therefore not imported); the ei_daily digest must equal
``EI_REFRESH_CONFIG_ID_PIN`` (ADR-0079, pinned on main); the darko_dpm digest
is the #676 stable config digest (``bil.models.darko.live_2027``). The
epm_v2 digest is NOT FINAL: no default exists in this module; builders must
supply it explicitly. Importing this module touches no filesystem.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import shutil
import sys
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from statistics import NormalDist
from typing import Any
from zoneinfo import ZoneInfo

from bil.evaluation.m12_preregistration import (
    ALLOWED_FEATURES,
    ALPHA,
    CALIBRATION_N_BINS,
    CONTRACT_FLOOR_POINTS,
    FORBIDDEN_FEATURE_SUBSTRINGS,
    MARGIN_COVERAGE_LEVELS,
    MAX_ABS_HOME_WIN_BIAS,
    MAX_ABS_MEAN_MARGIN_ERROR,
    MAX_WIN_LOGLOSS_DEGRADATION,
    MIN_PAIRED_COVERAGE,
    POWER,
    PREDICTIVE_QUANTILES,
    SAMPLE_ANCHORS,
    SCHEDULE_POLICY,
    sd_paired_sqerr_from_width,
    validate_features,
)
from bil.evaluation.m12_preregistration import (
    required_games as _required_games_572,
)
from bil.evaluation.m12_reference import records_digest
from bil.models.m12_frozen_candidate import (
    BOOTSTRAP_DRAWS,
    BOOTSTRAP_SEED,
    MIN_REL_IMPROVEMENT,
    PRIMARY_METRIC,
)

VERSION = "m12-preregistration-v2-issue-680-v1"
ISSUE = 680
EVIDENCE_LABEL = "amended_2026_27_prospective_preregistration_v2_pre_enrollment"
ET = ZoneInfo("America/New_York")

# --- registered window and gates (lead decisions 1-2; amended 2026-12-15) -----------
WINDOW_START = date(2027, 1, 1)  # Friday (New Year's Day 2027)
WINDOW_END = date(2027, 4, 11)  # Sunday
WINDOW_WEEKS = (
    (WINDOW_END - timedelta(days=WINDOW_END.weekday()))
    - (WINDOW_START - timedelta(days=WINDOW_START.weekday()))
).days // 7 + 1  # 15 Monday-Sunday weeks (1 partial opening week + 14 full weeks)
FIRST_ENROLLED_DATE = WINDOW_START
MIN_NONEMPTY_WEEKS_V2 = 13  # amends #572 MIN_NONEMPTY_WEEKS=20 (15 weeks remain)
MIN_PAIRED_GAMES = 500
CONTROL_FLOOR_FRACTION = 0.95
LAST_INSPECTED_GAME_DATE = "2026-12-14"
OVERLAP_44 = {"trial": "#44", "overlap_start": "2027-01-01", "overlap_end": "2027-01-15"}

# --- lean control identities (copied registrations; see module docstring) -----------
# NOTE (#679 parity): LEAN_ARMS here must equal LEAN_ARMS in
# bil.evaluation.m12_qualify_lean (#679, not on main at freeze-authoring time;
# copied, never imported). If #679 lands with different names, this module and
# ADR-0080 must be amended before any enrollable freeze.
LEAN_ARMS: tuple[str, ...] = ("ei_daily", "darko_dpm", "epm_v2")
EI_DAILY_DIGEST = "d68bcb1c345d43439be9b717af0ff9cdb88b08a6cc5fe2bc285bd2d63aa1b655"  # ADR-0079
DARKO_DPM_DIGEST = "7771916d610484f6072a10682428d8303f18714343729fc3e34e5958aa5469b1"  # #676
# epm_v2 digest is NOT FINAL until recomputed from bil.models.epm.v2_live_2027
# (B4, review r1). _697_CANDIDATE is the #697 mandatory-pin digest registered
# by ADR-0081 (EPM_LEAN_DIGEST in bil.evaluation.m12_qualify_lean);
# _696_CANDIDATE is the historical #696 calendar-fix candidate it supersedes;
# _679_CANDIDATE is the earlier provisional draft digest. No candidate is a
# default or final by itself: freeze requires --epm-v2-digest, and enrollable
# requires it to equal the digest recomputed from the producer module (see
# recompute_epm_final_digest).
EPM_V2_DIGEST_679_CANDIDATE = "7b202f4933e0a782d878e13e9cdedbd2439ba4e8bcfffa31d794a76861d7d5b5"
EPM_V2_DIGEST_696_CANDIDATE = "17443834f95ecbd7788bc1707867ab7984809e606a5fea485a964a9c8e79ed9c"
EPM_V2_DIGEST_697_CANDIDATE = "20ff359459530aef0291ab6ec83b01edfd221f4dce4c671ee4d3e15885229d48"
EPM_V2_DIGEST: str | None = None  # deliberately unset; supplied per freeze

LEAN_IDENTITIES: dict[str, dict[str, Any]] = {
    "ei_daily": {
        "arm": "ei_daily",
        "digest": EI_DAILY_DIGEST,
        "digest_kind": "ei_refresh_config_id_pin_adr0079",
        "source": "ADR-0079; EI_REFRESH_CONFIG_ID_PIN in bil.evaluation.m12_qualify",
        "producer_module": "bil.models.ei_2027_live",
    },
    "darko_dpm": {
        "arm": "darko_dpm",
        "digest": DARKO_DPM_DIGEST,
        "digest_kind": "darko_live_2027_config_hash",
        "source": "#676 bil.models.darko.live_2027 compute_config_hash (stable across feeds)",
        "producer_module": "bil.models.darko.live_2027",
    },
    "epm_v2": {
        "arm": "epm_v2",
        "digest": None,
        "digest_kind": "not_final_pending_697_mandatory_pin",
        "source": (
            "supplied at freeze via --epm-v2-digest (no default); enrollable only "
            "when equal to the digest recomputed from bil.models.epm.v2_live_2027 "
            f"(candidate {EPM_V2_DIGEST_697_CANDIDATE[:12]}... registered by ADR-0081; "
            f"historical #696 candidate {EPM_V2_DIGEST_696_CANDIDATE[:12]}... superseded; "
            f"earlier #679 draft candidate {EPM_V2_DIGEST_679_CANDIDATE[:12]}... superseded)"
        ),
        "producer_module": "bil.models.epm.v2_live_2027",
    },
}

# Schedule denominator pins (2026-12-14 pin on ROOT/data, read-only).
DENOMINATOR_PIN_2026_12_14_SHA256 = (
    "24762cf39ece349c263debd803181bd36d9bc874cffbb51bdc0266fa498f0273"
)
DENOMINATOR_2026_12_14_WINDOW_COUNT = 725  # recomputed from the pinned parquet (Jan 1 - Apr 11)

# --- schedule correction rules (decision 1) -------------------------------------------
# Base rules are #572 SCHEDULE_POLICY["corrections"] imported verbatim. The v2
# rules below AMEND #572 correction 3: under #572 a postponed/cancelled game
# moving out of the window stays in the denominator; under this amendment it
# leaves the denominator unless actually played inside the window (lead
# decision #680). The amendment is explicit here and in ADR-0080; the #572
# text itself is untouched.
SCHEDULE_CORRECTIONS_V2: tuple[str, ...] = (
    "postponed games leave the denominator unless played inside the window",
    "games rescheduled into the window enter it",
    "NBA Cup knockout games count only if they are regular-season (prefix 002) games",
)
SCHEDULE_CORRECTIONS_BASE_572: tuple[str, ...] = tuple(SCHEDULE_POLICY["corrections"])

# --- power anchors (decision 5; derived, not asserted) ---------------------------------
_ADOPTED_ANCHOR_RAW = next(a for a in SAMPLE_ANCHORS if "pooled-Gold" in str(a["source"]))
ADOPTED_CONTROL_RMSE = float(
    _ADOPTED_ANCHOR_RAW["control_rmse"]
)  # 13.934452356396376 (#570 pooled Gold)
ADOPTED_SD_D = sd_paired_sqerr_from_width(
    float(_ADOPTED_ANCHOR_RAW["ci_width_points"]),
    int(_ADOPTED_ANCHOR_RAW["n_games"]),
    ADOPTED_CONTROL_RMSE,
)  # 55.896144... via the #572 delta-method formula
DARKO_EMPIRICAL_SD_D = (
    54.704  # #649/#637 fixture actuals: ten-arm vs projected_darko_dpm, n=2,455, 50 wk
)
POWER_ANCHORS: tuple[dict[str, Any], ...] = (
    {
        "anchor": "adopted_572_pooled_gold",
        "source": "#570 pooled-Gold game-cluster direct-vs-ten-arm paired CI via #572 delta method",
        "sd_paired_sqerr_diff": ADOPTED_SD_D,
        "control_rmse": ADOPTED_CONTROL_RMSE,
        "n_dev_games": int(_ADOPTED_ANCHOR_RAW["n_games"]),
    },
    {
        "anchor": "empirical_darko_649",
        "source": "#649 empirical paired-error series (projected_darko_dpm, n=2,455 Gold regular, 50 weeks)",
        "sd_paired_sqerr_diff": DARKO_EMPIRICAL_SD_D,
        "control_rmse": ADOPTED_CONTROL_RMSE,
        "control_rmse_note": (
            "common adopted scale: the #649 record pins the darko paired SD but no "
            "separate darko control RMSE for this pairing, so the adopted RMSE is "
            "the labelled common scale for both anchors"
        ),
        "n_dev_games": 2455,
    },
)
BINDING_ANCHOR_NAME = max(POWER_ANCHORS, key=lambda a: float(a["sd_paired_sqerr_diff"]))["anchor"]
POWER_EFFECTS: tuple[tuple[str, float | None], ...] = (
    ("contract_floor_0.05pt", CONTRACT_FLOOR_POINTS),
    ("one_percent_relative", None),  # resolved per anchor as MIN_REL_IMPROVEMENT * rmse
    ("0.10pt", 0.10),
    ("0.20pt", 0.20),
    ("0.30pt", 0.30),
)
HONESTY_RULE = (
    "if the minimum detectable effect exceeds the challenger's plausible effect, "
    "the registered outcome for a non-significant result is 'inconclusive', never "
    "'no improvement'; the achieved interval width is always reported"
)

# --- minutes secondary claim anchors (#170 dev benchmark, on disk) ----------------------
MINUTES_DEV_ANCHOR: dict[str, Any] = {
    "source": (
        "ROOT/data/processed/2026-27/issue-170-availability-benchmark-v1/results.json "
        "(#170 game-cluster paired bootstrap, candidate minus baseline minutes)"
    ),
    "n_games_dev": 26,
    "player_rows_dev": 798,
    "delta_mae_dev": -1.3131,
    "mae_ci95_game_dev": [-1.6321, -0.9957],
    "method": (
        "game-cluster paired bootstrap of pooled MAE difference "
        "(bil.models.availability_170_runner.paired_minutes_bootstrap); planning SE "
        "recovered from the published CI width and scaled as sqrt(n_dev/n). The "
        "width-to-SE step assumes approximate normality, defensible here because "
        "the published percentile CI is near-symmetric around -1.3131 "
        "(distances 0.3190 / 0.3174)"
    ),
    "limitations": (
        "dev cohort is 26 games over 2026-11-27..30 (Fri-Mon, spanning two "
        "Monday-weeks), so no week-cluster variance is estimable from it; the "
        "derived planning SE is game-cluster and therefore an optimistic lower "
        "bound on the prospective week-cluster MDE"
    ),
}
MINUTES_EFFECTS_POINTS: tuple[float, ...] = (0.05, 0.10, 0.25, 0.50, 1.00)

# --- closing-market diagnostic schema (decision 6; eval-only) ----------------------------
# Field names are the row keys of the #489 closing-line store parser
# (#489 store, read-only schema inspection; the store module is deliberately
# not imported here so no training/feature path can reach market values).
MARKET_SCHEMA_FIELDS: tuple[str, ...] = (
    "espn_event_id",
    "espn_home_team_id",
    "espn_away_team_id",
    "provider",
    "details",
    "spread",
    "home_spread",
    "spread_basis",
    "over_under",
    "moneyline_home",
    "moneyline_away",
    "scheduled_tip_at",
    "captured_at",
)

# --- challenger verdict schema (decision 7) ---------------------------------------------
CHALLENGER_VERDICT_SCHEMA: dict[str, Any] = {
    "format": "JSON object with exactly these fields (fail-closed validation)",
    "fields": {
        "dev_gate_passed": "bool (required; must be a JSON boolean)",
        "core_config_sha256": "lowercase 64-hex sha256 or null (required key; uppercase rejected)",
        "game_config_sha256": "lowercase 64-hex sha256 or null (required key; uppercase rejected)",
        "ratings_sha256": "lowercase 64-hex sha256 or null (required key; uppercase rejected)",
        "evidence_paths": "list of strings (required key; nonempty when passed)",
    },
    "rule": (
        "dev_gate_passed=true requires all three hashes valid 64-hex and nonempty "
        "evidence_paths; any malformed field refuses the freeze; absent verdict "
        "file or dev_gate_passed=false -> scope controls_only_diagnostic"
    ),
}

# --- retraining policy (decision 9; each producer's clock rule cited) --------------------
RETRAINING_POLICY: dict[str, Any] = {
    "frozen_at_freeze": (
        "ratings pins, game-layer config/heads/calibration and challenger core/game "
        "configs are frozen at freeze; no refits informed by window outcomes"
    ),
    "permitted_daily_updates": {
        "ei_daily": (
            "bil.models.ei_2027_live strict_rolling: each origin refits only on games "
            "dated strictly before its cutoff under the ADR-0079 frozen config"
        ),
        "darko_dpm": (
            "bil.models.darko.live_2027: fit_dpm_as_of on possessions/box appearances "
            "strictly before the cutoff (fit_through strictly before as_of_date)"
        ),
        "epm_v2": (
            "bil.models.epm.v2_live_2027 (#677): per-origin snapshot as_of_date with "
            "per-rebuild input_digest; calendar-origin constraint pending PR #696 fix"
        ),
        "matched_minutes_vectors": (
            "#678 sealer: origin <= generated_at <= frozen_at <= origin+5min, "
            "strictly-earlier availability inputs only"
        ),
        "challenger": "no weight, calibration or feature refit during the window",
    },
    "configuration_change": "any config/identity change requires a fresh registration and fresh window",
}

PRIMARY_DECISION: dict[str, Any] = {
    "metric": PRIMARY_METRIC,
    "loss": "final margin RMSE (home minus away, overtime included)",
    "contract_floor_points": CONTRACT_FLOOR_POINTS,
    "min_relative_improvement": MIN_REL_IMPROVEMENT,
    "effective_required_reduction": "max(0.05 pt, 1% of that control's prospective RMSE) on the point estimate, vs each retained primary control",
    "interval": {
        "method": "paired Monday-Sunday Eastern week-cluster bootstrap, 95% percentile, wholly below zero",
        "draws": BOOTSTRAP_DRAWS,
        "seed": BOOTSTRAP_SEED,
    },
    "safeguards": {
        "max_win_log_loss_degradation_vs_each_control": MAX_WIN_LOGLOSS_DEGRADATION,
        "max_abs_mean_margin_error_points": MAX_ABS_MEAN_MARGIN_ERROR,
        "max_abs_home_win_probability_bias": MAX_ABS_HOME_WIN_BIAS,
        "calibration_bins": CALIBRATION_N_BINS,
        "margin_coverage_nominal_levels": list(MARGIN_COVERAGE_LEVELS),
        "predictive_quantiles_required": list(PREDICTIVE_QUANTILES),
        "calibration_alone_cannot_rescue_margin_claim": True,
    },
    "intersection_union_note": (
        "the challenger must pass against EVERY retained primary control; this is "
        "an intersection-union test whose size is bounded by the largest component "
        "size, so no multiplicity correction is required (rejection requires all "
        "component rejections; Berger intersection-union principle)"
    ),
}


class FreezeRefused(ValueError):
    """Freeze-time refusal: no manifest is written (fail closed)."""


# --- small numeric helpers ---------------------------------------------------------------

_SHA256_CHARS = frozenset("0123456789abcdef")


def _is_sha256(value: Any) -> bool:
    text = str(value or "")
    return len(text) == 64 and all(char in _SHA256_CHARS for char in text)


def _finite_positive(name: str, value: float) -> float:
    number = float(value)
    if not math.isfinite(number) or number <= 0.0:
        raise ValueError(f"{name} must be a positive finite number, got {value!r}")
    return number


def _z(probability: float) -> float:
    if not 0.0 < float(probability) < 1.0:
        raise ValueError(f"probability must lie in (0, 1), got {probability!r}")
    return float(NormalDist().inv_cdf(float(probability)))


def _phi(x: float) -> float:
    return float(NormalDist().cdf(float(x)))


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


# --- power derivations (decision 5) --------------------------------------------------------


def se_delta_rmse(sd_paired_sqerr: float, control_rmse: float, n_games: int) -> float:
    """SE of the paired delta-RMSE estimate: sd(d) / (2*RMSE*sqrt(n)) (#572 delta method)."""
    sd = _finite_positive("sd_paired_sqerr", sd_paired_sqerr)
    rmse = _finite_positive("control_rmse", control_rmse)
    if int(n_games) < 1:
        raise ValueError("n_games must be positive")
    return float(sd / (2.0 * rmse * math.sqrt(int(n_games))))


def gate_threshold(control_rmse: float, se: float) -> float:
    """Joint-gate threshold g = max(0.05, 1%*RMSE, z_0.975*SE) (#649 analytic gate)."""
    return float(
        max(CONTRACT_FLOOR_POINTS, MIN_REL_IMPROVEMENT * float(control_rmse), _z(0.975) * float(se))
    )


def power_ci_only(effect_points: float, se: float) -> float:
    """P(upper 95% bound < 0) at true reduction `effect_points` (CI-only planning power)."""
    s = _finite_positive("se", se)
    return float(_phi(float(effect_points) / s - _z(1.0 - ALPHA / 2.0)))


def power_joint_gate(effect_points: float, se: float, control_rmse: float) -> float:
    """P(pass BOTH the point gate and the interval gate) vs one control."""
    s = _finite_positive("se", se)
    g = gate_threshold(control_rmse, s)
    return float(_phi((float(effect_points) - g) / s))


def mde_ci_only(
    sd_paired_sqerr: float, control_rmse: float, n_games: int, *, power: float = POWER
) -> float:
    """Minimum detectable effect at `power` for the CI-only criterion."""
    se = se_delta_rmse(sd_paired_sqerr, control_rmse, n_games)
    return float((_z(1.0 - ALPHA / 2.0) + _z(float(power))) * se)


def mde_joint_gate(
    sd_paired_sqerr: float, control_rmse: float, n_games: int, *, power: float = POWER
) -> float:
    """Minimum detectable effect at `power` for the joint point+interval gate (one control)."""
    se = se_delta_rmse(sd_paired_sqerr, control_rmse, n_games)
    return float(gate_threshold(control_rmse, se) + _z(float(power)) * se)


def build_power_table(n_pinned: int | None) -> dict[str, Any]:
    """Margin-RMSE power for n=500 and (when known) the pinned window count.

    Both anchors are reported; the binding anchor is the larger-SD one. The
    required-games column reuses the imported #572 ``required_games`` (CI-only
    criterion) as a cross-check; joint-gate powers use the #649 gate form.
    """
    ns = [MIN_PAIRED_GAMES] + ([int(n_pinned)] if n_pinned else [])
    anchor_rows: list[dict[str, Any]] = []
    for anchor in POWER_ANCHORS:
        sd = float(anchor["sd_paired_sqerr_diff"])
        rmse = float(anchor["control_rmse"])
        per_n: list[dict[str, Any]] = []
        for n in ns:
            se = se_delta_rmse(sd, rmse, n)
            g = gate_threshold(rmse, se)
            effects: list[dict[str, Any]] = []
            for label, value in POWER_EFFECTS:
                effect = float(value) if value is not None else MIN_REL_IMPROVEMENT * rmse
                p_joint = power_joint_gate(effect, se, rmse)
                effects.append(
                    {
                        "effect_label": label,
                        "effect_points": effect,
                        "power_ci_only_one_control": power_ci_only(effect, se),
                        "power_joint_gate_one_control": p_joint,
                        "joint_union_lower_bound_k3": max(0.0, 1.0 - 3.0 * (1.0 - p_joint)),
                        "joint_independence_approx_k3": p_joint**3,
                    }
                )
            per_n.append(
                {
                    "n_games": n,
                    "se_delta_rmse": se,
                    "gate_g_points": g,
                    "mde80_ci_only_points": mde_ci_only(sd, rmse, n),
                    "mde80_joint_gate_points": mde_joint_gate(sd, rmse, n),
                    "required_games_ci_only_at_1pct": _required_games_572(
                        sd, rmse, MIN_REL_IMPROVEMENT * rmse
                    ),
                    "effects": effects,
                }
            )
        anchor_rows.append(
            {**anchor, "binding": anchor["anchor"] == BINDING_ANCHOR_NAME, "by_n": per_n}
        )
    binding_row = next(r for r in anchor_rows if r["binding"])
    binding_mdes = (
        [float(r["mde80_joint_gate_points"]) for r in binding_row["by_n"]] if binding_row else []
    )
    return {
        "method": (
            "#572 delta method on per-game squared-error differences: SE = "
            "sd(d)/(2*RMSE*sqrt(n)); CI-only power Phi(effect/SE - z_0.975); "
            "joint-gate power Phi((effect-g)/SE) with g=max(0.05, 1%*RMSE, "
            "z_0.975*SE); MDE80 inverts these at 80% power, alpha=0.05 two-sided"
        ),
        "alpha": ALPHA,
        "power_planning_standard": POWER,
        "anchors": anchor_rows,
        "binding_anchor": BINDING_ANCHOR_NAME,
        "binding_mde80_joint_gate_points_by_n": binding_mdes,
        "n_values": ns,
        "n_pinned_window": int(n_pinned) if n_pinned else None,
        "honesty_rule": HONESTY_RULE,
        "joint_multi_control_note": (
            "per-control joint-gate powers are reported with union-bound and "
            "independence approximations for k=3 retained controls; the binding "
            "(smallest) per-control power governs the intersection-union claim"
        ),
    }


def minutes_se_dev() -> float:
    """Planning SE of the #170 dev pooled MAE difference, from its CI width (n=26 games)."""
    lo, hi = MINUTES_DEV_ANCHOR["mae_ci95_game_dev"]
    width = float(hi) - float(lo)
    return float(width / (2.0 * _z(1.0 - ALPHA / 2.0)))


def minutes_se_at(n_games: int) -> float:
    """Game-cluster planning SE at a prospective game count (sqrt scaling from dev)."""
    if int(n_games) < 1:
        raise ValueError("n_games must be positive")
    return float(
        minutes_se_dev() * math.sqrt(int(MINUTES_DEV_ANCHOR["n_games_dev"]) / int(n_games))
    )


def build_minutes_power(n_pinned: int | None) -> dict[str, Any]:
    """Minutes-MAE secondary-claim power (derived from the on-disk #170 benchmark)."""
    ns = [MIN_PAIRED_GAMES] + ([int(n_pinned)] if n_pinned else [])
    by_n: list[dict[str, Any]] = []
    for n in ns:
        se = minutes_se_at(n)
        by_n.append(
            {
                "n_games": n,
                "se_mae_diff": se,
                "mde80_ci_only_min_per_game": float((_z(0.975) + _z(POWER)) * se),
                "effects": [
                    {
                        "effect_min_per_game": effect,
                        "power_ci_only": power_ci_only(effect, se),
                    }
                    for effect in MINUTES_EFFECTS_POINTS
                ],
            }
        )
    return {
        "anchor": dict(MINUTES_DEV_ANCHOR),
        "claim": {
            "status": "secondary_claim_registered_derived_game_cluster_planning",
            "denominator": (
                "enrolled-window games with both team receipts and an eligible "
                "baseline (intention-to-forecast per the #170 protocol); minutes "
                "MAE aggregated per team-game, then over matched games"
            ),
            "contrast": "availability-aware minutes (candidate) minus projected-minutes control",
            "threshold": (
                "95% Monday-week paired interval for the MAE difference wholly "
                "below zero (10,000 draws, seed 170 per the #170 protocol); "
                "secondary claim only, never gates the primary margin claim"
            ),
            "honesty_rule": HONESTY_RULE,
        },
        "by_n": by_n,
    }


def logloss_power_block() -> dict[str, Any]:
    """Win log loss is safeguard-only: no durable paired dev artifact was found."""
    return {
        "status": "safeguard_only_not_powered",
        "reason": (
            "no per-game paired log-loss output for #570/#571/#649 exists under "
            "ROOT/data/processed (searched 2026-12-15: no #570/#571/#649 per-game "
            "paired artifacts, no reference-v1 fixture copy); the #570 record "
            "publishes only the pooled delta-log-loss point estimate (+0.0069) "
            "without a paired interval, and the ephemeral /private/tmp fixture "
            "is not a durable ROOT artifact a registration can pin"
        ),
        "registered_treatment": (
            "win log loss remains a #572 safeguard (degradation <= 0.001 vs each "
            "retained control) with achieved interval width reported; it is not "
            "a powered claim and a non-significant degradation test is never "
            "read as proof of no degradation"
        ),
        "rejected_candidate": (
            "the #170 benchmark log-loss interval (n=26, EI availability-minutes "
            "contrast) measures a different contrast and is not used here"
        ),
    }


# --- gates: control floors, retention, intersection-union (decision 4) --------------------


def control_retention(coverage_by_arm: Mapping[str, int], denominator: int) -> dict[str, Any]:
    """Mechanical >=95% on-time-sealed floor per lean arm (decision 4)."""
    if int(denominator) < 1:
        raise ValueError("denominator must be positive")
    unknown = sorted(set(coverage_by_arm) - set(LEAN_ARMS))
    if unknown:
        raise ValueError(f"unknown lean arm(s) in coverage: {unknown}")
    rows: dict[str, Any] = {}
    retained: list[str] = []
    demoted: list[str] = []
    for arm in LEAN_ARMS:
        raw_n = coverage_by_arm.get(arm, 0)
        if isinstance(raw_n, bool) or int(raw_n) != raw_n:
            raise ValueError(f"{arm}: sealed count must be an integer, got {raw_n!r}")
        n = int(raw_n)
        if n < 0 or n > int(denominator):
            raise ValueError(f"{arm}: sealed count {n} outside [0, {denominator}]")
        fraction = n / int(denominator)
        primary = fraction >= CONTROL_FLOOR_FRACTION
        rows[arm] = {
            "arm": arm,
            "n_on_time_sealed": n,
            "denominator": int(denominator),
            "fraction": fraction,
            "floor": CONTROL_FLOOR_FRACTION,
            "primary": primary,
            "disposition": "primary" if primary else "diagnostic_demoted_below_floor",
        }
        (retained if primary else demoted).append(arm)
    return {
        "arms": rows,
        "retained_primary_controls": retained,
        "demoted_diagnostic_controls": demoted,
        "zero_primary_controls": not retained,
        "readiness": "no_claim_zero_primary_controls" if not retained else "controls_available",
        "matched_minutes_note": (
            "each retained arm's matched-minutes variant (#678 sealed vectors) is a "
            "secondary control scored alongside its primary forecast"
        ),
    }


def evaluate_gates(
    *,
    n_nonempty_weeks: int,
    n_paired_scored: int,
    denominator: int,
    coverage_by_arm: Mapping[str, int],
) -> dict[str, Any]:
    """All registered enrollment gates for the amended window (decisions 2 and 4).

    ``n_paired_scored`` must be consistent with the retained-primary coverage:
    the paired-and-scored intersection across retained arms cannot exceed the
    smallest retained arm's sealed count (decision 2 wording).
    """
    retention = control_retention(coverage_by_arm, denominator)
    if not (0 <= int(n_paired_scored) <= int(denominator)):
        raise ValueError("n_paired_scored outside [0, denominator]")
    retained = retention["retained_primary_controls"]
    if retained:
        cap = min(int(coverage_by_arm.get(arm, 0)) for arm in retained)
        if int(n_paired_scored) > cap:
            raise ValueError(
                f"n_paired_scored={n_paired_scored} exceeds smallest retained-arm "
                f"coverage {cap}; paired count must be the across-retained-arms intersection"
            )
    fraction = int(n_paired_scored) / int(denominator) if int(denominator) else 0.0
    gates = {
        "nonempty_weeks_ge_13": int(n_nonempty_weeks) >= MIN_NONEMPTY_WEEKS_V2,
        "paired_games_ge_500": int(n_paired_scored) >= MIN_PAIRED_GAMES,
        "paired_fraction_ge_95pct": fraction >= MIN_PAIRED_COVERAGE,
        "has_primary_control": not retention["zero_primary_controls"],
    }
    return {
        "n_nonempty_weeks": int(n_nonempty_weeks),
        "min_nonempty_weeks": MIN_NONEMPTY_WEEKS_V2,
        "n_paired_scored": int(n_paired_scored),
        "min_paired_games": MIN_PAIRED_GAMES,
        "denominator": int(denominator),
        "paired_fraction": fraction,
        "min_paired_fraction": MIN_PAIRED_COVERAGE,
        "control_retention": retention,
        "gates": gates,
        "all_gates_pass": all(gates.values()),
        "registered_outcome_if_not_significant": "inconclusive",
    }


def challenger_passes_all_controls(
    per_control: Mapping[str, bool], retained: Sequence[str] | None = None
) -> bool:
    """Intersection-union: pass only if EVERY retained primary control passes.

    When ``retained`` is supplied it must match the per-control keys exactly;
    a subset (caller omitted a retained control) fails closed.
    """
    if retained is not None:
        if not retained or set(per_control) != set(retained):
            return False
    elif not per_control:
        return False
    return all(bool(v) for v in per_control.values())


# --- closing-market diagnostic (decision 6) ------------------------------------------------


def _field_tokens(name: str) -> list[str]:
    """Normalize a field name: split camelCase, lowercase, keep alnum tokens."""
    spaced = "".join(
        f" {char}" if char.isupper() and index > 0 else char for index, char in enumerate(str(name))
    )
    tokens: list[str] = []
    current = ""
    for char in spaced.lower():
        if char.isalnum():
            current += char
        elif current:
            tokens.append(current)
            current = ""
    if current:
        tokens.append(current)
    return tokens


_MARKET_TOKEN_EQ = frozenset(
    {
        "spread",
        "moneyline",
        "ml",
        "odds",
        "line",
        "total",
        "vig",
        "price",
        "closing",
        "opening",
        "juice",
        "book",
        "espn",
        "overunder",
        "provider",
    }
)
_MARKET_SUBSTRINGS = (
    "spread",
    "moneyline",
    "odds",
    "closing",
    "opening",
    "juice",
    "vig",
    "espn",
    "overunder",
)
_SCHEMA_NORMALIZED = tuple("".join(_field_tokens(f)) for f in MARKET_SCHEMA_FIELDS)


def market_field_rejection(field_names: Sequence[str]) -> list[str]:
    """Names rejected after normalization (B6 hardening, review r1).

    Names are tokenized (camelCase split, lowercase, non-alphanumerics
    stripped) and rejected when any token is a market token, when the joined
    tokens contain a market substring or a normalized market-schema field
    name, or when the lowered name contains an imported #572 forbidden
    substring. This catches renamed variants such as ``homeSpread`` or
    ``home_spread_pts``. The #572 closed allowlist (``validate_features``)
    remains the primary barrier for forecast features; this helper is the
    defense-in-depth bar for arbitrary builder field names.
    """
    rejected: list[str] = []
    for name in field_names:
        text = str(name)
        lowered = text.lower()
        tokens = _field_tokens(text)
        joined = "".join(tokens)
        if (
            lowered in MARKET_SCHEMA_FIELDS
            or joined in _MARKET_TOKEN_EQ
            or any(token in _MARKET_TOKEN_EQ for token in tokens)
            or any(needle in joined for needle in _MARKET_SUBSTRINGS)
            or any(schema in joined for schema in _SCHEMA_NORMALIZED if schema)
            or any(needle in lowered for needle in FORBIDDEN_FEATURE_SUBSTRINGS)
        ):
            rejected.append(text)
    return rejected


def validate_no_market_fields(field_names: Sequence[str]) -> tuple[str, ...]:
    """Fail closed if any forecast/builder field name is a market field."""
    rejected = market_field_rejection(field_names)
    if rejected:
        raise ValueError(f"market fields are structurally barred from forecasts: {rejected}")
    return tuple(str(f) for f in field_names)


def market_margin_forecast(home_spread: float | None, spread_basis: str | None) -> float | None:
    """Closing-spread diagnostic margin forecast: predicted home margin = -home_spread.

    Only the ``details``-derived home spread (#489 store basis) is
    used; any other basis or a missing value is unavailable, never guessed.
    """
    if home_spread is None or spread_basis != "details":
        return None
    value = float(home_spread)
    return -value if math.isfinite(value) else None


def american_implied_prob(moneyline: float) -> float:
    """Implied probability from American odds (moneyline 0 is invalid)."""
    ml = float(moneyline)
    if not math.isfinite(ml) or ml == 0.0:
        raise ValueError(f"invalid American moneyline: {moneyline!r}")
    if ml < 0:
        return float((-ml) / (100.0 + (-ml)))
    return float(100.0 / (100.0 + ml))


def devig_home_prob(moneyline_home: float, moneyline_away: float) -> float:
    """De-vigged home win probability: normalized implied probabilities."""
    p_home = american_implied_prob(moneyline_home)
    p_away = american_implied_prob(moneyline_away)
    return float(p_home / (p_home + p_away))


def market_diagnostic_block() -> dict[str, Any]:
    return {
        "status": "eval_only_diagnostic_zero_decision_weight",
        "store": "#489 evaluation-only closing-line store (read-only)",
        "schema_fields": list(MARKET_SCHEMA_FIELDS),
        "schema_source": "#489 store parser row keys (schema inspected only)",
        "diagnostics": {
            "margin": "closing home spread -> margin RMSE (predicted home margin = -home_spread, details basis only)",
            "win": "de-vigged closing moneyline -> win log loss (normalized implied probabilities)",
        },
        "scoring_time": "after window close only; never available to any forecast or selection",
        "barred_from_features": True,
        "decision_weight": 0.0,
    }


# --- challenger verdict validation (decision 7) ---------------------------------------------
_VERDICT_KEYS = frozenset(
    {
        "dev_gate_passed",
        "core_config_sha256",
        "game_config_sha256",
        "ratings_sha256",
        "evidence_paths",
    }
)


def validate_challenger_verdict(payload: Any) -> dict[str, Any]:
    """Fail-closed validation of the #666/#667 challenger verdict JSON."""
    if not isinstance(payload, Mapping):
        raise ValueError("challenger verdict must be a JSON object")
    keys = set(str(k) for k in payload)
    if keys != _VERDICT_KEYS:
        raise ValueError(
            f"challenger verdict fields must be exactly {sorted(_VERDICT_KEYS)} (got {sorted(keys)})"
        )
    passed = payload["dev_gate_passed"]
    if not isinstance(passed, bool):
        raise ValueError("challenger verdict dev_gate_passed must be a boolean")
    normalized: dict[str, Any] = {"dev_gate_passed": passed}
    for field in ("core_config_sha256", "game_config_sha256", "ratings_sha256"):
        value = payload[field]
        if value is None:
            normalized[field] = None
        elif _is_sha256(value):
            normalized[field] = str(value)
        else:
            raise ValueError(
                f"challenger verdict {field} is not a SHA-256 digest or null: {value!r}"
            )
    paths = payload["evidence_paths"]
    if not isinstance(paths, list) or any(not isinstance(p, str) or not p for p in paths):
        raise ValueError("challenger verdict evidence_paths must be a list of nonempty strings")
    normalized["evidence_paths"] = list(paths)
    if passed:
        missing = [
            f
            for f in ("core_config_sha256", "game_config_sha256", "ratings_sha256")
            if normalized[f] is None
        ]
        if missing:
            raise ValueError(f"passed challenger verdict lacks required hashes: {missing}")
        if not normalized["evidence_paths"]:
            raise ValueError("passed challenger verdict lacks evidence_paths")
    return normalized


def scope_from_verdict(verdict: Mapping[str, Any] | None) -> str:
    if verdict is not None and verdict.get("dev_gate_passed") is True:
        return "challenger_vs_lean_controls"
    return "controls_only_diagnostic"


def epm_digest_classification(digest: str, *, final_digest: str | None = None) -> dict[str, Any]:
    """Classify a supplied epm_v2 digest; ``final`` only when it equals the
    digest recomputed from ``bil.models.epm.v2_live_2027`` (B4, review r1)."""
    if digest.startswith("PENDING-"):
        return {"kind": "placeholder", "final": False, "note": "placeholder digest; not enrollable"}
    if not _is_sha256(digest):
        raise ValueError(
            f"epm_v2 digest is neither a PENDING placeholder nor a SHA-256: {digest!r}"
        )
    if final_digest is not None and digest == final_digest:
        return {
            "kind": "final_registered_recomputed",
            "final": True,
            "note": "equals the method digest recomputed from bil.models.epm.v2_live_2027",
        }
    if digest == EPM_V2_DIGEST_697_CANDIDATE:
        return {
            "kind": "candidate_697_registered_adr0081",
            "final": False,
            "note": (
                "method digest from the #697 mandatory-pin producer, registered "
                "by ADR-0081; final only when it also equals the recomputed digest"
            ),
        }
    if digest == EPM_V2_DIGEST_696_CANDIDATE:
        return {
            "kind": "candidate_696_superseded_historical",
            "final": False,
            "note": (
                "historical #696 calendar-fix candidate 17443834..., superseded "
                "by the #697 digest registered in ADR-0081"
            ),
        }
    if digest == EPM_V2_DIGEST_679_CANDIDATE:
        return {
            "kind": "candidate_679_superseded_provisional",
            "final": False,
            "note": "provisional #679 method digest, superseded by the #696 calendar-fix candidate",
        }
    return {
        "kind": "other_sha256_unregistered_candidate",
        "final": False,
        "note": "64-hex digest supplied at freeze; not the recomputed final epm_v2 method digest",
    }


def _locate_spm_fit_sha256(roots: Sequence[Path]) -> str | None:
    for root in roots:
        for candidate in sorted((root / "data" / "processed").rglob("final_contiguous_fit.json")):
            if "issue-30-v2" in candidate.parts:
                return sha256_file(candidate)
    return None


def recompute_epm_final_digest(repo_root: Path | None = None) -> str | None:
    """Recompute the final epm_v2 method digest from the producer module (B4).

    Returns ``None`` (enrollable refused) when
    ``bil.models.epm.v2_live_2027`` is not importable on this branch or the
    recomputation inputs are unavailable (e.g. a repo root without data/). After #697 (ADR-0081) this path
    recomputes the registered digest ``20ff3594...`` from the producer module
    (validated against the published live-v4 manifest ``method_digest``).
    """
    try:
        import importlib

        live = importlib.import_module("bil.models.epm.v2_live_2027")
    except Exception:
        return None
    for attr in ("recompute_method_digest", "expected_method_digest", "final_method_digest"):
        fn = getattr(live, attr, None)
        if callable(fn):
            try:
                value = fn()
            except Exception:
                return None
            return str(value) if _is_sha256(value) else None
    try:
        root = repo_root if repo_root is not None else Path.cwd()
        frozen = live.config_hashes(live.check_freeze(root))
        spm_sha = _locate_spm_fit_sha256([root, Path(__file__).resolve().parents[3]])
        if spm_sha is None:
            return None
        value = live.method_digest(
            season=live.LIVE_SEASON,
            spm_fit_sha256=spm_sha,
            frozen_configuration_sha256=frozen["epm_v2"],
            frozen_v1_replay_sha256=frozen["epm_v1_replay"],
        )
    except Exception:
        return None
    return str(value) if _is_sha256(value) else None


# --- enrollment-eve re-pin validation (B3, review r1) ------------------------------------

REPIN_PIN_KIND = "enrollment_eve"
REPIN_EARLIEST = datetime(2026, 12, 29, tzinfo=ET)


def _parse_aware_dt(value: Any, label: str) -> datetime:
    parsed = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise FreezeRefused(f"{label} must be timezone-aware: {value!r}")
    return parsed


def validate_repin_record(
    record: Mapping[str, Any],
    *,
    baseline_pin_sha256: str | None,
    baseline_signed_at: datetime | None,
    first_tip: datetime,
) -> dict[str, Any]:
    """Pure re-pin rules (B3): kind, eve window, receipt ordering, baseline differ.

    The RFC3161 crypto verification itself happens in the CLI loader, which
    sets ``receipt_verified``; this function judges the recorded fields so
    both freeze and verify re-derive the same rules.
    """
    if record.get("pin_kind") != REPIN_PIN_KIND:
        raise FreezeRefused(
            f"re-pin pin_kind must be {REPIN_PIN_KIND!r}, got {record.get('pin_kind')!r}"
        )
    pinned_at = _parse_aware_dt(record.get("pinned_at_utc"), "re-pin pinned_at_utc")
    signed_at = _parse_aware_dt(record.get("signed_at"), "re-pin signed_at")
    if record.get("receipt_verified") is not True:
        raise FreezeRefused("re-pin RFC3161 receipt is not verified")
    if baseline_signed_at is None:
        raise FreezeRefused("baseline pin signed_at unknown; cannot order re-pin receipt")
    if not (REPIN_EARLIEST <= pinned_at < first_tip):
        raise FreezeRefused(
            f"re-pin pinned_at {pinned_at.isoformat()} outside "
            f"[{REPIN_EARLIEST.date().isoformat()} ET, first tip)"
        )
    if not (baseline_signed_at < signed_at < first_tip):
        raise FreezeRefused(
            "re-pin signed_at must be after the baseline pin signed_at and before the first tip"
        )
    if signed_at < pinned_at - timedelta(hours=1):
        raise FreezeRefused("re-pin signed_at precedes pinned_at by more than 1h skew")
    pin_sha = record.get("pin_sha256")
    if not _is_sha256(pin_sha):
        raise FreezeRefused(f"re-pin pin_sha256 is not a SHA-256: {pin_sha!r}")
    if pin_sha == baseline_pin_sha256 or pin_sha == DENOMINATOR_PIN_2026_12_14_SHA256:
        raise FreezeRefused("re-pin pin hash must differ from the 2026-12-14 baseline pin")
    if not _is_sha256(record.get("schedule_sha256")):
        raise FreezeRefused("re-pin schedule_sha256 is not a SHA-256")
    if int(record.get("window_count", 0) or 0) < 1:
        raise FreezeRefused("re-pin window_count must be positive")
    return {
        "pin_kind": REPIN_PIN_KIND,
        "pinned_at_utc": pinned_at.astimezone(UTC).isoformat(),
        "signed_at": signed_at.astimezone(UTC).isoformat(),
        "tsa_id": record.get("tsa_id"),
        "receipt_verified": True,
        "pin_sha256": str(pin_sha),
        "schedule_sha256": str(record["schedule_sha256"]),
        "window_count": int(record["window_count"]),
        "nonempty_weeks": int(record.get("nonempty_weeks", WINDOW_WEEKS)),
        "first_tip": first_tip.astimezone(ET).isoformat(),
    }


# --- schedule rows: window filter, weeks, diff (decisions 1-2) -------------------------------


def _row_date(value: Any) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def _row_start(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, str) and not value.strip():
        return None
    parsed = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=ET)
    return parsed


def monday_of(day: date) -> date:
    return day - timedelta(days=day.weekday())


def window_games(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Regular-season (prefix 002) games with ET game_date inside the window."""
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in rows:
        game_id = str(row["game_id"])
        if not game_id.startswith("002"):
            continue
        day = _row_date(row["game_date"])
        if not (WINDOW_START <= day <= WINDOW_END):
            continue
        if game_id in seen:
            raise ValueError(f"duplicate window game_id: {game_id}")
        seen.add(game_id)
        start = _row_start(row.get("start_time"))
        out.append(
            {
                "game_id": game_id,
                "game_date": day.isoformat(),
                "start_time": start.isoformat() if start else None,
                "start_time_et": start.astimezone(ET).isoformat() if start else None,
                "home_team_id": str(row.get("home_team_id", "")),
                "away_team_id": str(row.get("away_team_id", "")),
                "neutral_site": bool(row.get("neutral_site", False)),
            }
        )
    out.sort(key=lambda r: (r["game_date"], r["game_id"]))
    return out


def nonempty_week_count(rows: Sequence[Mapping[str, Any]]) -> int:
    return len({monday_of(_row_date(r["game_date"])) for r in window_games(rows)})


def first_window_tip(rows: Sequence[Mapping[str, Any]]) -> datetime:
    """Earliest start_time among window games (fail closed if none carry a tip)."""
    tips = [
        t for t in (_row_start(r.get("start_time")) for r in window_games(rows)) if t is not None
    ]
    if not tips:
        raise ValueError("no window game carries a start_time; first enrolled tip undefined")
    return min(tips)


_DIFF_FIELDS = ("game_date", "start_time", "home_team_id", "away_team_id", "neutral_site")


def diff_schedules(
    old_rows: Sequence[Mapping[str, Any]], new_rows: Sequence[Mapping[str, Any]]
) -> dict[str, Any]:
    """Window-denominator diff between two schedule snapshots (pure)."""
    old = {r["game_id"]: r for r in window_games(old_rows)}
    new = {r["game_id"]: r for r in window_games(new_rows)}
    changed: list[dict[str, Any]] = []
    for game_id in sorted(set(old) & set(new)):
        fields = {
            f: [old[game_id][f], new[game_id][f]]
            for f in _DIFF_FIELDS
            if old[game_id][f] != new[game_id][f]
        }
        if fields:
            changed.append({"game_id": game_id, "fields": fields})
    return {
        "old_window_count": len(old),
        "new_window_count": len(new),
        "only_in_old": sorted(set(old) - set(new)),
        "only_in_new": sorted(set(new) - set(old)),
        "changed": changed,
        "window_identical": set(old) == set(new) and not changed,
    }


# --- freeze manifest builder / verifier (decision 8) -------------------------------------------


def build_freeze_manifest(
    *,
    now: datetime,
    epm_v2_digest: str,
    epm_final_digest: str | None = None,
    denominator: Mapping[str, Any],
    baseline_denominator: Mapping[str, Any] | None = None,
    repin_record: Mapping[str, Any] | None = None,
    first_tip: datetime,
    challenger_verdict: Mapping[str, Any] | None = None,
    verdict_file_sha256: str | None = None,
    module_sha256: str,
    allow_missing_repin: bool = False,
) -> dict[str, Any]:
    """Assemble the unsealed v2 freeze manifest (pure; fail-closed refusals raise).

    Enrollable status requires ALL of: a validated enrollment-eve re-pin
    record (`validate_repin_record`), an epm digest equal to the final digest
    recomputed from `bil.models.epm.v2_live_2027` (`epm_final_digest`; None
    when that module is unavailable on the branch -> refused), no
    `--allow-missing-repin`, and (CLI-side) a real RFC3161 receipt.
    """
    if now.tzinfo is None or now.utcoffset() is None:
        raise FreezeRefused("freeze clock must be timezone-aware")
    if first_tip.tzinfo is None or first_tip.utcoffset() is None:
        raise FreezeRefused("first enrolled tip must be timezone-aware")
    if now >= first_tip:
        raise FreezeRefused(
            f"freeze refused: now ({now.isoformat()}) >= first enrolled tip ({first_tip.isoformat()})"
        )
    if not _is_sha256(module_sha256):
        raise ValueError("module_sha256 must be a SHA-256 digest")
    validate_features(ALLOWED_FEATURES)  # imported #572 allowlist must itself validate
    classification = epm_digest_classification(epm_v2_digest, final_digest=epm_final_digest)
    baseline_signed_at: datetime | None = None
    if baseline_denominator is not None and baseline_denominator.get("signed_at"):
        baseline_signed_at = _parse_aware_dt(
            baseline_denominator["signed_at"], "baseline signed_at"
        )
    if allow_missing_repin:
        repin_block: dict[str, Any] = {
            "present": repin_record is not None,
            "validated": False,
            "record": dict(repin_record) if repin_record is not None else None,
        }
    else:
        if repin_record is None:
            raise FreezeRefused(
                "freeze refused: enrollment-eve re-pin missing (supply --repin-dir, or "
                "--allow-missing-repin for a dry-run-only manifest)"
            )
        normalized_repin = validate_repin_record(
            repin_record,
            baseline_pin_sha256=(
                str(baseline_denominator["pin_sha256"]) if baseline_denominator else None
            ),
            baseline_signed_at=baseline_signed_at,
            first_tip=first_tip,
        )
        if _parse_aware_dt(normalized_repin["signed_at"], "re-pin signed_at") > now:
            raise FreezeRefused(
                "freeze refused: re-pin signed_at is after the freeze created_at "
                "(chronology inversion)"
            )
        if classification["final"] is not True:
            raise FreezeRefused(
                "freeze refused: epm_v2 digest is not the final digest recomputed from "
                "bil.models.epm.v2_live_2027 (classification "
                f"{classification['kind']}); enrollment requires the final digest "
                "(candidate/placeholder/unregistered digests are dry-run only)"
            )
        repin_block = {"present": True, "validated": True, "record": normalized_repin}
    verdict = (
        validate_challenger_verdict(challenger_verdict) if challenger_verdict is not None else None
    )
    if (
        verdict is not None
        and verdict_file_sha256 is not None
        and not _is_sha256(verdict_file_sha256)
    ):
        raise ValueError("verdict_file_sha256 must be a SHA-256 digest or null")
    scope = scope_from_verdict(verdict)
    if verdict is None and verdict_file_sha256 is not None:
        raise ValueError("verdict_file_sha256 supplied without a challenger verdict")
    status = "dry_run_not_enrollable" if allow_missing_repin else "enrollable"
    n_window = int(denominator["window_count"])
    weeks_in_pin = int(denominator.get("nonempty_weeks", WINDOW_WEEKS))
    overlap_days = (
        min(WINDOW_END, date(2027, 1, 15)) - max(WINDOW_START, date(2027, 1, 1))
    ).days + 1
    controls: dict[str, Any] = {}
    for arm in LEAN_ARMS:
        if arm == "epm_v2":
            controls[arm] = {
                **LEAN_IDENTITIES[arm],
                "digest_supplied_at_freeze": epm_v2_digest,
                "digest_classification": classification,
            }
        else:
            controls[arm] = dict(LEAN_IDENTITIES[arm])
    return {
        "version": VERSION,
        "issue": ISSUE,
        "evidence_label": EVIDENCE_LABEL,
        "status": status,
        "scope": scope,
        "created_at_utc": now.astimezone(UTC).isoformat(),
        "first_enrolled_tip": first_tip.astimezone(ET).isoformat(),
        "window": {
            "start": WINDOW_START.isoformat(),
            "end": WINDOW_END.isoformat(),
            "weeks": WINDOW_WEEKS,
            "regular_season_prefix": "002",
            "stopping": "fixed at window end; no early stop, no extension, no interim outcome looks",
        },
        "gates": {
            "min_nonempty_weeks": MIN_NONEMPTY_WEEKS_V2,
            "min_paired_games": MIN_PAIRED_GAMES,
            "min_paired_fraction_of_repinned_denominator": MIN_PAIRED_COVERAGE,
            "control_floor_fraction": CONTROL_FLOOR_FRACTION,
            "amends": "#572 >=20 weeks amended to >=13 because 15 weeks remain",
        },
        "primary": PRIMARY_DECISION,
        "controls": {
            "lean_arms": list(LEAN_ARMS),
            "identities": controls,
            "primary_rule": (
                "each lean arm forecast through the same frozen game layer is a primary "
                "control while at/above the 95% on-time sealed floor; below the floor "
                "it is demoted to diagnostic mechanically; zero retained primary "
                "controls -> readiness no-claim"
            ),
            "matched_minutes_secondary": (
                "each arm's matched-minutes variant (#678 sealed vectors) is a "
                "secondary control; #170/#544 keeps its own protocol"
            ),
        },
        "power": build_power_table(n_window),
        "minutes_secondary": build_minutes_power(n_window),
        "log_loss": logloss_power_block(),
        "market_diagnostic": market_diagnostic_block(),
        "features": {
            "allowlist": list(ALLOWED_FEATURES),
            "forbidden_substrings": list(FORBIDDEN_FEATURE_SUBSTRINGS),
            "market_schema_fields_barred": list(MARKET_SCHEMA_FIELDS),
            "note": "forecast builders reject market/closing/outcome field names (imported #572 list)",
        },
        "denominator": {
            "effective": dict(denominator),
            "baseline_2026_12_14_pin": dict(baseline_denominator) if baseline_denominator else None,
            "repin_present": repin_record is not None,
            "repin": repin_block,
            "corrections_v2": list(SCHEDULE_CORRECTIONS_V2),
            "corrections_base_572": list(SCHEDULE_CORRECTIONS_BASE_572),
            "corrections_amendment_note": (
                "#572 correction 3 (postponed/cancelled leaving the window stays in "
                "the denominator) is amended by corrections_v2 rule 1 per lead "
                "decision #680; #572 text is imported verbatim above and untouched"
            ),
        },
        "disclosure": {
            "last_inspected_game_date": LAST_INSPECTED_GAME_DATE,
            "overlap_44": {**OVERLAP_44, "overlap_days": overlap_days},
            "separate_trials_untouched": [
                "#44 through 2027-01-15",
                "#55/#170 availability-minutes protocol",
            ],
        },
        "challenger": {
            "present": verdict is not None,
            "verdict_file_sha256": verdict_file_sha256,
            "verdict": verdict,
            "scope": scope,
            "schema": CHALLENGER_VERDICT_SCHEMA,
        },
        "retraining_policy": RETRAINING_POLICY,
        "module": {"path": "src/bil/evaluation/m12_preregistration_v2.py", "sha256": module_sha256},
        "weeks_in_denominator_pin": weeks_in_pin,
    }


def seal_freeze_manifest(manifest: Mapping[str, Any]) -> dict[str, Any]:
    sealed = {str(k): v for k, v in manifest.items() if k != "manifest_sha256"}
    sealed["manifest_sha256"] = records_digest(sealed)
    return sealed


def _approx_equal(actual: Any, expected: Any, *, tol: float = 1e-9) -> bool:
    if isinstance(expected, float) or isinstance(actual, float):
        try:
            return math.isclose(float(actual), float(expected), rel_tol=tol, abs_tol=tol)
        except (TypeError, ValueError):
            return False
    if isinstance(expected, Mapping) and isinstance(actual, Mapping):
        return set(actual) == set(expected) and all(
            _approx_equal(actual[k], expected[k], tol=tol) for k in expected
        )
    if isinstance(expected, list) and isinstance(actual, list):
        return len(actual) == len(expected) and all(
            _approx_equal(a, e, tol=tol) for a, e in zip(actual, expected, strict=True)
        )
    return bool(actual == expected)


def verify_freeze_manifest(
    manifest: Mapping[str, Any],
    *,
    current_module_sha256: str | None = None,
    effective_denominator: Mapping[str, Any] | None = None,
    baseline_denominator: Mapping[str, Any] | None = None,
    epm_final_digest: str | None = None,
    tsa_signed_at: Any = None,
    tsa_id: str | None = None,
    expected_verdict_file_sha256: str | None = None,
    disk_repin_record: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Offline re-verification by full rebuild-and-compare (B1/B2/B5, review r1).

    B7 (review r2): for an enrollable manifest the expected re-pin record is
    rebuilt from the caller-supplied DISK-loaded record
    (`disk_repin_record`, crypto-verified by the CLI loader), never trusted
    from the manifest's self-recorded copy; omitting it fails closed. The
    chronology chain baseline.signed_at < repin.signed_at <= created_at <
    first tip is enforced.

    The expected manifest is rebuilt from the module's registered constants
    plus the disk-loaded denominator summaries supplied by the caller and
    compared field-by-field with the recorded payload; any drift (resealed
    or not) fails. Denominator summaries are REQUIRED (fail closed when not
    supplied) so pin/schedule SHAs and the window count anchor to disk, not
    to the manifest's own claims. When a TSA signed time is supplied it must
    satisfy created_at <= signed_at <= created_at+24h and signed_at < first
    enrolled tip; an enrollable manifest without a verified TSA time fails.
    """
    payload = {str(k): v for k, v in manifest.items()}
    stored = payload.pop("manifest_sha256", None)
    if stored is None or records_digest(payload) != stored:
        raise ValueError("freeze manifest differs from its canonical digest")
    if payload.get("version") != VERSION or payload.get("issue") != ISSUE:
        raise ValueError("freeze manifest version/issue differ from registered constants")
    if effective_denominator is None:
        raise ValueError(
            "verify requires the disk-loaded effective denominator summary "
            "(pin/schedule SHAs and window count anchor to disk, not the manifest)"
        )
    status = payload.get("status")
    if status not in ("enrollable", "dry_run_not_enrollable"):
        raise ValueError(f"freeze manifest carries unknown status {status!r}")
    created_at = _parse_aware_dt(payload.get("created_at_utc"), "manifest created_at_utc")
    recorded_denominator = payload.get("denominator", {})
    recorded_repin = recorded_denominator.get("repin", {})
    recorded_repin_record = (
        recorded_repin.get("record") if isinstance(recorded_repin, Mapping) else None
    )
    if status == "enrollable" and disk_repin_record is None:
        raise ValueError(
            "enrollable manifest requires the disk-loaded re-pin record "
            "(--repin-dir); refusing to trust the manifest's recorded re-pin (B7)"
        )
    repin_record = (
        dict(disk_repin_record) if disk_repin_record is not None else recorded_repin_record
    )
    first_tip_raw = effective_denominator.get("first_tip") or payload.get("first_enrolled_tip")
    first_tip = _parse_aware_dt(first_tip_raw, "first enrolled tip")
    epm_supplied = (
        payload.get("controls", {})
        .get("identities", {})
        .get("epm_v2", {})
        .get("digest_supplied_at_freeze")
    )
    if not isinstance(epm_supplied, str) or not epm_supplied:
        raise ValueError("freeze manifest lacks the supplied epm_v2 digest")
    challenger = payload.get("challenger", {})
    recorded_verdict = challenger.get("verdict")
    recorded_verdict_sha = challenger.get("verdict_file_sha256")
    recorded_module_sha = payload.get("module", {}).get("sha256")
    if not _is_sha256(recorded_module_sha):
        raise ValueError("freeze manifest module sha256 is not a SHA-256 digest")
    if current_module_sha256 is not None and recorded_module_sha != current_module_sha256:
        raise ValueError("freeze manifest module sha256 differs from the current module file")
    if recorded_verdict is not None:
        if expected_verdict_file_sha256 is None:
            raise ValueError(
                "challenger verdict present but its file SHA-256 was not supplied to verify"
            )
        if expected_verdict_file_sha256 != recorded_verdict_sha:
            raise ValueError(
                "freeze manifest verdict_file_sha256 differs from the supplied verdict file"
            )
    elif expected_verdict_file_sha256 is not None:
        raise ValueError("verdict file SHA-256 supplied but the manifest carries no verdict")
    if status == "enrollable":
        repin_signed = _parse_aware_dt((repin_record or {}).get("signed_at"), "re-pin signed_at")
        baseline_signed_raw = (baseline_denominator or {}).get("signed_at")
        if baseline_signed_raw is None:
            raise ValueError("baseline signed_at not supplied; cannot order re-pin receipt (B7)")
        baseline_signed = _parse_aware_dt(baseline_signed_raw, "baseline signed_at")
        if not (baseline_signed < repin_signed <= created_at < first_tip):
            raise ValueError(
                "chronology violated: require baseline.signed_at < repin.signed_at "
                "<= created_at < first tip (B7)"
            )
    expected = build_freeze_manifest(
        now=created_at,
        epm_v2_digest=epm_supplied,
        epm_final_digest=epm_final_digest,
        denominator=effective_denominator,
        baseline_denominator=baseline_denominator,
        repin_record=dict(repin_record) if isinstance(repin_record, Mapping) else None,
        first_tip=first_tip,
        challenger_verdict=dict(recorded_verdict)
        if isinstance(recorded_verdict, Mapping)
        else None,
        verdict_file_sha256=recorded_verdict_sha,
        module_sha256=str(recorded_module_sha),
        allow_missing_repin=status == "dry_run_not_enrollable",
    )
    if not _approx_equal(payload, expected):
        differing = sorted(
            key
            for key in set(payload) | set(expected)
            if not _approx_equal(payload.get(key), expected.get(key))
        )
        raise ValueError(f"freeze manifest differs from rebuilt expected manifest at {differing}")
    if status == "enrollable" and tsa_signed_at is None:
        raise ValueError("enrollable manifest without a verified RFC3161 signed_at; refusing")
    if tsa_signed_at is not None:
        signed_at = _parse_aware_dt(tsa_signed_at, "TSA signed_at")
        if not (created_at <= signed_at <= created_at + timedelta(hours=24)):
            raise ValueError("TSA signed_at outside [created_at, created_at+24h]")
        if not signed_at < first_tip:
            raise ValueError("TSA signed_at is not before the first enrolled tip")
    return {
        "status": status,
        "scope": payload.get("scope"),
        "manifest_sha256": stored,
        "n_window": int(effective_denominator["window_count"]),
        "tsa_id": tsa_id,
        "tsa_signed_at": (
            _parse_aware_dt(tsa_signed_at, "TSA signed_at").astimezone(UTC).isoformat()
            if tsa_signed_at is not None
            else None
        ),
    }


# --- IO helpers (exclusive-create, outside repo) -------------------------------------------


def _is_repo_root(path: Path) -> bool:
    return (path / "pyproject.toml").is_file() and (path / "src" / "bil").is_dir()


def _output_repo_roots(resolved: Path) -> tuple[Path, ...]:
    roots: list[Path] = []
    module_file = Path(__file__).resolve()
    candidates: list[Path] = []
    if len(module_file.parents) > 3 and module_file.parents[2].name == "src":
        candidates.append(module_file.parents[3])
    candidates.append(Path.cwd().resolve())
    candidates.extend(resolved.parents)
    for candidate in candidates:
        if _is_repo_root(candidate) and candidate not in roots:
            roots.append(candidate)
    return tuple(roots)


def require_outside_repo(path: Path) -> Path:
    resolved = path.resolve()
    if any(resolved.is_relative_to(root) for root in _output_repo_roots(resolved)):
        raise ValueError(f"output must be outside the repository: {resolved}")
    return resolved


def write_json_exclusive(path: Path, payload: Mapping[str, Any]) -> Path:
    resolved = require_outside_repo(path)
    if resolved.exists():
        raise ValueError(f"refusing to overwrite existing output: {resolved}")
    resolved.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, indent=2, sort_keys=True) + "\n"
    try:
        with resolved.open("x", encoding="utf-8") as handle:
            handle.write(text)
    except FileExistsError:
        raise ValueError(f"refusing to overwrite existing output: {resolved}") from None
    return resolved


# --- schedule / pin loading (real-data paths only, inside CLI functions) ---------------------


def load_schedule_rows(schedule_path: Path) -> list[dict[str, Any]]:
    import duckdb

    with duckdb.connect() as connection:
        rows = connection.execute(
            "SELECT game_id, game_date, start_time, home_team_id, away_team_id, neutral_site "
            "FROM read_parquet(?) ORDER BY game_date, game_id",
            [str(schedule_path)],
        ).fetchall()
    return [
        {
            "game_id": str(r[0]),
            "game_date": r[1],
            "start_time": r[2],
            "home_team_id": str(r[3]),
            "away_team_id": str(r[4]),
            "neutral_site": bool(r[5]),
        }
        for r in rows
    ]


def _verified_pin_signed_at(directory: Path) -> tuple[datetime | None, str | None]:
    """Verify pin.tsr over pin.json offline; cross-check pin.receipt.json.

    Returns (signed_at, tsa_id), or (None, None) when no receipt exists. A
    present-but-invalid receipt raises (fail closed).
    """
    pin = directory / "pin.json"
    tsr = directory / "pin.tsr"
    if not pin.is_file() or not tsr.is_file():
        return None, None
    from bil.evaluation.rfc3161_receipts import verify_receipt

    signed_at, tsa_id = verify_receipt(tsr, pin)
    receipt_path = directory / "pin.receipt.json"
    if receipt_path.is_file():
        data = json.loads(receipt_path.read_text(encoding="utf-8"))
        # Repin receipts use target_sha256; the 2026-12-14 baseline uses pin_sha256.
        recorded_pin_sha = data.get("target_sha256") or data.get("pin_sha256")
        if recorded_pin_sha != sha256_file(pin):
            raise ValueError("pin receipt pin hash does not match pin.json")
        if data.get("tsa_id") != tsa_id:
            raise ValueError("pin receipt tsa_id does not match the verified receipt")
        recorded_signed = data.get("signed_at")
        if (
            recorded_signed is None
            or abs((_parse_aware_dt(recorded_signed, "pin signed_at") - signed_at).total_seconds())
            > 2
        ):
            raise ValueError("pin receipt signed_at does not match the verified receipt")
    return signed_at, tsa_id


def summarize_denominator(
    schedule_path: Path, pin_path: Path | None, *, label: str, pin_kind: str
) -> dict[str, Any]:
    """Window count / weeks / first tip for a schedule parquet + optional pin."""
    rows = load_schedule_rows(schedule_path)
    games = window_games(rows)
    pin_sha: str | None = None
    signed_at: datetime | None = None
    tsa_id: str | None = None
    if pin_path is not None:
        pin = json.loads(pin_path.read_text(encoding="utf-8"))
        pin_sha = sha256_file(pin_path)
        files = pin.get("files", {}) if isinstance(pin, Mapping) else {}
        pinned = files.get("schedule.parquet") if isinstance(files, Mapping) else None
        if pinned and pinned != sha256_file(schedule_path):
            raise ValueError(f"schedule sha256 {sha256_file(schedule_path)} != pin {pinned}")
        signed_at, tsa_id = _verified_pin_signed_at(pin_path.parent)
    return {
        "label": label,
        "pin_kind": pin_kind,
        "pin_sha256": pin_sha,
        "schedule_sha256": sha256_file(schedule_path),
        "window_count": len(games),
        "nonempty_weeks": len({monday_of(_row_date(g["game_date"])) for g in games}),
        "first_tip": first_window_tip(rows).astimezone(ET).isoformat(),
        "signed_at": signed_at.astimezone(UTC).isoformat() if signed_at else None,
        "tsa_id": tsa_id,
    }


def _load_pin_dir(directory: Path, *, label: str, pin_kind: str) -> tuple[dict[str, Any], datetime]:
    schedule = directory / "schedule.parquet"
    pin = directory / "pin.json"
    if not schedule.is_file():
        raise FileNotFoundError(f"denominator dir lacks schedule.parquet: {directory}")
    summary = summarize_denominator(
        schedule, pin if pin.is_file() else None, label=label, pin_kind=pin_kind
    )
    return summary, datetime.fromisoformat(summary["first_tip"])


def _load_repin_dir(directory: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    """Load and crypto-validate an enrollment-eve re-pin directory (B3).

    Requires pin.json with pin_kind='enrollment_eve', listed file SHAs
    matching the copied files, a verifiable RFC3161 receipt over pin.json,
    and a matching pin.receipt.json sidecar. Date/ordering rules are judged
    purely by ``validate_repin_record`` inside the builder/verifier.
    """
    pin_path = directory / "pin.json"
    if not pin_path.is_file():
        raise FreezeRefused(f"re-pin dir lacks pin.json: {directory}")
    pin = json.loads(pin_path.read_text(encoding="utf-8"))
    if not isinstance(pin, Mapping) or pin.get("pin_kind") != REPIN_PIN_KIND:
        raise FreezeRefused(
            f"re-pin pin_kind must be {REPIN_PIN_KIND!r}, got "
            f"{pin.get('pin_kind') if isinstance(pin, Mapping) else type(pin).__name__!r}"
        )
    files = pin.get("files", {})
    if not isinstance(files, Mapping) or "schedule.parquet" not in files:
        raise FreezeRefused("re-pin pin.json lacks files.schedule.parquet")
    for name, pinned_sha in files.items():
        copied = directory / str(name)
        if not copied.is_file():
            raise FreezeRefused(f"re-pin dir lacks listed file {name}: {directory}")
        if sha256_file(copied) != pinned_sha:
            raise FreezeRefused(f"re-pin file {name} sha256 differs from its pin")
    if not (directory / "pin.receipt.json").is_file():
        raise FreezeRefused("re-pin dir lacks pin.receipt.json sidecar")
    signed_at, tsa_id = _verified_pin_signed_at(directory)
    if signed_at is None:
        raise FreezeRefused("re-pin RFC3161 receipt missing or unverifiable")
    summary, _tip = _load_pin_dir(directory, label="enrollment_eve_repin", pin_kind=REPIN_PIN_KIND)
    record = {
        "pin_kind": REPIN_PIN_KIND,
        "pinned_at_utc": pin.get("pinned_at_utc"),
        "signed_at": signed_at.astimezone(UTC).isoformat(),
        "tsa_id": tsa_id,
        "receipt_verified": True,
        "pin_sha256": sha256_file(pin_path),
        "schedule_sha256": summary["schedule_sha256"],
        "window_count": summary["window_count"],
        "nonempty_weeks": summary["nonempty_weeks"],
        "first_tip": summary["first_tip"],
    }
    return summary, record


# --- subcommand implementations -------------------------------------------------------------


def _cmd_power(args: argparse.Namespace) -> int:
    n_pinned: int | None = None
    pin_sha: str | None = None
    if args.schedule is not None:
        summary = summarize_denominator(
            args.schedule, args.pin, label="power_schedule", pin_kind="power_input"
        )
        n_pinned = int(summary["window_count"])
        pin_sha = summary["pin_sha256"]
    payload: dict[str, Any] = {
        "version": VERSION,
        "issue": ISSUE,
        "power_margin_rmse": build_power_table(n_pinned),
        "power_minutes": build_minutes_power(n_pinned),
        "log_loss": logloss_power_block(),
        "denominator_pin_sha256": pin_sha,
        "schedule_sha256": sha256_file(args.schedule) if args.schedule else None,
    }
    out = write_json_exclusive(args.out_dir / "power.json", payload)
    binding = next(a for a in payload["power_margin_rmse"]["anchors"] if a["binding"])
    print(
        json.dumps(
            {
                "written": str(out),
                "power_sha256": sha256_file(out),
                "n_pinned_window": n_pinned,
                "binding_anchor": BINDING_ANCHOR_NAME,
                "binding_by_n": binding["by_n"] if binding["binding"] else None,
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0


def _tsa_sidecar(
    out_dir: Path, target: Path, *, no_tsa: bool, receipt_name: str, extra: Mapping[str, Any]
) -> dict[str, Any]:
    """Timestamp `target` (unless --no-tsa) and write the receipt sidecar exclusive."""
    record: dict[str, Any] = {
        "target_file": target.name,
        "target_sha256": sha256_file(target),
        **dict(extra),
    }
    if no_tsa:
        record.update(
            {
                "tsa_id": None,
                "signed_at": None,
                "attempts": [],
                "note": "timestamp skipped (--no-tsa)",
            }
        )
    else:
        from bil.evaluation.rfc3161_receipts import timestamp_with_fallback

        signed_at, tsa_id, attempts = timestamp_with_fallback(out_dir, target)
        record.update(
            {
                "tsa_id": tsa_id,
                "signed_at": signed_at.astimezone(UTC).isoformat(),
                "attempts": attempts,
            }
        )
    write_json_exclusive(out_dir / receipt_name, record)
    return record


def _cmd_repin(args: argparse.Namespace) -> int:
    source_dir: Path = args.source_dir
    schedule_src = source_dir / "schedule.parquet"
    if not schedule_src.is_file():
        raise FileNotFoundError(f"source dir lacks schedule.parquet: {source_dir}")
    # N4: validate source files against the source pin when one is present.
    source_pin_path = source_dir / "pin.json"
    if source_pin_path.is_file():
        source_pin = json.loads(source_pin_path.read_text(encoding="utf-8"))
        source_files = source_pin.get("files", {}) if isinstance(source_pin, Mapping) else {}
        if isinstance(source_files, Mapping):
            for name, pinned_sha in source_files.items():
                src_file = source_dir / str(name)
                if not src_file.is_file() or sha256_file(src_file) != pinned_sha:
                    raise ValueError(
                        f"source file {name} differs from its source pin; refusing re-pin"
                    )
    out_dir = require_outside_repo(args.out_dir)
    if out_dir.exists():
        raise ValueError(f"refusing to overwrite existing re-pin dir: {out_dir}")
    out_dir.mkdir(parents=True)
    copied: dict[str, str] = {}
    for name in ("schedule.parquet", "team_seasons.parquet", "manifest.json"):
        src = source_dir / name
        if src.is_file() or name == "schedule.parquet":
            shutil.copyfile(src, out_dir / name)
            copied[name] = sha256_file(out_dir / name)
    rows = load_schedule_rows(out_dir / "schedule.parquet")
    games = window_games(rows)
    regular = [r for r in rows if str(r["game_id"]).startswith("002")]
    last_regular: date | None = max(_row_date(r["game_date"]) for r in regular) if regular else None
    pin: dict[str, Any] = {
        "version": "schedule-denominator-v1",
        "pin_kind": REPIN_PIN_KIND,
        "purpose": "#680 enrollment-eve re-pin (same procedure as the 2026-12-14 pin)",
        "pinned_at_utc": datetime.now(UTC).isoformat(),
        "source_dir": source_dir.name,
        "files": copied,
        "counts": {
            "regular_total": len(regular),
            "window_count": len(games),
            "window_nonempty_weeks": len({monday_of(_row_date(g["game_date"])) for g in games}),
            "last_regular_date": last_regular.isoformat() if last_regular else None,
        },
        "window": {"start": WINDOW_START.isoformat(), "end": WINDOW_END.isoformat()},
        "rule": (
            "denominator = regular-season rows (prefix 002) with game date in the "
            "registered window, under the #680 v2 correction rules"
        ),
    }
    # pin.json must exist before timestamping; write exclusive-create directly.
    pin_path = out_dir / "pin.json"
    with pin_path.open("x", encoding="utf-8") as handle:
        handle.write(json.dumps(pin, indent=2, sort_keys=True) + "\n")
    _tsa_sidecar(out_dir, pin_path, no_tsa=args.no_tsa, receipt_name="pin.receipt.json", extra={})
    print(
        json.dumps(
            {
                "repin_dir": str(out_dir),
                "pin_sha256": sha256_file(pin_path),
                "window_count": len(games),
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0


def _cmd_check_denominator(args: argparse.Namespace) -> int:
    old_rows = load_schedule_rows(args.old_dir / "schedule.parquet")
    new_rows = load_schedule_rows(args.new_dir / "schedule.parquet")
    result: dict[str, Any] = {
        "version": VERSION,
        "old_dir": str(args.old_dir),
        "new_dir": str(args.new_dir),
        "diff": diff_schedules(old_rows, new_rows),
    }
    if args.out is not None:
        result["written"] = str(write_json_exclusive(args.out, result))
    print(json.dumps(result, indent=2, sort_keys=True, default=str))
    return 0


def _cmd_freeze(args: argparse.Namespace) -> int:
    if args.now and not args.allow_missing_repin:
        raise FreezeRefused(
            "--now is allowed only for dry-run/test freezes (--allow-missing-repin); "
            "an enrollable freeze uses the system UTC clock"
        )
    now = _parse_aware_dt(args.now, "--now") if args.now else datetime.now(UTC)
    baseline, _base_tip = _load_pin_dir(
        args.denominator_dir, label="schedule-denominator-v1/2026-12-14", pin_kind="baseline_pin"
    )
    effective = baseline
    repin_record: dict[str, Any] | None = None
    if args.repin_dir is not None:
        effective, repin_record = _load_repin_dir(args.repin_dir)
    first_tip = _parse_aware_dt(effective["first_tip"], "first enrolled tip")
    module_path = Path(__file__).resolve()
    repo_root = module_path.parents[3] if module_path.parents[2].name == "src" else None
    epm_final = recompute_epm_final_digest(repo_root)
    verdict: dict[str, Any] | None = None
    verdict_sha: str | None = None
    if args.challenger_verdict is not None:
        verdict = dict(json.loads(args.challenger_verdict.read_text(encoding="utf-8")))
        verdict_sha = sha256_file(args.challenger_verdict)
    manifest = build_freeze_manifest(
        now=now,
        epm_v2_digest=args.epm_v2_digest,
        epm_final_digest=epm_final,
        denominator=effective,
        baseline_denominator=baseline,
        repin_record=repin_record,
        first_tip=first_tip,
        challenger_verdict=verdict,
        verdict_file_sha256=verdict_sha,
        module_sha256=sha256_file(Path(__file__)),
        allow_missing_repin=args.allow_missing_repin,
    )
    sealed = seal_freeze_manifest(manifest)
    if sealed["status"] == "enrollable" and args.no_tsa:
        raise FreezeRefused(
            "--no-tsa cannot produce an enrollable manifest; enrollable requires an RFC3161 receipt"
        )
    out_dir = require_outside_repo(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = out_dir / "manifest.json"
    if manifest_path.exists():
        raise FreezeRefused(f"refusing to overwrite existing manifest: {manifest_path}")
    with manifest_path.open("x", encoding="utf-8") as handle:
        handle.write(json.dumps(sealed, indent=2, sort_keys=True) + "\n")
    # Note (N4): if timestamping fails here, an unreceipted manifest.json remains
    # in out_dir and exclusive-create refuses reuse; remove the dir manually to retry.
    record = _tsa_sidecar(
        out_dir,
        manifest_path,
        no_tsa=args.no_tsa,
        receipt_name="freeze-receipt.json",
        extra={
            "manifest_sha256": sealed["manifest_sha256"],
            "status": sealed["status"],
            "scope": sealed["scope"],
            "module_sha256": sealed["module"]["sha256"],
        },
    )
    print(
        json.dumps(
            {
                "manifest": str(manifest_path),
                "manifest_file_sha256": sha256_file(manifest_path),
                "manifest_sha256": sealed["manifest_sha256"],
                "status": sealed["status"],
                "scope": sealed["scope"],
                "tsa_id": record["tsa_id"],
                "signed_at": record["signed_at"],
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0


def _cmd_verify(args: argparse.Namespace) -> int:
    """Fail-closed verify (B1): receipt required, sidecar cross-checked, pins from disk."""
    manifest_path: Path = args.manifest
    if not manifest_path.is_file():
        raise FileNotFoundError(f"manifest not found: {manifest_path}")
    receipt_path: Path = (
        args.receipt if args.receipt is not None else manifest_path.with_name("manifest.tsr")
    )
    if args.receipt is not None and not receipt_path.is_file():
        raise FileNotFoundError(f"--receipt path does not exist: {receipt_path}")
    if not receipt_path.is_file():
        raise ValueError(f"missing RFC3161 receipt (expected {receipt_path}); refusing to verify")
    manifest = dict(json.loads(manifest_path.read_text(encoding="utf-8")))
    if manifest.get("status") == "enrollable" and args.repin_dir is None:
        raise ValueError(
            "--repin-dir is REQUIRED to verify an enrollable manifest (B7); "
            "the recorded re-pin record is never trusted"
        )
    from bil.evaluation.rfc3161_receipts import verify_receipt

    signed_at, tsa_id = verify_receipt(receipt_path, manifest_path)
    receipt_json_path = manifest_path.with_name("freeze-receipt.json")
    if not receipt_json_path.is_file():
        raise ValueError(f"missing freeze-receipt.json beside the manifest ({receipt_json_path})")
    sidecar = json.loads(receipt_json_path.read_text(encoding="utf-8"))
    if not isinstance(sidecar, Mapping):
        raise ValueError("freeze-receipt.json is not a JSON object")
    checks: dict[str, Any] = {
        "target_file": sidecar.get("target_file") == "manifest.json",
        "target_sha256": sidecar.get("target_sha256") == sha256_file(manifest_path),
        "manifest_sha256": sidecar.get("manifest_sha256") == manifest.get("manifest_sha256"),
        "status": sidecar.get("status") == manifest.get("status"),
        "scope": sidecar.get("scope") == manifest.get("scope"),
        "module_sha256": sidecar.get("module_sha256") == manifest.get("module", {}).get("sha256"),
        "tsa_id": sidecar.get("tsa_id") == tsa_id,
        "signed_at": sidecar.get("signed_at") is not None
        and abs(
            (_parse_aware_dt(sidecar["signed_at"], "receipt signed_at") - signed_at).total_seconds()
        )
        <= 2,
    }
    failed = sorted(k for k, ok in checks.items() if ok is not True)
    if failed:
        raise ValueError(f"freeze-receipt.json cross-check failed at {failed}")
    baseline, _base_tip = _load_pin_dir(
        args.denominator_dir, label="schedule-denominator-v1/2026-12-14", pin_kind="baseline_pin"
    )
    effective = baseline
    disk_repin_record: dict[str, Any] | None = None
    if args.repin_dir is not None:
        effective, disk_repin_record = _load_repin_dir(args.repin_dir)
    module_path = Path(__file__).resolve()
    repo_root = module_path.parents[3] if module_path.parents[2].name == "src" else None
    epm_final = recompute_epm_final_digest(repo_root)
    verdict_sha = sha256_file(args.challenger_verdict) if args.challenger_verdict else None
    result = verify_freeze_manifest(
        manifest,
        current_module_sha256=sha256_file(Path(__file__)),
        effective_denominator=effective,
        baseline_denominator=baseline,
        epm_final_digest=epm_final,
        tsa_signed_at=signed_at,
        tsa_id=tsa_id,
        expected_verdict_file_sha256=verdict_sha,
        disk_repin_record=disk_repin_record,
    )
    print(
        json.dumps(
            {
                **result,
                "receipt": {
                    "checked": True,
                    "tsa_id": tsa_id,
                    "signed_at": signed_at.astimezone(UTC).isoformat(),
                    "sidecar_checks": checks,
                },
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p_power = sub.add_parser("power", help="derive power tables (exclusive-create power.json)")
    p_power.add_argument("--schedule", type=Path, default=None)
    p_power.add_argument("--pin", type=Path, default=None)
    p_power.add_argument("--out-dir", type=Path, required=True)
    p_power.set_defaults(func=_cmd_power)

    p_repin = sub.add_parser("repin", help="enrollment-eve schedule re-pin (copy+hash+RFC3161)")
    p_repin.add_argument("--source-dir", type=Path, required=True)
    p_repin.add_argument("--out-dir", type=Path, required=True)
    p_repin.add_argument("--no-tsa", action="store_true", help="skip RFC3161 (tests only)")
    p_repin.set_defaults(func=_cmd_repin)

    p_check = sub.add_parser("check-denominator", help="diff re-pin vs baseline denominator")
    p_check.add_argument("--old-dir", type=Path, required=True)
    p_check.add_argument("--new-dir", type=Path, required=True)
    p_check.add_argument("--out", type=Path, default=None)
    p_check.set_defaults(func=_cmd_check_denominator)

    p_freeze = sub.add_parser("freeze", help="write the sealed preregistration manifest")
    p_freeze.add_argument("--denominator-dir", type=Path, required=True)
    p_freeze.add_argument("--repin-dir", type=Path, default=None)
    p_freeze.add_argument(
        "--epm-v2-digest", type=str, required=True, help="no default; NOT FINAL until #696"
    )
    p_freeze.add_argument("--challenger-verdict", type=Path, default=None)
    p_freeze.add_argument("--out-dir", type=Path, required=True)
    p_freeze.add_argument("--allow-missing-repin", action="store_true")
    p_freeze.add_argument("--no-tsa", action="store_true", help="skip RFC3161 (tests only)")
    p_freeze.add_argument(
        "--now",
        type=str,
        default=None,
        help="aware ISO clock override (dry-run/tests only; enrollable freeze uses system UTC)",
    )
    p_freeze.set_defaults(func=_cmd_freeze)

    p_verify = sub.add_parser("verify", help="re-derive a freeze manifest offline (fail-closed)")
    p_verify.add_argument("--manifest", type=Path, required=True)
    p_verify.add_argument("--denominator-dir", type=Path, required=True)
    p_verify.add_argument("--repin-dir", type=Path, default=None)
    p_verify.add_argument("--challenger-verdict", type=Path, default=None)
    p_verify.add_argument("--receipt", type=Path, default=None)
    p_verify.set_defaults(func=_cmd_verify)

    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (FreezeRefused, ValueError, FileNotFoundError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
