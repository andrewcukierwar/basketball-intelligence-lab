"""Direct future-margin model from #548 ratings, isolated vs the ten-arm reference (#570).

Retrospective replay only (development evidence; Gold 2023-25 previously
inspected, Silver 2025-26 development-exposed). No prospective claim is made
anywhere in this module: the ten-arm comparator is the frozen #536 replay,
which #541 qualified as ``retrospective_only`` for nine arms.

Scheme (lead-frozen for #570; see ``docs/research/m12-direct-margin-issue-570.md``):

* One training/scoring example per regular-season game. Features are the
  minutes-weighted #548 net-rating difference (slot-sum scale, below) at the
  game origin (strictly-earlier #548 ratings), the same projected-minutes
  aggregates for every direct arm, and a home indicator (constant 1 for a
  home-minus-away margin, so it is absorbed by the intercept). Pace enters
  asymmetrically by design: only the two possession-form arms
  (``direct_possession`` and the possession-form minutes control) use the
  #553 dated per-game pace forecast; the game-trained arms use no pace
  (their slope is learned on slot diffs), and the ten-arm/team_daily
  reference arms use the frozen #536 constant pace absorbed in their heads.
  Rest/travel are *not* joined in this runner: the game-context ledger was
  not consumed, so every direct arm uses home only (stated, not silent).
* Label = realized home-minus-away margin. A game enters a fit only after
  its label matures: ``known_ord = day_ord + 1`` must be strictly before the
  fit checkpoint ordinal.
* Two frozen weight sets per weekly checkpoint (Monday-week cadence, first
  game date of each Eastern week in the eval season, mirroring #548):
  (1) possession-trained -- #548's own aggregation with no game-level refit;
  (2) game-trained -- ridge of margin on rating-diff with unpenalized
  intercept (home term), fit on the expanding pool of matured games from
  pre-seasons plus in-season games before the checkpoint, refit weekly.
  Each week's weights are frozen before that week's games are scored.
* Level reconciliation: a #548 possession prediction is
  ``I + sum(off) - sum(def)`` per 100 possessions, so the home-minus-away
  game margin per 100 is ``(home_net - away_net)`` with ``I`` cancelling
  exactly, and #548 carries no separate home coefficient. The possession
  arm therefore has intercept 0 (not an added level) and slope ``pace/100``
  applied once to the slot-sum net diff. No scoring benefit is ever added
  twice: every direct prediction has the single-counting form
  ``a + b * netdiff_slots + home_coef * home``.
* Arms: ``direct_possession``, ``direct_game_trained``,
  ``ten_arm_reference`` (#536 frozen replay ensemble), ``team_daily``
  (#536 projected arm), ``minutes_matched_control`` (possession form on
  #548 prior-only diffs; identical projected minutes/pace/home), and
  ``minutes_matched_control_trained`` (same weekly ridge/checkpoints on the
  prior-only diffs, fitted intercept/slope — the like-for-like calibrated
  control). The residual-value claim requires BOTH like-for-like contrasts
  (possession vs possession-form control AND game-trained vs game-trained
  control) to agree in sign; the older game-trained-vs-uncalibrated-control
  contrast mixes calibration value into the residual estimate and is not
  used for the verdict. Game keys are aligned fail-closed with
  ``bil.evaluation.m12_reference.align_keys``.
* Win probabilities use the frozen-sigma form of ``bil.evaluation.m11.calibrate``
  (``Phi(margin / sigma)``, clipped): direct arms use the checkpoint
  training-residual sigma frozen at fit time; the ten-arm uses the RMS of
  the 12 frozen projected head sigmas in the #536 manifest (ten arms plus
  ``team_daily`` and ``hca``; ten-arm-only RMS is also reported in the
  evidence; either is a pre-2023 development quantity, never eval outcomes);
  ``team_daily`` uses the fixture's frozen-head probabilities directly.
* Possession-key grading reuses #548's own combined/prior-only/on-court
  grading on #548 keys; there is no grading of the #548 rating against the
  ten-arm at shared possession keys in this study (disclosed gap).
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import resource
import sys
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bil.evaluation.m12_reference import align_keys
from bil.models.m12_luck import arm_metrics

VERSION = "m12-direct-margin-issue-570-v1"
EVIDENCE_LABEL = "retrospective_replay_development"
BOOTSTRAP_SEED = 535
BOOTSTRAP_DRAWS = 10_000
MIN_TRAIN_GAMES = 30
RIDGE_LAMBDA = 10.0
FALLBACK_SIGMA = 13.5
FALLBACK_PACE = 99.92825203252032  # #536 frozen pace pin (m12_reference.EXPECTED_PACE)
TEAM_MINUTES = 240.0
MIN_SIGMA = 1.0
NEW_PLAYER_SHARE_THRESHOLD = 0.20
ROOKIE_SHARE_THRESHOLD = 0.15
TRADED_MIN_PROJECTED_MINUTES = 12.0
TRADE_DEADLINES: dict[int, date] = {
    2023: date(2024, 2, 8),
    2024: date(2025, 2, 6),
    2025: date(2026, 2, 5),
}
FOLD_BY_SEASON: dict[int, str] = {
    2023: "gold_2023_24",
    2024: "gold_2024_25",
    2025: "silver_2025_26",
}
SEASON_LABELS: dict[int, str] = {
    2023: "Gold 2023-24 (previously inspected)",
    2024: "Gold 2024-25 (previously inspected)",
    2025: "Silver 2025-26 (development-exposed)",
}
DIRECT_POSSESSION = "direct_possession"
DIRECT_GAME = "direct_game_trained"
TEN_ARM = "ten_arm_reference"
TEAM_DAILY = "team_daily"
MINUTES_CONTROL = "minutes_matched_control"
MINUTES_CONTROL_TRAINED = "minutes_matched_control_trained"
ARMS: tuple[str, ...] = (
    DIRECT_POSSESSION,
    DIRECT_GAME,
    TEN_ARM,
    TEAM_DAILY,
    MINUTES_CONTROL,
    MINUTES_CONTROL_TRAINED,
)
# Primary residual-value contrasts are the two like-for-like pairs only:
# possession-form vs possession-form control, game-trained vs game-trained control.
PRIMARY_CONTRASTS: tuple[tuple[str, str], ...] = (
    (DIRECT_POSSESSION, TEN_ARM),
    (DIRECT_GAME, TEN_ARM),
    (DIRECT_POSSESSION, MINUTES_CONTROL),
    (DIRECT_GAME, MINUTES_CONTROL_TRAINED),
)

FloatArray = NDArray[np.float64]


# --- examples and the single-counting margin form -----------------------------


@dataclass(frozen=True)
class GameExample:
    """One game-keyed direct-margin example, all features known at origin."""

    game_id: int
    season: int
    day: date
    playoff: bool
    margin: float
    netdiff_slots: float
    prior_netdiff_slots: float
    pace: float
    home: float = 1.0
    cold_share: float = 0.0
    new_player_share_max: float = 0.0
    rookie_share_max: float = 0.0
    traded_rotation: bool = False
    rest_diff: float | None = None
    travel_diff: float | None = None
    fold_label: str = ""
    pace_source: str = "553_candidate"

    def __post_init__(self) -> None:
        if not np.isfinite(
            [self.margin, self.netdiff_slots, self.prior_netdiff_slots, self.pace, self.home]
        ).all():
            raise ValueError(f"game {self.game_id}: non-finite example field")
        if self.pace <= 0:
            raise ValueError(f"game {self.game_id}: pace must be positive")
        if self.home not in (0.0, 1.0):
            raise ValueError(f"game {self.game_id}: home indicator must be 0 or 1")

    @property
    def known_ord(self) -> int:
        """Label-maturity ordinal: the game is known only after ``day + 1``."""
        return self.day.toordinal() + 1


@dataclass(frozen=True)
class MarginWeights:
    """Frozen weekly weights in the single-counting form ``a + b*x + h*home``."""

    intercept: float
    slope: float
    home_coef: float = 0.0
    sigma: float = FALLBACK_SIGMA
    n_train: int = 0
    fallback: bool = False
    ridge_lambda: float = RIDGE_LAMBDA
    train_max_known_ord: int | None = None

    def __post_init__(self) -> None:
        if not np.isfinite([self.intercept, self.slope, self.home_coef, self.sigma]).all():
            raise ValueError("non-finite margin weights")
        if self.sigma < MIN_SIGMA:
            raise ValueError("weights sigma below floor")


def predict_margin(weights: MarginWeights, netdiff: float, home: float) -> float:
    """The only direct-margin prediction form: benefit enters exactly once."""
    return float(weights.intercept + weights.slope * netdiff + weights.home_coef * home)


def possession_margin(example: GameExample) -> float:
    """#548 aggregation at game level: ``(pace/100) * netdiff_slots``, no refit.

    The #548 scoring intercept cancels in the home-minus-away difference and
    #548 has no home coefficient, so the possession form has intercept 0.
    """
    return float((example.pace / 100.0) * example.netdiff_slots)


def control_margin(example: GameExample) -> float:
    """Minutes-matched control: same form/pace, prior-only net diff."""
    return float((example.pace / 100.0) * example.prior_netdiff_slots)


def minutes_weighted_netdiff(
    minutes_home: Mapping[int, float],
    minutes_away: Mapping[int, float],
    net_by_player: Mapping[int, float],
) -> tuple[float, float]:
    """Slot-sum net diff and cold (unrated) minutes share.

    Team slot sum is ``sum(minutes/48 * net)`` (five on-court slots), matching
    ``bil.evaluation.m11.game_raw`` scaling so the possession form is
    ``pace/100 * diff``. Players absent from the rating table contribute 0
    and their minutes/re480 count toward the cold share.
    """

    def team_total(minutes: Mapping[int, float]) -> tuple[float, float]:
        total = 0.0
        cold = 0.0
        for player, mins in minutes.items():
            if player in net_by_player:
                total += (mins / 48.0) * float(net_by_player[player])
            else:
                cold += mins
        return total, cold

    home_total, home_cold = team_total(minutes_home)
    away_total, away_cold = team_total(minutes_away)
    cold_share = (home_cold + away_cold) / (2.0 * TEAM_MINUTES)
    return float(home_total - away_total), float(cold_share)


# --- frozen weekly fits --------------------------------------------------------


def _eligible(
    examples: Sequence[GameExample], *, checkpoint_ord: int, eval_season: int
) -> list[GameExample]:
    """Matured regular-season examples strictly before the checkpoint."""
    return [
        e
        for e in examples
        if not e.playoff and e.season <= eval_season and e.known_ord < checkpoint_ord
    ]


def fit_game_trained(
    examples: Sequence[GameExample],
    *,
    checkpoint_ord: int,
    eval_season: int,
    ridge_lambda: float = RIDGE_LAMBDA,
    min_train: int = MIN_TRAIN_GAMES,
    feature: str = "netdiff",
) -> MarginWeights:
    """Ridge of margin on diffs (unpenalized intercept/home) on matured games.

    ``feature="netdiff"`` fits the direct arm on ``netdiff_slots``;
    ``feature="prior"`` fits the like-for-like trained control on
    ``prior_netdiff_slots`` with identical ridge/checkpoints. With fewer
    than ``min_train`` eligible games the frozen fallback is the possession
    form at the eligible-pool median pace (intercept 0), labelled
    ``fallback=True`` so early-season weeks are never mistaken for a fit.
    """
    if feature not in ("netdiff", "prior"):
        raise ValueError(f"unknown fit feature {feature!r}")
    pool = _eligible(examples, checkpoint_ord=checkpoint_ord, eval_season=eval_season)
    if len(pool) < min_train:
        slope = float(np.median([e.pace for e in pool])) / 100.0 if pool else FALLBACK_PACE / 100.0
        return MarginWeights(
            intercept=0.0,
            slope=slope,
            home_coef=0.0,
            sigma=FALLBACK_SIGMA,
            n_train=len(pool),
            fallback=True,
            ridge_lambda=float(ridge_lambda),
            train_max_known_ord=max((e.known_ord for e in pool), default=None),
        )
    x = np.array(
        [e.netdiff_slots if feature == "netdiff" else e.prior_netdiff_slots for e in pool],
        dtype=np.float64,
    )
    y = np.array([e.margin for e in pool], dtype=np.float64)
    n = float(len(pool))
    sx = float(np.sum(x))
    sy = float(np.sum(y))
    sxx = float(np.sum(x * x))
    sxy = float(np.sum(x * y))
    det = n * (sxx + float(ridge_lambda)) - sx * sx
    if not np.isfinite(det) or det <= 0:
        raise ValueError("game-trained ridge is singular on the eligible pool")
    slope = (n * sxy - sx * sy) / det
    intercept = (sy - slope * sx) / n
    resid = y - (intercept + slope * x)
    sigma = max(float(np.sqrt(np.mean(resid**2))), MIN_SIGMA)
    return MarginWeights(
        intercept=float(intercept),
        slope=float(slope),
        home_coef=0.0,
        sigma=sigma,
        n_train=len(pool),
        fallback=False,
        ridge_lambda=float(ridge_lambda),
        train_max_known_ord=max(e.known_ord for e in pool),
    )


def checkpoint_sigma(
    examples: Sequence[GameExample],
    *,
    checkpoint_ord: int,
    eval_season: int,
    form: str,
) -> float:
    """Frozen checkpoint sigma: matured-pool residual RMSE of the given form."""
    if form not in (DIRECT_POSSESSION, MINUTES_CONTROL):
        raise ValueError(f"no checkpoint-sigma form named {form!r}")
    pool = _eligible(examples, checkpoint_ord=checkpoint_ord, eval_season=eval_season)
    if len(pool) < 10:
        return FALLBACK_SIGMA
    fn = possession_margin if form == DIRECT_POSSESSION else control_margin
    resid = np.array([e.margin - fn(e) for e in pool], dtype=np.float64)
    return max(float(np.sqrt(np.mean(resid**2))), MIN_SIGMA)


def weekly_checkpoints(eval_examples: Sequence[GameExample]) -> list[tuple[int, int]]:
    """(week_monday_ord, checkpoint_ord) per Eastern week, ascending."""
    by_week: dict[int, int] = {}
    for e in eval_examples:
        monday = e.day.toordinal() - e.day.weekday()
        by_week[monday] = min(by_week.get(monday, e.day.toordinal()), e.day.toordinal())
    return sorted(by_week.items())


# --- probabilities, scoring, bootstrap ----------------------------------------


def win_prob(margin_pred: FloatArray, sigma: float) -> FloatArray:
    """Frozen-sigma home-win probability ``Phi(pred/sigma)``, clipped (m11 form)."""
    sigma_f = float(sigma)
    if not np.isfinite(sigma_f) or sigma_f <= 0:
        raise ValueError("sigma must be positive and finite")
    z = np.asarray(margin_pred, dtype=np.float64) / sigma_f
    out = np.array([0.5 * (1.0 + math.erf(float(v) / math.sqrt(2.0))) for v in z])
    clipped: FloatArray = np.clip(out, 1e-15, 1.0 - 1e-15)
    return clipped


def log_loss(y_home_win: NDArray[np.bool_], prob: FloatArray) -> float:
    p = np.clip(np.asarray(prob, dtype=np.float64), 1e-15, 1.0 - 1e-15)
    y = np.asarray(y_home_win, dtype=np.float64)
    return float(-np.mean(y * np.log(p) + (1.0 - y) * np.log(1.0 - p)))


@dataclass(frozen=True)
class ReferencePred:
    """Frozen #536 replay predictions for one game (ten-arm + team_daily)."""

    ten_arm_margin: float
    ten_arm_prob: float
    team_daily_margin: float
    team_daily_prob: float


