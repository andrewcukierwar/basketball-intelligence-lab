"""Replay frozen Skills states on a dated, outcome-independent forecast roster."""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from datetime import date

import numpy as np
from numpy.typing import NDArray

from bil.features.box import FEATURES, Appearance
from bil.features.skill_bundle import SkillBundle, check_bundle, rows_digest, stream_for
from bil.features.skill_decay import possession_exposure


def baseline_days(
    rows: Sequence[Appearance], bundle: SkillBundle, rosters: Mapping[date, Sequence[int]]
) -> Iterator[tuple[date, NDArray[np.float64]]]:
    """Replay the same day, game and possession clocks as the archived snapshot path."""
    if not rosters:
        return
    season = bundle.scoring_season
    check_bundle(bundle, min(rosters), season)
    if rows_digest(stream_for(rows, bundle.history_seasons)) != bundle.source_view:
        raise ValueError("Skills replay history does not match the frozen bundle")

    stream = sorted(
        (
            row
            for row in stream_for(rows, (*bundle.history_seasons, season))
            if row.game_date < max(rosters)
        ),
        key=lambda row: (row.game_date, row.game_id, row.player_id),
    )
    possessions, _ = possession_exposure(stream)
    params = [bundle.params[feature.code] for feature in FEATURES]
    clocks = tuple(p.clock for p in params)
    rate = np.log(2) / np.asarray([p.half_life for p in params])
    k = np.asarray([p.k for p in params])
    per_day = np.asarray([clock == "day" for clock in clocks])
    per_game = np.asarray([clock == "games" for clock in clocks])
    per_possession = np.asarray([clock == "possessions" for clock in clocks])
    league = np.zeros((2, len(params)))
    history: dict[int, tuple[date, NDArray[np.float64]]] = {}
    played = set()
    pending = iter(stream)
    row = next(pending, None)
    for cutoff, players in sorted(rosters.items()):
        while row is not None and row.game_date < cutoff:
            player = int(row.player_id)
            previous, sums = history.get(player, (row.game_date, np.zeros_like(league)))
            if player in history and previous == row.game_date:
                raise ValueError("player has multiple appearances on one Skills clock date")
            elapsed = (
                per_day * (row.game_date - previous).days
                + per_game
                + per_possession * possessions[row.key]
            )
            sums *= np.exp(-rate * elapsed)
            for column, feature in enumerate(FEATURES):
                count, opportunity = feature.numerator(row), feature.denominator(row)
                if count is not None and opportunity is not None:
                    sums[0, column] += count
                    sums[1, column] += opportunity / feature.scale
                    league[0, column] += count
                    league[1, column] += opportunity / feature.scale
            history[player] = (row.game_date, sums)
            if row.minutes_ms > 0:
                played.add(player)
            row = next(pending, None)

        values = np.full((len(players), len(params)), np.nan)
        league_rate = np.divide(
            league[0], league[1], out=np.full(len(params), np.nan), where=league[1] > 0
        )
        for i, player in enumerate(players):
            if player not in played:
                continue
            previous, sums = history[player]
            numerator, exposure = sums * np.exp(-rate * per_day * (cutoff - previous).days)
            total = exposure + k
            values[i] = np.divide(
                numerator + k * league_rate, total, out=league_rate.copy(), where=total > 0
            )
        yield cutoff, values
