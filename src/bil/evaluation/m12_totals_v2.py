"""Totals with player scoring and learned minutes (#843).

Protocol: docs/research/m12-totals-v2-protocol.md. No market input or comparison.
"""

from __future__ import annotations

import argparse
import csv
import pickle
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bil.evaluation import m12_expected_minutes as em
from bil.evaluation import m12_frontier as fr
from bil.evaluation import m12_lines as ml
from bil.evaluation import m12_pure_families as pure
from bil.evaluation import m12_strength as st
from bil.evaluation import m12_strength_run as run
from bil.evaluation import m12_totals as tot
from bil.evaluation.m12_strength import CHOOSE, FloatArray
from bil.evaluation.sub13_baseline import DEV, STRESS
from bil.evaluation.sub13_development import digest, write
from bil.models import m12_direct_margin_v2 as v2

ARMS = ("minutes", "scorers", "box", "fresh", "trees")
SUMS = ("fg3m", "reb", "ast", "tov", "pf")
FRESH_DAYS = 180.0
TREE_GAMES = 1200


def skill_sums(rows: ml.Rows, minutes: Mapping[em.Key, Mapping[int, float]]) -> dict[int, FloatArray]:  # noqa: E501  # fmt: skip
    """Expected stats per game, summed over both teams' players: pregame rate x minutes."""
    out: dict[int, FloatArray] = {}
    for g, t, p, rate in zip(rows["game_id"], rows["team"], rows["player_id"], rows["kalman"], strict=True):  # noqa: E501  # fmt: skip
        m = minutes[int(g), str(t)].get(int(p), 0.0)
        out[int(g)] = out.get(int(g), np.zeros(len(ml.STATS))) + rate * m / 36.0
    return out


def boosted(games: Sequence[Any], miss: FloatArray, x: FloatArray) -> FloatArray:
    """What the trees expect ``miss`` to be, refitted monthly on finished games; 0 until ready."""
    known = np.array([g.known_ord for g in games])
    month = np.array([g.day.year * 12 + g.day.month for g in games])
    out = np.zeros(len(games))
    for m in np.unique(month):
        now = month == m
        start = min(g.day.toordinal() for g, k in zip(games, now, strict=True) if k)
        train = (known < start) & np.isfinite(miss)
        if int(train.sum()) >= TREE_GAMES:
            out[now] = em.trees(x[train], miss[train], x[now])
    return out


def pick(scores: Mapping[str, Mapping[str, Any]], mae: Mapping[str, float], error: Mapping[str, float]) -> str:  # noqa: E501  # fmt: skip
    """The lowest RMSE among versions clearly better than ``full``, else ``full``."""
    good = [a for a in ARMS if scores[a]["upper99"] < 0 and mae[a] <= mae["full"]]
    return min(good, key=lambda a: error[a], default="full")


def forecasts(args: argparse.Namespace) -> tuple[list[Any], FloatArray, dict[str, FloatArray]]:
    shared = fr.load_shared(args.shared, args.shared, args.shared, args.shared)
    suite = pure.load_suite(args.suite)
    states = sorted((g for g in shared.pool if g.season >= tot.FIRST_STATE), key=lambda g: (g.day, g.game_id))  # noqa: E501  # fmt: skip
    _, logs, _ = v2.load_extended_games_and_logs(args.data, list(range(tot.FIRST_STATE, STRESS[-1] + 1)))  # noqa: E501  # fmt: skip
    ids = {g.game_id_str for g in states}
    lines = [r for season in logs.values() for r in season if r.game_id in ids]
    boxes = tot.box_scores(states, lines)
    pace, _ = tot.tuned_states(states, {k: (b.pace, b.pace) for k, b in boxes.items()})
    score, _ = tot.tuned_states(states, {k: b.per100 for k, b in boxes.items()})
    whistle, _ = tot.tuned_states(states, {k: b.fta100 for k, b in boxes.items()})
    rolling = tot.rolling_points(states, boxes)
    games = [g for g in states if g.season >= tot.FIRST_TRAIN]
    y = np.array([sum(boxes[g.game_id].points) for g in games])

    def inputs(minutes: Mapping[em.Key, Mapping[int, float]]) -> tuple[FloatArray, dict[str, FloatArray], FloatArray]:  # noqa: E501  # fmt: skip
        base, columns, speed, _ = tot.build_columns(
            games, pace=pace, score=score, whistle=whistle, rolling=rolling,
            players=tot.player_sums(games, minutes, suite.weeks),
            missing=tot.missing_minutes(states, lines, minutes),
        )  # fmt: skip
        return base, columns, speed

    with args.learned.open("rb") as stream:
        learned = pickle.load(stream)["projected"]["trees"]  # noqa: S301 - #835's own output
    names = tot.ARMS["full"]
    base, columns, _ = inputs(shared.minutes)
    out = {"full": tot.head(games, y, base, np.column_stack([columns[c] for c in names]))}
    with args.saved.open(newline="") as stream:
        saved = {int(r["game_id"]): float(r["total"]) for r in csv.DictReader(stream)}
    gaps = [abs(p - saved[g.game_id]) for g, p in zip(games, out["full"], strict=True) if g.game_id in saved]  # noqa: E501  # fmt: skip
    if len(gaps) != len(saved) or max(gaps) > 1e-4:
        raise ValueError("the full head does not match #791's forecasts")

    base, columns, speed = inputs(learned)
    x = np.column_stack([columns[c] for c in names])
    out["minutes"] = tot.head(games, y, base, x)
    sums = skill_sums(ml.load_rows(args.rows), learned)
    quick = speed / np.array([pace[g.game_id].level for g in games])
    stats = np.array([sums[g.game_id] for g in games]) * quick[:, None]
    points = stats[:, [ml.STATS.index("pts")]] - base[:, None]
    x = np.column_stack([x, points])
    out["scorers"] = tot.head(games, y, base, x)
    x = np.column_stack([x, stats[:, [ml.STATS.index(s) for s in SUMS]]])
    out["box"] = tot.head(games, y, base, x)
    out["fresh"] = tot.head(games, y, base, x, FRESH_DAYS)
    out["trees"] = out["box"] + boosted(games, y - out["box"], x)
    return games, y, out


