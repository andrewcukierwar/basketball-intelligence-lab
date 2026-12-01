"""Freeze each #243 outer game day before advancing the Skills state."""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import duckdb
import numpy as np

from bil.data.pilot_inputs import nba_game_id
from bil.data.pilot_sources import sha256_file, write_json
from bil.features.box import FEATURES, Appearance
from bil.features.box_build import PLAYER_LOG, TEAM_LOG, load_appearances
from bil.features.skill_bundle import bundle_values
from bil.models.rapm.multiseason import REPO_ROOT, SEASON_PINS
from bil.models.rapm.targets import verify_protocol
from bil.models.skill_age_era import COLUMNS, design, forecast
from bil.models.skill_age_era_baseline import SkillsReplay
from bil.models.skill_age_era_fit import BASELINE_PIN, PANEL_PIN, PROTOCOL, _bundle, _panel
from bil.models.spm_build import checked_file, checked_logs, read_json

OUTER = (2023, 2024)
ARMS = ("baseline", *COLUMNS)
CODES = tuple(f.code for f in FEATURES)
INNER_PIN = "e038556c8dbc68bca7108cbb802d257b91bd589772a7e225aed37c9d09554cea"
PROTOCOL_PIN = "34068c1ce4e254be6aa5f6de192cbbca0e48e83101eb189eeae781f9905d4fe4"


def box_source(raw: Path, season: int, pin: dict[str, Any]) -> Path:
    if season not in OUTER:
        raise ValueError("outside the #243 outer season scope")
    directory = raw / SEASON_PINS[season].label / str(pin["snapshot"])
    manifest = read_json(checked_file(directory / "snapshot.json", pin["snapshot_sha256"]))
    if manifest["season_start_year"] != season:
        raise ValueError("outer box snapshot has the wrong season")
    assets = {row["name"]: row for row in manifest["artifacts"]}
    for name in (PLAYER_LOG, TEAM_LOG):
        checked_file(directory / name, assets[name]["sha256"])
    return directory


def game_keys(
    db: duckdb.DuckDBPyConnection, directory: Path, season: int
) -> dict[date, list[tuple[str, int]]]:
    """Project identities and schedule only, including zero-minute and cold players."""
    rows = db.execute(
        """SELECT game_date, game_id, player_id, season FROM read_parquet(?)
           WHERE left(game_id, 3) IN ('002', '004') ORDER BY 1, 2, CAST(player_id AS BIGINT)""",
        [str(directory / PLAYER_LOG)],
    ).fetchall()
    by_day = defaultdict(list)
    seen = set()
    for day, game, player_id, label in rows:
        key = (nba_game_id(game), int(player_id))
        if (
            key in seen
            or key[1] <= 0
            or label != season + 1
            or not date(season, 7, 1) <= day < date(season + 1, 7, 1)
        ):
            raise ValueError("invalid or duplicate outer appearance key")
        seen.add(key)
        by_day[day].append(key)
    if not by_day:
        raise ValueError("empty outer appearance calendar")
    return dict(by_day)


