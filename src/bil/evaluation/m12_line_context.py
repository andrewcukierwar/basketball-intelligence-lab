"""Opponent, recent form and home court in the player stat lines (#845).

Protocol: docs/research/m12-line-context-protocol.md. No market input.
"""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from collections.abc import Sequence
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context
from pathlib import Path
from typing import Any

import numpy as np

from bil.evaluation import m12_line_minutes as lm
from bil.evaluation import m12_lines as ml
from bil.evaluation.m12_strength import CHOOSE, FloatArray
from bil.evaluation.sub13_baseline import STRESS
from bil.evaluation.sub13_development import digest, write

ARMS = ("current", "opponent", "form", "all")
ISSUE = 845
MEMORY = 0.5 ** (1 / 20)  # per game
PRIOR_GAMES = 5.0


def allowed(rows: ml.Rows) -> FloatArray:
    """Each row's opponent: share of expected stats allowed so far, minus the league's share.

    Only games finished before the game day count. Today's result, minutes and line-up do not.
    """
    count = len(ml.STATS)
    played = rows["played"]
    got = rows["actual"].astype(np.float64) * played[:, None]
    due = rows["kalman"] * (rows["actual_minutes"] * played)[:, None] / 36.0
    edges = np.flatnonzero(np.r_[True, np.diff(rows["game_id"]) != 0, True])
    out = np.zeros((played.size, count))
    # Per team, fading by game: stats allowed, stats expected, games.
    seen: dict[str, FloatArray] = defaultdict(lambda: np.zeros((3, count)))
    waiting: list[tuple[int, str, FloatArray]] = []
    for a, b in zip(edges[:-1], edges[1:], strict=True):
        day = int(rows["day"][a])
        for _, team, box in [w for w in waiting if w[0] <= day]:
            seen[team] = MEMORY * seen[team] + box
        waiting = [w for w in waiting if w[0] > day]
        names = rows["team"][a:b].astype(str)
        teams = np.unique(names)
        if teams.size != 2:
            raise ValueError("a game needs two teams")
        pool = sum(seen.values(), np.zeros((3, count)))
        for team, other in (teams, teams[::-1]):
            mine = a + np.flatnonzero(names == team)
            if (pool[1] > 0).all():
                league = pool[0] / pool[1]
                prior = PRIOR_GAMES * pool[1] / pool[2]  # expected stats in five average games
                past = seen[str(other)]
                out[mine] = (past[0] + prior * league) / (past[1] + prior) - league
            box = np.stack([got[mine].sum(0), due[mine].sum(0), np.ones(count)])
            waiting.append((int(rows["known"][a]), str(other), box))
    return out


def extras(rows: ml.Rows, stat: int, against: FloatArray) -> dict[str, FloatArray]:
    """The added input columns for each version."""
    form = np.clip(rows["recent"][:, stat] / rows["kalman"][:, stat] - 1.0, -1.0, 1.0)
    home = np.where(rows["home"], 0.5, -0.5)
    rival = against[:, stat] * 10.0
    return {
        "current": np.empty((form.size, 0)), "opponent": rival[:, None], "form": form[:, None],
        "all": np.column_stack([rival, form, home]),
    }  # fmt: skip


def one(rows_path: Path, minutes_path: Path, stat: int, mean: str, shape: str) -> dict[str, Any]:
    with np.load(minutes_path, allow_pickle=False) as saved:
        rows = {**ml.load_rows(rows_path), "minutes": saved["played"]}
    y = rows["actual"][:, stat].astype(np.float64)
    basic = ml.adjustment_inputs(rows, stat)[mean]
    rate = rows["recent" if mean == "recent" else "kalman"][:, stat]
    out: dict[str, Any] = {}
    for arm, more in extras(rows, stat, allowed(rows)).items():
        mu = ml.adjusted(rows, stat, rate, np.column_stack([basic, more]))
        s = ml.score_shape(rows, stat, mu, (shape,))[shape]
        q = s["quantiles"]
        out[arm] = {
            "crps": s["crps"], "square": (y - mu) ** 2, "bias": mu - y, "mean": mu, "quantiles": q,
            "inside": (y >= q[:, 0]) & (y <= q[:, 4]), "width": q[:, 4] - q[:, 0],
            "target": ml._inside(s["cdf"], q[:, 0], q[:, 4]),
        }  # fmt: skip
    return out


def score(args: argparse.Namespace) -> dict[str, Any]:
    first = json.loads(args.lines_run.read_text())
    old = json.loads((args.current / "results.json").read_text())
    path = args.current / "minutes.npz"
    with np.load(path, allow_pickle=False) as saved:
        if not str(saved["rows_sha256"]) == digest(args.rows) == first["rows_sha256"]:
            raise ValueError("the rows, minutes and lines come from different runs")
        minutes = saved["played"]
    n = len(ml.STATS)
    picks = [first["stats"][s] for s in ml.STATS]
    with ProcessPoolExecutor(4, mp_context=get_context("spawn")) as pool:
        found = list(pool.map(one, [args.rows] * n, [path] * n, range(n), [p["mean"] for p in picks], [p["shape"] for p in picks]))  # noqa: E501  # fmt: skip
    rows = ml.load_rows(args.rows)
    week = rows["season"].astype(np.int64) * 10**7 + rows["week"]
    out: dict[str, Any] = {"issue": ISSUE, "tier": "retrospective_exposed", "prospective_claim": False}  # noqa: E501  # fmt: skip
    for label, years in (("choose", CHOOSE), ("later", STRESS), *((str(y), (y,)) for y in (*CHOOSE, *STRESS))):  # noqa: E501  # fmt: skip
        at = rows["played"] & np.isin(rows["season"], np.array(years))
        part: dict[str, Any] = {"players": int(at.sum())}
        for arm in ARMS:
            part[arm] = {
                s: {
                    "crps": float(f[arm]["crps"][at].mean()),
                    "rmse": float(np.sqrt(f[arm]["square"][at].mean())),
                    "bias": float(f[arm]["bias"][at].mean()),
                    "inside_80": float(f[arm]["inside"][at].mean()),
                    "target_80": float(f[arm]["target"][at].mean()),
                    "width_80": float(f[arm]["width"][at].mean()),
                }
                for s, f in zip(ml.STATS, found, strict=True)
            }  # fmt: skip
        for s, was in old[label]["played"]["stats"].items():
            if max(abs(part["current"][s][k] - was[k]) for k in ("crps", "rmse")) > 1e-9:
                raise ValueError(f"{label} {s} does not reproduce #837")
        for arm in ARMS[1:]:
            for name, key, root in (("crps", "crps", False), ("rmse", "square", True)):
                part[f"{arm}_{name}"] = lm.change(
                    [f[arm][key][at] for f in found], [f["current"][key][at] for f in found], week[at], root  # noqa: E501
                )  # fmt: skip
        out[label] = part
    c = out["choose"]
    good = [a for a in ARMS[1:] if lm.passes(c[f"{a}_crps"], c[f"{a}_rmse"])]
    out["passing"] = good
    out["chosen"] = min(good, key=lambda a: c[f"{a}_crps"]["change"], default="current")
    lm.export(args.output / "lines.csv", rows, minutes, [f[out["chosen"]] for f in found])
    out["lines_sha256"] = digest(args.output / "lines.csv")
    return out


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("rows", "lines-run", "current", "output"):
        parser.add_argument(f"--{flag}", type=Path, required=True)
    args = parser.parse_args(argv)
    args.output.mkdir(parents=True)
    result = score(args)
    write(args.output / "results.json", result)
    print("chosen", result["chosen"], result["passing"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
