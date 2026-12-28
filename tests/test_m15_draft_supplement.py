"""Synthetic draft checks with no player data or HTTP."""

import hashlib
import json
import runpy
from pathlib import Path

import duckdb
import pytest

mod = runpy.run_path(str(Path(__file__).parents[1] / "scripts/m15_draft_supplement.py"))


@pytest.fixture
def draft():
    rows = [
        (
            n,
            f"Player {n}",
            2027,
            1 + (n - 1) // 30,
            1 + (n - 1) % 30,
            n,
            "Draft",
            100,
            "City",
            "Team",
            "ABC",
            "College",
            "School",
            1,
        )
        for n in range(1, 61)
    ]
    official = {
        "resultSets": [
            dict(
                name="DraftHistory",
                headers=mod["COLUMNS"],
                rowSet=[(*r[:2], "2026", *r[3:]) for r in rows],
            )
        ]
    }
    return rows, official


@pytest.mark.parametrize("index,value", [(0, 2), (2, 2026), (5, 2), (7, 999)])
def test_disagreement(draft, index, value):
    rows, official = draft
    row = list(rows[0])
    row[index] = value
    rows[0] = tuple(row)
    with pytest.raises(ValueError):
        mod["reconcile"](rows, official)


def test_build(tmp_path, draft, monkeypatch):
    rows, official = draft
    raw = tmp_path / "draft_2027.parquet"
    columns = mod["COLUMNS"]
    with duckdb.connect() as db:
        db.execute(
            "create table draft as select " + ",".join("? as " + name for name in columns), rows[0]
        )
        db.executemany(
            "insert into draft values (" + ",".join("?" for _ in columns) + ")", rows[1:]
        )
        db.execute("copy draft to ? (format parquet)", [str(raw)])
    nba = tmp_path / "official.json"
    nba.write_text(json.dumps(official))
    build = mod["build"]
    for key, p in [("OFFICIAL", nba), ("MIRROR", raw)]:
        monkeypatch.setitem(build.__globals__, key, hashlib.sha256(p.read_bytes()).hexdigest())
    (tmp_path / "manifest.json").write_text(
        json.dumps({"assets": [{"path": raw.name, "sha256": build.__globals__["MIRROR"]}]})
    )
    out = tmp_path / "output.parquet"
    build(tmp_path, nba, out)
    with duckdb.connect() as db:
        assert db.execute(
            """select count(distinct player_id),min(draft_year),max(draft_year),count(available_at)
            from read_parquet(?)""",
            [str(out)],
        ).fetchone() == (60, 2026, 2026, 60)
    with pytest.raises(FileExistsError):
        build(tmp_path, nba, out)
    with monkeypatch.context() as patch:
        patch.setitem(build.__globals__, "MIRROR", "0" * 64)
        with pytest.raises(ValueError, match="draft vintage"):
            build(tmp_path, nba, tmp_path / "new.parquet")
        assert not (tmp_path / "new.parquet").exists()
    nba.write_text("{}")
    with pytest.raises(ValueError, match="official vintage"):
        build(tmp_path, nba, tmp_path / "other.parquet")
