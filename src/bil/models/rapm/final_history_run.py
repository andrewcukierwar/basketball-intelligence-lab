"""Fit-only entry points for registered final RAPM forecast blocks."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from hashlib import sha256
from math import isfinite
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from typing import Any

import numpy as np

from bil.features.box import Appearance
from bil.models.expected_impact import (
    FINAL_SPM_FIT,
    SPM_FITS,
    SPM_MANIFEST,
    SPM_RUN,
    SpmFit,
    spm_fit,
)
from bil.models.expected_impact_outer import outer_logs
from bil.models.rapm.final_history_forecast import KEYS, MAX_SECONDS, fit_forecast
from bil.models.rapm.final_history_forecast import write_forecast as freeze_forecast
from bil.models.rapm.final_history_inputs import REGISTRATION_SHA256, HistorySource
from bil.models.rapm.final_history_selection import INNER_ORIGINS, inner_grid
from bil.models.rapm.multiseason import REPO_ROOT, SEASON_PINS, SeasonLoad
from bil.models.rapm.targets import verify_protocol
from bil.models.spm_build import checked_file, checked_log_snapshot, read_json

MAX_FITS = 600
PROTOCOL = "docs/research/final-rapm-history-protocol.md"
PROTOCOL_SHA256 = "e855a8fdf5164d4648034d31f0f7c956f0ecacc464300f5f397cf57ca3698fbe"


PREFLIGHT_PINS = {
    "capacity.json": "54298886e49549a438007058318195b98c447f187ae2ef347a40dc2c9a71eed7",
    "incumbent-possession-replay.json": "131cab546132ef4da6277a5725daaba2c9b04fb950e5d9fbfb49c7855c253cac",
    "incumbent-game-replay.json": "3198e74f176494700b80fc390522f3c40dabc3a01f56b82fa09d163431129d69",
}


def preflight_budget(data: Path) -> tuple[int, float]:
    """Verify the completed original replays before charging their resources to the trial."""
    directory = data / "processed/final_rapm_history/issue-230-preflight-v1"
    receipts = {
        name: read_json(checked_file(directory / name, digest))
        for name, digest in PREFLIGHT_PINS.items()
    }
    if any(
        record["inputs_sha256"] != REGISTRATION_SHA256
        or record["protocol"]["sha256"] != PROTOCOL_SHA256
        for record in receipts.values()
    ):
        raise ValueError("preflight receipts differ from this registration")
    capacity, possessions, games = receipts.values()
    fits = len(capacity["solver"]) + len(possessions["anchors"]) + len(games["snapshots"])
    return fits, sum(float(record["seconds"]) for record in receipts.values())


def load_priors(
    data: Path, registry: Mapping[str, Any], season: int, cutoff: date
) -> tuple[SpmFit, list[Appearance], list[Appearance], dict[str, Any]]:
    """Load only the registered SPM artifact and box appearances before this origin."""
    digest = registry["spm"][str(season)]
    directory = data / "processed" / "spm" / SPM_RUN
    manifest = read_json(checked_file(directory / "manifest.json", SPM_MANIFEST))
    fit_name = SPM_FITS.get(season, FINAL_SPM_FIT)
    if manifest["outputs"][fit_name] != digest:
        raise ValueError("SPM digest disagrees with the #215 input registration")
    model = spm_fit(read_json(checked_file(directory / fit_name, digest)))
    if model.origin_cutoff >= cutoff:
        raise ValueError("SPM fit origin must strictly precede the cutoff")

    logs = {}
    receipts = {}
    raw = data / "raw"
    for year in (season - 1, season):
        pin = registry["box"][str(year)]
        if year <= 2022:
            folder = raw / SEASON_PINS[year].label / pin["snapshot"]
            logs[year], receipts[year] = checked_log_snapshot(
                folder, year, pin["snapshot_sha256"], before=cutoff
            )
        else:
            logs[year], receipts[year] = outer_logs(
                raw,
                year,
                {"snapshot": pin["snapshot"], "sha256": pin["snapshot_sha256"]},
                before=cutoff,
            )
    return (
        model,
        logs[season - 1],
        logs[season],
        {"spm_fit_sha256": digest, "spm_manifest_sha256": SPM_MANIFEST, "box": receipts},
    )


def _training_receipt(load: SeasonLoad) -> dict[str, Any]:
    ordered = sha256()
    for key in KEYS:
        values = load.data[key]
        if key == "game_id":
            fixed = np.char.encode(values.astype(str), "utf-8")
        elif key == "game_date":
            fixed = values.astype("datetime64[D]").astype("<i8")
        else:
            fixed = values.astype("<i8")
        ordered.update(f"{key}:{fixed.dtype.str}:{len(fixed)}\n".encode())
        ordered.update(fixed.tobytes())
    return {
        "season": load.season,
        "rows": len(load.data["game_id"]),
        "ordered_keys_sha256": ordered.hexdigest(),
        "row_manifest_sha256": load.pin.row_manifest_sha256,
        "pilot_manifest_sha256": load.pin.pilot_manifest_sha256,
    }


def _previous_receipt(
    origin: str, predecessor: tuple[Path, str] | None, protocol: Mapping[str, Any]
) -> tuple[str | None, int, float]:
    index = INNER_ORIGINS.index(origin)
    if index == 0:
        if predecessor is not None:
            raise ValueError("the first inner block cannot have a predecessor")
        return None, 0, 0.0
    previous_name = INNER_ORIGINS[index - 1]
    if predecessor is None:
        raise ValueError(f"freeze {previous_name} before opening outcomes for {origin}")
    directory, digest = predecessor
    receipt = read_json(checked_file(directory / "receipt.json", digest))
    inputs = receipt["inputs"]
    if (
        receipt["origin"] != previous_name
        or inputs["protocol"] != protocol
        or inputs["cohort"] != "primary"
        or inputs["registration_sha256"] != REGISTRATION_SHA256
        or inputs["preflight"] != PREFLIGHT_PINS
        or len(receipt["specifications"]) != len(inner_grid())
    ):
        raise ValueError("predecessor forecast does not match the registered inner phase")
    checked_file(directory / "predictions.npz", receipt["predictions_sha256"])
    budget = inputs.get("inner_budget", {})
    fits, seconds = budget.get("fits_used"), budget.get("seconds_used")
    if (
        type(fits) is not int
        or fits != index * len(inner_grid())
        or type(seconds) not in (int, float)
        or not isfinite(seconds)
        or seconds < 0
    ):
        raise ValueError("predecessor forecast does not record the registered inner budget")
    return digest, fits, float(seconds)


def fit_inner_block(
    data: Path,
    origin: str,
    output: Path,
    repo: Path = REPO_ROOT,
    *,
    predecessor: tuple[Path, str] | None = None,
) -> str:
    """Fit and freeze one inner block without opening its realized outcomes or scoring it."""
    if origin not in INNER_ORIGINS:
        raise ValueError("only registered regular-season inner blocks can use the tuning grid")
    if output.exists():
        raise FileExistsError(output)
    if repo.resolve() != REPO_ROOT.resolve():
        raise ValueError("forecast receipts must identify the current executing checkout")
    protocol = verify_protocol(repo / PROTOCOL, PROTOCOL_SHA256, repo)
    previous_pin, prior_fits, prior_seconds = _previous_receipt(origin, predecessor, protocol)
    preflight_fits, preflight_seconds = preflight_budget(data)
    grid = inner_grid()
    fits = prior_fits + len(grid)
    remaining = MAX_SECONDS - preflight_seconds - prior_seconds
    if preflight_fits + fits > MAX_FITS or remaining <= 0:
        raise RuntimeError("registered inner run budget has been exhausted")
    started = perf_counter()
    with TemporaryDirectory(prefix="bil-final-history-fit-") as temporary:
        source = HistorySource(data, Path(temporary), repo)
        origin_inputs = source.load_origin(origin)
        prior, previous, current, prior_receipt = load_priors(
            data, source.registry, origin_inputs.season, origin_inputs.cutoff
        )
        training = [_training_receipt(load) for load in origin_inputs.training]
        keys = {key: origin_inputs.forecast.data[key] for key in KEYS}
        rows, scored = origin_inputs.assemble()
        cutoff = origin_inputs.cutoff
        del origin_inputs
        arms = {
            f"{spec.window}__{spec.offense_ridge:g}_{spec.defense_ridge:g}": spec for spec in grid
        }
        remaining -= perf_counter() - started
        if remaining <= 0:
            raise RuntimeError(
                "origin preparation exceeded the registered remaining wall-clock budget"
            )
        forecast = fit_forecast(
            rows,
            cutoff,
            scored,
            keys,
            prior,
            previous,
            current,
            arms,
            time_budget_seconds=remaining,
        )

    def resources() -> dict[str, Any]:
        total = perf_counter() - started
        if preflight_seconds + prior_seconds + total >= MAX_SECONDS:
            raise RuntimeError("fit and forecast exceeded the registered resource budget")
        return {
            "fit_and_prepare_seconds": total,
            "inner_budget": {"fits_used": fits, "seconds_used": prior_seconds + total},
        }

    return freeze_forecast(
        output,
        origin,
        cutoff,
        forecast,
        {
            "protocol": protocol,
            "registration_sha256": REGISTRATION_SHA256,
            "previous_inner_receipt_sha256": previous_pin,
            "preflight": PREFLIGHT_PINS,
            "cohort": "primary",
            "training": training,
            "prior": prior_receipt,
        },
        finish=resources,
    )
