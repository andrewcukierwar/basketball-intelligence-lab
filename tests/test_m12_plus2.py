import dataclasses
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import duckdb
import numpy as np
import pytest

from bil.evaluation.m12_plus2 import export_ratings
from bil.models.bpm import spec
from bil.models.plus2 import arc, bpm, darko, ei, epm, lebron, openrapm, pipm, pulse, xpm
from bil.models.plus2.data import (
    CONTEXT,
    HUSTLE,
    Players,
    Possessions,
    calendar_origins,
    one_season,
    season_of_game,
    season_over,
)
from bil.models.plus2.luck import Shots
from bil.models.plus2.solver import (
    DecayedTotals,
    Normal,
    TableRatings,
    design,
    lineup_sum,
    weight_evidence,
)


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
        row=np.arange(n),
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


def test_several_responses_match_separate_solves() -> None:
    poss = _panel()
    y = np.column_stack([poss.y, poss.y * 0.5 + 3.0])
    ones, extra = np.ones(poss.y.size), np.ones((poss.y.size, 1))
    prior, penalty = np.linspace(-1, 1, 28), np.full(28, 40.0)
    both = Normal(poss, y, ones, extra, 60.0)
    both.advance(738050)
    theta, level, _ = both.solve(prior, penalty, np.array([1.0]))
    for j in range(2):
        one = Normal(poss, y[:, j], ones, extra, 60.0)
        one.advance(738050)
        a, b, _ = one.solve(prior, penalty, np.array([1.0]))
        np.testing.assert_allclose(theta[:, j], a, atol=1e-9)
        np.testing.assert_allclose(level[:, j], b, atol=1e-9)


def test_window_holds_only_rows_between_the_two_origins() -> None:
    poss = _panel()
    ones, extra = np.ones(poss.y.size), np.ones((poss.y.size, 1))
    now, before = (Normal(poss, poss.y, ones, extra, None) for _ in range(2))
    now.advance(738040)
    before.advance(738020)
    lo, hi = poss.rows(738020, 738040)
    assert now.minus(before).gram[-1, -1] == pytest.approx(hi - lo)
    decayed = Normal(poss, poss.y, ones, extra, 30.0)
    with pytest.raises(ValueError, match="undecayed"):
        decayed.minus(before)


def test_one_season_keeps_lineups_aligned() -> None:
    poss = _panel()
    season = np.where(np.arange(poss.y.size) < 150, 2020, 2021)
    poss = dataclasses.replace(poss, season=season)
    small, columns = one_season(poss, 2021)
    o, d = np.arange(14.0), np.arange(14.0)[::-1] * 2
    np.testing.assert_allclose(
        lineup_sum(small, 0, small.y.size, o[columns], d[columns]),
        lineup_sum(poss, 150, poss.y.size, o, d),
    )


def test_rates_are_zero_for_the_league_line_and_for_no_minutes() -> None:
    rng = np.random.default_rng(1)
    league = np.r_[40, 12, 18, 80, 35, 23, rng.uniform(5, 40, 7), 2400, 50, 1000, 100].astype(float)
    counts = np.vstack([np.zeros(17), league * 0.01])
    out = xpm.rates(counts, league)
    assert out.shape == (2, 20)
    np.testing.assert_allclose(out, 0.0, atol=1e-9)


def test_box_map_learns_a_product_only_with_squares() -> None:
    rng = np.random.default_rng(2)
    x = rng.normal(size=(1500, xpm.CORE + 3))
    y = 2.0 * x[:, 0] * x[:, 1]
    w = np.ones(y.size)
    linear = xpm.fit_box(x, y, w, 1.0, None)(x)
    square = xpm.fit_box(x, y, w, 1.0, 1.0)(x)
    assert np.corrcoef(linear, y)[0, 1] < 0.3
    assert np.corrcoef(square, y)[0, 1] > 0.95


