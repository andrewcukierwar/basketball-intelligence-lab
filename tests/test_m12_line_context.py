from __future__ import annotations

from typing import Any

import numpy as np
import pytest

from bil.evaluation import m12_line_context as lc
from bil.evaluation.m12_lines import STATS


def made(scored: list[float]) -> dict[str, Any]:
    """One player a side. A meets B, then C on the next day, then B again."""
    teams = [("A", "B"), ("A", "C"), ("A", "B")]
    names = np.array([t for pair in teams for t in pair])
    day = np.repeat([1, 2, 3], 2)
    return {
        "game_id": np.repeat([1, 2, 3], 2), "team": names, "day": day, "known": day + 1,
        "played": np.ones(6, bool), "actual_minutes": np.full(6, 36.0),
        "kalman": np.full((6, len(STATS)), 10.0), "recent": np.full((6, len(STATS)), 15.0),
        "home": np.tile([True, False], 3),
        "actual": np.repeat(np.array(scored)[:, None], len(STATS), axis=1),
    }  # fmt: skip


def test_opponent_input_uses_only_earlier_games() -> None:
    rows = made([20.0, 10.0, 10.0, 10.0, 10.0, 10.0])
    got = lc.allowed(rows)[:, 0]
    assert got[:2].tolist() == [0.0, 0.0]
    # B gave up 20 on 10 expected, so A's next look at B is above average.
    assert got[4] > 0
    # A allowed what was expected, which is below the league after that game.
    assert got[3] < 0
    later = made([20.0, 10.0, 10.0, 10.0, 99.0, 0.0])
    later["actual_minutes"][4:] = 1.0
    later["played"][5] = False
    assert lc.allowed(later)[:, 0] == pytest.approx(got)


def test_same_day_games_do_not_inform_each_other() -> None:
    rows = made([20.0, 10.0, 10.0, 10.0, 10.0, 10.0])
    rows["day"][:] = 1
    rows["known"][:] = 2
    assert (lc.allowed(rows) == 0).all()


def test_extra_columns() -> None:
    rows = made([10.0] * 6)
    got = lc.extras(rows, 0, np.full((6, len(STATS)), 0.2))
    assert [got[a].shape[1] for a in lc.ARMS] == [0, 1, 1, 3]
    assert got["all"][0].tolist() == [2.0, 0.5, 0.5]
    assert got["all"][1].tolist() == [2.0, 0.5, -0.5]


def test_opponent_input_formula() -> None:
    rows = made([20.0, 10.0, 10.0, 10.0, 10.0, 10.0])
    k = lc.MEMORY
    # Before game 3: B allowed 20 once. A allowed 10, then 10. C allowed 10.
    pool_got = 20 + (10 * k + 10) + 10
    pool_due, pool_games = 10 + (10 * k + 10) + 10, 1 + (k + 1) + 1
    league, prior = pool_got / pool_due, 5 * pool_due / pool_games
    want = (20 + prior * league) / (10 + prior) - league
    assert lc.allowed(rows)[4, 0] == pytest.approx(want)
