"""Export daily rating components through the existing M9.6 replay in a dedicated process."""

from __future__ import annotations

import argparse
import json
import subprocess
import time
from collections.abc import Callable
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from types import FunctionType
from typing import Any, cast

import numpy as np

from bil.data.pilot_sources import sha256_file
from bil.evaluation.m11_inputs import RESEARCH, load_rows, read, verify_cache, verify_silver_logs
from bil.models.darko import validation
from bil.models.darko.aging import load_birthdates
from bil.models.darko.dpm import (
    KalmanSkillTracker,
    ModelKind,
    build_box_dpm_features,
    fit_box_dpm,
    fit_dpm_as_of,
    predict_box_dpm,
)
from bil.models.expected_impact import (
    SPM_MANIFEST,
    SPM_RUN,
    as_of_ratings,
    fit_informed,
    prepare,
    spm_fit,
)
from bil.models.expected_impact_outer import ADDENDUM, parse_config
from bil.models.lebron import validation as lebron
from bil.models.rapm.baseline import _peak_memory_mib
from bil.models.rapm.multiseason import TEMPORAL_BY_NAME, Analysis, Scenario, build_matrix
from bil.models.refresh_cadence import _snapshot
from bil.models.spm_build import checked_file


def _with_globals(function: Callable[..., Any], **overrides: Any) -> Callable[..., Any]:
    # Use a private globals dictionary so the existing frozen runner and its other callers
    # retain their original bindings. Only the outer replay receives the observers.
    clone = FunctionType(
        function.__code__,
        {**function.__globals__, **overrides},
        function.__name__,
        function.__defaults__,
        function.__closure__,
    )
    clone.__kwdefaults__ = function.__kwdefaults__
    return clone


def _record(
    db: Any,
    name: str,
    day: Any,
    ids: Any,
    off: Any,
    defense: Any,
    uncertainty: Any,
    level: float,
    gamma: Any,
    cold: Any,
) -> None:
    db.execute(
        """
        INSERT INTO ratings SELECT ?, ?, unnest(?), unnest(?), unnest(?), unnest(?)
    """,
        [
            name,
            day,
            ids.tolist(),
            off.tolist(),
            defense.tolist(),
            list(uncertainty) if isinstance(uncertainty, list) else uncertainty.tolist(),
        ],
    )
    db.execute(
        "INSERT INTO heads VALUES (?, ?, ?, ?, ?, ?)",
        [name, day, level, gamma.tolist(), float(cold[0]), float(cold[1])],
    )


