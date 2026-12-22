"""Missed games before the injury report, and games played in a season (#793, part 4).

Protocol: docs/research/m12-horizons-protocol.md.
"""

from __future__ import annotations

from bisect import bisect_left
from collections import defaultdict, deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bil.evaluation.m12_horizon_inputs import Inputs
from bil.evaluation.m12_skill_horizons import Rates, age_curve, clustered
from bil.evaluation.m12_totals import mean_difference
from bil.evaluation.sub13_baseline import DEV, STRESS

FloatArray = NDArray[np.float64]
IntArray = NDArray[np.int64]
MISS_ARMS = ("recent", "workload", "player", "report")
LAST, SEEN, USUAL = 10, 5, 15.0
REPORT_DAYS = 5
FIRST_REPORT_SEASON = 2021
GAMES_ARMS = ("last", "history", "aged")
PENALTY = 1.0


@dataclass(frozen=True)
class Risk:
    x: dict[str, FloatArray]  # columns added by each arm
    missed: FloatArray
    rest: NDArray[np.bool_]  # listed as rest or injury management for this game
    season: IntArray
    day: IntArray
    cluster: IntArray  # team-week
    player: IntArray


def risk_rows(d: Inputs) -> Risk:
    """One row per regular player per team game. Inputs stop at the end of the previous day."""
    reports: dict[int, list[tuple[int, int, str, str]]] = defaultdict(list)
    listed_rest: set[tuple[int, int]] = set()
    for player, day, game, status, severity, published in d.reports:
        reports[player].append((published, day, status, severity))
        if severity == "rest_load_mgmt" and game:
            listed_rest.add((player, game))
    schedule: dict[tuple[int, int], list[tuple[int, int, dict[int, tuple[str, float]]]]] = {}
    for season, day, game, team, player, status, minutes, kind in d.appearances:
        if kind != "regular" or player < 0:
            continue
        games = schedule.setdefault((season, team), [])
        if not games or games[-1][1] != game:
            games.append((day, game, {}))
        games[-1][2][player] = (status, minutes)
    past: dict[int, dict[int, list[int]]] = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    for (season, _), games in schedule.items():
        for _, _, who in games:
            for p, (status, _) in who.items():
                cell = past[p][season]
                cell[0] += status != "played"
                cell[1] += 1
    first_day = {s: min(g[0][0] for (y, _), g in schedule.items() if y == s) for s, _ in schedule}
    recent, workload, person, report = [], [], [], []
    target, rest, info = [], [], []
    for (season, team), games in schedule.items():
        log: dict[int, deque[tuple[int, float]]] = defaultdict(lambda: deque(maxlen=LAST))
        for at, (day, game, who) in enumerate(games):
            days = [g[0] for g in games[max(at - 4, 0) : at]]
            gap = min(day - days[-1], 7) if days else 7
            in_four = sum(day - x <= 3 for x in days)
            for p, (status, minutes) in who.items():
                line = log[p]
                played = [m for _, m in line if m > 0]
                if len(line) == LAST and len(played) >= SEEN and np.mean(played) >= USUAL:
                    usual = float(np.mean(played))
                    absent = [m == 0 for _, m in line]
                    last_day, last_minutes = line[-1]
                    streak = next((i for i, m in enumerate(reversed(absent)) if not m), LAST)
                    recent.append([np.mean(absent), float(absent[-1]), float(streak >= 3)])
                    b2b = float(gap == 1)
                    workload.append([
                        b2b, float(gap == 2), float(gap >= 4), float(in_four >= 2),
                        max(last_minutes - usual, 0) / 10, b2b * max(last_minutes - usual, 0) / 10,
                        sum(m for x, m in line if day - x <= 7) / 100, b2b * float(absent[-1]),
                    ])  # fmt: skip
                    before = [past[p][s] for s in (season - 1, season - 2) if s in past[p]]
                    share = (sum(c[0] for c in before) + 3) / (sum(c[1] for c in before) + 20)
                    curve = age_curve(d.birth[p : p + 1], season)[0]
                    phase = (day - first_day[season]) / 170
                    person.append([usual / 10, share, *curve, b2b * curve[2], b2b * usual / 10, b2b * share, phase, max(phase - 0.75, 0)])  # noqa: E501  # fmt: skip
                    report.append(_report(reports.get(p, []), day))
                    target.append(float(status != "played"))
                    rest.append((p, game) in listed_rest)
                    monday = day - (day - 1) % 7
                    info.append((season, day, monday * 100 + team % 100, p))
                line.append((day, minutes if status == "played" else 0.0))
    order = np.argsort([i[1] for i in info], kind="stable")
    meta = np.array(info, dtype=np.int64)[order]
    x = {a: np.array(v, dtype=np.float64)[order] for a, v in zip(MISS_ARMS, (recent, workload, person, report), strict=True)}  # noqa: E501  # fmt: skip
    return Risk(x, np.array(target)[order], np.array(rest)[order], meta[:, 0], meta[:, 1], meta[:, 2], meta[:, 3])  # noqa: E501  # fmt: skip


