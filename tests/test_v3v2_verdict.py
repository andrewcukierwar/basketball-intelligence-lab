"""Synthetic cases for the #163 R9 possession-count limit."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

duckdb = pytest.importorskip("duckdb")

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "v3v2_verdict.py"
spec = importlib.util.spec_from_file_location("v3v2_verdict", SCRIPT)
assert spec is not None and spec.loader is not None
v3v2 = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = v3v2
spec.loader.exec_module(v3v2)


def _fixture(tmp: Path, team_poss: list[tuple[int, int]]) -> tuple[Path, Path]:
    build = tmp / "build"
    build.mkdir()
    with duckdb.connect() as c:
        c.execute(
            "copy (select * from (values ('0021700001', true), ('0021700002', true),"
            " ('0021700003', false)) t(game_id, accepted))"
            f" to '{build / 'game_review.parquet'}' (format parquet)"
        )
        # 200 possessions in each accepted game and 50 in the quarantined one.
        c.execute(
            "copy (select '002170000' || g as game_id, i as possession_seq"
            " from range(1, 4) a(g), range(200) b(i) where g < 3 or i < 50)"
            f" to '{build / 'possession.parquet'}' (format parquet)"
        )
        values = ", ".join(f"({g}, {p})" for g, p in team_poss)
        c.execute(
            f"copy (select * from (values {values}) t(game_id, poss))"
            f" to '{tmp / 'team.parquet'}' (format parquet)"
        )
    return build, tmp / "team.parquet"


def test_gap_counts_accepted_games_only(tmp_path: Path) -> None:
    build, logs = _fixture(
        tmp_path, [(21700001, 100), (21700001, 101), (21700002, 99), (21700002, 100), (21700003, 1)]
    )
    result = v3v2.possession_gap(build, logs)
    assert (result["build_possessions"], result["nba_team_poss"], result["games"]) == (400, 400, 2)
    assert result["gap"] == 0 and result["pass"]


def test_gap_beyond_limit_or_missing_team_estimate_fails(tmp_path: Path) -> None:
    far = v3v2.possession_gap(
        *_fixture(tmp_path, [(21700001, 105), (21700001, 105), (21700002, 105), (21700002, 105)])
    )
    assert far["gap"] == pytest.approx(400 / 420 - 1) and not far["pass"]
    (tmp_path / "b").mkdir()
    missing = v3v2.possession_gap(*_fixture(tmp_path / "b", [(21700001, 100), (21700001, 100)]))
    assert missing["games_unmatched"] == 1 and not missing["pass"]


def test_accepted_game_without_possessions_fails(tmp_path: Path) -> None:
    build, logs = _fixture(
        tmp_path, [(21700001, 100), (21700001, 100), (21700002, 100), (21700002, 100)]
    )
    with duckdb.connect() as c:
        c.execute(
            f"copy (select * from '{build / 'possession.parquet'}' where game_id <> '0021700002')"
            f" to '{tmp_path / 'p.parquet'}' (format parquet)"
        )
    (tmp_path / "p.parquet").replace(build / "possession.parquet")
    result = v3v2.possession_gap(build, logs)
    assert result["games_unmatched"] == 1 and not result["pass"]
