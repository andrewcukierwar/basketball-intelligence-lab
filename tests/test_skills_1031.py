"""The skill engine of the challenger, on made-up players whose skills are known (#1031)."""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest

from bil.models import skills_1031 as sk

QUICK = {"popsize": 6, "maxiter": 12}


def world(
    *, share: bool = False, drift: float = 0.0, players: int = 60, seasons: int = 6, seed: int = 0,
    level: tuple[float, ...] | None = None, age_slope: float = 0.0,
) -> tuple[sk.Games, sk.Stat, np.ndarray]:  # fmt: skip
    """Everyone plays 40 games a season. ``drift`` moves a talent from game to game."""
    rng = np.random.default_rng(seed)
    rows = []
    trait = rng.normal(size=players)
    for p in range(players):
        talent = 0.4 * trait[p] + rng.normal(0, 0.3)
        start = 20 + p % 10
        for s in range(seasons):
            base = level[s] if level else 1.0
            for i in range(40):
                talent += rng.normal(0, drift)
                age = start + s + i / 80
                z = talent + age_slope * (age - 27)
                rate = 0.35 + 0.05 * z if share else 0.1 * base * np.exp(z)
                d = 8.0 if share else 60.0
                n = rng.binomial(8, np.clip(rate, 0.02, 0.98)) if share else rng.poisson(d * rate)
                rows.append((p, 365 * s + 4 * i, 2010 + s, (p + i) % 20, age, trait[p], n, d, rate))
    a = np.array(rows, dtype=float)
    ints = a[:, :4].astype(np.int64)
    g = sk.Games(ints[:, 0], ints[:, 1], ints[:, 2], np.zeros(len(a), bool), ints[:, 3],
                 np.full(len(a), 120.0), a[:, 4], a[:, 5:6])  # fmt: skip
    return g, sk.Stat(a[:, 6], a[:, 7], share), a[:, 8]


def run(g: sk.Games, s: sk.Stat, season: int = 2015) -> tuple[sk.Index, sk.Array, sk.Array, sk.Fit]:
    lg = sk.league(g, s)
    opp = sk.opponent(g, s, lg)
    p = sk.prepare(g, s, lg, opp, season)
    fit = sk.tune(g, s, lg, p, season, **QUICK)
    return *sk.apply(g, s, p, fit, season), fit


def test_running_sums_equal_the_slow_way() -> None:
    g, s, _ = world(players=5, seasons=2)
    m = sk.Matrix(g, g.player != 2)
    (got,) = m.sums((s.n[m.rows],), 50.0, 3000.0)
    played = np.zeros(len(g.day))
    for p in range(5):
        at = np.flatnonzero(g.player == p)
        played[at] = 120.0 * np.arange(len(at))
    for i, row in enumerate(m.rows[::7]):
        old = np.flatnonzero((g.player == g.player[row]) & (g.day < g.day[row]))
        w = 2.0 ** (-(g.day[row] - g.day[old]) / 50 - (played[row] - played[old]) / 3000)
        assert got[::7][i] == pytest.approx((w * s.n[old]).sum(), rel=1e-9)


def test_the_fastest_clocks_do_not_overflow_in_the_longest_career() -> None:
    n = 2000
    day = np.arange(n) * 4
    ones = np.ones(n)
    g = sk.Games(np.zeros(n, np.int64), day, 2000 + day // 365, np.zeros(n, bool),
                 np.zeros(n, np.int64), ones * 150, ones * 25, ones[:, None])  # fmt: skip
    m = sk.Matrix(g, np.ones(n, bool))
    (out,) = m.sums((ones,), 10.0, 500.0)
    assert np.isfinite(out).all()
    w = 2.0 ** (-4 / 10 - 150 / 500)
    assert out[-1] == pytest.approx(w / (1 - w))


