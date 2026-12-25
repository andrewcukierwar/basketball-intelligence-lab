"""The per-game hustle rating in v10's margins (#946)."""

from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pytest

from bil.evaluation import hustle_margin_946 as hm

DAY = date(2024, 1, 1)


def line(player: int, day: date, minutes: float, *events: float) -> hm.Line:
    return day, 2024, player, minutes, np.array([*events, *[0.0] * (len(hm.STATS) - len(events))])


def test_a_rating_is_events_above_the_average_of_the_same_season() -> None:
    r = hm.Ratings()
    r.add(DAY, 2024, [line(1, DAY, 20, 10.0), line(2, DAY, 20, 0.0)])  # average: 5 in 20 minutes
    assert r.of(1, DAY)[0] == pytest.approx(36 * 5 / (20 + hm.PRIOR))
    assert r.of(2, DAY)[0] == pytest.approx(-36 * 5 / (20 + hm.PRIOR))
    later = DAY + timedelta(days=hm.HALF_LIFE)
    assert r.of(1, later)[0] == pytest.approx(36 * 2.5 / (10 + hm.PRIOR))
    assert not r.of(3, DAY).any()
    # A new season has its own average
    r.add(later, 2025, [line(3, later, 20, 2.0)])
    assert r.of(3, later)[0] == 0


def test_a_category_that_was_not_recorded_does_not_count() -> None:
    r = hm.Ratings()
    r.add(DAY, 2024, [line(1, DAY, 20, 10.0, 4.0), line(2, DAY, 20, 0.0, 0.0)])
    was = r.of(1, DAY).copy()
    r.add(DAY, 2024, [line(1, DAY, 20, float("nan"), 4.0), line(2, DAY, 20, float("nan"), 0.0)])
    assert r.of(1, DAY)[0] == was[0]
    assert r.of(1, DAY)[1] > was[1]


def test_a_day_sees_earlier_days_only() -> None:
    days = [DAY + timedelta(days=i) for i in range(3)]
    played = [line(p, d, 20, 10.0 * (p == 1)) for d in days for p in (1, 2)]
    seen = {}

    def look(day: date, ratings: hm.Ratings) -> None:
        seen[day] = float(ratings.minutes[1][0])

    hm.by_day(played, days, look)
    assert seen[days[0]] == 0 and seen[days[1]] == 20 and 39 < seen[days[2]] < 40


def test_a_team_is_the_average_of_its_projected_minutes_times_five() -> None:
    r = hm.Ratings()
    r.add(DAY, 2024, [line(1, DAY, 20, 10.0), line(2, DAY, 20, 0.0)])
    value = hm.team(r, {1: 30.0, 9: 10.0}, DAY)
    assert value[0] == pytest.approx(5 * 0.75 * r.of(1, DAY)[0])
