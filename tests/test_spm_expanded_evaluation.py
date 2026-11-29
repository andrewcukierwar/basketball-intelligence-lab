from pathlib import Path

import pytest

from bil.models import spm_expanded_ei, spm_expanded_k0


def test_unpinned_ei_forecast_refuses_before_loading_rows(tmp_path: Path, monkeypatch) -> None:
    (tmp_path / "manifest.json").write_text("{}")
    monkeypatch.setattr(spm_expanded_ei, "verify_protocol", lambda *_: {})
    monkeypatch.setattr(spm_expanded_ei, "_metadata", lambda *_: pytest.fail("opened scoring rows"))
    with pytest.raises(ValueError, match="unexpected input digest"):
        spm_expanded_ei.score(tmp_path, tmp_path, "unverified", "protocol")


def test_partial_k0_origin_pins_refuse_before_loading_targets(tmp_path: Path, monkeypatch) -> None:
    pin = tmp_path / "pins.json"
    pin.write_text("{}")
    monkeypatch.setattr(spm_expanded_k0, "verify_protocol", lambda *_: {})
    monkeypatch.setattr(spm_expanded_k0, "checked_file", lambda path, _digest: path)
    monkeypatch.setattr(
        spm_expanded_k0, "target_inputs", lambda *_: pytest.fail("opened K0 targets")
    )
    with pytest.raises(ValueError, match="all five"):
        spm_expanded_k0.run(tmp_path, tmp_path, pin, "pin", "protocol", "raw")
