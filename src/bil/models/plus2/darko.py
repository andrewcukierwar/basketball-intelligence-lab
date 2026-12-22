"""DARKO+ v2 (#812): DARKO's state-space estimator with ageing, absence and role dynamics.

1. **Kalman skills.** Each box statistic is a hidden state that drifts between games and is
   observed with noise that falls with exposure.
2. **Box DPM.** Boosted trees map filtered skills, age and experience to impact.
3. **On-court DPM.** A decayed RAPM centred on box DPM, refit daily on actual points.

The variants change the state equation: expected drift with age, and extra process variance
after an absence or a change of role or team.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import date
from typing import Any

import numpy as np
from sklearn.ensemble import HistGradientBoostingRegressor  # type: ignore[import-untyped]

from bil.models.plus2.data import (
    CONTEXT,
    FIRST_LABEL_SEASON,
    LAST_SEASON,
    FloatArray,
    IntArray,
    Players,
    Possessions,
    calendar_origins,
)
from bil.models.plus2.epm import season_rows, tracking_line
from bil.models.plus2.solver import (
    DecayedTotals,
    Normal,
    TableRatings,
    apply,
    lineup_sum,
    next_error,
    ridge,
)

TUNE_SEASONS = (2018, 2019, 2020)
TUNE_DAYS = 7
SERVE_SEASONS = tuple(range(2021, LAST_SEASON + 1))
REPLICA_FIRST = 2018  # the replica's box history starts here
FIT_SEASONS = (2008, 2017)  # games whose one-step forecasts set the filter
OFFSEASON_DAYS = 60
REPLICA_SHAPE = (730.0, 6000.0, 12000.0)
HALF_LIVES = (365.0, 730.0, 1460.0)
PENALTIES = (3000.0, 6000.0, 12000.0, 24000.0)
LABEL_PENALTY = 2000.0
LABEL_YEARS = 3
LABEL_MIN_POSSESSIONS = 750.0
SEASON_PENALTY = 500.0
MIN_EXPOSURE = 25.0
AGE_KNOTS = np.array([19.0, 22.0, 25.0, 28.0, 31.0, 34.0, 38.0])
AGE_SMOOTH = 200.0
FIT_ROUNDS = 4
#: variance added by an event, as a share of one reference game's noise
SHOCK_GRID = np.array([0.0, 3e-4, 1e-3, 3e-3, 0.01, 0.02, 0.04, 0.08, 0.15, 0.3])
ABSENCE_GAMES = 3
ROLE_MINUTES = 10.0
WORKERS = 3

#: replica's thirteen statistics: numerator, denominator, scale, reference exposure
STATS = (
    ("fg2_pct", "fg2m", "fg2a", 1.0, 5.0), ("fg3_pct", "fg3m", "fg3a", 1.0, 5.0),
    ("ft_pct", "ftm", "fta", 1.0, 5.0), ("fg3_share", "fg3a", "fga", 1.0, 5.0),
    ("fga", "fga", "min", 36.0, 36.0), ("fta", "fta", "min", 36.0, 36.0),
    ("ast", "ast", "min", 36.0, 36.0), ("tov", "tov", "min", 36.0, 36.0),
    ("oreb", "oreb", "min", 36.0, 36.0), ("dreb", "dreb", "min", 36.0, 36.0),
    ("stl", "stl", "min", 36.0, 36.0), ("blk", "blk", "min", 36.0, 36.0),
    ("pf", "pf", "min", 36.0, 36.0),
)  # fmt: skip
K = len(STATS)
FIELDS = ("noise", "daily", "offseason", "revert", "start", "absence", "role")


@dataclass(frozen=True)
class Dynamics:
    """Per-statistic filter settings, each of shape (K,) or (K, candidates)."""

    noise: FloatArray
    daily: FloatArray
    offseason: FloatArray
    revert: FloatArray
    start: FloatArray
    absence: FloatArray
    role: FloatArray


@dataclass
class Games:
    """Player-games in date order, observations relative to the previous season's league."""

    player: IntArray
    day: IntArray
    season: IntArray
    y: FloatArray  # rows x K
    exposure: FloatArray  # rows x K, 1 = the reference exposure
    minutes: FloatArray
    absence: FloatArray  # weeks missed, known at tip-off
    role: FloatArray  # 1 when team or minutes level has just changed


