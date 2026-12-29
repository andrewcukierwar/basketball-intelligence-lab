"""The thin slice on made-up players (#1038)."""

from __future__ import annotations

from typing import Any

import numpy as np
import pytest

from bil.models import slice_1038 as sl

AVERAGE = {"two_rate": 0.11, "three_rate": 0.065, "ft_rate": 0.045, "turnovers": 0.027, "assists": 0.05,
           "oreb_rate": 0.02, "dreb_rate": 0.07, "steals": 0.015, "blocks": 0.017, "fouls": 0.04,
           "two_pct": 0.52, "three_pct": 0.36, "ft_pct": 0.77}  # fmt: skip


def skills(n: int, **changed: Any) -> dict[str, np.ndarray]:
    return {k: np.full(n, 1.0) * changed.get(k, v) for k, v in AVERAGE.items()}


def test_an_average_player_has_no_features() -> None:
    assert sl.features(skills(3), skills(3)) == pytest.approx(0)


def possessions(rng: np.random.Generator, players: int, n: int = 30_000) -> dict[str, np.ndarray]:
    five = np.stack([rng.permutation(players)[:10] for _ in range(n)])
    return {"offense": five[:, :5], "defense": five[:, 5:]}


def test_the_prior_finds_what_skills_are_worth() -> None:
    rng = np.random.default_rng(1)
    x = rng.normal(size=(60, 3))
    off, dfn = np.array([2.0, -1.0, 0.0]), np.array([0.0, 1.0, 3.0])
    who = possessions(rng, 60)
    n = len(who["offense"])
    home = rng.choice([-1.0, 1.0], n)
    y = 110 + 1.5 * home + x[who["offense"]].sum(1) @ off - x[who["defense"]].sum(1) @ dfn
    y += rng.normal(0, 30, n)
    p = sl.Panel(
        np.zeros(n, np.int64), home[:, None], np.ones(n), y, np.arange(n), np.ones(n), **who
    )
    w = sl.fit_prior([sl.prior_sums(p, x)], 3, pull=10.0)
    assert w[-6:-3] == pytest.approx(off, abs=0.3)
    assert w[-3:] == pytest.approx(dfn, abs=0.3)
    assert w[1] == pytest.approx(1.5, abs=0.5)


def test_a_possession_with_two_lineups_counts_once() -> None:
    values = np.arange(20.0)[:, None]
    off = np.array([[0, 1, 2, 3, 4], [5, 6, 7, 8, -1]])
    p = sl.Panel(np.zeros(1, np.int64), np.zeros((1, 1)), np.ones(1), np.ones(1), np.zeros(2, np.int64),
                 np.array([0.25, 0.75]), off, off)  # fmt: skip
    assert sl.lineup_sum(p, values, p.offense)[0, 0] == pytest.approx(0.25 * 10 + 0.75 * 26)


def test_the_weekly_ridge_finds_what_the_prior_missed() -> None:
    rng = np.random.default_rng(2)
    truth = rng.normal(0, 3, (2, 40))
    r = sl.Residual(40, 400.0, 20.0)
    assert r.solve() == pytest.approx(0)
    for week in range(4):
        who = possessions(rng, 40, 8000)
        y = (
            truth[0][who["offense"]].sum(1)
            - truth[1][who["defense"]].sum(1)
            + rng.normal(0, 20, 8000)
        )
        r.add(
            7 * week,
            who["offense"],
            who["defense"],
            np.ones(8000),
            np.arange(8000),
            np.ones(8000),
            y,
        )
    got = r.solve()
    assert np.corrcoef(got.ravel(), (truth - truth.mean(1, keepdims=True)).ravel())[0, 1] > 0.95


def season(star_out: int | None, games: int = 30) -> dict[str, np.ndarray]:
    """One team of six; player 0 uses twice as much and sits out in game ``star_out``."""
    rows = [
        (p, 2 * g, g, 0.0 if (g == star_out and p == 0) else 40.0, 0.44 if p == 0 else 0.22)
        for g in range(games) for p in range(6)
    ]  # fmt: skip
    a = np.array(rows)
    return {"player": a[:, 0].astype(np.int64), "day": a[:, 1].astype(np.int64),
            "team": a[:, 2].astype(np.int64), "minutes": a[:, 3], "played": a[:, 3] > 0,
            "usual_use": a[:, 4], "league_use": np.full(len(a), 1.54 / 6)}  # fmt: skip


