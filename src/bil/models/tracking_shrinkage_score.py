"""Verify all retrospective forecasts before separately opening tracking score outcomes."""

from __future__ import annotations

import io
import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from typing import Any

import numpy as np

from bil.data.pilot_sources import sha256_file, write_json
from bil.models.rapm.final_history_forecast import KEYS, _forecast_keys
from bil.models.rapm.final_history_inner_score import _pinned_bytes, _scored_points
from bil.models.rapm.final_history_inputs import _subset
from bil.models.rapm.multiseason import REPO_ROOT, SeasonLoad
from bil.models.rapm.targets import verify_protocol
from bil.models.spm_build import Labels, load_labels, read_json, target_inputs
from bil.models.spm_evaluation import lookup, minutes_bands
from bil.models.tracking_shrinkage import HALF_LIVES, PSEUDO_EXPOSURE
from bil.models.tracking_shrinkage_fit import SCORE_MODELS, TRACKING_MANIFEST, tracking_reference
from bil.models.tracking_shrinkage_run import PROTOCOL, PROTOCOL_SHA256, REGULAR, _load
from bil.models.tracking_spm import EVALUATED, REFERENCE

ARMS = (*SCORE_MODELS, REGULAR)
CONTRASTS = tuple((a, "box") for a in ARMS if a != "box") + (("shrunk", "unshrunk"),)


@dataclass(frozen=True)
class FrozenSeason:
    season: int
    opening: date
    view: SeasonLoad
    court: dict[str, Any]
    players: dict[str, Any]


def _archive(path: Path, pin: str) -> dict[str, Any]:
    with np.load(io.BytesIO(_pinned_bytes(path, pin)), allow_pickle=False) as data:
        return {name: data[name] for name in data.files}


def _verify(
    processed: Path,
    run: Path,
    index: dict[str, Any],
    temp: Path,
    calendar: dict[int, tuple[date, date]],
) -> list[FrozenSeason]:
    if set(index["folds"]) != {str(year) for year in EVALUATED}:
        raise ValueError("tracking index does not contain the four registered folds")
    result = []
    seen: set[str] = set()
    for year in EVALUATED:
        r = index["folds"][str(year)]
        opening = calendar[year][0]
        if r["opening"] != opening.isoformat() or date.fromisoformat(r["cutoff"]) > opening:
            raise ValueError(f"{year} forecast cutoff differs from the pinned calendar")
        directory = run / f"{REFERENCE}-{year}"
        pins = r["inputs_sha256"]
        files = {"court.npz", "opening.npz", "training.npz", "dated-support.npz", "fits.json"}
        if set(pins) != files or not 0 <= r["anchor_max_abs_prediction_gap"] <= 1e-9:
            raise ValueError(f"{year} fit did not record the registered archive parity and outputs")
        for name in files - {"court.npz", "opening.npz"}:
            _pinned_bytes(directory / name, pins[name])
        archive = _archive(directory / "court.npz", pins["court.npz"])
        player = _archive(directory / "opening.npz", pins["opening.npz"])
        view = _load(processed, year, temp, earlier=False)
        keys = _forecast_keys({name: archive[name] for name in KEYS}, opening)
        games = set(view.data["game_id"].astype(str))
        n = keys["game_id"].size
        identity = player["players"]
        model_pin = next(
            a["sha256"]
            for a in view.row_manifest["output_artifacts"]
            if a["filename"] == "model_row.parquet"
        )
        if (
            games & seen
            or "model_points" in view.data
            or view.pin.row_manifest_sha256 != r["row_manifest"]
            or model_pin != r["model_row_sha256"]
            or n != r["rows"]
            or len(archive) != len(KEYS) + len(ARMS) + 1
            or any(not np.array_equal(keys[name], view.data[name]) for name in KEYS)
            or archive["tracked"].shape != (n,)
            or np.any(~np.isin(archive["tracked"], np.arange(6)))
            or any(archive[a].shape != (n,) or not np.isfinite(archive[a]).all() for a in ARMS)
            or identity.ndim != 1
            or identity.dtype.kind not in "iu"
            or not np.all(np.diff(identity) > 0)
            or any(
                player[a].shape != (len(identity), 2) or not np.isfinite(player[a]).all()
                for a in ARMS
            )
            or player["cold"].shape != (2,)
            or not np.isfinite(player["cold"]).all()
            or player["tracking_complete"].shape != identity.shape
            or player["minutes"].shape != identity.shape
        ):
            raise ValueError(f"{year} forecasts are incompatible with the exact registered keys")
        seen.update(games)
        result.append(FrozenSeason(year, opening, view, archive, player))
    return result


