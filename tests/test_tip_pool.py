"""Check frozen inputs and prior-date-only pooling."""

from pathlib import Path

import numpy as np
import pytest


@pytest.fixture
def model(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import tip_pool

    return tip_pool


def test_explicit_dated_refits(model):
    days = np.array([1, 1, 4, 9, 9, 1500, 1501])
    x = np.column_stack([np.arange(7), np.arange(7)[::-1]])
    y = np.array([10.0, 5, -4, 3, -2, 15, 2])
    sd = np.array([0.15, 0.5])
    pred, _ = model.combine(days, x, y, sd)
    for i, d in enumerate(days):
        past = days < d
        root_w = np.exp2((days[past] - d) / (8 * 365.25))
        a = np.vstack([np.diag(13 / sd), root_w[:, None] * x[past]])
        b = np.r_[0.0, 0.0, root_w * y[past]]
        assert pred[i] == pytest.approx(x[i] @ np.linalg.lstsq(a, b, rcond=None)[0])
    assert not pred[:2].any()
    y[3:] += 100
    other, _ = model.combine(days, x, y, sd)
    np.testing.assert_array_equal(pred[:5], other[:5])
    assert not np.allclose(pred[5:], other[5:])


def test_fail_closed_on_bad_lock_or_order(model, tmp_path):
    (tmp_path / "round8-schedule.csv").write_text("retired ledger")
    with pytest.raises(ValueError, match="unrecognized"):
        model.replay(tmp_path, 2024)
    with pytest.raises(ValueError, match="invalid order"):
        model.combine(np.array([2, 1]), np.ones((2, 1)), np.ones(2), np.ones(1))