def test_2019_20_totals_are_not_read_during_the_bubble() -> None:
    assert date.fromordinal(season_over(2018)) == date(2019, 8, 1)
    assert season_over(2019) > date(2020, 10, 11).toordinal()
    assert season_over(2019) < date(2020, 12, 22).toordinal()
    players = SimpleNamespace(
        synergy={}, splits={}, index={7: 0}, hustle={(7, 2019): np.ones(len(HUSTLE))}
    )
    player, day, season, values = epm.season_rows(players)  # type: ignore[arg-type]
    totals = DecayedTotals(player, day, values, np.full(values.shape[1], 365.0), 1)
    assert season.tolist() == [2019]
    assert not totals.advance(date(2020, 10, 11).toordinal()).any()
    assert totals.advance(date(2020, 12, 22).toordinal()).any()


def test_calendar_blocks_cover_each_possession_once_across_a_break() -> None:
    poss = _panel()
    day = np.where(np.arange(poss.y.size) < 200, poss.day, poss.day + 140)
    poss = dataclasses.replace(poss, day=day)
    counts = np.zeros(poss.y.size)
    for _, origin in calendar_origins(poss, [2021], 7):
        lo, hi = poss.rows(origin, origin + 7)
        assert hi > lo
        counts[lo:hi] += 1
    np.testing.assert_array_equal(counts, 1)


def test_variances_and_covariance_match_a_dense_inverse() -> None:
    poss = _panel()
    extra = np.ones((poss.y.size, 1))
    normal = Normal(poss, poss.y, np.ones(poss.y.size), extra, None)
    normal.advance(738060)
    _, _, spread = normal.solve(np.zeros(28), np.full(28, 5.0), np.array([1.0]), variance=True)
    x = design(poss, 0, poss.y.size, extra).toarray()
    inverse = np.linalg.inv(x.T @ x + np.diag(np.r_[np.full(28, 5.0), 1.0]))
    i = np.arange(14)
    expected = [inverse[i, i], inverse[i + 14, i + 14], inverse[i, i + 14]]
    assert spread is not None
    np.testing.assert_allclose(spread, expected, atol=1e-10)


def test_exported_ratings_keep_the_cold_value(tmp_path: Path) -> None:
    day = date(2022, 1, 5)
    one = np.array([1.0])
    table = TableRatings(
        "t", {day.toordinal(): (np.array([7]), one, 2 * one)}, {day.toordinal(): (-1.5, -1.0)}
    )
    export_ratings(tmp_path / "r.parquet", table, [(2021, day)])
    with duckdb.connect() as db:
        rows = db.execute(
            "SELECT player, o, d FROM read_parquet(?) ORDER BY player",
            [str(tmp_path / "r.parquet")],
        ).fetchall()
    assert rows == [(0, -1.5, -1.0), (7, 1.0, 2.0)]


def _darko_games(rows: list[tuple[int, int, float]]) -> darko.Games:
    player, day, value = (np.array(v) for v in zip(*rows, strict=True))
    n = len(rows)
    return darko.Games(
        player, day, np.full(n, 2021), np.repeat(value[:, None], darko.K, 1).astype(float),
        np.ones((n, darko.K)), np.full(n, 30.0), np.zeros(n), np.zeros(n),
    )  # fmt: skip


def _dynamics(**changes: float) -> darko.Dynamics:
    base = {"noise": 4.0, "daily": 0.01, "offseason": 0.5, "revert": 0.2, "start": 1.0,
            "absence": 0.0, "role": 0.0}  # fmt: skip
    return darko.Dynamics(**{k: np.full(darko.K, v) for k, v in {**base, **changes}.items()})


