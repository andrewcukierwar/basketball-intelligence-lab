"""Learned minutes in the player stat lines (#837).

Protocol: docs/research/m12-line-minutes-protocol.md.
"""

from __future__ import annotations

import argparse
import csv
import json
import pickle
from collections.abc import Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from datetime import date
from multiprocessing import get_context
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bil.evaluation import m12_early as early
from bil.evaluation import m12_expected_minutes as em
from bil.evaluation import m12_lines as ml
from bil.evaluation.m12_strength import CHOOSE, FloatArray
from bil.evaluation.sub13_baseline import DEV, STRESS
from bil.evaluation.sub13_development import digest, write

ARMS = ("current", "trees", "played")
LOW, HIGH = 1.0, 48.0


def if_played(r: em.Rows) -> FloatArray:
    """Expected minutes given that the player appears; NaN before there is enough history."""
    guess = np.full(r.actual.size, np.nan)
    month = np.array([(d := date.fromordinal(int(o))).year * 12 + d.month for o in r.day])
    for m in np.unique(month):
        now = month == m
        train = (r.known < int(r.day[now].min())) & np.isfinite(r.actual) & (r.actual > 0)
        if np.unique(r.team[train]).size >= em.FIRST_TEAM_GAMES:
            guess[now] = em.trees(r.x[train], r.actual[train], r.x[now])
    return guess


def columns(
    rows: ml.Rows,
    trees: Mapping[em.Key, Mapping[int, float]],
    played: Mapping[tuple[int, str, int], float],
) -> dict[str, FloatArray]:
    """The minutes column for each arm, in the order of #792's rows."""
    old = rows["minutes"].astype(np.float64)
    keys = [(int(g), str(t), int(p)) for g, t, p in zip(rows["game_id"], rows["team"], rows["player_id"], strict=True)]  # noqa: E501  # fmt: skip
    learned = np.array([trees[g, t].get(p, 0.0) for g, t, p in keys])
    given = np.array([played.get(k, np.nan) for k in keys])
    return {
        "current": old,
        "trees": np.clip(learned, LOW, HIGH),
        "played": np.where(np.isfinite(given), np.clip(given, LOW, HIGH), old),
    }


def same_minutes(rows: ml.Rows, base: Mapping[em.Key, Mapping[int, float]]) -> None:
    """Refuse #835 output made at another cutoff than #792's rows."""
    keys = zip(rows["game_id"], rows["team"], rows["player_id"], strict=True)
    was = np.array([base[int(g), str(t)].get(int(p), np.nan) for g, t, p in keys])
    if not np.allclose(was, rows["minutes"], rtol=0, atol=1e-9):
        raise ValueError("the learned minutes and the rows start from different projections")


def prepare(args: argparse.Namespace) -> None:
    kept: dict[str, Any] = {}
    shared = early.build_shared(30, args.data, args.ratings, args.panel, kept)
    r = em.rows(shared, kept["reports"], kept["index"])
    guess = if_played(r)
    given = {(*r.keys[t], int(p)): float(v) for t, p, v in zip(r.team, r.player, guess, strict=True) if np.isfinite(v)}  # noqa: E501  # fmt: skip
    with args.learned.open("rb") as stream:
        saved = pickle.load(stream)["projected"]  # noqa: S301 - #835's own output
    rows = ml.load_rows(args.rows)
    same_minutes(rows, saved["base"])
    made = columns(rows, saved["trees"], given)
    args.output.mkdir(parents=True)
    packed: dict[str, Any] = {**made, "rows_sha256": np.array(digest(args.rows))}
    np.savez_compressed(args.output / "minutes.npz", **packed)


