"""Score daily updating and past-only weights against #859's weekly model (#862).

Protocol: docs/research/m12-xrapm-daily-protocol.md. ``dev`` cuts every input after 2022-23 and
seals the choice. ``stress`` needs that committed record and the same code, and reports 2023-24 to
2025-26 once. ``bil_xrapm_pure_run close`` adds the closing-line diagnostic to the sealed run.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from bil.evaluation import bil_xrapm_daily as daily
from bil.evaluation import bil_xrapm_pure_run as weekly
from bil.evaluation import m12_frontier as fr
from bil.evaluation import m12_pure_compare as compare
from bil.evaluation import m12_strength as st
from bil.evaluation.sub13_baseline import DEV, STRESS, Forecast
from bil.evaluation.sub13_development import digest, write
from bil.models import bil_xrapm_pure as model
from bil.models.sub13_v4 import _cho_solve_691

DEV_RECORD = "docs/research/m12-xrapm-daily-dev.json"
BASE = "weekly"  # #859's xrapm4_kalman
ARMS = ("daily", "weekly_weighted", "daily_weighted")
MARGIN = 0.005

Forecasts = dict[str, dict[int, Forecast]]


@dataclass(frozen=True)
class Built:
    forecasts: Forecasts
    weights: dict[str, dict[str, float]]  # mean Kalman share by season
    smallest_lag: dict[str, int]  # days from the filter's last possession to the game day


def build(shared: fr.Shared, data: Path, ratings: Path, panel: Path) -> Built:
    weekly.refuse_outside_ratings(data)
    by_week, by_day = daily.capture(shared, data, ratings, panel)
    seasons = sorted({w.season for w in by_week.weeks})
    old = {y: st._season(by_week, st.Settings(), y, _cho_solve_691) for y in seasons}
    new = {y: daily.solve_season(by_day, y) for y in seasons}
    forecasts: Forecasts = {}
    weights, lags = {}, {}
    for name, inputs, solved, step in (
        (BASE, by_week, old, model.monday),
        ("daily", by_day, new, model.daily),
    ):
        xrapm, arms = weekly.xrapm_games(inputs, solved)
        cutoffs = [(w.season, w.cutoff) for w in inputs.weeks]
        snapshots = model.build_ratings(data, panel, cutoffs, seasons[-1], step)
        lags[name] = min(c - s.evidence_day for c, s in snapshots.items())
        kalman = weekly.kalman_games(inputs, snapshots)
        made = weekly.arm_forecasts(shared, arms, xrapm, kalman)
        forecasts[name] = made["xrapm4_kalman"]
        share = daily.past_weights(shared.pool, made["xrapm4"], made["kalman"])
        arms[weekly.KALMAN] = model.side_features(kalman)[0]
        forecasts[f"{name}_weighted"] = daily.weighted_forecast(shared, arms, xrapm, kalman, share)
        weights[f"{name}_weighted"] = {
            str(y): float(sum(held) / len(held))
            for y in seasons
            for held in ([share[g.game_id] for g in shared.pool if g.season == y],)
        }
    return Built(forecasts, weights, lags)


def cards(shared: fr.Shared, forecasts: Mapping[str, Mapping[int, Forecast]]) -> dict[str, Any]:
    dev = fr.scorecard(
        [g for g in shared.avail if g.season in DEV],
        forecasts,
        [*((k, BASE) for k in ARMS), *((k, "v10") for k in (BASE, *ARMS))],
    )
    five = weekly.support(shared, forecasts)
    five["minus_weekly"] = weekly.support(shared, {**forecasts, "v10": forecasts[BASE]})[
        "minus_v10"
    ]
    return {"dev": dev, "five_seasons": five}


def select(card: Mapping[str, Any]) -> str:
    """Daily unless it is worse by more than ``MARGIN``. Weights only if they gain that much."""

    def rmse(name: str) -> tuple[float, float]:
        parts = card["dev"]["dev"], card["five_seasons"]
        dev, five = (float(c["arms"][name]["margin_rmse"]) for c in parts)
        return dev, five

    def close(name: str, other: str) -> bool:
        return all(a <= b + MARGIN for a, b in zip(rmse(name), rmse(other), strict=True))

    chosen = "daily" if close("daily", BASE) else BASE
    weighted = f"{chosen}_weighted"
    if close(weighted, chosen) and rmse(weighted)[1] <= rmse(chosen)[1] - MARGIN:
        return weighted
    return chosen


def verdict(stress: Mapping[str, Any], name: str) -> dict[str, Any]:
    """The chosen arm against the weekly model on Gold and Silver together."""
    card = stress["combined"]
    pair = card["paired"][f"{name}_minus_{BASE}"]
    loss, base = (card["arms"][k]["win_log_loss"] for k in (name, BASE))
    held = loss <= base + 0.001
    return {
        "delta_rmse": pair["delta_rmse"],
        "ci95": pair["ci95"],
        "delta_log_loss": loss - base,
        "beats_weekly": pair["ci95"][1] < 0 and held,
        "may_replace_weekly": pair["delta_rmse"] <= 0.01 and pair["ci95"][1] <= 0.03 and held,
    }


def seal(
    output: Path,
    forecasts: Mapping[str, Mapping[int, Forecast]],
    record: dict[str, Any],
    issue: int = 862,
) -> dict[str, Any]:
    output.mkdir(parents=True)
    write(output / "predictions.json", {k: weekly._rows(f) for k, f in forecasts.items()})
    record = {
        "issue": issue,
        "tier": "retrospective_exposed",
        "prospective_claim": False,
        **record,
        "predictions_sha256": digest(output / "predictions.json"),
    }
    write(output / "results.json", record)
    return record


def _sealed(folder: Path) -> dict[str, dict[int, Sequence[float]]]:
    record = json.loads((folder / "results.json").read_text())
    if digest(folder / "predictions.json") != record["predictions_sha256"]:
        raise ValueError(f"{folder.name}: sealed predictions changed")
    stored = json.loads((folder / "predictions.json").read_text())
    return {arm: {int(k): v for k, v in rows.items()} for arm, rows in stored.items()}


def _reference(folder: Path, record: str) -> dict[int, Sequence[float]]:
    """#859's sealed forecasts, checked against its committed record."""
    if (folder / "results.json").read_bytes() != weekly.committed(record):
        raise ValueError(f"{folder.name} is not #859's committed run")
    return _sealed(folder)["xrapm4_kalman"]


