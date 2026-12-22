"""LEBRON+ v2 (#818): archetype-stabilized box prior plus luck-adjusted RAPM.

LEBRON's own form:

* **Archetypes** group players by how they play. Every box rate is padded toward its
  archetype's average, by an amount fitted for that archetype.
* **Box prior.** The published boxPIPM weights turn the padded rates into O and D.
* **RAPM** shrinks toward that prior. Offence is read from a fit where threes and free throws
  count at the shooter's expected rate; defence from a fit where they count at the
  defending team's usual opponent rate.

The variants refit the box weights with archetypes and a replacement level, add nonlinear
lineup terms, and pool seasons.
"""

from __future__ import annotations

from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date
from typing import Any

import numpy as np
from sklearn.cluster import KMeans  # type: ignore[import-untyped]

from bil.models.plus2.data import (
    FIRST_LABEL_SEASON,
    LAST_SEASON,
    FloatArray,
    Players,
    Possessions,
    calendar_origins,
)
from bil.models.plus2.ei import box_counts
from bil.models.plus2.epm import PLAYS, SHOTS, rookie_line, season_rows, tracking_line
from bil.models.plus2.luck import Shots, load_shots
from bil.models.plus2.solver import (
    DecayedTotals,
    Normal,
    TableRatings,
    apply,
    lineup_sum,
    next_error,
    ridge,
)

SHOTS_DIR = "processed/m12-plus2-shots"
TUNE_SEASONS = (2018, 2019, 2020)
TUNE_DAYS = 7
SERVE_SEASONS = tuple(range(2021, LAST_SEASON + 1))
OFFENSE_ROLES, DEFENSE_ROLES = 12, 6
ROLE_SEASONS = 3  # ended seasons behind each season's archetypes
ROLE_MIN_POSSESSIONS = 500.0
ROLE_PAD = 200.0
FT_PAD, THREE_PAD = 24.11, 242.61  # the published padding constants
LEVEL_DAYS = 30.0
REPLICA_PENALTY = 3000.0
LABEL_PENALTY = 2000.0
LABEL_MIN_POSSESSIONS = 500.0
CAREER_HALF_LIFE = 365.0
BOX_PENALTY, ROLE_PENALTY, TRACKING_PENALTY = 10.0, 100.0, 100.0
TRACKING_FIRST = 2014
REPLACEMENT_PADS = (0.0, 125.0, 250.0, 500.0, 1000.0, 2000.0, 4000.0)
MIN_EXPOSURE = 25.0
WINDOWS: tuple[float | None, ...] = (None, 365.0, 730.0, 1460.0)  # None: this season only
PENALTIES = (1000.0, 2000.0, 4000.0, 8000.0)
WORKERS = 3
#: columns of ``ei.box_counts``, then games started
(FG2M, FG3M, FTM, FG2A, FG3A, FTA, AST, TOV, OREB, DREB, STL, BLK, PF, MIN, POSS, GAMES,
 STARTS) = range(17)  # fmt: skip
#: rate -> (numerator, denominator, league-wide padding of S7)
RATES = (
    ((FG2M,), FG2A, 127.33), ((FG3M,), FG3A, THREE_PAD), ((FTM,), FTA, FT_PAD),
    ((FG2A,), POSS, 68.39), ((FG3A,), POSS, 29.29), ((FTA,), POSS, 197.58),
    ((AST,), POSS, 55.57), ((TOV,), POSS, 425.69), ((OREB, DREB), POSS, 60.52),
    ((STL,), POSS, 632.61), ((BLK,), POSS, 151.22), ((PF,), POSS, 218.92),
    ((STARTS,), GAMES, 1.0),
)  # fmt: skip
PAD_STEPS = (0.125, 0.25, 0.5, 1.0, 2.0, 4.0)  # multiples of the league-wide padding
#: published boxPIPM weights on GS%^2 and per-36 PTS TRB AST STL BLK TOV PF FTA 2PA 3PA
BOX_WEIGHTS = np.array([
    [0.632, 1.144, 0.143, 0.705, 0.597, -0.013, -1.695, -0.059, -0.308, -0.910, -0.612],
    [1.924, 0.049, 0.259, 0.192, 1.694, 1.393, -0.874, 0.251, 0.055, -0.191, -0.138],
])  # fmt: skip
OFFENSE_INPUTS = (0, 1, 2, 3, 6, 8, 9, 10)  # columns of ``per36`` for the refit offence box
DEFENSE_INPUTS = (0, 2, 4, 5, 7)


def _start(season: int) -> int:
    return date(season, 10, 14).toordinal() if season != 2020 else date(2020, 11, 1).toordinal()


