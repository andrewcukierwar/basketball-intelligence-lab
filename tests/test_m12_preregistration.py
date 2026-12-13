"""Issue #572 preregistration fixtures (synthetic; no enrollment, no data files)."""

from __future__ import annotations

import copy
import math
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest

from bil.evaluation import m12_preregistration as mp

FAKE_SHA = "a" * 64
FAKE_MINUTES_IDENTITY: dict[str, Any] = {
    "availability_calibration_version": "availability-calibration-issue-545-v1",
    "rotations_version": "m12-rotations-issue-567-v1",
    "deterministic_control": "bil.models.m12_rotations.deterministic_control",
    "source_sha256": {"synthetic.py": "b" * 64},
    "source_sha256_digest": "c" * 64,
}


def _real_scorer_sha() -> str:
    import hashlib

    return hashlib.sha256(Path(mp.__file__).read_bytes()).hexdigest()


def _manifest(**overrides: Any) -> dict[str, Any]:
    """Honest-pin manifest: real scorer/minutes digests and committed-input pins.

    verify_manifest (non-synthetic) recomputes the scorer file hash and pins
    freeze/report/pace/anchors to code-owned constants, so test baselines must
    carry the real values; fabricated pins belong only to pin_source=
    "synthetic_fixture" manifests, which verify caps at no-go.
    """
    kwargs: dict[str, Any] = {
        "scorer_code_sha256": _real_scorer_sha(),
        "freeze_sha256": mp.EXPECTED_FREEZE_SHA256,
        "report_sha256": mp.EXPECTED_REPORT_SHA256,
        "comparator_pins_sha256": mp.EXPECTED_COMPARATOR_PINS_SHA256,
        "comparator_weights_sha256": mp.EXPECTED_COMPARATOR_WEIGHTS_SHA256,
        "comparator_manifest_sha256": FAKE_SHA,
        "pace": 99.92825203252032,
    }
    kwargs.update(overrides)
    return mp.seal_manifest(mp.build_preregistration_manifest(**kwargs))


