"""Freeze and score matched #169 prior-informed possession predictions."""

from __future__ import annotations

import argparse
import json
from dataclasses import replace
from datetime import date
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from typing import Any

import duckdb
import numpy as np
from numpy.typing import NDArray

from bil.data.pilot_sources import sha256_file, write_json
from bil.features.skill_bundle import bundle_values
from bil.models.expected_impact import (
    FINAL_SPM_FIT,
    SPM_FITS,
    SPM_MANIFEST,
    SPM_RUN,
    WINDOW,
    fit_informed,
    predict_informed,
    prepare,
    spm_fit,
    spm_only,
)
from bil.models.expected_impact import ROW_SEASONS as DEV_ROWS
from bil.models.expected_impact import SCORED_SEASONS as DEV_SEASONS
from bil.models.expected_impact_outer import OUTER_SEASONS, lineup_min
from bil.models.expected_impact_outer import ROW_SEASONS as OUTER_ROWS
from bil.models.expected_impact_skills import PENALTIES
from bil.models.rapm.baseline import _peak_memory_mib, bootstrap_delta
from bil.models.rapm.modern_receipts import _registration
from bil.models.rapm.multiseason import (
    REPO_ROOT,
    SEASON_PINS,
    Analysis,
    Block,
    Rows,
    Scenario,
    assemble,
    build_matrix,
    load_season,
    season_blocks,
    team_game_rmse,
    temporal_weights,
    week_clusters,
)
from bil.models.rapm.targets import verify_protocol
from bil.models.spm import FloatArray, completed_history, feature_matrix
from bil.models.spm_build import checked_file, read_json
from bil.models.spm_evaluation import IntArray, pair_fallback
from bil.models.spm_expanded import (
    ARMS,
    PROTOCOL,
    SKILLS_MANIFEST,
    SKILLS_RUN,
    _boxes,
    bundle_inputs,
)
from bil.models.spm_expanded_k0 import fit_inputs

FOLDS = {"development": (DEV_ROWS, DEV_SEASONS), "outer": (OUTER_ROWS, OUTER_SEASONS)}
KEYS = ("game_id", "stream_revision", "possession_seq")
ORIGIN_FOR = {2021: 2020, 2022: 2021, 2023: 2022, 2024: 2022}
NAMES = ("ei", "spm", "ei_offense_only", "ei_defense_only")
CONTRASTS = [
    ("expanded_15:ei", "matched_10:ei"),
    ("matched_10:ei", "matched_5:ei"),
    ("conditional_16:ei", "expanded_15:ei"),
    ("relabel_10:ei", "matched_10:ei"),
    ("expanded_15:ei", "relabel_10:ei"),
    ("matched_5:ei", "frozen:ei"),
    ("expanded_15:ei", "frozen_raw:ei"),
    ("expanded_15:spm", "matched_10:spm"),
    ("expanded_15:ei_offense_only", "matched_10:ei_offense_only"),
    ("expanded_15:ei_defense_only", "matched_10:ei_defense_only"),
]


def _metadata(
    data: Path,
    seasons: tuple[int, ...],
    temp: Path,
) -> tuple[Rows, NDArray[np.int64], dict[int, tuple[Path, str]]]:
    processed = data / "processed"
    temp.mkdir(parents=True, exist_ok=True)
    loads = [
        load_season(
            processed, year, seasons, temp, include_stream_revision=True, include_model_points=False
        )
        for year in seasons
    ]
    archives = {}
    revisions = []
    for load in loads:
        if "model_points" in load.data:
            raise ValueError("outcome column reached the metadata projection")
        pin = SEASON_PINS[load.season]
        name = "model_row.parquet"
        source = processed / pin.label / pin.row_set / name
        digest = next(
            entry["sha256"]
            for entry in load.row_manifest["output_artifacts"]
            if entry["filename"] == name
        )
        archives[load.season] = (source, digest)
        revisions.append(load.data["stream_revision"].astype(np.int64))
        # The reusable design assembly needs an aligned slot for the response.
        load.data["model_points"] = np.zeros(len(load.data["game_id"]))
    return assemble(loads), np.concatenate(revisions), archives


