"""Chronological comparison panels and two-control power planning (#637).

Builds genuine out-of-fold forecast panels for the 2021-22 and 2022-23
development folds. Every fit and parent prediction used for a game is dated
strictly before that game's origin, and all tuning/calibration information
is strictly before 2023-07-01. The frozen #536 ten-arm reference is *not*
part of the development panels: it appears only in the labelled
post-selection stress/reproduction block. Unsupported arm cells are withheld
and counted, never backfilled with the full fitted stack (issue stop rule).

Fixed control definitions (predeclared here, not selected on the folds):

* ``prior_only_team`` -- feature ``x_prior`` is the ridge team-rating
  difference (designated home minus away) under
  ``team_outcomes.ridge_team_ratings`` semantics (the #536 `team_daily` raw
  construction; the frozen #536 config 60d/ridge 4 was selected on the dev
  folds and is **not** reused): half-life and ridge are selected by the #39
  grid on pre-2021 seasons only (2018-2020 targets, recorded in evidence).
  An exponentially weighted ridge of strictly-earlier margins on an
  unpenalized home column (0 at neutral sites) plus +/-1 team columns; the
  home beta is excluded and ``x_prior = rating[home] - rating[away]``.
  Prediction form mirrors the #570 game-trained single-counting form
  ``home_coef*home_ind + disrupted_coef*disrupted_home + slope*x_prior``
  with weekly (Monday) refits on the matured pool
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
ensemble weight is applied on dev panels -- scaled by an earlier-only pace
(mean team-game possessions on pre-2021 seasons; the frozen 99.928… pace is
a 2021–23 mean and is used only as a labelled sensitivity). Archeology
matters: most publisher arms selected hyperparameters on the scored dev
folds (#651 audit in the research doc), so they are `diagnostic_only` here
(excluded from eligibility contrasts and the Holm family, reported
separately); only arms with documented pre-dev constants are eligible
parents. Candidate arms (#639+) enter via ``CandidateArm`` and are withheld
unless an ancestor fit-through strictly before every origin (and before
2023-07-01) is given, or real per-origin snapshot records are supplied.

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
PRIOR_HALF_LIFE_DAYS = 120.0  # synthetic-test default only; real runs select pre-2021
PRIOR_RIDGE = 4.0
PRIOR_WINDOW_DAYS = 365
PRIOR_GRID_HALF_LIVES: tuple[float, ...] = (30.0, 60.0, 120.0, 240.0)  # #39 grid
PRIOR_GRID_RIDGES: tuple[float, ...] = (1.0, 4.0, 16.0)  # #39 grid
PRIOR_SELECTION_SEASONS: tuple[int, ...] = (2018, 2019, 2020)  # strictly pre-dev folds
FROZEN_PACE_2021_23 = 99.92825203252032  # in-fold constant: labelled sensitivity only
LF_607_TOLERANCE = 0.05  # fixture full-pool vs #607 common-pool LF MSE (2 exclusions)
WEEKLY_SLOPE_RIDGE = 10.0
B2B_PENALTY = 100.0
DISRUPTED_PENALTY = 100.0
MIN_TRAIN_GAMES = 30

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
class SnapshotRecord:
    """Per-origin snapshot identity extracted from a real adapter snapshot.

    There is deliberately no boolean "verified" flag: callers must supply the
    (model_id, config_hash, as_of_date, season) of the actual snapshot object
    used at each origin, which the builder checks fail-closed.
    """

    model_id: str
    config_hash: str
    as_of_date: date
    season: int


TUNING_AUDITS: tuple[str, ...] = ("pre_dev_constants", "dev_tuned", "tuning_unverified")


@dataclass(frozen=True)
class CandidateArm:
    """Candidate/parent arm. ``tuning_audit`` gates eligibility on every
    ancestry path: only `pre_dev_constants` (documented pre-dev tuning,
    pipm/bpm semantics) may be eligible; `dev_tuned` and the default
    `tuning_unverified` are diagnostic_only even with a dated ancestor.
    """

    name: str
    predictions: Mapping[str, float]
    ancestor_fit_through: date | None = None
    snapshot_records: Mapping[str, SnapshotRecord] | None = None
    tuning_audit: str = "tuning_unverified"
    ancestor_label: str = ""

    def __post_init__(self) -> None:
        if not self.name:
            raise ValueError("CandidateArm needs a name")
        if self.tuning_audit not in TUNING_AUDITS:
            raise ValueError(f"{self.name}: unknown tuning_audit {self.tuning_audit!r}")
        for key, value in self.predictions.items():
            if not np.isfinite(value):
                raise ValueError(f"{self.name}: non-finite prediction for {key}")


@dataclass(frozen=True)
class PanelConfig:
    exclude_disrupted_from_fit: bool = False
    min_train: int = MIN_TRAIN_GAMES
    prior_half_life: float = PRIOR_HALF_LIFE_DAYS
    prior_ridge: float = PRIOR_RIDGE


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

    def eligible_arms(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(c.arm for c in self.eligibility if c.status == "eligible"))

    def diagnostic_arms(self) -> tuple[str, ...]:
        return tuple(
            dict.fromkeys(c.arm for c in self.eligibility if c.status == "diagnostic_only")
        )


# --- prior-only feature (per-day ridge cache) ------------------------------------------


def _daily_team_ratings(
    labeled_sorted: Sequence[HistoryGame],
    days: Sequence[date],
    *,
    exclude_disrupted: bool,
    half_life: float = PRIOR_HALF_LIFE_DAYS,
    ridge: float = PRIOR_RIDGE,
) -> dict[date, tuple[float, dict[str, float]]]:
    """Ridge (home, team ratings) per origin day, strictly-earlier games only.

    Neutral-site history games contribute 0 to the home column (masking in
    the prior ridge, not only in weekly calibration).
    """
    import bisect

    by_day_teams: dict[date, set[str]] = {}
    for g in labeled_sorted:
        by_day_teams.setdefault(g.forecast.day, set()).update(
            (g.forecast.home_team, g.forecast.away_team)
        )
    out: dict[date, tuple[float, dict[str, float]]] = {}
    labeled = list(labeled_sorted)
    labeled_days = [g.forecast.day for g in labeled]
    seen_teams: set[str] = set()
    pos = 0
    for day in sorted(set(days)):
        while pos < len(labeled) and labeled[pos].forecast.day < day:
            seen_teams.update((labeled[pos].forecast.home_team, labeled[pos].forecast.away_team))
            pos += 1
        teams = sorted(seen_teams | by_day_teams.get(day, set()))
        if not teams:
            out[day] = (0.0, {})
            continue
        column = {t: i + 1 for i, t in enumerate(teams)}
        lo = bisect.bisect_left(labeled_days, date.fromordinal(day.toordinal() - PRIOR_WINDOW_DAYS))
        rows: list[FloatArray] = []
        response: list[float] = []
        weights: list[float] = []
        for g in labeled[lo:pos]:
            fg = g.forecast
            age = (day - fg.day).days
            if not 1 <= age <= PRIOR_WINDOW_DAYS:
                continue
            if exclude_disrupted and fg.disrupted:
                continue
            x = np.zeros(len(teams) + 1)
            x[0] = fg.home_ind
            x[column[fg.home_team]], x[column[fg.away_team]] = 1.0, -1.0
            rows.append(x)
            response.append(g.margin)
            weights.append(0.5 ** (age / half_life))
        if not rows:
            out[day] = (0.0, dict.fromkeys(teams, 0.0))
            continue
        design = np.asarray(rows, dtype=np.float64)
        y = np.asarray(response, dtype=np.float64)
        w = np.asarray(weights, dtype=np.float64)
        penalty = ridge * np.eye(len(teams) + 1)
        penalty[0, 0] = 0.0
        if not np.any(design[:, 0]):
            # All-neutral history window: home column is identically zero.
            sub = design[:, 1:]
            beta_sub = np.linalg.solve(
                sub.T @ (sub * w[:, None]) + ridge * np.eye(len(teams)), sub.T @ (w * y)
            )
            beta = np.concatenate([[0.0], beta_sub])
        else:
            beta = np.linalg.solve(design.T @ (design * w[:, None]) + penalty, design.T @ (w * y))
        out[day] = (float(beta[0]), {t: float(beta[column[t]]) for t in teams})
    return out


def select_prior_config(
    labeled: Sequence[HistoryGame],
    *,
    selection_seasons: Sequence[int] = PRIOR_SELECTION_SEASONS,
    exclude_disrupted: bool = False,
) -> tuple[float, float, dict[str, float]]:
    """#39 grid choice scored on pre-dev seasons only (true OOF for dev folds).

    Targets are regular games in ``selection_seasons``; each prediction is
    home_term + team diff from strictly-earlier games (select_team_config
    semantics). Tie-break mirrors #39: best RMSE, then (half_life, ridge).
    Games in or after the dev folds never enter the choice.
    """
    if any(s >= min(DEV_FOLDS) for s in selection_seasons):
        raise ValueError("prior selection seasons must precede the dev folds")
    labeled_sorted = sorted(labeled, key=lambda g: (g.forecast.day, g.forecast.game_id))
    targets = [g for g in labeled_sorted if g.forecast.season in selection_seasons]
    if not targets:
        raise ValueError("no pre-dev selection targets")
    scores: dict[str, float] = {}
    best: tuple[float, float, float] | None = None  # (rmse, half_life, ridge)
    for half_life in PRIOR_GRID_HALF_LIVES:
        for ridge in PRIOR_GRID_RIDGES:
            ratings = _daily_team_ratings(
                labeled_sorted,
                [g.forecast.day for g in targets],
                exclude_disrupted=exclude_disrupted,
                half_life=half_life,
                ridge=ridge,
            )
            errs = []
            for g in targets:
                home_term, team_ratings = ratings[g.forecast.day]
                pred = (
                    home_term * g.forecast.home_ind
                    + team_ratings.get(g.forecast.home_team, 0.0)
                    - team_ratings.get(g.forecast.away_team, 0.0)
                )
                errs.append(pred - g.margin)
            rmse = float(np.sqrt(np.mean(np.square(np.asarray(errs)))))
            scores[f"{half_life:g}/{ridge:g}"] = rmse
            key = (rmse, half_life, ridge)
            if best is None or key < best:
                best = key
    assert best is not None
    return float(best[1]), float(best[2]), scores


def compute_prior_diffs(
    labeled: Sequence[HistoryGame],
    games: Sequence[ForecastGame],
    *,
    exclude_disrupted: bool = False,
    half_life: float = PRIOR_HALF_LIFE_DAYS,
    ridge: float = PRIOR_RIDGE,
) -> dict[str, float]:
    """``x_prior`` per game from strictly-earlier labeled games only."""
    labeled_sorted = sorted(labeled, key=lambda g: (g.forecast.day, g.forecast.game_id))
    ratings = _daily_team_ratings(
        labeled_sorted,
        [g.day for g in games] + [g.forecast.day for g in labeled_sorted],
        exclude_disrupted=exclude_disrupted,
        half_life=half_life,
        ridge=ridge,
    )
    out: dict[str, float] = {}
    for fg in list(games) + [g.forecast for g in labeled_sorted]:
        _home, day_ratings = ratings.get(fg.day, (0.0, {}))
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


def _snapshot_reason(record: SnapshotRecord | None, game: ForecastGame) -> str | None:
    if record is None:
        return "missing_snapshot_record"
    if record.as_of_date > game.day:
        return "snapshot_after_origin"
    if record.season != game.season:
        return "snapshot_season_mismatch"
    if len(record.config_hash) != 64 or any(
        c not in "0123456789abcdef" for c in record.config_hash.lower()
    ):
        return "snapshot_config_hash_invalid"
    if not record.model_id:
        return "snapshot_model_id_missing"
    return None


def _arm_support(
    arm: CandidateArm, eval_games: Sequence[ForecastGame]
) -> tuple[dict[str, str | None], str, str]:
    """Per-game reason (None=supported), summary reason, eligibility tier.

    The tuning-audit downgrade applies REGARDLESS of ancestry source (#651
    focused re-review): `eligible` requires BOTH dated ancestry strictly
    before every origin (ancestor date or valid snapshot records) AND a
    clean tuning audit (`pre_dev_constants`). Arms with dev-tuned or
    unverified tuning are `diagnostic_only` on either path -- including
    #639+ candidate children of dev-tuned parents that supply an
    `ancestor_fit_through` date. A date or snapshot record alone never
    claims clean tuning.
    """
    eval_ids = {g.game_id for g in eval_games}
    extra = sorted(set(arm.predictions) - eval_ids)
    if extra:
        raise ValueError(f"{arm.name}: predictions for unexpected keys {extra[:3]}")
    if arm.snapshot_records is not None:
        extra_rec = sorted(set(arm.snapshot_records) - eval_ids)
        if extra_rec:
            raise ValueError(f"{arm.name}: snapshot records for unexpected keys {extra_rec[:3]}")
    reasons: dict[str, str | None] = {}
    if arm.ancestor_fit_through is not None and arm.ancestor_fit_through >= DEV_CUTOFF:
        for g in eval_games:
            reasons[g.game_id] = "ancestor_fit_through_on_or_after_dev_cutoff_2023_07_01"
        return reasons, "ancestor_fit_through_on_or_after_dev_cutoff_2023_07_01", "withheld"
    if arm.ancestor_fit_through is None and arm.snapshot_records is None:
        for g in eval_games:
            reasons[g.game_id] = "no_dated_ancestry_supplied"
        return reasons, "no_dated_ancestry_supplied", "withheld"
    # Tuning audit gates eligibility on EVERY ancestry path (ancestor date
    # and snapshot records alike); only the clean audit may be eligible.
    if arm.tuning_audit == "dev_tuned":
        tier = "diagnostic_only"
        audit_summary = (
            "snapshot_dated_dev_tuned_diagnostic"
            if arm.ancestor_fit_through is None
            else "ancestor_dated_dev_tuned_diagnostic"
        )
    elif arm.tuning_audit == "tuning_unverified":
        tier = "diagnostic_only"
        audit_summary = (
            "snapshot_dated_tuning_unverified"
            if arm.ancestor_fit_through is None
            else "ancestor_dated_tuning_unverified"
        )
    else:  # pre_dev_constants -- the only audited-clean tuning
        tier = "eligible"
        audit_summary = (
            "snapshot_dated_pre_dev_constants"
            if arm.ancestor_fit_through is None
            else "ancestor_strictly_before_every_origin"
        )
    snap_summary = audit_summary
    if arm.ancestor_fit_through is None and arm.snapshot_records is not None:
        identities = {(r.model_id, r.config_hash) for r in arm.snapshot_records.values()}
        if len(identities) > 1:
            for g in eval_games:
                reasons[g.game_id] = "snapshot_identity_inconsistent"
            return reasons, "snapshot_identity_inconsistent", "withheld"
    for g in eval_games:
        if g.game_id not in arm.predictions:
            reasons[g.game_id] = "missing_prediction"
        elif arm.ancestor_fit_through is not None and g.day <= arm.ancestor_fit_through:
            reasons[g.game_id] = "ancestor_fit_not_strictly_before_origin"
        elif arm.ancestor_fit_through is None and arm.snapshot_records is not None:
            reasons[g.game_id] = _snapshot_reason(arm.snapshot_records.get(g.game_id), g)
        else:
            reasons[g.game_id] = None
    supported = sum(1 for v in reasons.values() if v is None)
    if supported == len(eval_games):
        summary = snap_summary
    elif supported == 0:
        summary = sorted({v for v in reasons.values() if v})[0] if reasons else "no_games"
        tier = "withheld"
    else:
        summary = "partial_support_see_ledger"
        if tier == "eligible":
            tier = "withheld"
    return reasons, summary, tier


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
        labeled_all,
        eval_sorted,
        exclude_disrupted=cfg.exclude_disrupted_from_fit,
        half_life=cfg.prior_half_life,
        ridge=cfg.prior_ridge,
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

    support_by_arm: dict[str, tuple[CandidateArm, dict[str, str | None], str, str]] = {}
    for arm in candidate_arms:
        if arm.name in CONTROL_ARMS or arm.name in support_by_arm:
            raise ValueError(f"duplicate or control-colliding arm name {arm.name}")
        reasons, summary, tier = _arm_support(arm, eval_sorted)
        support_by_arm[arm.name] = (arm, reasons, summary, tier)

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
        for name, (arm, reasons, _summary, _tier) in support_by_arm.items():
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
        for name, (arm, reasons, summary, tier) in support_by_arm.items():
            supported = sum(1 for g in fold_games if reasons[g.game_id] is None)
            if tier == "diagnostic_only" and supported == len(fold_games):
                status = "diagnostic_only"
            elif tier == "eligible" and supported == len(fold_games):
                status = "eligible"
            else:
                status = "withheld"
            eligibility.append(
                EligibilityCell(
                    fold,
                    name,
                    arm.ancestor_label
                    or (
                        "per_origin_snapshot_records"
                        if arm.snapshot_records is not None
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
    """Score panel arms against separate labels; paired sets include fallbacks.

    Holm scope (declared): three families -- fold 2021, fold 2022, pooled --
    each over the *eligible* contrasts only (b2b-vs-prior plus eligible arms
    vs both controls). Diagnostic-only arms (dev-tuned / tuning-unverified
    ancestry) are scored and contrasted separately, labelled, and excluded
    from every Holm family.
    """
    arms = list(panel.arms())
    eligible = set(panel.eligible_arms()) | set(CONTROL_ARMS)
    diagnostic = set(panel.diagnostic_arms()) - eligible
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

        def _contrast(cand: str, ctrl: str) -> dict[str, Any]:
            common = [r for r in scored_rows if cand in r.preds and ctrl in r.preds]
            if len(common) < 2:
                return {"n_paired": len(common), "week": None, "game": None}
            cy = np.array([float(labels[r.game_id]) for r in common], dtype=np.float64)
            cc = np.array([float(r.preds[cand]) for r in common], dtype=np.float64)
            ct = np.array([float(r.preds[ctrl]) for r in common], dtype=np.float64)
            cw = np.array([r.week_monday_ord for r in common], dtype=np.int64)
            return {
                "n_paired": len(common),
                "week": paired_bootstrap(cy, cc, ct, cw, draws=draws, seed=seed, cluster="week"),
                "game": paired_bootstrap(cy, cc, ct, cw, draws=draws, seed=seed, cluster="game"),
            }

        contrasts: dict[str, Any] = {
            f"{B2B_CONTROL}_minus_{PRIOR_ONLY}": _contrast(B2B_CONTROL, PRIOR_ONLY)
        }
        for arm in sorted(eligible - set(CONTROL_ARMS)):
            contrasts[f"{arm}_minus_{PRIOR_ONLY}"] = _contrast(arm, PRIOR_ONLY)
            contrasts[f"{arm}_minus_{B2B_CONTROL}"] = _contrast(arm, B2B_CONTROL)
        contrasts_diagnostic: dict[str, Any] = {}
        for arm in sorted(diagnostic):
            contrasts_diagnostic[f"{arm}_minus_{PRIOR_ONLY}"] = _contrast(arm, PRIOR_ONLY)
            contrasts_diagnostic[f"{arm}_minus_{B2B_CONTROL}"] = _contrast(arm, B2B_CONTROL)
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
            "contrasts_diagnostic": contrasts_diagnostic,
            "contrasts_diagnostic_label": "diagnostic_only_unadjusted_excluded_from_holm_family",
            "holm_week": holm_family(pvals),
            "holm_scope_family_size": len(contrasts),
        }

    folds: dict[str, Any] = {}
    for fold in sorted({r.season for r in panel.rows}):
        folds[str(fold)] = block([r for r in panel.rows if r.season == fold])
    return {
        "folds": folds,
        "pooled": block(list(panel.rows)),
        "label_source": "separate_labels_mapping_joined_only_at_scoring",
        "holm_scope": {
            "families": ["fold_2021", "fold_2022", "pooled"],
            "eligible_arms": sorted(eligible),
            "diagnostic_arms_excluded": sorted(diagnostic),
        },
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
    # Unified scale: effects are stated vs the STRONGER (lower-RMSE) control.
    # A reduction E vs the stronger control is E + gap vs the weaker control
    # (gap = RMSE_weaker - RMSE_stronger), so the weaker-control requirement
    # expressed on the stronger scale is req_weaker - gap. Binding is the max.
    if rmse_a <= rmse_b:
        stronger, weaker, gap = "a", "b", rmse_b - rmse_a
        req_stronger = float(a["req_effect_90pct_one_control"])
        req_weaker_on_stronger_scale = float(b["req_effect_90pct_one_control"]) - gap
    else:
        stronger, weaker, gap = "b", "a", rmse_a - rmse_b
        req_stronger = float(b["req_effect_90pct_one_control"])
        req_weaker_on_stronger_scale = float(a["req_effect_90pct_one_control"]) - gap
    return {
        "n_games": int(n_games),
        "control_a": a,
        "control_b": b,
        "stronger_control": stronger,
        "weaker_control": weaker,
        "inter_control_gap_points": float(gap),
        "required_vs_each_control_90pct": {
            "a": float(a["req_effect_90pct_one_control"]),
            "b": float(b["req_effect_90pct_one_control"]),
        },
        "binding_required_reduction_vs_stronger": max(req_stronger, req_weaker_on_stronger_scale),
        "required_vs_weaker_expressed_on_stronger_scale": req_weaker_on_stronger_scale,
        "req_effect_80pct_joint_union_bound": max(req_stronger, req_weaker_on_stronger_scale),
        "note": "90% per control suffices for >=80% joint by union bound (roadmap); "
        "gates use max(0.05, 1% RMSE, 1.96*SE) per control; binding requirement is "
        "reduction vs the stronger control with the inter-control gap accounted.",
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
    harm_threshold: float = SAFETY_MAX_REL_HARM,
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
    achieved_base: list[float] = []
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
        achieved_base.append(-delta_base)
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
                slice_ok = (r_chal_s - r_base_s) <= float(harm_threshold) * r_base_s
        gates["slice_harm_ok"] += int(slice_ok)
        if structure_ok and pass_base and pass_other and slice_ok:
            gates["joint"] += 1
    d = max(int(draws), 1)
    return {
        "effect_vs_base_points": float(effect_a),
        "base": base,
        "harm_threshold_relative": float(harm_threshold),
        "n_weeks": int(n_weeks),
        "coverage_assumed": float(coverage),
        "structure_gate_ok": bool(structure_ok),
        "draws": int(draws),
        "seed": int(seed),
        "pass_vs_base_rate": gates["point_and_ci_vs_base"] / d,
        "pass_vs_other_rate": gates["point_and_ci_vs_other"] / d,
        "slice_ok_rate": gates["slice_harm_ok"] / d,
        "joint_passage_rate": gates["joint"] / d,
        "achieved_reduction_vs_base_mean": float(np.mean(achieved_base)) if achieved_base else None,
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
    base: str = "a",
    harm_threshold: float = SAFETY_MAX_REL_HARM,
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
                base=base,
                harm_threshold=harm_threshold,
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


def recompute_unorientable(data_root: Path, fixture_dir: Path) -> list[dict[str, Any]]:
    """Recompute the 10 unorientable games from loader-vs-fixture keys."""
    from bil.evaluation import m12_reference as ref
    from bil.models.darko import validation as darko
    from bil.models.expected_impact_outer import ADDENDUM, parse_config

    fixture = ref.read_fixture(fixture_dir)
    games_arr = fixture.games
    regular = ~np.asarray(games_arr["playoff"], dtype=bool)
    fixture_ids = {int(x) for x in np.asarray(games_arr["game_id"])[regular].tolist()}
    _logs, loader_games = darko._load_all_logs_and_games(
        data_root / "raw", parse_config(ADDENDUM.read_text())
    )
    meta = [
        (
            str(g.game_id).strip(),
            int(g.season),
            g.day.isoformat(),
            bool(g.playoff),
            g.home is None or g.away is None,
        )
        for g in loader_games
    ]
    return unorientable_diff(meta, fixture_ids)


def unorientable_diff(
    loader_meta: Sequence[tuple[str, int, str, bool, bool]], fixture_ids: set[int]
) -> list[dict[str, Any]]:
    """Pure loader-vs-fixture set diff (testable without the real loader)."""
    out: list[dict[str, Any]] = []
    for gid, season, day, playoff, unoriented in loader_meta:
        if season not in (2023, 2024, 2025) or playoff:
            continue
        gid_int = int(gid)
        if gid_int not in fixture_ids:
            out.append(
                {
                    "game_id": f"{gid_int:010d}",
                    "season": season,
                    "day": day,
                    "reason": "home_away_none_in_loader"
                    if unoriented
                    else "absent_from_fixture_keys",
                }
            )
    out.sort(key=lambda r: (r["day"], r["game_id"]))
    return out


def recompute_possession_mismatches(data_root: Path, fixture_dir: Path) -> list[dict[str, Any]]:
    """Recompute panel-vs-fixture y disagreements on common possession keys."""
    import os

    from bil.evaluation import m12_reference as ref
    from bil.models.m12_impact import load_possession_panel
    from bil.models.m12_possession_grading import _possession_seqs, common_indices

    # The reused panel loader anchors its cohort registration at the repo root.
    repo = Path(__file__).resolve().parents[3]
    if (repo / "docs" / "research" / "expanded-rapm-cohort-v1.json").is_file():
        os.chdir(repo)
    split_root = data_root / "processed" / "stint-split-v1-reviewed"
    panel, _audits = load_possession_panel(data_root, split_root, (2023, 2024, 2025))
    seq = _possession_seqs(split_root, (2023, 2024, 2025), panel)
    fixture = ref.read_fixture(fixture_dir)
    poss = fixture.possessions
    fx_season = np.asarray(poss["season"])
    fx_playoff = np.asarray(poss["playoff"], dtype=bool)
    fx_code = np.asarray(poss["game_id"], dtype=np.int64) * 1_000_000 + np.asarray(
        poss["possession_seq"], dtype=np.int64
    )
    fx_y = np.asarray(poss["y"], dtype=np.float64)
    panel_keys_all = panel.game_code.astype(np.int64) * 1_000_000 + seq.astype(np.int64)
    fold_by_season = {2023: "gold_2023_24", 2024: "gold_2024_25", 2025: "silver_2025_26"}
    out: list[dict[str, Any]] = []
    for season in (2023, 2024, 2025):
        pmask = np.flatnonzero(panel.season == season)
        pkeys = panel_keys_all[pmask]
        fidx = np.flatnonzero((fx_season == season) & ~fx_playoff)
        left, right = common_indices(pkeys.tolist(), fx_code[fidx].tolist())
        y_panel = panel.y_pp100[pmask[left]]
        y_fixture = fx_y[fidx[right]]
        for j in np.flatnonzero(y_panel != y_fixture):
            code = int(pkeys[left[j]])
            out.append(
                {
                    "fold": fold_by_season[season],
                    "game_id": f"{code // 1_000_000:010d}",
                    "possession_seq": int(code % 1_000_000),
                    "panel_y_pp100": float(y_panel[j]),
                    "fixture_y_pp100": float(y_fixture[j]),
                    "reason": "panel_vs_fixture_y_disagreement_excluded_by_607",
                }
            )
    return out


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
    if abs(lf_mse - PUBLISHED_607["ten_arm_level_free_mse_common"]) > LF_607_TOLERANCE:
        raise ValueError(
            f"#607 LF MSE spot-check drift beyond tolerance {LF_607_TOLERANCE}: {lf_mse}"
        )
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
            "tolerance": LF_607_TOLERANCE,
            "within_tolerance": bool(
                abs(lf_mse - PUBLISHED_607["ten_arm_level_free_mse_common"]) <= LF_607_TOLERANCE
            ),
            "note": "difference is the 2 excluded y-mismatch possessions (#607) plus common-pool restriction; fails closed above tolerance",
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


# Ancestry audit (#651 B1): arm -> (tuning_audit, producer/selection evidence).
ARM_AUDIT: dict[str, tuple[str, str]] = {
    "epm_v2": (
        "dev_tuned",
        "epm/v2_select.py:303 selection over DEV_SEASONS (epm/v2_inputs.py:40 DEV_SEASONS=(2021,2022))",
    ),
    "ei_daily": (
        "tuning_unverified",
        "M9.6 rating-cache archive shared with darko_dpm (lebron/validation.py:101-102); "
        "no separately traced pre-dev selection",
    ),
    "darko_dpm": (
        "dev_tuned",
        "darko/validation.py:441-461 temporal/penalty grid selected on 2021/2022 blocks",
    ),
    "lebron": (
        "dev_tuned",
        "lebron/validation.py:94 CALIBRATION_SEASONS=(2021,2022); ll.105-106 in-sample "
        "development pairs for lambda/half-life selection",
    ),
    "openrapm": (
        "tuning_unverified",
        "openrapm/development.py:28 DEVELOPMENT_SEASONS includes 2021,2022 (dev window)",
    ),
    "pipm_classic": (
        "pre_dev_constants",
        "pipm-freeze-v1 selected_parameters: none (S5 published constants)",
    ),
    "bpm_bpm2": (
        "pre_dev_constants",
        "bpm-freeze-v3 selected_parameters: none; S8 constants fit 1996-2016",
    ),
    "xpm": (
        "dev_tuned",
        "xpm/rapm.py:444-453 select_hyperparameters over DEV_SEASONS (xpm/rapm.py:69); call site :688",
    ),
    "current_pulse": (
        "tuning_unverified",
        "pulse/season.py:14-16 REML penalties on three seasons before each rated season; "
        "drift-arm selection not fully traced here",
    ),
    "arc": (
        "dev_tuned",
        "arc-loki-freeze-v2 dev_selection manifest; m11-final-comparative-study.md:693 "
        "outcome-informed arm",
    ),
}


def earlier_only_pace(
    data_root: Path,
    seasons: Sequence[int] = (2018, 2019, 2020),
    *,
    pace_files: Sequence[Path] | None = None,
) -> float:
    """Mean team-game possessions (same `poss` column as #39) on pre-2021 seasons."""
    import duckdb

    if pace_files is not None:
        paths = [str(p) for p in pace_files]
    else:
        from bil.features.box_build import TEAM_LOG
        from bil.models.rapm.multiseason import SEASON_PINS
        from bil.models.spm_build import LOG_PINS

        paths = [
            str(data_root / "raw" / SEASON_PINS[s].label / LOG_PINS[s][0] / TEAM_LOG)
            for s in seasons
        ]
    with duckdb.connect(config={"threads": 2}) as connection:
        value = connection.execute(
            "SELECT avg(poss) FROM read_parquet(?) WHERE left(game_id, 3) = '002'", [paths]
        ).fetchone()
    pace = float(value[0])  # type: ignore[index]
    if not np.isfinite(pace) or pace <= 0:
        raise ValueError(f"earlier-only pace invalid: {pace}")
    return pace


def _parent_arm_inputs(
    data_root: Path, eval_games: Sequence[ForecastGame], *, pace: float
) -> tuple[list[CandidateArm], list[dict[str, Any]]]:
    """Raw projected game_raw per publisher arm via checked_snapshot (lazy).

    Per-origin SnapshotRecords are extracted from the actual adapter
    snapshots (checked_snapshot), never asserted by flag.
    """
    from bil.evaluation import m12_reference as ref
    from bil.evaluation.m11 import game_raw
    from bil.evaluation.m11_ratings import checked_snapshot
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
        audit, evidence_line = ARM_AUDIT.get(name, ("tuning_unverified", "no audit row"))
        try:
            raw, fallback = game_raw(dev_games, index, adapters[name], pace, view="projected")
            records: dict[str, SnapshotRecord] = {}
            snap_cache: dict[tuple[int, date], Any] = {}
            for g in eval_games:
                key = (g.season, g.day)
                if key not in snap_cache:
                    snap_cache[key] = checked_snapshot(adapters[name], g.season, g.day)
                snap = snap_cache[key]
                records[g.game_id] = SnapshotRecord(
                    model_id=str(snap.model_id),
                    config_hash=str(snap.config_hash),
                    as_of_date=snap.as_of_date,
                    season=int(snap.season),
                )
            preds = {g.game_id: float(raw[i]) for i, g in enumerate(eval_games)}
            arms.append(
                CandidateArm(
                    name=name,
                    predictions=preds,
                    snapshot_records=records,
                    tuning_audit=audit,
                    ancestor_label=(
                        "checked_snapshot_records_game_raw_projected_raw_no_frozen_head; "
                        f"audit={audit}: {evidence_line}"
                    ),
                )
            )
            failures.append(
                {
                    "arm": name,
                    "status": "ok",
                    "tuning_audit": audit,
                    "mean_cold_fallback_share": float(np.mean(fallback)),
                }
            )
        except Exception as exc:  # withheld, counted -- never backfilled
            failures.append(
                {
                    "arm": name,
                    "status": "withheld",
                    "tuning_audit": audit,
                    "reason": f"{type(exc).__name__}: {exc}",
                }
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
    # Prior-only config: #39 grid selected on pre-2021 seasons only (true OOF).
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
    scores = score_panel(panel, labels, draws=bootstrap_draws)
    # Sensitivity: exclude disrupted games from every fit pool.
    panel_sens = build_panel(
        history,
        eval_games,
        eval_labels=labels,
        candidate_arms=parent_arms,
        config=PanelConfig(
            exclude_disrupted_from_fit=True,
            prior_half_life=sel_half_life,
            prior_ridge=sel_ridge,
        ),
        expected_game_ids=expected,
        missing_expected_reasons=missing_reasons,
    )
    scores_sens = score_panel(panel_sens, labels, draws=bootstrap_draws)
    # Pace sensitivity: parent raws are linear in pace; rescale analytically.
    pace_scale = FROZEN_PACE_2021_23 / pace_early
    pace_sensitivity: dict[str, Any] = {
        "earlier_only_pace_pre2021": pace_early,
        "frozen_pace_2021_23_infold_constant": FROZEN_PACE_2021_23,
        "scale_frozen_over_earlier": pace_scale,
        "parent_rmse_primary_vs_frozen_sensitivity": {},
    }
    for arm in parent_arms:
        common = [gid for gid in arm.predictions if gid in labels]
        if not common:
            continue
        yv = np.array([labels[g] for g in common], dtype=np.float64)
        pv = np.array([arm.predictions[g] for g in common], dtype=np.float64)
        pace_sensitivity["parent_rmse_primary_vs_frozen_sensitivity"][arm.name] = {
            "earlier_only_pace_rmse": float(np.sqrt(np.mean((yv - pv) ** 2))),
            "frozen_pace_rmse": float(np.sqrt(np.mean((yv - pv * pace_scale) ** 2))),
        }
    # Reconciliation: recompute lists from loaders and assert disclosed equality.
    reconciliation_recompute: dict[str, Any] = {"status": "skipped_no_fixture"}
    if fixture_dir is not None:
        recomputed_unorientable = recompute_unorientable(data_root, fixture_dir)
        if recomputed_unorientable != [dict(x) for x in UNORIENTABLE_GAMES]:
            raise ValueError(
                f"unorientable recompute drift: {recomputed_unorientable} vs disclosed"
            )
        try:
            recomputed_mismatches = recompute_possession_mismatches(data_root, fixture_dir)
            mismatch_status = "recomputed_equal"
            if recomputed_mismatches != [dict(x) for x in POSSESSION_MISMATCHES]:
                raise ValueError(
                    f"possession mismatch recompute drift: {recomputed_mismatches} vs disclosed"
                )
        except FileNotFoundError as exc:
            recomputed_mismatches = []
            mismatch_status = f"skipped_missing_panel_inputs:{exc}"
        reconciliation_recompute = {
            "status": "recomputed_equal",
            "unorientable_n": len(recomputed_unorientable),
            "possession_mismatches_n": len(recomputed_mismatches),
            "possession_mismatch_status": mismatch_status,
        }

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

    # Dev-fold power series. Effects are stated vs the STRONGER (binding)
    # dev control = b2b_control (series b), on the same scale as the fixture
    # sim (base = ten-arm, the stronger fixture control). Prior-only is the
    # weaker other control; achieved reduction vs it is reported per cell.
    dev_rows = [r for r in panel.rows if r.game_id in labels]
    proxy_arm = "epm_v2" if all("epm_v2" in r.preds for r in dev_rows) else B2B_CONTROL
    dev_series = PowerSeries(
        np.array([labels[r.game_id] for r in dev_rows], dtype=np.float64),
        np.array([float(r.preds[PRIOR_ONLY]) for r in dev_rows], dtype=np.float64),
        np.array([float(r.preds[B2B_CONTROL]) for r in dev_rows], dtype=np.float64),
        np.array([r.week_monday_ord for r in dev_rows], dtype=np.int64),
        np.array([r.neutral_site for r in dev_rows], dtype=bool),
        pred_proxy=np.array([float(r.preds[proxy_arm]) for r in dev_rows], dtype=np.float64),
    )
    power_dev = {
        "source": "dev_panel_b2b_stronger_base_prior_only_weaker_other_epm_v2_proxy_empirical",
        "effect_scale": "reduction_vs_b2b_control_binding_stronger",
        "scan": required_weeks_scan(
            dev_series,
            effects=(0.0, 0.05, 0.1, 0.2, 0.3),
            weeks_grid=(20, 26, 52),
            draws=power_draws,
            base="b",
        ),
        "note": "dev controls are earlier-only fits, weaker than the frozen stack; planning inputs only",
    }
    # N1 sweeps: coverage gate and harm threshold as swept parameters.
    sweep_draws = min(int(power_draws), 500)
    power_sweeps: dict[str, Any] = {
        "coverage_sweep_fixture": [
            simulate_joint_passage(
                series, effect_a=0.2, n_weeks=26, draws=sweep_draws, coverage=cov
            )
            for cov in (0.90, 0.95, 0.99, 1.0)
        ]
        if fixture_dir is not None
        else [],
        "harm_threshold_sweep_fixture": [
            simulate_joint_passage(
                series, effect_a=0.2, n_weeks=26, draws=sweep_draws, harm_threshold=harm
            )
            for harm in (0.0, 0.01, 0.02, 0.05)
        ]
        if fixture_dir is not None
        else [],
        "coverage_sweep_dev": [
            simulate_joint_passage(
                dev_series, effect_a=0.3, n_weeks=26, draws=sweep_draws, coverage=cov, base="b"
            )
            for cov in (0.90, 0.95, 0.99, 1.0)
        ],
        "harm_threshold_sweep_dev": [
            simulate_joint_passage(
                dev_series,
                effect_a=0.3,
                n_weeks=26,
                draws=sweep_draws,
                harm_threshold=harm,
                base="b",
            )
            for harm in (0.0, 0.01, 0.02, 0.05)
        ],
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
        "reconciliation": {
            **reconciliation_record(),
            "recomputed_in_run": reconciliation_recompute,
        },
        "ancestry_audit": {
            arm: {"tuning_audit": audit, "evidence": line}
            for arm, (audit, line) in sorted(ARM_AUDIT.items())
        },
        "prior_config_selection_pre2021": {
            "selection_seasons": list(PRIOR_SELECTION_SEASONS),
            "chosen_half_life_days": sel_half_life,
            "chosen_ridge": sel_ridge,
            "grid_rmse": sel_scores,
            "note": "grid selected on pre-2021 targets only; frozen #536 60/4 was dev-selected and is not reused",
        },
        "pace": pace_sensitivity,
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
        "power_sweeps": power_sweeps,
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