def export(data: Path, output: Path) -> None:
    import duckdb

    verify_silver_logs(data)
    output.mkdir(parents=True, exist_ok=True)
    for name in ("replay.duckdb", "replay.json"):
        if (output / name).exists():
            raise FileExistsError(output / name)

    with duckdb.connect(str(output / "replay.duckdb")) as db:
        db.execute("""
            CREATE TABLE ratings (
                model_id VARCHAR, as_of_date DATE, player_id BIGINT,
                o_impact DOUBLE, d_impact DOUBLE, uncertainty_std DOUBLE
            );
            CREATE TABLE heads (
                model_id VARCHAR, as_of_date DATE, level DOUBLE, gamma DOUBLE[],
                cold_o DOUBLE, cold_d DOUBLE
            );
        """)

        def darko_fit(*args: Any, **kwargs: Any) -> Any:
            snap = fit_dpm_as_of(*args, **kwargs)
            features, ratios = build_box_dpm_features(
                kwargs["skill_snapshot"],
                ["__cold__"],
                kwargs["kalman_params"],
                kwargs["birthdates"],
            )
            off, defense, _, _ = predict_box_dpm(kwargs["box_fit"], features, ratios)
            _record(
                db,
                "darko_dpm",
                snap.cutoff,
                snap.player_ids,
                snap.offense,
                snap.defense,
                snap.total_std,
                snap.fit.intercept,
                snap.gamma,
                (off[0], defense[0]),
            )
            return snap

        def ei_snapshot(prepared: Any, fit: Any, analysis: Any, label: str) -> Any:
            rated = as_of_ratings(
                prepared, fit, analysis.design, {"cutoff": prepared.cutoff, "label": label}
            )
            _record(
                db,
                "ei_daily",
                rated.cutoff,
                rated.player_ids,
                rated.rating[:, 0],
                rated.rating[:, 1],
                [None] * len(rated.player_ids),
                rated.intercept,
                prepared.gamma,
                rated.cold,
            )
            return _snapshot(prepared, fit, analysis, label)

        outer = _with_globals(
            validation._run_period_benchmark, fit_dpm_as_of=darko_fit, _snapshot=ei_snapshot
        )
        archive = read(
            checked_file(data / "processed" / lebron.DARKO_ARCHIVE, lebron.DARKO_ARCHIVE_SHA256)
        )
        tuning = archive["dev_selection"]["oncourt_and_calibration"]

        def frozen_selection(*args: Any) -> tuple[Any, tuple[float, float], Any]:
            pen = tuning["selected_penalties"]
            return (
                TEMPORAL_BY_NAME[tuning["selected_temporal"]],
                (pen["offense_ridge"], pen["defense_ridge"]),
                tuning,
            )

        runner = _with_globals(
            validation.run_validation,
            _run_period_benchmark=outer,
            _select_oncourt_and_calib_dev=frozen_selection,
        )
        runner(data / "raw", data / "processed", output / "replay.json")


def development(data: Path, db: Any) -> None:
    """Export corrected-fold daily DARKO and dated-parent EI for common game heads."""
    processed = data / "processed"
    archive = read(checked_file(processed / lebron.DARKO_ARCHIVE, lebron.DARKO_ARCHIVE_SHA256))
    selected = archive["dev_selection"]
    tuning = selected["oncourt_and_calibration"]
    box = selected["box_dpm"]
    cfg = parse_config(ADDENDUM.read_text())
    logs, games = validation._load_all_logs_and_games(data / "raw", cfg)
    sources = {
        path.name: checked_file(
            processed / path.relative_to("data/processed"),
            archive["protocol"]["input_sha256"][path.name],
        )
        for path in (validation.TARGETS_CSV, validation.AGE_PARQUET)
    }
    births = load_birthdates(sources[validation.AGE_PARQUET.name])
    targets = validation._load_contiguous_targets(sources[validation.TARGETS_CSV.name])
    folds = validation._development_folds(logs, targets, births)
    spm_dir = processed / "spm" / SPM_RUN
    manifest = read(checked_file(spm_dir / "manifest.json", SPM_MANIFEST))
    ei_cfg = cfg["models"]["ei"]
    ei_penalties = float(ei_cfg["offense_ridge"]), float(ei_cfg["defense_ridge"])
    pen = tuning["selected_penalties"]
    with TemporaryDirectory(prefix="m11-development-") as tmp:
        rows = load_rows(processed, (2018, 2019, 2020, 2021, 2022), Path(tmp))
    design = build_matrix(rows.offense, rows.defense)
    scenario = Scenario("primary", np.ones(len(rows), dtype=bool))
    for season, fold in folds.items():
        print(f"Exporting development snapshots for {season}", flush=True)
        tr = fold.train
        box_fit = fit_box_dpm(
            tr[0],
            tr[2],
            tr[3],
            tr[4],
            tr[5],
            model_kind=cast(ModelKind, box["selected_kind"]),
            train_cutoff=fold.cutoff,
            **box["selected_hyperparams"],
        )
        tracker = KalmanSkillTracker(
            [a for year in range(2018, 2023) for a in logs[year]],
            fold.params,
            births,
        )
        relative = f"contiguous-{season}/fit.json"
        digest = manifest["outputs"][relative]
        prior = spm_fit(read(checked_file(spm_dir / relative, digest)))
        days = sorted(
            {
                g.day
                for g in games
                if g.season == season
                and not g.playoff
                and g.home is not None
                and g.away is not None
            }
        )
        for day in days:
            analysis = Analysis(rows, design, scenario, [], [])
            skill = tracker.advance_to(day)
            snap = fit_dpm_as_of(
                analysis,
                cutoff=day,
                skill_snapshot=skill,
                box_fit=box_fit,
                kalman_params=fold.params,
                birthdates=births,
                temporal=TEMPORAL_BY_NAME[tuning["selected_temporal"]],
                offense_ridge=pen["offense_ridge"],
                defense_ridge=pen["defense_ridge"],
            )
            x, ratios = build_box_dpm_features(skill, ["__cold__"], fold.params, births)
            off, defense, _, _ = predict_box_dpm(box_fit, x, ratios)
            _record(
                db,
                "darko_dpm",
                day,
                snap.player_ids,
                snap.offense,
                snap.defense,
                snap.total_std,
                snap.fit.intercept,
                snap.gamma,
                (off[0], defense[0]),
            )
            prepared = prepare(analysis, day, prior, logs[season - 1], logs[season])
            fit = fit_informed(analysis, prepared, *ei_penalties, "m11_dev_ei")
            rated = as_of_ratings(prepared, fit, design, {"cutoff": day, "label": "m11_dev_ei"})
            _record(
                db,
                "ei_daily",
                day,
                rated.player_ids,
                rated.rating[:, 0],
                rated.rating[:, 1],
                [None] * len(rated.player_ids),
                rated.intercept,
                prepared.gamma,
                rated.cold,
            )