def _outcomes(
    rows: Rows,
    revisions: IntArray,
    archives: dict[int, tuple[Path, str]],
    index: IntArray,
    *,
    before: date | None = None,
) -> FloatArray:
    result = np.empty(index.size)
    for season in np.unique(rows.season[index]).tolist():
        keep = rows.season[index] == season
        requested = index[keep]
        path, digest = archives[season]
        games = np.asarray(rows.game_ids)[rows.game[requested]]
        keys = {
            "ord": np.arange(len(requested)),
            "game_id": games,
            "stream_revision": revisions[requested],
            "possession_seq": rows.possession_seq[requested],
        }
        with duckdb.connect(config={"threads": 2}) as conn:
            conn.register("requested", keys)
            conn.read_parquet(str(checked_file(path, digest))).create_view("model")
            cutoff = "WHERE model.game_date < ?" if before else ""
            received = conn.execute(
                f"""
                SELECT requested.ord, model.game_id, model.stream_revision,
                       model.possession_seq, model.game_date, model.model_points
                FROM requested JOIN model ON model.game_id = requested.game_id
                  AND model.stream_revision = requested.stream_revision
                  AND model.possession_seq = requested.possession_seq
                {cutoff} ORDER BY requested.ord
            """,
                [before] if before else [],
            ).fetchnumpy()
        for key, values in keys.items():
            np.testing.assert_array_equal(received[key].astype(values.dtype), values)
        dates = received["game_date"].astype("datetime64[D]").astype(object)
        np.testing.assert_array_equal(
            np.asarray([day.toordinal() for day in dates]), rows.day[requested]
        )
        points = received["model_points"]
        if np.any(np.ma.getmaskarray(points)) or not np.isfinite(points).all():
            raise ValueError("invalid reconciled outcome")
        result[keep] = 100.0 * points
    return result


def _frozen_ei(data: Path, fold: str, mode: str, keys: dict[str, Any]) -> dict[str, FloatArray]:
    source = data / "processed/expected_impact" / SKILLS_RUN
    manifest = read_json(checked_file(source / "manifest.json", SKILLS_MANIFEST))
    name = f"predictions_{fold}.npz"
    with np.load(
        checked_file(source / name, manifest["outputs"][name]), allow_pickle=False
    ) as table:
        for key in ("block", "game_id", "possession_seq"):
            np.testing.assert_array_equal(keys[key], table[key])
        raw = table["ei_raw"]
        reference = raw if mode == "raw" else table["ei"]
        if any(
            vector.shape != keys["game_id"].shape or not np.isfinite(vector).all()
            for vector in (raw, reference)
        ):
            raise ValueError("frozen baseline forecasts disagree with the ordered sample")
        return {"frozen:ei": reference, "frozen_raw:ei": raw}


def _key_view(rows: Rows, revisions: IntArray, blocks: list[Block]) -> dict[str, Any]:
    index = np.concatenate([np.flatnonzero(b.scored) for b in blocks])
    return {
        "index": index,
        "block": np.concatenate([np.full(int(b.scored.sum()), b.label) for b in blocks]),
        "game_id": np.asarray(rows.game_ids)[rows.game[index]],
        "stream_revision": revisions[index],
        "possession_seq": rows.possession_seq[index],
    }


