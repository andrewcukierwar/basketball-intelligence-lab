"""EI+ v2 (#816): Expected Impact refit walk-forward with its own window and box prior.

EI's own form, at a cutoff:

1. fit context alone on the possessions of a fixed trailing window and subtract it;
2. offset the box prior (SPM) of the ten players;
3. fit a ridge on what is left, so a rating is prior plus deviation.

Rows in the window have equal weight. The variants change what the box prior is trained to
predict, the window's length and taper, and how often everything is refit.
"""

from __future__ import annotations

from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date
from typing import Any

import numpy as np
from scipy.linalg import solve_triangular  # type: ignore[import-untyped]

from bil.models.plus2.data import (
    FIRST_LABEL_SEASON,
    LAST_SEASON,
    FloatArray,
    Players,
    Possessions,
    calendar_origins,
)
from bil.models.plus2.epm import rookie_line, season_rows, tracking_line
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
WINDOWS = (365, 730, 1095, 1460)
PENALTIES = (2000.0, 4000.0, 8000.0, 16000.0)
LABEL_PENALTY = 2000.0
LABEL_MIN_POSSESSIONS = 500.0
BOX_PENALTY = 10.0
TRACKING_PENALTY = 100.0
TRACKING_FIRST = 2015  # first label window with two tracked seasons behind it
ROOKIE_POSSESSIONS = 500.0
CAREER_HALF_LIFE = 730.0
MIN_EXPOSURE = 25.0
WORKERS = 3
STATS = ("fg2m", "fg3m", "ftm", "fg2a", "fg3a", "fta", "ast", "tov", "oreb", "dreb", "stl",
         "blk", "pf", "min", "poss", "games")  # fmt: skip
SHOT_PADS = np.array([100.0, 200.0, 30.0])


@dataclass(frozen=True)
class Window:
    days: int = 730
    taper: bool = False  # weight falls linearly to zero at the window's far end


@dataclass(frozen=True)
class Arm:
    prior: str
    window: Window
    offense: float
    defense: float
    refit_days: int = 1


def box_counts(players: Players) -> FloatArray:
    c = players.box.column
    fields = [c("fgm") - c("fg3m"), c("fg3m"), c("ftm"), c("fga") - c("fg3a"), c("fg3a")]
    fields += [c(n) for n in ("fta", "ast", "tov", "oreb", "dreb", "stl", "blk", "pf", "min")]
    return np.column_stack([*fields, c("poss"), np.ones(players.box.day.size)])


def box_line(counts: FloatArray, league: FloatArray) -> FloatArray:
    """The SPM's raw box rates per 100 possessions, less the league's."""

    def line(x: FloatArray) -> FloatArray:
        shot = league[:3] / league[3:6]
        pct = (x[:, :3] + SHOT_PADS * shot) / (x[:, 3:6] + SHOT_PADS)
        per = league[3:13] / league[14]
        rate = 100.0 * (x[:, 3:13] + 100.0 * per) / (x[:, 14:15] + 100.0)
        minutes = (x[:, 13] + 3 * league[13] / league[15]) / (x[:, 15] + 3)
        share = rate[:, 1] / (rate[:, 0] + rate[:, 1])
        return np.column_stack([pct, rate, share, minutes])

    return np.asarray(line(counts) - line(np.zeros((1, counts.shape[1]))))


def _start(season: int) -> int:
    return date(season, 10, 14).toordinal() if season != 2020 else date(2020, 11, 1).toordinal()


class WindowRidge:
    """A trailing-window Gram, flat or tapered, from undecayed running sums."""

    def __init__(self, poss: Possessions, extra: FloatArray, window: Window) -> None:
        self.window, self.zero = window, int(poss.day[0])
        weights = [np.ones(poss.y.size)]
        if window.taper:
            weights.append((poss.day - self.zero).astype(float))
        self.parts = [
            tuple(Normal(poss, poss.y, w, extra, None) for _ in range(2)) for w in weights
        ]
        self.people = 2 * poss.players.size

    def at(self, day: int) -> tuple[FloatArray, FloatArray]:
        """Gram and moment of rows from ``day - days`` to the day before ``day``."""
        found = []
        for now, before in self.parts:
            now.advance(day)
            before.advance(max(day - self.window.days, self.zero))
            found.append((now.gram - before.gram, now.moment - before.moment))
        if not self.window.taper:
            return found[0]
        # weight 1 - (day - d) / days, written as a constant plus a term linear in d
        base = 1.0 - (day - self.zero) / self.window.days
        (g0, m0), (g1, m1) = found
        return base * g0 + g1 / self.window.days, base * m0 + m1 / self.window.days


