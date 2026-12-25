"""Taper (#978): restore v1 context and gradually shift from the simple to the v2 head."""

from __future__ import annotations

import argparse
import json
import math
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import numpy as np

from bil.evaluation.pick_incentive_939 import compare
from bil.evaluation.pressure_974 import cohort
from bil.evaluation.readable_975 import readable
from bil.evaluation.readable_977 import gaps_for, load
from bil.evaluation.sub13_development import digest
from bil.models.m12_direct_margin_v2 import GameExampleV2 as Game


def taper(number: float, simple: float, v2: float, context: float) -> float:
    if not 1 <= number <= 82 or not all(map(math.isfinite, (simple, v2, context))):
        raise ValueError("invalid Taper input")
    weight = max(0.0, min(0.5, (60 - number) / 60))
    return v2 + weight * (simple + context - v2)


def paired(
    g: Game, number: float, simple: float, joint: Mapping[str, Any], forecasts: Mapping[str, Any]
) -> float:
    i = str(g.game_id)
    old = forecasts[i]
    m = joint["joint_context"][i][0]
    if (old["day"], old["home"], old["away"], old["v1"][0]) != (
        str(g.day),
        g.home_team,
        g.away_team,
        m,
    ):
        raise ValueError("mismatched v2 sample")
    return taper(number, simple, old["v2"][0], m - joint["joint"][i][0])


def run(folder: Path, night: Path, archive: Path, output: Path) -> None:
    paths = {
        "shared": folder / "shared.pkl",
        "schedule": folder / "schedule.parquet",
        "joint": folder / "joint.json",
        "ratings": night / "R_v2.pkl",
        "players": night / "logs.pkl",
        "archive": archive,
    }
    hashes = {k: digest(p) for k, p in paths.items()}
    shared = load(paths["shared"])
    games = cohort(shared.pool, paths["schedule"], 2026)
    joint = json.loads(paths["joint"].read_text())
    forecasts = json.loads(archive.read_text())
    simple = readable(games, gaps_for(games, shared, night), first_season=2020)
    rows = [g for g in games if g.season >= 2020]
    margins = {
        g.game_id: paired(g, shared.gnum_map[g.game_id], simple[g.game_id], joint, forecasts)
        for g in rows
    }
    if any(digest(p) != hashes[k] for k, p in paths.items()):
        raise ValueError("inputs changed during replay")
    output.mkdir(mode=0o700)
    sealed = output / "margins.json"
    sealed.write_text(json.dumps(margins, allow_nan=False) + "\n")
    hashes["predictions"] = digest(sealed)
    season = np.array([g.season for g in rows])
    week = np.array([g.week_monday_ord for g in rows])
    errors = np.array(
        [
            [
                margins[g.game_id] - g.margin,
                *(forecasts[str(g.game_id)][k][0] - g.margin for k in ("v1", "v2")),
            ]
            for g in rows
        ]
    )
    result = {}
    for key, mask in [
        ("development", season < 2025),
        ("2025", season == 2025),
        ("2026", season == 2026),
        ("later", season >= 2025),
    ]:
        new, v1, v2 = errors[mask].T
        result[key] = {
            "games": len(new),
            "rmse": dict(
                zip(
                    ("taper", "v1", "v2"),
                    np.sqrt(np.mean(errors[mask] ** 2, axis=0)).tolist(),
                    strict=True,
                )
            ),
            "minus_v1": compare(new, v1, week[mask]),
            "minus_v2": compare(new, v2, week[mask]),
        }
    summary = json.dumps({"sha256": hashes, "results": result}, indent=2, allow_nan=False)
    (output / "summary.json").write_text(summary + "\n")
    print(summary)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("folder", "night", "archive", "output"):
        parser.add_argument(name, type=Path)
    a = parser.parse_args()
    run(a.folder, a.night, a.archive, a.output)


if __name__ == "__main__":
    main()
