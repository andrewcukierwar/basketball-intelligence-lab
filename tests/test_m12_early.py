"""v10 with older injury reports (#833)."""

from __future__ import annotations

import inspect

import numpy as np
import pytest

from bil.evaluation import m12_early as early
from bil.evaluation import m12_frontier as fr
from bil.evaluation import m12_strength as st


def test_every_report_cutoff_moves(monkeypatch: pytest.MonkeyPatch) -> None:
    source = inspect.getsource(fr.build_shared)
    assert source.count("lead_minutes=") == source.count("lead_minutes=30") == 3

    def build_shared(data: int, ratings: int, panel: int) -> dict[str, int]:
        return {"changed": 1, "lead_minutes": 30}

    monkeypatch.setattr(fr, "build_shared", build_shared)
    with pytest.raises(ValueError, match="three report cutoffs"):
        early.build_shared(1440, *([None] * 3))  # type: ignore[arg-type]


def test_forecast_refuses_lines(tmp_path: object) -> None:
    flags = "data ratings panel fixture shared suite core solver output".split()
    argv = ["forecast", "--lead", "30", *(x for f in flags for x in (f"--{f}", "x"))]
    with pytest.raises(SystemExit):
        early.main([*argv, "--lines", "x"])


def test_sides_skip_pushes_and_count_agreement() -> None:
    line = np.array([3.0, 3.0, 3.0, 3.0])
    model = np.array([6.0, 1.0, 8.0, 5.0])
    y = np.array([10.0, 9.0, 3.0, 4.0])  # right, wrong, push, right
    out = early.sides(y, model, line, np.arange(4.0))
    assert out["gap_0"]["picks"] == 3 and out["gap_0"]["right"] == pytest.approx(2 / 3)
    assert out["gap_2"]["picks"] == 3


def test_box_prior_follows_the_minutes() -> None:
    priors = tuple((np.array([1.0, -1.0]), np.array([1.0, -1.0])) for _ in range(3))
    week = st.Week(2020, 5, (1,), np.arange(2), priors)
    minutes = {(1, "A"): {7: 48.0}, (1, "B"): {8: 24.0, 99: 24.0}}
    d = st.Inputs(np.array([7, 8]), ("A", "B"), (), (), (), (week,), minutes, {1: ("A", "B")}, {})

    class Game:
        game_id = 1

    cold = float(np.percentile([2.0, -2.0], 15))
    assert early.box_prior(d, [Game()])[0] == pytest.approx(2.0 - 0.5 * (-2.0 + cold))
