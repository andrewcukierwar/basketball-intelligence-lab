"""Issue #574 decision fixtures (synthetic; no real artifacts, no enrollment)."""

from __future__ import annotations

import ast
import copy
import hashlib
import json
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from bil.evaluation import m12_cohort as mc
from bil.evaluation import m12_decision as md
from bil.evaluation import m12_preregistration as mp
from bil.evaluation.m12_reference import records_digest

FAKE_SHA = "a" * 64
FAKE_MINUTES_IDENTITY: dict[str, Any] = {
    "availability_calibration_version": "availability-calibration-issue-545-v1",
    "rotations_version": "m12-rotations-issue-567-v1",
    "deterministic_control": "bil.models.m12_rotations.deterministic_control",
    "source_sha256": {"synthetic.py": "b" * 64},
    "source_sha256_digest": "c" * 64,
}
RECORDED_AT = datetime(2026, 12, 13, 6, 0, 0, tzinfo=UTC)


def _manifest(**overrides: Any) -> dict[str, Any]:
    kwargs: dict[str, Any] = {
        "scorer_code_sha256": hashlib.sha256(Path(mp.__file__).read_bytes()).hexdigest(),
        "freeze_sha256": mp.EXPECTED_FREEZE_SHA256,
        "report_sha256": mp.EXPECTED_REPORT_SHA256,
        "comparator_pins_sha256": mp.EXPECTED_COMPARATOR_PINS_SHA256,
        "comparator_weights_sha256": mp.EXPECTED_COMPARATOR_WEIGHTS_SHA256,
        "comparator_manifest_sha256": FAKE_SHA,
        "pace": 99.92825203252032,
        "minutes_identity": FAKE_MINUTES_IDENTITY,
        "pin_source": "synthetic_fixture",
    }
    kwargs.update(overrides)
    return mp.seal_manifest(mp.build_preregistration_manifest(**kwargs))


def _skipped(manifest: Mapping[str, Any]) -> dict[str, Any]:
    return mc.build_skipped_trial_record(manifest, recorded_at=RECORDED_AT)


def _candidate_block() -> dict[str, Any]:
    return copy.deepcopy(mp.CANDIDATE_EVIDENCE_571)


def _candidate_file_shape() -> dict[str, Any]:
    block = _candidate_block()
    gates: dict[str, Any] = {}
    contrasts: dict[str, Any] = {}
    for arm, entry in block["evaluated"].items():
        gates[arm] = {
            "passes_all_computable_gates": entry["passes_all_computable_gates"],
            "candidate_rmse": entry["margin_rmse"],
            "relative_improvement": entry["relative_improvement"],
        }
        contrasts[f"{arm}_minus_ten_arm_reference"] = {
            "delta_rmse": entry["delta_rmse_vs_ten_arm"],
            "delta_rmse_ci95": entry["delta_rmse_week_ci95"],
        }
    return {
        "core": {
            "selection": {
                "selected_candidate": block["selected_candidate"],
                "retained_reference": block["retained_reference"],
                "reproduction_status": block["reproduction_status"],
            },
            "gate_table": gates,
            "contrasts_vs_ten_arm_week_primary": contrasts,
        }
    }


def _decision(**overrides: Any) -> dict[str, Any]:
    manifest = overrides.pop("manifest", None) or _manifest()
    kwargs: dict[str, Any] = {
        "manifest": manifest,
        "skipped_record": overrides.pop("skipped_record", None) or _skipped(manifest),
        "candidate_evidence": overrides.pop("candidate_evidence", None) or _candidate_block(),
        "candidate_evidence_sha256": overrides.pop(
            "candidate_evidence_sha256", md.CANDIDATE_EVIDENCE_571_SHA256
        ),
    }
    kwargs.update(overrides)
    return md.build_decision(**kwargs)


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
    evidence = {**_candidate_block(), "selected_candidate": "synthetic_candidate_fixture"}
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
    )


