"""Partial-game and live margin, total and win forecasts (#796).

Rules: docs/research/m12-live-protocol.md. Every coefficient and spread is refit weekly on games
finished before the week's first game day. No market input.
"""

from __future__ import annotations

import argparse
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray
from scipy.stats import norm  # type: ignore[import-untyped]

from bil.evaluation.m12_live_states import BONUS, BONUS_LATE, BONUS_OVERTIME, STATE
from bil.evaluation.m12_totals import mean_difference
from bil.evaluation.sub13_baseline import DEV, STRESS
from bil.evaluation.sub13_development import digest, write

FloatArray = NDArray[np.float64]
Mask = NDArray[np.bool_]
Table = dict[str, NDArray[Any]]

MIN_GAMES = 400
GAME = 2880.0
CLUTCH_SECONDS, CLUTCH_MARGIN = 300.0, 5.0
EDGES = np.array([0.0, 10, 24, 45, 75, 120, 180, 300, 480, 720, 1080, 1440, 2160, 2881])
PENALTY = 1e-3  # keeps the solve stable; inputs are scaled to about one
CLUTCH_PENALTY = 200.0  # clutch states pulling the clutch coefficients off the shared ones
PERIOD_ARMS = ("scaled", "starters", "script", "actual_starters")
LIVE_ARMS = ("clock_score", "pregame", "possession", "lineup", "clutch")
PERIODS = {"dev": DEV, "gold": (2023, 2024), "silver": (2025,), "stress": STRESS}


@dataclass(frozen=True)
class Games:
    season: NDArray[np.int64]
    week: NDArray[np.int64]
    day: NDArray[np.int64]
    known: NDArray[np.int64]
    margin: FloatArray  # pregame forecasts
    total: FloatArray
    quarters: FloatArray  # games x (four quarters, overtime) x (home, away)
    plan: FloatArray

    @classmethod
    def load(cls, t: Table) -> Games:
        g = t["game"]
        if (np.diff(g[:, 2]) < 0).any():
            raise ValueError("games are out of date order")
        whole = [g[:, i].astype(np.int64) for i in (1, 3, 2, 4)]
        return cls(whole[0], whole[1], whole[2], whole[3], g[:, 5], g[:, 6], t["quarters"], t["plan"])  # noqa: E501  # fmt: skip

    @property
    def final(self) -> tuple[FloatArray, FloatArray]:
        points = self.quarters.sum(1)
        return points[:, 0] - points[:, 1], points.sum(1)

    def weeks(self) -> list[tuple[NDArray[np.int64], int]]:
        """Each season-week's games with its first game day."""
        key = self.season * 10**7 + self.week
        parts = np.split(np.arange(key.size), np.flatnonzero(np.diff(key)) + 1)
        return [(p, int(self.day[p[0]])) for p in parts]


# --- part 1: first quarter and first half -------------------------------------------------------


def period_inputs(g: Games, half: bool, total: bool) -> dict[str, FloatArray]:
    """Columns per arm. Ratings are per 100 possessions relative to the full rotation."""
    sign = np.array([1.0, -1.0]) if total else np.array([1.0, 1.0])
    line = g.plan @ sign  # games x side x plan
    base = (g.total if total else g.margin)[:, None]
    part = 2 if half else 1

    def edge(which: int) -> FloatArray:
        gap = line[:, :, which] - line[:, :, 0]
        return np.asarray(gap.sum(1) if total else gap[:, 0] - gap[:, 1])[:, None]

    likely, actual, script = edge(1), edge(2), edge(2 + part)
    return {
        "scaled": base, "starters": np.hstack([base, likely]),
        "script": np.hstack([base, likely, script]), "actual_starters": np.hstack([base, actual]),
    }  # fmt: skip


def weekly_least_squares(g: Games, x: FloatArray, y: FloatArray) -> FloatArray:
    out = np.full(y.size, np.nan)
    for idx, first in g.weeks():
        past = g.known < first
        if int(past.sum()) >= MIN_GAMES:
            a = x[past]
            beta = np.linalg.solve(a.T @ a + PENALTY * np.eye(x.shape[1]), a.T @ y[past])
            out[idx] = x[idx] @ beta
    return out


def rmse(e: FloatArray) -> float:
    return float(np.sqrt(np.mean(e**2)))


