from pathlib import Path

import pytest

from bil.models.rapm import regular_validation


def test_adr_0045_score_refuses_unpinned_fit_before_loading_outcomes(tmp_path: Path, monkeypatch):
    (tmp_path / "manifest.json").write_text("{}")
    monkeypatch.setattr(regular_validation, "verify_protocol", lambda *_: {})
    monkeypatch.setattr(
        regular_validation, "_view", lambda *_, **__: pytest.fail("opened outcome view")
    )
    with pytest.raises(ValueError, match="unexpected input digest"):
        regular_validation.score_phase(
            tmp_path, "S2", tmp_path, "unverified", tmp_path, "forecast", "protocol"
        )
