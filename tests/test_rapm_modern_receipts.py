import json
from hashlib import sha256
from pathlib import Path

import pytest

from bil.models.rapm import modern_receipts


def test_wrong_origin_receipt_does_not_open_outcomes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    protocol = {"head_commit": "scorer"}
    payload = json.dumps({"origin": 2019, "protocol": protocol}).encode()
    (tmp_path / "receipt.json").write_bytes(payload)
    monkeypatch.setattr(modern_receipts, "verify_protocol", lambda *_: protocol)
    monkeypatch.setattr(
        modern_receipts, "_view", lambda *_, **__: pytest.fail("outcome view opened")
    )
    with pytest.raises(ValueError, match="another origin"):
        modern_receipts.score(
            tmp_path, tmp_path, sha256(payload).hexdigest(), tmp_path / "audit.json", "", 2018
        )


def test_unregistered_fit_origin_refuses_before_opening_archives(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="unregistered modern origin"):
        modern_receipts.audit(tmp_path, 2025, tmp_path)


def test_missing_fit_attestation_does_not_open_outcomes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    protocol = {"head_commit": "scorer"}
    payload = json.dumps({"origin": 2018, "protocol": protocol}).encode()
    (tmp_path / "receipt.json").write_bytes(payload)
    fit_audit = tmp_path / "audit.json"
    audit = b'{"origin": 2018, "arms": {"matched_5": {"labels": ["pinned"]}}}'
    fit_audit.write_bytes(audit)
    monkeypatch.setattr(modern_receipts, "verify_protocol", lambda *_: protocol)
    monkeypatch.setattr(
        modern_receipts, "_view", lambda *_, **__: pytest.fail("outcome view opened")
    )
    with pytest.raises(ValueError, match="differs from the pinned fit audit"):
        modern_receipts.score(
            tmp_path,
            tmp_path,
            sha256(payload).hexdigest(),
            fit_audit,
            sha256(audit).hexdigest(),
            2018,
        )


def test_incomplete_pooled_receipts_do_not_open_outcomes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        modern_receipts, "_scoring_inputs", lambda *_, **__: pytest.fail("outcome view opened")
    )
    with pytest.raises(ValueError, match="one forecast and fit audit pin"):
        modern_receipts.pooled_score(tmp_path, tmp_path, ["known"], ["known"] * 4)
