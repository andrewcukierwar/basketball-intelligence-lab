"""Issue #649 prospective readiness (synthetic, FS-free except tmp CLI guards)."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from bil.evaluation.m12_live_qualification import overall_verdict, parity_gaps, rights_posture
from bil.evaluation.m12_panels import PowerSeries, required_weeks_scan, simulate_joint_passage
from bil.evaluation.m12_preregistration import sample_size_plan
from bil.evaluation.m12_prospective_readiness import (
    EXPECTED_572_REBUILT_MANIFEST_SHA256,
    EXPECTED_573_RECORD_SHA256,
    EXPECTED_574_DECISION_SHA256,
    EXPECTED_637_EVIDENCE_FILE_SHA256,
    EXPECTED_638_EVIDENCE_SHA256,
    EXPECTED_648_EVIDENCE_FILE_SHA256,
    EXPECTED_648_MANIFEST_CONTENT_SHA256,
    EXPECTED_648_MANIFEST_FILE_SHA256,
    EXPECTED_648_MODULE_SHA256,
    GROUND_CODES,
    ReadinessInconsistentError,
    analytic_power,
    build_parity_matrix,
    build_readiness_record,
    empirical_feasibility,
    feasible_joint_case,
    offline_rehearsal_assessment,
    receipt_loss_table,
    remaining_schedule,
    verify_readiness_record,
    write_readiness_record,
)
from bil.evaluation.m12_reference import ARMS, records_digest

NOW = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _manifest_648(candidate: str | None = None) -> dict[str, Any]:
    body: dict[str, Any] = {
        "version": "m12-challenger-selection-issue-648-v1",
        "issue": 648,
        "candidate": candidate,
        "candidate_blocks": [candidate] if candidate else [],
        "combination_blocks": None,
        "earned_blocks": [],
        "frozen_at_utc": "2026-01-01T00:00:00+00:00",
    }
    payload = json.dumps(body, sort_keys=True, separators=(",", ":"), default=str)
    body["content_sha256"] = hashlib.sha256(payload.encode()).hexdigest()
    return body


def _evidence_648(candidate: str | None = None) -> dict[str, Any]:
    return {
        "module_sha256": _sha("module648"),
        "dev_selection": {
            "selected_candidate": candidate,
            "earned_blocks": [],
            "combination": {"combination": None},
        },
        "exposed_stress": {"controls": {"matched_minutes_ten_arm": {"status": "withheld"}}},
        "historical_veto": {"overall": "no_candidate_stop_advancement"},
        "freeze": {
            "candidate_in_manifest": candidate,
            "manifest_content_sha256": _manifest_648(candidate)["content_sha256"],
        },
    }


def _live_638() -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    verdicts: dict[str, Any] = {}
    for arm in ARMS:
        live = arm == "ei_daily"
        row: dict[str, Any] = {
            "arm": arm,
            "source_kind": "ratings_csv" if live else "canonical_parquet",
            "identity_source": "int NBA player_id" if live else "VARCHAR nba_player_id",
            "live_producer_2026_27": live,
            "live_transform_needed": "synthetic missing producer",
            "config_identity": {
                "frozen_config_hash": _sha(f"frozen-{arm}"),
                "live_config_digest": _sha("refresh") if live else None,
                "digest_equal_to_frozen_pin": False if live else None,
                "identity_status": "live_refresh_digest_differs" if live else "no_live_identity",
            },
            "as_of_availability": {
                "snapshot_clock": "daily cutoff synthetic",
                "coverage_end_season": 2025,
                "as_of_min": "2021-10-01",
                "as_of_max": "2026-04-12",
                "live_2026_coverage": live,
            },
            "expected_latency_memory": {"status": "unknown"},
            "producer_blocker": {
                "owner_module": f"synthetic.{arm}",
                "missing_piece": "synthetic missing producer",
                "next_step": "synthetic",
                "live_producer_2026_27": live,
            },
        }
        row["source_rights"] = rights_posture(arm, row["source_kind"])
        row["parity_gaps"] = parity_gaps(row, {"max_season": 2025})
        rows.append(row)
        if live:
            verdicts[arm] = {
                "verdict": "blocked_identity",
                "qualified": False,
                "diagnostic_status": "conditional_diagnostic_only",
                "reasons": ["refresh_identity_not_equivalent_to_frozen_pin"],
            }
        else:
            verdicts[arm] = {
                "verdict": "blocked_missing_producer",
                "qualified": False,
                "diagnostic_status": None,
                "reasons": ["no_live_2026_27_producer"],
            }
    payload: dict[str, Any] = {
        "version": "m12-live-qualification-v1",
        "issue": 638,
        "label": "archived_or_synthetic_rehearsal_not_live_readiness",
        "live_inventory": rows,
        "readiness_verdicts": verdicts,
        "overall": overall_verdict(verdicts),
        "timing_battery": {
            "budgets": {"within_all_budgets": True},
            "delivery_battery": {
                "games": 15,
                "cases_exercised": {
                    c: True
                    for c in [
                        "revision",
                        "restart",
                        "lost_receipt",
                        "earlier_tip",
                        "duplicate",
                        "missing",
                    ]
                },
                "variants": {"missing": {"admitted": 14}},
            },
        },
    }
    payload["evidence_sha256"] = records_digest(payload)
    return payload


def _scans() -> list[dict[str, Any]]:
    rmse = float(sample_size_plan()["adopted_control_rmse"])
    effects = [0.0, 0.05, 0.01 * rmse, 0.20, 0.30, 0.35]
    joints = {
        0.0: [0.00, 0.00],
        0.05: [0.03, 0.03],
        effects[2]: [0.44, 0.47],
        0.20: [0.84, 0.90],
        0.30: [0.99, 1.00],
        0.35: [1.00, 1.00],
    }

    def make(label: str) -> dict[str, Any]:
        scan = []
        for eff in effects:
            scan.append(
                {
                    "effect_vs_base_points": eff,
                    "first_weeks_at_or_above_80pct_joint": 999,  # bogus stored value, must be ignored
                    "cells": [
                        {
                            "n_weeks": wk,
                            "joint_passage_rate": j,
                            "pass_vs_base_rate": j,
                            "pass_vs_other_rate": j,
                            "draws": 300,
                        }
                        for wk, j in zip([20, 26], joints[eff], strict=False)
                    ],
                }
            )
        return {
            "series_label": label,
            "source": "synthetic test cells",
            "control_note": "synthetic",
            "games_per_week": 49.1,
            "scan": scan,
        }

    return [make("synthetic_series_a"), make("synthetic_series_b")]


def _bounds() -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    return (
        {"manifest_sha256": _sha("572"), "decision": "readiness_no_go", "enroll": False},
        {
            "record_sha256": _sha("573"),
            "manifest_sha256": _sha("572"),
            "forecasts_collected": 0,
            "receipts_written": 0,
            "dates_enrolled": [],
        },
        {"decision_sha256": _sha("574"), "primary_verdict": "inconclusive_no_go"},
    )


def _build(**overrides: Any) -> dict[str, Any]:
    b572, b573, b574 = _bounds()
    manifest = _manifest_648()
    kwargs: dict[str, Any] = {
        "manifest_648": manifest,
        "manifest_648_file_sha256": _sha("manifest648file"),
        "evidence_648": _evidence_648(),
        "evidence_648_file_sha256": _sha("evidence648file"),
        "evidence_648_module_sha256": _sha("module648"),
        "live_638": _live_638(),
        "evidence_637_file_sha256": _sha("637evidence"),
        "bound_572": b572,
        "bound_573": b573,
        "bound_574": b574,
        "empirical_scans": _scans(),
        "verify_now": NOW,
        "synthetic_fixture": True,
    }
    kwargs.update(overrides)
    return build_readiness_record(**kwargs)


# --- power known values ---------------------------------------------------------------


def test_sample_plan_known_values() -> None:
    plan = sample_size_plan()
    assert plan["required_games_at_contract_floor"] == 12630
    assert plan["required_games_at_1pct_relative"] == 1627
    assert plan["required_weeks_at_contract_floor"] == 267
    assert plan["required_weeks_at_1pct_relative"] == 35
    assert plan["adopted_sd_paired_sqerr_diff"] == pytest.approx(55.89614438425411)
    assert plan["adopted_control_rmse"] == pytest.approx(13.934452356396376)


def test_analytic_rows_known_values() -> None:
    out = analytic_power(remaining_games=1230, effects_points=[0.05, 0.20, 0.35])
    by_eff = {r["effect_points_vs_control"]: r for r in out["rows"]}
    assert by_eff[0.05]["required_games_one_control_ci80"] == 12630
    assert by_eff[0.05]["analytic_at_remaining_n"]["p_one_control_at_effect"] < 0.50
    cell = by_eff[0.20]["analytic_at_remaining_n"]
    assert cell["se_delta_rmse"] == pytest.approx(0.0572, abs=1e-3)
    assert cell["req_effect_80pct_one_control"] == pytest.approx(0.187, abs=2e-3)
    assert cell["req_effect_90pct_one_control"] == pytest.approx(0.213, abs=2e-3)
    assert by_eff[0.35]["analytic_at_remaining_n"]["one_control_90pct_ok"] is True


def test_analytic_joint_union_logic() -> None:
    out = analytic_power(remaining_games=832, effects_points=[0.05, 0.35])
    floor_cell = out["rows"][0]["analytic_at_remaining_n"]
    big_cell = out["rows"][1]["analytic_at_remaining_n"]
    # Union bound: joint >=80% needs >=90% per control.
    assert floor_cell["joint_union_lower_bound"] < 0.80
    assert big_cell["p_one_control_at_effect"] >= 0.90
    assert big_cell["joint_union_lower_bound"] >= 0.80


def test_empirical_simulator_zero_and_huge_effects() -> None:
    rng = np.random.default_rng(11)
    n_weeks, per_week = 50, 49
    n = n_weeks * per_week
    y = rng.normal(2, 13.9, n)
    p_a = y + rng.normal(0, 13.9, n)
    p_b = p_a + rng.normal(0, 1.5, n)
    p_proxy = p_a + rng.normal(0, 3.0, n)
    series = PowerSeries(
        y,
        p_a,
        p_b,
        np.repeat(np.arange(n_weeks), per_week).astype(np.int64),
        np.zeros(n, dtype=bool),
        pred_proxy=p_proxy,
    )
    null = simulate_joint_passage(series, effect_a=0.0, n_weeks=52, draws=200, seed=535)
    huge = simulate_joint_passage(series, effect_a=1.5, n_weeks=52, draws=200, seed=535)
    assert null["joint_passage_rate"] < 0.10
    assert huge["joint_passage_rate"] > 0.90
    scan = required_weeks_scan(series, effects=(0.0, 1.5), weeks_grid=(52,), draws=200, seed=535)
    feas = empirical_feasibility(
        [{"series_label": "synthetic", "games_per_week": 49.0, "scan": scan}],
        remaining_games=5000,
        remaining_weeks_estimate=60.0,
    )
    effs = {e["effect_points_vs_base"]: e for e in feas["series"][0]["effects"]}
    assert effs[0.0]["first_weeks_at_or_above_80pct_joint_recomputed"] is None
    assert effs[1.5]["first_weeks_at_or_above_80pct_joint_recomputed"] == 52


# --- schedule derivation ----------------------------------------------------------------


def test_remaining_schedule_current_derivation() -> None:
    sched = remaining_schedule(decision_day=date(2026, 12, 14))
    assert sched["elapsed_days_since_source"] == 14
    assert sched["stale_hard_upper_bound_games_at_source_date"] == 927
    assert sched["remaining_games_estimate_current_floor"] == 832
    assert sched["remaining_weeks_estimate_current"] == pytest.approx(17.595, abs=0.01)
    assert sched["weeks_gate_met_on_estimate"] is False
    assert sched["current_denominator_pinned"] is False
    assert "NOT the current bound" in sched["stale_bound_note"]


def test_remaining_schedule_rejects_pre_source_date() -> None:
    with pytest.raises(ReadinessInconsistentError, match="precedes"):
        remaining_schedule(decision_day=date(2026, 11, 1))


# --- receipt loss ------------------------------------------------------------------------


def test_receipt_loss_sensitivity() -> None:
    table = receipt_loss_table(
        required_paired_games=1627,
        remaining_scheduled_games=832,
        observed_rates=[{"loss_rate": 1.0 / 15.0, "provenance": "#638 single-case"}],
    )
    by_rate = {round(r["loss_rate"], 6): r for r in table["rows"]}
    one_in_15 = by_rate[round(1.0 / 15.0, 6)]
    assert one_in_15["coverage_gate_95pct_met"] is False  # 93.3% coverage
    assert one_in_15["required_scheduled_games"] == pytest.approx(1744, abs=1)
    exact5 = by_rate[0.05]
    assert exact5["coverage_gate_95pct_met"] is True
    assert exact5["required_scheduled_games"] == 1713
    assert by_rate[0.10]["coverage_gate_95pct_met"] is False
    assert by_rate[0.0]["coverage_gate_95pct_met"] is True
    assert table["prospective_empirical_loss_rate"] is None


# --- empirical feasibility / joint logic ---------------------------------------------------


def test_empirical_feasibility_recomputes_first80() -> None:
    feas = empirical_feasibility(_scans(), remaining_games=832, remaining_weeks_estimate=17.58)
    for series in feas["series"]:
        by_eff = {e["effect_points_vs_base"]: e for e in series["effects"]}
        assert (
            by_eff[0.20]["first_weeks_at_or_above_80pct_joint_recomputed"] == 20
        )  # bogus 999 ignored
        assert by_eff[0.20]["games_at_first80_approx_recomputed"] == 982
        assert by_eff[0.20]["feasible_within_remaining"] is False  # 20wk/982 > remaining
        assert by_eff[0.05]["first_weeks_at_or_above_80pct_joint_recomputed"] is None


def test_feasible_joint_case_both_controls_logic() -> None:
    analytic = analytic_power(
        remaining_games=5000,
        effects_points=[
            0.05,
            0.01 * float(sample_size_plan()["adopted_control_rmse"]),
            0.20,
            0.30,
            0.35,
        ],
    )
    generous = empirical_feasibility(_scans(), remaining_games=5000, remaining_weeks_estimate=60.0)
    assert (
        feasible_joint_case(analytic, generous, remaining_games=5000, remaining_weeks_estimate=60.0)
        is True
    )
    tight = empirical_feasibility(_scans(), remaining_games=832, remaining_weeks_estimate=17.58)
    assert (
        feasible_joint_case(analytic, tight, remaining_games=832, remaining_weeks_estimate=17.58)
        is False
    )
    # Analytic-only failure: tiny remaining n makes even 0.35 miss 90% per control.
    analytic_tiny = analytic_power(remaining_games=50, effects_points=[0.35])
    assert (
        feasible_joint_case(
            analytic_tiny, generous, remaining_games=5000, remaining_weeks_estimate=60.0
        )
        is False
    )


# --- builder / verifier ---------------------------------------------------------------------


def test_build_record_no_go_synthetic() -> None:
    record = _build()
    assert record["decision"] == "prospective_no_go"
    assert record["synthetic_fixture"] is True
    assert record["challenger"]["selected_candidate"] is None
    assert record["parity_matrix"]["summary"]["n_qualified"] == 0
    assert record["parity_matrix"]["summary"]["ei_daily_verdict"] == "blocked_identity"
    assert record["parity_matrix"]["summary"]["n_blocked_missing_producer"] == 9
    assert {g["code"] for g in record["grounds"]} == set(GROUND_CODES)
    assert all(g["blocks"] is True for g in record["grounds"])
    assert record["feasible_80pct_joint_case_within_remaining"] is False
    assert record["conditional_annex_not_authorized"]["authorized"] is False
    assert record["conditional_annex_not_authorized"]["registration_created"] is False
    assert not any(record["authorized"].values())
    assert record["remaining_schedule"]["remaining_games_estimate_current_floor"] == 832
    assert verify_readiness_record(record)["readiness_sha256"] == record["readiness_sha256"]


def test_synthetic_feasible_power_still_capped_no_go() -> None:
    sched = remaining_schedule(
        decision_day=date(2026, 10, 5), source_day=date(2026, 10, 1), games_played_through_source=0
    )
    record = _build(schedule=sched, as_of_date="2026-10-05")
    assert record["feasible_80pct_joint_case_within_remaining"] is True
    assert record["decision"] == "prospective_no_go"  # synthetic cap + no challenger/controls


def test_build_refuses_tampered_648_manifest() -> None:
    manifest = _manifest_648()
    manifest["candidate"] = "forged_finalist"
    with pytest.raises(ValueError, match="content hash mismatch"):
        _build(manifest_648=manifest)


def test_build_refuses_638_verdict_flip_unresealed() -> None:
    live = _live_638()
    live["readiness_verdicts"]["ei_daily"]["verdict"] = "qualified"
    with pytest.raises(ReadinessInconsistentError, match="canonical"):
        _build(live_638=live)


def test_build_refuses_resealed_638_verdict_inconsistent() -> None:
    live = _live_638()
    live["readiness_verdicts"]["ei_daily"]["verdict"] = "qualified"
    live["readiness_verdicts"]["ei_daily"]["qualified"] = True
    live["overall"] = overall_verdict(live["readiness_verdicts"])
    body = {k: v for k, v in live.items() if k != "evidence_sha256"}
    live["evidence_sha256"] = records_digest(body)
    with pytest.raises(ReadinessInconsistentError, match="ei_daily verdict"):
        _build(live_638=live)


def test_build_refuses_rights_tamper_resealed() -> None:
    live = _live_638()
    live["live_inventory"][0]["source_rights"]["permitted_live_private"] = True
    body = {k: v for k, v in live.items() if k != "evidence_sha256"}
    live["evidence_sha256"] = records_digest(body)
    with pytest.raises(ReadinessInconsistentError, match="rights permitted"):
        _build(live_638=live)


def test_build_refuses_bound_mismatch_and_go_input() -> None:
    b572, b573, b574 = _bounds()
    b573_bad = dict(b573, manifest_sha256=_sha("other"))
    with pytest.raises(ReadinessInconsistentError, match="cross-bind"):
        _build(bound_573=b573_bad)
    with pytest.raises(ReadinessInconsistentError, match="go"):
        _build(bound_572=dict(b572, decision="enroll_go", enroll=True))


def test_build_refuses_schedule_tamper() -> None:
    sched = remaining_schedule(decision_day=date(2026, 12, 14))
    sched["remaining_games_estimate_current_floor"] = 99999
    with pytest.raises(ReadinessInconsistentError, match="remaining schedule recomputed"):
        _build(schedule=sched)


def _resealed(record: dict[str, Any]) -> dict[str, Any]:
    body = {k: v for k, v in record.items() if k != "readiness_sha256"}
    body["readiness_sha256"] = records_digest(body)
    return body


def test_verify_rejects_unresealed_tamper() -> None:
    record = _build()
    record["decision"] = "prospective_go"
    with pytest.raises(ReadinessInconsistentError, match="canonical digest"):
        verify_readiness_record(record)


def test_verify_rejects_resealed_ground_flip() -> None:
    record = _build()
    record["grounds"][0]["blocks"] = False
    with pytest.raises(ReadinessInconsistentError, match="must block"):
        verify_readiness_record(_resealed(record))


def test_verify_rejects_resealed_challenger_and_template() -> None:
    record = _build()
    record["challenger"]["selected_candidate"] = "forged"
    with pytest.raises(ReadinessInconsistentError, match="challenger must be None"):
        verify_readiness_record(_resealed(record))
    record2 = _build()
    record2["conditional_annex_not_authorized"]["authorized"] = True
    with pytest.raises(ReadinessInconsistentError, match="NOT AUTHORIZED"):
        verify_readiness_record(_resealed(record2))


def test_verify_rejects_resealed_required_games() -> None:
    record = _build()
    record["analytic_power"]["required_games_at_contract_floor"] = 1
    with pytest.raises(ReadinessInconsistentError, match="analytic_power recomputed"):
        verify_readiness_record(_resealed(record))


def test_parity_matrix_recomputes_from_primitives() -> None:
    live = _live_638()
    parity = build_parity_matrix(
        live["live_inventory"],
        live["readiness_verdicts"],
        selected_candidate=None,
        matched_minutes_status="withheld",
    )
    assert parity["summary"]["n_qualified"] == 0
    ei = next(a for a in parity["arms"] if a["arm"] == "ei_daily")
    assert ei["config_identity"]["digest_equal_to_frozen_pin"] is False
    assert ei["rights"]["permitted_live_private"] is True
    controls = {c["forecast"]: c for c in parity["controls"]}
    assert controls["matched_minutes_ten_arm"]["status"] == "withheld"
    assert controls["challenger"]["status"] == "no_candidate"


# --- CLI guards (both layouts) + refuse-overwrite --------------------------------------------


def test_main_rejects_output_inside_repo_both_layouts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import bil
    from bil.evaluation.m12_prospective_readiness import main

    fake_repo = tmp_path / "fake-repo"
    fake_repo.mkdir()
    missing = tmp_path / "missing-input.json"
    common = [
        "--manifest-648",
        str(missing),
        "--evidence-648",
        str(missing),
        "--live-638",
        str(missing),
        "--manifest-572",
        str(missing),
        "--record-573",
        str(missing),
        "--decision-574",
        str(missing),
        "--evidence-637",
        str(missing),
        "--fixture",
        str(missing),
    ]
    monkeypatch.chdir(fake_repo)
    inside = fake_repo / "should-not-exist-649.json"
    with pytest.raises(SystemExit, match="outside the repository"):
        main([*common, "--output", str(inside)])
    assert not inside.exists()
    monkeypatch.chdir(tmp_path)
    inside_pkg = Path(bil.__file__).resolve().parent / "should-not-exist-649.json"
    with pytest.raises(SystemExit, match="outside the repository"):
        main([*common, "--output", str(inside_pkg)])
    assert not inside_pkg.exists()


def test_main_missing_inputs_returns_2(tmp_path: Path) -> None:
    from bil.evaluation.m12_prospective_readiness import main

    missing = tmp_path / "missing-input.json"
    out = tmp_path / "out-649.json"
    rc = main(
        [
            "--manifest-648",
            str(missing),
            "--evidence-648",
            str(missing),
            "--live-638",
            str(missing),
            "--manifest-572",
            str(missing),
            "--record-573",
            str(missing),
            "--decision-574",
            str(missing),
            "--evidence-637",
            str(missing),
            "--fixture",
            str(missing),
            "--output",
            str(out),
        ]
    )
    assert rc == 2
    assert not out.exists()


def _as_pinned(record: dict[str, Any]) -> dict[str, Any]:
    """Re-pin a synthetic record's bound hashes to real constants (non-synthetic)."""
    bound = record["bound_inputs"]
    sel = bound["selection_648"]
    sel["manifest_content_sha256"] = EXPECTED_648_MANIFEST_CONTENT_SHA256
    sel["manifest_file_sha256"] = EXPECTED_648_MANIFEST_FILE_SHA256
    sel["evidence_file_sha256"] = EXPECTED_648_EVIDENCE_FILE_SHA256
    sel["module_sha256"] = EXPECTED_648_MODULE_SHA256
    bound["live_638"]["evidence_sha256"] = EXPECTED_638_EVIDENCE_SHA256
    bound["panel_637"]["evidence_file_sha256"] = EXPECTED_637_EVIDENCE_FILE_SHA256
    bound["manifest_572_rebuilt"]["manifest_sha256"] = EXPECTED_572_REBUILT_MANIFEST_SHA256
    bound["skipped_record_573"]["record_sha256"] = EXPECTED_573_RECORD_SHA256
    bound["skipped_record_573"]["manifest_sha256"] = EXPECTED_572_REBUILT_MANIFEST_SHA256
    bound["decision_574"]["decision_sha256"] = EXPECTED_574_DECISION_SHA256
    record["synthetic_fixture"] = False
    return _resealed(record)


