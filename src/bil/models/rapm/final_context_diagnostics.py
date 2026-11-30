"""Apply the archived K0 and pregame score contracts to the #223 frozen fits."""

from __future__ import annotations

import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bil.data.pilot_sources import sha256_file, write_json
from bil.models.rapm.final_context_run import MAX_FITS, MAX_SECONDS
from bil.models.rapm.final_context_score import verified_context
from bil.models.rapm.final_history_inner_score import _pinned_bytes
from bil.models.rapm.final_history_outer_games import score_games
from bil.models.rapm.final_history_outer_score import FrozenOuter
from bil.models.rapm.final_history_player_score import ROLES, _with_total, score_players

REFERENCE = "rolling_offset"


def score_context_diagnostics(
    data: Path,
    directory: Path,
    index_pin: str,
    fit_commit: str,
    possession_pin: str,
) -> tuple[str, str, str]:
    """Run the disjoint player diagnostic, official pregame replay and rating comparison."""
    players = directory / "players.json"
    games = directory / "games.json"
    stability = directory / "rating-stability.json"
    if any(
        path.exists() for path in (players, games, stability, directory / "game-forecasts.json")
    ):
        raise FileExistsError("context diagnostic outputs already exist")
    player_pin = score_players(
        data,
        directory,
        index_pin,
        fit_commit,
        directory / "possessions.json",
        possession_pin,
        players,
        verify_archive=verified_context,
        reference=REFERENCE,
        max_fits=MAX_FITS,
        max_seconds=MAX_SECONDS,
    )
    game_pin = score_games(
        data,
        directory,
        index_pin,
        fit_commit,
        players,
        player_pin,
        games,
        verify_archive=verified_context,
        reference=REFERENCE,
        candidate="joint_context",
        max_seconds=MAX_SECONDS,
    )
    return (
        player_pin,
        game_pin,
        _score_stability(data, directory, index_pin, fit_commit, game_pin, stability),
    )


def _snapshot(block: FrozenOuter, arm: str) -> tuple[NDArray[np.int64], NDArray[np.float64]]:
    pin = block.primary["ratings"][arm]
    content = _pinned_bytes(block.directory / pin["path"], pin["sha256"])
    with np.load(io.BytesIO(content), allow_pickle=False) as rating:
        support = rating["exposure"] >= 1000
        return rating["player_id"][support], _with_total(
            (rating["prior"] + rating["deviation"])[support]
        )


def _rating_deltas(block: FrozenOuter) -> dict[str, Any]:
    ids, reference = _snapshot(block, REFERENCE)
    result = {}
    for arm in block.primary["ratings"]:
        if arm == REFERENCE:
            continue
        other, ratings = _snapshot(block, arm)
        common, i, j = np.intersect1d(ids, other, return_indices=True)
        if common.size < 2:
            raise ValueError(f"{block.origin}/{arm} has no supported common rating cohort")
        base, model = reference[i], ratings[j]
        delta = model - base
        result[arm] = {
            "players": common.size,
            "roles": {
                role: {
                    "mean_shift": float(np.mean(d)),
                    "rms_change": float(np.sqrt(np.mean(d**2))),
                    "centered_rms_change": float(np.std(d)),
                    "correlation": float(np.corrcoef(a, b)[0, 1])
                    if np.std(a) and np.std(b)
                    else None,
                }
                for role, (a, b, d) in zip(
                    ROLES, zip(base.T, model.T, delta.T, strict=True), strict=True
                )
            },
        }
    return result


def _score_stability(
    data: Path, directory: Path, index_pin: str, fit_commit: str, game_pin: str, output: Path
) -> str:
    started = perf_counter()
    game = json.loads(_pinned_bytes(directory / "games.json", game_pin))
    if game["fit_index_sha256"] != index_pin or game["reference"] != REFERENCE:
        raise ValueError("game report belongs to a different context run")
    budget = game["budget"]
    with TemporaryDirectory(prefix="bil-final-context-stability-") as tmp:
        _, blocks, index, scorer = verified_context(
            data, directory, index_pin, fit_commit, Path(tmp)
        )
        if (
            budget["fits_used"] != index["budget"]["fits_used"] + 2
            or not index["budget"]["seconds_used"] <= budget["seconds_used"] < MAX_SECONDS
        ):
            raise ValueError("invalid context game resource receipt")
        results = {block.origin: _rating_deltas(block) for block in blocks}
    elapsed = budget["seconds_used"] + perf_counter() - started
    if elapsed >= MAX_SECONDS:
        raise RuntimeError("context rating stability checks exhausted the registered time limit")
    write_json(
        output,
        {
            "scorer_protocol": scorer,
            "fit_index_sha256": index_pin,
            "game_sha256": game_pin,
            "reference": REFERENCE,
            "results": results,
            "budget": {**budget, "seconds_used": elapsed},
        },
    )
    output.chmod(0o600)
    return sha256_file(output)
