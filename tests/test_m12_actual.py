"""Game attribution and season impact (#794)."""

from __future__ import annotations

import ast
from pathlib import Path

import numpy as np
import pytest

from bil.evaluation import m12_actual as actual
from bil.evaluation import m12_live as live
from bil.models.m12_descriptive import ensure_pregame_eligible
from bil.models.m12_game_attribution import (
    BUCKETS,
    LABEL,
    GameAttribution,
    Rates,
    WinModel,
    attribute,
    shot_cell,
)

H, A = "1", "2"
RATES = Rates({2: 0.5, 3: 0.4}, 0.75, 1.0, 1.1, 0.25, 0.1)
WIN = WinModel([0.0] * 11, [100.0] * 13, live.EDGES.tolist(), 0.0)
LINEUPS = {"h": [1, 2, 3, 4, 5], "a": [6, 7, 8, 9, 10]}
MISS = 0.25 * 1.1


def game(events, actors, possessions, shots=None, win=WIN):
    rows = [(1, 1, 720_000, "period_start", None, 0, 0), *events]
    stints = [(1, 999, "h", "a", 1, 0, 720_000)]
    return attribute("g", H, A, rows, actors, possessions, stints, LINEUPS, shots or {}, RATES, win, {})  # noqa: E501  # fmt: skip


def points(g, side, player, component, offence):
    return g.credits[side, player, component, offence][0]


def test_assisted_make() -> None:
    g = game([(2, 1, 700_000, "shot", H, 2, 0)], {2: {1: 1, 2: 2}},
             [(1, 1, 1, 3, H, "accepted")], {2: (2, 205)})  # fmt: skip
    expected = 0.5 * 2 + 0.5 * MISS
    quality, making = (expected - 1.0) / 2, 2 - expected
    assert points(g, 0, 1, "quality", True) == pytest.approx(quality * 2 / 3)
    assert points(g, 0, 1, "making", True) == pytest.approx(making * 2 / 3)
    assert points(g, 0, 2, "passing", True) == pytest.approx((quality + making) / 3)
    assert points(g, 1, 6, "quality", False) == pytest.approx(-quality / 5)
    assert g.margin == 2 and g.total(0) == pytest.approx(2) and g.total(1) == pytest.approx(0.5)


def test_block_offensive_board_then_away_defensive_board() -> None:
    events = [(2, 1, 700_000, "shot", H, 0, 0), (3, 1, 699_000, "rebound", H, 0, 0),
              (4, 1, 690_000, "shot", H, 0, 0), (5, 1, 689_000, "rebound", A, 0, 0),
              (6, 1, 680_000, "shot", A, 0, 3)]  # fmt: skip
    roles = {2: {1: 1, 3: 6}, 3: {1: 2}, 4: {1: 1}, 5: {1: 7}, 6: {1: 8}}
    g = game(events, roles, [(1, 1, 1, 6, H, "accepted"), (2, 1, 6, 7, A, "accepted")],
             {2: (2, 205), 4: (2, 205), 6: (3, 300)})  # fmt: skip
    expected = 1 + 0.5 * MISS
    assert points(g, 1, 6, "making", False) == pytest.approx((expected - MISS) / 2)
    assert points(g, 0, 2, "rebound", True) == pytest.approx((1.1 - MISS) / 2 - MISS / 10)
    assert points(g, 1, 7, "rebound", False) == pytest.approx(MISS / 2 - (1.1 - MISS) / 10)
    assert points(g, 0, 3, "rebound", True) == pytest.approx(-MISS / 10)
    assert g.margin == -3 and g.total(1) == pytest.approx(-0.5)


@pytest.mark.parametrize("steal", [True, False])
def test_turnover_credit(steal: bool) -> None:
    events = [(2, 1, 700_000, "turnover", H, 0, 0), (3, 1, 690_000, "shot", A, 0, 2)]
    g = game(events, {2: {1: 1, 2: 6} if steal else {1: 1}, 3: {1: 7}},
             [(1, 1, 1, 3, H, "accepted"), (2, 1, 3, 4, A, "accepted")], {3: (2, 205)})  # fmt: skip
    assert points(g, 0, 1, "turnover", True) == pytest.approx(-0.5 if steal else -1.0)
    assert g.credits.get((1, 6, "turnover", False), (0.0, 0.0))[0] == (0.5 if steal else 0.0)


