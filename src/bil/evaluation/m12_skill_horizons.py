"""Box-score skills one to five seasons ahead, and first-season forecasts (#793, parts 2 and 3).

Protocol: docs/research/m12-horizons-protocol.md.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bil.evaluation.m12_horizon_inputs import Inputs
from bil.evaluation.sub13_baseline import DEV, STRESS
from bil.models.plus2.data import BOX, FIRST_BOX_SEASON, LAST_SEASON

FloatArray = NDArray[np.float64]
IntArray = NDArray[np.int64]
COUNTS = ("fga", "fta", "oreb", "dreb", "ast", "stl", "blk", "tov", "pf")
SHARES = {"fg3_share": ("fg3a", "fga"), "fg2_pct": ("fg2m", "fg2a"), "fg3_pct": ("fg3m", "fg3a"), "ft_pct": ("ftm", "fta")}  # noqa: E501  # fmt: skip
STATS = (*COUNTS, *SHARES)
#: weight in minutes / 36 or attempts: the cap when scoring, and the pull to the league rate
CAP = np.array([1000 / 36] * 9 + [300.0] * 4)
PULL = np.array([300 / 36] * 9 + [50.0, 150.0, 300.0, 50.0])
DECAY = 0.6
SKILL_ARMS = ("carry", "regressed", "aged")
ROOKIE_ARMS = ("cohort", "draft", "combine", "college", "gleague")
FIRST_COHORT = 2015
RIDGES = (1.0, 10.0, 100.0, 1000.0)


def age_curve(birth: FloatArray, season: int) -> FloatArray:
    """Years below 25, between 25 and 31, and above 31 on 1 January, in fives; 27 if unknown."""
    age = (date(season + 1, 1, 1).toordinal() - birth) / 365.25
    age = np.where(np.isnan(age), 27.0, age)
    return np.column_stack(
        [np.maximum(25 - age, 0), np.clip(age, 25, 31) - 27, np.maximum(age - 31, 0)]
    ) / 5  # fmt: skip


@dataclass(frozen=True)
class Rates:
    """Season totals behind each rate, and the decayed average known after each season."""

    first: int
    top: FloatArray  # season x player x statistic
    below: FloatArray  # minutes / 36, or attempts
    league: FloatArray  # season x statistic
    minutes: FloatArray  # season x player
    skill: FloatArray  # season x player x statistic, relative to the league of each season
    weight: FloatArray

    def rate(self, season: int) -> FloatArray:
        s = season - self.first
        return np.asarray(np.divide(self.top[s], self.below[s], out=np.zeros_like(self.top[s]), where=self.below[s] > 0))  # noqa: E501  # fmt: skip

    def recent_z(self, season: int) -> FloatArray:
        """The skill in units of its spread among players with a real role."""
        s = season - self.first
        regular = self.minutes[s] >= 500
        spread = self.skill[s][regular].std(0)
        return np.asarray(self.skill[s] / np.maximum(spread, 1e-9))


def season_rates(d: Inputs) -> Rates:
    b = d.box
    seasons, n = LAST_SEASON - FIRST_BOX_SEASON + 1, d.ids.size
    use = ~b["playoff"]
    value = {name: b["values"][use, i] for i, name in enumerate(BOX)}
    value["fg2m"], value["fg2a"] = value["fgm"] - value["fg3m"], value["fga"] - value["fg3a"]
    cell = (b["season"][use] - FIRST_BOX_SEASON) * n + b["player"][use]

    def total(x: FloatArray) -> FloatArray:
        return np.bincount(cell, x, minlength=seasons * n).reshape(seasons, n)

    minutes = total(value["min"])
    top = np.stack([total(value[c]) for c in COUNTS] + [total(value[a]) for a, _ in SHARES.values()], axis=2)  # noqa: E501  # fmt: skip
    below = np.stack([minutes / 36] * 9 + [total(value[b_]) for _, b_ in SHARES.values()], axis=2)
    league = top.sum(1) / below.sum(1)
    made, weight = np.zeros((n, len(STATS))), np.zeros((n, len(STATS)))
    skill, seen = np.zeros_like(top), np.zeros_like(top)
    for s in range(seasons):
        made = DECAY * made + top[s] - below[s] * league[s]
        weight = DECAY * weight + below[s]
        skill[s], seen[s] = made / (weight + PULL), weight
    return Rates(FIRST_BOX_SEASON, top, below, league, minutes, skill, seen)


# --- part 2 -------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Pairs:
    """Players seen by season ``at`` who played in ``at + h``."""

    who: IntArray
    x: dict[str, FloatArray]  # arm -> players x features x statistic
    base: FloatArray  # league at the origin, plus the carried skill
    y: FloatArray
    below: FloatArray
    seen: FloatArray  # exposure behind the skill at the origin


def pairs(d: Inputs, r: Rates, at: int, h: int) -> Pairs:
    s = at - r.first
    who = np.flatnonzero((r.weight[s][:, 0] > 0) & (r.minutes[s + h] > 0))
    skill = r.skill[s][who]
    ones = np.ones((who.size, 1))
    curve = age_curve(d.birth[who], at + h)

    def stack(*columns: FloatArray) -> FloatArray:
        return np.stack([np.column_stack([skill[:, k], *columns]) for k in range(len(STATS))], axis=2)  # noqa: E501  # fmt: skip

    x = {"regressed": stack(ones), "aged": stack(ones, curve)}
    return Pairs(
        who, x, r.league[s] + skill, r.rate(at + h)[who], r.below[s + h][who], r.weight[s][who]
    )


def skill_forecast(d: Inputs, r: Rates, target: int, h: int, arm: str) -> tuple[Pairs, FloatArray, FloatArray]:  # noqa: E501  # fmt: skip
    """Forecast rates, and their standard deviation over a season of real exposure.

    The spread depends only on what is known at the origin, not on the season's own exposure.
    """
    past = [pairs(d, r, at, h) for at in range(r.first + 1, target - 2 * h + 1)]
    now = pairs(d, r, target - h, h)
    mean, sd = now.base.copy(), np.zeros_like(now.base)
    for k in range(len(STATS)):
        w = np.concatenate([np.minimum(p.below[:, k], CAP[k]) for p in past])
        miss = np.concatenate([p.y[:, k] - p.base[:, k] for p in past])
        if arm != "carry":
            x = np.vstack([p.x[arm][:, :, k] for p in past])
            gram = x.T @ (x * w[:, None])
            beta = np.linalg.solve(gram + 1e-6 * np.trace(gram) * np.eye(gram.shape[0]), x.T @ (w * miss))  # noqa: E501  # fmt: skip
            miss = miss - x @ beta
            mean[:, k] += now.x[arm][:, :, k] @ beta
        real = np.concatenate([p.below[:, k] >= CAP[k] / 3 for p in past])
        seen = np.concatenate([p.seen[:, k] for p in past])
        sd[:, k] = spread(miss[real], seen[real] + PULL[k], now.seen[:, k] + PULL[k])
    return now, mean, sd


def spread(miss: FloatArray, seen: FloatArray, now: FloatArray) -> FloatArray:
    """Squared errors regressed on one over the exposure known at the origin."""
    square = miss**2
    x = np.column_stack([np.ones(seen.size), 1 / seen])
    a, b = np.linalg.solve(x.T @ x, x.T @ square)
    floor = 0.05 * float(square.mean())
    return np.asarray(np.sqrt(np.maximum(a + b / now, floor)))


def loss(p: Pairs, mean: FloatArray) -> FloatArray:
    """Weighted squared error, player x statistic."""
    return np.asarray(np.minimum(p.below, CAP) * (p.y - mean) ** 2)


Cell = tuple[IntArray, Mapping[str, FloatArray]]  # players, and each arm's losses by statistic


def ratios(cells: Sequence[Cell], a: str, b: str, base: str, draws: int = 2000) -> dict[str, Any]:
    """Difference of two arms' mean RMSE ratios to ``base``, resampling whole players."""
    who = np.concatenate([w for w, _ in cells])
    people, inverse = np.unique(who, return_inverse=True)

    def summed(arm: str) -> FloatArray:
        out = np.zeros((people.size, len(STATS)))
        np.add.at(out, inverse, np.vstack([losses[arm] for _, losses in cells]))
        return out

    sums = {n: summed(n) for n in {a, b, base}}
    rng = np.random.default_rng(535)
    counts = rng.multinomial(people.size, np.full(people.size, 1 / people.size), draws)

    def statistic(weight: FloatArray) -> FloatArray:
        root = {n: np.sqrt(weight @ v) for n, v in sums.items()}
        return np.asarray(((root[a] - root[b]) / root[base]).mean(-1))

    return {"delta": float(statistic(np.ones(people.size))),
            "ci95": np.quantile(statistic(counts.astype(np.float64)), [0.025, 0.975]).tolist()}  # fmt: skip


