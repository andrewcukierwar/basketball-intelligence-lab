"""Score held-out #223 forecasts after verifying every frozen prediction and key."""

from __future__ import annotations

import io
import json
from collections.abc import Sequence
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from typing import Any

import duckdb
import numpy as np
from numpy.typing import NDArray

from bil.data.pilot_sources import sha256_file, write_json
from bil.models.rapm.final_context_masks import garbage_time, scored_action_flags
from bil.models.rapm.final_context_run import (
    MAX_SECONDS,
    OMISSIONS,
    PROTOCOL,
    PROTOCOL_SHA256,
    REGIMES,
    TREATMENTS,
)
from bil.models.rapm.final_history_forecast import KEYS, _forecast_keys
from bil.models.rapm.final_history_incumbent import OUTER_ORIGINS
from bil.models.rapm.final_history_inner_score import _pinned_bytes, _scored_points
from bil.models.rapm.final_history_inputs import REGISTRATION_SHA256, HistorySource, _forecast
from bil.models.rapm.final_history_outer_score import FrozenOuter, _intervals
from bil.models.rapm.final_history_run import PREFLIGHT_PINS
from bil.models.rapm.multiseason import (
    CONTEXT_COLUMNS,
    REPO_ROOT,
    SeasonLoad,
    pre_possession_features,
    team_game_rmse,
)
from bil.models.rapm.targets import verify_protocol
from bil.models.spm_build import checked_file

ARMS = {
    *TREATMENTS,
    *(f"{regime}__{arm}" for regime in REGIMES[1:] for arm in TREATMENTS),
    *(f"joint_context__without_{feature}" for feature in OMISSIONS),
}
PAIRS = (
    (
        ("rolling_offset", "no_context"),
        ("joint_context", "rolling_offset"),
        ("frozen_offset", "rolling_offset"),
    )
    + tuple((f"joint_context__without_{feature}", "joint_context") for feature in OMISSIONS)
    + tuple(
        (f"{regime}__{candidate}", f"{regime}__{reference}")
        for regime in REGIMES[1:]
        for candidate, reference in (
            ("rolling_offset", "no_context"),
            ("joint_context", "rolling_offset"),
            ("frozen_offset", "rolling_offset"),
        )
    )
)


def verified_context(
    data: Path, directory: Path, index_pin: str, fit_commit: str, temp: Path
) -> tuple[HistorySource, list[FrozenOuter], dict[str, Any], dict[str, Any]]:
    scorer = verify_protocol(REPO_ROOT / PROTOCOL, PROTOCOL_SHA256, REPO_ROOT)
    protocol = {**scorer, "head_commit": fit_commit}
    index = json.loads(_pinned_bytes(directory / "index.json", index_pin))
    if (
        index["protocol"] != protocol
        or index["registration_sha256"] != REGISTRATION_SHA256
        or tuple(r["origin"] for r in index["forecasts"]) != OUTER_ORIGINS
        or index["budget"]["fits_used"] != (len(OUTER_ORIGINS) + 1) * len(ARMS)
        or not 0 < index["budget"]["seconds_used"] < MAX_SECONDS
    ):
        raise ValueError("context index differs from the registered trial or resource limits")
    source = HistorySource(data, temp)
    seasons: dict[int, SeasonLoad] = {}
    blocks = []
    previous = None
    seen: set[str] = set()
    for record in index["forecasts"]:
        origin = record["origin"]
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
        folder = directory / origin
        pin = record["receipt_sha256"]
        r = json.loads(_pinned_bytes(folder / "receipt.json", pin))
        fields = r["inputs"]
        if (
            games & seen
            or "model_points" in view.data
            or r["origin"] != origin
            or r["cutoff"] != cutoff.isoformat()
            or fields["protocol"] != protocol
            or fields["preflight"] != PREFLIGHT_PINS
            or fields["registration_sha256"] != REGISTRATION_SHA256
            or fields["previous"] != previous
            or fields["replay"]
            or set(r["specifications"]) != ARMS
            or set(r["ratings"]) != ARMS
        ):
            raise ValueError(f"{origin} is outside the registered context forecast chain")
        previous = pin
        seen.update(games)
        for metadata in (*r["ratings"].values(), *r["window_support"].values()):
            checked_file(folder / metadata["path"], metadata["sha256"])
        with np.load(
            io.BytesIO(_pinned_bytes(folder / "predictions.npz", r["predictions_sha256"])),
            allow_pickle=False,
        ) as archive:
            if len(archive.files) != len(KEYS) + len(ARMS) or set(archive.files) != ARMS | set(
                KEYS
            ):
                raise ValueError(f"{origin} forecasts have unexpected fields")
            keys = _forecast_keys({key: archive[key] for key in KEYS}, cutoff)
            predictions = {arm: archive[arm] for arm in sorted(ARMS)}
        n = len(view.data["game_id"])
        if (
            n != r["possessions"]
            or any(not np.array_equal(keys[k], view.data[k]) for k in KEYS)
            or any(
                p.shape != (n,) or p.dtype.kind != "f" or not np.isfinite(p).all()
                for p in predictions.values()
            )
        ):
            raise ValueError(f"{origin} forecasts differ from exact canonical keys")
        blocks.append(
            FrozenOuter(origin, cutoff, stop, role, view, {"primary": predictions}, folder, r)
        )
    opening = blocks[0].primary
    replay = json.loads(
        _pinned_bytes(directory / "opening-replay" / "receipt.json", index["opening_replay_sha256"])
    )
    if (
        replay["origin"] != opening["origin"]
        or replay["inputs"]["protocol"] != protocol
        or not replay["inputs"]["replay"]
        or replay["inputs"]["previous"] != previous
        or replay["predictions_sha256"] != opening["predictions_sha256"]
        or replay["ratings"] != opening["ratings"]
    ):
        raise ValueError("context replay differs from the frozen opening forecast")
    return source, blocks, index, scorer