def test_load_moves_only_when_the_teammates_change() -> None:
    s = season(star_out=25)
    change = sl.load(**s)
    assert np.abs(change[s["day"] == 48]).max() < 1e-9
    others = (s["day"] == 50) & (s["player"] > 0)
    assert (change[others] > 0.1).all()


def test_a_team_that_asks_for_too_much_gives_some_up() -> None:
    s = season(star_out=None)
    s["league_use"] = s["league_use"] / 1.1
    assert sl.load(**s)[-6:] == pytest.approx(-np.log(1.1), abs=0.01)


def test_load_reads_no_later_game() -> None:
    a, b = season(star_out=10), season(star_out=10)
    late = b["day"] > 30
    b["minutes"][late & (b["player"] == 1)] = 0.0
    b["usual_use"][late] = 0.5
    early = a["day"] <= 30
    assert (sl.load(**a)[early] == sl.load(**b)[early]).all()


@pytest.mark.parametrize("share", [False, True])
def test_slopes_are_recovered(share: bool) -> None:
    rng = np.random.default_rng(3)
    x = rng.normal(0, 0.1, 100_000)
    if share:
        d = np.full(len(x), 8.0)
        rate = np.full(len(x), 0.5)
        n = rng.binomial(8, rate - 0.2 * x).astype(float)
        want = -0.2
    else:
        d = np.full(len(x), 60.0)
        rate = np.full(len(x), 0.1)
        n = rng.poisson(d * rate * np.exp(0.6 * x)).astype(float)
        want = 0.6
    got = sl.slope(n, d, rate, x, share, np.arange(len(x)) // 10)
    assert abs(got.value - want) < 4 * got.error < 0.1


def test_the_long_history_is_left_when_recent_seasons_contradict_it() -> None:
    assert sl.choose(sl.Slope(1.0, 0.01), sl.Slope(0.9, 0.2)) == 1.0
    assert sl.choose(sl.Slope(1.0, 0.01), sl.Slope(0.2, 0.2)) == 0.2


SLOPES = {"two_rate": 0.6, "three_rate": 0.6, "ft_rate": 0.6, "turnovers": 0.3, "assists": 0.3,
          "two_pct": -0.05, "three_pct": -0.05, "ft_pct": 0.0}  # fmt: skip


def test_a_team_keeps_one_teams_possessions() -> None:
    s = skills(5, two_rate=np.array([0.2, 0.1, 0.1, 0.05, 0.05]))
    league = skills(5)
    weight = np.array([1.2, 1.2, 1.0, 0.9, 0.7])
    got = sl.loaded(s, np.full(5, 0.2), SLOPES, np.zeros(5, np.int64), weight, sl.use(league))
    assert (weight * sl.use(got)).sum() / weight.sum() == pytest.approx(sl.use(league)[0])
    assert (got["two_pct"] < s["two_pct"]).all()


def test_shots_of_a_star_hurt_worse_shooters() -> None:
    """A weight on volume alone would make them look better."""
    s = skills(5, two_pct=0.47, three_pct=0.33)
    league = skills(5)
    more = {k: v * (1.2 if k in sl.USES else 1.0) for k, v in s.items()}
    worth = np.r_[np.ones(3), np.zeros(len(sl.COUNTS))]
    assert ((sl.features(more, league) - sl.features(s, league)) @ worth < 0).all()


def test_an_opponent_moves_no_average_player() -> None:
    league = skills(2)
    s = skills(2, three_rate=np.array([0.065, 0.13]))
    opponent = {k: np.full(2, 0.0 if k in sl.SHARES else 1.0) for k in sl.STATS}
    opponent["three_pct"] = np.full(2, -0.02)
    prior = np.r_[np.ones(3), np.zeros(len(sl.COUNTS))]
    got = sl.faced(s, league, opponent, sl.features(s, league), prior)
    assert got[0] == pytest.approx(0)
    assert got[1] == pytest.approx(-0.02 * 300 * 0.065)


def test_the_head_uses_earlier_weeks_only() -> None:
    rng = np.random.default_rng(4)
    x = np.column_stack([rng.normal(size=400), np.ones(400), rng.normal(size=400)])
    y = x @ np.array([2.0, 1.0, 0.0])
    week = np.arange(400) // 20
    got = sl.head(x, y, week, 10, 1, 1e-3)
    assert np.isnan(got[week < 10]).all()
    assert got[week >= 10] == pytest.approx(y[week >= 10], abs=1e-3)
    other = np.where(week > 12, 99.0, y)
    assert (sl.head(x, other, week, 10, 1, 1e-3)[(week >= 10) & (week <= 13)]
            == got[(week >= 10) & (week <= 13)]).all()  # fmt: skip
