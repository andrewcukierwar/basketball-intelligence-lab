"""Dated dashboards and the single games between them (#936, #946), on synthetic snapshots."""

from __future__ import annotations

from collections import Counter
from datetime import UTC, date, datetime
from typing import Any

import pytest

from bil.data import dashboard_history as dh

NOTHING = dict.fromkeys(dh.ADDS["possessions"], 0)


def snap(day: int, games: int, minutes: float, points: int, touches: int = 0) -> dh.Snapshot:
    row = {"GP": games, "MIN": minutes, **NOTHING, "POINTS": points, "TOUCHES": touches}
    return datetime(2026, 11, day, 13, tzinfo=UTC), {1: {**row, "PTS_PER_TOUCH": 0.4}}


def game(day: int, minutes: float, points: int) -> dh.Played:
    return dh.Played(date(2026, 11, day), f"g{day}", minutes, (points, 0, 0, 0, 0, 0))


def run(snapshots: list[dh.Snapshot], *games: dh.Played) -> tuple[list[dict[str, Any]], Counter[str]]:  # noqa: E501  # fmt: skip
    tally: Counter[str] = Counter()
    return dh.differences("possessions", snapshots, {1: list(games)}, tally), tally


def test_a_game_is_known_by_its_own_numbers_whatever_the_delay() -> None:
    # The first game appears a day late, the second the next morning. Both have 30 minutes.
    snapshots = [snap(23, 1, 30, 15, 36), snap(24, 2, 60, 21, 77)]
    rows, tally = run(snapshots, game(21, 29.6, 15), game(23, 29.7, 6))
    assert [(r["game_id"], r["points"], r["touches"]) for r in rows] == [("g21", 15, 36), ("g23", 6, 41)]  # noqa: E501  # fmt: skip
    assert tally == {"game": 2} and rows[0]["published_at"] == snapshots[0][0]
    assert "pts_per_touch" not in rows[0]


def test_later_snapshots_never_change_a_row() -> None:
    snapshots = [snap(2, 1, 30, 9), snap(4, 2, 61, 20), snap(5, 3, 90, 31), snap(9, 4, 99, 40)]
    games = [game(1, 30, 9), game(3, 31, 11), game(4, 29, 11), game(8, 9, 9)]
    whole, _ = run(snapshots, *games)
    assert len(whole) == 4
    for n in range(1, 4):
        some, _ = run(snapshots[:n], *games)
        assert some == whole[:n]


@pytest.mark.parametrize(
    ("later", "games", "why"),
    [
        (snap(4, 3, 90, 30), [game(2, 30, 10), game(3, 30, 10)], "several_games"),
        (snap(4, 2, 60, 20), [game(3, 30, 11)], "no_such_game"),  # other points
        (snap(4, 2, 60, 20), [game(3, 33, 10)], "no_such_game"),  # other minutes
        (snap(9, 2, 60, 20), [game(3, 30, 10)], "no_such_game"),  # too long ago
        (snap(4, 2, 60, 20), [game(4, 30, 10)], "no_such_game"),  # not played yet
        (snap(4, 2, 60, 20), [game(2, 30, 10), game(3, 30, 10)], "unclear_game"),
        (snap(4, 1, 30, 12), [], "corrections"),
        (snap(4, 1, 30, 10), [], "same_games"),
        (snap(4, 0, 0, 0), [], "fewer_games"),
    ],
)
def test_nothing_is_guessed(later: dh.Snapshot, games: list[dh.Played], why: str) -> None:
    rows, tally = run([snap(2, 1, 30, 10), later], game(1, 30, 10), *games)
    assert [r["game_id"] for r in rows] == ["g1"] and tally[why] == 1


def test_evidence_must_cover_the_same_games() -> None:
    drives = {1: {"GP": 2, "MIN": 60.0, "DRIVES": 5}, 2: {"GP": 1, "MIN": 9.0, "DRIVES": 1}}
    points = {1: {"GP": 2, "MIN": 60.0, "POINTS": 20}, 2: {"GP": 2, "MIN": 30.0, "POINTS": 8}}
    made = dh.with_evidence("drives", drives, points, {})
    assert made[1]["POINTS"] == 20 and "POINTS" not in made[2]
    # Points that were missing the morning before say nothing about this game.
    old = {"GP": 5, "MIN": 100.0, "OREB": 3, "DREB": 8}
    now = {"GP": 6, "MIN": 120.0, "OREB": 4, "DREB": 10, "POINTS": 30, "AST": 6}
    two = [
        dh.Played(date(2026, 11, 1), "older", 20.0, (30, 6, 1, 2, 0, 0)),
        dh.Played(date(2026, 11, 2), "newer", 20.0, (5, 1, 1, 2, 0, 0)),
    ]
    assert dh.one_game(old, now, two, False) == (None, "unclear_game")
    told = {**old, "POINTS": 25, "AST": 5}
    assert dh.one_game(told, now, two, False) == (two[1], "game")
    # Without a box score count, a tracking game is not placed.
    assert dh.one_game({"G": 0}, made[2], [game(1, 9, 8)], False) == (None, "no_box_count")
