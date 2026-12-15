"""Direct future-margin model v2 (#686, parent #667): warm-started game head.

Additive successor to the frozen #570 module (``bil.models.m12_direct_margin``,
imported/reused, never modified). Retrospective replay only.

Lead-frozen design (#686):

* Pluggable ratings source: any sha-pinned CSV carrying the v1
  ``RATING_FIELDNAMES`` columns (``bil.models.m12_impact``) for one or more
  seasons. Each season maps to exactly one ``fold_label`` (a fold may span
  several seasons, e.g. a shared dev fold); the season of a game selects
  its fold. Game examples are built for *all* seasons present in the source
  (default pinned darko loader universe 2018–2025; ``extended_universe``
  switches to the additive BOX_PINS loader for pre-2018 history seasons),
  so the head for eval season ``Y`` warm-starts on matured games from
  every earlier season in the source. No season or fold is hardcoded.
* Features (home minus away, natural units, all known at origin):
  ``netdiff_slots`` (minutes-weighted slot-sum net diff exactly as #570),
  ``home_ind`` (0 at neutral sites), ``rest_diff_cap3`` (per-team
  ``clip(rest_days-1, 0, 3)`` home minus away, the #561 ``extra_rest``
  transform; missing rest contributes 0), ``b2b_home``/``b2b_away``,
  ``travel_away_log1p_km`` (log1p of the away team's last-leg travel in km,
  converted from the ledger's miles; missing contributes 0),
  ``tz_shift_away`` (the away row's ledger ``timezone_change_hours``),
  ``altitude_flag`` (Denver/Salt Lake City venue and not neutral),
  ``pace_dev`` (``pace_rolling - 100``), ``netdiff_x_pace``
  (``netdiff_slots * (pace_rolling-100)/100``), and ``tov_diff_pace``
  (``pace_rolling * (tov_away - tov_home)`` from #640 ``logistic_roles``
  rates). Context comes from the pinned ``game-context-v3-release`` ledger
  (manifest sha-pinned, postgame/coach fields excluded); pace is the #553
  ``rolling_team`` forecast in per-48 possessions (see unit note below);
  turnovers are refit weekly (Monday checkpoints, strictly-earlier games,
  frozen ``lam=1000`` from the published #640 selection -- not tuned here)
  with a flagged league-prior fallback for missing rates.
* Ridge head, unpenalized intercept, predeclared penalties only: 10 on
  ``netdiff_slots``/``home_ind``/``netdiff_x_pace`` (the #570 block) and 100
  on every context/pace/turnover column (the #561 block). No tuning on any
  eval fold. Weekly Monday checkpoints; a game trains only once matured
  (``known_ord = day + 1 < checkpoint``) and only from seasons
  ``<= eval_season``. Below 30 matured games the labelled possession-form
  fallback (slope = pool-median pace/100 on netdiff, everything else 0) is
  used, exactly as #570 generalised.
* Probability: arm (a) uses the frozen-sigma ``Phi(margin/sigma)`` form.
  Arms (b)/(c) use OOF Platt calibration refit at every checkpoint on
  *earlier-season* OOF margins only (``logit P = alpha + beta*margin_hat/
  sigma_cal``; pool must hold >= 200 games from both classes, else the
  labelled ``alpha=0, beta=1`` fallback). OOF margins are the walk-forward
  predictions each earlier-season game received from the head frozen before
  its own week. Log loss, Brier and the in-slice reliability slope
  (logistic recalibration slope of outcome on ``logit(prob)``; diagnostic,
  never used to recalibrate) are reported per arm.
* Minutes: ``Pure39Minutes`` (``team_outcomes.project_minutes``, the #536
  parity view) is primary for every historical arm. ``MinutesProvider`` is
  the pluggable interface; ``MappingAvailabilityMinutes`` adapts live
  #170/#489-style records (supplied caller-side) for the availability view
  (arm (d)). There is no historical availability backfill, so (d) is
  withheld with ``n=0`` on historical runs and is exercised synthetically.
* Arms on identical games: (a) ``a_ratings_only`` ratings-only warm-started
  head; (b) ``b_context_calibrated`` = (a) + rest/B2B/travel/tz/altitude/
  pace/interaction + Platt; (c) ``c_tov_calibrated`` = (b) + turnover
  differential; (d) ``d_availability`` = (c)'s feature set on availability
  minutes (live/synthetic only).
* Evaluation here: Gold 2023-24/2024-25 (previously inspected) and Silver
  2025-26 (development-exposed) against the frozen ten-arm fixture and each
  of its 10 arms on identical game keys, paired Monday-week bootstrap
  (10,000 draws, seed 535; the #637 ``m12_panels.paired_bootstrap`` machinery),
  with a declared Holm family on pooled Gold. Dev folds 2021-22/2022-23
  against ``prior_only_team``/``b2b_control`` go through
  ``bil.evaluation.m12_panels`` when the ratings source actually covers those
  seasons (with the #548 v1 ratings it does not, except the exploratory
  2022-23 pool fold, which is used as warm-start/OOF pool only).

Pace units (mind the units): #553 ``rolling_team`` is mean true possessions
scaled per 48 minutes (regulation), ~100 -- the same scale as the #536
frozen 99.928 team-game pace, *not* a per-100-possession rate. It enters the
head only as ``pace_dev = pace-100`` and the dimensionless interaction
``netdiff*(pace-100)/100``; it is never multiplied into a per-100 quantity
without the ``/100`` shown.
"""

from __future__ import annotations

import argparse
import bisect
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
from typing import Any, Protocol

import numpy as np
from numpy.typing import NDArray

FloatArray = NDArray[np.float64]
BoolArray = NDArray[np.bool_]

VERSION = "m12-direct-margin-v2-issue-686-v1"
EVIDENCE_LABEL = "retrospective_replay_development"
BOOTSTRAP_SEED = 535
BOOTSTRAP_DRAWS = 10_000
MIN_TRAIN_GAMES = 30
MIN_CALIBRATION_GAMES = 200
FALLBACK_SIGMA = 13.5
MIN_SIGMA = 1.0
PACE_CENTER = 100.0
MILES_TO_KM = 1.60934
TOV_PRIOR_RATE = 0.140  # #640 league prior (m12_turnover_benchmark.PRIOR_TOV_RATE)
TOV_LOGISTIC_LAM = 1000.0  # published #640 logistic_roles selection (frozen here)
CONTEXT_LEDGER_MANIFEST_SHA256 = "a60ea834a2f65bc7df7936f4f04cad654cce4aac73716d0a4efeca80a511b48b"

FEATURE_NETDIFF = "netdiff_slots"
FEATURE_HOME = "home_ind"
FEATURE_REST = "rest_diff_cap3"
FEATURE_B2B_HOME = "b2b_home"
FEATURE_B2B_AWAY = "b2b_away"
FEATURE_TRAVEL_AWAY = "travel_away_log1p_km"
FEATURE_TZ_AWAY = "tz_shift_away"
FEATURE_ALTITUDE = "altitude_flag"
FEATURE_PACE_DEV = "pace_dev"
FEATURE_NETDIFF_X_PACE = "netdiff_x_pace"
FEATURE_TOV_DIFF_PACE = "tov_diff_pace"

ALL_FEATURES: tuple[str, ...] = (
    FEATURE_NETDIFF,
    FEATURE_HOME,
    FEATURE_REST,
    FEATURE_B2B_HOME,
    FEATURE_B2B_AWAY,
    FEATURE_TRAVEL_AWAY,
    FEATURE_TZ_AWAY,
    FEATURE_ALTITUDE,
    FEATURE_PACE_DEV,
    FEATURE_NETDIFF_X_PACE,
    FEATURE_TOV_DIFF_PACE,
)
# Predeclared penalties: 10 on the rating/home/interaction block (#570 unit),
# 100 on context/pace/turnover blocks (#561 unit). Never tuned on eval folds.
FEATURE_PENALTIES: dict[str, float] = {
    FEATURE_NETDIFF: 10.0,
    FEATURE_HOME: 10.0,
    FEATURE_REST: 100.0,
    FEATURE_B2B_HOME: 100.0,
    FEATURE_B2B_AWAY: 100.0,
    FEATURE_TRAVEL_AWAY: 100.0,
    FEATURE_TZ_AWAY: 100.0,
    FEATURE_ALTITUDE: 100.0,
    FEATURE_PACE_DEV: 100.0,
    FEATURE_NETDIFF_X_PACE: 10.0,
    FEATURE_TOV_DIFF_PACE: 100.0,
}

ARM_A = "a_ratings_only"
ARM_B = "b_context_calibrated"
ARM_C = "c_tov_calibrated"
ARM_D = "d_availability"
GOLD_SEASONS: tuple[int, ...] = (2023, 2024)
SILVER_SEASONS: tuple[int, ...] = (2025,)
DEV_SEASONS: tuple[int, ...] = (2021, 2022)


@dataclass(frozen=True)
class ArmSpec:
    """One ablation arm: feature subset + whether Platt calibration applies."""

    name: str
    features: tuple[str, ...]
    calibrate: bool
    minutes_view: str = "pure39"


ARM_SPECS: dict[str, ArmSpec] = {
    ARM_A: ArmSpec(ARM_A, (FEATURE_NETDIFF, FEATURE_HOME), calibrate=False),
    ARM_B: ArmSpec(
        ARM_B,
        (
            FEATURE_NETDIFF,
            FEATURE_HOME,
            FEATURE_REST,
            FEATURE_B2B_HOME,
            FEATURE_B2B_AWAY,
            FEATURE_TRAVEL_AWAY,
            FEATURE_TZ_AWAY,
            FEATURE_ALTITUDE,
            FEATURE_PACE_DEV,
            FEATURE_NETDIFF_X_PACE,
        ),
        calibrate=True,
    ),
    ARM_C: ArmSpec(ARM_C, ALL_FEATURES, calibrate=True),
    ARM_D: ArmSpec(ARM_D, ALL_FEATURES, calibrate=True, minutes_view="availability"),
}


# --- examples ---------------------------------------------------------------------


@dataclass(frozen=True)
class GameExampleV2:
    """One regular-season game; every field is known at the game origin."""

    game_id: int
    game_id_str: str
    season: int
    day: date
    home_team: str
    away_team: str
    neutral: bool
    margin: float
    netdiff_slots: float
    prior_netdiff_slots: float
    pace_rolling: float
    pace_candidate: float | None = None
    pace_source: str = "553_rolling_team"
    rest_diff_cap3: float = 0.0
    b2b_home: float = 0.0
    b2b_away: float = 0.0
    travel_away_log1p_km: float = 0.0
    travel_away_miles: float | None = None
    tz_shift_away: float = 0.0
    altitude_flag: float = 0.0
    tov_home_rate: float | None = None
    tov_away_rate: float | None = None
    cold_share: float = 0.0
    minutes_source: str = "pure39"
    fold_label: str = ""
    context_known: bool = True
    rest_known_home: bool = True
    rest_known_away: bool = True

    def __post_init__(self) -> None:
        core = [
            self.margin,
            self.netdiff_slots,
            self.prior_netdiff_slots,
            self.pace_rolling,
            self.rest_diff_cap3,
            self.b2b_home,
            self.b2b_away,
            self.travel_away_log1p_km,
            self.tz_shift_away,
            self.altitude_flag,
        ]
        if not np.isfinite(core).all():
            raise ValueError(f"game {self.game_id}: non-finite example field")
        if self.pace_rolling <= 0:
            raise ValueError(f"game {self.game_id}: pace must be positive")
        if self.home_team == self.away_team:
            raise ValueError(f"game {self.game_id}: home and away teams coincide")

    @property
    def known_ord(self) -> int:
        """Label-maturity ordinal: the game is known only after ``day + 1``."""
        return self.day.toordinal() + 1

    @property
    def home_ind(self) -> float:
        return 0.0 if self.neutral else 1.0

    @property
    def tov_home_effective(self) -> float:
        return float(self.tov_home_rate) if self.tov_home_rate is not None else TOV_PRIOR_RATE

    @property
    def tov_away_effective(self) -> float:
        return float(self.tov_away_rate) if self.tov_away_rate is not None else TOV_PRIOR_RATE

    @property
    def week_monday_ord(self) -> int:
        return self.day.toordinal() - self.day.weekday()


