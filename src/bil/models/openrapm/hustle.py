"""Complete-season hustle totals for the descriptive OpenRAPM clock."""

import csv
import importlib
from pathlib import Path
from typing import Any

import duckdb

from bil.data.pilot_sources import sha256_file
from bil.models.openrapm import RESEARCH

HUSTLE = {
    "screen_assists": "screen_assists",
    "screen_assist_points": "screen_ast_pts",
    "off_box_outs": "off_boxouts",
    "def_box_outs": "def_boxouts",
    "loose_balls_recovered": "loose_balls_recovered",
    "deflections": "deflections",
    "contested_twos": "contested_shots_2_pt",
    "contested_threes": "contested_shots_3_pt",
    "charges_drawn": "charges_drawn",
}
ASSET_REGISTERS = {
    "nba-tracking-audit-assets.csv": "defensive-tracking-audit/2026-11-23",
    "defensive-tracking-refresh-assets.csv": "defensive-tracking-refresh-2026-11-29",
}


def _assets(raw: Path, year: int) -> list[tuple[Path, str]]:
    names = {
        f"leaguehustlestatsplayer_{phase}_totals_{year + 1}.parquet"
        for phase in ("regular-season", "playoffs")
    }
    pins = {}
    for filename, dirname in ASSET_REGISTERS.items():
        with (RESEARCH / filename).open(newline="") as handle:
            for row in csv.DictReader(handle):
                if row["file"] in names:
                    pins[row["file"]] = (raw / dirname / row["file"], row["sha256"])
    return list(pins.values()) if set(pins) == names else []


def overlay(panel: Any, raw: Path, year: int) -> tuple[Any, dict[str, str]]:
    """Attach padded season-end values, with no use by partial or played-date fits."""
    assets = _assets(raw, year)
    if not assets:
        return panel, {}
    for path, pin in assets:
        if sha256_file(path) != pin:
            raise ValueError(f"Descriptive hustle asset hash changed for {path.name}")
    counts = ", ".join(f"sum({col}) AS {col}" for col in HUSTLE.values())
    with duckdb.connect() as db:
        db.read_parquet([str(path) for path, _ in assets]).create_view("hustle")
        totals = (
            db.sql(
                f"SELECT CAST(player_id AS BIGINT) AS player_id, {counts} "
                "FROM hustle WHERE min > 0 GROUP BY player_id"
            )
            .df()
            .set_index("player_id")
        )
    dashboard = importlib.import_module("openrapm.data.dashboard_rates")
    result = panel.copy()
    totals = totals.reindex(result.player_id)
    for name, column in HUSTLE.items():
        feature = f"{name}_vs_league_avg"
        if feature in result.columns:
            result[feature] = dashboard.padded_relative(
                totals[column].to_numpy(float), result.possessions.to_numpy(float), measured=False
            )
    return result, {path.name: pin for path, pin in assets}
