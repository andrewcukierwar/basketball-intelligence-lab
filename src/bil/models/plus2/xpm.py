"""xPM+ v2 (#811): xPM's four components and future-margin stack, refit on richer data.

Per side, a rating is a non-negative blend of four estimates (names follow the replica):

* ``P``: season-ahead prior from last season's box rates and demographics;
* ``R``: time-decayed game-state ridge RAPM on a luck-adjusted response, no prior;
* ``B``: this season's last 90 days of box rates, mapped to impact;
* ``M``: plus-minus over the last 60 days.

The blend is fit to earlier seasons' game margins with expected minutes. That stack, not a
prior-centred RAPM, is what makes this xPM.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date
from typing import Any

import numpy as np
from scipy import sparse  # type: ignore[import-untyped]
from scipy.optimize import lsq_linear  # type: ignore[import-untyped]

from bil.models.plus2 import luck
from bil.models.plus2.data import (
    CONTEXT,
    FIRST_LABEL_SEASON,
    LAST_SEASON,
    FloatArray,
    IntArray,
    Players,
    Possessions,
    calendar_origins,
    one_season,
)
from bil.models.plus2.epm import season_rows, tracking_line
from bil.models.plus2.solver import Normal, TableRatings, apply, lineup_sum, ridge

FG2_GAPS = "processed/m12-plus2-fg2-gap"
STACK_FIRST = 2006
SERVE_SEASONS = tuple(range(2021, LAST_SEASON + 1))
TUNE_DAYS = 14
TUNE_SEASONS = (2018, 2019, 2020)
PRIOR_TUNE = range(2008, 2018)  # target seasons scored, each from earlier ones
TIERF_TARGET = 2018  # first target season whose inputs include matchup data
GAP_SEASONS = (2003, 2011, 2013, 2017)  # no canonical rows in the replica

#: share of two-point luck removed, on top of free throws and threes; None is actual points
TARGETS: tuple[float | None, ...] = (None, 0.0, 0.25, 0.5, 1.0)
PENALTIES = (500.0, 1000.0, 2000.0, 4000.0, 8000.0)
HALF_LIVES = (365.0, 730.0, 1460.0)
LABEL_PENALTY = 2000.0
LABEL_MIN_POSSESSIONS = 250.0
BOX_DAYS, PLUS_MINUS_DAYS = 90, 60
PHASE_DAYS = 60.0
LINEAR_PENALTIES = (1.0, 10.0, 100.0, 1000.0)
SQUARE_PENALTIES = (100.0, 1000.0, 10_000.0, 100_000.0)
TIERF_PENALTY = 100.0
HISTORY_WEIGHTS = (1.0, 0.5, 0.25)
MIN_EXPOSURE = 25.0
REPLACEMENT = (-1.0, -1.0)  # xPM's documented -2, split evenly
UNDRAFTED = 75.0
WORKERS = 3


@dataclass(frozen=True)
class Series:
    """Settings of the possession fits (R, M and the labels)."""

    half_life: float
    offense: float
    defense: float
    offense_target: float | None
    defense_target: float | None
    canonical_only: bool = False


REPLICA = Series(730.0, 2000.0, 1000.0, 0.25, 0.25, canonical_only=True)
REFRESH = Series(730.0, 2000.0, 1000.0, 0.25, 0.25)


# --- box rates -------------------------------------------------------------------------

#: count order: 2PM 3PM FTM 2PA 3PA FTA ORB DRB AST TOV STL BLK PF | minutes starts | poss games
RATE_PADS = np.array(
    [89.62, 29.29, 197.58, 60.52, 60.52, 55.57, 425.69, 632.61, 151.22, 218.92]
)  # possessions, Medvedovsky (2020)
SHOT_PADS = np.array([127.33, 242.61, 24.11])


def box_counts(players: Players) -> FloatArray:
    c = players.box.column
    game = players.box.game * 100 + players.box.team % 100
    order = np.lexsort((-c("min"), game))
    first = np.r_[0, np.flatnonzero(np.diff(game[order])) + 1]
    rank = np.arange(order.size) - np.repeat(first, np.diff(np.r_[first, order.size]))
    start = np.zeros(order.size)
    start[order] = rank < 5  # the replica's proxy where lineups are missing, used throughout
    names = ("fta", "oreb", "dreb", "ast", "tov", "stl", "blk", "pf", "min")
    return np.column_stack(
        [c("fgm") - c("fg3m"), c("fg3m"), c("ftm"), c("fga") - c("fg3a"), c("fg3a"),
         *(c(n) for n in names), start, c("poss"), np.ones(start.size)]
    )  # fmt: skip


def rates(counts: FloatArray, league: FloatArray) -> FloatArray:
    """xPM's twenty padded rates as deviations from the league's, per 100 possessions."""

    def line(top: FloatArray) -> FloatArray:
        shot = league[:3] / league[3:6]
        pct = (top[:, :3] + SHOT_PADS * shot) / (top[:, 3:6] + SHOT_PADS)
        per = league[3:13] / league[15]
        r = 100.0 * (top[:, 3:13] + RATE_PADS * per) / (top[:, 15:16] + RATE_PADS)
        points = 2 * r[:, 0] * pct[:, 0] + 3 * r[:, 1] * pct[:, 1] + r[:, 2] * pct[:, 2]
        shots = r[:, 0] + r[:, 1]
        chances = shots + 0.44 * r[:, 2]
        minutes = (top[:, 13] + 5 * league[13] / league[16]) / (top[:, 16] + 5)
        starts = (top[:, 14] + 10 * league[14] / league[16]) / (top[:, 16] + 10)
        return np.column_stack(
            [pct, r, r[:, 1] / shots, points, chances + r[:, 6], points / (2 * chances),
             r[:, 2] / shots, minutes, starts]
        )  # fmt: skip

    return np.asarray(line(counts) - line(np.zeros((1, counts.shape[1]))))


# --- box models ------------------------------------------------------------------------

CORE = 23  # rates plus age, height and experience: the inputs that interact


@dataclass
class BoxMap:
    """Ridge, optionally with every square and pairwise product of the core inputs."""

    model: tuple[FloatArray, float, FloatArray, FloatArray]
    core: tuple[FloatArray, FloatArray] | None

    def __call__(self, x: FloatArray) -> FloatArray:
        return apply(self.model, x if self.core is None else expand(x, *self.core))


def expand(x: FloatArray, center: FloatArray, scale: FloatArray) -> FloatArray:
    z = np.clip((x[:, :CORE] - center) / scale, -4.0, 4.0)
    i, j = np.triu_indices(CORE)
    return np.concatenate([x, z[:, i] * z[:, j]], axis=1)


def fit_box(
    x: FloatArray, y: FloatArray, w: FloatArray, linear: float, square: float | None
) -> BoxMap:
    if square is None:
        return BoxMap(ridge(x, y, w, linear), None)
    center = np.average(x[:, :CORE], axis=0, weights=w)
    scale = np.sqrt(np.average((x[:, :CORE] - center) ** 2, axis=0, weights=w))
    scale[scale < 1e-9] = 1.0
    wide = expand(x, center, scale)
    penalty = np.r_[np.full(x.shape[1], linear), np.full(wide.shape[1] - x.shape[1], square)]
    return BoxMap(ridge(wide, y, w, penalty), (center, scale))


def tune_box(
    rows: dict[int, tuple[FloatArray, FloatArray, FloatArray]], side: int, squares: bool
) -> tuple[float, float | None]:
    """Penalties by error on each target season from earlier target seasons."""
    grid = [(a, b) for a in LINEAR_PENALTIES for b in (SQUARE_PENALTIES if squares else (None,))]
    loss = np.zeros(len(grid))
    for target in (t for t in PRIOR_TUNE if t in rows):
        x, y, w = pool(rows, target)
        tx, ty, tw = rows[target]
        for g, (a, b) in enumerate(grid):
            error = ty[:, side] - fit_box(x, y[:, side], w, a, b)(tx)
            loss[g] += np.average((error - np.average(error, weights=tw)) ** 2, weights=tw)
    return grid[int(np.argmin(loss))]


def pool(
    rows: dict[int, tuple[FloatArray, FloatArray, FloatArray]], stop: int
) -> tuple[FloatArray, FloatArray, FloatArray]:
    parts = [rows[s] for s in sorted(rows) if s < stop]
    return (
        np.concatenate([p[0] for p in parts]),
        np.concatenate([p[1] for p in parts]),
        np.concatenate([p[2] for p in parts]),
    )


# --- games for the stack ---------------------------------------------------------------


@dataclass
class Games:
    season: IntArray
    day: IntArray
    margin: FloatArray
    pace: FloatArray
    rest: FloatArray  # home back-to-back minus away
    minutes: Any  # games x players, expected minutes / 48, home minus away


def stack_games(poss: Possessions, players: Players) -> Games:
    """Regular-season games with minutes expected from each team's previous ten games."""
    box = players.box
    minutes, points, pace = box.column("min"), box.column("pts"), box.column("poss")
    played: dict[tuple[int, int], list[int]] = defaultdict(list)
    for i in range(box.player.size):
        played[int(box.game[i]), int(box.team[i])].append(i)
    teams: dict[int, list[int]] = defaultdict(list)
    for game, team in played:
        teams[game].append(team)
    home: dict[int, int] = {}
    marked = np.flatnonzero(poss.context[:, CONTEXT.index("offense_home")] > 0)
    for i in marked[np.unique(poss.game[marked], return_index=True)[1]].tolist():
        person = int(players.of_panel[poss.offense[poss.start[i], 0]])
        for team in teams.get(int(poss.game[i]), []):
            if any(box.player[r] == person for r in played[int(poss.game[i]), team]):
                home[int(poss.game[i])] = team
    history: dict[int, list[tuple[int, int, list[int]]]] = defaultdict(list)
    last_team = np.full(players.ids.size, -1)
    out: dict[str, list[Any]] = defaultdict(list)
    entries: list[tuple[int, int, float]] = []
    by_day: dict[int, list[int]] = defaultdict(list)
    for game, sides in teams.items():
        by_day[int(box.day[played[game, sides[0]][0]])].append(game)
    for day in sorted(by_day):
        for game in sorted(by_day[day]):
            first = played[game, teams[game][0]][0]
            season = int(box.season[first])
            if season < STACK_FIRST or box.playoff[first] or game not in home:
                continue
            here = home[game]
            away = next(t for t in teams[game] if t != here)
            expected = []
            for team in (here, away):
                past = history[team]
                recent = [g for g in past if g[1] == season][-10:]
                recent = recent or [g for g in past if g[1] == season - 1][-10:]
                total: dict[int, float] = defaultdict(float)
                for _, _, rows in recent:
                    for r in rows:
                        total[int(box.player[r])] += minutes[r]
                total = {p: m for p, m in total.items() if last_team[p] == team}
                expected.append(total)
            if not all(expected):
                continue
            row = len(out["day"])
            for sign, total in zip((1.0, -1.0), expected, strict=True):
                scale = sign * 5.0 / sum(total.values())
                entries += [(row, p, m * scale) for p, m in total.items()]
            tired = [bool(history[t]) and history[t][-1][0] == day - 1 for t in (here, away)]
            out["season"].append(season)
            out["day"].append(day)
            out["margin"].append(
                points[played[game, here]].sum() - points[played[game, away]].sum()
            )
            out["pace"].append(sum(pace[played[game, t]].sum() for t in (here, away)) / 10.0)
            out["rest"].append(float(tired[0]) - float(tired[1]))
        for game in by_day[day]:
            for team in teams[game]:
                rows = played[game, team]
                history[team].append((day, int(box.season[rows[0]]), rows))
                last_team[box.player[rows]] = team
    row_index, column, value = (np.array(v) for v in zip(*entries, strict=True))
    shape = (len(out["day"]), players.ids.size)
    return Games(
        np.array(out["season"]), np.array(out["day"]), np.array(out["margin"], dtype=float),
        np.array(out["pace"]), np.array(out["rest"]),
        sparse.csr_matrix((value, (row_index, column)), shape=shape),
    )  # fmt: skip


