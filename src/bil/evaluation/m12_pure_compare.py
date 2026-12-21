"""Compare frozen v10, enhanced Pure, the Frontier ensemble and their combination (#781).

Enhanced Pure is v10 with only its six replica arms replaced by their Plus descendants.
Development forecasts choose each Plus variant from games matured before the week; stress
uses the development choice. The combined forecast is a prior-only weekly blend. The
decision is written without prices; ``close`` is a separate diagnostic on the sealed file.
"""

from __future__ import annotations

import argparse
import json
import math
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np

from bil.evaluation import m12_frontier as fr
from bil.evaluation import m12_frontier_ensemble as ensemble
from bil.evaluation import m12_pure_families as pure
from bil.evaluation.m12_panels import paired_bootstrap
from bil.evaluation.m12_plus_eval import VARIANTS
from bil.evaluation.sub13_baseline import DEV, STRESS, Forecast
from bil.evaluation.sub13_consensus_eval import _load_m11_adapters
from bil.evaluation.sub13_development import digest, subset, write
from bil.evaluation.sub13_v4_eval import LINES_SHA256
from bil.models.m12_plus import History, PlusRatings, load_possessions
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


def plus_signals(
    shared: fr.Shared, games: Sequence[Any], data: Path, plus: Path, adapters: Mapping[str, Any]
) -> tuple[dict[str, np.ndarray], dict[str, Any]]:
    """Each Core6 arm's Plus signal, choosing the variant walk-forward on development."""
    possessions, history = load_possessions(data), History(data)
    days = sorted({(g.season, g.day) for g in shared.avail})
    position = {g.game_id: i for i, g in enumerate(shared.avail)}
    order = np.array([position[g.game_id] for g in games])
    out, audit = {}, {}
    for arm in CORE6_ARMS:
        family = FAMILY_OF_ARM[arm]
        record = json.loads((plus / family / "results.json").read_text())
        stored = json.loads((plus / family / "predictions.json").read_text())
        variants = {"replica": fr.arm_signal(shared, adapters[arm], arm)}
        for name, spec in VARIANTS[family].items():
            rating = PlusRatings(
                f"{family}_plus_{name}", adapters[arm], spec, possessions, history, days
            )
            rating.fit()
            variants[name] = fr.arm_signal(shared, rating, rating.model_id)
        margins, probabilities = {}, {}
        for name, signal in variants.items():
            fc = fr.forecast(shared, signal)
            margins[name] = np.array([fc[g.game_id].margin for g in games])
            probabilities[name] = np.array([fc[g.game_id].probability for g in games])
            saved = np.array([stored[name][str(g.game_id)][0] for g in games])
            if float(np.max(np.abs(saved - margins[name]))) > 1e-8:
                raise ValueError(f"{family}/{name}: does not reproduce its sealed forecasts")
        _, chosen = ensemble.walk_forward_choice(games, margins, probabilities)
        if {c for g, c in zip(games, chosen, strict=True) if g.season in STRESS} != {
            record["selected"]
        }:
            raise ValueError(f"{family}: stress choice differs from the development selection")
        signal = np.empty(len(shared.avail))
        for i, name in zip(order.tolist(), chosen, strict=True):
            signal[i] = variants[name][i]
        out[arm] = signal
        audit[family] = record["selected"]
    return out, audit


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
    upgraded, selected = plus_signals(shared, games, data, plus, adapters)
    enhanced = {**base, **upgraded}

    record_779 = json.loads((ensemble_dir / "results.json").read_text())
    if digest(ensemble_dir / "predictions.json") != record_779["predictions_sha256"]:
        raise ValueError("ensemble predictions digest mismatch")
    frontier = {
        int(k): Forecast(*v)
        for k, v in json.loads((ensemble_dir / "predictions.json").read_text())[
            record_779["selected"]
        ].items()
    }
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
