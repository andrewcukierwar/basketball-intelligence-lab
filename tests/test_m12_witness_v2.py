"""Issue #618 witness-correction (v2) fixtures — synthetic only, no enrollment."""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import subprocess
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from bil.evaluation import m12_cohort as mc
from bil.evaluation import m12_preregistration as mp
from bil.evaluation import m12_witness_v2 as v2

FAKE_SHA = "a" * 64
FAKE_MANIFEST_SHA = "b" * 64
FAKE_MINUTES_IDENTITY: dict[str, Any] = {
    "availability_calibration_version": "availability-calibration-issue-545-v1",
    "rotations_version": "m12-rotations-issue-567-v1",
    "deterministic_control": "bil.models.m12_rotations.deterministic_control",
    "source_sha256": {"synthetic.py": "b" * 64},
    "source_sha256_digest": "c" * 64,
}
START_DAY = date(2027, 1, 4)
GID = "0022600001"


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
        ten_arm_statuses={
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
        },
        matched_minutes_qualified=True,
        matched_minutes_reasons=(),
        sample_anchors=anchors,
        remaining_games_upper_bound=5000,
        minutes_identity=FAKE_MINUTES_IDENTITY,
        pin_source="synthetic_fixture",
    )


def _arm_pin(manifest: dict[str, Any], arm: str) -> str:
    pin = mc.expected_model_pin(manifest, arm)
    assert pin is not None, arm
    return pin


def _make(
    *,
    gid: str,
    arm: str,
    margin: float,
    prob: float,
    frozen: datetime,
    tip: datetime,
    generated: datetime,
    model_sha: str = FAKE_SHA,
    manifest_sha: str = FAKE_MANIFEST_SHA,
    correction_of: str | None = None,
    prev: str | None = None,
) -> dict[str, Any]:
    return mc.make_sealed_receipt(
        game_id=gid,
        arm=arm,
        margin_pred=margin,
        win_prob=prob,
        day=tip.date(),
        scheduled_tip=tip,
        actual_tip=tip + timedelta(minutes=2),
        generated_at=generated,
        frozen_at=frozen,
        model_version="synthetic-fixture-v1",
        model_sha256=model_sha,
        manifest_sha256=manifest_sha,
        correction_of=correction_of,
        prev_receipt_id=prev,
    )


# A chain spec: (arm, [(margin, prob, reason-or-None), ...]) in step order.
ChainSpec = list[tuple[str, list[tuple[float, float, str | None]]]]


def _chain_times() -> tuple[datetime, datetime]:
    now0 = datetime.now(UTC)
    return now0 + timedelta(minutes=28), now0 - timedelta(minutes=1)


def _build_rows(
    spec: ChainSpec,
    *,
    gid: str,
    frozen: datetime,
    tip: datetime,
    generated: datetime,
    pins: dict[str, str] | None = None,
    manifest_sha: str = FAKE_MANIFEST_SHA,
) -> list[dict[str, Any]]:
    pin_for = pins or {}
    rows: list[dict[str, Any]] = []
    prev: str | None = None
    for arm, steps in spec:
        previous: dict[str, Any] | None = None
        for margin, prob, _reason in steps:
            row = _make(
                gid=gid,
                arm=arm,
                margin=margin,
                prob=prob,
                frozen=frozen,
                tip=tip,
                generated=generated,
                model_sha=pin_for.get(arm, FAKE_SHA),
                manifest_sha=manifest_sha,
                correction_of=(str(previous["receipt_id"]) if previous else None),
                prev=prev,
            )
            rows.append(row)
            prev = str(row["receipt_id"])
            previous = row
    return rows


def _placeholders(
    spec: ChainSpec,
    *,
    gid: str = GID,
    pins: dict[str, str] | None = None,
    manifest_sha: str = FAKE_MANIFEST_SHA,
) -> tuple[list[dict[str, Any]], datetime, datetime]:
    tip, generated = _chain_times()
    rows = _build_rows(
        spec,
        gid=gid,
        frozen=generated,
        tip=tip,
        generated=generated,
        pins=pins,
        manifest_sha=manifest_sha,
    )
    return rows, tip, generated


def _reasons_for(placeholders: list[dict[str, Any]], spec: ChainSpec) -> dict[str, str]:
    reasons: dict[str, str] = {}
    for arm, steps in spec:
        arm_rows = [r for r in placeholders if r["arm"] == arm]
        for row, (_m, _p, reason) in zip(arm_rows, steps, strict=True):
            if reason is not None:
                reasons[str(row["receipt_id"])] = reason
    return reasons


def _witnessed_chain(
    tmp_path: Path,
    spec: ChainSpec,
    *,
    gid: str = GID,
    root_name: str = "witness",
    pins: dict[str, str] | None = None,
    manifest_sha: str = FAKE_MANIFEST_SHA,
) -> tuple[list[dict[str, Any]], bytes, bytes, dict[str, Any], datetime]:
    """Placeholder-build -> witness v2 bundle -> rebuild finals at ``seen``."""
    from bil.evaluation.m12_witness import encode, initialize, open_receipt, submit

    placeholders, tip, generated = _placeholders(
        spec, gid=gid, pins=pins, manifest_sha=manifest_sha
    )
    bundle = v2.build_correction_bundle_v2(
        placeholders, correction_reasons=_reasons_for(placeholders, spec)
    )
    root = tmp_path / root_name
    public = initialize(root)
    raw = submit(root, gid, encode(bundle))
    seen, body = open_receipt(public, gid, raw)
    assert body == bundle
    finals = _build_rows(
        spec,
        gid=gid,
        frozen=seen,
        tip=tip,
        generated=generated,
        pins=pins,
        manifest_sha=manifest_sha,
    )
    return finals, public, raw, bundle, seen


