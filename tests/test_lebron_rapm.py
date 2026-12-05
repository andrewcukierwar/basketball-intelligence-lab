"""Tests for the LEBRON prior-informed luck-adjusted RAPM (#317)."""

from __future__ import annotations

from datetime import date
from typing import Any

import numpy as np
import pytest

from bil.models.lebron import rapm
from bil.models.rapm.multiseason import build_matrix

START = date(2020, 10, 20).toordinal()


def _rows(
    n_days: int, per_day: int = 40, seed: int = 0, start: int = START, season: int = 2020
) -> rapm.Rows:
    """Random lineups of ten from a pool of twelve players."""
    rng = np.random.default_rng(seed)
    n = n_days * per_day
    day = np.repeat(np.arange(start, start + n_days), per_day).astype(np.int64)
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
        season=np.full(n, season, dtype=np.int64),
        day=day,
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


def _concat(first: rapm.Rows, second: rapm.Rows) -> rapm.Rows:
    both = [first, second]
    offense, defense = [], []
    for r in both:
        cols = r.design.players.indices.reshape(-1, 10)
        ids = np.array(r.design.player_ids)
        offense.append(ids[cols[:, :5]])
        defense.append(ids[cols[:, 5:] - r.design.size])
    return rapm.Rows(
        season=np.concatenate([r.season for r in both]),
        day=np.concatenate([r.day for r in both]),
        y={k: np.concatenate([r.y[k] for r in both]) for k in first.y},
        design=build_matrix(np.concatenate(offense), np.concatenate(defense)),
    )


def test_forecast_sets_hold_out_whole_dates_before_dev_end() -> None:
    start = date(2022, 10, 18).toordinal()
    rows = _rows(260, per_day=4, start=start, season=2022)
    end = rapm.DEV_END.toordinal()
    sets = rapm.forecast_sets(rows, [2022])
    assert sets
    for _, cutoff, hold in sets:
        days = rows.day[hold]
        assert days.min() >= cutoff and days.max() < min(cutoff + rapm.FORECAST_DAYS, end)
        # Whole dates: every row of a held-out date is held out.
        assert hold.size == int(np.isin(rows.day, np.unique(days)).sum())
    assert max(rows.day) >= end  # the synthetic season runs past DEV_END


def test_selection_ignores_rows_appended_after_development() -> None:
    start = date(2022, 10, 18).toordinal()
    dev = _rows(150, per_day=6, start=start, season=2022)
    later = _rows(30, per_day=6, seed=1, start=date(2023, 10, 24).toordinal(), season=2023)
    priors = _priors(dev, start + 149, season=2022, start=start)
    first = rapm.select_lambda(dev, priors, "classic", [2022])
    second = rapm.select_lambda(_concat(dev, later), priors, "classic", [2022])
    assert first["possessions"] > 0
    for target in rapm.TARGETS:
        assert first[target]["lambda"] == second[target]["lambda"]
        for lam, mse in first[target]["mse"].items():
            assert second[target]["mse"][lam] == pytest.approx(mse, rel=1e-9)