def observations(players: Players) -> Games:
    box = players.box
    c = box.column
    fields = {n: c(n) for n in ("fg3m", "fg3a", "ftm", "fta", "fga", "min", "ast", "tov",
                                "oreb", "dreb", "stl", "blk", "pf")}  # fmt: skip
    fields["fg2m"], fields["fg2a"] = c("fgm") - c("fg3m"), c("fga") - c("fg3a")
    top = np.column_stack([fields[s[1]] for s in STATS])
    bottom = np.column_stack([fields[s[2]] for s in STATS])
    scale, unit = np.array([s[3] for s in STATS]), np.array([s[4] for s in STATS])
    league = np.zeros_like(top)
    for season in np.unique(box.season):
        known = box.season == max(season - 1, int(box.season[0]))
        league[box.season == season] = scale * top[known].sum(0) / bottom[known].sum(0)
    y = scale * top / np.maximum(bottom, 1e-9) - league
    absence, role = _events(players, fields["min"])
    return Games(
        box.player, box.day, box.season, np.where(bottom > 0, y, 0.0), bottom / unit,
        fields["min"], absence, role,
    )  # fmt: skip


def _events(players: Players, minutes: FloatArray) -> tuple[FloatArray, FloatArray]:
    """Weeks missed and role changes, from games before each row."""
    box = players.box
    schedule: dict[tuple[int, int], dict[int, int]] = defaultdict(dict)
    for i in range(box.player.size):
        schedule[int(box.team[i]), int(box.season[i])][int(box.day[i])] = int(box.game[i])
    calendar = {k: (np.array(sorted(v)), v) for k, v in schedule.items()}
    absence, role = np.zeros(box.player.size), np.zeros(box.player.size)
    previous: dict[int, int] = {}
    recent: dict[int, list[float]] = defaultdict(list)
    shifted: dict[int, bool] = defaultdict(bool)
    for i in range(box.player.size):
        p, day = int(box.player[i]), int(box.day[i])
        last = previous.get(p)
        if last is not None:
            moved = box.team[last] != box.team[i]
            if box.season[last] == box.season[i]:
                days, games = calendar[int(box.team[i]), int(box.season[i])]
                a, b = np.searchsorted(days, [int(box.day[last]) + 1, day])
                person = int(players.ids[p])
                missed = sum((games[int(d)], person) not in players.benched for d in days[a:b])
                if missed >= ABSENCE_GAMES:
                    absence[i] = min((day - int(box.day[last])) / 7.0, 20.0)
            past = recent[p]
            shift = np.mean(past[-5:]) - np.mean(past[-25:-5]) if len(past) >= 25 else 0.0
            changed = bool(abs(shift) > ROLE_MINUTES)
            role[i] = float(moved or (changed and not shifted[p]))
            shifted[p] = changed
        previous[p] = i
        recent[p].append(float(minutes[i]))
        del recent[p][:-25]
    return absence, role


