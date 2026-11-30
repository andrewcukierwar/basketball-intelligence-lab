"""Score opening ratings against matched disjoint same-season K0 player ratings."""

from __future__ import annotations

import io
import json
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bil.data.pilot_sources import sha256_file, write_json
from bil.models.rapm.baseline import _peak_memory_mib
from bil.models.rapm.final_history_forecast import MAX_RSS_MIB, MAX_SECONDS
from bil.models.rapm.final_history_inner_score import _pinned_bytes, _scored_points
from bil.models.rapm.final_history_inputs import _forecast
from bil.models.rapm.final_history_outer_score import ArchiveVerifier, FrozenOuter, verified_outer
from bil.models.rapm.final_history_run import MAX_FITS
from bil.models.rapm.multiseason import assemble, build_matrix
from bil.models.rapm.targets import fit_joint

ROLES = ("offense", "defense", "total")
MIN_POSSESSIONS = 250


def _ratings(block: FrozenOuter, arm: str, cohort: NDArray[np.int64]) -> NDArray[np.float64]:
    pin = block.primary["ratings"][arm]
    with np.load(
        io.BytesIO(_pinned_bytes(block.directory / pin["path"], pin["sha256"])), allow_pickle=False
    ) as data:
        ids = data["player_id"]
        prior, deviation, cold = data["prior"], data["deviation"], data["cold"]
        if (
            ids.ndim != 1
            or ids.dtype.kind not in "iu"
            or not np.all(np.diff(ids) > 0)
            or prior.shape != (ids.size, 2)
            or deviation.shape != prior.shape
            or cold.shape != (2,)
            or not np.isfinite(prior + deviation).all()
            or not np.isfinite(cold).all()
        ):
            raise ValueError(f"{block.origin}/{arm} opening ratings have invalid fields")
        result = np.broadcast_to(cold, (cohort.size, 2)).copy()
        index = np.searchsorted(ids, cohort)
        inside = index < ids.size
        inside[inside] = ids[index[inside]] == cohort[inside]
        result[inside] = prior[index[inside]] + deviation[index[inside]]
    return result


def _with_total(roles: NDArray[np.float64]) -> NDArray[np.float64]:
    return np.column_stack((roles, roles.sum(axis=1)))


def _player_intervals(
    ids: NDArray[np.int64], candidate: NDArray[np.float64], reference: NDArray[np.float64]
) -> dict[str, Any]:
    players, cluster = np.unique(ids, return_inverse=True)
    n = players.size
    draws = np.random.default_rng(2023).integers(0, n, size=(2000, n))
    count = np.bincount(cluster)[draws].sum(axis=1)
    result = {}
    for i, role in enumerate(ROLES):
        a, b = np.square(candidate[:, i]), np.square(reference[:, i])
        a_draw = np.bincount(cluster, weights=a)[draws].sum(axis=1) / count
        b_draw = np.bincount(cluster, weights=b)[draws].sum(axis=1) / count
        result[role] = {
            "rmse_delta": float(np.sqrt(a.mean()) - np.sqrt(b.mean())),
            "ci95_player": np.percentile(np.sqrt(a_draw) - np.sqrt(b_draw), [2.5, 97.5]).tolist(),
        }
    return result


def _summarize(
    ids: NDArray[np.int64],
    centered: Mapping[str, NDArray[np.float64]],
    raw: Mapping[str, NDArray[np.float64]],
    reference: str = "W2-fixed",
) -> dict[str, Any]:
    return {
        "player_seasons": ids.size,
        "unique_players": np.unique(ids).size,
        "arms": {
            arm: {
                "centered_rmse": dict(
                    zip(ROLES, np.sqrt(np.square(error).mean(axis=0)).tolist(), strict=True)
                ),
                "raw_mean_error": dict(zip(ROLES, raw[arm].mean(axis=0).tolist(), strict=True)),
                "raw_rmse": dict(
                    zip(ROLES, np.sqrt(np.square(raw[arm]).mean(axis=0)).tolist(), strict=True)
                ),
            }
            for arm, error in centered.items()
        },
        f"pairs_vs_{reference.replace('-', '_')}": {
            arm: _player_intervals(ids, error, centered[reference])
            for arm, error in centered.items()
            if arm != reference
        },
    }