def test_filter_matches_the_scalar_kalman_recursion_and_is_day_strict() -> None:
    start = date(2021, 11, 1).toordinal()
    games = _darko_games([(0, start, 3.0), (0, start + 4, -1.0), (0, start + 90, 2.0)])
    state = darko.Filter(games, _dynamics(), np.zeros((1, darko.K)), np.zeros(1), None)
    mean, var = 0.0, 1.0
    gain = var / (var + 4.0)
    mean, var = mean + gain * 3.0, (1 - gain) * var
    got = state.skills(start + 4)  # the second game is that day and must not count
    assert got[0][0, 0] == pytest.approx(mean)
    assert got[1][0, 0] == pytest.approx(var + 0.04)
    var += 0.04
    gain = var / (var + 4.0)
    mean, var = mean + gain * (-1.0 - mean), (1 - gain) * var
    got = state.skills(start + 90)  # more than sixty idle days: revert and widen
    assert got[0][0, 0] == pytest.approx(0.8 * mean)
    assert got[1][0, 0] == pytest.approx(0.64 * var + 0.6 + 0.5)


def test_role_shock_makes_the_filter_react_faster() -> None:
    start = date(2021, 11, 1).toordinal()
    games = _darko_games([(0, start, 0.0), (0, start + 2, 5.0)])
    games.role[1] = 1.0
    out = []
    for role in (0.0, 2.0):
        born = np.zeros(1)
        state = darko.Filter(games, _dynamics(role=role), np.zeros((1, darko.K)), born, None)
        out.append(state.skills(start + 3)[0][0, 0])
    assert out[1] > out[0] > 0


def test_age_weights_sum_to_one_and_interpolate() -> None:
    weights = darko._knots(np.array([18.0, 20.5, 38.0, 45.0]))
    np.testing.assert_allclose(weights.sum(axis=1), 1.0)
    assert weights[1, 0] == pytest.approx(0.5)
    assert weights[3, -1] == 1.0


def test_scaled_ridge_matches_direct_solutions_for_free_and_held_scales() -> None:
    poss = _panel()
    rng = np.random.default_rng(5)
    y = np.column_stack([poss.y, poss.y + rng.normal(0, 20, poss.y.size)])
    extra = np.ones((poss.y.size, 1))
    normal = Normal(poss, y, np.ones(poss.y.size), extra, None)
    normal.advance(738060)
    prior = np.zeros((28, 2))
    prior[:14, 0], prior[14:, 1] = rng.normal(0, 3, 14), rng.normal(0, 3, 14)
    penalty, fixed = np.full(28, 30.0), np.array([0.5])
    ridge = openrapm.ScaledRidge(normal, prior, penalty, fixed)
    x = design(poss, 0, poss.y.size, extra).toarray()
    wide = np.column_stack([x, x[:, :28] @ prior])
    system = wide.T @ wide + np.diag(np.r_[penalty, fixed, 1e-6, 1e-6])
    direct = np.linalg.solve(system, wide.T @ y)
    scale = ridge.free_scale()
    np.testing.assert_allclose(scale, direct[29:], rtol=1e-6)
    # with free scales each response's fit is its own joint ridge solution
    theta, _ = ridge.ratings(scale)
    np.testing.assert_allclose(theta, direct[:28] + prior @ direct[29:], atol=1e-5)
    held = np.array([[0.7, 0.4], [1.2, 0.9]])
    theta, level = ridge.ratings(held)
    for k in (0, 1):
        expected, base, _ = normal.solve(prior @ held[:, k], penalty, fixed)
        np.testing.assert_allclose(theta[:, k], expected[:, k], atol=1e-8)
        np.testing.assert_allclose(level[:, k], base[:, k], atol=1e-8)


def test_openrapm_folds_do_not_move_when_players_are_added() -> None:
    ids = np.arange(200, 260)
    before = openrapm.folds(ids)
    after = openrapm.folds(np.r_[np.arange(100), ids, np.arange(900, 950)])
    np.testing.assert_array_equal(before, after[:, 100:160])
    assert set(before.ravel().tolist()) == set(range(openrapm.FOLDS))


