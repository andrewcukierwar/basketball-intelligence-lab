"""Clock, poisoning and future-identity checks for the EPM v2 runners (#438, addendum 1)."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from bil.features.box import Appearance
from bil.models.epm import v2_inputs
from bil.models.epm.v2_inputs import SeasonUniverse
from bil.models.epm.v2_run import DECAYS, V1, Arm, OriginForecast, daily_windows, fit_origin
from bil.models.expected_impact import SpmFit
from bil.models.rapm.final_history import WINDOWS
from bil.models.rapm.multiseason import Rows, build_matrix
from bil.models.spm import CODES, LinearPrior

SEASON = 2021
OPENING = date(SEASON, 10, 1)
FGA, STL = CODES.index("fga_per_36"), CODES.index("stl_per_36")
ARMS = (V1, Arm("raw", "CAREER-H365", 4000.0, 4000.0), Arm("raw", "W5-H730", 2000.0, 8000.0))
NEWCOMER = 99


def _spm() -> SpmFit:
    offense = LinearPrior((FGA,), np.array([10.0]), np.array([3.0]), np.array([1.5]), -0.5)
    defense = LinearPrior((STL,), np.array([1.0]), np.array([0.5]), np.array([0.8]), 0.2)
    return SpmFit((offense, defense), "fit-x", "contiguous@2021-07-21")


def _days() -> list[date]:
    earlier = [date(SEASON - 1, 12, 1) + timedelta(days=3 * i) for i in range(30)]
    season = [OPENING + timedelta(days=d) for d in (0, 1, 3, 4, 6, 9)]
    return [*earlier, *season]


def _universe(
    *, newcomer_from: date | None = None, box_poison_from: date | None = None, seed: int = 438
) -> SeasonUniverse:
    """Earlier rows carry outcomes; season rows hold NaN until revealed from ``truth``."""
    rng = np.random.default_rng(seed)
    offense, defense, day, game, truth = [], [], [], [], []
    for g, d in enumerate(_days()):
        for _ in range(12):
            players = rng.choice(np.arange(1, 13), 10, replace=False)
            if newcomer_from is not None and d >= newcomer_from:
                players[0] = NEWCOMER
            offense.append(players[:5])
            defense.append(players[5:])
            day.append(d.toordinal())
            game.append(g)
            truth.append(100.0 * rng.choice([0, 1, 2, 3]))
    n = len(truth)
    days = np.asarray(day, dtype=np.int64)
    season = days >= OPENING.toordinal()
    rows = Rows(
        season=np.where(season, SEASON, SEASON - 1),
        playoff=np.zeros(n, dtype=bool),
        day=days,
        game=np.asarray(game, dtype=np.int64),
        game_ids=tuple(f"g{i}" for i in range(len(_days()))),
        team_game=np.asarray(game, dtype=np.int64) * 2,
        possession_seq=np.arange(n),
        period=np.ones(n, dtype=np.int64),
        y=np.where(season, np.nan, np.asarray(truth)),
        offense=np.asarray(offense, dtype=np.int64),
        defense=np.asarray(defense, dtype=np.int64),
        context=np.column_stack([rng.normal(size=n), np.zeros(n)]),
        no_livedata=np.zeros(n, dtype=bool),
    )
    universe = SeasonUniverse.__new__(SeasonUniverse)
    universe.data, universe.season, universe.opening = None, SEASON, OPENING  # type: ignore[assignment]
    universe.rows = rows
    universe.design = build_matrix(rows.offense, rows.defense)
    universe.start = int(np.flatnonzero(season)[0])
    universe.days = (days[season] - date(1970, 1, 1).toordinal()).astype("datetime64[D]")
    universe.role = np.full(int(season.sum()), "regular")
    universe.revealed_through = None
    universe.raw_fit = _spm()
    universe.previous = []
    universe.current = [
        Appearance.from_record(
            {
                "game_id": f"00221{i:05d}",
                "game_date": d,
                "player_id": player,
                "team_id": 100,
                "opp_team_id": 200,
                "min": 36,
                "fga": int(5 + player + i % 3)
                + (40 if box_poison_from and d >= box_poison_from else 0),
                "stl": int(player % 3),
            }
        )
        for i, d in enumerate(_days())
        for player in range(1, 13)
    ]
    universe.raw_receipt = {}
    blocks = {"R1": OPENING, "R2": OPENING + timedelta(days=4), "R3": OPENING + timedelta(days=6)}
    blocks |= {"R4": OPENING + timedelta(days=9), "P": date(SEASON + 1, 4, 15)}
    universe.source = SimpleNamespace(  # type: ignore[assignment]
        registry={
            "origins": {f"{SEASON}-{b}": {"cutoff": c.isoformat()} for b, c in blocks.items()}
        }
    )
    universe.skills = None
    universe.view = None  # type: ignore[assignment]
    universe._truth = np.asarray(truth)[season]  # type: ignore[attr-defined]
    return universe


@pytest.fixture(autouse=True)
def _synthetic_outcomes(monkeypatch: pytest.MonkeyPatch) -> None:
    """Route ``reveal`` to the synthetic truth instead of the registered parquet."""
    current: dict[str, Any] = {}

    def subset(view: Any, keep: np.ndarray) -> np.ndarray:
        return keep

    def scored_points(path: Any, keep: np.ndarray, *_: Any) -> tuple[np.ndarray, None]:
        return current["universe"]._truth[keep], None

    monkeypatch.setattr(v2_inputs, "_model_path", lambda data, view: None)
    monkeypatch.setattr(v2_inputs, "_subset", subset)
    monkeypatch.setattr(v2_inputs, "_scored_points", scored_points)
    original = SeasonUniverse.reveal

    def reveal(self: SeasonUniverse, first: date, stop: date) -> np.ndarray:
        current["universe"] = self
        return original(self, first, stop)

    monkeypatch.setattr(SeasonUniverse, "reveal", reveal)


def _replay(universe: SeasonUniverse, through: date) -> list[tuple[date, OriginForecast]]:
    out = []
    for window in daily_windows(universe):
        if window.cutoff > through:
            break
        scored = universe.scored(window.cutoff, window.stop, window.role)
        out.append((window.cutoff, fit_origin(universe, window.cutoff, scored, ARMS)))
        universe.reveal(window.cutoff, window.stop)
    return out


def test_daily_calendar_opens_on_the_registered_opening_and_steps_by_played_day() -> None:
    universe = _universe()
    windows = daily_windows(universe)
    assert [w.cutoff for w in windows] == [d for d in _days() if d >= OPENING]
    assert all(w.stop == w.cutoff + timedelta(days=1) for w in windows)
    assert {w.anchor_block for w in windows} == {"R1", "R2", "R3", "R4", None}
    registry = universe.source.registry["origins"]
    registry[f"{SEASON}-R3"]["cutoff"] = (OPENING + timedelta(days=5)).isoformat()
    with pytest.raises(ValueError, match="without a daily origin"):
        daily_windows(universe)
    for window in windows:
        rows = universe.scored(window.cutoff, window.stop)
        assert np.all(universe.rows.day[rows] == window.cutoff.toordinal())


def test_outcome_clock_is_monotone_and_refuses_early_or_repeated_reveals() -> None:
    universe = _universe()
    first = OPENING + timedelta(days=1)
    with pytest.raises(ValueError, match="pre-season"):
        universe.reveal(OPENING - timedelta(days=1), OPENING)
    revealed = universe.reveal(OPENING, first)
    np.testing.assert_array_equal(
        universe.rows.y[revealed],
        universe._truth[revealed - universe.start],  # type: ignore[attr-defined]
    )
    assert np.isnan(universe.rows.y[universe.scored(first, None)]).all()
    with pytest.raises(ValueError, match="backwards"):
        universe.reveal(OPENING, first)
    # A response revealed out of order poisons the next origin's history, and is refused.
    late = universe.scored(OPENING + timedelta(days=4), None)
    universe.rows.y[late[0]] = 100.0
    with pytest.raises(ValueError, match="scored outcomes reached the fitter|already in history"):
        fit_origin(universe, first, universe.scored(first, first + timedelta(days=1)), ARMS)


def test_frozen_forecasts_are_bitwise_identical_when_later_rows_are_poisoned() -> None:
    cutoff = OPENING + timedelta(days=4)
    base = _replay(_universe(), cutoff)
    poisoned = _universe()
    # Perturb every unrevealed response and the lineups of every row after the scored window,
    # keeping the player set (and so the design columns) unchanged.
    poisoned._truth = poisoned._truth[::-1] + 100.0  # type: ignore[attr-defined]
    later = np.flatnonzero(poisoned.rows.day >= (cutoff + timedelta(days=1)).toordinal())
    rng = np.random.default_rng(7)
    shuffled = rng.permutation(later)
    poisoned.rows.offense[later] = poisoned.rows.offense[shuffled][:, ::-1]
    poisoned.rows.defense[later] = poisoned.rows.defense[shuffled]
    assert (
        poisoned.design.player_ids
        == build_matrix(poisoned.rows.offense, poisoned.rows.defense).player_ids
    )
    poisoned.design = build_matrix(poisoned.rows.offense, poisoned.rows.defense)
    # Only the first origin is unaffected by revealed truth; later origins see revealed
    # (perturbed) outcomes by design, so compare the opening forecasts and every rating
    # fitted before any perturbed outcome is revealed.
    first = _replay(poisoned, OPENING)
    (when, a), (_, b) = base[0], first[0]
    assert when == OPENING
    assert a.predictions.tobytes() == b.predictions.tobytes()
    for name, rating in a.ratings.items():
        other = b.ratings[name]
        assert rating.snapshot_id == other.snapshot_id
        assert rating.rating.tobytes() == other.rating.tobytes()


def test_forecasts_at_each_origin_ignore_outcomes_revealed_only_afterwards() -> None:
    cutoff = OPENING + timedelta(days=4)
    base = _replay(_universe(), cutoff)
    poisoned = _universe(box_poison_from=cutoff)
    # Perturb outcomes and box logs on or after the last origin: earlier origins are bitwise equal.
    late = poisoned.rows.day[poisoned.start :] >= cutoff.toordinal()
    poisoned._truth[late] += 300.0  # type: ignore[attr-defined]
    other = _replay(poisoned, cutoff)
    assert [c for c, _ in base] == [c for c, _ in other]
    for (_, a), (_, b) in zip(base, other, strict=True):
        assert a.audit == b.audit
        assert a.predictions.tobytes() == b.predictions.tobytes()
        for name in a.ratings:
            assert a.ratings[name].rating.tobytes() == b.ratings[name].rating.tobytes()


def test_future_only_identities_do_not_move_earlier_forecasts_or_ratings() -> None:
    late = OPENING + timedelta(days=6)
    base = _replay(_universe(), OPENING + timedelta(days=4))
    future = _replay(_universe(newcomer_from=late), OPENING + timedelta(days=4))
    assert NEWCOMER in _universe(newcomer_from=late).design.player_ids
    for (_, a), (_, b) in zip(base, future, strict=True):
        np.testing.assert_allclose(a.predictions, b.predictions, atol=1e-9, rtol=0)
        for name, rating in a.ratings.items():
            other = b.ratings[name]
            assert NEWCOMER not in other.player_ids
            np.testing.assert_array_equal(rating.player_ids, other.player_ids)
            np.testing.assert_allclose(rating.rating, other.rating, atol=1e-9, rtol=0)
            assert rating.snapshot_id == other.snapshot_id


def test_arm_names_round_trip_and_the_grid_has_seventy_cells() -> None:
    from bil.models.epm.v2_run import grid

    arms = grid()
    assert len(arms) == len(set(arms)) == 70
    assert all(Arm.parse(a.name) == a for a in arms)
    assert V1 in arms


def test_rows_dataclass_is_not_mutated_across_replays() -> None:
    universe = _universe()
    before = replace(universe.rows).offense.copy()
    _replay(universe, OPENING)
    np.testing.assert_array_equal(universe.rows.offense, before)


def test_registered_weights_are_finite_nonnegative_and_strictly_before_each_origin() -> None:
    universe = _universe()
    analysis = universe.analysis([])
    for cutoff in universe.daily_calendar():
        for window in DECAYS:
            index, weights = analysis.window(cutoff, WINDOWS[window])
            assert index.size and np.isfinite(weights).all() and (weights > 0).all()
            assert int(np.max(universe.rows.day[index])) < cutoff.toordinal()


def test_sparse_forecasts_match_a_dense_weighted_ridge_oracle() -> None:
    universe = _universe()
    _replay(universe, OPENING + timedelta(days=3))
    cutoff = OPENING + timedelta(days=4)
    scored = universe.scored(cutoff, cutoff + timedelta(days=1))
    arm = Arm("raw", "CAREER-H365", 4000.0, 2000.0)
    forecast = fit_origin(universe, cutoff, scored, [arm])
    analysis = universe.analysis([])
    prepared = universe.prepared(analysis, cutoff, ["raw"])["raw"]
    index, weight = analysis.window(cutoff, WINDOWS[arm.window])
    matrix = analysis.design.matrix
    shift = analysis.rows.context @ prepared.gamma + prepared.offset
    target = analysis.rows.y[index] - shift[index]
    root = np.sqrt(weight)
    ridge = np.r_[
        0.0,
        np.repeat(np.sqrt([arm.offense_ridge, arm.defense_ridge]), analysis.design.size),
    ]
    dense = np.vstack((matrix[index].toarray() * root[:, None], np.diag(ridge)))
    rhs = np.concatenate((target * root, np.zeros(ridge.size)))
    oracle = np.linalg.lstsq(dense, rhs, rcond=None)[0]
    expected = matrix[scored] @ oracle + shift[scored]
    np.testing.assert_allclose(forecast.predictions[:, 0], expected, atol=1e-6, rtol=0)
