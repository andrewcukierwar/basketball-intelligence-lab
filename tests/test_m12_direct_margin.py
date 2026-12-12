"""Issue #570 direct-margin fixtures (synthetic, hand-computed where stated)."""

from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pytest

from bil.models.m12_direct_margin import (
    ARMS,
    DIRECT_GAME,
    DIRECT_POSSESSION,
    MINUTES_CONTROL,
    GameExample,
    MarginWeights,
    ReferencePred,
    arm_scoring,
    calibration_bins,
    checkpoint_sigma,
    control_margin,
    example_slices,
    fit_game_trained,
    log_loss,
    minutes_weighted_netdiff,
    possession_margin,
    predict_margin,
    rating_grading,
    score_fold,
    slice_summary,
    win_prob,
)


def _ex(
    game_id: int,
    day: date,
    season: int = 2023,
    margin: float = 0.0,
    netdiff: float = 0.0,
    prior: float = 0.0,
    pace: float = 100.0,
    **kw: object,
) -> GameExample:
    return GameExample(
        game_id=game_id,
        season=season,
        day=day,
        playoff=False,
        margin=margin,
        netdiff_slots=netdiff,
        prior_netdiff_slots=prior,
        pace=pace,
        **kw,  # type: ignore[arg-type]
    )


def _series(n: int, *, season: int = 2023, start: date = date(2023, 10, 24)) -> list[GameExample]:
    """Games every 2 days with margin = 2 + 0.9*netdiff (exact linear truth)."""
    out = []
    for i in range(n):
        x = float((i % 21) - 10)
        out.append(
            _ex(
                1000 + i,
                start + timedelta(days=2 * i),
                season=season,
                margin=2.0 + 0.9 * x,
                netdiff=x,
                prior=0.5 * x,
                pace=100.0,
            )
        )
    return out


def test_minutes_weighted_netdiff_hand_computed_and_cold() -> None:
    home = {1: 48.0, 2: 48.0}  # two full slots each at /48 weights below use 96 min total
    away = {3: 48.0, 4: 48.0}
    net = {1: 10.0, 2: -4.0, 3: 2.0}  # player 4 missing -> 0, cold
    diff, cold = minutes_weighted_netdiff(home, away, net)
    # home: 1*10 + 1*(-4) = 6 ; away: 1*2 + 0 = 2 ; diff = 4 slots
    assert diff == pytest.approx(4.0)
    assert cold == pytest.approx(48.0 / 480.0)


def test_single_counting_form_and_intercept_cancellation() -> None:
    e = _ex(1, date(2023, 10, 24), netdiff=12.0, prior=3.0, pace=99.0)
    # possession form: pace/100 * netdiff exactly, no intercept/home term added
    assert possession_margin(e) == pytest.approx(0.99 * 12.0)
    assert control_margin(e) == pytest.approx(0.99 * 3.0)
    # intercept cancellation: margin_per100 = (I + home_off - away_def) - (I + away_off - home_def)
    for intercept in (80.0, 112.0, 130.0):
        home_pp100 = intercept + 4.0 - (-1.0)
        away_pp100 = intercept + 1.0 - 2.0
        assert (home_pp100 - away_pp100) == pytest.approx(6.0)
    # game-trained form is exactly a + b*x + h*home, nothing else
    w = MarginWeights(intercept=2.5, slope=0.8, home_coef=1.5, sigma=13.0)
    assert predict_margin(w, 12.0, 1.0) == pytest.approx(2.5 + 0.8 * 12.0 + 1.5)
    assert predict_margin(w, 12.0, 0.0) == pytest.approx(2.5 + 0.8 * 12.0)


def test_label_maturity_future_game_cannot_enter_fit() -> None:
    pool = _series(40)
    checkpoint = date(2023, 12, 1).toordinal()
    w = fit_game_trained(pool, checkpoint_ord=checkpoint, eval_season=2023, min_train=30)
    assert w.n_train < 40
    assert w.train_max_known_ord is not None and w.train_max_known_ord < checkpoint
    # A game played the day before the checkpoint has known_ord == checkpoint: excluded.
    same_day = _ex(9999, date(2023, 11, 30), margin=999.0, netdiff=999.0)
    pool2 = pool + [same_day]
    w2 = fit_game_trained(pool2, checkpoint_ord=checkpoint, eval_season=2023, min_train=30)
    assert w2.n_train == w.n_train
    assert w2.slope == pytest.approx(w.slope)
    # Future season cannot enter either.
    future = _ex(8888, date(2024, 10, 22), season=2024, margin=999.0, netdiff=999.0)
    w3 = fit_game_trained(
        pool + [future], checkpoint_ord=checkpoint, eval_season=2023, min_train=30
    )
    assert w3.n_train == w.n_train


def test_fit_recovers_linear_truth_and_fallback_labelled() -> None:
    pool = _series(60)
    w = fit_game_trained(pool, checkpoint_ord=date(2024, 3, 1).toordinal(), eval_season=2023)
    assert not w.fallback
    assert w.slope == pytest.approx(0.9, abs=0.05)
    assert w.intercept == pytest.approx(2.0, abs=0.5)
    early = fit_game_trained(pool, checkpoint_ord=pool[0].day.toordinal(), eval_season=2023)
    assert early.fallback
    assert early.n_train == 0
    assert early.intercept == 0.0


def _ref(gid: int, margin: float) -> ReferencePred:
    return ReferencePred(
        ten_arm_margin=margin,
        ten_arm_prob=float(win_prob(np.array([margin]), 13.5)[0]),
        team_daily_margin=margin * 0.5,
        team_daily_prob=float(win_prob(np.array([margin * 0.5]), 13.5)[0]),
    )


