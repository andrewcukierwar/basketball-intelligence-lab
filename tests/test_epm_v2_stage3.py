"""Stage-3 cold-replacement toggle: negative control, oracle and support fallback (#438)."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import numpy as np
import pytest
from test_epm_v2 import NEWCOMER, OPENING, _replay, _synthetic_outcomes, _universe  # noqa: F401

from bil.models.epm import v2_stage3
from bil.models.epm.v2_run import Arm, fit_origin
from bil.models.expected_impact import cold_prior, predict_informed
from bil.models.rapm.multiseason import build_matrix

ARM = Arm("raw", "W5-H365", 4000.0, 4000.0)


def _setup():
    late = OPENING + timedelta(days=6)
    universe = _universe(newcomer_from=late)
    rows = universe.rows
    for i in np.flatnonzero(rows.day == late.toordinal())[::2]:
        lineup = np.concatenate([rows.offense[i], rows.defense[i]])
        rows.offense[i, 0] = min(set(range(1, 13)) - set(lineup.tolist()))
    universe.design = build_matrix(rows.offense, rows.defense)
    _replay(universe, OPENING + timedelta(days=4))
    scored = universe.scored(late, late + timedelta(days=1))
    return universe, late, scored


def test_proxy_moves_only_treated_possessions_and_matches_a_reprepared_oracle(monkeypatch):
    monkeypatch.setattr(v2_stage3, "MIN_PEERS_PER_ROLE", 1)
    monkeypatch.setattr(v2_stage3, "PEER_EXPOSURE_LIMIT", 10**9)
    universe, late, scored = _setup()
    stage2 = fit_origin(universe, late, scored, [ARM])
    toggled = v2_stage3.proxy_origin(universe, late, scored, [ARM])
    slots = toggled.extra["treated_slots"]
    hit = slots.sum(axis=1) > 0
    assert hit.any() and (~hit).any()
    assert toggled.audit["cold_proxy"]["supported"]
    assert toggled.audit["cold_proxy"]["treated_players"] == 1
    np.testing.assert_array_equal(toggled.extra["stage2_prediction"], stage2.predictions[:, 0])
    assert toggled.predictions[~hit, 0].tobytes() == stage2.predictions[~hit, 0].tobytes()

    # Oracle: replace the newcomer's priors in the preparation and predict with the same fit.
    analysis, prep, fit = stage2.analysis, stage2.prepared["raw"], stage2.fits[ARM.name]
    size = analysis.design.size
    proxy = np.asarray(toggled.audit["cold_proxy"]["proxy"])
    column = analysis.design.player_ids.index(NEWCOMER)
    delta = np.zeros((size, 2))
    delta[column] = proxy - prep.priors[column]
    moved = replace(prep, offset=prep.offset + analysis.design.players @ delta.T.ravel())
    oracle = predict_informed(analysis, moved, fit, scored)["ei"]
    np.testing.assert_allclose(toggled.predictions[:, 0], oracle, atol=1e-9, rtol=0)
    np.testing.assert_array_equal(toggled.ratings[ARM.name].cold, proxy)


def test_without_peer_support_the_arm_keeps_its_cold_pair(monkeypatch):
    monkeypatch.setattr(v2_stage3, "MIN_PEERS_PER_ROLE", 10**6)
    universe, late, scored = _setup()
    stage2 = fit_origin(universe, late, scored, [ARM])
    toggled = v2_stage3.proxy_origin(universe, late, scored, [ARM])
    assert not toggled.audit["cold_proxy"]["supported"]
    assert toggled.extra["treated_slots"].sum() == 0
    assert toggled.predictions.tobytes() == stage2.predictions.tobytes()
    np.testing.assert_array_equal(
        toggled.ratings[ARM.name].cold, cold_prior(stage2.prepared["raw"].spm)
    )


def test_stage3_runs_exactly_one_configuration():
    universe, late, scored = _setup()
    with pytest.raises(ValueError, match="exactly one"):
        v2_stage3.proxy_origin(universe, late, scored, [ARM, Arm("raw", "W2", 8000.0, 8000.0)])
