"""Synthetic checks for the regular-season derivation (#490, ADR-0045)."""

from __future__ import annotations

import json
from collections.abc import Callable
from hashlib import sha256
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("duckdb")

import duckdb  # noqa: E402

from bil.data.pilot_sources import sha256_file  # noqa: E402
from bil.data.rapm_rows import OUTPUT_TABLES, PILOT_TABLES  # noqa: E402
from bil.data.regular_rows import derive_regular_rows, main  # noqa: E402

COMMIT = "a" * 40

MODEL_ROWS = [
    ("G0001", 1, "regular", 1, 2003),
    ("G0001", 1, "regular", 2, 2003),
    ("G0003", 1, "playoffs", 1, 2003),
]
DISPOSITION_ROWS = [
    ("G0001", 1, "regular", 1, 2003, "eligible"),
    ("G0001", 1, "regular", 2, 2003, "eligible"),
    ("G0001", 1, "regular", 3, 2003, "pilot_excluded"),
    ("G0003", 1, "playoffs", 1, 2003, "eligible"),
    ("G0003", 1, "playoffs", 2, 2003, "unresolved_control"),
]
SCORE_ROWS = [
    ("G0001", 1, 10, "H", 2),
    ("G0001", 1, 11, "A", 3),
    ("G0002", 1, 10, "H", 2),
    ("G0003", 1, 10, "H", 2),
    ("G0004", 1, 10, "A", 2),
]
GAME_ROWS = [
    ("G0001", "regular", True, None, 3),
    ("G0002", "regular", False, "parser_error", 0),
    ("G0003", "playoffs", True, None, 2),
    ("G0004", "playoffs", False, "player_plus_minus_mismatch", 0),
    ("G0005", "playoffs", False, "unsupported_reorder", 0),
]
SCHEMAS = {
    "model_row": (
        "game_id VARCHAR, stream_revision INTEGER, season_type VARCHAR, "
        "possession_seq INTEGER, season_start_year INTEGER",
        MODEL_ROWS,
    ),
    "possession_disposition": (
        "game_id VARCHAR, stream_revision INTEGER, season_type VARCHAR, "
        "possession_seq INTEGER, season_start_year INTEGER, reason VARCHAR",
        DISPOSITION_ROWS,
    ),
    "score_reconciliation": (
        "game_id VARCHAR, stream_revision INTEGER, seq INTEGER, "
        "scoring_team_id VARCHAR, points_delta INTEGER",
        SCORE_ROWS,
    ),
    "game_reconciliation": (
        "game_id VARCHAR, season_type VARCHAR, accepted BOOLEAN, "
        "quarantine_reason VARCHAR, possessions INTEGER",
        GAME_ROWS,
    ),
}


def _write_table(
    connection: duckdb.DuckDBPyConnection, directory: Path, name: str
) -> dict[str, Any]:
    columns, rows = SCHEMAS[name]
    path = directory / f"{name}.parquet"
    connection.execute(f"CREATE TABLE t_{name} ({columns})")
    placeholders = ", ".join("?" for _ in rows[0])
    connection.executemany(f"INSERT INTO t_{name} VALUES ({placeholders})", rows)
    connection.execute(
        f"COPY (SELECT * FROM t_{name}) TO ? (FORMAT PARQUET, COMPRESSION ZSTD)", [str(path)]
    )
    return {
        "filename": path.name,
        "sha256": sha256_file(path),
        "size_bytes": path.stat().st_size,
        "row_count": len(rows),
    }


