"""Offline T−0 challenger (#1029). No prices or current game outcomes in predict()."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

import numpy as np
import pandas as pd  # type: ignore[import-untyped]

from bil.models.sub13_minutes import allocate


def rotation_delta(side: pd.DataFrame) -> float:
    """Points from a change in player exposure, not the full lineup's value."""
    if side.player_id.duplicated().any() or not np.isclose(side.min_t30.sum(), 240):
        raise ValueError("invalid original rotation")
    if not np.isfinite(side[["min_t30", "cond_min", "p_play"]]).all().all():
        raise ValueError("missing rotation input")
    # Preserve the scale of the archived p(play)^1.15 * conditional minutes model.
    w = np.where(side.p_play < 0.04, 0.0, side.p_play**1.15 * side.cond_min)
    revised = np.where(
        side.status == "out", 0.0, np.where(side.status == "available", side.cond_min, w)
    )

    def value(weights: np.ndarray) -> float:
        mins = allocate(dict(zip(side.player_id, weights, strict=True)))
        if mins is None:
            raise ValueError("insufficient eligible players")
        return float(sum(m * ratings[p] for p, m in mins.items()) / 48)

    ratings = dict(zip(side.player_id, side.net_rating, strict=True))
    delta = value(revised) - value(w)
    if not np.isfinite(delta):
        raise ValueError("missing player rating")
    return delta


@dataclass
class Strength:
    """Team strength in margin points, regressed toward the league over summer."""

    power: defaultdict[int, float] = field(default_factory=lambda: defaultdict(float))
    games: defaultdict[int, int] = field(default_factory=lambda: defaultdict(int))
    form: defaultdict[int, float] = field(default_factory=lambda: defaultdict(float))

    def offseason(self) -> None:
        for team in self.power:
            self.power[team] *= 0.6
        self.games.clear()
        self.form.clear()

    def predict(self, home: int, away: int, schedule: float) -> tuple[float, float]:
        return (self.power[home] - self.power[away] + schedule, self.form[home] - self.form[away])

    def learn(self, home: int, away: int, error: float, residual: float) -> None:
        for team, sign in ((home, 1), (away, -1)):
            gain = 0.028 + 0.5 / (10 + self.games[team])
            self.power[team] += sign * gain * max(-24, min(24, error))
            self.games[team] += 1
            self.form[team] = 0.97 * self.form[team] + sign * 0.01 * max(-25, min(25, residual))


def replay(games: pd.DataFrame) -> pd.DataFrame:
    """Score one fixed calendar; form coefficient refits only between seasons."""
    games = games.sort_values(["day", "game_id"]).reset_index(drop=True)
    if games.game_id.duplicated().any() or not games.year.is_monotonic_increasing:
        raise ValueError("invalid calendar")
    state = Strength()
    cross = 0.0
    square = 4000 * 0.6**2  # ridge penalty in native form points
    predictions = []
    for year, season in games.groupby("year", sort=False):
        state.offseason()
        coefficient = cross / square
        for _, slate in season.groupby("day", sort=False):
            updates = []
            for row in slate.itertuples():
                team, form = state.predict(row.home, row.away, row.schedule)
                if np.isnan(row.h2):
                    base = reference = team
                elif np.isnan(row.v1):
                    reference = row.h2
                    base = 0.7 * (0.75 * row.h2 + 0.25 * row.schedule) + 0.3 * team
                else:
                    base = reference = (row.h2 + row.v1) / 2
                prior = team if np.isnan(row.h2) else base + coefficient * form
                predictions.append((team, reference, prior, prior + row.delta))
                # Only the next slate can see these box statistics. Shrink unusually
                # hot three-point and foul shooting before updating team strength.
                err = row.margin - team - 0.25 * row.three - 0.8 * row.ft
                residual = row.margin - base - form - 0.65 * row.ft
                updates.append((row.home, row.away, err, residual))
                if year >= 2019:
                    cross += form * (row.margin - base)
                    square += form * form
            for args in updates:
                state.learn(*args)
    names = ["team", "reference", "prior", "candidate"]
    games[names] = predictions
    if not np.isfinite(games[names + ["margin", "three", "ft"]]).all().all():
        raise ValueError("non-finite forecast or box")
    return games
