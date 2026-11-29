"""Audit #168 modern fit checkpoints and score chronological negative controls."""

from __future__ import annotations

import argparse
import json
from hashlib import sha256
from itertools import combinations
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bil.data.pilot_sources import sha256_file
from bil.models.rapm.expanded_inputs import (
    COHORTS,
    REGISTRATION_SHA256,
    _load_registered_season,
    _verify_file,
)
from bil.models.rapm.expanded_score import KEYS, PROTOCOL_SHA, _comparison, _eligible, _role
from bil.models.rapm.expanded_targets import ORIGIN_CUTOFFS, PENALTIES, VERSION
from bil.models.rapm.multiseason import REPO_ROOT, pre_possession_features
from bil.models.rapm.targets import label_digest, verify_protocol

ORIGINS = tuple(range(2018, 2023))
FIT_COMMIT = "1f5a674686cb65a3f58019074a7f43ab28e1dcd0"
CONTROLS = ("matched_10", "expanded_15", "conditional_16")
TOLERANCE = 1e-9


def _registration(repo: Path) -> dict[str, Any]:
    path = repo / "docs/research/expanded-rapm-cohort-v1.json"
    _verify_file(path, REGISTRATION_SHA256)
    result: dict[str, Any] = json.loads(path.read_bytes())
    return result


def audit(
    fits: Path, origin: int, repo: Path = REPO_ROOT
) -> tuple[dict[str, Any], dict[str, dict[str, NDArray[Any]]], dict[str, Any]]:
    if origin not in ORIGINS:
        raise ValueError("unregistered modern origin")
    registration = _registration(repo)
    seasons = {season["year"]: season for season in registration["seasons"]}
    entries: dict[str, Any] = {}
    latest: dict[str, dict[str, NDArray[Any]]] = {}
    offset: dict[str, Any] = {}
    for arm in COHORTS:
        directory = fits / arm
        path = directory / "manifest.json"
        manifest = json.loads(path.read_bytes())
        expected = [
            year for year in registration["nested_cohorts"][arm]["seasons"] if year <= origin
        ]
        if (
            manifest["version"] != VERSION
            or manifest["cohort"] != arm
            or manifest["closes_season"] != origin
            or manifest["cutoff_exclusive"] != ORIGIN_CUTOFFS[origin].isoformat()
            or manifest["input_rows"] != sum(seasons[year]["usable_rows"] for year in expected)
            or manifest["registration_sha256"] != REGISTRATION_SHA256
            or manifest["protocol"]["sha256"] != PROTOCOL_SHA
            or manifest["protocol"]["head_commit"] != FIT_COMMIT
            or manifest["kernel"] != "K365"
            or manifest["penalties"] != list(PENALTIES)
            or set(map(int, manifest["artifacts"])) != set(expected)
            or sorted(fit["target"] for fit in manifest["solver"]) != expected
            or any(fit["stop"] not in (0, 1, 2, 4, 5) for fit in manifest["solver"])
        ):
            raise ValueError(f"{arm} checkpoint fails the registered fit receipt checks")
        labels = {}
        for year in expected:
            item = manifest["artifacts"][str(year)]
            filename = f"labels-{year}.npz"
            if item["file"] != filename:
                raise ValueError("unexpected label artifact name")
            target = directory / filename
            _verify_file(target, item["file_sha256"])
            with np.load(target, allow_pickle=False) as archive:
                table = {name: archive[name] for name in archive.files}
            ids = table["player_id"]
            if (
                len(ids) != item["players"]
                or np.any(np.diff(ids) <= 0)
                or any(not np.isfinite(values).all() for values in table.values())
                or label_digest(table) != item["label_digest"]
            ):
                raise ValueError(f"{arm}/{year} fails the target label receipt check")
            labels[str(year)] = {
                "label_sha256": item["label_digest"],
                "file_sha256": item["file_sha256"],
                "players": item["players"],
                "forward_support": item["forward_support"],
                "kernel_seasons": item["kernel_seasons"],
                "fit_rows": item["fit_rows"],
                "total_weight": item["total_weight"],
            }
            if year == origin:
                latest[arm] = table
                if arm == "matched_5":
                    offset = item["offset"]
        entries[arm] = {
            "manifest_sha256": sha256_file(path),
            "input_digest": manifest["input_digest"],
            "rows": manifest["input_rows"],
            "seconds": manifest["seconds"],
            "peak_rss_mib": manifest["peak_rss_mib"],
            "labels": labels,
        }
    support = entries["matched_10"]["labels"][str(origin)]["kernel_seasons"]
    for arm in CONTROLS[1:]:
        if entries[arm]["labels"][str(origin)]["kernel_seasons"] != support:
            raise ValueError(f"{arm} changes the latest target's expected kernel support")
    equal_support = [
        [reference, candidate]
        for reference, candidate in combinations(COHORTS, 2)
        if entries[reference]["labels"][str(origin)]["kernel_seasons"]
        == entries[candidate]["labels"][str(origin)]["kernel_seasons"]
    ]
    for reference, candidate in equal_support:
        np.testing.assert_array_equal(
            latest[reference]["player_id"], latest[candidate]["player_id"]
        )
        for field in ("offense", "defense"):
            np.testing.assert_allclose(
                latest[reference][field], latest[candidate][field], rtol=0, atol=TOLERANCE
            )
    receipt = {
        "origin": origin,
        "fit_commit": FIT_COMMIT,
        "protocol_sha256": PROTOCOL_SHA,
        "registration_sha256": REGISTRATION_SHA256,
        "arms": entries,
        "common_kernel_seasons": support,
        "equal_support_pairs": equal_support,
    }
    return receipt, latest, offset


