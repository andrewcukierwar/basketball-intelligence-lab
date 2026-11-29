"""Clock, attribution and independent solver checks for the #215 history fit."""

from dataclasses import replace
from datetime import date

import numpy as np
import pytest

from bil.models.expected_impact import (
    SpmFit,
    as_of_ratings,
    fit_informed,
    predict_informed,
    prepare,
)
from bil.models.rapm.final_history import WINDOWS, fit_history
from bil.models.rapm.multiseason import Analysis, Rows, Scenario, build_matrix
from bil.models.spm import LinearPrior

CUTOFF = date(2023, 10, 1)
AGES = np.asarray([2300, 1826, 1825, 1096, 1095, 731, 730, 365, 1, 0, -1])
PENALTIES = (30.0, 60.0)


def scenario(*, poison: bool = False) -> Analysis:
    rng = np.random.default_rng(215)
    lineups = np.stack([rng.choice(20, 10, replace=False) + 1 for _ in AGES])
    y = np.asarray([100, 0, 100, 200, 100, 100, 0, 200, 300, 200, 100], dtype=np.float64)
    if poison:
        lineups[-2:] += 500
        y[-2:] += 1_000
    games = np.arange(AGES.size, dtype=np.int64)
    rows = Rows(
        season=np.full(AGES.size, 2023),
        playoff=np.zeros(AGES.size, dtype=np.bool_),
        day=CUTOFF.toordinal() - AGES,
        game=games,
        game_ids=tuple(map(str, games)),
        team_game=games,
        possession_seq=games,
        period=np.ones(AGES.size, dtype=np.int64),
        y=y,
        offense=lineups[:, :5],
        defense=lineups[:, 5:],
        context=np.linspace(-1, 1, AGES.size)[:, None],
        no_livedata=np.zeros(AGES.size, dtype=np.bool_),
    )
    design = build_matrix(rows.offense, rows.defense)
    allowed = np.ones(AGES.size, dtype=np.bool_)
    allowed[0] = False
    return Analysis(rows, design, Scenario("matched", allowed), [], [])


def prepare_w2(analysis: Analysis):
    prior = LinearPrior((), np.array([]), np.array([]), np.array([]), 2.0)
    spm = SpmFit((prior, replace(prior, intercept=-1.0)), "synthetic", "test@2023-07-01")
    return prepare(analysis, CUTOFF, spm, [], [])


@pytest.mark.parametrize(
    ("name", "positions", "half_life"),
    [
        ("W2", [6, 7, 8], None),
        ("W3", [4, 5, 6, 7, 8], None),
        ("W5", [2, 3, 4, 5, 6, 7, 8], None),
        ("W5-H365", [2, 3, 4, 5, 6, 7, 8], 365),
        ("W5-H730", [2, 3, 4, 5, 6, 7, 8], 730),
        ("CAREER-H365", [1, 2, 3, 4, 5, 6, 7, 8], 365),
        ("CAREER-H730", [1, 2, 3, 4, 5, 6, 7, 8], 730),
    ],
)
def test_registered_weights(name, positions, half_life):
    analysis = scenario()
    index, weights = analysis.window(CUTOFF, WINDOWS[name])
    assert index.tolist() == positions
    expected = np.ones(index.size) if half_life is None else 0.5 ** (AGES[index] / half_life)
    np.testing.assert_array_equal(weights, expected)


def test_w2_reproduces_incumbent_and_career_matches_independent_prior_fit():
    analysis = scenario()
    prepared = prepare_w2(analysis)
    old = fit_informed(analysis, prepared, *PENALTIES, "incumbent")
    matched = fit_history(analysis, prepared, "W2", *PENALTIES, label="matched")
    np.testing.assert_array_equal(matched.effects, old.effects)
    assert matched.intercept == old.intercept
    name = "CAREER-H730"
    candidate = fit_history(analysis, prepared, name, *PENALTIES, label="candidate")
    index, weight = analysis.window(CUTOFF, WINDOWS[name])
    matrix = analysis.design.matrix
    context = analysis.rows.context @ prepared.gamma
    target = analysis.rows.y[index] - context[index] - prepared.offset[index]
    root = np.sqrt(weight)
    ridge = np.r_[0.0, np.repeat(np.sqrt(PENALTIES), analysis.design.size)]
    dense = np.vstack((matrix[index].toarray() * root[:, None], np.diag(ridge)))
    rhs = np.concatenate((target * root, np.zeros(ridge.size)))
    oracle = np.linalg.lstsq(dense, rhs, rcond=None)[0]
    assert candidate.intercept == pytest.approx(oracle[0], abs=1e-6)
    np.testing.assert_allclose(candidate.effects, oracle[1:], atol=1e-6, rtol=0)

    scored = np.asarray([9, 10])
    forecast = predict_informed(analysis, prepared, candidate, scored)["ei"]
    expected = matrix[scored] @ oracle + context[scored] + prepared.offset[scored]
    np.testing.assert_allclose(forecast, expected, atol=1e-6, rtol=0)


def test_future_outcomes_and_player_ids_do_not_change_the_as_of_career_fit():
    def run(analysis):
        prepared = prepare_w2(analysis)
        result = fit_history(analysis, prepared, "CAREER-H365", *PENALTIES, label="career")
        return as_of_ratings(prepared, result, analysis.design, {"window": "CAREER-H365"})

    base = run(scenario())
    poisoned = run(scenario(poison=True))
    assert poisoned.snapshot_id == base.snapshot_id
    np.testing.assert_array_equal(poisoned.player_ids, base.player_ids)
    np.testing.assert_allclose(poisoned.rating, base.rating, atol=1e-9, rtol=0)
    assert poisoned.intercept == pytest.approx(base.intercept, abs=1e-9)