def _venue_flags(data: Path, block: FrozenOuter) -> NDArray[np.bool_]:
    view = block.view
    name = "game_reconciliation.parquet"
    digest = next(
        a["sha256"] for a in view.row_manifest["output_artifacts"] if a["filename"] == name
    )
    path = checked_file(data / "processed" / view.pin.label / view.pin.row_set / name, digest)
    with duckdb.connect() as db:
        tagged = db.execute(
            "SELECT game_id FROM read_parquet(?) WHERE accepted AND list_contains(strata, 'v2_home_designation')",
            [str(path)],
        ).fetchall()
    return np.isin(view.data["game_id"], [game for (game,) in tagged])


def _metrics(
    blocks: Sequence[FrozenOuter],
    scored: dict[str, dict[str, Any]],
    eligible_slices: set[str] | None = None,
) -> dict[str, Any]:
    y = np.concatenate([scored[b.origin]["points"] for b in blocks])
    actions, ending, garbage, v2 = (
        np.concatenate([scored[b.origin][key] for b in blocks])
        for key in ("no_action", "period_end", "garbage", "v2")
    )
    game, offense, days, home, margin, late, unknown = (
        np.concatenate([b.view.data[key] for b in blocks])
        for key in (
            "game_id",
            "offense_team_id",
            "game_date",
            "offense_home",
            "home_before",
            "period",
            "neutral_unknown",
        )
    )
    away_score = np.concatenate([b.view.data["away_before"] for b in blocks])
    context_late = np.concatenate([scored[b.origin]["context_late"] for b in blocks])
    game = game.astype(str)
    team = np.unique(np.char.add(np.char.add(game, ":"), offense.astype(str)), return_inverse=True)[
        1
    ]
    week = (days.astype("datetime64[D]").astype(np.int64) + 3) // 7
    seasons = np.concatenate([b.view.data["season_start_year"] for b in blocks])
    predictions = {
        arm: np.concatenate([b.predictions["primary"][arm] for b in blocks]) for arm in sorted(ARMS)
    }
    squared = {arm: (forecast - y) ** 2 for arm, forecast in predictions.items()}
    absolute = {arm: np.abs(forecast - y) for arm, forecast in predictions.items()}
    slices = {
        "action_competitive": ~actions & ~garbage,
        "action_garbage": ~actions & garbage,
        "no_action_competitive": actions & ~garbage,
        "no_action_garbage": actions & garbage,
        "period_end_start": ending,
        "v2_home_designation": v2,
        "excluding_v2_designations": ~v2,
        "home_offense": home.astype(bool),
        "away_offense": ~home.astype(bool),
        "unknown_venue": unknown.astype(bool),
        "late_close": context_late
        & (np.abs(margin.astype(float) - away_score.astype(float)) <= 5)
        & (late >= 4),
    }
    for label in (
        "offense_cold",
        "defense_cold",
        "offense_exposure_lt_1000",
        "defense_exposure_lt_1000",
        "no_livedata",
    ):
        flagged = np.concatenate([scored[b.origin][label] for b in blocks])
        slices[label], slices[f"without_{label}"] = flagged, ~flagged
    if eligible_slices is None:
        eligible_slices = {
            label
            for label, include in slices.items()
            if all(
                np.unique(game[include & (seasons == year)]).size >= 100
                and np.unique(week[include & (seasons == year)]).size >= 8
                for year in (2023, 2024)
            )
        }
    pairs = {}
    for arm, ref in PAIRS:
        delta = squared[arm] - squared[ref]
        detail = {}
        for label, include in slices.items():
            n = int(include.sum())
            ngame = np.unique(game[include]).size
            nweek = np.unique(week[include]).size
            summary: dict[str, Any] = {
                "possessions": n,
                "games": ngame,
                "weeks": nweek,
                "mse_contribution": float(delta[include].sum() / len(delta)),
            }
            if n:
                summary["mse"] = (
                    _intervals(delta[include], game[include], week[include])
                    if label in eligible_slices
                    else {"delta": float(delta[include].mean())}
                )
            detail[label] = summary
        pairs[f"{arm} vs {ref}"] = {
            "mse": _intervals(delta, game, week),
            "mae": _intervals(absolute[arm] - absolute[ref], game, week),
            "slices": detail,
        }
    return {
        "eligible_inference_slices": sorted(eligible_slices),
        "possessions": y.size,
        "games": np.unique(game).size,
        "weeks": np.unique(week).size,
        "arms": {
            name: {
                "mse": float(squared[name].mean()),
                "mae": float(absolute[name].mean()),
                "team_game_rmse": team_game_rmse(team, y, pred),
            }
            for name, pred in predictions.items()
        },
        "pairs": pairs,
    }


