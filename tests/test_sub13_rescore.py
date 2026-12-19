"""Synthetic checks for the independent #729 scorer."""

import sys
from pathlib import Path

import pytest

np = pytest.importorskip("numpy")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import sub13_rescore as audit  # noqa: E402


def test_alignment_excludes_playoffs_preserves_order_and_requires_exact_labels():
    fixture = {
        "playoff": np.array([False, True, False]),
        "game_id": [1, 2, 3],
        "season": [2023] * 3,
        "day": [1, 2, 3],
        "margin": [-4, 5, 6],
    }
    first = {"game_id": 3, "day": "0001-01-03", "season": 2023, "margin": 6}
    last = {"game_id": 1, "day": "0001-01-01", "season": 2023, "margin": -4}
    assert audit.align([first, last], fixture).tolist() == [2, 0]
    for change in (
        {"game_id": 1},
        {"game_id": 2},
        {"day": last["day"]},
        {"season": 2024},
        {"margin": -6},
    ):
        with pytest.raises(ValueError):
            audit.align([first | change, last], fixture)


def test_development_requires_both_seasons_and_breaks_ties_in_order():
    dev = {"scores": {}, "minutes": {}}
    for year in ("2021", "2022", "pooled"):
        dev["minutes"][year] = {
            "arms": {
                a: {"mae": value}
                for a, value in {"pure39": 7, "out": 6, "weighted": 6, "return": 5}.items()
            }
        }
        dev["scores"][year] = {
            a: {"margin_rmse": value, "win_log_loss": 0.6}
            for a, value in {"minutes": 13, "rotation": 13, "b": 14}.items()
        }
    dev["minutes"]["2021"]["arms"]["return"]["mae"] = 7
    assert audit.development(dev) == ("out", "minutes")
    dev["scores"]["2022"]["minutes"]["margin_rmse"] = 14
    dev["scores"]["pooled"]["rotation"]["win_log_loss"] = 0.60101
    assert audit.development(dev) == ("out", "b")


def test_bootstrap_matches_direct_draws_across_sunday_monday_and_unequal_weeks():
    squared = np.array([[1, 4], [4, 1], [9, 16]])
    count, draws = audit.bootstrap(squared, np.array([8, 7, 1]))
    assert count == 2
    # Ordinals 1 and 7 share the earlier week. Each occurrence contributes two games.
    first = (np.random.default_rng(535).integers(0, 2, (10_000, 2)) == 0).sum(axis=1)[:, None]
    expected = np.sqrt((first * [13, 17] + (2 - first) * [1, 4]) / (2 + first))
    np.testing.assert_array_equal(draws.T, expected)
    count, draws = audit.bootstrap(squared)
    assert count == 3
    ids = np.random.default_rng(535).integers(0, 3, (10_000, 3))
    np.testing.assert_array_equal(draws.T, np.sqrt(squared[ids].mean(axis=1)))


def test_margin_and_probability_scores_and_calibration_check():
    actual = np.array([1, -1, -1, -1, -1, 1, 1, 1])
    pair = np.column_stack((actual + 2, [0.25] * 4 + [0.75] * 4))
    diagnostic = {"n": 8, "intercept": 0, "slope": 1}
    score = audit.score(actual, pair, diagnostic)
    assert score["bias_pred_minus_actual"] == score["margin_rmse"] == 2
    assert score["win_brier"] == 0.1875
    assert score["win_log_loss"] == pytest.approx(-0.75 * np.log(0.75) - 0.25 * np.log(0.25))
    with pytest.raises(ValueError, match="reliability"):
        audit.score(actual, pair, diagnostic | {"slope": 0.8})


def test_each_safety_hurdle_and_both_references_must_pass():
    control = {"margin_rmse": 14, "win_log_loss": 0.6}
    candidate = {
        "margin_rmse": 13.86,
        "win_log_loss": 0.601,
        "bias_pred_minus_actual": -1,
        "win_bias": 0.02,
    }
    assert all(audit.gates(candidate, control, -1e-9, 0.95).values())
    worse = {
        "margin_rmse": 13.860001,
        "win_log_loss": 0.601001,
        "bias_pred_minus_actual": -1.00001,
        "win_bias": 0.02001,
    }
    assert not any(audit.gates(worse, control, 0, 0.94999).values())
    scopes = {k: {"failed": {"ten": [], "matched": []}} for k in ("gold", "silver")}
    assert audit.decision(True, scopes) == "offline_advance"
    assert audit.decision(False, scopes) == "retain"
    scopes["silver"]["failed"]["matched"] = ["relative_gain"]
    assert audit.decision(True, scopes) == "retain"


def test_seal_and_reported_gate_tampering_fail_closed(tmp_path):
    path = tmp_path / "decision.json"
    path.write_text("{}")
    with pytest.raises(ValueError, match="SHA-256"):
        audit.read_sealed(path, "0" * 64)
    with pytest.raises(ValueError, match="matched.hurdles.support"):
        audit.compare({"hurdles": {"support": False}}, {"hurdles": {"support": True}}, "matched")
