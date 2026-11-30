"""Report historical support and matched score slices for the completed outer trial."""

from __future__ import annotations

import io
import json
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from typing import Any

import duckdb
import numpy as np
from numpy.typing import NDArray

from bil.data.pilot_sources import sha256_file, write_json
from bil.models.rapm.final_history_forecast import MAX_SECONDS
from bil.models.rapm.final_history_inner_score import _pinned_bytes, _scored_points
from bil.models.rapm.final_history_inputs import HistorySource, _dates
from bil.models.rapm.final_history_outer import COHORTS
from bil.models.rapm.final_history_outer_score import FrozenOuter, verified_outer
from bil.models.spm_build import checked_file

SOURCE_STRATA = ("no_livedata", "no_datanba", "same_clock_order", "free_throw_miss")


def _game_strata(data: Path, block: FrozenOuter) -> dict[str, NDArray[np.bool_]]:
    view = block.view
    name = "game_reconciliation.parquet"
    pin = next(a["sha256"] for a in view.row_manifest["output_artifacts"] if a["filename"] == name)
    path = checked_file(data / "processed" / view.pin.label / view.pin.row_set / name, pin)
    with duckdb.connect() as db:
        games = db.execute(
            "SELECT game_id, strata FROM read_parquet(?) WHERE accepted", [str(path)]
        ).fetchall()
    strata = {game: set(flags) for game, flags in games}
    identifiers = view.data["game_id"].astype(str)
    if set(identifiers) - set(strata):
        raise ValueError("a scored game is missing from source reconciliation")
    masks = {
        tag: np.isin(identifiers, [g for g, flags in strata.items() if tag in flags])
        for tag in SOURCE_STRATA
    }
    masks["no_listed_source_or_retry_flag"] = ~np.stack(tuple(masks.values())).any(axis=0)
    return masks


def _support(folder: Path, receipt: dict[str, Any], career: str) -> tuple[Any, Any, Any]:
    pin = receipt["window_support"][career]
    with np.load(
        io.BytesIO(_pinned_bytes(folder / pin["path"], pin["sha256"])), allow_pickle=False
    ) as arrays:
        return arrays["player_id"], arrays["raw"], arrays["weighted"]


def _slices(data: Path, block: FrozenOuter, career: str) -> dict[str, Any]:
    view, receipt = block.view, block.primary
    label, row_set = view.pin.label, view.pin.row_set
    model = data / "processed" / label / row_set / "model_row.parquet"
    y, digest = _scored_points(model, view, block.cutoff, block.stop, block.role)
    primary = block.predictions["primary"]
    candidate, w2 = primary[career] - y, primary["W2-fixed"] - y
    delta = np.square(candidate) - np.square(w2)
    masks = _game_strata(data, block)
    ids, exposure, _ = _support(block.directory, receipt, career)
    pin = receipt["ratings"][career]
    with np.load(
        io.BytesIO(_pinned_bytes(block.directory / pin["path"], pin["sha256"])), allow_pickle=False
    ) as archive:
        roster = archive["player_id"]
    for i, role in enumerate(("offense", "defense")):
        players = np.column_stack([view.data[f"{role[0]}{j}"] for j in range(1, 6)])
        cold = ~np.isin(players, roster).all(axis=1)
        substantial = np.isin(players, ids[exposure[:, i] >= 250]).all(axis=1)
        masks[f"{role}_with_cold_player"] = cold
        masks[f"{role}_without_cold_player"] = ~cold
        masks[f"{role}_all_players_at_least_250"] = substantial
        masks[f"{role}_any_player_below_250"] = ~substantial
    return {
        "model_row_sha256": digest,
        "age": "unavailable: no dated age metadata in the registered inputs",
        "slices": {
            name: {
                "possessions": int(mask.sum()),
                "mse_delta_sum": float(delta[mask].sum()),
                "mae_delta_sum": float((np.abs(candidate[mask]) - np.abs(w2[mask])).sum()),
            }
            for name, mask in masks.items()
        },
    }


