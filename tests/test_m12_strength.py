"""Fast v10 re-solver and arm choice (#831)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
from scipy import sparse  # type: ignore[import-untyped]

from bil.evaluation import m12_strength as st
from bil.evaluation import m12_strength_learners as learners
from bil.evaluation import m12_strength_run as run


def block(rng: np.random.Generator, size: int, day: int) -> tuple[Any, ...]:
    a = rng.normal(size=(40, size))
    return (sparse.csr_matrix(a.T @ a), *(rng.normal(size=size) for _ in range(3)), day)


@pytest.fixture
def inputs() -> st.Inputs:
    rng = np.random.default_rng(1)
    n, t = 3, 4  # players; two teams, offence and defence
    priors = tuple((rng.normal(size=n), rng.normal(size=n)) for _ in range(3))
    weeks = tuple(st.Week(2020, c, (c,), np.arange(n), priors) for c in (1000, 1007, 1014))
    return st.Inputs(
        np.array([5, 6, 7]), ("A", "B"),
        tuple(((2019, w), block(rng, 9 + 2 * n, 800 + 7 * w)) for w in range(3)),
        tuple(((2020, w), block(rng, 9 + t + 2 * n, 1003 + 7 * w)) for w in range(3)),
        ((2019, block(rng, 9 + 2 * n, 850)),), weeks,
        {}, {}, {},
    )  # fmt: skip


def test_weekly_solve_matches_direct_weighting(inputs: st.Inputs) -> None:
    s = st.Settings(day=50.0, past_day=300.0, season=0.7, playoff=0.5)
    cutoff, (team_o, _, o, dfn) = st._season(inputs, s, 2020)[-1]
    assert cutoff == 1014
    full, place = 19, np.r_[np.arange(9), np.arange(13, 19)]
    g, h = np.zeros((full, full)), np.zeros((full, 3))
    old = [(b, 0.7) for _, b in inputs.regular] + [(b, 0.35) for _, b in inputs.playoff]
    for b, w in old:
        w *= 2 ** (-(cutoff - b[-1]) / 300)
        g[np.ix_(place, place)] += w * b[0].toarray()
        h[place] += w * np.column_stack(b[1:4])
    for _, b in inputs.team_blocks:
        if b[-1] <= cutoff:
            w = 2 ** (-(cutoff - b[-1]) / 50)
            g += w * b[0].toarray()
            h += w * np.column_stack(b[1:4])
    p = np.r_[1e-6, np.full(8, 10.0), np.full(4, s.team), np.full(3, s.offense), np.full(3, s.defense)]  # noqa: E501  # fmt: skip
    for k, (po, pd) in enumerate(inputs.weeks[0].priors):
        h[13:, k] += np.r_[s.offense * po, s.defense * pd]
    x = np.linalg.solve(g + np.diag(p), h)
    for got, want in ((team_o, x[9:11]), (o, x[13:16]), (dfn, x[16:19])):
        np.testing.assert_allclose(got, want - want.mean(0), atol=1e-9)


def test_later_blocks_do_not_reach_an_earlier_week(inputs: st.Inputs) -> None:
    before = st._season(inputs, st.Settings(), 2020)[0]
    changed = tuple((k, (b[0] * 9, *b[1:])) for k, b in inputs.team_blocks)
    after = st._season(st.replace(inputs, team_blocks=changed), st.Settings(), 2020)[0]
    for a, b in zip(before[1], after[1], strict=True):
        np.testing.assert_array_equal(a, b)


@dataclass(frozen=True)
class G:
    game_id: int
    day: date
    season: int = 2020
    home_team: str = "A"
    away_team: str = "B"

    @property
    def known_ord(self) -> int:
        return self.day.toordinal()


def test_form_reads_only_earlier_days() -> None:
    games = [G(i, date(2021, 1, 1) + timedelta(days=i // 2)) for i in range(4)]
    shared: Any = SimpleNamespace(pool=games)
    out = st.form(shared, np.array([5.0, 7.0, 100.0, 100.0]), 1e9)
    assert out[:2].tolist() == [0, 0]
    assert out[2] == out[3] == pytest.approx(2 * 12 / 12)


def world(seasons: int = 3) -> st.Design:
    rng = np.random.default_rng(2)
    n = 1200 * seasons
    season = np.repeat(np.arange(seasons) + 2016, 1200)
    day = 1000 + 365 * (season - 2016) + np.tile(np.arange(1200) // 8, seasons)
    x = np.column_stack([np.ones(n), rng.normal(0, 6, n), np.ones(n)])
    y = x[:, 1] + 2 + rng.normal(0, 12, n)
    z = np.zeros((n, 4))
    return st.Design(x, z, np.array([1e-6, 10, 10.0]), np.zeros(n), y, day, day, season, day - day % 7)  # noqa: E501  # fmt: skip


def test_margins_do_not_read_the_week_they_forecast() -> None:
    d = world()
    base = st.margins(d, st.Head())
    late = d.day >= 1000 + 365 * 2 + 70
    moved = st.margins(st.replace(d, margin=np.where(late, 99.0, d.margin)), st.Head())
    first = d.day - d.day % 7 <= 1000 + 365 * 2 + 70 - (1000 + 365 * 2 + 70) % 7
    np.testing.assert_array_equal(base[first], moved[first])
    assert not np.allclose(base[~first], moved[~first])


def test_trees_use_finished_seasons_only() -> None:
    pytest.importorskip("lightgbm")
    d = world()
    now = d.season == 2018
    a = learners.boosted(d, d.x[:, 1:], d.margin)
    b = learners.boosted(d, d.x[:, 1:], np.where(now, 500.0, d.margin))
    np.testing.assert_array_equal(a, b)
    assert np.all(a[d.season == 2016] == 0)


def test_only_a_factors_best_arm_can_pass() -> None:
    def s(delta: float, upper: float) -> dict[str, float]:
        return {"delta": delta, "upper99": upper}

    factors = {"a": "F", "b": "F", "c": "G"}
    assert run.passing({"a": s(-0.05, 0.01), "b": s(-0.02, -0.01), "c": s(-0.03, -0.01)}, factors) == ["c"]  # noqa: E501  # fmt: skip


def test_profile_ranks_by_value() -> None:
    out = learners.profile({1: 40.0, 2: 20.0, 3: 0.0}, {1: 6.0}, -3.0)
    assert out[0] == pytest.approx(5.0) and out[1] == pytest.approx(3.75)
    assert out[2] == 0 and out[4] == pytest.approx(10.0)
