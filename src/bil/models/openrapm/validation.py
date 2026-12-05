"""Freeze and score the played-date OpenRAPM R2 reference on matched DARKO rows."""

from __future__ import annotations

import argparse
import importlib
import json
import subprocess
from collections.abc import Sequence
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import duckdb
import numpy as np

from bil.data.pilot_sources import sha256_file
from bil.models.darko import validation as darko
from bil.models.expected_impact_outer import ADDENDUM, parse_config
from bil.models.openrapm import REPO_ROOT, RESEARCH, UPSTREAM_REVISION
from bil.models.openrapm.coverage import DEFAULT_REGISTRATION, _pinned_table, _registered_pins
from bil.models.openrapm.development import ROSTER_MANIFEST_SHA256
from bil.models.openrapm.health import check_cache, check_ratings
from bil.models.openrapm.reference import (
    ARMS,
    CLOCK,
    EARLY_DEVELOPMENT_YEARS,
    EXPOSURE,
    PENALTY,
    SHRINK_PARENTS,
    Season,
    source_modules,
)
from bil.models.rapm.multiseason import paired_delta, verdict, week_clusters
from bil.models.refresh_cadence import _published_games
from bil.models.team_outcomes import (
    BoxIndex,
    Game,
    Snapshot,
    fit_calibration,
    metrics,
    normal_cdf,
    oracle_minutes,
    paired,
    project_minutes,
    team_net,
)

FREEZE = RESEARCH / "openrapm-freeze-v3.json"
DEVELOPMENT = EARLY_DEVELOPMENT_YEARS
PERIODS = {"outer_gold_2023_25": (2023, 2024), "silver_2025_26": (2025,)}
CAPTURES = RESEARCH / "openrapm-coverage.json"
CONFIG = "openrapm-r2-played-date-v3"
V2_DEVELOPMENT = RESEARCH / "openrapm-development-v2-results.json"


def _pins(cache: Path, upstream: Path) -> dict[str, Any]:
    # Pin only development artifacts here. Outer donor roll forward is fixed by the
    # season boundary rule and each daily artifact records the resulting parent hashes.
    archive = json.loads(CAPTURES.read_text())["seasons"]
    versions = {f.name: sha256_file(f) for f in sorted(Path(__file__).parent.glob("*.py"))}
    return {
        "config": CONFIG,
        "early_development": sha256_file(cache / "early-development.json"),
        "v2_development": sha256_file(V2_DEVELOPMENT),
        "clock": CLOCK,
        "upstream_revision": UPSTREAM_REVISION,
        "booster_params": sha256_file(upstream / "params/booster_params_lgb1_tune2.json"),
        "code": versions,
        "agreement_code": sha256_file(REPO_ROOT / "scripts/openrapm_agreement.py"),
        "report_code": sha256_file(REPO_ROOT / "scripts/openrapm_v3_report.py"),
        "matched_baseline_code": sha256_file(Path(darko.__file__)),
        "roster_manifest": ROSTER_MANIFEST_SHA256,
        "cohort_registration": sha256_file(DEFAULT_REGISTRATION),
        "calibration_seasons": list(DEVELOPMENT),
        "fold_seasons": PERIODS,
        "arms": list(ARMS),
        "prior_ridge": PENALTY,
        "shrink_parent_count": SHRINK_PARENTS,
        "box_parents": "all eligible archived seasons",
        "box_adj_projection": "upstream spread_held with exact team re-projection for trades",
        "capture_dates": {
            label: {key: source[key] for key in ("earliest_model_receipt", "latest_model_receipt")}
            for label, source in archive.items()
        },
        "exposure": EXPOSURE,
        "training": {
            path.parent.name: sha256_file(path)
            for path in sorted(cache.glob("training-*/manifest.json"))
            if int(path.parent.name.split("-")[1]) < 2023
        },
        "warmup": {
            path.stem: sha256_file(path)
            for path in sorted(cache.glob("warmup-*.json"))
            if int(path.stem.split("-")[1]) < 2023
        },
        "lines": {
            path.stem: sha256_file(path)
            for path in sorted(cache.glob("line-*.json"))
            if int(path.stem.split("-")[1]) < 2023
        },
        "rejected": {
            path.stem: sha256_file(path)
            for path in sorted(cache.glob("rejected-*.json"))
            if int(path.stem.rsplit("-", 1)[-1]) < 2023
        },
        "donors": {
            path.stem: sha256_file(path)
            for path in sorted(cache.glob("donor-*.json"))
            if int(path.stem.split("-")[1]) < 2023
        },
    }


