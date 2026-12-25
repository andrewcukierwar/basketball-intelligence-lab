"""Absence reasons and the split minutes model (#937), on synthetic games."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from bil.evaluation import m12_absence_reasons as ar

TEAM = "1610612738"


def index(minutes: dict[str, dict[int, float]]) -> Any:
    """One team, one game a day from 1 January 2019."""
    games = [(date(2019, 1, 1 + i), g) for i, g in enumerate(minutes)]
    days: dict[int, list[date]] = {}
    for day, game in games:
        for p, m in minutes[game].items():
            if m > 0:
                days.setdefault(p, []).append(day)
    return SimpleNamespace(
        team_games={(2018, TEAM): games},
        minutes={(g, TEAM): v for g, v in minutes.items()},
        player_days=days,
    )


@pytest.mark.parametrize(
    ("comment", "played", "expected"),
    [
        ("DNP - Coach's Decision", False, ar.COACH),
        ("DNP_COACH", False, ar.COACH),
        ("DND - Sprained Left Ankle", False, ar.INJURED),
        ("NWT_INJURY_ILLNESS", False, ar.INJURED),
        ("Inactive - Injury/Illness", False, ar.INACTIVE),
        ("NWT - Personal Reasons", False, ar.OTHER),
        ("DND_LEAGUE_SUSPENSION", False, ar.OTHER),
        ("", False, ar.OTHER),
        ("DNP - Coach's Decision", True, ar.PLAYED),
    ],
)
def test_comments_have_one_state(comment: str, played: bool, expected: int) -> None:
    assert ar.state(comment, played) == expected


def test_reason_inputs_describe_the_latest_absence() -> None:
    P, C, I, X = ar.PLAYED, ar.COACH, ar.INJURED, ar.INACTIVE  # noqa: E741
    # Two games out, then two played.
    assert ar.reason_row([C, P, I, X, P, P], False) == [0, 0, 0, 0, 1, 1, 1, 2, 2, 0]
    # Out until the last game: a return only if he is not ruled out again.
    assert ar.reason_row([P, X, X], False) == [0, 0, 1, 0, 0, 0, 2, 2, 0, 1]
    assert ar.reason_row([P, X, X], True)[-1] == 0
    assert ar.reason_row([P, P], False)[-3:] == [0, 10, 0]
    assert ar.reason_row([], False) == [0, 0, 0, 1, 0, 0, 0, 0, 10, 0]


def test_only_games_finished_before_the_cutoff_count() -> None:
    i = index({"a": {1: 48.0}, "b": {1: 48.0}, "c": {1: 48.0}})
    third = date(2019, 1, 3)
    assert [g for _, g in ar.past_games(i, 2018, TEAM, third, 1)] == ["a", "b"]
    assert [g for _, g in ar.past_games(i, 2018, TEAM, third, 2)] == ["a"]  # not last night's
    assert ar.days_since(i, 1, third, 1) == 1 and ar.days_since(i, 1, third, 2) == 2


def test_the_forecast_game_does_not_reach_its_own_inputs() -> None:
    rows = ar.em.Rows(
        x=np.zeros((1, 1)), actual=np.array([30.0]), day=np.array([date(2019, 1, 2).toordinal()]),
        known=np.array([0]), team=np.array([0]), player=np.array([1]), out=np.array([False]),
        keys=((2, TEAM),),
    )  # fmt: skip
    game = SimpleNamespace(game_id=2, season=2018, day=date(2019, 1, 2))
    shared: Any = SimpleNamespace(pool=[game])
    i = index({"a": {1: 40.0}, "b": {}})
    report = SimpleNamespace(published="noon")
    tiers = {("noon", game.day, TEAM): {1: "illness"}, ("later", game.day, TEAM): {1: "unknown"}}

    def made(today: int) -> Any:
        states = {("a", TEAM): {1: ar.COACH}, ("b", TEAM): {1: today}}
        return ar.extra(shared, rows, {2: report}, i, states, tiers, 1)

    why, tier = made(ar.INJURED)
    assert why[0, 0] == 1 and why[0, 1] == 0
    assert np.array_equal(why, made(ar.PLAYED)[0])
    assert tier[0].tolist() == [float(t == "illness") for t in ar.TIERS]  # only the report in use


def test_model_b_learns_from_players_who_played() -> None:
    full = {p: 48.0 for p in range(1, 6)}
    short = {**{p: 48.0 for p in range(2, 6)}, 6: 48.0}
    x, y, days, seasons = ar.rotation_history(index({"a": full, "b": short}), 2018, 1)
    assert len(y) == 10 and set(y) == {48.0} and set(seasons) == {2018}
    second = x[days == date(2019, 1, 2).toordinal()]
    assert set(second[:, 7]) == {48.0}  # player 1's usual minutes are missing
    assert sorted(second[:, 5]) == [0, 1, 1, 1, 1]  # player 6 is new


def test_split_minutes_are_closed_and_zero_when_ruled_out() -> None:
    n = 7
    rows = ar.em.Rows(
        x=np.zeros((n, 1)), actual=np.zeros(n), day=np.zeros(n, int), known=np.zeros(n, int),
        team=np.zeros(n, int), player=np.arange(n), out=np.arange(n) == 0, keys=((1, TEAM),),
    )  # fmt: skip
    base = {(1, TEAM): {p: 240 / n for p in range(n)}}
    made = ar.close(rows, base, np.full(n, 30.0))[1, TEAM]
    assert sum(made.values()) == pytest.approx(240) and 0 not in made
    assert ar.close(rows, base, np.full(n, np.nan)) == base  # too little history: v10's minutes


def test_weekly_gap_has_the_right_sign() -> None:
    a, b, week = np.zeros(40), np.ones(40), np.arange(40) // 4
    found = ar.weekly_gap(a, b, week)
    assert found["delta"] == -1 and found["upper999"] < 0
