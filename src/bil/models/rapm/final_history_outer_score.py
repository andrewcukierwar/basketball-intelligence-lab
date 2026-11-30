"""Verify the complete frozen forecast chain before opening outer possession outcomes."""

from __future__ import annotations

import io
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bil.data.pilot_sources import sha256_file, write_json
from bil.models.rapm.baseline import bootstrap_delta
from bil.models.rapm.final_history_forecast import KEYS, MAX_SECONDS, _forecast_keys
from bil.models.rapm.final_history_incumbent import OUTER_ORIGINS
from bil.models.rapm.final_history_inner_score import _pinned_bytes, _scored_points
from bil.models.rapm.final_history_inputs import REGISTRATION_SHA256, HistorySource, _forecast
from bil.models.rapm.final_history_outer import COHORTS, HYBRIDS, _primary, _selection
from bil.models.rapm.final_history_run import MAX_FITS, PREFLIGHT_PINS, PROTOCOL, PROTOCOL_SHA256
from bil.models.rapm.multiseason import REPO_ROOT, SeasonLoad
from bil.models.rapm.targets import verify_protocol
from bil.models.spm_build import checked_file


@dataclass(frozen=True)
class FrozenOuter:
    origin: str
    cutoff: date
    stop: date | None
    role: str
    view: SeasonLoad
    predictions: dict[str, dict[str, NDArray[np.float64]]]
    directory: Path
    primary: dict[str, Any]


ArchiveVerifier = Callable[
    [Path, Path, str, str, Path],
    tuple[HistorySource, list[FrozenOuter], dict[str, Any], dict[str, Any]],
]


def _open_forecasts(
    source: HistorySource, directory: Path, index: Mapping[str, Any], protocol: dict[str, Any]
) -> list[FrozenOuter]:
    records = iter(index["forecasts"])
    expected = [(origin, cohort) for origin in OUTER_ORIGINS for cohort in COHORTS]
    if [(r["origin"], r["cohort"]) for r in index["forecasts"]] != expected:
        raise ValueError("outer index does not cover the registered origins and cohorts")
    seasons: dict[int, SeasonLoad] = {}
    frozen = []
    seen: set[str] = set()
    previous = None
    for origin in OUTER_ORIGINS:
        year, part = origin.split("-")
        season = int(year)
        cutoff = date.fromisoformat(source.registry["origins"][origin]["cutoff"])
        stop = (
            date.fromisoformat(source.registry["origins"][f"{year}-R{int(part[1]) + 1}"]["cutoff"])
            if part in ("R1", "R2", "R3")
            else None
        )
        role = "playoffs" if part == "P" else "regular"
        if season not in seasons:
            seasons[season] = source._project(season, matched=True)
        view = _forecast(seasons[season], cutoff, stop, role)
        games = set(view.data["game_id"].astype(str))
        if games & seen or "model_points" in view.data:
            raise ValueError(f"{origin} has overlapping games or exposed outcomes")
        seen.update(games)
        predictions: dict[str, dict[str, NDArray[np.float64]]] = {}
        primary = None
        for cohort in COHORTS:
            pin = next(records)["receipt_sha256"]
            folder = directory / origin / cohort
            receipt = json.loads(_pinned_bytes(folder / "receipt.json", pin))
            inputs = receipt["inputs"]
            arms = set(receipt["specifications"])
            if (
                receipt["origin"] != origin
                or receipt["cutoff"] != cutoff.isoformat()
                or inputs["protocol"] != protocol
                or inputs["registration_sha256"] != REGISTRATION_SHA256
                or inputs["preflight"] != PREFLIGHT_PINS
                or inputs["selection_sha256"] != index["selection_sha256"]
                or inputs["career"] != index["career"]
                or inputs["cohort"] != cohort
                or inputs["previous_outer_receipt_sha256"] != previous
                or inputs["replay"]
                or set(receipt["ratings"]) != arms
            ):
                raise ValueError(f"{origin}/{cohort} forecast is outside the registered chain")
            if cohort == "primary":
                primary = receipt
            else:
                if arms != {"selected-career"}:
                    raise ValueError(f"{origin}/{cohort} is missing the selected career forecast")
            for rating in receipt["ratings"].values():
                checked_file(folder / rating["path"], rating["sha256"])
            for support in receipt["window_support"].values():
                checked_file(folder / support["path"], support["sha256"])
            content = _pinned_bytes(folder / "predictions.npz", receipt["predictions_sha256"])
            with np.load(io.BytesIO(content), allow_pickle=False) as archive:
                fields = {*arms, *KEYS}
                if len(archive.files) != len(fields) or set(archive.files) != fields:
                    raise ValueError(f"{origin}/{cohort} predictions have the wrong fields")
                keys = _forecast_keys({name: archive[name] for name in KEYS}, cutoff)
                values = {arm: archive[arm] for arm in sorted(arms)}
            count = receipt["possessions"]
            if (
                any(not np.array_equal(keys[k], view.data[k]) for k in KEYS)
                or any(
                    v.shape != (count,) or v.dtype.kind != "f" or not np.isfinite(v).all()
                    for v in values.values()
                )
                or count != len(view.data["game_id"])
            ):
                raise ValueError(f"{origin}/{cohort} predictions differ from registered keys")
            predictions[cohort] = values
            previous = pin
        assert primary is not None
        frozen.append(
            FrozenOuter(
                origin,
                cutoff,
                stop,
                role,
                view,
                predictions,
                directory / origin / "primary",
                primary,
            )
        )
    return frozen