def test_openrapm_part_season_tracking_stops_at_the_cut() -> None:
    rows = SimpleNamespace(
        player=np.zeros(2, int), season=np.full(2, 2016), day=np.array([10, 20]),
        values=np.array([[60_000.0], [60_000.0]]),
    )  # fmt: skip
    seen: list[float] = []
    tracking = openrapm.Tracking.__new__(openrapm.Tracking)
    tracking.players, tracking.size = SimpleNamespace(track=rows, matchup=rows), 1
    tracking.who, tracking.season = np.zeros(0, int), np.zeros(0, int)
    tracking.values = np.zeros((0, 1))
    tracking.join = lambda a, b, c: seen.append(float(a[0, 0]))  # type: ignore[method-assign]
    tracking.line(2016, 2017)
    tracking.line(2016, 2017, 15)
    assert seen == [120_000.0, 60_000.0]


def test_height_is_missing_before_the_roster_that_lists_it() -> None:
    players = Players.__new__(Players)
    players.height, players.height_season = np.array([78.0, 80.0]), np.array([2015, 2019])
    np.testing.assert_array_equal(players.height_at(2018), [78.0, np.nan])
    np.testing.assert_array_equal(players.height_at(np.array([2014, 2019])), [np.nan, 80.0])


@pytest.mark.parametrize("taper", [False, True])
def test_window_gram_matches_direct_weights(taper: bool) -> None:
    poss = _panel()
    extra = np.column_stack([np.ones(poss.y.size), poss.context[:, 0]])
    rows = ei.WindowRidge(poss, extra, ei.Window(20, taper))
    rows.at(738030)
    day = 738045
    gram, moment = rows.at(day)
    x = design(poss, 0, poss.y.size, extra).toarray()
    age = day - poss.day
    w = np.where((age >= 1) & (age <= 20), 1.0 - age / 20 if taper else 1.0, 0.0)
    np.testing.assert_allclose(gram, x.T @ (x * w[:, None]), atol=1e-6)
    np.testing.assert_allclose(moment, x.T @ (w * poss.y), atol=1e-6)


def test_two_stage_removes_context_before_the_prior_offset_ridge() -> None:
    poss = _panel()
    extra = np.column_stack([np.ones(poss.y.size), poss.context[:, 0]])
    x = design(poss, 0, poss.y.size, extra).toarray()
    people, z = x[:, :28], x[:, 28:]
    prior, penalty, small = np.linspace(-2, 2, 28), np.full(28, 60.0), np.full(2, 1e-3)
    theta, context, spread = ei.two_stage(
        x.T @ x, x.T @ poss.y, 28, prior, penalty, small, variance=True
    )
    gamma = np.linalg.solve(z.T @ z + np.diag(small), z.T @ poss.y)
    left = poss.y - z @ gamma - people @ prior
    wide = np.column_stack([people, np.ones(poss.y.size)])
    inverse = np.linalg.inv(wide.T @ wide + np.diag(np.r_[penalty, 1e-3]))
    step = inverse @ wide.T @ left
    np.testing.assert_allclose(theta, prior + step[:28], atol=1e-7)
    np.testing.assert_allclose(context, gamma + [step[28], 0.0], atol=1e-7)
    i = np.arange(14)
    total = inverse[i, i] + inverse[i + 14, i + 14] + 2 * inverse[i, i + 14]
    np.testing.assert_allclose(spread, total, atol=1e-9)


def test_pulse_update_matches_the_dense_posterior_and_likelihood() -> None:
    rng = np.random.default_rng(5)
    x = rng.integers(-1, 2, (40, 6)).astype(float)
    root = rng.normal(size=(9, 9))
    cov = root @ root.T + np.eye(9)
    mean, z, noise = rng.normal(size=9), rng.normal(size=40) * 5, 30.0
    at = np.array([0, 2, 3, 5, 6, 8])
    full = np.zeros((40, 9))
    full[:, at] = x
    new, down, part = pulse.update(mean, cov.copy(), at, x.T @ x / noise, x.T @ z / noise)
    precision = np.linalg.inv(cov) + full.T @ full / noise
    direct = np.linalg.solve(precision, np.linalg.solve(cov, mean) + full.T @ z / noise)
    np.testing.assert_allclose(new, direct)
    np.testing.assert_allclose(down, np.linalg.inv(precision))
    total = full @ cov @ full.T + noise * np.eye(40)
    gap = z - full @ mean
    dense = np.linalg.slogdet(total)[1] + gap @ np.linalg.solve(total, gap)
    np.testing.assert_allclose(40 * np.log(noise) + gap @ gap / noise + part, dense)