def test_build_rejects_tampered_637_sha_nonsynthetic() -> None:
    with pytest.raises(ReadinessInconsistentError, match="637 evidence file sha256"):
        _build(synthetic_fixture=False, evidence_637_file_sha256=_sha("tampered637"))


def test_verify_rejects_resealed_637_pin_tamper() -> None:
    pinned = _as_pinned(_build())
    assert verify_readiness_record(pinned)["decision"] == "prospective_no_go"
    pinned["bound_inputs"]["panel_637"]["evidence_file_sha256"] = _sha("tampered637")
    with pytest.raises(ReadinessInconsistentError, match="bound 637 evidence file sha256"):
        verify_readiness_record(_resealed(pinned))


def test_nb1_subgate_week_never_feasible_and_cells_sorted() -> None:
    scan = [
        {
            "series_label": "synthetic_unsorted",
            "source": "synthetic",
            "control_note": "synthetic",
            "games_per_week": 49.0,
            "scan": [
                {
                    "effect_vs_base_points": 0.30,
                    "cells": [
                        {
                            "n_weeks": 20,
                            "joint_passage_rate": 0.10,
                            "pass_vs_base_rate": 0.1,
                            "pass_vs_other_rate": 0.1,
                            "draws": 100,
                        },
                        {
                            "n_weeks": 15,
                            "joint_passage_rate": 0.99,
                            "pass_vs_base_rate": 0.99,
                            "pass_vs_other_rate": 0.99,
                            "draws": 100,
                        },
                    ],
                }
            ],
        }
    ]
    feas = empirical_feasibility(scan, remaining_games=5000, remaining_weeks_estimate=60.0)
    row = feas["series"][0]["effects"][0]
    assert [c["n_weeks"] for c in row["cells"]] == [15, 20]
    assert row["first_weeks_at_or_above_80pct_joint_recomputed"] is None
    assert row["feasible_within_remaining"] is False


