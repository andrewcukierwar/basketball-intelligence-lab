from __future__ import annotations

import json
from hashlib import sha256
from pathlib import Path

import numpy as np
import pytest

from bil.market_aware import contract as c
from bil.market_aware import decision as d


def test_every_arm_is_scored_on_the_same_games(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    games = [
        {
            "game_id": f"{s}{i}", "season": s, "ordinal": 700_000 + 7 * i, "margin": 5.0 - i,
            "game_date": f"{s}-{12 if i < 3 else 11}-0{i + 1}", "news": float(i),
            "forecasts": {"v10": [float(i), 0.5]},
        }
        for s in (2021, 2022, 2023, 2024, 2025)
        for i in range(9)
    ]  # fmt: skip
    files, digests = {}, {}
    for issue in d.FORECASTS:
        columns = [name for i, name in d.ARMS.values() if i == issue]
        rows = [{"game_id": g["game_id"], **dict.fromkeys(columns, [g["margin"], 0.6, 1.0])} for g in games]  # noqa: E501  # fmt: skip
        raw = json.dumps({"lineage": c.MARKET, "rows": rows}).encode()
        files[issue], digests[issue] = tmp_path / f"{issue}.json", sha256(raw).hexdigest()
        files[issue].write_bytes(raw)
    with pytest.raises(c.ContractError, match="digest"):
        d.run(games, files)
    monkeypatch.setattr(d, "FORECASTS", digests)
    out = d.run(games, files)
    assert out["scores"]["deciding"]["games"] == 18 and out["scores"]["later"]["games"] == 27
    arms = out["scores"]["later"]["arms"]
    assert set(arms) == {"A_v10", *d.ARMS} and arms["F_bayes_joint"]["rmse"] == 0.0
    assert out["scores"]["later"]["paired"]["D_both - B_results"]["delta_rmse"] == 0.0


def test_calibration_gap_by_hand() -> None:
    p, won = np.array([0.25, 0.25, 0.85, 1.0]), np.array([0.0, 1.0, 1.0, 1.0])
    assert d.calibration_gap(p, won) == pytest.approx((0.5 + 0.15 + 0.0) / 4)
