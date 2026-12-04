from datetime import date

import numpy as np
import pytest

from bil.features.box import Appearance
from bil.models.openrapm.development import _box_record
from bil.models.openrapm.reallocation import hold_team_totals


def test_box_record_preserves_shot_counts_and_uses_end_year() -> None:
    row = Appearance(
        "0022100001",
        "7",
        "1",
        "2",
        "regular",
        date(2021, 10, 22),
        30 * 60_000,
        7,
        15,
        3,
        8,
        2,
        4,
        19,
        1,
        7,
        5,
        3,
        2,
        1,
        4,
    )
    box = _box_record(row, 2022)
    assert box["season"] == 2022
    assert [box[k] for k in ("fg3m", "fg3_miss", "fg2m", "fg2_miss", "ftm", "ft_miss")] == [
        3,
        5,
        4,
        3,
        2,
        2,
    ]


def test_reallocation_preserves_each_team_with_trades_and_rank_deficiency() -> None:
    weights = np.array([[400.0, 200, 0, 0], [0, 200, 500, 0], [0, 20, 50, 0]])
    anchor = np.array([1.0, 0.5, -2, -1])
    line = np.array([4.0, -0.5, -1, 2])
    actual = hold_team_totals(line, anchor, weights)
    np.testing.assert_allclose(weights @ actual, weights @ anchor, atol=1e-10)
    assert actual[-1] == line[-1]
    assert not np.array_equal(actual, anchor)


def test_reallocation_refuses_negative_exposure() -> None:
    with pytest.raises(ValueError, match="nonnegative"):
        hold_team_totals(np.zeros(2), np.ones(2), np.array([[10.0, -2]]))


@pytest.mark.parametrize("held", [None, (0.81, 1.07)])
def test_season_ridge_matches_augmented_dense_objective(held: tuple[float, float] | None) -> None:
    from scipy.sparse import csr_matrix

    from bil.models.openrapm.season_ridge import fit_season_ridge

    rng = np.random.default_rng(340)
    n = 12
    p = 2 * n
    lineups = np.zeros((140, p))
    for lineup in lineups:
        lineup[rng.choice(n, size=5, replace=False)] = 1
        lineup[n + rng.choice(n, size=5, replace=False)] = 1
    prior = rng.normal(size=p)
    context = np.column_stack((np.ones(len(lineups)), rng.normal(size=len(lineups))))
    weight = rng.uniform(1, 6, size=len(lineups))
    response = rng.normal(112, 10, len(lineups))
    prediction = fit_season_ridge(
        csr_matrix(lineups), context, response, weight, prior, held_scales=held
    )
    sums = np.column_stack((lineups[:, :n] @ prior[:n], lineups[:, n:] @ prior[n:]))
    free = np.column_stack((context, sums)) if held is None else context
    adjusted = response if held is None else response - sums @ np.asarray(held)
    design = np.column_stack((lineups, free))
    scaled = design * np.sqrt(weight[:, None])
    gram = scaled.T @ scaled + np.diag([13_037.0] * p + [0.0] * free.shape[1])
    expected = np.linalg.solve(gram, scaled.T @ (adjusted * np.sqrt(weight)))
    scales = expected[-2:] if held is None else held
    np.testing.assert_allclose(
        prediction.ratings, expected[:p] + prior * np.repeat(scales, n), atol=1e-8, rtol=0
    )
    np.testing.assert_allclose(prediction.scales, scales, atol=1e-8, rtol=0)


def test_free_scale_ridge_is_stable_under_large_prior_level_shifts() -> None:
    from scipy.sparse import csr_matrix

    from bil.models.openrapm.season_ridge import fit_season_ridge

    rng = np.random.default_rng(343)
    n = 22
    rows = 400
    players = np.zeros((rows, 2 * n))
    for lineup in players:
        lineup[rng.choice(n, 5, replace=False)] = 1
        lineup[n + rng.choice(n, 5, replace=False)] = 1
    matrix = csr_matrix(players)
    context = np.column_stack((np.ones(rows), rng.normal(size=(rows, 3))))
    weight = rng.uniform(0.5, 13, rows)
    response = rng.normal(115, 30, rows)
    prior = rng.normal(size=2 * n)
    baseline = fit_season_ridge(matrix, context, response, weight, prior)
    shifted = fit_season_ridge(matrix, context, response, weight, prior + np.repeat([1e6, -5e5], n))
    np.testing.assert_allclose(
        players @ baseline.ratings + context @ baseline.context,
        players @ shifted.ratings + context @ shifted.context,
        atol=1e-8,
        rtol=0,
    )
    np.testing.assert_array_equal(shifted.positive_good[n:], -shifted.ratings[n:])


def test_team_reallocation_accepts_integer_exposure_counts() -> None:
    np.testing.assert_allclose(
        hold_team_totals(np.array([1.0, 2.0]), np.zeros(2), np.array([[2, 2]])),
        [-0.5, 0.5],
    )