def arm_scoring(
    margin: FloatArray, home_win: NDArray[np.bool_], pred: FloatArray, prob: FloatArray
) -> dict[str, Any]:
    err = np.asarray(pred, dtype=np.float64) - np.asarray(margin, dtype=np.float64)
    return {
        "n": int(len(err)),
        "margin_rmse": float(np.sqrt(np.mean(err**2))) if len(err) else None,
        "margin_mae": float(np.mean(np.abs(err))) if len(err) else None,
        "bias_pred_minus_actual": float(np.mean(err)) if len(err) else None,
        "win_log_loss": log_loss(home_win, prob) if len(err) else None,
    }


def calibration_bins(
    home_win: NDArray[np.bool_], prob: FloatArray, *, n_bins: int = 10
) -> list[dict[str, Any]]:
    edges = np.linspace(0.0, 1.0, n_bins + 1)
    out: list[dict[str, Any]] = []
    for i in range(n_bins):
        lo, hi = float(edges[i]), float(edges[i + 1])
        mask = (prob >= lo) & (prob < hi if i < n_bins - 1 else prob <= hi)
        n = int(np.count_nonzero(mask))
        out.append(
            {
                "bin": i,
                "lo": lo,
                "hi": hi,
                "n": n,
                "mean_prob": float(np.mean(prob[mask])) if n else None,
                "observed_home_win_rate": float(np.mean(home_win[mask])) if n else None,
            }
        )
    return out


