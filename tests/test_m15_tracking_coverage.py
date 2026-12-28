"""Synthetic vintage and roster boundary tests for #1003."""

import hashlib
import json
import runpy
from datetime import UTC, datetime, timedelta
from pathlib import Path

import duckdb
import pytest

coverage = runpy.run_path(str(Path(__file__).parents[1] / "scripts/m15_tracking_coverage.py"))[
    "coverage"
]
AT = datetime(2024, 1, 1, tzinfo=UTC)


@pytest.fixture
def snapshot(tmp_path):
    f = tmp_path / "tracking.parquet"
    with duckdb.connect() as db:
        db.execute(
            """copy (select * from (values
        (1,10,7,true,1,0,0,0,0),
        (2,11,7,false,1,1,1,1,1),
        (3,11,7,true,0,1,1,1,1),
        (4,11,7,true,1,1,1,1,1))
        t(game_id,team_id,player_id,filled,played_ms,touches,passes,distance,speed))
        to ? (format parquet)""",
            [str(f)],
        )
    f.with_suffix(".manifest.json").write_text(
        json.dumps(
            dict(
                built_at=AT.isoformat(),
                rows=4,
                output_sha256=hashlib.sha256(f.read_bytes()).hexdigest(),
            )
        )
    )
    return f


@pytest.mark.parametrize("delta", [-1, 0, 1])
def test_join(snapshot, delta):
    with duckdb.connect() as db:
        db.execute(
            """create table targets as select * from (values (4,11,7),(4,10,7),(4,10,8)) t(game_id,team_id,player_id)"""
        )
        coverage(db, snapshot, AT + timedelta(seconds=delta))
        rows = db.execute("""select prior_games,touch_games,pass_games,movement_games,other_team_games
                      from tracking_coverage order by player_id,team_id""").fetchall()
        n = int(delta >= 0)
        assert rows == [(n, n, n, 0, 0), (n, n, n, 0, n), (0, 0, 0, 0, 0)]


def test_duplicate_and_hash(snapshot):
    with duckdb.connect() as db:
        db.execute(
            """create table targets as select * from (values (4,11,7),(4,11,7)) t(game_id,team_id,player_id)"""
        )
        with pytest.raises(ValueError, match="target keys"):
            coverage(db, snapshot, AT)
        snapshot.write_bytes(b"changed")
        with pytest.raises(ValueError, match="hash"):
            coverage(db, snapshot, AT)