def _view(data: Path, origin: int, repo: Path, *, outcomes: bool) -> dict[str, NDArray[Any]]:
    if origin not in ORIGINS[:-1]:
        raise ValueError("no registered development outcome after this origin")
    record = next(s for s in _registration(repo)["seasons"] if s["year"] == origin + 1)
    with TemporaryDirectory(prefix="bil-modern-view-") as temp:
        view = _load_registered_season(data, Path(temp), record, include_model_points=outcomes).data
    if np.any(view["game_date"].astype("datetime64[D]") < np.datetime64(ORIGIN_CUTOFFS[origin])):
        raise ValueError("evaluation overlaps fit dates")
    view["game_id"] = view["game_id"].astype(str)
    order = np.lexsort(tuple(view[key] for key in reversed(KEYS)))
    return {key: values[order] for key, values in view.items()}


def predict(data: Path, fits: Path, output: Path, origin: int, repo: Path = REPO_ROOT) -> str:
    freeze = verify_protocol(
        repo / "docs/research/expanded-rapm-target-protocol.md", PROTOCOL_SHA, repo
    )
    if output.exists():
        raise FileExistsError(output)
    fit_receipt, tables, offset = audit(fits, origin, repo)
    view = _view(data, origin, repo, outcomes=False)
    if "model_points" in view:
        raise ValueError("prediction received an outcome vector")
    common = _eligible(tables["matched_5"])
    for arm in COHORTS[1:]:
        common = np.intersect1d(common, _eligible(tables[arm]))
    reference = tables["matched_5"]
    base = float(offset["intercept"]) + pre_possession_features(view) @ np.asarray(
        offset["context"]
    )
    base += 5 * (
        np.average(reference["offense_raw"], weights=reference["offense_possessions"])
        - np.average(reference["defense_raw"], weights=reference["defense_possessions"])
    )
    level = 2 * origin + (view["season_type"] == "playoffs").astype(int)
    for code, effect in zip(offset["levels"][1:], offset["level_effects"], strict=True):
        base += effect * (level == code)
    offense = np.column_stack([view[f"o{i}"] for i in range(1, 6)])
    defense = np.column_stack([view[f"d{i}"] for i in range(1, 6)])
    arrays: dict[str, Any] = {key: view[key] for key in KEYS}
    for arm in COHORTS:
        off, cold_offense = _role(offense, tables[arm], common, "offense")
        dfn, cold_defense = _role(defense, tables[arm], common, "defense")
        arrays[arm] = base + off - dfn
    for reference_arm, candidate in fit_receipt["equal_support_pairs"]:
        np.testing.assert_allclose(arrays[reference_arm], arrays[candidate], rtol=0, atol=TOLERANCE)
    output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".bil-modern-forecast-", dir=output.parent) as temp:
        stage = Path(temp) / "forecast"
        stage.mkdir(mode=0o700)
        path = stage / "predictions.npz"
        np.savez_compressed(path, **arrays)
        receipt = {
            "origin": origin,
            "protocol": freeze,
            "fit_receipt": fit_receipt,
            "predictions_sha256": sha256_file(path),
            "rows": len(view["game_id"]),
            "common_players": len(common),
            "cold_offense_slots": cold_offense,
            "cold_defense_slots": cold_defense,
        }
        (stage / "receipt.json").write_text(json.dumps(receipt, sort_keys=True) + "\n")
        stage.rename(output)
    return sha256_file(output / "receipt.json")


