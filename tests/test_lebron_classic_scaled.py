"""Tests for the experimental scaled classic box prior (#384)."""

from __future__ import annotations

import numpy as np
import pytest

from bil.models.lebron import classic_scaled as cs


def test_slope_is_weighted_least_squares_through_the_origin() -> None:
    x = np.array([1.0, 2.0, -1.0, np.nan])
    y = np.array([0.5, 1.2, -0.4, 9.0])
    w = np.array([1.0, 3.0, 2.0, 5.0])
    ok = slice(0, 3)
    expected = (w[ok] * x[ok] * y[ok]).sum() / (w[ok] * x[ok] ** 2).sum()
    assert cs.slope(x, y, w) == pytest.approx(expected)
    with pytest.raises(ValueError, match="no weighted prior variation"):
        cs.slope(np.zeros(3), np.ones(3), np.ones(3))


def _desc(rows: list[tuple[int, int, float]]) -> dict[str, np.ndarray]:
    out: dict[str, np.ndarray] = {
        "season_start_year": np.array([r[0] for r in rows]),
        "player_id": np.array([r[1] for r in rows]),
    }
    for v in cs.VARIANTS:
        for side in cs.SIDES:
            out[f"classic_{v}_{side}"] = np.array([r[2] for r in rows])
    return out


def test_scalars_are_dated_to_origins_closing_the_previous_season() -> None:
    desc = _desc([(2010, 1, 2.0), (2010, 2, -2.0), (2011, 1, 4.0), (2011, 2, -4.0)])
    # The 2010 targets are half the prior; the 2011 targets are equal to it.
    targets = {
        "extended@2011-06-01": {
            (2010, 1): (1.0, 1.0, 100.0, 100.0),
            (2010, 2): (-1.0, -1.0, 100.0, 100.0),
        },
        "extended@2012-06-01": {
            (2010, 1): (1.0, 1.0, 100.0, 100.0),
            (2010, 2): (-1.0, -1.0, 100.0, 100.0),
            (2011, 1): (4.0, 4.0, 100.0, 100.0),
            (2011, 2): (-4.0, -4.0, 100.0, 100.0),
        },
    }
    closes = {"extended@2011-06-01": 2010, "extended@2012-06-01": 2011}
    fits = cs.fit_scalars(desc, targets, closes, [2010, 2011, 2012])
    assert fits[2010]["origin"] is None and fits[2010]["scalars"]["ii"] == [1.0, 1.0]
    assert fits[2011]["origin"] == "extended@2011-06-01"
    assert fits[2011]["scalars"]["ii"] == pytest.approx([0.5, 0.5])
    # 2012 uses the origin closing 2011, never a later one.
    expected = (2 * 1 * 100 * 2 + 4 * 4 * 100 * 2) / (4 * 100 * 2 + 16 * 100 * 2)
    assert fits[2012]["scalars"]["i"] == pytest.approx([expected, expected])
    with pytest.raises(ValueError, match="after 2022-23"):
        cs.fit_scalars(desc, targets, {**closes, "extended@2024-06-01": 2023}, [2010])
    with pytest.raises(ValueError, match="dated on or after 2023-07-01"):
        cs.fit_scalars(desc, targets, {**closes, "extended@2023-07-01": 2022}, [2010])


def test_scaling_multiplies_only_the_classic_columns_by_season() -> None:
    table = {
        "season_start_year": np.array([2010, 2011]),
        "player_id": np.array([1, 1]),
        **{
            f"{c}_{v}_{s}": np.array([2.0, 2.0])
            for c in ("classic", "2026")
            for v in cs.VARIANTS
            for s in cs.SIDES
        },
    }
    fits = {
        2010: {"scalars": {v: [0.5, 0.25] for v in cs.VARIANTS}},
        2011: {"scalars": {v: [1.0, 1.0] for v in cs.VARIANTS}},
    }
    out = cs._scaled(table, fits)
    np.testing.assert_allclose(out["classic_ii_off"], [1.0, 2.0])
    np.testing.assert_allclose(out["classic_iii_def"], [0.5, 2.0])
    np.testing.assert_allclose(out["2026_ii_off"], [2.0, 2.0])


def test_gap_arms_use_each_configuration_s_frozen_lambda() -> None:
    from bil.models.lebron import classic_scaled_eval as ev
    from bil.models.lebron import penalty

    assert ev._gap_arms("2026_v3_ii")["frozen"] == f"scaled:{penalty.FROZEN['2026']:g}|window"
    assert ev._gap_arms("scaled_ii")["frozen"] == f"scaled:{penalty.FROZEN['classic']:g}|window"
    assert ev._gap_arms("scaled_ii")["fixed"] == ev._gap_arms("2026_v3_ii")["fixed"]
