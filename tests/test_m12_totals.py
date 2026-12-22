from dataclasses import replace
from datetime import date, timedelta
from types import SimpleNamespace

import numpy as np
import pytest

from bil.evaluation import m12_totals as mt
from bil.features.box import Appearance


def _games(n_days: int = 260, start: date = date(2018, 10, 16)) -> list[SimpleNamespace]:
    teams = [str(t) for t in range(8)]
    out = []
    for d in range(n_days):
        day = start + timedelta(days=d)
        for k in range(4):
            i = len(out)
            out.append(
                SimpleNamespace(
                    game_id=i, game_id_str=f"{i:010d}", season=2018, day=day,
                    known_ord=day.toordinal() + 1, week_monday_ord=day.toordinal() - day.weekday(),
                    home_team=teams[(d + k) % 8], away_team=teams[(d + k + 4) % 8],
                )
            )  # fmt: skip
    return out


def _forecast(games, points):  # type: ignore[no-untyped-def]
    values = {g.game_id: (float(a), float(b)) for g, (a, b) in zip(games, points, strict=True)}
    states, _ = mt.run_filter(games, values, (0.02, 0.06, 0.5), 110.0)
    x = np.array([[states[g.game_id].total] for g in games])
    base = np.array([2 * states[g.game_id].level for g in games])
    y = points.sum(1)
    fit = mt.head(games, y, base, x)
    every = np.ones(len(games), dtype=bool)
    late = np.arange(len(games)) >= 800
    return fit, mt.spread(games, y, fit, late, every)


def test_later_and_same_day_results_cannot_change_a_forecast() -> None:
    games = _games()
    points = np.random.default_rng(1).normal(110, 12, (len(games), 2))
    fit, spread = _forecast(games, points)
    cut = 900
    first_of_day = next(i for i, g in enumerate(games) if g.day == games[cut].day)
    changed = points.copy()
    changed[first_of_day:] += 40.0
    refit, respread = _forecast(games, changed)
    upto = [i for i, g in enumerate(games) if g.day <= games[cut].day]
    np.testing.assert_array_equal(fit[upto], refit[upto])
    np.testing.assert_array_equal(spread.quantiles[upto], respread.quantiles[upto])
    np.testing.assert_array_equal(spread.tail[upto], respread.tail[upto])
    assert not np.allclose(fit[-4:], refit[-4:])


def test_head_waits_for_enough_games_and_recovers_a_signal() -> None:
    games = _games()
    rng = np.random.default_rng(2)
    x = rng.normal(0, 1, (len(games), 1))
    y = 220 + 5 * x[:, 0] + rng.normal(0, 1, len(games))
    fit = mt.head(games, y, np.full(len(games), 215.0), x)
    assert np.isnan(fit[: mt.MIN_TRAIN]).all()
    assert np.abs(fit[900:] - (220 + 5 * x[900:, 0])).mean() < 0.3


def test_filter_learns_a_fast_team_and_adjusts_for_opponent() -> None:
    games = _games()
    bump = {"0": 6.0}
    values = {
        g.game_id: (
            110.0 + bump.get(g.home_team, 0.0),
            110.0 + bump.get(g.away_team, 0.0),
        )
        for g in games
    }
    states, _ = mt.run_filter(games, values, (0.01, 0.06, 0.5), 110.0)
    last = [g for g in games if g.home_team == "0"][-1]
    s = states[last.game_id]
    assert s.level + s.home_for + s.away_against == pytest.approx(116.0, abs=0.5)
    assert s.level + s.away_for + s.home_against == pytest.approx(110.0, abs=0.5)


def test_spread_is_calibrated_and_crps_matches_its_definition() -> None:
    games = _games()
    rng = np.random.default_rng(3)
    y, p = rng.normal(0, 13, len(games)), np.zeros(len(games))
    late = np.arange(len(games)) >= 800
    s = mt.spread(games, y, p, late, np.ones(len(games), dtype=bool))
    inside = (y[late] >= s.quantiles[late, 1]) & (y[late] <= s.quantiles[late, 5])
    assert inside.mean() == pytest.approx(0.8, abs=0.08)
    i = len(games) - 1
    first = min(g.day.toordinal() for g in games if g.week_monday_ord == games[i].week_monday_ord)
    r = np.array([y[j] for j, g in enumerate(games) if g.known_ord < first])
    exact = np.abs(r - y[i]).mean() - np.abs(r[:, None] - r[None, :]).mean() / 2
    assert s.crps[i] == pytest.approx(exact)
    assert s.tail[i] == pytest.approx(np.mean(np.abs(r) >= mt.BLOWOUT))


def _line(team: str, opp: str, pts: int, minutes: int) -> Appearance:
    return Appearance(
        "0000000001", team, team, opp, "regular", date(2020, 1, 1), minutes * 60000,
        40, 85, 10, 30, 20, 25, pts, 10, 30, 20, 14, 5, 5, 20,
    )  # fmt: skip


def test_box_scores_reconcile_and_scale_overtime() -> None:
    game = SimpleNamespace(
        game_id=1, game_id_str="0000000001", home_team="1", away_team="2", margin=4.0
    )
    lines = [_line("1", "2", 114, 265), _line("2", "1", 110, 265)]
    box = mt.box_scores([game], lines)[1]
    assert box.scale == pytest.approx(48 / 53)
    assert box.pace == pytest.approx((85 - 10 + 14 + 0.44 * 25) * 48 / 53)
    assert box.per100[0] == pytest.approx(114.0)
    with pytest.raises(ValueError, match="margin"):
        mt.box_scores([game], [replace(lines[0], pts=113), lines[1]])


def test_ratings_must_cover_every_game() -> None:
    game = SimpleNamespace(game_id=1, day=date(2018, 10, 16), home_team="1", away_team="2")
    minutes = {(1, "1"): {7: 48.0}, (1, "2"): {8: 24.0}}
    old = (date(2018, 10, 15), {7: 2.0}, {7: 1.0}, -1.0, -2.0)
    later = (date(2018, 10, 22), {7: 9.0}, {7: 9.0}, 0.0, 0.0)
    assert mt.player_sums([game], minutes, [old, later]) == {1: (2.0, 1.0, -0.5, -1.0)}
    with pytest.raises(ValueError, match="predates"):
        mt.player_sums([game], minutes, [later])


def test_choice_needs_all_three_scores_and_ignores_ablations() -> None:
    base = {"rmse": 18.0, "mae": 14.0, "crps": 10.0}
    good = {"rmse": 17.9, "mae": 13.9, "crps": 9.9}
    dev = {"level": base, "rolling": base, "state": good, "players": {**good, "mae": 14.1},
           "full": {"rmse": 17.8, "mae": 13.8, "crps": 10.1}}  # fmt: skip
    assert mt.choose(dev) == "state"
    assert mt.choose({**dev, "state": base}) == "rolling"


def test_weekly_choice_ignores_later_development_results() -> None:
    games = [
        SimpleNamespace(**{**vars(g), "season": 2021 if g.day < date(2019, 6, 1) else 2023})
        for g in _games()
    ]
    n = len(games)
    late = np.arange(n) >= 600
    arms = {k: np.full(n, 9.0) for k in ("rolling", "state", "players", "full")}
    arms["state"] = np.where(late, 9.0, 1.0)
    arms["full"] = np.where(late, 0.0, 9.5)
    y = np.zeros(n)
    chosen = mt.weekly_choice(games, y, arms)
    assert chosen[0] == "rolling" and chosen[590] == "state"
    changed = np.where(late, 50.0, y)
    assert mt.weekly_choice(games, changed, arms)[:600] == chosen[:600]