def _report(rows: Sequence[tuple[int, int, str, str]], day: int) -> list[float]:
    """Last status published before this game's day about an earlier game. No row about this one."""
    for published, about, status, severity in reversed(rows[: bisect_left(rows, (day,))]):
        if about >= day:
            continue
        if day - about > REPORT_DAYS or day - published > REPORT_DAYS:
            break
        return [
            1.0, float(status in ("out", "doubtful")), float(status == "questionable"),
            float(status in ("probable", "available")), float(severity == "rest_load_mgmt"),
            float(severity == "major_surgery_return"), float(severity == "illness"),
        ]  # fmt: skip
    return [0.0] * 7


def logistic(x: FloatArray, y: FloatArray, start: FloatArray | None = None) -> FloatArray:
    beta: FloatArray = np.zeros(x.shape[1]) if start is None else start.copy()
    ridge = PENALTY * np.eye(x.shape[1])
    ridge[0, 0] = 1e-6
    for _ in range(25):
        p = 1 / (1 + np.exp(-np.clip(x @ beta, -30, 30)))
        step = np.linalg.solve(x.T @ (x * (p * (1 - p))[:, None]) + ridge, x.T @ (y - p) - ridge @ beta)  # noqa: E501  # fmt: skip
        beta += step
        if np.abs(step).max() < 1e-7:
            break
    return np.asarray(beta)


def monthly(r: Risk, arm: str, seasons: Sequence[int]) -> FloatArray:
    """Probability of missing each game, refit at each month's start on earlier days."""
    names = MISS_ARMS[: MISS_ARMS.index(arm) + 1]
    x = np.column_stack([np.ones(r.missed.size), *(r.x[n] for n in names)])
    out = np.full(r.missed.size, np.nan)
    month = np.array([date.fromordinal(int(v)).year * 12 + date.fromordinal(int(v)).month for v in r.day])  # noqa: E501  # fmt: skip
    beta = None
    for m in np.unique(month[np.isin(r.season, seasons)]):
        now = np.flatnonzero((month == m) & np.isin(r.season, seasons))
        first = r.day[month == m].min()
        train = r.day < first
        if arm == "report":  # reports start in 2021-22, so the earlier part of the fit is fixed
            offset = _shared(r, names, x, train, beta)
            beta = offset
        else:
            beta = logistic(x[train], r.missed[train], beta)
        out[now] = 1 / (1 + np.exp(-(x[now] @ beta)))
    return out


def _shared(r: Risk, names: Sequence[str], x: FloatArray, train: NDArray[np.bool_], start: FloatArray | None) -> FloatArray:  # noqa: E501  # fmt: skip
    """With reports: only seasons that have them, once 5,000 rows are known; else no report."""
    recent = train & (r.season >= FIRST_REPORT_SEASON)
    if recent.sum() >= 5000:
        return logistic(x[recent], r.missed[recent], start)
    width = 1 + sum(r.x[n].shape[1] for n in names[:-1])
    beta = logistic(x[train][:, :width], r.missed[train])
    return np.asarray(np.r_[beta, np.zeros(x.shape[1] - width)])


def entropy(y: FloatArray, p: FloatArray) -> FloatArray:
    p = np.clip(p, 1e-6, 1 - 1e-6)
    return np.asarray(-(y * np.log(p) + (1 - y) * np.log(1 - p)))


