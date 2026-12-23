"""Chances counted in the simulator's draws (#800)."""

from types import SimpleNamespace
from typing import Any, cast

import numpy as np
import pytest

from bil.evaluation import m13_props as study
from bil.live import heads
from bil.site import props

N = 4000


@pytest.fixture(scope="module")
def draws() -> SimpleNamespace:
    rng = np.random.default_rng(800)
    shared = rng.normal(0, 4, (N, 1))
    players = tuple(
        np.maximum(rng.normal([20, 8, 7, 2, 1, 1, 3, 2], 5, (N, 3, 8)) + shared[:, :, None], 0)
        .astype(np.int64)
        for _ in range(2)
    )  # fmt: skip
    active = tuple(rng.random((N, 3)) < [1.0, 0.8, 0.1] for _ in range(2))
    return SimpleNamespace(
        points=rng.integers(90, 130, (N, 2)), active=active,
        players=tuple(np.where(a[:, :, None], p, 0) for a, p in zip(active, players, strict=True)),
    )  # fmt: skip


@pytest.fixture(scope="module")
def held(draws: SimpleNamespace) -> props.Draws:
    return props.Draws(heads.packed(cast(Any, draws)), [1, 2, 3, 11, 12, 13], N)


def test_chances_are_shares_of_draws(draws: SimpleNamespace, held: props.Draws) -> None:
    home, away = draws.players
    seen = draws.active[0][:, 1] & draws.active[1][:, 0]
    a, b = home[:, 1, 0] >= 22, away[:, 0, 1] + away[:, 0, 2] < 15
    c = draws.points.sum(1) >= 215.5
    made = props.together(held, [
        {"player": 2, "stat": "pts", "over": True, "at": 22},
        {"player": 11, "stat": "ra", "over": False, "at": 15},
        {"stat": "total", "over": True, "at": 215.5},
    ])  # fmt: skip
    assert made["draws"] == seen.sum()
    assert made["each"] == pytest.approx([x[seen].mean() for x in (a, b, c)])
    assert made["all"] == pytest.approx((a & b & c)[seen].mean())
    assert made["unrelated"] == pytest.approx(np.prod(made["each"]))


def test_fantasy_points_match_the_tested_ones(draws: SimpleNamespace, held: props.Draws) -> None:
    theirs = study.fantasy(draws.players[0][:, 0])
    assert np.array(held.values(1, "fantasy")) / 4 == pytest.approx(theirs)
    one = props.together(held, [{"player": 1, "stat": "fantasy", "over": True, "at": 45.5}])
    assert one["all"] == pytest.approx((theirs >= 45.5).mean())
    box = np.array([[10, 10, 10, 0, 0, 0, 0, 0], [30, 10, 9, 0, 0, 0, 0, 0]])
    assert study.fantasy(box).tolist() == [37.5 + 4.5, 56 + 1.5]


def test_a_stack_adds_the_same_night(draws: SimpleNamespace, held: props.Draws) -> None:
    seen = draws.active[0][:, 1]
    both = (study.fantasy(draws.players[0][:, 0]) + study.fantasy(draws.players[0][:, 1]))[seen]
    made = props.stack(held, [1, 2])
    assert made["mean"] == pytest.approx(both.mean())
    assert made["p90"] == pytest.approx(np.quantile(both, 0.9), abs=0.5)
    # Their good nights come together, so the range is wider than if they were unrelated.
    assert made["p95"] - made["p05"] > made["unrelated"]["p95"] - made["unrelated"]["p05"] + 5


def test_the_summary_is_for_games_the_player_plays(
    draws: SimpleNamespace, held: props.Draws
) -> None:
    made = props.summary(held, 2)
    seen = draws.active[0][:, 1]
    assert made["active"] == pytest.approx(seen.mean())
    assert made["pts"]["mean"] == pytest.approx(draws.players[0][seen, 1, 0].mean(), abs=0.01)
    assert made["pts"]["p50"] == np.median(draws.players[0][seen, 1, 0])


PTS = {"player": 1, "stat": "pts", "over": True, "at": 5}


@pytest.mark.parametrize(
    "legs",
    [[], [PTS, PTS], [PTS | {"player": 9}], [PTS | {"stat": "win"}], [PTS | {"at": float("nan")}],
     [PTS | {"player": 3}], [PTS | {"stat": s} for s in props.STATS[:6]]],
)  # fmt: skip
def test_refuses_what_was_not_tested(held: props.Draws, legs: Any) -> None:
    with pytest.raises(props.Unanswerable):
        props.together(held, legs)


def test_matched_draws_have_the_spread_of_the_line() -> None:
    rng = np.random.default_rng(1)
    raw = rng.poisson(8, (3000, 1, 1))
    line = np.minimum(np.cumsum(np.full((1, 21), 1 / 20), axis=1), 1.0)  # 0 to 19, all alike
    new = study.matched(raw, np.ones((3000, 1), dtype=bool), [line], rng)
    assert np.bincount(new[:, 0, 0]) == pytest.approx(150, abs=1)
    order = np.argsort(raw[:, 0, 0], kind="stable")
    assert (np.diff(new[order, 0, 0]) >= 0).mean() > 0.5  # same order apart from ties
    assert new[raw[:, 0, 0] <= 4].max() <= new[raw[:, 0, 0] >= 12].min()
    assert study.reach(line[0], 0.5) == (10, pytest.approx(0.5))


def test_a_link_stays_inside_what_the_legs_allow() -> None:
    assert study.linked([0.5, 0.5], [0.5, 0.5], 0.3) == pytest.approx(0.3)
    assert study.linked([0.5, 0.2], [0.5, 0.1], 0.1) == pytest.approx(0.2)
    assert study.linked([0.9, 0.9], [0.9, 0.9], 0.1) == pytest.approx(0.8)
    assert study._unrelated([np.array([0.5, 1.0]), np.array([0.5, 1.0])], 1) == 0.75
