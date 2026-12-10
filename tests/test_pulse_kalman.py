"""Current PULSE Kalman filters (#360): exactness, leakage and drift bookkeeping on small worlds."""

from __future__ import annotations

import math

import numpy as np
import pytest

from bil.models.pulse import kalman as K
from bil.models.pulse import synthetic as S


@pytest.fixture(scope="module")
def world() -> S.World:
    return S.simulate(seed=1, players=60, teams=6, seasons=3, days=30, offseason=20, directed=6000)


def test_block_without_eviction_equals_dense_sequential(world: S.World) -> None:
    dense = K.dense_filter(world.panel, S.TRUE_THETA)
    block = K.block_filter(world.panel, S.TRUE_THETA, window=None, capacity=8)  # forces growth
    np.testing.assert_allclose(block.delta, dense.delta, atol=1e-8, equal_nan=True)
    np.testing.assert_allclose(block.var, dense.var, atol=1e-8, equal_nan=True)
    # Joint batch likelihood equals the sum of the sequential prediction-error terms.
    assert block.loglik == pytest.approx(dense.loglik, abs=1e-6)
    assert block.evictions == 0


def test_diag_single_observation_by_hand() -> None:
    panel = K.Panel(
        np.array([10]), np.array([2000]), np.array([0]),
        np.array([[0, 1, 2, 3, 4]]), np.array([[5, 6, 7, 8, 9]]),
        np.array([7.0]), np.array([4.0]), 10,
    )  # fmt: skip
    theta = K.Theta(1.0, 0.0, 0.0, 0.0, 0.0, 2.0, 3.0)
    out = K.diag_filter(panel, theta)
    s = 5 * 2.0 + 5 * 3.0 + 1.0e4 / 4.0
    assert out.delta[0, 0] == pytest.approx(2.0 * 7.0 / s)
    assert out.delta[1, 5] == pytest.approx(-3.0 * 7.0 / s)
    assert out.var[0, 0] == pytest.approx(2.0 - 4.0 / s)
    assert out.loglik == pytest.approx(-0.5 * (math.log(2 * math.pi * s) + 49.0 / s))


def test_diag_lazy_drift_matches_per_date_drift() -> None:
    # One player observed on days 1 and 11 across a season boundary: P grows by q*10 + Q_off.
    panel = K.Panel(
        np.array([1, 11]), np.array([2000, 2001]), np.array([0, 1]),
        np.array([[0, 1, 2, 3, 4]] * 2), np.array([[5, 6, 7, 8, 9]] * 2),
        np.zeros(2), np.full(2, 1.0e9), 10,
    )  # fmt: skip
    theta = K.Theta(1.0, 0.5, 0.25, 3.0, 2.0, 100.0, 100.0)  # s0 large: cap inactive
    seen: dict[int, np.ndarray] = {}
    K.diag_filter(panel, theta, snapshot=lambda d, s, de, v, se: seen.__setitem__(d, v.copy()))
    dense: dict[int, np.ndarray] = {}
    K.dense_filter(panel, theta, snapshot=lambda d, s, de, v, se: dense.__setitem__(d, v.copy()))
    post = 100.0 - 100.0**2 / (1000.0 + 1.0e4 / 1.0e9)  # after the day-1 update
    assert seen[11][0, 0] == pytest.approx(post + 0.5 * 10 + 3.0, rel=1e-9)
    assert seen[11][1, 5] == pytest.approx(post + 0.25 * 10 + 2.0, rel=1e-9)
    np.testing.assert_allclose(seen[11], dense[11], rtol=1e-6)


def test_eviction_and_capped_reentry() -> None:
    # Players 0-9 play on day 1 and return on day 100; players 10-19 play every day between.
    days = [1, *range(2, 100), 100]
    a, b = [0, 1, 2, 3, 4], [5, 6, 7, 8, 9]
    c, d = [10, 11, 12, 13, 14], [15, 16, 17, 18, 19]
    off = [a] + [c] * 98 + [a]
    de = [b] + [d] * 98 + [b]
    m = len(days)
    panel = K.Panel(
        np.array(days), np.full(m, 2000), np.arange(m), np.array(off), np.array(de),
        np.zeros(m), np.full(m, 4.0), 20,
    )  # fmt: skip
    theta = K.Theta(1.0, 0.5, 0.5, 0.0, 0.0, 4.0, 4.0)
    states: dict[int, np.ndarray] = {}
    out = K.block_filter(
        panel, theta, window=5, evict_every=3,
        snapshot=lambda d_, s, de_, v, se: states.__setitem__(d_, v.copy()),
    )  # fmt: skip
    assert out.evictions == 10  # players 0-9, once each
    post = 4.0 - 16.0 / (40.0 + 1.0e4 / 4.0)  # after the day-1 update
    assert states[100][0, 0] == pytest.approx(post + 0.5 * 99)  # stored var + q * 99 days
    assert states[100][1, 7] == pytest.approx(post + 0.5 * 99)
    # No cap (#475): cohort members drift without a cap.
    assert states[50][0, 12] > 4.0
    assert out.max_cohort == 20
    assert out.reentries == 10


