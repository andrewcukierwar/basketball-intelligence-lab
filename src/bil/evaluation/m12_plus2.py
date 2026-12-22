"""Score one estimator-native Plus v2 family on the common game and player scorecards.

Selection reads development only. Stress is then scored for the replica, the v1 wrapper's
selection, the native rebuild, the data refresh and the selected variant. Ratings and
predictions stay private. Everything is ``retrospective_exposed``.
"""

from __future__ import annotations

import argparse
import importlib
import json
import time
from collections.abc import Sequence
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np

from bil.evaluation import m12_frontier as fr
from bil.evaluation import m12_player_scorecard as player
from bil.evaluation.m12_plus_eval import FAMILIES, VARIANTS, select_variant
from bil.evaluation.sub13_baseline import DEV, STRESS, Forecast
from bil.evaluation.sub13_consensus_eval import _load_m11_adapters
from bil.evaluation.sub13_development import digest, metrics, subset, write
from bil.models.m12_plus import History, PlusRatings, load_possessions
from bil.models.plus2.data import Players
from bil.models.plus2.data import load_possessions as load_panel
from bil.models.rapm.multiseason import _git_head

ISSUES = {"epm": 810, "xpm": 811, "darko": 812, "openrapm": 815, "ei": 816,
          "pulse": 817, "lebron": 818, "bpm": 813, "arc": 813, "pipm": 819}  # fmt: skip
CONTROLS = ("native_replica", "data_refresh")
#: extra correlation with xRAPM, over the replica's own, that is flagged as clone drift
CLONE_MARGIN = 0.0


def _load(path: Path) -> dict[str, dict[int, Forecast]]:
    return {
        name: {int(k): Forecast(*v) for k, v in values.items()}
        for name, values in json.loads(path.read_text()).items()
    }


def export_ratings(path: Path, adapter: Any, days: Sequence[tuple[int, date]]) -> None:
    """Every origin's table. Player 0 is the value served for anyone the table omits."""
    import duckdb

    parts: dict[str, list[Any]] = {k: [] for k in ("season", "day", "player", "o", "d")}
    for season, day in days:
        snap = adapter.snapshot(season, day)
        n = snap.player_id.size + 1
        parts["season"].append(np.full(n, season))
        parts["day"].append(np.full(n, day.toordinal()))
        parts["player"].append(np.r_[0, snap.player_id])
        parts["o"].append(np.r_[snap.cold[0], snap.o_impact])
        parts["d"].append(np.r_[snap.cold[1], snap.d_impact])
    table = {k: np.concatenate(v) for k, v in parts.items()}
    with duckdb.connect() as db:
        db.register("r", table)
        db.execute(f"COPY r TO '{path}' (FORMAT parquet)")  # noqa: S608 - private output path