def rmse_gap(y: FloatArray, a: FloatArray, b: FloatArray, week: NDArray[np.int64]) -> dict[str, Any]:  # noqa: E501  # fmt: skip
    """RMSE(a) - RMSE(b) with a week-clustered interval."""
    _, at = np.unique(week, return_inverse=True)
    n, sa, sb = np.bincount(at), np.bincount(at, (y - a) ** 2), np.bincount(at, (y - b) ** 2)
    pick = np.random.default_rng(535).integers(0, n.size, (10000, n.size))
    size = n[pick].sum(1)
    draws = np.sqrt(sa[pick].sum(1) / size) - np.sqrt(sb[pick].sum(1) / size)
    return {"delta": rmse(y - a) - rmse(y - b), "ci95": np.quantile(draws, [0.025, 0.975]).tolist()}


def part_one(g: Games) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name, stop in (("first_quarter", 1), ("first_half", 2)):
        points = g.quarters[:, :stop].sum(1)
        for kind, y in (("margin", points[:, 0] - points[:, 1]), ("total", points.sum(1))):
            x = period_inputs(g, stop == 2, kind == "total")
            p = {arm: weekly_least_squares(g, x[arm], y) for arm in PERIOD_ARMS}
            ready = np.isfinite(p["scaled"])
            at = {k: ready & np.isin(g.season, v) for k, v in PERIODS.items()}
            chosen = "scaled"
            steps: dict[str, Any] = {}
            for arm in ("starters", "script"):
                d = at["dev"]
                steps[arm] = {"against": chosen, **rmse_gap(y[d], p[arm][d], p[chosen][d], g.week[d])}  # noqa: E501  # fmt: skip
                if steps[arm]["ci95"][1] < 0:
                    chosen = arm
            out[f"{name}_{kind}"] = {
                "chosen": chosen, "development_steps": steps,
                "periods": {
                    k: {
                        "games": int(m.sum()), "sd": float(y[m].std()),
                        "rmse": {a: rmse(y[m] - p[a][m]) for a in PERIOD_ARMS},
                        "bias": {a: float((p[a][m] - y[m]).mean()) for a in PERIOD_ARMS},
                        "minus_scaled": {a: rmse_gap(y[m], p[a][m], p["scaled"][m], g.week[m])
                                         for a in PERIOD_ARMS[1:]},
                    }
                    for k, m in at.items()
                },
            }  # fmt: skip
    return out


def lead_reversion(g: Games) -> dict[str, Any]:
    """How much of an unexpected lead the next quarter gives back (seasons in ``DEV``)."""
    at = np.isin(g.season, DEV)
    q = g.quarters[at, :4, 0] - g.quarters[at, :4, 1]
    expected = g.margin[at][:, None] / 4
    out: dict[str, Any] = {}
    for k in range(1, 4):
        lead = q[:, :k].sum(1) - k * expected[:, 0]
        nxt = q[:, k] - expected[:, 0]
        beta = float(lead @ nxt / (lead @ lead))
        error = nxt - beta * lead
        se = float(np.sqrt((lead**2 * error**2).sum()) / (lead @ lead))
        out[f"quarter_{k + 1}"] = {"kept_back": -beta, "standard_error": se}
    return out


# --- part 3: live forecasts ---------------------------------------------------------------------


