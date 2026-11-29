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


def test_regular_spm_rejects_a_foreign_baseline_opening_before_k0(tmp_path, monkeypatch):
    import json

    candidate = {"protocol": {}, "origins": {"2018": {"opening_day": "2019-10-22"}}}
    (tmp_path / "manifest.json").write_text(json.dumps(candidate))
    monkeypatch.setattr(regular_spm, "verify_protocol", lambda *_: {})
    monkeypatch.setattr(regular_spm, "checked_file", lambda path, digest: path)
    monkeypatch.setattr(
        regular_spm,
        "fit_inputs",
        lambda *_: {2018: {"opening_day": "2019-10-23", "opening_year": 2019}},
    )
    monkeypatch.setattr(
        regular_spm,
        "_registration",
        lambda *_: {"seasons": [{"year": 2019, "first_played_date": "2019-10-22"}]},
    )
    monkeypatch.setattr(regular_spm, "target_inputs", lambda *_: pytest.fail("opened a K0 target"))
    with pytest.raises(ValueError, match="opening date"):
        regular_spm.score(tmp_path, tmp_path, "pin", tmp_path, tmp_path, "ref", "base", "protocol")
