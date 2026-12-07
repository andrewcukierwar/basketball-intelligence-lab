"""Tests for the xPM time-decayed game-state RAPM (#353). Synthetic data only."""

from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pytest

from bil.models.xpm import rapm as xr

DEV = xr.DEV_END


def synthetic_rows(
    start: date, days: int, seed: int = 0, per_day: int = 40, extra_after: int = 0
) -> xr.XpmRows:
    """Possessions among 14 players over consecutive days; month offsets in the target."""
    rng = np.random.default_rng(seed)
    n = (days + extra_after) * per_day
    day = np.repeat(np.arange(days + extra_after), per_day) + start.toordinal()
    off = np.empty((n, 5), dtype=np.int64)
    dfn = np.empty((n, 5), dtype=np.int64)
    for i in range(n):
        p = rng.permutation(14)[:10] + 100
        off[i], dfn[i] = p[:5], p[5:]
    effect = np.linspace(-3, 3, 14)
    y = (
        50.0 * np.array([date.fromordinal(int(d)).month for d in day])
        + effect[off - 100].sum(1)
        - effect[dfn - 100].sum(1)
        + rng.normal(0, 5, n)
    )
    months = np.array([date.fromordinal(int(d)).month for d in day])
    season = np.array([date.fromordinal(int(d)).year for d in day])
    season = np.where(months >= 7, season, season - 1)
    playoff = np.zeros(n, dtype=bool)
    controls = {c: np.zeros(n) for c in (*xr.FULL_CONTROLS, *xr.EXTRA_COLUMNS)}
    controls["offense_home"] = rng.choice([-1.0, 1.0], n)
    controls["margin_clipped"] = rng.normal(0, 5, n)
    return xr.XpmRows(
        season.astype(np.int64),
        playoff,
        day.astype(np.int64),
        xr.cell_keys(season.astype(np.int64), months.astype(np.int64), playoff),
        {c: y.copy() for c in xr.TARGET_COLUMNS},
        controls,
        off,
        dfn,
    )


def test_cell_keys_are_chronological_and_playoffs_separate() -> None:
    assert xr.cell_key(2022, 10, False) < xr.cell_key(2022, 12, False)
    assert xr.cell_key(2022, 12, False) < xr.cell_key(2022, 1, False)
    assert xr.cell_key(2022, 4, False) < xr.cell_key(2022, 4, True)
    assert xr.cell_key(2022, 6, True) < xr.cell_key(2023, 10, False)


def test_decay_weights_use_only_strictly_earlier_rows_within_the_age_cap() -> None:
    cutoff = date(2022, 12, 1)
    day = np.array([cutoff.toordinal() - a for a in (-3, 0, 1, 365, 1825, 1826)], dtype=np.int64)
    w = xr.decay_weights(day, cutoff, 365.0)
    assert list(w[:2]) == [0.0, 0.0]
    assert w[2] == pytest.approx(0.5 ** (1 / 365))
    assert w[3] == pytest.approx(0.5)
    assert w[4] > 0 and w[5] == 0
    assert np.all(xr.decay_weights(day, cutoff, None)[2:5] == 1.0)


def test_forecast_intercept_rule() -> None:
    def fit(keys: list[int]) -> xr.WindowFit:
        z = np.zeros(1)
        return xr.WindowFit(
            0, "xpm", (), z, {k: float(i) for i, k in enumerate(keys)}, z, z, z, 1, 1.0
        )

    f = fit([xr.cell_key(2021, 4, False), xr.cell_key(2021, 5, True), xr.cell_key(2022, 10, False)])
    # fitted month: its own intercept
    assert xr.intercept_for(f, 2022, 10, False) == 2.0
    # unfitted month of the same season: latest earlier fitted regular cell of that season
    assert xr.intercept_for(f, 2022, 12, False) == 2.0
    # first month of a season with nothing yet fitted: previous season's last regular cell
    assert xr.intercept_for(f, 2023, 11, False) == 2.0
    g = fit([xr.cell_key(2021, 3, False), xr.cell_key(2021, 4, False), xr.cell_key(2021, 5, True)])
    assert xr.intercept_for(g, 2022, 10, False) == 1.0  # never the playoff cell
    # playoffs: own cell when fitted, else the season's last regular cell
    assert xr.intercept_for(g, 2021, 5, True) == 2.0
    assert xr.intercept_for(g, 2021, 6, True) == 2.0
    assert xr.intercept_for(fit([xr.cell_key(2021, 4, False)]), 2021, 5, True) == 0.0


def test_month_intercepts_are_recovered_and_players_stay_centered() -> None:
    rows = synthetic_rows(date(2021, 10, 20), 100)
    design = xr.make_design(rows)
    fit = xr.fit_cutoff(
        rows, design, date(2022, 2, 1), xr.ARMS["xpm"], None, 10.0, 10.0, window=None
    )
    assert fit is not None
    got = {k: v for k, v in fit.intercepts.items()}
    for key, value in got.items():
        month = (key % 100 + 10 - 1) % 12 + 1
        assert value == pytest.approx(50.0 * month, abs=1.5)
    assert abs(fit.offense[fit.exposure > 0].mean()) < 1e-6


def test_later_games_cannot_change_an_earlier_fit() -> None:
    full = synthetic_rows(date(2021, 10, 20), 120)
    cutoff = date(2022, 1, 1)
    keep = full.day < cutoff.toordinal()
    assert keep.sum() < len(full)
    truncated = full.subset(keep)
    a = xr.fit_cutoff(full, xr.make_design(full), cutoff, xr.ARMS["xpm"], 90.0, 50.0, 50.0)
    c = xr.fit_cutoff(
        truncated, xr.make_design(truncated), cutoff, xr.ARMS["xpm"], 90.0, 50.0, 50.0
    )
    assert a is not None and c is not None
    assert a.rows == c.rows == int(keep.sum())
    assert np.allclose(a.offense, c.offense, atol=1e-8)
    assert np.allclose(a.defense, c.defense, atol=1e-8)
    assert a.intercepts.keys() == c.intercepts.keys()
    for k in a.intercepts:
        assert a.intercepts[k] == pytest.approx(c.intercepts[k], abs=1e-8)


def test_m60_window_is_inside_the_season_and_pre_cutoff() -> None:
    rows = synthetic_rows(date(2021, 10, 20), 120)
    design = xr.make_design(rows)
    opener = date(2021, 12, 1)
    assert xr.fit_m60(rows, design, opener, opener, xr.ARMS["xpm"], 10.0, 10.0) is None
    fit = xr.fit_m60(rows, design, date(2022, 1, 10), opener, xr.ARMS["xpm"], 10.0, 10.0)
    assert fit is not None
    # window is [max(d - 60, opener), d) = [Dec 1, Jan 10): 40 days of rows
    assert fit.rows == 40 * 40
    early = xr.fit_m60(rows, design, date(2021, 12, 3), opener, xr.ARMS["xpm"], 10.0, 10.0)
    assert early is not None and early.rows == 2 * 40


def test_selection_refuses_rows_after_the_development_end() -> None:
    rows = synthetic_rows(DEV - timedelta(days=10), 20)
    with pytest.raises(ValueError, match="before 2023-07-01"):
        xr.select_hyperparameters(rows, half_lives=(90.0,))


def test_weekly_cutoffs_start_at_the_opener() -> None:
    cuts = xr.weekly_cutoffs(date(2022, 10, 18), date(2022, 11, 10))
    assert cuts[0] == date(2022, 10, 18)
    assert [b - a for a, b in zip(cuts, cuts[1:], strict=False)] == [timedelta(days=7)] * 3