def columns(t: Table, g: Games) -> dict[str, FloatArray]:
    """Named live inputs. Time left is a share of regulation, so a full game is one."""
    s = {n: t["state"][:, i] for i, n in enumerate(STATE)}
    at = s["game"].astype(np.int64)
    left = s["left"] / GAME
    done = 1.0 - np.minimum(left, 1.0)
    length = np.where(s["period"] <= 4, 720.0, 300.0)
    quarter = (s["left"] - 720.0 * np.maximum(4 - s["period"], 0)) / length
    m, total = s["margin"] / 10, s["total"] / 100

    def shoots(fouls: FloatArray, late: FloatArray) -> FloatArray:
        limit = np.where(s["period"] <= 4, BONUS, BONUS_OVERTIME)
        return np.asarray(((fouls >= limit) | (late >= BONUS_LATE)).astype(np.float64))

    bonus_home = shoots(s["away_fouls"], s["away_late_fouls"])
    bonus_away = shoots(s["home_fouls"], s["home_late_fouls"])
    r = t["rating"].astype(np.float64)
    full = g.plan[at][:, :, 0]  # states x side x (offence, defence)
    five = np.stack([r[:, :5].sum(1), r[:, 5:].sum(1)], axis=1) - full
    net, pace = five.sum(2), five[:, :, 0] - five[:, :, 1]
    stay = np.minimum(s["left"], 300.0) / 300.0
    limit = np.where(s["period"] <= 3, s["period"] + 1, 5)[:, None]
    # Rating the team would lose if a player in foul trouble sat, above a -1 substitute.
    risk = (t["fouls"] >= limit) * np.maximum(r.sum(2) + 1.0, 0.0)
    trouble = (risk[:, 5:].sum(1) - risk[:, :5].sum(1)) / 5
    late = np.exp(-s["left"] / 120.0)
    close = np.exp(-np.abs(s["margin"]) / 4)
    pre, pre_total = g.margin[at] / 10, g.total[at] / 200
    return {
        "time": left, "time2": left**2, "m_time": m * left, "m_time2": m * left**2,
        "m_late": m * late, "m3_late": np.clip(m, -1, 1) ** 3 * late,
        "pre_time": pre * left, "pre_time2": pre * left**2,
        "ball": s["home_ball"], "ball_time": s["home_ball"] * left, "ball_late": s["home_ball"] * late,  # noqa: E501
        "bonus": (bonus_home - bonus_away) * quarter,
        "net": (net[:, 0] - net[:, 1]) / 10 * stay, "net_time": (net[:, 0] - net[:, 1]) / 10 * left,
        "trouble": trouble * left,
        "total_time": total * left, "total_time2": total * left**2,
        "close_late": close * late, "close": close * done, "pre_total": pre_total * left,
        "pre_total2": pre_total * left**2, "both_bonus": (bonus_home + bonus_away) * quarter,
        "pace": pace.sum(1) / 10 * stay, "late": late,
    }  # fmt: skip


_CLOCK = ("time", "m_time", "m_time2", "m_late", "m3_late")
_PRE = (*_CLOCK, "pre_time", "pre_time2")
_BALL = (*_PRE, "ball", "ball_time", "ball_late", "bonus")
_LINE = (*_BALL, "net", "net_time", "trouble")
MARGIN_INPUTS = {"clock_score": _CLOCK, "pregame": _PRE, "possession": _BALL, "lineup": _LINE}  # noqa: E501  # fmt: skip
_TCLOCK = ("time", "time2", "total_time", "total_time2", "close", "close_late", "late")
_TPRE = (*_TCLOCK, "pre_total", "pre_total2")
_TBALL = (*_TPRE, "both_bonus")
_TLINE = (*_TBALL, "pace")
TOTAL_INPUTS = {"clock_score": _TCLOCK, "pregame": _TPRE, "possession": _TBALL, "lineup": _TLINE}  # noqa: E501  # fmt: skip


def in_clutch(t: Table) -> Mask:
    s = {n: t["state"][:, i] for i, n in enumerate(STATE)}
    return np.asarray(
        (s["period"] >= 4) & (s["left"] <= CLUTCH_SECONDS) & (np.abs(s["margin"]) <= CLUTCH_MARGIN)
    )


@dataclass(frozen=True)
class Live:
    mean: FloatArray  # expected change from now to the final
    sd: FloatArray
    beta: FloatArray  # per game: shared coefficients, NaN before the first fit
    spread: FloatArray  # per game: variance by time bin