def run_dev(paths: argparse.Namespace) -> dict[str, Any]:
    if paths.output.exists():
        raise FileExistsError(paths.output)
    tree = weekly.source_tree()
    shared = weekly.truncate(fr.load_shared(*[paths.cache] * 4), DEV[-1])
    built = build(shared, paths.data, paths.ratings, paths.panel)
    before = _reference(paths.pure, weekly.DEV_RECORD)
    parity = weekly.largest_gap(built.forecasts[BASE], before, "#859")
    v10, gap = weekly.control(shared, paths.suite, paths.core, weekly._sealed_v10(paths.v10))
    forecasts = {"v10": v10, **built.forecasts}
    card = cards(shared, forecasts)
    record = {
        "stage": "dev",
        "source_tree": tree,
        "last_season_loaded": max(g.season for g in shared.pool),
        "v10_largest_gap_to_sealed": gap,
        "weekly_largest_gap_to_859": parity,
        "smallest_days_from_evidence_to_game": built.smallest_lag,
        "mean_kalman_share": built.weights,
        "selected": select(card),
        **card,
    }
    return seal(paths.output, forecasts, record)


def check_dev(folder: Path, tree: str, shared: fr.Shared) -> tuple[str, dict[str, Any]]:
    """The choice, worked out again from sealed forecasts that match the committed record."""
    raw = (folder / "results.json").read_bytes()
    if raw != weekly.committed(DEV_RECORD):
        raise ValueError("the DEV record is not the committed one")
    record = json.loads(raw)
    if record["source_tree"] != tree:
        raise ValueError("the code changed after DEV was sealed")
    sealed = _sealed(folder)
    made = {arm: {k: Forecast(*v) for k, v in rows.items()} for arm, rows in sealed.items()}
    if select(cards(weekly.truncate(shared, DEV[-1]), made)) != record["selected"]:
        raise ValueError("the recorded choice does not follow from the sealed forecasts")
    return record["selected"], sealed


def run_stress(paths: argparse.Namespace) -> dict[str, Any]:
    if paths.output.exists():
        raise FileExistsError(paths.output)
    tree = weekly.source_tree()
    shared = fr.load_shared(*[paths.cache] * 4)
    name, before = check_dev(paths.dev, tree, shared)
    reference = _reference(paths.pure, "docs/research/m12-xrapm-pure-stress.json")
    built = build(shared, paths.data, paths.ratings, paths.panel)
    v10, gap = weekly.control(shared, paths.suite, paths.core, weekly._sealed_v10(paths.v10))
    scored = {"v10": v10, **built.forecasts}
    drift = max(weekly.largest_gap(f, before[k], f"{k} on DEV data") for k, f in scored.items())
    parity = weekly.largest_gap(built.forecasts[BASE], reference, "#859")
    rows = json.loads(paths.sealed.read_text())["rows"]
    gap = max(
        gap,
        weekly.largest_gap(v10, {r["game_id"]: r["forecasts"]["candidate"] for r in rows}, "v10"),
    )
    controls = {
        c: {r["game_id"]: Forecast(*r["forecasts"][c]) for r in rows} for c in compare.CONTROLS
    }
    stress = fr.scorecard(
        [g for g in shared.avail if g.season in STRESS],
        {**scored, **controls},
        [
            *((k, BASE) for k in ARMS),
            *((k, "v10") for k in (BASE, *ARMS)),
            *((k, c) for k in scored for c in compare.CONTROLS),
        ],
    )
    record = {
        "stage": "stress",
        "source_tree": tree,
        "dev_results_sha256": digest(paths.dev / "results.json"),
        "largest_change_to_dev_forecasts": drift,
        "v10_largest_gap_to_sealed": gap,
        "weekly_largest_gap_to_859": parity,
        "smallest_days_from_evidence_to_game": built.smallest_lag,
        "mean_kalman_share": built.weights,
        "selected": name,
        "verdict": None if name == BASE else verdict(stress, name),
        "gates": {k: compare.gates(stress, k) for k in scored},
        "stress": stress,
    }
    return seal(paths.output, scored, record)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    flags = ("cache", "data", "ratings", "panel", "suite", "core", "v10", "pure", "output")
    for command, more in (("dev", ()), ("stress", ("dev", "sealed"))):
        made = sub.add_parser(command)
        for flag in (*flags, *more):
            made.add_argument(f"--{flag}", type=Path, required=True)
    paths = parser.parse_args(argv)
    if paths.command == "dev":
        record = run_dev(paths)
        shown = {"dev": record["dev"]["dev"], "five": record["five_seasons"]}
    else:
        record = run_stress(paths)
        shown = {k: record["stress"][k] for k in ("gold", "silver", "combined")}
        print(record["verdict"])
    print("selected", record["selected"], "gaps", record["v10_largest_gap_to_sealed"],
          record["weekly_largest_gap_to_859"])  # fmt: skip
    for label, card in shown.items():
        print(label, {k: round(v["margin_rmse"], 4) for k, v in card["arms"].items()})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
