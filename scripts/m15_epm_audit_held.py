"""The held-back EPM exports of 2022-23, opened once after the replica is frozen (#1047).

    python scripts/m15_epm_audit_held.py UPSTREAM SKILLS PACKAGE SECOND PRIOR LAYER EXPORTS OUT

Agreement of the replica, the second design and APEX with EPM on offense, defense and total, and of
the new and the old three-point % with EPM's. What it shows changes nothing (ADR-0148, rule 6 on
#1047). Prints aggregates only.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import duckdb
import m15_epm_audit_ratings as audit
import numpy as np
import pandas as pd


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    for name in ("upstream", "skills", "package", "second", "prior", "layer", "exports", "out"):
        parser.add_argument(name, type=Path)
    a = parser.parse_args()
    if a.out.exists():
        raise SystemExit("the held-back files are opened once")
    r = np.load(a.skills / "rows.npz")
    at = r["season"] == 2023
    v = pd.DataFrame({"player_id": r["player"][at], "date": pd.Timestamp("1990-01-01") + pd.to_timedelta(r["day"][at], "D")})  # fmt: skip
    for name, path in (("replica", a.layer / "daily.npz"), ("second", a.second)):
        with np.load(path) as z:
            if (z["player"] != r["player"]).any() or (z["day"] != r["day"]).any():
                raise ValueError(f"{name} has other rows")
            v[[f"{name} o", f"{name} d"]] = z["value"][at][:, :2]
    v["new three"] = np.load(a.package / "skill-three_pct.npz")["full neutral"][at]
    v["old three"] = np.load(a.skills / "skill-three_pct.npz")["rate"][at]
    v = v.dropna(subset=["second o"])
    apex = duckdb.execute(f"""SELECT player_id, game_date::TIMESTAMP date, o_rating "APEX o", d_rating "APEX d"
        FROM '{a.upstream}/ratings_apex_daily_2027.parquet' WHERE season_end = 2023""").df()
    files = sorted((a.exports / "held-back").glob("*.csv"))
    if len(files) != 5:
        raise SystemExit(f"{len(files)} files, not five")
    e = pd.concat(pd.read_csv(f, usecols=["nba_id", "p_mpg", "oepm", "depm", "p_fg3pct"]).assign(date=pd.Timestamp(f.stem[-10:])) for f in files)  # fmt: skip
    e = e.rename(columns={"nba_id": "player_id", "oepm": "EPM o", "depm": "EPM d"})
    t = audit.dated(audit.dated(e, apex), v)
    systems = ("replica", "second", "APEX")
    for s in ("EPM", *systems):
        t[f"{s} t"] = t[f"{s} o"] + t[f"{s} d"]
    # The same players for every system
    t = t.dropna(subset=[f"{s} t" for s in ("EPM", *systems)])
    said = {"files": len(files), "rows": len(t)}
    for s in systems:
        for side, k in audit.SIDES.items():
            said[f"{s}, {side}"] = audit.agree(t, f"{s} {k}", f"EPM {k}")
    for s in ("new three", "old three"):
        said[s] = audit.agree(t.dropna(subset=["new three", "old three"]), s, "p_fg3pct")
    a.out.write_text(json.dumps(said, indent=1, default=float))
    print(json.dumps(said, indent=1, default=float))


if __name__ == "__main__":
    main()