def score_context_possessions(
    data: Path, directory: Path, index_pin: str, fit_commit: str, output: Path
) -> str:
    if output.exists():
        raise FileExistsError(output)
    started = perf_counter()
    with TemporaryDirectory(prefix="bil-fixed-w2-context-score-") as tmp:
        _, blocks, index, scorer = verified_context(
            data, directory, index_pin, fit_commit, Path(tmp)
        )
    charged = index["budget"]["seconds_used"]
    scores = {}
    outcomes = {}
    for block in blocks:
        if charged + perf_counter() - started >= MAX_SECONDS:
            raise RuntimeError("context possession scoring exhausted the time budget")
        view = block.view
        path = data / "processed" / view.pin.label / view.pin.row_set / "model_row.parquet"
        y, outcomes[block.origin] = _scored_points(path, view, block.cutoff, block.stop, block.role)
        no_action, period_end = scored_action_flags(data, view, block.cutoff)
        late = pre_possession_features(view.data)[
            :, CONTEXT_COLUMNS.index("final_two_minutes")
        ].astype(bool)
        scores[block.origin] = {
            "points": y,
            "no_action": no_action,
            "period_end": period_end,
            "garbage": garbage_time(view),
            "v2": _venue_flags(data, block),
            "context_late": late,
            "no_livedata": np.isin(view.data["game_id"], sorted(view.no_livedata_games)),
        }
        rating_pin = block.primary["ratings"]["rolling_offset"]
        with np.load(
            io.BytesIO(_pinned_bytes(block.directory / rating_pin["path"], rating_pin["sha256"])),
            allow_pickle=False,
        ) as rating:
            roster = rating["player_id"]
        support_pin = block.primary["window_support"]["W2"]
        with np.load(
            io.BytesIO(_pinned_bytes(block.directory / support_pin["path"], support_pin["sha256"])),
            allow_pickle=False,
        ) as support:
            support_ids, exposure = support["player_id"], support["raw"]
        for i, side in enumerate(("offense", "defense")):
            players = np.column_stack([view.data[f"{side[0]}{j}"] for j in range(1, 6)])
            scores[block.origin][side + "_cold"] = ~np.isin(players, roster).all(axis=1)
            scores[block.origin][side + "_exposure_lt_1000"] = ~np.isin(
                players, support_ids[exposure[:, i] >= 1000]
            ).all(axis=1)
    results = {}
    for role in ("regular", "playoffs"):
        by_role = [b for b in blocks if b.role == role]
        pooled = _metrics(by_role, scores)
        eligible = set(pooled["eligible_inference_slices"])
        results[role] = {
            "pooled": pooled,
            **{
                str(year): _metrics([b for b in by_role if b.view.season == year], scores, eligible)
                for year in (2023, 2024)
            },
        }
    seconds = charged + perf_counter() - started
    if seconds >= MAX_SECONDS:
        raise RuntimeError("context possession scoring exhausted the time budget")
    write_json(
        output,
        {
            "scorer_protocol": scorer,
            "fit_index_sha256": index_pin,
            "model_rows": outcomes,
            "results": results,
            "budget": {**index["budget"], "seconds_used": seconds},
        },
    )
    output.chmod(0o600)
    return sha256_file(output)