class Filter:
    """All statistics for all players, advanced a day at a time."""

    def __init__(
        self,
        games: Games,
        dynamics: Dynamics,
        first: FloatArray,
        born: FloatArray,
        curves: dict[int, FloatArray] | None,
        first_season: int = 0,
    ) -> None:
        self.games, self.dynamics, self.curves, self.born = games, dynamics, curves, born
        wide = dynamics.noise.ndim == 2
        self.first = first[:, :, None] if wide else first
        shape = (first.shape[0], *dynamics.noise.shape)
        self.mean = np.broadcast_to(self.first, shape).copy()
        self.var = np.broadcast_to(dynamics.start, shape).copy()
        self.last = np.full(first.shape[0], -1)
        self.minutes = np.zeros(first.shape[0])
        self.cursor = int(np.searchsorted(games.season, first_season))
        self.loss = np.zeros(dynamics.noise.shape)

    def _predict(self, people: IntArray, day: int) -> tuple[FloatArray, FloatArray]:
        """States carried to ``day``. New players keep their starting state."""
        d, many = self.dynamics, self.dynamics.noise.ndim == 2
        seen = self.last[people] >= 0
        gap = np.where(seen, day - self.last[people], 0)
        off = (gap > OFFSEASON_DAYS).astype(float)

        def wide(x: FloatArray) -> FloatArray:
            return x[:, None, None] if many else x[:, None]

        mean = self.mean[people] * (1.0 - wide(off) * d.revert)
        if self.curves is not None:
            season = date.fromordinal(day)
            # November, because the 2019-20 finals ran into October
            curve = self.curves[season.year if season.month >= 11 else season.year - 1]
            age = np.nan_to_num((day - self.born[people]) / 365.25, nan=27.0)
            drift = _knots(age) @ curve * np.minimum(gap / 365.25, 1.0)[:, None]
            mean = mean + (drift[:, :, None] if many else drift)
        var = self.var[people] * (1.0 - wide(off) * d.revert) ** 2
        var = var + d.daily * wide(np.minimum(gap, OFFSEASON_DAYS))
        return mean, var + d.offseason * wide(off)

    def advance(self, day: int, score: tuple[int, int] | None = None) -> None:
        """Absorb games before ``day``."""
        g, d, many = self.games, self.dynamics, self.dynamics.noise.ndim == 2
        end = int(np.searchsorted(g.day, day, side="left"))
        while self.cursor < end:
            lo, today = self.cursor, int(g.day[self.cursor])
            hi = int(np.searchsorted(g.day, today, side="right"))
            people = g.player[lo:hi]
            mean, var = self._predict(people, today)
            shape = (slice(None), None, None) if many else (slice(None), None)
            var = var + d.absence * g.absence[lo:hi][shape] + d.role * g.role[lo:hi][shape]
            y, w = g.y[lo:hi], g.exposure[lo:hi]
            if many:
                y, w = y[:, :, None], w[:, :, None]
            total = var + d.noise / np.maximum(w, 1e-9)
            miss = y - mean
            if score is not None and score[0] <= g.season[lo] <= score[1]:
                nll = np.log(total) + miss**2 / total
                self.loss += np.sum(np.where(w > 0, nll, 0.0), axis=0)
            gain = np.where(w > 0, var / total, 0.0)
            self.mean[people] = mean + gain * miss
            self.var[people] = (1.0 - gain) * var
            self.last[people] = today
            self.minutes[people] += g.minutes[lo:hi]
            self.cursor = hi

    def skills(self, day: int) -> tuple[FloatArray, FloatArray]:
        self.advance(day)
        return self._predict(np.arange(self.last.size), day)


def _knots(age: FloatArray) -> FloatArray:
    """Piecewise-linear weights on ``AGE_KNOTS``, flat outside them."""
    at = np.clip(age, AGE_KNOTS[0], AGE_KNOTS[-1])
    j = np.clip(np.searchsorted(AGE_KNOTS, at, side="right") - 1, 0, AGE_KNOTS.size - 2)
    t = (at - AGE_KNOTS[j]) / (AGE_KNOTS[j + 1] - AGE_KNOTS[j])
    out = np.zeros((at.size, AGE_KNOTS.size))
    out[np.arange(at.size), j], out[np.arange(at.size), j + 1] = 1.0 - t, t
    return out


def ageing_curves(games: Games, born: FloatArray) -> dict[int, FloatArray]:
    """Season -> knots x K yearly change, from pairs of seasons finished before it.

    Changes are relative to the league, smoothed by a second-difference penalty and weighted
    by the pair's harmonic exposure.
    """
    size, seasons = born.size, np.unique(games.season)
    rate, weight = {}, {}
    for s in seasons:
        at = games.season == s
        total, seen = np.zeros((size, K)), np.zeros((size, K))
        np.add.at(total, games.player[at], games.y[at] * games.exposure[at])
        np.add.at(seen, games.player[at], games.exposure[at])
        rate[s], weight[s] = total / np.maximum(seen, 1e-9), seen
    bend = np.diff(np.eye(AGE_KNOTS.size), n=2, axis=0)
    gram = np.zeros((K, AGE_KNOTS.size, AGE_KNOTS.size))
    moment = np.zeros((K, AGE_KNOTS.size))
    curves = {int(seasons[0]): np.zeros((AGE_KNOTS.size, K))}
    for s in seasons[1:].tolist():
        out = np.zeros((AGE_KNOTS.size, K))
        for k in range(K):
            if np.trace(gram[k]) > 0:
                penalty = AGE_SMOOTH * bend.T @ bend + 5.0 * np.eye(AGE_KNOTS.size)
                out[:, k] = np.linalg.solve(gram[k] + penalty, moment[k])
        curves[s] = out  # before this season's pair is added
        if s - 1 in rate:
            a, b = weight[s - 1], weight[s]
            both = 2 * a * b / np.maximum(a + b, 1e-9)
            x = _knots(np.nan_to_num((date(s, 7, 15).toordinal() - born) / 365.25, nan=27.0))
            for k in range(K):
                keep = (np.minimum(a[:, k], b[:, k]) >= 5.0) & np.isfinite(born)
                w = both[keep, k] / 25.0
                change = rate[s][keep, k] - rate[s - 1][keep, k]
                gram[k] += x[keep].T @ (x[keep] * w[:, None])
                moment[k] += x[keep].T @ (w * change)
    curves[int(seasons[-1]) + 1] = curves[int(seasons[-1])]
    return curves


