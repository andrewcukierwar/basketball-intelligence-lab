from dataclasses import replace
from datetime import date, timedelta

import numpy as np
import pytest

from bil.features.box import Appearance
from bil.models.expected_impact import (
    SpmFit,
    as_of_ratings,
    fit_informed,
    predict_informed,
    prepare,
    write_ratings,
)
from bil.models.impact_shrinkage import shrinkage_arms
from bil.models.rapm.multiseason import Analysis, Rows, Scenario, build_matrix
from bil.models.spm import CODES, LinearPrior
from bil.models.team_outcomes import load_ratings, team_net

CUTOFF = date(2021, 10, 1)


def _origin(*, missing_defense_peer: bool = False):
    sizes = [1000, 999, 250, 249, *([1] * 19)]
    off_special = np.repeat([5, 6, 7, 8, *range(10, 29)], sizes)
    def_special = np.repeat([105, 106, 107, 108, *range(110, 129)], sizes)
    def_special[-1] = 5  # 1,000 offensive possessions but one defensive possession.
    n = off_special.size
    offense = np.column_stack((np.tile([1, 2, 3, 4], (n + 4, 1)), [*off_special, 5, 999, 999, 700]))
    defense = np.column_stack(
        (np.tile([101, 102, 103, 104], (n + 4, 1)), [*def_special, 105, 105, 998, 105])
    )
    days = np.full(n + 4, CUTOFF.toordinal(), dtype=np.int64)
    days[:n] -= 1
    games = np.where(days < CUTOFF.toordinal(), 0, 1)
    rows = Rows(
        season=np.full(n + 4, 2021),
        playoff=np.zeros(n + 4, dtype=np.bool_),
        day=days,
        game=games,
        game_ids=("before", "at_cutoff"),
        team_game=games.copy(),
        possession_seq=np.arange(n + 4),
        period=np.ones(n + 4, dtype=np.int64),
        y=50.0 * (offense[:, 4] % 5 + defense[:, 4] % 3),
        offense=offense,
        defense=defense,
        context=(np.arange(n + 4, dtype=np.float64) % 4)[:, None],
        no_livedata=np.zeros(n + 4, dtype=np.bool_),
    )
    design = build_matrix(offense, defense)
    analysis = Analysis(rows, design, Scenario("primary", np.ones(n + 4, dtype=bool)), [], [])
    missing = {1, 101}
    if missing_defense_peer:
        missing.add(110)
    appearances = [
        Appearance.from_record(
            {
                "game_id": "0022100001" if p != 999 else "0022100002",
                "game_date": CUTOFF - timedelta(days=p != 999),
                "player_id": p,
                "team_id": 100,
                "opp_team_id": 200,
                "min": 36,
                "fga": 10 + p % 7,
                "stl": 2 + p % 5,
            }
        )
        for p in design.player_ids
        if p not in missing | {998}
    ]
    prior = SpmFit(
        (
            LinearPrior(
                (CODES.index("fga_per_36"),),
                np.array([10.0]),
                np.array([2.0]),
                np.array([1.5]),
                -0.5,
            ),
            LinearPrior(
                (CODES.index("stl_per_36"),),
                np.array([2.0]),
                np.array([1.0]),
                np.array([0.8]),
                0.2,
            ),
        ),
        "fixture",
        "prior@2021-07-21",
    )
    prepared = prepare(analysis, CUTOFF, prior, [], appearances)
    incumbent = fit_informed(analysis, prepared, 8000.0, 8000.0, "incumbent")
    return analysis, prepared, incumbent, np.arange(n, n + 4)


def test_low_exposure_shrinkage_uses_each_role_and_refits_the_intercept():
    analysis, prepared, incumbent, _ = _origin()
    arms = shrinkage_arms(analysis, prepared, incumbent)
    fit = arms.low_exposure
    ids = analysis.design.player_ids
    assert arms.role_exposure[ids.index(5)].tolist() == [1000, 1]
    assert arms.role_exposure[ids.index(6)].tolist() == [999, 0]
    assert arms.role_exposure[ids.index(998)].tolist() == [0, 0]
    assert arms.role_exposure[ids.index(1)].tolist() == [len(prepared.index), 0]

    eligible = (arms.role_exposure.T.ravel() > 0) & (arms.role_exposure.T.ravel() < 1000)
    assert np.any(incumbent.effects[eligible] != 0)
    np.testing.assert_array_equal(fit.effects[eligible], 0.5 * incumbent.effects[eligible])
    np.testing.assert_array_equal(fit.effects[~eligible], incumbent.effects[~eligible])
    np.testing.assert_array_equal(fit.exposure, incumbent.exposure)

    train = prepared.index
    forecast = predict_informed(analysis, prepared, fit, train)["ei"]
    residual = analysis.rows.y[train] - forecast
    assert np.average(residual, weights=prepared.weights) == pytest.approx(0.0, abs=1e-12)
    assert abs(fit.intercept - incumbent.intercept) > 1e-9
    base = as_of_ratings(prepared, incumbent, analysis.design, {})
    shrunk = as_of_ratings(prepared, fit, analysis.design, {})
    np.testing.assert_array_equal(shrunk.prior, base.prior)
    np.testing.assert_array_equal(shrunk.cold, base.cold)


