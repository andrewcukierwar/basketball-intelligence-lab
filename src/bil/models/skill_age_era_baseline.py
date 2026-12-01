"""Replay frozen Skills states on a dated, outcome-independent forecast roster."""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from datetime import date

import numpy as np
from numpy.typing import NDArray

from bil.features.box import FEATURES, Appearance
from bil.features.skill_bundle import SkillBundle, check_bundle, rows_digest, stream_for
from bil.features.skill_decay import possession_exposure


class SkillsReplay:
    """Advance a saved Skills clock using batches of completed games."""

    def __init__(self, history: Sequence[Appearance], bundle: SkillBundle, opening: date) -> None:
        check_bundle(bundle, opening, bundle.scoring_season)
        if rows_digest(stream_for(history, bundle.history_seasons)) != bundle.source_view:
            raise ValueError("Skills replay history does not match the frozen bundle")
        if any(row.game_date >= opening for row in history):
            raise ValueError("Skills history contains rows on or after opening")
        params = [bundle.params[feature.code] for feature in FEATURES]
        self.rate = np.log(2) / np.asarray([p.half_life for p in params])
        self.k = np.asarray([p.k for p in params])
        self.per_day = np.asarray([p.clock == "day" for p in params])
        self.per_game = np.asarray([p.clock == "games" for p in params])
        self.per_possession = np.asarray([p.clock == "possessions" for p in params])
        self.league = np.zeros((2, len(params)))
        self.history: dict[int, tuple[date, NDArray[np.float64]]] = {}
        self.played: set[int] = set()
        self.last_ingested: date | None = None
        self.ingest(history)

    def ingest(self, rows: Sequence[Appearance]) -> None:
        if not rows:
            return
        stream = sorted(rows, key=lambda row: (row.game_date, row.game_id, row.player_id))
        if self.last_ingested is not None and stream[0].game_date <= self.last_ingested:
            raise ValueError("Skills input batches must be strictly chronological")
        possessions, _ = possession_exposure(stream)
        for row in stream:
            player = int(row.player_id)
            previous, sums = self.history.get(player, (row.game_date, np.zeros_like(self.league)))
            if player in self.history and previous == row.game_date:
                raise ValueError("player has multiple appearances on one Skills clock date")
            elapsed = (
                self.per_day * (row.game_date - previous).days
                + self.per_game
                + self.per_possession * possessions[row.key]
            )
            sums *= np.exp(-self.rate * elapsed)
            for column, feature in enumerate(FEATURES):
                count, opportunity = feature.numerator(row), feature.denominator(row)
                if count is not None and opportunity is not None:
                    sums[0, column] += count
                    sums[1, column] += opportunity / feature.scale
                    self.league[0, column] += count
                    self.league[1, column] += opportunity / feature.scale
            self.history[player] = (row.game_date, sums)
            if row.minutes_ms > 0:
                self.played.add(player)
        self.last_ingested = stream[-1].game_date

    def values(self, cutoff: date, players: Sequence[int]) -> NDArray[np.float64]:
        if self.last_ingested is not None and cutoff <= self.last_ingested:
            raise ValueError("Skills forecast requires strictly earlier history")
        values = np.full((len(players), len(FEATURES)), np.nan)
        league_rate = np.divide(
            self.league[0],
            self.league[1],
            out=np.full(len(FEATURES), np.nan),
            where=self.league[1] > 0,
        )
        for i, player in enumerate(players):
            if player not in self.played:
                continue
            previous, sums = self.history[player]
            numerator, exposure = sums * np.exp(
                -self.rate * self.per_day * (cutoff - previous).days
            )
            total = exposure + self.k
            values[i] = np.divide(
                numerator + self.k * league_rate,
                total,
                out=league_rate.copy(),
                where=total > 0,
            )
        return values


def baseline_days(
    rows: Sequence[Appearance], bundle: SkillBundle, rosters: Mapping[date, Sequence[int]]
) -> Iterator[tuple[date, NDArray[np.float64]]]:
    """Replay the same day, game and possession clocks as the archived snapshot path."""
    if not rosters:
        return
    first = min(rosters)
    prior = stream_for(rows, bundle.history_seasons)
    state = SkillsReplay(prior, bundle, first)
    stream = sorted(
        (row for row in stream_for(rows, (bundle.scoring_season,)) if row.game_date < max(rosters)),
        key=lambda row: row.game_date,
    )
    end = 0
    for cutoff, players in sorted(rosters.items()):
        start = end
        while end < len(stream) and stream[end].game_date < cutoff:
            end += 1
        state.ingest(stream[start:end])
        yield cutoff, state.values(cutoff, players)
