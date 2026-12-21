"""Season PULSE (#359): solvers, REML, cross-fitting, parents and outputs on synthetic data."""

from __future__ import annotations

from pathlib import Path

import duckdb
import numpy as np
import pytest

from bil.models.pulse import prior as pr
from bil.models.pulse import ridge as rg
from bil.models.pulse import season as ss


def _lineups(rng: np.random.Generator, players: int, rows: int) -> tuple[np.ndarray, np.ndarray]:
    ids = np.arange(1, players + 1)
    off = np.empty((rows, 5), dtype=np.int64)
    de = np.empty((rows, 5), dtype=np.int64)
    for r in range(rows):
        pick = rng.choice(ids, 10, replace=False)
        off[r], de[r] = pick[:5], pick[5:]
    return off, de


def _dense(off: np.ndarray, de: np.ndarray, ids: np.ndarray) -> np.ndarray:
    z = rg.lineup_matrix(off, de, ids).toarray()
    return np.asarray(z)


def test_lineup_matrix_signs_and_layout() -> None:
    off = np.array([[1, 2, 3, 4, 5]])
    de = np.array([[6, 7, 8, 9, 10]])
    z = _dense(off, de, np.arange(1, 11))
    assert z.shape == (1, 20)
    assert np.all(z[0, :5] == 1) and np.all(z[0, 15:] == -1) and z.sum() == 0


def test_solve_matches_direct_prior_informed_ridge() -> None:
    rng = np.random.default_rng(1)
    off, de = _lineups(rng, 30, 400)
    ids = np.arange(1, 31)
    fixed = np.column_stack([rng.choice([-1.0, 1.0], 400), np.ones(400)])
    y = rng.normal(100, 10, 400)
    w = rng.uniform(0.5, 2.0, 400)
    prior = rng.normal(0, 2, 60)
    g = rg.gram(off, de, fixed, y, w, ids)
    sol = rg.solve(g, 50.0, 80.0, prior, np.array([5.0, 0.0]))
    z = _dense(off, de, ids)
    x = np.column_stack([fixed, z])
    pen = np.diag(np.r_[5.0, 0.0, np.full(30, 50.0), np.full(30, 80.0)])
    target = np.r_[0.0, 0.0, prior]
    a = x.T @ (x * w[:, None]) + pen
    b = x.T @ (w * y) + pen @ target
    beta = np.linalg.solve(a, b)
    np.testing.assert_allclose(sol.fixed, beta[:2], atol=1e-8)
    np.testing.assert_allclose(np.r_[sol.offense, sol.defense], beta[2:], atol=1e-8)


def test_add_grams_shares_home_and_keeps_intercepts() -> None:
    rng = np.random.default_rng(2)
    grams = []
    for _ in range(2):
        off, de = _lineups(rng, 20, 200)
        fixed = np.column_stack([rng.choice([-1.0, 1.0], 200), np.ones(200)])
        grams.append(rg.gram(off, de, fixed, rng.normal(size=200), np.ones(200), np.arange(1, 21)))
    total = rg.add_grams([(1.0, grams[0]), (0.5, grams[1])], np.arange(1, 21), shared=1)
    assert total.ff.shape == (3, 3)  # one home column plus two season intercepts
    assert total.ff[1, 2] == 0.0
    np.testing.assert_allclose(total.zz, grams[0].zz + 0.5 * grams[1].zz)


def test_reml_recovers_variance_ratio() -> None:
    rng = np.random.default_rng(3)
    players, rows = 60, 20_000
    off, de = _lineups(rng, players, rows)
    ids = np.arange(1, players + 1)
    tau_o, tau_d, sigma = 2.0, 1.0, 12.0
    u = np.r_[rng.normal(0, tau_o, players), rng.normal(0, tau_d, players)]
    z = rg.lineup_matrix(off, de, ids)
    y = 100.0 + z @ u + rng.normal(0, sigma, rows)
    fixed = np.column_stack([np.zeros(rows), np.ones(rows)])
    fixed[:, 0] = rng.choice([-1.0, 1.0], rows)
    g = rg.gram(off, de, fixed, y, np.ones(rows), ids)
    fit = rg.reml([g], [np.zeros(2 * players)], (100.0, 100.0))
    assert fit.converged
    # true lambdas are 144/4 = 36 and 144/1 = 144; REML with 60 players is noisy
    assert 36 / 3 < fit.lam_o < 36 * 3
    assert 144 / 3 < fit.lam_d < 144 * 3