def one(rows_path: Path, minutes_path: Path, stat: int, mean: str, shape: str) -> dict[str, Any]:
    rows = ml.load_rows(rows_path)
    out: dict[str, Any] = {}
    with np.load(minutes_path, allow_pickle=False) as saved:
        minutes = {a: saved[a] for a in ARMS}
    for arm in ARMS:
        now = {**rows, "minutes": minutes[arm]}
        rate = rows["recent" if mean == "recent" else "kalman"][:, stat]
        mu = ml.adjusted(now, stat, rate, ml.adjustment_inputs(now, stat)[mean])
        s = ml.score_shape(now, stat, mu, (shape,))[shape]
        q = s["quantiles"]
        y = rows["actual"][:, stat].astype(np.float64)
        out[arm] = {
            "crps": s["crps"], "square": (y - mu) ** 2, "bias": mu - y,
            "inside": (y >= q[:, 0]) & (y <= q[:, 4]), "width": q[:, 4] - q[:, 0],
            "target": ml._inside(s["cdf"], q[:, 0], q[:, 4]), "mean": mu, "quantiles": q,
        }  # fmt: skip
    return out


def draws(parts: Sequence[FloatArray], week: NDArray[Any], seed: int = 792) -> FloatArray:
    """Bootstrap means of each part, resampling weeks. Shape: draws by parts."""
    _, at = np.unique(week, return_inverse=True)
    n = np.bincount(at)
    total = np.stack([np.bincount(at, p) for p in parts], axis=1)
    pick = np.random.default_rng(seed).integers(0, n.size, (4000, n.size))
    return np.asarray(total[pick].sum(1) / n[pick].sum(1)[:, None])


def change(a: Sequence[FloatArray], b: Sequence[FloatArray], week: NDArray[Any], root: bool) -> dict[str, Any]:  # noqa: E501  # fmt: skip
    """Average proportional change from b to a over stats, and per stat, with intervals."""
    k = len(a)
    d = draws([*a, *b], week)
    point = np.array([float(p.mean()) for p in (*a, *b)])
    if root:
        d, point = np.sqrt(d), np.sqrt(point)
    ratio, value = d[:, :k] / d[:, k:] - 1, point[:k] / point[k:] - 1

    def ends(v: FloatArray, level: float) -> list[float]:
        return [float(x) for x in np.quantile(v, [(1 - level) / 2, (1 + level) / 2])]

    every = ratio.mean(1)
    return {
        "change": float(value.mean()), "ci95": ends(every, 0.95), "ci99": ends(every, 0.99),
        "stats": {s: {"change": float(value[i]), "ci95": ends(ratio[:, i], 0.95)} for i, s in enumerate(ml.STATS[:k])},  # noqa: E501  # fmt: skip
    }  # fmt: skip


def passes(crps: Mapping[str, Any], square: Mapping[str, Any]) -> bool:
    worse = any(s["ci95"][0] > 0 for s in crps["stats"].values())
    return bool(crps["ci99"][1] < 0 and square["change"] < 0 and not worse)


def export(path: Path, rows: ml.Rows, minutes: FloatArray, found: Sequence[Mapping[str, FloatArray]]) -> None:  # noqa: E501  # fmt: skip
    """The chosen lines in #792's layout. ``minutes`` assumes the player appears under ``played``."""
    names = ("mean", *(f"p{round(q * 100)}" for q in ml.QUANTILES))
    with path.open("x", newline="") as stream:
        out = csv.writer(stream)
        out.writerow(["game_id", "season", "team_id", "player_id", "forecast_clock", "minutes", *(f"{s}_{c}" for s in ml.STATS for c in names)])  # noqa: E501  # fmt: skip
        for i in np.flatnonzero(np.isin(rows["season"], (*DEV, *STRESS))):
            numbers = [f"{v:.4g}" for f in found for v in (f["mean"][i], *f["quantiles"][i])]
            out.writerow([f"{rows['game_id'][i]:010d}", rows["season"][i], rows["team"][i], rows["player_id"][i], "T-30", f"{minutes[i]:.3f}", *numbers])  # noqa: E501  # fmt: skip


