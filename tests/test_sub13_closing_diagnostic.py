"""#729 closing prices are accessible only after the two seals match."""

import hashlib
import json
import runpy
from datetime import date
from pathlib import Path

import pytest

pytest.importorskip("duckdb")
SCRIPT = Path(__file__).resolve().parents[1] / "scripts/sub13_closing_diagnostic.py"
diag = runpy.run_path(str(SCRIPT))


def row(gid, margin, forecast):
    return {
        "game_id": gid,
        "season": 2024,
        "day": "2024-11-01",
        "margin": margin,
        "forecasts": {arm: [forecast, 0.5] for arm in diag["ARMS"]},
    }


def test_negative_home_handicap_and_exact_intersection_only():
    lines = diag["closing_margins"]([("0000000001", -3.0), ("02", 5.0), ("4", 60.0)])
    rows = [row(1, 3, 4), row(2, -5, -6), row(3, 50, 0)]
    res = diag["compare"](rows, lines)
    assert res["n"] == 2 and res["missing"] == 1
    assert res["rmse"]["close"] == 0
    assert all(res["rmse"][a] == 1 for a in diag["ARMS"])
    assert res["candidate_minus_close"]["ci95"] is None
    assert diag["compare"](rows, {}) == {"n": 0, "missing": 3}
    for bad in [[("01", 0), ("1", 1)], [("1", float("nan"))], [("1", None)]]:
        with pytest.raises(ValueError):
            diag["closing_margins"](bad)


def test_aligned_keys_and_finite_margins():
    expected = {1: (2024, date(2024, 11, 1).toordinal(), 8)}
    single = row(1, 8, 3)
    diag["align"]([single], expected)
    for rows in ([single, single], [row(1, -8, 3)], [row(1, 8, float("inf"))], []):
        with pytest.raises(ValueError):
            diag["align"](rows, expected)


def test_authenticate_before_reading_any_price_or_fixture(tmp_path, monkeypatch):
    ledger = tmp_path / "predictions.json"
    ledger.write_text(json.dumps({"rows": [row(1, 7, 5)]}))
    decision = tmp_path / "decision.json"
    decision.write_text(
        json.dumps({"predictions_sha256": hashlib.sha256(ledger.read_bytes()).hexdigest()})
    )
    with pytest.raises(ValueError, match="decision"):
        diag["run"](tmp_path, tmp_path, tmp_path)
    monkeypatch.setitem(
        diag["sealed"].__globals__, "DECISION", hashlib.sha256(decision.read_bytes()).hexdigest()
    )
    assert diag["sealed"](tmp_path) == [row(1, 7, 5)]
    ledger.write_text("{}")
    with pytest.raises(ValueError, match="ledger"):
        diag["run"](tmp_path, tmp_path, tmp_path)