def margin_calibration(margin: FloatArray, pred: FloatArray) -> dict[str, Any]:
    """In-slice OLS slope/intercept of actual on predicted (diagnostic only)."""
    y = np.asarray(margin, dtype=np.float64)
    p = np.asarray(pred, dtype=np.float64)
    if len(y) < 2 or float(np.var(p)) <= 0:
        return {"slope": None, "intercept": None, "n": int(len(y)), "label": "in_slice_diagnostic"}
    slope, intercept = np.polyfit(p, y, 1)
    return {
        "slope": float(slope),
        "intercept": float(intercept),
        "n": int(len(y)),
        "label": "in_slice_diagnostic_refit_on_scored_rows_never_decides",
    }


def paired_bootstrap(
    margin: FloatArray,
    home_win: NDArray[np.bool_],
    pred_a: FloatArray,
    prob_a: FloatArray,
    pred_b: FloatArray,
    prob_b: FloatArray,
    *,
    draws: int = BOOTSTRAP_DRAWS,
    seed: int = BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """Game-level paired bootstrap of delta-RMSE (primary) and delta-logloss."""
    y = np.asarray(margin, dtype=np.float64)
    n = int(len(y))
    if n == 0:
        return {"delta_rmse": None, "delta_rmse_ci95": None, "n": 0}
    pa = np.asarray(pred_a, dtype=np.float64)
    pb = np.asarray(pred_b, dtype=np.float64)

    def rmse(p: FloatArray) -> float:
        return float(np.sqrt(np.mean((y - p) ** 2)))

    def ll(prob: FloatArray) -> float:
        return log_loss(home_win, prob)

    point_rmse = rmse(pa) - rmse(pb)
    point_ll = ll(prob_a) - ll(prob_b)
    if n < 2 or draws <= 0:
        return {
            "delta_rmse": point_rmse,
            "delta_rmse_ci95": None,
            "delta_log_loss": point_ll,
            "delta_log_loss_ci95": None,
            "n": n,
            "draws": int(draws),
            "seed": int(seed),
            "cluster": "game",
        }
    rng = np.random.default_rng(int(seed))
    ea = (y - pa) ** 2
    eb = (y - pb) ** 2
    ha = np.clip(np.asarray(prob_a, dtype=np.float64), 1e-15, 1 - 1e-15)
    hb = np.clip(np.asarray(prob_b, dtype=np.float64), 1e-15, 1 - 1e-15)
    hw = np.asarray(home_win, dtype=np.float64)
    la = -(hw * np.log(ha) + (1.0 - hw) * np.log(1.0 - ha))
    lb = -(hw * np.log(hb) + (1.0 - hw) * np.log(1.0 - hb))
    boot_rmse: list[float] = []
    boot_ll: list[float] = []
    block = 1000
    done = 0
    while done < int(draws):
        take = min(block, int(draws) - done)
        idx = rng.integers(0, n, size=(take, n))
        boot_rmse.append(
            np.sqrt(np.mean(ea[idx], axis=1)) - np.sqrt(np.mean(eb[idx], axis=1))  # type: ignore[arg-type]
        )
        boot_ll.append(np.mean(la[idx], axis=1) - np.mean(lb[idx], axis=1))  # type: ignore[arg-type]
        done += take
    br = np.concatenate(boot_rmse)
    bl = np.concatenate(boot_ll)
    return {
        "delta_rmse": float(point_rmse),
        "delta_rmse_ci95": [float(v) for v in np.percentile(br, [2.5, 97.5])],
        "delta_log_loss": float(point_ll),
        "delta_log_loss_ci95": [float(v) for v in np.percentile(bl, [2.5, 97.5])],
        "n": n,
        "draws": int(draws),
        "seed": int(seed),
        "cluster": "game",
    }


def rating_grading(
    margin: FloatArray, preds: Mapping[str, FloatArray]
) -> dict[str, dict[str, Any]]:
    """Secondary level-free/calibrated grading via the #547 ``arm_metrics`` pattern."""
    return {
        name: arm_metrics(np.asarray(margin, dtype=np.float64), np.asarray(p, dtype=np.float64))
        for name, p in preds.items()
    }


# --- fold scoring ---------------------------------------------------------------


@dataclass(frozen=True)
class FoldScore:
    examples: tuple[GameExample, ...]
    preds: dict[str, FloatArray]
    probs: dict[str, FloatArray]
    checkpoints: tuple[dict[str, Any], ...]

    @property
    def margin(self) -> FloatArray:
        return np.array([e.margin for e in self.examples], dtype=np.float64)

    @property
    def home_win(self) -> NDArray[np.bool_]:
        return np.array([e.margin > 0 for e in self.examples], dtype=bool)


def score_fold(
    eval_examples: Sequence[GameExample],
    pool_examples: Sequence[GameExample],
    reference: Mapping[int, ReferencePred],
    *,
    draws: int = BOOTSTRAP_DRAWS,
    seed: int = BOOTSTRAP_SEED,
) -> FoldScore:
    """Score one eval season; game-trained weights refit weekly on matured pool only."""
    if not eval_examples:
        raise ValueError("empty eval fold")
    eval_season = int(eval_examples[0].season)
    if any(e.season != eval_season or e.playoff for e in eval_examples):
        raise ValueError("eval fold must be one regular season")
    expected = [e.game_id for e in eval_examples]
    positions = align_keys(expected, list(reference.keys()))
    ref_list = [
        reference[key] for key in np.asarray(list(reference.keys()), dtype=object)[positions]
    ]
    ordered = sorted(eval_examples, key=lambda e: (e.day, e.game_id))
    # Re-align reference rows to the deterministic example order.
    ref_by_game = {e.game_id: r for e, r in zip(eval_examples, ref_list, strict=True)}
    examples = ordered
    n = len(examples)
    preds: dict[str, FloatArray] = {arm: np.full(n, np.nan) for arm in ARMS}
    probs: dict[str, FloatArray] = {arm: np.full(n, np.nan) for arm in ARMS}
    checkpoints: list[dict[str, Any]] = []
    week_of = {e.game_id: e.day.toordinal() - e.day.weekday() for e in examples}
    for week_monday, checkpoint_ord in weekly_checkpoints(examples):
        idx = [i for i, e in enumerate(examples) if week_of[e.game_id] == week_monday]
        weights = fit_game_trained(
            pool_examples, checkpoint_ord=checkpoint_ord, eval_season=eval_season
        )
        weights_ctrl = fit_game_trained(
            pool_examples, checkpoint_ord=checkpoint_ord, eval_season=eval_season, feature="prior"
        )
        sigma_poss = checkpoint_sigma(
            pool_examples,
            checkpoint_ord=checkpoint_ord,
            eval_season=eval_season,
            form=DIRECT_POSSESSION,
        )
        sigma_ctrl = checkpoint_sigma(
            pool_examples,
            checkpoint_ord=checkpoint_ord,
            eval_season=eval_season,
            form=MINUTES_CONTROL,
        )
        checkpoints.append(
            {
                "week_monday": date.fromordinal(int(week_monday)).isoformat(),
                "checkpoint_date": date.fromordinal(int(checkpoint_ord)).isoformat(),
                "game_trained_intercept": float(weights.intercept),
                "game_trained_slope": float(weights.slope),
                "game_trained_home_coef": float(weights.home_coef),
                "game_trained_sigma": float(weights.sigma),
                "game_trained_n_train": int(weights.n_train),
                "game_trained_fallback_possession_form": bool(weights.fallback),
                "game_trained_ridge_lambda": float(weights.ridge_lambda),
                "game_trained_train_max_known_ord": weights.train_max_known_ord,
                "possession_sigma_frozen": float(sigma_poss),
                "control_sigma_frozen": float(sigma_ctrl),
                "control_trained_intercept": float(weights_ctrl.intercept),
                "control_trained_slope": float(weights_ctrl.slope),
                "control_trained_sigma": float(weights_ctrl.sigma),
                "control_trained_n_train": int(weights_ctrl.n_train),
                "control_trained_fallback_possession_form": bool(weights_ctrl.fallback),
                "possession_form": "pace/100 * netdiff_slots (intercept cancels; no refit)",
            }
        )
        for i in idx:
            e = examples[i]
            preds[DIRECT_POSSESSION][i] = possession_margin(e)
            preds[MINUTES_CONTROL][i] = control_margin(e)
            preds[DIRECT_GAME][i] = predict_margin(weights, e.netdiff_slots, e.home)
            preds[MINUTES_CONTROL_TRAINED][i] = predict_margin(
                weights_ctrl, e.prior_netdiff_slots, e.home
            )
            probs[DIRECT_POSSESSION][i] = float(
                win_prob(np.array([preds[DIRECT_POSSESSION][i]]), sigma_poss)[0]
            )
            probs[MINUTES_CONTROL][i] = float(
                win_prob(np.array([preds[MINUTES_CONTROL][i]]), sigma_ctrl)[0]
            )
            probs[DIRECT_GAME][i] = float(
                win_prob(np.array([preds[DIRECT_GAME][i]]), weights.sigma)[0]
            )
            probs[MINUTES_CONTROL_TRAINED][i] = float(
                win_prob(np.array([preds[MINUTES_CONTROL_TRAINED][i]]), weights_ctrl.sigma)[0]
            )
            ref = ref_by_game[e.game_id]
            preds[TEN_ARM][i] = ref.ten_arm_margin
            preds[TEAM_DAILY][i] = ref.team_daily_margin
            probs[TEN_ARM][i] = ref.ten_arm_prob
            probs[TEAM_DAILY][i] = ref.team_daily_prob
    for arm in ARMS:
        if not np.isfinite(preds[arm]).all() or not np.isfinite(probs[arm]).all():
            raise ValueError(f"{arm}: incomplete fold predictions")
    return FoldScore(tuple(examples), preds, probs, tuple(checkpoints))


def _contrast_block(
    score: FoldScore,
    margin: FloatArray,
    home_win: NDArray[np.bool_],
    pred_a: FloatArray,
    prob_a: FloatArray,
    pred_b: FloatArray,
    prob_b: FloatArray,
    *,
    draws: int,
    seed: int,
) -> dict[str, Any]:
    return paired_bootstrap(
        margin, home_win, pred_a, prob_a, pred_b, prob_b, draws=draws, seed=seed
    )


def fold_summary(
    score: FoldScore, *, draws: int = BOOTSTRAP_DRAWS, seed: int = BOOTSTRAP_SEED
) -> dict[str, Any]:
    margin, home_win = score.margin, score.home_win
    arms = {
        arm: {
            **arm_scoring(margin, home_win, score.preds[arm], score.probs[arm]),
            "calibration_bins": calibration_bins(home_win, score.probs[arm]),
            "margin_calibration_in_slice_diagnostic": margin_calibration(margin, score.preds[arm]),
        }
        for arm in ARMS
    }
    contrasts = {}
    for cand, ctrl in PRIMARY_CONTRASTS:
        contrasts[f"{cand}_minus_{ctrl}"] = _contrast_block(
            score,
            margin,
            home_win,
            score.preds[cand],
            score.probs[cand],
            score.preds[ctrl],
            score.probs[ctrl],
            draws=draws,
            seed=seed,
        )
    return {
        "season": int(score.examples[0].season),
        "label": SEASON_LABELS.get(int(score.examples[0].season), ""),
        "n_games": int(len(margin)),
        "arms": arms,
        "contrasts_primary_delta_rmse": contrasts,
        "rating_grading_secondary_game_keys": rating_grading(margin, score.preds),
        "checkpoints": list(score.checkpoints),
    }


def pooled_summary(
    scores: Sequence[FoldScore], *, draws: int = BOOTSTRAP_DRAWS, seed: int = BOOTSTRAP_SEED
) -> dict[str, Any]:
    margin = np.concatenate([s.margin for s in scores])
    home_win = np.concatenate([s.home_win for s in scores])
    preds = {arm: np.concatenate([s.preds[arm] for s in scores]) for arm in ARMS}
    probs = {arm: np.concatenate([s.probs[arm] for s in scores]) for arm in ARMS}
    contrasts = {}
    for cand, ctrl in PRIMARY_CONTRASTS:
        contrasts[f"{cand}_minus_{ctrl}"] = paired_bootstrap(
            margin,
            home_win,
            preds[cand],
            probs[cand],
            preds[ctrl],
            probs[ctrl],
            draws=draws,
            seed=seed,
        )
    return {
        "n_games": int(len(margin)),
        "arms": {arm: arm_scoring(margin, home_win, preds[arm], probs[arm]) for arm in ARMS},
        "contrasts_primary_delta_rmse": contrasts,
        "rating_grading_secondary_game_keys": rating_grading(margin, preds),
    }


# --- slices -----------------------------------------------------------------------


def example_slices(example: GameExample) -> dict[str, bool]:
    deadline = TRADE_DEADLINES.get(example.season)
    return {
        # Exposure: team(s) with many new-to-team rotation minutes this season.
        "exposure_new_players": bool(example.new_player_share_max >= NEW_PLAYER_SHARE_THRESHOLD),
        "trades_after_deadline": bool(
            example.traded_rotation and deadline is not None and example.day >= deadline
        ),
        # Rookies: debut-season rotation share.
        "rookies_debut_heavy": bool(example.rookie_share_max >= ROOKIE_SHARE_THRESHOLD),
        "playoffs": bool(example.playoff),
    }


SLICE_NAMES: tuple[str, ...] = (
    "exposure_new_players",
    "trades_after_deadline",
    "rookies_debut_heavy",
    "playoffs",
)


def slice_summary(
    examples: Sequence[GameExample],
    preds: Mapping[str, FloatArray],
    probs: Mapping[str, FloatArray],
    *,
    draws: int = BOOTSTRAP_DRAWS,
    seed: int = BOOTSTRAP_SEED,
    min_games_for_ci: int = 30,
) -> dict[str, Any]:
    margin_all = np.array([e.margin for e in examples], dtype=np.float64)
    home_win_all = np.array([e.margin > 0 for e in examples], dtype=bool)
    out: dict[str, Any] = {}
    for name in SLICE_NAMES:
        mask = np.array([example_slices(e)[name] for e in examples], dtype=bool)
        n = int(np.count_nonzero(mask))
        entry: dict[str, Any] = {"n": n, "n_total": int(len(examples))}
        if n == 0:
            entry["arms"] = {}
            entry["contrasts"] = {}
            out[name] = entry
            continue
        m, hw = margin_all[mask], home_win_all[mask]
        entry["arms"] = {
            arm: arm_scoring(m, hw, np.asarray(preds[arm])[mask], np.asarray(probs[arm])[mask])
            for arm in ARMS
            if arm in preds
        }
        entry["contrasts"] = {}
        use_draws = int(draws) if n >= int(min_games_for_ci) else 0
        for cand, ctrl in (
            (DIRECT_GAME, TEN_ARM),
            (DIRECT_POSSESSION, TEN_ARM),
            (DIRECT_POSSESSION, MINUTES_CONTROL),
            (DIRECT_GAME, MINUTES_CONTROL_TRAINED),
        ):
            if cand in preds and ctrl in preds:
                entry["contrasts"][f"{cand}_minus_{ctrl}"] = paired_bootstrap(
                    m,
                    hw,
                    np.asarray(preds[cand])[mask],
                    np.asarray(probs[cand])[mask],
                    np.asarray(preds[ctrl])[mask],
                    np.asarray(probs[ctrl])[mask],
                    draws=use_draws,
                    seed=seed,
                )
        out[name] = entry
    return out


def verdicts_from_summaries(
    gold_summaries: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    """Per-fold falsification verdicts on Gold (Silver decides nothing)."""
    per_fold: dict[str, Any] = {}
    for label, summary in gold_summaries.items():
        contrasts = summary.get("contrasts_primary_delta_rmse", {})
        entry: dict[str, Any] = {}
        for key in ("direct_game_trained_minus_ten_arm_reference",):
            con = contrasts.get(key, {})
            ci = con.get("delta_rmse_ci95")
            entry[key] = {
                "delta_rmse": con.get("delta_rmse"),
                "delta_rmse_ci95": ci,
                "game_trained_supported": bool(
                    isinstance(con.get("delta_rmse"), float)
                    and con["delta_rmse"] < 0
                    and isinstance(ci, list)
                    and float(ci[1]) < 0
                ),
            }

        def _supported(key: str) -> bool:
            con = contrasts.get(key, {})
            ci = con.get("delta_rmse_ci95")
            return bool(
                isinstance(con.get("delta_rmse"), float)
                and con["delta_rmse"] < 0
                and isinstance(ci, list)
                and float(ci[1]) < 0
            )

        poss_ctrl = contrasts.get("direct_possession_minus_minutes_matched_control", {})
        game_ctrl = contrasts.get("direct_game_trained_minus_minutes_matched_control_trained", {})
        # Residual value requires BOTH like-for-like contrasts to agree in sign
        # (delta < 0 with 95% CI upper bound < 0): possession-form vs
        # possession-form control AND game-trained vs game-trained control.
        entry["direct_possession_minus_minutes_matched_control"] = {
            "delta_rmse": poss_ctrl.get("delta_rmse"),
            "delta_rmse_ci95": poss_ctrl.get("delta_rmse_ci95"),
            "supported": _supported("direct_possession_minus_minutes_matched_control"),
        }
        entry["direct_game_trained_minus_minutes_matched_control_trained"] = {
            "delta_rmse": game_ctrl.get("delta_rmse"),
            "delta_rmse_ci95": game_ctrl.get("delta_rmse_ci95"),
            "supported": _supported("direct_game_trained_minus_minutes_matched_control_trained"),
        }
        entry["residual_value_supported"] = bool(
            entry["direct_possession_minus_minutes_matched_control"]["supported"]
            and entry["direct_game_trained_minus_minutes_matched_control_trained"]["supported"]
        )
        per_fold[label] = entry
    all_supported = bool(per_fold) and all(
        v["direct_game_trained_minus_ten_arm_reference"]["game_trained_supported"]
        for v in per_fold.values()
    )
    return {
        "per_fold": per_fold,
        "overall_vs_ten_arm": (
            "game_trained_beats_ten_arm_each_gold_fold_development_replay"
            if all_supported
            else "retain_ten_arm_reference_where_game_tuning_does_not_beat_it"
        ),
        "basis": (
            "Gold folds only (previously inspected development evidence); Silver "
            "2025-26 is development-exposed and decides nothing. A margin gain "
            "cannot establish superior player attribution."
        ),
        "residual_value_rule": (
            "residual_value_supported iff BOTH like-for-like contrasts agree in "
            "sign in the fold (delta_RMSE < 0 with 95% CI upper bound < 0): "
            "direct_possession vs minutes_matched_control (both possession-form, "
            "uncalibrated) AND direct_game_trained vs "
            "minutes_matched_control_trained (both game-trained ridge). The "
            "mixed game-trained vs uncalibrated-control contrast is not used."
        ),
    }


# --- real-data runner (lazy heavy imports; core stays FS-free at import) ---------


@dataclass(frozen=True)
class RatingRow:
    net: float
    prior_net: float
    intercept: float
    prior_appearances: int
    team_at_origin: str


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
        return digest.hexdigest()


def load_ratings_csv(path: Path) -> dict[tuple[str, int], dict[int, RatingRow]]:
    """#548 ratings CSV keyed by (fold_label, origin_ordinal) -> player table."""
    out: dict[tuple[str, int], dict[int, RatingRow]] = {}
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        required = {
            "player_id",
            "origin_date",
            "net_per100",
            "prior_off_per100",
            "prior_def_per100",
            "scoring_intercept_per100",
            "prior_appearances",
            "team_id_at_origin",
            "fold_label",
        }
        if reader.fieldnames is None or not required <= set(reader.fieldnames):
            raise ValueError(f"ratings CSV missing columns: {sorted(required)}")
        for row in reader:
            key = (
                str(row["fold_label"]),
                date.fromisoformat(str(row["origin_date"])[:10]).toordinal(),
            )
            out.setdefault(key, {})[int(row["player_id"])] = RatingRow(
                net=float(row["net_per100"]),
                prior_net=float(row["prior_off_per100"]) + float(row["prior_def_per100"]),
                intercept=float(row["scoring_intercept_per100"]),
                prior_appearances=int(float(row["prior_appearances"])),
                team_at_origin=str(row["team_id_at_origin"]).strip(),
            )
    if not out:
        raise ValueError("ratings CSV is empty")
    return out


def load_pace_csv(path: Path) -> dict[int, float]:
    """#553 predictions CSV: game_id (int key) -> pace_candidate."""
    out: dict[int, float] = {}
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        if (
            reader.fieldnames is None
            or "pace_candidate" not in reader.fieldnames
            or "game_id" not in reader.fieldnames
        ):
            raise ValueError("pace CSV must carry game_id and pace_candidate")
        for row in reader:
            out[int(str(row["game_id"]).strip())] = float(row["pace_candidate"])
    if not out:
        raise ValueError("pace CSV is empty")
    return out


def _normalize_team(value: str, tricode_to_nba: Mapping[str, str]) -> str:
    text = str(value).strip()
    if text.isdigit():
        return str(int(text))
    return tricode_to_nba.get(text.upper(), text.upper())


def build_examples(
    data_root: Path,
    ratings: Mapping[tuple[str, int], Mapping[int, RatingRow]],
    pace_by_game: Mapping[int, float],
    reference_game_ids: set[int],
) -> tuple[list[GameExample], dict[str, Any]]:
    """Build regular-season examples for seasons 2023-2025 from pinned loaders.

    Projected minutes come from ``team_outcomes.project_minutes`` on the
    strictly-earlier box index (same rule as the #536 replay), pace from the
    #553 dated forecast (fallback to the frozen pace pin, counted), and the
    label is cross-checked against the loader game margin.
    """
    from bil.data.espn_box_crosswalk import NBA_TEAM_IDS
    from bil.models.darko import validation as darko
    from bil.models.expected_impact_outer import ADDENDUM, parse_config
    from bil.models.team_outcomes import BoxIndex, project_minutes

    tricode_to_nba = {k.upper(): v for k, v in NBA_TEAM_IDS.items()}
    logs, all_games = darko._load_all_logs_and_games(
        data_root / "raw", parse_config(ADDENDUM.read_text())
    )
    index = BoxIndex.build(logs)
    import bisect

    fold_origins: dict[str, list[int]] = {}
    for fold_label_key, ord_key in ratings:
        fold_origins.setdefault(fold_label_key, []).append(int(ord_key))
    for ords in fold_origins.values():
        ords.sort()
    counts: dict[str, int] = {
        "loader_games_2023_2025_regular": 0,
        "in_reference_regular": 0,
        "missing_ratings_origin": 0,
        "stale_origin_fallback_strictly_earlier": 0,
        "pace_fallback_frozen": 0,
        "examples_built": 0,
        "traded_detection_unavailable_format": 0,
    }
    examples: list[GameExample] = []
    for game in all_games:
        if game.season not in FOLD_BY_SEASON or game.playoff:
            continue
        counts["loader_games_2023_2025_regular"] += 1
        gid = int(str(game.game_id).strip())
        if gid not in reference_game_ids:
            continue
        counts["in_reference_regular"] += 1
        fold_label = FOLD_BY_SEASON[int(game.season)]
        table = ratings.get((fold_label, game.day.toordinal()))
        if table is None:
            # As-of fallback: most recent rating origin strictly before game day
            # (one known case: a game whose #548 known_day shifted off its played
            # date). Never a later origin, which would leak the game itself.
            ords = fold_origins.get(fold_label, [])
            pos = bisect.bisect_left(ords, game.day.toordinal())
            if pos > 0:
                table = ratings.get((fold_label, ords[pos - 1]))
                if table is not None:
                    counts["stale_origin_fallback_strictly_earlier"] += 1
        if table is None or game.margin is None or game.home is None or game.away is None:
            counts["missing_ratings_origin"] += 1
            continue
        minutes: dict[str, dict[int, float]] = {}
        for team in (str(game.home), str(game.away)):
            minutes[team] = dict(project_minutes(index, int(game.season), team, game.day).minutes)
        home_min = minutes[str(game.home)]
        away_min = minutes[str(game.away)]
        if not home_min or not away_min:
            counts["missing_ratings_origin"] += 1
            continue
        net_by = {pid: row.net for pid, row in table.items()}
        prior_by = {pid: row.prior_net for pid, row in table.items()}
        netdiff, cold = minutes_weighted_netdiff(home_min, away_min, net_by)
        prior_diff, _ = minutes_weighted_netdiff(home_min, away_min, prior_by)

        def share_where(mins: Mapping[int, float], team: str, pred: Any) -> float:
            total = sum(mins.values())
            if total <= 0:
                return 0.0
            picked = sum(v for pid, v in mins.items() if pred(pid, team))
            return float(picked / total)

        season_start = date(int(game.season), 7, 1)
        prev_start = date(int(game.season) - 1, 7, 1)

        def prev_season_teams(pid: int) -> set[str]:
            days = index.player_days.get(pid, [])
            teams = index.player_teams.get(pid, [])
            lo = bisect.bisect_left(days, prev_start)
            hi = bisect.bisect_left(days, season_start)
            return {str(teams[i]) for i in range(lo, min(hi, len(teams)))}

        def is_new_to_team(pid: int, team: str) -> bool:
            return _normalize_team(team, tricode_to_nba) not in {
                _normalize_team(t, tricode_to_nba) for t in prev_season_teams(pid)
            }

        def is_rookie(pid: int, team: str) -> bool:
            days = index.player_days.get(pid, [])
            return bool(days) and days[0] >= season_start

        def is_traded(pid: int, team: str) -> bool:
            days = index.player_days.get(pid, [])
            teams = index.player_teams.get(pid, [])
            lo = bisect.bisect_left(days, season_start)
            hi = bisect.bisect_left(days, game.day)
            team_norm = _normalize_team(team, tricode_to_nba)
            return any(
                _normalize_team(str(teams[i]), tricode_to_nba) != team_norm
                for i in range(lo, min(hi, len(teams)))
            )

        traded = False
        for team, mins in ((str(game.home), home_min), (str(game.away), away_min)):
            for pid, mins_v in mins.items():
                if mins_v >= TRADED_MIN_PROJECTED_MINUTES and is_traded(pid, team):
                    traded = True
                    break
        pace = pace_by_game.get(gid)
        pace_source = "553_candidate"
        if pace is None:
            pace = FALLBACK_PACE
            pace_source = "536_frozen_pace_fallback"
            counts["pace_fallback_frozen"] += 1
        examples.append(
            GameExample(
                game_id=gid,
                season=int(game.season),
                day=game.day,
                playoff=False,
                margin=float(game.margin),
                netdiff_slots=float(netdiff),
                prior_netdiff_slots=float(prior_diff),
                pace=float(pace),
                home=1.0,
                cold_share=float(cold),
                new_player_share_max=float(
                    max(
                        share_where(home_min, str(game.home), is_new_to_team),
                        share_where(away_min, str(game.away), is_new_to_team),
                    )
                ),
                rookie_share_max=float(
                    max(
                        share_where(home_min, str(game.home), is_rookie),
                        share_where(away_min, str(game.away), is_rookie),
                    )
                ),
                traded_rotation=bool(traded),
                rest_diff=None,
                travel_diff=None,
                fold_label=fold_label,
                pace_source=pace_source,
            )
        )
        counts["examples_built"] += 1
    examples.sort(key=lambda e: (e.season, e.day, e.game_id))
    return examples, counts


def load_reference_preds(fixture_dir: Path) -> dict[str, Any]:
    """Read the verified #536 fixture and build per-season reference predictions."""
    from bil.evaluation import m12_reference as ref

    fixture = ref.read_fixture(fixture_dir)
    games = fixture.games
    manifest = fixture.manifest
    heads = manifest["heads"]["projected"]
    sigmas = [
        float(head["sigma"])
        for head in heads.values()
        if isinstance(head, Mapping) and "sigma" in head
    ]
    # Kept choice: RMS over all 12 manifest projected heads (10 arms +
    # team_daily + hca) = 13.595. The ten-arm-only RMS (13.502) is reported
    # alongside in the evidence; switching to it would move only the ten-arm
    # log loss, quantified in the research note.
    ten_sigma = float(np.sqrt(np.mean(np.square(sigmas)))) if sigmas else FALLBACK_SIGMA
    ten_arm_names = [str(a) for a in manifest.get("arms", [])]
    ten_only_sigmas = [
        float(heads[a]["sigma"]) for a in ten_arm_names if a in heads and "sigma" in heads[a]
    ]
    ten_only_sigma = (
        float(np.sqrt(np.mean(np.square(ten_only_sigmas)))) if ten_only_sigmas else FALLBACK_SIGMA
    )
    regular: dict[int, dict[int, ReferencePred]] = {2023: {}, 2024: {}, 2025: {}}
    playoffs: dict[str, dict[int, ReferencePred]] = {}
    margin_by_game: dict[int, float] = {}
    labels = list(ref.COHORT_LABELS)
    for code, label in enumerate(labels):
        mask = np.asarray(games["cohort"]) == code
        gids = np.asarray(games["game_id"])[mask].tolist()
        seasons = np.asarray(games["season"])[mask].tolist()
        margins = np.asarray(games["margin"])[mask].astype(np.float64)
        ens = np.asarray(games["ensemble_all_projected"])[mask].astype(np.float64)
        daily = np.asarray(games["projected_team_daily"])[mask].astype(np.float64)
        daily_prob = np.asarray(games["projected_prob_team_daily"])[mask].astype(np.float64)
        for gid, season, mg, e_pred, d_pred, d_prob in zip(
            gids,
            seasons,
            margins.tolist(),
            ens.tolist(),
            daily.tolist(),
            daily_prob.tolist(),
            strict=True,
        ):
            pred = ReferencePred(
                ten_arm_margin=float(e_pred),
                ten_arm_prob=float(win_prob(np.array([e_pred]), ten_sigma)[0]),
                team_daily_margin=float(d_pred),
                team_daily_prob=float(np.clip(d_prob, 1e-15, 1 - 1e-15)),
            )
            margin_by_game[int(gid)] = float(mg)
            if label in ref.PLAYOFF_LABELS:
                playoffs.setdefault(label, {})[int(gid)] = pred
            elif int(season) in regular:
                regular[int(season)][int(gid)] = pred
    # Pinned-score sanity (cheap): regular-season ensemble MSEs within 1e-6.
    for season in (2023, 2024, 2025):
        table = regular[season]
        label = ref.GOLD if season in (2023, 2024) else ref.SILVER
        # Gold pools 2023+2024 in the fixture; check pooled below per cohort instead.
        _ = (table, label)
    checks: dict[str, float] = {}
    for code, label in enumerate(labels):
        mask = np.asarray(games["cohort"]) == code
        mg = np.asarray(games["margin"])[mask].astype(np.float64)
        ens = np.asarray(games["ensemble_all_projected"])[mask].astype(np.float64)
        mse = float(np.mean((mg - ens) ** 2))
        pinned = float(ref.PINNED_ENSEMBLE_MARGIN_MSE[label])
        checks[label] = abs(mse - pinned)
        if abs(mse - pinned) > 1e-6:
            raise ValueError(f"fixture ensemble MSE drift for {label}: {mse} vs pinned {pinned}")
    return {
        "regular_by_season": regular,
        "playoffs_by_cohort": playoffs,
        "margin_by_game": margin_by_game,
        "ten_arm_sigma": ten_sigma,
        "ten_arm_sigma_12heads_rms_used": ten_sigma,
        "ten_arm_only_sigma_rms_reported_not_used": ten_only_sigma,
        "sigma_head_count_used": int(len(sigmas)),
        "sigma_head_count_ten_only": int(len(ten_only_sigmas)),
        "pinned_checks": checks,
        "labels": labels,
        "games": games,
        "manifest_sha256": str(manifest.get("manifest_sha256", "")),
    }


def playoff_summary(ref_data: Mapping[str, Any]) -> dict[str, Any]:
    """Playoff slice: ten-arm/team_daily only (no #548 playoff ratings origins)."""
    games = ref_data["games"]
    from bil.evaluation import m12_reference as ref

    out: dict[str, Any] = {}
    for code, label in enumerate(ref.COHORT_LABELS):
        if label not in ref.PLAYOFF_LABELS:
            continue
        mask = np.asarray(games["cohort"]) == code
        margin = np.asarray(games["margin"])[mask].astype(np.float64)
        home_win = margin > 0
        entry: dict[str, Any] = {"n_games": int(margin.size), "arms": {}}
        for arm, key, prob_key in (
            (TEN_ARM, "ensemble_all_projected", None),
            (TEAM_DAILY, "projected_team_daily", "projected_prob_team_daily"),
        ):
            pred = np.asarray(games[key])[mask].astype(np.float64)
            if prob_key is not None:
                prob = np.asarray(games[prob_key])[mask].astype(np.float64)
            else:
                prob = win_prob(pred, float(ref_data["ten_arm_sigma"]))
            entry["arms"][arm] = arm_scoring(margin, home_win, pred, prob)
        entry["direct_arms"] = {
            DIRECT_POSSESSION: {"n": 0, "reason": "no_548_playoff_rating_origins_in_cached_csv"},
            DIRECT_GAME: {"n": 0, "reason": "same"},
            MINUTES_CONTROL: {"n": 0, "reason": "same"},
            MINUTES_CONTROL_TRAINED: {"n": 0, "reason": "same"},
        }
        out[label] = entry
    return out


def reused_548_possession_grading(evidence_path: Path | None) -> dict[str, Any]:
    """Verbatim #548 possession-key grading (secondary), if its evidence is given."""
    if evidence_path is None:
        return {"available": False, "reason": "no_548_evidence_supplied"}
    payload = json.loads(evidence_path.read_text(encoding="utf-8"))
    folds = payload.get("folds", {})
    out: dict[str, Any] = {"available": True, "source": str(evidence_path), "folds": {}}
    for label in ("gold_2023_24", "gold_2024_25", "silver_2025_26"):
        fold = folds.get(label)
        if not isinstance(fold, Mapping):
            out["folds"][label] = {"available": False}
            continue
        out["folds"][label] = {
            "available": True,
            "metrics_arms": fold.get("metrics", {}).get("arms", {}),
            "contrasts": fold.get("contrasts", {}),
            "n_possessions": fold.get("metrics", {}).get("n"),
            "label": "reused_548_combined_prior_oncourt_possession_grading_secondary",
        }
    return out


def run_evidence(
    *,
    data_root: Path,
    ratings_csv: Path,
    pace_csv: Path | None,
    reference_fixture: Path,
    evidence_548: Path | None = None,
    bootstrap_draws: int = BOOTSTRAP_DRAWS,
) -> dict[str, Any]:
    started = time.perf_counter()
    ratings = load_ratings_csv(ratings_csv)
    pace_by_game = load_pace_csv(pace_csv) if pace_csv is not None else {}
    ref_data = load_reference_preds(reference_fixture)
    regular_ref: dict[int, dict[int, ReferencePred]] = ref_data["regular_by_season"]
    reference_ids: set[int] = set()
    for table in regular_ref.values():
        reference_ids.update(table.keys())
    examples, build_counts = build_examples(data_root, ratings, pace_by_game, reference_ids)
    # Cross-check labels against the fixture margins (fail closed).
    margin_by_game: dict[int, float] = ref_data["margin_by_game"]
    for e in examples:
        ref_margin = margin_by_game[e.game_id]
        if abs(ref_margin - e.margin) > 1e-9:
            raise ValueError(
                f"margin mismatch for game {e.game_id}: {e.margin} vs fixture {ref_margin}"
            )
    folds: dict[str, Any] = {}
    scores: dict[int, FoldScore] = {}
    for season in (2023, 2024, 2025):
        eval_ex = [e for e in examples if e.season == season]
        pool_ex = [e for e in examples if e.season <= season]
        score = score_fold(eval_ex, pool_ex, regular_ref[season], draws=int(bootstrap_draws))
        scores[season] = score
        summary = fold_summary(score, draws=int(bootstrap_draws))
        summary["slices_in_fold"] = slice_summary(
            list(score.examples), score.preds, score.probs, draws=int(bootstrap_draws)
        )
        folds[FOLD_BY_SEASON[season]] = summary
    pooled_gold_scores = [scores[2023], scores[2024]]
    gold_examples = [e for s in pooled_gold_scores for e in s.examples]
    gold_preds = {arm: np.concatenate([s.preds[arm] for s in pooled_gold_scores]) for arm in ARMS}
    gold_probs = {arm: np.concatenate([s.probs[arm] for s in pooled_gold_scores]) for arm in ARMS}
    pooled_gold = {
        **pooled_summary(pooled_gold_scores, draws=int(bootstrap_draws)),
        "slices_pooled_gold": slice_summary(
            gold_examples, gold_preds, gold_probs, draws=int(bootstrap_draws)
        ),
    }
    silver_slices = slice_summary(
        list(scores[2025].examples),
        scores[2025].preds,
        scores[2025].probs,
        draws=int(bootstrap_draws),
    )
    gold_summaries = {FOLD_BY_SEASON[s]: folds[FOLD_BY_SEASON[s]] for s in (2023, 2024)}
    verdict = verdicts_from_summaries(gold_summaries)
    evidence: dict[str, Any] = {
        "version": VERSION,
        "evidence_label": EVIDENCE_LABEL,
        "evidence_note": (
            "Retrospective replay only. Gold 2023-25 previously inspected; Silver "
            "2025-26 development-exposed. The ten-arm comparator is the frozen "
            "#536 replay qualified retrospective_only by #541. No prospective "
            "claim is made; a margin gain cannot establish superior player "
            "attribution."
        ),
        "season_labels": {str(k): v for k, v in SEASON_LABELS.items()},
        "scheme": {
            "examples": "one row per regular-season game; #548 net legs minutes-weighted "
            "at the strictly-earlier origin; identical projected minutes for all direct arms. "
            "If no rating origin exists on the played date, the most recent origin strictly "
            "before it is used (never a later one; counted in build_counts)",
            "pace": "only the possession-form arms (direct_possession and "
            "minutes_matched_control) use the #553 dated per-game pace_candidate; "
            "the game-trained arms (direct_game_trained and "
            "minutes_matched_control_trained) use no pace (learned slope on slot "
            "diffs); ten_arm_reference/team_daily use the frozen #536 constant "
            "pace 99.928 absorbed in their heads. Frozen #536 pace fallback "
            "counted when a #553 value is absent (possession-form arms only). "
            "Game-trained vs ten-arm is therefore effectively pace-matched; "
            "no verdict changes from this wording correction.",
            "home_rest_travel": "home indicator only (constant 1, absorbed by intercept); "
            "rest/travel NOT joined in this runner (game-context ledger not consumed)",
            "label_maturity": "known_ord = game_day + 1, strictly before fit checkpoint",
            "possession_weights": "no game-level refit; margin = pace/100 * netdiff_slots; "
            "#548 intercept cancels in home-minus-away; no #548 home coefficient exists",
            "game_trained_weights": f"ridge lambda={RIDGE_LAMBDA} on netdiff_slots, "
            f"unpenalized intercept, min_train={MIN_TRAIN_GAMES} else possession-form fallback. "
            "minutes_matched_control_trained uses the identical ridge/checkpoints/"
            "fallback on prior_netdiff_slots instead.",
            "cadence": "weekly: first game date of each Monday-week in eval season; "
            "expanding pool = matured pre-season games (earlier folds' rating vintages, "
            "same pp100 units, fold_label recorded per game) + in-season matured games",
            "training_vintage_note": "pre-season training rows use the fold owning that "
            "season (#548 cached ratings definition per season); eval rows use the eval "
            "fold definition. Units are identical pp100 slot sums.",
            "sigma": "direct/control arms: checkpoint matured-pool residual RMSE frozen "
            "at fit; ten-arm: RMS over all 12 frozen #536 projected head sigmas in "
            "the manifest (10 arms + team_daily + hca; the ten-arm-only RMS is "
            "reported alongside and not used); team_daily: fixture frozen-head "
            "probabilities. Win prob = Phi(margin/sigma) clipped (m11 form)",
            "residual_value_contrasts": "primary residual-value contrasts are the two "
            "like-for-like pairs: direct_possession vs minutes_matched_control "
            "(both possession-form, uncalibrated) and direct_game_trained vs "
            "minutes_matched_control_trained (both weekly ridge, calibrated). "
            "The mixed game-trained vs uncalibrated-control delta is not a "
            "primary contrast and does not enter the verdict.",
            "possession_grading_gap": "possession-key grading reuses #548's own "
            "combined/prior-only/on-court-only grading on #548 keys. There is NO "
            "grading of the #548 rating against the ten-arm at shared possession "
            "keys in this study; game-key grading is the only ten-arm comparison.",
            "bootstrap": f"game-level paired, draws={int(bootstrap_draws)}, seed={BOOTSTRAP_SEED}",
            "arms": list(ARMS),
            "single_counting_form": "margin = a + b*netdiff_slots + home_coef*home only",
        },
        "folds": folds,
        "pooled_gold": pooled_gold,
        "silver_slices": silver_slices,
        "playoffs": playoff_summary(ref_data),
        "rating_grading_secondary": {
            "game_keys_level_free_and_calibrated": {
                label: folds[label]["rating_grading_secondary_game_keys"] for label in folds
            },
            "possession_keys_reused_548": reused_548_possession_grading(evidence_548),
            "note": (
                "Secondary only. Game-key grading uses #547 arm_metrics patterns "
                "(level-free MSE = MSE-bias^2; calibrated is an in-slice diagnostic "
                "refit). Possession-key grading is the verbatim #548 grading at "
                "common later possessions when its evidence is supplied. GAP: "
                "that possession grading compares #548's own parts on #548 keys; "
                "no ten-arm grading at shared possession keys exists in this "
                "study, so no possession-level superiority claim vs the ten-arm "
                "is supported here."
            ),
        },
        "verdict": verdict,
        "inputs": {
            "ratings_csv": {"path": str(ratings_csv), "sha256": _sha256_file(ratings_csv)},
            "pace_csv": (
                {"path": str(pace_csv), "sha256": _sha256_file(pace_csv)} if pace_csv else None
            ),
            "reference_fixture": {
                "path": str(reference_fixture),
                "manifest_sha256": ref_data["manifest_sha256"],
                "ten_arm_sigma_frozen": float(ref_data["ten_arm_sigma"]),
                "ten_arm_sigma_composition": (
                    "RMS over 12 frozen #536 projected heads (10 arms + "
                    "team_daily + hca) — KEPT choice for comparability with "
                    "the e403ec4 run"
                ),
                "ten_arm_sigma_12heads_rms_used": float(
                    ref_data.get("ten_arm_sigma_12heads_rms_used", ref_data["ten_arm_sigma"])
                ),
                "ten_arm_only_sigma_rms_reported_not_used": float(
                    ref_data.get("ten_arm_only_sigma_rms_reported_not_used", 0.0)
                ),
                "sigma_head_counts": {
                    "used_rms_12heads": int(ref_data.get("sigma_head_count_used", 0)),
                    "ten_arm_only": int(ref_data.get("sigma_head_count_ten_only", 0)),
                },
                "pinned_ensemble_mse_abs_gaps": ref_data["pinned_checks"],
            },
            "build_counts": build_counts,
            "pace_fallback_games": int(build_counts.get("pace_fallback_frozen", 0)),
            "rest_travel_joined": False,
        },
        "runtime_seconds": round(time.perf_counter() - started, 3),
    }
    try:
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        evidence["peak_memory_bytes"] = int(peak if sys.platform == "darwin" else peak * 1024)
    except (ValueError, OSError):
        evidence["peak_memory_bytes"] = None
    return evidence


def _repo_roots() -> list[Path]:
    roots: list[Path] = []
    try:
        roots.append(Path(__file__).resolve().parents[3])
    except (IndexError, OSError):
        pass
    cwd = Path.cwd().resolve()
    if (cwd / "pyproject.toml").is_file():
        roots.append(cwd)
    return roots


def _require_outside_repo(path: Path) -> None:
    resolved = path.resolve()
    for root in _repo_roots():
        try:
            resolved.relative_to(root.resolve())
        except ValueError:
            continue
        raise ValueError(f"output must be outside the repository: {resolved} (under {root})")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--ratings-csv", type=Path, required=True, help="#548 ratings CSV")
    parser.add_argument(
        "--pace-csv", type=Path, default=None, help="#553 predictions CSV (optional)"
    )
    parser.add_argument(
        "--evidence-548", type=Path, default=None, help="#548 evidence JSON (optional)"
    )
    parser.add_argument(
        "--reference-fixture",
        type=Path,
        required=True,
        help="#536 fixture directory (must already exist and verify)",
    )
    parser.add_argument(
        "--run-reference-replay",
        action="store_true",
        help="run the official #536 replay into --reference-fixture first (must not exist)",
    )
    parser.add_argument(
        "--benchmark", type=Path, default=None, help="#349 benchmark dir for replay"
    )
    parser.add_argument("--analysis", type=Path, default=None, help="#349 analysis.json for replay")
    parser.add_argument(
        "--output", type=Path, required=True, help="evidence JSON (must not exist; outside repo)"
    )
    parser.add_argument("--bootstrap-draws", type=int, default=BOOTSTRAP_DRAWS)
    args = parser.parse_args(argv)
    data_root: Path = args.data_root.resolve()
    fixture: Path = args.reference_fixture.resolve()
    output: Path = args.output.resolve()
    _require_outside_repo(output)
    if output.exists():
        raise FileExistsError(f"refusing to overwrite output {output}")
    if args.run_reference_replay:
        if fixture.exists():
            raise FileExistsError(f"refusing to overwrite reference fixture {fixture}")
        from bil.evaluation import m12_reference as ref

        benchmark = args.benchmark or (
            data_root / "processed" / "m11" / "issue-349-m11-final" / "m11"
        )
        analysis = args.analysis or (
            data_root / "processed" / "m11" / "issue-349-m11-final" / "analysis.json"
        )
        fixture.parent.mkdir(parents=True, exist_ok=True)
        ref.replay(data_root, benchmark.resolve(), analysis.resolve(), fixture)
    elif not fixture.is_dir():
        raise FileNotFoundError(
            f"reference fixture missing at {fixture}; rerun with --run-reference-replay "
            "to generate it with the official #536 replay"
        )
    summary = run_evidence(
        data_root=data_root,
        ratings_csv=args.ratings_csv.resolve(),
        pace_csv=args.pace_csv.resolve() if args.pace_csv else None,
        reference_fixture=fixture,
        evidence_548=args.evidence_548.resolve() if args.evidence_548 else None,
        bootstrap_draws=int(args.bootstrap_draws),
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8") as handle:
        json.dump(summary, handle, indent=2, sort_keys=True)
        handle.write("\n")
    print(
        json.dumps(
            {
                "version": summary["version"],
                "verdict": summary["verdict"]["overall_vs_ten_arm"],
                "runtime_seconds": summary["runtime_seconds"],
                "output": str(output),
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