def _paired(a: Any, b: Any, labels: Any, *, rmse: bool = False) -> dict[str, Any]:
    _, groups = np.unique(labels, return_inverse=True)
    counts = np.bincount(groups)
    rank = counts.size
    picks = np.random.default_rng(221).integers(0, rank, size=(2000, rank))
    denominator = counts[picks].sum(axis=1)
    first = np.bincount(groups, weights=a)[picks].sum(axis=1) / denominator
    second = np.bincount(groups, weights=b)[picks].sum(axis=1) / denominator
    point = np.sqrt(a.mean()) - np.sqrt(b.mean()) if rmse else a.mean() - b.mean()
    values = np.sqrt(first) - np.sqrt(second) if rmse else first - second
    return {"delta": float(point), "ci95": np.percentile(values, [2.5, 97.5]).tolist()}


def _court_summary(rows: list[dict[str, Any]], key: str = "all") -> dict[str, Any]:
    def field(name: str) -> Any:
        return np.concatenate([row[name] for row in rows])

    mask = {
        "all": np.ones(len(field("y")), dtype=bool),
        "all_five_tracked": field("tracked") == 5,
        "fallback": field("tracked") < 5,
    }[key]
    if not mask.any():
        return {"possessions": 0}
    game = field("game_id")[mask].astype(str)
    offense = field("offense_team_id")[mask].astype(str)
    week = (field("game_date")[mask].astype("datetime64[D]").astype(np.int64) + 3) // 7
    _, pos, team = np.unique(
        np.char.add(np.char.add(game, ":"), offense), return_index=True, return_inverse=True
    )
    y = field("y")[mask]
    residual = {arm: (field(arm)[mask] - y) / 100 for arm in ARMS}
    losses = {a: err**2 for a, err in residual.items()}
    team_losses = {a: np.bincount(team, weights=err) ** 2 for a, err in residual.items()}
    return {
        "possessions": len(y),
        "games": np.unique(game).size,
        "arms": {
            a: {
                "mse": float(losses[a].mean()),
                "team_game_rmse": float(np.sqrt(team_losses[a].mean())),
            }
            for a in ARMS
        },
        "pairs": {
            f"{a} vs {b}": {
                "mse_game": _paired(losses[a], losses[b], game),
                "mse_week": _paired(losses[a], losses[b], week),
                "team_rmse_game": _paired(team_losses[a], team_losses[b], game[pos], rmse=True),
                "team_rmse_week": _paired(team_losses[a], team_losses[b], week[pos], rmse=True),
            }
            for a, b in CONTRASTS
        },
    }


def _player_rows(block: FrozenSeason, truth: Labels) -> dict[str, Any]:
    opening = block.players
    available = dict(
        sorted(
            (p, label)
            for (year, p), label in truth.items()
            if year == block.season and label.enough()
        )
    )
    if not available:
        raise ValueError("K0 has no eligible players")
    players = np.asarray(list(available), dtype=np.int64)
    index = lookup(opening["players"], players)
    actual = np.asarray([label.values for label in available.values()])
    exposure = np.asarray([min(label.exposure) for label in available.values()])
    errors = {}
    for arm in ARMS:
        prediction = np.vstack((opening[arm], opening["cold"]))[index]
        delta = prediction - actual
        errors[arm] = np.column_stack((delta[:, 1], delta.sum(axis=1)))
    mins = np.append(opening["minutes"], np.nan)[index]
    baseline_defense = np.append(opening["box"][:, 1], opening["cold"][1])[index]
    known = index < len(opening["players"])
    masks = {
        "all": np.ones(players.size, dtype=bool),
        "complete_tracking": np.append(opening["tracking_complete"], False)[index],
        "missing_opening_history": ~known,
        "defense_top_fifth": known & (baseline_defense >= np.quantile(opening["box"][:, 1], 0.8)),
        "target_exposure_250_to_999": exposure < 1000,
        "target_exposure_1000_plus": exposure >= 1000,
        **{f"minutes_{name}": mask for name, mask in minutes_bands(mins).items()},
    }
    return {"players": players, "errors": errors, "masks": masks}


def _player_pool(rows: list[dict[str, Any]]) -> dict[str, Any]:
    output: dict[str, Any] = {}
    for slice_name in rows[0]["masks"]:
        mask = np.concatenate([row["masks"][slice_name] for row in rows])
        key = np.concatenate([row["players"] for row in rows])[mask]
        if not len(key):
            output[slice_name] = {"player_seasons": 0, "unique_players": 0}
            continue
        sq = {a: np.concatenate([row["errors"][a] for row in rows])[mask] ** 2 for a in ARMS}
        output[slice_name] = {
            "player_seasons": len(key),
            "unique_players": np.unique(key).size,
            "rmse": {a: np.sqrt(v.mean(axis=0)).tolist() for a, v in sq.items()},
            "roles": ["defense", "total"],
            "pairs": {
                f"{a} vs {b}": {
                    role: _paired(sq[a][:, i], sq[b][:, i], key, rmse=True)
                    for i, role in enumerate(("defense", "total"))
                }
                for a, b in CONTRASTS
            },
        }
    return output