def test_charge_goes_to_the_defender_who_drew_it() -> None:
    events = [(2, 1, 700_000, "foul", H, 0, 0), (3, 1, 700_000, "turnover", H, 0, 0),
              (4, 1, 690_000, "shot", A, 0, 2)]  # fmt: skip
    g = game(events, {2: {1: 1, 2: 9}, 3: {1: 1}, 4: {1: 7}},
             [(1, 1, 1, 4, H, "accepted"), (2, 1, 4, 5, A, "accepted")], {4: (2, 205)})  # fmt: skip
    assert points(g, 1, 9, "turnover", False) == pytest.approx(0.5)


def test_free_throw_trip_ignores_the_dead_ball_rebound() -> None:
    events = [(2, 1, 700_000, "foul", A, 0, 0), (3, 1, 700_000, "free_throw", H, 0, 0),
              (4, 1, 700_000, "rebound", H, 0, 0), (5, 1, 700_000, "free_throw", H, 1, 0)]  # fmt: skip
    g = game(events, {2: {1: 6, 2: 1}, 3: {1: 1}, 5: {1: 1}}, [(1, 1, 1, 6, H, "accepted")])
    trip = 2 * 0.75 + 0.25 * 0.1 * 1.1
    assert points(g, 0, 1, "foul", True) == pytest.approx((trip - 1) / 2)
    assert points(g, 1, 6, "foul", False) == pytest.approx(-(trip - 1) / 2)
    assert points(g, 0, 1, "free_throw", True) == pytest.approx(1 - trip)
    assert not [k for k in g.credits if k[2] == "rebound"]


@pytest.mark.parametrize("named", [True, False])
def test_technical_free_throw_leaves_the_possession_alone(named: bool) -> None:
    events = [(2, 1, 700_000, "foul", H, 0, 0), (3, 1, 700_000, "free_throw", A, 0, 1),
              (4, 1, 690_000, "shot", H, 2, 0)]  # fmt: skip
    g = game(events, {2: {1: 1} if named else {}, 3: {1: 7}, 4: {1: 2}},
             [(1, 1, 1, 5, H, "accepted")], {4: (2, 205)})  # fmt: skip
    assert points(g, 1, 7, "free_throw", False) == pytest.approx(0.25)
    if named:
        assert points(g, 0, 1, "foul", True) == pytest.approx(-0.75)
    else:
        assert g.buckets["technical"][0] == pytest.approx(-0.75)
    assert points(g, 0, 2, "quality", True) == pytest.approx((1 + 0.5 * MISS - 1) / 2)


def test_unresolved_possessions_and_expired_time_are_shown() -> None:
    events = [(2, 1, 700_000, "shot", H, 2, 0), (3, 1, 0, "period_end", None, 0, 0)]
    g = game(events, {2: {1: 1}}, [(1, 1, 1, 3, H, "unresolved"), (2, 1, 3, 4, A, "accepted")])
    assert g.buckets["unresolved"][0] == 2.0
    assert points(g, 1, 6, "expired", True) == pytest.approx(-0.1)
    assert g.total(0) == pytest.approx(2.0)


def test_a_game_that_does_not_reconcile_is_refused() -> None:
    empty = {b: (0.0, 0.0) for b in BUCKETS}
    with pytest.raises(ValueError, match="points do not reconcile"):
        GameAttribution("g", 3, {}, empty)
    with pytest.raises(ValueError, match="win probability does not reconcile"):
        GameAttribution("g", 3, {}, {**empty, "end": (3.0, 0.0)})


