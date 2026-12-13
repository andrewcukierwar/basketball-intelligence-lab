"""Issue #573 cohort guard/scorer fixtures (synthetic; the real manifest is NO-GO)."""

from __future__ import annotations

import ast
import copy
import hashlib
import json
import math
import os
import subprocess
import sys
from datetime import UTC, date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from bil.evaluation import m12_cohort as mc
from bil.evaluation import m12_preregistration as mp

FAKE_SHA = "a" * 64
FAKE_MINUTES_IDENTITY: dict[str, Any] = {
    "availability_calibration_version": "availability-calibration-issue-545-v1",
    "rotations_version": "m12-rotations-issue-567-v1",
    "deterministic_control": "bil.models.m12_rotations.deterministic_control",
    "source_sha256": {"synthetic.py": "b" * 64},
    "source_sha256_digest": "c" * 64,
}
START_DAY = date(2027, 1, 4)  # Monday


def _real_scorer_sha() -> str:
    return hashlib.sha256(Path(mp.__file__).read_bytes()).hexdigest()


def _honest_manifest(**overrides: Any) -> dict[str, Any]:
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
    evidence = {
        **mp.CANDIDATE_EVIDENCE_571,
        "selected_candidate": "synthetic_candidate_fixture",
    }
    return _honest_manifest(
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


def _phi(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _game_id(i: int) -> str:
    return f"002260{i:04d}"


def _tip_for(day: date) -> datetime:
    return datetime.combine(day, time(19, 0), tzinfo=timezone.utc)


def _arm_pin(manifest: dict[str, Any], arm: str) -> str:
    """Per-arm manifest pin slot (mirrors mc.expected_model_pin's binding)."""
    pin = mc.expected_model_pin(manifest, arm)
    assert pin is not None, arm
    return pin


def _receipts_and_outcomes(
    manifest: dict[str, Any],
    *,
    n_games: int = 200,
    candidate_offset: float = 0.0,
    playoff_games: int = 0,
    quantiles: bool = False,
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    manifest_sha = str(manifest["manifest_sha256"])
    receipts: list[dict[str, Any]] = []
    outcomes: dict[str, dict[str, Any]] = {}
    prev: str | None = None
    total = n_games + playoff_games
    for i in range(total):
        playoff = i >= n_games
        day = START_DAY + timedelta(days=((i % n_games) // 8) * 7 + (i % 3))
        if playoff:
            day = START_DAY + timedelta(days=7 * (i - n_games))
        margin = float(((i * 7) % 31) - 15) or 3.0
        gid = _game_id(i + 1)
        tip = _tip_for(day)
        actual = tip + timedelta(minutes=2)
        outcomes[gid] = {
            "margin": margin,
            "day": day,
            "actual_tip_at": actual.isoformat(),
            "finalized_at": (tip + timedelta(hours=3)).isoformat(),
            "strict_grading_eligible": True,
            "playoff": playoff,
        }
        for arm, offset in (
            ("synthetic_candidate_fixture", candidate_offset),
            ("ten_arm_reference", 3.0),
            ("matched_minutes_variant", 2.5),
        ):
            pred = margin + offset
            pq = None
            if quantiles:
                pq = {"0.05": pred - 22.0, "0.50": pred, "0.95": pred + 22.0}
            receipt = mc.make_sealed_receipt(
                game_id=gid,
                arm=arm,
                margin_pred=pred,
                win_prob=_phi(pred / 13.5),
                day=day,
                scheduled_tip=tip,
                actual_tip=actual,
                generated_at=tip - timedelta(minutes=29),
                frozen_at=tip - timedelta(minutes=27),
                model_version="synthetic-fixture-v1",
                model_sha256=_arm_pin(manifest, arm),
                manifest_sha256=manifest_sha,
                pred_quantiles=pq,
                playoff=playoff,
                prev_receipt_id=prev,
            )
            prev = str(receipt["receipt_id"])
            receipts.append(receipt)
    return receipts, outcomes


def _score(manifest: Any, receipts: Any, outcomes: Any, **kwargs: Any) -> dict[str, Any]:
    kwargs.setdefault("rehearsal", True)
    kwargs.setdefault("synthetic_test_seam", True)
    kwargs.setdefault("draws", 200)
    kwargs.setdefault("seed", 535)
    return mc.score_cohort(manifest, receipts, outcomes, **kwargs)


# --- enrollment guard --------------------------------------------------------------------


def test_guard_refuses_no_go_manifest_and_creates_nothing(tmp_path: Path) -> None:
    manifest = _honest_manifest()
    store = tmp_path / "store"
    with pytest.raises(mc.EnrollmentBarredError) as caught:
        mc.collect_cohort(
            manifest, store_dir=store, window_start=START_DAY, window_end=date(2027, 5, 17)
        )
    reason = caught.value.reason
    assert reason["decision"] == "readiness_no_go"
    assert reason["barred_code"] == "readiness_no_go"
    assert reason["missing_prerequisites"] == manifest["readiness"]["missing_prerequisites"]
    assert "no_qualifying_challenger" in reason["missing_prerequisites"]
    assert not store.exists()


def test_guard_refuses_synthetic_go_without_seam_and_no_writes(tmp_path: Path) -> None:
    manifest = _synthetic_go_manifest()
    assert manifest["readiness"]["decision"] == "enroll_go"
    store = tmp_path / "store"
    with pytest.raises(mc.EnrollmentBarredError) as caught:
        mc.collect_cohort(
            manifest, store_dir=store, window_start=START_DAY, window_end=date(2027, 5, 17)
        )
    assert caught.value.reason["barred_code"] == "synthetic_fixture_capped_at_no_go"
    assert caught.value.reason["pin_source"] == "synthetic_fixture"
    assert not store.exists()


def test_synthetic_seam_rejects_real_manifest(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="synthetic test seam"):
        mc.collect_cohort(
            _honest_manifest(),
            store_dir=tmp_path / "store",
            window_start=START_DAY,
            window_end=date(2027, 5, 17),
            synthetic_test_seam=True,
        )
    assert not (tmp_path / "store").exists()


def test_synthetic_seam_allows_labelled_go_and_store(tmp_path: Path) -> None:
    manifest = _synthetic_go_manifest()
    store = tmp_path / "store"
    record = mc.collect_cohort(
        manifest,
        store_dir=store,
        window_start=START_DAY,
        window_end=date(2027, 5, 17),
        synthetic_test_seam=True,
    )
    assert record["synthetic_test_seam"] is True
    assert record["synthetic_label"] == "synthetic_test_fixture_not_production"
    assert (store / "enrollment.json").is_file()
    assert (store / "receipts.jsonl").is_file()
    # Window must start on a Monday (checked on the seam path too).
    with pytest.raises(ValueError, match="Monday"):
        mc.collect_cohort(
            manifest,
            store_dir=tmp_path / "store2",
            window_start=date(2027, 1, 5),
            window_end=date(2027, 5, 17),
            synthetic_test_seam=True,
        )


def test_scorer_refuses_real_no_go_manifest() -> None:
    manifest = _honest_manifest()
    receipts, outcomes = _receipts_and_outcomes(_synthetic_go_manifest(), n_games=8)
    with pytest.raises(mc.EnrollmentBarredError):
        mc.score_cohort(manifest, receipts, outcomes)


# --- receipt verification ------------------------------------------------------------------


def _single_game_receipts(manifest: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    receipts, outcomes = _receipts_and_outcomes(manifest, n_games=1)
    return receipts, outcomes


def test_receipt_verification_valid_chain_and_counts() -> None:
    manifest = _synthetic_go_manifest()
    receipts, outcomes = _receipts_and_outcomes(manifest, n_games=3)
    actuals = {gid: o["actual_tip_at"] for gid, o in outcomes.items()}
    report = mc.verify_sealed_receipts(receipts, manifest=manifest, actual_tips_by_game=actuals)
    assert report["admitted"] == 9
    assert report["rejected"] == 0
    assert report["missing_arm_game_count"] == 0
    assert report["late_count"] == 0


def test_receipt_verification_rejects_clock_late_tamper_and_version() -> None:
    manifest = _synthetic_go_manifest()
    base, outcomes = _single_game_receipts(manifest)
    model_sha = _arm_pin(manifest, "synthetic_candidate_fixture")
    manifest_sha = str(manifest["manifest_sha256"])
    gid = _game_id(1)
    tip = _tip_for(START_DAY)
    actual = tip + timedelta(minutes=2)

    def one(**overrides: Any) -> dict[str, Any]:
        kwargs: dict[str, Any] = {
            "game_id": gid,
            "arm": "synthetic_candidate_fixture",
            "margin_pred": 4.0,
            "win_prob": 0.6,
            "day": START_DAY,
            "scheduled_tip": tip,
            "actual_tip": actual,
            "generated_at": tip - timedelta(minutes=29),
            "frozen_at": tip - timedelta(minutes=27),
            "model_version": "synthetic-fixture-v1",
            "model_sha256": model_sha,
            "manifest_sha256": manifest_sha,
        }
        kwargs.update(overrides)
        return mc.make_sealed_receipt(**kwargs)

    cases = {
        "generated_before_origin": one(generated_at=tip - timedelta(minutes=31)),
        "frozen_after_deadline": one(frozen_at=tip - timedelta(minutes=20)),
        "late_not_before_actual_tip": one(frozen_at=tip + timedelta(minutes=3)),
        "model_pin_mismatch": one(model_sha256="f" * 64),
    }
    for name, receipt in cases.items():
        report = mc.verify_sealed_receipts([receipt], manifest=manifest)
        assert report["admitted"] == 0, name
        assert name in report["counts_by_reason"], (name, report["counts_by_reason"])
        assert report["failed_forecasts_preserved"]

    tampered = dict(base[0])
    tampered["margin_pred"] = float(tampered["margin_pred"]) + 1.0
    report = mc.verify_sealed_receipts([tampered], manifest=manifest)
    assert report["admitted"] == 0
    assert "tampered_receipt_hash" in report["counts_by_reason"]
    assert outcomes  # fixture sanity


def test_receipt_verification_missing_fallback_and_correction() -> None:
    manifest = _synthetic_go_manifest()
    receipts, _outcomes = _receipts_and_outcomes(manifest, n_games=1)
    # Missing matched-minutes arm.
    missing = [r for r in receipts if r["arm"] != "matched_minutes_variant"]
    # Re-chain after dropping a row so only the missing-arm signal remains.
    prev: str | None = None
    rechained: list[dict[str, Any]] = []
    for row in missing:
        fresh = mc.make_sealed_receipt(
            game_id=str(row["game_id"]),
            arm=str(row["arm"]),
            margin_pred=float(row["margin_pred"]),
            win_prob=float(row["win_prob"]),
            day=str(row["day"]),
            scheduled_tip=datetime.fromisoformat(str(row["scheduled_tip"])),
            actual_tip=datetime.fromisoformat(str(row["actual_tip"])),
            generated_at=datetime.fromisoformat(str(row["generated_at"])),
            frozen_at=datetime.fromisoformat(str(row["frozen_at"])),
            model_version=str(row["model_version"]),
            model_sha256=str(row["model_sha256"]),
            manifest_sha256=str(row["manifest_sha256"]),
            prev_receipt_id=prev,
        )
        prev = str(fresh["receipt_id"])
        rechained.append(fresh)
    report = mc.verify_sealed_receipts(rechained, manifest=manifest)
    assert report["missing_arm_game_count"] == 1
    assert report["per_game"][_game_id(1)]["missing_arms"] == ["matched_minutes_variant"]

    # Fallback receipt admitted and counted.
    fallback = dict(receipts[0])
    fallback["is_fallback"] = True
    fallback["receipt_id"] = mc.records_digest(
        {"core": mc.receipt_core(fallback), "prev_receipt_id": fallback.get("prev_receipt_id")}
    )
    # Rebuild cleanly instead: use the factory with fallback flag.
    model_sha = _arm_pin(manifest, "synthetic_candidate_fixture")
    manifest_sha = str(manifest["manifest_sha256"])
    tip = _tip_for(START_DAY)
    fb = mc.make_sealed_receipt(
        game_id=_game_id(1),
        arm="synthetic_candidate_fixture",
        margin_pred=4.0,
        win_prob=0.6,
        day=START_DAY,
        scheduled_tip=tip,
        actual_tip=tip + timedelta(minutes=2),
        generated_at=tip - timedelta(minutes=29),
        frozen_at=tip - timedelta(minutes=27),
        model_version="synthetic-fixture-v1",
        model_sha256=model_sha,
        manifest_sha256=manifest_sha,
        is_fallback=True,
    )
    fb_report = mc.verify_sealed_receipts([fb], manifest=manifest)
    assert fb_report["admitted"] == 1
    assert fb_report["fallback_count"] == 1

    # Correction after the first freeze: preserved, counted, not scored.
    correction = mc.make_sealed_receipt(
        game_id=_game_id(1),
        arm="synthetic_candidate_fixture",
        margin_pred=9.0,
        win_prob=0.7,
        day=START_DAY,
        scheduled_tip=tip,
        actual_tip=tip + timedelta(minutes=2),
        generated_at=tip - timedelta(minutes=29),
        frozen_at=tip - timedelta(minutes=26),
        model_version="synthetic-fixture-v1",
        model_sha256=model_sha,
        manifest_sha256=manifest_sha,
        correction_of=str(fb["receipt_id"]),
        prev_receipt_id=str(fb["receipt_id"]),
    )
    corr_report = mc.verify_sealed_receipts([fb, correction], manifest=manifest)
    assert corr_report["admitted"] == 1
    assert corr_report["correction_count"] == 1
    assert corr_report["duplicate_count"] == 1
    assert corr_report["rejected"] == 1


def test_witness_bound_receipt_verifies(tmp_path: Path) -> None:
    from bil.evaluation.m12_witness import encode, initialize, open_receipt, submit

    manifest = _synthetic_go_manifest()
    model_sha = _arm_pin(manifest, "synthetic_candidate_fixture")
    manifest_sha = str(manifest["manifest_sha256"])
    gid = _game_id(7)
    now0 = datetime.now(UTC)
    tip = now0 + timedelta(minutes=28)
    generated = now0 - timedelta(minutes=1)
    placeholder = mc.make_sealed_receipt(
        game_id=gid,
        arm="synthetic_candidate_fixture",
        margin_pred=4.0,
        win_prob=0.6,
        day=tip.date(),
        scheduled_tip=tip,
        actual_tip=tip + timedelta(minutes=2),
        generated_at=generated,
        frozen_at=generated,
        model_version="synthetic-fixture-v1",
        model_sha256=model_sha,
        manifest_sha256=manifest_sha,
    )
    payload = mc.witness_payload_for_receipt(placeholder)
    root = tmp_path / "witness"
    public = initialize(root)
    raw = submit(root, gid, encode(payload))
    seen, body = open_receipt(public, gid, raw)
    assert body == payload
    receipt = mc.make_sealed_receipt(
        game_id=gid,
        arm="synthetic_candidate_fixture",
        margin_pred=4.0,
        win_prob=0.6,
        day=tip.date(),
        scheduled_tip=tip,
        actual_tip=tip + timedelta(minutes=2),
        generated_at=generated,
        frozen_at=seen,
        model_version="synthetic-fixture-v1",
        model_sha256=model_sha,
        manifest_sha256=manifest_sha,
    )
    bound = mc.verify_witness_envelope(
        raw, public, gid, expected_payload=payload, expected_seen=seen
    )
    assert bound["seen_at"] == seen.isoformat()
    report = mc.verify_sealed_receipts(
        [receipt],
        manifest=manifest,
        witness_by_slot={f"{gid}|synthetic_candidate_fixture": (public, raw)},
    )
    assert report["admitted"] == 1
    tampered_raw = raw[:-2] + b"00"
    bad = mc.verify_sealed_receipts(
        [receipt],
        manifest=manifest,
        witness_by_slot={f"{gid}|synthetic_candidate_fixture": (public, tampered_raw)},
    )
    assert bad["admitted"] == 0


def test_append_only_store_and_tamper_rejection(tmp_path: Path) -> None:
    manifest = _synthetic_go_manifest()
    store = tmp_path / "store"
    mc.collect_cohort(
        manifest,
        store_dir=store,
        window_start=START_DAY,
        window_end=date(2027, 5, 17),
        synthetic_test_seam=True,
    )
    receipts, _outcomes = _receipts_and_outcomes(manifest, n_games=2)
    for receipt in receipts:
        mc.append_receipt(store, receipt)
    report = mc.verify_receipt_store(store, manifest=manifest)
    assert report["admitted"] == 6
    target = store / "receipts.jsonl"
    lines = target.read_text(encoding="utf-8").splitlines()
    row = json.loads(lines[0])
    row["margin_pred"] = float(row["margin_pred"]) + 5.0
    lines[0] = json.dumps(row, sort_keys=True)
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    tampered = mc.verify_receipt_store(store, manifest=manifest)
    assert tampered["admitted"] < 6
    assert "tampered_receipt_hash" in tampered["counts_by_reason"]


# --- independent scorer ---------------------------------------------------------------------


def test_scorer_paired_estimates_and_sensitivity() -> None:
    manifest = _synthetic_go_manifest()
    receipts, outcomes = _receipts_and_outcomes(manifest, quantiles=True)
    scored = _score(manifest, receipts, outcomes, expected_games=200)
    assert scored["scorer_version"] == mc.COHORT_SCORER_VERSION
    assert scored["n_paired_games"] == 200
    assert scored["paired_coverage_fraction"] == pytest.approx(1.0)
    assert scored["coverage_gate_pass"] is True
    for control in ("ten_arm_reference", "matched_minutes_variant"):
        contrast = scored["contrasts_vs_controls"][f"synthetic_candidate_fixture_minus_{control}"]
        assert contrast["passes_primary_gates"] is True
        assert contrast["delta_rmse_ci95"][1] < 0.0
        assert contrast["whole_game_sensitivity"]["delta_rmse_ci95"][1] < 0.0
        assert contrast["leave_one_game_out_delta_rmse_range"][1] < 0.0
    # Estimates reproduce the #572 scorer on the same sealed rows.
    rows = [
        {
            "game_id": int(str(r["game_id"])[-4:]),
            "arm": r["arm"],
            "margin_pred": r["margin_pred"],
            "win_prob": r["win_prob"],
            "day": r["day"],
        }
        for r in receipts
        if not r["playoff"]
    ]
    outcomes572 = {
        int(gid[-4:]): {"margin": o["margin"], "day": o["day"]}
        for gid, o in outcomes.items()
        if not o["playoff"]
    }
    reference = mp.score_sealed_forecasts(rows, outcomes572, expected_games=200, draws=200)
    for control in ("ten_arm_reference", "matched_minutes_variant"):
        mine = scored["contrasts_vs_controls"][f"synthetic_candidate_fixture_minus_{control}"]
        ref = reference["contrasts_vs_controls"][f"synthetic_candidate_fixture_minus_{control}"]
        assert mine["delta_rmse"] == pytest.approx(ref["delta_rmse"])
        assert mine["delta_rmse_ci95"] == pytest.approx(ref["delta_rmse_ci95"])
        assert mine["relative_improvement"] == pytest.approx(ref["relative_improvement"])
    # Full coverage but only 200 paired games: precision is honestly inconclusive.
    assert scored["outcome_decision"]["outcome"] == "inconclusive_inadequate_precision"
    assert scored["precision"]["precision_adequate"] is False
    assert scored["calibration"]["per_arm"]["synthetic_candidate_fixture"][0]["n"] >= 0
    assert scored["latency"]["deadline_slack_seconds_min"] == pytest.approx(120.0)
    assert scored["secondary_outputs"]["qualified_registered_secondary_outputs"] == []
    assert scored["secondary_outputs"]["status"] == "none_qualified_in_manifest"
    assert scored["arms"]["synthetic_candidate_fixture"]["margin_coverage"]["status"] == "computed"


def test_scorer_coverage_first_inconclusive() -> None:
    manifest = _synthetic_go_manifest()
    receipts, outcomes = _receipts_and_outcomes(manifest)
    kept: list[dict[str, Any]] = []
    prev: str | None = None
    for receipt in receipts:
        if receipt["arm"] == "matched_minutes_variant" and int(str(receipt["game_id"])[-4:]) > 100:
            continue
        row = dict(receipt)
        row["prev_receipt_id"] = prev
        row["receipt_id"] = mc.records_digest(
            {"core": mc.receipt_core(row), "prev_receipt_id": prev}
        )
        prev = str(row["receipt_id"])
        kept.append(row)
    scored = _score(manifest, kept, outcomes, expected_games=200)
    assert scored["n_paired_games"] == 100
    assert scored["coverage_gate_pass"] is False
    assert scored["outcome_decision"]["outcome"] == "inconclusive_insufficient_paired_coverage"
    # Estimates are still reported even though the outcome is inconclusive.
    assert "synthetic_candidate_fixture_minus_ten_arm_reference" in scored["contrasts_vs_controls"]


def test_scorer_failed_clocks_inconclusive_after_coverage() -> None:
    manifest = _synthetic_go_manifest()
    receipts, outcomes = _receipts_and_outcomes(manifest)
    for gid in [_game_id(i) for i in range(1, 6)]:
        outcomes[gid] = {**outcomes[gid], "actual_tip_at": None, "strict_grading_eligible": False}
    scored = _score(manifest, receipts, outcomes, expected_games=200)
    assert scored["n_paired_games"] == 195
    assert scored["coverage_gate_pass"] is True
    assert len(scored["clock_failures"]) == 5
    assert scored["outcome_decision"]["outcome"] == "inconclusive_failed_clocks"
    assert scored["receipt_verification"]["counts_by_reason"]["unknown_actual_tip"] == 15


def test_scorer_playoffs_separate_and_window_guard() -> None:
    manifest = _synthetic_go_manifest()
    receipts, outcomes = _receipts_and_outcomes(manifest, playoff_games=10)
    scored = _score(manifest, receipts, outcomes, expected_games=200)
    assert scored["playoffs_separate"]["n_playoff_outcome_games"] == 10
    assert scored["playoffs_separate"]["n_playoff_receipts"] == 30
    assert scored["n_expected_games"] == 200

    mutated = copy.deepcopy(manifest)
    mutated["scope_and_schedule"]["enrollment"]["window_end_date"] = "2027-05-17"
    mutated["scope_and_schedule"]["enrollment"]["window_start_date"] = "2027-01-04"
    resealed = mp.seal_manifest(mutated)
    now_before = datetime(2027, 5, 17, tzinfo=timezone.utc)
    with pytest.raises(ValueError, match="no enrolled window|window"):
        mc.assert_scoring_window_open(resealed, now_before)
    with pytest.raises(mc.WindowNotClosedError):
        _score(resealed, receipts, outcomes, rehearsal=False, now=now_before)
    # Rehearsal mode is labelled and bypasses the stopping check on synthetic data.
    rehearsed = _score(resealed, receipts, outcomes, rehearsal=True, now=now_before)
    assert rehearsed["rehearsal_labelled"] is True
    assert rehearsed["window_status"]["status"] == "skipped_rehearsal_synthetic_labelled"


def test_market_diagnostics_gate() -> None:
    manifest = _synthetic_go_manifest()
    _receipts, outcomes = _receipts_and_outcomes(manifest, n_games=4)
    quotes_no_clock = [
        {"game_id": gid, "spread": 1.0, "captured_at": o["actual_tip_at"], "basis": "details"}
        for gid, o in list(outcomes.items())[:2]
    ]
    for quote in quotes_no_clock:
        quote["captured_at"] = "2027-01-04T18:00:00+00:00"
    outcomes_broken = {gid: {**o, "actual_tip_at": None} for gid, o in outcomes.items()}
    skipped = mc.market_diagnostics(quotes_no_clock, outcomes_broken)
    assert skipped["status"] == "skipped_quotes_present_without_verified_clocks_or_basis"
    assert skipped["in_primary_selection"] is False
    ok = mc.market_diagnostics(quotes_no_clock, outcomes)
    assert ok["status"] == "computed_on_verified_quotes_and_clocks_only"
    assert ok["n_comparable"] == 2
    assert ok["in_primary_selection"] is False
    empty = mc.market_diagnostics(None, outcomes)
    assert empty["status"] == "skipped_no_quotes"


def test_outcomes_adapter_from_postgame_labels() -> None:
    payload = {
        "games": [
            {
                "game_id": "g1",
                "disposition": "matched",
                "home_final": 110,
                "away_final": 105,
                "strict_grading_eligible": True,
            },
            {
                "game_id": "g2",
                "disposition": "quarantined",
                "home_final": 100,
                "away_final": 99,
                "strict_grading_eligible": False,
                "strict_grading_reasons": ["game_quarantined:x"],
            },
        ],
        "clocks": [
            {
                "game_id": "g1",
                "game_date": "2027-01-04",
                "actual_tip_at": "2027-01-04T19:02:00+00:00",
                "finalized_at": "2027-01-04T22:00:00+00:00",
            },
            {
                "game_id": "g2",
                "game_date": "2027-01-04",
                "actual_tip_at": None,
                "finalized_at": None,
            },
        ],
    }
    outcomes = mc.outcomes_from_postgame_labels(payload)
    assert outcomes["g1"]["margin"] == 5.0
    assert outcomes["g1"]["strict_grading_eligible"] is True
    assert outcomes["g2"]["margin"] is None
    assert outcomes["g2"]["strict_grading_eligible"] is False


def test_scorer_direct_imports_limited_to_registered_constant_sources() -> None:
    # Direct imports only; transitive loading via #571/#572 is real and is
    # documented/tested separately in test_scorer_calls_no_generation_apis.
    tree = ast.parse(Path(mc.__file__).read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
    bil_imports = sorted(m for m in imported if m.startswith("bil."))
    allowed = {
        "bil.evaluation.m12_preregistration",
        "bil.models.m12_frozen_candidate",
        "bil.evaluation.m12_witness",
        "bil.data.postgame_verification",
    }
    assert set(bil_imports) <= allowed, bil_imports
    for module in bil_imports:
        for forbidden in (
            "m12_reference",
            "m12_direct_margin",
            "m12_simulation",
            "m12_player_sim",
            "m12_qualify",
            "availability_minutes",
            "m12_rotations",
        ):
            assert forbidden not in module, module


# --- repair round: B1 playoff chain, B2 call-site independence, N1-N7 ----------------------


def test_b1_playoff_mid_chain_verifies_whole_chain() -> None:
    """Reviewer repro shape: playoff game mid-chain must not break the chain."""
    manifest = _synthetic_go_manifest()
    manifest_sha = str(manifest["manifest_sha256"])
    receipts: list[dict[str, Any]] = []
    outcomes: dict[str, dict[str, Any]] = {}
    prev: str | None = None
    for i in range(40):
        day = START_DAY + timedelta(days=(i // 2) * 7 + (i % 2))
        margin = float(((i * 7) % 31) - 15) or 3.0
        gid = _game_id(i + 1)
        playoff = i == 9  # game 10, mid-chain
        tip = _tip_for(day)
        actual = tip + timedelta(minutes=2)
        outcomes[gid] = {
            "margin": margin,
            "day": day,
            "actual_tip_at": actual.isoformat(),
            "finalized_at": (tip + timedelta(hours=3)).isoformat(),
            "strict_grading_eligible": True,
            "playoff": playoff,
        }
        for arm, offset in (
            ("synthetic_candidate_fixture", 0.0),
            ("ten_arm_reference", 3.0),
            ("matched_minutes_variant", 2.5),
        ):
            pred = margin + offset
            receipt = mc.make_sealed_receipt(
                game_id=gid,
                arm=arm,
                margin_pred=pred,
                win_prob=_phi(pred / 13.5),
                day=day,
                scheduled_tip=tip,
                actual_tip=actual,
                generated_at=tip - timedelta(minutes=29),
                frozen_at=tip - timedelta(minutes=27),
                model_version="synthetic-fixture-v1",
                model_sha256=_arm_pin(manifest, arm),
                manifest_sha256=manifest_sha,
                playoff=playoff,
                prev_receipt_id=prev,
            )
            prev = str(receipt["receipt_id"])
            receipts.append(receipt)
    whole = mc.verify_sealed_receipts(receipts, manifest=manifest)
    assert whole["admitted"] == 120
    assert "hash_chain_break" not in whole["counts_by_reason"]
    scored = _score(manifest, receipts, outcomes, expected_games=39, draws=100)
    assert scored["n_paired_games"] == 39
    assert scored["paired_coverage_fraction"] == pytest.approx(1.0)
    assert "hash_chain_break" not in scored["receipt_verification_all_chain"]["counts_by_reason"]
    assert scored["playoffs_separate"]["n_playoff_receipts"] == 3
    assert scored["playoffs_separate"]["n_admitted"] == 3
    assert all(d["game_id"] != _game_id(11) for d in scored["protocol_deviations"]), scored[
        "protocol_deviations"
    ]


def test_b2_scorer_calls_no_generation_apis(tmp_path: Path) -> None:
    tree = ast.parse(Path(mc.__file__).read_text(encoding="utf-8"))
    targets = {
        "score_cohort",
        "verify_sealed_receipts",
        "verify_witness_envelope",
        "_summarize_receipt_verification",
        "_cluster_bootstrap",
        "_calibration_bins",
        "_margin_coverage",
        "market_diagnostics",
        "assert_scoring_window_open",
        "assert_enrollment_allowed",
        "collect_cohort",
        "witness_bundle_payload",
    }
    called: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name in targets:
            for sub in ast.walk(node):
                if isinstance(sub, ast.Call):
                    func = sub.func
                    if isinstance(func, ast.Name):
                        called.add(func.id)
                    elif isinstance(func, ast.Attribute):
                        called.add(func.attr)
    forbidden_exact = {
        "simulate_games",
        "score_fold",
        "forecast_minutes",
        "deterministic_control",
        "generate",
        "forecast",
        "predict",
        "fit",
    }
    offenders = sorted(
        name
        for name in called
        if name in forbidden_exact or name.startswith(("generate_", "simulate_", "forecast_"))
    )
    assert offenders == [], offenders
    doc = mc.__doc__ or ""
    assert "imports no forecast-generation" not in doc
    assert "calls no forecast-generation function" in doc
    assert "transitively loads generator modules" in doc
    assert "not exhaustive" in doc  # measured module list is a lower bound
    # sys.modules reality: transitive generator modules ARE loaded at import
    # (via #571/#572 — asserted here as a six-module lower bound, not exhaustive);
    # lazy witness/postgame modules are not.
    src_dir = str(Path(mc.__file__).resolve().parents[2])
    env = {**os.environ, "PYTHONPATH": src_dir}
    code = (
        "import bil.evaluation.m12_cohort, sys, json; "
        "names=['bil.models.m12_direct_margin','bil.models.m12_simulation',"
        "'bil.models.m12_rotations','bil.models.availability_calibration',"
        "'bil.evaluation.m12_reference','bil.evaluation.m12_qualify',"
        "'bil.evaluation.m12_witness','bil.data.postgame_verification']; "
        "print(json.dumps({n: n in sys.modules for n in names}))"
    )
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
    loaded = json.loads(proc.stdout.strip().splitlines()[-1])
    for name in (
        "bil.models.m12_direct_margin",
        "bil.models.m12_simulation",
        "bil.models.m12_rotations",
        "bil.models.availability_calibration",
        "bil.evaluation.m12_reference",
        "bil.evaluation.m12_qualify",
    ):
        assert loaded[name] is True, name
    assert loaded["bil.evaluation.m12_witness"] is False
    assert loaded["bil.data.postgame_verification"] is False


def _witnessed_game(
    tmp_path: Path, manifest: dict[str, Any], gid: str
) -> tuple[list[dict[str, Any]], bytes, bytes]:
    """Three arms of one game sealed through ONE #540 bundle slot (seen=freeze)."""
    from bil.evaluation.m12_witness import encode, initialize, submit

    manifest_sha = str(manifest["manifest_sha256"])
    now0 = datetime.now(UTC)
    tip = now0 + timedelta(minutes=28)
    generated = now0 - timedelta(minutes=1)
    arms = (
        ("synthetic_candidate_fixture", 4.0),
        ("ten_arm_reference", 7.0),
        ("matched_minutes_variant", 6.5),
    )

    def build(frozen: datetime) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        prev: str | None = None
        for arm, pred in arms:
            row = mc.make_sealed_receipt(
                game_id=gid,
                arm=arm,
                margin_pred=pred,
                win_prob=_phi(pred / 13.5),
                day=tip.date(),
                scheduled_tip=tip,
                actual_tip=tip + timedelta(minutes=2),
                generated_at=generated,
                frozen_at=frozen,
                model_version="synthetic-fixture-v1",
                model_sha256=_arm_pin(manifest, arm),
                manifest_sha256=manifest_sha,
                prev_receipt_id=prev,
            )
            prev = str(row["receipt_id"])
            rows.append(row)
        return rows

    placeholders = build(generated)
    bundle = mc.witness_bundle_payload(placeholders)
    root = tmp_path / f"witness-{gid}"
    public = initialize(root)
    raw = submit(root, gid, encode(bundle))
    from bil.evaluation.m12_witness import open_receipt

    seen, body = open_receipt(public, gid, raw)
    assert body == bundle
    receipts = build(seen)
    return receipts, public, raw


def test_n1_witness_bundle_covers_all_arms_of_a_game(tmp_path: Path) -> None:
    manifest = _synthetic_go_manifest()
    gid = _game_id(21)
    receipts, public, raw = _witnessed_game(tmp_path, manifest, gid)
    report = mc.verify_sealed_receipts(
        receipts, manifest=manifest, witness_by_slot={gid: (public, raw)}
    )
    assert report["admitted"] == 3
    assert report["clock_source_counts"] == {"witness_verified": 3}
    assert all(v["witness_seen_at"] is not None for v in report["verdicts"])


def test_n2_store_witness_tokens_drive_clock_source(tmp_path: Path) -> None:
    manifest = _synthetic_go_manifest()
    gid = _game_id(22)
    receipts, public, raw = _witnessed_game(tmp_path, manifest, gid)
    tokened = mc.attach_witness_tokens(receipts, bundle_raw_by_game={gid: raw})
    store = tmp_path / "store"
    mc.collect_cohort(
        manifest,
        store_dir=store,
        window_start=date(2027, 1, 4),
        window_end=date(2027, 5, 17),
        synthetic_test_seam=True,
    )
    for row in tokened:
        mc.append_receipt(store, row)
    verified = mc.verify_receipt_store(store, manifest=manifest, witness_public=public)
    assert verified["admitted"] == 3
    assert verified["clock_source_counts"] == {"witness_verified": 3}
    labelled = mc.verify_receipt_store(store, manifest=manifest)
    assert labelled["admitted"] == 3
    assert labelled["clock_source_counts"] == {"self_reported_with_unverified_witness_token": 3}


def test_bundle_correction_with_unwitnessed_core_not_witness_verified(tmp_path: Path) -> None:
    """Blocker repro: bundle commits the FIRST (invalid) core per arm; a later
    correction with a different core was never witnessed and must not be
    labelled witness_verified, while honest first receipts still verify."""
    from bil.evaluation.m12_witness import encode, initialize, open_receipt, submit

    manifest = _synthetic_go_manifest()
    manifest_sha = str(manifest["manifest_sha256"])
    gid = _game_id(31)
    now0 = datetime.now(UTC)
    tip = now0 + timedelta(minutes=28)
    generated = now0 - timedelta(minutes=1)
    arms = (
        ("synthetic_candidate_fixture", 4.0, 1.7),  # invalid: prob out of range
        ("ten_arm_reference", 7.0, 0.7),
        ("matched_minutes_variant", 6.5, 0.65),
    )

    def build(frozen: datetime) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        prev: str | None = None
        for arm, pred, prob in arms:
            row = mc.make_sealed_receipt(
                game_id=gid,
                arm=arm,
                margin_pred=pred,
                win_prob=prob,
                day=tip.date(),
                scheduled_tip=tip,
                actual_tip=tip + timedelta(minutes=2),
                generated_at=generated,
                frozen_at=frozen,
                model_version="synthetic-fixture-v1",
                model_sha256=_arm_pin(manifest, arm),
                manifest_sha256=manifest_sha,
                prev_receipt_id=prev,
            )
            prev = str(row["receipt_id"])
            rows.append(row)
        return rows

    placeholders = build(generated)
    bundle = mc.witness_bundle_payload(placeholders)
    root = tmp_path / "witness-bundle-correction"
    public = initialize(root)
    raw = submit(root, gid, encode(bundle))
    seen, body = open_receipt(public, gid, raw)
    assert body == bundle
    firsts = build(seen)
    correction = mc.make_sealed_receipt(
        game_id=gid,
        arm="synthetic_candidate_fixture",
        margin_pred=-11.0,
        win_prob=0.3,
        day=tip.date(),
        scheduled_tip=tip,
        actual_tip=tip + timedelta(minutes=2),
        generated_at=generated,
        frozen_at=seen,
        model_version="synthetic-fixture-v1",
        model_sha256=_arm_pin(manifest, "synthetic_candidate_fixture"),
        manifest_sha256=manifest_sha,
        correction_of=str(firsts[0]["receipt_id"]),
        prev_receipt_id=str(firsts[2]["receipt_id"]),
    )
    receipts = mc.attach_witness_tokens([*firsts, correction], bundle_raw_by_game={gid: raw})
    report = mc.verify_sealed_receipts(receipts, manifest=manifest, witness_public=public)
    verdicts = {v["arm"] + (":corr" if v["index"] == 3 else ""): v for v in report["verdicts"]}
    # Honest first receipts: bundle source cores verify as witnessed.
    assert verdicts["synthetic_candidate_fixture"]["clock_source"] == "witness_verified"
    assert "value_out_of_range" in verdicts["synthetic_candidate_fixture"]["reasons"]
    assert verdicts["ten_arm_reference"]["admitted"] is True
    assert verdicts["ten_arm_reference"]["clock_source"] == "witness_verified"
    assert verdicts["matched_minutes_variant"]["admitted"] is True
    # Correction: content never witnessed -> rejected, NOT witness_verified.
    corr = verdicts["synthetic_candidate_fixture:corr"]
    assert corr["admitted"] is False
    assert "witness_payload_mismatch" in corr["reasons"]
    assert corr["clock_source"] == "witness_failed"
    assert corr["clock_source"] != "witness_verified"
    # Prior burn behaviour preserved: tampering an arm core in the store
    # changes the derived bundle, so every arm fails witness verification.
    tampered = [dict(r) for r in firsts]
    tampered[1]["margin_pred"] = float(tampered[1]["margin_pred"]) + 1.0
    tampered_report = mc.verify_sealed_receipts(
        tampered, manifest=manifest, witness_by_slot={gid: (public, raw)}
    )
    assert tampered_report["admitted"] == 0
    assert all(v["clock_source"] == "witness_failed" for v in tampered_report["verdicts"]), (
        tampered_report["verdicts"]
    )


def test_n3_first_valid_freeze_stands_invalid_then_valid_admits() -> None:
    manifest = _synthetic_go_manifest()
    manifest_sha = str(manifest["manifest_sha256"])
    tip = _tip_for(START_DAY)
    base_kwargs: dict[str, Any] = {
        "game_id": _game_id(3),
        "arm": "synthetic_candidate_fixture",
        "margin_pred": 4.0,
        "win_prob": 0.6,
        "day": START_DAY,
        "scheduled_tip": tip,
        "actual_tip": tip + timedelta(minutes=2),
        "model_version": "synthetic-fixture-v1",
        "model_sha256": _arm_pin(manifest, "synthetic_candidate_fixture"),
        "manifest_sha256": manifest_sha,
    }
    late = mc.make_sealed_receipt(
        generated_at=tip - timedelta(minutes=29),
        frozen_at=tip - timedelta(minutes=20),  # after T-25 deadline: invalid
        **base_kwargs,
    )
    correction = mc.make_sealed_receipt(
        generated_at=tip - timedelta(minutes=29),
        frozen_at=tip - timedelta(minutes=27),
        correction_of=str(late["receipt_id"]),
        prev_receipt_id=str(late["receipt_id"]),
        **base_kwargs,
    )
    report = mc.verify_sealed_receipts([late, correction], manifest=manifest)
    assert report["admitted"] == 1
    assert report["verdicts"][1]["admitted"] is True
    assert report["verdicts"][0]["reasons"] == ["frozen_after_deadline"]
    # A second, different valid receipt after the valid freeze is rejected.
    second = mc.make_sealed_receipt(
        generated_at=tip - timedelta(minutes=29),
        frozen_at=tip - timedelta(minutes=26),
        correction_of=str(correction["receipt_id"]),
        prev_receipt_id=str(correction["receipt_id"]),
        **{**base_kwargs, "margin_pred": 9.0},
    )
    report2 = mc.verify_sealed_receipts([late, correction, second], manifest=manifest)
    assert report2["admitted"] == 1
    assert "duplicate_after_first_freeze" in report2["verdicts"][2]["reasons"]


def test_n4_per_arm_pin_binding_rejects_cross_use() -> None:
    manifest = _synthetic_go_manifest()
    pins = {
        arm: _arm_pin(manifest, arm)
        for arm in ("synthetic_candidate_fixture", "ten_arm_reference", "matched_minutes_variant")
    }
    assert len(set(pins.values())) == 3
    assert str(manifest["scorer"]["code_sha256"]) not in pins.values()
    manifest_sha = str(manifest["manifest_sha256"])
    tip = _tip_for(START_DAY)

    def receipt_for(arm: str, pin: str) -> dict[str, Any]:
        return mc.make_sealed_receipt(
            game_id=_game_id(5),
            arm=arm,
            margin_pred=4.0,
            win_prob=0.6,
            day=START_DAY,
            scheduled_tip=tip,
            actual_tip=tip + timedelta(minutes=2),
            generated_at=tip - timedelta(minutes=29),
            frozen_at=tip - timedelta(minutes=27),
            model_version="synthetic-fixture-v1",
            model_sha256=pin,
            manifest_sha256=manifest_sha,
        )

    cross = receipt_for("synthetic_candidate_fixture", pins["ten_arm_reference"])
    report = mc.verify_sealed_receipts([cross], manifest=manifest)
    assert "model_pin_mismatch" in report["counts_by_reason"]
    scorer_pin = receipt_for("ten_arm_reference", str(manifest["scorer"]["code_sha256"]))
    report2 = mc.verify_sealed_receipts([scorer_pin], manifest=manifest)
    assert "model_pin_mismatch" in report2["counts_by_reason"]
    matched_cross = receipt_for("matched_minutes_variant", pins["synthetic_candidate_fixture"])
    report3 = mc.verify_sealed_receipts([matched_cross], manifest=manifest)
    assert "model_pin_mismatch" in report3["counts_by_reason"]


def test_n5_denominator_required_in_production() -> None:
    manifest = _synthetic_go_manifest()
    with pytest.raises(ValueError, match="expected_games must be supplied explicitly"):
        mc._resolve_expected_games(
            manifest, None, synthetic_test_seam=False, n_primary_outcomes=200
        )
    seam_value, seam_source = mc._resolve_expected_games(
        manifest, None, synthetic_test_seam=True, n_primary_outcomes=200
    )
    assert seam_value == 200
    assert "synthetic_test_seam" in seam_source
    scoped = copy.deepcopy(manifest)
    scoped["scope_and_schedule"]["enrollment"]["expected_games"] = 123
    scoped_value, scoped_source = mc._resolve_expected_games(
        scoped, None, synthetic_test_seam=False, n_primary_outcomes=200
    )
    assert (scoped_value, scoped_source) == (123, "manifest_scope")
    # Integration: seam scoring without an explicit denominator uses the
    # labelled fallback; production resolution is the helper above (no real
    # enroll_go manifest exists to reach it end-to-end).
    mutated = copy.deepcopy(manifest)
    mutated["scope_and_schedule"]["enrollment"]["window_end_date"] = "2020-01-06"
    mutated["scope_and_schedule"]["enrollment"]["window_start_date"] = "2019-12-30"
    resealed = mp.seal_manifest(mutated)
    receipts, outcomes = _receipts_and_outcomes(resealed, n_games=8)
    scored = mc.score_cohort(
        resealed,
        receipts,
        outcomes,
        rehearsal=False,
        synthetic_test_seam=True,
        now=datetime(2027, 6, 1, tzinfo=timezone.utc),
        draws=50,
    )
    assert scored["n_expected_games"] == 8
    assert scored["denominator_source"] == "synthetic_test_seam_fallback_outcome_count"


def test_n7_append_receipt_chain_head_guard(tmp_path: Path) -> None:
    manifest = _synthetic_go_manifest()
    store = tmp_path / "store"
    mc.collect_cohort(
        manifest,
        store_dir=store,
        window_start=date(2027, 1, 4),
        window_end=date(2027, 5, 17),
        synthetic_test_seam=True,
    )
    receipts, _outcomes = _receipts_and_outcomes(manifest, n_games=1)
    mc.append_receipt(store, receipts[0])
    target = store / "receipts.jsonl"
    before = target.read_text(encoding="utf-8")
    wrong_head = dict(receipts[1])
    wrong_head["prev_receipt_id"] = "0" * 64
    with pytest.raises(mc.ReceiptStoreError, match="chain head"):
        mc.append_receipt(store, wrong_head)
    assert target.read_text(encoding="utf-8") == before
    with pytest.raises(mc.ReceiptStoreError, match="does not exist"):
        mc.append_receipt(tmp_path / "missing-store", receipts[1])


# --- skipped-trial record ---------------------------------------------------------------------


def test_skipped_trial_record_determinism_and_content(tmp_path: Path) -> None:
    manifest = _honest_manifest()
    recorded_at = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
    first = mc.build_skipped_trial_record(manifest, recorded_at=recorded_at)
    second = mc.build_skipped_trial_record(manifest, recorded_at=recorded_at)
    assert first["record_sha256"] == second["record_sha256"]
    assert first["manifest_sha256"] == manifest["manifest_sha256"]
    assert first["decision"] == "readiness_no_go"
    assert first["missing_prerequisites"] == manifest["readiness"]["missing_prerequisites"]
    plan = mp.sample_size_plan()
    assert (
        first["sample_precision"]["required_games_at_contract_floor"]
        == (plan["required_games_at_contract_floor"])
    )
    assert (
        first["sample_precision"]["required_games_at_1pct_relative"]
        == (plan["required_games_at_1pct_relative"])
    )
    assert first["forecasts_collected"] == 0
    assert first["dates_enrolled"] == []
    out = tmp_path / "skipped.json"
    written = mc.write_skipped_trial_record(first, out)
    assert written.is_file()
    with pytest.raises(FileExistsError):
        mc.write_skipped_trial_record(first, out)
    tampered = dict(first)
    tampered["forecasts_collected"] = 3
    with pytest.raises(ValueError, match="canonical digest"):
        mc.write_skipped_trial_record(tampered, tmp_path / "other.json")


def test_skipped_trial_record_refused_for_go_manifest() -> None:
    # A synthetic GO manifest cannot verify, so record-building fails closed too.
    with pytest.raises(ValueError):
        mc.build_skipped_trial_record(
            _synthetic_go_manifest(), recorded_at=datetime(2026, 12, 13, tzinfo=timezone.utc)
        )


# --- CLI --------------------------------------------------------------------------------------


def _run_cli(args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    src_dir = str(Path(mc.__file__).resolve().parents[2])
    env = {**os.environ, "PYTHONPATH": src_dir}
    return subprocess.run(
        [sys.executable, "-m", "bil.evaluation.m12_cohort", *args],
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def test_cli_writes_skipped_record_refuse_overwrite(tmp_path: Path) -> None:
    manifest = _honest_manifest()
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    output = tmp_path / "skipped.json"
    proc = _run_cli(["--manifest", str(manifest_path), "--output", str(output)], tmp_path)
    assert proc.returncode == 0, proc.stderr
    payload = json.loads(proc.stdout)
    assert payload["status"] == "enrollment_barred"
    assert payload["forecasts_collected"] == 0
    record = json.loads(output.read_text(encoding="utf-8"))
    assert record["manifest_sha256"] == manifest["manifest_sha256"]
    assert record["missing_prerequisites"] == manifest["readiness"]["missing_prerequisites"]
    body = {k: v for k, v in record.items() if k != "record_sha256"}
    assert mc.records_digest(body) == record["record_sha256"]
    again = _run_cli(["--manifest", str(manifest_path), "--output", str(output)], tmp_path)
    assert again.returncode != 0
    assert "Traceback" not in again.stderr
    assert "refused" in again.stderr


def test_cli_cannot_reach_synthetic_seam(tmp_path: Path) -> None:
    manifest_path = tmp_path / "synthetic-go.json"
    manifest_path.write_text(json.dumps(_synthetic_go_manifest()), encoding="utf-8")
    output = tmp_path / "skipped.json"
    proc = _run_cli(["--manifest", str(manifest_path), "--output", str(output)], tmp_path)
    assert proc.returncode != 0
    assert not output.exists()


def test_import_is_filesystem_free_in_clean_process(tmp_path: Path) -> None:
    src_dir = str(Path(mc.__file__).resolve().parents[2])
    env = {**os.environ, "PYTHONPATH": src_dir}
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            "import bil.evaluation.m12_cohort as m; print(m.VERSION); print(m.MIN_PAIRED_COVERAGE)",
        ],
        cwd=str(tmp_path),
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert "m12-cohort-issue-573-v1" in proc.stdout
    assert "0.95" in proc.stdout
    assert list(tmp_path.iterdir()) == []