def _resealed(record: dict[str, Any]) -> dict[str, Any]:
    payload = {k: v for k, v in record.items() if k != "decision_sha256"}
    return {**payload, "decision_sha256": records_digest(payload)}


# --- happy path: verdict recomputed from bound inputs -----------------------------------


def test_build_decision_recomputes_no_go_from_bound_inputs() -> None:
    manifest = _manifest()
    record = _decision(manifest=manifest)
    md.verify_decision(record)
    assert record["decision_summary"]["primary_verdict"] == "inconclusive_no_go"
    assert record["decision_summary"]["adopt_any_output"] is False
    assert record["decision_summary"]["deployment_authorized"] is False
    assert record["bound_inputs"]["manifest_572"]["decision"] == "readiness_no_go"
    candidate = record["bound_inputs"]["candidate_evidence_571"]
    assert candidate["selected_candidate"] == "null_insufficient_evidence"
    assert candidate["evidence_sha256"] == md.CANDIDATE_EVIDENCE_571_SHA256
    assert candidate["evaluated"]["direct_game_trained"]["passes_all_computable_gates"] is False
    assert candidate["evaluated"]["simulated"]["passes_all_computable_gates"] is False
    ten_arm = record["bound_inputs"]["ten_arm_readiness_541"]
    assert ten_arm["ei_daily_decision"] == "conditionally_ready"
    assert ten_arm["ei_blocking_reason_present"] is True
    assert ten_arm["ei_blocking_reason"] == "refresh_config_equivalence_unconfirmed"
    assert len(ten_arm["retrospective_only_arms"]) == 9
    assert ten_arm["prospective_ready_arms"] == []
    precision = record["bound_inputs"]["sample_precision_recomputed"]
    assert precision["required_games_at_contract_floor"] == 12630
    assert precision["required_games_at_1pct_relative"] == 1627
    assert precision["remaining_games_upper_bound"] == 927
    assert precision["precision_adequate"] is False
    skipped = record["bound_inputs"]["skipped_trial_573"]
    assert skipped["forecasts_collected"] == 0
    assert (
        skipped["missing_prerequisites_verbatim"] == manifest["readiness"]["missing_prerequisites"]
    )
    assert "no_qualifying_challenger" in skipped["missing_prerequisites_verbatim"]
    assert (
        "sample_precision_inadequate_for_remaining_schedule"
        in skipped["missing_prerequisites_verbatim"]
    )


def test_candidate_evidence_full_file_shape_binds_same_values() -> None:
    record = _decision(candidate_evidence=_candidate_file_shape())
    evaluated = record["bound_inputs"]["candidate_evidence_571"]["evaluated"]
    assert evaluated["direct_game_trained"]["delta_rmse_vs_ten_arm"] == pytest.approx(
        0.1546, abs=0.001
    )
    assert evaluated["simulated"]["margin_rmse"] == pytest.approx(15.7645, abs=0.001)


def test_decision_table_complete_vs_secondary_registry() -> None:
    record = _decision()
    rows = {row["output"]: row for row in record["decision_table"]}
    assert set(rows) == set(md.EXPECTED_OUTPUTS)
    assert set(rows) - {"primary_game_margin", "descriptive_ratings"} == set(
        mp.SECONDARY_CLAIMS["claims"]
    )
    assert rows["primary_game_margin"]["verdict"] == "inconclusive_no_go"
    assert (
        "impossible_on_this_record"
        in rows["primary_game_margin"]["prospective_comparison_vs_both_controls"]
    )
    for output in md.SECONDARY_OUTPUT_ORDER:
        assert rows[output]["verdict"] == "development_only"
        assert rows[output]["evidence_links"], output
    assert rows["minutes"]["registered_status_from_572"] == "separate_experiment_not_enrolled_here"
    descriptive = rows["descriptive_ratings"]
    assert descriptive["claim_class"] == "descriptive_retrospective_separate"
    assert "descriptive" in descriptive["supported_claim"]
    assert "Not supported" in descriptive["not_supported"]
    assert all(row["verdict"] in md.VERDICTS for row in rows.values())


