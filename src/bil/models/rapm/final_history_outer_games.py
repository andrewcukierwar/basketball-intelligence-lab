"""Freeze #39-compatible pregame forecasts, then score the archived official margins."""

from __future__ import annotations

import io
import json
from collections import defaultdict
from collections.abc import Mapping, Sequence
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bil.data.pilot_sources import sha256_file, write_json
from bil.models.calibration_lineage import load_calibration
from bil.models.rapm.final_history_forecast import MAX_SECONDS
from bil.models.rapm.final_history_game_replay import (
    _project_earlier_inputs,
    _verified_log_folders,
    read_game_plan,
)
from bil.models.rapm.final_history_inner_score import _pinned_bytes
from bil.models.rapm.final_history_outer_score import ArchiveVerifier, FrozenOuter, verified_outer
from bil.models.spm_build import checked_file
from bil.models.team_outcomes import (
    Game,
    Snapshot,
    metrics,
    normal_cdf,
    paired,
    project_minutes,
    ridge_team_ratings,
    team_games,
    team_net,
)

STRICT_MANIFEST = "9444ca7b60a8810fd056b9030e3d35d67abf644946a4a2ca33954af9c0bda496"
STRICT_CALIBRATION = "d7d2f6135b25c1f40f4eab9dabc2e01a0669fa879e214b0402af418eda3b47bc"
STRICT_PARENTS = {"ei:issue-36-v1", "team_rating:issue-39-v1"}
FloatArray = NDArray[np.float64]


def _strict_calibration(data: Path, blocks: Sequence[FrozenOuter]) -> dict[str, Any]:
    directory = data / "processed" / "team_outcomes" / "issue-136-v1"
    manifest = json.loads(_pinned_bytes(directory / "manifest.json", STRICT_MANIFEST))
    checked_file(directory / "calibration.json", STRICT_CALIBRATION)
    checked_file(directory / "examples.csv", manifest["outputs"]["examples.csv"])
    calibrated: list[dict[str, Any]] = []
    for block in blocks:
        if block.view.season == 2024:
            artifact = load_calibration(directory, block.cutoff)
            if artifact["fit_cutoff"] != "2024-07-01" or set(artifact["parents"]) != STRICT_PARENTS:
                raise ValueError("strict calibration differs from the registered cutoff or parents")
            calibrated.append(artifact["sources"])
    if len(calibrated) != 5 or any(mapping != calibrated[0] for mapping in calibrated):
        raise ValueError("strict calibration must agree across all five 2024 forecast origins")
    return calibrated[0]


def _snapshots(block: FrozenOuter) -> dict[str, Snapshot]:
    result = {}
    for arm, pin in block.primary["ratings"].items():
        if arm.startswith("hybrid-source-"):
            continue
        content = _pinned_bytes(block.directory / pin["path"], pin["sha256"])
        with np.load(io.BytesIO(content), allow_pickle=False) as archive:
            ids = archive["player_id"]
            total = (archive["prior"] + archive["deviation"]).sum(axis=1)
            cold = archive["cold"].sum()
        if ids.shape != total.shape or not np.isfinite(total).all() or not np.isfinite(cold):
            raise ValueError(f"{block.origin}/{arm} has invalid game ratings")
        result[arm] = Snapshot(
            block.cutoff,
            dict(zip(ids.tolist(), total.tolist(), strict=True)),
            float(cold),
            pin["snapshot_id"],
        )
    return result


