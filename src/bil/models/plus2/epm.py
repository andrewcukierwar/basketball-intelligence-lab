"""EPM+ v2 (#810): EPM's documented pipeline refit on richer data.

1. **Estimated Skills.** Each statistic has its own decay and padding, tuned on predicting
   the player's next game.
2. **Box SPM.** Long-window prior-free RAPM (2003-04 to the season before) regressed on box
   statistics from the same window.
3. **Tracking SPM.** What the box model misses, regressed on tracking-era information.
   EPM documents this for defence; the offensive half is an extension (Original).
4. **Daily RAPM** centred on that prior with separate offence and defence penalties.

The response is actual points. There is no luck target, blowout weight or team effect; those
belong to other families or to BIL xRAPM.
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
    HUSTLE,
    LAST_SEASON,
    MATCHUP,
    TRACK,
    FloatArray,
    IntArray,
    Players,
    Possessions,
    calendar_origins,
    season_over,
)
from bil.models.plus2.solver import (
    DecayedTotals,
    Normal,
    TableRatings,
    apply,
    lineup_sum,
    next_error,
    ridge,
)

# The replica's selected shape: raw prior, 365-day decay, penalties 4,000/4,000.
REPLICA_HALF_LIFE = 365.0
REPLICA_PENALTY = 4000.0
PENALTIES = (1000.0, 2000.0, 4000.0, 8000.0, 16000.0)
HALF_LIVES = (180.0, 365.0, 730.0)

TUNE_DAYS = 7
TUNE_SEASONS = (2018, 2019, 2020)  # the tracking SPM needs one earlier matchup season
SERVE_SEASONS = tuple(range(2021, LAST_SEASON + 1))
SKILL_TUNE = (2010, 2016)
SKILL_HALF_LIVES = (45.0, 90.0, 180.0, 365.0, 730.0, 1460.0)
TRACKING_FIRST = 2017  # first matchup season
LABEL_PENALTY = 1000.0
BOX_PENALTY = 1.0
TRACKING_PENALTY = 30.0
ROOKIE_PENALTY = 10.0
ROOKIE_POSSESSIONS = 500.0  # evidence at which the box prior and rookie prior weigh equally
LABEL_MIN_POSSESSIONS = 500.0
SEASON_PENALTY = 500.0
UNDRAFTED = 75.0
MIN_EXPOSURE = 25.0
WORKERS = 3

# (name, denominator, padding grid)
RATE_PADS = (50.0, 200.0, 600.0, 1500.0)
SHOT_PADS = (20.0, 60.0, 150.0, 400.0)
SKILLS = (
    ("fg2_pct", SHOT_PADS), ("fg3_pct", SHOT_PADS), ("ft_pct", SHOT_PADS),
    ("fg2a", RATE_PADS), ("fg3a", RATE_PADS), ("fta", RATE_PADS), ("oreb", RATE_PADS),
    ("dreb", RATE_PADS), ("ast", RATE_PADS), ("tov", RATE_PADS), ("stl", RATE_PADS),
    ("blk", RATE_PADS), ("pf", RATE_PADS), ("minutes", (0.5, 2.0, 5.0, 15.0)),
)  # fmt: skip


def skill_counts(players: Players) -> tuple[FloatArray, FloatArray]:
    """Numerators and denominators per player-game; rates are per possession."""
    c = players.box.column
    fg2m, fg2a = c("fgm") - c("fg3m"), c("fga") - c("fg3a")
    poss = np.maximum(c("poss"), 1.0)
    rates = [c(n) for n in ("fg3a", "fta", "oreb", "dreb", "ast", "tov", "stl", "blk", "pf")]
    top = np.column_stack([fg2m, c("fg3m"), c("ftm"), fg2a, *rates, c("min")])
    bottom = np.column_stack([fg2a, c("fg3a"), c("fta"), *([poss] * 10), np.ones(poss.size)])
    return top, bottom


def box_line(skill: FloatArray) -> FloatArray:
    """The SPM's inputs from skill columns: makes and misses, counting rates, minutes."""
    pct, attempts = skill[:, :3], 100.0 * skill[:, 3:6]
    made = pct * attempts
    return np.column_stack([made, attempts - made, 100.0 * skill[:, 6:13], skill[:, 13]])


