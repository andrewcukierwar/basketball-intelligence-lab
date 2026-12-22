"""Learned correction to v10's projected minutes (#835).

Protocol: docs/research/m12-expected-minutes-protocol.md.
"""

from __future__ import annotations

import argparse
import bisect
import json
import pickle
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bil.evaluation import m12_early as early
from bil.evaluation import m12_frontier as fr
from bil.evaluation import m12_strength as st
from bil.evaluation import m12_strength_run as run
from bil.evaluation.m12_strength import CHOOSE, FloatArray
from bil.evaluation.sub13_baseline import STRESS
from bil.models.sub13_minutes import allocate
from bil.models.sub13_v6 import V6_AVAIL_FIRST_SEASON

FIRST_TEAM_GAMES = 600
STATUSES = ("available", "probable", "questionable", "doubtful", "out")
ARMS = ("linear", "trees")
TREES: dict[str, Any] = {
    "objective": "regression", "learning_rate": 0.05, "num_leaves": 15, "min_data_in_leaf": 200,
    "feature_fraction": 0.7, "bagging_fraction": 0.7, "bagging_freq": 1, "verbosity": -1,
    "deterministic": True, "force_row_wise": True, "num_threads": 3,
}  # fmt: skip
Key = tuple[int, str]


@dataclass(frozen=True)
class Rows:
    x: FloatArray
    actual: FloatArray
    day: NDArray[np.int64]
    known: NDArray[np.int64]
    team: NDArray[np.int64]  # index into ``keys``
    player: NDArray[np.int64]
    out: NDArray[np.bool_]
    keys: tuple[Key, ...]


def rows(shared: fr.Shared, reports: Mapping[int, Any], index: Any) -> Rows:
    """One row per projected player. Box scores stop the day before the game."""
    x, actual, day, known, team, player, out = [], [], [], [], [], [], []
    keys: list[Key] = []
    for g in shared.pool:
        if g.season < V6_AVAIL_FIRST_SEASON:
            continue
        for name in (g.home_team, g.away_team):
            base = shared.minutes[g.game_id, name]
            season = index.team_games.get((g.season, name), [])
            before = season[: bisect.bisect_left(season, (g.day, ""))]
            last_year = index.team_games.get((g.season - 1, name), [])
            past = [*last_year, *before][-10:]
            lines = [index.minutes.get((game, name), {}) for _, game in past]
            totals = [sum(v.values()) / 240 for v in lines]
            report = reports.get(g.game_id)
            now = report.team_statuses(name) if report else None
            old = reports.get(int(before[-1][1])) if before else None
            then = (old.team_statuses(name) if old else None) or {}
            ordinal = g.day.toordinal()
            gap = min(ordinal - before[-1][0].toordinal(), 7) if before else 7
            in_four = sum(ordinal - d.toordinal() <= 3 for d, _ in before)
            unsure = sum(m for p, m in base.items() if (now or {}).get(p) in STATUSES[1:4])
            order = sorted(base, key=lambda p: (-base[p], p))
            real = index.minutes.get((g.game_id_str, name), {})
            scale = 240 / sum(real.values()) if real else np.nan
            for rank, p in enumerate(order):
                if base[p] <= 0:
                    continue
                m = [v.get(p, 0.0) / t if t else 0.0 for v, t in zip(lines, totals, strict=True)]
                missed = [v == 0 for v in m]
                streak = next((i for i, v in enumerate(reversed(missed)) if not v), len(missed))
                played = index.player_days.get(p, [])
                i = bisect.bisect_left(played, g.day)
                since = min(ordinal - played[i - 1].toordinal(), 60) if i else 60
                status = (now or {}).get(p)
                x.append([
                    base[p], rank, m[-1] if m else 0.0, np.mean(m[-3:]) if m else 0.0,
                    np.mean(m) if m else 0.0, sum(missed), streak, since,
                    *(status == s for s in STATUSES), now is not None and status is None,
                    now is None, *(then.get(p) == s for s in STATUSES[1:]),
                    gap == 1, in_four, min(len(before), 82), unsure,
                ])  # fmt: skip
                actual.append(real.get(p, 0.0) * scale)
                day.append(ordinal)
                known.append(g.known_ord)
                team.append(len(keys))
                player.append(p)
                out.append(status == "out")
            keys.append((g.game_id, name))
    return Rows(np.array(x, dtype=np.float64), np.array(actual), np.array(day), np.array(known),
                np.array(team), np.array(player), np.array(out), tuple(keys))  # fmt: skip


