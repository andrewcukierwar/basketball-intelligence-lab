"""Fit and evaluate the registered ADR-0045 RAPM sensitivity."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from datetime import date
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from typing import Any

import numpy as np

from bil.data.pilot_sources import sha256_file, write_json
from bil.models.rapm import expanded_inputs, regular_inputs
from bil.models.rapm.baseline import _peak_memory_mib
from bil.models.rapm.expanded_score import KEYS, _comparison, _eligible, _role
from bil.models.rapm.expanded_targets import ORIGIN_CUTOFFS, PENALTIES
from bil.models.rapm.modern_receipts import TOLERANCE, _registration
from bil.models.rapm.multiseason import (
    REPO_ROOT,
    SeasonLoad,
    assemble,
    pre_possession_features,
    split_halves,
)
from bil.models.rapm.targets import (
    PRIMARY_KERNEL,
    fit_season,
    label_digest,
    labels,
    origin_data,
    spearman_brown,
    split_half_target,
    team_codes,
    verify_protocol,
)
from bil.models.spm_build import checked_file, read_json
from bil.models.spm_expanded import audit_origin, parent_index

PROTOCOL = "docs/research/regular-season-sensitivity.md"
REFERENCE = "expanded_15"
CANDIDATE = "regular_18"
HISTORY = "regular_19_history"
HISTORICAL = {
    "S2": (2004, date(2005, 6, 24), 2005, (2003,)),
    "S3": (2013, date(2014, 6, 16), 2014, (2011, 2013)),
    "S1": (2014, ORIGIN_CUTOFFS[2014], 2015, (2013,)),
}
PLAN = {
    **HISTORICAL,
    **{f"N{y}": (y, ORIGIN_CUTOFFS[y], y + 1 if y < 2022 else None, ()) for y in range(2018, 2023)},
}
SOLVER_STOPS = {0, 1, 2, 4, 5}


def _exposure(load: SeasonLoad) -> dict[str, Any]:
    data = load.data
    month = data["game_date"].astype("datetime64[M]").astype(str)
    margin = np.where(
        data["offense_home"],
        data["home_before"] - data["away_before"],
        data["away_before"] - data["home_before"],
    )
    levels = np.digitize(margin, [-9, -2, 3, 10])
    names = ("down_10_plus", "down_3_to_9", "within_2", "up_3_to_9", "up_10_plus")
    return {
        "by_month": dict(Counter(month.tolist())),
        "by_offense_team": dict(Counter(data["offense_team_id"].astype(str).tolist())),
        "by_pre_possession_margin": dict(Counter(names[n] for n in levels)),
    }


def _fit_one(
    data: Path,
    phase: str,
    arm: str,
    destination: Path,
    repo: Path,
) -> dict[str, Any]:
    origin, cutoff, _, _ = PLAN["S2" if phase == "diagnostic" else phase]
    registration = _registration(repo)
    with TemporaryDirectory(prefix="regular-fit-") as temporary:
        temp = Path(temporary)
        if arm == REFERENCE:
            close = regular_inputs.reference_close(
                origin, registration["nested_cohorts"][arm]["seasons"]
            )
            loads = expanded_inputs.load_inputs(
                data,
                repo / "docs/research/expanded-rapm-cohort-v1.json",
                arm,
                temp,
                closes_season=close,
            )
        else:
            loads = regular_inputs.load_inputs(
                data,
                arm,
                temp,
                closes_season=origin,
                registration=repo / "docs/research/regular-season-sensitivity-v1.json",
            )
        targets = regular_inputs.target_seasons(loads)
        added = {
            str(item.season): _exposure(item)
            for item in loads
            if item.season in (2002, 2003, 2011, 2013)
        }
        rows = assemble(loads)
        teams = team_codes(
            np.concatenate([item.data["offense_team_id"] for item in loads]), rows.game
        )
        del loads
    if int(np.max(rows.day)) >= cutoff.toordinal():
        raise ValueError("training rows follow the registered cutoff")
    solver: list[dict[str, Any]] = []
    design = origin_data(rows, teams, np.ones(len(rows), dtype=bool), solver, label=arm)
    del rows, teams
    artifacts = {}
    if phase == "diagnostic":
        split = split_halves(design.rows, np.arange(len(design.rows), dtype=np.int64))
        diagnostics = {}
        pairs = split_half_target(design, 2003, PRIMARY_KERNEL, PENALTIES, split)
        for side, values in pairs.items():
            correlation = (
                float(np.corrcoef(values.first, values.second)[0, 1])
                if values.first.size >= 3 and min(np.std(values.first), np.std(values.second)) > 0
                else None
            )
            diagnostics[side] = {
                "pairs": len(values.first),
                "r": correlation,
                "spearman_brown": spearman_brown(correlation),
            }
    else:
        diagnostics = {}
        for target in targets if phase.startswith("N") else targets[-1:]:
            fit = fit_season(design, target, PRIMARY_KERNEL, *PENALTIES)
            table = labels(design, fit)
            if any(not np.isfinite(field).all() for field in table.values()):
                raise ValueError("nonfinite label values")
            filename = f"{arm}-{target}.npz"
            arrays: dict[str, Any] = dict(table)
            np.savez_compressed(destination / filename, **arrays)
            kernel = design.rows.season[fit.index]
            weights = {str(y): float(fit.weights[kernel == y].sum()) for y in np.unique(kernel)}
            artifacts[str(target)] = {
                "file": filename,
                "file_sha256": sha256_file(destination / filename),
                "label_sha256": label_digest(table),
                "weights_by_season": weights,
                "players": len(table["player_id"]),
                "forward_support": any(int(year) > target for year in weights),
                "offset": {
                    "intercept": fit.offset.intercept,
                    "context": fit.offset.context.tolist(),
                    "levels": fit.offset.levels,
                    "effects": fit.offset.level_effects.tolist(),
                },
            }
    if any(record["stop"] not in SOLVER_STOPS for record in solver):
        raise ValueError("unconverged fit")
    return {
        "input_digest": design.digest,
        "rows": len(design.rows),
        "targets": targets,
        "artifacts": artifacts,
        "latest": targets[-1],
        "added_exposure": added,
        "diagnostics": diagnostics,
        "solver": solver,
    }


def _read_labels(path: Path, artifact: dict[str, Any]) -> dict[str, Any]:
    with np.load(checked_file(path, artifact["file_sha256"]), allow_pickle=False) as file:
        table = {name: file[name] for name in file.files}
    if label_digest(table) != artifact["label_sha256"]:
        raise ValueError("target label table digest has changed")
    return table


def _reference_latest(data: Path, origin: int, repo: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    fits, index = parent_index(data, repo)
    entry = audit_origin(fits, index, origin, repo)["arms"][REFERENCE]
    source = fits / str(origin) / REFERENCE
    table = _read_labels(source / f"labels-{origin}.npz", entry["labels"][str(origin)])
    manifest = read_json(checked_file(source / "manifest.json", entry["manifest_sha256"]))
    part = manifest["artifacts"][str(origin)]
    offset = part["offset"]
    return table, {**offset, "effects": offset["level_effects"]}


def fit_phase(data: Path, phase: str, output: Path, pin: str, repo: Path = REPO_ROOT) -> str:
    freeze = verify_protocol(repo / PROTOCOL, pin, repo)
    if output.exists():
        raise FileExistsError(output)
    started = perf_counter()
    output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".regular-fit-", dir=output.parent) as temporary:
        stage = Path(temporary) / "fit"
        stage.mkdir(mode=0o700)
        arms = (
            (CANDIDATE, HISTORY)
            if phase == "diagnostic"
            else ((CANDIDATE,) if phase.startswith("N") else (REFERENCE, CANDIDATE))
        )
        records = {arm: _fit_one(data, phase, arm, stage, repo) for arm in arms}
        if phase.startswith("N"):
            origin = PLAN[phase][0]
            reference, _ = _reference_latest(data, origin, repo)
            item = records[CANDIDATE]["artifacts"][str(origin)]
            table = _read_labels(stage / item["file"], item)
            for field in ("player_id", "offense", "defense"):
                np.testing.assert_allclose(table[field], reference[field], rtol=0, atol=TOLERANCE)
        elif phase != "diagnostic":
            candidate = records[CANDIDATE]
            weights = candidate["artifacts"][str(candidate["latest"])]["weights_by_season"]
            if any(weights.get(str(year), 0) <= 0 for year in PLAN[phase][3]):
                raise ValueError("registered addition lacks positive kernel support")
        write_json(
            stage / "manifest.json",
            {
                "phase": phase,
                "protocol": freeze,
                "regular_registration_sha256": regular_inputs.REGISTRATION_SHA256,
                "reference_registration_sha256": expanded_inputs.REGISTRATION_SHA256,
                "arms": records,
                "seconds": perf_counter() - started,
                "peak_rss_mib": _peak_memory_mib(),
            },
        )
        stage.rename(output)
    return sha256_file(output / "manifest.json")


def _view(data: Path, phase: str, repo: Path, *, outcomes: bool) -> dict[str, Any]:
    _, cutoff, evaluation, _ = PLAN[phase]
    if evaluation is None:
        raise ValueError("no registered evaluation outcome for this phase")
    record = next(x for x in _registration(repo)["seasons"] if x["year"] == evaluation)
    with TemporaryDirectory(prefix="regular-view-") as tmp:
        result = expanded_inputs._load_registered_season(
            data, Path(tmp), record, include_model_points=outcomes
        ).data
    if np.any(result["game_date"].astype("datetime64[D]") < np.datetime64(cutoff)):
        raise ValueError("evaluation overlaps training")
    result["game_id"] = result["game_id"].astype(str)
    order = np.lexsort(tuple(result[key] for key in reversed(KEYS)))
    return {key: values[order] for key, values in result.items()}


def _checked_fit(path: Path, digest: str, phase: str, freeze: dict[str, Any]) -> dict[str, Any]:
    manifest: dict[str, Any] = read_json(checked_file(path / "manifest.json", digest))
    if (
        manifest["phase"] != phase
        or manifest["protocol"] != freeze
        or manifest["regular_registration_sha256"] != regular_inputs.REGISTRATION_SHA256
        or manifest["reference_registration_sha256"] != expanded_inputs.REGISTRATION_SHA256
    ):
        raise ValueError("fit receipt scope disagrees")
    return manifest


def predict_phase(
    data: Path,
    phase: str,
    fit: Path,
    fit_pin: str,
    output: Path,
    pin: str,
    repo: Path = REPO_ROOT,
) -> str:
    freeze = verify_protocol(repo / PROTOCOL, pin, repo)
    if output.exists():
        raise FileExistsError(output)
    checkpoint = _checked_fit(fit, fit_pin, phase, freeze)["arms"]
    candidate = checkpoint[CANDIDATE]
    item = candidate["artifacts"][str(candidate["latest"])]
    trial = _read_labels(fit / item["file"], item)
    if phase.startswith("N"):
        reference, offset = _reference_latest(data, PLAN[phase][0], repo)
        reference_year = PLAN[phase][0]
    else:
        base = checkpoint[REFERENCE]
        reference_year = base["latest"]
        item = base["artifacts"][str(reference_year)]
        reference, offset = _read_labels(fit / item["file"], item), item["offset"]
    view = _view(data, phase, repo, outcomes=False)
    if "model_points" in view:
        raise ValueError("prediction contains an outcome vector")
    common = np.intersect1d(_eligible(reference), _eligible(trial))
    context = float(offset["intercept"]) + pre_possession_features(view) @ np.asarray(
        offset["context"]
    )
    context += 5 * (
        np.average(reference["offense_raw"], weights=reference["offense_possessions"])
        - np.average(reference["defense_raw"], weights=reference["defense_possessions"])
    )
    level = 2 * reference_year + (view["season_type"] == "playoffs")
    for name, effect in zip(offset["levels"][1:], offset["effects"], strict=True):
        context += effect * (level == name)
    offs = np.column_stack([view[f"o{i}"] for i in range(1, 6)])
    defs = np.column_stack([view[f"d{i}"] for i in range(1, 6)])
    arrays = {key: view[key] for key in KEYS}
    for arm, table in ((REFERENCE, reference), (CANDIDATE, trial)):
        off, cold_off = _role(offs, table, common, "offense")
        dfn, cold_def = _role(defs, table, common, "defense")
        arrays[arm] = context + off - dfn
    if phase.startswith("N"):
        np.testing.assert_allclose(arrays[REFERENCE], arrays[CANDIDATE], rtol=0, atol=TOLERANCE)
    output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".regular-forecast-", dir=output.parent) as tmp:
        stage = Path(tmp) / "forecast"
        stage.mkdir(mode=0o700)
        path = stage / "predictions.npz"
        np.savez_compressed(path, **arrays)
        write_json(
            stage / "receipt.json",
            {
                "protocol": freeze,
                "phase": phase,
                "fit_sha256": fit_pin,
                "file_sha256": sha256_file(path),
                "common_players": len(common),
                "rows": len(view["game_id"]),
                "cold_offense_slots": cold_off,
                "cold_defense_slots": cold_def,
            },
        )
        stage.rename(output)
    return sha256_file(output / "receipt.json")


def score_phase(
    data: Path,
    phase: str,
    fit: Path,
    fit_pin: str,
    forecast: Path,
    forecast_pin: str,
    pin: str,
    repo: Path = REPO_ROOT,
) -> dict[str, Any]:
    freeze = verify_protocol(repo / PROTOCOL, pin, repo)
    _checked_fit(fit, fit_pin, phase, freeze)
    receipt = read_json(checked_file(forecast / "receipt.json", forecast_pin))
    if (
        receipt["protocol"] != freeze
        or receipt["phase"] != phase
        or receipt["fit_sha256"] != fit_pin
    ):
        raise ValueError("forecast lineage disagrees")
    path = checked_file(forecast / "predictions.npz", receipt["file_sha256"])
    with np.load(path, allow_pickle=False) as file:
        predictions = {key: file[key] for key in file.files}
    for arm in (REFERENCE, CANDIDATE):
        if predictions[arm].shape != (receipt["rows"],) or not np.isfinite(predictions[arm]).all():
            raise ValueError("invalid predictions")
    ordered = _view(data, phase, repo, outcomes=False)
    for key in KEYS:
        np.testing.assert_array_equal(predictions[key], ordered[key])
    view = _view(data, phase, repo, outcomes=True)
    for key in KEYS:
        np.testing.assert_array_equal(predictions[key], view[key])
    outcome = 100.0 * view["model_points"]
    if not np.isfinite(outcome).all():
        raise ValueError("nonfinite scored outcomes")
    valid = np.ones(len(outcome), dtype=bool)
    masks = {
        "all": valid,
        "regular": view["season_type"] == "regular",
        "playoffs": view["season_type"] == "playoffs",
    }
    return {
        "phase": phase,
        "fit_sha256": fit_pin,
        "forecast_sha256": forecast_pin,
        "outcome_sha256": sha256(outcome.astype("<f8").tobytes()).hexdigest(),
        "cohorts": {
            label: {
                "rows": int(mask.sum()),
                "games": int(np.unique(view["game_id"][mask]).size),
                "paired": _comparison(
                    predictions[REFERENCE][mask],
                    predictions[CANDIDATE][mask],
                    outcome[mask],
                    view["game_id"][mask],
                    (REFERENCE, CANDIDATE),
                ),
            }
            for label, mask in masks.items()
            if mask.any()
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    fit = actions.add_parser("fit")
    predict = actions.add_parser("predict")
    score = actions.add_parser("score")
    for command in (fit, predict, score):
        command.add_argument("data", type=Path)
        command.add_argument(
            "phase", choices=(*PLAN, "diagnostic") if command is fit else tuple(PLAN)
        )
        command.add_argument("--protocol-sha256", required=True)
    fit.add_argument("output", type=Path)
    for command in (predict, score):
        command.add_argument("fit", type=Path)
        command.add_argument("fit_sha")
    predict.add_argument("output", type=Path)
    score.add_argument("forecast", type=Path)
    score.add_argument("forecast_sha")
    args = parser.parse_args()
    if args.action == "fit":
        result = {"sha256": fit_phase(args.data, args.phase, args.output, args.protocol_sha256)}
    elif args.action == "predict":
        result = {
            "sha256": predict_phase(
                args.data, args.phase, args.fit, args.fit_sha, args.output, args.protocol_sha256
            )
        }
    else:
        result = score_phase(
            args.data,
            args.phase,
            args.fit,
            args.fit_sha,
            args.forecast,
            args.forecast_sha,
            args.protocol_sha256,
        )
    print(json.dumps(result, sort_keys=True, allow_nan=False))


if __name__ == "__main__":
    main()
