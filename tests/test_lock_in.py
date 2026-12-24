"""The lock-or-wait arithmetic (#927)."""

from __future__ import annotations

from datetime import date, timedelta
from itertools import permutations
from random import Random

import pytest

from bil.evaluation import lock_in
from bil.site import lockin

FITTED = {
    "variance": [100.0, 0.0], "shape": [-1.0, 1.0],  # 10 points up or down
    "plays": {"played": 1.0, "played_yesterday": 0.5, "missed_1": 0.0, "missed_2_4": 0.0, "missed_5": 0.0},
}  # fmt: skip
MONDAY = date(2026, 1, 5)


def test_waiting_by_hand() -> None:
    days = [MONDAY, MONDAY + timedelta(days=2), MONDAY + timedelta(days=3)]
    # one game: its mean. Two: keep a 30, or give up a 10 for a mean of 20.
    assert lockin.waiting([20], days[:1], None, 0, FITTED) == 20
    assert lockin.waiting([20, 20], days[:2], None, 0, FITTED) == 25
    # the second night in a row is played half the time, and a miss there counts as zero
    assert lockin.waiting([20], days[2:], days[1], 0, FITTED) == 10
    assert lockin.waiting([20, 20], days[1:], None, 0, FITTED) == 20
    # news about the next game replaces the usual chance; a miss makes the next one unlikely
    assert lockin.waiting([20, 20], days[:2], None, 0, FITTED, first=0.0) == 0
    assert lockin.waiting([], [], None, 0, FITTED) == 0


def test_more_games_are_never_worse_for_a_healthy_player() -> None:
    fitted = lockin.settings()
    days = [MONDAY + timedelta(days=2 * k) for k in range(4)]
    worth = [lockin.waiting([30.0] * n, days[:n], None, 0, fitted) for n in range(1, 5)]
    assert worth == sorted(worth) and 25 < worth[0] < 30 < worth[-1] < 45
    assert abs(sum(fitted["shape"])) < 0.01 and len(fitted["shape"]) == lock_in.POINTS


def test_lineup_against_every_order() -> None:
    draw = Random(1)
    slots = ["PG", "G", "F", "UTIL"]
    for _ in range(30):
        players = [
            (str(i), draw.sample(["PG", "SG", "SF", "PF", "C"], draw.randint(1, 2)), draw.uniform(0, 40))
            for i in range(6)
        ]  # fmt: skip

        def total(some: list[lockin.Player]) -> float:
            return max(
                sum(p[2] for p, s in zip(order, slots, strict=True) if lockin.fits(p[1], s))
                for order in permutations([*some, *[("", [], 0.0)] * 4], 4)
            )

        found, chosen = lockin.lineup(players[:4], slots)
        assert found == pytest.approx(total(players[:4]))
        by = {p[0]: p for p in players}
        assert all(lockin.fits(by[who][1], slots[i]) for i, who in chosen.items())
        more = lockin.with_one_more(players[:4], slots, players[4:])
        for p in players[4:]:
            assert more[p[0]] == pytest.approx(total([*players[:4], p]))


def test_the_rules_of_the_backtest() -> None:
    days = [MONDAY, MONDAY + timedelta(days=2), MONDAY + timedelta(days=4)]
    week = {"mean": 20.0, "streak": 0, "days": days, "points": [22.0, 31.0, None]}
    made = lock_in.played_out(week, FITTED)
    # 22 beats the mean but not the 25 that two more games are worth
    assert made == {
        "expected": 27.5,
        "never": 0.0,
        "hindsight": 31.0,
        "ours": 31.0,
        "average": 22.0,
    }


def test_fit_counts_streaks() -> None:
    days = [MONDAY + timedelta(days=k) for k in (0, 1, 3)]
    rows = [
        {"mean": m, "streak": 0, "days": days, "points": [m + 5, None, m - 5]} for m in (10.0, 30.0)
    ]
    made = lock_in.fit(rows)
    assert made["plays"] == {"played": 1.0, "played_yesterday": 0.0, "missed_1": 1.0}
    assert made["games"] == 4 and made["bias"] == 0
    assert made["variance"][0] == pytest.approx(25)
