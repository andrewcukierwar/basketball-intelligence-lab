"""Guards for the #490 regular-season continuous loader.

Synthetic tmp fixtures only: tiny derived artifacts plus a monkeypatched
``_load_registered_season`` (the full ``check_build``/pilot fixture is B1's real-data
job). The assert logic under test -- regular-only artifacts, count drift, pinned
registration digest, record thresholds -- runs for real.
"""

from __future__ import annotations

import json
from hashlib import sha256
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pytest

from bil.models.rapm import continuous_inputs, expanded_inputs
from bil.models.rapm.continuous_inputs import (
    _check_record,
    _derived_build_id,
    load_inputs,
    reference_close,
    target_seasons,
)
from bil.models.rapm.multiseason import SeasonLoad, SeasonPin


def _write_parquet(path: Path, query: str) -> None:
    with duckdb.connect() as connection:
        connection.sql(query).write_parquet(str(path))


def _derived_fixture(
    tmp_path: Path, *, playoff: bool = False, playoff_game_recon: bool = False
) -> tuple[Path, dict[str, Any]]:
    """Tiny derived row set under tmp data root; returns (rows_dir, manifest)."""
    rows = tmp_path / "data" / "processed" / "2003-04" / "issue-490-rows-v1"
    rows.mkdir(parents=True)
    extra = ", ('playoffs', '0040300001', 3)" if playoff else ""
    tables: dict[str, tuple[str, int]] = {
        "model_row.parquet": (
            "select * from (values ('regular', '0020300001', 1), ('regular', '0020300001', 2)"
            f"{extra}) t(season_type, game_id, possession_seq)",
            3 if playoff else 2,
        ),
        "possession_disposition.parquet": (
            "select * from (values ('regular', 'accepted'), ('regular', 'accepted'),"
            " ('regular', 'unresolved')) t(season_type, pilot_status)",
            3,
        ),
        "game_reconciliation.parquet": (
            "select * from (values ('regular', '0020300001', true)"
            + (", ('playoffs', '0040300001', true)" if playoff_game_recon else "")
            + ") t(season_type, game_id, accepted)",
            2 if playoff_game_recon else 1,
        ),
        "score_reconciliation.parquet": (
            "select * from (values ('regular', '0020300001')) t(season_type, game_id)",
            1,
        ),
    }
    artifacts: list[dict[str, Any]] = []
    for name, (query, count) in tables.items():
        _write_parquet(rows / name, query)
        artifacts.append(
            {
                "filename": name,
                "sha256": continuous_inputs.sha256_file(rows / name),
                "size_bytes": (rows / name).stat().st_size,
                "row_count": count,
            }
        )
    manifest: dict[str, Any] = {
        "cohort": "regular_season_continuous",
        "issue": 490,
        "variant": "canonical",
        "label": "2003-04",
        "season_start_year": 2003,
        "season_types": ["regular"],
        "source_row_set": "issue-162-rows-v1",
        "source_manifest_sha256": "a" * 64,
        "source_build_id": "b" * 64,
        "pilot_build": "issue-53-two-rules-v1",
        "pilot_manifest_sha256": "c" * 64,
        "evidence_tier": "retrospective_capture_bound",
        "output_artifacts": artifacts,
        "row_counts": {name.removesuffix(".parquet"): count for name, (_, count) in tables.items()},
    }
    manifest["build_id"] = _derived_build_id(manifest)
    continuous_inputs.write_json(rows / "manifest.json", manifest)
    return rows, manifest