def _feature_value(example: GameExampleV2, name: str) -> float:
    if name == FEATURE_NETDIFF:
        return float(example.netdiff_slots)
    if name == FEATURE_HOME:
        return float(example.home_ind)
    if name == FEATURE_REST:
        return float(example.rest_diff_cap3)
    if name == FEATURE_B2B_HOME:
        return float(example.b2b_home)
    if name == FEATURE_B2B_AWAY:
        return float(example.b2b_away)
    if name == FEATURE_TRAVEL_AWAY:
        return float(example.travel_away_log1p_km)
    if name == FEATURE_TZ_AWAY:
        return float(example.tz_shift_away)
    if name == FEATURE_ALTITUDE:
        return float(example.altitude_flag)
    if name == FEATURE_PACE_DEV:
        return float(example.pace_rolling - PACE_CENTER)
    if name == FEATURE_NETDIFF_X_PACE:
        return float(example.netdiff_slots * (example.pace_rolling - PACE_CENTER) / 100.0)
    if name == FEATURE_TOV_DIFF_PACE:
        return float(
            example.pace_rolling * (example.tov_away_effective - example.tov_home_effective)
        )
    raise ValueError(f"unknown feature {name!r}")


def feature_row(example: GameExampleV2, feature_names: Sequence[str]) -> FloatArray:
    return np.array([_feature_value(example, n) for n in feature_names], dtype=np.float64)


def feature_penalties(feature_names: Sequence[str]) -> FloatArray:
    return np.array([FEATURE_PENALTIES[n] for n in feature_names], dtype=np.float64)


# --- minutes providers ------------------------------------------------------------


class MinutesProvider(Protocol):
    """Pluggable projected-minutes view: ``team -> {player_id: minutes}`` or None.

    Returning ``None`` (or an empty mapping) withholds the game from the
    availability view; it is never silently replaced by the parity view.
    """

    @property
    def name(self) -> str: ...

    def project(self, team_id: str, season: int, day: date) -> Mapping[int, float] | None: ...


@dataclass(frozen=True)
class Pure39Minutes:
    """Parity view: ``team_outcomes.project_minutes`` on the pinned box index."""

    index: Any  # bil.models.team_outcomes.BoxIndex (built by the caller)
    name: str = "pure39"

    def project(self, team_id: str, season: int, day: date) -> Mapping[int, float] | None:
        from bil.models.team_outcomes import project_minutes

        projection = project_minutes(self.index, int(season), str(team_id), day)
        return dict(projection.minutes) if projection.minutes else None


@dataclass(frozen=True)
class MappingAvailabilityMinutes:
    """Live/synthetic availability view over caller-supplied records.

    Keys are ``(team_id, season, day_iso)``; values are per-player projected
    minutes (e.g. a #170/#489 live forecast frozen before origin). Absent
    keys withhold the game -- historically this view has no records, which
    is exactly why arm (d) scores ``n=0`` on historical runs.
    """

    records: Mapping[tuple[str, int, str], Mapping[int, float]]
    name: str = "availability"

    def project(self, team_id: str, season: int, day: date) -> Mapping[int, float] | None:
        found = self.records.get((str(team_id), int(season), day.isoformat()))
        return dict(found) if found else None


# --- probability machinery ----------------------------------------------------------


def _sigmoid(eta: FloatArray) -> FloatArray:
    clipped = np.clip(np.asarray(eta, dtype=np.float64), -35.0, 35.0)
    return 1.0 / (1.0 + np.exp(-clipped))


def _phi(z: FloatArray) -> FloatArray:
    erf = np.vectorize(math.erf)
    out: FloatArray = np.clip(
        0.5 * (1.0 + erf(np.asarray(z, dtype=np.float64) / math.sqrt(2.0))), 1e-15, 1.0 - 1e-15
    )
    return out


def win_prob_phi(margin_pred: FloatArray, sigma: float) -> FloatArray:
    """Frozen-sigma form ``Phi(pred/sigma)`` (the #570/m11 probability)."""
    if not np.isfinite(sigma) or sigma <= 0:
        raise ValueError("sigma must be positive and finite")
    return _phi(np.asarray(margin_pred, dtype=np.float64) / float(sigma))


def fit_platt(margin_hat: FloatArray, home_win: BoolArray, sigma: float) -> tuple[float, float]:
    """Newton fit of ``logit P(win) = alpha + beta * margin_hat/sigma``."""
    x = np.asarray(margin_hat, dtype=np.float64) / float(sigma)
    y = np.asarray(home_win, dtype=np.float64)
    if x.size < 2 or float(np.var(x)) <= 0 or not (0 < float(np.sum(y)) < float(x.size)):
        raise ValueError("Platt fit needs varying margins and both outcomes")
    design = np.column_stack([np.ones_like(x), x])
    beta = np.zeros(2, dtype=np.float64)
    for _ in range(50):
        p = _sigmoid(design @ beta)
        hessian = design.T @ (design * (p * (1.0 - p))[:, None]) + 1e-9 * np.eye(2)
        step = np.linalg.solve(hessian, design.T @ (y - p))
        beta = beta + step
        if float(np.max(np.abs(step))) < 1e-10:
            break
    if not np.isfinite(beta).all():
        raise ValueError("Platt fit returned non-finite coefficients")
    return float(beta[0]), float(beta[1])


def platt_prob(margin_pred: FloatArray, sigma: float, alpha: float, beta: float) -> FloatArray:
    return _sigmoid(
        float(alpha) + float(beta) * np.asarray(margin_pred, dtype=np.float64) / float(sigma)
    )


def fit_reliability_slope(prob: FloatArray, home_win: BoolArray) -> dict[str, Any]:
    """In-slice logistic recalibration slope of outcome on ``logit(prob)``.

    Diagnostic only (item labelled as such): a slope above 1 means the
    probabilities are under-confident on the scored rows. It is never used
    to recalibrate anything.
    """
    p = np.clip(np.asarray(prob, dtype=np.float64), 1e-12, 1.0 - 1e-12)
    y = np.asarray(home_win, dtype=np.float64)
    if p.size < 2 or float(np.sum(y)) in (0.0, float(p.size)) or float(np.var(p)) <= 0:
        return {"slope": None, "intercept": None, "n": int(p.size), "label": "in_slice_diagnostic"}
    logit = np.log(p / (1.0 - p))
    design = np.column_stack([np.ones_like(logit), logit])
    beta = np.zeros(2, dtype=np.float64)
    for _ in range(50):
        fitted = _sigmoid(design @ beta)
        hessian = design.T @ (design * (fitted * (1.0 - fitted))[:, None]) + 1e-9 * np.eye(2)
        step = np.linalg.solve(hessian, design.T @ (y - fitted))
        beta = beta + step
        if float(np.max(np.abs(step))) < 1e-10:
            break
    return {
        "slope": float(beta[1]),
        "intercept": float(beta[0]),
        "n": int(p.size),
        "label": "in_slice_diagnostic_refit_on_scored_rows_never_decides",
    }


def log_loss(home_win: BoolArray, prob: FloatArray) -> float:
    p = np.clip(np.asarray(prob, dtype=np.float64), 1e-15, 1.0 - 1e-15)
    y = np.asarray(home_win, dtype=np.float64)
    return float(-np.mean(y * np.log(p) + (1.0 - y) * np.log(1.0 - p)))


def brier_score(home_win: BoolArray, prob: FloatArray) -> float:
    y = np.asarray(home_win, dtype=np.float64)
    return float(np.mean((np.asarray(prob, dtype=np.float64) - y) ** 2))


def calibration_bins(
    home_win: BoolArray, prob: FloatArray, *, n_bins: int = 10
) -> list[dict[str, Any]]:
    edges = np.linspace(0.0, 1.0, n_bins + 1)
    out: list[dict[str, Any]] = []
    for i in range(n_bins):
        lo, hi = float(edges[i]), float(edges[i + 1])
        p = np.asarray(prob, dtype=np.float64)
        mask = (p >= lo) & (p < hi if i < n_bins - 1 else p <= hi)
        n = int(np.count_nonzero(mask))
        out.append(
            {
                "bin": i,
                "lo": lo,
                "hi": hi,
                "n": n,
                "mean_prob": float(np.mean(p[mask])) if n else None,
                "observed_home_win_rate": float(np.mean(home_win[mask])) if n else None,
            }
        )
    return out


def arm_metrics_v2(margin: FloatArray, pred: FloatArray, prob: FloatArray) -> dict[str, Any]:
    y = np.asarray(margin, dtype=np.float64)
    p = np.asarray(pred, dtype=np.float64)
    pr = np.asarray(prob, dtype=np.float64)
    home_win = y > 0
    err = p - y
    return {
        "n": int(y.size),
        "margin_rmse": float(np.sqrt(np.mean(err**2))) if y.size else None,
        "margin_mae": float(np.mean(np.abs(err))) if y.size else None,
        "margin_mse": float(np.mean(err**2)) if y.size else None,
        "bias_pred_minus_actual": float(np.mean(err)) if y.size else None,
        "win_log_loss": log_loss(home_win, pr) if y.size else None,
        "win_brier": brier_score(home_win, pr) if y.size else None,
        "reliability_slope_in_slice_diagnostic": fit_reliability_slope(pr, home_win),
        "calibration_bins": calibration_bins(home_win, pr),
    }


# --- ridge head + OOF Platt ----------------------------------------------------------


@dataclass(frozen=True)
class OOFRecord:
    """One walk-forward (out-of-fold) margin prediction for a matured game."""

    game_id: int
    season: int
    known_ord: int
    margin: float
    margin_hat: float


@dataclass(frozen=True)
class HeadV2:
    """Frozen weekly head: ridge margin form + frozen probability calibration."""

    intercept: float
    coefficients: tuple[tuple[str, float], ...]
    feature_names: tuple[str, ...]
    sigma: float
    n_train: int
    fallback: bool
    train_max_known_ord: int | None
    calibrate: bool = False
    cal_alpha: float = 0.0
    cal_beta: float = 1.0
    cal_sigma: float = FALLBACK_SIGMA
    cal_n: int = 0
    cal_fallback: bool = True

    def coefficient(self, name: str) -> float:
        return dict(self.coefficients).get(name, 0.0)

    def predict_margin(self, example: GameExampleV2) -> float:
        total = float(self.intercept)
        for name, coef in self.coefficients:
            total += float(coef) * _feature_value(example, name)
        return float(total)

    def predict_prob(self, margin_pred: FloatArray) -> FloatArray:
        pred = np.asarray(margin_pred, dtype=np.float64)
        if self.calibrate and not self.cal_fallback:
            return platt_prob(pred, self.cal_sigma, self.cal_alpha, self.cal_beta)
        return win_prob_phi(pred, self.sigma)

    def ledger(self) -> dict[str, Any]:
        return {
            "intercept": float(self.intercept),
            "coefficients": {k: float(v) for k, v in self.coefficients},
            "penalties": {n: FEATURE_PENALTIES[n] for n in self.feature_names},
            "sigma": float(self.sigma),
            "n_train": int(self.n_train),
            "fallback_possession_form": bool(self.fallback),
            "train_max_known_ord": self.train_max_known_ord,
            "calibrate": bool(self.calibrate),
            "calibration": {
                "alpha": float(self.cal_alpha),
                "beta": float(self.cal_beta),
                "sigma_cal": float(self.cal_sigma),
                "n_calibration_prev_season_oof": int(self.cal_n),
                "fallback_identity": bool(self.cal_fallback),
                "pool_rule": "earlier-season OOF margins only, known_ord < checkpoint",
            },
        }


