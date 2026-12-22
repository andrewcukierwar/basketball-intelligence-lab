"""OpenRAPM+ v2 (#815): OpenRAPM's season ridge with richer responses, windows and shrinkage.

OpenRAPM's own form (Nathan Walker's design as BIL replicated it):

* offence and defence are read from two fits with different luck-adjusted responses;
* the prior is a boosted box model trained on career RAPM, never on the rated player;
* the scale of each side's prior is estimated inside the possession ridge, as an
  unpenalized lineup sum, and player deviations from it are penalized;
* early in a season the scales come from past seasons.

The variants change the response, the possession window, the shrinkage and the team layer.
"""

from __future__ import annotations

from collections.abc import Sequence
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import date
from hashlib import sha256
from multiprocessing import get_context
from typing import Any

import lightgbm as lgb
import numpy as np
from scipy import sparse  # type: ignore[import-untyped]
from scipy.linalg import solve_triangular  # type: ignore[import-untyped]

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
)
from bil.models.plus2.epm import season_rows, tracking_line
from bil.models.plus2.solver import DecayedTotals, Normal, TableRatings, lineup_sum, next_error

FT_GAPS = "processed/m12-plus2-ft-gap"
FG2_GAPS = "processed/m12-plus2-fg2-gap"
TUNE_SEASONS = (2018, 2019, 2020)
TUNE_DAYS = 7
SERVE_SEASONS = tuple(range(2021, LAST_SEASON + 1))
FIRST_SCALE_SEASON = 2010  # earliest season whose fitted prior scales are banked
SCALE_SEASONS = 8
SEASON_LENGTH = 170.0  # days from opener to the regular season's end
LABEL_PENALTY = 40_000.0
LABEL_MIN_POSSESSIONS = 500.0
UNSHRINK_FLOOR = 4_444.0  # the replica's full-credit threshold
SEASON_PENALTY = 500.0
MIN_EXPOSURE = 10.0
FOLDS, BAGS = 5, 3
BOOSTER = {
    "objective": "regression", "learning_rate": 0.04, "num_leaves": 12, "min_data_in_leaf": 60,
    "lambda_l2": 20.0, "feature_fraction": 0.7, "bagging_fraction": 0.8, "bagging_freq": 1,
    "verbosity": -1, "num_threads": 1, "deterministic": True, "force_row_wise": True,
}  # fmt: skip
TREES = 250
WORKERS = 3


@dataclass(frozen=True)
class Settings:
    """One season ridge. Luck shares are the part of each class's luck that is removed."""

    offense_three: float = 0.0
    defense_three: float = 0.75
    offense_two: float = 0.0
    defense_two: float = 0.0
    half_life: float | None = None  # None: the rated season's possessions only
    offense: float = 13_037.0
    defense: float = 13_037.0
    adaptive: float = 0.0  # penalty grows as (career possessions)^adaptive
    team: float | None = None  # penalty on current-season team effects


REPLICA = Settings()
SHARES = (0.0, 0.25, 0.5, 0.75, 1.0)
HALF_LIVES = (365.0, 730.0, 1460.0)
PENALTIES = (3_000.0, 6_500.0, 13_037.0, 26_000.0)
ADAPTIVE = (-0.5, -0.25, 0.0, 0.25, 0.5)
TEAM_PENALTIES = (500.0, 2_000.0, 8_000.0, 32_000.0)


# --- box prior -------------------------------------------------------------------------

RATES = ("ast", "tov", "oreb", "dreb", "stl", "blk", "pf", "pts", "fga", "fta", "fg3a")


