"""Synthetic, independently computed checks for the #223 fit arms."""

from dataclasses import replace
from datetime import date, timedelta

import numpy as np
import pytest

from bil.models import expected_impact
from bil.models.rapm import final_context as fc
from bil.models.rapm import multiseason as ms
from bil.models.spm import LinearPrior

OPENING = date(2023, 10, 1)


@pytest.fixture
def prepared():
    rng = np.random.default_rng(223)
    offsets = np.r_[[-731, -730], np.arange(-120, 20)]
    n = offsets.size
    lineups = np.array([rng.choice(np.arange(1, 19), size=10, replace=False) for _ in offsets])
    lineups[1, 0] = 19  # Seen in training on offense only.
    lineups[-1, 0] = 20  # Known in the scoring roster only.
    offense, defense = lineups[:, :5], lineups[:, 5:]

    z = rng.normal(size=(n, len(ms.CONTEXT_COLUMNS)))
    z[:, -1] = 0  # The all-zero-column convention applies even to the joint arm.
    prior_offense, prior_defense = rng.normal(2, 3, size=(2, 21))
    prior = prior_offense[offense].sum(axis=1) - prior_defense[defense].sum(axis=1)
    result = 100 + prior + z @ np.arange(z.shape[1]) + rng.normal(size=n)
    result[offsets >= 0] += 20 * z[offsets >= 0, 0]  # Change later rolling slopes.

    rows = ms.Rows(
        season=np.full(n, 2023),
        playoff=np.zeros(n, dtype=bool),
        day=OPENING.toordinal() + offsets,
        game=np.arange(n),
        game_ids=tuple(f"game-{i}" for i in range(n)),
        team_game=np.arange(n),
        possession_seq=np.zeros(n, dtype=np.int64),
        period=np.ones(n, dtype=np.int64),
        y=result,
        offense=offense,
        defense=defense,
        context=z,
        no_livedata=np.zeros(n, dtype=bool),
    )
    available = np.ones(n, dtype=bool)
    available[2] = False  # The matched ownership scenario excludes this row.
    design = ms.build_matrix(offense, defense)
    analysis = ms.Analysis(rows, design, ms.Scenario("matched", available), [], [])
    return analysis, prior


def dense_players(analysis, index, response, context):
    """Solve dense normal equations over the intercept, context and signed player columns."""
    design = analysis.design
    unpenalized = np.column_stack((np.ones(index.size), context))
    full = np.column_stack((unpenalized, design.players[index].toarray()))
    penalty = np.r_[np.zeros(unpenalized.shape[1]), np.full(2 * design.size, 8_000.0)]
    coefficients = np.linalg.solve(full.T @ full + np.diag(penalty), full.T @ response)
    return (
        coefficients[0],
        coefficients[1 : unpenalized.shape[1]],
        coefficients[unpenalized.shape[1] :],
    )


