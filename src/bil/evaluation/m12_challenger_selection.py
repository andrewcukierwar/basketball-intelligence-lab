"""Select one integrated challenger or retain the incumbent (#648, M12 step M).

Question: can one combination earn a future trial after isolating gains from
player ratings, minutes, team state and calibration?  A closed study or a
better component score is insufficient.

Design (frozen in this module before any sealed run):

* **STEP 0 first.**  The four direct prerequisites (#639 D, #642 G, #643 H,
  #644 I) are consumed from their *sealed* evidence JSONs (SHA-256 pinned
  below, verified at load, fail-closed).  Their dev pooled deltas vs the
  matched controls are extracted from the stored arm scores/contrasts (not
  copied from prose) and the STEP-0 verdicts are re-asserted before any
  selection: #639 retains ``b2b_control`` (no primary candidate passes the
  margin gate), #642 makes no portable claim, #643 retains ``none`` (every
  ARC placement is harmful), #644 withholds its candidate (``pure39`` is
  retained).  #637 supplies the same earlier-only ``prior_only_team`` +
  ``b2b_control`` controls on both dev origins (2021-22, 2022-23); #639's
  fresh panel numbers are cross-checked against #637 to <=1e-9.
* **Selection.**  Dev selection is strictly earlier-only (<2023-07-01,
  fail-closed): a configuration is *earned* only if it carries an eligible
  margin-RMSE vintage, beats **both** dated controls in **both** dev folds
  (point estimate), has pooled week-CI upper bounds < 0 vs both controls,
  is Holm-rejected pooled vs both controls (declared #639 primary family:
  10 candidates x 2 controls per scope, alpha 0.05), passes the <=2%
  safety-slice harm bound, >=95% paired coverage and >=20 pooled weeks
  (roadmap rule 2, implemented by the imported #639 ``evaluate_margin_gate``).
  Earned configurations are ranked by pooled primary margin RMSE across the
  two dev origins, ties broken by lower complexity then lower cost.
  A combination may only contain blocks with positive dev evidence isolated
  per that hierarchy; blocks with no margin-RMSE vintage on the #637 panel
  (#642 possession MSE, #643 possession MSE, #644 minutes MAE + downstream
  diagnostic) can never be combined by arithmetic on their native metrics.
  If nothing is earned the result is **no candidate** -- a combination of
  null/harmful blocks is never fabricated.
* **Scope.**  J-L (#645-647) and transfer from E (#640) are separate later
  cycles.  #640's winner is recorded as context only and never enters this
  selection (roadmap: "No direct substitution from E enters the first M
  decision").  Historical vintages that cannot be recovered for a block
  exclude that block (recorded), never block the negative result.
* **Freeze-then-score.**  Selection produces a freeze manifest (canonical
  content hash).  The sealed evidence run verifies the *committed* manifest
  (content hash + candidate identity + freeze timestamp not after the
  exposed-scoring start) **before** the exposed scorer is invoked; a
  mismatch fails closed and exposed scoring never runs.  Optimisation on
  exposed results is impossible by construction: the scorer receives only
  the verified manifest hash and has no selection input.
* **Exposed veto (post-selection stress only, labelled).**  Gold 2023-24
  and Gold 2024-25 separately and pooled, then Silver 2025-26 separately.
  The original full ten-arm (#536 ``ensemble_all_projected``) is scored from
  the pinned fixture.  The matched-minutes full ten-arm has **no eligible
  full-season vintage** (the fixture stores own-projected predictions and
  oracle actual-minutes arms, never a ten-arm ensemble rebuilt on a
  challenger's minutes; #638 wired the variant on a sampled day only), so
  it is withheld and recorded.  Historical veto rule: for each full ten-arm
  control require a strictly negative candidate-minus-control margin RMSE
  point estimate in **each** Gold season, pooled Gold **and** Silver; a tie
  or loss anywhere vetoes; a missing mandatory control, <95% paired
  coverage or <20 nonempty weeks in any panel is insufficient evidence.
  Both outcomes stop advancement.  Promotion thresholds (roadmap rule 4)
  apply only to a separately approved untouched cohort after the #649
  readiness review and are quoted, never claimed, here.

CLI (evidence refuses overwrite, exclusive-create, output outside repo)::

    python -m bil.evaluation.m12_challenger_selection --freeze-output /tmp/.../manifest.json \\
        --evidence-637 ... --evidence-639 ... --evidence-642 ... \\
        --evidence-643 ... --evidence-644 ... --evidence-640 ...
    python -m bil.evaluation.m12_challenger_selection --output /tmp/.../evidence.json \\
        --manifest docs/research/m12-challenger-selection-issue-648-manifest.json \\
        --fixture /private/tmp/bil570/reference-v1 --evidence-637 ... (all evidences)
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import resource
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, TypeVar

import numpy as np
from numpy.typing import ArrayLike

from bil.evaluation.m12_ensemble_teamform import (
    DIAGNOSTIC_CANDIDATES,
    PRIMARY_CANDIDATES,
    evaluate_margin_gate,
)
from bil.evaluation.m12_panels import (
    B2B_CONTROL,
    BOOTSTRAP_DRAWS,
    BOOTSTRAP_SEED,
    CONTROL_ARMS,
    DEV_CUTOFF,
    DEV_FOLDS,
    MIN_COVERAGE,
    MIN_WEEKS,
    PRIOR_ONLY,
    monday_ord,
)

VERSION = "m12-challenger-selection-issue-648-v1"
EVIDENCE_LABEL = "retrospective_replay_development_plus_exposed_postselection_stress_only"

# Sealed predecessor evidence pins (verified at load; drift fails closed).
EXPECTED_EVIDENCE_SHA256: dict[str, str] = {
    "issue637": "de9d00e56cc2e6b476878fa4dc05ee9d0d1c9b9da561f89acdf41e22d020733d",
    "issue639": "8544fb9974a38adc84da8caffc243fd7f3e058d50df7018c8cdd3915c7e845c4",
    "issue642": "affbaa5d2b113c18bd9293364021ed2258e6dd6c339ee25f011c6eac6985f210",
    "issue643": "c9a3528ba30dba8b16a99add14dfa5e4541f41b3e426a4d78bf536073f4b2a64",
    "issue644": "1e4c60d4aceef3b12181627ee0b599d7f682d6cf73c5774ed0c5c9b407977b28",
    "issue640_context": "6b1114e1dc8dedcc00c46554ced39c2bdc38ebcec71296d45e9460f69765ccb9",
}
EXPECTED_FIXTURE_MANIFEST_SHA256 = (
    "bc9e053b4feab5c4b55dd72c74a9a9fa3621d181a55382a679ff65bbb520fb3f"
)
DEV_FOLD_KEYS: tuple[str, ...] = tuple(str(f) for f in DEV_FOLDS)
VETO_PANELS: tuple[str, ...] = (
    "gold_2023_24",
    "gold_2024_25",
    "gold_pooled",
    "silver_2025_26",
)
ORIGINAL_TEN_ARM = "original_ten_arm"
MATCHED_MINUTES_TEN_ARM = "matched_minutes_ten_arm"

# Roadmap decision rules quoted verbatim (docs/research/post-m12-roadmap.md,
# "Decision rules" 3-4).  Quoted for the record; never claimed as met here.
HISTORICAL_VETO_RULE = (
    "For each full ten-arm control, require a strictly negative "
    "candidate-minus-control margin RMSE point estimate in each Gold season, "
    "pooled Gold and Silver. A tie or loss anywhere vetoes the candidate. "
    "A missing mandatory control, <95% paired schedule coverage or <20 "
    "nonempty weeks in any of those panels means insufficient evidence. "
    "Both outcomes stop advancement. Report intervals, calibration and "
    "safety slices. No tuning, replacement or superiority claim follows "
    "from these inspected games."
)
PROMOTION_RULE = (
    "Only an untouched prospective test after N and separate authorization "
    "can justify a game replacement. Against the full ten-arm incumbent and "
    "its matched-minutes version separately require a reduction "
    ">=max(0.05 points, 1% of control margin RMSE), upper 95% paired week "
    "bound <0, >=95% paired and verifiably scored schedule coverage, >=20 "
    "nonempty weeks, the preregistered sample and no >2% relative loss "
    "increase on a required safety slice. Limit win log-loss degradation "
    "to 0.001, absolute mean margin error to 1 point and absolute home-win "
    "probability bias to 0.02. Require independent reproduction."
)
MATCHED_MINUTES_WITHHELD_REASON = (
    "no eligible full-season vintage: the #536 fixture stores the ten-arm "
    "ensemble on its own projected minutes (ensemble_all_projected) and "
    "oracle actual-minutes per-arm predictions, never a full ten-arm "
    "ensemble rebuilt on a challenger's minutes vector; #638 proved the "
    "wiring on a sampled day only (live producers 0/10 blocked). With no "
    "candidate there is also no challenger minutes vector to match."
)
# Declared complexity ordering for #639 primary candidates (fitted-parameter
# count ascending, declared here before selection; tie-break only).
COMPLEXITY_639: dict[str, int] = {
    "stack_equalcal_elig": 1,
    "stack_ols_elig": 2,
    "stack_ridge_elig": 3,
    "stack_simplex_elig": 4,
    "corr_ridge_on_ridge_stack": 5,
    "corr_spline_on_ridge_stack": 6,
    "corr_boosted_on_ridge_stack": 7,
    "teamform_state_on_b2b": 8,
    "teamform_state_on_ridge_stack": 9,
    "raw_teamdaily_on_ridge_stack": 10,
}

T = TypeVar("T")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _canonical_sha256(obj: Any) -> str:
    payload = json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _peak_mb() -> float | None:
    try:
        return float(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss) / 2**20
    except (ValueError, OSError):
        return None


def assert_before_dev_cutoff(day: date, label: str) -> None:
    """Fail closed on any dev tuning/selection information on/after the cutoff."""
    if day >= DEV_CUTOFF:
        raise ValueError(f"{label} dated {day.isoformat()} is not before DEV_CUTOFF {DEV_CUTOFF}")


def _dig(obj: Mapping[str, Any], *keys: str) -> Any:
    cur: Any = obj
    for key in keys:
        if not isinstance(cur, Mapping) or key not in cur:
            raise ValueError(f"evidence path missing: {'/'.join(keys)} (at {key!r})")
        cur = cur[key]
    return cur


def _float(value: Any) -> float:
    return float(value)


def _bool(value: Any) -> bool:
    return bool(value)


def _str(value: Any) -> str:
    return str(value)


# --- dev configurations and the earned-block hierarchy --------------------------


@dataclass
class DevConfig:
    """One dev-fold margin configuration on the shared #637 controls."""

    name: str
    blocks: tuple[str, ...]
    pooled_rmse: float
    fold_deltas_vs_both: Mapping[str, Mapping[str, float]]
    pooled_week_upper_vs_both: Mapping[str, float | None]
    pooled_holm_reject_vs_both: Mapping[str, bool]
    max_slice_rel_harm_vs_b2b: float | None
    coverage_min: float
    n_weeks_pooled: int
    complexity_rank: int
    cost_seconds: float | None = None
    ancestry_eligible: bool = True
    margin_vintage: bool = True
    tuning_through: date | None = None