def _scoring_inputs(
    data: Path,
    forecast: Path,
    pin: str,
    fit_audit: Path,
    fit_audit_pin: str,
    origin: int,
    repo: Path,
) -> tuple[dict[str, NDArray[Any]], NDArray[Any], dict[str, Any]]:
    freeze = verify_protocol(
        repo / "docs/research/expanded-rapm-target-protocol.md", PROTOCOL_SHA, repo
    )
    path = forecast / "receipt.json"
    _verify_file(path, pin)
    receipt = json.loads(path.read_bytes())
    if receipt["origin"] != origin or receipt["protocol"] != freeze:
        raise ValueError("forecast receipt belongs to another origin or producer")
    _verify_file(fit_audit, fit_audit_pin)
    audited = json.loads(fit_audit.read_bytes())
    if (
        not isinstance(audited, dict)
        or audited.get("origin") != origin
        or audited.get("fit_commit") != FIT_COMMIT
        or audited.get("protocol_sha256") != PROTOCOL_SHA
        or audited.get("registration_sha256") != REGISTRATION_SHA256
        or set(audited.get("arms", ())) != set(COHORTS)
        or receipt.get("fit_receipt") != audited
    ):
        raise ValueError("forecast fit receipt differs from the pinned fit audit")
    path = forecast / "predictions.npz"
    _verify_file(path, receipt["predictions_sha256"])
    with np.load(path, allow_pickle=False) as archive:
        predictions = {key: archive[key] for key in archive.files}
    if any(
        predictions[arm].shape != (receipt["rows"],) or not np.isfinite(predictions[arm]).all()
        for arm in COHORTS
    ):
        raise ValueError("invalid forecast array")
    view = _view(data, origin, repo, outcomes=True)
    if any(not np.array_equal(view[key], predictions[key]) for key in KEYS):
        raise ValueError("forecast/outcome keys disagree")
    outcome = view["model_points"] * 100.0
    if not np.isfinite(outcome).all():
        raise ValueError("nonfinite evaluation outcome")
    return predictions, outcome, receipt


def _paired(predictions: dict[str, NDArray[Any]], outcome: NDArray[Any]) -> dict[str, Any]:
    results = {}
    for reference, candidate in zip(COHORTS[:-1], COHORTS[1:], strict=True):
        measures = _comparison(
            predictions[reference], predictions[candidate], outcome, predictions["game_id"]
        )
        results[f"{candidate}_minus_{reference}"] = {
            metric: {"delta": values["delta"], "interval_95": values["interval_95"]}
            for metric, values in measures.items()
        }
    return results


