"""Player-only impact from past roles and adaptive lineup residuals (#982).

The box-to-impact map changes only between seasons. Box form and residuals
change daily. A positive defensive rating means fewer points allowed.
"""

from __future__ import annotations

from collections.abc import Sequence
from copy import copy, deepcopy
from dataclasses import dataclass, replace
from itertools import groupby

import numpy as np
from numpy.typing import NDArray

from bil.models import bil_xrapm_pure as pure

Float = NDArray[np.float64]
Ints = NDArray[np.int64]
FILTER_START = 2010
BOX_WEIGHT = (1.02, 0.85)  # offense and defense, chosen on development seasons
# Keep #859's context and exact Gaussian update. Zero all team variances so
# no score is credited to a franchise (including in the posterior covariance).
RULES = replace(
    pure.SETTINGS,
    entry_team=0.0,
    season_team=0.0,
    day_team=0.0,
    entry_offense=0.35,
    entry_defense=1.4,
    day_offense=1e-4,
    season_offense=0.05,
    trade_offense=0.00335,
)
TREND = (0, 1, 2, 9, 11, 12, 14, 18, 19, 21)
BASE = 28 + len(TREND)
ROLE = (
    "experience",
    "new",
    "recent_minutes",
    "minutes_change",
    "absence",
    "part_time",
    "starter_minutes",
    "minutes_points",
    "minutes_usage",
    "minutes_shooting",
    "minutes_assists",
    "minutes_rebounds",
    "new_minutes",
    "new_usage",
    "change_usage_interaction",
    "change_scoring_interaction",
)
# Fast deviations per box possession, centered on fixed rough basketball rates.
# Smoothing pulls a small or old sample toward zero. The ridge learns the signs.
FAST = {
    "pts": (0.225, 10),
    "ast": (0.05, 20),
    "tov": (0.028, 30),
    "stl": (0.015, 50),
    "blk": (0.01, 50),
    "oreb": (0.02, 30),
    "dreb": (0.065, 20),
    "pf": (0.04, 30),
    "fga": (0.18, 10),
    "fg3a": (0.066, 20),
    "fta": (0.05, 20),
    "pie": (0.08, 10),
}
GAPS = ((2, 7), (10, 20), (45, 60), (150, 90), (300, 150))
ACTIVITY = (
    "tenure",
    "past_eight",
    "past_twelve",
    "first_three",
    "first_500",
    "long_career",
    "mileage",
    "days_since",
    "long_load",
    "short_load",
    "long_games",
    "short_games",
    "medium_games",
    "short_possessions",
    "short_assists",
    "short_usage",
    "short_plus_minus",
    *("short_" + name for name in FAST),
    "short_shooting",
    *(f"gap_{d}" for d, _ in GAPS),
)
WIDTH = BASE + len(ROLE) + len(ACTIVITY)


@dataclass(frozen=True)
class Form:
    x: Float
    career: Float
    speed: Float
    through: int


