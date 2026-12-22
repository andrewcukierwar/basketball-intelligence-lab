"""Multi-year, rookie, rest and playoff forecasts (#793)."""

from __future__ import annotations

from dataclasses import replace
from datetime import date

import numpy as np
import pytest

from bil.evaluation import m12_impact_horizons as impact
from bil.evaluation import m12_playoff_horizons as playoff
from bil.evaluation import m12_rest_horizons as rest
from bil.evaluation import m12_skill_horizons as skill
from bil.evaluation.m12_horizon_inputs import Inputs, Season, reduce_season
from bil.models.plus2.data import BOX, Possessions

N = 40


def season(year: int, rng: np.random.Generator, truth: np.ndarray) -> Season:
    """A season of random line-ups with a known rating per player."""
    rows = 4000
    who = np.arange(N)
    b = np.zeros((rows, 2 * N))
    for i in range(rows):
        ten = rng.permutation(N)[:10]
        b[i, ten[:5]], b[i, N + ten[5:]] = 1, -1
    y = b @ truth.T.ravel() + rng.normal(0, 20, rows)
    game = np.arange(rows) // 100
    signed = np.zeros((40, rows))
    signed[game, np.arange(rows)] = np.where(np.arange(rows) % 2, 1, -1) / 100
    return Season(year, who, b.T @ b, b.T @ y, float(y @ y), rows, np.abs(b.sum(0)), (0.0, 0.0),
                  signed @ y, signed @ b, np.zeros((40, 2)), np.arange(40) // 10)  # fmt: skip


@pytest.fixture(scope="module")
def world() -> Inputs:
    rng = np.random.default_rng(1)
    truth = rng.normal(0, 3, (N, 2))
    seasons = {}
    for year in range(2002, 2026):
        truth = 0.8 * truth + rng.normal(0, 2, (N, 2))
        seasons[year] = season(year, rng, truth)
    rows = [(p, y, date(y, 11, 1).toordinal() + g) for y in range(1996, 2026) for g in range(20) for p in range(N) if y > 1996 or p < N - 5]  # noqa: E501  # fmt: skip
    values = rng.gamma(3, 2, (len(rows), len(BOX)))
    values[:, 0] = 30
    m, a, m3, a3 = (BOX.index(c) for c in ("fgm", "fga", "fg3m", "fg3a"))
    values[:, a], values[:, a3] = 14, 5
    values[:, m], values[:, m3] = 6, 2
    table = np.array(rows)
    box = {"player": table[:, 0], "season": table[:, 1], "day": table[:, 2], "playoff": np.zeros(len(rows), bool),  # noqa: E501
           "game": 20_000_000 + table[:, 1] * 100 + table[:, 2] % 100, "team": np.ones(len(rows), int), "values": values}  # noqa: E501  # fmt: skip
    birth = np.array([date(1975 + i % 25, 1, 1).toordinal() for i in range(N)], dtype=float)
    return Inputs(np.arange(N), birth, np.full(N, 78.0), {}, {}, {}, {}, box, seasons, [], [], {})


def test_a_season_reduction_matches_the_full_regression() -> None:
    rng = np.random.default_rng(2)
    n, rows = 12, 300
    ten = np.array([rng.permutation(n)[:10] for _ in range(rows)])
    context = np.zeros((rows, 8))
    context[:, 0] = np.where(np.arange(rows) % 2, 1, -1)
    y = rng.normal(110, 20, rows)
    teams = np.where(np.arange(rows) % 2, 1, 0)  # team 1 is at home throughout
    p = Possessions(np.full(rows, 738000), np.full(rows, 2020), np.zeros(rows, bool), np.arange(rows) // 30,  # noqa: E501
                    context, y, y, teams, 1 - teams, np.arange(rows + 1), np.ones(rows), ten[:, :5], ten[:, 5:],  # noqa: E501
                    np.arange(n), 2, np.arange(rows))  # fmt: skip
    s = reduce_season(p, 2020, np.arange(n))
    b = np.zeros((rows, 2 * n))
    b[np.arange(rows)[:, None], ten[:, :5]], b[np.arange(rows)[:, None], n + ten[:, 5:]] = 1, -1
    base = np.column_stack([np.ones(rows), context[:, 0]])
    ridge = np.diag([0, 0, *[50.0] * 2 * n])
    full = np.linalg.solve(np.hstack([base, b]).T @ np.hstack([base, b]) + ridge, np.hstack([base, b]).T @ y)  # noqa: E501  # fmt: skip
    assert np.linalg.solve(s.gram + 50 * np.eye(2 * n), s.moment) == pytest.approx(full[2:])
    home = np.where(teams == 1, 1, -1)
    assert s.margin == pytest.approx(np.bincount(np.arange(rows) // 30, home * y / 100))
    v = rng.normal(size=2 * n)
    assert s.lineup @ v == pytest.approx(np.bincount(np.arange(rows) // 30, home * (b @ v) / 100))


def test_training_seasons_end_before_the_origin() -> None:
    for target in (2021, 2025):
        for h in impact.HORIZONS:
            years = impact.training(target, h)
            assert max(years) == target - h  # the last season finished at the origin
            assert min(years) - h == impact.FIRST_ORIGIN


@pytest.mark.parametrize("h", [1, 3])
def test_impact_forecasts_ignore_seasons_after_the_origin(world: Inputs, h: int) -> None:
    def run(d: Inputs) -> np.ndarray:
        return impact.forecast(d, impact.rate_seasons(d), skill.season_rates(d), 2022, h, "box")[0]

    later = dict(world.seasons)
    for y in range(2022 - h + 1, 2026):
        later[y] = replace(later[y], moment=later[y].moment * -5)
    values = world.box["values"].copy()
    values[world.box["season"] > 2022 - h] *= 3
    changed = replace(world, seasons=later, box={**world.box, "values": values})
    assert run(changed) == pytest.approx(run(world), abs=1e-9)
    earlier = dict(world.seasons)
    earlier[2022 - h] = replace(earlier[2022 - h], moment=earlier[2022 - h].moment * -5)
    assert not np.allclose(run(replace(world, seasons=earlier)), run(world))


def test_the_fit_recovers_a_known_fade() -> None:
    rng = np.random.default_rng(5)
    fit = impact.Fit()
    for year in range(20):
        start = rng.normal(0, 4, (N, 2))
        t = season(year, rng, 0.5 * start)
        fit.add(t, start.T.ravel()[:, None] / 3, start.T.ravel())
    assert fit.solve()[0] / 3 == pytest.approx(-0.5, abs=0.05)


def test_em_recovers_the_spread_of_deviations(world: Inputs) -> None:
    rng = np.random.default_rng(3)
    t = season(2030, rng, rng.normal(0, 2, (N, 2)))
    v, count = impact.spreads(t, np.zeros(2 * N), np.repeat([0, 3], N))
    assert count[[0, 3]].tolist() == [N, N]
    assert np.sqrt(v[[0, 3]]) == pytest.approx([2, 2], rel=0.35)


def test_age_curve() -> None:
    birth = np.array([date(2000, 1, 1).toordinal(), date(1985, 1, 1).toordinal(), np.nan])
    curve = skill.age_curve(birth, 2020)  # 21, 36, unknown
    assert curve[0] == pytest.approx([0.8, -0.4, 0], abs=0.01)
    assert curve[1] == pytest.approx([0, 0.8, 1.0], abs=0.01)
    assert curve[2].tolist() == [0, 0, 0]


def test_skill_forecasts_ignore_later_seasons(world: Inputs) -> None:
    def run(d: Inputs) -> tuple[np.ndarray, np.ndarray]:
        _, mean, sd = skill.skill_forecast(d, skill.season_rates(d), 2022, 2, "aged")
        return mean, sd

    values = world.box["values"].copy()
    late = world.box["season"] > 2020
    values[late, 6:15] *= 4
    values[late, 0] = 10
    mean, sd = run(replace(world, box={**world.box, "values": values}))
    assert mean == pytest.approx(run(world)[0], abs=1e-9)
    assert sd == pytest.approx(run(world)[1], abs=1e-9)


def test_prospect_inputs_are_dated() -> None:
    line = np.arange(1.0, 15.0)
    d = Inputs(np.arange(2), np.full(2, 730000.0), np.full(2, 78.0), {0: (2021, 5), 1: (2023, 1)},
               {0: (2021, [200.0, 84, 104, 35, 3.2, 78]), 1: (2023, [200.0] * 6)},
               {0: (2021, line), 1: (2023, line)}, {(0, 2021): line, (1, 2020): line}, {}, {}, [], [], {})  # noqa: E501  # fmt: skip
    x = skill.prospect_inputs(d, np.arange(2), 2021)
    assert x["draft"][0, 0] == pytest.approx(np.log(5)) and x["draft"][1, 0] == np.log(75)
    assert x["combine"][0].tolist() == [200, 6, 26, 35, 3.2] and np.isnan(x["combine"][1]).all()
    assert np.isfinite(x["college"][0]).all() and np.isnan(x["college"][1]).all()
    # A G League season played alongside the debut is not known before it.
    assert np.isnan(x["gleague"][0]).all() and np.isfinite(x["gleague"][1]).all()


def test_scaler_uses_only_what_it_was_given() -> None:
    s = skill.Scaler.of(np.array([[1.0, np.nan], [3.0, np.nan]]))
    out = s(np.array([[5.0, np.nan], [np.nan, np.nan]]))
    assert out[0].tolist() == [3.0, 0.0, 0.5] and out[1].tolist() == [0.0, 0.0, 1.0]


def appearances(last: str) -> list[tuple[object, ...]]:
    day = date(2022, 11, 1).toordinal()
    return [(2022, day + 2 * g, 100 + g, 1, 0, last if g == 12 else "played", 30.0, "regular") for g in range(13)]  # noqa: E501  # fmt: skip


def risk_world(rows: list[tuple[object, ...]], reports: list[tuple[object, ...]]) -> rest.Risk:
    rows = sorted(rows, key=lambda r: (r[1], r[4]))
    d = Inputs(np.arange(2), np.full(2, 728000.0), np.full(2, 78.0), {}, {}, {}, {}, {}, {}, rows, reports, {})  # noqa: E501  # fmt: skip
    return rest.risk_rows(d)


def test_missed_game_inputs_do_not_see_the_game() -> None:
    day = date(2022, 11, 1).toordinal() + 24
    about_today = (0, day, 112, "out", "rest_load_mgmt", day)
    evening_before = (0, day, 112, "out", "rest_load_mgmt", day - 1)
    about_last = (0, day - 2, 111, "questionable", "illness", day - 2)
    a = risk_world(appearances("played"), [about_last])
    b = risk_world(appearances("unknown"), [about_last, evening_before, about_today])
    assert a.missed.tolist() == [0, 0, 0] and b.missed.tolist() == [0, 0, 1]
    for arm in rest.MISS_ARMS:
        assert b.x[arm][-1] == pytest.approx(a.x[arm][-1])
    assert a.x["report"][-1].tolist() == [1, 0, 1, 0, 0, 0, 1]
    two_ago = risk_world(appearances("played"), [(0, day - 4, 110, "out", "illness", day - 4)])
    assert two_ago.x["report"][-1].tolist() == [0] * 7
    assert two_ago.x["recent"][-1, 3] == 1  # the reporting era is known to every arm
    # A regular left off both of today's lists still counts, and counts as missing the game.
    others = [(*r[:4], 1, *r[5:]) for r in appearances("played")]
    gone = risk_world([r for r in appearances("played")[:12]] + others, [about_last])
    assert gone.missed[gone.player == 0].tolist() == [0, 0, 1]
    assert b.rest.tolist() == [False, False, True]


def test_logistic_and_beta_binomial_recover_what_made_the_data() -> None:
    rng = np.random.default_rng(4)
    x = np.column_stack([np.ones(20000), rng.normal(size=20000)])
    y = (rng.random(20000) < 1 / (1 + np.exp(-x @ [-1.0, 0.7]))).astype(float)
    assert rest.logistic(x, y) == pytest.approx([-1.0, 0.7], abs=0.06)
    p = 1 / (1 + np.exp(-x[:5000] @ [0.8, 0.5]))
    k = rng.binomial(82, rng.beta(p * 4, (1 - p) * 4)).astype(float)
    theta = rest.beta_binomial(k, np.full(5000, 82.0), x[:5000])
    assert theta == pytest.approx([0.8, 0.5, np.log(4)], abs=0.12)
    assert rest.distribution(theta, x[:5], 82).sum(1) == pytest.approx(np.ones(5))


def test_minutes_are_shared_out_under_the_cap() -> None:
    out = playoff.share_out(np.array([40.0, 38, 30, 20, 10, 0]) ** 2)
    assert out.sum() == pytest.approx(220) and out.max() == 44  # five men cannot fill 240
    out = playoff.share_out(np.array([36.0, 34, 32, 30, 28, 20, 18, 15, 12, 8]) ** 2)
    assert out.sum() == pytest.approx(240) and out.max() <= 44
    flat = playoff.share_out(np.array([36.0, 34, 32, 30, 28, 20, 18, 15, 12, 8]))
    assert out[0] > flat[0] and out[-1] < flat[-1]


def test_playoff_rows_use_only_earlier_games() -> None:
    def rows(last: float) -> list[playoff.TeamGame]:
        lines = [(g, t, p, 24.0) for g in range(20_000_001, 20_000_007) for t in (1, 2) for p in range(t * 10, t * 10 + 10)]  # noqa: E501  # fmt: skip
        lines += [(40_000_001, t, p, 24.0) for t in (1, 2) for p in range(t * 10, t * 10 + 10)]
        lines += [(40_000_002, t, p, last if p % 10 == 0 else 24.0) for t in (1, 2) for p in range(t * 10, t * 10 + 10)]  # noqa: E501  # fmt: skip
        a = np.array(lines)
        n = len(lines)
        values = np.zeros((n, len(BOX)))
        values[:, 0] = a[:, 3]
        box = {"player": a[:, 2].astype(int), "season": np.full(n, 2021), "day": a[:, 0].astype(int), "playoff": a[:, 0] > 3e7,  # noqa: E501
               "game": a[:, 0].astype(int), "team": a[:, 1].astype(int), "values": values}  # fmt: skip
        d = Inputs(np.arange(30), np.zeros(30), np.zeros(30), {}, {}, {}, {}, box, {}, [], [], {})
        return playoff.playoff_games(d)

    a, b = rows(24.0), rows(4.0)
    assert [g.number for g in a] == [1, 1, 2, 2]
    for x, y in zip(a, b, strict=True):
        for name in ("usual", "so_far", "lately"):
            assert getattr(x, name).tolist() == getattr(y, name).tolist()
    assert b[-1].real[0] == pytest.approx(4 * 240 / 220)