def _pulse_pipe(events: dict[int, tuple[np.ndarray, np.ndarray]]) -> pulse.Pipeline:
    pipe = pulse.Pipeline.__new__(pulse.Pipeline)
    pipe.n, pipe.events = 2, events
    pipe.days = {2016: [100, 101, 103], 2017: [400]}
    return pipe


def _pulse_days(
    last: float = 9.0,
) -> dict[int, tuple[np.ndarray, np.ndarray, np.ndarray, float, int]]:
    at, gram = np.array([0, 3]), np.array([[50.0, 50.0], [50.0, 50.0]])
    return {d: (at, gram, np.full(2, z), 5000.0, 50)
            for d, z in ((100, 200.0), (101, -90.0), (103, last), (400, 60.0))}  # fmt: skip


def test_pulse_filter_serves_only_earlier_days_and_leaves_unseen_players_alone() -> None:
    none = _pulse_pipe({})
    a = none.run(_pulse_days(), pulse.REPLICA, 2017, True)[1]
    b = none.run(_pulse_days(9999.0), pulse.REPLICA, 2017, True)[1]
    for day in (100, 101, 103):
        np.testing.assert_array_equal(a[day][0], b[day][0])
    assert not np.allclose(a[400][0], b[400][0])
    assert np.all(a[100][0] == 0.0)
    assert a[400][0][1, 0] == 0.0 and a[400][0][0, 1] == 0.0  # sides never on the floor
    assert a[101][1][0] < a[100][1][0]  # a day of data shrinks the uncertainty


def test_pulse_ratings_do_not_depend_on_who_returns_later() -> None:
    """Players 0 and 1 met in season one; only a later game decides if player 1 comes back."""
    d = dataclasses.replace(pulse.REPLICA, pull=0.1)
    pipe = _pulse_pipe({})
    pipe.days = {2016: [100], 2017: [400, 420, 440, 460]}
    gram = np.full((2, 2), 50.0)
    first = (np.arange(4), np.diag(np.full(4, 50.0)), np.array([90.0, 80.0, 70.0, 60.0]), 5e3, 50)
    alone = {k: (np.array([0, 2]), gram, np.full(2, 40.0), 5e3, 50) for k in (400, 420, 440, 460)}
    back = {**alone, 460: (np.array([1, 3]), gram, np.full(2, 40.0), 5e3, 50)}
    a = pipe.run({100: first, **alone}, d, 2017, True)[1]
    b = pipe.run({100: first, **back}, d, 2017, True)[1]
    for day in (400, 420, 440, 460):
        np.testing.assert_allclose(a[day][0], b[day][0], rtol=1e-12)
        np.testing.assert_allclose(a[day][1], b[day][1], rtol=1e-12)


def test_pulse_trade_reset_drops_the_deviation_after_the_day_is_served() -> None:
    event = {103: (np.array([0]), np.empty(0, dtype=int))}
    d = dataclasses.replace(pulse.REPLICA, trade_reset=1.0)
    quiet = {**_pulse_days(), 103: (np.array([1]), np.zeros((1, 1)), np.zeros(1), 0.0, 0)}
    kept = _pulse_pipe({}).run(quiet, d, 2017, True)[1]
    reset = _pulse_pipe(event).run(quiet, d, 2017, True)[1]
    np.testing.assert_array_equal(kept[103][0], reset[103][0])
    assert kept[400][0][0, 0] != 0.0
    assert reset[400][0][0, 0] == 0.0


