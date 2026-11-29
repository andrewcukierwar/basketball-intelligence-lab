"""Synthetic cases for the revision-4 staged verdict (#191)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

duckdb = pytest.importorskip("duckdb")

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import v3_r4_verdict as r4  # noqa: E402


def _semantic(failures: dict[str, int], unmatched: list[str], failed: list[str]) -> dict:
    return {
        "failures": failures,
        "classes": {"standard": 1},
        "unmatched_in_accepted": unmatched,
        "failed_games": failed,
    }


def test_r4_combines_flopping_and_bench_results() -> None:
    merged = r4.combine(
        {
            "Flopping": _semantic({"one_opponent_ft": 1}, [], ["g1"]),
            "Bench": _semantic({"one_opponent_ft": 2}, ["g2:5"], ["g2"]),
        }
    )
    assert merged["failures"] == {"one_opponent_ft": 3}
    assert merged["classes"] == {"Flopping:standard": 1, "Bench:standard": 1}
    assert merged["unmatched_in_accepted"] == ["g2:5"]
    assert merged["failed_games"] == ["g1", "g2"]


def test_a_stage_refuses_games_of_the_other_season_type(tmp_path: Path) -> None:
    with duckdb.connect() as c:
        c.execute(
            "copy (select * from (values ('0022600001', 'regular'), ('0042600101', 'playoffs')) "
            f"t(game_id, season_type)) to '{tmp_path / 'game_reconciliation.parquet'}'"
        )
    assert r4.stage_types(tmp_path) == {"regular", "playoffs"}
    with pytest.raises(SystemExit, match="Stage regular needs only regular games"):
        r4.verdict("2026-27", "regular", tmp_path, tmp_path, tmp_path, {}, {})
