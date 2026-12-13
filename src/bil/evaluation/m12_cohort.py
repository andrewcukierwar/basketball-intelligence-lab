"""Prospective cohort collection guard and independent grading (#573, M12.9.4).

This module is the enrollment/grader side of the #572 preregistration. It
collects nothing on its own authority: ``collect_cohort`` first re-verifies the
sealed #572 manifest and refuses enrollment unless the verified readiness
decision is a real (non-synthetic) ``enroll_go``. On the manifest in hand the
decision is ``readiness_no_go`` (no qualifying challenger from #571, the ten-arm
is not prospectively ready per #541, and sample precision is inadequate), so the
honest deliverable of this issue is a deterministic skipped-trial record (what
#574 consumes) plus machinery proven on synthetic/rehearsal fixtures only.

When enrollment legitimately opens in a future cycle, the machinery here:

* verifies every sealed forecast receipt against its independent clocks
  (origin T-30, freeze by T-25, both derived from the scheduled tip using the
  #572 constants), the witnessed actual tip, the manifest's pinned model hashes,
  and an append-only hash chain (a tampered receipt fails its digest). The
  first valid freeze stands: later duplicates/corrections are preserved and
  counted, never substituted. Fallback, missing-arm, correction and late counts
  are reported per game. Receipts may additionally be bound to #540 witness
  envelopes, whose independently witnessed ``seen`` instant must equal the
  receipt's freeze instant.
* scores the sealed cohort in a separate code path reading only the manifest,
  the sealed receipts and verified outcomes (the #538 postgame adapter shape).
  This module imports no forecast-generation module: paired estimates, Monday
  week-block intervals, whole-game sensitivity and leave-one-game-out ranges are
  recomputed here from the #572 registered constants (imported, never copied).
  The scorer refuses to run before the enrolled window closes unless explicitly
  labelled rehearsal mode on a synthetic-fixture manifest is in force.

Synthetic test seam (never reachable from the CLI): when a future fixture needs
to exercise the go-path, callers may pass ``synthetic_test_seam=True`` together
with a ``pin_source == "synthetic_fixture"`` manifest whose stored decision is
``enroll_go``. The seam checks only the manifest hash and the stored decision,
labels every output synthetic, and exists solely for tests. Production calls
(default) re-verify through #572, which caps every synthetic fixture at no-go,
and the guard double-checks the pin source before any output is created.

Market quotes (#489) are diagnostics only: they are scored solely when
comparable quotes and verified clocks are both present, and are never part of
the primary selection.

Importing this module reads no files: real outcome loading (#538) and witness
verification (#540) happen inside functions.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import statistics
import sys
import tempfile
from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from bil.evaluation.m12_preregistration import (
    CALIBRATION_N_BINS,
    CONTRACT_FLOOR_POINTS,
    FORBIDDEN_FEATURE_SUBSTRINGS,
    FREEZE_DEADLINE_MINUTES_BEFORE_TIP,
    MARGIN_COVERAGE_LEVELS,
    MAX_ABS_HOME_WIN_BIAS,
    MAX_ABS_MEAN_MARGIN_ERROR,
    MAX_WIN_LOGLOSS_DEGRADATION,
    MIN_PAIRED_COVERAGE,
    ORIGIN_MINUTES_BEFORE_TIP,
    PREDICTIVE_QUANTILES,
    SAFETY_SLICE_MAX_RELATIVE_INCREASE,
    SYNTHETIC_PIN_SOURCE,
    read_manifest,
    sample_size_plan,
    verify_manifest,
)
from bil.models.m12_frozen_candidate import (
    BOOTSTRAP_DRAWS,
    BOOTSTRAP_SEED,
    MIN_NONEMPTY_WEEKS,
    MIN_REL_IMPROVEMENT,
    PRIMARY_METRIC,
    SAFETY_SLICE_DEFINITION,
    SAFETY_SLICE_FLAGS,
    SELECTED_NONE,
)

VERSION = "m12-cohort-issue-573-v1"
COHORT_SCORER_VERSION = "m12-cohort-independent-scorer-v1"
ISSUE = 573
EVIDENCE_LABEL = "cohort_guard_skipped_trial_no_forecasts_collected"
CONTROL_ARMS: tuple[str, ...] = ("ten_arm_reference", "matched_minutes_variant")
ENROLLMENT_FILENAME = "enrollment.json"
RECEIPTS_FILENAME = "receipts.jsonl"
_SHA256_CHARS = frozenset("0123456789abcdef")
_RECEIPT_CORE_FIELDS: tuple[str, ...] = (
    "game_id",
    "arm",
    "margin_pred",
    "win_prob",
    "day",
    "scheduled_tip",
    "origin",
    "generated_at",
    "frozen_at",
    "deadline",
    "actual_tip",
    "model_version",
    "model_sha256",
    "manifest_sha256",
    "is_fallback",
    "correction_of",
    "playoff",
    "pred_quantiles",
    "pred_sd",
)
_RECEIPT_ALLOWED_KEYS = frozenset((*_RECEIPT_CORE_FIELDS, "prev_receipt_id", "receipt_id"))
_LATE_REASONS = frozenset(
    {"frozen_after_deadline", "late_not_before_actual_tip", "generated_after_freeze"}
)


class EnrollmentBarredError(ValueError):
    """Enrollment refused before any output creation; ``reason`` is machine-readable."""

    def __init__(self, reason: Mapping[str, Any]) -> None:
        self.reason: dict[str, Any] = dict(reason)
        super().__init__(
            f"enrollment barred ({self.reason.get('barred_code')}): "
            f"decision={self.reason.get('decision')} "
            f"missing={self.reason.get('missing_prerequisites')}"
        )


class WindowNotClosedError(ValueError):
    """Scoring attempted before the enrolled window's closing week ended."""

    def __init__(self, reason: Mapping[str, Any]) -> None:
        self.reason: dict[str, Any] = dict(reason)
        super().__init__(
            f"scoring refused before window close: window_end={self.reason.get('window_end_date')} "
            f"window_close={self.reason.get('window_close_date')} now={self.reason.get('now')}"
        )


# --- small shared helpers ------------------------------------------------------------


def records_digest(payload: Any) -> str:
    """Canonical SHA-256 digest (same encoding as the #572 manifest seal)."""
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(text.encode()).hexdigest()


def _is_sha256(value: Any) -> bool:
    text = str(value or "")
    return len(text) == 64 and all(char in _SHA256_CHARS for char in text)


def _nested(manifest: Mapping[str, Any], *keys: str) -> Any:
    current: Any = manifest
    for key in keys:
        if not isinstance(current, Mapping):
            return None
        current = current.get(key)
    return current


def stored_pin_source(manifest: Mapping[str, Any]) -> str | None:
    value = _nested(manifest, "controls", "ten_arm_reference", "pin_source")
    return str(value) if value is not None else None


def stored_decision(manifest: Mapping[str, Any]) -> str | None:
    value = _nested(manifest, "readiness", "decision")
    return str(value) if value is not None else None


def stored_missing_prerequisites(manifest: Mapping[str, Any]) -> list[str]:
    value = _nested(manifest, "readiness", "missing_prerequisites")
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        return [str(item) for item in value]
    return []


def _check_manifest_hash(manifest: Mapping[str, Any]) -> str:
    payload = {str(k): v for k, v in manifest.items()}
    stored = payload.pop("manifest_sha256", None)
    if stored is None or records_digest(payload) != stored:
        raise ValueError("preregistration manifest differs from its canonical digest")
    return str(stored)


def _require_aware(value: datetime, label: str) -> datetime:
    if value.utcoffset() is None:
        raise ValueError(f"{label} must be timezone-aware")
    return value.astimezone(UTC)


