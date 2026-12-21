"""Build and benchmark the ten prespecified Plus families (#769-#778).

``VARIANTS`` is the whole search: four variants per family, fixed before any score. Each
family selects on development (2021-23) only and then scores the unchanged replica and
its selected variant on stress once. All ratings and predictions are retrospective.
"""

from __future__ import annotations

import argparse
import json
import time
from collections.abc import Mapping, Sequence
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np

from bil.evaluation import m12_frontier as fr
from bil.evaluation import m12_player_scorecard as player
from bil.evaluation.sub13_baseline import DEV, STRESS, Forecast
from bil.evaluation.sub13_consensus_eval import _load_m11_adapters
from bil.evaluation.sub13_development import digest, metrics, subset, write
from bil.models.m12_plus import History, PlusRatings, Spec, load_possessions
from bil.models.rapm.multiseason import _git_head

FAMILIES = {
    "epm": "epm_v2",
    "xpm": "xpm",
    "darko": "darko_dpm",
    "openrapm": "openrapm",
    "ei": "ei_daily",
    "pulse": "current_pulse",
    "lebron": "lebron",
    "bpm": "bpm_bpm2",
    "pipm": "pipm_classic",
    "arc": "arc",
}
ISSUES = {"epm": 769, "xpm": 770, "darko": 771, "openrapm": 772, "ei": 773,
          "pulse": 774, "lebron": 775, "bpm": 776, "pipm": 777, "arc": 778}  # fmt: skip

_UPDATE = Spec(update=True)
VARIANTS: dict[str, dict[str, Spec]] = {
    "epm": {
        "update": _UPDATE,
        "asymmetric_od": Spec(update=True, lam_o=12000.0, lam_d=24000.0),
        "tracking_prior": Spec(update=True, features="track"),
        "skill_prior": Spec(update=True, features="box"),
    },
    "xpm": {
        "luck_target": Spec(update=True, luck=True),
        "feature_history": Spec(update=True, opening_weight=0.5),
        "nonlinear": Spec(update=True, features="box_nl"),
        "luck_nonlinear": Spec(update=True, luck=True, features="box_nl"),
    },
    "darko": {
        "aging": Spec(update=True, aging=0.5),
        "role_transition": Spec(update=True, reset=0.25, adaptive=0.5),
        "long_history": Spec(update=True, half_life_days=365.0),
        "aging_role": Spec(update=True, aging=0.5, reset=0.25, adaptive=0.5),
    },
    "openrapm": {
        "luck_target": Spec(update=True, luck=True),
        "temporal_weight": Spec(update=True, half_life_days=180.0),
        "adaptive_shrinkage": Spec(update=True, adaptive=0.5),
        "team_hierarchy": Spec(update=True, team_lam=2000.0),
    },
    "ei": {
        "recency_90": Spec(update=True, half_life_days=90.0),
        "recency_365": Spec(update=True, half_life_days=365.0),
        "box_information": Spec(features="box"),
        "update_box": Spec(update=True, features="box"),
    },
    "pulse": {
        "long_run_prior": Spec(opening_weight=0.5),
        "responsive": Spec(update=True, lam_o=8000.0, lam_d=8000.0),
        "role_detection": Spec(update=True, adaptive=0.25),
        "post_trade_reset": Spec(update=True, reset=0.5),
    },
    "lebron": {
        "luck_target": Spec(update=True, luck=True),
        "role_prior": Spec(update=True, features="box"),
        "lineup_context": Spec(update=True, team_lam=2000.0),
        "replacement": Spec(update=True, replacement=True),
    },
    "bpm": {
        "refit_box": Spec(features="box"),
        "refit_interactions": Spec(features="box_nl"),
        "update_interactions": Spec(update=True, features="box_nl"),
        "update": _UPDATE,
    },
    "pipm": {
        "luck_target": Spec(update=True, luck=True),
        "possession_prior": _UPDATE,
        "recency": Spec(update=True, half_life_days=180.0),
        "luck_recency": Spec(update=True, luck=True, half_life_days=180.0),
    },
    "arc": {
        "extended_history": Spec(update=True, half_life_days=365.0),
        "calibrated": Spec(scale=True),
        "calibrated_update": Spec(update=True, scale=True),
        "update": _UPDATE,
    },
}


def select_variant(dev: Mapping[str, Mapping[str, float]]) -> str:
    """Development-only advance rule of the protocol; ``replica`` means retain."""
    base = dev["replica"]
    eligible = [
        name
        for name, stats in dev.items()
        if name != "replica"
        and stats["margin_rmse"] < base["margin_rmse"]
        and stats["win_log_loss"] <= base["win_log_loss"] + 0.001
    ]
    return min(
        eligible,
        key=lambda n: (dev[n]["margin_rmse"], dev[n]["win_log_loss"]),
        default="replica",
    )


def _export_ratings(path: Path, adapter: Any, days: Sequence[tuple[int, date]]) -> None:
    import duckdb

    columns: dict[str, list[np.ndarray]] = {k: [] for k in ("season", "day", "player", "o", "d")}
    for season, day in days:
        snap = adapter.snapshot(season, day)
        n = snap.player_id.size
        columns["season"].append(np.full(n, season))
        columns["day"].append(np.full(n, day.toordinal()))
        columns["player"].append(snap.player_id)
        columns["o"].append(snap.o_impact)
        columns["d"].append(snap.d_impact)
    data = {k: np.concatenate(v) for k, v in columns.items()}
    with duckdb.connect() as db:
        db.register("r", data)
        db.execute(f"COPY r TO '{path}' (FORMAT parquet)")  # noqa: S608 - private output path


