from datetime import date

import numpy as np
import pytest

from bil.models.plus2 import epm
from bil.models.plus2.data import CONTEXT, Possessions, season_of_game
from bil.models.plus2.solver import DecayedTotals, Normal, TableRatings, design, lineup_sum


def _panel(n: int = 400) -> Possessions:
    rng = np.random.default_rng(3)
    lineups = np.array([rng.permutation(14)[:10] for _ in range(n)])
    start = np.arange(n + 1)
    return Possessions(
        day=np.sort(rng.integers(738000, 738060, n)),
        season=np.full(n, 2021),
        playoff=np.zeros(n, dtype=bool),
        game=np.zeros(n, dtype=np.int64),
        context=rng.normal(size=(n, len(CONTEXT))),
        y=rng.normal(110, 100, n),
        y_luck=np.zeros(n),
        offense_team=np.zeros(n, dtype=np.int64),
        defense_team=np.ones(n, dtype=np.int64),
        start=start,
        share=np.ones(n),
        offense=lineups[:, :5],
        defense=lineups[:, 5:],
        players=np.arange(1, 15),
        teams=2,
    )


def test_season_comes_from_the_game_id_not_the_calendar() -> None:
    assert season_of_game("0041900406") == 2019  # played October 2020
    assert season_of_game("0029600001") == 1996


def test_solver_matches_direct_decayed_ridge_and_ignores_the_origin_day() -> None:
    poss = _panel()
    origin = 738040
    extra = np.ones((poss.y.size, 1))
    normal = Normal(poss, poss.y, np.ones(poss.y.size), extra, 30.0)
    normal.advance(738015)
    normal.advance(origin)
    prior = np.linspace(-2, 2, 28)
    penalty = np.full(28, 50.0)
    theta, level, _ = normal.solve(prior, penalty, np.array([1.0]), min_exposure=1e-9)
    used = poss.day < origin
    x = design(poss, 0, poss.y.size, extra).toarray()[used]
    w = 0.5 ** ((origin - poss.day[used]) / 30.0)
    ridge = np.r_[penalty, 1.0]
    direct = np.linalg.solve(
        x.T @ (x * w[:, None]) + np.diag(ridge),
        x.T @ (w * poss.y[used]) + np.r_[penalty * prior, 0.0],
    )
    np.testing.assert_allclose(np.r_[theta, level], direct, atol=1e-8)
    full = design(poss, 0, poss.y.size, extra).toarray()[:, :28] @ theta
    np.testing.assert_allclose(lineup_sum(poss, 0, poss.y.size, theta[:14], theta[14:]), full)


def test_unseen_players_keep_their_prior() -> None:
    poss = _panel()
    normal = Normal(poss, poss.y, np.ones(poss.y.size), np.ones((poss.y.size, 1)), None)
    normal.advance(int(poss.day[0]))  # nothing is earlier
    prior = np.arange(28.0)
    theta, _, _ = normal.solve(prior, np.full(28, 10.0), np.array([1.0]))
    np.testing.assert_array_equal(theta, prior)


def test_decayed_totals_exclude_the_day_itself() -> None:
    totals = DecayedTotals(
        np.array([0, 0]), np.array([10, 20]), np.array([[4.0], [100.0]]), np.array([10.0]), 1
    )
    assert totals.advance(20)[0, 0] == pytest.approx(2.0)
    assert totals.advance(30)[0, 0] == pytest.approx(1.0 + 50.0)


def test_table_ratings_serve_the_latest_earlier_origin_and_its_cold_value() -> None:
    day = date(2022, 1, 5).toordinal()
    ids = np.array([7])
    one, two = np.array([1.0]), np.array([2.0])
    table = TableRatings("t", {day: (ids, one, one), day + 9: (ids, two, two)}, {day: (-1.5, -1.0)})
    snap = table.snapshot(2021, date(2022, 1, 9))
    assert snap.o_impact[0] == 1.0
    assert snap.team().cold == pytest.approx(-2.5)
    with pytest.raises(ValueError, match="no origin"):
        table.snapshot(2021, date(2022, 1, 1))


def test_epm_box_line_uses_makes_and_misses() -> None:
    skill = np.r_[0.5, 0.4, 0.8, 0.10, 0.05, 0.05, np.zeros(7), 30.0][None]
    line = epm.box_line(skill)[0]
    np.testing.assert_allclose(line[:6], [5.0, 2.0, 4.0, 5.0, 3.0, 1.0])
    assert line[-1] == 30.0