def lebron_counts(players: Players) -> FloatArray:
    """Box counts per game, with a start for a top-five minutes game of the team."""
    box = players.box
    minutes = box.column("min")
    order = np.lexsort((-minutes, box.team, box.game))
    new = np.r_[True, (np.diff(box.game[order]) != 0) | (np.diff(box.team[order]) != 0)]
    first = np.maximum.accumulate(np.where(new, np.arange(order.size), 0))
    start = np.zeros(order.size)
    start[order] = np.arange(order.size) - first < 5
    return np.column_stack([box_counts(players), start])


# --- luck ------------------------------------------------------------------------------


def team_rule(poss: Possessions, shots: Shots) -> FloatArray:
    """Points per 100 with threes and free throws at the defence's usual opponent rate.

    The rate uses the team's earlier days this season, padded toward its last season, which
    is itself padded toward last season's league.
    """
    y = poss.y.copy()
    team, season, day = (v[shots.row] for v in (poss.defense_team, poss.season, poss.day))
    for three, pad, value, start in ((True, THREE_PAD, 3.0, 0.35), (False, FT_PAD, 1.0, 0.76)):
        kind = shots.three == three
        league, last = start, np.full(poss.teams, start)
        for s in np.unique(season).tolist():
            at = np.flatnonzero(kind & (season == s))
            days, when = np.unique(day[at], return_inverse=True)
            tried, made = np.zeros((2, days.size + 1, poss.teams))
            np.add.at(tried, (when + 1, team[at]), 1.0)
            np.add.at(made, (when + 1, team[at]), shots.made[at])
            tried, made = tried.cumsum(axis=0), made.cumsum(axis=0)
            rate = (made + pad * last) / (tried + pad)
            gap = value * (rate[when, team[at]] - shots.made[at])
            y += 100.0 * np.bincount(shots.row[at], weights=gap, minlength=y.size)
            league = float(made[-1].sum() / tried[-1].sum())
            last = (made[-1] + pad * league) / (tried[-1] + pad)
    return y


def less_recent_level(poss: Possessions, y: FloatArray) -> FloatArray:
    """``y`` minus the decayed mean of earlier days, LEBRON v2's 30-day scoring level."""
    days, first = np.unique(poss.day, return_index=True)
    total = np.add.reduceat(y, first)
    count = np.diff(np.r_[first, y.size]).astype(float)
    level = np.zeros(days.size)
    top, bottom = 0.0, 0.0
    for i in range(days.size):
        if i:
            keep = 0.5 ** ((days[i] - days[i - 1]) / LEVEL_DAYS)
            top, bottom = keep * (top + total[i - 1]), keep * (bottom + count[i - 1])
        level[i] = top / bottom if bottom else total[0] / count[0]
    return np.asarray(y - np.repeat(level, count.astype(int)))


# --- archetypes and padding --------------------------------------------------------------


@dataclass
class Roles:
    """K-means centres with a shared spread, read as soft memberships."""

    center: FloatArray
    scale: FloatArray
    centroids: FloatArray
    variance: FloatArray
    share: FloatArray

    @classmethod
    def fit(cls, x: FloatArray, weight: FloatArray, count: int) -> Roles:
        center, scale = x.mean(axis=0), np.maximum(x.std(axis=0), 1e-9)
        z = (x - center) / scale
        found = KMeans(count, n_init=10, random_state=818).fit(z)
        gap = z - found.cluster_centers_[found.labels_]
        share = np.bincount(found.labels_, weights=weight, minlength=count) / weight.sum()
        return cls(center, scale, found.cluster_centers_, (gap**2).mean(axis=0) + 1e-3, share)

    def member(self, x: FloatArray, evidence: FloatArray) -> FloatArray:
        """Probabilities, pulled toward the league's role shares when evidence is thin."""
        z = (x - self.center) / self.scale
        far = ((z[:, None] - self.centroids[None]) ** 2 / self.variance).sum(axis=2)
        # features are correlated, so the exponent is scaled by their number
        log = np.log(self.share + 1e-6) - 0.5 * far / np.sqrt(z.shape[1])
        p = np.exp(log - log.max(axis=1, keepdims=True))
        p /= p.sum(axis=1, keepdims=True)
        w = (evidence / (evidence + ROLE_PAD))[:, None]
        return np.asarray(w * p + (1.0 - w) * self.share)