def _parse_dt(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value.astimezone(UTC) if value.utcoffset() is not None else None
    if value is None:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.astimezone(UTC) if parsed.utcoffset() is not None else None


def _parse_day(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.astimezone(UTC).date() if value.utcoffset() is not None else None
    if isinstance(value, date):
        return value
    if value is None:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _iso(value: datetime) -> str:
    return _require_aware(value, "timestamp").isoformat()


def _week_monday(day: date) -> date:
    return day - timedelta(days=day.weekday())


def _validate_temp_output(output: Path, label: str) -> Path:
    resolved = output.resolve()
    if resolved.exists():
        raise FileExistsError(f"refusing to overwrite {label}: {resolved}")
    temp_roots = {
        Path(tempfile.gettempdir()).resolve(),
        Path("/tmp").resolve(),
        Path("/private/tmp").resolve(),
    }
    if not any(resolved.is_relative_to(root) for root in temp_roots):
        raise ValueError(f"{label} output must be under a temp directory (/tmp)")
    for parent in Path(__file__).resolve().parents:
        if (parent / "pyproject.toml").is_file():
            if resolved.is_relative_to(parent):
                raise ValueError(f"{label} output must be outside the repository (use /tmp)")
            break
    return resolved


def _write_json_refuse_overwrite(payload: Mapping[str, Any], resolved: Path) -> Path:
    try:
        with resolved.open("x", encoding="utf-8") as handle:
            handle.write(json.dumps(dict(payload), indent=2, sort_keys=True) + "\n")
    except FileExistsError:
        raise FileExistsError(f"refusing to overwrite: {resolved}") from None
    return resolved


# --- enrollment guard ------------------------------------------------------------------


def assert_enrollment_allowed(
    manifest: Mapping[str, Any], *, synthetic_test_seam: bool = False
) -> dict[str, Any]:
    """Return the verified manifest or raise ``EnrollmentBarredError`` (no writes).

    Production path (default): re-verify through #572, require a non-synthetic
    pin source and a stored decision of exactly ``enroll_go`` with ``enroll``
    true. The synthetic seam is test-only: it requires a synthetic-fixture
    manifest, checks its canonical hash and stored decision, and never calls the
    production verifier (which caps synthetic fixtures at no-go).
    """
    pin_source = stored_pin_source(manifest)
    if synthetic_test_seam:
        if pin_source != SYNTHETIC_PIN_SOURCE:
            raise ValueError(
                "synthetic test seam requires a synthetic_fixture manifest "
                f"(pin_source={pin_source!r}); refusing to run it on a real manifest"
            )
        manifest_sha = _check_manifest_hash(manifest)
        decision = stored_decision(manifest)
        if decision != "enroll_go":
            raise EnrollmentBarredError(
                {
                    "barred_code": "synthetic_manifest_not_enroll_go",
                    "decision": decision,
                    "missing_prerequisites": stored_missing_prerequisites(manifest),
                    "pin_source": pin_source,
                    "manifest_sha256": manifest_sha,
                    "synthetic_test_seam": True,
                }
            )
        return {str(k): v for k, v in manifest.items()}
    try:
        verified = verify_manifest(manifest)
    except ValueError as exc:
        if pin_source == SYNTHETIC_PIN_SOURCE:
            raise EnrollmentBarredError(
                {
                    "barred_code": "synthetic_fixture_capped_at_no_go",
                    "decision": stored_decision(manifest),
                    "missing_prerequisites": stored_missing_prerequisites(manifest),
                    "pin_source": pin_source,
                    "manifest_sha256": str(manifest.get("manifest_sha256") or ""),
                    "synthetic_test_seam": False,
                    "verify_error": str(exc),
                }
            ) from exc
        raise
    verified_pin = stored_pin_source(verified)
    if verified_pin == SYNTHETIC_PIN_SOURCE:
        raise EnrollmentBarredError(
            {
                "barred_code": "synthetic_fixture_capped_at_no_go",
                "decision": stored_decision(verified),
                "missing_prerequisites": stored_missing_prerequisites(verified),
                "pin_source": verified_pin,
                "manifest_sha256": str(verified.get("manifest_sha256") or ""),
                "synthetic_test_seam": False,
            }
        )
    readiness = verified.get("readiness")
    if not isinstance(readiness, Mapping):
        raise ValueError("verified manifest is missing its readiness block")
    decision = str(readiness.get("decision", ""))
    if decision != "enroll_go" or readiness.get("enroll") is not True:
        raise EnrollmentBarredError(
            {
                "barred_code": "readiness_no_go"
                if decision == "readiness_no_go"
                else "not_enroll_go",
                "decision": decision,
                "missing_prerequisites": stored_missing_prerequisites(verified),
                "pin_source": verified_pin,
                "manifest_sha256": str(verified.get("manifest_sha256") or ""),
                "synthetic_test_seam": False,
            }
        )
    return verified


def expected_primary_arms(manifest: Mapping[str, Any]) -> list[str]:
    """Candidate arm (when the manifest names one) plus both registered controls."""
    identity = _nested(manifest, "candidate", "identity")
    arms: list[str] = []
    if identity not in (None, "", SELECTED_NONE):
        arms.append(str(identity))
    arms.extend(CONTROL_ARMS)
    return arms


def collect_cohort(
    manifest: Mapping[str, Any],
    *,
    store_dir: Path | None = None,
    window_start: date | None = None,
    window_end: date | None = None,
    synthetic_test_seam: bool = False,
) -> dict[str, Any]:
    """Enrollment entry point. The guard runs before any directory/file creation.

    With ``store_dir`` given, creates an append-only receipt store (empty
    ``receipts.jsonl``) plus the enrollment record under a temp directory that
    must not already exist. Without it, returns the pure enrollment record and
    writes nothing. Explicit window dates are required whenever a store is
    created; the start must be a Monday (the #572 earliest-start rule) and the
    window must be nonempty. This module enrolls no real dates on the current
    NO-GO manifest: the guard raises first.
    """
    verified = assert_enrollment_allowed(manifest, synthetic_test_seam=synthetic_test_seam)
    if (window_start is None) != (window_end is None):
        raise ValueError("window_start and window_end must be supplied together")
    if window_start is not None and window_end is not None:
        if window_end <= window_start:
            raise ValueError("enrollment window end must be after its start")
        if window_start.weekday() != 0:
            raise ValueError("enrollment window must start on a Monday (#572 earliest-start rule)")
    if store_dir is not None and window_start is None:
        raise ValueError("creating a receipt store requires explicit window_start/window_end dates")
    record: dict[str, Any] = {
        "version": VERSION,
        "issue": ISSUE,
        "kind": "cohort_enrollment",
        "synthetic_test_seam": bool(synthetic_test_seam),
        "synthetic_label": "synthetic_test_fixture_not_production" if synthetic_test_seam else None,
        "manifest_sha256": str(verified.get("manifest_sha256") or ""),
        "pin_source": stored_pin_source(verified),
        "decision": stored_decision(verified),
        "candidate_arm": expected_primary_arms(verified)[0]
        if _nested(verified, "candidate", "identity") not in (None, "", SELECTED_NONE)
        else None,
        "control_arms": list(CONTROL_ARMS),
        "primary_metric": PRIMARY_METRIC,
        "origin_minutes_before_tip": ORIGIN_MINUTES_BEFORE_TIP,
        "freeze_deadline_minutes_before_tip": FREEZE_DEADLINE_MINUTES_BEFORE_TIP,
        "window_start_date": window_start.isoformat() if window_start else None,
        "window_end_date": window_end.isoformat() if window_end else None,
        "store_created": store_dir is not None,
    }
    record["record_sha256"] = records_digest(record)
    if store_dir is None:
        return record
    resolved = _validate_temp_output(Path(store_dir), "cohort store")
    resolved.mkdir(parents=True)
    try:
        _write_json_refuse_overwrite(record, resolved / ENROLLMENT_FILENAME)
        (resolved / RECEIPTS_FILENAME).open("x", encoding="utf-8").close()
    except BaseException:
        # Never leave a half-created store behind a failed enrollment write.
        for child in (resolved / RECEIPTS_FILENAME, resolved / ENROLLMENT_FILENAME):
            child.unlink(missing_ok=True)
        resolved.rmdir()
        raise
    record["store_dir"] = str(resolved)
    return record


# --- sealed receipts ---------------------------------------------------------------------


def receipt_core(receipt: Mapping[str, Any]) -> dict[str, Any]:
    """The hash-committed core fields of a sealed receipt."""
    return {field: receipt.get(field) for field in _RECEIPT_CORE_FIELDS}


def _receipt_digest(receipt: Mapping[str, Any]) -> str:
    return records_digest(
        {"core": receipt_core(receipt), "prev_receipt_id": receipt.get("prev_receipt_id")}
    )


def make_sealed_receipt(
    *,
    game_id: str,
    arm: str,
    margin_pred: float,
    win_prob: float,
    day: date | str,
    scheduled_tip: datetime,
    actual_tip: datetime | None,
    generated_at: datetime,
    frozen_at: datetime,
    model_version: str,
    model_sha256: str,
    manifest_sha256: str,
    is_fallback: bool = False,
    correction_of: str | None = None,
    prev_receipt_id: str | None = None,
    pred_quantiles: Mapping[str, float] | None = None,
    pred_sd: float | None = None,
    playoff: bool = False,
) -> dict[str, Any]:
    """Build one hash-chained sealed forecast receipt (creation validates form only).

    Clock *order* is deliberately not enforced here: late or out-of-order
    receipts must be constructible so verification can reject and preserve them.
    """
    if not str(game_id):
        raise ValueError("game_id must be nonempty")
    if not str(arm):
        raise ValueError("arm must be nonempty")
    if not _is_sha256(model_sha256):
        raise ValueError(f"model_sha256 is not a SHA-256 digest: {model_sha256!r}")
    if not _is_sha256(manifest_sha256):
        raise ValueError(f"manifest_sha256 is not a SHA-256 digest: {manifest_sha256!r}")
    tip = _require_aware(scheduled_tip, "scheduled_tip")
    origin = tip - timedelta(minutes=ORIGIN_MINUTES_BEFORE_TIP)
    deadline = tip - timedelta(minutes=FREEZE_DEADLINE_MINUTES_BEFORE_TIP)
    parsed_day = _parse_day(day)
    if parsed_day is None:
        raise ValueError(f"day is not an ISO date: {day!r}")
    quantiles: dict[str, float] | None = None
    if pred_quantiles is not None:
        quantiles = {str(k): float(v) for k, v in sorted(pred_quantiles.items())}
    core: dict[str, Any] = {
        "game_id": str(game_id),
        "arm": str(arm),
        "margin_pred": float(margin_pred),
        "win_prob": float(win_prob),
        "day": parsed_day.isoformat(),
        "scheduled_tip": _iso(tip),
        "origin": _iso(origin),
        "generated_at": _iso(generated_at),
        "frozen_at": _iso(frozen_at),
        "deadline": _iso(deadline),
        "actual_tip": _iso(actual_tip) if actual_tip is not None else None,
        "model_version": str(model_version),
        "model_sha256": str(model_sha256),
        "manifest_sha256": str(manifest_sha256),
        "is_fallback": bool(is_fallback),
        "correction_of": correction_of,
        "playoff": bool(playoff),
        "pred_quantiles": quantiles,
        "pred_sd": float(pred_sd) if pred_sd is not None else None,
    }
    receipt = {**core, "prev_receipt_id": prev_receipt_id}
    receipt["receipt_id"] = _receipt_digest(receipt)
    return receipt


def manifest_pin_set(manifest: Mapping[str, Any]) -> set[str]:
    """Every SHA-256 pin a receipt's model hash may legitimately claim."""
    pins: set[str] = set()
    candidates: list[Any] = [
        _nested(manifest, "scorer", "code_sha256"),
        _nested(manifest, "controls", "ten_arm_reference", "comparator_manifest_sha256"),
        _nested(manifest, "controls", "ten_arm_reference", "pins_sha256"),
        _nested(manifest, "controls", "ten_arm_reference", "weights_sha256"),
        _nested(manifest, "controls", "ten_arm_reference", "freeze_sha256"),
        _nested(manifest, "controls", "ten_arm_reference", "report_sha256"),
        manifest.get("manifest_sha256"),
    ]
    minutes = _nested(manifest, "controls", "matched_minutes_variant", "minutes_control_identity")
    if isinstance(minutes, Mapping):
        candidates.append(minutes.get("source_sha256_digest"))
        sources = minutes.get("source_sha256")
        if isinstance(sources, Mapping):
            candidates.extend(sources.values())
    for value in candidates:
        if _is_sha256(value):
            pins.add(str(value))
    return pins


def witness_payload_for_receipt(receipt: Mapping[str, Any]) -> dict[str, Any]:
    """Commitment payload sealed through the #540 witness (freeze instant excluded).

    The witness ``seen`` instant becomes the receipt's ``frozen_at``; the payload
    commits to everything else (including the receipt identity fields except the
    freeze instant itself), so ``verify_witness_envelope`` can bind the
    independent clock to the exact forecast content.
    """
    core = receipt_core(receipt)
    core.pop("frozen_at", None)
    # The receipt_id commits to frozen_at, so it cannot be in the payload; the
    # payload identity is the remaining core fields plus the chain predecessor.
    return {**core, "prev_receipt_id": receipt.get("prev_receipt_id")}


def verify_witness_envelope(
    raw: bytes,
    public: bytes,
    slot: str,
    *,
    expected_payload: Mapping[str, Any] | None = None,
    expected_seen: datetime | None = None,
) -> dict[str, Any]:
    """Verify one #540 witness envelope via ``open_receipt`` (independent clock)."""
    from bil.evaluation.m12_witness import open_receipt

    seen, body = open_receipt(public, slot, raw)
    if expected_payload is not None and dict(body) != dict(expected_payload):
        raise ValueError("witness payload differs from the receipt it commits to")
    if expected_seen is not None and seen != _require_aware(expected_seen, "expected_seen"):
        raise ValueError("witness seen instant differs from the receipt freeze instant")
    return {"slot": slot, "seen_at": _iso(seen), "payload_sha256": records_digest(dict(body))}


def verify_sealed_receipts(
    receipts: Sequence[Mapping[str, Any]],
    *,
    manifest: Mapping[str, Any],
    expected_arms: Sequence[str] | None = None,
    actual_tips_by_game: Mapping[str, Any] | None = None,
    witness_by_slot: Mapping[str, tuple[bytes, bytes]] | None = None,
) -> dict[str, Any]:
    """Verify hash chain, clocks, version pins and actual tips for every receipt.

    ``actual_tips_by_game`` (verified #538 clocks) overrides any tip claimed on
    the receipt itself. ``witness_by_slot`` maps ``"game_id|arm"`` to
    ``(public_key, raw_envelope)``; when supplied, each receipt in the mapping
    must carry a valid envelope whose seen instant equals its freeze instant and
    whose payload matches the receipt commitment. Rejected receipts are
    preserved in the report with their machine-readable reasons; the first
    valid freeze per (game, arm) stands and later duplicates/corrections are
    rejected for scoring (never silently dropped or substituted).
    """
    manifest_sha = str(manifest.get("manifest_sha256") or "")
    pins = manifest_pin_set(manifest)
    arms_expected = (
        [str(a) for a in expected_arms]
        if expected_arms is not None
        else (expected_primary_arms(manifest))
    )
    verdicts: list[dict[str, Any]] = []
    seen_slots: set[tuple[str, str]] = set()
    per_game: dict[str, dict[str, Any]] = {}
    prev_expected: Any = None
    for index, raw_receipt in enumerate(receipts):
        receipt = {str(k): v for k, v in raw_receipt.items()}
        game_id = str(receipt.get("game_id") or "")
        arm = str(receipt.get("arm") or "")
        reasons: list[str] = []
        forbidden = sorted(
            key
            for key in receipt
            if key not in _RECEIPT_ALLOWED_KEYS
            and any(needle in key.lower() for needle in FORBIDDEN_FEATURE_SUBSTRINGS)
        )
        if forbidden:
            reasons.append("forbidden_receipt_field")
        try:
            digest_ok = _receipt_digest(receipt) == str(receipt.get("receipt_id") or "")
        except (TypeError, ValueError):
            digest_ok = False
        if not digest_ok:
            reasons.append("tampered_receipt_hash")
        if receipt.get("prev_receipt_id") != prev_expected:
            reasons.append("hash_chain_break")
        slot = (game_id, arm)
        is_duplicate = slot in seen_slots
        if is_duplicate:
            reasons.append("duplicate_after_first_freeze")
        else:
            seen_slots.add(slot)
        if receipt.get("correction_of") is not None:
            reasons.append("correction_after_first_freeze")
        origin = _parse_dt(receipt.get("origin"))
        generated = _parse_dt(receipt.get("generated_at"))
        frozen = _parse_dt(receipt.get("frozen_at"))
        deadline = _parse_dt(receipt.get("deadline"))
        scheduled = _parse_dt(receipt.get("scheduled_tip"))
        if None in (origin, generated, frozen, deadline, scheduled):
            reasons.append("unparseable_clock")
        else:
            assert origin is not None and generated is not None and frozen is not None
            assert deadline is not None and scheduled is not None
            if origin != scheduled - timedelta(minutes=ORIGIN_MINUTES_BEFORE_TIP):
                reasons.append("wrong_origin")
            if deadline != scheduled - timedelta(minutes=FREEZE_DEADLINE_MINUTES_BEFORE_TIP):
                reasons.append("wrong_deadline")
            if generated < origin:
                reasons.append("generated_before_origin")
            if generated > frozen:
                reasons.append("generated_after_freeze")
            if frozen > deadline:
                reasons.append("frozen_after_deadline")
        if actual_tips_by_game is not None and game_id in actual_tips_by_game:
            actual_tip = _parse_dt(actual_tips_by_game.get(game_id))
        else:
            actual_tip = _parse_dt(receipt.get("actual_tip"))
        if actual_tip is None:
            reasons.append("unknown_actual_tip")
        elif frozen is not None and frozen >= actual_tip:
            reasons.append("late_not_before_actual_tip")
        if str(receipt.get("model_sha256") or "") not in pins:
            reasons.append("model_pin_mismatch")
        if not str(receipt.get("model_version") or ""):
            reasons.append("missing_model_version")
        if str(receipt.get("manifest_sha256") or "") != manifest_sha:
            reasons.append("manifest_pin_mismatch")
        try:
            margin_value = float(receipt.get("margin_pred"))  # type: ignore[arg-type]
            prob_value = float(receipt.get("win_prob"))  # type: ignore[arg-type]
            values_ok = math.isfinite(margin_value) and 0.0 <= prob_value <= 1.0
        except (TypeError, ValueError):
            values_ok = False
        if not values_ok:
            reasons.append("value_out_of_range")
        if _parse_day(receipt.get("day")) is None:
            reasons.append("missing_day")
        if witness_by_slot is not None:
            slot_key = f"{game_id}|{arm}"
            if slot_key not in witness_by_slot:
                reasons.append("witness_missing")
            else:
                public, raw = witness_by_slot[slot_key]
                try:
                    verify_witness_envelope(
                        raw,
                        public,
                        game_id,
                        expected_payload=witness_payload_for_receipt(receipt),
                        expected_seen=frozen,
                    )
                except (ValueError, OSError):
                    reasons.append("witness_unverifiable")
        admitted = not reasons
        verdicts.append(
            {
                "index": index,
                "game_id": game_id,
                "arm": arm,
                "receipt_id": receipt.get("receipt_id"),
                "admitted": admitted,
                "reasons": reasons,
                "is_fallback": bool(receipt.get("is_fallback", False)),
                "correction_of": receipt.get("correction_of"),
                "duplicate": is_duplicate,
            }
        )
        bucket = per_game.setdefault(
            game_id,
            {
                "game_id": game_id,
                "arms_admitted": [],
                "arms_seen": [],
                "fallback_arms": [],
                "late": False,
                "corrections": 0,
                "duplicates": 0,
            },
        )
        if arm and arm not in bucket["arms_seen"]:
            bucket["arms_seen"].append(arm)
        if admitted and arm not in bucket["arms_admitted"]:
            bucket["arms_admitted"].append(arm)
        if receipt.get("is_fallback"):
            if arm not in bucket["fallback_arms"]:
                bucket["fallback_arms"].append(arm)
        if any(reason in _LATE_REASONS for reason in reasons):
            bucket["late"] = True
        if receipt.get("correction_of") is not None:
            bucket["corrections"] += 1
        if is_duplicate:
            bucket["duplicates"] += 1
        prev_expected = receipt.get("receipt_id")
    for bucket in per_game.values():
        bucket["missing_arms"] = sorted(set(arms_expected) - set(bucket["arms_admitted"]))
        bucket["arms_admitted"] = sorted(bucket["arms_admitted"])
        bucket["arms_seen"] = sorted(bucket["arms_seen"])
        bucket["fallback_arms"] = sorted(bucket["fallback_arms"])
    reason_counts = Counter(reason for verdict in verdicts for reason in verdict["reasons"])
    fallback_count = sum(1 for verdict in verdicts if verdict["is_fallback"])
    correction_count = sum(1 for r in receipts if r.get("correction_of") is not None)
    duplicate_count = sum(1 for verdict in verdicts if verdict["duplicate"])
    late_games = sorted(gid for gid, bucket in per_game.items() if bucket["late"])
    missing_arm_games = sorted(
        gid for gid, bucket in per_game.items() if set(bucket["missing_arms"])
    )
    failed = [verdict for verdict in verdicts if not verdict["admitted"]]
    return {
        "n_receipts": len(verdicts),
        "admitted": sum(1 for verdict in verdicts if verdict["admitted"]),
        "rejected": len(failed),
        "counts_by_reason": dict(sorted(reason_counts.items())),
        "fallback_count": fallback_count,
        "missing_arm_game_count": len(missing_arm_games),
        "missing_arm_games": missing_arm_games,
        "correction_count": correction_count,
        "duplicate_count": duplicate_count,
        "late_count": len(late_games),
        "late_games": late_games,
        "expected_arms": arms_expected,
        "per_game": {gid: per_game[gid] for gid in sorted(per_game)},
        "verdicts": verdicts,
        "failed_forecasts_preserved": failed,
        "protocol_deviations": [
            {
                "game_id": verdict["game_id"],
                "arm": verdict["arm"],
                "deviation": "receipt_rejected",
                "reasons": verdict["reasons"],
            }
            for verdict in failed
        ],
    }


# --- append-only receipt store ---------------------------------------------------------


def append_receipt(store_dir: Path, receipt: Mapping[str, Any]) -> dict[str, Any]:
    """Append one sealed receipt line; the store file is append-only by construction."""
    target = Path(store_dir) / RECEIPTS_FILENAME
    if not target.is_file():
        raise ValueError(f"receipt store does not exist (create it via collect_cohort): {target}")
    if not _is_sha256(receipt.get("receipt_id")):
        raise ValueError("refusing to append a receipt without a valid receipt_id")
    line = json.dumps(dict(receipt), sort_keys=True, separators=(",", ":"))
    with target.open("a", encoding="utf-8") as handle:
        handle.write(line + "\n")
    return dict(receipt)


def load_receipts(store_dir: Path) -> list[dict[str, Any]]:
    target = Path(store_dir) / RECEIPTS_FILENAME
    rows: list[dict[str, Any]] = []
    for line in target.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(dict(json.loads(line)))
    return rows


def verify_receipt_store(
    store_dir: Path,
    *,
    manifest: Mapping[str, Any],
    actual_tips_by_game: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Load an append-only store and verify its hash chain end to end."""
    return verify_sealed_receipts(
        load_receipts(store_dir),
        manifest=manifest,
        actual_tips_by_game=actual_tips_by_game,
    )


# --- verified outcomes (#538 adapter) ----------------------------------------------------


def outcomes_from_postgame_labels(payload: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """Adapt a #538 ``build_postgame_labels`` payload to scorer outcomes.

    Margins come only from matched games with reconciled finals; quarantined
    or final-less games stay present with ``margin=None`` and ineligible so the
    scorer counts them (coverage/clock failures) instead of dropping them.
    """
    clocks: dict[str, Mapping[str, Any]] = {}
    for clock in payload.get("clocks", []) or []:
        if isinstance(clock, Mapping) and clock.get("game_id"):
            clocks[str(clock["game_id"])] = clock
    outcomes: dict[str, dict[str, Any]] = {}
    for game in payload.get("games", []) or []:
        if not isinstance(game, Mapping) or not game.get("game_id"):
            continue
        game_id = str(game["game_id"])
        clock = clocks.get(game_id, {})
        home_final = game.get("home_final")
        away_final = game.get("away_final")
        margin: float | None = None
        if (
            game.get("disposition") == "matched"
            and home_final is not None
            and away_final is not None
        ):
            margin = float(home_final) - float(away_final)
        actual_tip = clock.get("actual_tip_at") or game.get("actual_tip_at")
        finalized = clock.get("finalized_at") or game.get("finalized_at")
        eligible = game.get("strict_grading_eligible")
        if eligible is None:
            eligible = bool(
                game.get("disposition") == "matched"
                and actual_tip is not None
                and finalized is not None
            )
        reasons: list[str] = [str(r) for r in game.get("strict_grading_reasons", []) or []]
        if margin is None and "margin_unavailable" not in reasons:
            reasons.append("margin_unavailable")
        outcomes[game_id] = {
            "margin": margin,
            "day": clock.get("game_date") or game.get("game_date") or game.get("day"),
            "actual_tip_at": actual_tip,
            "finalized_at": finalized,
            "strict_grading_eligible": bool(eligible),
            "strict_grading_reasons": reasons,
            "playoff": bool(game.get("playoff", False)),
        }
    return outcomes


def load_verified_outcomes(
    store: Path,
    capture_manifest: Path,
    crosswalk: Path,
    *,
    prior_crosswalk: Path | None = None,
) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    """Run the verified #538 build and adapt its labels (real-data path, lazy import)."""
    from bil.data.postgame_verification import build_postgame_labels

    payload, summary = build_postgame_labels(
        store, capture_manifest, crosswalk, prior_crosswalk=prior_crosswalk
    )
    return outcomes_from_postgame_labels(payload), summary


# --- independent scorer --------------------------------------------------------------------


def _logloss(probabilities: Any, home_win: Any) -> float:
    import numpy as np

    p = np.clip(np.asarray(probabilities, dtype=np.float64), 1e-15, 1.0 - 1e-15)
    y = np.asarray(home_win, dtype=np.float64)
    return float(np.mean(-(y * np.log(p) + (1.0 - y) * np.log(1.0 - p))))


def _cluster_bootstrap(
    margin: Any,
    home_win: Any,
    pred_a: Any,
    prob_a: Any,
    pred_b: Any,
    prob_b: Any,
    clusters: Sequence[int],
    *,
    draws: int,
    seed: int,
) -> dict[str, Any]:
    """Paired delta-RMSE bootstrap resampling whole clusters (registered algorithm)."""
    import numpy as np

    y = np.asarray(margin, dtype=np.float64)
    n = int(len(y))
    cluster_list = [int(c) for c in clusters]
    unique = sorted(set(cluster_list))
    nw = len(unique)
    pa = np.asarray(pred_a, dtype=np.float64)
    pb = np.asarray(pred_b, dtype=np.float64)

    def _per_row(prob: Any) -> Any:
        p = np.clip(np.asarray(prob, dtype=np.float64), 1e-15, 1.0 - 1e-15)
        yy = np.asarray(home_win, dtype=np.float64)
        return -(yy * np.log(p) + (1.0 - yy) * np.log(1.0 - p))

    def _rmse(pred: Any) -> float:
        return float(np.sqrt(np.mean((y - pred) ** 2))) if n else float("nan")

    def _ll(prob: Any) -> float:
        return float(np.mean(_per_row(prob))) if n else float("nan")

    base: dict[str, Any] = {
        "delta_rmse": float(_rmse(pa) - _rmse(pb)) if n else None,
        "delta_rmse_ci95": None,
        "delta_log_loss": float(_ll(prob_a) - _ll(prob_b)) if n else None,
        "delta_log_loss_ci95": None,
        "n": n,
        "n_nonempty_weeks": nw,
        "draws": int(draws),
        "seed": int(seed),
    }
    if n < 2 or nw < 2 or int(draws) <= 0:
        return base
    index = {c: i for i, c in enumerate(unique)}
    cols = np.array([index[c] for c in cluster_list], dtype=int)
    sums = np.column_stack(
        [
            np.bincount(cols, weights=np.ones(n), minlength=nw),
            np.bincount(cols, weights=(y - pa) ** 2, minlength=nw),
            np.bincount(cols, weights=(y - pb) ** 2, minlength=nw),
            np.bincount(cols, weights=_per_row(prob_a), minlength=nw),
            np.bincount(cols, weights=_per_row(prob_b), minlength=nw),
        ]
    )
    rng = np.random.default_rng(int(seed))
    counts = rng.multinomial(nw, np.full(nw, 1.0 / nw), size=int(draws)).astype(np.float64)
    totals = counts @ sums
    with np.errstate(invalid="ignore", divide="ignore"):
        boot_rmse = np.sqrt(totals[:, 1] / totals[:, 0]) - np.sqrt(totals[:, 2] / totals[:, 0])
        boot_ll = totals[:, 3] / totals[:, 0] - totals[:, 4] / totals[:, 0]
    base["delta_rmse_ci95"] = [float(v) for v in np.percentile(boot_rmse, [2.5, 97.5])]
    base["delta_log_loss_ci95"] = [float(v) for v in np.percentile(boot_ll, [2.5, 97.5])]
    return base


def _calibration_bins(home_win: Any, prob: Any) -> list[dict[str, Any]]:
    import numpy as np

    edges = np.linspace(0.0, 1.0, CALIBRATION_N_BINS + 1)
    hw = np.asarray(home_win, dtype=bool)
    pp = np.asarray(prob, dtype=np.float64)
    out: list[dict[str, Any]] = []
    for i in range(CALIBRATION_N_BINS):
        lo, hi = float(edges[i]), float(edges[i + 1])
        mask = (pp >= lo) & (pp < hi if i < CALIBRATION_N_BINS - 1 else pp <= hi)
        n = int(np.count_nonzero(mask))
        out.append(
            {
                "bin": i,
                "lo": lo,
                "hi": hi,
                "n": n,
                "mean_prob": float(np.mean(pp[mask])) if n else None,
                "observed_home_win_rate": float(np.mean(hw[mask])) if n else None,
            }
        )
    return out


def _margin_coverage(rows: Sequence[Mapping[str, Any]], margins: Any) -> dict[str, Any]:
    """Empirical predictive-interval coverage when receipts carry quantiles/SDs."""
    from statistics import NormalDist

    import numpy as np

    y = np.asarray(margins, dtype=np.float64)
    levels_out: dict[str, Any] = {}
    quantile_rows = [r for r in rows if isinstance(r.get("pred_quantiles"), Mapping)]
    sd_rows = [r for r in rows if r.get("pred_sd") is not None]
    if len(quantile_rows) == len(rows) and rows:
        for level in MARGIN_COVERAGE_LEVELS:
            lo_q = (1.0 - level) / 2.0
            hi_q = 1.0 - lo_q
            lo_key = f"{lo_q:.2f}"
            hi_key = f"{hi_q:.2f}"
            if all(lo_key in (r.get("pred_quantiles") or {}) for r in rows) and all(
                hi_key in (r.get("pred_quantiles") or {}) for r in rows
            ):
                lo = np.array(
                    [float((r.get("pred_quantiles") or {})[lo_key]) for r in rows], dtype=np.float64
                )
                hi = np.array(
                    [float((r.get("pred_quantiles") or {})[hi_key]) for r in rows], dtype=np.float64
                )
                levels_out[f"{level:.2f}"] = float(np.mean((y >= lo) & (y <= hi)))
    if not levels_out and len(sd_rows) == len(rows) and rows:
        nd = NormalDist()
        preds = np.array([float(r["margin_pred"]) for r in rows], dtype=np.float64)
        sds = np.array([float(r["pred_sd"]) for r in rows], dtype=np.float64)
        for level in MARGIN_COVERAGE_LEVELS:
            z = nd.inv_cdf((1.0 + level) / 2.0)
            levels_out[f"{level:.2f}"] = float(np.mean(np.abs(y - preds) <= z * sds))
    if not levels_out:
        return {
            "status": "not_reportable_no_predictive_quantiles_or_sds_on_receipts",
            "nominal_levels": list(MARGIN_COVERAGE_LEVELS),
            "predictive_quantiles_required": list(PREDICTIVE_QUANTILES),
        }
    return {
        "status": "computed",
        "empirical_coverage_by_nominal_level": levels_out,
        "nominal_levels": list(MARGIN_COVERAGE_LEVELS),
        "predictive_quantiles_required": list(PREDICTIVE_QUANTILES),
    }


def market_diagnostics(
    quotes: Sequence[Mapping[str, Any]] | None,
    outcomes: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    """#489 closing-spread diagnostic gate: verified quotes+clocks or skipped.

    A quote is comparable only with a ``details``-basis spread captured strictly
    before the game's verified actual tip. Quotes present without verified
    clocks are counted and skipped with the reason recorded; diagnostics never
    enter the primary selection.
    """
    base: dict[str, Any] = {"in_primary_selection": False, "n_quotes_supplied": 0}
    if not quotes:
        return {**base, "status": "skipped_no_quotes"}
    comparable: list[tuple[float, float]] = []
    rejected: Counter[str] = Counter()
    for quote in quotes:
        game_id = str(quote.get("game_id") or "")
        outcome = outcomes.get(game_id)
        actual_tip = (
            _parse_dt(outcome.get("actual_tip_at") or outcome.get("actual_tip"))
            if outcome
            else None
        )
        captured = _parse_dt(quote.get("captured_at"))
        spread = quote.get("spread")
        if outcome is None or outcome.get("margin") is None:
            rejected["no_verified_outcome"] += 1
        elif actual_tip is None:
            rejected["quotes_without_verified_clock"] += 1
        elif captured is None or captured >= actual_tip:
            rejected["quote_not_strictly_before_actual_tip"] += 1
        elif str(quote.get("basis") or "") != "details":
            rejected["quote_basis_not_details"] += 1
        elif spread is None or not math.isfinite(float(spread)):
            rejected["quote_spread_nonfinite"] += 1
        else:
            comparable.append((float(spread), float(outcome["margin"])))
    base["n_quotes_supplied"] = len(quotes)
    base["rejection_counts"] = dict(sorted(rejected.items()))
    if comparable:
        import numpy as np

        spreads = np.array([c[0] for c in comparable], dtype=np.float64)
        margins = np.array([c[1] for c in comparable], dtype=np.float64)
        base.update(
            {
                "status": "computed_on_verified_quotes_and_clocks_only",
                "n_comparable": len(comparable),
                "closing_spread_rmse_vs_actual_margin": float(
                    np.sqrt(np.mean((margins - spreads) ** 2))
                ),
                "closing_spread_mae_vs_actual_margin": float(np.mean(np.abs(margins - spreads))),
            }
        )
    else:
        base.update(
            {
                "status": "skipped_quotes_present_without_verified_clocks_or_basis",
                "n_comparable": 0,
            }
        )
    return base


def assert_scoring_window_open(manifest: Mapping[str, Any], now: datetime) -> dict[str, Any]:
    """Refuse scoring until the Monday-week block containing window_end has ended."""
    enrollment = _nested(manifest, "scope_and_schedule", "enrollment")
    end_raw = enrollment.get("window_end_date") if isinstance(enrollment, Mapping) else None
    end_day = _parse_day(end_raw)
    if end_day is None:
        raise ValueError("no enrolled window end date in the manifest; scoring window is undefined")
    close_day = _week_monday(end_day) + timedelta(days=6)
    now_day = _require_aware(now, "now").date()
    if now_day <= close_day:
        raise WindowNotClosedError(
            {
                "window_end_date": end_day.isoformat(),
                "window_close_date": close_day.isoformat(),
                "now": _iso(now),
            }
        )
    return {
        "status": "window_closed",
        "window_end_date": end_day.isoformat(),
        "window_close_date": close_day.isoformat(),
        "now": _iso(now),
    }


def score_cohort(
    manifest: Mapping[str, Any],
    receipts: Sequence[Mapping[str, Any]],
    outcomes: Mapping[str, Mapping[str, Any]],
    *,
    expected_games: int | None = None,
    now: datetime | None = None,
    rehearsal: bool = False,
    synthetic_test_seam: bool = False,
    draws: int = BOOTSTRAP_DRAWS,
    seed: int = BOOTSTRAP_SEED,
    market_quotes: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Independently grade a sealed cohort after its stopping condition.

    Reads only the manifest, sealed receipts and verified outcomes. Decision
    order mirrors #572: paired coverage first, then failed verified clocks,
    then sample precision, then the per-contrast primary gates. Inconclusive
    outcomes still report every paired estimate; failed forecasts are
    preserved and counted, never dropped.
    """
    import numpy as np

    if rehearsal and not synthetic_test_seam:
        raise ValueError(
            "rehearsal scoring requires the synthetic test seam on a synthetic-fixture manifest"
        )
    verified = assert_enrollment_allowed(manifest, synthetic_test_seam=synthetic_test_seam)
    now_utc = _require_aware(now, "now") if now is not None else datetime.now(UTC)
    if rehearsal:
        window_status: dict[str, Any] = {
            "status": "skipped_rehearsal_synthetic_labelled",
            "window_end_date": _nested(
                verified, "scope_and_schedule", "enrollment", "window_end_date"
            ),
        }
    else:
        window_status = assert_scoring_window_open(verified, now_utc)

    primary_outcomes: dict[str, Mapping[str, Any]] = {}
    playoff_outcomes: dict[str, Mapping[str, Any]] = {}
    for game_id, outcome in outcomes.items():
        if bool(outcome.get("playoff", False)):
            playoff_outcomes[str(game_id)] = outcome
        else:
            primary_outcomes[str(game_id)] = outcome
    playoff_receipts = [r for r in receipts if str(r.get("game_id") or "") in playoff_outcomes]
    primary_receipts = [r for r in receipts if str(r.get("game_id") or "") not in playoff_outcomes]
    actual_tips: dict[str, Any] = {
        gid: (o.get("actual_tip_at") or o.get("actual_tip"))
        for gid, o in {**primary_outcomes, **playoff_outcomes}.items()
    }
    receipt_report = verify_sealed_receipts(
        primary_receipts, manifest=verified, actual_tips_by_game=actual_tips
    )
    admitted_games: dict[tuple[str, str], Mapping[str, Any]] = {}
    for verdict in receipt_report["verdicts"]:
        if verdict["admitted"]:
            admitted_games[(str(verdict["game_id"]), str(verdict["arm"]))] = primary_receipts[
                int(verdict["index"])
            ]
    candidate_arm = _nested(verified, "candidate", "identity")
    candidate = str(candidate_arm) if candidate_arm not in (None, "", SELECTED_NONE) else None
    arms_expected = expected_primary_arms(verified)
    by_arm: dict[str, list[Mapping[str, Any]]] = {}
    missing_outcome_games: list[str] = []
    for (game_id, arm), row in sorted(admitted_games.items()):
        outcome_row = primary_outcomes.get(game_id)
        if outcome_row is None or outcome_row.get("margin") is None:
            if game_id not in missing_outcome_games:
                missing_outcome_games.append(game_id)
            continue
        by_arm.setdefault(arm, []).append(row)

    def _arrays(arm: str) -> tuple[Any, Any, Any, Any, list[int], list[str]]:
        rows = sorted(by_arm.get(arm, []), key=lambda r: str(r["game_id"]))
        margin = np.array(
            [float(primary_outcomes[str(r["game_id"])]["margin"]) for r in rows], dtype=np.float64
        )
        home_win = margin > 0
        pred = np.array([float(r["margin_pred"]) for r in rows], dtype=np.float64)
        prob = np.array([float(r["win_prob"]) for r in rows], dtype=np.float64)
        weeks: list[int] = []
        for r in rows:
            raw_day = r.get("day") or primary_outcomes[str(r["game_id"])].get("day")
            parsed = _parse_day(raw_day)
            if parsed is None:
                raise ValueError(f"sealed receipt for game {r.get('game_id')!r} has no usable day")
            weeks.append(_week_monday(parsed).toordinal())
        return margin, home_win, pred, prob, weeks, [str(r["game_id"]) for r in rows]

    arms_out: dict[str, Any] = {}
    arrays: dict[str, tuple[Any, Any, Any, Any, list[int], list[str]]] = {}
    all_arms = sorted(set(by_arm) | set(arms_expected))
    for arm in all_arms:
        if arm not in by_arm:
            continue
        margin, home_win, pred, prob, weeks, _gids = _arrays(arm)
        arrays[arm] = (margin, home_win, pred, prob, weeks, _gids)
        rows = sorted(by_arm[arm], key=lambda r: str(r["game_id"]))
        arms_out[arm] = {
            "n": int(len(pred)),
            "margin_rmse": float(np.sqrt(np.mean((margin - pred) ** 2))) if len(pred) else None,
            "margin_mae": float(np.mean(np.abs(margin - pred))) if len(pred) else None,
            "bias_pred_minus_actual": float(np.mean(pred - margin)) if len(pred) else None,
            "win_log_loss": _logloss(prob, home_win) if len(pred) else None,
            "win_brier": float(np.mean((prob - home_win.astype(np.float64)) ** 2))
            if len(pred)
            else None,
            "home_win_bias": float(np.mean(prob) - float(np.mean(home_win))) if len(pred) else None,
            "calibration_bins": _calibration_bins(home_win, prob),
            "margin_coverage": _margin_coverage(rows, margin),
            "n_nonempty_weeks": len(set(weeks)),
        }

    contrasts: dict[str, Any] = {}
    if candidate is not None and candidate in arrays:
        margin_c, hw_c, pred_c, prob_c, weeks_c, games_c = arrays[candidate]
        pos_c = {g: i for i, g in enumerate(games_c)}
        for control in CONTROL_ARMS:
            if control not in arrays:
                continue
            margin_b, hw_b, pred_b, prob_b, _weeks_b, games_b = arrays[control]
            pos_b = {g: i for i, g in enumerate(games_b)}
            common = [g for g in games_c if g in pos_b]
            if not common:
                continue
            idx_c = np.array([pos_c[g] for g in common], dtype=int)
            idx_b = np.array([pos_b[g] for g in common], dtype=int)
            paired_margin = margin_c[idx_c]
            paired_hw = hw_c[idx_c]
            paired_weeks = [weeks_c[pos_c[g]] for g in common]
            boot = _cluster_bootstrap(
                paired_margin,
                paired_hw,
                pred_c[idx_c],
                prob_c[idx_c],
                pred_b[idx_b],
                prob_b[idx_b],
                paired_weeks,
                draws=int(draws),
                seed=int(seed),
            )
            boot["cluster"] = "monday_week"
            game_boot = _cluster_bootstrap(
                paired_margin,
                paired_hw,
                pred_c[idx_c],
                prob_c[idx_c],
                pred_b[idx_b],
                prob_b[idx_b],
                list(range(len(common))),
                draws=int(draws),
                seed=int(seed),
            )
            paired_candidate_rmse = float(np.sqrt(np.mean((paired_margin - pred_c[idx_c]) ** 2)))
            paired_control_rmse = float(np.sqrt(np.mean((paired_margin - pred_b[idx_b]) ** 2)))
            rel = (
                (paired_control_rmse - paired_candidate_rmse) / paired_control_rmse
                if paired_control_rmse > 0
                else None
            )
            # Leave-one-game-out delta-RMSE range (vectorised from total sq-errors).
            se_c = (paired_margin - pred_c[idx_c]) ** 2
            se_b = (paired_margin - pred_b[idx_b]) ** 2
            n_paired_c = len(common)
            if n_paired_c > 1:
                loo = np.sqrt((se_c.sum() - se_c) / (n_paired_c - 1)) - np.sqrt(
                    (se_b.sum() - se_b) / (n_paired_c - 1)
                )
                loo_range: list[float] | None = [float(np.min(loo)), float(np.max(loo))]
            else:
                loo_range = None
            ll_degradation = _logloss(prob_c[idx_c], paired_hw) - _logloss(prob_b[idx_b], paired_hw)
            mean_margin_error = float(np.mean(pred_c[idx_c] - paired_margin))
            home_win_bias = float(np.mean(prob_c[idx_c]) - np.mean(paired_hw))
            ci = boot.get("delta_rmse_ci95")
            reasons: list[str] = []
            if boot.get("delta_rmse") is None or float(boot["delta_rmse"]) > -CONTRACT_FLOOR_POINTS:
                reasons.append("point_estimate_above_contract_floor")
            if rel is None or rel < MIN_REL_IMPROVEMENT:
                reasons.append("relative_improvement_below_1pct")
            if not (isinstance(ci, list) and float(ci[1]) < 0.0):
                reasons.append("week_interval_upper_not_below_zero")
            if int(boot.get("n_nonempty_weeks") or 0) < MIN_NONEMPTY_WEEKS:
                reasons.append("fewer_than_20_nonempty_weeks")
            if ll_degradation > MAX_WIN_LOGLOSS_DEGRADATION:
                reasons.append("win_log_loss_degradation_above_max")
            if abs(mean_margin_error) > MAX_ABS_MEAN_MARGIN_ERROR:
                reasons.append("abs_mean_margin_error_above_max")
            if abs(home_win_bias) > MAX_ABS_HOME_WIN_BIAS:
                reasons.append("abs_home_win_probability_bias_above_max")
            contrasts[f"{candidate}_minus_{control}"] = {
                **boot,
                "relative_improvement": rel,
                "paired_candidate_rmse": paired_candidate_rmse,
                "paired_control_rmse": paired_control_rmse,
                "required_reduction_points": max(
                    CONTRACT_FLOOR_POINTS, MIN_REL_IMPROVEMENT * paired_control_rmse
                ),
                "safeguards_on_paired_subset": {
                    "win_log_loss_degradation": ll_degradation,
                    "mean_margin_error": mean_margin_error,
                    "home_win_probability_bias": home_win_bias,
                },
                "whole_game_sensitivity": {
                    "cluster": "whole_game",
                    "delta_rmse": game_boot.get("delta_rmse"),
                    "delta_rmse_ci95": game_boot.get("delta_rmse_ci95"),
                    "draws": int(draws),
                    "seed": int(seed),
                },
                "leave_one_game_out_delta_rmse_range": loo_range,
                "passes_primary_gates": not reasons,
                "gate_reasons": reasons,
            }

    arm_game_sets = [{str(r["game_id"]) for r in by_arm.get(arm, [])} for arm in arms_expected]
    paired_games = set.intersection(*arm_game_sets) if arm_game_sets else set()
    n_paired = len(paired_games)
    denominator = int(expected_games) if expected_games is not None else len(primary_outcomes)
    coverage = (n_paired / denominator) if denominator else 0.0
    clock_failures: list[dict[str, Any]] = []
    for game_id in sorted(primary_outcomes):
        outcome = primary_outcomes[game_id]
        actual = _parse_dt(outcome.get("actual_tip_at") or outcome.get("actual_tip"))
        eligible = outcome.get("strict_grading_eligible")
        if actual is None or eligible is False:
            clock_failures.append(
                {
                    "game_id": game_id,
                    "actual_tip_at": outcome.get("actual_tip_at") or outcome.get("actual_tip"),
                    "strict_grading_eligible": eligible,
                    "reasons": [str(r) for r in outcome.get("strict_grading_reasons", []) or []],
                }
            )
    sample_block = verified.get("sample_size")
    required_floor = (
        int(sample_block["required_games_at_contract_floor"])
        if isinstance(sample_block, Mapping)
        and sample_block.get("required_games_at_contract_floor")
        else None
    )
    precision_adequate = bool(required_floor is not None and n_paired >= required_floor)
    candidate_contrasts = [
        c for c in contrasts.values() if c.get("passes_primary_gates") is not None
    ]
    if coverage < MIN_PAIRED_COVERAGE:
        outcome_label = "inconclusive_insufficient_paired_coverage"
    elif clock_failures:
        outcome_label = "inconclusive_failed_clocks"
    elif required_floor is not None and not precision_adequate:
        outcome_label = "inconclusive_inadequate_precision"
    elif candidate is None or not candidate_contrasts:
        outcome_label = "inconclusive_no_candidate_contrasts"
    elif all(bool(c["passes_primary_gates"]) for c in candidate_contrasts):
        outcome_label = "conclusive_primary_gates_pass"
    else:
        outcome_label = "primary_gates_fail"

    # Latency from admitted receipts: freeze slack vs the T-25 deadline.
    slacks: list[float] = []
    for row in admitted_games.values():
        frozen = _parse_dt(row.get("frozen_at"))
        deadline = _parse_dt(row.get("deadline"))
        if frozen is not None and deadline is not None:
            slacks.append((deadline - frozen).total_seconds())
    latency_report = {
        "n_admitted_receipts": len(admitted_games),
        "deadline_slack_seconds_min": min(slacks) if slacks else None,
        "deadline_slack_seconds_median": float(statistics.median(slacks)) if slacks else None,
        "deadline_slack_seconds_max": max(slacks) if slacks else None,
    }

    # Prespecified subgroup harm: safety-slice flags / explicit subgroup fields.
    subgroup_rows: list[dict[str, Any]] = []
    subgroup_games: dict[str, list[str]] = {}
    for game_id, outcome in primary_outcomes.items():
        labels: list[str] = []
        if any(bool(outcome.get(flag)) for flag in SAFETY_SLICE_FLAGS):
            labels.append("safety_slice")
        if outcome.get("subgroup") is not None:
            labels.append(str(outcome["subgroup"]))
        for label in labels:
            subgroup_games.setdefault(label, []).append(game_id)
    if candidate is not None and candidate in arrays and CONTROL_ARMS[0] in arrays:
        margin_c2, _hw_c2, pred_c2, _prob_c2, _weeks_c2, games_c2 = arrays[candidate]
        _margin_b2, _hw_b2, pred_b2, _prob_b2, _weeks_b2, games_b2 = arrays[CONTROL_ARMS[0]]
        pos_c2 = {g: i for i, g in enumerate(games_c2)}
        pos_b2 = {g: i for i, g in enumerate(games_b2)}
        for label in sorted(subgroup_games):
            common = [g for g in subgroup_games[label] if g in pos_c2 and g in pos_b2]
            if not common:
                subgroup_rows.append(
                    {"subgroup": label, "n_paired": 0, "status": "no_paired_games"}
                )
                continue
            idx_c2 = np.array([pos_c2[g] for g in common], dtype=int)
            idx_b2 = np.array([pos_b2[g] for g in common], dtype=int)
            y_sub = margin_c2[idx_c2]
            rmse_cand = float(np.sqrt(np.mean((y_sub - pred_c2[idx_c2]) ** 2)))
            rmse_ctrl = float(np.sqrt(np.mean((y_sub - pred_b2[idx_b2]) ** 2)))
            rel_increase = ((rmse_cand - rmse_ctrl) / rmse_ctrl) if rmse_ctrl > 0 else None
            subgroup_rows.append(
                {
                    "subgroup": label,
                    "n_paired": len(common),
                    "candidate_rmse": rmse_cand,
                    "control_rmse": rmse_ctrl,
                    "relative_rmse_increase_vs_control": rel_increase,
                    "exceeds_safety_slice_max": bool(
                        rel_increase is not None
                        and rel_increase > SAFETY_SLICE_MAX_RELATIVE_INCREASE
                    ),
                }
            )
    subgroup_report = {
        "status": "computed" if subgroup_rows else "no_prespecified_subgroup_fields_on_outcomes",
        "safety_slice_definition": SAFETY_SLICE_DEFINITION,
        "safety_slice_flags": list(SAFETY_SLICE_FLAGS),
        "max_relative_increase": SAFETY_SLICE_MAX_RELATIVE_INCREASE,
        "subgroups": subgroup_rows,
    }

    secondary_claims = _nested(verified, "secondary_claims")
    claims = secondary_claims.get("claims") if isinstance(secondary_claims, Mapping) else None
    qualified_secondary: list[str] = []
    unqualified_secondary: list[str] = []
    if isinstance(claims, Mapping):
        for name, claim in sorted(claims.items()):
            if isinstance(claim, Mapping) and claim.get("status") == "registered":
                qualified_secondary.append(str(name))
            else:
                unqualified_secondary.append(str(name))
    secondary_report = {
        "qualified_registered_secondary_outputs": qualified_secondary,
        "unqualified_claims_not_scored_as_registered": unqualified_secondary,
        "status": "none_qualified_in_manifest" if not qualified_secondary else "qualified_present",
        "note": (
            "secondary outputs are scored only when the manifest registers them "
            "against a named control on their eligible panel; on the current "
            "manifest none is qualified, so the registry is honestly empty"
        ),
    }

    deviations: list[dict[str, Any]] = list(receipt_report["protocol_deviations"])
    for game_id in missing_outcome_games:
        deviations.append(
            {
                "game_id": game_id,
                "arm": None,
                "deviation": "missing_verified_outcome",
                "reasons": [],
            }
        )
    for failure in clock_failures:
        deviations.append(
            {
                "game_id": failure["game_id"],
                "arm": None,
                "deviation": "failed_verified_clock",
                "reasons": failure["reasons"],
            }
        )

    return {
        "version": VERSION,
        "scorer_version": COHORT_SCORER_VERSION,
        "primary_metric": PRIMARY_METRIC,
        "manifest_sha256": str(verified.get("manifest_sha256") or ""),
        "pin_source": stored_pin_source(verified),
        "synthetic_test_seam": bool(synthetic_test_seam),
        "rehearsal_labelled": bool(rehearsal),
        "window_status": window_status,
        "outcome_decision": {
            "outcome": outcome_label,
            "decision_order": [
                "paired_coverage",
                "failed_verified_clocks",
                "sample_precision",
                "primary_gates",
            ],
            "inconclusive": outcome_label.startswith("inconclusive"),
        },
        "n_expected_games": denominator,
        "n_paired_games": int(n_paired),
        "paired_coverage_fraction": coverage,
        "coverage_gate_pass": bool(coverage >= MIN_PAIRED_COVERAGE),
        "clock_failures": clock_failures,
        "precision": {
            "required_games_at_contract_floor": required_floor,
            "n_paired_games": int(n_paired),
            "precision_adequate": precision_adequate,
        },
        "arms": arms_out,
        "contrasts_vs_controls": contrasts,
        "calibration": {
            "n_bins": CALIBRATION_N_BINS,
            "per_arm": {arm: arms_out[arm]["calibration_bins"] for arm in sorted(arms_out)},
            "calibration_alone_cannot_rescue_margin_claim": True,
        },
        "latency": latency_report,
        "subgroup_harms": subgroup_report,
        "secondary_outputs": secondary_report,
        "playoffs_separate": {
            "n_playoff_outcome_games": len(playoff_outcomes),
            "n_playoff_receipts": len(playoff_receipts),
            "status": "excluded_from_primary_denominator",
        },
        "market_diagnostics": market_diagnostics(market_quotes, outcomes),
        "receipt_verification": {
            "n_receipts": receipt_report["n_receipts"],
            "admitted": receipt_report["admitted"],
            "rejected": receipt_report["rejected"],
            "counts_by_reason": receipt_report["counts_by_reason"],
            "fallback_count": receipt_report["fallback_count"],
            "missing_arm_game_count": receipt_report["missing_arm_game_count"],
            "correction_count": receipt_report["correction_count"],
            "duplicate_count": receipt_report["duplicate_count"],
            "late_count": receipt_report["late_count"],
            "late_games": receipt_report["late_games"],
            "per_game": receipt_report["per_game"],
        },
        "failed_forecasts_preserved": receipt_report["failed_forecasts_preserved"],
        "protocol_deviations": deviations,
        "note": (
            "outcomes were joined only by this scorer after sealing; delta is "
            "candidate minus control (negative favours the candidate); market "
            "diagnostics never enter the primary selection"
        ),
    }


# --- skipped-trial record (the current-cycle outcome) -------------------------------------


def build_skipped_trial_record(
    manifest: Mapping[str, Any], *, recorded_at: datetime
) -> dict[str, Any]:
    """Deterministic skipped-trial artifact for a barred (never enroll_go) manifest.

    Carries the verified manifest hash, the verbatim missing prerequisites, the
    #572 sample-precision numbers (recomputed through the imported
    ``sample_size_plan`` and cross-checked against the manifest block), and zero
    collected forecasts. The only aggregate result published is the NO-GO itself.
    """
    verified = verify_manifest(manifest)
    readiness = verified.get("readiness")
    if not isinstance(readiness, Mapping):
        raise ValueError("verified manifest is missing its readiness block")
    if readiness.get("decision") == "enroll_go" or readiness.get("enroll") is True:
        raise ValueError(
            "enrollment is allowed by this manifest; a skipped-trial record is inappropriate"
        )
    recomputed = sample_size_plan()
    stored_sample = verified.get("sample_size")
    if not isinstance(stored_sample, Mapping):
        raise ValueError("verified manifest is missing its sample-size block")
    for key in (
        "required_games_at_contract_floor",
        "required_games_at_1pct_relative",
        "remaining_games_upper_bound",
        "precision_adequate",
    ):
        if stored_sample.get(key) != recomputed[key]:
            raise ValueError(f"sample-precision block differs from imported recomputation at {key}")
    record: dict[str, Any] = {
        "version": VERSION,
        "issue": ISSUE,
        "kind": "skipped_trial_no_enrollment",
        "evidence_label": EVIDENCE_LABEL,
        "manifest_sha256": str(verified.get("manifest_sha256") or ""),
        "pin_source": stored_pin_source(verified),
        "decision": str(readiness.get("decision", "")),
        "enroll": False,
        "missing_prerequisites": [str(m) for m in readiness.get("missing_prerequisites", [])],
        "prerequisites": dict(readiness.get("prerequisites", {})),
        "candidate_identity": _nested(verified, "candidate", "identity"),
        "sample_precision": {
            "required_games_at_contract_floor": recomputed["required_games_at_contract_floor"],
            "required_games_at_1pct_relative": recomputed["required_games_at_1pct_relative"],
            "remaining_games_upper_bound": recomputed["remaining_games_upper_bound"],
            "precision_adequate": recomputed["precision_adequate"],
            "adopted_anchor_source": recomputed["adopted_anchor_source"],
        },
        "forecasts_collected": 0,
        "receipts_written": 0,
        "dates_enrolled": [],
        "aggregate_results": {
            "status": "readiness_no_go_only",
            "note": (
                "no forecasts were collected and no dates were enrolled; the only "
                "published aggregate result is the readiness no-go itself"
            ),
        },
        "recorded_at": _iso(recorded_at),
    }
    record["record_sha256"] = records_digest(record)
    return record


def write_skipped_trial_record(record: Mapping[str, Any], output: Path) -> Path:
    """Write a skipped-trial record refuse-overwrite under /tmp (outside the repo)."""
    payload = {str(k): v for k, v in record.items()}
    stored = payload.pop("record_sha256", None)
    if stored is None or records_digest(payload) != stored:
        raise ValueError("skipped-trial record differs from its canonical digest")
    resolved = _validate_temp_output(Path(output), "skipped-trial record")
    resolved.parent.mkdir(parents=True, exist_ok=True)
    return _write_json_refuse_overwrite(record, resolved)


# --- CLI (production only: no synthetic seam flag exists here) ------------------------------


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--manifest", type=Path, required=True, help="sealed #572 preregistration manifest JSON"
    )
    parser.add_argument(
        "--output",
        type=Path,
        required=True,
        help="skipped-trial record JSON under /tmp, must not exist",
    )
    args = parser.parse_args(argv)
    try:
        manifest = read_manifest(Path(args.manifest))
    except ValueError as exc:
        # Fail closed: an unverifiable manifest (e.g. pin drift vs code constants)
        # produces no skipped-trial artifact and enrolls nothing.
        print(f"manifest does not verify: {exc}", file=sys.stderr)
        return 2
    try:
        collect_cohort(manifest)
    except EnrollmentBarredError as err:
        record = build_skipped_trial_record(manifest, recorded_at=datetime.now(UTC))
        written = write_skipped_trial_record(record, Path(args.output))
        print(
            json.dumps(
                {
                    "status": "enrollment_barred",
                    "reason": err.reason,
                    "skipped_trial_record": str(written),
                    "record_sha256": record["record_sha256"],
                    "manifest_sha256": record["manifest_sha256"],
                    "forecasts_collected": record["forecasts_collected"],
                },
                indent=2,
                sort_keys=True,
            )
        )
        return 0
    print(
        "enrollment is allowed by this manifest, but this CLI enrolls no dates; "
        "use collect_cohort with an explicit window and store",
        file=sys.stderr,
    )
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
