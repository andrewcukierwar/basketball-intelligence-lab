"""Learned minutes correction (#835)."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, timedelta
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from bil.evaluation import m12_expected_minutes as em
from bil.models.team_outcomes import BoxIndex

START = date(2021, 10, 20)


@dataclass(frozen=True)
class G:
    game_id: int
    day: date
    season: int = 2021
    home_team: str = "A"
    away_team: str = "B"

    @property
    def game_id_str(self) -> str:
        return str(self.game_id)

    @property
    def known_ord(self) -> int:
        return self.day.toordinal()


def world(last: float = 20.0) -> tuple[Any, Any]:
    games = [G(i, START + timedelta(days=2 * i)) for i in range(4)]
    box = BoxIndex()
    for t, first in (("A", 0), ("B", 20)):
        box.team_games[2021, t] = [(g.day, str(g.game_id)) for g in games]
        for g in games:
            line = {first + p: 24.0 for p in range(10)}
            if g is games[-1]:
                line[first] = last
            box.minutes[str(g.game_id), t] = line
        for p in range(10):
            box.player_days[first + p] = [g.day for g in games]
    minutes = {(g.game_id, t): {f + p: 24.0 for p in range(10)} for g in games for t, f in (("A", 0), ("B", 20))}  # noqa: E501  # fmt: skip
    return SimpleNamespace(pool=games, minutes=minutes), box


def test_inputs_do_not_see_the_game() -> None:
    a, b = (em.rows(*[w[0], {}, w[1]]) for w in (world(20.0), world(40.0)))
    np.testing.assert_array_equal(a.x, b.x)
    assert not np.array_equal(a.actual, b.actual)
    assert a.actual[a.team == 6].sum() == pytest.approx(240)


def many() -> em.Rows:
    rng = np.random.default_rng(3)
    teams, per = 1000, 10
    n = teams * per
    team = np.repeat(np.arange(teams), per)
    day = START.toordinal() + team // 8
    x = np.column_stack([np.full(n, 24.0), np.tile(np.arange(per), teams), rng.normal(size=n)])
    actual = 24 + 4 * x[:, 2]
    return em.Rows(x, actual, day, day, team, np.tile(np.arange(per), teams), np.zeros(n, bool), tuple((t, "A") for t in range(teams)))  # noqa: E501  # fmt: skip


def test_correction_waits_for_history_and_ignores_the_month_it_forecasts() -> None:
    r = many()
    base = {k: {p: 24.0 for p in range(10)} for k in r.keys}
    made = em.corrected(r, base, "linear")
    assert made[r.keys[0]] == base[r.keys[0]]
    last = r.keys[-1]
    assert made[last] != base[last] and sum(made[last].values()) == pytest.approx(240)
    month = np.array([date.fromordinal(int(d)).month for d in r.day])
    changed = replace(r, actual=np.where(month == month[-1], 0.0, r.actual))
    assert em.corrected(changed, base, "linear")[last] == made[last]


def test_players_ruled_out_get_nothing() -> None:
    r = many()
    out = np.zeros(r.out.size, bool)
    out[-1] = True
    base = {k: {p: 24.0 for p in range(10)} for k in r.keys}
    made = em.corrected(replace(r, out=out), base, "linear")[r.keys[-1]]
    assert made.get(9, 0.0) == 0.0 and sum(made.values()) == pytest.approx(240)
