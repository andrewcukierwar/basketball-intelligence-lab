"""Daily updating and past-only weights for BIL xRAPM-Pure (#862)."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import date
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
from scipy import sparse  # type: ignore[import-untyped]
from test_bil_xrapm_pure import DAYS, MONDAY, PLAYERS, box, panel, same

from bil.evaluation import bil_xrapm_daily as daily
from bil.evaluation import bil_xrapm_daily_run as run
from bil.evaluation import bil_xrapm_pure_run as weekly
from bil.evaluation import m12_strength as st
from bil.evaluation.sub13_baseline import Forecast
from bil.models import bil_xrapm_pure as m
from bil.models import sub13_v8 as v8
from bil.models.sub13_v4 import _cho_solve_691

CUTOFFS = [(y, d) for y, days in DAYS.items() for d in days][1:]


def ratings(change_from: int | None = None) -> dict[int, m.Snapshot]:
    blocks = []
    for season, days in DAYS.items():
        z = panel(season, days, season)
        if change_from is not None:
            late = z["known_ord"] >= change_from
            z["y_pp100"] = np.where(late, 900.0, z["y_pp100"])
            z["context"][late] = 7.0
            z["seg_offense"][late[z["seg_possession"]], 0] = PLAYERS[-1]
        blocks += m.season_blocks(season, z, PLAYERS, m.daily)
    logs = box([d for days in DAYS.values() for d in days])
    if change_from is not None:
        values = logs.values.copy()
        values[logs.day >= change_from] *= 50
        logs = replace(logs, values=values)
    weeks = sorted({(b.season, b.week) for b in blocks}, key=lambda w: w[1])
    prior = m.stream_box_prior(blocks, m.stream_box_features(logs, PLAYERS, weeks, {}, {}))
    return m.filter_ratings(blocks, prior, PLAYERS, CUTOFFS, step=m.daily)


@pytest.mark.parametrize("day", [d for _, d in CUTOFFS])
def test_a_game_day_and_later_never_reach_that_days_ratings(day: int) -> None:
    plain, changed = ratings(), ratings(day)
    for _, c in CUTOFFS:
        assert same(plain[c], changed[c]) == (c <= day)


def test_daily_ratings_use_games_from_earlier_in_the_week() -> None:
    days = DAYS[2005]
    got = ratings()
    assert [got[d].evidence_day for d in days[1:]] == days[:-1]
    assert days[3] - days[2] < 7 and m.monday(days[3]) == m.monday(days[2])


def test_features_match_a_direct_sum_over_strictly_earlier_days() -> None:
    logs = box(DAYS[2005])
    day = DAYS[2005][2]  # has a game itself, and so does an earlier day
    got = m.box_features(logs, PLAYERS, [(2005, MONDAY + 1), (2005, day)], {}, {})[day]
    points = {}
    for life, scale in ((450.0, 1.0), (110.0, 0.5)):
        total = np.zeros((PLAYERS.size, 2))
        for who, when, values in zip(logs.player, logs.day, logs.values, strict=True):
            if when < day:
                total[who - PLAYERS[0]] += 0.5 ** ((day - when) / life) * values[[0, 2]]
        poss, pts = total.T
        used = poss > 150 * scale
        mean = 100 * pts[used].sum() / max(poss[used].sum(), 1e-9)
        points[life] = ((100 * pts + 350 * scale * mean) / (poss + 350 * scale) - mean) / 10
    np.testing.assert_allclose(got[:, 1], points[450.0], rtol=1e-5, atol=1e-6)
    np.testing.assert_allclose(got[:, 29], points[110.0] - points[450.0], rtol=1e-4, atol=1e-6)
    np.testing.assert_allclose(got[:, -1], 1 / (1 + 120 / 2500), rtol=1e-6)  # two earlier games


def test_a_box_score_waits_for_the_players_first_possession() -> None:
    events = [
        (2017, 10, 1, 7, ()),
        (2017, 12, 2, 7, ()),
        (2017, 12, 2, 8, ()),
        (2017, 11, 3, 9, ()),
    ]
    kept = daily.known_events(events, {7: 12, 9: 11})
    assert kept == [events[1], events[3]]
    # Player 8 first appears in a later season. Loading it must not change the past.
    assert daily.known_events(events, {7: 12, 9: 11, 8: 900}) == kept


def inputs(scale: float = 1.0) -> st.Inputs:
    """Four players; the last never plays. Two teams. Blocks close before cutoffs or after them."""
    rng = np.random.default_rng(1)
    n, t = 4, 4

    def block(size: int, day: int, by: float = 1.0) -> tuple[Any, ...]:
        a = rng.normal(size=(60, size))
        a[:, [size - n - 1, size - 1]] = 0.0
        h = [a.T @ rng.normal(size=60) * by for _ in range(3)]
        return (sparse.csr_matrix(a.T @ a * by), *h, day)

    priors = tuple((rng.normal(size=n), rng.normal(size=n)) for _ in range(3))
    weeks = tuple(st.Week(2020, c, (c,), np.arange(n), priors) for c in (1000, 1001, 1004))
    return st.Inputs(
        np.arange(5, 5 + n), ("A", "B"),
        tuple(((2019, w), block(9 + 2 * n, 800 + 7 * w)) for w in range(3)),
        tuple(((2020, d), block(9 + t + 2 * n, d + 1, scale if d >= 1001 else 1.0))
              for d in (1000, 1001, 1003, 1004)),
        ((2019, block(9 + 2 * n, 850)),), weeks, {}, {}, {},
    )  # fmt: skip


def test_the_fast_solve_equals_the_full_one_and_keeps_unplayed_priors() -> None:
    d = inputs()
    for (c, fast), (k, full) in zip(
        daily.solve_season(d, 2020), st._season(d, st.Settings(), 2020, _cho_solve_691), strict=True
    ):
        assert c == k
        for a, b in zip(fast, full, strict=True):
            np.testing.assert_allclose(a, b, atol=1e-10)


def test_possessions_on_or_after_a_day_leave_its_solve_alone() -> None:
    plain, changed = (daily.solve_season(inputs(s), 2020) for s in (1.0, 9.0))
    for (c, a), (_, b) in zip(plain, changed, strict=True):
        equal = all(np.array_equal(x, y) for x, y in zip(a, b, strict=True))
        assert equal == (c <= 1001)  # the changed blocks were played on day 1001 and later


def test_the_daily_loader_splits_v8s_weeks_by_day(tmp_path: Any, monkeypatch: Any) -> None:
    days = [MONDAY, MONDAY + 2, MONDAY + 7]
    regular = panel(2017, days, 5)
    late = panel(2017, [MONDAY + 170], 6, regular=False)
    size = len(regular["known_ord"])
    late["seg_possession"] = late["seg_possession"] + size
    z = {k: np.concatenate([regular[k], late[k]]) for k in regular}
    z |= {k: z[k].astype(str) for k in ("offense_team", "defense_team")}
    z["game_code"], z["possession_seq"] = z["known_ord"], np.arange(len(z["known_ord"])) % 60
    np.savez(tmp_path / "2017.npz", **z)
    entry = {"seasons": {"2017": {"file": "2017.npz", "sha256": ""}}}
    (tmp_path / "manifest.json").write_text(json.dumps(entry))
    monkeypatch.setattr(v8.v4, "_verify_sha256", lambda *_: None)
    ask = tmp_path, {}, [2017], [str(m.FIRST_TEAM_ID), str(m.FIRST_TEAM_ID + 1)]
    by_week, by_day = v8._load_panel_blocks_v8(*ask), daily._daily_blocks()(*ask)
    assert sorted(k for _, k in by_week[4]) == [days[0], days[2]]
    assert sorted(k for _, k in by_day[4]) == days
    assert [by_day[4][2017, k][-1] for k in days] == [k + 1 for k in days]  # known a day later
    whole, first, second = by_week[4][2017, days[0]], *(by_day[4][2017, k] for k in days[:2])
    assert abs(whole[0] - first[0] - second[0]).max() < 1e-9
    for k in (1, 2, 3):
        np.testing.assert_allclose(whole[k], first[k] + second[k], atol=1e-6)
    for a, b in zip(by_week[5][2017][:4], by_day[5][2017][:4], strict=True):  # playoffs
        assert abs(a - b).max() == 0


def games(n: int, seed: int = 0) -> list[Any]:
    rng = np.random.default_rng(seed)
    out = []
    for i in range(n):
        day = date.fromordinal(MONDAY + i // 10)
        out.append(
            SimpleNamespace(
                game_id=i, season=2021, day=day, week_monday_ord=m.monday(day.toordinal()),
                known_ord=day.toordinal() + 1, margin=float(rng.normal(0, 10)),
                netdiff_slots=float(rng.normal(0, 5)),
            )
        )  # fmt: skip
    return out


def made(values: np.ndarray) -> dict[int, Forecast]:
    return {i: Forecast(float(v), 0.5) for i, v in enumerate(values)}


def test_weights_are_the_shrunken_least_squares_share_of_earlier_weeks() -> None:
    g = games(490)
    rng = np.random.default_rng(3)
    y = np.array([x.margin for x in g])
    x, k = y + rng.normal(0, 4, y.size), y + rng.normal(0, 3, y.size)
    got = daily.past_weights(g, made(x), made(k))
    assert got[0] == got[139] == daily.NEUTRAL  # fewer than 200 games known
    past = slice(0, 410)  # the last week starts at game 420, and v10 counts a game a day later
    grid = np.linspace(0, 1, 100_001)
    a, b = (x - y)[past], (k - y)[past]
    loss = (a @ a) * (1 - grid) ** 2 + 2 * (a @ b) * grid * (1 - grid) + (b @ b) * grid**2
    want = (410 * grid[loss.argmin()] + daily.PRIOR_GAMES * 0.5) / (410 + daily.PRIOR_GAMES)
    assert got[489] == pytest.approx(want, abs=1e-5)
    x[410:] += 50  # this week and later cannot move this week's share
    assert daily.past_weights(g, made(x), made(k)) == got


def test_the_past_ends_at_the_weeks_first_game_day_not_its_monday() -> None:
    g = [x for x in games(490) if x.game_id < 420 or x.day.weekday() > 0]  # no Monday games
    assert g[420].day.weekday() == 1
    rng = np.random.default_rng(3)
    y = np.array([x.margin for x in g])
    x, k = y + rng.normal(0, 4, y.size), y + rng.normal(0, 3, y.size)

    def last() -> float:
        made_x, made_k = ({q.game_id: Forecast(float(v), 0.5) for q, v in zip(g, z, strict=True)}
                          for z in (x, k))  # fmt: skip
        return daily.past_weights(g, made_x, made_k)[g[-1].game_id]

    before = last()
    x[420:] += 50
    assert last() == before
    x[419] += 50  # Sunday counts, because the week opens on Tuesday
    assert last() != before


def test_equal_forecasts_get_the_neutral_weight() -> None:
    g = games(490)
    same_forecast = made(np.zeros(490))
    assert set(daily.past_weights(g, same_forecast, same_forecast).values()) == {daily.NEUTRAL}


def test_weights_stay_between_zero_and_one() -> None:
    g = games(9000)
    y = np.array([x.margin for x in g])
    rng = np.random.default_rng(4)
    good, bad = y + rng.normal(0, 1, y.size), y + rng.normal(0, 1, y.size)
    much_worse = good + 3 * (good - y)
    assert daily.past_weights(g, made(much_worse), made(good))[8999] == 1.0
    assert daily.past_weights(g, made(good), made(much_worse))[8999] == 0.0
    assert 0 < daily.past_weights(g, made(good), made(bad))[8999] < 1


def test_one_constant_share_gives_859s_blend(monkeypatch: pytest.MonkeyPatch) -> None:
    g = games(300)
    shared: Any = SimpleNamespace(pool=g, avail=g)
    rng = np.random.default_rng(5)
    arms = {k: {i: float(v) for i, v in enumerate(rng.normal(0, 5, 300))}
            for k in (*weekly.XRAPM, weekly.KALMAN)}  # fmt: skip
    a, b = ({i: tuple(rng.normal(size=4)) for i in range(300)} for _ in range(2))
    seen: list[Any] = []
    monkeypatch.setattr(weekly, "fit_head", lambda _, net, sides: seen.append((net, sides)))
    w = weekly.KALMAN_WEIGHT
    daily.weighted_forecast(shared, arms, a, b, {i: w for i in range(300)})  # type: ignore[arg-type]
    rest = {k: (1 - w) / 4 for k in weekly.XRAPM}
    weekly.forecast(shared, arms, {**rest, weekly.KALMAN: w}, m.blend(a, b, w))  # type: ignore[arg-type]
    (net, sides), (want, want_sides) = seen
    assert sides == want_sides
    np.testing.assert_allclose([net[i] for i in range(300)], [want[i] for i in range(300)])
    with pytest.raises(ValueError, match="different games"):
        daily.weighted_forecast(shared, arms, a, b, {0: w})  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("dev", "five", "want"),
    [
        ((13.0, 13.004, 13.0, 13.004), (13.0, 13.004, 13.0, 13.004), "daily"),
        ((13.0, 13.006, 13.0, 13.0), (13.0, 13.0, 13.0, 13.0), "weekly"),
        ((13.0, 13.0, 13.0, 13.0), (13.0, 13.0, 13.0, 12.99), "daily_weighted"),
        ((13.0, 13.0, 13.0, 13.01), (13.0, 13.0, 13.0, 12.99), "daily"),
        ((13.0, 13.1, 13.0, 13.0), (13.0, 13.0, 12.99, 13.0), "weekly_weighted"),
    ],
)
def test_selection(dev: tuple[float, ...], five: tuple[float, ...], want: str) -> None:
    def card(values: tuple[float, ...]) -> dict[str, Any]:
        names = (run.BASE, *run.ARMS)
        return {"arms": {k: {"margin_rmse": v} for k, v in zip(names, values, strict=True)}}

    assert run.select({"dev": {"dev": card(dev)}, "five_seasons": card(five)}) == want


@pytest.mark.parametrize(
    ("delta", "high", "loss", "want"),
    [
        (-0.02, -0.001, 0.0, (True, True)),
        (0.01, 0.03, 0.001, (False, True)),
        (0.011, 0.03, 0.0, (False, False)),
        (0.0, 0.031, 0.0, (False, False)),
        (-0.02, -0.001, 0.002, (False, False)),
    ],
)
def test_verdict(delta: float, high: float, loss: float, want: tuple[bool, bool]) -> None:
    arms = {"daily": {"win_log_loss": 0.6 + loss}, "weekly": {"win_log_loss": 0.6}}
    paired = {"daily_minus_weekly": {"delta_rmse": delta, "ci95": [-0.05, high]}}
    got = run.verdict({"combined": {"arms": arms, "paired": paired}}, "daily")
    assert (got["beats_weekly"], got["may_replace_weekly"]) == want
