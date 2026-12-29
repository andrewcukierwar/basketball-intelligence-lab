"""Which stage of the APEX rating is too wide or too narrow against real points? (#1032)

``python scripts/m15_rating_parts.py PANELS FOLDER LAST OUT.json``. FOLDER is a replay of
``m15_rating_arms.py``. Actual points are regressed on the lineup sums of each stage and of the
filter's state, all together, on possessions from 2017-18 with parts from before each game.
A coefficient of 1 is right, below 1 means that the stage says too much, above 1 too little.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd  # type: ignore[import-untyped]
from m15_rating_arms import STAGES, positions

from bil.models.bil_joint import leverage

FIRST = 2018
PARTS = (*STAGES, "state")


def season_rows(panels: Path, parts: pd.DataFrame, players: Any, group: Any, season: int) -> Any:
    keys = ("day", "reg", "idx", "ft", "ctx", "gid", "Y", "off", "defn")
    with np.load(panels / f"{season - 1}.npz") as z:
        held = {k: z[k] for k in keys}
    now = parts[parts.season_end == season]
    days = np.unique(now.day)
    n, idx, w = len(held["day"]), held["idx"], held["ft"].astype(float)
    row = np.minimum(np.searchsorted(days, held["day"][idx]), len(days) - 1)
    lost = days[row] != held["day"][idx]
    at = np.searchsorted(days, now.day), np.searchsorted(players, now.player)
    bad, columns = np.zeros(n), []
    for side, who, sign in (("o", held["off"], 1.0), ("d", held["defn"], -1.0)):
        cols = np.searchsorted(players, who)
        for part in PARTS:
            grid = np.full((len(days), len(players)), np.nan)
            grid[at] = now[f"{side}_{part}"]
            v = grid[row[:, None], cols]
            bad += np.bincount(idx, np.isnan(v).any(1) | lost, n)
            columns.append(sign * np.bincount(idx, w * np.nan_to_num(v).sum(1), n))
        columns += [np.bincount(idx, w * (group[cols] == g).sum(1), n) for g in (0, 2)]
    ok = held["reg"].astype(bool) & (bad == 0)
    ctx = held["ctx"].astype(float)
    x = np.column_stack([*columns, ctx[:, :6]])[ok]
    y, weight = held["Y"][ok, 0].astype(float), leverage(ctx)[ok]
    x -= np.average(x, axis=0, weights=weight)
    y -= np.average(y, weights=weight)
    return x, y, weight, held["gid"][ok]


def run(panels: Path, folder: Path, last: int) -> dict[str, Any]:
    players = np.load(folder / "players_2027.npy")
    group = positions(Path.cwd(), players)
    parts = pd.read_parquet(folder / "parts.parquet")
    names = [f"{s}_{p}" for s in "od" for p in (*PARTS, "guards", "bigs")]
    rows = {s: season_rows(panels, parts, players, group, s) for s in range(FIRST, last + 1)}

    def solve(seasons: Any) -> dict[str, Any]:
        gram: Any = sum((rows[s][0] * rows[s][2][:, None]).T @ rows[s][0] for s in seasons)
        moment: Any = sum((rows[s][0] * rows[s][2][:, None]).T @ rows[s][1] for s in seasons)
        inverse = np.linalg.pinv(gram)
        beta = inverse @ moment
        middle: Any = 0.0
        for s in seasons:
            x, y, w, gid = rows[s]
            _, code = np.unique(gid, return_inverse=True)
            miss = w * (y - x @ beta)
            each = np.stack([np.bincount(code, x[:, j] * miss) for j in range(x.shape[1])], 1)
            middle = middle + each.T @ each
        se = np.sqrt(np.maximum(np.diag(inverse @ middle @ inverse), 0))
        return {
            n: [round(float(b), 3), round(float(e), 3)]
            for n, b, e in zip(names, beta, se, strict=False)
        }

    said = {"all": solve(list(rows)), "to_2021": solve(range(FIRST, 2022))}
    if last > 2021:
        said["from_2022"] = solve(range(2022, last + 1))
    width = parts[parts.season_end.between(FIRST, last)]
    said["player_sd"] = {
        f"{s}_{p}": round(float(width[f"{s}_{p}"].std()), 3) for s in "od" for p in PARTS
    }
    return said


if __name__ == "__main__":
    said_ = run(Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3]))
    Path(sys.argv[4]).write_text(json.dumps(said_, indent=1) + "\n")
    for k_, v_ in said_.items():
        print(k_, v_)
