"""Frontier 2.0 v2 blend weights (#814)."""

from __future__ import annotations

import numpy as np
import pytest

pytest.importorskip("scipy")

from bil.evaluation import m12_frontier2 as f2


def _problem(truth: np.ndarray, n: int = 4000) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    rng = np.random.default_rng(0)
    x = rng.normal(size=(n, truth.size))
    y = x @ truth + 0.5 * rng.normal(size=n)
    base = np.full(truth.size, 1.0 / truth.size)
    information = x.T @ x / 0.25
    return information, x.T @ y / 0.25 - information @ base, base


def test_base_weights_sum_to_one_and_balance_groups() -> None:
    equal = f2.base_weights(f2.MEMBERS, "equal")
    balanced = dict(zip(f2.MEMBERS, f2.base_weights(f2.MEMBERS, "family_balanced"), strict=True))
    assert equal.sum() == pytest.approx(1.0)
    assert sum(balanced.values()) == pytest.approx(1.0)
    assert balanced["bpm"] == pytest.approx(1 / 3)
    assert balanced["epm"] == pytest.approx(1 / 24)
    # with one group present it is the equal blend
    assert f2.base_weights(f2.CORE6, "family_balanced") == pytest.approx(np.full(6, 1 / 6))


def test_posterior_recovers_weights_and_tight_prior_keeps_base() -> None:
    truth = np.array([0.9, 0.3, -0.2])
    information, gap, base = _problem(truth)
    assert f2.posterior_weights(information, gap, base, 1.0) == pytest.approx(truth, abs=0.03)
    assert f2.posterior_weights(information, gap, base, 1e-6) == pytest.approx(base, abs=1e-4)


def test_evidence_prefers_a_tight_prior_when_base_is_right() -> None:
    information, gap, _ = _problem(np.full(3, 1 / 3))
    assert f2.spread_by_evidence(information, gap) <= 0.03
    information, gap, _ = _problem(np.array([1.2, 0.0, -0.4]))
    assert f2.spread_by_evidence(information, gap) >= 0.3


def test_constrained_weights_are_the_best_point_on_the_simplex() -> None:
    information, gap, base = _problem(np.array([0.9, 0.3, -0.2]))
    w = f2.constrained_weights(information, gap, base, 1.0)
    assert w.min() >= 0 and w.sum() == pytest.approx(1.0)
    curve = information + np.eye(3)

    def loss(v: np.ndarray) -> float:
        d = v - base
        return float(0.5 * d @ curve @ d - gap @ d)

    draws = np.random.default_rng(1).dirichlet(np.ones(3), 5000)
    assert loss(w) <= min(loss(v) for v in draws) + 1e-6


def test_stacking_finds_the_sharper_member_and_prior_pulls_to_equal() -> None:
    rng = np.random.default_rng(2)
    y = rng.normal(size=2000)
    gaps = np.column_stack([y, y + 3.0])  # member 0 is right, member 1 is off by three
    density = np.exp(-0.5 * gaps**2)
    assert f2.stacking_weights(density, 10.0)[0] > 0.95
    assert f2.stacking_weights(density, 1e9) == pytest.approx([0.5, 0.5], abs=1e-3)


def test_stacking_reaches_the_optimum_for_nearly_identical_members() -> None:
    w = f2.stacking_weights(np.tile([1.002, 1.0], (5000, 1)), 10.0)
    assert w[0] == pytest.approx(0.706900, abs=1e-6)


def test_stacking_matches_the_slow_fixed_point() -> None:
    density = np.random.default_rng(3).gamma(2.0, 1.0, (800, 4))
    w = np.full(4, 0.25)
    for _ in range(20_000):
        part = density * w
        part /= part.sum(axis=1, keepdims=True)
        w = (part.sum(axis=0) + 100.0 / 4) / 900.0
    assert f2.stacking_weights(density, 100.0) == pytest.approx(w, abs=1e-8)
