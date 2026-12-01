"""Freeze the #218 daily W2 interventions before advancing the outcome clock."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from datetime import date, datetime, time
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from typing import Any

import numpy as np

from bil.data.pilot_sources import sha256_file, write_json
from bil.data.player_identity import (
    AGE_ARTIFACT_MANIFEST_SHA256,
    EASTERN,
    AgeRecord,
    IdentityError,
    age_at_origin,
    load_pinned_age_records,
)
from bil.features.box import Appearance
from bil.models.expected_impact import (
    Ratings,
    as_of_ratings,
    cold_prior,
    fit_informed,
    predict_informed,
    prepare,
)
from bil.models.impact_daily_reference import REFERENCE_PIN, DailyReference, read_reference
from bil.models.impact_shrinkage import SHRINK_BELOW, shrinkage_arms
from bil.models.rapm.final_history_forecast import KEYS, _forecast_keys
from bil.models.rapm.final_history_inner_score import _scored_points
from bil.models.rapm.final_history_inputs import _earlier_points, _subset
from bil.models.rapm.final_history_run import load_priors
from bil.models.rapm.multiseason import (
    REPO_ROOT,
    Analysis,
    Scenario,
    SeasonLoad,
    assemble,
    build_matrix,
)
from bil.models.rapm.targets import verify_protocol
from bil.models.spm import CODES, completed_history, feature_matrix
from bil.models.spm_build import checked_file, read_json
from bil.models.team_outcomes import BoxIndex, Game, Snapshot, normal_cdf, project_minutes, team_net

PROTOCOL = REPO_ROOT / "docs/research/impact-identifiability-protocol.md"
REGISTRATION = REPO_ROOT / "docs/research/final-rapm-history-inputs-v1.json"
REGISTRATION_PIN = "36cee3a185b5c581fe5ec7343928a035c25840b96012eca013ea7fef6063807f"
ARMS = ("incumbent", "shrinkage", "cold")
OUTER = (2023, 2024)


def _row_artifact(data: Path, view: SeasonLoad) -> Path:
    return data / "processed" / view.pin.label / view.pin.row_set / "model_row.parquet"


def _analysis(data: Path, reference: DailyReference) -> Analysis:
    """Read only the opening's earlier outcomes; mark all later target responses absent."""
    opening = date(OUTER[0], 10, 1)
    materialized = []
    for view in reference.rows:
        points = (
            _earlier_points(_row_artifact(data, view), view, opening)
            if view.season < 2023
            else np.full(len(view.data["game_id"]), np.nan)
        )
        materialized.append(replace(view, data={**view.data, "model_points": points}))
    rows = assemble(materialized)
    return Analysis(
        rows,
        build_matrix(rows.offense, rows.defense),
        Scenario("daily", np.ones(len(rows), dtype=bool)),
        [],
        [],
    )


def _snapshot(rating: Ratings) -> Snapshot:
    assert rating.cold is not None
    totals = {int(i): float(r.sum()) for i, r in zip(rating.player_ids, rating.rating, strict=True)}
    return Snapshot(rating.cutoff, totals, float(rating.cold.sum()), rating.snapshot_id)


def _team_day(
    games: Sequence[Game],
    ratings: Sequence[Ratings],
    season: int,
    cutoff: date,
    previous: Sequence[Appearance],
    current: Sequence[Appearance],
    reference: DailyReference,
) -> dict[str, Any]:
    if any(row.game_date >= cutoff for row in (*previous, *current)):
        raise ValueError("pregame minutes require strictly earlier appearances")
    index = BoxIndex.build({season - 1: previous, season: current})
    snapshots = [_snapshot(rating) for rating in ratings]
    calibration = reference.plan.calibration["ei"]
    margins = []
    probabilities = []
    coverage = []
    for game in games:
        if game.day != cutoff or game.home is None or game.away is None:
            raise ValueError("game metadata has an invalid cutoff or team")
        home = project_minutes(index, season, game.home, cutoff)
        away = project_minutes(index, season, game.away, cutoff)
        nets = [(team_net(home.minutes, snap), team_net(away.minutes, snap)) for snap in snapshots]
        raw = [(h[0] - a[0]) * reference.plan.pace / 100 for h, a in nets]
        cold_minutes = [
            sum(
                side.minutes.get(player, 0.0)
                for player in side.minutes
                if player not in snapshots[0].total
            )
            for side in (home, away)
        ]
        margin = np.asarray([calibration["a"] + calibration["b"] * x for x in raw])
        if abs(margin[0] - reference.daily_margins[game.game_id]) > 1e-4 or margin[0] != margin[2]:
            raise ValueError("daily calibrated margin or cold negative control changed")
        if any(cold_minutes):
            raise ValueError("a rated-roster projected rotation has cold minutes")
        margins.append(margin)
        probabilities.append(normal_cdf(margin / calibration["sigma"]))
        coverage.append([sum(home.minutes.values()), sum(away.minutes.values()), *cold_minutes])
    return {
        "game": np.array([g.game_id for g in games], dtype=str),
        "margin": np.asarray(margins).reshape(-1, len(ARMS)),
        "probability": np.asarray(probabilities).reshape(-1, len(ARMS)),
        "team_margin": np.array([reference.team_margins[g.game_id] for g in games]),
        "minutes": np.asarray(coverage).reshape(-1, 4),
    }