class BoxRows:
    """Per-game sums from which any window's padded, league-centred features follow."""

    def __init__(self, players: Players) -> None:
        box = players.box
        c = box.column
        self.size = players.ids.size
        poss = np.maximum(c("poss"), 0.0)
        counts = np.column_stack([c(n) for n in RATES])
        shots, chances = c("fga"), 2.0 * (c("fga") + 0.44 * c("fta"))
        effective = c("fgm") + 0.5 * c("fg3m")
        boards = c("oreb") + c("dreb")
        game = box.game * 100 + box.team % 100
        order = np.lexsort((-c("min"), game))
        first = np.r_[0, np.flatnonzero(np.diff(game[order])) + 1]
        rank = np.arange(order.size) - np.repeat(first, np.diff(np.r_[first, order.size]))
        started = np.zeros(order.size)
        started[order] = rank < 5
        gaps = []
        for season in np.unique(box.season):
            at = box.season == season
            # the rated season is centred on the one before it, which is finished
            known = box.season == max(season - 1, int(box.season[0]))
            gaps.append((at, known))
        centred = np.zeros_like(counts)
        extra = np.zeros((order.size, 4))
        for at, known in gaps:
            centred[at] = counts[at] - poss[at, None] * counts[known].sum(0) / poss[known].sum()
            for j, (top, bottom) in enumerate(
                ((effective, shots), (c("pts"), chances), (c("fg3a"), shots), (c("oreb"), boards))
            ):
                extra[at, j] = top[at] - bottom[at] * top[known].sum() / bottom[known].sum()
        self.values = np.column_stack(
            [centred, extra, counts, poss, shots, chances, boards, c("min"), started,
             np.ones(poss.size), c("fgm")]
        )  # fmt: skip
        self.player, self.day, self.season = box.player, box.day, box.season

    def total(self, rows: Any) -> FloatArray:
        out = np.zeros((self.size, self.values.shape[1]))
        np.add.at(out, self.player[rows], self.values[rows])
        return out


def box_features(total: FloatArray, height: FloatArray) -> FloatArray:
    """OpenRAPM's box pack from window sums."""
    r = len(RATES)
    centred, extra = total[:, :r], total[:, r : r + 4]
    raw = total[:, r + 4 : 2 * r + 4]
    poss, shots, chances, boards, minutes, starts, games, made = total[:, 2 * r + 4 :].T
    per = 100.0 * centred / (poss + 300.0)[:, None]
    rate = {n: per[:, i] for i, n in enumerate(RATES)}
    full = {n: 100.0 * raw[:, i] / (poss + 300.0) for i, n in enumerate(RATES)}
    helped = np.clip(0.73 - 0.03 * full["ast"] - 0.01 * 100.0 * made / (poss + 300.0), 0.0, 1.0)
    return np.column_stack(
        [
            per,
            rate["ast"] - rate["tov"],
            rate["stl"] + rate["blk"],
            rate["fga"] + 0.44 * rate["fta"] + rate["tov"],
            extra[:, 0] / (shots + 80.0),
            extra[:, 1] / (chances + 200.0),
            extra[:, 2] / (shots + 40.0),
            extra[:, 3] / (boards + 60.0),
            (full["fga"] + 0.44 * full["fta"]) * (1.0 - helped),
            minutes / np.maximum(games, 1.0) / 48.0,
            starts / np.maximum(games, 1.0),
            height,
            poss,
            games / 82.0,
        ]
    )


class Tracking:
    """Season sums behind the tracking, matchup and lagged season-total inputs."""

    def __init__(self, players: Players) -> None:
        self.players, self.size = players, players.ids.size
        self.who, self.when, self.season, self.values = season_rows(players)

    def line(self, first: int, stop: int, last_day: int | None = None) -> FloatArray:
        """Inputs from seasons ``first`` to ``stop - 1``, up to ``last_day`` if given.

        Season totals lag one more season.
        """
        parts = []
        for rows in (self.players.track, self.players.matchup):
            at = (rows.season >= first) & (rows.season < stop)
            if last_day is not None:
                at &= rows.day <= last_day
            parts.append(np.zeros((self.size, rows.values.shape[1])))
            np.add.at(parts[-1], rows.player[at], rows.values[at])
        at = (self.season >= first - 1) & (self.season < stop - 1)
        total = np.zeros((self.size, self.values.shape[1]))
        np.add.at(total, self.who[at], self.values[at])
        return self.join(parts[0], parts[1], total)

    @staticmethod
    def join(track: FloatArray, match: FloatArray, season: FloatArray) -> FloatArray:
        out = np.concatenate(tracking_line(track, match, season), axis=1)
        out[track[:, 0] < 60.0 * 100.0] = np.nan  # under 100 tracked minutes
        return out


def folds(ids: IntArray) -> IntArray:
    """Bag x player fold numbers."""
    return np.array(
        [[int(sha256(f"{bag}:{i}".encode()).hexdigest(), 16) % FOLDS for i in ids.tolist()]
         for bag in range(BAGS)]
    )  # fmt: skip