def weekly_live(g: Games, game: NDArray[np.int64], left: FloatArray, x: FloatArray, y: FloatArray, regime: Mask | None) -> Live:  # noqa: E501  # fmt: skip
    """Weighted least squares and a spread per time bin, both from earlier games only.

    With ``regime``, those states get their own coefficients, pulled toward the shared ones, and
    their own spread.
    """
    size, p = x.shape
    groups = np.digitize(left, EDGES) - 1
    bins = EDGES.size - 1
    if regime is not None:
        groups = np.where(regime, groups + bins, groups)
    cells = 2 * bins
    weight = 1.0 / (left / GAME + 0.01)
    begin = np.searchsorted(game, np.arange(g.season.size + 1))
    order = np.argsort(g.known, kind="stable")
    gram, moment = np.zeros((cells, p, p)), np.zeros((cells, p))
    square, weights, count = np.zeros(cells), np.zeros(cells), np.zeros(cells)
    mean, sd = np.full(size, np.nan), np.full(size, np.nan)
    kept, spreads = np.full((g.season.size, p), np.nan), np.full((g.season.size, bins), np.nan)
    used = 0
    for idx, first in g.weeks():
        while used < order.size and g.known[order[used]] < first:
            rows = slice(begin[order[used]], begin[order[used] + 1])
            for c in np.unique(groups[rows]):
                at = np.flatnonzero(groups[rows] == c) + rows.start
                a = x[at] * weight[at, None]
                gram[c] += a.T @ x[at]
                moment[c] += a.T @ y[at]
                square[c] += weight[at] @ y[at] ** 2
                weights[c] += weight[at].sum()
                count[c] += at.size
            used += 1
        if used < MIN_GAMES:
            continue
        shared = np.linalg.solve(gram.sum(0) + PENALTY * np.eye(p), moment.sum(0))
        betas = [shared, shared]
        if regime is not None:
            own_gram, own_moment = gram[bins:].sum(0), moment[bins:].sum(0)
            betas[1] = np.linalg.solve(
                own_gram + CLUTCH_PENALTY * np.eye(p), own_moment + CLUTCH_PENALTY * shared
            )
        spread = np.zeros(cells)
        for c in range(cells):
            b = betas[c // bins]
            if count[c] >= 200:
                spread[c] = (square[c] - 2 * b @ moment[c] + b @ gram[c] @ b) / weights[c]
        spread[bins:] = np.where(spread[bins:] > 0, spread[bins:], spread[:bins])
        kept[idx], spreads[idx] = shared, spread[:bins]
        for i in idx:
            rows = slice(begin[i], begin[i + 1])
            own = groups[rows] >= bins
            mean[rows] = np.where(own, x[rows] @ betas[1], x[rows] @ betas[0])
            sd[rows] = np.sqrt(np.maximum(spread[groups[rows]], 0.25))
    return Live(mean, sd, kept, spreads)


def minute_marks(game: NDArray[np.int64], left: FloatArray, period: FloatArray) -> Mask:
    """The first state at or after each minute of regulation."""
    minute = np.floor((GAME - left) / 60.0)
    new = np.r_[True, (np.diff(game) != 0) | (np.diff(minute) > 0)]
    return np.asarray(new & (period <= 4))


def log_loss(won: FloatArray, p: FloatArray) -> FloatArray:
    p = np.clip(p, 1e-4, 1 - 1e-4)
    return np.asarray(-(won * np.log(p) + (1 - won) * np.log(1 - p)))


def reliability(won: FloatArray, p: FloatArray) -> list[list[float]]:
    which = np.minimum((p * 10).astype(int), 9)
    return [
        [float(p[which == b].mean()), float(won[which == b].mean()), int((which == b).sum())]
        for b in range(10)
        if (which == b).any()
    ]


def part_three(t: Table, g: Games) -> tuple[dict[str, Any], dict[str, Live]]:
    s = {n: t["state"][:, i] for i, n in enumerate(STATE)}
    game, left = s["game"].astype(np.int64), s["left"]
    c = columns(t, g)
    final_margin, final_total = (v[game] for v in g.final)
    clutch = in_clutch(t)
    margins: dict[str, Live] = {}
    totals: dict[str, Live] = {}
    chance: dict[str, FloatArray] = {}

    def fit(arm: str, inputs: str, regime: Mask | None) -> None:
        x = np.column_stack([c[n] for n in MARGIN_INPUTS[inputs]])
        z = np.column_stack([c[n] for n in TOTAL_INPUTS[inputs]])
        margins[arm] = weekly_live(g, game, left, x, final_margin - s["margin"], regime)
        totals[arm] = weekly_live(g, game, left, z, final_total - s["total"], regime)
        v = margins[arm]
        chance[arm] = np.asarray(norm.cdf((s["margin"] + v.mean) / v.sd))

    for arm in LIVE_ARMS[:-1]:
        fit(arm, arm, None)
    won = (final_margin > 0).astype(np.float64)
    ready = np.isfinite(margins["clock_score"].mean)
    marks = minute_marks(game, left, s["period"]) & ready
    season, week = g.season[game], g.week[game]
    quarter = np.where(s["period"] <= 4, s["period"], 5)
    scenes = {
        "all": marks, **{f"quarter_{q}": marks & (quarter == q) for q in range(1, 5)},
        "last_two_minutes": marks & (left <= 120), "clutch": clutch & ready,
        "overtime": ready & (quarter == 5),
    }  # fmt: skip

    def compare(a: str, b: str, at: Mask) -> dict[str, Any]:
        return mean_difference(log_loss(won[at], chance[a][at]) - log_loss(won[at], chance[b][at]), week[at])  # noqa: E501  # fmt: skip

    dev = np.isin(season, DEV)
    chosen = "clock_score"
    steps: dict[str, Any] = {}
    for arm in LIVE_ARMS[1:]:
        scene = marks
        if arm == "clutch":  # the selected inputs, with clutch states fitted separately
            fit(arm, chosen, clutch)
            scene = clutch & ready
        steps[arm] = {"against": chosen, **compare(arm, chosen, scene & dev)}
        if steps[arm]["ci95"][1] < 0:
            chosen = arm
    report: dict[str, Any] = {"chosen": chosen, "development_steps": steps, "periods": {}}
    for label, years in PERIODS.items():
        cell: dict[str, Any] = {}
        for place, where in scenes.items():
            at = where & np.isin(season, years)
            arms = {}
            for a in LIVE_ARMS:
                p = chance[a][at]
                em = final_margin[at] - s["margin"][at] - margins[a].mean[at]
                et = final_total[at] - s["total"][at] - totals[a].mean[at]
                arms[a] = {
                    "log_loss": float(log_loss(won[at], p).mean()),
                    "brier": float(np.mean((p - won[at]) ** 2)),
                    "margin_rmse": rmse(em), "total_rmse": rmse(et),
                    "margin_80": float(np.mean(np.abs(em) <= 1.2816 * margins[a].sd[at])),
                    "total_80": float(np.mean(np.abs(et) <= 1.2816 * totals[a].sd[at])),
                }  # fmt: skip
            cell[place] = {
                "states": int(at.sum()), "arms": arms,
                "log_loss_steps": {a: compare(a, b, at) for a, b in
                                   zip(LIVE_ARMS[1:], (*LIVE_ARMS[:-2], steps["clutch"]["against"]),
                                       strict=True)},
                "chosen_minus_clock": compare(chosen, "clock_score", at),
                "total_chosen_minus_clock": rmse_gap(
                    final_total[at] - s["total"][at], totals[chosen].mean[at],
                    totals["clock_score"].mean[at], week[at]),
                "margin_chosen_minus_clock": rmse_gap(
                    final_margin[at] - s["margin"][at], margins[chosen].mean[at],
                    margins["clock_score"].mean[at], week[at]),
                "reliability": reliability(won[at], chance[chosen][at]),
            }  # fmt: skip
        report["periods"][label] = cell
    return report, {"margin": margins[chosen], "total": totals[chosen]}


def run(states: Path, output: Path) -> dict[str, Any]:
    if output.exists():
        raise FileExistsError(output)
    with np.load(states, allow_pickle=False) as saved:
        t = {k: saved[k] for k in saved.files}
    if t["state_fields"].tolist() != list(STATE):
        raise ValueError("states were written with other fields")
    g = Games.load(t)
    live, forecasts = part_three(t, g)
    record = {
        "issue": 796, "tier": "retrospective_exposed", "prospective_claim": False,
        "promoted": False, "market_input": False, "states_sha256": digest(states),
        "games": int(g.season.size), "missing_games": t["missing"].tolist(),
        "partial": part_one(g), "lead_reversion": lead_reversion(g), "live": live,
    }  # fmt: skip
    output.mkdir(parents=True)
    kept: dict[str, Any] = {
        "margin_mean": forecasts["margin"].mean.astype(np.float32),
        "margin_sd": forecasts["margin"].sd.astype(np.float32),
        "total_mean": forecasts["total"].mean.astype(np.float32),
        "total_sd": forecasts["total"].sd.astype(np.float32),
    }
    np.savez_compressed(output / "live.npz", **kept)
    record["live_sha256"] = digest(output / "live.npz")
    write(output / "results.json", record)
    return record


def show(r: Mapping[str, Any]) -> None:
    for k, v in r["partial"].items():
        print(k, "->", v["chosen"], v["development_steps"])
        for p in ("dev", "stress"):
            c = v["periods"][p]
            print("  ", p, c["games"], round(c["sd"], 3), {a: round(x, 3) for a, x in c["rmse"].items()}, {a: [round(x["delta"], 3), *np.round(x["ci95"], 3)] for a, x in c["minus_scaled"].items()})  # noqa: E501  # fmt: skip
    print(r["lead_reversion"])
    live = r["live"]
    print("live ->", live["chosen"], live["development_steps"])
    for p in ("dev", "stress"):
        for scene, c in live["periods"][p].items():
            print("  ", p, scene, c["states"])
            for a, x in c["arms"].items():
                print("      ", a, {n: round(z, 4) for n, z in x.items()})


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("states", "output"):
        parser.add_argument(f"--{flag}", type=Path, required=True)
    a = parser.parse_args(argv)
    show(run(a.states, a.output))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