def test_certified_and_rebuilt_both_bound_with_six_field_drift() -> None:
    record = _decision()
    bound = record["bound_inputs"]["manifest_572"]
    assert bound["certified_manifest_sha256"] == md.CERTIFIED_MANIFEST_SHA256
    assert bound["certified_manifest_sha256"].startswith("7a50c1d3")
    fields = {d["field"]: d for d in bound["differing_fields"]}
    assert set(fields) == {d["field"] for d in md.DRIFT_FIELDS}
    assert len(fields) == 6
    comparator = fields["controls.ten_arm_reference.comparator_manifest_sha256"]
    assert comparator["certified"].startswith("f29e478c")
    assert comparator["rebuilt"].startswith("af9a43cd")
    drift = record["limitations"]["drift_disclosure"]
    assert drift["certified_manifest_sha256"] == md.CERTIFIED_MANIFEST_SHA256
    assert "minutes-source pin" in drift["effect"]
    assert any("12,630" in req for req in record["limitations"]["new_cohort_requirements"])


def test_registry_covers_exact_expected_set() -> None:
    record = _decision()
    registry = record["reconciliation_48"]["registry"]
    assert {row["issue"] for row in registry} == set(md.EXPECTED_REGISTRY_ISSUES)
    assert len(registry) == 51
    assert record["reconciliation_48"]["counts"] == {
        "closed": 47,
        "open": 3,
        "blocked": 1,
        "total": 51,
    }
    blocked = [row for row in registry if row["state"] == "blocked"]
    assert [row["issue"] for row in blocked] == [544]
    assert all(row["source"] or row["state"] == "blocked" for row in registry)


# --- refusals and tamper tests -------------------------------------------------------------


def test_enroll_go_input_is_refused_no_adopt_emitted() -> None:
    go = _synthetic_go_manifest()
    assert go["readiness"]["decision"] == "enroll_go"
    with pytest.raises(md.DecisionInconsistentError, match="enroll_go"):
        md.build_decision(
            manifest=go,
            skipped_record=_skipped(_manifest()),
            candidate_evidence=_candidate_block(),
            candidate_evidence_sha256=md.CANDIDATE_EVIDENCE_571_SHA256,
        )


def test_flip_candidate_evidence_hash_rejected() -> None:
    with pytest.raises(ValueError, match="candidate evidence sha256"):
        _decision(candidate_evidence_sha256="b" * 64)


def test_non_null_selection_rejected() -> None:
    evidence = _candidate_block()
    evidence["selected_candidate"] = "direct_game_trained"
    with pytest.raises(ValueError, match="null_insufficient_evidence"):
        _decision(candidate_evidence=evidence)


def test_tampered_manifest_rejected() -> None:
    manifest = _manifest()
    manifest["controls"]["ten_arm_reference"]["comparator_manifest_sha256"] = "d" * 64
    with pytest.raises(ValueError):
        _decision(manifest=manifest)


def test_tampered_skipped_record_hash_rejected() -> None:
    manifest = _manifest()
    skipped = _skipped(manifest)
    skipped["forecasts_collected"] = 5
    with pytest.raises(ValueError, match="canonical digest"):
        _decision(manifest=manifest, skipped_record=skipped)


def test_resealed_skipped_record_zero_collection_enforced() -> None:
    manifest = _manifest()
    skipped = _skipped(manifest)
    skipped["forecasts_collected"] = 5
    payload = {k: v for k, v in skipped.items() if k != "record_sha256"}
    skipped = {**payload, "record_sha256": records_digest(payload)}
    with pytest.raises(ValueError, match="forecasts collected"):
        _decision(manifest=manifest, skipped_record=skipped)


def test_resealed_skipped_missing_list_must_match_manifest_verbatim() -> None:
    manifest = _manifest()
    skipped = _skipped(manifest)
    skipped["missing_prerequisites"] = ["no_qualifying_challenger"]
    payload = {k: v for k, v in skipped.items() if k != "record_sha256"}
    skipped = {**payload, "record_sha256": records_digest(payload)}
    with pytest.raises(ValueError, match="verbatim"):
        _decision(manifest=manifest, skipped_record=skipped)


