"""Export daily rating components through the existing M9.6 replay in a dedicated process."""

from __future__ import annotations

import argparse
import json
from collections.abc import Callable
from pathlib import Path
from tempfile import TemporaryDirectory
from types import FunctionType
from typing import Any, cast

import numpy as np

from bil.evaluation.m11_inputs import RESEARCH, load_rows, read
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
    for season, day in sorted(dates):
        snapshot = ctx.rater.rate(arm, day.toordinal(), season)
        keep = snapshot.known
        _record(
            db,
            "lebron",
            day,
            ids[keep],
            snapshot.offense[keep],
            snapshot.defense[keep],
            [None] * int(keep.sum()),
            snapshot.level,
            np.zeros(8),
            (0.0, 0.0),
        )


def augment(data: Path, output: Path, stage: str) -> None:
    import duckdb

    if not (output / "replay.json").is_file():
        raise ValueError("Complete the outer replay before augmenting the rating cache")
    with duckdb.connect(str(output / "replay.duckdb")) as db:
        db.begin()
        if stage == "development":
            for table in ("heads", "ratings"):
                db.execute(f"DELETE FROM {table} WHERE as_of_date < DATE '2023-07-01'")
            development(data, db)
        else:
            for table in ("heads", "ratings"):
                db.execute(f"DELETE FROM {table} WHERE model_id = 'lebron'")
            export_lebron(data, db)
        db.commit()
    (output / f"{stage}.json").write_text(json.dumps({"stage": stage, "complete": True}) + "\n")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--stage", choices=("outer", "development", "lebron"), default="outer")
    args = parser.parse_args()
    if args.stage == "outer":
        export(args.data, args.output)
    else:
        augment(args.data, args.output, args.stage)


if __name__ == "__main__":
    main()
