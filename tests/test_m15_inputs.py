"""The M15 input checks: later rows, missing values and schedule clocks, on invented data."""

import sys
from datetime import date
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))

import m15_future_rows as future
import m15_lineage as lineage
import m15_schedule_features as schedule


def _team(folder: Path, rows: list[tuple[str, int, float]]) -> None:
    folder.mkdir(exist_ok=True)
    frame = pd.DataFrame(rows, columns=["game_date", "team_id", "team_o_resid"])
    frame["game_date"] = pd.to_datetime(frame.game_date)
    duckdb.from_df(frame.assign(season_end=2027)).write_parquet(
        str(folder / "team_apex_daily_2027.parquet")
    )


def test_a_changed_or_lost_earlier_row_is_found_and_rounding_is_not(tmp_path: Path) -> None:
    old, new = tmp_path / "old", tmp_path / "new"
    _team(old, [("2026-12-01", 1, 1.0), ("2026-12-01", 2, 1.0), ("2026-12-09", 1, 1.0)])
    _team(new, [("2026-12-01", 1, 1.0 + 1e-14), ("2026-12-01", 2, 1.0), ("2026-12-09", 1, 5.0)])
    day = date(2026, 12, 5)
    same = future.compare(old, new, "team_apex_daily", day)
    assert same == {"rows": 2, "differ": 0, "only_in_bundle": 0, "only_in_rebuild": 0}
    assert future.compare(old, new, "team_apex_daily", day, through=False)["differ"] == 1
    _team(new, [("2026-12-01", 1, 1.1), ("2026-12-02", 1, 1.0)])
    found = future.compare(old, new, "team_apex_daily", day)
    assert (found["differ"], found["only_in_bundle"], found["only_in_rebuild"]) == (1, 1, 1)


def test_missing_values_stay_missing_in_the_lineage_build() -> None:
    with duckdb.connect() as db:
        proxy = lineage.KeepMissing(db)
        proxy.execute("CREATE TABLE t AS SELECT NULL::DOUBLE AS a, 0.0 AS b")
        sql = "COPY (SELECT coalesce(a,0)::FLOAT a,coalesce(b,0)::FLOAT b FROM t) TO '/dev/null'"
        proxy.execute(sql)
        assert proxy.changed == 2


def _games(zones: list[str], days: list[int]) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "game_id": [str(i) for i in range(len(zones))],
            "team_id": 1,
            "game_date": [pd.Timestamp(2024, 1, d) for d in days],
            "timezone": zones,
            "three_in_four": [None] + [True] * (len(zones) - 1),
            "four_in_six": False,
        }
    )


def test_the_body_clock_follows_one_hour_a_day() -> None:
    west, east = "America/Los_Angeles", "America/New_York"
    found = schedule.team_clocks(_games([west, east, east, west], [1, 2, 3, 10]))
    assert found.moved_east.tolist() == [0, 3, 0, 0]
    assert found.moved_west.tolist() == [0, 0, 0, 3]
    assert found.body_behind.tolist() == [0, 2, 1, 0]
    assert found.body_ahead.tolist() == [0, 0, 0, 0]  # seven days are enough
    assert found.three_in_four.tolist() == [0, 1, 1, 1]


def test_new_inputs_start_from_zero_and_leave_the_captured_design_alone() -> None:
    inputs = {
        "x_design": np.ones((2, 2, 1)),
        "names": ["base"],
        "b0": np.ones((2, 1)),
        "prior_sd": np.ones(1),
    }
    out = schedule.extended(
        inputs, {"moved_east": np.array([[3.0, 1.0], [0.0, 2.0]])}, ["moved_east"]
    )
    assert out["x_design"][:, :, 1].tolist() == [[2.0, 4.0], [-2.0, 2.0]]  # margin, total
    assert out["b0"][:, 1].tolist() == [0, 0] and out["prior_sd"][1] == schedule.PRIOR_SD
    assert inputs["x_design"].shape == (2, 2, 1) and inputs["names"] == ["base"]


def test_a_better_arm_is_negative() -> None:
    found = schedule.interval(np.ones(9), np.full(9, 4.0), np.repeat(["a", "b", "c"], 3))
    assert found == pytest.approx([-1, -1, -1])


def test_minutes_inputs_change_only_from_the_chosen_day() -> None:
    day = date(2024, 2, 1)
    games = pd.DataFrame(
        {
            "game_id": ["a", "b", "c"],
            "game_date": pd.to_datetime(["2024-01-31", "2024-02-01", "2024-02-02"]),
        }
    )
    box = pd.DataFrame(
        {
            "game_id": list("aaabbbccc"),
            "team_id": 1,
            "player_id": [1, 2, 3] * 3,
            "minutes": [36.0, 24.0, 12.0] * 3,
        }
    )
    app = box[["game_id", "team_id", "player_id"]].assign(started=[True, False, False] * 3)
    inj = pd.DataFrame({"game_id": ["a", "b", "c"], "team_id": 1, "player_id": 1})
    data = {"games": games, "box": box, "app": app, "inj": inj}
    new = future.alter_minutes_inputs(data, day)
    assert new["box"].minutes.tolist() == [36.0, 24.0, 12.0] + [12.0, 24.0, 36.0] * 2
    assert new["app"].started.tolist() == [True, False, False] + [False, True, True] * 2
    assert new["inj"].game_id.tolist() == ["a", "b"]
    assert box.minutes.tolist() == [36.0, 24.0, 12.0] * 3

    x = box.assign(minutes=[np.nan, *box.minutes[1:]])
    same = {"rows": 9, "differ": 0, "only_in_bundle": 0, "only_in_rebuild": 0}
    assert future.same_rows(x, x.copy(), ["minutes"]) == same
    assert future.same_rows(x, box, ["minutes"])["differ"] == 1
    assert future.same_rows(x[1:], x[:-1], ["minutes"]) == {
        "rows": 7,
        "differ": 0,
        "only_in_bundle": 1,
        "only_in_rebuild": 1,
    }
