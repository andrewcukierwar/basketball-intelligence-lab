"""Regularized ensembles and recent team form beyond projected roster strength (#639).

Question: does a team's recent error after subtracting projected roster
strength persist?  This module reuses the #637 chronological panel machinery
by import (``bil.evaluation.m12_panels``: dated ``prior_only_team`` /
``b2b_control`` controls, ``build_panel``, parent snapshot arms, paired
week bootstrap and Holm) and adds, on the same dev folds (2021-22, 2022-23):

* weekly-expanding stack variants (OLS, equal-calibrated, ridge toward an
  equal-calibrated blend, nonnegative simplex with a free common scale)
  fitted only on matured out-of-fold games with ``known_ord`` strictly
  before each Monday checkpoint (fatal fail-closed on/after 2023-07-01);
  the team residual state instead updates daily, after each game day,
  using strictly-earlier days only (the #637 causality convention).  Only the
  #637-eligible parents (``pipm_classic`` / ``bpm_bpm2``,
  ``pre_dev_constants``) may enter primary contrasts/Holm; stacks built on
  the other publisher arms (dev-tuned / tuning-unverified per the #651
  ancestry audit, including the DARKO+EPM v2 two-arm baseline) are
  ``diagnostic_only`` and excluded from every Holm family;
* one shrunk team residual state (init 0, updated exactly once per matured
  game day, per-game decay and a declared season-boundary roster-churn
  shrink), compared with adding raw ``team_daily`` (``x_prior``, coeff 1);
* zero / ridge / additive-spline / depth-two boosted corrections of the
  out-of-fold errors of the ridge stack on identical
  context/support/turnover-proxy/disagreement features, fitted weekly on
  matured pools only (numeric constants below are fixed in this module
  before any run; no dev-fold search is performed in-run);
* probability recalibration (logit on the margin prediction) fitted
  independently of the margin head on earlier matured games only.  It
  changes probabilities, never margins, and a calibration-only gain
  cannot pass the margin gate (stop rule).

Primary metric is final margin RMSE vs BOTH dated controls in both folds
(pooled 95% week upper bound < 0, Holm-rejected pooled, coverage and
safety gates); win log loss / Brier / calibration / bias / interval
coverage / seasonal stability / cost are secondary.  Recency and team-ID
placebos for the team state are reported unadjusted.  Playoffs never enter
the dev panels.  The frozen #536 reference (actual frozen OLS ensemble)
appears only in the labelled exposed post-selection stress block.

The team state is a game-level forecasting term only: nothing here writes
or exports neutral player ratings, and no function returns player-level
effects.

CLI (refuses overwrite, exclusive-create, output outside the repo)::

    python -m bil.evaluation.m12_ensemble_teamform --data-root "$ROOT/data" \
        --fixture /private/tmp/bil570/reference-v1 \
        --output /tmp/bil639/ensemble-teamform-evidence.json
"""

from __future__ import annotations

import argparse
import json
import math
import resource
import sys
import time
from collections.abc import Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bil.evaluation.m12_panels import (
    ARM_AUDIT,
    B2B_CONTROL,
    BOOTSTRAP_DRAWS,
    BOOTSTRAP_SEED,
    CONTROL_ARMS,
    DEV_CUTOFF,
    DEV_FOLDS,
    PRIOR_ONLY,
    ForecastGame,
    HistoryGame,
    Panel,
    PanelConfig,
    analytic_illustration,
    benchmark_counts_check,
    build_panel,
    compute_prior_diffs,
    earlier_only_pace,
    feature_pins,
    holm_family,
    monday_ord,
    paired_bootstrap,
    reproduction_from_fixture,
    select_prior_config,
)

FloatArray = NDArray[np.float64]
BoolArray = NDArray[np.bool_]
IntArray = NDArray[np.int64]

VERSION = "m12-ensemble-teamform-issue-639-v1"
EVIDENCE_LABEL = "retrospective_replay_development"

# --- predeclared fixed constants (set in-module before any run; no in-run dev search) ---
MIN_STACK_TRAIN = 120
MIN_CORR_TRAIN = 300
MIN_PROB_TRAIN = 120
RIDGE_SCALE_PENALTY = 10.0  # toward calibrated scale b=1 (ridge-to-equal stack)
RIDGE_DEV_PENALTY = 100.0  # toward equal weights (deviation coefs)
SIMPLEX_GRID_STEP = 0.01
STATE_ALPHA = 0.08
STATE_PER_GAME_DECAY = 0.99
STATE_SEASON_CHURN_SHRINK = 0.5
STATE_CLIP = 15.0
CORR_RIDGE_LAMBDA = 50.0
SPLINE_RIDGE_LAMBDA = 50.0
SPLINE_HINGE_LAMBDA = 200.0
GBM_TREES = 60
GBM_LEARNING_RATE = 0.06
GBM_MIN_LEAF = 25
GBM_N_BINS = 16
GBM_LEAF_LAMBDA = 1.0
CORRECTION_CLIP = 10.0
LOGIT_CAL_B_PENALTY = 0.01
LOGISTIC_NORMAL_FACTOR = 1.702  # Phi(z) ~= sigmoid(1.702 z)
PROB_FALLBACK_SIGMA = 13.5
SAFETY_MAX_REL_HARM = 0.02
MIN_COVERAGE = 0.95
MIN_WEEKS = 20

ELIGIBLE_PARENTS: tuple[str, ...] = tuple(
    arm for arm, (audit, _line) in sorted(ARM_AUDIT.items()) if audit == "pre_dev_constants"
)
DARKO_EPM_PARENTS: tuple[str, ...] = ("darko_dpm", "epm_v2")

PRIMARY_CANDIDATES: tuple[str, ...] = (
    "stack_ols_elig",
    "stack_ridge_elig",
    "stack_simplex_elig",
    "stack_equalcal_elig",
    "teamform_state_on_b2b",
    "teamform_state_on_ridge_stack",
    "raw_teamdaily_on_ridge_stack",
    "corr_ridge_on_ridge_stack",
    "corr_spline_on_ridge_stack",
    "corr_boosted_on_ridge_stack",
)
DIAGNOSTIC_CANDIDATES: tuple[str, ...] = (
    "darko_epm_equalcal_diag",
    "darko_epm_ols_diag",
    "darko_epm_ridge_diag",
    "darko_epm_simplex_diag",
    "stack_equalcal_all10_diag",
    "stack_ols_all10_diag",
    "stack_ridge_all10_diag",
    "stack_simplex_all10_diag",
    "teamform_state_on_b2b_teamid_placebo",
    "teamform_state_on_b2b_recency_placebo",
    "teamform_state_on_b2b_global_shuffle_null",
)
# Parents/bases each primary candidate is built from (asserted eligible at run start).
PRIMARY_PARENTS: Mapping[str, tuple[str, ...]] = {
    "stack_ols_elig": ELIGIBLE_PARENTS,
    "stack_ridge_elig": ELIGIBLE_PARENTS,
    "stack_simplex_elig": ELIGIBLE_PARENTS,
    "stack_equalcal_elig": ELIGIBLE_PARENTS,
    "teamform_state_on_b2b": (B2B_CONTROL,),
    "teamform_state_on_ridge_stack": ELIGIBLE_PARENTS,
    "raw_teamdaily_on_ridge_stack": ELIGIBLE_PARENTS,
    "corr_ridge_on_ridge_stack": ELIGIBLE_PARENTS,
    "corr_spline_on_ridge_stack": ELIGIBLE_PARENTS,
    "corr_boosted_on_ridge_stack": ELIGIBLE_PARENTS,
}
ALPHA_GRID_DIAGNOSTIC: tuple[float, ...] = (0.005, 0.01, 0.02, 0.04, 0.08)
PLACEBO_SEEDS: tuple[int, ...] = (535, 1001, 1002, 1003, 1004, 1005)
STACK_KINDS: Mapping[str, str] = {
    "ols": "ols",
    "equal_calibrated": "equal_calibrated",
    "ridge_to_equal": "ridge_to_equal",
    "simplex_common_scale": "simplex_common_scale",
}
FEATURE_NAMES: tuple[str, ...] = (
    "b2b_diff",
    "home_ind",
    "neutral_site",
    "rest_diff_days",
    "support_min_log1p",
    "support_diff_games",
    "early_season_churn_proxy",
    "disagreement_eligible_parents",
    "disagreement_base_vs_b2b",
    "abs_base_pred",
)

# Committed #637 (#651 repair) panel RMSEs: fresh runs must match within tolerance.
COMMITTED_637_RMSE: dict[str, dict[str, float]] = {
    "pooled": {
        "arc": 13.81869884935083,
        "b2b_control": 13.564513568802507,
        "bpm_bpm2": 13.83043847067441,
        "current_pulse": 13.717278109596485,
        "darko_dpm": 13.63949261087788,
        "ei_daily": 13.601012486574682,
        "epm_v2": 13.581480118809854,
        "lebron": 13.715400420503393,
        "openrapm": 13.609392621759977,
        "pipm_classic": 14.578031776611137,
        "prior_only_team": 13.62244126305484,
        "xpm": 13.591691726454771,
    },
    "2021": {
        "arc": 14.207105352691935,
        "b2b_control": 14.182599778735309,
        "bpm_bpm2": 14.308337999084273,
        "current_pulse": 14.238860143679407,
        "darko_dpm": 14.149050543636509,
        "ei_daily": 14.12795412964559,
        "epm_v2": 14.085156704529577,
        "lebron": 14.15257740488034,
        "openrapm": 14.172015493100014,
        "pipm_classic": 15.278709473816267,
        "prior_only_team": 14.242309329732066,
        "xpm": 14.056680399911706,
    },
    "2022": {
        "arc": 13.419054857761482,
        "b2b_control": 12.916885082428806,
        "bpm_bpm2": 13.335423513566507,
        "current_pulse": 13.175063539913875,
        "darko_dpm": 13.110144395772458,
        "ei_daily": 13.052815536525097,
        "epm_v2": 13.058390599308174,
        "lebron": 13.263821854516884,
        "openrapm": 13.02248486003201,
        "pipm_classic": 13.841931143250397,
        "prior_only_team": 12.972988741496124,
        "xpm": 13.110221360018913,
    },
}
STEP0_TOLERANCE = 1e-4


def _check_dev_game(g: ForecastGame) -> None:
    if g.day >= DEV_CUTOFF:
        raise ValueError(f"game {g.game_id}: day {g.day} on/after dev cutoff {DEV_CUTOFF}")
    if g.season not in DEV_FOLDS:
        raise ValueError(f"game {g.game_id}: season {g.season} is not a dev fold")


def _sorted_games(games: Sequence[ForecastGame]) -> list[ForecastGame]:
    out = sorted(games, key=lambda g: (g.day, g.game_id))
    ids = [g.game_id for g in out]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate game keys")
    for g in out:
        _check_dev_game(g)
    return out


def _week_groups(games: Sequence[ForecastGame]) -> list[tuple[int, int, date, list[ForecastGame]]]:
    """(fold, week_monday_ord, first_day, games) per Monday week, chronological."""
    by_key: dict[tuple[int, int], list[ForecastGame]] = {}
    for g in games:
        by_key.setdefault((g.season, monday_ord(g.day)), []).append(g)
    out: list[tuple[int, int, date, list[ForecastGame]]] = []
    for (fold, week_ord), glist in sorted(by_key.items(), key=lambda kv: min(x.day for x in kv[1])):
        glist_sorted = sorted(glist, key=lambda g: (g.day, g.game_id))
        out.append((fold, week_ord, glist_sorted[0].day, glist_sorted))
    return out


def _rmse(errors: FloatArray) -> float:
    return float(np.sqrt(np.mean(errors**2)))


# --- stack fits -----------------------------------------------------------------------------


@dataclass(frozen=True)
class StackModel:
    kind: str
    intercept: float
    coef: tuple[float, ...]
    n_train: int
    train_max_day: date | None = None
    fallback: bool = False
    cond_number: float | None = None
    parent_mean: tuple[float, ...] = ()

    @property
    def scale_sum(self) -> float:
        return float(sum(self.coef))


def _cond_centered(x: FloatArray) -> float | None:
    if x.shape[0] <= x.shape[1]:
        return None
    centered = x - np.mean(x, axis=0, keepdims=True)
    try:
        cond = float(np.linalg.cond(centered))
    except np.linalg.LinAlgError:
        return None
    return cond if math.isfinite(cond) else None


def _fit_ab(z: FloatArray, y: FloatArray) -> tuple[float, float, float]:
    """OLS y ~ a + s*z. Returns (a, s, sse)."""
    zm = float(np.mean(z))
    ym = float(np.mean(y))
    var = float(np.sum((z - zm) ** 2))
    s = float(np.sum((z - zm) * (y - ym)) / var) if var > 0 else 0.0
    a = ym - s * zm
    sse = float(np.sum((y - a - s * z) ** 2))
    return a, s, sse