def eligible_pool(
    examples: Sequence[GameExampleV2], *, checkpoint_ord: int, eval_season: int
) -> list[GameExampleV2]:
    """Matured examples from seasons ``<= eval_season`` strictly before checkpoint."""
    return [e for e in examples if e.season <= eval_season and e.known_ord < checkpoint_ord]


def fit_head_v2(
    examples: Sequence[GameExampleV2],
    *,
    checkpoint_ord: int,
    eval_season: int,
    spec: ArmSpec,
    oof_records: Sequence[OOFRecord] = (),
    min_train: int = MIN_TRAIN_GAMES,
    min_calibration: int = MIN_CALIBRATION_GAMES,
) -> HeadV2:
    """Weekly ridge head (unpenalized intercept, predeclared penalties).

    Calibration (arms b/c): Platt on OOF records from seasons strictly
    earlier than ``eval_season`` with ``known_ord < checkpoint_ord`` only.
    Same-season and future OOF records can never enter, by construction.
    """
    pool = eligible_pool(examples, checkpoint_ord=checkpoint_ord, eval_season=eval_season)
    max_known = max((e.known_ord for e in pool), default=None)
    names = spec.features
    if len(pool) < int(min_train):
        coef_netdiff = (
            float(np.median([e.pace_rolling for e in pool])) / 100.0
            if pool and FEATURE_NETDIFF in names
            else 0.0
        )
        head = HeadV2(
            intercept=0.0,
            coefficients=tuple((n, coef_netdiff if n == FEATURE_NETDIFF else 0.0) for n in names),
            feature_names=names,
            sigma=FALLBACK_SIGMA,
            n_train=len(pool),
            fallback=True,
            train_max_known_ord=max_known,
            calibrate=spec.calibrate,
            cal_sigma=FALLBACK_SIGMA,
            cal_fallback=True,
        )
        return head
    x = np.array([feature_row(e, names) for e in pool], dtype=np.float64)
    y = np.array([e.margin for e in pool], dtype=np.float64)
    design = np.column_stack([np.ones(len(pool)), x])
    penalty = np.concatenate([[0.0], feature_penalties(names)])
    try:
        beta = np.linalg.solve(design.T @ design + np.diag(penalty), design.T @ y)
    except np.linalg.LinAlgError as exc:
        raise ValueError("game head ridge is singular on the eligible pool") from exc
    if not np.isfinite(beta).all():
        raise ValueError("game head ridge returned non-finite coefficients")
    fitted = design @ beta
    sigma = max(float(np.sqrt(np.mean((y - fitted) ** 2))), MIN_SIGMA)
    head = HeadV2(
        intercept=float(beta[0]),
        coefficients=tuple((n, float(beta[i + 1])) for i, n in enumerate(names)),
        feature_names=names,
        sigma=sigma,
        n_train=len(pool),
        fallback=False,
        train_max_known_ord=max_known,
        calibrate=spec.calibrate,
        cal_sigma=sigma,
        cal_fallback=True,
    )
    if not spec.calibrate:
        return head
    cal_pool = [r for r in oof_records if r.season < eval_season and r.known_ord < checkpoint_ord]
    if len(cal_pool) < int(min_calibration):
        return head
    cal_hat = np.array([r.margin_hat for r in cal_pool], dtype=np.float64)
    cal_margin = np.array([r.margin for r in cal_pool], dtype=np.float64)
    cal_won = cal_margin > 0
    if not (0 < int(np.count_nonzero(cal_won)) < len(cal_pool)):
        return head
    cal_sigma = max(float(np.sqrt(np.mean((cal_margin - cal_hat) ** 2))), MIN_SIGMA)
    try:
        alpha, beta_cal = fit_platt(cal_hat, cal_won, cal_sigma)
    except ValueError:
        return head
    if not np.isfinite([alpha, beta_cal]).all() or beta_cal <= 0:
        return head
    return HeadV2(
        intercept=head.intercept,
        coefficients=head.coefficients,
        feature_names=head.feature_names,
        sigma=head.sigma,
        n_train=head.n_train,
        fallback=head.fallback,
        train_max_known_ord=head.train_max_known_ord,
        calibrate=True,
        cal_alpha=alpha,
        cal_beta=beta_cal,
        cal_sigma=cal_sigma,
        cal_n=len(cal_pool),
        cal_fallback=False,
    )


def weekly_checkpoints_v2(eval_examples: Sequence[GameExampleV2]) -> list[tuple[int, int]]:
    """(week_monday_ord, checkpoint_ord) per Monday week, ascending."""
    by_week: dict[int, int] = {}
    for e in eval_examples:
        by_week[e.week_monday_ord] = min(
            by_week.get(e.week_monday_ord, e.day.toordinal()), e.day.toordinal()
        )
    return sorted(by_week.items())


# --- walk-forward scoring --------------------------------------------------------------


@dataclass(frozen=True)
class SeasonScoreV2:
    examples: tuple[GameExampleV2, ...]
    pred: FloatArray
    prob: FloatArray
    checkpoints: tuple[dict[str, Any], ...]

    @property
    def margin(self) -> FloatArray:
        return np.array([e.margin for e in self.examples], dtype=np.float64)

    @property
    def week_ords(self) -> NDArray[np.int64]:
        return np.array([e.week_monday_ord for e in self.examples], dtype=np.int64)


def score_all_seasons(
    pool_examples: Sequence[GameExampleV2],
    *,
    eval_seasons: Sequence[int] = (),
    fixture_regular_ids: Mapping[int, Sequence[int]] | None = None,
    specs: Mapping[str, ArmSpec] | None = None,
) -> dict[str, dict[int, SeasonScoreV2]]:
    """Walk-forward OOF scoring for every season present in the pool.

    Seasons are processed in ascending order. For each season and arm, the
    head refits weekly on matured pool games (all earlier seasons in the
    source plus in-season matured games). Eval-season scoring examples are
    restricted to the fixture regular-season keys when a fixture mapping is
    supplied (identical games across arms/comparators); pool seasons are
    scored on all their built examples so their OOF margins can calibrate
    later seasons. ``eval_seasons`` only labels restriction membership --
    scoring itself is defined for every pool season.
    """
    arm_specs = (
        dict(specs) if specs is not None else {k: ARM_SPECS[k] for k in (ARM_A, ARM_B, ARM_C)}
    )
    eval_set = set(int(s) for s in eval_seasons)
    seasons = sorted({e.season for e in pool_examples})
    fixture_sets: dict[int, set[int]] = {}
    if fixture_regular_ids is not None:
        fixture_sets = {int(s): set(int(g) for g in ids) for s, ids in fixture_regular_ids.items()}
    out: dict[str, dict[int, SeasonScoreV2]] = {name: {} for name in arm_specs}
    oof_by_arm: dict[str, list[OOFRecord]] = {name: [] for name in arm_specs}
    for season in seasons:
        season_examples = sorted(
            (e for e in pool_examples if e.season == season), key=lambda e: (e.day, e.game_id)
        )
        if season in eval_set and season in fixture_sets:
            keep = fixture_sets[season]
            scored_examples = [e for e in season_examples if e.game_id in keep]
        else:
            scored_examples = list(season_examples)
        if not scored_examples:
            continue
        for arm_name, spec in arm_specs.items():
            preds = np.full(len(scored_examples), np.nan, dtype=np.float64)
            probs = np.full(len(scored_examples), np.nan, dtype=np.float64)
            checkpoints: list[dict[str, Any]] = []
            index_by_game = {e.game_id: i for i, e in enumerate(scored_examples)}
            for week_monday, checkpoint_ord in weekly_checkpoints_v2(scored_examples):
                head = fit_head_v2(
                    pool_examples,
                    checkpoint_ord=checkpoint_ord,
                    eval_season=season,
                    spec=spec,
                    oof_records=oof_by_arm[arm_name],
                )
                if (
                    head.train_max_known_ord is not None
                    and head.train_max_known_ord >= checkpoint_ord
                ):
                    raise ValueError("head trained on games not matured before checkpoint")
                entry = head.ledger()
                entry["week_monday"] = date.fromordinal(int(week_monday)).isoformat()
                entry["checkpoint_date"] = date.fromordinal(int(checkpoint_ord)).isoformat()
                entry["checkpoint_before_ok"] = bool(
                    head.train_max_known_ord is None or head.train_max_known_ord < checkpoint_ord
                )
                checkpoints.append(entry)
                week_idx = [
                    index_by_game[e.game_id]
                    for e in scored_examples
                    if e.week_monday_ord == week_monday
                ]
                week_preds = np.array(
                    [head.predict_margin(scored_examples[i]) for i in week_idx], dtype=np.float64
                )
                preds[week_idx] = week_preds
                probs[week_idx] = head.predict_prob(week_preds)
            if not np.isfinite(preds).all() or not np.isfinite(probs).all():
                raise ValueError(f"{arm_name} season {season}: incomplete predictions")
            out[arm_name][season] = SeasonScoreV2(
                tuple(scored_examples), preds, probs, tuple(checkpoints)
            )
            oof_by_arm[arm_name].extend(
                OOFRecord(e.game_id, e.season, e.known_ord, float(e.margin), float(preds[i]))
                for i, e in enumerate(scored_examples)
            )
    return out


def paired_week_contrast(
    margin: FloatArray,
    pred_cand: FloatArray,
    pred_ctrl: FloatArray,
    week_ords: NDArray[np.int64],
    *,
    draws: int = BOOTSTRAP_DRAWS,
    seed: int = BOOTSTRAP_SEED,
    cluster: str = "week",
) -> dict[str, Any]:
    """Paired delta-RMSE bootstrap via the #637 machinery (seed 535)."""
    from bil.evaluation.m12_panels import paired_bootstrap

    result = paired_bootstrap(
        np.asarray(margin, dtype=np.float64),
        np.asarray(pred_cand, dtype=np.float64),
        np.asarray(pred_ctrl, dtype=np.float64),
        np.asarray(week_ords, dtype=np.int64),
        draws=int(draws),
        seed=int(seed),
        cluster=cluster,
    )
    return dict(result)


# --- ratings source -----------------------------------------------------------------------


@dataclass(frozen=True)
class RatingRow:
    net: float
    prior_net: float
    intercept: float
    prior_appearances: int
    team_at_origin: str


