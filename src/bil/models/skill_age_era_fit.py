"""Fit the #243 corrections on the two registered inner regular seasons only."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import duckdb
import numpy as np

from bil.data.pilot_sources import sha256_file, write_json
from bil.features.box import FEATURES, Appearance
from bil.features.skill_bundle import SkillBundle, bundle_values
from bil.features.skill_history import target_of
from bil.features.skill_snapshot import SkillParams
from bil.models.rapm.multiseason import REPO_ROOT
from bil.models.rapm.targets import verify_protocol
from bil.models.skill_age_era import COLUMNS, design, fit_correction
from bil.models.skill_age_era_baseline import baseline_days
from bil.models.spm_build import checked_file, checked_logs, read_json

PROTOCOL = REPO_ROOT / "docs/research/skill-age-era-protocol.md"
PANEL_PIN = "0324a0a5a1a2396c9ed22b56fa46b49aa3773ad74f0919baca44550a27d6d4c0"
BASELINE_PIN = "6d988c3af63c0034674e50824221de030bf64729928c6f93044a8c96bc91c697"
INNER = (2021, 2022)


def _bundle(record: Mapping[str, Any]) -> SkillBundle:
    fields = dict(record)
    for field in ("outcomes_through", "fit_cutoff"):
        fields[field] = date.fromisoformat(fields[field])
    fields["history_seasons"] = tuple(fields["history_seasons"])
    fields["params"] = {code: SkillParams(**p) for code, p in fields["params"].items()}
    return SkillBundle(**fields)


def _panel(root: Path) -> tuple[Path, Path, dict[str, Any]]:
    manifest = read_json(checked_file(root / "manifest.json", PANEL_PIN))
    if manifest["tier"] != "retrospective_capture_bound" or manifest["seasons"] != [
        2021,
        2022,
        2023,
        2024,
    ]:
        raise ValueError("the age and era panel is outside the registered scope")
    players, league = (
        checked_file(root / name, manifest["outputs"][name])
        for name in ("player-origins.parquet", "league-opportunities.parquet")
    )
    return players, league, manifest


def _fit_rows(
    players: Path,
    league: Path,
    logs: Mapping[int, Sequence[Appearance]],
    bundle: SkillBundle,
    samples: dict[str, list[tuple[float, ...]]],
) -> None:
    season = bundle.scoring_season
    daily: dict[date, list[Appearance]] = defaultdict(list)
    for row in logs[season]:
        if row.season_type == "regular" and row.minutes_ms > 0:
            daily[row.game_date].append(row)
    with duckdb.connect() as db:
        by_player = db.execute(
            "SELECT cutoff, player_id, age_years FROM read_parquet(?) WHERE season = ?",
            [str(players), season],
        ).fetchall()
        rates = db.execute(
            """
            SELECT cutoff, feature, history_window, numerator, denominator
            FROM read_parquet(?) WHERE season = ?
            """,
            [str(league), season],
        ).fetchall()
    ages = {(day, player): age for day, player, age in by_player if age is not None}
    counts = {(day, code, window): (n, d) for day, code, window, n, d in rates}
    replay_rows = [row for year in (*bundle.history_seasons, season) for row in logs[year]]
    roster = {day: [int(r.player_id) for r in rows] for day, rows in daily.items()}
    dates = sorted(roster)
    replay_days = {dates[0], dates[len(dates) // 2], dates[-1]}
    for day, baseline in baseline_days(replay_rows, bundle, roster):
        if day in replay_days:
            reference = bundle_values(replay_rows, bundle, day, roster[day]).values
            np.testing.assert_allclose(baseline, reference, rtol=1e-10, atol=1e-12)
        for i, row in enumerate(daily[day]):
            age = ages.get((day, int(row.player_id)), np.nan)
            for j, feature in enumerate(FEATURES):
                if not np.isfinite(baseline[i, j]):
                    continue
                n, d, status = target_of(feature, row)
                if status != "observed":
                    continue
                assert n is not None and d is not None
                recent_n, recent_d = counts[day, feature.code, "current_season"]
                history_n, history_d = counts[day, feature.code, "three_prior_plus_current"]
                recent = recent_n * feature.scale / recent_d if recent_d else np.nan
                history = history_n * feature.scale / history_d if history_d else np.nan
                samples[feature.code].append(
                    (
                        float(baseline[i, j]),
                        float(n),
                        d / feature.scale,
                        float(age),
                        recent,
                        history,
                        recent_d / feature.scale,
                    )
                )


def fit_inner(data: Path, output: Path, protocol_pin: str) -> str:
    """Freeze coefficients in a new file without opening either outer box season."""
    if output.exists():
        raise FileExistsError(output)
    protocol = verify_protocol(PROTOCOL, protocol_pin, REPO_ROOT)
    processed = data / "processed"
    players, league, panel = _panel(processed / "skill-age-era" / "issue-244-v1")
    archive = processed / "expected_impact" / "issue-148-v1"
    manifest = read_json(checked_file(archive / "manifest.json", BASELINE_PIN))
    bundle_pin = manifest["outputs"]["bundles.json"]
    bundles = read_json(checked_file(archive / "bundles.json", bundle_pin))
    logs = {}
    for season in range(2018, INNER[-1] + 1):
        rows, receipt = checked_logs(data / "raw", season)
        if receipt != panel["box_sources"][str(season)]:
            raise ValueError(f"the #244 box source for {season} changed")
        logs[season] = rows
    samples: dict[str, list[tuple[float, ...]]] = defaultdict(list)
    bundle_ids = {}
    for year in INNER:
        bundle = _bundle(bundles[str(year)])
        expected = {
            str(s): panel["box_sources"][str(s)]["snapshot_sha256"] for s in range(year - 3, year)
        }
        if bundle.scoring_season != year or bundle.source_pins != expected:
            raise ValueError(f"the #148 bundle for {year} does not match #244 box inputs")
        _fit_rows(players, league, logs, bundle, samples)
        bundle_ids[str(year)] = bundle.fit_id
    coefficients = {}
    for feature in FEATURES:
        values = np.asarray(samples[feature.code], dtype=np.float64)
        baseline, observed, exposure, age, recent, history, count = values.T
        fraction = feature.scale == 1
        terms = design(age, recent, history, count, fraction=fraction)
        coefficients[feature.code] = {
            "rows": baseline.size,
            "exposure": float(exposure.sum()),
            "arms": {
                arm: fit_correction(
                    baseline, terms, observed, exposure, arm, fraction=fraction
                ).tolist()
                for arm in COLUMNS
            },
        }
    output.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with TemporaryDirectory(dir=output.parent) as temp:
        stage = Path(temp) / "coefficients.json"
        write_json(
            stage,
            {
                "protocol": protocol,
                "panel_sha256": PANEL_PIN,
                "baseline_sha256": BASELINE_PIN,
                "bundle_sha256": bundle_pin,
                "bundle_ids": bundle_ids,
                "coefficients": coefficients,
            },
        )
        stage.chmod(0o600)
        output.hardlink_to(stage)
    return sha256_file(output)