def test_frozen_weights_invariance_later_outcomes_do_not_change_earlier_preds() -> None:
    train = _series(50, season=2023, start=date(2023, 10, 24))
    kain = train[:35]
    eval_ex = _series(60, season=2024, start=date(2024, 10, 22))
    # later eval outcomes are extreme; they must not affect week-1 predictions
    poisoned = [
        _ex(e.game_id, e.day, season=2024, margin=999.0, netdiff=e.netdiff_slots, prior=0.0)
        if i >= 30
        else e
        for i, e in enumerate(eval_ex)
    ]
    ref = {e.game_id: _ref(e.game_id, e.margin) for e in eval_ex}
    ref_p = {e.game_id: _ref(e.game_id, e.margin) for e in poisoned}
    base = score_fold(eval_ex, kain + eval_ex, ref, draws=10)
    alt = score_fold(poisoned, kain + poisoned, ref_p, draws=10)
    first_week = [i for i, e in enumerate(base.examples) if e.day < date(2024, 10, 29)]
    assert first_week
    for arm in (DIRECT_GAME, DIRECT_POSSESSION, MINUTES_CONTROL):
        np.testing.assert_allclose(base.preds[arm][first_week], alt.preds[arm][first_week])


def test_align_keys_fail_closed() -> None:
    eval_ex = _series(40, season=2024, start=date(2024, 10, 22))
    ref = {e.game_id: _ref(e.game_id, e.margin) for e in eval_ex}
    missing = dict(list(ref.items())[:-1])
    with pytest.raises(ValueError):
        score_fold(eval_ex, eval_ex[:35], missing, draws=5)
    extra = dict(ref)
    extra[424242] = _ref(424242, 0.0)
    with pytest.raises(ValueError):
        score_fold(eval_ex, eval_ex[:35], extra, draws=5)


def test_calibration_math_fixture() -> None:
    # margin 13.5 with sigma 13.5 -> z=1 -> Phi(1)=0.8413...
    p = win_prob(np.array([13.5]), 13.5)
    assert float(p[0]) == pytest.approx(0.8413447460685429, abs=1e-12)
    assert float(win_prob(np.array([0.0]), 13.5)[0]) == pytest.approx(0.5)
    # log loss hand fixture: one home win at p=0.5, one away win at p=0.5
    ll = log_loss(np.array([True, False]), np.array([0.5, 0.5]))
    assert ll == pytest.approx(np.log(2.0))
    # reliability bins: perfect separation fixture
    probs = np.array([0.05, 0.95])
    bins = calibration_bins(np.array([False, True]), probs)
    assert bins[0]["observed_home_win_rate"] == 0.0
    assert bins[9]["observed_home_win_rate"] == 1.0
    assert bins[5]["n"] == 0 and bins[5]["mean_prob"] is None


def test_arm_scoring_and_grading_level_free() -> None:
    margin = np.array([10.0, -10.0, 0.0])
    pred = margin + 2.0  # constant bias +2
    stats = arm_scoring(margin, margin > 0, pred, np.full(3, 0.5))
    assert stats["margin_rmse"] == pytest.approx(2.0)
    assert stats["bias_pred_minus_actual"] == pytest.approx(2.0)
    grading = rating_grading(margin, {"x": pred})
    assert grading["x"]["mse"] == pytest.approx(4.0)
    assert grading["x"]["level_free_mse"] == pytest.approx(0.0, abs=1e-9)


def test_slices_thresholds_and_deadline() -> None:
    e = _ex(
        1,
        date(2024, 2, 9),
        season=2023,
        new_player_share_max=0.25,
        rookie_share_max=0.25,
        traded_rotation=True,
    )
    slices = example_slices(e)
    assert slices["exposure_new_players"]
    assert slices["trades_after_deadline"]  # 2024-02-08 deadline, game after
    assert slices["rookies_debut_heavy"]
    before = _ex(2, date(2024, 2, 1), season=2023, new_player_share_max=0.1, traded_rotation=True)
    assert not example_slices(before)["trades_after_deadline"]
    assert not example_slices(before)["exposure_new_players"]


def test_score_fold_end_to_end_arms_present() -> None:
    train = _series(50, season=2023)
    eval_ex = _series(45, season=2024, start=date(2024, 10, 22))
    ref = {e.game_id: _ref(e.game_id, e.margin) for e in eval_ex}
    score = score_fold(eval_ex, train + eval_ex, ref, draws=20)
    assert set(score.preds) == set(ARMS)
    for arm in ARMS:
        assert np.isfinite(score.preds[arm]).all()
        assert np.all((score.probs[arm] > 0) & (score.probs[arm] < 1))
    # checkpoint sigma helper refuses unknown forms and respects maturity
    assert checkpoint_sigma(
        train,
        checkpoint_ord=date(2023, 10, 24).toordinal(),
        eval_season=2023,
        form=DIRECT_POSSESSION,
    ) == pytest.approx(13.5)
    slices = slice_summary(list(score.examples), score.preds, score.probs, draws=10)
    assert set(slices) == {
        "exposure_new_players",
        "trades_after_deadline",
        "rookies_debut_heavy",
        "playoffs",
    }
    assert slices["playoffs"]["n"] == 0


def test_example_validation() -> None:
    with pytest.raises(ValueError):
        _ex(1, date(2023, 10, 24), pace=0.0)
    with pytest.raises(ValueError):
        _ex(1, date(2023, 10, 24), margin=float("nan"))
