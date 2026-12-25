"""The shot clock worked out from play-by-play (#946)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pyarrow as pa  # type: ignore[import-untyped]
import pyarrow.parquet as pq  # type: ignore[import-untyped]
import pytest

from bil.data import shot_clock_946 as sc

A, B = 1610612737, 1610612738


def act(
    clock: str, kind: str, team: int = 0, sub: str = "", said: str = "", period: int = 1
) -> dict[str, Any]:
    minutes, rest = clock.split(":")
    return {"clock": f"PT{int(minutes):02d}M{float(rest):05.2f}S", "actionType": kind, "subType": sub, "teamId": team,
            "personId": 7, "period": period, "actionNumber": 1, "shotValue": 2, "description": said}  # fmt: skip


def clocks(
    *actions: dict[str, Any], season: int = 2024
) -> list[tuple[str | None, float | None, str]]:
    game = {"gameId": "0022300001", "actions": [act("12:00", "period", sub="start"), *actions]}
    return [(s["start"], s["shot_clock"], s["clock_range"]) for s in sc.shots(game, season)]


def test_each_start_has_its_own_delay() -> None:
    assert clocks(
        act("11:48", "Made Shot", A),  # 12 seconds after the tip, less 2
        act("11:35", "Turnover", B),
        act("11:30", "Made Shot", A),
        act("11:10", "Missed Shot", B),
        act("11:08", "Rebound", A),  # counted from the miss
        act("11:00", "Free Throw", B, said="Free Throw 2 of 2"),
        act("10:50", "Made Shot", A),
    ) == [
        ("period", 14.0, "15-7"), ("turnover", 20.0, "22-18"), ("made", 8.0, "15-7"), ("free_throw", 15.0, "18-15"),
    ]  # fmt: skip


@pytest.mark.parametrize(("season", "shown"), [(2018, 21.0), (2019, 11.0)])
def test_an_offensive_rebound_gives_fourteen_seconds_since_2018_19(
    season: int, shown: float
) -> None:
    got = clocks(
        act("11:50", "Missed Shot", A),
        act("11:48", "Rebound", A),
        act("11:44", "Made Shot", A),
        season=season,
    )  # noqa: E501
    assert got[1][:2] == ("offensive_rebound", shown)


def test_a_missed_free_throw_can_be_rebounded() -> None:
    got = clocks(act("11:50", "Free Throw", A, said="MISS X Free Throw 2 of 2"), act("11:50", "Rebound", A),
                 act("11:40", "Missed Shot", A))  # fmt: skip
    assert got == [("offensive_rebound", 7.0, "15-7")]


def test_a_defensive_foul_leaves_at_least_fourteen() -> None:
    def after(clock: str) -> tuple[str | None, float | None, str]:
        return clocks(
            act("11:58", "Turnover", B),
            act(clock, "Foul", B, "Personal"),
            act("11:30", "Made Shot", A),
        )[0]

    # 11:50: 17 left, 20 seconds until the shot. 11:38: 5 left, so 14, and 8 until the shot
    assert after("11:50") == ("foul", 0.0, "4-0")
    assert after("11:38") == ("foul", 7.0, "15-7")
    own = clocks(
        act("11:58", "Turnover", B),
        act("11:38", "Foul", A, "Personal"),
        act("11:36", "Made Shot", A),
    )
    assert own[0][:2] == ("turnover", 3.0)  # not a defensive foul


def test_the_clock_is_off_at_the_end_of_a_period_and_new_in_the_next() -> None:
    got = clocks(act("00:20", "Turnover", B), act("00:05", "Missed Shot", A), act("12:00", "period", sub="start", period=2),
                 act("11:50", "Made Shot", B, period=2))  # fmt: skip
    assert got == [("turnover", 10.0, "off"), ("period", 16.0, "18-15")]


def test_a_blocked_shot_does_not_reset_the_clock() -> None:
    block = {**act("11:44", "", B), "description": "X BLOCK (1 BLK)"}
    got = clocks(
        act("11:44", "Missed Shot", A),
        block,
        act("11:43", "Rebound", A),
        act("11:42", "Made Shot", A),
    )
    assert [g[:2] for g in got] == [("period", 10.0), ("period", 8.0)]
    # The other team's rebound of a blocked shot is a new possession, and the next miss an ordinary one
    got = clocks(act("11:44", "Missed Shot", A), block, act("11:43", "Rebound", B), act("11:34", "Missed Shot", B),
                 act("11:32", "Rebound", B), act("11:30", "Made Shot", B))  # fmt: skip
    assert [g[:2] for g in got[1:]] == [("defensive_rebound", 16.0), ("offensive_rebound", 13.0)]


@pytest.mark.parametrize(
    ("period", "made", "then", "shown"),
    [(1, "00:25.5", "00:06.6", 6.1), (1, "01:20", "01:01.1", 9.1), (4, "01:20", "01:01.1", 6.1)],
)
def test_late_in_a_period_the_game_clock_stops_after_a_basket(
    period: int, made: str, then: str, shown: float
) -> None:  # noqa: E501
    got = clocks(act("12:00", "period", sub="start", period=period), act(made, "Made Shot", A, period=period),
                 act(then, "Made Shot", B, period=period))  # fmt: skip
    assert got[-1][1] == pytest.approx(shown)


def test_a_foul_before_anybody_is_known_to_have_the_ball_is_the_defenses() -> None:
    got = clocks(act("11:41", "Foul", B, "Personal"), act("11:38", "Missed Shot", A))
    assert got == [("foul", 12.0, "15-7")]


def test_the_tip_of_an_overtime_starts_the_clock_but_a_later_one_does_not() -> None:
    start = act("05:00", "period", sub="start", period=5)
    tip, shot = act("05:00", "Jump Ball", A, period=5), act("04:48", "Made Shot", A, period=5)
    assert clocks(start, tip, shot) == [("period", 14.0, "15-7")]
    assert clocks(start, tip, act("04:50", "Jump Ball", A, period=5), shot) == [
        (None, None, "unknown")
    ]


def test_what_cannot_be_known_is_said() -> None:
    # A jump ball during play, a retained ball after a flagrant foul, and a shot by the team without the ball
    assert clocks(act("11:40", "Jump Ball", A), act("11:35", "Made Shot", A)) == [
        (None, None, "unknown")
    ]
    assert clocks(act("11:58", "Turnover", B), act("11:50", "Free Throw", A, said="Free Throw Flagrant 2 of 2"),
                  act("11:45", "Made Shot", A)) == [(None, None, "unknown")]  # fmt: skip
    assert clocks(act("11:58", "Turnover", B), act("11:50", "Made Shot", B)) == [
        (None, None, "unknown")
    ]


def test_the_check_uses_odd_games_and_counts_what_it_leaves_out(tmp_path: Path) -> None:
    rows, truth = [], []
    for game in ("0022600001", "0022600002"):
        # The report has 24 for the fourth and nothing for the fifth; the sixth runs though called off
        for i, true in enumerate([10.0, 20.0, 5.0, 24.0, None, 8.0]):
            shown = (true or 0.0) + (1.0 if game.endswith("2") else 0.0)
            rows.append({"game_id": game, "season_end": 2027, "period": 1, "clock_s": 600.0, "action": i, "player_id": 7,
                         "start": "made", "shot_clock": shown, "clock_range": "off" if i == 5 else sc.label(shown, 600)})  # fmt: skip
            if true is not None:
                truth.append({"game_id": game, "period": 1, "shooter_player_id": 7, "ngss_event_id": i, "shot_clock": true})  # noqa: E501  # fmt: skip
    pq.write_table(pa.Table.from_pylist(rows), tmp_path / "shots.parquet")
    pq.write_table(pa.Table.from_pylist(truth), tmp_path / "report.parquet")
    got = sc.check(tmp_path / "report.parquet", tmp_path)
    assert got["left_over_delay_in_even_games"] == {"made": [3, 1.0, 1.0]}
    odd = got["odd_games"]
    counts = ("attempts", "in_report", "clock_running", "estimated_off_or_unknown", "comparable")
    assert [odd[k] for k in counts] == [6, 5, 4, 1, 3]
    assert (odd["mean_error"], odd["same_range"], odd["same_range_of_all_running"]) == (0, 1, 0.75)
    assert odd["estimated_off_and_true"] == [1, 0]