def test_player_groups_are_stable_and_balanced() -> None:
    groups = [pr.player_group(p) for p in range(1, 5001)]
    assert pr.player_group(201939) == pr.player_group(201939)
    counts = np.bincount(groups, minlength=5)
    assert counts.min() > 900


def test_cross_fit_never_rates_a_player_with_his_own_rows() -> None:
    rng = np.random.default_rng(4)
    n = 400
    players = np.arange(1000, 1000 + n)
    x = rng.normal(size=(n, 50))
    # A target a tree could memorize: each player's own target is far from the rest.
    target = np.column_stack([rng.normal(size=n) * 10, rng.normal(size=n)])
    tr = pr.Training(x, players, np.full(n, 2010), np.ones(n), target)
    models = pr.fit_parent(tr, which=("ridge",))
    comps = pr.predict_components(models, x, players)
    groups = np.array([pr.player_group(int(p)) for p in players])
    for f in range(pr.FOLDS):
        rows = groups == f
        own = models.folds["o"][f]["ridge"].predict(x[rows])
        np.testing.assert_allclose(comps["o"]["ridge"][rows], own)
    # The no-cross-fit model trained on everything fits the training targets better.
    err_cf = np.mean((comps["o"]["ridge"] - target[:, 0]) ** 2)
    err_nocf = np.mean((comps["o"]["nocf_ridge"] - target[:, 0]) ** 2)
    assert err_nocf < err_cf


@pytest.mark.parametrize("model", ["ridge", "lgbm", "xgb", "cat"])
def test_fold_models_never_see_their_own_group(model: str) -> None:
    if model != "ridge":
        pytest.importorskip({"lgbm": "lightgbm", "xgb": "xgboost", "cat": "catboost"}[model])
    rng = np.random.default_rng(7)
    n = 200
    # Ridge slices ZONE_SLICE (14:19); GBDTs only need enough columns to fit quickly across 24 fits.
    cols = 20 if model == "ridge" else 4
    players = np.arange(5000, 5000 + n)
    x = rng.normal(size=(n, cols))
    target = np.column_stack([x[:, 0] + rng.normal(size=n), rng.normal(size=n)])
    groups = np.array([pr.player_group(int(p)) for p in players])
    base = pr.fit_parent(pr.Training(x, players, np.full(n, 2010), np.ones(n), target), (model,))
    for f in (0,):  # one held-out group keeps the GBDT cases fast
        moved = target.copy()
        moved[groups == f] += rng.normal(0, 50, size=(int((groups == f).sum()), 2))
        other = pr.fit_parent(
            pr.Training(x, players, np.full(n, 2010), np.ones(n), moved), (model,)
        )
        rows = groups == f
        a = base.folds["o"][f][model].predict(x[rows])
        b = other.folds["o"][f][model].predict(x[rows])
        np.testing.assert_array_equal(a, b)  # fold f never trained on group f's targets
        assert not np.array_equal(
            base.folds["o"][(f + 1) % pr.FOLDS][model].predict(x),
            other.folds["o"][(f + 1) % pr.FOLDS][model].predict(x),
        )


