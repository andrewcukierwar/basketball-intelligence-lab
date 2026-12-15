"""Issue #685 grading fork: #607 context-matched grading for any pinned ratings CSV.

This is an additive fork of the frozen #607 grader
(``bil.models.m12_possession_grading``, imported read-only). Where #607 is
hard-pinned to the #548 CSV (SHA pin + #548-evidence validation), this module
grades *any* sha256-pinned ratings CSV carrying the v1 rating fields on the
same context-matched shared-key possession pool, against:

* the #548 v1 ratings (the frozen pin ``RATINGS_CSV_SHA256``),
* the ten-arm fixture ensembles (``ensemble_all`` / ``ensemble_base``), and
* every M11 arm's fixture ``matched_<arm>`` prediction, recomputed on the
  identical common pool.

Pool definition (per fold, review r1 fix): the FIXED #548 gate pool —
fixture regular-season keys intersected with exact panel/fixture ``y``
agreement and #548 support (the exact #607 pool) — identical keys for every
arm, candidate or comparator. A candidate that carries any ratings for a
fold season must have full support and finite combined/intercept on *every*
gate-pool row; fallbacks are the candidate CSV's responsibility (walk
exports emit a row for every player), and anything less fails closed naming
the label/season/support-rate instead of shrinking the pool around missing
players or days. A candidate with no ratings at all for a fold season (e.g.
the dev-only #641 export on Gold folds) is reported absent for that fold
with null level-free entries and does not touch the pool. Pooled-Gold
per-arm level-free values are emitted only for arms present in *every*
Gold fold (computed over all Gold gate-pool rows, identical keys); arms
absent from any Gold fold are pooled ``null`` with the reason recorded,
while paired candidate-minus-comparator deltas are always computed on
identical keys over the folds where the candidate is present and labelled
with those folds/n. The reproduction gate is the pooled-Gold #548-only
pool: #548 context-matched level-free MSE 14259.13 and ten-arm 14251.63
must reproduce within 0.05 or the run fails closed.

Paired contrasts are Monday-week bootstrap (10,000 draws, seed 535) via
``bil.models.m12_luck.paired_contrast``; the per-candidate eight-arm block
(including walk-forward recalibration diagnostics) reuses
``summarize_shared`` from #607 with the candidate aliased onto the ``bil548_*``
keys. Gold folds are previously inspected and Silver 2025-26 is
development-exposed: all grading here is retrospective and descriptive.

Next-season zero-prior RAPM correlation follows the M11 study semantics
(``bil.evaluation.m11_run._next_season_target`` +
``bil.evaluation.m11.player_diagnostics``): the rating table at the last
origin of season Y against the exposure-centered zero-prior RAPM target fit
on season Y+1 alone (alpha ``0.05*n/2``, min 250 next-season possessions per
side). Alongside the M11 unweighted Pearson/RMSE we report exposure-weighted
Pearson (weights = min(next-season offensive, defensive) possession counts)
and Spearman, as frozen in the #666 core spec section 6.

K0 follows #641 (``bil.models.m12_impact_ftaware.k0_compare``): same-season
zero-prior target (ridges 2000/4000) versus opening-day ratings, equal-player
centered RMSE on the >=250-possession cohort. Because this module grades
arbitrary candidates (not only a v1 control pair), K0 is reported absolute
(candidate against itself as control, delta identically zero) and, whenever
the #548 opening table exists for that season, as candidate-minus-#548.

Claim labels: pool/contrast algebra Documented (#607); gate constants
Documented (#607 study); next-season target Documented (M11 study code);
weighted/Spearman additions Original (#685, frozen by spec).
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
import tempfile
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bil.evaluation.m12_reference import REFERENCE_CONTENT_SHA256, read_fixture
from bil.models.m12_impact import PossessionPanel, load_possession_panel
from bil.models.m12_luck import BOOTSTRAP_DRAWS, BOOTSTRAP_SEED, arm_metrics, paired_contrast
from bil.models.m12_possession_grading import (
    BIL_COMBINED,
    BIL_CONTEXT_MATCHED,
    CONTEXT_ONLY,
    FOLDS,
    GOLD_LABELS,
    PRIOR_ONLY,
    RATINGS_CSV_SHA256,
    RESIDUAL_COMPONENT,
    TEAM_DAILY,
    TEN_ARM,
    TEN_ARM_BASE,
    RatingDay,
    _ensure_registration_cwd,
    _peak_memory_bytes,
    _possession_seqs,
    _require_outside_repo,
    _sha256_file,
    bil_fold_predictions,
    common_indices,
    context_matched_bil,
    load_ratings_csv,
    summarize_shared,
)

VERSION = "m12-v2-grading-issue-685-v1"
EVIDENCE_LABEL = "retrospective_proxy_development"
V1_548_LABEL = "v1_548"
V1_548_SHA256 = RATINGS_CSV_SHA256
GATE_V1_CTX_LF = 14259.13
GATE_TEN_ARM_LF = 14251.63
GATE_TOLERANCE = 0.05
# Mirrors bil.evaluation.m11_final.ARMS / m12_reference.ARMS (kept literal so
# importing this module stays light and filesystem-free; presence of every
# ``matched_<arm>`` key is verified against the fixture at run time).
M11_ARMS: tuple[str, ...] = (
    "epm_v2",
    "ei_daily",
    "darko_dpm",
    "lebron",
    "openrapm",
    "pipm_classic",
    "bpm_bpm2",
    "xpm",
    "current_pulse",
    "arc",
)
# Columns load_ratings_csv requires; a v1-fieldnames CSV carries all of them
# (extra v1 columns are ignored by the #607 loader, as in #607 itself).
REQUIRED_RATING_COLUMNS: tuple[str, ...] = (
    "season_start_year",
    "origin_date",
    "scoring_intercept_per100",
    "player_id",
    "off_per100",
    "def_per100",
    "prior_off_per100",
    "prior_def_per100",
    "residual_off_per100",
    "residual_def_per100",
)
DEFAULT_V1_RATINGS_CSV = Path(
    "/private/var/folders/3v/1hxvmw1s3_sdqzk17lv2bmgc0000gn/T/opencode/m12548/ratings.csv"
)
DEFAULT_REFERENCE_FIXTURE = Path("/private/tmp/bil570/reference-v1")
DEFAULT_FTAWARE_ROOT = Path("/private/tmp/bil641/stint-split-v1.1-ftaware")
FloatArray = NDArray[np.float64]
IntArray = NDArray[np.int64]
BoolArray = NDArray[np.bool_]
# (offense, defense, total) per player.
PlayerTable = Mapping[int, tuple[float, float, float]]


@dataclass(frozen=True)
class CandidateSpec:
    """One sha256-pinned candidate ratings CSV under a short label."""

    label: str
    path: Path
    sha256: str

    def validate(self) -> None:
        if not self.label or any(c.isspace() for c in self.label):
            raise ValueError(f"invalid candidate label {self.label!r}")
        if len(self.sha256) != 64 or any(c not in "0123456789abcdef" for c in self.sha256.lower()):
            raise ValueError(f"{self.label}: sha256 pin must be 64 hex characters")


def validate_candidate_specs(specs: Sequence[CandidateSpec]) -> None:
    if not specs:
        raise ValueError("at least one candidate --ratings/--sha256/--label triple is required")
    labels = [s.label for s in specs]
    if len(set(labels)) != len(labels):
        raise ValueError(f"duplicate candidate labels: {labels}")
    if V1_548_LABEL in labels:
        raise ValueError(f"label {V1_548_LABEL!r} is reserved for the #548 comparator")
    for spec in specs:
        spec.validate()


def ratings_header(path: Path) -> list[str]:
    """CSV header of a ratings file (fail closed if a required column is absent)."""
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.reader(handle)
        header = next(reader, [])
    missing = [c for c in REQUIRED_RATING_COLUMNS if c not in header]
    if missing:
        raise ValueError(f"{path}: ratings CSV is missing required v1 columns {missing}")
    return header


def assert_no_duplicate_rating_rows(path: Path) -> int:
    """Fail closed on any duplicate (season/fold, origin_date, player_id) row.

    The frozen #607 ``load_ratings_csv`` (imported read-only) silently keeps
    the last row when a player-day appears twice; this fork-side wrapper
    rejects duplicates outright (conflicting or identical) before loading,
    so a producer accident can never silently redefine a rating. Returns
    the data-row count.
    """
    seen: set[tuple[int, str, int]] = set()
    count = 0
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        missing = [c for c in REQUIRED_RATING_COLUMNS if c not in (reader.fieldnames or [])]
        if missing:
            raise ValueError(f"{path}: ratings CSV is missing required v1 columns {missing}")
        for lineno, row in enumerate(reader, start=2):
            key = (int(row["season_start_year"]), row["origin_date"], int(row["player_id"]))
            if key in seen:
                raise ValueError(
                    f"{path}: duplicate ratings row at line {lineno} for "
                    f"(season_start_year={key[0]}, origin_date={key[1]}, "
                    f"player_id={key[2]}); duplicate player-day rows fail closed "
                    "(the #607 loader would otherwise silently keep the last row)"
                )
            seen.add(key)
            count += 1
    return count


def opening_ratings(
    ratings: Mapping[tuple[int, int], RatingDay], season: int
) -> dict[int, tuple[float, float]] | None:
    """First-origin (off, def) per player for a season; ``None`` when absent."""
    days = [origin for (year, origin) in ratings if year == season]
    if not days:
        return None
    day = ratings[(season, min(days))]
    return {pid: (vals[0], vals[1]) for pid, vals in day.values.items()}


def last_origin_table(
    ratings: Mapping[tuple[int, int], RatingDay], season: int
) -> dict[int, tuple[float, float, float]] | None:
    """Last-origin (off, def, off+def) table for a season; ``None`` when absent."""
    days = [origin for (year, origin) in ratings if year == season]
    if not days:
        return None
    day = ratings[(season, max(days))]
    return {pid: (vals[0], vals[1], vals[0] + vals[1]) for pid, vals in day.values.items()}


def check_reproduction_gate(
    v1_ctx_lf: float | None, ten_arm_lf: float | None, *, tol: float = GATE_TOLERANCE
) -> dict[str, Any]:
    """Fail closed unless the pooled-Gold #607 numbers reproduce within ``tol``."""
    record: dict[str, Any] = {
        "v1_548_context_matched_level_free_mse": v1_ctx_lf,
        "v1_548_expected": GATE_V1_CTX_LF,
        "ten_arm_level_free_mse": ten_arm_lf,
        "ten_arm_expected": GATE_TEN_ARM_LF,
        "tolerance": tol,
    }
    if v1_ctx_lf is None or ten_arm_lf is None:
        raise ValueError(f"reproduction gate: missing pooled-Gold level-free MSE ({record})")
    record["v1_548_gap"] = abs(v1_ctx_lf - GATE_V1_CTX_LF)
    record["ten_arm_gap"] = abs(ten_arm_lf - GATE_TEN_ARM_LF)
    if record["v1_548_gap"] > tol or record["ten_arm_gap"] > tol:
        raise ValueError(
            "reproduction gate failed closed: pooled-Gold #607 level-free MSEs did not "
            f"reproduce within {tol} ({record})"
        )
    record["passed"] = True
    return record


