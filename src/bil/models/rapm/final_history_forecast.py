"""Forecast-only orchestration for one registered final RAPM history block."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, replace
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
from bil.models.rapm.final_history import WINDOWS, fit_history
from bil.models.rapm.final_history_selection import Specification
from bil.models.rapm.multiseason import Analysis, PlayerFit, Rows, Scenario, build_matrix

KEYS = ("game_id", "game_revision", "stream_revision", "possession_seq", "game_date")
MAX_RSS_MIB = 6144
MAX_SECONDS = 3600


@dataclass(frozen=True)
class WindowSupport:
    player_id: NDArray[np.int64]
    raw: NDArray[np.int64]
    weighted: NDArray[np.float64]
    summary: dict[str, float | int]


@dataclass(frozen=True)
class BlockForecast:
    keys: dict[str, NDArray[Any]]
    specifications: dict[str, Specification]
    predictions: dict[str, NDArray[np.float64]]
    ratings: dict[str, Ratings]
    solver: list[dict[str, Any]]
    support: dict[str, WindowSupport]
    w2_context: dict[str, Any]
    seconds: float
    peak_rss_mib: float


def _window_support(analysis: Analysis, cutoff: date, window: str) -> WindowSupport:
    index, weights = analysis.window(cutoff, WINDOWS[window])
    if not index.size:
        raise ValueError(f"{window} has no strictly earlier fit rows")
    players = np.asarray(analysis.design.player_ids, dtype=np.int64)
    raw = np.zeros((players.size, 2), dtype=np.int64)
    weighted = np.zeros((players.size, 2), dtype=np.float64)
    # Accumulate on each role's five slots without building a second large sparse matrix.
    for position in range(0, index.size, 65536):
        block = slice(position, position + 65536)
        part = index[block]
        repeated = np.repeat(weights[block], 5)
        for role, lineups in enumerate((analysis.rows.offense, analysis.rows.defense)):
            columns = np.searchsorted(players, lineups[part].ravel())
            raw[:, role] += np.bincount(columns, minlength=players.size)
            weighted[:, role] += np.bincount(columns, weights=repeated, minlength=players.size)
    total = float(weights.sum())
    older = analysis.rows.day[index] < cutoff.toordinal() - 1825
    keep = (raw > 0).any(axis=1)
    return WindowSupport(
        players[keep],
        raw[keep],
        weighted[keep],
        {
            "rows": int(index.size),
            "total_weight": total,
            "kish_effective_rows": total**2 / float(weights @ weights),
            "weight_share_older_than_w5": float(weights[older].sum() / total),
            "median_offense_exposure": float(np.median(weighted[raw[:, 0] > 0, 0])),
            "median_defense_exposure": float(np.median(weighted[raw[:, 1] > 0, 1])),
        },
    )


def fit_forecast(
    rows: Rows,
    cutoff: date,
    scored: NDArray[np.int64],
    keys: Mapping[str, NDArray[Any]],
    spm: SpmFit,
    previous: Sequence[Appearance],
    current: Sequence[Appearance],
    arms: Mapping[str, Specification],
    *,
    time_budget_seconds: float = MAX_SECONDS,
    hybrids: Mapping[str, tuple[str, str]] | None = None,
) -> BlockForecast:
    """Fit all requested arms on shared history with no scored outcome vector."""
    if not 0 < time_budget_seconds <= MAX_SECONDS:
        raise ValueError("invalid forecast block time budget")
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
    derived = hybrids or {}
    if set(derived).intersection(arms) or any(
        offense not in arms or defense not in arms for offense, defense in derived.values()
    ):
        raise ValueError("hybrids require distinct names and known role fits")
    if set((*arms, *derived)).intersection((*KEYS, "allow_pickle")):
        raise ValueError("model arms and forecast keys must have distinct names")

    design = build_matrix(rows.offense, rows.defense)
    log: list[dict[str, Any]] = []
    analysis = Analysis(rows, design, Scenario("matched_history", train), [], log)
    prepared = prepare(analysis, cutoff, spm, previous, current)
    predictions = {}
    ratings = {}
    support: dict[str, WindowSupport] = {}
    specifications = dict(arms)
    fitted: dict[Specification, PlayerFit] = {}
    for name in (*arms, *derived):
        if perf_counter() - started >= time_budget_seconds or _peak_memory_mib() > MAX_RSS_MIB:
            raise RuntimeError("forecast block exceeded registered wall-clock or memory budget")
        if name in derived:
            offense, defense = derived[name]
            left, right = fitted[arms[offense]], fitted[arms[defense]]
            effects = np.concatenate((left.effects[: design.size], right.effects[design.size :]))
            idx = prepared.index
            residual = (
                rows.y[idx]
                - rows.context[idx] @ prepared.gamma
                - prepared.offset[idx]
                - design.players[idx] @ effects
            )
            fit = replace(
                left,
                effects=effects,
                intercept=float(np.average(residual, weights=prepared.weights)),
            )
            spec = arms[offense]
            specifications[name] = spec
        else:
            spec = arms[name]
            if spec.window not in support:
                support[spec.window] = _window_support(analysis, cutoff, spec.window)
            if spec not in fitted:
                fitted[spec] = fit_history(
                    analysis,
                    prepared,
                    spec.window,
                    spec.offense_ridge,
                    spec.defense_ridge,
                    label=name,
                )
            fit = fitted[spec]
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
    if seconds >= time_budget_seconds or rss > MAX_RSS_MIB:
        raise RuntimeError("forecast block exceeded registered wall-clock or memory budget")
    w2_context = {
        "intercept": prepared.context_intercept,
        "slopes": prepared.gamma.tolist(),
        "window_rows": prepared.audit["window_rows"],
        "window_first": prepared.audit["window_first"],
        "window_last": prepared.audit["window_last"],
        "box_last": prepared.audit["box_last"],
    }
    return BlockForecast(
        frozen_keys, specifications, predictions, ratings, log, support, w2_context, seconds, rss
    )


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
    *,
    finish: Callable[[], Mapping[str, Any]] | None = None,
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
        support_dir = stage / "support"
        support_dir.mkdir(mode=0o700)
        support_pins: dict[str, dict[str, str | int | float]] = {}
        for name, support in forecast.support.items():
            filename = f"window-{len(support_pins)}.npz"
            support_file = support_dir / filename
            np.savez_compressed(
                support_file,
                player_id=support.player_id,
                raw=support.raw,
                weighted=support.weighted,
            )
            support_pins[name] = {
                "path": f"support/{filename}",
                "sha256": sha256_file(support_file),
                **support.summary,
            }
        specs = {}
        for name, spec in forecast.specifications.items():
            summary = forecast.support[spec.window].summary
            specs[name] = {
                **asdict(spec),
                "offense_ridge_per_median_weighted_exposure": (
                    spec.offense_ridge / summary["median_offense_exposure"]
                ),
                "defense_ridge_per_median_weighted_exposure": (
                    spec.defense_ridge / summary["median_defense_exposure"]
                ),
            }
        receipt = {
            "origin": origin,
            "cutoff": cutoff.isoformat(),
            "possessions": count,
            "predictions_sha256": sha256_file(path),
            "ratings": pins,
            "specifications": specs,
            "window_support": support_pins,
            "w2_context": forecast.w2_context,
            "inputs": {**inputs, **(finish() if finish is not None else {})},
            "solver": forecast.solver,
            "seconds": forecast.seconds,
            "peak_rss_mib": forecast.peak_rss_mib,
        }
        write_json(stage / "receipt.json", receipt)
        stage.rename(output)
    return sha256_file(output / "receipt.json")
