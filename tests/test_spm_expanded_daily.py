from pathlib import Path

import pytest

from bil.models import spm_expanded_daily


def test_daily_score_refuses_unpinned_forecast_before_inputs(tmp_path: Path, monkeypatch):
    (tmp_path / "manifest.json").write_text("{}")
    monkeypatch.setattr(spm_expanded_daily, "verify_protocol", lambda *_: {})
    monkeypatch.setattr(
        spm_expanded_daily, "_references", lambda *_: pytest.fail("opened scoring inputs")
    )
    with pytest.raises(ValueError, match="unexpected input digest"):
        spm_expanded_daily.score(tmp_path, tmp_path, "unverified", "protocol")
