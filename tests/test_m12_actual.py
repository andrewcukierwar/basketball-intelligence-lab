"""Game attribution and season impact (#794)."""

from __future__ import annotations

import ast
from pathlib import Path

import numpy as np
import pytest

from bil.evaluation import m12_actual as actual
from bil.evaluation import m12_live as live
from bil.evaluation.m12_manifest import (
    assert_forecast_fields,
    is_disallowed_path,
    pregame_field_names,
)
from bil.models.m12_descriptive import ensure_pregame_eligible
from bil.models.m12_game_attribution import (
    BUCKETS,
    LABEL,
    GameAttribution,
    Rates,
    WinModel,
    _Ledger,
    attribute,
    shot_cell,
)

H, A = "1", "2"
RATES = Rates({2: 0.5, 3: 0.4}, 0.75, 1.0, 1.1, 0.25, 0.1)
WIN = WinModel([0.0] * 11, [100.0] * 13, live.EDGES.tolist(), 0.0)
LINEUPS = {"h": [1, 2, 3, 4, 5], "a": [6, 7, 8, 9, 10]}
MISS = 0.25 * 1.1


TWO = {3: (1, 2, "normal"), 5: (2, 2, "normal")}


def game(events, actors, possessions, shots=None, win=WIN, throws=None, technicals=None):
    rows = [(1, 1, 720_000, "period_start", None, 0, 0), *events]
    stints = [(1, 999, "h", "a", 1, 0, 720_000)]
    return attribute("g", H, A, rows, actors, possessions, stints, LINEUPS, shots or {}, throws or {}, technicals or {}, sum(e[5] - e[6] for e in rows), RATES, win, {})  # noqa: E501  # fmt: skip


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
    g = game(
        events, {2: {1: 6, 2: 1}, 3: {1: 1}, 5: {1: 1}}, [(1, 1, 1, 6, H, "accepted")], throws=TWO
    )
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
             [(1, 1, 1, 5, H, "accepted")], {4: (2, 205)},
             throws={3: (1, 1, "technical")}, technicals={2: True})  # fmt: skip
    assert points(g, 1, 7, "free_throw", False) == pytest.approx(0.25)
    if named:
        assert points(g, 0, 1, "foul", True) == pytest.approx(-0.75)
    else:
        assert g.buckets["technical"][0] == pytest.approx(-0.75)
    assert points(g, 0, 2, "quality", True) == pytest.approx((1 + 0.5 * MISS - 1) / 2)


def test_a_technical_is_not_charged_to_an_earlier_offender() -> None:
    events = [(2, 1, 700_000, "foul", H, 0, 0), (3, 1, 700_000, "free_throw", A, 0, 1),
              (4, 1, 690_000, "foul", H, 0, 0), (5, 1, 690_000, "free_throw", A, 0, 1)]  # fmt: skip
    g = game(events, {2: {1: 1}, 3: {1: 7}, 5: {1: 7}}, [(1, 1, 1, 6, H, "accepted")],
             throws={3: (1, 1, "technical"), 5: (1, 1, "technical")}, technicals={2: True, 4: True})  # noqa: E501  # fmt: skip
    assert points(g, 0, 1, "foul", True) == pytest.approx(-0.75)
    assert g.buckets["technical"][0] == pytest.approx(-0.75)


def test_ordinary_throws_after_a_foul_without_a_named_victim() -> None:
    events = [(2, 1, 700_000, "foul", A, 0, 0), (3, 1, 700_000, "free_throw", H, 1, 0),
              (5, 1, 700_000, "free_throw", H, 1, 0)]  # fmt: skip
    g = game(events, {2: {1: 6}, 3: {1: 1}, 5: {1: 1}}, [(1, 1, 1, 6, H, "accepted")], throws=TWO)
    trip = 2 * 0.75 + 0.25 * 0.1 * 1.1
    assert points(g, 1, 6, "foul", False) == pytest.approx(-(trip - 1) / 2)
    assert not [k for k in g.credits if k[2] == "expired"]


@pytest.mark.parametrize("split", [True, False])
def test_a_flagrant_keeps_the_possession(split: bool) -> None:
    """Whether or not the builder starts a new possession after the free throws."""
    events = [(2, 1, 700_000, "foul", A, 0, 0), (3, 1, 700_000, "free_throw", H, 1, 0),
              (5, 1, 700_000, "free_throw", H, 1, 0), (6, 1, 690_000, "shot", H, 2, 0)]  # fmt: skip
    rows = [(1, 1, 1, 6, H, "accepted"), (2, 1, 6, 7, H, "accepted")] if split else [(1, 1, 1, 7, H, "accepted")]  # noqa: E501  # fmt: skip
    g = game(events, {2: {1: 6, 2: 1}, 3: {1: 1}, 5: {1: 1}, 6: {1: 2}}, rows, {6: (2, 205)},
             throws={3: (1, 2, "kept"), 5: (2, 2, "kept")})  # fmt: skip
    assert points(g, 1, 6, "foul", False) == pytest.approx(-0.75)
    assert points(g, 0, 2, "quality", True) == pytest.approx((1 + 0.5 * MISS - 1) / 2)
    assert g.buckets["boundary"][0] == pytest.approx(0.5)  # only the opening possession