def starting_state(players: Players, games: Games) -> FloatArray:
    """Debut-season rates from draft slot, age and height, on debuts through 2017-18.

    Age and height are as of the draft for a drafted player and the debut for anyone else, so
    a pick's rating does not depend on when he first plays. Rows through 2017-18 only train.
    """
    size = players.ids.size
    debut = np.full(size, 9999)
    np.minimum.at(debut, games.player, games.season)
    entry = debut.copy()
    for p, (year, _) in players.draft.items():
        entry[players.index[p]] = min(year, debut[players.index[p]])
    age = np.zeros(size)
    for s in np.unique(entry):
        year = min(int(s), LAST_SEASON + 1)
        at = entry == s
        age[at] = players.age(date(year, 10, 1).toordinal())[at]
    pick = np.full(size, 75.0)
    for p, (_, slot) in players.draft.items():
        pick[players.index[p]] = slot
    height = players.height_at(np.maximum(entry, FIT_SEASONS[1]))
    x = np.column_stack(
        [np.log(pick), pick >= 75, np.nan_to_num(age, nan=23.0),
         np.nan_to_num(height, nan=78.0), np.isnan(height)]
    ).astype(float)  # fmt: skip
    fit = (debut >= 1997) & (debut <= FIT_SEASONS[1])
    at = games.season == debut[games.player]
    total, seen = np.zeros((size, K)), np.zeros((size, K))
    np.add.at(total, games.player[at], (games.y * games.exposure)[at])
    np.add.at(seen, games.player[at], games.exposure[at])
    out = np.zeros((size, K))
    for k in range(K):
        use = fit & (seen[:, k] >= 5.0)
        model = ridge(x[use], (total[use, k] / seen[use, k]), np.sqrt(seen[use, k]), 10.0)
        out[:, k] = apply(model, x)
    return out


def fit_dynamics(
    games: Games, first: FloatArray, born: FloatArray, curves: Any, begin: Dynamics | None = None
) -> Dynamics:
    """One-step predictive likelihood on 2008-09 to 2017-18, one setting at a time.

    With ``begin`` the search starts there and adds the absence and role variances, so a
    shock is kept only where it improves the forecast.
    """
    at = (games.season >= FIT_SEASONS[0]) & (games.season <= FIT_SEASONS[1])
    w, y = games.exposure[at], games.y[at]
    spread = np.sum(w * y**2, axis=0) / np.maximum(np.sum(w > 0, axis=0), 1)
    current = Dynamics(
        noise=spread * 0.8, daily=spread * 2e-4, offseason=spread * 0.01,
        revert=np.full(K, 0.05), start=spread * 0.2,
        absence=np.zeros(K), role=np.zeros(K),
    )  # fmt: skip
    steps = np.array([0.0, 0.1, 0.25, 0.5, 0.8, 1.0, 1.25, 2.0, 4.0, 10.0])
    stop = date(FIT_SEASONS[1] + 1, 8, 1).toordinal()
    names = ["noise", "daily", "offseason", "revert", "start"]
    if begin is not None:
        current, names = begin, ["absence", "role", *names]
    for _ in range(FIT_ROUNDS):
        for name in names:
            grid = getattr(current, name)[:, None] * steps
            if name in ("absence", "role"):
                grid = spread[:, None] * SHOCK_GRID
            if name in ("noise", "start"):
                grid = np.maximum(grid, spread[:, None] * 1e-3)
            if name == "revert":
                grid = np.minimum(grid, 0.9)
            trial = {f: np.repeat(getattr(current, f)[:, None], steps.size, 1) for f in FIELDS}
            trial[name] = grid
            run = Filter(games, Dynamics(**trial), first, born, curves)
            run.advance(stop, score=FIT_SEASONS)
            best = np.argmin(run.loss, axis=1)
            current = replace(current, **{name: grid[np.arange(K), best]})
    return current