def test_pulse_level_leans_on_last_season_until_thirty_days_have_passed() -> None:
    carry = [(100, 50.0, 10), (110, 90.0, 10), (120, 10.0, 10)]
    assert pulse.recent_level(300, 300, [], [], 4.0) == 4.0
    assert pulse.recent_level(300, 300, [], carry, 0.0) == pytest.approx(5.0)
    assert pulse.recent_level(315, 300, [(300, 20.0, 10)], carry, 0.0) == pytest.approx(4.0)
    assert pulse.recent_level(331, 300, [(300, 20.0, 10), (301, 70.0, 10)], carry, 0.0) == 7.0


def test_lebron_team_rule_uses_only_the_defences_earlier_days() -> None:
    poss = _panel(4)
    poss = dataclasses.replace(poss, day=np.array([1, 1, 2, 3]), y=np.array([300.0, 0.0, 0.0, 0.0]))
    row, made = np.array([0, 1, 2, 3]), np.array([True, False, False, False])
    shots = Shots(row, np.arange(4), np.ones(4, dtype=bool), made)
    first = 100.0 * 3.0 * 0.35
    got = lebron.team_rule(poss, shots)
    np.testing.assert_allclose(got[:2], [first, first])  # day one: the starting rate for both
    pad = lebron.THREE_PAD
    np.testing.assert_allclose(got[2], 300.0 * (1 + pad * 0.35) / (2 + pad))
    later = lebron.team_rule(poss, dataclasses.replace(shots, made=np.array([1, 0, 1, 1]) == 1))
    np.testing.assert_allclose(later[:2], got[:2])


def test_lebron_memberships_are_probabilities_and_thin_evidence_means_league_shares() -> None:
    rng = np.random.default_rng(2)
    x = np.r_[rng.normal(-5, 1, (50, 3)), rng.normal(5, 1, (150, 3))]
    roles = lebron.Roles.fit(x, np.ones(200), 2)
    p = roles.member(x, np.full(200, 1e9))
    np.testing.assert_allclose(p.sum(axis=1), 1.0)
    assert (p.max(axis=1) > 0.9).all()
    np.testing.assert_allclose(roles.member(x, np.zeros(200)), np.tile(roles.share, (200, 1)))


def test_lebron_unseen_player_gets_his_archetypes_average_line() -> None:
    counts = np.abs(np.random.default_rng(4).normal(50, 10, (6, 17)))
    counts[0] = 0.0
    member = np.tile([0.25, 0.75], (6, 1))
    means = lebron.role_means(member, counts)
    pads = np.full((2, len(lebron.RATES)), 10.0)
    line = lebron.per36(counts, member, means, pads, 70.0)
    two, three, free, fg2a, fg3a, fta, *_ = member[0] @ means
    np.testing.assert_allclose(line[0, 1], 70 * (2 * fg2a * two + 3 * fg3a * three + fta * free))


def test_lebron_level_uses_earlier_days_only() -> None:
    poss = dataclasses.replace(_panel(4), day=np.array([1, 1, 2, 2]))
    y = np.array([100.0, 120.0, 50.0, 70.0])
    np.testing.assert_allclose(lebron.less_recent_level(poss, y), [-10.0, 10.0, -60.0, -40.0])


def test_arc_solves_box_worth_and_lineup_residuals_together() -> None:
    rng = np.random.default_rng(6)
    x, c = rng.normal(size=(300, 8)), np.ones((300, 1))
    value = np.zeros((8, 2))
    value[:4, 0], value[4:, 1] = rng.normal(size=4), rng.normal(size=4)
    y = x @ (value @ [1.5, 2.5]) + 7.0 + rng.normal(size=300)
    full = np.column_stack([x, c])
    penalty, tie = np.full(8, 40.0), np.array([0.0, 3.0])
    theta, context, worth = arc.worth_solve(full.T @ full, full.T @ y, 8, value, penalty, tie, 0.5)
    z = np.column_stack([x, c, x @ value])
    direct = np.linalg.solve(z.T @ z + np.diag(np.r_[penalty, 0.5, tie]), z.T @ y)
    np.testing.assert_allclose(worth, direct[9:])
    np.testing.assert_allclose(context, direct[8:9])
    np.testing.assert_allclose(theta, value @ direct[9:] + direct[:8])


