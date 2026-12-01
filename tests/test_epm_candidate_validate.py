"""Synthetic unit tests for #226 frozen EPM candidate manifest and parity verifier."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from bil.data.pilot_sources import sha256_file
from bil.models.epm_candidate_validate import _check_parity, validate_candidate


def test_check_parity_enforces_tolerance() -> None:
    assert _check_parity(14.0908, 14.09085, 1e-4, "rmse") == pytest.approx(5e-5)
    with pytest.raises(ValueError, match="parity gap"):
        _check_parity(14.0908, 14.0920, 1e-4, "rmse")


def test_validate_candidate_refuses_tampered_manifest_pin(tmp_path: Path) -> None:
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"candidate_id": "ei-v1-daily-r1pp-frozen"}), encoding="utf-8")
    with pytest.raises(ValueError):
        validate_candidate(tmp_path, tmp_path / "out.json", manifest, "0" * 64)


def test_validate_candidate_refuses_wrong_candidate_id(tmp_path: Path) -> None:
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"candidate_id": "wrong-id"}), encoding="utf-8")
    pin = sha256_file(manifest)
    with pytest.raises(ValueError, match="unexpected candidate_id"):
        validate_candidate(tmp_path, tmp_path / "out.json", manifest, pin)
