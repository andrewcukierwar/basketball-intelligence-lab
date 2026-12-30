"""Does EPM's daily RAPM forget less over the summer than in season? (#1047)

    python scripts/m15_replica_offseason.py {ratings,daily} UPSTREAM LABELS EXPORTS FIDELITY OUT

Replays the replica's RAPM with a memory in days and a share of it for each break between seasons, the
rest of the replica unchanged. ``ratings`` compares every pair with EPM's files, each with its best pull
for the choosers. ``daily`` rates this season's games for two pairs and the present one, each into a
folder that ``m15_replica_games27.py`` took as FIDELITY at commit 7e6266f7; it now solves every game
anew and does not read these ratings. Diagnosis only (ADR-0148).
"""

from __future__ import annotations

import argparse
import json
import multiprocessing
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

import m15_replica_fidelity as fid
import numpy as np
import pandas as pd

NOW = 2027
BREAK = 60  # days without a game that make a summer
PAIRS = ((300.0, 1.0), (300.0, 0.75), (300.0, 0.5), (250.0, 0.5), (200.0, 0.5), (200.0, 0.25), (200.0, 0.0), (140.0, 0.0), (400.0, 1.0), (500.0, 1.0))  # fmt: skip
PLAYED = ((300.0, 1.0), (300.0, 0.5), (200.0, 0.25))
PULLS = ((2000.0, 0.0), (3000.0, 0.0), (4000.0, 0.0), (5000.0, 0.0), (6000.0, 0.0), (8000.0, 0.0), (8000.0, 4.0), (12_000.0, 4.0))  # fmt: skip
Move = Callable[[Any, int], None]


def shorter(move: Move, summer: float) -> Move:
    """``move`` on a calendar where a break counts only ``summer`` of its days."""
    last: int | None = None
    cut = 0.0

    def moved(self: Any, day: int) -> None:
        nonlocal last, cut
        if last is not None and day - last > BREAK:
            cut += (1 - summer) * (day - last)
        last = day
        move(self, day - round(cut))  # whole days in season

    return moved


def prepared(fidelity: Path, to: Path, names: list[str]) -> None:
    to.mkdir(parents=True, exist_ok=True)
    for n in names:
        if not (to / n).exists():
            (to / n).symlink_to((fidelity / n).resolve())


def one(job: tuple[str, float, float, Path, Path, Path, Path, Path]) -> list[dict[str, Any]]:
    """One pair. The clock is changed for the whole process, so each needs a new one."""
    mode, life, summer, upstream, labels, exports, fidelity, out = job
    mixed = fid.rp.sp.Mixed
    if mixed.move.__module__ != mixed.__module__:
        raise RuntimeError("this process has another pair's clock")
    mixed.move = shorter(mixed.move, summer)  # type: ignore[method-assign]
    if mode == "daily":
        to = out / f"games-{life:g}-{summer:g}"
        name = f"daily-{NOW}.npy"
        prepared(fidelity, to, [p.name for p in fidelity.glob("*.np[yz]") if p.name != name])
        said = json.loads((fidelity / "search.json").read_text())
        for side in ("offense", "defense"):
            said[side]["rapm"][0] = life
        (to / "search.json").write_text(json.dumps(said))
        fid.solved((upstream, labels, to, NOW))
        return []
    to = out / f"{life:g}-{summer:g}"
    prepared(fidelity, to, ["x.npy", "rows.npz", "seasons.npz"])
    fid.RAPMS = tuple((life, *p) for p in PULLS)
    fid.carry((upstream, exports, to, life))
    rows = []
    for folder in fid.ERAS:
        a, d, _ = fid.chosen(labels, fidelity, folder)
        for (_, pull, thin), z in fid.loaded(to, folder).items():
            date = fid.EPOCH + pd.to_timedelta(z[:, 0], unit="D")
            early = np.asarray((date.month == 10) | ((date.month == 11) & (date.day < 17)))
            chose = fid.choosers(z[:, 1])
            for i, side in enumerate(("offense", "defense")):
                ours = fid.rated(z, i, a, d)
                for who, on in {"choosers": chose, "others": ~chose, "early": early, "later": ~early}.items():  # fmt: skip
                    v = fid.agreement(ours[on], z[on, 3 + i], z[on, 2])
                    rows.append({"side": side, "life": life, "summer": summer, "pull": pull, "thin": thin, "files": folder, "who": who, "miss": v["miss"], "spread": v["spread"]})  # fmt: skip
    return rows


def best(rows: pd.DataFrame) -> pd.DataFrame:
    """Each pair with the pull that suits the choosers best, over both groups of files alike."""
    key = ["side", "life", "summer", "pull", "thin"]
    chose = rows[rows.who == "choosers"].groupby(key).miss.mean().rename("choosers").reset_index()
    top = chose.loc[chose.groupby(key[:3]).choosers.idxmin()]
    wide = rows[rows.who != "choosers"].pivot(index=key, columns=["files", "who"], values=["miss", "spread"])  # fmt: skip
    wide.columns = [" ".join(c) for c in wide.columns]
    return top.merge(wide.reset_index(), on=key).sort_values(["side", "choosers"], ascending=[False, True])  # fmt: skip


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--workers", type=int, default=5)
    parser.add_argument("mode", choices=("ratings", "daily"))
    for name in ("upstream", "labels", "exports", "fidelity", "out"):
        parser.add_argument(name, type=Path)
    a = parser.parse_args()
    pairs = PAIRS if a.mode == "ratings" else PLAYED
    jobs = [(a.mode, *p, a.upstream, a.labels, a.exports, a.fidelity, a.out) for p in pairs]
    spawn = multiprocessing.get_context("spawn")
    with ProcessPoolExecutor(a.workers, mp_context=spawn, max_tasks_per_child=1) as pool:
        rows = [r for made in pool.map(one, jobs) for r in made]
    if rows:
        table = best(pd.DataFrame(rows))
        table.to_csv(a.out / "offseason.csv", index=False)
        print(table.round(4).to_string(index=False))


if __name__ == "__main__":
    main()