@dataclass
class EstimatedSkills:
    half_life: FloatArray
    pad: FloatArray
    league: dict[int, FloatArray]

    def mean(self, season: int) -> FloatArray:
        """The previous season's league rates."""
        return self.league[max(season - 1, min(self.league))]


def tune_skills(players: Players, top: FloatArray, bottom: FloatArray) -> EstimatedSkills:
    """Decay and padding per statistic by next-game error, 2010-11 to 2016-17."""
    box, k = players.box, len(SKILLS)
    league = {
        int(s): top[box.season == s].sum(0) / np.maximum(bottom[box.season == s].sum(0), 1.0)
        for s in np.unique(box.season)
    }
    pads = np.array([grid for _, grid in SKILLS])
    loss = np.zeros((len(SKILL_HALF_LIVES), k, pads.shape[1]))
    values = np.concatenate([top, bottom], axis=1)
    skills = EstimatedSkills(np.zeros(k), np.zeros(k), league)
    wanted = (box.season >= SKILL_TUNE[0]) & (box.season <= SKILL_TUNE[1])
    for h, half_life in enumerate(SKILL_HALF_LIVES):
        totals = DecayedTotals(
            box.player, box.day, values, np.full(2 * k, half_life), players.ids.size
        )
        for day in np.unique(box.day[wanted]).tolist():
            state = totals.advance(day)
            lo, hi = np.searchsorted(box.day, [day, day + 1])
            mean = skills.mean(int(box.season[lo]))
            now = state[box.player[lo:hi]]
            pred = (now[:, :k, None] + (pads * mean[:, None])[None]) / (
                now[:, k:, None] + pads[None]
            )
            den = bottom[lo:hi]
            actual = top[lo:hi] / np.maximum(den, 1e-9)
            loss[h] += np.sum(den[:, :, None] * (actual[:, :, None] - pred) ** 2, axis=0)
    flat = loss.transpose(1, 0, 2).reshape(k, -1)
    h_at, pad_at = np.unravel_index(np.argmin(flat, axis=1), loss[:, 0].shape)
    skills.half_life = np.array(SKILL_HALF_LIVES)[h_at]
    skills.pad = pads[np.arange(k), pad_at]
    return skills


# --- tracking-era information ----------------------------------------------------------

PLAYS = ("isolation", "prballhandler", "prrollman", "postup", "spotup",
         "handoff", "offscreen", "cut", "transition")  # fmt: skip
SHOTS = ("0 Dribbles", "7+ Dribbles", "0-2 Feet - Very Tight", "6+ Feet - Wide Open")
SEASON_WIDTH = 1 + len(PLAYS) + 2 + len(SHOTS) + 2 + len(HUSTLE)


def season_rows(players: Players) -> tuple[IntArray, IntArray, IntArray, FloatArray]:
    """Season totals as rows dated once the season is over, so they are never read early."""
    keys = {(p, end - 1) for p, end in players.synergy} | {(p, e - 1) for p, e in players.splits}
    keys |= set(players.hustle)
    rows = []
    for player, season in keys:
        if player not in players.index:
            continue
        play = players.synergy.get((player, season + 1), {})
        shots = players.splits.get((player, season + 1), {})
        defended = [
            sum(v for n, v in play.items() if n.startswith("def_") and n.endswith(end))
            for end in ("_poss", "_pts")
        ]
        tried = [float(shots[n][0]) if n in shots else 0.0 for n in SHOTS]
        dribbles = sum(float(v[0]) for n, v in shots.items() if "Dribble" in n)
        spacing = sum(float(v[0]) for n, v in shots.items() if "Feet" in n)
        values = [
            sum(play.get(f"off_{n}_poss", 0.0) for n in PLAYS),
            *(play.get(f"off_{n}_poss", 0.0) for n in PLAYS),
            *defended,
            *tried,
            dribbles,
            spacing,
            *players.hustle.get((player, season), np.zeros(len(HUSTLE))),
        ]
        rows.append((season_over(season), players.index[player], season, values))
    rows.sort(key=lambda r: (r[0], r[1]))
    return (
        np.array([r[1] for r in rows], dtype=np.int64),
        np.array([r[0] for r in rows], dtype=np.int64),
        np.array([r[2] for r in rows], dtype=np.int64),
        np.array([r[3] for r in rows], dtype=np.float64),
    )


