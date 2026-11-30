"""Bounded, incumbent #39 team-outcomes replay.

This adapter deliberately accepts already loaded, registered inputs.  It does not
open the #39 archive (or inspect target outcomes): callers provide the game
metadata and the as-of rating snapshots produced by the normal fit path.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bil.models.team_outcomes import (
    BoxIndex,
    Game,
    Snapshot,
    project_minutes,
    ridge_team_ratings,
    team_net,
)


def replay_team_games(
    games: Sequence[Game],
    history: Sequence[Game],
    box_index: BoxIndex,
    snapshots: Mapping[int, Sequence[Snapshot]],
    *,
    pace: float,
    teams: Sequence[str],
    team_config: tuple[float, float],
    calibration: Mapping[str, Mapping[str, float]],
) -> dict[str, NDArray[Any]]:
    """Forecast target games using only strictly prior history and box lines.

    Select the latest eligible ratings, project minutes from earlier appearances,
    and calibrate the two raw margins. This path has no oracle-minutes branch.
    """
    targets = list(games)
    ei, team = [], []
    fits: dict[date, tuple[float, dict[str, float]]] = {}
    for g in targets:
        if g.home is None or g.away is None:
            raise ValueError(f"game {g.game_id} has no home/away metadata")
        eligible = [s for s in snapshots.get(g.season, ()) if s.as_of <= g.day]
        if not eligible:
            raise ValueError(f"no rating snapshot on or before {g.day}")
        snap = max(eligible, key=lambda s: s.as_of)
        home = project_minutes(box_index, g.season, g.home, g.day)
        away = project_minutes(box_index, g.season, g.away, g.day)
        h_net, _ = team_net(home.minutes, snap)
        a_net, _ = team_net(away.minutes, snap)
        ei.append((h_net - a_net) * pace / 100)
        if g.day not in fits:
            fits[g.day] = ridge_team_ratings(history, g.day, teams, *team_config)
        _, ratings = fits[g.day]
        team.append(ratings[g.home] - ratings[g.away])
    ei_raw = np.asarray(ei, dtype=np.float64)
    team_raw = np.asarray(team, dtype=np.float64)
    ei_pred = calibration["ei"]["a"] + calibration["ei"]["b"] * ei_raw
    team_pred = calibration["team_rating"]["a"] + calibration["team_rating"]["b"] * team_raw
    return {
        "game_id": np.asarray([g.game_id for g in targets], dtype=str),
        "ei": ei_pred,
        "team": team_pred,
    }
