from datetime import date

import numpy as np
import pytest

from bil.data.pilot_sources import sha256_file
from bil.models.skill_age_era_outer import ARMS, CODES
from bil.models.skill_age_era_score import _frozen, _paired


def test_cluster_delta_uses_exposure_and_common_draws():
    weight = np.broadcast_to(np.array([[1.0], [2.0]]), (2, len(CODES)))
    loss = np.zeros((2, len(CODES), len(ARMS)))
    loss[0, :, 1] = 1
    loss[1, :, 1] = 6
    result = _paired(loss, weight, np.array(["game1", "game2"]))
    assert result["age vs baseline"]["pooled"] == [1, 3]
    assert result["interaction vs additive"]["pooled"] == [0, 0]


def test_frozen_population_checks_digest_and_exact_fallback(tmp_path):
    day = date(2023, 10, 25)
    path = tmp_path / f"{day}.npz"
    prediction = np.zeros((1, len(CODES), len(ARMS)))

    def write():
        np.savez_compressed(
            path,
            game=np.array(["0022300001"]),
            player=np.array([10]),
            prediction=prediction,
            panel=np.array([False]),
            age=np.array([np.nan]),
            prior=np.array([-1]),
            rookie=np.array([False]),
        )

    write()
    records = [{"date": day.isoformat(), "rows": 1, "sha256": sha256_file(path)}]
    keys = {day: [("0022300001", 10)]}
    assert _frozen(tmp_path, records, keys)["player"].tolist() == [10]
    prediction[0, 0, 1] = 1
    write()
    with pytest.raises(ValueError, match="digest"):
        _frozen(tmp_path, records, keys)
    records[0]["sha256"] = sha256_file(path)
    with pytest.raises(ValueError, match="fallback"):
        _frozen(tmp_path, records, keys)
