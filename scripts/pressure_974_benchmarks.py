"""Grade an already sealed #974 replay. Private local inputs, aggregate diagnostics only."""

from __future__ import annotations

import argparse
import csv
import json
import math
from datetime import date
from pathlib import Path

import duckdb
import numpy as np

from bil.data import market_eval_season
from bil.evaluation.pick_incentive_939 import compare
from bil.evaluation.sub13_development import digest
from bil.evaluation.track_market import FEWEST, closing


def displayed(path: Path) -> dict[tuple[str, str, str], float]:
    result = {}
    with path.open(newline="") as stream:
        for row in csv.DictReader(stream):
            key = row["date"], row["home"], row["away"]
            amount = float(row["predicted_margin"])
            if (
                key in result
                or not math.isfinite(amount)
                or amount < 0
                or row["favorite"] not in key[1:]
            ):
                raise ValueError("invalid or duplicate external forecast")
            result[key] = amount if row["favorite"] == key[1] else -amount
    return result


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    for arg in ("run", "schedule", "lines", "epm"):
        ap.add_argument(arg, type=Path)
    a = ap.parse_args()
    file = a.run / "private.json"
    report = json.loads((a.run / "report.json").read_text())
    if (
        digest(file) != report["predictions_sha256"]
        or digest(a.schedule) != report["input_sha256"]["schedule"]
    ):
        raise ValueError("replay or schedule changed")
    games = [r for r in json.loads(file.read_text()) if r["season"] == 2026]
    with duckdb.connect() as db:
        teams = dict(
            db.execute(
                "SELECT DISTINCT home_team_id::VARCHAR, home_team_abbreviation FROM read_parquet(?)",
                [str(a.schedule)],
            ).fetchall()
        )
    close = closing(market_eval_season.lines(a.lines))
    external = displayed(a.epm)
    out = {"epm_sha256": digest(a.epm), "lines_sha256": digest(a.lines / "betting_lines.parquet")}
    for scope in ("close", "common"):
        scored = []
        weeks = []
        for g in games:
            game = f"{g['id']:010d}"
            key = (g["day"], teams[g["home"]], teams[g["away"]])
            if game not in close or (scope == "common" and key not in external):
                continue
            margins = [g["v1"][0], g["pressure"][0], close[game][0]]
            if scope == "common":
                margins.append(external[key])
            scored.append([g["margin"] - v for v in margins])
            weeks.append((date.fromisoformat(g["day"]).toordinal() - 1) // 7)
        if len(scored) < FEWEST:
            raise ValueError("too few matched games")
        errors = np.array(scored).T
        names = ["v1", "pressure", "close"] + (["epm"] if scope == "common" else [])
        out[scope] = {
            "games": len(scored),
            "rmse": {k: float(np.sqrt(np.mean(e**2))) for k, e in zip(names, errors, strict=True)},
            "pressure_minus": {
                k: compare(errors[1], e, np.array(weeks))
                for k, e in zip(names, errors, strict=True)
                if k != "pressure"
            },
        }
    print(json.dumps(out, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