def score(args: argparse.Namespace) -> dict[str, Any]:
    old = json.loads(args.lines_run.read_text())
    if old["rows_sha256"] != digest(args.rows):
        raise ValueError("these are not the rows #792 scored")
    path = args.output / "minutes.npz"
    with np.load(path, allow_pickle=False) as saved:
        if str(saved["rows_sha256"]) != digest(args.rows):
            raise ValueError("the minutes were made for other rows")
        minutes = {a: saved[a] for a in ARMS}
    pick = [(old["stats"][s]["mean"], old["stats"][s]["shape"]) for s in ml.STATS]
    n = len(ml.STATS)
    with ProcessPoolExecutor(4, mp_context=get_context("spawn")) as pool:
        found = list(pool.map(one, [args.rows] * n, [path] * n, range(n), [p[0] for p in pick], [p[1] for p in pick]))  # noqa: E501  # fmt: skip
    rows = ml.load_rows(args.rows)
    week = rows["season"].astype(np.int64) * 10**7 + rows["week"]
    for i, s in enumerate(ml.STATS):
        for label, years in (("dev", DEV), ("stress", STRESS)):
            at = rows["played"] & np.isin(rows["season"], years)
            was = old["stats"][s]["periods"][label]
            mine = found[i]["current"]
            gaps = (
                float(mine["crps"][at].mean()) - was["shapes"][pick[i][1]]["crps"],
                float(np.sqrt(mine["square"][at].mean())) - was["means"][pick[i][0]]["rmse"],
            )
            if max(map(abs, gaps)) > 1e-9:
                raise ValueError(f"{s} does not reproduce #792: {gaps}")
    out: dict[str, Any] = {
        "issue": 837,
        "tier": "retrospective_exposed",
        "prospective_claim": False,
    }
    periods: list[tuple[str, tuple[int, ...]]] = [("choose", CHOOSE), ("later", STRESS)]
    periods += [(str(y), (y,)) for y in (*CHOOSE, *STRESS)]
    for label, seasons in periods:
        at = rows["played"] & np.isin(rows["season"], seasons)
        part: dict[str, Any] = {"players": int(at.sum())}
        for arm in ARMS:
            e = minutes[arm][at] - rows["actual_minutes"][at]
            part[arm] = {
                "minutes_rmse": float(np.sqrt(np.mean(e**2))), "minutes_bias": float(e.mean()),
                "stats": {s: {
                    "crps": float(f[arm]["crps"][at].mean()),
                    "rmse": float(np.sqrt(f[arm]["square"][at].mean())),
                    "bias": float(f[arm]["bias"][at].mean()),
                    "inside_80": float(f[arm]["inside"][at].mean()),
                    "target_80": float(f[arm]["target"][at].mean()),
                    "width_80": float(f[arm]["width"][at].mean()),
                } for s, f in zip(ml.STATS, found, strict=True)},
            }  # fmt: skip
        for arm in ARMS[1:]:
            for name, key, root in (("crps", "crps", False), ("rmse", "square", True)):
                part[f"{arm}_{name}"] = change(
                    [f[arm][key][at] for f in found], [f["current"][key][at] for f in found], week[at], root  # noqa: E501
                )  # fmt: skip
        out[label] = part
    good = [a for a in ARMS[1:] if passes(out["choose"][f"{a}_crps"], out["choose"][f"{a}_rmse"])]
    out["passing"] = good
    out["chosen"] = min(good, key=lambda a: out["choose"][f"{a}_crps"]["change"]) if good else "current"  # noqa: E501  # fmt: skip
    export(
        args.output / "lines.csv", rows, minutes[out["chosen"]], [f[out["chosen"]] for f in found]
    )
    out["lines_sha256"] = digest(args.output / "lines.csv")
    return out


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("prepare", "score"))
    for flag in ("data", "ratings", "panel", "learned", "rows", "lines-run", "output"):
        parser.add_argument(f"--{flag}", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.command == "prepare":
        prepare(args)
        return 0
    result = score(args)
    write(args.output / "results.json", result)
    print("chosen", result["chosen"], result["passing"])
    for label in ("choose", "later"):
        p = result[label]
        for arm in ARMS:
            print(label, arm, p[arm]["minutes_rmse"], p[arm]["minutes_bias"])
        for arm in ARMS[1:]:
            print(label, arm, p[f"{arm}_crps"], "RMSE", p[f"{arm}_rmse"]["change"], p[f"{arm}_rmse"]["ci95"])  # noqa: E501  # fmt: skip
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
