"""BPM+ v2 (#813): Box Plus/Minus refit for its era, with physical and role interactions.

BPM's own form, per team and season to date:

1. estimate position and offensive role from the box score;
2. weigh per-100 box rates, with weights that change with position and role;
3. shift each team so its players add up to its schedule-adjusted rating;
4. regress low-minute players.

A served rating uses box scores and team results only. Possessions with lineups teach the refit
weights on ended seasons; they never enter a served rating. The refit starts from the published
weights and moves only as far as earlier seasons support.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

import numpy as np

from bil.models.bpm import spec
from bil.models.plus2.data import (
    FIRST_LABEL_SEASON,
    LAST_SEASON,
    FloatArray,
    IntArray,
    Players,
    Possessions,
    calendar_origins,
)
from bil.models.plus2.epm import rookie_line
from bil.models.plus2.solver import (
    Normal,
    TableRatings,
    apply,
    lineup_sum,
    next_error,
    ridge,
    weight_evidence,
)

TUNE_SEASONS = (2018, 2019, 2020)
TUNE_DAYS = 7
SERVE_SEASONS = tuple(range(2021, LAST_SEASON + 1))
FIRST_SEASON = 1997  # the first season with one before it
COUNTS = ("pts", "fg3m", "ast", "tov", "oreb", "dreb", "stl", "blk", "pf", "fga", "fta",
          "min", "poss")  # fmt: skip
PTS, FG3M, AST, TOV, OREB, DREB, STL, BLK, PF, FGA, FTA, MIN, POSS, GAMES = range(14)
BY_POSITION = ("adj_pts", "fg3m", "ast", "tov", "oreb", "dreb", "stl", "blk", "pf")
BY_ROLE = ("fga", "fta")
PUBLISHED = 2 * len(BY_POSITION) + 2 * len(BY_ROLE) + 2
PHYSICAL = 9
RESIDUAL_PENALTY = 2000.0  # lineup residual around the box line while learning weights
HOLD = (1e2, 1e3, 1e4, 1e5, 1e6)  # pull toward the published weights, in rows
ERAS = (2.0, 4.0, 8.0, 1e6)  # half-life of label seasons, in seasons
CHECK_SEASONS = 3
MINUTES = (150.0, 300.0, 600.0, 1200.0, 2400.0)
HISTORY = (0.25, 0.5, 1.0, 2.0)
FLOOR_MINUTES = (300.0, 900.0, 1800.0)
REPLACEMENT = np.array([-1.7, -0.3])


@dataclass(frozen=True)
class Memory:
    """How a season-to-date rating leans on the past; None keeps the published rule."""

    minutes: float
    half_life: float  # seasons
    floor: float  # minutes of a new-player line or replacement level inside the past


def _start(season: int) -> int:
    return date(season, 10, 14).toordinal() if season != 2020 else date(2020, 11, 1).toordinal()


def published_weights() -> FloatArray:
    """Offence and defence weights on ``box_terms``; the physical terms start at zero."""
    kinds = []
    for kind in ("obpm", "bpm"):
        pairs = [v for n in BY_POSITION for v in spec.POSITION_COEF[kind][n]]
        pairs += [v for n in BY_ROLE for v in spec.ROLE_COEF[kind][n]]
        kinds.append([*pairs, spec.POSITION_CONST[kind], spec.ROLE_CONST[kind]])
    offense, total = np.array(kinds)
    return np.column_stack([offense, total - offense])


@dataclass
class Season:
    """One season's player-team stints and the rows that build them."""

    stint: IntArray  # stint of each box row
    day: IntArray
    values: FloatArray
    team_game: IntArray  # team-game of each box row
    person: IntArray
    team: IntArray  # 0..teams-1 per stint
    tg_team: IntArray  # team-game tables, in date order
    tg_other: IntArray  # position of the opponent's team-game
    tg_day: IntArray
    tg_points: FloatArray
    tg_poss: FloatArray
    tg_lead: FloatArray  # mean margin over both sides' possessions
    teams: IntArray