def earned_assessment(cfg: DevConfig) -> dict[str, Any]:
    """Roadmap rule-2 earned test (via the imported #639 margin gate)."""
    if cfg.tuning_through is not None:
        assert_before_dev_cutoff(cfg.tuning_through, f"{cfg.name} tuning_through")
    reasons: list[str] = []
    folds_complete = set(cfg.fold_deltas_vs_both) == set(DEV_FOLD_KEYS) and all(
        set(per_ctrl) == set(CONTROL_ARMS) for per_ctrl in cfg.fold_deltas_vs_both.values()
    )
    if not folds_complete:
        reasons.append("missing_fold_or_control_deltas_both_origins_required")
    if set(cfg.pooled_week_upper_vs_both) != set(CONTROL_ARMS):
        reasons.append("missing_pooled_contrast_vs_both_controls")
    if not cfg.ancestry_eligible:
        reasons.append("ancestry_not_eligible_diagnostic_only")
    if not cfg.margin_vintage:
        reasons.append("no_margin_rmse_vintage_on_shared_dev_panel")
    if folds_complete and set(cfg.pooled_week_upper_vs_both) == set(CONTROL_ARMS):
        gate = evaluate_margin_gate(
            fold_deltas_vs_both=cfg.fold_deltas_vs_both,
            pooled_week_upper_vs_both=cfg.pooled_week_upper_vs_both,
            pooled_holm_reject_vs_both=cfg.pooled_holm_reject_vs_both,
            max_slice_rel_harm_vs_b2b=cfg.max_slice_rel_harm_vs_b2b,
            coverage_vs_both_min=cfg.coverage_min,
            n_weeks_pooled=cfg.n_weeks_pooled,
        )
        reasons.extend(str(r) for r in gate["reasons"])
    return {"earned": not reasons, "reasons": reasons}


def select_challenger(configs: Sequence[DevConfig]) -> DevConfig | None:
    """Earned configs only; pooled RMSE, then complexity, then cost, then name."""
    earned = [c for c in configs if earned_assessment(c)["earned"]]
    if not earned:
        return None
    return min(
        earned,
        key=lambda c: (
            c.pooled_rmse,
            c.complexity_rank,
            c.cost_seconds if c.cost_seconds is not None else math.inf,
            c.name,
        ),
    )


