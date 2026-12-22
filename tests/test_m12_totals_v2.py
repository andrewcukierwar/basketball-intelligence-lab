from __future__ import annotations

from datetime import date, timedelta
from types import SimpleNamespace
from typing import Any

import numpy as np

from bil.evaluation import m12_expected_minutes as em
from bil.evaluation import m12_totals_v2 as tv
from bil.evaluation.m12_lines import STATS


def test_skill_sums_add_rate_times_minutes_over_both_teams() -> None:
    rows = {
        "game_id": np.array([1, 1, 2]), "team": np.array(["7", "8", "7"]),
        "player_id": np.array([3, 4, 3]), "kalman": np.full((3, len(STATS)), 18.0),
    }  # fmt: skip
    got = tv.skill_sums(rows, {(1, "7"): {3: 36.0}, (1, "8"): {4: 18.0}, (2, "7"): {}})
    assert got[1].tolist() == [27.0] * len(STATS)
    assert got[2].tolist() == [0.0] * len(STATS)


def test_trees_see_only_games_finished_before_the_month(monkeypatch: Any) -> None:
    monkeypatch.setattr(tv, "TREE_GAMES", 10)
    monkeypatch.setattr(em, "trees", lambda x, y, now: np.full(len(now), y.max()))
    days = [date(2020, 1, 1) + timedelta(days=i) for i in range(90)]
    games = [SimpleNamespace(day=d, known_ord=d.toordinal()) for d in days]
    miss = np.arange(90.0)
    miss[:3] = np.nan
    got = tv.boosted(games, miss, np.zeros((90, 1)))
    assert (got[:31] == 0).all()
    assert (got[31:60] == 30).all()
    assert (got[60:] == 59).all()


def test_pick_needs_a_clear_gain_and_no_worse_mae() -> None:
    scores = {a: {"upper99": 0.1} for a in tv.ARMS}
    flat = dict.fromkeys(("full", *tv.ARMS), 1.0)
    assert tv.pick(scores, flat, flat) == "full"
    scores["box"], scores["trees"] = {"upper99": -0.1}, {"upper99": -0.1}
    assert tv.pick(scores, flat, {**flat, "minutes": 0.1, "trees": 0.5}) == "trees"
    assert tv.pick(scores, {**flat, "trees": 1.1}, {**flat, "trees": 0.5}) == "box"