def _record_ratings(path: Path, ratings: Sequence[Ratings]) -> None:
    arrays: dict[str, Any] = {}
    for name, rating in zip(ARMS, ratings, strict=True):
        arrays.update(
            {
                f"{name}_id": rating.player_ids,
                f"{name}_rating": rating.rating,
                f"{name}_cold": rating.cold,
            }
        )
    np.savez_compressed(path, **arrays)


def _player_covariates(
    ids: list[int],
    ages: dict[int, AgeRecord],
    cutoff: date,
    previous: Sequence[Appearance],
    current: Sequence[Appearance],
) -> dict[str, Any]:
    if any(row.game_date >= cutoff for row in (*previous, *current)):
        raise ValueError("player slices must use strictly earlier inputs")
    _, minutes = feature_matrix(completed_history(previous, cutoff), ids)
    history, _ = feature_matrix(completed_history((*previous, *current), cutoff), ids)
    age = np.full(len(ids), np.nan)
    origin = datetime.combine(cutoff, time.min, tzinfo=EASTERN)
    for i, player in enumerate(ids):
        try:
            age[i] = age_at_origin(ages, player, origin, strict=False)
        except IdentityError:
            pass
    return {
        "age": age,
        "prior_season_minutes": minutes,
        "fga_per_36": history[:, CODES.index("fga_per_36")],
    }


