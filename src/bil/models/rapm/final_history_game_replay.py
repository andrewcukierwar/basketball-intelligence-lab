"""Recompute pinned #39 pregame margins from archived W2 and strictly earlier inputs."""

from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from typing import Any

import duckdb
import numpy as np

from bil.data.pilot_sources import sha256_file
from bil.features.box_build import PLAYER_LOG, TEAM_LOG, load_appearances
from bil.models.rapm.final_history_forecast import MAX_SECONDS
from bil.models.rapm.final_history_incumbent import OUTER_ORIGINS, fit_incumbent_block
from bil.models.rapm.final_history_inputs import REGISTRATION_SHA256, HistorySource
from bil.models.rapm.final_history_replay import TEAM_MANIFEST, verify_game_replay
from bil.models.rapm.final_history_run import PROTOCOL, PROTOCOL_SHA256
from bil.models.rapm.final_history_team_replay import replay_team_games
from bil.models.rapm.multiseason import REPO_ROOT, SEASON_PINS
from bil.models.rapm.targets import verify_protocol
from bil.models.spm_build import checked_file, read_json
from bil.models.team_outcomes import LOG_SEASONS, BoxIndex, Game, Snapshot, team_games


@dataclass(frozen=True)
class ArchivedGamePlan:
    games: tuple[Game, ...]
    pace: float
    teams: tuple[str, ...]
    configuration: tuple[float, float]
    calibration: dict[str, dict[str, float]]


def read_game_plan(data: Path) -> ArchivedGamePlan:
    """Read only forecast keys and game metadata, plus the frozen #39 configuration."""
    directory = data / "processed" / "team_outcomes" / "issue-39-v1"
    manifest = read_json(checked_file(directory / "manifest.json", TEAM_MANIFEST))
    outputs = manifest["outputs"]
    source = checked_file(directory / "predictions.csv", outputs["predictions.csv"])
    configuration = read_json(checked_file(directory / "results.json", outputs["results.json"]))
    with duckdb.connect() as connection:
        metadata = connection.execute(
            """SELECT game_id, CAST(season AS INTEGER), CAST("date" AS DATE),
                      CAST(playoff AS BOOLEAN), home, away
               FROM read_csv(?, header = true, all_varchar = true)
               WHERE season IN ('2023', '2024')
               ORDER BY 3, 1""",
            [str(source)],
        ).fetchall()
    games = []
    seen = set()
    for game, season, played, playoff, home, away in metadata:
        if not game or game in seen or not home or not away or home == away or played is None:
            raise ValueError("the #39 game cohort contains invalid or duplicated metadata")
        seen.add(game)
        games.append(Game(game, season, played, playoff, home, away, (home, away), None))
    if not games:
        raise ValueError("the #39 game cohort is empty")
    team_config = configuration["selected_team_config"]
    return ArchivedGamePlan(
        tuple(games),
        float(configuration["pace"]),
        tuple(sorted({team for game in games for team in game.teams})),
        (float(team_config["half_life"]), float(team_config["ridge"])),
        configuration["calibration"],
    )


def _verified_log_folders(data: Path, source: HistorySource) -> dict[int, Path]:
    folders = {}
    for season in LOG_SEASONS:
        pin = source.registry["box"][str(season)]
        folder = data / "raw" / SEASON_PINS[season].label / pin["snapshot"]
        manifest = read_json(checked_file(folder / "snapshot.json", pin["snapshot_sha256"]))
        if manifest["season_start_year"] != season:
            raise ValueError("box snapshot season differs from the game replay schedule")
        assets = {row["name"]: row["sha256"] for row in manifest["artifacts"]}
        for file in (PLAYER_LOG, TEAM_LOG):
            checked_file(folder / file, assets[file])
        folders[season] = folder
    return folders


def _project_earlier_inputs(
    folders: dict[int, Path], season: int, cutoff: date
) -> tuple[BoxIndex, list[Game]]:
    history = [
        game
        for year in LOG_SEASONS
        if year <= season
        for game in team_games(folders[year], year, before=cutoff)[0]
    ]
    with duckdb.connect() as connection:
        snapshots = {
            year: load_appearances(
                connection, folders[year], season_start_year=year, before=cutoff
            )[0]
            for year in (season - 1, season)
        }
    return BoxIndex.build(snapshots), history


def replay_incumbent_games(data: Path, output: Path, repo: Path = REPO_ROOT) -> str:
    """Verify W2-derived EI and team-ridge pregame margins against #39's forecast keys."""
    if output.exists():
        raise FileExistsError(output)
    if repo.resolve() != REPO_ROOT.resolve():
        raise ValueError("game replay receipts must identify the executing checkout")
    protocol = verify_protocol(repo / PROTOCOL, PROTOCOL_SHA256, repo)
    started = perf_counter()
    plan = read_game_plan(data)
    snapshots: dict[int, list[Snapshot]] = defaultdict(list)
    with TemporaryDirectory(prefix="bil-final-history-game-replay-") as temporary:
        source = HistorySource(data, Path(temporary), repo)
        folders = _verified_log_folders(data, source)
        for origin in OUTER_ORIGINS:
            remaining = MAX_SECONDS - (perf_counter() - started)
            if remaining <= 0:
                raise RuntimeError("incumbent game replay exceeded the registered runtime limit")
            block = fit_incumbent_block(data, source, origin, remaining)
            rated = block.ratings["ei"]
            assert rated.cold is not None
            snapshot = Snapshot(
                rated.cutoff,
                {
                    int(player): float(rate.sum())
                    for player, rate in zip(rated.player_ids, rated.rating, strict=True)
                },
                float(rated.cold.sum()),
                rated.snapshot_id,
            )
            snapshots[int(origin.split("-")[0])].append(snapshot)
    by_day: dict[tuple[int, date], list[Game]] = defaultdict(list)
    for game in plan.games:
        by_day[game.season, game.day].append(game)
    blocks = []
    for (season, day), games in by_day.items():
        if perf_counter() - started >= MAX_SECONDS:
            raise RuntimeError("incumbent game replay exceeded the registered runtime limit")
        index, history = _project_earlier_inputs(folders, season, day)
        blocks.append(
            replay_team_games(
                games,
                history,
                index,
                snapshots,
                pace=plan.pace,
                teams=plan.teams,
                team_config=plan.configuration,
                calibration=plan.calibration,
            )
        )
    forecasts = {
        key: np.concatenate([block[key] for block in blocks]) for key in ("game_id", "ei", "team")
    }
    anchors = verify_game_replay(data, forecasts)
    elapsed = perf_counter() - started
    if elapsed >= MAX_SECONDS:
        raise RuntimeError("incumbent game replay exceeded the registered runtime limit")
    receipt: dict[str, Any] = {
        "evidence": "archived_incumbent_pregame_prediction_replay",
        "protocol": protocol,
        "inputs_sha256": REGISTRATION_SHA256,
        "snapshots": [item.snapshot_id for season in snapshots.values() for item in season],
        "seconds": elapsed,
        **anchors,
    }
    output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".final-history-game-replay-", dir=output.parent) as temporary:
        stage = Path(temporary) / "incumbent-game-replay.json"
        stage.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        stage.chmod(0o600)
        output.hardlink_to(stage)
    return sha256_file(output)