def export_lebron(data: Path, db: Any) -> None:
    freeze = read(RESEARCH / "lebron-freeze-v2.json")
    lebron.check_freeze(freeze)
    ctx = lebron.load_context(data)
    lebron.check_freeze(freeze, ctx)
    arm = next(arm for arm in lebron.arms() if arm.name == "classic_A")
    ids = np.asarray(ctx.keyed.rows.design.player_ids, dtype=np.int64)
    dates = {
        (g.season, g.day)
        for g in ctx.games
        if 2021 <= g.season <= 2025 and not g.playoff and g.home is not None and g.away is not None
    }
    rows = ctx.keyed.rows
    regular = (rows.season >= 2021) & (rows.season <= 2025) & ~ctx.keyed.playoff
    dates.update(
        (int(s), date.fromordinal(int(d)))
        for s, d in np.unique(np.column_stack((rows.season[regular], rows.day[regular])), axis=0)
    )
    # The v2 box export can contain same-day appearance membership. A full calendar-day
    # lag keeps that information behind the forecast clock. Preserve the original daily
    # fit independently to compare its native possession MSE against the released benchmark.
    requests: dict[tuple[int, Any], list[tuple[str, Any]]] = {}
    for season, day in dates:
        requests.setdefault((season, day - timedelta(days=1)), []).append(("lebron", day))
        if season >= 2023:
            requests.setdefault((season, day), []).append(("lebron_native", day))
    active_season = None
    for (season, fit_day), targets in sorted(requests.items()):
        if active_season != season:
            print(f"Exporting LEBRON snapshots for {season}", flush=True)
            active_season = season
        snapshot = ctx.rater.rate(arm, fit_day.toordinal(), season)
        keep = snapshot.known
        unknown = ~keep
        cold = (0.0, 0.0)
        if unknown.any():
            cold = (float(snapshot.offense[unknown][0]), float(snapshot.defense[unknown][0]))
            np.testing.assert_allclose(snapshot.offense[unknown], cold[0], rtol=0, atol=1e-12)
            np.testing.assert_allclose(snapshot.defense[unknown], cold[1], rtol=0, atol=1e-12)
        for model, day in targets:
            _record(
                db,
                model,
                day,
                ids[keep],
                snapshot.offense[keep],
                snapshot.defense[keep],
                [None] * int(keep.sum()),
                snapshot.level,
                np.zeros(8),
                cold,
            )


