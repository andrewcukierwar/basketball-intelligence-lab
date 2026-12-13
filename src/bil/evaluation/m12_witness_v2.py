"""Witness corrections under bundle witnessing (#618, follow-up from #573).

Additive v2 layer over the frozen #540 witness (``m12_witness``) and the #573
cohort verifier (``m12_cohort``). Neither frozen module is modified.

Why v2 exists. With #573 bundle witnessing, one #540 payload per game slot
commits to the *first* receipt core per arm, and ``correction_of`` is part of
that committed core. A later correction receipt therefore never matches the
witnessed arm payload, so it can never be labelled ``witness_verified`` and an
invalid first freeze permanently rejects that arm-game (fails closed, but the
#572 "first valid freeze stands" recovery cannot operate).

Frozen #540 constraints (STEP-0 semantics, verified in ``m12_witness``):

* ``_accept``/``recover`` enforce the slot grammar
  ``denominator|002[0-9]{7}`` (full match) at submission time; there is no
  correction-slot namespace (``002...-corr1`` is refused).
* ``_accept`` is first-wins per slot: the first complete signed payload wins
  atomically (``os.link``), and a conflicting later payload for the sealed
  slot raises. A slot can therefore never carry a v1 payload and then a
  corrected payload.
* Token verification is ``open_receipt(public, slot, raw)``: it checks the
  envelope shape, the record slot, ``sha256(payload)`` and the ECDSA
  signature, and returns ``(seen, body)``. It does not judge payload content.

Scheme chosen (the grammar-compatible variant). The single game slot carries
one v2 bundle payload containing, per arm, a hash-chained step list
``[initial, correction, correction, ...]``. The witness commits the whole
chain dossier (and hence the declared head) at one witnessed instant. The
verifier replays the chain: each correction step's ``prev_payload_sha256``
names the previous *admitted* step's payload hash, and carries a frozen
reason code; only admitted steps advance the head, rejected steps are
recorded without consuming it, and a duplicate step index is rejected (first
valid step stands). Precisely what is (and is not) authenticated: a step's
``payload_sha256`` covers that step's payload only — not its reason, kind,
step index or prev-hash field. Those fields, and the ``bundle_sha256``
self-digest (a consistency check an attacker can recompute; it adds no
security), are integrity-protected only by the #540 witness signature over
the whole bundle payload bytes. A receipt is ``witness_verified`` only when
it matches the admitted chain head, the declared head equals the admitted
head, its ``frozen_at`` equals the witnessed ``seen`` instant (required of
*every* receipt matched to an admitted step, superseded predecessors
included), and its ``correction_of`` matches its step kind (``None`` exactly
for initial steps, the predecessor final receipt for corrections). A v1 #573
bundle verifies through the same wrapper as a chain of length 1.

Timing honesty. One slot witnessed once means one ``seen`` instant for the
whole dossier: v2 proves the complete chain (including the corrected head
content) existed at ``seen``; it does not prove per-step submission times or
intervals between the invalid first draft and its correction. Draft
placeholders built before witnessing are replaced by final receipts whose
``frozen_at`` is the witnessed instant, exactly as in the #573 bundle flow.

Importing this module reads no files and loads neither ``m12_cohort`` (heavy
generator imports) nor ``m12_witness`` at import time; both are imported
lazily inside functions (mirroring ``m12_cohort.verify_witness_envelope``).
No prospective enrollment is authorized by this module.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

VERSION = "m12-witness-v2-issue-618-v1"
ISSUE = 618
SCHEME = "m12_correction_chain_bundle_v2"
BUNDLE_VERSION = 2
CORRECTION_REASONS: frozenset[str] = frozenset(
    {"value_correction", "clock_correction", "format_correction"}
)
SLOT_PATTERN = r"denominator|002[0-9]{7}"

__all__ = [
    "BUNDLE_VERSION",
    "CORRECTION_REASONS",
    "ISSUE",
    "SCHEME",
    "SLOT_PATTERN",
    "VERSION",
    "build_correction_bundle_v2",
    "main",
    "normalized_witness_payload",
    "step_payload_sha256",
    "upgrade_cohort_verdicts",
    "verify_correction_bundle",
]

_SHA256_RE = re.compile(r"[0-9a-f]{64}")
_SLOT_RE = re.compile(SLOT_PATTERN)
# Cohort verdict reasons that a v2 head verification may clear (the witness
# layer's own reasons); every other cohort reason still blocks admission.
_WITNESS_REASONS = frozenset(
    {
        "witness_payload_mismatch",
        "witness_unverifiable",
        "witness_clock_mismatch",
        "witness_missing",
    }
)


# --- lazy frozen-module helpers (FS-free import) ----------------------------------------


def _encode(value: object) -> bytes:
    from bil.evaluation.m12_witness import encode

    return encode(value)


def step_payload_sha256(payload: Mapping[str, Any]) -> str:
    """Canonical SHA-256 of a step/bundle payload (the #540 ``encode`` form)."""
    from bil.evaluation.m12_witness import digest

    return digest(_encode(dict(payload)))


def _is_sha256(value: Any) -> bool:
    return isinstance(value, str) and _SHA256_RE.fullmatch(value) is not None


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


def _iso(value: datetime) -> str:
    return value.astimezone(UTC).isoformat()


def normalized_witness_payload(receipt: Mapping[str, Any]) -> dict[str, Any]:
    """The v2-committed payload for a receipt (duck-typed cohort receipt dict).

    This is the cohort ``witness_payload_for_receipt`` core with three fields
    excluded: ``frozen_at`` (the witness ``seen`` instant is unknown before
    sealing and replaces it), ``prev_receipt_id`` (store-chain linkage whose
    value depends on the freeze instant, exactly as the #573 bundle strips
    it), and ``correction_of`` (it points at a predecessor ``receipt_id``,
    which itself commits to ``frozen_at == seen`` and so cannot be committed
    before witnessing). Supersession is instead committed by chain position
    plus ``prev_payload_sha256``; the verifier rebinds and checks the final
    ``correction_of`` against the predecessor step's final receipt.
    """
    from bil.evaluation.m12_cohort import witness_payload_for_receipt

    payload = witness_payload_for_receipt(receipt)
    payload.pop("prev_receipt_id", None)
    payload.pop("correction_of", None)
    return payload


def _v1_witness_payload(receipt: Mapping[str, Any]) -> dict[str, Any]:
    """#573 bundle arm payload: cohort witness payload minus ``prev_receipt_id``."""
    from bil.evaluation.m12_cohort import witness_payload_for_receipt

    payload = witness_payload_for_receipt(receipt)
    payload.pop("prev_receipt_id", None)
    return payload


def _expected_payload_keys(*, v1: bool) -> set[str]:
    payload = _v1_witness_payload({}) if v1 else normalized_witness_payload({})
    return set(payload)


# --- builder -----------------------------------------------------------------------------


def build_correction_bundle_v2(
    receipts_for_game: Sequence[Mapping[str, Any]],
    *,
    correction_reasons: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Build one v2 bundle payload for the single #540 slot of a game.

    Receipts are grouped by arm preserving input order within each arm; the
    first receipt per arm is the ``initial`` step and every later receipt must
    be a correction (``correction_of`` set) whose frozen reason code is given
    in ``correction_reasons`` keyed by that receipt's ``receipt_id``. Building
    validates form only: receipt-level validity (values, clocks, pins) is the
    cohort verifier's judgement, mirrored from #573 ``witness_bundle_payload``.
    The returned dict is the exact bytes payload to submit via
    ``m12_witness.submit(root, game_id, encode(bundle))``.

    A correction whose normalized payload is identical to its predecessor's
    is refused: it changes only stripped fields (``frozen_at``,
    ``prev_receipt_id``, ``correction_of``), so there is nothing new to
    witness. This makes ``clock_correction`` unreachable through this builder
    — a pure clock fix changes only ``frozen_at``, which the witnessed
    ``seen`` replaces by construction. The reason stays in the frozen enum
    for compatibility; hand-built equal-payload correction chains still fail
    closed in the verifier (see ``verify_correction_bundle``).
    """
    if not receipts_for_game:
        raise ValueError("correction bundle requires at least one receipt")
    game_id = str(receipts_for_game[0].get("game_id") or "")
    if not game_id:
        raise ValueError("correction bundle receipts need a game_id")
    grouped: dict[str, list[Mapping[str, Any]]] = {}
    for receipt in receipts_for_game:
        if str(receipt.get("game_id") or "") != game_id:
            raise ValueError("correction bundle receipts must all belong to one game")
        grouped.setdefault(str(receipt.get("arm") or ""), []).append(receipt)
    reasons = {str(k): str(v) for k, v in (correction_reasons or {}).items()}
    arms: dict[str, Any] = {}
    for arm in sorted(grouped):
        steps: list[dict[str, Any]] = []
        prev_hash: str | None = None
        prev_payload: dict[str, Any] | None = None
        for index, receipt in enumerate(grouped[arm]):
            payload = normalized_witness_payload(receipt)
            if payload.get("game_id") != game_id or payload.get("arm") != arm:
                raise ValueError("receipt payload arm/game disagrees with its bundle slot")
            payload_hash = step_payload_sha256(payload)
            if index == 0:
                if receipt.get("correction_of") is not None:
                    raise ValueError(
                        "first step per arm must be the initial receipt "
                        "(correction_of must be None)"
                    )
                step: dict[str, Any] = {
                    "step": 0,
                    "kind": "initial",
                    "payload": payload,
                    "payload_sha256": payload_hash,
                }
            else:
                if receipt.get("correction_of") is None:
                    raise ValueError(
                        "later steps per arm must be corrections (correction_of must be set)"
                    )
                receipt_id = str(receipt.get("receipt_id") or "")
                reason = reasons.get(receipt_id)
                if reason not in CORRECTION_REASONS:
                    raise ValueError(
                        "correction step needs a frozen correction reason "
                        f"({{value_correction, clock_correction, format_correction}}) "
                        f"keyed by receipt_id; got {reason!r} for receipt {receipt_id!r}"
                    )
                if payload == prev_payload:
                    raise ValueError(
                        "correction payload identical to predecessor step payload: "
                        "a correction changing only stripped fields (e.g. a pure "
                        "clock correction of frozen_at) commits nothing new and "
                        "cannot be witnessed"
                    )
                step = {
                    "step": index,
                    "kind": "correction",
                    "reason": reason,
                    "prev_payload_sha256": prev_hash,
                    "payload": payload,
                    "payload_sha256": payload_hash,
                }
            steps.append(step)
            prev_hash = payload_hash
            prev_payload = payload
        arms[arm] = {
            "steps": steps,
            "head_step": len(steps) - 1,
            "head_payload_sha256": prev_hash,
        }
    bundle: dict[str, Any] = {
        "scheme": SCHEME,
        "version": BUNDLE_VERSION,
        "game_id": game_id,
        "arms": arms,
    }
    bundle["bundle_sha256"] = step_payload_sha256(bundle)
    return bundle


# --- chain replay ------------------------------------------------------------------------


def _step_replay(
    arm: str,
    steps_raw: Any,
    *,
    game_id: str,
    expected_keys: set[str],
) -> tuple[list[dict[str, Any]], int | None, str | None]:
    """Replay one arm's steps; only admitted steps advance the head."""
    records: list[dict[str, Any]] = []
    if not isinstance(steps_raw, list) or not steps_raw:
        return (
            [
                {
                    "step": None,
                    "kind": None,
                    "status": "rejected",
                    "reasons": ["steps_missing_or_empty"],
                    "payload_sha256": None,
                    "payload": None,
                }
            ],
            None,
            None,
        )
    admitted_indices: set[int] = set()
    head_step: int | None = None
    head_hash: str | None = None
    for entry in steps_raw:
        record: dict[str, Any] = {
            "step": entry.get("step") if isinstance(entry, Mapping) else None,
            "kind": entry.get("kind") if isinstance(entry, Mapping) else None,
            "status": "rejected",
            "reasons": [],
            "payload_sha256": None,
            "payload": None,
        }
        reasons: list[str] = []
        if not isinstance(entry, Mapping):
            reasons.append("step_not_a_mapping")
            record["reasons"] = reasons
            records.append(record)
            continue
        kind = entry.get("kind")
        step_value = entry.get("step")
        payload = entry.get("payload")
        payload_hash = entry.get("payload_sha256")
        record["payload"] = payload if isinstance(payload, Mapping) else None
        record["payload_sha256"] = payload_hash if isinstance(payload_hash, str) else None
        if kind not in ("initial", "correction"):
            reasons.append("unknown_step_kind")
        else:
            expected_step_keys = (
                {"step", "kind", "payload", "payload_sha256"}
                if kind == "initial"
                else {
                    "step",
                    "kind",
                    "reason",
                    "prev_payload_sha256",
                    "payload",
                    "payload_sha256",
                }
            )
            if set(entry) != expected_step_keys:
                reasons.append("step_keys_invalid")
            if kind == "correction" and entry.get("reason") not in CORRECTION_REASONS:
                reasons.append("unknown_correction_reason")
        if not isinstance(step_value, int) or isinstance(step_value, bool) or step_value < 0:
            reasons.append("step_index_invalid")
        if not isinstance(payload, Mapping):
            reasons.append("step_payload_not_a_mapping")
        else:
            if set(payload) != expected_keys:
                reasons.append("step_payload_keys_invalid")
            if payload.get("arm") != arm or payload.get("game_id") != game_id:
                reasons.append("step_payload_arm_game_mismatch")
            if not _is_sha256(payload_hash) or payload_hash != step_payload_sha256(payload):
                reasons.append("step_payload_hash_mismatch")
        step_int: int | None = step_value if isinstance(step_value, int) else None
        if not reasons:
            assert step_int is not None
            if step_int in admitted_indices:
                reasons.append("duplicate_step_rejected_first_valid_stands")
            expected_next = 0 if head_step is None else head_step + 1
            if (
                step_int != expected_next
                and "duplicate_step_rejected_first_valid_stands" not in reasons
            ):
                reasons.append("step_index_out_of_sequence")
            if kind == "initial" and step_int != 0:
                reasons.append("initial_step_must_be_step_0")
            if kind == "correction" and entry.get("prev_payload_sha256") != head_hash:
                reasons.append("correction_prev_hash_mismatch")
        if reasons:
            record["reasons"] = reasons
        else:
            assert step_int is not None
            record["status"] = "admitted"
            admitted_indices.add(step_int)
            head_step = step_int
            head_hash = str(payload_hash)
        records.append(record)
    return records, head_step, head_hash


def _replay_v2(
    body: Mapping[str, Any], *, expected_keys: set[str]
) -> tuple[dict[str, Any], list[str]]:
    structural: list[str] = []
    if set(body) != {"scheme", "version", "game_id", "arms", "bundle_sha256"}:
        structural.append("bundle_keys_invalid")
    if body.get("scheme") != SCHEME:
        structural.append("bundle_scheme_invalid")
    if body.get("version") != BUNDLE_VERSION:
        structural.append("bundle_version_invalid")
    without_digest = {str(k): v for k, v in body.items() if k != "bundle_sha256"}
    if not _is_sha256(body.get("bundle_sha256")) or body.get("bundle_sha256") != (
        step_payload_sha256(without_digest)
    ):
        structural.append("bundle_sha256_mismatch")
    arms_raw = body.get("arms")
    per_arm: dict[str, Any] = {}
    if not isinstance(arms_raw, Mapping) or not arms_raw:
        structural.append("bundle_arms_missing")
        return per_arm, structural
    for arm in sorted(str(a) for a in arms_raw):
        entry = arms_raw[arm] if isinstance(arms_raw, Mapping) else None
        if not isinstance(entry, Mapping) or set(entry) != {
            "steps",
            "head_step",
            "head_payload_sha256",
        }:
            per_arm[arm] = {
                "steps": [],
                "admitted_head_step": None,
                "admitted_head_payload_sha256": None,
                "declared_head_step": None,
                "declared_head_payload_sha256": None,
                "chain_valid": False,
                "structural_reasons": ["arm_entry_keys_invalid"],
            }
            continue
        steps, head_step, head_hash = _step_replay(
            arm,
            entry.get("steps"),
            game_id=str(body.get("game_id") or ""),
            expected_keys=expected_keys,
        )
        declared_step = entry.get("head_step")
        declared_hash = entry.get("head_payload_sha256")
        chain_valid = (
            not structural
            and declared_step == head_step
            and declared_hash == head_hash
            and head_step is not None
        )
        arm_reasons: list[str] = []
        if declared_step != head_step or declared_hash != head_hash:
            arm_reasons.append("bundle_head_mismatch")
        per_arm[arm] = {
            "steps": steps,
            "admitted_head_step": head_step,
            "admitted_head_payload_sha256": head_hash,
            "declared_head_step": declared_step
            if isinstance(declared_step, int) and not isinstance(declared_step, bool)
            else None,
            "declared_head_payload_sha256": declared_hash
            if isinstance(declared_hash, str)
            else None,
            "chain_valid": chain_valid,
            "structural_reasons": arm_reasons,
        }
    return per_arm, structural


def _replay_v1(
    body: Mapping[str, Any], *, expected_keys: set[str]
) -> tuple[dict[str, Any], list[str]]:
    """#573 bundle as a length-1 chain per arm (backwards compatibility)."""
    structural: list[str] = []
    if set(body) != {"game_id", "arms"}:
        structural.append("v1_bundle_keys_invalid")
    arms_raw = body.get("arms")
    per_arm: dict[str, Any] = {}
    if not isinstance(arms_raw, Mapping) or not arms_raw:
        return per_arm, [*structural, "bundle_arms_missing"]
    for arm in sorted(str(a) for a in arms_raw):
        payload = arms_raw[arm] if isinstance(arms_raw, Mapping) else None
        reasons: list[str] = []
        payload_hash: str | None = None
        if not isinstance(payload, Mapping):
            reasons.append("v1_arm_payload_not_a_mapping")
        else:
            payload_hash = step_payload_sha256(payload)
            if set(payload) != expected_keys:
                reasons.append("v1_arm_payload_keys_invalid")
            if payload.get("arm") != arm or payload.get("game_id") != body.get("game_id"):
                reasons.append("v1_arm_payload_arm_game_mismatch")
        admitted = not reasons and not structural
        per_arm[arm] = {
            "steps": [
                {
                    "step": 0,
                    "kind": "initial",
                    "status": "admitted" if admitted else "rejected",
                    "reasons": reasons or (["bundle_keys_invalid"] if structural else []),
                    "payload_sha256": payload_hash,
                    "payload": dict(payload) if isinstance(payload, Mapping) else None,
                }
            ],
            "admitted_head_step": 0 if admitted else None,
            "admitted_head_payload_sha256": payload_hash if admitted else None,
            "declared_head_step": 0,
            "declared_head_payload_sha256": payload_hash,
            "chain_valid": admitted,
            "structural_reasons": [],
        }
    return per_arm, structural


# --- verifier ----------------------------------------------------------------------------


def verify_correction_bundle(
    receipts: Sequence[Mapping[str, Any]],
    *,
    witness_raw: bytes | None = None,
    witness_public: bytes | None = None,
    slot: str | None = None,
) -> dict[str, Any]:
    """Verify cohort-shaped receipts against one witnessed v2 (or v1) bundle.

    Duck-typed over ``m12_cohort`` receipt dicts for a single game. Returns a
    per-receipt verdict report; this is the witness layer only (values, pins
    and cohort clock order remain the cohort verifier's judgement, combinable
    via :func:`upgrade_cohort_verdicts`). ``clock_source`` is
    ``witness_verified`` only for the first receipt matching the admitted
    chain head with ``frozen_at`` equal to the witnessed instant; every other
    labelled mismatch fails closed as ``witness_failed`` and never inherits a
    verified label. Two binding rules apply to *every* receipt matched to an
    admitted v2 step, not only to heads: ``frozen_at`` must equal ``seen``
    (superseded predecessors included — otherwise an operator could choose
    post hoc between admitting a correction and voiding the arm-game by
    rebuilding a predecessor receipt at a different instant), and
    ``correction_of`` must be ``None`` exactly for initial steps and set
    exactly for corrections. Note the consequence for a *valid* initial
    receipt: witnessed correction supersedes it in this layer while the
    cohort layer's duplicate-after-first-freeze veto blocks the correction,
    so neither admits in the combined upgrade — correcting a valid freeze
    voids the arm-game rather than literally standing as first-valid.
    Hand-built chains whose correction payload equals its predecessor's
    (e.g. a pure clock correction, whose only change is the stripped
    ``frozen_at``) fail closed here as well (link/predecessor/duplicate
    reasons). Without both witness bytes and public key the fallback is
    honestly ``self_reported`` (or ``self_reported_with_unverified_witness_token``
    when a token is present without a key).
    """
    receipts_list = [{str(k): v for k, v in r.items()} for r in receipts]
    game_ids = {str(r.get("game_id") or "") for r in receipts_list}
    if len(game_ids) > 1:
        raise ValueError("verify_correction_bundle takes receipts for one game")
    game_id = game_ids.pop() if game_ids else ""
    slot_eff = str(slot) if slot is not None else game_id

    def _verdict(
        index: int,
        receipt: Mapping[str, Any],
        *,
        clock_source: str,
        witness_verified: bool,
        witness_status: str,
        reasons: list[str],
        chain_step: int | None = None,
        is_chain_head: bool = False,
        step_status: str | None = None,
        seen: datetime | None = None,
        head_hash: str | None = None,
    ) -> dict[str, Any]:
        return {
            "index": index,
            "game_id": str(receipt.get("game_id") or ""),
            "arm": str(receipt.get("arm") or ""),
            "receipt_id": receipt.get("receipt_id"),
            "witness_verified": witness_verified,
            "clock_source": clock_source,
            "witness_status": witness_status,
            "reasons": list(reasons),
            "chain_step": chain_step,
            "is_chain_head": is_chain_head,
            "step_status": step_status,
            "witness_seen_at": _iso(seen) if seen is not None else None,
            "head_payload_sha256": head_hash,
        }

    def _report(
        verdicts: list[dict[str, Any]],
        *,
        scheme_label: str,
        seen: datetime | None,
        per_arm: dict[str, Any],
        structural: list[str],
    ) -> dict[str, Any]:
        counts = Counter(str(v["clock_source"]) for v in verdicts)
        public_per_arm: dict[str, Any] = {}
        for arm, info in sorted(per_arm.items()):
            public_per_arm[arm] = {
                "admitted_head_step": info.get("admitted_head_step"),
                "admitted_head_payload_sha256": info.get("admitted_head_payload_sha256"),
                "declared_head_step": info.get("declared_head_step"),
                "declared_head_payload_sha256": info.get("declared_head_payload_sha256"),
                "chain_valid": bool(info.get("chain_valid")),
                "structural_reasons": list(info.get("structural_reasons") or []),
                "steps": [
                    {
                        "step": s.get("step"),
                        "kind": s.get("kind"),
                        "status": s.get("status"),
                        "reasons": list(s.get("reasons") or []),
                        "payload_sha256": s.get("payload_sha256"),
                    }
                    for s in (info.get("steps") or [])
                ],
            }
        return {
            "version": VERSION,
            "issue": ISSUE,
            "scheme": scheme_label,
            "game_id": game_id,
            "slot": slot_eff,
            "witness_seen_at": _iso(seen) if seen is not None else None,
            "n_receipts": len(verdicts),
            "witness_verified_count": sum(1 for v in verdicts if v["witness_verified"]),
            "clock_source_counts": dict(sorted(counts.items())),
            "structural_reasons": list(structural),
            "per_arm": public_per_arm,
            "verdicts": verdicts,
        }

    if witness_raw is None and witness_public is None:
        verdicts = [
            _verdict(
                i,
                r,
                clock_source="self_reported",
                witness_verified=False,
                witness_status="self_reported_fallback",
                reasons=[],
            )
            for i, r in enumerate(receipts_list)
        ]
        return _report(verdicts, scheme_label=SCHEME, seen=None, per_arm={}, structural=[])
    if witness_raw is None or witness_public is None:
        verdicts = [
            _verdict(
                i,
                r,
                clock_source="self_reported_with_unverified_witness_token",
                witness_verified=False,
                witness_status="self_reported_unverified_token",
                reasons=[],
            )
            for i, r in enumerate(receipts_list)
        ]
        return _report(verdicts, scheme_label=SCHEME, seen=None, per_arm={}, structural=[])

    if not _SLOT_RE.fullmatch(slot_eff):
        verdicts = [
            _verdict(
                i,
                r,
                clock_source="witness_failed",
                witness_verified=False,
                witness_status="invalid_witness_slot",
                reasons=["witness_unverifiable", "invalid_witness_slot"],
            )
            for i, r in enumerate(receipts_list)
        ]
        return _report(
            verdicts,
            scheme_label=SCHEME,
            seen=None,
            per_arm={},
            structural=["invalid_witness_slot"],
        )

    from bil.evaluation.m12_witness import open_receipt

    try:
        seen, body = open_receipt(witness_public, slot_eff, witness_raw)
    except ValueError:
        verdicts = [
            _verdict(
                i,
                r,
                clock_source="witness_failed",
                witness_verified=False,
                witness_status="unverifiable",
                reasons=["witness_unverifiable"],
            )
            for i, r in enumerate(receipts_list)
        ]
        return _report(
            verdicts,
            scheme_label=SCHEME,
            seen=None,
            per_arm={},
            structural=["witness_unverifiable"],
        )

    if str(body.get("game_id") or "") != game_id:
        verdicts = [
            _verdict(
                i,
                r,
                clock_source="witness_failed",
                witness_verified=False,
                witness_status="bundle_game_mismatch",
                reasons=["witness_unverifiable", "bundle_game_mismatch"],
                seen=seen,
            )
            for i, r in enumerate(receipts_list)
        ]
        return _report(
            verdicts,
            scheme_label=SCHEME,
            seen=seen,
            per_arm={},
            structural=["bundle_game_mismatch"],
        )

    is_v2 = body.get("scheme") == SCHEME
    is_v1 = not is_v2 and set(body) == {"game_id", "arms"}
    if is_v2:
        per_arm, structural = _replay_v2(body, expected_keys=_expected_payload_keys(v1=False))
        scheme_label = SCHEME
    elif is_v1:
        per_arm, structural = _replay_v1(body, expected_keys=_expected_payload_keys(v1=True))
        scheme_label = "m12_bundle_v1_compat"
    else:
        verdicts = [
            _verdict(
                i,
                r,
                clock_source="witness_failed",
                witness_verified=False,
                witness_status="unsupported_bundle_version",
                reasons=["witness_unverifiable", "unsupported_witness_bundle_version"],
                seen=seen,
            )
            for i, r in enumerate(receipts_list)
        ]
        return _report(
            verdicts,
            scheme_label="unsupported",
            seen=seen,
            per_arm={},
            structural=["unsupported_witness_bundle_version"],
        )

    # Map each receipt to its chain step by exact payload equality, and each
    # admitted step to the first final receipt carrying it (for correction_of
    # predecessor rebinding).
    own_payloads: list[dict[str, Any]] = [
        _v1_witness_payload(r) if is_v1 else normalized_witness_payload(r) for r in receipts_list
    ]
    step_claimant: dict[tuple[str, int], int] = {}
    matched_steps: list[dict[str, Any] | None] = []
    for receipt_index, (receipt, own) in enumerate(zip(receipts_list, own_payloads, strict=True)):
        arm = str(receipt.get("arm") or "")
        info = per_arm.get(arm)
        matched: dict[str, Any] | None = None
        if info is not None:
            candidates = [s for s in (info.get("steps") or []) if s.get("payload") == own]
            admitted = [s for s in candidates if s.get("status") == "admitted"]
            pool = admitted or candidates
            if pool:
                head_pool = [
                    s
                    for s in pool
                    if s.get("step") == info.get("admitted_head_step")
                    and s.get("payload_sha256") == info.get("admitted_head_payload_sha256")
                ]
                matched = (head_pool or pool)[0]
        matched_steps.append(matched)
        if matched is not None and matched.get("status") == "admitted":
            step_key = (arm, int(matched["step"]))
            step_claimant.setdefault(step_key, receipt_index)

    verdicts = []
    head_claimed: set[tuple[str, int]] = set()
    for index, (receipt, own) in enumerate(zip(receipts_list, own_payloads, strict=True)):
        arm = str(receipt.get("arm") or "")
        info = per_arm.get(arm)
        matched = matched_steps[index]
        chain_step = (
            int(matched["step"])
            if matched is not None and isinstance(matched.get("step"), int)
            else None
        )
        head_hash = info.get("admitted_head_payload_sha256") if info is not None else None
        base: dict[str, Any] = {
            "chain_step": chain_step,
            "step_status": matched.get("status") if matched is not None else None,
            "seen": seen,
            "head_hash": head_hash if isinstance(head_hash, str) else None,
        }
        if info is None:
            verdicts.append(
                _verdict(
                    index,
                    receipt,
                    clock_source="witness_failed",
                    witness_verified=False,
                    witness_status="arm_not_in_bundle",
                    reasons=["witness_payload_mismatch"],
                    **base,
                )
            )
            continue
        if matched is None:
            verdicts.append(
                _verdict(
                    index,
                    receipt,
                    clock_source="witness_failed",
                    witness_verified=False,
                    witness_status="payload_mismatch",
                    reasons=["witness_payload_mismatch"],
                    **base,
                )
            )
            continue
        if matched.get("status") != "admitted":
            verdicts.append(
                _verdict(
                    index,
                    receipt,
                    clock_source="witness_failed",
                    witness_verified=False,
                    witness_status="step_rejected",
                    reasons=["correction_step_rejected", *(matched.get("reasons") or [])],
                    **base,
                )
            )
            continue
        is_head = chain_step == info.get("admitted_head_step") and matched.get(
            "payload_sha256"
        ) == info.get("admitted_head_payload_sha256")
        if is_v2:
            kind = matched.get("kind")
            correction_of = receipt.get("correction_of")
            if (kind == "initial" and correction_of is not None) or (
                kind == "correction" and correction_of is None
            ):
                verdicts.append(
                    _verdict(
                        index,
                        receipt,
                        clock_source="witness_failed",
                        witness_verified=False,
                        witness_status="correction_link_mismatch",
                        reasons=["correction_link_mismatch"],
                        is_chain_head=is_head,
                        **base,
                    )
                )
                continue
        frozen = _parse_dt(receipt.get("frozen_at"))
        if frozen is None or frozen != seen:
            verdicts.append(
                _verdict(
                    index,
                    receipt,
                    clock_source="witness_failed",
                    witness_verified=False,
                    witness_status="clock_mismatch",
                    reasons=["witness_clock_mismatch"],
                    is_chain_head=is_head,
                    **base,
                )
            )
            continue
        if not is_head:
            verdicts.append(
                _verdict(
                    index,
                    receipt,
                    clock_source="witness_failed",
                    witness_verified=False,
                    witness_status="superseded",
                    reasons=["superseded_by_correction_chain"],
                    **base,
                )
            )
            continue
        if not info.get("chain_valid"):
            head_reasons: list[str] = []
            for reason in [
                "witness_payload_mismatch",
                "bundle_head_mismatch",
                *(info.get("structural_reasons") or []),
            ]:
                if str(reason) not in head_reasons:
                    head_reasons.append(str(reason))
            verdicts.append(
                _verdict(
                    index,
                    receipt,
                    clock_source="witness_failed",
                    witness_verified=False,
                    witness_status="chain_head_mismatch",
                    reasons=head_reasons,
                    is_chain_head=True,
                    **base,
                )
            )
            continue
        if is_v2 and matched.get("kind") == "correction" and chain_step is not None:
            claimant = step_claimant.get((arm, chain_step - 1))
            predecessor = receipts_list[claimant] if claimant is not None else None
            if predecessor is None:
                verdicts.append(
                    _verdict(
                        index,
                        receipt,
                        clock_source="witness_failed",
                        witness_verified=False,
                        witness_status="predecessor_unverified",
                        reasons=["correction_predecessor_unverified"],
                        is_chain_head=True,
                        **base,
                    )
                )
                continue
            if receipt.get("correction_of") != predecessor.get("receipt_id"):
                verdicts.append(
                    _verdict(
                        index,
                        receipt,
                        clock_source="witness_failed",
                        witness_verified=False,
                        witness_status="correction_link_mismatch",
                        reasons=["correction_link_mismatch"],
                        is_chain_head=True,
                        **base,
                    )
                )
                continue
        assert chain_step is not None
        claim_key = (arm, chain_step)
        if claim_key in head_claimed:
            verdicts.append(
                _verdict(
                    index,
                    receipt,
                    clock_source="witness_failed",
                    witness_verified=False,
                    witness_status="duplicate_head_claim",
                    reasons=["duplicate_after_first_freeze"],
                    is_chain_head=True,
                    **base,
                )
            )
            continue
        head_claimed.add(claim_key)
        verdicts.append(
            _verdict(
                index,
                receipt,
                clock_source="witness_verified",
                witness_verified=True,
                witness_status="chain_head_verified",
                reasons=[],
                is_chain_head=True,
                **base,
            )
        )
    return _report(
        verdicts, scheme_label=scheme_label, seen=seen, per_arm=per_arm, structural=structural
    )


# --- cohort-facing integration -----------------------------------------------------------


def upgrade_cohort_verdicts(
    cohort_verdicts: Sequence[Mapping[str, Any]],
    v2_report: Mapping[str, Any],
) -> list[dict[str, Any]]:
    """Combine #573 cohort verdicts with a v2 witness report (future go-cycle seam).

    Intended use: run ``m12_cohort.verify_sealed_receipts`` without a v1
    witness token (self-reported clocks), then upgrade with the v2 verdict
    for the *same* receipts. Matching is **only** on the triple
    ``(game_id, arm, receipt_id)`` — never on ``index``: a cohort verdict's
    index is its store-wide position, while a v2 verdict's index counts from
    0 within one game, so index matching across games silently adopts
    another game's verdict (and seen instant). Multi-game stores chain
    per-game reports sequentially (A then B, or B then A): rows whose game
    differs from the report's game are left untouched for their own report.
    A v2 ``witness_verified`` head receipt clears only the witness-layer
    reasons and recomputes admission from the remaining cohort reasons, so
    an invalid-but-witnessed initial receipt stays rejected while its valid
    correction can admit as ``witness_verified``. When a v2 envelope was
    actually presented (``v2_attempted``), every row for the report's game
    fails closed unless it matched a verified verdict: matched non-verified
    rows become ``witness_failed`` with the v2 reasons appended, and rows
    for the report's game with no verdict in the report (absent receipt, or
    a duplicate triple beyond the reported verdicts) fail closed as
    ``witness_payload_mismatch`` — regardless of store position. A
    self-reported fallback report leaves cohort verdicts unchanged. The v1
    label is never inherited through this helper.
    """
    v2_verdicts: list[dict[str, Any]] = [dict(v) for v in (v2_report.get("verdicts") or [])]
    report_game = str(v2_report.get("game_id") or "")
    # Triple -> queue of verdicts (duplicate identical receipts consume in
    # order). Verdicts naming a game other than the report's are ignored.
    by_key: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    for v2_verdict in v2_verdicts:
        verdict_game = str(v2_verdict.get("game_id") or "")
        if report_game and verdict_game != report_game:
            continue
        key = (
            verdict_game,
            str(v2_verdict.get("arm") or ""),
            str(v2_verdict.get("receipt_id") or ""),
        )
        by_key.setdefault(key, []).append(v2_verdict)
    consumed: dict[tuple[str, str, str], int] = {}
    v2_attempted = v2_report.get("witness_seen_at") is not None or any(
        str(v.get("clock_source") or "") == "witness_failed" for v in v2_verdicts
    )
    out: list[dict[str, Any]] = []
    for verdict in cohort_verdicts:
        row = {str(k): v for k, v in dict(verdict).items()}
        row_game = str(row.get("game_id") or "")
        if report_game and row_game != report_game:
            out.append(row)
            continue
        key = (
            row_game,
            str(row.get("arm") or ""),
            str(row.get("receipt_id") or ""),
        )
        queue = by_key.get(key) or []
        position = consumed.get(key, 0)
        v2: dict[str, Any] | None = queue[position] if position < len(queue) else None
        if v2 is None:
            if v2_attempted and report_game and row_game == report_game:
                reasons = [str(r) for r in (row.get("reasons") or [])]
                if "witness_payload_mismatch" not in reasons:
                    reasons.append("witness_payload_mismatch")
                row["reasons"] = reasons
                row["clock_source"] = "witness_failed"
                row["admitted"] = False
                row["witness_v2_status"] = "missing_from_v2_report"
                row["witness_v2_verified"] = False
                row["witness_v2_seen_at"] = v2_report.get("witness_seen_at")
            out.append(row)
            continue
        consumed[key] = position + 1
        row["witness_v2_status"] = v2.get("witness_status")
        row["witness_v2_verified"] = bool(v2.get("witness_verified"))
        row["witness_v2_seen_at"] = v2.get("witness_seen_at")
        if v2.get("witness_verified"):
            reasons = [str(r) for r in (row.get("reasons") or []) if str(r) not in _WITNESS_REASONS]
            row["reasons"] = reasons
            row["clock_source"] = "witness_verified"
            row["witness_seen_at"] = v2.get("witness_seen_at")
            row["admitted"] = not reasons
        elif v2_attempted:
            reasons = [str(r) for r in (row.get("reasons") or [])]
            for extra in v2.get("reasons") or []:
                if str(extra) not in reasons:
                    reasons.append(str(extra))
            row["reasons"] = reasons
            row["clock_source"] = "witness_failed"
            row["admitted"] = False
        out.append(row)
    return out


# --- CLI (synthetic/demo store under /tmp, refuse-overwrite) ------------------------------


def _validate_temp_output(output: Path) -> Path:
    resolved = output.resolve()
    if resolved.exists():
        raise FileExistsError(f"refusing to overwrite verdict report: {resolved}")
    temp_roots = {
        Path(tempfile.gettempdir()).resolve(),
        Path("/tmp").resolve(),
        Path("/private/tmp").resolve(),
    }
    if not any(resolved.is_relative_to(root) for root in temp_roots):
        raise ValueError("verdict report output must be under a temp directory (/tmp)")
    for parent in Path(__file__).resolve().parents:
        if (parent / "pyproject.toml").is_file():
            if resolved.is_relative_to(parent):
                raise ValueError("verdict report output must be outside the repository (use /tmp)")
            break
    return resolved


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--receipts",
        type=Path,
        required=True,
        help='JSON list of cohort-shaped receipts (or {"receipts": [...]})',
    )
    parser.add_argument(
        "--witness-raw",
        type=Path,
        required=True,
        help="raw #540 witness envelope bytes for the game slot",
    )
    parser.add_argument(
        "--witness-public",
        type=Path,
        required=True,
        help="witness public key bytes supplied at setup",
    )
    parser.add_argument(
        "--output",
        type=Path,
        required=True,
        help="verdict report JSON under /tmp, must not exist",
    )
    args = parser.parse_args(argv)
    try:
        loaded = json.loads(Path(args.receipts).read_text(encoding="utf-8"))
        receipts = loaded["receipts"] if isinstance(loaded, Mapping) else loaded
        if not isinstance(receipts, list):
            raise ValueError("receipts JSON must be a list or an object with a receipts list")
        report = verify_correction_bundle(
            receipts,
            witness_raw=Path(args.witness_raw).read_bytes(),
            witness_public=Path(args.witness_public).read_bytes(),
        )
        resolved = _validate_temp_output(Path(args.output))
        resolved.parent.mkdir(parents=True, exist_ok=True)
        with resolved.open("x", encoding="utf-8") as handle:
            handle.write(json.dumps(report, indent=2, sort_keys=True) + "\n")
    except (ValueError, OSError, KeyError, TypeError) as exc:
        # Clean typed refusal (e.g. refuse-overwrite): no traceback, no partial file.
        print(f"witness-v2 verification refused: {exc}", file=sys.stderr)
        return 2
    print(
        json.dumps(
            {
                "status": "written",
                "output": str(resolved),
                "game_id": report["game_id"],
                "witness_verified_count": report["witness_verified_count"],
                "clock_source_counts": report["clock_source_counts"],
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