def verified_outer(
    data: Path, directory: Path, index_pin: str, fit_commit: str, temp: Path
) -> tuple[HistorySource, list[FrozenOuter], dict[str, Any], dict[str, Any]]:
    scorer = verify_protocol(REPO_ROOT / PROTOCOL, PROTOCOL_SHA256, REPO_ROOT)
    protocol = {**scorer, "head_commit": fit_commit}
    index = json.loads(_pinned_bytes(directory / "index.json", index_pin))
    selected, career, prior_fits, prior_seconds = _selection(
        directory.parent / "selection.json", index["selection_sha256"]
    )
    budget = index["budget"]
    if (
        index["schema_version"] != 1
        or index["protocol"] != protocol
        or index["registration_sha256"] != REGISTRATION_SHA256
        or index["career"] != career
        or not prior_fits < budget["fits_used"] <= MAX_FITS
        or not prior_seconds < budget["seconds_used"] < MAX_SECONDS
    ):
        raise ValueError("outer index does not match the reviewed fit and selection")
    source = HistorySource(data, temp)
    blocks = _open_forecasts(source, directory, index, protocol)
    replay = json.loads(
        _pinned_bytes(directory / "opening-replay" / "receipt.json", index["opening_replay_sha256"])
    )
    opening = blocks[0].primary
    if (
        not replay["inputs"]["replay"]
        or replay["inputs"]["protocol"] != protocol
        or replay["origin"] != blocks[0].origin
        or replay["predictions_sha256"] != opening["predictions_sha256"]
        or replay["ratings"] != opening["ratings"]
    ):
        raise ValueError("opening replay receipt differs from the frozen opening forecast")
    for block in blocks:
        support = block.primary["window_support"]
        capped = career.replace("CAREER", "W5")
        scale = support[capped]["total_weight"] / support[career]["total_weight"]
        expected = _primary(selected, career, scale)
        expected.update({name: expected[offense] for name, (offense, _) in HYBRIDS.items()})
        specs = block.primary["specifications"]
        if set(specs) != set(expected) or any(
            specs[name]["window"] != spec.window
            or not np.allclose(
                [specs[name]["offense_ridge"], specs[name]["defense_ridge"]],
                [spec.offense_ridge, spec.defense_ridge],
                rtol=1e-12,
                atol=0,
            )
            for name, spec in expected.items()
        ):
            raise ValueError(f"{block.origin} primary specifications differ from selection")
    return source, blocks, index, scorer


