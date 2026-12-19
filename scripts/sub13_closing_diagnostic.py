"""Compare the locked #729 forecasts with #671. No model selection or writes."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from collections.abc import Iterable
from datetime import date
from pathlib import Path
from typing import Any

import duckdb
import numpy as np

from bil.evaluation.m12_panels import paired_bootstrap
from bil.evaluation.m12_reference import read_fixture
from bil.evaluation.sub13_baseline import REFERENCE, SCOPES

DECISION = "4288c84547e69cd0937825ce04d998d84c8b019a454a56fc9c3ba8382145a15a"
LINES = "322bfd8c37090024a49de1aaf0093e94724795f133e14a33ad5e7d0bfb4467e7"
ARMS = ("candidate", "ten", "matched", "b")
Row = dict[str, Any]


def sealed(stress: Path) -> list[Row]:
    # Authenticate the saved decision and the exact private rows it records
    # before accessing any external prices. Never accept a user-supplied hash.
    raw = (stress / "decision.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != DECISION:
        raise ValueError("wrong decision")
    decision = json.loads(raw)
    data = (stress / "predictions.json").read_bytes()
    if hashlib.sha256(data).hexdigest() != decision["predictions_sha256"]:
        raise ValueError("wrong prediction ledger")
    rows: list[Row] = json.loads(data)["rows"]
    return rows


def align(rows: list[Row], expected: dict[int, tuple[int, int, float]]) -> None:
    observed = {
        r["game_id"]: (r["season"], date.fromisoformat(r["day"]).toordinal(), r["margin"])
        for r in rows
    }
    if not rows or len(observed) != len(rows) or observed != expected:
        raise ValueError("mismatched or duplicate forecasts")
    if not all(math.isfinite(r["forecasts"][arm][0]) for r in rows for arm in ARMS):
        raise ValueError("invalid forecast")


def closing_margins(lines: Iterable[tuple[str, float]]) -> dict[int, float]:
    out: dict[int, float] = {}
    for key, value in lines:
        # #671 uses the home handicap. A home favourite has a negative line.
        gid = int(key)
        if gid in out or value is None or not math.isfinite(value):
            raise ValueError("duplicate or invalid closing line")
        out[gid] = -value
    return out


def compare(rows: list[Row], close: dict[int, float]) -> Row:
    common = [r for r in rows if r["game_id"] in close]
    result: Row = {"n": len(common), "missing": len(rows) - len(common)}
    if not common:
        return result
    y = np.array([r["margin"] for r in common], dtype=float)
    days = [date.fromisoformat(r["day"]) for r in common]
    weeks = np.array([d.toordinal() - d.weekday() for d in days], dtype=np.int64)
    pred = {arm: np.array([r["forecasts"][arm][0] for r in common]) for arm in ARMS}
    pred["close"] = np.array([close[r["game_id"]] for r in common])
    result["rmse"] = {a: math.sqrt(float(np.mean((v - y) ** 2))) for a, v in pred.items()}
    result["candidate_minus_close"] = paired_bootstrap(
        y, pred["candidate"], pred["close"], weeks, draws=10000, seed=535
    )
    return result


def run(stress: Path, fixture: Path, lines: Path) -> Row:
    rows = sealed(stress)
    source = read_fixture(fixture)
    if source.manifest["manifest_sha256"] != REFERENCE:
        raise ValueError("wrong #536 reference")
    f = source.games
    expected = {
        int(f["game_id"][i]): (int(f["season"][i]), int(f["day"][i]), float(f["margin"][i]))
        for i in np.flatnonzero(~f["playoff"])
    }
    if len(expected) != 3680:
        raise ValueError("unexpected #536 denominator")
    align(rows, expected)
    if hashlib.sha256(lines.read_bytes()).hexdigest() != LINES:
        raise ValueError("wrong #671 lines")
    with duckdb.connect() as db:
        quotes = db.execute(
            "SELECT game_id, value FROM read_parquet(?) "
            "WHERE segment='regular' AND market='spread' AND phase='close'",
            [str(lines)],
        ).fetchall()
    close = closing_margins(quotes)
    return {
        "decision_sha256": DECISION,
        "lines_sha256": LINES,
        "diagnostic_only": True,
        "scopes": {
            scope: compare([r for r in rows if r["season"] in years], close)
            for scope, years in SCOPES.items()
        },
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("stress", "fixture", "lines"):
        parser.add_argument("--" + key, required=True, type=Path)
    print(json.dumps(run(**vars(parser.parse_args())), indent=2, allow_nan=False))
