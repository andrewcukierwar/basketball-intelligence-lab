"""Replay the #536 ten-arm game forecast with supplied pregame minutes (#729)."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from datetime import date
from pathlib import Path
from typing import NamedTuple

import numpy as np

from bil.evaluation import m12_reference as ref
from bil.evaluation.m11 import align, calibrate
from bil.evaluation.m11_ratings import FloatArray, RatingAdapter, checked_snapshot
from bil.models.m12_direct_margin_v2 import load_extended_games_and_logs
from bil.models.spm_build import checked_file, read_json
from bil.models.team_outcomes import BoxIndex, Snapshot, project_minutes, team_net

Minutes = Mapping[tuple[int, str], Mapping[int, float]]


class _Game(NamedTuple):
    game_id: int
    season: int
    day: date
    home: str
    away: str


def _check_minutes(games: Sequence[_Game], minutes: Minutes) -> None:
    expected = {(g.game_id, team) for g in games for team in (g.home, g.away)}
    if len(expected) != 2 * len(games) or minutes.keys() != expected:
        raise ValueError("Expected exactly both team minutes for every #536 regular-season game")
    for (gid, team), rotation in minutes.items():
        if type(gid) is not int or not isinstance(team, str):
            raise ValueError("Expected integer game IDs and string team IDs")
        if any(type(player) is not int or player <= 0 for player in rotation):
            raise ValueError("Expected positive integer player IDs")
        if any(
            isinstance(m, bool) or not isinstance(m, (int, float)) or not 0 <= m <= 240.0
            for m in rotation.values()
        ) or not math.isclose(math.fsum(rotation.values()), 240.0, abs_tol=1e-8, rel_tol=0.0):
            raise ValueError(f"{gid}/{team} needs finite nonnegative minutes summing to 240")


def _raw(
    games: Sequence[_Game], minutes: Minutes, adapter: RatingAdapter, pace: float
) -> FloatArray:
    """Use the #347 game_raw equation with an explicit rotation and native game cold prior."""
    snapshots: dict[tuple[int, date], Snapshot] = {}
    result = np.empty(len(games))
    for i, game in enumerate(games):
        key = game.season, game.day
        if key not in snapshots:
            snapshots[key] = checked_snapshot(adapter, *key).team()
        home, _ = team_net(minutes[game.game_id, game.home], snapshots[key])
        away, _ = team_net(minutes[game.game_id, game.away], snapshots[key])
        result[i] = (home - away) * pace / 100.0
    return result


def matched_reference(
    data_root: Path, fixture_dir: Path, minutes: Mapping[tuple[int, str], Mapping[int, float]]
) -> dict[int, float]:
    """Return home margins for all 3,680 regular games, after exact pure39 replay.

    Callers supply the same complete, earlier-only team rotations as their challenger,
    including all fallback rows. There is no refitting or renormalization.
    """
    fixture = ref.read_fixture(fixture_dir)
    rows, manifest = fixture.games, fixture.manifest
    del fixture  # Release the verified possession arrays before loading the rating adapters.
    regular = ~rows["playoff"]
    ids, years, days = (rows[k][regular].tolist() for k in ("game_id", "season", "day"))
    seasons = sorted(set(years))
    schedule, logs, _ = load_extended_games_and_logs(data_root, seasons)
    eligible = [
        _Game(int(g.game_id), g.season, g.day, g.home, g.away)
        for g in schedule
        if not g.playoff and g.home is not None and g.away is not None
    ]
    order = align(
        list(zip(ids, years, days, strict=True)),
        [(g.game_id, g.season, g.day.toordinal()) for g in eligible],
    )
    games = [eligible[i] for i in order]
    _check_minutes(games, minutes)
    index = BoxIndex.build(logs)
    pure39 = {
        (g.game_id, team): project_minutes(index, g.season, team, g.day).minutes
        for g in games
        for team in (g.home, g.away)
    }
    _check_minutes(games, pure39)

    frozen = read_json(checked_file(ref.FREEZE, manifest["input_hashes"]["freeze"]))
    ref.historical_record(data_root, frozen)
    ref.verify_export_files(data_root, frozen)
    adapters = ref._adapters(data_root, frozen, seasons)
    pace = float(manifest["pace"])
    weights = manifest["weights"]
    members = weights["members"]["all"]
    if tuple(members) != ref.ARMS:
        raise ValueError("Expected all ten frozen members in registered order")
    original = {}
    for name in members:
        raw = _raw(games, pure39, adapters[name], pace)
        calibrated, _ = calibrate(raw, manifest["heads"]["projected"][name])
        if not np.array_equal(calibrated, rows[f"projected_{name}"][regular]):
            raise ValueError(f"pure39 per-game #536 margin mismatch for {name}")
        original[name] = (raw,)

    # The game weights act on raw signals and include their own intercept.
    coef = weights["game_weights"]["all"]
    replay = ref.ensemble_prediction(None, original, coef, members)
    if not np.array_equal(replay, rows["ensemble_all_projected"][regular]):
        raise ValueError("pure39 per-game #536 ensemble mismatch")
    matched = {name: (_raw(games, minutes, adapters[name], pace),) for name in members}
    result = ref.ensemble_prediction(None, matched, coef, members)
    if not np.isfinite(result).all():
        raise ValueError("Nonfinite ten-arm margin")
    return dict(zip(ids, result.tolist(), strict=True))
