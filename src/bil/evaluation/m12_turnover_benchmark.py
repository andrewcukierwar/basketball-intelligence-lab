"""Nonlinear-interaction benchmark for team turnover forecasts (#640).

Question (issue #640 / roadmap E): at Eastern midnight, do nonlinear
interactions between earlier ballhandling, role concentration and opponent
pressure improve team turnover-rate forecasts beyond the #555 shrunk
offence/defence control and short-history controls?  The target changes from
#476 (player-season priors) to team-game turnover rate; the information set
is held fixed across learners.

Protocol frozen in this module (dev evidence only):

* Target: box ``TOV / accepted true possessions`` (rounded, #555 convention)
  on both-sided #552 regular-season keys (core-admitted rows).  Future
  turnovers/possessions are labels only.
* Dev folds 2021-22 and 2022-23 only for gates.  Inner configuration
  selection uses expanding season-block validation on seasons strictly
  before each outer fold (2019 history start, matching #555); tuning and
  calibration information is therefore strictly before every outer origin
  and before 2023-07-01.  Outer evaluation is a weekly (Monday checkpoint)
  walk-forward refit with the frozen selected configuration -- a rolling
  state update after the freeze, never a retune.
* Date eligibility reuses #637 semantics by import (``DEV_CUTOFF``,
  ``monday_ord``, ``holm_family`` from ``bil.evaluation.m12_panels``):
  dev-tuned publisher arms would be ``diagnostic_only``; no publisher arm is
  used here.  The #555 arms are frozen rules (no tuning) and are controls.
* Families (at most six configurations each, single inner seed 535, MLP
  outer finalists averaged over seeds 535/536/537): regularized binomial
  logistic (own L-BFGS solver), additive penalized splines (GAM-equivalent;
  ``pygam`` is not importable in the pinned environment, so this is stated
  plainly and sklearn ``SplineTransformer`` + the same binomial solver is
  used), hierarchical offence/defence partial pooling (MAP with Laplace
  predictive adjustment; prior SDs by fixed grid plus a method-of-moments
  empirical-Bayes configuration), LightGBM / XGBoost / CatBoost regressors
  on the logit rate with exposure weights (only when importable), and a
  small sklearn MLP on the logit rate (exposure-weighted).
  TabPFN is skipped by default: it is not importable and no checkpoint,
  terms, privacy, provenance or resource review was performed; nothing is
  downloaded.  Infeasible families are recorded, never presented as run.
* Player-role features (trailing-minute-weighted role concentration from
  earlier player box logs) are a separate ablation block at fixed learner
  and fixed selected configuration.
* Ensembles: logit-average, ridge binomial stacking on inner out-of-fold
  predictions, and a shallow LightGBM nonlinear stacker on the same inner
  predictions, each frozen before the outer fold.
* Primary metric: equal team-game rate MAE.  Secondary: exposure-weighted
  binomial log loss per trial and calibration.  Paired Monday-Sunday ET
  week bootstrap (10,000 draws, seed 535) plus whole-game sensitivity;
  Holm families are declared per scope (fold 2021, fold 2022, pooled) over
  every challenger arm.  Gate (roadmap decision rule 2 adapted to rate
  MAE): lower MAE in both folds vs the strongest prespecified control,
  pooled week-CI upper bound below zero, pooled Holm rejection, at least
  95% paired eligible coverage, at least 20 nonempty weeks, and no more
  than 2% relative harm on prespecified supported safety slices
  (opening weeks, low support, prior-season roster novelty, high
  exposure).  A safety slice is supported only with at least 200 rows
  AND at least 20 ET weeks; otherwise it is reported inconclusive.
  Direct paired tree-vs-logit head-to-head contrasts (base trees vs
  base logistic; roles LightGBM vs roles logistic) form a separate
  declared Holm family per scope.  No equal-compute cap exists: costs
  are recorded per family/fold/stage in the evidence cost ledger and
  the comparison is equal-information/equal-configuration-count.
* Downstream: changing only the turnover channel in the #556 count core
  (``regulation_game``) at fixed pace/shooting/other-event rates,
  reporting margin RMSE/MAE, total MAE, per-team points MAE/RMSE and
  turnover-count MAE/RMSE from the core ``TeamLine`` outputs; the
  maximum standalone margin-RMSE gain is bounded by the RMS movement of
  matched margin predictions (reverse triangle inequality).  The gate
  winner supplies the channel when the gate passes (otherwise the best
  pooled challenger, labelled as a non-gate fallback).
* Gold 2023-24/2024-25 and Silver 2025-26 are exposed post-selection stress
  only: configurations frozen from the 2022 dev fold, no tuning, excluded
  from Holm families and gates.

CLI (refuses overwrite; output must stay outside the repository)::

    python -m bil.evaluation.m12_turnover_benchmark --data-root "$ROOT/data" \
        --output /tmp/bil640/turnover-evidence.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import resource
import time
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bil.evaluation.m12_panels import DEV_CUTOFF, holm_family, monday_ord

FloatArray = NDArray[np.float64]
IntArray = NDArray[np.int64]

VERSION = "m12-turnover-issue-640-v1"
EVIDENCE_LABEL = "retrospective_replay_development"
BOOTSTRAP_SEED = 535
BOOTSTRAP_DRAWS = 10_000
DEV_FOLDS: tuple[int, ...] = (2021, 2022)
HISTORY_SEASONS: tuple[int, ...] = (2019, 2020)
STRESS_SEASONS: tuple[int, ...] = (2023, 2024, 2025)
LOADER_SEASONS: tuple[int, ...] = (2019, 2020, 2021, 2022, 2023, 2024, 2025)
SCHEDULED_TEAM_GAMES_DEV = 2460
MIN_PAIRED_COVERAGE = 0.95
MIN_WEEKS = 20
SAFETY_MAX_REL_HARM = 0.02
SAFETY_MIN_N = 200
PRIOR_TOV_RATE = 0.140
PROB_CLIP = (0.001, 0.999)

# STEP-0 reproduction targets: exact rerun of scripts/m12_events_evidence.py
# (seasons 2019-2022) on this pin set, cross-checked against the published
# #555 table in docs/research/m12-events.md (rounded there to 5dp).
PUBLISHED_555_TOV: dict[str, dict[str, Any]] = {
    "2021": {
        "n_scored": 2292,
        "paired_delta_mae": -0.0003952851934200495,
        "paired_week_ci95": [-0.000830850670385619, 6.36436727810268e-05],
        "mae_candidate": 0.028899505710021485,
        "mae_control": 0.029294790903441534,
        "logloss_candidate": 0.4040914146962951,
        "logloss_control": 0.4042180237701223,
    },
    "2022": {
        "n_scored": 2276,
        "paired_delta_mae": -0.0006979325288941109,
        "paired_week_ci95": [-0.0010259435420469241, -0.000349769956754772],
        "mae_candidate": 0.029923023984963135,
        "mae_control": 0.030620956513857246,
        "logloss_candidate": 0.4083449750183471,
        "logloss_control": 0.4085707727214226,
    },
}
# Pilot turnover-event minus box-TOV audit targets from the same STEP-0 run
# (docs/research/m12-events.md reconciliation prose agrees for 2021/2022).
PUBLISHED_PILOT_TOV_AUDIT: dict[str, dict[str, int]] = {
    "2021": {"team_games": 2438, "mismatched_team_games": 0, "sum_difference": 0},
    "2022": {"team_games": 2416, "mismatched_team_games": 3, "sum_difference": -3},
}

# --- feature definitions (fixed columns; information ladder in the docstring) --

BINARY_FEATURES: frozenset[str] = frozenset(
    {"is_home", "b2b_team", "b2b_opp", "has_team_prior", "has_opp_prior"}
)

BASE_FEATURES: tuple[str, ...] = (
    "is_home",
    "rest_days_team",
    "rest_days_opp",
    "rest_diff",
    "b2b_team",
    "b2b_opp",
    "season_week_index",
    "league_logit",
    "league_prior_season_logit_diff",
    "off_logit_diff_exp",
    "off_logit_diff_last10",
    "off_logit_diff_last5",
    "off_logit_diff_std",
    "def_logit_diff_exp",
    "def_logit_diff_last10",
    "def_logit_diff_std",
    "off_rate_last10_shrunk",
    "def_rate_last10_shrunk",
    "log1p_team_den_exp",
    "log1p_opp_den_exp",
    "log1p_team_den_last10",
    "log1p_opp_den_last10",
    "team_prior_games_season",
    "opp_prior_games_season",
    "has_team_prior",
    "has_opp_prior",
    "opp_stl_rate_last10",
    "opp_live_allowed_last10",
    "team_live_share_last10",
    "team_pace_last10",
    "opp_pace_last10",
)

ROLE_FEATURES: tuple[str, ...] = (
    "role_min_hhi_team",
    "role_top1_min_share_team",
    "role_top3_min_share_team",
    "role_touch_hhi_team",
    "role_top1_touch_share_team",
    "role_top3_touch_share_team",
    "role_ast_hhi_team",
    "role_tov_hhi_team",
    "role_eff_n_team",
    "role_n_players_team",
    "bh_tov_per_touch_team",
    "bh_touch_top3_team",
    "role_min_hhi_opp",
    "role_touch_hhi_opp",
    "role_top1_touch_share_opp",
    "new_min_share_team",
    "new_min_share_opp",
)

CONTROL_ARMS: tuple[str, ...] = (
    "ctrl_league",
    "ctrl_555_control",
    "ctrl_555_candidate",
    "ctrl_trailing_last10",
)

# --- small numeric helpers ------------------------------------------------------


def logit(p: float) -> float:
    p = min(max(float(p), 1e-9), 1.0 - 1e-9)
    return math.log(p / (1.0 - p))


def sigmoid(x: float) -> float:
    if x >= 0:
        return 1.0 / (1.0 + math.exp(-x))
    e = math.exp(x)
    return e / (1.0 + e)


def clip_prob(p: float) -> float:
    return min(max(float(p), PROB_CLIP[0]), PROB_CLIP[1])


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def library_availability() -> dict[str, dict[str, Any]]:
    """Import probe for every optional learner stack (no downloads, ever)."""
    import importlib

    modules = (
        "numpy",
        "scipy",
        "sklearn",
        "lightgbm",
        "xgboost",
        "catboost",
        "pygam",
        "torch",
        "tabpfn",
        "pymc",
        "statsmodels",
        "duckdb",
    )
    out: dict[str, dict[str, Any]] = {}
    for name in modules:
        try:
            mod = importlib.import_module(name)
            out[name] = {
                "status": "available",
                "version": str(getattr(mod, "__version__", "unknown")),
            }
        except Exception as exc:  # recorded, never hidden
            out[name] = {
                "status": "missing",
                "version": None,
                "error": f"{type(exc).__name__}: {exc}"[:300],
            }
    return out


FAMILY_LIBRARY: dict[str, str] = {
    "logistic": "scipy",
    "gam_splines": "sklearn",
    "hier_bayes": "scipy",
    "lightgbm": "lightgbm",
    "xgboost": "xgboost",
    "catboost": "catboost",
    "mlp": "sklearn",
}
ALL_FAMILIES: tuple[str, ...] = tuple(FAMILY_LIBRARY)
ROLE_ABLATION_FAMILIES: tuple[str, ...] = ("logistic", "gam_splines", "lightgbm", "mlp")

CONFIG_GRIDS: dict[str, tuple[tuple[str, dict[str, Any]], ...]] = {
    "logistic": (
        ("lam1", {"lam": 1.0}),
        ("lam10", {"lam": 10.0}),
        ("lam100", {"lam": 100.0}),
        ("lam1000", {"lam": 1000.0}),
    ),
    "gam_splines": (
        ("k4_lam10", {"n_knots": 4, "lam": 10.0}),
        ("k4_lam100", {"n_knots": 4, "lam": 100.0}),
        ("k4_lam1000", {"n_knots": 4, "lam": 1000.0}),
        ("k5_lam10", {"n_knots": 5, "lam": 10.0}),
        ("k5_lam100", {"n_knots": 5, "lam": 100.0}),
        ("k5_lam1000", {"n_knots": 5, "lam": 1000.0}),
    ),
    "hier_bayes": (
        ("eb_mom", {"eb": True}),
        ("sd020_020", {"sd_off": 0.20, "sd_def": 0.20}),
        ("sd035_035", {"sd_off": 0.35, "sd_def": 0.35}),
        ("sd050_050", {"sd_off": 0.50, "sd_def": 0.50}),
        ("sd035_015", {"sd_off": 0.35, "sd_def": 0.15}),
        ("sd015_035", {"sd_off": 0.15, "sd_def": 0.35}),
    ),
    "lightgbm": (
        (
            "lgb_a",
            {
                "n_estimators": 300,
                "learning_rate": 0.05,
                "num_leaves": 15,
                "min_child_samples": 40,
                "reg_lambda": 1.0,
            },
        ),
        (
            "lgb_b",
            {
                "n_estimators": 300,
                "learning_rate": 0.05,
                "num_leaves": 7,
                "min_child_samples": 60,
                "reg_lambda": 5.0,
            },
        ),
        (
            "lgb_c",
            {
                "n_estimators": 200,
                "learning_rate": 0.10,
                "num_leaves": 15,
                "min_child_samples": 40,
                "reg_lambda": 1.0,
            },
        ),
        (
            "lgb_d",
            {
                "n_estimators": 500,
                "learning_rate": 0.03,
                "num_leaves": 15,
                "min_child_samples": 40,
                "reg_lambda": 1.0,
            },
        ),
        (
            "lgb_e",
            {
                "n_estimators": 300,
                "learning_rate": 0.05,
                "num_leaves": 31,
                "min_child_samples": 30,
                "reg_lambda": 1.0,
            },
        ),
        (
            "lgb_f",
            {
                "n_estimators": 150,
                "learning_rate": 0.05,
                "num_leaves": 7,
                "min_child_samples": 100,
                "reg_lambda": 10.0,
            },
        ),
    ),
    "xgboost": (
        ("xgb_a", {"n_estimators": 300, "learning_rate": 0.05, "max_depth": 2, "reg_lambda": 1.0}),
        ("xgb_b", {"n_estimators": 300, "learning_rate": 0.05, "max_depth": 3, "reg_lambda": 1.0}),
        ("xgb_c", {"n_estimators": 200, "learning_rate": 0.10, "max_depth": 2, "reg_lambda": 1.0}),
        ("xgb_d", {"n_estimators": 500, "learning_rate": 0.03, "max_depth": 2, "reg_lambda": 5.0}),
        ("xgb_e", {"n_estimators": 300, "learning_rate": 0.05, "max_depth": 4, "reg_lambda": 1.0}),
        ("xgb_f", {"n_estimators": 150, "learning_rate": 0.05, "max_depth": 2, "reg_lambda": 10.0}),
    ),
    "catboost": (
        ("cat_a", {"iterations": 400, "depth": 4, "learning_rate": 0.05, "l2_leaf_reg": 3.0}),
        ("cat_b", {"iterations": 400, "depth": 6, "learning_rate": 0.05, "l2_leaf_reg": 3.0}),
        ("cat_c", {"iterations": 300, "depth": 4, "learning_rate": 0.08, "l2_leaf_reg": 3.0}),
        ("cat_d", {"iterations": 700, "depth": 4, "learning_rate": 0.03, "l2_leaf_reg": 3.0}),
        ("cat_e", {"iterations": 400, "depth": 4, "learning_rate": 0.05, "l2_leaf_reg": 10.0}),
        ("cat_f", {"iterations": 200, "depth": 6, "learning_rate": 0.05, "l2_leaf_reg": 10.0}),
    ),
    "mlp": (
        ("mlp_32_a01", {"hidden": (32,), "alpha": 0.1, "max_iter": 200}),
        ("mlp_32_a1", {"hidden": (32,), "alpha": 1.0, "max_iter": 200}),
        ("mlp_64_a01", {"hidden": (64,), "alpha": 0.1, "max_iter": 200}),
        ("mlp_64_a1", {"hidden": (64,), "alpha": 1.0, "max_iter": 200}),
        ("mlp_32x16_a01", {"hidden": (32, 16), "alpha": 0.1, "max_iter": 200}),
        ("mlp_32x16_a1", {"hidden": (32, 16), "alpha": 1.0, "max_iter": 200}),
    ),
}


# --- rows -------------------------------------------------------------------------


@dataclass(frozen=True)
class TurnoverRow:
    """One regular-season team-game on canonical (#552) keys."""

    game_id: str
    team_id: str
    opp_team_id: str
    season: int
    day: date
    tier: str
    admitted: bool
    pilot_present: bool
    is_home: bool
    events: int | None
    trials: int | None
    pilot_tov_live: int | None = None
    pilot_tov_dead: int | None = None
    pilot_tov_other: int | None = None
    pilot_tov_team_only: int | None = None
    minutes: float | None = None
    points: int | None = None
    fgm: int | None = None
    fga: int | None = None
    fg3m: int | None = None
    fg3a: int | None = None
    ftm: int | None = None
    fta: int | None = None
    poss_reported: int | None = None
    features: dict[str, float] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.game_id or not self.team_id or self.team_id == self.opp_team_id:
            raise ValueError("TurnoverRow needs a game and two distinct teams")
        if self.admitted:
            if self.events is None or self.trials is None or self.trials <= 0:
                raise ValueError(f"{self.game_id}/{self.team_id}: admitted row lacks label")
            if not (0 <= self.events <= self.trials):
                raise ValueError(f"{self.game_id}/{self.team_id}: label outside [0, trials]")
        for value in self.features.values():
            if math.isinf(value):
                raise ValueError(f"{self.game_id}: infinite feature value")

    @property
    def key(self) -> tuple[str, str]:
        return (self.game_id, self.team_id)

    @property
    def week_ord(self) -> int:
        return monday_ord(self.day)

    @property
    def rate(self) -> float | None:
        if self.events is None or self.trials is None or self.trials <= 0:
            return None
        return self.events / self.trials


def _eligible(rows: Sequence[TurnoverRow]) -> list[TurnoverRow]:
    return [r for r in rows if r.admitted and r.events is not None and r.trials is not None]


# --- feature construction -----------------------------------------------------------

# player_id -> (minutes, touches, assists, turnovers, steals) in one team-game
PlayerGame = dict[str, tuple[float, float, float, float, float]]


@dataclass
class _Hist:
    day: date
    season: int
    ev: int
    tr: int
    def_ev: int | None
    def_tr: int | None
    live_allowed: int | None
    opp_trials: int | None
    stl: float | None
    poss: int


def _shrunk(ev: int, tr: int, prior: float, pseudo: float) -> float:
    return (ev + pseudo * prior) / (tr + pseudo)


def _role_features(
    window: Sequence[PlayerGame], roster_prev: set[str] | None, prefix: str
) -> dict[str, float]:
    """Aggregates over a trailing window of per-game player dicts."""
    agg: dict[str, list[float]] = defaultdict(lambda: [0.0, 0.0, 0.0, 0.0])
    for game in window:
        for pid, (mins, touch, ast, tov, _stl) in game.items():
            cell = agg[pid]
            cell[0] += mins
            cell[1] += touch
            cell[2] += ast
            cell[3] += tov
    out: dict[str, float] = {}

    def shares(idx: int) -> list[float]:
        total = sum(v[idx] for v in agg.values())
        if total <= 0:
            return []
        return sorted((v[idx] / total for v in agg.values()), reverse=True)

    def hhi(vals: list[float]) -> float:
        return float(sum(v * v for v in vals)) if vals else math.nan

    min_shares = shares(0)
    touch_shares = shares(1)
    ast_shares = shares(2)
    tov_shares = shares(3)
    total_min = sum(v[0] for v in agg.values())
    out[f"role_min_hhi_{prefix}"] = hhi(min_shares)
    out[f"role_top1_min_share_{prefix}"] = min_shares[0] if min_shares else math.nan
    out[f"role_top3_min_share_{prefix}"] = float(sum(min_shares[:3])) if min_shares else math.nan
    out[f"role_touch_hhi_{prefix}"] = hhi(touch_shares)
    out[f"role_top1_touch_share_{prefix}"] = touch_shares[0] if touch_shares else math.nan
    out[f"role_top3_touch_share_{prefix}"] = (
        float(sum(touch_shares[:3])) if touch_shares else math.nan
    )
    out[f"role_ast_hhi_{prefix}"] = hhi(ast_shares)
    out[f"role_tov_hhi_{prefix}"] = hhi(tov_shares)
    mh = hhi(min_shares)
    out[f"role_eff_n_{prefix}"] = (1.0 / mh) if mh and mh > 0 else math.nan
    out[f"role_n_players_{prefix}"] = float(sum(1 for v in agg.values() if v[0] > 0))
    # Ballhandling: top-3 touch players' own turnover rate within the window.
    if agg:
        top3 = sorted(agg.values(), key=lambda v: -v[1])[:3]
        touch_top3 = sum(v[1] for v in top3)
        tov_top3 = sum(v[3] for v in top3)
        out[f"bh_tov_per_touch_{prefix}"] = tov_top3 / touch_top3 if touch_top3 > 0 else math.nan
        total_touch = sum(v[1] for v in agg.values())
        out[f"bh_touch_top3_{prefix}"] = touch_top3 / total_touch if total_touch > 0 else math.nan
    else:
        out[f"bh_tov_per_touch_{prefix}"] = math.nan
        out[f"bh_touch_top3_{prefix}"] = math.nan
    if roster_prev is not None and total_min > 0:
        new_min = sum(v[0] for pid, v in agg.items() if pid not in roster_prev)
        out[f"new_min_share_{prefix}"] = new_min / total_min
    else:
        out[f"new_min_share_{prefix}"] = math.nan
    return out


def build_features(
    rows: Sequence[TurnoverRow],
    player_games: Mapping[tuple[str, str], PlayerGame],
    rosters: Mapping[tuple[int, str], frozenset[str]],
) -> list[TurnoverRow]:
    """Walk-forward trailing features; a date's batch sees only earlier dates.

    Returns new rows (inputs are frozen) with ``features`` populated for
    every name in ``BASE_FEATURES`` and ``ROLE_FEATURES``.  Mutating any
    label on or after a game's date cannot change that game's features
    (whole-date batches, as in #555).
    """
    pair = {r.key: r for r in rows}
    by_date: dict[date, list[TurnoverRow]] = defaultdict(list)
    for r in rows:
        opp = pair.get((r.game_id, r.opp_team_id))
        if opp is not None and opp.opp_team_id == r.team_id:
            by_date[r.day].append(r)
    # season week index (rank of Monday week within the season)
    week_rank: dict[tuple[int, int], int] = {}
    by_season_weeks: dict[int, set[int]] = defaultdict(set)
    for r in rows:
        by_season_weeks[r.season].add(r.week_ord)
    for season, weeks in by_season_weeks.items():
        for i, w in enumerate(sorted(weeks)):
            week_rank[(season, w)] = i

    hist: dict[str, list[_Hist]] = defaultdict(list)
    last_day: dict[str, date] = {}
    season_count: dict[tuple[int, str], int] = defaultdict(int)
    season_agg: dict[int, list[int]] = defaultdict(lambda: [0, 0])
    league_ev = 0
    league_tr = 0
    window: dict[str, list[PlayerGame]] = defaultdict(list)
    trainable: list[TurnoverRow] = []

    def trailing(team: str, season: int) -> dict[str, Any]:
        league = (league_ev / league_tr) if league_tr > 0 else PRIOR_TOV_RATE

        def agg(entries: Sequence[_Hist], kind: str) -> tuple[int, int]:
            ev = 0
            tr = 0
            for h in entries:
                if kind == "off":
                    ev += h.ev
                    tr += h.tr
                elif h.def_ev is not None and h.def_tr is not None:
                    ev += h.def_ev
                    tr += h.def_tr
            return ev, tr

        h_team = hist.get(team, [])
        last10 = h_team[-10:]
        last5 = h_team[-5:]
        std = [h for h in h_team if h.season == season]
        off_exp = agg(h_team, "off")
        off_10 = agg(last10, "off")
        off_5 = agg(last5, "off")
        off_std = agg(std, "off")
        return {
            "league": league,
            "off_exp": off_exp,
            "off_10": off_10,
            "off_5": off_5,
            "off_std": off_std,
            "n_exp": len(h_team),
            "n_std": len(std),
            "last10": last10,
        }

    def defense(team: str, season: int) -> dict[str, Any]:
        league = (league_ev / league_tr) if league_tr > 0 else PRIOR_TOV_RATE

        def agg(entries: Sequence[_Hist]) -> tuple[int, int]:
            ev = 0
            tr = 0
            for h in entries:
                if h.def_ev is not None and h.def_tr is not None:
                    ev += h.def_ev
                    tr += h.def_tr
            return ev, tr

        h_team = hist.get(team, [])
        return {
            "league": league,
            "exp": agg(h_team),
            "last10": agg(h_team[-10:]),
            "std": agg([h for h in h_team if h.season == season]),
        }

    for day in sorted(by_date):
        batch = by_date[day]
        league = (league_ev / league_tr) if league_tr > 0 else PRIOR_TOV_RATE
        league_logit = logit(league)
        for row in batch:
            opp = pair[(row.game_id, row.opp_team_id)]
            t_off = trailing(row.team_id, row.season)
            o_def = defense(row.opp_team_id, row.season)
            o_off = trailing(row.opp_team_id, row.season)
            t_def = defense(row.team_id, row.season)
            feats: dict[str, float] = {}
            feats["is_home"] = 1.0 if row.is_home else 0.0
            rest_t = (day - last_day[row.team_id]).days if row.team_id in last_day else math.nan
            rest_o = (
                (day - last_day[row.opp_team_id]).days if row.opp_team_id in last_day else math.nan
            )
            feats["rest_days_team"] = rest_t
            feats["rest_days_opp"] = rest_o
            feats["rest_diff"] = (
                rest_t - rest_o if not (math.isnan(rest_t) or math.isnan(rest_o)) else math.nan
            )
            feats["b2b_team"] = 1.0 if rest_t == 1 else 0.0
            feats["b2b_opp"] = 1.0 if rest_o == 1 else 0.0
            feats["season_week_index"] = float(week_rank.get((row.season, row.week_ord), 0))
            feats["league_logit"] = league_logit
            prev_agg = season_agg.get(row.season - 1)
            if prev_agg and prev_agg[1] > 0:
                feats["league_prior_season_logit_diff"] = (
                    logit(prev_agg[0] / prev_agg[1]) - league_logit
                )
            else:
                feats["league_prior_season_logit_diff"] = math.nan

            def diff(pair_ev_tr: tuple[int, int]) -> float:
                ev, tr = pair_ev_tr
                rate = _shrunk(ev, tr, league, 250.0) if tr > 0 else league
                return logit(rate) - league_logit

            feats["off_logit_diff_exp"] = diff(t_off["off_exp"])
            feats["off_logit_diff_last10"] = diff(t_off["off_10"])
            feats["off_logit_diff_last5"] = diff(t_off["off_5"])
            feats["off_logit_diff_std"] = diff(t_off["off_std"])
            feats["def_logit_diff_exp"] = diff(o_def["exp"])
            feats["def_logit_diff_last10"] = diff(o_def["last10"])
            feats["def_logit_diff_std"] = diff(o_def["std"])
            feats["off_rate_last10_shrunk"] = (
                _shrunk(t_off["off_10"][0], t_off["off_10"][1], league, 250.0)
                if t_off["off_10"][1] > 0
                else league
            )
            feats["def_rate_last10_shrunk"] = (
                _shrunk(o_def["last10"][0], o_def["last10"][1], league, 250.0)
                if o_def["last10"][1] > 0
                else league
            )
            feats["log1p_team_den_exp"] = math.log1p(t_off["off_exp"][1])
            feats["log1p_opp_den_exp"] = math.log1p(o_def["exp"][1])
            feats["log1p_team_den_last10"] = math.log1p(t_off["off_10"][1])
            feats["log1p_opp_den_last10"] = math.log1p(o_def["last10"][1])
            feats["team_prior_games_season"] = float(t_off["n_std"])
            feats["opp_prior_games_season"] = float(o_off["n_std"])
            feats["has_team_prior"] = 1.0 if t_off["n_exp"] > 0 else 0.0
            feats["has_opp_prior"] = 1.0 if o_off["n_exp"] > 0 else 0.0
            # Opponent pressure + own live-ball exposure (admitted history).
            opp_last10: list[_Hist] = hist.get(row.opp_team_id, [])[-10:]
            stl_ev = sum(h.stl or 0.0 for h in opp_last10)
            stl_tr = sum(h.poss for h in opp_last10)
            feats["opp_stl_rate_last10"] = (stl_ev / stl_tr) if stl_tr > 0 else math.nan
            live_ev = sum(h.live_allowed or 0 for h in opp_last10 if h.live_allowed is not None)
            live_tr = sum(h.opp_trials or 0 for h in opp_last10 if h.live_allowed is not None)
            feats["opp_live_allowed_last10"] = (live_ev / live_tr) if live_tr > 0 else math.nan
            own_last10: list[_Hist] = hist.get(row.team_id, [])[-10:]
            # Own live share is patched in a second strictly-earlier pass
            # (_patch_team_live_share) from the team's own pilot live counts.
            feats["team_live_share_last10"] = math.nan
            pace_t = float(np.mean([h.poss for h in own_last10])) if own_last10 else math.nan
            pace_o = float(np.mean([h.poss for h in opp_last10])) if opp_last10 else math.nan
            feats["team_pace_last10"] = pace_t
            feats["opp_pace_last10"] = pace_o
            _ = (t_def, opp)
            # Player-role block (trailing last-10 team games, all paired games).
            roster_prev_t = rosters.get((row.season - 1, row.team_id))
            roster_prev_o = rosters.get((row.season - 1, row.opp_team_id))
            feats.update(
                _role_features(
                    window.get(row.team_id, [])[-10:],
                    set(roster_prev_t) if roster_prev_t is not None else None,
                    "team",
                )
            )
            opp_roles = _role_features(
                window.get(row.opp_team_id, [])[-10:],
                set(roster_prev_o) if roster_prev_o is not None else None,
                "opp",
            )
            for name in (
                "role_min_hhi_opp",
                "role_touch_hhi_opp",
                "role_top1_touch_share_opp",
                "new_min_share_opp",
            ):
                feats[name] = opp_roles[name]
            trainable.append(replace(row, features=feats))
        # Whole-date batch appended only after every forecast for the date.
        seen_games: set[tuple[str, str]] = set()
        for row in batch:
            last_day[row.team_id] = day
            key = (row.game_id, row.team_id)
            if key not in seen_games:
                seen_games.add(key)
                window[row.team_id].append(player_games.get(key, {}))
            if not row.admitted or row.events is None or row.trials is None:
                continue
            opp_row = pair[(row.game_id, row.opp_team_id)]
            pg = player_games.get(key, {})
            stl_sum = float(sum(v[4] for v in pg.values())) if pg else None
            hist[row.team_id].append(
                _Hist(
                    day=row.day,
                    season=row.season,
                    ev=row.events,
                    tr=row.trials,
                    def_ev=opp_row.events,
                    def_tr=opp_row.trials,
                    live_allowed=opp_row.pilot_tov_live,
                    opp_trials=opp_row.trials,
                    stl=stl_sum,
                    poss=row.trials,
                )
            )
            season_count[(row.season, row.team_id)] += 1
            agg = season_agg[row.season]
            agg[0] += row.events
            agg[1] += row.trials
            league_ev += row.events
            league_tr += row.trials
    trainable.sort(key=lambda r: (r.day, r.game_id, r.team_id))
    return trainable


# --- learner plumbing -----------------------------------------------------------------


def _matrix(rows: Sequence[TurnoverRow], names: Sequence[str]) -> FloatArray:
    if not rows:
        return np.empty((0, len(names)), dtype=np.float64)
    return np.array([[r.features.get(n, math.nan) for n in names] for r in rows], dtype=np.float64)


def _labels(rows: Sequence[TurnoverRow]) -> tuple[IntArray, IntArray]:
    ev = np.array([r.events or 0 for r in rows], dtype=np.int64)
    tr = np.array([r.trials or 0 for r in rows], dtype=np.int64)
    return ev, tr


def _standardizer_fit(x: FloatArray) -> tuple[FloatArray, FloatArray, FloatArray]:
    median = np.zeros(x.shape[1])
    for j in range(x.shape[1]):
        col = x[:, j]
        finite = col[np.isfinite(col)]
        median[j] = float(np.median(finite)) if finite.size else 0.0
    filled = np.where(np.isfinite(x), x, median[None, :])
    mean = filled.mean(axis=0)
    std = filled.std(axis=0)
    std = np.where(std > 1e-12, std, 1.0)
    return median, mean, std


def _standardizer_apply(
    x: FloatArray, stats: tuple[FloatArray, FloatArray, FloatArray]
) -> FloatArray:
    median, mean, std = stats
    filled = np.where(np.isfinite(x), x, median[None, :])
    return (filled - mean[None, :]) / std[None, :]


def _fit_binomial_logistic(
    xs: FloatArray, ev: IntArray, tr: IntArray, penalty: FloatArray
) -> FloatArray:
    """Penalized binomial logistic by L-BFGS; column 0 is the intercept."""
    from scipy.optimize import minimize  # type: ignore[import-untyped]

    n, d = xs.shape
    if n == 0 or d == 0:
        raise ValueError("empty logistic design")

    def fun(beta: FloatArray) -> tuple[float, FloatArray]:
        eta = xs @ beta
        # nll = sum(tr*log(1+exp(eta)) - ev*eta) + 0.5*beta' diag(penalty) beta
        nll = float(np.sum(tr * np.logaddexp(0.0, eta) - ev * eta))
        nll += 0.5 * float(np.sum(penalty * beta * beta))
        p = 1.0 / (1.0 + np.exp(-np.clip(eta, -35.0, 35.0)))
        grad = xs.T @ (tr * p - ev) + penalty * beta
        return nll, grad

    beta0 = np.zeros(d)
    base_rate = float(ev.sum()) / float(tr.sum()) if tr.sum() > 0 else PRIOR_TOV_RATE
    beta0[0] = logit(clip_prob(base_rate))
    res = minimize(fun, beta0, jac=True, method="L-BFGS-B", options={"maxiter": 250, "ftol": 1e-10})
    if not np.all(np.isfinite(res.x)):
        raise ValueError("binomial logistic returned non-finite coefficients")
    return np.asarray(res.x, dtype=np.float64)


def _predict_logistic(xs: FloatArray, beta: FloatArray) -> FloatArray:
    eta = xs @ beta
    p = 1.0 / (1.0 + np.exp(-np.clip(eta, -35.0, 35.0)))
    return np.clip(p, PROB_CLIP[0], PROB_CLIP[1])


def _fit_predict_logistic(
    train: Sequence[TurnoverRow],
    test: Sequence[TurnoverRow],
    names: Sequence[str],
    lam: float,
) -> list[float]:
    x_tr = _matrix(train, names)
    x_te = _matrix(test, names)
    stats = _standardizer_fit(x_tr)
    xs_tr = np.column_stack([np.ones(len(train)), _standardizer_apply(x_tr, stats)])
    xs_te = np.column_stack([np.ones(len(test)), _standardizer_apply(x_te, stats)])
    ev, tr = _labels(train)
    penalty = np.full(xs_tr.shape[1], float(lam))
    penalty[0] = 0.0
    beta = _fit_binomial_logistic(xs_tr, ev, tr, penalty)
    return [float(v) for v in _predict_logistic(xs_te, beta)]


def _fit_predict_gam(
    train: Sequence[TurnoverRow],
    test: Sequence[TurnoverRow],
    names: Sequence[str],
    n_knots: int,
    lam: float,
) -> list[float]:
    """Additive penalized splines (GAM-equivalent; pygam not importable)."""
    from sklearn.preprocessing import SplineTransformer  # type: ignore[import-untyped]

    cont = [n for n in names if n not in BINARY_FEATURES]
    binary = [n for n in names if n in BINARY_FEATURES]
    x_tr_c = _matrix(train, cont)
    x_te_c = _matrix(test, cont)
    median_c = np.zeros(len(cont))
    for j in range(len(cont)):
        col = x_tr_c[:, j]
        finite = col[np.isfinite(col)]
        median_c[j] = float(np.median(finite)) if finite.size else 0.0
    tr_c = np.where(np.isfinite(x_tr_c), x_tr_c, median_c[None, :])
    te_c = np.where(np.isfinite(x_te_c), x_te_c, median_c[None, :])
    spline = SplineTransformer(
        n_knots=int(n_knots), degree=3, extrapolation="linear", include_bias=False
    )
    spl_tr = np.asarray(spline.fit_transform(tr_c), dtype=np.float64)
    spl_te = np.asarray(spline.transform(te_c), dtype=np.float64)
    parts_tr = [spl_tr]
    parts_te = [spl_te]
    if binary:
        parts_tr.append(_matrix(train, binary))
        parts_te.append(_matrix(test, binary))
    x_tr = np.column_stack(parts_tr)
    x_te = np.column_stack(parts_te)
    stats = _standardizer_fit(x_tr)
    xs_tr = np.column_stack([np.ones(len(train)), _standardizer_apply(x_tr, stats)])
    xs_te = np.column_stack([np.ones(len(test)), _standardizer_apply(x_te, stats)])
    ev, tr = _labels(train)
    penalty = np.full(xs_tr.shape[1], float(lam))
    penalty[0] = 0.0
    beta = _fit_binomial_logistic(xs_tr, ev, tr, penalty)
    return [float(v) for v in _predict_logistic(xs_te, beta)]


def _hb_design(rows: Sequence[TurnoverRow], teams: Sequence[str]) -> FloatArray:
    index = {t: i for i, t in enumerate(teams)}
    n_teams = len(teams)
    x = np.zeros((len(rows), 2 + 2 * n_teams))
    x[:, 0] = 1.0
    for i, r in enumerate(rows):
        x[i, 1] = 1.0 if r.is_home else 0.0
        if r.team_id in index:
            x[i, 2 + index[r.team_id]] = 1.0
        if r.opp_team_id in index:
            x[i, 2 + n_teams + index[r.opp_team_id]] = 1.0
    return x


def _eb_sd(train: Sequence[TurnoverRow], kind: str) -> float:
    """Method-of-moments SD of team (offence) or opponent (defence) logits."""
    agg: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for r in train:
        if r.events is None or r.trials is None:
            continue
        if kind == "off":
            agg[r.team_id][0] += r.events
            agg[r.team_id][1] += r.trials
        else:
            agg[r.team_id][0] += r.events
            agg[r.team_id][1] += r.trials
    logits: list[float] = []
    samp_var: list[float] = []
    for ev, tr in agg.values():
        if ev > 0 and tr - ev > 0 and tr >= 200:
            logits.append(logit(ev / tr))
            samp_var.append(1.0 / ev + 1.0 / (tr - ev))
    if len(logits) < 5:
        return 0.35
    var_obs = float(np.var(np.array(logits), ddof=1))
    var_true = max(var_obs - float(np.mean(samp_var)), 0.0025)
    return float(min(max(math.sqrt(var_true), 0.05), 0.80))


def _fit_predict_hb(
    train: Sequence[TurnoverRow],
    test: Sequence[TurnoverRow],
    config: Mapping[str, Any],
) -> list[float]:
    """MAP partial pooling with Laplace predictive adjustment (labelled)."""
    teams = sorted({r.team_id for r in train} | {r.opp_team_id for r in train})
    if config.get("eb"):
        sd_off = _eb_sd(train, "off")
        sd_def = _def_eb_sd(train)
    else:
        sd_off = float(config["sd_off"])
        sd_def = float(config["sd_def"])
    n_teams = len(teams)
    x_tr = _hb_design(train, teams)
    x_te = _hb_design(test, teams)
    ev, tr = _labels(train)
    penalty = np.zeros(x_tr.shape[1])
    penalty[1] = 100.0
    penalty[2 : 2 + n_teams] = 1.0 / (sd_off * sd_off)
    penalty[2 + n_teams :] = 1.0 / (sd_def * sd_def)
    beta = _fit_binomial_logistic(x_tr, ev, tr, penalty)
    eta_te = x_te @ beta
    # Laplace predictive variance from the exact Hessian at the MAP.
    eta_tr = x_tr @ beta
    p_tr = 1.0 / (1.0 + np.exp(-np.clip(eta_tr, -35.0, 35.0)))
    w = tr * p_tr * (1.0 - p_tr)
    hess = (x_tr * w[:, None]).T @ x_tr + np.diag(penalty)
    try:
        cov = np.linalg.inv(hess)
    except np.linalg.LinAlgError:
        cov = np.linalg.pinv(hess)
    var_te = np.einsum("ij,jk,ik->i", x_te, cov, x_te)
    var_te = np.clip(var_te, 0.0, 4.0)
    adj_eta = eta_te / np.sqrt(1.0 + (math.pi / 8.0) * var_te)
    p = 1.0 / (1.0 + np.exp(-np.clip(adj_eta, -35.0, 35.0)))
    return [float(v) for v in np.clip(p, PROB_CLIP[0], PROB_CLIP[1])]


def _def_eb_sd(train: Sequence[TurnoverRow]) -> float:
    """EB SD for defence effects from paired allowed-turnover aggregates."""
    return _def_eb_sd_pairs(train)


def _def_eb_sd_pairs(train: Sequence[TurnoverRow]) -> float:
    pair = {r.key: r for r in train}
    agg: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for r in train:
        opp = pair.get((r.game_id, r.opp_team_id))
        if opp is None or opp.events is None or opp.trials is None:
            continue
        agg[r.team_id][0] += opp.events
        agg[r.team_id][1] += opp.trials
    logits: list[float] = []
    samp_var: list[float] = []
    for ev, tr in agg.values():
        if ev > 0 and tr - ev > 0 and tr >= 200:
            logits.append(logit(ev / tr))
            samp_var.append(1.0 / ev + 1.0 / (tr - ev))
    if len(logits) < 5:
        return 0.35
    var_obs = float(np.var(np.array(logits), ddof=1))
    var_true = max(var_obs - float(np.mean(samp_var)), 0.0025)
    return float(min(max(math.sqrt(var_true), 0.05), 0.80))


def _logit_target(rows: Sequence[TurnoverRow]) -> FloatArray:
    rates = np.array([clip_prob(r.rate or PRIOR_TOV_RATE) for r in rows], dtype=np.float64)
    return np.log(rates / (1.0 - rates))


def _fit_predict_tree(
    family: str,
    config: Mapping[str, Any],
    train: Sequence[TurnoverRow],
    test: Sequence[TurnoverRow],
    names: Sequence[str],
    seed: int,
) -> list[float]:
    x_tr = _matrix(train, names)
    x_te = _matrix(test, names)
    median, _mean, _std = _standardizer_fit(x_tr)
    x_tr_f = np.where(np.isfinite(x_tr), x_tr, median[None, :])
    x_te_f = np.where(np.isfinite(x_te), x_te, median[None, :])
    z = _logit_target(train)
    _ev, tr = _labels(train)
    weights = tr.astype(np.float64)
    if family == "lightgbm":
        from lightgbm import LGBMRegressor

        model: Any = LGBMRegressor(
            **{k: config[k] for k in config}, random_state=int(seed), n_jobs=2, verbose=-1
        )
    elif family == "xgboost":
        from xgboost import XGBRegressor

        model = XGBRegressor(
            **{k: config[k] for k in config},
            random_state=int(seed),
            n_jobs=2,
            tree_method="hist",
        )
    elif family == "catboost":
        from catboost import CatBoostRegressor  # type: ignore[import-untyped]

        model = CatBoostRegressor(
            **{k: config[k] for k in config},
            random_seed=int(seed),
            thread_count=2,
            verbose=0,
            allow_writing_files=False,
        )
    else:
        raise ValueError(f"unknown tree family {family!r}")
    model.fit(x_tr_f, z, sample_weight=weights)
    pred_z = np.asarray(model.predict(x_te_f), dtype=np.float64)
    p = 1.0 / (1.0 + np.exp(-np.clip(pred_z, -35.0, 35.0)))
    return [float(v) for v in np.clip(p, PROB_CLIP[0], PROB_CLIP[1])]


def _fit_predict_mlp(
    config: Mapping[str, Any],
    train: Sequence[TurnoverRow],
    test: Sequence[TurnoverRow],
    names: Sequence[str],
    seeds: Sequence[int],
) -> list[float]:
    import warnings

    from sklearn.neural_network import MLPRegressor  # type: ignore[import-untyped]

    x_tr = _matrix(train, names)
    x_te = _matrix(test, names)
    stats = _standardizer_fit(x_tr)
    xs_tr = _standardizer_apply(x_tr, stats)
    xs_te = _standardizer_apply(x_te, stats)
    z = _logit_target(train)
    _ev, tr = _labels(train)
    weights = tr.astype(np.float64)
    hidden = tuple(int(h) for h in config["hidden"])
    zs: list[FloatArray] = []
    for seed in seeds:
        model = MLPRegressor(
            hidden_layer_sizes=hidden,
            alpha=float(config["alpha"]),
            activation="relu",
            solver="adam",
            learning_rate_init=0.001,
            max_iter=int(config["max_iter"]),
            early_stopping=False,
            random_state=int(seed),
        )
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            model.fit(xs_tr, z, sample_weight=weights)
        zs.append(np.asarray(model.predict(xs_te), dtype=np.float64))
    pred_z = np.mean(zs, axis=0)
    p = 1.0 / (1.0 + np.exp(-np.clip(pred_z, -35.0, 35.0)))
    return [float(v) for v in np.clip(p, PROB_CLIP[0], PROB_CLIP[1])]


def fit_predict_family(
    family: str,
    config: Mapping[str, Any],
    train: Sequence[TurnoverRow],
    test: Sequence[TurnoverRow],
    names: Sequence[str],
    *,
    seeds: Sequence[int] = (535,),
) -> list[float]:
    if len(train) < 50:
        raise ValueError(f"{family}: insufficient training rows {len(train)}")
    if family == "logistic":
        return _fit_predict_logistic(train, test, names, float(config["lam"]))
    if family == "gam_splines":
        return _fit_predict_gam(train, test, names, int(config["n_knots"]), float(config["lam"]))
    if family == "hier_bayes":
        return _fit_predict_hb(train, test, config)
    if family in ("lightgbm", "xgboost", "catboost"):
        return _fit_predict_tree(family, config, train, test, names, int(seeds[0]))
    if family == "mlp":
        return _fit_predict_mlp(config, train, test, names, seeds)
    raise ValueError(f"unknown family {family!r}")


# --- nested selection + weekly outer walk-forward --------------------------------


def _mae_logloss(rows: Sequence[TurnoverRow], preds: Sequence[float]) -> tuple[float, float]:
    errs: list[float] = []
    ll_num = 0.0
    ll_den = 0
    for r, p in zip(rows, preds, strict=True):
        rate = r.rate
        assert rate is not None and r.events is not None and r.trials is not None
        errs.append(abs(rate - p))
        pc = min(max(p, 1e-9), 1.0 - 1e-9)
        ll_num += -(r.events * math.log(pc) + (r.trials - r.events) * math.log(1.0 - pc))
        ll_den += r.trials
    mae = float(np.mean(errs)) if errs else math.nan
    logloss = ll_num / ll_den if ll_den else math.nan
    return mae, float(logloss)


def season_block_inner(
    rows: Sequence[TurnoverRow],
    family: str,
    names: Sequence[str],
    inner_seasons: Sequence[int],
    *,
    seed: int = 535,
) -> dict[str, Any]:
    """Expanding season-block inner validation; strictly earlier training."""
    eligible = _eligible(rows)
    by_season: dict[int, list[TurnoverRow]] = defaultdict(list)
    for r in eligible:
        by_season[r.season].append(r)
    scores: dict[str, Any] = {}
    failures: list[dict[str, Any]] = []
    n_fit_attempts = 0
    preds_by_config: dict[str, dict[tuple[str, str], float]] = {}
    for cfg_name, cfg in CONFIG_GRIDS[family]:
        pooled_rows: list[TurnoverRow] = []
        pooled_preds: list[float] = []
        per_season: dict[str, Any] = {}
        status = "ok"
        for season in inner_seasons:
            test = by_season.get(season, [])
            train = [r for r in eligible if r.season < season]
            if test and train and max(r.day for r in train) >= min(r.day for r in test):
                raise ValueError(f"{family} inner leak: train overlaps inner season {season}")
            if not test or len(train) < 200:
                per_season[str(season)] = {"status": "insufficient", "n": len(test)}
                continue
            n_fit_attempts += 1
            try:
                preds = fit_predict_family(family, cfg, train, test, names, seeds=(seed,))
            except Exception as exc:
                status = "failed"
                failures.append(
                    {
                        "family": family,
                        "config": cfg_name,
                        "inner_season": season,
                        "error": f"{type(exc).__name__}: {exc}"[:400],
                    }
                )
                per_season[str(season)] = {"status": "failed", "n": len(test)}
                continue
            mae_s, ll_s = _mae_logloss(test, preds)
            per_season[str(season)] = {
                "status": "ok",
                "n": len(test),
                "mae": mae_s,
                "logloss": ll_s,
            }
            pooled_rows.extend(test)
            pooled_preds.extend(preds)
        if pooled_rows and status == "ok":
            mae, ll = _mae_logloss(pooled_rows, pooled_preds)
            scores[cfg_name] = {
                "status": "ok",
                "mae": mae,
                "logloss": ll,
                "n": len(pooled_rows),
                "per_season": per_season,
            }
            preds_by_config[cfg_name] = {
                r.key: p for r, p in zip(pooled_rows, pooled_preds, strict=True)
            }
        else:
            scores[cfg_name] = {
                "status": status if pooled_rows == [] else "partial_failure",
                "mae": None,
                "logloss": None,
                "n": len(pooled_rows),
                "per_season": per_season,
            }
    ok = {k: v for k, v in scores.items() if v.get("status") == "ok" and v.get("mae") is not None}
    if not ok:
        return {
            "family": family,
            "inner_seasons": list(inner_seasons),
            "selected_config": None,
            "scores": scores,
            "failures": failures,
            "selected_preds": {},
            "status": "infeasible_no_valid_config",
            "n_fit_attempts": int(n_fit_attempts),
        }
    selected = min(ok, key=lambda k: (float(ok[k]["mae"]), k))
    return {
        "family": family,
        "inner_seasons": list(inner_seasons),
        "selected_config": selected,
        "selected_config_params": dict(CONFIG_GRIDS[family])[selected],
        "scores": scores,
        "failures": failures,
        "selected_preds": preds_by_config.get(selected, {}),
        "status": "ok",
        "n_fit_attempts": int(n_fit_attempts),
    }


TrainTransform = Callable[
    [list[TurnoverRow], list[TurnoverRow], int], tuple[list[TurnoverRow], list[TurnoverRow]]
]


def weekly_walk_forward(
    rows: Sequence[TurnoverRow],
    family: str,
    config: Mapping[str, Any],
    names: Sequence[str],
    eval_seasons: Sequence[int],
    *,
    seeds: Sequence[int] = (535,),
    dev_fail_closed: bool = True,
    transform: TrainTransform | None = None,
) -> tuple[dict[tuple[str, str], float], list[dict[str, Any]], dict[str, Any]]:
    """Monday-checkpoint walk-forward; train rows strictly before Monday."""
    _t0 = time.perf_counter()
    eligible = sorted(_eligible(rows), key=lambda r: (r.day, r.game_id, r.team_id))
    failures: list[dict[str, Any]] = []
    preds: dict[tuple[str, str], float] = {}
    fits_ok = 0
    fit_attempts = 0
    fallbacks = 0
    weeks = sorted({r.week_ord for r in eligible if r.season in eval_seasons})
    for week in weeks:
        monday = date.fromordinal(week)
        train = [r for r in eligible if r.day < monday]
        test = [r for r in eligible if r.season in eval_seasons and r.week_ord == week]
        if dev_fail_closed:
            for r in test:
                if r.season in DEV_FOLDS and r.day >= DEV_CUTOFF:
                    raise ValueError(f"dev eval row on/after cutoff: {r.key} {r.day}")
            if train and max(r.day for r in train) >= monday:
                raise ValueError("weekly train pool overlaps checkpoint")
            if (
                train
                and max(r.day for r in train) >= DEV_CUTOFF
                and any(r.season in DEV_FOLDS for r in test)
            ):
                raise ValueError("dev train pool crosses 2023-07-01 cutoff")
        if not test:
            continue
        train_use, test_use = train, test
        if transform is not None:
            train_use, test_use = transform(list(train), list(test), week)
        week_preds: list[float] | None = None
        if len(train_use) >= 100:
            fit_attempts += 1
            try:
                week_preds = fit_predict_family(
                    family, config, train_use, test_use, names, seeds=seeds
                )
                fits_ok += 1
            except Exception as exc:
                failures.append(
                    {
                        "family": family,
                        "week_monday": monday.isoformat(),
                        "error": f"{type(exc).__name__}: {exc}"[:400],
                    }
                )
                week_preds = None
        if week_preds is None:
            fallbacks += 1
            week_preds = [
                clip_prob(sigmoid(r.features.get("league_logit", logit(PRIOR_TOV_RATE))))
                for r in test
            ]
        for r, p in zip(test, week_preds, strict=True):
            preds[r.key] = float(p)
    meta = {
        "n_weeks": len(weeks),
        "fits_ok": fits_ok,
        "fallback_weeks": fallbacks,
        "n_fit_attempts": int(fit_attempts),
        "wall_seconds": float(time.perf_counter() - _t0),
    }
    return preds, failures, meta


# --- scoring: paired week/game bootstrap, calibration, slices, gate -------------


def _bootstrap_deltas(
    per_row: dict[str, FloatArray],
    weights: FloatArray,
    clusters: IntArray,
    control: str,
    challengers: Sequence[str],
    *,
    draws: int,
    seed: int,
) -> dict[str, dict[str, Any]]:
    """Delta (candidate-control) of weighted means; cluster resampling."""
    uniq, inverse = np.unique(clusters, return_inverse=True)
    k = int(len(uniq))
    arms = [control, *challengers]
    sums = np.zeros((len(arms), k))
    for ai, arm in enumerate(arms):
        sums[ai] = np.bincount(inverse, weights=per_row[arm], minlength=k)
    w_sums = np.bincount(inverse, weights=weights, minlength=k)
    point_w = float(weights.sum())
    points: dict[str, float] = {}
    for arm in challengers:
        ai = arms.index(arm)
        points[arm] = float((per_row[arm].sum() - per_row[control].sum()) / point_w)
    if draws <= 0 or k < 2:
        return {
            a: {"delta": points[a], "ci95": None, "p_two_sided": None, "n_clusters": k}
            for a in challengers
        }
    rng = np.random.default_rng(int(seed))
    boot: dict[str, list[FloatArray]] = {a: [] for a in challengers}
    done = 0
    chunk = max(1, min(2000, int(2_000_000 / max(k, 1))))
    while done < draws:
        take = min(chunk, draws - done)
        idx = rng.integers(0, k, size=(take, k))
        cand_sums = sums[:, idx].sum(axis=2)  # (arms, take)
        w_res = w_sums[idx].sum(axis=1)
        for arm in challengers:
            ai = arms.index(arm)
            boot[arm].append((cand_sums[ai] - cand_sums[0]) / w_res)
        done += take
    out: dict[str, dict[str, Any]] = {}
    for arm in challengers:
        arr = np.concatenate(boot[arm])
        lo, hi = (float(v) for v in np.percentile(arr, [2.5, 97.5]))
        p = float(min(1.0, 2.0 * min(float(np.mean(arr <= 0.0)), float(np.mean(arr >= 0.0)))))
        out[arm] = {"delta": points[arm], "ci95": [lo, hi], "p_two_sided": p, "n_clusters": k}
    return out


def _logloss_per_row(rows: Sequence[TurnoverRow], preds: FloatArray) -> FloatArray:
    ev = np.array([r.events or 0 for r in rows], dtype=np.float64)
    tr = np.array([r.trials or 0 for r in rows], dtype=np.float64)
    p = np.clip(preds, 1e-9, 1.0 - 1e-9)
    return -(ev * np.log(p) + (tr - ev) * np.log(1.0 - p))  # contrib (sum = trials*ll)


def calibration_bins(
    rows: Sequence[TurnoverRow], preds: Sequence[float], n_bins: int = 5
) -> list[dict[str, Any]]:
    items = sorted(zip(preds, rows, strict=True), key=lambda t: t[0])
    if not items:
        return []
    bins: list[dict[str, Any]] = []
    for i in range(n_bins):
        part = items[i * len(items) // n_bins : (i + 1) * len(items) // n_bins]
        if not part:
            continue
        trials = sum(r.trials or 0 for _p, r in part)
        events = sum(r.events or 0 for _p, r in part)
        bins.append(
            {
                "bin": i,
                "rows": len(part),
                "trials": int(trials),
                "mean_predicted": float(np.mean([p for p, _r in part])),
                "actual_rate": float(events / trials) if trials else None,
            }
        )
    return bins


def _arm_metrics(
    rows: Sequence[TurnoverRow], pred_map: Mapping[tuple[str, str], float], arm: str
) -> dict[str, Any]:
    present = [r for r in rows if r.key in pred_map]
    if not present:
        return {
            "arm": arm,
            "n_scored": 0,
            "n_eligible": len(rows),
            "coverage": 0.0,
        }
    pp = np.array([pred_map[r.key] for r in present], dtype=np.float64)
    yy = np.array([r.rate or 0.0 for r in present], dtype=np.float64)
    tr = np.array([r.trials or 0 for r in rows if r.key in pred_map], dtype=np.float64)
    ev = np.array([r.events or 0 for r in present], dtype=np.float64)
    ll_contrib = _logloss_per_row(present, pp)
    return {
        "arm": arm,
        "n_scored": int(len(present)),
        "n_eligible": int(len(rows)),
        "coverage": float(len(present) / len(rows)) if rows else 0.0,
        "mae": float(np.mean(np.abs(yy - pp))),
        "logloss_per_trial": float(ll_contrib.sum() / tr.sum()) if tr.sum() else None,
        "bias_pred_minus_actual_equal": float(np.mean(pp - yy)),
        "calibration_gap_trial_weighted": float((pp * tr).sum() / tr.sum() - ev.sum() / tr.sum())
        if tr.sum()
        else None,
        "calibration_bins": calibration_bins(present, [float(v) for v in pp]),
    }


def slice_report(
    rows: Sequence[TurnoverRow],
    pred_cand: Mapping[tuple[str, str], float],
    pred_ctrl: Mapping[tuple[str, str], float],
) -> dict[str, Any]:
    """Prespecified slices: mae / calibration for candidate vs control."""

    def one(name: str, subset: list[TurnoverRow]) -> dict[str, Any]:
        def mae_of(pm: Mapping[tuple[str, str], float]) -> float | None:
            vals = [abs((r.rate or 0.0) - pm[r.key]) for r in subset if r.key in pm]
            return float(np.mean(vals)) if vals else None

        mc = mae_of(pred_cand)
        mt = mae_of(pred_ctrl)
        both = [r for r in subset if r.key in pred_cand and r.key in pred_ctrl]
        gap_c = None
        if both:
            tr = sum(r.trials or 0 for r in both)
            gap_c = (
                (
                    sum(pred_cand[r.key] * (r.trials or 0) for r in both) / tr
                    - sum(r.events or 0 for r in both) / tr
                )
                if tr
                else None
            )
        labels = {
            "opening_weeks_lt3": "opening_weeks_lt3_first_3_season_weeks",
            "later_weeks": "later_weeks",
            "low_support_season_games_lt8": "low_support_season_games_lt8",
            "high_exposure_trials_ge_median": (
                "posthoc_grouping_by_realized_possessions_ge_median_not_a_forecast_time_feature"
            ),
            "low_exposure_trials_lt_median": (
                "posthoc_grouping_by_realized_possessions_lt_median_not_a_forecast_time_feature"
            ),
            "high_churn_new_min_share_ge_015": (
                "high_prior_season_roster_novelty_new_min_share_ge_015_"
                "proxy_for_offseason_churn_not_observed_trades"
            ),
            "all": "all",
        }
        return {
            "slice": name,
            "slice_label": labels.get(name, name),
            "n": int(len(subset)),
            "n_weeks": int(len({r.week_ord for r in subset})),
            "mae_candidate": mc,
            "mae_control": mt,
            "rel_change_candidate_vs_control": (
                float((mc - mt) / mt) if (mc is not None and mt) else None
            ),
            "calibration_gap_candidate_trial_weighted": float(gap_c) if gap_c is not None else None,
        }

    trials_sorted = sorted(r.trials or 0 for r in rows)
    med_trials = trials_sorted[len(trials_sorted) // 2] if trials_sorted else 0
    slices = {
        "opening_weeks_lt3": [r for r in rows if r.features.get("season_week_index", 99) < 3],
        "later_weeks": [r for r in rows if r.features.get("season_week_index", 99) >= 3],
        "low_support_season_games_lt8": [
            r for r in rows if r.features.get("team_prior_games_season", 99) < 8
        ],
        "high_exposure_trials_ge_median": [r for r in rows if (r.trials or 0) >= med_trials],
        "low_exposure_trials_lt_median": [r for r in rows if (r.trials or 0) < med_trials],
        "high_churn_new_min_share_ge_015": [
            r
            for r in rows
            if (r.features.get("new_min_share_team") or 0.0) >= 0.15
            and math.isfinite(r.features.get("new_min_share_team", math.nan))
        ],
        "all": list(rows),
    }
    return {name: one(name, subset) for name, subset in slices.items()}


def score_scope(
    rows: Sequence[TurnoverRow],
    preds_by_arm: Mapping[str, Mapping[tuple[str, str], float]],
    challengers: Sequence[str],
    *,
    draws: int = BOOTSTRAP_DRAWS,
    seed: int = BOOTSTRAP_SEED,
) -> dict[str, Any]:
    eligible = list(rows)
    arms_out: dict[str, Any] = {}
    for arm, pm in preds_by_arm.items():
        arms_out[arm] = _arm_metrics(eligible, pm, arm)
    controls_present = [c for c in CONTROL_ARMS if c in preds_by_arm]
    strongest = min(
        controls_present,
        key=lambda c: float(arms_out[c].get("mae") or math.inf),
    )
    challengers_present = [
        c
        for c in challengers
        if c in preds_by_arm and float(arms_out[c].get("coverage") or 0.0) >= MIN_PAIRED_COVERAGE
    ]
    weeks = np.array([r.week_ord for r in eligible], dtype=np.int64)
    games = np.arange(len(eligible), dtype=np.int64)
    abs_err: dict[str, FloatArray] = {}
    ll_contrib: dict[str, FloatArray] = {}
    for arm in [strongest, *challengers_present]:
        pm = preds_by_arm[arm]
        pp = np.array([pm.get(r.key, np.nan) for r in eligible], dtype=np.float64)
        yy = np.array([r.rate or 0.0 for r in eligible], dtype=np.float64)
        abs_err[arm] = np.abs(yy - pp)
        ll_contrib[arm] = _logloss_per_row(eligible, np.where(np.isfinite(pp), pp, PRIOR_TOV_RATE))
    weights1 = np.ones(len(eligible))
    trials_w = np.array([r.trials or 0 for r in eligible], dtype=np.float64)
    week_mae = _bootstrap_deltas(
        abs_err, weights1, weeks, strongest, challengers_present, draws=draws, seed=seed
    )
    game_mae = _bootstrap_deltas(
        abs_err, weights1, games, strongest, challengers_present, draws=draws, seed=seed
    )
    week_ll = _bootstrap_deltas(
        ll_contrib, trials_w, weeks, strongest, challengers_present, draws=draws, seed=seed
    )
    pvals = {
        a: (week_mae[a]["p_two_sided"] if week_mae.get(a) else None) for a in challengers_present
    }
    contrasts: dict[str, Any] = {}
    for arm in challengers_present:
        contrasts[arm] = {
            "vs_strongest_control": strongest,
            "mae_delta_week": week_mae.get(arm),
            "mae_delta_game_sensitivity": game_mae.get(arm),
            "logloss_delta_week": week_ll.get(arm),
        }
    return {
        "n_eligible": len(eligible),
        "n_weeks": int(len(set(weeks.tolist()))) if eligible else 0,
        "strongest_control": strongest,
        "arms": arms_out,
        "contrasts": contrasts,
        "holm_week_mae": holm_family(pvals),
        "holm_scope": (
            "per-scope family over every challenger arm vs that scope's "
            "strongest prespecified control (min MAE among control arms)"
        ),
    }


HEAD_TO_HEAD_PAIRS: tuple[tuple[str, str], ...] = (
    ("lightgbm", "logistic"),
    ("xgboost", "logistic"),
    ("catboost", "logistic"),
    ("lightgbm_roles", "logistic_roles"),
)


def head_to_head_contrasts(
    rows: Sequence[TurnoverRow],
    preds_by_arm: Mapping[str, Mapping[tuple[str, str], float]],
    *,
    pairs: Sequence[tuple[str, str]] = HEAD_TO_HEAD_PAIRS,
    draws: int = BOOTSTRAP_DRAWS,
    seed: int = BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """Direct paired tree-vs-logit contrasts at fixed information (B1).

    Positive delta (tree minus logit) favours the logit.  Base-feature
    trees are contrasted with base logistic; `lightgbm_roles` with
    `logistic_roles`.  One Holm family per scope over all supplied pairs
    (four when every arm is present).  Arms below 95% paired coverage in
    the scope are recorded as unscored, never silently dropped.
    """
    eligible = list(rows)
    weeks = np.array([r.week_ord for r in eligible], dtype=np.int64)
    weights1 = np.ones(len(eligible))
    needed: set[str] = {a for pair in pairs for a in pair}
    abs_err: dict[str, FloatArray] = {}
    mae_by_arm: dict[str, float | None] = {}
    coverage: dict[str, float] = {}
    for arm in needed:
        pm = preds_by_arm.get(arm, {})
        pp = np.array([pm.get(r.key, np.nan) for r in eligible], dtype=np.float64)
        yy = np.array([r.rate or 0.0 for r in eligible], dtype=np.float64)
        abs_err[arm] = np.abs(yy - pp)
        present = int(np.isfinite(pp).sum())
        coverage[arm] = float(present / len(eligible)) if eligible else 0.0
        mae_by_arm[arm] = float(np.nanmean(abs_err[arm])) if present else None
    by_control: dict[str, dict[str, Any]] = {}
    for cand, ctrl in pairs:
        if ctrl not in by_control:
            challengers_for_ctrl = [c for c, t in pairs if t == ctrl]
            by_control[ctrl] = _bootstrap_deltas(
                abs_err, weights1, weeks, ctrl, challengers_for_ctrl, draws=draws, seed=seed
            )
    contrasts: dict[str, Any] = {}
    pvals: dict[str, float | None] = {}
    for cand, ctrl in pairs:
        name = f"{cand}_minus_{ctrl}"
        scored = (
            coverage.get(cand, 0.0) >= MIN_PAIRED_COVERAGE
            and coverage.get(ctrl, 0.0) >= MIN_PAIRED_COVERAGE
        )
        if scored:
            entry = by_control[ctrl].get(cand, {})
            contrasts[name] = {
                "candidate": cand,
                "control": ctrl,
                "status": "scored",
                "mae_candidate": mae_by_arm.get(cand),
                "mae_control": mae_by_arm.get(ctrl),
                "mae_delta_week": entry,
            }
            pvals[name] = entry.get("p_two_sided")
        else:
            contrasts[name] = {
                "candidate": cand,
                "control": ctrl,
                "status": "unscored_coverage_below_095",
                "mae_candidate": mae_by_arm.get(cand),
                "mae_control": mae_by_arm.get(ctrl),
                "mae_delta_week": None,
            }
            pvals[name] = None
    return {
        "n_eligible": len(eligible),
        "n_weeks": int(len(set(weeks.tolist()))) if eligible else 0,
        "pairs": [f"{c}_minus_{t}" for c, t in pairs],
        "coverage": coverage,
        "contrasts": contrasts,
        "holm_week_mae": holm_family(pvals),
        "holm_family_declared": (
            "one family per scope over the 4 declared head-to-head pairs "
            "(base trees vs base logistic; lightgbm_roles vs logistic_roles)"
        ),
        "sign_note": "positive delta favours the logit control; negative favours the tree",
    }


def evaluate_gate(
    fold_scores: Mapping[str, Any],
    pooled: Mapping[str, Any],
    challenger: str,
    pooled_slices: Mapping[str, Any],
) -> dict[str, Any]:
    checks: dict[str, bool] = {}
    for fold in ("2021", "2022"):
        con = fold_scores.get(fold, {}).get("contrasts", {}).get(challenger, {})
        delta = (con.get("mae_delta_week") or {}).get("delta")
        checks[f"fold_{fold}_delta_negative"] = bool(delta is not None and delta < 0)
    p_con = pooled.get("contrasts", {}).get(challenger, {})
    ci = (p_con.get("mae_delta_week") or {}).get("ci95")
    checks["pooled_week_ci_upper_below_zero"] = bool(ci is not None and ci[1] < 0)
    holm = pooled.get("holm_week_mae", {}).get(challenger, {})
    checks["pooled_holm_reject_05"] = bool(holm.get("reject05"))
    arm = pooled.get("arms", {}).get(challenger, {})
    checks["pooled_coverage_ge_095"] = bool((arm.get("coverage") or 0.0) >= MIN_PAIRED_COVERAGE)
    checks["weeks_ge_20_each_fold"] = bool(
        int(fold_scores.get("2021", {}).get("n_weeks") or 0) >= MIN_WEEKS
        and int(fold_scores.get("2022", {}).get("n_weeks") or 0) >= MIN_WEEKS
    )
    slice_checks: dict[str, Any] = {}
    safety_ok = True
    safety_supported = False
    for name in (
        "opening_weeks_lt3",
        "low_support_season_games_lt8",
        "high_churn_new_min_share_ge_015",
        "high_exposure_trials_ge_median",
    ):
        sl = pooled_slices.get(name, {})
        n = int(sl.get("n") or 0)
        n_weeks = int(sl.get("n_weeks") or 0)
        rel = sl.get("rel_change_candidate_vs_control")
        supported = n >= SAFETY_MIN_N and n_weeks >= MIN_WEEKS and rel is not None
        ok = bool(supported and float(rel) <= SAFETY_MAX_REL_HARM)
        slice_checks[name] = {
            "n": n,
            "n_weeks": n_weeks,
            "rel_change": rel,
            "supported": supported,
            "inconclusive": bool(not supported),
            "pass": ok,
            "support_rule": "supported requires n>=200 rows AND >=20 ET weeks (decision rule 2)",
        }
        if supported:
            safety_supported = True
            safety_ok = safety_ok and ok
    checks["safety_slices_no_more_than_2pct_harm"] = bool(safety_ok and safety_supported)
    return {
        "challenger": challenger,
        "pass": bool(all(checks.values())),
        "checks": checks,
        "safety_slices": slice_checks,
        "note": (
            "advance only if every check passes; unsupported safety slices "
            "are reported and do not pass the gate alone"
        ),
    }


# --- HB posterior checks (Laplace reference, labelled approximation) --------------


def hb_posterior_checks(
    train: Sequence[TurnoverRow], config: Mapping[str, Any], *, draws: int = 200, seed: int = 535
) -> dict[str, Any]:
    teams = sorted({r.team_id for r in train} | {r.opp_team_id for r in train})
    n_teams = len(teams)
    if config.get("eb"):
        sd_off = _eb_sd(train, "off")
        sd_def = _def_eb_sd(train)
        sd_source = "empirical_bayes_method_of_moments"
    else:
        sd_off = float(config["sd_off"])
        sd_def = float(config["sd_def"])
        sd_source = "fixed_grid"
    x = _hb_design(train, teams)
    ev, tr = _labels(train)
    penalty = np.zeros(x.shape[1])
    penalty[1] = 100.0
    penalty[2 : 2 + n_teams] = 1.0 / (sd_off * sd_off)
    penalty[2 + n_teams :] = 1.0 / (sd_def * sd_def)
    beta = _fit_binomial_logistic(x, ev, tr, penalty)
    eta = x @ beta
    p = 1.0 / (1.0 + np.exp(-np.clip(eta, -35.0, 35.0)))
    w = tr * p * (1.0 - p)
    hess = (x * w[:, None]).T @ x + np.diag(penalty)
    try:
        cov = np.linalg.inv(hess)
    except np.linalg.LinAlgError:
        cov = np.linalg.pinv(hess)
    rng = np.random.default_rng(int(seed))
    # Posterior predictive replicates for training rows (Laplace approx).
    try:
        chol = np.linalg.cholesky(cov + 1e-9 * np.eye(cov.shape[0]))
    except np.linalg.LinAlgError:
        chol = np.linalg.cholesky(np.linalg.pinv(hess) + 1e-9 * np.eye(cov.shape[0]))
    z = rng.standard_normal((draws, cov.shape[0]))
    beta_draws = beta[None, :] + z @ chol.T
    eta_draws = beta_draws @ x.T  # (draws, n)
    p_draws = 1.0 / (1.0 + np.exp(-np.clip(eta_draws, -35.0, 35.0)))
    tr_f = np.maximum(tr, 1).astype(np.float64)
    rep_rates = (
        rng.binomial(np.maximum(tr, 1)[None, :], np.clip(p_draws, 0.0, 1.0)).astype(np.float64)
        / tr_f[None, :]
    )
    obs_rate = float(float(ev.sum()) / float(tr.sum())) if tr.sum() else None
    rep_mean_rate = (
        float(np.sum(rep_rates * tr_f[None, :]) / (float(draws) * float(tr_f.sum())))
        if tr_f.sum()
        else None
    )
    obs_teamgame_var = float(np.var(ev.astype(np.float64) / tr_f))
    rep_teamgame_var = float(np.mean(np.var(rep_rates, axis=1)))
    lo = np.percentile(rep_rates, 5, axis=0)
    hi = np.percentile(rep_rates, 95, axis=0)
    obs_rates = ev.astype(np.float64) / tr_f
    coverage90 = float(np.mean((obs_rates >= lo) & (obs_rates <= hi)))
    return {
        "approximation": "MAP_with_laplace_posterior_reference_not_full_sampling",
        "sd_off": float(sd_off),
        "sd_def": float(sd_def),
        "sd_source": sd_source,
        "draws": int(draws),
        "posterior_predictive": {
            "observed_trial_weighted_rate": obs_rate,
            "replicated_trial_weighted_rate_mean": rep_mean_rate,
            "observed_teamgame_rate_variance": obs_teamgame_var,
            "replicated_teamgame_rate_variance_mean": rep_teamgame_var,
            "interval90_coverage_on_training_rows": coverage90,
        },
        "shrinkage_sd_off_note": "team effects penalized at 1/sd_off^2 (see config)",
    }


# --- downstream (#556 count core, single-channel change) ----------------------------


def trailing_shooting(
    rows: Sequence[TurnoverRow],
) -> dict[tuple[str, str], tuple[float, float, float]]:
    """Expanding prior-only team shooting rates per row (made2/made3/fga)."""
    by_date: dict[date, list[TurnoverRow]] = defaultdict(list)
    for r in rows:
        by_date[r.day].append(r)
    sums: dict[str, list[float]] = defaultdict(lambda: [0.0, 0.0, 0.0, 0.0])  # fga,fgm,fg3a,fg3m
    league = [0.0, 0.0, 0.0, 0.0]
    out: dict[tuple[str, str], tuple[float, float, float]] = {}

    def rates(cell: Sequence[float]) -> tuple[float, float, float] | None:
        fga, fgm, fg3a, fg3m = cell
        if fga <= 0:
            return None
        return (fg3a / fga, (fgm - fg3m) / fga, fg3m / fga)

    for day in sorted(by_date):
        batch = by_date[day]
        for r in batch:
            got = rates(sums.get(r.team_id, [0.0] * 4)) or rates(league) or (0.35, 0.45, 0.17)
            out[r.key] = got
        for r in batch:
            if not r.admitted or r.fga is None:
                continue
            cell = sums[r.team_id]
            vals = [float(r.fga), float(r.fgm or 0), float(r.fg3a or 0), float(r.fg3m or 0)]
            for i in range(4):
                cell[i] += vals[i]
                league[i] += vals[i]
    return out


def _rmse_delta_bootstrap(
    sq_first: FloatArray,
    sq_second: FloatArray,
    clusters: IntArray,
    *,
    draws: int,
    seed: int,
) -> dict[str, Any]:
    """Week-cluster bootstrap for RMSE(first) - RMSE(second); diagnostic."""
    n = int(sq_first.size)
    if n == 0 or sq_first.shape != sq_second.shape:
        return {"status": "no_games"}
    point = float(np.sqrt(np.mean(sq_first)) - np.sqrt(np.mean(sq_second)))
    uniq, inverse = np.unique(clusters, return_inverse=True)
    k = int(len(uniq))
    if draws <= 0 or k < 2:
        return {"delta_rmse_first_minus_second": point, "ci95": None, "p_two_sided": None}
    sum_a = np.bincount(inverse, weights=sq_first, minlength=k)
    sum_b = np.bincount(inverse, weights=sq_second, minlength=k)
    counts = np.bincount(inverse, minlength=k).astype(np.float64)
    rng = np.random.default_rng(int(seed))
    boot: list[FloatArray] = []
    done = 0
    chunk = max(1, min(2000, int(2_000_000 / max(k, 1))))
    while done < draws:
        take = min(chunk, draws - done)
        idx = rng.integers(0, k, size=(take, k))
        na = counts[idx].sum(axis=1)
        boot.append(np.sqrt(sum_a[idx].sum(axis=1) / na) - np.sqrt(sum_b[idx].sum(axis=1) / na))
        done += take
    arr = np.concatenate(boot)
    lo, hi = (float(v) for v in np.percentile(arr, [2.5, 97.5]))
    p = float(min(1.0, 2.0 * min(float(np.mean(arr <= 0.0)), float(np.mean(arr >= 0.0)))))
    return {
        "delta_rmse_first_minus_second": point,
        "ci95": [lo, hi],
        "p_two_sided": p,
        "n_games": n,
        "n_weeks": k,
        "label": "diagnostic_week_bootstrap_not_a_gate",
    }


def downstream_transfer(
    rows: Sequence[TurnoverRow],
    tov_preds: Mapping[str, Mapping[tuple[str, str], float]],
    other_events: Mapping[tuple[str, str], Mapping[str, float]],
    *,
    arms: Sequence[str],
    bootstrap_draws: int = BOOTSTRAP_DRAWS,
    bootstrap_seed: int = BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """Change only ``tov_rate`` in the #556 count core at fixed everything else.

    Pace is the single pre-dev fixed constant (mean pace48 over 2019-2020
    core-admitted rows); shooting is trailing prior-only; other event
    channels come from ``other_events`` (the #555 control forecasts built by
    the evidence loader) and are identical across arms by construction.
    """
    from bil.models.m12_team import EventRates, ShootingRates, rates_from_parts
    from bil.models.m12_team_counts import regulation_game

    pair = {r.key: r for r in rows}
    shooting = trailing_shooting(rows)
    pre = [
        (r.trials / r.minutes * 48.0)
        for r in rows
        if r.season in HISTORY_SEASONS and r.admitted and r.trials and r.minutes
    ]
    pace48 = float(np.mean(pre)) if pre else 99.249
    games: dict[str, tuple[TurnoverRow, TurnoverRow]] = {}
    for r in rows:
        if not r.admitted or r.season not in DEV_FOLDS:
            continue
        opp = pair.get((r.game_id, r.opp_team_id))
        if opp is None or not opp.admitted:
            continue
        if r.is_home and not opp.is_home:
            games[r.game_id] = (r, opp)
    results: dict[str, Any] = {fold: {"n_games": 0} for fold in ("2021", "2022", "pooled")}
    margins: dict[str, dict[str, list[float]]] = {
        fold: {arm: [] for arm in arms} for fold in results
    }
    totals: dict[str, dict[str, list[float]]] = {
        fold: {arm: [] for arm in arms} for fold in results
    }
    actual_margin: dict[str, list[float]] = {fold: [] for fold in results}
    actual_total: dict[str, list[float]] = {fold: [] for fold in results}
    # Per-team transfer series from the #556 core outputs (TeamLine points /
    # turnovers): two team-games per game, actuals on the same regulation
    # scale for points and raw box counts for turnovers.
    team_points_err: dict[str, dict[str, list[float]]] = {
        fold: {arm: [] for arm in arms} for fold in results
    }
    tov_count_err: dict[str, dict[str, list[float]]] = {
        fold: {arm: [] for arm in arms} for fold in results
    }
    game_weeks: dict[str, list[int]] = {fold: [] for fold in results}
    incoherent = 0
    for gid, (home, away) in sorted(games.items()):
        if home.points is None or away.points is None or not home.minutes or not away.minutes:
            continue
        if min(home.minutes, away.minutes) < 40:
            continue

        def ev_rates(row: TurnoverRow, tov: float) -> EventRates:
            o = other_events.get(row.key, {})
            return EventRates(
                tov_rate=float(tov),
                ft_rate=float(o.get("ft_rate", 0.26)),
                ft_conversion=float(o.get("ft_conversion", 0.75)),
                separate_trips_per_fga=float(o.get("shooting_foul_trips_per_fga", 0.11)),
                and_ones_per_fga=float(o.get("and_one_per_fga", 0.02)),
                continuation=float(o.get("orb_given_reboundable_miss", 0.30)),
            )

        def shoot(row: TurnoverRow) -> ShootingRates:
            three_share, made2, made3 = shooting[row.key]
            return ShootingRates(
                three_share=float(three_share),
                made_two_per_fga=float(made2),
                made_three_per_fga=float(made3),
            )

        made: dict[str, Any] = {}
        ok = True
        for arm in arms:
            try:
                game = regulation_game(
                    pace48,
                    rates_from_parts(shoot(home), ev_rates(home, tov_preds[arm][home.key])),
                    rates_from_parts(shoot(away), ev_rates(away, tov_preds[arm][away.key])),
                )
                made[arm] = game
            except Exception:
                ok = False
                break
        if not ok:
            incoherent += 1
            continue
        fold = str(home.season)
        home_reg = home.points * 48.0 / home.minutes
        away_reg = away.points * 48.0 / away.minutes
        for scope in (fold, "pooled"):
            actual_margin[scope].append(home_reg - away_reg)
            actual_total[scope].append(home_reg + away_reg)
            game_weeks[scope].append(home.week_ord)
            for arm in arms:
                margins[scope][arm].append(float(made[arm].margin))
                totals[scope][arm].append(float(made[arm].total))
                team_points_err[scope][arm].extend(
                    [
                        float(made[arm].home.points) - home_reg,
                        float(made[arm].away.points) - away_reg,
                    ]
                )
                tov_count_err[scope][arm].extend(
                    [
                        float(made[arm].home.turnovers) - float(home.events or 0),
                        float(made[arm].away.turnovers) - float(away.events or 0),
                    ]
                )
    out: dict[str, Any] = {
        "pace48_fixed_pre_dev": pace48,
        "n_games_paired": int(len(actual_margin["pooled"])),
        "incoherent_games_excluded_counted": int(incoherent),
        "arms": list(arms),
        "scopes": {},
        "note": (
            "only the turnover channel changes between arms; pace/shooting/"
            "other events identical; actuals regulation-normalised by minutes; "
            "team_points_* compare #556 TeamLine points with regulation-"
            "normalised actual points per team-game; turnover_count_* compare "
            "#556 TeamLine turnovers (at fixed pace48 possessions) with raw "
            "box TOV counts per team-game"
        ),
    }
    for scope in ("2021", "2022", "pooled"):
        am = np.array(actual_margin[scope], dtype=np.float64)
        at = np.array(actual_total[scope], dtype=np.float64)
        scope_out: dict[str, Any] = {"n_games": int(len(am)), "arms": {}}
        for arm in arms:
            pm = np.array(margins[scope][arm], dtype=np.float64)
            pt = np.array(totals[scope][arm], dtype=np.float64)
            if len(am) == 0:
                scope_out["arms"][arm] = {"status": "no_games"}
                continue
            tp_err = np.array(team_points_err[scope][arm], dtype=np.float64)
            tov_err = np.array(tov_count_err[scope][arm], dtype=np.float64)
            scope_out["arms"][arm] = {
                "margin_rmse": float(np.sqrt(np.mean((am - pm) ** 2))),
                "margin_mae": float(np.mean(np.abs(am - pm))),
                "total_mae": float(np.mean(np.abs(at - pt))),
                "team_points_mae": float(np.mean(np.abs(tp_err))) if tp_err.size else None,
                "team_points_rmse": float(np.sqrt(np.mean(tp_err**2))) if tp_err.size else None,
                "turnover_count_mae": float(np.mean(np.abs(tov_err))) if tov_err.size else None,
                "turnover_count_rmse": (
                    float(np.sqrt(np.mean(tov_err**2))) if tov_err.size else None
                ),
            }
        if len(arms) >= 2 and len(am):
            move = np.array(margins[scope][arms[0]], dtype=np.float64) - np.array(
                margins[scope][arms[1]], dtype=np.float64
            )
            scope_out["rms_margin_movement_first_minus_second"] = (
                float(np.sqrt(np.mean(move**2))) if len(move) else None
            )
            scope_out["max_standalone_rmse_gain_bound"] = scope_out.get(
                "rms_margin_movement_first_minus_second"
            )
            sq_first = (am - np.array(margins[scope][arms[0]], dtype=np.float64)) ** 2
            sq_second = (am - np.array(margins[scope][arms[1]], dtype=np.float64)) ** 2
            scope_out["margin_rmse_delta_week_bootstrap_diagnostic"] = _rmse_delta_bootstrap(
                sq_first,
                sq_second,
                np.array(game_weeks[scope], dtype=np.int64),
                draws=int(bootstrap_draws),
                seed=int(bootstrap_seed),
            )
        out["scopes"][scope] = scope_out
    return out


# --- placebos ---------------------------------------------------------------------


def make_time_shift_transform(rows: Sequence[TurnoverRow], shift: int = 10) -> TrainTransform:
    """Replace each row's features with the same team's features ``shift``
    admitted-games earlier (stale-information placebo)."""
    eligible_sorted = sorted(_eligible(rows), key=lambda r: (r.day, r.game_id))
    by_team: dict[str, list[TurnoverRow]] = defaultdict(list)
    for r in eligible_sorted:
        by_team[r.team_id].append(r)
    shifted: dict[tuple[str, str], dict[str, float]] = {}
    for team, lst in by_team.items():
        for i, r in enumerate(lst):
            src = lst[i - shift] if i >= shift else None
            shifted[r.key] = dict(src.features) if src is not None else {}

    def _tf(
        train: list[TurnoverRow], test: list[TurnoverRow], _week: int
    ) -> tuple[list[TurnoverRow], list[TurnoverRow]]:
        return (
            [replace(r, features=dict(shifted.get(r.key, {}))) for r in train],
            [replace(r, features=dict(shifted.get(r.key, {}))) for r in test],
        )

    return _tf


def make_missingness_transform(
    names: Sequence[str], *, rate: float = 0.30, seed: int = 535
) -> TrainTransform:
    rng = np.random.default_rng(int(seed))

    def _tf(
        train: list[TurnoverRow], test: list[TurnoverRow], _week: int
    ) -> tuple[list[TurnoverRow], list[TurnoverRow]]:
        def mask(lst: list[TurnoverRow]) -> list[TurnoverRow]:
            out_rows: list[TurnoverRow] = []
            for r in lst:
                feats = dict(r.features)
                for n in names:
                    if rng.random() < rate:
                        feats[n] = math.nan
                out_rows.append(replace(r, features=feats))
            return out_rows

        return mask(train), mask(test)

    return _tf


def make_label_shuffle_transform(seed: int = 535) -> TrainTransform:
    def _tf(
        train: list[TurnoverRow], test: list[TurnoverRow], week: int
    ) -> tuple[list[TurnoverRow], list[TurnoverRow]]:
        rng = np.random.default_rng(int(seed) + int(week % 100000))
        pairs = [(r.events, r.trials) for r in train]
        order = rng.permutation(len(pairs))
        shuffled = [
            replace(r, events=pairs[int(order[i])][0], trials=pairs[int(order[i])][1])
            for i, r in enumerate(train)
        ]
        return shuffled, test

    return _tf


# --- loader (evidence path; module import stays filesystem-free) --------------------


def _load_player_games(
    data_root: Path, seasons: Sequence[int]
) -> tuple[
    dict[tuple[str, str], PlayerGame], dict[tuple[int, str], frozenset[str]], dict[str, Any]
]:
    import duckdb

    from bil.models.lebron.luck import BOX_PINS

    player_games: dict[tuple[str, str], PlayerGame] = {}
    rosters: dict[tuple[int, str], set[str]] = defaultdict(set)
    shas: dict[str, Any] = {}
    with duckdb.connect(config={"threads": 2}) as db:
        for year in seasons:
            label = f"{year}-{(year + 1) % 100:02d}"
            snapshot, player_sha, _team_sha = BOX_PINS[year]
            path = data_root / "raw" / label / snapshot / "player_game_logs.parquet"
            actual = _sha256_file(path)
            if actual != player_sha:
                raise ValueError(f"{label} player pin drift: {actual} != {player_sha}")
            shas[label] = {"player_game_logs_sha256": actual}
            rows = db.execute(
                """
                SELECT game_id, team_id, player_id, "min", fga, fta, ast, tov, stl
                FROM read_parquet(?)
                WHERE substr(game_id, 1, 3) = '002'
                """,
                [str(path)],
            ).fetchall()
            for gid, team, pid, mins, fga, fta, ast, tov, stl in rows:
                key = (str(gid), str(team))
                touches = float(fga or 0) + 0.44 * float(fta or 0) + float(tov or 0)
                player_games.setdefault(key, {})[str(pid)] = (
                    float(mins or 0.0),
                    touches,
                    float(ast or 0),
                    float(tov or 0),
                    float(stl or 0),
                )
                rosters[(year, str(team))].add(str(pid))
    frozen_rosters = {k: frozenset(v) for k, v in rosters.items()}
    return player_games, frozen_rosters, shas


def _load_pilot_tov_counts(data_root: Path, pilot_dir: Path) -> dict[tuple[str, str], Any]:
    """Lightweight pilot turnover split (same SQL semantics as #555 loader)."""
    import duckdb

    from bil.models.m12_events import PilotCounts

    counts: dict[tuple[str, str], Any] = {}
    with duckdb.connect(config={"threads": 2}) as db:
        db.execute("SET memory_limit = '2GB'")
        for name in ("event", "event_actor", "possession"):
            db.execute(
                f"CREATE VIEW {name} AS SELECT * FROM read_parquet('{pilot_dir / (name + '.parquet')}')"
            )
        for gid, team in db.execute(
            "SELECT game_id, offense_team_id FROM possession WHERE status = 'accepted' "
            "AND substr(game_id, 1, 3) = '002' GROUP BY ALL"
        ).fetchall():
            counts[(str(gid), str(team))] = PilotCounts(
                tov_live=0, tov_dead=0, tov_other_status=0, tov_team_only=0
            )
        for gid, team, live, dead, other, team_only in db.execute(
            """
            SELECT e.game_id, e.team_id,
              count(*) FILTER (WHERE p.status = 'accepted' AND a2.player_id IS NOT NULL),
              count(*) FILTER (WHERE p.status = 'accepted' AND a2.player_id IS NULL),
              count(*) FILTER (WHERE p.status IS DISTINCT FROM 'accepted'),
              count(*) FILTER (WHERE a1.player_id IS NULL)
            FROM event e
            LEFT JOIN possession p ON p.game_id = e.game_id AND p.stream_revision = e.stream_revision
              AND e.seq BETWEEN p.start_seq AND p.end_seq - 1
            LEFT JOIN event_actor a1 ON a1.game_id = e.game_id AND a1.stream_revision = e.stream_revision
              AND a1.seq = e.seq AND a1.slot = 1
            LEFT JOIN event_actor a2 ON a2.game_id = e.game_id AND a2.stream_revision = e.stream_revision
              AND a2.seq = e.seq AND a2.slot = 2
            WHERE e.kind = 'turnover' AND substr(e.game_id, 1, 3) = '002' AND e.team_id IS NOT NULL
            GROUP BY ALL
            """
        ).fetchall():
            counts[(str(gid), str(team))] = PilotCounts(
                tov_live=int(live),
                tov_dead=int(dead),
                tov_other_status=int(other),
                tov_team_only=int(team_only),
            )
    _ = data_root
    return counts


def load_seasons(
    data_root: Path, seasons: Sequence[int] = LOADER_SEASONS
) -> tuple[list[TurnoverRow], list[Any], list[Any], dict[str, Any]]:
    """Load #552 targets + pilot turnover splits + player logs (pinned).

    Returns (turnover rows with features unbuilt, #555 event rows, #555
    forecasts over all loaded rows, loader audit incl. input SHAs).
    """
    import duckdb

    from bil.data.pace_four_factors import build_targets, load_box_team_games, load_pbp_team_games
    from bil.models.lebron.luck import BOX_PINS, season_sources
    from bil.models.m12_events import (
        build_event_rows,
        forecast_rows,
        tier_for_season,
        verify_pilot_artifacts,
        verify_sha256,
    )

    sources = {s.year: s for s in season_sources()}
    all_event_rows: list[Any] = []
    turnover_rows: list[TurnoverRow] = []
    audit: dict[str, Any] = {"seasons": {}, "input_sha256": {}}
    for year in seasons:
        source = sources[year]
        snapshot, _player_sha, team_sha = BOX_PINS[year]
        box_path = data_root / "raw" / source.label / snapshot / "team_game_logs.parquet"
        pilot_dir = data_root / "processed" / source.label / source.pilot_build
        verify_sha256(box_path, team_sha, label=f"{source.label} box team logs")
        verify_pilot_artifacts(pilot_dir, source.pilot_manifest_sha256)
        pilot_counts = _load_pilot_tov_counts(data_root, pilot_dir)
        boxes = load_box_team_games(box_path, source="historical_box")
        pbps = load_pbp_team_games(pilot_dir / "possession.parquet")
        targets = build_targets(boxes, pbps)
        event_rows = build_event_rows(targets, pilot_counts, tiers={year: tier_for_season(year)})
        all_event_rows.extend(event_rows)
        # Home designation from the box pin (designated home flag).
        home_map: dict[tuple[str, str], bool] = {}
        with duckdb.connect(config={"threads": 2}) as db:
            for gid, team, home in db.execute(
                "SELECT game_id, team_id, home FROM read_parquet(?)", [str(box_path)]
            ).fetchall():
                home_map[(str(gid), str(team))] = bool(home)
        target_by_key = {(t.game_id, t.team_id): t for t in targets}
        missing_home = 0
        for er in event_rows:
            t = target_by_key[(er.game_id, er.team_id)]
            trials = int(round(t.poss_true)) if t.poss_true is not None else None
            points = None
            if None not in (t.fgm, t.fg3m, t.ftm):
                points = 2 * (int(t.fgm) - int(t.fg3m)) + 3 * int(t.fg3m) + int(t.ftm)  # type: ignore[arg-type]
            is_home = home_map.get((er.game_id, er.team_id))
            if is_home is None:
                missing_home += 1
                is_home = False
            turnover_rows.append(
                TurnoverRow(
                    game_id=er.game_id,
                    team_id=er.team_id,
                    opp_team_id=er.opp_team_id,
                    season=int(er.season_start_year),
                    day=er.game_date,
                    tier=str(er.tier),
                    admitted=bool(er.admitted),
                    pilot_present="pilot_event_counts_missing" not in er.quality_flags,
                    is_home=bool(is_home),
                    events=int(er.tov) if er.tov is not None else None,
                    trials=trials,
                    pilot_tov_live=er.pilot.tov_live,
                    pilot_tov_dead=er.pilot.tov_dead,
                    pilot_tov_other=er.pilot.tov_other_status,
                    pilot_tov_team_only=er.pilot.tov_team_only,
                    minutes=float(t.minutes) if t.minutes is not None else None,
                    points=points,
                    fgm=t.fgm,
                    fga=t.fga,
                    fg3m=t.fg3m,
                    fg3a=t.fg3a,
                    ftm=t.ftm,
                    fta=t.fta,
                    poss_reported=int(t.poss_reported) if t.poss_reported is not None else None,
                )
            )
        audit["input_sha256"][str(year)] = {
            "box_team_sha256": team_sha,
            "box_team_sha256_verified": _sha256_file(box_path),
            "pilot_manifest_sha256": source.pilot_manifest_sha256,
        }
        audit["seasons"][str(year)] = {
            "paired_regular_rows": len(event_rows),
            "games": len({r.game_id for r in event_rows}),
            "admitted_core_rows": sum(1 for r in event_rows if r.admitted),
            "pilot_present_rows": sum(
                1 for r in event_rows if "pilot_event_counts_missing" not in r.quality_flags
            ),
            "home_missing_rows": int(missing_home),
        }
        if year in DEV_FOLDS and missing_home:
            raise ValueError(f"{year}: {missing_home} dev rows lack home designation")
    player_games, rosters, player_shas = _load_player_games(data_root, seasons)
    audit["player_input_sha256"] = player_shas
    forecasts = forecast_rows(all_event_rows)
    rows_with_features = build_features(turnover_rows, player_games, rosters)
    # team_live_share_last10 needs each team's own pilot live counts in its
    # past games; patch it in a second strictly-earlier pass.
    rows_with_features = _patch_team_live_share(rows_with_features)
    return rows_with_features, all_event_rows, forecasts, audit


def _patch_team_live_share(rows: list[TurnoverRow]) -> list[TurnoverRow]:
    """Own live-ball share (live / classified) over the team's last 10 games.

    Computed in whole-date batches from strictly earlier admitted games.
    """
    by_date: dict[date, list[TurnoverRow]] = defaultdict(list)
    for r in rows:
        by_date[r.day].append(r)
    hist_live: dict[str, list[tuple[int, int]]] = defaultdict(list)
    out: dict[tuple[str, str], float] = {}
    for day in sorted(by_date):
        batch = by_date[day]
        for r in batch:
            entries = hist_live.get(r.team_id, [])[-10:]
            live = sum(a for a, _b in entries)
            dead = sum(b for _a, b in entries)
            out[r.key] = (live / (live + dead)) if (live + dead) > 0 else math.nan
        for r in batch:
            if r.admitted and r.pilot_tov_live is not None and r.pilot_tov_dead is not None:
                hist_live[r.team_id].append((r.pilot_tov_live, r.pilot_tov_dead))
    patched: list[TurnoverRow] = []
    for r in rows:
        feats = dict(r.features)
        feats["team_live_share_last10"] = out.get(r.key, math.nan)
        patched.append(replace(r, features=feats))
    return patched


# --- benchmark driver -----------------------------------------------------------------


def _controls_from_features(
    rows: Sequence[TurnoverRow],
    preds_555_candidate: Mapping[tuple[str, str], float],
    preds_555_control: Mapping[tuple[str, str], float],
) -> dict[str, dict[tuple[str, str], float]]:
    league: dict[tuple[str, str], float] = {}
    trailing: dict[tuple[str, str], float] = {}
    for r in rows:
        lg = sigmoid(r.features.get("league_logit", logit(PRIOR_TOV_RATE)))
        league[r.key] = clip_prob(lg)
        z = (
            r.features.get("league_logit", logit(PRIOR_TOV_RATE))
            + r.features.get("off_logit_diff_last10", 0.0)
            + r.features.get("def_logit_diff_last10", 0.0)
        )
        trailing[r.key] = clip_prob(sigmoid(z))
    return {
        "ctrl_league": league,
        "ctrl_555_control": {k: float(v) for k, v in preds_555_control.items()},
        "ctrl_555_candidate": {k: float(v) for k, v in preds_555_candidate.items()},
        "ctrl_trailing_last10": trailing,
    }


def run_benchmark(
    rows: Sequence[TurnoverRow],
    preds_555_candidate: Mapping[tuple[str, str], float],
    preds_555_control: Mapping[tuple[str, str], float],
    other_events: Mapping[tuple[str, str], Mapping[str, float]] | None = None,
    *,
    families: Sequence[str] = ALL_FAMILIES,
    bootstrap_draws: int = BOOTSTRAP_DRAWS,
    include_placebos: bool = True,
    include_downstream: bool = True,
    include_stress: bool = True,
    stress_seasons: Sequence[int] = STRESS_SEASONS,
) -> dict[str, Any]:
    started = time.perf_counter()
    availability = library_availability()
    family_status: dict[str, Any] = {}
    all_failures: list[dict[str, Any]] = []
    for fam in families:
        lib = FAMILY_LIBRARY[fam]
        if availability.get(lib, {}).get("status") != "available":
            family_status[fam] = {
                "status": "infeasible_library_missing",
                "library": lib,
                "reason": availability.get(lib, {}).get("error"),
            }
        else:
            family_status[fam] = {"status": "available", "library": lib}
    if availability.get("pygam", {}).get("status") != "available":
        family_status["gam_note"] = (
            "pygam not importable; gam_splines is an additive-spline "
            "GAM-equivalent (sklearn SplineTransformer + penalized binomial "
            "logistic), not pygam"
        )
    family_status["tabpfn"] = {
        "status": "skipped_recorded",
        "reason": (
            "not importable in pinned environment and no checkpoint/terms/"
            "privacy/provenance/resource review performed; no download attempted"
        ),
    }
    live_families = [f for f in families if family_status[f]["status"] == "available"]

    # --- cost ledger (B2): equal-compute caps are NOT implemented; see the
    # explicit deviation recorded in the returned "cost" block.  Families
    # differ in recorded cost; the comparison is equal-information and
    # equal-configuration-count, not equal-compute.
    cost_ledger: list[dict[str, Any]] = []

    def _cost(
        family: str, fold: str, stage: str, seconds: float, fits: int, note: str = ""
    ) -> None:
        cost_ledger.append(
            {
                "family": family,
                "fold": fold,
                "stage": stage,
                "wall_seconds": round(float(seconds), 3),
                "n_model_fits": int(fits),
                "note": note,
            }
        )

    seed_notes: dict[str, str] = {
        "logistic": "deterministic (L-BFGS from fixed start); no seed repeats",
        "gam_splines": "deterministic given spline knots/quantiles; no seed repeats",
        "hier_bayes": "deterministic MAP; Laplace reference seed 535 only",
        "lightgbm": (
            "single seed 535; at the configured settings (subsample/colsample "
            "defaults 1.0, no bagging frequency) fitting is deterministic "
            "given seed and data order"
        ),
        "xgboost": (
            "single seed 535; tree_method='hist' with subsample/colsample "
            "defaults 1.0, deterministic given seed and data order"
        ),
        "catboost": (
            "single seed 535, no repeats: CatBoost boosting is stochastic "
            "(random permutations) even at fixed seed settings in this "
            "configuration; recorded as a limitation"
        ),
        "mlp": (
            "outer dev fits average seeds 535/536/537 in logit space; "
            "inner selection single seed 535; stress single seed 535"
        ),
    }
    for _fam in live_families:
        family_status[_fam]["seeded_repeats"] = seed_notes.get(_fam, "")

    controls = _controls_from_features(rows, preds_555_candidate, preds_555_control)
    fold_data: dict[str, Any] = {}
    outer_preds: dict[str, dict[str, dict[tuple[str, str], float]]] = {}
    inner_selected_preds: dict[str, Any] = {}
    selected_configs: dict[str, Any] = {}
    for fold in DEV_FOLDS:
        inner_seasons = [
            s for s in sorted({r.season for r in rows}) if HISTORY_SEASONS[0] <= s < fold
        ]
        # 2019 itself has no earlier training season in the loader pin set,
        # so it can only be training history, never an inner target.
        inner_targets = [s for s in inner_seasons if s > HISTORY_SEASONS[0]]
        fold_out: dict[str, Any] = {"inner_seasons": inner_targets, "families": {}}
        outer_preds[str(fold)] = {}
        for fam in live_families:
            _t_inner = time.perf_counter()
            inner = season_block_inner(rows, fam, BASE_FEATURES, inner_targets)
            _cost(
                fam,
                str(fold),
                "inner_selection",
                time.perf_counter() - _t_inner,
                int(inner.get("n_fit_attempts") or 0),
                f"configs={len(CONFIG_GRIDS[fam])} inner_seasons={inner_targets}",
            )
            fold_out["families"][fam] = {
                "inner_status": inner["status"],
                "selected_config": inner["selected_config"],
                "scores": inner["scores"],
            }
            all_failures.extend(inner["failures"])
            if inner["selected_config"] is None:
                family_status.setdefault(fam, {})[f"fold_{fold}"] = "infeasible_no_valid_config"
                continue
            cfg = dict(CONFIG_GRIDS[fam])[inner["selected_config"]]
            selected_configs[f"{fold}:{fam}"] = {
                "config": inner["selected_config"],
                "params": {k: (list(v) if isinstance(v, tuple) else v) for k, v in cfg.items()},
                "inner_seasons": inner_targets,
            }
            inner_selected_preds[f"{fold}:{fam}"] = inner["selected_preds"]
            seeds: tuple[int, ...] = (535, 536, 537) if fam == "mlp" else (535,)
            preds, fails, meta = weekly_walk_forward(
                rows, fam, cfg, BASE_FEATURES, (fold,), seeds=seeds
            )
            all_failures.extend(fails)
            fold_out["families"][fam]["weekly_meta"] = meta
            _cost(
                fam,
                str(fold),
                "outer_weekly",
                float(meta.get("wall_seconds") or 0.0),
                int(meta.get("n_fit_attempts") or 0) * len(seeds),
                f"seeds={list(seeds)} fits_ok={meta.get('fits_ok')} fallbacks={meta.get('fallback_weeks')}",
            )
            outer_preds[str(fold)][fam] = preds
        # Player-role ablation at fixed learner + fixed selected config.
        for fam in ROLE_ABLATION_FAMILIES:
            if fam not in live_families or fam not in outer_preds[str(fold)]:
                continue
            cfg = dict(CONFIG_GRIDS[fam])[selected_configs[f"{fold}:{fam}"]["config"]]
            seeds = (535, 536, 537) if fam == "mlp" else (535,)
            preds, fails, meta = weekly_walk_forward(
                rows, fam, cfg, BASE_FEATURES + ROLE_FEATURES, (fold,), seeds=seeds
            )
            all_failures.extend(fails)
            _cost(
                f"{fam}_roles",
                str(fold),
                "outer_weekly_roles_ablation",
                float(meta.get("wall_seconds") or 0.0),
                int(meta.get("n_fit_attempts") or 0) * len(seeds),
                f"seeds={list(seeds)}",
            )
            outer_preds[str(fold)][f"{fam}_roles"] = preds
            fold_out["families"][f"{fam}_roles"] = {
                "ablation": "base_plus_roles_fixed_config",
                "weekly_meta": meta,
            }
        # Ensembles on inner out-of-fold base predictions.
        _t_ens = time.perf_counter()
        ens_preds = _ensemble_preds(
            rows=rows,
            fold=fold,
            inner_selected_preds=inner_selected_preds,
            outer_family_preds=outer_preds[str(fold)],
            live_families=live_families,
            failures=all_failures,
        )
        _cost(
            "ensembles",
            str(fold),
            "stacking",
            time.perf_counter() - _t_ens,
            2 if ens_preds else 0,
            f"arms={sorted(ens_preds)}",
        )
        outer_preds[str(fold)].update(ens_preds)
        fold_out["ensembles"] = sorted(ens_preds)
        fold_data[str(fold)] = fold_out

    challengers = sorted({name for fold_preds in outer_preds.values() for name in fold_preds})
    # Score dev scopes.
    scores: dict[str, Any] = {}
    pooled_preds: dict[str, dict[tuple[str, str], float]] = {}
    for arm in set(CONTROL_ARMS) | set(challengers):
        merged: dict[tuple[str, str], float] = {}
        for fold_key in outer_preds:
            merged.update(outer_preds[fold_key].get(arm, {}))
        for c in CONTROL_ARMS:
            if arm == c:
                merged.update(controls[c])
        pooled_preds[arm] = merged
    for fold in DEV_FOLDS:
        fold_rows = [r for r in _eligible(rows) if r.season == fold]
        fold_preds: dict[str, Any] = {}
        for arm in set(CONTROL_ARMS) | set(challengers):
            pm = outer_preds[str(fold)].get(arm)
            fold_preds[arm] = pm if pm is not None else controls.get(arm, {})
        scores[str(fold)] = score_scope(
            fold_rows, fold_preds, challengers, draws=bootstrap_draws, seed=BOOTSTRAP_SEED
        )
    pooled_rows = [r for r in _eligible(rows) if r.season in DEV_FOLDS]
    pooled = score_scope(
        pooled_rows, pooled_preds, challengers, draws=bootstrap_draws, seed=BOOTSTRAP_SEED
    )
    scores["pooled"] = pooled

    # B1: direct paired tree-vs-logit head-to-head at fixed information.
    _t_h2h = time.perf_counter()
    head_to_head: dict[str, Any] = {}
    for fold in DEV_FOLDS:
        fold_rows_h = [r for r in _eligible(rows) if r.season == fold]
        fold_preds_h: dict[str, Any] = {}
        for arm in set(CONTROL_ARMS) | set(challengers):
            pm = outer_preds[str(fold)].get(arm)
            fold_preds_h[arm] = pm if pm is not None else controls.get(arm, {})
        head_to_head[str(fold)] = head_to_head_contrasts(
            fold_rows_h, fold_preds_h, draws=bootstrap_draws, seed=BOOTSTRAP_SEED
        )
    head_to_head["pooled"] = head_to_head_contrasts(
        pooled_rows, pooled_preds, draws=bootstrap_draws, seed=BOOTSTRAP_SEED
    )
    _cost(
        "head_to_head",
        "pooled",
        "paired_contrasts",
        time.perf_counter() - _t_h2h,
        0,
        "4 declared pairs per scope, headline bootstrap only (no refits)",
    )

    # Calibration + slices (pooled) and per-fold slice tables for the
    # strongest pooled control vs each challenger (pooled slices drive gate).
    strongest_pooled = pooled["strongest_control"]
    slices_by_challenger: dict[str, Any] = {}
    for arm in challengers:
        slices_by_challenger[arm] = slice_report(
            pooled_rows, pooled_preds.get(arm, {}), pooled_preds.get(strongest_pooled, {})
        )
    gates: dict[str, Any] = {}
    for arm in challengers:
        gates[arm] = evaluate_gate(
            {k: scores[k] for k in ("2021", "2022")},
            pooled,
            arm,
            slices_by_challenger[arm],
        )
    passing = [a for a in challengers if gates[a]["pass"]]
    winner: str | None = None
    if passing:
        winner = min(
            passing,
            key=lambda a: float(pooled["arms"].get(a, {}).get("mae") or math.inf),
        )
    best_challenger: str | None = None
    if challengers:
        best_challenger = min(
            challengers,
            key=lambda a: float(pooled["arms"].get(a, {}).get("mae") or math.inf),
        )

    # Placebos (diagnostic, excluded from Holm by declaration).
    placebo_out: dict[str, Any] = {}
    if include_placebos and "lightgbm" in live_families:
        _t_pl = time.perf_counter()
        placebo_out = _run_placebos(
            rows,
            selected_configs,
            controls,
            all_failures,
            bootstrap_draws=bootstrap_draws,
        )
        _cost(
            "lightgbm_placebos",
            "pooled",
            "placebos",
            time.perf_counter() - _t_pl,
            int(placebo_out.get("_n_fit_attempts") or 0),
            "3 placebo transforms x 2 folds, weekly refits",
        )

    # Downstream single-channel transfer: gate winner when the gate passes,
    # otherwise the best pooled challenger labelled as a non-gate fallback.
    downstream_arm = winner if winner is not None else best_challenger
    downstream_source = (
        "gate_winner" if winner is not None else "best_challenger_fallback_not_gate_passed"
    )
    downstream: dict[str, Any] = {"status": "skipped"}
    if include_downstream and downstream_arm is not None and other_events is not None:
        _t_down = time.perf_counter()
        downstream = downstream_transfer(
            rows,
            {
                "strongest_control": pooled_preds.get(strongest_pooled, {}),
                "downstream_arm": pooled_preds.get(downstream_arm, {}),
                "ctrl_555_candidate": pooled_preds.get("ctrl_555_candidate", {}),
                "ctrl_555_control": pooled_preds.get("ctrl_555_control", {}),
            },
            other_events,
            arms=("downstream_arm", "strongest_control"),
            bootstrap_draws=bootstrap_draws,
        )
        _cost(
            "downstream_556",
            "pooled",
            "single_channel_transfer",
            time.perf_counter() - _t_down,
            0,
            f"arm={downstream_arm} source={downstream_source}",
        )
        downstream["best_challenger"] = best_challenger
        downstream["downstream_arm"] = downstream_arm
        downstream["downstream_arm_source"] = downstream_source
        downstream["strongest_pooled_control"] = strongest_pooled
        downstream["winner"] = winner
        ref = downstream_transfer(
            rows,
            {
                "ctrl_555_candidate": pooled_preds.get("ctrl_555_candidate", {}),
                "ctrl_555_control": pooled_preds.get("ctrl_555_control", {}),
            },
            other_events,
            arms=("ctrl_555_candidate", "ctrl_555_control"),
        )
        downstream["reference_555_candidate_vs_control"] = ref

    # Post-selection stress on exposed Gold/Silver (no tuning, no gate).
    stress: dict[str, Any] = {"status": "skipped"}
    if include_stress:
        stress = _run_stress(rows, controls, selected_configs, live_families, challengers)
        for rec in stress.get("cost") or []:
            _cost(
                str(rec["family"]),
                "stress",
                str(rec["stage"]),
                float(rec["wall_seconds"]),
                int(rec["n_model_fits"]),
                f"seasons={rec.get('seasons')}",
            )

    # Coverage funnel (dev schedules exact; other seasons paired counts).
    funnel: dict[str, Any] = {}
    for season in sorted({r.season for r in rows}):
        srows = [r for r in rows if r.season == season]
        entry: dict[str, Any] = {
            "paired_regular_rows": len(srows),
            "games": len({r.game_id for r in srows}),
            "pilot_present_rows": sum(1 for r in srows if r.pilot_present),
            "core_admitted_rows": sum(1 for r in srows if r.admitted),
        }
        if season in DEV_FOLDS:
            entry["scheduled_team_games"] = SCHEDULED_TEAM_GAMES_DEV
            entry["paired_rate_of_schedule"] = len(srows) / SCHEDULED_TEAM_GAMES_DEV
            entry["core_rate_of_schedule"] = entry["core_admitted_rows"] / SCHEDULED_TEAM_GAMES_DEV
        entry["supported_minus_core_rows"] = int(
            entry["paired_regular_rows"] - entry["core_admitted_rows"]
        )
        entry["tier_definitions"] = (
            "supported = paired regular-season rows with both box sides; "
            "core = both-sided #552 headline-admitted rows (true possessions "
            "both sides); pilot_present = pilot turnover/event counts present"
        )
        funnel[str(season)] = entry
    # Box-vs-event audit per season.
    box_event: dict[str, Any] = {}
    for season in sorted({r.season for r in rows}):
        diffs: list[int] = []
        for r in rows:
            if r.season != season:
                continue
            if (
                r.pilot_tov_live is not None
                and r.pilot_tov_dead is not None
                and r.pilot_tov_other is not None
                and r.events is not None
            ):
                diffs.append(r.pilot_tov_live + r.pilot_tov_dead + r.pilot_tov_other - r.events)
        box_event[str(season)] = {
            "team_games_compared": len(diffs),
            "mismatched_team_games": int(sum(1 for d in diffs if d != 0)),
            "sum_difference_pilot_minus_box": int(sum(diffs)),
            "sum_abs_difference": int(sum(abs(d) for d in diffs)),
        }

    # HB Laplace posterior checks on the pre-2022 training pool (selected
    # config for the 2022 fold) -- labelled approximation, not full sampling.
    hb_checks: dict[str, Any] = {"status": "skipped"}
    hb_cfg_name = (selected_configs.get("2022:hier_bayes") or {}).get("config")
    if hb_cfg_name:
        cfg = dict(CONFIG_GRIDS["hier_bayes"])[hb_cfg_name]
        train_pool = [r for r in _eligible(rows) if r.season < 2022]
        try:
            hb_checks = hb_posterior_checks(train_pool, cfg)
            hb_checks["config"] = hb_cfg_name
            hb_checks["train_pool"] = "seasons_before_2022"
        except Exception as exc:
            hb_checks = {"status": "failed", "error": f"{type(exc).__name__}: {exc}"[:400]}
            all_failures.append(
                {"family": "hier_bayes", "stage": "posterior_checks", "error": hb_checks["error"]}
            )

    verdict = {
        "winner": winner,
        "gate_passing_challengers": passing,
        "best_challenger_by_pooled_mae": best_challenger,
        "stop_rule": (
            "no valid gain over the strongest matched control ends expansion"
            if winner is None
            else "winner recorded for a later cycle; this methods comparison "
            "is independent of the first integrated selection (#648)"
        ),
        "holm_families": {
            "scopes": ["fold_2021", "fold_2022", "pooled"],
            "challengers_per_scope": challengers,
            "strongest_control_rule": "min pooled/scope MAE among prespecified control arms",
            "controls": list(CONTROL_ARMS),
            "placebos_excluded_reason": "null diagnostics are not candidate arms",
            "head_to_head_family": (
                "separate declared family per scope: 4 tree-vs-logit pairs "
                "(see head_to_head_trees_vs_logit)"
            ),
        },
    }
    by_family_cost: dict[str, Any] = {}
    for rec in cost_ledger:
        cell = by_family_cost.setdefault(
            rec["family"], {"wall_seconds": 0.0, "n_model_fits": 0, "records": 0}
        )
        cell["wall_seconds"] = round(float(cell["wall_seconds"]) + float(rec["wall_seconds"]), 3)
        cell["n_model_fits"] = int(cell["n_model_fits"]) + int(rec["n_model_fits"])
        cell["records"] = int(cell["records"]) + 1
    cost_block: dict[str, Any] = {
        "cost_cap_status": (
            "NOT_IMPLEMENTED_DEVIATION: no equal-compute cap exists in this "
            "benchmark; families differ in recorded cost. The comparison is "
            "equal-information and equal-configuration-count (<=6 per "
            "family), not equal-compute. Per-family/per-fold/stage wall "
            "time and model-fit counts are recorded in the ledger below."
        ),
        "ledger": cost_ledger,
        "by_family_totals": by_family_cost,
        "total_timed_seconds": round(float(sum(float(r["wall_seconds"]) for r in cost_ledger)), 3),
        "seeded_repeats": seed_notes,
    }
    return {
        "version": VERSION,
        "evidence_label": EVIDENCE_LABEL,
        "runtime_seconds": float(time.perf_counter() - started),
        "library_availability": availability,
        "family_status": family_status,
        "selected_configs": selected_configs,
        "failures": all_failures,
        "n_failures": len(all_failures),
        "coverage_funnel": funnel,
        "box_vs_event_audit": box_event,
        "fold_inner_and_weekly": fold_data,
        "scores": scores,
        "head_to_head_trees_vs_logit": head_to_head,
        "cost": cost_block,
        "slices_pooled_vs_strongest": slices_by_challenger,
        "gates": gates,
        "verdict": verdict,
        "placebos": placebo_out,
        "downstream": downstream,
        "stress_gold_silver_exposed": stress,
        "hier_bayes_posterior_checks": hb_checks,
        "limits": [
            "inner selection is season-block (not weekly) validation on "
            "strictly earlier seasons; outer weekly refits freeze the config",
            "gam_splines is a GAM-equivalent spline model, not pygam (absent)",
            "hier_bayes is MAP with a Laplace predictive reference, not full posterior sampling",
            "tree/MLP target is the logit rate with exposure weights (grouped-rate regression)",
            "player-role features are trailing-minute-weighted from earlier box logs, not a minutes model",
            "no equal-compute cap: recorded per-family costs differ (see cost block); "
            "comparison is equal-information/equal-config-count, not equal-compute",
            "CatBoost is single-seed stochastic in this configuration (no repeats); "
            "LightGBM/XGBoost deterministic at configured settings; MLP outer averaged over 3 seeds",
            "historical clocks are retrospective date proxies (Eastern midnight origin)",
            "downstream other-event pilot-only channels sit at #555 control forecasts from box-derived channels plus frozen priors where the lightweight loader does not read FT classes; identical across arms",
        ],
    }


def _ensemble_preds(
    *,
    rows: Sequence[TurnoverRow],
    fold: int,
    inner_selected_preds: Mapping[str, Any],
    outer_family_preds: Mapping[str, Mapping[tuple[str, str], float]],
    live_families: Sequence[str],
    failures: list[dict[str, Any]],
) -> dict[str, dict[tuple[str, str], float]]:
    out: dict[str, dict[tuple[str, str], float]] = {}
    fams = [f for f in live_families if f in outer_family_preds]
    if len(fams) < 2:
        failures.append({"family": "ensemble", "fold": fold, "error": "fewer than 2 base families"})
        return out
    # Simple logit average.
    avg: dict[tuple[str, str], float] = {}
    for key in outer_family_preds[fams[0]]:
        vals = [
            logit(clip_prob(outer_family_preds[f][key]))
            for f in fams
            if key in outer_family_preds[f]
        ]
        if vals:
            avg[key] = clip_prob(sigmoid(float(np.mean(vals))))
    out["ensemble_average"] = avg
    # Inner OOF training rows for stacking (strictly pre-fold seasons).
    inner_keys: set[tuple[str, str]] | None = None
    inner_maps: dict[str, Mapping[tuple[str, str], float]] = {}
    for fam in fams:
        pm = inner_selected_preds.get(f"{fold}:{fam}") or {}
        inner_maps[fam] = pm
        ks = set(pm)
        inner_keys = ks if inner_keys is None else (inner_keys & ks)
    if not inner_keys:
        failures.append({"family": "stacking", "fold": fold, "error": "no inner OOF keys"})
        return out
    row_by_key = {r.key: r for r in _eligible(rows)}
    train_rows = [row_by_key[k] for k in sorted(inner_keys) if k in row_by_key]
    if len(train_rows) < 200:
        failures.append({"family": "stacking", "fold": fold, "error": "inner OOF too small"})
        return out

    def stack_features(
        preds_map: Mapping[str, Mapping[tuple[str, str], float]], keys: Sequence[tuple[str, str]]
    ) -> FloatArray:
        return np.array(
            [[logit(clip_prob(preds_map[f][k])) for f in fams] for k in keys],
            dtype=np.float64,
        )

    x_tr = stack_features(inner_maps, [r.key for r in train_rows])
    ev = np.array([r.events or 0 for r in train_rows], dtype=np.int64)
    tr = np.array([r.trials or 0 for r in train_rows], dtype=np.int64)
    test_keys = sorted(outer_family_preds[fams[0]])
    test_keys = [k for k in test_keys if all(k in outer_family_preds[f] for f in fams)]
    x_te = stack_features(outer_family_preds, test_keys)
    # Ridge binomial stacking (fixed lambda=100 on standardized logits).
    try:
        stats = _standardizer_fit(x_tr)
        xs_tr = np.column_stack([np.ones(len(train_rows)), _standardizer_apply(x_tr, stats)])
        xs_te = np.column_stack([np.ones(len(test_keys)), _standardizer_apply(x_te, stats)])
        penalty = np.full(xs_tr.shape[1], 100.0)
        penalty[0] = 0.0
        beta = _fit_binomial_logistic(xs_tr, ev, tr, penalty)
        pp = _predict_logistic(xs_te, beta)
        out["stack_ridge"] = {k: float(v) for k, v in zip(test_keys, pp, strict=True)}
    except Exception as exc:
        failures.append(
            {"family": "stack_ridge", "fold": fold, "error": f"{type(exc).__name__}: {exc}"[:400]}
        )
    # Nonlinear stacker: shallow LightGBM on the same inner predictions.
    try:
        from lightgbm import LGBMRegressor

        z_tr = np.array(
            [logit(clip_prob(r.rate or PRIOR_TOV_RATE)) for r in train_rows], dtype=np.float64
        )
        model = LGBMRegressor(
            n_estimators=200,
            learning_rate=0.05,
            num_leaves=7,
            min_child_samples=50,
            reg_lambda=5.0,
            random_state=535,
            n_jobs=2,
            verbose=-1,
        )
        model.fit(x_tr, z_tr, sample_weight=tr.astype(np.float64))
        pred_z = np.asarray(model.predict(x_te), dtype=np.float64)
        pp2 = 1.0 / (1.0 + np.exp(-np.clip(pred_z, -35.0, 35.0)))
        out["ensemble_nonlinear"] = {
            k: float(clip_prob(float(v))) for k, v in zip(test_keys, pp2, strict=True)
        }
    except Exception as exc:
        failures.append(
            {
                "family": "ensemble_nonlinear",
                "fold": fold,
                "error": f"{type(exc).__name__}: {exc}"[:400],
            }
        )
    return out


def _run_placebos(
    rows: Sequence[TurnoverRow],
    selected_configs: Mapping[str, Any],
    controls: Mapping[str, Mapping[tuple[str, str], float]],
    failures: list[dict[str, Any]],
    *,
    bootstrap_draws: int,
) -> dict[str, Any]:
    """Factorial LightGBM placebos (diagnostic; excluded from Holm families).

    Each placebo keeps the fold's selected LightGBM configuration and the
    weekly protocol, but destroys one ingredient: feature recency
    (time-shifted by 10 team-games), the label-feature link (within-pool
    label shuffle), or feature availability (30% random missingness).
    """
    out: dict[str, Any] = {}
    n_fit_attempts_total = 0
    transforms: dict[str, TrainTransform] = {
        "placebo_time_shift_lgbm": make_time_shift_transform(rows, shift=10),
        "placebo_label_shuffle_lgbm": make_label_shuffle_transform(seed=535),
        "placebo_missingness_lgbm": make_missingness_transform(BASE_FEATURES, rate=0.30, seed=535),
    }
    for fold in DEV_FOLDS:
        sel = selected_configs.get(f"{fold}:lightgbm")
        if not sel:
            out[str(fold)] = {"status": "no_selected_lightgbm_config"}
            continue
        cfg = dict(CONFIG_GRIDS["lightgbm"])[sel["config"]]
        fold_preds: dict[str, Mapping[tuple[str, str], float]] = {
            c: controls[c] for c in CONTROL_ARMS
        }
        for name, tf in transforms.items():
            preds, fails, meta = weekly_walk_forward(
                rows, "lightgbm", cfg, BASE_FEATURES, (fold,), seeds=(535,), transform=tf
            )
            failures.extend(fails)
            fold_preds[name] = preds
            n_fit_attempts_total += int(meta.get("n_fit_attempts") or 0)
            out[f"{name}_meta_{fold}"] = meta
        fold_rows = [r for r in _eligible(rows) if r.season == fold]
        scored = score_scope(
            fold_rows, fold_preds, list(transforms), draws=bootstrap_draws, seed=BOOTSTRAP_SEED
        )
        out[str(fold)] = {
            "status": "ok",
            "strongest_control": scored["strongest_control"],
            "contrasts": scored["contrasts"],
            "mae_by_arm": {
                a: scored["arms"][a].get("mae")
                for a in list(transforms) + [scored["strongest_control"]]
            },
            "expectations_by_placebo": {
                "placebo_label_shuffle_lgbm": (
                    "destroys the feature-label link: delta vs strongest "
                    "control should be >= 0 (no genuine gain) if signal is real"
                ),
                "placebo_time_shift_lgbm": (
                    "stale 10-game-old features: should degrade toward the "
                    "control but need not reach zero gain, because trailing "
                    "team identity persists in stale features; not a null"
                ),
                "placebo_missingness_lgbm": (
                    "30% random feature dropout: should degrade, but partial "
                    "retention is compatible with genuine signal under "
                    "feature redundancy across trailing horizons; not a null"
                ),
            },
        }
    out["_n_fit_attempts"] = int(n_fit_attempts_total)
    return out


def _run_stress(
    rows: Sequence[TurnoverRow],
    controls: Mapping[str, Mapping[tuple[str, str], float]],
    selected_configs: Mapping[str, Any],
    live_families: Sequence[str],
    challengers: Sequence[str],
) -> dict[str, Any]:
    stress_rows = [r for r in rows if r.season in STRESS_SEASONS]
    if not stress_rows:
        return {"status": "no_stress_rows_loaded"}
    preds_by_arm: dict[str, dict[tuple[str, str], float]] = {
        c: dict(controls[c]) for c in CONTROL_ARMS
    }
    stress_cost: list[dict[str, Any]] = []
    for fam in live_families:
        sel = selected_configs.get(f"2022:{fam}")
        if not sel:
            preds_by_arm[fam] = {}
            continue
        cfg = dict(CONFIG_GRIDS[fam])[sel["config"]]
        # Single-seed stress: recorded cost asymmetry (see cost block in
        # run_benchmark); no equal-compute cap exists in this benchmark.
        seeds: tuple[int, ...] = (535,)
        preds, _fails, _meta = weekly_walk_forward(
            rows, fam, cfg, BASE_FEATURES, STRESS_SEASONS, seeds=seeds, dev_fail_closed=False
        )
        stress_cost.append(
            {
                "family": fam,
                "stage": "post_selection_stress_weekly",
                "wall_seconds": round(float(_meta.get("wall_seconds") or 0.0), 3),
                "n_model_fits": int(_meta.get("n_fit_attempts") or 0) * len(seeds),
                "seasons": list(STRESS_SEASONS),
            }
        )
        preds_by_arm[fam] = preds
    scopes: dict[str, Any] = {}
    for name, seasons in (
        ("gold_2023_24", (2023,)),
        ("gold_2024_25", (2024,)),
        ("gold_pooled", (2023, 2024)),
        ("silver_2025_26", (2025,)),
    ):
        srows = [r for r in _eligible(rows) if r.season in seasons]
        arms_out = {
            arm: _arm_metrics(srows, preds_by_arm.get(arm, {}), arm)
            for arm in set(CONTROL_ARMS) | set(live_families)
        }
        scopes[name] = {"n_eligible": len(srows), "arms": arms_out}
    return {
        "status": "exposed_post_selection_stress_only_excluded_from_gates_and_holm",
        "config_source": "2022 dev-fold selected configuration per family, frozen",
        "mlp_seeds": (
            "single seed 535 in stress (dev outer averaged 535/536/537); "
            "recorded as a cost asymmetry, there is no equal-compute cap"
        ),
        "cost": stress_cost,
        "challengers_in_dev": list(challengers),
        "scopes": scopes,
    }


# --- evidence writing / CLI ----------------------------------------------------------


def write_evidence_json(path: Path, payload: Mapping[str, Any]) -> None:
    """Exclusive-create JSON write; refuses overwrite (fail-closed)."""
    if path.exists():
        raise FileExistsError(f"refusing to overwrite evidence: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2, sort_keys=True, allow_nan=False)
        handle.write("\n")


def _peak_mb() -> float | None:
    try:
        return float(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss) / 2**20
    except (ValueError, OSError):
        return None


def _module_sha256() -> dict[str, str]:
    here = Path(__file__).resolve()
    files = {
        "m12_turnover_benchmark": here,
        "m12_panels": here.parent / "m12_panels.py",
        "m12_events": here.parents[1] / "models" / "m12_events.py",
        "pace_four_factors": here.parents[1] / "data" / "pace_four_factors.py",
        "m12_team_counts": here.parents[1] / "models" / "m12_team_counts.py",
        "m12_team": here.parents[1] / "models" / "m12_team.py",
    }
    return {name: _sha256_file(path) for name, path in files.items() if path.exists()}


def step0_reproduction(event_rows: Sequence[Any], forecasts: Sequence[Any]) -> dict[str, Any]:
    """Exact #555 tov_rate reproduction on the 2019-2022 pin subset."""
    from bil.models.m12_events import score_forecasts

    rows_dev = [r for r in event_rows if r.season_start_year <= 2022]
    fc_dev = [f for f in forecasts if f.season_start_year <= 2022]
    scored = score_forecasts(rows_dev, fc_dev, draws=BOOTSTRAP_DRAWS, seed=BOOTSTRAP_SEED)
    out: dict[str, Any] = {
        "method": (
            "scripts/m12_events_evidence.py semantics via "
            "bil.models.m12_events.score_forecasts on loaded rows "
            "seasons 2019-2022 (lightweight pilot turnover loader; the "
            "tov_rate channel uses box TOV / true possessions only)"
        ),
        "folds": {},
    }
    tol = 2e-6
    for year, fold_name in ((2021, "fold_2021_22"), (2022, "fold_2022_23")):
        item = scored["folds"][fold_name]["channels"]["tov_rate"]
        pub = PUBLISHED_555_TOV[str(year)]
        checks = {
            "n_scored": int(item["rows_scored"]) == int(pub["n_scored"]),
            "paired_delta_mae": abs(
                float(item["paired_delta_mae"]) - float(pub["paired_delta_mae"])
            )
            <= tol,
            "mae_candidate": abs(float(item["mae_rate_candidate"]) - float(pub["mae_candidate"]))
            <= tol,
            "mae_control": abs(float(item["mae_rate_control"]) - float(pub["mae_control"])) <= tol,
            "paired_week_ci95": bool(item["paired_week_ci95"])
            and abs(float(item["paired_week_ci95"][0]) - float(pub["paired_week_ci95"][0])) <= tol
            and abs(float(item["paired_week_ci95"][1]) - float(pub["paired_week_ci95"][1])) <= tol,
        }
        out["folds"][fold_name] = {
            "n_scored": int(item["rows_scored"]),
            "paired_delta_mae": float(item["paired_delta_mae"]),
            "paired_week_ci95": item["paired_week_ci95"],
            "mae_candidate": float(item["mae_rate_candidate"]),
            "mae_control": float(item["mae_rate_control"]),
            "logloss_candidate": float(item["logloss_per_trial_candidate"]),
            "logloss_control": float(item["logloss_per_trial_control"]),
            "published": pub,
            "checks": checks,
        }
        if not all(checks.values()):
            raise ValueError(f"STEP-0 #555 reproduction drift in {fold_name}: {checks}")
    out["status"] = "reproduced_exact_within_2e-6"
    return out


def pilot_audit_matches(got: Mapping[str, Any], pub: Mapping[str, int]) -> bool:
    """Exact STEP-0 pilot-audit comparison (zero is a real value, not missing)."""

    def _int_or_none(value: Any) -> int | None:
        return None if value is None else int(value)

    return (
        _int_or_none(got.get("team_games_compared")) == int(pub["team_games"])
        and _int_or_none(got.get("mismatched_team_games")) == int(pub["mismatched_team_games"])
        and _int_or_none(got.get("sum_difference_pilot_minus_box")) == int(pub["sum_difference"])
    )


def run_evidence(
    *,
    data_root: Path,
    output: Path,
    bootstrap_draws: int = BOOTSTRAP_DRAWS,
    include_stress: bool = True,
    include_placebos: bool = True,
) -> dict[str, Any]:
    if output.exists():
        raise FileExistsError(f"refusing to overwrite evidence: {output}")
    started = time.perf_counter()
    rows, event_rows, forecasts, loader_audit = load_seasons(data_root)
    step0 = step0_reproduction(event_rows, forecasts)
    preds_555_candidate: dict[tuple[str, str], float] = {}
    preds_555_control: dict[tuple[str, str], float] = {}
    other_events: dict[tuple[str, str], dict[str, float]] = {}
    for fc in forecasts:
        key = (fc.game_id, fc.team_id)
        preds_555_candidate[key] = float(fc.candidate("tov_rate"))
        preds_555_control[key] = float(fc.control("tov_rate"))
        other_events[key] = {
            ch: float(fc.control(ch))
            for ch in (
                "ft_rate",
                "ft_conversion",
                "shooting_foul_trips_per_fga",
                "and_one_per_fga",
                "orb_given_reboundable_miss",
            )
        }
    benchmark = run_benchmark(
        rows,
        preds_555_candidate,
        preds_555_control,
        other_events,
        bootstrap_draws=bootstrap_draws,
        include_placebos=include_placebos,
        include_downstream=True,
        include_stress=include_stress,
    )
    # Box-vs-event pilot audit check against STEP-0 for dev seasons.
    audit_checks: dict[str, Any] = {}
    for year in ("2021", "2022"):
        got = benchmark["box_vs_event_audit"].get(year, {})
        pub = PUBLISHED_PILOT_TOV_AUDIT[year]
        ok = pilot_audit_matches(got, pub)
        audit_checks[year] = {"recomputed": got, "published_step0": pub, "match": bool(ok)}
    if not all(v["match"] for v in audit_checks.values()):
        raise ValueError(f"pilot box-vs-event audit drift vs STEP-0: {audit_checks}")
    evidence: dict[str, Any] = {
        "version": VERSION,
        "evidence_label": EVIDENCE_LABEL,
        "runtime_seconds": float(time.perf_counter() - started),
        "peak_rss_mib_approx": _peak_mb(),
        "module_sha256": _module_sha256(),
        "loader_audit": loader_audit,
        "step0_reproduction_555": step0,
        "pilot_tov_audit_checks": audit_checks,
        "benchmark": benchmark,
    }
    write_evidence_json(output, evidence)
    result = dict(evidence)
    result["output"] = str(output)
    result["output_sha256"] = _sha256_file(output)
    return result


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="M12 turnover ML benchmark (#640)")
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--bootstrap-draws", type=int, default=BOOTSTRAP_DRAWS)
    parser.add_argument("--no-stress", action="store_true")
    parser.add_argument("--no-placebos", action="store_true")
    args = parser.parse_args(argv)
    repo = Path(__file__).resolve().parents[3]
    try:
        args.output.resolve().relative_to(repo.resolve())
    except ValueError:
        pass
    else:
        raise SystemExit(f"output must stay outside the repository: {args.output}")
    if args.output.exists():
        raise SystemExit(f"refusing to overwrite evidence: {args.output}")
    out = run_evidence(
        data_root=args.data_root,
        output=args.output,
        bootstrap_draws=int(args.bootstrap_draws),
        include_stress=not args.no_stress,
        include_placebos=not args.no_placebos,
    )
    verdict = out["benchmark"]["verdict"]
    print(
        json.dumps(
            {
                "output": out["output"],
                "output_sha256": out["output_sha256"],
                "winner": verdict.get("winner"),
                "best_challenger": verdict.get("best_challenger_by_pooled_mae"),
                "n_failures": out["benchmark"].get("n_failures"),
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