class Pipeline:
    def __init__(self, poss: Possessions, players: Players) -> None:
        self.poss, self.players = poss, players
        self.n, self.size = poss.players.size, players.ids.size
        box = players.box
        self.counts = np.column_stack([*(box.column(n) for n in COUNTS), np.ones(box.day.size)])
        self.first_season = np.full(self.size, 9999)
        np.minimum.at(self.first_season, box.player, box.season)
        lead = self._leads()
        self.seasons = {s: self._season(s, lead) for s in range(FIRST_SEASON - 1, LAST_SEASON + 1)}
        fit = np.isin(box.season, list(spec.FIT_SEASONS)) & ~box.playoff
        total = self.counts[fit].sum(axis=0)
        #: league points per shot attempt over the published fitting window, one constant
        self.baseline = float(total[PTS] / (total[FGA] + spec.FTA_WEIGHT * total[FTA]))
        self.published = published_weights()
        self.final = {s: self._finished(s) for s in self.seasons}
        self.evidence = {s: self._evidence(s) for s in range(FIRST_LABEL_SEASON, LAST_SEASON)}
        self.choices: dict[str, dict[int, tuple[float, float]]] = {}
        self.weights = {k: self._era_weights(k) for k in ("era", "physical")}

    # --- season tables ------------------------------------------------------------------

    def _leads(self) -> dict[tuple[int, int], float]:
        """(game, team) -> mean margin before each possession it played, on either side."""
        poss = self.poss
        box = self.players.box
        ids = np.unique(box.team[box.season >= 2004])
        if ids.size != poss.teams:
            raise ValueError("team lists differ")
        margin = poss.context[:, 1]
        key = poss.game * 100
        keys = np.r_[key + poss.offense_team, key + poss.defense_team]
        values = np.r_[margin, -margin]
        found, at = np.unique(keys, return_inverse=True)
        mean = np.bincount(at, weights=values) / np.bincount(at)
        return {(int(k // 100), int(ids[k % 100])): float(v)
                for k, v in zip(found, mean, strict=True)}  # fmt: skip

    def _season(self, season: int, lead: dict[tuple[int, int], float]) -> Season:
        box = self.players.box
        rows = np.flatnonzero((box.season == season) & ~box.playoff)
        teams, team = np.unique(box.team[rows], return_inverse=True)
        key = box.player[rows] * 100 + team
        stints, stint = np.unique(key, return_inverse=True)
        gkey = box.game[rows] * 100 + team
        _, first, tg = np.unique(gkey, return_index=True, return_inverse=True)
        by_day = np.argsort(box.day[rows][first], kind="stable")
        rank = np.empty(by_day.size, dtype=np.int64)
        rank[by_day] = np.arange(by_day.size)
        tg, first = rank[tg], first[by_day]
        games, tg_team = box.game[rows][first], team[first]
        other = np.full(first.size, -1)
        pairs = np.argsort(games, kind="stable")
        if first.size % 2 or not np.array_equal(games[pairs[::2]], games[pairs[1::2]]):
            raise ValueError(f"{season}: a game lacks one of its teams")
        other[pairs[::2]], other[pairs[1::2]] = pairs[1::2], pairs[::2]
        values = self.counts[rows]
        return Season(
            stint, box.day[rows], values, tg, stints // 100, stints % 100, tg_team, other,
            box.day[rows][first],
            np.bincount(tg, weights=values[:, PTS]),
            np.bincount(tg, weights=values[:, POSS]) / 5.0,
            np.array([lead.get((int(g), int(teams[t])), 0.0)
                      for g, t in zip(games, tg_team, strict=True)]),
            teams,
        )  # fmt: skip

    def team_targets(
        self, table: Season, day: int, pad_to: dict[int, FloatArray] | None = None
    ) -> FloatArray:
        """Team x (offence, defence) rating per 100: schedule adjusted, corrected for leads."""
        size = table.teams.size
        at = slice(0, int(np.searchsorted(table.tg_day, day)))
        team, other = table.tg_team[at], table.tg_other[at]
        if not team.size:
            return np.zeros((size, 2))
        points, against = table.tg_points[at], table.tg_points[other]
        poss, faced = table.tg_poss[at], table.tg_poss[other]

        def total(v: FloatArray) -> FloatArray:
            return np.asarray(np.bincount(team, weights=v, minlength=size))

        league = 100.0 * points.sum() / poss.sum()
        n_for, n_against = np.maximum(total(poss), 1e-9), np.maximum(total(faced), 1e-9)
        seen = total(poss) > 0
        offense = np.where(seen, 100.0 * total(points) / n_for - league, 0.0)
        defense = np.where(seen, league - 100.0 * total(against) / n_against, 0.0)
        rival = table.tg_team[other]
        offense_sos = total(poss * defense[rival]) / n_for
        defense_sos = total(poss * offense[rival]) / n_for
        lead = total(poss * table.tg_lead[at]) / n_for
        out = np.column_stack([
            offense + offense_sos + spec.LEAD_OBPM * lead,
            defense + defense_sos + (spec.LEAD_BPM - spec.LEAD_OBPM) * lead,
        ])  # fmt: skip
        if pad_to is not None:
            last = np.array([pad_to.get(int(t), np.zeros(2)) for t in table.teams])
            w = (total(poss) / (total(poss) + spec.X_TEAM))[:, None]
            out = w * out + (1.0 - w) * last
        return np.asarray(out)

    def box_terms(self, table: Season, day: int, season: int) -> tuple[FloatArray, FloatArray]:
        """Stint x term matrix and stint totals from games before ``day``."""
        c = np.zeros((table.person.size, self.counts.shape[1]))
        at = slice(0, int(np.searchsorted(table.day, day)))
        np.add.at(c, table.stint[at], table.values[at])
        size, team = table.teams.size, table.team
        played = c[:, POSS] > 0
        t = np.zeros((size, c.shape[1]))
        np.add.at(t, team, c)
        t = np.maximum(t, 1e-9)
        share = 5.0 * c[:, POSS] / t[team, POSS]
        on = np.maximum(share, 1e-9)[:, None]
        part = c / (t[team] * on)  # share of the team's total while on the floor

        tsa = c[:, FGA] + spec.FTA_WEIGHT * c[:, FTA]
        team_tsa = t[:, FGA] + spec.FTA_WEIGHT * t[:, FTA]
        rate = t[:, PTS] / team_tsa
        above = c[:, PTS] - tsa * (rate[team] - spec.THRESH_OFFSET)
        team_above = np.maximum(np.bincount(team, weights=above, minlength=size), 1e-9)
        above_part = above / (team_above[team] * on[:, 0])
        rebounds = (c[:, OREB] + c[:, DREB]) / ((t[team, OREB] + t[team, DREB]) * on[:, 0])
        tall = self.players.height_at(season)[table.person]
        listed = np.where(np.isnan(tall), 3.0, np.clip(1.0 + 0.4 * (tall - 74.0), 1.0, 5.0))
        p0 = spec.POS_REG
        position = (
            p0[0] + p0[1] * rebounds + p0[2] * part[:, STL] + p0[3] * part[:, PF]
            + p0[4] * part[:, AST] + p0[5] * part[:, BLK]
        )  # fmt: skip
        r0 = spec.ROLE_REG
        role = r0[0] + r0[1] * part[:, AST] + r0[2] * above_part
        minutes, few = c[:, MIN], spec.SHRINK_MINUTES
        position = (minutes * position + few * listed) / (minutes + few)
        role = (minutes * role + few * spec.ROLE_PRIOR) / (minutes + few)
        for value in (position, role):
            if played.any():
                group = np.unique(team[played], return_inverse=True)[1].astype(np.int64)
                shift = spec.normalize_shift(
                    value[played], minutes[played] + 1e-9, group, int(np.max(group)) + 1
                )
                value[played] = np.clip(value[played] + shift[group], 1.0, 5.0)
        per = 100.0 * c / np.maximum(c[:, POSS], 1.0)[:, None]
        shots = 100.0 * tsa / np.maximum(c[:, POSS], 1.0)
        points = per[:, PTS] + shots * (self.baseline - rate[team])
        stats = [points, *(per[:, k] for k in (FG3M, AST, TOV, OREB, DREB, STL, BLK, PF))]
        high, big = (position - 1.0) / 4.0, (role - 1.0) / 4.0
        terms = [v for x in stats for v in (x * (1.0 - high), x * high)]
        terms += [v for k in (FGA, FTA) for v in (per[:, k] * (1.0 - big), per[:, k] * big)]
        terms += [-np.maximum(3.0 - position, 0.0) / 2.0, (role - 3.0) / 2.0]
        # physical and usage terms, all zero for an average 27-year-old of 6 ft 7
        size_ = np.where(np.isnan(tall), 0.0, (tall - 79.0) / 3.0)
        age = self.players.age(_start(season))[table.person]
        age = np.where(np.isnan(age), 0.0, (age - 27.0) / 5.0)
        terms += [
            size_, size_ * (per[:, FG3M] - 2.0), size_ * (per[:, BLK] - 1.0),
            size_ * (per[:, AST] - 5.0), size_ * (per[:, DREB] - 7.0),
            age, np.maximum(age, 0.0) ** 2, size_ * (3.0 - role), (3.0 - role) * (per[:, AST] - 5.0),
        ]  # fmt: skip
        return np.where(played[:, None], np.column_stack(terms), 0.0), c

    def rate(
        self, table: Season, terms: FloatArray, total: FloatArray, target: FloatArray,
        weights: FloatArray,
    ) -> tuple[FloatArray, FloatArray]:  # fmt: skip
        """Player x side ratings that add up to each team's target, and minutes."""
        raw = terms @ weights
        w = total[:, POSS]
        size = table.teams.size
        on = np.maximum(np.bincount(table.team, weights=w, minlength=size), 1e-9)
        mean = np.column_stack(
            [np.bincount(table.team, weights=w * raw[:, k], minlength=size) / on for k in (0, 1)]
        )
        value = raw + (target / 5.0 - mean)[table.team]
        out, poss, minutes = np.zeros((self.size, 2)), np.zeros(self.size), np.zeros(self.size)
        np.add.at(out, table.person, w[:, None] * value)
        np.add.at(poss, table.person, w)
        np.add.at(minutes, table.person, total[:, MIN])
        return out / np.maximum(poss, 1e-9)[:, None], minutes

    def _finished(self, season: int) -> dict[str, Any]:
        """A whole regular season's terms, totals and team targets."""
        table = self.seasons[season]
        end = int(np.max(table.day)) + 1
        terms, total = self.box_terms(table, end, season)
        target = self.team_targets(table, end)
        games = np.zeros(self.size)
        np.add.at(games, table.person, total[:, GAMES])
        return {"terms": terms, "total": total, "target": target, "games": games,
                "teams": dict(zip(table.teams.tolist(), target, strict=True))}  # fmt: skip

    # --- era refit -----------------------------------------------------------------------

    def _evidence(self, season: int) -> tuple[FloatArray, FloatArray]:
        """What one season's possessions say about the weights: precision and score.

        A player's true value is his box line plus a residual with ridge precision. The
        residuals and game context are integrated out, so possessions weigh as they should.
        """
        poss, n, of = self.poss, self.n, self.players.of_panel
        table, final = self.seasons[season], self.final[season]
        terms, w = final["terms"], final["total"][:, POSS]
        size = table.teams.size
        on = np.maximum(np.bincount(table.team, weights=w, minlength=size), 1e-9)
        mean = np.zeros((size, terms.shape[1]))
        np.add.at(mean, table.team, w[:, None] * terms)
        inside = terms - (mean / on[:, None])[table.team]
        line, fixed = np.zeros((self.size, terms.shape[1])), np.zeros((self.size, 2))
        total = np.zeros(self.size)
        np.add.at(line, table.person, w[:, None] * inside)
        np.add.at(fixed, table.person, w[:, None] * final["target"][table.team] / 5.0)
        np.add.at(total, table.person, w)
        total = np.maximum(total, 1e-9)[:, None]
        line, fixed = (line / total)[of], (fixed / total)[of]
        k = line.shape[1]
        value = np.zeros((2 * n, 2 * k))
        value[:n, :k], value[n:, k:] = line, line
        extra = np.column_stack([np.ones(poss.y.size), poss.context])
        regular = (~poss.playoff).astype(float)
        one = Normal(poss, poss.y, regular, extra, None, first_day=_start(season))
        one.advance(_start(season + 1))
        return weight_evidence(one, value, fixed.T.ravel(), RESIDUAL_PENALTY)

    def _era_weights(self, kind: str) -> dict[int, FloatArray]:
        """Season -> weights from earlier seasons, their pull and memory chosen on the last few."""
        k = PUBLISHED + PHYSICAL
        start = np.zeros((k, 2))
        start[:PUBLISHED] = self.published
        free = np.tile(np.arange(k) < (PUBLISHED if kind == "era" else k), 2)
        center = start.T.ravel()

        def fit(season: int, hold: float, era: float) -> FloatArray:
            precision, score = np.zeros((2 * k, 2 * k)), np.zeros(2 * k)
            for t in (t for t in self.evidence if t < season):
                a, b = self.evidence[t]
                w = 0.5 ** ((season - 1 - t) / era)
                precision, score = precision + w * a, score + w * b
            at = np.flatnonzero(free)
            left = precision[np.ix_(at, at)]
            left[np.diag_indices_from(left)] += hold
            out = center.copy()
            out[at] += np.linalg.solve(left, (score - precision @ center)[at])
            return out

        def loss(season: int, w: FloatArray) -> float:
            a, b = self.evidence[season]
            return float(w @ a @ w - 2.0 * b @ w)

        first = FIRST_LABEL_SEASON + CHECK_SEASONS + 3
        table = {
            (t, h, e): loss(t, fit(t, h, e))
            for t in range(first, LAST_SEASON) for h in HOLD for e in ERAS
        }  # fmt: skip
        out, self.choices[kind] = {}, {}
        for season in range(first + CHECK_SEASONS, LAST_SEASON + 1):
            recent = range(season - CHECK_SEASONS, season)
            best = min(((h, e) for h in HOLD for e in ERAS),
                       key=lambda c: sum(table[t, *c] for t in recent))  # fmt: skip
            out[season] = fit(season, *best).reshape(2, k).T
            self.choices[kind][season] = best
        return out

    def weights_for(self, kind: str, season: int) -> FloatArray:
        if kind != "published" and season in self.weights[kind]:
            return self.weights[kind][season]
        out = np.zeros((PUBLISHED + PHYSICAL, 2))
        out[:PUBLISHED] = self.published
        return out

    # --- the past ------------------------------------------------------------------------

    @staticmethod
    def estimate(minutes: FloatArray, games: FloatArray) -> FloatArray:
        """The published low-minute estimate, split into offence and defence."""
        total = spec.EST_INTERCEPT + spec.EST_SLOPE * minutes / (games + spec.EST_GAMES_OFFSET)
        offense = total * spec.OBPM_SPLIT
        return np.column_stack([offense, total - offense])

    def finished_ratings(self, season: int, weights: FloatArray) -> tuple[FloatArray, FloatArray]:
        final = self.final[season]
        return self.rate(
            self.seasons[season], final["terms"], final["total"], final["target"], weights
        )

    def carry(self, season: int) -> FloatArray:
        """Replica: last season's rating after the published low-minute rule."""
        value, minutes = self.finished_ratings(season - 1, self.weights_for("published", 0))
        guess = self.estimate(minutes, self.final[season - 1]["games"])
        w = np.maximum(spec.FULL_MINUTES - minutes, 0.0)[:, None] / 3.0
        blended = (minutes[:, None] * value + w * guess) / np.maximum(minutes[:, None] + w, 1e-9)
        return np.where(minutes[:, None] > 0, blended, np.nan)

    def past(self, season: int, kind: str, memory: Memory) -> FloatArray:
        """Decayed earlier ratings, with a new-player line or replacement level at low minutes."""
        weights = self.weights_for(kind, season)
        top, bottom = np.zeros((self.size, 2)), np.zeros(self.size)
        for t in range(max(season - 6, FIRST_SEASON), season):
            value, minutes = self.finished_ratings(t, weights)
            w = minutes * 0.5 ** ((season - 1 - t) / memory.half_life)
            top += w[:, None] * value
            bottom += w
        floor = np.tile(REPLACEMENT, (self.size, 1))
        new = self.first_season >= season
        floor[new] = self.entry(season)[new]
        return np.asarray((top + memory.floor * floor) / (bottom + memory.floor)[:, None])

    def entry(self, season: int) -> FloatArray:
        """New players: earlier debut classes' first-season BPM on draft, age and college."""
        x, y, w = [], [], []
        published = self.weights_for("published", 0)
        for t in range(FIRST_LABEL_SEASON, season):
            value, minutes = self.finished_ratings(t, published)
            keep = (self.first_season == t) & (minutes >= 200.0)
            x.append(rookie_line(self.players, t)[keep])
            y.append(value[keep])
            w.append(minutes[keep])
        line, target, weight = (
            rookie_line(self.players, season),
            np.concatenate(y),
            np.concatenate(w),
        )
        return np.column_stack(
            [apply(ridge(np.concatenate(x), target[:, k], weight, 20.0), line) for k in (0, 1)]
        )

    # --- dated ratings -------------------------------------------------------------------

    def lines(self, days: Sequence[tuple[int, int]], pad: bool) -> dict[int, tuple[Any, ...]]:
        """Origin -> terms, totals and team targets from this season's earlier games."""
        out = {}
        for season, day in days:
            table = self.seasons[season]
            terms, total = self.box_terms(table, day, season)
            last = self.final[season - 1]["teams"] if pad else None
            out[day] = terms, total, self.team_targets(table, day, last)
        return out

    def ratings(
        self, days: Sequence[tuple[int, int]], lines: dict[int, tuple[Any, ...]], kind: str,
        memory: Memory | None,
    ) -> dict[int, FloatArray]:  # fmt: skip
        out = {}
        open_season, past = -1, np.zeros((self.size, 2))
        for season, day in days:
            if season != open_season:
                past = self.carry(season) if memory is None else self.past(season, kind, memory)
                open_season = season
            table = self.seasons[season]
            terms, total, target = lines[day]
            value, minutes = self.rate(table, terms, total, target, self.weights_for(kind, season))
            if memory is None:
                games = np.zeros(self.size)
                np.add.at(games, table.person, total[:, GAMES])
                w = np.maximum(spec.FULL_MINUTES - minutes, 0.0)[:, None] / 3.0
                known = np.where(np.isnan(past), self.estimate(minutes, games), past)
                known = np.where(np.isnan(past) & (minutes[:, None] == 0), REPLACEMENT, known)
            else:
                w, known = np.full((self.size, 1), memory.minutes), past
            m = minutes[:, None]
            out[day] = np.where(m > 0, (m * value + w * known) / np.maximum(m + w, 1e-9), known)
        return out

    def tune(
        self, days: Sequence[tuple[int, int]], lines: dict[int, tuple[Any, ...]], kind: str
    ) -> tuple[Memory, dict[str, float]]:
        """Memory with the lowest error on actual points over the next seven days."""
        poss, of = self.poss, self.players.of_panel
        context = np.column_stack([np.ones(poss.y.size), poss.context, poss.playoff])
        early = poss.season < TUNE_SEASONS[0]
        gamma = np.linalg.lstsq(context[early], poss.y[early], rcond=None)[0]
        level = context @ gamma
        table = {}
        for half_life in HISTORY:
            for floor in FLOOR_MINUTES:
                for minutes in MINUTES:
                    memory = Memory(minutes, half_life, floor)
                    found = self.ratings(days, lines, kind, memory)
                    total, count = 0.0, 0
                    for season in TUNE_SEASONS:
                        blocks = []
                        for day in (d for s, d in days if s == season):
                            lo, hi = poss.rows(day, day + TUNE_DAYS)
                            v = found[day][of]
                            blocks.append(
                                (lo, hi, level[lo:hi] + lineup_sum(poss, lo, hi, v[:, 0], v[:, 1]))
                            )
                        part = next_error(poss, poss.y, season, blocks)
                        total, count = total + part[0], count + part[1]
                    table[memory] = total / count
        best = min(table, key=lambda m: table[m])
        return best, {f"{m.minutes:g}/{m.half_life:g}/{m.floor:g}": e for m, e in table.items()}


def build(poss: Possessions, players: Players) -> tuple[dict[str, TableRatings], dict[str, Any]]:
    pipe = Pipeline(poss, players)
    tuning = calendar_origins(poss, TUNE_SEASONS, TUNE_DAYS)
    daily = [(s, d) for s in SERVE_SEASONS for d in np.unique(poss.day[poss.season == s]).tolist()]
    tuning_lines = pipe.lines(tuning, True)
    raw, padded = pipe.lines(daily, False), pipe.lines(daily, True)
    light = Memory(300.0, 1.0, 300.0)
    memory, log = pipe.tune(tuning, tuning_lines, "published")
    full, full_log = pipe.tune(tuning, tuning_lines, "physical")
    #: arm -> (weights, memory, team target padded toward last season)
    arms: dict[str, tuple[str, Memory | None, bool]] = {
        "native_replica": ("published", None, False),
        "data_refresh": ("published", light, True),
        "memory": ("published", memory, True),
        "era": ("era", light, True),
        "physical": ("physical", light, True),
        "full": ("physical", full, True),
    }
    box = players.box
    ratings = {}
    for name, (kind, past, pad) in arms.items():
        found = pipe.ratings(daily, padded if pad else raw, kind, past)
        table, cold = {}, {}
        for season, day in daily:
            listed = np.zeros(players.ids.size, dtype=bool)
            listed[box.player[(box.season >= season - 1) & (box.day < day)]] = True
            if past is not None:
                drafted = [players.index[p] for p, (y, _) in players.draft.items() if y == season]
                listed[drafted] = True
            value = found[day][listed]
            table[day] = players.ids[listed], value[:, 0], value[:, 1]
            cold[day] = float(REPLACEMENT[0]), float(REPLACEMENT[1])
        ratings[name] = TableRatings(f"bpm_native_{name}", table, cold)
    audit = {
        "tuned": {"memory": memory.__dict__, "full": full.__dict__},
        "tuning_error": {"memory": log, "full": full_log},
        "era_choices": {
            k: {str(s): list(c) for s, c in v.items()} for k, v in pipe.choices.items()
        },
        "weights_2025": {k: v[LAST_SEASON].round(3).tolist() for k, v in pipe.weights.items()},
        "points_per_shot_baseline": pipe.baseline,
        "input_hashes": players.hashes,
    }
    return ratings, audit