@dataclass(frozen=True)
class RatingsSource:
    """Sha-pinned ratings CSV indexed by (fold_label, origin_ordinal).

    One fold label may span several seasons (e.g. the Core-4
    ``dev_tuned_ancestry`` fold covers 2021 and 2022); each season still
    maps to exactly one fold, and each (fold, origin) to exactly one season.
    """

    path: Path
    sha256: str
    tables: dict[tuple[str, int], dict[int, RatingRow]]
    fold_by_season: dict[int, str]
    season_by_fold: dict[str, tuple[int, ...]]
    origins_by_fold: dict[str, list[int]]

    @property
    def seasons(self) -> list[int]:
        return sorted(self.fold_by_season)

    def table_for(self, season: int, day: date) -> tuple[dict[int, RatingRow], bool] | None:
        """Rating table at ``day`` or the latest strictly-earlier origin.

        Returns ``(table, used_stale_fallback)``; ``None`` when no origin
        exists on or before the game day. A later origin is never used.
        """
        fold = self.fold_by_season.get(int(season))
        if fold is None:
            return None
        ordinal = day.toordinal()
        table = self.tables.get((fold, ordinal))
        if table is not None:
            return table, False
        ords = self.origins_by_fold.get(fold, [])
        pos = bisect.bisect_left(ords, ordinal)
        if pos > 0:
            stale = self.tables.get((fold, ords[pos - 1]))
            if stale is not None:
                return stale, True
        return None


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_ratings_source(path: Path, expected_sha256: str | None = None) -> RatingsSource:
    """Load any CSV with the v1 ``RATING_FIELDNAMES`` contract (sha-pinned).

    Fail-closed: fieldnames must be a superset of the v1 contract; every row's
    ``residual_fit_through`` must be present and strictly before its
    ``origin_date``; duplicate ``(fold, origin, player)`` rows are rejected
    (never last-win); exactly one fold label per season (a fold may span
    several seasons, e.g. a shared dev fold, but each (fold, origin) must
    carry a single ``season_start_year``).
    """
    from bil.models.m12_impact import RATING_FIELDNAMES

    actual_sha = _sha256_file(path)
    if expected_sha256 is not None and actual_sha.lower() != expected_sha256.lower():
        raise ValueError(f"ratings CSV sha256 mismatch: {actual_sha} != pinned {expected_sha256}")
    tables: dict[tuple[str, int], dict[int, RatingRow]] = {}
    seasons_by_fold_sets: dict[str, set[int]] = {}
    season_by_origin: dict[tuple[str, int], int] = {}
    fold_by_season: dict[int, str] = {}
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None or not set(RATING_FIELDNAMES) <= set(reader.fieldnames):
            missing = sorted(set(RATING_FIELDNAMES) - set(reader.fieldnames or []))
            raise ValueError(f"ratings CSV missing v1 RATING_FIELDNAMES columns: {missing}")
        for row in reader:
            fold = str(row["fold_label"])
            season = int(float(row["season_start_year"]))
            seasons_by_fold_sets.setdefault(fold, set()).add(season)
            if fold_by_season.setdefault(season, fold) != fold:
                raise ValueError(f"season {season} maps to multiple fold labels")
            origin = date.fromisoformat(str(row["origin_date"])[:10])
            origin_key = (fold, origin.toordinal())
            if season_by_origin.setdefault(origin_key, season) != season:
                raise ValueError(
                    f"fold {fold!r} origin {origin} carries multiple seasons (fail-closed)"
                )
            fit_through_raw = str(row.get("residual_fit_through") or "").strip()
            if not fit_through_raw:
                raise ValueError(
                    "blank residual_fit_through in ratings row "
                    f"(fold {fold!r}, origin {origin}, player {row['player_id']}): "
                    "fail-closed, no silent pass"
                )
            fit_through = date.fromisoformat(fit_through_raw[:10])
            if fit_through >= origin:
                raise ValueError(
                    f"ratings row leaking: residual_fit_through {fit_through} "
                    f"on/after origin {origin} (player {row['player_id']})"
                )
            key = (fold, origin.toordinal())
            player_id = int(row["player_id"])
            table_for_key = tables.setdefault(key, {})
            if player_id in table_for_key:
                raise ValueError(
                    f"duplicate ratings row (fold={fold!r}, origin={origin}, "
                    f"player={player_id}): fail-closed, never last-win"
                )
            table_for_key[player_id] = RatingRow(
                net=float(row["net_per100"]),
                prior_net=float(row["prior_off_per100"]) + float(row["prior_def_per100"]),
                intercept=float(row["scoring_intercept_per100"]),
                prior_appearances=int(float(row["prior_appearances"])),
                team_at_origin=str(row["team_id_at_origin"]).strip(),
            )
    if not tables:
        raise ValueError("ratings CSV is empty")
    origins: dict[str, list[int]] = {}
    for fold_label, ordinal in tables:
        origins.setdefault(fold_label, []).append(int(ordinal))
    for ords in origins.values():
        ords.sort()
    return RatingsSource(
        path=path,
        sha256=actual_sha,
        tables=tables,
        fold_by_season=fold_by_season,
        season_by_fold={
            fold: tuple(sorted(seasons)) for fold, seasons in seasons_by_fold_sets.items()
        },
        origins_by_fold=origins,
    )


# --- pace -----------------------------------------------------------------------------------


@dataclass(frozen=True)
class PaceRow:
    rolling_team: float
    candidate: float | None = None


def load_pace_csv_v2(path: Path) -> dict[int, PaceRow]:
    """#553 predictions CSV: game_id -> rolling_team (per-48) + candidate pace.

    Fail-closed: an empty ``pace_rolling_team`` is rejected — it is never
    silently defaulted to 100.0 (indistinguishable from a genuine 100).
    ``pace_candidate`` stays optional (ablation-only storage; empty -> None).
    """
    out: dict[int, PaceRow] = {}
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None or not {"game_id", "pace_rolling_team"} <= set(
            reader.fieldnames
        ):
            raise ValueError("pace CSV must carry game_id and pace_rolling_team")
        for row in reader:
            rolling_raw = str(row.get("pace_rolling_team") or "").strip()
            if not rolling_raw:
                raise ValueError(
                    f"empty pace_rolling_team for game {row['game_id']}: "
                    "fail-closed, no silent 100.0 default"
                )
            candidate_raw = str(row.get("pace_candidate") or "").strip()
            out[int(str(row["game_id"]).strip())] = PaceRow(
                rolling_team=float(rolling_raw),
                candidate=float(candidate_raw) if candidate_raw else None,
            )
    if not out:
        raise ValueError("pace CSV is empty")
    return out


def _box_season_label(year: int) -> str:
    """Raw snapshot directory label for a season-start year (``2012-13``)."""
    return f"{int(year)}-{(int(year) + 1) % 100:02d}"


def load_extended_games_and_logs(
    data_root: Path, seasons: Sequence[int]
) -> tuple[list[Any], dict[int, list[Any]], dict[str, Any]]:
    """Extended game/minutes universe over the pinned BOX_PINS snapshots.

    Additive loader for seasons outside the darko #536 loader universe
    (2018–2025): for every requested season with a ``BOX_PINS`` pin
    (2003–2025), games come from ``team_outcomes.team_games`` on the pinned
    snapshot directory (the same function the darko loader uses, so
    home/away orientation semantics are identical by construction) and
    player logs from ``bil.features.box_build.load_appearances`` — both
    fail-closed against the pinned player/team parquet SHA-256s. Logs are
    also loaded for the season before the earliest requested one (when
    pinned) so ``project_minutes`` season-opening fallback has history.
    Seasons without a BOX_PINS pin are recorded and skipped, never guessed.
    """
    import duckdb

    from bil.features.box_build import PLAYER_LOG, TEAM_LOG, load_appearances
    from bil.models.lebron.luck import BOX_PINS
    from bil.models.team_outcomes import team_games

    wanted = sorted({int(s) for s in seasons})
    wanted_set = set(wanted)
    log_seasons = sorted(wanted_set | ({wanted[0] - 1} if wanted else set()))
    without_pin = [y for y in log_seasons if y not in BOX_PINS]
    pinned = [y for y in log_seasons if y in BOX_PINS]
    games: list[Any] = []
    logs: dict[int, list[Any]] = {}
    per_season: dict[str, Any] = {}
    with duckdb.connect(config={"threads": 2}) as conn:
        for year in pinned:
            snapshot, player_sha, team_sha = BOX_PINS[year]
            directory = data_root / "raw" / _box_season_label(year) / snapshot
            player_path = directory / PLAYER_LOG
            team_path = directory / TEAM_LOG
            if _sha256_file(player_path) != player_sha:
                raise ValueError(f"{_box_season_label(year)} player pin drift")
            if _sha256_file(team_path) != team_sha:
                raise ValueError(f"{_box_season_label(year)} team pin drift")
            season_games, team_counts = team_games(directory, year)
            appearances, profile = load_appearances(conn, directory, season_start_year=year)
            logs[year] = list(appearances)
            if year in wanted_set:
                games.extend(season_games)
            per_season[str(year)] = {
                "snapshot": snapshot,
                "games_regular": int(sum(1 for g in season_games if not g.playoff)),
                "games_playoff": int(sum(1 for g in season_games if g.playoff)),
                "appearances": int(len(appearances)),
                "team_log_counts": {k: int(v) for k, v in team_counts.items()},
                "appearance_profile": {k: int(v) for k, v in profile.items()},
                "player_sha256_verified": player_sha,
                "team_sha256_verified": team_sha,
                "in_wanted_seasons": bool(year in wanted_set),
            }
    games.sort(key=lambda g: (int(g.season), g.day, str(g.game_id)))
    info: dict[str, Any] = {
        "loader": "box_pins_extended_games_and_logs",
        "seasons_requested": wanted,
        "seasons_loaded_games": [y for y in pinned if y in wanted_set],
        "log_seasons_loaded": pinned,
        "seasons_without_box_pin": without_pin,
        "per_season": per_season,
    }
    return games, logs, info


def build_pace_rolling_extended(
    data_root: Path, seasons: Sequence[int]
) -> tuple[dict[int, PaceRow], dict[str, Any]]:
    """#553 rolling_team refit with scheduled games extended beyond canonical.

    History (shared targets + fixed controls) stays exactly the pinned
    canonical ``load_verified_season_data`` universe — the same inputs the
    pinned #553 CSV was generated from — so predictions on canonical
    seasons are unchanged. Requested non-canonical seasons (2011/2013/2017
    box pins) contribute *scheduled* games from their pinned box logs;
    their rolling arms then carry strictly-earlier canonical history
    (prior-season/league fallbacks per #553 semantics) because no admitted
    possession targets are registered for them here.
    """
    import duckdb

    from bil.data.pace_four_factors import load_box_team_games
    from bil.models.lebron.luck import BOX_PINS, season_sources
    from bil.models.m12_pace import (
        build_fixed_controls,
        load_verified_season_data,
        predict_schedule,
        scheduled_games_from_boxes,
        shared_game_targets,
    )

    wanted = sorted({int(s) for s in seasons})
    loaded = load_verified_season_data(data_root)
    canonical_years = {int(s.year) for s in season_sources()}
    extra_years = [y for y in wanted if y not in canonical_years and y in BOX_PINS]
    scheduled_all = list(loaded.scheduled)
    extra_counts: dict[str, Any] = {}
    for year in extra_years:
        snapshot, _player_sha, team_sha = BOX_PINS[year]
        directory = data_root / "raw" / _box_season_label(year) / snapshot
        team_path = directory / "team_game_logs.parquet"
        if _sha256_file(team_path) != team_sha:
            raise ValueError(f"{_box_season_label(year)} team pin drift (pace)")
        boxes = load_box_team_games(team_path, source="historical_box")
        home_map: dict[tuple[str, str], bool] = {}
        with duckdb.connect(config={"threads": 2}) as db:
            for gid, team, home in db.execute(
                "SELECT game_id, team_id, home FROM read_parquet(?)", [str(team_path)]
            ).fetchall():
                truthy = home is True or home == 1 or str(home).lower() == "true"
                home_map[(str(gid), str(team))] = bool(truthy and home is not None)
        extra_scheduled, counts = scheduled_games_from_boxes(boxes, home_map)
        scheduled_all.extend(extra_scheduled)
        extra_counts[str(year)] = {k: int(v) for k, v in counts.items()}
    shared, _accounting = shared_game_targets(loaded.targets, loaded.home_by_game_team)
    fixed = build_fixed_controls(shared, loaded.boxes)
    predictions = predict_schedule(scheduled_all, shared, fixed, seasons=wanted)
    out: dict[int, PaceRow] = {}
    per_season: dict[str, int] = {}
    for pred in predictions:
        gid = int(pred.game_id) if pred.game_id.isdigit() else int(float(pred.game_id))
        out[gid] = PaceRow(
            rolling_team=float(pred.pace_by_arm["rolling_team"]),
            candidate=float(pred.pace_by_arm.get("candidate", pred.pace_by_arm["rolling_team"])),
        )
        key = str(int(pred.season_start_year))
        per_season[key] = int(per_season.get(key, 0)) + 1
    info: dict[str, Any] = {
        "source": "m12_pace.predict_schedule rolling_team refit (canonical history; extended scheduled)",
        "seasons_requested": wanted,
        "canonical_history_seasons": sorted(canonical_years),
        "extra_scheduled_seasons_from_box_pins": extra_years,
        "extra_scheduled_counts": extra_counts,
        "predictions_by_season": per_season,
        "n_predictions": int(len(out)),
    }
    return out, info


