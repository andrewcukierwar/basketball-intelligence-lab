from dataclasses import dataclass
from datetime import date, timedelta

import numpy as np

from bil.evaluation import m12_frontier_ensemble as en


@dataclass
class Game:
    day: date
    margin: float
    season: int = 2021

    @property
    def week_monday_ord(self) -> int:
        return self.day.toordinal() - self.day.weekday()

    @property
    def known_ord(self) -> int:
        return self.day.toordinal() + 1


def test_weights_are_normalized_and_shrunk() -> None:
    members = ("epm", "xpm", "lebron", "openrapm")
    assert np.isclose(en.group_weights(members).sum(), 1.0)
    rng = np.random.default_rng(0)
    y = rng.normal(0, 10, 400)
    x = np.column_stack([y + rng.normal(0, 1, 400), rng.normal(0, 10, 400)])
    stacked = en.stacking_weights(x, y, 10.0)
    assert np.isclose(stacked.sum(), 1.0) and stacked[0] > stacked[1]
    np.testing.assert_allclose(en.ridge_weights(x * 0, y, np.array([0.5, 0.5])), [0.5, 0.5])


def test_blend_weights_use_only_matured_earlier_weeks() -> None:
    rng = np.random.default_rng(1)
    start = date(2021, 10, 18)
    games = [Game(start + timedelta(days=i // 10), float(m)) for i, m in
             enumerate(rng.normal(0, 12, 600))]  # fmt: skip
    x = rng.normal(0, 6, (600, 2))
    early = np.zeros(600)
    base = en.blend(games, x, ("epm", "xpm"), "ridge", early)[0]
    last_week = games[-1].week_monday_ord
    for g in games:
        if g.week_monday_ord == last_week:
            g.margin += 100.0
    np.testing.assert_allclose(en.blend(games, x, ("epm", "xpm"), "ridge", early)[0], base)


def test_development_member_choice_ignores_later_weeks() -> None:
    start = date(2021, 10, 18)
    games = [Game(start + timedelta(days=i // 10), 5.0) for i in range(600)]
    margins = {"replica": np.zeros(600), "better": np.full(600, 5.0)}
    probabilities = {"replica": np.full(600, 0.6), "better": np.full(600, 0.9)}
    base = en.walk_forward_choice(games, margins, probabilities)[1]
    assert base[0] == "replica" and base[-1] == "better"
    for g in games[400:]:
        g.margin = -50.0
    changed = en.walk_forward_choice(games, margins, probabilities)[1]
    assert changed[:400] == base[:400]