def risk_report(d: Inputs) -> dict[str, Any]:
    r = risk_rows(d)
    p = {a: monthly(r, a, (*DEV, *STRESS)) for a in MISS_ARMS}
    e = {a: entropy(r.missed, p[a]) for a in MISS_ARMS}
    back = r.x["workload"][:, 0] > 0

    def gap(a: str, b: str, at: NDArray[np.bool_]) -> dict[str, Any]:
        return mean_difference(e[a][at] - e[b][at], r.cluster[at])

    dev = np.isin(r.season, DEV)
    chosen, steps = "recent", {}
    for a in MISS_ARMS[1:]:
        steps[a] = {"against": chosen, **gap(a, chosen, dev)}
        if steps[a]["ci95"][1] < 0:
            chosen = a
    out: dict[str, Any] = {"chosen": chosen, "development_steps": steps, "periods": {}}
    for label, years in (("dev", DEV), ("stress", STRESS)):
        at = np.isin(r.season, years)
        parts = np.array_split(np.argsort(p[chosen][at], kind="stable"), 10)
        available = at & (r.x["recent"][:, 1] == 0)
        out["periods"][label] = {
            "rows": int(at.sum()), "missed": float(r.missed[at].mean()),
            "log_loss": {a: float(e[a][at].mean()) for a in MISS_ARMS},
            "steps": {a: gap(a, b, at) for a, b in zip(MISS_ARMS[1:], MISS_ARMS[:-1], strict=True)},
            "reliability": [[float(p[chosen][at][i].mean()), float(r.missed[at][i].mean())] for i in parts],  # noqa: E501
            "played_last_game": {
                "rows": int(available.sum()), "missed": float(r.missed[available].mean()),
                "log_loss": {a: float(e[a][available].mean()) for a in MISS_ARMS},
                "chosen_minus_recent": gap(chosen, "recent", available),
                "back_to_back": [float(p[chosen][available & back].mean()), float(r.missed[available & back].mean())],  # noqa: E501
            },
            "listed_rest": {
                "absences": int((at & r.rest & (r.missed > 0)).sum()),
                "mean_probability": {a: float(p[a][at & r.rest & (r.missed > 0)].mean()) for a in MISS_ARMS},  # noqa: E501
                "on_back_to_backs": float(back[at & r.rest & (r.missed > 0)].mean()),
            },
        }  # fmt: skip
    return out


# --- games played in a season -------------------------------------------------------------------


@dataclass(frozen=True)
class Durability:
    share: FloatArray  # season x player, of team games
    games: FloatArray  # season x player
    length: FloatArray  # season: games on each team's schedule


def durability(d: Inputs, r: Rates) -> Durability:
    b = d.box
    n = d.ids.size
    use = ~b["playoff"] & (b["values"][:, 0] > 0)
    s = b["season"][use] - r.first
    games = np.zeros_like(r.minutes)
    np.add.at(games, (s, b["player"][use]), 1)
    length = np.zeros(games.shape[0])
    for k in range(length.size):
        at = s == k
        pair = np.unique(np.column_stack([b["team"][use][at], b["game"][use][at]]), axis=0)
        length[k] = np.median(np.unique(pair[:, 0], return_counts=True)[1])
    share = np.minimum(games / length[:, None], 1.0)
    return Durability(share.reshape(-1, n), np.minimum(games, length[:, None]), length)


def games_inputs(d: Inputs, r: Rates, u: Durability, season: int, arm: str) -> tuple[IntArray, FloatArray]:  # noqa: E501  # fmt: skip
    s = season - r.first
    who = np.flatnonzero(r.minutes[s - 1] >= 500)
    last = u.share[s - 1][who]
    columns = [np.ones(who.size), last]
    if arm != "last":
        weight, total = np.zeros(who.size), np.zeros(who.size)
        for back, w in ((1, 1.0), (2, 0.6), (3, 0.36)):
            if s - back < 0:
                continue
            seen = r.minutes[: s - back + 1][:, who].any(0)  # seasons after the debut
            weight += w * seen
            total += w * u.share[s - back][who]
        columns.append(total / weight)
    if arm == "aged":
        per = r.minutes[s - 1][who] / u.games[s - 1][who]
        curve = age_curve(d.birth[who], season)
        columns += [per / 10, *curve.T, curve[:, 2] ** 2]
    return who, np.column_stack(columns)