# --- correlations (M11 semantics + frozen weighted/Spearman additions) -----------------------


def _average_ranks(values: FloatArray) -> FloatArray:
    order = np.argsort(values, kind="stable")
    ranks = np.empty(len(values), dtype=np.float64)
    sorted_vals = values[order]
    start = 0
    while start < len(values):
        stop = start + 1
        while stop < len(values) and sorted_vals[stop] == sorted_vals[start]:
            stop += 1
        ranks[order[start:stop]] = 0.5 * (start + stop - 1) + 1.0
        start = stop
    return ranks


def weighted_pearson(a: FloatArray, b: FloatArray, weights: FloatArray) -> float | None:
    if len(a) < 2 or float(np.sum(weights)) <= 0.0:
        return None
    w = np.asarray(weights, dtype=np.float64)
    mean_a = float(np.average(a, weights=w))
    mean_b = float(np.average(b, weights=w))
    da, db = a - mean_a, b - mean_b
    denom = float(np.sqrt(np.sum(w * da**2) * np.sum(w * db**2)))
    return None if denom <= 0.0 else float(np.sum(w * da * db) / denom)


def spearman(a: FloatArray, b: FloatArray) -> float | None:
    if len(a) < 2:
        return None
    ra, rb = (
        _average_ranks(np.asarray(a, dtype=np.float64)),
        _average_ranks(np.asarray(b, dtype=np.float64)),
    )
    if float(np.std(ra)) <= 0.0 or float(np.std(rb)) <= 0.0:
        return None
    return float(np.corrcoef(ra, rb)[0, 1])


