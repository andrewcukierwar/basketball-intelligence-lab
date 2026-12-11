import numpy as np
import pytest

from bil.evaluation import m11_final
from bil.evaluation import m11_final_supplement as supp


def test_pair_statistics_separates_residual_rating_and_prediction_correlations() -> None:
    rng = np.random.default_rng(0)
    y = rng.normal(100, 30, 2000)
    base = 100 + rng.normal(0, 3, 2000)
    signals = {"a": rng.normal(0, 2, 2000), "b": rng.normal(0, 2, 2000)}
    predictions = {n: base + s for n, s in signals.items()}
    out = supp.pair_statistics(y, predictions, signals)["a__b"]
    assert out["residual_correlation"] == pytest.approx(
        np.corrcoef(y - predictions["a"], y - predictions["b"])[0, 1]
    )
    assert out["rating_signal_correlation"] == pytest.approx(
        np.corrcoef(signals["a"], signals["b"])[0, 1]
    )
    # The shared head inflates the prediction correlation relative to the signal correlation.
    assert out["prediction_correlation"] > out["rating_signal_correlation"] + 0.3
    # Outcome noise dominates, so residuals are almost perfectly correlated.
    assert out["residual_correlation"] > 0.99
    gap = signals["a"] - signals["b"]
    assert out["mean_disagreement"] == pytest.approx(gap.mean())
    assert out["rms_disagreement"] == pytest.approx(np.sqrt(np.mean(gap**2)))
    assert out["sd_disagreement"] == pytest.approx(gap.std())


def test_role_signals() -> None:
    off = {"a": np.array([1.0, 2.0])}
    dfn = {"a": np.array([0.5, -1.0])}
    assert supp.role_signals(off, dfn, "total")["a"] == pytest.approx([1.5, 1.0])
    assert supp.role_signals(off, dfn, "offense_only")["a"] == pytest.approx([1.0, 2.0])
    assert supp.role_signals(off, dfn, "defense_only")["a"] == pytest.approx([0.5, -1.0])
    with pytest.raises(ValueError):
        supp.role_signals(off, dfn, "bench")


def test_component_swaps_keep_the_reference_component() -> None:
    rng = np.random.default_rng(1)
    n = 3000
    true_off, true_def = rng.normal(0, 2, n), rng.normal(0, 2, n)
    y = true_off + true_def + rng.normal(0, 5, n)
    base = np.zeros(n)
    offense = {"ref": true_off + rng.normal(0, 0.1, n), "good_def": rng.normal(0, 2, n)}
    defense = {"ref": rng.normal(0, 2, n), "good_def": true_def}
    clusters = {"game": np.repeat(np.arange(300), 10), "week": np.repeat(np.arange(10), 300)}
    out = supp.component_swaps(y, base, offense, defense, clusters, references=("ref",))
    good = out["ref"]["defense"]["good_def"]
    assert good["mse"]["delta"] < 0 and good["mse"]["ci95_game"][1] < 0
    assert good["var_mse"]["delta"] < 0
    bad = out["ref"]["offense"]["good_def"]
    assert bad["mse"]["ci95_game"][0] > 0
    assert set(out["ref"]["defense"]) == {"good_def"}


def test_common_panel_uses_one_intersection_while_per_arm_does_not() -> None:
    previous = {
        "a": {1: (1.0, 0.0, 1.0), 2: (2.0, 0.0, 2.0), 3: (3.0, 0.0, 3.0), 9: (9.0, 0.0, 9.0)},
        "b": {1: (1.0, 0.0, 1.0), 2: (2.0, 0.0, 2.0), 3: (3.0, 0.0, 3.0)},
    }
    current = {
        "a": {1: (1.0, 0.0, 1.0), 2: (2.0, 0.0, 2.0), 3: (3.0, 0.0, 3.0), 9: (-9.0, 0.0, -9.0)},
        "b": {1: (3.0, 0.0, 3.0), 2: (2.0, 0.0, 2.0), 3: (1.0, 0.0, 1.0)},
    }
    common = supp.common_panel(previous, current)
    assert common["players"] == 3
    assert common["arms"]["a"]["total"] == pytest.approx(1.0)
    assert common["arms"]["b"]["total"] == pytest.approx(-1.0)
    assert common["arms"]["a"]["defense"] is None
    assert common["ranking_by_total"] == ["a", "b"]
    per_arm = supp.per_arm_panel(previous, current)
    assert per_arm["a"]["players"] == 4 and per_arm["a"]["total"] < 0
    assert per_arm["b"]["players"] == 3


def arc_results(low: float, high: float) -> dict[str, object]:
    entry = {
        "calibrated": {"delta": (low + high) / 2, "ci95_game": [low, high]},
        "demeaned": {"delta": 0.3, "ci95_game": [-1.0, 1.0]},
        "matched": {"delta": -2.0, "ci95_game": [-3.0, -1.0]},
    }
    return {
        "ablation_paired_possessions": {
            m11_final.GOLD: {"arc_vs_arc_box_reg": entry},
            m11_final.SILVER: {"arc_vs_arc_box_reg": entry},
        }
    }


def test_arc_correction_applies_the_registered_rule() -> None:
    orthogonal = {"arc": {"orthogonal": True}}
    out = supp.arc_correction(arc_results(-2.44, 0.58), orthogonal)
    assert not out["ablation_gain"] and out["verdict"] == "test_in_m12"
    assert "-0.93 [-2.44, +0.58]" in out["ablation"]
    assert "+0.65" in out["historical_ablation"]
    assert supp.arc_correction(arc_results(-2.0, -0.5), orthogonal)["verdict"] == "promote"
    none = supp.arc_correction(arc_results(-1.0, 1.0), {"arc": {"orthogonal": False}})
    assert none["verdict"] == "do_not_promote"


def test_historical_gap_matches_the_frozen_prediction_correlation_field() -> None:
    rng = np.random.default_rng(2)
    y = rng.normal(size=500)
    base = rng.normal(size=500)
    signals = {n: rng.normal(size=500) for n in ("darko_dpm", "xpm")}
    current = {
        role: supp.pair_statistics(y, {n: base + s for n, s in signals.items()}, signals)
        for role in supp.ROLES
    }
    corr = current["total"]["darko_dpm__xpm"]["prediction_correlation"]
    frozen = {
        "possessions": 500,
        **{
            role: {"versus": {"darko_dpm": {"xpm": {"signal_correlation": corr}}}}
            for role in supp.ROLES
        },
    }
    assert supp.historical_gap(frozen, current) == pytest.approx(0.0, abs=1e-12)