def ratio(cells: Sequence[Cell], arm: str, base: str) -> FloatArray:
    """RMSE of an arm over the base arm's, by statistic."""
    top, below = (np.sum([losses[n].sum(0) for _, losses in cells], axis=0) for n in (arm, base))
    return np.asarray(np.sqrt(top / below))


def skill_report(d: Inputs, r: Rates, horizons: Sequence[int]) -> dict[str, Any]:
    cells: dict[tuple[int, int], tuple[IntArray, dict[str, FloatArray]]] = {}
    inside: dict[tuple[int, int, str], FloatArray] = {}
    for y in (*DEV, *STRESS):
        for h in horizons:
            losses = {}
            for a in SKILL_ARMS:
                p, mean, sd = skill_forecast(d, r, y, h, a)
                losses[a] = loss(p, mean)
                ok = p.below >= CAP / 3
                hit = np.where(ok, np.abs(p.y - mean) <= 1.2816 * sd, np.nan)
                inside[y, h, a] = hit
            cells[y, h] = (p.who, losses)
    chosen, steps = _choose(SKILL_ARMS, [cells[y, h] for y in DEV for h in horizons])
    out: dict[str, Any] = {"chosen": chosen, "development_steps": steps, "periods": {}}
    for label, years in (("dev", DEV), ("stress", STRESS)):
        rows: dict[str, Any] = {}
        for h in horizons:
            part = [cells[y, h] for y in years]
            covered = np.nanmean(np.vstack([inside[y, h, chosen] for y in years]), axis=0)
            rows[str(h)] = {
                "loss": {a: float(ratio(part, a, "carry").mean()) for a in SKILL_ARMS},
                "chosen_minus_carry": ratios(part, chosen, "carry", "carry"),
                "aged_minus_regressed": ratios(part, "aged", "regressed", "carry"),
                "rmse_ratio": dict(zip(STATS, ratio(part, chosen, "carry").tolist(), strict=True)),
                "covered_80": dict(zip(STATS, covered.tolist(), strict=True)),
            }  # fmt: skip
        out["periods"][label] = rows
    return out


