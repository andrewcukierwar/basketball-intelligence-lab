"""Issue #607 possession-grading fixtures (synthetic, hand-computed where stated)."""

from __future__ import annotations

from datetime import date

import numpy as np
import pytest

from bil.models.m12_impact import build_panel
from bil.models.m12_possession_grading import (
    BIL_COMBINED,
    PRIOR_ONLY,
    RESIDUAL_COMPONENT,
    TEAM_DAILY,
    TEN_ARM,
    TEN_ARM_BASE,
    RatingDay,
    aggregate_game_margin,
    bil_fold_predictions,
    common_indices,
    fit_linear_recalibration,
    possession_from_components,
    reconciliation_stats,
    summarize_shared,
    verdicts_from_summaries,
    walk_forward_calibrate,
)


def test_possession_from_components_hand_computed() -> None:
    # Two possessions; possession 0 has segments shares .25/.75, possession 1 one segment.
    seg_poss = np.array([0, 0, 1], dtype=np.int64)
    seg_share = np.array([0.25, 0.75, 1.0])
    off = np.array([[1.0, 2.0, 3.0, 4.0, 5.0], [0.0, 0.0, 0.0, 0.0, 10.0], [2.0] * 5])
    dfn = np.array([[1.0] * 5, [4.0] * 5, [1.0] * 5])
    intercept = np.array([100.0, 110.0])
    pred = possession_from_components(intercept, seg_poss, seg_share, off, dfn, 2)
    # p0: 100 + .25*(15-5) + .75*(10-20) = 100 + 2.5 - 7.5 = 95
    # p1: 110 + (10-5) = 115
    assert pred.tolist() == pytest.approx([95.0, 115.0])


def test_possession_from_components_sign_and_share_validation() -> None:
    seg_poss = np.array([0, 0], dtype=np.int64)
    with pytest.raises(ValueError, match="sum to one"):
        possession_from_components(
            np.array([0.0]),
            seg_poss,
            np.array([0.25, 0.25]),
            np.ones((2, 5)),
            np.ones((2, 5)),
            1,
        )
    with pytest.raises(ValueError, match="non-finite"):
        possession_from_components(
            np.array([np.nan]),
            np.array([0]),
            np.array([1.0]),
            np.ones((1, 5)),
            np.ones((1, 5)),
            1,
        )


def test_common_indices_intersection_and_duplicates_fail_closed() -> None:
    left, right = common_indices([(1, 1), (1, 2), (2, 1)], [(2, 1), (1, 2), (9, 9)])
    assert left.tolist() == [1, 2]
    assert right.tolist() == [1, 0]
    with pytest.raises(ValueError, match="duplicates"):
        common_indices([(1, 1), (1, 1)], [(1, 1)])
    with pytest.raises(ValueError, match="duplicates"):
        common_indices([(1, 1)], [(1, 1), (1, 1)])
    with pytest.raises(ValueError, match="no shared keys"):
        common_indices([(1, 1)], [(2, 2)])


def test_fit_linear_recalibration_and_identity_fallback() -> None:
    pred = np.array([0.0, 1.0, 2.0, 3.0])
    y = 5.0 + 2.0 * pred
    a, b = fit_linear_recalibration(y, pred)
    assert (a, b) == pytest.approx((5.0, 2.0))
    assert fit_linear_recalibration(y, np.ones(4)) == (0.0, 1.0)
    assert fit_linear_recalibration(y[:1], pred[:1]) == (0.0, 1.0)


