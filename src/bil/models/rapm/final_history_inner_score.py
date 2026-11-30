"""Independent possession scorer for the registered final-RAPM inner grid (#215)."""

from __future__ import annotations

import io
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import date
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from typing import Any

import duckdb
import numpy as np
from numpy.typing import NDArray

from bil.data.pilot_sources import write_json
from bil.models.rapm.final_history_forecast import KEYS, MAX_SECONDS, _forecast_keys
from bil.models.rapm.final_history_inputs import (
    JOIN_COLUMNS,
    REGISTRATION_SHA256,
    HistorySource,
    _dates,
    _forecast,
)
from bil.models.rapm.final_history_run import (
    PREFLIGHT_PINS,
    PROTOCOL,
    PROTOCOL_SHA256,
    preflight_budget,
)
from bil.models.rapm.final_history_selection import (
    INNER_ORIGINS,
    InnerLoss,
    Specification,
    inner_grid,
    select_history,
)
from bil.models.rapm.multiseason import REPO_ROOT, SeasonLoad
from bil.models.rapm.targets import verify_protocol
from bil.models.spm_build import checked_file

SCORED_POINTS_SQL = """
SELECT eligible.position, modeled.model_points
FROM eligible
LEFT JOIN (
    SELECT game_id, stream_revision, game_revision, possession_seq, game_date,
           season_type, season_start_year, model_points
    FROM read_parquet(?)
    WHERE game_date >= ? AND (?::DATE IS NULL OR game_date < ?)
        AND season_start_year = ? AND season_type = ?
) modeled USING (
    game_id, stream_revision, game_revision, possession_seq, game_date, season_type, season_start_year
)
ORDER BY eligible.position
"""


@dataclass(frozen=True)
class FrozenBlock:
    origin: str
    cutoff: date
    stop: date | None
    season: int
    receipt_sha256: str
    predictions_sha256: str
    keys: dict[str, NDArray[Any]]
    predictions: dict[Specification, NDArray[np.float64]]


def _pinned_bytes(path: Path, digest: str) -> bytes:
    contents = path.read_bytes()
    if sha256(contents).hexdigest() != digest:
        raise ValueError(f"unexpected input digest for {path}")
    return contents


def _frozen_blocks(
    forecasts: Sequence[tuple[Path, str]],
    registry: Mapping[str, Any],
    fit_protocol: Mapping[str, Any],
    arms: Mapping[str, Specification],
) -> list[FrozenBlock]:
    frozen = []
    predecessor = None
    for origin, (directory, digest) in zip(INNER_ORIGINS, forecasts, strict=True):
        season_name, block = origin.split("-")
        cutoff = date.fromisoformat(registry["origins"][origin]["cutoff"])
        stop = (
            date.fromisoformat(registry["origins"][f"{season_name}-R{int(block[1]) + 1}"]["cutoff"])
            if block != "R4"
            else None
        )
        receipt = json.loads(_pinned_bytes(directory / "receipt.json", digest))
        inputs = receipt["inputs"]
        if (
            receipt["origin"] != origin
            or receipt["cutoff"] != cutoff.isoformat()
            or inputs["cohort"] != "primary"
            or inputs["registration_sha256"] != REGISTRATION_SHA256
            or inputs.get("preflight") != PREFLIGHT_PINS
            or inputs["protocol"] != fit_protocol
            or inputs["previous_inner_receipt_sha256"] != predecessor
        ):
            raise ValueError(f"{origin} receipt does not match the registered forecast chain")
        specs = receipt["specifications"]
        if set(specs) != set(arms) or any(
            any(specs[arm][key] != value for key, value in asdict(spec).items())
            for arm, spec in arms.items()
        ):
            raise ValueError(f"{origin} receipt does not match the registered inner grid")

        predictions_pin = receipt["predictions_sha256"]
        contents = _pinned_bytes(directory / "predictions.npz", predictions_pin)
        with np.load(io.BytesIO(contents), allow_pickle=False) as archive:
            fields = {*KEYS, *arms}
            if len(archive.files) != len(fields) or set(archive.files) != fields:
                raise ValueError(f"{origin} predictions do not match the registered inner grid")
            keys = _forecast_keys({key: archive[key] for key in KEYS}, cutoff)
            predictions = {spec: archive[arm] for arm, spec in arms.items()}
        count = keys["game_id"].size
        if (
            type(receipt["possessions"]) is not int
            or count != receipt["possessions"]
            or any(
                values.shape != (count,)
                or values.dtype.kind != "f"
                or not np.isfinite(values).all()
                for values in predictions.values()
            )
        ):
            raise ValueError(f"{origin} contains invalid predictions or possession count")
        frozen.append(
            FrozenBlock(
                origin, cutoff, stop, int(season_name), digest, predictions_pin, keys, predictions
            )
        )
        predecessor = digest
    return frozen