def _bpm_table() -> tuple[bpm.Pipeline, bpm.Season]:
    pipe = bpm.Pipeline.__new__(bpm.Pipeline)
    pipe.size, pipe.baseline = 6, 1.07
    pipe.counts = np.zeros((6, 14))
    pipe.published = bpm.published_weights()
    pipe.players = SimpleNamespace(
        height_at=lambda season: np.array([75.0, 79.0, 83.0, 74.0, 80.0, np.nan]),
        age=lambda day: np.full(6, 27.0),
    )
    rng = np.random.default_rng(9)
    values = np.column_stack(
        [rng.uniform(4, 30, 6), *rng.uniform(1, 6, (8, 6)), *rng.uniform(6, 20, (2, 6)),
         rng.uniform(15, 40, 6), rng.uniform(30, 80, 6), np.ones(6)]
    )  # fmt: skip
    six = np.arange(6)
    team = np.array([0, 0, 0, 1, 1, 1])
    points = np.bincount(team, weights=values[:, 0])
    poss = np.bincount(team, weights=values[:, 12]) / 5
    table = bpm.Season(six, np.full(6, 10), values, team, six, team, np.array([0, 1]),
                       np.array([1, 0]), np.array([10, 10]), points, poss, np.zeros(2),
                       np.array([5, 7]))  # fmt: skip
    return pipe, table


def test_bpm_terms_times_published_weights_equal_the_published_formula() -> None:
    pipe, table = _bpm_table()
    terms, total = pipe.box_terms(table, 11, 2020)
    got = terms[:, : bpm.PUBLISHED] @ pipe.published
    c = total[0]
    three = total[:3]
    tsa = lambda x: x[..., bpm.FGA] + 0.44 * x[..., bpm.FTA]  # noqa: E731
    rate = three[:, bpm.PTS].sum() / tsa(three).sum()
    per = {n: 100 * c[k] / c[bpm.POSS] for n, k in
           zip(("fg3m", "ast", "tov", "oreb", "dreb", "stl", "blk", "pf", "fga", "fta"),
               range(1, 11), strict=True)}  # fmt: skip
    per["adj_pts"] = 100 * (c[bpm.PTS] + tsa(c) * (pipe.baseline - rate)) / c[bpm.POSS]
    # recover position and role from the interpolated threes and shots
    position = 1 + 4 * terms[0, 3] / (terms[0, 2] + terms[0, 3])
    role = 1 + 4 * terms[0, 19] / (terms[0, 18] + terms[0, 19])
    offense = spec.raw_rating("obpm", per, position, role)
    np.testing.assert_allclose(got[0, 0], offense)
    np.testing.assert_allclose(got[0].sum(), spec.raw_rating("bpm", per, position, role))
    assert not pipe.box_terms(table, 10, 2020)[1].any()  # the day itself is not read


def test_bpm_team_adds_up_to_its_target() -> None:
    pipe, table = _bpm_table()
    terms, total = pipe.box_terms(table, 11, 2020)
    target = np.array([[3.0, 1.0], [-2.0, 0.5]])
    value, _ = pipe.rate(table, terms[:, : bpm.PUBLISHED], total, target, pipe.published)
    share = total[:, bpm.POSS] / np.bincount(table.team, weights=total[:, bpm.POSS])[table.team]
    for team in (0, 1):
        at = table.team == team
        np.testing.assert_allclose(5 * share[at] @ value[at], target[team])


