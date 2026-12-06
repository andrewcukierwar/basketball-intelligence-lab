"""PIPM validation export (#332): pregame snapshots with carry, and the native predictor."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import duckdb
import numpy as np
import pytest

from bil.evaluation.m11_ratings import canonical_parquet
from bil.models.pipm import validation as v


def _build(tmp: Path) -> Path:
    build = tmp / "build"
    build.mkdir()
    with duckdb.connect() as db:
        # Cutoffs 10-23 and 10-25 (games strictly before each); player 3 appears from 10-25.
        db.execute(f"""
            COPY (SELECT * FROM (VALUES
                (2024, DATE '2024-10-23', 1::BIGINT, 1.0, 0.5),
                (2024, DATE '2024-10-23', 2::BIGINT, -1.0, 0.0),
                (2024, DATE '2024-10-25', 1::BIGINT, 2.0, 0.5),
                (2024, DATE '2024-10-25', 3::BIGINT, 0.5, -0.5)
            ) t(season, cutoff, player, classic_o, classic_d))
            TO '{build / "classic.parquet"}' (FORMAT PARQUET)""")
        db.execute(f"""
            COPY (SELECT *, classic_o AS classic_nocarry_o, classic_d AS classic_nocarry_d,
                         classic_o AS classic_toff_o, classic_d AS classic_toff_d
                  FROM '{build / "classic.parquet"}')
            TO '{build / "2024-25.asof.parquet"}' (FORMAT PARQUET)""")
        db.execute(f"""
            COPY (SELECT * FROM (VALUES
                ('classic', 2024, 1::BIGINT, 9.0, 9.0),
                ('classic', 2024, 4::BIGINT, -0.7, 0.2),
                ('classic_tpad', 2024, 2::BIGINT, 5.0, 5.0)
            ) t(arm, season, player, o, d))
            TO '{build / "carry.parquet"}' (FORMAT PARQUET)""")
    return build


DATES = [
    (2024, date(2024, 10, 22)),  # opening day: carry only
    (2024, date(2024, 10, 23)),
    (2024, date(2024, 10, 24)),  # no cutoff: the 10-23 snapshot
    (2024, date(2024, 10, 25)),
]


def test_snapshots_union_asof_with_carry(tmp_path: Path) -> None:
    build = _build(tmp_path)
    with duckdb.connect() as db:
        rows = v.snapshots(db, build, "classic", DATES, "a" * 64, tmp_path / "out.parquet")
    by_day: dict[date, dict[int, tuple[float, float]]] = {}
    for _, day, player, o, d in rows:
        by_day.setdefault(day, {})[player] = (o, d)
    assert by_day[date(2024, 10, 22)] == {1: (9.0, 9.0), 4: (-0.7, 0.2)}
    # As-of rows replace carry; the other arm's carry never leaks in.
    assert by_day[date(2024, 10, 23)] == {1: (1.0, 0.5), 2: (-1.0, 0.0), 4: (-0.7, 0.2)}
    assert by_day[date(2024, 10, 24)] == by_day[date(2024, 10, 23)]
    assert by_day[date(2024, 10, 25)] == {1: (2.0, 0.5), 3: (0.5, -0.5), 4: (-0.7, 0.2)}
    # The interchange file passes M11's chronology and metadata checks.
    adapter = canonical_parquet("pipm_classic", "a" * 64, tmp_path / "out.parquet")
    snap = adapter.snapshot(2024, date(2024, 10, 24))
    assert snap.player_id.tolist() == [1, 2, 4]


def test_native_predictor_uses_level_and_replacement_cold(tmp_path: Path) -> None:
    build = _build(tmp_path)
    with duckdb.connect() as db:
        rows = v.snapshots(db, build, "classic", DATES, "a" * 64, tmp_path / "out.parquet")
    levels = {key: 110.0 + i for i, key in enumerate(DATES)}
    adapter = v.native_adapter("classic", "a" * 64, rows, levels)
    snap = adapter.snapshot(2024, date(2024, 10, 23))
    assert snap.native_level == 111.0
    assert snap.cold == v.COLD == (-1.7, -0.3)
    off, _ = snap.component(np.array([[1, 2, 99, 4, 4]]), 0, native=True)
    np.testing.assert_allclose(off, [[1.0, -1.0, -1.7, -0.7, -0.7]])
    defense, _ = snap.component(np.array([[1, 99, 2, 4, 4]]), 1, native=True)
    np.testing.assert_allclose(defense, [[0.5, -0.3, 0.0, 0.2, 0.2]])


def test_native_adapter_requires_scored_levels(tmp_path: Path) -> None:
    build = _build(tmp_path)
    with duckdb.connect() as db:
        rows = v.snapshots(db, build, "classic", DATES, "a" * 64, tmp_path / "out.parquet")
    with pytest.raises(ValueError, match="No LEBRON level"):
        v.native_adapter("classic", "a" * 64, rows, {})


def test_ablation_arms_are_registered() -> None:
    known = set(v.ARMS) | set(v.COMPARATORS)
    assert all(a in known and r in known for a, r in v.ABLATIONS.values())
    assert set(v.PRIMARY) <= set(v.ARMS)
    assert len(v.ARMS) == 13


def test_nocarry_starts_classic_universe_at_replacement(tmp_path: Path) -> None:
    build = _build(tmp_path)
    with duckdb.connect() as db:
        rows = v.snapshots(db, build, "classic_nocarry", DATES, "a" * 64, tmp_path / "n.parquet")
    by_day: dict[date, dict[int, tuple[float, float]]] = {}
    for _, day, player, o, d in rows:
        by_day.setdefault(day, {})[player] = (o, d)
    # Opening day has a snapshot: classic's carried players at replacement, not their carry.
    assert by_day[date(2024, 10, 22)] == {1: v.COLD, 4: v.COLD}
    assert by_day[date(2024, 10, 23)] == {1: (1.0, 0.5), 2: (-1.0, 0.0), 4: v.COLD}


def test_snapshots_reject_a_date_without_rows(tmp_path: Path) -> None:
    build = _build(tmp_path)
    with duckdb.connect() as db, pytest.raises(ValueError, match="dates have no snapshot"):
        # classic_toff has no carry rows, so opening day (before any cutoff) is empty.
        v.snapshots(db, build, "classic_toff", DATES, "a" * 64, tmp_path / "x.parquet")