@pytest.mark.parametrize("arm", ["no_context", "rolling_offset", "frozen_offset", "joint_context"])
def test_fits_and_predictions_match_independent_dense_oracles(prepared, arm):
    analysis, prior = prepared
    rows = analysis.rows
    index = np.flatnonzero(
        analysis.scenario.available
        & (rows.day >= OPENING.toordinal() - 730)
        & (rows.day < OPENING.toordinal())
    )
    opening_offset = fc.freeze_opening_offset(analysis, OPENING) if arm == "frozen_offset" else None
    fit = fc.fit_context_arm(analysis, OPENING, prior, arm, opening_offset=opening_offset)
    np.testing.assert_array_equal(fit.training_index, index)

    z = rows.context[index]
    active = np.any(z != 0, axis=0)
    gamma = np.zeros(z.shape[1])
    if arm == "joint_context":
        intercept, gamma[active], player_effects = dense_players(
            analysis, index, rows.y[index] - prior[index], z[:, active]
        )
    else:
        if arm != "no_context":
            design = np.column_stack((np.ones(index.size), z[:, active]))
            gamma[active] = np.linalg.lstsq(design, rows.y[index], rcond=None)[0][1:]
        intercept, _, player_effects = dense_players(
            analysis, index, rows.y[index] - prior[index] - z @ gamma, np.empty((index.size, 0))
        )
    assert fit.players.intercept == pytest.approx(intercept, abs=1e-8)
    assert fit.unsupported_columns == ("final_two_minutes",)
    np.testing.assert_allclose(fit.slopes, gamma, atol=1e-8)
    np.testing.assert_allclose(fit.players.effects, player_effects, atol=1e-8)
    offense, defense = np.split(fit.players.effects, 2)
    assert offense[analysis.design.player_ids.index(20)] == 0
    assert defense[analysis.design.player_ids.index(19)] == 0
    assert offense.sum() == pytest.approx(0, abs=1e-8)
    assert defense.sum() == pytest.approx(0, abs=1e-8)
    scored = np.flatnonzero(rows.day >= OPENING.toordinal())
    expected = (
        intercept
        + analysis.design.players[scored] @ player_effects
        + rows.context[scored] @ gamma
        + prior[scored]
    )
    np.testing.assert_allclose(
        fc.predict_context_arm(analysis, fit, prior, scored), expected, atol=1e-8
    )


def test_rolling_offset_matches_the_existing_ei_v1_path(prepared):
    analysis, _ = prepared
    cold_offense = LinearPrior((), np.empty(0), np.empty(0), np.empty(0), 2.2)
    prior = expected_impact.SpmFit(
        (cold_offense, replace(cold_offense, intercept=0.8)), "synthetic", "fixture@2023-07-01"
    )
    snapshot = expected_impact.prepare(analysis, OPENING, prior, [], [])
    historical = expected_impact.fit_informed(analysis, snapshot, 8_000.0, 8_000.0, "historical")
    rolling = fc.fit_context_arm(analysis, OPENING, snapshot.offset, "rolling_offset")
    scored = np.flatnonzero(analysis.rows.day >= OPENING.toordinal())
    predicted = fc.predict_context_arm(analysis, rolling, snapshot.offset, scored)
    expected = expected_impact.predict_informed(analysis, snapshot, historical, scored)["ei"]
    np.testing.assert_allclose(predicted, expected, rtol=0, atol=1e-10)


@pytest.mark.parametrize("regime", ["exclude_no_action", "exclude_garbage_time"])
def test_training_sensitivities_freeze_separately_without_filtering_forecasts(prepared, regime):
    analysis, prior = prepared
    rows = analysis.rows
    scored = np.flatnonzero(rows.day >= OPENING.toordinal())
    excluded = np.zeros(len(rows), dtype=bool)
    excluded[(rows.day < OPENING.toordinal()) & (rows.context[:, 0] > 0)] = True
    excluded[scored[0]] = True  # A diagnostic label cannot change the common scoring pool.
    frozen = fc.freeze_opening_offset(analysis, OPENING, regime=regime, excluded=excluded)
    rolling_fit = fc.fit_context_arm(
        analysis, OPENING, prior, "rolling_offset", regime=regime, excluded=excluded
    )
    frozen_fit = fc.fit_context_arm(
        analysis,
        OPENING,
        prior,
        "frozen_offset",
        regime=regime,
        excluded=excluded,
        opening_offset=frozen,
    )
    np.testing.assert_array_equal(rolling_fit.slopes, frozen_fit.slopes)
    assert not np.any(excluded[frozen_fit.training_index])
    assert fc.predict_context_arm(analysis, frozen_fit, prior, scored).shape == scored.shape
    later = OPENING + timedelta(days=12)
    future_fit = fc.fit_context_arm(
        analysis,
        later,
        prior,
        "frozen_offset",
        regime=regime,
        excluded=excluded,
        opening_offset=frozen,
    )
    updated_fit = fc.fit_context_arm(
        analysis, later, prior, "rolling_offset", regime=regime, excluded=excluded
    )
    np.testing.assert_array_equal(future_fit.slopes, frozen_fit.slopes)
    assert not np.allclose(updated_fit.slopes, frozen_fit.slopes)
    with pytest.raises(ValueError, match="this regime"):
        fc.fit_context_arm(analysis, later, prior, "frozen_offset", opening_offset=frozen)


