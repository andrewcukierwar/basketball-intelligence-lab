"""Frozen-candidate comparison of direct vs simulated forecasts (#571, M12.9.2).

Retrospective replay only (development evidence; Gold 2023-25 previously
inspected, Silver 2025-26 development-exposed). No prospective claim is made:
the ten-arm comparator is the frozen #536 replay, qualified
``retrospective_only`` for nine arms by #541, and independent reproduction
(contract gate 4) is recorded as pending, never self-satisfied.

STEP 0 API map (verified in source; lead-frozen design for #571):

* Direct (#570, ``bil.models.m12_direct_margin``): ``GameExample`` rows built
  by ``build_examples`` (3,680 regular-season games, seasons 2023-2025),
  ``score_fold(eval, pool, reference)`` -> ``FoldScore`` with ``preds`` /
  ``probs`` for ``direct_possession``, ``direct_game_trained``,
  ``ten_arm_reference``, ``team_daily`` and the two minutes controls;
  ``load_reference_preds`` reads the verified #536 fixture;
  ``win_prob`` / ``log_loss`` / ``arm_scoring`` / ``calibration_bins`` /
  ``margin_calibration`` / ``paired_bootstrap`` (game-level, seed 535) /
  ``example_slices`` scoring helpers. Game keys align fail-closed via
  ``bil.evaluation.m12_reference.align_keys``.
* Simulation (#568, ``bil.models.m12_simulation``): ``simulate_games`` /
  ``calibrate_games`` -> per-game ``SummaryMetrics`` (``margin_mean``,
  ``win_prob_home``, ``total_mean``) from reconciled draws;
  ``load_real_calibration_games`` builds the bounded Gold slice (pace from
  the #553 ``rolling_team`` arm, #554 prior-season shooting, #555
  walk-forward events, #567 rotation panel; no #548 join, so personnel
  deltas are identically 0 on the real slice);
  ``verdict_from_calibration`` gave the provisional verdict
  ``retain_simulation_for_distribution_use_PROVISIONAL`` on the 40-game
  slice, with the disclosed coupling weakness (simulated home/away residual
  correlation 0.182 vs realised 0.451, #568 B2 diagnosis).
* Deterministic #556 total control: ``deterministic_game(game).total``
  (``bil.models.m12_team_counts.regulation_game`` at the mean pace).

Overlap found in STEP 0: #570 evaluated 3,680 games; #568 evaluated a
40-game stride slice of Gold 2024-25 only. The common set is therefore
built by expanding the #568 slice (frozen ``SIM_MAX_GAMES`` stride over
eligible 2024-25 games, full walk-forward event loads; see the research
note for coverage) and intersecting with #570 keys fail-closed.

Frozen selection rule (PREDECLARED constants below, before any scoring;
contract decision order, ``docs/research/m12-contract.md`` Decisions):

* Primary metric: margin RMSE on the common set. A challenger candidate
  (``direct_game_trained`` or ``simulated``; ``direct_possession``,
  ``team_daily`` and the two minutes-matched controls are reported arms
  but never selectable) replaces the ten-arm reference only if every
  computable gate below passes vs the ten-arm, evaluated in contract
  decision order (coverage/sample first — insufficient coverage or sample
  is inconclusive before any superiority claim; then practical/safety
  thresholds; then the superiority interval):
  (0) paired coverage >= 95% of the expected schedule
  (``MIN_COVERAGE_FRACTION``; denominator supplied by the runner);
  (1) relative RMSE improvement >= 1% AND absolute reduction >= 0.05 pts;
  (2) paired week-cluster bootstrap 95% CI upper bound for delta-RMSE
  strictly below 0 (10,000 draws, seed 535; Monday-week resampling per
  the contract, whole-game bootstrap reported as sensitivity);
  (3) at least 20 nonempty weeks; (4) win log-loss degradation vs the
  ten-arm <= 0.001; (5) |mean margin bias| <= 1.0 pt; (6) |home-win
  probability bias| <= 0.02; (7) no >2% relative RMSE increase on the
  prespecified safety slice (``SAFETY_SLICE_DEFINITION``: composite of
  the #570 exposure/trades/rookies slices).
* Independent reproduction cannot be self-satisfied: it is recorded as
  ``pending_external_reproduction`` and no adoption claim is made from
  this module.
* The simulated-vs-direct matchup (``simulated - direct_game_trained``)
  is reported paired, but is not a selection gate.
* If no candidate passes, the selection is ``null_insufficient_evidence``
  and the retained reference is the ten-arm. The first failing gate in
  decision order is recorded per candidate (e.g. coverage failure gives
  reason ``insufficient_coverage``).

Single counting: the simulated arm's margin is exactly the mean margin of
its own draws; it is never blended with any direct forecast, and no
personnel/home/pace benefit is added twice (the sim's personnel deltas are
centred on the expected rotation inside #568, and are 0 on this slice).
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
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bil.evaluation.m12_reference import align_keys
from bil.models.m12_direct_margin import (
    DIRECT_GAME,
    DIRECT_POSSESSION,
    MINUTES_CONTROL,
    MINUTES_CONTROL_TRAINED,
    TEAM_DAILY,
    TEN_ARM,
    FoldScore,
    GameExample,
    arm_scoring,
    calibration_bins,
    example_slices,
    margin_calibration,
    paired_bootstrap,
    win_prob,
)
from bil.models.m12_simulation import (
    CalibrationGame,
    SimulationConfig,
    calibrate_games,
    deterministic_game,
    load_real_calibration_games,
    simulate_games,
    summarize_result,
    synthetic_game_input,
    verdict_from_calibration,
)

VERSION = "m12-frozen-candidate-issue-571-v1"
EVIDENCE_LABEL = "retrospective_replay_development"

# --- frozen selection rule (predeclared before scoring; do not tune here) -----
PRIMARY_METRIC = "margin_rmse"
MIN_COVERAGE_FRACTION = 0.95  # contract: >=95% of expected schedule paired
MIN_REL_IMPROVEMENT = 0.01  # >=1% relative RMSE reduction vs the ten-arm
MIN_ABSOLUTE_RMSE_REDUCTION = 0.05  # contract integrated-game floor (points)
MIN_NONEMPTY_WEEKS = 20
MAX_LOGLOSS_DEGRADATION = 0.001  # contract: win log loss degradation <=0.001
MAX_ABS_MEAN_MARGIN_ERROR = 1.0  # contract: |mean margin error| <=1 point
MAX_ABS_HOME_WIN_PROB_BIAS = 0.02  # contract: |home-win prob bias| <=0.02
MAX_SAFETY_SLICE_REL_INCREASE = 0.02  # other-outputs rule: no >2% relative increase
# Prespecified safety slice (composite of the #570 slices available here):
# personnel-disruption games — exposure_new_players OR trades_after_deadline
# OR rookies_debut_heavy (contract also lists low-minutes/heavy-injury-burden/
# neutral-venue reporting for #572; those features are not joined here).
SAFETY_SLICE_DEFINITION = (
    "exposure_new_players OR trades_after_deadline OR rookies_debut_heavy (#570 slice flags)"
)
SAFETY_SLICE_FLAGS: tuple[str, ...] = (
    "exposure_new_players",
    "trades_after_deadline",
    "rookies_debut_heavy",
)
BOOTSTRAP_SEED = 535
BOOTSTRAP_DRAWS = 10_000
SIM_SEED = 568
SIM_DRAWS_PER_GAME = 1000  # #568 production labelling (MCSE win prob <= 0.02 bar)
SIM_MAX_GAMES = 300  # frozen stride size over eligible Gold 2024-25 games
SIM_SEASON = 2024  # Gold 2024-25 (simulation slice season; see coverage labelling)
CANDIDATE_ORDER: tuple[str, ...] = (DIRECT_GAME, "simulated")
SIMULATED = "simulated"
# Reported arms on the common set, in table order. The two minutes-matched
# controls are #570's matched-upgraded-minutes arms (same projected minutes,
# prior-only ratings); they are reported controls, never selectable.
ARMS_FROZEN: tuple[str, ...] = (
    TEN_ARM,
    DIRECT_GAME,
    DIRECT_POSSESSION,
    SIMULATED,
    TEAM_DAILY,
    MINUTES_CONTROL,
    MINUTES_CONTROL_TRAINED,
)
NON_SELECTABLE_REASONS: dict[str, str] = {
    DIRECT_POSSESSION: "reported arm only (uncalibrated possession form); never selectable",
    TEAM_DAILY: "baseline arm only; never selectable",
    MINUTES_CONTROL: "minutes-matched control (possession form); never selectable",
    MINUTES_CONTROL_TRAINED: "minutes-matched control (trained); never selectable",
}
SELECTED_NONE = "null_insufficient_evidence"
REPRODUCTION_STATUS = "pending_external_reproduction"
SEASON_LABELS: dict[int, str] = {
    2023: "Gold 2023-24 (previously inspected)",
    2024: "Gold 2024-25 (previously inspected)",
    2025: "Silver 2025-26 (development-exposed)",
}
FOLD_BY_SEASON: dict[int, str] = {
    2023: "gold_2023_24",
    2024: "gold_2024_25",
    2025: "silver_2025_26",
}

FloatArray = NDArray[np.float64]


# --- common-set rows -------------------------------------------------------------


@dataclass(frozen=True)
class ArmForecast:
    """One arm's point forecast for one game on the common set."""

    margin_pred: float
    win_prob: float
    total_pred: float | None = None

    def __post_init__(self) -> None:
        if not math.isfinite(float(self.margin_pred)):
            raise ValueError("margin_pred must be finite")
        if not (0.0 <= float(self.win_prob) <= 1.0):
            raise ValueError("win_prob must lie in [0, 1]")
        if self.total_pred is not None and not math.isfinite(float(self.total_pred)):
            raise ValueError("total_pred must be finite when present")


