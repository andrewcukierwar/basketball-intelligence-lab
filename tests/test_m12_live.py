"""Live states use only earlier events, and live forecasts only earlier games (#796)."""

from __future__ import annotations

import numpy as np
import pytest

from bil.evaluation import m12_clutch as clutch
from bil.evaluation import m12_live as live
from bil.evaluation import m12_live_states as states

HOME, AWAY = "1", "2"
LINEUPS = {"1:a": [1, 2, 3, 4, 5], "1:b": [1, 2, 3, 4, 6], "2:a": [11, 12, 13, 14, 15]}
EVENTS = [
    (1, 1, 720_000, "period_start", None, 0, 0),
    (2, 1, 700_000, "shot", HOME, 2, 0),
    (3, 1, 680_000, "shot", AWAY, 0, 0),
    (4, 1, 678_000, "rebound", HOME, 0, 0),
    (5, 1, 670_000, "foul", AWAY, 0, 0),
    (6, 1, 670_000, "free_throw", HOME, 1, 0),
    (7, 1, 660_000, "foul", AWAY, 0, 0),
    (8, 1, 660_000, "turnover", AWAY, 0, 0),
    (9, 2, 720_000, "period_start", None, 0, 0),
    (10, 2, 700_000, "shot", AWAY, 0, 3),
]
ACTORS = [(2, 1, "shooter", 1, HOME), (3, 1, "shooter", 11, AWAY), (5, 1, "other", 12, AWAY),
          (7, 1, "other", 12, AWAY), (10, 1, "shooter", 11, AWAY)]  # fmt: skip
POSSESSIONS = [
    (1, 1, 2, 3, HOME, "accepted"), (2, 1, 3, 5, AWAY, "accepted"), (3, 1, 5, 7, HOME, "accepted"),
    (4, 1, 7, 9, AWAY, "accepted"), (5, 2, 10, 11, AWAY, "accepted"),
]  # fmt: skip
STINTS = [(1, 4, "1:a", "2:a", 1, 0, 42_000), (5, 10, "1:b", "2:a", 1, 42_000, 720_000)]


def build(events: list[tuple[object, ...]] | None = None) -> tuple[list[tuple[float, ...]], ...]:
    return states.game_states(HOME, events or EVENTS, ACTORS, POSSESSIONS, STINTS, LINEUPS)  # type: ignore[return-value]


def test_a_state_holds_the_score_clock_fouls_and_players_before_the_possession() -> None:
    rows, court, fouls = build()
    named = [dict(zip(states.STATE[1:], r, strict=True)) for r in rows]
    assert [r["margin"] for r in named] == [0, 2, 2, 3, 3]
    assert [r["left"] for r in named] == [2880, 2860, 2838, 2830, 2160]
    assert [r["home_ball"] for r in named] == [0, -1, 1, -1, -1]
    # The shooting foul counts, the offensive foul (also a turnover) does not, and a new
    # quarter starts again.
    assert [r["away_fouls"] for r in named] == [0, 0, 0, 1, 0]
    assert court[1][:5] == [1, 2, 3, 4, 5] and court[2][:5] == [1, 2, 3, 4, 6]
    assert fouls[2][6] == 0 and fouls[3][6] == 1 and fouls[4][6] == 2


def test_changing_a_later_event_leaves_earlier_states_alone() -> None:
    changed = [*EVENTS[:5], (6, 1, 670_000, "free_throw", HOME, 0, 0), *EVENTS[6:]]
    before, after = build()[0], build(changed)[0]
    assert before[:3] == after[:3] and before[3] != after[3]


def test_quarter_scores_and_seconds() -> None:
    assert states.period_scores(EVENTS)[:2].tolist() == [[3, 0], [0, 3]]
    seconds = states.player_seconds(STINTS, LINEUPS)
    assert seconds[1].tolist() == [720, 720, 720] and seconds[5][0] == 42


def test_clutch_counts_shot_share_of_the_leader() -> None:
    late = [(1, 4, 720_000, "period_start", None, 0, 0), (2, 4, 400_000, "shot", HOME, 2, 0),
            (3, 4, 200_000, "shot", HOME, 0, 0), (4, 4, 150_000, "shot", HOME, 0, 0)]  # fmt: skip
    actors = [(2, 1, "shooter", 1, HOME), (3, 1, "shooter", 1, HOME), (4, 1, "shooter", 2, HOME)]
    poss = [
        (1, 4, 2, 3, HOME, "accepted"),
        (2, 4, 3, 4, HOME, "accepted"),
        (3, 4, 4, 5, HOME, "accepted"),
    ]
    stint = [(1, 4, "1:a", "2:a", 4, 0, 720_000)]
    rows, court, _ = states.game_states(HOME, late, actors, poss, stint, LINEUPS)
    ends = {p[0]: (p[2], p[3]) for p in poss}
    c = clutch.game_counts(rows, court, late, actors, ends)
    # The first shot has no leader yet; the state before the second is not in the last five minutes.
    assert c["rest"].tolist() == [2, 520, 2, 0, 0, 2, 1]
    assert c["clutch"].tolist() == [1, 200, 0, 0, 0, 1, 0]


