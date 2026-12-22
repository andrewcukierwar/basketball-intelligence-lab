"""PIPM+ v2 (#819): luck-adjusted on/off numbers combined with a box prior by fixed weights.

PIPM's own form. It is not a lineup regression:

1. each player's on-court and off-court team ratings, on both ends, with teammates' free throws
   and threes and opponents' shooting moved toward their usual rates;
2. those four numbers shrunk by the square root of minutes;
3. a weighted sum with a box prior;
4. a pull toward a baseline at low minutes, then a shift so each team adds up.

The variants learn the weights from how well one season's numbers explain the next season's
possessions, and pool numbers over seasons with decay.
"""

from __future__ import annotations

from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date
from typing import Any

import numpy as np

from bil.models.plus2.data import (
    FIRST_LABEL_SEASON,
    FIRST_PANEL_SEASON,
    LAST_SEASON,
    FloatArray,
    IntArray,
    Players,
    Possessions,
    calendar_origins,
)
from bil.models.plus2.epm import rookie_line
from bil.models.plus2.lebron import (
    BOX_WEIGHTS,
    FT_PAD,
    MIN,
    POSS,
    SHOTS_DIR,
    THREE_PAD,
    lebron_counts,
    rate_parts,
)
from bil.models.plus2.luck import Shots, load_shots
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
FULL_MINUTES = 3936.0
INTERCEPTS = np.array([-5.621, -3.521])
#: published second stage: on/off, box, on-court average, intercept
COMBINE = np.array([[0.24714, 0.47893, 0.20545, -0.29177], [0.42754, 0.50307, 0.29603, 0.00504]])
BASE_MINUTES = np.array([350.0, 450.0])
BASE_LEVEL = np.array([-1.7, -0.3])
TEAM_PAD = 1007.21  # possessions, the published plus-minus padding
RESIDUAL_PENALTY = 2000.0
HOLD = (0.1, 1.0, 10.0, 100.0)  # pull toward the published weights, relative to one season
CHECK_SEASONS = 3
#: seasons after which old numbers count half; None keeps this season only
HISTORY = (0.35, 0.7, 1.0, 2.0)
REGRESS = (0.5, 1.0, 2.0, 4.0)  # multiples of the published 350 and 450 minutes
WORKERS = 3


@dataclass(frozen=True)
class Rule:
    """How numbers are pooled and pulled down at low minutes."""

    history: float | None = None
    regress: float = 1.0
    pad_team: bool = True


def _start(season: int) -> int:
    return date(season, 10, 14).toordinal() if season != 2020 else date(2020, 11, 1).toordinal()


def shooter_share(
    owner: IntArray, line: IntArray, share: FloatArray, row: IntArray, shooter: IntArray
) -> FloatArray:
    """The part of each shot's possession that its shooter is credited with.

    ``owner`` is the possession of each lineup segment, ``line`` its five players. A possession
    split by a substitution gives each lineup a share, and a shooter in none of them gets zero.
    """
    width = int(np.max(np.r_[line.ravel(), shooter])) + 1
    keys = (owner[:, None] * width + line).ravel()
    found, index = np.unique(keys, return_inverse=True)
    total = np.bincount(index.ravel(), weights=np.repeat(share, line.shape[1]))
    want = row * width + shooter
    at = np.minimum(np.searchsorted(found, want), found.size - 1)
    return np.asarray(np.where(found[at] == want, total[at], 0.0))


