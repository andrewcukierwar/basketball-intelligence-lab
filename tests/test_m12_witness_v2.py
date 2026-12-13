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

    now0 = datetime.now(UTC)
    tip = now0 + timedelta(minutes=28)
    generated = now0 - timedelta(minutes=1)
    pin_for = pins or {}

    def build(frozen: datetime, *, finals: bool) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        prev: str | None = None
        built: dict[str, dict[str, Any]] = {}
        for arm, steps in spec:
            previous_final: dict[str, Any] | None = None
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
                    correction_of=(str(previous_final["receipt_id"]) if previous_final else None),
                    prev=prev,
                )
                built[f"{arm}:{len([r for r in rows if r['arm'] == arm])}"] = row
                rows.append(row)
                prev = str(row["receipt_id"])
                previous_final = row
        _ = finals
        return rows

    placeholders = build(generated, finals=False)
    reasons: dict[str, str] = {}
    for arm, steps in spec:
        arm_rows = [r for r in placeholders if r["arm"] == arm]
        for row, (_m, _p, reason) in zip(arm_rows, steps, strict=True):
            if reason is not None:
                reasons[str(row["receipt_id"])] = reason
    bundle = v2.build_correction_bundle_v2(placeholders, correction_reasons=reasons)
    root = tmp_path / root_name
    public = initialize(root)
    raw = submit(root, gid, encode(bundle))
    seen, body = open_receipt(public, gid, raw)
    assert body == bundle
    finals = build(seen, finals=True)
    return finals, public, raw, bundle, seen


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
