"""Causal mutation tests for the sub-13 weekly correction and decision."""

from dataclasses import replace
from datetime import date, timedelta

import numpy as np
import pytest

from bil.evaluation.sub13_baseline import Forecast
from bil.evaluation.sub13_development import select_margin, write
from bil.evaluation.sub13_rotation import Game, design, rotation, substitute
from bil.models.m12_direct_margin_v2 import RatingRow, RatingsSource
from bil.models.sub13_minutes import ARMS, Workload


def make_game(i, year):
    day = date(year, 10, 1) + timedelta(days=i % 100)
    return Game(i, str(i), year, day, "H", "A", False, float((i % 5) * 4 - 6), 2.0, 2.0, 100.0)


def test_matured_form_only():
    games = [make_game(i, 2020) for i in range(5)]
    forecasts = {g.game_id: Forecast(0.0, 0.5) for g in games}
    x = design(games, games, forecasts, {})
    assert x[1, 3] == 0.0 and x[2, 3] < 0.0
    changed = [games[0], replace(games[1], margin=70), *games[2:]]
    after = design(changed, changed, forecasts, {})
    np.testing.assert_array_equal(x[:3], after[:3])
    assert after[3, 3] > x[3, 3]
    with pytest.raises(ValueError, match="order"):
        design(games, games[::-1], forecasts, {})


def test_earlier_predictions_ignore_later_labels_and_current_calibration():
    games = [make_game(i, 2012 + i // 100) for i in range(400)]
    forecasts = {i: Forecast(float(i % 7) - 3, 0.5) for i in range(400)}
    # Ensure the earlier predictions have some correlation with outcomes.
    forecasts = {i: Forecast(fc.margin + 0.5 * games[i].margin, 0.5) for i, fc in forecasts.items()}
    result = rotation(games, games, forecasts, {})
    changed = [g if i < 340 else replace(g, margin=-80) for i, g in enumerate(games)]
    mutated = rotation(changed, changed, forecasts, {})
    for i in range(342):
        assert result[i] == mutated[i]
    assert result[350] != mutated[350]


def test_swap_keeps_warm_pool_and_replays_base(tmp_path):
    warm = make_game(0, 2020)
    g = make_game(3, 2021)
    home = Workload(
        {a: {1: 240.0} if a == "pure39" else {2: 240.0} for a in ARMS}, "reported", 30.0, 30.0, 0
    )
    away = Workload({a: {3: 240.0} for a in ARMS}, "reported", 0.0, 0.0, 0)
    panel = {3: (home, away)}
    table = {1: RatingRow(0.4, 0.0, 0.0, 1, "H"), 2: RatingRow(-1.0, 0.0, 0.0, 1, "H")}
    source = RatingsSource(
        tmp_path,
        "",
        {("dev", g.day.toordinal()): table},
        {2021: "dev"},
        {"dev": (2021,)},
        {"dev": [g.day.toordinal()]},
    )
    swapped = substitute([warm, g], source, panel, "weighted")
    assert swapped[0] is warm and swapped[1].netdiff_slots == -5
    with pytest.raises(ValueError, match="retain"):
        substitute([warm, g], source, {}, "weighted")
    with pytest.raises(ValueError, match="mismatch"):
        substitute([replace(g, netdiff_slots=3.0)], source, panel, "weighted")


def test_two_fold_selection_and_probability_guard():
    def score(rmse, ll=0.6):
        return {"margin_rmse": rmse, "win_log_loss": ll}

    scores = {
        k: {"b": score(14.0), "minutes": score(13.8), "rotation": score(13.8)}
        for k in ("2021", "2022", "pooled")
    }
    assert select_margin(scores) == "minutes"
    scores["2021"]["minutes"] = score(14.0)
    assert select_margin(scores) == "rotation"
    scores["pooled"]["rotation"] = score(13.0, 0.602)
    assert select_margin(scores) == "b"
    with pytest.raises(ValueError, match="development"):
        select_margin({**scores, "silver": {}})


def test_no_overwrite_or_nonfinite_artifact(tmp_path):
    out = tmp_path / "result.json"
    with pytest.raises(ValueError):
        write(out, {"n": float("inf")})
    write(out, {"n": 0})
    with pytest.raises(FileExistsError):
        write(out, {"n": 1})