def player_correlations(
    table_a: PlayerTable,
    table_b: PlayerTable,
    weights: Mapping[int, float] | None = None,
) -> dict[str, Any]:
    """Pairwise-intersection O/D/total correlations between two player tables."""
    ids = sorted(set(table_a) & set(table_b))
    if not ids:
        return {"players": 0, "roles": {}}
    arr_a = np.array([table_a[p] for p in ids], dtype=np.float64)
    arr_b = np.array([table_b[p] for p in ids], dtype=np.float64)
    if weights is not None:
        w = np.array([float(weights.get(p, 0.0)) for p in ids], dtype=np.float64)
    else:
        w = np.ones(len(ids), dtype=np.float64)
    roles: dict[str, Any] = {}
    for col, role in enumerate(("offense", "defense", "total")):
        a, b = arr_a[:, col], arr_b[:, col]
        roles[role] = {
            "pearson": float(np.corrcoef(a, b)[0, 1])
            if len(ids) > 1 and a.std() and b.std()
            else None,  # noqa: E501
            "weighted_pearson": weighted_pearson(a, b, w),
            "spearman": spearman(a, b),
            "rmse": float(np.sqrt(np.mean((a - b) ** 2))),
            "mean_difference": float(np.mean(a - b)),
            "n": len(ids),
        }
    return {"players": len(ids), "roles": roles}


def next_season_correlations(
    tables: Mapping[str, Mapping[int, PlayerTable]],
    targets: Mapping[int, PlayerTable],
    exposures: Mapping[int, Mapping[int, float]] | None = None,
) -> dict[str, Any]:
    """M11 next-season correlations for every (label, season Y) with a Y+1 target.

    ``tables[label][Y]`` is the rating table at the last origin of season Y;
    ``targets[Y+1]`` is the zero-prior RAPM target fit on season Y+1. The
    ``m11_player_diagnostics`` block is the verbatim M11 computation
    (unweighted Pearson/RMSE on the pairwise intersection); ``weighted`` adds
    the frozen exposure-weighted Pearson and Spearman.
    """
    from bil.evaluation.m11 import player_diagnostics

    out: dict[str, Any] = {}
    for label, by_season in tables.items():
        per_season: dict[str, Any] = {}
        for season, table in sorted(by_season.items()):
            target = targets.get(season + 1)
            if target is None:
                continue
            diag = player_diagnostics({"rating": dict(table), "independent_rapm": dict(target)})
            pair = diag["pairs"].get("independent_rapm__rating", {})
            weights = exposures.get(season + 1) if exposures is not None else None
            weighted = player_correlations(table, target, weights)
            per_season[str(season)] = {
                "target_season": season + 1,
                "players": diag["players"],
                "m11_player_diagnostics": pair,
                "weighted": weighted,
                "weight_definition": "min(next-season offensive, defensive) possession counts"
                if weights is not None
                else None,
            }
        if per_season:
            out[label] = per_season
    return out


def next_season_target_for_season(rows: Any, season: int) -> dict[int, tuple[float, float, float]]:
    """Verbatim M11 ``_next_season_target`` (lazy import keeps module import light)."""
    from bil.evaluation.m11_run import _next_season_target

    result: dict[int, tuple[float, float, float]] = _next_season_target(rows, season)
    return result


def target_exposures(rows: Any, season: int) -> dict[int, float]:
    """Min(offensive, defensive) possession counts per player in one season."""
    at = np.flatnonzero(np.asarray(rows.season) == season)

    def _counts(side: NDArray[Any]) -> dict[int, int]:
        ids, counts = np.unique(np.asarray(side)[at].ravel(), return_counts=True)
        return {
            int(pid): int(count) for pid, count in zip(ids.tolist(), counts.tolist(), strict=True)
        }

    off_counts = _counts(np.asarray(rows.offense))
    def_counts = _counts(np.asarray(rows.defense))
    return {
        pid: float(min(off_counts.get(pid, 0), def_counts.get(pid, 0)))
        for pid in set(off_counts) | set(def_counts)
    }


def compute_next_season_targets(
    processed_root: Path, target_seasons: Sequence[int], *, work_dir: Path | None = None
) -> tuple[dict[int, dict[int, tuple[float, float, float]]], dict[int, dict[int, float]]]:
    """Load M11 rows for the target seasons and fit each zero-prior RAPM target."""
    from bil.evaluation.m11_inputs import load_rows

    targets: dict[int, dict[int, tuple[float, float, float]]] = {}
    exposures: dict[int, dict[int, float]] = {}
    if not target_seasons:
        return targets, exposures
    with tempfile.TemporaryDirectory(prefix="m12v2-grading-rows-", dir=work_dir) as tmp:
        rows = load_rows(processed_root, list(target_seasons), Path(tmp))
    for season in target_seasons:
        targets[int(season)] = next_season_target_for_season(rows, int(season))
        exposures[int(season)] = target_exposures(rows, int(season))
    return targets, exposures


def m11_end_of_season_tables(
    data_root: Path, seasons: Sequence[int], *, repo_root: Path | None = None
) -> tuple[dict[str, dict[int, dict[int, tuple[float, float, float]]]], dict[str, Any]]:
    """Best-effort end-of-season rating tables for every M11 arm on disk.

    Canonical arms load their frozen parquet artifact (paths/config hashes
    from the committed M11-final freeze); replay arms load the pinned replay
    cache; OpenRAPM loads its frozen as-of parquet. The table for a season is
    the snapshot at that arm's latest available pregame day in the season
    (the M11 study used the snapshot at the last regular-season game day).
    Arms whose artifacts are missing/fail verification are recorded under
    ``status`` with the reason instead of failing the whole run. Snapshot
    cold/head wrappers only affect possession-signal composition, not the
    stored offensive/defensive impacts taken here verbatim.
    """
    from bil.evaluation.m11_inputs import load_rating_adapter

    root = repo_root or Path(__file__).resolve().parents[3]
    freeze = json.loads((root / "docs" / "research" / "m11-final-freeze.json").read_text())
    sources: dict[str, tuple[Path, str]] = {}
    for name, model in (freeze.get("models") or {}).items():
        artifact = model.get("artifact")
        if artifact and model.get("config_hash"):
            sources[str(name)] = (data_root / str(artifact), str(model["config_hash"]))
    replay = (
        data_root
        / "processed"
        / "m11"
        / "issue-347-four-model-v1"
        / "rating-cache"
        / "replay.duckdb"
    )
    tables: dict[str, dict[int, dict[int, tuple[float, float, float]]]] = {}
    status: dict[str, Any] = {}
    for arm in M11_ARMS:
        try:
            adapter = load_rating_adapter(
                arm, data_root, replay, list(seasons), canonical=sources.get(arm)
            )
            days_by_season: dict[int, list[Any]] = {}
            for season, day in getattr(adapter, "days", {}):
                days_by_season.setdefault(int(season), []).append(day)
            per_season: dict[int, dict[int, tuple[float, float, float]]] = {}
            for season in seasons:
                available = sorted(days_by_season.get(int(season), []))
                if not available:
                    continue
                snapshot = adapter.snapshot(int(season), available[-1])
                per_season[int(season)] = {
                    int(pid): (float(o), float(d), float(o) + float(d))
                    for pid, o, d in zip(
                        snapshot.player_id.tolist(),
                        snapshot.o_impact.tolist(),
                        snapshot.d_impact.tolist(),
                        strict=True,
                    )
                }
            if per_season:
                tables[arm] = per_season
                status[arm] = {
                    "available": True,
                    "seasons": sorted(per_season),
                    "snapshot_days": {
                        str(s): sorted(days_by_season.get(int(s), []))[-1].isoformat()
                        for s in per_season
                    },
                }
            else:
                status[arm] = {"available": False, "reason": "no snapshots for requested seasons"}
        except Exception as exc:  # per-arm best effort, recorded verbatim
            status[arm] = {"available": False, "reason": f"{type(exc).__name__}: {exc}"}
    return tables, status