def linear(x: FloatArray, y: FloatArray, now: FloatArray) -> FloatArray:
    def widen(v: FloatArray) -> FloatArray:
        return np.column_stack([v, v[:, 1:] * v[:, :1]])

    a, b = widen(x), widen(now)
    centre, spread = a.mean(0), a.std(0)
    spread[spread < 1e-9] = 1.0
    a, b = (a - centre) / spread, (b - centre) / spread
    beta = np.linalg.solve(a.T @ a + 100.0 * np.eye(a.shape[1]), a.T @ (y - y.mean()))
    return np.asarray(b @ beta + y.mean())


def trees(x: FloatArray, y: FloatArray, now: FloatArray) -> FloatArray:
    import lightgbm as lgb  # type: ignore[import-not-found,import-untyped,unused-ignore]

    data = lgb.Dataset(x, y, free_raw_data=False)
    made = [lgb.train({**TREES, "seed": s}, data, 200).predict(now) for s in range(3)]
    return np.asarray(np.mean(made, axis=0), dtype=np.float64)


LEARNERS = {"linear": linear, "trees": trees}


def corrected(r: Rows, base: Mapping[Key, Mapping[int, float]], arm: str) -> dict[Key, dict[int, float]]:  # noqa: E501  # fmt: skip
    """New minutes for every team-game, refitted monthly on games already finished."""
    guess = np.full(r.actual.size, np.nan)
    when = [date.fromordinal(int(d)) for d in r.day]
    month = np.array([d.year * 12 + d.month for d in when])
    for m in np.unique(month):
        now = month == m
        start = int(np.min(r.day[now]))
        train = (r.known < start) & np.isfinite(r.actual)
        if np.unique(r.team[train]).size >= FIRST_TEAM_GAMES:
            guess[now] = LEARNERS[arm](r.x[train], r.actual[train], r.x[now])
    guess[r.out] = 0.0
    made: dict[Key, dict[int, float]] = {k: dict(v) for k, v in base.items()}
    edges = np.flatnonzero(np.r_[True, r.team[1:] != r.team[:-1], True])
    for a, b in zip(edges[:-1], edges[1:], strict=True):
        if np.isnan(guess[a:b][~r.out[a:b]]).any():
            continue
        weights = {int(p): max(float(v), 0.0) for p, v in zip(r.player[a:b], guess[a:b], strict=True)}  # noqa: E501  # fmt: skip
        minutes = allocate(weights)
        if minutes is not None:
            made[r.keys[int(r.team[a])]] = minutes
    return made


def minute_error(r: Rows, minutes: Mapping[Key, Mapping[int, float]], season: Mapping[int, int]) -> dict[int, list[float]]:  # noqa: E501  # fmt: skip
    """Mean absolute and root mean square error over projected players, by season."""
    got = np.array([minutes[r.keys[t]].get(int(p), 0.0) for t, p in zip(r.team, r.player, strict=True)])  # noqa: E501  # fmt: skip
    year = np.array([season[r.keys[t][0]] for t in r.team])
    e = got - r.actual
    return {int(s): [float(np.abs(e[year == s]).mean()), float(np.sqrt(np.mean(e[year == s] ** 2)))] for s in np.unique(year)}  # noqa: E501  # fmt: skip


def forecast(lead: int, args: argparse.Namespace) -> None:
    kept: dict[str, Any] = {}
    shared = early.build_shared(lead, args.data, args.ratings, args.panel, kept)
    r = rows(shared, kept["reports"], kept["index"])
    print(lead, "rows", r.actual.size, flush=True)
    refit = early.Refit(shared, kept, args)
    season = {g.game_id: g.season for g in shared.pool}
    made: dict[str, Any] = {"base": refit.margins(shared.minutes)}
    errors = {"base": minute_error(r, shared.minutes, season)}
    projected = {"base": shared.minutes}
    for arm in ARMS:
        minutes = corrected(r, shared.minutes, arm)
        made[arm] = refit.margins(minutes)
        projected[arm] = minutes
        errors[arm] = minute_error(r, minutes, season)
        print(lead, arm, "done", flush=True)
    args.output.mkdir(parents=True, exist_ok=True)
    with (args.output / f"lead-{lead}.pkl").open("xb") as stream:
        pickle.dump({"margins": made, "minutes": errors, "projected": projected}, stream)


