"""Prior-history arms (#699)."""

from __future__ import annotations

from typing import Any

import pytest

from bil.evaluation import m12_prior_history as ph
from bil.models import m12_impact_v2 as v2


def test_prior_seasons_stop_before_the_residual_window() -> None:
    assert ph.ARMS["base"].seasons(2021) == v2.prior_seasons_for(2021)
    assert ph.ARMS["last_3"].seasons(2021) == (2016, 2017, 2018)
    for arm in ph.ARMS.values():
        assert max(arm.seasons(2020)) == 2020 - arm.start - 1


def test_prior_weight_is_restored_after_an_error() -> None:
    before = v2.PRIOR_WEIGHT_SCALE
    with pytest.raises(RuntimeError), ph.prior_weight(4000.0):
        assert v2.PRIOR_WEIGHT_SCALE == 4000.0
        raise RuntimeError
    assert before == v2.PRIOR_WEIGHT_SCALE


def test_combine_takes_each_factor_from_its_winner() -> None:
    made = ph.combine(["weight_4000", "start_3"])
    assert (made.last, made.era, made.weight, made.start) == (None, 6.0, 4000.0, 3)


def folds(change: dict[str, float]) -> dict[int, Any]:
    def arm(shift: float) -> dict[str, list[float]]:
        loss = [100.0 + shift] * 5
        return {"week": [0.0, 7, 14, 21, 28], "n": [10.0] * 5, "loss": loss, "prior_only": loss, "opening_n": [1.0] * 5, "opening_loss": loss}  # noqa: E501  # fmt: skip

    return {s: {a: arm(change.get(a, 0.0)) for a in ph.ARMS} for s in ph.CHOOSE}


def test_winners_need_a_clear_gain_and_ignore_later_seasons() -> None:
    data = folds({"start_3": -2.0, "start_1": -1.0, "weight_250": 1.0})
    data[2021] = folds({"last_1": -50.0})[2014]
    assert ph.winners(data) == ["start_3"]
    assert ph.contrast(data, ph.CHOOSE, "start_3", "base")["delta"] == pytest.approx(-0.2)
    # The lowest-error arm must itself be clear; a clear runner-up does not replace it.
    data[2014]["start_3"]["loss"] = [100.0, 100, 100, 100, -20]
    for s in ph.CHOOSE[1:]:
        data[s]["start_3"]["loss"] = [130.0, 100, 100, 100, 50]
    assert ph.winners(data) == []
    data[2014]["start_3"]["n"] = [9.0] * 5
    with pytest.raises(ValueError, match="different possessions"):
        ph.contrast(data, ph.CHOOSE, "start_3", "base")


def test_combined_needs_a_clear_confirmation() -> None:
    data = folds({})
    for s in (*ph.CHOOSE, *ph.CONFIRM):
        data[s] = folds({"base": 0.0})[2014]
        data[s]["combined"] = folds({"base": -1.0})[2014]["base"]
    assert ph.recommended(data)
    for s in ph.CONFIRM:
        data[s]["combined"] = data[s]["base"]
    assert not ph.recommended(data)