# --- impact ----------------------------------------------------------------------------


@dataclass(frozen=True)
class Arm:
    first_season: int
    ageing: bool
    shocks: bool
    tracking: bool
    tuned: bool


ARMS = {
    "native_replica": Arm(REPLICA_FIRST, False, False, False, False),
    "data_refresh": Arm(0, False, False, True, False),
    "ageing": Arm(0, True, False, True, False),
    "shocks": Arm(0, True, True, True, False),
    "oncourt": Arm(0, False, False, True, True),
    "full": Arm(0, True, True, True, True),
}


def _start(season: int) -> int:
    return date(season, 10, 14).toordinal() if season != 2020 else date(2020, 11, 1).toordinal()


class Pipeline:
    def __init__(self, poss: Possessions, players: Players) -> None:
        self.poss, self.players, self.n = poss, players, poss.players.size
        self.games = observations(players)
        self.curves = ageing_curves(self.games, players.birth)
        self.first = starting_state(players, self.games)
        seasons = np.unique(poss.season)
        level = (poss.season[:, None] == seasons[None]).astype(float)
        self.extra = np.column_stack([np.ones(poss.y.size), poss.context, poss.playoff, level])
        self.extra_penalty = np.r_[
            np.full(2 + len(CONTEXT), 1e-3), np.full(seasons.size, SEASON_PENALTY)
        ]
        self.labels = self._labels()
        born, games = players.birth, self.games
        plain = fit_dynamics(games, self.first, born, None)
        ageing = fit_dynamics(games, self.first, born, self.curves)
        shocks = fit_dynamics(games, self.first, born, self.curves, ageing)
        self.dynamics = {(False, False): plain, (True, False): ageing, (True, True): shocks}

    def _labels(self) -> dict[int, tuple[FloatArray, FloatArray]]:
        """Season t -> prior-free RAPM over seasons t-2 to t and its possessions."""
        normal = Normal(
            self.poss, self.poss.y, np.ones(self.poss.y.size), self.extra, None,
            first_day=_start(FIRST_LABEL_SEASON),
        )  # fmt: skip
        normal.advance(_start(FIRST_LABEL_SEASON))
        marks, out = {FIRST_LABEL_SEASON: (normal.gram.copy(), normal.moment.copy())}, {}
        for season in range(FIRST_LABEL_SEASON, LAST_SEASON):
            normal.advance(_start(season + 1))
            marks[season + 1] = normal.gram.copy(), normal.moment.copy()
            begin = season - LABEL_YEARS + 1
            if begin < FIRST_LABEL_SEASON:
                continue
            window = Normal(self.poss, self.poss.y, normal.weight, self.extra, None)
            gram, moment = marks.pop(begin)
            window.gram, window.moment = normal.gram - gram, normal.moment - moment
            theta, _, _ = window.solve(
                np.zeros(2 * self.n), np.full(2 * self.n, LABEL_PENALTY), self.extra_penalty
            )
            out[season] = (
                theta.reshape(2, self.n).T, window.exposure.reshape(2, self.n).min(axis=0)
            )  # fmt: skip
        return out

    def box_prior(
        self, arm: Arm, days: Sequence[tuple[int, int]]
    ) -> tuple[dict[int, FloatArray], dict[int, tuple[float, float]]]:
        """Box DPM by origin, and the value of an unknown player by season."""
        players, size = self.players, self.players.ids.size
        dynamics = self.dynamics[arm.ageing, arm.shocks]
        state = Filter(
            self.games, dynamics, self.first if arm.tracking else np.zeros((size, K)),
            players.birth, self.curves if arm.ageing else None, arm.first_season,
        )  # fmt: skip
        rich = [
            DecayedTotals(r.player, r.day, r.values, np.full(r.values.shape[1], 365.0), size)
            for r in (players.track, players.matchup)
        ]
        who, when, _, values = season_rows(players)
        seasonal = DecayedTotals(who, when, values, np.full(values.shape[1], 365.0), size)

        def features(day: int) -> list[FloatArray]:
            mean, var = state.skills(day)
            age = np.nan_to_num(players.age(day), nan=26.0)
            base = np.column_stack(
                [mean, age, np.log1p(state.minutes), np.mean(var / dynamics.start, axis=1)]
            )
            if not arm.tracking:
                return [base, base]
            totals = [r.advance(day) for r in rich]
            lines = tracking_line(totals[0], totals[1], seasonal.advance(day))
            unknown = totals[0][:, 0] < 60.0 * 100  # under 100 tracked minutes
            out = []
            for line in lines:
                line = line.copy()
                line[unknown] = np.nan
                out.append(np.concatenate([base, line], axis=1))
            return out

        of = players.of_panel
        rows: dict[int, tuple[list[FloatArray], FloatArray, FloatArray]] = {}
        out: dict[int, FloatArray] = {}
        cold: dict[int, tuple[float, float]] = {}
        # Origins and season-end snapshots in one pass, because the filter only moves forward.
        ends = [
            (_start(t + 1) - 40, -1, t) for t in self.labels if t >= max(arm.first_season, 2005)
        ]
        models: list[Any] = []
        fitted = -1
        for day, season, label in sorted([(d, s, -1) for s, d in days] + ends):
            x = features(day)
            if label >= 0:
                target, seen = self.labels[label]
                keep = (seen >= LABEL_MIN_POSSESSIONS) & (state.last[of] >= 0)
                rows[label] = [v[of[keep]] for v in x], target[keep], seen[keep]
                continue
            if fitted != season:
                past = [rows[t] for t in rows if t < season]
                weight = np.concatenate([r[2] for r in past])
                models = [
                    HistGradientBoostingRegressor(
                        max_iter=150, learning_rate=0.05, max_depth=3, min_samples_leaf=30,
                        l2_regularization=10.0, early_stopping=False, random_state=0,
                    ).fit(
                        np.concatenate([r[0][k] for r in past]),
                        np.concatenate([r[1][:, k] for r in past]),
                        sample_weight=weight / weight.mean(),
                    )
                    for k in (0, 1)
                ]  # fmt: skip
                fitted = season
                # rotation-fringe players, not an average one
                total = self.labels[season - 1][1]
                fringe = of[(total > 0) & (total < 2 * LABEL_MIN_POSSESSIONS)]
                cold[season] = tuple(float(models[k].predict(x[k][fringe]).mean()) for k in (0, 1))  # type: ignore[assignment]
            out[day] = np.column_stack([models[k].predict(x[k]) for k in (0, 1)])
        return out, cold

    def fit(
        self,
        prior: dict[int, FloatArray],
        days: Sequence[tuple[int, int]],
        half_life: float,
        pairs: Sequence[tuple[float, float]],
        variance_every: int = 0,
    ) -> list[dict[int, Any]]:
        n, of = self.n, self.players.of_panel
        normal = Normal(self.poss, self.poss.y, np.ones(self.poss.y.size), self.extra, half_life)
        out: list[dict[int, Any]] = [{} for _ in pairs]
        for i, (_, day) in enumerate(days):
            normal.advance(day)
            for j, (o, d) in enumerate(pairs):
                out[j][day] = normal.solve(
                    prior[day][of].T.ravel(), np.repeat([o, d], n), self.extra_penalty,
                    MIN_EXPOSURE, variance=bool(variance_every) and i % variance_every == 0,
                )  # fmt: skip
        return out

    def tune(
        self, prior: dict[int, FloatArray], days: Sequence[tuple[int, int]]
    ) -> tuple[tuple[float, float, float], dict[str, float]]:
        """Half-life and penalties by error on actual points over the next seven days."""
        poss, n = self.poss, self.n
        pairs = [(o, d) for o in PENALTIES for d in PENALTIES]
        table = {}
        with ThreadPoolExecutor(WORKERS) as pool:
            jobs = {h: pool.submit(self.fit, prior, days, h, pairs) for h in HALF_LIVES}
        for half_life, job in jobs.items():
            for pair, fit in zip(pairs, job.result(), strict=True):
                total, count = 0.0, 0
                for season in TUNE_SEASONS:
                    blocks = []
                    for day in (d for s, d in days if s == season):
                        lo, hi = poss.rows(day, day + TUNE_DAYS)
                        theta, level, _ = fit[day]
                        value = lineup_sum(poss, lo, hi, theta[:n], theta[n:])
                        blocks.append((lo, hi, self.extra[lo:hi] @ level + value))
                    part = next_error(poss, poss.y, season, blocks)
                    total, count = total + part[0], count + part[1]
                table[half_life, *pair] = total / count
        best = min(table, key=lambda key: table[key])
        return best, {"/".join(f"{v:g}" for v in key): e for key, e in table.items()}