def test_reml_uses_row_count_with_weights() -> None:
    rng = np.random.default_rng(8)
    players, rows = 12, 300
    off, de = _lineups(rng, players, rows)
    ids = np.arange(1, players + 1)
    fixed = np.column_stack([rng.choice([-1.0, 1.0], rows), np.ones(rows)])
    y = rng.normal(0, 3, rows)
    w = rng.uniform(0.5, 2.0, rows)
    g = rg.gram(off, de, fixed, y, w, ids)
    assert g.rows == rows
    z = rg.lineup_matrix(off, de, ids).toarray()

    def direct(lo: float, ld: float) -> float:
        h = np.diag(1.0 / w) + z[:, :players] @ z[:, :players].T / lo
        h += z[:, players:] @ z[:, players:].T / ld
        hi = np.linalg.inv(h)
        a = fixed.T @ hi @ fixed
        beta = np.linalg.solve(a, fixed.T @ hi @ y)
        r = y - fixed @ beta
        dof = rows - 2
        logdet = 2.0 * np.sum(np.log(np.diag(np.linalg.cholesky(h))))
        logdet += 2.0 * np.sum(np.log(np.diag(np.linalg.cholesky(a))))
        return float(dof * np.log(r @ hi @ r / dof) + logdet)

    prior = np.zeros(2 * players)
    for lo, ld in ((5.0, 20.0), (50.0, 8.0)):
        ours = rg.reml_objective([g], [prior], np.log([lo, ld]))
        ref = rg.reml_objective([g], [prior], np.log([10.0, 10.0]))
        assert ours - ref == pytest.approx(direct(lo, ld) - direct(10.0, 10.0), rel=1e-8)


def test_gbdt_components_fit_and_are_deterministic() -> None:
    pytest.importorskip("lightgbm")
    pytest.importorskip("xgboost")
    pytest.importorskip("catboost")
    rng = np.random.default_rng(5)
    x = rng.normal(size=(200, 20))
    y = x[:, 0] * 2 + rng.normal(size=200)
    w = rng.uniform(1, 5, 200)
    players = np.arange(200)
    a = pr.fit_models(x, y, w, players)
    b = pr.fit_models(x, y, w, players)
    for name in pr.MODELS:
        np.testing.assert_array_equal(a[name].predict(x), b[name].predict(x))
        assert np.corrcoef(a[name].predict(x), y)[0, 1] > 0.6


def test_ridge_handles_missing_zones() -> None:
    rng = np.random.default_rng(6)
    x = rng.normal(size=(200, 50))
    x[:40, pr.ZONE_SLICE] = np.nan
    y = rng.normal(size=200)
    model = pr.fit_ridge(x, y, np.ones(200), np.arange(200))
    assert np.all(np.isfinite(model.predict(x)))


def test_parents_are_walk_forward_except_the_early_seasons() -> None:
    canonical = [2004, 2005, 2006, 2007, 2008, 2009, 2010, 2012, 2022]
    box = list(range(2003, 2026))
    assert [k for k, _ in ss.target_parts(2010, canonical)] == [2004, 2005, 2006, 2007, 2008, 2009]
    assert max(ss.training_seasons(2010, box)) == 2009
    weights = dict(ss.target_parts(2010, canonical))
    assert weights[2009] == 1.0 and weights[2007] == pytest.approx(0.5)
    early = [k for k, _ in ss.target_parts(2005, canonical)]
    assert 2005 not in early and max(early) == 2022
    assert (
        2005 not in ss.training_seasons(2005, box) and max(ss.training_seasons(2005, box)) == 2022
    )
    assert ss.parent_of(2024) == 2023 and ss.parent_of(2019) == 2019
    assert max(ss.training_seasons(ss.parent_of(2025), box)) == 2022


def test_reml_windows() -> None:
    canonical = [2004, 2005, 2006, 2007, 2008, 2009, 2010, 2012, 2014, 2020, 2021, 2022, 2023]
    assert ss.reml_window(2005, canonical) == (2004, 2005, 2006)
    assert ss.reml_window(2007, canonical) == (2004, 2005, 2006)  # in-sample-parent priors
    assert ss.reml_window(2012, canonical) == (2008, 2009, 2010)
    assert ss.reml_window(2024, canonical) == (2020, 2021, 2022)
    assert ss.reml_window(2023, canonical) == (2020, 2021, 2022)