def test_verify_decision_rejects_unresealed_tamper() -> None:
    record = _decision()
    record["decision_table"][0]["verdict"] = "adopt"
    with pytest.raises(ValueError, match="canonical digest"):
        md.verify_decision(record)


def test_verify_decision_rejects_resealed_adopt_flip() -> None:
    record = _decision()
    record["decision_table"][0]["verdict"] = "adopt"
    with pytest.raises(ValueError, match="adopt"):
        md.verify_decision(_resealed(record))


def test_verify_decision_rejects_resealed_manifest_hash_swap() -> None:
    record = _decision()
    record["bound_inputs"]["manifest_572"]["manifest_sha256"] = "e" * 64
    with pytest.raises(ValueError, match="skipped-trial manifest"):
        md.verify_decision(_resealed(record))


def test_verify_decision_rejects_resealed_checklist_edit() -> None:
    record = _decision()
    for row in record["reconciliation_48"]["registry"]:
        if row["issue"] == 544:
            row["state"] = "closed"
    with pytest.raises(ValueError, match="registry"):
        md.verify_decision(_resealed(record))


def test_verify_decision_rejects_resealed_deployment_flag() -> None:
    record = _decision()
    record["decision_summary"]["deployment_authorized"] = True
    with pytest.raises(ValueError, match="deployment"):
        md.verify_decision(_resealed(record))


# --- structural guards ----------------------------------------------------------------------


def test_module_has_no_deployment_or_network_code() -> None:
    source = Path(md.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported: set[str] = set()
    function_names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            function_names.add(node.name)
    forbidden_imports = {"subprocess", "socket", "urllib", "requests", "http"}
    assert not (imported & forbidden_imports), imported & forbidden_imports
    assert not any("deploy" in name or "promote" in name for name in function_names)
    record = _decision()
    assert record["decision_summary"]["deployment_authorized"] is False
    assert all(row["verdict"] != "adopt" for row in record["decision_table"])


def _cli_inputs(tmp_path: Path, *, pin_matches_file: bool) -> tuple[Path, list[str]]:
    inputs = tmp_path / "inputs"
    inputs.mkdir(exist_ok=True)
    file_evidence = _candidate_file_shape()
    file_bytes = json.dumps(file_evidence, indent=2, sort_keys=True).encode()
    manifest_block = _candidate_block()
    if pin_matches_file:
        manifest_block["evidence_sha256"] = hashlib.sha256(file_bytes).hexdigest()
    manifest = _manifest(candidate_evidence=manifest_block)
    (inputs / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    (inputs / "skipped.json").write_text(json.dumps(_skipped(manifest)), encoding="utf-8")
    (inputs / "candidate.json").write_bytes(file_bytes)
    output = tmp_path / "decision.json"
    argv = [
        "--manifest",
        str(inputs / "manifest.json"),
        "--skipped-record",
        str(inputs / "skipped.json"),
        "--candidate-evidence",
        str(inputs / "candidate.json"),
        "--output",
        str(output),
    ]
    return output, argv


def test_cli_roundtrip_and_refuse_overwrite(tmp_path: Path) -> None:
    output, argv = _cli_inputs(tmp_path, pin_matches_file=True)
    assert md.main(argv) == 0
    record = json.loads(output.read_text(encoding="utf-8"))
    md.verify_decision(record)
    assert record["decision_summary"]["primary_verdict"] == "inconclusive_no_go"
    before = output.read_bytes()
    assert md.main(argv) == 2
    assert output.read_bytes() == before


def test_cli_refuses_candidate_hash_mismatch(tmp_path: Path) -> None:
    output, argv = _cli_inputs(tmp_path, pin_matches_file=False)
    assert md.main(argv) == 2
    assert not output.exists()