# --- pipeline --------------------------------------------------------------------------


def _by_player(player: IntArray, values: FloatArray, size: int) -> FloatArray:
    out = np.zeros((size, values.shape[1]))
    np.add.at(out, player, values)
    return out


class Pipeline:
    def __init__(self, poss: Possessions, players: Players) -> None:
        self.poss, self.players = poss, players
        self.size, self.n = players.ids.size, poss.players.size
        fg2 = luck.load(players.root / FG2_GAPS, poss)
        self.response = {
            t: poss.y if t is None else poss.y_luck + t * fg2 for t in TARGETS
        }  # points per 100
        self.extra, self.fixed = self._game_state(poss)
        self.extra_penalty = np.r_[
            np.full(self.fixed, 1e-3), np.ones(self.extra.shape[1] - self.fixed)
        ]
        segments = np.diff(poss.start)
        self.canonical = ((segments == 1) & ~np.isin(poss.season, GAP_SEASONS)).astype(float)
        self.counts = box_counts(players)
        box = players.box
        self.opener = {
            int(s): int(box.day[box.season == s].min()) for s in np.unique(box.season).tolist()
        }
        self.first_season = np.full(self.size, 9999)
        np.minimum.at(self.first_season, box.player, box.season)
        regular = ~box.playoff
        self.season_counts, self.league = {}, {}
        for s in self.opener:
            at = regular & (box.season == s)
            self.season_counts[s] = _by_player(box.player[at], self.counts[at], self.size)
            self.league[s] = self.season_counts[s].sum(axis=0)
        self.tierf = self._season_tierf()
        self.games = stack_games(poss, players)

    @staticmethod
    def _game_state(poss: Possessions) -> tuple[Any, int]:
        """Score, clock, garbage-time and fouling-state controls, then season-month levels."""
        c = {name: poss.context[:, i] for i, name in enumerate(CONTEXT)}
        margin = c["margin_clipped"]
        late = c["period_4"] + c["overtime"]
        garbage = late * (np.abs(margin) >= 20)
        fouling = c["final_two_minutes"] * ((margin >= 1) & (margin <= 12))
        fixed = np.column_stack(
            [np.ones(margin.size), poss.context, margin * late, garbage, fouling, poss.playoff]
        )
        days, back = np.unique(poss.day, return_inverse=True)
        month = np.array([date.fromordinal(int(d)).month for d in days])[back]
        cell = poss.season * 100 + month * 2 + poss.playoff
        _, column = np.unique(cell, return_inverse=True)
        cells = sparse.csr_matrix((np.ones(cell.size), (np.arange(cell.size), column)))
        return sparse.hstack([sparse.csr_matrix(fixed), cells], format="csr"), fixed.shape[1]

    # --- possession fits -----------------------------------------------------------------

    def _responses(self, s: Series) -> FloatArray:
        return np.column_stack([self.response[s.offense_target], self.response[s.defense_target]])

    def _penalty(self, s: Series, n: int) -> FloatArray:
        return np.repeat([s.offense, s.defense], n)

    @staticmethod
    def _sides(theta: FloatArray, n: int) -> FloatArray:
        """Offence from the first response's fit, defence from the second's."""
        return np.column_stack([theta[:n, 0], theta[n:, 1]])

    def long_run(
        self, s: Series, days: Sequence[int], spread_every: int = 0
    ) -> tuple[dict[int, Any], dict[int, FloatArray]]:
        """R: decayed RAPM without a prior at every origin."""
        weight = self.canonical if s.canonical_only else np.ones(self.poss.y.size)
        normal = Normal(self.poss, self._responses(s), weight, self.extra, s.half_life)
        out, spread = {}, {}
        for i, day in enumerate(days):
            normal.advance(day)
            wanted = bool(spread_every) and i % spread_every == 0
            theta, _, inverse = normal.solve(
                np.zeros(2 * self.n), self._penalty(s, self.n), self.extra_penalty,
                MIN_EXPOSURE, variance=wanted,
            )  # fmt: skip
            out[day] = self._sides(theta, self.n).astype(np.float32)
            if inverse is not None:
                spread[day] = inverse
        return out, spread

    def in_season(self, s: Series, season: int, days: Sequence[int]) -> tuple[Any, Any]:
        """M at every origin, and the season's label with its possessions per side."""
        small, columns = one_season(self.poss, season)
        lo, hi = np.searchsorted(self.poss.season, [season, season + 1])
        n = small.players.size
        weight = self.canonical[lo:hi] if s.canonical_only else np.ones(hi - lo)
        extra = self.extra[lo:hi]
        used = np.flatnonzero(np.asarray(abs(extra).sum(axis=0)).ravel() > 0)
        y = self._responses(s)[lo:hi]
        now, before = (Normal(small, y, weight, extra[:, used], None) for _ in range(2))
        out = {}
        for day in days:
            now.advance(day)
            before.advance(max(day - PLUS_MINUS_DAYS, int(small.day[0])))
            theta, _, _ = now.minus(before).solve(
                np.zeros(2 * n), self._penalty(s, n), self.extra_penalty[used]
            )
            full = np.zeros((self.n, 2), dtype=np.float32)
            full[columns] = self._sides(theta, n)
            out[day] = full
        now.advance(int(small.day[-1]) + 1)
        theta, _, _ = now.solve(
            np.zeros(2 * n), np.full(2 * n, LABEL_PENALTY), self.extra_penalty[used]
        )
        label, seen = np.zeros((self.n, 2)), np.zeros((self.n, 2))
        label[columns] = self._sides(theta, n)
        seen[columns] = now.exposure.reshape(2, n).T
        return out, (label, seen)

    def tune_series(self) -> tuple[Series, dict[str, float]]:
        """R's half-life, penalties and responses by error on actual points, two weeks ahead."""
        poss, n = self.poss, self.n
        days = calendar_origins(poss, TUNE_SEASONS, TUNE_DAYS)
        actual = np.column_stack([self.response[t] for t in TARGETS])
        pairs = [(o, d) for o in PENALTIES for d in PENALTIES]
        k = len(TARGETS)

        def run(half_life: float) -> FloatArray:
            normal = Normal(poss, actual, np.ones(poss.y.size), self.extra, half_life)
            loss = np.zeros((len(TUNE_SEASONS), len(pairs), k, k, 3))  # sum, square, count
            for season, day in days:
                normal.advance(day)
                lo, hi = poss.rows(day, day + TUNE_DAYS)
                state = self.extra[lo:hi, : self.fixed]
                for p, (o, d) in enumerate(pairs):
                    theta, level, _ = normal.solve(
                        np.zeros(2 * n), np.r_[np.full(n, o), np.full(n, d)],
                        self.extra_penalty, MIN_EXPOSURE,
                    )  # fmt: skip
                    zero = np.zeros(n)
                    attack = [lineup_sum(poss, lo, hi, theta[:n, j], zero) for j in range(k)]
                    stops = [lineup_sum(poss, lo, hi, zero, theta[n:, j]) for j in range(k)]
                    rest = poss.y[lo:hi] - state @ level[: self.fixed, 0]
                    for a in range(k):
                        for b in range(k):
                            gap = rest - attack[a] - stops[b]
                            loss[TUNE_SEASONS.index(season), p, a, b] += (
                                gap.sum(), gap @ gap, gap.size,
                            )  # fmt: skip
            total = loss[..., 1] - loss[..., 0] ** 2 / loss[..., 2]
            return np.asarray(total.sum(axis=0) / loss[..., 2].sum(axis=0))

        with ThreadPoolExecutor(WORKERS) as threads:
            tables = list(threads.map(run, HALF_LIVES))
        cube = np.stack(tables)
        h, p, a, b = np.unravel_index(int(np.argmin(cube)), cube.shape)
        best = Series(HALF_LIVES[h], *pairs[p], TARGETS[a], TARGETS[b])
        report = {
            "replica_settings": float(cube[1, pairs.index((2000.0, 1000.0)), 2, 2]),
            "best": float(cube[h, p, a, b]),
            **{f"best_target_{TARGETS[j]}": float(np.min(cube[:, :, j, j])) for j in range(k)},
            **{f"best_half_life_{v:g}": float(np.min(cube[i])) for i, v in enumerate(HALF_LIVES)},
        }
        return best, report

    # --- box inputs ------------------------------------------------------------------------

    def _season_tierf(self) -> dict[int, tuple[FloatArray, FloatArray]]:
        """Tracking, matchup, Synergy, shot-split and hustle inputs from the seasons before S."""
        player, _, of, values = season_rows(self.players)
        out = {}
        for target in range(TIERF_TARGET, LAST_SEASON + 1):
            parts = []
            for rows in (self.players.track, self.players.matchup):
                parts.append(np.zeros((self.size, rows.values.shape[1])))
                for back, weight in enumerate(HISTORY_WEIGHTS, 1):
                    at = rows.season == target - back
                    parts[-1] += weight * _by_player(rows.player[at], rows.values[at], self.size)
            total = np.zeros((self.size, values.shape[1]))
            for back, weight in enumerate(HISTORY_WEIGHTS, 1):
                at = of == target - back
                total += weight * _by_player(player[at], values[at], self.size)
            out[target] = tracking_line(parts[0], parts[1], total)
        return out

    def person(self, season: int, day: int) -> tuple[FloatArray, FloatArray]:
        """(age, height, experience) and the other demographics, imputed and flagged."""
        players = self.players
        age, height = players.age(day), players.height_at(season)
        years = np.log1p(np.clip(season - self.first_season, 0, 15))
        core = np.column_stack(
            [np.where(np.isfinite(age), age, 25.0), np.where(np.isfinite(height), height, 78.0),
             years]
        )  # fmt: skip
        pick = np.full(self.size, UNDRAFTED)
        unknown = self.first_season < 1997  # careers that may predate the draft file
        for p, (year, slot) in players.draft.items():
            if year <= season:
                pick[players.index[p]] = slot
        rest = np.column_stack(
            [core[:, 0] ** 2, np.maximum(core[:, 0] - 34.0, 0.0), np.log1p(pick) / 4.0,
             (pick == UNDRAFTED) & ~unknown, unknown, np.isnan(age), np.isnan(height)]
        )  # fmt: skip
        return core, rest

    def ahead_line(self, season: int, history: bool) -> FloatArray:
        last = self.season_counts[season - 1]
        core, rest = self.person(season, self.opener[season])
        columns = [rates(last, self.league[season - 1]), core, rest, last[:, 16:17] == 0]
        if history:
            window = np.zeros_like(columns[0])
            weight = np.zeros((self.size, 1))
            for back, w in enumerate(HISTORY_WEIGHTS, 1):
                counts = self.season_counts.get(season - back)
                if counts is None:
                    continue
                window += w * counts[:, 15:16] * rates(counts, self.league[season - back])
                weight += w * counts[:, 15:16]
            columns += [window / np.maximum(weight, 1.0), np.log1p(weight / 1000.0)]
        return np.concatenate(columns, axis=1).astype(np.float64)

    def now_line(self, season: int, day: int, counts: FloatArray) -> FloatArray:
        core, rest = self.person(season, day)
        line = rates(counts, self.league[season - 1])
        return np.concatenate([line, core, rest], axis=1).astype(np.float64)

    def _labelled(
        self, line: Callable[[int], FloatArray], labels: dict[int, Any]
    ) -> dict[int, tuple[FloatArray, FloatArray, FloatArray]]:
        out, of = {}, self.players.of_panel
        for season, (label, seen) in labels.items():
            keep = seen.min(axis=1) >= LABEL_MIN_POSSESSIONS
            out[season] = line(season)[of[keep]], label[keep], seen[keep].sum(axis=1)
        return out

    def box_components(
        self, labels: dict[int, Any], days: dict[int, list[int]], history: bool, squares: bool
    ) -> tuple[dict[int, FloatArray], dict[int, Any], dict[str, Any]]:
        """P by season and B by origin. Season S uses labels of seasons before S only."""
        of = self.players.of_panel
        ahead = self._labelled(lambda s: self.ahead_line(s, history), labels)
        now = self._labelled(
            lambda s: self.now_line(s, self.opener[s] + 90, self.season_counts[s]), labels
        )
        chosen = {
            name: [tune_box(rows, side, squares) for side in (0, 1)]
            for name, rows in (("ahead", ahead), ("now", now))
        }
        box = self.players.box
        prior: dict[int, FloatArray] = {}
        recent: dict[int, Any] = {}
        ahead_maps: dict[int, list[BoxMap]] = {}
        for season in sorted(days):
            x, y, w = pool(ahead, season)
            maps = [fit_box(x, y[:, k], w, *chosen["ahead"][k]) for k in (0, 1)]
            ahead_maps[season] = maps
            line = self.ahead_line(season, history)
            value = np.column_stack([m(line) for m in maps])
            if history and season > TIERF_TARGET:
                # what the box prior missed in earlier target seasons, never this one
                for k in (0, 1):
                    parts = []
                    for t in range(TIERF_TARGET, season):
                        label, seen = labels[t]
                        keep = seen.min(axis=1) >= LABEL_MIN_POSSESSIONS
                        fitted = ahead_maps[t][k](self.ahead_line(t, history)[of[keep]])
                        parts.append((self.tierf[t][k][of[keep]], label[keep, k] - fitted,
                                      seen[keep].sum(axis=1)))  # fmt: skip
                    tx, ty, tw = (np.concatenate([p[i] for p in parts]) for i in range(3))
                    residual = ridge(tx, ty, tw, TIERF_PENALTY)
                    value[:, k] += apply(residual, self.tierf[season][k])
            prior[season] = value
            x, y, w = pool(now, season)
            maps = [fit_box(x, y[:, k], w, *chosen["now"][k]) for k in (0, 1)]
            for day in days[season]:
                first = max(day - BOX_DAYS, self.opener[season])
                at = slice(*np.searchsorted(box.day, [first, day]))
                counts = _by_player(box.player[at], self.counts[at], self.size)
                line = self.now_line(season, day, counts)
                recent[day] = np.column_stack([m(line) for m in maps]).astype(np.float32)
        return prior, recent, {k: [list(p) for p in v] for k, v in chosen.items()}

    # --- stack -----------------------------------------------------------------------------

    def parts(
        self, season: int, day: int, prior: Any, long: Any, recent: Any, short: Any, phase: bool
    ) -> FloatArray:
        """players x components x side."""
        of = self.players.of_panel
        r, m = np.zeros((self.size, 2)), np.zeros((self.size, 2))
        r[of], m[of] = long[day], short[day]
        p, b = prior[season], recent[day]
        if not phase:
            return np.stack([p, r, b, m], axis=1)
        t = min(1.0, (day - self.opener[season]) / PHASE_DAYS)
        return np.stack([(1 - t) * p, t * p, (1 - t) * r, t * r, b, m], axis=1)

    def stack(
        self,
        days: dict[int, list[int]],
        components: tuple[Any, Any, Any, Any],
        phase: bool,
        skip: Sequence[int] = (),
    ) -> dict[int, tuple[FloatArray, FloatArray]]:
        """Non-negative weights and (home, rest) per served season, from earlier margins."""
        games = self.games
        by_origin: dict[tuple[int, int], list[int]] = defaultdict(list)
        for season in range(STACK_FIRST, max(days)):
            origins = np.array(days[season])
            for at in np.flatnonzero(games.season == season).tolist():
                if games.day[at] < origins[0]:
                    raise ValueError(f"no origin before a {season} game")
                last = int(np.searchsorted(origins, games.day[at], side="right")) - 1
                by_origin[season, int(origins[last])].append(at)
        width = 12 if phase else 8
        design = np.zeros((games.day.size, width + 2))
        for (season, day), ids in by_origin.items():
            value = self.parts(season, day, *components, phase).reshape(self.size, -1)
            design[ids, :width] = games.minutes[ids] @ value
        design[:, width] = 1.0
        design[:, width + 1] = games.rest
        design *= games.pace[:, None] / 100.0
        low = np.r_[np.zeros(width), -np.inf, -np.inf]
        out = {}
        for season in (s for s in SERVE_SEASONS if s in days):
            use = (games.season < season) & ~np.isin(games.season, skip)
            fit = lsq_linear(design[use], games.margin[use], bounds=(low, np.inf))
            out[season] = fit.x[:width].reshape(-1, 2), fit.x[width:]
        return out


