"""xPM validation summary (#355): aggregates only, key models, freeze binding."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from bil.data.pilot_sources import sha256_file
from bil.models.xpm import report, validation

pytestmark = pytest.mark.skipif(
    not validation.FREEZE.exists(), reason="needs a source checkout (editable install)"
)


def _write(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload))


def _pair(owner: str, ref: str) -> dict[str, Any]:
    return {f"{owner}_minus_{ref}": {"delta": -1.0}}


def _run(tmp_path: Path, freeze_sha: str) -> tuple[Path, Path]:
    run = tmp_path / "run"
    freeze = tmp_path / "freeze.json"
    plain = {"2022": {"weights": {"R_O": 0.5}, "h": 2.4, "b_hat": -2.0, "ridge_lambda": 0.0}}
    arm = {
        "gamma_load": 0.0,
        "gamma_load_unconstrained": -1.0,
        "gamma_cos": 27.0,
        "gamma_cos_unconstrained": 27.0,
        "gamma_games": 5,
        "plain_parents": {"gamma_cos": 29.0},
        "ahead": {"kappa": 0.0, "plain": plain, "ridge": None},
        "inseason": {"kappa": 100.0, "plain": plain, "ridge": plain},
    }
    _write(
        freeze,
        {
            "arms": ["xpm"],
            "game_variants": {"overlap-off": "xpm-overlap-off"},
            "omitted_arms": {"arms": ["gt-weight", "foul-wide"]},
            "selected_parameters": {"prior_alpha": 1.0},
            "arm_parameters": {"xpm": arm},
            "stability_flagged": True,
        },
    )
    _write(
        run / "native" / "native.json",
        {
            "freeze_sha256": freeze_sha,
            "git_commit": "abc",
            "luck_drift": {"2023": {"w25": 0.04}},
            "results": {"gold": {"possession": {"all": {"mse": {"xpm": 1.23456789}}}}},
            "coverage": {},
            "runtime_seconds": 1.0,
            "peak_memory_mib": 2.0,
        },
    )
    paired = {**_pair("xpm", "hca"), **_pair("xpm", "other")}
    scored = {
        "mse": {"xpm": 1.0, "secret_model": 2.0},
        "paired": paired,
        "segments": {"rookie": {"possessions": 3, "mse": {"xpm": 1.0}, "paired": paired}},
    }
    games = {"arms": {"xpm": {"log_loss": 0.6}, "secret_model": {}}, "paired": paired}
    cohort = {
        "exposure": "previously_inspected",
        "possessions": {"context_matched": scored, "context_free": scored},
        "games": {"projected": games, "actual": games},
    }
    pair = {"total": {"pearson": 0.5}, "offense": {"pearson": 0.4}, "defense": {"pearson": 0.3}}
    diagnostics = {
        "2023": {
            "next_season_rapm": {
                "players": 10,
                "pairs": {
                    "xpm__independent_rapm": pair,
                    "unrelated__independent_rapm": pair,
                },
            },
            "year_to_year": {
                "xpm": {"players": 9, "pairs": {"current__previous": pair}},
                "unrelated": {"players": 9, "pairs": {"current__previous": pair}},
            },
        }
    }
    _write(
        run / "shared" / "benchmark.json",
        {"cohorts": {"gold": cohort}, "player_diagnostics": diagnostics},
    )
    _write(run / "shared" / "manifest.json", {"runtime_seconds": 3.0})
    return run, freeze


def test_summarize_keeps_aggregates_and_key_models(tmp_path: Path) -> None:
    run, freeze = _run(tmp_path, "")
    digest = sha256_file(freeze)
    native = json.loads((run / "native" / "native.json").read_text())
    native["freeze_sha256"] = digest
    (run / "native" / "native.json").write_text(json.dumps(native))
    out = report.summarize(run, freeze)
    assert out["omitted_arms"] == ["gt-weight", "foul-wide"]
    assert out["arms"] == ["xpm"] and out["version"] is None
    assert out["substitution_arms"] == [] and out["b2b_matched"] == {}
    assert "context_calibrated" not in out["shared"]["cohorts"]["gold"]["possessions"]
    assert out["native"]["results"]["gold"]["possession"]["all"]["mse"]["xpm"] == 1.234568
    cohort = out["shared"]["cohorts"]["gold"]
    assert "secret_model" not in cohort["possessions"]["context_matched"]["mse"]
    assert list(cohort["possessions"]["context_matched"]["paired"]) == ["xpm_minus_hca"]
    assert "paired" not in cohort["possessions"]["context_free"]
    assert cohort["possessions"]["context_matched"]["segments"]["rookie"]["possessions"] == 3
    assert "secret_model" not in cohort["games"]["projected"]["arms"]
    assert out["shared"]["next_season_rapm"]["2023"]["pearson"] == {
        "xpm": {"total": 0.5, "offense": 0.4, "defense": 0.3}
    }
    assert out["shared"]["year_to_year"]["2023"]["xpm"]["total"] == 0.5
    assert "unrelated" not in out["shared"]["year_to_year"]["2023"]
    final = out["frozen_parameters"]["xpm"]["inseason"]["ridge"]
    assert final["b_hat"] == -2.0 and out["frozen_parameters"]["xpm"]["ahead"]["kappa"] == 0.0
    assert out["luck_drift_per_100"] == {"2023": {"w25": 0.04}}


def test_summarize_rejects_other_freeze(tmp_path: Path) -> None:
    run, freeze = _run(tmp_path, "0" * 64)
    with pytest.raises(ValueError, match="freeze"):
        report.summarize(run, freeze)


def test_summarize_reports_v2_calibrated_view_and_substitutions(tmp_path: Path) -> None:
    run, freeze = _run(tmp_path, "")
    record = json.loads(freeze.read_text())
    record["version"] = "xpm-freeze-v2"
    record["substitution_arms"] = {"arms": ["gt-weight", "foul-wide"], "rule": "frozen stack"}
    record["b2b_matched"] = {"pairs": {"xpm_vs_lebron+b2b": ["xpm", "lebron+b2b"]}}
    freeze.write_text(json.dumps(record))
    bench_path = run / "shared" / "benchmark.json"
    bench = json.loads(bench_path.read_text())
    possessions = bench["cohorts"]["gold"]["possessions"]
    possessions["context_calibrated"] = possessions["context_matched"]
    bench_path.write_text(json.dumps(bench))
    native = json.loads((run / "native" / "native.json").read_text())
    native["freeze_sha256"] = sha256_file(freeze)
    (run / "native" / "native.json").write_text(json.dumps(native))
    out = report.summarize(run, freeze)
    assert out["version"] == "xpm-freeze-v2"
    assert out["substitution_arms"] == ["gt-weight", "foul-wide"]
    assert out["b2b_matched"] == {"xpm_vs_lebron+b2b": ["xpm", "lebron+b2b"]}
    calibrated = out["shared"]["cohorts"]["gold"]["possessions"]["context_calibrated"]
    assert list(calibrated["paired"]) == ["xpm_minus_hca"]
    assert "secret_model" not in calibrated["mse"]
