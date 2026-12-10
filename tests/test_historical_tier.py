"""Bronze (historical_pbp) tier tests (#491): additive over M1, gold untouched."""

from __future__ import annotations

from pathlib import Path

import pytest

from bil.data import season_quality as sq
from bil.data.historical_tier import (
    BRONZE_START_YEARS,
    classify_bronze,
    require_bronze,
)
from bil.data.season_quality import M1Result


def make_m1(
    year: int,
    *,
    regular: tuple[int, int] = (1189, 1189),
    playoffs: tuple[int, int] = (71, 71),
    unresolved: int = 0,
    possessions: int = 225_687,
    invariants_failed: int | None = 0,
    hard_failures: list[str] | None = None,
) -> M1Result:
    def cov(season_type: str, expected: int, accepted: int) -> dict[str, object]:
        return {
            "season": f"{year}-{(year + 1) % 100:02d}",
            "season_type": season_type,
            "expected": expected,
            "accepted": accepted,
            "quarantined": expected - accepted,
            "coverage": accepted / expected if expected else float("nan"),
            "floor": sq.GAME_COVERAGE_FLOOR,
            "meets_floor": expected > 0 and accepted / expected >= sq.GAME_COVERAGE_FLOOR,
        }

    share = unresolved / possessions if possessions else float("nan")
    return M1Result(
        year=year,
        coverage=[cov("regular", *regular), cov("playoffs", *playoffs)],
        strata=[],
        unresolved=[
            {
                "season": f"{year}-{(year + 1) % 100:02d}",
                "season_type": "season",
                "possessions": possessions,
                "accepted": possessions - unresolved,
                "excluded": 0,
                "unresolved": unresolved,
                "unresolved_share": share,
                "limit": sq.UNRESOLVED_SEASON_LIMIT,
                "above_limit": share > sq.UNRESOLVED_SEASON_LIMIT,
            }
        ],
        invariants_failed=invariants_failed,
        original_failures=[],
        hard_failures=hard_failures or [],
        warnings=[],
    )


def test_2001_02_shape_is_bronze_eligible_but_not_gold() -> None:
    # 2001-02 two-rules build: 1152/1189 regular, 63/71 playoffs, 447/225687 unresolved.
    m1 = make_m1(
        2001,
        regular=(1189, 1152),
        playoffs=(71, 63),
        unresolved=447,
        hard_failures=["2001-02 regular: game coverage 96.9% below 97%"],
    )
    result = classify_bronze(m1)
    assert result.status == "bronze_eligible"
    assert result.eligible
    assert result.gold_revised_status == "fails_hard_limit"


def test_coverage_floor_is_per_type_not_pooled() -> None:
    # Exactly 85% regular passes; playoffs at 84.9% fails alone.
    exactly = classify_bronze(make_m1(1996, regular=(200, 170), playoffs=(100, 85)))
    assert exactly.status == "bronze_eligible"
    pooled = classify_bronze(make_m1(1996, regular=(200, 200), playoffs=(100, 84)))
    assert pooled.status == "bronze_ineligible"
    assert any("playoffs" in f for f in pooled.failures)


def test_unresolved_limit_boundary() -> None:
    at = classify_bronze(make_m1(2000, unresolved=1000, possessions=200_000))  # exactly 0.5%
    assert at.status == "bronze_eligible"
    over = classify_bronze(make_m1(2000, unresolved=1001, possessions=200_000))
    assert over.status == "bronze_ineligible"
    assert any("unresolved" in f for f in over.failures)


def test_hard_checks_gate_is_never_waived() -> None:
    assert classify_bronze(make_m1(1998, invariants_failed=None)).status == "bronze_unverified"
    failed = classify_bronze(make_m1(1998, invariants_failed=1))
    assert failed.status == "bronze_ineligible"
    with pytest.raises(ValueError, match="not bronze-eligible"):
        require_bronze(failed)


def test_year_gate_and_boundaries() -> None:
    assert classify_bronze(make_m1(1995)).status == "not_bronze_year"
    assert classify_bronze(make_m1(2003)).status == "not_bronze_year"
    assert classify_bronze(make_m1(1996)).status == "bronze_eligible"
    assert classify_bronze(make_m1(2002)).status == "bronze_eligible"
    assert BRONZE_START_YEARS == (1996, 1997, 1998, 1999, 2000, 2001, 2002)


def test_zero_expected_games_is_ineligible() -> None:
    result = classify_bronze(make_m1(1999, playoffs=(0, 0)))
    assert result.status == "bronze_ineligible"


def test_bronze_years_are_disjoint_from_gold_pins() -> None:
    from bil.models.rapm.multiseason import SEASON_PINS

    assert set(BRONZE_START_YEARS).isdisjoint(SEASON_PINS)


def test_explicit_none_and_negative_invariants_fail_closed() -> None:
    m1 = make_m1(1997)
    m1.coverage[0]["coverage"] = None  # type: ignore[typeddict-item]
    assert classify_bronze(m1).status == "bronze_ineligible"
    m1 = make_m1(1997, invariants_failed=-1)
    assert classify_bronze(m1).status == "bronze_ineligible"
    m1 = make_m1(1997)
    m1.unresolved[0]["unresolved_share"] = None  # type: ignore[typeddict-item]
    assert classify_bronze(m1).status == "bronze_ineligible"
    with pytest.raises(ValueError, match=r"\[0, 1\]"):
        classify_bronze(make_m1(1997), coverage_floor=1.5)


def test_duplicate_coverage_rows_keep_worst() -> None:
    m1 = make_m1(1998, regular=(200, 200))
    low = dict(m1.coverage[0])
    low["accepted"] = 100
    low["coverage"] = 0.5
    m1.coverage.append(low)
    result = classify_bronze(m1)
    assert result.status == "bronze_ineligible"


def test_bronze_requires_run_checks(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="requires --run-checks"):
        sq.run([], tmp_path / "out", bronze=True, run_checks=False)
    assert not (tmp_path / "out").exists()
