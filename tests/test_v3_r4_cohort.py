"""Synthetic cases for the revision-4 cohort rule (#191)."""

from __future__ import annotations

import io
import sys
import tarfile
from pathlib import Path

import pytest

duckdb = pytest.importorskip("duckdb")

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import v3_r4_cohort as c  # noqa: E402


def _snapshot(tmp_path: Path, box: list[tuple[str, str]], archived: list[str]) -> Path:
    values = ", ".join(f"('{g}', date '{d}')" for g, d in box)
    with duckdb.connect() as con:
        con.execute(
            f"copy (select * from (values {values}) t(game_id, game_date)) "
            f"to '{tmp_path / 'team_game_logs.parquet'}'"
        )
    text = "gameId,actionNumber\n" + "".join(f"{int(g)},1\n" for g in archived)
    data = text.encode()
    with tarfile.open(tmp_path / "nbastatsv3_2026.tar.xz", "w:xz") as archive:
        info = tarfile.TarInfo("nbastatsv3_2026.csv")
        info.size = len(data)
        archive.addfile(info, io.BytesIO(data))
    return tmp_path


def test_cutoff_is_the_day_before_the_last_archived_date(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(c.MIN_GAMES, "regular", 2)
    box = [
        ("0022600001", "2026-10-20"),
        ("0022600002", "2026-10-21"),
        ("0022600003", "2026-10-22"),  # last archived day: a partial day, left out
        ("0022600004", "2026-10-23"),  # after the archive
    ]
    snap = _snapshot(tmp_path, box, ["0022600001", "0022600003"])
    result = c.cohort(snap, 2026, "regular")
    assert result["cutoff"] == "2026-10-21"
    # 0022600002 is in the cohort although the archive lacks it, so it counts against coverage.
    assert result["game_ids"] == ["0022600001", "0022600002"]
    assert result["missing_from_archive"] == 1


def test_a_small_regular_cohort_waits_for_a_later_archive(tmp_path: Path) -> None:
    snap = _snapshot(
        tmp_path, [("0022600001", "2026-10-20"), ("0022600002", "2026-10-21")], ["0022600002"]
    )
    with pytest.raises(SystemExit) as excinfo:
        c.cohort(snap, 2026, "regular")
    assert excinfo.value.code == 2
