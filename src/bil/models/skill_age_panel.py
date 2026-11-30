"""Build a private dated age and league opportunity panel from exposed box logs."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import duckdb
import numpy as np
from numpy.typing import NDArray

from bil.data.pilot_sources import sha256_file, write_json
from bil.data.player_identity import (
    AGE_ARTIFACT_MANIFEST_SHA256,
    AGE_ARTIFACT_PARQUET_SHA256,
    EASTERN,
    AgeRecord,
    IdentityError,
    age_at_origin,
    load_pinned_age_records,
)
from bil.features.box import FEATURES, Appearance
from bil.models.rapm.final_history_inputs import REGISTRATION, REGISTRATION_SHA256
from bil.models.rapm.multiseason import REPO_ROOT, SEASON_PINS
from bil.models.rapm.targets import verify_protocol
from bil.models.skill_era import league_opportunity_summary
from bil.models.spm_build import checked_file, checked_log_snapshot, checked_logs, read_json

FIRST_INPUT = 2018
PANEL_SEASONS = (2021, 2022, 2023, 2024)
SOURCE_CONTRACT = "docs/research/player-age-roster-inputs.md"
SOURCE_SHA256 = "ce0253489b7761ec6c679ceac319970d94d58b25781a4ad432de6c31f44f8070"
CODES = tuple(feature.code for feature in FEATURES)
COUNTS = ("numerator", "denominator", "observed", "missing", "zero_exposure")


@dataclass(frozen=True)
class PanelDay:
    day: date
    players: tuple[int, ...]
    appearances: tuple[int, ...]
    first_observed_in_current_season: tuple[bool, ...]
    age: tuple[float, ...]
    status: tuple[str, ...]
    totals: NDArray[np.int64]
    latest: NDArray[np.int64]


def _day_totals(
    rows: Sequence[Appearance], day: date
) -> tuple[NDArray[np.int64], NDArray[np.int64]]:
    counts = league_opportunity_summary(rows, day + timedelta(days=1), since=day)
    totals = np.asarray(
        [[getattr(counts[code], field) for field in COUNTS] for code in CODES], dtype=np.int64
    )
    last = np.where(totals[:, 2] > 0, day.toordinal(), 0)
    return totals, last


def panel_days(
    season: int, season_logs: Mapping[int, Sequence[Appearance]], ages: Mapping[int, AgeRecord]
) -> Iterator[PanelDay]:
    """Yield midnight-Eastern features before consuming each day's positive appearances."""
    years = tuple(range(season - 3, season + 1))
    if any(year not in season_logs for year in years):
        raise ValueError("a dated age panel requires all three prior-season opportunity logs")
    earlier: list[Appearance] = []
    current: dict[date, list[Appearance]] = defaultdict(list)
    for year in years:
        rows = season_logs[year]
        if len({(row.game_id, row.player_id) for row in rows}) != len(rows):
            raise ValueError("duplicate player-game opportunities in an age-panel input season")
        for row in rows:
            if year == season:
                current[row.game_date].append(row)
            elif row.minutes_ms > 0:
                earlier.append(row)
    if not current or any(row.game_date >= min(current) for row in earlier):
        raise ValueError("prior-season opportunities must precede the current season")
    appearances = Counter(int(row.player_id) for row in earlier)
    previous_players = set(appearances)
    first_day = min(current)
    earlier_totals = league_opportunity_summary(earlier, first_day)
    values = np.asarray(
        [[getattr(earlier_totals[c], field) for field in COUNTS] for c in CODES], dtype=np.int64
    )
    last = np.asarray(
        [
            observed_date.toordinal()
            if (observed_date := earlier_totals[c].latest_observed_date)
            else 0
            for c in CODES
        ],
        dtype=np.int64,
    )
    totals = np.stack((values, np.zeros_like(values)))
    latest = np.stack((last, np.zeros_like(last)))
    for day, rows in sorted(current.items()):
        players = tuple(sorted(appearances))
        status: list[str] = []
        years_old = []
        origin = datetime.combine(day, time.min, tzinfo=EASTERN)
        for player in players:
            record = ages.get(player)
            try:
                age = age_at_origin(ages, player, origin, strict=False)
            except IdentityError:
                age = float("nan")
                status.append(
                    record.status
                    if record is not None and record.status != "verified"
                    else "invalid_verified_age"
                    if record is not None
                    else "missing_id"
                )
            else:
                status.append("verified")
            years_old.append(age)
        yield PanelDay(
            day,
            players,
            tuple(appearances[p] for p in players),
            tuple(p not in previous_players for p in players),
            tuple(years_old),
            tuple(status),
            totals.copy(),
            latest.copy(),
        )
        qualified = [row for row in rows if row.minutes_ms > 0]
        appearances.update(int(row.player_id) for row in qualified)
        added, dates = _day_totals(qualified, day)
        totals += added
        latest = np.maximum(latest, dates)


