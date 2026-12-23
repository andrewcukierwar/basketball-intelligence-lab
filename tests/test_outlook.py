"""Rest-of-season projections (#799)."""

import json
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("duckdb")

import duckdb

from bil.evaluation import m13_outlook as study
from bil.live import outlook


@pytest.fixture
def db() -> duckdb.DuckDBPyConnection:
    """Team 1 plays ten games. Player 5 misses the 7th and 8th, and player 6 comes in the 10th."""
    made = duckdb.connect()
    stats = (*study.COUNTS, *study.SHOTS)
    made.execute(
        "CREATE TABLE logs (season INT, game_id VARCHAR, day DATE, team_id BIGINT, "
        f"player_id BIGINT, m DOUBLE, {', '.join(f'{s} DOUBLE' for s in stats)})"
    )
    for n in range(10):
        for p, m in ((5, 20.0 + n), (6, 15.0), (9, 30.0)):
            if (p == 5 and n in (6, 7)) or (p == 6 and n < 9):
                continue
            made.execute(
                f"INSERT INTO logs VALUES (2020, ?, ?, 1, ?, ?, {', '.join('?' * len(stats))})",
                [str(n), date(2021, 1, 1) + timedelta(days=n), p, m, *[2.0] * len(stats)],
            )
    made.execute("INSERT INTO logs SELECT 2019, game_id, day - 365, 1, 9, 12, "
                 f"{', '.join(stats)} FROM logs WHERE player_id = 9")  # fmt: skip
    return made


def test_facts_use_only_earlier_days(db: duckdb.DuckDBPyConnection) -> None:
    cut = date(2021, 1, 9)  # after eight games
    f = study.facts(db, 2020, cut)
    assert f["player_id"].tolist() == [5, 9]
    assert f["games"].tolist() == [6, 8] and f["team_played"].tolist() == [8, 8]
    assert f["streak"].tolist() == [2, 0] and f["last10"].tolist() == [6, 8]
    assert f["season"].tolist() == [22.5, 30.0]
    assert f["games_before"].tolist() == [0, 10] and f["before"].tolist() == [0, 12]
    db.execute("DELETE FROM logs WHERE season = 2020 AND day >= ?", [cut])
    again = study.facts(db, 2020, cut)
    assert all(np.array_equal(f[k], again[k]) for k in f)


def test_inputs_and_fit(db: duckdb.DuckDBPyConnection) -> None:
    minutes, share = study.inputs(study.facts(db, 2020, date(2021, 1, 9)))
    assert minutes.shape == (2, len(study.MINUTES)) and share.shape == (2, len(study.SHARE))
    named = dict(zip(study.SHARE, share.T.tolist(), strict=True))
    assert named["missing"] == [1, 0] and named["share"] == [0.75, 1.0]
    rng = np.random.default_rng(1)
    x = np.column_stack([np.ones(60), rng.normal(size=60)])
    beta = study.fit(x, x @ [2.0, -1.0], np.ones(60))
    assert beta == pytest.approx([2.0, -1.0], abs=1e-3)


def test_the_saved_coefficients_fit_the_code() -> None:
    held = json.loads(outlook.SETTINGS.read_text())
    assert held["columns"] == {"minutes": list(study.MINUTES), "share": list(study.SHARE)}
    assert {k: len(v) for k, v in held["coefficients"].items()} == {
        "minutes": len(study.MINUTES), "share": len(study.SHARE),
    }  # fmt: skip


def test_schedule_and_teams(tmp_path: Path) -> None:
    with duckdb.connect() as db:
        db.execute(f"""COPY (SELECT * FROM (VALUES
            ('0022600001', '2026-12-21', 1, 2), ('0022600002', '2026-12-22', 1, 2),
            ('0022600003', '2026-12-28', 1, 3), ('0022600004', '2026-12-29', 1, 3),
            ('0012600005', '2026-12-29', 1, 3), ('0022600006', '2026-12-29', 0, 0))
            v(game_id, game_date, home_team_id, away_team_id))
            TO '{tmp_path}/schedule.parquet' (FORMAT parquet)""")
        db.execute(f"""COPY (SELECT * FROM (VALUES (5, 1), (6, 1), (6, 2)) v(player_id, team_id))
            TO '{tmp_path}/rosters.parquet' (FORMAT parquet)""")
    left, week = outlook.schedule(tmp_path, date(2026, 12, 22))
    assert left == {1: 3, 2: 1, 3: 2} and week == {1: 2, 2: 1, 3: 1}
    assert outlook.teams(tmp_path) == {5: 1}