def _choose(arms: Sequence[str], cells: Sequence[Cell]) -> tuple[str, dict[str, Any]]:
    chosen, steps = arms[0], {}
    for a in arms[1:]:
        steps[a] = {"against": chosen, **ratios(cells, a, chosen, arms[0])}
        if steps[a]["ci95"][1] < 0:
            chosen = a
    return chosen, steps


# --- part 3 -------------------------------------------------------------------------------------


def debuts(r: Rates) -> IntArray:
    """First season with minutes; 0 for none or for players already in the first box season."""
    played = r.minutes > 0
    first = np.where(played.any(0), played.argmax(0) + r.first, 0)
    return np.asarray(np.where(first == r.first, 0, first))


def _college(line: FloatArray) -> list[float]:
    poss, pts, orb, drb, ast, stl, blk, tov, fgm, fga, tpm, tpa, ftm, fta = line
    per = 100 / max(poss, 1.0)
    use = fga + 0.44 * fta
    return [
        np.log1p(poss), pts * per, orb * per, drb * per, ast * per, stl * per, blk * per,
        tov * per, use * per, pts / max(2 * use, 1.0), (tpa + 10) / (fga + 30),
        (tpm + 17) / (tpa + 50), (ftm + 35) / (fta + 50),
    ]  # fmt: skip