def panel(n: int = 700, each: int = 30) -> tuple[live.Games, dict[str, np.ndarray]]:
    rng = np.random.default_rng(3)
    day = 738_000 + np.arange(n) // 6
    season = np.where(np.arange(n) < 500, 2021, 2022)
    pre = rng.normal(0, 6, n)
    q = np.zeros((n, 5, 2))
    q[:, :4, 0] = 28 + pre[:, None] / 8 + rng.normal(0, 4, (n, 4))
    q[:, :4, 1] = 28 - pre[:, None] / 8 + rng.normal(0, 4, (n, 4))
    g = live.Games(season, day - day % 7, day, day, pre, np.full(n, 224.0), q, rng.normal(0, 2, (n, 2, 5, 2)))  # noqa: E501  # fmt: skip
    game = np.repeat(np.arange(n), each)
    left = np.tile(np.linspace(2880, 60, each), n)
    final = g.final[0][game]
    now = final * (1 - left / 2880)
    x = np.column_stack([left / 2880, now / 10 * left / 2880, pre[game] / 10 * left / 2880])
    return g, {"game": game, "left": left, "x": x, "y": final - now, "now": now}


def test_live_forecasts_ignore_later_games() -> None:
    g, t = panel()
    a = live.weekly_live(g, t["game"], t["left"], t["x"], t["y"], None)
    late = g.day[t["game"]] >= g.day[600]
    changed = np.where(late, t["y"] + 50.0, t["y"])
    b = live.weekly_live(g, t["game"], t["left"], t["x"], changed, None)
    week = g.week[600]
    before = (g.week[t["game"]] <= week) & np.isfinite(a.mean)
    assert before.any() and np.isnan(a.mean[t["game"] < live.MIN_GAMES]).all()
    assert np.array_equal(a.mean[before], b.mean[before]) and np.array_equal(a.sd[before], b.sd[before])  # noqa: E501  # fmt: skip
    after = g.week[t["game"]] > week
    assert not np.allclose(a.mean[after], b.mean[after])


def test_period_forecasts_ignore_later_games() -> None:
    g, _ = panel()
    x, y = g.margin[:, None], g.quarters[:, 0, 0] - g.quarters[:, 0, 1]
    a = live.weekly_least_squares(g, x, y)
    b = live.weekly_least_squares(g, x, np.where(g.day >= g.day[600], y + 50, y))
    same = g.week <= g.week[600]
    assert np.array_equal(a[same], b[same], equal_nan=True) and np.isnan(a[:396]).all()


def test_clutch_states_get_their_own_spread() -> None:
    g, t = panel()
    regime = t["left"] <= 300
    noisy = t["y"] + regime * np.random.default_rng(1).normal(0, 12, t["y"].size)
    out = live.weekly_live(g, t["game"], t["left"], t["x"], noisy, regime)
    shared = live.weekly_live(g, t["game"], t["left"], t["x"], t["y"], None)
    ready = np.isfinite(out.mean)
    assert out.sd[ready & regime].mean() > 2 * shared.sd[ready & regime].mean()
    assert out.sd[ready & ~regime] == pytest.approx(shared.sd[ready & ~regime], rel=0.5)


def test_one_mark_a_minute_in_regulation_only() -> None:
    game = np.array([0, 0, 0, 0, 1, 1])
    left = np.array([2880.0, 2850, 2815, 200, 2880, 200])
    period = np.array([1.0, 1, 1, 4, 1, 5])
    assert live.minute_marks(game, left, period).tolist() == [True, False, True, True, True, False]


def test_a_foul_is_offensive_only_when_its_own_turnover_is_already_known() -> None:
    same = [(1, 1, 600_000, "foul", AWAY, 0, 0), (2, 1, 600_000, "turnover", AWAY, 0, 0)]
    assert states.is_offensive(same, 0, 3)
    assert not states.is_offensive(same, 0, 2)  # the turnover comes in the next possession
    shots = [same[0], (2, 1, 600_000, "free_throw", HOME, 1, 0), (3, 1, 600_000, "turnover", AWAY, 0, 0)]  # noqa: E501  # fmt: skip
    assert not states.is_offensive(shots, 0, 4)


def test_period_end_stubs_are_not_states() -> None:
    stub = [*POSSESSIONS[:4], (5, 1, 9, 10, HOME, "excluded")]
    rows, _, _ = states.game_states(HOME, EVENTS, ACTORS, stub, STINTS, LINEUPS)
    assert len(rows) == 4


def test_the_bonus_starts_after_the_fourth_foul_or_one_in_the_last_two_minutes() -> None:
    g, _ = panel(400, 1)
    fouls = [(3, 0), (4, 0), (0, 1)]
    row = [(0.0, 4.0, 100.0, 0.0, 200.0, 1.0, 0.0, float(n), 0.0, float(k), 1.0) for n, k in fouls]
    t = {"state": np.array(row), "rating": np.zeros((3, 10, 2)), "fouls": np.zeros((3, 10))}
    assert (live.columns(t, g)["bonus"] > 0).tolist() == [False, True, True]
