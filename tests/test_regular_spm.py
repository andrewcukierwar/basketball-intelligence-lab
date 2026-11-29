from pathlib import Path

import pytest

from bil.models.rapm import regular_spm


def test_regular_spm_requires_pinned_opening_before_targets(tmp_path: Path, monkeypatch):
    (tmp_path / "manifest.json").write_text("{}")
    monkeypatch.setattr(regular_spm, "verify_protocol", lambda *_: {})
    monkeypatch.setattr(regular_spm, "target_inputs", lambda *_: pytest.fail("opened a K0 target"))
    with pytest.raises(ValueError, match="unexpected input digest"):
        regular_spm.score(
            tmp_path, tmp_path, "unverified", tmp_path, tmp_path, "ref", "base", "protocol"
        )
