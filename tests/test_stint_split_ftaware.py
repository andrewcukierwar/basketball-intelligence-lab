"""Tests for the FT-aware v1.1 stint-split builder (#628).

The fixture is a miniature v1-reviewed season. Its segment ``fta`` column is
the *physical* count (all ``ft%`` classes at the physical stint), while the
builder's ``fta_credited`` follows the replay rule: made ordinary FTs by
canonical credited stint, misses by physical stint, technicals excluded.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import duckdb
import pytest

from bil.data.stint_split_ftaware import (
    SEGMENT_COLUMNS,
    build_all,
    build_season,
    direct_check,
    ftaware_shares,
    verify_build,
)

GAME = "0029900001"
LABEL = "2099-00"


def _hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _hashes(directory: Path) -> dict[str, str]:
    return {p.name: _hash(p) for p in sorted(directory.iterdir()) if p.is_file()}


def _copy(db: duckdb.DuckDBPyConnection, sql: str, path: Path) -> None:
    db.execute(f"COPY ({sql}) TO '{path}'")


def _write_season(root: Path, label: str = LABEL) -> Path:
    season_dir = root / label
    season_dir.mkdir(parents=True)
    with duckdb.connect() as db:
        _copy(
            db,
            """
            SELECT * FROM (VALUES
              ('0029900001', 1, 1, 1, 1, DATE '2099-01-01', 'regular', DATE '2099-01-01',
               'H', 'A', 'H:h1', 'A:a1', 1, 4, 0, 0, 0, 0, 0.0),
              ('0029900001', 1, 1, 2, 1, DATE '2099-01-01', 'regular', DATE '2099-01-01',
               'H', 'A', 'H:h2', 'A:a1', 4, 7, 10000, 2, 3, 0, 1.0),
              ('0029900001', 1, 2, 1, 1, DATE '2099-01-01', 'regular', DATE '2099-01-01',
               'H', 'A', 'H:h1', 'A:a1', 7, 9, 5000, 1, 1, 0, 1.0),
              ('0029900001', 1, 3, 1, 1, DATE '2099-01-01', 'regular', DATE '2099-01-01',
               'H', 'A', 'H:h1', 'A:a1', 9, 11, 0, 0, 0, 0, 0.5),
              ('0029900001', 1, 3, 2, 1, DATE '2099-01-01', 'regular', DATE '2099-01-01',
               'H', 'A', 'H:h2', 'A:a1', 11, 13, 0, 0, 0, 0, 0.5),
              ('0029900001', 1, 4, 1, 1, DATE '2099-01-01', 'regular', DATE '2099-01-01',
               'H', 'A', 'H:h1', 'A:a1', 13, 15, 0, 0, 0, 0, 0.5),
              ('0029900001', 1, 4, 2, 1, DATE '2099-01-01', 'regular', DATE '2099-01-01',
               'H', 'A', 'H:h2', 'A:a1', 15, 17, 0, 1, 1, 0, 0.5)
            ) AS t(game_id, stream_revision, possession_seq, stint_seq, period,
                   game_date, season_type, observed_date, offense_team_id,
                   defense_team_id, home_lineup_id, away_lineup_id, start_seq,
                   end_seq, exposure_ms, control_points, fta, fg3a, possession_weight)
            """,
            season_dir / "possession_segment.parquet",
        )
        _copy(
            db,
            """
            SELECT * FROM (VALUES
              ('0029900001', 1, 1, 1, 1, 4, 0, 30000, 'H:h1', 'A:a1',
               ['101', '102']::VARCHAR[], ['201', '202']::VARCHAR[]),
              ('0029900001', 1, 2, 1, 4, 7, 30000, 60000, 'H:h2', 'A:a1',
               ['101', '103']::VARCHAR[], ['201', '202']::VARCHAR[])
            ) AS t(game_id, stream_revision, stint_seq, period, start_seq, end_seq,
                   start_elapsed_ms, end_elapsed_ms,
                   home_lineup_id, away_lineup_id, home_players, away_players)
            """,
            season_dir / "stint_ledger.parquet",
        )
        _copy(
            db,
            """
            SELECT * FROM (VALUES
              ('0029900001', 1, 10, 'H', 'ft', 1::SMALLINT, 2, 1),
              ('0029900001', 1, 11, 'H', 'ft', 0::SMALLINT, 2, 1),
              ('0029900001', 1, 12, 'H', 'ft_technical', 1::SMALLINT, 2, 1),
              ('0029900001', 1, 20, 'H', 'ft', 0::SMALLINT, 2, 4),
              ('0029900001', 1, 30, 'H', 'ft', 1::SMALLINT, 1, 2)
            ) AS t(game_id, stream_revision, seq, team_id, shot_class,
                   points_delta, stint_seq, possession_seq)
            """,
            season_dir / "attempt_ledger.parquet",
        )
        _copy(
            db,
            """
            SELECT * FROM (VALUES
              ('0029900001', 1, 10, 'H', 1::SMALLINT, 1, 1, 'control_possession', 'test'),
              ('0029900001', 1, 30, 'H', 1::SMALLINT, 2, 99, 'control_possession', 'test')
            ) AS t(game_id, stream_revision, seq, scoring_team_id, points_delta,
                   possession_seq, credited_stint_seq, possession_reason,
                   attribution_rule)
            """,
            season_dir / "score_ledger.parquet",
        )
    digests = {
        name: _hash(season_dir / f"{name}.parquet")
        for name in (
            "possession_segment",
            "stint_ledger",
            "attempt_ledger",
            "score_ledger",
        )
    }
    manifest = {"version": "stint-split-v1", "output_sha256": digests}
    (season_dir / "manifest.json").write_text(json.dumps(manifest))
    return season_dir


def _segments(path: Path) -> list[tuple[object, ...]]:
    with duckdb.connect() as db:
        return db.sql(
            f"SELECT possession_seq, stint_seq, possession_weight, "
            f"possession_weight_ftaware FROM read_parquet('{path}') "
            f"ORDER BY possession_seq, stint_seq"
        ).fetchall()


def test_ftaware_shares_formula_and_edges():
    # Zero-clock, zero-FTA: the +1000 base splits equally (v1 equal-split edge).
    assert ftaware_shares([0, 0], [0, 0]) == [0.5, 0.5]
    # Zero-clock with one credited FTA: 1000 vs 1000 + 4000.
    assert ftaware_shares([0, 0], [0, 1]) == pytest.approx([1 / 6, 5 / 6])
    # Clock exposure plus the base and FTA mass.
    assert ftaware_shares([10000, 0], [1, 1]) == pytest.approx([15000 / 20000, 5000 / 20000])
    # Single segment and normalisation.
    assert ftaware_shares([5000], [3]) == [1.0]
    assert ftaware_shares([], []) == []
    for shares in (
        ftaware_shares([0, 3000, 7000], [2, 0, 1]),
        ftaware_shares([12000, 1], [0, 0]),
    ):
        assert sum(shares) == pytest.approx(1.0)
    with pytest.raises(ValueError, match="same length"):
        ftaware_shares([1], [0, 0])
    with pytest.raises(ValueError, match="non-negative"):
        ftaware_shares([-1], [0])


def test_build_persists_ftaware_and_preserves_v1(tmp_path: Path):
    source_root = tmp_path / "v1-reviewed"
    source_dir = _write_season(source_root)
    before = _hashes(source_dir)
    output_root = tmp_path / "v1.1-ftaware"

    top = build_all(source_root, output_root, skip_direct_check=True)

    # Source is byte-identical after the build.
    assert _hashes(source_dir) == before
    assert top["version"] == "stint-split-v1.1-ftaware"
    recon = top["reconciliation"]
    assert recon["segments"] == 7
    assert recon["possessions"] == 4
    assert recon["changed_weight_segments"] == 4
    assert recon["zero_weight_v1_segments"] == 1
    assert recon["zero_weight_v1_now_positive_segments"] == 1
    assert recon["zero_weight_v1_credited_fta_segments"] == 1
    assert recon["zero_weight_v1_credited_fta"] == 1
    assert recon["fta_credited_matched_to_segment"] == 3
    assert recon["fta_credited_orphan_attempts"] == 1
    assert recon["fta_credited_orphan_made"] == 1
    assert recon["segments_credited_differs_from_physical_fta"] == 3
    assert recon["weight_sum_max_abs_error_ftaware"] <= 1e-12
    assert top["direct_check"]["status"] == "skipped"

    out_dir = output_root / LABEL
    assert _segments(out_dir / "possession_segment.parquet") == [
        (1, 1, 0.0, 0.25),
        (1, 2, 1.0, 0.75),
        (2, 1, 1.0, 1.0),
        (3, 1, 0.5, 0.5),
        (3, 2, 0.5, 0.5),
        (4, 1, 0.5, pytest.approx(1 / 6)),
        (4, 2, 0.5, pytest.approx(5 / 6)),
    ]
    # Original columns identical row-for-row; schema is the v1 columns + 1.
    with duckdb.connect() as db:
        cols = db.sql(
            f"DESCRIBE SELECT * FROM read_parquet('{out_dir / 'possession_segment.parquet'}')"
        ).fetchall()
        assert [c[0] for c in cols] == [*SEGMENT_COLUMNS, "possession_weight_ftaware"]
        original = ", ".join(SEGMENT_COLUMNS)
        diff = db.sql(
            f"SELECT count(*) FROM ("
            f"(SELECT {original} FROM read_parquet('{source_dir / 'possession_segment.parquet'}')"
            f" EXCEPT ALL SELECT {original} FROM "
            f"read_parquet('{out_dir / 'possession_segment.parquet'}'))"
            f" UNION ALL "
            f"(SELECT {original} FROM read_parquet('{out_dir / 'possession_segment.parquet'}')"
            f" EXCEPT ALL SELECT {original} FROM "
            f"read_parquet('{source_dir / 'possession_segment.parquet'}')))"
        ).fetchall()[0]
        assert diff == (0,)
    # Copied ledgers are byte-for-byte the v1 files.
    for name in ("stint_ledger", "attempt_ledger", "score_ledger"):
        assert _hash(out_dir / f"{name}.parquet") == before[f"{name}.parquet"]
    # The built output verifies against both manifests and the source.
    assert verify_build(output_root, source_root)["segments"] == 7


def test_build_refuses_overwrite_existing_output(tmp_path: Path):
    source_root = tmp_path / "v1-reviewed"
    _write_season(source_root)
    output_root = tmp_path / "v1.1-ftaware"
    output_root.mkdir()
    sentinel = output_root / "keep.txt"
    sentinel.write_text("do not touch")
    with pytest.raises(FileExistsError):
        build_all(source_root, output_root, skip_direct_check=True)
    assert sentinel.read_text() == "do not touch"
    assert not (output_root / "manifest.json").exists()


def test_build_refuses_source_hash_mismatch(tmp_path: Path):
    source_root = tmp_path / "v1-reviewed"
    source_dir = _write_season(source_root)
    with (source_dir / "possession_segment.parquet").open("ab") as handle:
        handle.write(b"tamper")
    output_root = tmp_path / "v1.1-ftaware"
    with pytest.raises(ValueError, match="differs from the v1 manifest pin"):
        build_all(source_root, output_root, skip_direct_check=True)
    assert not (output_root / LABEL).exists()


def test_verify_rejects_tampered_output_and_manifest(tmp_path: Path):
    source_root = tmp_path / "v1-reviewed"
    _write_season(source_root)
    output_root = tmp_path / "v1.1-ftaware"
    build_all(source_root, output_root, skip_direct_check=True)
    assert verify_build(output_root, source_root)["seasons"] == [LABEL]

    tampered = output_root / LABEL / "possession_segment.parquet"
    with tampered.open("ab") as handle:
        handle.write(b"x")
    with pytest.raises(ValueError, match="SHA-256 differs"):
        verify_build(output_root, source_root)


def test_verify_rejects_tampered_season_manifest(tmp_path: Path):
    source_root = tmp_path / "v1-reviewed"
    _write_season(source_root)
    output_root = tmp_path / "v1.1-ftaware"
    build_all(source_root, output_root, skip_direct_check=True)

    manifest_path = output_root / LABEL / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["counts"]["possession_segment"] += 1
    manifest_path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="top-level manifest"):
        verify_build(output_root, source_root)


def _write_direct_fixture(root: Path) -> tuple[Path, Path]:
    """Season dir + box whose derived minutes/pm are known exactly."""
    season_dir = _write_season(root)
    # Replace stint/score ledgers with a two-stint, five-player accounting
    # case, then re-pin the v1 manifest hashes the builder verifies.
    with duckdb.connect() as db:
        _copy(
            db,
            """
            SELECT * FROM (VALUES
              ('0029900001', 1, 1, 1, 1, 4, 0, 30000, 'H:101-102', 'A:201',
               ['101', '102']::VARCHAR[], ['201']::VARCHAR[]),
              ('0029900001', 1, 2, 1, 4, 7, 30000, 60000, 'H:101-103', 'A:201-202',
               ['101', '103']::VARCHAR[], ['201', '202']::VARCHAR[])
            ) AS t(game_id, stream_revision, stint_seq, period, start_seq, end_seq,
                   start_elapsed_ms, end_elapsed_ms,
                   home_lineup_id, away_lineup_id, home_players, away_players)
            """,
            season_dir / "stint_ledger.parquet",
        )
        _copy(
            db,
            """
            SELECT * FROM (VALUES
              ('0029900001', 1, 1, 'H', 2::SMALLINT, 1, 1, 'control_possession', 'test'),
              ('0029900001', 1, 2, 'A', 3::SMALLINT, 1, 2, 'control_possession', 'test')
            ) AS t(game_id, stream_revision, seq, scoring_team_id, points_delta,
                   possession_seq, credited_stint_seq, possession_reason,
                   attribution_rule)
            """,
            season_dir / "score_ledger.parquet",
        )
    digests = {
        name: _hash(season_dir / f"{name}.parquet")
        for name in (
            "possession_segment",
            "stint_ledger",
            "attempt_ledger",
            "score_ledger",
        )
    }
    (season_dir / "manifest.json").write_text(
        json.dumps({"version": "stint-split-v1", "output_sha256": digests})
    )
    box_path = root / "player_game_logs.parquet"
    with duckdb.connect() as db:
        _copy(
            db,
            """
            SELECT * FROM (VALUES
              ('0029900001', '101', 'H', 1.0::DOUBLE, -1),
              ('0029900001', '102', 'H', 0.545::DOUBLE, 2),
              ('0029900001', '103', 'H', 0.5::DOUBLE, -3),
              ('0029900001', '201', 'A', 1.0::DOUBLE, 1),
              ('0029900001', '202', 'A', 0.5::DOUBLE, 3)
            ) AS t(game_id, player_id, team_id, min, plus_minus)
            """,
            box_path,
        )
    return season_dir, box_path


def test_direct_check_against_box(tmp_path: Path):
    source_dir, box_path = _write_direct_fixture(tmp_path / "v1-reviewed")
    result = direct_check(
        source_dir / "stint_ledger.parquet", source_dir / "score_ledger.parquet", box_path
    )
    # Player 102: derived 30,000 ms vs box round(0.545*60000)=32,700 ms.
    assert result["box_rows_compared"] == 5
    assert result["derived_player_game_rows"] == 5
    assert result["derived_not_in_box"] == 0
    assert result["box_not_in_derived"] == 0
    assert result["minutes_max_abs_diff_ms"] == 2700.0
    assert result["minutes_rows_over_base_tolerance"] == 1
    assert result["plus_minus_max_abs_diff"] == 0
    assert result["plus_minus_mismatch_rows"] == 0
    assert result["team_mismatch_rows"] == 0
    assert result["worst_minutes"] == [
        {
            "game_id": GAME,
            "player_id": "102",
            "box_minutes_ms": 32700.0,
            "derived_minutes_ms": 30000.0,
            "abs_diff_ms": 2700.0,
        }
    ]
    assert result["worst_plus_minus"] == []

    # And through the builder: the direct check runs on the new build's copies.
    manifest = build_season(source_dir, tmp_path / "ftaware" / LABEL, box_player_logs=box_path)
    assert manifest["direct_check"]["minutes_max_abs_diff_ms"] == 2700.0
    assert manifest["direct_check"]["plus_minus_max_abs_diff"] == 0
