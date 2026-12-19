"""Measure learned workload and margin changes independently on development (#735)."""

from __future__ import annotations

import argparse
import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from statistics import fmean
from typing import Any

import numpy as np

from bil.data.sub13_reports import load_reports
from bil.evaluation.m12_panels import paired_bootstrap
from bil.evaluation.sub13_baseline import DEV, Forecast, load_pool, score_b
from bil.evaluation.sub13_development import (
    digest,
    metrics,
    private_output,
    provenance,
    subset,
    write,
)
from bil.evaluation.sub13_role import learn
from bil.evaluation.sub13_rotation import Game, rotation, substitute
from bil.evaluation.sub13_stress import LOCK, PIN, read_decision
from bil.evaluation.sub13_workload import Panel, minute_errors, minute_report, workloads
from bil.models import m12_direct_margin_v2 as v2
from bil.models.rapm.multiseason import REPO_ROOT
from bil.models.team_outcomes import BoxIndex, oracle_minutes

SOURCES = (
    "docs/research/sub13-role-protocol.md",
    "src/bil/evaluation/sub13_role.py",
    "src/bil/evaluation/sub13_role_screen.py",
    "tests/test_sub13_role.py",
)
PERIODS = {"2021", "2022", "pooled"}


def game_mae(game: Game, panel: Panel, index: BoxIndex) -> float:
    return fmean(
        minute_errors(side, oracle_minutes(index, game.game_id_str, team))["return"][0]
        for side, team in zip(panel[game.game_id], (game.home_team, game.away_team), strict=True)
    )


def pool_coverage(games: Sequence[Game], panel: Panel, index: BoxIndex) -> dict[str, float]:
    """Descriptive only. Use the original roster after all forecasts are frozen."""
    outs = missing = affected = 0
    unavailable = unprojected = 0.0
    for g in games:
        for side, team in zip(panel[g.game_id], (g.home_team, g.away_team), strict=True):
            pool = side.minutes["pure39"]
            if side.reason == "reported":
                # On supported sides only Outs were removed from original Return.
                outs += len(pool.keys() - side.minutes["return"].keys())
                unavailable += side.lost
            actual = oracle_minutes(index, g.game_id_str, team)
            absent = actual.keys() - pool.keys()
            missing += len(absent)
            affected += int(bool(absent))
            unprojected += sum(actual[p] for p in absent)
    return {
        "team_games": 2 * len(games),
        "confirmed_out_player_games_supported": outs,
        "confirmed_out_pure39_minutes_supported": unavailable,
        "team_games_missing_players": affected,
        "participant_games_outside_pool": missing,
        "actual_minutes_outside_pool": unprojected,
    }


def mean_interval(games: Sequence[Game], delta: Mapping[int, float]) -> dict[str, Any]:
    """Resample the differences of game-equal MAEs with complete Monday weeks."""
    x = np.array([delta[g.game_id] for g in games], dtype=float)
    weeks, inverse, counts = np.unique(
        [g.week_monday_ord for g in games], return_inverse=True, return_counts=True
    )
    if len(weeks) < 2 or not np.isfinite(x).all():
        raise ValueError("need finite errors over multiple weeks")
    totals = np.bincount(inverse, weights=x)
    draw = np.random.default_rng(535).integers(0, len(weeks), size=(10000, len(weeks)))
    samples = totals[draw].sum(axis=1) / counts[draw].sum(axis=1)
    return {
        "n": len(x),
        "weeks": len(weeks),
        "delta_mae": float(x.mean()),
        "ci95": np.percentile(samples, [2.5, 97.5]).tolist(),
    }


def gates(
    minutes: Mapping[str, Any], scores: Mapping[str, Any], upper: float
) -> dict[str, dict[str, bool]]:
    if set(scores) != PERIODS or set(minutes) != PERIODS | {"heavy", "unsupported"}:
        raise ValueError("development only")
    arms = minutes["pooled"]["arms"]
    m, r = arms["learned"], arms["return"]
    a, b = scores["pooled"]["learned"], scores["pooled"]["rotation"]
    return {
        "workload": {
            "both_seasons": all(
                minutes[str(y)]["arms"]["learned"]["mae"] < minutes[str(y)]["arms"]["return"]["mae"]
                for y in DEV
            ),
            "practical": m["mae"] <= r["mae"] - 0.10,
            "interval": upper < 0,
            "rmse": m["rmse"] < r["rmse"],
            "participation": m["participant_share"] > r["participant_share"],
        },
        "game": {
            "both_seasons": all(
                scores[str(y)]["learned"]["margin_rmse"] < scores[str(y)]["rotation"]["margin_rmse"]
                for y in DEV
            ),
            "practical": a["margin_rmse"] <= b["margin_rmse"] - 0.05,
            "log_loss": a["win_log_loss"] <= b["win_log_loss"] + 0.001,
            "bias": abs(a["bias_pred_minus_actual"]) <= 1,
            "win_bias": abs(a["win_bias"]) <= 0.02,
        },
    }