def _intervals(
    errors: NDArray[np.float64], game: NDArray[Any], week: NDArray[np.int64]
) -> dict[str, Any]:
    result: dict[str, Any] = {"delta": float(errors.mean())}
    for label, keys in (("game", game), ("week", week)):
        clusters = np.unique(keys, return_inverse=True)[1]
        result[f"ci95_{label}"] = list(bootstrap_delta(clusters, errors, resamples=2000, seed=2023))
    return result


def _losses(
    blocks: list[FrozenOuter], points: Mapping[str, NDArray[np.float64]], career: str
) -> dict[str, Any]:
    if not blocks:
        raise ValueError("registered score strata must be populated")
    y = np.concatenate([points[b.origin] for b in blocks])
    game = np.concatenate([b.view.data["game_id"] for b in blocks])
    days = np.concatenate([b.view.data["game_date"] for b in blocks]).astype("datetime64[D]")
    week = (days.astype(np.int64) + 3) // 7  # The Unix epoch began on Thursday.
    errors = {
        arm: np.concatenate([b.predictions[cohort][name] for b in blocks]) - y
        for cohort in COHORTS
        for name in blocks[0].predictions[cohort]
        for arm in (name if cohort == "primary" else cohort,)
        if not name.startswith("hybrid-source-")
    }
    squared = {arm: np.square(err) for arm, err in errors.items()}
    absolute = {arm: np.abs(err) for arm, err in errors.items()}
    contrasts = {(arm, "W2-fixed") for arm in errors if arm != "W2-fixed"} | {
        (career, arm) for arm in ("same-penalty-W5", "scaled-W5", "W2-tuned", "W5")
    }
    return {
        "possessions": y.size,
        "games": np.unique(game).size,
        "arms": {
            arm: {"mse": float(loss.mean()), "mae": float(absolute[arm].mean())}
            for arm, loss in squared.items()
        },
        "pairs": {
            f"{arm} vs {ref}": {
                "mse": _intervals(squared[arm] - squared[ref], game, week),
                "mae": _intervals(absolute[arm] - absolute[ref], game, week),
            }
            for arm, ref in sorted(contrasts)
        },
    }


def score_possessions(
    data: Path, directory: Path, index_pin: str, fit_commit: str, output: Path
) -> str:
    if output.exists():
        raise FileExistsError(output)
    started = perf_counter()
    with TemporaryDirectory(prefix="bil-final-history-outer-score-") as temp:
        _, blocks, index, scorer = verified_outer(
            data, directory, index_pin, fit_commit, Path(temp)
        )
        points = {}
        model_pins = {}
        for block in blocks:
            if index["budget"]["seconds_used"] + perf_counter() - started >= MAX_SECONDS:
                raise RuntimeError("outer possession scoring exhausted the registered time limit")
            pin = block.view.pin
            model = data / "processed" / pin.label / pin.row_set / "model_row.parquet"
            points[block.origin], model_pins[block.origin] = _scored_points(
                model, block.view, block.cutoff, block.stop, block.role
            )
        results = {}
        for role in ("regular", "playoffs"):
            matching = [b for b in blocks if b.role == role]
            results[role] = {
                "pooled": _losses(matching, points, index["career"]),
                **{
                    str(year): _losses(
                        [b for b in matching if b.view.season == year], points, index["career"]
                    )
                    for year in (2023, 2024)
                },
            }
    seconds = index["budget"]["seconds_used"] + perf_counter() - started
    if seconds >= MAX_SECONDS:
        raise RuntimeError("outer possession scoring exhausted the registered time limit")
    write_json(
        output,
        {
            "scorer_protocol": scorer,
            "fit_index_sha256": index_pin,
            "model_rows": model_pins,
            "career": index["career"],
            "results": results,
            "budget": {**index["budget"], "seconds_used": seconds},
        },
    )
    output.chmod(0o600)
    return sha256_file(output)
