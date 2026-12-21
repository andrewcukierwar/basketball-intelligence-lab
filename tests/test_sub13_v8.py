"""Unit tests for #752 v3-xRAPM-v8 hierarchical RAPM, schedule physics, HetPlatt3 & dev gates."""

from __future__ import annotations

from datetime import date, timedelta
from types import SimpleNamespace
from typing import Any, cast

import numpy as np
import pytest

from bil.evaluation.m12_panels import paired_bootstrap
from bil.evaluation.sub13_v8_eval import select_v8_dev_candidate
from bil.models.sub13_v4 import _cho_solve_691
from bil.models.sub13_v8 import (
    V8_ALL10_ARMS,
    V8_FAMBAL_WEIGHTS,
    apply_het_platt_multi,
    compute_season_schedule_features,
    fit_het_platt_multi,
)


def _mock_game(gid: int, season: int, day: date, home: str, away: str) -> Any:
    return SimpleNamespace(game_id=gid, season=season, day=day, home_team=home, away_team=away)


def test_season_schedule_features_day_causality_and_3in4() -> None:
    """Verify day-by-day causality, 3-in-4 detection across [d-3, d-1], and season reset."""
    d0 = date(2021, 10, 20)
    games = [
        _mock_game(1, 2021, d0, "A", "B"),
        _mock_game(2, 2021, d0 + timedelta(days=1), "A", "C"),  # A has 1 prior game (d0)
        _mock_game(
            3, 2021, d0 + timedelta(days=3), "D", "A"
        ),  # A has 2 games in [d0, d0+2] -> 3in4!
        _mock_game(
            4, 2021, d0 + timedelta(days=3), "B", "C"
        ),  # same day as game 3; B & C have 1 prior game
        _mock_game(5, 2022, date(2022, 10, 20), "A", "B"),  # new season resets counts to 1.0 & 0.0
    ]
    gnum, d34 = compute_season_schedule_features(cast(Any, games))
    assert gnum[1] == 1.0
    assert d34[1] == 0.0
    assert gnum[2] == 1.5  # A had 1, C had 0 -> 0.5*(1+0)+1 = 1.5
    assert d34[2] == 0.0
    assert gnum[3] == 2.0  # D had 0, A had 2 -> 0.5*(0+2)+1 = 2.0
    assert d34[3] == 1.0  # away A is on 3-in-4, home D is not -> +1.0
    assert gnum[4] == 2.0  # B had 1, C had 1 -> 0.5*(1+1)+1 = 2.0
    assert d34[4] == 0.0
    assert gnum[5] == 1.0  # season reset
    assert d34[5] == 0.0


def test_het_platt_multi_convergence_and_variance_direction() -> None:
    """Verify hardened HetPlatt3 recovers variance scaling and stays stable across large samples."""
    rng = np.random.default_rng(752)
    n = 8000
    pred = rng.normal(0.0, 6.0, size=n)
    z_inj = rng.uniform(0.0, 1.5, size=n)
    z_late = rng.uniform(0.0, 1.0, size=n)
    z_pace = rng.normal(0.0, 1.0, size=n)
    z_mat = np.column_stack([z_inj, z_late, z_pace])
    true_c = np.array([0.25, 0.20, 0.10], dtype=np.float64)
    true_p = apply_het_platt_multi(pred, z_mat, (0.02, 0.145, true_c))
    wins = (rng.uniform(0.0, 1.0, size=n) < true_p).astype(np.float64)

    a, b, c_hat = fit_het_platt_multi(pred, wins, z_mat)
    assert 0.10 < b < 0.20
    assert c_hat[0] > 0.05
    assert c_hat[1] > 0.05
    probs = apply_het_platt_multi(pred, z_mat, (a, b, c_hat))
    assert np.all((probs >= 1e-6) & (probs <= 1.0 - 1e-6))
    assert np.isfinite(probs).all()


def test_hierarchical_team_effect_absorbs_team_residual_and_limits_to_player_only() -> None:
    """At huge team_lam, hierarchical solve matches player-only; at finite team_lam, captures team shift."""
    rng = np.random.default_rng(42)
    n_tm, n_p = 4, 8
    n_obs = 400
    x_tm = np.zeros((n_obs, 2 * n_tm), dtype=np.float64)
    x_pl = np.zeros((n_obs, 2 * n_p), dtype=np.float64)
    y = np.zeros(n_obs, dtype=np.float64)
    true_tm_o = np.array([3.0, -3.0, 0.0, 0.0])
    for i in range(n_obs):
        ot = int(rng.integers(0, n_tm))
        dt = int((ot + 1 + rng.integers(0, n_tm - 1)) % n_tm)
        x_tm[i, ot] = 1.0
        x_tm[i, n_tm + dt] = -1.0
        x_pl[i, 2 * ot] = 1.0
        x_pl[i, 2 * ot + 1] = 1.0
        x_pl[i, n_p + 2 * dt] = -1.0
        x_pl[i, n_p + 2 * dt + 1] = -1.0
        y[i] = true_tm_o[ot] + rng.normal(0.0, 5.0)

    x_h = np.hstack([x_tm, x_pl])
    g_h = x_h.T @ x_h
    rhs_h = x_h.T @ y

    # 1. Limit team_lam -> 1e12 matches player-only solve
    pen_inf = np.concatenate([np.full(2 * n_tm, 1e12), np.full(2 * n_p, 50.0)])
    sol_inf = _cho_solve_691(g_h + np.diag(pen_inf), rhs_h)
    sol_pl = _cho_solve_691(x_pl.T @ x_pl + np.diag(np.full(2 * n_p, 50.0)), x_pl.T @ y)
    assert np.max(np.abs(sol_inf[2 * n_tm :] - sol_pl)) < 1e-6

    # 2. Finite team_lam cleanly recovers team 0 > team 1 offensive residual
    pen_fin = np.concatenate([np.full(2 * n_tm, 20.0), np.full(2 * n_p, 50.0)])
    sol_fin = _cho_solve_691(g_h + np.diag(pen_fin), rhs_h)
    assert sol_fin[0] > sol_fin[1] + 1.0


