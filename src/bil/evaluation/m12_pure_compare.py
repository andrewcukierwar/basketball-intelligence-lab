"""Compare frozen v10, enhanced Pure, the Frontier ensemble and their combination (#781).

Enhanced Pure is v10 with only its six replica arms replaced by their v2 Plus descendants
(#810-#812, #815-#817); Frontier is the #814 ensemble. Development forecasts choose each arm
and each ensemble blend from games matured before the week; stress uses the development choice.
The combined forecast is a prior-only weekly blend. The decision is written without prices; ``close`` is a separate diagnostic on the sealed file.
"""

from __future__ import annotations

import argparse
import json
import math
from collections import Counter
from collections.abc import Mapping, Sequence
from itertools import groupby
from pathlib import Path
from typing import Any

import numpy as np

from bil.evaluation import m12_frontier as fr
from bil.evaluation import m12_frontier_ensemble as ensemble
from bil.evaluation import m12_pure_families as pure
from bil.evaluation.m12_panels import paired_bootstrap
from bil.evaluation.sub13_baseline import DEV, STRESS, Forecast
from bil.evaluation.sub13_consensus_eval import _load_m11_adapters
from bil.evaluation.sub13_development import digest, subset, write
from bil.evaluation.sub13_v4_eval import LINES_SHA256
from bil.models.sub13_consensus import CORE6_ARMS

FAMILY_OF_ARM = {
    "epm_v2": "epm",
    "xpm": "xpm",
    "darko_dpm": "darko",
    "openrapm": "openrapm",
    "ei_daily": "ei",
    "current_pulse": "pulse",
}
CONTROLS = ("ten", "ten_return", "matched")
FULL = ("core6", "xrapm", "sdv")


def plus_signals(games: Sequence[Any], plus: Path) -> tuple[dict[str, np.ndarray], dict[str, str]]:
    """Each Core6 arm's v2 signal, choosing the arm walk-forward on development.

    ``games`` is the shared order the runner saved its signals in. Replicas, the unselectable
    faithful rebuild and the superseded wrapper follow the family runner's own rule.
    """
    out, audit = {}, {}
    ids = [g.game_id for g in games]
    for arm in CORE6_ARMS:
        folder = plus / FAMILY_OF_ARM[arm]
        record = json.loads((folder / "results.json").read_text())
        for name in ("predictions.json", "signals.npz"):
            if digest(folder / name) != record[f"{name.split('.')[0]}_sha256"]:
                raise ValueError(f"{folder.name}: {name} digest mismatch")
        stored = json.loads((folder / "predictions.json").read_text())
        names = ["replica", *(n for n in record["variants"] if n != "native_replica")]
        with np.load(folder / "signals.npz", allow_pickle=False) as saved:
            if saved["game_id"].tolist() != ids:
                raise ValueError(f"{folder.name}: signals cover different games")
            signals = {n: saved[n] for n in names}
        values = {n: np.array([stored[n][str(i)] for i in ids]) for n in names}
        _, chosen = ensemble.walk_forward_choice(
            games, {n: v[:, 0] for n, v in values.items()}, {n: v[:, 1] for n, v in values.items()}
        )
        if {c for g, c in zip(games, chosen, strict=True) if g.season in STRESS} != {
            record["selected"]
        }:
            raise ValueError(f"{folder.name}: stress choice differs from the selection")
        out[arm] = np.array([signals[name][i] for i, name in enumerate(chosen)])
        audit[folder.name] = record["selected"]
    return out, audit


def walk_forward_blend(
    games: Sequence[Any], margins: Mapping[str, np.ndarray]
) -> tuple[np.ndarray, list[str]]:
    """#814's lowest-development-error rule, applied each week to matured games only.

    ``all10_equal`` serves until ``MIN_TRAIN`` development games have matured. Stress uses the
    choice made on all of development.
    """
    names = sorted(margins)
    stacked = np.array([margins[n] for n in names])
    y = np.array([g.margin for g in games], dtype=np.float64)
    known = np.array([g.known_ord for g in games])
    dev = np.array([g.season in DEV for g in games])
    out, chosen = np.empty(len(games)), [""] * len(games)
    for _, group in groupby(
        range(len(games)), key=lambda i: (games[i].season, games[i].week_monday_ord)
    ):
        idx = list(group)
        train = dev & (known < games[idx[0]].day.toordinal()) if dev[idx[0]] else dev
        name = "all10_equal"
        if int(train.sum()) >= ensemble.MIN_TRAIN:
            name = names[int(np.argmin(np.mean((stacked[:, train] - y[train]) ** 2, axis=1)))]
        out[idx] = margins[name][idx]
        for i in idx:
            chosen[i] = name
    return out, chosen


