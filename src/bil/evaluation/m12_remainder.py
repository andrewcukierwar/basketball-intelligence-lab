"""#571 remainder: ablations, per-output locks, uncertainty comparison (#615).

Retrospective replay only (development evidence; Gold 2023-25 previously
inspected, Silver 2025-26 development-exposed). No prospective claim is made.

STEP 0 API map (verified in source; lead-frozen design for #615):

* Frozen candidate (#571, ``bil.models.m12_frozen_candidate``):
  ``paired_week_bootstrap`` (Monday-week, seed 535), ``SAFETY_SLICE_FLAGS`` /
  ``SAFETY_SLICE_DEFINITION`` (composite #570 exposure/trades/rookies slice),
  ``evaluate_candidate_gates`` gate arithmetic. Its evidence JSON stores
  aggregates only (no per-game predictions), so per-game ten-arm/direct
  forecasts are rebuilt here from the same #570 ``score_fold`` path.
* Direct (#570, ``bil.models.m12_direct_margin``): ``build_examples``,
  ``score_fold`` -> ``FoldScore`` (per-checkpoint ``game_trained_sigma`` in
  ``checkpoints``), ``load_reference_preds`` (``ten_arm_sigma`` = RMS of the
  12 frozen #536 head sigmas, 13.595... on the frozen fixture).
  ``GameExample.rest_diff``/``travel_diff`` exist as fields but are always
  built as ``None`` and are never read by ``fit_game_trained`` /
  ``predict_margin`` (the fitted form is intercept + slope*netdiff +
  home_coef*home with home_coef fitted 0) — scheduling context is therefore
  NOT in any frozen arm (sub-study (a) records n/a, never invents it).
* Simulation (#568, ``bil.models.m12_simulation``): ``SimulationConfig``
  carries ``skill_mode`` x ``rotation_mode``; ``simulate_games`` shares the
  pace/uniform main stream across skill modes and samples skills from a
  separate stream (paired CRN, NB3 repair); ``load_real_calibration_games``
  joins NO player effects on the real slice (``effects_source`` = none
  joined; ``home_effects``/``away_effects`` empty), so on the real common
  set sampled-skill cells are provably identical to fixed-skill cells at the
  same seed (``_sample_effects`` consumes nothing for empty effects).
  Separately, skill sampling is inert under the *expected* rotation even
  with joined effects, because centred personnel deltas are zero when draw
  minutes equal expected minutes (synthetic test). The
  runner verifies emptiness and reuses the fixed-skill forecasts for the
  sampled-skill cells, labelled ``collapsed_identity`` — never fabricated.
* Style interactions (#566, ``bil.models.m12_style_interactions``):
  ``predict_opportunities`` adds ``beta * interaction`` on the logit scale
  per channel (rim/tov/orb). No margin/total/player arm in the frozen stack
  imports or consumes this module (verified by source scan in the runner),
  so a common-set margin ablation is not coupled; zeroing the interaction
  reproduces the main-effects control exactly inside #566's own path
  (tested synthetically).
* Player simulation (#569, ``bil.models.m12_player_sim``):
  ``_load_real_slates`` (40-game priors slice; deterministic comparators are
  the #558 ``neutral_shares_alloc`` + #559 ``opportunity_alloc`` cores),
  ``simulate_player_games``, ``summarize_draws``, ``score_calibration``
  (per-stat MAE sim-vs-det with paired Monday-week intervals, seed 535).
* Delivery (#540, ``bil.evaluation.m12_delivery`` / ``m12_rehearsal``):
  ``slate``/``controls_for``/``candidate`` fixtures, ``make_bundle``,
  witness ``initialize``/``submit``, ``read_delivery`` admission
  (origin T-30, freeze T-25). Contract compute budgets
  (``docs/research/m12-contract.md`` Decisions): 120 s cold daily update,
  240 s early-origin-to-sealed batch (60 s slack in the 300 s window),
  4 GiB peak aggregate resident memory.

Frozen constants below are predeclared before scoring. Sub-studies:

(a) One-at-a-time ablations on the #571 300-game common set: rotation
    uncertainty OFF = sampled-skill/expected-rotation cell (collapsed to
    fixed/expected on the real slice, see above) vs the full
    sampled/sampled cell and vs the ten-arm, paired Monday-week CIs;
    scheduling OFF and style OFF recorded n/a with the code reasons above.
(b) Per-output locks under the contract other-outputs rule (line 47),
    in contract decision order: coverage/sample adequacy first (>=95%
    paired coverage, >=20 nonempty weeks overall and in the safety slice,
    positive control loss — inconclusive), then practical/safety
    thresholds (>=1% relative loss reduction, no >2% relative increase on
    the prespecified safety slice — a miss retains the control), then the
    week-CI superiority interval (including zero = inconclusive).
    Outputs: total points
    (simulated total_mean vs #556 deterministic total; ten-arm implied
    total n/a — margin-only fixture, as in #571) and player points /
    rebounds / assists / turnovers (#569 sim means vs #558/#559
    deterministic cores). No output can lock at current coverage; the lock
    function is nevertheless exercised on synthetic all-pass fixtures.
(c) Uncertainty-vs-fixed on the common set: the four #568 cells scored on
    the 300-game set (two distinct cells on the real slice by the collapse
    identity; sampled-skill distinctness proven synthetically with joined
    effects), margin RMSE/log loss per cell, paired week CIs, analytic MCSE.
(d) Live-deadline rehearsal: one concurrent-tip #540 slate (15 games)
    through the real witness/delivery machinery, per-game wall times, plus
    sampler cost timed on a loaded game and per-game simulator runtimes
    from (c); sequential concurrent-tip deadline accounting against the
    240 s origin-to-sealed batch budget (300 s origin-to-freeze window
    reported as diagnostic; the 120 s cold-daily budget is NOT measured
    here — it is a fresh-process daily job, see docs/refresh.md).
    Labelled rehearsal (machinery proof; runtime-relative tips; synthetic
    8-player controls; input construction excluded and quantified).
(e) Interval sharpness/coverage: frozen-sigma Gaussian intervals for the
    ten-arm (single frozen sigma) and direct arm (per-week checkpoint
    sigmas from #570, known at origin — not refit), coverage at 50/80/95,
    mean width, PIT summary; simulation draw intervals as contrast.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import resource
import sys
import tempfile
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from statistics import NormalDist
from typing import TYPE_CHECKING, Any

import numpy as np
from numpy.typing import NDArray

from bil.models.m12_direct_margin import (
    TEN_ARM,
    GameExample,
    example_slices,
)
from bil.models.m12_frozen_candidate import (
    SAFETY_SLICE_DEFINITION,
    SAFETY_SLICE_FLAGS,
    paired_week_bootstrap,
)
from bil.models.m12_simulation import (
    CalibrationGame,
    RotationMode,
    SimulationConfig,
    SkillMode,
    deterministic_game,
    simulate_games,
    summarize_result,
    synthetic_game_input,
)

if TYPE_CHECKING:
    from bil.models.m12_style_interactions import StyleOpportunity

VERSION = "m12-remainder-issue-615-v1"
EVIDENCE_LABEL = "retrospective_replay_development"

# --- frozen constants (predeclared before scoring; do not tune here) ----------
BOOTSTRAP_SEED = 535
BOOTSTRAP_DRAWS = 10_000
SIM_SEED = 568
SIM_DRAWS_PER_GAME = 1000  # #568/#571 production labelling
SIM_MAX_GAMES = 300  # #571 frozen stride over eligible Gold 2024-25 games
SIM_SEASON = 2024
PLAYER_SEED = 569
PLAYER_GAMES = 40  # bounded #569 slice (its production labelling)
PLAYER_DRAWS = 1000
PLAYER_PANEL_GAMES = 2460
PLAYER_EVENT_MODE = "priors"  # #569 CLI default labelling, inherited

# Other-outputs contract rule (m12-contract.md line 47).
MIN_COVERAGE_FRACTION = 0.95
MIN_RELATIVE_REDUCTION = 0.01
MAX_SAFETY_REL_INCREASE = 0.02
MIN_NONEMPTY_WEEKS = 20

INTERVAL_LEVELS: tuple[float, ...] = (0.50, 0.80, 0.95)
_NORMAL = NormalDist()

# Contract compute budgets (m12-contract.md, Compute paragraph).
COLD_DAILY_BUDGET_SECONDS = 120.0
BATCH_BUDGET_SECONDS = 240.0
ORIGIN_TO_FREEZE_SECONDS = 300.0  # T-30 origin -> T-25 freeze
PEAK_MEMORY_BUDGET_BYTES = 4 * 1024**3
REHEARSAL_SLATE_GAMES = 15  # one #540 slate unit (concurrent tips, worst case)

SkillRotation = tuple[SkillMode, RotationMode]
CELLS: tuple[SkillRotation, ...] = (
    ("fixed", "expected"),
    ("fixed", "sampled"),
    ("sampled", "expected"),
    ("sampled", "sampled"),
)
FULL_CELL: SkillRotation = ("sampled", "sampled")
ROTATION_OFF_CELL: SkillRotation = ("sampled", "expected")

FloatArray = NDArray[np.float64]


def cell_name(skill_mode: SkillMode, rotation_mode: RotationMode) -> str:
    return f"skill_{skill_mode}_rotation_{rotation_mode}"


FULL_CELL_NAME = cell_name(*FULL_CELL)
ROTATION_OFF_CELL_NAME = cell_name(*ROTATION_OFF_CELL)

PLAYER_STATS: tuple[str, ...] = ("points", "rebounds", "assists", "turnovers")
TOTAL_CANDIDATE = "simulated_total_mean"
TOTAL_CONTROL = "deterministic_556_total"
PLAYER_CANDIDATE = "player_sim_unconditional_means_minutes_matched"
PLAYER_CONTROL = "deterministic_558_559_cores"


# --- simulation cells ----------------------------------------------------------


@dataclass(frozen=True)
class CellForecast:
    """One cell's draw summary for one game on the common set."""

    game_id: str
    margin_mean: float
    win_prob_home: float
    total_mean: float
    margin_sd: float
    total_sd: float
    runtime_seconds: float
    n_failed: int
    margin_coverage: Mapping[str, bool]
    margin_widths: Mapping[str, float]
    total_coverage: Mapping[str, bool]
    total_widths: Mapping[str, float]


