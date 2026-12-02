"""Chronological M9.2/M9.3 DARKO Kalman skill & aging ablation runner on 2018–25 box logs."""

from __future__ import annotations

import argparse
import json
import time
from collections.abc import Sequence
from dataclasses import asdict
from datetime import date
from pathlib import Path
from typing import Any

from bil.features.box import FEATURES, Appearance
from bil.models.darko.aging import (
    DEFAULT_AGE_LEDGER,
    fit_chronological_aging_curves,
    load_birthdates,
    summarize_aging_curves,
)
from bil.models.darko.kalman_skills import benchmark_kalman_skills, fit_kalman_params
from bil.models.expected_impact_outer import ADDENDUM, outer_logs
from bil.models.expected_impact_outer import parse_config as parse_addendum
from bil.models.spm_build import LOG_PINS, checked_logs

TRAIN_SEASONS = (2018, 2019, 2020, 2021, 2022)
EVAL_SEASONS = (2023, 2024)
TRAIN_CUTOFF = date(2023, 7, 1)
WARMUP_END = date(2019, 10, 1)
EVAL_START = date(2023, 10, 1)
EVAL_END = date(2025, 7, 1)


def load_2018_25_appearances(raw: Path) -> list[Appearance]:
    addendum = parse_addendum(ADDENDUM.read_text(encoding="utf-8"))
    apps: list[Appearance] = []
    for season in (*TRAIN_SEASONS, *EVAL_SEASONS):
        if season in LOG_PINS:
            rows, _ = checked_logs(raw, season)
        else:
            pin = addendum["box_logs"][str(season)]
            rows, _ = outer_logs(raw, season, pin)
        apps.extend(rows)
    return apps


def run_benchmark(
    raw: Path, output_json: Path, age_parquet: Path = DEFAULT_AGE_LEDGER
) -> dict[str, Any]:
    started = time.perf_counter()
    birthdates = load_birthdates(age_parquet)
    all_apps = load_2018_25_appearances(raw)
    train_apps = [a for a in all_apps if a.game_date < TRAIN_CUTOFF]

    # 1. Fit chronological aging curves strictly on < 2023-07-01.
    curves = fit_chronological_aging_curves(train_apps, birthdates, cutoff_date=TRAIN_CUTOFF)

    # 2. Fit Kalman params without aging (M9.2) and with aging (M9.3) strictly on < 2023-07-01.
    params_no_age = fit_kalman_params(
        train_apps, birthdates, score_after=WARMUP_END, aging_curves=None, maxiter=80
    )
    params_with_age = fit_kalman_params(
        train_apps, birthdates, score_after=WARMUP_END, aging_curves=curves, maxiter=80
    )

    # 3. Benchmark both strictly on held-out 2023-25.
    res_no_age = benchmark_kalman_skills(
        all_apps, params_no_age, birthdates, eval_start=EVAL_START, eval_end=EVAL_END
    )
    res_with_age = benchmark_kalman_skills(
        all_apps,
        params_with_age,
        birthdates,
        eval_start=EVAL_START,
        eval_end=EVAL_END,
        aging_curves=curves,
    )

    wins_vs_last10 = 0
    wins_vs_career = 0
    aging_nll_wins = 0
    aging_rmse_wins = 0
    per_feature: dict[str, dict[str, float]] = {}
    for feat in FEATURES:
        c = feat.code
        no_a = res_no_age[c]
        wi_a = res_with_age[c]
        if wi_a["kalman_w_rmse"] < wi_a["last10_w_rmse"]:
            wins_vs_last10 += 1
        if wi_a["kalman_w_rmse"] < wi_a["career_w_rmse"]:
            wins_vs_career += 1
        if wi_a["kalman_nll"] < no_a["kalman_nll"]:
            aging_nll_wins += 1
        if wi_a["kalman_w_rmse"] < no_a["kalman_w_rmse"]:
            aging_rmse_wins += 1
        per_feature[c] = {
            "kalman_no_age_nll": round(no_a["kalman_nll"], 5),
            "kalman_age_nll": round(wi_a["kalman_nll"], 5),
            "delta_age_nll": round(wi_a["kalman_nll"] - no_a["kalman_nll"], 5),
            "kalman_no_age_rmse": round(no_a["kalman_w_rmse"], 5),
            "kalman_age_rmse": round(wi_a["kalman_w_rmse"], 5),
            "career_rmse": round(wi_a["career_w_rmse"], 5),
            "last10_rmse": round(wi_a["last10_w_rmse"], 5),
            "kalman_age_z_var": round(wi_a["kalman_z_var"], 4),
            "scored_rows": int(wi_a["scored_rows"]),
        }

    payload = {
        "train_cutoff": TRAIN_CUTOFF.isoformat(),
        "eval_window": [EVAL_START.isoformat(), EVAL_END.isoformat()],
        "runtime_seconds": round(time.perf_counter() - started, 2),
        "summary": {
            "features": len(FEATURES),
            "kalman_age_beats_last10": wins_vs_last10,
            "kalman_age_beats_career": wins_vs_career,
            "aging_improves_nll": aging_nll_wins,
            "aging_improves_rmse": aging_rmse_wins,
        },
        "per_feature": per_feature,
        "aging_curves": summarize_aging_curves(curves),
        "params_no_age": {k: asdict(v) for k, v in params_no_age.items()},
        "params_with_age": {k: asdict(v) for k, v in params_with_age.items()},
    }
    output_json.parent.mkdir(parents=True, exist_ok=True)
    output_json.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return payload


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run M9.2/M9.3 DARKO skill & aging benchmark")
    parser.add_argument("raw", type=Path)
    parser.add_argument("output_json", type=Path)
    args = parser.parse_args(argv)
    out = run_benchmark(args.raw, args.output_json)
    print(
        json.dumps({"runtime_seconds": out["runtime_seconds"], "summary": out["summary"]}, indent=2)
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
