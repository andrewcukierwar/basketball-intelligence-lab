"""Which APEX skill inputs are missing, zero or constant, by season and phase (#1001).

The builder writes a missing value as zero. This reruns its enrichment step without that, so that
the two can be told apart, and counts the rows the head really uses (positive T-30 minutes).
For draft strength the two cannot be told apart: the builder gives an undrafted player and one whom
its draft file lacks the same zero. Its missing share is left blank.
Run: ``python scripts/m15_lineage.py BUNDLE NEW_FOLDER OUT.csv``.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any

import duckdb
from m15_future_rows import config

from bil.models.apex import runner
from bil.models.apex.config import ROOKIE_GATED_COLS, TRACKING_CURATED_COLS
from bil.models.apex_upstream import features

ZEROED = re.compile(r"coalesce\((\w+),0\)::FLOAT")


UNKNOWN = {"draft_strength"}  # zero is written inside the feature itself


class KeepMissing:
    """A connection whose final export leaves missing values missing."""

    def __init__(self, db: duckdb.DuckDBPyConnection) -> None:
        self.db = db
        self.changed = 0

    def execute(self, sql: str, *args: Any) -> Any:
        if sql.startswith("COPY"):
            sql, self.changed = ZEROED.subn(r"\1::FLOAT", sql)
        return self.db.execute(sql, *args)


def rebuild(bundle: Path, out: Path) -> Path:
    out.mkdir(parents=True)
    (out / "skeleton_2027.parquet").symlink_to((bundle / "skeleton_2027.parquet").resolve())
    cfg = config(bundle, out)
    with features._connect(cfg) as db:
        proxy = KeepMissing(db)
        features._enrich(proxy, cfg)  # type: ignore[arg-type]
    if not proxy.changed:
        raise ValueError("the builder no longer writes missing values as zero in this way")
    return out / "enrich_v2_2027.parquet"


def used_by() -> dict[str, str]:
    paths = {
        "head": runner.ALL_SKILL_COLS,
        "rookie prior": ROOKIE_GATED_COLS,
        "tracking prior": TRACKING_CURATED_COLS,
    }
    out: dict[str, list[str]] = {}
    for label, columns in paths.items():
        for column in columns:
            out.setdefault(column, []).append(label)
    return {c: " + ".join(labels) for c, labels in out.items()}


def main() -> None:
    bundle, folder, out = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), sys.argv[3]
    raw = rebuild(bundle, folder)
    with duckdb.connect() as db:
        held = set(db.read_parquet(str(raw)).columns)
        chosen = {c: use for c, use in used_by().items() if c in held}
        db.execute(f"""CREATE TABLE used AS
            SELECT e.*, m.is_playoffs = 1 AS playoffs
            FROM '{bundle / "minutes_v2_2027.parquet"}' m JOIN '{raw}' e
            ON e.season_end = m.season_end AND e.game_date = m.game_date::DATE
                AND e.player_id = m.player_id
            WHERE m.min_t30 > 0""")
        parts = [
            f"""SELECT '{c}' AS feature, '{use}' AS used_by, season_end,
                if(playoffs, 'playoffs', 'regular') AS phase, count(*) AS player_games,
                {"NULL" if c in UNKNOWN else f"round(100 * avg(({c} IS NULL)::INT), 1)"}::DOUBLE
                    AS missing_pct,
                round(100 * avg(coalesce({c} = 0, false)::INT), 1) AS zero_pct,
                count(DISTINCT {c}) AS distinct_values
            FROM used GROUP BY ALL"""
            for c, use in chosen.items()
        ]
        db.execute("CREATE TABLE lineage AS " + " UNION ALL ".join(parts))
        db.execute(f"COPY (FROM lineage ORDER BY ALL) TO '{out}' (HEADER)")
        print(len(chosen), "inputs")


if __name__ == "__main__":
    main()