def beta_binomial(k: FloatArray, n: FloatArray, x: FloatArray) -> FloatArray:
    """Coefficients of the mean, then the log precision, by maximum likelihood."""
    from scipy.optimize import minimize  # type: ignore[import-untyped]
    from scipy.special import betaln, digamma  # type: ignore[import-untyped]

    def value(theta: FloatArray) -> tuple[float, FloatArray]:
        mean = 1 / (1 + np.exp(-np.clip(x @ theta[:-1], -12, 12)))
        size = np.exp(np.clip(theta[-1], -5, 8))
        a, b = mean * size, (1 - mean) * size
        ll = betaln(k + a, n - k + b) - betaln(a, b)
        common = digamma(a + b) - digamma(n + a + b)
        da = digamma(k + a) - digamma(a) + common
        db = digamma(n - k + b) - digamma(b) + common
        slope = (da - db) * size * mean * (1 - mean)
        grad = np.r_[x.T @ slope, np.sum(da * a + db * b)]
        penalty = 0.01 * float(theta[1:-1] @ theta[1:-1])
        return float(penalty - ll.sum()), np.r_[0, 0.02 * theta[1:-1], 0] - grad

    start = np.zeros(x.shape[1] + 1)
    start[-1] = 1.0
    return np.asarray(minimize(value, start, jac=True, method="L-BFGS-B").x)


def distribution(theta: FloatArray, x: FloatArray, n: int) -> FloatArray:
    """Probability of each number of games, player x 0..n."""
    from scipy.special import betaln, gammaln

    mean = 1 / (1 + np.exp(-np.clip(x @ theta[:-1], -12, 12)))[:, None]
    size = np.exp(theta[-1])
    k = np.arange(n + 1)
    choose = gammaln(n + 1) - gammaln(k + 1) - gammaln(n - k + 1)
    a, b = mean * size, (1 - mean) * size
    return np.asarray(np.exp(choose + betaln(k + a, n - k + b) - betaln(a, b)))


def games_report(d: Inputs, r: Rates) -> dict[str, Any]:
    u = durability(d, r)
    crps: dict[tuple[int, str], FloatArray] = {}
    inside: dict[tuple[int, str], FloatArray] = {}
    held: dict[tuple[int, str], FloatArray] = {}  # what whole-game ranges should cover
    middle: dict[tuple[int, str], FloatArray] = {}
    people: dict[int, IntArray] = {}
    for season in (*DEV, *STRESS):
        for arm in GAMES_ARMS:
            past = [(s, *games_inputs(d, r, u, s, arm)) for s in range(r.first + 3, season)]
            k = np.concatenate([u.games[s - r.first][who] for s, who, _ in past])
            n = np.concatenate([np.full(who.size, u.length[s - r.first]) for s, who, _ in past])
            theta = beta_binomial(k, n, np.vstack([x for _, _, x in past]))
            who, x = games_inputs(d, r, u, season, arm)
            size = int(u.length[season - r.first])
            cdf = np.cumsum(distribution(theta, x, size), axis=1)
            real = u.games[season - r.first][who]
            crps[season, arm] = np.sum((cdf - (np.arange(size + 1) >= real[:, None])) ** 2, axis=1)
            low, high = (np.argmax(cdf >= q, axis=1) for q in (0.1, 0.9))
            row = np.arange(who.size)
            held[season, arm] = cdf[row, high] - np.where(low > 0, cdf[row, low - 1], 0.0)
            inside[season, arm] = ((real >= low) & (real <= high)).astype(np.float64)
            middle[season, arm] = np.abs(np.argmax(cdf >= 0.5, axis=1) - real)
            people[season] = who

    def gap(a: str, b: str, years: Sequence[int]) -> dict[str, Any]:
        diff = np.concatenate([crps[s, a] - crps[s, b] for s in years])
        out = clustered(diff, np.concatenate([people[s] for s in years]))
        return {"delta": out["delta"] / diff.size, "ci95": [v / diff.size for v in out["ci95"]]}

    chosen, steps = "last", {}
    for a in GAMES_ARMS[1:]:
        steps[a] = {"against": chosen, **gap(a, chosen, DEV)}
        if steps[a]["ci95"][1] < 0:
            chosen = a

    def mean(cells: Mapping[tuple[int, str], FloatArray], a: str, years: Sequence[int]) -> float:
        return float(np.concatenate([cells[s, a] for s in years]).mean())

    return {
        "chosen": chosen, "development_steps": steps,
        "periods": {
            label: {
                "players": sum(people[s].size for s in years),
                "crps": {a: mean(crps, a, years) for a in GAMES_ARMS},
                "median_miss": {a: mean(middle, a, years) for a in GAMES_ARMS},
                "covered_80": {a: mean(inside, a, years) for a in GAMES_ARMS},
                "should_cover": {a: mean(held, a, years) for a in GAMES_ARMS},
                "chosen_minus_last": gap(chosen, "last", years),
            }
            for label, years in (("dev", DEV), ("stress", STRESS))
        },
    }  # fmt: skip