def forecast(
    data: Path,
    fits: Path,
    pins: Path,
    pins_sha: str,
    output: Path,
    mode: str,
    fold: str,
    protocol_sha: str,
    historical: Path | None,
    repo: Path = REPO_ROOT,
) -> str:
    freeze = verify_protocol(repo / PROTOCOL, protocol_sha, repo)
    if output.exists():
        raise FileExistsError(output)
    if mode == "skills" and historical is None:
        raise ValueError("Skills forecast requires its bound three-year bundle parents")
    manifests = fit_inputs(fits, pins, pins_sha, mode, protocol_sha)
    source_seasons, evaluation = FOLDS[fold]
    records = {record["year"]: record for record in _registration(repo)["seasons"]}
    years = {
        prior
        for season in evaluation
        for prior in range(season - (3 if mode == "skills" else 1), season + 1)
    }
    logs, source_pins = {}, {}
    for year in sorted(years):
        logs[year], source_pins[str(year)] = _boxes(data, year, records, repo)
    bundles = {
        year: bundle_inputs(data, year, logs, source_pins, historical)
        for year in evaluation
        if historical is not None and mode == "skills"
    }
    started = perf_counter()
    output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".spm-ei-", dir=output.parent) as tmp:
        scratch = Path(tmp)
        rows, revisions, archives = _metadata(data, source_seasons, scratch / "duckdb")
        design = build_matrix(rows.offense, rows.defense)
        scenario = Scenario("primary", np.ones(len(rows), dtype=bool))
        blocks = [block for season in evaluation for block in season_blocks(rows, season)]
        all_keys = _key_view(rows, revisions, blocks)
        frozen = _frozen_ei(data, fold, mode, all_keys)
        stage = scratch / "forecasts"
        stage.mkdir()
        forecast_log: list[dict[str, Any]] = []
        files = {}
        frozen_spm_dir = data / "processed/spm" / SPM_RUN
        frozen_spm = (
            read_json(checked_file(frozen_spm_dir / "manifest.json", SPM_MANIFEST))
            if mode == "raw"
            else None
        )
        for block in blocks:
            origin = ORIGIN_FOR[block.season]
            if date.fromisoformat(manifests[origin]["cutoff"]).toordinal() >= int(
                rows.day[rows.season == block.season].min()
            ):
                raise ValueError("SPM fit did not precede its evaluation season")
            keys = _key_view(rows, revisions, [block])
            index = keys["index"]
            train = np.flatnonzero(temporal_weights(rows.day, block.cutoff, WINDOW) > 0).astype(
                np.int64
            )
            if np.intersect1d(rows.game[train], rows.game[index]).size or np.any(
                rows.day[index] < block.cutoff.toordinal()
            ):
                raise ValueError("an EI game crosses the forecast cutoff")
            response = np.full(len(rows), np.nan)
            response[train] = _outcomes(rows, revisions, archives, train, before=block.cutoff)
            analysis = Analysis(replace(rows, y=response), design, scenario, [block], forecast_log)
            models = {arm: spm_fit(read_json(fits / str(origin) / f"{arm}.json")) for arm in ARMS}
            past, present = logs[block.season - 1], logs[block.season]
            base = prepare(analysis, block.cutoff, models[ARMS[0]], past, present)
            if not np.array_equal(base.index, train):
                raise ValueError("fitted training indices differ from allowed response indices")
            if mode == "raw":
                history = completed_history((*past, *present), block.cutoff)
                values, _ = feature_matrix(history, base.player_ids.tolist())
                has_history = base.box_history
            else:
                history_rows = [
                    row
                    for year in range(block.season - 3, block.season + 1)
                    for row in logs[year]
                    if row.game_date < block.cutoff
                ]
                skills = bundle_values(
                    history_rows, bundles[block.season], block.cutoff, base.player_ids.tolist()
                )
                values, has_history = skills.values, skills.has_history
            mask = all_keys["block"] == block.label
            arrays: dict[str, Any] = {k: keys[k] for k in KEYS}
            arrays.update({name: values[mask] for name, values in frozen.items()})
            m = design.size
            arrays["all_ten_have_history"] = (
                lineup_min(has_history.astype(np.float64), rows, index, design.player_ids) == 1
            )
            for arm, model in models.items():
                if model.origin_cutoff >= block.cutoff:
                    raise ValueError("SPM model is too recent for this block")
                priors = np.column_stack([side.predict(values) for side in model.pair])
                offset = np.asarray(design.players @ np.concatenate([priors[:m, 0], priors[:m, 1]]))
                prepared = replace(
                    base, spm=model, priors=priors, offset=offset, box_history=has_history
                )
                fit = fit_informed(analysis, prepared, *PENALTIES, f"{block.label}:{arm}")
                if fit.info["stop"] not in (0, 1, 2, 4, 5):
                    raise ValueError(f"{block.label}/{arm} solve failed")
                predicted = predict_informed(analysis, prepared, fit, index)
                arrays.update({f"{arm}:{name}": vector for name, vector in predicted.items()})
                arrays[f"{arm}:spm"] = spm_only(analysis, prepared, index)
                if arm == ARMS[0]:
                    arrays["all_ten_exposed_1000"] = (
                        lineup_min(fit.exposure, rows, index, design.player_ids) >= 1000
                    )
                    history_fallback = pair_fallback(model.pair, values).any(axis=1)
                    arrays["has_intercept_fallback"] = (
                        lineup_min(
                            (~history_fallback).astype(np.float64), rows, index, design.player_ids
                        )
                        == 0
                    )
            if frozen_spm is not None:
                name = SPM_FITS.get(block.season, FINAL_SPM_FIT)
                reference_model = spm_fit(
                    read_json(checked_file(frozen_spm_dir / name, frozen_spm["outputs"][name]))
                )
                reference = prepare(analysis, block.cutoff, reference_model, past, present)
                reference_fit = fit_informed(
                    analysis, reference, *PENALTIES, f"{block.label}:frozen_raw_replay"
                )
                if reference_fit.info["stop"] not in (0, 1, 2, 4, 5):
                    raise ValueError(f"{block.label}/frozen raw replay solve failed")
                np.testing.assert_allclose(
                    predict_informed(analysis, reference, reference_fit, index)["ei"],
                    arrays["frozen_raw:ei"],
                    rtol=0,
                    atol=1e-6,
                )
            path = stage / f"{block.label}.npz"
            np.savez_compressed(path, **arrays)
            entry = {
                "cutoff": block.cutoff.isoformat(),
                "spm_origin": origin,
                "score_rows": int(index.size),
                "fit_rows": int(train.size),
                "predictions_sha256": sha256_file(path),
            }
            write_json(stage / f"{block.label}.json", entry)
            files[block.label] = entry
        manifest = {
            "protocol": freeze,
            "mode": mode,
            "fold": fold,
            "blocks": files,
            "fit_pins_sha256": pins_sha,
            "rows": int(len(all_keys["game_id"])),
            "box_parents": source_pins,
            "solver": forecast_log,
            "skills_ids": {str(y): bundle.fit_id for y, bundle in bundles.items()},
            "seconds": perf_counter() - started,
            "peak_rss_mib": _peak_memory_mib(),
        }
        write_json(stage / "manifest.json", manifest)
        stage.rename(output)
    return sha256_file(output / "manifest.json")


