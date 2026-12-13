"""Independent M12 go/no-go decision (#574, M12.9.5).

This module publishes the per-output decision for the integrated M12
validation (#572 preregistration, #573 cohort guard) by *recomputing* the
verdict from bound input artifacts rather than trusting stored strings:

* the #572 preregistration manifest is re-verified through
  ``verify_manifest`` and must return ``readiness_no_go`` — any stored
  ``enroll_go`` makes the builder refuse to emit a decision at all;
* the #573 skipped-trial record's canonical hash is recomputed and its
  decision, zero-collection counts and verbatim missing prerequisites are
  cross-checked against the verified manifest;
* the #571 selection evidence hash is cross-bound to the manifest pin and
  the selection must still be ``null_insufficient_evidence`` with both
  evaluated candidates recording failing gates;
* the #541 ten-arm readiness is re-checked per arm from the verified
  manifest (``ei_daily`` must remain ``conditionally_ready`` with the
  refresh-config equivalence blocking reason present);
* sample precision is recomputed from the manifest's stored anchors via
  the imported #572 ``sample_size_plan``.

The decision record binds *both* #572 manifest identities: the verified
rebuilt manifest (``4f701783...``, produced for #573 on current code) and
the certified #572 record (``7a50c1d3...``), with the exact six-field
drift disclosure from the #573 handoff (comparator-manifest hash change,
minutes-source pin drift, and the per-run rehearsal digests). The
certified record no longer verifies against current code because its
minutes-source pin is stale; nothing here weakens that fail-closed check.

Verdicts per registered output come from the closed enum
``{adopt, retain_incumbent, inconclusive_no_go, development_only}``. On
the bound evidence the primary prospective game-margin claim is
``inconclusive_no_go`` (no qualifying challenger, no enrolled cohort,
precision inadequate, no live producers for either control), every #572
secondary output is ``development_only``, and descriptive ratings are a
separate descriptive-only claim class. Retrospective comparisons from
#570/#571 are recorded as labelled development evidence only; a
prospective comparison against both the frozen ten-arm reference and the
same-minutes control is impossible on this record because no cohort was
ever enrolled. This decision authorizes no deployment, promotion or
product work of any kind; any later product proposal belongs to #49.

Importing this module reads no files and makes no network or subprocess
calls: artifact loading happens only inside the CLI ``main``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tempfile
from collections.abc import Mapping, Sequence
from datetime import date
from pathlib import Path
from typing import Any

from bil.evaluation.m12_preregistration import (
    CANDIDATE_EVIDENCE_571,
    SYNTHETIC_PIN_SOURCE,
    sample_size_plan,
    verify_manifest,
)
from bil.evaluation.m12_qualify import EI_REFRESH_EQUIVALENCE_REASON
from bil.evaluation.m12_reference import records_digest
from bil.models.m12_frozen_candidate import SELECTED_NONE

VERSION = "m12-decision-issue-574-v1"
ISSUE = 574
EVIDENCE_LABEL = "independent_m12_decision_no_go_no_prospective_claim"
AS_OF_DATE = "2026-12-13"
PRIMARY_VERDICT = "inconclusive_no_go"
VERDICTS: frozenset[str] = frozenset(
    {"adopt", "retain_incumbent", "inconclusive_no_go", "development_only"}
)

# --- bound real-artifact pins (non-synthetic records must match exactly) ----------
CERTIFIED_MANIFEST_SHA256 = "7a50c1d366019bf811c9e7f193308655466cc8cc4fdd13620869af80e6d2c517"
CERTIFIED_MANIFEST_FILE_SHA256 = "f1f8789cc0bd7682670a8ab696876aabfd1cb5ae8806a6a03e00545eabc23e2d"
REBUILT_MANIFEST_SHA256 = "4f701783fab51ad10a9606103270465682f21266d0e60221c7da6d6f44ae42c1"
EXPECTED_SKIPPED_RECORD_SHA256 = "254543a762cd932d2056936f275b1786eec71e28e1110e0df9fd44e1aadfc2ce"
CANDIDATE_EVIDENCE_571_SHA256 = str(CANDIDATE_EVIDENCE_571["evidence_sha256"])
# #571 repair-rerun evidence (programmatically identical selection values);
# bound by reference from the #571 doc, not re-extracted by this builder.
CANDIDATE_EVIDENCE_571_REPAIR_SHA256_REFERENCE = (
    "3fd72e1459e8b17adb7f307c3f5c6af3568fb1ae35946f37c970fe472d533f88"
)

# Exact certified-vs-rebuilt drift (recursive diff of the two #572 JSON files,
# recorded in the #573 handoff; recomputed at build time when the certified
# manifest artifact is supplied). Only the minutes-source pin breaks #572
# verification on current code; the comparator/rehearsal digests are per-run.
DRIFT_FIELDS: tuple[dict[str, Any], ...] = (
    {
        "field": "manifest_sha256",
        "certified": CERTIFIED_MANIFEST_SHA256,
        "rebuilt": REBUILT_MANIFEST_SHA256,
    },
    {
        "field": "controls.ten_arm_reference.comparator_manifest_sha256",
        "certified": "f29e478cff6eb55c8466638f61edb8c22694760ba1e740a73a38c4ea558b9c79",
        "rebuilt": "af9a43cda9ca683295208b6e03093c4a2bb912d63ea8593542ff58704f9b0a1e",
    },
    {
        "field": "controls.matched_minutes_variant.minutes_control_identity."
        "source_sha256.availability_calibration.py",
        "certified": "e6796337dda919d16b54ff913efd9347e8573839ef4d8bef84cbdd2bc9c9b7ad",
        "rebuilt": "e289aa90b51b14f84261d7787069b7f3883039ceace08974177b63c7c257405c",
    },
    {
        "field": "controls.matched_minutes_variant.minutes_control_identity.source_sha256_digest",
        "certified": "fb9b47c7dad2138f41aa06eba7a8ff58a1b9234be891e5292eadd20e06156d1d",
        "rebuilt": "77f261c383f5f71069ae14f640dffb4284f528c74d88c03bf3645579b165836e",
    },
    {
        "field": "rehearsal.delivery.sealed_payloads_digest",
        "certified": "b127035ac46da1c5f5719d04e8fa1fb68aee20a8fd7ea424f6df403e3f2a2e07",
        "rebuilt": "11dafd45142b4ef70b6226d861aa8497c72db31fd63f7171a1815d1d0658d6d2",
    },
    {
        "field": "rehearsal.delivery.bundle_encoding_probe",
        "certified": "3a911e04a441a0e9ba4353c8aff63c62173b79bcd11c7620c770734b3bb4d869",
        "rebuilt": "a52dd6678800379951a91c49662abb6dee3e987f170931d5cd6e604a890b46fb",
    },
)
DRIFT_EFFECT = (
    "only the minutes-source pin (e6796337... -> e289aa90..., the committed "
    "file's actual hash) breaks #572 verification of the certified record on "
    "current code; the comparator-manifest and rehearsal digests are the "
    "known per-run values documented in #572. Every decision, prerequisite, "
    "sample-size and scorer field is identical between the two records."
)

_SHA256_CHARS = frozenset("0123456789abcdef")


class DecisionInconsistentError(ValueError):
    """Bound inputs disagree, or a go input was supplied: no decision emitted."""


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
        raise DecisionInconsistentError(f"{label} differs: {actual!r} != {expected!r}")


# --- per-output evidence links (bound by reference; studies not recomputed) -----
OUTPUT_EVIDENCE_LINKS: dict[str, tuple[dict[str, Any], ...]] = {
    "primary_game_margin": (
        {
            "issue": 570,
            "doc": "docs/research/m12-direct-margin-issue-570.md",
            "summary": (
                "retrospective: direct_game_trained does not beat the ten-arm "
                "(Gold pooled delta-RMSE +0.159, interval excludes 0; retain "
                "ten-arm); like-for-like vs minutes controls the on-court "
                "residual is supported, which is not a prospective claim"
            ),
        },
        {
            "issue": 571,
            "doc": "docs/research/m12-frozen-candidate-issue-571.md",
            "summary": (
                "retrospective common set: direct +0.155 [-0.035,+0.339] and "
                "simulated +1.647 [+1.052,+2.224] vs ten-arm fail the frozen "
                "gates; selection null_insufficient_evidence, ten-arm retained"
            ),
        },
        {
            "issue": 572,
            "doc": "docs/research/m12-preregistration-issue-572.md",
            "summary": "readiness_no_go: no qualifying challenger, no live producers, precision inadequate",
        },
        {
            "issue": 573,
            "doc": "docs/research/m12-cohort-issue-573.md",
            "summary": "skipped trial: zero forecasts collected, zero dates enrolled by construction",
        },
    ),
    "player_line": (
        {
            "issue": 557,
            "doc": "docs/research/m12-player-lines-issue-557.md",
            "summary": "retain neutral_309 baseline; recent-rate candidates lose on Gold pooled",
        },
        {
            "issue": 558,
            "doc": "docs/research/m12-shot-allocation-issue-558.md",
            "summary": "retain neutral baselines; vacancy/conversion steps lose as shipped",
        },
        {
            "issue": 559,
            "doc": "docs/research/m12-rebound-assist-issue-559.md",
            "summary": "retain direct recent rates for rebounds/assists; role variant not adopted",
        },
        {
            "issue": 560,
            "doc": "docs/research/m12-sparse-defense-issue-560.md",
            "summary": "retain neutral_309 for steals/blocks/PF; exposure_adj is fallback only",
        },
    ),
    "pace": (
        {
            "issue": 553,
            "doc": "docs/research/m12-pace-forecast.md",
            "summary": "retain simple rolling team pace; dated candidate does not beat it, coverage below 95% gate",
        },
        {
            "issue": 552,
            "doc": "docs/research/pace-four-factors.md",
            "summary": "pace/Four-Factors reconciliation governing per-48 comparators",
        },
    ),
    "team_factor_rates": (
        {
            "issue": 554,
            "doc": "docs/research/m12-shooting-issue-554.md",
            "summary": "keep prior-season league average as shooting benchmark; chart models worse on eFG",
        },
        {
            "issue": 555,
            "doc": "docs/research/m12-events.md",
            "summary": "turnover/free-throw/continuation event channels (development evidence)",
        },
        {
            "issue": 556,
            "doc": "docs/research/m12-team-issue-556.md",
            "summary": "direct control kept; detailed component estimate loses on margin in every set",
        },
    ),
    "predictive_player_rating": (
        {
            "issue": 548,
            "doc": "docs/research/m12-impact-issue-548.md",
            "summary": (
                "daily predictive impact is retrospective development replay "
                "only; no prospective claim, not qualified under the #572 "
                "generic gate"
            ),
        },
    ),
    "minutes": (
        {
            "issue": 545,
            "doc": "docs/research/issue-545-availability-calibration.md",
            "summary": (
                "retain simple probabilities where calibration/effective sample "
                "fails; retrospective calibration only, #544 untouched"
            ),
        },
        {
            "issue": 543,
            "doc": "docs/research/m12-role-minutes-dev-screen.md",
            "summary": "historical role-substitution screen; entry shares only, no prospective minutes claim",
        },
    ),
    "descriptive_ratings": (
        {
            "issue": 551,
            "doc": "docs/research/m12-descriptive-issue-551.md",
            "summary": (
                "descriptive estimator supported as period accounting; "
                "within-period held-out arm was worse than the uniform "
                "anchor (+3.81 MSE), so no predictive adoption follows"
            ),
        },
    ),
}
SECONDARY_OUTPUT_ORDER: tuple[str, ...] = (
    "player_line",
    "pace",
    "team_factor_rates",
    "predictive_player_rating",
    "minutes",
)
EXPECTED_OUTPUTS: frozenset[str] = frozenset(
    {"primary_game_margin", "descriptive_ratings", *SECONDARY_OUTPUT_ORDER}
)

DESCRIPTIVE_SUPPORTED_CLAIM = (
    "Supported exactly as a descriptive, in-period accounting claim: for a "
    "selected completed period (retrospective mode) and season-to-date "
    "as-of mode, net impact per 100 equals offensive plus defensive per 100 "
    "exactly, each side decomposes into prior plus residual under the "
    "disclosed centering/ridge choices, and cumulative value versus the "
    "league-average and replacement baselines reconciles to team totals "
    "in the #551 evidence. That supports describing realised period "
    "contribution under those stated choices."
)
DESCRIPTIVE_NOT_SUPPORTED = (
    "Not supported: any predictive or pregame adoption claim, any causal "
    "claim, and any superiority over the #41 uniform anchor (#551 "
    "within-period held-out descriptive minus anchor was +3.81 MSE, week "
    "95% CI [+0.88, +6.70]). Predictive ratings remain the separate #548 "
    "secondary output above."
)

NEW_COHORT_REQUIREMENTS: tuple[str, ...] = (
    "a qualifying challenger passing the #571-style computable gates on a "
    "prospective (>=95% paired coverage) set, pinned at the frozen T-30 "
    "origin, with gate-4 independent reproduction",
    "live 2026-27 producers for all nine retrospective-only ten-arm arms "
    "(or a separately registered comparator decision replacing the ten-arm "
    "hurdle), plus confirmed EI refresh-config equivalence or ten-arm live "
    "producers if EI is to count as the frozen arm",
    "a qualified live matched-minutes producer respecting the #542-#544 "
    "separation (the minutes experiment's own enrollment stays separate)",
    "a precision-feasible sample: >=12,630 paired games at the 0.05-point "
    "contract floor (or >=1,627 at a 1% relative effect under the adopted "
    "anchor) — i.e. a multi-season window or a formally amended stated "
    "effect via a fresh preregistration; no extension of a started window",
    "a fresh sealed manifest, independently reviewed with gate-4 "
    "reproduction, with the schedule denominator pinned and timestamped "
    "before the first origin and all games strictly after registration",
)

# --- #48 reconciliation registry (curated from gh reads at AS_OF_DATE) ------------
# state: closed = gh CLOSED (or merged PR for integration rows), open = gh OPEN,
# blocked = open and gated on prerequisites recorded in the note. The module
# never calls gh; this data is the as-of snapshot and is hash-bound in the
# decision record so any edit is tamper-evident.
_REGISTRY_ROWS: tuple[tuple[int, str, str, str, str], ...] = (
    (
        535,
        "closed",
        "sub_issue",
        "docs/research/m12-contract.md",
        "targets/clocks/acceptance rules",
    ),
    (
        536,
        "closed",
        "sub_issue",
        "docs/research/m12-reference-v1.md",
        "M11 ensemble reproduced, set locked",
    ),
    (
        537,
        "closed",
        "sub_issue",
        "docs/research/m12-point-in-time-manifest.md",
        "point-in-time manifest",
    ),
    (
        538,
        "closed",
        "sub_issue",
        "docs/research/issue-538-postgame-verification.md",
        "tip clocks + postgame labels",
    ),
    (
        539,
        "closed",
        "sub_issue",
        "docs/research/m12-pregame-input-snapshot-539.md",
        "as-of snapshot validation",
    ),
    (
        540,
        "closed",
        "sub_issue",
        "docs/research/m12-delivery-rehearsal.md",
        "delivery rehearsal receipts",
    ),
    (
        541,
        "closed",
        "sub_issue",
        "docs/research/m12-prospective-qualification.md; PR #590",
        "ten-arm retrospectively rehearsable only; ei conditionally_ready",
    ),
    (
        542,
        "closed",
        "sub_issue",
        "docs/research/m12-minutes-protocol.md",
        "third minutes arm specified",
    ),
    (
        543,
        "closed",
        "sub_issue",
        "docs/research/m12-role-minutes-dev-screen.md",
        "replacement-minutes screen (historical)",
    ),
    (
        544,
        "blocked",
        "sub_issue",
        "",
        "open: gated on witnessed rolling stints, independent registration, separate enrollment authorization",
    ),
    (
        545,
        "closed",
        "sub_issue",
        "docs/research/issue-545-availability-calibration.md; PR #593",
        "play/start + conditional minutes calibration",
    ),
    (546, "closed", "sub_issue", "docs/research/m12-player-skills-546.md", "daily player skills"),
    (
        547,
        "closed",
        "sub_issue",
        "docs/research/m12-luck-issue-547.md",
        "shooting-luck target isolation",
    ),
    (
        548,
        "closed",
        "sub_issue",
        "docs/research/m12-impact-issue-548.md; PR #598",
        "daily predictive impact (development)",
    ),
    (
        549,
        "closed",
        "sub_issue",
        "docs/research/m12-defense-swaps-issue-549.md; PR #604",
        "defensive component swaps",
    ),
    (
        550,
        "closed",
        "sub_issue",
        "docs/research/m12-ablations-issue-550.md; PR #606",
        "mechanism ablations",
    ),
    (
        551,
        "closed",
        "sub_issue",
        "docs/research/m12-descriptive-issue-551.md; PR #605",
        "descriptive impact (separate claim class)",
    ),
    (
        552,
        "closed",
        "sub_issue",
        "docs/research/pace-four-factors.md",
        "pace/Four-Factors reconciliation",
    ),
    (
        553,
        "closed",
        "sub_issue",
        "docs/research/m12-pace-forecast.md",
        "pace forecast; rolling retained",
    ),
    (
        554,
        "closed",
        "sub_issue",
        "docs/research/m12-shooting-issue-554.md; PR #585",
        "shot mix/eFG; prior-season benchmark kept",
    ),
    (555, "closed", "sub_issue", "docs/research/m12-events.md", "turnover/FT/continuation events"),
    (
        556,
        "closed",
        "sub_issue",
        "docs/research/m12-team-issue-556.md; PR #586",
        "team components; direct control kept",
    ),
    (
        557,
        "closed",
        "sub_issue",
        "docs/research/m12-player-lines-issue-557.md",
        "player-line baselines; neutral_309 retained",
    ),
    (
        558,
        "closed",
        "sub_issue",
        "docs/research/m12-shot-allocation-issue-558.md; PR #597",
        "shot allocation; neutral retained",
    ),
    (
        559,
        "closed",
        "sub_issue",
        "docs/research/m12-rebound-assist-issue-559.md",
        "rebound/assist allocation; direct rates retained",
    ),
    (
        560,
        "closed",
        "sub_issue",
        "docs/research/m12-sparse-defense-issue-560.md; PR #591",
        "sparse defense; neutral_309 retained",
    ),
    (
        561,
        "closed",
        "sub_issue",
        "docs/research/game-context-ledger.md; PR #587",
        "schedule-effects tests over M11",
    ),
    (
        562,
        "closed",
        "sub_issue",
        "docs/research/m12-coach-tendencies.md; PR #592",
        "coaching-tendency tests",
    ),
    (
        563,
        "closed",
        "sub_issue",
        "docs/research/referee-assignment-evidence.md",
        "referee evidence qualification",
    ),
    (
        564,
        "closed",
        "sub_issue",
        "docs/research/referee-effects.md; PR #594",
        "referee partial-pooling tests",
    ),
    (
        565,
        "closed",
        "sub_issue",
        "docs/research/m12-complementarity-issue-565.md; PR #601",
        "lineup complementarity (descriptive)",
    ),
    (
        566,
        "closed",
        "sub_issue",
        "docs/research/m12-style-interactions-issue-566.md; PR #600",
        "opponent-style interactions",
    ),
    (
        567,
        "closed",
        "sub_issue",
        "docs/research/m12-rotations-issue-567.md; PR #599",
        "joint rotation sampler",
    ),
    (
        568,
        "closed",
        "sub_issue",
        "docs/research/m12-simulation-issue-568.md; PR #610",
        "joint game simulation (provisional)",
    ),
    (
        569,
        "closed",
        "sub_issue",
        "docs/research/m12-player-sim-issue-569.md; PR #613",
        "player-line reconciliation; deterministic means retained",
    ),
    (
        570,
        "closed",
        "sub_issue",
        "docs/research/m12-direct-margin-issue-570.md; PR #603",
        "direct margin; ten-arm retained retrospectively",
    ),
    (
        571,
        "open",
        "sub_issue",
        "docs/research/m12-frozen-candidate-issue-571.md; PR #614",
        "code merged; issue open, selection null, gate-4 pending",
    ),
    (
        572,
        "closed",
        "sub_issue",
        "docs/research/m12-preregistration-issue-572.md; PR #616",
        "preregistration; readiness no-go",
    ),
    (
        573,
        "closed",
        "sub_issue",
        "docs/research/m12-cohort-issue-573.md; PR #617 merged (2656997b)",
        "skipped trial recorded; cohort guard merged via PR #617, closed 2026-12-13",
    ),
    (
        574,
        "open",
        "sub_issue",
        "docs/research/m12-decision-issue-574.md",
        "this decision; branch codex/m12-574",
    ),
    (575, "closed", "integration_pr", "PR #575 (merged, per #48 body)", "first-wave integration"),
    (577, "closed", "integration_pr", "PR #577 (merged, per #48 body)", "pace targets"),
    (578, "closed", "integration_pr", "PR #578 (merged, per #48 body)", "minutes protocol"),
    (
        582,
        "closed",
        "integration_pr",
        "PR #582 (merged, per #48 body)",
        "minutes/pace/referee integration",
    ),
    (
        583,
        "closed",
        "integration_pr",
        "PR #583 (merged, per #48 body)",
        "M11 locks + substitution shares",
    ),
    (
        584,
        "closed",
        "integration_pr",
        "PR #584 (merged, per #48 body)",
        "witnessed delivery rehearsal",
    ),
    (585, "closed", "integration_pr", "PR #585 (merged)", "#552-#555 component benchmarks"),
    (
        586,
        "closed",
        "integration_pr",
        "PR #586 (merged, per #48 body)",
        "team comparison (direct ridge lowest margin MAE)",
    ),
    (
        587,
        "closed",
        "integration_pr",
        "PR #587 (merged, per #48 body)",
        "player-stat baselines + schedule tests",
    ),
    (
        588,
        "closed",
        "integration_pr",
        "PR #588 (merged, per #48 body)",
        "#546+#547 talent integration",
    ),
    (
        596,
        "closed",
        "integration_pr",
        "PR #596 (merged, per #48 body)",
        "#589 fallback/uncertainty resolution",
    ),
)
RECONCILIATION_REGISTRY: tuple[dict[str, Any], ...] = tuple(
    {"issue": issue, "state": state, "kind": kind, "source": source, "note": note}
    for issue, state, kind, source, note in _REGISTRY_ROWS
)
EXPECTED_REGISTRY_ISSUES: frozenset[int] = frozenset(
    {*range(535, 575), 575, 577, 578, 582, 583, 584, 585, 586, 587, 588, 596}
)


def _validate_registry() -> dict[str, int]:
    issues = [int(row["issue"]) for row in RECONCILIATION_REGISTRY]
    if set(issues) != set(EXPECTED_REGISTRY_ISSUES) or len(issues) != len(set(issues)):
        raise DecisionInconsistentError(
            "reconciliation registry does not cover the expected issue set"
        )
    counts = {"closed": 0, "open": 0, "blocked": 0}
    for row in RECONCILIATION_REGISTRY:
        if row["state"] not in counts:
            raise DecisionInconsistentError(f"registry row {row['issue']} has unknown state")
        if not str(row["note"]):
            raise DecisionInconsistentError(f"registry row {row['issue']} has an empty note")
        counts[str(row["state"])] += 1
    return {**counts, "total": len(issues)}


# --- candidate evidence extraction (#571 full-file and manifest-block shapes) -----
def _extract_candidate_evidence(evidence: Mapping[str, Any]) -> dict[str, Any]:
    core = evidence.get("core") if isinstance(evidence.get("core"), Mapping) else None
    if core is not None and isinstance(core.get("selection"), Mapping):
        selection = core["selection"]
        gates = core.get("gate_table") if isinstance(core.get("gate_table"), Mapping) else {}
        contrasts = core.get("contrasts_vs_ten_arm_week_primary")
        contrasts = contrasts if isinstance(contrasts, Mapping) else {}
        evaluated: dict[str, Any] = {}
        for arm in ("direct_game_trained", "simulated"):
            gate_raw = gates.get(arm)
            gate: Mapping[str, Any] = gate_raw if isinstance(gate_raw, Mapping) else {}
            contrast_raw = contrasts.get(f"{arm}_minus_ten_arm_reference")
            contrast: Mapping[str, Any] = contrast_raw if isinstance(contrast_raw, Mapping) else {}
            evaluated[arm] = {
                "passes_all_computable_gates": gate.get("passes_all_computable_gates"),
                "margin_rmse": gate.get("candidate_rmse"),
                "delta_rmse_vs_ten_arm": contrast.get("delta_rmse"),
                "delta_rmse_week_ci95": contrast.get("delta_rmse_ci95"),
                "relative_improvement": gate.get("relative_improvement"),
            }
        return {
            "selected_candidate": selection.get("selected_candidate"),
            "retained_reference": selection.get("retained_reference"),
            "reproduction_status": selection.get("reproduction_status"),
            "evaluated": evaluated,
        }
    if "selected_candidate" in evidence:
        evaluated_block = evidence.get("evaluated")
        if not isinstance(evaluated_block, Mapping):
            raise DecisionInconsistentError("candidate evidence block lacks its evaluated block")
        evaluated = {}
        for arm in ("direct_game_trained", "simulated"):
            entry = evaluated_block.get(arm)
            if not isinstance(entry, Mapping):
                raise DecisionInconsistentError(f"candidate evidence lacks {arm}")
            evaluated[arm] = {
                "passes_all_computable_gates": entry.get("passes_all_computable_gates"),
                "margin_rmse": entry.get("margin_rmse"),
                "delta_rmse_vs_ten_arm": entry.get("delta_rmse_vs_ten_arm"),
                "delta_rmse_week_ci95": entry.get("delta_rmse_ci95"),
                "relative_improvement": entry.get("relative_improvement"),
            }
        return {
            "selected_candidate": evidence.get("selected_candidate"),
            "retained_reference": evidence.get("retained_reference"),
            "reproduction_status": evidence.get("reproduction_status"),
            "evaluated": evaluated,
        }
    raise DecisionInconsistentError("candidate evidence has neither #571 file nor block shape")


def _check_candidate_evidence(
    verified: Mapping[str, Any],
    evidence: Mapping[str, Any],
    evidence_sha256: str,
    *,
    synthetic: bool,
) -> dict[str, Any]:
    if not _is_sha256(evidence_sha256):
        raise DecisionInconsistentError(
            f"candidate evidence sha256 is not a digest: {evidence_sha256!r}"
        )
    manifest_block = _nested(verified, "candidate", "selection_evidence_571")
    if not isinstance(manifest_block, Mapping):
        raise DecisionInconsistentError("verified manifest lacks its #571 selection evidence block")
    _require_eq(
        "candidate evidence sha256 vs manifest pin",
        evidence_sha256,
        str(manifest_block.get("evidence_sha256") or ""),
    )
    if not synthetic:
        _require_eq(
            "candidate evidence sha256 vs code-owned #571 pin",
            evidence_sha256,
            CANDIDATE_EVIDENCE_571_SHA256,
        )
    extracted = _extract_candidate_evidence(evidence)
    if extracted["selected_candidate"] != SELECTED_NONE:
        raise DecisionInconsistentError(
            "selected_candidate is not null_insufficient_evidence; "
            "this builder refuses to emit an adoption decision from these inputs"
        )
    _require_eq("retained reference", extracted["retained_reference"], "ten_arm_reference")
    _require_eq(
        "reproduction status",
        extracted["reproduction_status"],
        "pending_external_reproduction",
    )
    _require_eq(
        "manifest selected_candidate", manifest_block.get("selected_candidate"), SELECTED_NONE
    )
    for arm in ("direct_game_trained", "simulated"):
        entry = extracted["evaluated"].get(arm, {})
        if entry.get("passes_all_computable_gates") is not False:
            raise DecisionInconsistentError(f"{arm} does not record failing gates in #571 evidence")
        manifest_entry = _nested(manifest_block, "evaluated", arm)
        if isinstance(manifest_entry, Mapping) and (
            manifest_entry.get("passes_all_computable_gates") is not False
        ):
            raise DecisionInconsistentError(
                f"manifest #571 block for {arm} does not record failing gates"
            )
    return {
        "evidence_sha256": evidence_sha256,
        "selected_candidate": extracted["selected_candidate"],
        "retained_reference": extracted["retained_reference"],
        "reproduction_status": extracted["reproduction_status"],
        "evaluated": extracted["evaluated"],
        "repair_evidence_sha256_reference": CANDIDATE_EVIDENCE_571_REPAIR_SHA256_REFERENCE,
    }


# --- skipped-trial record checks -----------------------------------------------------
def _check_skipped_record(
    record: Mapping[str, Any], verified: Mapping[str, Any], *, synthetic: bool
) -> dict[str, Any]:
    payload = {str(k): v for k, v in record.items()}
    stored = payload.pop("record_sha256", None)
    if stored is None or records_digest(payload) != stored:
        raise DecisionInconsistentError("skipped-trial record differs from its canonical digest")
    if not synthetic:
        _require_eq("skipped record sha256", str(stored), EXPECTED_SKIPPED_RECORD_SHA256)
    readiness = verified.get("readiness")
    if not isinstance(readiness, Mapping):
        raise DecisionInconsistentError("verified manifest lacks its readiness block")
    _require_eq(
        "skipped record manifest", record.get("manifest_sha256"), verified.get("manifest_sha256")
    )
    _require_eq("skipped record decision", record.get("decision"), "readiness_no_go")
    _require_eq(
        "manifest decision vs skipped record", readiness.get("decision"), record.get("decision")
    )
    if record.get("enroll") is not False:
        raise DecisionInconsistentError("skipped record must record enroll=false")
    _require_eq("forecasts collected", record.get("forecasts_collected"), 0)
    _require_eq("receipts written", record.get("receipts_written"), 0)
    _require_eq("dates enrolled", record.get("dates_enrolled"), [])
    missing = [str(m) for m in readiness.get("missing_prerequisites", [])]
    _require_eq(
        "missing prerequisites verbatim vs manifest",
        [str(m) for m in record.get("missing_prerequisites", [])],
        missing,
    )
    if isinstance(record.get("prerequisites"), Mapping):
        _require_eq(
            "skipped prerequisites vs manifest",
            dict(record["prerequisites"]),
            dict(readiness.get("prerequisites", {})),
        )
    sample = verified.get("sample_size")
    if not isinstance(sample, Mapping):
        raise DecisionInconsistentError("verified manifest lacks its sample-size block")
    record_sample = record.get("sample_precision")
    if isinstance(record_sample, Mapping):
        for key in (
            "required_games_at_contract_floor",
            "required_games_at_1pct_relative",
            "remaining_games_upper_bound",
            "precision_adequate",
            "adopted_anchor_source",
        ):
            _require_eq(f"skipped sample_precision {key}", record_sample.get(key), sample.get(key))
    return {
        "record_sha256": str(stored),
        "manifest_sha256": str(record.get("manifest_sha256") or ""),
        "decision": str(record.get("decision") or ""),
        "forecasts_collected": 0,
        "receipts_written": 0,
        "dates_enrolled": [],
        "missing_prerequisites_verbatim": missing,
    }


# --- #541 ten-arm readiness and sample precision --------------------------------------
def _check_ten_arm_readiness(verified: Mapping[str, Any]) -> dict[str, Any]:
    statuses = _nested(verified, "controls", "ten_arm_reference", "statuses")
    if not isinstance(statuses, Mapping) or not statuses:
        raise DecisionInconsistentError("verified manifest lacks ten-arm statuses")
    summary: dict[str, Any] = {}
    for arm in sorted(str(a) for a in statuses):
        row = statuses[arm]
        if not isinstance(row, Mapping):
            raise DecisionInconsistentError(f"ten-arm status for {arm} is not a mapping")
        summary[arm] = {
            "decision": str(row.get("decision", "")),
            "prospective_ready": bool(row.get("prospective_ready", False)),
            "conditionally_ready": bool(row.get("conditionally_ready", False)),
            "reasons": [str(r) for r in row.get("reasons", []) or []],
        }
    if len(summary) != 10:
        raise DecisionInconsistentError(f"expected ten arms in #541 readiness, got {len(summary)}")
    prospective = sorted(a for a, r in summary.items() if r["decision"] == "prospective_ready")
    retrospective = sorted(a for a, r in summary.items() if r["decision"] == "retrospective_only")
    conditional = sorted(a for a, r in summary.items() if r["decision"] == "conditionally_ready")
    if prospective:
        raise DecisionInconsistentError(
            f"arms claim prospective_ready {prospective} despite the readiness no-go"
        )
    ei = summary.get("ei_daily", {})
    if ei.get("decision") != "conditionally_ready":
        raise DecisionInconsistentError(
            "ei_daily must be conditionally_ready (blocked) on this record"
        )
    if EI_REFRESH_EQUIVALENCE_REASON not in ei.get("reasons", []):
        raise DecisionInconsistentError(
            "ei_daily lacks the refresh-config equivalence blocking reason"
        )
    return {
        "arms": summary,
        "prospective_ready_arms": prospective,
        "retrospective_only_arms": retrospective,
        "conditionally_ready_arms": conditional,
        "ei_daily_decision": ei["decision"],
        "ei_blocking_reason_present": True,
        "ei_blocking_reason": EI_REFRESH_EQUIVALENCE_REASON,
    }


def _recompute_sample_precision(verified: Mapping[str, Any]) -> dict[str, Any]:
    sample = verified.get("sample_size")
    if not isinstance(sample, Mapping) or not isinstance(sample.get("anchors"), Sequence):
        raise DecisionInconsistentError("verified manifest lacks sample-size anchors")
    plan = sample_size_plan(
        [dict(a) for a in sample["anchors"]],
        remaining_games_upper_bound=int(sample["remaining_games_upper_bound"]),
        power=float(sample["power"]),
    )
    for key in (
        "required_games_at_contract_floor",
        "required_games_at_1pct_relative",
        "remaining_games_upper_bound",
        "precision_adequate",
        "adopted_anchor_source",
    ):
        _require_eq(f"sample precision recomputation {key}", sample.get(key), plan.get(key))
    return {
        "required_games_at_contract_floor": plan["required_games_at_contract_floor"],
        "required_games_at_1pct_relative": plan["required_games_at_1pct_relative"],
        "remaining_games_upper_bound": plan["remaining_games_upper_bound"],
        "precision_adequate": plan["precision_adequate"],
        "adopted_anchor_source": plan["adopted_anchor_source"],
        "required_weeks_at_contract_floor": plan["required_weeks_at_contract_floor"],
        "required_weeks_at_1pct_relative": plan["required_weeks_at_1pct_relative"],
    }


# --- certified-vs-rebuilt drift ---------------------------------------------------------
def _diff_leaves(certified: Any, rebuilt: Any, prefix: str = "") -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if isinstance(certified, Mapping) and isinstance(rebuilt, Mapping):
        for key in sorted(set(certified) | set(rebuilt)):
            path = f"{prefix}.{key}" if prefix else str(key)
            out.extend(_diff_leaves(certified.get(key), rebuilt.get(key), path))
    elif isinstance(certified, list) and isinstance(rebuilt, list):
        for index, (left, right) in enumerate(zip(certified, rebuilt, strict=False)):
            out.extend(_diff_leaves(left, right, f"{prefix}[{index}]"))
        if len(certified) != len(rebuilt):
            out.append(
                {"field": prefix, "certified": "<length differs>", "rebuilt": "<length differs>"}
            )
    elif certified != rebuilt:
        out.append({"field": prefix, "certified": certified, "rebuilt": rebuilt})
    return out


def _bind_certified(
    verified: Mapping[str, Any],
    certified_manifest: Mapping[str, Any] | None,
    *,
    synthetic: bool,
) -> dict[str, Any]:
    if certified_manifest is None:
        return {
            "certified_manifest_sha256": CERTIFIED_MANIFEST_SHA256,
            "certified_manifest_file_sha256_reference": CERTIFIED_MANIFEST_FILE_SHA256,
            "binding_mode": "constant_reference_from_573_doc",
            "differing_fields": [dict(d) for d in DRIFT_FIELDS],
            "effect": DRIFT_EFFECT,
        }
    payload = {str(k): v for k, v in certified_manifest.items()}
    stored = payload.pop("manifest_sha256", None)
    if stored is None or records_digest(payload) != stored:
        raise DecisionInconsistentError("certified manifest differs from its canonical digest")
    diff = _diff_leaves(dict(certified_manifest), dict(verified))
    if synthetic:
        return {
            "certified_manifest_sha256": str(stored),
            "certified_manifest_file_sha256_reference": None,
            "binding_mode": "supplied_synthetic_fixture",
            "differing_fields": diff,
            "effect": DRIFT_EFFECT,
        }
    _require_eq("certified manifest sha256", str(stored), CERTIFIED_MANIFEST_SHA256)
    expected = [
        {"field": d["field"], "certified": d["certified"], "rebuilt": d["rebuilt"]}
        for d in DRIFT_FIELDS
    ]
    if sorted(diff, key=lambda d: str(d["field"])) != sorted(
        expected, key=lambda d: str(d["field"])
    ):
        raise DecisionInconsistentError(
            f"certified-vs-rebuilt diff is not exactly the six disclosed fields: {diff!r}"
        )
    return {
        "certified_manifest_sha256": CERTIFIED_MANIFEST_SHA256,
        "certified_manifest_file_sha256_reference": CERTIFIED_MANIFEST_FILE_SHA256,
        "binding_mode": "supplied_artifact_recomputed_diff",
        "differing_fields": diff,
        "effect": DRIFT_EFFECT,
    }


# --- decision table -----------------------------------------------------------------------
def _decision_table(
    verified: Mapping[str, Any], candidate: Mapping[str, Any], prerequisites: Mapping[str, Any]
) -> list[dict[str, Any]]:
    claims = _nested(verified, "secondary_claims", "claims")
    if not isinstance(claims, Mapping):
        raise DecisionInconsistentError("verified manifest lacks its secondary-claims registry")
    if set(str(k) for k in claims) != set(SECONDARY_OUTPUT_ORDER):
        raise DecisionInconsistentError(
            f"secondary registry outputs {sorted(str(k) for k in claims)} != expected "
            f"{sorted(SECONDARY_OUTPUT_ORDER)}"
        )
    primary_reasons: list[str] = []
    if not prerequisites.get("qualifying_candidate", False):
        primary_reasons.append(
            "no qualifying challenger: #571 selection is null_insufficient_evidence"
        )
    if not prerequisites.get("comparable_on_time_forecasts", False):
        primary_reasons.append(
            "no comparable on-time forecasts for every primary arm: nine ten-arm arms "
            "are retrospective_only, ei_daily is conditionally_ready only, and the "
            "matched-minutes variant is not prospectively qualified"
        )
    if not prerequisites.get("sample_precision_adequate", False):
        primary_reasons.append("sample precision inadequate for the remaining schedule")
    primary_reasons.append(
        "no prospective cohort was enrolled (#573 skipped trial, zero forecasts)"
    )
    evaluated = candidate.get("evaluated", {})
    rows: list[dict[str, Any]] = [
        {
            "output": "primary_game_margin",
            "claim_class": "primary_prospective_registered_572",
            "verdict": PRIMARY_VERDICT,
            "retained_reference": "ten_arm_reference",
            "prospective_comparison_vs_both_controls": (
                "impossible_on_this_record: no enrolled cohort and no live "
                "producer for either the frozen ten-arm reference or the "
                "same-minutes variant, so neither registered contrast can be "
                "computed prospectively"
            ),
            "retrospective_development_evidence": {
                "vs_ten_arm_reference_571": evaluated,
                "vs_matched_minutes_controls_570_571": (
                    "#570 like-for-like pairs support residual value vs minutes "
                    "controls in Gold folds while the direct arm loses to the "
                    "ten-arm; #571 minutes-matched controls are reported only, "
                    "never selectable, and fail the frozen gates"
                ),
                "label": "retrospective_development_only_not_prospective_evidence",
            },
            "rationale": primary_reasons,
            "evidence_links": [dict(link) for link in OUTPUT_EVIDENCE_LINKS["primary_game_margin"]],
        }
    ]
    for output in SECONDARY_OUTPUT_ORDER:
        claim = claims[output]
        if not isinstance(claim, Mapping):
            raise DecisionInconsistentError(f"secondary claim {output} is not a mapping")
        rows.append(
            {
                "output": output,
                "claim_class": "secondary_registered_572",
                "verdict": "development_only",
                "registered_status_from_572": str(claim.get("status", "")),
                "denominator": claim.get("denominator"),
                "metric": claim.get("metric"),
                "controls": claim.get("controls"),
                "rationale": [
                    "none qualified under the #572 generic gate and no separate "
                    "prospective registration exists; unregistered outputs stay "
                    "development-only"
                ],
                "evidence_links": [dict(link) for link in OUTPUT_EVIDENCE_LINKS[output]],
            }
        )
    rows.append(
        {
            "output": "descriptive_ratings",
            "claim_class": "descriptive_retrospective_separate",
            "verdict": "development_only",
            "supported_claim": DESCRIPTIVE_SUPPORTED_CLAIM,
            "not_supported": DESCRIPTIVE_NOT_SUPPORTED,
            "rationale": [
                "separate claim class from predictive ratings (#548): supported "
                "as descriptive period accounting only, with no predictive "
                "adoption"
            ],
            "evidence_links": [dict(link) for link in OUTPUT_EVIDENCE_LINKS["descriptive_ratings"]],
        }
    )
    return rows


# --- builder ------------------------------------------------------------------------------
def build_decision(
    *,
    manifest: Mapping[str, Any],
    skipped_record: Mapping[str, Any],
    candidate_evidence: Mapping[str, Any],
    candidate_evidence_sha256: str,
    certified_manifest: Mapping[str, Any] | None = None,
    as_of_date: str = AS_OF_DATE,
) -> dict[str, Any]:
    """Recompute the M12 go/no-go decision from bound artifacts and seal it.

    Raises ``DecisionInconsistentError`` (a ``ValueError``) without emitting
    any record when a stored ``enroll_go`` is supplied, when the primary
    manifest fails #572 verification, or when any bound hash/field
    disagrees with its cross-checked counterpart.
    """
    try:
        date.fromisoformat(as_of_date)
    except ValueError as exc:
        raise DecisionInconsistentError(f"as_of_date is not an ISO date: {as_of_date!r}") from exc
    stored_readiness = manifest.get("readiness")
    if isinstance(stored_readiness, Mapping) and (
        stored_readiness.get("decision") == "enroll_go" or stored_readiness.get("enroll") is True
    ):
        raise DecisionInconsistentError(
            "input manifest claims enroll_go; this decision builder refuses "
            "inputs that would emit an adoption verdict"
        )
    verified = verify_manifest(manifest)
    readiness = verified.get("readiness")
    if not isinstance(readiness, Mapping) or readiness.get("decision") != "readiness_no_go":
        raise DecisionInconsistentError("verified manifest decision is not readiness_no_go")
    if readiness.get("enroll") is not False:
        raise DecisionInconsistentError("verified manifest must record enroll=false")
    synthetic = (
        _nested(verified, "controls", "ten_arm_reference", "pin_source") == SYNTHETIC_PIN_SOURCE
    )
    if not synthetic:
        _require_eq(
            "primary manifest sha256 (rebuilt #573 artifact)",
            str(verified.get("manifest_sha256") or ""),
            REBUILT_MANIFEST_SHA256,
        )
    candidate = _check_candidate_evidence(
        verified, candidate_evidence, candidate_evidence_sha256, synthetic=synthetic
    )
    skipped = _check_skipped_record(skipped_record, verified, synthetic=synthetic)
    ten_arm = _check_ten_arm_readiness(verified)
    sample_precision = _recompute_sample_precision(verified)
    certified = _bind_certified(verified, certified_manifest, synthetic=synthetic)
    prerequisites = readiness.get("prerequisites")
    prerequisites = prerequisites if isinstance(prerequisites, Mapping) else {}
    table = _decision_table(verified, candidate, prerequisites)
    registry_counts = _validate_registry()
    primary_raw = verified.get("primary")
    primary: Mapping[str, Any] = primary_raw if isinstance(primary_raw, Mapping) else {}
    thresholds = {
        "primary_metric": primary.get("metric"),
        "practical_thresholds": primary.get("practical_thresholds"),
        "coverage_and_weeks": primary.get("coverage_and_weeks"),
        "safeguards": primary.get("safeguards"),
        "interval": primary.get("interval"),
        "generic_gate_for_secondary_outputs": _nested(
            verified, "secondary_claims", "generic_gate_for_separate_registration"
        ),
        "compute_caps": verified.get("compute_caps"),
        "clocks": verified.get("clocks"),
        "reduced_diagnostic_disclaimer": _nested(readiness, "reduced_diagnostic", "disclaimer"),
    }
    record: dict[str, Any] = {
        "version": VERSION,
        "issue": ISSUE,
        "kind": "m12_go_no_go_decision",
        "evidence_label": EVIDENCE_LABEL,
        "as_of_date": as_of_date,
        "synthetic_fixture": synthetic,
        "decision_summary": {
            "overall": "no_go_no_adoption",
            "primary_verdict": PRIMARY_VERDICT,
            "adopt_any_output": False,
            "deployment_authorized": False,
            "promotion_authorized": False,
            "note": (
                "no output is adopted. The primary prospective game-margin "
                "claim is inconclusive/no-go, all #572 secondary outputs are "
                "development-only, and descriptive ratings are supported only "
                "as descriptive period accounting. This decision authorizes "
                "no deployment, promotion or product work; any later product "
                "proposal is referred to #49."
            ),
        },
        "bound_inputs": {
            "manifest_572": {
                "manifest_sha256": str(verified.get("manifest_sha256") or ""),
                "pin_source": _nested(verified, "controls", "ten_arm_reference", "pin_source"),
                "decision": "readiness_no_go",
                "comparator_manifest_sha256": _nested(
                    verified, "controls", "ten_arm_reference", "comparator_manifest_sha256"
                ),
                **certified,
            },
            "candidate_evidence_571": candidate,
            "skipped_trial_573": skipped,
            "ten_arm_readiness_541": ten_arm,
            "sample_precision_recomputed": sample_precision,
            "thresholds_from_572_manifest": thresholds,
        },
        "decision_table": table,
        "reproduction": {
            "statement": (
                "fresh-reviewer reproduction is this builder itself: it "
                "re-verifies the #572 manifest, recomputes the #571/#573 "
                "hash bindings and sample precision from the bound "
                "artifacts, and re-derives every verdict. It is complemented "
                "by the independent adversarial review record on the #574 "
                "pull request (thresholds, calibration reporting, source "
                "lineage, subgroup-harm bounds, fallback and compute budgets "
                "are checked per output from the bound evidences above; no "
                "new fits are run here)."
            ),
            "checks": {
                "manifest_572_verified_readiness_no_go": True,
                "candidate_evidence_571_hash_and_null_selection": True,
                "skipped_trial_573_hash_and_zero_collection": True,
                "ten_arm_541_ei_conditionally_ready_blocking_reason_present": True,
                "sample_precision_recomputed_from_manifest_anchors": True,
                "certified_and_rebuilt_manifests_both_bound_with_drift": True,
                "registry_48_covers_expected_issue_set": True,
            },
            "subgroup_harm_and_calibration": (
                "prospective subgroup/calibration scoring does not exist on "
                "this record (no cohort); the registered bounds (safety-slice "
                "<=2% relative increase, 10 calibration bins, log-loss/mean-"
                "error/home-win-bias safeguards) are carried verbatim from "
                "the verified #572 manifest thresholds above, with "
                "retrospective safety-slice results bound by reference "
                "from #570/#571"
            ),
            "fallback": (
                "the frozen ten-arm reference is retained as the hurdle and "
                "the component incumbents named in each evidence link "
                "(neutral_309, direct recent rates, rolling pace) remain "
                "the development fallbacks; the #541 reduced diagnostic "
                "cannot support a beat-the-ten-arm claim (disclaimer bound "
                "in thresholds_from_572_manifest)"
            ),
        },
        "reconciliation_48": {
            "as_of_date": as_of_date,
            "registry": [dict(row) for row in RECONCILIATION_REGISTRY],
            "counts": registry_counts,
            "expected_issues_sorted": sorted(EXPECTED_REGISTRY_ISSUES),
            "note": (
                "curated from gh issue/PR states at build time and encoded "
                "as data (the module makes no gh/network calls); #48 "
                "checklist boxes lag gh state for several closed sub-issues "
                "— the draft checklist update for the lead is in "
                "docs/agent-runs/2026-12-12-issue-574.md"
            ),
        },
        "limitations": {
            "missing_prerequisites_verbatim": skipped["missing_prerequisites_verbatim"],
            "drift_disclosure": {
                "certified_manifest_sha256": certified["certified_manifest_sha256"],
                "rebuilt_manifest_sha256": str(verified.get("manifest_sha256") or ""),
                "differing_fields": certified["differing_fields"],
                "effect": certified["effect"],
            },
            "unresolved_claims": [
                "primary prospective game-margin claim vs both controls: untested and left open (readiness failure; not demonstrated harm)",
                "minutes role-redistribution claim (#544): separate experiment, not enrolled, left open",
                "all #572 secondary outputs: development-only, prospectively unregistered",
                "gate-4 independent reproduction of any future challenger: pending",
                "EI refresh-config equivalence to the frozen M11 pin: unconfirmed",
            ],
            "rights": (
                "this decision grants no deployment, publication or product "
                "rights and changes no source restrictions; public delivery "
                "and any later product proposal belong to #49"
            ),
            "new_cohort_requirements": list(NEW_COHORT_REQUIREMENTS),
        },
        "referral_49": (
            "any later product proposal arising from M12 outputs is referred "
            "to #49; nothing in this decision authorizes it"
        ),
    }
    record["decision_sha256"] = records_digest(record)
    return record


def verify_decision(record: Mapping[str, Any]) -> dict[str, Any]:
    """Verify a sealed decision record (hash, registry, verdict table, no-go)."""
    payload = {str(k): v for k, v in record.items()}
    stored = payload.pop("decision_sha256", None)
    if stored is None or records_digest(payload) != stored:
        raise DecisionInconsistentError("decision record differs from its canonical digest")
    summary = payload.get("decision_summary")
    if not isinstance(summary, Mapping):
        raise DecisionInconsistentError("decision record lacks its summary block")
    if (
        summary.get("deployment_authorized") is not False
        or summary.get("adopt_any_output") is not False
    ):
        raise DecisionInconsistentError("decision record must authorize no deployment or adoption")
    if summary.get("primary_verdict") != PRIMARY_VERDICT:
        raise DecisionInconsistentError("primary verdict is not inconclusive_no_go")
    table = payload.get("decision_table")
    if not isinstance(table, list):
        raise DecisionInconsistentError("decision record lacks its decision table")
    outputs = {str(row.get("output")) for row in table if isinstance(row, Mapping)}
    if outputs != set(EXPECTED_OUTPUTS):
        raise DecisionInconsistentError(
            f"decision table outputs {sorted(outputs)} != expected complete set"
        )
    for row in table:
        if not isinstance(row, Mapping) or row.get("verdict") not in VERDICTS:
            raise DecisionInconsistentError("decision table carries a verdict outside the enum")
        if row.get("verdict") == "adopt":
            raise DecisionInconsistentError("decision table adopts an output on a no-go record")
        if row.get("output") == "primary_game_margin" and row.get("verdict") != PRIMARY_VERDICT:
            raise DecisionInconsistentError("primary row verdict is not inconclusive_no_go")
        if row.get("output") in SECONDARY_OUTPUT_ORDER and row.get("verdict") != "development_only":
            raise DecisionInconsistentError("secondary row is not development_only")
    reconciliation = payload.get("reconciliation_48")
    if not isinstance(reconciliation, Mapping):
        raise DecisionInconsistentError("decision record lacks #48 reconciliation")
    if [dict(r) for r in reconciliation.get("registry", [])] != [
        dict(r) for r in RECONCILIATION_REGISTRY
    ]:
        raise DecisionInconsistentError("#48 registry in record differs from the module registry")
    bound = payload.get("bound_inputs")
    if not isinstance(bound, Mapping):
        raise DecisionInconsistentError("decision record lacks bound inputs")
    manifest_bound = bound.get("manifest_572")
    skipped_bound = bound.get("skipped_trial_573")
    if not isinstance(manifest_bound, Mapping) or not isinstance(skipped_bound, Mapping):
        raise DecisionInconsistentError("decision record lacks bound manifest/skipped inputs")
    if manifest_bound.get("manifest_sha256") != skipped_bound.get("manifest_sha256"):
        raise DecisionInconsistentError(
            "bound manifest hash differs from the skipped-trial manifest hash"
        )
    if not payload.get("synthetic_fixture"):
        _require_eq(
            "bound manifest hash", manifest_bound.get("manifest_sha256"), REBUILT_MANIFEST_SHA256
        )
        _require_eq(
            "bound certified manifest hash",
            manifest_bound.get("certified_manifest_sha256"),
            CERTIFIED_MANIFEST_SHA256,
        )
        _require_eq(
            "bound skipped record hash",
            skipped_bound.get("record_sha256"),
            EXPECTED_SKIPPED_RECORD_SHA256,
        )
    candidate = bound.get("candidate_evidence_571")
    if not isinstance(candidate, Mapping) or candidate.get("selected_candidate") != SELECTED_NONE:
        raise DecisionInconsistentError("bound candidate selection is not null")
    if not payload.get("synthetic_fixture"):
        _require_eq(
            "bound candidate evidence hash",
            candidate.get("evidence_sha256"),
            CANDIDATE_EVIDENCE_571_SHA256,
        )
    return dict(record)


# --- CLI (refuse-overwrite output under /tmp) -------------------------------------------
def _validate_temp_output(output: Path) -> Path:
    resolved = output.resolve()
    if resolved.exists():
        raise FileExistsError(f"refusing to overwrite decision record: {resolved}")
    temp_roots = {
        Path(tempfile.gettempdir()).resolve(),
        Path("/tmp").resolve(),
        Path("/private/tmp").resolve(),
    }
    if not any(resolved.is_relative_to(root) for root in temp_roots):
        raise ValueError("decision output must be under a temp directory (/tmp)")
    for parent in Path(__file__).resolve().parents:
        if (parent / "pyproject.toml").is_file():
            if resolved.is_relative_to(parent):
                raise ValueError("decision output must be outside the repository (use /tmp)")
            break
    return resolved


def write_decision(record: Mapping[str, Any], output: Path) -> Path:
    """Write a verified decision record refuse-overwrite under /tmp."""
    verify_decision(record)
    resolved = _validate_temp_output(Path(output))
    resolved.parent.mkdir(parents=True, exist_ok=True)
    try:
        with resolved.open("x", encoding="utf-8") as handle:
            handle.write(json.dumps(dict(record), indent=2, sort_keys=True) + "\n")
    except FileExistsError:
        raise FileExistsError(f"refusing to overwrite decision record: {resolved}") from None
    return resolved


def _load_json(path: Path) -> dict[str, Any]:
    return dict(json.loads(path.read_text(encoding="utf-8")))


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--manifest", type=Path, required=True, help="verified #572 manifest JSON (rebuilt)"
    )
    parser.add_argument(
        "--certified-manifest",
        type=Path,
        default=None,
        help="optional certified #572 manifest JSON (drift recomputed)",
    )
    parser.add_argument(
        "--skipped-record", type=Path, required=True, help="#573 skipped-trial JSON"
    )
    parser.add_argument("--candidate-evidence", type=Path, required=True, help="#571 evidence JSON")
    parser.add_argument(
        "--output", type=Path, required=True, help="decision JSON under /tmp, must not exist"
    )
    args = parser.parse_args(argv)
    try:
        evidence_bytes = Path(args.candidate_evidence).read_bytes()
        record = build_decision(
            manifest=_load_json(Path(args.manifest)),
            skipped_record=_load_json(Path(args.skipped_record)),
            candidate_evidence=dict(json.loads(evidence_bytes)),
            candidate_evidence_sha256=hashlib.sha256(evidence_bytes).hexdigest(),
            certified_manifest=_load_json(Path(args.certified_manifest))
            if args.certified_manifest
            else None,
        )
        written = write_decision(record, Path(args.output))
    except (ValueError, OSError) as exc:
        print(f"decision refused: {exc}", file=sys.stderr)
        return 2
    bound = record["bound_inputs"]
    print(
        json.dumps(
            {
                "output": str(written),
                "decision_sha256": record["decision_sha256"],
                "primary_verdict": record["decision_summary"]["primary_verdict"],
                "manifest_sha256": bound["manifest_572"]["manifest_sha256"],
                "certified_manifest_sha256": bound["manifest_572"]["certified_manifest_sha256"],
                "skipped_record_sha256": bound["skipped_trial_573"]["record_sha256"],
                "candidate_evidence_sha256": bound["candidate_evidence_571"]["evidence_sha256"],
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