@pytest.mark.parametrize("which", ["diag", "block"])
def test_appending_later_stints_leaves_earlier_states_unchanged(world: S.World, which: str) -> None:
    panel = world.panel
    dates = np.unique(panel.date)
    rows = int(np.searchsorted(panel.date, dates[len(dates) // 2]))

    def run(p: K.Panel) -> dict[int, tuple[np.ndarray, np.ndarray]]:
        got: dict[int, tuple[np.ndarray, np.ndarray]] = {}

        def snap(d: int, s: int, de: np.ndarray, v: np.ndarray, se: np.ndarray) -> None:
            got[d] = (de.copy(), v.copy())

        if which == "diag":
            K.diag_filter(p, S.TRUE_THETA, snapshot=snap)
        else:
            K.block_filter(p, S.TRUE_THETA, window=5, evict_every=3, snapshot=snap)
        return got

    full, part = run(panel), run(panel.head(rows))
    assert part and set(part) <= set(full)
    for d, (de, v) in part.items():
        np.testing.assert_array_equal(full[d][0], de)
        np.testing.assert_array_equal(full[d][1], v)


def test_fit_theta_respects_fixed_parameters(world: S.World) -> None:
    fixed = {"q_o": 0.01, "sigma2": 1.0}
    fit = K.fit_theta(world.panel, S.TRUE_THETA, fixed=fixed, maxiter=3)
    assert fit.theta.q_o == pytest.approx(0.01)
    assert fit.theta.sigma2 == pytest.approx(1.0)
    base = K.block_filter(world.panel, S.TRUE_THETA).loglik
    assert fit.loglik >= base - 1e-6  # the offset objective never moves below the start


def test_concentrated_sigma2_is_exact(world: S.World) -> None:
    # Scaling every variance by c leaves innovations unchanged: S scales by c.
    th = S.TRUE_THETA
    ratio = K.Theta(1.0, *(getattr(th, n) for n in K.RATIOS))
    res = K.block_filter(world.panel, ratio)
    ll, sigma2 = K.concentrated_loglik(res)
    scaled = K.Theta(sigma2, *(getattr(th, n) * sigma2 for n in K.RATIOS))
    assert K.block_filter(world.panel, scaled).loglik == pytest.approx(ll, abs=1e-6)
    # ...and it is the maximum over sigma2 for fixed ratios.
    for c in (0.9, 1.1):
        other = K.Theta(sigma2 * c, *(getattr(th, n) * sigma2 * c for n in K.RATIOS))
        assert K.block_filter(world.panel, other).loglik < ll


def test_include_mask_and_playoff_rows_update_state(world: S.World) -> None:
    import dataclasses

    p = world.panel
    mask = np.arange(len(p)) % 3 != 0
    masked = K.block_filter(dataclasses.replace(p, include=mask), S.TRUE_THETA)
    full = K.block_filter(p, S.TRUE_THETA)
    assert masked.observations == int(mask.sum())
    np.testing.assert_array_equal(masked.delta, full.delta)  # masked rows still update
    dense = K.dense_filter(dataclasses.replace(p, include=mask), S.TRUE_THETA)
    assert masked.loglik == pytest.approx(dense.loglik, abs=1e-6)


def test_uncapped_drift_identical_in_every_filter() -> None:
    # One player observed on days 1 and 400: all three filters add the same uncapped growth.
    panel = K.Panel(
        np.array([1, 400]), np.array([2000, 2001]), np.array([0, 1]),
        np.array([[0, 1, 2, 3, 4]] * 2), np.array([[5, 6, 7, 8, 9]] * 2),
        np.zeros(2), np.full(2, 4.0), 10,
    )  # fmt: skip
    theta = K.Theta(1.0, 0.5, 0.5, 3.0, 3.0, 2.0, 2.0)
    got = {}
    for name, fn in (("diag", K.diag_filter), ("dense", K.dense_filter), ("block", K.block_filter)):
        snaps: dict[int, np.ndarray] = {}
        fn(
            panel,
            theta,
            snapshot=lambda d, s, de, v, se, snaps=snaps: snaps.__setitem__(d, v.copy()),
        )
        got[name] = snaps[400]
    post = 2.0 - 4.0 / (20.0 + 1.0e4 / 4.0)
    grow = 0.5 * 399 + 3.0
    for v in got.values():
        np.testing.assert_allclose(v[0, :5], post + grow)  # offense states of the offense five
        np.testing.assert_allclose(v[1, 5:10], post + grow)  # defense states of the defense five
        np.testing.assert_allclose(v[0, 5:10], 2.0 + grow)  # never observed
        np.testing.assert_allclose(v, got["dense"], rtol=1e-12)


def test_parallel_gradient_matches_serial(world: S.World) -> None:
    from concurrent.futures import ProcessPoolExecutor

    small = world.panel.head(1500)
    serial = K.fit_theta(small, S.TRUE_THETA, maxiter=2)
    with ProcessPoolExecutor(2, initializer=K.init_worker, initargs=(small,)) as pool:
        par = K.fit_theta(small, S.TRUE_THETA, maxiter=2, pool=pool)
    assert par.loglik == serial.loglik
    assert par.theta == serial.theta


def test_simulation_is_seeded_and_sized() -> None:
    a = S.simulate(seed=3, players=60, teams=6, seasons=2, days=10, offseason=5, directed=1000)
    b = S.simulate(seed=3, players=60, teams=6, seasons=2, days=10, offseason=5, directed=1000)
    assert len(a.panel) == 1000
    np.testing.assert_array_equal(a.panel.z, b.panel.z)
    assert np.all(np.diff(a.panel.date) >= 0)


def test_fit_theta_lower_bounds_hold() -> None:
    w = S.simulate(seed=5, players=60, teams=6, seasons=2, days=10, offseason=5, directed=1500)
    start = S.TRUE_THETA.__class__(1.0, 1e-12, 1e-12, 1e-9, 1e-9, 1e-6, 1e-6)
    fit = K.fit_theta(w.panel, start, maxiter=2)
    ratios = {n: getattr(fit.theta, n) / fit.theta.sigma2 for n in K.RATIOS}
    for n, lo in K.LOWER.items():
        assert ratios[n] >= lo * (1 - 1e-9)
    assert math.isfinite(fit.loglik)


@pytest.mark.parametrize("which", ["block", "diag"])
def test_snapshot_after_is_the_next_pre_update_state(world: S.World, which: str) -> None:
    """The post-update state of date k, carried forward by the drift model, equals the filter's
    own pre-update state on date k+1 for every player seen before k+1."""
    pre: dict[int, tuple[np.ndarray, np.ndarray, np.ndarray]] = {}
    post: list[tuple[int, int, np.ndarray, np.ndarray]] = []
    fn = K.block_filter if which == "block" else K.diag_filter
    kw = {"window": 20, "evict_every": 7} if which == "block" else {}
    fn(
        world.panel,
        S.TRUE_THETA,
        snapshot=lambda d, s, de, v, se: pre.__setitem__(d, (de, v, se.copy())),
        **kw,
    )  # type: ignore[operator]
    fn(
        world.panel,
        S.TRUE_THETA,
        snapshot=lambda d, s, de, v, se: post.append((d, s, de, v)),
        snapshot_after=True,
        **kw,
    )  # type: ignore[operator]
    t = S.TRUE_THETA
    q, qoff = np.array([t.q_o, t.q_d]), np.array([t.qoff_o, t.qoff_d])
    days = sorted(pre)
    for (d, s, de, v), nxt in zip(post[:-1], days[1:], strict=True):
        pde, pv, _ = pre[nxt]
        s_next = int(world.panel.season[np.searchsorted(world.panel.date, nxt)])
        seen = np.isfinite(v[0])
        np.testing.assert_allclose(de[:, seen], pde[:, seen], rtol=0, atol=1e-10)
        carried = v + (q * (nxt - d) + qoff * (s_next - s))[:, None]
        np.testing.assert_allclose(carried[:, seen], pv[:, seen], rtol=1e-10, atol=1e-10)