def combination_assessment(
    earned_blocks: Sequence[str], margin_vintage_blocks: Sequence[str]
) -> dict[str, Any]:
    """A combination may only include earned blocks with a margin vintage."""
    earned = tuple(earned_blocks)
    available = tuple(b for b in earned if b in margin_vintage_blocks)
    withheld = tuple(b for b in earned if b not in margin_vintage_blocks)
    if not earned:
        return {
            "combination": None,
            "reason": "no_earned_blocks_no_combination_fabricated",
            "leave_one_out": [],
        }
    if not available:
        return {
            "combination": None,
            "reason": "earned_blocks_without_margin_vintage_withheld",
            "withheld_blocks": list(withheld),
            "leave_one_out": [],
        }
    return {
        "combination": list(available),
        "reason": "combination_of_earned_blocks_with_margin_vintages_only",
        "withheld_blocks": list(withheld),
        "leave_one_out": [
            {"removed_block": b, "remaining_blocks": [x for x in available if x != b]}
            for b in available
        ],
    }


# --- STEP-0 extraction from sealed predecessor evidence -------------------------


def extract_637_controls(ev637: Mapping[str, Any], ev639: Mapping[str, Any]) -> dict[str, Any]:
    """#637 pooled/fold control RMSEs, cross-checked against #639's fresh panel."""
    committed = _dig(ev639, "step0_reproduction_637_570", "committed_pooled_rmse")
    fresh_pooled = _dig(ev639, "scores", "pooled", "arms")
    out: dict[str, Any] = {"controls": {}, "max_abs_diff_vs_639": 0.0}
    for fold in DEV_FOLD_KEYS:
        fold_arms = _dig(ev637, "scores", "folds", fold, "arms")
        for ctrl in CONTROL_ARMS:
            rmse637 = _float(_dig(fold_arms, ctrl, "rmse"))
            rmse639 = _float(_dig(ev639, "scores", "folds", fold, "arms", ctrl, "rmse"))
            diff = abs(rmse637 - rmse639)
            out["max_abs_diff_vs_639"] = max(float(out["max_abs_diff_vs_639"]), diff)
            if diff > 1e-9:
                raise ValueError(f"#637/#639 fold {ctrl} drift {diff} > 1e-9")
            cell = out["controls"].setdefault(ctrl, {})
            cell[fold] = rmse637
    for ctrl in CONTROL_ARMS:
        rmse637 = _float(_dig(ev637, "scores", "pooled", "arms", ctrl, "rmse"))
        for source, value in (
            ("639_committed", _float(_dig(committed, ctrl))),
            ("639_fresh_pooled", _float(_dig(fresh_pooled, ctrl, "rmse"))),
        ):
            diff = abs(rmse637 - value)
            out["max_abs_diff_vs_639"] = max(float(out["max_abs_diff_vs_639"]), diff)
            if diff > 1e-9:
                raise ValueError(f"#637 pooled {ctrl} vs {source} drift {diff} > 1e-9")
        out["controls"][ctrl]["pooled"] = rmse637
    out["same_earlier_only_controls_both_origins"] = True
    out["contrast_b2b_minus_prior_pooled"] = float(
        out["controls"][B2B_CONTROL]["pooled"] - out["controls"][PRIOR_ONLY]["pooled"]
    )
    return out


def build_639_configs(ev639: Mapping[str, Any]) -> list[DevConfig]:
    pooled = _dig(ev639, "scores", "pooled")
    gates = _dig(ev639, "scores", "margin_gates_primary")

    def _config(cand: str, *, eligible: bool, contrasts_key: str, holm: bool) -> DevConfig:
        fold_deltas: dict[str, dict[str, float]] = {}
        for fold in DEV_FOLD_KEYS:
            contrasts = _dig(ev639, "scores", "folds", fold, contrasts_key)
            fold_deltas[fold] = {
                ctrl: _float(_dig(contrasts, f"{cand}_minus_{ctrl}", "week", "delta_rmse"))
                for ctrl in CONTROL_ARMS
            }
        pooled_contrasts = _dig(pooled, contrasts_key)
        upper: dict[str, float | None] = {}
        for ctrl in CONTROL_ARMS:
            ci = _dig(pooled_contrasts, f"{cand}_minus_{ctrl}", "week", "ci95")
            upper[ctrl] = _float(ci[1]) if ci is not None else None
        holm_reject: dict[str, bool] = {}
        for ctrl in CONTROL_ARMS:
            if holm:
                holm_reject[ctrl] = _bool(
                    _dig(pooled, "holm_week_primary", f"{cand}_minus_{ctrl}", "reject05")
                )
            else:
                holm_reject[ctrl] = False
        slice_harm: float | None = None
        if cand in gates:
            slice_harm = _float(_dig(gates, cand, "slice_max_rel_harm_vs_b2b"))
        arm = _dig(pooled, "arms", cand)
        return DevConfig(
            name=cand,
            blocks=("D",),
            pooled_rmse=_float(_dig(arm, "rmse")),
            fold_deltas_vs_both=fold_deltas,
            pooled_week_upper_vs_both=upper,
            pooled_holm_reject_vs_both=holm_reject,
            max_slice_rel_harm_vs_b2b=slice_harm,
            coverage_min=_float(_dig(arm, "coverage")),
            n_weeks_pooled=int(_dig(pooled, "n_weeks")),
            complexity_rank=COMPLEXITY_639.get(cand, 50),
            cost_seconds=None,
            ancestry_eligible=eligible,
            margin_vintage=True,
        )

    configs = [
        _config(c, eligible=True, contrasts_key="contrasts_primary", holm=True)
        for c in PRIMARY_CANDIDATES
    ]
    # STEP-0 reproduction: recomputed gate verdicts must equal the sealed ones.
    for cfg in configs:
        sealed_passes = _bool(_dig(gates, cfg.name, "passes_margin_gate"))
        if earned_assessment(cfg)["earned"] != sealed_passes:
            raise ValueError(f"#639 margin-gate reproduction drift for {cfg.name}")
    configs.extend(
        _config(c, eligible=False, contrasts_key="contrasts_diagnostic", holm=False)
        for c in DIAGNOSTIC_CANDIDATES
    )
    return configs


def extract_639_summary(ev639: Mapping[str, Any], configs: Sequence[DevConfig]) -> dict[str, Any]:
    pooled = _dig(ev639, "scores", "pooled")
    primary = {c.name: c for c in configs if c.name in PRIMARY_CANDIDATES}
    rows: dict[str, Any] = {}
    for name, cfg in primary.items():
        contra = _dig(pooled, "contrasts_primary", f"{name}_minus_{B2B_CONTROL}", "week")
        assessment = earned_assessment(cfg)
        arm = _dig(pooled, "arms", name)
        rows[name] = {
            "pooled_rmse": cfg.pooled_rmse,
            "n_scored_pooled": int(arm["n_scored"]),
            "coverage_pooled": _float(arm["coverage"]),
            "n_fallback_pooled": int(arm["n_fallback"]),
            "pooled_delta_vs_b2b": _float(contra["delta_rmse"]),
            "pooled_week_ci95_vs_b2b": contra["ci95"],
            "pooled_delta_vs_prior_only": _float(
                _dig(
                    pooled, "contrasts_primary", f"{name}_minus_{PRIOR_ONLY}", "week", "delta_rmse"
                )
            ),
            "fold_deltas_vs_both": {f: dict(v) for f, v in cfg.fold_deltas_vs_both.items()},
            "earned": assessment["earned"],
            "reasons": assessment["reasons"],
        }
    best_name = min(primary, key=lambda n: primary[n].pooled_rmse)
    return {
        "candidates": rows,
        "n_primary_passing_margin_gate": sum(1 for r in rows.values() if r["earned"]),
        "retained_comparator": _str(_dig(ev639, "verdict", "retained_comparator_if_none_passes")),
        "best_eligible_by_pooled_rmse": {
            "name": best_name,
            "pooled_rmse": primary[best_name].pooled_rmse,
            "pooled_delta_vs_b2b": rows[best_name]["pooled_delta_vs_b2b"],
            "earned": rows[best_name]["earned"],
        },
        "holm_scope": {
            "family_size_per_scope": int(_dig(pooled, "holm_scope_family_size")),
            "declared": "primary week p-values only; 10 candidates x 2 controls per scope "
            "(2021 / 2022 / pooled); diagnostic excluded, unadjusted",
        },
        "diagnostic_note": "darko/epm and all-ten diagnostic stacks excluded: "
        "dev-tuned/unverified parents (diagnostic_only), never earned here",
    }


