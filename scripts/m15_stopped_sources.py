"""What if the hustle and shot-clock files stop on 2024-01-01 and nobody notices? (#1001)

Only the enrichment is built again. The ratings, which also read some of these inputs, stay as they
were, so the whole effect is a little larger. Run:
``python scripts/m15_stopped_sources.py REFRESH_ROOT NEW_FOLDER``.
"""

from __future__ import annotations

import json
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
from m15_future_rows import config
from m15_schedule_features import interval

from bil.models.apex import runner
from bil.models.apex_upstream import features

STOP = "2024-01-01"
LATER = f"BETWEEN DATE '{STOP}' AND DATE '2024-08-01'"
SPANS = {
    "January": (STOP, "2024-02-01"),
    "February to April": ("2024-02-01", "2024-04-16"),
    "playoffs": ("2024-04-20", "2024-07-01"),
}


class Stopped:
    """A connection on which the two sources have no game of the span."""

    def __init__(self, db: duckdb.DuckDBPyConnection) -> None:
        self.db = db
        self.changed = 0

    def execute(self, sql: str, *args: Any) -> Any:
        for table, old, new in (
            ("trk", "WHERE", f"WHERE NOT (game_date::DATE {LATER}) AND"),
            (
                "clk",
                "WHERE",
                f"WHERE game_id::BIGINT NOT IN (SELECT g FROM lg WHERE d {LATER}) AND",
            ),
        ):
            if sql.startswith(f"CREATE TEMP TABLE {table} "):
                self.changed += sql.count(old)
                sql = sql.replace(old, new)
        return self.db.execute(sql, *args)


def main() -> None:
    bundle, out = (Path(p).resolve() for p in sys.argv[1:])
    out.mkdir(parents=True)
    (out / "skeleton_2027.parquet").symlink_to(bundle / "skeleton_2027.parquet")
    cfg = config(bundle, out)
    with features._connect(cfg) as db:
        proxy = Stopped(db)
        features._enrich(proxy, cfg)  # type: ignore[arg-type]
    if proxy.changed != 2:
        raise ValueError("the builder reads these sources in another way now")
    archive = Path(str(bundle) + "-replay")
    with duckdb.connect() as db:
        cal = db.execute(
            "SELECT * FROM read_parquet(?) WHERE s BETWEEN 2014 AND 2024 ORDER BY d, g, hm DESC",
            [str(archive / "apex_v3_calendar_2027.parquet")],
        ).fetchdf()
    paths = runner.RunnerPaths(Path.cwd(), bundle, archive)
    stopped = replace(paths, enrich_filename=str(out / "enrich_v2_2027.parquet"))
    old, new = (runner.run_h2_with_frames(p, cal, max_season_end=2024)[0] for p in (paths, stopped))
    day = old.game_date.dt.strftime("%Y-%m-%d").to_numpy()
    week = old.game_date.dt.strftime("%G-%V").to_numpy()
    moved = np.abs(old.h2_margin - new.h2_margin).to_numpy()
    if moved[day <= STOP].max() > 0:
        raise ValueError("an earlier forecast moved")
    truth = old.actual_margin
    a, b = ((x.h2_margin - truth).to_numpy() ** 2 for x in (new, old))
    result = {
        name: {
            "games": int(rows.sum()),
            "mean_move": round(float(moved[rows].mean()), 3),
            "largest_move": round(float(moved[rows].max()), 3),
            "margin_rmse_change": interval(a[rows], b[rows], week[rows]),
        }
        for name, (start, end) in SPANS.items()
        for rows in [(day >= start) & (day < end)]
    }
    print(json.dumps(result, indent=1))


if __name__ == "__main__":
    main()