def _history(
    source: HistorySource,
    blocks: Sequence[FrozenOuter],
    career: str,
    pins: Mapping[tuple[str, str], str],
    check_budget: Callable[[], float],
) -> dict[str, Any]:
    half_life = int(career.removeprefix("CAREER-H"))
    cohorts = {
        (block.origin, cohort): source._years(block.view.season, cohort)
        for block in blocks
        for cohort in COHORTS
    }
    years = sorted(set().union(*cohorts.values()))
    weights: dict[str, Any] = {block.origin: {} for block in blocks}
    for year in years:
        check_budget()
        load = source._project(year, matched=True)
        days = _dates(load)
        for block in blocks:
            if not any(year in cohorts[block.origin, cohort] for cohort in COHORTS):
                continue
            age = (np.datetime64(block.cutoff) - days).astype(int)
            earlier = age > 0
            if not earlier.any():
                continue
            weight = np.zeros(age.size)
            weight[earlier] = 0.5 ** (age[earlier] / half_life)
            weights[block.origin][str(year)] = {
                role: float(weight[load.data["season_type"] == role].sum())
                for role in ("regular", "playoffs")
            }
    result: dict[str, Any] = {}
    for block in blocks:
        scores = {}
        for cohort in COHORTS:
            folder = block.directory.parent / cohort
            receipt = json.loads(_pinned_bytes(folder / "receipt.json", pins[block.origin, cohort]))
            pin = receipt["window_support"][career]
            year_weights = {
                str(year): weights[block.origin][str(year)]
                for year in cohorts[block.origin, cohort]
                if str(year) in weights[block.origin]
            }
            total = sum(sum(roles.values()) for roles in year_weights.values())
            if not np.isclose(total, pin["total_weight"], rtol=1e-12, atol=0):
                raise ValueError(f"{block.origin}/{cohort} history weight does not match fit")
            oldest, latest = int(min(year_weights)), int(max(year_weights))
            scores[cohort] = {
                "weights_by_season": year_weights,
                "oldest": oldest,
                "gaps": [year for year in range(oldest, latest) if str(year) not in year_weights],
                "rows": pin["rows"],
                "total_weight": pin["total_weight"],
                "kish_effective_rows": pin["kish_effective_rows"],
                "share_older_than_W5": pin["weight_share_older_than_w5"],
                "breadth_sufficient": pin["weight_share_older_than_w5"] >= 0.01,
                "median_weighted_role_exposure": [
                    pin["median_offense_exposure"],
                    pin["median_defense_exposure"],
                ],
            }
        result[block.origin] = scores
    return result


def score_coverage(
    data: Path,
    directory: Path,
    index_pin: str,
    fit_commit: str,
    game_report: Path,
    game_pin: str,
    output: Path,
) -> str:
    if output.exists():
        raise FileExistsError(output)
    game = json.loads(_pinned_bytes(game_report, game_pin))
    if game["fit_index_sha256"] != index_pin:
        raise ValueError("game report belongs to a different outer run")
    budget = game["budget"]
    started = perf_counter()

    def check_budget() -> float:
        seconds = budget["seconds_used"] + perf_counter() - started
        if seconds >= MAX_SECONDS:
            raise RuntimeError("coverage scoring exhausted the registered time limit")
        return float(seconds)

    with TemporaryDirectory(prefix="bil-final-history-coverage-") as temp:
        source, blocks, index, scorer = verified_outer(
            data, directory, index_pin, fit_commit, Path(temp)
        )
        if (
            budget["fits_used"] != index["budget"]["fits_used"] + 2
            or not index["budget"]["seconds_used"] <= budget["seconds_used"] < MAX_SECONDS
        ):
            raise ValueError("invalid cumulative game budget for coverage scoring")
        pins = {(r["origin"], r["cohort"]): r["receipt_sha256"] for r in index["forecasts"]}
        history = _history(source, blocks, index["career"], pins, check_budget)
        slices = {}
        for block in blocks:
            check_budget()
            slices[block.origin] = _slices(data, block, index["career"])
    write_json(
        output,
        {
            "scorer_protocol": scorer,
            "fit_index_sha256": index_pin,
            "game_sha256": game_pin,
            "career": index["career"],
            "history": history,
            "slices": slices,
            "budget": {**budget, "seconds_used": check_budget()},
        },
    )
    output.chmod(0o600)
    return sha256_file(output)