def _project_simplex(v: FloatArray) -> FloatArray:
    u = np.sort(v)[::-1]
    css = np.cumsum(u) - 1.0
    ind = np.arange(1, v.size + 1, dtype=np.float64)
    cond = u - css / ind > 0
    rho = int(np.max(np.flatnonzero(cond))) if np.any(cond) else v.size - 1
    theta = css[rho] / float(rho + 1)
    projected: FloatArray = np.asarray(np.maximum(v - theta, 0.0), dtype=np.float64)
    return projected


def _simplex_fit(x: FloatArray, y: FloatArray) -> tuple[float, tuple[float, ...]]:
    n, k = x.shape
    if k == 2:
        best: tuple[float, float, float, float, float] | None = None  # (sse, dist, a, w1, s)
        steps = int(round(1.0 / SIMPLEX_GRID_STEP))
        for i in range(steps + 1):
            w1 = i * SIMPLEX_GRID_STEP
            z = w1 * x[:, 0] + (1.0 - w1) * x[:, 1]
            a, s, sse = _fit_ab(z, y)
            if s < 0:
                a, s = float(np.mean(y)), 0.0
                sse = float(np.sum((y - a) ** 2))
            cand = (sse, abs(w1 - 0.5), a, w1, s)
            if best is None or cand < best:
                best = cand
        assert best is not None
        _sse, _dist, a, w1, best_s = best
        return a, (best_s * w1, best_s * (1.0 - w1))
    # K > 2: alternating fits + projected gradient on the simplex (deterministic).
    w = np.full(k, 1.0 / k, dtype=np.float64)
    gram = (x.T @ x) / float(n)
    vec = np.full(k, 1.0 / math.sqrt(k), dtype=np.float64)
    for _ in range(30):  # power iteration for the Lipschitz constant
        nxt = gram @ vec
        norm = float(np.linalg.norm(nxt))
        if norm <= 0:
            break
        vec = nxt / norm
    lip = float(vec @ gram @ vec)
    a, s, _sse = _fit_ab(x @ w, y)
    for _ in range(300):
        z = x @ w
        a, s, _sse = _fit_ab(z, y)
        resid = y - a - s * z
        grad = -2.0 * s * (x.T @ resid) / float(n)
        step_denom = (s * s) * lip
        if step_denom <= 0:
            break
        w_new = _project_simplex(w - grad / step_denom)
        if float(np.max(np.abs(w_new - w))) < 1e-10:
            w = w_new
            break
        w = w_new
    a, s, _sse = _fit_ab(x @ w, y)
    if s < 0:
        return float(np.mean(y)), tuple(0.0 for _ in range(k))
    return a, tuple(float(v) for v in (s * w))


def fit_stack(x: FloatArray, y: FloatArray, kind: str) -> StackModel:
    """Fit one stack variant on a training pool. All tuning is pool-internal."""
    if kind not in STACK_KINDS:
        raise ValueError(f"unknown stack kind {kind!r}")
    x_arr = np.asarray(x, dtype=np.float64)
    y_arr = np.asarray(y, dtype=np.float64)
    if (
        x_arr.ndim != 2
        or y_arr.ndim != 1
        or x_arr.shape[0] != y_arr.shape[0]
        or x_arr.shape[0] == 0
    ):
        raise ValueError("fit_stack: shape mismatch")
    if not (np.isfinite(x_arr).all() and np.isfinite(y_arr).all()):
        raise ValueError("fit_stack: non-finite inputs")
    n, k = x_arr.shape
    cond = _cond_centered(x_arr)
    pmean = tuple(float(v) for v in np.mean(x_arr, axis=0))
    if kind == "ols":
        design = np.column_stack([np.ones(n), x_arr])
        beta, *_rest = np.linalg.lstsq(design, y_arr, rcond=None)
        return StackModel(
            kind, float(beta[0]), tuple(float(v) for v in beta[1:]), n, None, False, cond, pmean
        )
    if kind == "equal_calibrated":
        m = np.mean(x_arr, axis=1)
        a, b, _sse = _fit_ab(m, y_arr)
        return StackModel(kind, a, tuple(b / k for _ in range(k)), n, None, False, cond, pmean)
    if kind == "ridge_to_equal":
        m = np.mean(x_arr, axis=1)
        dev = x_arr - m[:, None]
        design = np.column_stack([np.ones(n), m, dev])
        prior = np.zeros(k + 2, dtype=np.float64)
        prior[1] = 1.0
        penalties = np.array([0.0, RIDGE_SCALE_PENALTY] + [RIDGE_DEV_PENALTY] * k, dtype=np.float64)
        beta = np.linalg.solve(
            design.T @ design + np.diag(penalties), design.T @ y_arr + penalties * prior
        )
        b = float(beta[1])
        w_dev = np.asarray(beta[2:], dtype=np.float64)
        coef = b / k + w_dev - float(np.mean(w_dev))
        return StackModel(
            kind, float(beta[0]), tuple(float(v) for v in coef), n, None, False, cond, pmean
        )
    # simplex_common_scale
    a, coef = _simplex_fit(x_arr, y_arr)
    return StackModel(kind, a, coef, n, None, False, cond, pmean)


def apply_stack(model: StackModel, x: FloatArray) -> FloatArray:
    return model.intercept + np.asarray(x, dtype=np.float64) @ np.asarray(
        model.coef, dtype=np.float64
    )


def generate_stack_preds(
    games: Sequence[ForecastGame],
    labels: Mapping[str, float],
    parent_preds: Mapping[str, Mapping[str, float]],
    armset: Sequence[str],
    kind: str,
    fallback_preds: Mapping[str, float],
    *,
    min_train: int = MIN_STACK_TRAIN,
) -> tuple[dict[str, float], set[str], list[dict[str, Any]]]:
    """Weekly-expanding stack predictions; pools matured strictly before each checkpoint.

    Fail-closed: every game must be a dev fold before 2023-07-01.  Weeks with
    fewer than ``min_train`` matured pool games (or a missing parent for a
    scored game) fall back to ``fallback_preds`` and are labelled.
    """
    if kind not in STACK_KINDS:
        raise ValueError(f"unknown stack kind {kind!r}")
    if not armset:
        raise ValueError("generate_stack_preds: empty armset")
    for arm in armset:
        if arm not in parent_preds:
            raise ValueError(f"generate_stack_preds: unknown parent arm {arm!r}")
    ordered = _sorted_games(games)
    by_id = {g.game_id: g for g in ordered}
    for gid in fallback_preds:
        if gid not in by_id:
            raise ValueError(f"fallback preds for unexpected key {gid}")
    preds: dict[str, float] = {}
    fallback: set[str] = set()
    checkpoints: list[dict[str, Any]] = []
    for fold, week_ord, first_day, week_games in _week_groups(ordered):
        checkpoint_ord = first_day.toordinal()
        pool = [
            g
            for g in ordered
            if g.known_ord < checkpoint_ord
            and g.game_id in labels
            and all(g.game_id in parent_preds[a] for a in armset)
        ]
        pool_max_known = max((g.known_ord for g in pool), default=None)
        if pool_max_known is not None and pool_max_known >= checkpoint_ord:
            raise ValueError("stack pool violates checkpoint chronology")
        model: StackModel | None = None
        if len(pool) >= min_train:
            x = np.array(
                [[parent_preds[a][g.game_id] for a in armset] for g in pool], dtype=np.float64
            )
            y = np.array([labels[g.game_id] for g in pool], dtype=np.float64)
            try:
                fitted = fit_stack(x, y, kind)
                model = StackModel(
                    fitted.kind,
                    fitted.intercept,
                    fitted.coef,
                    fitted.n_train,
                    max(g.day for g in pool),
                    False,
                    fitted.cond_number,
                    fitted.parent_mean,
                )
            except (ValueError, np.linalg.LinAlgError):
                model = None
        for g in week_games:
            if model is not None and all(g.game_id in parent_preds[a] for a in armset):
                xv = np.array([[parent_preds[a][g.game_id] for a in armset]], dtype=np.float64)
                preds[g.game_id] = float(apply_stack(model, xv)[0])
            else:
                if g.game_id not in fallback_preds:
                    raise ValueError(f"no fallback prediction for {g.game_id}")
                preds[g.game_id] = float(fallback_preds[g.game_id])
                fallback.add(g.game_id)
        checkpoints.append(
            {
                "fold_season": fold,
                "week_monday": date.fromordinal(week_ord).isoformat(),
                "checkpoint_date": first_day.isoformat(),
                "kind": kind,
                "armset": list(armset),
                "n_train": len(pool),
                "train_max_day": max((g.day for g in pool), default=None),
                "pool_max_known_before_checkpoint": bool(
                    pool_max_known is None or pool_max_known < checkpoint_ord
                ),
                "fallback": model is None,
                "intercept": model.intercept if model else None,
                "coef": list(model.coef) if model else None,
                "scale_sum": model.scale_sum if model else None,
                "cond_number_centered": model.cond_number if model else None,
                "parent_mean": list(model.parent_mean) if model else None,
            }
        )
    return preds, fallback, checkpoints


def leave_one_arm_out_scores(
    games: Sequence[ForecastGame],
    labels: Mapping[str, float],
    parent_preds: Mapping[str, Mapping[str, float]],
    armset: Sequence[str],
    fallback_preds: Mapping[str, float],
    kind: str = "ridge_to_equal",
) -> dict[str, Any]:
    """RMSE of the weekly stack with each arm dropped, vs the full armset (audit)."""
    ordered = _sorted_games(games)

    def _rmse_of(pred: Mapping[str, float]) -> float:
        errs = [pred[g.game_id] - labels[g.game_id] for g in ordered if g.game_id in labels]
        return float(np.sqrt(np.mean(np.square(np.asarray(errs, dtype=np.float64)))))

    full, _fb, _cp = generate_stack_preds(
        ordered, labels, parent_preds, armset, kind, fallback_preds
    )
    out: dict[str, Any] = {
        "kind": kind,
        "armset": list(armset),
        "full_rmse_pooled": _rmse_of(full),
        "dropped": {},
    }
    for drop in armset:
        sub = tuple(a for a in armset if a != drop)
        if not sub:
            continue
        pred, _f, _c = generate_stack_preds(
            ordered, labels, parent_preds, sub, kind, fallback_preds
        )
        out["dropped"][drop] = {
            "rmse_pooled_without_arm": _rmse_of(pred),
            "delta_rmse_without_minus_full": _rmse_of(pred) - out["full_rmse_pooled"],
        }
    return out


# --- shrunk team residual state -----------------------------------------------------------------


@dataclass(frozen=True)
class TeamStateConfig:
    alpha: float = STATE_ALPHA
    per_game_decay: float = STATE_PER_GAME_DECAY
    season_churn_shrink: float = STATE_SEASON_CHURN_SHRINK
    clip: float = STATE_CLIP


def deranged_team_perm(teams: Sequence[str], seed: int) -> dict[str, str]:
    """Bijection over ``teams`` with no team mapped to itself (deterministic per seed)."""
    ordered = sorted(teams)
    if len(set(ordered)) != len(ordered) or len(ordered) < 2:
        raise ValueError("deranged_team_perm needs >=2 distinct teams")
    rng = np.random.default_rng(int(seed))
    for _attempt in range(1000):
        perm = [ordered[i] for i in rng.permutation(len(ordered)).tolist()]
        if all(perm[i] != ordered[i] for i in range(len(ordered))):
            return dict(zip(ordered, perm, strict=True))
    raise ValueError("derangement search failed (increase attempts)")


def _within_team_signed_residuals(
    ordered: Sequence[ForecastGame],
    labels: Mapping[str, float],
    base_preds: Mapping[str, float],
) -> dict[str, list[float]]:
    """Signed residuals from each team's own perspective, chronological per team."""
    seq: dict[str, list[float]] = {}
    for g in ordered:
        if g.game_id not in labels:
            continue
        e = float(labels[g.game_id]) - float(base_preds[g.game_id])
        seq.setdefault(g.home_team, []).append(e)
        seq.setdefault(g.away_team, []).append(-e)
    return seq


def _within_team_permuted_residuals(
    ordered: Sequence[ForecastGame],
    labels: Mapping[str, float],
    base_preds: Mapping[str, float],
    seed: int,
) -> dict[str, list[float]]:
    """Per-team residual sequences permuted *within* each team (recency placebo).

    Each team's residual multiset is preserved exactly; only its order (timing)
    is destroyed.  Team identity is retained, unlike the global residual shuffle.
    """
    seq = _within_team_signed_residuals(ordered, labels, base_preds)
    rng = np.random.default_rng(int(seed))
    out: dict[str, list[float]] = {}
    for team in sorted(seq):
        values = seq[team]
        out[team] = [values[i] for i in rng.permutation(len(values)).tolist()] if values else []
    return out


