"""Compare Season PULSE builds' raw prior variants against the independent one-season plain
RAPM R_season(t), rated seasons 2008-2022 (the #476 falsification). Aggregates only.

Usage (from the repository root, which ``load_rows`` needs):
    uv run python scripts/pulse_season_r_season_compare.py DATA_ROOT pulse-season-v3 pulse-season-v4

Prints JSON to stdout: pooled RMSE per build and the per-season stack RMSE. It was merged into
``docs/research/pulse-season-v2.json`` under ``v3_vs_v4_r_season``.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import duckdb

from bil.models.pulse import season as ss
from bil.models.xpm import rapm as xrapm


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data_root", type=Path)
    parser.add_argument("builds", nargs="+")
    args = parser.parse_args()
    root: Path = args.data_root
    rows = xrapm.load_rows(root, root / "processed" / ss.POSSESSIONS_BUILD)
    lineups = ss.season_grams(rows)
    del rows
    plain = {k: ss.centered_plain(g, ss.plain_fit(g)) for k, g in lineups.grams.items()}
    out: dict[str, Any] = {}
    for build in args.builds:
        b = root / "processed" / build
        db = duckdb.connect()
        pri = db.execute(
            f"SELECT * FROM '{b}/priors.parquet' WHERE season BETWEEN 2008 AND 2022"
        ).fetchdf()
        poss = db.execute(
            f"SELECT season, player_id, poss FROM '{b}/season_ratings.parquet' WHERE arm='pulse'"
        ).fetchdf()
        pri = pri.merge(poss, on=["season", "player_id"], how="left").fillna({"poss": 0.0})
        priors = {}
        for t, g in pri.groupby("season"):
            g = g.sort_values("player_id")
            comps = {
                s: {m: g[f"{s}_{m}"].to_numpy() for m in ("ridge", "lgbm", "xgb", "cat")}
                for s in "od"
            }
            priors[int(t)] = ss.SeasonPrior(
                g.player_id.to_numpy(), g.minutes.to_numpy(), g.poss.to_numpy(), comps, {},
                (0.0, 0.0),
            )  # fmt: skip
        r = ss.falsification_season(priors, lineups, plain)
        out[build] = r["pooled_rmse"]
        out[build + "_per_season_stack"] = {t: v["stack"] for t, v in r["per_season_rmse"].items()}
    print(json.dumps(out, indent=1, sort_keys=True))


if __name__ == "__main__":
    main()
