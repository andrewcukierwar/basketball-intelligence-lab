import pytest

from bil.models.rapm.final_history_selection import (
    FIXED_RIDGE,
    INNER_ORIGINS,
    InnerLoss,
    Specification,
    inner_grid,
    select_history,
)


def measurements():
    return {
        origin: {spec: InnerLoss(100 if origin == "2021-R1" else 1, 30.0) for spec in inner_grid()}
        for origin in INNER_ORIGINS
    }


def test_selection_pools_possessions_and_uses_registered_tie_order():
    results = measurements()
    earlier = Specification("W2", 4000, 4000)
    later = Specification("W2", 4000, 8000)
    fixed = Specification("W2", *FIXED_RIDGE)
    h365 = Specification("CAREER-H365", *FIXED_RIDGE)
    h730 = Specification("CAREER-H730", *FIXED_RIDGE)
    results["2021-R1"][earlier] = InnerLoss(100, 4.00001)
    results["2021-R1"][later] = InnerLoss(100, 4.0)
    results["2021-R1"][h365] = InnerLoss(100, 5.0)
    results["2021-R1"][h730] = InnerLoss(100, 4.99999)

    selected = select_history(results)
    assert selected.by_window["W2"] == earlier
    assert selected.by_window["W3"] == Specification("W3", *FIXED_RIDGE)
    assert selected.inner_mse[earlier] == pytest.approx((4.00001 + 7 * 30) / 107)
    assert selected.career_window == "CAREER-H365"

    results["2021-R1"][fixed] = InnerLoss(100, 4.00002)
    results["2021-R1"][h730] = InnerLoss(100, 3.0)
    selected = select_history(results)
    assert selected.by_window["W2"] == fixed
    assert selected.career_window == "CAREER-H730"


@pytest.mark.parametrize("ineligible", ["2021-P", "2023-R1", "2024-R4"])
def test_selection_refuses_an_unregistered_origin(ineligible):
    results = measurements()
    results[ineligible] = results["2021-R1"]
    with pytest.raises(ValueError, match="exactly the eight"):
        select_history(results)


def test_selection_requires_complete_common_finite_losses():
    results = measurements()
    spec = next(iter(results["2021-R1"]))
    results["2021-R1"][spec] = InnerLoss(99, 30.0)
    with pytest.raises(ValueError, match="common positive"):
        select_history(results)
    results["2021-R1"][spec] = InnerLoss(100, float("nan"))
    with pytest.raises(ValueError, match="nonfinite"):
        select_history(results)
    del results["2021-R1"][spec]
    with pytest.raises(ValueError, match="each registered"):
        select_history(results)