def require_freeze(cache: Path, upstream: Path) -> dict[str, Any]:
    if not FREEZE.is_file():
        raise ValueError("Commit the OpenRAPM freeze before outer scoring")
    try:
        committed = subprocess.check_output(
            [
                "git",
                "-C",
                str(REPO_ROOT),
                "show",
                f"HEAD:{FREEZE.relative_to(REPO_ROOT).as_posix()}",
            ]
        )
    except subprocess.CalledProcessError as exc:
        raise ValueError("Commit the OpenRAPM freeze before outer scoring") from exc
    if committed != FREEZE.read_bytes():
        raise ValueError("The OpenRAPM freeze differs from the committed freeze")
    freeze: dict[str, Any] = json.loads(committed)
    if freeze["pins"] != json.loads(json.dumps(_pins(cache, upstream))):
        raise ValueError("OpenRAPM inputs or configuration differ from the committed freeze")
    return freeze


def _ratings(path: Path, clock: str, year: int) -> Any:
    folder = path / clock / str(year)
    manifest = json.loads((folder / "manifest.json").read_text())
    table = folder / "ratings.parquet"
    if sha256_file(table) != manifest["ratings_sha256"]:
        raise ValueError(f"Ratings digest mismatch for {year}")
    with duckdb.connect() as db:
        rows = db.read_parquet(str(table)).df()
    rows["cutoff"] = rows.cutoff.dt.date
    rows["fit_through"] = rows.fit_through.dt.date
    if clock != "descriptive" and (rows.fit_through >= rows.cutoff).any():
        raise ValueError("Daily ratings contain a same-day or future parent")
    if "carryover_fit_through" in rows:
        carried = rows.loc[rows.carryover_fit_through.notna()]
        if (carried.carryover_fit_through.dt.date >= carried.cutoff).any():
            raise ValueError("Carryover ratings contain a same-day or future parent")
    if rows.duplicated(["cutoff", "player_id"]).any():
        raise ValueError(f"Duplicate player/cutoff ratings in {year}")
    return rows


def _context(data: Path) -> tuple[list[Game], BoxIndex, float, dict[str, Any]]:
    config, _ = _published_games(data / "processed")
    logs, games = darko._load_all_logs_and_games(
        data / "raw", parse_config((REPO_ROOT / ADDENDUM).read_text())
    )
    return games, BoxIndex.build(logs), float(config["pace"]), config["calibration"]


def raw_margins(
    games: Sequence[Game],
    days: dict[date, Any],
    index: BoxIndex,
    pace: float,
    *,
    oracle: bool = False,
) -> dict[str, np.ndarray]:
    by_date: dict[date, dict[str, Snapshot]] = {}
    result: dict[str, list[float]] = {arm: [] for arm in ARMS}
    for g in games:
        if g.home is None or g.away is None or g.margin is None:
            raise ValueError("Game is absent from the matched margin sample")
        if g.day not in by_date:
            rating = days[g.day].set_index("player_id")
            by_date[g.day] = {
                arm: Snapshot(g.day, rating[f"{arm}_total"].to_dict(), 0.0, arm) for arm in ARMS
            }
        if oracle:
            home, away = (
                oracle_minutes(index, g.game_id, g.home),
                oracle_minutes(index, g.game_id, g.away),
            )
        else:
            home = project_minutes(index, g.season, g.home, g.day).minutes
            away = project_minutes(index, g.season, g.away, g.day).minutes
        for arm, rating in by_date[g.day].items():
            result[arm].append((team_net(home, rating)[0] - team_net(away, rating)[0]) * pace / 100)
    return {arm: np.asarray(values, dtype=float) for arm, values in result.items()}


def _groups(artifact: Path, years: Sequence[int], *, clock: str = "asof") -> dict[date, Any]:
    return {
        day: table
        for year in years
        for day, table in _ratings(artifact, clock, year).groupby("cutoff")
    }