def run_family(
    family: str,
    shared: fr.Shared,
    adapter: Any,
    possessions: Any,
    history: History,
    panel: player.Panel,
    references: Mapping[str, Mapping[int, Forecast]],
    output: Path,
) -> dict[str, Any]:
    arm = FAMILIES[family]
    started = time.monotonic()
    days = sorted({(g.season, g.day) for g in shared.avail})
    adapters: dict[str, Any] = {"replica": adapter}
    for name, spec in VARIANTS[family].items():
        plus = PlusRatings(f"{family}_plus_{name}", adapter, spec, possessions, history, days)
        plus.fit()
        adapters[name] = plus
    forecasts = {
        name: fr.forecast(shared, fr.arm_signal(shared, a, a.model_id))
        for name, a in adapters.items()
    }
    dev_games = [g for g in shared.avail if g.season in DEV]
    stress_games = [g for g in shared.avail if g.season in STRESS]
    dev = {
        name: {
            k: float(metrics(dev_games, subset(dev_games, fc))[k])
            for k in ("margin_rmse", "margin_mae", "win_log_loss", "win_brier")
        }
        for name, fc in forecasts.items()
    }
    chosen = select_variant(dev)
    # Stress: the replica and the development-selected variant only.
    scored = {"replica": forecasts["replica"], "plus": forecasts[chosen]}
    stress = fr.scorecard(
        stress_games,
        {**scored, "ten": references["ten_common"], "v10": references["v10"]},
        [("plus", "replica"), ("plus", "ten"), ("plus", "v10")],
    )
    dev_card = fr.scorecard(dev_games, scored, [("plus", "replica")])
    all_games = shared.avail
    errors = {
        name: np.array([fc[g.game_id].margin - g.margin for g in all_games])
        for name, fc in {
            "plus": forecasts[chosen],
            "replica": forecasts["replica"],
            "ten": references["ten_common"],
            "v10": references["v10"],
        }.items()
        if all(g.game_id in fc for g in all_games)
    }
    correlation = {
        name: float(np.corrcoef(errors["plus"], e)[0, 1])
        for name, e in errors.items()
        if name != "plus"
    }
    players = {"replica": adapters["replica"], "plus": adapters[chosen]}
    cards = player.score(panel, players, [("plus", "replica")])
    record = {
        "issue": ISSUES[family],
        "family": family,
        "replica_arm": arm,
        "tier": "retrospective_exposed",
        "prospective_claim": False,
        "data_only_refresh": "not applicable: the frozen export already uses data to each origin",
        "variants_tried": len(VARIANTS[family]),
        "abandoned_variants": 4 if family == "epm" else 0,
        "dev_search": dev,
        "selected": chosen,
        "decision": "retain_replica" if chosen == "replica" else "advance_plus",
        "dev": dev_card,
        "stress": stress,
        "players": cards,
        "residual_correlation_with_plus": correlation,
        "runtime_seconds": round(time.monotonic() - started, 1),
    }
    output.mkdir(parents=True)
    write(
        output / "predictions.json",
        {
            name: {str(k): [f.margin, f.probability] for k, f in fc.items()}
            for name, fc in forecasts.items()
        },
    )
    _export_ratings(output / "ratings.parquet", adapters[chosen], days)
    record["predictions_sha256"] = digest(output / "predictions.json")
    record["ratings_sha256"] = digest(output / "ratings.parquet")
    write(output / "results.json", record)
    return record


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("data", "fixture", "cache", "replay", "sealed", "output"):
        parser.add_argument(f"--{flag}", type=Path, required=True)
    parser.add_argument("--families", nargs="+", choices=list(FAMILIES), default=list(FAMILIES))
    args = parser.parse_args(argv)
    commit, clean = _git_head()
    if not clean:
        raise ValueError("worktree is dirty; commit the variant list before scoring")
    if not args.cache.exists():
        raise ValueError("build the shared cache with m12_frontier_replay first")
    shared = fr.load_shared(args.cache, args.data, args.cache, args.cache)
    replay = json.loads((args.replay / "predictions.json").read_text())
    references = {
        "ten_common": {int(k): Forecast(*v) for k, v in replay["ten_common"].items()},
        "v10": {
            row["game_id"]: Forecast(*row["forecasts"]["candidate"])
            for row in json.loads(args.sealed.read_text())["rows"]
        },
    }
    adapters = _load_m11_adapters(args.data, args.fixture, sorted({g.season for g in shared.avail}))
    possessions = load_possessions(args.data)
    history = History(args.data)
    panel = player.build_panel(args.data)
    for family in args.families:
        record = run_family(
            family,
            shared,
            adapters[FAMILIES[family]],
            possessions,
            history,
            panel,
            references,
            args.output / family,
        )
        write(args.output / family / "commit.json", {"commit": commit})
        print(
            family,
            record["selected"],
            {k: round(v["margin_rmse"], 4) for k, v in record["dev_search"].items()},
            record["runtime_seconds"],
            flush=True,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