def role_inputs(
    counts: FloatArray, height: FloatArray, side: int,
    seasonal: FloatArray | None = None, mix: FloatArray | None = None,
) -> FloatArray:  # fmt: skip
    """How a player plays: box mix and height, plus lagged play types if given.

    ``mix`` is the league's play-type total, which stands in for a player without data.
    """
    c = counts
    league = c.sum(axis=0)

    def rate(top: Any, bottom: Any, pad: float, base: float) -> FloatArray:
        return np.asarray((top + pad * base) / (bottom + pad))

    poss = c[:, POSS]
    per = [rate(c[:, k], poss, 100.0, league[k] / league[POSS])
           for k in ((AST, TOV, OREB, FTA) if side == 0 else (DREB, STL, BLK, PF))]  # fmt: skip
    tall = np.where(np.isnan(height), 79.0, height)
    if side == 1:
        return np.column_stack([*per, tall, tall])  # height counts twice: it stands in for position
    shots, all_shots = c[:, FG2A] + c[:, FG3A], league[FG2A] + league[FG3A]
    columns = [*per, rate(shots, poss, 100.0, all_shots / league[POSS]),
               rate(c[:, FG3A], shots, 50.0, league[FG3A] / all_shots), tall]  # fmt: skip
    if seasonal is not None and mix is not None:
        k, total = len(PLAYS), mix
        plays = [rate(seasonal[:, 1 + i], seasonal[:, 0], 100.0, total[1 + i] / total[0])
                 for i in range(k)]  # fmt: skip
        at = 3 + k
        pulls = [rate(seasonal[:, at + i], seasonal[:, at + len(SHOTS)], 100.0,
                      total[at + i] / total[at + len(SHOTS)]) for i in range(2)]  # fmt: skip
        columns += [np.log(p + 0.01) for p in plays] + pulls
    return np.column_stack(columns)


def rate_parts(counts: FloatArray) -> tuple[FloatArray, FloatArray]:
    top = np.column_stack([counts[:, list(n)].sum(axis=1) for n, _, _ in RATES])
    return top, counts[:, [d for _, d, _ in RATES]]


def role_means(member: FloatArray, counts: FloatArray) -> FloatArray:
    """Role x rate averages, each lightly tied to the league's."""
    top, bottom = rate_parts(counts)
    league = top.sum(axis=0) / np.maximum(bottom.sum(axis=0), 1.0)
    pad = 5.0 * np.array([p for _, _, p in RATES])
    return np.asarray((member.T @ top + pad * league) / (member.T @ bottom + pad))


def fit_pads(member: FloatArray, early: FloatArray, late: FloatArray) -> FloatArray:
    """Role x rate padding that best predicts the rest of the season from its first half.

    ``member`` must describe the first half too, or the forecast would see its answer.
    """
    top, bottom = rate_parts(early)
    rest, tries = rate_parts(late)
    base = np.array([p for _, _, p in RATES])
    target = member @ role_means(member, early)
    actual = rest / np.maximum(tries, 1.0)
    errors = np.stack([
        member.T @ (tries * (actual - (top + k * base * target) / (bottom + k * base)) ** 2)
        for k in PAD_STEPS
    ])  # fmt: skip
    # each role leans on the league's error by one average role
    errors += errors.sum(axis=1, keepdims=True) / member.shape[1]
    return np.asarray(np.array(PAD_STEPS)[errors.argmin(axis=0)] * base)


def per36(
    counts: FloatArray, member: FloatArray, means: FloatArray, pads: FloatArray, pace: float
) -> FloatArray:
    """GS%^2 and per-36 PTS TRB AST STL BLK TOV PF FTA 2PA 3PA from padded rates."""
    top, bottom = rate_parts(counts)
    pad = member @ pads
    r = (top + pad * (member @ means)) / (bottom + pad)
    two, three, free, fg2a, fg3a, fta, ast, tov, trb, stl, blk, pf, gs = r.T
    points = 2 * fg2a * two + 3 * fg3a * three + fta * free
    return np.column_stack(
        [gs**2, *(pace * v for v in (points, trb, ast, stl, blk, tov, pf, fta, fg2a, fg3a))]
    )


# --- pipeline ----------------------------------------------------------------------------


@dataclass
class SeasonBox:
    """Everything fitted on ended seasons that one served season's box prior uses."""

    roles: dict[str, tuple[Roles, Roles]]
    pads: dict[str, tuple[FloatArray, FloatArray]]
    pace: float
    mix: FloatArray  # league play-type totals of the last ended season
    refit: tuple[Any, Any] | None = None
    tracking: tuple[Any, Any] | None = None
    entry: tuple[Any, Any] | None = None
    replacement: FloatArray | None = None
    pad: float = 0.0