def _write_panel(
    tmp: Path, logs: Mapping[int, Sequence[Appearance]], ages: Mapping[int, AgeRecord]
) -> dict[str, Any]:
    profile = {}
    with duckdb.connect() as db:
        db.execute("""CREATE TABLE players(
            season INTEGER, cutoff DATE, player_id BIGINT, prior_games INTEGER,
            first_observed_in_current_season BOOLEAN, age_years DOUBLE, age_status VARCHAR)""")
        db.execute("""CREATE TABLE league(
            season INTEGER, cutoff DATE, window VARCHAR, feature VARCHAR, unit VARCHAR,
            numerator BIGINT, denominator BIGINT, observed BIGINT, missing BIGINT, zero_exposure BIGINT,
            latest_observed_date DATE)""")
        for season in PANEL_SEASONS:
            summary: Counter[str] = Counter()
            missing: Counter[str] = Counter()
            for block in panel_days(season, logs, ages):
                if any(d >= block.day.toordinal() for d in block.latest.ravel()):
                    raise ValueError("a league opportunity reached or followed the panel cutoff")
                db.register(
                    "player_day",
                    {
                        "player_id": np.asarray(block.players, dtype=np.int64),
                        "prior_games": np.asarray(block.appearances, dtype=np.int64),
                        "rookie_proxy": np.asarray(
                            block.first_observed_in_current_season, dtype=bool
                        ),
                        "age": np.asarray(block.age, dtype=np.float64),
                        "status": np.asarray(block.status, dtype=str),
                    },
                )
                db.execute(
                    """INSERT INTO players SELECT ?, ?, player_id, prior_games, rookie_proxy,
                           CASE WHEN isfinite(age) THEN age ELSE NULL END, status FROM player_day""",
                    [season, block.day],
                )
                db.unregister("player_day")
                db.executemany(
                    "INSERT INTO league VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    [
                        (
                            season,
                            block.day,
                            name,
                            feature.code,
                            "fraction" if feature.scale == 1 else "per_36_minutes",
                            *map(int, values),
                            date.fromordinal(int(latest)) if latest else None,
                        )
                        for i, name in enumerate(("three_prior_plus_current", "current_season"))
                        for feature, values, latest in zip(
                            FEATURES, block.totals[i], block.latest[i], strict=True
                        )
                    ],
                )
                summary["dates"] += 1
                summary["player_origins"] += len(block.players)
                summary["fewer_than_20_appearances"] += sum(n < 20 for n in block.appearances)
                summary["first_observed_in_current_season"] += sum(
                    block.first_observed_in_current_season
                )
                summary["league_origins"] += 2 * len(FEATURES)
                missing.update(block.status)
            profile[str(season)] = {**summary, "age_status": dict(missing)}
        db.execute(
            "COPY (SELECT * FROM players ORDER BY season, cutoff, player_id) TO ? (FORMAT parquet)",
            [str(tmp / "player-origins.parquet")],
        )
        db.execute(
            "COPY (SELECT * FROM league ORDER BY season, cutoff, window, feature) TO ? (FORMAT parquet)",
            [str(tmp / "league-opportunities.parquet")],
        )
    return profile


def build_age_era_panel(data: Path, output: Path) -> str:
    """Materialize the registered exposed player-day and league features without fitting."""
    if output.exists():
        raise FileExistsError(output)
    code = verify_protocol(REPO_ROOT / SOURCE_CONTRACT, SOURCE_SHA256, REPO_ROOT)
    registered = read_json(checked_file(REPO_ROOT / REGISTRATION, REGISTRATION_SHA256))
    raw, processed = data / "raw", data / "processed"
    ages = load_pinned_age_records(processed / "player-age-v2-2026-11-29")
    logs, pins = {}, {}
    for season in range(FIRST_INPUT, PANEL_SEASONS[-1] + 1):
        if season <= 2022:
            logs[season], pins[str(season)] = checked_logs(raw, season)
        else:
            spec = registered["box"][str(season)]
            directory = raw / SEASON_PINS[season].label / spec["snapshot"]
            logs[season], pins[str(season)] = checked_log_snapshot(
                directory, season, spec["snapshot_sha256"]
            )
    output.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    with TemporaryDirectory(prefix=".bil-age-era-", dir=output.parent) as folder:
        stage = Path(folder) / "panel"
        stage.mkdir(mode=0o700)
        profile = _write_panel(stage, logs, ages)
        write_json(
            stage / "manifest.json",
            {
                "schema_version": 1,
                "code": code,
                "tier": "retrospective_capture_bound",
                "age_manifest_sha256": AGE_ARTIFACT_MANIFEST_SHA256,
                "age_parquet_sha256": AGE_ARTIFACT_PARQUET_SHA256,
                "box_registration_sha256": REGISTRATION_SHA256,
                "box_sources": pins,
                "seasons": list(PANEL_SEASONS),
                "profile": profile,
                "outputs": {path.name: sha256_file(path) for path in sorted(stage.iterdir())},
            },
        )
        stage.rename(output)
    return sha256_file(output / "manifest.json")