def _write_receipt(
    output: Path,
    stage: str,
    stages: dict[str, Any],
    telemetry: dict[str, Any],
    *,
    captured_here: bool = True,
) -> None:
    root = RESEARCH.parents[1]
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
    stages[stage] = {"commit": commit if captured_here else None, **telemetry}
    receipt = {
        "stages": stages,
        "ratings_sha256": sha256_file(output / "replay.duckdb"),
        "m96_replay_sha256": sha256_file(output / "replay.json"),
        "m96_archive_sha256": lebron.DARKO_ARCHIVE_SHA256,
        "lebron_freeze_sha256": sha256_file(RESEARCH / "lebron-freeze-v2.json"),
        "lebron_forecast_prior_lag_days": 1,
    }
    pending = output / "rating-cache.partial"
    pending.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n")
    pending.replace(output / "rating-cache.json")


def _check_metrics(actual: Any, expected: Any, path: str) -> None:
    if isinstance(expected, dict) and isinstance(actual, dict) and actual.keys() == expected.keys():
        for key in expected:
            _check_metrics(actual[key], expected[key], f"{path}/{key}")
    elif isinstance(expected, list) and isinstance(actual, list) and len(actual) == len(expected):
        for i, (a, e) in enumerate(zip(actual, expected, strict=True)):
            _check_metrics(a, e, f"{path}/{i}")
    elif isinstance(expected, float) and isinstance(actual, (float, int)):
        np.testing.assert_allclose(actual, expected, rtol=0, atol=1e-6, err_msg=path)
    elif actual != expected:
        raise ValueError(f"Outer replay differs from the M9.6 archive at {path}")


def seal_outer(data: Path, output: Path, *, captured_here: bool = False) -> None:
    """Bind the captured cache to a reproduction of both archived outer cohorts."""
    if (output / "rating-cache.json").exists():
        raise FileExistsError(output / "rating-cache.json")
    archive = read(
        checked_file(data / "processed" / lebron.DARKO_ARCHIVE, lebron.DARKO_ARCHIVE_SHA256)
    )
    replay = read(output / "replay.json")
    for label in ("outer_gold_2023_25", "silver_2025_26"):
        for name in ("possessions", "regular_season"):
            _check_metrics(replay[label][name], archive[label][name], f"{label}/{name}")
    _write_receipt(
        output,
        "outer",
        {},
        {
            "runtime_seconds": replay["runtime_seconds"],
            "peak_memory_mib": replay["peak_memory_mib"],
        },
        captured_here=captured_here,
    )


def augment(data: Path, output: Path, stage: str) -> None:
    import duckdb

    started = time.perf_counter()
    verify_silver_logs(data)
    receipt = verify_cache(output, required={"outer"})
    if stage in receipt["stages"]:
        raise ValueError(f"The rating cache already has the {stage} stage")
    with duckdb.connect(str(output / "replay.duckdb")) as db:
        db.begin()
        if stage == "development":
            for table in ("heads", "ratings"):
                db.execute(f"DELETE FROM {table} WHERE as_of_date < DATE '2023-07-01'")
            development(data, db)
        else:
            for table in ("heads", "ratings"):
                db.execute(f"DELETE FROM {table} WHERE model_id IN ('lebron', 'lebron_native')")
            export_lebron(data, db)
        db.commit()
    _write_receipt(
        output,
        stage,
        receipt["stages"],
        {
            "runtime_seconds": time.perf_counter() - started,
            "peak_memory_mib": _peak_memory_mib(),
        },
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--stage", choices=("outer", "seal", "development", "lebron"), default="outer"
    )
    args = parser.parse_args()
    if args.stage == "outer":
        export(args.data, args.output)
        seal_outer(args.data, args.output, captured_here=True)
    elif args.stage == "seal":
        seal_outer(args.data, args.output)
    else:
        augment(args.data, args.output, args.stage)


if __name__ == "__main__":
    main()
