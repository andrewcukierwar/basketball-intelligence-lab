import numpy as np
import pytest

from bil.models import epm_daily as ed

WIDE = ed.CONTEXT + ed.SEASONS


def games(seed: int = 0) -> ed.Games:
    rng = np.random.default_rng(seed)
    player = np.repeat([3, 7, 9], [40, 1, 400])
    day = np.concatenate([np.sort(rng.choice(6000, n, replace=False)) for n in (40, 1, 400)])
    return ed.Games(player, day, rng.uniform(5, 90, len(player)))


@pytest.mark.parametrize("days", [False, True])
def test_running_sums_match_the_definition(days: bool) -> None:
    g = games()
    x = np.random.default_rng(1).normal(size=(len(g.key), 2))
    # A short half-life makes the long career span several stretches
    got = g.running(x, 9.0, days)
    for row in (0, 39, 40, 41, 200, 440):
        a = g.first[np.searchsorted(g.first, row, side="right") - 1]
        since = [
            g.day[row] - g.day[i] if days else g.poss[i + 1 : row + 1].sum()
            for i in range(a, row + 1)
        ]
        want = (2.0 ** (-np.array(since) / 9.0)) @ x[a : row + 1]
        np.testing.assert_allclose(got[row], want, rtol=1e-9)


def test_a_date_sees_only_games_before_it() -> None:
    g = games()
    at = g.last(np.array([3, 7, 9, 5]), int(g.day[0]))
    assert at[0] == -1 and at[3] == -1
    assert g.last(np.array([3]), int(g.day[0]) + 1)[0] == 0
    assert (ed.taken(np.ones((len(g.key), 2)), np.array([-1, 2])) == [[0, 0], [1, 1]]).all()


def test_games_must_be_sorted() -> None:
    with pytest.raises(ValueError, match="sorted"):
        ed.Games(np.array([1, 1]), np.array([5, 5]), np.ones(2))


def possessions(n: int = 900, players: int = 14, seed: int = 2):  # type: ignore[no-untyped-def]
    rng = np.random.default_rng(seed)
    day = np.sort(rng.integers(100, 130, n))
    lineup = np.sort(np.r_[np.arange(n), rng.choice(n, 60, replace=False)])
    share = 1.0 / np.bincount(lineup)[lineup]
    seats = np.array([rng.permutation(players)[:10] for _ in lineup])
    seats[:, 5:] += players
    return day, rng.normal(size=(n, ed.CONTEXT)), rng.normal(size=(n, 2)), lineup, share, seats


def test_walk_matches_the_direct_equations() -> None:
    players, half, summer = 14, 40.0, 5.0
    old, new = possessions(), possessions(seed=5)
    shift = 200
    seasons = {
        2020: ed.day_pieces(*old),
        2021: ed.day_pieces(new[0] + shift, *new[1:]),
    }
    dates = [310, 318, 331]
    who, steps = ed.walk(seasons, dates, 2021, players, half, summer)
    assert len(who) == players
    for t, g, right in steps:
        want_g, want_r = np.zeros_like(g), np.zeros_like(right)
        for back, (day, ctx, y, lineup, share, seats) in ((1, old), (0, new)):
            day = day + (0 if back else shift)
            x = np.zeros((len(day), WIDE + 2 * players))
            x[:, : ed.CONTEXT] = ctx
            x[:, ed.CONTEXT + back] = 1
            for r in range(len(lineup)):
                x[lineup[r], WIDE + seats[r, :5]] += share[r]
                x[lineup[r], WIDE + seats[r, 5:]] -= share[r]
            w = np.where(day < t, 2.0 ** (-(t - day - back * summer) / half), 0)
            want_g += (x * w[:, None]).T @ x
            want_r += (x * w[:, None]).T @ y
        np.testing.assert_allclose(g, want_g, atol=1e-8)
        np.testing.assert_allclose(right, want_r, atol=1e-8)


def equations():  # type: ignore[no-untyped-def]
    _, steps = ed.walk({2021: ed.day_pieces(*possessions())}, [140], 2021, 14, 100.0, 0.0)
    _, g, right = next(steps)
    return g, right


def test_pulls_reproduce_the_ratings() -> None:
    g, right = equations()
    prior = np.random.default_rng(3).normal(size=(14, 2))
    pull = (0.3, 0.5)
    whole = ed.ratings(g, right, prior, pull)
    seen = np.array([1, 4, 11])
    share, data = ed.pulls(g, right, seen, pull)
    got = share @ np.r_[prior[:, 0], prior[:, 1]] + data
    np.testing.assert_allclose(got, np.r_[whole[seen, 0], whole[seen, 1]], atol=1e-9)