def _rate(top: FloatArray, bottom: FloatArray, pad: float) -> FloatArray:
    """Padded toward the pooled rate, reported as a deviation from it."""
    pooled = top.sum() / max(float(bottom.sum()), 1.0)
    return np.asarray((top + pad * pooled) / (bottom + pad) - pooled)


def tracking_line(track: FloatArray, match: FloatArray, season: FloatArray) -> tuple[Any, Any]:
    """Offence and defence inputs from any set of player totals."""
    t = {n.removeprefix("trk_"): track[:, i] for i, n in enumerate(TRACK)}
    m = {n: match[:, i] for i, n in enumerate(MATCHUP)}
    minutes = t["seconds"] / 60.0
    at = 0
    play_total = season[:, at]
    plays = season[:, at + 1 : at + 1 + len(PLAYS)]
    at += 1 + len(PLAYS)
    def_poss, def_points = season[:, at], season[:, at + 1]
    shots = season[:, at + 2 : at + 2 + len(SHOTS)]
    at += 2 + len(SHOTS)
    dribbles, spacing = season[:, at], season[:, at + 1]
    h = {n: season[:, at + 2 + i] for i, n in enumerate(HUSTLE)}
    contested, open_ = (t[f"{k}contested_field_goals_attempted"] for k in ("", "un"))
    offense = [
        _rate(t["touches"], minutes, 300.0),
        _rate(t["passes"], minutes, 300.0),
        _rate(t["secondary_assists"], minutes, 600.0),
        _rate(t["free_throw_assists"], minutes, 600.0),
        _rate(t["distance"], minutes, 300.0),
        _rate(t["rebound_chances_offensive"], minutes, 300.0),
        _rate(contested, contested + open_, 100.0),
        _rate(t["contested_field_goals_made"], contested, 200.0),
        _rate(t["uncontested_field_goals_made"], open_, 200.0),
        *(_rate(plays[:, i], play_total, 100.0) for i in range(len(PLAYS))),
        *(_rate(shots[:, i], dribbles if i < 2 else spacing, 100.0) for i in range(len(SHOTS))),
        _rate(h["screen_assists"], h["min"], 300.0),
        _rate(h["off_loose_balls_recovered"], h["min"], 300.0),
        _rate(h["off_boxouts"], h["min"], 300.0),
    ]
    pp = m["partial_possessions"]
    rim = t["defended_at_rim_field_goals_attempted"]
    defense = [
        _rate(rim, minutes, 300.0),
        _rate(t["defended_at_rim_field_goals_made"], rim, 100.0),
        _rate(t["rebound_chances_defensive"], minutes, 300.0),
        _rate(m["usage_weighted"], m["usage_pp"], 300.0),
        _rate(m["two_fga"], pp, 300.0),
        _rate(m["three_fga"], pp, 300.0),
        _rate(m["two_fgm"], m["two_fga"], 200.0),
        _rate(m["three_fgm"], m["three_fga"], 400.0),
        _rate(m["assists"], pp, 300.0),
        _rate(m["tov"], pp, 300.0),
        _rate(m["fouls"], pp, 300.0),
        _rate(m["guard_pp"], pp, 300.0),
        _rate(m["center_pp"], pp, 300.0),
        _rate(def_points, def_poss, 200.0),
        *(
            _rate(h[n], h["min"], 300.0)
            for n in ("contested_shots_2_pt", "contested_shots_3_pt", "deflections",
                      "charges_drawn", "def_loose_balls_recovered", "def_boxouts")
        ),
    ]  # fmt: skip
    return np.column_stack(offense), np.column_stack(defense)


