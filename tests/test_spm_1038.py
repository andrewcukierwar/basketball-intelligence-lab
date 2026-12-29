"""SPMs on RAPM labels, on made-up players (#1038)."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pytest

from bil.models import spm_1038 as sp
from bil.models.rapm.context import fit_context_rapm
from bil.models.rapm.reference import Possession


def made(
    rng: np.random.Generator, truth: np.ndarray, n: int, level: float, noise: float = 20.0
) -> sp.Season:
    """A season among players 1..k with home court, points ``truth`` and the same three targets."""
    k = truth.shape[1]
    five = np.stack([rng.permutation(k)[:10] for _ in range(n)])
    off, dfn = five[:, :5], five[:, 5:]
    context = np.zeros((n, 8))
    context[:, 0] = rng.choice([-1.0, 1.0], n)
    y = (
        level
        + 2 * context[:, 0]
        + truth[0][off].sum(1)
        - truth[1][dfn].sum(1)
        + rng.normal(0, noise, n)
    )
    context[:, 1:] = rng.normal(size=(n, 7)) * 0.1
    return sp.season_sums(context, np.column_stack([y, y + 1, y * 2]), np.ones(n), off + 1, dfn + 1, np.ones(n),
                          np.arange(n))  # fmt: skip


def test_targets_undo_the_panels_half() -> None:
    got = sp.targets(np.array([[200.0, 150.0, 160.0]]))
    assert got.tolist() == [[200, 150, 120]]
    assert len(sp.MIXES) == 15
    assert all(sum(m) == 1 for m in sp.MIXES)


def test_labels_find_players_in_seasons_of_unlike_scoring() -> None:
    rng = np.random.default_rng(1)
    truth = rng.normal(0, 3, (2, 40))
    parts = [made(rng, truth, 20_000, level) for level in (90.0, 130.0)]
    players, value, mass = sp.label(parts, 10.0)
    assert players.tolist() == list(range(1, 41))
    centered = truth - truth.mean(1, keepdims=True)
    assert value[..., 0] == pytest.approx(centered, abs=1.0)
    assert value[..., 1] == pytest.approx(
        value[..., 0], abs=1e-6
    )  # a point more for all is no skill
    assert value[..., 2] == pytest.approx(2 * value[..., 0], abs=1e-6)
    assert (value * mass[:, :, None]).sum(1) == pytest.approx(0, abs=1e-4)


def test_a_label_is_the_repositorys_rapm() -> None:
    rng = np.random.default_rng(2)
    n, k = 2000, 20
    five = np.stack([rng.permutation(k)[:10] for _ in range(n)]) + 1
    context, y = rng.normal(size=(n, 8)), rng.uniform(0, 300, n)
    s = sp.season_sums(context, np.column_stack([y] * 3), np.ones(n), five[:, :5], five[:, 5:], np.ones(n),
                       np.arange(n))  # fmt: skip
    _, value, _ = sp.label([s], 400.0)
    plays = [Possession(tuple(map(int, f[:5])), tuple(map(int, f[5:])), float(p) / 100)
             for f, p in zip(five, y, strict=True)]  # fmt: skip
    fit = fit_context_rapm(plays, context, ridge=400.0)
    for side, mine in ((fit.offense, value[0, :, 0]), (fit.defense, value[1, :, 0])):
        theirs = np.array([side[i] for i in range(1, k + 1)])
        assert mine - mine.mean() == pytest.approx(theirs - theirs.mean(), abs=1e-3)


def test_an_spm_learns_what_stats_are_worth_and_keeps_its_start_without_data() -> None:
    rng = np.random.default_rng(3)
    x, w = rng.normal(size=(500, 3)), rng.uniform(1, 5, 500)
    x[:, 2] = 0
    y = (x @ [2.0, -1.0, 0.0])[:, None]
    parts = [sp.rows(x[:250], y[:250] + 7, w[:250]), sp.rows(x[250:], y[250:] - 7, w[250:])]
    start = np.array([[0.0], [0.0], [4.0]])
    assert sp.spm(parts, 1e-9, start)[:, 0] == pytest.approx([2, -1, 4], abs=1e-6)
    assert sp.spm(parts, 1e9, start)[:, 0] == pytest.approx([0, 0, 4], abs=1e-6)


def test_scales_recover_a_prior_that_is_too_narrow() -> None:
    rng = np.random.default_rng(4)
    held = []
    for level in (100.0, 110.0):
        o, d = rng.normal(size=(2, 4000))
        x = np.column_stack([np.ones(4000), rng.normal(size=(4000, 8)), o, -d])
        y = level + 3 * o - 2 * d
        held.append(sp.Held(x.T @ x, x.T @ y, float(y @ y)))
    beta = sp.scales(held)
    assert beta[-2:] == pytest.approx([3, 2], abs=1e-6)
    assert beta[0] == pytest.approx(110, abs=1e-6)  # the level of the latest season
    assert sp.error(held[1], beta) == pytest.approx(0, abs=1e-2)


def test_the_mixed_rapm_follows_its_targets_and_keeps_actual_context() -> None:
    rng = np.random.default_rng(5)
    truth = rng.normal(0, 3, (2, 30))
    s = made(rng, truth, 40_000, 100.0)
    r = sp.Mixed(30, 400.0)
    r.move(0)
    r.gram += s.gram
    r.right += s.right
    mu = np.zeros(60)
    got = r.solve(mu, 10.0, 10.0, 0.0, [(1, 0, 0), (0, 1, 0), (0, 0, 1)])
    assert got[9:, 1] == pytest.approx(got[9:, 0], abs=1e-3)
    assert got[9:, 2] == pytest.approx(2 * got[9:, 0], abs=1e-2)
    assert got[1, 0] == pytest.approx(2, abs=0.5)
    # A prior that already knows everything is left alone under a heavy pull
    known = truth.ravel()
    assert r.solve(known, 1e9, 1e9, 0.0, [(1, 0, 0)])[9:, 0] == pytest.approx(known, abs=1e-3)
    # Pulls act on their own side
    split = r.solve(mu, 10.0, 1e9, 0.0, [(1, 0, 0)])[9:, 0]
    assert np.abs(split[30:]).max() < 1e-2 < np.abs(split[:30]).max()


@dataclass(frozen=True)
class Two:
    a: float = 4.0
    b: float = 1.0


def test_the_search_grows_a_grid_until_the_best_is_inside() -> None:
    grids = (
        sp.Grid("a", **sp.doubling(1.0, 4.0, 0.25, 1024.0)),
        sp.Grid("b", **sp.doubling(1.0, 2.0, 1.0, 4.0)),
    )

    def loss(some: list[Two]) -> list[float]:
        return [float((np.log2(s.a) - 6) ** 2 - np.log2(s.b)) for s in some]

    best, said = sp.search(Two(), grids, loss)
    assert best == Two(64.0, 4.0)
    assert "128.0" in said["settings"]["a"]["errors"]
    assert not said["settings"]["a"]["at a limit"]
    assert said["settings"]["b"]["at a limit"]


def test_the_search_ignores_a_gain_too_small_to_mean_anything() -> None:
    best, _ = sp.search(
        Two(), (sp.Grid("a", (4.0, 8.0), (), (16.0,)),), lambda some: [-1e-4 * s.a for s in some]
    )
    assert best.a == 4.0


def test_possessions_weigh_a_label_even_when_shared_by_two_lineups() -> None:
    off, dfn = np.array([[1, 2, 3, 4, 5], [1, 2, 3, 4, 6]]), np.array([[7, 8, 9, 10, 11]] * 2)
    s = sp.season_sums(np.random.default_rng(6).normal(size=(1, 8)), np.ones((1, 3)), np.full(1, 0.5), off, dfn,
                       np.array([0.25, 0.75]), np.zeros(2, np.int64))  # fmt: skip
    _, _, mass = sp.label([s], 10.0)
    assert mass[0].tolist() == pytest.approx([0.5] * 4 + [0.125, 0.375] + [0] * 5)
    assert mass[1].tolist() == pytest.approx([0] * 6 + [0.5] * 5)


def test_doubling_lists_the_grid_and_its_extension() -> None:
    got = sp.doubling(100.0, 400.0, 25.0, 1600.0)
    assert got == {"values": (100, 200, 400), "below": (50, 25), "above": (800, 1600)}


def test_all_mixes_at_once_are_the_same_as_one_by_one() -> None:
    rng = np.random.default_rng(7)
    s = made(rng, rng.normal(0, 3, (2, 25)), 3000, 100.0)
    mu = rng.normal(0, 2, 50)
    whole = sp.Mixed(25, 100.0)
    whole.gram, whole.right = s.gram.copy(), s.right.copy()
    many = whole.solve(mu, 300.0, 900.0, 2.0, sp.MIXES)
    for i, mix in enumerate(sp.MIXES):
        one = sp.Mixed(25, 100.0)
        one.gram, one.right = s.gram.copy(), np.repeat((s.right @ mix)[:, None], 3, 1)
        assert many[9:, i] == pytest.approx(
            one.solve(mu, 300.0, 900.0, 2.0, [(1.0, 0.0, 0.0)])[9:, 0], abs=1e-6
        )
