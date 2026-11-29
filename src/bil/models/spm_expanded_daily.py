"""Run the separate descriptive #169 daily-vs-daily possession and pregame comparison."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import defaultdict
from dataclasses import replace
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from typing import Any

import numpy as np

from bil.data.pilot_sources import sha256_file, write_json
from bil.features.skill_bundle import bundle_values
from bil.models.expected_impact import (
    FINAL_SPM_FIT,
    SPM_MANIFEST,
    SPM_RUN,
    WINDOW,
    fit_informed,
    predict_informed,
    prepare,
    spm_fit,
)
from bil.models.expected_impact_outer import OUTER_SEASONS
from bil.models.expected_impact_outer import ROW_SEASONS as OUTER_ROWS
from bil.models.expected_impact_skills import PENALTIES
from bil.models.rapm.baseline import _peak_memory_mib, bootstrap_delta
from bil.models.rapm.modern_receipts import _registration
from bil.models.rapm.multiseason import (
    REPO_ROOT,
    SEASON_PINS,
    Analysis,
    Scenario,
    build_matrix,
    team_game_rmse,
    week_clusters,
)
from bil.models.rapm.targets import verify_protocol
from bil.models.refresh_cadence import _snapshot
from bil.models.spm import completed_history, feature_matrix
from bil.models.spm_build import checked_file, read_json
from bil.models.spm_expanded import PROTOCOL, _boxes, bundle_inputs
from bil.models.spm_expanded_ei import _metadata, _outcomes
from bil.models.spm_expanded_k0 import fit_inputs
from bil.models.team_outcomes import (
    BoxIndex,
    metrics,
    normal_cdf,
    paired,
    project_minutes,
    team_games,
    team_net,
)

BASELINE_SHA = "77cddbaf79b5871f5b52631ba8a506ac2ae0899d7ed9d921399f9a60f4b2916f"
CALIBRATION_SHA = "8486bf8c42a30c708b12717c4955617d43aef044c4cf0cbc5b6da5fa8b1b1cee"
ARMS = ("matched_5", "matched_10", "expanded_15", "conditional_16")
POSSESSION_CONTRASTS = (
    ("expanded_15", "matched_10"),
    ("expanded_15", "frozen_raw"),
    ("conditional_16", "expanded_15"),
)
TEAM_CONTRASTS = (*POSSESSION_CONTRASTS, ("expanded_15", "team_daily"))


def _references(data: Path) -> tuple[dict[str, list[dict[str, str]]], Any, Any, float]:
    base = data / "processed/team_outcomes/issue-129-v1"
    manifest = read_json(checked_file(base / "manifest.json", BASELINE_SHA))
    with checked_file(base / "predictions.csv", manifest["outputs"]["predictions.csv"]).open(
        newline="", encoding="utf-8"
    ) as handle:
        games: dict[str, list[dict[str, str]]] = defaultdict(list)
        for row in csv.DictReader(handle):
            games[row["date"]].append(row)
    grouped = dict(games)
    game_ids = [game["game_id"] for rows in grouped.values() for game in rows]
    if len(set(game_ids)) != len(game_ids):
        raise ValueError("frozen game references contain duplicate games")
    with np.load(
        checked_file(
            base / "possession_predictions.npz", manifest["outputs"]["possession_predictions.npz"]
        ),
        allow_pickle=False,
    ) as table:
        baseline = table["daily"]
    legacy = data / "processed/team_outcomes/issue-39-v1"
    parent = read_json(checked_file(legacy / "manifest.json", CALIBRATION_SHA))
    result = read_json(checked_file(legacy / "results.json", parent["outputs"]["results.json"]))
    return grouped, baseline, result["calibration"], float(result["pace"])


def _check_day(
    folder: Path,
    day: str,
    season: int,
    keys: dict[str, Any],
    games: list[dict[str, str]],
    run_sha: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    index = keys["index"]
    receipt = read_json(folder / "receipt.json")
    if (
        receipt.get("run_sha256") != run_sha
        or receipt["date"] != day
        or receipt["season"] != season
        or receipt["fit_cutoff"] != day
        or receipt["possession_count"] != len(index)
        or receipt["game_count"] != len(games)
    ):
        raise ValueError(f"{day} forecast coverage disagrees")
    with np.load(
        checked_file(folder / "predictions.npz", receipt["prediction_sha256"]), allow_pickle=False
    ) as file:
        values = {key: file[key] for key in file.files}
    for key, expected_values in keys.items():
        np.testing.assert_array_equal(values[key], expected_values)
    np.testing.assert_array_equal(values["games"], [g["game_id"] for g in games])
    for arm in ARMS:
        cold = values[f"cold:{arm}"]
        if cold.shape != (len(games),) or np.any(
            ~np.isfinite(cold) | (cold < 0) | (cold > 1 + 1e-12)
        ):
            raise ValueError(f"{day} invalid cold minutes for {arm}")
    for name in (*ARMS, "frozen_raw", "team_daily"):
        expected = (len(games),) if name == "team_daily" else (len(index),)
        field = "game:team_daily" if name == "team_daily" else f"possession:{name}"
        if values[field].shape != expected or not np.isfinite(values[field]).all():
            raise ValueError(f"{day} invalid predictions for {name}")
        if (
            values[f"game:{name}"].shape != (len(games),)
            or not np.isfinite(values[f"game:{name}"]).all()
        ):
            raise ValueError(f"{day} invalid pregame forecasts for {name}")
    return receipt, values


def _keys(rows: Any, revisions: Any, indices: Any) -> dict[str, Any]:
    return {
        "index": indices,
        "possession_game_id": np.asarray(rows.game_ids)[rows.game[indices]],
        "stream_revision": revisions[indices],
        "possession_seq": rows.possession_seq[indices],
    }


def forecast(
    data: Path,
    source: Path,
    pins: Path,
    pin_sha: str,
    output: Path,
    mode: str,
    protocol_sha: str,
    repo: Path = REPO_ROOT,
) -> str:
    freeze = verify_protocol(repo / PROTOCOL, protocol_sha, repo)
    if mode not in ("raw", "skills"):
        raise ValueError("unknown daily modeling mode")
    fit_inputs(source, pins, pin_sha, mode, protocol_sha)
    identity = {
        "protocol": freeze,
        "fit_pins_sha256": pin_sha,
        "baseline_sha256": BASELINE_SHA,
        "calibration_sha256": CALIBRATION_SHA,
        "mode": mode,
    }
    if output.exists():
        if read_json(output / "run.json") != identity or (output / "manifest.json").exists():
            raise ValueError("existing daily run has a different or completed receipt")
    else:
        output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with TemporaryDirectory(prefix=".spm-daily-", dir=output.parent) as tmp:
            stage = Path(tmp) / "daily"
            stage.mkdir()
            write_json(stage / "run.json", identity)
            stage.rename(output)
    run_sha = sha256_file(output / "run.json")
    groups, frozen, calibration, pace = _references(data)
    records = {r["year"]: r for r in _registration(repo)["seasons"]}
    logs, log_pins = {}, {}
    for year in range(2020, 2025):
        logs[year], log_pins[str(year)] = _boxes(data, year, records, repo)
    bundles = (
        {year: bundle_inputs(data, year, logs, log_pins, Path()) for year in OUTER_SEASONS}
        if mode == "skills"
        else {}
    )
    box = BoxIndex.build(logs)
    models = {arm: spm_fit(read_json(source / f"2022/{arm}.json")) for arm in ARMS}
    if mode == "raw":
        baseline = data / "processed/spm" / SPM_RUN
        parent = read_json(checked_file(baseline / "manifest.json", SPM_MANIFEST))
        models["frozen_raw"] = spm_fit(
            read_json(checked_file(baseline / FINAL_SPM_FIT, parent["outputs"][FINAL_SPM_FIT]))
        )
    started = perf_counter()
    receipts = {}
    with TemporaryDirectory(prefix="spm-daily-") as temporary:
        rows, revisions, archives = _metadata(data, OUTER_ROWS, Path(temporary))
        if frozen.shape != (len(rows),):
            raise ValueError("the frozen daily arrays do not span the canonical rows")
        outer = np.isin(rows.season, OUTER_SEASONS)
        for day in np.unique(rows.day[outer]):
            groups.setdefault(date.fromordinal(int(day)).isoformat(), [])
        design = build_matrix(rows.offense, rows.defense)
        response = np.full(len(rows), np.nan)
        aligned = replace(rows, y=response)
        scenario = Scenario("primary", np.ones(len(rows), dtype=bool))
        for stamp, games in sorted(groups.items()):
            day = date.fromisoformat(stamp)
            indices = np.flatnonzero(outer & (rows.day == day.toordinal())).astype(np.int64)
            years = {int(g["season"]) for g in games} | set(rows.season[indices].tolist())
            if len(years) != 1:
                raise ValueError(f"invalid season for {stamp}")
            season = years.pop()
            keys = _keys(rows, revisions, indices)
            folder = output / stamp
            if folder.exists():
                receipt, _ = _check_day(folder, stamp, season, keys, games, run_sha)
                receipts[stamp] = receipt
                continue
            analysis = Analysis(aligned, design, scenario, [], [])
            train, _ = analysis.window(day, WINDOW)
            if np.any(rows.day[train] >= day.toordinal()):
                raise ValueError(f"{stamp} selects a same-day or future response")
            missing = train[np.isnan(response[train])]
            response[missing] = _outcomes(rows, revisions, archives, missing, before=day)
            start_day = perf_counter()
            base = prepare(analysis, day, models[ARMS[0]], logs[season - 1], logs[season])
            if mode == "raw":
                eligible = completed_history((*logs[season - 1], *logs[season]), day)
                values, _ = feature_matrix(eligible, base.player_ids.tolist())
                known = base.box_history
            else:
                history = [
                    row
                    for year in range(season - 3, season + 1)
                    for row in logs[year]
                    if row.game_date < day
                ]
                skills = bundle_values(history, bundles[season], day, base.player_ids.tolist())
                values, known = skills.values, skills.has_history
            arrays: dict[str, Any] = {
                **keys,
                "games": np.asarray([g["game_id"] for g in games], dtype=str),
                "possession:frozen_raw": frozen[indices],
                "game:frozen_raw": np.asarray([float(g["ei_daily_margin"]) for g in games]),
                "game:team_daily": np.asarray([float(g["team_daily_margin"]) for g in games]),
            }
            rotations = [
                (
                    project_minutes(box, season, g["home"], day),
                    project_minutes(box, season, g["away"], day),
                )
                for g in games
            ]
            for arm, model in models.items():
                if model.origin_cutoff >= day:
                    raise ValueError(f"{arm} SPM fit follows its daily use")
                priors = np.column_stack([side.predict(values) for side in model.pair])
                m = design.size
                offset = np.asarray(design.players @ np.concatenate([priors[:m, 0], priors[:m, 1]]))
                fitted = replace(base, priors=priors, offset=offset, box_history=known, spm=model)
                player_fit = fit_informed(analysis, fitted, *PENALTIES, f"{stamp}:{arm}")
                if player_fit.info["stop"] not in (0, 1, 2, 4, 5):
                    raise ValueError(f"{stamp}/{arm} solve failed")
                prediction = predict_informed(analysis, fitted, player_fit, indices)["ei"]
                snapshot = _snapshot(fitted, player_fit, analysis, arm)
                nets = [
                    (team_net(home.minutes, snapshot), team_net(away.minutes, snapshot))
                    for home, away in rotations
                ]
                cal = calibration["ei"]
                margins = np.asarray(
                    [cal["a"] + cal["b"] * (home[0] - away[0]) * pace / 100 for home, away in nets]
                )
                if arm == "frozen_raw":
                    np.testing.assert_allclose(
                        prediction, arrays["possession:frozen_raw"], atol=1e-6, rtol=0
                    )
                    np.testing.assert_allclose(
                        margins, arrays["game:frozen_raw"], atol=1e-4, rtol=0
                    )
                else:
                    arrays[f"possession:{arm}"] = prediction
                    arrays[f"game:{arm}"] = margins
                    arrays[f"cold:{arm}"] = np.asarray(
                        [(home[1] + away[1]) / 2 for home, away in nets]
                    )
            with TemporaryDirectory(prefix=".day-", dir=output) as tmp:
                stage = Path(tmp) / "batch"
                stage.mkdir()
                path = stage / "predictions.npz"
                np.savez_compressed(path, **arrays)
                receipt = {
                    "run_sha256": run_sha,
                    "date": stamp,
                    "fit_cutoff": stamp,
                    "season": season,
                    "possession_count": int(indices.size),
                    "game_count": len(games),
                    "prediction_sha256": sha256_file(path),
                    "fit_rows": int(train.size),
                    "seconds": perf_counter() - start_day,
                }
                write_json(stage / "receipt.json", receipt)
                stage.rename(folder)
            receipts[stamp] = receipt
            if len(receipts) % 50 == 0:
                print(f"frozen {len(receipts)} days", file=sys.stderr)
    write_json(
        output / "manifest.json",
        {
            **identity,
            "run_sha256": run_sha,
            "days": receipts,
            "box_pins": log_pins,
            "skills_ids": {str(year): bundle.fit_id for year, bundle in bundles.items()},
            "seconds_this_process": perf_counter() - started,
            "peak_rss_mib": _peak_memory_mib(),
        },
    )
    return sha256_file(output / "manifest.json")


def score(
    data: Path, directory: Path, pin: str, protocol_sha: str, repo: Path = REPO_ROOT
) -> dict[str, Any]:
    freeze = verify_protocol(repo / PROTOCOL, protocol_sha, repo)
    manifest = read_json(checked_file(directory / "manifest.json", pin))
    if (
        manifest["protocol"] != freeze
        or manifest["baseline_sha256"] != BASELINE_SHA
        or manifest["calibration_sha256"] != CALIBRATION_SHA
        or manifest["mode"] not in ("raw", "skills")
    ):
        raise ValueError("daily forecast does not share this freeze")
    run_sha = manifest["run_sha256"]
    identity = read_json(checked_file(directory / "run.json", run_sha))
    if identity != {
        key: manifest[key]
        for key in ("protocol", "baseline_sha256", "calibration_sha256", "fit_pins_sha256", "mode")
    }:
        raise ValueError("daily manifest and run identity disagree")
    groups, _, calibration, _ = _references(data)
    with TemporaryDirectory(prefix="spm-daily-score-") as tmp:
        rows, revisions, archives = _metadata(data, OUTER_ROWS, Path(tmp))
        outer = np.isin(rows.season, OUTER_SEASONS)
        for day in np.unique(rows.day[outer]):
            groups.setdefault(date.fromordinal(int(day)).isoformat(), [])
        if set(groups) != set(manifest["days"]):
            raise ValueError("daily receipts do not cover the full game calendar")
        tables = []
        for stamp, games in sorted(groups.items()):
            day = date.fromisoformat(stamp)
            indices = np.flatnonzero(outer & (rows.day == day.toordinal())).astype(np.int64)
            entry = manifest["days"][stamp]
            receipt, arrays = _check_day(
                directory / stamp,
                stamp,
                entry["season"],
                _keys(rows, revisions, indices),
                games,
                run_sha,
            )
            if entry != receipt:
                raise ValueError("daily forecast and manifest receipt disagree")
            tables.append(arrays)
        combined = {name: np.concatenate([table[name] for table in tables]) for name in tables[0]}
        indices = combined["index"]
        if len(indices) != int(outer.sum()) or np.unique(indices).size != len(indices):
            raise ValueError("daily scoring reuses or omits canonical rows")
        y = _outcomes(rows, revisions, archives, indices)
    official = {}
    for year in OUTER_SEASONS:
        _, canonical = _boxes(data, year, {}, repo)
        if canonical != manifest["box_pins"][str(year)]:
            raise ValueError("daily game-score source differs from the forecast box pin")
        snapshot = data / "raw" / SEASON_PINS[year].label / canonical["snapshot"]
        official.update({game.game_id: game for game in team_games(snapshot, year)[0]})
    team = [official[key] for key in combined["games"]]
    published = [game for _, games in sorted(groups.items()) for game in games]
    if any(
        game.margin is None
        or game.day.isoformat() != ref["date"]
        or game.home != ref["home"]
        or game.away != ref["away"]
        for game, ref in zip(team, published, strict=True)
    ):
        raise ValueError("daily pregame schedule differs from pinned official outcomes")
    margins = np.asarray([game.margin for game in team], dtype=np.float64)
    team_days = np.asarray([game.day.toordinal() for game in team], dtype=np.int64)
    team_playoff = np.asarray([game.playoff for game in team], dtype=np.bool_)
    result: dict[str, Any] = {
        "forecast_sha256": pin,
        "mode": manifest["mode"],
        "possession": {},
        "pregame": {},
    }
    for label in ("regular", "playoffs", "2023", "2024"):
        if label in ("regular", "playoffs"):
            postseason = label == "playoffs"
            pos_mask = rows.playoff[indices] == postseason
            team_mask = team_playoff == postseason
        else:
            year = int(label)
            pos_mask = (rows.season[indices] == year) & ~rows.playoff[indices]
            team_mask = (
                np.asarray([game.season == year for game in team], dtype=np.bool_) & ~team_playoff
            )
        kept = indices[pos_mask]
        actual = y[pos_mask]
        pos = {arm: combined[f"possession:{arm}"][pos_mask] for arm in (*ARMS, "frozen_raw")}
        clustered = np.unique(rows.game[kept], return_inverse=True)[1]
        week = week_clusters(rows.day[kept])
        pos_pairs = {}
        for arm, other in POSSESSION_CONTRASTS:
            delta = (pos[arm] - actual) ** 2 - (pos[other] - actual) ** 2
            pos_pairs[f"{arm} minus {other}"] = {
                "mse_delta": float(delta.mean()),
                "game_interval": bootstrap_delta(clustered, delta, resamples=2000, seed=169),
                "week_interval": bootstrap_delta(week, delta, resamples=2000, seed=169),
            }
        result["possession"][label] = {
            "rows": len(kept),
            "paired": pos_pairs,
            "team_game_rmse": {
                arm: team_game_rmse(rows.team_game[kept], actual, pred) for arm, pred in pos.items()
            },
        }
        actual = margins[team_mask]
        team_forecasts = {}
        for arm in (*ARMS, "frozen_raw", "team_daily"):
            estimate = combined[f"game:{arm}"][team_mask]
            cal = calibration["team_rating" if arm == "team_daily" else "ei"]
            team_forecasts[arm] = (estimate, normal_cdf(estimate / cal["sigma"]))
        clusters = {"game": np.arange(len(actual)), "week": week_clusters(team_days[team_mask])}
        result["pregame"][label] = {
            "games": int(team_mask.sum()),
            "metrics": {
                arm: metrics(actual, *forecast) for arm, forecast in team_forecasts.items()
            },
            "paired": {
                f"{name} minus {other}": paired(
                    actual, team_forecasts[name], team_forecasts[other], clusters
                )
                for name, other in TEAM_CONTRASTS
            },
            "cold_minute_share": {
                arm: float(np.mean(combined[f"cold:{arm}"][team_mask])) for arm in ARMS
            },
        }
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("forecast")
    grade = commands.add_parser("score")
    for command in (run, grade):
        command.add_argument("data", type=Path)
        command.add_argument("directory", type=Path)
        command.add_argument("--protocol-sha256", required=True)
    for name in ("fit_root", "fit_pins"):
        run.add_argument(name, type=Path)
    run.add_argument("fit_pins_sha256")
    run.add_argument("mode", choices=("raw", "skills"))
    grade.add_argument("forecast_sha256")
    args = parser.parse_args()
    if args.command == "forecast":
        result = {
            "sha256": forecast(
                args.data,
                args.fit_root,
                args.fit_pins,
                args.fit_pins_sha256,
                args.directory,
                args.mode,
                args.protocol_sha256,
            )
        }
    else:
        result = score(args.data, args.directory, args.forecast_sha256, args.protocol_sha256)
    print(json.dumps(result, sort_keys=True, allow_nan=False))


if __name__ == "__main__":
    main()
