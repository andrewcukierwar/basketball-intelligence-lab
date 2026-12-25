"""Replay the fixed readable JALEN head, grading only against confirmed finals (#975)."""

from __future__ import annotations

import argparse
import json
from collections.abc import Mapping, Sequence
from pathlib import Path

import numpy as np

from bil.evaluation import m12_frontier as fr
from bil.evaluation.pick_incentive_939 import compare
from bil.evaluation.pressure_974 import cohort
from bil.evaluation.sub13_development import digest
from bil.models.m12_direct_margin_v2 import GameExampleV2 as Game


def readable(
    games: Sequence[Game], gaps: Mapping[int, float], *, first_season: int = 2026
) -> dict[int, float]:
    """The five features and weekly fit from jalen-v4-protocol, without a live feed.

    Input is a chronological regular-season panel from 2018, with projected v2 team
    gaps INCLUDING the team terms, not the v2 forecast or the displayed player nets.
    """
    restart = min(g.day.toordinal() for g in games if g.season == 2019) + 200
    last: dict[str, int] = {}
    rows = []
    for g in games:
        d = g.day.toordinal()
        home = float(not g.neutral)
        empty = g.season == 2020 or (g.season == 2019 and d > restart)
        h, a = g.home_team, g.away_team
        rows.append(
            [
                home,
                gaps[g.game_id],
                float(last.get(h) == d - 1),
                float(last.get(a) == d - 1),
                home * empty,
            ]
        )
        last[h] = last[a] = d
    x = np.array(rows)
    y = np.array([g.margin for g in games])
    weeks = np.array([g.week_monday_ord for g in games])
    ids = np.array([g.game_id for g in games])
    out = {}
    for w in sorted({g.week_monday_ord for g in games if g.season >= first_season}):
        train = weeks < w
        t = x[train]
        beta = np.linalg.solve(t.T @ t + 1e-3 * np.eye(5), t.T @ y[train])
        out.update(
            {int(i): float(v) for i, v in zip(ids[weeks == w], x[weeks == w] @ beta, strict=True)}
        )
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("folder", "gaps", "archive", "output"):
        parser.add_argument(name, type=Path)
    a = parser.parse_args()
    schedule = a.folder / "schedule.parquet"
    shared = a.folder / "shared.pkl"
    if not shared.is_file():
        raise FileNotFoundError(shared)
    games = cohort(fr.load_shared(shared, shared, shared, shared).pool, schedule, 2026)
    gaps = {int(i): v for i, v in json.loads(a.gaps.read_text()).items()}
    predicted = readable(games, gaps)
    archive = json.loads(a.archive.read_text())
    current = [g for g in games if g.season == 2026]
    for g in current:
        old = archive[str(g.game_id)]
        if (old["day"], old["home"], old["away"]) != (str(g.day), g.home_team, g.away_team):
            raise ValueError("archive mismatch")
    file = a.output / "margins.json"
    a.output.mkdir(mode=0o700)
    file.write_text(json.dumps(predicted, allow_nan=False) + "\n")
    y = np.array([g.margin for g in current])
    weeks = np.array([g.week_monday_ord for g in current])
    error = np.array([predicted[g.game_id] for g in current]) - y
    arms = {
        k: np.array([archive[str(g.game_id)][k][0] for g in current]) - y
        for k in ("v1", "v2", "v3")
    }
    report = {
        "games": len(current),
        "sha256": {
            k: digest(f)
            for k, f in [
                ("shared", shared),
                ("schedule", schedule),
                ("gaps", a.gaps),
                ("archive", a.archive),
                ("predictions", file),
            ]
        },
        "rmse": {k: float(np.mean(e**2) ** 0.5) for k, e in {**arms, "readable": error}.items()},
        "readable_minus": {k: compare(error, e, weeks) for k, e in arms.items()},
        "v3_minus_v1": compare(arms["v3"], arms["v1"], weeks),
    }
    (a.output / "summary.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
    print(report["rmse"])


if __name__ == "__main__":
    main()