def extract_642_block(ev642: Mapping[str, Any]) -> dict[str, Any]:
    def _anchor(anchor: str) -> dict[str, Any]:
        cal = _dig(
            ev642, "pooled_calibrated_contrasts", anchor, f"{anchor}_portable_vs_base_calibrated"
        )
        vs_bil = _dig(ev642, "pooled_contrasts_week_and_game", anchor, "portable_vs_bil")
        return {
            "portable_vs_base_calibrated_delta_mse": _float(cal["delta_mse"]),
            "portable_vs_base_calibrated_ci95": cal["ci_mse95"],
            "calibrated_level_free_delta_mse": _float(
                _dig(
                    ev642,
                    "calibrated_level_free_disclosure",
                    anchor,
                    "delta_var_mse_calibrated_pooled_portable",
                )
            ),
            "portable_minus_bil_level_delta_mse": _float(vs_bil["delta_mse"]),
            "portable_minus_bil_level_ci95": vs_bil["ci_mse95"],
            "post_trade_portable_minus_bil_delta_mse": _float(
                _dig(
                    ev642,
                    "pooled_slices",
                    "traded_defender",
                    anchor,
                    "portable_vs_bil",
                    "delta_mse",
                )
            ),
            "scheme_changed_portable_minus_bil_delta_mse": _float(
                _dig(
                    ev642,
                    "pooled_slices",
                    "scheme_changed_team",
                    anchor,
                    "portable_vs_bil",
                    "delta_mse",
                )
            ),
        }

    k0 = _dig(ev642, "k0", "folds", "2022", "portable", "primary_supported_vs_boxprior")
    return {
        "metric": "calibrated possession MSE (native #642 metric; no margin-RMSE vintage)",
        "margin_vintage_available": False,
        "general_portable_claim": _bool(_dig(ev642, "verdict", "general_portable_claim")),
        "anchors": {"darko": _anchor("darko"), "epm": _anchor("epm")},
        "k0_informative_2022_supported_vs_boxprior": {
            "delta_rmse": _float(_dig(k0, "overall", "delta_rmse")),
            "ci95": _dig(k0, "overall", "ci95"),
            "n": int(_dig(k0, "overall", "n")),
            "below15_delta_rmse": _float(_dig(k0, "below15mpg", "delta_rmse")),
            "below15_ci95": _dig(k0, "below15mpg", "ci95"),
            "below15_n": int(_dig(k0, "below15mpg", "n")),
        },
        "holm_primary_family": "portable-vs-base calibrated p over {DARKO,EPM}x{2021,2022,pooled} (6 tests)",
    }


def extract_643_block(ev643: Mapping[str, Any]) -> dict[str, Any]:
    placements: dict[str, Any] = {}
    for name, block in _dig(ev643, "dev_pooled_primary").items():
        verdict = _dig(ev643, "verdicts", name)
        placements[str(name)] = {
            "pooled_delta_mse_vs_none": _float(_dig(block, "week_bootstrap", "delta_mse")),
            "pooled_week_ci95": _dig(block, "week_bootstrap", "ci95"),
            "per_fold_delta_mse": verdict["per_fold_delta_mse"],
            "supported_on_dev_evidence": _bool(verdict["supported_on_dev_evidence"]),
            "holm_adjusted_p": _float(verdict["holm_adjusted_p"]),
        }
    return {
        "metric": "actual-point possession MSE vs retained none (native #643 metric)",
        "margin_vintage_available": False,
        "overall_label": _str(_dig(ev643, "overall_verdict", "label")),
        "placements": placements,
        "parent_settings_disclosure": "frozen ARC scales/settings were selected on the "
        "2021-22/2022-23 dev folds (exposed-parent settings); own fits strictly pre-origin",
    }


def extract_644_block(ev644: Mapping[str, Any]) -> dict[str, Any]:
    def _delta(scope: str, ctrl: str) -> dict[str, Any]:
        if scope == "pooled":
            week = _dig(
                ev644,
                "scores",
                "pooled",
                "contrasts",
                f"role_similarity_headroom_minus_{ctrl}",
                "week",
            )
        else:
            week = _dig(
                ev644,
                "scores",
                "folds",
                scope,
                "contrasts",
                f"role_similarity_headroom_minus_{ctrl}",
                "week",
            )
        return {"delta_mae": _float(week["delta_mae"]), "week_ci95": week["ci95"]}

    downstream = _dig(ev644, "downstream", "candidate_minus_pure39_pooled")
    return {
        "metric": "regulation union minutes MAE (native #644 metric) + downstream margin diagnostic",
        "margin_vintage_available": False,
        "candidate": "role_similarity_headroom",
        "verdict_claim": _str(_dig(ev644, "verdict", "claim")),
        "retained_fallback": _str(_dig(ev644, "verdict", "retained_fallback")),
        "strongest_baseline_pooled": _str(_dig(ev644, "verdict", "strongest_baseline_pooled")),
        "pooled_delta_vs_pure39": _delta("pooled", "pure39"),
        "fold_deltas_vs_pure39": {
            "2021": _delta("2021", "pure39"),
            "2022": _delta("2022", "pure39"),
        },
        "pooled_mae_candidate": _float(
            _dig(ev644, "scores", "pooled", "arms", "role_similarity_headroom", "mae")
        ),
        "pooled_mae_pure39": _float(_dig(ev644, "scores", "pooled", "arms", "pure39", "mae")),
        "downstream_candidate_minus_pure39_pooled": {
            "margin_rmse": _float(downstream["margin_rmse"]),
            "win_log_loss": _float(downstream["win_log_loss"]),
        },
        "verified_label_support": "0 scored rows (live claim withheld by construction)",
    }


