"""Opening-week minutes from preseason games (#938), on synthetic seasons."""

from __future__ import annotations

import math
from pathlib import Path

import duckdb
import numpy as np
import pytest

from bil.evaluation import preseason_938 as pre


def season(regular: dict[int, list[dict[int, float]]], preseason: dict[int, list[dict[int, float]]], first: int = 1) -> pre.Season:  # noqa: E501  # fmt: skip
    games = {
        t: [(f"{t}{first:02d}{n:02d}", g) for n, g in enumerate(v)] for t, v in regular.items()
    }
    warm = {t: [(f"001{t}{n}", g) for n, g in enumerate(v)] for t, v in preseason.items()}
    day = {g: f"2020-01-{first + n:02d}" for v in games.values() for n, (g, _) in enumerate(v)}
    day |= {g: f"2019-10-{n + 1:02d}" for v in warm.values() for n, (g, _) in enumerate(v)}
    return pre.Season(regular=games, preseason=warm, day=day)


def test_career_keeps_the_last_team_and_the_order_of_games() -> None:
    old = season({1: [{7: 10.0}, {}, {}], 2: [{}, {7: 20.0, 8: 5.0}, {7: 30.0}]}, {})
    assert pre.career(old)[7] == (2, [10.0, 20.0, 30.0])
    assert pre.career(None) == {}
    # The last team is the last by date, whatever the number of the team's game.
    traded = season({1: [{}, {}, {7: 10.0}], 2: [{7: 30.0}]}, {})
    traded.day["20100"] = "2020-03-01"
    assert pre.career(traded)[7] == (2, [10.0, 30.0])


def test_candidates_come_from_earlier_games_only() -> None:
    last = {1: (10, [30.0]), 2: (10, [20.0]), 3: (10, [15.0])}
    now = season(
        {10: [{1: 30.0, 9: 5.0}, {1: 31.0}], 20: [{4: 9.0}, {3: 25.0}]},
        {10: [{1: 20.0, 5: 12.0}], 20: [{2: 18.0}]},
    )
    # Player 2 was in the other team's preseason; player 3 joins it only on the second day.
    assert pre.candidates(now, 10, 0, last, True) == {1, 3, 5}
    assert pre.candidates(now, 10, 0, last, False) == {1, 2, 3}
    assert pre.candidates(now, 10, 1, last, True) == {1, 3, 5, 9}
    later = season({10: [{}, {}, {1: 1.0}], 20: [{4: 9.0}, {3: 25.0}]}, {})
    assert 3 not in pre.candidates(later, 10, 2, last, True)


def test_the_game_itself_is_not_an_input() -> None:
    last = {1: (10, [30.0, 34.0])}
    games = [{1: 40.0}, {1: 20.0}]
    warm = {10: [{1: 10.0}, {}, {1: 24.0}]}
    row = pre.inputs(season({10: games}, warm), 10, 1, 1, last)
    other = pre.inputs(season({10: [games[0], {1: 1.0}]}, warm), 10, 1, 1, last)
    assert row == other and len(row) == pre.PLAIN + 5
    assert row[:9] == [32.0, 32.0, 2.0, 1.0, 1.0, 40.0, 40.0, 40.0, 1.0]
    assert row[pre.PLAIN :] == [pytest.approx(2 / 3), 17.0, 12.0, 24.0, 3.0]
    assert math.isnan(pre.inputs(season({10: games}, {}), 10, 0, 1, last)[pre.PLAIN])


def test_misplaced_minutes_count_unprojected_players() -> None:
    assert pre.misplaced({1: 30.0, 2: 18.0}, {1: 28.0, 3: 20.0}) == 20.0


def test_projection_removes_players_ruled_out() -> None:
    n = 7
    t = pre.Table(np.zeros((n, 1)), np.zeros(n), np.zeros(n), [(1, "10")] * n, np.arange(n))
    made = pre.projected(t, np.full(n, 30.0), {(1, "10"): {0}})[1, "10"]
    assert made.get(0, 0) == 0 and sum(made.values()) == pytest.approx(240)
    assert pre.projected(t, np.full(n, 30.0), {}) == {}  # a game outside the harness