def freeze(data: Path, artifact: Path, cache: Path, upstream: Path) -> dict[str, Any]:
    check_cache(cache, outer=False)
    check_ratings(artifact, cache, outer=False)
    all_games, index, pace, ei39 = _context(data)
    early = json.loads((cache / "early-development.json").read_text())
    _verify_development_receipt(artifact, early)
    if not early["promoted"] or not _development_gate(early["seasons"]):
        raise ValueError("The v3 early development health and MSE gate did not pass")
    clock = "asof"
    days = _groups(artifact, DEVELOPMENT, clock=clock)
    games = [
        g
        for g in all_games
        if g.season in DEVELOPMENT and not g.playoff and g.margin is not None and g.day in days
    ]
    if not games or max(g.day for g in games) >= date(2023, 7, 1):
        raise ValueError("Calibration needs eligible pre-July-2023 games")
    raw = raw_margins(games, days, index, pace)
    margins = np.asarray([g.margin for g in games], dtype=float)
    return {
        "pins": _pins(cache, upstream),
        "margin_calibration": {
            "games": len(games),
            "years": sorted({g.season for g in games}),
            "pace": pace,
            "heads": {arm: fit_calibration(x, margins) for arm, x in raw.items()},
            "development_holdout": _development_margin_holdout(games, raw, margins),
            "ei39": ei39["ei"],
            "development_clock": clock,
            "development_daily": {
                str(year): sha256_file(artifact / clock / str(year) / "manifest.json")
                for year in DEVELOPMENT
            },
        },
    }


def _development_margin_holdout(
    games: Sequence[Game], predictions: dict[str, np.ndarray], margins: np.ndarray
) -> dict[str, Any]:
    latest = max(DEVELOPMENT)
    held = np.asarray([game.season == latest for game in games], dtype=np.bool_)
    arms = {}
    for arm, raw in predictions.items():
        head = fit_calibration(raw[~held], margins[~held])
        forecast = head["a"] + head["b"] * raw[held]
        arms[arm] = metrics(margins[held], forecast, normal_cdf(forecast / head["sigma"]))
    return {"season": latest, "games": int(held.sum()), "arms": arms}


def possession_predictions(
    data: Path, years: Sequence[int], capture: Any, days: dict[date, Any]
) -> dict[str, np.ndarray]:
    keys_by_season = _registered_pins(DEFAULT_REGISTRATION)
    files = [
        _pinned_table(
            data / "processed" / keys_by_season[y].label / keys_by_season[y].row_set,
            keys_by_season[y].row_manifest_sha256,
            "model_row.parquet",
        )
        for y in years
    ]
    with duckdb.connect() as db:
        db.read_parquet([str(p) for p in files]).create_view("model_rows")
        db.execute(
            "CREATE TEMP TABLE keys (game_id VARCHAR, possession_seq BIGINT, capture_index BIGINT)"
        )
        db.register(
            "source_ids",
            importlib.import_module("pandas").DataFrame(
                {
                    "game_id": capture["game_id"],
                    "possession_seq": capture["possession_seq"],
                    "capture_index": np.arange(len(capture["y"]), dtype=np.int64),
                }
            ),
        )
        db.execute("INSERT INTO keys SELECT game_id,possession_seq,capture_index FROM source_ids")
        rows = db.sql("""
            SELECT k.capture_index, m.game_date, m.offense_player_ids, m.defense_player_ids, m.model_points
            FROM keys k JOIN model_rows m USING (game_id,possession_seq)
            WHERE m.season_type='regular' ORDER BY k.capture_index
        """).df()
    if not np.array_equal(
        rows["capture_index"].to_numpy(), np.arange(len(capture["y"]))
    ) or not np.allclose(100 * rows.model_points.to_numpy(float), capture["y"], atol=1e-9, rtol=0):
        raise ValueError("OpenRAPM and DARKO differ on scored possession keys or outcomes")
    return _lineup_predictions(rows, days)


def _lineup_predictions(rows: Any, days: dict[date, Any]) -> dict[str, np.ndarray]:
    predictions = {arm: np.full(len(rows), np.nan) for arm in ARMS}
    for day, games in rows.groupby(rows.game_date.dt.date):
        day_ratings = days[day].set_index("player_id")
        off = np.stack(games.offense_player_ids).astype(np.int64)
        defense = np.stack(games.defense_player_ids).astype(np.int64)
        level = float(day_ratings.poss_points_per100.iloc[0])
        for arm in ARMS:
            offense = day_ratings[f"{arm}_off"].reindex(off.ravel()).fillna(0).to_numpy()
            allowed = day_ratings[f"{arm}_def"].reindex(defense.ravel()).fillna(0).to_numpy()
            predictions[arm][games["capture_index"].to_numpy()] = (
                level + offense.reshape(-1, 5).sum(axis=1) - allowed.reshape(-1, 5).sum(axis=1)
            )
    if not all(np.isfinite(values).all() for values in predictions.values()):
        raise ValueError("Unscored possession in matched validation")
    return predictions


