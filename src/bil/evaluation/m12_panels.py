"""Chronological comparison panels and two-control power planning (#637).

Builds genuine out-of-fold forecast panels for the 2021-22 and 2022-23
development folds. Every fit and parent prediction used for a game is dated
strictly before that game's origin, and all tuning/calibration information
is strictly before 2023-07-01. The frozen #536 ten-arm reference is *not*
part of the development panels: it appears only in the labelled
post-selection stress/reproduction block. Unsupported arm cells are withheld
and counted, never backfilled with the full fitted stack (issue stop rule).

Fixed control definitions (predeclared here, not selected on the folds):

* ``prior_only_team`` -- the #570 team_daily/prior-only form carried to the
  development folds. Feature ``x_prior`` is the ridge team-rating difference
  (designated home minus away) under ``team_outcomes.ridge_team_ratings``
  semantics with the *fixed* configuration half-life 120 days, ridge 4.0,
  365-day window (a fixed member of the #39 grid, not selected here): an
  exponentially weighted ridge of strictly-earlier margins on an
  unpenalized home column plus +/-1 team columns; the home beta is excluded
  and ``x_prior = rating[home] - rating[away]``. Prediction form is the #570
  single-counting form ``home_coef*home_ind + disrupted_coef*disrupted_home
  + slope*x_prior`` with weekly (Monday) refits on the matured pool
  (``known_ord < checkpoint``), ridge 10.0 on the slope, minimum 30 pool
  games, otherwise a labelled fallback (slope 1, home = mean margin of
  non-neutral pool games, else 0).
* ``b2b_control`` -- the basic back-to-back control: the identical design
  plus one column ``b2b_home - b2b_away``, ridge penalty 100.0 on that
  coefficient only (the #561 basic-block unit), same checkpoints/pool.

Neutral sites: ``home_ind`` is 0 at neutral sites (designated home receives
no home term). Disrupted seasons: 2019-20 restart games (on/after
2020-07-30) and the full 2020-21 season carry a separate shrunken
coefficient (penalty 100); the sensitivity switch
``exclude_disrupted_from_fit`` additionally drops disrupted games from every
fit pool (prior-ridge history and weekly calibration).

Labels are separate: eval labels expand the matured pool / prior history for
*later* origins only and never enter their own game's forecast. Forecast
rows carry no outcome, realized-lineup, realized-minute or scoring fields.

Parent (publisher) arms enter as raw ``game_raw`` projections through the
``checked_snapshot`` machinery only -- no frozen #349 head, intercept or
ensemble weight is applied on dev panels. Candidate arms (#639+) enter via
``CandidateArm`` and are withheld unless an ancestor fit-through strictly
before every origin (and before 2023-07-01) is given, or the arm is
snapshot-verified at each origin.

CLI (refuses overwrite; output must stay outside the repository)::

    python -m bil.evaluation.m12_panels --data-root "$ROOT/data" \
        --fixture /private/tmp/bil570/reference-v1 \
        --output /tmp/bil637/panel-evidence.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import resource
import sys
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

FloatArray = NDArray[np.float64]
IntArray = NDArray[np.int64]
BoolArray = NDArray[np.bool_]

VERSION = "m12-panels-issue-637-v1"
EVIDENCE_LABEL = "retrospective_replay_development"
BOOTSTRAP_SEED = 535
BOOTSTRAP_DRAWS = 10_000
DEV_FOLDS: tuple[int, ...] = (2021, 2022)
DEV_CUTOFF = date(2023, 7, 1)
RESTART_START = date(2020, 7, 30)
DISRUPTED_SEASON = 2020

PRIOR_ONLY = "prior_only_team"
B2B_CONTROL = "b2b_control"
CONTROL_ARMS: tuple[str, ...] = (PRIOR_ONLY, B2B_CONTROL)
PRIOR_HALF_LIFE_DAYS = 120.0
PRIOR_RIDGE = 4.0
PRIOR_WINDOW_DAYS = 365
WEEKLY_SLOPE_RIDGE = 10.0
B2B_PENALTY = 100.0
DISRUPTED_PENALTY = 100.0
MIN_TRAIN_GAMES = 30
EXPECTED_PACE = 99.92825203252032

MIN_ABS_REDUCTION = 0.05
MIN_REL_REDUCTION = 0.01
MIN_COVERAGE = 0.95
MIN_WEEKS = 20
SAFETY_MAX_REL_HARM = 0.02

PINNED_536: dict[str, dict[str, Any]] = {
    "outer_gold_2023_25": {"games": 2455, "possessions": 418479, "margin_mse": 194.1689624726805},
    "silver_2025_26": {"games": 1225, "possessions": 210318, "margin_mse": 207.76355697521564},
}
PUBLISHED_570: dict[str, Any] = {
    "source": "docs/research/m12-direct-margin-issue-570.md + post-m12-evidence.md",
    "gold_pooled": {
        "n": 2455,
        "ten_arm_rmse": 13.934,
        "team_daily_rmse": 14.091,
        "direct_game_trained_rmse": 14.093,
        "direct_minus_ten_week_delta": 0.159,
        "direct_minus_ten_week_ci95": [0.087, 0.230],
        "direct_minus_ten_game_ci95": [0.079, 0.238],
        "loader_games_2023_25_regular": 3690,
        "examples_built": 3680,
        "stale_origin_fallback_strictly_earlier": 1,
    },
    "sd_paired_sqerr_diff_adopted_572": 55.90,
}
PUBLISHED_607: dict[str, Any] = {
    "source": "docs/research/m12-possession-grading-issue-607.md",
    "gold_common_possessions": 418477,
    "level_free_delta_bil_ctx_minus_ten": 7.51,
    "level_free_ci95": [5.14, 9.81],
    "ten_arm_level_free_mse_common": 14251.63,
    "y_mismatches_excluded": {"gold_2023_24": 1, "gold_2024_25": 1, "silver_2025_26": 0},
}
UNORIENTABLE_GAMES: tuple[dict[str, Any], ...] = (
    {
        "game_id": "0022400147",
        "season": 2024,
        "day": "2024-11-02",
        "reason": "home_away_none_in_loader",
    },
    {
        "game_id": "0022401229",
        "season": 2024,
        "day": "2024-12-14",
        "reason": "home_away_none_in_loader",
    },
    {
        "game_id": "0022401230",
        "season": 2024,
        "day": "2024-12-14",
        "reason": "home_away_none_in_loader",
    },
    {
        "game_id": "0022400621",
        "season": 2024,
        "day": "2025-01-23",
        "reason": "home_away_none_in_loader",
    },
    {
        "game_id": "0022400633",
        "season": 2024,
        "day": "2025-01-25",
        "reason": "home_away_none_in_loader",
    },
    {
        "game_id": "0022500147",
        "season": 2025,
        "day": "2025-11-01",
        "reason": "home_away_none_in_loader",
    },
    {
        "game_id": "0022501229",
        "season": 2025,
        "day": "2025-12-13",
        "reason": "home_away_none_in_loader",
    },
    {
        "game_id": "0022501230",
        "season": 2025,
        "day": "2025-12-13",
        "reason": "home_away_none_in_loader",
    },
    {
        "game_id": "0022500578",
        "season": 2025,
        "day": "2026-01-15",
        "reason": "home_away_none_in_loader",
    },
    {
        "game_id": "0022500602",
        "season": 2025,
        "day": "2026-01-18",
        "reason": "home_away_none_in_loader",
    },
)
POSSESSION_MISMATCHES: tuple[dict[str, Any], ...] = (
    {
        "fold": "gold_2023_24",
        "game_id": "0022300918",
        "possession_seq": 56,
        "panel_y_pp100": 0.0,
        "fixture_y_pp100": 200.0,
        "reason": "panel_vs_fixture_y_disagreement_excluded_by_607",
    },
    {
        "fold": "gold_2024_25",
        "game_id": "0022400883",
        "possession_seq": 188,
        "panel_y_pp100": 0.0,
        "fixture_y_pp100": 300.0,
        "reason": "panel_vs_fixture_y_disagreement_excluded_by_607",
    },
)


def is_disrupted(season: int, day: date) -> bool:
    return season == DISRUPTED_SEASON or (season == 2019 and day >= RESTART_START)


def monday_ord(day: date) -> int:
    return day.toordinal() - day.weekday()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


# --- inputs: forecast fields only -----------------------------------------------------


@dataclass(frozen=True)
class ForecastGame:
    game_id: str
    season: int
    day: date
    home_team: str
    away_team: str
    neutral_site: bool = False
    b2b_home: bool = False
    b2b_away: bool = False

    def __post_init__(self) -> None:
        if not self.game_id or not self.home_team or not self.away_team:
            raise ValueError("ForecastGame needs game_id and both teams")
        if self.home_team == self.away_team:
            raise ValueError(f"game {self.game_id}: home and away teams coincide")

    @property
    def known_ord(self) -> int:
        return self.day.toordinal() + 1

    @property
    def disrupted(self) -> bool:
        return is_disrupted(self.season, self.day)

    @property
    def home_ind(self) -> float:
        return 0.0 if self.neutral_site else 1.0

    @property
    def b2b_diff(self) -> float:
        return float(self.b2b_home) - float(self.b2b_away)


@dataclass(frozen=True)
class HistoryGame:
    forecast: ForecastGame
    margin: float

    def __post_init__(self) -> None:
        if not np.isfinite(self.margin):
            raise ValueError(f"game {self.forecast.game_id}: non-finite history margin")


@dataclass(frozen=True)
class CandidateArm:
    name: str
    predictions: Mapping[str, float]
    ancestor_fit_through: date | None = None
    snapshot_verified: bool = False
    ancestor_label: str = ""

    def __post_init__(self) -> None:
        if not self.name:
            raise ValueError("CandidateArm needs a name")
        for key, value in self.predictions.items():
            if not np.isfinite(value):
                raise ValueError(f"{self.name}: non-finite prediction for {key}")


@dataclass(frozen=True)
class PanelConfig:
    exclude_disrupted_from_fit: bool = False
    min_train: int = MIN_TRAIN_GAMES


@dataclass(frozen=True)
class ForecastRow:
    game_id: str
    season: int
    day: date
    week_monday_ord: int
    neutral_site: bool
    disrupted: bool
    preds: Mapping[str, float]
    fallback_arms: tuple[str, ...] = ()
    withheld: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class EligibilityCell:
    fold_season: int
    arm: str
    ancestor_label: str
    ancestor_fit_through: date | None
    status: str
    reason: str
    n_games: int
    n_supported: int

    def record(self) -> dict[str, Any]:
        return {
            "fold_season": self.fold_season,
            "arm": self.arm,
            "ancestor_label": self.ancestor_label,
            "ancestor_fit_through": self.ancestor_fit_through.isoformat()
            if self.ancestor_fit_through is not None
            else None,
            "status": self.status,
            "reason": self.reason,
            "n_games": self.n_games,
            "n_supported": self.n_supported,
        }


@dataclass(frozen=True)
class Panel:
    rows: tuple[ForecastRow, ...]
    eligibility: tuple[EligibilityCell, ...]
    ledger: tuple[dict[str, Any], ...]
    checkpoints: tuple[dict[str, Any], ...]
    config: PanelConfig = field(default_factory=PanelConfig)

    def predictions(self, arm: str) -> dict[str, float]:
        return {r.game_id: float(r.preds[arm]) for r in self.rows if arm in r.preds}

    def arms(self) -> tuple[str, ...]:
        seen: list[str] = []
        for row in self.rows:
            for arm in row.preds:
                if arm not in seen:
                    seen.append(arm)
        return tuple(seen)


# --- prior-only feature (per-day ridge cache) ------------------------------------------


def _daily_team_ratings(
    labeled_sorted: Sequence[HistoryGame], days: Sequence[date], *, exclude_disrupted: bool
) -> dict[date, dict[str, float]]:
    """Ridge team ratings per origin day from strictly-earlier games only."""
    by_day_teams: dict[date, set[str]] = {}
    for g in labeled_sorted:
        by_day_teams.setdefault(g.forecast.day, set()).update(
            (g.forecast.home_team, g.forecast.away_team)
        )
    out: dict[date, dict[str, float]] = {}
    seen_teams: set[str] = set()
    pos = 0
    labeled = list(labeled_sorted)
    for day in sorted(set(days)):
        while pos < len(labeled) and labeled[pos].forecast.day < day:
            seen_teams.update((labeled[pos].forecast.home_team, labeled[pos].forecast.away_team))
            pos += 1
        teams = sorted(seen_teams | by_day_teams.get(day, set()))
        if not teams:
            out[day] = {}
            continue
        column = {t: i + 1 for i, t in enumerate(teams)}
        rows: list[FloatArray] = []
        response: list[float] = []
        weights: list[float] = []
        for g in labeled[:pos]:
            fg = g.forecast
            age = (day - fg.day).days
            if not 1 <= age <= PRIOR_WINDOW_DAYS:
                continue
            if exclude_disrupted and fg.disrupted:
                continue
            x = np.zeros(len(teams) + 1)
            x[0], x[column[fg.home_team]], x[column[fg.away_team]] = 1.0, 1.0, -1.0
            rows.append(x)
            response.append(g.margin)
            weights.append(0.5 ** (age / PRIOR_HALF_LIFE_DAYS))
        if not rows:
            out[day] = dict.fromkeys(teams, 0.0)
            continue
        design = np.asarray(rows, dtype=np.float64)
        y = np.asarray(response, dtype=np.float64)
        w = np.asarray(weights, dtype=np.float64)
        penalty = PRIOR_RIDGE * np.eye(len(teams) + 1)
        penalty[0, 0] = 0.0
        beta = np.linalg.solve(design.T @ (design * w[:, None]) + penalty, design.T @ (w * y))
        out[day] = {t: float(beta[column[t]]) for t in teams}
    return out


def compute_prior_diffs(
    labeled: Sequence[HistoryGame],
    games: Sequence[ForecastGame],
    *,
    exclude_disrupted: bool = False,
) -> dict[str, float]:
    """``x_prior`` per game from strictly-earlier labeled games only."""
    labeled_sorted = sorted(labeled, key=lambda g: (g.forecast.day, g.forecast.game_id))
    ratings = _daily_team_ratings(
        labeled_sorted,
        [g.day for g in games] + [g.forecast.day for g in labeled_sorted],
        exclude_disrupted=exclude_disrupted,
    )
    out: dict[str, float] = {}
    for fg in list(games) + [g.forecast for g in labeled_sorted]:
        day_ratings = ratings.get(fg.day, {})
        out[fg.game_id] = float(
            day_ratings.get(fg.home_team, 0.0) - day_ratings.get(fg.away_team, 0.0)
        )
    return out


# --- weekly control fits ------------------------------------------------------------------


@dataclass(frozen=True)
class ControlWeights:
    home_coef: float
    disrupted_coef: float
    slope: float
    b2b_coef: float = 0.0
    fallback: bool = False
    n_train: int = 0
    train_max_known_ord: int | None = None


def _design_row(fg: ForecastGame, x_prior: float, *, with_b2b: bool) -> FloatArray:
    cols = [fg.home_ind, fg.home_ind if fg.disrupted else 0.0, x_prior]
    if with_b2b:
        cols.append(fg.b2b_diff)
    return np.asarray(cols, dtype=np.float64)


def _fit_control(
    pool: Sequence[tuple[ForecastGame, float, float]], *, with_b2b: bool, min_train: int
) -> ControlWeights:
    """Pool entries are (game, x_prior, margin); margins were matured by construction."""
    if len(pool) < min_train:
        nn = [m for fg, _x, m in pool if not fg.neutral_site]
        return ControlWeights(
            float(np.mean(nn)) if nn else 0.0, 0.0, 1.0, 0.0, True, len(pool), None
        )
    penalties = np.array(
        [0.0, DISRUPTED_PENALTY, WEEKLY_SLOPE_RIDGE] + ([B2B_PENALTY] if with_b2b else [])
    )
    design = np.stack([_design_row(fg, x, with_b2b=with_b2b) for fg, x, _m in pool]).astype(
        np.float64
    )
    y = np.array([m for _fg, _x, m in pool], dtype=np.float64)
    beta = np.linalg.solve(design.T @ design + np.diag(penalties), design.T @ y)
    return ControlWeights(
        float(beta[0]),
        float(beta[1]),
        float(beta[2]),
        float(beta[3]) if with_b2b else 0.0,
        False,
        len(pool),
        max(fg.known_ord for fg, _x, _m in pool),
    )


def _predict_control(
    w: ControlWeights, fg: ForecastGame, x_prior: float, *, with_b2b: bool
) -> float:
    pred = w.home_coef * fg.home_ind + w.slope * x_prior
    if fg.disrupted:
        pred += w.disrupted_coef * fg.home_ind
    if with_b2b:
        pred += w.b2b_coef * fg.b2b_diff
    return float(pred)


# --- candidate-arm eligibility -------------------------------------------------------------


def _arm_support(
    arm: CandidateArm, eval_games: Sequence[ForecastGame]
) -> tuple[dict[str, str | None], str]:
    """Per-game reason (None = supported) plus a cell-level summary reason."""
    eval_ids = {g.game_id for g in eval_games}
    extra = sorted(set(arm.predictions) - eval_ids)
    if extra:
        raise ValueError(f"{arm.name}: predictions for unexpected keys {extra[:3]}")
    reasons: dict[str, str | None] = {}
    if arm.ancestor_fit_through is not None and arm.ancestor_fit_through >= DEV_CUTOFF:
        for g in eval_games:
            reasons[g.game_id] = "ancestor_fit_through_on_or_after_dev_cutoff_2023_07_01"
        return reasons, "ancestor_fit_through_on_or_after_dev_cutoff_2023_07_01"
    if arm.ancestor_fit_through is None and not arm.snapshot_verified:
        for g in eval_games:
            reasons[g.game_id] = "ancestor_fit_through_unverifiable"
        return reasons, "ancestor_fit_through_unverifiable"
    for g in eval_games:
        if g.game_id not in arm.predictions:
            reasons[g.game_id] = "missing_prediction"
        elif arm.ancestor_fit_through is not None and g.day <= arm.ancestor_fit_through:
            reasons[g.game_id] = "ancestor_fit_not_strictly_before_origin"
        else:
            reasons[g.game_id] = None
    supported = sum(1 for v in reasons.values() if v is None)
    if supported == len(eval_games):
        summary = "ancestor_strictly_before_every_origin"
    elif supported == 0:
        summary = sorted({v for v in reasons.values() if v})[0] if reasons else "no_games"
    else:
        summary = "partial_support_see_ledger"
    return reasons, summary


# --- panel builder --------------------------------------------------------------------------


def build_panel(
    history: Sequence[HistoryGame],
    eval_games: Sequence[ForecastGame],
    *,
    eval_labels: Mapping[str, float] | None = None,
    candidate_arms: Sequence[CandidateArm] = (),
    config: PanelConfig | None = None,
    expected_game_ids: Sequence[str] | None = None,
    missing_expected_reasons: Mapping[str, str] | None = None,
) -> Panel:
    """Build the OOF forecast panel. Labels expand later origins only.

    Fail-closed on duplicate/overlap/unexpected keys and on any eval game
    outside the dev folds or on/after 2023-07-01. Unsupported candidate
    cells are withheld per game with ledger reasons, never backfilled.
    """
    cfg = config or PanelConfig()
    labels_in = dict(eval_labels or {})
    hist_sorted = sorted(history, key=lambda g: (g.forecast.day, g.forecast.game_id))
    eval_sorted = sorted(eval_games, key=lambda g: (g.day, g.game_id))
    ids = [g.game_id for g in eval_sorted]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate eval game keys")
    hist_ids = {g.forecast.game_id for g in hist_sorted}
    if hist_ids & set(ids):
        raise ValueError(f"history/eval key overlap: {sorted(hist_ids & set(ids))[:3]}")
    if len(hist_ids) != len(hist_sorted):
        raise ValueError("duplicate history game keys")
    for g in eval_sorted:
        if g.day >= DEV_CUTOFF:
            raise ValueError(f"game {g.game_id}: dev panel boundary {DEV_CUTOFF} crossed")
        if g.season not in DEV_FOLDS:
            raise ValueError(f"game {g.game_id}: season {g.season} is not a dev fold")
    extra_labels = sorted(set(labels_in) - set(ids))
    if extra_labels:
        raise ValueError(f"eval labels for unexpected keys {extra_labels[:3]}")
    expected = list(expected_game_ids) if expected_game_ids is not None else list(ids)
    if len(expected) != len(set(expected)):
        raise ValueError("duplicate expected game keys")
    if [i for i in ids if i not in set(expected)]:
        raise ValueError("eval keys outside the expected schedule")

    labeled_eval = [
        HistoryGame(g, float(labels_in[g.game_id])) for g in eval_sorted if g.game_id in labels_in
    ]
    labeled_all = sorted(
        list(hist_sorted) + labeled_eval, key=lambda g: (g.forecast.day, g.forecast.game_id)
    )
    x_prior = compute_prior_diffs(
        labeled_all, eval_sorted, exclude_disrupted=cfg.exclude_disrupted_from_fit
    )

    # Weekly checkpoints per fold (first game date of each Monday week).
    checkpoints: list[dict[str, Any]] = []
    weights_by_week: dict[tuple[int, int], tuple[ControlWeights, ControlWeights]] = {}
    for fold in sorted({g.season for g in eval_sorted}):
        fold_games = [g for g in eval_sorted if g.season == fold]
        weeks: dict[int, date] = {}
        for g in fold_games:
            w = monday_ord(g.day)
            weeks[w] = min(weeks.get(w, g.day), g.day)
        for week_ord, first_day in sorted(weeks.items()):
            checkpoint_ord = first_day.toordinal()
            pool = [
                (h.forecast, x_prior[h.forecast.game_id], h.margin)
                for h in labeled_all
                if h.forecast.season <= fold
                and h.forecast.known_ord < checkpoint_ord
                and not (cfg.exclude_disrupted_from_fit and h.forecast.disrupted)
            ]
            w_prior = _fit_control(pool, with_b2b=False, min_train=cfg.min_train)
            w_b2b = _fit_control(pool, with_b2b=True, min_train=cfg.min_train)
            weights_by_week[(fold, week_ord)] = (w_prior, w_b2b)
            checkpoints.append(
                {
                    "fold_season": fold,
                    "week_monday": date.fromordinal(week_ord).isoformat(),
                    "checkpoint_date": first_day.isoformat(),
                    "n_pool": len(pool),
                    "n_pool_disrupted": sum(1 for fg, _x, _m in pool if fg.disrupted),
                    "prior": {
                        "home": w_prior.home_coef,
                        "disrupted": w_prior.disrupted_coef,
                        "slope": w_prior.slope,
                        "fallback": w_prior.fallback,
                    },
                    "b2b": {
                        "home": w_b2b.home_coef,
                        "disrupted": w_b2b.disrupted_coef,
                        "slope": w_b2b.slope,
                        "b2b_coef": w_b2b.b2b_coef,
                        "fallback": w_b2b.fallback,
                    },
                    "pool_max_known_ord": w_prior.train_max_known_ord,
                    "pool_max_known_before_checkpoint": bool(
                        w_prior.train_max_known_ord is None
                        or w_prior.train_max_known_ord < checkpoint_ord
                    ),
                }
            )

    support_by_arm: dict[str, tuple[CandidateArm, dict[str, str | None], str]] = {}
    for arm in candidate_arms:
        if arm.name in CONTROL_ARMS or arm.name in support_by_arm:
            raise ValueError(f"duplicate or control-colliding arm name {arm.name}")
        reasons, summary = _arm_support(arm, eval_sorted)
        support_by_arm[arm.name] = (arm, reasons, summary)

    rows: list[ForecastRow] = []
    ledger: list[dict[str, Any]] = []
    for g in eval_sorted:
        w_prior, w_b2b = weights_by_week[(g.season, monday_ord(g.day))]
        preds: dict[str, float] = {
            PRIOR_ONLY: _predict_control(w_prior, g, x_prior[g.game_id], with_b2b=False),
            B2B_CONTROL: _predict_control(w_b2b, g, x_prior[g.game_id], with_b2b=True),
        }
        fallback: list[str] = []
        if w_prior.fallback:
            fallback.append(PRIOR_ONLY)
        if w_b2b.fallback:
            fallback.append(B2B_CONTROL)
        withheld: list[tuple[str, str]] = []
        for name, (arm, reasons, _summary) in support_by_arm.items():
            reason = reasons[g.game_id]
            if reason is None:
                preds[name] = float(arm.predictions[g.game_id])
            else:
                withheld.append((name, reason))
        rows.append(
            ForecastRow(
                game_id=g.game_id,
                season=g.season,
                day=g.day,
                week_monday_ord=monday_ord(g.day),
                neutral_site=g.neutral_site,
                disrupted=g.disrupted,
                preds=preds,
                fallback_arms=tuple(fallback),
                withheld=tuple(withheld),
            )
        )
    # Coverage ledger: every expected key x every arm, incl. fallbacks.
    all_arms = [*CONTROL_ARMS, *support_by_arm]
    row_by_id = {r.game_id: r for r in rows}
    withheld_reasons_missing = dict(missing_expected_reasons or {})
    for gid in expected:
        row = row_by_id.get(gid)
        season = next((g.season for g in eval_sorted if g.game_id == gid), None)
        for arm_name in all_arms:
            if row is None:
                ledger.append(
                    {
                        "game_id": gid,
                        "fold_season": season,
                        "arm": arm_name,
                        "status": "not_in_panel",
                        "reason": withheld_reasons_missing.get(
                            gid, "expected_key_without_forecast_row"
                        ),
                    }
                )
            elif arm_name in row.preds:
                ledger.append(
                    {
                        "game_id": gid,
                        "fold_season": row.season,
                        "arm": arm_name,
                        "status": "fallback" if arm_name in row.fallback_arms else "scored",
                        "reason": "weekly_fit_fallback_below_min_train"
                        if arm_name in row.fallback_arms
                        else "",
                    }
                )
            else:
                reason = dict(row.withheld).get(arm_name, "withheld")
                ledger.append(
                    {
                        "game_id": gid,
                        "fold_season": row.season,
                        "arm": arm_name,
                        "status": "withheld",
                        "reason": reason,
                    }
                )

    eligibility: list[EligibilityCell] = []
    for fold in sorted({g.season for g in eval_sorted}):
        fold_games = [g for g in eval_sorted if g.season == fold]
        for arm_name in CONTROL_ARMS:
            eligibility.append(
                EligibilityCell(
                    fold,
                    arm_name,
                    "expanding_matured_history_pool_known_before_each_checkpoint",
                    None,
                    "eligible",
                    "controls_fit_on_earlier_data_only_all_checkpoints_before_2023_07_01",
                    len(fold_games),
                    len(fold_games),
                )
            )
        for name, (arm, reasons, summary) in support_by_arm.items():
            supported = sum(1 for g in fold_games if reasons[g.game_id] is None)
            status = "eligible" if supported == len(fold_games) else "withheld"
            eligibility.append(
                EligibilityCell(
                    fold,
                    name,
                    arm.ancestor_label
                    or (
                        "checked_snapshot_at_origin"
                        if arm.snapshot_verified
                        else "candidate_supplied"
                    ),
                    arm.ancestor_fit_through,
                    status,
                    summary,
                    len(fold_games),
                    supported,
                )
            )
    return Panel(
        rows=tuple(rows),
        eligibility=tuple(eligibility),
        ledger=tuple(ledger),
        checkpoints=tuple(checkpoints),
        config=cfg,
    )


# --- resampling (paired Monday-week primary, whole-game sensitivity) ----------------------


def _cluster_sums(values: FloatArray, clusters: IntArray) -> tuple[FloatArray, IntArray]:
    uniq, inverse = np.unique(clusters, return_inverse=True)
    sums = np.bincount(inverse, weights=values, minlength=len(uniq))
    counts = np.bincount(inverse, minlength=len(uniq))
    return sums, counts


def paired_bootstrap(
    margin: FloatArray,
    pred_cand: FloatArray,
    pred_ctrl: FloatArray,
    week_ords: IntArray,
    *,
    draws: int = BOOTSTRAP_DRAWS,
    seed: int = BOOTSTRAP_SEED,
    cluster: str = "week",
) -> dict[str, Any]:
    """Paired delta-RMSE bootstrap (candidate - control; negative favours candidate)."""
    y = np.asarray(margin, dtype=np.float64)
    pc = np.asarray(pred_cand, dtype=np.float64)
    pt = np.asarray(pred_ctrl, dtype=np.float64)
    n = int(y.size)
    if n == 0 or pc.shape != y.shape or pt.shape != y.shape:
        raise ValueError("paired_bootstrap: shape mismatch or empty")
    if not (np.isfinite(y).all() and np.isfinite(pc).all() and np.isfinite(pt).all()):
        raise ValueError("paired_bootstrap: non-finite inputs")
    if cluster == "week":
        clusters = np.asarray(week_ords, dtype=np.int64)
    elif cluster == "game":
        clusters = np.arange(n, dtype=np.int64)
    else:
        raise ValueError(f"unknown cluster {cluster!r}")
    point = float(np.sqrt(np.mean((y - pc) ** 2)) - np.sqrt(np.mean((y - pt) ** 2)))
    se_c, _ = _cluster_sums((y - pc) ** 2, clusters)
    se_t, counts = _cluster_sums((y - pt) ** 2, clusters)
    k = int(se_c.size)
    if draws <= 0 or k < 2:
        return {
            "delta_rmse": point,
            "ci95": None,
            "p_two_sided": None,
            "n": n,
            "n_clusters": k,
            "draws": int(draws),
            "seed": int(seed),
            "cluster": cluster,
        }
    rng = np.random.default_rng(int(seed))
    samples: list[FloatArray] = []
    done = 0
    while done < int(draws):
        take = min(1000, int(draws) - done)
        idx = rng.integers(0, k, size=(take, k))
        tot_c = se_c[idx].sum(axis=1)
        tot_t = se_t[idx].sum(axis=1)
        tot_n = counts[idx].sum(axis=1).astype(np.float64)
        samples.append(np.sqrt(tot_c / tot_n) - np.sqrt(tot_t / tot_n))
        done += take
    boot = np.concatenate(samples)
    lo, hi = (float(v) for v in np.percentile(boot, [2.5, 97.5]))
    p = float(min(1.0, 2.0 * min(float(np.mean(boot <= 0.0)), float(np.mean(boot >= 0.0)))))
    return {
        "delta_rmse": point,
        "ci95": [lo, hi],
        "p_two_sided": p,
        "n": n,
        "n_clusters": k,
        "draws": int(draws),
        "seed": int(seed),
        "cluster": cluster,
    }


def holm_family(pvals: Mapping[str, float | None]) -> dict[str, dict[str, Any]]:
    """Holm step-down adjustment at family alpha 0.05 over supplied p-values."""
    items = [(name, float(p)) for name, p in pvals.items() if p is not None]
    items.sort(key=lambda kv: kv[1])
    m = len(items)
    out: dict[str, dict[str, Any]] = {}
    running = 0.0
    for rank, (name, p) in enumerate(items):
        adj = min(1.0, (m - rank) * p)
        running = max(running, adj)
        out[name] = {"p": p, "p_holm": running, "reject05": bool(running <= 0.05)}
    for name in pvals:
        out.setdefault(name, {"p": None, "p_holm": None, "reject05": False})
    return out


# --- scoring (labels join here only) --------------------------------------------------------


def score_panel(
    panel: Panel,
    labels: Mapping[str, float],
    *,
    draws: int = BOOTSTRAP_DRAWS,
    seed: int = BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """Score panel arms against separate labels; paired sets include fallbacks."""
    arms = list(panel.arms())
    extra = sorted(set(labels) - {r.game_id for r in panel.rows})
    if extra:
        raise ValueError(f"labels for unexpected keys {extra[:3]}")

    def block(rows: Sequence[ForecastRow]) -> dict[str, Any]:
        scored_rows = [r for r in rows if r.game_id in labels]
        weeks = np.array([r.week_monday_ord for r in scored_rows], dtype=np.int64)
        arm_scores: dict[str, Any] = {}
        for arm in arms:
            present = [r for r in scored_rows if arm in r.preds]
            if not present:
                arm_scores[arm] = {"n_scored": 0, "n_withheld_or_unlabeled": len(scored_rows)}
                continue
            py = np.array([float(labels[r.game_id]) for r in present], dtype=np.float64)
            pp = np.array([float(r.preds[arm]) for r in present], dtype=np.float64)
            err = py - pp
            arm_scores[arm] = {
                "n_scored": len(present),
                "n_fallback": sum(1 for r in present if arm in r.fallback_arms),
                "n_withheld_or_unlabeled": len(scored_rows) - len(present),
                "rmse": float(np.sqrt(np.mean(err**2))),
                "mae": float(np.mean(np.abs(err))),
                "bias_actual_minus_pred": float(np.mean(err)),
            }
        contrasts: dict[str, Any] = {}
        pairs: list[tuple[str, str]] = [(B2B_CONTROL, PRIOR_ONLY)]
        for arm in arms:
            if arm not in CONTROL_ARMS:
                pairs += [(arm, PRIOR_ONLY), (arm, B2B_CONTROL)]
        for cand, ctrl in pairs:
            common = [r for r in scored_rows if cand in r.preds and ctrl in r.preds]
            if len(common) < 2:
                contrasts[f"{cand}_minus_{ctrl}"] = {
                    "n_paired": len(common),
                    "week": None,
                    "game": None,
                }
                continue
            cy = np.array([float(labels[r.game_id]) for r in common], dtype=np.float64)
            cc = np.array([float(r.preds[cand]) for r in common], dtype=np.float64)
            ct = np.array([float(r.preds[ctrl]) for r in common], dtype=np.float64)
            cw = np.array([r.week_monday_ord for r in common], dtype=np.int64)
            contrasts[f"{cand}_minus_{ctrl}"] = {
                "n_paired": len(common),
                "week": paired_bootstrap(cy, cc, ct, cw, draws=draws, seed=seed, cluster="week"),
                "game": paired_bootstrap(cy, cc, ct, cw, draws=draws, seed=seed, cluster="game"),
            }
        pvals = {
            name: (con["week"]["p_two_sided"] if con.get("week") else None)
            for name, con in contrasts.items()
        }
        weeks_n = int(len(set(weeks.tolist()))) if scored_rows else 0
        return {
            "n_rows": len(rows),
            "n_labeled": len(scored_rows),
            "n_unlabeled": len(rows) - len(scored_rows),
            "n_weeks": weeks_n,
            "arms": arm_scores,
            "contrasts": contrasts,
            "holm_week": holm_family(pvals),
        }

    folds: dict[str, Any] = {}
    for fold in sorted({r.season for r in panel.rows}):
        folds[str(fold)] = block([r for r in panel.rows if r.season == fold])
    return {
        "folds": folds,
        "pooled": block(list(panel.rows)),
        "label_source": "separate_labels_mapping_joined_only_at_scoring",
    }


# --- power simulation ------------------------------------------------------------------------


@dataclass(frozen=True)
class PowerSeries:
    """Empirical paired triples for planning (labelled source is caller's).

    ``pred_proxy`` is a real third prediction series supplying the empirical
    paired-difference distribution (challenger proxy); scaling its errors to
    the target effect preserves per-game variance vs both controls.
    """

    margin: FloatArray
    pred_a: FloatArray
    pred_b: FloatArray
    week_ords: IntArray
    slice_mask: BoolArray
    pred_proxy: FloatArray | None = None

    def __post_init__(self) -> None:
        n = int(self.margin.size)
        proxy = self.pred_a if self.pred_proxy is None else self.pred_proxy
        if not (
            self.pred_a.size
            == self.pred_b.size
            == self.week_ords.size
            == self.slice_mask.size
            == proxy.size
            == n
        ):
            raise ValueError("PowerSeries arrays must share length")
        if n == 0 or not (
            np.isfinite(self.margin).all()
            and np.isfinite(self.pred_a).all()
            and np.isfinite(self.pred_b).all()
            and np.isfinite(proxy).all()
        ):
            raise ValueError("PowerSeries needs finite non-empty predictions")


def _rmse(errors: FloatArray) -> float:
    return float(np.sqrt(np.mean(errors**2)))


def _cluster_var(mean_diff: FloatArray, clusters: IntArray) -> float:
    """Cluster-robust variance of mean(d_i) by whole clusters (planning approx)."""
    uniq, inverse = np.unique(clusters, return_inverse=True)
    centered = mean_diff - float(np.mean(mean_diff))
    sums = np.bincount(inverse, weights=centered, minlength=len(uniq))
    n = float(mean_diff.size)
    return float(np.sum(sums**2)) / (n * n)


def analytic_illustration(
    sd_a: float, rmse_a: float, sd_b: float, rmse_b: float, n_games: int
) -> dict[str, Any]:
    """Roadmap power illustration recomputed per control (union-bound joint)."""

    def side(sd: float, rmse_c: float) -> dict[str, Any]:
        s = sd / (2.0 * rmse_c * math.sqrt(n_games))
        g = max(MIN_ABS_REDUCTION, MIN_REL_REDUCTION * rmse_c, 1.96 * s)
        return {
            "se_delta_rmse": s,
            "gate_g": g,
            "req_effect_80pct_one_control": g + 0.8416212335729143 * s,
            "req_effect_90pct_one_control": g + 1.2815515655446004 * s,
            "power_true_0_05_vs_zero_only": float(
                1.0 - 0.5 * (1.0 + math.erf((0.0 - 0.05) / (s * math.sqrt(2.0))))
            )
            if s > 0
            else None,
        }

    a, b = side(sd_a, rmse_a), side(sd_b, rmse_b)
    return {
        "n_games": int(n_games),
        "control_a": a,
        "control_b": b,
        "req_effect_80pct_joint_union_bound": max(
            float(a["req_effect_90pct_one_control"]), float(b["req_effect_90pct_one_control"])
        ),
        "note": "90% per control suffices for >=80% joint by union bound (roadmap); "
        "gates use max(0.05, 1% RMSE, 1.96*SE) per control.",
    }


def simulate_joint_passage(
    series: PowerSeries,
    *,
    effect_a: float,
    n_weeks: int,
    draws: int = 2000,
    seed: int = BOOTSTRAP_SEED,
    coverage: float = 1.0,
    base: str = "a",
) -> dict[str, Any]:
    """Empirical week-resample joint-passage simulation vs BOTH controls.

    Challenger (planning hypothetical, labelled): the proxy series' errors
    scaled by ``(RMSE_base - effect_a)/RMSE_proxy`` so its full-series RMSE
    reduction vs the base arm is ``effect_a`` points, preserving empirical
    per-game paired-difference variance (and cross-control correlation)
    from the proxy-vs-controls triples. (Scaling the base arm's own errors
    would make the base contrast degenerate and is not used.) Passage
    applies the full prospective rule per replicate: point reduction
    >= max(0.05, 1% of each control RMSE), week-CI upper < 0 (cluster-
    robust SE approximation), >=20 weeks, coverage gate, and safety-slice
    harm <=2% relative vs base. Achieved reductions are reported.
    """
    if base not in ("a", "b"):
        raise ValueError("base must be 'a' or 'b'")
    y = series.margin
    p_base = series.pred_a if base == "a" else series.pred_b
    p_other = series.pred_b if base == "a" else series.pred_a
    p_proxy = series.pred_a if series.pred_proxy is None else series.pred_proxy
    rmse_base_full = _rmse(y - p_base)
    rmse_proxy_full = _rmse(y - p_proxy)
    target = max(rmse_base_full - float(effect_a), 0.05 * rmse_base_full)
    scale = target / rmse_proxy_full if rmse_proxy_full > 0 else 1.0
    p_chal = y - scale * (y - p_proxy)
    se_chal = (y - p_chal) ** 2
    se_base = (y - p_base) ** 2
    se_other = (y - p_other) ** 2
    d_base = se_chal - se_base
    d_other = se_chal - se_other
    # Cluster-robust SEs of mean(d) on the full series -> delta-RMSE SEs.
    var_w_base = _cluster_var(d_base, series.week_ords)
    var_w_other = _cluster_var(d_other, series.week_ords)
    weeks_uniq, week_inverse = np.unique(series.week_ords, return_inverse=True)
    n_weeks_emp = int(weeks_uniq.size)
    rng = np.random.default_rng(int(seed))
    gates = {
        "point_and_ci_vs_base": 0,
        "point_and_ci_vs_other": 0,
        "slice_harm_ok": 0,
        "joint": 0,
    }
    achieved_other: list[float] = []
    structure_ok = n_weeks >= MIN_WEEKS and coverage >= MIN_COVERAGE
    slice_idx = np.flatnonzero(series.slice_mask)
    for _ in range(int(draws)):
        picked = rng.integers(0, n_weeks_emp, size=int(n_weeks))
        counts_w = np.bincount(picked, minlength=n_weeks_emp).astype(np.float64)
        w = counts_w[week_inverse]
        n_eff = float(np.sum(w))
        if n_eff <= 0:
            continue
        mse_chal = float(np.sum(w * se_chal) / n_eff)
        mse_base = float(np.sum(w * se_base) / n_eff)
        mse_other = float(np.sum(w * se_other) / n_eff)
        r_chal, r_base, r_other = (math.sqrt(max(v, 0.0)) for v in (mse_chal, mse_base, mse_other))
        delta_base = r_chal - r_base
        delta_other = r_chal - r_other
        achieved_other.append(-delta_other)
        # SE(delta) approx: cluster-robust var of mean(d) scaled to replicate n.
        se_delta_base = (
            math.sqrt(var_w_base * (y.size / n_eff)) / (2.0 * max(r_base, 1e-9))
            if var_w_base > 0
            else 0.0
        )
        se_delta_other = (
            math.sqrt(var_w_other * (y.size / n_eff)) / (2.0 * max(r_other, 1e-9))
            if var_w_other > 0
            else 0.0
        )
        need_base = max(MIN_ABS_REDUCTION, MIN_REL_REDUCTION * r_base)
        need_other = max(MIN_ABS_REDUCTION, MIN_REL_REDUCTION * r_other)
        pass_base = delta_base <= -need_base and delta_base + 1.96 * se_delta_base < 0.0
        pass_other = delta_other <= -need_other and delta_other + 1.96 * se_delta_other < 0.0
        gates["point_and_ci_vs_base"] += int(pass_base)
        gates["point_and_ci_vs_other"] += int(pass_other)
        slice_ok = True
        if slice_idx.size:
            ws = w[slice_idx]
            ns = float(np.sum(ws))
            if ns > 0:
                r_chal_s = math.sqrt(float(np.sum(ws * se_chal[slice_idx]) / ns))
                r_base_s = math.sqrt(float(np.sum(ws * se_base[slice_idx]) / ns))
                slice_ok = (r_chal_s - r_base_s) <= SAFETY_MAX_REL_HARM * r_base_s
        gates["slice_harm_ok"] += int(slice_ok)
        if structure_ok and pass_base and pass_other and slice_ok:
            gates["joint"] += 1
    d = max(int(draws), 1)
    return {
        "effect_vs_base_points": float(effect_a),
        "base": base,
        "n_weeks": int(n_weeks),
        "coverage_assumed": float(coverage),
        "structure_gate_ok": bool(structure_ok),
        "draws": int(draws),
        "seed": int(seed),
        "pass_vs_base_rate": gates["point_and_ci_vs_base"] / d,
        "pass_vs_other_rate": gates["point_and_ci_vs_other"] / d,
        "slice_ok_rate": gates["slice_harm_ok"] / d,
        "joint_passage_rate": gates["joint"] / d,
        "achieved_reduction_vs_other_mean": float(np.mean(achieved_other))
        if achieved_other
        else None,
        "challenger_definition": "proxy_series_errors_scaled_to_effect_vs_base_planning_hypothetical",
        "ci_gate": "cluster_robust_se_normal_approx_1.96SE_labelled_approximation",
    }


def required_weeks_scan(
    series: PowerSeries,
    *,
    effects: Sequence[float],
    weeks_grid: Sequence[int] = (20, 26, 35, 52, 78, 104, 156),
    draws: int = 1000,
    seed: int = BOOTSTRAP_SEED,
    coverage: float = 1.0,
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for effect in effects:
        cells: list[dict[str, Any]] = []
        first80: int | None = None
        for weeks in weeks_grid:
            cell = simulate_joint_passage(
                series,
                effect_a=float(effect),
                n_weeks=int(weeks),
                draws=draws,
                seed=seed,
                coverage=coverage,
            )
            cells.append(cell)
            if first80 is None and cell["joint_passage_rate"] >= 0.80:
                first80 = int(weeks)
        out.append(
            {
                "effect_vs_base_points": float(effect),
                "cells": cells,
                "first_weeks_at_or_above_80pct_joint": first80,
                "games_at_first80_approx": int(
                    round(
                        first80 * series.margin.size / max(len(set(series.week_ords.tolist())), 1)
                    )
                )
                if first80 is not None
                else None,
                "verdict_at_max_grid": (
                    "feasible_within_grid" if first80 is not None else "shortfall_beyond_grid"
                ),
            }
        )
    return out


# --- reproduction helpers ---------------------------------------------------------------------


def reconciliation_record() -> dict[str, Any]:
    return {
        "unorientable_games_10": [dict(x) for x in UNORIENTABLE_GAMES],
        "possession_target_disagreements_2": [dict(x) for x in POSSESSION_MISMATCHES],
        "derivation": (
            "unorientable: loader regular games 2023-25 (3,690) minus #536 fixture regular keys "
            "(3,680) = exactly these 10, all with loader home/away None. possession: #548-panel y "
            "vs fixture y on common keys (210,324/210,324 and 208,155/208,155 common incl. the "
            "mismatch) differs on exactly these 2 keys (1 per Gold fold, 0 Silver), matching #607."
        ),
    }


def reproduction_from_fixture(fixture_dir: Path) -> dict[str, Any]:
    """Reproduce #536 Gold/Silver counts+MSEs; spot-check #570/#607 headlines."""
    from bil.evaluation import m12_reference as ref

    fixture = ref.read_fixture(fixture_dir)
    summary = ref.verify_fixture(fixture)
    games = fixture.games

    # Gold/Silver regular pooled ten-arm + team_daily RMSEs from fixture.
    def pooled_rmse(mask_labels: Sequence[str], key: str) -> float:
        codes = [ref.COHORT_LABELS.index(x) for x in mask_labels]
        mask = np.isin(np.asarray(games["cohort"]), codes) & ~np.asarray(
            games["playoff"], dtype=bool
        )
        y = np.asarray(games["margin"])[mask].astype(np.float64)
        p = np.asarray(games[key])[mask].astype(np.float64)
        return float(np.sqrt(np.mean((y - p) ** 2)))

    gold_ten = pooled_rmse([ref.GOLD], "ensemble_all_projected")
    gold_team = pooled_rmse([ref.GOLD], "projected_team_daily")
    poss = fixture.possessions
    gold_mask = (np.asarray(poss["cohort"]) == ref.COHORT_LABELS.index(ref.GOLD)) & ~np.asarray(
        poss["playoff"], dtype=bool
    )
    y = np.asarray(poss["y"])[gold_mask].astype(np.float64)
    p = np.asarray(poss["ensemble_all"])[gold_mask].astype(np.float64)
    lf_mse = float(np.mean((y - p) ** 2) - np.mean(y - p) ** 2)
    if abs(gold_ten - PUBLISHED_570["gold_pooled"]["ten_arm_rmse"]) > 1e-3:
        raise ValueError(f"#570 ten-arm Gold RMSE spot-check drift: {gold_ten}")
    if abs(gold_team - PUBLISHED_570["gold_pooled"]["team_daily_rmse"]) > 1e-3:
        raise ValueError(f"#570 team_daily Gold RMSE spot-check drift: {gold_team}")
    return {
        "verify_fixture": summary,
        "pinned_536": PINNED_536,
        "spot_checks_vs_570_published": {
            "gold_ten_arm_rmse_fixture": gold_ten,
            "gold_team_daily_rmse_fixture": gold_team,
            "published_570": PUBLISHED_570["gold_pooled"],
            "match_within_1e_3": True,
        },
        "spot_checks_vs_607_published": {
            "gold_ten_arm_level_free_mse_fixture_full_pool": lf_mse,
            "published_607_common_pool": PUBLISHED_607["ten_arm_level_free_mse_common"],
            "note": "difference is the 2 excluded y-mismatch possessions (#607) plus common-pool restriction",
        },
        "fixture_manifest_sha256": str(fixture.manifest.get("manifest_sha256", "")),
        "stress_only_label": "full_536_reference_post_selection_stress_only_not_in_dev_panels",
    }


def benchmark_counts_check() -> dict[str, Any]:
    repo = Path(__file__).resolve().parents[3]
    path = repo / "docs" / "research" / "m11-final-benchmark.json"
    if not path.is_file():
        return {"available": False, "reason": "benchmark_json_not_found"}
    data = json.loads(path.read_text(encoding="utf-8"))
    cohorts = data["results"]["cohorts"]
    out: dict[str, Any] = {}
    for label, pin in PINNED_536.items():
        got = int(cohorts[label]["games"]["projected"]["games"])
        out[label] = {
            "benchmark_games": got,
            "pinned_games": pin["games"],
            "match": got == pin["games"],
        }
        if got != pin["games"]:
            raise ValueError(f"benchmark {label} game count drift: {got} vs {pin['games']}")
    out["benchmark_sha256"] = _sha256_file(path)
    return out


def feature_pins(data_root: Path | None) -> dict[str, Any]:
    from bil.evaluation.m12_manifest import canonical_sources

    pins: dict[str, Any] = {
        "sources": [
            {
                "source_id": s.source_id,
                "family": s.family,
                "version": s.version,
                "rights": s.rights,
                "time_basis": s.time_basis,
                "fallback": s.fallback,
            }
            for s in canonical_sources()
        ],
        "dev_cutoff": DEV_CUTOFF.isoformat(),
    }
    if data_root is not None:
        ledger_manifest = data_root / "processed" / "game-context-v3-release" / "manifest.json"
        if ledger_manifest.is_file():
            pins["game_context_ledger_manifest_sha256"] = _sha256_file(ledger_manifest)
    return pins


# --- real-data runner (lazy heavy imports; import stays light) -------------------------------


def _peak_mb() -> float | None:
    try:
        return float(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss) / 2**20
    except (ValueError, OSError):
        return None


def _load_dev_inputs(
    data_root: Path,
) -> tuple[
    list[HistoryGame],
    list[ForecastGame],
    dict[str, float],
    list[str],
    dict[str, str],
    dict[str, Any],
]:
    """Loader games + #561 ledger flags. Returns history, eval, labels, expected, reasons, meta."""
    from bil.evaluation.m12_environment import LEDGER_MANIFEST
    from bil.evaluation.m12_manifest import assert_forecast_fields
    from bil.models.darko import validation as darko
    from bil.models.expected_impact_outer import ADDENDUM, parse_config

    ledger_root = data_root / "processed" / "game-context-v3-release"
    manifest_sha = _sha256_file(ledger_root / "manifest.json")
    if manifest_sha != LEDGER_MANIFEST:
        raise ValueError(f"game-context ledger manifest drift: {manifest_sha}")
    assert_forecast_fields(
        [
            "game_id",
            "season",
            "team_id",
            "designated_home",
            "neutral_site",
            "b2b",
            "previous_game_date",
        ]
    )
    import duckdb

    ledger: dict[tuple[str, str], dict[str, Any]] = {}
    with duckdb.connect(config={"threads": 2}) as db:
        rows = db.execute(
            "SELECT game_id, team_id, designated_home, neutral_site, b2b FROM read_parquet(?)",
            [str(ledger_root / "game_context.parquet")],
        ).fetchall()
    for game_id, team_id, designated_home, neutral_site, b2b in rows:
        ledger[(str(game_id), str(int(team_id)))] = {
            "designated_home": bool(designated_home),
            "neutral_site": bool(neutral_site),
            "b2b": bool(b2b),
        }
    logs, games = darko._load_all_logs_and_games(
        data_root / "raw", parse_config(ADDENDUM.read_text())
    )
    _ = logs
    history: list[HistoryGame] = []
    eval_games: list[ForecastGame] = []
    labels: dict[str, float] = {}
    expected: list[str] = []
    missing_reasons: dict[str, str] = {}
    meta: dict[str, Any] = {
        "ledger_manifest_sha256": manifest_sha,
        "ledger_rows": len(rows),
        "loader_games": len(games),
    }
    neutral_counts: dict[str, int] = {}
    for g in games:
        if g.playoff or g.season < 2018 or g.season > 2022:
            continue
        gid = str(g.game_id).strip()
        if g.season in DEV_FOLDS:
            expected.append(gid)
        if g.home is None or g.away is None or g.margin is None:
            if g.season in DEV_FOLDS:
                missing_reasons[gid] = "unorientable_or_unlabeled_in_loader"
            continue
        home_row = ledger.get((gid, str(g.home)))
        away_row = ledger.get((gid, str(g.away)))
        if home_row is None or away_row is None:
            if g.season in DEV_FOLDS:
                missing_reasons[gid] = "ledger_row_missing_neutral_unknown_withheld"
            continue
        if home_row["neutral_site"] != away_row["neutral_site"]:
            raise ValueError(f"game {gid}: inconsistent neutral flags across teams")
        fg = ForecastGame(
            game_id=gid,
            season=int(g.season),
            day=g.day,
            home_team=str(g.home),
            away_team=str(g.away),
            neutral_site=bool(home_row["neutral_site"]),
            b2b_home=bool(home_row["b2b"]),
            b2b_away=bool(away_row["b2b"]),
        )
        if fg.neutral_site:
            neutral_counts[str(g.season)] = neutral_counts.get(str(g.season), 0) + 1
        if g.season in DEV_FOLDS:
            eval_games.append(fg)
            labels[gid] = float(g.margin)
        else:
            history.append(HistoryGame(fg, float(g.margin)))
    meta["neutral_eval_and_history_games_by_season"] = neutral_counts
    meta["n_history_pre_fold"] = len(history)
    meta["n_eval_forecast_games"] = len(eval_games)
    meta["n_expected_dev_keys"] = len(expected)
    return history, eval_games, labels, expected, missing_reasons, meta


def _parent_arm_inputs(
    data_root: Path, eval_games: Sequence[ForecastGame]
) -> tuple[list[CandidateArm], list[dict[str, Any]]]:
    """Raw projected game_raw per publisher arm via checked_snapshot (lazy)."""
    from bil.evaluation import m12_reference as ref
    from bil.evaluation.m11 import game_raw
    from bil.models.darko import validation as darko
    from bil.models.expected_impact_outer import ADDENDUM, parse_config
    from bil.models.team_outcomes import BoxIndex

    frozen = json.loads(ref.FREEZE.read_text(encoding="utf-8"))
    ref.verify_export_files(data_root, frozen)
    logs, all_games = darko._load_all_logs_and_games(
        data_root / "raw", parse_config(ADDENDUM.read_text())
    )
    index = BoxIndex.build(logs)
    by_id = {str(g.game_id).strip(): g for g in all_games}
    dev_games = [by_id[g.game_id] for g in eval_games]
    arms: list[CandidateArm] = []
    failures: list[dict[str, Any]] = []
    adapters = ref._adapters(data_root, frozen, list(DEV_FOLDS))
    for name in ref.ARMS:
        try:
            raw, fallback = game_raw(
                dev_games, index, adapters[name], EXPECTED_PACE, view="projected"
            )
            preds = {g.game_id: float(raw[i]) for i, g in enumerate(eval_games)}
            arms.append(
                CandidateArm(
                    name=name,
                    predictions=preds,
                    snapshot_verified=True,
                    ancestor_label="checked_snapshot_game_raw_projected_raw_no_frozen_head",
                )
            )
            failures.append(
                {"arm": name, "status": "ok", "mean_cold_fallback_share": float(np.mean(fallback))}
            )
        except Exception as exc:  # withheld, counted -- never backfilled
            failures.append(
                {"arm": name, "status": "withheld", "reason": f"{type(exc).__name__}: {exc}"}
            )
    return arms, failures


def run_evidence(
    *,
    data_root: Path,
    fixture_dir: Path | None,
    output: Path,
    bootstrap_draws: int = BOOTSTRAP_DRAWS,
    power_draws: int = 1500,
) -> dict[str, Any]:
    if output.exists():
        raise ValueError(f"Refusing to overwrite existing panel evidence: {output}")
    started = time.perf_counter()
    history, eval_games, labels, expected, missing_reasons, meta = _load_dev_inputs(data_root)
    parent_arms, parent_status = _parent_arm_inputs(data_root, eval_games)
    panel = build_panel(
        history,
        eval_games,
        eval_labels=labels,
        candidate_arms=parent_arms,
        expected_game_ids=expected,
        missing_expected_reasons=missing_reasons,
    )
    scores = score_panel(panel, labels, draws=bootstrap_draws)
    # Sensitivity: exclude disrupted games from every fit pool.
    panel_sens = build_panel(
        history,
        eval_games,
        eval_labels=labels,
        candidate_arms=parent_arms,
        config=PanelConfig(exclude_disrupted_from_fit=True),
        expected_game_ids=expected,
        missing_expected_reasons=missing_reasons,
    )
    scores_sens = score_panel(panel_sens, labels, draws=bootstrap_draws)

    reproduction: dict[str, Any] = {
        "benchmark_counts": benchmark_counts_check(),
        "published_570": PUBLISHED_570,
        "published_607": PUBLISHED_607,
    }
    power_fixture: dict[str, Any] | None = None
    analytic: dict[str, Any] | None = None
    if fixture_dir is not None:
        reproduction["fixture_536"] = reproduction_from_fixture(fixture_dir)
        from bil.evaluation import m12_reference as ref

        fixture = ref.read_fixture(fixture_dir)
        games_arr = fixture.games
        gold_code = ref.COHORT_LABELS.index(ref.GOLD)
        mask = (np.asarray(games_arr["cohort"]) == gold_code) & ~np.asarray(
            games_arr["playoff"], dtype=bool
        )
        y = np.asarray(games_arr["margin"])[mask].astype(np.float64)
        p_ten = np.asarray(games_arr["ensemble_all_projected"])[mask].astype(np.float64)
        p_team = np.asarray(games_arr["projected_team_daily"])[mask].astype(np.float64)
        days = np.asarray(games_arr["day"])[mask].astype(np.int64)
        week_ords = np.array(
            [int(d) - (date.fromordinal(int(d)).weekday()) for d in days], dtype=np.int64
        )
        slice_mask = np.abs(p_ten - p_team) > float(np.median(np.abs(p_ten - p_team)))
        p_proxy = np.asarray(games_arr["projected_darko_dpm"])[mask].astype(np.float64)
        series = PowerSeries(y, p_ten, p_team, week_ords, slice_mask, pred_proxy=p_proxy)
        d_ten_team = (y - p_team) ** 2 - (y - p_ten) ** 2
        analytic = analytic_illustration(
            PUBLISHED_570["sd_paired_sqerr_diff_adopted_572"],
            float(np.sqrt(np.mean((y - p_ten) ** 2))),
            float(np.std(d_ten_team, ddof=1)),
            float(np.sqrt(np.mean((y - p_team) ** 2))),
            int(y.size),
        )
        analytic["sd_team_from_fixture_ten_vs_team"] = float(np.std(d_ten_team, ddof=1))
        analytic["n_games_one_season_1230"] = analytic_illustration(
            PUBLISHED_570["sd_paired_sqerr_diff_adopted_572"],
            float(np.sqrt(np.mean((y - p_ten) ** 2))),
            float(np.std(d_ten_team, ddof=1)),
            float(np.sqrt(np.mean((y - p_team) ** 2))),
            1230,
        )
        power_fixture = {
            "source": "536_fixture_gold_ten_vs_team_controls_darko_dpm_proxy_challenger_empirical",
            "scan": required_weeks_scan(
                series, effects=(0.0, 0.05, 0.1, 0.2, 0.3), draws=power_draws
            ),
        }

    # Dev-fold power series (prior_only base, b2b other control).
    dev_rows = [r for r in panel.rows if r.game_id in labels]
    proxy_arm = "epm_v2" if all("epm_v2" in r.preds for r in dev_rows) else PRIOR_ONLY
    dev_series = PowerSeries(
        np.array([labels[r.game_id] for r in dev_rows], dtype=np.float64),
        np.array([float(r.preds[PRIOR_ONLY]) for r in dev_rows], dtype=np.float64),
        np.array([float(r.preds[B2B_CONTROL]) for r in dev_rows], dtype=np.float64),
        np.array([r.week_monday_ord for r in dev_rows], dtype=np.int64),
        np.array([r.neutral_site for r in dev_rows], dtype=bool),
        pred_proxy=np.array([float(r.preds[proxy_arm]) for r in dev_rows], dtype=np.float64),
    )
    power_dev = {
        "source": "dev_panel_prior_only_vs_b2b_empirical_triples",
        "scan": required_weeks_scan(
            dev_series,
            effects=(0.0, 0.05, 0.1, 0.2, 0.3),
            weeks_grid=(20, 26, 52),
            draws=power_draws,
        ),
        "note": "dev controls are earlier-only fits, weaker than the frozen stack; planning inputs only",
    }

    ledger_status: dict[str, int] = {}
    for entry in panel.ledger:
        key = f"{entry['arm']}:{entry['status']}"
        ledger_status[key] = ledger_status.get(key, 0) + 1
    evidence: dict[str, Any] = {
        "version": VERSION,
        "evidence_label": EVIDENCE_LABEL,
        "runtime_seconds": time.perf_counter() - started,
        "peak_rss_mib": _peak_mb(),
        "inputs_meta": meta,
        "feature_pins": feature_pins(data_root),
        "reproduction": reproduction,
        "reconciliation": reconciliation_record(),
        "parent_arm_status": parent_status,
        "eligibility": [c.record() for c in panel.eligibility],
        "ledger_status_counts": ledger_status,
        "checkpoints_summary": {
            "n_checkpoints": len(panel.checkpoints),
            "all_pool_max_known_before_checkpoint": all(
                bool(c["pool_max_known_before_checkpoint"]) for c in panel.checkpoints
            ),
            "fallback_checkpoints_prior": sum(
                1 for c in panel.checkpoints if c["prior"]["fallback"]
            ),
        },
        "scores": scores,
        "sensitivity_exclude_disrupted": {
            "distinct_disrupted_labeled_games_before_cutoff": sum(
                1 for h in history if h.forecast.disrupted and h.forecast.day < DEV_CUTOFF
            ),
            "checkpoint_pool_disrupted_memberships_summed_over_checkpoints": sum(
                int(c["n_pool_disrupted"]) for c in panel.checkpoints
            ),
            "pooled_arms": scores_sens["pooled"]["arms"],
            "pooled_contrasts": scores_sens["pooled"]["contrasts"],
        },
        "power_fixture_gold": power_fixture,
        "power_dev": power_dev,
        "analytic_illustration": analytic,
        "limitations": [
            "dev-fold parents are raw snapshot predictions without frozen heads; weaker than the frozen stack",
            "full 536 reference is post-selection stress only, never a dev-panel arm",
            "publisher ancestor tuning beyond loader-verified fit_through<snapshot is not exposed by adapters",
            "power challenger is a labelled proxy-series error-scaling planning hypothetical, not a candidate model",
            "historical clocks are retrospective date proxies (no witnessed release evidence)",
        ],
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(evidence, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    evidence["output"] = str(output)
    evidence["output_sha256"] = _sha256_file(output)
    return evidence


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="M12 chronological comparison panels (#637)")
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--fixture", type=Path, default=None)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--bootstrap-draws", type=int, default=BOOTSTRAP_DRAWS)
    parser.add_argument("--power-draws", type=int, default=1500)
    args = parser.parse_args(argv)
    repo = Path(__file__).resolve().parents[3]
    try:
        args.output.resolve().relative_to(repo.resolve())
    except ValueError:
        pass
    else:
        raise SystemExit(f"output must stay outside the repository: {args.output}")
    out = run_evidence(
        data_root=args.data_root,
        fixture_dir=args.fixture,
        output=args.output,
        bootstrap_draws=args.bootstrap_draws,
        power_draws=args.power_draws,
    )
    print(json.dumps({"output": out["output"], "output_sha256": out["output_sha256"]}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