def build_pace_rolling(data_root: Path, seasons: Sequence[int]) -> dict[int, PaceRow]:
    """Regenerate #553 rolling_team pace via ``m12_pace.predict_schedule``.

    Used only when no pace CSV covers the ratings seasons (e.g. pre-2021
    history seasons). Loads the pinned canonical seasons (heavy); the
    caller in ``run_evidence_v2`` holds a heavy-run slot for it.
    """
    from bil.models.m12_pace import (
        build_fixed_controls,
        load_verified_season_data,
        predict_schedule,
        shared_game_targets,
    )

    loaded = load_verified_season_data(data_root)
    shared, _accounting = shared_game_targets(loaded.targets, loaded.home_by_game_team)
    fixed = build_fixed_controls(shared, loaded.boxes)
    predictions = predict_schedule(
        loaded.scheduled, shared, fixed, seasons=[int(s) for s in seasons]
    )
    out: dict[int, PaceRow] = {}
    for pred in predictions:
        gid = int(pred.game_id) if pred.game_id.isdigit() else int(float(pred.game_id))
        out[gid] = PaceRow(
            rolling_team=float(pred.pace_by_arm["rolling_team"]),
            candidate=float(pred.pace_by_arm.get("candidate", pred.pace_by_arm["rolling_team"])),
        )
    return out


# --- game context (pinned ledger) ---------------------------------------------------------


@dataclass(frozen=True)
class GameContextV2:
    neutral: bool
    rest_home: float | None
    rest_away: float | None
    b2b_home: bool
    b2b_away: bool
    travel_miles_home: float | None
    travel_miles_away: float | None
    tz_shift_away: float | None
    altitude_flag: float
    designated_home_id: str
    designated_away_id: str


def _assert_context_orientation(
    ctx: GameContextV2, *, home_team: str, away_team: str, game_id: int
) -> None:
    """Fail closed if ledger designated sides disagree with the loader sides.

    Stored on the context so a future snapshot vintage cannot silently swap
    rest/b2b/travel/tz sides. Documented exception: neutral games whose box
    `home` flag is missing yield loader ``home=None`` and are skipped by the
    builder (counted as unflagged) before this join is ever reached — they
    never enter through here. When the loader does flag a home team
    (including neutral-site games with a designated home), designated ids
    must match exactly or the run fails.
    """
    if ctx.designated_home_id != str(home_team) or ctx.designated_away_id != str(away_team):
        raise ValueError(
            f"context/loader orientation mismatch for game {game_id}: "
            f"ledger designated home={ctx.designated_home_id!r} away={ctx.designated_away_id!r} "
            f"vs loader home={home_team!r} away={away_team!r} (fail-closed)"
        )


CONTEXT_FIELDS: tuple[str, ...] = (
    "game_id",
    "game_date",
    "season",
    "team_id",
    "opponent_id",
    "designated_home",
    "neutral_site",
    "city",
    "venue_elevation_city_ft",
    "denver_or_salt_lake",
    "rest_days",
    "b2b",
    "travel_miles",
    "timezone_change_hours",
)


def _optional_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _optional_bool(value: Any) -> bool:
    return value is True or value == 1 or str(value).strip().lower() == "true"


def build_context_by_game(rows: Sequence[Mapping[str, Any]]) -> dict[int, GameContextV2]:
    """Pure pairing of ledger team-rows into per-game context (fail-closed).

    Replicates the #561 ``contexts`` orientation checks for the fields this
    model consumes; postgame/coach fields are never read here.
    """
    by_game: dict[str, list[Mapping[str, Any]]] = {}
    for row in rows:
        gid = str(row["game_id"])
        if not gid.startswith("002"):
            continue
        by_game.setdefault(gid, []).append(row)
    out: dict[int, GameContextV2] = {}
    for gid, pair in by_game.items():
        if len(pair) != 2:
            raise ValueError(f"context game {gid}: expected 2 team rows, got {len(pair)}")
        home_rows = [r for r in pair if _optional_bool(r["designated_home"])]
        away_rows = [r for r in pair if not _optional_bool(r["designated_home"])]
        if len(home_rows) != 1 or len(away_rows) != 1:
            raise ValueError(f"context game {gid}: designated_home is not exactly one side")
        home, away = home_rows[0], away_rows[0]
        if str(home["team_id"]) != str(away["opponent_id"]) or str(away["team_id"]) != str(
            home["opponent_id"]
        ):
            raise ValueError(f"context game {gid}: opponent ids do not cross-match")
        if home["season"] != away["season"] or str(home["game_date"]) != str(away["game_date"]):
            raise ValueError(f"context game {gid}: season/date mismatch across rows")
        if home.get("neutral_site") is None or away.get("neutral_site") is None:
            raise ValueError(f"context game {gid}: neutral_site missing")
        neutral = _optional_bool(home["neutral_site"])
        if neutral != _optional_bool(away["neutral_site"]):
            raise ValueError(f"context game {gid}: neutral_site mismatch across rows")
        altitude = 0.0
        if _optional_bool(home["denver_or_salt_lake"]) and not neutral:
            city = str(home.get("city") or "")
            elevation = _optional_float(home.get("venue_elevation_city_ft"))
            if (city, elevation) not in {("Denver", 5280.0), ("Salt Lake City", 4327.0)}:
                raise ValueError(
                    f"context game {gid}: unexpected altitude proxy {(city, elevation)!r}"
                )
            altitude = 1.0
        out[int(gid)] = GameContextV2(
            neutral=neutral,
            rest_home=_optional_float(home.get("rest_days")),
            rest_away=_optional_float(away.get("rest_days")),
            b2b_home=_optional_bool(home.get("b2b")),
            b2b_away=_optional_bool(away.get("b2b")),
            travel_miles_home=_optional_float(home.get("travel_miles")),
            travel_miles_away=_optional_float(away.get("travel_miles")),
            tz_shift_away=_optional_float(away.get("timezone_change_hours")),
            altitude_flag=altitude,
            designated_home_id=str(home["team_id"]),
            designated_away_id=str(away["team_id"]),
        )
    return out


def load_context_ledger(
    data_root: Path, *, seasons: Sequence[int] | None = None
) -> tuple[dict[int, GameContextV2], dict[str, Any]]:
    """Read the pinned game-context-v3 ledger (forecast fields only)."""
    import duckdb

    from bil.data.pilot_sources import sha256_file
    from bil.evaluation.m12_manifest import assert_forecast_fields

    assert_forecast_fields(CONTEXT_FIELDS)
    root = data_root / "processed" / "game-context-v3-release"
    manifest_path = root / "manifest.json"
    if sha256_file(manifest_path) != CONTEXT_LEDGER_MANIFEST_SHA256:
        raise ValueError("game-context ledger manifest drift vs pin")
    pins = json.loads(manifest_path.read_text(encoding="utf-8"))
    parquet_path = root / "game_context.parquet"
    parquet_sha = sha256_file(parquet_path)
    if parquet_sha != pins["output_sha256"]:
        raise ValueError("game-context parquet drift vs manifest pin")
    where = ""
    params: list[Any] = [str(parquet_path)]
    if seasons:
        lo, hi = min(int(s) for s in seasons), max(int(s) for s in seasons)
        where = "where season between ? and ? and game_id like '002%'"
        params.extend([lo, hi])
    else:
        where = "where game_id like '002%'"
    with duckdb.connect(config={"threads": 2}) as db:
        fetched = db.execute(
            f"select {','.join(CONTEXT_FIELDS)} from read_parquet(?) {where} "
            "order by game_date, game_id, designated_home desc",
            params,
        ).fetchall()
    rows = [dict(zip(CONTEXT_FIELDS, r, strict=True)) for r in fetched]
    contexts = build_context_by_game(rows)
    info = {
        "manifest_sha256": CONTEXT_LEDGER_MANIFEST_SHA256,
        "parquet_sha256": parquet_sha,
        "rows_read": int(len(rows)),
        "games_paired": int(len(contexts)),
        "seasons_filter": [int(s) for s in seasons] if seasons else None,
    }
    return contexts, info


def _extra_rest(rest_days: float | None) -> float:
    if rest_days is None:
        return 0.0
    return float(min(max(float(rest_days) - 1.0, 0.0), 3.0))


# --- turnover channel (#640 logistic_roles, weekly refit) ---------------------------------


def load_turnover_predictions(
    data_root: Path,
    *,
    eval_seasons: Sequence[int],
    history_seasons: Sequence[int] = (2019, 2020, 2021),
) -> tuple[dict[tuple[int, str], float], dict[str, Any]]:
    """Weekly-refit #640 ``logistic_roles`` turnover rates per team-game.

    Frozen configuration: binomial logistic on base+role features,
    ``lam=1000`` (the published #640 selection; not tuned on v2 eval folds).
    ``weekly_walk_forward`` refits every Monday on games with day strictly
    before that Monday. Games without an admitted both-sided row get no
    prediction here; the caller substitutes the flagged league prior.
    """
    from bil.evaluation.m12_turnover_benchmark import (
        BASE_FEATURES,
        ROLE_FEATURES,
        load_seasons,
        weekly_walk_forward,
    )
    from bil.models.lebron.luck import season_sources

    capable = {int(s.year) for s in season_sources()}
    requested = sorted({int(s) for s in history_seasons} | {int(s) for s in eval_seasons})
    seasons = [y for y in requested if y in capable]
    skipped_seasons = [y for y in requested if y not in capable]
    eval_capable = [int(s) for s in eval_seasons if int(s) in capable]
    rows, _events, _forecasts, audit = load_seasons(data_root, seasons=tuple(seasons))
    preds, failures, meta = weekly_walk_forward(
        rows,
        "logistic",
        {"lam": float(TOV_LOGISTIC_LAM)},
        tuple(BASE_FEATURES) + tuple(ROLE_FEATURES),
        tuple(eval_capable),
        seeds=(535,),
        dev_fail_closed=False,
    )
    mapped: dict[tuple[int, str], float] = {}
    for (gid_str, team_id), rate in preds.items():
        mapped[(int(gid_str), str(team_id))] = float(rate)
    info = {
        "family": "logistic_roles",
        "lam": float(TOV_LOGISTIC_LAM),
        "features": "BASE_FEATURES + ROLE_FEATURES (48)",
        "seasons_loaded": seasons,
        "seasons_skipped_no_canonical_turnover_source": skipped_seasons,
        "eval_seasons": [int(s) for s in eval_seasons],
        "eval_seasons_with_turnover_source": eval_capable,
        "history_seasons": [int(s) for s in history_seasons],
        "weekly_meta": meta,
        "n_failures": int(len(failures)),
        "failures_sample": failures[:5],
        "n_predictions": int(len(mapped)),
        "loader_audit": audit,
        "fallback_rule": f"missing rate -> league prior {TOV_PRIOR_RATE}, flagged on the example",
    }
    return mapped, info


# --- example builder -------------------------------------------------------------------------