def _record(row_manifest_sha: str) -> dict[str, Any]:
    return {
        "label": "2003-04",
        "year": 2003,
        "season_types": ["regular"],
        "history_only": False,
        "row_set": "issue-490-rows-v1",
        "row_manifest_sha256": row_manifest_sha,
        "regular_usable_rows": 2,
        "usable_rows": 2,
        "coverage": {
            "regular": {
                "accepted_games": 100,
                "expected_games": 100,
                "rows": 2,
                "usable_rows": 2,
            }
        },
        "playoff_exclusion": {"expected_games": 82, "accepted_games": 0},
        "hard_checks": 26,
        "hard_check_results": {f"check_{i}": 0 for i in range(26)},
        "regular_diagnostics": {
            "unresolved_possessions": 0,
            "possessions": 1000,
            "unresolved_share": 0.0001,
            "derived_unresolved_possessions": 0,
            "derived_possessions": 1000,
        },
    }


def _synthetic_load(types: list[str]) -> SeasonLoad:
    return SeasonLoad(
        2003,
        SeasonPin("2003-04", "r", "issue-53-two-rules-v1", "p", "issue-490-rows-v1"),
        {},
        {},
        {},
        {"regular": {}},
        {
            "game_id": np.array(["0020300001"] * len(types)),
            "season_type": np.array(types),
        },
        set(),
    )