class History:
    """Decayed appearances as of the start of a calendar day."""

    def __init__(self, players: Ints, logs: pure.BoxLogs) -> None:
        if not players.size or (np.diff(players) <= 0).any() or (np.diff(logs.day) < 0).any():
            raise ValueError("player index or box dates out of order")
        self.index = np.searchsorted(players, logs.player)
        if (self.index >= players.size).any() or not np.array_equal(
            players[self.index], logs.player
        ):
            raise ValueError("box player missing from index")
        if (
            logs.values.shape != (logs.day.size, len(pure._COLUMNS))
            or not np.isfinite(logs.values).all()
            or (logs.values[:, 0] <= 0).any()
        ):
            raise ValueError("invalid appearances")
        self.logs = logs
        self.used = self.day = 0
        self.career = np.zeros(players.size)
        self.first = np.full(players.size, np.iinfo(np.int32).max, dtype=np.int64)
        self.last = np.zeros(players.size, dtype=np.int64)
        self.total = [np.zeros((players.size, logs.values.shape[1])) for _ in range(3)]

    def preview(self, day: int) -> Form:
        """Read another date without changing the path of later updates."""
        h = copy(self)  # share immutable logs and index
        h.career, h.first, h.last = self.career.copy(), self.first.copy(), self.last.copy()
        h.total = [t.copy() for t in self.total]
        return h.before(day)

    def before(self, day: int) -> Form:
        if day <= self.day:
            raise ValueError("history must advance by date")
        logs = self.logs
        end = int(logs.day.searchsorted(day, side="left"))
        rows = slice(self.used, end)
        who, dates, values = self.index[rows], logs.day[rows], logs.values[rows]
        for totals, life in zip(self.total, (*pure.LIVES, 21.0), strict=True):
            if self.day:
                totals *= 2.0 ** (-(day - self.day) / life)
            np.add.at(totals, who, values * (2.0 ** ((dates - day) / life))[:, None])
        np.add.at(self.career, who, values[:, pure._C["poss"]])
        np.minimum.at(self.first, who, dates)
        np.maximum.at(self.last, who, dates)
        self.used, self.day = end, day

        # #859's 28 long rates and ten trends, without draft or birth data.
        seen = self.career > 0
        long = pure._rates(self.total[0], 1.0, seen)
        recent = pure._rates(self.total[1], 0.5, seen)
        slow = long[18] * 10 + 20
        fast = self.total[2]
        mpg = (fast[:, pure._C["min"]] + 4 * slow) / (fast[:, pure._C["games"]] + 4)
        change = (mpg - slow) / 8
        new = 1 / (1 + self.career / 2500)
        role = np.clip((mpg - 24) / 10, -2, 2)
        missed = np.where(seen, np.clip((day - self.last - 7) / 90, 0, 1), 0)
        x = np.column_stack(
            [
                *long,
                *(recent[i] - long[i] for i in TREND),
                np.log1p(self.career / 1000) - 1.5,
                new,
                role,
                change,
                missed,
                np.maximum(-role - 0.6, 0),
                np.maximum(role - 0.6, 0),
                role * long[0],
                role * long[12],
                role * long[14],
                role * long[1],
                role * long[6],
                new * role,
                new * long[12],
                change * long[12],
                change * long[0],
                self._activity(day, seen),
            ]
        )
        # Variance multiplier, not a direct multiplier on a rating.
        speed = 0.65 + 1.9 * new + np.minimum(np.abs(change), 1.5)
        return Form(x, self.career.copy(), speed, int(logs.day[end - 1]) if end else 0)

    def _activity(self, day: int, seen: NDArray[np.bool_]) -> Float:
        """Tenure, appearance frequency, recent production and gaps. No ages or DNP labels."""
        long, medium, fast = self.total
        c = pure._C
        years = np.clip((day - self.first) / 365.25, 0, 20)
        away = day - self.last
        games = long[:, c["games"]]
        recent = fast[:, c["games"]]
        poss = fast[:, c["poss"]]
        shots = fast[:, c["fga"]] + 0.44 * fast[:, c["fta"]]
        x = np.column_stack(
            [
                years / 5,
                np.maximum(years - 8, 0) / 3,
                np.maximum(years - 12, 0) / 2,
                np.maximum(3 - years, 0) / 3,
                1 / (1 + self.career / 500),
                np.log1p(self.career / 20000),
                np.sqrt(self.career + 1) / 200,
                np.minimum(away / 25, 2),
                (long[:, c["min"]] - 20 * games) / (games + 5) / 10,
                (fast[:, c["min"]] - 20 * recent) / (recent + 3) / 10,
                np.log1p(games / 10),
                np.log1p(recent / 3),
                np.log1p(medium[:, c["games"]] / 4),
                (poss - 40 * recent) / (recent + 3) / 20,
                (fast[:, c["assists"]] - 0.12 * poss) / (poss + 200) * 5,
                (fast[:, c["usage"]] - 0.2 * poss) / (poss + 200) * 5,
                fast[:, c["plus_minus"]] / (poss + 500) * 10,
                *(
                    (fast[:, c[name]] - rate * poss) / (poss + 200) * scale
                    for name, (rate, scale) in FAST.items()
                ),
                (fast[:, c["pts"]] - 1.1 * shots) / (shots + 80) * 5,
                *(np.clip((away - delay) / span, 0, 1) for delay, span in GAPS),
            ]
        )
        x[~seen] = 0
        return x


