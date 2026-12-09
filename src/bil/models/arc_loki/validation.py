"""Freeze-first M11 benchmark validation and mechanism ablations for ARC & LOKI (#367 / #459 / #460 / #468 / #470).

Implements ``docs/research/arc-loki-methodology.md`` §7, ADR-0060, and #459/#460/#468/#470 provenance:
1. ``freeze``: writes a new freeze record (default ``docs/research/arc-loki-freeze-v2.json``,
   overridable via ``--freeze-path``) hashing all code in ``src/bil/models/arc_loki/``,
   methodology spec, action-EV / ARC / LOKI manifests, and pre-2023 fitted parameters.
   Refuses to overwrite an existing freeze file, refuses to freeze on a dirty working tree,
   enforces matching ``code_sha256`` in ARC and LOKI build manifests, and resolves historical
   tag SHAs via ``git rev-parse``. Must be committed as a plain new commit (never ``--amend``)
   BEFORE running ``score``. Note: ``arc-loki-freeze-v2.json`` replays only at commit ``25eed2c``;
   any new model version must pass a new ``--freeze-path``.
2. ``score``: verifies the freeze record (default ``FREEZE_PATH``, overridable via
   ``--freeze-path``) matches disk, exports all 7 ARC/LOKI arms as canonical M11 interchange
   Parquets bound to ``freeze_sha256``, runs BIL's shared M11 harness (``bil.evaluation.m11_run.run``)
   and verifies ``m11_results/manifest.json`` binds every arm to the exact verified
   ``freeze_sha256`` (never reusing a mismatched cache), computes matched, calibrated (#403 dev
   intercepts), and demeaned (``var_mse`` analogue) paired possession deltas with game-clustered
   95% CIs, computes paired game-margin RMSE and log-loss 95% CIs for every ablation pair,
   computes next-season independent RAPM prediction diagnostics and xPM v2 comparator rows, and
   writes ``docs/research/arc-loki-validation-v3.json`` (explicitly labelled ``outcome_informed``).

Usage:
    uv run python -m bil.models.arc_loki.validation freeze [--freeze-path PATH]
    uv run python -m bil.models.arc_loki.validation score [--freeze-path PATH]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
from collections.abc import Mapping, Sequence
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import duckdb
import numpy as np
from numpy.typing import NDArray

from bil.evaluation import m11_inputs, m11_run
from bil.evaluation.m11 import (
    ContextHead,
    MinutesView,
    calibrate,
    daily_head,
    game_raw,
    possession_ratings,
)
from bil.evaluation.m11_inputs import (
    COHORTS,
    RESEARCH,
    archived_inputs,
    load_rows,
    match_games,
    match_possessions,
)
from bil.models.darko import validation as darko
from bil.models.expected_impact_outer import ADDENDUM, parse_config
from bil.models.lebron.luck import BOX_PINS
from bil.models.rapm.multiseason import paired_delta
from bil.models.refresh_cadence import _published_games
from bil.models.team_outcomes import BoxIndex, paired

FloatArray = NDArray[np.float64]
IntArray = NDArray[np.int64]

CONTRACT = "arc-loki-validation-issue-460-v2"
OUTCOME_STATUS = "outcome_informed"
ROOT = RESEARCH.parents[1]
FREEZE_PATH = RESEARCH / "arc-loki-freeze-v2.json"
RESULTS_PATH = RESEARCH / "arc-loki-validation-v3.json"

DATA_ROOT = ROOT / "data"
ARC_LOKI_DIR = DATA_ROOT / "processed" / "arc_loki"
ARC_DIR = ARC_LOKI_DIR / "arc_v2"
LOKI_DIR = ARC_LOKI_DIR / "loki_v2"
M11_CACHE = DATA_ROOT / "processed" / "m11" / "issue-347-four-model-v1" / "rating-cache"
M11_BASELINE = DATA_ROOT / "processed" / "openrapm" / "v3-run" / "baseline.npz"
M11_OUT_DIR = ARC_LOKI_DIR / "validation-v3"

ARC_ARMS: tuple[str, ...] = ("arc", "arc_unit_scale", "arc_box_reg")
LOKI_ARMS: tuple[str, ...] = ("loki", "loki_diag", "loki_no_aging", "loki_no_context")
ALL_ARMS: tuple[str, ...] = (*LOKI_ARMS, *ARC_ARMS)
EXPORT_SEASONS: tuple[int, ...] = (2021, 2022, 2023, 2024, 2025)
DEV_YEARS: tuple[int, ...] = (2021, 2022)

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
    "data/processed/arc_loki/arc_v2/manifest.json",
    "data/processed/arc_loki/arc_v2/dev_selection.json",
    "data/processed/arc_loki/loki_v2/manifest.json",
    "data/processed/arc_loki/loki_v2/loki_fit.json",
)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _git_rev_parse(ref: str, *, root: Path = ROOT) -> str:
    return subprocess.check_output(["git", "rev-parse", ref], cwd=root, text=True).strip()


def _git_head(*, root: Path = ROOT) -> str:
    return _git_rev_parse("HEAD", root=root)


def _git_is_dirty(*, root: Path = ROOT) -> bool:
    """Return True if tracked files in ``root`` have uncommitted changes."""
    out = subprocess.check_output(
        ["git", "status", "--porcelain", "--untracked-files=no"],
        cwd=root,
        text=True,
    )
    return bool(out.strip())


def verify_build_manifest_code_hashes(
    manifest: Mapping[str, Any],
    expected_code_hashes: Mapping[str, str],
    *,
    label: str,
) -> None:
    """Refuse to freeze unless a build manifest records ``code_sha256`` matching disk."""
    recorded = manifest.get("code_sha256")
    if not isinstance(recorded, Mapping):
        raise ValueError(
            f"Build manifest {label} is missing 'code_sha256'; rebuild artifacts before freezing."
        )
    for rel, expected in expected_code_hashes.items():
        actual = recorded.get(rel)
        if actual != expected:
            raise ValueError(
                f"Build manifest {label} code_sha256 mismatch for {rel}: "
                f"manifest={str(actual)[:12]!r}, disk={expected[:12]!r}"
            )


def write_freeze(
    freeze_path: Path = FREEZE_PATH,
    *,
    root: Path = ROOT,
    arc_dir: Path = ARC_DIR,
    loki_dir: Path = LOKI_DIR,
    action_ev_dir: Path | None = None,
    manifest_files: Sequence[str] = MANIFEST_FILES,
) -> dict[str, Any]:
    """Build and write the outcome-informed v2 freeze record for ARC and LOKI (#460 / #468)."""
    if freeze_path.exists():
        raise FileExistsError(
            f"Refusing to overwrite existing freeze record: {freeze_path}. "
            "Use a new freeze filename for a new version."
        )
    if _git_is_dirty(root=root):
        raise RuntimeError(
            "Refusing to freeze on a dirty working tree. Commit code and spec changes first, "
            "then run `freeze` and commit the freeze file as a plain new commit (never --amend)."
        )
    code_hashes = {rel: _sha256_file(root / rel) for rel in CODE_FILES}
    doc_hashes = {rel: _sha256_file(root / rel) for rel in DOC_FILES}
    manifest_hashes = {rel: _sha256_file(root / rel) for rel in manifest_files}

    aev_dir = action_ev_dir or (ARC_LOKI_DIR / "action_ev")
    arc_manifest = json.loads((arc_dir / "manifest.json").read_text())
    arc_dev = json.loads((arc_dir / "dev_selection.json").read_text())
    loki_manifest = json.loads((loki_dir / "manifest.json").read_text())
    action_ev_manifest = json.loads((aev_dir / "manifest.json").read_text())

    # Refuse to freeze unless both ARC and LOKI build manifests prove they ran on this exact code
    verify_build_manifest_code_hashes(arc_manifest, code_hashes, label="arc/manifest.json")
    verify_build_manifest_code_hashes(loki_manifest, code_hashes, label="loki/manifest.json")

    record: dict[str, Any] = {
        "contract": CONTRACT,
        "outcome_status": OUTCOME_STATUS,
        "git_head_at_freeze": _git_head(root=root),
        "prescoring_tags": {
            "m11c-prescoring-freeze": _git_rev_parse("m11c-prescoring-freeze", root=root),
            "m11c-prescoring-freeze-initial": _git_rev_parse(
                "m11c-prescoring-freeze-initial", root=root
            ),
        },
        "arms": list(ALL_ARMS),
        "primary_arms": ["loki", "arc"],
        "ablation_pairs": [
            ["arc", "arc_box_reg"],
            ["arc_unit_scale", "arc_box_reg"],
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
            "activity_window_days": arc_dev["activity_window_days"],
            "arc_h_lineup_seasons": arc_dev["h_lineup_seasons"],
            "arc_h_box_seasons": arc_dev["h_box_seasons"],
            "arc_k_ebv": arc_dev["k_ebv"],
            "arc_lambda_o": arc_dev["lambda_o"],
            "arc_lambda_d": arc_dev["lambda_d"],
            "arc_frozen_s_o": arc_dev["frozen_s_o"],
            "arc_frozen_s_d": arc_dev["frozen_s_d"],
            "arc_box_reg_h_box_seasons": arc_dev["box_reg_h_box_seasons"],
            "arc_box_reg_k_box": arc_dev["box_reg_k_box"],
            "arc_box_reg_frozen_s_o": arc_dev["box_reg_frozen_s_o"],
            "arc_box_reg_frozen_s_d": arc_dev["box_reg_frozen_s_d"],
            "loki_frozen_scales": loki_manifest["frozen_loki_scales"],
            "loki_frozen_arm_scales": loki_manifest["frozen_arm_scales"],
            "loki_cov_beats_diag_pre2023": loki_manifest["cov_beats_diag_pre2023"],
            "loki_cov_dev_mse_oos": loki_manifest["cov_dev_mse"],
            "loki_diag_dev_mse_oos": loki_manifest["diag_dev_mse"],
        },
        "zero_label_attestation": (
            "No published lumahoops.org ARC or LOKI rating outputs were read, downloaded, "
            "or used in any parameter fit, credit split, or model selection."
        ),
    }
    freeze_path.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")
    return record


def verify_freeze(
    freeze_path: Path = FREEZE_PATH,
    *,
    root: Path = ROOT,
) -> tuple[dict[str, Any], str]:
    """Verify the freeze record matches all code, docs, and manifests on disk."""
    if not freeze_path.exists():
        raise FileNotFoundError(f"Freeze record missing: {freeze_path}. Run `freeze` first.")
    record: dict[str, Any] = json.loads(freeze_path.read_text())
    for group in ("code_sha256", "docs_sha256", "manifests_sha256"):
        for rel, expected in record[group].items():
            actual = _sha256_file(root / rel)
            if actual != expected:
                raise ValueError(
                    f"Freeze hash mismatch for {rel}: expected {expected[:12]}, got {actual[:12]}"
                )
    return record, _sha256_file(freeze_path)


def verify_benchmark_binding(
    m11_out: Path,
    expected_arms: Sequence[str],
    expected_freeze_sha: str,
) -> dict[str, Any]:
    """Verify that m11_out/manifest.json binds every arm to ``expected_freeze_sha``."""
    manifest_path = m11_out / "manifest.json"
    bench_path = m11_out / "benchmark.json"
    if not manifest_path.exists() or not bench_path.exists():
        raise FileNotFoundError(f"Missing M11 benchmark outputs in {m11_out}")
    manifest: dict[str, Any] = json.loads(manifest_path.read_text())
    bindings = manifest.get("adapter_config_hashes", {})
    for arm in expected_arms:
        bound = bindings.get(arm)
        if bound != expected_freeze_sha:
            raise ValueError(
                f"Benchmark binding mismatch for {arm}: bound={bound!r}, "
                f"expected freeze={expected_freeze_sha!r}"
            )
    return manifest


def export_canonical_parquets(
    out_dir: Path,
    config_hash: str,
    *,
    seasons: Sequence[int] = EXPORT_SEASONS,
    arc_dir: Path = ARC_DIR,
    loki_dir: Path = LOKI_DIR,
) -> dict[str, tuple[Path, str]]:
    """Export all 7 ARC/LOKI arms as canonical M11 interchange Parquets.

    For any scheduled game date without canonical PBP rows (e.g. 2024-12-09),
    causally carries forward the most recent strictly earlier pregame snapshot
    with ``fit_through = src_d - 1 day``.
    """
    export_dir = out_dir / "canonical"
    export_dir.mkdir(parents=True, exist_ok=True)
    canonical: dict[str, tuple[Path, str]] = {}

    game_dates_by_season: dict[int, set[date]] = {}
    with duckdb.connect() as con:
        for s in seasons:
            label = f"{s}-{str(s + 1)[-2:]}"
            tlog = DATA_ROOT / "raw" / label / BOX_PINS[s][0] / "team_game_logs.parquet"
            if tlog.exists():
                game_dates_by_season[s] = {
                    d
                    for (d,) in con.execute(
                        f"SELECT DISTINCT game_date FROM read_parquet('{tlog}') "
                        "WHERE game_date IS NOT NULL"
                    ).fetchall()
                }
            else:
                game_dates_by_season[s] = set()

    for arm in ALL_ARMS:
        src_root = (arc_dir if arm in ARC_ARMS else loki_dir) / "asof" / arm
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
                src_fit_through = src_d - timedelta(days=1)
                union_parts.append(
                    f"""
                    SELECT '{arm}' AS model_id,
                           '{config_hash}' AS config_hash,
                           'pregame' AS clock_type,
                           CAST({s} AS INTEGER) AS season,
                           DATE '{missing_d.isoformat()}' AS as_of_date,
                           DATE '{src_fit_through.isoformat()}' AS fit_through,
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


def compute_paired_possession_views(
    y: FloatArray,
    pred_cand: FloatArray,
    pred_ref: FloatArray,
    intercept_cand: float,
    intercept_ref: float,
    clusters: IntArray,
) -> dict[str, dict[str, Any]]:
    """Compute matched, #403-calibrated, and demeaned (var_mse analogue) paired deltas."""
    cl = {"game": clusters}
    matched = paired_delta(y, pred_cand, pred_ref, cl)
    calibrated = paired_delta(y, pred_cand + intercept_cand, pred_ref + intercept_ref, cl)
    demeaned = paired_delta(
        y,
        pred_cand + float(np.mean(y - pred_cand)),
        pred_ref + float(np.mean(y - pred_ref)),
        cl,
    )
    return {
        "matched": matched,
        "calibrated": calibrated,
        "demeaned": demeaned,
    }


def _compute_ablation_paired_deltas(
    canonical: Mapping[str, tuple[Path, str]],
    ablation_pairs: Sequence[Sequence[str]],
    dev_intercepts: Mapping[str, float],
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    """Compute matched/calibrated/demeaned possession CIs and game RMSE/log-loss CIs."""
    ctx_data = json.loads((RESEARCH / "m11-context-freeze.json").read_text())
    head = ContextHead(
        fit_through=date.fromisoformat(ctx_data["fit_through"]),
        level=float(ctx_data["level"]),
        gamma=np.asarray(ctx_data["gamma"], dtype=np.float64),
    )
    _, captures = archived_inputs(DATA_ROOT, M11_BASELINE)
    published, _ = _published_games(DATA_ROOT / "processed")
    pace = float(published["pace"])
    logs, games = darko._load_all_logs_and_games(
        DATA_ROOT / "raw", parse_config(ADDENDUM.read_text())
    )
    index = BoxIndex.build(logs)
    dev_games = [
        g
        for g in games
        if g.season in DEV_YEARS and not g.playoff and g.home is not None and g.away is not None
    ]

    # Fit per-arm game calibration heads on 2021-22 dev games (exact M11 protocol)
    game_heads: dict[str, dict[str, dict[str, float]]] = {"projected": {}, "actual": {}}
    for arm in ALL_ARMS:
        adapter = m11_inputs.load_rating_adapter(
            arm, DATA_ROOT, M11_CACHE / "replay.duckdb", DEV_YEARS, canonical=canonical[arm]
        )
        for slot in ("projected", "actual"):
            view: MinutesView = "projected" if slot == "projected" else "actual"
            raw, _ = game_raw(dev_games, index, adapter, pace, view=view, established=False)
            game_heads[slot][arm] = daily_head(dev_games, raw)

    poss_out: dict[str, dict[str, Any]] = {}
    game_out: dict[str, dict[str, Any]] = {}

    for label, (seasons, _) in COHORTS.items():
        capture = captures[label]
        with TemporaryDirectory(prefix="arc-loki-ablate-") as tmp:
            rows = load_rows(DATA_ROOT / "processed", seasons, Path(tmp))
            selected = match_possessions(rows, capture)
            y = rows.y[selected]
            clusters = rows.game[selected]
            offset = head.offset(rows, selected)

            preds: dict[str, FloatArray] = {}
            adapters: dict[str, Any] = {}
            for arm in ALL_ARMS:
                adapter = m11_inputs.load_rating_adapter(
                    arm, DATA_ROOT, M11_CACHE / "replay.duckdb", seasons, canonical=canonical[arm]
                )
                adapters[arm] = adapter
                sig = possession_ratings(rows, selected, adapter).signal
                preds[arm] = head.level + offset + sig

            pair_poss: dict[str, Any] = {}
            for cand, ref in ablation_pairs:
                pair_poss[f"{cand}_vs_{ref}"] = compute_paired_possession_views(
                    y,
                    preds[cand],
                    preds[ref],
                    float(dev_intercepts[cand]),
                    float(dev_intercepts[ref]),
                    clusters,
                )
            poss_out[label] = pair_poss

            # Paired game margin RMSE & log-loss 95% CIs on projected and actual minutes
            actual_games = match_games(games, capture, seasons)
            margin = np.asarray([g.margin for g in actual_games], dtype=np.float64)
            game_clusters = {"game": np.arange(len(actual_games), dtype=np.int64)}
            pair_games: dict[str, dict[str, Any]] = {"projected": {}, "actual": {}}
            for slot in ("projected", "actual"):
                view_s: MinutesView = "projected" if slot == "projected" else "actual"
                cal_preds: dict[str, tuple[FloatArray, FloatArray]] = {}
                for arm in ALL_ARMS:
                    raw_g, _ = game_raw(
                        actual_games, index, adapters[arm], pace, view=view_s, established=False
                    )
                    cal_preds[arm] = calibrate(raw_g, game_heads[slot][arm])
                for cand, ref in ablation_pairs:
                    pair_games[slot][f"{cand}_vs_{ref}"] = paired(
                        margin, cal_preds[cand], cal_preds[ref], game_clusters
                    )
            game_out[label] = pair_games

    return poss_out, game_out


def _compute_next_season_rapm_prediction() -> dict[str, Any]:
    """Evaluate season-end as-of ratings predicting next-season independent zero-prior RAPM."""
    target_dir = DATA_ROOT / "processed" / "openrapm" / "v3" / "descriptive"
    pairs = ((2022, 2023), (2023, 2024))
    results: dict[str, dict[str, Any]] = {}

    with duckdb.connect() as con:
        targets: dict[int, dict[int, tuple[float, float]]] = {}
        for _, next_s in pairs:
            tp = target_dir / str(next_s) / "ratings.parquet"
            if not tp.exists():
                continue
            targets[next_s] = {
                int(pid): (float(rapm_tot), float(poss))
                for pid, rapm_tot, poss in con.execute(
                    f"SELECT player_id, rapm_total, possessions FROM read_parquet('{tp}') "
                    "WHERE possessions >= 500"
                ).fetchall()
            }

        for arm in ALL_ARMS:
            root = (ARC_DIR if arm in ARC_ARMS else LOKI_DIR) / "asof" / arm
            arm_pairs: dict[str, dict[str, float | int]] = {}
            for s, next_s in pairs:
                if next_s not in targets:
                    continue
                rp = root / str(s) / "ratings.parquet"
                if not rp.exists():
                    continue
                preds = {
                    int(pid): float(val)
                    for pid, val in con.execute(
                        f"""
                        WITH last_d AS (SELECT MAX(as_of_date) AS d FROM read_parquet('{rp}'))
                        SELECT r.player_id, r.o_impact + r.d_impact
                        FROM read_parquet('{rp}') r, last_d
                        WHERE r.as_of_date = last_d.d
                        """
                    ).fetchall()
                }
                common = sorted(set(preds) & set(targets[next_s]))
                if len(common) < 20:
                    continue
                x = np.array([preds[p] for p in common], dtype=np.float64)
                y = np.array([targets[next_s][p][0] for p in common], dtype=np.float64)
                w = np.array([targets[next_s][p][1] for p in common], dtype=np.float64)
                wn = w / float(w.sum())
                mx = float(wn @ x)
                my = float(wn @ y)
                cov = float(wn @ ((x - mx) * (y - my)))
                sx = float(np.sqrt(wn @ ((x - mx) ** 2)))
                sy = float(np.sqrt(wn @ ((y - my) ** 2)))
                r_w = cov / max(sx * sy, 1e-12)
                rmse_w = float(np.sqrt(wn @ ((x - y) ** 2)))
                arm_pairs[f"{s}_to_{next_s}"] = {
                    "n_players": len(common),
                    "weighted_r": round(r_w, 4),
                    "weighted_rmse": round(rmse_w, 4),
                }
            if arm_pairs:
                results[arm] = {
                    "pairs": arm_pairs,
                    "mean_weighted_r": round(
                        float(np.mean([v["weighted_r"] for v in arm_pairs.values()])), 4
                    ),
                    "mean_weighted_rmse": round(
                        float(np.mean([v["weighted_rmse"] for v in arm_pairs.values()])), 4
                    ),
                }
    return results


def _load_xpm_v2_comparator() -> dict[str, Any] | None:
    """Load frozen xPM v2 shared M11 benchmark rows if present on disk."""
    xpm_bench = DATA_ROOT / "processed" / "xpm-validation-v2" / "shared" / "benchmark.json"
    xpm_freeze = RESEARCH / "xpm-freeze-v2.json"
    if not xpm_bench.exists() or not xpm_freeze.exists():
        return None
    xb = json.loads(xpm_bench.read_text())
    out: dict[str, Any] = {
        "source": "data/processed/xpm-validation-v2/shared/benchmark.json",
        "freeze_sha256": _sha256_file(xpm_freeze),
        "cohorts": {},
    }
    for coh in ("outer_gold_2023_25", "silver_2025_26"):
        cm = xb["cohorts"][coh]["possessions"]["context_matched"]
        cal = xb["cohorts"][coh]["possessions"]["context_calibrated"]
        gp = xb["cohorts"][coh]["games"]["projected"]["arms"]["xpm"]
        ga = xb["cohorts"][coh]["games"]["actual"]["arms"]["xpm"]
        out["cohorts"][coh] = {
            "poss_mse_matched": cm["mse"]["xpm"],
            "poss_var_mse": cm["decomposition"]["xpm"]["var_mse"],
            "poss_bias_sq": cm["decomposition"]["xpm"]["bias_sq"],
            "poss_mse_calibrated": cal["mse"]["xpm"],
            "proj_margin_rmse": gp["margin_rmse"],
            "proj_log_loss": gp["log_loss"],
            "proj_brier": gp["brier"],
            "proj_cal_intercept": gp["calibration"]["intercept"],
            "proj_cal_slope": gp["calibration"]["slope"],
            "actual_margin_rmse": ga["margin_rmse"],
            "actual_log_loss": ga["log_loss"],
        }
    return out


def _compute_stability_diagnostics() -> dict[str, Any]:
    """Compare year-to-year stability (r) of descriptive ARC vs. daily as-of ARC & LOKI.

    Note: multi-season as-of snapshots overlap heavily under 1.5/3.0-season decay and retain
    inactive players, so high r reflects mechanical overlap rather than independent stability.
    """
    desc_by_season: dict[int, dict[int, float]] = {}
    with duckdb.connect() as con:
        for s in EXPORT_SEASONS:
            p = ARC_DIR / "descriptive" / f"{s}.parquet"
            desc_by_season[s] = {
                int(pid): float(val)
                for pid, val in con.execute(
                    f"SELECT player_id, arc FROM read_parquet('{p}')"
                ).fetchall()
            }

    asof_by_arm: dict[str, dict[int, dict[int, float]]] = {"arc": {}, "loki": {}, "loki_diag": {}}
    with duckdb.connect() as con:
        for arm in asof_by_arm:
            root = (ARC_DIR if arm == "arc" else LOKI_DIR) / "asof" / arm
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
        "caveat": (
            "Multi-season as-of snapshots share underlying games under multi-season decay, "
            "so high r reflects mechanical overlap rather than independent year-to-year stability."
        ),
        "descriptive_single_season_arc": _yoy_corr(desc_by_season),
        "asof_arc": _yoy_corr(asof_by_arm["arc"]),
        "asof_loki": _yoy_corr(asof_by_arm["loki"]),
        "asof_loki_diag": _yoy_corr(asof_by_arm["loki_diag"]),
    }


def score_frozen(
    freeze_path: Path = FREEZE_PATH,
    out_dir: Path = M11_OUT_DIR,
    results_path: Path = RESULTS_PATH,
) -> dict[str, Any]:
    """Verify freeze, run shared M11 harness with strict binding check, and emit validation JSON."""
    freeze_record, freeze_sha = verify_freeze(freeze_path)
    out_dir.mkdir(parents=True, exist_ok=True)
    canonical = export_canonical_parquets(out_dir, freeze_sha)

    m11_out = out_dir / "m11_results"
    if m11_out.exists():
        shutil.rmtree(m11_out)
    # Always run M11 harness freshly against the verified freeze (never trust a mismatched cache)
    m11_run.run(DATA_ROOT, M11_CACHE, M11_BASELINE, m11_out, canonical=canonical)
    m11_manifest = verify_benchmark_binding(m11_out, ALL_ARMS, freeze_sha)
    m11_summary = json.loads((m11_out / "benchmark.json").read_text())

    dev_intercepts = m11_manifest["development_intercepts"]
    ablation_poss, ablation_games = _compute_ablation_paired_deltas(
        canonical, freeze_record["ablation_pairs"], dev_intercepts
    )
    next_season_rapm = _compute_next_season_rapm_prediction()
    stability = _compute_stability_diagnostics()
    xpm_v2 = _load_xpm_v2_comparator()

    report: dict[str, Any] = {
        "contract": CONTRACT,
        "outcome_status": OUTCOME_STATUS,
        "freeze_sha256": freeze_sha,
        "frozen_parameters": freeze_record["frozen_parameters"],
        "development_intercepts": dev_intercepts,
        "cohorts": m11_summary["cohorts"],
        "ablation_paired_possessions": ablation_poss,
        "ablation_paired_games": ablation_games,
        "next_season_independent_rapm": next_season_rapm,
        "stability_diagnostics": stability,
        "xpm_v2_comparator": xpm_v2,
        "preregistered_deviations": {
            "pulse_m11b_comparator": (
                "M11b PULSE (#361) has not yet published a frozen daily M11 validation export."
            ),
            "u1_alpha_ast_ablation": (
                "Alpha_ast fixed at 0.25 (v1 action-EV layer unchanged in #460); sensitivity "
                "ablation over {0.0, 0.40} remains deferred to a future action-EV study."
            ),
            "rookie_paired_cis": (
                "Rookie and low-minute comparisons use M11's point var_mse slice values; "
                "paired game-clustered CIs on player-level rookie slices are not yet in M11."
            ),
        },
    }
    results_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    return report


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "ARC/LOKI M11 freeze and validation (#367/#459/#460/#468/#470). "
            "Note: arc-loki-freeze-v2.json replays only at commit 25eed2c; pass a new "
            "--freeze-path for any new version and commit it as a plain new commit (never --amend)."
        )
    )
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_freeze = sub.add_parser(
        "freeze",
        help="Write a new freeze record after verifying clean tree and build code hashes",
    )
    p_freeze.add_argument(
        "--freeze-path",
        type=Path,
        default=FREEZE_PATH,
        help=f"Destination freeze JSON path (default: {FREEZE_PATH.name}; must not already exist)",
    )
    p_score = sub.add_parser(
        "score",
        help="Verify freeze and score ARC/LOKI on shared M11 harness (v2 replays only at 25eed2c)",
    )
    p_score.add_argument(
        "--freeze-path",
        type=Path,
        default=FREEZE_PATH,
        help=f"Committed freeze JSON path to verify (default: {FREEZE_PATH.name})",
    )
    args = parser.parse_args(argv)
    freeze_path: Path = args.freeze_path
    if args.cmd == "freeze":
        rec = write_freeze(freeze_path)
        print(
            json.dumps(
                {
                    "frozen": str(freeze_path),
                    "sha256": _sha256_file(freeze_path),
                    "git_head": rec["git_head_at_freeze"],
                },
                indent=2,
            )
        )
    else:
        rep = score_frozen(freeze_path)
        print(
            json.dumps(
                {
                    "results": str(RESULTS_PATH),
                    "freeze_sha256": rep["freeze_sha256"],
                    "outcome_status": rep["outcome_status"],
                },
                indent=2,
            )
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