def team_state_preds(
    games: Sequence[ForecastGame],
    labels: Mapping[str, float],
    base_preds: Mapping[str, float],
    *,
    config: TeamStateConfig = TeamStateConfig(),
    team_perm: Mapping[str, str] | None = None,
    residual_perm_seed: int | None = None,
    perm_is_update_only: bool = False,
    within_team_residual_perm_seed: int | None = None,
) -> tuple[dict[str, float], dict[str, float], list[dict[str, Any]]]:
    """Base + shrunk team residual state, updated once per matured game day.

    Games on the same day are all predicted from the pre-day state, then each
    matured game updates its two teams exactly once (decay, then an LMS step
    on the innovation ``residual - (s_home - s_away)``).  At a season change
    every state is multiplied once by ``season_churn_shrink`` (declared
    roster-churn reset).  Placebo-only options: ``team_perm`` with
    ``perm_is_update_only=True`` (states updated under permuted identities,
    looked up under true identities — a consistent relabelling would be
    isomorphic); ``residual_perm_seed`` (global residual shuffle across all
    games — a pure-noise null, *not* a recency-only placebo); and
    ``within_team_residual_perm_seed`` (residuals permuted within each team's
    own sequence — the proper recency placebo: identity retained, timing
    destroyed, per-team multisets preserved).
    """
    if residual_perm_seed is not None and within_team_residual_perm_seed is not None:
        raise ValueError("team_state_preds: pass at most one residual-permutation placebo")
    if within_team_residual_perm_seed is not None and team_perm is not None:
        raise ValueError("team_state_preds: within-team placebo does not combine with team_perm")
    ordered = _sorted_games(games)
    for g in ordered:
        if g.game_id not in base_preds:
            raise ValueError(f"teamform: missing base prediction for {g.game_id}")
    teams = sorted({t for g in ordered for t in (g.home_team, g.away_team)})
    if team_perm is not None:
        if set(team_perm) != set(teams) or set(team_perm.values()) != set(teams):
            raise ValueError("team_perm must be a bijection over the teams present")
    residual_seq = [
        float(labels[g.game_id]) - float(base_preds[g.game_id])
        for g in ordered
        if g.game_id in labels
    ]
    if residual_perm_seed is not None:
        rng = np.random.default_rng(int(residual_perm_seed))
        residual_seq = [residual_seq[i] for i in rng.permutation(len(residual_seq)).tolist()]
    resid_iter = iter(residual_seq)
    within_perm: dict[str, list[float]] | None = None
    within_idx: dict[str, int] = {}
    if within_team_residual_perm_seed is not None:
        within_perm = _within_team_permuted_residuals(
            ordered, labels, base_preds, int(within_team_residual_perm_seed)
        )
        within_idx = {t: 0 for t in within_perm}

    def update_key(team: str) -> str:
        return team_perm[team] if team_perm is not None else team

    def lookup_key(team: str) -> str:
        if team_perm is not None and perm_is_update_only:
            return team
        return update_key(team)

    states_perm_space = {update_key(t): 0.0 for t in teams}
    preds: dict[str, float] = {}
    corrections: dict[str, float] = {}
    audit: list[dict[str, Any]] = []
    last_season: int | None = None
    idx = 0
    while idx < len(ordered):
        day = ordered[idx].day
        day_games = []
        while idx < len(ordered) and ordered[idx].day == day:
            day_games.append(ordered[idx])
            idx += 1
        season = day_games[0].season
        if last_season is not None and season != last_season:
            for t in states_perm_space:
                states_perm_space[t] *= config.season_churn_shrink
            audit.append(
                {
                    "event": "season_boundary_roster_churn_shrink",
                    "from_season": last_season,
                    "to_season": season,
                    "shrink": config.season_churn_shrink,
                    "day": day.isoformat(),
                }
            )
        for g in day_games:
            corr = (
                states_perm_space[lookup_key(g.home_team)]
                - states_perm_space[lookup_key(g.away_team)]
            )
            corrections[g.game_id] = float(corr)
            preds[g.game_id] = float(base_preds[g.game_id]) + float(corr)
        n_updated = 0
        for g in day_games:
            if g.game_id not in labels:
                continue
            hk, ak = update_key(g.home_team), update_key(g.away_team)
            states_perm_space[hk] *= config.per_game_decay
            states_perm_space[ak] *= config.per_game_decay
            delta = states_perm_space[hk] - states_perm_space[ak]
            if within_perm is not None:
                e_home = within_perm[g.home_team][within_idx[g.home_team]]
                within_idx[g.home_team] += 1
                e_away_signed = within_perm[g.away_team][within_idx[g.away_team]]
                within_idx[g.away_team] += 1
                innov_home = e_home - delta
                innov_away_home_equiv = -e_away_signed - delta
                states_perm_space[hk] = float(
                    np.clip(
                        states_perm_space[hk] + config.alpha * innov_home,
                        -config.clip,
                        config.clip,
                    )
                )
                states_perm_space[ak] = float(
                    np.clip(
                        states_perm_space[ak] - config.alpha * innov_away_home_equiv,
                        -config.clip,
                        config.clip,
                    )
                )
            else:
                e = float(next(resid_iter))
                innov = e - delta
                states_perm_space[hk] = float(
                    np.clip(states_perm_space[hk] + config.alpha * innov, -config.clip, config.clip)
                )
                states_perm_space[ak] = float(
                    np.clip(states_perm_space[ak] - config.alpha * innov, -config.clip, config.clip)
                )
            n_updated += 1
        audit.append(
            {
                "event": "day_updates_complete",
                "day": day.isoformat(),
                "season": season,
                "n_updated_once_per_game": n_updated,
                "max_abs_state": max((abs(v) for v in states_perm_space.values()), default=0.0),
            }
        )
        last_season = season
    return preds, corrections, audit


def add_raw_teamdaily(
    base_preds: Mapping[str, float], x_prior: Mapping[str, float]
) -> dict[str, float]:
    """Prespecified simple comparator: base + raw team_daily (x_prior, coefficient 1)."""
    out: dict[str, float] = {}
    for gid, base in base_preds.items():
        if gid not in x_prior:
            raise ValueError(f"raw teamdaily: missing x_prior for {gid}")
        out[gid] = float(base) + float(x_prior[gid])
    return out


# --- correction features -------------------------------------------------------------------------


def build_correction_features(
    games: Sequence[ForecastGame],
    schedule_games: Sequence[ForecastGame],
    parent_a: Mapping[str, float],
    parent_b: Mapping[str, float],
    base_preds: Mapping[str, float],
    b2b_preds: Mapping[str, float],
) -> dict[str, tuple[float, ...]]:
    """Identical as-of features for zero/ridge/spline/boosted corrections.

    ``schedule_games`` must include history; rest/support counts use games
    with day strictly before the forecast day only.
    """
    ordered = _sorted_games(games)
    sched = sorted(schedule_games, key=lambda g: (g.day, g.game_id))
    sched_by_team: dict[str, list[ForecastGame]] = {}
    for g in sched:
        sched_by_team.setdefault(g.home_team, []).append(g)
        sched_by_team.setdefault(g.away_team, []).append(g)
    out: dict[str, tuple[float, ...]] = {}
    for g in ordered:

        def prior(team: str) -> list[ForecastGame]:
            return [x for x in sched_by_team.get(team, []) if x.day < g.day]

        ph, pa = prior(g.home_team), prior(g.away_team)
        rest_h = min((g.day - ph[-1].day).days, 14) if ph else 14
        rest_a = min((g.day - pa[-1].day).days, 14) if pa else 14
        seas_h = sum(1 for x in ph if x.season == g.season)
        seas_a = sum(1 for x in pa if x.season == g.season)
        disag_elig = (
            abs(float(parent_a[g.game_id]) - float(parent_b[g.game_id]))
            if g.game_id in parent_a and g.game_id in parent_b
            else 0.0
        )
        if g.game_id not in base_preds or g.game_id not in b2b_preds:
            raise ValueError(f"features: missing base/b2b prediction for {g.game_id}")
        out[g.game_id] = (
            g.b2b_diff,
            g.home_ind,
            float(g.neutral_site),
            float(rest_h - rest_a),
            float(np.log1p(min(len(ph), len(pa)))),
            float(len(ph) - len(pa)),
            1.0 if min(seas_h, seas_a) < 5 else 0.0,
            float(disag_elig),
            float(abs(float(base_preds[g.game_id]) - float(b2b_preds[g.game_id]))),
            float(abs(float(base_preds[g.game_id]))),
        )
    return out


# --- correction models (ridge / additive splines / depth-two boosting) ----------------------------


@dataclass(frozen=True)
class RidgeCorrModel:
    intercept: float
    coef: tuple[float, ...]
    mean: tuple[float, ...]
    sd: tuple[float, ...]
    n_train: int


def _standardize_params(x: FloatArray) -> tuple[FloatArray, FloatArray, FloatArray]:
    mean = np.mean(x, axis=0)
    sd = np.std(x, axis=0)
    sd_safe = np.where(sd > 0, sd, 1.0)
    return mean, sd, sd_safe


def fit_ridge_correction(
    x: FloatArray, y: FloatArray, *, lam: float = CORR_RIDGE_LAMBDA
) -> RidgeCorrModel:
    x_arr = np.asarray(x, dtype=np.float64)
    y_arr = np.asarray(y, dtype=np.float64)
    if x_arr.ndim != 2 or x_arr.shape[0] != y_arr.shape[0] or x_arr.shape[0] == 0:
        raise ValueError("fit_ridge_correction: shape mismatch")
    mean, sd, sd_safe = _standardize_params(x_arr)
    z = (x_arr - mean) / sd_safe
    z[:, sd == 0] = 0.0
    design = np.column_stack([np.ones(x_arr.shape[0]), z])
    pen = np.array([0.0] + [lam] * x_arr.shape[1], dtype=np.float64)
    beta = np.linalg.solve(design.T @ design + np.diag(pen), design.T @ y_arr)
    return RidgeCorrModel(
        float(beta[0]),
        tuple(float(v) for v in beta[1:]),
        tuple(float(v) for v in mean),
        tuple(float(v) for v in sd),
        int(x_arr.shape[0]),
    )


def apply_ridge_correction(model: RidgeCorrModel, x: FloatArray) -> FloatArray:
    x_arr = np.asarray(x, dtype=np.float64)
    mean = np.asarray(model.mean, dtype=np.float64)
    sd = np.asarray(model.sd, dtype=np.float64)
    sd_safe = np.where(sd > 0, sd, 1.0)
    z = (x_arr - mean) / sd_safe
    z[:, sd == 0] = 0.0
    return model.intercept + z @ np.asarray(model.coef, dtype=np.float64)


@dataclass(frozen=True)
class SplineCorrModel:
    intercept: float
    coef: tuple[float, ...]
    mean: tuple[float, ...]
    sd: tuple[float, ...]
    knots_z: tuple[tuple[float, float], ...]
    n_train: int


def _spline_basis(
    x: FloatArray, mean: FloatArray, sd: FloatArray, knots_z: Sequence[tuple[float, float]]
) -> FloatArray:
    sd_safe = np.where(sd > 0, sd, 1.0)
    z = (np.asarray(x, dtype=np.float64) - mean) / sd_safe
    z[:, sd == 0] = 0.0
    cols: list[FloatArray] = []
    for j in range(z.shape[1]):
        k1, k2 = knots_z[j]
        cols.append(z[:, j])
        cols.append(np.maximum(z[:, j] - k1, 0.0))
        cols.append(np.maximum(z[:, j] - k2, 0.0))
    return np.column_stack(cols) if cols else np.zeros((z.shape[0], 0))


def fit_spline_correction(x: FloatArray, y: FloatArray) -> SplineCorrModel:
    x_arr = np.asarray(x, dtype=np.float64)
    y_arr = np.asarray(y, dtype=np.float64)
    if x_arr.ndim != 2 or x_arr.shape[0] != y_arr.shape[0] or x_arr.shape[0] == 0:
        raise ValueError("fit_spline_correction: shape mismatch")
    mean, sd, sd_safe = _standardize_params(x_arr)
    z = (x_arr - mean) / sd_safe
    z[:, sd == 0] = 0.0
    knots: list[tuple[float, float]] = []
    for j in range(x_arr.shape[1]):
        q1, q2 = (float(v) for v in np.percentile(z[:, j], [33.3, 66.7]))
        knots.append((q1, q2))
    basis = _spline_basis(x_arr, mean, sd, knots)
    design = np.column_stack([np.ones(x_arr.shape[0]), basis])
    pen: list[float] = [0.0]
    for _j in range(x_arr.shape[1]):
        pen.extend([SPLINE_RIDGE_LAMBDA, SPLINE_HINGE_LAMBDA, SPLINE_HINGE_LAMBDA])
    penalties = np.asarray(pen, dtype=np.float64)
    beta = np.linalg.solve(design.T @ design + np.diag(penalties), design.T @ y_arr)
    return SplineCorrModel(
        float(beta[0]),
        tuple(float(v) for v in beta[1:]),
        tuple(float(v) for v in mean),
        tuple(float(v) for v in sd),
        tuple(knots),
        int(x_arr.shape[0]),
    )


def apply_spline_correction(model: SplineCorrModel, x: FloatArray) -> FloatArray:
    basis = _spline_basis(
        np.asarray(x, dtype=np.float64),
        np.asarray(model.mean, dtype=np.float64),
        np.asarray(model.sd, dtype=np.float64),
        model.knots_z,
    )
    return model.intercept + basis @ np.asarray(model.coef, dtype=np.float64)


@dataclass(frozen=True)
class BoostNode:
    value: float
    feature: int = -1
    bin_cut: int = -1
    left: BoostNode | None = None
    right: BoostNode | None = None


