"""The parts of a rating, and ratings before a debut (#797)."""

from typing import Any

import numpy as np
import pytest
from test_live_resume import DAYS, LATE, world

from bil.live import explain, resume
from bil.models import bil_joint as j
from bil.models import bil_xrapm_pure as pure


def test_every_box_quantity_belongs_to_one_skill() -> None:
    at = explain.columns()
    assert at.keys() == set(explain.PARTS) - {"other", "on_court"}
    assert sum(len(v) for v in at.values()) == pure.FEATURES - 1


def test_parts_find_the_skill_and_add_up() -> None:
    rng = np.random.default_rng(0)
    n = 400
    x = rng.normal(size=(n, pure.FEATURES))
    x[:, 0] = 1.0
    blocks = explain.columns()["defensive_plays"][1]  # blocked shots, long form
    prior = np.column_stack([2.0 * x[:, blocks] + 3.0, np.zeros(n), np.zeros(n)])
    rating = prior[:, 0] - prior[:, 0].mean() + (np.arange(n) == 7) * 1.5
    made = pure.Snapshot(1, 0, np.arange(n), rating, rating, np.zeros(30), np.zeros(30))
    rows = explain.table(made, x, (prior, prior), np.arange(n))
    pick = (rows["side"] == "defense") & (rows["player_id"] == 7)
    parts = dict(zip(rows["part"][pick], rows["points"][pick], strict=True))
    assert sum(parts.values()) == pytest.approx(rating[7])
    assert parts["on_court"] == pytest.approx(1.5)
    assert parts["defensive_plays"] == pytest.approx(
        2 * (x[7, blocks] - x[:, blocks].mean()), abs=0.05
    )  # noqa: E501
    assert abs(parts["scoring"]) < 0.05 and abs(parts["other"]) < 0.05


def test_debut_rating_is_the_prior_on_the_ratings_scale(monkeypatch: Any) -> None:
    seen = {}
    real = j._snapshot

    def spy(state: Any, players: Any, prior: Any, day: int, last: int) -> Any:
        made = real(state, players, prior, day, last)
        order = np.argsort(state.players)
        k = state.players.size
        own = state.mean[0, pure.FIXED : pure.FIXED + k][order]
        middle = prior[0][state.players[order], 0] + own - made.offense  # the same for everyone
        assert np.ptp(middle) < 1e-9
        who = np.searchsorted(players, LATE)
        if who < players.size and players[who] == LATE:
            seen[day] = prior[0][who, 0] - middle[0]
        return made

    monkeypatch.setattr(j, "_snapshot", spy)
    _, kept, _ = resume.ratings(*world(5))
    day, offense, _ = kept.entered[int(LATE)]
    assert day == DAYS[3][1]  # his first game, not the day after
    assert offense == pytest.approx(seen[day])


def test_debuts_survive_a_continued_night() -> None:
    saved = None
    for n in range(1, len(DAYS)):
        whole = resume.ratings(*world(n))[1]
        saved = resume.ratings(*world(n), saved=saved)[1]
        assert saved.entered.keys() == whole.entered.keys()
        for p, v in whole.entered.items():
            assert saved.entered[p] == pytest.approx(v)
    assert int(LATE) in saved.entered
    assert explain.debuts({})["player_id"].size == 0
