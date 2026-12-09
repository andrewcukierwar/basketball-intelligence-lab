"""Tests for the LEBRON v2 follow-up checks (#395)."""

from __future__ import annotations

from datetime import date

import numpy as np
import pytest
from test_lebron_rapm import START, _keyed, _priors, _rows, _two_seasons

from bil.models.lebron import followups, rapm


def _decayed(values: np.ndarray, days: np.ndarray, cutoff: int, half_life: float) -> float:
    return float(np.average(values, weights=0.5 ** ((cutoff - days) / half_life)))


def test_regular_season_level_ignores_playoff_rows() -> None:
    rows = _rows(20, per_day=5)
    playoff = rows.day >= START + 15
    cutoff = START + 20
    y = rows.y["none:asof"]
    expected = _decayed(y[~playoff], rows.day[~playoff], cutoff, 90.0)
    got = followups.candidate_level(rows, playoff, "recent_rs:90", cutoff, 2020, START)
    assert got == pytest.approx(expected)
    y[playoff] += 50.0  # playoff scoring does not move it
    assert followups.candidate_level(
        rows, playoff, "recent_rs:90", cutoff, 2020, START
    ) == pytest.approx(expected)


def test_start_blend_moves_from_the_season_start_prior_to_the_season() -> None:
    rows = _rows(30, per_day=10)
    rows.season[rows.day >= START + 10] = 2021
    playoff = (rows.day >= START + 8) & (rows.day < START + 10)
    first = START + 10
    y = rows.y["none:asof"]
    prior = _decayed(
        y[~playoff & (rows.day < first)], rows.day[~playoff & (rows.day < first)], first, 365.0
    )
    level = followups.candidate_level
    # Opening day: no current-season rows, so the level is the season-start prior.
    assert level(rows, playoff, "start:365:30000", first, 2021, first) == pytest.approx(prior)
    cutoff = START + 25
    own = (rows.season == 2021) & (rows.day < cutoff)
    w = 0.5 ** ((cutoff - rows.day[own]) / followups.CURRENT_HALF_LIFE)
    mean = float(np.average(y[own], weights=w))
    k = 100.0
    expected = (w.sum() * mean + k * prior) / (w.sum() + k)
    assert level(rows, playoff, f"start:365:{k:g}", cutoff, 2021, first) == pytest.approx(expected)
    # A huge k keeps the prior; the blend lies between the prior and the season's mean.
    assert level(rows, playoff, "start:365:1e12", cutoff, 2021, first) == pytest.approx(prior)
    assert min(prior, mean) <= expected <= max(prior, mean)
    with pytest.raises(ValueError, match="unknown"):
        level(rows, playoff, "recent:90", cutoff, 2021, first)


def test_level_check_is_aligned_and_ignores_rows_after_the_development_cutoff(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(rapm, "SELECT", {"classic": (2020,), "2026": (2020,)})
    monkeypatch.setattr(rapm, "TEST", (2021,))
    results = []
    for extra in (False, True):
        rows = _two_seasons(extra)
        priors = _priors(rows, date(2022, 1, 1).toordinal(), season=2021, start=START)
        results.append(followups.level_check(_keyed(rows), priors, 300.0, log=False))
    first, second = results
    assert first["selected"] in followups.CANDIDATES
    assert set(first["select_mse"]) == set(followups.CANDIDATES)
    for key in ("select_mse", "selected_minus_v2", "v2_minus_v1_reproduction", "promote"):
        assert first[key] == second[key]
    assert isinstance(first["promote"], bool)
    if first["selected"] == followups.REFERENCE:
        assert first["promote"] is False
    assert first["possessions"]["test"] > 0 and first["possessions"]["development_days_0_14"] > 0
    # The selected level is the selection-season MSE minimum.
    assert first["select_mse"][first["selected"]] == min(first["select_mse"].values())


def test_candidate_grid_contains_v2_and_is_preregistered() -> None:
    assert followups.REFERENCE in followups.CANDIDATES
    assert set(rapm.LEVELS) <= set(followups.CANDIDATES)
    assert len(followups.CANDIDATES) == len(set(followups.CANDIDATES)) == 4 + 3 + 6


@pytest.mark.parametrize(("ci", "expected"), [((-2.0, -1.0), True), ((1.0, 2.0), False)])
def test_promotion_follows_the_preregistered_rule(
    monkeypatch: pytest.MonkeyPatch, ci: tuple[float, float], expected: bool
) -> None:
    monkeypatch.setattr(rapm, "SELECT", {"classic": (2020,), "2026": (2020,)})
    monkeypatch.setattr(rapm, "TEST", (2021,))
    monkeypatch.setattr(
        rapm, "compare", lambda *a: {"delta": 0.0, "ci95_game": list(ci), "verdict": "x"}
    )
    rows = _two_seasons()
    priors = _priors(rows, date(2022, 1, 1).toordinal(), season=2021, start=START)
    out = followups.level_check(_keyed(rows), priors, 300.0, log=False)
    # Better everywhere promotes a non-reference selection; worse everywhere never promotes.
    assert out["promote"] is (expected and out["selected"] != followups.REFERENCE)
    # The reference itself is never promoted, even when every interval is "better".
    monkeypatch.setattr(followups, "REFERENCE", out["selected"])
    again = followups.level_check(_keyed(rows), priors, 300.0, log=False)
    assert again["selected"] == followups.REFERENCE and again["promote"] is False


@pytest.mark.parametrize(
    "failing", ["development", "test", "development_days_0_14", "test_days_0_14"]
)
def test_each_part_of_the_rule_can_block_promotion(
    monkeypatch: pytest.MonkeyPatch, failing: str
) -> None:
    """Better everywhere except one subset: worse overall, or not better in days 0-14."""
    monkeypatch.setattr(rapm, "SELECT", {"classic": (2020,), "2026": (2020,)})
    monkeypatch.setattr(rapm, "TEST", (2021,))
    rows = _two_seasons()
    priors = _priors(rows, date(2022, 1, 1).toordinal(), season=2021, start=START)
    keyed = _keyed(rows)
    base = followups.level_check(keyed, priors, 300.0, log=False)
    assert base["selected"] != followups.REFERENCE  # the toy data select a non-reference level
    sizes = base["possessions"]
    by_size = {n: k for k, n in sizes.items()}
    assert len(by_size) == len(sizes)  # each subset is identified by its size

    def compare(y, *a):  # type: ignore[no-untyped-def]
        subset = by_size[y.size]
        bad = [1.0, 2.0] if failing.endswith("0_14") else [0.5, 2.0]
        ci = bad if subset == failing else [-2.0, -1.0]
        return {"delta": 0.0, "ci95_game": ci, "verdict": "x"}

    monkeypatch.setattr(rapm, "compare", compare)
    assert followups.level_check(keyed, priors, 300.0, log=False)["promote"] is False