def build_examples_v2(
    *,
    data_root: Path,
    ratings: RatingsSource,
    pace_by_game: Mapping[int, PaceRow],
    context_by_game: Mapping[int, GameContextV2],
    tov_by_game: Mapping[tuple[int, str], float] | None = None,
    minutes_provider: MinutesProvider | None = None,
    seasons: Sequence[int] | None = None,
    extended_universe: bool = False,
) -> tuple[list[GameExampleV2], dict[str, Any]]:
    """Build regular-season examples for every ratings season (loader games).

    Mirrors #570's builder (same strictly-earlier as-of ratings, same
    ``project_minutes`` parity rule) generalised: all seasons in the ratings
    source, neutral sites honoured, context joined from the pinned ledger,
    pace = #553 rolling_team, turnover rates joined when supplied. Games
    missing context/turnover/pace keep the example with flagged neutral
    substitutions and are counted -- never dropped silently.
    ``minutes_provider=None`` selects the pure39 parity view.

    ``extended_universe=False`` (default) uses the pinned darko #536 loader
    (2018–2025) — the #570 parity path, unchanged. ``True`` switches the
    game/minutes universe to the additive BOX_PINS loader
    (``load_extended_games_and_logs``, 2003–2025 pins), which yields
    examples for pre-2018 seasons (e.g. 2012–2017 history folds) with the
    same ``team_games`` orientation semantics.
    """
    from bil.models.darko import validation as darko
    from bil.models.expected_impact_outer import ADDENDUM, parse_config
    from bil.models.m12_direct_margin import minutes_weighted_netdiff
    from bil.models.team_outcomes import BoxIndex

    wanted = {int(s) for s in seasons} if seasons is not None else set(ratings.seasons)
    extended_info: dict[str, Any] | None = None
    if extended_universe:
        all_games, logs, extended_info = load_extended_games_and_logs(data_root, sorted(wanted))
    else:
        logs, all_games = darko._load_all_logs_and_games(
            data_root / "raw", parse_config(ADDENDUM.read_text())
        )
    if minutes_provider is None:
        provider: MinutesProvider = Pure39Minutes(BoxIndex.build(logs))
    else:
        provider = minutes_provider
    counts: dict[str, Any] = {
        "loader": "extended_box_pins_2003_2025" if extended_universe else "darko_2018_2025",
        "extended_loader_info": extended_info,
        "loader_games_total": int(len(all_games)),
        "loader_games_in_ratings_seasons_regular": 0,
        "examples_built": 0,
        "unflagged_home_or_missing_margin_games": 0,
        "missing_ratings_origin": 0,
        "stale_origin_fallback_strictly_earlier": 0,
        "missing_minutes_provider": 0,
        "missing_context_ledger": 0,
        "pace_fallback_center_flagged": 0,
        "tov_missing_home_games": 0,
        "tov_missing_away_games": 0,
        "neutral_site_games": 0,
        "by_season": {},
        "ratings_seasons_without_loader_games": [],
    }
    examples: list[GameExampleV2] = []
    loader_seasons_seen: set[int] = set()
    by_season: dict[str, int] = {}
    for game in all_games:
        season = int(game.season)
        if season not in wanted or game.playoff:
            continue
        counts["loader_games_in_ratings_seasons_regular"] += 1
        loader_seasons_seen.add(season)
        if game.margin is None or game.home is None or game.away is None:
            # Unflagged-home games (e.g. neutral international/Cup games whose
            # box home flags are both None -> team_games home=None): skipped
            # before any ratings/context join, counted under their own label.
            counts["unflagged_home_or_missing_margin_games"] += 1
            continue
        gid_str = str(game.game_id).strip()
        gid = int(gid_str)
        found = ratings.table_for(season, game.day)
        if found is None:
            counts["missing_ratings_origin"] += 1
            continue
        table, stale = found
        if stale:
            counts["stale_origin_fallback_strictly_earlier"] += 1
        home_team, away_team = str(game.home), str(game.away)
        home_min = provider.project(home_team, season, game.day)
        away_min = provider.project(away_team, season, game.day)
        if not home_min or not away_min:
            counts["missing_minutes_provider"] += 1
            continue
        net_by = {pid: row.net for pid, row in table.items()}
        prior_by = {pid: row.prior_net for pid, row in table.items()}
        netdiff, cold = minutes_weighted_netdiff(home_min, away_min, net_by)
        prior_diff, _prior_cold = minutes_weighted_netdiff(home_min, away_min, prior_by)
        ctx = context_by_game.get(gid)
        if ctx is not None:
            _assert_context_orientation(ctx, home_team=home_team, away_team=away_team, game_id=gid)
        if ctx is None:
            counts["missing_context_ledger"] += 1
            ctx_fields: dict[str, Any] = {
                "neutral": False,
                "rest_home": None,
                "rest_away": None,
                "b2b_home": False,
                "b2b_away": False,
                "travel_miles_away": None,
                "tz_shift_away": None,
                "altitude_flag": 0.0,
            }
            context_known = False
        else:
            ctx_fields = {
                "neutral": ctx.neutral,
                "rest_home": ctx.rest_home,
                "rest_away": ctx.rest_away,
                "b2b_home": ctx.b2b_home,
                "b2b_away": ctx.b2b_away,
                "travel_miles_away": ctx.travel_miles_away,
                "tz_shift_away": ctx.tz_shift_away,
                "altitude_flag": ctx.altitude_flag,
            }
            context_known = True
        if ctx_fields["neutral"]:
            counts["neutral_site_games"] += 1
        pace_row = pace_by_game.get(gid)
        if pace_row is None:
            pace_rolling = PACE_CENTER
            pace_candidate: float | None = None
            pace_source = "fallback_center_100_flagged"
            counts["pace_fallback_center_flagged"] += 1
        else:
            pace_rolling = float(pace_row.rolling_team)
            pace_candidate = pace_row.candidate
            pace_source = "553_rolling_team"
        tov_home: float | None = None
        tov_away: float | None = None
        if tov_by_game is not None:
            tov_home = tov_by_game.get((gid, home_team))
            tov_away = tov_by_game.get((gid, away_team))
        if tov_home is None:
            counts["tov_missing_home_games"] += 1
        if tov_away is None:
            counts["tov_missing_away_games"] += 1
        travel_miles = ctx_fields["travel_miles_away"]
        examples.append(
            GameExampleV2(
                game_id=gid,
                game_id_str=gid_str.zfill(10),
                season=season,
                day=game.day,
                home_team=home_team,
                away_team=away_team,
                neutral=bool(ctx_fields["neutral"]),
                margin=float(game.margin),
                netdiff_slots=float(netdiff),
                prior_netdiff_slots=float(prior_diff),
                pace_rolling=float(pace_rolling),
                pace_candidate=pace_candidate,
                pace_source=pace_source,
                rest_diff_cap3=float(
                    _extra_rest(ctx_fields["rest_home"]) - _extra_rest(ctx_fields["rest_away"])
                ),
                b2b_home=1.0 if ctx_fields["b2b_home"] else 0.0,
                b2b_away=1.0 if ctx_fields["b2b_away"] else 0.0,
                travel_away_log1p_km=float(
                    math.log1p(float(travel_miles) * MILES_TO_KM)
                    if travel_miles is not None
                    else 0.0
                ),
                travel_away_miles=(float(travel_miles) if travel_miles is not None else None),
                tz_shift_away=float(ctx_fields["tz_shift_away"] or 0.0),
                altitude_flag=float(ctx_fields["altitude_flag"]),
                tov_home_rate=float(tov_home) if tov_home is not None else None,
                tov_away_rate=float(tov_away) if tov_away is not None else None,
                cold_share=float(cold),
                minutes_source=str(provider.name),
                fold_label=ratings.fold_by_season[season],
                context_known=context_known,
                rest_known_home=ctx_fields["rest_home"] is not None,
                rest_known_away=ctx_fields["rest_away"] is not None,
            )
        )
        counts["examples_built"] += 1
        by_season[str(season)] = int(by_season.get(str(season), 0)) + 1
    counts["by_season"] = by_season
    counts["ratings_seasons_without_loader_games"] = sorted(wanted - loader_seasons_seen)
    examples.sort(key=lambda e: (e.season, e.day, e.game_id))
    return examples, counts


# --- fixture comparators ---------------------------------------------------------------------


def load_fixture_regular(fixture_dir: Path) -> dict[str, Any]:
    """Frozen #536 fixture: per-season regular keys + all projected arms.

    Reuses the #570 loader (which fail-closed verifies the pinned ensemble
    margin MSEs) and mines its games table for the 10 arms plus ten-arm.
    """
    from bil.evaluation import m12_reference as refmod
    from bil.models.m12_direct_margin import load_reference_preds

    ref_data = load_reference_preds(fixture_dir)
    games = ref_data["games"]
    manifest_arms = [str(a) for a in ref_data.get("labels", [])]  # cohort labels, not arms
    _ = manifest_arms
    arms10: list[str] = []
    regular_by_season: dict[int, dict[int, dict[str, float]]] = {}
    ids_by_season: dict[int, list[int]] = {}
    margin_by_game: dict[int, float] = {}
    labels = list(refmod.COHORT_LABELS)
    gids = np.asarray(games["game_id"]).astype(np.int64)
    seasons_arr = np.asarray(games["season"]).astype(np.int64)
    cohorts = np.asarray(games["cohort"]).astype(np.int64)
    margins = np.asarray(games["margin"]).astype(np.float64)
    # Discover arm columns: projected_<arm> excluding the ensemble/team_daily/hca extras.
    # read_fixture exposes games as a dict of arrays (the v1 loader's shape).
    for key in games:
        if key.startswith("projected_") and not key.startswith("projected_prob_"):
            arm = key[len("projected_") :]
            if arm not in ("team_daily", "hca"):
                arms10.append(arm)
    regular_labels = {refmod.GOLD, refmod.SILVER}
    for code, label in enumerate(labels):
        if label not in regular_labels:
            continue
        mask = cohorts == code
        ens = np.asarray(games["ensemble_all_projected"]).astype(np.float64)
        for idx in np.flatnonzero(mask):
            season = int(seasons_arr[idx])
            gid = int(gids[idx])
            entry: dict[str, float] = {"ten_arm_reference": float(ens[idx])}
            entry["team_daily"] = float(
                np.asarray(games["projected_team_daily"]).astype(np.float64)[idx]
            )
            for arm in arms10:
                entry[arm] = float(np.asarray(games[f"projected_{arm}"]).astype(np.float64)[idx])
            regular_by_season.setdefault(season, {})[gid] = entry
            margin_by_game[gid] = float(margins[idx])
    for season, table in regular_by_season.items():
        ids_by_season[season] = sorted(table)
    return {
        "regular_by_season": regular_by_season,
        "ids_by_season": ids_by_season,
        "margin_by_game": margin_by_game,
        "arms10": sorted(arms10),
        "ten_arm_sigma": float(ref_data["ten_arm_sigma"]),
        "pinned_checks": ref_data["pinned_checks"],
        "manifest_sha256": str(ref_data["manifest_sha256"]),
    }


# --- dev-fold panel (m12_panels) when the ratings source covers 2021/2022 ------------------