def _registration(tmp_path: Path, record: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> Path:
    reference = tmp_path / "reference.json"
    reference.write_text(
        json.dumps({"nested_cohorts": {"expanded_15": {"seasons": [2003]}}}), encoding="utf-8"
    )
    document = {
        "reference": {
            "registration": str(reference),
            "registration_sha256": "x" * 64,
            "cohort": "expanded_15",
        },
        "nested_cohorts": {
            "regular_18_continuous": {
                "seasons": [2003, 2011, 2013],
                "rows": 2,
                "adds": [2003, 2011, 2013],
                "added_regular_rows": 2,
            },
            "regular_season_continuous": {
                "seasons": [2002, 2003, 2011, 2013],
                "rows": 2,
                "adds": [2002, 2003, 2011, 2013],
                "added_regular_rows": 2,
            },
        },
        "seasons": [record],
    }
    path = tmp_path / "registration.json"
    payload = json.dumps(document, sort_keys=True).encode()
    path.write_bytes(payload)
    monkeypatch.setattr(continuous_inputs, "REGISTRATION_SHA256", sha256(payload).hexdigest())
    monkeypatch.setattr(expanded_inputs, "load_inputs", lambda *_a, **_k: ())
    return path


def _setup(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    playoff: bool = False,
    playoff_game_recon: bool = False,
) -> tuple[Path, Path]:
    rows, _manifest = _derived_fixture(
        tmp_path, playoff=playoff, playoff_game_recon=playoff_game_recon
    )
    record = _record(continuous_inputs.sha256_file(rows / "manifest.json"))
    return tmp_path / "data", _registration(tmp_path, record, monkeypatch)


def test_load_inputs_happy_path_tiny_fixture(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_root, registration = _setup(tmp_path, monkeypatch)
    calls: list[int] = []

    def fake_load(_data: Path, _temp: Path, record: dict[str, Any]) -> SeasonLoad:
        calls.append(int(record["year"]))
        return _synthetic_load(["regular", "regular"])

    monkeypatch.setattr(continuous_inputs, "_load_registered_season", fake_load)
    loads = load_inputs(
        data_root, "regular_18_continuous", tmp_path, closes_season=2003, registration=registration
    )
    assert calls == [2003]
    assert [item.season for item in loads] == [2003]
    assert loads[0].data["season_type"].tolist() == ["regular", "regular"]
    assert loads[0].coverage["playoffs"] == {"excluded": "ADR-0045 regular-season-only (#490)"}


def test_loader_refuses_playoff_rows_in_artifact(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_root, registration = _setup(tmp_path, monkeypatch, playoff=True)
    called = False

    def fake_load(_data: Path, _temp: Path, _record: dict[str, Any]) -> SeasonLoad:
        nonlocal called
        called = True
        return _synthetic_load(["regular", "regular"])

    monkeypatch.setattr(continuous_inputs, "_load_registered_season", fake_load)
    with pytest.raises(ValueError, match="regular-season rows only"):
        load_inputs(
            data_root,
            "regular_18_continuous",
            tmp_path,
            closes_season=2003,
            registration=registration,
        )
    assert not called


def test_loader_refuses_playoff_rows_in_loaded_data(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_root, registration = _setup(tmp_path, monkeypatch)
    monkeypatch.setattr(
        continuous_inputs,
        "_load_registered_season",
        lambda *_a: _synthetic_load(["regular", "playoffs"]),
    )
    with pytest.raises(ValueError, match="regular-season only"):
        load_inputs(
            data_root,
            "regular_18_continuous",
            tmp_path,
            closes_season=2003,
            registration=registration,
        )


def test_loader_refuses_count_drift(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data_root, registration = _setup(tmp_path, monkeypatch)
    monkeypatch.setattr(
        continuous_inputs,
        "_load_registered_season",
        lambda *_a: _synthetic_load(["regular", "regular", "regular"]),
    )
    with pytest.raises(ValueError, match="row count differs"):
        load_inputs(
            data_root,
            "regular_18_continuous",
            tmp_path,
            closes_season=2003,
            registration=registration,
        )


def test_registration_sha_mismatch_and_sentinel_refuse(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = tmp_path / "registration.json"
    fake.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(continuous_inputs, "REGISTRATION_SHA256", "0" * 64)
    with pytest.raises(ValueError, match="pinned digest"):
        load_inputs(tmp_path, "regular_18_continuous", tmp_path, registration=fake)
    monkeypatch.setattr(continuous_inputs, "REGISTRATION_SHA256", "RUN_REGISTER_TO_PIN")
    with pytest.raises(ValueError, match="RUN_REGISTER_TO_PIN"):
        load_inputs(tmp_path, "regular_18_continuous", tmp_path, registration=fake)
    with pytest.raises(ValueError, match="unregistered continuous"):
        load_inputs(tmp_path, "expanded_15", tmp_path, registration=fake)


def test_check_record_thresholds() -> None:
    _check_record(_record("x"))
    bad = _record("x")
    bad["coverage"]["playoffs"] = {"accepted_games": 1, "expected_games": 1}
    with pytest.raises(ValueError, match="only 'regular'"):
        _check_record(bad)
    bad = _record("x")
    bad["coverage"]["regular"]["accepted_games"] = 96
    with pytest.raises(ValueError, match="below 0.97"):
        _check_record(bad)
    bad = _record("x")
    bad["regular_diagnostics"]["unresolved_share"] = 0.002
    with pytest.raises(ValueError, match="unresolved"):
        _check_record(bad)
    bad = _record("x")
    bad["hard_check_results"] = {"some_check": 1}
    with pytest.raises(ValueError, match="hard checks"):
        _check_record(bad)
    # #499: empty/partial hard-check sets must not pass vacuously.
    bad = _record("x")
    bad["hard_check_results"] = {}
    bad["hard_checks"] = 0
    with pytest.raises(ValueError, match="hard checks"):
        _check_record(bad)
    bad = _record("x")
    bad["hard_check_results"] = {f"check_{i}": 0 for i in range(25)}
    bad["hard_checks"] = 25
    with pytest.raises(ValueError, match="hard checks"):
        _check_record(bad)
    # #499: derived unresolved counts must equal pilot counts.
    bad = _record("x")
    bad["regular_diagnostics"]["derived_unresolved_possessions"] = 1
    with pytest.raises(ValueError, match="derived unresolved counts"):
        _check_record(bad)
    bad = _record("x")
    del bad["regular_diagnostics"]["derived_possessions"]
    with pytest.raises(ValueError, match="derived unresolved counts|lack pilot/derived"):
        _check_record(bad)
    # #499: history_only must be an explicit bool matching HISTORY_ONLY.
    bad = _record("x")
    bad["history_only"] = True
    with pytest.raises(ValueError, match="history_only"):
        _check_record(bad)
    bad = _record("x")
    bad["year"] = 2002
    with pytest.raises(ValueError, match="history_only"):
        _check_record(bad)
    bad = _record("x")
    del bad["history_only"]
    with pytest.raises(ValueError, match="history_only"):
        _check_record(bad)


def test_derived_build_id_recipe() -> None:
    manifest: dict[str, Any] = {
        "cohort": "regular_season_continuous",
        "label": "2003-04",
        "season_types": ["regular"],
        "source_manifest_sha256": "a" * 64,
        "pilot_manifest_sha256": "b" * 64,
        "output_artifacts": [
            {"filename": "model_row.parquet", "sha256": "c" * 64, "size_bytes": 3, "row_count": 2}
        ],
        "build_id": "ignored",
    }
    identity = {
        key: manifest[key]
        for key in (
            "cohort",
            "label",
            "season_types",
            "source_manifest_sha256",
            "pilot_manifest_sha256",
            "output_artifacts",
        )
    }
    expected = sha256(
        json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    assert _derived_build_id(manifest) == expected


def test_register_refuses_overwrite(tmp_path: Path) -> None:
    output = tmp_path / "registration.json"
    output.write_text("{}", encoding="utf-8")
    with pytest.raises(FileExistsError):
        continuous_inputs.register(tmp_path / "data", output)


def test_season_record_recomputes_on_derived_set(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Register path on tiny derived artifacts; check_build/load_season monkeypatched."""
    from types import SimpleNamespace

    data_root = tmp_path / "data"
    processed = data_root / "processed" / "2003-04"
    pilot = processed / "pilot-build"
    rows = processed / "issue-490-rows-v1"
    snap = data_root / "raw" / "2003-04" / "snap-v1"
    for directory in (pilot, rows, snap):
        directory.mkdir(parents=True)
    _write_parquet(
        snap / "player_game_logs.parquet",
        "select * from (values (20300001, 30.0)) t(game_id, min)",
    )
    _write_parquet(snap / "team_game_logs.parquet", "select 1 as game_id")
    (snap / "snapshot.json").write_text("{}", encoding="utf-8")
    snap_sha = continuous_inputs.sha256_file(snap / "snapshot.json")
    continuous_inputs.write_json(pilot / "manifest.json", {"source_snapshot_sha256": snap_sha})
    _write_parquet(
        pilot / "possession.parquet",
        "select * from (values ('0020300001', 'accepted'), ('0020300001', 'accepted'),"
        " ('0040300001', 'accepted')) t(game_id, status)",
    )
    _write_parquet(
        pilot / "game.parquet",
        "select * from (values ('0020300001', 'regular'), ('0040300001', 'playoffs'))"
        " t(game_id, season_type)",
    )
    _write_parquet(
        rows / "model_row.parquet",
        "select * from (values ('regular', [1, 2, 3, 4, 5], [6, 7, 8, 9, 10]),"
        " ('regular', [1, 2, 3, 4, 5], [6, 7, 8, 9, 10]))"
        " t(season_type, offense_player_ids, defense_player_ids)",
    )
    _write_parquet(
        rows / "possession_disposition.parquet",
        "select * from (values ('regular', 'accepted'), ('regular', 'accepted'))"
        " t(season_type, pilot_status)",
    )
    _write_parquet(
        rows / "game_reconciliation.parquet",
        "select * from (values ('0020300001', 'regular', true, 2, date '2003-10-28',"
        " '1610612748', '1610612749', null))"
        " t(game_id, season_type, accepted, eligible, game_date, home_team_id,"
        " away_team_id, quarantine_reason)",
    )
    _write_parquet(rows / "score_reconciliation.parquet", "select 'regular' as season_type")
    counts = {
        "model_row.parquet": 2,
        "possession_disposition.parquet": 2,
        "game_reconciliation.parquet": 1,
        "score_reconciliation.parquet": 1,
    }
    manifest: dict[str, Any] = {
        "cohort": "regular_season_continuous",
        "issue": 490,
        "variant": "canonical",
        "label": "2003-04",
        "season_start_year": 2003,
        "season_types": ["regular"],
        "source_row_set": "issue-162-rows-v1",
        "source_manifest_sha256": "a" * 64,
        "source_build_id": "b" * 64,
        "pilot_build": "pilot-build",
        "pilot_manifest_sha256": continuous_inputs.sha256_file(pilot / "manifest.json"),
        "evidence_tier": "retrospective_capture_bound",
        "coverage": {
            "regular": {"expected_games": 1, "accepted_games": 1, "share": 1.0},
            "playoffs": {"expected_games": 1, "accepted_games": 0, "share": 0.0},
        },
        "excluded_playoffs": {"expected_games": 1, "accepted_games": 0, "reason": "test"},
        "output_artifacts": [
            {
                "filename": name,
                "sha256": continuous_inputs.sha256_file(rows / name),
                "size_bytes": (rows / name).stat().st_size,
                "row_count": count,
            }
            for name, count in counts.items()
        ],
        "row_counts": {name.removesuffix(".parquet"): n for name, n in counts.items()},
    }
    manifest["build_id"] = _derived_build_id(manifest)
    continuous_inputs.write_json(rows / "manifest.json", manifest)
    monkeypatch.setattr(
        continuous_inputs,
        "check_build",
        lambda *_a: {f"check_{i}": 0 for i in range(26)},
    )
    monkeypatch.setattr(continuous_inputs, "_excluded_control_keys", lambda *_a: [])
    fake_loaded = SimpleNamespace(
        audit={"audit": 0},
        coverage={"regular": {}},
        data={
            "game_id": np.array(["0020300001", "0020300001"]),
            "stream_revision": np.array([1, 1]),
            "possession_seq": np.array([1, 2]),
            "season_type": np.array(["regular", "regular"]),
        },
    )
    monkeypatch.setattr(continuous_inputs, "load_season", lambda *_a, **_k: fake_loaded)
    record = continuous_inputs._season_record(
        data_root, ("2003-04", 2003, "pilot-build", "issue-490-rows-v1", "snap-v1")
    )
    assert record["coverage"] == {
        "regular": {"accepted_games": 1, "expected_games": 1, "rows": 2, "usable_rows": 2}
    }
    assert record["playoff_exclusion"] == manifest["excluded_playoffs"]
    assert record["hard_checks"] == 26
    assert len(record["hard_check_results"]) == 26
    assert set(record["hard_check_results"].values()) == {0}
    assert record["timing_audit"] == {"audit": 0}
    assert record["control_conflicts_modeled"] == 0
    assert record["excluded_control_keys_sha256"] == sha256(b"").hexdigest()
    assert record["usable_rows"] == record["regular_usable_rows"] == 2
    assert record["close_cutoff_exclusive"] == "2003-10-29"
    assert record["regular_diagnostics"]["unresolved_share"] == 0.0
    assert record["regular_diagnostics"]["derived_unresolved_possessions"] == 0
    assert record["row_build_id"] == manifest["build_id"]


def test_constants_match_contract() -> None:
    assert continuous_inputs.SEASONS == (2002, 2003, 2011, 2013)
    assert continuous_inputs.HISTORY_ONLY == (2002,)
    assert continuous_inputs.COHORTS == {
        "regular_season_continuous": (2002, 2003, 2011, 2013),
        "regular_18_continuous": (2003, 2011, 2013),
    }
    assert [item[1] for item in continuous_inputs.ADDITIONS] == list(continuous_inputs.SEASONS)
    assert {item[3] for item in continuous_inputs.ADDITIONS} == {"issue-490-rows-v1"}
    assert [item[4] for item in continuous_inputs.ADDITIONS] == [
        "issue-105-v1",
        "batch4-v1",
        "issue-111-v1",
        "issue-98-v1",
    ]


def test_reference_close_and_target_seasons() -> None:
    years = [2004, 2005, 2006, 2007, 2008, 2009, 2010, 2014, 2015, 2016, 2018]
    assert reference_close(None, years) is None
    assert reference_close(2013, years) == 2010
    assert reference_close(2014, years) == 2014
    with pytest.raises(ValueError, match="no season closing"):
        reference_close(2003, years)
    load = _synthetic_load(["regular"])
    load.season = 2002
    assert target_seasons((load,)) == []
    load.season = 2003
    assert target_seasons((load,)) == [2003]


def test_registration_is_pinned_and_consistent() -> None:
    if continuous_inputs.REGISTRATION_SHA256 == "RUN_REGISTER_TO_PIN":
        pytest.skip("continuous registration not pinned yet (lead pins after first register)")
    path = Path(__file__).resolve().parents[1] / "docs/research/regular-season-continuous-v1.json"
    if not path.exists():
        pytest.skip("continuous registration file not generated yet")
    assert continuous_inputs.sha256_file(path) == continuous_inputs.REGISTRATION_SHA256
    manifest = json.loads(path.read_text(encoding="utf-8"))
    seasons = {record["year"]: record for record in manifest["seasons"]}
    assert set(seasons) == set(continuous_inputs.SEASONS)
    for name, years in continuous_inputs.COHORTS.items():
        nested = manifest["nested_cohorts"][name]
        total = sum(seasons[year]["regular_usable_rows"] for year in years)
        assert nested["adds"] == list(years)
        assert nested["added_regular_rows"] == total
        assert nested["seasons"] == list(years)
        assert nested["rows"] == total
    for record in seasons.values():
        assert set(record["coverage"]) == {"regular"}
        coverage = record["coverage"]["regular"]
        assert record["season_types"] == ["regular"]
        assert coverage["accepted_games"] >= 0.97 * coverage["expected_games"]
        assert record["regular_diagnostics"]["unresolved_share"] <= 0.001
        assert record["history_only"] == (record["year"] in continuous_inputs.HISTORY_ONLY)
        assert all(value == 0 for value in record["hard_check_results"].values())
        assert record["hard_checks"] == len(record["hard_check_results"])
        assert "playoff_exclusion" in record


def test_loader_refuses_playoff_rows_in_game_reconciliation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # #499: a playoff row in game_reconciliation (clean model_row) refuses pre-load.
    data_root, registration = _setup(tmp_path, monkeypatch, playoff_game_recon=True)
    called = False

    def fake_load(_data: Path, _temp: Path, _record: dict[str, Any]) -> SeasonLoad:
        nonlocal called
        called = True
        return _synthetic_load(["regular", "regular"])

    monkeypatch.setattr(continuous_inputs, "_load_registered_season", fake_load)
    with pytest.raises(ValueError, match="regular-season rows only"):
        load_inputs(
            data_root,
            "regular_18_continuous",
            tmp_path,
            closes_season=2003,
            registration=registration,
        )
    assert not called


def test_loader_refuses_tampered_derived_artifact(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # #499 AC4: a derived artifact modified after registration (manifest NOT updated)
    # must refuse at load on the digest check, before the season loader runs.
    data_root, registration = _setup(tmp_path, monkeypatch)
    rows = data_root / "processed" / "2003-04" / "issue-490-rows-v1"
    target = rows / "model_row.parquet"
    target.write_bytes(target.read_bytes() + b"tamper")
    called = False

    def fake_load(_data: Path, _temp: Path, _record: dict[str, Any]) -> SeasonLoad:
        nonlocal called
        called = True
        return _synthetic_load(["regular", "regular"])

    monkeypatch.setattr(continuous_inputs, "_load_registered_season", fake_load)
    with pytest.raises(ValueError, match="differs from its derived manifest digest"):
        load_inputs(
            data_root,
            "regular_18_continuous",
            tmp_path,
            closes_season=2003,
            registration=registration,
        )
    assert not called
