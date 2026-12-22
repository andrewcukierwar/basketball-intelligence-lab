from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pytest

from bil.evaluation import m12_pure_export as px


def _event(
    at: str, period: str = "1", game: str = "22100001", event: tuple[str, str] = ("2pt", "")
) -> dict[str, str]:
    kind, sub = event
    return {"gameId": game, "timeActual": at, "period": period, "actionType": kind, "subType": sub}


def test_real_tip_is_the_first_live_clock_and_the_end_is_the_last() -> None:
    rows = [
        _event("2021-10-20T00:11:02Z"),
        _event("2021-10-20T00:10:58Z", event=("period", "start")),
        _event("", "1"),
        _event("2021-10-20T02:30:00Z", "4", event=("game", "end")),
        _event("2021-10-21T02:30:00Z", "3"),  # a correction clocked the next day
        _event("2021-10-20T02:00:00Z", "4", "22100002"),
    ]
    clocks = px.game_clocks(rows)
    assert set(clocks) == {22100001}  # the other game has no first-period clock
    assert clocks[22100001] == (px.parse_time(rows[1]["timeActual"]), px.parse_time(rows[3]["timeActual"]))  # noqa: E501  # fmt: skip
    assert px.game_clocks(rows[:1] + rows[3:]) == {}  # no start marker
    assert px.game_clocks(rows[:3]) == {}  # no game end
    unclocked = {**rows[3], "timeActual": ""}
    next_day = {**rows[3], "timeActual": "2021-10-21T02:30:00Z"}
    assert px.game_clocks([*rows[:3], unclocked]) == px.game_clocks([*rows[:3], next_day]) == {}
    with pytest.raises(ValueError, match="naive"):
        px.parse_time("2021-10-20T00:10:58")


def test_lineup_news_compares_with_earlier_games_only() -> None:
    games = [
        SimpleNamespace(game_id=i, day=date(2021, 11, i), season=2021, home_team="A", away_team="B")
        for i in (1, 2, 3)
    ]
    same = {10: 48.0, 11: 192.0}
    minutes = {(i, t): dict(same) for i in (1, 2, 3) for t in "AB"}
    minutes[3, "A"] = {11: 192.0, 12: 48.0}  # player 10 is out and 12 is new
    news = px.lineup_news(games, minutes, lambda g: {10: 6.0, 12: -2.0})
    assert news[1, "A"] == news[2, "A"] == news[3, "B"] == (0.0, 0.0)
    assert news[3, "A"] == (pytest.approx(-8.0), pytest.approx(0.2))
    minutes[3, "B"] = {10: 96.0, 11: 144.0}  # the same two players swap roles
    moved = px.reshuffled(games, minutes)
    assert moved[1, "A"] == moved[2, "B"] == 0.0
    assert moved[3, "A"] == moved[3, "B"] == pytest.approx(0.2)
