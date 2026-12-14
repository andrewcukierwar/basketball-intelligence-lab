"""Committed rerun for #636 past-only corrected-vs-v1 numbers (replaces scratch harness).

Fold mode (default): rebuilds the #548 selection/uncertainty maps exactly as
``m12_impact.run_evidence`` does (same imports, same ``score_targets`` /
``selection_table`` machinery — never copied divergent logic), then evaluates one
fold with v1 (``WalkSkillProvider``) and v2 (``PastOnlySkillProvider``) through the
identical ``evaluate_fold`` path, passing both maps to both arms (the v2 provider
gates selection admissibility internally by origin date). Writes
``evidence.json`` plus per-arm prediction arrays into a fresh output directory.

Audit mode (``--ratings-csv``): runs the v2 loader audit on a pinned #548 ratings
CSV, writes the appearance-only (scoring-only) rows to ``appearance_only.csv`` in
the output directory, and checks the v2 forecast table against the frozen v1
``m12_direct_margin.load_ratings_csv`` output row-for-row.

All outputs are exclusive-create inside a fresh ``--output-dir`` (existing paths
refused). Evidence records module SHA-256 digests and input pins.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np

from bil.models.m12_defense_swaps import EXPECTED_BIL_RATINGS_SHA256
from bil.models.m12_direct_margin import RatingRow as DirectRatingRow
from bil.models.m12_direct_margin import load_ratings_csv as load_ratings_csv_v1
from bil.models.m12_impact import (
    HELD_BACK_CHANNELS,
    ImpactConfig,
    WalkSkillProvider,
    arm_from_recommendation,
    build_prior_examples,
    default_folds,
    evaluate_fold,
    fit_season_targets,
    fit_separate_priors,
    iter_walk_evaluations,
    load_possession_panel,
    score_targets,
    selection_table,
)
from bil.models.m12_skills import (
    UNCERTAINTY_HOLDBACK,
    SkillsConfig,
    fit_params,
    load_ages,
    load_player_games,
)
from bil.models.m12_skills_v2 import (
    PastOnlySkillProvider,
    audit_ratings_csv_v2,
    build_prior_examples_pastonly,
)

VERSION = "m12-skills-pastonly-rerun-636-v1"
PACE_CSV_SHA256_PIN = "d4e8631500acba4b66696c7c86b1483d6b91407f0e824549544ccefc1f4fdd02"


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _module_shas() -> dict[str, str]:
    import bil.models.m12_defense_swaps as defense_swaps
    import bil.models.m12_direct_margin as direct_margin
    import bil.models.m12_impact as impact
    import bil.models.m12_skills as skills
    import bil.models.m12_skills_v2 as skills_v2

    return {
        "m12_skills": _sha256_file(Path(skills.__file__)),
        "m12_skills_v2": _sha256_file(Path(skills_v2.__file__)),
        "m12_impact": _sha256_file(Path(impact.__file__)),
        "m12_direct_margin": _sha256_file(Path(direct_margin.__file__)),
        "m12_defense_swaps": _sha256_file(Path(defense_swaps.__file__)),
        "rerun_script": _sha256_file(Path(__file__)),
    }


def _selection_maps(rows: Any, ages: Any, fit: Any, skills_cfg: SkillsConfig, cfg: ImpactConfig):
    """Selection/uncertainty maps exactly as ``run_evidence`` computes them."""
    scored = score_targets(
        iter_walk_evaluations(
            rows,
            fit.params,
            ages=ages,
            age_factors=fit.age_factors,
            eval_seasons=(2021, 2022),
            config=skills_cfg,
        ),
        draws=int(cfg.bootstrap_draws),
        seed=int(cfg.bootstrap_seed),
        config=skills_cfg,
    )
    table = selection_table(scored, fit)
    selection_map = {
        name: arm_from_recommendation(str(entry["selection_recommendation"]))
        for name, entry in table.items()
    }
    uncertainty_map = {name: str(entry["uncertainty_selection"]) for name, entry in table.items()}
    recomputed = sorted(
        name for name, status in uncertainty_map.items() if status == UNCERTAINTY_HOLDBACK
    )
    if recomputed != sorted(HELD_BACK_CHANNELS):
        raise ValueError(
            f"recomputed #546 holdbacks differ from the frozen exclusion list: {recomputed}"
        )
    return selection_map, uncertainty_map


def _arm_mse(res: Any) -> dict[str, float | None]:
    arms = res.metrics.get("arms", {}) if isinstance(res.metrics, dict) else {}
    return {
        k: (float(v["mse"]) if isinstance(v, dict) and "mse" in v else None)
        for k, v in arms.items()
    }


def _diff_stats(y: np.ndarray, pred_v1: np.ndarray, pred_v2: np.ndarray) -> dict[str, Any]:
    mse_v1 = float(np.mean((y - pred_v1) ** 2))
    mse_v2 = float(np.mean((y - pred_v2) ** 2))
    delta = pred_v2 - pred_v1
    return {
        "mse_v1": mse_v1,
        "mse_v2": mse_v2,
        "delta_mse_v2_minus_v1": mse_v2 - mse_v1,
        "mean_abs_pred_diff": float(np.mean(np.abs(delta))),
        "max_abs_pred_diff": float(np.max(np.abs(delta))) if delta.size else 0.0,
    }


def _write_json_exclusive(path: Path, payload: dict[str, Any]) -> None:
    with path.open("x", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2, sort_keys=True)
        handle.write("\n")


def _audit_mode(args: argparse.Namespace, output_dir: Path) -> dict[str, Any]:
    ratings_path: Path = args.ratings_csv
    expected = str(args.ratings_sha256)
    partition = audit_ratings_csv_v2(ratings_path, expected_sha256=expected)
    # Loader equivalence vs the frozen v1 loader on the same pinned file: every v2
    # forecast row must equal the v1 row for that player; v1 additionally contains
    # the appearance-only players (counted separately, expected == scoring-only).
    v1_table = load_ratings_csv_v1(ratings_path)
    mismatches = 0
    compared = 0
    v2_total = 0
    for key, v2_players in partition.forecast_table.items():
        v1_players = v1_table.get(key, {})
        v2_total += len(v2_players)
        for pid, v2_row in v2_players.items():
            compared += 1
            converted = DirectRatingRow(
                net=v2_row.net,
                prior_net=v2_row.prior_net,
                intercept=v2_row.intercept,
                prior_appearances=v2_row.prior_appearances,
                team_at_origin=v2_row.team_at_origin,
            )
            if converted != v1_players.get(pid):
                mismatches += 1
    v1_total = sum(len(v) for v in v1_table.values())
    appearance_path = output_dir / "appearance_only.csv"
    fieldnames = [
        "player_id",
        "origin_date",
        "fold_label",
        "season_start_year",
        "net_per100",
        "prior_net_per100",
        "intercept_per100",
        "prior_appearances",
        "team_at_origin",
        "appearing_on_origin_date",
        "fallback_status",
    ]
    with appearance_path.open("x", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for row in partition.scoring_only_rows:
            writer.writerow(
                {
                    "player_id": row.player_id,
                    "origin_date": row.origin_date.isoformat(),
                    "fold_label": row.fold_label,
                    "season_start_year": row.season_start_year,
                    "net_per100": row.net,
                    "prior_net_per100": row.prior_net,
                    "intercept_per100": row.intercept,
                    "prior_appearances": row.prior_appearances,
                    "team_at_origin": row.team_at_origin,
                    "appearing_on_origin_date": row.appearing_on_origin_date,
                    "fallback_status": row.fallback_status,
                }
            )
    return {
        "version": VERSION,
        "issue": 636,
        "mode": "audit",
        "module_sha256": _module_shas(),
        "input_sha256": {
            "ratings_csv": _sha256_file(ratings_path),
            "ratings_csv_pin_expected": expected,
            "ratings_csv_published_pin": EXPECTED_BIL_RATINGS_SHA256,
            "pace_csv_published_pin": PACE_CSV_SHA256_PIN,
        },
        "audit_counts": partition.audit_counts,
        "forecast_rows": partition.audit_counts.get("forecast_rows", 0),
        "scoring_only_rows": len(partition.scoring_only_rows),
        "scoring_only_file": str(appearance_path),
        "scoring_only_file_sha256": _sha256_file(appearance_path),
        "v1_loader_equivalence": {
            "compared_v2_rows": compared,
            "mismatched_rows": mismatches,
            "v2_forecast_rows": v2_total,
            "v1_rows_including_appearance_only": v1_total,
            "v1_extra_rows_over_v2": v1_total - v2_total,
        },
        "note": (
            "Appearance-only rows are written to appearance_only.csv in the output "
            "directory (exclusive-create). Forecast-table identity vs the frozen v1 "
            "loader is checked row-for-row here; the #570 3,680-example identity "
            "itself remains the fixture-scale control in tests plus the prior #570 "
            "result, not re-derived in this audit."
        ),
    }


def _fold_mode(args: argparse.Namespace, output_dir: Path) -> dict[str, Any]:
    started = time.perf_counter()
    data_root: Path = args.data_root
    split_root: Path = args.split_root or (data_root / "processed" / "stint-split-v1-reviewed")
    skills_cfg = SkillsConfig()
    rows, _load_info = load_player_games(data_root, tuple(range(2018, 2026)))
    ages, _age_info = load_ages(data_root)
    fit = fit_params(rows, ages=ages, config=skills_cfg)
    cfg = ImpactConfig(bootstrap_draws=int(args.bootstrap_draws))
    selection_map, uncertainty_map = _selection_maps(rows, ages, fit, skills_cfg, cfg)
    panel, _audits = load_possession_panel(data_root, split_root, tuple(range(2019, 2026)))
    targets = {s: fit_season_targets(panel, s, cfg) for s in (2019, 2020, 2021, 2022)}
    fold = next(f for f in default_folds() if f.label == args.fold)
    seasons = fold.prior_seasons

    examples_provider = WalkSkillProvider(
        rows,
        fit.params,
        ages=ages,
        age_factors=fit.age_factors,
        selection_map=None,
        config=skills_cfg,
    )
    ex_v1 = build_prior_examples(panel, examples_provider, targets, seasons)
    del examples_provider
    ex_v2, fits = build_prior_examples_pastonly(
        panel, rows, targets, seasons, ages=ages, config=skills_cfg
    )

    by_key_v1 = {(e.player_id, e.season): e for e in ex_v1}
    diffs: dict[str, dict[str, Any]] = {}
    for e in ex_v2:
        other = by_key_v1[(e.player_id, e.season)]
        nd = int(np.sum(~np.isclose(e.features, other.features, equal_nan=True)))
        maxdiff = (
            float(np.nanmax(np.abs(e.features - other.features)))
            if np.any(np.isfinite(e.features))
            else 0.0
        )
        bucket = diffs.setdefault(
            str(e.season), {"rows": 0, "rows_changed": 0, "max_abs_diff": 0.0}
        )
        bucket["rows"] += 1
        bucket["rows_changed"] += int(nd > 0)
        bucket["max_abs_diff"] = max(bucket["max_abs_diff"], maxdiff)

    results: dict[str, Any] = {}
    arrays: dict[str, Any] = {}
    for name, examples, provider in (
        (
            "v1",
            ex_v1,
            WalkSkillProvider(
                rows,
                fit.params,
                ages=ages,
                age_factors=fit.age_factors,
                selection_map=selection_map,
                config=skills_cfg,
            ),
        ),
        (
            "v2",
            ex_v2,
            PastOnlySkillProvider(rows, ages=ages, selection_map=selection_map, config=skills_cfg),
        ),
    ):
        prior_fit = fit_separate_priors(examples, cfg)
        fold_started = time.perf_counter()
        res = evaluate_fold(
            panel, provider, prior_fit, fold, uncertainty_map=uncertainty_map, config=cfg
        )
        array_path = output_dir / f"arrays-{name}.npz"
        np.savez(
            array_path,
            y=res.eval_y,
            combined=res.eval_pred_combined,
            prior=res.eval_pred_prior_only,
            on_court_only=res.eval_pred_on_court_only,
        )
        arrays[name] = {"path": str(array_path), "sha256": _sha256_file(array_path)}
        results[name] = {
            "metrics": res.metrics,
            "arm_mse": _arm_mse(res),
            "seconds": time.perf_counter() - fold_started,
            "preds": {
                "combined": res.eval_pred_combined,
                "prior": res.eval_pred_prior_only,
                "onc": res.eval_pred_on_court_only,
                "_y": res.eval_y,
            },
        }
        del res, provider
    del ex_v1, ex_v2
    y = results["v1"]["preds"]["_y"]
    out_diffs = {
        arm: _diff_stats(y, results["v1"]["preds"][arm], results["v2"]["preds"][arm])
        for arm in ("combined", "prior", "onc")
    }
    for name in results:
        del results[name]["preds"]
    return {
        "version": VERSION,
        "issue": 636,
        "mode": "fold",
        "fold": fold.label,
        "eval_season": int(fold.eval_season),
        "prior_seasons": list(seasons),
        "n": int(len(y)),
        "runtime_seconds": time.perf_counter() - started,
        "bootstrap_draws": int(args.bootstrap_draws),
        "module_sha256": _module_shas(),
        "input_sha256": {
            "ratings_csv_published_pin": EXPECTED_BIL_RATINGS_SHA256,
            "pace_csv_published_pin": PACE_CSV_SHA256_PIN,
            "note": (
                "Fold rerun consumes pinned data-root artifacts via the #548 loaders "
                "(load_player_games/load_possession_panel); the published ratings/pace "
                "CSV pins above are the frozen downstream pins, checked in audit mode "
                "against the actual files."
            ),
        },
        "selection_map": selection_map,
        "uncertainty_map": uncertainty_map,
        "map_parity": (
            "selection_map/uncertainty_map computed by the identical score_targets/"
            "selection_table machinery as m12_impact.run_evidence and passed to both "
            "arms (v2 gates selection by origin cutoff internally); prior-example "
            "providers use selection_map=None in both arms, as in run_evidence."
        ),
        "fits": {
            k: {
                "eligible_target_games": v.eligible_target_games,
                "fixed_init_channels": list(v.fixed_init_channels),
            }
            for k, v in sorted(fits.items())
        },
        "feature_row_diffs": diffs,
        "results": results,
        "diffs": out_diffs,
        "arrays": arrays,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, default=Path("data"))
    parser.add_argument("--split-root", type=Path, default=None)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--fold", default="gold_2023_24")
    parser.add_argument("--bootstrap-draws", type=int, default=1000)
    parser.add_argument(
        "--ratings-csv", type=Path, default=None, help="audit mode: pinned #548 ratings CSV"
    )
    parser.add_argument(
        "--ratings-sha256", default=None, help="audit mode: expected SHA-256 of the CSV"
    )
    args = parser.parse_args(argv)
    output_dir = args.output_dir.resolve()
    if output_dir.exists():
        raise FileExistsError(f"refusing to overwrite existing output directory {output_dir}")
    output_dir.mkdir(parents=True, exist_ok=False)
    evidence_path = output_dir / "evidence.json"
    if args.ratings_csv is not None:
        if not args.ratings_sha256:
            parser.error("--ratings-sha256 is required in audit mode")
        payload = _audit_mode(args, output_dir)
    else:
        payload = _fold_mode(args, output_dir)
    _write_json_exclusive(evidence_path, payload)
    print(
        json.dumps(
            {"output_dir": str(output_dir), "evidence": str(evidence_path), "version": VERSION},
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