def two_stage(
    gram: FloatArray, moment: FloatArray, people: int, prior: FloatArray, penalty: FloatArray,
    extra_penalty: FloatArray, variance: bool = False,
) -> tuple[FloatArray, FloatArray, FloatArray | None]:  # fmt: skip
    """Context first, then a prior-offset ridge with a free intercept on the remainder.

    Context columns follow the player columns; the first of them is the intercept.
    """
    context = np.linalg.solve(gram[people:, people:] + np.diag(extra_penalty), moment[people:])
    left = moment - gram[:, people:] @ context
    active = np.flatnonzero(np.diag(gram)[:people] >= MIN_EXPOSURE)
    keep = np.r_[active, people]
    nonzero = np.flatnonzero(prior)
    right = left[keep] - gram[np.ix_(keep, nonzero)] @ prior[nonzero]
    system = gram[np.ix_(keep, keep)]
    system[np.diag_indices_from(system)] += np.r_[penalty[active], 1e-3]
    lower = np.linalg.cholesky(system)
    half = solve_triangular(lower, right, lower=True, check_finite=False)
    step = solve_triangular(lower, half, lower=True, trans="T", check_finite=False)
    if not np.isfinite(step).all():
        raise ValueError("non-finite solution")
    theta = prior.copy()
    theta[active] += step[:-1]
    context[0] += step[-1]
    spread = None
    if variance:
        n = people // 2
        root = solve_triangular(lower, np.eye(keep.size), lower=True, check_finite=False)
        full = np.zeros((people, 2))  # own variance; covariance with the other side
        full[:, 0] = 1.0 / penalty
        full[active, 0] = np.sum(root[:, :-1] ** 2, axis=0)
        where = np.full(people, -1)
        where[active] = np.arange(active.size)
        both = np.flatnonzero((where[:n] >= 0) & (where[n:] >= 0))
        full[both, 1] = np.einsum("ij,ij->j", root[:, where[both]], root[:, where[both + n]])
        spread = full[:n, 0] + full[n:, 0] + 2 * full[:n, 1]
    return theta, context, spread