def _opening_spread(original: Any, candidate: Any) -> dict[str, Any]:
    columns = ["box_total", "prior_rapm_total"]
    matched = original[["player_id", *columns]].merge(
        candidate[["player_id", *columns]],
        on="player_id",
        suffixes=("_control", "_candidate"),
        validate="one_to_one",
    )
    if len(matched) != len(original):
        raise ValueError("The candidate omitted players observed in the control")
    return {
        "matched_players": len(matched),
        "raw_coverage": len(original),
        "candidate_coverage": len(candidate),
        "raw_level": float(original.poss_points_per100.iloc[0]),
        "candidate_level": float(candidate.poss_points_per100.iloc[0]),
        "raw_box_sd": float(matched.box_total_control.std(ddof=0)),
        "candidate_observed_box_sd": float(matched.box_total_candidate.std(ddof=0)),
        "raw_prior_rapm_sd": float(matched.prior_rapm_total_control.std(ddof=0)),
        "candidate_observed_prior_rapm_sd": float(matched.prior_rapm_total_candidate.std(ddof=0)),
    }


def _v2_development_manifests() -> dict[str, str]:
    source = json.loads(V2_DEVELOPMENT.read_text())["seasons"]
    return {str(year): source[str(year)]["manifests"]["asof"] for year in DEVELOPMENT}


def _verify_development_receipt(artifact: Path, early: dict[str, Any]) -> None:
    v2 = _v2_development_manifests()
    if set(early["seasons"]) != set(v2):
        raise ValueError("The development receipt does not cover the registered folds")
    for year, result in early["seasons"].items():
        if result["v2_manifest"] != v2[year]:
            raise ValueError(f"{year}: v2 development comparison is not the published replay")
        for stage in ("asof", "early-control"):
            path = artifact / stage / year / "manifest.json"
            if sha256_file(path) != result["manifests"][stage]:
                raise ValueError(f"{year}: {stage} differs from the evaluated development receipt")


def _development_gate(seasons: dict[str, Any]) -> bool:
    return all(
        result["openrapm_delta"] < 0
        and result["mse"]["candidate"]["openrapm"] <= result["mse"]["v2"]["openrapm"]
        and result["day_45_plus_openrapm_mse"]["candidate"]
        <= result["day_45_plus_openrapm_mse"]["control"]
        and result["day_45_plus_against_v2"]["ci95_game"][0] <= 0
        and (result["box_sd_day2_to_day3"] is None or result["box_sd_day2_to_day3"] < 1.5)
        and all(
            day["maximum_absolute_total"] <= 5.0 + 1e-12
            for day in result["first_week_health"].values()
        )
        for result in seasons.values()
    )