def test_weight_evidence_matches_marginal_least_squares() -> None:
    rng = np.random.default_rng(12)
    poss = _panel(300)
    context = np.column_stack([np.ones(300), poss.context[:, 0]])
    one = Normal(poss, poss.y, np.ones(300), context, None)
    one.advance(740000)
    value, fixed = rng.normal(size=(28, 3)), rng.normal(size=28)
    precision, score = weight_evidence(one, value, fixed, 25.0)
    x = design(poss, 0, 300, np.zeros((300, 1))).toarray()[:, :28]
    # residuals have variance 1/25 per unit of noise; context is close to free
    cov = np.eye(300) + x @ x.T / 25.0 + context @ context.T / 1e-3
    left = np.linalg.solve(cov, x @ value)
    np.testing.assert_allclose(precision, (x @ value).T @ left, rtol=1e-5)
    np.testing.assert_allclose(score, left.T @ (poss.y - x @ fixed), rtol=1e-4, atol=1e-3)


def test_pipm_teammate_luck_leaves_the_players_own_shots_alone() -> None:
    # on court: team 100 FTA 70 FTM, own 40/36; season team 300 FTA 240 FTM, own the same 40/36
    adjusted = pipm.luck_points(
        pts=np.array([500.0]), on=np.array([[100.0, 70.0, 0.0, 0.0]]),
        own_on=np.array([[40.0, 36.0, 0.0, 0.0]]), own=np.array([[40.0, 36.0, 0.0, 0.0]]),
        season=np.array([[300.0, 240.0, 0.0, 0.0]]),
        last=np.array([0.76, 0.35]), pads=np.zeros(2), regress_threes=True,
    )  # fmt: skip
    teammates = 204.0 / 260.0
    np.testing.assert_allclose(adjusted, 500.0 + 60.0 * teammates - 34.0)


def test_pipm_split_possession_credits_the_shooter_by_share() -> None:
    # possession 0 is split between two lineups; player 1 plays the first 40%, player 7 both
    owner, share = np.array([0, 0, 1]), np.array([0.4, 0.6, 1.0])
    line = np.array([[1, 2, 3, 4, 7], [2, 3, 4, 5, 7], [1, 2, 3, 4, 5]])
    row, shooter = np.array([0, 0, 1, 1]), np.array([1, 7, 1, 7])
    got = pipm.shooter_share(owner, line, share, row, shooter)
    np.testing.assert_allclose(got, [0.4, 1.0, 1.0, 0.0])
    # his own free throw on 40% of a possession leaves nothing to adjust
    point = np.array([[1.0, 1.0, 0.0, 0.0]])
    adjusted = pipm.luck_points(
        pts=np.array([0.4]), on=0.4 * point, own_on=0.4 * point, own=point,
        season=np.array([[50.0, 30.0, 0.0, 0.0]]), last=np.array([0.76, 0.35]),
        pads=np.array([10.0, 10.0]), regress_threes=True,
    )  # fmt: skip
    np.testing.assert_allclose(adjusted, 0.4)


def test_lebron_padding_is_fitted_from_the_first_half_only() -> None:
    rng = np.random.default_rng(6)
    member = rng.dirichlet(np.ones(2), 30)
    early, late = (np.abs(rng.normal(50, 10, (30, 17))) for _ in range(2))
    seen: list[np.ndarray] = []
    real = lebron.role_means
    try:
        lebron.role_means = lambda m, c: seen.append(c) or real(m, c)  # type: ignore[assignment]
        lebron.fit_pads(member, early, late)
    finally:
        lebron.role_means = real
    np.testing.assert_array_equal(seen[0], early)


def test_pipm_worked_example_from_the_source() -> None:
    # Goldstein's 2016-17 Leonard example: 780 on-court teammate threes, 326 made; 1,533 in the season
    own = np.zeros((1, 4))
    adjusted = pipm.luck_points(
        pts=np.array([5550.0]), on=np.array([[0.0, 0.0, 780.0, 326.0]]), own_on=own, own=own,
        season=np.array([[1.0, 0.76, 1533.0, 0.395 * 1533]]), last=np.array([0.76, 0.35]),
        pads=np.zeros(2), regress_threes=True,
    )  # fmt: skip
    assert adjusted[0] - 5550.0 == pytest.approx(-35.1, abs=0.6)