def evaluate(games: Sequence[Any], y: FloatArray, made: Mapping[str, FloatArray]) -> dict[str, Any]:
    season = np.array([g.season for g in games])
    ready = np.isfinite(made["full"])
    if any((np.isfinite(v) != ready).any() for v in made.values()):
        raise ValueError("the versions forecast different games")
    some = [g for g, ok in zip(games, ready, strict=True) if ok]
    n = len(some)
    d = st.Design(
        np.zeros((n, 1)), np.zeros((n, 1)), np.zeros(1), np.zeros(n), y[ready],
        np.array([g.known_ord for g in some]), np.array([g.day.toordinal() for g in some]),
        season[ready], np.array([g.week_monday_ord for g in some]),
    )  # fmt: skip
    p = {a: v[ready] for a, v in made.items()}
    late: NDArray[np.bool_] = np.isin(season, (*DEV, *STRESS))
    every = np.ones(len(games), dtype=bool)
    crps = {a: tot.spread(games, y, v, late, every).crps for a, v in made.items()}
    out: dict[str, Any] = {}
    periods = {"choose": CHOOSE, "later": STRESS, **{str(s): (s,) for s in (*CHOOSE, *STRESS)}}
    for label, years in periods.items():
        at = np.isin(d.season, years)
        scored = late & np.isin(season, years)
        out[label] = {
            "games": int(at.sum()),
            "scores": {a: tot.point_scores(d.margin[at], v[at]) for a, v in p.items()},
            "against_full": {a: run.gap(d, p[a], p["full"], years) for a in ARMS},
            "crps_2021_on": {a: float(v[scored].mean()) for a, v in crps.items()} if scored.any() else None,  # noqa: E501
        }  # fmt: skip
    c = out["choose"]
    out["chosen"] = pick(c["against_full"], *({a: c["scores"][a][k] for a in p} for k in ("mae", "rmse")))  # noqa: E501  # fmt: skip
    return out


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("shared", "suite", "data", "learned", "rows", "saved", "output"):
        parser.add_argument(f"--{flag}", type=Path, required=True)
    args = parser.parse_args(argv)
    args.output.mkdir(parents=True)
    games, y, made = forecasts(args)
    with (args.output / "forecasts.csv").open("x", newline="") as stream:
        out = csv.writer(stream)
        out.writerow(["game_id", "season", *made])
        for i, g in enumerate(games):
            out.writerow([f"{g.game_id:010d}", g.season, *(f"{v[i]:.6f}" for v in made.values())])
    result = {
        "issue": 843, "tier": "retrospective_exposed", "prospective_claim": False,
        "market_input": False, "forecasts_sha256": digest(args.output / "forecasts.csv"),
        **evaluate(games, y, made),
    }  # fmt: skip
    write(args.output / "results.json", result)
    print("chosen", result["chosen"])
    for label in ("choose", "later"):
        part = result[label]
        for a in made:
            gap = part["against_full"].get(a)
            print(label, a, {k: round(v, 4) for k, v in part["scores"][a].items()}, part["crps_2021_on"][a], gap)  # noqa: E501  # fmt: skip
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
