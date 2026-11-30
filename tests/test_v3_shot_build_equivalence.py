"""Build-equivalence harness (#259). Synthetic fixtures only; no pinned data, no network."""

from __future__ import annotations

import csv
import io
import sys
import tarfile
from pathlib import Path

import pytest

duckdb = pytest.importorskip("duckdb")

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import v3_shot_build_equivalence as h  # noqa: E402

from bil.data import pilot  # noqa: E402


def write_archive(path: Path, rows: list[dict[str, object]]) -> None:
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
    data = buffer.getvalue().encode()
    with tarfile.open(path, "w:xz") as archive:
        info = tarfile.TarInfo("x.csv")
        info.size = len(data)
        archive.addfile(info, io.BytesIO(data))


def test_v3_path_swaps_name_and_rejects_others(tmp_path: Path) -> None:
    assert h.v3_path(tmp_path / "shotdetail_po_2025.tar.xz").name == "nbastatsv3_po_2025.tar.xz"
    with pytest.raises(ValueError):
        h.v3_path(tmp_path / "nbastats_2025.tar.xz")


def test_v3_reader_returns_adapter_shape(tmp_path: Path) -> None:
    keys = {"gameId": "22300001", "teamId": 7, "actionNumber": 5}
    write_archive(
        tmp_path / "nbastatsv3_2023.tar.xz",
        [
            keys | {"isFieldGoal": 1, "xLegacy": 30, "yLegacy": 40},
            keys | {"isFieldGoal": 0, "xLegacy": 0, "yLegacy": 0},
        ],
    )
    chart = h.v3_shot_reader(tmp_path / "shotdetail_2023.tar.xz")
    assert chart == {"0022300001": {7: [(5, 30, 40, 5)]}}


def test_reader_for_modes() -> None:
    assert h.reader_for("frozen") is None
    assert h.reader_for("baseline") is h.shot_rows
    assert h.reader_for("v3") is h.v3_shot_reader
    with pytest.raises(ValueError):
        h.reader_for("other")


def test_seam_patches_only_shot_rows_and_clock() -> None:
    original = pilot.shot_rows
    with h.seam("v3"):
        assert pilot.shot_rows is h.v3_shot_reader
        assert pilot.utc_now() == h.FIXED_CLOCK
    assert pilot.shot_rows is original
    with h.seam("frozen"):
        assert pilot.shot_rows is original
    assert pilot.utc_now() != h.FIXED_CLOCK