def _boost(
    x: FloatArray, y: FloatArray, w: FloatArray, who: IntArray, fold: IntArray
) -> list[list[str]]:
    """Bag by fold, an offence and a defence model that never saw the fold's players."""
    w = w / w.mean()
    models = []
    for bag in range(BAGS):
        for held in range(FOLDS):
            at = fold[bag, who] != held
            pair = []
            for side in (0, 1):
                data = lgb.Dataset(x[at], y[at, side], weight=w[at], free_raw_data=True)
                model = lgb.train({**BOOSTER, "seed": bag}, data, TREES)
                pair.append(model.model_to_string())
            models.append(pair)
    return models


class BoxPrior:
    """Boosted career RAPM, applied to each player by models that never saw the player."""

    def __init__(self, pipe: Pipeline, rich: bool) -> None:
        self.pipe, self.rich = pipe, rich
        # from the player's id alone, so later debuts cannot move anyone between folds
        self.fold = folds(pipe.players.ids)
        self.models: dict[int, Any] = {}

    def _rows(self, season: int) -> tuple[FloatArray, FloatArray, FloatArray, IntArray]:
        """Career rows, one- to three-season chunks and part-seasons before ``season``."""
        pipe, of = self.pipe, self.pipe.players.of_panel
        label, seen = pipe.labels[season]
        target, exposure = np.zeros((pipe.box.size, 2)), np.zeros(pipe.box.size)
        target[of], exposure[of] = label, seen
        spans: list[tuple[int, int, float]] = [(FIRST_LABEL_SEASON, season, 1.0)]
        for width in (1, 2, 3):
            spans += [(a, a + width, 1.0) for a in range(FIRST_LABEL_SEASON, season - width + 1)]
        spans += [(a, a + 1, q) for a in range(FIRST_LABEL_SEASON, season) for q in (0.25, 0.5)]
        x, y, w, who = [], [], [], []
        for a, b, part in spans:
            total = pipe.window_total(a, b, part)
            keep = (exposure >= LABEL_MIN_POSSESSIONS) & (total[:, -8] >= 200.0)
            row = [box_features(total[keep], pipe.players.height_at(season - 1)[keep])]
            if self.rich:
                row.append(pipe.season_tracking(a, b, part)[keep])
            x.append(np.concatenate(row, axis=1).astype(np.float32))
            y.append(target[keep])
            own = total[keep, -8]
            # the career row and the chunks share the player's label weight
            w.append(exposure[keep] if b - a > 3 or b - a == season - FIRST_LABEL_SEASON else own)
            who.append(np.flatnonzero(keep))
        return np.concatenate(x), np.concatenate(y), np.concatenate(w), np.concatenate(who)

    def fit(self, seasons: Sequence[int]) -> None:
        """One process per season: LightGBM crashes when Python threads train together."""
        with ProcessPoolExecutor(WORKERS, get_context("spawn")) as pool:
            jobs = {s: pool.submit(_boost, *self._rows(s), self.fold) for s in seasons}
            for season, job in jobs.items():
                self.models[season] = [
                    [lgb.Booster(model_str=text) for text in pair] for pair in job.result()
                ]

    def predict(self, season: int, x: Any, people: IntArray) -> FloatArray:
        """Mean over bags of the fold model that held the player out."""
        out = np.zeros((people.size, 2))
        for bag in range(BAGS):
            for fold in range(FOLDS):
                at = self.fold[bag, people] == fold
                if at.any():
                    for side in (0, 1):
                        model = self.models[season][bag * FOLDS + fold][side]
                        out[at, side] += model.predict(x[at], num_threads=1) / BAGS
        return out


# --- possession ridge ------------------------------------------------------------------


