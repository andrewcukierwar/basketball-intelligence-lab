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
    return props.Draws(heads.packed(cast(Any, draws), 7), [1, 2, 3, 11, 12, 13], N)


def points(boxes: np.ndarray[Any, Any]) -> np.ndarray[Any, Any]:
    """DraftKings' published scoring, written a second way."""
    tens = (boxes[:, [0, 1, 2, 4, 5]] >= 10).sum(1)
    worth = boxes @ np.array([1, 1.25, 1.5, 0.5, 2, 2, -0.5, 0])
    return np.asarray(worth + 1.5 * (tens >= 2) + 3 * (tens >= 3))


def test_chances_are_shares_of_draws(draws: SimpleNamespace, held: props.Draws) -> None:
    home, away = draws.players
    there, other = draws.active[0][:, 1], draws.active[1][:, 0]
    a, b = home[:, 1, 0] >= 22, home[:, 1, :3].sum(1) < 36
    c, t = away[:, 0, 1] >= 8, draws.points.sum(1) >= 215.5
    mine = {"player": 2, "stat": "pts", "over": True, "at": 22}
    also = {"player": 2, "stat": "pra", "over": False, "at": 36}
    his = {"player": 11, "stat": "reb", "over": True, "at": 8}
    total = {"stat": "total", "over": True, "at": 215.5}
    made = props.together(held, [mine, also])
    assert made["draws"] == there.sum()
    assert made["each"] == pytest.approx([a[there].mean(), b[there].mean()])
    assert made["all"] == pytest.approx((a & b)[there].mean())
    assert made["unrelated"] == pytest.approx(np.prod(made["each"]))
    one = props.together(held, [mine, total])["all"]
    assert one == pytest.approx((a & t)[there].mean())
    low = {"player": 2, "stat": "pts", "over": True, "at": 20}
    both = props.together(held, [low, total])  # the total is counted in the player's games too
    assert both["each"][1] == pytest.approx(t[there].mean())
    assert both["all"] == pytest.approx(((home[:, 1, 0] >= 20) & t)[there].mean())
    two = props.together(held, [mine, also, his])["all"]
    assert two == pytest.approx((a & b)[there].mean() * c[other].mean())
    all_ = props.together(held, [mine, his, total])["all"]
    assert all_ == pytest.approx(one * (c & t)[other].mean() / t.mean())


def test_fantasy_points_match_the_tested_ones(draws: SimpleNamespace, held: props.Draws) -> None:
    boxes = np.column_stack([list(held.values(1, s)) for s in props.STATS])
    changed = [s in heads.MEND for s in props.STATS]
    assert ((boxes != draws.players[0][:, 0]).any(0) <= changed).all()
    theirs = points(boxes)
    assert np.array(held.values(1, "fantasy")) / 4 == pytest.approx(theirs)
    one = props.together(held, [{"player": 1, "stat": "fantasy", "over": True, "at": 45.5}])
    assert one["all"] == pytest.approx((theirs >= 45.5).mean())
    assert study.truth([10, 10, 10, 0, 0, 0, 0, 0], "fantasy") == 37.5 + 4.5
    assert study.truth([30, 10, 9, 0, 0, 0, 2, 5], "fantasy") == 56 + 1.5 - 1


def test_a_stack_adds_nights_that_are_unrelated(draws: SimpleNamespace, held: props.Draws) -> None:
    seen = draws.active[0][:, 1]
    one, two = points(draws.players[0][:, 0]), points(draws.players[0][:, 1])[seen]
    made = props.stack(held, [1, 2])
    assert made["draws"] == seen.sum()
    assert made["mean"] == pytest.approx(one.mean() + two.mean(), abs=1)
    rng = np.random.default_rng(1)
    loose = rng.choice(one, 200000) + rng.choice(two, 200000)
    for q in (5, 50, 95):
        assert made[f"p{q:02d}"] == pytest.approx(np.quantile(loose, q / 100), abs=1.5)
    assert props.above(held, [1, 2], made["p90"]) == pytest.approx(0.1, abs=0.01)


