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


def table(tmp_path: Path, games: list[tuple[str, int, int]]) -> Path:
    """Home against away on each date; a team makes 30 twos of 60 and one more for its number."""
    rows = []
    for i, (day, one, two) in enumerate(games):
        for team, opponent, home in ((one, two, True), (two, one, False)):
            rows.append({"season_end": 2027, "game_date": pd.Timestamp(day), "game_id": i, "team_id": team, "opponent_id": opponent, "player_id": 10 * team, "home": home, "m": 30.0,
                         "n_two_pct": 30.0 + team, "d_two_pct": 60.0, "n_three_pct": 10.0, "d_three_pct": 30.0, "n_ft_pct": 10.0, "n_turnovers": 12.0, "off_poss": 500.0})  # fmt: skip
    frame, to = pd.DataFrame(rows), tmp_path / "t.parquet"
    duckdb.sql(f"COPY (SELECT * FROM frame) TO '{to}' (FORMAT parquet)")
    assert len(frame)
    return to


def test_games_are_found_from_the_morning_of_a_file(tmp_path: Path) -> None:
    to = table(tmp_path, [("2026-11-01", 5, 2), ("2026-11-02", 6, 3), ("2026-11-03", 7, 4), ("2026-11-05", 1, 2),
                          ("2026-11-06", 1, 3), ("2026-11-08", 4, 1), ("2026-12-01", 5, 1)])  # fmt: skip
    t, played, day = ng.teams(to), ng.current(to), pd.Timestamp("2026-11-06")
    assert t[t.team == 2].two.iloc[0] == pytest.approx(100 * 35 / 60)  # what team 5 made there
    e = pd.DataFrame({"nba_id": [10, 20], "p_mpg": 30.0})
    got = ng.around(e, day, played, t).set_index("nba_id")
    # Team 1: at home to 3 on the file's own day, then at 4; last at home to 2
    assert got.loc[10, ["next home", "after home", "last home"]].tolist() == [1, 0, 1]
    known = t[t.gd < day].groupby("team").two.last()
    for g, opponent in (("next", 3), ("after", 4), ("last", 2)):
        assert got.loc[10, f"{g} two"] == pytest.approx(known[opponent] - known.mean())
    assert known[[2, 3, 4]].nunique() == 3
    assert got.loc[20, ["next home", "next two"]].isna().all()  # team 2 has no game ahead
    late = ng.around(e, pd.Timestamp("2026-11-09"), played, t).set_index("nba_id")
    assert pd.isna(late.loc[10, "next home"])  # three weeks away
    # Nothing known on the morning of the file depends on later results
    changed = t.assign(two=t.two.where(t.gd < day, 0.0))
    pd.testing.assert_frame_equal(ng.around(e, day, played, changed).set_index("nba_id"), got)


def test_in_october_a_player_belongs_to_his_new_team(tmp_path: Path) -> None:
    to = table(tmp_path, [("2026-04-10", 1, 2), ("2026-10-22", 3, 4)])
    played = ng.current(to)
    played.loc[(played.nba_id == 30), "nba_id"] = 10  # who was with 1 plays for 3
    e = pd.DataFrame({"nba_id": [10], "p_mpg": 30.0})
    assert ng.around(e, pd.Timestamp("2026-10-20"), played, ng.teams(to)).team.tolist() == [3]


def test_only_those_who_sat_out_count(tmp_path: Path) -> None:
    rng = np.random.default_rng(2)
    n, days = 240, pd.date_range("2026-12-14", periods=3)
    team = np.arange(n) % 12
    parts = []
    for day in days:
        x = {f"next {c}": rng.normal(size=12)[team] for c in ("home", *ng.RATES)}
        e = pd.DataFrame({"nba_id": np.arange(n), "file": day, "team": team} | x)
        parts.append(e.assign(y=np.arange(n) + 2 * e["next two"] + rng.normal(0, 0.1, n)))
    e = pd.concat(parts, ignore_index=True)
    t = pd.DataFrame([{"team": k, "gd": d} for d in days for k in range(10)])  # two teams are idle
    played = pd.DataFrame([{"nba_id": i, "gd": d} for d in days for i in range(n // 2)])
    # One who sat out for a team that counts is missing from a file; the others keep their team
    e.loc[(e.file == days[0]) & (e.nba_id == n // 2 + 3), "y"] = np.nan
    e.loc[e.nba_id < n // 2, "y"] += rng.normal(0, 50, (e.nba_id < n // 2).sum())
    e.loc[e.team >= 10, "y"] += rng.normal(0, 50, (e.team >= 10).sum())
    got = ng.sitting(e, played, t, "y")
    assert got["players"] == 2 * 100 - 1 and got["team days"] == 20 and got["pairs of files"] == 2
    assert got["explained"] > 0.99 and got["mates"] > 0.99 and abs(got["mates, without it"]) < 0.3