class ScaledRidge:
    """Ridge around ``prior @ scale`` where the two prior scales may be free or held.

    ``prior`` is people x 2: the offence prior on offence rows, the defence prior on defence
    rows. Its lineup sums are X @ prior, so their products come from the Gram matrix, and one
    factorization serves every scale.
    """

    def __init__(
        self, normal: Normal, prior: FloatArray, penalty: FloatArray, extra_penalty: FloatArray
    ) -> None:
        self.people, self.prior = normal.people, prior
        self.active = np.flatnonzero(normal.exposure >= MIN_EXPOSURE)
        keep = np.r_[self.active, np.arange(self.people, len(normal.moment))]
        rows = np.flatnonzero(prior.any(axis=1))
        cross = normal.gram[:, rows] @ prior[rows]
        system = normal.gram[np.ix_(keep, keep)]
        system[np.diag_indices_from(system)] += np.r_[penalty[self.active], extra_penalty]
        lower = np.linalg.cholesky(system)
        right = np.concatenate([normal.moment[keep], cross[keep]], axis=1)
        half = solve_triangular(lower, right, lower=True, check_finite=False)
        both = solve_triangular(lower, half, lower=True, trans="T", check_finite=False)
        if not np.isfinite(both).all():
            raise ValueError("non-finite solution")
        self.data, self.shift = both[:, :-2], both[:, -2:]
        self.schur = prior.T @ cross[: self.people] - cross[keep].T @ self.shift
        self.right = prior.T @ normal.moment[: self.people] - cross[keep].T @ self.data

    def free_scale(self) -> FloatArray:
        """Prior side x response, unpenalized. Each response's fit keeps its own pair."""
        return np.asarray(np.linalg.solve(self.schur + 1e-6 * np.eye(2), self.right))

    def ratings(self, scale: FloatArray) -> tuple[FloatArray, FloatArray]:
        step = self.data - self.shift @ scale
        theta = self.prior @ scale
        theta[self.active] += step[: self.active.size]
        return theta, step[self.active.size :]


def _start(season: int) -> int:
    return date(season, 10, 14).toordinal() if season != 2020 else date(2020, 11, 1).toordinal()