def _interval_block(draws: FloatArray, actual: float) -> tuple[dict[str, bool], dict[str, float]]:
    coverage: dict[str, bool] = {}
    widths: dict[str, float] = {}
    for level in INTERVAL_LEVELS:
        lo_q, hi_q = (1.0 - level) / 2.0, 1.0 - (1.0 - level) / 2.0
        lo, hi = (float(v) for v in np.quantile(draws, [lo_q, hi_q]))
        key = f"{int(level * 100)}"
        coverage[key] = bool(lo <= actual <= hi)
        widths[key] = float(hi - lo)
    return coverage, widths


def run_sim_cell(
    games: Sequence[CalibrationGame],
    *,
    skill_mode: SkillMode,
    rotation_mode: RotationMode,
    n_draws: int,
    seed: int,
    cond_sigma_by_game: Mapping[str, float | None] | None = None,
) -> list[CellForecast]:
    """Run one #568 cell over ``games`` with per-game CRN seeds.

    Per-game seeds spawn once from ``seed`` (the ``calibrate_games`` pattern),
    so every cell sees the same game seed and the same main pace/uniform
    stream; skill sampling uses the separate NB3 stream inside #568.
    """
    cond_map = cond_sigma_by_game or {}
    children = np.random.SeedSequence(int(seed)).spawn(max(1, len(games)))
    out: list[CellForecast] = []
    for idx, entry in enumerate(games):
        game_seed = int(children[idx].generate_state(1)[0]) if games else int(seed)
        cfg = SimulationConfig(
            n_draws=int(n_draws),
            seed=game_seed,
            skill_mode=skill_mode,
            rotation_mode=rotation_mode,
            rotation_cond_sigma=cond_map.get(entry.game.game_id),
        )
        result = simulate_games(entry.game, cfg)
        metrics = summarize_result(result)
        arr = result.arrays()
        margin_cov, margin_w = _interval_block(
            np.asarray(arr["margin"], dtype=np.float64), float(entry.actual_margin)
        )
        total_cov, total_w = _interval_block(
            np.asarray(arr["total"], dtype=np.float64),
            float(entry.actual_home_points + entry.actual_away_points),
        )
        out.append(
            CellForecast(
                game_id=str(entry.game.game_id),
                margin_mean=float(metrics.margin_mean),
                win_prob_home=float(metrics.win_prob_home),
                total_mean=float(metrics.total_mean),
                margin_sd=float(metrics.margin_sd),
                total_sd=float(metrics.total_sd),
                runtime_seconds=float(result.runtime_seconds),
                n_failed=int(result.n_failed),
                margin_coverage=margin_cov,
                margin_widths=margin_w,
                total_coverage=total_cov,
                total_widths=total_w,
            )
        )
    return out


def games_have_any_effects(games: Sequence[CalibrationGame]) -> bool:
    """True if any loaded game joins player effects (real slice: False)."""
    return any(bool(e.game.home_effects or e.game.away_effects) for e in games)


def run_all_cells(
    games: Sequence[CalibrationGame],
    *,
    n_draws: int,
    seed: int,
    cond_sigma_by_game: Mapping[str, float | None] | None = None,
) -> tuple[dict[str, list[CellForecast]], dict[str, Any]]:
    """Run the four #568 cells, collapsing sampled-skill by identity if legal.

    When every game has empty effects, sampled-skill draws are bit-identical
    to fixed-skill draws at the same seed (``_sample_effects`` returns the
    empty mapping and consumes nothing from the skill stream; the main
    stream is shared). The sampled-skill cells then reuse the fixed-skill
    forecasts and are labelled ``collapsed_identity`` in the provenance.
    """
    effects_present = games_have_any_effects(games)
    cells: dict[str, list[CellForecast]] = {}
    provenance: dict[str, Any] = {
        "any_effects_joined": bool(effects_present),
        "n_games": int(len(games)),
        "n_draws_per_game": int(n_draws),
        "seed": int(seed),
        "crn_design": (
            "same spawned per-game seed and shared pace/uniform main stream "
            "across cells; skill normals on the separate #568 NB3 stream"
        ),
    }
    fixed_expected = run_sim_cell(
        games,
        skill_mode="fixed",
        rotation_mode="expected",
        n_draws=n_draws,
        seed=seed,
        cond_sigma_by_game=cond_sigma_by_game,
    )
    fixed_sampled = run_sim_cell(
        games,
        skill_mode="fixed",
        rotation_mode="sampled",
        n_draws=n_draws,
        seed=seed,
        cond_sigma_by_game=cond_sigma_by_game,
    )
    cells[cell_name("fixed", "expected")] = fixed_expected
    cells[cell_name("fixed", "sampled")] = fixed_sampled
    if effects_present:
        for rotation_mode in ("expected", "sampled"):
            cells[cell_name("sampled", rotation_mode)] = run_sim_cell(
                games,
                skill_mode="sampled",
                rotation_mode=rotation_mode,
                n_draws=n_draws,
                seed=seed,
                cond_sigma_by_game=cond_sigma_by_game,
            )
        provenance["sampled_skill_cells"] = "run_with_joined_effects"
    else:
        cells[cell_name("sampled", "expected")] = list(fixed_expected)
        cells[cell_name("sampled", "sampled")] = list(fixed_sampled)
        provenance["rotation_effect_without_effects"] = (
            "inert: rotation draws enter #568 only through centred "
            "personnel deltas, which are identically 0 with no joined "
            "effects, so expected- and sampled-rotation cells also "
            "coincide on this slice (expected is cheaper: no sampler)"
        )
        provenance["sampled_skill_cells"] = (
            "collapsed_identity_to_fixed_skill: no player effects joined on "
            "the loaded games, so _sample_effects is the identity and the "
            "shared main stream makes sampled-skill draws bit-identical"
        )
    return cells, provenance


# --- ablation wiring helpers ---------------------------------------------------


def zero_scheduling_features(example: GameExample) -> GameExample:
    """The scheduling-OFF arm transform: rest/travel set to None."""
    return replace(example, rest_diff=None, travel_diff=None)


def scheduling_ablation_block(examples: Sequence[GameExample]) -> dict[str, Any]:
    """Scheduling context is absent from every frozen arm (recorded n/a).

    ``build_examples`` always sets ``rest_diff``/``travel_diff`` to None and
    ``fit_game_trained``/``predict_margin`` never read either field (the
    fitted form uses netdiff only; ``home_coef`` is fitted 0). OFF therefore
    equals ON by construction; no scheduling feature is invented here.
    """
    n_rest = sum(1 for e in examples if e.rest_diff is not None)
    n_travel = sum(1 for e in examples if e.travel_diff is not None)
    return {
        "arm": "scheduling_context_off",
        "status": "n_a_not_in_forecast_path",
        "reason": (
            "rest_diff/travel_diff are never populated by build_examples and "
            "never read by fit_game_trained/predict_margin in the frozen "
            "#570 form, so removing them is the identity; no schedule "
            "feature beyond the oriented home label exists to ablate"
        ),
        "n_examples": int(len(examples)),
        "n_rest_present": int(n_rest),
        "n_travel_present": int(n_travel),
    }


def zero_style_interaction(opp: StyleOpportunity) -> StyleOpportunity:
    """The style-OFF arm transform inside #566's own forecast path."""
    return replace(opp, interaction=0.0, interaction_tracking=0.0)


# --- generic paired week bootstrap (squared-error target) ----------------------


