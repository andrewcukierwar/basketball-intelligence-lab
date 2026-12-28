"""Crew means, sign stability and the refit order of the Tier 1 bundle, on invented games."""

import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import m15_context_bundle as b  # noqa: E402

GAMES = ["1", "2", "3", "4"]
CREWS = {"1": [7, 8], "2": [7], "3": [7, 9], "4": [8]}


def test_a_crew_knows_only_earlier_days():
    got = b.crew_means(GAMES, [1, 1, 2, 3], CREWS, [6.0, 3.0, 100.0, 5.0], shrink=1.0)
    # Official 7 had 6 and 3 on day one; 9 is new; 8 had 6 only.
    assert got.tolist() == [0.0, 0.0, pytest.approx((9 / 3 + 0) / 2), pytest.approx(6 / 2)]
    later = b.crew_means(GAMES, [1, 1, 2, 3], CREWS, [6.0, 3.0, -100.0, 50.0], shrink=1.0)
    assert later[:3].tolist() == got[:3].tolist()


def test_unknown_misses_and_crews_count_for_nothing():
    got = b.crew_means(GAMES, [1, 1, 2, 3], {"3": [7]}, [np.nan] * 4)
    assert not got.any()
    with pytest.raises(ValueError, match="order of date"):
        b.crew_means(GAMES, [2, 1, 1, 1], CREWS, [0.0] * 4)


def test_a_weight_that_turns_is_unstable_unless_it_is_idle():
    def states(*values):
        return {s: SimpleNamespace(names=("x",), coeff=np.array([[v], [0.0]]))
                for s, v in enumerate(values)}  # fmt: skip

    extra = {"x": np.stack([[2.0, 0.0, -2.0], [0.0] * 3], 1)}
    for values, stable in (((1, 1, 2), True), ((1, -1, 1), False), ((1, -0.001, 1), True)):
        said = b.weights(states(*values), extra, ("x",), (0, 1, 2))
        assert said["x:margin"]["stable"] is stable and "x:total" not in said
    assert said["x:margin"]["points"] == [2.0, -0.002, 2.0]


def test_the_rule_reads_the_upper_ends():
    good = {"margin": [0, -1, 0.01], "total": [0, -1, 0.04], "log_loss": [0, -1, 0.0009]}
    assert b.passes({"regular": good})
    for kind in good:
        assert not b.passes({"regular": good | {kind: [-1, -2, 0.06]}})


def test_a_monthly_refit_learns_only_from_earlier_months(monkeypatch):
    seen = {}
    monkeypatch.setattr(
        b, "fit_h2_head_with_states", lambda **held: seen.update(held) or (None, None, {})
    )
    months = np.array([5, 6, 6, 10, 11])  # a season ends in June and the next starts in October
    inputs = {"seasons": np.array([2023, 2023, 2023, 2024, 2024])}
    b.fit(inputs, {}, (), months)
    for i, stand_in in enumerate(seen["seasons"]):
        assert stand_in in seen["eval_seasons"]
        # The head trains on lower stand-ins: exactly the games of earlier months.
        assert (seen["seasons"] < stand_in).tolist() == (months < months[i]).tolist()
    assert seen["seasons"].max() == 2024  # never past the season the head admits
    with pytest.raises(ValueError, match="order of date"):
        b.fit(inputs, {}, (), months[::-1])