def score(args: argparse.Namespace) -> dict[str, Any]:
    shared = fr.load_shared(args.shared, args.shared, args.shared, args.shared)
    n = len(shared.pool)
    d = st.Design(np.zeros((n, 1)), np.zeros((n, 1)), np.zeros(1), np.zeros(n),
                  np.array([g.margin for g in shared.pool], dtype=np.float64),
                  np.array([g.known_ord for g in shared.pool]), np.array([g.day.toordinal() for g in shared.pool]),
                  np.array([g.season for g in shared.pool]), np.array([g.week_monday_ord for g in shared.pool]))  # noqa: E501  # fmt: skip
    out: dict[str, Any] = {}
    for lead in (1440, 30):
        with (args.output / f"lead-{lead}.pkl").open("rb") as stream:
            saved = pickle.load(stream)  # noqa: S301 - written by ``forecast``
        with (args.early / f"lead-{lead}.pkl").open("rb") as stream:
            known = pickle.load(stream)["margin"]  # noqa: S301 - #833's own output
        m = saved["margins"]
        if np.abs(m["base"] - known).max() > 1e-9:
            raise ValueError("the base run does not reproduce #833")
        scores = {a: run.gap(d, m[a], m["base"], CHOOSE) for a in ARMS}
        out[f"lead_{lead}"] = {
            "passing": run.passing(scores, dict.fromkeys(ARMS, "minutes")), "choose": scores,
            "later": {a: run.gap(d, m[a], m["base"], STRESS) for a in ARMS},
            "seasons": {a: {s: run.rmse(d, m[a], (s,)) for s in (*CHOOSE, *STRESS)} for a in m},
            "rmse": {a: [run.rmse(d, m[a], CHOOSE), run.rmse(d, m[a], STRESS)] for a in m},
            "minutes": saved["minutes"],
        }  # fmt: skip
    if args.lines is not None:
        rested = np.array([not (g.b2b_home or g.b2b_away) for g in shared.pool])
        quote = early.lines(args.lines)["open"]
        line = np.array([quote.get(g.game_id, np.nan) for g in shared.pool])
        with (args.output / "lead-1440.pkl").open("rb") as stream:
            m = pickle.load(stream)["margins"]  # noqa: S301 - written by ``forecast``
        for label, seasons in (("choose", CHOOSE), ("later", STRESS)):
            at = np.isin(d.season, seasons) & np.isfinite(line) & rested
            some = early.cut(d, at)
            week = (some.season * 10_000_000 + some.week).astype(np.float64)
            out[f"open_{label}"] = {a: {"games": int(at.sum()), "gap": run.gap(some, m[a][at], line[at], seasons), "sides": early.sides(some.margin, m[a][at], line[at], week)} for a in m}  # noqa: E501  # fmt: skip
    return out


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("forecast", "score"))
    parser.add_argument("--lead", type=int, choices=(1440, 30))
    for flag in ("data", "ratings", "panel", "fixture", "shared", "suite", "solver", "early", "output"):  # noqa: E501  # fmt: skip
        parser.add_argument(f"--{flag}", type=Path, required=True)
    parser.add_argument("--lines", type=Path, help="stored spreads; ``score`` only")
    args = parser.parse_args(argv)
    if args.command == "forecast":
        if args.lead is None or args.lines is not None:
            parser.error("forecast needs --lead and never reads lines")
        forecast(args.lead, args)
        return 0
    result = score(args)
    with (args.output / "results.json").open("x", encoding="utf-8") as stream:
        json.dump(result, stream, indent=1)
    for lead in ("lead_1440", "lead_30"):
        print(lead, result[lead]["passing"], result[lead]["rmse"], result[lead]["choose"], result[lead]["later"], sep="\n  ")  # noqa: E501  # fmt: skip
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
