"""Frozen M11 input bindings and registered cohorts."""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np

from bil.data.pilot_sources import sha256_file
from bil.evaluation.m11 import align
from bil.evaluation.m11_ratings import DailyRatings, IntArray, canonical_parquet, from_records
from bil.models.ei_2025_silver_replay import SILVER_2025_PIN, _load_silver_season
from bil.models.lebron import validation as lebron
from bil.models.rapm.multiseason import SEASON_PINS, Rows, SeasonPin, assemble, load_season
from bil.models.spm_build import checked_file
from bil.models.team_outcomes import Game

RESEARCH = Path(__file__).resolve().parents[3] / "docs" / "research"
COHORTS = {
    "outer_gold_2023_25": ((2023, 2024), "previously_inspected"),
    "silver_2025_26": ((2025,), "development_exposed"),
}
BASELINES = ("team_daily", "hca")
MODEL_SLOTS = ("ei_daily", "darko_dpm", "lebron", "openrapm", "pipm", "bpm")


def read(path: Path) -> Any:
    return json.loads(path.read_text())


def verify_silver_logs(data: Path) -> dict[str, str]:
    """Verify the game and minutes histories against the existing #166 source snapshot pin."""
    pilot = data / "processed" / SILVER_2025_PIN.label / SILVER_2025_PIN.pilot_build
    manifest = read(checked_file(pilot / "manifest.json", SILVER_2025_PIN.pilot_manifest_sha256))
    raw = data / "raw" / SILVER_2025_PIN.label / "issue-133-r3-v1"
    snapshot_sha256 = manifest["source_snapshot_sha256"]
    snapshot = read(checked_file(raw / "snapshot.json", snapshot_sha256))
    sources = {asset["name"]: asset["sha256"] for asset in snapshot["artifacts"]}
    result = {"snapshot.json": snapshot_sha256}
    for name in ("player_game_logs.parquet", "team_game_logs.parquet"):
        checked_file(raw / name, sources[name])
        result[name] = sources[name]
    return result


def verify_cache(cache: Path, *, required: set[str]) -> dict[str, Any]:
    receipt: dict[str, Any] = read(cache / "rating-cache.json")
    if not required.issubset(receipt["stages"]):
        raise ValueError(f"Rating cache is missing stages {required - set(receipt['stages'])}")
    checked_file(cache / "replay.duckdb", receipt["ratings_sha256"])
    checked_file(cache / "replay.json", receipt["m96_replay_sha256"])
    if receipt["m96_archive_sha256"] != lebron.DARKO_ARCHIVE_SHA256:
        raise ValueError("Rating cache is pinned to a different M9.6 archive")
    if "lebron" in required and receipt["lebron_freeze_sha256"] != sha256_file(
        RESEARCH / "lebron-freeze-v2.json"
    ):
        raise ValueError("Rating cache is pinned to a different LEBRON freeze")
    return receipt


def replay_ratings(path: Path, model: str, seasons: Sequence[int], config: str) -> DailyRatings:
    import duckdb

    with duckdb.connect(str(path), read_only=True) as db:
        heads = {
            (_season(day), day): (level, gamma, co, cd)
            for day, level, gamma, co, cd in db.execute(
                "SELECT as_of_date, level, gamma, cold_o, cold_d FROM heads WHERE model_id = ?",
                [model],
            ).fetchall()
            if _season(day) in seasons
        }
        records = [
            (_season(day), day, *values)
            for day, *values in db.execute(
                """
                SELECT as_of_date, player_id, o_impact, d_impact, uncertainty_std
                FROM ratings WHERE model_id = ?
            """,
                [model],
            ).fetchall()
            if (_season(day), day) in heads
        ]
    adapter = from_records(model, config, records, heads)
    if model in {"darko_dpm", "ei_daily"}:
        # The M9.6 day schedule has no official team-game record for these Cup dates.
        # Its native possession replay carries the most recent available daily fit.
        absent = {(2024, date(2024, 12, 14)), (2025, date(2025, 12, 13))}
        carry = {
            (year, missing): max(day for s, day in adapter.days if s == year and day < missing)
            for year, missing in absent
            if year in seasons
        }
        return replace(adapter, carry=carry)
    return adapter


def _season(day: date) -> int:
    return day.year if day.month >= 7 else day.year - 1