def _canonical_views(
    source: HistorySource, blocks: Sequence[FrozenBlock]
) -> list[tuple[FrozenBlock, SeasonLoad]]:
    seasons: dict[int, SeasonLoad] = {}
    games: set[str] = set()
    canonical = []
    for block in blocks:
        if block.season not in seasons:
            seasons[block.season] = source._project(block.season, matched=True)
        view = _forecast(seasons[block.season], block.cutoff, block.stop, "regular")
        if "model_points" in view.data:
            raise ValueError(f"{block.origin} canonical key view contains an outcome vector")
        if any(not np.array_equal(block.keys[key], view.data[key]) for key in KEYS):
            raise ValueError(f"{block.origin} ordered forecast keys differ from the canonical view")
        new_games = set(view.data["game_id"].astype(str).tolist())
        if games.intersection(new_games):
            raise ValueError(f"{block.origin} shares games with an earlier inner block")
        games.update(new_games)
        canonical.append((block, view))
    return canonical


def _scored_points(
    model: Path, view: SeasonLoad, cutoff: date, stop: date | None, role: str = "regular"
) -> tuple[NDArray[np.float64], str]:
    dates = _dates(view)
    if (
        role not in ("regular", "playoffs")
        or "model_points" in view.data
        or np.any(dates < np.datetime64(cutoff))
        or (stop is not None and np.any(dates >= np.datetime64(stop)))
        or np.any(view.data["season_type"] != role)
        or np.any(view.data["season_start_year"] != view.season)
    ):
        raise ValueError(
            "outcome query requires canonical keys in the score window and requested season type"
        )
    digest = next(
        item["sha256"]
        for item in view.row_manifest["output_artifacts"]
        if item["filename"] == "model_row.parquet"
    )
    checked_file(model, digest)
    columns = {key: np.asarray(view.data[key]) for key in JOIN_COLUMNS}
    columns["game_date"] = dates.astype("datetime64[us]")
    position = np.arange(len(dates), dtype=np.int64)
    with duckdb.connect() as connection:
        connection.register("eligible", {**columns, "position": position})
        result = connection.execute(
            SCORED_POINTS_SQL, [str(model), cutoff, stop, stop, view.season, role]
        ).fetchnumpy()
    if not np.array_equal(result["position"], position) or np.any(
        np.ma.getmaskarray(result["model_points"])
    ):
        raise ValueError("scored outcomes do not match the exact canonical possession keys")
    points = np.asarray(result["model_points"], dtype=np.float64)
    if (
        not np.isfinite(points).all()
        or np.any(points < 0)
        or np.any(points > np.finfo(np.float64).max / 100.0)
    ):
        raise ValueError("scored points must be finite, nonnegative and scale to points per 100")
    return points * 100.0, digest