def _phi(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


# --- sample-size math (known values, hand-derived) ---------------------------------


def test_required_games_known_value() -> None:
    # ((z_.975 + z_.80) * 50 / (2*14*0.14))^2 = (2.801585*50/3.92)^2 = 1276.9 -> 1277
    assert mp.required_games(50.0, 14.0, 0.14) == 1277
    # halving the effect quadruples the requirement (same SD/RMSE, up to ceiling)
    assert 4 * 1276 <= mp.required_games(50.0, 14.0, 0.07) <= 4 * 1277
    with pytest.raises(ValueError):
        mp.required_games(0.0, 14.0, 0.14)
    with pytest.raises(ValueError):
        mp.required_games(50.0, 14.0, 0.0)
    with pytest.raises(ValueError):
        mp.required_games(50.0, 14.0, 0.14, power=1.0)


def test_sd_recovered_from_published_ci_widths() -> None:
    # #571 week slice: width 0.374046..., n=300, control RMSE 14.11764 -> SD 46.67
    sd = mp.sd_paired_sqerr_from_width(0.3740462080063613, 300, 14.117640128799623)
    assert sd == pytest.approx(46.67, abs=0.05)
    with pytest.raises(ValueError):
        mp.sd_paired_sqerr_from_width(0.0, 300, 14.0)
    with pytest.raises(ValueError):
        mp.sd_paired_sqerr_from_width(0.37, 1, 14.0)


def test_sample_size_plan_adopts_conservative_anchor_and_fails_precision() -> None:
    plan = mp.sample_size_plan()
    assert plan["adopted_anchor_source"].startswith("#570 pooled-Gold")
    assert plan["adopted_sd_paired_sqerr_diff"] == pytest.approx(55.90, abs=0.05)
    assert plan["required_games_at_contract_floor"] == 12630
    assert plan["required_games_at_1pct_relative"] == 1627
    assert plan["required_weeks_at_contract_floor"] == 267
    assert plan["remaining_games_upper_bound"] == 927
    assert plan["precision_adequate"] is False
    assert plan["precision_adequate_at_contract_floor"] is False
    assert plan["precision_adequate_at_1pct_relative"] is False
    # even the most optimistic single anchor exceeds the hard remaining bound at 1%
    assert min(a["required_games_at_1pct_relative"] for a in plan["anchors"]) == 1076
    assert 1076 > plan["remaining_games_upper_bound"]


def test_sample_size_plan_precision_passes_with_fabricated_small_sd() -> None:
    """Synthetic anchor only: tiny paired SD + generous bound -> precision adequate."""
    anchors = [
        {
            "source": "synthetic fixture anchor",
            "cluster": "game",
            "n_games": 10000,
            "n_nonempty_weeks": None,
            "ci_width_points": 0.02,
            "control_rmse": 14.0,
        }
    ]
    plan = mp.sample_size_plan(anchors, remaining_games_upper_bound=5000)
    assert plan["precision_adequate"] is True
    assert plan["required_games_at_contract_floor"] <= 5000


# --- feature allowlist / leakage structure ------------------------------------------


@pytest.mark.parametrize(
    "feature",
    [
        "closing_spread",
        "market_moneyline",
        "external_live_darko_rating",
        "closing_quote",
        "actual_margin",
        "dk_odds",
        "some_unknown_field",
        "final_score",
    ],
)
def test_builder_rejects_external_market_and_unknown_features(feature: str) -> None:
    with pytest.raises(ValueError):
        mp.validate_features([*mp.ALLOWED_FEATURES, feature])
    with pytest.raises(ValueError):
        _manifest(features=[*mp.ALLOWED_FEATURES, feature])


def test_validate_features_rejects_empty_and_duplicates() -> None:
    with pytest.raises(ValueError):
        mp.validate_features([])
    with pytest.raises(ValueError):
        mp.validate_features([mp.ALLOWED_FEATURES[0], mp.ALLOWED_FEATURES[0]])


def test_external_field_in_input_dir_cannot_change_manifest() -> None:
    """Tampered external/market fields in a raw input mapping are projected away."""
    raw_clean = {name: 1.0 for name in mp.ALLOWED_FEATURES}
    raw_tampered = {
        **raw_clean,
        "closing_spread": -4.5,
        "external_live_rating": 12345.0,
        "moneyline_odds": 250,
    }
    projected_clean = mp.project_allowlisted_features(raw_clean)
    projected_tampered = mp.project_allowlisted_features(raw_tampered)
    assert projected_tampered == projected_clean == mp.ALLOWED_FEATURES
    # NOTE: equal manifest hashes here are near-tautological given equal projected
    # feature lists (the builder hashes only the validated allowlist). The real
    # checks are the projection equality above plus validate_features rejection
    # of the raw tampered names (test_builder_rejects_*).
    sealed_clean = _manifest(features=list(projected_clean))
    sealed_tampered = _manifest(features=list(projected_tampered))
    assert sealed_tampered["manifest_sha256"] == sealed_clean["manifest_sha256"]


# --- manifest determinism, sealing and tamper rejection ------------------------------


def test_manifest_hash_determinism_and_write_read_roundtrip(tmp_path: Path) -> None:
    first = _manifest()
    second = _manifest()
    assert first["manifest_sha256"] == second["manifest_sha256"]
    out = _tmp_out(tmp_path)
    out.unlink(missing_ok=True)
    unsealed = {k: v for k, v in first.items() if k != "manifest_sha256"}
    written = mp.write_manifest(unsealed, out)
    loaded = mp.read_manifest(written)
    assert loaded["manifest_sha256"] == first["manifest_sha256"]
    with pytest.raises(ValueError, match="verwrite"):
        mp.write_manifest(unsealed, written)
    written.unlink(missing_ok=True)


def _tmp_out(tmp_path: Path) -> Path:
    import tempfile

    return Path(tempfile.gettempdir()) / f"bil572-test-{tmp_path.name}.json"


def _tamper(manifest: dict[str, Any], mutator: Any) -> dict[str, Any]:
    copied = copy.deepcopy(manifest)
    mutator(copied)
    return copied


@pytest.mark.parametrize(
    "mutator",
    [
        lambda m: m["primary"]["practical_thresholds"].__setitem__("contract_floor_points", 0.5),
        lambda m: m["primary"]["practical_thresholds"].__setitem__(
            "min_relative_improvement", 0.05
        ),
        lambda m: m["features"]["allowlist"].append("closing_spread"),
        lambda m: m["candidate"].__setitem__("identity", "direct_game_trained"),
        lambda m: m["controls"]["ten_arm_reference"].__setitem__("freeze_sha256", "d" * 64),
        lambda m: m["controls"]["ten_arm_reference"]["statuses"]["ei_daily"].__setitem__(
            "decision", "prospective_ready"
        ),
        lambda m: m["clocks"].__setitem__("game_forecast_origin", "T-5 minutes"),
        lambda m: m["scorer"].__setitem__("code_sha256", "e" * 64),
        lambda m: m["sample_size"].__setitem__("required_games_at_contract_floor", 10),
        lambda m: m["scope_and_schedule"]["enrollment"].__setitem__("enrolled", True),
        lambda m: m["secondary_claims"].__setitem__("status", "registered"),
        lambda m: m["readiness"].__setitem__("decision", "enroll_go"),
        lambda m: m["controls"]["reduced_diagnostic"].__setitem__("disclaimer", "tampered"),
        lambda m: m["retraining_policy"].__setitem__(
            "frozen_weights_no_refit_during_window", False
        ),
        lambda m: m["compute_caps"].__setitem__("peak_aggregate_resident_memory_gib", 99),
    ],
)
def test_verify_rejects_tampering_each_field_class(mutator: Any) -> None:
    sealed = _manifest()
    mp.verify_manifest(sealed)  # baseline verifies
    tampered = _tamper(sealed, mutator)
    with pytest.raises(ValueError):
        mp.verify_manifest(tampered)


@pytest.mark.parametrize(
    "mutator",
    [
        lambda m: m["readiness"].__setitem__("decision", "enroll_go"),
        lambda m: m["controls"]["reduced_diagnostic"].__setitem__("disclaimer", "tampered wording"),
        lambda m: m["sample_size"].__setitem__("required_games_at_contract_floor", 10),
        lambda m: m["sample_size"].__setitem__("precision_adequate", True),
        lambda m: m["primary"]["practical_thresholds"].__setitem__("contract_floor_points", 0.5),
        lambda m: m["clocks"].__setitem__("game_forecast_origin", "T-5 minutes"),
        lambda m: m["scope_and_schedule"]["enrollment"].__setitem__("enrolled", True),
        lambda m: m["controls"]["ten_arm_reference"].__setitem__("freeze_sha256", "d" * 64),
        lambda m: m["scorer"].__setitem__("code_sha256", "e" * 64),
        lambda m: m["controls"]["ten_arm_reference"]["statuses"]["ei_daily"].__setitem__(
            "decision", "prospective_ready"
        ),
        lambda m: m["compute_caps"].__setitem__("peak_aggregate_resident_memory_gib", 99),
    ],
)
def test_verify_rejects_resealed_tampering(mutator: Any) -> None:
    """Recomputing the hash after tampering must still fail re-derivation checks."""
    sealed = _manifest()
    tampered = mp.seal_manifest(_tamper(sealed, mutator))
    with pytest.raises(ValueError):
        mp.verify_manifest(tampered)


def test_verify_rejects_consistent_candidate_forgery() -> None:
    """All four candidate fields flipped coherently + reseal must still reject.

    GAP A: string-comparing the stored evidence SHA alone let an attacker set
    selected_candidate/identity/identity_label/qualifies together and clear the
    qualifying-candidate prerequisite. Verify now pins selected_candidate to
    the code-owned #571 outcome (SELECTED_NONE).
    """
    forged = copy.deepcopy(_manifest())
    forged["candidate"]["identity"] = "direct_game_trained"
    forged["candidate"]["identity_label"] = "direct_game_trained"
    forged["candidate"]["qualifies"] = True
    forged["candidate"]["reasons"] = []
    forged["candidate"]["selection_evidence_571"]["selected_candidate"] = "direct_game_trained"
    forged["readiness"] = mp.decide_readiness(
        candidate_id="direct_game_trained",
        candidate_qualifies=True,
        candidate_reasons=[],
        ten_arm_statuses=forged["controls"]["ten_arm_reference"]["statuses"],
        matched_minutes_qualified=False,
        matched_minutes_reasons=forged["controls"]["matched_minutes_variant"][
            "qualification_reasons"
        ],
        sample_precision=forged["sample_size"],
        leakage_pass=True,
    )
    assert forged["readiness"]["prerequisites"]["qualifying_candidate"] is True
    with pytest.raises(ValueError, match="selected_candidate"):
        mp.verify_manifest(mp.seal_manifest(forged))


@pytest.mark.parametrize(
    "mutator",
    [
        lambda m: m["readiness"].__setitem__("enroll", True),
        lambda m: m["readiness"]["reduced_diagnostic"].__setitem__(
            "can_support_beat_m11_ensemble_claim", True
        ),
    ],
)
def test_verify_rejects_resealed_readiness_subfield_flips(mutator: Any) -> None:
    """GAP B: whole readiness block must equal the re-derived block, not just
    decision/prerequisites/missing (enroll/reduced fields are #573-readable)."""
    sealed = _manifest()
    tampered = mp.seal_manifest(_tamper(sealed, mutator))
    with pytest.raises(ValueError, match="readiness block"):
        mp.verify_manifest(tampered)


def test_verify_rejects_reviewer_multifield_reseal_attack() -> None:
    """Replicates the Opus review repro: forge every readiness-bearing input,
    recompute the sample block + decision coherently, reseal — must still fail.

    The forgery sets all three readiness flags, upgrades every arm status,
    inflates the remaining-games bound to 20000, recomputes sample_size via the
    module's own planner, and rebuilds readiness via decide_readiness. It is
    defeated by code-owned ceilings/pins, not by the manifest hash: candidate
    identity contradicts the #571 evidence (null), arm statuses exceed the
    producer-table ceilings, and anchors/bound differ from module constants.
    """
    forged = copy.deepcopy(_manifest())
    # Forge the candidate coherently too (identity + evidence + flags), as in
    # the reviewer's full repro — the defence must not rely on this mismatch.
    forged["candidate"]["identity"] = "direct_game_trained"
    forged["candidate"]["identity_label"] = "direct_game_trained"
    forged["candidate"]["qualifies"] = True
    forged["candidate"]["reasons"] = []
    forged["candidate"]["selection_evidence_571"]["selected_candidate"] = "direct_game_trained"
    forged["readiness"]["inputs"]["candidate_id"] = "direct_game_trained"
    forged["readiness"]["inputs"]["candidate_qualifies"] = True
    forged["readiness"]["inputs"]["matched_minutes_qualified"] = True
    forged["controls"]["matched_minutes_variant"]["qualified_for_prospective_enrollment"] = True
    for row in forged["controls"]["ten_arm_reference"]["statuses"].values():
        row["decision"] = "prospective_ready"
        row["prospective_ready"] = True
        row["conditionally_ready"] = False
        row["reasons"] = []
    forged["sample_size"] = mp.sample_size_plan(remaining_games_upper_bound=20000)
    forged["readiness"] = mp.decide_readiness(
        candidate_id="direct_game_trained",
        candidate_qualifies=True,
        candidate_reasons=[],
        ten_arm_statuses=forged["controls"]["ten_arm_reference"]["statuses"],
        matched_minutes_qualified=True,
        matched_minutes_reasons=[],
        sample_precision=forged["sample_size"],
        leakage_pass=True,
    )
    # Sanity: the forgery is internally coherent (inputs say go) — verify must
    # reject it on code-owned grounds, which is exactly the reviewer's point.
    assert forged["readiness"]["decision"] == "enroll_go"
    with pytest.raises(ValueError):
        mp.verify_manifest(mp.seal_manifest(forged))


def test_default_manifest_is_honest_no_go() -> None:
    sealed = _manifest()
    readiness = sealed["readiness"]
    assert readiness["decision"] == "readiness_no_go"
    assert readiness["enroll"] is False
    assert readiness["prerequisites"] == {
        "qualifying_candidate": False,
        "comparable_on_time_forecasts": False,
        "sample_precision_adequate": False,
        "leakage_checks_pass": True,
    }
    missing = readiness["missing_prerequisites"]
    assert "no_qualifying_challenger" in missing
    assert any(m.startswith("no_live_2026_27_producer:") for m in missing)
    assert any("refresh_config_equivalence_unconfirmed" in m for m in missing)
    assert "sample_precision_inadequate_for_remaining_schedule" in missing
    assert sealed["candidate"]["identity"] is None
    assert sealed["candidate"]["identity_label"] == "null_insufficient_evidence"
    assert sealed["scope_and_schedule"]["enrollment"]["enrolled"] is False
    assert sealed["scope_and_schedule"]["enrollment"]["window_start_date"] is None
    # the reduced-diagnostic disclaimer is inherited verbatim from #541
    assert (
        sealed["controls"]["reduced_diagnostic"]["disclaimer"]
        == "Reduced diagnostic only (ei_daily alone). It cannot support a claim of beating "
        "the ten-arm M11 ensemble; the full ten-arm reference remains the hurdle."
    )


# --- readiness branches -----------------------------------------------------------------


def _all_prospective_statuses() -> dict[str, dict[str, Any]]:
    return {
        arm: {
            "decision": "prospective_ready",
            "prospective_ready": True,
            "conditionally_ready": False,
            "reasons": [],
        }
        for arm in (
            "epm_v2",
            "ei_daily",
            "darko_dpm",
            "lebron",
            "openrapm",
            "pipm_classic",
            "bpm_bpm2",
            "xpm",
            "current_pulse",
            "arc",
        )
    }


def _synthetic_go_manifest() -> dict[str, Any]:
    """Fabricated qualifying inputs, labelled synthetic (builder-level fixture).

    The pure builder/decide_readiness path reaches enroll_go on these fabricated
    inputs, proving the logic branches; verify_manifest must REFUSE it (synthetic
    pins are capped at no-go), so this manifest can never enroll anything.
    """
    anchors = [
        {
            "source": "synthetic fixture anchor (fabricated, not evidence)",
            "cluster": "game",
            "n_games": 10000,
            "n_nonempty_weeks": None,
            "ci_width_points": 0.02,
            "control_rmse": 14.0,
        }
    ]
    evidence = {
        **mp.CANDIDATE_EVIDENCE_571,
        "selected_candidate": "synthetic_candidate_fixture",
    }
    return _manifest(
        candidate_id="synthetic_candidate_fixture",
        candidate_qualifies=True,
        candidate_reasons=(),
        candidate_evidence=evidence,
        ten_arm_statuses=_all_prospective_statuses(),
        matched_minutes_qualified=True,
        matched_minutes_reasons=(),
        sample_anchors=anchors,
        remaining_games_upper_bound=5000,
        minutes_identity=FAKE_MINUTES_IDENTITY,
        pin_source="synthetic_fixture",
    )


def test_readiness_go_only_when_every_prerequisite_passes_and_verify_caps_synthetic() -> None:
    sealed = _synthetic_go_manifest()
    readiness = sealed["readiness"]
    assert readiness["decision"] == "enroll_go"
    assert readiness["enroll"] is True
    assert all(readiness["prerequisites"].values())
    assert readiness["missing_prerequisites"] == []
    # Synthetic fixtures may not verify as enroll_go, however coherent.
    with pytest.raises(ValueError, match="synthetic"):
        mp.verify_manifest(sealed)


@pytest.mark.parametrize(
    "break_one",
    [
        {"candidate_id": None, "candidate_qualifies": False},
        {"matched_minutes_qualified": False},
        {"remaining_games_upper_bound": 10},
    ],
)
def test_readiness_no_go_when_any_single_prerequisite_breaks(break_one: dict[str, Any]) -> None:
    anchors = [
        {
            "source": "synthetic fixture anchor (fabricated, not evidence)",
            "cluster": "game",
            "n_games": 10000,
            "n_nonempty_weeks": None,
            "ci_width_points": 0.02,
            "control_rmse": 14.0,
        }
    ]
    kwargs: dict[str, Any] = {
        "candidate_id": "synthetic_candidate_fixture",
        "candidate_qualifies": True,
        "candidate_reasons": (),
        "ten_arm_statuses": _all_prospective_statuses(),
        "matched_minutes_qualified": True,
        "matched_minutes_reasons": (),
        "sample_anchors": anchors,
        "remaining_games_upper_bound": 5000,
    }
    kwargs.update(break_one)
    if break_one.get("candidate_id") is None:
        kwargs["candidate_reasons"] = ("fixture reason",)
    sealed = _manifest(**kwargs)
    assert sealed["readiness"]["decision"] == "readiness_no_go"
    assert sealed["readiness"]["enroll"] is False


def test_readiness_leakage_failure_branch() -> None:
    result = mp.decide_readiness(
        candidate_id="synthetic_candidate_fixture",
        candidate_qualifies=True,
        candidate_reasons=(),
        ten_arm_statuses=_all_prospective_statuses(),
        matched_minutes_qualified=True,
        matched_minutes_reasons=(),
        sample_precision={"precision_adequate": True},
        leakage_pass=False,
        leakage_reasons=("fixture leakage failure",),
    )
    assert result["decision"] == "readiness_no_go"
    assert "leakage_checks_failed" in result["missing_prerequisites"]


# --- scorer (sealed receipts + post-close outcomes only) -------------------------------


def _scorer_fixture(
    candidate_offset: float = 0.0,
) -> tuple[list[dict[str, Any]], dict[Any, dict[str, Any]]]:
    rows: list[dict[str, Any]] = []
    outcomes: dict[Any, dict[str, Any]] = {}
    start = date(2024, 10, 21)  # Monday
    for i in range(200):
        day = start + timedelta(days=(i // 8) * 7 + (i % 3))
        margin = float(((i * 7) % 31) - 15) or 3.0
        gid = 800000 + i
        outcomes[gid] = {"margin": margin, "day": day}
        for arm, offset in (
            ("synthetic_candidate", candidate_offset),
            ("ten_arm_reference", 3.0),
            ("matched_minutes_variant", 2.5),
        ):
            pred = margin + offset
            rows.append(
                {
                    "game_id": gid,
                    "arm": arm,
                    "margin_pred": pred,
                    "win_prob": _phi(pred / 13.5),
                    "day": day,
                }
            )
    return rows, outcomes


def test_scorer_passes_perfect_candidate_and_enforces_coverage() -> None:
    rows, outcomes = _scorer_fixture(candidate_offset=0.0)
    scored = mp.score_sealed_forecasts(rows, outcomes, expected_games=200, draws=500)
    assert scored["paired_coverage_fraction"] == pytest.approx(1.0)
    assert scored["coverage_gate_pass"] is True
    for control in ("ten_arm_reference", "matched_minutes_variant"):
        contrast = scored["contrasts_vs_controls"][f"synthetic_candidate_minus_{control}"]
        assert contrast["passes_primary_gates"] is True
        assert contrast["delta_rmse_ci95"][1] < 0.0
    under = mp.score_sealed_forecasts(rows, outcomes, expected_games=400, draws=100)
    assert under["coverage_gate_pass"] is False


def test_scorer_fails_candidate_at_control_level() -> None:
    rows, outcomes = _scorer_fixture(candidate_offset=3.0)
    scored = mp.score_sealed_forecasts(rows, outcomes, expected_games=200, draws=200)
    contrast = scored["contrasts_vs_controls"]["synthetic_candidate_minus_ten_arm_reference"]
    assert contrast["passes_primary_gates"] is False
    assert "relative_improvement_below_1pct" in contrast["gate_reasons"]


def test_scorer_rejects_market_and_outcome_fields_in_receipts() -> None:
    rows, outcomes = _scorer_fixture()
    for field, value in (
        ("closing_spread", 2.0),
        ("closing_line", 2.0),
        ("odds", 1.9),
        ("bookmaker_odds", 1.9),
        ("actual_margin", 5.0),
        ("moneyline", 1.9),
        ("home_score", 110),
        ("away_score", 105),
    ):
        bad = [dict(r) for r in rows]
        bad[0][field] = value
        with pytest.raises(ValueError):
            mp.score_sealed_forecasts(bad, outcomes, draws=10)
    with pytest.raises(ValueError):
        mp.score_sealed_forecasts(rows, {}, draws=10)


def test_scorer_paired_count_is_intersection_across_all_arms() -> None:
    """Reviewer repro: disjoint-ish arms must not report paired=20 from min-length."""
    rows: list[dict[str, Any]] = []
    outcomes: dict[Any, dict[str, Any]] = {}
    start = date(2024, 10, 21)
    for i in range(40):
        day = start + timedelta(days=i)
        outcomes[i] = {"margin": 5.0, "day": day}
        if i < 20:
            rows.append(
                {"game_id": i, "arm": "cand", "margin_pred": 5.0, "win_prob": 0.6, "day": day}
            )
        if i == 0 or i >= 20:
            for arm in ("ten_arm_reference", "matched_minutes_variant"):
                rows.append(
                    {"game_id": i, "arm": arm, "margin_pred": 5.0, "win_prob": 0.6, "day": day}
                )
    scored = mp.score_sealed_forecasts(rows, outcomes, expected_games=20, draws=50)
    assert scored["n_paired_games"] == 1  # only game 0 is in every arm
    assert scored["paired_coverage_fraction"] == pytest.approx(1 / 20)
    assert scored["coverage_gate_pass"] is False


def test_scorer_rejects_receipt_without_day() -> None:
    rows, outcomes = _scorer_fixture()
    stripped_rows = [{k: v for k, v in r.items() if k != "day"} for r in rows]
    stripped_outcomes = {g: {"margin": o["margin"]} for g, o in outcomes.items()}
    with pytest.raises(ValueError, match="no day"):
        mp.score_sealed_forecasts(stripped_rows, stripped_outcomes, draws=10)


def test_scorer_gates_include_weeks_and_safeguards() -> None:
    rows, outcomes = _scorer_fixture(candidate_offset=0.0)
    # Biased win probabilities (perfect margins): home-win bias safeguard must fail.
    biased = [
        {**r, "win_prob": min(0.99, float(r["win_prob"]) + 0.1)}
        if r["arm"] == "synthetic_candidate"
        else r
        for r in rows
    ]
    scored = mp.score_sealed_forecasts(biased, outcomes, expected_games=200, draws=200)
    contrast = scored["contrasts_vs_controls"]["synthetic_candidate_minus_ten_arm_reference"]
    assert contrast["passes_primary_gates"] is False
    assert "abs_home_win_probability_bias_above_max" in contrast["gate_reasons"]
    # Ten nonempty weeks only: the >=20-week gate must fail despite perfect margins.
    short_rows = [r for r in rows if int(r["game_id"]) < 800080]
    short_outcomes = {g: o for g, o in outcomes.items() if int(g) < 800080}
    scored_short = mp.score_sealed_forecasts(
        short_rows, short_outcomes, expected_games=80, draws=200
    )
    short_contrast = scored_short["contrasts_vs_controls"][
        "synthetic_candidate_minus_ten_arm_reference"
    ]
    assert short_contrast["passes_primary_gates"] is False
    assert "fewer_than_20_nonempty_weeks" in short_contrast["gate_reasons"]


def test_scorer_relative_gate_uses_paired_subset_only() -> None:
    """GAP C reviewer fixture: candidate ties the control on every shared game
    but adds exact-match rows the control never faced. Full-arm RMSEs would
    credit an ~18% 'improvement'; the paired relative gate must fail at 0%."""
    rows: list[dict[str, Any]] = []
    outcomes: dict[Any, dict[str, Any]] = {}
    start = date(2024, 10, 21)  # Monday
    for i in range(300):
        day = start + timedelta(days=(i // 8) * 7 + (i % 3))
        margin = float(((i * 7) % 31) - 15) or 3.0
        outcomes[i] = {"margin": margin, "day": day}
        if i < 200:
            # Shared games: candidate and both controls identical (offset +3).
            for arm in ("cand", "ten_arm_reference", "matched_minutes_variant"):
                pred = margin + 3.0
                rows.append(
                    {
                        "game_id": i,
                        "arm": arm,
                        "margin_pred": pred,
                        "win_prob": _phi(pred / 13.5),
                        "day": day,
                    }
                )
        else:
            # Candidate-only exact rows: dilute full-arm RMSE, never paired.
            rows.append(
                {
                    "game_id": i,
                    "arm": "cand",
                    "margin_pred": margin,
                    "win_prob": _phi(margin / 13.5),
                    "day": day,
                }
            )
    scored = mp.score_sealed_forecasts(rows, outcomes, expected_games=300, draws=200)
    contrast = scored["contrasts_vs_controls"]["cand_minus_ten_arm_reference"]
    assert contrast["paired_candidate_rmse"] == pytest.approx(3.0)
    assert contrast["paired_control_rmse"] == pytest.approx(3.0)
    assert contrast["relative_improvement"] == pytest.approx(0.0)
    assert (
        scored["arms"]["cand"]["margin_rmse"] < scored["arms"]["ten_arm_reference"]["margin_rmse"]
    )
    assert contrast["passes_primary_gates"] is False
    assert "relative_improvement_below_1pct" in contrast["gate_reasons"]
    assert "point_estimate_above_contract_floor" in contrast["gate_reasons"]


# --- rehearsal: failure recording (pure) + real #540 machinery -------------------------


def test_summarize_rehearsal_records_failures_with_reasons() -> None:
    summary = mp.summarize_rehearsal(
        [
            {"game_id": 1, "arm": "rolling", "status": "success", "reason_code": "admitted"},
            {"game_id": 2, "arm": "rolling", "status": "failure", "reason_code": "missing"},
            {"game_id": 3, "arm": "fixture", "status": "failure", "reason_code": "late"},
        ]
    )
    assert summary["counts"] == {"success": 1, "failure": 2}
    assert summary["failures"][0]["reason_code"] == "missing"
    assert summary["failures"][1]["reason_code"] == "late"
    assert summary["n_attempts"] == 3


def test_blind_rehearsal_real_machinery(tmp_path: Path) -> None:
    result = mp.run_blind_rehearsal(tmp_path / "witness", n_games=4)
    assert result["admitted_counts"] == {"admitted": 4}
    assert result["fault_counts"]["missing"] == 1
    assert result["fault_counts"]["duplicate"] == 1
    assert result["fault_counts"]["unverifiable"] == 1
    assert result["fault_counts"]["invalid_correction"] == 1
    assert result["partial_input_rejected"] is True
    assert result["scoring_reproduced"] is True
    assert result["external_field_probe_unchanged"] is True
    assert result["minutes_mae_vs_synthetic_actuals"]["fixture"] == pytest.approx(0.0)
    assert result["attempt_summary"]["counts"] == {"success": 4}


def test_import_is_filesystem_free_in_clean_process(tmp_path: Path) -> None:
    code = (
        "import bil.evaluation.m12_preregistration as m; "
        "print(m.VERSION); print(m.MIN_REL_IMPROVEMENT)"
    )
    import os

    src_dir = str(Path(mp.__file__).resolve().parents[2])
    env = {**os.environ, "PYTHONPATH": src_dir}
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(tmp_path),
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert "m12-preregistration-issue-572-v1" in proc.stdout
    assert "0.01" in proc.stdout
    assert list(tmp_path.iterdir()) == []