def test_supported_cold_proxy_uses_the_same_role_values_in_both_forecast_paths(tmp_path):
    analysis, prepared, incumbent, scored = _origin()
    candidate = shrinkage_arms(analysis, prepared, incumbent).cold
    ids = analysis.design.player_ids
    assert candidate.supported and candidate.peer_counts == (20, 20)
    offense_peers = [8, *range(10, 29)]
    defense_peers = [5, 108, *range(110, 128)]
    expected = [
        prepared.priors[[ids.index(p) for p in peers], role].mean()
        for role, peers in enumerate((offense_peers, defense_peers))
    ]
    np.testing.assert_array_equal(candidate.prior, expected)
    assert {p for p, treated in zip(ids, candidate.treated_players, strict=True) if treated} == {
        998,
        999,
    }

    slots = candidate.treated_slots(analysis, scored)
    assert slots.tolist() == [[0, 0], [1, 0], [1, 1], [0, 0]]
    original_forecast = predict_informed(analysis, prepared, incumbent, scored)["ei"]
    cold_forecast = predict_informed(analysis, candidate.prepared, incumbent, scored)["ei"]
    np.testing.assert_array_equal(cold_forecast[[0, 3]], original_forecast[[0, 3]])
    np.testing.assert_array_equal(
        candidate.prepared.offset[prepared.index], prepared.offset[prepared.index]
    )

    baseline = as_of_ratings(prepared, incumbent, analysis.design, {})
    override = candidate.prior.copy()
    fitted = as_of_ratings(candidate.prepared, incumbent, analysis.design, {}, cold=override)
    override[:] = np.nan
    np.testing.assert_array_equal(fitted.cold, candidate.prior)
    change = candidate.prior - baseline.cold
    np.testing.assert_allclose(
        cold_forecast - original_forecast, slots[:, 0] * change[0] - slots[:, 1] * change[1]
    )
    assert fitted.snapshot_id != baseline.snapshot_id
    np.testing.assert_array_equal(fitted.player_ids, baseline.player_ids)
    np.testing.assert_array_equal(fitted.rating, baseline.rating)

    path = tmp_path / "ratings.csv"
    write_ratings(path, [fitted])
    (team,) = load_ratings(path)
    assert team_net({998: 48.0}, team) == pytest.approx((sum(expected), 0.2), abs=1e-6)
    assert team_net({700: 48.0, 998: 0.0}, team) == pytest.approx((team.total[700], 0.0))


def test_one_unsupported_role_keeps_both_incumbent_values_without_treated_slots():
    analysis, prepared, incumbent, scored = _origin(missing_defense_peer=True)
    cold = shrinkage_arms(analysis, prepared, incumbent).cold
    assert cold.peer_counts == (20, 19)
    assert not cold.supported
    assert cold.prepared is prepared
    assert not cold.treated_slots(analysis, scored).any()
    np.testing.assert_array_equal(
        cold.prior, as_of_ratings(prepared, incumbent, analysis.design, {}).cold
    )


def test_no_deviation_change_retains_the_exact_incumbent():
    analysis, prepared, incumbent, _ = _origin()
    zero = replace(incumbent, effects=np.zeros_like(incumbent.effects))
    assert shrinkage_arms(analysis, prepared, zero).low_exposure is zero


def test_validation_refuses_mismatched_window_inputs_and_invalid_cold_values():
    analysis, prepared, incumbent, scored = _origin()
    tampered = replace(
        prepared,
        index=np.append(prepared.index, scored[0]),
        weights=np.append(prepared.weights, 1.0),
    )
    with pytest.raises(ValueError, match="same W2 cutoff and design"):
        shrinkage_arms(analysis, tampered, incumbent)
    mismatched_fit = replace(incumbent, exposure=np.zeros_like(incumbent.exposure))
    with pytest.raises(ValueError, match="does not match the prepared W2 window"):
        shrinkage_arms(analysis, prepared, mismatched_fit)
    with pytest.raises(ValueError, match="two finite role values"):
        as_of_ratings(prepared, incumbent, analysis.design, {}, cold=np.array([np.nan, 0.0]))