def openrapm_ratings(root: Path, seasons: Sequence[int]) -> DailyRatings:
    import duckdb

    freeze = RESEARCH / "openrapm-freeze-v3.json"
    config = sha256_file(freeze)
    release = read(RESEARCH / "openrapm-validation-v3-results.json")
    if release["freeze_sha256"] != config:
        raise ValueError("OpenRAPM release/freeze mismatch")
    partitions = release["health"]["partitions"]
    rows, heads = [], {}
    with duckdb.connect() as db:
        for season in seasons:
            path = root / "asof" / str(season) / "ratings.parquet"
            checked_file(path, partitions[f"asof/{season}"]["ratings_sha256"])
            db.read_parquet(str(path)).create_view("ratings", replace=True)
            if db.execute(
                """
                SELECT count(*) FROM ratings
                WHERE season IS DISTINCT FROM ? OR cutoff IS NULL OR fit_through IS NULL
                   OR fit_through >= cutoff OR carryover_fit_through >= cutoff
            """,
                [season],
            ).fetchone() != (0,):
                raise ValueError(f"Invalid OpenRAPM clock for {season}")
            for day, level in db.execute(
                "SELECT DISTINCT cutoff, poss_points_per100 FROM ratings"
            ).fetchall():
                if (season, day) in heads:
                    raise ValueError(f"Multiple OpenRAPM scoring levels for {day}")
                heads[season, day] = level, None, 0.0, 0.0
            rows.extend(
                db.execute("""
                SELECT season, cutoff, player_id, openrapm_off, openrapm_def, NULL FROM ratings
            """).fetchall()
            )
    return from_records("openrapm", config, rows, heads)


def load_rating_adapter(
    model: str,
    data: Path,
    replay: Path,
    seasons: Sequence[int],
    *,
    canonical: tuple[Path, str] | None = None,
) -> DailyRatings:
    if canonical is not None:
        return canonical_parquet(model, canonical[1], canonical[0])
    if model == "openrapm":
        return openrapm_ratings(data / "processed" / "openrapm" / "v3", seasons)
    if model in {"lebron", "lebron_native"}:
        config = sha256_file(RESEARCH / "lebron-freeze-v2.json")
    elif model in ("ei_daily", "darko_dpm"):
        config = lebron.DARKO_ARCHIVE_SHA256
    else:
        raise ValueError(f"{model} needs a frozen canonical rating artifact")
    return replay_ratings(replay, model, seasons, config)


def season_pin(season: int) -> SeasonPin:
    return SILVER_2025_PIN if season == 2025 else SEASON_PINS[season]


def load_rows(processed: Path, seasons: Sequence[int], temp: Path) -> Rows:
    loads = [
        _load_silver_season(processed, year, SILVER_2025_PIN, temp)
        if year == 2025
        else load_season(processed, year, seasons, temp, SEASON_PINS)
        for year in seasons
    ]
    return assemble(loads)


def archived_inputs(data: Path, baseline: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    processed = data / "processed"
    reference = read(
        checked_file(
            processed / lebron.DARKO_ARCHIVE,
            lebron.DARKO_ARCHIVE_SHA256,
        )
    )
    release = read(RESEARCH / "openrapm-validation-v3-results.json")
    checked_file(baseline, release["baseline_export"])
    with np.load(baseline, allow_pickle=False) as saved:
        if str(saved["freeze"]) != release["freeze_sha256"]:
            raise ValueError("Archived baseline/release mismatch")
        captures = {
            label: {
                key[len(label) + 1 :]: saved[key]
                for key in saved.files
                if key.startswith(f"{label}/")
            }
            for label in COHORTS
        }
    return reference, captures


def match_possessions(rows: Rows, capture: dict[str, Any]) -> IntArray:
    regular = np.flatnonzero(~rows.playoff)
    keys = list(zip(capture["game_id"].tolist(), capture["possession_seq"].tolist(), strict=True))
    source = [(rows.game_ids[rows.game[i]], int(rows.possession_seq[i])) for i in regular]
    selected = regular[align(keys, source)]
    np.testing.assert_allclose(rows.y[selected], capture["y"], atol=1e-9, rtol=0)
    return selected


def match_games(
    games: Sequence[Game], capture: dict[str, Any], seasons: Sequence[int]
) -> list[Game]:
    eligible = [
        g
        for g in games
        if g.season in seasons and not g.playoff and g.home is not None and g.away is not None
    ]
    positions = align(capture["games"].tolist(), [g.game_id for g in eligible])
    result = [eligible[i] for i in positions]
    np.testing.assert_allclose([g.margin for g in result], capture["margin"], atol=0, rtol=0)
    return result