def luck_points(
    pts: FloatArray, on: FloatArray, own_on: FloatArray, own: FloatArray, season: FloatArray,
    last: FloatArray, pads: FloatArray, regress_threes: bool,
) -> FloatArray:  # fmt: skip
    """On-court points with others' free throws and threes at their usual rates.

    Columns are FTA, FTM, 3PA, 3PM: on court, the player's own by the same
    possession shares, the player's own in full, and the season to date. On defence both own
    counts are zero. Usual rates are padded toward last season's league.
    """
    others, usual = on - own_on, season - own
    out = pts.copy()
    for k, value in ((0, 1.0), (2, 3.0)):
        pad = pads[k // 2]
        rate = (usual[:, k + 1] + pad * last[k // 2]) / np.maximum(usual[:, k] + pad, 1e-9)
        tried, made = others[:, k], others[:, k + 1]
        if k == 2 and regress_threes:  # teammates' threes are only pulled part of the way
            pool = usual[:, k] + pad
            rate = (made + pool * rate) / np.maximum(tried + pool, 1e-9)
        out += value * (tried * rate - made)
    return out


@dataclass
class Ledger:
    """One season's on-court totals by player-team stint and day."""

    person: IntArray  # panel player of each stint
    team: IntArray
    row_day: IntArray  # compressed rows, in day order
    row_stint: IntArray
    rows: FloatArray  # offence: possessions, points, 4 shot counts; same for defence; own 4 by share, own 4 in full
    team_day: IntArray
    team_row: IntArray
    team_rows: FloatArray  # offence and defence: possessions, points, 4 shot counts
    last: FloatArray  # last season's league FT% and 3P%


class Pipeline:
    def __init__(self, poss: Possessions, players: Players, shots: Shots) -> None:
        self.poss, self.players = poss, players
        self.n, self.size = poss.players.size, players.ids.size
        self.counts = lebron_counts(players)
        box = players.box
        self.first_season = np.full(self.size, 9999)
        np.minimum.at(self.first_season, box.player, box.season)
        self.regular = np.flatnonzero(~box.playoff)
        kinds = np.column_stack([~shots.three, ~shots.three & shots.made,
                                 shots.three, shots.three & shots.made]).astype(float)  # fmt: skip
        tries = np.column_stack(
            [np.bincount(shots.row, weights=k, minlength=poss.y.size) for k in kinds.T]
        )
        self.play = np.column_stack([np.ones(poss.y.size), poss.y / 100.0, tries])
        column = np.full(int(np.max(np.r_[shots.shooter, poss.players])) + 1, -1)
        column[poss.players] = np.arange(self.n)
        self.shots = shots.row, column[shots.shooter], kinds
        self.pace = {}
        for s in range(FIRST_PANEL_SEASON, LAST_SEASON + 1):
            at = self.regular[box.season[self.regular] == s - 1]
            self.pace[s] = 36.0 * float(self.counts[at, POSS].sum() / self.counts[at, MIN].sum())
        self.ledgers = {s: self._ledger(s) for s in range(FIRST_PANEL_SEASON, LAST_SEASON + 1)}
        self.final = {s: self.numbers(s, None) for s in self.ledgers}
        self.team_final = {s: self.team_rating(s, None, None) for s in self.ledgers}
        self.entries: dict[int, FloatArray] = {}

    # --- on and off the court ----------------------------------------------------------------

    def _ledger(self, season: int) -> Ledger:
        poss, teams = self.poss, self.poss.teams
        lo, hi = np.searchsorted(poss.season, [season, season + 1])
        keep = ~poss.playoff[lo:hi]
        a, b = int(poss.start[lo]), int(poss.start[hi])
        owner = np.repeat(np.arange(lo, hi), np.diff(poss.start[lo : hi + 1]))
        good = keep[owner - lo]
        owner, share = owner[good], poss.share[a:b][good]
        day = poss.day[owner]
        width = self.n * teams
        keys, values, blocks = [], [], []
        for side, line, team in ((0, poss.offense, poss.offense_team),
                                 (1, poss.defense, poss.defense_team)):  # fmt: skip
            part = np.zeros((owner.size, 20))
            part[:, 6 * side : 6 * side + 6] = share[:, None] * self.play[owner]
            for k in range(5):
                keys.append(line[a:b][good][:, k] * teams + team[owner])
                values.append(part)
                blocks.append(day)
        row, shooter, kinds = self.shots
        at = np.flatnonzero((row >= lo) & (row < hi) & (shooter >= 0))
        at = at[~poss.playoff[row[at]]]
        own = np.zeros((at.size, 20))
        credit = shooter_share(owner, poss.offense[a:b][good], share, row[at], shooter[at])
        own[:, 12:16] = credit[:, None] * kinds[at]
        own[:, 16:] = kinds[at]
        keys.append(shooter[at] * teams + poss.offense_team[row[at]])
        values.append(own)
        blocks.append(poss.day[row[at]])
        key = np.concatenate(blocks) * width + np.concatenate(keys)
        found, index = np.unique(key, return_inverse=True)
        stacked = np.concatenate(values)
        rows = np.column_stack(
            [np.bincount(index, weights=v, minlength=found.size) for v in stacked.T]
        )
        stints, stint = np.unique(found % width, return_inverse=True)
        t_rows, t_keys = [], []
        for side, team in ((0, poss.offense_team), (1, poss.defense_team)):
            part = np.zeros((int(keep.sum()), 12))
            part[:, 6 * side : 6 * side + 6] = self.play[lo:hi][keep]
            t_rows.append(part)
            t_keys.append(poss.day[lo:hi][keep] * teams + team[lo:hi][keep])
        t_found, t_index = np.unique(np.concatenate(t_keys), return_inverse=True)
        t_stacked = np.concatenate(t_rows)
        team_rows = np.column_stack(
            [np.bincount(t_index, weights=v, minlength=t_found.size) for v in t_stacked.T]
        )
        last = np.array([0.76, 0.35])
        if season > FIRST_PANEL_SEASON:
            before = self.play[(poss.season == season - 1) & ~poss.playoff].sum(axis=0)
            last = np.array([before[3] / before[2], before[5] / before[4]])
        return Ledger(stints // teams, stints % teams, found // width, stint, rows,
                      t_found // teams, t_found % teams, team_rows, last)  # fmt: skip

    def numbers(self, season: int, day: int | None) -> tuple[FloatArray, FloatArray]:
        """Player x (O on/off, O average, D on/off, D average, box inputs) and minutes.

        Uses this season's games before ``day``, or all of them.
        """
        book = self.ledgers[season]
        stop = len(book.row_day) if day is None else int(np.searchsorted(book.row_day, day))
        on = np.zeros((book.person.size, 20))
        np.add.at(on, book.row_stint[:stop], book.rows[:stop])
        team = self._team_totals(book, day)[book.team]
        league = team_rate(self._team_totals(book, day).sum(axis=0))
        pads = np.array([FT_PAD, THREE_PAD])
        parts = []
        for side in (0, 1):
            own = on[:, 12:] if side == 0 else np.zeros((len(on), 8))
            mine, whole = on[:, 6 * side : 6 * side + 6], team[:, 6 * side : 6 * side + 6]
            points = luck_points(
                mine[:, 1],
                mine[:, 2:],
                own[:, :4],
                own[:, 4:],
                whole[:, 2:],
                book.last,
                pads,
                side == 0,
            )
            played, rest = mine[:, 0], whole[:, 0] - mine[:, 0]
            sign = 1.0 if side == 0 else -1.0
            here = np.where(played > 0, 100.0 * points / np.maximum(played, 1e-9), league)
            away = 100.0 * (whole[:, 1] - points) / np.maximum(rest, 1e-9)
            swing = np.where((played > 0) & (rest > 0), sign * (here - away), 0.0)
            parts += [swing, sign * (here - league)]
        weight = on[:, 0] + on[:, 6]
        out = np.zeros((self.n, 4))
        np.add.at(out, book.person, weight[:, None] * np.column_stack(parts))
        total = np.bincount(book.person, weights=weight, minlength=self.n)
        full = np.zeros((self.size, 15))
        full[self.players.of_panel, :4] = out / np.maximum(total, 1e-9)[:, None]
        box, rows = self.players.box, self.regular
        rows = rows[box.season[rows] == season]
        if day is not None:
            rows = rows[box.day[rows] < day]
        counts = np.zeros((self.size, self.counts.shape[1]))
        np.add.at(counts, box.player[rows], self.counts[rows])
        full[:, 4:] = self._box_line(counts, season)
        return full, counts[:, MIN]

    def _box_line(self, counts: FloatArray, season: int) -> FloatArray:
        """GS%^2 and unpadded per-36 rates at last season's pace, in the published order."""
        top, bottom = rate_parts(counts)
        r = np.where(bottom > 0, top / np.maximum(bottom, 1e-9), 0.0)
        two, three, free, fg2a, fg3a, fta, ast, tov, trb, stl, blk, pf, gs = r.T
        points = 2 * fg2a * two + 3 * fg3a * three + fta * free
        pace = self.pace[season]
        return np.column_stack(
            [gs**2, *(pace * v for v in (points, trb, ast, stl, blk, tov, pf, fta, fg2a, fg3a))]
        )

    def _team_totals(self, book: Ledger, day: int | None) -> FloatArray:
        stop = len(book.team_day) if day is None else int(np.searchsorted(book.team_day, day))
        out = np.zeros((self.poss.teams, 12))
        np.add.at(out, book.team_row[:stop], book.team_rows[:stop])
        return out

    def team_rating(self, season: int, day: int | None, last: FloatArray | None) -> FloatArray:
        """Team x side points per 100 against the league, padded toward ``last`` if given."""
        total = self._team_totals(self.ledgers[season], day)
        league = team_rate(total.sum(axis=0))
        out = np.zeros((self.poss.teams, 2))
        for side, sign in ((0, 1.0), (1, -1.0)):
            poss, points = total[:, 6 * side], total[:, 6 * side + 1]
            rate = np.where(
                poss > 0, sign * (100.0 * points / np.maximum(poss, 1e-9) - league), 0.0
            )
            if last is not None:
                rate = (poss * rate + TEAM_PAD * last[:, side]) / (poss + TEAM_PAD)
            out[:, side] = rate
        return out

    # --- pooling, weights and ratings ----------------------------------------------------------

    def pooled(
        self, season: int, day: int | None, history: float | None
    ) -> tuple[FloatArray, FloatArray]:
        """Minute-weighted numbers over this season and, with decay, the ones before it."""
        now, minutes = self.final[season] if day is None else self.numbers(season, day)
        if history is None:
            return now, minutes
        top, bottom = minutes[:, None] * now, minutes.copy()
        for t in range(max(season - 5, FIRST_PANEL_SEASON), season):
            line, m = self.final[t]
            w = m * 0.5 ** ((season - t) / history)
            top += w[:, None] * line
            bottom += w
        return top / np.maximum(bottom, 1e-9)[:, None], bottom

    @staticmethod
    def terms(line: FloatArray, minutes: FloatArray) -> list[FloatArray]:
        """Per side: shrunk on/off, shrunk on-court average, and the eleven box inputs."""
        shrink = np.sqrt(minutes / FULL_MINUTES)[:, None]
        return [np.column_stack([shrink * line[:, 2 * k : 2 * k + 2], line[:, 4:]]) for k in (0, 1)]

    @staticmethod
    def published() -> tuple[list[FloatArray], FloatArray]:
        weights = [np.r_[c[0], c[2], c[1] * BOX_WEIGHTS[k]] for k, c in enumerate(COMBINE)]
        level = COMBINE[:, 1] * INTERCEPTS + COMBINE[:, 3]
        return weights, level

    def floor(self, season: int) -> FloatArray:
        """Published replacement level; new players get earlier debut classes' line."""
        if season not in self.entries:
            x, y, w = [], [], []
            weights, level = self.published()
            for t in range(FIRST_LABEL_SEASON, season):
                line, minutes = self.final[t]
                value = np.column_stack(
                    [v @ weights[k] + level[k] for k, v in enumerate(self.terms(line, minutes))]
                )
                keep = (self.first_season == t) & (minutes >= 200.0)
                x.append(rookie_line(self.players, t)[keep])
                y.append(value[keep])
                w.append(minutes[keep])
            target, weight, now = (
                np.concatenate(y),
                np.concatenate(w),
                rookie_line(self.players, season),
            )
            entry = np.column_stack([
                apply(ridge(np.concatenate(x), target[:, k], weight, 20.0), now) for k in (0, 1)
            ])  # fmt: skip
            new = (self.first_season >= season)[:, None]
            self.entries[season] = np.where(new, entry, BASE_LEVEL)
        return self.entries[season]

    def learn(self, history: float | None) -> tuple[dict[int, Any], dict[str, float]]:
        """Season -> weights from how earlier seasons' numbers explained the next season.

        Numbers of season t meet only season t + 1's possessions, so a player's on/off number
        is never asked to explain the possessions it was computed from.
        """
        poss, n, of = self.poss, self.n, self.players.of_panel
        context = np.column_stack([np.ones(poss.y.size), poss.context])
        regular = (~poss.playoff).astype(float)
        start, _ = self.published()
        center = np.concatenate(start)
        k = start[0].size
        evidence, scale = {}, np.zeros(2 * k)
        for t in range(FIRST_LABEL_SEASON, LAST_SEASON - 1):
            line, minutes = self.pooled(t, None, history)
            sides = self.terms(line, minutes)
            value, fixed = np.zeros((2 * n, 2 * k)), np.zeros((2 * n, 1))
            seen = minutes[of] > 0
            for side in (0, 1):
                x = sides[side] - np.average(sides[side], axis=0, weights=minutes)
                trust = minutes / (minutes + BASE_MINUTES[side])
                value[side * n : (side + 1) * n, side * k : (side + 1) * k] = np.where(
                    seen[:, None], (trust[:, None] * x)[of], 0.0
                )
                floor = (1.0 - trust) * BASE_LEVEL[side]
                fixed[side * n : (side + 1) * n, 0] = np.where(seen, floor[of], BASE_LEVEL[side])
            one = Normal(poss, poss.y, regular, context, None, first_day=_start(t + 1))
            one.advance(_start(t + 2))
            evidence[t + 1] = weight_evidence(one, value, fixed[:, 0], RESIDUAL_PENALTY)
            scale += np.diag(evidence[t + 1][0])
        scale /= len(evidence)

        def fit(season: int, hold: float) -> FloatArray:
            used = [evidence[t] for t in evidence if t < season]
            left = np.sum([a for a, _ in used], axis=0) + np.diag(hold * first_scale(season))
            score = np.sum([b - a @ center for a, b in used], axis=0)
            return np.asarray(center + np.linalg.solve(left, score))

        def first_scale(season: int) -> FloatArray:
            return np.asarray(
                np.mean([np.diag(evidence[t][0]) for t in evidence if t < season], axis=0)
            )

        def loss(season: int, w: FloatArray) -> float:
            a, b = evidence[season]
            return float(w @ a @ w - 2.0 * b @ w)

        out, chosen = {}, {}
        for season in (*TUNE_SEASONS, *SERVE_SEASONS):
            recent = range(season - CHECK_SEASONS, season)
            errors = [sum(loss(t, fit(t, h)) for t in recent) for h in HOLD]
            chosen[str(season)] = HOLD[int(np.argmin(errors))]
            found = fit(season, chosen[str(season)])
            out[season] = [found[:k], found[k:]], None
        return out, chosen

    def rate(
        self, season: int, day: int, rule: Rule, weights: Any, target: FloatArray
    ) -> FloatArray:
        """Player x side ratings before ``day``. ``target`` is the low-minute baseline."""
        line, minutes = self.pooled(season, day, rule.history)
        coefficients, level = weights
        sides = self.terms(line, minutes)
        out = np.zeros((self.size, 2))
        for k in (0, 1):
            value = sides[k] @ coefficients[k]
            if level is None:  # learned weights are relative to the league's average line
                value = value - minutes @ value / max(minutes.sum(), 1.0)
            else:
                value = value + level[k]
            few = rule.regress * BASE_MINUTES[k]
            out[:, k] = (minutes * value + few * target[:, k]) / (minutes + few)
        out = np.where(minutes[:, None] > 0, out, target)
        return out + self._team_shift(season, day, out, rule.pad_team)

    def _team_shift(self, season: int, day: int, value: FloatArray, pad: bool) -> FloatArray:
        """What each player's team needs to add up to its rating, by possessions so far."""
        book, teams = self.ledgers[season], self.poss.teams
        stop = int(np.searchsorted(book.row_day, day))
        if not stop:
            return np.zeros((self.size, 2))
        w = np.bincount(
            book.row_stint[:stop], weights=book.rows[:stop, 0] + book.rows[:stop, 6],
            minlength=book.person.size,
        )  # fmt: skip
        target = self.team_rating(season, day, self.team_final[season - 1] if pad else None)
        who = self.players.of_panel[book.person]
        on = np.bincount(book.team, weights=w, minlength=teams)
        shift = np.zeros((teams, 2))
        for k in (0, 1):
            mean = np.bincount(book.team, weights=w * value[who, k], minlength=teams)
            shift[:, k] = np.where(on > 0, target[:, k] / 5.0 - mean / np.maximum(on, 1e-9), 0.0)
        out, seen = np.zeros((self.size, 2)), np.zeros(self.size)
        np.add.at(out, who, w[:, None] * shift[book.team])
        np.add.at(seen, who, w)
        return np.asarray(out / np.maximum(seen, 1e-9)[:, None])

    def run(
        self, days: Sequence[tuple[int, int]], rule: Rule, weights: Any = None,
        replica: bool = False,
    ) -> dict[int, FloatArray]:  # fmt: skip
        out: dict[int, FloatArray] = {}
        targets: dict[int, FloatArray] = {}
        for season, day in days:
            now = self.published() if weights is None else weights[season]
            if season not in targets:
                if rule.history is not None:
                    targets[season] = self.floor(season)
                else:  # this season's numbers lean on last season's finished rating
                    end = int(np.max(self.ledgers[season - 1].row_day)) + 1
                    base = np.tile(BASE_LEVEL, (self.size, 1)) if replica else self.floor(season)
                    last = self.rate(
                        season - 1, end, rule, now, np.tile(BASE_LEVEL, (self.size, 1))
                    )
                    played = self.final[season - 1][1] > 0
                    targets[season] = np.where(played[:, None], last, base)
            out[day] = self.rate(season, day, rule, now, targets[season])
        return out

    def error(self, days: Sequence[tuple[int, int]], rule: Rule, weights: Any) -> float:
        """Error on actual points over the next seven days, with context fitted earlier."""
        poss, of = self.poss, self.players.of_panel
        context = np.column_stack([np.ones(poss.y.size), poss.context, poss.playoff])
        early = poss.season < TUNE_SEASONS[0]
        level = context @ np.linalg.lstsq(context[early], poss.y[early], rcond=None)[0]
        found, total, count = self.run(days, rule, weights), 0.0, 0
        for season in TUNE_SEASONS:
            blocks = []
            for day in (d for s, d in days if s == season):
                lo, hi = poss.rows(day, day + TUNE_DAYS)
                v = found[day][of]
                blocks.append((lo, hi, level[lo:hi] + lineup_sum(poss, lo, hi, v[:, 0], v[:, 1])))
            part = next_error(poss, poss.y, season, blocks)
            total, count = total + part[0], count + part[1]
        return total / count


def team_rate(total: FloatArray) -> float:
    """League points per 100 from summed team totals."""
    return float(100.0 * total[1] / total[0]) if total[0] > 0 else 110.0


def build(
    poss: Possessions, players: Players, shots: Shots | None = None
) -> tuple[dict[str, TableRatings], dict[str, Any]]:
    pipe = Pipeline(poss, players, shots or load_shots(players.root / SHOTS_DIR, poss))
    tuning = calendar_origins(poss, TUNE_SEASONS, TUNE_DAYS)
    daily = [(s, d) for s in SERVE_SEASONS for d in np.unique(poss.day[poss.season == s]).tolist()]
    for season in (*TUNE_SEASONS, *SERVE_SEASONS):
        pipe.floor(season)
    learned: dict[float | None, Any] = {h: pipe.learn(h) for h in (None, *HISTORY)}
    rules = [Rule(h, r) for h in HISTORY for r in REGRESS]
    with ThreadPoolExecutor(WORKERS) as pool:
        plain = list(pool.map(lambda r: pipe.error(tuning, r, None), rules))
        refit = list(pool.map(lambda r: pipe.error(tuning, r, learned[r.history][0]), rules))
    recency, full = rules[int(np.argmin(plain))], rules[int(np.argmin(refit))]
    arms: dict[str, tuple[Rule, Any]] = {
        "native_replica": (Rule(pad_team=False), None),
        "data_refresh": (Rule(), None),
        "refit": (Rule(), learned[None][0]),
        "recency": (recency, None),
        "full": (full, learned[full.history][0]),
    }
    with ThreadPoolExecutor(WORKERS) as pool:
        runs = {
            name: pool.submit(pipe.run, daily, rule, weights, name == "native_replica")
            for name, (rule, weights) in arms.items()
        }
    box = players.box
    ratings = {}
    for name in arms:
        found, table, cold = runs[name].result(), {}, {}
        for season, day in daily:
            listed = np.zeros(players.ids.size, dtype=bool)
            listed[box.player[(box.season >= season - 1) & (box.day < day)]] = True
            if name != "native_replica":
                drafted = [players.index[p] for p, (y, _) in players.draft.items() if y == season]
                listed[drafted] = True
            value = found[day][listed]
            table[day] = players.ids[listed], value[:, 0], value[:, 1]
            cold[day] = float(BASE_LEVEL[0]), float(BASE_LEVEL[1])
        ratings[name] = TableRatings(f"pipm_native_{name}", table, cold)
    names = [f"{r.history:g}/{r.regress:g}" for r in rules]
    audit = {
        "tuned": {"recency": recency.__dict__, "full": full.__dict__},
        "tuning_error": {
            "recency": dict(zip(names, plain, strict=True)),
            "full": dict(zip(names, refit, strict=True)),
        },
        "pull_toward_published": {str(h): c for h, (_, c) in learned.items()},
        "weights_2025": {
            str(h): [w.round(3).tolist() for w in found[LAST_SEASON][0]]
            for h, (found, _) in learned.items()
        },
        "input_hashes": players.hashes,
    }
    return ratings, audit