def extract_640_context(ev640: Mapping[str, Any]) -> dict[str, Any]:
    bench = _dig(ev640, "benchmark")
    week = _dig(bench, "scores", "pooled", "contrasts", "logistic_roles", "mae_delta_week")
    down = _dig(
        bench, "downstream", "scopes", "pooled", "margin_rmse_delta_week_bootstrap_diagnostic"
    )
    return {
        "in_selection": False,
        "reason": "transfer from E is a separate later cycle; no direct substitution "
        "from E enters the first M decision (roadmap)",
        "winner": _str(_dig(bench, "verdict", "winner")),
        "pooled_mae_delta_vs_strongest_control": _float(week["delta"]),
        "pooled_mae_week_ci95": week["ci95"],
        "downstream_margin_rmse_delta_diagnostic": _float(down["delta_rmse_first_minus_second"]),
        "downstream_week_ci95_diagnostic": down["ci95"],
    }


def step0_checks(
    controls: Mapping[str, Any],
    ev639_summary: Mapping[str, Any],
    ev642: Mapping[str, Any],
    ev643: Mapping[str, Any],
    ev644: Mapping[str, Any],
) -> dict[str, Any]:
    """Re-assert the four sealed prerequisite conclusions (fail closed)."""
    checks: dict[str, Any] = {}
    checks["issue639_no_candidate_passes"] = (
        int(ev639_summary["n_primary_passing_margin_gate"]) == 0
    )
    checks["issue642_no_portable_claim"] = not _bool(ev642["general_portable_claim"])
    checks["issue642_k0_positive"] = (
        float(_dig(ev642, "k0_informative_2022_supported_vs_boxprior", "delta_rmse")) > 0.0
    )
    placements = ev643["placements"]
    checks["issue643_retain_none"] = (
        str(ev643["overall_label"])
        == "no_arc_placement_supported_retain_none_drop_redundant_credit"
        and all(not bool(p["supported_on_dev_evidence"]) for p in placements.values())
        and all(float(p["pooled_delta_mse_vs_none"]) > 0.0 for p in placements.values())
    )
    checks["issue644_withheld_candidate_worse"] = (
        str(ev644["verdict_claim"]) == "withheld"
        and float(_dig(ev644, "pooled_delta_vs_pure39", "delta_mae")) > 0.0
        and float(_dig(ev644, "downstream_candidate_minus_pure39_pooled", "margin_rmse")) > 0.0
    )
    checks["controls_same_both_origins"] = bool(controls["same_earlier_only_controls_both_origins"])
    failed = [k for k, v in checks.items() if not v]
    if failed:
        raise ValueError(f"STEP-0 reproduction failed: {failed}")
    return checks


# --- dev selection assembly ------------------------------------------------------


def build_dev_selection(
    *,
    ev639: Mapping[str, Any],
    ev642: Mapping[str, Any],
    ev643: Mapping[str, Any],
    ev644: Mapping[str, Any],
    ev640: Mapping[str, Any],
    controls: Mapping[str, Any],
) -> dict[str, Any]:
    configs = build_639_configs(ev639)
    summary639 = extract_639_summary(ev639, configs)
    block642 = extract_642_block(ev642)
    block643 = extract_643_block(ev643)
    block644 = extract_644_block(ev644)
    context640 = extract_640_context(ev640)
    checks = step0_checks(controls, summary639, block642, block643, block644)

    earned_blocks: list[str] = []
    if any(summary639["candidates"][n]["earned"] for n in PRIMARY_CANDIDATES):
        earned_blocks.append("D")
    if block642["general_portable_claim"] and block642["margin_vintage_available"]:
        earned_blocks.append("G")
    if any(p["supported_on_dev_evidence"] for p in block643["placements"].values()):
        earned_blocks.append("H")
    if (
        block644["verdict_claim"] != "withheld"
        and float(_dig(block644, "pooled_delta_vs_pure39", "delta_mae")) < 0.0
        and block644["margin_vintage_available"]
    ):
        earned_blocks.append("I")
    margin_blocks = [
        b
        for b in ("D", "G", "H", "I")
        if {
            "D": True,
            "G": block642["margin_vintage_available"],
            "H": block643["margin_vintage_available"],
            "I": block644["margin_vintage_available"],
        }[b]
    ]
    combo = combination_assessment(earned_blocks, margin_blocks)
    selected = select_challenger(configs)

    rejected: list[dict[str, Any]] = []
    for cfg in configs:
        assessment = earned_assessment(cfg)
        if cfg.name in PRIMARY_CANDIDATES and not assessment["earned"]:
            rejected.append(
                {
                    "variant": cfg.name,
                    "tier": "primary_D",
                    "pooled_rmse": cfg.pooled_rmse,
                    "reasons": assessment["reasons"],
                }
            )
    for cfg in configs:
        if cfg.name in DIAGNOSTIC_CANDIDATES:
            rejected.append(
                {
                    "variant": cfg.name,
                    "tier": "diagnostic_only_dev_tuned_parents",
                    "pooled_rmse": cfg.pooled_rmse,
                    "reasons": ["diagnostic_only_excluded_from_selection_and_holm"],
                }
            )

    return {
        "step0_checks": checks,
        "controls": dict(controls),
        "dev_cutoff": DEV_CUTOFF.isoformat(),
        "dev_folds": list(DEV_FOLDS),
        "holm_declared": "Holm alpha 0.05 over the declared #639 primary family "
        "(10 candidates x 2 controls per scope: 2021, 2022, pooled); "
        "10,000 Mon-Sun ET week resamples seed 535 + whole-game sensitivity "
        "as sealed in #639 and extracted here",
        "block_D_639": summary639,
        "block_G_642": block642,
        "block_H_643": block643,
        "block_I_644": block644,
        "context_E_640": context640,
        "earned_blocks": earned_blocks,
        "margin_vintage_blocks": margin_blocks,
        "combination": combo,
        "selected_candidate": selected.name if selected is not None else None,
        "selected_pooled_rmse": selected.pooled_rmse if selected is not None else None,
        "rejected_variants": rejected,
        "retained_dev_comparator": B2B_CONTROL,
        "scope_exclusions": [
            "J-L (#645-647) are separate later cycles",
            "transfer from E (#640) is a separate later cycle; recorded as context only",
            "no enrollment, deployment, scraping or frozen-artifact change",
        ],
    }


# --- freeze manifest (committed before exposed scoring) --------------------------


