"""Forecast-only orchestration for one registered final RAPM history block."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bil.data.pilot_sources import sha256_file, write_json
from bil.features.box import Appearance
from bil.models.expected_impact import Ratings, SpmFit, as_of_ratings, predict_informed, prepare
from bil.models.rapm.baseline import _peak_memory_mib
from bil.models.rapm.final_history import fit_history
from bil.models.rapm.final_history_selection import Specification
from bil.models.rapm.multiseason import Analysis, Rows, Scenario, build_matrix

KEYS = ("game_id", "game_revision", "stream_revision", "possession_seq", "game_date")
MAX_RSS_MIB = 6144
MAX_SECONDS = 3600


@dataclass(frozen=True)
class BlockForecast:
    keys: dict[str, NDArray[Any]]
    specifications: dict[str, Specification]
    predictions: dict[str, NDArray[np.float64]]
    ratings: dict[str, Ratings]
    solver: list[dict[str, Any]]
    seconds: float
    peak_rss_mib: float


def fit_forecast(
    rows: Rows,
    cutoff: date,
    scored: NDArray[np.int64],
    keys: Mapping[str, NDArray[Any]],
    spm: SpmFit,
    previous: Sequence[Appearance],
    current: Sequence[Appearance],
    arms: Mapping[str, Specification],
) -> BlockForecast:
    """Fit all requested arms on shared history with no scored outcome vector."""
    started = perf_counter()
    train = rows.day < cutoff.toordinal()
    if not train.any() or scored.size == 0 or not arms:
        raise ValueError("a forecast block requires training rows, forecast rows and model arms")
    if not np.array_equal(scored, np.flatnonzero(~train)):
        raise ValueError("forecast row indexes do not partition the block by cutoff")
    if not np.isfinite(rows.y[train]).all() or not np.isnan(rows.y[scored]).all():
        raise ValueError("training outcomes must be finite and forecast outcomes must be absent")
    if np.intersect1d(rows.game[train], rows.game[scored]).size:
        raise ValueError("a forecast game overlaps its training keys")
    if any(a.game_date >= cutoff for a in (*previous, *current)):
        raise ValueError("box appearances must be projected strictly before the fit cutoff")

    frozen_keys = _forecast_keys(keys, cutoff)
    forecast_dates = (rows.day[scored] - date(1970, 1, 1).toordinal()).astype("datetime64[D]")
    if not all(
        np.array_equal(frozen_keys[name], expected)
        for name, expected in (
            ("game_id", np.asarray(rows.game_ids)[rows.game[scored]]),
            ("game_date", forecast_dates),
            ("possession_seq", rows.possession_seq[scored]),
        )
    ):
        raise ValueError("forecast keys are not aligned with design rows")
    if set(arms).intersection((*KEYS, "allow_pickle")):
        raise ValueError("model arms and forecast keys must have distinct names")

    design = build_matrix(rows.offense, rows.defense)
    log: list[dict[str, Any]] = []
    analysis = Analysis(rows, design, Scenario("matched_history", train), [], log)
    prepared = prepare(analysis, cutoff, spm, previous, current)
    predictions = {}
    ratings = {}
    for name, spec in arms.items():
        if perf_counter() - started >= MAX_SECONDS or _peak_memory_mib() > MAX_RSS_MIB:
            raise RuntimeError("forecast block exceeded registered wall-clock or memory budget")
        fit = fit_history(
            analysis, prepared, spec.window, spec.offense_ridge, spec.defense_ridge, label=name
        )
        values = predict_informed(analysis, prepared, fit, scored)["ei"]
        if not np.isfinite(values).all():
            raise ValueError(f"{name} returned nonfinite forecast values")
        predictions[name] = values
        ratings[name] = as_of_ratings(
            prepared,
            fit,
            design,
            {
                "cutoff": cutoff.isoformat(),
                "window": spec.window,
                "offense_ridge": spec.offense_ridge,
                "defense_ridge": spec.defense_ridge,
                "spm": spm.fit_id,
            },
        )
    seconds, rss = perf_counter() - started, _peak_memory_mib()
    if seconds > MAX_SECONDS or rss > MAX_RSS_MIB:
        raise RuntimeError("forecast block exceeded registered wall-clock or memory budget")
    return BlockForecast(frozen_keys, dict(arms), predictions, ratings, log, seconds, rss)


def _forecast_keys(keys: Mapping[str, NDArray[Any]], cutoff: date) -> dict[str, NDArray[Any]]:
    if set(keys) != set(KEYS):
        raise ValueError(
            "the forecast must contain only the full ordered possession keys and dates"
        )
    if any(array.ndim != 1 for array in keys.values()):
        raise ValueError("forecast key dimensions disagree")
    count = keys["game_id"].size
    if count == 0 or any(array.size != count for array in keys.values()):
        raise ValueError("forecast key dimensions disagree")
    result = {
        "game_id": keys["game_id"].astype(str),
        "game_date": keys["game_date"].astype("datetime64[D]"),
    }
    for name in ("game_revision", "stream_revision", "possession_seq"):
        values = keys[name]
        if values.dtype.kind not in "iu" or np.any(values < 0):
            raise ValueError(f"{name} must use nonnegative integer values")
        result[name] = values.astype(np.int64)
    days = result["game_date"]
    if np.isnat(days).any() or np.any(days < np.datetime64(cutoff)):
        raise ValueError("forecast includes dates before the cutoff")
    identity = np.rec.fromarrays([result[key] for key in KEYS[:-1]], names=KEYS[:-1])
    if np.unique(identity).size != count:
        raise ValueError("forecast keys are duplicated")
    for values in result.values():
        values.setflags(write=False)
    return result


def write_forecast(
    output: Path,
    origin: str,
    cutoff: date,
    forecast: BlockForecast,
    inputs: Mapping[str, Any],
) -> str:
    """Freeze full possession keys, coefficients and predictions in a new private directory."""
    if output.exists():
        raise FileExistsError(output)
    keys = forecast.keys
    count = len(keys["game_id"])
    if set(forecast.predictions) != set(forecast.ratings) or any(
        values.shape != (count,) or not np.isfinite(values).all()
        for values in forecast.predictions.values()
    ):
        raise ValueError("predictions and ratings do not match the forecast keys")

    output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".final-history-", dir=output.parent) as temporary:
        stage = Path(temporary) / "forecast"
        stage.mkdir(mode=0o700)
        path = stage / "predictions.npz"
        arrays: dict[str, Any] = {**keys, **forecast.predictions}
        np.savez_compressed(path, **arrays)
        rating_dir = stage / "ratings"
        rating_dir.mkdir(mode=0o700)
        pins: dict[str, dict[str, str]] = {}
        for name, snapshot in forecast.ratings.items():
            if snapshot.cutoff != cutoff or snapshot.cold is None:
                raise ValueError("a rating snapshot does not match the forecast cutoff")
            # Numbered filenames keep a model label from becoming a path component.
            filename = f"arm-{len(pins)}.npz"
            rating_file = rating_dir / filename
            np.savez_compressed(
                rating_file,
                player_id=snapshot.player_ids,
                prior=snapshot.prior,
                deviation=snapshot.deviation,
                exposure=snapshot.exposure,
                box_history=snapshot.box_history,
                intercept=snapshot.intercept,
                cold=snapshot.cold,
            )
            pins[name] = {
                "path": f"ratings/{filename}",
                "sha256": sha256_file(rating_file),
                "snapshot_id": snapshot.snapshot_id,
                "spm_origin": snapshot.spm_origin,
            }
        receipt = {
            "origin": origin,
            "cutoff": cutoff.isoformat(),
            "possessions": count,
            "predictions_sha256": sha256_file(path),
            "ratings": pins,
            "specifications": {
                name: asdict(spec) for name, spec in forecast.specifications.items()
            },
            "inputs": dict(inputs),
            "solver": forecast.solver,
            "seconds": forecast.seconds,
            "peak_rss_mib": forecast.peak_rss_mib,
        }
        write_json(stage / "receipt.json", receipt)
        stage.rename(output)
    return sha256_file(output / "receipt.json")