def comparison(
    rows: Rows, indices: IntArray, y: FloatArray, predictions: dict[str, Any]
) -> dict[str, Any]:
    game = rows.game[indices]
    inverse = np.unique(game, return_inverse=True)[1]
    weeks = week_clusters(rows.day[indices])
    result = {}
    for candidate, reference in CONTRASTS:
        left, right = predictions[candidate], predictions[reference]
        delta = (left - y) ** 2 - (right - y) ** 2
        result[f"{candidate} minus {reference}"] = {
            "mse_delta": float(delta.mean()),
            "game_interval_95": bootstrap_delta(inverse, delta, resamples=2000, seed=169),
            "week_interval_95": bootstrap_delta(weeks, delta, resamples=2000, seed=169),
        }
    names = [name for name in predictions if ":" in name]
    return {
        "possessions": int(indices.size),
        "games": int(np.unique(game).size),
        "mse": {name: float(np.mean((predictions[name] - y) ** 2)) for name in names},
        "team_game_rmse": {
            name: team_game_rmse(rows.team_game[indices], y, predictions[name]) for name in names
        },
        "paired": result,
    }


def score(
    data: Path,
    forecast_dir: Path,
    forecast_sha: str,
    protocol_sha: str,
    repo: Path = REPO_ROOT,
) -> dict[str, Any]:
    freeze = verify_protocol(repo / PROTOCOL, protocol_sha, repo)
    manifest = read_json(checked_file(forecast_dir / "manifest.json", forecast_sha))
    if manifest["protocol"] != freeze or manifest["mode"] not in ("raw", "skills"):
        raise ValueError("forecast producer differs from this committed scorer")
    source_seasons, evaluation = FOLDS[manifest["fold"]]
    started = perf_counter()
    with TemporaryDirectory(prefix=".spm-ei-score-") as tmp:
        rows, revisions, archives = _metadata(data, source_seasons, Path(tmp))
        blocks = [block for season in evaluation for block in season_blocks(rows, season)]
        if set(manifest["blocks"]) != {block.label for block in blocks}:
            raise ValueError("forecast does not cover the complete scoring schedule")
        combined = []
        index_parts = []
        for b in blocks:
            entry = manifest["blocks"][b.label]
            keys = _key_view(rows, revisions, [b])
            indices = keys["index"]
            if (
                entry["score_rows"] != indices.size
                or entry["cutoff"] != b.cutoff.isoformat()
                or entry["spm_origin"] != ORIGIN_FOR[b.season]
                or read_json(forecast_dir / f"{b.label}.json") != entry
            ):
                raise ValueError("forecast block lineage differs from the scored schedule")
            source = checked_file(forecast_dir / f"{b.label}.npz", entry["predictions_sha256"])
            with np.load(source, allow_pickle=False) as archive:
                arrays = {name: archive[name] for name in archive.files}
            expected_arrays = {
                *KEYS,
                *(f"{arm}:{name}" for arm in ARMS for name in NAMES),
                "frozen:ei",
                "frozen_raw:ei",
                "all_ten_have_history",
                "all_ten_exposed_1000",
                "has_intercept_fallback",
            }
            if set(arrays) != expected_arrays:
                raise ValueError("forecast predictions do not cover every registered arm")
            for key in KEYS:
                np.testing.assert_array_equal(arrays[key], keys[key])
            if any(
                not np.isfinite(value).all() or value.shape != (indices.size,)
                for name, value in arrays.items()
                if name not in KEYS
            ):
                raise ValueError("nonfinite forecasts or misaligned prediction array")
            combined.append(arrays)
            index_parts.append(indices)
        index = np.concatenate(index_parts)
        if index.size != manifest["rows"] or np.unique(index).size != index.size:
            raise ValueError("forecast scored-row counts or scope disagree")
        predictions = {
            name: np.concatenate([item[name] for item in combined])
            for name in combined[0]
            if name not in KEYS
        }
        y = _outcomes(rows, revisions, archives, index)
    report = {}
    masks = {
        "regular": ~rows.playoff[index],
        "playoffs": rows.playoff[index],
        **{str(s): (rows.season[index] == s) & ~rows.playoff[index] for s in evaluation},
        "all_ten_history": predictions["all_ten_have_history"],
        "any_cold": ~predictions["all_ten_have_history"],
        "all_ten_exposed_1000": predictions["all_ten_exposed_1000"],
        "any_low_exposure": ~predictions["all_ten_exposed_1000"],
        "any_intercept_fallback": predictions["has_intercept_fallback"],
    }
    for name, mask in masks.items():
        if np.any(mask):
            report[name] = comparison(
                rows,
                index[mask],
                y[mask],
                {arm: values[mask] for arm, values in predictions.items()},
            )
    key = "expanded_15:ei minus matched_10:ei"
    favorable = report["regular"]["paired"][key]["game_interval_95"][1] < 0 and all(
        report[str(s)]["paired"][key]["mse_delta"] < 0 for s in evaluation
    )
    return {
        "protocol": freeze,
        "mode": manifest["mode"],
        "fold": manifest["fold"],
        "forecast_sha256": forecast_sha,
        "score_sha256": sha256(y.astype("<f8").tobytes()).hexdigest(),
        "development_favorable": bool(favorable),
        "cohorts": report,
        "seconds": perf_counter() - started,
        "peak_rss_mib": _peak_memory_mib(),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    generate = actions.add_parser("forecast")
    evaluate = actions.add_parser("score")
    for command in (generate, evaluate):
        command.add_argument("data", type=Path)
        command.add_argument("--protocol-sha256", required=True)
    generate.add_argument("fits", type=Path)
    generate.add_argument("pins", type=Path)
    generate.add_argument("pins_sha")
    generate.add_argument("output", type=Path)
    generate.add_argument("mode", choices=("raw", "skills"))
    generate.add_argument("fold", choices=tuple(FOLDS))
    generate.add_argument("--historical", type=Path)
    evaluate.add_argument("forecast", type=Path)
    evaluate.add_argument("forecast_sha")
    args = parser.parse_args()
    if args.action == "forecast":
        result = {
            "forecast_sha256": forecast(
                args.data,
                args.fits,
                args.pins,
                args.pins_sha,
                args.output,
                args.mode,
                args.fold,
                args.protocol_sha256,
                args.historical,
            )
        }
    else:
        result = score(args.data, args.forecast, args.forecast_sha, args.protocol_sha256)
    print(json.dumps(result, sort_keys=True, allow_nan=False))


if __name__ == "__main__":
    main()