def test_a_kept_trip_followed_by_another_trip() -> None:
    events = [(2, 1, 700_000, "foul", A, 0, 0), (3, 1, 700_000, "free_throw", H, 1, 0),
              (4, 1, 700_000, "free_throw", H, 0, 0), (5, 1, 700_000, "rebound", H, 0, 0),
              (6, 1, 690_000, "foul", A, 0, 0), (7, 1, 690_000, "free_throw", H, 1, 0),
              (8, 1, 690_000, "free_throw", H, 1, 0)]  # fmt: skip
    g = game(events, {2: {1: 6, 2: 1}, 3: {1: 1}, 4: {1: 1}, 6: {1: 7, 2: 2}, 7: {1: 2}, 8: {1: 2}},
             [(1, 1, 1, 9, H, "accepted")],
             throws={3: (1, 2, "kept"), 4: (2, 2, "kept"), 7: (1, 2, "normal"), 8: (2, 2, "normal")})  # noqa: E501  # fmt: skip
    trip = 2 * 0.75 + 0.25 * 0.1 * 1.1
    assert points(g, 1, 6, "foul", False) == pytest.approx(-0.75)
    assert points(g, 1, 7, "foul", False) == pytest.approx(-(trip - 1) / 2)
    assert not [k for k in g.credits if k[2] == "rebound"]


def test_and_one_with_a_live_rebound() -> None:
    events = [(2, 1, 700_000, "shot", H, 2, 0), (3, 1, 700_000, "foul", A, 0, 0),
              (4, 1, 700_000, "free_throw", H, 0, 0), (5, 1, 699_000, "rebound", A, 0, 0)]  # fmt: skip
    g = game(events, {2: {1: 1}, 3: {1: 6, 2: 1}, 4: {1: 1}, 5: {1: 7}},
             [(1, 1, 1, 6, H, "accepted")], {2: (2, 205)}, throws={4: (1, 1, "normal")})  # fmt: skip
    assert points(g, 0, 1, "foul", True) == pytest.approx((0.75 + 0.25 * 0.11) / 2)
    assert points(g, 0, 1, "free_throw", True) == pytest.approx(0.11 - 0.75 - 0.25 * 0.11)
    assert points(g, 1, 7, "rebound", False) == pytest.approx(0.055)


def test_leftover_value_expires_only_with_the_period() -> None:
    events = [(2, 1, 700_000, "jump_ball", H, 0, 0), (3, 1, 690_000, "shot", A, 0, 2)]
    g = game(events, {3: {1: 7}}, [(1, 1, 1, 3, H, "accepted"), (2, 1, 3, 4, A, "accepted")],
             {3: (2, 205)})  # fmt: skip
    assert g.buckets["unresolved"][0] == pytest.approx(-1.0)
    assert not [k for k in g.credits if k[2] == "expired"]


def test_win_probability_stays_in_range_and_follows_the_shot() -> None:
    sharp = WinModel([0.0] * 11, [0.25] * 13, live.EDGES.tolist(), 0.0)
    book = _Ledger(sharp, RATES)
    book.margin, book.side = -1.0, 1
    seen = [book.chance_at(0, e) for e in np.linspace(0, 4, 41)]
    assert min(seen) >= 0 and max(seen) <= 1 and (np.diff(seen) >= 0).all()
    assert seen[20] == pytest.approx(sharp(1.0, 2880.0, -1, 0.0))
    g = game([(2, 1, 700_000, "shot", H, 2, 0)], {2: {1: 1}}, [(1, 1, 1, 3, H, "accepted")], {2: (2, 205)})  # noqa: E501  # fmt: skip
    book = _Ledger(WIN, RATES)
    book.side, book.left = 1, 700.0
    before = book.chance_at(2, 0.0) * 0.5 + 0.5 * book.chance_at(0, MISS)
    making = g.credits[0, 1, "making", True][1]
    assert making == pytest.approx(book.chance_at(2, 0.0) - before)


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
    throws = {"g": {6: (1, 2, "normal"), 7: (2, 2, "normal")}}
    r = actual.league_rates({"event": {"g": events}, "possession": {"g": rows}}, {}, throws)
    assert (r.free_throw, r.possession, r.second, r.board, r.board_free_throw) == (0.5, 1.0, 2.0, 0.5, 0.0)  # noqa: E501  # fmt: skip


def test_free_throw_labels() -> None:
    assert actual.throw_words("Free Throw 2 of 3") == (2, 3, "normal")
    assert actual.throw_words("Free Throw Technical") == (1, 1, "technical")
    assert actual.throw_words("Free Throw Clear Path 1 of 2") == (1, 2, "kept")
    assert actual.throw_words("Free Throw Flagrant 1 of 1") == (1, 1, "kept")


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
    rows = [actual.postgame(r) for r in actual.player_rows(g, 2021)]
    assert all(r["label"] == LABEL for r in rows)
    values = set(rows[0]) - set(actual.KEYS)
    assert len(values) == 22 and not set(pregame_field_names(values))
    for name in values:
        with pytest.raises(ValueError, match="not a forecast input"):
            assert_forecast_fields([name])
    assert is_disallowed_path("bil-frontier-out/794/postgame_season.csv")


def test_season_records_are_guarded_too() -> None:
    source = Path(actual.__file__).read_text()
    assert '"teams": "|".join' in source  # both of a traded player's teams, known only afterwards
    row = actual.postgame({"season": 2021, "player_id": "1", "teams": "1|2", "raw_net": 1.0})
    assert pregame_field_names(row) == ("season", "player_id")


def test_no_forecasting_module_imports_the_descriptive_ones() -> None:
    root = Path(actual.__file__).parents[1]
    barred = {"m12_actual", "m12_game_attribution", "m12_descriptive", "postgame_step"}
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
