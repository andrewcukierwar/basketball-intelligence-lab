import itertools
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from bil.evaluation import m12_pure_compare as compare
from bil.evaluation import m12_pure_errors as errors
from bil.evaluation import m12_pure_families as pure


def test_shapley_splits_gain_and_is_additive() -> None:
    worth = {"core6": 1.0, "xrapm": 3.0, "sdv": 0.0}
    names = tuple(pure.FAMILY_ARMS)
    value = {
        frozenset(combo): sum(worth[n] for n in combo)
        for size in range(len(names) + 1)
        for combo in itertools.combinations(names, size)
    }
    assert pure.shapley(value, names)["main"] == pytest.approx(worth)


def test_gates_require_gain_interval_loss_and_bias() -> None:
    arm = {"margin_rmse": 14.0, "win_log_loss": 0.6, "bias_pred_minus_actual": 0.1, "win_bias": 0.0}
    cand = {**arm, "margin_rmse": 13.7}
    paired = {f"x_minus_{c}": {"delta_rmse": -0.3, "ci95": [-0.4, -0.2]} for c in compare.CONTROLS}
    cohort = {"arms": {"x": cand, **{c: arm for c in compare.CONTROLS}}, "paired": paired}
    card = {"gold": cohort, "silver": cohort}
    assert all(v["passed"] for v in compare.gates(card, "x").values())
    cand["win_bias"] = 0.05
    assert not any(v["passed"] for v in compare.gates(card, "x").values())


def test_suite_loader_rejects_other_objects(tmp_path: Path) -> None:
    path = tmp_path / "suite.pkl"
    path.write_bytes(b"\x80\x04]\x94.")
    with pytest.raises(ValueError, match="suite cache"):
        pure.load_suite(path)


def test_week_start_is_the_cutoff_for_every_game_in_the_week() -> None:
    tue, thu, next_tue = date(2022, 1, 4), date(2022, 1, 6), date(2022, 1, 11)
    games = [
        SimpleNamespace(game_id=i, season=2021, day=d, week_monday_ord=d.toordinal() - d.weekday())
        for i, d in enumerate((tue, thu, next_tue))
    ]
    assert errors.week_starts(games) == {0: tue, 1: tue, 2: next_tue}
    played = [errors.TeamGame(d, {1: 30.0}, frozenset({1})) for d in (tue, thu)]
    sources = errors.Sources({}, set(), {"A": played}, {})
    assert errors.recent(sources, "A", errors.week_starts(games)[1]) == []
    assert errors.recent(sources, "A", errors.week_starts(games)[2]) == played


def test_restrictions_come_only_from_the_selected_report() -> None:
    used, later = datetime(2022, 1, 4, 23, tzinfo=UTC), datetime(2022, 1, 4, 23, 30, tzinfo=UTC)
    report = SimpleNamespace(
        published=used, team_statuses=lambda team: {7: "questionable"} if team == "A" else None
    )
    word = errors.RESTRICTION_WORDS[0]
    rows = [
        (1, "A", 7, used, word),
        (1, "A", 8, used, word),  # not in the validated block
        (1, "B", 7, used, word),  # that team's block is unusable
        (1, "A", 7, used - timedelta(hours=1), word),
        (1, "A", 7, later, word),
        (2, "A", 7, used, word),  # no report selected
    ]
    assert errors.restrictions({1: report}, rows) == {(1, 7)}
    assert errors.restrictions({1: report}, rows[3:]) == set()


def test_blend_choice_ignores_later_development_results() -> None:
    start = date(2021, 10, 18)
    games = [
        SimpleNamespace(
            season=2021 if w < 40 else 2023,
            day=start + timedelta(weeks=w),
            known_ord=(start + timedelta(weeks=w)).toordinal(),
            week_monday_ord=(start + timedelta(weeks=w)).toordinal(),
            margin=0.0,
        )
        for w in range(45)
        for _ in range(20)
    ]
    week = np.repeat(np.arange(45), 20)
    margins = {
        "all10_equal": np.full(900, 5.0),
        "all10_a": np.where(week < 20, 1.0, 9.0),
        "all10_b": np.where(week < 20, 2.0, 0.0),
    }
    _, chosen = compare.walk_forward_blend(games, margins)
    assert chosen[0] == "all10_equal"
    assert chosen[19 * 20] == "all10_a"
    assert chosen[-1] == "all10_b"