def score(
    data: Path,
    forecast: Path,
    pin: str,
    fit_audit: Path,
    fit_audit_pin: str,
    origin: int,
    repo: Path = REPO_ROOT,
) -> dict[str, Any]:
    predictions, outcome, receipt = _scoring_inputs(
        data, forecast, pin, fit_audit, fit_audit_pin, origin, repo
    )
    return {
        "evaluation": origin + 1,
        "rows": int(outcome.size),
        "games": int(np.unique(predictions["game_id"]).size),
        "forecast_receipt_sha256": pin,
        "fit_audit_sha256": fit_audit_pin,
        "predictions_sha256": receipt["predictions_sha256"],
        "outcome_sha256": sha256(outcome.astype("<f8").tobytes()).hexdigest(),
        "paired": _paired(predictions, outcome),
    }


def pooled_score(
    data: Path,
    forecasts: Path,
    pins: list[str],
    fit_audit_pins: list[str],
    repo: Path = REPO_ROOT,
) -> dict[str, Any]:
    origins = ORIGINS[:-1]
    if len(pins) != len(origins) or len(fit_audit_pins) != len(origins):
        raise ValueError("pooling requires one forecast and fit audit pin per scoring origin")
    inputs = [
        _scoring_inputs(
            data,
            forecasts / str(origin) / "forecast",
            pin,
            forecasts / str(origin) / "audit.json",
            audit_pin,
            origin,
            repo,
        )
        for origin, pin, audit_pin in zip(origins, pins, fit_audit_pins, strict=True)
    ]
    predictions = {
        key: np.concatenate([arrays[key] for arrays, _, _ in inputs])
        for key in (*COHORTS, "game_id")
    }
    summed_games = sum(len(np.unique(arrays["game_id"])) for arrays, _, _ in inputs)
    if summed_games != np.unique(predictions["game_id"]).size:
        raise ValueError("a game spans multiple development seasons")
    outcome = np.concatenate([values for _, values, _ in inputs])
    return {"rows": outcome.size, "games": summed_games, "paired": _paired(predictions, outcome)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    audit_cmd = commands.add_parser("audit")
    audit_cmd.add_argument("fits", type=Path)
    forecast = commands.add_parser("predict")
    forecast.add_argument("data", type=Path)
    forecast.add_argument("fits", type=Path)
    forecast.add_argument("output", type=Path)
    evaluate = commands.add_parser("score")
    evaluate.add_argument("data", type=Path)
    evaluate.add_argument("forecast", type=Path)
    evaluate.add_argument("receipt_sha256")
    evaluate.add_argument("fit_audit", type=Path)
    evaluate.add_argument("fit_audit_sha256")
    for command in (audit_cmd, forecast, evaluate):
        command.add_argument("--origin", required=True, type=int, choices=ORIGINS)
    pooled = commands.add_parser("pool")
    pooled.add_argument("data", type=Path)
    pooled.add_argument("forecasts", type=Path)
    pooled.add_argument("receipt_sha256", nargs=len(ORIGINS) - 1)
    pooled.add_argument("--fit-audit-sha256", nargs=len(ORIGINS) - 1, required=True)
    args = parser.parse_args()
    if args.action == "audit":
        result = audit(args.fits, args.origin)[0]
    elif args.action == "predict":
        result = {"receipt_sha256": predict(args.data, args.fits, args.output, args.origin)}
    elif args.action == "score":
        result = score(
            args.data,
            args.forecast,
            args.receipt_sha256,
            args.fit_audit,
            args.fit_audit_sha256,
            args.origin,
        )
    else:
        result = pooled_score(args.data, args.forecasts, args.receipt_sha256, args.fit_audit_sha256)
    print(json.dumps(result, sort_keys=True, allow_nan=False))


if __name__ == "__main__":
    main()
