"""The what-if arithmetic against the model's own functions (#798)."""

import importlib.util
import math
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from bil.models import sub13_v4 as v4
from bil.models import sub13_v8 as v8
from bil.models import sub13_v9 as v9
from bil.site import scenario

_file = Path(__file__).parents[1] / "web/invented.py"
_spec = importlib.util.spec_from_file_location("invented", _file)
assert _spec and _spec.loader
invented = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(invented)


@pytest.mark.parametrize("seed", range(40))
def test_minutes_match_the_model(seed: int) -> None:
    rng = np.random.default_rng(seed)
    n = int(rng.integers(5, 16))
    weights = {i: float(w) for i, w in enumerate(rng.uniform(0, 42, n))}
    gone = {i: float(rng.uniform(0, 35)) for i in rng.choice(20, int(rng.integers(0, 5)), False)}
    tall: dict[int, float] = {i: float(rng.normal(78, 3)) for i in range(20) if rng.random() > 0.1}
    theirs = v9.allocate_capacity_height(weights, gone, tall, cap=v4.V4_CAP_MINUTES)
    assert theirs is not None
    ours = scenario.minutes(weights, gone, {i: tall.get(i) for i in range(20)}, {})
    assert ours.keys() == theirs.keys()
    assert all(ours[p] == pytest.approx(theirs[p], abs=1e-9) for p in theirs)


def test_a_minute_limit_holds_and_the_team_still_plays_240() -> None:
    weights = dict.fromkeys(range(8), 30.0)
    made = scenario.minutes(weights, {}, {}, {0: 12.0, 1: 0.0})
    assert made[0] == pytest.approx(12.0) and made[1] == 0.0
    assert math.fsum(made.values()) == pytest.approx(240)
    few = scenario.minutes(dict.fromkeys(range(6), 30.0), {}, {}, {0: 10.0})
    assert max(few.values()) == pytest.approx(46.0)  # five players share 230
    with pytest.raises(scenario.Impossible, match="240"):
        scenario.minutes(dict.fromkeys(range(6), 30.0), {}, {}, {0: 10.0, 1: 10.0})
    with pytest.raises(scenario.Impossible, match="fewer than five"):
        scenario.minutes(dict.fromkeys(range(4), 30.0), {}, {}, {})


def test_a_loose_limit_changes_nothing_and_a_tight_one_only_lowers() -> None:
    weights = {0: 36.0, 1: 34.0, 2: 30.0, 3: 28.0, 4: 22.0, 5: 18.0, 6: 12.0, 7: 8.0}
    tall: dict[int, float | None] = {i: 75.0 + i for i in range(9)}
    free = scenario.minutes(weights, {8: 25.0}, tall, {})
    for loose in (free[0], free[0] + 0.1, 48.0):
        assert scenario.minutes(weights, {8: 25.0}, tall, {0: loose}) == free
    last = free
    for limit in np.arange(free[0] - 0.01, 0, -1.5):
        made = scenario.minutes(weights, {8: 25.0}, tall, {0: float(limit)})
        assert made[0] == pytest.approx(limit)
        assert all(made[p] >= last[p] - 0.02 for p in range(1, 8))
        assert math.fsum(made.values()) == pytest.approx(240)
        last = made


def test_the_win_chance_matches_the_models_function() -> None:
    bend = np.array([0.4, -0.2, 0.1, 0.3])
    late, pace, early, gone = 0.5, -0.3, 0.2, 61.0
    params = (0.05, 0.13, bend)
    theirs = v8.apply_het_platt_multi(
        np.array([4.0]), np.array([[gone / 100, late, pace, early]]), params
    )[0]
    game = {"chance": {"start": 0.05, "slope": 0.13, "lost": 0.4, "clip": v8.V8_HET_PLATT_CLIP,
                       "other": float(bend[1:] @ [late, pace, early])}}  # fmt: skip
    assert scenario._chance(game, 4.0, gone) == pytest.approx(theirs, abs=1e-12)


def _game() -> dict[str, Any]:
    pages: Any = invented.slate()
    game: dict[str, Any] = pages["games/0022600500"]["whatif"]["game"]
    return game


def test_changes_move_the_forecast_the_right_way() -> None:
    game, errors = _game(), [-15.0, 0.0, 15.0]
    base = scenario.forecast(game, errors)
    star = scenario.forecast(game, errors, {100: {"status": "out"}})
    maybe = scenario.forecast(game, errors, {100: {"status": "questionable"}})
    assert star["margin"] < maybe["margin"] < base["margin"]
    assert star["home_win_probability"] < base["home_win_probability"]
    assert star["home_points"] + star["away_points"] == pytest.approx(star["total"])
    assert star["home_points"] - star["away_points"] == pytest.approx(star["margin"])
    assert star["away"]["minutes"] == base["away"]["minutes"]
    assert scenario.forecast(game, errors, {100: {"status": "none"}}) == base
    capped = scenario.forecast(game, errors, {100: {"cap": 20}})
    assert capped["home"]["minutes"][100] == pytest.approx(20)


@pytest.mark.parametrize("change", [{999: {"status": "out"}}, {100: {"status": "x"}}, {100: {"cap": -1}}, {100: {"cap": math.nan}}])  # noqa: E501  # fmt: skip
def test_refuses_nonsense(change: Any) -> None:
    with pytest.raises(scenario.Impossible):
        scenario.forecast(_game(), [0.0], change)
