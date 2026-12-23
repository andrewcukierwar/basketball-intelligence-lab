"""Compare two private run folders of the 2026-27 season. Prints gaps only, never a forecast.

PYTHONPATH=src python scripts/check_live_parity.py BATCH RUN DAY   # #864 stages against a live run
PYTHONPATH=src python scripts/check_live_parity.py RUN RUN         # everything two live runs hold
"""

from __future__ import annotations

import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np

from bil.evaluation import m12_live_season as live

LIMIT = 1e-9
ARMS = {
    "v10.json": {"plain", "v10", "v10_two_families"},
    "joint.json": {"joint", "joint_context"},
    "totals.json": {"full", "scorers"},
}


def within(gap: float, what: str) -> None:
    if not gap <= LIMIT:  # also stops on NaN
        raise SystemExit(f"{what} differs by {gap}")


def forecasts(first: Path, second: Path, wanted: set[str] | None) -> None:
    for name in ("v10.json", "joint.json", "totals.json"):
        x, y = (  # totals name games with ten characters, the others with a number
            {arm: {str(int(g)): v for g, v in made.items()} for arm, made in saved.items()}
            for saved in (json.loads((p / name).read_text()) for p in (first, second))
        )
        if x.keys() != ARMS[name] or y.keys() != ARMS[name]:
            raise SystemExit(f"{name} does not hold exactly {sorted(ARMS[name])}")
        for arm in sorted(ARMS[name]):
            if wanted is None and x[arm].keys() != y[arm].keys():
                raise SystemExit(f"{arm} covers different games")
            games = sorted(wanted if wanted is not None else x[arm])
            if any(np.shape(x[arm][g]) != np.shape(y[arm][g]) for g in games):
                raise SystemExit(f"{arm} has another shape")
            gaps = [
                float(np.max(np.abs(np.subtract(x[arm][g], y[arm][g], dtype=float)))) for g in games
            ]
            within(float(np.max(gaps)), arm)
            print(f"{arm}: {len(games)} games agree, largest gap {max(gaps):.1e}")


def walk(x: Any, y: Any, at: str, out: dict[str, float]) -> None:
    if isinstance(x, dict):
        if x.keys() != y.keys():
            raise SystemExit(f"{at} has different entries")
        for k in x:
            walk(x[k], y[k], f"{at}/{k if isinstance(k, str) else '*'}", out)
    elif isinstance(x, (list, tuple)):
        if len(x) != len(y):
            raise SystemExit(f"{at} has different lengths")
        for p, q in zip(x, y, strict=True):
            walk(p, q, f"{at}[]", out)
    elif hasattr(x, "__dict__") and not isinstance(x, np.ndarray):
        walk(vars(x), vars(y), at, out)
    else:
        p, q = np.asarray(x), np.asarray(y)
        if p.shape != q.shape:
            raise SystemExit(f"{at} has another shape")
        if p.dtype.kind in "fiub":
            gap = float(np.nanmax(np.abs(p.astype(float) - q.astype(float)), initial=0))
            gap = max(gap, float((np.isnan(p.astype(float)) != np.isnan(q.astype(float))).any()))
        else:
            gap = float((p != q).any())
        out[at] = max(out.get(at, 0.0), gap)


def main(argv: Sequence[str]) -> int:
    first, second = Path(argv[0]), Path(argv[1])
    if len(argv) == 3:
        a, b = (live.load(p / "shared.pkl") for p in (first, second))
        ids, live_ids = (
            {g.game_id for g in s.pool if g.season == 2026 and g.day.isoformat() <= argv[2]}
            for s in (a, b)
        )
        if ids != live_ids:
            raise SystemExit("the two runs cover different games")
        x, y = ({k: m for k, m in s.minutes.items() if k[0] in ids} for s in (a, b))
        if x.keys() != y.keys():
            raise SystemExit("minutes cover different teams")
        gaps = [
            abs(x[k].get(p, 0) - m.get(p, 0)) for k, m in y.items() for p in m.keys() | x[k].keys()
        ]
        gap = float(np.max(gaps))  # NaN stays NaN
        within(gap, "minutes")
        print(f"minutes: {len(ids)} games, largest gap {gap:.1e}")
        forecasts(first, second, {str(i) for i in ids})
        return 0
    forecasts(first, second, None)
    found: dict[str, float] = {}
    walk(live.load(first / "day.pkl"), live.load(second / "day.pkl"), "day", found)
    within(max(found.values()), max(found, key=lambda k: found[k]))
    print(
        f"lines, simulation and distributions: {len(found)} fields, largest gap {max(found.values()):.1e}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