@dataclass(frozen=True)
class BoostCorrModel:
    trees: tuple[BoostNode, ...]
    edges: tuple[tuple[float, ...], ...]
    n_train: int
    learning_rate: float = GBM_LEARNING_RATE


def _bin_matrix(x: FloatArray, edges: Sequence[Sequence[float]]) -> IntArray:
    out = np.zeros(x.shape, dtype=np.int64)
    for j in range(x.shape[1]):
        out[:, j] = np.searchsorted(np.asarray(edges[j], dtype=np.float64), x[:, j], side="right")
    return out


def _best_split(
    binned: IntArray,
    resid: FloatArray,
    idx: IntArray,
    edges: Sequence[Sequence[float]],
    min_leaf: int,
) -> tuple[int, int, float] | None:
    best: tuple[float, int, int] | None = None
    r_idx = resid[idx]
    for j in range(binned.shape[1]):
        nb = len(edges[j]) + 1
        if nb < 2:
            continue
        bins = binned[idx, j]
        counts = np.bincount(bins, minlength=nb).astype(np.float64)
        sums = np.bincount(bins, weights=r_idx, minlength=nb)
        cum_n = np.cumsum(counts)[:-1]
        cum_s = np.cumsum(sums)[:-1]
        tot_n = counts.sum()
        tot_s = sums.sum()
        right_n = tot_n - cum_n
        right_s = tot_s - cum_s
        ok = (cum_n >= min_leaf) & (right_n >= min_leaf)
        if not np.any(ok):
            continue
        score = np.where(
            ok, cum_s**2 / np.maximum(cum_n, 1.0) + right_s**2 / np.maximum(right_n, 1.0), -np.inf
        )
        cut = int(np.argmax(score))
        val = float(score[cut])
        if best is None or val > best[0]:
            best = (val, j, cut)
    if best is None:
        return None
    _val, j, cut = best
    return j, cut, _val


def _leaf_value(resid: FloatArray, idx: IntArray) -> float:
    if idx.size == 0:
        return 0.0
    return float(np.sum(resid[idx]) / (idx.size + GBM_LEAF_LAMBDA))


def _fit_depth2_tree(
    binned: IntArray, resid: FloatArray, edges: Sequence[Sequence[float]], min_leaf: int
) -> BoostNode:
    idx = np.arange(resid.size, dtype=np.int64)
    root = _best_split(binned, resid, idx, edges, min_leaf)
    if root is None:
        return BoostNode(_leaf_value(resid, idx))
    fj, cut, _score = root
    left_idx = idx[binned[idx, fj] <= cut]
    right_idx = idx[binned[idx, fj] > cut]
    if left_idx.size == 0 or right_idx.size == 0:
        return BoostNode(_leaf_value(resid, idx))

    def child(cidx: IntArray) -> BoostNode:
        split = _best_split(binned, resid, cidx, edges, min_leaf)
        if split is None:
            return BoostNode(_leaf_value(resid, cidx))
        cj, ccut, _s = split
        cl = cidx[binned[cidx, cj] <= ccut]
        cr = cidx[binned[cidx, cj] > ccut]
        if cl.size == 0 or cr.size == 0:
            return BoostNode(_leaf_value(resid, cidx))
        return BoostNode(
            0.0, cj, ccut, BoostNode(_leaf_value(resid, cl)), BoostNode(_leaf_value(resid, cr))
        )

    return BoostNode(0.0, fj, cut, child(left_idx), child(right_idx))


def _tree_predict_binned(node: BoostNode, binned: IntArray) -> FloatArray:
    out = np.empty(binned.shape[0], dtype=np.float64)
    for i in range(binned.shape[0]):
        cur = node
        while cur.feature >= 0:
            nxt = cur.left if int(binned[i, cur.feature]) <= cur.bin_cut else cur.right
            assert nxt is not None
            cur = nxt
        out[i] = cur.value
    return out


def fit_boosted_correction(
    x: FloatArray,
    y: FloatArray,
    *,
    n_trees: int = GBM_TREES,
    learning_rate: float = GBM_LEARNING_RATE,
    min_leaf: int = GBM_MIN_LEAF,
    n_bins: int = GBM_N_BINS,
) -> BoostCorrModel:
    """Deterministic depth-two gradient boosting on binned features (pool-fit only)."""
    x_arr = np.asarray(x, dtype=np.float64)
    y_arr = np.asarray(y, dtype=np.float64)
    if x_arr.ndim != 2 or x_arr.shape[0] != y_arr.shape[0] or x_arr.shape[0] == 0:
        raise ValueError("fit_boosted_correction: shape mismatch")
    if not (np.isfinite(x_arr).all() and np.isfinite(y_arr).all()):
        raise ValueError("fit_boosted_correction: non-finite inputs")
    edges_list: list[tuple[float, ...]] = []
    qs = np.linspace(0.0, 1.0, n_bins + 1)[1:-1]
    for j in range(x_arr.shape[1]):
        edges_j = (
            np.unique(np.percentile(x_arr[:, j], qs * 100.0)) if x_arr.shape[0] else np.array([])
        )
        edges_list.append(tuple(float(v) for v in edges_j))
    edges = tuple(edges_list)
    binned = _bin_matrix(x_arr, edges)
    fitted = np.zeros(y_arr.shape[0], dtype=np.float64)
    trees: list[BoostNode] = []
    for _ in range(int(n_trees)):
        resid = y_arr - fitted
        tree = _fit_depth2_tree(binned, resid, edges, int(min_leaf))
        fitted = fitted + learning_rate * _tree_predict_binned(tree, binned)
        trees.append(tree)
    return BoostCorrModel(tuple(trees), edges, int(x_arr.shape[0]), float(learning_rate))


def apply_boosted_correction(model: BoostCorrModel, x: FloatArray) -> FloatArray:
    x_arr = np.asarray(x, dtype=np.float64)
    if x_arr.ndim != 2 or x_arr.shape[0] == 0:
        return np.zeros(x_arr.shape[0] if x_arr.ndim == 2 else 0, dtype=np.float64)
    binned = _bin_matrix(x_arr, model.edges)
    out = np.zeros(x_arr.shape[0], dtype=np.float64)
    for tree in model.trees:
        out = out + model.learning_rate * _tree_predict_binned(tree, binned)
    return out


CORRECTION_MODEL_NAMES: tuple[str, ...] = ("ridge", "spline", "boosted")


def generate_correction_preds(
    games: Sequence[ForecastGame],
    labels: Mapping[str, float],
    base_preds: Mapping[str, float],
    features: Mapping[str, Sequence[float]],
    *,
    min_train: int = MIN_CORR_TRAIN,
) -> tuple[dict[str, dict[str, float]], dict[str, set[str]], list[dict[str, Any]]]:
    """Weekly correction predictions on top of ``base_preds`` (zero = base itself).

    Returns ``({model: preds}, {model: fallback_ids}, checkpoints)``.  Training
    pools are matured games strictly before each Monday checkpoint only.
    """
    ordered = _sorted_games(games)
    p_dim: int | None = None
    for g in ordered:
        if g.game_id not in base_preds:
            raise ValueError(f"corrections: missing base prediction for {g.game_id}")
        if g.game_id not in features:
            raise ValueError(f"corrections: missing features for {g.game_id}")
        if p_dim is None:
            p_dim = len(features[g.game_id])
        elif len(features[g.game_id]) != p_dim:
            raise ValueError("corrections: inconsistent feature dimension")
    preds_by_model: dict[str, dict[str, float]] = {m: {} for m in CORRECTION_MODEL_NAMES}
    fallback_by_model: dict[str, set[str]] = {m: set() for m in CORRECTION_MODEL_NAMES}
    checkpoints: list[dict[str, Any]] = []
    for fold, week_ord, first_day, week_games in _week_groups(ordered):
        checkpoint_ord = first_day.toordinal()
        pool = [g for g in ordered if g.known_ord < checkpoint_ord and g.game_id in labels]
        pool_max_known = max((g.known_ord for g in pool), default=None)
        if pool_max_known is not None and pool_max_known >= checkpoint_ord:
            raise ValueError("correction pool violates checkpoint chronology")
        fitted_any = len(pool) >= min_train
        week_x = np.array([features[g.game_id] for g in week_games], dtype=np.float64)
        corr_week: dict[str, FloatArray] = {}
        if fitted_any:
            pool_x = np.array([features[g.game_id] for g in pool], dtype=np.float64)
            pool_resid = np.array(
                [labels[g.game_id] - base_preds[g.game_id] for g in pool], dtype=np.float64
            )
            try:
                corr_week["ridge"] = apply_ridge_correction(
                    fit_ridge_correction(pool_x, pool_resid), week_x
                )
            except (ValueError, np.linalg.LinAlgError):
                fitted_any = False
            if fitted_any:
                try:
                    corr_week["spline"] = apply_spline_correction(
                        fit_spline_correction(pool_x, pool_resid), week_x
                    )
                except (ValueError, np.linalg.LinAlgError):
                    corr_week.pop("ridge", None)
                    fitted_any = False
            if fitted_any:
                try:
                    corr_week["boosted"] = apply_boosted_correction(
                        fit_boosted_correction(pool_x, pool_resid), week_x
                    )
                except (ValueError, np.linalg.LinAlgError):
                    corr_week.pop("ridge", None)
                    corr_week.pop("spline", None)
                    fitted_any = False
        for model_name in CORRECTION_MODEL_NAMES:
            if fitted_any and model_name in corr_week:
                clipped = np.clip(corr_week[model_name], -CORRECTION_CLIP, CORRECTION_CLIP)
                for i, g in enumerate(week_games):
                    preds_by_model[model_name][g.game_id] = float(
                        base_preds[g.game_id] + clipped[i]
                    )
            else:
                for g in week_games:
                    preds_by_model[model_name][g.game_id] = float(base_preds[g.game_id])
                    fallback_by_model[model_name].add(g.game_id)
        checkpoints.append(
            {
                "fold_season": fold,
                "week_monday": date.fromordinal(week_ord).isoformat(),
                "checkpoint_date": first_day.isoformat(),
                "n_train": len(pool),
                "train_max_day": max((g.day for g in pool), default=None),
                "pool_max_known_before_checkpoint": bool(
                    pool_max_known is None or pool_max_known < checkpoint_ord
                ),
                "fallback_zero_correction": not fitted_any,
                "feature_names": list(FEATURE_NAMES),
            }
        )
    return preds_by_model, fallback_by_model, checkpoints


# --- probability recalibration (independent of the margin head) -------------------------------


def _sigmoid(z: FloatArray) -> FloatArray:
    zc = np.clip(z, -35.0, 35.0)
    return 1.0 / (1.0 + np.exp(-zc))


def fit_logit2(x: FloatArray, win: FloatArray) -> tuple[float, float]:
    """Logistic regression win ~ a + b*x by Newton iterations (fixed ridge on b)."""
    x_arr = np.asarray(x, dtype=np.float64)
    w_arr = np.asarray(win, dtype=np.float64)
    if x_arr.size == 0 or x_arr.shape != w_arr.shape:
        raise ValueError("fit_logit2: shape mismatch")
    mean_w = float(np.clip(np.mean(w_arr), 1e-6, 1.0 - 1e-6))
    beta = np.array([math.log(mean_w / (1.0 - mean_w)), 0.0], dtype=np.float64)
    design = np.column_stack([np.ones(x_arr.size), x_arr])
    pen = np.array([1e-6, LOGIT_CAL_B_PENALTY], dtype=np.float64)
    for _ in range(100):
        p = _sigmoid(design @ beta)
        grad = design.T @ (w_arr - p) - pen * beta
        wgt = np.maximum(p * (1.0 - p), 1e-9)
        hess = (design * wgt[:, None]).T @ design + np.diag(pen)
        try:
            step = np.linalg.solve(hess, grad)
        except np.linalg.LinAlgError:
            break
        beta = beta + step
        if float(np.max(np.abs(step))) < 1e-10:
            break
    return float(beta[0]), float(beta[1])


def prob_from_margin(margin: FloatArray, sigma: float) -> FloatArray:
    if not math.isfinite(sigma) or sigma <= 0:
        return np.full(np.asarray(margin).shape, 0.5, dtype=np.float64)
    return _sigmoid(LOGISTIC_NORMAL_FACTOR * np.asarray(margin, dtype=np.float64) / sigma)