def _blended_sd(inverse: FloatArray, weight: FloatArray, noise: float) -> float:
    """Mean standard deviation that R's evidence gives the total, over players in R's fit."""
    seen = inverse[0] < 0.999 * inverse[0].max()
    o, d, both = inverse[:, seen]
    a, b = weight
    return float(np.sqrt(noise * (a * a * o + b * b * d + 2 * a * b * both)).mean())


def build(poss: Possessions, players: Players) -> tuple[dict[str, TableRatings], dict[str, Any]]:
    pipe = Pipeline(poss, players)
    tuned, tuning = pipe.tune_series()
    days: dict[int, list[int]] = defaultdict(list)
    for season, day in calendar_origins(poss, range(STACK_FIRST, SERVE_SEASONS[0]), 7):
        days[season].append(day)
    for season in SERVE_SEASONS:
        days[season] = np.unique(poss.day[poss.season == season]).tolist()
    origins = [d for s in sorted(days) for d in days[s]]
    long: dict[Series, Any] = {}
    short: dict[Series, dict[int, FloatArray]] = {}
    labels: dict[Series, dict[int, Any]] = {}
    with ThreadPoolExecutor(WORKERS) as threads:
        jobs = {s: threads.submit(pipe.long_run, s, origins, 60) for s in (REPLICA, REFRESH, tuned)}
        long = {s: job.result() for s, job in jobs.items()}
        for s in jobs:
            seasons = [
                y for y in range(FIRST_LABEL_SEASON, LAST_SEASON + 1)
                if not (s.canonical_only and y in GAP_SEASONS)
            ]  # fmt: skip
            done = dict(
                zip(
                    seasons,
                    threads.map(lambda y, s=s: pipe.in_season(s, y, days.get(y, [])), seasons),
                    strict=True,
                )
            )
            short[s] = {d: v for m, _ in done.values() for d, v in m.items()}
            labels[s] = {y: label for y, (_, label) in done.items()}
            for y in GAP_SEASONS:  # no in-season evidence for the replica structure
                for d in days.get(y, []):
                    short[s].setdefault(d, np.zeros((pipe.n, 2), dtype=np.float32))
    arms = {
        "native_replica": (REPLICA, False, False, False),
        "data_refresh": (REFRESH, False, False, False),
        "history": (REFRESH, True, False, False),
        "nonlinear": (REFRESH, True, True, False),
        "targets": (tuned, True, False, False),
        "full_phase": (tuned, True, True, True),
    }
    first = days[SERVE_SEASONS[0]][0]
    season_of = {d: s for s in SERVE_SEASONS for d in days[s]}
    noise = float(np.var(poss.y[poss.season == TUNE_SEASONS[-1]]))
    box = players.box
    ratings, weights, box_penalties, spreads = {}, {}, {}, {}
    for arm, (series, history, squares, phase) in arms.items():
        prior, recent, chosen = pipe.box_components(labels[series], days, history, squares)
        components = (prior, long[series][0], recent, short[series])
        skip = GAP_SEASONS if series.canonical_only else ()
        stack = pipe.stack(days, components, phase, skip)
        table, cold = {}, {}
        for season in SERVE_SEASONS:
            blend = stack[season][0]
            drafted = [players.index[p] for p, (y, _) in players.draft.items() if y == season]
            for day in days[season]:
                value = np.einsum("pck,ck->pk", pipe.parts(season, day, *components, phase), blend)
                at = slice(*np.searchsorted(box.season, [season - 1, season + 1]))
                past = box.day[at] < day
                seen = np.bincount(
                    box.player[at][past], weights=pipe.counts[at, 15][past], minlength=pipe.size
                )
                value -= seen @ value / seen.sum()  # xPM's possession-weighted zero
                listed = seen > 0
                listed[drafted] = True
                table[day] = (players.ids[listed], value[listed, 0], value[listed, 1])
                cold[day] = REPLACEMENT
        ratings[arm] = TableRatings(f"xpm_native_{arm}", table, cold)
        names = ("P_early", "P", "R_early", "R", "B", "M") if phase else ("P", "R", "B", "M")
        weights[arm] = {
            season: {
                **{n: np.round(v, 4).tolist() for n, v in zip(names, blend, strict=True)},
                "home_rest": np.round(free, 3).tolist(),
            }
            for season, (blend, free) in stack.items()
        }
        box_penalties[arm] = chosen
        # evidence in R only, scaled by its weight in each season's stack
        at_r = names.index("R")
        spreads[arm] = float(
            np.mean(
                [
                    _blended_sd(v, stack[season_of[d]][0][at_r], noise)
                    for d, v in long[series][1].items()
                    if d >= first
                ]
            )
        )
    audit = {
        "tuned": {"series": tuned.__dict__},
        "tuning_error": tuning,
        "stack_weights": weights,
        "box_penalties": box_penalties,
        "mean_posterior_sd": spreads,
        "input_hashes": players.hashes,
    }
    return ratings, audit