def test_box_scores_become_shares_of_240_minutes(tmp_path: Path) -> None:
    box = tmp_path / "box.parquet"
    duckdb.execute(
        f"""COPY (SELECT * FROM (VALUES
            (2007, '0010600001', 10, 1, 14400000), (2007, '0010600003', 10, 1, 14000000),
            (2007, '0010600002', 10, 1, 7200000), (2007, '0010600002', 10, 2, 7200000),
            (2007, '0020600009', 10, 1, 600000), (2007, '0020600002', 10, 1, 600000),
            (2007, '0020600002', 10, 3, 0), (2004, '0010300001', 10, 1, 600000))
            t(season_end, game_id, team_id, player_id, played_ms)) TO '{box}'"""
    )
    made = pre.load(box)
    assert set(made) == {2006}
    assert made[2006].preseason == {10: [("0010600001", {1: 240.0}), ("0010600002", {1: 120.0, 2: 120.0})]}  # noqa: E501  # fmt: skip
    dates = tmp_path / "game.parquet"
    duckdb.execute(
        f"""COPY (SELECT * FROM (VALUES ('0020600009', '2006-11-01'), ('0020600002', '2006-11-03'),
            ('0010600002', NULL)) t(game_id, game_date)) TO '{dates}'"""
    )
    plan = tmp_path / "schedule.parquet"
    duckdb.execute(
        f"""COPY (SELECT * FROM (VALUES ('0010600001', '2006-10-09'), ('0010600002', '2006-10-12'),
            ('0020600009', '2006-12-31')) t(game_id, game_date)) TO '{plan}'"""
    )
    pre.order(made, dates, plan)
    assert [g for g, _ in made[2006].preseason[10]] == ["0010600001", "0010600002"]
    with pytest.raises(ValueError, match="without a date"):
        pre.order(pre.load(box), dates, dates)
    assert [g for g, _ in made[2006].regular[10]] == ["0020600009", "0020600002"]


def test_opening_night_reads_nothing_from_the_day_itself(monkeypatch: pytest.MonkeyPatch) -> None:
    def learner(x: pre.FloatArray, y: pre.FloatArray, now: pre.FloatArray) -> pre.FloatArray:
        return np.asarray(np.nan_to_num(now[:, pre.PLAIN + 1]) + 1)  # his preseason average

    monkeypatch.setattr(pre.em, "trees", learner)
    five = {p: 48.0 for p in range(1, 6)}
    past = season({10: [five] * 6}, {10: [five]})

    def now(today: dict[int, float]) -> pre.Season:
        made = season({10: [today]}, {10: [five, today]}, first=20)
        made.day |= {"001100": "2020-01-05", "001101": "2020-01-20"}
        return made

    first = pre.opening_night({2006: past, 2007: now(five)}, 2007, "2020-01-20", {10: {5}})
    other = pre.opening_night({2006: past, 2007: now({9: 48.0})}, 2007, "2020-01-20", {10: {5}})
    assert first == other and set(first) == {10} and 9 not in first[10]
    assert first[10].get(5, 0.0) == 0.0
    with pytest.raises(ValueError, match="has played already"):
        pre.opening_night({2006: past, 2007: now(five)}, 2007, "2020-01-21", {10: set()})
    undated = now(five)
    del undated.day["001100"]
    with pytest.raises(ValueError, match="without a date"):
        pre.opening_night({2006: past, 2007: undated}, 2007, "2020-01-20", {10: set()})


def test_a_preseason_game_after_the_forecast_is_not_read() -> None:
    now = season({10: [{1: 30.0}]}, {10: [{1: 20.0}, {5: 12.0}]})
    now.day["001101"] = "2020-01-01"  # the day of the game
    assert pre.candidates(now, 10, 0, {}, True) == {1}
    assert pre.inputs(now, 10, 0, 1, {})[pre.PLAIN :] == [1.0, 20.0, 20.0, 20.0, 1.0]