def generate_prob_recalibration(
    games: Sequence[ForecastGame],
    labels: Mapping[str, float],
    margin_preds: Mapping[str, float],
    *,
    min_train: int = MIN_PROB_TRAIN,
) -> tuple[dict[str, float], set[str], list[dict[str, Any]]]:
    """Logit-recalibrated home-win probabilities; margin predictions untouched.

    Fit on matured pools strictly before each Monday checkpoint.  Before
    ``min_train`` matured games, falls back to a raw margin->probability map
    (expanding residual sigma, labelled fallback).
    """
    ordered = _sorted_games(games)
    probs: dict[str, float] = {}
    fallback: set[str] = set()
    checkpoints: list[dict[str, Any]] = []
    for fold, week_ord, first_day, week_games in _week_groups(ordered):
        checkpoint_ord = first_day.toordinal()
        pool = [g for g in ordered if g.known_ord < checkpoint_ord and g.game_id in labels]
        a_b: tuple[float, float] | None = None
        sigma = PROB_FALLBACK_SIGMA
        if pool:
            errs = np.array(
                [labels[g.game_id] - margin_preds[g.game_id] for g in pool], dtype=np.float64
            )
            if errs.size >= 30:
                sigma = _rmse(errs)
        if len(pool) >= min_train:
            try:
                a_b = fit_logit2(
                    np.array([margin_preds[g.game_id] for g in pool], dtype=np.float64),
                    np.array(
                        [1.0 if labels[g.game_id] > 0 else 0.0 for g in pool], dtype=np.float64
                    ),
                )
            except (ValueError, np.linalg.LinAlgError):
                a_b = None
        week_margins = np.array([margin_preds[g.game_id] for g in week_games], dtype=np.float64)
        if a_b is not None:
            week_probs = _sigmoid(a_b[0] + a_b[1] * week_margins)
        else:
            week_probs = prob_from_margin(week_margins, sigma)
            fallback.update(g.game_id for g in week_games)
        for i, g in enumerate(week_games):
            probs[g.game_id] = float(week_probs[i])
        checkpoints.append(
            {
                "fold_season": fold,
                "week_monday": date.fromordinal(week_ord).isoformat(),
                "checkpoint_date": first_day.isoformat(),
                "n_train": len(pool),
                "train_max_day": max((g.day for g in pool), default=None),
                "fallback_raw_prob": a_b is None,
                "logit_a": a_b[0] if a_b else None,
                "logit_b": a_b[1] if a_b else None,
                "sigma_fallback": sigma,
            }
        )
    return probs, fallback, checkpoints


# --- scoring ------------------------------------------------------------------------------------


def expanding_sigma_by_game(
    games: Sequence[ForecastGame],
    labels: Mapping[str, float],
    preds: Mapping[str, float],
) -> dict[str, float | None]:
    """Per-game sigma from strictly-earlier games only (weekly checkpoints)."""
    ordered = _sorted_games(games)
    sigma_by: dict[str, float | None] = {}
    for _fold, _week, first_day, week_games in _week_groups(ordered):
        checkpoint_ord = first_day.toordinal()
        pool_errs = [
            labels[g.game_id] - preds[g.game_id]
            for g in ordered
            if g.known_ord < checkpoint_ord and g.game_id in labels and g.game_id in preds
        ]
        sigma = _rmse(np.asarray(pool_errs, dtype=np.float64)) if len(pool_errs) >= 30 else None
        for g in week_games:
            sigma_by[g.game_id] = sigma
    return sigma_by


def _prob_metrics(win: FloatArray, prob: FloatArray) -> dict[str, Any]:
    if win.size == 0:
        return {"n": 0}
    p = np.clip(np.asarray(prob, dtype=np.float64), 1e-15, 1.0 - 1e-15)
    logloss = float(-np.mean(win * np.log(p) + (1.0 - win) * np.log(1.0 - p)))
    brier = float(np.mean((p - win) ** 2))
    # Equal-width-bin ECE (10 bins), labelled diagnostic.
    ece = 0.0
    for lo in np.linspace(0.0, 0.9, 10):
        mask = (p >= lo) & (p < lo + 0.1) if lo < 0.9 else (p >= lo) & (p <= 1.0)
        if np.any(mask):
            ece += float(np.mean(mask)) * abs(float(np.mean(p[mask]) - np.mean(win[mask])))
    calib: dict[str, float] | None = None
    logit_p = np.log(np.clip(p, 1e-6, 1.0 - 1e-6) / (1.0 - np.clip(p, 1e-6, 1.0 - 1e-6)))
    if float(np.std(logit_p)) > 1e-9 and win.size >= 30:
        try:
            ca, cb = fit_logit2(logit_p, win)
            calib = {"intercept": ca, "slope": cb}
        except (ValueError, np.linalg.LinAlgError):
            calib = None
    return {
        "n": int(win.size),
        "log_loss": logloss,
        "brier": brier,
        "prob_bias_mean_minus_home_win_rate": float(np.mean(p) - np.mean(win)),
        "ece_10_equal_width_diagnostic": float(ece),
        "calibration_intercept_slope_posthoc_diagnostic": calib,
    }


def safety_slices(
    games: Sequence[ForecastGame],
    features: Mapping[str, Sequence[float]],
    parent_a: Mapping[str, float],
    parent_b: Mapping[str, float],
) -> dict[str, dict[str, bool]]:
    """Prespecified safety slices (per game id). Quartiles use features only."""
    ordered = _sorted_games(games)
    disag = np.array(
        [
            abs(float(parent_a[g.game_id]) - float(parent_b[g.game_id]))
            if g.game_id in parent_a and g.game_id in parent_b
            else 0.0
            for g in ordered
        ],
        dtype=np.float64,
    )
    q75 = float(np.percentile(disag, 75.0)) if disag.size else 0.0
    rest_idx = FEATURE_NAMES.index("rest_diff_days")
    churn_idx = FEATURE_NAMES.index("early_season_churn_proxy")
    out: dict[str, dict[str, bool]] = {
        name: {}
        for name in (
            "neutral_site",
            "b2b_any",
            "early_season_churn_proxy",
            "high_disagreement_top_quartile",
            "abs_rest_diff_ge3",
        )
    }
    for i, g in enumerate(ordered):
        feats = features.get(g.game_id, ())
        out["neutral_site"][g.game_id] = bool(g.neutral_site)
        out["b2b_any"][g.game_id] = bool(g.b2b_home or g.b2b_away)
        out["early_season_churn_proxy"][g.game_id] = (
            bool(feats[churn_idx] > 0.5) if len(feats) > churn_idx else False
        )
        out["high_disagreement_top_quartile"][g.game_id] = bool(disag[i] >= q75)
        out["abs_rest_diff_ge3"][g.game_id] = (
            bool(abs(float(feats[rest_idx])) >= 3.0) if len(feats) > rest_idx else False
        )
    return out


def evaluate_margin_gate(
    *,
    fold_deltas_vs_both: Mapping[str, Mapping[str, float]],
    pooled_week_upper_vs_both: Mapping[str, float | None],
    pooled_holm_reject_vs_both: Mapping[str, bool],
    max_slice_rel_harm_vs_b2b: float | None,
    coverage_vs_both_min: float,
    n_weeks_pooled: int,
) -> dict[str, Any]:
    """Roadmap rule 2 + declared 639 Holm requirement. Calibration-only cannot pass."""
    reasons: list[str] = []
    for fold, per_ctrl in sorted(fold_deltas_vs_both.items()):
        for ctrl, delta in sorted(per_ctrl.items()):
            if not delta < 0.0:
                reasons.append(f"fold_{fold}_delta_vs_{ctrl}_not_negative:{delta:.4f}")
    for ctrl, upper in sorted(pooled_week_upper_vs_both.items()):
        if upper is None or not upper < 0.0:
            reasons.append(f"pooled_week_upper_vs_{ctrl}_not_below_zero")
        if not pooled_holm_reject_vs_both.get(ctrl, False):
            reasons.append(f"pooled_holm_not_rejected_vs_{ctrl}")
    if max_slice_rel_harm_vs_b2b is not None and max_slice_rel_harm_vs_b2b > SAFETY_MAX_REL_HARM:
        reasons.append(f"safety_slice_rel_harm_gt_2pct:{max_slice_rel_harm_vs_b2b:.4f}")
    if coverage_vs_both_min < MIN_COVERAGE:
        reasons.append(f"coverage_below_95pct:{coverage_vs_both_min:.4f}")
    if n_weeks_pooled < MIN_WEEKS:
        reasons.append(f"weeks_below_20:{n_weeks_pooled}")
    return {"passes_margin_gate": not reasons, "reasons": reasons}