def gates(card: Mapping[str, Any], name: str) -> dict[str, Any]:
    """The #723 hurdles against the three controls on Gold and Silver."""
    out: dict[str, Any] = {}
    for cohort in ("gold", "silver"):
        arms = card[cohort]["arms"]
        cand = arms[name]
        for control in CONTROLS:
            boot = card[cohort]["paired"][f"{name}_minus_{control}"]
            checks = {
                "gain": boot["delta_rmse"] <= -max(0.05, 0.01 * arms[control]["margin_rmse"]),
                "interval": boot["ci95"][1] < 0.0,
                "log_loss": cand["win_log_loss"] <= arms[control]["win_log_loss"] + 0.001,
                "margin_bias": abs(cand["bias_pred_minus_actual"]) <= 1.0,
                "win_bias": abs(cand["win_bias"]) <= 0.02,
            }
            out[f"{cohort}:{control}"] = {**checks, "passed": all(checks.values())}
    return out


def run(
    cache: Path,
    suite_cache: Path,
    data: Path,
    fixture: Path,
    plus: Path,
    ensemble_dir: Path,
    sealed: Path,
    output: Path,
) -> dict[str, Any]:
    if output.exists():
        raise FileExistsError(output)
    shared = fr.load_shared(cache, cache, cache, cache)
    suite = pure.load_suite(suite_cache)
    games = sorted(shared.avail, key=lambda g: (g.day, g.game_id))
    adapters = _load_m11_adapters(data, fixture, sorted({g.season for g in games}))
    base = pure.signals(shared, suite, adapters)
    if games != list(shared.avail):
        raise ValueError("games are not in date order")
    upgraded, selected = plus_signals(games, plus)
    enhanced = {**base, **upgraded}

    frontier_record = json.loads((ensemble_dir / "results.json").read_text())
    if digest(ensemble_dir / "predictions.json") != frontier_record["predictions_sha256"]:
        raise ValueError("ensemble predictions digest mismatch")
    blends = {
        name: {int(k): Forecast(*v) for k, v in rows.items()}
        for name, rows in json.loads((ensemble_dir / "predictions.json").read_text()).items()
        if name.startswith("all10_")
    }
    _, blend_choice = walk_forward_blend(
        games, {n: np.array([f[g.game_id].margin for g in games]) for n, f in blends.items()}
    )
    if {c for g, c in zip(games, blend_choice, strict=True) if g.season in STRESS} != {
        frontier_record["selected"]
    }:
        raise ValueError("stress blend differs from the #814 selection")
    frontier = {g.game_id: blends[c][g.game_id] for g, c in zip(games, blend_choice, strict=True)}
    forecasts: dict[str, dict[int, Forecast]] = {
        "v10": pure.v10_head(shared, suite, pure.net(shared, base, FULL)),
        "enhanced": pure.v10_head(shared, suite, pure.net(shared, enhanced, FULL)),
        "frontier": frontier,
    }
    x = np.array([[forecasts[k][g.game_id].margin for k in ("enhanced", "frontier")]
                  for g in games])  # fmt: skip
    early = np.array([float(shared.gnum_map[g.game_id] <= ensemble.EARLY_GAMES) for g in games])
    margin, probability, weekly, _ = ensemble.blend(
        games, x, ("enhanced", "frontier"), "ridge", early
    )
    forecasts["combined"] = {
        g.game_id: Forecast(float(m), float(p))
        for g, m, p in zip(games, margin, probability, strict=True)
    }
    leave_out = {}
    for dropped in FULL:
        keep = tuple(f for f in FULL if f != dropped)
        leave_out[dropped] = pure.v10_head(shared, suite, pure.net(shared, enhanced, keep))
    forecasts.update({f"enhanced_without_{k}": v for k, v in leave_out.items()})

    stress_games = [g for g in games if g.season in STRESS]
    dev_games = [g for g in games if g.season in DEV]
    for row in json.loads(sealed.read_text())["rows"]:
        gap = abs(forecasts["v10"][row["game_id"]].margin - row["forecasts"]["candidate"][0])
        if gap > 1e-9:
            raise ValueError("v10 does not reproduce its sealed forecasts")
    controls = {
        name: {
            row["game_id"]: Forecast(*row["forecasts"][name])
            for row in json.loads(sealed.read_text())["rows"]
        }
        for name in CONTROLS
    }
    contrasts = [
        ("enhanced", "v10"),
        ("frontier", "v10"),
        ("combined", "v10"),
        ("combined", "enhanced"),
        ("combined", "frontier"),
        *((f"enhanced_without_{k}", "enhanced") for k in FULL),
    ]
    against_controls = [(n, c) for n in ("v10", "enhanced", "combined") for c in CONTROLS]
    stress = fr.scorecard(stress_games, {**forecasts, **controls}, contrasts + against_controls)
    dev = fr.scorecard(dev_games, forecasts, contrasts)
    arms = dev["dev"]["arms"]
    # Development-only rule: beat v10's RMSE with log loss no worse by more than 0.001.
    eligible = [
        n
        for n in ("enhanced", "combined")
        if arms[n]["margin_rmse"] < arms["v10"]["margin_rmse"]
        and arms[n]["win_log_loss"] <= arms["v10"]["win_log_loss"] + 0.001
    ]
    chosen = min(eligible, key=lambda n: arms[n]["margin_rmse"], default="v10")
    errors = np.array([[forecasts[n][g.game_id].margin - g.margin for g in games]
                       for n in ("v10", "enhanced", "frontier")])  # fmt: skip
    record = {
        "issue": 781,
        "tier": "retrospective_exposed",
        "prospective_claim": False,
        "plus_variants": selected,
        "frontier_dev_choices": dict(
            Counter(c for g, c in zip(games, blend_choice, strict=True) if g.season in DEV)
        ),
        "decision": "retain_v10" if chosen == "v10" else f"advance_{chosen}",
        "promoted": False,
        "final_blend_weights": dict(zip(("enhanced", "frontier"), weekly[-1].tolist())),
        "residual_correlation": {
            "order": ["v10", "enhanced", "frontier"],
            "matrix": np.corrcoef(errors).round(4).tolist(),
        },
        "support": {"stress_games": len(stress_games), "fallback_games": 0},
        "gates": {n: gates(stress, n) for n in ("v10", "enhanced", "combined")},
        "stress": stress,
        "dev": dev,
    }
    output.mkdir(parents=True)
    write(
        output / "predictions.json",
        {
            name: {str(k): [f.margin, f.probability] for k, f in subset(games, fc).items()}
            for name, fc in forecasts.items()
        },
    )
    record["predictions_sha256"] = digest(output / "predictions.json")
    write(output / "results.json", record)
    return record


