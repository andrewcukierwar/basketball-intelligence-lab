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
        modern_receipts.score(tmp_path, tmp_path, sha256(payload).hexdigest(), 2018)


def test_unregistered_fit_origin_refuses_before_opening_archives(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="unregistered modern origin"):
        modern_receipts.audit(tmp_path, 2025, tmp_path)
