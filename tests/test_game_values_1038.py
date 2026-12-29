"""Player values learned from game margins (#1038)."""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest

from bil.models import game_values_1038 as gv


def small(seed: int = 0, days: int = 12) -> gv.Games:
    rng = np.random.default_rng(seed)
    day = np.repeat(100 + np.cumsum(rng.integers(1, 40, days)), 2)
    n = len(day)
    names = np.array([rng.choice(14, 6, replace=False) for _ in range(n)])
    _, first = np.unique(names.ravel(), return_index=True)
    number = np.empty(14, dtype=np.int64)
    number[np.unique(names.ravel())[np.argsort(first)]] = np.arange(len(first))
    size = np.tile([1.0, 0.7, 0.4, -1.0, -0.6, -0.5], n)
    return gv.Games(
        day=day, season=np.full(n, 2010), y=rng.normal(3, 13, n),
        home=np.ones(n), rest=rng.integers(-1, 2, n).astype(float),
        game=np.repeat(np.arange(n), 6), player=number[names.ravel()], size=size,
        prior=rng.normal(0, 3, 6 * n), x=rng.normal(size=(6 * n, 3)),
    )  # fmt: skip


def direct(g: gv.Games, s: gv.Settings) -> tuple[np.ndarray, np.ndarray]:
    """The same forecasts from the joint distribution of all margins."""
    n = len(g.y)
    x = gv.design(g, slice(None), 0, n, gv.FREE + 3 + int(g.player.max()) + 1)
    gap = np.abs(np.subtract.outer(g.day, g.day)).astype(float)
    since = np.minimum.outer(g.day, g.day) - g.day[0]
    cov = np.zeros((n, n))
    for j in range(x.shape[1]):
        if j < gv.FREE:
            k = gv.UNSURE[j] ** 2 + gv.DRIFT[j] ** 2 * since / gv.YEAR
        elif j < gv.FREE + 3:
            k = s.feature**2 * 2.0 ** (-gap / s.feature_life)
        else:
            k = s.player**2 * 2.0 ** (-gap / s.player_life)
        cov += np.outer(x[:, j], x[:, j]) * k
    mean = x[:, : gv.FREE] @ gv.KNOWN
    out, spread = np.zeros(n), np.zeros(n)
    for i in range(n):
        old = np.flatnonzero(g.day < g.day[i])
        w = np.linalg.solve(cov[np.ix_(old, old)] + gv.NOISE**2 * np.eye(len(old)), cov[old, i])
        out[i] = mean[i] + w @ (g.y - mean)[old]
        spread[i] = cov[i, i] + gv.NOISE**2 - w @ cov[old, i]
    return out, spread


def test_filter_equals_the_direct_solution() -> None:
    g, s = small(), gv.Settings(5.0, 90.0, 4.0, 200.0)
    made = gv.run(g, s, values=True)
    mean, spread = direct(g, s)
    np.testing.assert_allclose(made.mean, mean, atol=1e-8)
    np.testing.assert_allclose(made.spread, spread, atol=1e-7)


def test_values_add_up_to_the_forecast() -> None:
    g = small(1)
    s = gv.Settings(5.0, 90.0, 4.0, 200.0)
    made = gv.run(g, s, values=True)
    whole = np.bincount(g.game, g.size * made.value)
    again = gv.run(replace(g, home=0 * g.home, rest=0 * g.rest), s, values=True)
    np.testing.assert_allclose(again.mean, np.bincount(g.game, g.size * again.value), atol=1e-9)
    assert not np.allclose(whole, made.mean)  # home court is not in a rating


def test_later_results_change_nothing_earlier() -> None:
    g, s = small(2), gv.Settings()
    y = g.y.copy()
    y[12:] += 50
    a, b = gv.run(g, s, values=True), gv.run(replace(g, y=y), s, values=True)
    np.testing.assert_array_equal(a.mean[:14], b.mean[:14])
    np.testing.assert_array_equal(a.value[: 14 * 6], b.value[: 14 * 6])
    assert not np.allclose(a.mean[14:], b.mean[14:])


def test_nothing_to_learn_leaves_the_prior() -> None:
    g = small(3)
    made = gv.run(g, gv.Settings(0.0, 800.0, 0.0, 800.0), values=True)
    ratio = made.value / g.prior
    np.testing.assert_allclose(ratio, np.repeat(np.bincount(g.game, ratio) / 6, 6), atol=1e-9)


def test_learning_minutes_leave_the_first_forecast() -> None:
    g = small(4)
    a, b = (
        gv.run(g, gv.Settings()),
        gv.run(replace(g, learn=replace(g, size=2 * g.size)), gv.Settings()),
    )
    np.testing.assert_array_equal(a.mean[:2], b.mean[:2])
    assert not np.allclose(a.mean[2:], b.mean[2:])


def test_days_must_not_go_back() -> None:
    f = gv.Filter(1, 1, gv.Settings())
    f.move(5)
    with pytest.raises(ValueError, match="go back"):
        f.move(4)


def test_direction_is_taken_out() -> None:
    x = np.random.default_rng(0).normal(size=(5, 3))
    d = np.array([1.0, 2.0, 0.0])
    np.testing.assert_allclose(gv.without(x, d) @ d, 0, atol=1e-12)
    np.testing.assert_array_equal(gv.without(x, 0 * d), x)


def test_recent_minutes_use_only_earlier_games() -> None:
    # Team 1: players 1 and 2, then 1 alone, then 3 appears. Player 2 joins team 2.
    team = np.array([1, 1, 1, 2, 1, 1])
    order = np.array([1, 1, 2, 2, 3, 3])
    player = np.array([1, 2, 1, 2, 1, 3])
    m = np.array([100.0, 140.0, 240.0, 240.0, 120.0, 120.0])
    row, who, size = gv.recent_minutes(team, order, player, m)
    made = {(int(order[r]), int(team[r]), int(p)): s for r, p, s in zip(row, who, size, strict=True)}  # fmt: skip
    assert made == {(2, 1, 1): 100.0, (2, 1, 2): 140.0, (3, 1, 1): 240.0}


def test_scales_wait_for_a_recorded_season() -> None:
    season = np.repeat([2008, 2009, 2010], 4)
    a = np.random.default_rng(1).normal(size=12)
    sums = np.column_stack([a, np.where(season < 2009, 0, a), 0 * a])
    size, start = gv.scales(sums, season, (2008, 2009, 2010))
    assert start.tolist() == [2009, 2010, 9999]
    np.testing.assert_allclose(size[:2], [a[:4].std(), a[4:8].std()])
    assert np.isnan(size[2])