def test_nb2_verify_rederives_analytic_receipt_empirical_rows() -> None:
    record = _build()
    # Analytic row tamper (p_one flipped) + reseal must fail full re-derivation.
    tampered = json.loads(json.dumps(record))
    tampered["analytic_power"]["rows"][0]["analytic_at_remaining_n"]["p_one_control_at_effect"] = (
        0.99
    )
    with pytest.raises(ReadinessInconsistentError, match="analytic_power recomputed"):
        verify_readiness_record(_resealed(tampered))
    # Receipt coverage gate flipped + reseal must fail.
    tampered2 = json.loads(json.dumps(record))
    for row in tampered2["receipt_loss_sensitivity"]["rows"]:
        row["coverage_gate_95pct_met"] = True
    with pytest.raises(ReadinessInconsistentError, match="receipt_loss_sensitivity recomputed"):
        verify_readiness_record(_resealed(tampered2))
    # Empirical first-80 / feasible flag flipped + reseal must fail arithmetic re-derive.
    tampered3 = json.loads(json.dumps(record))
    tampered3["empirical_power"]["series"][0]["effects"][3]["feasible_within_remaining"] = True
    with pytest.raises(ReadinessInconsistentError, match="empirical_power recomputed"):
        verify_readiness_record(_resealed(tampered3))