def score_candidates(
    *,
    games: Sequence[ForecastGame],
    labels: Mapping[str, float],
    preds_by_arm: Mapping[str, Mapping[str, float]],
    fallback_by_arm: Mapping[str, AbstractSet[str]] | None = None,
    eligible_candidates: Sequence[str] = PRIMARY_CANDIDATES,
    diagnostic_candidates: Sequence[str] = DIAGNOSTIC_CANDIDATES,
    slices_by_name: Mapping[str, Mapping[str, bool]] | None = None,
    draws: int = BOOTSTRAP_DRAWS,
    seed: int = BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """Paired scoring vs both controls; Holm over the declared primary family only.

    ``preds_by_arm`` must include both controls.  Secondary probability
    metrics use an expanding earlier-only sigma map (same exclusion days for
    every arm); interval coverage is the 80% normal interval on that sigma.
    """
    ordered = _sorted_games(games)
    for ctrl in CONTROL_ARMS:
        if ctrl not in preds_by_arm:
            raise ValueError(f"score_candidates: missing control {ctrl}")
    fallbacks = fallback_by_arm or {}
    scored_games = [g for g in ordered if g.game_id in labels]
    # Expanding sigma / probs per arm (chronological, earlier-only).
    sigma_by_arm: dict[str, dict[str, float | None]] = {}
    prob_by_arm: dict[str, dict[str, float]] = {}
    for arm, preds in preds_by_arm.items():
        sigma_by = expanding_sigma_by_game(ordered, labels, preds)
        sigma_by_arm[arm] = sigma_by
        prob_by_arm[arm] = {
            gid: float(prob_from_margin(np.array([preds[gid]], dtype=np.float64), sg)[0])
            if sg is not None and gid in preds
            else 0.5
            for gid, sg in sigma_by.items()
            if gid in preds
        }

    def block(scope_games: Sequence[ForecastGame]) -> dict[str, Any]:
        scope = [g for g in scope_games if g.game_id in labels]
        weeks = np.array([monday_ord(g.day) for g in scope], dtype=np.int64)
        arm_scores: dict[str, Any] = {}
        for arm, preds in preds_by_arm.items():
            present = [g for g in scope if g.game_id in preds]
            if not present:
                arm_scores[arm] = {"n_scored": 0, "coverage": 0.0}
                continue
            y = np.array([labels[g.game_id] for g in present], dtype=np.float64)
            pp = np.array([preds[g.game_id] for g in present], dtype=np.float64)
            err = y - pp
            win = (y > 0).astype(np.float64)
            prob = np.array([prob_by_arm[arm][g.game_id] for g in present], dtype=np.float64)
            sigma_vals = [sigma_by_arm[arm][g.game_id] for g in present]
            has_sigma = np.array([s is not None for s in sigma_vals], dtype=bool)
            coverage_interval: dict[str, Any] = {"n_with_sigma": int(np.sum(has_sigma))}
            if np.any(has_sigma):
                sig = np.array(
                    [float(s) if s is not None else np.nan for s in sigma_vals], dtype=np.float64
                )
                inside = np.abs(err) <= 1.2815515655446004 * sig
                coverage_interval["interval80_coverage"] = float(np.mean(inside[has_sigma]))
                coverage_interval["mean_interval80_halfwidth"] = float(
                    np.mean(1.2815515655446004 * sig[has_sigma])
                )
            arm_scores[arm] = {
                "n_scored": len(present),
                "n_expected_in_scope": len(scope),
                "coverage": len(present) / len(scope) if scope else 0.0,
                "n_fallback": sum(1 for g in present if g.game_id in fallbacks.get(arm, set())),
                "rmse": _rmse(err),
                "mae": float(np.mean(np.abs(err))),
                "bias_actual_minus_pred": float(np.mean(err)),
                "prob_metrics_expanding_sigma": _prob_metrics(win, prob),
                "n_prob_sigma_missing_prob_0p5": int(present.__len__() - int(np.sum(has_sigma))),
                "interval_coverage": coverage_interval,
            }

        def contrast(cand: str, ctrl: str) -> dict[str, Any]:
            common = [
                g
                for g in scope
                if g.game_id in preds_by_arm[cand] and g.game_id in preds_by_arm[ctrl]
            ]
            if len(common) < 2:
                return {"n_paired": len(common), "week": None, "game": None}
            cy = np.array([labels[g.game_id] for g in common], dtype=np.float64)
            cc = np.array([preds_by_arm[cand][g.game_id] for g in common], dtype=np.float64)
            ct = np.array([preds_by_arm[ctrl][g.game_id] for g in common], dtype=np.float64)
            cw = np.array([monday_ord(g.day) for g in common], dtype=np.int64)
            return {
                "n_paired": len(common),
                "week": paired_bootstrap(cy, cc, ct, cw, draws=draws, seed=seed, cluster="week"),
                "game": paired_bootstrap(cy, cc, ct, cw, draws=draws, seed=seed, cluster="game"),
            }

        contrasts: dict[str, Any] = {}
        for cand in eligible_candidates:
            if cand not in preds_by_arm:
                raise ValueError(f"eligible candidate {cand!r} missing from preds_by_arm")
            for ctrl in CONTROL_ARMS:
                contrasts[f"{cand}_minus_{ctrl}"] = contrast(cand, ctrl)
        contrasts_diag: dict[str, Any] = {}
        for cand in diagnostic_candidates:
            if cand not in preds_by_arm:
                continue
            for ctrl in CONTROL_ARMS:
                contrasts_diag[f"{cand}_minus_{ctrl}"] = contrast(cand, ctrl)
        pvals = {
            name: (con["week"]["p_two_sided"] if con.get("week") else None)
            for name, con in contrasts.items()
        }
        return {
            "n_rows": len(scope_games),
            "n_labeled": len(scope),
            "n_weeks": int(len(set(weeks.tolist()))) if scope else 0,
            "arms": arm_scores,
            "contrasts_primary": contrasts,
            "contrasts_diagnostic": contrasts_diag,
            "contrasts_diagnostic_label": "diagnostic_only_or_placebo_unadjusted_excluded_from_holm",
            "holm_week_primary": holm_family(pvals),
            "holm_scope_family_size": len(contrasts),
        }

    folds: dict[str, Any] = {}
    for fold in sorted({g.season for g in ordered}):
        folds[str(fold)] = block([g for g in ordered if g.season == fold])
    pooled = block(list(ordered))

    # Safety slices (pooled, vs b2b_control) + margin gates for primary candidates.
    slice_report: dict[str, Any] = {}
    max_harm_by_cand: dict[str, float | None] = {}
    if slices_by_name:
        for cand in eligible_candidates:
            per_slice: dict[str, Any] = {}
            worst: float | None = None
            for slice_name, mask_by_id in slices_by_name.items():
                rows = [
                    g
                    for g in scored_games
                    if mask_by_id.get(g.game_id, False)
                    and g.game_id in preds_by_arm[cand]
                    and g.game_id in preds_by_arm[B2B_CONTROL]
                ]
                if len(rows) < 30:
                    per_slice[slice_name] = {"n": len(rows), "status": "insufficient_support_lt30"}
                    continue
                yv = np.array([labels[g.game_id] for g in rows], dtype=np.float64)
                rc = _rmse(
                    yv - np.array([preds_by_arm[cand][g.game_id] for g in rows], dtype=np.float64)
                )
                rt = _rmse(
                    yv
                    - np.array(
                        [preds_by_arm[B2B_CONTROL][g.game_id] for g in rows], dtype=np.float64
                    )
                )
                harm = (rc - rt) / rt if rt > 0 else 0.0
                per_slice[slice_name] = {
                    "n": len(rows),
                    "rmse_candidate": rc,
                    "rmse_b2b": rt,
                    "rel_harm_vs_b2b": float(harm),
                    "harm_gt_2pct": bool(harm > SAFETY_MAX_REL_HARM),
                }
                worst = harm if worst is None else max(worst, harm)
            slice_report[cand] = per_slice
            max_harm_by_cand[cand] = worst

    gates: dict[str, Any] = {}
    for cand in eligible_candidates:
        if cand not in preds_by_arm:
            continue
        fold_deltas: dict[str, dict[str, float]] = {}
        for fold in sorted({g.season for g in ordered}):
            fold_deltas[str(fold)] = {}
            for ctrl in CONTROL_ARMS:
                con = folds[str(fold)]["contrasts_primary"].get(f"{cand}_minus_{ctrl}", {})
                wk = con.get("week") if isinstance(con, dict) else None
                fold_deltas[str(fold)][ctrl] = float(wk["delta_rmse"]) if wk else float("inf")
        pooled_upper: dict[str, float | None] = {}
        pooled_holm: dict[str, bool] = {}
        pooled_cov_min = 1.0
        for ctrl in CONTROL_ARMS:
            con = pooled["contrasts_primary"].get(f"{cand}_minus_{ctrl}", {})
            wk = con.get("week") if isinstance(con, dict) else None
            pooled_upper[ctrl] = float(wk["ci95"][1]) if wk and wk.get("ci95") else None
            pooled_holm[ctrl] = bool(
                pooled["holm_week_primary"].get(f"{cand}_minus_{ctrl}", {}).get("reject05", False)
            )
            pooled_cov_min = min(
                pooled_cov_min,
                float(pooled["arms"].get(cand, {}).get("coverage", 0.0)),
                float(pooled["arms"].get(ctrl, {}).get("coverage", 0.0)),
            )
        gates[cand] = evaluate_margin_gate(
            fold_deltas_vs_both=fold_deltas,
            pooled_week_upper_vs_both=pooled_upper,
            pooled_holm_reject_vs_both=pooled_holm,
            max_slice_rel_harm_vs_b2b=max_harm_by_cand.get(cand),
            coverage_vs_both_min=pooled_cov_min,
            n_weeks_pooled=int(pooled["n_weeks"]),
        )
        gates[cand]["fold_deltas_rmse"] = fold_deltas
        gates[cand]["slice_max_rel_harm_vs_b2b"] = max_harm_by_cand.get(cand)

    return {
        "folds": folds,
        "pooled": pooled,
        "safety_slices_vs_b2b": slice_report,
        "margin_gates_primary": gates,
        "holm_scope": {
            "families": ["fold_2021", "fold_2022", "pooled"],
            "eligible_candidates": list(eligible_candidates),
            "diagnostic_excluded": list(diagnostic_candidates),
            "note": "Holm over primary week p-values only; diagnostic/placebo contrasts unadjusted",
        },
        "label_source": "separate_labels_mapping_joined_at_scoring_and_matured_pool_updates_only",
    }


# --- real-data runner (lazy heavy panel imports; module import stays light) ---------------------


def _peak_mb() -> float | None:
    try:
        return float(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss) / 2**20
    except (ValueError, OSError):
        return None


def _parent_matrix(panel: Panel) -> dict[str, dict[str, float]]:
    out: dict[str, dict[str, float]] = {}
    for arm in panel.arms():
        out[arm] = panel.predictions(arm)
    return out


def _rmse_from_preds(labels: Mapping[str, float], preds: Mapping[str, float]) -> float:
    errs = [preds[gid] - y for gid, y in labels.items() if gid in preds]
    return _rmse(np.asarray(errs, dtype=np.float64)) if errs else float("nan")


def assert_panel_eligibility(
    panel: Panel, *, required: Sequence[str] = ELIGIBLE_PARENTS
) -> dict[str, Any]:
    """Fail-closed eligibility gate for primary parents (N4 hardening).

    Primary #639 candidates are weekly-expanding fits, so a single
    ``CandidateArm.ancestor_fit_through`` date does not represent them;
    instead this asserts the equivalent invariant at runtime: every required
    parent is a documented ``pre_dev_constants`` arm AND the #637 panel's own
    eligibility matrix marks it ``eligible`` in *both* dev folds.  Raises on
    any violation.  Returns the checked cells for the evidence record.
    """
    status = {(c.fold_season, c.arm): c.status for c in panel.eligibility}
    checked: list[dict[str, Any]] = []
    for arm in required:
        audit_row = ARM_AUDIT.get(arm)
        if audit_row is not None and audit_row[0] != "pre_dev_constants":
            raise ValueError(
                f"primary parent {arm!r} tuning_audit {audit_row[0]!r} is not pre_dev_constants"
            )
        folds_for_arm = sorted({c.fold_season for c in panel.eligibility if c.arm == arm})
        if not folds_for_arm:
            raise ValueError(f"primary parent {arm!r}: no panel eligibility cells")
        if arm in ELIGIBLE_PARENTS and folds_for_arm != list(DEV_FOLDS):
            raise ValueError(
                f"primary parent {arm!r}: panel folds {folds_for_arm} != dev folds {list(DEV_FOLDS)}"
            )
        for fold in folds_for_arm:
            cell_status = status.get((fold, arm))
            if cell_status != "eligible":
                raise ValueError(
                    f"primary parent {arm!r} fold {fold}: panel eligibility is {cell_status!r}, expected 'eligible'"
                )
            checked.append({"fold_season": fold, "arm": arm, "panel_status": cell_status})
    for cand, parents in PRIMARY_PARENTS.items():
        bad = [p for p in parents if p not in set(ELIGIBLE_PARENTS) and p not in CONTROL_ARMS]
        if bad:
            raise ValueError(f"primary candidate {cand!r} uses non-eligible parents {bad}")
    return {
        "assertion": "passed",
        "required_parents": list(required),
        "checked_cells": checked,
        "note": "weekly-expanding fits have no single ancestor date; equivalence to the CandidateArm "
        "gate is asserted via pre_dev_constants audit + panel eligibility in both folds + parent subset",
    }


def candidate_power_analytic(
    *,
    labels: Mapping[str, float],
    candidate_preds: Mapping[str, float],
    b2b_preds: Mapping[str, float],
    prior_preds: Mapping[str, float],
    n_games: int,
) -> dict[str, Any]:
    """Roadmap analytic illustration wired to the right roles (N3).

    ``analytic_illustration(sd_a, rmse_a, sd_b, rmse_b)`` expects per-control
    inputs: control_a is `b2b_control` (the binding stronger control) with
    ``sd_a`` = SD of paired squared-error differences (candidate − b2b), and
    control_b is `prior_only_team` with ``sd_b`` = SD of (candidate − prior).
    Candidate RMSE never stands in for a control RMSE.
    """
    common = [
        gid for gid in labels if gid in candidate_preds and gid in b2b_preds and gid in prior_preds
    ]
    if not common or len(common) != int(n_games):
        raise ValueError("candidate_power_analytic: common paired keys != n_games")
    y = np.array([labels[g] for g in common], dtype=np.float64)
    pc = np.array([candidate_preds[g] for g in common], dtype=np.float64)
    pb = np.array([b2b_preds[g] for g in common], dtype=np.float64)
    pp = np.array([prior_preds[g] for g in common], dtype=np.float64)
    sd_a = float(np.std((y - pc) ** 2 - (y - pb) ** 2, ddof=1))
    sd_b = float(np.std((y - pc) ** 2 - (y - pp) ** 2, ddof=1))
    rmse_a = _rmse(y - pb)
    rmse_b = _rmse(y - pp)
    analytic = analytic_illustration(sd_a, rmse_a, sd_b, rmse_b, int(n_games))
    return {
        "control_a": B2B_CONTROL,
        "control_b": PRIOR_ONLY,
        "sd_a_series": "candidate_minus_b2b_paired_squared_error_diff",
        "sd_b_series": "candidate_minus_prior_only_team_paired_squared_error_diff",
        "sd_a": sd_a,
        "sd_b": sd_b,
        "rmse_a_control": rmse_a,
        "rmse_b_control": rmse_b,
        "candidate_rmse_pooled": _rmse(y - pc),
        "analytic": analytic,
    }


def run_evidence(
    *,
    data_root: Path,
    fixture_dir: Path | None,
    output: Path,
    bootstrap_draws: int = BOOTSTRAP_DRAWS,
) -> dict[str, Any]:
    """Sealed #639 evidence run. Refuses overwrite; exclusive-creates ``output``."""
    if output.exists():
        raise ValueError(f"Refusing to overwrite existing ensemble evidence: {output}")
    started = time.perf_counter()
    from bil.evaluation.m12_panels import _load_dev_inputs, _parent_arm_inputs, _sha256_file

    history, eval_games, labels, expected, missing_reasons, meta = _load_dev_inputs(data_root)
    sel_half_life, sel_ridge, sel_scores = select_prior_config(history)
    base_config = PanelConfig(prior_half_life=sel_half_life, prior_ridge=sel_ridge)
    pace_early = earlier_only_pace(data_root)
    parent_arms, parent_status = _parent_arm_inputs(data_root, eval_games, pace=pace_early)
    panel = build_panel(
        history,
        eval_games,
        eval_labels=labels,
        candidate_arms=parent_arms,
        config=base_config,
        expected_game_ids=expected,
        missing_expected_reasons=missing_reasons,
    )
    # N4 hardening: fail closed unless every primary parent is panel-eligible in both folds.
    eligibility_assertion = assert_panel_eligibility(panel)
    # STEP-0: fresh panel controls/parents must match committed #637 evidence.
    fresh_rmse: dict[str, dict[str, float]] = {}
    for scope_name, scope_rows in (
        ("pooled", list(panel.rows)),
        ("2021", [r for r in panel.rows if r.season == 2021]),
        ("2022", [r for r in panel.rows if r.season == 2022]),
    ):
        fresh_rmse[scope_name] = {}
        for arm in panel.arms():
            errs = [
                float(r.preds[arm]) - float(labels[r.game_id]) for r in scope_rows if arm in r.preds
            ]
            fresh_rmse[scope_name][arm] = _rmse(np.asarray(errs, dtype=np.float64))
    step0_diffs = {
        scope: {
            arm: fresh_rmse[scope][arm] - want for arm, want in COMMITTED_637_RMSE[scope].items()
        }
        for scope in COMMITTED_637_RMSE
    }
    step0_max_abs = max(abs(v) for scope in step0_diffs.values() for v in scope.values())
    if step0_max_abs > STEP0_TOLERANCE:
        raise ValueError(
            f"STEP-0 #637 reproduction drift beyond tolerance: max_abs_diff={step0_max_abs}"
        )
    step0: dict[str, Any] = {
        "source_committed": "docs/research/m12-panels-issue-637.md + /tmp/bil637-repair/panel-evidence.json (#651 repair)",
        "tolerance_rmse": STEP0_TOLERANCE,
        "max_abs_diff": step0_max_abs,
        "matches_within_tolerance": True,
        "fresh_pooled_rmse": fresh_rmse["pooled"],
        "committed_pooled_rmse": COMMITTED_637_RMSE["pooled"],
        "fresh_by_fold_rmse": {"2021": fresh_rmse["2021"], "2022": fresh_rmse["2022"]},
        "fixture_536": None,
        "benchmark_counts": benchmark_counts_check(),
    }
    if fixture_dir is not None:
        step0["fixture_536"] = reproduction_from_fixture(fixture_dir)

    parent_matrix = _parent_matrix(panel)
    b2b_preds = parent_matrix[B2B_CONTROL]
    prior_preds = parent_matrix[PRIOR_ONLY]
    eligible_parents = tuple(a for a in ELIGIBLE_PARENTS if a in parent_matrix)
    if set(eligible_parents) != set(ELIGIBLE_PARENTS):
        raise ValueError(
            f"eligible parents missing from panel: {sorted(set(ELIGIBLE_PARENTS) - set(parent_matrix))}"
        )
    all_parents = tuple(a for a in panel.arms() if a not in CONTROL_ARMS)

    labeled_all = sorted(
        list(history)
        + [HistoryGame(g, float(labels[g.game_id])) for g in eval_games if g.game_id in labels],
        key=lambda h: (h.forecast.day, h.forecast.game_id),
    )
    x_prior = compute_prior_diffs(
        labeled_all, list(eval_games), half_life=sel_half_life, ridge=sel_ridge
    )

    preds_by_arm: dict[str, dict[str, float]] = {PRIOR_ONLY: prior_preds, B2B_CONTROL: b2b_preds}
    for arm in all_parents:
        preds_by_arm[arm] = parent_matrix[arm]
    fallback_by_arm: dict[str, set[str]] = {PRIOR_ONLY: set(), B2B_CONTROL: set()}
    stack_checkpoints: dict[str, list[dict[str, Any]]] = {}

    def run_stack(name: str, armset: Sequence[str], kind: str) -> dict[str, float]:
        pred, fb, cp = generate_stack_preds(
            list(eval_games), labels, parent_matrix, armset, kind, b2b_preds
        )
        # Serialise checkpoint dates for JSON.
        for rec in cp:
            rec["train_max_day"] = (
                rec["train_max_day"].isoformat() if rec.get("train_max_day") else None
            )
        preds_by_arm[name] = pred
        fallback_by_arm[name] = fb
        stack_checkpoints[name] = cp
        return pred

    ridge_elig = run_stack("stack_ridge_elig", eligible_parents, "ridge_to_equal")
    run_stack("stack_ols_elig", eligible_parents, "ols")
    run_stack("stack_simplex_elig", eligible_parents, "simplex_common_scale")
    run_stack("stack_equalcal_elig", eligible_parents, "equal_calibrated")
    run_stack("darko_epm_equalcal_diag", DARKO_EPM_PARENTS, "equal_calibrated")
    run_stack("darko_epm_ols_diag", DARKO_EPM_PARENTS, "ols")
    run_stack("darko_epm_ridge_diag", DARKO_EPM_PARENTS, "ridge_to_equal")
    run_stack("darko_epm_simplex_diag", DARKO_EPM_PARENTS, "simplex_common_scale")
    run_stack("stack_equalcal_all10_diag", all_parents, "equal_calibrated")
    run_stack("stack_ols_all10_diag", all_parents, "ols")
    run_stack("stack_ridge_all10_diag", all_parents, "ridge_to_equal")
    run_stack("stack_simplex_all10_diag", all_parents, "simplex_common_scale")

    # Team residual states (one declared configuration; placebos reuse the machinery).
    tf_b2b, _corr_b2b, audit_b2b = team_state_preds(list(eval_games), labels, b2b_preds)
    preds_by_arm["teamform_state_on_b2b"] = tf_b2b
    tf_ridge, _corr_ridge, audit_ridge = team_state_preds(list(eval_games), labels, ridge_elig)
    preds_by_arm["teamform_state_on_ridge_stack"] = tf_ridge
    preds_by_arm["raw_teamdaily_on_ridge_stack"] = add_raw_teamdaily(ridge_elig, x_prior)
    teams_present = sorted({t for g in eval_games for t in (g.home_team, g.away_team)})
    team_perm = deranged_team_perm(teams_present, BOOTSTRAP_SEED)
    placebo_team, _c, _a = team_state_preds(
        list(eval_games),
        labels,
        b2b_preds,
        team_perm=team_perm,
        perm_is_update_only=True,
    )
    preds_by_arm["teamform_state_on_b2b_teamid_placebo"] = placebo_team
    placebo_rec, _c2, _a2 = team_state_preds(
        list(eval_games), labels, b2b_preds, within_team_residual_perm_seed=BOOTSTRAP_SEED
    )
    preds_by_arm["teamform_state_on_b2b_recency_placebo"] = placebo_rec
    placebo_global, _c3, _a3 = team_state_preds(
        list(eval_games), labels, b2b_preds, residual_perm_seed=BOOTSTRAP_SEED
    )
    preds_by_arm["teamform_state_on_b2b_global_shuffle_null"] = placebo_global

    # N1/N2 diagnostics: alpha sensitivity and placebo distributions (labelled diagnostic;
    # the predeclared primary alpha=0.08 and seed-535 placebo arms above are unchanged in role).
    def _delta_vs_b2b(pred_map: Mapping[str, float]) -> float:
        return _rmse_from_preds(labels, pred_map) - _rmse_from_preds(labels, b2b_preds)

    true_state_delta = _delta_vs_b2b(tf_b2b)
    alpha_sensitivity: dict[str, Any] = {
        "label": "diagnostic_alpha_sensitivity_true_state_post_review_not_selection_primary_alpha_unchanged",
        "primary_alpha": STATE_ALPHA,
        "grid": {},
    }
    for alpha in ALPHA_GRID_DIAGNOSTIC:
        pred_a, _ca, _aa = team_state_preds(
            list(eval_games), labels, b2b_preds, config=TeamStateConfig(alpha=float(alpha))
        )
        alpha_sensitivity["grid"][str(alpha)] = {
            "alpha": float(alpha),
            "pooled_rmse": _rmse_from_preds(labels, pred_a),
            "delta_vs_b2b_pooled": _delta_vs_b2b(pred_a),
        }

    def _placebo_distribution(kind: str) -> dict[str, Any]:
        draws: list[dict[str, Any]] = []
        for s in PLACEBO_SEEDS:
            if kind == "team_id_deranged":
                perm_s = deranged_team_perm(teams_present, int(s))
                self_mapped = sum(1 for t in teams_present if perm_s[t] == t)
                pred_s, _cs, _as = team_state_preds(
                    list(eval_games),
                    labels,
                    b2b_preds,
                    team_perm=perm_s,
                    perm_is_update_only=True,
                )
            elif kind == "global_residual_shuffle":
                self_mapped = None
                pred_s, _cs, _as = team_state_preds(
                    list(eval_games), labels, b2b_preds, residual_perm_seed=int(s)
                )
            else:  # within_team_order
                self_mapped = None
                pred_s, _cs, _as = team_state_preds(
                    list(eval_games),
                    labels,
                    b2b_preds,
                    within_team_residual_perm_seed=int(s),
                )
            draws.append(
                {
                    "seed": int(s),
                    "delta_vs_b2b_pooled": _delta_vs_b2b(pred_s),
                    "self_mapped_teams": self_mapped,
                }
            )
        vals = sorted(float(d["delta_vs_b2b_pooled"]) for d in draws)
        n_less_harmful = sum(1 for v in vals if v < true_state_delta)
        return {
            "kind": kind,
            "seeds": list(PLACEBO_SEEDS),
            "draws": draws,
            "delta_min": vals[0],
            "delta_median": float(np.median(np.asarray(vals, dtype=np.float64))),
            "delta_max": vals[-1],
            "true_state_delta_vs_b2b_pooled": true_state_delta,
            "true_state_rank_from_least_harmful_1_based": n_less_harmful + 1,
            "n_draws_less_harmful_than_true_state": int(n_less_harmful),
            "note": "point deltas vs b2b (no bootstrap); seed-535 arms also carry paired week contrasts in scores",
        }

    placebo_distributions = {
        "team_id_deranged": _placebo_distribution("team_id_deranged"),
        "within_team_order_recency": _placebo_distribution("within_team_order"),
        "global_residual_shuffle_null": _placebo_distribution("global_residual_shuffle"),
    }

    # Corrections of the ridge-stack OOF errors on identical features.
    schedule_games = [h.forecast for h in history] + list(eval_games)
    features = build_correction_features(
        list(eval_games),
        schedule_games,
        parent_matrix[eligible_parents[0]],
        parent_matrix[eligible_parents[1]],
        ridge_elig,
        b2b_preds,
    )
    corr_preds, corr_fb, corr_checkpoints = generate_correction_preds(
        list(eval_games), labels, ridge_elig, features
    )
    corr_name_map = {
        "ridge": "corr_ridge_on_ridge_stack",
        "spline": "corr_spline_on_ridge_stack",
        "boosted": "corr_boosted_on_ridge_stack",
    }
    for model_name, cand_name in corr_name_map.items():
        preds_by_arm[cand_name] = corr_preds[model_name]
        fallback_by_arm[cand_name] = corr_fb[model_name]
    for rec in corr_checkpoints:
        rec["train_max_day"] = (
            rec["train_max_day"].isoformat() if rec.get("train_max_day") else None
        )

    # Probability recalibration arms (margin predictions identical to their bases).
    b2b_before_recal = dict(b2b_preds)
    ridge_before_recal = dict(ridge_elig)
    prob_b2b, prob_fb_b2b, prob_cp_b2b = generate_prob_recalibration(
        list(eval_games), labels, b2b_preds
    )
    prob_ridge, prob_fb_ridge, prob_cp_ridge = generate_prob_recalibration(
        list(eval_games), labels, ridge_elig
    )
    for rec in prob_cp_b2b + prob_cp_ridge:
        rec["train_max_day"] = (
            rec["train_max_day"].isoformat() if rec.get("train_max_day") else None
        )

    slices = safety_slices(
        list(eval_games),
        features,
        parent_matrix[eligible_parents[0]],
        parent_matrix[eligible_parents[1]],
    )
    scores = score_candidates(
        games=list(eval_games),
        labels=labels,
        preds_by_arm=preds_by_arm,
        fallback_by_arm=fallback_by_arm,
        eligible_candidates=PRIMARY_CANDIDATES,
        diagnostic_candidates=DIAGNOSTIC_CANDIDATES,
        slices_by_name=slices,
        draws=bootstrap_draws,
        seed=BOOTSTRAP_SEED,
    )

    # Probability-specific scoring for recalibration vs raw expanding-sigma probs.
    def prob_block(
        prob_map: Mapping[str, float],
        before_map: Mapping[str, float],
        after_map: Mapping[str, float],
    ) -> dict[str, Any]:
        ordered_ids = [
            g.game_id
            for g in sorted(eval_games, key=lambda g: (g.day, g.game_id))
            if g.game_id in labels
        ]
        win = np.array([1.0 if labels[g] > 0 else 0.0 for g in ordered_ids], dtype=np.float64)
        prob = np.array([prob_map[g] for g in ordered_ids], dtype=np.float64)
        return {
            "pooled": _prob_metrics(win, prob),
            "margins_untouched_by_recalibration": bool(before_map == after_map),
            "note": "recalibration changes probabilities only; margins are the unchanged base predictions",
        }

    # Coefficient-stability audit summaries per stack.
    coef_audit: dict[str, Any] = {}
    for name, cp_list in stack_checkpoints.items():
        fitted = [c for c in cp_list if not c["fallback"] and c.get("coef") is not None]
        if fitted:
            coefs = np.array([c["coef"] for c in fitted], dtype=np.float64)
            coef_audit[name] = {
                "n_fitted_checkpoints": len(fitted),
                "n_fallback_checkpoints": len(cp_list) - len(fitted),
                "coef_first": [float(v) for v in coefs[0]],
                "coef_median": [float(v) for v in np.median(coefs, axis=0)],
                "coef_last": [float(v) for v in coefs[-1]],
                "coef_min": [float(v) for v in np.min(coefs, axis=0)],
                "coef_max": [float(v) for v in np.max(coefs, axis=0)],
                "coef_sd_across_checkpoints": [float(v) for v in np.std(coefs, axis=0)],
                "scale_sum_median": float(np.median([c["scale_sum"] for c in fitted])),
                "cond_number_centered_median": float(
                    np.median(
                        [
                            c["cond_number_centered"]
                            for c in fitted
                            if c["cond_number_centered"] is not None
                        ]
                    )
                )
                if any(c["cond_number_centered"] is not None for c in fitted)
                else None,
                "parent_mean_first_fit": fitted[0]["parent_mean"],
                "parent_mean_last_fit": fitted[-1]["parent_mean"],
                "centering_note": "ridge_to_equal uses training-pool parent means in audit; OLS/simplex use raw parents with free intercept",
            }
        else:
            coef_audit[name] = {"n_fitted_checkpoints": 0, "n_fallback_checkpoints": len(cp_list)}

    loao_elig = leave_one_arm_out_scores(
        list(eval_games), labels, parent_matrix, eligible_parents, b2b_preds, kind="ridge_to_equal"
    )
    loao_all10 = leave_one_arm_out_scores(
        list(eval_games), labels, parent_matrix, all_parents, b2b_preds, kind="ridge_to_equal"
    )

    # Analytic feasible-window block vs the stronger (binding) control.
    best_primary = min(
        PRIMARY_CANDIDATES,
        key=lambda c: _rmse_from_preds(labels, preds_by_arm[c]),
    )
    ordered_eval = sorted(eval_games, key=lambda g: (g.day, g.game_id))
    power_block = candidate_power_analytic(
        labels=labels,
        candidate_preds=preds_by_arm[best_primary],
        b2b_preds=b2b_preds,
        prior_preds=prior_preds,
        n_games=len(ordered_eval),
    )
    # N5d: per-season frozen-ensemble stress RMSEs from the fixture (regular season only).
    stress_per_season: dict[str, Any] = {
        "label": "pooled_cohorts_in_fixture_536_block",
        "per_season_regular_rmse": {},
        "note": "per-season values computed here from fixture regular rows; playoffs remain separate cohorts",
    }
    if fixture_dir is not None:
        from bil.evaluation import m12_reference as _ref

        _fixture = _ref.read_fixture(fixture_dir)
        _games_arr = _fixture.games
        _season_col = np.asarray(_games_arr["season"])
        _playoff_col = np.asarray(_games_arr["playoff"], dtype=bool)
        _ym = np.asarray(_games_arr["margin"], dtype=np.float64)
        _pe = np.asarray(_games_arr["ensemble_all_projected"], dtype=np.float64)
        for _season in sorted(set(_season_col.tolist())):
            _mask = (_season_col == _season) & ~_playoff_col
            if int(np.sum(_mask)) > 0:
                stress_per_season["per_season_regular_rmse"][str(int(_season))] = {
                    "n_games": int(np.sum(_mask)),
                    "frozen_ensemble_rmse": float(np.sqrt(np.mean((_ym[_mask] - _pe[_mask]) ** 2))),
                }

    cold_audit = {
        row["arm"]: row.get("mean_cold_fallback_share")
        for row in parent_status
        if isinstance(row, dict) and "arm" in row
    }
    eligibility_records: list[dict[str, Any]] = []
    for cell in panel.eligibility:
        eligibility_records.append(cell.record())
    for cand in PRIMARY_CANDIDATES:
        parents_used = list(PRIMARY_PARENTS[cand])
        parent_audits = sorted(
            {
                ARM_AUDIT[p][0] if p in ARM_AUDIT else "control_expanding_matured_fits"
                for p in parents_used
            }
        )
        eligibility_records.append(
            {
                "fold_season": "both",
                "arm": cand,
                "status": "eligible",
                "reason": "parents_pre_dev_constants_or_controls_plus_weekly_expanding_matured_fits_strictly_before_origin_and_2023_07_01",
                "tuning_audit": (
                    "pre_dev_constants_fixed_constants_no_dev_selection_in_run"
                    if parent_audits == ["pre_dev_constants"]
                    or set(parent_audits) <= {"pre_dev_constants", "control_expanding_matured_fits"}
                    else "mixed:" + ",".join(parent_audits)
                ),
                "parent_audits": parent_audits,
                "parents": parents_used,
                "ancestor_label": "weekly_expanding_matured_pool_strictly_before_checkpoint",
            }
        )
    for cand in DIAGNOSTIC_CANDIDATES:
        eligibility_records.append(
            {
                "fold_season": "both",
                "arm": cand,
                "status": "diagnostic_only",
                "reason": "dev_tuned_or_tuning_unverified_parents_or_placebo_excluded_from_holm",
                "tuning_audit": "dev_tuned_or_tuning_unverified_or_placebo",
                "ancestor_label": "weekly_expanding_matured_pool_strictly_before_checkpoint",
            }
        )

    module_files = {
        "m12_ensemble_teamform.py": _sha256_file(Path(__file__).resolve()),
        "m12_panels.py": _sha256_file(Path(__file__).resolve().parent / "m12_panels.py"),
    }
    ledger_manifest = data_root / "processed" / "game-context-v3-release" / "manifest.json"
    input_shas: dict[str, Any] = {
        "modules_sha256": module_files,
        "game_context_ledger_manifest_sha256": _sha256_file(ledger_manifest)
        if ledger_manifest.is_file()
        else None,
        "fixture_manifest_sha256": None,
        "prior_config_selection_pre2021": {
            "chosen_half_life_days": sel_half_life,
            "chosen_ridge": sel_ridge,
            "grid_rmse": sel_scores,
        },
        "earlier_only_pace_pre2021": pace_early,
    }
    if fixture_dir is not None:
        fix = step0.get("fixture_536") or {}
        input_shas["fixture_manifest_sha256"] = fix.get("fixture_manifest_sha256")

    evidence: dict[str, Any] = {
        "version": VERSION,
        "evidence_label": EVIDENCE_LABEL,
        "runtime_seconds": time.perf_counter() - started,
        "peak_rss_mib": _peak_mb(),
        "input_sha256": input_shas,
        "inputs_meta": meta,
        "feature_pins": feature_pins(data_root),
        "step0_reproduction_637_570": step0,
        "ancestry_audit": {
            arm: {"tuning_audit": a, "evidence": line}
            for arm, (a, line) in sorted(ARM_AUDIT.items())
        },
        "parent_arm_status": parent_status,
        "cold_player_fallback_share_by_parent": cold_audit,
        "eligibility": eligibility_records,
        "config_constants_predeclared": {
            "min_stack_train": MIN_STACK_TRAIN,
            "min_corr_train": MIN_CORR_TRAIN,
            "min_prob_train": MIN_PROB_TRAIN,
            "ridge_scale_penalty": RIDGE_SCALE_PENALTY,
            "ridge_dev_penalty": RIDGE_DEV_PENALTY,
            "simplex_grid_step": SIMPLEX_GRID_STEP,
            "team_state": {
                "alpha": STATE_ALPHA,
                "per_game_decay": STATE_PER_GAME_DECAY,
                "season_churn_shrink": STATE_SEASON_CHURN_SHRINK,
                "clip": STATE_CLIP,
                "init": 0.0,
                "update": "once per matured game day, after all same-day predictions",
                "alpha_grid_diagnostic": list(ALPHA_GRID_DIAGNOSTIC),
                "placebo_seeds": list(PLACEBO_SEEDS),
                "provenance": "constants declared in this module before the sealed run; an initial 500-draw smoke run caught a placebo-isomorphism bug (since fixed and tested) and was discarded; no constant was tuned on dev-fold outcomes; alpha grid is a post-review diagnostic only",
            },
            "corr_ridge_lambda": CORR_RIDGE_LAMBDA,
            "spline_lambdas": [SPLINE_RIDGE_LAMBDA, SPLINE_HINGE_LAMBDA],
            "gbm": {
                "trees": GBM_TREES,
                "learning_rate": GBM_LEARNING_RATE,
                "min_leaf": GBM_MIN_LEAF,
                "n_bins": GBM_N_BINS,
                "depth": 2,
            },
            "correction_clip": CORRECTION_CLIP,
            "feature_names": list(FEATURE_NAMES),
            "bootstrap_draws": bootstrap_draws,
            "bootstrap_seed": BOOTSTRAP_SEED,
        },
        "scores": scores,
        "stack_checkpoints": stack_checkpoints,
        "coefficient_audit": coef_audit,
        "leave_one_arm_out": {"eligible_ridge": loao_elig, "all10_ridge_diagnostic": loao_all10},
        "correction_checkpoints": corr_checkpoints,
        "eligibility_assertion": eligibility_assertion,
        "alpha_sensitivity_diagnostic": alpha_sensitivity,
        "placebo_distributions": placebo_distributions,
        "raw_teamdaily_comparator_note": "strawman_predeclared_non_decision_relevant: adding raw x_prior (coeff 1) to the calibrated ridge stack double-counts the team prior already inside the calibration scale; reported for completeness of the specified comparison, never a candidate for advancement",
        "team_state_audit_summary": {
            "on_b2b_season_resets": [
                r for r in audit_b2b if r.get("event") == "season_boundary_roster_churn_shrink"
            ],
            "on_ridge_season_resets": [
                r for r in audit_ridge if r.get("event") == "season_boundary_roster_churn_shrink"
            ],
            "n_game_days": sum(1 for r in audit_b2b if r.get("event") == "day_updates_complete"),
            "transfer_note": "team terms are game-level forecast corrections only; no neutral player ratings are written or exported",
        },
        "probability_recalibration": {
            "b2b": prob_block(prob_b2b, b2b_before_recal, b2b_preds),
            "ridge_stack": prob_block(prob_ridge, ridge_before_recal, ridge_elig),
            "prob_b2b_fallback_games": sorted(prob_fb_b2b),
            "prob_ridge_fallback_games": sorted(prob_fb_ridge),
            "checkpoints_b2b": prob_cp_b2b,
            "checkpoints_ridge": prob_cp_ridge,
            "note": "calibration-only gains cannot pass the margin gate; margin RMSEs below are unchanged from bases",
        },
        "exposed_postselection_stress": {
            "label": "frozen_536_reference_post_selection_stress_only_not_in_dev_panels",
            "fixture_536": step0.get("fixture_536"),
            "per_season": stress_per_season,
            "playoffs_separate": "fixture cohorts include playoff rows kept separate in verify_fixture counts; no playoff dev predictions are made",
        },
        "analytic_feasible_window_vs_best_primary": {
            "best_primary_by_pooled_rmse": best_primary,
            **power_block,
            "note": "planning illustration: control_a=b2b_control (binding stronger), control_b=prior_only_team; "
            "sd series are candidate-minus-control paired squared-error differences (roadmap/#637 scale); not a prospective claim",
        },
        "margin_gates": scores["margin_gates_primary"],
        "verdict": {
            "any_primary_passes_margin_gate": any(
                bool(g.get("passes_margin_gate")) for g in scores["margin_gates_primary"].values()
            ),
            "passing": sorted(
                c for c, g in scores["margin_gates_primary"].items() if g.get("passes_margin_gate")
            ),
            "retained_comparator_if_none_passes": B2B_CONTROL,
            "stop_rule": "keep simpler comparator when later-origin gains fail, exceed safety bound, or depend on in-sample parent; calibration-only cannot win margin gate",
        },
        "limitations": [
            "no pre-2021 out-of-fold parent panel exists, so 2021-22 stack fits begin from fallback until 120 matured in-fold games accrue (labelled per game)",
            "only pipm_classic/bpm_bpm2 are eligible parents; DARKO+EPM v2 and all-ten-arm stacks are diagnostic_only (dev-tuned/unverified ancestors)",
            "roster churn is proxied by a declared season-boundary shrink (0.5) and an early-season feature; no verified roster-turnover series is used",
            "player-support features are team game-count proxies, not per-player cold-start shares (parent cold fallback shares are audited separately)",
            "team state initialises at zero at the first dev origin because no earlier OOF base panel exists for pre-2021 history",
            "historical clocks are retrospective date proxies; Gold/Silver are exposed post-selection stress only",
            "probability interval coverage uses an expanding earlier-only sigma map and a logistic-normal approximation (labelled)",
        ],
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8") as handle:
        handle.write(json.dumps(evidence, indent=2, sort_keys=True) + "\n")
    evidence["output"] = str(output)
    evidence["output_sha256"] = _sha256_file(output)
    return evidence


def _output_refusal_roots() -> tuple[Path, ...]:
    """Trees an evidence output must stay outside (layout-robust, B0).

    (a) the current working directory tree, (b) the parent tree of the ``bil``
    package (``src/`` in a checkout, site-packages when pip-installed), and
    (c) the historical checkout repo root (`__file__` parents[3]).  Detection
    never assumes a checkout layout, so the guard fires identically installed.
    """
    import bil

    roots = [
        Path.cwd().resolve(),
        Path(bil.__file__).resolve().parent.parent,
        Path(__file__).resolve().parents[3],
    ]
    seen: list[Path] = []
    for root in roots:
        if root not in seen:
            seen.append(root)
    return tuple(seen)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="M12 regularized ensemble + team form (#639)")
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--fixture", type=Path, default=None)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--bootstrap-draws", type=int, default=BOOTSTRAP_DRAWS)
    args = parser.parse_args(argv)
    # Fail fast on output location before any input loading (B0).
    resolved_output = args.output.resolve()
    for root in _output_refusal_roots():
        try:
            resolved_output.relative_to(root)
        except ValueError:
            continue
        raise SystemExit(f"output must stay outside the repository: {args.output}")
    out = run_evidence(
        data_root=args.data_root,
        fixture_dir=args.fixture,
        output=args.output,
        bootstrap_draws=args.bootstrap_draws,
    )
    print(json.dumps({"output": out["output"], "output_sha256": out["output_sha256"]}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