def dev_panel_evaluation(
    examples: Sequence[GameExampleV2],
    preds_by_arm: Mapping[str, Mapping[int, float]],
    checkpoints_by_game: Mapping[int, date] | None = None,
    *,
    draws: int = BOOTSTRAP_DRAWS,
    panel_config: Any | None = None,
    panel_config_source: str | None = None,
    use_pre2021_selected_config: bool = False,
) -> dict[str, Any]:
    """2021-22/2022-23 comparison vs ``prior_only_team``/``b2b_control``.

    Available only when the ratings source actually built examples for both
    dev seasons (the #548 v1 ratings do not carry a proper 2021 fold, so on
    the current run this returns ``available=False`` with the reason).

    Claim-bearing gate (fail-closed): when dev seasons are present, a panel
    config must be supplied *explicitly* — either a caller-built
    ``PanelConfig`` with a recorded ``panel_config_source``, or
    ``use_pre2021_selected_config=True``, which selects half-life/ridge via
    ``m12_panels.select_prior_config`` (the #39 grid scored only on the
    pre-2021 seasons 2018–2020, exactly as #637's own runner does). With
    neither, the block returns ``available=False`` instead of silently using
    ``PanelConfig()`` synthetic defaults. Candidate arms enter
    ``m12_panels.build_panel`` with dated per-origin snapshot records and an
    honest ``tuning_unverified`` audit (diagnostic tier in the panel, still
    scored against both controls).
    """
    seasons_present = sorted({e.season for e in examples})
    if not set(DEV_SEASONS) <= set(seasons_present):
        return {
            "available": False,
            "reason": "ratings_source_lacks_dev_seasons_2021_and_2022",
            "seasons_present_in_examples": seasons_present,
            "dev_seasons_required": list(DEV_SEASONS),
            "controls": ["prior_only_team", "b2b_control"],
            "note": "rerun on v2 ratings covering 2021-2023 for the dev-fold claim",
        }
    from bil.evaluation.m12_panels import (
        CandidateArm,
        ForecastGame,
        HistoryGame,
        PanelConfig,
        SnapshotRecord,
        build_panel,
        score_panel,
    )

    config_payload = {
        "version": VERSION,
        "features": list(ALL_FEATURES),
        "penalties": FEATURE_PENALTIES,
        "tov_lam": TOV_LOGISTIC_LAM,
    }
    config_hash = hashlib.sha256(json.dumps(config_payload, sort_keys=True).encode()).hexdigest()

    def to_forecast(e: GameExampleV2) -> ForecastGame:
        return ForecastGame(
            game_id=e.game_id_str,
            season=e.season,
            day=e.day,
            home_team=e.home_team,
            away_team=e.away_team,
            neutral_site=e.neutral,
            b2b_home=bool(e.b2b_home),
            b2b_away=bool(e.b2b_away),
        )

    history = [HistoryGame(to_forecast(e), float(e.margin)) for e in examples if e.season < 2021]
    # --- claim-bearing config gate: explicit pre-2021-selected source required ---
    selection_scores: dict[str, float] | None = None
    if panel_config is not None:
        resolved_config = panel_config
        resolved_source = panel_config_source or "caller_supplied_panel_config"
    elif use_pre2021_selected_config:
        from bil.evaluation.m12_panels import (
            PRIOR_GRID_HALF_LIVES,
            PRIOR_GRID_RIDGES,
            PRIOR_SELECTION_SEASONS,
            select_prior_config,
        )

        sel_half_life, sel_ridge, selection_scores = select_prior_config(history)
        resolved_config = PanelConfig(prior_half_life=sel_half_life, prior_ridge=sel_ridge)
        resolved_source = (
            "m12_panels.select_prior_config: #39 grid half-lives "
            f"{list(PRIOR_GRID_HALF_LIVES)} x ridges {list(PRIOR_GRID_RIDGES)} selected on "
            f"pre-2021 seasons {list(PRIOR_SELECTION_SEASONS)} only (per #637)"
        )
    else:
        return {
            "available": False,
            "reason": "dev_panel_config_not_supplied_pre2021_selection_required",
            "seasons_present_in_examples": seasons_present,
            "dev_seasons_required": list(DEV_SEASONS),
            "controls": ["prior_only_team", "b2b_control"],
            "note": "claim-bearing dev runs require an explicit pre-2021-selected "
            "PanelConfig: pass panel_config + panel_config_source, or "
            "use_pre2021_selected_config=True (--dev-panel-pre2021-config on the CLI); "
            "PanelConfig() synthetic defaults are never used silently",
        }
    eval_games = [to_forecast(e) for e in examples if e.season in DEV_SEASONS]
    eval_examples = [e for e in examples if e.season in DEV_SEASONS]
    labels = {e.game_id_str: float(e.margin) for e in eval_examples}
    candidate_arms: list[CandidateArm] = []
    cp = dict(checkpoints_by_game or {})
    for arm_name, pred_map in preds_by_arm.items():
        predictions = {
            e.game_id_str: float(pred_map[e.game_id])
            for e in eval_examples
            if e.game_id in pred_map
        }
        records = {
            e.game_id_str: SnapshotRecord(
                model_id=f"m12-direct-margin-v2:{arm_name}",
                config_hash=config_hash,
                as_of_date=cp.get(e.game_id, e.day),
                season=e.season,
            )
            for e in eval_examples
        }
        candidate_arms.append(
            CandidateArm(
                name=arm_name,
                predictions=predictions,
                snapshot_records=records,
                tuning_audit="tuning_unverified",
                ancestor_label="weekly_head_checkpoint_strictly_before_origin",
            )
        )
    panel = build_panel(
        history,
        eval_games,
        eval_labels=labels,
        candidate_arms=candidate_arms,
        config=resolved_config,
    )
    scored = score_panel(panel, labels, draws=int(draws), seed=BOOTSTRAP_SEED)
    return {
        "available": True,
        "claim_bearing": True,
        "panel_config": {
            "prior_half_life": float(resolved_config.prior_half_life),
            "prior_ridge": float(resolved_config.prior_ridge),
            "exclude_disrupted_from_fit": bool(resolved_config.exclude_disrupted_from_fit),
            "min_train": int(resolved_config.min_train),
        },
        "panel_config_source": resolved_source,
        "panel_selection_scores_pre2021": selection_scores,
        "eligibility": [c.record() for c in panel.eligibility],
        "scored": scored,
    }


# --- evidence runner --------------------------------------------------------------------------


def _f(value: Any) -> float | None:
    if value is None:
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _scope_summary(
    scores_by_arm: Mapping[str, Mapping[int, SeasonScoreV2]],
    seasons: Sequence[int],
    fixture: Mapping[int, Mapping[int, Mapping[str, float]]],
    comparator_names: Sequence[str],
    *,
    draws: int,
    pooled_gold: bool,
) -> dict[str, Any]:
    """Metrics + paired week contrasts for one scope (fold or pooled Gold).

    All arms and comparators are scored on the identical example keys of
    ``seasons`` (the caller supplies SeasonScores built on the same keys).
    """
    seasons_sorted = sorted(int(s) for s in seasons)
    reference = scores_by_arm[ARM_C]
    margin = np.concatenate([reference[s].margin for s in seasons_sorted])
    weeks = np.concatenate([reference[s].week_ords for s in seasons_sorted])
    out: dict[str, Any] = {
        "seasons": seasons_sorted,
        "n_games": int(margin.size),
        "arms": {},
        "comparators": {},
        "contrasts_week": {},
    }
    preds_by_arm: dict[str, FloatArray] = {}
    for arm_name in (ARM_A, ARM_B, ARM_C):
        pred = np.concatenate([scores_by_arm[arm_name][s].pred for s in seasons_sorted])
        prob = np.concatenate([scores_by_arm[arm_name][s].prob for s in seasons_sorted])
        preds_by_arm[arm_name] = pred
        out["arms"][arm_name] = arm_metrics_v2(margin, pred, prob)
    comp_preds: dict[str, FloatArray] = {}
    for comp in comparator_names:
        preds = np.concatenate(
            [
                np.array(
                    [fixture[s][e.game_id][comp] for e in reference[s].examples],
                    dtype=np.float64,
                )
                for s in seasons_sorted
            ]
        )
        comp_preds[comp] = preds
        out["comparators"][comp] = {
            "n": int(margin.size),
            "margin_rmse": _f(np.sqrt(np.mean((margin - preds) ** 2))),
            "margin_mae": _f(np.mean(np.abs(margin - preds))),
            "margin_mse": _f(np.mean((margin - preds) ** 2)),
            "bias_pred_minus_actual": _f(np.mean(preds - margin)),
            "note": "margin-only comparator record on identical keys",
        }

    def add_contrast(key: str, cand: FloatArray, ctrl: FloatArray) -> None:
        out["contrasts_week"][key] = paired_week_contrast(
            margin, cand, ctrl, weeks, draws=int(draws), cluster="week"
        )

    add_contrast(f"{ARM_B}_minus_{ARM_A}", preds_by_arm[ARM_B], preds_by_arm[ARM_A])
    add_contrast(f"{ARM_C}_minus_{ARM_B}", preds_by_arm[ARM_C], preds_by_arm[ARM_B])
    add_contrast(f"{ARM_C}_minus_{ARM_A}", preds_by_arm[ARM_C], preds_by_arm[ARM_A])
    for arm_name in (ARM_A, ARM_B, ARM_C):
        add_contrast(
            f"{arm_name}_minus_ten_arm_reference",
            preds_by_arm[arm_name],
            comp_preds["ten_arm_reference"],
        )
    if pooled_gold:
        for comp in comparator_names:
            if comp != "ten_arm_reference":
                add_contrast(f"{ARM_C}_minus_{comp}", preds_by_arm[ARM_C], comp_preds[comp])
    return out