def test_nb3_failure_derivation_from_variants_payload() -> None:
    live = _live_638()
    battery = live["timing_battery"]["delivery_battery"]
    battery["variants"] = {"missing": {"admitted": 15}}
    body = {k: v for k, v in live.items() if k != "evidence_sha256"}
    live["evidence_sha256"] = records_digest(body)
    assessment = offline_rehearsal_assessment(live)
    fc = assessment["failure_cases"]
    assert fc["expected_games"] == 15
    assert fc["each_single_failure_variant_loses_one_game"] is False
    assert fc["single_case_loss_rate"] == 0.0
    # Real-shape payload: every failure variant loses exactly one of 15.
    live2 = _live_638()
    fc2 = offline_rehearsal_assessment(live2)["failure_cases"]
    assert fc2["each_single_failure_variant_loses_one_game"] is True
    assert fc2["single_case_loss_rate"] == pytest.approx(1.0 / 15.0)


def test_nb4_evidence_648_module_sha_crosscheck() -> None:
    evidence = _evidence_648()
    evidence["module_sha256"] = _sha("wrongmodule")
    with pytest.raises(ReadinessInconsistentError, match="evidence module_sha256"):
        _build(evidence_648=evidence)


def test_nb5_output_roots_layout_gating(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import bil.evaluation.m12_prospective_readiness as mod

    # Source layout: parents[2] == "src" -> repo root is a refusal root.
    src_repo = tmp_path / "repo"
    fake_src_file = src_repo / "src" / "bil" / "evaluation" / "mod.py"
    fake_src_file.parent.mkdir(parents=True)
    fake_src_file.touch()
    (src_repo / "pyproject.toml").touch()
    monkeypatch.setattr(mod, "__file__", str(fake_src_file))
    cwd_dir = tmp_path / "cwd"
    cwd_dir.mkdir(exist_ok=True)
    monkeypatch.chdir(cwd_dir)
    roots = mod._output_refusal_roots()
    assert src_repo.resolve() in roots
    # Shallow --target layout: parents[2] != "src", no pyproject at parents[3]
    # -> shallow parent must NOT become a refusal root (outputs stay usable).
    shallow = tmp_path / "shallow-target"
    fake_shallow_file = shallow / "bil" / "evaluation" / "mod.py"
    fake_shallow_file.parent.mkdir(parents=True)
    fake_shallow_file.touch()
    monkeypatch.setattr(mod, "__file__", str(fake_shallow_file))
    roots2 = mod._output_refusal_roots()
    assert tmp_path.resolve() not in roots2
    out = tmp_path / "evidence-shallow.json"
    mod._guard_output(out)  # must not raise SystemExit
    assert not out.exists()


def test_write_refuses_overwrite(tmp_path: Path) -> None:
    record = _build()
    target = tmp_path / "readiness-649.json"
    write_readiness_record(record, target)
    assert target.exists()
    with pytest.raises(ValueError, match="overwrite"):
        write_readiness_record(record, target)
    # Content unchanged after refused overwrite.
    on_disk = json.loads(target.read_text(encoding="utf-8"))
    assert verify_readiness_record(on_disk)["readiness_sha256"] == record["readiness_sha256"]
