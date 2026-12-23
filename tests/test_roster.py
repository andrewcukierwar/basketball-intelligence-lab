"""Trades, contracts and rest days (#802) on invented numbers."""

from __future__ import annotations

from pathlib import Path
from statistics import NormalDist
from types import SimpleNamespace
from typing import Any, cast

import numpy as np
import pytest

from bil.evaluation import m13_values as values
from bil.models import season_sim as sim
from bil.site import roster


def player(who: int, team: int, net: float, **more: Any) -> dict[str, Any]:
    return {"id": who, "name": f"P{who}", "team": team, "minutes": 32.0, "share": 0.75, "experience": 8,
            "offense": [net] * 6, "defense": [0.0] * 6, "net": [net - y for y in range(6)],
            "sd": [1.0 + y for y in range(6)], **more}  # fmt: skip


@pytest.fixture
def held() -> dict[str, Any]:
    days = ((25, 0, 1, 2.0), (26, 2, 0, 0.0), (28, 0, 2, 25.0), (30, 1, 0, 3.0))
    return {
        "teams": ["AAA", "BBB", "CCC"], "spare": -1.0, "move": 0.5, "move_sd": 0.2, "win_per_point": 0.03,
        "players": [player(1, 0, 7.0), player(2, 1, 1.0), player(3, 2, -3.0, experience=0)],
        "games": [{"date": f"2026-12-{d}", "home": h, "away": a, "edge": e, "spread": 13.0} for d, h, a, e in days],
        "picks": {"points": {str(y): [100.0 / (n + 1) for n in range(30)] for y in (1, 2, 3, 4)}},
    }  # fmt: skip


def test_a_trade_moves_value_between_teams(held: dict[str, Any]) -> None:
    one, two = roster.trade(held, {1: "BBB", 2: "AAA"})["teams"]
    # (7 - 1) points per 100 x 32/48 of a game x 75% of games, at half its face value
    assert one["points"] == pytest.approx(-(7 - 1) * 0.5 * 0.5)
    assert two["points"] == -one["points"] and two["team"] == "BBB"
    assert one["points"] == pytest.approx(one["offense"] + one["defense"], abs=0.02)
    assert one["points_low"] < one["points"] < one["points_high"]
    assert [round(y["wins"], 1) for y in two["years"]] == [3.7] * 5  # both decline alike
    assert two["years"][4]["high"] - two["years"][4]["low"] > two["years"][0]["high"] - two["years"][0]["low"]  # fmt: skip
    # Three points on the edge of every game left; they meet twice, so the change counts double.
    chance = NormalDist(0, 13).cdf
    left = [(2, 1.5 * 2), (0, 1.5), (25, 1.5), (-3, 1.5 * 2)]
    lost = sum(chance(e) - chance(e - d) for e, d in left)
    assert one["now"]["wins"] == pytest.approx(-lost, abs=0.006)
    assert one["now"]["low"] < one["now"]["wins"] < one["now"]["high"]
    # Player 1's doubt moves both teams, so it counts twice when they meet.
    alone = roster.trade(held, {1: "CCC"})["teams"]
    assert {t["team"] for t in alone} == {"AAA", "CCC"}
    [came] = roster.trade(held, {}, [("CCC", 5.0, 30.0)])["teams"]
    assert came["points"] == pytest.approx(0.5 * 6 * 30 / 48 * 0.8, abs=0.01)
    [gone] = roster.trade(held, {3: ""})["teams"]
    assert gone["points"] > 0  # worse than whoever replaces them


@pytest.mark.parametrize("moves", [{}, {9: "AAA"}, {1: "AAA"}, {1: "ZZZ"}])
def test_impossible_trades(held: dict[str, Any], moves: dict[int, str]) -> None:
    with pytest.raises(roster.Impossible):
        roster.trade(held, moves)


def test_contracts_cost_what_wins_cost(held: dict[str, Any]) -> None:
    made = roster.deal(held, 1, [20.0, 21.0], 1.0, 0.05)
    first, second = made["years"]
    assert first["wins"] == pytest.approx(8 * 0.5 * 82 * 0.03, abs=0.01)
    # All positive wins together cost what teams pay above the minimum.
    total = sum(max(roster.worth(p, held)[0]["wins"], 0) for p in held["players"])
    assert made["market"] == pytest.approx(30 * (164.961 - 14 * 1.358) / total, abs=0.01)
    assert first["fair"] == pytest.approx(1.358 + first["wins"] * made["market"], abs=0.1)
    assert first["surplus"] == pytest.approx(first["fair"] - 20, abs=0.1)
    assert second["surplus_low"] < second["surplus"] < second["surplus_high"]
    assert [roster.largest(n) / 164.961 for n in (6, 7, 10)] == [0.25, 0.30, 0.35]
    for bad in ([], [1.0] * 7, [-1.0], [float("nan")]):
        with pytest.raises(roster.Impossible):
            roster.deal(held, 1, bad, 1.0, 0.05)
    assert first["surplus"] and roster.deal(held, 1, [60.0, 70.0], 1.0, 0.05, 180.0)["broken"] == [
        "maximum", "raises", "second_apron",
    ]  # fmt: skip
    assert roster.deal(held, 1, [40.0], 1.0, 0.05, 165.0)["over"] == "tax"
    best = roster.picks(held)[0]
    assert best["wins"] == [3.0] * 4 and best["salary"] == pytest.approx(66.9)
    assert best["surplus"] == pytest.approx(best["worth"] - best["salary"], abs=0.11)