# --- labels and season models ----------------------------------------------------------


def nuisance(poss: Possessions) -> tuple[FloatArray, FloatArray]:
    """Home court, the pre-possession score and clock controls, playoffs, season level."""
    seasons = np.unique(poss.season)
    level = (poss.season[:, None] == seasons[None]).astype(np.float64)
    columns = np.column_stack(
        [np.ones(poss.y.size), poss.context, poss.playoff.astype(np.float64), level]
    )
    fixed = 2 + poss.context.shape[1]
    return columns, np.r_[np.full(fixed, 1e-3), np.full(seasons.size, SEASON_PENALTY)]


def _start(season: int) -> int:
    """A day after the previous season's last game and before this season's first."""
    return date(season, 10, 14).toordinal() if season != 2020 else date(2020, 11, 1).toordinal()


def _sum_by_player(player: IntArray, values: FloatArray, size: int) -> FloatArray:
    out = np.zeros((size, values.shape[1]))
    np.add.at(out, player, values)
    return out


@dataclass
class SeasonModel:
    box: tuple[Any, Any]
    tracking: tuple[Any, Any] | None
    rookie: tuple[Any, Any]
    cold: tuple[float, float]


class Pipeline:
    def __init__(self, poss: Possessions, players: Players) -> None:
        self.poss, self.players = poss, players
        self.top, self.bottom = skill_counts(players)
        self.skills = tune_skills(players, self.top, self.bottom)
        self.extra, self.extra_penalty = nuisance(poss)
        self.season_player, self.season_day, self.season_of, self.season_values = season_rows(
            players
        )
        self.first_season = np.full(players.ids.size, 9999)
        np.minimum.at(self.first_season, players.box.player, players.box.season)
        self.models = self._season_models()

    # labels: prior-free RAPM over every season before ``season``
    def _labels(self, first: int) -> dict[int, tuple[FloatArray, FloatArray]]:
        poss = self.poss
        normal = Normal(
            poss, poss.y, np.ones(poss.y.size), self.extra, None, first_day=_start(first)
        )
        out = {}
        for season in (*TUNE_SEASONS, *SERVE_SEASONS):
            normal.advance(_start(season))
            people = np.zeros(normal.people)
            theta, _, _ = normal.solve(
                people, np.full(normal.people, LABEL_PENALTY), self.extra_penalty
            )
            out[season] = theta, normal.exposure
        return out

    def window_box(self, first: int, stop: int) -> FloatArray:
        """Window box line relative to each season's league line, lightly padded."""
        box, size = self.players.box, self.players.ids.size
        total = np.zeros((size, len(SKILLS)))
        weight = np.zeros(size)
        for season in range(first, stop):
            at = box.season == season
            top = _sum_by_player(box.player[at], self.top[at], size)
            bottom = _sum_by_player(box.player[at], self.bottom[at], size)
            league = self.skills.league[season]
            pad = np.array([20.0, 40.0, 20.0, *([100.0] * 10), 2.0])
            line = box_line((top + pad * league) / (bottom + pad)) - box_line(league[None])
            total += line * bottom[:, 3:4]
            weight += bottom[:, 3]
        return total / np.maximum(weight, 1.0)[:, None]

    def _season_models(self) -> dict[int, SeasonModel]:
        of, n = self.players.of_panel, self.poss.players.size
        long, recent = self._labels(FIRST_LABEL_SEASON), self._labels(TRACKING_FIRST)
        out = {}
        for season, (theta, exposure) in long.items():
            x = self.window_box(FIRST_LABEL_SEASON, season)
            seen = exposure[:n] + exposure[n:]
            keep = seen >= 2 * LABEL_MIN_POSSESSIONS
            box = tuple(
                ridge(x[of[keep]], theta[k * n : (k + 1) * n][keep], seen[keep], BOX_PENALTY)
                for k in (0, 1)
            )
            tracking = None
            if season > TRACKING_FIRST:
                label, evidence = recent[season]
                seen = evidence[:n] + evidence[n:]
                keep = seen >= 2 * LABEL_MIN_POSSESSIONS
                near = self.window_box(TRACKING_FIRST, season)[of]
                lines = tracking_line(*self._window_tracking(TRACKING_FIRST, season))
                tracking = tuple(
                    ridge(
                        lines[k][of[keep]],
                        label[k * n : (k + 1) * n][keep] - apply(box[k], near[keep]),
                        seen[keep],
                        TRACKING_PENALTY,
                    )
                    for k in (0, 1)
                )
            fringe = (exposure[:n] + exposure[n:] < 4 * LABEL_MIN_POSSESSIONS) & (exposure[:n] > 0)
            level = exposure[:n] + exposure[n:]
            cold = tuple(
                float(np.average(apply(box[k], x[of[fringe]]), weights=level[fringe]))
                for k in (0, 1)
            )
            out[season] = SeasonModel(
                (box[0], box[1]),
                None if tracking is None else (tracking[0], tracking[1]),
                self._rookies(season, box),
                (cold[0], cold[1]),
            )
        return out

    def _window_tracking(self, first: int, stop: int) -> tuple[FloatArray, FloatArray, FloatArray]:
        size = self.players.ids.size
        parts = []
        for rows in (self.players.track, self.players.matchup):
            at = (rows.season >= first) & (rows.season < stop)
            parts.append(_sum_by_player(rows.player[at], rows.values[at], size))
        at = (self.season_of >= first) & (self.season_of < stop)
        parts.append(_sum_by_player(self.season_player[at], self.season_values[at], size))
        return parts[0], parts[1], parts[2]

    def rookie_line(self, season: int) -> FloatArray:
        """Draft slot, age and last college season, all known before the season."""
        players = self.players
        out = np.zeros((players.ids.size, 13))
        age = players.age(date(season, 10, 1).toordinal())
        out[:, 0] = np.log(UNDRAFTED)
        out[:, 1] = np.where(np.isfinite(age), age, 23.0)
        out[:, 2] = np.isnan(age)
        for i, player in enumerate(players.ids.tolist()):
            drafted = players.draft.get(player)
            if drafted is not None and drafted[0] <= season:
                out[i, 0] = np.log(drafted[1])
            college = players.ncaa.get(player)
            if college is not None and college[0] <= season:
                poss, pts, orb, drb, ast, stl, blk, tov, fgm, fga, tpm, tpa, ftm, fta = college[1]
                per = 100.0 / (poss + 200.0)
                out[i, 3:] = [
                    1.0, per * pts, per * (orb + drb), per * ast, per * stl, per * blk,
                    per * tov, (fgm + 0.5 * tpm + 25) / (fga + 50), tpa / (fga + 50),
                    (ftm + 14) / (fta + 20),
                ]  # fmt: skip
        return out

    def _rookies(self, season: int, box: tuple[Any, ...]) -> tuple[Any, Any]:
        """First-season box SPM on pre-NBA information, earlier debut classes only."""
        x, y, w = [], [], []
        for debut in range(FIRST_LABEL_SEASON, season):
            line = self.window_box(debut, debut + 1)
            at = self.players.box.season == debut
            seen = np.bincount(
                self.players.box.player[at],
                weights=self.bottom[at, 3],
                minlength=self.players.ids.size,
            )
            keep = (self.first_season == debut) & (seen >= LABEL_MIN_POSSESSIONS)
            x.append(self.rookie_line(debut)[keep])
            y.append(np.column_stack([apply(box[k], line[keep]) for k in (0, 1)]))
            w.append(np.sqrt(seen[keep]))
        design, target, weight = np.concatenate(x), np.concatenate(y), np.concatenate(w)
        return (
            ridge(design, target[:, 0], weight, ROOKIE_PENALTY),
            ridge(design, target[:, 1], weight, ROOKIE_PENALTY),
        )

    # --- dated priors ------------------------------------------------------------------

    def priors(self, days: Sequence[tuple[int, int]]) -> dict[str, dict[int, FloatArray]]:
        """prior name -> day -> [players x (offence, defence)] from games before the day."""
        players, box = self.players, self.players.box
        size, k = players.ids.size, len(SKILLS)
        counts = np.concatenate([self.top, self.bottom], axis=1)
        skill_state = DecayedTotals(
            box.player, box.day, counts, np.tile(self.skills.half_life, 2), size
        )
        career = DecayedTotals(box.player, box.day, self.bottom[:, 3:4], np.array([1e12]), size)
        rich = [
            DecayedTotals(r.player, r.day, r.values, np.full(r.values.shape[1], 365.0), size)
            for r in (players.track, players.matchup)
        ]
        seasonal = DecayedTotals(
            self.season_player, self.season_day, self.season_values,
            np.full(SEASON_WIDTH, 365.0), size,
        )  # fmt: skip
        raw_pad = np.array([20.0, 40.0, 20.0, *([100.0] * 10), 2.0])
        out: dict[str, dict[int, FloatArray]] = {
            n: {} for n in ("raw", "raw_rich", "skills", "skills_rich")
        }
        rookie_season, rookie = -1, np.zeros((size, 2))
        raw_season, last_year = -1, np.zeros((size, 2 * k))
        for season, day in days:
            model, league = self.models[season], self.skills.mean(season)
            if raw_season != season:
                at = box.season == season - 1
                last_year = _sum_by_player(box.player[at], counts[at], size)
                raw_season = season
            at = slice(*np.searchsorted(box.day, [_start(season), day]))
            raw = last_year + _sum_by_player(box.player[at], counts[at], size)
            state = skill_state.advance(day)
            estimates = {
                "raw": (raw[:, :k] + raw_pad * league) / (raw[:, k:] + raw_pad),
                "skills": (state[:, :k] + self.skills.pad * league)
                / (state[:, k:] + self.skills.pad),
            }
            seen = career.advance(day)[:, 0]
            lines = tracking_line(rich[0].advance(day), rich[1].advance(day), seasonal.advance(day))
            if rookie_season != season:
                x = self.rookie_line(season)
                rookie = np.column_stack([apply(model.rookie[j], x) for j in (0, 1)])
                rookie_season = season
            trust = (seen / (seen + ROOKIE_POSSESSIONS))[:, None]
            for name, estimate in estimates.items():
                line = box_line(estimate) - box_line(league[None])
                base = np.column_stack([apply(model.box[j], line) for j in (0, 1)])
                out[name][day] = base
                if model.tracking is None:
                    raise ValueError(f"no tracking model for {season}")
                extra = np.column_stack([apply(model.tracking[j], lines[j]) for j in (0, 1)])
                out[f"{name}_rich"][day] = trust * (base + extra) + (1.0 - trust) * rookie
        return out

    # --- daily RAPM --------------------------------------------------------------------

    def fit(
        self,
        prior: dict[int, FloatArray],
        days: Sequence[tuple[int, int]],
        half_life: float,
        pairs: Sequence[tuple[float, float]],
        variance_every: int = 0,
    ) -> list[dict[int, tuple[FloatArray, FloatArray, FloatArray | None]]]:
        poss, of = self.poss, self.players.of_panel
        n = poss.players.size
        normal = Normal(poss, poss.y, np.ones(poss.y.size), self.extra, half_life)
        out: list[dict[int, tuple[FloatArray, FloatArray, FloatArray | None]]] = [{} for _ in pairs]
        for i, (_, day) in enumerate(days):
            normal.advance(day)
            center = prior[day][of].T.ravel()
            for j, (lam_o, lam_d) in enumerate(pairs):
                penalty = np.r_[np.full(n, lam_o), np.full(n, lam_d)]
                out[j][day] = normal.solve(
                    center, penalty, self.extra_penalty, MIN_EXPOSURE,
                    variance=bool(variance_every) and i % variance_every == 0,
                )  # fmt: skip
        return out

    def tune(
        self, prior: dict[int, FloatArray], days: Sequence[tuple[int, int]]
    ) -> tuple[tuple[float, float, float], dict[str, float]]:
        """Penalties and half-life with the lowest error over the next seven days."""
        poss, n = self.poss, self.poss.players.size
        pairs = [(o, d) for o in PENALTIES for d in PENALTIES]
        table: dict[tuple[float, float, float], float] = {}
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
                        pred = self.extra[lo:hi] @ level + lineup_sum(
                            poss, lo, hi, theta[:n], theta[n:]
                        )
                        blocks.append((lo, hi, pred))
                    part = next_error(poss, poss.y, season, blocks)
                    total, count = total + part[0], count + part[1]
                table[half_life, *pair] = total / count
        best = min(table, key=lambda key: table[key])
        return best, {"/".join(f"{v:g}" for v in key): e for key, e in table.items()}