def build_freeze_manifest(
    *, selection: Mapping[str, Any], dev_input_sha256: Mapping[str, str], frozen_at: datetime
) -> dict[str, Any]:
    if frozen_at.tzinfo is None:
        raise ValueError("frozen_at must be timezone-aware")
    manifest: dict[str, Any] = {
        "version": VERSION,
        "issue": 648,
        "candidate": selection["selected_candidate"],
        "candidate_blocks": (
            [selection["selected_candidate"]] if selection["selected_candidate"] else []
        ),
        "combination_blocks": (selection["combination"] or {}).get("combination"),
        "selection_rule": {
            "primary": "pooled primary margin RMSE across verified dev origins 2021-22 + 2022-23",
            "tie_break": ["lower complexity", "lower cost"],
            "controls_both_origins": list(CONTROL_ARMS),
            "earned_gate": "both folds vs both controls negative, pooled week upper < 0, "
            "Holm-rejected pooled, slice harm <= 2%, coverage >= 95%, weeks >= 20",
            "dev_cutoff_exclusive": DEV_CUTOFF.isoformat(),
        },
        "dev_input_sha256": dict(dev_input_sha256),
        "earned_blocks": list(selection["earned_blocks"]),
        "retained_dev_comparator": selection["retained_dev_comparator"],
        "retained_incumbent": "m12-reference-v1 (full ten-arm)",
        "exposed_controls": {
            ORIGINAL_TEN_ARM: {
                "status": "available",
                "source": "#536 fixture ensemble_all_projected (pinned manifest)",
                "use": "historical veto only; never reselect or fit on exposed results",
            },
            MATCHED_MINUTES_TEN_ARM: {
                "status": "withheld",
                "reason": MATCHED_MINUTES_WITHHELD_REASON,
                "use": "missing mandatory control = insufficient evidence (advancement stops)",
            },
        },
        "historical_veto_rule": HISTORICAL_VETO_RULE,
        "promotion_rule_quoted_not_claimed": PROMOTION_RULE,
        "scope_exclusions": list(selection["scope_exclusions"]),
        "frozen_at_utc": frozen_at.astimezone(timezone.utc).isoformat(),
    }
    manifest["content_sha256"] = _canonical_sha256(manifest)
    return manifest


def verify_freeze_manifest(
    manifest: Mapping[str, Any], *, expected_candidate: str | None, now: datetime
) -> str:
    """Verify content hash + candidate identity + freeze-before-score ordering."""
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    body = {k: v for k, v in manifest.items() if k != "content_sha256"}
    stored = manifest.get("content_sha256")
    if not isinstance(stored, str) or stored != _canonical_sha256(body):
        raise ValueError("freeze manifest content hash mismatch (tampered or reselected)")
    if manifest.get("candidate") != expected_candidate:
        raise ValueError(
            f"freeze manifest candidate {manifest.get('candidate')!r} != dev selection "
            f"{expected_candidate!r}; reselection on exposed results is prohibited"
        )
    frozen_raw = str(manifest.get("frozen_at_utc", "")).replace("Z", "+00:00")
    try:
        frozen_at = datetime.fromisoformat(frozen_raw)
    except ValueError as exc:
        raise ValueError(f"freeze manifest frozen_at_utc unparsable: {frozen_raw!r}") from exc
    if frozen_at.tzinfo is None:
        raise ValueError("freeze manifest frozen_at_utc must be timezone-aware")
    if frozen_at > now:
        raise ValueError("freeze timestamp is after exposed-scoring start (order violated)")
    return stored


def freeze_then_score(
    manifest: Mapping[str, Any],
    *,
    expected_candidate: str | None,
    now: datetime,
    score_fn: Callable[[str], T],
) -> tuple[str, T]:
    """Verify the freeze first; only then may the exposed scorer run."""
    content_sha = verify_freeze_manifest(manifest, expected_candidate=expected_candidate, now=now)
    return content_sha, score_fn(content_sha)


# --- exposed panel scoring (post-selection stress only) --------------------------


def score_panel_arrays(
    y: ArrayLike, pred: ArrayLike, day_ordinals: ArrayLike, *, expected_n: int
) -> dict[str, Any]:
    """Absolute scores for one exposed panel on scored (finite) keys."""
    yv = np.asarray(y, dtype=np.float64)
    pv = np.asarray(pred, dtype=np.float64)
    if yv.shape != pv.shape:
        raise ValueError("score_panel_arrays: shape mismatch")
    finite = np.isfinite(yv) & np.isfinite(pv)
    ys, ps = yv[finite], pv[finite]
    days = [int(d) for d, keep in zip(np.asarray(day_ordinals).tolist(), finite.tolist()) if keep]
    weeks = {monday_ord(date.fromordinal(d)) for d in days}
    err = ys - ps
    entry: dict[str, Any] = {
        "n_expected": int(expected_n),
        "n_scored": int(ys.size),
        "n_missing_or_nonfinite": int(expected_n - ys.size),
        "n_fallback": None,
        "n_fallback_note": "fixture stores frozen predictions per key; no fallback flag applies",
        "n_supported": int(ys.size),
        "coverage": float(ys.size / expected_n) if expected_n else 0.0,
        "n_nonempty_weeks_mon_sun_et": len(weeks),
    }
    if ys.size:
        entry["rmse"] = float(np.sqrt(np.mean(err**2)))
        entry["mse"] = float(np.mean(err**2))
        entry["mae"] = float(np.mean(np.abs(err)))
        entry["bias_actual_minus_pred"] = float(np.mean(err))
        var_p = float(np.var(ps))
        if var_p > 0.0:
            slope = float(np.cov(ps, ys, ddof=0)[0, 1] / var_p)
            entry["calibration_slope_actual_on_pred_diagnostic"] = slope
            entry["calibration_intercept_actual_on_pred_diagnostic"] = float(
                np.mean(ys) - slope * np.mean(ps)
            )
        else:
            entry["calibration_slope_actual_on_pred_diagnostic"] = None
            entry["calibration_intercept_actual_on_pred_diagnostic"] = None
    else:
        entry.update(
            {
                "rmse": None,
                "mse": None,
                "mae": None,
                "bias_actual_minus_pred": None,
                "calibration_slope_actual_on_pred_diagnostic": None,
                "calibration_intercept_actual_on_pred_diagnostic": None,
            }
        )
    return entry


def score_exposed_panels(fixture_dir: Path) -> dict[str, Any]:
    """Score the original ten-arm on Gold seasons separately+pooled, Silver separately."""
    from bil.evaluation import m12_reference as ref

    fixture = ref.read_fixture(fixture_dir)
    manifest_sha = str(fixture.manifest.get("manifest_sha256", ""))
    if manifest_sha != EXPECTED_FIXTURE_MANIFEST_SHA256:
        raise ValueError(f"fixture manifest sha drift: {manifest_sha}")
    games = fixture.games
    cohort = np.asarray(games["cohort"])
    season = np.asarray(games["season"])
    playoff = np.asarray(games["playoff"], dtype=bool)
    y_all = np.asarray(games["margin"], dtype=np.float64)
    p_all = np.asarray(games["ensemble_all_projected"], dtype=np.float64)
    day_all = np.asarray(games["day"])

    def _panel(code: int, season_value: int | None) -> dict[str, Any]:
        mask = (cohort == code) & ~playoff
        if season_value is not None:
            mask &= season == season_value
        idx = np.flatnonzero(mask)
        return score_panel_arrays(
            y_all[idx], p_all[idx], [int(d) for d in day_all[idx]], expected_n=int(idx.size)
        )

    gold_code = ref.COHORT_LABELS.index(ref.GOLD)
    silver_code = ref.COHORT_LABELS.index(ref.SILVER)
    panels = {
        "gold_2023_24": _panel(gold_code, 2023),
        "gold_2024_25": _panel(gold_code, 2024),
        "gold_pooled": _panel(gold_code, None),
        "silver_2025_26": _panel(silver_code, 2025),
    }
    for panel_name, label in (("gold_pooled", ref.GOLD), ("silver_2025_26", ref.SILVER)):
        pinned = float(ref.PINNED_ENSEMBLE_MARGIN_MSE[label])
        got = panels[panel_name]["mse"]
        if got is None or abs(float(got) - pinned) > 1e-6:
            raise ValueError(f"#536 pinned MSE drift on {panel_name}: {got} vs {pinned}")
    return {
        "label": "post_selection_exposed_stress_only_never_for_selection_or_tuning",
        "fixture_manifest_sha256": manifest_sha,
        "panels": panels,
        "playoffs_separate_counts": {
            label: int(np.sum((cohort == ref.COHORT_LABELS.index(label)) & playoff))
            for label in (ref.GOLD_PLAYOFFS, ref.SILVER_PLAYOFFS)
        },
        "schedule_note": "expected keys are the #536 fixture regular-season rows "
        "(Gold 2455 = 1230+1225; Silver 1225); the 10 loader-unorientable games "
        "excluded by fixture construction are the #637 STEP-0 reconciliation",
    }


