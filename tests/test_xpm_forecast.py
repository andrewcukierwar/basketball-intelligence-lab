"""Tests for xPM zero-centering and the team-game forecast layer (#354). Synthetic data only."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import numpy as np
import pytest
from test_xpm_stack import synthetic_world

import bil.models.xpm.forecast as fc
import bil.models.xpm.stack_build as sb
import bil.models.xpm.stack_data as sd
from bil.evaluation.m11_ratings import canonical_parquet, checked_snapshot
from bil.models.xpm.features import COL, SUMS

# --- centering --------------------------------------------------------------------------------


def test_zero_centering_invariant_holds_for_any_weights() -> None:
    rng = np.random.default_rng(0)
    comps = rng.normal(2.0, 3.0, (40, 4, 2))
    omega = rng.uniform(0, 500, (40, 2))
    omega[:5] = 0.0  # players with no possessions still get a rating
    centered = fc.center(comps, omega)
    for vec in (rng.uniform(0, 1, 8), np.array([0.3, 0, 0.7, 0.1, 0, 0.2, 0.5, 0.9])):
        o, d = fc.ratings(centered, vec)
        assert (omega[:, 0] * o).sum() / omega[:, 0].sum() == pytest.approx(0.0, abs=1e-9)
        assert (omega[:, 1] * d).sum() / omega[:, 1].sum() == pytest.approx(0.0, abs=1e-9)
        total = o + d
        weighted = (omega[:, 0] * o + omega[:, 1] * d).sum()
        assert weighted == pytest.approx(0.0, abs=1e-6)
        np.testing.assert_allclose(total, o + d)


def test_centering_weights_fall_back_to_last_season_then_equal() -> None:
    previous = np.array([[10.0, 20.0], [30.0, 0.0], [0.0, 0.0]])
    now = np.zeros((3, 2))
    np.testing.assert_array_equal(fc.centering_weights(now, previous)[:, 0], previous[:, 0])
    # defense: previous season has weight too
    np.testing.assert_array_equal(fc.centering_weights(now, previous)[:, 1], previous[:, 1])
    nothing = fc.centering_weights(now, None)
    np.testing.assert_array_equal(nothing, np.ones((3, 2)))
    current = np.array([[1.0, 0.0], [0.0, 0.0], [0.0, 0.0]])
    mixed = fc.centering_weights(current, previous)
    np.testing.assert_array_equal(mixed[:, 0], current[:, 0])  # offense has current weight
    np.testing.assert_array_equal(mixed[:, 1], previous[:, 1])  # defense falls back


# --- exact arithmetic -------------------------------------------------------------------------


def test_replacement_fill_applies_to_unrated_projected_minutes() -> None:
    ids = np.array([1, 2, 3], dtype=np.int64)
    comps = np.zeros((2, 1, 2))
    comps[:, 0, 0] = [4.0, 2.0]  # offense component
    comps[:, 0, 1] = [1.0, 3.0]  # defense component
    snap = fc.Snapshot(0, np.array([1, 2], dtype=np.int64), comps, np.zeros(2, dtype=np.int64))
    minutes = np.array([96.0, 96.0, 48.0])  # player 3 is unrated: 48 minutes at -2
    s, unrated = fc.team_sums(snap, ids, minutes, day=10)
    assert unrated == pytest.approx(1.0)
    assert s[0, 0] == pytest.approx((96 * 4 + 96 * 2) / 48)
    assert s[0, 1] == pytest.approx((96 * 1 + 96 * 3) / 48)
    vec = np.array([0.5, 2.0])  # O weight 0.5, D weight 2.0
    core = fc.core_rating(s, unrated, vec)
    expected = 0.5 * (96 * 4 + 96 * 2) / 48 + 2.0 * (96 * 1 + 96 * 3) / 48 + (-2.0) * 1.0
    assert core == pytest.approx(expected)
    assert fc.REPLACEMENT == -2.0


def test_snapshot_rows_dated_after_the_day_are_unrated() -> None:
    comps = np.ones((2, 1, 2))
    snap = fc.Snapshot(
        0, np.array([1, 2], dtype=np.int64), comps, np.array([0, 50], dtype=np.int64)
    )
    players = np.array([1, 2, 9], dtype=np.int64)
    found, _ = snap.lookup(players, 49)
    assert found.tolist() == [True, False, False]
    found, _ = snap.lookup(players, 50)
    assert found.tolist() == [True, True, False]


def test_b2b_and_overlap_arithmetic_is_exact() -> None:
    assert fc.B2B_X2 == -1.70
    t_home = fc.team_rating(10.0, 0.8, 2.5, fc.B2B_X2, 1)
    assert t_home == pytest.approx(10.0 - 2.5 * 0.8 - 1.70)
    t_away = fc.team_rating(8.0, 0.2, 2.5, fc.B2B_X2, 0)
    assert t_away == pytest.approx(8.0 - 0.5)
    assert fc.game_signal(t_home, t_away, 100.0) == pytest.approx(t_home - t_away)
    assert fc.game_signal(t_home, t_away) == pytest.approx(
        fc.FROZEN_PACE / 100.0 * (t_home - t_away)
    )


def test_registered_variants_change_only_their_own_term() -> None:
    kw = {"core_home": 10.0, "core_away": 8.0, "pace": 100.0}
    sig = fc.forecast_variants(
        load=(0.8, 0.2),
        cos=(0.3, 0.1),
        b2b=(1, 0),
        gamma=2.5,
        gamma_cos=4.0,
        b_hat=-2.2,
        **kw,
    )
    assert sig["xpm"] == pytest.approx((10 - 2.5 * 0.8 - 1.70) - (8 - 2.5 * 0.2))
    assert sig["overlap-off"] == pytest.approx((10 - 1.70) - 8)
    assert sig["overlap-cos"] == pytest.approx((10 - 4.0 * 0.3 - 1.70) - (8 - 4.0 * 0.1))
    assert sig["b2b-refit"] == pytest.approx((10 - 2.5 * 0.8 - 2.2) - (8 - 2.5 * 0.2))
    assert sig["b2b-off"] == pytest.approx((10 - 2.5 * 0.8) - (8 - 2.5 * 0.2))
    # B2B on both or neither team cancels in the difference
    both = fc.forecast_variants(
        load=(0, 0), cos=(0, 0), b2b=(1, 1), gamma=0, gamma_cos=0, b_hat=-2.0, **kw
    )
    assert both["xpm"] == pytest.approx(2.0)


def test_load_penalty_is_exact_and_one_sided() -> None:
    minutes = np.array([120.0, 120.0])
    rates = np.array([[30.0, 10.0, 4.0, 8.0], [20.0, 2.0, 2.0, 4.0]])
    mu = np.array([20.0, 8.0, 4.0, 6.0])
    rho, unit = fc.load_excess(minutes, rates, mu)
    expected = (0.5 * rates[0] + 0.5 * rates[1]) / mu
    np.testing.assert_allclose(rho, expected)
    assert unit == pytest.approx(np.maximum(0.0, expected - 1.0).sum())
    # a roster below league load in every dimension is never rewarded
    _, none = fc.load_excess(minutes, rates * 0.1, mu)
    assert none == 0.0


def test_cosine_overlap_is_exact() -> None:
    z = np.array([[1.0, 0.0], [2.0, 0.0], [0.0, 3.0]])  # players 0 and 1 are parallel
    minutes = np.array([100.0, 80.0, 60.0])
    expected = 100 * 80 / 240**2 * 1.0 + 100 * 60 / 240**2 * 0.0 + 80 * 60 / 240**2 * 0.0
    assert fc.cos_overlap(minutes, z) == pytest.approx(expected)
    zero = np.zeros((2, 2))
    assert fc.cos_overlap(np.array([120.0, 120.0]), zero) == 0.0


def test_gamma_fit_recovers_the_true_value_and_clips_at_zero() -> None:
    rng = np.random.default_rng(2)
    n = 2000
    npos = rng.uniform(95, 105, n)
    home = rng.uniform(0, 1, n)
    away = rng.uniform(0, 1, n)
    resid = -3.0 * npos / 100.0 * (home - away) + rng.normal(0, 0.5, n)
    assert fc.fit_gamma(resid, npos, home, away) == pytest.approx(3.0, abs=0.1)
    wrong = 2.0 * npos / 100.0 * (home - away) + rng.normal(0, 0.5, n)
    assert fc.fit_gamma(wrong, npos, home, away) == 0.0
    assert fc.fit_gamma(wrong, npos, home, away, constrained=False) < 0.0


# --- adapter schema and as-of discipline --------------------------------------------------------


def test_ratings_conform_to_the_m11_adapter_schema(tmp_path: Path) -> None:
    ids = np.array([11, 12, 13], dtype=np.int64)
    comps = np.random.default_rng(4).normal(0, 1, (3, 2, 2))
    snap = fc.Snapshot(0, ids, comps, np.array([0, 0, date(2024, 1, 5).toordinal()]))
    sink = sb.RatingSink()
    vec = np.array([0.5, 0.2, 0.4, 0.1])
    for day in (date(2024, 1, 3), date(2024, 1, 4), date(2024, 1, 5)):
        sink.add(2023, day.toordinal(), snap, vec)
    path = tmp_path / "ratings.parquet"
    assert sink.write(path, "xpm", "abc123") == 2 + 2 + 3  # row 13 is dated 2024-01-05
    adapter = canonical_parquet("xpm", "abc123", path)
    snap_d = checked_snapshot(adapter, 2023, date(2024, 1, 4))
    assert snap_d.player_id.tolist() == [11, 12]
    assert snap_d.as_of_date == date(2024, 1, 4)
    o, d = fc.ratings(comps[:2], vec)
    np.testing.assert_allclose(snap_d.o_impact, o)
    np.testing.assert_allclose(snap_d.d_impact, d)
    np.testing.assert_allclose(snap_d.total_impact, o + d)
    last = checked_snapshot(adapter, 2023, date(2024, 1, 5))
    assert last.player_id.tolist() == [11, 12, 13]
    # fit_through precedes as_of_date by one day
    import duckdb

    bad = (
        duckdb.connect()
        .execute(
            f"SELECT count(*) FROM read_parquet('{path}') WHERE fit_through >= as_of_date "
            "OR clock_type <> 'pregame'"
        )
        .fetchone()
    )
    assert bad == (0,)
    with pytest.raises(ValueError, match="incompatible"):
        canonical_parquet("xpm", "other", path)


def test_cutoff_table_reads_exactly_its_own_cutoff() -> None:
    cutoff = np.array([5, 5, 7, 9, 9], dtype=np.int64)
    player = np.array([2, 1, 1, 3, 1], dtype=np.int64)
    values = np.arange(5, dtype=float)[:, None]
    table = sd.CutoffTable.build(cutoff, player, values)
    ids, vals = table.at(5) or (None, None)
    assert ids is not None and ids.tolist() == [1, 2]
    assert vals is not None and vals[:, 0].tolist() == [1.0, 0.0]
    assert table.at(6) is None
    latest = table.latest(8)
    assert latest is not None and latest[0] == 7
    assert table.latest(4) is None
    # appending a later cutoff leaves earlier reads unchanged
    more = sd.CutoffTable.build(np.r_[cutoff, 11], np.r_[player, 1], np.r_[values, [[9.0]]])
    a, b = table.at(9) or (None, None), more.at(9) or (None, None)
    assert a[0] is not None and b[0] is not None
    np.testing.assert_array_equal(a[0], b[0])
    assert sd.rating_cutoff(np.array([5, 7, 9]), 8) == 7
    assert sd.rating_cutoff(np.array([5, 7, 9]), 4) is None


def box_with_extra_games(extra: int) -> tuple[sb.RateBook, int]:
    """Two seasons of box lines; ``extra`` later games are appended to the current season."""
    world = synthetic_world()
    box = world["box"]
    n_extra = extra * 8
    day0 = int(box.day.max()) + 5
    rng = np.random.default_rng(7)
    values = np.zeros((n_extra, len(SUMS)))
    values[:, COL["minutes"]] = rng.uniform(5, 40, n_extra)
    values[:, COL["games"]] = 1.0
    values[:, COL["poss"]] = rng.uniform(10, 90, n_extra)
    values[:, COL["ast"]] = rng.integers(0, 10, n_extra)
    values[:, COL["fg2a"]] = rng.integers(0, 12, n_extra)
    bigger = type(box)(
        season=np.r_[box.season, np.full(n_extra, 2008)],
        day=np.r_[box.day, np.repeat(day0 + np.arange(extra), 8)],
        regular=np.r_[box.regular, np.ones(n_extra, dtype=bool)],
        player=np.r_[box.player, np.tile(np.arange(101, 109), extra)],
        team=np.r_[box.team, np.full(n_extra, "T1")],
        game=np.r_[box.game, np.repeat([f"0029999{i:03d}" for i in range(extra)], 8)],
        values=np.vstack([box.values, values]),
    )
    return sb.RateBook(bigger), day0


def test_rates_before_a_cutoff_ignore_later_games() -> None:
    base, day0 = box_with_extra_games(0)
    plus, _ = box_with_extra_games(6)
    cutoff = day0 - 2  # all of the extra games are later than this cutoff
    a_rates, a_mu, a_z = base.at(2008, cutoff)
    b_rates, b_mu, b_z = plus.at(2008, cutoff)
    keep = np.isin(plus.pids, base.pids)
    np.testing.assert_allclose(b_rates[keep], a_rates)
    np.testing.assert_allclose(b_mu, a_mu)
    np.testing.assert_allclose(b_z[keep], a_z)
    # and a cutoff after the extra games does see them
    after, _, _ = plus.at(2008, day0 + 10)
    assert not np.allclose(after[keep], a_rates)


def test_s_bar_uses_only_earlier_team_games() -> None:
    season = np.array([1, 1, 1, 1, 2, 2], dtype=np.int64)
    day = np.array([1, 2, 2, 3, 1, 2], dtype=np.int64)
    s_total = np.array([2.0, 4.0, 6.0, 8.0, 10.0, 20.0])
    bar = sb.s_bar(season, day, s_total, minimum=4)
    season_one = (2 + 4 + 6 + 8) / 8
    assert bar[0] == 0.0  # no earlier game and no earlier season: never the season's own mean
    assert bar[1] == pytest.approx(2.0 / 2)  # one earlier game, nothing before season 1
    assert bar[2] == pytest.approx(2.0 / 2)  # same date: the other day-2 game is not earlier
    assert bar[3] == pytest.approx((2.0 + 4.0 + 6.0) / 6)  # six earlier team-games
    assert bar[4] == pytest.approx(season_one)  # opener: last season's mean
    assert bar[5] == pytest.approx(season_one)  # two earlier team-games < minimum


def test_forecast_inputs_use_only_games_before_the_date() -> None:
    world = synthetic_world()
    games = world["games"]
    proj = world["proj"]
    snap = world["snap"]
    i = 12
    day = int(games.day[i])
    ids, mins = proj.get(2008, str(games.home[i]), day)
    s1, u1 = fc.team_sums(snap, ids, mins, day)
    # a projection built after deleting every box line on or after that date is identical
    box = world["box"]
    keep = box.day < day
    trimmed = type(box)(
        box.season[keep], box.day[keep], box.regular[keep], box.player[keep],
        box.team[keep], box.game[keep], box.values[keep],
    )  # fmt: skip
    ids2, mins2 = sd.Projections(sd.build_box_index(trimmed)).get(2008, str(games.home[i]), day)
    np.testing.assert_array_equal(ids, ids2)
    np.testing.assert_allclose(mins, mins2)
    s2, u2 = fc.team_sums(snap, ids2, mins2, day)
    np.testing.assert_allclose(s1, s2)
    assert u1 == u2


def test_daily_adapter_covers_every_calendar_day_with_carried_snapshots(tmp_path: Path) -> None:
    ids = np.array([1, 2], dtype=np.int64)
    comps = np.random.default_rng(1).normal(0, 1, (2, 2, 2))
    snap = fc.Snapshot(0, ids, comps, np.zeros(2, dtype=np.int64))
    opener, last = date(2024, 10, 22).toordinal(), date(2025, 4, 13).toordinal()
    cutoffs = np.arange(opener, opener + 169, dtype=np.int64)  # daily cutoffs stop early
    sink = sb.RatingSink()
    days = sb.output_days(opener, last)
    assert days[0] == opener and days[-1] == last and len(days) == last - opener + 1
    for d in days:
        c = sd.rating_cutoff(cutoffs, d)
        assert c is not None and c <= d  # as-of safe: never a later cutoff
        sink.add(2024, d, snap, np.array([0.5, 0.2, 0.4, 0.1]))
    path = tmp_path / "r.parquet"
    sink.write(path, "xpm", "h")
    adapter = canonical_parquet("xpm", "h", path)
    for d in (opener, date(2025, 4, 12).toordinal(), last):
        got = checked_snapshot(adapter, 2024, date.fromordinal(d))
        assert got.as_of_date == date.fromordinal(d)


def test_season_ahead_centering_is_zero_at_every_cutoff() -> None:
    ids = np.arange(1, 9, dtype=np.int64)
    rng = np.random.default_rng(3)
    comps = rng.normal(1.0, 2.0, (8, 2, 2))
    as_of = np.zeros(8, dtype=np.int64)
    weights_by_cutoff = {c: rng.uniform(0.0, 50.0, (8, 2)) for c in (10, 11, 40)}
    vec = np.array([0.7, 0.4, 0.5, 0.3])
    for c, omega in weights_by_cutoff.items():
        snap = fc.Snapshot(c, ids, fc.center(comps, omega), as_of)
        o, d = fc.ratings(snap.comps, vec)
        assert (omega[:, 0] * o).sum() / omega[:, 0].sum() == pytest.approx(0.0, abs=1e-9)
        assert (omega[:, 1] * d).sum() / omega[:, 1].sum() == pytest.approx(0.0, abs=1e-9)


def test_possession_counts_before_a_cutoff_ignore_later_rows() -> None:
    from bil.models.xpm.rapm import XpmRows

    rng = np.random.default_rng(5)

    def rows(n: int, start: int) -> XpmRows:
        day = start + np.sort(rng.integers(0, 50, n))
        off = np.vstack([rng.permutation(12)[:5] + 100 for _ in range(n)]).astype(np.int64)
        dfn = np.vstack([rng.permutation(12)[:5] + 100 for _ in range(n)]).astype(np.int64)
        return XpmRows(
            season=np.full(n, 2008, dtype=np.int64),
            playoff=np.zeros(n, dtype=bool),
            day=day.astype(np.int64),
            cell=np.zeros(n, dtype=np.int64),
            y={"y_raw": np.zeros(n)},
            controls={},
            offense=off,
            defense=dfn,
        )

    first = rows(200, 1000)
    later = rows(100, 1060)
    both = XpmRows(
        *(
            np.concatenate([getattr(first, f), getattr(later, f)])
            for f in ("season", "playoff", "day", "cell")
        ),
        {"y_raw": np.zeros(300)},
        {},
        np.vstack([first.offense, later.offense]),
        np.vstack([first.defense, later.defense]),
    )
    a, b = sd.PossessionCounts(first), sd.PossessionCounts(both)
    np.testing.assert_array_equal(a.before(2008, 1055), b.before(2008, 1055))
    assert not np.array_equal(a.before(2008, 1200), b.before(2008, 1200))


# --- #426: one league reference for the role-rate weights ---------------------------------------


def two_season_box(inactive_minutes: float, days: int) -> tuple[sb.RateBook, int]:
    """Four players in 2007 and 2008, and player 5 only in 2007 with ``inactive_minutes``."""
    from bil.models.xpm.features import BoxTable

    rows = []  # (season, day, player, minutes, poss, oreb)
    open07, open08 = date(2007, 10, 30).toordinal(), date(2008, 10, 28).toordinal()
    for k in range(60):
        for p in (1, 2, 3, 4):
            rows.append((2007, open07 + k, p, 30.0, 60.0, 1.0 + p))
    rows.append((2007, open07 + 61, 5, inactive_minutes, inactive_minutes * 2, inactive_minutes))
    for k in range(days):
        for p in (1, 2, 3, 4):
            rows.append((2008, open08 + k, p, 30.0, 60.0, 1.0 + p))
    n = len(rows)
    values = np.zeros((n, len(SUMS)))
    for i, (_, _, _, m, poss, oreb) in enumerate(rows):
        values[i, COL["minutes"]] = m
        values[i, COL["games"]] = 1.0
        values[i, COL["poss"]] = poss
        values[i, COL["oreb"]] = oreb
    box = BoxTable(
        season=np.array([r[0] for r in rows], dtype=np.int64),
        day=np.array([r[1] for r in rows], dtype=np.int64),
        regular=np.ones(n, dtype=bool),
        player=np.array([r[2] for r in rows], dtype=np.int64),
        team=np.full(n, "T1"),
        game=np.array([f"{r[0]}{r[1]}" for r in rows]),
        values=values,
    )
    return sb.RateBook(box), open08 + days


def test_inactive_prior_season_players_cannot_shift_the_live_league_mean() -> None:
    small, cutoff = two_season_box(100.0, days=40)  # 40 * 4 * 60 = 9,600 window possessions
    big, _ = two_season_box(5000.0, days=40)
    a_rates, a_mu, a_z = small.at(2008, cutoff)
    b_rates, b_mu, b_z = big.at(2008, cutoff)
    np.testing.assert_allclose(a_mu, b_mu)
    np.testing.assert_allclose(a_z[:4], b_z[:4])
    # the inactive player still carries his own previous-season rates
    assert not np.allclose(a_rates[4], b_rates[4])
    # before the window is live the reference is the previous season, which he is part of
    early_small, early = two_season_box(100.0, days=10)  # 2,400 window possessions
    early_big, _ = two_season_box(5000.0, days=10)
    assert not np.allclose(early_small.at(2008, early)[1], early_big.at(2008, early)[1])
