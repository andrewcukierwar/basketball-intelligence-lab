"""Tests for the LEBRON prior-informed luck-adjusted RAPM (#317)."""

from __future__ import annotations

from datetime import date
from typing import Any

import numpy as np
import pytest

from bil.models.lebron import rapm
from bil.models.rapm.multiseason import build_matrix

START = date(2020, 10, 20).toordinal()


def _rows(n_days: int, per_day: int = 40, seed: int = 0) -> rapm.Rows:
    """Random lineups of ten from a pool of twelve players."""
    rng = np.random.default_rng(seed)
    n = n_days * per_day
    day = np.repeat(np.arange(START, START + n_days), per_day).astype(np.int64)
    # Draw row by row, so a longer history extends a shorter one with identical earlier rows.
    draws = np.empty((n, 10), dtype=np.int64)
    noise = np.empty(n)
    for i in range(n):
        draws[i] = rng.permutation(np.arange(1, 13))[:10]
        noise[i] = rng.normal(0, 30)
    offense, defense = np.sort(draws[:, :5], axis=1), np.sort(draws[:, 5:], axis=1)
    strength = {p: 0.0 for p in range(1, 13)}
    strength[2], strength[11] = 4.0, -3.0
    mean = np.array([sum(strength[p] for p in o) for o in offense])
    points = 100.0 + mean + noise
    y = {f"{t}:{c}": points.copy() for t in rapm.TARGETS for c in ("season", "asof")}
    return rapm.Rows(
        season=np.full(n, 2020, dtype=np.int64),
        day=day,
        game=(np.arange(n) // 10).astype(np.int64),
        y=y,
        design=build_matrix(offense, defense),
    )


def test_huge_penalty_returns_the_prior_and_offsets_are_signed() -> None:
    rows = _rows(5)
    index = np.arange(len(rows.day), dtype=np.int64)
    po = np.linspace(-2, 2, rows.design.size)
    pd = np.linspace(1, -1, rows.design.size)
    fit = rapm.fit_window(rows, index, np.ones(index.size), "none:season", po, pd, 1e9)
    np.testing.assert_allclose(fit.offense, po, atol=1e-5)
    np.testing.assert_allclose(fit.defense, pd, atol=1e-5)
    # Offsets: +offense prior, −defense prior.
    pred = rapm.predict_rows(rows, index[:1], po, pd, 0.0)
    o, d = rows.design.players[0].indices[:5], rows.design.players[0].indices[5:]
    assert pred[0] == pytest.approx(po[o].sum() - pd[d - rows.design.size].sum())


def test_fit_recovers_signal_and_centering_is_weighted() -> None:
    rows = _rows(60)
    index = np.arange(len(rows.day), dtype=np.int64)
    zero = np.zeros(rows.design.size)
    fit = rapm.fit_window(rows, index, np.ones(index.size), "none:season", zero, zero, 0.001)
    ids = list(rows.design.player_ids)
    o = rapm.centered(fit.offense, fit.off_weight)
    assert o[ids.index(2)] > 1.5 and o[ids.index(11)] < -1.0
    assert float((o * fit.off_weight).sum()) == pytest.approx(0.0, abs=1e-8)
    assert fit.league_mean == pytest.approx(float(rows.y["none:season"].mean()))


def test_decay_window_is_strictly_before_the_cutoff() -> None:
    rows = _rows(5)
    index, weights = rapm.decay(rows, START + 3, 365.0)
    assert set(rows.day[index].tolist()) == {START, START + 1, START + 2}
    assert weights[0] == pytest.approx(0.5 ** (3 / 365))
    late = START + rapm.WINDOW_DAYS + 1
    index, _ = rapm.decay(rows, late, None)
    assert rows.day[index].min() >= late - rapm.WINDOW_DAYS


def test_folds_keep_games_whole() -> None:
    rows = _rows(3)
    index = np.arange(len(rows.day), dtype=np.int64)
    folds = rapm._folds(rows, index)
    for g in np.unique(rows.game):
        assert np.unique(folds[rows.game == g]).size == 1
    assert set(folds.tolist()) == set(range(rapm.FOLDS))


def _priors(rows: rapm.Rows, last_day: int) -> rapm.PriorTable:
    table = object.__new__(rapm.PriorTable)
    ids = np.array(rows.design.player_ids, dtype=np.int64)
    table.desc = {
        "season_start_year": np.full(ids.size, 2019, dtype=np.int64),
        "player_id": ids,
        **{f"{c}_ii_{s}": np.full(ids.size, 0.5) for c in rapm.CONFIGS for s in ("off", "def")},
    }
    days = np.arange(START, last_day + 1)
    asof: dict[str, Any] = {
        "season_start_year": np.full(days.size * ids.size, 2020, dtype=np.int64),
        "player_id": np.tile(ids, days.size),
        "game_id": np.repeat([f"g{d}" for d in days], ids.size),
        "game_date": np.repeat((days - date(1970, 1, 1).toordinal()), ids.size).astype(
            "datetime64[D]"
        ),
    }
    for c in rapm.CONFIGS:
        for s in ("off", "def"):
            asof[f"{c}_ii_{s}"] = np.tile(np.linspace(-1, 1, ids.size), days.size) + 0.01 * (
                np.repeat(days - START, ids.size)
            )
    table.asof = asof
    return table


def test_asof_uses_only_earlier_rows_and_is_append_invariant() -> None:
    lambdas = {c: {t: 0.01 for t in rapm.TARGETS} for c in rapm.CONFIGS}
    short = _rows(6)
    first = rapm.asof_season(short, _priors(short, START + 5), 2020, lambdas, 365.0)
    longer = _rows(9)
    second = rapm.asof_season(longer, _priors(longer, START + 8), 2020, lambdas, 365.0)
    n = len(first["player_id"])
    assert len(second["player_id"]) > n
    for name, values in first.items():
        np.testing.assert_array_equal(np.asarray(second[name][:n]), np.asarray(values), name)
    # Opening day has no earlier rows: the published rating is the (pre-game) prior.
    opening = [i for i, d in enumerate(first["game_date"]) if d == date.fromordinal(START)]
    for i in opening:
        assert first["classic_A_off"][i] == first["classic_prior_off"][i]
        assert first["2026_N_def"][i] == first["2026_prior_def"][i]
    assert first["classic_window_poss"][opening[0]] == 0.0
    # Later days' windows grow by one day of rows.
    later = [i for i, d in enumerate(first["game_date"]) if d == date.fromordinal(START + 2)]
    assert first["classic_window_poss"][later[1]] > 0.0


def test_asof_priors_take_the_latest_row_on_or_before_the_cutoff() -> None:
    rows = _rows(4)
    table = _priors(rows, START + 3)
    tracker = rapm.AsofPriors(table, rows.design, "classic")
    off, _ = tracker.at(START + 2, 2020)
    expected = np.linspace(-1, 1, rows.design.size) + 0.02
    np.testing.assert_allclose(off, expected)
    # Before the season's first as-of row: the earlier season's descriptive prior.
    off, _ = tracker.at(START - 1, 2020)
    np.testing.assert_allclose(off, 0.5)


def test_monthly_cutoffs_stay_inside_development() -> None:
    rows = _rows(200, per_day=1)
    cutoffs = rapm._monthly_cutoffs(rows, 2020)
    assert cutoffs and all(date.fromordinal(c).day == 1 for c in cutoffs)
    assert min(cutoffs) > START + 14
    assert max(cutoffs) < min(int(rows.day.max()), rapm.DEV_END.toordinal())
