"""After the main test of #1047: is the replica's gap in its ratings or in its game model?

    python scripts/m15_replica_why.py UPSTREAM JALEN FORECASTS SECOND LAYER OUT

Descriptive, made after the score; it decides nothing. Every set of ratings goes through the
replica's small game model on the same 3,690 games, and APEX's full head stands beside them. LAYER
holds the ratings of the main test, with the game layer on and off.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import duckdb
import m15_replica_final as final
import m15_stage2 as first
import m15_thin_slice as thin
import numpy as np

from bil.models import slice_1038 as sl


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--repo-root", type=Path, default=thin.ROOT)
    for name in ("upstream", "jalen", "forecasts", "second", "layer", "out"):
        parser.add_argument(name, type=Path)
    a = parser.parse_args()
    f: dict[str, np.ndarray] = {}
    for name, folder in (("replica", a.layer / "on"), ("replica, layer off", a.layer / "off"), ("second design", a.second)):  # fmt: skip
        t, _ = first.listed(a.upstream, a.jalen, a.repo_root, folder, final.LAST)
        y, week, _ = first.results(a.upstream, t, (2017, final.LAST))
        begin = int(week[t["season"] == final.LEARN].min())
        arms = {name: ("new",)}
        if name == "replica":
            arms |= {"APEX's ratings": ("apex",), "replica and APEX's ratings": ("apex", "new")}
        for k, use in arms.items():
            x = np.column_stack([*(t[c] for c in use), t["at home"], t["rest"]])
            f[k] = sl.head(x, y, week, begin, 0, 0.0)
        regular = t["regular"]
        # JALEN has no ratings for the playoffs, so its model learns from regular seasons
        if name == "replica":
            x = np.column_stack([t["jalen"], t["at home"], t["rest"]])
            f["JALEN's ratings"] = np.full(len(y), np.nan)
            f["JALEN's ratings"][regular] = sl.head(x[regular], y[regular], week[regular], begin, 0, 0.0)  # fmt: skip
    c = duckdb.execute(f"SELECT game_id::BIGINT game, h2_margin FROM '{a.forecasts}' ORDER BY 1").fetchnumpy()  # fmt: skip
    f["APEX's full head"] = np.asarray(c["h2_margin"], dtype=float)[np.searchsorted(c["game"], t["game"])]  # fmt: skip
    use = regular & np.isin(t["season"], final.SEASONS)
    if use.sum() != final.GAMES:
        raise ValueError("other games than in the main test")
    square = {k: (y - v)[use] ** 2 for k, v in f.items()}
    many = first.drawn(week[use], square, np.ones(final.GAMES))
    base = "APEX's ratings"
    said: dict[str, Any] = {}
    for k, v in square.items():
        gap = np.sqrt(many[k]) - np.sqrt(many[base])
        said[k] = {"rmse": round(float(np.sqrt(v.mean())), 4), f"against {base}": round(float(np.sqrt(v.mean()) - np.sqrt(square[base].mean())), 4),
                   "interval": np.quantile(gap, [0.025, 0.975]).round(4).tolist()}  # fmt: skip
    gap = np.sqrt(many["replica"]) - np.sqrt(many["replica, layer off"])
    said["layer on against off"] = {"change": round(said["replica"]["rmse"] - said["replica, layer off"]["rmse"], 4), "interval": np.quantile(gap, [0.025, 0.975]).round(4).tolist()}  # fmt: skip
    (a.out / "why.json").write_text(json.dumps(said, indent=1))
    print(json.dumps(said, indent=1))


if __name__ == "__main__":
    main()