def _walk_fixture(
    n_weeks: int = 6, per_week: int = 10
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    known: list[int] = []
    week: list[int] = []
    pred: list[float] = []
    y: list[float] = []
    base = date(2023, 10, 23).toordinal()  # a Monday
    for w in range(n_weeks):
        for i in range(per_week):
            day = base + 7 * w + (i % 5)
            known.append(day)
            week.append(base + 7 * w)
            p = float(i - 4)
            pred.append(p)
            y.append(3.0 + 1.5 * p)  # exact linear truth, same every week
    return (
        np.array(y),
        np.array(pred),
        np.array(known, dtype=np.int64),
        np.array(week, dtype=np.int64),
    )


def test_walk_forward_uses_only_strictly_earlier_rows() -> None:
    y, pred, known, week = _walk_fixture()
    out, params = walk_forward_calibrate(y, pred, known, week, min_train=10)
    weeks_sorted = sorted(params)
    first = weeks_sorted[0]
    assert params[first]["fallback_identity"] is True  # no earlier rows
    assert params[first]["train_n"] == 0
    second = weeks_sorted[1]
    assert params[second]["train_n"] == 10
    assert params[second]["intercept"] == pytest.approx(3.0)
    assert params[second]["slope"] == pytest.approx(1.5)
    assert out[week == second].tolist() == pytest.approx(y[week == second].tolist())
    # Future mutation invariance: poison every row from week index 3 onward;
    # earlier weeks' calibrated predictions and parameters must not change.
    y2 = y.copy()
    late = week >= weeks_sorted[3]
    y2[late] = 9999.0
    out2, params2 = walk_forward_calibrate(y2, pred, known, week, min_train=10)
    early = week < weeks_sorted[3]
    assert out2[early].tolist() == pytest.approx(out[early].tolist())
    assert params2[weeks_sorted[2]] == params[weeks_sorted[2]]


def test_aggregate_game_margin_and_reconciliation_hand_computed() -> None:
    pred = np.array([100.0, 200.0, 50.0, 150.0])
    sign = np.array([1.0, -1.0, 1.0, 1.0])
    games = np.array([7, 7, 9, 9], dtype=np.int64)
    agg = aggregate_game_margin(pred, sign, games)
    # game 7: (100-200)/100 = -1 ; game 9: (50+150)/100 = 2
    assert agg == pytest.approx({7: -1.0, 9: 2.0})
    stats = reconciliation_stats(agg, {7: -1.5, 9: 2.0})
    assert stats["n_games"] == 2
    assert stats["mean_gap"] == pytest.approx(0.25)
    assert stats["mae_gap"] == pytest.approx(0.25)
    assert stats["correlation"] == pytest.approx(1.0)
    with pytest.raises(ValueError, match=r"\+/-1"):
        aggregate_game_margin(pred, np.array([1.0, 0.0, 1.0, 1.0]), games)


def _mini_panel_and_ratings(
    missing_player: bool = False,
) -> tuple[object, dict[tuple[int, int], RatingDay]]:
    # Players 101..110; two possessions on 2023-10-24 (ordinal known below).
    players = tuple(range(101, 111))
    day = date(2023, 10, 24)
    seg_poss = np.array([0, 0, 1], dtype=np.int64)
    seg_share = np.array([0.5, 0.5, 1.0])
    seg_off = np.array(
        [
            [101, 102, 103, 104, 105],
            [106, 107, 108, 109, 110],
            [101, 102, 103, 104, 105],
        ],
        dtype=np.int64,
    )
    seg_def = np.array(
        [
            [106, 107, 108, 109, 110],
            [101, 102, 103, 104, 105],
            [106, 107, 108, 109, 110],
        ],
        dtype=np.int64,
    )
    panel = build_panel(
        player_ids=players,
        season=np.array([2023, 2023], dtype=np.int64),
        known_ord=np.array([day.toordinal(), day.toordinal()], dtype=np.int64),
        game_code=np.array([555, 555], dtype=np.int64),
        regular=np.array([True, True]),
        y_pp100=np.array([100.0, 200.0]),
        offense_team=np.array(["H", "A"], dtype=object),
        defense_team=np.array(["A", "H"], dtype=object),
        stable=np.array([True, True]),
        seg_possession=seg_poss,
        seg_share=seg_share,
        seg_offense=seg_off,
        seg_defense=seg_def,
    )
    values: dict[int, tuple[float, float, float, float, float, float]] = {}
    for pid in players:
        if missing_player and pid == 110:
            continue
        # off=2, def=1, prior_off=0.5, prior_def=0.25, resid_off=1.5, resid_def=0.75
        values[pid] = (2.0, 1.0, 0.5, 0.25, 1.5, 0.75)
    ratings = {(2023, day.toordinal()): RatingDay(values=values, intercept=100.0)}
    return panel, ratings


def test_bil_fold_predictions_algebra_and_prior_identity() -> None:
    panel, ratings = _mini_panel_and_ratings()
    out = bil_fold_predictions(panel, 2023, ratings)  # type: ignore[arg-type]
    # combined: 100 + (5*2 - 5*1) = 105 (shares sum to 1 per possession)
    assert out["combined"].tolist() == pytest.approx([105.0, 105.0])
    # prior-only: 100 + (5*0.5 - 5*0.25) = 101.25 ; residual comp: 100 + (5*1.5-5*0.75)=103.75
    assert out["prior_component"].tolist() == pytest.approx([101.25, 101.25])
    assert out["residual_component"].tolist() == pytest.approx([103.75, 103.75])
    # components partition the centered effects: combined - I = (prior - I) + (resid - I)
    assert float(out["combined"][0]) - 100.0 == pytest.approx(
        (float(out["prior_component"][0]) - 100.0) + (float(out["residual_component"][0]) - 100.0)
    )
    assert out["support"].tolist() == [True, True]


def test_bil_fold_predictions_missing_player_loses_support() -> None:
    panel, ratings = _mini_panel_and_ratings(missing_player=True)
    out = bil_fold_predictions(panel, 2023, ratings)  # type: ignore[arg-type]
    # Player 110 appears in both possessions' segments with positive share.
    assert out["support"].tolist() == [False, False]


def test_summarize_shared_level_free_and_contrasts() -> None:
    y, pred, known, week = _walk_fixture(n_weeks=8, per_week=20)
    game = (known - known.min()) % 37 + 1000
    preds = {
        BIL_COMBINED: y.copy(),  # perfect
        TEN_ARM: pred + 50.0,  # shifted/scaled version of the same signal
        TEN_ARM_BASE: pred + 50.0,
        PRIOR_ONLY: pred + 50.0,
        RESIDUAL_COMPONENT: pred + 50.0,
        TEAM_DAILY: pred + 50.0,
    }
    summary = summarize_shared(
        y, preds, known, week, game.astype(np.int64), draws=200, seed=535, min_train=20
    )
    assert summary["arms"][BIL_COMBINED]["mse"] == pytest.approx(0.0)
    assert summary["arms"][TEN_ARM]["level_free_mse"] > 0
    contrast = summary["contrasts"]["bil548_combined_minus_ten_arm_possession"]
    assert contrast["delta_level_free_mse"] < 0
    assert contrast["delta_level_free_week_ci95"][1] < 0
    # Walk-forward recalibration repairs the affine arm after the first pool exists.
    assert (
        summary["arms"][TEN_ARM]["walk_forward_calibrated"]["mse"] < summary["arms"][TEN_ARM]["mse"]
    )


def _contrast(delta: float, lo: float, hi: float) -> dict[str, object]:
    return {
        "bil548_combined_minus_ten_arm_possession": {
            "delta_level_free_mse": delta,
            "delta_level_free_week_ci95": [lo, hi],
        }
    }


def test_verdicts_from_summaries_branches() -> None:
    both_neg = {
        "gold_2023_24": {"contrasts": _contrast(-10.0, -20.0, -1.0)},
        "gold_2024_25": {"contrasts": _contrast(-5.0, -9.0, -0.5)},
    }
    out = verdicts_from_summaries(both_neg)
    assert out["verdict"].startswith("bil548_level_free_advantage")
    assert out["adoption"].startswith("none_measurement_only")
    both_pos = {
        "gold_2023_24": {"contrasts": _contrast(10.0, 1.0, 20.0)},
        "gold_2024_25": {"contrasts": _contrast(5.0, 0.5, 9.0)},
    }
    assert verdicts_from_summaries(both_pos)["verdict"].startswith("ten_arm_level_free_advantage")
    mixed = {
        "gold_2023_24": {"contrasts": _contrast(-10.0, -20.0, 1.0)},
        "gold_2024_25": {"contrasts": _contrast(-5.0, -9.0, -0.5)},
    }
    assert verdicts_from_summaries(mixed)["verdict"].startswith(
        "level_free_shared_key_grading_inconclusive"
    )
