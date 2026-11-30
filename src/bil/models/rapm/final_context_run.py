"""Fit and freeze the ten registered fixed-W2 context origins for #223."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import date, timedelta
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bil.data.pilot_sources import sha256_file, write_json
from bil.models.expected_impact import as_of_ratings, prepare
from bil.models.rapm.baseline import _peak_memory_mib
from bil.models.rapm.final_context import (
    OPENING_CUTOFF,
    PENALTIES,
    Omission,
    OpeningOffset,
    Regime,
    Treatment,
    fit_context_arm,
    freeze_opening_offset,
    predict_context_arm,
)
from bil.models.rapm.final_context_masks import garbage_time, training_no_action
from bil.models.rapm.final_history_forecast import (
    KEYS,
    MAX_RSS_MIB,
    BlockForecast,
    _forecast_keys,
    _window_support,
    write_forecast,
)
from bil.models.rapm.final_history_incumbent import OUTER_ORIGINS
from bil.models.rapm.final_history_inner_score import _pinned_bytes
from bil.models.rapm.final_history_inputs import (
    REGISTRATION_SHA256,
    HistorySource,
    OriginInputs,
    _dates,
    _earlier_points,
    _forecast,
    _subset,
)
from bil.models.rapm.final_history_run import (
    PREFLIGHT_PINS,
    _training_receipt,
    load_priors,
    preflight_budget,
)
from bil.models.rapm.final_history_selection import Specification
from bil.models.rapm.multiseason import REPO_ROOT, Analysis, Scenario, build_matrix
from bil.models.rapm.targets import verify_protocol

PROTOCOL = "docs/research/final-rapm-context-protocol.md"
PROTOCOL_SHA256 = "22c0934f1b70dae996826d0b4ea154047586d30f34f9fe37c5fe503dcf217ed3"
SPM_SHA256 = "1025774a8d327cbb25f6c284b49b9cbd80406e88a0406108a0877bf77b1edd90"
MAX_SECONDS = 1800
MAX_FITS = 160
REGIMES: tuple[Regime, ...] = ("canonical", "exclude_no_action", "exclude_garbage_time")
TREATMENTS: tuple[Treatment, ...] = (
    "no_context",
    "rolling_offset",
    "frozen_offset",
    "joint_context",
)
OMISSIONS: tuple[Omission, ...] = ("offense_home", "margin_clipped")


def _project(source: HistorySource, origin: str) -> OriginInputs:
    year, part = origin.split("-")
    season = int(year)
    cutoff = date.fromisoformat(source.registry["origins"][origin]["cutoff"])
    stop = (
        date.fromisoformat(source.registry["origins"][f"{year}-R{int(part[1]) + 1}"]["cutoff"])
        if part in ("R1", "R2", "R3")
        else None
    )
    role = "playoffs" if part == "P" else "regular"
    window_start = cutoff - timedelta(days=730)
    training = []
    seen: set[str] = set()
    for start_year in source._years(season, "primary"):
        if start_year < window_start.year - 1:
            continue
        load = source._project(start_year, matched=True)
        days = _dates(load)
        games = set(load.data["game_id"].astype(str))
        if games & seen:
            raise ValueError("game keys overlap fit source seasons")
        seen.update(games)
        if start_year == season:
            view = _forecast(load, cutoff, stop, role)
        include = (days >= np.datetime64(window_start)) & (days < np.datetime64(cutoff))
        if include.any():
            training.append(_subset(load, include))
    if (
        sum(len(load.data["game_id"]) for load in training)
        != source.registry["origins"][origin]["w2"]
    ):
        raise ValueError("context training years differ from the registered W2 row count")
    games = set(view.data["game_id"].astype(str))
    if any(games & set(load.data["game_id"].astype(str)) for load in training):
        raise ValueError("held-out context games are present in the training rows")
    return OriginInputs(origin, cutoff, season, role, tuple(training), view)


def _fit_block(
    data: Path,
    source: HistorySource,
    origin: str,
    offsets: dict[Regime, OpeningOffset],
    check_budget: Callable[[], float],
) -> tuple[OriginInputs, BlockForecast, dict[str, Any]]:
    started = perf_counter()
    projected = _project(source, origin)
    cutoff = projected.cutoff
    train_count = sum(len(load.data["game_id"]) for load in projected.training)
    forecast_count = len(projected.forecast.data["game_id"])
    exclusions: dict[Regime, NDArray[np.bool_] | None] = {
        "canonical": None,
        "exclude_no_action": np.r_[
            np.concatenate([training_no_action(data, load, cutoff) for load in projected.training]),
            np.zeros(forecast_count, dtype=bool),
        ],
        "exclude_garbage_time": np.r_[
            np.concatenate([garbage_time(load) for load in projected.training]),
            np.zeros(forecast_count, dtype=bool),
        ],
    }
    spm, previous, current, prior = load_priors(data, source.registry, projected.season, cutoff)
    if prior["spm_fit_sha256"] != SPM_SHA256 or spm.origin_cutoff != date(2023, 6, 13):
        raise ValueError("context prior differs from the fixed Full #30 SPM registration")
    for load in projected.training:
        check_budget()
        pin = load.pin
        model = data / "processed" / pin.label / pin.row_set / "model_row.parquet"
        load.data = {**load.data, "model_points": _earlier_points(model, load, cutoff)}
    rows, scored = projected.assemble()
    design = build_matrix(rows.offense, rows.defense)
    analysis = Analysis(
        rows, design, Scenario("matched_context", np.ones(len(rows), dtype=bool)), [], []
    )
    prepared = prepare(analysis, cutoff, spm, previous, current)
    predictions, ratings, details = {}, {}, {}
    solver = []
    if cutoff == OPENING_CUTOFF:
        offsets.update(
            {
                regime: freeze_opening_offset(
                    analysis, cutoff, regime=regime, excluded=exclusions[regime]
                )
                for regime in REGIMES
            }
        )
    for regime in REGIMES:
        omitted = OMISSIONS if regime == "canonical" else ()
        arms = (
            *((treatment, None) for treatment in TREATMENTS),
            *(("joint_context", feature) for feature in omitted),
        )
        for treatment, omission in arms:
            check_budget()
            selected = offsets[regime] if treatment == "frozen_offset" else None
            fit = fit_context_arm(
                analysis,
                cutoff,
                prepared.offset,
                treatment,
                regime=regime,
                excluded=exclusions[regime],
                opening_offset=selected,
                omit_context=omission,
            )
            name = treatment if regime == "canonical" else f"{regime}__{treatment}"
            if omission:
                name += f"__without_{omission}"
            if fit.players.info["stop"] not in (0, 1, 2, 4, 5):
                raise RuntimeError(f"{origin}/{name} W2 solve did not converge")
            p = predict_context_arm(analysis, fit, prepared.offset, scored)
            ratings[name] = as_of_ratings(
                prepared,
                fit.players,
                design,
                {"origin": origin, "arm": name, "slopes": fit.slopes.tolist()},
            )
            predictions[name] = p
            solver.append({"arm": name, **fit.players.info})
            exposures = np.asarray(design.on_court[fit.training_index].sum(axis=0)).reshape(2, -1)
            details[name] = {
                "slopes": fit.slopes.tolist(),
                "unsupported_columns": fit.unsupported_columns,
                "rows": fit.training_index.size,
                "training_index_sha256": sha256(
                    fit.training_index.astype("<i8").tobytes()
                ).hexdigest(),
                "role_exposure_median": [float(np.median(role[role > 0])) for role in exposures],
            }
        prefix = "" if regime == "canonical" else regime + "__"
        if cutoff == OPENING_CUTOFF and not np.array_equal(
            predictions[prefix + "rolling_offset"], predictions[prefix + "frozen_offset"]
        ):
            raise ValueError(f"{regime} first-origin frozen and rolling forecasts differ")
    if prepared.index.size != train_count or np.isfinite(rows.y[scored]).any():
        raise ValueError("a W2 row was omitted or a forecast outcome entered the fit")
    keys = _forecast_keys({key: projected.forecast.data[key] for key in KEYS}, cutoff)
    support = _window_support(analysis, cutoff, "W2")
    return (
        projected,
        BlockForecast(
            keys,
            dict.fromkeys(predictions, Specification("W2", *PENALTIES)),
            predictions,
            ratings,
            solver,
            {"W2": support},
            prepared.audit,
            perf_counter() - started,
            _peak_memory_mib(),
        ),
        {
            "prior": prior,
            "arms": details,
            "training": [_training_receipt(load) for load in projected.training],
        },
    )


def fit_context_trial(data: Path, output: Path) -> str:
    """Freeze chronological primary forecasts and an exact opening replay before scoring."""
    if output.exists():
        raise FileExistsError(output)
    protocol = verify_protocol(REPO_ROOT / PROTOCOL, PROTOCOL_SHA256, REPO_ROOT)
    preflight_budget(data)
    started = perf_counter()
    fits = 0
    previous = None
    records = []
    offsets: dict[Regime, OpeningOffset] = {}

    def check_budget() -> float:
        seconds = perf_counter() - started
        if fits > MAX_FITS or seconds >= MAX_SECONDS or _peak_memory_mib() > MAX_RSS_MIB:
            raise RuntimeError("context trial exceeded the registered budget")
        return seconds

    with TemporaryDirectory(prefix="bil-fixed-w2-context-") as tmp:
        source = HistorySource(data, Path(tmp))
        for origin in (*OUTER_ORIGINS, "opening-replay"):
            replay = origin == "opening-replay"
            label = OUTER_ORIGINS[0] if replay else origin
            projected, block, details = _fit_block(
                data, source, label, {} if replay else offsets, check_budget
            )
            fits += len(block.solver)
            pin = write_forecast(
                output / origin,
                label,
                projected.cutoff,
                block,
                {
                    "protocol": protocol,
                    "registration_sha256": REGISTRATION_SHA256,
                    "preflight": PREFLIGHT_PINS,
                    "previous": previous,
                    "replay": replay,
                    **details,
                },
                finish=lambda: {"budget": {"fits_used": fits, "seconds_used": check_budget()}},
            )
            previous = pin
            records.append({"origin": origin, "receipt_sha256": pin})
    first, last = (
        json.loads(_pinned_bytes(output / r["origin"] / "receipt.json", r["receipt_sha256"]))
        for r in (records[0], records[-1])
    )
    if (first["predictions_sha256"], first["ratings"]) != (
        last["predictions_sha256"],
        last["ratings"],
    ):
        raise ValueError("opening context replay did not reproduce forecasts and coefficients")
    path = output / "index.json"
    write_json(
        path,
        {
            "protocol": protocol,
            "registration_sha256": REGISTRATION_SHA256,
            "forecasts": records[:-1],
            "opening_replay_sha256": records[-1]["receipt_sha256"],
            "budget": {"fits_used": fits, "seconds_used": check_budget()},
        },
    )
    path.chmod(0o600)
    return sha256_file(path)