def freeze_daily(data: Path, output: Path, protocol_pin: str) -> str:
    """Run #218 from a clean checkout and atomically publish its private forecasts."""
    if output.exists():
        raise FileExistsError(output)
    protocol = verify_protocol(PROTOCOL, protocol_pin, REPO_ROOT)
    registration = read_json(checked_file(REGISTRATION, REGISTRATION_PIN))
    ages = load_pinned_age_records(data / "processed/player-age-v2-2026-11-29")
    output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    started = perf_counter()
    with TemporaryDirectory(dir=output.parent) as temp:
        root = Path(temp)
        stage = root / "forecasts"
        stage.mkdir(mode=0o700)
        reference = read_reference(data, root)
        analysis = _analysis(data, reference)
        rows = analysis.rows
        records = {}
        start = 0
        for view in reference.rows:
            stop = start + len(view.data["game_id"])
            season = view.season
            if season not in OUTER:
                start = stop
                continue
            days = view.data["game_date"].astype("datetime64[D]")
            season_games = [g for g in reference.plan.games if g.season == season]
            opening = date(season, 10, 1)
            calendar = sorted(
                {opening, *days.astype(object).tolist(), *(g.day for g in season_games)}
            )
            if calendar[0] != opening:
                raise ValueError("outer daily inputs precede the registered opening")
            folder = stage / str(season)
            folder.mkdir(mode=0o700)
            entries = []
            for cutoff in calendar:
                day = np.datetime64(cutoff, "D")
                local = np.flatnonzero(days == day)
                scored = local + start
                if np.isfinite(rows.y[scored]).any():
                    raise ValueError("target outcomes reached the daily fitter")
                spm, previous, current, parents = load_priors(data, registration, season, cutoff)
                prepared = prepare(analysis, cutoff, spm, previous, current)
                fit = fit_informed(analysis, prepared, 8000, 8000, "incumbent")
                if (
                    np.any(~np.isfinite(rows.y[prepared.index]))
                    or np.intersect1d(rows.game[scored], rows.game[prepared.index]).size
                ):
                    raise ValueError("training responses or game exclusion are invalid")
                arms = shrinkage_arms(analysis, prepared, fit)
                treatments = (
                    (prepared, fit, None),
                    (prepared, arms.low_exposure, None),
                    (arms.cold.prepared, fit, arms.cold.prior),
                )
                ratings = [
                    as_of_ratings(
                        p, f, analysis.design, {"cutoff": cutoff.isoformat(), "arm": name}, cold=c
                    )
                    for name, (p, f, c) in zip(ARMS, treatments, strict=True)
                ]
                paths: dict[str, str] = {}
                poss_gap = None
                if scored.size:
                    path = folder / f"{cutoff}-poss.npz"
                    keys: dict[str, Any] = _forecast_keys(
                        {k: view.data[k][local] for k in KEYS}, cutoff
                    )
                    pred = np.column_stack(
                        [predict_informed(analysis, p, f, scored)["ei"] for p, f, _ in treatments]
                    )
                    gap = float(np.max(abs(pred[:, 0] - reference.daily[scored])))
                    cold_slots = arms.cold.treated_slots(analysis, scored)
                    negative = ~(cold_slots > 0).any(axis=1)
                    if (
                        not np.isfinite(pred).all()
                        or gap > 1e-6
                        or not np.array_equal(pred[negative, 0], pred[negative, 2])
                    ):
                        raise ValueError(
                            f"{cutoff} fails #129 possession parity or the cold negative control"
                        )
                    poss_gap = gap
                    ids = np.asarray(analysis.design.player_ids)
                    indices = (
                        np.searchsorted(ids, rows.offense[scored]),
                        np.searchsorted(ids, rows.defense[scored]),
                    )
                    exposure = np.stack(
                        [arms.role_exposure[idx, side] for side, idx in enumerate(indices)], axis=1
                    )
                    has_box = np.stack([prepared.box_history[idx] for idx in indices], axis=1)
                    profile = _player_covariates(ids.tolist(), ages, cutoff, previous, current)
                    payload: dict[str, Any] = {
                        **keys,
                        **{
                            name: np.stack([values[idx] for idx in indices], axis=1)
                            for name, values in profile.items()
                        },
                        "prediction": pred,
                        "cold_slots": cold_slots,
                        "exposure": exposure,
                        "has_box": has_box,
                        "shrinkage_slots": ((exposure > 0) & (exposure < SHRINK_BELOW)).sum(axis=2),
                    }
                    np.savez_compressed(path, **payload)
                    paths[path.name] = sha256_file(path)
                games = [g for g in season_games if g.day == cutoff]
                if games:
                    path = folder / f"{cutoff}-games.npz"
                    np.savez_compressed(
                        path,
                        **_team_day(games, ratings, season, cutoff, previous, current, reference),
                    )
                    paths[path.name] = sha256_file(path)
                if cutoff == opening:
                    path = folder / "opening-ratings.npz"
                    _record_ratings(path, ratings)
                    paths[path.name] = sha256_file(path)
                entries.append(
                    {
                        "date": cutoff.isoformat(),
                        "files": paths,
                        "possession_parity_gap": poss_gap,
                        "parents": parents,
                        "peer_counts": arms.cold.peer_counts,
                        "cold_prior": arms.cold.prior.tolist(),
                        "cold_shift": (arms.cold.prior - cold_prior(spm)).tolist(),
                        "history": prepared.audit,
                        "solver": fit.info,
                    }
                )
                # Frozen artifacts exist before any target on this date can enter history.
                for role in ("regular", "playoffs"):
                    keep = (days == day) & (view.data["season_type"] == role)
                    if keep.any():
                        points, _ = _scored_points(
                            _row_artifact(data, view), _subset(view, keep), cutoff, None, role
                        )
                        rows.y[start + np.flatnonzero(keep)] = points
            records[str(season)] = entries
            start = stop
        write_json(
            stage / "index.json",
            {
                "protocol": protocol,
                "daily_reference_sha256": REFERENCE_PIN,
                "registration_sha256": REGISTRATION_PIN,
                "age_manifest_sha256": AGE_ARTIFACT_MANIFEST_SHA256,
                "arms": ARMS,
                "seasons": records,
                "reference_gaps": reference.gaps,
                "seconds": perf_counter() - started,
            },
        )
        stage.rename(output)
    return sha256_file(output / "index.json")