def test_later_cutoff_cannot_freeze_or_supply_an_opening_offset(prepared):
    analysis, prior = prepared
    later = OPENING + timedelta(days=12)
    with pytest.raises(ValueError, match="registered 2023-10-01 cutoff"):
        fc.freeze_opening_offset(analysis, later)

    rolling = fc.fit_context_arm(analysis, later, prior, "rolling_offset")
    later_offset = fc.OpeningOffset(later, "canonical", tuple(rolling.slopes))
    with pytest.raises(ValueError, match="registered 2023-10-01 cutoff"):
        fc.fit_context_arm(analysis, later, prior, "frozen_offset", opening_offset=later_offset)


def test_cutoff_and_game_disjointness_are_enforced(prepared):
    analysis, prior = prepared
    rows = analysis.rows
    scored = np.flatnonzero(rows.day >= OPENING.toordinal())
    missing_outcomes = np.where(rows.day < OPENING.toordinal(), rows.y, np.nan)
    games = rows.game.copy()
    games[scored[0]] = rows.game[1]
    without_targets = ms.Analysis(
        replace(rows, y=missing_outcomes, game=games), analysis.design, analysis.scenario, [], []
    )
    fit = fc.fit_context_arm(without_targets, OPENING, prior, "joint_context")
    original_fit = fc.fit_context_arm(analysis, OPENING, prior, "joint_context")
    np.testing.assert_array_equal(fit.players.effects, original_fit.players.effects)
    with pytest.raises(ValueError, match="before the fit cutoff"):
        fc.predict_context_arm(without_targets, fit, prior, np.array([1]))
    with pytest.raises(ValueError, match="unique and eligible"):
        fc.predict_context_arm(without_targets, fit, prior, scored[[1, 1]])
    with pytest.raises(ValueError, match="valid positions"):
        fc.predict_context_arm(without_targets, fit, prior, np.array([True]))
    with pytest.raises(ValueError, match="scored game was in the training"):
        fc.predict_context_arm(without_targets, fit, prior, scored)
    assert np.isfinite(fc.predict_context_arm(without_targets, fit, prior, scored[1:])).all()


def test_joint_omissions_and_unavailable_fits(prepared, monkeypatch):
    analysis, prior = prepared
    for column in ("offense_home", "margin_clipped"):
        omitted = fc.fit_context_arm(analysis, OPENING, prior, "joint_context", omit_context=column)
        assert omitted.slopes[ms.CONTEXT_COLUMNS.index(column)] == 0.0
        assert omitted.omitted_context == column
    with pytest.raises(ValueError, match="canonical joint fit"):
        fc.fit_context_arm(analysis, OPENING, prior, "rolling_offset", omit_context="offense_home")

    z = analysis.rows.context.copy()
    z[:, 1] = z[:, 0]
    collinear = ms.Analysis(
        replace(analysis.rows, context=z), analysis.design, analysis.scenario, [], []
    )
    for arm in ("joint_context", "rolling_offset"):
        with pytest.raises(ValueError, match="collinear"):
            fc.fit_context_arm(collinear, OPENING, prior, arm)

    joint = fc.fit_context_arm(analysis, OPENING, prior, "joint_context")
    nonconverged = replace(joint.players, info={**joint.players.info, "converged": 0.0})
    monkeypatch.setattr(fc, "fit_joint", lambda *_: (nonconverged, joint.slopes))
    with pytest.raises(RuntimeError, match="did not converge"):
        fc.fit_context_arm(analysis, OPENING, prior, "joint_context")