def _gleague(line: FloatArray) -> list[float]:
    minutes, fga, fg3a, fta, oreb, dreb, ast, stl, blk, tov, pf, fgm, fg3m, ftm = line
    per = 36 / max(minutes, 1.0)
    keep = minutes / (minutes + 300)
    return [np.log1p(minutes)] + [keep * v * per for v in (fga, fg3a, fta, oreb, dreb, ast, stl, blk, tov, pf)] + [(ftm + 35) / (fta + 50), (fg3m + 17) / (fg3a + 50), (fgm - fg3m + 25) / (fga - fg3a + 50)]  # noqa: E501  # fmt: skip


def prospect_inputs(d: Inputs, who: IntArray, season: int) -> dict[str, FloatArray]:
    """Everything known before ``season``, NaN where a source has nothing."""
    age = (date(season + 1, 1, 1).toordinal() - d.birth[who]) / 365.25
    blocks: dict[str, list[list[float]]] = {k: [] for k in ROOKIE_ARMS[1:]}
    for i, p in enumerate(who):
        year, pick = d.draft.get(int(p), (9999, 0))
        drafted = year <= season
        blocks["draft"].append([np.log(pick if drafted else 75), float(not drafted), float(season - year if drafted else 0), age[i], age[i] ** 2 / 25, d.height[p]])  # noqa: E501  # fmt: skip
        when, body = d.combine.get(int(p), (9999, []))
        if when <= season:
            weight, span, reach, leap, sprint, height = body
            blocks["combine"].append([weight, span - height, reach - height, leap, sprint])
        else:
            blocks["combine"].append([np.nan] * 5)
        end, line = d.college.get(int(p), (9999, np.zeros(14)))
        blocks["college"].append(_college(line) if end <= season else [np.nan] * 13)
        lines = [d.gleague[int(p), s] for s in range(season - 3, season) if (int(p), s) in d.gleague]  # noqa: E501  # fmt: skip
        blocks["gleague"].append(_gleague(np.sum(lines, axis=0)) if lines else [np.nan] * 14)
    return {k: np.array(v, dtype=np.float64).reshape(who.size, -1) for k, v in blocks.items()}


@dataclass(frozen=True)
class Scaler:
    mean: FloatArray
    sd: FloatArray

    @classmethod
    def of(cls, x: FloatArray) -> Scaler:
        seen = np.where(np.isnan(x).all(0), 0.0, 1.0)
        filled = np.where(seen, x, 0.0)
        return cls(np.nanmean(filled, axis=0), np.maximum(np.nanstd(filled, axis=0), 1e-9))

    def __call__(self, x: FloatArray) -> FloatArray:
        """Standardised columns, zero where missing, then one missing flag."""
        z = np.clip((x - self.mean) / self.sd, -4, 4)
        gone = np.isnan(x).mean(1, keepdims=True)
        return np.hstack([np.where(np.isnan(z), 0.0, z), gone])


def prospect_design(d: Inputs, cohorts: Mapping[int, IntArray], season: int, arm: str) -> dict[int, FloatArray]:  # noqa: E501  # fmt: skip
    """Standardised inputs of every cohort up to ``season``, scaled on earlier cohorts only."""
    names = ROOKIE_ARMS[1 : ROOKIE_ARMS.index(arm) + 1]
    raw = {s: prospect_inputs(d, w, s) for s, w in cohorts.items() if s <= season}
    out = {s: [np.ones((cohorts[s].size, 1))] for s in raw}
    for name in names:
        scale = Scaler.of(np.vstack([raw[s][name] for s in raw if s < season]))
        for s in raw:
            out[s].append(scale(raw[s][name]))
    return {s: np.hstack(v) for s, v in out.items()}


