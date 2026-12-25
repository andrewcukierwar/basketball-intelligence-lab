"""Project frozen M15 v2 snapshots and replay the unchanged readable forecast (#977).

Use only trusted local pickles from the runner and the matching private v3 lab night.
"""

from __future__ import annotations

import argparse
import json
import pickle
from collections.abc import Mapping, Sequence
from itertools import groupby
from pathlib import Path
from typing import Any

import numpy as np

from bil.evaluation.pick_incentive_939 import compare
from bil.evaluation.pressure_974 import cohort
from bil.evaluation.readable_975 import readable
from bil.evaluation.sub13_development import digest
from bil.models.m12_direct_margin_v2 import GameExampleV2 as Game


def project(
    games: Sequence[Game],
    minutes: Mapping[tuple[int, str], Mapping[int, float]],
    players: np.ndarray,
    snapshots: Mapping[int, Any],
) -> dict[int, float]:
    """Match the private lab's gm.project, with explicit date and rotation checks."""
    gaps = {}
    for day, group in groupby(games, key=lambda g: g.day):
        active, offense, defense, *_, team_o, team_d = snapshots[day.toordinal()]
        order = np.argsort(active)
        ids = players[active[order]]
        if not len(ids) or not np.all(np.diff(ids) > 0):
            raise ValueError("invalid player index")
        o = offense[order] - offense.mean()
        d = defense[order] - defense.mean()
        fill_o, fill_d = np.percentile(o, 15), np.percentile(d, 15)
        for g in group:
            terms: list[float] = []
            for side in (g.home_team, g.away_team):
                t = int(side) - 1610612737
                m = minutes[g.game_id, side]
                weights = np.fromiter(m.values(), float) / 48
                if not 0 <= t < 30 or not np.isclose(weights.sum(), 5) or (weights < 0).any():
                    raise ValueError("invalid team or projected rotation")
                keys = np.fromiter(m, int)
                ix = ids.searchsorted(keys).clip(0, len(ids) - 1)
                known = ids[ix] == keys
                terms.extend(
                    (
                        team_o[t] + weights @ np.where(known, o[ix], fill_o),
                        team_d[t] + weights @ np.where(known, d[ix], fill_d),
                    )
                )
            a, b, c, e = terms
            gaps[g.game_id] = float(a + b - c - e)
    if len(gaps) != len(games) or not np.isfinite(list(gaps.values())).all():
        raise ValueError("duplicate game or invalid strength gap")
    return gaps


def load(path: Path) -> Any:
    with path.open("rb") as stream:
        return pickle.load(stream)


def gaps_for(games: Sequence[Game], shared: Any, night: Path) -> dict[int, float]:
    if not (night / "ready").is_file():
        raise ValueError("no completed rating run")
    return project(games, shared.minutes, load(night / "logs.pkl")[0], load(night / "R_v2.pkl"))


def check(actual: Mapping[int, float], reference: Path) -> None:
    old = json.loads(reference.read_text())
    if not all(abs(x - old[str(i)]) <= 1e-10 for i, x in actual.items()):
        raise ValueError("archive mismatch")


def replay(folder: Path, night: Path, gaps_path: Path, margins_path: Path) -> dict[str, Any]:
    shared = load(folder / "shared.pkl")
    games = cohort(shared.pool, folder / "schedule.parquet", 2026)
    gaps = gaps_for(games, shared, night)
    check(gaps, gaps_path)
    forecast = readable(games, gaps, first_season=2020)
    check({g.game_id: forecast[g.game_id] for g in games if g.season == 2026}, margins_path)
    base = json.loads((folder / "joint.json").read_text())["joint_context"]
    results = {}
    for season in [*range(2020, 2027), None]:
        rows = [
            g for g in games if (2020 <= g.season < 2026 if season is None else g.season == season)
        ]
        new = np.array([forecast[g.game_id] - g.margin for g in rows])
        old = np.array([base[str(g.game_id)][0] - g.margin for g in rows])
        results[str(season or "prior")] = compare(new, old, [g.week_monday_ord for g in rows]) | {
            "games": len(rows),
            "v1": float(np.mean(old**2) ** 0.5),
        }
    paths = [
        folder / "shared.pkl",
        folder / "schedule.parquet",
        folder / "joint.json",
        night / "logs.pkl",
        night / "R_v2.pkl",
        gaps_path,
        margins_path,
    ]
    return {"sha256": {p.name: digest(p) for p in paths}, "results": results}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("folder", "night", "gaps", "margins"):
        parser.add_argument(name, type=Path)
    a = parser.parse_args()
    print(json.dumps(replay(a.folder, a.night, a.gaps, a.margins), allow_nan=False, indent=2))


if __name__ == "__main__":
    main()
