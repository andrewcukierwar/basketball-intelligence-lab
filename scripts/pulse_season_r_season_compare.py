"""Compare Season PULSE builds' raw prior variants against the independent one-season plain
RAPM R_season(t) (rated seasons 2008-2022; #476 falsification). Aggregates only.

Usage: uv run python scripts/pulse_season_r_season_compare.py
Writes /tmp/rseason_cmp.json; the summary is copied into docs/research/pulse-season-v2.json.
"""

import json
from pathlib import Path

import duckdb

from bil.models.pulse import season as ss
from bil.models.xpm import rapm as xrapm

D = Path("/Volumes/Mini SSD/code/basketball-intelligence-lab/data")
rows = xrapm.load_rows(D, D / "processed" / ss.POSSESSIONS_BUILD)
lineups = ss.season_grams(rows)
del rows
plain = {
    k: ss.centered_plain(lineups.grams[k], ss.plain_fit(lineups.grams[k])) for k in lineups.grams
}
out = {}
for build in ("pulse-season-v3", "pulse-season-v4"):
    b = D / "processed" / build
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
            s: {m: g[f"{s}_{m}"].to_numpy() for m in ("ridge", "lgbm", "xgb", "cat")} for s in "od"
        }
        priors[int(t)] = ss.SeasonPrior(
            g.player_id.to_numpy(), g.minutes.to_numpy(), g.poss.to_numpy(), comps, {}, (0.0, 0.0)
        )
    r = ss.falsification_season(priors, lineups, plain)
    out[build] = r["pooled_rmse"]
    out[build + "_per_season_stack"] = {t: v["stack"] for t, v in r["per_season_rmse"].items()}
print(json.dumps(out, indent=0))
json.dump(out, open("/tmp/rseason_cmp.json", "w"), indent=1)