def test_low_exposure_shrink_is_continuous() -> None:
    minutes = np.array([0.0, 125.0, 249.999, 250.0, 2000.0])
    out = ss.shrink(np.full(5, 4.0), minutes, -2.0)
    np.testing.assert_allclose(out[[0, 1, 3, 4]], [-2.0, 1.0, 4.0, 4.0])
    assert abs(out[2] - 4.0) < 1e-3


def test_write_daily_carries_previous_season_every_day(tmp_path: Path) -> None:
    ids = np.array([10, 20])
    ratings = {2021: (ids, np.array([1.0, -1.0]), np.array([0.5, 0.0]))}
    cal = {2021: (738000, 738100), 2022: (738400, 738402)}
    path = tmp_path / "x.parquet"
    rows = ss.write_daily(path, "season_pulse_ahead", "abc", ratings, cal)
    assert rows == 6
    got = (
        duckdb.connect()
        .execute(f"SELECT season, as_of_date, fit_through, player_id, total_impact FROM '{path}'")
        .fetchall()
    )
    assert {r[0] for r in got} == {2022}
    assert got[0][2] < got[0][1]
    assert sorted({r[4] for r in got}) == [-1.0, 1.5]


# --- Season PULSE v2 fixes (#476, spec amended at #475) ---------------------------------------


def test_target_decay_counts_canonical_seasons() -> None:
    canonical = [2004, 2005, 2006, 2007, 2008, 2009, 2010, 2012]
    w = dict(ss.target_parts(2014, canonical))
    # 2012 is the latest canonical season before 2014: weight 1; 2010 one rank back: 0.5 ** 0.5.
    assert w[2012] == 1.0
    assert w[2010] == pytest.approx(0.5**0.5)
    assert w[2009] == pytest.approx(0.5)
    calendar = sum(0.5 ** ((2013 - k) / 2) for k in canonical)
    assert sum(w.values()) > calendar  # missing seasons no longer remove weight


def test_training_weights_are_one_budget_per_player() -> None:
    from bil.models.pulse import features as feat

    def sf(season: int, players: list[int], minutes: float) -> feat.SeasonFeatures:
        n = len(players)
        return feat.SeasonFeatures(season, np.array(players), np.full(n, minutes),
                                   np.full(n, 1000.0), np.zeros((n, 50)))  # fmt: skip

    feats = {k: sf(k, [1, 2, 3], 500.0) for k in (2010, 2011, 2012)}
    feats[2012] = sf(2012, [1, 3], 500.0)
    target = ss.Target(2013, np.array([1, 2, 3]), np.zeros(3), np.zeros(3),
                       np.array([20_000.0, 5_000.0, 900.0]), 0.0, ())  # fmt: skip
    tr = ss.training(2013, target, feats)
    assert 3 not in tr.players  # E_i < 1,000 is dropped
    for p, budget in ((1, 10_000.0), (2, 5_000.0)):
        rows = tr.players == p
        assert tr.weight[rows].sum() == pytest.approx(budget)
    w1 = dict(zip(tr.seasons[tr.players == 1].tolist(), tr.weight[tr.players == 1], strict=True))
    assert w1[2012] / w1[2010] == pytest.approx(2.0)  # half-life of two seasons