def _season(
    raw: Path,
    stage: Path,
    year: int,
    panel: dict[str, Any],
    player_path: Path,
    league_path: Path,
    history: list[Appearance],
    bundle_record: dict[str, Any],
    coefficients: dict[str, Any],
) -> list[dict[str, Any]]:
    bundle = _bundle(bundle_record)
    parents = {
        str(s): panel["box_sources"][str(s)]["snapshot_sha256"] for s in range(year - 3, year)
    }
    if bundle.scoring_season != year or bundle.source_pins != parents:
        raise ValueError("outer Skills bundle parents do not match the age panel")
    directory = box_source(raw, year, panel["box_sources"][str(year)])
    folder = stage / str(year)
    folder.mkdir(mode=0o700)
    with duckdb.connect() as db:
        keys = game_keys(db, directory, year)
        player_rows = db.execute(
            """SELECT cutoff, player_id, age_years, prior_games, first_observed_in_current_season
               FROM read_parquet(?) WHERE season = ?""",
            [str(player_path), year],
        ).fetchall()
        league_rows = db.execute(
            """SELECT cutoff, feature, history_window, numerator, denominator, latest_observed_date
               FROM read_parquet(?) WHERE season = ?""",
            [str(league_path), year],
        ).fetchall()
        roster = {
            (d, p): (a if a is not None else np.nan, n, rookie)
            for d, p, a, n, rookie in player_rows
        }
        league = {(d, f, w): (n, x) for d, f, w, n, x, _ in league_rows}
        if (
            len(roster) != len(player_rows)
            or len(league) != len(league_rows)
            or any(last is not None and last >= day for day, _, _, _, _, last in league_rows)
        ):
            raise ValueError("invalid age or league forecast keys")
        replay = SkillsReplay(history, bundle, min(keys))
        history = list(history)
        dates = sorted(keys)
        audits = {dates[0], dates[len(dates) // 2], dates[-1]}
        records = []
        for day in dates:
            games, players = zip(*keys[day], strict=True)
            baseline = replay.values(day, players)
            gap = None
            if day in audits:
                ref = bundle_values(history, bundle, day, players).values
                np.testing.assert_allclose(baseline, ref, rtol=1e-10, atol=1e-12)
                gap = float(np.nanmax(np.abs(baseline - ref)))
            profile = [roster.get((day, player)) for player in players]
            present = np.array([p is not None for p in profile], dtype=bool)
            age = np.array([p[0] if p else np.nan for p in profile], dtype=float)
            prior = np.array([p[1] if p else -1 for p in profile], dtype=np.int64)
            rookie = np.array([p[2] if p else False for p in profile], dtype=bool)
            predictions = np.empty((len(games), len(CODES), len(ARMS)))
            predictions[:, :, 0] = baseline
            for j, feature in enumerate(FEATURES):
                n, d = league[day, feature.code, "current_season"]
                old_n, old_d = league[day, feature.code, "three_prior_plus_current"]
                scale = feature.scale
                terms = design(
                    age,
                    np.full(age.size, n * scale / d if d else np.nan),
                    np.full(age.size, old_n * scale / old_d if old_d else np.nan),
                    np.full(age.size, d / scale),
                    fraction=scale == 1,
                )
                terms[~present] = 0
                for k, arm in enumerate(COLUMNS, 1):
                    beta = np.asarray(coefficients[feature.code]["arms"][arm])
                    predictions[:, j, k] = forecast(
                        baseline[:, j], terms, beta, arm, fraction=scale == 1
                    )
            name = f"{day.isoformat()}.npz"
            path = folder / name
            np.savez_compressed(
                path,
                game=np.asarray(games, dtype=str),
                player=np.asarray(players, dtype=np.int64),
                prediction=predictions,
                panel=present,
                age=age,
                prior=prior,
                rookie=rookie,
            )
            records.append(
                {
                    "date": day.isoformat(),
                    "rows": len(games),
                    "sha256": sha256_file(path),
                    "parity_gap": gap,
                }
            )
            # This day is already frozen. Load its appearances solely for strictly later days.
            if day != dates[-1]:
                played, _ = load_appearances(
                    db, directory, season_start_year=year, since=day, before=day + timedelta(days=1)
                )
                if {(r.game_id, int(r.player_id)) for r in played} != set(keys[day]):
                    raise ValueError("completed day does not match the frozen schedule")
                replay.ingest(played)
                history.extend(played)
    return records


def freeze_outer(data: Path, output: Path, inner: Path) -> str:
    if output.exists():
        raise FileExistsError(output)
    protocol = verify_protocol(PROTOCOL, PROTOCOL_PIN, REPO_ROOT)
    fit = read_json(checked_file(inner, INNER_PIN))
    if (
        fit["protocol"]["sha256"] != PROTOCOL_PIN
        or fit["panel_sha256"] != PANEL_PIN
        or fit["baseline_sha256"] != BASELINE_PIN
    ):
        raise ValueError("inner coefficients do not match the registered study")
    raw, processed = data / "raw", data / "processed"
    players, league, panel = _panel(processed / "skill-age-era" / "issue-244-v1")
    archive = processed / "expected_impact" / "issue-148-v1"
    manifest = read_json(checked_file(archive / "manifest.json", BASELINE_PIN))
    if manifest["outputs"]["bundles.json"] != fit["bundle_sha256"]:
        raise ValueError("Skills archive does not match the inner fit")
    bundles = read_json(checked_file(archive / "bundles.json", fit["bundle_sha256"]))
    prior = {}
    for year in (2020, 2021, 2022):
        rows, receipt = checked_logs(raw, year)
        if receipt != panel["box_sources"][str(year)]:
            raise ValueError("earlier Skills inputs changed")
        prior[year] = rows
    output.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with TemporaryDirectory(dir=output.parent) as temp:
        stage = Path(temp) / "forecasts"
        stage.mkdir(mode=0o700)
        records = {}
        for year in OUTER:
            if year == 2024:
                source = box_source(raw, 2023, panel["box_sources"]["2023"])
                with duckdb.connect() as db:
                    prior[2023], _ = load_appearances(
                        db, source, season_start_year=2023, before=date(2024, 7, 1)
                    )
            history = [row for s in range(year - 3, year) for row in prior[s]]
            records[str(year)] = _season(
                raw,
                stage,
                year,
                panel,
                players,
                league,
                history,
                bundles[str(year)],
                fit["coefficients"],
            )
        write_json(
            stage / "index.json",
            {
                "protocol": protocol,
                "inner_sha256": INNER_PIN,
                "panel_sha256": PANEL_PIN,
                "arms": list(ARMS),
                "features": list(CODES),
                "seasons": records,
            },
        )
        stage.rename(output)
    return sha256_file(output / "index.json")