class Pipeline:
    def __init__(self, poss: Possessions, players: Players) -> None:
        self.poss, self.players = poss, players
        self.n, self.size = poss.players.size, players.ids.size
        seasons = np.unique(poss.season)
        level = (poss.season[:, None] == seasons[None]).astype(float)
        self.extra = np.column_stack([np.ones(poss.y.size), poss.context, poss.playoff, level])
        fixed = self.extra.shape[1] - seasons.size
        self.extra_penalty = np.r_[np.full(fixed, 1e-3), np.full(seasons.size, 100.0)]
        self.counts = box_counts(players)
        box = players.box
        self.by_season = {}
        self.league = {}
        for s in np.unique(box.season).tolist():
            total = np.zeros((self.size, self.counts.shape[1]))
            at = box.season == s
            np.add.at(total, box.player[at], self.counts[at])
            self.by_season[s], self.league[s] = total, total.sum(axis=0)
        self.first_season = np.full(self.size, 9999)
        np.minimum.at(self.first_season, box.player, box.season)
        self.season_data = season_rows(players)
        self.pairs, self.singles = self._labels()
        self.career = self._career()
        self.models = {s: self._season_model(s) for s in (*TUNE_SEASONS, *SERVE_SEASONS)}

    def _labels(self) -> tuple[dict[int, Any], dict[int, Any]]:
        """Season t -> prior-free RAPM over seasons t-1 and t, and over t alone."""
        normal = Normal(
            self.poss, self.poss.y, np.ones(self.poss.y.size), self.extra, None,
            first_day=_start(FIRST_LABEL_SEASON),
        )  # fmt: skip
        normal.advance(_start(FIRST_LABEL_SEASON))
        marks = {FIRST_LABEL_SEASON: (normal.gram.copy(), normal.moment.copy())}
        found: tuple[dict[int, Any], dict[int, Any]] = ({}, {})
        for season in range(FIRST_LABEL_SEASON, LAST_SEASON):
            normal.advance(_start(season + 1))
            for back, out in zip((1, 0), found, strict=True):
                if season - back not in marks:
                    continue
                gram, moment = marks[season - back]
                part = Normal(self.poss, self.poss.y, normal.weight, self.extra, None)
                part.gram, part.moment = normal.gram - gram, normal.moment - moment
                theta, _, _ = part.solve(
                    np.zeros(2 * self.n), np.full(2 * self.n, LABEL_PENALTY), self.extra_penalty
                )
                seen = part.exposure.reshape(2, self.n).min(axis=0)
                out[season] = theta.reshape(2, self.n).T, seen
            marks[season + 1] = normal.gram.copy(), normal.moment.copy()
            marks.pop(season - 1, None)
        return found

    def _career(self) -> dict[int, FloatArray]:
        """Season -> decayed career box counts before it starts."""
        totals = DecayedTotals(
            self.players.box.player, self.players.box.day, self.counts,
            np.full(self.counts.shape[1], CAREER_HALF_LIFE), self.size,
        )  # fmt: skip
        return {
            s: totals.advance(_start(s)).copy() for s in range(FIRST_LABEL_SEASON, LAST_SEASON + 1)
        }

    # --- box priors ------------------------------------------------------------------------

    def forward_line(self, season: int, counts: FloatArray) -> FloatArray:
        """Career box line plus age, experience and pre-NBA information."""
        line = box_line(counts, self.league[season - 1])
        entry = rookie_line(self.players, season)
        new = (counts[:, 14:15] < 200.0).astype(float)
        age = entry[:, 1:2]
        years = np.log1p(np.clip(season - self.first_season, 0, 15))[:, None]
        return np.concatenate(
            [line, age, np.maximum(age - 30.0, 0.0), years, np.log1p(counts[:, 14:15] / 1000.0),
             new, entry * new],
            axis=1,
        )  # fmt: skip

    def _tracking(self, seasons: Sequence[int]) -> tuple[FloatArray, FloatArray]:
        parts = []
        for rows in (self.players.track, self.players.matchup):
            at = np.isin(rows.season, seasons)
            parts.append(np.zeros((self.size, rows.values.shape[1])))
            np.add.at(parts[-1], rows.player[at], rows.values[at])
        who, _, of, values = self.season_data
        at = np.isin(of, np.array(seasons) - 1)  # season totals lag a season when served
        total = np.zeros((self.size, values.shape[1]))
        np.add.at(total, who[at], values[at])
        offense, defense = tracking_line(parts[0], parts[1], total)
        return offense, defense

    def _season_model(self, season: int) -> dict[str, Any]:
        """Box priors for ``season`` from labels of earlier seasons only."""
        of = self.players.of_panel
        x, y, w = [], [], []
        tx: tuple[list[FloatArray], list[FloatArray]] = ([], [])
        ty, tw = [], []
        for t in (t for t in self.pairs if t < season):
            label, seen = self.pairs[t]
            keep = seen >= 2 * LABEL_MIN_POSSESSIONS
            line = box_line(self.by_season[t - 1] + self.by_season[t], self.league[t])
            x.append(line[of[keep]])
            y.append(label[keep])
            w.append(seen[keep])
        raw = [ridge(np.concatenate(x), np.concatenate(y)[:, k], np.concatenate(w), BOX_PENALTY)
               for k in (0, 1)]  # fmt: skip
        for t in (t for t in self.pairs if TRACKING_FIRST <= t < season):
            label, seen = self.pairs[t]
            keep = seen >= 2 * LABEL_MIN_POSSESSIONS
            line = box_line(self.by_season[t - 1] + self.by_season[t], self.league[t])
            tracked = self._tracking((t - 1, t))
            fitted = np.column_stack([apply(m, line[of[keep]]) for m in raw])
            for k in (0, 1):
                tx[k].append(tracked[k][of[keep]])
            ty.append(label[keep] - fitted)
            tw.append(seen[keep])
        extra = [
            ridge(np.concatenate(tx[k]), np.concatenate(ty)[:, k], np.concatenate(tw),
                  TRACKING_PENALTY)
            for k in (0, 1)
        ]  # fmt: skip
        fx, fy, fw, debut = [], [], [], []
        for t in (t for t in self.singles if t < season):
            label, seen = self.singles[t]
            keep = seen >= LABEL_MIN_POSSESSIONS
            fx.append(self.forward_line(t, self.career[t])[of[keep]])
            fy.append(label[keep])
            fw.append(seen[keep])
            debut.append((self.first_season[of[keep]] == t, rookie_line(self.players, t)[of[keep]]))
        forward = [
            ridge(np.concatenate(fx), np.concatenate(fy)[:, k], np.concatenate(fw), BOX_PENALTY)
            for k in (0, 1)
        ]
        new = np.concatenate([d for d, _ in debut])
        entry = np.concatenate([e for _, e in debut])
        rookies = [
            ridge(entry[new], np.concatenate(fy)[new, k], np.concatenate(fw)[new], BOX_PENALTY)
            for k in (0, 1)
        ]
        label, seen = self.singles[season - 1]
        fringe = (seen > 50) & (seen < 1500)
        return {
            "raw": raw, "tracking": extra, "forward": forward, "rookies": rookies,
            "cold": label[fringe].T @ seen[fringe] / seen[fringe].sum(),
        }  # fmt: skip

    def priors(self, days: Sequence[tuple[int, int]]) -> dict[str, dict[int, FloatArray]]:
        """Prior name -> origin -> players x side, from games before the origin."""
        players, box = self.players, self.players.box
        career = DecayedTotals(
            box.player, box.day, self.counts, np.full(self.counts.shape[1], CAREER_HALF_LIFE),
            self.size,
        )  # fmt: skip
        ever = DecayedTotals(
            box.player, box.day, self.counts[:, 14:15], np.array([1e12]), self.size
        )
        rich = [
            DecayedTotals(r.player, r.day, r.values, np.full(r.values.shape[1], 365.0), self.size)
            for r in (players.track, players.matchup)
        ]
        who, when, _, values = self.season_data
        seasonal = DecayedTotals(who, when, values, np.full(values.shape[1], 365.0), self.size)
        out: dict[str, dict[int, FloatArray]] = {n: {} for n in ("raw", "rich", "forward")}
        for season, day in days:
            model = self.models[season]
            at = slice(*np.searchsorted(box.day, [_start(season), day]))
            counts = self.by_season[season - 1].copy()
            np.add.at(counts, box.player[at], self.counts[at])
            line = box_line(counts, self.league[season - 1])
            raw = np.column_stack([apply(m, line) for m in model["raw"]])
            tracked = tracking_line(
                rich[0].advance(day), rich[1].advance(day), seasonal.advance(day)
            )
            more = np.column_stack([apply(m, tracked[k]) for k, m in enumerate(model["tracking"])])
            entry = rookie_line(players, season)
            rookies = np.column_stack([apply(m, entry) for m in model["rookies"]])
            seen = ever.advance(day)
            trust = seen / (seen + ROOKIE_POSSESSIONS)
            ahead = self.forward_line(season, career.advance(day))
            out["raw"][day] = raw
            out["rich"][day] = trust * (raw + more) + (1.0 - trust) * rookies
            out["forward"][day] = (
                np.column_stack([apply(m, ahead) for m in model["forward"]]) + trust * more
            )
        return out

    # --- window ridge ----------------------------------------------------------------------

    def fit(
        self, prior: dict[int, FloatArray], days: Sequence[tuple[int, int]], window: Window,
        pairs: Sequence[tuple[float, float]], variance_every: int = 0,
    ) -> list[dict[int, Any]]:  # fmt: skip
        ridge_rows = WindowRidge(self.poss, self.extra, window)
        out: list[dict[int, Any]] = [{} for _ in pairs]
        for i, (_, day) in enumerate(days):
            gram, moment = ridge_rows.at(day)
            center = prior[day][self.players.of_panel].T.ravel()
            for j, (o, d) in enumerate(pairs):
                out[j][day] = two_stage(
                    gram, moment, 2 * self.n, center, np.repeat([o, d], self.n),
                    self.extra_penalty, bool(variance_every) and i % variance_every == 0,
                )  # fmt: skip
        return out

    def tune(
        self, prior: dict[int, FloatArray], days: Sequence[tuple[int, int]]
    ) -> tuple[tuple[Window, float, float], dict[str, float]]:
        """Window, taper and penalties by error on actual points over the next seven days."""
        pairs = [(o, d) for o in PENALTIES for d in PENALTIES if 0.4 < o / d < 2.5]
        windows = [Window(w, t) for w in WINDOWS for t in (False, True)]
        table: dict[tuple[Window, float, float], float] = {}
        with ThreadPoolExecutor(WORKERS) as pool:
            fits = pool.map(lambda w: self._errors(prior, days, w, pairs), windows)
            for window, errors in zip(windows, fits, strict=True):
                table.update({(window, *p): e for p, e in zip(pairs, errors, strict=True)})
        best = min(table, key=lambda key: table[key])
        return best, {f"{w.days}{'t' if w.taper else ''}/{o:g}/{d:g}": e
                      for (w, o, d), e in table.items()}  # fmt: skip

    def _errors(
        self, prior: dict[int, FloatArray], days: Sequence[tuple[int, int]], window: Window,
        pairs: Sequence[tuple[float, float]],
    ) -> list[float]:  # fmt: skip
        poss, n, out = self.poss, self.n, []
        for fit in self.fit(prior, days, window, pairs):
            total, count = 0.0, 0
            for season in TUNE_SEASONS:
                blocks = []
                for day in (d for s, d in days if s == season):
                    lo, hi = poss.rows(day, day + TUNE_DAYS)
                    theta, context, _ = fit[day]
                    value = lineup_sum(poss, lo, hi, theta[:n], theta[n:])
                    blocks.append((lo, hi, self.extra[lo:hi] @ context + value))
                part = next_error(poss, poss.y, season, blocks)
                total, count = total + part[0], count + part[1]
            out.append(total / count)
        return out