def game_days(poss: Possessions, seasons: Sequence[int]) -> list[tuple[int, int]]:
    return [(s, d) for s in seasons for d in np.unique(poss.day[poss.season == s]).tolist()]


def build(poss: Possessions, players: Players) -> tuple[dict[str, TableRatings], dict[str, Any]]:
    pipe = Pipeline(poss, players)
    tuning = calendar_origins(poss, TUNE_SEASONS, TUNE_DAYS)
    serving = game_days(poss, SERVE_SEASONS)
    priors = pipe.priors([*tuning, *serving])
    tuned, tables = {}, {}
    for name in ("skills", "skills_rich"):
        tuned[name], tables[name] = pipe.tune(priors[name], tuning)
    shape = (REPLICA_HALF_LIFE, REPLICA_PENALTY, REPLICA_PENALTY)
    arms = {
        "native_replica": ("raw", shape),
        "data_refresh": ("raw_rich", shape),
        "skills": ("skills", shape),
        "skills_tierf": ("skills_rich", shape),
        "skills_od": ("skills", tuned["skills"]),
        "skills_tierf_od": ("skills_rich", tuned["skills_rich"]),
    }
    n, column = poss.players.size, np.full(players.ids.size, -1)
    column[players.of_panel] = np.arange(n)
    noise = float(np.var(poss.y[poss.season == TUNE_SEASONS[-1]]))
    ratings, spread = {}, {}
    with ThreadPoolExecutor(WORKERS) as pool:
        jobs = {
            arm: pool.submit(pipe.fit, priors[name], serving, h, [(o, d)], 60)
            for arm, (name, (h, o, d)) in arms.items()
        }
    for arm, (name, _) in arms.items():
        fit = jobs[arm].result()[0]
        table, cold = {}, {}
        deviations = []
        for season, day in serving:
            theta, _, inverse = fit[day]
            recent = (players.box.season >= season - 1) & (players.box.day < day)
            listed = np.zeros(players.ids.size, dtype=bool)
            listed[players.box.player[recent]] = True
            if name.endswith("rich"):
                drafted = [players.index[p] for p, (y, _) in players.draft.items() if y == season]
                listed[drafted] = True
            value = priors[name][day].copy()
            fitted = column >= 0
            value[fitted, 0] = theta[:n][column[fitted]]
            value[fitted, 1] = theta[n:][column[fitted]]
            table[day] = (players.ids[listed], value[listed, 0], value[listed, 1])
            cold[day] = pipe.models[season].cold
            if inverse is not None:
                own = listed & fitted
                deviations.append(
                    np.sqrt(noise * (inverse[0] + inverse[1] + 2 * inverse[2]))[column[own]].mean()
                )
        ratings[arm] = TableRatings(f"epm_native_{arm}", table, cold)
        spread[arm] = float(np.mean(deviations))
    names = [n for n, _ in SKILLS]
    audit = {
        "skill_half_life_days": dict(zip(names, pipe.skills.half_life.tolist(), strict=True)),
        "skill_padding": dict(zip(names, pipe.skills.pad.tolist(), strict=True)),
        "tuned": {k: dict(zip(("half_life", "o", "d"), v, strict=True)) for k, v in tuned.items()},
        "tuning_error": tables,
        "mean_posterior_sd": spread,
        "input_hashes": players.hashes,
    }
    return ratings, audit
