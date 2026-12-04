"""Historical NBA box-log inputs used by the DARKO follow-up experiments."""

from __future__ import annotations

from pathlib import Path

import duckdb

from bil.features.box import Appearance
from bil.features.box_build import load_appearances

# Prefer the later canonical revision where multiple archived snapshots exist.
ARCHIVES = (
    "batch4-v1",
    "issue-105-v1",
    "batch4-v1",
    "issue-97-v1",
    "issue-97-v1",
    "issue-97-v1",
    "issue-97-v1",
    "issue-111-v1",
    "issue-111-v1",
    "issue-90-v1",
    "issue-111-v1",
    "issue-98-v1",
    "issue-98-v1",
    "issue-98-v1",
    "issue-98-v1",
    "issue-96-v1",
    "issue-25-v1",
)


def load_warmup(raw: Path) -> list[Appearance]:
    """Load 2001–18 regular and playoff appearances through the canonical box validator."""
    rows: list[Appearance] = []
    with duckdb.connect() as conn:
        for season, snapshot in enumerate(ARCHIVES, start=2001):
            label = f"{season}-{(season + 1) % 100:02d}"
            batch, _ = load_appearances(conn, raw / label / snapshot, season_start_year=season)
            rows.extend(a for a in batch if a.minutes_ms > 0)
    return rows