def early_development(data: Path, artifact: Path, previous_version: Path) -> dict[str, Any]:
    """Test the early policy before opening the outer cohorts."""
    seasons: dict[str, Any] = {}
    pins = _registered_pins(DEFAULT_REGISTRATION)
    v2_manifests = _v2_development_manifests()
    for year in DEVELOPMENT:
        v2_manifest = sha256_file(previous_version / "asof" / str(year) / "manifest.json")
        if v2_manifest != v2_manifests[str(year)]:
            raise ValueError(f"{year}: v2 ratings do not match the published development receipt")
        candidate = _groups(artifact, (year,))
        control = _groups(artifact, (year,), clock="early-control")
        v2 = _groups(previous_version, (year,))
        opening = min(candidate)
        point_columns = [f"{arm}_{side}" for arm in ARMS for side in ("off", "def", "total")]
        point_columns.append("poss_points_per100")
        for day, control_daily in control.items():
            if day >= opening + timedelta(days=45):
                observed_daily = (
                    candidate[day].set_index("player_id").reindex(control_daily.player_id)
                )
                np.testing.assert_array_equal(
                    observed_daily[point_columns], control_daily[point_columns]
                )
        pin = pins[year]
        path = _pinned_table(
            data / "processed" / pin.label / pin.row_set,
            pin.row_manifest_sha256,
            "model_row.parquet",
        )
        with duckdb.connect() as db:
            db.read_parquet(str(path)).create_view("model_rows")
            rows = db.execute(
                """SELECT game_date, game_id, offense_player_ids, defense_player_ids, model_points
                   FROM model_rows WHERE season_type='regular'
                   ORDER BY game_id, possession_seq""",
            ).df()
        dates = rows.game_date.dt.date
        early = ((dates > opening) & (dates <= opening + timedelta(days=14))).to_numpy()
        if not early.any():
            raise ValueError(f"Missing early development games for {year}")
        rows["capture_index"] = np.arange(len(rows))
        y = 100 * rows.model_points.to_numpy(float)
        estimates = {
            clock: _lineup_predictions(rows, days)
            for clock, days in (("candidate", candidate), ("control", control), ("v2", v2))
        }
        paired = {
            clock: {
                arm: float(np.mean((y[early] - value[early]) ** 2)) for arm, value in arms.items()
            }
            for clock, arms in estimates.items()
        }
        full = {
            clock: {arm: float(np.mean((y - value) ** 2)) for arm, value in arms.items()}
            for clock, arms in estimates.items()
        }
        late = (dates >= opening + timedelta(days=45)).to_numpy()
        late_mse = {
            clock: float(np.mean((y[late] - arms["openrapm"][late]) ** 2))
            for clock, arms in estimates.items()
        }
        game_clusters = np.unique(rows.loc[late, "game_id"].to_numpy(), return_inverse=True)[1]
        late_vs_v2 = paired_delta(
            y[late],
            estimates["candidate"]["openrapm"][late],
            estimates["v2"]["openrapm"][late],
            {"game": game_clusters.astype(np.int64)},
        )
        first = sorted(candidate)[1]
        early_days = {}
        for cutoff, ratings in candidate.items():
            elapsed = (cutoff - opening).days
            if 1 <= elapsed <= 7:
                sparse = ratings.loc[ratings.possessions < 20, "openrapm_total"]
                active = control[cutoff].player_id
                early_days[str(elapsed)] = {
                    "low_exposure_players": len(sparse),
                    "maximum_absolute_total": float(sparse.abs().max())
                    if not sparse.empty
                    else 0.0,
                    "observed_box_sd": float(
                        ratings.set_index("player_id").loc[active, "box_total"].std(ddof=0)
                    ),
                }
        day_two, day_three = (early_days.get(str(day), {}).get("observed_box_sd") for day in (2, 3))
        spike_ratio = day_two / day_three if day_two and day_three else None
        seasons[str(year)] = {
            "opening": opening.isoformat(),
            "possessions": int(early.sum()),
            "games": int(rows.loc[early, "game_id"].nunique()),
            "mse": paired,
            "whole_regular_season_mse": full,
            "whole_regular_season_possessions": len(rows),
            "observed_day_45_plus_exact_check": True,
            "day_45_plus_openrapm_mse": late_mse,
            "day_45_plus_against_v2": late_vs_v2,
            "held_box_defense_scale": float(control[first].box_scale_def.iloc[0]),
            "first_week_health": early_days,
            "box_sd_day2_to_day3": spike_ratio,
            "openrapm_delta": paired["candidate"]["openrapm"] - paired["control"]["openrapm"],
            "first_post_opening": {
                "cutoff": first.isoformat(),
                **_opening_spread(control[first], candidate[first]),
            },
            "v2_manifest": v2_manifest,
            "manifests": {
                clock: sha256_file(artifact / clock / str(year) / "manifest.json")
                for clock in ("asof", "early-control")
            },
        }
    return {
        "policy": "15-game league taper, 100-possession player-exposure taper, a five-point low-exposure bound on days 1–7, and half-strength inactive carry from day 45",
        "evaluation": "Matched canonical regular-season possessions for v3 candidate, v3 no-carry control, and frozen v2",
        "promoted": _development_gate(seasons),
        "seasons": seasons,
    }


