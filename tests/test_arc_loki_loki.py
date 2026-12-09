"""Unit tests for M11c.4 LOKI covariant subskill projection & predictive EBV-RAPM (#366)."""

from __future__ import annotations

import numpy as np
import pytest

from bil.models.arc_loki.action_ev import ZONES, ActionPricing
from bil.models.arc_loki.loki import (
    N_SUBSKILLS,
    ledoit_wolf_covariance,
    project_subskills_to_ebv_leaves,
    shrink_subskills_mvn,
)


def _sample_pricing() -> ActionPricing:
    return ActionPricing(
        season=2022,
        n_possessions=1000,
        mu=1.12,
        mu_trans=1.30,
        delta_trans=0.18,
        v_oreb=1.11,
        p_ft=0.78,
        p_oreb_ft=0.13,
        v_miss_ft=0.1443,
        xpts_ft_trip={"1": 0.81, "2": 1.60, "3": 2.38},
        xpts_and1=0.81,
        ft_avg_k=1.80,
        ft_and1_share=0.20,
        ft_avg_xpts=1.43,
        p_make={z: (0.66 if z == "rim" else 0.37 if "3" in z else 0.44) for z in ZONES},
        p_oreb={z: 0.26 for z in ZONES},
        v_miss={z: 0.29 for z in ZONES},
        xpts={
            z: (
                0.66 * 2.0 + 0.34 * 0.29
                if z == "rim"
                else 0.37 * 3.0 + 0.63 * 0.29
                if "3" in z
                else 0.44 * 2.0 + 0.56 * 0.29
            )
            for z in ZONES
        },
        ast_share={z: 0.60 for z in ZONES},
        v_ast_sel=0.15,
        v_ast_conv=1.05,
        v_miss_avg=0.29,
        p_make_2pt_avg=0.55,
        ft_sel_avg=0.40,
        league_opp_efg=0.55,
    )


def test_covariant_mvn_borrows_strength_and_cold_start_is_finite() -> None:
    # Two strongly correlated subskills (0 and 1): player 0 has high obs on skill 0, zero sample on skill 1
    m = 4
    sigma_0 = np.array(
        [
            [1.0, 0.85, 0.0, 0.0],
            [0.85, 1.0, 0.0, 0.0],
            [0.0, 0.0, 1.0, 0.0],
            [0.0, 0.0, 0.0, 1.0],
        ],
        dtype=np.float64,
    )
    sigma_diag = np.diag(np.diag(sigma_0))
    within_var = np.ones(m, dtype=np.float64)
    prior_mean = np.zeros((2, m), dtype=np.float64)
    # Player 0: strong evidence on skill 0 (+2.0, n=20), zero evidence on skill 1
    # Player 1: complete rookie cold-start (all denoms == 0)
    z_obs = np.array([[2.0, 0.0, 0.0, 0.0], [999.0, -999.0, 0.0, 0.0]], dtype=np.float64)
    denoms = np.array([[20.0, 0.0, 5.0, 5.0], [0.0, 0.0, 0.0, 0.0]], dtype=np.float64)

    post_cov = shrink_subskills_mvn(z_obs, denoms, prior_mean, sigma_0, within_var)
    post_diag = shrink_subskills_mvn(z_obs, denoms, prior_mean, sigma_diag, within_var)

    # Covariant posterior borrows strength from skill 0 -> positive posterior on unobserved skill 1
    assert post_cov[0, 1] > 1.0
    # Diagonal posterior cannot borrow strength -> stays at prior mean 0.0
    assert post_diag[0, 1] == pytest.approx(0.0, abs=1e-12)
    # Cold-start rookie smoothly receives exact prior mean with finite outputs
    assert np.all(np.isfinite(post_cov[1]))
    np.testing.assert_allclose(post_cov[1], prior_mean[1], atol=1e-12)


def test_ledoit_wolf_spd_and_subskill_pricing_centering() -> None:
    rng = np.random.default_rng(7)
    x = rng.normal(0.0, 1.0, size=(200, N_SUBSKILLS))
    w = rng.uniform(1.0, 10.0, size=200)
    cov, alpha = ledoit_wolf_covariance(x, w)
    assert 0.05 <= alpha <= 0.95
    eigvals = np.linalg.eigvalsh(cov)
    assert np.all(eigvals > 0.0)

    pricing = _sample_pricing()
    theta = np.tile(
        np.array(
            [
                5.0,
                3.0,
                3.0,
                2.0,
                5.0,
                2.5,
                0.66,
                0.44,
                0.44,
                0.37,
                0.37,
                0.78,
                4.0,
                1.0,
                1.0,
                1.5,
                1.2,
                0.8,
                5.0,
                3.0,
                5.0,
                7.0,
                0.0,
                1.5,
            ],
            dtype=np.float64,
        ),
        (10, 1),
    )
    theta[:, 0] += rng.normal(0.0, 1.0, size=10)
    o_w = rng.uniform(100.0, 1000.0, size=10)
    d_w = rng.uniform(100.0, 1000.0, size=10)
    leaves = project_subskills_to_ebv_leaves(theta, pricing, o_w, d_w)
    assert leaves.shape == (10, 8)
    assert np.all(np.isfinite(leaves))
    # Possession-weighted centering holds for every leaf
    for c in range(4):
        assert float((o_w @ leaves[:, c]) / o_w.sum()) == pytest.approx(0.0, abs=1e-12)
    for c in range(4, 8):
        assert float((d_w @ leaves[:, c]) / d_w.sum()) == pytest.approx(0.0, abs=1e-12)