# --- historical veto ----------------------------------------------------------------


def evaluate_historical_veto(
    *,
    candidate_deltas: Mapping[str, Mapping[str, float]] | None,
    panel_coverage: Mapping[str, float],
    panel_weeks: Mapping[str, int],
    controls_present: Mapping[str, bool],
) -> dict[str, Any]:
    """Per-control historical veto; tie/loss vetoes, missing/thin panels are insufficient."""
    audit_ok = all(
        panel_coverage.get(p, 0.0) >= MIN_COVERAGE and panel_weeks.get(p, 0) >= MIN_WEEKS
        for p in VETO_PANELS
    )
    by_control: dict[str, Any] = {}
    if candidate_deltas is None:
        for ctrl, present in controls_present.items():
            by_control[ctrl] = {
                "status": "no_candidate_not_evaluated",
                "present": bool(present),
                "deltas": None,
            }
        return {
            "overall": "no_candidate_stop_advancement",
            "panel_audit_ok": audit_ok,
            "by_control": by_control,
            "note": "no challenger was frozen, so no candidate-minus-control delta exists; "
            "advancement stops at selection regardless of control availability",
        }
    statuses: list[str] = []
    for ctrl, present in controls_present.items():
        deltas = candidate_deltas.get(ctrl, {})
        if not present:
            status, reasons = "insufficient_evidence", ["missing_mandatory_control"]
        elif not audit_ok:
            status, reasons = (
                "insufficient_evidence",
                ["coverage_below_95pct_or_weeks_below_20_in_a_panel"],
            )
        elif any(p not in deltas for p in VETO_PANELS):
            status, reasons = "insufficient_evidence", ["missing_panel_delta"]
        else:
            bad = [p for p in VETO_PANELS if not float(deltas[p]) < 0.0]
            if bad:
                status = "vetoed"
                reasons = [
                    f"{'tie' if float(deltas[p]) == 0.0 else 'loss'}_in_{p}:{float(deltas[p]):.6f}"
                    for p in bad
                ]
            else:
                status, reasons = "pass_direction_only", []
        statuses.append(status)
        by_control[ctrl] = {
            "status": status,
            "present": bool(present),
            "deltas": {p: float(deltas[p]) for p in VETO_PANELS if p in deltas},
            "reasons": reasons,
        }
    if "insufficient_evidence" in statuses:
        overall = "insufficient_evidence_stop_advancement"
    elif "vetoed" in statuses:
        overall = "vetoed_stop_advancement"
    else:
        overall = "pass_direction_only_no_promotion_claim"
    return {"overall": overall, "panel_audit_ok": audit_ok, "by_control": by_control}


# --- sealed runs --------------------------------------------------------------------


def _load_evidence(path: Path, slot: str) -> tuple[dict[str, Any], str]:
    sha = _sha256_file(path)
    expected = EXPECTED_EVIDENCE_SHA256[slot]
    if sha != expected:
        raise ValueError(f"{slot} evidence sha drift: {sha} != pinned {expected} ({path})")
    return json.loads(path.read_text(encoding="utf-8")), sha


def _dev_inputs(
    *,
    evidence_637: Path,
    evidence_639: Path,
    evidence_642: Path,
    evidence_643: Path,
    evidence_644: Path,
    evidence_640: Path,
) -> tuple[dict[str, Any], dict[str, str]]:
    ev637, sha637 = _load_evidence(evidence_637, "issue637")
    ev639, sha639 = _load_evidence(evidence_639, "issue639")
    ev642, sha642 = _load_evidence(evidence_642, "issue642")
    ev643, sha643 = _load_evidence(evidence_643, "issue643")
    ev644, sha644 = _load_evidence(evidence_644, "issue644")
    ev640, sha640 = _load_evidence(evidence_640, "issue640_context")
    controls = extract_637_controls(ev637, ev639)
    selection = build_dev_selection(
        ev639=ev639, ev642=ev642, ev643=ev643, ev644=ev644, ev640=ev640, controls=controls
    )
    shas = {
        "issue637": sha637,
        "issue639": sha639,
        "issue642": sha642,
        "issue643": sha643,
        "issue644": sha644,
        "issue640_context": sha640,
    }
    return selection, shas