def _capture_baselines(data: Path) -> dict[str, Any]:
    capture: dict[str, Any] = {}
    with TemporaryDirectory(prefix="bil-openrapm-benchmark-") as tmp:
        # Shared matched-row hook from LEBRON #318.
        darko.run_validation(
            data / "raw", data / "processed", Path(tmp) / "darko.json", capture=capture
        )
    return capture


def save_baselines(data: Path, cache: Path, upstream: Path, path: Path) -> None:
    require_freeze(cache, upstream)
    capture = _capture_baselines(data)
    arrays: dict[str, Any] = {"freeze": np.array(sha256_file(FREEZE))}
    for label, rows in capture.items():
        for name in ("game_id", "possession_seq", "y", "games", "margin"):
            arrays[f"{label}/{name}"] = np.asarray(rows[name])
        for name, estimate in rows["pred"].items():
            arrays[f"{label}/possession/{name}"] = np.asarray(estimate)
        for name, (margin, win) in rows["calibrated"].items():
            arrays[f"{label}/margin/{name}"] = np.asarray(margin)
            arrays[f"{label}/win/{name}"] = np.asarray(win)
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_suffix(".partial")
    with partial.open("wb") as handle:
        np.savez_compressed(handle, **arrays)
    partial.replace(path)


def adopt_baselines(cache: Path, upstream: Path, previous_export: Path, output: Path) -> None:
    """Reuse the exact published v1 comparator arrays under matching benchmark pins."""
    current = require_freeze(cache, upstream)["pins"]
    prior_freeze = RESEARCH / "openrapm-freeze.json"
    original = json.loads(prior_freeze.read_text())["pins"]
    for field in (
        "upstream_revision",
        "matched_baseline_code",
        "roster_manifest",
        "fold_seasons",
        "cohort_registration",
        "capture_dates",
        "clock",
    ):
        if current[field] != original[field]:
            raise ValueError(f"Comparator benchmark changed ({field}); regenerate the export")
    previous_result = json.loads((RESEARCH / "openrapm-validation-results.json").read_text())
    digest = sha256_file(previous_export)
    if previous_result["baseline_export"] != digest:
        raise ValueError("Comparator export differs from the published v1 result")
    with np.load(previous_export) as source:
        if str(source["freeze"]) != sha256_file(prior_freeze):
            raise ValueError("Comparator export is missing its original freeze")
        arrays = {key: source[key] for key in source.files}
    arrays["freeze"] = np.array(sha256_file(FREEZE))
    arrays["original_baseline_export"] = np.array(digest)
    output.parent.mkdir(parents=True, exist_ok=True)
    partial = output.with_suffix(".partial")
    with partial.open("wb") as handle:
        np.savez_compressed(handle, **arrays)
    partial.replace(output)


def _read_baselines(path: Path) -> dict[str, Any]:
    result = {}
    with np.load(path) as record:
        if str(record["freeze"]) != sha256_file(FREEZE):
            raise ValueError("Comparator export belongs to a different OpenRAPM freeze")
        for period in PERIODS:
            row = {}
            for name in ("game_id", "possession_seq", "y", "games", "margin"):
                row[name] = record[f"{period}/{name}"]
            row["pred"] = {
                key.rsplit("/", 1)[-1]: record[key]
                for key in record.files
                if key.startswith(f"{period}/possession/")
            }
            row["calibrated"] = {
                key.rsplit("/", 1)[-1]: (record[key], record[key.replace("/margin/", "/win/")])
                for key in record.files
                if key.startswith(f"{period}/margin/")
            }
            result[period] = row
    return result