def _priors(
    rows: rapm.Rows, last_day: int, season: int = 2020, start: int = START
) -> rapm.PriorTable:
    table = object.__new__(rapm.PriorTable)
    ids = np.array(rows.design.player_ids, dtype=np.int64)
    table.desc = {
        "season_start_year": np.full(ids.size, season - 1, dtype=np.int64),
        "player_id": ids,
        **{f"{c}_ii_{s}": np.full(ids.size, 0.5) for c in rapm.CONFIGS for s in ("off", "def")},
    }
    days = np.arange(start, last_day + 1)
    asof: dict[str, Any] = {
        "season_start_year": np.full(days.size * ids.size, season, dtype=np.int64),
        "player_id": np.tile(ids, days.size),
        "game_id": np.repeat([f"g{d}" for d in days], ids.size),
        "game_date": np.repeat((days - date(1970, 1, 1).toordinal()), ids.size).astype(
            "datetime64[D]"
        ),
    }
    for c in rapm.CONFIGS:
        for s in ("off", "def"):
            asof[f"{c}_ii_{s}"] = np.tile(np.linspace(-1, 1, ids.size), days.size) + 0.01 * (
                np.repeat(days - start, ids.size)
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


def test_descriptive_sides_are_centered_on_season_possessions() -> None:
    rows = _rows(20)
    lambdas = {c: {t: 0.01 for t in rapm.TARGETS} for c in rapm.CONFIGS}
    out = rapm.descriptive(rows, _priors(rows, START + 19), lambdas, 365.0)
    weight = {s: np.asarray(out[f"poss_{s}"]) for s in ("off", "def")}
    for config in rapm.CONFIGS:
        for var in rapm.VARIANTS:
            for side in ("off", "def"):
                values = np.asarray(out[f"{config}_{var}_{side}"])
                assert float((values * weight[side]).sum()) == pytest.approx(0.0, abs=1e-6)


def test_variant_a_takes_offense_from_shooter_and_defense_from_team() -> None:
    rows = _rows(40, per_day=60, seed=3)
    rng = np.random.default_rng(4)
    design = rows.design
    ids = list(design.player_ids)
    m = design.size
    players = design.players.toarray()
    on_def_11 = players[:, m + ids.index(11)] != 0
    on_off_2 = players[:, ids.index(2)] != 0
    noise = rng.normal(0, 20, size=len(rows.day))
    shooter = 100.0 + 6.0 * on_off_2 + noise  # offense signal only
    team = 100.0 - 6.0 * on_def_11 + noise  # defense signal only: 11 allows 6 fewer
    for clock in ("season", "asof"):
        rows.y[f"shooter:{clock}"] = shooter
        rows.y[f"team:{clock}"] = team
        rows.y[f"padded:{clock}"] = 100.0 + noise
        rows.y[f"none:{clock}"] = 100.0 + noise
    lambdas = {c: {t: 0.001 for t in rapm.TARGETS} for c in rapm.CONFIGS}
    out = rapm.descriptive(rows, _priors(rows, START + 39), lambdas, 365.0)
    pid = np.asarray(out["player_id"])
    i2, i11 = int(np.flatnonzero(pid == 2)[0]), int(np.flatnonzero(pid == 11)[0])
    a_off, a_def = np.asarray(out["classic_A_off"]), np.asarray(out["classic_A_def"])
    b_def = np.asarray(out["classic_B_def"])  # defense from the shooter fit
    assert a_off[i2] > 3.0
    assert a_def[i11] > 3.0  # positive defense is good
    assert abs(b_def[i11]) < 2.0  # the shooter target carries no defensive signal


def test_select_half_life_prefers_short_memory_when_skill_changes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # One season whose star changes sign two-thirds of the way through.
    rows = _rows(240, per_day=80, seed=5)
    ids = list(rows.design.player_ids)
    on_off_2 = rows.design.players.toarray()[:, ids.index(2)] != 0
    late = rows.day >= START + 120
    shift = np.where(late & on_off_2, -16.0, 0.0)  # +4 becomes -12 per 100
    for key in rows.y:
        rows.y[key] = rows.y[key] + shift
    monkeypatch.setattr(rapm, "HALF_LIFE_SEASONS", (2020,))
    monkeypatch.setattr(rapm, "HALF_LIVES", (20.0, 1460.0))
    priors = _priors(rows, START + 239)
    lambdas = {t: 0.001 for t in rapm.TARGETS}
    out = rapm.select_half_life(rows, priors, lambdas)
    expected = sum(hold.size for _, _, hold in rapm.forecast_sets(rows, (2020,)))
    assert out["possessions"] == expected > 0
    assert set(out["mse"]) == {"20", "1460"}
    assert out["half_life_days"] == 20.0
    assert out["mse"]["20"] < out["mse"]["1460"]