def run(
    family: str,
    cache: Path,
    data: Path,
    fixture: Path,
    panel_dir: Path,
    plus_v1: Path,
    references: Path,
    xrapm: Path,
    output: Path,
) -> dict[str, Any]:
    if output.exists():
        raise FileExistsError(output)
    started = time.monotonic()
    module = importlib.import_module(f"bil.models.plus2.{family}")
    shared = fr.load_shared(cache, cache, cache, cache)
    panel = load_panel(panel_dir)
    variants, audit = module.build(panel, Players(data, panel))
    games = shared.avail
    seasons = sorted({g.season for g in games})
    days = sorted({(g.season, g.day) for g in games})
    replica = _load_m11_adapters(data, fixture, seasons)[FAMILIES[family]]
    adapters: dict[str, Any] = {"replica": replica, **variants}
    record_v1 = json.loads((plus_v1 / family / "results.json").read_text())
    wrapper_name = record_v1["selected"]
    if wrapper_name != "replica":
        wrapper = PlusRatings(
            f"{family}_plus_{wrapper_name}", replica, VARIANTS[family][wrapper_name],
            load_possessions(data), History(data), days,
        )  # fmt: skip
        wrapper.fit()
        adapters["wrapper_v1"] = wrapper
    signals = {name: fr.arm_signal(shared, a, a.model_id) for name, a in adapters.items()}
    forecasts = {name: fr.forecast(shared, signal) for name, signal in signals.items()}
    with np.load(xrapm, allow_pickle=False) as saved:
        if saved["game_id"].tolist() != [g.game_id for g in games]:
            raise ValueError("xRAPM signal covers different games")
        other_signal = saved["signal"]
    clone = {
        name: {
            "with_xrapm_v10": float(np.corrcoef(signal, other_signal)[0, 1]),
            "with_replica": float(np.corrcoef(signal, signals["replica"])[0, 1]),
        }
        for name, signal in signals.items()
    }
    base = clone["replica"]["with_xrapm_v10"]
    drift = [n for n in variants if clone[n]["with_xrapm_v10"] > base + CLONE_MARGIN]
    dev_games = [g for g in games if g.season in DEV]
    stress_games = [g for g in games if g.season in STRESS]
    dev = {
        name: {
            k: float(metrics(dev_games, subset(dev_games, fc))[k])
            for k in ("margin_rmse", "margin_mae", "win_log_loss", "win_brier")
        }
        for name, fc in forecasts.items()
    }
    selectable = {n: s for n, s in dev.items() if n not in ("native_replica", "wrapper_v1")}
    chosen = select_variant(selectable)
    reported = ["replica", *(n for n in ("wrapper_v1", *CONTROLS) if n in adapters)]
    if chosen not in reported:
        reported.append(chosen)
    other = _load(references)
    refs = {"ten": other["ten_common"], "v10": other["v10"]}
    scored = {**{n: forecasts[n] for n in reported}, **refs}
    against = sorted({"replica", "ten", "v10", *(["wrapper_v1"] if "wrapper_v1" in scored else [])})
    contrasts = [(chosen, r) for r in against if r != chosen]
    stress = fr.scorecard(stress_games, scored, contrasts)
    dev_card = fr.scorecard(
        dev_games, {n: forecasts[n] for n in forecasts}, [(n, "replica") for n in variants]
    )
    errors = {
        name: np.array([fc[g.game_id].margin - g.margin for g in games])
        for name, fc in scored.items()
    }
    correlation = {
        name: float(np.corrcoef(errors[chosen], e)[0, 1])
        for name, e in errors.items()
        if name != chosen
    }
    cards = player.score(
        player.build_panel(data),
        {n: adapters[n] for n in reported},
        [(chosen, "replica")] if chosen != "replica" else [],
    )
    output.mkdir(parents=True)
    write(
        output / "predictions.json",
        {
            name: {str(k): [f.margin, f.probability] for k, f in subset(games, fc).items()}
            for name, fc in forecasts.items()
        },
    )
    # every arm's game signal, so #781 can choose arms walk-forward on development
    arrays: dict[str, Any] = {"game_id": np.array([g.game_id for g in games]), **signals}
    np.savez(output / "signals.npz", **arrays)
    if chosen != "replica":
        export_ratings(output / "ratings.parquet", adapters[chosen], days)
    record = {
        "issue": ISSUES[family],
        "family": family,
        "tier": "retrospective_exposed",
        "prospective_claim": False,
        "selected": chosen,
        "decision": "retain_replica" if chosen == "replica" else f"advance_{chosen}",
        "variants": list(variants),
        "audit": audit,
        "rating_hashes": {n: a.config_hash for n, a in variants.items()},
        "dev": dev,
        "dev_card": dev_card,
        "stress": stress,
        "error_correlation": correlation,
        "signal_correlation": clone,
        "closer_to_xrapm_than_replica": drift,
        "players": cards,
        "predictions_sha256": digest(output / "predictions.json"),
        "signals_sha256": digest(output / "signals.npz"),
        "commit": _git_head(),
        "runtime_seconds": time.monotonic() - started,
    }
    write(output / "results.json", record)
    return record


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--family", required=True)
    for flag in ("cache", "data", "fixture", "panel", "plus-v1", "references", "xrapm", "output"):
        parser.add_argument(f"--{flag}", type=Path, required=True)
    args = parser.parse_args(argv)
    record = run(
        args.family, args.cache, args.data, args.fixture, args.panel,
        args.plus_v1, args.references, args.xrapm, args.output,
    )  # fmt: skip
    print(record["family"], record["decision"], json.dumps(record["audit"].get("tuned")))
    print("dev", {k: round(v["margin_rmse"], 4) for k, v in record["dev"].items()})
    arms = record["stress"]["combined"]["arms"]
    print("stress", {k: round(v["margin_rmse"], 4) for k, v in arms.items()})
    print("slope", {k: round(v["calibration_slope"], 3) for k, v in arms.items()})
    print("corr", {k: round(v, 4) for k, v in record["error_correlation"].items()})
    print("signal", {k: {a: round(b, 3) for a, b in v.items()} for k, v in record["signal_correlation"].items()})  # noqa: E501  # fmt: skip
    for name, value in record["dev_card"]["dev"]["paired"].items():
        print(name, round(value["delta_rmse"], 4), [round(c, 4) for c in value["ci95"]])
    print("seconds", round(record["runtime_seconds"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
