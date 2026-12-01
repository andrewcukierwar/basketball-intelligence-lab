"""Synthetic unit tests for #227 post-freeze EPM diagnostics and ADR-0001 manifest guard."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from bil.models.epm_external_diagnostics import (
    _age_band,
    _bootstrap_player_ci,
    _fga_band,
    run_external_diagnostics,
)


def test_band_helpers_handle_missing_and_boundaries() -> None:
    assert _age_band(None) == "missing_age"
    assert _age_band(float("nan")) == "missing_age"
    assert _age_band(21.5) == "lt_23"
    assert _age_band(25.0) == "23_to_27"
    assert _age_band(29.0) == "27_to_31"
    assert _age_band(33.0) == "ge_31"

    assert _fga_band(None) == "missing"
    assert _fga_band(float("nan")) == "missing"
    assert _fga_band(6.5) == "lt_8"
    assert _fga_band(12.0) == "8_to_16"
    assert _fga_band(18.5) == "ge_16"


def test_bootstrap_player_ci_is_deterministic_with_seed_227() -> None:
    rng = np.random.default_rng(1)
    n = 40
    pids = np.arange(1, n + 1, dtype=np.int64)
    epm = rng.normal(size=(n, 3))
    ei = epm + 0.3 * rng.normal(size=(n, 3))
    prior = epm + 0.6 * rng.normal(size=(n, 3))
    first = _bootstrap_player_ci(pids, ei, prior, epm)
    second = _bootstrap_player_ci(pids, ei, prior, epm)
    assert first == second
    assert first["draws"] == 2000
    assert first["seed"] == 227


def test_run_external_diagnostics_refuses_tampered_candidate_manifest(tmp_path: Path) -> None:
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"candidate_id": "ei-v1-daily-r1pp-frozen"}), encoding="utf-8")
    with pytest.raises(ValueError):
        run_external_diagnostics(tmp_path, tmp_path / "out.json", manifest, "0" * 64)