def test_drop_one_team_removes_first_team(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(h, "shot_rows", lambda _: {"g": {2: [(1, 0, 0, 0)], 1: [(2, 0, 0, 0)]}})
    assert h.drop_one_team(tmp_path) == {"g": {2: [(1, 0, 0, 0)]}}


def test_parse_season() -> None:
    spec = h.parse_season("2025=2025-26/x:v3r4:conditional")
    assert (spec.year, spec.directory, spec.event_source, spec.conditional) == (
        2025,
        "2025-26/x",
        "v3r4",
        True,
    )
    assert not h.parse_season("2023=a/b:v2").conditional
    for bad in ("x=a:v2", "2023=a", "2023=a:v2:other"):
        with pytest.raises(ValueError):
            h.parse_season(bad)


def test_disagreement_games_and_control() -> None:
    def row(game: str, category: str, flip: bool) -> dict[str, object]:
        return {"game_id": game, "category": category, "pbpstats_shot_type_flips": flip}

    counts = {
        "seasons": {
            "2023-regular": {
                "disagreements": [
                    row("A", "v3_placeholder", True),
                    row("B", "both_located", False),
                ],
                "unmatched_v3": [{"game_id": "A"}],
                "unmatched_shot": [],
            },
            "2024-regular": {
                "disagreements": [row("Z", "x", False)],
                "unmatched_v3": [],
                "unmatched_shot": [],
            },
        }
    }
    assert h.disagreement_games(counts, 2023) == {
        "A": ["unmatched_v3", "v3_placeholder shot_type_flip"],
        "B": ["both_located"],
    }
    pool = [f"g{i}" for i in range(20)] + ["A"]
    one = h.control_sample(pool, ["A"], 5, 1)
    assert one == h.control_sample(pool, ["A"], 5, 1)
    assert "A" not in one and len(one) == 5
    assert len(h.control_sample(pool, [], 99, 1)) == 21


def test_chart_differences_both_directions() -> None:
    base = {"g": {1: [(1, 0, 0, 0), (2, 5, 5, 0)]}, "h": {1: [(9, 1, 1, 0)]}}
    other = {"g": {1: [(2, 5, 5, 0), (3, 7, 7, 0)]}, "h": {1: [(8, 1, 1, 0)]}}
    assert h.chart_differences(base, other, {"g"}) == {
        "only_in_shotdetail": [["g", 1, 1, 0, 0, 0]],
        "only_in_v3": [["g", 1, 3, 7, 7, 0]],
    }
    assert h.chart_differences(base, base, {"g", "h"}) == {
        "only_in_shotdetail": [],
        "only_in_v3": [],
    }


def write_table(path: Path, values: list[tuple[str, int]]) -> None:
    with duckdb.connect() as con:
        con.execute("CREATE TABLE t(game_id VARCHAR, n INTEGER)")
        con.executemany("INSERT INTO t VALUES (?, ?)", values)
        location = str(path).replace("'", "''")
        con.execute(f"COPY t TO '{location}' (FORMAT parquet)")


def test_file_comparison_reports_byte_and_row_differences(tmp_path: Path) -> None:
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    write_table(a / "same.parquet", [("g1", 1)])
    write_table(b / "same.parquet", [("g1", 1)])
    write_table(a / "diff.parquet", [("g1", 1), ("g2", 2)])
    write_table(b / "diff.parquet", [("g1", 1), ("g3", 3)])
    (a / "manifest.json").write_text("{}")
    (b / "manifest.json").write_text("{}")
    (a / "only_a.json").write_text("{}")
    result = h.file_bytes_equal(a, b)
    assert result["same.parquet"] == {"identical": True}
    assert result["manifest.json"] == {"identical": True}
    assert result["only_a.json"]["identical"] is False
    logical = result["diff.parquet"]["logical"]
    assert logical["only_in_first"] == 1 and logical["only_in_first_games"] == ["g2"]
    assert logical["only_in_second_games"] == ["g3"] and logical["rows"] == [2, 2]
    summary = h.summarize({"pilot": result})
    assert summary["files_compared"] == 4 and summary["files_identical"] == 2
    assert summary["files_different"] == ["pilot/diff.parquet", "pilot/only_a.json"]


def test_seam_restores_patches_when_the_build_raises() -> None:
    shot, clock, rows_clock = pilot.shot_rows, pilot.utc_now, h.rapm_rows.utc_now
    with pytest.raises(RuntimeError), h.seam("v3"):
        raise RuntimeError("build failed")
    assert pilot.shot_rows is shot
    assert pilot.utc_now is clock
    assert h.rapm_rows.utc_now is rows_clock


def test_seam_patches_and_restores_the_rapm_rows_clock() -> None:
    original = h.rapm_rows.utc_now
    with h.seam("frozen"):
        assert h.rapm_rows.utc_now() == h.FIXED_CLOCK
    assert h.rapm_rows.utc_now is original


def test_chart_differences_counts_duplicate_rows() -> None:
    base = {"g": {1: [(1, 0, 0, 0), (1, 0, 0, 0)]}}
    other = {"g": {1: [(1, 0, 0, 0)]}}
    diff = h.chart_differences(base, other, {"g"})
    assert diff == {"only_in_shotdetail": [["g", 1, 1, 0, 0, 0]], "only_in_v3": []}
    assert h.games_with_differences(diff) == {"g"}
    assert h.games_with_differences(h.chart_differences(base, base, {"g"})) == set()