def evaluate(
    data: Path, artifact: Path, cache: Path, upstream: Path, baseline_export: Path | None = None
) -> dict[str, Any]:
    frozen = require_freeze(cache, upstream)
    games, index, pace, _ = _context(data)
    heads = frozen["margin_calibration"]["heads"]
    if pace != frozen["margin_calibration"]["pace"]:
        raise ValueError("Frozen benchmark pace has drifted")
    game_index = {game.game_id: game for game in games}
    capture = (
        _read_baselines(baseline_export)
        if baseline_export is not None
        else _capture_baselines(data)
    )
    result = {}
    for period, years in PERIODS.items():
        baseline = capture[period]
        y = np.asarray(baseline["y"], dtype=float)
        game_group = np.unique(baseline["game_id"], return_inverse=True)[1].astype(np.int64)
        day = _groups(artifact, years)
        predicted = possession_predictions(data, years, baseline, day)
        poss = {**baseline["pred"], **predicted}
        contrasts = {}
        for arm, estimate in poss.items():
            if arm != "openrapm":
                value = paired_delta(y, predicted["openrapm"], estimate, {"game": game_group})
                contrasts[arm] = {**value, "verdict": verdict(value)}
        targets = [game_index[g] for g in baseline["games"]]
        margin = np.asarray([g.margin for g in targets], dtype=float)
        if not np.allclose(margin, baseline["margin"]):
            raise ValueError("OpenRAPM and DARKO differ on scored game margins")
        raw = raw_margins(targets, day, index, pace)
        actual = raw_margins(targets, day, index, pace, oracle=True)
        game_pred = dict(baseline["calibrated"])
        diagnostic = {}
        for name, prediction in raw.items():
            head = heads[name]
            m = head["a"] + head["b"] * prediction
            game_pred[name] = m, normal_cdf(m / head["sigma"])
            m_actual = head["a"] + head["b"] * actual[name]
            diagnostic[name] = metrics(margin, m_actual, normal_cdf(m_actual / head["sigma"]))
        frozen_head = frozen["margin_calibration"]["ei39"]
        ei39_margin = frozen_head["a"] + frozen_head["b"] * raw["openrapm"]
        game_pred["openrapm_ei39"] = ei39_margin, normal_cdf(ei39_margin / frozen_head["sigma"])
        week = week_clusters(np.asarray([g.day.toordinal() for g in targets], dtype=np.int64))
        groups = {"game": np.arange(len(targets), dtype=np.int64), "week": week}
        result[period] = {
            "years": list(years),
            "possessions": {
                "rows": len(y),
                "games": len(np.unique(game_group)),
                "mse": {k: float(np.mean((y - v) ** 2)) for k, v in poss.items()},
                "openrapm_minus": contrasts,
            },
            "games": {
                "rows": len(targets),
                "actual_minutes_diagnostic": diagnostic,
                "arms": {name: metrics(margin, *value) for name, value in game_pred.items()},
                "openrapm_minus": {
                    name: paired(margin, game_pred["openrapm"], value, groups)
                    for name, value in game_pred.items()
                    if name != "openrapm"
                },
            },
        }
    return {
        "freeze_sha256": sha256_file(FREEZE),
        "baseline_export": None if baseline_export is None else sha256_file(baseline_export),
        "periods": result,
        "health": {
            **check_cache(cache, outer=True),
            "partitions": check_ratings(artifact, cache, outer=True),
        },
        "yoy": year_over_year(data, artifact, cache, upstream),
        "wowy": wowy(cache),
    }


def _alignment(a: np.ndarray, b: np.ndarray) -> dict[str, Any]:
    from scipy.stats import rankdata  # type: ignore[import-untyped]

    correlation = len(a) > 1 and np.std(a) > 0 and np.std(b) > 0
    published_variance = float(np.var(b)) if len(b) else 0.0
    return {
        "players": len(a),
        "pearson": float(np.corrcoef(a, b)[0, 1]) if correlation else None,
        "spearman": float(np.corrcoef(rankdata(a), rankdata(b))[0, 1]) if correlation else None,
        "mae": float(np.mean(np.abs(a - b))) if len(a) else None,
        "rmse": float(np.sqrt(np.mean((a - b) ** 2))) if len(a) else None,
        "scale_slope": float(np.mean((a - a.mean()) * (b - b.mean())) / published_variance)
        if published_variance
        else None,
    }


def _observed_final(rows: Any) -> tuple[Any, int]:
    final = rows.loc[rows.cutoff == rows.cutoff.max()]
    active = (final.possessions + final.poss_def) > 0
    return final.loc[active], int((~active).sum())