def test_rest_takes_the_games_that_cost_least(held: dict[str, Any]) -> None:
    made = roster.rest(held, 1, 1)
    assert [g["opponent"] for g in made["games"]] == ["BBB", "CCC", "CCC", "BBB"]
    assert [g["rest"] for g in made["games"]] == [False, False, True, False]  # already won
    assert made["cost"] < made["usual"] < made["worst"]
    pair = roster.rest(held, 1, 0, "pairs")
    assert [g["rest"] for g in pair["games"]].count(True) == 1
    assert pair["games"][0]["first"] and pair["games"][1]["second"]
    assert roster.rest(held, 1, 82)["rested"] == 4
    assert roster.rest(held, 1, 0, "dense")["rested"] == 1  # four games in six days


def test_a_readers_salary_file(held: dict[str, Any], tmp_path: Path) -> None:
    file = tmp_path / "pay.csv"
    file.write_text('player_id,2027-28,2026-27\n1,"$60,000,000","$170,000,000"\n2,,10000000\n')
    pay = roster.contracts(file, 2026)
    assert pay == {1: [170.0, 60.0], 2: [10.0]}
    rows = roster.payrolls(held, pay, {1: "BBB", 2: ""})
    assert [(r["team"], r["before"], r["after"], r["over"]) for r in rows] == [
        ("AAA", 170.0, 0, None), ("BBB", 10.0, 180.0, "cap"),
    ]  # fmt: skip
    rich = {1: [215.0], 2: [3.0], 3: [4.0]}
    assert roster.payrolls(held, rich, {2: "AAA"})[0]["rule"] == "more salary back"
    assert roster.payrolls(held, rich, {2: "CCC", 3: "BBB"})[0]["rule"] is None
    file.write_text("player_id,2027-28\n1,5\n")
    with pytest.raises(ValueError):  # it must say what this season pays
        roster.contracts(file, 2026)
    file.write_text("player_id,2026-27\n1,5\n1,6\n")
    with pytest.raises(ValueError):
        roster.contracts(file, 2026)


def test_the_worth_of_a_move_is_recovered() -> None:
    """Margins that follow 0.7 of the points that changed teams give 0.7 back."""
    rng = np.random.default_rng(802)
    cases, later = [], {}
    for year in range(2016, 2026):
        team = np.repeat(np.arange(30), 9)
        ids = np.arange(len(team))
        new = team.copy()
        gone = rng.random(len(team)) < 0.15
        new[gone] = rng.integers(0, 30, gone.sum())
        left = np.array([(0, h, (h + k) % 30) for k in range(1, 28) for h in range(30)])
        s = sim.Season(
            team=team, rating=rng.normal(0, 2, len(team)), minutes=np.full(len(team), 26.0),
            share=np.full(len(team), 0.9), out_now=np.zeros(len(team), dtype=bool), extra=np.zeros(30),
            done=np.zeros((0, 3), dtype=np.int64), left=left, edge=np.zeros(len(left)), play_in=True,
        )  # fmt: skip
        points = (s.rating - sim.SPARE) * s.minutes * s.share / 48
        came = np.bincount(new, points, 30) - np.bincount(team, points, 30)
        margin = 0.7 * (came[left[:, 1]] - came[left[:, 2]]) + rng.normal(0, 3, len(left))
        cases.append(SimpleNamespace(
            season=year, place=0, start=s, names=ids, pace=rng.normal(0, 1, 30), margin=margin,
            host=np.ones(len(left)), tired=np.zeros(len(left)) + rng.integers(-1, 2, len(left)),
        ))  # fmt: skip
        later[year, 0] = {int(i): sim.FIRST_TEAM + int(t) for i, t in zip(ids, new, strict=True)}
    found = values.moves(cast(Any, cases), later)
    assert found["all"]["worth"] == pytest.approx(0.7, abs=0.05)
    assert found["all"]["seasons"] == 10 and 0 < found["all"]["sd"] < 0.05
    assert found["later"]["moves"] < found["all"]["moves"]
