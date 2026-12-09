"""#433 diagnostic: Basketball-Reference box possession estimate replaces NBA poss."""

from __future__ import annotations

import sys
from pathlib import Path

import duckdb
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import bpm_possession_variant as pv  # noqa: E402


def test_estimate_replaces_team_and_player_possessions(tmp_path: Path) -> None:
    db = duckdb.connect()
    db.execute(
        "CREATE TABLE logs (game_id VARCHAR, team_id BIGINT, opp_team_id BIGINT, fga DOUBLE, "
        "fgm DOUBLE, fta DOUBLE, oreb DOUBLE, dreb DOUBLE, tov DOUBLE, min DOUBLE);"
        "INSERT INTO logs VALUES "
        "('0021600001', 1, 2, 80, 40, 20, 10, 30, 12, 48), "
        "('0021600001', 2, 1, 90, 45, 10, 12, 35, 15, 48), "
        "('0011600001', 1, 2, 99, 50, 9, 9, 9, 9, 48)"  # preseason: ignored
    )
    team_box = tmp_path / "team.parquet"
    db.execute(f"COPY logs TO '{team_box}' (FORMAT parquet)")
    db.execute(
        "CREATE TEMP TABLE tg (g VARCHAR, team BIGINT, poss DOUBLE, opp_poss DOUBLE);"
        "INSERT INTO tg VALUES ('0021600001', 1, 100, 100), ('0021600001', 2, 100, 100);"
        "CREATE TEMP TABLE bd (g VARCHAR, team BIGINT, player BIGINT, min DOUBLE, poss DOUBLE);"
        "INSERT INTO bd VALUES ('0021600001', 1, 7, 24, 50), ('0021600001', 2, 8, 12, 25)"
    )
    db.execute(pv.ESTIMATE_SQL.format(team_box=f"'{team_box}'", regular=pv.REGULAR))
    side1 = 80 + 0.4 * 20 - 1.07 * 10 / (10 + 35) * (80 - 40) + 12
    side2 = 90 + 0.4 * 10 - 1.07 * 12 / (12 + 30) * (90 - 45) + 15
    est = 0.5 * (side1 + side2)
    tg = db.execute("SELECT team, poss, opp_poss FROM tg ORDER BY team").fetchall()
    assert tg[0][1] == pytest.approx(est) and tg[0][2] == pytest.approx(est)
    assert tg[1][1] == pytest.approx(est)
    bd = dict(db.execute("SELECT player, poss FROM bd").fetchall())
    assert bd[7] == pytest.approx(est * 24 / 48)  # Poss x MP / (team MP / 5), per-slot minutes
    assert bd[8] == pytest.approx(est * 12 / 48)
