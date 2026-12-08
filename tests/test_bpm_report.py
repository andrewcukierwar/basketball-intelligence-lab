from __future__ import annotations

import json
from pathlib import Path

import pytest

from bil.data.pilot_sources import sha256_file
from bil.models.bpm import report
from bil.models.bpm.validation import FREEZE

pytestmark = pytest.mark.skipif(
    not FREEZE.exists(), reason="needs a source checkout (editable install)"
)


def _write(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload))


def _run(tmp_path: Path, freeze_sha: str) -> tuple[Path, Path]:
    run = tmp_path / "run"
    _write(
        run / "native" / "native.json",
        {
            "freeze_sha256": freeze_sha,
            "git_commit": "abc",
            "results": {"gold": {"all": {"mse": {"bpm_bpm2": 1.23456789}}}},
            "stability": {},
            "coverage": {},
            "runtime_seconds": 1.0,
            "peak_memory_mib": 2.0,
        },
    )
    paired = {"bpm_bpm2_minus_hca": {"delta": -1.0}, "bpm_bpm2_minus_other": {"delta": 9.0}}
    scored = {"mse": {"bpm_bpm2": 1.0, "secret_model": 2.0}, "paired": paired}
    games = {"arms": {"bpm_bpm2": {"log_loss": 0.6}, "secret_model": {}}, "paired": paired}
    cohort = {
        "exposure": "previously_inspected",
        "possessions": {
            "context_matched": scored,
            "context_free": scored,
            "context_calibrated": {
                **scored,
                "decomposition": {"bpm_bpm2": {"bias_sq": 1.0}, "secret_model": {}},
            },
        },
        "games": {"projected": games, "actual": games},
    }
    rapm = {
        "next_season_rapm": {
            "pairs": {
                "bpm_bpm2__independent_rapm": {"total": {"pearson": 0.5}},
                "unrelated__independent_rapm": {"total": {"pearson": 0.9}},
            }
        }
    }
    _write(
        run / "shared" / "benchmark.json",
        {"cohorts": {"gold": cohort}, "player_diagnostics": {"2023": rapm}},
    )
    _write(run / "shared" / "manifest.json", {"runtime_seconds": 3.0})
    record = tmp_path / "rating.json"
    _write(record, {"raw_mean_drift": {"range": 2.3681}})
    return run, record


def test_summarize_keeps_aggregates_and_key_models(tmp_path: Path) -> None:
    run, record = _run(tmp_path, sha256_file(FREEZE))
    out = report.summarize(run, record)
    assert out["raw_mean_drift_per_100"] == {"range": 2.3681}
    assert out["native"]["results"]["gold"]["all"]["mse"]["bpm_bpm2"] == 1.2346
    cohort = out["shared"]["cohorts"]["gold"]
    assert "secret_model" not in cohort["possessions"]["context_matched"]["mse"]
    assert list(cohort["possessions"]["context_matched"]["paired"]) == ["bpm_bpm2_minus_hca"]
    assert "context_matched" in cohort["possessions"]
    assert "paired" not in cohort["possessions"]["context_free"]
    calibrated = cohort["possessions"]["context_calibrated"]
    assert calibrated["decomposition"] == {"bpm_bpm2": {"bias_sq": 1.0}}
    assert "paired" not in calibrated
    assert "secret_model" not in cohort["games"]["actual"]["arms"]
    assert out["shared"]["next_season_rapm_pearson"] == {"2023": {"bpm_bpm2": 0.5}}


def test_summarize_rejects_other_freeze(tmp_path: Path) -> None:
    run, record = _run(tmp_path, "0" * 64)
    with pytest.raises(ValueError, match="freeze"):
        report.summarize(run, record)
