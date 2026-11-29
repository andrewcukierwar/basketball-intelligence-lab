import importlib
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
study = importlib.import_module("rapm_action_exposure_study")


def test_team_game_metric_sums_control_points_before_squaring():
    y = np.asarray([0.0, 100.0, 0.0, 100.0])
    rows = {
        "game_id": np.asarray([1, 1, 1, 2]),
        "offense_home": np.asarray([True, True, False, True]),
        "stable": y + [100, -100, 100, -100],
        "event": y.copy(),
        "clock": y.copy(),
        "event_fixed": y.copy(),
    }
    result = study._metrics(rows, y)
    assert result["games"] == 2
    assert result["team_games"] == 3
    assert result["arms"]["stable"]["team_game_rmse"] == pytest.approx(np.sqrt(2 / 3))
    assert result["arms"]["event"]["versus_stable"]["mse"]["interval_95"] == [-10000, -10000]


def test_score_rejects_unpinned_forecast_before_outcome_access(tmp_path, monkeypatch):
    (tmp_path / "receipt.json").write_text("{}")
    monkeypatch.setattr(study, "verify_protocol", lambda *_: {})
    monkeypatch.setattr(study, "outcomes", lambda *_: pytest.fail("outcomes opened"))
    with pytest.raises(ValueError, match="receipt digest"):
        study.score(tmp_path, tmp_path, "unverified", "protocol")