def _crafted_chain(
    tmp_path: Path,
    spec: ChainSpec,
    mutate: Any,
    *,
    gid: str = GID,
    root_name: str = "witness-crafted",
) -> tuple[list[dict[str, Any]], bytes, bytes, dict[str, Any], datetime]:
    """Like ``_witnessed_chain`` but ``mutate(bundle)`` rewrites the bundle
    (re-sealed by this helper) before witnessing; finals sit at its ``seen``."""
    from bil.evaluation.m12_witness import encode, initialize, submit

    placeholders, tip, generated = _placeholders(spec, gid=gid)
    bundle = v2.build_correction_bundle_v2(
        placeholders, correction_reasons=_reasons_for(placeholders, spec)
    )
    mutated = _resealed(mutate(copy.deepcopy(bundle)))
    root = tmp_path / root_name
    public = initialize(root)
    raw = submit(root, gid, encode(mutated))
    from bil.evaluation.m12_witness import open_receipt

    seen, _body = open_receipt(public, gid, raw)
    finals = _build_rows(spec, gid=gid, frozen=seen, tip=tip, generated=generated)
    return finals, public, raw, mutated, seen


def _by_arm_step(verdicts: list[dict[str, Any]], arm: str) -> list[dict[str, Any]]:
    return [v for v in verdicts if v["arm"] == arm]


def test_invalid_first_witnessed_correction_verified_with_content_binding(
    tmp_path: Path,
) -> None:
    spec: ChainSpec = [
        (
            "synthetic_candidate_fixture",
            [(4.0, 1.7, None), (-3.0, 0.4, "value_correction")],  # invalid prob, then fix
        ),
        ("ten_arm_reference", [(7.0, 0.7, None)]),  # untouched arm stays head step 0
    ]
    finals, public, raw, bundle, _seen = _witnessed_chain(tmp_path, spec)
    report = v2.verify_correction_bundle(finals, witness_raw=raw, witness_public=public)
    assert report["scheme"] == v2.SCHEME
    cand = _by_arm_step(report["verdicts"], "synthetic_candidate_fixture")
    assert cand[0]["clock_source"] == "witness_failed"
    assert cand[0]["witness_status"] == "superseded"
    assert cand[0]["witness_verified"] is False
    assert cand[1]["clock_source"] == "witness_verified"
    assert cand[1]["witness_verified"] is True
    assert cand[1]["is_chain_head"] is True
    assert cand[1]["chain_step"] == 1
    # Content binding: the verified head hash is the witnessed correction hash.
    assert (
        cand[1]["head_payload_sha256"]
        == (bundle["arms"]["synthetic_candidate_fixture"]["head_payload_sha256"])
    )
    assert report["per_arm"]["synthetic_candidate_fixture"]["chain_valid"] is True
    ctrl = _by_arm_step(report["verdicts"], "ten_arm_reference")
    assert ctrl[0]["witness_verified"] is True
    assert ctrl[0]["chain_step"] == 0


def test_tampered_correction_core_rejected(tmp_path: Path) -> None:
    spec: ChainSpec = [("ten_arm_reference", [(4.0, 1.7, None), (-3.0, 0.4, "value_correction")])]
    finals, public, raw, _bundle, _seen = _witnessed_chain(tmp_path, spec)
    tampered = [dict(r) for r in finals]
    tampered[1]["margin_pred"] = 99.0
    report = v2.verify_correction_bundle(tampered, witness_raw=raw, witness_public=public)
    verdict = report["verdicts"][1]
    assert verdict["witness_verified"] is False
    assert verdict["clock_source"] == "witness_failed"
    assert "witness_payload_mismatch" in verdict["reasons"]

    # Tampering the witnessed step payload itself (hash now stale) also fails.
    finals2, public2, _raw2, bundle2, _seen2 = _witnessed_chain(
        tmp_path, spec, root_name="witness-payload-tamper"
    )
    mut = copy.deepcopy(bundle2)
    mut["arms"]["ten_arm_reference"]["steps"][1]["payload"]["margin_pred"] = 42.0
    from bil.evaluation.m12_witness import encode, initialize, submit

    root = tmp_path / "witness-payload-tamper-2"
    public3 = initialize(root)
    raw3 = submit(root, GID, encode(mut))
    report3 = v2.verify_correction_bundle(finals2, witness_raw=raw3, witness_public=public3)
    assert report3["verdicts"][1]["witness_verified"] is False
    assert report3["verdicts"][1]["clock_source"] == "witness_failed"
    assert "step_payload_hash_mismatch" in {
        r for s in report3["per_arm"]["ten_arm_reference"]["steps"] for r in s["reasons"]
    }


