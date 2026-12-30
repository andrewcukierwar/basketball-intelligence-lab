"""Helpers of the EPM gap audit (#1047), on made-up numbers."""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("lightgbm")
pytest.importorskip("scipy")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import m15_epm_audit_games as games
import m15_epm_audit_layer as layer
import m15_epm_audit_rapm as rapm
import m15_epm_audit_ratings as ratings
import m15_epm_audit_skills as skills


def test_a_week_is_forecast_without_its_own_results() -> None:
    rng = np.random.default_rng(0)
    x, week = rng.normal(size=(60, 2)), np.repeat(np.arange(6), 10)
    y = x @ [2.0, -1.0] + rng.normal(size=60)
    before, _ = games.held_out(x, y, week)
    y[week == 3] += 1000
    after, _ = games.held_out(x, y, week)
    np.testing.assert_allclose(before[week == 3], after[week == 3])
    assert not np.allclose(before[week == 2], after[week == 2])


def test_gap_is_the_difference_of_the_two_errors() -> None:
    z = pd.DataFrame({"y": [1.0, -1.0, 3.0, 5.0], "a": 0.0, "b": [1.0, -1.0, 3.0, 5.0], "week": [0, 0, 1, 1]})  # fmt: skip
    said = layer.gap(z, "a", "b", draws=200)
    assert said["rmse"] == pytest.approx(3.0)
    assert said["interval"][0] == pytest.approx(1.0) and said["interval"][1] == pytest.approx(17**0.5)  # fmt: skip


def test_summed_is_home_less_away_and_covers_games_without_rows() -> None:
    t = pd.DataFrame({"game": [1, 1, 2], "w": [0.5, -0.5, 1.0], "v": [4.0, 2.0, 3.0]})
    np.testing.assert_allclose(layer.summed(t, t.v, [2, 1, 9]), [3.0, 1.0, 0.0])


def test_weights_are_least_squares_and_errors_grow_when_weeks_move_together() -> None:
    rng = np.random.default_rng(1)
    week = np.repeat(np.arange(80), 10)
    x = np.column_stack([rng.normal(size=80)[week], rng.normal(size=800)])
    alone = layer.weights(x, x @ [1.0, 2.0] + rng.normal(size=800), week, 1)
    joint = layer.weights(x, x @ [1.0, 2.0] + rng.normal(size=80)[week], week, 1)
    assert len(alone["weights"]) == 1 and abs(alone["weights"][0] - 1) < 0.15
    assert joint["errors"][0] > 2 * alone["errors"][0]


def test_agreement_uses_weights_and_reads_ours_over_theirs() -> None:
    theirs = np.array([-1.0, 0.0, 1.0, 50.0])
    part = (2 * theirs + 1, theirs, np.array([1.0, 1.0, 1.0, 0.0]))
    assert rapm.agreement([part]) == pytest.approx([1.0, 2.0])
    t = pd.DataFrame({"a": part[0][:3], "b": theirs[:3], "p_mpg": 1.0})
    said = ratings.agree(t, "a", "b")
    assert said["spread over EPM's"] == pytest.approx(2) and said["mean less EPM's"] == pytest.approx(1)  # fmt: skip


def test_skill_fit_recovers_the_clock_that_made_the_skills() -> None:
    rng = np.random.default_rng(2)
    row = np.repeat(np.arange(300), 40)
    t = {"row": row, "days": np.tile(np.arange(40) * 10.0, 300), "poss": rng.uniform(0, 3000, 12000),
         "d": np.ones(12000), "n": rng.normal(size=12000), "w": np.ones(300), "form": np.column_stack([np.ones(300), np.zeros((300, 4))])}  # fmt: skip
    w = 2.0 ** (-t["days"] / 100)
    t["y"] = np.bincount(row, w * t["n"]) / (np.bincount(row, w) + 5)
    right, _ = skills.solve(t, np.array([2.0, 6.0, np.log10(5)]), (True, False))
    wrong, _ = skills.solve(t, np.array([3.0, 6.0, np.log10(5)]), (True, False))
    assert right < 1e-9 < 0.05 < wrong


def test_forecasts_ahead_ignore_later_weeks() -> None:
    rng = np.random.default_rng(3)
    x, y, week = rng.normal(size=(200, 2)), rng.normal(size=200), np.repeat(np.arange(20), 10)
    before = games.ahead(x, y, week)
    y[week >= 12] += 50
    after = games.ahead(x, y, week)
    np.testing.assert_array_equal(before[week <= 12], after[week <= 12])
    assert np.isnan(before[week < 6]).all() and not np.isnan(before[week >= 6]).any()
