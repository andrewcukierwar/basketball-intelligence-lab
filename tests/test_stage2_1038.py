"""Stage 2 ratings on made-up players (#1038)."""

from __future__ import annotations

from typing import Any

import numpy as np
import pytest

from bil.models import slice_1038 as sl
from bil.models import stage2_1038 as s2
from bil.models.rapm.reference import Possession, fit_prior_rapm

AVERAGE = {"two_rate": 0.11, "three_rate": 0.065, "ft_rate": 0.045, "turnovers": 0.027, "assists": 0.05,
           "oreb_rate": 0.02, "dreb_rate": 0.07, "steals": 0.015, "blocks": 0.017, "fouls": 0.04,
           "two_pct": 0.52, "three_pct": 0.36, "ft_pct": 0.77}  # fmt: skip


def skills(n: int, **changed: Any) -> dict[str, np.ndarray]:
    every = AVERAGE | {k: 0.5 for k in s2.NEW}
    return {k: np.full(n, 1.0) * changed.get(k, v) for k, v in every.items()}


def possessions(
    rng: np.random.Generator, players: int, n: int
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    five = np.stack([rng.permutation(players)[:10] for _ in range(n)])
    return five[:, :5], five[:, 5:], np.ones(n)


def test_average_or_unknown_skills_have_no_features() -> None:
    s = skills(2, touches=np.array([np.nan, 0.5]))
    x = s2.features(s, skills(2), np.full(2, s2.TYPICAL))
    assert x == pytest.approx(0)
    assert x.shape[1] == s2.BOX + len(s2.OFFENSE) + len(s2.DEFENSE)


def test_playing_time_looks_at_earlier_games_only() -> None:
    who = np.array([1, 1, 1, 1, 2])
    a = s2.playing_time(who, np.array([30.0, 0, 30, 5, 40]))
    b = s2.playing_time(who, np.array([30.0, 0, 30, 48, 0]))
    assert a == pytest.approx(b)
    assert a[0] == a[4] == s2.TYPICAL
    assert a[1] == a[2] < a[3]  # a night out changes nothing


def test_a_layer_starts_from_the_one_before_and_ignores_empty_columns() -> None:
    rng = np.random.default_rng(3)
    x = np.column_stack(
        [np.ones(5000), rng.normal(size=5000), 50 + rng.normal(size=5000), np.full(5000, 7.0)]
    )
    y = 100 + 2 * x[:, 1] + 3 * x[:, 2] + rng.normal(size=5000)
    sums = [s2.moments(x, np.ones(5000), y)]
    free = s2.fit_layer(sums, 1, 1e-6)
    assert free[1:] == pytest.approx([2, 3, 0], abs=0.05)
    start = np.array([0.0, 5.0, -1.0, 4.0])
    held = s2.fit_layer(sums, 1, 1e12, start)
    assert held[1:] == pytest.approx(start[1:], abs=1e-4)
    # The size of a unit does not matter, nor does a large mean
    unit = np.array([1.0, 1, 1000, 1])
    scaled = s2.fit_layer([s2.moments(x * unit, np.ones(5000), y)], 1, 500.0)
    assert scaled * unit == pytest.approx(s2.fit_layer(sums, 1, 500.0), abs=1e-6)


def test_the_closed_form_is_the_solver_epm_v2_uses() -> None:
    rng = np.random.default_rng(4)
    n, players = 3000, 24
    off, dfn, share = possessions(rng, players, n)
    weight, y = rng.uniform(0.2, 1.0, n), rng.uniform(0, 300, n)
    mu = rng.normal(0, 2, 2 * players)
    r = s2.Rapm(players, 0, 400.0)
    r.move(0)
    r.add(r.lineups(np.zeros((n, 0)), off, dfn, share, np.arange(n)), weight, y, np.zeros(n))
    mine = mu + r.solve(mu, 300.0, 0.0)[False][1:]
    theirs = fit_prior_rapm(
        [Possession(tuple(int(i) + 1 for i in a), tuple(int(i) + 1 for i in b), float(p) / 100, float(w))
         for a, b, p, w in zip(off, dfn, y, weight, strict=True)],
        offense_ridge=300.0, defense_ridge=300.0,
        offense_prior=dict(enumerate(mu[:players], 1)), defense_prior=dict(enumerate(mu[players:], 1)),
    )  # fmt: skip
    for side, got in ((theirs.offense, mine[:players]), (theirs.defense, mine[players:])):
        want = np.array([side[i + 1] for i in range(players)])
        # Theirs may fix the free level of a side differently; differences are what is identified
        assert got - got.mean() == pytest.approx(want - want.mean(), abs=1e-5)


def test_both_centers_agree_while_the_prior_stands_still() -> None:
    rng = np.random.default_rng(5)
    r, mu = s2.Rapm(30, 1, 200.0), rng.normal(0, 2, 60)
    for day in (0, 3, 10):
        off, dfn, share = possessions(rng, 30, 800)
        home = rng.choice([0.0, 1.0], (800, 1))
        x = r.lineups(home, off, dfn, share, np.arange(800))
        r.move(day)
        r.add(x, np.ones(800), rng.normal(100, 30, 800), x @ np.r_[0, 0, mu])
    got = r.solve(mu, 500.0, 2.0)
    assert got[False] == pytest.approx(got[True], abs=1e-6)


def test_it_finds_players_context_and_a_player_the_prior_misses() -> None:
    rng = np.random.default_rng(6)
    truth = rng.normal(0, 3, 80)
    r = s2.Rapm(40, 1, 400.0)
    for day in range(5):
        off, dfn, share = possessions(rng, 40, 8000)
        home = rng.choice([0.0, 1.0], (8000, 1))
        x = r.lineups(home, off, dfn, share, np.arange(8000))
        r.move(day)
        r.add(x, np.ones(8000), x @ np.r_[110, 3, truth] + rng.normal(0, 20, 8000), np.zeros(8000))
    got = r.solve(np.zeros(80), 20.0, 0.0)[False]
    assert got[1] == pytest.approx(3, abs=0.8)
    level = np.r_[truth[:40] - truth[:40].mean(), truth[40:] - truth[40:].mean()]
    assert np.corrcoef(got[2:], level)[0, 1] > 0.95


def test_sums_fade_by_days_and_do_not_go_back() -> None:
    r = s2.Rapm(12, 0, 10.0)
    off, dfn, share = np.arange(5)[None], np.arange(5, 10)[None], np.ones(1)
    r.move(0)
    r.add(
        r.lineups(np.zeros((1, 0)), off, dfn, share, np.arange(1)),
        np.ones(1),
        np.ones(1),
        np.zeros(1),
    )
    r.move(10)
    assert r.gram[0, 0] == pytest.approx(0.5)
    with pytest.raises(ValueError, match="back"):
        r.move(9)


def panel(offense: list[list[int]]) -> sl.Panel:
    n = len(offense)
    off = np.array(offense)
    return sl.Panel(
        np.zeros(n, np.int64),
        np.zeros((n, 1)),
        np.ones(n),
        np.zeros(n),
        np.arange(n),
        np.ones(n),
        off,
        off,
    )


def test_a_lineup_is_brought_to_one_team() -> None:
    s, league = skills(6, two_rate=np.array([0.3, 0.11, 0.11, 0.11, 0.11, 0.05])), skills(6)
    p = panel([[0, 1, 2, 3, 4], [1, 2, 3, 4, 5], [1, 2, 3, 4, -1]])
    f = s2.lineup_factor(p, sl.use(s), sl.use(league))
    assert f[0] < 0 < f[1]
    assert f[2] == pytest.approx(0)
    asked = sl.use(s)[p.offense[0]].sum() * np.exp(f[0])
    assert asked == pytest.approx(5 * sl.use(league)[0])
    mean, base = s2.by_game(p, f, 6)
    assert mean[1] == pytest.approx(f.mean())
    assert base.tolist() == [1, 3, 3, 3, 3, 1]


def test_only_a_change_from_the_usual_load_moves_shooting() -> None:
    s, league = skills(5, two_rate=0.2), skills(5)
    x = s2.features(s, league, np.full(5, 20.0))
    p = panel([[0, 1, 2, 3, 4]])
    f = s2.lineup_factor(p, sl.use(s), sl.use(league))
    slopes = {"assists": 0.5, "two_pct": -0.1, "three_pct": 0.0, "ft_pct": 0.0}
    used_to_it = s2.adjusted(p, s, league, x, f, np.full(5, f[0]), slopes)
    none = {k: 0.0 for k in slopes}
    assert used_to_it == pytest.approx(s2.adjusted(p, s, league, x, f, np.zeros(5), none))
    rested = s2.adjusted(p, s, league, x, f, np.zeros(5), slopes)
    assert rested[0, 0] > used_to_it[0, 0]  # a smaller load than usual, so better shots
    plain = sl.lineup_sum(p, x, p.offense)
    assert used_to_it[0, s2.BOX - 1 :] == pytest.approx(plain[0, s2.BOX - 1 :])


def test_habits_come_from_days_before() -> None:
    who, day = np.array([1, 1, 1]), np.array([0, 1, 2])
    a = s2.habit(who, day, np.array([0.2, 0.1, 9.0]), np.ones(3))
    assert a[0] == 0
    assert a[2] == pytest.approx(s2.habit(who, day, np.array([0.2, 0.1, -9.0]), np.ones(3))[2])


def test_a_possession_with_two_lineups_is_split_between_them() -> None:
    s, league = skills(6, two_rate=np.array([0.3, 0.11, 0.11, 0.11, 0.11, 0.05])), skills(6)
    off = np.array([[0, 1, 2, 3, 4], [1, 2, 3, 4, 5]])
    p = sl.Panel(np.zeros(1, np.int64), np.zeros((1, 1)), np.ones(1), np.zeros(1), np.zeros(2, np.int64),
                 np.array([0.25, 0.75]), off, off)  # fmt: skip
    f = s2.lineup_factor(p, sl.use(s), sl.use(league))
    mean, base = s2.by_game(p, f, 6)
    assert base == pytest.approx([0.25, 1, 1, 1, 1, 0.75])
    assert mean[1] == pytest.approx(f @ [0.25, 0.75])
    x, none = s2.features(s, league, np.full(6, 20.0)), dict.fromkeys(("assists", *sl.SHARES), 0.0)
    whole = panel(off.tolist())
    each = s2.adjusted(whole, s, league, x, f, np.zeros(6), none)
    assert s2.adjusted(p, s, league, x, f, np.zeros(6), none)[0] == pytest.approx(
        [0.25, 0.75] @ each
    )