def build(poss: Possessions, players: Players) -> tuple[dict[str, TableRatings], dict[str, Any]]:
    pipe = Pipeline(poss, players)
    tuning = calendar_origins(poss, TUNE_SEASONS, TUNE_DAYS)
    daily = [(s, d) for s in SERVE_SEASONS for d in np.unique(poss.day[poss.season == s]).tolist()]
    weekly = calendar_origins(poss, SERVE_SEASONS, 7)
    days = sorted({*tuning, *daily, *weekly}, key=lambda v: v[1])
    priors = pipe.priors(days)
    tuned, tables = {}, {}
    for name in ("rich", "forward"):
        tuned[name], tables[name] = pipe.tune(priors[name], tuning)
    base = Window(), 8000.0, 8000.0  # the replica's selection
    arms = {
        "native_replica": Arm("raw", *base),
        "data_refresh": Arm("rich", *base),
        "forward": Arm("forward", *base),
        "window": Arm("rich", *tuned["rich"]),
        "weekly": Arm("rich", *base, refit_days=7),
        "full": Arm("forward", *tuned["forward"]),
    }
    with ThreadPoolExecutor(WORKERS) as pool:
        fits = {
            name: pool.submit(
                pipe.fit, priors[a.prior], weekly if a.refit_days == 7 else daily, a.window,
                [(a.offense, a.defense)], 60,
            )
            for name, a in arms.items()
        }  # fmt: skip
    n, box, of = pipe.n, players.box, players.of_panel
    noise = float(np.var(poss.y[poss.season == TUNE_SEASONS[-1]]))
    ratings, spread = {}, {}
    for name, arm in arms.items():
        solved = fits[name].result()[0]
        table, cold, deviations = {}, {}, []
        for season, day in weekly if arm.refit_days == 7 else daily:
            theta, _, variance = solved[day]
            listed = np.zeros(players.ids.size, dtype=bool)
            listed[box.player[(box.season >= season - 1) & (box.day < day)]] = True
            if arm.prior != "raw":
                rookies = [players.index[p] for p, (y, _) in players.draft.items() if y == season]
                listed[rookies] = True
            value = priors[arm.prior][day].copy()
            value[of] = theta.reshape(2, n).T
            table[day] = players.ids[listed], value[listed, 0], value[listed, 1]
            o, d = pipe.models[season]["cold"]
            cold[day] = float(o), float(d)
            if variance is not None:
                deviations.append(float(np.sqrt(noise * variance[listed[of]]).mean()))
        ratings[name] = TableRatings(f"ei_native_{name}", table, cold)
        spread[name] = float(np.mean(deviations))
    audit = {
        "tuned": {
            k: {"window": w.days, "taper": w.taper, "o": o, "d": d}
            for k, (w, o, d) in tuned.items()
        },
        "tuning_error": tables,
        "mean_posterior_sd": spread,
        "input_hashes": players.hashes,
    }
    return ratings, audit