class Pipeline:
    def __init__(self, poss: Possessions, players: Players) -> None:
        self.poss, self.players, self.n = poss, players, poss.players.size
        ft = luck.load(players.root / FT_GAPS, poss)
        self.gap = {
            "ft": ft,
            "three": poss.y_luck - poss.y - ft,
            "two": luck.load(players.root / FG2_GAPS, poss),
        }
        self.box = BoxRows(players)
        self.tracking = Tracking(players)
        self._totals: dict[tuple[int, int, float], FloatArray] = {}
        self._tracks: dict[tuple[int, int, float], FloatArray] = {}
        margin = poss.context[:, CONTEXT.index("margin_clipped")]
        late = (
            poss.context[:, CONTEXT.index("period_4")] + poss.context[:, CONTEXT.index("overtime")]
        )
        garbage = late * (np.abs(margin) >= 20)
        seasons = np.unique(poss.season)
        level = (poss.season[:, None] == seasons[None]).astype(float)
        home = poss.context[:, CONTEXT.index("offense_home")]
        fixed = np.column_stack(
            [np.ones(poss.y.size), poss.context, garbage, poss.playoff, home * poss.playoff]
        )
        rows = np.arange(poss.y.size)
        ones = np.ones(rows.size)
        shape = (rows.size, poss.teams)
        self.base = sparse.hstack([sparse.csr_matrix(fixed), sparse.csr_matrix(level)]).tocsr()
        self.team = sparse.hstack(
            [sparse.csr_matrix((ones, (rows, poss.offense_team)), shape=shape),
             sparse.csr_matrix((-ones, (rows, poss.defense_team)), shape=shape)]
        ).tocsr()  # fmt: skip
        self.base_penalty = np.r_[
            np.full(fixed.shape[1], 1e-3), np.full(seasons.size, SEASON_PENALTY)
        ]
        self.opener = {int(s): int(poss.day[poss.season == s].min()) for s in seasons}
        self.labels = self._labels()

    def response(self, s: Settings) -> FloatArray:
        g, y = self.gap, self.poss.y + self.gap["ft"]
        return np.column_stack(
            [y + s.offense_three * g["three"] + s.offense_two * g["two"],
             y + s.defense_three * g["three"] + s.defense_two * g["two"]]
        )  # fmt: skip

    def _labels(self) -> dict[int, tuple[FloatArray, FloatArray]]:
        """Career RAPM over every season before S, each side from its own response."""
        normal = Normal(
            self.poss, self.response(REPLICA), np.ones(self.poss.y.size), self.base, None,
            first_day=_start(FIRST_LABEL_SEASON),
        )  # fmt: skip
        out = {}
        for season in range(FIRST_LABEL_SEASON + 1, LAST_SEASON + 1):
            normal.advance(_start(season))
            if season < FIRST_SCALE_SEASON:
                continue
            theta, _, _ = normal.solve(
                np.zeros(2 * self.n), np.full(2 * self.n, LABEL_PENALTY), self.base_penalty
            )
            seen = normal.exposure.reshape(2, self.n).T
            # undo the ridge's own shrinkage, or every low-minute player looks average
            grow = (seen + LABEL_PENALTY) / np.maximum(seen, UNSHRINK_FLOOR)
            label = np.column_stack([theta[: self.n, 0], theta[self.n :, 1]]) * grow
            out[season] = label, seen.min(axis=1)
        return out

    def window_total(self, first: int, stop: int, part: float) -> FloatArray:
        """Box sums of whole seasons, or of the first ``part`` of one season's days."""
        key = first, stop, part
        if key not in self._totals:
            if stop - first > 1:
                value = sum(self.window_total(s, s + 1, 1.0) for s in range(first, stop))
            else:
                rows = np.flatnonzero(self.box.season == first)
                rows = rows[self.box.day[rows] <= self._cut(first, part)]
                value = self.box.total(rows)
            if stop - first > 3:
                return np.asarray(value)
            self._totals[key] = np.asarray(value)
        return self._totals[key]

    def _cut(self, season: int, part: float) -> float:
        """The day by which ``part`` of the season's days have passed."""
        days = self.box.day[self.box.season == season]
        low, high = int(np.min(days)), int(np.max(days))
        return low + part * (high - low)

    def season_tracking(self, first: int, stop: int, part: float) -> FloatArray:
        key = first, stop, part
        if key not in self._tracks:
            last = None if part == 1.0 else int(self._cut(first, part))
            self._tracks[key] = self.tracking.line(first, stop, last).astype(np.float32)
        return self._tracks[key]

    def box_priors(
        self, rich: bool, days: Sequence[tuple[int, int]]
    ) -> tuple[dict[int, FloatArray], dict[int, tuple[float, float]]]:
        """Origin -> prior from this season to date plus last season; season -> cold value."""
        model, players = BoxPrior(self, rich), self.players
        box, size = players.box, players.ids.size
        model.fit(sorted({s for s, _ in days}))
        track = [
            DecayedTotals(r.player, r.day, r.values, np.full(r.values.shape[1], 365.0), size)
            for r in (players.track, players.matchup)
        ]
        who, when, _, values = season_rows(players)
        seasonal = DecayedTotals(who, when, values, np.full(values.shape[1], 365.0), size)
        played = box_features(np.zeros((1, self.box.values.shape[1])), np.zeros(1)).shape[1] - 1
        out, cold = {}, {}
        for season, day in days:
            before = self.window_total(season - 1, season, 1.0)
            at = slice(*np.searchsorted(box.day, [_start(season), day]))
            x = [box_features(before + self.box.total(at), players.height_at(season))]
            if rich:
                lines = [t.advance(day) for t in (*track, seasonal)]
                x.append(self.tracking.join(lines[0], lines[1], lines[2]))
            table = np.concatenate(x, axis=1).astype(np.float32)
            # Players with no games in the window share one prediction, from an empty row.
            seen_now = np.flatnonzero(table[:, played] > 0)
            empty = np.full((1, table.shape[1]), np.nan, dtype=np.float32)
            empty[0, : played + 1] = 0.0
            value = np.repeat(model.predict(season, empty, np.zeros(1, dtype=np.int64)), size, 0)
            value[seen_now] = model.predict(season, table[seen_now], seen_now)
            out[day] = value
            if season not in cold:
                seen = self.labels[season][1]
                fringe = players.of_panel[(seen > 100) & (seen < 1500)]
                o, d = value[fringe].mean(axis=0)
                cold[season] = float(o), float(d)
        return out, cold

    def run(
        self,
        prior: dict[int, FloatArray],
        days: Sequence[tuple[int, int]],
        options: Sequence[Settings],
        spread_every: int = 0,
    ) -> list[dict[int, Any]]:
        """Ratings at every origin for settings that share a response and window."""
        head, poss, n, of = options[0], self.poss, self.n, self.players.of_panel
        if any((self._data(s) != self._data(head)) for s in options):
            raise ValueError("options must share a response and window")
        teams = head.team is not None
        extra = sparse.hstack([self.base, self.team]).tocsr() if teams else self.base
        width = self.base.shape[1]
        weight = np.ones(poss.y.size)
        first = _start(FIRST_LABEL_SEASON)
        if head.half_life is None:
            first = _start(min(s for s, _ in days))
        normal = Normal(poss, self.response(head), weight, extra, head.half_life, first)
        career = np.zeros(n)
        team_of = np.zeros(n, dtype=np.int64)
        done = int(np.searchsorted(poss.day, first))
        season_now = -1
        bank: list[dict[int, FloatArray]] = [{} for _ in options]
        out: list[dict[int, Any]] = [{} for _ in options]
        for i, (season, day) in enumerate(days):
            if season != season_now:
                normal.advance(_start(season))
                if head.half_life is None:
                    normal.gram[:], normal.moment[:] = 0.0, 0.0
                elif teams:  # last season's rows no longer inform this season's team effects
                    cut = normal.people + width
                    normal.gram[cut:], normal.gram[:, cut:], normal.moment[cut:] = 0.0, 0.0, 0.0
                season_now = season
            normal.advance(day)
            stop = int(np.searchsorted(poss.day, day))
            a, b = int(poss.start[done]), int(poss.start[stop])
            if b > a:
                np.add.at(career, poss.offense[a:b], poss.share[a:b, None])
                owner = np.repeat(
                    poss.offense_team[done:stop], np.diff(poss.start[done : stop + 1])
                )
                team_of[poss.offense[a:b]] = owner[:, None]
            done = stop
            table = prior[day][of]
            wide = np.zeros((2 * n, 2))
            wide[:n, 0], wide[n:, 1] = table[:, 0], table[:, 1]
            share = (day - self.opener[season]) / SEASON_LENGTH
            trust = min(max((share - 0.25) / 0.5, 0.0), 1.0)
            for j, s in enumerate(options):
                grow = ((career + 2000.0) / 10_000.0) ** s.adaptive
                penalty = np.r_[s.offense * grow, s.defense * grow]
                fixed = self.base_penalty
                if s.team is not None:
                    fixed = np.r_[fixed, np.full(2 * poss.teams, s.team)]
                ridge = ScaledRidge(normal, wide, penalty, fixed)
                free = ridge.free_scale() if share > 0.25 else None
                past = [bank[j][y] for y in sorted(bank[j]) if y < season][-SCALE_SEASONS:]
                held = np.mean(past, axis=0) if past else np.ones((2, 2))
                scale = held if free is None else (1.0 - trust) * held + trust * free
                if free is not None and share > 0.75:
                    bank[j][season] = np.clip(free, 0.0, 4.0)
                theta, level = ridge.ratings(scale)
                inverse = None
                if spread_every and i % spread_every == 0:
                    inverse = normal.solve(
                        wide @ scale[:, 0], penalty, fixed, MIN_EXPOSURE, variance=True
                    )[2]
                rating = np.column_stack([theta[:n, 0], theta[n:, 1]])
                if s.team is not None:  # a player carries a fifth of his team's effect
                    effect = level[width:]
                    rating[:, 0] += effect[team_of, 0] / 5.0
                    rating[:, 1] += effect[poss.teams + team_of, 1] / 5.0
                out[j][day] = rating, level[:width, 0], np.diag(scale), inverse
        return out

    @staticmethod
    def _data(s: Settings) -> tuple[Any, ...]:
        return (
            s.offense_three, s.defense_three, s.offense_two, s.defense_two, s.half_life,
            s.team is None,
        )  # fmt: skip

    def errors(
        self,
        prior: dict[int, FloatArray],
        days: Sequence[tuple[int, int]],
        options: Sequence[Settings],
    ) -> list[float]:
        """Error on actual points over the seven days after each tuning origin."""
        poss = self.poss
        out = []
        for fit in self.run(prior, days, options):
            total, count = 0.0, 0
            for season in TUNE_SEASONS:
                blocks = []
                for day in (d for s, d in days if s == season):
                    lo, hi = poss.rows(day, day + TUNE_DAYS)
                    rating, level, _, _ = fit[day]
                    value = lineup_sum(poss, lo, hi, rating[:, 0], rating[:, 1])
                    blocks.append((lo, hi, self.base[lo:hi] @ level + value))
                part = next_error(poss, poss.y, season, blocks)
                total, count = total + part[0], count + part[1]
            out.append(total / count)
        return out

    def search(
        self,
        prior: dict[int, FloatArray],
        days: Sequence[tuple[int, int]],
        options: Sequence[Settings],
        log: dict[str, float],
    ) -> Settings:
        """The option with the lowest error, fitting those that share data together."""
        groups: dict[Any, list[Settings]] = {}
        for s in options:
            groups.setdefault(self._data(s), []).append(s)
        with ThreadPoolExecutor(WORKERS) as pool:
            found = list(pool.map(lambda g: self.errors(prior, days, g), groups.values()))
        scored = {
            s: e for g, errors in zip(groups.values(), found, strict=True)
            for s, e in zip(g, errors, strict=True)
        }  # fmt: skip
        log.update({str(tuple(s.__dict__.values())): e for s, e in scored.items()})
        return min(scored, key=lambda s: scored[s])


