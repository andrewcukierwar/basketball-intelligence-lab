"""Box-withholding bridge v3 (#629): masked-modern simulation on pinned data.

Executes the frozen contract section 6 box-withholding design
(``docs/research/tiered-historical-impact-contract.md``): modern player-seasons
with full Era-2/3 labels are routed through the Era-1 availability-mask router
under each sub-era mask (1946 / 1950 / 1951 / 1973 / 1977 / 1979), trained
leave-one-season-out on the other seasons, and scored against the modern
reference label on identical player-seasons. Paired player-cluster CIs use
seed 535. This is a simulation: no Era-1-native labels exist.

Inputs (read-only, under ``--data-root``):
- Player game logs for the SPM-pinned snapshot seasons (``LOG_PINS`` in
  ``bil.models.spm_build``), read directly from
  ``data/raw/<season-label>/<snapshot>/player_game_logs.parquet`` with each
  file's SHA-256 recorded in the output manifest.
- Labels: LEBRON RAPM v3 descriptive ``classic_A`` offense/defense with
  both-side possessions >= 1000 (the W1 primary-cohort floor).

Extension window: 2023-24 and 2024-25 ``issue-52-v1`` player logs (where they
exist) are scored with heads trained on the primary window -- a two-season
temporal holdout, reported separately. The W2 audit inventories canonical-row
and label coverage for the requested 2013-17 and 2023-26 windows; 2017-18 has
no classic_A descriptive label (its newer model_row builds are outside the
frozen bridge-v2 canonical set) and 2025-26 player logs exist in two
snapshots with no pinned choice between them, so both are excluded with
those reasons recorded. (2023-24 / 2024-25 are scored because their
``issue-52-v1`` snapshot choice is pinned by ``EXTENSION_LOGS`` below.)

The output path must not already exist (refuse-overwrite). Usage::

    python scripts/historical_bridge_v3.py --data-root /path/to/data \
        --out /tmp/historical-bridge-v3.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import time
from pathlib import Path
from typing import Any

import numpy as np

from bil.models.historical_tier import (
    PRE_MINUTES_CLASSES,
    SUBERA_MASKS,
    exposure_weights,
    features_from_summary,
    run_box_withholding_bridge,
    summarize_count_rows,
)

PRIMARY_SEASONS = (2005, 2006, 2007, 2015, 2016, 2018, 2019, 2020, 2021, 2022)
EXTENSION_LOGS: dict[int, str] = {
    2023: "issue-52-v1",
    2024: "issue-52-v1",
}
MIN_POSSESSIONS = 1000


def season_label(season: int) -> str:
    return f"{season}-{(season + 1) % 100:02d}"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_player_log_rows(path: Path) -> list[dict[str, Any]]:
    import duckdb

    columns = (
        "player_id",
        "min",
        "fgm",
        "fga",
        "fg3m",
        "fg3a",
        "ftm",
        "fta",
        "oreb",
        "dreb",
        "reb",
        "ast",
        "tov",
        "stl",
        "blk",
        "pf",
        "pts",
    )
    with duckdb.connect() as con:
        cursor = con.execute(
            f"SELECT {', '.join(columns)} FROM read_parquet(?) WHERE min > 0",
            [str(path)],
        )
        names = [d[0] for d in cursor.description]
        return [dict(zip(names, row, strict=True)) for row in cursor.fetchall()]


def load_labels(path: Path) -> dict[tuple[int, int], dict[str, Any]]:
    import duckdb

    with duckdb.connect() as con:
        cursor = con.execute(
            "SELECT season_start_year, player_id, poss_off, poss_def, "
            "classic_A_off, classic_A_def FROM read_parquet(?)",
            [str(path)],
        )
        names = [d[0] for d in cursor.description]
        out: dict[tuple[int, int], dict[str, Any]] = {}
        for row in cursor.fetchall():
            record = dict(zip(names, row, strict=True))
            out[(int(record["season_start_year"]), int(record["player_id"]))] = record
        return out


def build_cohort(
    data_root: Path,
    seasons: list[int],
    log_paths: dict[int, Path],
    labels: dict[tuple[int, int], dict[str, Any]],
    manifest: dict[str, Any],
) -> dict[str, Any]:
    """Player-season cohort for ``seasons`` with per-mask feature rows aligned."""
    summaries_by_key: dict[tuple[int, int], Any] = {}
    for season in seasons:
        path = log_paths[season]
        manifest.setdefault("player_logs", {})[str(path)] = {
            "sha256": sha256_file(path),
            "bytes": path.stat().st_size,
        }
        rows = load_player_log_rows(path)
        for row in rows:
            row["season_start_year"] = season
        for summary in summarize_count_rows(rows):
            summaries_by_key[(season, summary.person_id)] = summary

    keys = sorted(
        key
        for key in summaries_by_key
        if key in labels
        and labels[key]["classic_A_off"] is not None
        and labels[key]["classic_A_def"] is not None
        and float(labels[key]["poss_off"] or 0) >= MIN_POSSESSIONS
        and float(labels[key]["poss_def"] or 0) >= MIN_POSSESSIONS
    )
    features_by_mask: dict[str, list[dict[str, float | None]]] = {
        mask_class: [
            features_from_summary(summaries_by_key[key], SUBERA_MASKS[mask_class]) for key in keys
        ]
        for mask_class in SUBERA_MASKS
    }
    appearances = np.array([summaries_by_key[key].appearances for key in keys], dtype=np.float64)
    return {
        "keys": keys,
        "features_by_mask": features_by_mask,
        "label_offense": np.array(
            [float(labels[key]["classic_A_off"]) for key in keys], dtype=np.float64
        ),
        "label_defense": np.array(
            [float(labels[key]["classic_A_def"]) for key in keys], dtype=np.float64
        ),
        "poss_off": np.array([float(labels[key]["poss_off"]) for key in keys], dtype=np.float64),
        "poss_def": np.array([float(labels[key]["poss_def"]) for key in keys], dtype=np.float64),
        "appearances": appearances,
        "seasons": np.array([key[0] for key in keys], dtype=np.int64),
        "players": np.array([key[1] for key in keys], dtype=np.int64),
    }


def w2_audit(data_root: Path, primary_seasons: list[int]) -> dict[str, Any]:
    """Inventory canonical-row / label coverage for the W2 extension windows."""
    processed = data_root / "processed"
    audit: dict[str, Any] = {}
    for season in [*range(2013, 2018), *range(2023, 2026)]:
        label = season_label(season)
        season_dir = processed / label
        canonical_rows = (
            sorted(season_dir.glob("*rows*/model_row.parquet")) if season_dir.exists() else []
        )
        audit[label] = {
            "season_start_year": season,
            "canonical_model_row_files": [
                str(path.relative_to(processed)) for path in canonical_rows[:5]
            ],
            "n_canonical_model_row_files": len(canonical_rows),
            "in_primary_bridge": season in primary_seasons,
            "extension_bridge": season in EXTENSION_LOGS,
            "note": (
                "2017-18: model_row files exist in newer row builds, but the season "
                "has no classic_A descriptive label and was excluded from the "
                "frozen bridge-v2 canonical set (contract section 6 W2 note); "
                "not in this bridge's pinned log/label windows"
                if season == 2017
                else (
                    "2025-26: player logs exist in two snapshots "
                    "(issue-133-r3-v1, r1-v1) with no pinned choice between "
                    "them in EXTENSION_LOGS / SPM LOG_PINS; inventoried here "
                    "but not scored (2023-24/2024-25 are scored via the "
                    "pinned issue-52-v1 choice)"
                    if season == 2025
                    else "covered by the masked box bridge where player logs + labels exist"
                )
            ),
        }
    return audit


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, default=Path("data"))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--bootstrap-draws", type=int, default=2000)
    args = parser.parse_args(argv)
    started = time.perf_counter()
    if args.out.exists():
        parser.error(f"refusing to overwrite existing output: {args.out}")

    from bil.models.spm_build import LOG_PINS

    data_root = args.data_root
    raw_root = data_root / "raw"
    manifest: dict[str, Any] = {"player_logs": {}}

    labels_path = data_root / "processed" / "lebron-rapm-v3" / "descriptive.parquet"
    manifest["labels"] = {
        "path": str(labels_path),
        "sha256": sha256_file(labels_path),
        "bytes": labels_path.stat().st_size,
    }
    labels = load_labels(labels_path)

    log_paths: dict[int, Path] = {}
    for season in PRIMARY_SEASONS:
        snapshot, _digest = LOG_PINS[season]
        path = raw_root / season_label(season) / snapshot / "player_game_logs.parquet"
        if not path.exists():
            raise ValueError(f"pinned player log missing: {path}")
        log_paths[season] = path

    primary = build_cohort(data_root, list(PRIMARY_SEASONS), log_paths, labels, manifest)
    bridge = run_box_withholding_bridge(
        features_by_mask=primary["features_by_mask"],
        label_offense=primary["label_offense"],
        label_defense=primary["label_defense"],
        weight_offense=exposure_weights(primary["poss_off"]),
        weight_defense=exposure_weights(primary["poss_def"]),
        exposure_possessions=np.minimum(primary["poss_off"], primary["poss_def"]),
        exposure_appearances=primary["appearances"],
        seasons=primary["seasons"],
        players=primary["players"],
        bootstrap_draws=args.bootstrap_draws,
    )

    # Temporal-holdout extension: train each mask on the primary window, score
    # 2023-24 and 2024-25 where issue-52-v1 logs and descriptive labels exist.
    extension: dict[str, Any] = {"seasons": [], "masks": {}}
    extension_paths = {
        season: raw_root / season_label(season) / snapshot / "player_game_logs.parquet"
        for season, snapshot in EXTENSION_LOGS.items()
        if (raw_root / season_label(season) / snapshot / "player_game_logs.parquet").exists()
    }
    if extension_paths:
        ext = build_cohort(data_root, sorted(extension_paths), extension_paths, labels, manifest)
        from bil.models.historical_tier import Era1MaskedModel

        extension_seasons = sorted({int(s) for s in ext["seasons"]})
        extension["seasons"] = extension_seasons
        extension["n_player_seasons"] = int(len(ext["players"]))
        for mask_class, rows in ext["features_by_mask"].items():
            model = Era1MaskedModel.fit(
                primary["features_by_mask"][mask_class],
                primary["label_offense"],
                primary["label_defense"],
                exposure_weights(primary["poss_off"]),
                exposure_weights(primary["poss_def"]),
                available_mask=SUBERA_MASKS[mask_class],
            )
            preds = model.predict_many(rows)
            sides: dict[str, Any] = {}
            for side, pred_values, truth in (
                ("offense", [p.offense for p in preds], ext["label_offense"]),
                ("defense", [p.defense for p in preds], ext["label_defense"]),
                ("total", [p.total for p in preds], ext["label_offense"] + ext["label_defense"]),
            ):
                err = np.asarray(pred_values) - truth
                sides[side] = {
                    "rmse": float(np.sqrt(np.mean(err**2))),
                    "zero_baseline_rmse": float(np.sqrt(np.mean(truth**2))),
                }
            routed: dict[str, dict[str, int]] = {"offense": {}, "defense": {}}
            for pred in preds:
                routed["offense"][pred.offense_head_id] = (
                    routed["offense"].get(pred.offense_head_id, 0) + 1
                )
                routed["defense"][pred.defense_head_id] = (
                    routed["defense"].get(pred.defense_head_id, 0) + 1
                )
            extension["masks"][mask_class] = {
                "exposure_basis": (
                    "appearances" if mask_class in PRE_MINUTES_CLASSES else "possessions"
                ),
                "intercept_fallback_predictions": {
                    "offense": sum(int(p.offense_intercept_fallback) for p in preds),
                    "defense": sum(int(p.defense_intercept_fallback) for p in preds),
                },
                "routed_head_predictions": routed,
                "sides": sides,
            }

    document: dict[str, Any] = {
        "task": (
            "Box-withholding bridge v3 (#629): sub-era Era-1 masks applied to modern "
            "pinned data; masked heads trained leave-one-season-out (primary) and "
            "on the primary window for the 2023-24 and 2024-25 temporal extension; scored "
            "against LEBRON RAPM v3 classic_A labels. Masked-modern simulation -- "
            "no Era-1-native labels exist."
        ),
        "primary_window": {
            "seasons": list(PRIMARY_SEASONS),
            "n_player_seasons": int(len(primary["players"])),
            "n_unique_players": int(len(np.unique(primary["players"]))),
            "label": "classic_A_off/def, both-side possessions >= 1000",
            "mask_classes": list(SUBERA_MASKS),
        },
        "bridge_primary_loso": bridge,
        "extension_temporal_holdout": extension,
        "w2_extension_audit": w2_audit(data_root, list(PRIMARY_SEASONS)),
        "manifest": manifest,
        "runtime_seconds": round(time.perf_counter() - started, 3),
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(
        json.dumps(
            {
                "out": str(args.out),
                "n_primary": document["primary_window"]["n_player_seasons"],
                "extension_seasons": extension["seasons"],
                "runtime_seconds": document["runtime_seconds"],
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