class Prior:
    """Expanding ridge of signed lineup features with a free level per season."""

    def __init__(self) -> None:
        n = pure.CONTEXT + 2 * WIDTH
        self.gram = np.zeros((n, n))
        self.moment = np.zeros(n)
        self.past = np.zeros((n - 1, n - 1))
        self.right = np.zeros(n - 1)
        self.season = 0

    def start(self, season: int) -> tuple[Float, Float]:
        if season <= self.season:
            raise ValueError("seasons must advance")
        gram, moment = pure._without_intercept(self.gram, self.moment)
        self.past += gram
        self.right += moment
        self.gram.fill(0)
        self.moment.fill(0)
        self.season = season

        def solve(k: int) -> Float:
            c = pure.CONTEXT - 1
            cols = np.r_[0 : c + k, c + WIDTH : c + WIDTH + k]
            ridge = np.where(np.arange(k) < BASE, 1.0, 4.0)
            penalty = np.r_[
                np.full(c, 10.0), RULES.ridge_offense * ridge, RULES.ridge_defense * ridge
            ]
            beta = pure._solve(self.past[np.ix_(cols, cols)] + np.diag(penalty), self.right[cols])
            return beta[c:].reshape(2, k).T

        return solve(WIDTH), solve(BASE)

    def add(self, block: pure.Block, x: Float) -> None:
        """Project the daily sufficient statistics onto role features for next season."""
        if block.season != self.season or block.week != block.last_day:
            raise ValueError("expected a daily block in the current season")
        c, m = pure.CONTEXT, block.players.size
        keep = np.r_[0:c, pure.FIXED : pure.FIXED + 2 * m]
        f = x[block.players]
        design = np.zeros((c + 2 * m, c + 2 * WIDTH))
        design[:c, :c] = np.eye(c)
        design[c : c + m, c : c + WIDTH] = f
        design[c + m :, c + WIDTH :] = f
        self.gram += design.T @ (block.gram[np.ix_(keep, keep)] @ design)
        self.moment += design.T @ block.moment[keep]


class Residual:
    """#859's full covariance filter, with optional player-specific process noise."""

    def __init__(self, size: int, adaptive: bool) -> None:
        variance = np.r_[1e4, np.full(pure.CONTEXT - 1, 100.0), np.zeros(2 * pure.TEAMS)]
        self.state = pure._State(cov=np.diag(variance))
        self.last_seen = np.zeros(size, dtype=np.int64)
        self.team = np.full(size, -1)
        self.season = self.day = 0
        self.adaptive = adaptive

    def advance(self, season: int, day: int, speed: Float) -> None:
        """Apply the seasonal transition or daily drift before forecasting."""
        if day <= self.day or season < self.season:
            raise ValueError("filter dates out of order")
        if self.season and season != self.season:
            self.state = pure._new_season(self.state, day, self.last_seen, RULES)
            added = (RULES.season_offense, RULES.season_defense)
        else:
            elapsed = day - self.day if self.day else 0
            if elapsed:
                pure._drift(self.state, elapsed, RULES)
            added = (RULES.day_offense * elapsed, RULES.day_defense * elapsed)
        if self.adaptive:
            ids = self.state.players
            for j, var in enumerate(added):
                cols = pure.FIXED + ids.size * j + np.arange(ids.size)
                # The base transition already added one unit of process noise.
                self.state.cov[cols, cols] += var * (speed[ids] - 1)
        self.season, self.day = season, day

    def observe(self, b: pure.Block, prior: Float) -> None:
        if b.week != self.day or b.last_day != self.day or b.season != self.season:
            raise ValueError("only today's completed block can update the filter")
        self.state = state = pure._enter(self.state, b.players, RULES)
        # A transfer is known here, after that day's snapshot was made.
        moved = []
        for i, p in enumerate(state.players.tolist()):
            if p in b.team_of:
                t = b.team_of[p]
                if self.team[p] >= 0 and self.team[p] != t:
                    moved.append(i)
                self.team[p] = t
        if moved:
            at = pure.FIXED + np.asarray(moved)
            state.cov[at, at] += RULES.trade_offense
            at += state.players.size
            state.cov[at, at] += RULES.trade_defense
        self.last_seen[b.players] = self.day
        pure._absorb(state, b, (prior[:, 0], prior[:, 1]), RULES)

    def effects(self, order: Ints) -> Float:
        return self.state.mean[pure.FIXED :].reshape(2, -1).T[order]

    def spread(self, order: Ints) -> Float:
        """Conditional SD of centered O, D and net, holding the box map fixed."""
        k = order.size
        c = self.state.cov[pure.FIXED :, pure.FIXED :]

        def centered(x: Float) -> Float:
            return np.diag(x) - x.mean(0) - x.mean(1) + x.mean()

        o, d, cross = centered(c[:k, :k]), centered(c[k:, k:]), centered(c[:k, k:])
        var = np.column_stack([o, d, o + d + 2 * cross])[order]
        if np.min(var) < -1e-8:
            raise ValueError("negative posterior variance")
        return np.sqrt(np.maximum(var, 0))


