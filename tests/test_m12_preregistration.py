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


def _manifest(**overrides: Any) -> dict[str, Any]:
    kwargs: dict[str, Any] = {
        "scorer_code_sha256": FAKE_SHA,
        "minutes_identity": FAKE_MINUTES_IDENTITY,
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
    written = mp.write_manifest(mp.build_preregistration_manifest(), out)
    expected = mp.seal_manifest(mp.build_preregistration_manifest())
    loaded = mp.read_manifest(written)
    assert loaded["manifest_sha256"] == expected["manifest_sha256"]
    with pytest.raises(ValueError, match="verwrite"):
        mp.write_manifest(mp.build_preregistration_manifest(), written)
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
    ],
)
def test_verify_rejects_resealed_tampering(mutator: Any) -> None:
    """Recomputing the hash after tampering must still fail re-derivation checks."""
    sealed = _manifest()
    tampered = mp.seal_manifest(_tamper(sealed, mutator))
    with pytest.raises(ValueError):
        mp.verify_manifest(tampered)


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
        arm: {"decision": "prospective_ready", "prospective_ready": True, "reasons": []}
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
    """Fabricated qualifying inputs, labelled synthetic: the ONLY go branch fixture."""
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
    return _manifest(
        candidate_id="synthetic_candidate_fixture",
        candidate_qualifies=True,
        candidate_reasons=(),
        ten_arm_statuses=_all_prospective_statuses(),
        matched_minutes_qualified=True,
        matched_minutes_reasons=(),
        sample_anchors=anchors,
        remaining_games_upper_bound=5000,
        pin_source="synthetic_fixture",
    )


def test_readiness_go_only_when_every_prerequisite_passes() -> None:
    sealed = _synthetic_go_manifest()
    readiness = sealed["readiness"]
    assert readiness["decision"] == "enroll_go"
    assert readiness["enroll"] is True
    assert all(readiness["prerequisites"].values())
    assert readiness["missing_prerequisites"] == []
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
    for field, value in (("closing_spread", 2.0), ("actual_margin", 5.0), ("moneyline", 1.9)):
        bad = [dict(r) for r in rows]
        bad[0][field] = value
        with pytest.raises(ValueError):
            mp.score_sealed_forecasts(bad, outcomes, draws=10)
    with pytest.raises(ValueError):
        mp.score_sealed_forecasts(rows, {}, draws=10)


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