def ridge(x: FloatArray, y: FloatArray, w: FloatArray, strength: float) -> FloatArray:
    penalty = strength * np.eye(x.shape[1])
    penalty[0, 0] = 1e-9
    return np.asarray(np.linalg.solve(x.T @ (x * w[:, None]) + penalty * w.mean(), x.T @ (w * y)))


def rookie_forecast(d: Inputs, r: Rates, cohorts: Mapping[int, IntArray], season: int, arm: str) -> FloatArray:  # noqa: E501  # fmt: skip
    """First-season rates. The ridge strength is chosen on the latest earlier cohort."""
    earlier = [s for s in cohorts if s < season]
    x = prospect_design(d, cohorts, season, arm)
    trial_x = prospect_design(d, cohorts, earlier[-1], arm)  # scaled without the trial cohort

    def targets(s: int) -> tuple[FloatArray, FloatArray]:
        who = cohorts[s]
        return r.rate(s)[who] - r.league[s - 1 - r.first], np.minimum(r.below[s - r.first][who], CAP)  # noqa: E501  # fmt: skip

    def fitted(x: Mapping[int, FloatArray], train: Sequence[int], at: int, k: int, strength: float) -> FloatArray:  # noqa: E501  # fmt: skip
        y = np.concatenate([targets(s)[0][:, k] for s in train])
        w = np.concatenate([targets(s)[1][:, k] for s in train])
        return np.asarray(x[at] @ ridge(np.vstack([x[s] for s in train]), y, w, strength))

    out = np.zeros((cohorts[season].size, len(STATS)))
    y, w = targets(earlier[-1])
    for k in range(len(STATS)):
        trial = {v: float(w[:, k] @ (fitted(trial_x, earlier[:-1], earlier[-1], k, v) - y[:, k]) ** 2) for v in RIDGES}  # noqa: E501  # fmt: skip
        out[:, k] = fitted(x, earlier, season, k, min(trial, key=lambda v: trial[v]))
    return np.asarray(out + r.league[season - 1 - r.first])


def rookie_report(d: Inputs, r: Rates) -> dict[str, Any]:
    first = debuts(r)
    cohorts = {s: np.flatnonzero(first == s) for s in range(FIRST_COHORT, LAST_SEASON + 1)}
    cells = {}
    for s in (*DEV, *STRESS):
        who = cohorts[s]
        weight = np.minimum(r.below[s - r.first][who], CAP)
        cells[s] = (who, {a: weight * (r.rate(s)[who] - rookie_forecast(d, r, cohorts, s, a)) ** 2 for a in ROOKIE_ARMS})  # noqa: E501  # fmt: skip
    chosen, steps = _choose(ROOKIE_ARMS, [cells[s] for s in DEV])
    out: dict[str, Any] = {
        "chosen": chosen, "development_steps": steps, "periods": {},
        "cohorts": {str(s): {"players": int(w.size), "drafted": sum(int(p) in d.draft for p in w),
                             "combine": sum(int(p) in d.combine for p in w),
                             "college": sum(int(p) in d.college for p in w),
                             "gleague": sum((int(p), s - 1) in d.gleague for p in w)}
                    for s, w in cohorts.items()},
    }  # fmt: skip
    for label, years in (("dev", DEV), ("stress", STRESS)):
        part = [cells[s] for s in years]
        out["periods"][label] = {
            "loss": {a: float(ratio(part, a, "cohort").mean()) for a in ROOKIE_ARMS},
            "steps": {a: ratios(part, a, b, "cohort") for a, b in zip(ROOKIE_ARMS[1:], ROOKIE_ARMS[:-1], strict=True)},  # noqa: E501
            "chosen_minus_cohort": ratios(part, chosen, "cohort", "cohort"),
            "rmse_ratio": dict(zip(STATS, ratio(part, chosen, "cohort").tolist(), strict=True)),
        }  # fmt: skip
    return out
