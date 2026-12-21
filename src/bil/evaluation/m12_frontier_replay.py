"""Replay the ten arms and the frozen Ten on identical Return-EB-v6 minutes (#767).

Player ratings, frozen calibration heads and frozen ensemble weights are unchanged. The
study then moves every arm to the common context head, so the waterfall separates minutes
from context and calibration. No refit, data expansion, realized participant or market
input enters a forecast.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np

from bil.evaluation import m12_frontier as fr
from bil.evaluation import m12_reference as ref
from bil.evaluation import sub13_baseline as baseline
from bil.evaluation.m11 import calibrate
from bil.evaluation.m11_ratings import checked_snapshot
from bil.evaluation.sub13_baseline import STRESS, Forecast
from bil.evaluation.sub13_consensus_eval import _load_m11_adapters
from bil.evaluation.sub13_development import digest, write
from bil.evaluation.sub13_reference import _Game, _raw, matched_reference
from bil.evaluation.sub13_v4_eval import _minute_summary
from bil.models import m12_direct_margin_v2 as v2
from bil.models.team_outcomes import BoxIndex

# Sealed v10 (#756) stress predictions: original Ten, Ten + Return, matched and v10.
V10_PREDICTIONS_SHA256 = "d11127f8265ccff52677cda74734213231325c039684c5fbf2c2dd37432627cb"


def _sealed(path: Path) -> dict[str, dict[int, Forecast]]:
    if digest(path) != V10_PREDICTIONS_SHA256:
        raise ValueError("sealed v10 predictions digest mismatch")
    out: dict[str, dict[int, Forecast]] = {}
    for row in json.loads(path.read_text())["rows"]:
        for name in ("ten", "ten_return", "matched", "candidate"):
            out.setdefault(name, {})[row["game_id"]] = Forecast(*row["forecasts"][name])
    out["v10"] = out.pop("candidate")
    return out


def cold_share(shared: fr.Shared, adapter: Any) -> float:
    """Share of projected 2021-25 minutes given to players the arm cannot rate."""
    missing = total = 0.0
    seen: dict[tuple[int, object], set[int]] = {}
    for g in shared.avail:
        key = (g.season, g.day)
        if key not in seen:
            snapshot = checked_snapshot(adapter, g.season, g.day)
            seen[key] = set(snapshot.player_id.tolist())
        for team in (g.home_team, g.away_team):
            for player, value in shared.minutes[g.game_id, team].items():
                total += value
                missing += 0.0 if player in seen[key] else value
    return missing / total


def run(
    data: Path,
    ratings_csv: Path,
    fixture_dir: Path,
    panel_cache: Path,
    cache: Path,
    sealed_predictions: Path,
    output: Path,
) -> dict[str, Any]:
    if output.exists():
        raise FileExistsError(output)
    shared = fr.load_shared(cache, data, ratings_csv, panel_cache)
    stress = [g for g in shared.pool if g.season in STRESS]
    sealed = _sealed(sealed_predictions)

    fixture = ref.read_fixture(fixture_dir)
    manifest, rows = fixture.manifest, fixture.games
    del fixture
    pace = float(manifest["pace"])
    coef = manifest["weights"]["game_weights"]["all"]
    members = tuple(manifest["weights"]["members"]["all"])
    _, sigma = baseline.stress_controls(fixture_dir, stress)
    regular = ~rows["playoff"]
    frozen: dict[str, dict[int, Forecast]] = {}
    for name in members:
        frozen[f"{name}_pure39"] = {
            int(g): Forecast(float(m), float(p))
            for g, m, p in zip(
                rows["game_id"][regular],
                rows[f"projected_{name}"][regular],
                rows[f"projected_prob_{name}"][regular],
                strict=True,
            )
        }

    stress_minutes = {
        (g.game_id, team): shared.minutes[g.game_id, team]
        for g in stress
        for team in (g.home_team, g.away_team)
    }
    # matched_reference first replays pure39 per game and fails on any mismatch.
    frozen["ten_v6"] = baseline.normal_forecasts(
        matched_reference(data, fixture_dir, stress_minutes), sigma
    )
    adapters = _load_m11_adapters(data, fixture_dir, sorted({g.season for g in shared.avail}))
    frozen_games = [_Game(g.game_id, g.season, g.day, g.home_team, g.away_team) for g in stress]
    for name in members:
        raw = _raw(frozen_games, stress_minutes, adapters[name], pace)
        # The same frozen head gives margin and probability as on the original minutes.
        margins, probabilities = calibrate(raw, manifest["heads"]["projected"][name])
        frozen[f"{name}_v6"] = {
            g.game_id: Forecast(float(m), float(p))
            for g, m, p in zip(stress, margins, probabilities, strict=True)
        }

    digest_before = fr.shared_digest(shared)
    signals = {}
    for name in members:
        signals[name] = fr.arm_signal(shared, adapters[name], name)
        if fr.shared_digest(shared) != digest_before:
            raise ValueError(f"{name}: shared inputs changed while building its signal")
    zero = {name: (np.zeros(len(shared.avail)),) for name in members}
    intercept = ref.ensemble_prediction(None, zero, coef, members)
    signals["ten"] = (
        ref.ensemble_prediction(
            None, {n: (signals[n] * pace / 100.0,) for n in members}, coef, members
        )
        - intercept
    )
    common = {}
    for name, signal in signals.items():
        common[f"{name}_common"] = fr.forecast(shared, signal)
        if fr.shared_digest(shared) != digest_before:
            raise ValueError(f"{name}: shared inputs changed while fitting")

    all_games = shared.avail
    stress_fc = {**{k: v for k, v in sealed.items()}, **frozen, **common}
    contrasts = [
        ("ten_return", "ten"),
        ("matched", "ten_return"),
        ("ten_v6", "matched"),
        ("ten_common", "ten_v6"),
        ("v10", "ten_common"),
        *((f"{n}_v6", f"{n}_pure39") for n in members),
        *((f"{n}_common", "ten_common") for n in members),
    ]
    dev_games = [g for g in all_games if g.season in baseline.DEV]
    _, logs, _ = v2.load_extended_games_and_logs(data, list(range(2020, 2026)))
    index = BoxIndex.build(logs)
    record = {
        "issue": 767,
        "tier": "retrospective_exposed",
        "prospective_claim": False,
        "shared_inputs_sha256": digest_before,
        "sealed_predictions_sha256": V10_PREDICTIONS_SHA256,
        "minute_errors": {
            "dev": _minute_summary(dev_games, shared.minutes, index),
            "combined": _minute_summary(stress, shared.minutes, index),
        },
        "support": {"stress_games": len(stress), "dev_games": len(dev_games)},
        "cold_minute_share": {n: cold_share(shared, adapters[n]) for n in members},
        "stress": fr.scorecard(stress, stress_fc, contrasts),
        "dev_common": fr.scorecard(
            dev_games, common, [(f"{n}_common", "ten_common") for n in members]
        ),
    }
    output.mkdir(parents=True)
    private = {
        name: {str(k): [f.margin, f.probability] for k, f in fc.items()}
        for name, fc in {**common, **{k: v for k, v in frozen.items() if k.endswith("_v6")}}.items()
    }
    write(output / "predictions.json", private)
    record["predictions_sha256"] = hashlib.sha256(
        (output / "predictions.json").read_bytes()
    ).hexdigest()
    write(output / "results.json", record)
    return record


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("data", "ratings", "fixture", "panel-cache", "cache", "sealed", "output"):
        parser.add_argument(f"--{flag}", type=Path, required=True)
    args = parser.parse_args(argv)
    record = run(
        args.data,
        args.ratings,
        args.fixture,
        args.panel_cache,
        args.cache,
        args.sealed,
        args.output,
    )
    combined = record["stress"]["combined"]["arms"]
    print(json.dumps({k: round(v["margin_rmse"], 4) for k, v in combined.items()}, indent=1))
    print(record["minute_errors"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