def test_win_model_uses_the_live_model_inputs() -> None:
    n = 6
    state = np.zeros((n, len(live.STATE)))
    s = {name: i for i, name in enumerate(live.STATE)}
    state[:, s["period"]] = [1, 2, 3, 4, 4, 5]
    state[:, s["left"]] = [2800, 1500, 800, 100, 5, 200]
    state[:, s["margin"]] = [0, -7, 12, 3, -1, 2]
    state[:, s["home_ball"]] = [0, 1, -1, 1, -1, 1]
    state[:, s["away_fouls"]] = 4
    table = {"state": state, "rating": np.zeros((n, 10, 2)), "fouls": np.zeros((n, 10))}
    g = live.Games(*(np.zeros(1, np.int64) for _ in range(4)), np.array([6.0]), np.array([220.0]), np.zeros((1, 5, 2)), np.zeros((1, 2, 5, 2)))  # noqa: E501  # fmt: skip
    c = live.columns(table, g)
    x = np.column_stack([c[k] for k in live.MARGIN_INPUTS["possession"]])
    beta = np.linspace(-2, 3, x.shape[1])
    model = WinModel(beta.tolist(), [90.0] * 13, live.EDGES.tolist(), 6.0)
    for i in range(n):
        got = model(state[i, s["margin"]], state[i, s["left"]], int(state[i, s["home_ball"]]), float(c["bonus"][i]))  # noqa: E501  # fmt: skip
        z = (state[i, s["margin"]] + x[i] @ beta) / np.sqrt(90.0)
        assert got == pytest.approx(float(live.norm.cdf(z)), abs=1e-12)


def test_league_rates_count_boards_and_second_chances() -> None:
    events = [(1, 1, 9, "shot", H, 0, 0), (2, 1, 8, "rebound", H, 0, 0), (3, 1, 7, "shot", H, 2, 0),
              (4, 1, 6, "shot", A, 0, 0), (5, 1, 5, "rebound", H, 0, 0),
              (6, 1, 4, "free_throw", H, 1, 0), (7, 1, 4, "free_throw", H, 0, 0),
              (8, 1, 3, "rebound", A, 0, 0)]  # fmt: skip
    rows = [(1, 1, 1, 4, H, "accepted"), (2, 1, 4, 6, A, "accepted"), (3, 1, 6, 9, H, "accepted")]
    r = actual.league_rates({"event": {"g": events}, "possession": {"g": rows}}, {})
    assert (r.free_throw, r.possession, r.second, r.board, r.board_free_throw) == (0.5, 1.0, 2.0, 0.5, 0.0)  # noqa: E501  # fmt: skip


def test_shot_cells() -> None:
    assert shot_cell(2, 5, False) == 205 and shot_cell(2, 40, False) == 223
    assert shot_cell(3, 23, True) == 300 and shot_cell(3, 26, False) == 326
    assert shot_cell(3, 35, False) == 333 and shot_cell(3, 60, False) == 340
    assert RATES.shot((3, 326)) == 0.4


def test_game_records_cannot_enter_pregame_features() -> None:
    g = game([(2, 1, 700_000, "shot", H, 2, 0)], {2: {1: 1}}, [(1, 1, 1, 3, H, "accepted")], {2: (2, 205)})  # noqa: E501  # fmt: skip
    assert g.label == LABEL
    with pytest.raises(TypeError):
        ensure_pregame_eligible(g)
    assert all(r["label"] == LABEL for r in actual.player_rows(g, 2021))


def test_no_forecasting_module_imports_the_descriptive_ones() -> None:
    root = Path(actual.__file__).parents[1]
    barred = {"m12_actual", "m12_game_attribution", "m12_descriptive"}
    allowed = {f"{name}.py" for name in barred}
    found = []
    for path in root.rglob("*.py"):
        if path.name in allowed:
            continue
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.ImportFrom):
                names = {*(node.module or "").split("."), *(n.name for n in node.names)}
            elif isinstance(node, ast.Import):
                names = {part for n in node.names for part in n.name.split(".")}
            else:
                continue
            if names & barred:
                found.append(path.name)
    assert not found
