"""Synthetic unit tests for #226 frozen EPM candidate manifest and parity verifier."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from bil.data.pilot_sources import sha256_file
from bil.models.epm_candidate_validate import _check_parity, _team_parity, validate_candidate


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


@pytest.mark.parametrize("a,b", [(float("nan"), 0.0), (0.0, float("inf"))])
def test_check_parity_refuses_nonfinite_metrics(a: float, b: float) -> None:
    with pytest.raises(ValueError, match="parity gap"):
        _check_parity(a, b, 1e-4, "rmse")


@pytest.mark.parametrize(
    "delta,game,week,passes",
    [
        (0.05, [-0.02, 0.09], [0.0, 0.1], True),
        (-0.1, [-0.2, -0.03], [-0.2, -0.02], True),
        (0.03, [0.01, 0.06], [-0.01, 0.08], False),
        (0.03, [-0.01, 0.08], [0.01, 0.06], False),
        (0.051, [-0.02, 0.09], [-0.04, 0.1], False),
    ],
)
def test_team_parity_requires_both_cluster_intervals(
    delta: float, game: list[float], week: list[float], passes: bool
) -> None:
    assert _team_parity({"delta": delta, "ci95_game": game, "ci95_week": week}, 0.05) is passes


def test_team_parity_refuses_nonfinite_interval() -> None:
    result = {"delta": 0.01, "ci95_game": [-0.04, 0.06], "ci95_week": [0, float("nan")]}
    with pytest.raises(ValueError, match="invalid paired"):
        _team_parity(result, 0.05)
