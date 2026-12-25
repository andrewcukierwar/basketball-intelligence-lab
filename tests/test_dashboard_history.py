"""Dated dashboards and the single games between them (#936, #946), on synthetic snapshots."""

from __future__ import annotations

from collections import Counter
from datetime import UTC, date, datetime

import pytest

from bil.data import dashboard_history as dh


def snap(day: int, games: int, minutes: float, deflections: int) -> dh.Snapshot:
    row = {"PLAYER_ID": 1, "G": games, "MIN": minutes, "DEFLECTIONS": deflections, "PCT_X": 0.5}
    return datetime(2026, 11, day, 13, tzinfo=UTC), {1: row}


def played(*days: int) -> dict[int, list[dh.Played]]:
    return {1: [dh.Played(date(2026, 11, d), f"g{d}", 30.0) for d in days]}


def run(snapshots: list[dh.Snapshot], games: dict[int, list[dh.Played]], lag: int = 0):  # type: ignore[no-untyped-def]
    tally: Counter[str] = Counter()
    return dh.differences(snapshots, games, tally, lag), tally


def test_one_game_between_two_mornings_is_that_game() -> None:
    rows, tally = run([snap(2, 1, 30, 2), snap(4, 2, 60, 5)], played(1, 3))
    assert [(r["game_id"], r["deflections"]) for r in rows] == [("g1", 2), ("g3", 3)]
    assert rows[1]["published_at"] == datetime(2026, 11, 4, 13, tzinfo=UTC)
    assert tally == {"game": 2} and "pct_x" not in rows[0]


@pytest.mark.parametrize(
    ("later", "games", "why"),
    [
        (snap(4, 3, 90, 5), (1, 2, 3), "several_games"),
        (snap(4, 2, 60, 5), (1,), "no_single_game"),
        (snap(4, 2, 80, 5), (1, 3), "box_score_differs"),
        (snap(4, 1, 30, 3), (1,), "corrections"),
        (snap(4, 1, 30, 2), (1,), "same_games"),
    ],
)
def test_nothing_is_guessed(later: dh.Snapshot, games: tuple[int, ...], why: str) -> None:
    rows, tally = run([snap(2, 1, 30, 2), later], played(*games))
    assert [r["deflections"] for r in rows] == [2] and tally[why] == 1


def test_a_late_dashboard_is_read_a_day_later() -> None:
    late = [snap(3, 1, 30, 2), snap(4, 2, 60, 5)]
    rows, _ = run(late, played(1, 2), lag=1)
    assert [r["game_id"] for r in rows] == ["g1", "g2"]