# --- K0 (#641) --------------------------------------------------------------------------------


def k0_results_for_candidates(
    dual: Any,
    candidate_ratings: Mapping[str, Mapping[tuple[int, int], RatingDay]],
    v1_ratings: Mapping[tuple[int, int], RatingDay],
    *,
    draws: int = BOOTSTRAP_DRAWS,
    seed: int = BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """Absolute K0 per candidate/season, plus candidate-minus-#548 where #548 opens.

    ``k0_compare`` fits the same-season zero-prior target itself (ridges
    2000/4000, >=250 cohort, equal-player centering). The absolute entry
    passes the candidate as both control and candidate, so its
    ``candidate_ftaware`` RMSEs are the candidate's opening-day K0 RMSEs and
    the delta is identically zero by construction.
    """
    from bil.models.m12_impact_ftaware import k0_compare

    out: dict[str, Any] = {}
    for label, ratings in candidate_ratings.items():
        seasons = sorted({year for (year, _origin) in ratings})
        per_season: dict[str, Any] = {}
        for season in seasons:
            cand_opening = opening_ratings(ratings, season)
            if cand_opening is None:  # pragma: no cover - season came from the keys
                continue
            cand_off = {pid: vals[0] for pid, vals in cand_opening.items()}
            cand_def = {pid: vals[1] for pid, vals in cand_opening.items()}
            absolute = k0_compare(
                dual, cand_off, cand_def, cand_off, cand_def, season, draws=draws, seed=seed
            )
            entry: dict[str, Any] = {
                "absolute_candidate_as_control": absolute,
                "note": "candidate opening-day ratings vs same-season zero-prior K0 target; "
                "control_v1 and candidate_ftaware coincide by construction (delta 0)",
            }
            v1_opening = opening_ratings(v1_ratings, season)
            if v1_opening is None:
                entry["vs_v1_548"] = None
                entry["vs_v1_548_reason"] = "#548 ratings carry no origin in this season"
            elif label == V1_548_LABEL:
                entry["vs_v1_548"] = None
                entry["vs_v1_548_reason"] = "candidate is the #548 comparator itself"
            else:
                v1_off = {pid: vals[0] for pid, vals in v1_opening.items()}
                v1_def = {pid: vals[1] for pid, vals in v1_opening.items()}
                entry["vs_v1_548"] = k0_compare(
                    dual, v1_off, v1_def, cand_off, cand_def, season, draws=draws, seed=seed
                )
            per_season[str(season)] = entry
        if per_season:
            out[label] = per_season
    return out


# --- #607 fork grading ------------------------------------------------------------------------


def _lf_entry(y: FloatArray, pred: FloatArray | None) -> dict[str, Any] | None:
    return None if pred is None else arm_metrics(y, pred)


def grade_candidates(
    panel: PossessionPanel,
    seq: IntArray,
    fixture_possessions: Mapping[str, NDArray[Any]],
    v1_ratings: Mapping[tuple[int, int], RatingDay],
    candidate_ratings: Mapping[str, Mapping[tuple[int, int], RatingDay]],
    *,
    folds: Sequence[tuple[str, int, bool]] = FOLDS,
    m11_arms: Sequence[str] = M11_ARMS,
    draws: int = BOOTSTRAP_DRAWS,
    seed: int = BOOTSTRAP_SEED,
    min_train: int = 1000,
    enforce_gate: bool = False,
) -> dict[str, Any]:
    """Grade candidates vs #548/ten-arm/M11 arms on the fixed #548 gate pool.

    Every arm is scored on identical keys (the per-fold gate pool). A
    candidate present in a fold season without full support/finite
    predictions on that pool fails closed. Returns per-fold summaries,
    pooled-Gold summaries (per-arm level-free only for arms present in
    every Gold fold; paired deltas on identical keys labelled by folds/n)
    and the #548-pool reproduction-gate record (enforced here only when
    ``enforce_gate``).
    """
    fx_season = np.asarray(fixture_possessions["season"], dtype=np.int64)
    fx_playoff = np.asarray(fixture_possessions["playoff"], dtype=bool)
    fx_code = np.asarray(fixture_possessions["game_id"], dtype=np.int64) * 1_000_000 + np.asarray(
        fixture_possessions["possession_seq"], dtype=np.int64
    )
    if len(set(fx_code.tolist())) != len(fx_code):
        raise ValueError("fixture possession keys are duplicated")
    for arm in m11_arms:
        if f"matched_{arm}" not in fixture_possessions:
            raise ValueError(f"fixture missing matched_{arm}")

    folds_out: dict[str, Any] = {}
    pooled_parts: list[dict[str, Any]] = []
    gate_parts: list[dict[str, Any]] = []
    for label, season, exposed in folds:
        v1_pred = bil_fold_predictions(panel, season, v1_ratings)
        rows = np.asarray(v1_pred["rows"], dtype=np.int64)
        y_eval = panel.y_pp100[rows]
        cand_pred: dict[str, dict[str, Any]] = {}
        cand_present: dict[str, bool] = {}
        for cand_label, ratings in candidate_ratings.items():
            cand_present[cand_label] = any(year == season for (year, _o) in ratings)
            cand_pred[cand_label] = bil_fold_predictions(panel, season, ratings)

        panel_keys = panel.game_code[rows].astype(np.int64) * 1_000_000 + seq[rows]
        fx_idx_season = np.flatnonzero((fx_season == season) & ~fx_playoff)
        fx_codes_season = fx_code[fx_idx_season]
        left_pos, right_pos = common_indices(panel_keys.tolist(), fx_codes_season.tolist())
        fx_rows = fx_idx_season[right_pos]
        eval_rows_common = rows[left_pos]
        y_panel = panel.y_pp100[eval_rows_common]
        y_fixture = np.asarray(fixture_possessions["y"][fx_rows], dtype=np.float64)
        y_match = y_panel == y_fixture
        if len(y_match) and 1.0 - float(np.mean(y_match)) > 0.001:
            raise ValueError(f"{label}: panel/fixture y mismatch rate too high")
        v1_support_common = np.asarray(v1_pred["support"], dtype=bool)[left_pos]
        # Fixed #548 gate pool: identical keys for every arm (review r1 B1).
        # Candidates present this season must cover it fully (support + finite
        # combined/intercept on every gate row) or the run fails closed;
        # absent-season candidates simply do not participate in this fold.
        gate_keep = y_match & v1_support_common
        pool_keep = gate_keep
        for cand_label in candidate_ratings:
            if not cand_present[cand_label]:
                continue
            cand_support_gate = np.asarray(cand_pred[cand_label]["support"], dtype=bool)[left_pos][
                gate_keep
            ]
            cand_combined_gate = np.asarray(cand_pred[cand_label]["combined"], dtype=np.float64)[
                left_pos
            ][gate_keep]
            cand_intercept_gate = np.asarray(cand_pred[cand_label]["intercept"], dtype=np.float64)[
                left_pos
            ][gate_keep]
            support_rate = float(np.mean(cand_support_gate)) if len(cand_support_gate) else 0.0
            finite_ok = bool(
                len(cand_combined_gate)
                and np.isfinite(cand_combined_gate).all()
                and np.isfinite(cand_intercept_gate).all()
            )
            if not cand_support_gate.all() or not finite_ok:
                raise ValueError(
                    f"candidate {cand_label!r} season {season}: support "
                    f"{support_rate:.6f} ({int(np.count_nonzero(cand_support_gate))}/"
                    f"{len(cand_support_gate)} gate-pool rows), finite={finite_ok}; a "
                    "candidate claiming this season must rate every row of the fixed "
                    "#548 gate pool (fallbacks are the candidate CSV's responsibility) "
                    "— failing closed instead of shrinking the pool around missing "
                    "players/days"
                )
        if not np.any(pool_keep):
            raise ValueError(f"{label}: fixed #548 gate pool is empty")

        def _subset(keep: BoolArray) -> tuple[IntArray, IntArray, FloatArray]:
            return eval_rows_common[keep], fx_rows[keep], y_panel[keep]

        rows_c, fx_c, y_c = _subset(pool_keep)
        rows_g, fx_g, y_g = _subset(gate_keep)
        matched_hca_c = np.asarray(fixture_possessions["matched_hca"][fx_c], dtype=np.float64)
        v1_combined_c = np.asarray(v1_pred["combined"], dtype=np.float64)[left_pos][pool_keep]
        v1_intercept_c = np.asarray(v1_pred["intercept"], dtype=np.float64)[left_pos][pool_keep]
        preds: dict[str, FloatArray | None] = {
            V1_548_LABEL: context_matched_bil(matched_hca_c, v1_combined_c, v1_intercept_c),
            f"{V1_548_LABEL}_combined": v1_combined_c,
            TEN_ARM: np.asarray(fixture_possessions["ensemble_all"][fx_c], dtype=np.float64),
            TEN_ARM_BASE: np.asarray(fixture_possessions["ensemble_base"][fx_c], dtype=np.float64),
            CONTEXT_ONLY: matched_hca_c,
            TEAM_DAILY: np.asarray(
                fixture_possessions["matched_team_daily"][fx_c], dtype=np.float64
            ),
        }
        for arm in m11_arms:
            preds[f"matched_{arm}"] = np.asarray(
                fixture_possessions[f"matched_{arm}"][fx_c], dtype=np.float64
            )
        cand_ctx: dict[str, FloatArray | None] = {}
        cand_combined: dict[str, FloatArray | None] = {}
        for cand_label in candidate_ratings:
            if not cand_present[cand_label]:
                cand_ctx[cand_label] = None
                cand_combined[cand_label] = None
                preds[f"{cand_label}_context_matched"] = None
                preds[f"{cand_label}_combined"] = None
                continue
            combined_c = np.asarray(cand_pred[cand_label]["combined"], dtype=np.float64)[left_pos][
                pool_keep
            ]
            intercept_c = np.asarray(cand_pred[cand_label]["intercept"], dtype=np.float64)[
                left_pos
            ][pool_keep]
            ctx = context_matched_bil(matched_hca_c, combined_c, intercept_c)
            cand_ctx[cand_label] = ctx
            cand_combined[cand_label] = combined_c
            preds[f"{cand_label}_context_matched"] = ctx
            preds[f"{cand_label}_combined"] = combined_c

        known_c = panel.known_ord[rows_c]
        week_c = panel.week_ord[rows_c]
        game_c = panel.game_code[rows_c]
        arms_table = {name: _lf_entry(y_c, pred) for name, pred in preds.items()}

        contrasts: dict[str, Any] = {}
        blocks: dict[str, Any] = {}
        for cand_label in candidate_ratings:
            ctx_cand = cand_ctx[cand_label]
            if ctx_cand is None:
                continue
            cand_contrasts: dict[str, Any] = {}
            comparators: list[str] = [
                V1_548_LABEL,
                TEN_ARM,
                TEN_ARM_BASE,
                TEAM_DAILY,
                CONTEXT_ONLY,
                *(f"matched_{arm}" for arm in m11_arms),
            ]
            for comp in comparators:
                comp_pred = preds[comp]
                assert comp_pred is not None
                cand_contrasts[f"{cand_label}_context_matched_minus_{comp}"] = paired_contrast(
                    y_c, ctx_cand, comp_pred, week_c, game_codes=game_c, draws=draws, seed=seed
                )
            combined_cand = cand_combined[cand_label]
            assert combined_cand is not None
            cand_contrasts[f"{cand_label}_combined_minus_{V1_548_LABEL}_combined"] = (
                paired_contrast(
                    y_c,
                    combined_cand,
                    v1_combined_c,
                    week_c,
                    game_codes=game_c,
                    draws=draws,
                    seed=seed,
                )
            )
            contrasts[cand_label] = cand_contrasts
            block_preds = {
                BIL_COMBINED: combined_cand,
                BIL_CONTEXT_MATCHED: ctx_cand,
                CONTEXT_ONLY: matched_hca_c,
                TEN_ARM: np.asarray(fixture_possessions["ensemble_all"][fx_c], dtype=np.float64),
                TEN_ARM_BASE: np.asarray(
                    fixture_possessions["ensemble_base"][fx_c], dtype=np.float64
                ),
                PRIOR_ONLY: np.asarray(cand_pred[cand_label]["prior_component"], dtype=np.float64)[
                    left_pos
                ][pool_keep],
                RESIDUAL_COMPONENT: np.asarray(
                    cand_pred[cand_label]["residual_component"], dtype=np.float64
                )[left_pos][pool_keep],
                TEAM_DAILY: np.asarray(
                    fixture_possessions["matched_team_daily"][fx_c], dtype=np.float64
                ),
            }
            blocks[cand_label] = {
                "note": "summarize_shared with the candidate aliased onto the #607 bil548_* "
                "keys (BIL_COMBINED/BIL_CONTEXT_MATCHED/PRIOR_ONLY/RESIDUAL_COMPONENT = "
                "candidate combined/context-matched/prior/residual components)",
                "summary": summarize_shared(
                    y_c,
                    block_preds,
                    known_c,
                    week_c,
                    game_c,
                    draws=draws,
                    seed=seed,
                    min_train=min_train,
                ),
            }

        coverage: dict[str, Any] = {}
        for cand_label in candidate_ratings:
            support = np.asarray(cand_pred[cand_label]["support"], dtype=bool)
            coverage[cand_label] = {
                "present_this_season": bool(cand_present[cand_label]),
                # The pool is the fixed #548 gate pool; present candidates are
                # required to cover it fully (enforced above), absent ones are null.
                "support_required_on_gate_pool": bool(cand_present[cand_label]),
                "gate_pool_support_rate": float(np.mean(support[left_pos][gate_keep]))
                if np.any(gate_keep)
                else None,
                "support_rate_on_eval": float(np.mean(support)) if len(support) else None,
                "support_rate_on_intersection": float(np.mean(support[left_pos]))
                if len(left_pos)
                else None,
            }
        folds_out[label] = {
            "season": season,
            "development_exposed": exposed,
            "n_bil_eval_regular": int(len(rows)),
            "n_fixture_regular": int(len(fx_idx_season)),
            "n_key_intersection": int(len(left_pos)),
            "n_y_mismatches_excluded": int(np.count_nonzero(~y_match)),
            "n_common_graded": int(len(rows_c)),
            "n_gate_pool": int(len(rows_g)),
            "v1_support_rate_on_eval": float(np.mean(np.asarray(v1_pred["support"], dtype=bool))),
            "candidate_coverage": coverage,
            "pool_characterization": {
                "mean_y_pp100_eval_full": float(np.mean(y_eval)),
                "mean_y_pp100_graded_common": float(np.mean(y_c)) if len(y_c) else None,
                "n_dropped_from_grading": int(len(rows) - len(rows_c)),
            },
            "arms": arms_table,
            "contrasts": contrasts,
            "candidate_blocks": blocks,
        }
        pooled_parts.append(
            {
                "label": label,
                "y": y_c,
                "preds": preds,
                "known": known_c,
                "week": week_c,
                "game": game_c,
            }
        )
        gate_v1_c = np.asarray(v1_pred["combined"], dtype=np.float64)[left_pos][gate_keep]
        gate_hca = np.asarray(fixture_possessions["matched_hca"][fx_g], dtype=np.float64)
        gate_intercept = np.asarray(v1_pred["intercept"], dtype=np.float64)[left_pos][gate_keep]
        gate_parts.append(
            {
                "label": label,
                "y": y_g,
                "v1_ctx": context_matched_bil(gate_hca, gate_v1_c, gate_intercept),
                "ten_arm": np.asarray(fixture_possessions["ensemble_all"][fx_g], dtype=np.float64),
            }
        )

    pooled: dict[str, Any] = {}
    gold_pooled = [p for p in pooled_parts if p["label"] in GOLD_LABELS]
    if gold_pooled:
        # Review r1 B2: pooled per-arm level-free values share ONE fold set —
        # arms present in every Gold fold, over all Gold gate-pool rows
        # (identical keys). Arms absent from any Gold fold are null with the
        # reason recorded; paired deltas below stay on identical keys over
        # the candidate's present folds, labelled with folds/n.
        y_pool = np.concatenate([p["y"] for p in gold_pooled])
        arm_names = sorted({name for p in gold_pooled for name in p["preds"]})
        pooled_arms: dict[str, Any] = {}
        absent_arms: dict[str, Any] = {}
        for name in arm_names:
            absent_folds = [p["label"] for p in gold_pooled if p["preds"].get(name) is None]
            if absent_folds:
                pooled_arms[name] = None
                absent_arms[name] = {
                    "reason": "arm absent (no ratings) in Gold fold(s) "
                    f"{absent_folds}; pooled level-free MSE requires presence in "
                    "every Gold fold on the identical fixed gate pool",
                    "absent_folds": absent_folds,
                }
            else:
                pooled_arms[name] = arm_metrics(
                    y_pool, np.concatenate([p["preds"][name] for p in gold_pooled])
                )
        pooled_contrasts: dict[str, Any] = {}
        for cand_label in candidate_ratings:
            cand_folds = [
                p
                for p in gold_pooled
                if p["preds"].get(f"{cand_label}_context_matched") is not None
            ]
            if not cand_folds:
                continue
            y_cc = np.concatenate([p["y"] for p in cand_folds])
            ctx_cc = np.concatenate(
                [p["preds"][f"{cand_label}_context_matched"] for p in cand_folds]
            )
            week_cc = np.concatenate([p["week"] for p in cand_folds])
            game_cc = np.concatenate([p["game"] for p in cand_folds])
            cand_pooled: dict[str, Any] = {}
            for comp in [
                V1_548_LABEL,
                TEN_ARM,
                TEN_ARM_BASE,
                TEAM_DAILY,
                CONTEXT_ONLY,
                *(f"matched_{a}" for a in m11_arms),
            ]:
                comp_parts = [p["preds"][comp] for p in cand_folds]
                if any(part is None for part in comp_parts):
                    continue
                cand_pooled[f"{cand_label}_context_matched_minus_{comp}"] = paired_contrast(
                    y_cc,
                    ctx_cc,
                    np.concatenate(comp_parts),
                    week_cc,
                    game_codes=game_cc,
                    draws=draws,
                    seed=seed,
                )
            pooled_contrasts[cand_label] = {
                "folds": [p["label"] for p in cand_folds],
                "n": int(len(y_cc)),
                "contrasts": cand_pooled,
            }
        pooled = {
            "n": int(len(y_pool)),
            "folds": [p["label"] for p in gold_pooled],
            "arms": pooled_arms,
            "absent_arms": absent_arms,
            "contrasts": pooled_contrasts,
            "note": "pooled per-arm level-free MSEs are over all Gold folds on the "
            "fixed gate pool for arms present in every Gold fold (identical keys); "
            "arms absent from any Gold fold are null (see absent_arms). Pooled paired "
            "contrasts per candidate are over that candidate's present folds only "
            "(identical keys candidate-vs-comparator), labelled with folds/n.",
        }

    gate_record: dict[str, Any] = {"applicable": False}
    gold_gate = [g for g in gate_parts if g["label"] in GOLD_LABELS]
    if gold_gate:
        y_gate = np.concatenate([g["y"] for g in gold_gate])
        v1_lf = arm_metrics(y_gate, np.concatenate([g["v1_ctx"] for g in gold_gate]))[
            "level_free_mse"
        ]
        ten_lf = arm_metrics(y_gate, np.concatenate([g["ten_arm"] for g in gold_gate]))[
            "level_free_mse"
        ]
        if enforce_gate:
            gate_record = {
                "applicable": True,
                "n": int(len(y_gate)),
                **check_reproduction_gate(v1_lf, ten_lf),
                "enforced": True,
            }
        else:
            gate_record = {
                "applicable": True,
                "n": int(len(y_gate)),
                "v1_548_context_matched_level_free_mse": v1_lf,
                "v1_548_expected": GATE_V1_CTX_LF,
                "ten_arm_level_free_mse": ten_lf,
                "ten_arm_expected": GATE_TEN_ARM_LF,
                "tolerance": GATE_TOLERANCE,
                "v1_548_gap": None if v1_lf is None else abs(v1_lf - GATE_V1_CTX_LF),
                "ten_arm_gap": None if ten_lf is None else abs(ten_lf - GATE_TEN_ARM_LF),
                "passed": bool(
                    v1_lf is not None
                    and ten_lf is not None
                    and abs(v1_lf - GATE_V1_CTX_LF) <= GATE_TOLERANCE
                    and abs(ten_lf - GATE_TEN_ARM_LF) <= GATE_TOLERANCE
                ),
                "enforced": False,
            }
    elif enforce_gate:
        raise ValueError("reproduction gate: no Gold folds in the requested fold set")

    return {
        "folds": folds_out,
        "pooled_gold": pooled,
        "reproduction_gate": gate_record,
        "bootstrap": {
            "draws": draws,
            "seed": seed,
            "cluster": "monday_week (whole-game sensitivity)",
        },
    }


# --- full run -----------------------------------------------------------------------------------


def _default_data_root() -> Path:
    candidates = [Path.cwd(), Path("/Volumes/Mini SSD/code/basketball-intelligence-lab")]
    for root in candidates:
        data = root / "data"
        if (data / "processed" / "stint-split-v1-reviewed").is_dir():
            return data.resolve()
    raise ValueError(
        "cannot locate a data root holding processed/stint-split-v1-reviewed; pass --data-root"
    )


def run_grading(
    data_root: Path,
    split_root: Path,
    reference_fixture: Path,
    v1_ratings_csv: Path,
    candidates: Sequence[CandidateSpec],
    *,
    v1_sha256: str = V1_548_SHA256,
    bootstrap_draws: int = BOOTSTRAP_DRAWS,
    seed: int = BOOTSTRAP_SEED,
    enforce_gate: bool = True,
    with_next_season: bool = True,
    with_k0: bool = True,
    ftaware_root: Path | None = None,
    work_dir: Path | None = None,
    min_train: int = 1000,
) -> dict[str, Any]:
    """Full grading run over Gold 2023-25 (+ exposed Silver); returns evidence (no writes)."""
    started = time.perf_counter()
    validate_candidate_specs(candidates)
    v1_header = ratings_header(v1_ratings_csv)
    v1_rows = assert_no_duplicate_rating_rows(v1_ratings_csv)
    v1_ratings = load_ratings_csv(v1_ratings_csv, expected_sha256=v1_sha256)
    cand_ratings: dict[str, Mapping[tuple[int, int], RatingDay]] = {}
    cand_headers: dict[str, Any] = {}
    for spec in candidates:
        cand_headers[spec.label] = {
            "path": str(spec.path.resolve()),
            "sha256_pin": spec.sha256,
            "header": ratings_header(spec.path),
            "rows": assert_no_duplicate_rating_rows(spec.path),
        }
        cand_ratings[spec.label] = load_ratings_csv(spec.path, expected_sha256=spec.sha256)

    panel, panel_audits = load_possession_panel(data_root, split_root, (2023, 2024, 2025))
    seq = _possession_seqs(split_root, (2023, 2024, 2025), panel)
    fixture = read_fixture(reference_fixture)
    graded = grade_candidates(
        panel,
        seq,
        fixture.possessions,
        v1_ratings,
        cand_ratings,
        draws=bootstrap_draws,
        seed=seed,
        min_train=min_train,
        enforce_gate=enforce_gate,
    )

    next_season: dict[str, Any] = {"enabled": bool(with_next_season)}
    if with_next_season:
        tables: dict[str, Mapping[int, PlayerTable]] = {}
        all_ratings: dict[str, Mapping[tuple[int, int], RatingDay]] = {
            V1_548_LABEL: v1_ratings,
            **cand_ratings,
        }
        for label, ratings in all_ratings.items():
            per_season: dict[int, PlayerTable] = {}
            for season in sorted({y for (y, _o) in ratings}):
                table = last_origin_table(ratings, season)
                if table is not None:
                    per_season[season] = table
            if per_season:
                tables[label] = per_season
        m11_tables, m11_status = m11_end_of_season_tables(data_root, (2023, 2024))
        tables.update(m11_tables)
        target_seasons = sorted(
            {season + 1 for per in tables.values() for season in per if season + 1 <= 2025}
        )
        targets, exposures = compute_next_season_targets(
            data_root / "processed", target_seasons, work_dir=work_dir
        )
        next_season = {
            "enabled": True,
            "target_seasons": target_seasons,
            "target_players": {str(s): len(t) for s, t in targets.items()},
            "m11_arm_status": m11_status,
            "correlations": next_season_correlations(tables, targets, exposures),
            "note": "rating at last origin of season Y vs zero-prior RAPM of Y+1 (M11 "
            "_next_season_target semantics, min 250 next-season possessions/side); "
            "m11_player_diagnostics is the verbatim M11 block, weighted adds "
            "exposure-weighted Pearson + Spearman",
        }

    k0: dict[str, Any] = {"enabled": bool(with_k0)}
    if with_k0:
        if ftaware_root is None:
            raise ValueError("K0 requires an FT-aware split root (--ftaware-root)")
        from bil.models.m12_impact_ftaware import load_dual_panel

        # Only candidate seasons: k0_targets_dual reads just that season's rows and
        # the >=250 cohort is defined by that season's exposures, so loading extra
        # seasons cannot change the result.
        k0_seasons = sorted({y for ratings in cand_ratings.values() for (y, _o) in ratings})
        dual = load_dual_panel(data_root, split_root, ftaware_root, k0_seasons)
        k0 = {
            "enabled": True,
            "seasons_loaded": k0_seasons,
            "results": k0_results_for_candidates(
                dual, cand_ratings, v1_ratings, draws=bootstrap_draws, seed=seed
            ),
        }

    return {
        "version": VERSION,
        "evidence_label": EVIDENCE_LABEL,
        "issue": 685,
        "definition": {
            "pool": "per fold: the FIXED #548 gate pool (fixture regular keys ∩ exact-y "
            "∩ #548 support; the exact #607 pool), identical keys for every arm; a "
            "candidate present that season must have full support and finite "
            "combined/intercept on every gate-pool row or the run fails closed; "
            "candidates absent that season are reported with null level-free entries",
            "gate_pool": "pooled Gold on the #548-only pool (exact #607 pool); pooled "
            "per-arm level-free values only for arms present in every Gold fold, "
            "absent arms null with reason; pooled paired contrasts on identical keys "
            "over the candidate's present folds, labelled with folds/n",
            "arms": {
                "<label>_context_matched": "candidate signal on the fixture context base "
                "(matched_hca + combined - scoring_intercept), via #607 context_matched_bil",
                "<label>_combined": "candidate combined prediction (scalar intercept only)",
                V1_548_LABEL: "#548 context-matched arm (same construction)",
                "matched_<arm>": "fixture M11 arm context-matched possession prediction",
                TEN_ARM: "fixture ensemble_all possession predictions",
            },
            "contrast": "candidate_context_matched - comparator, level-free MSE, paired "
            "Monday-week bootstrap (10,000 draws, seed 535); whole-game intervals are the "
            "sensitivity inside each paired_contrast record",
            "next_season": "M11 _next_season_target + player_diagnostics semantics; "
            "weighted block adds exposure-weighted Pearson and Spearman (#666 spec s6)",
            "k0": "#641 same-season zero-prior target vs opening-day ratings (ridges "
            "2000/4000, >=250 cohort, equal-player centering)",
            "retrospective_note": "Gold 2023-25 previously inspected, Silver 2025-26 "
            "development-exposed; descriptive retrospective grading only",
        },
        "inputs": {
            "candidates": cand_headers,
            "v1_548": {
                "path": str(v1_ratings_csv.resolve()),
                "sha256": _sha256_file(v1_ratings_csv),
                "sha256_pin": v1_sha256,
                "header": v1_header,
                "rows": v1_rows,
                "duplicate_player_day_rows": "rejected fail-closed before load (r2 hardening)",
            },
            "fixture": {
                "path": str(reference_fixture.resolve()),
                "manifest_sha256": fixture.manifest.get("manifest_sha256"),
                "content_sha256_pin": REFERENCE_CONTENT_SHA256,
            },
            "panel_audits": panel_audits,
            "module_sha256": _sha256_file(Path(__file__)),
        },
        "graded": graded,
        "next_season": next_season,
        "k0": k0,
        "runtime_seconds": round(time.perf_counter() - started, 3),
        "peak_memory_bytes": _peak_memory_bytes(),
    }


# --- CLI ----------------------------------------------------------------------------------------


def main(argv: Sequence[str] | None = None) -> int:
    args_list = list(argv) if argv is not None else sys.argv[1:]
    if args_list and args_list[0] == "grade":
        args_list = args_list[1:]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--ratings",
        type=Path,
        action="append",
        required=True,
        help="candidate ratings CSV (repeatable)",
    )
    parser.add_argument(
        "--sha256",
        action="append",
        required=True,
        help="expected sha256 pin per --ratings (repeatable, paired order)",
    )
    parser.add_argument(
        "--label",
        action="append",
        required=True,
        help="candidate label per --ratings (repeatable, paired order)",
    )
    parser.add_argument("--v1-ratings", type=Path, default=DEFAULT_V1_RATINGS_CSV)
    parser.add_argument("--v1-sha256", default=V1_548_SHA256)
    parser.add_argument("--data-root", type=Path, default=None)
    parser.add_argument("--split-root", type=Path, default=None)
    parser.add_argument("--reference-fixture", type=Path, default=DEFAULT_REFERENCE_FIXTURE)
    parser.add_argument("--ftaware-root", type=Path, default=DEFAULT_FTAWARE_ROOT)
    parser.add_argument(
        "--output", type=Path, required=True, help="evidence JSON (must not exist; outside repo)"
    )
    parser.add_argument("--bootstrap-draws", type=int, default=BOOTSTRAP_DRAWS)
    parser.add_argument("--seed", type=int, default=BOOTSTRAP_SEED)
    parser.add_argument("--min-train", type=int, default=1000)
    parser.add_argument("--skip-next-season", action="store_true")
    parser.add_argument("--skip-k0", action="store_true")
    parser.add_argument(
        "--skip-reproduction-gate",
        action="store_true",
        help="tests/smoke only; real runs must enforce the gate",
    )
    args = parser.parse_args(args_list)

    if not (len(args.ratings) == len(args.sha256) == len(args.label)):
        parser.error("--ratings, --sha256 and --label must be given the same number of times")
    output: Path = args.output.resolve()
    _require_outside_repo(output)
    if output.exists():
        raise FileExistsError(f"refusing to overwrite output {output}")
    specs = [
        CandidateSpec(label=label, path=path.resolve(), sha256=pin)
        for label, path, pin in zip(args.label, args.ratings, args.sha256, strict=True)
    ]
    validate_candidate_specs(specs)
    data_root = (args.data_root or _default_data_root()).resolve()
    split_root = (args.split_root or data_root / "processed" / "stint-split-v1-reviewed").resolve()
    _ensure_registration_cwd(data_root)
    work_dir = output.parent / f".{output.stem}-work"
    work_dir.mkdir(parents=True, exist_ok=True)
    evidence = run_grading(
        data_root,
        split_root,
        args.reference_fixture.resolve(),
        args.v1_ratings.resolve(),
        specs,
        v1_sha256=args.v1_sha256,
        bootstrap_draws=int(args.bootstrap_draws),
        seed=int(args.seed),
        enforce_gate=not args.skip_reproduction_gate,
        with_next_season=not args.skip_next_season,
        with_k0=not args.skip_k0,
        ftaware_root=args.ftaware_root.resolve() if args.ftaware_root else None,
        work_dir=work_dir,
        min_train=int(args.min_train),
    )
    try:
        work_dir.rmdir()
    except OSError:
        pass  # temp subdirectories are already removed; never fail a finished run here
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8") as handle:
        json.dump(evidence, handle, indent=2, sort_keys=True)
        handle.write("\n")
    print(
        json.dumps(
            {
                "version": evidence["version"],
                "output": str(output),
                "gate_passed": evidence["graded"]["reproduction_gate"].get("passed"),
                "runtime_seconds": evidence["runtime_seconds"],
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
