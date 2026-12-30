from __future__ import annotations

import sys
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))

import m15_epm_next_game as ng  # noqa: E402


def test_only_the_games_that_matter_explain_a_number() -> None:
    rng = np.random.default_rng(4)
    e = pd.DataFrame(
        {"nba_id": np.tile(np.arange(60), 12), "file": np.repeat(np.arange(12), 60), "season": 2027}
    )
    e["next"], e["last"] = rng.normal(size=(2, len(e)))
    # A player's own level and a file's own level explain nothing
    e["y"] = 5.0 * e.nba_id + 3.0 * e.file + e.next + rng.normal(size=len(e))
    assert ng.explained(e, "y", ["next"])[0] == pytest.approx(0.5, abs=0.07)
    assert ng.explained(e, "y", ["last"])[0] < 0.02
    alone = pd.DataFrame({"nba_id": [99], "file": [0], "season": [2027], "next": [0.0], "last": [0.0], "y": [1.0]})  # fmt: skip
    assert ng.explained(pd.concat([e, alone]), "y", ["next"])[1] == len(e)


def test_games_are_found_from_the_morning_of_a_file(tmp_path: Path) -> None:
    days = pd.date_range("2026-11-01", periods=6)
    rows = []
    for i, day in enumerate(days):  # 1 meets 2, then 3, in turn; 2 makes more twos than 3
        other = 2 + i % 2
        for team, opponent, home in ((1, other, i < 3), (other, 1, i >= 3)):
            rows.append({"season_end": 2027, "game_date": day, "game_id": i, "team_id": team, "opponent_id": opponent, "player_id": 10 * team, "home": home, "m": 30.0,
                         "n_two_pct": 30.0 + team, "d_two_pct": 60.0, "n_three_pct": 10.0, "d_three_pct": 30.0, "n_ft_pct": 10.0, "n_turnovers": 12.0, "off_poss": 500.0})  # fmt: skip
    frame, table = pd.DataFrame(rows), tmp_path / "t.parquet"
    duckdb.sql(f"COPY (SELECT * FROM frame) TO '{table}' (FORMAT parquet)")
    assert len(frame)
    t = ng.teams(table)
    assert t[t.team == 2].two.iloc[-1] == pytest.approx(100 * 31 / 60)  # what team 1 made there
    e = pd.DataFrame({"nba_id": [10, 20], "p_mpg": 30.0})
    got = ng.around(e, days[3], ng.current(table), t).set_index("nba_id")
    assert got.team.to_dict() == {10: 1, 20: 2}
    # Team 1 plays at 3 on the file's own day, then at 2; its last game was at home
    assert got.loc[10, ["next home", "after home", "last home"]].tolist() == [0, 0, 1]
    changed = t.assign(two=t.two.where(t.gd < days[3], 0.0))
    pd.testing.assert_frame_equal(ng.around(e, days[3], ng.current(table), changed).set_index("nba_id"), got)  # fmt: skip
