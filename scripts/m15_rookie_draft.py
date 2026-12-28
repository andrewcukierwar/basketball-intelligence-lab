"""How far APEX ratings move once the 2026 draft class is no longer rated as undrafted (#1003).

The builder's draft file ends with the 2025 draft. This replays the ratings with the class added
(25 min). It reads no result to choose anything and changes no default.
Run: ``python scripts/m15_rookie_draft.py BUNDLE SUPPLEMENT.parquet OUT``.
"""

from __future__ import annotations

import sys
from dataclasses import replace
from pathlib import Path

import duckdb
from m15_future_rows import config

from bil.models.apex_upstream import ratings

DRAFT = "data/processed/nba-enrich-v2/draft_history.parquet"


def shadow_root(out: Path, supplement: Path) -> Path:
    """The repository's data folder by links, except for the draft file, which gains the class."""
    root = out / "root"
    enrich = root / Path(DRAFT).parent
    enrich.mkdir(parents=True)
    for source, target in (
        (Path("data"), root / "data"),
        (Path("data/processed"), root / "data/processed"),
        (Path(DRAFT).parent, enrich),
    ):
        for item in source.iterdir():
            if not (target / item.name).exists() and item.name != Path(DRAFT).name:
                (target / item.name).symlink_to(item.resolve())
    with duckdb.connect() as db:
        db.execute(
            f"COPY (SELECT draft_year, player_id, overall_pick FROM '{DRAFT}' UNION ALL "
            f"SELECT draft_year, player_id, overall_pick FROM '{supplement}') "
            f"TO '{root / DRAFT}' (FORMAT parquet)"
        )
    return root


def main() -> None:
    bundle, supplement, out = (Path(p).resolve() for p in sys.argv[1:])
    out.mkdir(parents=True)
    root = shadow_root(out, supplement)
    for file in bundle.iterdir():
        if not file.name.startswith(("ratings_", "team_", "gold_", "enrich_v2")):
            (out / file.name).symlink_to(file.resolve())
    with duckdb.connect() as db:
        enrich = bundle / "enrich_v2_2027.parquet"
        db.execute(f"""COPY (
            SELECT e.* REPLACE (if(e.season_end = 2027 AND d.overall_pick IS NOT NULL,
                ln(61 / least(60, d.overall_pick)), e.draft_strength)::FLOAT AS draft_strength)
            FROM '{enrich}' e LEFT JOIN '{supplement}' d ON d.player_id = e.player_id
        ) TO '{out / enrich.name}' (FORMAT parquet)""")
    ratings.build_ratings(replace(config(bundle, out), root=root))


if __name__ == "__main__":
    main()
