"""The replica's game layer on made-up seasons (#1047)."""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("lightgbm")
pytest.importorskip("scipy")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import m15_game_layer as gl

from bil.models import skills_1047 as sc
from bil.models import spm_1038 as sp

TRUE = np.array([0.9, 0.8, 0.5, 0.2, 0.7, 0.0])


def stored(folder: Path, spoil: int | None = None) -> None:
    rng = np.random.default_rng(0)
    parts = []
    for season in range(2011, 2016):
        x = rng.normal(size=(40_000, len(TRUE)))
        x[:, 2] += 0.6 * x[:, 1]  # an opponent moves skills and defends well at once
        design = np.column_stack([np.ones(len(x)), rng.normal(size=(len(x), sp.CONTEXT - 1)), x])
        y = 110 + season / 1000 + x @ TRUE + rng.normal(size=len(x)) * 3
        if season == spoil:
            y = -y
        parts.append((season, design.T @ design, design.T @ y, y @ y))
    np.savez(folder / "sums.npz", seasons=np.array([p[0] for p in parts]), gram=np.stack([p[1] for p in parts]),
             right=np.stack([p[2] for p in parts]), square=np.array([p[3] for p in parts]))  # fmt: skip


def test_weights_tell_a_shift_from_the_defense_that_causes_it(tmp_path: Path) -> None:
    stored(tmp_path)
    np.testing.assert_allclose(gl.weights(tmp_path, 2016, True), TRUE, atol=0.03)
    off = gl.weights(tmp_path, 2016, False)
    assert not off[2:].any()
    # Switched off, the defense also carries the shift that goes with it
    assert off[1] > TRUE[1] + 0.1


def test_a_season_and_later_ones_are_not_used(tmp_path: Path) -> None:
    clean, spoilt = tmp_path / "a", tmp_path / "b"
    clean.mkdir()
    spoilt.mkdir()
    stored(clean)
    stored(spoilt, spoil=2014)
    np.testing.assert_array_equal(gl.weights(clean, 2014, True), gl.weights(spoilt, 2014, True))
    assert not np.allclose(gl.weights(clean, 2015, True), gl.weights(spoilt, 2015, True))


def test_opponent_and_surroundings_add_up_to_tonight() -> None:
    rng = np.random.default_rng(1)
    names = (*gl.first.ALL, "rim_rate", "rim_pct")
    league = {k: np.full(50, 0.4) for k in names}
    plain = {k: rng.uniform(0.02, 0.97, 50) for k in names}
    facing, known = {}, {}
    for k in names:
        share = k in gl.SHARE
        opponent = rng.normal(size=50) * 0.1 + (0 if share else 1)
        facing[k] = sc.faced(plain[k], opponent, share)
        # Some percentages end at their limit
        known[k] = sc.faced(plain[k], sc.joined(opponent, rng.normal(size=50) * 0.2, share), share)
    assert any((known[k] == 0.99).any() for k in gl.SHARE)
    time = np.full(50, 20.0)
    a, b = gl.tonight(plain, facing, known, league, time)
    whole = gl.features(known, league, time) - gl.features(plain, league, time)
    np.testing.assert_allclose(a + b, whole, atol=1e-10)
    assert a.any() and b.any()