def score_players(
    data: Path,
    directory: Path,
    index_pin: str,
    fit_commit: str,
    possession_report: Path,
    possession_pin: str,
    output: Path,
    *,
    verify_archive: ArchiveVerifier = verified_outer,
    reference: str = "W2-fixed",
    max_fits: int = MAX_FITS,
    max_seconds: float = MAX_SECONDS,
) -> str:
    """Use the previously scored possession budget and the exact frozen opening forecast archive."""
    if output.exists():
        raise FileExistsError(output)
    started = perf_counter()
    possession = json.loads(_pinned_bytes(possession_report, possession_pin))
    if possession["fit_index_sha256"] != index_pin:
        raise ValueError("possession report belongs to a different outer run")
    budget = possession["budget"]
    summaries = {}
    ids_by_year = []
    raw_by_year = []
    errors_by_year = []
    with TemporaryDirectory(prefix="bil-final-history-players-") as temp:
        source, blocks, index, scorer = verify_archive(
            data, directory, index_pin, fit_commit, Path(temp)
        )
        if (
            budget["fits_used"] != index["budget"]["fits_used"]
            or budget["fits_used"] + 2 > max_fits
            or not index["budget"]["seconds_used"] <= budget["seconds_used"] < max_seconds
        ):
            raise RuntimeError("insufficient registered budget for both K0 solves")
        for block in (b for b in blocks if b.origin.endswith("-R1")):
            if budget["seconds_used"] + perf_counter() - started >= max_seconds:
                raise RuntimeError("player scoring exhausted the registered time budget")
            view = _forecast(
                source._project(block.view.season, matched=True), block.cutoff, None, "regular"
            )
            label, row_set = view.pin.label, view.pin.row_set
            path = data / "processed" / label / row_set / "model_row.parquet"
            points, digest = _scored_points(path, view, block.cutoff, None)
            rows = assemble(
                [replace(view, data={**view.data, "model_points": np.zeros(points.size)})]
            )
            design = build_matrix(rows.offense, rows.defense)
            index_all = np.arange(points.size, dtype=np.int64)
            k0, _ = fit_joint(
                design, index_all, points, np.ones(points.size), rows.context, 2000, 4000
            )
            if not k0.info["converged"] or _peak_memory_mib() > MAX_RSS_MIB:
                raise RuntimeError("K0 did not converge within the registered memory budget")
            exposure = np.asarray(design.on_court.sum(axis=0)).reshape((2, -1)).T
            eligible = (exposure >= MIN_POSSESSIONS).all(axis=1)
            players = np.asarray(design.player_ids)[eligible]
            if players.size == 0:
                raise ValueError("no common K0 player cohort met both exposure thresholds")
            target = k0.effects.reshape((2, -1)).T[eligible]
            scores = {
                arm: _ratings(block, arm, players) - target
                for arm in block.predictions["primary"]
                if not arm.startswith("hybrid-source-")
            }
            raw = {arm: _with_total(error) for arm, error in scores.items()}
            centered = {
                arm: _with_total(error - error.mean(axis=0)) for arm, error in scores.items()
            }
            summaries[str(view.season)] = {
                **_summarize(players, centered, raw, reference),
                "model_row_sha256": digest,
                "regular_possessions": points.size,
                "solver": k0.info,
            }
            ids_by_year.append(players)
            raw_by_year.append(raw)
            errors_by_year.append(centered)
    arms = errors_by_year[0]
    pooled = _summarize(
        np.concatenate(ids_by_year),
        {arm: np.concatenate([season[arm] for season in errors_by_year]) for arm in arms},
        {arm: np.concatenate([season[arm] for season in raw_by_year]) for arm in arms},
        reference,
    )
    seconds = budget["seconds_used"] + perf_counter() - started
    if seconds >= max_seconds:
        raise RuntimeError("player scoring exhausted the registered time budget")
    write_json(
        output,
        {
            "scorer_protocol": scorer,
            "fit_index_sha256": index_pin,
            "possession_sha256": possession_pin,
            **({"career": index["career"]} if "career" in index else {"reference": reference}),
            "seasons": summaries,
            "pooled": pooled,
            "budget": {
                "seconds_used": seconds,
                "fits_used": budget["fits_used"] + len(ids_by_year),
            },
        },
    )
    output.chmod(0o600)
    return sha256_file(output)
