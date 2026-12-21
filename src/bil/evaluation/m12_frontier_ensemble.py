"""Train the independent Frontier 2.0 ensemble from the ten selected Plus forecasts (#779).

Members are the walk-forward game margins of each family's development-selected output;
no BIL rating and no market input enters. Five prespecified blends are refit weekly on
games matured before the week. Development selects one; stress is report-only.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Mapping, Sequence
from itertools import groupby
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bil.evaluation import m12_frontier as fr
from bil.evaluation.m12_plus_eval import FAMILIES, select_variant
from bil.evaluation.sub13_baseline import DEV, STRESS, Forecast
from bil.evaluation.sub13_development import digest, metrics, subset, write
from bil.models import m12_direct_margin_v2 as v2

FloatArray = NDArray[np.float64]

CORE6 = ("epm", "xpm", "darko", "openrapm", "ei", "pulse")
GROUPS = {
    "prior_informed": ("epm", "xpm", "darko", "ei", "pulse"),
    "box_prior": ("lebron", "bpm", "pipm", "arc"),
    "plus_minus": ("openrapm",),
}
# Prespecified constants.
RIDGE = 5000.0
STACK_PSEUDO_GAMES = 100.0
EARLY_GAMES = 20
MIN_TRAIN = 200


def equal_weights(members: Sequence[str]) -> FloatArray:
    return np.full(len(members), 1.0 / len(members))


def group_weights(members: Sequence[str]) -> FloatArray:
    present = [[m for m in group if m in members] for group in GROUPS.values()]
    present = [g for g in present if g]
    share = {m: 1.0 / (len(present) * len(g)) for g in present for m in g}
    return np.array([share[m] for m in members])


def ridge_weights(x: FloatArray, y: FloatArray, center: FloatArray) -> FloatArray:
    """Least-squares weights shrunk toward ``center``."""
    gram = x.T @ x + RIDGE * np.eye(x.shape[1])
    return np.asarray(center + np.linalg.solve(gram, x.T @ (y - x @ center)), dtype=np.float64)


def stacking_weights(x: FloatArray, y: FloatArray, sigma: float) -> FloatArray:
    """Simplex weights maximizing the Gaussian mixture log score (EM with a uniform prior)."""
    k = x.shape[1]
    density = np.exp(-0.5 * ((y[:, None] - x) / sigma) ** 2) + 1e-300
    w = np.full(k, 1.0 / k)
    for _ in range(500):
        responsibility = density * w
        responsibility /= responsibility.sum(axis=1, keepdims=True)
        new = (responsibility.sum(axis=0) + STACK_PSEUDO_GAMES / k) / (y.size + STACK_PSEUDO_GAMES)
        if float(np.max(np.abs(new - w))) < 1e-9:
            return np.asarray(new, dtype=np.float64)
        w = new
    return np.asarray(w, dtype=np.float64)


def blend(
    games: Sequence[Any], x: FloatArray, members: Sequence[str], mode: str, early: FloatArray
) -> tuple[FloatArray, FloatArray, FloatArray]:
    """Walk-forward margins, win probabilities and the weekly weights of one blend."""
    n = len(games)
    y = np.array([g.margin for g in games], dtype=np.float64)
    known = np.array([g.known_ord for g in games])
    margin, sigma = np.empty(n), np.full(n, v2.FALLBACK_SIGMA)
    weekly: list[FloatArray] = []
    base = group_weights(members) if mode == "family_balanced" else equal_weights(members)
    for _, group in groupby(range(n), key=lambda i: (games[i].season, games[i].week_monday_ord)):
        idx = list(group)
        train = known < games[idx[0]].day.toordinal()
        w = base
        early_shift = np.zeros(len(members))
        fitted = int(train.sum()) >= MIN_TRAIN
        if fitted and mode == "ridge":
            w = ridge_weights(x[train], y[train], base)
        elif fitted and mode == "stacking":
            spread = float(np.std(y[train] - x[train] @ base))
            w = stacking_weights(x[train], y[train], spread)
        elif fitted and mode == "context":
            design = np.column_stack([x[train], x[train] * early[train, None]])
            both = ridge_weights(design, y[train], np.r_[base, np.zeros(len(members))])
            w, early_shift = both[: len(members)], both[len(members) :]
        margin[idx] = x[idx] @ w + early[idx] * (x[idx] @ early_shift)
        weekly.append(w)
    # One walk-forward residual scale per week, from this blend's own earlier forecasts.
    for _, group in groupby(range(n), key=lambda i: (games[i].season, games[i].week_monday_ord)):
        idx = list(group)
        train = known < games[idx[0]].day.toordinal()
        if int(train.sum()) >= MIN_TRAIN:
            sigma[idx] = float(np.sqrt(np.mean((y[train] - margin[train]) ** 2)))
    probability = np.array(
        [v2.win_prob_phi(margin[i : i + 1], float(sigma[i]))[0] for i in range(n)]
    )
    return margin, probability, np.array(weekly)


MODES = ("equal", "family_balanced", "ridge", "stacking", "context")


def load_members(
    plus: Path, games: Sequence[Any]
) -> tuple[FloatArray, dict[str, str], dict[str, str]]:
    columns, selected, pins = [], {}, {}
    for family in FAMILIES:
        record = json.loads((plus / family / "results.json").read_text())
        path = plus / family / "predictions.json"
        if digest(path) != record["predictions_sha256"]:
            raise ValueError(f"{family}: predictions digest mismatch")
        if record["selected"] != select_variant(record["dev_search"]):
            raise ValueError(f"{family}: selection does not follow the development rule")
        forecasts = json.loads(path.read_text())[record["selected"]]
        columns.append([forecasts[str(g.game_id)][0] for g in games])
        selected[family], pins[family] = record["selected"], record["predictions_sha256"]
    return np.array(columns, dtype=np.float64).T, selected, pins


def run(cache: Path, plus: Path, replay: Path, sealed: Path, output: Path) -> dict[str, Any]:
    shared = fr.load_shared(cache, cache, cache, cache)
    games = sorted(shared.avail, key=lambda g: (g.day, g.game_id))
    members = tuple(FAMILIES)
    x, selected, pins = load_members(plus, games)
    early = np.array([float(shared.gnum_map[g.game_id] <= EARLY_GAMES) for g in games])
    replayed = json.loads((replay / "predictions.json").read_text())
    stress_games = [g for g in games if g.season in STRESS]
    dev_games = [g for g in games if g.season in DEV]
    references: dict[str, dict[int, Forecast]] = {
        name: {int(k): Forecast(*v) for k, v in replayed[name].items()}
        for name in ("ten_common", "ten_v6")
    }
    for row in json.loads(sealed.read_text())["rows"]:
        for name in ("ten", "matched", "candidate"):
            key = "v10" if name == "candidate" else name
            references.setdefault(key, {})[row["game_id"]] = Forecast(*row["forecasts"][name])

    forecasts: dict[str, dict[int, Forecast]] = {}
    weights: dict[str, Any] = {}
    sets = {"core6": CORE6, "all10": members}
    for set_name, names in sets.items():
        sub = x[:, [members.index(m) for m in names]]
        for mode in MODES:
            margin, probability, weekly = blend(games, sub, names, mode, early)
            key = f"{set_name}_{mode}"
            forecasts[key] = {
                g.game_id: Forecast(float(m), float(p))
                for g, m, p in zip(games, margin, probability, strict=True)
            }
            weights[key] = {
                "final": dict(zip(names, weekly[-1].round(5).tolist(), strict=True)),
                "weekly_sd": dict(zip(names, weekly.std(axis=0).round(5).tolist(), strict=True)),
            }
    dev = {
        key: float(metrics(dev_games, subset(dev_games, fc))["margin_rmse"])
        for key, fc in forecasts.items()
    }
    chosen = min((k for k in dev if k.startswith("all10_")), key=dev.__getitem__)
    core = min((k for k in dev if k.startswith("core6_")), key=dev.__getitem__)

    leave_out = {}
    for i, family in enumerate(members):
        keep = [j for j in range(len(members)) if j != i]
        margin = x[:, keep] @ equal_weights([members[j] for j in keep])
        full = x @ equal_weights(members)
        y = np.array([g.margin for g in games])
        leave_out[family] = {
            label: float(
                np.sqrt(np.mean((y[mask] - margin[mask]) ** 2))
                - np.sqrt(np.mean((y[mask] - full[mask]) ** 2))
            )
            for label, mask in (
                ("dev", np.array([g.season in DEV for g in games])),
                ("stress", np.array([g.season in STRESS for g in games])),
            )
        }
    errors = x - np.array([g.margin for g in games])[:, None]
    record = {
        "issue": 779,
        "tier": "retrospective_exposed",
        "prospective_claim": False,
        "members": selected,
        "member_predictions_sha256": pins,
        "dev_margin_rmse": dev,
        "selected": chosen,
        "selected_core6": core,
        "weights": weights,
        "leave_one_family_out_rmse_change": leave_out,
        "residual_correlation": {
            a: dict(zip(members, row, strict=True))
            for a, row in zip(members, np.corrcoef(errors.T).round(4).tolist(), strict=True)
        },
        "stress": fr.scorecard(
            stress_games,
            {"ensemble": forecasts[chosen], "core6": forecasts[core], **references},
            [
                ("ensemble", "ten"),
                ("ensemble", "ten_v6"),
                ("ensemble", "ten_common"),
                ("ensemble", "core6"),
                ("ensemble", "v10"),
            ],
        ),
        "dev": fr.scorecard(
            dev_games,
            {"ensemble": forecasts[chosen], "ten_common": references["ten_common"]},
            [("ensemble", "ten_common")],
        ),
        "fallback_games": 0,
    }
    output.mkdir(parents=True)
    write(
        output / "predictions.json",
        {
            name: {str(k): [f.margin, f.probability] for k, f in fc.items()}
            for name, fc in forecasts.items()
        },
    )
    record["predictions_sha256"] = digest(output / "predictions.json")
    write(output / "results.json", record)
    return record


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("cache", "plus", "replay", "sealed", "output"):
        parser.add_argument(f"--{flag}", type=Path, required=True)
    args = parser.parse_args(argv)
    record = run(args.cache, args.plus, args.replay, args.sealed, args.output)
    combined: Mapping[str, Any] = record["stress"]["combined"]
    print(record["selected"], record["selected_core6"], record["dev_margin_rmse"])
    print({k: round(v["margin_rmse"], 4) for k, v in combined["arms"].items()})
    print({k: round(v["delta_rmse"], 4) for k, v in combined["paired"].items()})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