def _resealed(bundle: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(bundle)
    out.pop("bundle_sha256", None)
    out["bundle_sha256"] = v2.step_payload_sha256(out)
    return out


def test_wrong_prev_hash_rejected_head_unadvanced(tmp_path: Path) -> None:
    spec: ChainSpec = [("ten_arm_reference", [(4.0, 1.7, None), (-3.0, 0.4, "value_correction")])]
    finals, _public, _raw, bundle, _seen = _witnessed_chain(tmp_path, spec)
    mut = copy.deepcopy(bundle)
    mut["arms"]["ten_arm_reference"]["steps"][1]["prev_payload_sha256"] = "0" * 64
    mut = _resealed(mut)
    from bil.evaluation.m12_witness import encode, initialize, submit

    root = tmp_path / "witness-wrong-prev"
    public = initialize(root)
    raw = submit(root, GID, encode(mut))
    report = v2.verify_correction_bundle(finals, witness_raw=raw, witness_public=public)
    steps = report["per_arm"]["ten_arm_reference"]["steps"]
    assert steps[1]["status"] == "rejected"
    assert "correction_prev_hash_mismatch" in steps[1]["reasons"]
    assert report["per_arm"]["ten_arm_reference"]["admitted_head_step"] == 0
    assert report["per_arm"]["ten_arm_reference"]["chain_valid"] is False
    assert report["verdicts"][1]["witness_verified"] is False
    assert report["verdicts"][1]["clock_source"] == "witness_failed"


def test_duplicate_valid_correction_first_valid_stands(tmp_path: Path) -> None:
    spec: ChainSpec = [("ten_arm_reference", [(4.0, 1.7, None), (-3.0, 0.4, "value_correction")])]
    finals, _public, _raw, bundle, _seen = _witnessed_chain(tmp_path, spec)
    # Craft a second, also-hash-valid correction claiming the same step index 1
    # with a different core, inserted after the first valid step 1. The declared
    # head stays the first correction.
    arm_entry = bundle["arms"]["ten_arm_reference"]
    tip = _parse(finals[0]["scheduled_tip"])
    generated = _parse(finals[0]["generated_at"])
    rival_placeholder = _make(
        gid=GID,
        arm="ten_arm_reference",
        margin=8.0,
        prob=0.55,
        frozen=generated,
        tip=tip,
        generated=generated,
        correction_of=str(finals[0]["receipt_id"]),
        prev=str(finals[0]["receipt_id"]),
    )
    rival_payload = v2.normalized_witness_payload(rival_placeholder)
    rival_step = {
        "step": 1,
        "kind": "correction",
        "reason": "value_correction",
        "prev_payload_sha256": arm_entry["steps"][0]["payload_sha256"],
        "payload": rival_payload,
        "payload_sha256": v2.step_payload_sha256(rival_payload),
    }
    mut = copy.deepcopy(bundle)
    mut["arms"]["ten_arm_reference"]["steps"].insert(2, rival_step)
    mut = _resealed(mut)
    from bil.evaluation.m12_witness import encode, initialize, submit

    root = tmp_path / "witness-duplicate-step"
    public = initialize(root)
    raw = submit(root, GID, encode(mut))
    # Rebuild the finals at the mutated bundle's witnessed instant (the helper's
    # finals carry the first witness's seen, which is a different instant).
    from bil.evaluation.m12_witness import open_receipt

    seen2, _body2 = open_receipt(public, GID, raw)
    final_initial = _make(
        gid=GID,
        arm="ten_arm_reference",
        margin=4.0,
        prob=1.7,
        frozen=seen2,
        tip=tip,
        generated=generated,
    )
    final_correction = _make(
        gid=GID,
        arm="ten_arm_reference",
        margin=-3.0,
        prob=0.4,
        frozen=seen2,
        tip=tip,
        generated=generated,
        correction_of=str(final_initial["receipt_id"]),
        prev=str(final_initial["receipt_id"]),
    )
    rival_final = _make(
        gid=GID,
        arm="ten_arm_reference",
        margin=8.0,
        prob=0.55,
        frozen=seen2,
        tip=tip,
        generated=generated,
        correction_of=str(final_initial["receipt_id"]),
        prev=str(final_initial["receipt_id"]),
    )
    report = v2.verify_correction_bundle(
        [final_initial, final_correction, rival_final],
        witness_raw=raw,
        witness_public=public,
    )
    steps = report["per_arm"]["ten_arm_reference"]["steps"]
    assert steps[1]["status"] == "admitted"
    assert steps[2]["status"] == "rejected"
    assert "duplicate_step_rejected_first_valid_stands" in steps[2]["reasons"]
    assert report["verdicts"][1]["witness_verified"] is True  # first valid stands
    rival = report["verdicts"][2]
    assert rival["witness_verified"] is False
    assert rival["clock_source"] == "witness_failed"
    assert "duplicate_step_rejected_first_valid_stands" in rival["reasons"]


def _parse(value: Any) -> datetime:
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return parsed.astimezone(UTC)


def test_v1_bundle_compatibility(tmp_path: Path) -> None:
    """#573 v1 bundles verify through the wrapper as length-1 chains."""
    from bil.evaluation.m12_witness import encode, initialize, open_receipt, submit

    now0 = datetime.now(UTC)
    tip = now0 + timedelta(minutes=28)
    generated = now0 - timedelta(minutes=1)
    placeholder = _make(
        gid=GID,
        arm="ten_arm_reference",
        margin=5.0,
        prob=0.6,
        frozen=generated,
        tip=tip,
        generated=generated,
    )
    bundle_v1 = mc.witness_bundle_payload([placeholder])
    root = tmp_path / "witness-v1"
    public = initialize(root)
    raw = submit(root, GID, encode(bundle_v1))
    seen, body = open_receipt(public, GID, raw)
    assert body == bundle_v1
    final = _make(
        gid=GID,
        arm="ten_arm_reference",
        margin=5.0,
        prob=0.6,
        frozen=seen,
        tip=tip,
        generated=generated,
    )
    report = v2.verify_correction_bundle([final], witness_raw=raw, witness_public=public)
    assert report["scheme"] == "m12_bundle_v1_compat"
    assert report["verdicts"][0]["witness_verified"] is True
    assert report["verdicts"][0]["clock_source"] == "witness_verified"
    # A correction core was never in the v1 bundle: still not verified (#573).
    correction = _make(
        gid=GID,
        arm="ten_arm_reference",
        margin=-2.0,
        prob=0.45,
        frozen=seen,
        tip=tip,
        generated=generated,
        correction_of=str(final["receipt_id"]),
        prev=str(final["receipt_id"]),
    )
    report2 = v2.verify_correction_bundle(
        [final, correction], witness_raw=raw, witness_public=public
    )
    assert report2["verdicts"][1]["witness_verified"] is False
    assert "witness_payload_mismatch" in report2["verdicts"][1]["reasons"]


def test_slot_grammar_respected(tmp_path: Path) -> None:
    """#540 grammar: game slots round-trip; correction-slot names are refused."""
    from bil.evaluation.m12_witness import encode, initialize, recover, submit

    assert re.fullmatch(v2.SLOT_PATTERN, GID)
    assert not re.fullmatch(v2.SLOT_PATTERN, f"{GID}-corr1")
    assert not re.fullmatch(v2.SLOT_PATTERN, "correction-1")
    now0 = datetime.now(UTC)
    tip = now0 + timedelta(minutes=28)
    generated = now0 - timedelta(minutes=1)
    placeholder = _make(
        gid=GID,
        arm="ten_arm_reference",
        margin=5.0,
        prob=0.6,
        frozen=generated,
        tip=tip,
        generated=generated,
    )
    bundle = v2.build_correction_bundle_v2([placeholder])
    root = tmp_path / "witness-grammar"
    public = initialize(root)
    raw = submit(root, GID, encode(bundle))  # grammar-valid slot round-trips
    assert recover(root, public, GID) == raw
    with pytest.raises(ValueError, match="witness refused"):
        submit(root, f"{GID}-corr1", encode(bundle))
    # First-wins: a conflicting second payload for the sealed slot is refused.
    other = copy.deepcopy(bundle)
    other["arms"]["ten_arm_reference"]["head_step"] = 99
    with pytest.raises(ValueError, match="witness refused"):
        submit(root, GID, encode(other))


def test_clock_mismatch_and_self_reported_labels(tmp_path: Path) -> None:
    spec: ChainSpec = [("ten_arm_reference", [(4.0, 1.7, None), (-3.0, 0.4, "value_correction")])]
    finals, public, raw, _bundle, seen = _witnessed_chain(tmp_path, spec)
    # Head receipt frozen one minute after the witnessed instant.
    off = [dict(r) for r in finals]
    off[1] = _make(
        gid=GID,
        arm="ten_arm_reference",
        margin=-3.0,
        prob=0.4,
        frozen=seen + timedelta(minutes=1),
        tip=_parse(finals[0]["scheduled_tip"]),
        generated=_parse(finals[0]["generated_at"]),
        correction_of=str(finals[0]["receipt_id"]),
        prev=str(finals[0]["receipt_id"]),
    )
    report = v2.verify_correction_bundle(off, witness_raw=raw, witness_public=public)
    assert report["verdicts"][1]["clock_source"] == "witness_failed"
    assert "witness_clock_mismatch" in report["verdicts"][1]["reasons"]
    assert report["verdicts"][1]["witness_verified"] is False
    # No witness material: honest self-reported fallback.
    plain = v2.verify_correction_bundle(finals)
    assert plain["clock_source_counts"] == {"self_reported": 2}
    assert all(v["witness_verified"] is False for v in plain["verdicts"])
    # Token without a key: still unverified, never upgraded.
    tokened = v2.verify_correction_bundle(finals, witness_raw=raw)
    assert tokened["clock_source_counts"] == {"self_reported_with_unverified_witness_token": 2}
    # Corrupted envelope bytes: unverifiable, fails closed.
    broken = v2.verify_correction_bundle(
        finals, witness_raw=raw[:-4] + b"zzzz", witness_public=public
    )
    assert broken["clock_source_counts"] == {"witness_failed": 2}
    assert broken["witness_verified_count"] == 0


def test_builder_reason_enum_and_shape(tmp_path: Path) -> None:
    now0 = datetime.now(UTC)
    tip = now0 + timedelta(minutes=28)
    generated = now0 - timedelta(minutes=1)
    initial = _make(
        gid=GID,
        arm="ten_arm_reference",
        margin=4.0,
        prob=1.7,
        frozen=generated,
        tip=tip,
        generated=generated,
    )
    correction = _make(
        gid=GID,
        arm="ten_arm_reference",
        margin=-3.0,
        prob=0.4,
        frozen=generated,
        tip=tip,
        generated=generated,
        correction_of=str(initial["receipt_id"]),
        prev=str(initial["receipt_id"]),
    )
    with pytest.raises(ValueError, match="frozen correction reason"):
        v2.build_correction_bundle_v2([initial, correction])
    with pytest.raises(ValueError, match="frozen correction reason"):
        v2.build_correction_bundle_v2(
            [initial, correction],
            correction_reasons={str(correction["receipt_id"]): "oops_correction"},
        )
    with pytest.raises(ValueError, match="first step"):
        v2.build_correction_bundle_v2([correction])
    other_game = _make(
        gid="0022600002",
        arm="ten_arm_reference",
        margin=1.0,
        prob=0.5,
        frozen=generated,
        tip=tip,
        generated=generated,
    )
    with pytest.raises(ValueError, match="one game"):
        v2.build_correction_bundle_v2([initial, other_game])
    bundle = v2.build_correction_bundle_v2(
        [initial, correction],
        correction_reasons={str(correction["receipt_id"]): "clock_correction"},
    )
    steps = bundle["arms"]["ten_arm_reference"]["steps"]
    assert [s["kind"] for s in steps] == ["initial", "correction"]
    assert steps[1]["reason"] == "clock_correction"
    assert steps[1]["prev_payload_sha256"] == steps[0]["payload_sha256"]
    assert "frozen_at" not in steps[0]["payload"]
    assert "correction_of" not in steps[1]["payload"]


def test_upgrade_cohort_verdicts_end_to_end(tmp_path: Path) -> None:
    """Invalid first stays rejected; its witnessed valid correction admits."""
    manifest = _synthetic_go_manifest()
    manifest_sha = str(manifest["manifest_sha256"])
    arm = "synthetic_candidate_fixture"
    pins = {arm: _arm_pin(manifest, arm)}
    spec: ChainSpec = [(arm, [(4.0, 1.7, None), (-3.0, 0.4, "value_correction")])]
    finals, public, raw, _bundle, _seen = _witnessed_chain(
        tmp_path, spec, pins=pins, manifest_sha=manifest_sha
    )
    cohort = mc.verify_sealed_receipts(finals, manifest=manifest)
    assert cohort["verdicts"][0]["admitted"] is False
    assert "value_out_of_range" in cohort["verdicts"][0]["reasons"]
    assert cohort["verdicts"][1]["admitted"] is True
    assert cohort["verdicts"][1]["clock_source"] == "self_reported"

    v2_report = v2.verify_correction_bundle(finals, witness_raw=raw, witness_public=public)
    upgraded = v2.upgrade_cohort_verdicts(cohort["verdicts"], v2_report)
    assert upgraded[0]["admitted"] is False
    assert upgraded[1]["admitted"] is True
    assert upgraded[1]["clock_source"] == "witness_verified"
    assert upgraded[1]["reasons"] == []
    assert upgraded[1]["witness_v2_verified"] is True

    # Tampered correction upgrades to nothing: cohort hash still blocks it.
    finals_t = [dict(r) for r in finals]
    finals_t[1]["margin_pred"] = 77.0
    cohort_t = mc.verify_sealed_receipts(finals_t, manifest=manifest)
    v2_t = v2.verify_correction_bundle(finals_t, witness_raw=raw, witness_public=public)
    upgraded_t = v2.upgrade_cohort_verdicts(cohort_t["verdicts"], v2_t)
    assert upgraded_t[1]["admitted"] is False
    assert upgraded_t[1]["clock_source"] == "witness_failed"


def test_cli_refuse_overwrite(tmp_path: Path) -> None:
    spec: ChainSpec = [("ten_arm_reference", [(4.0, 1.7, None), (-3.0, 0.4, "value_correction")])]
    finals, public, raw, _bundle, _seen = _witnessed_chain(tmp_path, spec)
    receipts_path = tmp_path / "receipts.json"
    receipts_path.write_text(json.dumps(finals), encoding="utf-8")
    raw_path = tmp_path / "envelope.raw"
    raw_path.write_bytes(raw)
    pub_path = tmp_path / "fixture.pub"
    pub_path.write_bytes(public)
    output = tmp_path / "verdict.json"
    args = [
        "--receipts",
        str(receipts_path),
        "--witness-raw",
        str(raw_path),
        "--witness-public",
        str(pub_path),
        "--output",
        str(output),
    ]
    assert v2.main(args) == 0
    written = json.loads(output.read_text(encoding="utf-8"))
    assert written["witness_verified_count"] == 1
    assert written["verdicts"][1]["clock_source"] == "witness_verified"
    before = output.read_bytes()
    assert v2.main(args) == 2  # refuse-overwrite, clean exit code
    assert output.read_bytes() == before


def test_fs_free_import_laziness(tmp_path: Path) -> None:
    """Importing v2 loads neither the cohort generators nor the witness module."""
    pkg_dir = str(Path(v2.__file__).resolve().parents[2])
    env = {**os.environ, "PYTHONPATH": pkg_dir}
    code = (
        "import bil.evaluation.m12_witness_v2, sys, json; "
        "names=['bil.evaluation.m12_cohort','bil.evaluation.m12_witness',"
        "'bil.models.m12_direct_margin','bil.evaluation.m12_preregistration']; "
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
    assert loaded == {name: False for name in loaded}


# --- PR #623 repair tests (B1, N1, N2, N4, N6) -------------------------------------------

ARM = "ten_arm_reference"
SPEC2: ChainSpec = [(ARM, [(4.0, 1.7, None), (-3.0, 0.4, "value_correction")])]


def _submit_mutated(
    tmp_path: Path, bundle: dict[str, Any], *, gid: str, root_name: str
) -> tuple[bytes, bytes, datetime]:
    from bil.evaluation.m12_witness import encode, initialize, open_receipt, submit

    root = tmp_path / root_name
    public = initialize(root)
    raw = submit(root, gid, encode(_resealed(bundle)))
    seen, _body = open_receipt(public, gid, raw)
    return public, raw, seen


def test_correction_receipt_cannot_verify_against_initial_step(tmp_path: Path) -> None:
    """N1: step 0 hand-built from a correction core must not verify that correction."""
    placeholders, tip, generated = _placeholders(SPEC2)
    bundle = v2.build_correction_bundle_v2(
        placeholders, correction_reasons=_reasons_for(placeholders, SPEC2)
    )
    corr_step = bundle["arms"][ARM]["steps"][1]
    bundle["arms"][ARM]["steps"] = [
        {
            "step": 0,
            "kind": "initial",
            "payload": copy.deepcopy(corr_step["payload"]),
            "payload_sha256": corr_step["payload_sha256"],
        }
    ]
    bundle["arms"][ARM]["head_step"] = 0
    bundle["arms"][ARM]["head_payload_sha256"] = corr_step["payload_sha256"]
    public, raw, seen = _submit_mutated(tmp_path, bundle, gid=GID, root_name="n1")
    finals = _build_rows(SPEC2, gid=GID, frozen=seen, tip=tip, generated=generated)
    report = v2.verify_correction_bundle(finals, witness_raw=raw, witness_public=public)
    verdict = report["verdicts"][1]
    assert verdict["witness_verified"] is False
    assert verdict["clock_source"] == "witness_failed"
    assert "correction_link_mismatch" in verdict["reasons"]


def test_clock_only_correction_refused_and_handbuilt_fails_closed(tmp_path: Path) -> None:
    """N2: pure clock corrections commit nothing new (frozen_at is stripped)."""
    spec: ChainSpec = [(ARM, [(4.0, 0.5, None), (4.0, 0.5, "clock_correction")])]
    placeholders, _tip, _generated = _placeholders(spec)
    with pytest.raises(ValueError, match="identical to predecessor"):
        v2.build_correction_bundle_v2(
            placeholders, correction_reasons=_reasons_for(placeholders, spec)
        )
    # Hand-built equal-payload correction chain still fails closed.
    spec1: ChainSpec = [(ARM, [(4.0, 0.5, None)])]
    ph1, tip, generated = _placeholders(spec1)
    bundle = v2.build_correction_bundle_v2(ph1)
    step0 = bundle["arms"][ARM]["steps"][0]
    bundle["arms"][ARM]["steps"].append(
        {
            "step": 1,
            "kind": "correction",
            "reason": "clock_correction",
            "prev_payload_sha256": step0["payload_sha256"],
            "payload": copy.deepcopy(step0["payload"]),
            "payload_sha256": step0["payload_sha256"],
        }
    )
    bundle["arms"][ARM]["head_step"] = 1
    bundle["arms"][ARM]["head_payload_sha256"] = step0["payload_sha256"]
    public, raw, seen = _submit_mutated(tmp_path, bundle, gid=GID, root_name="n2")
    finals = _build_rows(spec, gid=GID, frozen=seen, tip=tip, generated=generated)
    report = v2.verify_correction_bundle(finals, witness_raw=raw, witness_public=public)
    assert report["verdicts"][1]["witness_verified"] is False
    assert "correction_predecessor_unverified" in report["verdicts"][1]["reasons"]
    assert report["verdicts"][0]["witness_verified"] is False


def test_superseded_predecessor_clock_checked(tmp_path: Path) -> None:
    """N4: a predecessor frozen off-seen fails its own clock; head logic unchanged."""
    finals, public, raw, _bundle, seen = _crafted_chain(
        tmp_path, SPEC2, lambda b: b, root_name="n4"
    )
    tip = _parse(finals[0]["scheduled_tip"])
    generated = _parse(finals[0]["generated_at"])
    initial_off = _make(
        gid=GID,
        arm=ARM,
        margin=4.0,
        prob=1.7,
        frozen=seen - timedelta(seconds=5),
        tip=tip,
        generated=generated,
    )
    correction = _make(
        gid=GID,
        arm=ARM,
        margin=-3.0,
        prob=0.4,
        frozen=seen,
        tip=tip,
        generated=generated,
        correction_of=str(initial_off["receipt_id"]),
        prev=str(initial_off["receipt_id"]),
    )
    report = v2.verify_correction_bundle(
        [initial_off, correction], witness_raw=raw, witness_public=public
    )
    assert report["verdicts"][0]["clock_source"] == "witness_failed"
    assert report["verdicts"][0]["witness_status"] == "clock_mismatch"
    assert "witness_clock_mismatch" in report["verdicts"][0]["reasons"]
    assert report["verdicts"][1]["witness_verified"] is True


def test_wrong_predecessor_rejected(tmp_path: Path) -> None:
    """N6: correction_of naming a different receipt than the predecessor step's."""
    finals, public, raw, _bundle, seen = _crafted_chain(
        tmp_path, SPEC2, lambda b: b, root_name="n6-wrong-pred"
    )
    tip = _parse(finals[0]["scheduled_tip"])
    generated = _parse(finals[0]["generated_at"])
    wrong = _make(
        gid=GID,
        arm=ARM,
        margin=-3.0,
        prob=0.4,
        frozen=seen,
        tip=tip,
        generated=generated,
        correction_of="f" * 64,
        prev=str(finals[0]["receipt_id"]),
    )
    report = v2.verify_correction_bundle([finals[0], wrong], witness_raw=raw, witness_public=public)
    assert report["verdicts"][1]["witness_verified"] is False
    assert "correction_link_mismatch" in report["verdicts"][1]["reasons"]


def test_withheld_predecessor_rejected(tmp_path: Path) -> None:
    """N6: correction head without its predecessor receipt supplied fails closed."""
    finals, public, raw, _bundle, _seen = _crafted_chain(
        tmp_path, SPEC2, lambda b: b, root_name="n6-withheld"
    )
    report = v2.verify_correction_bundle([finals[1]], witness_raw=raw, witness_public=public)
    assert report["verdicts"][0]["witness_verified"] is False
    assert "correction_predecessor_unverified" in report["verdicts"][0]["reasons"]


def test_forged_reason_rejected(tmp_path: Path) -> None:
    """N6: a reason outside the frozen enum rejects the step."""

    def mutate(bundle: dict[str, Any]) -> dict[str, Any]:
        bundle["arms"][ARM]["steps"][1]["reason"] = "made_up_reason"
        return bundle

    finals, public, raw, _bundle, _seen = _crafted_chain(
        tmp_path, SPEC2, mutate, root_name="n6-reason"
    )
    report = v2.verify_correction_bundle(finals, witness_raw=raw, witness_public=public)
    steps = report["per_arm"][ARM]["steps"]
    assert steps[1]["status"] == "rejected"
    assert "unknown_correction_reason" in steps[1]["reasons"]
    assert report["verdicts"][1]["witness_verified"] is False


def test_forged_arm_rejected(tmp_path: Path) -> None:
    """N6: a step payload for a forged arm rejects the step."""

    def mutate(bundle: dict[str, Any]) -> dict[str, Any]:
        step = bundle["arms"][ARM]["steps"][1]
        step["payload"]["arm"] = "forged_arm"
        step["payload_sha256"] = v2.step_payload_sha256(step["payload"])
        return bundle

    finals, public, raw, _bundle, _seen = _crafted_chain(
        tmp_path, SPEC2, mutate, root_name="n6-arm"
    )
    report = v2.verify_correction_bundle(finals, witness_raw=raw, witness_public=public)
    steps = report["per_arm"][ARM]["steps"]
    assert steps[1]["status"] == "rejected"
    assert "step_payload_arm_game_mismatch" in steps[1]["reasons"]
    assert report["verdicts"][1]["witness_verified"] is False


def test_reordered_steps_rejected(tmp_path: Path) -> None:
    """N6: correction before initial is out of sequence and prev-mismatched."""

    def mutate(bundle: dict[str, Any]) -> dict[str, Any]:
        bundle["arms"][ARM]["steps"].reverse()
        return bundle

    finals, public, raw, _bundle, _seen = _crafted_chain(
        tmp_path, SPEC2, mutate, root_name="n6-reorder"
    )
    report = v2.verify_correction_bundle(finals, witness_raw=raw, witness_public=public)
    first = report["per_arm"][ARM]["steps"][0]
    assert first["status"] == "rejected"
    assert "step_index_out_of_sequence" in first["reasons"]
    assert "correction_prev_hash_mismatch" in first["reasons"]
    assert report["verdicts"][1]["witness_verified"] is False


def test_dropped_step_head_mismatch(tmp_path: Path) -> None:
    """N6: dropping the initial step leaves the correction unlinked and headless."""

    def mutate(bundle: dict[str, Any]) -> dict[str, Any]:
        bundle["arms"][ARM]["steps"] = bundle["arms"][ARM]["steps"][1:]
        return bundle

    finals, public, raw, _bundle, _seen = _crafted_chain(
        tmp_path, SPEC2, mutate, root_name="n6-drop"
    )
    report = v2.verify_correction_bundle(finals, witness_raw=raw, witness_public=public)
    assert report["per_arm"][ARM]["admitted_head_step"] is None
    assert report["per_arm"][ARM]["chain_valid"] is False
    assert report["witness_verified_count"] == 0
    for verdict in report["verdicts"]:
        assert len(verdict["reasons"]) == len(set(verdict["reasons"]))  # N5: deduped


def test_multigame_upgrade_no_index_collision(tmp_path: Path) -> None:
    """B1 reviewer repros: triple-only matching across chained per-game upgrades."""
    gid_a, gid_b, gid_c = "0022600001", "0022600002", "0022600003"
    # Game A: correction frozen 5s before A's seen -> its own report rejects it.
    finals_a, pub_a, raw_a, _b_a, seen_a = _crafted_chain(
        tmp_path, SPEC2, lambda b: b, gid=gid_a, root_name="b1-a"
    )
    tip_a = _parse(finals_a[0]["scheduled_tip"])
    gen_a = _parse(finals_a[0]["generated_at"])
    corr_a_bad = _make(
        gid=gid_a,
        arm=ARM,
        margin=-3.0,
        prob=0.4,
        frozen=seen_a - timedelta(seconds=5),
        tip=tip_a,
        generated=gen_a,
        correction_of=str(finals_a[0]["receipt_id"]),
        prev=str(finals_a[0]["receipt_id"]),
    )
    report_a = v2.verify_correction_bundle(
        [finals_a[0], corr_a_bad], witness_raw=raw_a, witness_public=pub_a
    )
    assert report_a["verdicts"][1]["clock_source"] == "witness_failed"
    # Game B: honest single initial, verified under B's own seen.
    finals_b, pub_b, raw_b, _b_b, seen_b = _crafted_chain(
        tmp_path, [(ARM, [(5.0, 0.6, None)])], lambda b: b, gid=gid_b, root_name="b1-b"
    )
    report_b = v2.verify_correction_bundle(finals_b, witness_raw=raw_b, witness_public=pub_b)
    assert report_b["verdicts"][0]["witness_verified"] is True
    # Game C: invalid initial (witness-layer head, cohort-invalid value).
    finals_c, pub_c, raw_c, _b_c, seen_c = _crafted_chain(
        tmp_path, [(ARM, [(5.0, 1.7, None)])], lambda b: b, gid=gid_c, root_name="b1-c"
    )
    report_c = v2.verify_correction_bundle(finals_c, witness_raw=raw_c, witness_public=pub_c)

    def row(
        index: int, gid: str, receipt: dict[str, Any], reasons: list[str], admitted: bool
    ) -> dict[str, Any]:
        return {
            "index": index,
            "game_id": gid,
            "arm": ARM,
            "receipt_id": receipt["receipt_id"],
            "reasons": list(reasons),
            "admitted": admitted,
            "clock_source": "self_reported",
        }

    store_rows = [
        row(0, gid_a, finals_a[0], ["value_out_of_range"], False),
        row(1, gid_a, corr_a_bad, [], True),
        row(2, gid_b, finals_b[0], [], True),
        row(3, gid_c, finals_c[0], ["value_out_of_range"], False),
    ]

    def chained(rows: list[dict[str, Any]], reports: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out = [dict(r) for r in rows]
        for rep in reports:
            out = v2.upgrade_cohort_verdicts(out, rep)
        return out

    for order in ([report_a, report_b, report_c], [report_b, report_c, report_a]):
        out = chained(store_rows, order)
        # (1) A's clock-mismatched correction stays failed under A's seen in both orders.
        assert out[1]["admitted"] is False, order
        assert out[1]["clock_source"] == "witness_failed"
        assert "witness_clock_mismatch" in out[1]["reasons"]
        assert out[1]["witness_v2_seen_at"] == seen_a.isoformat()
        # B's honest initial verifies under B's seen only.
        assert out[2]["admitted"] is True
        assert out[2]["clock_source"] == "witness_verified"
        assert out[2]["witness_v2_seen_at"] == seen_b.isoformat()
        # (2) C's invalid initial never borrows A's/B's verdict: cohort reason stands.
        assert out[3]["admitted"] is False
        assert "value_out_of_range" in out[3]["reasons"]
        assert out[3]["witness_v2_seen_at"] == seen_c.isoformat()

    # (3) pos-guard repro: target row past the per-game verdict count still fails closed.
    filler_gid = "0022600099"
    filler = [row(i, filler_gid, {"receipt_id": f"{i:064d}"}, [], True) for i in range(4)]
    shifted = [
        *filler,
        row(4, gid_a, finals_a[0], ["value_out_of_range"], False),
        row(5, gid_a, corr_a_bad, [], True),
    ]
    out = v2.upgrade_cohort_verdicts(shifted, report_a)
    assert out[5]["admitted"] is False
    assert out[5]["clock_source"] == "witness_failed"
    assert "witness_clock_mismatch" in out[5]["reasons"]
    assert out[0]["clock_source"] == "self_reported"  # other-game rows untouched
    assert "witness_v2_status" not in out[0]