def close(cache: Path, run_dir: Path, lines: Path) -> dict[str, Any]:
    """Post-decision closing-spread diagnostic on the sealed predictions. Never an input."""
    import duckdb

    record = json.loads((run_dir / "results.json").read_text())
    if digest(run_dir / "predictions.json") != record["predictions_sha256"]:
        raise ValueError("predictions digest mismatch")
    if digest(lines) != LINES_SHA256:
        raise ValueError("#671 lines digest mismatch")
    with duckdb.connect() as db:
        quotes = db.execute(
            "SELECT game_id, value FROM read_parquet(?) "
            "WHERE segment='regular' AND market='spread' AND phase='close'",
            [str(lines)],
        ).fetchall()
    spread = {int(k): -float(v) for k, v in quotes if v is not None and math.isfinite(float(v))}
    if len(spread) != len(quotes):
        raise ValueError("duplicate or invalid closing line")
    shared = fr.load_shared(cache, cache, cache, cache)
    saved = json.loads((run_dir / "predictions.json").read_text())
    out: dict[str, Any] = {"diagnostic_only": True, "decision": record["decision"], "scopes": {}}
    for period, rows in fr.scopes([g for g in shared.avail if g.season in STRESS]).items():
        covered = [g for g in rows if g.game_id in spread]
        y = np.array([g.margin for g in covered], dtype=np.float64)
        market = np.array([spread[g.game_id] for g in covered])
        weeks = np.array([g.week_monday_ord for g in covered], dtype=np.int64)
        out["scopes"][period] = {
            "games": len(covered),
            "missing": len(rows) - len(covered),
            "close_rmse": float(np.sqrt(np.mean((y - market) ** 2))),
            "minus_close": {
                name: dict(
                    paired_bootstrap(
                        y,
                        np.array([saved[name][str(g.game_id)][0] for g in covered]),
                        market,
                        weeks,
                        draws=10000,
                        seed=535,
                    )
                )
                for name in ("v10", "enhanced", "frontier", "combined")
            },
        }
    write(run_dir / "close.json", out)
    return out


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    build = sub.add_parser("run")
    for flag in ("cache", "suite", "data", "fixture", "plus", "ensemble", "sealed", "output"):
        build.add_argument(f"--{flag}", type=Path, required=True)
    after = sub.add_parser("close")
    for flag in ("cache", "run", "lines"):
        after.add_argument(f"--{flag}", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.command == "close":
        report = close(args.cache, args.run, args.lines)
        combined = report["scopes"]["combined"]
        print(
            combined["close_rmse"], {k: v["delta_rmse"] for k, v in combined["minus_close"].items()}
        )
        return 0
    record = run(
        args.cache,
        args.suite,
        args.data,
        args.fixture,
        args.plus,
        args.ensemble,
        args.sealed,
        args.output,
    )
    print(record["decision"])
    for period in ("dev",):
        print({k: round(v["margin_rmse"], 4) for k, v in record["dev"][period]["arms"].items()})
    print({k: round(v["margin_rmse"], 4) for k, v in record["stress"]["combined"]["arms"].items()})
    print({n: sum(g["passed"] for g in v.values()) for n, v in record["gates"].items()})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