def test_prior_is_centered_before_the_blend() -> None:
    # Stack mean +0.5 and a zero-minute player: he gets the centered rookie mean exactly.
    from bil.models.pulse import features as feat

    class Const:
        def __init__(self, v: np.ndarray) -> None:
            self.v = v

        def predict(self, x: np.ndarray) -> np.ndarray:
            return self.v[: x.shape[0]]

    players = np.array([10, 11, 12, 13, 14, 15])
    vals = np.array([1.5, 0.5, -0.5, 1.0, 0.0, 0.5])
    models = pr.ParentModels(
        {s: [{"ridge": Const(vals), "lgbm": Const(vals), "xgb": Const(vals),
              "cat": Const(vals)} for _ in range(5)] for s in ("o", "d")},
        {s: {"ridge": Const(vals), "lgbm": Const(vals), "xgb": Const(vals), "cat": Const(vals)}
         for s in ("o", "d")},
        {},
    )  # fmt: skip
    # Predict per fold group: build one row per player so each fold sees its own slice.
    f = feat.SeasonFeatures(2015, players, np.array([1000, 1000, 1000, 1000, 1000, 0.0]),
                            np.array([500, 500, 500, 500, 500, 0.0]), np.zeros((6, 50)))  # fmt: skip
    sp = ss.season_prior(f, models, (-0.3, -0.2))
    o, d = sp.arms["pulse"]
    assert o[-1] == pytest.approx(-0.3) and d[-1] == pytest.approx(-0.2)
    full = f.poss > 0
    assert float(np.sum(f.poss[full] * o[full])) == pytest.approx(0.0, abs=1e-9)


def test_season_centering_of_features() -> None:
    from bil.models.pulse import features as feat

    x = np.zeros((3, 50))
    x[:, 0] = [1.0, 2.0, 6.0]
    x[:, feat.COLUMNS.index("log_poss")] = [5.0, 6.0, 7.0]
    x[2, 14] = np.nan
    poss = np.array([1.0, 1.0, 2.0])
    out = feat.center_columns(x, poss)
    assert float(np.sum(poss * out[:, 0])) == pytest.approx(0.0)
    np.testing.assert_array_equal(out[:, feat.COLUMNS.index("log_poss")], [5.0, 6.0, 7.0])
    assert np.isnan(out[2, 14]) and float(out[0, 14]) == pytest.approx(0.0)


def test_ridge_alpha_grid_reaches_100000() -> None:
    assert pr.RIDGE_ALPHAS[-1] == 100_000.0 and 10_000.0 in pr.RIDGE_ALPHAS


def test_decomposition_identity_and_centered_rookie_mean() -> None:
    rng = np.random.default_rng(5)
    ids = np.arange(1, 21)
    off, de = _lineups(rng, 20, 400)
    fixed = np.column_stack([rng.choice([-1.0, 1.0], 400), np.ones(400)])
    g = rg.gram(off, de, fixed, rng.normal(0, 10, 400), np.ones(400), ids)
    # Centered plain fit: exposure-weighted mean 0 on each side.
    o_c, d_c = ss.centered_plain(g, ss.plain_fit(g))
    assert float(np.sum(g.exposure * o_c)) == pytest.approx(0.0, abs=1e-9)
    assert float(np.sum(g.exposure * d_c)) == pytest.approx(0.0, abs=1e-9)
    players = ids[:18]  # two canonical players have no feature row
    prior = (rng.normal(0.5, 1, 18), rng.normal(0.2, 1, 18))
    sp = ss.SeasonPrior(players, np.full(18, 500.0), rng.uniform(100, 900, 18), {},
                        {"pulse": prior}, (-0.4, -0.1))  # fmt: skip
    lineups = ss.Lineups({2015: g}, {2015: 400})
    r = ss.rate_season(2015, "pulse", sp, lineups, (5000.0, 6000.0))
    dec = ss.decompose(r, sp)
    np.testing.assert_allclose(dec.o, dec.o_prior_centered + dec.o_update, atol=1e-12)
    np.testing.assert_allclose(dec.d, dec.d_prior_centered + dec.d_update, atol=1e-12)
    w = np.where(np.isin(r.players, players), 1.0, 0.0)
    w[np.isin(r.players, players)] = sp.poss
    assert float(np.sum(w * dec.o)) == pytest.approx(0.0, abs=1e-9)
    assert dec.o_prior_centered[-1] == pytest.approx(-0.4 - dec.center_o)  # rookie-mean fill
