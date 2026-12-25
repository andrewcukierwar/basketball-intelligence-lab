"""Timing, matchup orientation, shrinkage and isolated grading for #974."""

from datetime import date

import duckdb
import numpy as np
import pytest

from bil.evaluation import pressure_974 as replay
from bil.models import pressure_974 as m
from bil.models.m12_direct_margin_v2 import GameExampleV2 as Game


def game(i, day):
    return Game(i, str(i), 2023, date(2023, 11, day), "h", "a", False, 2.0, 0.0, 0.0, 100.0)


def test_only_earlier_days_and_no_last_day_outcome_needed():
    games = [game(1, 1), game(2, 1), game(3, 3)]
    minutes = {
        (g.game_id, t): dict.fromkeys(range(start, start + 8), 30.0)
        for g in games
        for t, start in [("h", 0), ("a", 10)]
    }
    history = {
        (i, t): side
        for i in [1, 2]
        for t, side in [
            ("h", m.Side(8, 0.5, {0: (20.0, 2)})),
            ("a", m.Side(5, -0.5, {10: (30.0, 0)})),
        ]
    }
    x = m.features(games, minutes, history)
    np.testing.assert_array_equal(x[:2], np.zeros((2, 4)))
    assert x[2, :3] == pytest.approx([6 / 9, 2 / 9, -10 * 30 / 48])
    assert x[2, 3] > 0
    assert m.features(games[:2], minutes, {}).tolist() == x[:2].tolist()
    minutes[3, "h"][0] = 0
    with pytest.raises(ValueError, match="rotation"):
        m.features(games, minutes, history)


def test_expiry_and_screen_shrinkage():
    player = m.Player()
    player.update(10, 30.0, 2, 0.02)
    assert player.project(130, 15)[0] == 30
    assert player.project(140, 15) == pytest.approx((15, 36 * 0.7 / 415))


def test_training_and_scaling_are_past_only():
    x = np.array([[-1.0], [1.0], [2.0], [3.0], [4.0]])
    seasons = np.array([2019, 2019, 2020, 2020, 2021])
    y = x[:, 0].copy()
    expected = m.corrections(x, seasons, y)
    assert expected[2] == pytest.approx(4 / (3000 * (1 + 1e-6) ** 2 + 2))
    y[2:] = 1000
    x[-1] = 1e8
    np.testing.assert_array_equal(m.corrections(x, seasons, y)[:4], expected[:4])


def test_clock_boundary_absent_hustle_and_past_season_filter(tmp_path):
    shots, box, hustle = (tmp_path / f"{k}.parquet" for k in ["shots", "box", "hustle"])
    with duckdb.connect() as db:
        db.execute(
            f"COPY (SELECT * FROM (VALUES ('0021800001',1,2019,7,true,true), ('0021800001',1,2019,8,true,false),('0022500001',1,2026,5,true,true)) t(game_id,team_id,season_end,shot_clock,three,made)) TO '{shots}'"
        )
        db.execute(
            f"COPY (SELECT '0021800001' game_id, 1 team_id,2019 season_end, 12 player_id,600000 played_ms) TO '{box}'"
        )
        db.execute(
            f"COPY (SELECT '0021800001' game_id, 3 person_id, 1 hus_screen_assists) TO '{hustle}'"
        )
    result = replay.load_history(shots, box, hustle, 2024)
    assert result == {(21800001, "1"): m.Side(1, 0.28, {12: (10.0, 0)})}


def test_unfinished_game_is_not_a_label(tmp_path, monkeypatch):
    from dataclasses import replace

    g = replace(game(1, 1), day=date(2026, 12, 23), season=2026)
    later = replace(g, game_id=2, day=date(2026, 12, 25))
    monkeypatch.setattr(replay, "SIZES", {k: int(k == 2026) for k in range(2018, 2027)})
    schedule = tmp_path / "schedule.parquet"
    with duckdb.connect() as db:
        db.execute(
            f"COPY (SELECT '0020000001' game_id, '2026-12-23' game_date, 'h' home_team_id, 'a' away_team_id, 100 home_pts,98 away_pts) TO '{schedule}'"
        )
    g = replace(g, game_id=20000001)
    assert replay.cohort([g, later], schedule, 2026) == [g]
    with pytest.raises(ValueError, match="unfinished"):
        replay.cohort([replace(g, margin=-1.0)], schedule, 2026)


def test_december_23_correction_requires_schedule_confirmation(tmp_path, monkeypatch):
    from dataclasses import replace

    g = replace(game(22600432, 1), day=replay.END, season=2026, margin=-11.0)
    monkeypatch.setattr(replay, "SIZES", {k: int(k == 2026) for k in range(2018, 2027)})
    for points in [96, 97]:
        schedule = tmp_path / f"{points}.parquet"
        with duckdb.connect() as db:
            db.execute(
                f"COPY (SELECT '0022600432' game_id, '2026-12-23' game_date, 'h' home_team_id, 'a' away_team_id, {points} home_pts,104 away_pts) TO '{schedule}'"
            )
        if points == 96:
            assert replay.cohort([g], schedule, 2026) == [replace(g, margin=-8.0)]
        else:
            with pytest.raises(ValueError, match="unfinished"):
                replay.cohort([g], schedule, 2026)


def test_readable_fits_only_on_earlier_weeks():
    from dataclasses import replace

    from bil.evaluation.readable_975 import readable

    history = [replace(game(1, 1), season=2019, day=date(2019, 11, 1))]
    current = [
        replace(game(i + 2, 1), season=2026, day=date(2026, 11, d)) for i, d in enumerate([2, 3, 9])
    ]
    gaps = {i: 2.0 for i in range(1, 5)}
    p = readable(history + current, gaps)
    current[0] = replace(current[0], margin=-85.0)
    q = readable(history + current, gaps)
    assert p[2] == q[2] and p[3] == q[3] and p[4] != q[4]


def test_displayed_margins_are_signed_and_unique(tmp_path):
    from pathlib import Path
    from runpy import run_path

    read = run_path(str(Path(__file__).parents[1] / "scripts/pressure_974_benchmarks.py"))[
        "displayed"
    ]
    path = tmp_path / "external.csv"
    row = "2026-11-01,AAA,BBB,BBB,7\n"
    path.write_text(
        "date,home,away,favorite,predicted_margin\n" + row + "2026-11-02,BBB,AAA,BBB,1\n"
    )
    assert read(path) == {("2026-11-01", "AAA", "BBB"): -7.0, ("2026-11-02", "BBB", "AAA"): 1.0}
    path.write_text(path.read_text() + row)
    with pytest.raises(ValueError, match="duplicate"):
        read(path)