def score_tracking_trial(
    data: Path, run: Path, index_pin: str, fit_commit: str, output: Path
) -> str:
    if output.exists():
        raise FileExistsError(output)
    started = perf_counter()
    scorer = verify_protocol(REPO_ROOT / PROTOCOL, PROTOCOL_SHA256, REPO_ROOT)
    index = json.loads(_pinned_bytes(run / "index.json", index_pin))
    processed = data / "processed"
    original, _ = tracking_reference(processed)
    target_dir, reg, frozen, calendar, target_pins = target_inputs(processed)
    if (
        index["protocol"] != {**scorer, "head_commit": fit_commit}
        or index["tracking_reference_sha256"] != TRACKING_MANIFEST
        or index["target_pins"] != target_pins
        or index["evidence_tier"] != "retrospective"
        or index["pseudo_exposure"] != PSEUDO_EXPOSURE.tolist()
        or index["recency_half_life_days"] != HALF_LIVES.tolist()
    ):
        raise ValueError("tracking run differs from the reviewed fit and registered sources")
    for fold in reg[REFERENCE]["folds"]:
        r = index["folds"][str(fold["evaluation_season"])]
        origin = fold["training_target_set"]
        if r["origin"] != origin or r["cutoff"] != frozen[origin]["cutoff"]:
            raise ValueError(
                "the forecast archive does not match the exact registered tracking fit origins"
            )
    with TemporaryDirectory(prefix="bil-tracking-score-") as temp:
        blocks = _verify(processed, run, index, Path(temp), calendar)

    # Recompute the archive anchor before constructing new scores or opening K0 labels.
    # Its official outcomes are the same pinned rows that the new forecasts will score.
    points_by_year = {}
    original_errors: list[Any] = []
    for block in blocks:
        view = block.view
        positions = np.empty(len(view.data["game_id"]))
        for role in ("regular", "playoffs"):
            mask = view.data["season_type"] == role
            path = processed / view.pin.label / view.pin.row_set / "model_row.parquet"
            points, digest = _scored_points(path, _subset(view, mask), block.opening, None, role)
            if digest != index["folds"][str(block.season)]["model_row_sha256"]:
                raise ValueError("scored model rows changed since the fit")
            positions[mask] = points
        points_by_year[block.season] = positions
        with np.load(
            original / f"{REFERENCE}-{block.season}" / "court_predictions.npz", allow_pickle=False
        ) as archive:
            original_errors.append(
                ((archive["points_per_100"][:, 1:3] - positions[:, None]) / 100) ** 2
            )
    original_mse = np.concatenate(original_errors).mean(axis=0)
    old = read_json(original / "results.json")["court_pool"]["all"]["mse"]
    if not np.allclose(
        original_mse, [old["context_full"], old["context_full_tracking"]], rtol=1e-9, atol=0
    ):
        raise ValueError("archived #38 pooled possession anchor no longer reproduces")
    truth = load_labels(target_dir / "evaluation_labels.csv", evaluation=True)[
        reg[REFERENCE]["outer_seasons_use"]
    ]
    player = [_player_rows(block, truth) for block in blocks]
    court: dict[str, dict[str, Any]] = {"regular": {}, "playoffs": {}}
    coverage = {}
    for block in blocks:
        view = block.view
        year = str(block.season)
        source = index["source_receipts"][year]["tracking"]
        linked = sum(source["linked_defender_games"].values())
        eligible = sum(source["positive_minute_box_appearances"].values())
        if not 0 <= linked <= eligible or eligible == 0:
            raise ValueError(f"{year} has invalid tracking coverage counts")
        coverage[year] = {
            "linked_defender_games": linked,
            "positive_minute_box_appearances": eligible,
            "coverage": linked / eligible,
            "meets_98_percent": linked / eligible >= 0.98,
            "quality_drops": source["dropped"],
        }
        for role in court:
            mask = view.data["season_type"] == role
            court[role][year] = {
                **{a: block.court[a][mask] for a in (*ARMS, "tracked")},
                **{
                    key: view.data[key][mask] for key in ("game_id", "game_date", "offense_team_id")
                },
                "y": points_by_year[block.season][mask],
            }
    scored = {
        role: {
            **{year: _court_summary([rows]) for year, rows in folds.items()},
            "pooled": {
                group: _court_summary(list(folds.values()), group)
                for group in ("all", "all_five_tracked", "fallback")
            },
        }
        for role, folds in court.items()
    }
    write_json(
        output,
        {
            "scorer_protocol": scorer,
            "fit_index_sha256": index_pin,
            "archived_possession_mse": original_mse.tolist(),
            "linked_tracking_coverage": coverage,
            "court": scored,
            "players": {
                "pooled": _player_pool(player),
                **{
                    str(b.season): _player_pool([row])
                    for b, row in zip(blocks, player, strict=True)
                },
            },
            "seconds": perf_counter() - started,
        },
    )
    output.chmod(0o600)
    return sha256_file(output)
