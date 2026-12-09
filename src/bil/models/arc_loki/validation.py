"""Freeze-first M11 benchmark validation and mechanism ablations for ARC & LOKI (M11c.5 / #367).

Implements ``docs/research/arc-loki-methodology.md`` §7 and ADR-0060:
1. ``freeze``: commits ``docs/research/arc-loki-freeze-v1.json`` hashing all code in
   ``src/bil/models/arc_loki/``, methodology spec, action-EV / ARC / LOKI manifests, and
   pre-2023 fitted parameters BEFORE scoring any 2023+ outcome.
2. ``score``: verifies the committed freeze record matches disk, exports all 7 ARC/LOKI
   arms as canonical M11 interchange Parquets, runs BIL's shared M11 evaluation harness
   (``bil.evaluation.m11_run.run``) on ``outer_gold_2023_25`` and ``silver_2025_26``,
   computes direct paired CIs for preregistered mechanism ablations and descriptive vs.
   as-of stability diagnostics, and writes ``docs/research/arc-loki-validation-v1.json``.

Usage:
    uv run python -m bil.models.arc_loki.validation freeze
    uv run python -m bil.models.arc_loki.validation score
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
from collections.abc import Mapping, Sequence
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import duckdb
import numpy as np

from bil.evaluation import m11_inputs, m11_run
from bil.evaluation.m11 import ContextHead, possession_ratings
from bil.evaluation.m11_inputs import (
    COHORTS,
    RESEARCH,
    archived_inputs,
    load_rows,
    match_possessions,
)
from bil.models.lebron.luck import BOX_PINS
from bil.models.rapm.multiseason import paired_delta

CONTRACT = "arc-loki-validation-issue-367-v1"
ROOT = RESEARCH.parents[1]
FREEZE_PATH = RESEARCH / "arc-loki-freeze-v1.json"
RESULTS_PATH = RESEARCH / "arc-loki-validation-v1.json"

DATA_ROOT = ROOT / "data"
ARC_LOKI_DIR = DATA_ROOT / "processed" / "arc_loki"
M11_CACHE = DATA_ROOT / "processed" / "m11" / "issue-347-four-model-v1" / "rating-cache"
M11_BASELINE = DATA_ROOT / "processed" / "openrapm" / "v3-run" / "baseline.npz"
M11_OUT_DIR = ARC_LOKI_DIR / "validation-v1"

ARC_ARMS: tuple[str, ...] = ("arc", "arc_unit_scale", "arc_box_reg")
LOKI_ARMS: tuple[str, ...] = ("loki", "loki_diag", "loki_no_aging", "loki_no_context")
ALL_ARMS: tuple[str, ...] = (*LOKI_ARMS, *ARC_ARMS)
EXPORT_SEASONS: tuple[int, ...] = (2021, 2022, 2023, 2024, 2025)

CODE_FILES: tuple[str, ...] = (
    "src/bil/models/arc_loki/__init__.py",
    "src/bil/models/arc_loki/action_ev.py",
    "src/bil/models/arc_loki/arc.py",
    "src/bil/models/arc_loki/loki.py",
    "src/bil/models/arc_loki/validation.py",
)
DOC_FILES: tuple[str, ...] = ("docs/research/arc-loki-methodology.md",)
MANIFEST_FILES: tuple[str, ...] = (
    "data/processed/arc_loki/action_ev/manifest.json",
    "data/processed/arc_loki/arc/manifest.json",
    "data/processed/arc_loki/arc/dev_selection.json",
    "data/processed/arc_loki/loki/manifest.json",
    "data/processed/arc_loki/loki/loki_fit.json",
)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _git_head() -> str:
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()


def write_freeze(freeze_path: Path = FREEZE_PATH) -> dict[str, Any]:
    """Build and write the pre-scoring freeze record for ARC and LOKI (#367)."""
    code_hashes = {rel: _sha256_file(ROOT / rel) for rel in CODE_FILES}
    doc_hashes = {rel: _sha256_file(ROOT / rel) for rel in DOC_FILES}
    manifest_hashes = {rel: _sha256_file(ROOT / rel) for rel in MANIFEST_FILES}

    arc_dev = json.loads((ARC_LOKI_DIR / "arc" / "dev_selection.json").read_text())
    loki_manifest = json.loads((ARC_LOKI_DIR / "loki" / "manifest.json").read_text())
    action_ev_manifest = json.loads((ARC_LOKI_DIR / "action_ev" / "manifest.json").read_text())

    record: dict[str, Any] = {
        "contract": CONTRACT,
        "git_head_at_freeze": _git_head(),
        "arms": list(ALL_ARMS),
        "primary_arms": ["loki", "arc"],
        "ablation_pairs": [
            ["arc", "arc_box_reg"],
            ["arc", "arc_unit_scale"],
            ["loki", "loki_diag"],
            ["loki", "loki_no_aging"],
            ["loki", "loki_no_context"],
            ["loki", "arc"],
        ],
        "code_sha256": code_hashes,
        "docs_sha256": doc_hashes,
        "manifests_sha256": manifest_hashes,
        "frozen_parameters": {
            "action_ev_frozen_parent_year": action_ev_manifest["frozen_parent_year"],
            "alpha_ast": action_ev_manifest["alpha_ast"],
            "alpha_foul": action_ev_manifest["alpha_foul"],
            "arc_h_lineup_seasons": arc_dev["h_lineup_seasons"],
            "arc_h_box_seasons": arc_dev["h_box_seasons"],
            "arc_k_ebv": arc_dev["k_ebv"],
            "arc_lambda_o": arc_dev["lambda_o"],
            "arc_lambda_d": arc_dev["lambda_d"],
            "arc_frozen_s_o": arc_dev["frozen_s_o"],
            "arc_frozen_s_d": arc_dev["frozen_s_d"],
            "loki_frozen_scales": loki_manifest["frozen_loki_scales"],
            "loki_cov_beats_diag_pre2023": loki_manifest["cov_beats_diag_pre2023"],
        },
        "zero_label_attestation": (
            "No published lumahoops.org ARC or LOKI rating outputs were read, downloaded, "
            "or used in any parameter fit, credit split, or model selection."
        ),
    }
    freeze_path.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")
    return record


def verify_freeze(freeze_path: Path = FREEZE_PATH) -> tuple[dict[str, Any], str]:
    """Verify the freeze record matches all code, docs, and manifests on disk."""
    if not freeze_path.exists():
        raise FileNotFoundError(f"Freeze record missing: {freeze_path}. Run `freeze` first.")
    record: dict[str, Any] = json.loads(freeze_path.read_text())
    for group in ("code_sha256", "docs_sha256", "manifests_sha256"):
        for rel, expected in record[group].items():
            actual = _sha256_file(ROOT / rel)
            if actual != expected:
                raise ValueError(
                    f"Freeze hash mismatch for {rel}: expected {expected[:12]}, got {actual[:12]}"
                )
    return record, _sha256_file(freeze_path)


def export_canonical_parquets(
    out_dir: Path,
    config_hash: str,
    *,
    seasons: Sequence[int] = EXPORT_SEASONS,
) -> dict[str, tuple[Path, str]]:
    """Export all 7 ARC/LOKI arms as canonical M11 interchange Parquets.

    For any scheduled game date without canonical PBP rows (e.g. 2024-12-09),
    causally carries forward the most recent strictly earlier pregame snapshot.
    """
    export_dir = out_dir / "canonical"
    export_dir.mkdir(parents=True, exist_ok=True)
    canonical: dict[str, tuple[Path, str]] = {}

    # All scheduled regular-season & playoff game dates per season from team_game_logs
    game_dates_by_season: dict[int, set[date]] = {}
    with duckdb.connect() as con:
        for s in seasons:
            label = f"{s}-{str(s + 1)[-2:]}"
            tlog = DATA_ROOT / "raw" / label / BOX_PINS[s][0] / "team_game_logs.parquet"
            if tlog.exists():
                game_dates_by_season[s] = {
                    d
                    for (d,) in con.execute(
                        f"SELECT DISTINCT game_date FROM read_parquet('{tlog}') WHERE game_date IS NOT NULL"
                    ).fetchall()
                }
            else:
                game_dates_by_season[s] = set()

    for arm in ALL_ARMS:
        src_root = ARC_LOKI_DIR / ("arc" if arm in ARC_ARMS else "loki") / "asof" / arm
        out_path = export_dir / f"{arm}.parquet"
        union_parts = []
        for s in seasons:
            r_path = src_root / str(s) / "ratings.parquet"
            if not r_path.exists():
                raise FileNotFoundError(f"Missing arm ratings parquet: {r_path}")
            union_parts.append(
                f"""
                SELECT '{arm}' AS model_id,
                       '{config_hash}' AS config_hash,
                       'pregame' AS clock_type,
                       CAST({s} AS INTEGER) AS season,
                       as_of_date,
                       CAST(as_of_date - INTERVAL 1 DAY AS DATE) AS fit_through,
                       player_id,
                       o_impact,
                       d_impact,
                       o_impact + d_impact AS total_impact,
                       uncertainty_std
                FROM read_parquet('{r_path}')
                """
            )
            with duckdb.connect() as con:
                present_dates = sorted(
                    d
                    for (d,) in con.execute(
                        f"SELECT DISTINCT as_of_date FROM read_parquet('{r_path}')"
                    ).fetchall()
                )
            present_set = set(present_dates)
            for missing_d in sorted(game_dates_by_season[s] - present_set):
                earlier = [d for d in present_dates if d < missing_d]
                if not earlier:
                    continue
                src_d = earlier[-1]
                union_parts.append(
                    f"""
                    SELECT '{arm}' AS model_id,
                           '{config_hash}' AS config_hash,
                           'pregame' AS clock_type,
                           CAST({s} AS INTEGER) AS season,
                           DATE '{missing_d.isoformat()}' AS as_of_date,
                           CAST(as_of_date - INTERVAL 1 DAY AS DATE) AS fit_through,
                           player_id,
                           o_impact,
                           d_impact,
                           o_impact + d_impact AS total_impact,
                           uncertainty_std
                    FROM read_parquet('{r_path}')
                    WHERE as_of_date = DATE '{src_d.isoformat()}'
                    """
                )
        sql = " UNION ALL ".join(union_parts)
        with duckdb.connect() as con:
            con.execute(f"COPY ({sql}) TO '{out_path}' (FORMAT PARQUET, COMPRESSION ZSTD)")
        canonical[arm] = (out_path, config_hash)

    return canonical


def _compute_ablation_paired_deltas(
    canonical: Mapping[str, tuple[Path, str]],
    ablation_pairs: Sequence[Sequence[str]],
) -> dict[str, dict[str, Any]]:
    """Compute game-clustered 95% paired possession-MSE CIs for preregistered ablation pairs."""
    ctx_data = json.loads((RESEARCH / "m11-context-freeze.json").read_text())
    head = ContextHead(
        fit_through=date.fromisoformat(ctx_data["fit_through"]),
        level=float(ctx_data["level"]),
        gamma=np.asarray(ctx_data["gamma"], dtype=np.float64),
    )
    _, captures = archived_inputs(DATA_ROOT, M11_BASELINE)
    out: dict[str, dict[str, Any]] = {}

    for label, (seasons, _) in COHORTS.items():
        capture = captures[label]
        with TemporaryDirectory(prefix="arc-loki-ablate-") as tmp:
            rows = load_rows(DATA_ROOT / "processed", seasons, Path(tmp))
            selected = match_possessions(rows, capture)
            y = rows.y[selected]
            clusters = rows.game[selected]
            offset = head.offset(rows, selected)

            preds: dict[str, np.ndarray] = {}
            for arm in ALL_ARMS:
                adapter = m11_inputs.load_rating_adapter(
                    arm, DATA_ROOT, M11_CACHE / "replay.duckdb", seasons, canonical=canonical[arm]
                )
                sig = possession_ratings(rows, selected, adapter).signal
                preds[arm] = head.level + offset + sig

            pair_results: dict[str, Any] = {}
            for cand, ref in ablation_pairs:
                delta = paired_delta(y, preds[cand], preds[ref], {"game": clusters})
                pair_results[f"{cand}_vs_{ref}"] = delta
            out[label] = pair_results
    return out


def _compute_stability_diagnostics() -> dict[str, Any]:
    """Compare year-to-year stability (r) of descriptive ARC vs. daily as-of ARC & LOKI."""
    # Descriptive season ARC (2021..2025)
    desc_by_season: dict[int, dict[int, float]] = {}
    with duckdb.connect() as con:
        for s in EXPORT_SEASONS:
            p = ARC_LOKI_DIR / "arc" / "descriptive" / f"{s}.parquet"
            desc_by_season[s] = {
                int(pid): float(val)
                for pid, val in con.execute(
                    f"SELECT player_id, arc FROM read_parquet('{p}')"
                ).fetchall()
            }

    # Season-end daily as-of snapshots for arc and loki (2021..2025)
    asof_by_arm: dict[str, dict[int, dict[int, float]]] = {"arc": {}, "loki": {}, "loki_diag": {}}
    with duckdb.connect() as con:
        for arm in asof_by_arm:
            root = ARC_LOKI_DIR / ("arc" if arm == "arc" else "loki") / "asof" / arm
            for s in EXPORT_SEASONS:
                p = root / str(s) / "ratings.parquet"
                asof_by_arm[arm][s] = {
                    int(pid): float(val)
                    for pid, val in con.execute(
                        f"""
                        WITH last_d AS (SELECT MAX(as_of_date) AS d FROM read_parquet('{p}'))
                        SELECT r.player_id, r.o_impact + r.d_impact
                        FROM read_parquet('{p}') r, last_d
                        WHERE r.as_of_date = last_d.d
                        """
                    ).fetchall()
                }

    def _yoy_corr(series: Mapping[int, Mapping[int, float]]) -> dict[str, Any]:
        pairs: dict[str, float] = {}
        for s in EXPORT_SEASONS[:-1]:
            a, b = series[s], series[s + 1]
            common = sorted(set(a) & set(b))
            if len(common) < 20:
                continue
            va = np.array([a[p] for p in common], dtype=np.float64)
            vb = np.array([b[p] for p in common], dtype=np.float64)
            pairs[f"{s}_to_{s + 1}"] = round(float(np.corrcoef(va, vb)[0, 1]), 4)
        return {
            "pairs": pairs,
            "mean_r": round(float(np.mean(list(pairs.values()))), 4) if pairs else None,
        }

    return {
        "descriptive_arc": _yoy_corr(desc_by_season),
        "asof_arc": _yoy_corr(asof_by_arm["arc"]),
        "asof_loki": _yoy_corr(asof_by_arm["loki"]),
        "asof_loki_diag": _yoy_corr(asof_by_arm["loki_diag"]),
    }


def score_frozen(
    freeze_path: Path = FREEZE_PATH,
    out_dir: Path = M11_OUT_DIR,
    results_path: Path = RESULTS_PATH,
) -> dict[str, Any]:
    """Verify freeze record, run shared M11 harness on all 7 arms, and emit validation JSON."""
    freeze_record, freeze_sha = verify_freeze(freeze_path)
    out_dir.mkdir(parents=True, exist_ok=True)
    canonical = export_canonical_parquets(out_dir, freeze_sha)

    m11_out = out_dir / "m11_results"
    if not (m11_out / "benchmark.json").exists():
        m11_run.run(DATA_ROOT, M11_CACHE, M11_BASELINE, m11_out, canonical=canonical)

    m11_summary = json.loads((m11_out / "benchmark.json").read_text())
    ablation_deltas = _compute_ablation_paired_deltas(canonical, freeze_record["ablation_pairs"])
    stability = _compute_stability_diagnostics()

    # Load soft comparator xPM summary if present
    xpm_ref: dict[str, Any] | None = None
    xpm_path = RESEARCH / "xpm-validation-v1.json"
    if xpm_path.exists():
        xpm_data = json.loads(xpm_path.read_text())
        xpm_ref = {"source": "docs/research/xpm-validation-v1.json", "keys": list(xpm_data.keys())}

    report: dict[str, Any] = {
        "contract": CONTRACT,
        "freeze_sha256": freeze_sha,
        "frozen_parameters": freeze_record["frozen_parameters"],
        "cohorts": m11_summary["cohorts"],
        "diagnostics": m11_summary.get("diagnostics", {}),
        "ablation_paired_deltas": ablation_deltas,
        "stability_diagnostics": stability,
        "xpm_reference": xpm_ref,
    }
    results_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    return report


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ARC/LOKI M11 freeze and validation (#367).")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("freeze", help="Write docs/research/arc-loki-freeze-v1.json")
    sub.add_parser("score", help="Verify freeze and score ARC/LOKI on shared M11 harness")
    args = parser.parse_args(argv)
    if args.cmd == "freeze":
        rec = write_freeze()
        print(
            json.dumps(
                {
                    "frozen": str(FREEZE_PATH),
                    "sha256": _sha256_file(FREEZE_PATH),
                    "git_head": rec["git_head_at_freeze"],
                },
                indent=2,
            )
        )
    else:
        rep = score_frozen()
        print(
            json.dumps(
                {"results": str(RESULTS_PATH), "freeze_sha256": rep["freeze_sha256"]}, indent=2
            )
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