def score_inner_grid(
    data: Path,
    forecasts: Sequence[tuple[Path, str]],
    output: Path,
    *,
    fit_commit_sha: str,
    repo: Path = REPO_ROOT,
) -> str:
    """Freeze pooled inner selection from eight independently pinned chronological forecasts.

    Archive execution requires the protocol's benchmark, replay and review gates.
    The outer scorer and outer-origin choice consumption remain separate.
    """
    if len(forecasts) != len(INNER_ORIGINS):
        raise ValueError("scoring requires the eight ordered inner forecast receipts")
    if output.exists():
        raise FileExistsError(output)
    if repo.resolve() != REPO_ROOT.resolve():
        raise ValueError("selection receipts must identify the current executing checkout")
    if re.fullmatch(r"[0-9a-f]{40}", fit_commit_sha) is None:
        raise ValueError("provide the exact independently reviewed fit commit")
    started = perf_counter()
    preflight_fits, preflight_seconds = preflight_budget(data)
    scorer_protocol = verify_protocol(repo / PROTOCOL, PROTOCOL_SHA256, repo)
    fit_protocol = {**scorer_protocol, "head_commit": fit_commit_sha}
    arms = {
        f"{spec.window}__{spec.offense_ridge:g}_{spec.defense_ridge:g}": spec
        for spec in inner_grid()
    }
    with TemporaryDirectory(prefix="bil-final-history-inner-score-") as temporary:
        source = HistorySource(data, Path(temporary), repo)
        blocks = _frozen_blocks(forecasts, source.registry, fit_protocol, arms)
        directory, pin = forecasts[-1]
        parent_budget = json.loads(_pinned_bytes(directory / "receipt.json", pin))["inputs"][
            "inner_budget"
        ]
        if parent_budget["fits_used"] != len(arms) * len(INNER_ORIGINS):
            raise ValueError("inner fit count differs from registered grid")
        seconds_before = preflight_seconds + float(parent_budget["seconds_used"])
        if not 0 <= seconds_before < MAX_SECONDS:
            raise RuntimeError("preflight and inner fitting exhausted the registered budget")
        views = _canonical_views(source, blocks)
        losses = {}
        block_receipts = []
        for block, view in views:
            if seconds_before + perf_counter() - started >= MAX_SECONDS:
                raise RuntimeError("inner scoring exhausted the registered budget")
            model = data / "processed" / view.pin.label / view.pin.row_set / "model_row.parquet"
            actual, model_digest = _scored_points(model, view, block.cutoff, block.stop)
            with np.errstate(over="ignore", invalid="ignore"):
                measured = {
                    spec: InnerLoss(actual.size, float(np.square(values - actual).sum()))
                    for spec, values in block.predictions.items()
                }
            losses[block.origin] = measured
            block_receipts.append(
                {
                    "origin": block.origin,
                    "cutoff": block.cutoff.isoformat(),
                    "forecast_receipt_sha256": block.receipt_sha256,
                    "predictions_sha256": block.predictions_sha256,
                    "model_row_sha256": model_digest,
                    "possessions": actual.size,
                    "squared_error_per_arm": {
                        arm: measured[spec].squared_error for arm, spec in arms.items()
                    },
                }
            )
    selected = select_history(losses)
    total_seconds = seconds_before + perf_counter() - started
    if total_seconds >= MAX_SECONDS:
        raise RuntimeError("inner scoring exhausted the registered budget")
    receipt = {
        "schema_version": 1,
        "scorer_protocol": scorer_protocol,
        "fit_protocol": fit_protocol,
        "registration_sha256": REGISTRATION_SHA256,
        "blocks": block_receipts,
        "budget": {
            "fits_used": preflight_fits + parent_budget["fits_used"],
            "seconds_used": total_seconds,
        },
        "selection": {
            "career_window": selected.career_window,
            "by_window": {window: asdict(spec) for window, spec in selected.by_window.items()},
            "pooled_mse_per_arm": {arm: selected.inner_mse[spec] for arm, spec in arms.items()},
        },
    }
    output.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with TemporaryDirectory(prefix=".final-history-inner-score-", dir=output.parent) as temporary:
        stage = Path(temporary) / "selection.json"
        write_json(stage, receipt)
        stage.chmod(0o600)
        digest = sha256(stage.read_bytes()).hexdigest()
        output.hardlink_to(stage)
    return digest