def _center(values: Float) -> Float:
    return values - values.mean(axis=0)


@dataclass(frozen=True)
class Snapshot:
    day: int
    box_through: int
    panel_through: int
    players: Ints
    career: Float
    speed: Float
    prior: Float
    residual: Float
    fixed: Float
    basic: Float
    sd: Float

    @property
    def adaptive(self) -> Float:
        return self.prior + self.residual


class Estimator:
    """Fit all arms on exactly the same dates, players and possessions."""

    def __init__(self, players: Ints, logs: pure.BoxLogs) -> None:
        self.players = players
        self.history = History(players, logs)
        self.prior = Prior()
        self.adaptive = Residual(players.size, True)
        self.fixed = Residual(players.size, False)
        self.basic = Residual(players.size, True)
        self.through = 0
        self.coefficients: dict[int, tuple[Float, Float]] = {}

    def season(
        self, year: int, blocks: Sequence[pure.Block], wanted: set[int]
    ) -> dict[int, Snapshot]:
        """Return pregame player snapshots for requested ordinals in this season."""
        if any(b.season != year or b.week != b.last_day for b in blocks):
            raise ValueError("season or daily boundary mismatch")
        grouped = {
            day: list(bs)
            for day, bs in groupby(sorted(blocks, key=lambda b: b.week), key=lambda b: b.week)
        }
        beta, reduced = self.coefficients[year] = self.prior.start(year)
        out = {}
        for day in sorted(grouped.keys() | wanted):
            today = grouped.get(day, [])
            form = self.history.before(day) if today else self.history.preview(day)
            if year >= FILTER_START:
                rich = (form.x @ beta) * BOX_WEIGHT
                plain = (form.x[:, :BASE] @ reduced) * BOX_WEIGHT
                adaptive, fixed, basic = self.adaptive, self.fixed, self.basic
                if not today:
                    # A requested date without observations must be a read-only query.
                    adaptive, fixed, basic = deepcopy((adaptive, fixed, basic))
                filters = ((adaptive, rich), (fixed, rich), (basic, plain))
                for arm, _ in filters:
                    arm.advance(year, day, form.speed)
                if day in wanted:
                    active = adaptive.state.players
                    if not active.size or max(form.through, self.through) >= day:
                        raise ValueError("missing or late evidence")
                    order = np.argsort(active)
                    ids = active[order]
                    out[day] = Snapshot(
                        day,
                        form.through,
                        self.through,
                        self.players[ids],
                        form.career[ids],
                        form.speed[ids],
                        _center(rich[ids]),
                        _center(adaptive.effects(order)),
                        _center(rich[ids] + fixed.effects(order)),
                        _center(plain[ids] + basic.effects(order)),
                        adaptive.spread(order),
                    )
                for b in today:
                    for arm, prior in filters:
                        arm.observe(b, prior)
            for b in today:
                self.prior.add(b, form.x)
                self.through = day
        if out.keys() != wanted:
            raise ValueError("requested snapshots outside filter coverage")
        return out