def verdict(checks: Mapping[str, Mapping[str, bool]]) -> str:
    if not all(checks["workload"].values()):
        return "stop"
    return "consider_fresh_evaluation" if all(checks["game"].values()) else "workload_only"


def run(data: Path, ratings_csv: Path, output: Path) -> None:
    private_output(output)
    manifest = provenance()
    dev = read_decision(LOCK, manifest)
    if dev["workload"] != "return" or dev["selected"] != "rotation":
        raise ValueError("expected original Return and Rotation")
    manifest["sources"].update({s: digest(REPO_ROOT / s) for s in SOURCES})
    pool, ratings = load_pool(data, ratings_csv, DEV[-1])
    games = [g for g in pool if g.season in DEV]
    _, logs, _ = v2.load_extended_games_and_logs(data, DEV)
    index = BoxIndex.build(logs)
    reports = load_reports(data / "processed/injury-ledger-669/full-v6")
    panel = workloads(games, index, reports)
    minutes = minute_report(games, panel, index)
    if minutes != dev["minutes"]:
        raise ValueError("workload drift")
    scopes = {str(y): [g for g in games if g.season == y] for y in DEV}
    scopes["pooled"] = games

    def predict(sides: Panel) -> dict[int, Forecast]:
        updated = substitute(pool, ratings, sides, "return")
        return rotation(pool, updated, score_b(updated), sides)

    original = predict(panel)
    for k, rows in scopes.items():
        if metrics(rows, subset(rows, original)) != dev["scores"][k]["rotation"]:
            raise ValueError("Rotation drift")
    learned, counts = learn(games, index, reports, panel)
    forecasts = {"rotation": original, "learned": predict(learned)}
    # Both projections are subsets of pure39. Thus minute_errors sees exactly
    # the same player union, including players who had no pregame forecast.
    for k, summary in minute_report(games, learned, index).items():
        if summary["games"]:
            arms = summary.pop("arms")
            if any(arms[a] != minutes[k]["arms"][a] for a in ("pure39", "out", "weighted")):
                raise ValueError("changed player scoring universe")
            minutes[k]["arms"]["learned"] = arms["return"]
    delta = {g.game_id: game_mae(g, learned, index) - game_mae(g, panel, index) for g in games}
    scores = {
        k: {a: metrics(rows, subset(rows, f)) for a, f in forecasts.items()}
        for k, rows in scopes.items()
    }
    losses = {k: mean_interval(rows, delta) for k, rows in scopes.items()}
    contrasts = {
        k: {
            "learned_minus_rotation": paired_bootstrap(
                np.array([g.margin for g in rows]),
                np.array([forecasts["learned"][g.game_id].margin for g in rows]),
                np.array([original[g.game_id].margin for g in rows]),
                np.array([g.week_monday_ord for g in rows], dtype=np.int64),
                draws=10000,
                seed=535,
            )
        }
        for k, rows in scopes.items()
    }
    checks = gates(minutes, scores, losses["pooled"]["ci95"][1])
    decision = verdict(checks)
    rows_out = [
        {
            "game_id": g.game_id,
            "season": g.season,
            "day": g.day.isoformat(),
            "margin": g.margin,
            "delta_mae": delta[g.game_id],
            "forecasts": {
                a: [f[g.game_id].margin, f[g.game_id].probability] for a, f in forecasts.items()
            },
        }
        for g in games
    ]
    output.mkdir(mode=0o700)
    write(output / "predictions.json", {"rows": rows_out})
    write(
        output / "decision.json",
        {
            "study": "735-development-only",
            "manifest": manifest,
            "development_sha256": PIN,
            "predictions_sha256": digest(output / "predictions.json"),
            "minutes": minutes,
            "counts": counts,
            "pool_coverage": {
                key: pool_coverage(rows, panel, index) for key, rows in scopes.items()
            },
            "minute_differences": losses,
            "scores": scores,
            "contrasts": contrasts,
            "checks": checks,
            "decision": decision,
        },
    )
    print(json.dumps({"decision": decision, "sha256": digest(output / "decision.json")}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("data", "ratings", "output"):
        parser.add_argument("--" + option, required=True, type=Path)
    args = parser.parse_args()
    run(args.data, args.ratings, args.output)