def run_freeze(
    *,
    evidence_637: Path,
    evidence_639: Path,
    evidence_642: Path,
    evidence_643: Path,
    evidence_644: Path,
    evidence_640: Path,
    freeze_output: Path,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Freeze mode: dev selection + manifest only.  Exposed panels are never touched."""
    if freeze_output.exists():
        raise ValueError(f"Refusing to overwrite existing freeze manifest: {freeze_output}")
    selection, shas = _dev_inputs(
        evidence_637=evidence_637,
        evidence_639=evidence_639,
        evidence_642=evidence_642,
        evidence_643=evidence_643,
        evidence_644=evidence_644,
        evidence_640=evidence_640,
    )
    frozen_at = now or datetime.now(timezone.utc)
    manifest = build_freeze_manifest(
        selection=selection, dev_input_sha256=shas, frozen_at=frozen_at
    )
    freeze_output.parent.mkdir(parents=True, exist_ok=True)
    with freeze_output.open("x", encoding="utf-8") as handle:
        handle.write(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return {
        "manifest": manifest,
        "manifest_path": str(freeze_output),
        "manifest_file_sha256": _sha256_file(freeze_output),
        "content_sha256": str(manifest["content_sha256"]),
    }


def run_evidence(
    *,
    evidence_637: Path,
    evidence_639: Path,
    evidence_642: Path,
    evidence_643: Path,
    evidence_644: Path,
    evidence_640: Path,
    fixture_dir: Path,
    manifest_path: Path,
    output: Path,
    freeze_commit: str | None = None,
    now: datetime | None = None,
    exposed_scorer: Callable[[Path], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Freeze-then-score: manifest verified before the exposed scorer is invoked."""
    if output.exists():
        raise ValueError(f"Refusing to overwrite existing evidence: {output}")
    started = time.perf_counter()
    selection, shas = _dev_inputs(
        evidence_637=evidence_637,
        evidence_639=evidence_639,
        evidence_642=evidence_642,
        evidence_643=evidence_643,
        evidence_644=evidence_644,
        evidence_640=evidence_640,
    )
    manifest: dict[str, Any] = json.loads(manifest_path.read_text(encoding="utf-8"))
    run_now = now or datetime.now(timezone.utc)
    scorer = exposed_scorer or score_exposed_panels
    content_sha, exposed = freeze_then_score(
        manifest,
        expected_candidate=selection["selected_candidate"],
        now=run_now,
        score_fn=lambda _sha: scorer(fixture_dir),
    )
    panels: dict[str, Any] = exposed["panels"]
    coverage = {p: float(panels[p]["coverage"]) for p in VETO_PANELS}
    weeks = {p: int(panels[p]["n_nonempty_weeks_mon_sun_et"]) for p in VETO_PANELS}
    veto = evaluate_historical_veto(
        candidate_deltas=None,
        panel_coverage=coverage,
        panel_weeks=weeks,
        controls_present={ORIGINAL_TEN_ARM: True, MATCHED_MINUTES_TEN_ARM: False},
    )
    evidence: dict[str, Any] = {
        "version": VERSION,
        "evidence_label": EVIDENCE_LABEL,
        "module_sha256": _sha256_file(Path(__file__)),
        "runtime_seconds": time.perf_counter() - started,
        "peak_rss_mib": _peak_mb(),
        "input_sha256": shas,
        "dev_selection": selection,
        "freeze": {
            "manifest_path": str(manifest_path),
            "manifest_file_sha256": _sha256_file(manifest_path),
            "manifest_content_sha256": content_sha,
            "frozen_at_utc": manifest.get("frozen_at_utc"),
            "committed_freeze_commit": freeze_commit,
            "verified_before_exposed_scoring_at_utc": run_now.astimezone(timezone.utc).isoformat(),
            "candidate_in_manifest": manifest.get("candidate"),
            "order": "dev selection -> committed manifest verified -> exposed scoring",
        },
        "exposed_stress": {
            **exposed,
            "controls": {
                ORIGINAL_TEN_ARM: {"status": "available_scored_as_control_only"},
                MATCHED_MINUTES_TEN_ARM: {
                    "status": "withheld",
                    "reason": MATCHED_MINUTES_WITHHELD_REASON,
                },
            },
            "candidate": "none",
            "candidate_absolute_errors": None,
            "candidate_calibration": "not_applicable_no_candidate",
            "candidate_safety_slices": "not_applicable_no_candidate",
            "candidate_counts": "no candidate predictions exist to score; counts above are "
            "for the available original ten-arm control panels only",
        },
        "historical_veto": {
            "rule": HISTORICAL_VETO_RULE,
            "panel_coverage": coverage,
            "panel_nonempty_weeks": weeks,
            **veto,
        },
        "promotion_thresholds": {
            "rule_quoted": PROMOTION_RULE,
            "claimed_met": False,
            "note": "applies only to a separately approved untouched cohort after the "
            "#649 readiness review; no superiority or replacement claim follows "
            "from these inspected games",
        },
        "bounded_compute": {
            "dev": "sealed-evidence extraction only; no predecessor refits "
            "(P0 dev folds were already sealed at 10,000 week draws, seed 535)",
            "exposed": "pinned fixture array scoring of 3,680 regular games; "
            "no bootstrap because no candidate exists to resample",
            "bootstrap_declared": f"{BOOTSTRAP_DRAWS} Mon-Sun ET week resamples, "
            f"seed {BOOTSTRAP_SEED}, plus whole-game sensitivity (inherited sealed dev CIs)",
        },
        "limitations": [
            "dev selection consumes sealed predecessor evidence by SHA pin; "
            "predecessor refits are not repeated (bounded compute, stated above)",
            "blocks #642/#643/#644 have no margin-RMSE vintage on the shared "
            "#637 dev panel, so they are excluded from combination by construction",
            "matched-minutes ten-arm control withheld (no eligible vintage); "
            "historical veto is therefore insufficient-evidence for any candidate",
            "historical clocks are retrospective date proxies; Gold/Silver are exposed",
            "J-L and E-transfer are separate later cycles and are out of scope here",
        ],
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8") as handle:
        handle.write(json.dumps(evidence, indent=2, sort_keys=True) + "\n")
    evidence["output"] = str(output)
    evidence["output_sha256"] = _sha256_file(output)
    return evidence


def _output_refusal_roots() -> tuple[Path, ...]:
    """Trees an evidence output must stay outside (layout-robust #639 pattern)."""
    import bil

    roots = [
        Path.cwd().resolve(),
        Path(bil.__file__).resolve().parent.parent,
        Path(__file__).resolve().parents[3],
    ]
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


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="M12 challenger selection (#648)")
    parser.add_argument("--evidence-637", type=Path, required=True)
    parser.add_argument("--evidence-639", type=Path, required=True)
    parser.add_argument("--evidence-642", type=Path, required=True)
    parser.add_argument("--evidence-643", type=Path, required=True)
    parser.add_argument("--evidence-644", type=Path, required=True)
    parser.add_argument("--evidence-640", type=Path, required=True)
    parser.add_argument("--fixture", type=Path, default=None)
    parser.add_argument("--manifest", type=Path, default=None)
    parser.add_argument("--freeze-commit", type=str, default=None)
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--freeze-output", type=Path, default=None)
    args = parser.parse_args(argv)
    # Fail fast on output location before any input loading (both layouts).
    if args.freeze_output is not None:
        _guard_output(args.freeze_output)
        out = run_freeze(
            evidence_637=args.evidence_637,
            evidence_639=args.evidence_639,
            evidence_642=args.evidence_642,
            evidence_643=args.evidence_643,
            evidence_644=args.evidence_644,
            evidence_640=args.evidence_640,
            freeze_output=args.freeze_output,
        )
        print(
            json.dumps(
                {
                    "manifest_path": out["manifest_path"],
                    "manifest_file_sha256": out["manifest_file_sha256"],
                    "content_sha256": out["content_sha256"],
                }
            )
        )
        return 0
    if args.output is None or args.manifest is None or args.fixture is None:
        parser.error(
            "--output, --manifest and --fixture are required unless --freeze-output is given"
        )
    _guard_output(args.output)
    out = run_evidence(
        evidence_637=args.evidence_637,
        evidence_639=args.evidence_639,
        evidence_642=args.evidence_642,
        evidence_643=args.evidence_643,
        evidence_644=args.evidence_644,
        evidence_640=args.evidence_640,
        fixture_dir=args.fixture,
        manifest_path=args.manifest,
        output=args.output,
        freeze_commit=args.freeze_commit,
    )
    print(json.dumps({"output": out["output"], "output_sha256": out["output_sha256"]}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