def _source(
    tmp_path: Path,
    mutate_reconciliation: Callable[[dict[str, Any]], None] | None = None,
) -> tuple[Path, Path, Path]:
    snapshot = tmp_path / "batch4-v1"
    snapshot.mkdir()
    (snapshot / "snapshot.json").write_text(
        json.dumps({"schema_version": 1, "season_start_year": 2003}), encoding="utf-8"
    )
    pilot = tmp_path / "issue-53-two-rules-v1"
    pilot.mkdir()
    (pilot / "manifest.json").write_text(
        json.dumps(
            {
                "season_start_year": 2003,
                "source_snapshot_sha256": sha256_file(snapshot / "snapshot.json"),
                "code_commit": "c" * 40,
            }
        ),
        encoding="utf-8",
    )
    source = tmp_path / "issue-162-rows-v1"
    source.mkdir()
    with duckdb.connect() as connection:
        artifacts = [_write_table(connection, source, name) for name in OUTPUT_TABLES]
    reconciliation: dict[str, Any] = {
        "regular|all": {
            "games_expected": 2,
            "games_accepted": 1,
            "games_quarantined": 1,
            "eligible_possessions": 2,
            "pilot_excluded_possessions": 1,
        },
        "playoffs|all": {
            "games_expected": 3,
            "games_accepted": 1,
            "games_quarantined": 2,
            "eligible_possessions": 1,
            "unresolved_control_possessions": 1,
        },
    }
    if mutate_reconciliation is not None:
        mutate_reconciliation(reconciliation)
    manifest = {
        "schema_version": 1,
        "build_id": "d" * 64,
        "variant": "canonical",
        "season_start_year": 2003,
        "evidence_tier": "retrospective_capture_bound",
        "pilot_manifest_sha256": sha256_file(pilot / "manifest.json"),
        "pilot_input_tables": {
            f"{name}.parquet": f"{index + 1:x}" * 64 for index, name in enumerate(PILOT_TABLES)
        },
        "identity_violations": {"check_a": 0, "check_b": 0},
        "reconciliation": reconciliation,
        "output_artifacts": artifacts,
    }
    (source / "manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return source, pilot, snapshot


def _read(path: Path, sql: str) -> list[tuple[Any, ...]]:
    return duckdb.connect().execute(sql.replace("@", str(path))).fetchall()


def _columns(path: Path) -> list[str]:
    return [str(row[0]) for row in _read(path, "DESCRIBE SELECT * FROM read_parquet('@')")]


def test_derive_regular_rows_filters_tables_and_writes_manifest(tmp_path: Path) -> None:
    source, pilot, snapshot = _source(tmp_path)
    output = tmp_path / "out"
    manifest = derive_regular_rows(source, pilot, snapshot, output, COMMIT, label="2003-04")

    # Regular-only filtering, with quarantined regular games retained in the ledger.
    assert _read(
        output / "model_row.parquet", "SELECT game_id, possession_seq FROM '@' ORDER BY 2"
    ) == [("G0001", 1), ("G0001", 2)]
    assert _read(
        output / "possession_disposition.parquet",
        "SELECT game_id, possession_seq, reason FROM '@' ORDER BY 2",
    ) == [
        ("G0001", 1, "eligible"),
        ("G0001", 2, "eligible"),
        ("G0001", 3, "pilot_excluded"),
    ]
    assert _read(
        output / "game_reconciliation.parquet",
        "SELECT game_id, accepted, quarantine_reason FROM '@' ORDER BY 1",
    ) == [("G0001", True, None), ("G0002", False, "parser_error")]
    # Score rows join through the regular game set: regular allocations (including the
    # quarantined regular game G0002) stay, playoff allocations go.
    assert _read(
        output / "score_reconciliation.parquet", "SELECT game_id, seq FROM '@' ORDER BY 1, 2"
    ) == [("G0001", 10), ("G0001", 11), ("G0002", 10)]
    for name in OUTPUT_TABLES:
        assert _columns(output / f"{name}.parquet") == _columns(source / f"{name}.parquet")
    for name in ("model_row", "possession_disposition", "game_reconciliation"):
        assert {
            row[0]
            for row in _read(output / f"{name}.parquet", "SELECT DISTINCT season_type FROM '@'")
        } == {"regular"}

    recorded = json.loads((output / "manifest.json").read_text(encoding="utf-8"))
    assert recorded == manifest
    assert set(recorded) == {
        "schema_version",
        "cohort",
        "issue",
        "variant",
        "label",
        "season_start_year",
        "season_types",
        "source_row_set",
        "source_manifest_sha256",
        "source_build_id",
        "pilot_build",
        "pilot_manifest_sha256",
        "pilot_input_tables",
        "evidence_tier",
        "code_commit",
        "generated_at",
        "source_identity_violations",
        "derivation_checks",
        "excluded_playoffs",
        "coverage",
        "row_counts",
        "output_artifacts",
        "build_id",
    }
    assert recorded["cohort"] == "regular_season_continuous"
    assert recorded["issue"] == 490
    assert recorded["variant"] == "canonical"
    assert recorded["label"] == "2003-04"
    assert recorded["season_start_year"] == 2003
    assert recorded["season_types"] == ["regular"]
    assert recorded["source_row_set"] == "issue-162-rows-v1"
    assert recorded["source_manifest_sha256"] == sha256_file(source / "manifest.json")
    assert recorded["source_build_id"] == "d" * 64
    assert recorded["pilot_build"] == "issue-53-two-rules-v1"
    assert recorded["pilot_manifest_sha256"] == sha256_file(pilot / "manifest.json")
    source_manifest = json.loads((source / "manifest.json").read_text(encoding="utf-8"))
    assert recorded["pilot_input_tables"] == source_manifest["pilot_input_tables"]
    assert recorded["evidence_tier"] == "retrospective_capture_bound"
    assert recorded["source_identity_violations"] == {"check_a": 0, "check_b": 0}
    assert recorded["row_counts"] == {
        "model_row": 2,
        "possession_disposition": 3,
        "score_reconciliation": 3,
        "game_reconciliation": 2,
    }
    assert [row["filename"] for row in recorded["output_artifacts"]] == [
        f"{name}.parquet" for name in OUTPUT_TABLES
    ]
    for artifact in recorded["output_artifacts"]:
        path = output / artifact["filename"]
        assert sha256_file(path) == artifact["sha256"]
        assert path.stat().st_size == artifact["size_bytes"]
        assert _read(path, "SELECT count(*) FROM '@'")[0][0] == artifact["row_count"]

    checks = recorded["derivation_checks"]
    assert checks["playoff_rows"] == 0
    assert checks["model_row_matches_source_regular"] is True
    assert all(value is True for key, value in checks.items() if key != "playoff_rows")

    excluded = recorded["excluded_playoffs"]
    assert excluded["expected_games"] == 3
    assert excluded["accepted_games"] == 1
    assert excluded["quarantined_games"] == [
        {"game_id": "G0004", "reason": "player_plus_minus_mismatch"},
        {"game_id": "G0005", "reason": "unsupported_reorder"},
    ]
    assert excluded["rows_by_table"] == {
        "model_row": 1,
        "possession_disposition": 2,
        "score_reconciliation": 2,
        "game_reconciliation": 3,
    }
    assert excluded["reason"] == (
        "ADR-0045 regular-season-only cohort (#490): playoffs excluded at artifact derivation"
    )
    assert recorded["coverage"] == {
        "regular": {"expected_games": 2, "accepted_games": 1, "share": 0.5},
        "playoffs": {
            "expected_games": 3,
            "accepted_games": 1,
            "share": 1 / 3,
            "disposition": "excluded_adr0045",
        },
    }
    identity = {
        "cohort": recorded["cohort"],
        "label": recorded["label"],
        "season_types": recorded["season_types"],
        "source_manifest_sha256": recorded["source_manifest_sha256"],
        "pilot_manifest_sha256": recorded["pilot_manifest_sha256"],
        "output_artifacts": recorded["output_artifacts"],
    }
    expected_build = sha256(
        json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    assert recorded["build_id"] == expected_build


def test_rebuild_is_content_addressed(tmp_path: Path) -> None:
    source, pilot, snapshot = _source(tmp_path)
    first = derive_regular_rows(source, pilot, None, tmp_path / "one", COMMIT)
    second = derive_regular_rows(source, pilot, snapshot, tmp_path / "two", "b" * 40)
    assert first["label"] == second["label"] == "2003-04"
    assert first["build_id"] == second["build_id"]
    assert [row["sha256"] for row in first["output_artifacts"]] == [  # type: ignore[attr-defined]
        row["sha256"]
        for row in second["output_artifacts"]  # type: ignore[attr-defined]
    ]


def test_refuses_to_overwrite_output(tmp_path: Path) -> None:
    source, pilot, _ = _source(tmp_path)
    output = tmp_path / "out"
    derive_regular_rows(source, pilot, None, output, COMMIT)
    before = (output / "manifest.json").read_bytes()
    with pytest.raises(FileExistsError, match="already exists"):
        derive_regular_rows(source, pilot, None, output, COMMIT)
    assert (output / "manifest.json").read_bytes() == before


def test_tampered_source_artifact_is_rejected(tmp_path: Path) -> None:
    source, pilot, _ = _source(tmp_path)
    with (source / "model_row.parquet").open("ab") as handle:
        handle.write(b"x")
    with pytest.raises(ValueError, match="differs from its manifest digest"):
        derive_regular_rows(source, pilot, None, tmp_path / "out", COMMIT)
    assert not (tmp_path / "out").exists()


def test_reconciliation_mismatch_blocks_publish(tmp_path: Path) -> None:
    def inflate(cell: dict[str, Any]) -> None:
        cell["regular|all"]["eligible_possessions"] = 99

    source, pilot, _ = _source(tmp_path, inflate)
    output = tmp_path / "out"
    with pytest.raises(ValueError, match="derivation checks failed"):
        derive_regular_rows(source, pilot, None, output, COMMIT)
    assert not output.exists()


def test_label_and_snapshot_mismatches_are_rejected(tmp_path: Path) -> None:
    source, pilot, snapshot = _source(tmp_path)
    with pytest.raises(ValueError, match="does not match the source season"):
        derive_regular_rows(source, pilot, None, tmp_path / "out", COMMIT, label="2002-03")
    wrong = tmp_path / "wrong-snapshot"
    wrong.mkdir()
    (wrong / "snapshot.json").write_text(json.dumps({"schema_version": 99}), encoding="utf-8")
    with pytest.raises(ValueError, match="snapshot differs"):
        derive_regular_rows(source, pilot, wrong, tmp_path / "out", COMMIT)
    assert not (tmp_path / "out").exists()
    assert snapshot.is_dir()


def test_cli_derives_and_returns_zero(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    source, pilot, snapshot = _source(tmp_path)
    output = tmp_path / "out"
    assert (
        main(
            [
                str(source),
                str(output),
                "--pilot-dir",
                str(pilot),
                "--label",
                "2003-04",
                "--code-commit",
                COMMIT,
                "--snapshot-dir",
                str(snapshot),
            ]
        )
        == 0
    )
    printed = json.loads(capsys.readouterr().out)
    recorded = json.loads((output / "manifest.json").read_text(encoding="utf-8"))
    assert printed["build_id"] == recorded["build_id"]
    assert printed["row_counts"] == recorded["row_counts"]


def _edit_source_manifest(source: Path, mutate: Callable[[dict[str, Any]], None]) -> None:
    path = source / "manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    mutate(manifest)
    path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _rewrite_source_table(source: Path, name: str, mutation: str) -> None:
    """Apply a SQL mutation to one source parquet and refresh its manifest entry."""
    path = source / f"{name}.parquet"
    tmp = path.with_suffix(".parquet.tmp")
    with duckdb.connect() as connection:
        connection.execute(f"CREATE TABLE t AS SELECT * FROM read_parquet('{path}')")
        connection.execute(mutation)
        connection.execute(f"COPY t TO '{tmp}' (FORMAT PARQUET, COMPRESSION ZSTD)")
        count = connection.execute("SELECT count(*) FROM t").fetchone()[0]
    tmp.replace(path)

    def refresh(manifest: dict[str, Any]) -> None:
        for entry in manifest["output_artifacts"]:
            if entry["filename"] == path.name:
                entry["sha256"] = sha256_file(path)
                entry["size_bytes"] = path.stat().st_size
                entry["row_count"] = int(count)

    _edit_source_manifest(source, refresh)


def test_missing_pilot_pin_fails_closed(tmp_path: Path) -> None:
    source, pilot, snapshot = _source(tmp_path)
    _edit_source_manifest(source, lambda m: m.pop("pilot_manifest_sha256"))
    output = tmp_path / "out"
    with pytest.raises(ValueError, match="pilot pin is missing"):
        derive_regular_rows(source, pilot, snapshot, output, COMMIT, label="2003-04")
    assert not output.exists()


def test_wrong_evidence_tier_fails_closed(tmp_path: Path) -> None:
    source, pilot, snapshot = _source(tmp_path)
    _edit_source_manifest(source, lambda m: m.update(evidence_tier="gold"))
    output = tmp_path / "out"
    with pytest.raises(ValueError, match="evidence_tier is unexpected"):
        derive_regular_rows(source, pilot, snapshot, output, COMMIT, label="2003-04")
    assert not output.exists()


def test_incomplete_pilot_input_tables_fail_closed(tmp_path: Path) -> None:
    source, pilot, snapshot = _source(tmp_path)
    _edit_source_manifest(source, lambda m: m["pilot_input_tables"].pop("event.parquet"))
    output = tmp_path / "out"
    with pytest.raises(ValueError, match="pilot_input_tables are incomplete"):
        derive_regular_rows(source, pilot, snapshot, output, COMMIT, label="2003-04")
    assert not output.exists()
    (tmp_path / "second").mkdir()
    source, pilot, snapshot = _source(tmp_path / "second")
    _edit_source_manifest(source, lambda m: m.update(pilot_input_tables={}))
    with pytest.raises(ValueError, match="pilot_input_tables are incomplete"):
        derive_regular_rows(
            source, pilot, snapshot, tmp_path / "second-out", COMMIT, label="2003-04"
        )


def test_nonzero_identity_violations_fail_closed(tmp_path: Path) -> None:
    source, pilot, snapshot = _source(tmp_path)
    _edit_source_manifest(source, lambda m: m["identity_violations"].update(check_a=2))
    output = tmp_path / "out"
    with pytest.raises(ValueError, match="identity violations are nonzero"):
        derive_regular_rows(source, pilot, snapshot, output, COMMIT, label="2003-04")
    assert not output.exists()
    (tmp_path / "second").mkdir()
    source, pilot, snapshot = _source(tmp_path / "second")
    _edit_source_manifest(source, lambda m: m.update(identity_violations={"check_a": "zero"}))
    with pytest.raises(ValueError, match="identity violations are nonzero"):
        derive_regular_rows(
            source, pilot, snapshot, tmp_path / "second-out", COMMIT, label="2003-04"
        )


def test_unenforced_control_check_is_the_only_exemption(tmp_path: Path) -> None:
    source, pilot, snapshot = _source(tmp_path)

    def mutate(manifest: dict[str, Any]) -> None:
        manifest["identity_violations"] = {"eligible_control_events_match_offense": 3}
        manifest["control_ownership"] = {"enforced": False}

    _edit_source_manifest(source, mutate)
    output = tmp_path / "out"
    manifest = derive_regular_rows(source, pilot, snapshot, output, COMMIT, label="2003-04")
    assert manifest["source_identity_violations"] == {"eligible_control_events_match_offense": 3}
    # A nonzero non-control check refuses even when the control check is unenforced.
    (tmp_path / "second").mkdir()
    source2, pilot2, snapshot2 = _source(tmp_path / "second")
    _edit_source_manifest(source2, lambda m: m["identity_violations"].update(check_a=1))
    _edit_source_manifest(source2, lambda m: m.update(control_ownership={"enforced": False}))
    with pytest.raises(ValueError, match="identity violations are nonzero"):
        derive_regular_rows(
            source2, pilot2, snapshot2, tmp_path / "second-out", COMMIT, label="2003-04"
        )
    # And the control check itself refuses when it is enforced.
    (tmp_path / "third").mkdir()
    source3, pilot3, snapshot3 = _source(tmp_path / "third")
    _edit_source_manifest(source3, mutate)
    _edit_source_manifest(source3, lambda m: m.update(control_ownership={"enforced": True}))
    with pytest.raises(ValueError, match="identity violations are nonzero"):
        derive_regular_rows(
            source3, pilot3, snapshot3, tmp_path / "third-out", COMMIT, label="2003-04"
        )


def test_unknown_season_type_refuses(tmp_path: Path) -> None:
    source, pilot, snapshot = _source(tmp_path)
    _rewrite_source_table(
        source,
        "model_row",
        "UPDATE t SET season_type = 'preseason' WHERE possession_seq = 1 AND game_id = 'G0001'",
    )
    output = tmp_path / "out"
    with pytest.raises(ValueError, match="unknown-season"):
        derive_regular_rows(source, pilot, snapshot, output, COMMIT, label="2003-04")
    assert not output.exists()


def test_regular_playoff_game_id_overlap_refuses(tmp_path: Path) -> None:
    source, pilot, snapshot = _source(tmp_path)
    _rewrite_source_table(
        source,
        "game_reconciliation",
        "INSERT INTO t VALUES ('G0001', 'playoffs', true, null, 0)",
    )
    output = tmp_path / "out"
    with pytest.raises(ValueError, match="both regular and playoffs"):
        derive_regular_rows(source, pilot, snapshot, output, COMMIT, label="2003-04")
    assert not output.exists()


def test_orphan_score_row_refuses(tmp_path: Path) -> None:
    source, pilot, snapshot = _source(tmp_path)
    _rewrite_source_table(
        source,
        "score_reconciliation",
        "INSERT INTO t VALUES ('G9999', 1, 1, 'H', 2)",
    )
    output = tmp_path / "out"
    with pytest.raises(ValueError, match="outside the game ledger"):
        derive_regular_rows(source, pilot, snapshot, output, COMMIT, label="2003-04")
    assert not output.exists()