def build(poss: Possessions, players: Players) -> tuple[dict[str, TableRatings], dict[str, Any]]:
    pipe = Pipeline(poss, players)
    banked = [
        (s, _start(s + 1) - 60) for s in range(FIRST_SCALE_SEASON, TUNE_SEASONS[0])
    ]  # one late-season origin each, for the prior scales
    tuning = [*banked, *calendar_origins(poss, TUNE_SEASONS, TUNE_DAYS)]
    serving = [
        (s, d) for s in SERVE_SEASONS for d in np.unique(poss.day[poss.season == s]).tolist()
    ]
    # the serving pass still needs past seasons' scales
    ends = [*banked, *((s, _start(s + 1) - 60) for s in (2018, 2019, 2020))]
    everything = sorted({*tuning, *ends, *serving}, key=lambda v: v[1])
    with ThreadPoolExecutor(2) as pool:
        plain, rich = pool.map(lambda r: pipe.box_priors(r, everything), (False, True))
    log: dict[str, dict[str, float]] = {k: {} for k in ("responses", "window", "adaptive", "team")}
    prior = rich[0]
    # Responses first, one side at a time, then each later layer on top of the last choice.
    best = REPLICA
    for name in ("defense_three", "offense_three", "defense_two", "offense_two"):
        options = [replace(best, **{name: v}) for v in SHARES]
        best = pipe.search(prior, tuning, options, log["responses"])
    responses = best
    window = pipe.search(
        prior, tuning,
        [replace(REPLICA, half_life=h, offense=o, defense=d)
         for h in (None, *HALF_LIVES) for o in PENALTIES for d in PENALTIES
         if 0.4 < o / d < 2.5],
        log["window"],
    )  # fmt: skip
    adaptive = pipe.search(
        prior, tuning, [replace(window, adaptive=g) for g in ADAPTIVE], log["adaptive"]
    )
    merged = replace(
        adaptive, offense_three=responses.offense_three, defense_three=responses.defense_three,
        offense_two=responses.offense_two, defense_two=responses.defense_two,
    )  # fmt: skip
    team = pipe.search(
        prior, tuning, [replace(merged, team=t) for t in TEAM_PENALTIES], log["team"]
    )
    arms = {
        "native_replica": (plain, REPLICA),
        "data_refresh": (rich, REPLICA),
        "responses": (rich, responses),
        "window": (rich, window),
        "adaptive": (rich, adaptive),
        "hierarchical": (rich, team),
    }
    days = sorted([*ends, *serving], key=lambda v: v[1])
    with ThreadPoolExecutor(WORKERS) as pool:
        fits = {
            name: pool.submit(pipe.run, box[0], days, [s], 60) for name, (box, s) in arms.items()
        }
    box, noise = players.box, float(np.var(poss.y[poss.season == TUNE_SEASONS[-1]]))
    ratings, spread, scales = {}, {}, {}
    for name, (source, _) in arms.items():
        solved = fits[name].result()[0]
        table, cold, deviations = {}, {}, []
        last = np.ones(2)
        for season, day in serving:
            rating, _, scale, inverse = solved[day]
            listed = np.zeros(players.ids.size, dtype=bool)
            listed[box.player[(box.season >= season - 1) & (box.day < day)]] = True
            value = source[0][day] * scale
            value[players.of_panel] = rating
            table[day] = players.ids[listed], value[listed, 0], value[listed, 1]
            o, d = source[1][season]
            cold[day] = o * float(scale[0]), d * float(scale[1])
            last = scale
            if inverse is not None:
                own = listed[players.of_panel]
                total = inverse[0] + inverse[1] + 2 * inverse[2]
                deviations.append(float(np.sqrt(noise * total[own]).mean()))
        ratings[name] = TableRatings(f"openrapm_native_{name}", table, cold)
        spread[name], scales[name] = float(np.mean(deviations)), last.tolist()
    audit = {
        "tuned": {name: s.__dict__ for name, (_, s) in arms.items()},
        "tuning_error": log,
        "final_prior_scales": scales,
        "mean_posterior_sd": spread,
        "input_hashes": players.hashes,
    }
    return ratings, audit
