"""Preseason box scores from the unlicensed copy (#938)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pyarrow as pa  # type: ignore[import-untyped]
import pyarrow.parquet as pq  # type: ignore[import-untyped]
import pytest

from bil.data import preseason_gap_938 as gap

Row = dict[str, Any]


def _row(game: str, team: str, player: int, kind: str = "preseason") -> Row:
    row: Row = dict.fromkeys(gap.FIELDS.values(), 1)
    return row | {
        "game_id": game, "team": team, "player_id": player, "season_type": kind, "minutes": 12.0,
        "game_date": "2019-10-05",
    }  # fmt: skip


def _month(year: str) -> list[Row]:
    return [_row(f"001{year}00001", team, i) for i, team in enumerate(gap.TEAM_IDS)]


def test_the_thirty_teams_have_their_own_ids() -> None:
    assert len(set(gap.TEAM_IDS.values())) == len(gap.TEAM_IDS) == 30


@pytest.mark.parametrize(
    ("problem", "message"),
    [("missing", "thirty"), ("twice", "two lines"), ("season", "not a preseason game")],
)
def test_a_wrong_month_is_refused(problem: str, message: str) -> None:
    rows = _month("19")
    if problem == "missing":
        rows.pop()
    elif problem == "twice":
        rows.append(rows[0])
    else:
        rows.append(_row("0021900001", "BOS", 99))
    with pytest.raises(ValueError, match=message):
        gap.lines(rows, 2020)


def _raw(folder: Path, regular: bool) -> Path:
    folder.mkdir()
    (folder / "COMMIT").write_text("abc\n")
    sums = []
    for month, end in gap.FILES.items():
        rows = [*_month(str(end - 1)[2:]), _row(f"001{end - 2001}00001", "ADL", 77)]
        if regular:
            rows.append(_row(f"002{end - 2001}00001", "BOS", 1, "regular"))
        lines = [{"columns": list(rows[0])}, *([*r.values()] for r in rows)]
        text = "\n".join(json.dumps(x) for x in lines) + "\n"
        (folder / f"{month}.jsonl").write_text(text)
        sums.append(f"{hashlib.sha256(text.encode()).hexdigest()}  {month}.jsonl")
    (folder / "SHA256SUMS").write_text("\n".join(sums) + "\n")
    return folder


def test_build_uses_only_nba_preseason_rows_of_the_listed_files(tmp_path: Path) -> None:
    box = tmp_path / "box.parquet"
    fields = {"game_id": pa.string(), "season_end": pa.int64(), "team_id": pa.int64()}
    names = {"played_ms": pa.int64(), **dict.fromkeys(gap.FIELDS, pa.int64()), "other": pa.string()}
    pq.write_table(pa.schema(fields | names).empty_table(), box)
    made = {}
    for regular in (False, True):
        raw = _raw(tmp_path / f"raw{regular}", regular)
        manifest = gap.build(raw, box, tmp_path / f"out{regular}")
        assert (manifest["license"], manifest["lines"]) == (None, 60)
        assert manifest["games"] == {"19": 1, "26": 1}
        made[regular] = pq.read_table(tmp_path / f"out{regular}" / "box.parquet").to_pylist()
    assert made[False] == made[True]
    assert {r["played_ms"] for r in made[True]} == {720_000}
    (raw / "2019-10.jsonl").write_text("changed")
    with pytest.raises(ValueError, match="approved file"):
        gap.build(raw, box, tmp_path / "again")
