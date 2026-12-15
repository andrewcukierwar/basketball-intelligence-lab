"""Synthetic tests for the #675 strict-rolling EI producer (no real data)."""

import csv
import hashlib
import json
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from bil.evaluation.m12_qualify import ei_refresh_config_id
from bil.models import ei_2027_live as live


def _fail_if_called(*_args: Any, **_kwargs: Any) -> Any:
    raise AssertionError("must not be called")


def test_production_mode_refuses_dirty_tree_before_any_work(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(live, "_repo_git", lambda _root: ("abc1234", False))
    monkeypatch.setattr(live, "_ei_config_and_parents", _fail_if_called)
    output_dir = tmp_path / "ei-live-v1" / "2026-12-08"
    with pytest.raises(live.LiveEIError, match="clean working tree"):
        live.produce_live_ei_origin(
            date(2026, 12, 8),
            raw=tmp_path,
            processed=tmp_path,
            crosswalk_dir=tmp_path,
            reconciled_dir=tmp_path,
            output_dir=output_dir,
        )
    assert not output_dir.exists()


def test_config_digest_drift_stops_before_loading_or_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(live, "_repo_git", lambda _root: ("abc1234", True))
    monkeypatch.setattr(
        live,
        "_ei_config_and_parents",
        lambda _processed: (
            {"window": "W2", "offense_ridge": 8000.0, "defense_ridge": 8000.0},
            {"spm_fit_id": "synthetic"},
            object(),
            "synthetic-spm-fit-sha",
        ),
    )
    monkeypatch.setattr(live, "load_season", _fail_if_called)
    output_dir = tmp_path / "ei-live-v1" / "2026-12-08"
    with pytest.raises(live.LiveEIError, match="STOP") as excinfo:
        live.produce_live_ei_origin(
            date(2026, 12, 8),
            raw=tmp_path,
            processed=tmp_path,
            crosswalk_dir=tmp_path,
            reconciled_dir=tmp_path,
            output_dir=output_dir,
            expected_config_id="0" * 64,
        )
    assert "drift" in str(excinfo.value)
    assert not output_dir.exists()


def test_refresh_config_digest_matches_ei_refresh_config_id() -> None:
    config = {"window": "W2", "offense_ridge": 8000.0, "defense_ridge": 8000.0}
    parents = {"spm_fit_id": "synthetic"}
    digest = live._refresh_config_digest(config, parents)
    expected = ei_refresh_config_id(
        [{"config": config, "parents": parents, "version": live.REFRESH_VERSION}]
    )
    assert digest == expected


def _synthetic_origin(tmp_path: Path) -> tuple[Path, str]:
    origin_dir = tmp_path / "2026-12-08" / "synthetic-artifact"
    origin_dir.mkdir(parents=True)
    ratings_path = origin_dir / "ratings.csv"
    with ratings_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=[
                "player_id",
                "as_of",
                "rating_offense",
                "rating_defense",
                "cold_offense",
                "cold_defense",
            ],
        )
        writer.writeheader()
        for player_id in (101, 202, 303):
            writer.writerow(
                {
                    "player_id": player_id,
                    "as_of": "2026-12-08",
                    "rating_offense": 1.5,
                    "rating_defense": -0.5,
                    "cold_offense": 0.0,
                    "cold_defense": 0.0,
                }
            )
    ratings_sha = hashlib.sha256(ratings_path.read_bytes()).hexdigest()
    manifest = {
        "config": {"window": "W2", "offense_ridge": 8000.0, "defense_ridge": 8000.0},
        "parents": {"spm_fit_id": "synthetic"},
        "version": "synthetic-v1",
        "artifact_id": "synthetic-artifact",
        "origin": "2026-12-08",
        "working_tree_clean": True,
        "outputs": {"ratings.csv": ratings_sha},
        "eligibility": {
            "cutoff": "2026-12-08",
            "window_last": "2026-12-07",
            "spm_origin": "synthetic@origin",
        },
        "source_resolution": {"mode": "strict_rolling"},
    }
    (origin_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return origin_dir, ei_refresh_config_id([manifest])


def test_verify_published_origin_loads_through_adapter_and_snapshot(tmp_path: Path) -> None:
    origin_dir, expected = _synthetic_origin(tmp_path)
    result = live.verify_published_origin(
        origin_dir, date(2026, 12, 8), expected_config_id=expected
    )
    assert result["season"] == 2026
    assert result["as_of"] == "2026-12-08"
    assert result["players"] == 3
    assert result["config_id"] == expected


def test_verify_published_origin_rejects_tampered_ratings(tmp_path: Path) -> None:
    origin_dir, expected = _synthetic_origin(tmp_path)
    ratings_path = origin_dir / "ratings.csv"
    ratings_path.write_text(ratings_path.read_text(encoding="utf-8") + "\n999,2026-12-08,0,0,0,0\n")
    with pytest.raises(ValueError, match="sha256"):
        live.verify_published_origin(origin_dir, date(2026, 12, 8), expected_config_id=expected)


def test_verify_published_origin_rejects_wrong_expected_config(tmp_path: Path) -> None:
    origin_dir, _expected = _synthetic_origin(tmp_path)
    with pytest.raises(ValueError, match="drift"):
        live.verify_published_origin(origin_dir, date(2026, 12, 8), expected_config_id="f" * 64)


def test_output_guard_refuses_code_tree_but_allows_data(tmp_path: Path) -> None:
    assert live._ensure_output_allowed(tmp_path / "out").is_absolute()
    with pytest.raises(live.LiveEIError, match="code tree"):
        live._ensure_output_allowed(live.REPO_ROOT / "tests" / "out")
    allowed = live._ensure_output_allowed(live.REPO_ROOT / "data" / "processed" / "out")
    assert allowed == (live.REPO_ROOT / "data" / "processed" / "out").resolve()