class Pipeline:
    def __init__(self, poss: Possessions, players: Players, shots: Shots) -> None:
        self.poss, self.players = poss, players
        self.n, self.size = poss.players.size, players.ids.size
        self.counts = lebron_counts(players)
        box = players.box
        self.half = np.zeros(box.day.size, dtype=bool)  # the first half of a player's season
        order = np.lexsort((box.day, box.season, box.player))
        key = box.player[order] * 10_000 + box.season[order]
        _, first, size = np.unique(key, return_index=True, return_counts=True)
        rank = np.arange(order.size) - np.repeat(first, size)
        self.half[order] = rank < np.repeat(size, size) / 2.0
        self.season_data = season_rows(players)
        self.totals = {s: self._total(box.season == s) for s in np.unique(box.season).tolist()}
        self.first_season = np.full(self.size, 9999)
        np.minimum.at(self.first_season, box.player, box.season)
        self.y = np.column_stack(
            [less_recent_level(poss, y) for y in (poss.y_luck, team_rule(poss, shots))]
        )
        seasons = np.unique(poss.season)
        self.level = (poss.season[:, None] == seasons[None]).astype(float)
        self.labels = self._labels()
        self.models = self._models()

    def _total(self, rows: Any) -> FloatArray:
        out = np.zeros((self.size, self.counts.shape[1]))
        np.add.at(out, self.players.box.player[rows], self.counts[rows])
        return out

    def _seasonal(self, stop: int) -> FloatArray:
        """Play-type and shot totals of the last ended season before ``stop``."""
        who, _, of, values = self.season_data
        out = np.zeros((self.size, values.shape[1]))
        at = of == stop - 1
        np.add.at(out, who[at], values[at])
        return out

    def _labels(self) -> dict[int, tuple[FloatArray, FloatArray]]:
        """Season -> LEBRON-luck RAPM of that season alone, no prior, and exposure."""
        poss, n = self.poss, self.n
        context = np.column_stack([np.ones(poss.y.size), poss.context, poss.playoff])
        out = {}
        for season in range(FIRST_LABEL_SEASON, LAST_SEASON):
            one = Normal(
                poss, self.y, np.ones(poss.y.size), context, None, first_day=_start(season)
            )
            one.advance(_start(season + 1))
            theta, _, _ = one.solve(
                np.zeros(2 * n), np.full(2 * n, LABEL_PENALTY), np.full(context.shape[1], 1e-3)
            )
            label = np.column_stack([theta[:n, 0], theta[n:, 1]])
            seen = one.exposure.reshape(2, n).T
            label -= np.sum(label * seen, axis=0) / seen.sum(axis=0)
            out[season] = label, seen.min(axis=1)
        return out

    def _roles(self, season: int, rich: bool) -> tuple[tuple[Roles, Roles], tuple[Any, Any]]:
        """Archetypes and their padding from the last three ended seasons."""
        box = self.players.box
        x: tuple[list[FloatArray], list[FloatArray]] = ([], [])
        first: tuple[list[FloatArray], list[FloatArray]] = ([], [])  # the same, first halves
        weight, early, late = [], [], []
        mix = self._seasonal(season).sum(axis=0)
        for s in range(season - ROLE_SEASONS, season):
            total = self.totals[s]
            half = self._total((box.season == s) & self.half)
            keep = total[:, POSS] >= ROLE_MIN_POSSESSIONS
            for side in (0, 1):
                extra = (self._seasonal(s), mix) if rich else ()
                tall = self.players.height_at(s)
                x[side].append(role_inputs(total, tall, side, *extra)[keep])
                first[side].append(role_inputs(half, tall, side, *extra)[keep])
            weight.append(total[keep, POSS])
            early.append(half[keep])
            late.append(self._total((box.season == s) & ~self.half)[keep])
        w = np.concatenate(weight)
        roles: list[Roles] = []
        pads: list[FloatArray] = []
        for side, count in ((0, OFFENSE_ROLES), (1, DEFENSE_ROLES)):
            if side == 1 and not rich:  # LEBRON pads both sides by offensive archetype
                roles.append(roles[0])
                pads.append(pads[0])
                continue
            inputs = np.concatenate(x[side])
            found = Roles.fit(inputs, w, count)
            roles.append(found)
            opening = np.concatenate(early)
            member = found.member(np.concatenate(first[side]), opening[:, POSS])
            pads.append(fit_pads(member, opening, np.concatenate(late)))
        return (roles[0], roles[1]), (pads[0], pads[1])

    def lines(
        self, model: SeasonBox, rich: bool, counts: FloatArray, near: FloatArray,
        season: int,
    ) -> tuple[list[FloatArray], list[FloatArray]]:  # fmt: skip
        """Per side, the padded per-36 line of ``counts`` and memberships from ``near``."""
        seasonal = self._seasonal(season)
        kind = "rich" if rich else "plain"
        lines, members = [], []
        for side in (0, 1):
            extra = (seasonal, model.mix) if rich else ()
            kind_of = 0 if side == 0 or not rich else 1
            x = role_inputs(near, self.players.height_at(season), kind_of, *extra)
            p = model.roles[kind][side].member(x, near[:, POSS])
            lines.append(per36(counts, p, role_means(p, near), model.pads[kind][side], model.pace))
            members.append(p)
        return lines, members

    def _refit_inputs(
        self, line: FloatArray, p: FloatArray, side: int, weight: FloatArray
    ) -> FloatArray:
        """Side-relevant rates, memberships, and how weights shift by archetype.

        ``weight`` is each player's possessions, so the shifts are relative to the league.
        """
        x = line[:, OFFENSE_INPUTS if side == 0 else DEFENSE_INPUTS]
        middle = np.average(x, axis=0, weights=weight)
        key = (x - middle)[:, 1:4]
        cross = (p[:, :, None] * key[:, None, :]).reshape(len(x), -1)
        return np.asarray(np.concatenate([x, p, cross], axis=1))

    def _refit_penalty(self, side: int) -> FloatArray:
        plain = len(OFFENSE_INPUTS if side == 0 else DEFENSE_INPUTS)
        roles = OFFENSE_ROLES if side == 0 else DEFENSE_ROLES
        return np.repeat([BOX_PENALTY, ROLE_PENALTY], [plain, 4 * roles])

    def _tracking(self, season: int) -> tuple[FloatArray, FloatArray]:
        parts = []
        for rows in (self.players.track, self.players.matchup):
            at = rows.season == season
            parts.append(np.zeros((self.size, rows.values.shape[1])))
            np.add.at(parts[-1], rows.player[at], rows.values[at])
        offense, defense = tracking_line(parts[0], parts[1], self._seasonal(season))
        return offense, defense

    def _models(self) -> dict[int, SeasonBox]:
        out = {}
        box = self.players.box
        career = DecayedTotals(
            box.player, box.day, self.counts,
            np.full(self.counts.shape[1], CAREER_HALF_LIFE), self.size,
        )  # fmt: skip
        before = {
            s: career.advance(_start(s)).copy() for s in range(FIRST_LABEL_SEASON, LAST_SEASON + 1)
        }
        for season in range(FIRST_LABEL_SEASON, LAST_SEASON + 1):
            last = self.totals[season - 1].sum(axis=0)
            pace = 36.0 * float(last[POSS] / last[MIN])
            plain = self._roles(season, False)
            rich = self._roles(season, True) if season >= TUNE_SEASONS[0] else plain
            out[season] = SeasonBox(
                {"plain": plain[0], "rich": rich[0]},
                {"plain": plain[1], "rich": rich[1]},
                pace,
                self._seasonal(season).sum(axis=0),
            )
        for season in (*TUNE_SEASONS, *SERVE_SEASONS):
            self._refit(out[season], season, before)
        return out

    def _refit(self, model: SeasonBox, season: int, before: dict[int, FloatArray]) -> None:
        """O and D box weights, tracking, rookies and replacement from earlier seasons.

        All seasons are described with ``season``'s archetypes, which come from ended seasons.
        """
        of = self.players.of_panel
        label_seasons = [t for t in self.labels if t < season]
        x: tuple[list[FloatArray], list[FloatArray]] = ([], [])
        y, w, when = [], [], []
        for t in label_seasons:
            label, seen = self.labels[t]
            keep = seen >= LABEL_MIN_POSSESSIONS
            line, member = self.lines(model, True, self.totals[t], self.totals[t], t)
            for k in (0, 1):
                x[k].append(
                    self._refit_inputs(line[k], member[k], k, self.totals[t][:, POSS])[of[keep]]
                )
            y.append(label[keep])
            w.append(seen[keep])
            when.append(np.full(keep.sum(), t))
        target, weight, of_season = np.concatenate(y), np.concatenate(w), np.concatenate(when)
        inputs = [np.concatenate(v) for v in x]
        refit = [ridge(inputs[k], target[:, k], weight, self._refit_penalty(k)) for k in (0, 1)]
        tx: tuple[list[FloatArray], list[FloatArray]] = ([], [])
        for t in (t for t in label_seasons if t >= TRACKING_FIRST):
            keep = self.labels[t][1] >= LABEL_MIN_POSSESSIONS
            tracked = self._tracking(t)
            for k in (0, 1):
                tx[k].append(tracked[k][of[keep]])
        late = of_season >= TRACKING_FIRST
        model.refit = refit[0], refit[1]
        extra = [
            ridge(np.concatenate(tx[k]), (target[:, k] - apply(refit[k], inputs[k]))[late],
                  weight[late], TRACKING_PENALTY)
            for k in (0, 1)
        ]  # fmt: skip
        model.tracking = extra[0], extra[1]
        rx, ry, rw = [], [], []
        low, low_weight = [], []
        for t in label_seasons:
            label, seen = self.labels[t]
            rookie = self.first_season[of] == t
            keep = rookie & (seen >= 100.0)
            rx.append(rookie_line(self.players, t)[of[keep]])
            ry.append(label[keep])
            rw.append(seen[keep])
            keep = ~rookie & (seen > 50.0) & (before[t][of, POSS] < 500.0)
            low.append(label[keep])
            low_weight.append(seen[keep])

        def fringe(n: int) -> tuple[tuple[Any, Any], FloatArray]:
            """The rookie model and replacement level of the first ``n`` label seasons."""
            line, value, weights = (np.concatenate(v[:n]) for v in (rx, ry, rw))
            entry = [ridge(line, value[:, k], weights, BOX_PENALTY) for k in (0, 1)]
            level = np.average(np.concatenate(low[:n]), 0, np.concatenate(low_weight[:n]))
            return (entry[0], entry[1]), level

        model.entry, model.replacement = fringe(len(label_seasons))
        errors = np.zeros(len(REPLACEMENT_PADS))
        for t in label_seasons[-8:]:  # each forecast by weights from the seasons before it
            n = label_seasons.index(t)
            label, seen = self.labels[t]
            line, member = self.lines(model, True, before[t], before[t], t)
            ahead = np.column_stack([
                apply(
                    ridge(np.concatenate(x[k][:n]), np.concatenate(y[:n])[:, k],
                          np.concatenate(w[:n]), self._refit_penalty(k)),
                    self._refit_inputs(line[k], member[k], k, before[t][:, POSS]),
                )
                for k in (0, 1)
            ])  # fmt: skip
            floor = self._floor(*fringe(n), t)
            for i, pad in enumerate(REPLACEMENT_PADS):
                trust = (before[t][:, POSS] / (before[t][:, POSS] + pad + 1e-9))[:, None]
                guess = (trust * ahead + (1.0 - trust) * floor)[of]
                errors[i] += float(np.sum(seen[:, None] * (label - guess) ** 2))
        model.pad = REPLACEMENT_PADS[int(np.argmin(errors))]

    def _floor(
        self, entry_model: tuple[Any, Any] | None, replacement: FloatArray | None, season: int
    ) -> FloatArray:
        """The rating of a player with no evidence: a rookie's line, or replacement level."""
        if entry_model is None or replacement is None:
            raise ValueError(f"no box refit for {season}")
        line = rookie_line(self.players, season)
        entry = np.column_stack([apply(m, line) for m in entry_model])
        return np.where((self.first_season >= season)[:, None], entry, replacement)

    # --- dated priors and lineup terms ---------------------------------------------------

    def priors(self, days: Sequence[tuple[int, int]]) -> dict[str, dict[int, FloatArray]]:
        """Prior name -> origin -> players x side, centred on possessions already played."""
        players, box = self.players, self.players.box
        decayed = DecayedTotals(
            box.player, box.day, self.counts,
            np.full(self.counts.shape[1], CAREER_HALF_LIFE), self.size,
        )  # fmt: skip
        rich = [
            DecayedTotals(r.player, r.day, r.values, np.full(r.values.shape[1], 365.0), self.size)
            for r in (players.track, players.matchup)
        ]
        out: dict[str, dict[int, FloatArray]] = {n: {} for n in ("classic", "rich", "roles")}
        for season, day in days:
            model = self.models[season]
            if model.refit is None or model.tracking is None:
                raise ValueError(f"no box refit for {season}")
            at = slice(*np.searchsorted(box.day, [_start(season), day]))
            now = np.zeros((self.size, self.counts.shape[1]))
            np.add.at(now, box.player[at], self.counts[at])
            near = now + self.totals[season - 1]
            career = decayed.advance(day)
            floor = self._floor(model.entry, model.replacement, season)
            played = now[:, POSS] + 20_000.0 * (
                self.totals[season - 1][:, POSS] / self.totals[season - 1][:, POSS].sum()
            )
            line, _ = self.lines(model, False, now, near, season)
            found = {"classic": np.column_stack([line[k] @ BOX_WEIGHTS[k] for k in (0, 1)])}
            line, member = self.lines(model, True, career, career, season)
            trust = (career[:, POSS] / (career[:, POSS] + 500.0))[:, None]
            published = np.column_stack([line[k] @ BOX_WEIGHTS[k] for k in (0, 1)])
            published = published - played @ published / played.sum()
            found["rich"] = trust * published + (1.0 - trust) * floor
            tracked = tracking_line(
                rich[0].advance(day), rich[1].advance(day), self._seasonal(season)
            )
            refit = np.column_stack([
                apply(
                    model.refit[k], self._refit_inputs(line[k], member[k], k, career[:, POSS])
                )
                + apply(model.tracking[k], tracked[k])
                for k in (0, 1)
            ])  # fmt: skip
            trust = (career[:, POSS] / (career[:, POSS] + model.pad + 1e-9))[:, None]
            found["roles"] = trust * refit + (1.0 - trust) * floor
            for name, value in found.items():
                out[name][day] = value - played @ value / played.sum()
        return out

    def lineup_terms(self) -> FloatArray:
        """Nonlinear lineup features of every possession, from games before its day.

        A plain sum over players would only move value between the players themselves, so
        each term is a square or a product.
        """
        poss, box = self.poss, self.players.box
        state = DecayedTotals(
            box.player, box.day, self.counts,
            np.full(self.counts.shape[1], CAREER_HALF_LIFE), self.size,
        )  # fmt: skip
        out = np.zeros((poss.y.size, 6))
        zero = np.zeros(self.n)
        for day in np.unique(poss.day).tolist():
            c = state.advance(day)
            league = c.sum(axis=0) if c[:, POSS].sum() > 0 else np.ones(c.shape[1])

            def rate(*k: int, c: FloatArray = c, league: FloatArray = league) -> FloatArray:
                base = league[list(k)].sum() / league[POSS]
                value = (c[:, list(k)].sum(axis=1) + 200.0 * base) / (c[:, POSS] + 200.0)
                return np.asarray(100.0 * (value - base))[self.players.of_panel]

            lo, hi = poss.rows(day, day + 1)
            tall = self.players.height_at(int(poss.season[lo]))[self.players.of_panel]
            size = np.nan_to_num(tall - 79.0)
            space, use, protect = rate(FG3A), rate(FG2A, FG3A, TOV), rate(BLK)
            spacing, usage, height = (lineup_sum(poss, lo, hi, v, zero) for v in (space, use, size))
            versus = -lineup_sum(poss, lo, hi, zero, protect)
            tallness = -lineup_sum(poss, lo, hi, zero, size)
            out[lo:hi] = np.column_stack(
                [spacing**2, usage**2, spacing * usage, spacing * versus, height**2,
                 (height - tallness) ** 2]
            )  # fmt: skip
        return np.asarray(out / out[poss.season < TUNE_SEASONS[0]].std(axis=0))

    # --- luck-adjusted RAPM ----------------------------------------------------------------

    def fit(
        self, prior: dict[int, FloatArray], days: Sequence[tuple[int, int]], extra: FloatArray,
        half_life: float | None, pairs: Sequence[tuple[float, float]], variance_every: int = 0,
    ) -> list[dict[int, Any]]:  # fmt: skip
        """Pair -> origin -> (offence, defence, context, spread); one season if no half-life."""
        n, ones = self.n, np.ones(self.poss.y.size)
        small = np.full(extra.shape[1], 1.0)
        out: list[dict[int, Any]] = [{} for _ in pairs]
        normal, open_season = Normal(self.poss, self.y, ones, extra, half_life), -1
        for i, (season, day) in enumerate(days):
            if half_life is None and season != open_season:
                normal = Normal(self.poss, self.y, ones, extra, None, first_day=_start(season))
                open_season = season
            normal.advance(day)
            center = prior[day][self.players.of_panel].T.ravel()
            for j, (o, d) in enumerate(pairs):
                theta, context, spread = normal.solve(
                    center, np.repeat([o, d], n), small, MIN_EXPOSURE,
                    bool(variance_every) and i % variance_every == 0,
                )  # fmt: skip
                sd = None if spread is None else spread[0] + spread[1] + 2.0 * spread[2]
                out[j][day] = theta[:n, 0], theta[n:, 1], context.mean(axis=1), sd
        return out

    def tune(
        self, prior: dict[int, FloatArray], days: Sequence[tuple[int, int]], extra: FloatArray
    ) -> tuple[tuple[float | None, float, float], dict[str, float]]:
        """Window and penalties by error on actual points over the next seven days."""
        poss = self.poss
        pairs = [(o, d) for o in PENALTIES for d in PENALTIES]

        def errors(window: float | None) -> list[float]:
            found = []
            for fit in self.fit(prior, days, extra, window, pairs):
                total, count = 0.0, 0
                for season in TUNE_SEASONS:
                    blocks = []
                    for day in (d for s, d in days if s == season):
                        lo, hi = poss.rows(day, day + TUNE_DAYS)
                        offense, defense, context, _ = fit[day]
                        value = lineup_sum(poss, lo, hi, offense, defense)
                        blocks.append((lo, hi, extra[lo:hi] @ context + value))
                    part = next_error(poss, poss.y, season, blocks)
                    total, count = total + part[0], count + part[1]
                found.append(total / count)
            return found

        with ThreadPoolExecutor(WORKERS) as pool:
            rows = dict(zip(WINDOWS, pool.map(errors, WINDOWS), strict=True))
        table = {(w, *p): e for w, row in rows.items() for p, e in zip(pairs, row, strict=True)}
        best = min(table, key=lambda key: table[key])
        return best, {f"{w or 'season'}/{o:g}/{d:g}": e for (w, o, d), e in table.items()}