def build(poss: Possessions, players: Players) -> tuple[dict[str, TableRatings], dict[str, Any]]:
    pipe = Pipeline(poss, players)
    tuning = calendar_origins(poss, TUNE_SEASONS, TUNE_DAYS)
    serving = [
        (s, d) for s in SERVE_SEASONS for d in np.unique(poss.day[poss.season == s]).tolist()
    ]
    # the tuned arms share the box prior of the arm they tune
    source = {"oncourt": "data_refresh", "full": "shocks"}
    with ThreadPoolExecutor(WORKERS) as pool:
        jobs = {
            name: pool.submit(pipe.box_prior, arm, [*tuning, *serving] if arm.tracking else serving)
            for name, arm in ARMS.items()
            if name not in source
        }
    boxes = {name: job.result() for name, job in jobs.items()}
    tuned, tables = {}, {}
    for name, base in source.items():
        boxes[name] = boxes[base]
        tuned[name], tables[name] = pipe.tune(boxes[base][0], tuning)
    with ThreadPoolExecutor(WORKERS) as pool:
        fits = {
            name: pool.submit(pipe.fit, boxes[name][0], serving, shape[0], [shape[1:]], 60)
            for name in ARMS
            for shape in [tuned.get(name, REPLICA_SHAPE)]
        }
    n, box = pipe.n, players.box
    column = np.full(players.ids.size, -1)
    column[players.of_panel] = np.arange(n)
    fitted = column >= 0
    noise = float(np.var(poss.y[poss.season == TUNE_SEASONS[-1]]))
    ratings, spread = {}, {}
    for name in ARMS:
        solved = fits[name].result()[0]
        prior, unknown = boxes[name]
        table, cold, deviations = {}, {}, []
        for season, day in serving:
            theta, _, inverse = solved[day]
            listed = np.zeros(players.ids.size, dtype=bool)
            listed[box.player[(box.season >= season - 1) & (box.day < day)]] = True
            if ARMS[name].tracking:
                listed[[players.index[p] for p, (y, _) in players.draft.items() if y == season]] = (
                    True
                )
            value = prior[day].copy()
            value[fitted, 0] = theta[:n][column[fitted]]
            value[fitted, 1] = theta[n:][column[fitted]]
            table[day] = players.ids[listed], value[listed, 0], value[listed, 1]
            cold[day] = unknown[season]
            if inverse is not None:
                own = column[listed & fitted]
                total = inverse[0] + inverse[1] + 2 * inverse[2]
                deviations.append(float(np.sqrt(noise * total[own]).mean()))
        ratings[name] = TableRatings(f"darko_native_{name}", table, cold)
        spread[name] = float(np.mean(deviations))
    names = [s[0] for s in STATS]
    audit = {
        "tuned": {k: dict(zip(("half_life", "o", "d"), v, strict=True)) for k, v in tuned.items()},
        "tuning_error": tables,
        "dynamics": {
            f"ageing={a} shocks={s}": {
                f: dict(zip(names, getattr(d, f).tolist(), strict=True)) for f in FIELDS
            }
            for (a, s), d in pipe.dynamics.items()
        },
        "ageing_2025": {
            n: pipe.curves[LAST_SEASON][:, i].round(4).tolist() for i, n in enumerate(names)
        },
        "events": {
            "absences": int((pipe.games.absence > 0).sum()),
            "role_changes": int(pipe.games.role.sum()),
        },
        "mean_posterior_sd": spread,
        "input_hashes": players.hashes,
    }
    return ratings, audit
