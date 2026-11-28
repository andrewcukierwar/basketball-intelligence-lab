from pathlib import Path

import numpy as np
import pytest

from bil.models.rapm import expanded_score


def test_paired_game_draws_are_deterministic_and_keep_pairing() -> None:
    actual = np.array([1.0, -1.0, 3.0, 0.0])
    baseline = actual + 1.0
    result = expanded_score._comparison(baseline, actual, actual, np.array(["a", "a", "a", "b"]))
    for metric in result.values():
        assert metric["matched_10"] == 1.0
        assert metric["delta"] == -1.0
        assert metric["interval_95"] == [-1.0, -1.0]


def test_bad_receipt_refuses_before_opening_outcomes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "receipt.json").write_text("{}")
    monkeypatch.setattr(expanded_score, "verify_protocol", lambda *_: {})
    monkeypatch.setattr(
        expanded_score, "_evaluation_view", lambda *_, **__: pytest.fail("opened outcomes")
    )
    with pytest.raises(ValueError, match="unexpected registered digest"):
        expanded_score.score(tmp_path, tmp_path, "wrong-sha")


def test_conditional_history_keeps_registered_arm_order_and_uses_future_holdout() -> None:
    contrast = expanded_score.CONTRASTS[2014]
    assert contrast.added_season == 2012
    assert contrast.origin < contrast.evaluation
    assert tuple(contrast.checkpoints) == ("expanded_15", "conditional_16")
    y = np.array([1.0, 2.0])
    metrics = expanded_score._comparison(
        y, y + 1, y, np.array(["a", "b"]), ("expanded_15", "conditional_16")
    )
    assert metrics["rmse"]["expanded_15"] == 0.0
    assert metrics["rmse"]["conditional_16"] == 1.0