def build(
    poss: Possessions, players: Players, shots: Shots | None = None
) -> tuple[dict[str, TableRatings], dict[str, Any]]:
    pipe = Pipeline(poss, players, shots or load_shots(players.root / SHOTS_DIR, poss))
    tuning = calendar_origins(poss, TUNE_SEASONS, TUNE_DAYS)
    daily = [(s, d) for s in SERVE_SEASONS for d in np.unique(poss.day[poss.season == s]).tolist()]
    priors = pipe.priors([*tuning, *daily])
    level = np.ones((poss.y.size, 1))
    lineup = np.column_stack([level, poss.context, poss.playoff, pipe.lineup_terms()])
    pooled, pooled_table = pipe.tune(priors["rich"], tuning, level)
    full, full_table = pipe.tune(priors["roles"], tuning, lineup)
    base = None, REPLICA_PENALTY, REPLICA_PENALTY
    arms: dict[str, tuple[str, FloatArray, tuple[float | None, float, float]]] = {
        "native_replica": ("classic", level, base),
        "data_refresh": ("rich", level, base),
        "roles": ("roles", level, base),
        "lineup": ("rich", lineup, base),
        "pooled": ("rich", level, pooled),
        "full": ("roles", lineup, full),
    }

    def run(name: str) -> dict[int, Any]:
        prior, extra, (window, o, d) = arms[name]
        return pipe.fit(priors[prior], daily, extra, window, [(o, d)], variance_every=30)[0]

    with ThreadPoolExecutor(WORKERS) as pool:
        fits = dict(zip(arms, pool.map(run, arms), strict=True))
    box, of = players.box, players.of_panel
    noise = float(np.var(poss.y[poss.season == TUNE_SEASONS[-1]]))
    ratings, spread = {}, {}
    for name, fit in fits.items():
        table, cold, sds = {}, {}, []
        for season, day in daily:
            offense, defense, _, sd = fit[day]
            value = priors[arms[name][0]][day].copy()
            value[of] = np.column_stack([offense, defense])
            listed = np.zeros(players.ids.size, dtype=bool)
            listed[box.player[(box.season >= season - 1) & (box.day < day)]] = True
            if name != "native_replica":
                listed |= _drafted(players, season)
            table[day] = players.ids[listed], value[listed, 0], value[listed, 1]
            floor = pipe.models[season].replacement
            if floor is None:
                raise ValueError(f"no replacement level for {season}")
            cold[day] = float(floor[0]), float(floor[1])
            if sd is not None:
                sds.append(float(np.sqrt(noise * sd[listed[of]]).mean()))
        ratings[name] = TableRatings(f"lebron_native_{name}", table, cold)
        spread[name] = float(np.mean(sds))
    replacement = {}
    for season in SERVE_SEASONS:
        model = pipe.models[season]
        replacement[str(season)] = [*np.asarray(model.replacement).tolist(), model.pad]
    audit = {
        "tuned": {"pooled": pooled, "full": full},
        "tuning_error": {"pooled": pooled_table, "full": full_table},
        "replacement": replacement,
        "mean_posterior_sd": spread,
        "input_hashes": players.hashes,
    }
    return ratings, audit


def _drafted(players: Players, season: int) -> Any:
    out = np.zeros(players.ids.size, dtype=bool)
    out[[players.index[p] for p, (year, _) in players.draft.items() if year == season]] = True
    return out