def test_the_summary_is_for_games_the_player_plays(
    draws: SimpleNamespace, held: props.Draws
) -> None:
    made = props.summary(held, 2)
    seen = draws.active[0][:, 1]
    assert made["active"] == pytest.approx(seen.mean())
    assert made["pts"]["mean"] == pytest.approx(draws.players[0][seen, 1, 0].mean(), abs=0.01)
    assert made["pts"]["p50"] == np.median(draws.players[0][seen, 1, 0])


def test_order_changes_nothing(held: props.Draws) -> None:
    legs = [{"player": 1, "stat": "pts", "over": True, "at": 25},
            {"player": 12, "stat": "reb", "over": False, "at": 8}]  # fmt: skip
    assert props.together(held, legs)["all"] == props.together(held, legs[::-1])["all"]
    assert props.stack(held, [1, 11, 2]) == props.stack(held, [2, 1, 11])


PTS = {"player": 1, "stat": "pts", "over": True, "at": 20}
TOTAL = {"stat": "total", "over": True, "at": 220}


@pytest.mark.parametrize(
    "legs",
    [[], [PTS, PTS], [PTS, PTS | {"over": False, "at": 30}], [TOTAL, TOTAL | {"at": 210}],
     [PTS | {"player": 9}], [PTS | {"stat": "win"}], [PTS | {"stat": "ra"}],
     [PTS | {"stat": "total"}], [{"stat": "pts", "over": True, "at": 20}],
     [PTS | {"at": float("nan")}], [PTS | {"at": 0}], [PTS | {"at": 200}],
     [PTS | {"over": False, "at": 200}], [PTS | {"player": 3}],
     [PTS | {"stat": s} for s in props.STATS[:6]]],
)  # fmt: skip
def test_refuses_what_was_not_tested(held: props.Draws, legs: Any) -> None:
    assert props.together(held, [PTS, TOTAL])["all"] > 0
    with pytest.raises(props.Unanswerable):
        props.together(held, legs)


def test_the_correction_moves_chances_and_keeps_the_order() -> None:
    rng = np.random.default_rng(1)
    stat = rng.poisson([1.5, 0.4], (20000, 2))
    active = rng.random((20000, 2)) < [1.0, 0.5]
    new = heads.mended(stat, active, 0.2, 0.9, rng)
    for p in range(2):
        old, made = stat[active[:, p], p], new[active[:, p], p]
        for k in (1, 2):
            was = (old >= k).mean()
            want = 1 / (1 + np.exp(-(0.2 + 0.9 * np.log(was / (1 - was)))))
            assert (made >= k).mean() == pytest.approx(want, abs=1e-3)
        assert all(made[old < k].max() <= made[old >= k].min() for k in (1, 2))
    assert (new[~active] == stat[~active]).all()
    assert (heads.mended(stat, active, 0.0, 1.0, rng) == stat).all()


def test_the_study_finds_a_known_error() -> None:
    rng = np.random.default_rng(2)
    said = rng.uniform(0.05, 0.95, 60000)
    log = np.log(said / (1 - said))
    over = rng.random(said.size) < 0.5
    reached = rng.random(said.size) < 1 / (1 + np.exp(-(0.3 + 0.8 * log)))
    rows = np.column_stack([np.arange(said.size) % 2, np.full(said.size, study.KINDS.index("blk")),
                            np.where(over, said, 1 - said), said, reached == over, over])  # fmt: skip
    seasons = {0: 2021, 1: 2023}
    assert study.correction(rows, seasons, "blk") == pytest.approx([0.3, 0.8], abs=0.05)
    assert not study.inside(study.card(rows[:, 2], rows[:, 4] > 0), None)
    fair = rng.random(said.size) < said
    assert study.inside(study.card(said, fair), None)