def test_players_nobody_has_seen_hold_their_prior() -> None:
    size = WIDE + 6
    prior = np.arange(6.0).reshape(3, 2)
    g = np.zeros((size, size))
    g[ed.CONTEXT, ed.CONTEXT] = 100  # others' possessions
    np.testing.assert_allclose(ed.ratings(g, np.zeros((size, 2)), prior, (0.3, 0.5)), prior)
    g[:] = 0  # nor anybody else
    np.testing.assert_allclose(ed.ratings(g, np.zeros((size, 2)), prior, (0.3, 0.5)), prior)


def test_the_pull_grows_with_all_possessions() -> None:
    g, right = equations()
    prior = np.random.default_rng(3).normal(size=(14, 2))
    once = ed.ratings(g, right, prior, (0.3, 0.5))
    # Twice the possessions with the same results say the same
    np.testing.assert_allclose(ed.ratings(2 * g, 2 * right, prior, (0.3, 0.5)), once, atol=1e-4)
    assert ed.penalty(g, (0.3, 0.5))[WIDE] == pytest.approx(0.3 * g[ed.CONTEXT, ed.CONTEXT])


def test_the_priors_weights_are_recovered_from_ratings() -> None:
    g, right = equations()
    rng = np.random.default_rng(4)
    pull = (0.3, 0.5)
    share, _ = ed.pulls(g, right, np.arange(14), pull)
    a, b = np.array([1.0, -2.0, 0.5]), np.array([0.3, 0.8, -1.0])
    parts = []
    for _ in range(6):  # six dates' skills on the same possessions
        x = rng.normal(size=(14, 3))
        rated = ed.ratings(g, right, np.column_stack([x @ a, x @ b]), pull)
        data = rated.T.ravel() - share @ np.r_[x @ a, x @ b]
        o, d = slice(0, 14), slice(14, 28)
        parts.append(
            (share[o, o] @ x, share[o, d] @ x, rated[:, 0] - data[o],
             share[d, d] @ x, share[d, o] @ x, rated[:, 1] - data[d])
        )  # fmt: skip
    c = [np.concatenate([p[i] for p in parts]) for i in range(6)]
    sides, one = (ed.Side(c[0], c[1], c[2]), ed.Side(c[3], c[4], c[5])), np.ones(len(c[2]))
    offense, defense = (ed.equations(s, one) for s in sides)
    small = (np.full(3, 1e-9), np.full(3, 1e-9))
    got = ed.fit_prior(offense, defense, small, rounds=60)
    np.testing.assert_allclose(got[0], a, atol=1e-3)
    np.testing.assert_allclose(got[1], b, atol=1e-3)


def test_equations_of_separate_rows_add_up() -> None:
    rng = np.random.default_rng(5)
    x, z, y, w = rng.normal(size=(9, 3)), rng.normal(size=(9, 2)), rng.normal(size=9), np.arange(9.0)  # fmt: skip
    first, rest, every = (ed.equations(ed.Side(x[k], z[k], y[k]), w[k])
                          for k in (slice(0, 4), slice(4, 9), slice(0, 9)))  # fmt: skip
    np.testing.assert_allclose((first + rest).own, every.own)
    np.testing.assert_allclose((every - rest).cross, first.cross)
    assert (first + rest).weight == w.sum()


def test_padding_draws_to_the_league() -> None:
    got = ed.padded(
        np.array([[0.0], [50.0]]), np.array([[0.0], [100.0]]), np.array([0.3]), np.array([100.0])
    )
    np.testing.assert_allclose(got[:, 0], [0.0, 0.1])


def test_steps_pair_each_player_with_the_date_before() -> None:
    day = np.array([1.0, 1, 1, 2, 2, 8, 8, 9, 9])
    player = np.array([7.0, 5, 6, 5, 9, 5, 7, 7, 5])
    now, before = ed.steps(player, day)
    assert now.tolist() == [3, 4, 7, 8]
    assert before.tolist() == [1, -1, 6, 5]
    with pytest.raises(ValueError, match="pairs"):
        ed.steps(player[:3], day[:3])


def test_what_the_common_weights_leave_can_be_fitted_after_them() -> None:
    rng = np.random.default_rng(3)
    own, other = rng.normal(size=(50, 2)), rng.normal(size=(50, 2))
    a, b = np.array([1.0, 2.0]), np.array([0.5, 0.0])
    e = ed.equations(ed.Side(own, other, own @ a + other @ b), np.ones(50))
    np.testing.assert_allclose(e.after(a, b).left, 0, atol=1e-9)
    np.testing.assert_allclose((e * 2.0).own, 2 * e.own)
    assert (e * 2.0).weight == 100