def test_v8_fambal_weights_and_dev_selection_with_real_bootstrap() -> None:
    """Verify V8_FAMBAL_WEIGHTS sum to 1.0 and select_v8_dev_candidate uses real paired_bootstrap."""
    assert set(V8_FAMBAL_WEIGHTS.keys()) == set(V8_ALL10_ARMS)
    assert abs(sum(V8_FAMBAL_WEIGHTS.values()) - 1.0) < 1e-12

    rng = np.random.default_rng(535)
    n = 600
    weeks = np.repeat(np.arange(1, 31, dtype=np.int64), n // 30)
    y = rng.normal(0.0, 13.0, size=n)
    noise = rng.normal(0.0, 11.0, size=n)
    p_rot = y * 0.25 + noise * 1.15
    p_740 = y * 0.30 + noise * 1.05
    p_750 = y * 0.33 + noise * 1.00
    p_nop = y * 0.38 + noise * 0.90
    p_po = y * 0.40 + noise * 0.88

    def _sc(r21: float, r22: float, rp: float, ll: float) -> dict[str, dict[str, float]]:
        return {
            "2021": {"margin_rmse": r21},
            "2022": {"margin_rmse": r22},
            "pooled": {
                "margin_rmse": rp,
                "win_log_loss": ll,
                "bias_pred_minus_actual": 0.15,
                "win_bias": -0.004,
            },
        }

    m_data = {
        "rotation": _sc(13.77, 12.56, 13.18, 0.620),
        "v3_740": _sc(13.67, 12.48, 13.08, 0.615),
        "v3_742": _sc(13.64, 12.47, 13.06, 0.614),
        "v4_744": _sc(13.55, 12.49, 13.03, 0.612),
        "v6_748": _sc(13.51, 12.49, 13.01, 0.611),
        "v7_750": _sc(13.49, 12.49, 13.00, 0.610),
        "v8_hier_nop": _sc(13.485, 12.467, 12.986, 0.6097),
        "v8_hier_po": _sc(13.483, 12.468, 12.985, 0.6097),
    }
    scores = {p: {m: d[p] for m, d in m_data.items()} for p in ("2021", "2022", "pooled")}
    contrasts = {
        "pooled": {
            "v8_hier_nop_minus_rotation": paired_bootstrap(
                y, p_nop, p_rot, weeks, draws=500, seed=535
            ),
            "v8_hier_nop_minus_v3_740": paired_bootstrap(
                y, p_nop, p_740, weeks, draws=500, seed=535
            ),
            "v8_hier_po_minus_rotation": paired_bootstrap(
                y, p_po, p_rot, weeks, draws=500, seed=535
            ),
            "v8_hier_po_minus_v3_740": paired_bootstrap(y, p_po, p_740, weeks, draws=500, seed=535),
            "v8_hier_po_minus_v7_750": paired_bootstrap(y, p_po, p_750, weeks, draws=500, seed=535),
        }
    }
    winner, checks = select_v8_dev_candidate(scores, contrasts)
    assert winner == "v8_hier_po"
    assert checks["v8_hier_po"]["passed"] is True
    assert checks["v8_hier_nop"]["passed"] is True

    # Fail-closed when single-season drift vs #750 exceeds 0.025
    scores["2021"]["v8_hier_po"]["margin_rmse"] = 13.520
    winner2, checks2 = select_v8_dev_candidate(scores, contrasts)
    assert checks2["v8_hier_po"]["within_2021_drift_vs_750"] is False
    assert checks2["v8_hier_po"]["passed"] is False
    assert winner2 == "v8_hier_nop"

    # Fail-closed on missing ci95
    bad_contrasts = {
        "pooled": {**contrasts["pooled"], "v8_hier_nop_minus_rotation": {"delta_rmse": -0.1}}
    }
    with pytest.raises(ValueError, match="missing pooled ci95"):
        select_v8_dev_candidate(scores, bad_contrasts)