@pytest.mark.parametrize("share", [False, True])
def test_known_skills_are_recovered(share: bool) -> None:
    g, s, truth = world(share=share)
    row, rate, _, _ = run(g, s)
    # Eight shots a game tell less than 60 possessions
    assert np.corrcoef(rate, truth[row])[0, 1] > (0.7 if share else 0.9)
    assert rate.mean() == pytest.approx(truth[row].mean(), rel=0.05)


def test_moving_skills_are_given_a_shorter_memory() -> None:
    lives = []
    for drift in (0.0, 0.12):
        g, s, _ = world(drift=drift)
        *_, fit = run(g, s)
        # Half-life in days when a player is on for 120 possessions every fourth day
        lives.append(1 / (1 / 10 ** fit.params[0] + 30 / 10 ** fit.params[1]))
    assert lives[1] < 200 < lives[0]


def test_a_new_player_starts_from_players_like_him() -> None:
    g, s, truth = world(players=120)
    late = (g.player % 6 == 0) & (g.season < 2015)
    keep = ~late
    g = sk.Games(*(getattr(g, f)[keep] for f in g.__dataclass_fields__))
    s = replace(s, n=s.n[keep], d=s.d[keep])
    row, rate, effective, _ = run(g, s)
    first = (g.player[row] % 6 == 0) & (g.day[row] == 365 * 5)
    assert (effective[first] == 0).all()
    assert np.corrcoef(rate[first], g.traits[row][first, 0])[0, 1] > 0.95
    assert np.corrcoef(rate[first], truth[keep][row][first])[0, 1] > 0.6


def test_a_jump_of_the_whole_league_moves_nobody() -> None:
    """2026-27 began with 18% fewer rim shots defended for everyone."""
    g, s, truth = world(level=(1, 1, 1, 1, 1, 0.5))
    row, rate, _, _ = run(g, s)
    after = g.day[row] > 365 * 5 + 20
    assert rate[after].mean() == pytest.approx(truth[row][after].mean(), rel=0.06)
    assert np.corrcoef(rate[after], truth[row][after])[0, 1] > 0.9


def test_age_is_learned_from_the_same_players() -> None:
    g, s, _ = world(age_slope=-0.06, players=150)
    lg = sk.league(g, s)
    curve = sk.fit_age(
        g, *sk.expected(s, np.full(len(lg), 0.1), np.ones(len(lg))), False, g.season < 2015
    )
    assert curve[0] == pytest.approx(-0.06, abs=0.015)


def test_later_games_change_no_earlier_forecast() -> None:
    g, s, _ = world()
    cut = 365 * 5 + 60
    n = np.where(g.day >= cut, 50.0, s.n)
    n[(g.day >= cut) & (g.player < 5)] = np.nan
    for f in (
        lambda s: run(g, s)[1],
        lambda s: next(iter(sk.controls(g, s, sk.league(g, s), 2015, None)))[2],
    ):
        a, b = f(s), f(replace(s, n=n))
        early = g.day[g.season == 2015] <= cut
        assert (a[early] == b[early]).all()
        assert (a[~early] != b[~early]).any()


def test_controls_cover_the_same_rows() -> None:
    g, s, _ = world()
    row, *_ = run(g, s)
    names = []
    for name, rows, rate in sk.controls(g, s, sk.league(g, s), 2015, (450.0, 300.0)):
        names.append(name)
        assert (rows == row).all()
        assert np.isfinite(rate).all()
    assert names == ["season to date", "earlier engine", "APEX rates"]


def test_season_to_date_forgets_last_season() -> None:
    g, s, _ = world()
    row, rate = sk.plain(g, s, np.full(len(s.n), 0.1), 2015, 1e9, 10.0, this_season=True)
    opening = (g.season[row] == 2015) & (g.day[row] == 365 * 5)
    assert rate[opening] == pytest.approx(0.1)


def test_two_games_on_a_day_are_refused() -> None:
    g, _, _ = world(players=2, seasons=1)
    with pytest.raises(ValueError, match="one a day"):
        replace(g, day=np.zeros_like(g.day))
