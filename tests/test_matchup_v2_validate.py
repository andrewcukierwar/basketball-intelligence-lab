import importlib.util
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from bil.features.defensive_tracking_v2 import three_point_residual

_spec = importlib.util.spec_from_file_location(
    "matchup_v2_validate", Path(__file__).resolve().parents[1] / "scripts/matchup_v2_validate.py"
)
assert _spec is not None and _spec.loader is not None
_validator = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_validator)


def test_completed_k0_rejects_rows_on_the_target_cutoff(monkeypatch):
    boundary = date(2021, 7, 21)
    rows = SimpleNamespace(season=np.array([2020]), day=np.array([boundary.toordinal()]))
    monkeypatch.setattr(_validator, "assemble", lambda _: rows)
    with pytest.raises(ValueError, match="outside the completed season"):
        _validator.completed_k0_targets(None, 2020, boundary, (100, 100))


def test_three_point_residual_uses_the_same_attempts_and_shrinks_toward_zero():
    counts = pd.DataFrame(
        {
            "three_fgm": [2, 2, 0, np.nan, 2],
            "three_fga": [10, 5, 0, 10, 10],
            "expected_three_attempts": [10, 10, 0, 10, 10],
            "expected_three_makes": [4, 4, 0, 4, 2],
        }
    )
    actual = three_point_residual(counts, pseudo=50)
    assert actual.iloc[0] == pytest.approx(-2 / 60)
    assert actual.iloc[1:4].isna().all()
    assert actual.iloc[4] == 0


def test_opening_tuning_uses_earlier_targets_and_can_select_box_only():
    requests = pd.DataFrame({"feature": [1.0, 2.0], "exposure": [2000.0, 0.0]})
    first = pd.DataFrame(
        {"feature": [1.0] * 30, "exposure": [2000.0] * 30, "actual": 2.0, "box": 0.0}
    )
    for history in ([], [first]):
        delta, method = _validator.opening_correction(history, requests, ["feature"])
        np.testing.assert_array_equal(delta, [0.0, 0.0])
        assert method == {"method": "box_only", "tuning_folds": 0}

    delta, method = _validator.opening_correction([first, first], requests, ["feature"])
    np.testing.assert_allclose(delta, [2.0, 0.0])
    assert method["method"] == "chronological"
    assert method["tuning_folds"] == 1

    delta, method = _validator.opening_correction(
        [first, first.assign(actual=-2.0)], requests, ["feature"]
    )
    np.testing.assert_array_equal(delta, [0.0, 0.0])
    assert method == {"method": "box_only", "tuning_folds": 1}