def year_over_year(data: Path, artifact: Path, cache: Path, upstream: Path) -> dict[str, Any]:
    """Forward-only source game-ARMSE diagnostic plus independent RAPM and stability."""
    mod = source_modules(upstream)
    scoring = importlib.import_module("openrapm.scoring")
    results = {}
    for year in (2023, 2024, 2025):
        early = json.loads((cache / "early-development.json").read_text())
        previous_clock = "early-control" if year == 2023 and not early["promoted"] else "asof"
        previous, excluded_previous = _observed_final(_ratings(artifact, previous_clock, year - 1))
        current, excluded_current = _observed_final(_ratings(artifact, "asof", year))
        stable = previous.merge(current, on="player_id", suffixes=("_old", "_new"))
        common = stable[(stable.possessions_old >= 2000) & (stable.possessions_new >= 2000)]
        with TemporaryDirectory(prefix="bil-openrapm-yoy-") as temp:
            season = Season(data, year, cache, mod, Path(temp))
            regular = season.stints[season.stints.phase == "RS"]
            design = season.assemble(regular, set(regular.game_id))
            label = mod["rapm"].SeasonSums(min_possessions=250)
            independent = label.add(year + 1, design).ratings(penalties=(40000, 40000, 0))
            independent["total"] = independent.offense - independent.defense
            joined = previous.merge(independent[["player_id", "total"]], on="player_id")
            metrics_by_arm: dict[str, Any] = {
                "excluded_carryover": {"previous": excluded_previous, "current": excluded_current},
            }
            for arm in ARMS:
                frame = previous[["player_id", f"{arm}_off", f"{arm}_def", "possessions"]].copy()
                frame.columns = ["player_id", "o", "d", "poss"]
                frame["d"] *= -1.0
                fills = scoring.replacement_level(frame, shrink=0.25)
                pred = scoring.predict_season(scoring.Ratings(frame, *fills), design)
                score = scoring.score(pred)
                metrics_by_arm[arm] = {
                    "game_armse": float(scoring.armse(score["tg"])),
                    "game_armse_level_only": float(scoring.armse(score["tg_base"])),
                    "team_game_possessions": score["tg_n"],
                    "fills_raw_sign": list(fills),
                    "independent_rapm": _alignment(joined[f"{arm}_total"], joined.total),
                    "stability": _alignment(common[f"{arm}_total_old"], common[f"{arm}_total_new"]),
                }
            results[f"{year - 1}_to_{year}"] = metrics_by_arm
    return results


def wowy(cache: Path) -> dict[str, Any]:
    seasons = {}
    for year in (2023, 2024, 2025):
        source = cache / f"donor-{year}.json"
        row = json.loads(source.read_text())["wowy"]
        if row is None:
            raise ValueError(f"Missing outer held-back WOWY diagnostic for {year}")
        seasons[str(year)] = row
    paired_scores = {}
    for arm in ARMS:
        if arm == "openrapm":
            continue
        delta = np.array([row["mse"]["openrapm"] - row["mse"][arm] for row in seasons.values()])
        se = float(np.std(delta, ddof=1) / np.sqrt(len(delta)))
        paired_scores[arm] = {
            "mean_difference": float(delta.mean()),
            "paired_t": float(delta.mean() / se) if se else None,
        }
    return {"seasons": seasons, "openrapm_minus": paired_scores}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "stage", choices=("early", "freeze", "baseline", "adopt-baseline", "evaluate", "health")
    )
    parser.add_argument("upstream", type=Path)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--artifact", type=Path, default=Path("data/processed/openrapm/v3"))
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--baseline-export", type=Path)
    parser.add_argument("--previous-version", type=Path)
    args = parser.parse_args()

    if args.stage == "health":
        require_freeze(args.cache, args.upstream)
        output = {
            **check_cache(args.cache, outer=True),
            "partitions": check_ratings(args.artifact, args.cache, outer=True),
        }
        args.out.write_text(json.dumps(output, indent=2, sort_keys=True, allow_nan=False) + "\n")
        return
    if args.stage == "baseline":
        save_baselines(args.data, args.cache, args.upstream, args.out)
        return
    if args.stage == "adopt-baseline":
        if args.baseline_export is None:
            parser.error("adopt-baseline requires --baseline-export")
        adopt_baselines(args.cache, args.upstream, args.baseline_export, args.out)
        return
    if args.stage == "early":
        previous = args.previous_version or args.artifact.parent / "v2"
        result = early_development(args.data, args.artifact, previous)
        args.out.write_text(json.dumps(result, indent=2, sort_keys=True, allow_nan=False) + "\n")
        return
    common = (args.data, args.artifact, args.cache, args.upstream)
    result = freeze(*common) if args.stage == "freeze" else evaluate(*common, args.baseline_export)
    args.out.write_text(json.dumps(result, indent=2, sort_keys=True, allow_nan=False) + "\n")


if __name__ == "__main__":
    main()
