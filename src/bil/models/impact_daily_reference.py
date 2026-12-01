"""Outcome-free reconstruction of the pinned #129 forecast reference."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import duckdb
import numpy as np
from numpy.typing import NDArray

from bil.models.expected_impact_outer import ROW_SEASONS
from bil.models.rapm.final_history_game_replay import ArchivedGamePlan, read_game_plan
from bil.models.rapm.multiseason import SeasonLoad, load_season
from bil.models.refresh_cadence import _published_games, _published_possessions
from bil.models.spm_build import checked_file, read_json

REFERENCE_PIN = "77cddbaf79b5871f5b52631ba8a506ac2ae0899d7ed9d921399f9a60f4b2916f"


@dataclass(frozen=True)
class DailyReference:
    rows: tuple[SeasonLoad, ...]
    daily: NDArray[np.float64]
    plan: ArchivedGamePlan
    daily_margins: dict[str, float]
    team_margins: dict[str, float]
    gaps: dict[str, float]


def _block_positions(
    game: NDArray[np.str_],
    seq: NDArray[np.int64],
    ref_game: NDArray[np.str_],
    ref_seq: NDArray[np.int64],
    start: int,
) -> NDArray[np.int64]:
    index = {
        (g, int(q)): i
        for i, (g, q) in enumerate(zip(game[start:], seq[start:], strict=True), start)
    }
    if len(index) != len(game) - start:
        raise ValueError("reference possession keys are repeated")
    positions = [index.get((g, int(q)), -1) for g, q in zip(ref_game, ref_seq, strict=True)]
    if -1 in positions or len(positions) != len(index) or len(set(positions)) != len(index):
        raise ValueError("reference does not cover the exact outer possession keys")
    return np.asarray(positions, dtype=np.int64)


def read_reference(data: Path, temporary: Path) -> DailyReference:
    """Bind the positional daily array to the independently keyed #36 block anchor."""
    processed = data / "processed"
    directory = processed / "team_outcomes" / "issue-129-v1"
    manifest = read_json(checked_file(directory / "manifest.json", REFERENCE_PIN))
    paths = {
        name: checked_file(directory / name, digest) for name, digest in manifest["outputs"].items()
    }
    checked_file(
        processed / "expected_impact" / "issue-36-v1" / "manifest.json",
        manifest["inputs"]["ei_run_manifest_sha256"],
    )
    rows = tuple(
        load_season(
            processed,
            year,
            ROW_SEASONS,
            temporary,
            include_stream_revision=True,
            include_game_revision=True,
            include_model_points=False,
        )
        for year in ROW_SEASONS
    )
    for row in rows:
        pin = manifest["inputs"]["rows"][row.pin.label]
        if (
            row.pin.row_manifest_sha256 != pin["row_manifest_sha256"]
            or row.pin.pilot_manifest_sha256 != pin["pilot_manifest_sha256"]
            or row.pilot_digests != pin["pilot_digests"]
            or "model_points" in row.data
        ):
            raise ValueError("the canonical projection does not match the #129 source pins")
    original = _published_possessions(processed)
    games = np.concatenate([r.data["game_id"].astype(str) for r in rows])
    seq = np.concatenate([r.data["possession_seq"].astype(np.int64) for r in rows])
    start = sum(len(r.data["game_id"]) for r in rows if r.season < 2023)
    anchor = _block_positions(
        games, seq, original["game_id"].astype(str), original["possession_seq"], start
    )
    with np.load(paths["possession_predictions.npz"], allow_pickle=False) as file:
        daily, block = file["daily"], file["block"]
    if (
        daily.shape != games.shape
        or block.shape != games.shape
        or not np.isfinite(daily[start:]).all()
    ):
        raise ValueError("unexpected #129 possession forecast coverage")
    gap = float(np.max(np.abs(block[anchor] - original["ei"])))
    _, original_games = _published_games(processed)
    plan = read_game_plan(data)
    with duckdb.connect() as db:
        game_rows = db.execute(
            """SELECT game_id, CAST(season AS INTEGER), CAST(date AS DATE), CAST(playoff AS BOOLEAN),
                      home, away, CAST(ei_block_margin AS DOUBLE), CAST(ei_daily_margin AS DOUBLE),
                      CAST(team_daily_margin AS DOUBLE)
               FROM read_csv(?, all_varchar=true)""",
            [str(paths["predictions.csv"])],
        ).fetchall()
    expected = {(g.game_id, g.season, g.day, g.playoff, g.home, g.away) for g in plan.games}
    if len(game_rows) != len(expected) or {tuple(r[:6]) for r in game_rows} != expected:
        raise ValueError("the #129 game reference differs from the pinned #39 outer pool")
    if not np.isfinite([r[6:] for r in game_rows]).all() or not np.isfinite(gap):
        raise ValueError("reference predictions must be finite")
    ei_gap = max(abs(r[6] - original_games[r[0]]["ei"]) for r in game_rows)
    team_gap = max(abs(r[8] - original_games[r[0]]["team"]) for r in game_rows)
    if gap > 1e-6 or max(ei_gap, team_gap) > 1e-4:
        raise ValueError("published #129 calibration anchors do not reproduce")
    return DailyReference(
        rows,
        daily,
        plan,
        {r[0]: r[7] for r in game_rows},
        {r[0]: r[8] for r in game_rows},
        {"possession": gap, "ei_margin": ei_gap, "team_margin": team_gap},
    )