@dataclass(frozen=True)
class SimForecast:
    """#568 draw summary for one game (the simulated arm's only inputs)."""

    margin_mean: float
    win_prob_home: float
    total_mean: float
    margin_sd: float | None = None
    total_sd: float | None = None
    n_succeeded: int = 0

    def __post_init__(self) -> None:
        for name in ("margin_mean", "total_mean"):
            if not math.isfinite(float(getattr(self, name))):
                raise ValueError(f"sim {name} must be finite")
        if not (0.0 <= float(self.win_prob_home) <= 1.0):
            raise ValueError("sim win_prob_home must lie in [0, 1]")


@dataclass(frozen=True)
class CommonRow:
    """One game scored by every frozen arm on identical keys."""

    game_id: int
    season: int
    day: date
    playoff: bool
    margin: float
    total: float | None
    forecasts: Mapping[str, ArmForecast]
    cold_share: float = 0.0
    new_player_share_max: float = 0.0
    rookie_share_max: float = 0.0
    traded_rotation: bool = False
    # Total-only diagnostic series (e.g. #556 deterministic total); never an arm.
    extra_totals: Mapping[str, float] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if set(self.forecasts) != set(ARMS_FROZEN):
            raise ValueError(
                f"game {self.game_id}: forecasts must cover exactly {ARMS_FROZEN}, "
                f"got {sorted(self.forecasts)}"
            )
        if not math.isfinite(float(self.margin)):
            raise ValueError(f"game {self.game_id}: non-finite margin")
        if self.total is not None and not math.isfinite(float(self.total)):
            raise ValueError(f"game {self.game_id}: non-finite total")
        for name, value in self.extra_totals.items():
            if not math.isfinite(float(value)):
                raise ValueError(f"game {self.game_id}: non-finite extra total {name}")

    @property
    def week_monday_ord(self) -> int:
        return self.day.toordinal() - self.day.weekday()

    @property
    def home_win(self) -> bool:
        return self.margin > 0


def week_monday_ord(day: date) -> int:
    """Monday-week ordinal (Eastern Monday-Sunday weeks per the contract)."""
    return day.toordinal() - day.weekday()


def common_keys(
    direct_ids: Sequence[int], sim_ids: Sequence[int]
) -> tuple[list[int], dict[str, int]]:
    """Intersect direct and simulation keys, then verify fail-closed.

    The intersection is the only permitted common set; games present in one
    system only are counted (never silently dropped). ``align_keys`` then
    fails closed on any duplicate/missing/extra key within the restricted
    per-system lists.
    """
    direct_list = [int(k) for k in direct_ids]
    sim_list = [int(k) for k in sim_ids]
    common = sorted(set(direct_list) & set(sim_list))
    common_set = set(common)
    align_keys(common, [k for k in direct_list if k in common_set])
    align_keys(common, [k for k in sim_list if k in common_set])
    counts = {
        "direct_games": len(set(direct_list)),
        "sim_games": len(set(sim_list)),
        "common_games": len(common),
        "direct_only": len(set(direct_list) - set(sim_list)),
        "sim_only": len(set(sim_list) - set(direct_list)),
    }
    return common, counts


def assemble_common_rows(
    score: FoldScore,
    sim_by_game: Mapping[int, SimForecast],
    actual_total_by_game: Mapping[int, float],
    deterministic_total_by_game: Mapping[int, float] | None = None,
) -> tuple[list[CommonRow], dict[str, int]]:
    """Build common rows from a #570 ``FoldScore`` and #568 summaries.

    ``score`` is one eval-season fold; the simulated forecast for a game is
    exactly its ``SimForecast`` (single counting: no blending with direct).
    Actual totals come from the simulation slice's realised scores (the
    #570 examples carry margin only); games without one keep ``total=None``.
    """
    det_totals = deterministic_total_by_game or {}
    examples = list(score.examples)
    direct_ids = [int(e.game_id) for e in examples]
    sim_ids = [int(k) for k in sim_by_game]
    common, counts = common_keys(direct_ids, sim_ids)
    if not common:
        raise ValueError("empty common set: no game has both direct and simulated forecasts")
    common_set = set(common)
    by_id = {int(e.game_id): e for e in examples}
    pos = {int(e.game_id): i for i, e in enumerate(examples)}
    rows: list[CommonRow] = []
    for gid in sorted(common_set, key=lambda g: (by_id[g].day, g)):
        e = by_id[gid]
        i = pos[gid]
        sim = sim_by_game[gid]
        forecasts: dict[str, ArmForecast] = {
            TEN_ARM: ArmForecast(float(score.preds[TEN_ARM][i]), float(score.probs[TEN_ARM][i])),
            DIRECT_GAME: ArmForecast(
                float(score.preds[DIRECT_GAME][i]), float(score.probs[DIRECT_GAME][i])
            ),
            DIRECT_POSSESSION: ArmForecast(
                float(score.preds[DIRECT_POSSESSION][i]),
                float(score.probs[DIRECT_POSSESSION][i]),
            ),
            TEAM_DAILY: ArmForecast(
                float(score.preds[TEAM_DAILY][i]), float(score.probs[TEAM_DAILY][i])
            ),
            MINUTES_CONTROL: ArmForecast(
                float(score.preds[MINUTES_CONTROL][i]), float(score.probs[MINUTES_CONTROL][i])
            ),
            MINUTES_CONTROL_TRAINED: ArmForecast(
                float(score.preds[MINUTES_CONTROL_TRAINED][i]),
                float(score.probs[MINUTES_CONTROL_TRAINED][i]),
            ),
            SIMULATED: ArmForecast(
                float(sim.margin_mean), float(sim.win_prob_home), float(sim.total_mean)
            ),
        }
        extra: dict[str, float] = {}
        if gid in det_totals:
            extra["deterministic_556"] = float(det_totals[gid])
        rows.append(
            CommonRow(
                game_id=gid,
                season=int(e.season),
                day=e.day,
                playoff=bool(e.playoff),
                margin=float(e.margin),
                total=float(actual_total_by_game[gid]) if gid in actual_total_by_game else None,
                forecasts=forecasts,
                cold_share=float(e.cold_share),
                new_player_share_max=float(e.new_player_share_max),
                rookie_share_max=float(e.rookie_share_max),
                traded_rotation=bool(e.traded_rotation),
                extra_totals=extra,
            )
        )
    counts["rows_built"] = len(rows)
    counts["rows_missing_actual_total"] = sum(1 for r in rows if r.total is None)
    return rows, counts


# --- paired week-cluster bootstrap -------------------------------------------------


def _per_row_logloss(home_win: NDArray[np.bool_], prob: FloatArray) -> FloatArray:
    p = np.clip(np.asarray(prob, dtype=np.float64), 1e-15, 1.0 - 1e-15)
    y = np.asarray(home_win, dtype=np.float64)
    return -(y * np.log(p) + (1.0 - y) * np.log(1.0 - p))