def run_evidence_v2(
    *,
    data_root: Path,
    ratings_csv: Path,
    ratings_sha256: str | None = None,
    pace_csv: Path | None = None,
    refit_pace: bool = False,
    reference_fixture: Path,
    turnover_history_seasons: Sequence[int] = (2019, 2020, 2021),
    include_turnover: bool = True,
    bootstrap_draws: int = BOOTSTRAP_DRAWS,
    extended_universe: bool = False,
    dev_panel_pre2021_config: bool = False,
) -> dict[str, Any]:
    """Full real-data run: build, walk-forward score, compare, assemble evidence.

    ``ratings_sha256`` is REQUIRED (fail-closed pin; no unpinned ratings
    input, even though the computed sha is always recorded in evidence).
    """
    from bil.evaluation.m12_panels import holm_family

    if ratings_sha256 is None:
        raise ValueError(
            "ratings sha256 pin required (fail-closed): pass ratings_sha256 / "
            "--ratings-sha256 with the expected CSV SHA-256"
        )
    started = time.perf_counter()
    ratings = load_ratings_source(ratings_csv, expected_sha256=ratings_sha256)
    present_seasons = ratings.seasons
    if pace_csv is not None and refit_pace:
        raise ValueError("--pace-csv and --refit-pace are mutually exclusive")
    pace_info: dict[str, Any]
    if refit_pace and extended_universe:
        pace_by_game, pace_ext_info = build_pace_rolling_extended(data_root, present_seasons)
        pace_info = {"n_games": len(pace_by_game), **pace_ext_info}
    elif refit_pace:
        pace_by_game = build_pace_rolling(data_root, present_seasons)
        pace_info = {
            "source": "m12_pace.predict_schedule rolling_team refit",
            "n_games": len(pace_by_game),
        }
    elif pace_csv is not None:
        pace_by_game = load_pace_csv_v2(pace_csv)
        pace_info = {
            "source": "553 predictions CSV (pace_rolling_team, per-48)",
            "path": str(pace_csv),
            "sha256": _sha256_file(pace_csv),
            "n_games": len(pace_by_game),
        }
    else:
        raise ValueError("a pace source is required (--pace-csv or --refit-pace)")
    context_by_game, context_info = load_context_ledger(data_root, seasons=present_seasons)
    fixture = load_fixture_regular(reference_fixture)
    fixture_ids = fixture["ids_by_season"]
    eval_seasons = sorted(s for s in fixture_ids if s in present_seasons)
    tov_by_game: dict[tuple[int, str], float] | None = None
    tov_info: dict[str, Any] = {"included": False}
    if include_turnover:
        tov_by_game, tov_info = load_turnover_predictions(
            data_root,
            eval_seasons=present_seasons,
            history_seasons=turnover_history_seasons,
        )
        tov_info = {"included": True, **tov_info}
    examples, build_counts = build_examples_v2(
        data_root=data_root,
        ratings=ratings,
        pace_by_game=pace_by_game,
        context_by_game=context_by_game,
        tov_by_game=tov_by_game,
        extended_universe=bool(extended_universe),
    )
    # Fail-closed margin cross-check against the fixture on aligned keys.
    margin_by_game: dict[int, float] = fixture["margin_by_game"]
    for e in examples:
        ref_margin = margin_by_game.get(e.game_id)
        if ref_margin is not None and abs(ref_margin - e.margin) > 1e-9:
            raise ValueError(
                f"margin mismatch for game {e.game_id}: {e.margin} vs fixture {ref_margin}"
            )
    scores = score_all_seasons(examples, eval_seasons=eval_seasons, fixture_regular_ids=fixture_ids)
    comparator_names = ["ten_arm_reference", "team_daily"] + list(fixture["arms10"])
    folds: dict[str, Any] = {}
    for season in eval_seasons:
        label = (
            "gold_2023_24"
            if season == 2023
            else "gold_2024_25"
            if season == 2024
            else "silver_2025_26"
            if season == 2025
            else f"eval_{season}"
        )
        summary = _scope_summary(
            scores,
            [season],
            fixture["regular_by_season"],
            comparator_names,
            draws=int(bootstrap_draws),
            pooled_gold=False,
        )
        for arm_name in (ARM_A, ARM_B, ARM_C):
            summary["arms"][arm_name]["checkpoints"] = list(scores[arm_name][season].checkpoints)
        summary["season"] = int(season)
        summary["label"] = label
        folds[label] = summary
    pooled_gold_seasons = [s for s in GOLD_SEASONS if s in scores.get(ARM_C, {})]
    pooled: dict[str, Any] = {"available": bool(pooled_gold_seasons)}
    if pooled_gold_seasons:
        pooled = _scope_summary(
            scores,
            pooled_gold_seasons,
            fixture["regular_by_season"],
            comparator_names,
            draws=int(bootstrap_draws),
            pooled_gold=True,
        )
        pooled["available"] = True
        contrasts = pooled.get("contrasts_week", {})
        holm_keys = [f"{ARM_C}_minus_ten_arm_reference"] + [
            f"{ARM_C}_minus_{c}" for c in comparator_names if c != "ten_arm_reference"
        ]
        pvals = {
            k: (contrasts[k].get("p_two_sided") if k in contrasts else None) for k in holm_keys
        }
        pooled["holm_family_c_vs_reference"] = {
            "family": "pooled Gold: c vs ten-arm and c vs each comparator on identical keys",
            "tests": holm_family(pvals),
        }
    # Pool-season diagnostics (warm-start/OOF seasons not scored vs fixture).
    pool_diagnostics: dict[str, Any] = {}
    for season in present_seasons:
        if season in eval_seasons:
            continue
        entry: dict[str, Any] = {"season": int(season), "arms": {}}
        if season in scores.get(ARM_C, {}):
            sc = scores[ARM_C][season]
            for a in (ARM_A, ARM_B, ARM_C):
                s_a = scores[a][season]
                entry["arms"][a] = arm_metrics_v2(s_a.margin, s_a.pred, s_a.prob)
        pool_diagnostics[str(season)] = entry
    # Dev panel (available only with true 2021/2022 ratings coverage).
    preds_by_arm: dict[str, dict[int, float]] = {}
    checkpoints_by_game: dict[int, date] = {}
    for a in (ARM_A, ARM_B, ARM_C):
        mapping: dict[int, float] = {}
        for season, sc in scores.get(a, {}).items():
            for e, p in zip(sc.examples, sc.pred, strict=True):
                mapping[e.game_id] = float(p)
                for entry in sc.checkpoints:
                    if e.week_monday_ord == date.fromisoformat(entry["week_monday"]).toordinal():
                        checkpoints_by_game[e.game_id] = date.fromisoformat(
                            entry["checkpoint_date"]
                        )
        preds_by_arm[a] = mapping
    dev_panel = dev_panel_evaluation(
        examples,
        preds_by_arm,
        checkpoints_by_game,
        draws=int(bootstrap_draws),
        use_pre2021_selected_config=bool(dev_panel_pre2021_config),
    )
    silver: dict[str, Any] = {}
    if "silver_2025_26" in folds:
        silver = {
            "arms": {
                a: {
                    k: v
                    for k, v in folds["silver_2025_26"]["arms"][a].items()
                    if k != "checkpoints"
                }
                for a in (ARM_A, ARM_B, ARM_C)
                if a in folds["silver_2025_26"]["arms"]
            },
            "comparators": folds["silver_2025_26"].get("comparators", {}),
            "contrasts_week": folds["silver_2025_26"].get("contrasts_week", {}),
            "note": "Silver 2025-26 is development-exposed; reported, decides nothing",
        }
    evidence: dict[str, Any] = {
        "version": VERSION,
        "evidence_label": EVIDENCE_LABEL,
        "evidence_note": (
            "Retrospective replay only. Gold 2023-25 previously inspected; Silver "
            "2025-26 development-exposed. No prospective claim; a margin gain cannot "
            "establish superior player attribution. Selection/tuning never touched "
            "eval folds: penalties, Platt rule, turnover lam and pace arm are the "
            "predeclared constants in the scheme block."
        ),
        "scheme": {
            "ratings_source": "pluggable sha-pinned CSV with v1 RATING_FIELDNAMES; "
            "fold_label<->season_start_year 1:1 fail-closed; residual_fit_through < origin_date per row",
            "examples": "all regular-season loader games in ratings seasons; "
            "minutes-weighted netdiff as #570; as-of ratings exact origin else latest strictly earlier (counted)",
            "features": list(ALL_FEATURES),
            "penalties": FEATURE_PENALTIES,
            "pace_units": "rolling_team is per-48 possessions (~100), #553; enters as pace-100 and netdiff*(pace-100)/100 only",
            "context": "pinned game-context-v3-release; forecast fields only; missing -> neutral substitutions, counted",
            "turnover": "#640 logistic_roles weekly Monday refit on strictly earlier games, lam=1000 frozen; missing -> 0.140 prior flagged",
            "head": "ridge, unpenalized intercept, weekly Monday checkpoints, warm start from all earlier source seasons, known_ord=day+1<checkpoint, <30 fallback possession form",
            "probability": "arm a Phi(pred/sigma); arms b/c OOF Platt logit P=alpha+beta*pred/sigma_cal on earlier-season OOF only (>=200, both classes; else identity fallback); log loss/Brier/reliability slope reported",
            "minutes": "pure39 parity primary; availability view pluggable and withheld n=0 historically (no backfill)",
            "arms": {
                k: {
                    "features": list(v.features),
                    "calibrate": v.calibrate,
                    "minutes_view": v.minutes_view,
                }
                for k, v in ARM_SPECS.items()
            },
            "bootstrap": f"paired Monday-week (m12_panels.paired_bootstrap), draws={int(bootstrap_draws)}, seed={BOOTSTRAP_SEED}",
            "comparators": "fixture ten-arm ensemble + team_daily + 10 M11 arms on identical regular-season keys (margin records)",
            "dev_folds": "2021/2022 vs prior_only_team/b2b_control via m12_panels when ratings cover them; unavailable on v1 #548 ratings (see dev_panel block)",
            "known_limitations": [
                "loader universe: default darko #536 loader (2018-2025); --extended-universe switches to the additive BOX_PINS loader (2003-2025 pins) for pre-2018 history seasons, with orientation verified against the darko loader on the 2018-2025 overlap",
                "context ledger is a retrospective date proxy; altitude flag is Denver/SLC venue only",
                "arm (d) has no historical records (n=0); live #170/#489 views are synthetic/live only",
                "exploratory 2022-23 #548 fold is warm-start/OOF pool only, not a dev claim",
            ],
        },
        "inputs": {
            "extended_universe": bool(extended_universe),
            "ratings_csv": {
                "path": str(ratings_csv),
                "sha256": ratings.sha256,
                "seasons": present_seasons,
                "fold_by_season": {str(k): v for k, v in ratings.fold_by_season.items()},
            },
            "pace": pace_info,
            "context_ledger": context_info,
            "turnover": tov_info,
            "reference_fixture": {
                "path": str(reference_fixture),
                "manifest_sha256": fixture["manifest_sha256"],
                "ten_arm_sigma_12heads_rms": fixture["ten_arm_sigma"],
                "pinned_ensemble_mse_abs_gaps": fixture["pinned_checks"],
                "arms10": fixture["arms10"],
                "regular_games_by_season": {
                    str(k): len(v) for k, v in fixture["ids_by_season"].items()
                },
            },
            "build_counts": build_counts,
            "module_sha256": _sha256_file(Path(__file__)),
        },
        "folds": folds,
        "pooled_gold": pooled,
        "silver": silver,
        "pool_season_diagnostics": pool_diagnostics,
        "dev_panel": dev_panel,
        "availability_arm_d": {
            "status": "withheld_no_historical_availability_records",
            "n_scored": 0,
            "note": "No historical #170/#489 records exist in the pins; score via "
            "MappingAvailabilityMinutes + build_examples_v2(minutes_provider=...) live. "
            "Pure39 parity is used for every historical arm.",
        },
        "pinned_570_v1_reference": {
            "gold_rmse_direct_game_trained": 14.093,
            "silver_rmse_direct_game_trained": 14.617,
            "gold_rmse_ten_arm": 13.934,
            "silver_rmse_ten_arm": 14.414,
            "source": "docs/research/m12-direct-margin-issue-570.md (published #570 table)",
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
    parser.add_argument(
        "--ratings-csv",
        type=Path,
        required=True,
        help="sha-pinned ratings CSV (v1 RATING_FIELDNAMES)",
    )
    parser.add_argument(
        "--ratings-sha256",
        type=str,
        required=True,
        help="expected ratings CSV sha256 (REQUIRED fail-closed pin)",
    )
    pace_group = parser.add_mutually_exclusive_group(required=True)
    pace_group.add_argument(
        "--pace-csv", type=Path, default=None, help="#553 predictions CSV with pace_rolling_team"
    )
    pace_group.add_argument(
        "--refit-pace", action="store_true", help="regenerate rolling_team via m12_pace (heavy)"
    )
    parser.add_argument(
        "--reference-fixture", type=Path, required=True, help="#536 fixture directory (verifies)"
    )
    parser.add_argument(
        "--output", type=Path, required=True, help="evidence JSON (must not exist; outside repo)"
    )
    parser.add_argument("--turnover-history-seasons", type=str, default="2019,2020,2021")
    parser.add_argument(
        "--no-turnover",
        action="store_true",
        help="withhold turnover channel (arm c then has flagged priors only; not for claims)",
    )
    parser.add_argument("--bootstrap-draws", type=int, default=BOOTSTRAP_DRAWS)
    parser.add_argument(
        "--extended-universe",
        action="store_true",
        help="BOX_PINS extended game/minutes universe (pre-2018 history seasons; pinned sha-verified)",
    )
    parser.add_argument(
        "--dev-panel-pre2021-config",
        action="store_true",
        help="claim-bearing dev panel: select the m12_panels prior config via the #39 grid "
        "on pre-2021 seasons only (2018-2020, per #637) instead of withholding the dev block",
    )
    args = parser.parse_args(argv)
    output: Path = args.output.resolve()
    _require_outside_repo(output)
    if output.exists():
        raise FileExistsError(f"refusing to overwrite output {output}")
    history_seasons = tuple(
        int(s) for s in str(args.turnover_history_seasons).split(",") if s.strip()
    )
    evidence = run_evidence_v2(
        data_root=args.data_root.resolve(),
        ratings_csv=args.ratings_csv.resolve(),
        ratings_sha256=args.ratings_sha256,
        pace_csv=args.pace_csv.resolve() if args.pace_csv else None,
        refit_pace=bool(args.refit_pace),
        reference_fixture=args.reference_fixture.resolve(),
        turnover_history_seasons=history_seasons,
        include_turnover=not bool(args.no_turnover),
        bootstrap_draws=int(args.bootstrap_draws),
        extended_universe=bool(args.extended_universe),
        dev_panel_pre2021_config=bool(args.dev_panel_pre2021_config),
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8") as handle:
        json.dump(evidence, handle, indent=2, sort_keys=True)
        handle.write("\n")
    pooled = evidence.get("pooled_gold", {})
    arms = pooled.get("arms", {}) if isinstance(pooled, dict) else {}
    print(
        json.dumps(
            {
                "version": evidence["version"],
                "pooled_gold_rmse": {
                    a: arms.get(a, {}).get("margin_rmse") for a in (ARM_A, ARM_B, ARM_C)
                },
                "runtime_seconds": evidence["runtime_seconds"],
                "output": str(output),
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
