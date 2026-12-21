import itertools
from pathlib import Path

import pytest

from bil.evaluation import m12_pure_compare as compare
from bil.evaluation import m12_pure_families as pure


def test_shapley_splits_gain_and_is_additive() -> None:
    worth = {"core6": 1.0, "xrapm": 3.0, "sdv": 0.0}
    names = tuple(pure.FAMILY_ARMS)
    value = {
        frozenset(combo): sum(worth[n] for n in combo)
        for size in range(len(names) + 1)
        for combo in itertools.combinations(names, size)
    }
    assert pure.shapley(value, names)["main"] == pytest.approx(worth)


def test_gates_require_gain_interval_loss_and_bias() -> None:
    arm = {"margin_rmse": 14.0, "win_log_loss": 0.6, "bias_pred_minus_actual": 0.1, "win_bias": 0.0}
    cand = {**arm, "margin_rmse": 13.7}
    paired = {f"x_minus_{c}": {"delta_rmse": -0.3, "ci95": [-0.4, -0.2]} for c in compare.CONTROLS}
    cohort = {"arms": {"x": cand, **{c: arm for c in compare.CONTROLS}}, "paired": paired}
    card = {"gold": cohort, "silver": cohort}
    assert all(v["passed"] for v in compare.gates(card, "x").values())
    cand["win_bias"] = 0.05
    assert not any(v["passed"] for v in compare.gates(card, "x").values())


def test_suite_loader_rejects_other_objects(tmp_path: Path) -> None:
    path = tmp_path / "suite.pkl"
    path.write_bytes(b"\x80\x04]\x94.")
    with pytest.raises(ValueError, match="suite cache"):
        pure.load_suite(path)