def paired_week_rmse_delta(
    actual: FloatArray,
    pred_a: FloatArray,
    pred_b: FloatArray,
    weeks: Sequence[int],
    *,
    draws: int = BOOTSTRAP_DRAWS,
    seed: int = BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """Monday-week paired delta-RMSE (A - B) with percentile CI (contract rule)."""
    y = np.asarray(actual, dtype=np.float64)
    pa = np.asarray(pred_a, dtype=np.float64)
    pb = np.asarray(pred_b, dtype=np.float64)
    week_list = [int(w) for w in weeks]
    n = int(len(y))
    if not (len(pa) == len(pb) == len(week_list) == n):
        raise ValueError("actual/preds/weeks must align")
    unique_weeks = sorted(set(week_list))
    nw = len(unique_weeks)

    def rmse(p: FloatArray) -> float:
        return float(np.sqrt(np.mean((y - p) ** 2))) if n else float("nan")

    point = rmse(pa) - rmse(pb)
    base: dict[str, Any] = {
        "delta_rmse": float(point) if n else None,
        "delta_rmse_ci95": None,
        "n": n,
        "n_nonempty_weeks": nw,
        "draws": int(draws),
        "seed": int(seed),
        "cluster": "monday_week",
    }
    if n < 2 or nw < 2 or int(draws) <= 0:
        return base
    week_index = {w: i for i, w in enumerate(unique_weeks)}
    cols = np.array([week_index[w] for w in week_list], dtype=int)
    sums = np.column_stack(
        [
            np.bincount(cols, weights=np.ones(n), minlength=nw),
            np.bincount(cols, weights=(y - pa) ** 2, minlength=nw),
            np.bincount(cols, weights=(y - pb) ** 2, minlength=nw),
        ]
    )
    rng = np.random.default_rng(int(seed))
    counts = rng.multinomial(nw, np.full(nw, 1.0 / nw), size=int(draws)).astype(np.float64)
    totals = counts @ sums
    with np.errstate(invalid="ignore", divide="ignore"):
        boot = np.sqrt(totals[:, 1] / totals[:, 0]) - np.sqrt(totals[:, 2] / totals[:, 0])
    base["delta_rmse_ci95"] = [float(v) for v in np.percentile(boot, [2.5, 97.5])]
    return base


# --- per-output locks (contract other-outputs rule) ----------------------------


def evaluate_output_lock(
    *,
    output: str,
    candidate: str,
    control: str,
    metric: str,
    n_paired: int,
    coverage_fraction: float | None,
    coverage_label: str,
    control_loss: float | None,
    candidate_loss: float | None,
    week_ci_upper: float | None,
    n_nonempty_weeks: int,
    safety_relative_increase: float | None,
    safety_n: int,
    safety_n_nonempty_weeks: int,
) -> dict[str, Any]:
    """One output's lock verdict under the other-outputs rule, in decision order.

    Contract decision order (m12-contract.md:49): insufficient sample or
    coverage is inconclusive first (paired coverage >= 95%, >=20 nonempty
    weeks overall *and in the safety slice*, positive control loss); with
    adequate coverage, the practical and safety thresholds apply next
    (>=1% relative reduction, no >2% relative increase on the prespecified
    safety slice) — a miss there *retains the control*; only if those pass
    is a week-CI that includes zero *inconclusive*. Independent
    reproduction is external gate 4: recorded pending, never
    self-claimed, and ``adoption_claim`` stays False even for a synthetic
    all-pass fixture's ``locked_candidate`` label here (that label means
    "passes every computable gate in this study").
    """

    def ev(value: float | None) -> float | None:
        if value is None:
            return None
        converted = float(value)
        return converted if math.isfinite(converted) else None

    cov_v, ctrl_v, cand_v = ev(coverage_fraction), ev(control_loss), ev(candidate_loss)
    ci_v, safety_v = ev(week_ci_upper), ev(safety_relative_increase)
    rel = ((ctrl_v - cand_v) / ctrl_v) if (ctrl_v and cand_v is not None) else None
    cov_ok = bool(cov_v is not None and cov_v >= MIN_COVERAGE_FRACTION)
    weeks_ok = bool(int(n_nonempty_weeks) >= MIN_NONEMPTY_WEEKS)
    safety_weeks_ok = bool(int(safety_n_nonempty_weeks) >= MIN_NONEMPTY_WEEKS)
    positive_ok = bool(ctrl_v is not None and ctrl_v > 0.0)
    rel_ok = bool(rel is not None and rel >= MIN_RELATIVE_REDUCTION)
    ci_ok = bool(ci_v is not None and ci_v < 0.0)
    safety_ok = bool(
        safety_v is not None and int(safety_n) > 0 and safety_v <= MAX_SAFETY_REL_INCREASE
    )
    passes = bool(
        cov_ok and weeks_ok and safety_weeks_ok and positive_ok and rel_ok and ci_ok and safety_ok
    )
    if passes:
        reason = "passes_all_computable_gates"
        verdict = "locked_candidate"
    elif not cov_ok:
        reason = "insufficient_coverage"
        verdict = "no_lock_insufficient_evidence"
    elif not weeks_ok:
        reason = "insufficient_nonempty_weeks"
        verdict = "no_lock_insufficient_evidence"
    elif not safety_weeks_ok:
        reason = "insufficient_safety_slice_nonempty_weeks"
        verdict = "no_lock_insufficient_evidence"
    elif not positive_ok:
        reason = "no_positive_control_loss"
        verdict = "no_lock_insufficient_evidence"
    elif not rel_ok:
        reason = "missed_relative_reduction_threshold_retains_control"
        verdict = "no_lock_retains_control"
    elif not safety_ok:
        # Safety threshold is evaluated before the superiority interval
        # (contract decision order): a miss retains the control even when
        # the week interval also includes zero.
        reason = "missed_safety_slice_threshold_retains_control"
        verdict = "no_lock_retains_control"
    else:
        reason = "inconclusive_week_interval_includes_zero"
        verdict = "no_lock_insufficient_evidence"
    return {
        "output": output,
        "candidate": candidate,
        "control": control,
        "primary_metric": metric,
        "verdict": verdict,
        "decision_reason": reason,
        "passes_all_computable_gates": passes,
        "lock_claim": bool(passes),
        "adoption_claim": False,
        "reproduction_status": "pending_external_reproduction",
        "gates": {
            "coverage_ge_95pct": cov_ok,
            "at_least_20_nonempty_weeks": weeks_ok,
            "safety_slice_at_least_20_nonempty_weeks": safety_weeks_ok,
            "positive_control_loss": positive_ok,
            "relative_reduction_ge_1pct": rel_ok,
            "week_ci_upper_lt_0": ci_ok,
            "safety_slice_no_gt2pct_increase": safety_ok,
        },
        "n_paired": int(n_paired),
        "paired_coverage_fraction": coverage_fraction,
        "paired_coverage_label": coverage_label,
        "min_coverage_fraction": MIN_COVERAGE_FRACTION,
        "candidate_loss": candidate_loss,
        "control_loss": control_loss,
        "relative_reduction": rel,
        "min_relative_reduction": MIN_RELATIVE_REDUCTION,
        "week_ci_upper": week_ci_upper,
        "n_nonempty_weeks": int(n_nonempty_weeks),
        "safety_relative_increase": safety_relative_increase,
        "safety_n": int(safety_n),
        "safety_n_nonempty_weeks": int(safety_n_nonempty_weeks),
        "safety_slice_definition": SAFETY_SLICE_DEFINITION,
        "max_safety_slice_rel_increase": MAX_SAFETY_REL_INCREASE,
    }


def _rmse(actual: FloatArray, pred: FloatArray) -> float:
    return float(np.sqrt(np.mean((actual - pred) ** 2))) if len(actual) else float("nan")


def score_total_lock(
    *,
    actual_total: FloatArray,
    sim_total: FloatArray,
    det_total: FloatArray,
    weeks: Sequence[int],
    safety_mask: NDArray[np.bool_],
    expected_schedule_games: int,
    draws: int = BOOTSTRAP_DRAWS,
    seed: int = BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """Total-points lock assessment: simulated total vs #556 deterministic."""
    y = np.asarray(actual_total, dtype=np.float64)
    sim = np.asarray(sim_total, dtype=np.float64)
    det = np.asarray(det_total, dtype=np.float64)
    if not (len(y) == len(sim) == len(det) == len(weeks) == len(safety_mask)):
        raise ValueError("total-lock arrays must align")
    mask = np.asarray(safety_mask, dtype=bool)
    boot = paired_week_rmse_delta(y, sim, det, weeks, draws=int(draws), seed=int(seed))
    ci = boot.get("delta_rmse_ci95")
    safety_rel: float | None = None
    if int(np.count_nonzero(mask)) > 0:
        det_s = _rmse(y[mask], det[mask])
        if det_s > 0:
            safety_rel = (_rmse(y[mask], sim[mask]) - det_s) / det_s
    lock = evaluate_output_lock(
        output="total_points",
        candidate=TOTAL_CANDIDATE,
        control=TOTAL_CONTROL,
        metric="total_rmse",
        n_paired=int(len(y)),
        coverage_fraction=(len(y) / expected_schedule_games) if expected_schedule_games else None,
        coverage_label=(
            f"paired common-set games / eval-season schedule ({expected_schedule_games})"
        ),
        control_loss=_rmse(y, det) if len(y) else None,
        candidate_loss=_rmse(y, sim) if len(y) else None,
        week_ci_upper=float(ci[1]) if isinstance(ci, list) else None,
        n_nonempty_weeks=int(boot["n_nonempty_weeks"]),
        safety_relative_increase=safety_rel,
        safety_n=int(np.count_nonzero(mask)),
        safety_n_nonempty_weeks=int(
            len({int(w) for w, keep in zip(weeks, mask, strict=True) if bool(keep)})
        ),
    )
    return {
        "candidate_rmse": lock["candidate_loss"],
        "control_rmse": lock["control_loss"],
        "candidate_mae": float(np.mean(np.abs(y - sim))) if len(y) else None,
        "control_mae": float(np.mean(np.abs(y - det))) if len(y) else None,
        "week_delta_rmse_sim_minus_det": boot,
        "ten_arm_implied": {
            "status": "n_a",
            "reason": (
                "the #536 fixture stores margin forecasts only (no home/away "
                "score split), so no ten-arm implied total is derivable"
            ),
            "n": 0,
        },
        "lock": lock,
    }


# --- interval sharpness / coverage / PIT ---------------------------------------


def _z_for_level(level: float) -> float:
    return float(_NORMAL.inv_cdf(0.5 + float(level) / 2.0))


def gaussian_interval_block(
    actual: FloatArray,
    pred: FloatArray,
    sigma: FloatArray | float,
    *,
    levels: Sequence[float] = INTERVAL_LEVELS,
) -> dict[str, Any]:
    """Coverage and mean width of frozen-sigma Gaussian intervals (not refit)."""
    y = np.asarray(actual, dtype=np.float64)
    p = np.asarray(pred, dtype=np.float64)
    sig = np.broadcast_to(np.asarray(sigma, dtype=np.float64), p.shape).astype(np.float64)
    if len(y) != len(p) or len(y) == 0:
        raise ValueError("gaussian interval arrays must align and be nonempty")
    if not np.all(np.isfinite(sig)) or not np.all(sig > 0):
        raise ValueError("sigma must be positive and finite")
    out: dict[str, Any] = {"n": int(len(y)), "levels": {}}
    for level in levels:
        half = _z_for_level(float(level)) * sig
        covered = (y >= p - half) & (y <= p + half)
        out["levels"][str(int(float(level) * 100))] = {
            "level": float(level),
            "coverage": float(np.mean(covered)),
            "n_covered": int(np.count_nonzero(covered)),
            "mean_width": float(np.mean(2.0 * half)),
            "z": _z_for_level(float(level)),
        }
    return out


def gaussian_pit(actual: FloatArray, pred: FloatArray, sigma: FloatArray | float) -> FloatArray:
    """PIT values Phi((actual - pred)/sigma) for frozen-sigma forecasts."""
    y = np.asarray(actual, dtype=np.float64)
    p = np.asarray(pred, dtype=np.float64)
    sig = np.broadcast_to(np.asarray(sigma, dtype=np.float64), p.shape).astype(np.float64)
    if len(y) != len(p) or len(y) == 0:
        raise ValueError("pit arrays must align and be nonempty")
    z = (y - p) / sig
    return np.array([float(_NORMAL.cdf(float(v))) for v in z], dtype=np.float64)


def pit_summary(values: FloatArray) -> dict[str, Any]:
    """Mean/SD/KS/decile histogram of PIT values (uniform if calibrated)."""
    v = np.asarray(values, dtype=np.float64)
    if len(v) == 0 or not np.all((v >= 0.0) & (v <= 1.0)):
        raise ValueError("pit values must be nonempty and in [0, 1]")
    srt = np.sort(v)
    n = int(len(srt))
    ecdf_hi = np.arange(1, n + 1) / n
    ecdf_lo = np.arange(0, n) / n
    ks = float(max(np.max(np.abs(ecdf_hi - srt)), np.max(np.abs(srt - ecdf_lo))))
    hist, _ = np.histogram(v, bins=np.linspace(0.0, 1.0, 11))
    return {
        "n": n,
        "mean": float(np.mean(v)),
        "sd": float(np.std(v, ddof=1)) if n > 1 else 0.0,
        "ks_vs_uniform": ks,
        "decile_counts": [int(c) for c in hist],
        "expected_per_decile": n / 10.0,
    }


def draw_interval_block(
    forecasts: Sequence[CellForecast], *, actual_margin: FloatArray
) -> dict[str, Any]:
    """Coverage/width of simulation draw intervals for margin."""
    if len(forecasts) != len(actual_margin) or not forecasts:
        raise ValueError("draw interval arrays must align and be nonempty")
    out: dict[str, Any] = {"n": int(len(forecasts)), "margin": {}}
    for level in INTERVAL_LEVELS:
        key = str(int(level * 100))
        covered = [bool(f.margin_coverage[key]) for f in forecasts]
        widths = [float(f.margin_widths[key]) for f in forecasts]
        out["margin"][key] = {
            "level": float(level),
            "coverage": float(np.mean(covered)),
            "mean_width": float(np.mean(widths)),
        }
    return out


# --- deadline accounting --------------------------------------------------------


def deadline_accounting(
    per_game_seconds: Sequence[float],
    *,
    window_seconds: float = ORIGIN_TO_FREEZE_SECONDS,
    batch_budget_seconds: float = BATCH_BUDGET_SECONDS,
    cold_budget_seconds: float = COLD_DAILY_BUDGET_SECONDS,
) -> dict[str, Any]:
    """Sequential concurrent-tip deadline model.

    All games share one origin (worst case per the contract: measure under
    concurrent tips); games are sealed one at a time in list order, each
    taking its measured chain time. The primary missed-deadline count uses
    the contract's 240 s early-origin-to-sealed-batch budget (which leaves
    60 s slack inside the 300 s T-30 → T-25 origin-to-freeze window); the
    300 s count is reported as a diagnostic. The 120 s cold-daily budget
    is a *fresh-process daily job* (load/resolve/fit/publish,
    ``docs/refresh.md``) and is **not measured** by this accounting — it is
    recorded as ``"not_measured"``, never inferred from the seal total.
    """
    times = [float(t) for t in per_game_seconds]
    if any((not math.isfinite(t)) or t < 0 for t in times):
        raise ValueError("per-game times must be finite and nonnegative")
    cumulative: list[float] = []
    running = 0.0
    for t in times:
        running += t
        cumulative.append(running)
    missed_batch = int(sum(1 for c in cumulative if c > float(batch_budget_seconds)))
    missed_window = int(sum(1 for c in cumulative if c > float(window_seconds)))
    total = float(running)
    return {
        "model": (
            "sequential sealing under concurrent tips (shared origin); "
            "miss when cumulative seal time > 240 s batch budget "
            "(60 s slack retained inside the 300 s origin-to-freeze window)"
        ),
        "n_games": int(len(times)),
        "per_game_seconds": times,
        "cumulative_seconds": cumulative,
        "window_seconds": float(window_seconds),
        "missed_deadlines": missed_batch,
        "missed_deadlines_vs_batch_budget_240s": missed_batch,
        "missed_deadlines_vs_origin_to_freeze_window_300s_diagnostic": missed_window,
        "batch_total_seconds": total,
        "batch_budget_seconds": float(batch_budget_seconds),
        "within_batch_budget": bool(total <= float(batch_budget_seconds)),
        "cold_daily_budget": "not_measured",
        "cold_daily_budget_seconds": float(cold_budget_seconds),
        "cold_daily_note": (
            "the 120 s cold-daily budget covers a fresh-process daily job "
            "(load/resolve/fit/publish per docs/refresh.md); it is not "
            "measured by this seal-chain accounting and is never inferred "
            "from the batch total"
        ),
        "mean_per_game_seconds": float(np.mean(times)) if times else None,
        "max_per_game_seconds": float(np.max(times)) if times else None,
    }


# --- cell scoring on the common set ---------------------------------------------


def _logloss_arr(home_win: NDArray[np.bool_], prob: FloatArray) -> float:
    p = np.clip(np.asarray(prob, dtype=np.float64), 1e-15, 1.0 - 1e-15)
    y = np.asarray(home_win, dtype=np.float64)
    return (
        float(np.mean(-(y * np.log(p) + (1.0 - y) * np.log(1.0 - p)))) if len(y) else float("nan")
    )


def score_cells_block(
    *,
    margin: FloatArray,
    home_win: NDArray[np.bool_],
    weeks: Sequence[int],
    safety_mask: NDArray[np.bool_],
    expected_games: int,
    cell_preds: Mapping[str, FloatArray],
    cell_probs: Mapping[str, FloatArray],
    cell_totals: Mapping[str, FloatArray | None],
    actual_total: FloatArray | None,
    ten_pred: FloatArray,
    ten_prob: FloatArray,
    cell_mcse: Mapping[str, float | None],
    cell_runtimes: Mapping[str, Sequence[float]],
    draws: int = BOOTSTRAP_DRAWS,
    seed: int = BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """Per-cell margin scoring plus paired week contrasts vs full and ten-arm."""
    n = int(len(margin))
    if n == 0 or expected_games <= 0:
        raise ValueError("common set empty or expected_games nonpositive")
    full_pred = np.asarray(cell_preds[FULL_CELL_NAME], dtype=np.float64)
    full_prob = np.asarray(cell_probs[FULL_CELL_NAME], dtype=np.float64)
    ten_rmse = _rmse(margin, np.asarray(ten_pred, dtype=np.float64))
    safety_n = int(np.count_nonzero(safety_mask))
    ten_safety = _rmse(margin[safety_mask], np.asarray(ten_pred, dtype=np.float64)[safety_mask])
    cells_out: dict[str, Any] = {}
    for name in sorted(cell_preds):
        pred = np.asarray(cell_preds[name], dtype=np.float64)
        prob = np.asarray(cell_probs[name], dtype=np.float64)
        rmse = _rmse(margin, pred)
        row: dict[str, Any] = {
            "margin_rmse": rmse,
            "margin_mae": float(np.mean(np.abs(margin - pred))),
            "bias_pred_minus_actual": float(np.mean(pred - margin)),
            "win_log_loss": _logloss_arr(home_win, prob),
            "mcse_win_prob_analytic_mean": cell_mcse.get(name),
            "runtime_seconds_mean_per_game": (
                float(np.mean(cell_runtimes[name])) if cell_runtimes.get(name) else None
            ),
            "runtime_seconds_total": (
                float(np.sum(cell_runtimes[name])) if cell_runtimes.get(name) else None
            ),
            "n_failed_draws_total": None,
        }
        if actual_total is not None and cell_totals.get(name) is not None:
            tot = np.asarray(cell_totals[name], dtype=np.float64)
            row["total_rmse"] = _rmse(actual_total, tot)
            row["total_mae"] = float(np.mean(np.abs(actual_total - tot)))
        safety_rel: float | None = None
        if safety_n and ten_safety and math.isfinite(ten_safety) and ten_safety > 0:
            cand_s = _rmse(margin[safety_mask], pred[safety_mask])
            safety_rel = (cand_s - ten_safety) / ten_safety
        row["safety_slice_relative_increase_vs_ten_arm"] = safety_rel
        row["safety_slice_n"] = safety_n
        if name == FULL_CELL_NAME:
            row["contrast_vs_full"] = {"role": "full_stack_reference_cell"}
            row["contrast_vs_ten_arm_week"] = paired_week_bootstrap(
                margin,
                home_win,
                pred,
                prob,
                np.asarray(ten_pred, dtype=np.float64),
                np.asarray(ten_prob, dtype=np.float64),
                weeks,
                draws=int(draws),
                seed=int(seed),
            )
        else:
            row["contrast_vs_full_week"] = paired_week_bootstrap(
                margin,
                home_win,
                pred,
                prob,
                full_pred,
                full_prob,
                weeks,
                draws=int(draws),
                seed=int(seed),
            )
            row["contrast_vs_ten_arm_week"] = paired_week_bootstrap(
                margin,
                home_win,
                pred,
                prob,
                np.asarray(ten_pred, dtype=np.float64),
                np.asarray(ten_prob, dtype=np.float64),
                weeks,
                draws=int(draws),
                seed=int(seed),
            )
        cells_out[name] = row
    return {
        "n_games": n,
        "coverage_fraction": n / float(expected_games),
        "expected_games": int(expected_games),
        "n_nonempty_weeks": int(len(set(int(w) for w in weeks))),
        "ten_arm_margin_rmse": ten_rmse,
        "full_cell": FULL_CELL_NAME,
        "cells": cells_out,
        "note": (
            "deltas are cell minus comparator (negative favours the cell); "
            "rotation-off contrast vs full is the (a) ablation; sampled-skill "
            "cells may be collapsed identities (see provenance)"
        ),
    }


# --- real-data runner (lazy heavy imports inside; core stays FS-free) ------------


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
        return digest.hexdigest()


def _peak_rss_bytes() -> int | None:
    try:
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    except (ValueError, OSError):
        return None
    return int(peak if sys.platform == "darwin" else peak * 1024)


def _game_id_int(value: str) -> int | None:
    """Normalise a game id ("0022400123" or 22400123) to int when numeric."""
    try:
        return int(str(value))
    except ValueError:
        return None


def safety_game_ids(examples: Sequence[GameExample]) -> set[int]:
    """Eval-season game ids on the prespecified safety slice (ints)."""
    return {
        int(e.game_id)
        for e in examples
        if any(bool(example_slices(e)[name]) for name in SAFETY_SLICE_FLAGS)
    }


def _safety_mask(examples: Sequence[GameExample]) -> NDArray[np.bool_]:
    return np.array(
        [any(bool(example_slices(e)[name]) for name in SAFETY_SLICE_FLAGS) for e in examples],
        dtype=bool,
    )


def _style_coupling_scan() -> dict[str, Any]:
    """Source-scan evidence that no frozen-stack arm consumes #566 (runner-side)."""
    import bil.models.m12_direct_margin as direct_mod
    import bil.models.m12_frozen_candidate as frozen_mod
    import bil.models.m12_player_sim as player_mod
    import bil.models.m12_simulation as sim_mod

    scanned: dict[str, bool] = {}
    for name, mod in (
        ("m12_frozen_candidate", frozen_mod),
        ("m12_direct_margin", direct_mod),
        ("m12_simulation", sim_mod),
        ("m12_player_sim", player_mod),
    ):
        source = Path(str(mod.__file__)).read_text(encoding="utf-8")
        scanned[name] = "m12_style_interactions" in source or "style_interaction" in source
    return {
        "arm": "style_interactions_off",
        "status": "n_a_not_coupled_to_common_set_arms",
        "reason": (
            "no module in the frozen candidate stack imports or consumes "
            "#566 style interactions, so there is no style term in any "
            "common-set margin/total/player forecast to remove; zeroing "
            "the interaction inside #566's own path reproduces its "
            "main-effects control exactly (tested synthetically)"
        ),
        "module_source_mentions_style_interactions": scanned,
    }


def _player_lock_block(
    data_root: Path,
    *,
    expected_games: int,
    safety_ids: set[int],
    player_games: int,
    player_draws: int,
) -> dict[str, Any]:
    """Bounded #569 rerun scored into per-output lock verdicts (sub-study (b))."""
    from bil.models.m12_player_sim import (
        CalibrationRow569,
        PlayerSimConfig,
        _load_real_slates,
        score_calibration,
        simulate_player_games,
        summarize_draws,
    )

    started = time.perf_counter()
    slates, real_info = _load_real_slates(
        data_root,
        max_games=int(player_games),
        panel_games=PLAYER_PANEL_GAMES,
        event_mode=PLAYER_EVENT_MODE,  # type: ignore[arg-type]
    )
    rows: list[CalibrationRow569] = []
    children = np.random.SeedSequence(PLAYER_SEED).spawn(max(1, len(slates)))
    for idx, slate in enumerate(slates):
        game_seed = int(children[idx].generate_state(1)[0]) if slates else PLAYER_SEED
        cfg = PlayerSimConfig(n_draws=int(player_draws), seed=game_seed)
        result = simulate_player_games(slate.game, slate.attrib, cfg)
        summaries = summarize_draws(result.draws, slate.attrib.pools())
        summary_by_key = {(s.side, s.player_id): s for s in summaries}
        for (side, pid), actual in slate.actuals.items():
            summary = summary_by_key[(side, pid)]
            expected_minutes = float(slate.expected_minutes.get((side, pid), 0.0))
            scale = (
                expected_minutes / summary.mean_minutes_regulation
                if summary.mean_minutes_regulation > 0
                else 0.0
            )
            sim_mean = {
                stat: summary.unconditional_means[stat] * scale
                for stat in summary.unconditional_means
            }
            sim_var: dict[str, float] = {}
            for stat in sim_mean:
                values = np.array(
                    [d.line(side, pid).stat(stat) for d in result.draws], dtype=np.float64
                )
                sim_var[stat] = float(np.var(values, ddof=1)) if len(values) > 1 else 0.0
            quantiles = summary.unconditional_quantiles
            rows.append(
                CalibrationRow569(
                    game_id=slate.game.game_id,
                    team_id=slate.team_ids[side],
                    side=side,
                    player_id=pid,
                    role=slate.roles.get((side, pid), "bench_proxy"),
                    expected_minutes=expected_minutes,
                    game_date=slate.game_date,
                    actual=dict(actual),
                    sim_mean=sim_mean,
                    det_mean=dict(slate.det_means[(side, pid)]),
                    sim_variance=sim_var,
                    sim_q10={s: quantiles[s]["q10"] for s in sim_mean},
                    sim_q90={s: quantiles[s]["q90"] for s in sim_mean},
                    sim_q25={s: quantiles[s]["q25"] for s in sim_mean},
                    sim_q75={s: quantiles[s]["q75"] for s in sim_mean},
                )
            )
    scores = score_calibration(rows)
    safety_rows = [
        r for r in rows if (gid := _game_id_int(r.game_id)) is not None and gid in safety_ids
    ]
    safety_scores = score_calibration(safety_rows) if safety_rows else None
    coverage_upper = (len(slates) / expected_games) if expected_games else None
    outputs: dict[str, Any] = {}
    for stat in PLAYER_STATS:
        cell = scores.get("overall", {}).get(stat, {})
        paired = cell.get("paired_week_delta_mae") or {}
        ci = paired.get("ci95_week")
        safety_rel: float | None = None
        safety_n = 0
        if safety_scores is not None:
            scell = safety_scores.get("overall", {}).get(stat, {})
            safety_n = int(scell.get("n", 0) or 0)
            mae_sim_s, mae_det_s = scell.get("mae_sim"), scell.get("mae_det")
            if safety_n and mae_det_s and float(mae_det_s) > 0 and mae_sim_s is not None:
                safety_rel = (float(mae_sim_s) - float(mae_det_s)) / float(mae_det_s)
        lock = evaluate_output_lock(
            output=f"player_{stat}",
            candidate=PLAYER_CANDIDATE,
            control=PLAYER_CONTROL,
            metric="player_mae",
            n_paired=int(cell.get("n", 0) or 0),
            coverage_fraction=coverage_upper,
            coverage_label=(
                "approximate game-level coverage: games with player sims / "
                f"eval-season schedule ({expected_games}); player rows per "
                "game vary, so this fraction is an approximate bound on "
                "player-row coverage, not the exact fraction — the exact "
                "denominator requires the #557 slate census. Even read as "
                "an upper-bound-style estimate it sits far below the 95% "
                "gate, so the coverage conclusion is unaffected"
            ),
            control_loss=cell.get("mae_det"),
            candidate_loss=cell.get("mae_sim"),
            week_ci_upper=float(ci[1]) if isinstance(ci, list) else None,
            n_nonempty_weeks=int(paired.get("n_weeks", 0) or 0),
            safety_relative_increase=safety_rel,
            safety_n=safety_n,
            safety_n_nonempty_weeks=len(
                {
                    r.game_date.toordinal() - r.game_date.weekday()
                    for r in safety_rows
                    if r.actual.get(stat) is not None
                }
            ),
        )
        outputs[stat] = {
            "n_rows_scored": int(cell.get("n", 0) or 0),
            "mae_sim": cell.get("mae_sim"),
            "mae_det": cell.get("mae_det"),
            "relative_reduction_mae_published_by_569_scoring": cell.get("relative_reduction_mae"),
            "paired_week_delta_mae": paired,
            "safety_slice_n": safety_n,
            "safety_slice_relative_increase": safety_rel,
            "lock": lock,
        }
    return {
        "status": "scored",
        "n_slates": int(len(slates)),
        "n_calibration_rows": int(len(rows)),
        "safety_rows": int(len(safety_rows)),
        "coverage_game_level_approximate_bound": coverage_upper,
        "real_load_info_keys": sorted(real_info) if isinstance(real_info, Mapping) else [],
        "deterministic_source": real_info.get("deterministic_source")
        if isinstance(real_info, Mapping)
        else None,
        "outputs": outputs,
        "runtime_seconds": float(time.perf_counter() - started),
        "note": (
            "bounded #569 labelling (priors events, PLAYER_GAMES slates, "
            "PLAYER_DRAWS draws, seed 569 spawning as in #569 run_evidence); "
            "sim means minutes-matched exactly as in #569 scoring"
        ),
    }


def _rehearsal_block(
    *,
    sim_cell_runtimes: Sequence[float] | None,
    sampler_game: Any | None,
    sampler_cond_sigma: float | None,
    sim_draws: int,
    sim_loader_seconds: float | None = None,
    sim_loader_games: int | None = None,
) -> dict[str, Any]:
    """One concurrent-tip #540 slate through the witness machinery (sub-study (d))."""
    from bil.evaluation import m12_rehearsal as reh
    from bil.evaluation.m12_delivery import Evidence, counts, input_pin, make_bundle, read_delivery
    from bil.evaluation.m12_witness import initialize, submit
    from bil.models.m12_rotations import SamplerConfig, sample_rotations

    started = time.perf_counter()
    tmp_root = Path(tempfile.mkdtemp(prefix="bil615-rehearsal-")) / "witness"
    public = initialize(tmp_root)
    start = datetime.now(UTC) + timedelta(seconds=2)
    plan = reh.slate(start)
    denominator = submit(tmp_root, "denominator", plan.payload())
    time.sleep(max(0.0, (start - datetime.now(UTC)).total_seconds()))
    per_game: list[float] = []
    deliveries: dict[str, list[bytes]] = {}
    for game in plan.games:
        t0 = time.perf_counter()
        snapshot, projection = reh.controls_for(game)
        fixture = reh.candidate(projection)
        projection = replace(projection, generated_at=datetime.now(UTC))
        payload = make_bundle(plan, denominator, game, snapshot, projection, fixture)
        deliveries[game.game_id] = [submit(tmp_root, game.game_id, payload)]
        per_game.append(float(time.perf_counter() - t0))
    evidence = {
        game.game_id: Evidence(
            game,
            input_pin(game, *reh.controls_for(game)),
            game.scheduled_tip + timedelta(minutes=7),
        )
        for game in plan.games
    }
    verified = read_delivery(public, plan, denominator, deliveries, evidence)
    machinery_counts = counts(verified)
    admitted = int(machinery_counts.get("admitted", 0))

    sampler_block: dict[str, Any] = {"status": "not_measured"}
    source_game = sampler_game
    if source_game is not None:
        sampler_times: dict[str, float] = {}
        for label, rotation in (
            ("home", source_game.home_rotation),
            ("away", source_game.away_rotation),
        ):
            if rotation is None:
                continue
            t0 = time.perf_counter()
            sample_rotations(
                rotation,
                SamplerConfig(
                    n_draws=int(sim_draws),
                    seed=SIM_SEED,
                    cond_sigma=sampler_cond_sigma,
                    ot_probability=0.06,
                    fixed_ot_periods=0,
                    store_lineups=False,
                ),
            )
            sampler_times[label] = float(time.perf_counter() - t0)
        sampler_block = {
            "status": "measured",
            "n_draws_per_team": int(sim_draws),
            "seconds_by_side": sampler_times,
            "seconds_per_game_both_teams": float(sum(sampler_times.values())),
            "note": "#567 sample_rotations at production draws on one loaded game",
        }

    chain: list[float] = []
    sim_times = list(sim_cell_runtimes) if sim_cell_runtimes else []
    for i, t_mach in enumerate(per_game):
        t_sim = float(sim_times[i]) if i < len(sim_times) else 0.0
        chain.append(float(t_mach) + t_sim)
    accounting = deadline_accounting(chain)
    loader_per_game = (
        float(sim_loader_seconds) / int(sim_loader_games)
        if sim_loader_seconds is not None and sim_loader_games
        else None
    )
    accounting["chain_definition"] = (
        "per-game #540 controls+bundle+seal time plus the simulator runtime "
        "for the same ordinal common-set game (0.0 labelled when no sim "
        "runtime is paired). Caveats: the #540 controls are synthetic "
        "8-player fixtures (m12_rehearsal.controls_for), not real ten-arm "
        "or #556 controls; input construction (sim loader) is excluded "
        "from the chain and quantified separately below"
    )
    accounting["input_construction_excluded"] = {
        "sim_loader_seconds_measured_this_run": sim_loader_seconds,
        "sim_loader_games": sim_loader_games,
        "amortised_seconds_per_game": loader_per_game,
        "note": (
            "the only cold cost measured in this run is the #568 "
            "walk-forward loader above; it exceeds the 120 s cold-daily "
            "budget on its own. The 120 s cold-daily budget (fresh-process "
            "daily job: load/resolve/fit/publish) remains not_measured"
        ),
    }
    accounting["sim_runtimes_paired"] = int(min(len(per_game), len(sim_times)))
    peak = _peak_rss_bytes()
    return {
        "label": "rehearsal_machinery_proof_runtime_relative_tips",
        "n_games": int(len(plan.games)),
        "machinery_counts": machinery_counts,
        "machinery_admitted": admitted,
        "machinery_missed_deadlines": int(len(plan.games) - admitted),
        "per_game_machinery_seconds": per_game,
        "sampler": sampler_block,
        "deadline_accounting": accounting,
        "peak_rss_bytes_process_cumulative": peak,
        "peak_memory_budget_bytes": PEAK_MEMORY_BUDGET_BYTES,
        "within_peak_memory_budget": bool(peak is not None and peak <= PEAK_MEMORY_BUDGET_BYTES),
        "budgets": {
            "cold_daily_seconds": COLD_DAILY_BUDGET_SECONDS,
            "cold_daily_status": "not_measured",
            "origin_to_sealed_batch_seconds": BATCH_BUDGET_SECONDS,
            "origin_to_freeze_window_seconds": ORIGIN_TO_FREEZE_SECONDS,
            "source": "docs/research/m12-contract.md Compute paragraph",
        },
        "cold_daily_note": (
            "120 s cold-daily budget is a fresh-process daily job "
            "(load/resolve/fit/publish, docs/refresh.md) and is not "
            "measured here; the measured #568 sim loader alone exceeds "
            "120 s (see deadline_accounting.input_construction_excluded)"
        ),
        "evidence_reconstruction_note": (
            "grader-side Evidence pins are reconstructed with a second "
            "controls_for call per game (as in #540 rehearse), outside the "
            "measured per-game chain; actual tip simulated at tip+7min"
        ),
        "runtime_seconds_block": float(time.perf_counter() - started),
    }


def run_evidence(
    *,
    data_root: Path,
    ratings_csv: Path,
    pace_csv: Path | None,
    reference_fixture: Path,
    substudies: Sequence[str],
    max_sim_games: int = SIM_MAX_GAMES,
    sim_draws: int = SIM_DRAWS_PER_GAME,
    bootstrap_draws: int = BOOTSTRAP_DRAWS,
    player_games: int = PLAYER_GAMES,
    player_draws: int = PLAYER_DRAWS,
) -> dict[str, Any]:
    """Real retrospective run of the selected #615 sub-studies."""
    from bil.models.m12_direct_margin import (
        DIRECT_GAME,
        build_examples,
        load_pace_csv,
        load_ratings_csv,
        load_reference_preds,
        score_fold,
    )
    from bil.models.m12_simulation import load_real_calibration_games

    wanted = set(substudies)
    need_common = bool(wanted & {"ablations", "locks", "uncertainty", "intervals"})
    started = time.perf_counter()
    block_runtimes: dict[str, float] = {}
    substudy_blocks: dict[str, Any] = {}

    direct_examples: list[GameExample] = []
    eval_examples: list[GameExample] = []
    score: Any = None
    ref_data: dict[str, Any] = {}
    cells: dict[str, list[CellForecast]] = {}
    cell_provenance: dict[str, Any] = {}
    aligned_games: list[CalibrationGame] = []
    common_examples: list[GameExample] = []
    panel_cond_sigma: float | None = None

    if need_common:
        t0 = time.perf_counter()
        ratings = load_ratings_csv(ratings_csv)
        pace_by_game = load_pace_csv(pace_csv) if pace_csv is not None else {}
        ref_data = load_reference_preds(reference_fixture)
        regular_ref: dict[int, dict[int, Any]] = ref_data["regular_by_season"]
        reference_ids: set[int] = set()
        for table in regular_ref.values():
            reference_ids.update(int(k) for k in table)
        direct_examples, _build_counts = build_examples(
            data_root, ratings, pace_by_game, reference_ids
        )
        margin_by_game: dict[int, float] = ref_data["margin_by_game"]
        for e in direct_examples:
            if abs(float(margin_by_game[e.game_id]) - float(e.margin)) > 1e-9:
                raise ValueError(f"margin mismatch for game {e.game_id} vs fixture")
        eval_examples = [e for e in direct_examples if e.season == SIM_SEASON]
        pool_examples = [e for e in direct_examples if e.season <= SIM_SEASON]
        score = score_fold(
            eval_examples,
            pool_examples,
            regular_ref[SIM_SEASON],
            draws=int(bootstrap_draws),
        )
        block_runtimes["direct_load_and_score"] = float(time.perf_counter() - t0)

        t0 = time.perf_counter()
        games, load_info, per_game_configs = load_real_calibration_games(
            data_root,
            max_games=int(max_sim_games),
            panel_games=2460,
            event_mode="walk_forward",
            season=SIM_SEASON,
            prior_season=SIM_SEASON - 1,
        )
        block_runtimes["sim_load"] = float(time.perf_counter() - t0)
        if not games:
            raise ValueError("simulation loader produced no eligible games")
        cond_by_game = {str(gid): cfg.rotation_cond_sigma for gid, cfg in per_game_configs.items()}
        panel_cond_sigma = next(
            (
                cfg.rotation_cond_sigma
                for cfg in per_game_configs.values()
                if cfg.rotation_cond_sigma is not None
            ),
            None,
        )
        t0 = time.perf_counter()
        cells, cell_provenance = run_all_cells(
            games,
            n_draws=int(sim_draws),
            seed=SIM_SEED,
            cond_sigma_by_game=cond_by_game,
        )
        block_runtimes["sim_cells"] = float(time.perf_counter() - t0)
        cell_provenance["load_info_subset"] = {
            key: load_info.get(key)
            for key in (
                "eligible_games",
                "selected_games",
                "load_seconds",
                "sampled_rotation_games",
            )
        }

        # Fail-closed common-set alignment in direct-example order.
        sim_by_id: dict[int, CalibrationGame] = {}
        for entry in games:
            gid = int(str(entry.game.game_id))
            if gid in sim_by_id:
                raise ValueError(f"duplicate simulated game key {gid}")
            sim_by_id[gid] = entry
        example_by_id = {int(e.game_id): e for e in direct_examples}
        for gid, entry in sim_by_id.items():
            direct_ex = example_by_id.get(gid)
            if (
                direct_ex is not None
                and abs(float(entry.actual_margin) - float(direct_ex.margin)) > 1e-9
            ):
                raise ValueError(f"actual margin mismatch for game {gid}")
        common_ids = [int(e.game_id) for e in score.examples if int(e.game_id) in sim_by_id]
        if not common_ids:
            raise ValueError("empty common set between direct fold and simulation slice")
        common_set = set(common_ids)
        common_examples = [e for e in score.examples if int(e.game_id) in common_set]
        aligned_games = [sim_by_id[gid] for gid in common_ids]

    expected_games = int(len(eval_examples)) if eval_examples else int(max_sim_games)
    safety_mask_all = _safety_mask(common_examples) if common_examples else np.zeros(0, dtype=bool)

    if need_common and score is not None:
        margin = np.array([float(e.margin) for e in common_examples], dtype=np.float64)
        home_win = np.array([bool(e.margin > 0) for e in common_examples], dtype=bool)
        weeks = [int(e.day.toordinal() - e.day.weekday()) for e in common_examples]
        actual_total = np.array(
            [float(g.actual_home_points + g.actual_away_points) for g in aligned_games],
            dtype=np.float64,
        )
        pos_in_score = {int(e.game_id): i for i, e in enumerate(score.examples)}
        idx = np.array([pos_in_score[int(e.game_id)] for e in common_examples], dtype=int)
        ten_pred = np.asarray(score.preds[TEN_ARM], dtype=np.float64)[idx]
        ten_prob = np.asarray(score.probs[TEN_ARM], dtype=np.float64)[idx]
        direct_pred = np.asarray(score.preds[DIRECT_GAME], dtype=np.float64)[idx]

        cell_preds: dict[str, FloatArray] = {}
        cell_probs: dict[str, FloatArray] = {}
        cell_totals: dict[str, FloatArray | None] = {}
        cell_mcse: dict[str, float | None] = {}
        cell_runtimes_map: dict[str, list[float]] = {}
        forecast_by_cell_game: dict[str, dict[int, CellForecast]] = {}
        for name, forecasts in cells.items():
            by_game = {int(f.game_id): f for f in forecasts}
            forecast_by_cell_game[name] = by_game
            ordered = [by_game[int(e.game_id)] for e in common_examples]
            cell_preds[name] = np.array([f.margin_mean for f in ordered], dtype=np.float64)
            cell_probs[name] = np.array([f.win_prob_home for f in ordered], dtype=np.float64)
            cell_totals[name] = np.array([f.total_mean for f in ordered], dtype=np.float64)
            cell_mcse[name] = float(
                np.mean(
                    [
                        math.sqrt(
                            max(0.0, f.win_prob_home * (1.0 - f.win_prob_home))
                            / max(1, int(sim_draws))
                        )
                        for f in ordered
                    ]
                )
            )
            cell_runtimes_map[name] = [float(f.runtime_seconds) for f in ordered]

        if wanted & {"uncertainty", "ablations"}:
            t0 = time.perf_counter()
            cells_block = score_cells_block(
                margin=margin,
                home_win=home_win,
                weeks=weeks,
                safety_mask=safety_mask_all,
                expected_games=expected_games,
                cell_preds=cell_preds,
                cell_probs=cell_probs,
                cell_totals=cell_totals,
                actual_total=actual_total,
                ten_pred=ten_pred,
                ten_prob=ten_prob,
                cell_mcse=cell_mcse,
                cell_runtimes=cell_runtimes_map,
                draws=int(bootstrap_draws),
                seed=BOOTSTRAP_SEED,
            )
            for name, forecasts in cells.items():
                cells_block["cells"][cell_name(*next(c for c in CELLS if cell_name(*c) == name))][
                    "n_failed_draws_total"
                ] = int(sum(int(f.n_failed) for f in forecasts))
            cells_block["provenance"] = cell_provenance
            block_runtimes["cell_scoring"] = float(time.perf_counter() - t0)
            if "uncertainty" in wanted:
                substudy_blocks["c_uncertainty_vs_fixed"] = cells_block
            if "ablations" in wanted:
                off = cells_block["cells"][ROTATION_OFF_CELL_NAME]
                substudy_blocks["a_ablations"] = {
                    "common_set_n": int(len(common_examples)),
                    "coverage_fraction_vs_eval_schedule": len(common_examples) / expected_games,
                    "rotation_uncertainty": {
                        "arm_off": ROTATION_OFF_CELL_NAME,
                        "arm_full": FULL_CELL_NAME,
                        "off_vs_full_week": off.get("contrast_vs_full_week"),
                        "off_vs_ten_arm_week": off.get("contrast_vs_ten_arm_week"),
                        "off_margin_rmse": off.get("margin_rmse"),
                        "full_margin_rmse": cells_block["cells"][FULL_CELL_NAME].get("margin_rmse"),
                        "ten_arm_margin_rmse": cells_block["ten_arm_margin_rmse"],
                        "note": (
                            "rotation OFF removes sampled rotations only; on "
                            "the real slice the sampled-skill leg collapses "
                            "to fixed (no joined effects), labelled in (c)"
                        ),
                    },
                    "scheduling_context": scheduling_ablation_block(list(direct_examples)),
                    "style_interactions": _style_coupling_scan(),
                    "base_note": (
                        "base for the rotation ablation is the expected-"
                        "rotation cell; full stack is the sampled/sampled "
                        "cell; ten-arm is the retained reference comparator"
                    ),
                }

        if "locks" in wanted:
            t0 = time.perf_counter()
            det_values: list[float] = []
            for g in aligned_games:
                line = deterministic_game(g.game)
                det_values.append(float(line.home.points + line.away.points))
            det_totals = np.array(det_values, dtype=np.float64)
            full_forecasts = [
                forecast_by_cell_game[FULL_CELL_NAME][int(e.game_id)] for e in common_examples
            ]
            total_block = score_total_lock(
                actual_total=actual_total,
                sim_total=np.array([f.total_mean for f in full_forecasts], dtype=np.float64),
                det_total=det_totals,
                weeks=weeks,
                safety_mask=safety_mask_all,
                expected_schedule_games=expected_games,
                draws=int(bootstrap_draws),
                seed=BOOTSTRAP_SEED,
            )
            player_block = _player_lock_block(
                data_root,
                expected_games=expected_games,
                safety_ids=safety_game_ids(eval_examples),
                player_games=int(player_games),
                player_draws=int(player_draws),
            )
            block_runtimes["locks_total_and_player"] = float(time.perf_counter() - t0)
            substudy_blocks["b_per_output_locks"] = {
                "total_points": total_block,
                "player_lines": player_block,
                "margin_note": (
                    "game-margin lock was decided in #571 (null_insufficient_"
                    "evidence, ten-arm retained); not re-decided here"
                ),
            }

        if "intervals" in wanted:
            t0 = time.perf_counter()
            ten_sigma = float(ref_data["ten_arm_sigma"])
            sigma_by_week: dict[str, float] = {
                str(cp["week_monday"]): float(cp["game_trained_sigma"]) for cp in score.checkpoints
            }
            direct_sigmas = np.array(
                [sigma_by_week[date.fromordinal(int(w)).isoformat()] for w in weeks],
                dtype=np.float64,
            )
            substudy_blocks["e_intervals"] = {
                "n_games": int(len(common_examples)),
                "ten_arm_frozen_sigma": {
                    "value": ten_sigma,
                    "source": "#536 fixture via #570 load_reference_preds (RMS of 12 head sigmas)",
                    "gaussian": gaussian_interval_block(margin, ten_pred, ten_sigma),
                    "pit": pit_summary(gaussian_pit(margin, ten_pred, ten_sigma)),
                },
                "direct_game_trained_checkpoint_sigma": {
                    "source": (
                        "#570 weekly checkpoint game_trained_sigma (matured-pool "
                        "residual RMSE frozen at each weekly fit; known at origin)"
                    ),
                    "sigma_min": float(np.min(direct_sigmas)),
                    "sigma_max": float(np.max(direct_sigmas)),
                    "sigma_mean": float(np.mean(direct_sigmas)),
                    "gaussian": gaussian_interval_block(margin, direct_pred, direct_sigmas),
                    "pit": pit_summary(gaussian_pit(margin, direct_pred, direct_sigmas)),
                },
                "simulated_draw_intervals_full_cell": draw_interval_block(
                    [
                        forecast_by_cell_game[FULL_CELL_NAME][int(e.game_id)]
                        for e in common_examples
                    ],
                    actual_margin=margin,
                ),
                "label": (
                    "frozen-sigma Gaussian intervals are labelled as such and "
                    "are NOT refit predictive intervals; sim intervals are "
                    "draw quantiles from the full cell"
                ),
            }
            block_runtimes["intervals"] = float(time.perf_counter() - t0)

    if "rehearsal" in wanted:
        t0 = time.perf_counter()
        full_runtimes: list[float] | None = None
        sampler_game: Any = None
        cond_sigma: float | None = None
        if aligned_games:
            full_runtimes = [float(f.runtime_seconds) for f in cells[cell_name("fixed", "sampled")]]
            sampler_game = aligned_games[0].game
            cond_sigma = panel_cond_sigma
        else:
            sampler_game = synthetic_game_input()
        substudy_blocks["d_live_deadline_rehearsal"] = _rehearsal_block(
            sim_cell_runtimes=full_runtimes,
            sampler_game=sampler_game,
            sampler_cond_sigma=cond_sigma,
            sim_draws=int(sim_draws),
            sim_loader_seconds=block_runtimes.get("sim_load"),
            sim_loader_games=int(len(aligned_games)) if aligned_games else None,
        )
        block_runtimes["rehearsal"] = float(time.perf_counter() - t0)

    runtime = float(time.perf_counter() - started)
    evidence: dict[str, Any] = {
        "version": VERSION,
        "evidence_label": EVIDENCE_LABEL,
        "evidence_note": (
            "Retrospective replay only. Gold previously inspected; Silver "
            "development-exposed. No prospective claim; independent "
            "reproduction pending_external_reproduction throughout."
        ),
        "substudies_requested": sorted(wanted),
        "frozen_constants": {
            "bootstrap_seed": BOOTSTRAP_SEED,
            "bootstrap_draws_frozen": BOOTSTRAP_DRAWS,
            "sim_seed": SIM_SEED,
            "sim_draws_per_game_frozen": SIM_DRAWS_PER_GAME,
            "sim_max_games_frozen": SIM_MAX_GAMES,
            "sim_season": SIM_SEASON,
            "player_seed": PLAYER_SEED,
            "player_games_frozen": PLAYER_GAMES,
            "player_draws_frozen": PLAYER_DRAWS,
            "cells": [cell_name(s, r) for s, r in CELLS],
            "lock_gates": {
                "min_coverage_fraction": MIN_COVERAGE_FRACTION,
                "min_relative_reduction": MIN_RELATIVE_REDUCTION,
                "max_safety_rel_increase": MAX_SAFETY_REL_INCREASE,
                "min_nonempty_weeks": MIN_NONEMPTY_WEEKS,
            },
            "safety_slice_definition": SAFETY_SLICE_DEFINITION,
            "budgets": {
                "cold_daily_seconds": COLD_DAILY_BUDGET_SECONDS,
                "batch_seconds": BATCH_BUDGET_SECONDS,
                "origin_to_freeze_seconds": ORIGIN_TO_FREEZE_SECONDS,
                "peak_memory_bytes": PEAK_MEMORY_BUDGET_BYTES,
            },
        },
        "frozen_rule_deviation": {
            "bootstrap_draws_used": int(bootstrap_draws),
            "bootstrap_draws_frozen": BOOTSTRAP_DRAWS,
            "sim_draws_used": int(sim_draws),
            "sim_draws_frozen": SIM_DRAWS_PER_GAME,
            "max_sim_games_used": int(max_sim_games),
            "max_sim_games_frozen": SIM_MAX_GAMES,
            "player_games_used": int(player_games),
            "player_games_frozen": PLAYER_GAMES,
            "player_draws_used": int(player_draws),
            "player_draws_frozen": PLAYER_DRAWS,
            "any_override": bool(
                int(bootstrap_draws) != BOOTSTRAP_DRAWS
                or int(sim_draws) != SIM_DRAWS_PER_GAME
                or int(max_sim_games) != SIM_MAX_GAMES
                or int(player_games) != PLAYER_GAMES
                or int(player_draws) != PLAYER_DRAWS
            ),
        },
        "substudies": substudy_blocks,
        "common_set": {
            "n_common_games": int(len(common_examples)),
            "expected_eval_schedule_games": int(expected_games),
            "coverage_fraction": (len(common_examples) / expected_games)
            if expected_games
            else None,
            "n_nonempty_weeks": int(
                len({int(e.day.toordinal() - e.day.weekday()) for e in common_examples})
            ),
        },
        "inputs": {
            "ratings_csv": {"path": str(ratings_csv), "sha256": _sha256_file(ratings_csv)},
            "pace_csv": (
                {"path": str(pace_csv), "sha256": _sha256_file(pace_csv)} if pace_csv else None
            ),
            "reference_fixture": {
                "path": str(reference_fixture),
                "manifest_sha256": str(ref_data.get("manifest_sha256", "")),
                "ten_arm_sigma_frozen": float(ref_data.get("ten_arm_sigma", 0.0))
                if ref_data
                else None,
            },
        },
        "block_runtimes_seconds": block_runtimes,
        "runtime_seconds": round(runtime, 3),
        "peak_memory_bytes": _peak_rss_bytes(),
        "limitations": [
            "retrospective replay only; ten-arm comparator retrospective_only per #541",
            "sampled-skill cells collapse to fixed-skill on the real slice (no joined effects); distinctness is synthetic evidence only",
            "scheduling and style ablations are recorded n/a with code reasons; no feature is invented to force an arm",
            "player-line coverage uses an approximate game-level bound; the exact player-row denominator (557 census) is not computed",
            "rehearsal tips are runtime-relative (machinery proof); no live/deadline claim is made for real tips",
            "frozen-sigma intervals are labelled frozen-sigma, not refit predictive intervals",
        ],
    }
    return evidence


def _synthetic_evidence() -> dict[str, Any]:
    """Deterministic synthetic smoke evidence (no data files read)."""
    from datetime import timedelta

    n = 84
    days = [date(2024, 10, 21) + timedelta(days=i) for i in range(n)]
    weeks = [int(d.toordinal() - d.weekday()) for d in days]
    margin = np.array(
        [float(((i * 7) % 31) - 15) + (2.0 if i % 3 == 0 else -1.0) for i in range(n)],
        dtype=np.float64,
    )
    margin[margin == 0.0] = 3.0
    home_win = margin > 0

    def prob(pred: FloatArray, sigma: float = 13.5) -> FloatArray:
        return np.array([float(_NORMAL.cdf(float(v) / sigma)) for v in pred], dtype=np.float64)

    offsets = {
        cell_name("fixed", "expected"): 2.0,
        cell_name("fixed", "sampled"): 1.5,
        cell_name("sampled", "expected"): 1.0,
        cell_name("sampled", "sampled"): 0.5,
    }
    cell_preds = {name: margin + off for name, off in offsets.items()}
    cell_probs = {name: prob(p) for name, p in cell_preds.items()}
    actual_total = 220.0 + margin
    cell_totals: dict[str, FloatArray | None] = {name: actual_total + 1.0 for name in offsets}
    safety_mask = np.array([i % 3 == 0 for i in range(n)], dtype=bool)
    ten_pred = margin + 0.25
    cells_block = score_cells_block(
        margin=margin,
        home_win=home_win,
        weeks=weeks,
        safety_mask=safety_mask,
        expected_games=n,
        cell_preds=cell_preds,
        cell_probs=cell_probs,
        cell_totals=cell_totals,
        actual_total=actual_total,
        ten_pred=ten_pred,
        ten_prob=prob(ten_pred),
        cell_mcse={name: 0.0158 for name in offsets},
        cell_runtimes={name: [0.42] * n for name in offsets},
        draws=2000,
        seed=BOOTSTRAP_SEED,
    )
    total_block = score_total_lock(
        actual_total=actual_total,
        sim_total=actual_total + 1.0,
        det_total=actual_total + 3.0,
        weeks=weeks,
        safety_mask=safety_mask,
        expected_schedule_games=1225,
        draws=2000,
        seed=BOOTSTRAP_SEED,
    )
    lock_fixture = evaluate_output_lock(
        output="synthetic_total",
        candidate=TOTAL_CANDIDATE,
        control=TOTAL_CONTROL,
        metric="total_rmse",
        n_paired=1200,
        coverage_fraction=0.98,
        coverage_label="synthetic fixture",
        control_loss=20.0,
        candidate_loss=19.0,
        week_ci_upper=-0.1,
        n_nonempty_weeks=25,
        safety_relative_increase=0.01,
        safety_n=200,
        safety_n_nonempty_weeks=25,
    )
    fixture_examples = [
        GameExample(
            game_id=900000 + i,
            season=2024,
            day=days[i],
            playoff=False,
            margin=float(margin[i]),
            netdiff_slots=float(margin[i]),
            prior_netdiff_slots=float(margin[i]),
            pace=100.0,
        )
        for i in range(3)
    ]
    game = synthetic_game_input()
    synth_cell = run_sim_cell(
        [
            CalibrationGame(
                game=game,
                actual_home_points=110,
                actual_away_points=105,
                actual_ot_periods=0,
            )
        ],
        skill_mode="fixed",
        rotation_mode="expected",
        n_draws=30,
        seed=SIM_SEED,
    )
    return {
        "version": VERSION,
        "evidence_label": EVIDENCE_LABEL,
        "synthetic_only": True,
        "note": "synthetic smoke only; no real-data claim",
        "cells": cells_block,
        "total_lock": total_block,
        "all_pass_lock_fixture": lock_fixture,
        "scheduling": scheduling_ablation_block(fixture_examples),
        "deadline_fixture": deadline_accounting([100.0, 100.0, 100.0, 100.0]),
        "intervals_ten_arm": gaussian_interval_block(margin, ten_pred, 13.595),
        "intervals_pit": pit_summary(gaussian_pit(margin, ten_pred, 13.595)),
        "synthetic_cell_fixture": {
            "margin_mean": synth_cell[0].margin_mean,
            "n_failed": synth_cell[0].n_failed,
        },
    }


def _repo_roots(resolved: Path) -> list[Path]:
    """Repository roots (dirs holding a pyproject.toml marker), layout-independent.

    Walks three starts — this module's location, the cwd, and the output's
    own ancestors — so containment is detected identically in a source
    checkout (module under ``src/``) and in an installed layout (module in
    site-packages, where no marker exists above it but the checkout root
    is still an ancestor of an in-repo output, and cwd is the checkout).
    """
    roots: list[Path] = []
    for start in (Path(__file__).resolve(), Path.cwd().resolve(), resolved):
        for parent in (start, *start.parents):
            if (parent / "pyproject.toml").is_file() and parent not in roots:
                roots.append(parent)
    return roots


def _validate_output(output: Path) -> Path:
    resolved = output.resolve()
    if resolved.exists():
        raise FileExistsError(f"refusing to overwrite evidence {resolved}")
    # Repo containment first (the more specific rule): an in-repo output
    # reports the repository message deterministically in both layouts,
    # even when it is also outside every temp root.
    if any(resolved.is_relative_to(root) for root in _repo_roots(resolved)):
        raise ValueError("evidence output must be outside the repository (use /tmp)")
    temp_roots = {
        Path(tempfile.gettempdir()).resolve(),
        Path("/tmp").resolve(),
        Path("/private/tmp").resolve(),
    }
    if not any(resolved.is_relative_to(root) for root in temp_roots):
        raise ValueError("evidence output must be under a temp directory (/tmp)")
    return resolved


SUBSTUDY_NAMES: tuple[str, ...] = ("ablations", "locks", "uncertainty", "rehearsal", "intervals")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, default=None)
    parser.add_argument("--ratings-csv", type=Path, default=None, help="#548 ratings CSV")
    parser.add_argument("--pace-csv", type=Path, default=None, help="#553 predictions CSV")
    parser.add_argument(
        "--reference-fixture", type=Path, default=None, help="#536 fixture directory"
    )
    parser.add_argument(
        "--output", type=Path, required=True, help="evidence JSON (must not exist; under /tmp)"
    )
    parser.add_argument(
        "--substudies",
        type=str,
        default=",".join(SUBSTUDY_NAMES),
        help="comma-separated subset of: " + ", ".join(SUBSTUDY_NAMES),
    )
    parser.add_argument("--max-sim-games", type=int, default=SIM_MAX_GAMES)
    parser.add_argument("--sim-draws", type=int, default=SIM_DRAWS_PER_GAME)
    parser.add_argument("--bootstrap-draws", type=int, default=BOOTSTRAP_DRAWS)
    parser.add_argument("--player-games", type=int, default=PLAYER_GAMES)
    parser.add_argument("--player-draws", type=int, default=PLAYER_DRAWS)
    parser.add_argument("--synthetic-only", action="store_true")
    args = parser.parse_args(argv)
    substudies = [s.strip() for s in str(args.substudies).split(",") if s.strip()]
    unknown = [s for s in substudies if s not in SUBSTUDY_NAMES]
    if unknown or not substudies:
        parser.error(f"unknown or empty --substudies: {substudies}; choose from {SUBSTUDY_NAMES}")
    output = _validate_output(Path(args.output))
    if args.synthetic_only:
        evidence = _synthetic_evidence()
    else:
        if args.data_root is None or args.ratings_csv is None or args.reference_fixture is None:
            parser.error(
                "--data-root, --ratings-csv and --reference-fixture are required "
                "unless --synthetic-only is given"
            )
        evidence = run_evidence(
            data_root=Path(args.data_root).resolve(),
            ratings_csv=Path(args.ratings_csv).resolve(),
            pace_csv=Path(args.pace_csv).resolve() if args.pace_csv else None,
            reference_fixture=Path(args.reference_fixture).resolve(),
            substudies=substudies,
            max_sim_games=int(args.max_sim_games),
            sim_draws=int(args.sim_draws),
            bootstrap_draws=int(args.bootstrap_draws),
            player_games=int(args.player_games),
            player_draws=int(args.player_draws),
        )
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8") as handle:
        json.dump(evidence, handle, indent=2, sort_keys=True)
        handle.write("\n")
    print(
        json.dumps(
            {
                "version": evidence.get("version"),
                "substudies": evidence.get("substudies_requested", substudies),
                "evidence_bytes": int(output.stat().st_size),
                "output": str(output),
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
