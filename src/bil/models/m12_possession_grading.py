"""Grade #548 ratings against the ten-arm reference at shared possession keys (#607).

Retrospective development replay only (``docs/research/m12-contract.md``). This
module closes the NB3 disclosure in #570: #570's possession grading reused
#548's own prior-only/on-court-only parts on #548 possession keys, with no
ten-arm grading at shared possession keys. Here both sides are graded with
``bil.models.m12_luck.arm_metrics`` (level-free primary) on the intersection of
#548 possession keys and #536 fixture possession keys, per fold, with paired
Monday-week bootstrap intervals (seed 535) for the primary **context-matched**
bil-vs-ten-arm contrast (see the context-head confound note below: the fixture
side carries a frozen shared context head the #548 side lacks, so the
uncodmatched contrast is secondary and labelled confounded-by-context). This
is measurement for attribution only: #571 already retained the
ten-arm reference at game level, and nothing here is an adoption claim.

Derived-comparator definition (the ten-arm possession arm, precisely):
``ten_arm_possession`` is the #536 fixture's ``ensemble_all`` possession
prediction (``bil.evaluation.m12_reference.read_fixture``), verbatim, at shared
keys ``(game_id, possession_seq)``. By construction in #536 it is the frozen
possession-weight ensemble applied to per-arm possession signals under the
shared context base: ``base + w0 + sum_a w_off_a * offense_a +
sum_a w_def_a * defense_a``, where each arm's signal uses that arm's
strictly-earlier daily rating snapshot (cold players handled by the arm's own
``checked_snapshot`` prior semantics inside the adapter) at the possession's
*realized* lineup. No game-level calibration heads are applied (they are
calibrated on projected-minutes game raws; applying them per possession would
be a category error). The lead-frozen design for this issue described deriving
this comparator by recomputing per-arm possession predictions; the #536
fixture already publishes exactly that object with pinned scores, so the
fixture values are used directly (provenance: fixture digest verification in
``read_fixture``) and the game-level reconciliation gap is reported instead of
asserted away (see ``reconciliation`` in the evidence). It is a possession-level
comparator built from frozen ten-arm components, not a new official ten-arm
output, and the fixture's projected game predictions use projected minutes and
game weights, so possession aggregation need not reproduce them exactly.

Arms (all points per 100 possessions unless noted):

* ``bil548_combined``: #548 combined rating recomputed from the cached #548
  ratings CSV (SHA-256 pin below, verified) with the frozen algebra
  ``scoring_intercept + sum_seg share * (sum_off off - sum_def def)`` on the
  realized split-ledger segments. Validated against the #548 evidence fold
  MSEs before grading (fail closed on drift).
* ``prior_only_bil``: the #548 prior-only component with its own intercept.
  The ratings CSV stores checkpoint-centered prior components, so the
  share-weighted sum of those centered components plus the combined scoring
  intercept equals the standalone prior-only prediction exactly (the #548
  checkpoint OLS identity relates the two intercepts); this relies only on
  the centered components as stored, and reproduces the #548 evidence
  prior-only MSEs (validated in-run, fail closed).
* ``residual_component_bil``: combined intercept plus the #548 residual
  components only. This is a *component*, not #548's standalone ``on_court_only``
  refit (that refit is not stored in the cached ratings and is not reproduced
  here).
* ``ten_arm_possession``: fixture ``ensemble_all`` (definition above).
* ``ten_arm_base_possession``: fixture ``ensemble_base`` (two-model
  ``darko_dpm + epm_v2`` possession ensemble), secondary.
* ``team_daily_possession``: fixture ``matched_team_daily`` (context-matched
  view, no development intercept), secondary.

Context-head confound and the primary contrast (repair of the #607 review
blocker): every fixture possession prediction above includes the frozen shared
context head ``base = level + gamma . context`` (context columns: offense_home,
margin_clipped, period_2/3/4, overtime, end_of_period, final_two_minutes; fit
through 2023-04-09 on 418,731 regular possessions before 2023-07-01 — strictly
before every graded possession, so no leakage). The #548 arms carry only a
scalar scoring intercept, no context terms. Comparing them directly therefore
confounds rating quality with the context head (the context-only arm beats
#548-alone level-free; most of the uncodmatched bil-vs-ten-arm gap is context).
The **primary** contrast is therefore like-for-like context-matched:

* ``bil548_context_matched``: fixture ``matched_hca`` (which equals ``base`` —
  the hca arm's signal is zero) plus the #548 player signal
  ``combined - scoring_intercept``. Same context base as the ten-arm side.
* ``context_only_hca``: ``matched_hca`` alone (decomposition arm).

Primary contrast: ``bil548_context_matched`` minus ``ten_arm_possession``
(level-free, per fold and pooled Gold). The uncodmatched
``bil548_combined``-minus-``ten_arm_possession`` contrast is retained as a
secondary, labelled confounded-by-context. Like-for-like team-daily contrast:
``bil548_context_matched`` minus ``team_daily_possession`` (both carry
``base``). Rest/travel beyond these frozen context columns are not joined and
neither side uses them; the ten-arm side *does* use the shared context head.

The calibrated view is a possession-level linear recalibration ``a + b*pred``
fit walk-forward on strictly-earlier possessions of the same fold only
(expanding pool by Monday week; identity until the pool reaches the frozen
minimum). It is labelled a diagnostic and never decides the verdict. Common
keys are the intersection of #548 eval keys (regular season), bil support
(every share-weighted segment player present in that day's rating snapshot),
finite fixture predictions, and exact y agreement between the panel and the
fixture (mismatches are excluded and counted; the rate fails closed above a
small bound). Prediction-interval coverage is ``n/a``: the fixture publishes no
possession predictive SD, and #548 rating uncertainties are rating
uncertainties, not outcome SDs, so no interval is fabricated.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import resource
import sys
import time
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bil.evaluation.m12_reference import read_fixture
from bil.models.m12_impact import PossessionPanel, load_possession_panel
from bil.models.m12_luck import (
    BOOTSTRAP_DRAWS,
    BOOTSTRAP_SEED,
    arm_metrics,
    paired_contrast,
    validate_segment_shares,
)

VERSION = "m12-possession-grading-issue-607-v1"
EVIDENCE_LABEL = "retrospective_proxy_development"
RATINGS_CSV_SHA256 = "7cdfb3f46bdbc38cce1037fa72196ba3d3029b5a03c24b8f68b00311dfa06de6"
BIL_COMBINED = "bil548_combined"
BIL_CONTEXT_MATCHED = "bil548_context_matched"
CONTEXT_ONLY = "context_only_hca"
TEN_ARM = "ten_arm_possession"
TEN_ARM_BASE = "ten_arm_base_possession"
PRIOR_ONLY = "prior_only_bil"
RESIDUAL_COMPONENT = "residual_component_bil"
TEAM_DAILY = "team_daily_possession"
ARM_ORDER: tuple[str, ...] = (
    BIL_COMBINED,
    BIL_CONTEXT_MATCHED,
    CONTEXT_ONLY,
    TEN_ARM,
    TEN_ARM_BASE,
    PRIOR_ONLY,
    RESIDUAL_COMPONENT,
    TEAM_DAILY,
)
FOLDS: tuple[tuple[str, int, bool], ...] = (
    ("gold_2023_24", 2023, False),
    ("gold_2024_25", 2024, False),
    ("silver_2025_26", 2025, True),
)
GOLD_LABELS: tuple[str, ...] = ("gold_2023_24", "gold_2024_25")
PRIMARY_CONTRAST = (BIL_CONTEXT_MATCHED, TEN_ARM)
SECONDARY_CONTRASTS: tuple[tuple[str, str], ...] = (
    (BIL_CONTEXT_MATCHED, TEN_ARM_BASE),
    (BIL_CONTEXT_MATCHED, TEAM_DAILY),
    (BIL_COMBINED, TEN_ARM),
    (BIL_COMBINED, PRIOR_ONLY),
)
CONTRAST_LABELS: dict[str, str] = {
    f"{BIL_CONTEXT_MATCHED}_minus_{TEN_ARM}": "primary, context-matched like-for-like",
    f"{BIL_CONTEXT_MATCHED}_minus_{TEN_ARM_BASE}": "secondary, context-matched like-for-like",
    f"{BIL_CONTEXT_MATCHED}_minus_{TEAM_DAILY}": "secondary, context-matched like-for-like "
    "(both sides carry the shared context base)",
    f"{BIL_COMBINED}_minus_{TEN_ARM}": "secondary, confounded-by-context "
    "(ten-arm side carries the shared context head; #548 side does not)",
    f"{BIL_COMBINED}_minus_{PRIOR_ONLY}": "secondary, within-#548 (no context on either side)",
}
VALIDATION_MSE_TOLERANCE = 1e-3
CONTEXT_HEAD_DEFINITION = (
    "matched_hca = frozen shared context head base (level + gamma.context over "
    "offense_home, margin_clipped, period_2, period_3, period_4, overtime, "
    "end_of_period, final_two_minutes), fit through 2023-04-09 on 418,731 "
    "regular possessions before 2023-07-01 (m12_reference context pin) - "
    "strictly before every graded possession, so no eval-window leakage. "
    "bil548_context_matched = matched_hca + (bil548_combined - scoring_intercept): "
    "the #548 scalar intercept is replaced by the same context base the ten-arm "
    "side carries, keeping only the #548 player signal."
)
RECALIBRATION_MIN_TRAIN = 1000
Y_MISMATCH_MAX_RATE = 0.001
FloatArray = NDArray[np.float64]
IntArray = NDArray[np.int64]
BoolArray = NDArray[np.bool_]

TEN_ARM_DEFINITION = (
    "ten_arm_possession = #536 fixture ensemble_all possession predictions verbatim: "
    "frozen possession weights on per-arm realized-lineup possession signals under the "
    "shared context base (base + w0 + sum w_off_a*off_a + sum w_def_a*def_a), strictly-"
    "earlier per-arm snapshots with each arm's cold-prior semantics, NO game-level "
    "calibration heads. A possession-level comparator from frozen ten-arm components, "
    "not a new official ten-arm output."
)


# --- pure possession algebra (synthetic-testable) --------------------------------------------


def possession_from_components(
    intercept: FloatArray,
    seg_possession: IntArray,
    seg_share: NDArray[np.float64],
    seg_off_values: NDArray[np.float64],
    seg_def_values: NDArray[np.float64],
    n_possessions: int,
) -> FloatArray:
    """``intercept + sum_seg share*(sum_off values - sum_def values)`` per possession.

    ``seg_off_values``/``seg_def_values`` are already looked up per segment slot
    (shape ``(segments, 5)``). Segment shares must sum to one per possession
    present (canonical #547 validation, fail closed).
    """
    intercept = np.asarray(intercept, dtype=np.float64)
    seg_possession = np.asarray(seg_possession, dtype=np.int64)
    seg_share = np.asarray(seg_share, dtype=np.float64)
    seg_off_values = np.asarray(seg_off_values, dtype=np.float64)
    seg_def_values = np.asarray(seg_def_values, dtype=np.float64)
    if intercept.shape != (n_possessions,):
        raise ValueError("intercept misaligned with possessions")
    if seg_off_values.ndim != 2 or seg_def_values.shape != seg_off_values.shape:
        raise ValueError("segment values must be matching (segments, slots) arrays")
    if not (len(seg_possession) == len(seg_share) == len(seg_off_values)):
        raise ValueError("segment arrays misaligned")
    if not (
        np.isfinite(intercept).all()
        and np.isfinite(seg_off_values).all()
        and np.isfinite(seg_def_values).all()
    ):
        raise ValueError("non-finite possession components")
    validate_segment_shares(seg_possession, seg_share, n_possessions)
    pred = intercept.copy()
    contrib = seg_share * (seg_off_values.sum(axis=1) - seg_def_values.sum(axis=1))
    np.add.at(pred, seg_possession, contrib)
    return pred


def context_matched_bil(
    matched_hca: FloatArray, combined: FloatArray, scoring_intercept: FloatArray
) -> FloatArray:
    """``matched_hca + (combined - scoring_intercept)``: #548 signal on the context base.

    ``matched_hca`` is the fixture's context-only prediction (the shared context
    head ``base``; the hca arm's own signal is zero). Subtracting the #548 scalar
    scoring intercept from the combined prediction leaves exactly the #548
    player signal, which is then placed on the same context base the ten-arm
    arms carry. Fail closed on misaligned/non-finite inputs.
    """
    matched_hca = np.asarray(matched_hca, dtype=np.float64)
    combined = np.asarray(combined, dtype=np.float64)
    scoring_intercept = np.asarray(scoring_intercept, dtype=np.float64)
    if (
        not (matched_hca.shape == combined.shape == scoring_intercept.shape)
        or matched_hca.ndim != 1
    ):
        raise ValueError("context-matched inputs misaligned")
    if not (
        np.isfinite(matched_hca).all()
        and np.isfinite(combined).all()
        and np.isfinite(scoring_intercept).all()
    ):
        raise ValueError("context-matched inputs non-finite")
    return matched_hca + (combined - scoring_intercept)


def common_indices(
    left_keys: Sequence[Any], right_keys: Sequence[Any]
) -> tuple[IntArray, IntArray]:
    """Positions of the keys shared by both sequences (left order preserved).

    Duplicates on either side fail closed. Keys must be hashable; possession
    keys are ``(game_id, possession_seq)`` tuples or combined int64 codes.
    """
    left = list(left_keys)
    right = list(right_keys)
    if len(set(left)) != len(left):
        raise ValueError("left keys contain duplicates")
    if len(set(right)) != len(right):
        raise ValueError("right keys contain duplicates")
    right_pos = {key: i for i, key in enumerate(right)}
    pairs = [(i, right_pos[key]) for i, key in enumerate(left) if key in right_pos]
    if not pairs:
        raise ValueError("no shared keys")
    left_idx = np.array([p[0] for p in pairs], dtype=np.int64)
    right_idx = np.array([p[1] for p in pairs], dtype=np.int64)
    return left_idx, right_idx


def fit_linear_recalibration(y: FloatArray, pred: FloatArray) -> tuple[float, float]:
    """OLS ``(a, b)`` for ``y ~ a + b*pred``; identity when slope is unidentified."""
    y = np.asarray(y, dtype=np.float64)
    pred = np.asarray(pred, dtype=np.float64)
    if (
        y.shape != pred.shape
        or y.ndim != 1
        or not np.isfinite(y).all()
        or not np.isfinite(pred).all()
    ):
        raise ValueError("recalibration inputs misaligned or non-finite")
    if len(y) < 2 or float(np.var(pred)) <= 0.0:
        return 0.0, 1.0
    slope, intercept = np.polyfit(pred, y, 1)
    return float(intercept), float(slope)


def walk_forward_calibrate(
    y: FloatArray,
    pred: FloatArray,
    known_ord: IntArray,
    week_ord: IntArray,
    *,
    min_train: int = RECALIBRATION_MIN_TRAIN,
) -> tuple[FloatArray, dict[int, dict[str, Any]]]:
    """Expanding strictly-earlier recalibration by Monday week.

    For each week, ``(a, b)`` is fit only on rows with ``known_ord`` strictly
    before that week's first known day (same fold). Until the pool reaches
    ``min_train`` rows (or slope is unidentified) the identity is used and the
    week is labelled ``fallback``. Mutating future rows cannot change earlier
    weeks' parameters (tested).
    """
    y = np.asarray(y, dtype=np.float64)
    pred = np.asarray(pred, dtype=np.float64)
    known_ord = np.asarray(known_ord, dtype=np.int64)
    week_ord = np.asarray(week_ord, dtype=np.int64)
    if not (y.shape == pred.shape == known_ord.shape == week_ord.shape) or y.ndim != 1:
        raise ValueError("walk-forward inputs misaligned")
    if not np.isfinite(y).all() or not np.isfinite(pred).all():
        raise ValueError("walk-forward inputs non-finite")
    out = pred.copy()
    params: dict[int, dict[str, Any]] = {}
    for week in sorted(int(w) for w in np.unique(week_ord).tolist()):
        week_mask = week_ord == week
        cutoff = int(np.min(known_ord[week_mask]))
        train = known_ord < cutoff
        n_train = int(np.count_nonzero(train))
        a, b = fit_linear_recalibration(y[train], pred[train]) if n_train >= 2 else (0.0, 1.0)
        fallback = n_train < min_train or (n_train >= 2 and float(np.var(pred[train])) <= 0.0)
        if n_train < min_train:
            a, b = 0.0, 1.0
        out[week_mask] = a + b * pred[week_mask]
        params[week] = {
            "week_ord": week,
            "cutoff_known_ord": cutoff,
            "train_n": n_train,
            "intercept": float(a),
            "slope": float(b),
            "fallback_identity": bool(fallback),
        }
    return out, params


def aggregate_game_margin(
    pred_pp100: FloatArray, sign: FloatArray, game_code: IntArray
) -> dict[int, float]:
    """Per-game signed points: ``sum(sign * pred_pp100) / 100`` keyed by game code."""
    pred_pp100 = np.asarray(pred_pp100, dtype=np.float64)
    sign = np.asarray(sign, dtype=np.float64)
    game_code = np.asarray(game_code, dtype=np.int64)
    if not (pred_pp100.shape == sign.shape == game_code.shape):
        raise ValueError("aggregation inputs misaligned")
    if not np.isfinite(pred_pp100).all() or not np.all(np.abs(sign) == 1.0):
        raise ValueError("aggregation needs finite predictions and +/-1 signs")
    totals: dict[int, float] = defaultdict(float)
    for game, value in zip(game_code.tolist(), (sign * pred_pp100 / 100.0).tolist(), strict=True):
        totals[int(game)] += float(value)
    return dict(sorted(totals.items()))


def reconciliation_stats(
    aggregated: Mapping[int, float], reference: Mapping[int, float]
) -> dict[str, Any]:
    """Gap between aggregated possession margins and a game-level reference."""
    keys = sorted(set(aggregated) & set(reference))
    if not keys:
        raise ValueError("no overlapping games for reconciliation")
    agg = np.array([aggregated[k] for k in keys], dtype=np.float64)
    ref = np.array([reference[k] for k in keys], dtype=np.float64)
    gap = agg - ref
    corr = float(np.corrcoef(agg, ref)[0, 1]) if np.var(agg) > 0 and np.var(ref) > 0 else None
    return {
        "n_games": len(keys),
        "mean_gap": float(np.mean(gap)),
        "mae_gap": float(np.mean(np.abs(gap))),
        "rmse_gap": float(np.sqrt(np.mean(gap**2))),
        "max_abs_gap": float(np.max(np.abs(gap))),
        "correlation": corr,
        "reference_missing_games": len(set(reference) - set(keys)),
        "aggregated_missing_games": len(set(aggregated) - set(keys)),
    }


def summarize_shared(
    y: FloatArray,
    preds: Mapping[str, FloatArray],
    known_ord: IntArray,
    week_ord: IntArray,
    game_code: IntArray,
    *,
    draws: int = BOOTSTRAP_DRAWS,
    seed: int = BOOTSTRAP_SEED,
    min_train: int = RECALIBRATION_MIN_TRAIN,
    calibration_basis: str = "strictly-earlier same-fold possessions only; identity until min_train",
) -> dict[str, Any]:
    """Per-arm level-free grading plus walk-forward calibrated MSE and paired contrasts."""
    y = np.asarray(y, dtype=np.float64)
    known_ord = np.asarray(known_ord, dtype=np.int64)
    week_ord = np.asarray(week_ord, dtype=np.int64)
    game_code = np.asarray(game_code, dtype=np.int64)
    if missing := [name for name in ARM_ORDER if name not in preds]:
        raise ValueError(f"missing arms: {missing}")
    arms: dict[str, Any] = {}
    for name in ARM_ORDER:
        pred = np.asarray(preds[name], dtype=np.float64)
        if pred.shape != y.shape or not np.isfinite(pred).all():
            raise ValueError(f"{name}: predictions misaligned or non-finite")
        entry = arm_metrics(y, pred)
        cal_pred, params = walk_forward_calibrate(y, pred, known_ord, week_ord, min_train=min_train)
        entry["walk_forward_calibrated"] = {
            "mse": float(np.mean((cal_pred - y) ** 2)),
            "n_fallback_weeks": int(sum(p["fallback_identity"] for p in params.values())),
            "n_weeks": len(params),
            "basis": calibration_basis,
        }
        arms[name] = entry
    contrasts: dict[str, Any] = {}
    for candidate, control in (PRIMARY_CONTRAST, *SECONDARY_CONTRASTS):
        contrasts[f"{candidate}_minus_{control}"] = paired_contrast(
            y,
            np.asarray(preds[candidate], dtype=np.float64),
            np.asarray(preds[control], dtype=np.float64),
            week_ord,
            game_codes=game_code,
            draws=draws,
            seed=seed,
        )
    return {"n": int(len(y)), "arms": arms, "contrasts": contrasts}


def verdicts_from_summaries(folds: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    """Descriptive grading verdicts (no adoption claim; #571 retained ten-arm)."""
    key = f"{PRIMARY_CONTRAST[0]}_minus_{PRIMARY_CONTRAST[1]}"
    per_fold: dict[str, Any] = {}
    gold_signs: list[int] = []
    for label in GOLD_LABELS:
        contrast = folds.get(label, {}).get("contrasts", {}).get(key, {})
        delta = contrast.get("delta_level_free_mse")
        ci = contrast.get("delta_level_free_week_ci95")
        per_fold[label] = {
            "delta_level_free_mse": delta,
            "level_free_week_ci95": ci,
            "basis": "context-matched primary contrast (bil548_context_matched - "
            "ten_arm_possession); Gold folds are previously inspected (descriptive, "
            "retrospective only); Silver is development-exposed and decides nothing.",
        }
        if delta is not None and ci is not None and ci[0] is not None and ci[1] is not None:
            if delta < 0 and ci[1] < 0:
                gold_signs.append(-1)
            elif delta > 0 and ci[0] > 0:
                gold_signs.append(1)
            else:
                gold_signs.append(0)
    if len(gold_signs) == 2 and gold_signs == [-1, -1]:
        verdict = (
            "bil548_context_matched_level_free_advantage_on_shared_keys_"
            "both_gold_folds_retrospective"
        )
    elif len(gold_signs) == 2 and gold_signs == [1, 1]:
        verdict = (
            "ten_arm_level_free_advantage_over_bil548_context_matched_"
            "on_shared_keys_both_gold_folds_retrospective"
        )
    else:
        verdict = "level_free_shared_key_grading_inconclusive_or_mixed_retrospective"
    return {
        "verdict": verdict,
        "per_fold_primary_contrast": per_fold,
        "adoption": "none_measurement_only_ten_arm_retained_at_game_level_per_issue_571",
        "primary_metric": "level-free MSE delta (bil548_context_matched - "
        "ten_arm_possession) at shared possession keys, Monday-week paired CI, "
        "seed 535; context-matched so neither side carries a context-head advantage",
        "secondary_confounded_metric": "level-free MSE delta (bil548_combined - "
        "ten_arm_possession) is retained as a secondary contrast only, labelled "
        "confounded-by-context (ten-arm side carries the shared context head)",
    }


# --- real-data helpers (lazy imports keep module import filesystem-free) ---------------------


@dataclass(frozen=True)
class RatingDay:
    values: dict[int, tuple[float, float, float, float, float, float]]
    intercept: float


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_ratings_csv(
    path: Path, expected_sha256: str = RATINGS_CSV_SHA256
) -> dict[tuple[int, int], RatingDay]:
    """Parse the cached #548 ratings CSV keyed by (season_start_year, origin ord).

    Each value tuple is ``(off, def, prior_off, prior_def, resid_off, resid_def)``
    per player; the day's scoring intercept must be constant across rows.
    """
    actual = _sha256_file(path)
    if actual != expected_sha256:
        raise ValueError(f"ratings CSV SHA-256 {actual} differs from pin {expected_sha256}")
    by_day: dict[tuple[int, int], dict[int, tuple[float, float, float, float, float, float]]] = {}
    intercepts: dict[tuple[int, int], float] = {}
    with path.open(newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            season = int(row["season_start_year"])
            origin = date.fromisoformat(row["origin_date"]).toordinal()
            key = (season, origin)
            intercept = float(row["scoring_intercept_per100"])
            if key in intercepts and intercepts[key] != intercept:
                raise ValueError(f"non-constant scoring intercept on {key}")
            intercepts[key] = intercept
            by_day.setdefault(key, {})[int(row["player_id"])] = (
                float(row["off_per100"]),
                float(row["def_per100"]),
                float(row["prior_off_per100"]),
                float(row["prior_def_per100"]),
                float(row["residual_off_per100"]),
                float(row["residual_def_per100"]),
            )
    return {
        key: RatingDay(values=values, intercept=intercepts[key]) for key, values in by_day.items()
    }


def bil_fold_predictions(
    panel: PossessionPanel, season: int, ratings: Mapping[tuple[int, int], RatingDay]
) -> dict[str, Any]:
    """Exact #548 combined/prior/residual-component predictions on one eval season.

    Returns arrays over the season's regular possessions (panel order) plus a
    support mask (every share-weighted segment player rated that day). The
    prior array is the standalone #548 prior-only prediction: the CSV prior
    components are checkpoint-centered, so adding the combined scoring
    intercept to their share-weighted sum equals the prior-only prediction
    exactly (the prior-only intercept equals ``I - 5*c_prior_off +
    5*c_prior_def`` by the #548 checkpoint OLS identity); the runner validates
    the resulting MSE against the #548 evidence and fails closed on drift.
    """
    eval_mask = panel.regular & (panel.season == season)
    eval_rows = np.flatnonzero(eval_mask)
    if len(eval_rows) == 0:
        raise ValueError(f"season {season}: no regular possessions")
    local_of = np.full(len(panel.season), -1, dtype=np.int64)
    local_of[eval_rows] = np.arange(len(eval_rows), dtype=np.int64)
    seg_mask = eval_mask[panel.seg_possession]
    seg_idx = np.flatnonzero(seg_mask)
    seg_local = local_of[panel.seg_possession[seg_idx]]
    seg_day = panel.known_ord[panel.seg_possession[seg_idx]]
    parr = np.asarray(panel.player_ids, dtype=np.int64)
    off_pos = np.searchsorted(parr, panel.seg_offense[seg_idx])
    def_pos = np.searchsorted(parr, panel.seg_defense[seg_idx])
    if np.any(parr[off_pos] != panel.seg_offense[seg_idx]) or np.any(
        parr[def_pos] != panel.seg_defense[seg_idx]
    ):
        raise ValueError(f"season {season}: segment player outside panel universe")
    n_players = len(parr)
    combined = np.zeros(len(eval_rows), dtype=np.float64)
    prior = np.zeros(len(eval_rows), dtype=np.float64)
    residual = np.zeros(len(eval_rows), dtype=np.float64)
    intercept_arr = np.full(len(eval_rows), np.nan, dtype=np.float64)
    support = np.ones(len(eval_rows), dtype=bool)
    order = np.argsort(seg_day, kind="stable")
    seg_sorted = seg_idx[order]
    day_sorted = seg_day[order]
    local_sorted = seg_local[order]
    uniq_days, starts = np.unique(day_sorted, return_index=True)
    comp_cols = (0, 1, 2, 3, 4, 5)
    for gi, dord in enumerate(uniq_days.tolist()):
        lo = int(starts[gi])
        hi = int(starts[gi + 1]) if gi + 1 < len(starts) else len(seg_sorted)
        sidx = seg_sorted[lo:hi]
        lidx = local_sorted[lo:hi]
        day = ratings.get((season, int(dord)))
        if day is None:
            support[np.unique(lidx)] = False
            combined[np.unique(lidx)] = np.nan
            prior[np.unique(lidx)] = np.nan
            residual[np.unique(lidx)] = np.nan
            continue
        arrays = [np.zeros(n_players, dtype=np.float64) for _ in comp_cols]
        present = np.zeros(n_players, dtype=bool)
        for pid, vals in day.values.items():
            pos = int(np.searchsorted(parr, pid))
            if pos >= n_players or int(parr[pos]) != pid:
                continue
            for arr, val in zip(arrays, vals, strict=True):
                arr[pos] = val
            present[pos] = True
        off_v, def_v, prior_off, prior_def, resid_off, resid_def = arrays
        share = panel.seg_share[sidx]
        np.add.at(
            combined,
            lidx,
            share
            * (off_v[off_pos[order[lo:hi]]].sum(axis=1) - def_v[def_pos[order[lo:hi]]].sum(axis=1)),
        )
        np.add.at(
            prior,
            lidx,
            share
            * (
                prior_off[off_pos[order[lo:hi]]].sum(axis=1)
                - prior_def[def_pos[order[lo:hi]]].sum(axis=1)
            ),
        )
        np.add.at(
            residual,
            lidx,
            share
            * (
                resid_off[off_pos[order[lo:hi]]].sum(axis=1)
                - resid_def[def_pos[order[lo:hi]]].sum(axis=1)
            ),
        )
        unique_local = np.unique(lidx)
        combined[unique_local] += day.intercept
        prior[unique_local] += day.intercept
        residual[unique_local] += day.intercept
        intercept_arr[unique_local] = day.intercept
        missing = ((~present[off_pos[order[lo:hi]]]) | (~present[def_pos[order[lo:hi]]])).any(
            axis=1
        )
        unsupported = np.unique(lidx[missing & (share > 0)])
        support[unsupported] = False
    return {
        "rows": eval_rows,
        "combined": combined,
        "prior_component": prior,
        "residual_component": residual,
        "intercept": intercept_arr,
        "support": support,
    }


def _possession_seqs(split_root: Path, seasons: Sequence[int], panel: PossessionPanel) -> IntArray:
    """Reconstruct possession_seq in panel order from split parquet; validate y/known.

    Panel order is the #547 loader's first-seen order under
    ``ORDER BY game_date, game_id, possession_seq, stint_seq``; segments of one
    possession are contiguous in that order, so the deduped sorted key sequence
    reproduces it. Validation against panel y and known day fails closed.
    """
    import pyarrow.parquet as pq  # type: ignore[import-untyped]

    labels = {
        2019: "2019-20",
        2020: "2020-21",
        2021: "2021-22",
        2022: "2022-23",
        2023: "2023-24",
        2024: "2024-25",
        2025: "2025-26",
    }
    seq_parts: list[NDArray[np.int64]] = []
    for year in seasons:
        path = split_root / labels[year] / "possession_segment.parquet"
        table = pq.read_table(
            path,
            columns=[
                "game_id",
                "stream_revision",
                "possession_seq",
                "game_date",
                "observed_date",
                "control_points",
            ],
        )
        rows = table.to_pylist()
        rows.sort(
            key=lambda r: (
                str(r["game_date"]),
                int(r["game_id"]),
                int(r["possession_seq"]),
            )
        )
        seen: dict[tuple[int, int, int], list[Any]] = {}
        order_keys: list[tuple[int, int, int]] = []
        for r in rows:
            key = (int(r["game_id"]), int(r["stream_revision"]), int(r["possession_seq"]))
            if key not in seen:
                seen[key] = [r["game_date"], r["observed_date"], 0]
                order_keys.append(key)
            seen[key][2] += int(r["control_points"])
        mask = panel.season == year
        if len(order_keys) != int(np.count_nonzero(mask)):
            raise ValueError(f"{year}: reconstructed possession count differs from panel")
        cp = np.array([seen[k][2] for k in order_keys], dtype=np.float64) * 100.0
        if not np.array_equal(cp, panel.y_pp100[mask]):
            raise ValueError(f"{year}: reconstructed control points differ from panel y")
        known = np.array(
            [
                max(
                    date.fromisoformat(str(seen[k][0])[:10]),
                    date.fromisoformat(str(seen[k][1])[:10]),
                ).toordinal()
                for k in order_keys
            ],
            dtype=np.int64,
        )
        if not np.array_equal(known, panel.known_ord[mask]):
            raise ValueError(f"{year}: reconstructed known days differ from panel")
        seq_parts.append(np.array([k[2] for k in order_keys], dtype=np.int64))
    return np.concatenate(seq_parts) if seq_parts else np.array([], dtype=np.int64)


REGISTRATION_RELPATH = Path("docs") / "research" / "expanded-rapm-cohort-v1.json"


def _repo_root_with_registration(anchor: Path) -> Path | None:
    """Nearest ancestor of ``anchor`` (inclusive) holding the cohort registration."""
    for root in [anchor.resolve(), *anchor.resolve().parents]:
        if (root / REGISTRATION_RELPATH).is_file():
            return root
    return None


def _registration_path(data_root: Path) -> Path:
    """Resolve the pinned cohort registration independent of the caller's cwd.

    ``bil.models.lebron.luck.season_sources`` defaults to a repo-relative
    registration path, which fails from any other cwd. Walk up from the data
    root (its repo ancestor), then from this file's checkout ancestors.
    """
    for anchor in (data_root, Path(__file__).resolve(), Path.cwd()):
        root = _repo_root_with_registration(anchor)
        if root is not None:
            return root / REGISTRATION_RELPATH
    raise ValueError(
        "cannot locate docs/research/expanded-rapm-cohort-v1.json from data root, "
        "package location, or cwd"
    )


def _ensure_registration_cwd(data_root: Path) -> None:
    """CLI only: chdir to the repo root holding the registration when cwd lacks it.

    The reused #547 panel loader resolves the same registration relative to cwd;
    anchoring the CLI process there makes the entry point cwd-independent
    (library callers should run from a repo root or accept that loader's limit).
    """
    if (Path.cwd() / REGISTRATION_RELPATH).is_file():
        return
    root = _repo_root_with_registration(data_root)
    if root is not None:
        os.chdir(root)


def _home_teams(data_root: Path, seasons: Sequence[int]) -> dict[int, int]:
    """Game -> home team id from the pinned pilot game table (max revision)."""
    import pyarrow.parquet as pq

    from bil.models.lebron.luck import season_sources

    sources = {s.year: s for s in season_sources(registration=_registration_path(data_root))}
    homes: dict[int, int] = {}
    for year in seasons:
        source = sources[year]
        path = data_root / "processed" / source.label / source.pilot_build / "game.parquet"
        table = pq.read_table(path, columns=["game_id", "revision", "home_team_id"])
        best: dict[int, tuple[int, int]] = {}
        for r in table.to_pylist():
            gid = int(str(r["game_id"]))
            rev = int(r["revision"])
            if gid not in best or rev > best[gid][0]:
                best[gid] = (rev, int(str(r["home_team_id"])))
        for gid, (_, home) in best.items():
            if gid in homes and homes[gid] != home:
                raise ValueError(f"game {gid}: conflicting home teams across seasons")
            homes[gid] = home
    return homes


def _peak_memory_bytes() -> int | None:
    try:
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return int(peak if sys.platform == "darwin" else peak * 1024)
    except (ValueError, OSError):
        return None


def _mse(y: FloatArray, pred: FloatArray) -> float:
    return float(np.mean((np.asarray(pred, dtype=np.float64) - y) ** 2))


def run_grading(
    data_root: Path,
    split_root: Path,
    ratings_csv: Path,
    evidence_548: Path,
    reference_fixture: Path,
    *,
    bootstrap_draws: int = BOOTSTRAP_DRAWS,
    seed: int = BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """Full retrospective grading run; returns the evidence dict (no writes)."""
    started = time.perf_counter()
    ratings_sha = _sha256_file(ratings_csv)
    ratings = load_ratings_csv(ratings_csv)
    evidence548: dict[str, Any] = json.loads(evidence_548.read_text(encoding="utf-8"))
    panel, panel_audits = load_possession_panel(data_root, split_root, (2023, 2024, 2025))
    seasons = (2023, 2024, 2025)
    seq = _possession_seqs(split_root, seasons, panel)
    homes = _home_teams(data_root, seasons)
    fixture = read_fixture(reference_fixture)
    poss = fixture.possessions
    games = fixture.games
    # Fixture regular-season rows per season, keyed by combined int64 code.
    fx_season = np.asarray(poss["season"], dtype=np.int64)
    fx_playoff = np.asarray(poss["playoff"], dtype=bool)
    fx_code = np.asarray(poss["game_id"], dtype=np.int64) * 1_000_000 + np.asarray(
        poss["possession_seq"], dtype=np.int64
    )
    if len(set(fx_code.tolist())) != len(fx_code):
        raise ValueError("fixture possession keys are duplicated")

    folds_out: dict[str, Any] = {}
    pooled_parts: list[dict[str, Any]] = []
    validation: dict[str, Any] = {}
    for label, season, exposed in FOLDS:
        bil = bil_fold_predictions(panel, season, ratings)
        rows = np.asarray(bil["rows"], dtype=np.int64)
        combined = np.asarray(bil["combined"], dtype=np.float64)
        prior_comp = np.asarray(bil["prior_component"], dtype=np.float64)
        resid_comp = np.asarray(bil["residual_component"], dtype=np.float64)
        intercept_arr = np.asarray(bil["intercept"], dtype=np.float64)
        support = np.asarray(bil["support"], dtype=bool)
        y_eval = panel.y_pp100[rows]
        fold_evidence = evidence548["folds"][label]["metrics"]["arms"]
        val: dict[str, Any] = {}
        for arm_name, arr in ((BIL_COMBINED, combined), (PRIOR_ONLY, prior_comp)):
            got = _mse(y_eval[support], arr[support]) if np.any(support) else None
            expected = float(
                fold_evidence["combined" if arm_name == BIL_COMBINED else "prior_only"]["mse"]
            )
            val[arm_name] = {
                "recomputed_mse_supported": got,
                "evidence_548_mse": expected,
                "gap": None if got is None else abs(got - expected),
            }
            if got is None or abs(got - expected) > VALIDATION_MSE_TOLERANCE:
                raise ValueError(
                    f"{label} {arm_name}: recomputed MSE {got} differs from #548 evidence {expected}"
                )
        resid_supported_mse = _mse(y_eval[support], resid_comp[support])
        val["residual_component_note"] = (
            "component arm (combined intercept + residual components), not the #548 "
            f"on_court_only refit; supported MSE {resid_supported_mse:.3f} vs evidence "
            f"on_court_only {fold_evidence['on_court_only']['mse']:.3f}"
        )
        validation[label] = val

        panel_keys = panel.game_code[rows].astype(np.int64) * 1_000_000 + seq[rows]
        fx_mask_season = (fx_season == season) & ~fx_playoff
        fx_idx_season = np.flatnonzero(fx_mask_season)
        fx_codes_season = fx_code[fx_idx_season]
        left_pos, right_pos = common_indices(panel_keys.tolist(), fx_codes_season.tolist())
        fx_rows = fx_idx_season[right_pos]
        eval_rows_common = rows[left_pos]
        y_panel = panel.y_pp100[eval_rows_common]
        y_fixture = np.asarray(poss["y"][fx_rows], dtype=np.float64)
        y_match = y_panel == y_fixture
        mismatch_rate = 1.0 - float(np.mean(y_match)) if len(y_match) else 1.0
        if mismatch_rate > Y_MISMATCH_MAX_RATE:
            raise ValueError(f"{label}: panel/fixture y mismatch rate {mismatch_rate} too high")
        keep = y_match & support[left_pos]
        rows_c = eval_rows_common[keep]
        fx_c = fx_rows[keep]
        y_c = y_panel[keep]
        combined_c = combined[left_pos][keep]
        matched_hca_c = np.asarray(poss["matched_hca"][fx_c], dtype=np.float64)
        preds = {
            BIL_COMBINED: combined_c,
            BIL_CONTEXT_MATCHED: context_matched_bil(
                matched_hca_c, combined_c, intercept_arr[left_pos][keep]
            ),
            CONTEXT_ONLY: matched_hca_c,
            PRIOR_ONLY: prior_comp[left_pos][keep],
            RESIDUAL_COMPONENT: resid_comp[left_pos][keep],
            TEN_ARM: np.asarray(poss["ensemble_all"][fx_c], dtype=np.float64),
            TEN_ARM_BASE: np.asarray(poss["ensemble_base"][fx_c], dtype=np.float64),
            TEAM_DAILY: np.asarray(poss["matched_team_daily"][fx_c], dtype=np.float64),
        }
        # Pool-selection characterization (exact panel-y means; the dropped set is
        # every bil eval possession not graded here - absent from the m11 fixture
        # pool, y-mismatched, or unsupported).
        graded_global = set(rows_c.tolist())
        graded_local = np.array([int(r) in graded_global for r in rows.tolist()], dtype=bool)
        dropped_mask = ~graded_local
        pool_characterization = {
            "mean_y_pp100_eval_full": float(np.mean(y_eval)),
            "mean_y_pp100_graded_common": float(np.mean(y_c)) if len(y_c) else None,
            "mean_y_pp100_dropped_from_grading": (
                float(np.mean(y_eval[dropped_mask])) if np.any(dropped_mask) else None
            ),
            "n_dropped_from_grading": int(np.count_nonzero(dropped_mask)),
            "note": "exact panel-y means over the three pools. The dropped set is the "
            "complement of the graded common pool (possessions absent from the m11 "
            "fixture pool, plus y-mismatches/unsupported); its higher mean score "
            "(inferred directly from these exact means; cf. the bil level-bias shift "
            "between pools) is reported as a characterization of WHAT is dropped, "
            "not why - the m11 pool-selection mechanism is not characterized here "
            "and generalization beyond the graded common pool is uncharacterised",
        }
        known_c = panel.known_ord[rows_c]
        week_c = panel.week_ord[rows_c]
        game_c = panel.game_code[rows_c]
        summary = summarize_shared(
            y_c, preds, known_c, week_c, game_c, draws=bootstrap_draws, seed=seed
        )
        # Game aggregation reconciliation (before any game calibration heads):
        # aggregate the fixture-pool ten-arm possession predictions with realized
        # signs over every panel possession present in the fixture that season.
        home_arr = np.array([homes.get(int(g), -1) for g in game_c.tolist()], dtype=np.int64)
        if np.any(home_arr < 0):
            raise ValueError(f"{label}: panel game missing from pilot game table")
        off_team = np.array([str(t) for t in panel.offense_team[rows_c].tolist()], dtype=object)
        sign_c = np.where(
            off_team == np.array([str(h) for h in home_arr.tolist()], dtype=object), 1.0, -1.0
        )
        agg_ten = aggregate_game_margin(preds[TEN_ARM], sign_c, game_c)
        agg_bil = aggregate_game_margin(preds[BIL_COMBINED], sign_c, game_c)
        # Same-pool actual aggregate: separates pool exclusion (common-pool actual
        # vs margin) from weighting/rating disagreement (ten-arm agg vs common-pool
        # actual at identical possessions/signs).
        agg_actual_common = aggregate_game_margin(y_c, sign_c, game_c)
        gm_mask = (np.asarray(games["season"], dtype=np.int64) == season) & ~np.asarray(
            games["playoff"], dtype=bool
        )
        gm_idx = np.flatnonzero(gm_mask)
        ref_margin = {
            int(g): float(m)
            for g, m in zip(
                np.asarray(games["game_id"])[gm_idx].tolist(),
                np.asarray(games["margin"], dtype=np.float64)[gm_idx].tolist(),
                strict=True,
            )
        }
        ref_ens_proj = {
            int(g): float(m)
            for g, m in zip(
                np.asarray(games["game_id"])[gm_idx].tolist(),
                np.asarray(games["ensemble_all_projected"], dtype=np.float64)[gm_idx].tolist(),
                strict=True,
            )
        }
        # Actual-margin identity on the full panel pool (validates home/sign/seq):
        full_mask = panel.regular & (panel.season == season)
        full_rows = np.flatnonzero(full_mask)
        full_home = np.array(
            [homes.get(int(g), -1) for g in panel.game_code[full_rows].tolist()], dtype=np.int64
        )
        if np.any(full_home < 0):
            raise ValueError(f"{label}: panel game missing from pilot game table (full pool)")
        full_sign = np.where(
            np.array([str(t) for t in panel.offense_team[full_rows].tolist()], dtype=object)
            == np.array([str(h) for h in full_home.tolist()], dtype=object),
            1.0,
            -1.0,
        )
        agg_actual_full = aggregate_game_margin(
            panel.y_pp100[full_rows], full_sign, panel.game_code[full_rows]
        )
        actual_identity = reconciliation_stats(agg_actual_full, ref_margin)
        folds_out[label] = {
            "season": season,
            "development_exposed": exposed,
            "n_bil_eval_regular": int(len(rows)),
            "n_fixture_regular": int(len(fx_idx_season)),
            "n_key_intersection": int(len(left_pos)),
            "n_y_mismatches_excluded": int(np.count_nonzero(~y_match)),
            "n_common_graded": int(len(rows_c)),
            "bil_support_rate_on_eval": float(np.mean(support)),
            "bil_support_rate_on_intersection": float(np.mean(support[left_pos])),
            "ten_arm_coverage_of_bil_eval": float(len(left_pos) / max(len(rows), 1)),
            "pool_characterization": pool_characterization,
            "summary": summary,
            "reconciliation": {
                "definition": "aggregate_game_margin (sum sign*pred/100 over graded common "
                "possessions) vs fixture game predictions BEFORE game calibration heads "
                "(ensemble_all_projected is the pre-head game-weighted raw ensemble)",
                "ten_arm_agg_vs_ensemble_all_projected": reconciliation_stats(
                    agg_ten, ref_ens_proj
                ),
                "bil_agg_vs_ensemble_all_projected": reconciliation_stats(agg_bil, ref_ens_proj),
                "actual_full_pool_agg_vs_fixture_margin": actual_identity,
                "actual_common_pool_agg_vs_fixture_margin": reconciliation_stats(
                    agg_actual_common, ref_margin
                ),
                "actual_common_pool_agg_vs_ensemble_all_projected": reconciliation_stats(
                    agg_actual_common, ref_ens_proj
                ),
                "ten_arm_agg_vs_actual_common_pool": reconciliation_stats(
                    agg_ten, agg_actual_common
                ),
                "decomposition_note": "pool-exclusion contribution = actual_common_pool_agg "
                "vs fixture margin (same possessions, actual points); weighting/rating "
                "contribution = ten_arm_agg vs actual_common_pool at identical "
                "possessions and signs. Their sum (in gap terms) is the ten-arm "
                "aggregation gap vs the projected ensemble",
                "note": "aggregation uses the fixture/common possession pool (a subset of each "
                "game's possessions) and realized lineups, while the projected game view uses "
                "projected minutes and game weights; exact equality is not expected and the "
                "gap is reported, not asserted away",
            },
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
    pooled_summary: dict[str, Any] = {}
    gold_parts = [p for p in pooled_parts if p["label"] in GOLD_LABELS]
    if gold_parts:
        pooled_summary = summarize_shared(
            np.concatenate([p["y"] for p in gold_parts]),
            {name: np.concatenate([p["preds"][name] for p in gold_parts]) for name in ARM_ORDER},
            np.concatenate([p["known"] for p in gold_parts]),
            np.concatenate([p["week"] for p in gold_parts]),
            np.concatenate([p["game"] for p in gold_parts]),
            draws=bootstrap_draws,
            seed=seed,
            calibration_basis="pooled descriptive only: strictly-earlier possessions "
            "across both Gold folds combined (walk-forward training crosses seasons); "
            "identity until min_train",
        )
    verdicts = verdicts_from_summaries({label: folds_out[label]["summary"] for label in folds_out})
    return {
        "version": VERSION,
        "evidence_label": EVIDENCE_LABEL,
        "issue": 607,
        "definition": {
            "ten_arm_possession": TEN_ARM_DEFINITION,
            "context_head": CONTEXT_HEAD_DEFINITION,
            "arms": {
                BIL_COMBINED: "cached #548 ratings (hash-verified), scoring intercept + "
                "share-weighted off minus def on realized segments (NO context head)",
                BIL_CONTEXT_MATCHED: "fixture matched_hca + (bil548_combined - "
                "scoring_intercept): #548 player signal on the same frozen context "
                "base the ten-arm side carries (primary arm)",
                CONTEXT_ONLY: "fixture matched_hca alone = frozen context head base "
                "(decomposition arm)",
                PRIOR_ONLY: "#548 prior-only component (validated vs #548 evidence MSE)",
                RESIDUAL_COMPONENT: "combined intercept + #548 residual components; NOT the "
                "standalone on_court_only refit (not stored in cached ratings)",
                TEN_ARM_BASE: "fixture ensemble_base possession predictions (with context base)",
                TEAM_DAILY: "fixture matched_team_daily (context-matched, no dev intercept; "
                "includes the shared context base)",
            },
            "primary_contrast": f"{BIL_CONTEXT_MATCHED}_minus_{TEN_ARM} "
            "(context-matched like-for-like, level-free)",
            "contrast_labels": CONTRAST_LABELS,
            "context_note": "the fixture (ten-arm/team_daily/context) side carries the frozen "
            "shared context head (fit through 2023-04-09, pre-eval); the #548-alone arms "
            "carry only a scalar intercept. Uncodmatched contrasts are labelled "
            "confounded-by-context",
            "interval_coverage": "n/a - fixture publishes no possession predictive SD and "
            "#548 rating uncertainties are not outcome SDs",
            "calibrated_view": "walk-forward possession-level linear recalibration on "
            "strictly-earlier same-fold possessions (per fold); pooled-Gold "
            "walk-forward training crosses seasons and is descriptive only; "
            "diagnostic only",
        },
        "inputs": {
            "ratings_csv_sha256": ratings_sha,
            "ratings_csv_pin": RATINGS_CSV_SHA256,
            "panel_audits": panel_audits,
            "fixture_manifest_sha256": fixture.manifest.get("manifest_sha256"),
            "evidence_548_validation": validation,
            "seq_reconstruction": "validated vs panel y_pp100 and known_ord per season (exact)",
        },
        "folds": folds_out,
        "pooled_gold_descriptive": pooled_summary,
        "verdicts": verdicts,
        "runtime_seconds": round(time.perf_counter() - started, 3),
        "peak_memory_bytes": _peak_memory_bytes(),
    }


def _require_outside_repo(path: Path) -> None:
    resolved = path.resolve()
    roots: list[Path] = []
    try:
        roots.append(Path(__file__).resolve().parents[3])
    except (IndexError, OSError):
        pass
    cwd = Path.cwd().resolve()
    if (cwd / "pyproject.toml").is_file():
        roots.append(cwd)
    for root in roots:
        try:
            resolved.relative_to(root.resolve())
        except ValueError:
            continue
        raise ValueError(f"output must be outside the repository: {resolved} (under {root})")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--split-root", type=Path, required=True)
    parser.add_argument("--ratings-csv", type=Path, required=True)
    parser.add_argument("--evidence-548", type=Path, required=True)
    parser.add_argument("--reference-fixture", type=Path, required=True)
    parser.add_argument(
        "--output", type=Path, required=True, help="evidence JSON (must not exist; outside repo)"
    )
    parser.add_argument("--bootstrap-draws", type=int, default=BOOTSTRAP_DRAWS)
    args = parser.parse_args(argv)
    output: Path = args.output.resolve()
    _require_outside_repo(output)
    if output.exists():
        raise FileExistsError(f"refusing to overwrite output {output}")
    _ensure_registration_cwd(args.data_root.resolve())
    evidence = run_grading(
        args.data_root.resolve(),
        args.split_root.resolve(),
        args.ratings_csv.resolve(),
        args.evidence_548.resolve(),
        args.reference_fixture.resolve(),
        bootstrap_draws=int(args.bootstrap_draws),
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8") as handle:
        json.dump(evidence, handle, indent=2, sort_keys=True)
        handle.write("\n")
    print(
        json.dumps(
            {
                "version": evidence["version"],
                "verdict": evidence["verdicts"]["verdict"],
                "runtime_seconds": evidence["runtime_seconds"],
                "output": str(output),
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