def paired_week_bootstrap(
    margin: FloatArray,
    home_win: NDArray[np.bool_],
    pred_a: FloatArray,
    prob_a: FloatArray,
    pred_b: FloatArray,
    prob_b: FloatArray,
    weeks: Sequence[int],
    *,
    draws: int = BOOTSTRAP_DRAWS,
    seed: int = BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """Monday-week cluster paired bootstrap of delta-RMSE (primary) and delta-logloss.

    Whole weeks are resampled with replacement (contract decision rule);
    per-week sufficient sums make each draw exact. Delta is A - B.
    """
    y = np.asarray(margin, dtype=np.float64)
    n = int(len(y))
    week_list = [int(w) for w in weeks]
    if len(week_list) != n:
        raise ValueError("weeks must align with the scored rows")
    unique_weeks = sorted(set(week_list))
    nw = len(unique_weeks)
    pa = np.asarray(pred_a, dtype=np.float64)
    pb = np.asarray(pred_b, dtype=np.float64)

    def rmse(p: FloatArray) -> float:
        return float(np.sqrt(np.mean((y - p) ** 2))) if n else float("nan")

    def ll(prob: FloatArray) -> float:
        return (
            float(np.mean(_per_row_logloss(home_win, np.asarray(prob, dtype=np.float64))))
            if n
            else float("nan")
        )

    point_rmse = rmse(pa) - rmse(pb)
    point_ll = ll(prob_a) - ll(prob_b)
    base: dict[str, Any] = {
        "delta_rmse": float(point_rmse) if n else None,
        "delta_rmse_ci95": None,
        "delta_log_loss": float(point_ll) if n else None,
        "delta_log_loss_ci95": None,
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
    ea = (y - pa) ** 2
    eb = (y - pb) ** 2
    la = _per_row_logloss(home_win, np.asarray(prob_a, dtype=np.float64))
    lb = _per_row_logloss(home_win, np.asarray(prob_b, dtype=np.float64))
    sums = np.column_stack(
        [
            np.bincount(cols, weights=np.ones(n), minlength=nw),
            np.bincount(cols, weights=ea, minlength=nw),
            np.bincount(cols, weights=eb, minlength=nw),
            np.bincount(cols, weights=la, minlength=nw),
            np.bincount(cols, weights=lb, minlength=nw),
        ]
    )
    rng = np.random.default_rng(int(seed))
    counts = rng.multinomial(nw, np.full(nw, 1.0 / nw), size=int(draws)).astype(np.float64)
    totals = counts @ sums
    with np.errstate(invalid="ignore", divide="ignore"):
        boot_rmse = np.sqrt(totals[:, 1] / totals[:, 0]) - np.sqrt(totals[:, 2] / totals[:, 0])
        boot_ll = totals[:, 3] / totals[:, 0] - totals[:, 4] / totals[:, 0]
    base["delta_rmse_ci95"] = [float(v) for v in np.percentile(boot_rmse, [2.5, 97.5])]
    base["delta_log_loss_ci95"] = [float(v) for v in np.percentile(boot_ll, [2.5, 97.5])]
    return base


# --- frozen gates and selection -----------------------------------------------------


def _finite(value: float | None) -> bool:
    return value is not None and math.isfinite(float(value))


def evaluate_candidate_gates(
    *,
    paired_coverage_fraction: float | None,
    relative_improvement: float | None,
    absolute_reduction: float | None,
    week_ci_upper: float | None,
    n_nonempty_weeks: int,
    delta_log_loss: float | None,
    mean_margin_bias: float | None,
    home_win_prob_bias: float | None,
    safety_relative_increase: float | None,
    safety_n: int,
) -> dict[str, Any]:
    """Every computable contract gate for one candidate vs the ten-arm.

    Decision order (contract): (0) coverage, then sample size, then the
    practical/safety thresholds (relative+absolute gain, log-loss
    degradation, margin/probability biases, safety slice), then the
    superiority interval. ``decision_reason`` names the first failing
    gate in that order; missing/undefined values fail closed.
    """

    def ev(value: float | None) -> float | None:
        if value is None:
            return None
        converted = float(value)
        return converted if math.isfinite(converted) else None

    cov_v, rel_v, abs_v = (
        ev(paired_coverage_fraction),
        ev(relative_improvement),
        ev(absolute_reduction),
    )
    ci_v, ll_v = ev(week_ci_upper), ev(delta_log_loss)
    bias_v, prob_v, safety_v = (
        ev(mean_margin_bias),
        ev(home_win_prob_bias),
        ev(safety_relative_increase),
    )
    cov_ok = bool(cov_v is not None and cov_v >= MIN_COVERAGE_FRACTION)
    rel_ok = bool(rel_v is not None and rel_v >= MIN_REL_IMPROVEMENT)
    abs_ok = bool(abs_v is not None and abs_v >= MIN_ABSOLUTE_RMSE_REDUCTION)
    ci_ok = bool(ci_v is not None and ci_v < 0.0)
    weeks_ok = bool(int(n_nonempty_weeks) >= MIN_NONEMPTY_WEEKS)
    ll_ok = bool(ll_v is not None and ll_v <= MAX_LOGLOSS_DEGRADATION)
    bias_ok = bool(bias_v is not None and abs(bias_v) <= MAX_ABS_MEAN_MARGIN_ERROR)
    prob_bias_ok = bool(prob_v is not None and abs(prob_v) <= MAX_ABS_HOME_WIN_PROB_BIAS)
    safety_ok = bool(
        safety_v is not None and int(safety_n) > 0 and safety_v <= MAX_SAFETY_SLICE_REL_INCREASE
    )
    passes = bool(
        cov_ok
        and rel_ok
        and abs_ok
        and ci_ok
        and weeks_ok
        and ll_ok
        and bias_ok
        and prob_bias_ok
        and safety_ok
    )
    if passes:
        reason = "passes_all_computable_gates"
    elif not cov_ok:
        reason = "insufficient_coverage"
    elif not weeks_ok:
        reason = "insufficient_nonempty_weeks"
    elif not rel_ok:
        reason = "missed_relative_improvement_threshold_retains_incumbent"
    elif not abs_ok:
        reason = "missed_absolute_reduction_threshold_retains_incumbent"
    elif not ll_ok:
        reason = "missed_logloss_degradation_threshold_retains_incumbent"
    elif not bias_ok:
        reason = "missed_mean_margin_bias_threshold_retains_incumbent"
    elif not prob_bias_ok:
        reason = "missed_home_win_prob_bias_threshold_retains_incumbent"
    elif not safety_ok:
        reason = "missed_safety_slice_threshold_retains_incumbent"
    else:
        reason = "inconclusive_week_interval_includes_zero"
    return {
        "gate0_coverage_ge_95pct": cov_ok,
        "gate1_relative_improvement_ge_1pct": rel_ok,
        "gate1_absolute_reduction_ge_005pts": abs_ok,
        "gate2_week_ci_upper_lt_0": ci_ok,
        "gate3_at_least_20_nonempty_weeks": weeks_ok,
        "gate4_logloss_degradation_le_0001": ll_ok,
        "gate5_abs_mean_margin_bias_le_1pt": bias_ok,
        "gate6_abs_home_win_prob_bias_le_002": prob_bias_ok,
        "gate7_safety_slice_no_gt2pct_increase": safety_ok,
        "passes_all_computable_gates": passes,
        "decision_reason": reason,
        "paired_coverage_fraction": paired_coverage_fraction,
        "min_coverage_fraction": MIN_COVERAGE_FRACTION,
        "relative_improvement": relative_improvement,
        "absolute_rmse_reduction": absolute_reduction,
        "week_ci_upper": week_ci_upper,
        "n_nonempty_weeks": int(n_nonempty_weeks),
        "delta_log_loss": delta_log_loss,
        "mean_margin_bias": mean_margin_bias,
        "home_win_prob_bias": home_win_prob_bias,
        "safety_relative_increase": safety_relative_increase,
        "safety_slice_n": int(safety_n),
        "safety_slice_definition": SAFETY_SLICE_DEFINITION,
        "primary_metric": PRIMARY_METRIC,
        "min_relative_improvement": MIN_REL_IMPROVEMENT,
        "min_absolute_rmse_reduction": MIN_ABSOLUTE_RMSE_REDUCTION,
        "min_nonempty_weeks": MIN_NONEMPTY_WEEKS,
        "max_logloss_degradation": MAX_LOGLOSS_DEGRADATION,
        "max_abs_mean_margin_error": MAX_ABS_MEAN_MARGIN_ERROR,
        "max_abs_home_win_prob_bias": MAX_ABS_HOME_WIN_PROB_BIAS,
        "max_safety_slice_rel_increase": MAX_SAFETY_SLICE_REL_INCREASE,
    }


def select_from_gates(gate_table: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    """Select among passing candidates (lowest primary RMSE; declared order breaks ties)."""
    passing: list[str] = []
    for cand in CANDIDATE_ORDER:
        entry = gate_table.get(cand)
        if isinstance(entry, Mapping) and bool(entry.get("passes_all_computable_gates")):
            passing.append(cand)
    if not passing:
        reasons = {}
        for cand in CANDIDATE_ORDER:
            if cand in gate_table:
                entry_reason = gate_table[cand].get("decision_reason")
                reasons[cand] = (
                    str(entry_reason)
                    if isinstance(entry_reason, str) and entry_reason
                    else "does_not_pass_all_computable_gates"
                )
        return {
            "selected_candidate": SELECTED_NONE,
            "retained_reference": TEN_ARM,
            "reproduction_status": REPRODUCTION_STATUS,
            "adoption_claim": False,
            "passing_candidates": [],
            "selection_rule": (
                "lowest margin RMSE among candidates passing all computable gates; "
                f"tie-break order {list(CANDIDATE_ORDER)}; none passing -> null + ten-arm retained"
            ),
            "reasons": reasons,
        }

    def _rmse(cand: str) -> float:
        value = gate_table[cand].get("candidate_rmse")
        return float(value) if isinstance(value, (int, float)) else float("inf")

    chosen = min(passing, key=lambda c: (_rmse(c), CANDIDATE_ORDER.index(c)))
    return {
        "selected_candidate": chosen,
        "retained_reference": TEN_ARM,
        "reproduction_status": REPRODUCTION_STATUS,
        "adoption_claim": False,
        "passing_candidates": passing,
        "selection_rule": (
            "lowest margin RMSE among candidates passing all computable gates; "
            f"tie-break order {list(CANDIDATE_ORDER)}"
        ),
        "reasons": {
            c: ("selected_lowest_rmse_among_passing" if c == chosen else "passes_but_not_selected")
            for c in passing
        },
    }


# --- scoring --------------------------------------------------------------------------


def _arrays(rows: Sequence[CommonRow], arm: str) -> tuple[FloatArray, FloatArray]:
    pred = np.array([r.forecasts[arm].margin_pred for r in rows], dtype=np.float64)
    prob = np.array([r.forecasts[arm].win_prob for r in rows], dtype=np.float64)
    return pred, prob


def _total_block(rows: Sequence[CommonRow]) -> dict[str, Any]:
    """Total-points RMSE where a total forecast exists; n/a reason otherwise."""
    out: dict[str, Any] = {}
    usable = [r for r in rows if r.total is not None]
    if not usable:
        out["simulated"] = {
            "status": "n_a",
            "reason": "no actual totals on the common set",
            "n": 0,
        }
        out["deterministic_556"] = {
            "status": "n_a",
            "reason": "no actual totals on the common set",
            "n": 0,
        }
        out["ten_arm_implied"] = {
            "status": "n_a",
            "reason": (
                "the #536 fixture stores margin forecasts only (no home/away score "
                "split), so no ten-arm implied total is derivable"
            ),
            "n": 0,
        }
        return out
    actual_vals: list[float] = []
    sim_vals: list[float] = []
    for r in usable:
        assert r.total is not None
        actual_vals.append(float(r.total))
        sim_total = r.forecasts[SIMULATED].total_pred
        if sim_total is not None:
            sim_vals.append(float(sim_total))
    actual = np.array(actual_vals, dtype=np.float64)
    sim_pred = np.array(sim_vals, dtype=np.float64)
    if len(sim_pred) == len(usable) and len(sim_pred):
        out["simulated"] = {
            "status": "scored",
            "n": int(len(sim_pred)),
            "total_rmse": float(np.sqrt(np.mean((actual - sim_pred) ** 2))),
            "total_mae": float(np.mean(np.abs(actual - sim_pred))),
            "bias_pred_minus_actual": float(np.mean(sim_pred - actual)),
        }
    else:
        out["simulated"] = {
            "status": "n_a",
            "reason": "simulated total missing on some rows",
            "n": int(len(sim_pred)),
        }
    det_rows = [r for r in usable if "deterministic_556" in r.extra_totals]
    if det_rows:
        d_actual_vals: list[float] = []
        for r in det_rows:
            assert r.total is not None
            d_actual_vals.append(float(r.total))
        d_actual = np.array(d_actual_vals, dtype=np.float64)
        d_pred = np.array(
            [float(r.extra_totals["deterministic_556"]) for r in det_rows], dtype=np.float64
        )
        out["deterministic_556"] = {
            "status": "scored",
            "n": int(len(d_pred)),
            "total_rmse": float(np.sqrt(np.mean((d_actual - d_pred) ** 2))),
            "total_mae": float(np.mean(np.abs(d_actual - d_pred))),
            "bias_pred_minus_actual": float(np.mean(d_pred - d_actual)),
            "note": "#556 deterministic total at mean pace (diagnostic series, not a candidate arm)",
        }
    else:
        out["deterministic_556"] = {
            "status": "n_a",
            "reason": "no deterministic totals supplied",
            "n": 0,
        }
    out["ten_arm_implied"] = {
        "status": "n_a",
        "reason": (
            "the #536 fixture stores margin forecasts only (no home/away score "
            "split), so no ten-arm implied total is derivable"
        ),
        "n": 0,
    }
    return out


def _row_slice_flags(row: CommonRow) -> dict[str, bool]:
    """Slice predicates (direct thresholds reused via example_slices semantics)."""
    probe = GameExample(
        game_id=int(row.game_id),
        season=int(row.season),
        day=row.day,
        playoff=bool(row.playoff),
        margin=float(row.margin),
        netdiff_slots=0.0,
        prior_netdiff_slots=0.0,
        pace=100.0,
        cold_share=float(row.cold_share),
        new_player_share_max=float(row.new_player_share_max),
        rookie_share_max=float(row.rookie_share_max),
        traded_rotation=bool(row.traded_rotation),
    )
    flags = example_slices(probe)
    flags["cold_share_positive"] = bool(row.cold_share > 0.0)
    flags["cold_share_zero"] = bool(row.cold_share == 0.0)
    return flags


def _slice_block(rows: Sequence[CommonRow]) -> dict[str, Any]:
    margin_all = np.array([r.margin for r in rows], dtype=np.float64)
    hw_all = np.array([r.home_win for r in rows], dtype=bool)
    out: dict[str, Any] = {}

    def entry_for(name: str, mask: NDArray[np.bool_]) -> dict[str, Any]:
        n = int(np.count_nonzero(mask))
        entry: dict[str, Any] = {"n": n, "n_total": int(len(rows))}
        if n == 0:
            entry["arms"] = {}
            entry["delta_rmse_vs_ten_arm_point"] = {}
            out[name] = entry
            return entry
        m, hw = margin_all[mask], hw_all[mask]
        sub = [r for r, keep in zip(rows, mask, strict=True) if bool(keep)]
        entry["arms"] = {}
        for arm in ARMS_FROZEN:
            pred, prob = _arrays(sub, arm)
            entry["arms"][arm] = arm_scoring(m, hw, pred, prob)
        ten_pred, _ = _arrays(sub, TEN_ARM)
        ten_rmse = float(np.sqrt(np.mean((m - ten_pred) ** 2)))
        entry["delta_rmse_vs_ten_arm_point"] = {
            arm: float(np.sqrt(np.mean((m - _arrays(sub, arm)[0]) ** 2))) - ten_rmse
            for arm in ARMS_FROZEN
            if arm != TEN_ARM
        }
        entry["note"] = (
            "point deltas only in slices; gates use the pooled common-set week bootstrap"
        )
        out[name] = entry
        return entry

    seasons = sorted({int(r.season) for r in rows})
    for season in seasons:
        mask = np.array([int(r.season) == season for r in rows], dtype=bool)
        label = f"fold_{FOLD_BY_SEASON.get(season, f'season_{season}')}"
        entry_for(label, mask)["season"] = season
        entry_for(label, mask)["label"] = SEASON_LABELS.get(season, "")
    # Gold/Silver seasons absent from the common set are recorded, not hidden.
    for season in (2023, 2024, 2025):
        if season not in seasons:
            label = f"fold_{FOLD_BY_SEASON[season]}"
            absent = entry_for(label, np.zeros(len(rows), dtype=bool))
            absent["season"] = season
            absent["label"] = SEASON_LABELS[season]
            absent["reason"] = (
                "no common-set games in this fold (simulation slice covers Gold 2024-25 only)"
            )
    flag_names = (
        "playoffs",
        "cold_share_positive",
        "cold_share_zero",
        "exposure_new_players",
        "trades_after_deadline",
        "rookies_debut_heavy",
    )
    all_flags = [_row_slice_flags(r) for r in rows]
    for name in flag_names:
        mask = np.array([bool(f[name]) for f in all_flags], dtype=bool)
        entry_for(name, mask)
    return out


def score_common_rows(
    rows: Sequence[CommonRow],
    *,
    draws: int = BOOTSTRAP_DRAWS,
    seed: int = BOOTSTRAP_SEED,
    expected_paired_games: int | None = None,
    sim_draws_used: int = SIM_DRAWS_PER_GAME,
    sim_max_games_used: int = SIM_MAX_GAMES,
) -> dict[str, Any]:
    """Score every frozen arm on the common set and apply the frozen gates.

    ``expected_paired_games`` is the coverage denominator (runner supplies
    the eval-season direct schedule). When omitted the rows themselves are
    the schedule (fraction 1.0), which synthetic fixtures use explicitly.
    """
    row_list = list(rows)
    if not row_list:
        raise ValueError("common set is empty")
    ids = [int(r.game_id) for r in row_list]
    if len(set(ids)) != len(ids):
        raise ValueError("duplicate game keys on the common set")
    margin = np.array([r.margin for r in row_list], dtype=np.float64)
    home_win = np.array([r.home_win for r in row_list], dtype=bool)
    weeks = [int(r.week_monday_ord) for r in row_list]
    n_weeks = len(set(weeks))
    arms: dict[str, Any] = {}
    for arm in ARMS_FROZEN:
        pred, prob = _arrays(row_list, arm)
        arms[arm] = {
            **arm_scoring(margin, home_win, pred, prob),
            "home_win_prob_bias": float(np.mean(prob - home_win.astype(np.float64))),
            "win_brier": float(np.mean((prob - home_win.astype(np.float64)) ** 2)),
            "calibration_bins": calibration_bins(home_win, prob),
            "margin_calibration_in_slice_diagnostic": margin_calibration(margin, pred),
        }
    contrasts_week: dict[str, Any] = {}
    contrasts_game: dict[str, Any] = {}
    for arm in ARMS_FROZEN:
        if arm == TEN_ARM:
            continue
        pred, prob = _arrays(row_list, arm)
        ten_pred, ten_prob = _arrays(row_list, TEN_ARM)
        key = f"{arm}_minus_{TEN_ARM}"
        contrasts_week[key] = paired_week_bootstrap(
            margin,
            home_win,
            pred,
            prob,
            ten_pred,
            ten_prob,
            weeks,
            draws=int(draws),
            seed=int(seed),
        )
        contrasts_game[key] = paired_bootstrap(
            margin, home_win, pred, prob, ten_pred, ten_prob, draws=int(draws), seed=int(seed)
        )
    # Matchup vs direct (reported, never a gate).
    sim_pred, sim_prob = _arrays(row_list, SIMULATED)
    dir_pred, dir_prob = _arrays(row_list, DIRECT_GAME)
    matchup_week = paired_week_bootstrap(
        margin,
        home_win,
        sim_pred,
        sim_prob,
        dir_pred,
        dir_prob,
        weeks,
        draws=int(draws),
        seed=int(seed),
    )
    matchup_game = paired_bootstrap(
        margin, home_win, sim_pred, sim_prob, dir_pred, dir_prob, draws=int(draws), seed=int(seed)
    )
    ten_rmse = float(arms[TEN_ARM]["margin_rmse"])
    expected_n = int(expected_paired_games) if expected_paired_games else len(row_list)
    if expected_n <= 0:
        raise ValueError("expected_paired_games must be positive")
    coverage_fraction = len(row_list) / expected_n
    coverage_source = (
        "runner-supplied expected schedule"
        if expected_paired_games
        else "rows themselves (synthetic)"
    )
    # Prespecified safety slice (composite #570 personnel-disruption flags).
    safety_flags = [_row_slice_flags(r) for r in row_list]
    safety_mask = np.array(
        [any(bool(f[name]) for name in SAFETY_SLICE_FLAGS) for f in safety_flags], dtype=bool
    )
    safety_n = int(np.count_nonzero(safety_mask))
    ten_safety_rmse: float | None = None
    if safety_n:
        ten_pred_s, _ = _arrays(row_list, TEN_ARM)
        ten_safety_rmse = float(
            np.sqrt(np.mean((margin[safety_mask] - ten_pred_s[safety_mask]) ** 2))
        )
    gate_table: dict[str, Any] = {
        TEN_ARM: {
            "role": "incumbent_reference",
            "candidate_rmse": ten_rmse,
            "passes_all_computable_gates": False,
            "decision_reason": "incumbent_reference_not_a_candidate",
            "note": "incumbent; retained when no challenger passes",
        }
    }
    for arm in ARMS_FROZEN:
        if arm == TEN_ARM:
            continue
        con = contrasts_week[f"{arm}_minus_{TEN_ARM}"]
        ci = con.get("delta_rmse_ci95")
        cand_rmse = float(arms[arm]["margin_rmse"])
        abs_reduction = ten_rmse - cand_rmse
        rel = abs_reduction / ten_rmse if ten_rmse else None
        safety_rel: float | None = None
        if safety_n and ten_safety_rmse:
            pred_s, _ = _arrays(row_list, arm)
            cand_safety_rmse = float(
                np.sqrt(np.mean((margin[safety_mask] - pred_s[safety_mask]) ** 2))
            )
            safety_rel = (cand_safety_rmse - ten_safety_rmse) / ten_safety_rmse
        delta_ll = float(arms[arm]["win_log_loss"]) - float(arms[TEN_ARM]["win_log_loss"])
        gate = evaluate_candidate_gates(
            paired_coverage_fraction=coverage_fraction,
            relative_improvement=rel,
            absolute_reduction=abs_reduction,
            week_ci_upper=float(ci[1]) if isinstance(ci, list) else None,
            n_nonempty_weeks=n_weeks,
            delta_log_loss=delta_ll,
            mean_margin_bias=float(arms[arm]["bias_pred_minus_actual"]),
            home_win_prob_bias=float(arms[arm]["home_win_prob_bias"]),
            safety_relative_increase=safety_rel,
            safety_n=safety_n,
        )
        selectable = arm in CANDIDATE_ORDER
        entry: dict[str, Any] = {
            "candidate_rmse": cand_rmse,
            "ten_arm_rmse": ten_rmse,
            "absolute_rmse_reduction": abs_reduction,
            "delta_rmse_week": con.get("delta_rmse"),
            "delta_rmse_week_ci95": ci,
            "delta_log_loss_week": con.get("delta_log_loss"),
            "win_log_loss": arms[arm]["win_log_loss"],
            "ten_arm_win_log_loss": arms[TEN_ARM]["win_log_loss"],
            "mean_margin_bias": arms[arm]["bias_pred_minus_actual"],
            "home_win_prob_bias": arms[arm]["home_win_prob_bias"],
            "safety_slice_ten_arm_rmse": ten_safety_rmse,
            "safety_slice_relative_increase": safety_rel,
            "selectable": selectable,
            **gate,
        }
        if not selectable:
            entry["note"] = NON_SELECTABLE_REASONS.get(arm, "reported arm only; never selectable")
        gate_table[arm] = entry
    selection = select_from_gates(gate_table)
    verdict = {
        "selected_candidate": selection["selected_candidate"],
        "retained_reference": TEN_ARM,
        "reproduction_status": REPRODUCTION_STATUS,
        "adoption_claim": False,
        "gate4_independent_reproduction": REPRODUCTION_STATUS,
        "paired_coverage_fraction": coverage_fraction,
        "paired_coverage_denominator": expected_n,
        "paired_coverage_numerator": int(len(row_list)),
        "paired_coverage_source": coverage_source,
        "safety_slice_n": safety_n,
        "safety_slice_definition": SAFETY_SLICE_DEFINITION,
        "basis": (
            "contract gates in decision order (coverage>=95%, >=20 nonempty weeks, "
            "relative>=1% + absolute>=0.05pts, logloss degradation<=0.001, "
            "|margin bias|<=1pt, |prob bias|<=0.02, safety-slice<=2% relative "
            "increase, week CI upper<0) on the retrospective common set; "
            "independent reproduction pending, so no adoption claim is made"
        ),
        **selection,
    }
    return {
        "primary_metric": PRIMARY_METRIC,
        "dependent_note": "deltas are candidate minus ten-arm; negative favours the candidate",
        "n_games": int(len(row_list)),
        "n_nonempty_weeks": int(n_weeks),
        "weeks": sorted(set(weeks)),
        "seasons": {
            str(s): int(sum(1 for r in row_list if int(r.season) == s))
            for s in sorted({int(r.season) for r in row_list})
        },
        "n_playoff_games": int(sum(1 for r in row_list if r.playoff)),
        "arms": arms,
        "contrasts_vs_ten_arm_week_primary": contrasts_week,
        "contrasts_vs_ten_arm_game_sensitivity": contrasts_game,
        "matchup_simulated_minus_direct_game_trained": {
            "week": matchup_week,
            "game": matchup_game,
            "role": "reported_only_not_a_gate",
        },
        "total_points": _total_block(row_list),
        "gate_table": gate_table,
        "selection": verdict,
        "slices": _slice_block(row_list),
        "bootstrap": {"draws": int(draws), "seed": int(seed), "week_cluster_primary": True},
        "paired_coverage_fraction": coverage_fraction,
        "paired_coverage_numerator": int(len(row_list)),
        "paired_coverage_denominator": expected_n,
        "paired_coverage_source": coverage_source,
        "frozen_rule": {
            "primary_metric": PRIMARY_METRIC,
            "min_coverage_fraction": MIN_COVERAGE_FRACTION,
            "min_relative_improvement": MIN_REL_IMPROVEMENT,
            "min_absolute_rmse_reduction": MIN_ABSOLUTE_RMSE_REDUCTION,
            "min_nonempty_weeks": MIN_NONEMPTY_WEEKS,
            "max_logloss_degradation": MAX_LOGLOSS_DEGRADATION,
            "max_abs_mean_margin_error": MAX_ABS_MEAN_MARGIN_ERROR,
            "max_abs_home_win_prob_bias": MAX_ABS_HOME_WIN_PROB_BIAS,
            "max_safety_slice_rel_increase": MAX_SAFETY_SLICE_REL_INCREASE,
            "safety_slice_definition": SAFETY_SLICE_DEFINITION,
            "candidate_order": list(CANDIDATE_ORDER),
            "bootstrap_seed": BOOTSTRAP_SEED,
            "bootstrap_draws": BOOTSTRAP_DRAWS,
            "sim_draws_per_game": SIM_DRAWS_PER_GAME,
            "sim_max_games": SIM_MAX_GAMES,
            "actual_used": {
                "bootstrap_draws": int(draws),
                "bootstrap_seed": int(seed),
                "sim_draws_per_game": int(sim_draws_used),
                "sim_max_games": int(sim_max_games_used),
            },
            "overrides_vs_frozen_constants": {
                "bootstrap_draws": bool(int(draws) != BOOTSTRAP_DRAWS),
                "bootstrap_seed": bool(int(seed) != BOOTSTRAP_SEED),
                "sim_draws_per_game": bool(int(sim_draws_used) != SIM_DRAWS_PER_GAME),
                "sim_max_games": bool(int(sim_max_games_used) != SIM_MAX_GAMES),
            },
        },
    }


INPUT_PROVENANCE: dict[str, dict[str, str]] = {
    TEN_ARM: {
        "minutes": "#536 replay projected minutes (strictly-earlier last-10 box)",
        "pace": "frozen #536 constant pace absorbed in heads",
        "home": "frozen head intercept (simulated arm gets no separate home term)",
        "personnel": "frozen per-arm ratings in the #536 replay",
    },
    DIRECT_GAME: {
        "minutes": "same projected minutes as the #536 replay (project_minutes)",
        "pace": "none (learned slot slope absorbs pace)",
        "home": "learned intercept is the home term (weekly ridge, frozen)",
        "personnel": "#548 net ratings at the strictly-earlier origin",
    },
    DIRECT_POSSESSION: {
        "minutes": "same projected minutes as the #536 replay",
        "pace": "#553 dated pace_candidate at origin",
        "home": "none (#548 intercept cancels in home-minus-away)",
        "personnel": "#548 net ratings at the strictly-earlier origin",
    },
    SIMULATED: {
        "minutes": "#567 sampled/expected rotations centred on the expected rotation",
        "pace": "own pace draws Normal(#553 rolling_team mean, pace_sd) per game",
        "home": "no additive home term (team rates only, #568 design)",
        "personnel": "no #548 join on the real slice; centred deltas identically 0 (#568 v1 CLI)",
    },
    TEAM_DAILY: {
        "minutes": "#536 replay projected minutes",
        "pace": "frozen #536 constant pace absorbed in the head",
        "home": "frozen head probabilities",
        "personnel": "rolling team form (no player ratings)",
    },
    MINUTES_CONTROL: {
        "minutes": "same projected minutes as every direct arm (matched minutes)",
        "pace": "#553 dated pace_candidate at origin",
        "home": "none (possession form; intercept cancels)",
        "personnel": "#548 prior-only leg at the strictly-earlier origin (matched-minutes control)",
    },
    MINUTES_CONTROL_TRAINED: {
        "minutes": "same projected minutes as every direct arm (matched minutes)",
        "pace": "none (learned slot slope absorbs pace)",
        "home": "learned intercept is the home term (weekly ridge, frozen)",
        "personnel": "#548 prior-only leg at origin (like-for-like trained control)",
    },
}


# --- real-data runner (lazy heavy imports inside; core stays FS-free) ------------


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
        return digest.hexdigest()


def _sim_forecasts_and_rows(
    games: Sequence[CalibrationGame],
    per_game_configs: Mapping[str, SimulationConfig],
    *,
    n_draws: int,
    seed: int,
) -> tuple[
    dict[int, SimForecast], dict[int, float], dict[int, float], dict[int, float], dict[str, Any]
]:
    """Run #568 calibration grouped by rotation mode; return arm-ready summaries."""
    sampled = [g for g in games if per_game_configs[g.game.game_id].rotation_mode == "sampled"]
    expected = [g for g in games if per_game_configs[g.game.game_id].rotation_mode != "sampled"]
    parts: list[dict[str, Any]] = []
    if sampled:
        cond = per_game_configs[sampled[0].game.game_id].rotation_cond_sigma
        parts.append(
            calibrate_games(
                sampled,
                SimulationConfig(
                    n_draws=int(n_draws),
                    seed=int(seed),
                    rotation_mode="sampled",
                    rotation_cond_sigma=cond,
                ),
            )
        )
    if expected:
        parts.append(
            calibrate_games(
                expected,
                SimulationConfig(
                    n_draws=int(n_draws), seed=int(seed) + 104729, rotation_mode="expected"
                ),
            )
        )
    merged_rows: list[dict[str, Any]] = [row for part in parts for row in part["games"]]
    merged_rows.sort(key=lambda r: str(r["game_id"]))
    # Reaggregate with #568's own single-source aggregator (same pattern as its CLI).
    from bil.models.m12_simulation import _reaggregate_calibration

    calibration = _reaggregate_calibration(merged_rows)
    sim_by_game: dict[int, SimForecast] = {}
    actual_total: dict[int, float] = {}
    actual_margin: dict[int, float] = {}
    det_total: dict[int, float] = {}
    for row in merged_rows:
        gid = int(str(row["game_id"]).strip())
        if gid in sim_by_game:
            raise ValueError(f"duplicate simulated game key {gid}")
        summary = row["sim"]
        sim_by_game[gid] = SimForecast(
            margin_mean=float(summary["margin_mean"]),
            win_prob_home=float(row["win_prob_home_sim"]),
            total_mean=float(summary["total_mean"]),
            margin_sd=float(summary["margin_sd"]),
            total_sd=float(summary["total_sd"]),
            n_succeeded=int(summary["n"]),
        )
        actual_total[gid] = float(row["actual_home"]) + float(row["actual_away"])
        actual_margin[gid] = float(row["actual_home"]) - float(row["actual_away"])
        det_total[gid] = float(row["deterministic_home"]) + float(row["deterministic_away"])
    # Analytic MCSE at the production draw count (labelled approximation of the
    # #568 mc_sensitivity bar; no extra simulations are spent here).
    mc_se = (
        float(
            np.mean(
                [
                    math.sqrt(
                        max(0.0, s.win_prob_home * (1.0 - s.win_prob_home)) / max(1, s.n_succeeded)
                    )
                    for s in sim_by_game.values()
                ]
            )
        )
        if sim_by_game
        else 0.0
    )
    verdict, reasons = verdict_from_calibration(
        calibration, {str(int(n_draws)): {"mc_se_win_prob": mc_se}}, production_draws=int(n_draws)
    )
    prov = {
        "calibration_aggregates": calibration["aggregates"],
        "provisional_verdict": verdict,
        "provisional_verdict_reasons": reasons,
        "mc_se_win_prob_analytic_mean": mc_se,
        "mc_se_analytic_note": (
            "analytic sqrt(p(1-p)/n) mean over games (no Monte Carlo sensitivity "
            "rerun here); at 1000 draws this quantity is <=0.0158<0.02 by "
            "construction, so the MCSE bar cannot fail at production draws"
        ),
        "n_failed_draws_total": int(sum(int(r["n_failed"]) for r in merged_rows)),
        "runtime_seconds_total": float(sum(float(r["runtime_seconds"]) for r in merged_rows)),
    }
    return sim_by_game, actual_total, det_total, actual_margin, prov


def run_evidence(
    *,
    data_root: Path,
    ratings_csv: Path,
    pace_csv: Path | None,
    reference_fixture: Path,
    max_sim_games: int = SIM_MAX_GAMES,
    sim_draws: int = SIM_DRAWS_PER_GAME,
    bootstrap_draws: int = BOOTSTRAP_DRAWS,
) -> dict[str, Any]:
    """Real retrospective run: #570 direct arms x expanded #568 slice, common keys."""
    from bil.models.m12_direct_margin import (
        FOLD_BY_SEASON as DIRECT_FOLD_BY_SEASON,
    )
    from bil.models.m12_direct_margin import (
        build_examples,
        load_pace_csv,
        load_ratings_csv,
        load_reference_preds,
        score_fold,
    )

    started = time.perf_counter()
    ratings = load_ratings_csv(ratings_csv)
    pace_by_game = load_pace_csv(pace_csv) if pace_csv is not None else {}
    ref_data = load_reference_preds(reference_fixture)
    regular_ref: dict[int, dict[int, Any]] = ref_data["regular_by_season"]
    reference_ids: set[int] = set()
    for table in regular_ref.values():
        reference_ids.update(int(k) for k in table)
    examples, build_counts = build_examples(data_root, ratings, pace_by_game, reference_ids)
    margin_by_game: dict[int, float] = ref_data["margin_by_game"]
    for e in examples:
        ref_margin = margin_by_game[e.game_id]
        if abs(ref_margin - e.margin) > 1e-9:
            raise ValueError(
                f"margin mismatch for game {e.game_id}: {e.margin} vs fixture {ref_margin}"
            )
    direct_counts = {
        str(season): int(sum(1 for e in examples if e.season == season))
        for season in (2023, 2024, 2025)
    }
    gold_examples = [e for e in examples if e.season in (2023, 2024)]
    # Score the simulation-season fold (weights frozen weekly on the matured pool).
    eval_ex = [e for e in examples if e.season == SIM_SEASON]
    pool_ex = [e for e in examples if e.season <= SIM_SEASON]
    score = score_fold(eval_ex, pool_ex, regular_ref[SIM_SEASON], draws=int(bootstrap_draws))
    # Expanded #568 slice (walk-forward events, frozen stride selection).
    games, load_info, per_game_configs = load_real_calibration_games(
        data_root,
        max_games=int(max_sim_games),
        panel_games=2460,
        event_mode="walk_forward",
        season=SIM_SEASON,
        prior_season=SIM_SEASON - 1,
    )
    if not games:
        raise ValueError("simulation loader produced no eligible games")
    (
        sim_by_game,
        actual_total_by_game,
        det_total_by_game,
        actual_margin_by_game,
        sim_prov,
    ) = _sim_forecasts_and_rows(games, per_game_configs, n_draws=int(sim_draws), seed=SIM_SEED)
    # Fail-closed label cross-check: realised margins from the simulation
    # loader must equal the direct labels exactly on every shared key.
    example_by_id = {int(e.game_id): e for e in examples}
    for gid, sim_margin_actual in actual_margin_by_game.items():
        direct_ex = example_by_id.get(gid)
        if direct_ex is not None and abs(float(sim_margin_actual) - float(direct_ex.margin)) > 1e-9:
            raise ValueError(
                f"actual margin mismatch for game {gid}: sim loader {sim_margin_actual} "
                f"vs direct {direct_ex.margin}"
            )
    rows, align_counts = assemble_common_rows(
        score, sim_by_game, actual_total_by_game, det_total_by_game
    )
    direct_eval_n = len(eval_ex)
    core = score_common_rows(
        rows,
        draws=int(bootstrap_draws),
        seed=BOOTSTRAP_SEED,
        expected_paired_games=direct_eval_n,
        sim_draws_used=int(sim_draws),
        sim_max_games_used=int(max_sim_games),
    )
    gold_n = len(gold_examples)
    coverage = {
        "direct_games_by_season": direct_counts,
        "direct_gold_pooled_games": int(gold_n),
        "direct_eval_season_games": int(direct_eval_n),
        "sim_eligible_games": int(load_info.get("eligible_games", 0)),
        "sim_selected_games_requested": int(max_sim_games),
        "sim_selected_games": int(len(sim_by_game)),
        "common_games": int(len(rows)),
        "common_pct_of_direct_eval_season": (
            100.0 * len(rows) / direct_eval_n if direct_eval_n else None
        ),
        "common_pct_of_direct_gold_pooled": 100.0 * len(rows) / gold_n if gold_n else None,
        "common_pct_of_sim_selected": (
            100.0 * len(rows) / len(sim_by_game) if sim_by_game else None
        ),
        "paired_coverage_fraction_of_expected_schedule": (
            len(rows) / direct_eval_n if direct_eval_n else None
        ),
        "paired_coverage_gate_threshold": MIN_COVERAGE_FRACTION,
        "paired_coverage_gate_passes": bool(
            direct_eval_n and (len(rows) / direct_eval_n) >= MIN_COVERAGE_FRACTION
        ),
        "label": (
            "common set = expanded #568 stride slice (Gold 2024-25 only) intersected "
            "with #570 keys; Gold 2023-24 and Silver 2025-26 have no simulated "
            "forecasts in this run and are labelled n/a, never silently dropped"
        ),
    }
    aggregate = sim_prov.get("calibration_aggregates", {})
    joint = aggregate.get("joint_variance", {}) if isinstance(aggregate, Mapping) else {}
    coupling = {
        "mean_corr_home_away_sim": joint.get("mean_corr_home_away_sim"),
        "realised_corr_home_away": joint.get("realised_corr_home_away"),
        "note": (
            "inherited #568 B2 diagnosis: per-team marginals are right while the "
            "shared coupling is too weak (sim +0.182 vs realised +0.451 on the "
            "#568 40-game slice); recomputed on this expanded slice here"
        ),
    }
    runtime = time.perf_counter() - started
    evidence: dict[str, Any] = {
        "version": VERSION,
        "evidence_label": EVIDENCE_LABEL,
        "evidence_note": (
            "Retrospective replay only. Gold previously inspected; Silver "
            "development-exposed (no simulated forecasts this run). The ten-arm "
            "comparator is the frozen #536 replay qualified retrospective_only "
            "by #541. No prospective claim; gate 4 (independent reproduction) "
            "is pending_external_reproduction."
        ),
        "frozen_selection_rule": core["frozen_rule"],
        "input_provenance_table": INPUT_PROVENANCE,
        "single_counting": (
            "simulated margin = mean of its own draws exactly; never blended with "
            "direct forecasts; no home/pace/personnel benefit added twice"
        ),
        "coverage": coverage,
        "align_counts": align_counts,
        "direct_build_counts": build_counts,
        "sim_load_info": load_info,
        "sim_provisional": sim_prov,
        "sim_coupling_diagnostic": coupling,
        "sim_configuration": {
            "season": SIM_SEASON,
            "prior_season_shooting": SIM_SEASON - 1,
            "draws_per_game": int(sim_draws),
            "seed": SIM_SEED,
            "max_games_stride": int(max_sim_games),
            "event_mode": "walk_forward (#555 .control channels)",
            "pace_source": "#553 rolling_team arm with per-game pace_sd; sim draws pace per game",
            "effects_source": "none joined (#568 v1 CLI behaviour); personnel deltas 0 on real slice",
            "rotation_cond_sigma_note": (
                "inherited #567 panel conditional sigma pooled from 2024-25 train "
                "residuals (load_info panel_info); possible in-season leakage "
                "relative to early games; out of scope here"
            ),
            "rotation_cond_sigma_used": (
                load_info.get("panel_info", {}).get("cond_sigma_from_train_residuals")
                if isinstance(load_info.get("panel_info"), Mapping)
                else None
            ),
        },
        "frozen_rule_deviation": {
            "bootstrap_draws_used": int(bootstrap_draws),
            "bootstrap_draws_frozen": BOOTSTRAP_DRAWS,
            "sim_draws_used": int(sim_draws),
            "sim_draws_frozen": SIM_DRAWS_PER_GAME,
            "max_sim_games_used": int(max_sim_games),
            "max_sim_games_frozen": SIM_MAX_GAMES,
            "any_override": bool(
                int(bootstrap_draws) != BOOTSTRAP_DRAWS
                or int(sim_draws) != SIM_DRAWS_PER_GAME
                or int(max_sim_games) != SIM_MAX_GAMES
            ),
            "note": "flagged true whenever CLI values differ from the frozen constants; core frozen_rule records the same actuals",
        },
        "core": core,
        "headline": {
            "selection": core["selection"],
            "arms_rmse_logloss": {
                arm: {
                    "margin_rmse": arms_entry.get("margin_rmse"),
                    "win_log_loss": arms_entry.get("win_log_loss"),
                    "margin_mae": arms_entry.get("margin_mae"),
                    "bias": arms_entry.get("bias_pred_minus_actual"),
                    "n": arms_entry.get("n"),
                }
                for arm, arms_entry in core["arms"].items()
            },
            "contrasts_vs_ten_arm_week": {
                key: {
                    "delta_rmse": v.get("delta_rmse"),
                    "delta_rmse_ci95": v.get("delta_rmse_ci95"),
                    "delta_log_loss": v.get("delta_log_loss"),
                }
                for key, v in core["contrasts_vs_ten_arm_week_primary"].items()
            },
        },
        "inputs": {
            "ratings_csv": {"path": str(ratings_csv), "sha256": _sha256_file(ratings_csv)},
            "pace_csv": (
                {"path": str(pace_csv), "sha256": _sha256_file(pace_csv)} if pace_csv else None
            ),
            "reference_fixture": {
                "path": str(reference_fixture),
                "manifest_sha256": ref_data.get("manifest_sha256", ""),
                "ten_arm_sigma_frozen": float(ref_data.get("ten_arm_sigma", 0.0)),
            },
            "direct_fold_label_for_sim_season": DIRECT_FOLD_BY_SEASON.get(SIM_SEASON, ""),
        },
        "runtime_seconds": round(runtime, 3),
    }
    try:
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        evidence["peak_memory_bytes"] = int(peak if sys.platform == "darwin" else peak * 1024)
    except (ValueError, OSError):
        evidence["peak_memory_bytes"] = None
    return evidence


def _synthetic_evidence() -> dict[str, Any]:
    """Deterministic synthetic smoke evidence (no data files read)."""
    from datetime import timedelta

    game = synthetic_game_input()
    cfg = SimulationConfig(n_draws=200, seed=SIM_SEED, rotation_mode="expected")
    result = simulate_games(game, cfg)
    fixture_summary = summarize_result(result).to_dict()
    det = deterministic_game(game)
    rows: list[CommonRow] = []
    for i in range(84):  # 12 weeks x 7 games
        day = date(2024, 10, 21) + timedelta(days=i)
        margin = float(((i * 7) % 31) - 15) + (2.0 if i % 3 == 0 else -1.0)
        if margin == 0.0:
            margin = 3.0
        sim_mean = margin + 1.5
        forecasts = {
            TEN_ARM: ArmForecast(margin + 0.5, float(win_prob(np.array([margin + 0.5]), 13.5)[0])),
            DIRECT_GAME: ArmForecast(
                margin - 0.25, float(win_prob(np.array([margin - 0.25]), 13.5)[0])
            ),
            DIRECT_POSSESSION: ArmForecast(margin, float(win_prob(np.array([margin]), 13.5)[0])),
            SIMULATED: ArmForecast(
                sim_mean, float(win_prob(np.array([sim_mean]), 13.5)[0]), 220.0 + margin
            ),
            TEAM_DAILY: ArmForecast(
                margin + 1.0, float(win_prob(np.array([margin + 1.0]), 13.5)[0])
            ),
            MINUTES_CONTROL: ArmForecast(
                margin + 6.0, float(win_prob(np.array([margin + 6.0]), 13.5)[0])
            ),
            MINUTES_CONTROL_TRAINED: ArmForecast(
                margin + 5.0, float(win_prob(np.array([margin + 5.0]), 13.5)[0])
            ),
        }
        rows.append(
            CommonRow(
                game_id=900000 + i,
                season=2024,
                day=day,
                playoff=False,
                margin=margin,
                total=220.0 + margin,
                forecasts=forecasts,
                extra_totals={"deterministic_556": float(det.total)},
            )
        )
    core = score_common_rows(rows, draws=2000, seed=BOOTSTRAP_SEED)
    return {
        "version": VERSION,
        "evidence_label": EVIDENCE_LABEL,
        "synthetic_only": True,
        "note": "synthetic smoke only; no real-data claim",
        "sim_fixture_summary": fixture_summary,
        "deterministic_556_total_fixture": float(det.total),
        "core": core,
        "input_provenance_table": INPUT_PROVENANCE,
    }


def _validate_output(output: Path) -> Path:
    resolved = output.resolve()
    if resolved.exists():
        raise FileExistsError(f"refusing to overwrite evidence {resolved}")
    temp_roots = {
        Path(tempfile.gettempdir()).resolve(),
        Path("/tmp").resolve(),
        Path("/private/tmp").resolve(),
    }
    if not any(resolved.is_relative_to(root) for root in temp_roots):
        raise ValueError("evidence output must be under a temp directory (/tmp)")
    for parent in Path(__file__).resolve().parents:
        if (parent / "pyproject.toml").is_file():
            if resolved.is_relative_to(parent):
                raise ValueError("evidence output must be outside the repository (use /tmp)")
            break
    return resolved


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
    parser.add_argument("--max-sim-games", type=int, default=SIM_MAX_GAMES)
    parser.add_argument("--sim-draws", type=int, default=SIM_DRAWS_PER_GAME)
    parser.add_argument("--bootstrap-draws", type=int, default=BOOTSTRAP_DRAWS)
    parser.add_argument("--synthetic-only", action="store_true")
    args = parser.parse_args(argv)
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
            max_sim_games=int(args.max_sim_games),
            sim_draws=int(args.sim_draws),
            bootstrap_draws=int(args.bootstrap_draws),
        )
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8") as handle:
        json.dump(evidence, handle, indent=2, sort_keys=True)
        handle.write("\n")
    selection: Any = None
    if isinstance(evidence.get("core"), dict):
        selection = evidence["core"].get("selection", {}).get("selected_candidate")
    size = output.stat().st_size
    print(
        json.dumps(
            {
                "version": evidence.get("version"),
                "selected_candidate": selection,
                "evidence_bytes": int(size),
                "output": str(output),
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
