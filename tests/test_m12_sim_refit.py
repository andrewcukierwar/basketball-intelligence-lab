from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from bil.evaluation import m12_sim_refit as sr
from bil.evaluation.sub13_development import digest


def test_constants_come_from_the_two_seasons_before(tmp_path: Path) -> None:
    assert all(max(sr.before(s)) < s for s in sr.SEASONS)
    assert sr.before(2024) == (2022, 2023)
    inputs, saved = tmp_path / "inputs", tmp_path / "k.json"
    inputs.write_text("x")
    record = {
        "inputs_sha256": digest(inputs), "seasons": [2022, 2023],
        "constants": {"anchored": {"revert": 0.3}},
    }  # fmt: skip
    saved.write_text(json.dumps(record))
    assert sr.constants(saved, inputs, sr.before(2024)).revert == 0.3
    with pytest.raises(ValueError, match="other inputs or seasons"):
        sr.constants(saved, inputs, sr.before(2025))


def test_switch_needs_the_correlation_and_no_harm() -> None:
    def checks(corr: bool, other: bool) -> dict[str, dict[str, bool]]:
        return {
            "fixed": {"home_away_correlation": False, "ranges": True},
            "refit": {"home_away_correlation": corr, "ranges": other},
        }

    fine: dict[str, Any] = {g: {"ci95": [-0.1, 0.1]} for g in sr.GUARDS}
    assert sr.switch(checks(True, True), fine)
    assert not sr.switch(checks(False, True), fine)
    assert not sr.switch(checks(True, False), fine)
    assert not sr.switch(checks(True, True), {**fine, "margin": {"ci95": [0.01, 0.1]}})