def _score(
    games: Sequence[Game],
    forecasts: Mapping[str, tuple[FloatArray, FloatArray]],
    candidate: str,
    reference: str = "W2-fixed",
) -> dict[str, Any]:
    margin = np.asarray([game.margin for game in games], dtype=np.float64)
    if not np.isfinite(margin).all() or np.any(margin == 0):
        raise ValueError("the official archive has invalid scored win outcomes")
    year = np.array([game.season for game in games])
    playoff = np.array([game.playoff for game in games])
    week = np.array([(game.day.toordinal() - 1) // 7 for game in games], dtype=np.int64)
    output = {}
    for label, flag in (("regular", False), ("playoffs", True)):
        result = {}
        for season in (None, *np.unique(year).tolist()):
            keep = (playoff == flag) & ((year == season) if season is not None else True)
            if not np.any(keep):
                continue
            actual = margin[keep]
            models = {name: (m[keep], p[keep]) for name, (m, p) in forecasts.items()}
            clusters = {"game": np.flatnonzero(keep), "week": week[keep]}
            result[str(season) if season is not None else "pooled"] = {
                "arms": {arm: metrics(actual, *prediction) for arm, prediction in models.items()},
                f"pairs_vs_{reference.replace('-', '_')}": {
                    arm: paired(actual, prediction, models[reference], clusters)
                    for arm, prediction in models.items()
                    if arm != reference
                },
                ("career_vs_team" if reference == "W2-fixed" else "candidate_vs_team"): paired(
                    actual, models[candidate], models["team_rating"], clusters
                ),
            }
        output[label] = result
    return output


def score_games(
    data: Path,
    directory: Path,
    index_pin: str,
    fit_commit: str,
    player_report: Path,
    player_pin: str,
    output: Path,
    *,
    verify_archive: ArchiveVerifier = verified_outer,
    reference: str = "W2-fixed",
    candidate: str | None = None,
    max_seconds: float = MAX_SECONDS,
) -> str:
    frozen_path = output.with_name("game-forecasts.json")
    if output.exists() or frozen_path.exists():
        raise FileExistsError("game scoring will not replace a published score or forecast freeze")
    started = perf_counter()
    player = json.loads(_pinned_bytes(player_report, player_pin))
    if player["fit_index_sha256"] != index_pin:
        raise ValueError("player report belongs to a different outer run")
    with TemporaryDirectory(prefix="bil-final-history-game-score-") as temp:
        source, blocks, index, scorer = verify_archive(
            data, directory, index_pin, fit_commit, Path(temp)
        )
        name = candidate if candidate is not None else str(index["career"])
        budget = player["budget"]
        if (
            budget["fits_used"] != index["budget"]["fits_used"] + 2
            or not index["budget"]["seconds_used"] <= budget["seconds_used"] < max_seconds
        ):
            raise ValueError("invalid cumulative resource receipt for game scoring")
        unavailable: str | None
        try:
            strict = _strict_calibration(data, blocks)
        except (ValueError, OSError, KeyError) as error:
            strict = {}
            unavailable = f"{type(error).__name__}: {error}"
        else:
            unavailable = None
        plan = read_game_plan(data)
        folders = _verified_log_folders(data, source)
    snapshots = {block.origin: _snapshots(block) for block in blocks}
    by_day: dict[tuple[int, date], list[Game]] = defaultdict(list)
    for game in plan.games:
        by_day[game.season, game.day].append(game)
    raw: dict[str, list[float]] = defaultdict(list)
    forecast_games = []
    for (season, day), games in sorted(by_day.items()):
        if budget["seconds_used"] + perf_counter() - started >= max_seconds:
            raise RuntimeError("game scoring exhausted the registered time limit")
        box, history = _project_earlier_inputs(folders, season, day)
        if any(game.day >= day for game in history):
            raise ValueError("game rating history contains a target or future score")
        _, team = ridge_team_ratings(history, day, plan.teams, *plan.configuration)
        for game in games:
            if game.home is None or game.away is None:
                raise ValueError("the archived game key has no home or away team")
            block = max(
                (
                    b
                    for b in blocks
                    if b.view.season == season
                    and b.cutoff <= day
                    and (b.role == "playoffs") == game.playoff
                ),
                key=lambda b: b.cutoff,
            )
            home = project_minutes(box, season, game.home, day).minutes
            away = project_minutes(box, season, game.away, day).minutes
            for arm, snapshot in snapshots[block.origin].items():
                h, _ = team_net(home, snapshot)
                a, _ = team_net(away, snapshot)
                raw[arm].append((h - a) * plan.pace / 100)
            raw["team_rating"].append(team[game.home] - team[game.away])
            forecast_games.append(game)

    strict_games = np.array([g.season == 2024 for g in forecast_games])
    calibrated: dict[str, dict[str, tuple[FloatArray, FloatArray]]] = {}
    for label, calibration, keep in (
        ("descriptive", plan.calibration, np.ones(len(forecast_games), dtype=bool)),
        ("strict", strict, strict_games),
    ):
        if not calibration:
            continue
        output_by_arm = {}
        for arm, values in raw.items():
            c = calibration[arm if arm == "team_rating" else "ei"]
            margin = c["a"] + c["b"] * np.asarray(values)[keep]
            output_by_arm[arm] = (margin, normal_cdf(margin / c["sigma"]))
        calibrated[label] = output_by_arm
    with TemporaryDirectory(prefix=".final-history-game-forecast-", dir=output.parent) as temp:
        stage = Path(temp) / "forecast.json"
        write_json(
            stage,
            {
                "fit_index_sha256": index_pin,
                "games": [
                    [
                        game.game_id,
                        game.season,
                        game.day.isoformat(),
                        game.playoff,
                        game.home,
                        game.away,
                    ]
                    for game in forecast_games
                ],
                "arms": {
                    label: {
                        arm: [margin.tolist(), prob.tolist()]
                        for arm, (margin, prob) in arms.items()
                    }
                    for label, arms in calibrated.items()
                },
            },
        )
        stage.chmod(0o600)
        forecasts_pin = sha256_file(stage)
        frozen_path.hardlink_to(stage)
    restored = json.loads(_pinned_bytes(frozen_path, forecasts_pin))
    forecasts = {
        label: {arm: (np.array(m), np.array(p)) for arm, (m, p) in values.items()}
        for label, values in restored["arms"].items()
    }
    if budget["seconds_used"] + perf_counter() - started >= max_seconds:
        raise RuntimeError("game forecasts exhausted the budget before opening official outcomes")
    official = {
        game.game_id: game
        for season in (2023, 2024)
        for game in team_games(folders[season], season)[0]
    }
    observed = []
    for game_id, year, day, playoff, home, away in restored["games"]:
        matched = official[game_id]
        if (
            matched.season,
            matched.day.isoformat(),
            matched.playoff,
            matched.home,
            matched.away,
        ) != (
            year,
            day,
            playoff,
            home,
            away,
        ):
            raise ValueError("official game metadata differs from the frozen target key")
        observed.append(matched)
    result = {
        "descriptive": _score(observed, forecasts["descriptive"], name, reference),
        "strict": (
            _score([g for g in observed if g.season == 2024], forecasts["strict"], name, reference)
            if "strict" in forecasts
            else None
        ),
    }
    seconds = budget["seconds_used"] + perf_counter() - started
    if seconds >= max_seconds:
        raise RuntimeError("game scoring exhausted the registered time limit")
    write_json(
        output,
        {
            "scorer_protocol": scorer,
            "fit_index_sha256": index_pin,
            "player_sha256": player_pin,
            "game_forecasts_sha256": forecasts_pin,
            "strict_calibration_sha256": STRICT_CALIBRATION,
            **(
                {"career": name}
                if "career" in index
                else {"candidate": name, "reference": reference}
            ),
            "strict_unavailable": unavailable,
            "results": result,
            "budget": {**budget, "seconds_used": seconds},
        },
    )
    output.chmod(0o600)
    return sha256_file(output)
