"""Daily offensive/defensive impact: #546 skill priors plus prior-centered RAPM (#548).

Scheme (see ``docs/research/m12-impact-issue-548.md`` for the full note):

* Separate offensive and defensive statistical priors map #546 daily skill
  states (the candidate arm before the 2023-07-01 selection cutoff, the
  dev-selected arm on/after it) to independent chronological targets: the
  zero-prior RAPM effects of earlier *prior-fit* seasons, fitted with the
  repo SPM linear-prior method (``bil.models.spm.fit_prior``).
* For an evaluation season ``Y`` the prior-fit seasons are ``<= Y-3`` and the
  on-court residual training window starts at season ``Y-2``.  The two label
  sets are disjoint by construction (asserted), so no game's possessions both
  train a prior and train the residual it centers.  Evaluation outcomes
  (Gold 2023-24/2024-25, Silver 2025-26) train neither.
* Residuals are fit with the fixed #547/#484 solver settings (unit weights,
  fractional split-ledger exposures, offense/defense ridges 4000/8000) on
  ``y_raw - prior_offset`` where ``y_raw`` is the raw (unadjusted) control
  target chosen by #547 (``choose_for_548`` -> ``raw``).  The residual is
  refreshed weekly (first game date of each Eastern week in the eval season,
  expanding window); the prior part refreshes daily at each origin.
* Each side is recentered once per checkpoint with disclosed residual-window
  exposure weights (static per checkpoint, not over a shifting daily
  universe -- the #403 lesson).  The scoring intercept is preserved as a
  separate field adjusted by ``+5*c_off - 5*c_def`` so possession predictions
  are unchanged by centering.  Player totals follow the verified #346
  contract (``m11-benchmark-protocol.md``: ``total_impact = o_impact +
  d_impact``; ``m12-contract.md``: net = sum): ``net = off + def`` exactly,
  with the intercept carried separately, never added to a player total.
* Held-back channels ``ft_pct`` and ``stl_per_36`` (dev cold-coverage
  failures in #546) never enter either prior as supported inputs.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import resource
import sys
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Protocol

import numpy as np
from numpy.typing import NDArray
from scipy.sparse import csr_matrix  # type: ignore[import-untyped]

from bil.data.player_identity import AgeRecord
from bil.models.m12_luck import (
    LuckConfig,
    _load_season,
    arm_metrics,
    build_fractional_design,
    fit_effects,
    paired_contrast,
    predict_effects,
    validate_segment_shares,
)
from bil.models.m12_skills import (
    CHANNELS,
    SELECTION_CUTOFF,
    UNCERTAINTY_DEV_SUPPORTED,
    UNCERTAINTY_HOLDBACK,
    ChannelParams,
    PlayerDailyState,
    PlayerGame,
    SkillsConfig,
    WalkEngine,
    arm_from_recommendation,
    fit_params,
    iter_walk_evaluations,
    load_ages,
    load_player_games,
    score_targets,
    season_of_date,
    selection_table,
)
from bil.models.m12_skills import (
    FEATURE_BY_CODE as SKILL_FEATURE_BY_CODE,
)
from bil.models.spm import MIN_POSSESSIONS as SPM_MIN_POSSESSIONS
from bil.models.spm import RIDGE as SPM_RIDGE
from bil.models.spm import LinearPrior, fit_prior

VERSION = "m12-impact-issue-548-v1"
EVIDENCE_LABEL = "retrospective_proxy_development"
BOOTSTRAP_DRAWS = 10_000
BOOTSTRAP_SEED = 535
LINEUP_SIZE = 5
OFFENSE_RIDGE = 4000.0
DEFENSE_RIDGE = 8000.0
HELD_BACK_CHANNELS = ("ft_pct", "stl_per_36")
CHART_OFFENSE_CHANNELS = ("rim_pct", "midrange_pct", "rim_share", "midrange_share")
PRIOR_WEIGHT_SCALE = 1000.0  # SPM weights: exposure / (exposure + 1000)

ChannelSide = str


def _channel_side(name: str) -> ChannelSide:
    """Canonical side: box FEATURES group, chart-zone channels are offense."""
    spec = next(c for c in CHANNELS if c.name == name)
    if spec.box_code is not None:
        return str(SKILL_FEATURE_BY_CODE[spec.box_code].group)
    return "offense"


CHANNEL_NAMES: tuple[str, ...] = tuple(c.name for c in CHANNELS)
CHANNEL_INDEX: dict[str, int] = {name: i for i, name in enumerate(CHANNEL_NAMES)}
OFFENSE_CHANNELS: tuple[str, ...] = tuple(
    name
    for name in CHANNEL_NAMES
    if _channel_side(name) == "offense" and name not in HELD_BACK_CHANNELS
)
DEFENSE_CHANNELS: tuple[str, ...] = tuple(
    name
    for name in CHANNEL_NAMES
    if _channel_side(name) == "defense" and name not in HELD_BACK_CHANNELS
)
INCLUDED_CHANNELS: tuple[str, ...] = OFFENSE_CHANNELS + DEFENSE_CHANNELS
OFFENSE_FEATURE_INDICES: tuple[int, ...] = tuple(CHANNEL_INDEX[n] for n in OFFENSE_CHANNELS)
DEFENSE_FEATURE_INDICES: tuple[int, ...] = tuple(CHANNEL_INDEX[n] for n in DEFENSE_CHANNELS)


def channel_inclusion_table() -> list[dict[str, Any]]:
    """Per-channel disposition in the priors (fixed exclusion; see module docstring)."""
    rows: list[dict[str, Any]] = []
    for name in CHANNEL_NAMES:
        side = _channel_side(name)
        held = name in HELD_BACK_CHANNELS
        rows.append(
            {
                "channel": name,
                "side": side,
                "included": not held,
                "disposition": (
                    "excluded_held_back_uncertified" if held else f"included_in_{side}_prior"
                ),
                "reason": (
                    "dev cold-start predictive coverage below nominal 0.90 in #546 "
                    "(ft_pct 0.850, stl_per_36 0.897); SD uncertified, excluded as a "
                    "supported prior input in every fold"
                    if held
                    else "canonical FEATURES group (chart zones are offense shooting)"
                ),
            }
        )
    return rows


@dataclass(frozen=True)
class ImpactConfig:
    """Frozen solver/prior rules. Defaults are the #547 fixed settings."""

    offense_ridge: float = OFFENSE_RIDGE
    defense_ridge: float = DEFENSE_RIDGE
    prior_min_possessions: int = SPM_MIN_POSSESSIONS
    prior_weight_scale: float = PRIOR_WEIGHT_SCALE
    bootstrap_draws: int = BOOTSTRAP_DRAWS
    bootstrap_seed: int = BOOTSTRAP_SEED
    selection_cutoff: date = SELECTION_CUTOFF

    def luck_config(self) -> LuckConfig:
        return LuckConfig(offense_ridge=self.offense_ridge, defense_ridge=self.defense_ridge)


def monday_week_ord(day_ord: int) -> int:
    return day_ord - date.fromordinal(day_ord).weekday()


# --- skill features ----------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SkillFeatures:
    """Arm-resolved #546 rates/SDs for one player at one origin (17 channels)."""

    player_id: str
    origin: date
    season: int
    rates: tuple[float | None, ...]
    sds: tuple[float | None, ...]
    fallbacks: tuple[bool, ...]
    league_rates: tuple[float | None, ...]
    covered_games: tuple[int, ...]
    prior_appearances: int
    last_prior_team_id: str | None
    in_prior_evidence_universe: bool
    arm_status: str  # selected_post_cutoff | candidate_provisional_pre_cutoff


def extract_skill_features(
    state: PlayerDailyState,
    *,
    selection_map: Mapping[str, str] | None = None,
    selection_cutoff: date = SELECTION_CUTOFF,
) -> SkillFeatures:
    """Resolve the admissible arm per channel at ``state.origin_date``.

    Before the selection cutoff the dev-selected arm is inadmissible: the
    candidate arm (whose half-life/k were fitted on 2019-20 only) is used and
    labelled provisional, whatever map the caller supplies.  On/after the
    cutoff the supplied selection map governs (candidate if none supplied).
    """
    origin = state.origin_date
    post = origin >= selection_cutoff
    rates: list[float | None] = []
    sds: list[float | None] = []
    fallbacks: list[bool] = []
    league: list[float | None] = []
    covered: list[int] = []
    for name in CHANNEL_NAMES:
        chan = state.channel(name)
        arm_name = "candidate_decay_shrunk"
        if post and selection_map is not None:
            arm_name = selection_map.get(name, "candidate_decay_shrunk")
        arm = chan.arm(arm_name)
        rates.append(arm.rate)
        sds.append(arm.sd)
        fallbacks.append(bool(arm.fallback))
        league.append(chan.league_rate)
        covered.append(int(chan.covered_games))
    return SkillFeatures(
        player_id=str(state.player_id),
        origin=origin,
        season=int(state.season_start_year),
        rates=tuple(rates),
        sds=tuple(sds),
        fallbacks=tuple(fallbacks),
        league_rates=tuple(league),
        covered_games=tuple(covered),
        prior_appearances=int(state.prior_appearances),
        last_prior_team_id=state.last_prior_team_id,
        in_prior_evidence_universe=bool(state.in_prior_evidence_universe),
        arm_status=(
            "selected_post_cutoff"
            if post and selection_map is not None
            else (
                "candidate_provisional_pre_cutoff"
                if not post
                else "candidate_no_selection_supplied_post_cutoff"
            )
        ),
    )


def feature_matrix(features: Sequence[SkillFeatures]) -> NDArray[np.float64]:
    out = np.full((len(features), len(CHANNEL_NAMES)), np.nan, dtype=np.float64)
    for i, item in enumerate(features):
        for j, value in enumerate(item.rates):
            if value is not None:
                out[i, j] = float(value)
    return out


def sd_matrix(features: Sequence[SkillFeatures]) -> NDArray[np.float64]:
    out = np.full((len(features), len(CHANNEL_NAMES)), np.nan, dtype=np.float64)
    for i, item in enumerate(features):
        for j, value in enumerate(item.sds):
            if value is not None:
                out[i, j] = float(value)
    return out


def supported_channel_mask(
    origin: date,
    uncertainty_map: Mapping[str, str] | None,
    config: ImpactConfig | None = None,
) -> NDArray[np.bool_]:
    """Per-channel SD-support mask: post-cutoff, dev-supported, not held back."""
    cfg = config or ImpactConfig()
    mask = np.zeros(len(CHANNEL_NAMES), dtype=bool)
    if origin < cfg.selection_cutoff:
        return mask
    for name in CHANNEL_NAMES:
        if name in HELD_BACK_CHANNELS or name not in INCLUDED_CHANNELS:
            continue
        status = uncertainty_map.get(name) if uncertainty_map is not None else None
        if status is None or status == UNCERTAINTY_DEV_SUPPORTED:
            mask[CHANNEL_INDEX[name]] = True
    return mask


def prior_feature_variance(
    model: LinearPrior,
    sds: NDArray[np.float64],
    supported_mask: NDArray[np.bool_],
) -> NDArray[np.float64]:
    """Propagate skill SDs through a linear prior: sum_j (coef_j/scale_j)^2 sd_j^2.

    Only channels both in the model and in ``supported_mask`` contribute;
    missing SDs contribute zero (flagged via fallback fields by callers).
    """
    if sds.ndim != 2 or sds.shape[0] == 0:
        return np.zeros(sds.shape[0] if sds.ndim >= 1 else 0, dtype=np.float64)
    idx = np.array(model.features, dtype=np.int64)
    coef_scaled = np.asarray(model.coefficients, dtype=np.float64) / np.asarray(
        model.scale, dtype=np.float64
    )
    use = supported_mask[idx]
    sub = np.where(np.isfinite(sds[:, idx]), sds[:, idx], 0.0)
    contrib = np.where(use[None, :], (coef_scaled[None, :] ** 2) * (sub**2), 0.0)
    return np.sum(contrib, axis=1)


# --- prior models ------------------------------------------------------------


@dataclass(frozen=True)
class PriorExample:
    player_id: int
    features: NDArray[np.float64]  # (17,) in CHANNEL_NAMES order, NaN = missing
    target_off: float
    target_def: float
    exposure_off: float
    exposure_def: float
    prior_appearances: int = 1
    season: int = 0  # prior-fit target season (fold membership)


@dataclass(frozen=True)
class PriorFit:
    off_model: LinearPrior
    def_model: LinearPrior
    off_training_mse: float
    def_training_mse: float
    n_off: int
    n_def: int
    diagnostics: dict[str, Any] = field(default_factory=dict)


def _prior_weights(exposure: NDArray[np.float64], scale: float) -> NDArray[np.float64]:
    return exposure / (exposure + scale)


def fit_separate_priors(
    examples: Sequence[PriorExample], config: ImpactConfig | None = None
) -> PriorFit:
    """Fit separate off/def SPM linear priors on disjoint-season targets.

    Training rules (frozen, SPM): one row per player-season with prior
    appearances > 0 and side exposure >= ``prior_min_possessions``; weights
    ``exposure/(exposure+1000)`` per side; standardized ridge ``fit_prior``
    (RIDGE 0.05, unpenalized intercept).  Held-back channels are absent from
    both feature index sets, so their values can never influence predictions.
    """
    cfg = config or ImpactConfig()

    def build(side: str) -> tuple[LinearPrior, float, int, dict[str, Any]]:
        if side == "offense":
            idxs = OFFENSE_FEATURE_INDICES
            names = OFFENSE_CHANNELS
            rows = [
                e
                for e in examples
                if e.prior_appearances > 0
                and e.exposure_off >= cfg.prior_min_possessions
                and np.isfinite(e.target_off)
            ]
            y = np.array([e.target_off for e in rows], dtype=np.float64)
            exp = np.array([e.exposure_off for e in rows], dtype=np.float64)
        else:
            idxs = DEFENSE_FEATURE_INDICES
            names = DEFENSE_CHANNELS
            rows = [
                e
                for e in examples
                if e.prior_appearances > 0
                and e.exposure_def >= cfg.prior_min_possessions
                and np.isfinite(e.target_def)
            ]
            y = np.array([e.target_def for e in rows], dtype=np.float64)
            exp = np.array([e.exposure_def for e in rows], dtype=np.float64)
        if len(rows) < 10:
            raise ValueError(f"too few prior training examples for {side}: {len(rows)}")
        values = np.vstack([e.features for e in rows]).astype(np.float64)
        if values.shape[1] != len(CHANNEL_NAMES):
            raise ValueError("prior example features must align to CHANNEL_NAMES")
        weights = _prior_weights(exp, cfg.prior_weight_scale)
        model = fit_prior(values, y, weights, idxs)
        pred = model.predict(values)
        mse = float(np.sum(weights * (y - pred) ** 2) / np.sum(weights))
        diag = {
            "side": side,
            "n_examples": int(len(rows)),
            "features": list(names),
            "coefficients_standardized": [float(c) for c in model.coefficients],
            "means": [float(v) for v in model.mean],
            "scales": [float(v) for v in model.scale],
            "intercept": float(model.intercept),
            "weighted_training_mse": mse,
            "spm_ridge": float(SPM_RIDGE),
            "weight_formula": "exposure/(exposure+1000)",
            "min_possessions": int(cfg.prior_min_possessions),
        }
        return model, mse, len(rows), diag

    off_model, off_mse, n_off, off_diag = build("offense")
    def_model, def_mse, n_def, def_diag = build("defense")
    return PriorFit(
        off_model=off_model,
        def_model=def_model,
        off_training_mse=float(off_mse),
        def_training_mse=float(def_mse),
        n_off=n_off,
        n_def=n_def,
        diagnostics={"offense": off_diag, "defense": def_diag},
    )


def prior_predict(
    prior_fit: PriorFit, values: NDArray[np.float64]
) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """Raw (uncentered) prior off/def per row, points per 100 possessions."""
    off = np.asarray(prior_fit.off_model.predict(values), dtype=np.float64)
    dfn = np.asarray(prior_fit.def_model.predict(values), dtype=np.float64)
    return off, dfn


# --- recentering / rating ----------------------------------------------------


def recenter_effects(
    off: NDArray[np.float64],
    dfn: NDArray[np.float64],
    weights_off: NDArray[np.float64],
    weights_def: NDArray[np.float64],
) -> tuple[NDArray[np.float64], NDArray[np.float64], float, float]:
    """Exposure-weighted recentering per side; returns (off_c, def_c, c_off, c_def).

    Players with zero weight do not enter the means but still receive the
    same constant shift, so every player's effect moves by one disclosed
    constant per side.  If a side has no positive weight, its constant is 0.
    """
    off = np.asarray(off, dtype=np.float64)
    dfn = np.asarray(dfn, dtype=np.float64)
    wo = np.asarray(weights_off, dtype=np.float64)
    wd = np.asarray(weights_def, dtype=np.float64)
    if not (off.shape == dfn.shape == wo.shape == wd.shape):
        raise ValueError("recenter arrays misaligned")
    if np.any(wo < 0) or np.any(wd < 0):
        raise ValueError("exposure weights must be nonnegative")
    c_off = float(np.sum(wo * off) / np.sum(wo)) if float(np.sum(wo)) > 0 else 0.0
    c_def = float(np.sum(wd * dfn) / np.sum(wd)) if float(np.sum(wd)) > 0 else 0.0
    return off - c_off, dfn - c_def, c_off, c_def


def centered_intercept(intercept: float, c_off: float, c_def: float) -> float:
    """Intercept preserving every 5v5 possession prediction after centering.

    Prediction = I + sum_off(effects) - sum_def(effects); subtracting c_off
    from each offense effect lowers the sum by 5*c_off, subtracting c_def
    from each defense effect raises it by 5*c_def.
    """
    return float(intercept + LINEUP_SIZE * c_off - LINEUP_SIZE * c_def)


@dataclass(frozen=True)
class ImpactRating:
    """One player at one origin. Identities checked in ``__post_init__``.

    ``net_per100 == off_per100 + def_per100`` (verified #346 contract);
    ``off == prior_off + residual_off`` and likewise for defense.  The
    scoring intercept is a separate preserved field, never part of net.
    """

    player_id: str
    origin_date: date
    season_start_year: int
    team_id_at_origin: str
    team_source: str
    off_per100: float
    def_per100: float
    net_per100: float
    prior_off_per100: float
    prior_def_per100: float
    residual_off_per100: float
    residual_def_per100: float
    uncertainty_off_per100: float
    uncertainty_def_per100: float
    uncertainty_net_per100: float
    scoring_intercept_per100: float
    exposure_off_before_origin: float
    exposure_def_before_origin: float
    residual_exposure_off: float
    residual_exposure_def: float
    prior_appearances: int
    fallback_status: str
    skills_fallback_any_included: bool
    in_prior_evidence_universe: bool
    appearing_on_origin_date: bool
    residual_fit_through: str
    arm_status: str

    def __post_init__(self) -> None:
        tol = 1e-6
        if abs(self.net_per100 - (self.off_per100 + self.def_per100)) > tol:
            raise ValueError("net must equal off+def (#346 total = o_impact + d_impact)")
        if abs(self.off_per100 - (self.prior_off_per100 + self.residual_off_per100)) > tol:
            raise ValueError("off must equal prior_off + residual_off")
        if abs(self.def_per100 - (self.prior_def_per100 + self.residual_def_per100)) > tol:
            raise ValueError("def must equal prior_def + residual_def")
        if self.uncertainty_off_per100 < 0 or self.uncertainty_def_per100 < 0:
            raise ValueError("uncertainties must be nonnegative")


def residual_posterior_variance(
    diag_info: NDArray[np.float64], ridge: float, sigma2: float
) -> NDArray[np.float64]:
    """Diagonal ridge posterior variance: sigma2 / (diag(X'X) + ridge)."""
    diag_info = np.asarray(diag_info, dtype=np.float64)
    if ridge <= 0 or sigma2 < 0:
        raise ValueError("ridge must be positive and sigma2 nonnegative")
    return sigma2 / (diag_info + ridge)


# --- possession panel --------------------------------------------------------


@dataclass
class PossessionPanel:
    player_ids: tuple[int, ...]
    season: NDArray[np.int64]
    known_ord: NDArray[np.int64]
    week_ord: NDArray[np.int64]
    game_code: NDArray[np.int64]
    regular: NDArray[np.bool_]
    y_pp100: NDArray[np.float64]
    offense_team: NDArray[Any]
    defense_team: NDArray[Any]
    stable: NDArray[np.bool_]
    seg_possession: NDArray[np.int64]
    seg_share: NDArray[np.float64]
    seg_offense: NDArray[np.int64]
    seg_defense: NDArray[np.int64]
    # Cumulative regular fractional exposures strictly before each unique date.
    cum_dates_ord: NDArray[np.int64]
    cum_off_before: NDArray[
        np.float64
    ]  # (len(dates)+1, n_players); row j = before dates[j], last = total
    cum_def_before: NDArray[np.float64]

    def exposure_before(self, player_id: int, day_ord: int, *, offense: bool) -> float:
        pos = int(np.searchsorted(self.player_ids, player_id))
        if pos >= len(self.player_ids) or self.player_ids[pos] != player_id:
            return 0.0
        j = int(np.searchsorted(self.cum_dates_ord, day_ord, side="left"))
        mat = self.cum_off_before if offense else self.cum_def_before
        return float(mat[j, pos])


def build_panel(
    *,
    player_ids: Sequence[int],
    season: NDArray[np.int64],
    known_ord: NDArray[np.int64],
    game_code: NDArray[np.int64],
    regular: NDArray[np.bool_],
    y_pp100: NDArray[np.float64],
    offense_team: NDArray[Any] | Sequence[Any] | None = None,
    defense_team: NDArray[Any] | Sequence[Any] | None = None,
    stable: NDArray[np.bool_] | None = None,
    seg_possession: NDArray[np.int64],
    seg_share: NDArray[np.float64],
    seg_offense: NDArray[np.int64],
    seg_defense: NDArray[np.int64],
) -> PossessionPanel:
    players = tuple(int(p) for p in player_ids)
    if not players or any(b <= a for a, b in zip(players, players[1:], strict=False)):
        raise ValueError("player_ids must be nonempty and strictly increasing")
    n = int(len(season))
    if not (len(known_ord) == len(game_code) == len(regular) == len(y_pp100) == n):
        raise ValueError("possession arrays misaligned")
    if seg_offense.ndim != 2 or seg_offense.shape[1] != LINEUP_SIZE:
        raise ValueError("segment offense must be (segments, 5)")
    if seg_defense.shape != seg_offense.shape or len(seg_possession) != seg_offense.shape[0]:
        raise ValueError("segment arrays misaligned")
    validate_segment_shares(
        np.asarray(seg_possession, dtype=np.int64),
        np.asarray(seg_share, dtype=np.float64),
        n,
    )
    week = np.array([monday_week_ord(int(o)) for o in known_ord], dtype=np.int64)
    off_team = (
        np.asarray(offense_team, dtype=object)
        if offense_team is not None
        else np.full(n, "", dtype=object)
    )
    def_team = (
        np.asarray(defense_team, dtype=object)
        if defense_team is not None
        else np.full(n, "", dtype=object)
    )
    stable_arr = np.asarray(stable, dtype=bool) if stable is not None else np.zeros(n, dtype=bool)
    # Cumulative exposures (regular only) before each unique known day.
    known = np.asarray(known_ord, dtype=np.int64)
    dates = np.unique(known[np.asarray(regular, dtype=bool)]) if n else np.array([], dtype=np.int64)
    n_players = len(players)
    cum_off = np.zeros((len(dates) + 1, n_players), dtype=np.float64)
    cum_def = np.zeros((len(dates) + 1, n_players), dtype=np.float64)
    if len(dates) and len(seg_possession):
        reg_seg = np.asarray(regular, dtype=bool)[np.asarray(seg_possession, dtype=np.int64)]
        seg_date = known[np.asarray(seg_possession, dtype=np.int64)][reg_seg]
        didx = np.searchsorted(dates, seg_date)
        share = np.asarray(seg_share, dtype=np.float64)[reg_seg]
        off_ids = np.asarray(seg_offense, dtype=np.int64)[reg_seg]
        def_ids = np.asarray(seg_defense, dtype=np.int64)[reg_seg]
        off_pos = np.searchsorted(np.array(players, dtype=np.int64), off_ids.ravel())
        def_pos = np.searchsorted(np.array(players, dtype=np.int64), def_ids.ravel())
        flat_date = np.repeat(didx, LINEUP_SIZE)
        w = np.repeat(share, LINEUP_SIZE)
        off_mat = np.bincount(
            flat_date * n_players + off_pos, weights=w, minlength=len(dates) * n_players
        ).reshape(len(dates), n_players)
        def_mat = np.bincount(
            flat_date * n_players + def_pos, weights=w, minlength=len(dates) * n_players
        ).reshape(len(dates), n_players)
        # cum_off[j] is exposure strictly before dates[j]; last row is the total.
        if len(dates) > 1:
            cum_off[1 : len(dates)] = np.cumsum(off_mat[:-1], axis=0)
            cum_def[1 : len(dates)] = np.cumsum(def_mat[:-1], axis=0)
        cum_off[len(dates)] = off_mat.sum(axis=0)
        cum_def[len(dates)] = def_mat.sum(axis=0)
    return PossessionPanel(
        player_ids=players,
        season=np.asarray(season, dtype=np.int64),
        known_ord=known,
        week_ord=week,
        game_code=np.asarray(game_code, dtype=np.int64),
        regular=np.asarray(regular, dtype=bool),
        y_pp100=np.asarray(y_pp100, dtype=np.float64),
        offense_team=off_team,
        defense_team=def_team,
        stable=stable_arr,
        seg_possession=np.asarray(seg_possession, dtype=np.int64),
        seg_share=np.asarray(seg_share, dtype=np.float64),
        seg_offense=np.asarray(seg_offense, dtype=np.int64),
        seg_defense=np.asarray(seg_defense, dtype=np.int64),
        cum_dates_ord=np.asarray(dates, dtype=np.int64),
        cum_off_before=cum_off,
        cum_def_before=cum_def,
    )


def _subdesign(
    panel: PossessionPanel, row_mask: NDArray[np.bool_]
) -> tuple[csr_matrix, NDArray[np.int64]]:
    rows_present = np.flatnonzero(row_mask)
    remap = np.full(len(panel.season), -1, dtype=np.int64)
    remap[rows_present] = np.arange(len(rows_present))
    seg_mask = row_mask[panel.seg_possession]
    matrix = build_fractional_design(
        remap[panel.seg_possession[seg_mask]],
        panel.seg_share[seg_mask],
        panel.seg_offense[seg_mask],
        panel.seg_defense[seg_mask],
        panel.player_ids,
        len(rows_present),
    )
    return matrix, rows_present


def load_possession_panel(
    data_root: Path, split_root: Path, seasons: Sequence[int]
) -> tuple[PossessionPanel, dict[str, Any]]:
    """Load regular+playoff possessions via the verified #547 split-ledger loader.

    Raw labels only: ``y_pp100 = control_points * 100`` (the #547
    ``choose_for_548`` verdict).  Attempts are loaded by the reused loader
    for its audits but no luck adjustment is applied here.
    """
    from bil.models.lebron.luck import season_sources

    sources = {s.year: s for s in season_sources()}
    audits: dict[str, Any] = {}
    season_parts: list[NDArray[np.int64]] = []
    known_parts: list[NDArray[np.int64]] = []
    game_parts: list[NDArray[np.int64]] = []
    regular_parts: list[NDArray[np.bool_]] = []
    y_parts: list[NDArray[np.float64]] = []
    off_team_parts: list[Any] = []
    def_team_parts: list[Any] = []
    stable_parts: list[NDArray[np.bool_]] = []
    seg_poss_parts: list[NDArray[np.int64]] = []
    seg_share_parts: list[NDArray[np.float64]] = []
    seg_off_parts: list[NDArray[np.int64]] = []
    seg_def_parts: list[NDArray[np.int64]] = []
    offset = 0
    all_players: set[int] = set()
    loaded: list[Any] = []
    for year in seasons:
        if year not in sources:
            raise ValueError(f"season_sources() missing {year}")
        season_data = _load_season(
            data_root, split_root, sources[year], store_possessions=True, ft_evidence=None
        )
        meta: list[dict[str, Any]] = season_data.audit["_poss_meta"]
        loaded.append((year, season_data, meta))
        audits[str(year)] = {
            "label": season_data.label,
            "split_manifest_sha256": season_data.manifest_sha256,
            "possessions": int(season_data.n_possessions),
            "regular_possessions": int(sum(m["season_type"] == "regular" for m in meta)),
            "control_points_total": int(sum(int(m["control_points"]) for m in meta)),
        }
        all_players.update(int(p) for p in np.unique(season_data.seg_offense).tolist())
        all_players.update(int(p) for p in np.unique(season_data.seg_defense).tolist())
    for year, season_data, meta in loaded:
        season_parts.append(np.full(len(meta), year, dtype=np.int64))
        known_parts.append(np.asarray([m["known_day"].toordinal() for m in meta], dtype=np.int64))
        game_parts.append(np.asarray([int(m["game_id"]) for m in meta], dtype=np.int64))
        regular_parts.append(np.asarray([m["season_type"] == "regular" for m in meta], dtype=bool))
        y_parts.append(
            np.asarray([float(m["control_points"]) for m in meta], dtype=np.float64) * 100.0
        )
        off_team_parts.append(np.asarray([str(m["offense_team"]) for m in meta], dtype=object))
        def_team_parts.append(np.asarray([str(m["defense_team"]) for m in meta], dtype=object))
        stable_parts.append(np.asarray([bool(m["stable"]) for m in meta], dtype=bool))
        seg_poss_parts.append(np.asarray(season_data.seg_possession, dtype=np.int64) + offset)
        seg_share_parts.append(np.asarray(season_data.seg_share, dtype=np.float64))
        seg_off_parts.append(np.asarray(season_data.seg_offense, dtype=np.int64))
        seg_def_parts.append(np.asarray(season_data.seg_defense, dtype=np.int64))
        offset += int(season_data.n_possessions)
    panel = build_panel(
        player_ids=tuple(sorted(all_players)),
        season=np.concatenate(season_parts) if season_parts else np.array([], dtype=np.int64),
        known_ord=np.concatenate(known_parts) if known_parts else np.array([], dtype=np.int64),
        game_code=np.concatenate(game_parts) if game_parts else np.array([], dtype=np.int64),
        regular=np.concatenate(regular_parts) if regular_parts else np.array([], dtype=bool),
        y_pp100=np.concatenate(y_parts) if y_parts else np.array([], dtype=np.float64),
        offense_team=np.concatenate(off_team_parts) if off_team_parts else [],
        defense_team=np.concatenate(def_team_parts) if def_team_parts else [],
        stable=np.concatenate(stable_parts) if stable_parts else np.array([], dtype=bool),
        seg_possession=np.concatenate(seg_poss_parts)
        if seg_poss_parts
        else np.array([], dtype=np.int64),
        seg_share=np.concatenate(seg_share_parts) if seg_share_parts else np.array([], dtype=float),
        seg_offense=np.concatenate(seg_off_parts)
        if seg_off_parts
        else np.zeros((0, LINEUP_SIZE), dtype=np.int64),
        seg_defense=np.concatenate(seg_def_parts)
        if seg_def_parts
        else np.zeros((0, LINEUP_SIZE), dtype=np.int64),
    )
    return panel, audits


# --- skill providers ---------------------------------------------------------


class SkillProvider(Protocol):
    def features(self, player_id: str, origin: date) -> SkillFeatures: ...

    def universe(self, origin: date) -> list[str]: ...

    def evict_before(self, origin: date) -> None: ...


class WalkSkillProvider:
    """Monotonic #546 WalkEngine provider; caller requests nondecreasing origins."""

    def __init__(
        self,
        rows: Sequence[PlayerGame],
        params: Mapping[str, ChannelParams],
        *,
        ages: Mapping[int, AgeRecord] | None = None,
        age_factors: Mapping[tuple[str, str], float] | None = None,
        selection_map: Mapping[str, str] | None = None,
        config: SkillsConfig | None = None,
    ) -> None:
        self.engine = WalkEngine(rows, config)
        self.params = dict(params)
        self.ages = ages
        self.age_factors = age_factors
        self.selection_map = selection_map
        self._cache: dict[tuple[date, str], SkillFeatures] = {}

    def features(self, player_id: str, origin: date) -> SkillFeatures:
        key = (origin, str(player_id))
        cached = self._cache.get(key)
        if cached is not None:
            return cached
        state = self.engine.snapshot(
            str(player_id),
            origin,
            season_of_date(origin),
            self.params,
            ages=self.ages,
            age_factors=self.age_factors,
            team_id_query=None,
        )
        feats = extract_skill_features(state, selection_map=self.selection_map)
        self._cache[key] = feats
        return feats

    def universe(self, origin: date) -> list[str]:
        self.engine.advance_to(origin)
        return self.engine.universe(origin, season_of_date(origin))

    def evict_before(self, origin: date) -> None:
        stale = [k for k in self._cache if k[0] < origin]
        for key in stale:
            del self._cache[key]


# --- prior-fit season targets / examples ------------------------------------


@dataclass(frozen=True)
class SeasonTargets:
    season: int
    intercept: float
    off: NDArray[np.float64]  # aligned to panel.player_ids
    dfn: NDArray[np.float64]
    exposure_off: NDArray[np.float64]
    exposure_def: NDArray[np.float64]
    n_possessions: int


def _design_exposures(
    design: csr_matrix, n_players: int
) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    col_sums = np.asarray(design.sum(axis=0)).ravel()
    off_exp = np.maximum(col_sums[1 : 1 + n_players], 0.0)
    def_exp = np.maximum(-col_sums[1 + n_players : 1 + 2 * n_players], 0.0)
    return off_exp, def_exp


def _design_diag(
    design: csr_matrix, n_players: int
) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    sq = design.multiply(design)
    col_sq = np.asarray(sq.sum(axis=0)).ravel()
    return (
        np.asarray(col_sq[1 : 1 + n_players], dtype=np.float64),
        np.asarray(col_sq[1 + n_players : 1 + 2 * n_players], dtype=np.float64),
    )


def fit_season_targets(
    panel: PossessionPanel, season: int, config: ImpactConfig | None = None
) -> SeasonTargets:
    """Zero-prior RAPM on one regular season (independent prior-training target)."""
    cfg = config or ImpactConfig()
    mask = panel.regular & (panel.season == season)
    design, rows = _subdesign(panel, mask)
    if len(rows) == 0:
        raise ValueError(f"no regular possessions in season {season}")
    intercept, effects = fit_effects(
        design, panel.player_ids, panel.y_pp100[rows], cfg.luck_config()
    )
    n = len(panel.player_ids)
    off_exp, def_exp = _design_exposures(design, n)
    return SeasonTargets(
        season=int(season),
        intercept=float(intercept),
        off=np.asarray(effects[:n], dtype=np.float64),
        dfn=np.asarray(effects[n:], dtype=np.float64),
        exposure_off=off_exp,
        exposure_def=def_exp,
        n_possessions=int(len(rows)),
    )


def build_prior_examples(
    panel: PossessionPanel,
    provider: SkillProvider,
    targets_by_season: Mapping[int, SeasonTargets],
    seasons: Sequence[int],
) -> list[PriorExample]:
    """One example per player-season: skills at season start -> that season's RAPM."""
    examples: list[PriorExample] = []
    for season in seasons:
        target = targets_by_season[int(season)]
        mask = panel.regular & (panel.season == season)
        if not mask.any():
            raise ValueError(f"no regular possessions in prior-fit season {season}")
        origin_ord = int(np.min(panel.known_ord[mask]))
        origin = date.fromordinal(origin_ord)
        for pos, pid in enumerate(panel.player_ids):
            if target.exposure_off[pos] <= 0 and target.exposure_def[pos] <= 0:
                continue
            feats = provider.features(str(pid), origin)
            row = np.array(
                [np.nan if v is None else float(v) for v in feats.rates], dtype=np.float64
            )
            examples.append(
                PriorExample(
                    player_id=int(pid),
                    features=row,
                    target_off=float(target.off[pos]),
                    target_def=float(target.dfn[pos]),
                    exposure_off=float(target.exposure_off[pos]),
                    exposure_def=float(target.exposure_def[pos]),
                    prior_appearances=int(feats.prior_appearances),
                    season=int(season),
                )
            )
    return examples


# --- folds / checkpoints -----------------------------------------------------


@dataclass(frozen=True)
class FoldSpec:
    eval_season: int
    prior_seasons: tuple[int, ...]
    residual_start_season: int
    label: str
    exploratory: bool = False

    def __post_init__(self) -> None:
        if self.prior_seasons and max(self.prior_seasons) >= self.residual_start_season:
            raise ValueError("prior-fit seasons must end before the residual window starts")
        if self.residual_start_season >= self.eval_season:
            raise ValueError("residual window must start before the evaluation season")
        if self.eval_season in self.prior_seasons:
            raise ValueError("evaluation season cannot train its own prior")


def default_folds() -> tuple[FoldSpec, ...]:
    """Primary Gold/Silver folds plus one labelled pre-cutoff exploratory fold."""
    return (
        FoldSpec(2022, (2019,), 2020, "exploratory_2022_23_pre_cutoff", exploratory=True),
        FoldSpec(2023, (2019, 2020), 2021, "gold_2023_24"),
        FoldSpec(2024, (2019, 2020, 2021), 2022, "gold_2024_25"),
        FoldSpec(2025, (2019, 2020, 2021, 2022), 2023, "silver_2025_26"),
    )


@dataclass
class CheckpointModel:
    week_ord: int
    checkpoint_ord: int
    train_n: int
    train_max_known_ord: int
    intercept_residual: float
    residual_off: NDArray[np.float64]
    residual_def: NDArray[np.float64]
    intercept_combined_centered: float
    c_prior_off: float
    c_prior_def: float
    c_resid_off: float
    c_resid_def: float
    sigma2: float
    exposure_off: NDArray[np.float64]
    exposure_def: NDArray[np.float64]
    diag_off: NDArray[np.float64]
    diag_def: NDArray[np.float64]
    fit_seconds: float


@dataclass
class _EvalSeed:
    prior_off_raw: float
    prior_def_raw: float
    var_feat_off: float
    var_feat_def: float
    prior_appearances: int
    last_prior_team_id: str | None
    in_universe: bool
    appearing: bool
    fallback_any_included: bool
    fallback_all_included: bool
    arm_status: str


@dataclass
class FoldResult:
    spec: FoldSpec
    ratings: list[ImpactRating]
    metrics: dict[str, Any]
    contrasts: dict[str, Any]
    diagnostics: dict[str, Any]
    checkpoints: list[CheckpointModel]
    timing: dict[str, Any]
    eval_y: NDArray[np.float64]
    eval_pred_combined: NDArray[np.float64]
    eval_pred_prior_only: NDArray[np.float64]
    eval_pred_on_court_only: NDArray[np.float64]
    eval_week_ord: NDArray[np.int64]
    eval_game_code: NDArray[np.int64]


def _slice_arm_metrics(
    y: NDArray[np.float64],
    preds: Mapping[str, NDArray[np.float64]],
    mask: NDArray[np.bool_],
) -> dict[str, Any]:
    if int(np.count_nonzero(mask)) == 0:
        return {"n": 0, "arms": {}}
    return {
        "n": int(np.count_nonzero(mask)),
        **{name: arm_metrics(y[mask], pred[mask]) for name, pred in preds.items()},
    }


def evaluate_fold(
    panel: PossessionPanel,
    provider: SkillProvider,
    prior_fit: PriorFit,
    fold: FoldSpec,
    *,
    uncertainty_map: Mapping[str, str] | None = None,
    config: ImpactConfig | None = None,
) -> FoldResult:
    """Walk one fold: daily priors, weekly residual refits, paired evaluation.

    ``provider`` must be fresh for this fold and is consumed in nondecreasing
    origin order.  Ratings cover, per eval-season game date, the
    prior-evidence universe at that origin union players appearing in
    possessions that date (debut/cold players included, flagged).
    """
    cfg = config or ImpactConfig()
    started = time.perf_counter()
    fold_mask_global = (
        panel.regular
        & (panel.season >= fold.residual_start_season)
        & (panel.season <= fold.eval_season)
    )
    fold_rows = np.flatnonzero(fold_mask_global)
    if len(fold_rows) == 0:
        raise ValueError(f"fold {fold.label}: no possessions")
    if fold.prior_seasons and int(np.min(panel.season[fold_rows])) < fold.residual_start_season:
        raise ValueError("fold dataset overlaps prior-fit seasons")
    n_fold = len(fold_rows)
    global_to_local = np.full(len(panel.season), -1, dtype=np.int64)
    global_to_local[fold_rows] = np.arange(n_fold)
    seg_mask = fold_mask_global[panel.seg_possession]
    seg_local_poss = global_to_local[panel.seg_possession[seg_mask]]
    seg_share = panel.seg_share[seg_mask]
    seg_off = panel.seg_offense[seg_mask]
    seg_def = panel.seg_defense[seg_mask]
    design, _ = _subdesign(panel, fold_mask_global)
    y = panel.y_pp100[fold_rows]
    known = panel.known_ord[fold_rows]
    seasons_local = panel.season[fold_rows]
    weeks_local = panel.week_ord[fold_rows]
    games_local = panel.game_code[fold_rows]
    n_players = len(panel.player_ids)
    player_pos = {int(p): i for i, p in enumerate(panel.player_ids)}

    prior_off_sum = np.zeros(n_fold, dtype=np.float64)
    prior_def_sum = np.zeros(n_fold, dtype=np.float64)
    cold_poss = np.zeros(n_fold, dtype=bool)
    traded_poss = np.zeros(n_fold, dtype=bool)
    cold_int = np.zeros(n_fold, dtype=np.int64)
    traded_int = np.zeros(n_fold, dtype=np.int64)
    seeds: dict[tuple[int, int], _EvalSeed] = {}

    # Group fold rows and segments by known day (ascending).
    row_order = np.argsort(known, kind="stable")
    sorted_known = known[row_order]
    uniq_known, row_starts = np.unique(sorted_known, return_index=True)
    seg_date = known[seg_local_poss] if len(seg_local_poss) else np.array([], dtype=np.int64)
    seg_order = np.argsort(seg_date, kind="stable")
    uniq_seg_dates, seg_starts = np.unique(seg_date[seg_order], return_index=True)
    seg_group: dict[int, NDArray[np.int64]] = {}
    for gi, dord in enumerate(uniq_seg_dates.tolist()):
        lo = int(seg_starts[gi])
        hi = int(seg_starts[gi + 1]) if gi + 1 < len(seg_starts) else len(seg_order)
        seg_group[int(dord)] = seg_order[lo:hi]

    included_idx = [CHANNEL_INDEX[n] for n in INCLUDED_CHANNELS]
    batch_seconds: dict[str, float] = {}
    eval_batch_seconds: list[float] = []
    walk_started = time.perf_counter()
    for gi, dord in enumerate(uniq_known.tolist()):
        dord = int(dord)
        day = date.fromordinal(dord)
        batch_t0 = time.perf_counter()
        lo = int(row_starts[gi])
        hi = int(row_starts[gi + 1]) if gi + 1 < len(row_starts) else len(row_order)
        rows_local = row_order[lo:hi]
        segs = seg_group.get(dord, np.array([], dtype=np.int64))
        is_eval_day = (
            int(seasons_local[rows_local[0]]) == fold.eval_season if len(rows_local) else False
        )
        appearing_ids: list[int] = []
        if len(segs):
            appearing_ids = [
                int(p)
                for p in np.unique(
                    np.concatenate([seg_off[segs].ravel(), seg_def[segs].ravel()])
                ).tolist()
            ]
        universe_strs = provider.universe(day) if is_eval_day else []
        universe_ids: list[int] = []
        for pid_str in universe_strs:
            try:
                universe_ids.append(int(pid_str))
            except ValueError:
                continue
        needed_ids = sorted(set(appearing_ids) | set(universe_ids))
        feats_list = [provider.features(str(pid), day) for pid in needed_ids]
        values = feature_matrix(feats_list)
        sds = sd_matrix(feats_list)
        prior_off_all, prior_def_all = prior_predict(prior_fit, values)
        needed_pos = {pid: i for i, pid in enumerate(needed_ids)}
        # Prior contributions per possession.
        if len(segs):
            off_pos_arr = np.array(
                [needed_pos[int(p)] for p in seg_off[segs].ravel()], dtype=np.int64
            ).reshape(-1, LINEUP_SIZE)
            def_pos_arr = np.array(
                [needed_pos[int(p)] for p in seg_def[segs].ravel()], dtype=np.int64
            ).reshape(-1, LINEUP_SIZE)
            seg_off_contrib = seg_share[segs] * prior_off_all[off_pos_arr].sum(axis=1)
            seg_def_contrib = seg_share[segs] * prior_def_all[def_pos_arr].sum(axis=1)
            np.add.at(prior_off_sum, seg_local_poss[segs], seg_off_contrib)
            np.add.at(prior_def_sum, seg_local_poss[segs], seg_def_contrib)
            # Cold / traded flags per possession.
            cold_by_pos = np.array([f.prior_appearances == 0 for f in feats_list], dtype=bool)
            seg_cold = cold_by_pos[off_pos_arr].any(axis=1) | cold_by_pos[def_pos_arr].any(axis=1)
            team_by_pos: dict[int, str] = {}
            for sgi in segs.tolist():
                poss_g = int(fold_rows[int(seg_local_poss[sgi])])
                off_team = str(panel.offense_team[poss_g])
                def_team = str(panel.defense_team[poss_g])
                for pid in seg_off[sgi].tolist():
                    team_by_pos.setdefault(int(pid), off_team)
                for pid in seg_def[sgi].tolist():
                    team_by_pos.setdefault(int(pid), def_team)
            traded_by_pos = np.array(
                [
                    feats_list[needed_pos[pid]].last_prior_team_id is not None
                    and team_by_pos.get(pid, "") != ""
                    and feats_list[needed_pos[pid]].last_prior_team_id != team_by_pos.get(pid, "")
                    for pid in needed_ids
                ],
                dtype=bool,
            )
            seg_traded = traded_by_pos[off_pos_arr].any(axis=1) | traded_by_pos[def_pos_arr].any(
                axis=1
            )
            np.add.at(cold_int, seg_local_poss[segs], seg_cold.astype(np.int64))
            np.add.at(traded_int, seg_local_poss[segs], seg_traded.astype(np.int64))
            cold_poss[rows_local] |= cold_int[rows_local] > 0
            traded_poss[rows_local] |= traded_int[rows_local] > 0
            cold_int[rows_local] = 0
            traded_int[rows_local] = 0
        if is_eval_day:
            support = supported_channel_mask(day, uncertainty_map, cfg)
            var_off = prior_feature_variance(prior_fit.off_model, sds, support)
            var_def = prior_feature_variance(prior_fit.def_model, sds, support)
            universe_set = set(universe_ids)
            appearing_set = set(appearing_ids)
            for i, pid in enumerate(needed_ids):
                feats = feats_list[i]
                seeds[(dord, int(pid))] = _EvalSeed(
                    prior_off_raw=float(prior_off_all[i]),
                    prior_def_raw=float(prior_def_all[i]),
                    var_feat_off=float(var_off[i]),
                    var_feat_def=float(var_def[i]),
                    prior_appearances=int(feats.prior_appearances),
                    last_prior_team_id=feats.last_prior_team_id,
                    in_universe=int(pid) in universe_set,
                    appearing=int(pid) in appearing_set,
                    fallback_any_included=any(feats.fallbacks[j] for j in included_idx),
                    fallback_all_included=all(feats.fallbacks[j] for j in included_idx),
                    arm_status=feats.arm_status,
                )
            elapsed = time.perf_counter() - batch_t0
            batch_seconds[day.isoformat()] = round(elapsed, 6)
            eval_batch_seconds.append(elapsed)
        if gi + 1 < len(uniq_known):
            provider.evict_before(date.fromordinal(int(uniq_known[gi + 1])))
    walk_seconds = time.perf_counter() - walk_started

    # Weekly checkpoints.
    eval_mask = seasons_local == fold.eval_season
    eval_rows_local = np.flatnonzero(eval_mask)
    if len(eval_rows_local) == 0:
        raise ValueError(f"fold {fold.label}: no evaluation possessions")
    pred_combined = np.full(n_fold, np.nan, dtype=np.float64)
    pred_prior = np.full(n_fold, np.nan, dtype=np.float64)
    pred_oncourt = np.full(n_fold, np.nan, dtype=np.float64)
    checkpoints: list[CheckpointModel] = []
    week_to_checkpoint: dict[int, CheckpointModel] = {}
    total_fit_seconds = 0.0
    luck_cfg = cfg.luck_config()
    prior_offset = prior_off_sum - prior_def_sum
    for week_ord in sorted(int(w) for w in np.unique(weeks_local[eval_mask]).tolist()):
        week_rows = np.flatnonzero(eval_mask & (weeks_local == week_ord))
        checkpoint_ord = int(np.min(known[week_rows]))
        train_mask = known < checkpoint_ord
        train_rows = np.flatnonzero(train_mask)
        if len(train_rows) == 0:
            raise ValueError(f"fold {fold.label}: empty training window at week {week_ord}")
        if (
            fold.prior_seasons
            and int(np.min(seasons_local[train_rows])) < fold.residual_start_season
        ):
            raise ValueError("checkpoint training overlaps prior-fit seasons")
        fit_t0 = time.perf_counter()
        design_train = design[train_mask].tocsr()
        y_train = y[train_rows]
        offset_train = prior_offset[train_rows]
        intercept_res, effects_res = fit_effects(
            design_train, panel.player_ids, y_train - offset_train, luck_cfg
        )
        resid_pred_train = predict_effects(intercept_res, effects_res, design_train)
        sigma2 = float(np.mean((y_train - offset_train - resid_pred_train) ** 2))
        intercept_oc, effects_oc = fit_effects(design_train, panel.player_ids, y_train, luck_cfg)
        intercept_po = float(np.mean(y_train - offset_train))
        off_exp, def_exp = _design_exposures(design_train, n_players)
        diag_off, diag_def = _design_diag(design_train, n_players)
        res_off = np.asarray(effects_res[:n_players], dtype=np.float64)
        res_def = np.asarray(effects_res[n_players:], dtype=np.float64)
        # Center residuals by train exposures; center prior by train-possession
        # prior contributions (each train possession contributes 5 offense slots).
        _, _, c_ro, c_rd = recenter_effects(res_off, res_def, off_exp, def_exp)
        denom = LINEUP_SIZE * len(train_rows)
        c_po = float(np.sum(prior_off_sum[train_rows]) / denom) if len(train_rows) else 0.0
        c_pd = float(np.sum(prior_def_sum[train_rows]) / denom) if len(train_rows) else 0.0
        i_centered = centered_intercept(float(intercept_res), c_po + c_ro, c_pd + c_rd)
        fit_seconds = time.perf_counter() - fit_t0
        total_fit_seconds += fit_seconds
        checkpoint = CheckpointModel(
            week_ord=int(week_ord),
            checkpoint_ord=int(checkpoint_ord),
            train_n=int(len(train_rows)),
            train_max_known_ord=int(np.max(known[train_rows])),
            intercept_residual=float(intercept_res),
            residual_off=res_off,
            residual_def=res_def,
            intercept_combined_centered=float(i_centered),
            c_prior_off=float(c_po),
            c_prior_def=float(c_pd),
            c_resid_off=float(c_ro),
            c_resid_def=float(c_rd),
            sigma2=float(sigma2),
            exposure_off=off_exp,
            exposure_def=def_exp,
            diag_off=diag_off,
            diag_def=diag_def,
            fit_seconds=float(round(fit_seconds, 6)),
        )
        checkpoints.append(checkpoint)
        week_to_checkpoint[int(week_ord)] = checkpoint
        design_eval = design[week_rows].tocsr()
        pred_combined[week_rows] = prior_offset[week_rows] + predict_effects(
            intercept_res, effects_res, design_eval
        )
        pred_oncourt[week_rows] = predict_effects(float(intercept_oc), effects_oc, design_eval)
        pred_prior[week_rows] = intercept_po + prior_offset[week_rows]
    for name, arr in (
        ("combined", pred_combined),
        ("prior_only", pred_prior),
        ("on_court_only", pred_oncourt),
    ):
        if not np.all(np.isfinite(arr[eval_mask])):
            raise ValueError(f"fold {fold.label}: {name} predictions incomplete on eval rows")

    # Daily ratings for eval dates.
    ratings: list[ImpactRating] = []
    var_resid_cache: dict[int, tuple[NDArray[np.float64], NDArray[np.float64]]] = {}
    for (dord, seed_pid), seed in sorted(seeds.items()):
        day = date.fromordinal(int(dord))
        checkpoint = week_to_checkpoint[monday_week_ord(int(dord))]
        pos = player_pos.get(int(seed_pid))
        ro_raw = float(checkpoint.residual_off[pos]) if pos is not None else 0.0
        rd_raw = float(checkpoint.residual_def[pos]) if pos is not None else 0.0
        prior_off_c = seed.prior_off_raw - checkpoint.c_prior_off
        prior_def_c = seed.prior_def_raw - checkpoint.c_prior_def
        resid_off_c = ro_raw - checkpoint.c_resid_off
        resid_def_c = rd_raw - checkpoint.c_resid_def
        off_v = prior_off_c + resid_off_c
        def_v = prior_def_c + resid_def_c
        if pos is not None:
            key = checkpoint.week_ord
            if key not in var_resid_cache:
                var_resid_cache[key] = (
                    residual_posterior_variance(
                        checkpoint.diag_off, cfg.offense_ridge, checkpoint.sigma2
                    ),
                    residual_posterior_variance(
                        checkpoint.diag_def, cfg.defense_ridge, checkpoint.sigma2
                    ),
                )
            var_ro, var_rd = var_resid_cache[key]
            v_off = float(var_ro[pos])
            v_def = float(var_rd[pos])
            exp_ro = float(checkpoint.exposure_off[pos])
            exp_rd = float(checkpoint.exposure_def[pos])
        else:
            v_off = checkpoint.sigma2 / cfg.offense_ridge
            v_def = checkpoint.sigma2 / cfg.defense_ridge
            exp_ro = 0.0
            exp_rd = 0.0
        var_prior_off = float(prior_fit.off_training_mse + seed.var_feat_off)
        var_prior_def = float(prior_fit.def_training_mse + seed.var_feat_def)
        sd_off = float(np.sqrt(max(v_off + var_prior_off, 0.0)))
        sd_def = float(np.sqrt(max(v_def + var_prior_def, 0.0)))
        if seed.prior_appearances == 0:
            fallback = "cold_no_prior_appearance"
        elif exp_ro <= 0 and exp_rd <= 0:
            fallback = "no_residual_exposure"
        elif seed.fallback_all_included:
            fallback = "league_fallback_skills"
        else:
            fallback = "supported"
        ratings.append(
            ImpactRating(
                player_id=str(int(seed_pid)),
                origin_date=day,
                season_start_year=int(fold.eval_season),
                team_id_at_origin=seed.last_prior_team_id or "",
                team_source=(
                    "last_prior_appearance_team"
                    if seed.last_prior_team_id
                    else "none_cold_no_prior_team"
                ),
                off_per100=float(off_v),
                def_per100=float(def_v),
                net_per100=float(off_v + def_v),
                prior_off_per100=float(prior_off_c),
                prior_def_per100=float(prior_def_c),
                residual_off_per100=float(resid_off_c),
                residual_def_per100=float(resid_def_c),
                uncertainty_off_per100=sd_off,
                uncertainty_def_per100=sd_def,
                uncertainty_net_per100=float(np.sqrt(sd_off**2 + sd_def**2)),
                scoring_intercept_per100=float(checkpoint.intercept_combined_centered),
                exposure_off_before_origin=float(
                    panel.exposure_before(int(seed_pid), int(dord), offense=True)
                ),
                exposure_def_before_origin=float(
                    panel.exposure_before(int(seed_pid), int(dord), offense=False)
                ),
                residual_exposure_off=float(exp_ro),
                residual_exposure_def=float(exp_rd),
                prior_appearances=int(seed.prior_appearances),
                fallback_status=fallback,
                skills_fallback_any_included=bool(seed.fallback_any_included),
                in_prior_evidence_universe=bool(seed.in_universe),
                appearing_on_origin_date=bool(seed.appearing),
                residual_fit_through=date.fromordinal(
                    int(checkpoint.train_max_known_ord)
                ).isoformat(),
                arm_status=str(seed.arm_status),
            )
        )

    y_eval = y[eval_mask]
    preds_eval = {
        "combined": pred_combined[eval_mask],
        "prior_only": pred_prior[eval_mask],
        "on_court_only": pred_oncourt[eval_mask],
    }
    metrics = {
        "n": int(len(y_eval)),
        "arms": {name: arm_metrics(y_eval, pred) for name, pred in preds_eval.items()},
    }
    week_codes = weeks_local[eval_mask].astype(np.int64)
    game_codes = games_local[eval_mask].astype(np.int64)
    contrasts = {
        "combined_minus_prior_only": paired_contrast(
            y_eval,
            preds_eval["combined"],
            preds_eval["prior_only"],
            week_codes,
            game_codes=game_codes,
            draws=int(cfg.bootstrap_draws),
            seed=int(cfg.bootstrap_seed),
        ),
        "combined_minus_on_court_only": paired_contrast(
            y_eval,
            preds_eval["combined"],
            preds_eval["on_court_only"],
            week_codes,
            game_codes=game_codes,
            draws=int(cfg.bootstrap_draws),
            seed=int(cfg.bootstrap_seed),
        ),
    }
    cold_eval = cold_poss[eval_mask]
    traded_eval = traded_poss[eval_mask]
    diagnostics = {
        "cold_possessions": _slice_arm_metrics(y_eval, preds_eval, cold_eval),
        "traded_possessions": _slice_arm_metrics(y_eval, preds_eval, traded_eval),
        "cold_share_eval_possessions": float(np.mean(cold_eval)) if len(cold_eval) else 0.0,
        "traded_share_eval_possessions": float(np.mean(traded_eval)) if len(traded_eval) else 0.0,
        "rating_rows": int(len(ratings)),
        "rating_rows_cold": int(
            sum(r.fallback_status == "cold_no_prior_appearance" for r in ratings)
        ),
        "rating_rows_no_residual_exposure": int(
            sum(r.fallback_status == "no_residual_exposure" for r in ratings)
        ),
        "rating_rows_low_residual_exposure_lt250": int(
            sum(r.residual_exposure_off < 250 or r.residual_exposure_def < 250 for r in ratings)
        ),
        "checkpoints": [
            {
                "week_monday": date.fromordinal(c.week_ord).isoformat(),
                "checkpoint_date": date.fromordinal(c.checkpoint_ord).isoformat(),
                "train_n": int(c.train_n),
                "train_max_known_day": date.fromordinal(c.train_max_known_ord).isoformat(),
                "intercept_residual": float(c.intercept_residual),
                "intercept_combined_centered": float(c.intercept_combined_centered),
                "c_prior_off": float(c.c_prior_off),
                "c_prior_def": float(c.c_prior_def),
                "c_resid_off": float(c.c_resid_off),
                "c_resid_def": float(c.c_resid_def),
                "sigma2_residual": float(c.sigma2),
                "fit_seconds": float(c.fit_seconds),
            }
            for c in checkpoints
        ],
    }
    timing = {
        "walk_seconds": round(float(walk_seconds), 6),
        "checkpoint_fit_seconds_total": round(float(total_fit_seconds), 6),
        "origin_day_batches": batch_seconds,
        "origin_day_batch_summary": {
            "n_eval_dates": int(len(eval_batch_seconds)),
            "mean_seconds": float(np.mean(eval_batch_seconds)) if eval_batch_seconds else None,
            "median_seconds": float(np.median(eval_batch_seconds)) if eval_batch_seconds else None,
            "max_seconds": float(np.max(eval_batch_seconds)) if eval_batch_seconds else None,
        },
        "total_seconds": round(float(time.perf_counter() - started), 6),
    }
    return FoldResult(
        spec=fold,
        ratings=ratings,
        metrics=metrics,
        contrasts=contrasts,
        diagnostics=diagnostics,
        checkpoints=checkpoints,
        timing=timing,
        eval_y=y_eval,
        eval_pred_combined=preds_eval["combined"],
        eval_pred_prior_only=preds_eval["prior_only"],
        eval_pred_on_court_only=preds_eval["on_court_only"],
        eval_week_ord=week_codes,
        eval_game_code=game_codes,
    )


def verdict_from_folds(
    fold_summaries: Mapping[str, Mapping[str, Any]],
    pooled_gold: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Development-evidence verdict (Gold/Silver are inspected folds)."""
    per_fold: dict[str, Any] = {}
    primary_labels = ("gold_2023_24", "gold_2024_25", "silver_2025_26")
    all_improve = True
    for label in primary_labels:
        summary = fold_summaries.get(label)
        if summary is None:
            all_improve = False
            per_fold[label] = {"missing": True}
            continue
        contrasts = summary.get("contrasts", {})
        entry: dict[str, Any] = {}
        for key in ("combined_minus_prior_only", "combined_minus_on_court_only"):
            con = contrasts.get(key, {})
            entry[key] = {
                "delta_mse": con.get("delta_mse"),
                "delta_level_free_mse": con.get("delta_level_free_mse"),
                "week_ci95": con.get("week_ci95"),
            }
            if not (
                isinstance(con.get("delta_mse"), float)
                and con["delta_mse"] < 0
                and isinstance(con.get("delta_level_free_mse"), float)
                and con["delta_level_free_mse"] < 0
            ):
                all_improve = False
        per_fold[label] = entry
    if all_improve:
        label_text = "combined_improves_on_both_baselines_each_primary_fold_development_evidence"
        recommendation = (
            "Combined rating is supported on development evidence (inspected folds, "
            "no prospective claim). Retain simpler baseline for any prospective use "
            "until a fresh-window evaluation."
        )
    else:
        label_text = "combined_not_supported_on_all_primary_folds_retain_simpler_baseline"
        recommendation = (
            "Withhold adoption: combining does not beat both simpler baselines on "
            "every primary fold (point estimate, raw and level-free). Keep the "
            "simpler baseline per issue falsification rule."
        )
    return {
        "verdict": label_text,
        "recommendation": recommendation,
        "basis": "primary folds gold_2023_24, gold_2024_25, silver_2025_26 (inspected development evidence); exploratory_2022_23 excluded",
        "per_fold": per_fold,
        "pooled_gold_descriptive": pooled_gold,
    }


# --- real-data orchestration -------------------------------------------------


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _fmt(value: float | None) -> float | str:
    return "" if value is None else round(float(value), 6)


RATING_FIELDNAMES: list[str] = [
    "player_id",
    "origin_date",
    "as_of_date",
    "season_start_year",
    "team_id_at_origin",
    "team_source",
    "off_per100",
    "def_per100",
    "net_per100",
    "o_impact",
    "d_impact",
    "total_impact",
    "prior_off_per100",
    "prior_def_per100",
    "residual_off_per100",
    "residual_def_per100",
    "uncertainty_off_per100",
    "uncertainty_def_per100",
    "uncertainty_net_per100",
    "scoring_intercept_per100",
    "exposure_off_before_origin",
    "exposure_def_before_origin",
    "residual_exposure_off",
    "residual_exposure_def",
    "prior_appearances",
    "fallback_status",
    "skills_fallback_any_included",
    "in_prior_evidence_universe",
    "appearing_on_origin_date",
    "residual_fit_through",
    "arm_status",
    "fold_label",
    "exploratory_pre_cutoff",
    "evidence_label",
]


def _rating_row(rating: ImpactRating, fold: FoldSpec) -> dict[str, Any]:
    return {
        "player_id": rating.player_id,
        "origin_date": rating.origin_date.isoformat(),
        "as_of_date": rating.origin_date.isoformat(),
        "season_start_year": rating.season_start_year,
        "team_id_at_origin": rating.team_id_at_origin,
        "team_source": rating.team_source,
        "off_per100": _fmt(rating.off_per100),
        "def_per100": _fmt(rating.def_per100),
        "net_per100": _fmt(rating.net_per100),
        "o_impact": _fmt(rating.off_per100),
        "d_impact": _fmt(rating.def_per100),
        "total_impact": _fmt(rating.net_per100),
        "prior_off_per100": _fmt(rating.prior_off_per100),
        "prior_def_per100": _fmt(rating.prior_def_per100),
        "residual_off_per100": _fmt(rating.residual_off_per100),
        "residual_def_per100": _fmt(rating.residual_def_per100),
        "uncertainty_off_per100": _fmt(rating.uncertainty_off_per100),
        "uncertainty_def_per100": _fmt(rating.uncertainty_def_per100),
        "uncertainty_net_per100": _fmt(rating.uncertainty_net_per100),
        "scoring_intercept_per100": _fmt(rating.scoring_intercept_per100),
        "exposure_off_before_origin": _fmt(rating.exposure_off_before_origin),
        "exposure_def_before_origin": _fmt(rating.exposure_def_before_origin),
        "residual_exposure_off": _fmt(rating.residual_exposure_off),
        "residual_exposure_def": _fmt(rating.residual_exposure_def),
        "prior_appearances": rating.prior_appearances,
        "fallback_status": rating.fallback_status,
        "skills_fallback_any_included": rating.skills_fallback_any_included,
        "in_prior_evidence_universe": rating.in_prior_evidence_universe,
        "appearing_on_origin_date": rating.appearing_on_origin_date,
        "residual_fit_through": rating.residual_fit_through,
        "arm_status": rating.arm_status,
        "fold_label": fold.label,
        "exploratory_pre_cutoff": fold.exploratory,
        "evidence_label": EVIDENCE_LABEL,
    }


def run_evidence(
    data_root: Path,
    split_root: Path,
    ratings_output: Path,
    *,
    bootstrap_draws: int = BOOTSTRAP_DRAWS,
    config: ImpactConfig | None = None,
) -> dict[str, Any]:
    """Full pinned replay. Writes the ratings CSV (exclusive) and returns evidence."""
    cfg = config or ImpactConfig(bootstrap_draws=int(bootstrap_draws))
    started = time.perf_counter()
    skills_cfg = SkillsConfig()
    load_seasons = tuple(range(skills_cfg.history_start_season, 2026))
    rows, load_info = load_player_games(data_root, load_seasons)
    ages, age_info = load_ages(data_root)
    fit = fit_params(rows, ages=ages, config=skills_cfg)
    scored = score_targets(
        iter_walk_evaluations(
            rows,
            fit.params,
            ages=ages,
            age_factors=fit.age_factors,
            eval_seasons=(2021, 2022),
            config=skills_cfg,
        ),
        draws=int(cfg.bootstrap_draws),
        seed=int(cfg.bootstrap_seed),
        config=skills_cfg,
    )
    table = selection_table(scored, fit)
    selection_map = {
        name: arm_from_recommendation(str(entry["selection_recommendation"]))
        for name, entry in table.items()
    }
    uncertainty_map = {name: str(entry["uncertainty_selection"]) for name, entry in table.items()}
    recomputed_holdbacks = sorted(
        name for name, status in uncertainty_map.items() if status == UNCERTAINTY_HOLDBACK
    )
    if recomputed_holdbacks != sorted(HELD_BACK_CHANNELS):
        raise ValueError(
            "recomputed #546 holdbacks differ from the frozen exclusion list: "
            f"{recomputed_holdbacks} != {list(HELD_BACK_CHANNELS)}"
        )
    del scored, table  # large scoring clusters; selection maps are retained

    panel, panel_audits = load_possession_panel(data_root, split_root, tuple(range(2019, 2026)))
    targets_by_season: dict[int, SeasonTargets] = {}
    for season in (2019, 2020, 2021, 2022):
        targets_by_season[season] = fit_season_targets(panel, season, cfg)
    examples_provider = WalkSkillProvider(
        rows,
        fit.params,
        ages=ages,
        age_factors=fit.age_factors,
        selection_map=None,
        config=skills_cfg,
    )
    all_examples = build_prior_examples(
        panel, examples_provider, targets_by_season, (2019, 2020, 2021, 2022)
    )
    del examples_provider

    folds = default_folds()
    fold_summaries: dict[str, Any] = {}
    pooled_store: dict[str, Any] = {}
    ratings_rows = 0
    ratings_output.parent.mkdir(parents=True, exist_ok=True)
    with ratings_output.open("x", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=RATING_FIELDNAMES)
        writer.writeheader()
        for fold in folds:
            examples_for_fold = [e for e in all_examples if e.season in fold.prior_seasons]
            prior_fit = fit_separate_priors(examples_for_fold, cfg)
            provider = WalkSkillProvider(
                rows,
                fit.params,
                ages=ages,
                age_factors=fit.age_factors,
                selection_map=selection_map,
                config=skills_cfg,
            )
            result = evaluate_fold(
                panel,
                provider,
                prior_fit,
                fold,
                uncertainty_map=uncertainty_map,
                config=cfg,
            )
            del provider
            for rating in result.ratings:
                writer.writerow(_rating_row(rating, fold))
                ratings_rows += 1
            fold_summaries[fold.label] = {
                "eval_season": int(fold.eval_season),
                "prior_seasons": list(fold.prior_seasons),
                "residual_start_season": int(fold.residual_start_season),
                "exploratory": bool(fold.exploratory),
                "prior_fit": prior_fit.diagnostics,
                "prior_n_off": int(prior_fit.n_off),
                "prior_n_def": int(prior_fit.n_def),
                "metrics": result.metrics,
                "contrasts": result.contrasts,
                "diagnostics": result.diagnostics,
                "timing": result.timing,
            }
            pooled_store[fold.label] = {
                "y": result.eval_y,
                "combined": result.eval_pred_combined,
                "prior_only": result.eval_pred_prior_only,
                "on_court_only": result.eval_pred_on_court_only,
                "weeks": result.eval_week_ord,
                "games": result.eval_game_code,
            }
            del result

    def _pooled(labels: tuple[str, ...]) -> dict[str, Any]:
        y = np.concatenate([pooled_store[label]["y"] for label in labels])
        preds = {
            "combined": np.concatenate([pooled_store[label]["combined"] for label in labels]),
            "prior_only": np.concatenate([pooled_store[label]["prior_only"] for label in labels]),
            "on_court_only": np.concatenate(
                [pooled_store[label]["on_court_only"] for label in labels]
            ),
        }
        weeks = np.concatenate([pooled_store[label]["weeks"] for label in labels])
        games = np.concatenate([pooled_store[label]["games"] for label in labels])
        return {
            "n": int(len(y)),
            "arms": {name: arm_metrics(y, p) for name, p in preds.items()},
            "combined_minus_prior_only": paired_contrast(
                y,
                preds["combined"],
                preds["prior_only"],
                weeks,
                game_codes=games,
                draws=int(cfg.bootstrap_draws),
                seed=int(cfg.bootstrap_seed),
            ),
            "combined_minus_on_court_only": paired_contrast(
                y,
                preds["combined"],
                preds["on_court_only"],
                weeks,
                game_codes=games,
                draws=int(cfg.bootstrap_draws),
                seed=int(cfg.bootstrap_seed),
            ),
        }

    pooled_gold = _pooled(("gold_2023_24", "gold_2024_25"))
    verdict = verdict_from_folds(fold_summaries, pooled_gold=pooled_gold)
    ratings_sha = _sha256_file(ratings_output)
    summary: dict[str, Any] = {
        "version": VERSION,
        "module_sha256": _sha256_file(Path(__file__)),
        "evidence_label": EVIDENCE_LABEL,
        "evidence_note": (
            "Retrospective development replay on pinned historical artifacts; "
            "observed_date equals game_date in the pins (proxy). Gold 2023-25 "
            "was previously inspected and Silver 2025-26 is development-exposed; "
            "no prospective claim is made."
        ),
        "telemetry_note": (
            "runtime_seconds, peak_memory_bytes, fit_seconds and per-origin-day "
            "batch timings are non-byte-reproducible across runs/machines."
        ),
        "config": {
            "offense_ridge": float(cfg.offense_ridge),
            "defense_ridge": float(cfg.defense_ridge),
            "solver": "bil.models.m12_luck.fit_effects (RAPMDesign/_solve_rapm, unit weights)",
            "prior_min_possessions": int(cfg.prior_min_possessions),
            "prior_weight_formula": "exposure/(exposure+1000)",
            "prior_ridge_spm": float(SPM_RIDGE),
            "target_label": "raw (#547 choose_for_548 verdict; no luck adjustment)",
            "residual_refresh_cadence": "weekly expanding window, first regular game date of each Eastern week",
            "prior_refresh_cadence": "daily at each origin (strictly-earlier #546 walk)",
            "selection_cutoff": cfg.selection_cutoff.isoformat(),
            "bootstrap_draws": int(cfg.bootstrap_draws),
            "bootstrap_seed": int(cfg.bootstrap_seed),
            "folds": [
                {
                    "label": f.label,
                    "eval_season": int(f.eval_season),
                    "prior_seasons": list(f.prior_seasons),
                    "residual_start_season": int(f.residual_start_season),
                    "exploratory": bool(f.exploratory),
                }
                for f in folds
            ],
        },
        "leakage_scheme": (
            "Per eval season Y: prior coefficients fit only on seasons <=Y-3 "
            "(skill snapshots at each training season start, strictly before "
            "that season, candidate arm only pre-cutoff; zero-prior RAPM "
            "targets from that season's regular possessions). Residual/oncourt "
            "training starts at season Y-2, disjoint from prior-fit seasons, "
            "and checkpoints train only on known_day strictly before the "
            "checkpoint week. Eval-season outcomes train nothing in their own "
            "fold. Skill arm selection/uncertainty holdbacks come from dev "
            "2021-23 (known by 2023-07-01) and are applied only at origins "
            "on/after the cutoff; pre-cutoff origins use the candidate arm."
        ),
        "recentering": (
            "Per checkpoint: prior contributions centered by their mean over "
            "training possessions (5 slots per possession); residual effects "
            "centered by residual-window fractional possession exposures. "
            "Constants are static per checkpoint (not recomputed over a "
            "shifting daily universe). Intercept adjusted by "
            "+5*c_off-5*c_def, preserving every possession prediction."
        ),
        "uncertainty_formula": (
            "Per side: Var = sigma2_resid/(diag(X'X)+ridge_side) [diagonal "
            "ridge posterior approximation] + prior_training_weighted_mse "
            "+ sum_supported (coef_j/scale_j)^2 * sd_j^2 [skill SD propagation, "
            "post-cutoff dev-supported included channels only]. SD = sqrt(Var); "
            "net SD = sqrt(sd_off^2+sd_def^2)."
        ),
        "contract_note": (
            "Verified #346 (m11-benchmark-protocol.md): total_impact = "
            "o_impact + d_impact, no intercept in the player total. Player net "
            "here is off+def exactly; scoring_intercept_per100 is preserved "
            "separately and possession prediction = intercept + sum(off) - "
            "sum(def) over fractional shares."
        ),
        "channel_inclusion": channel_inclusion_table(),
        "skills_selection": {
            "selection_map": selection_map,
            "uncertainty_map": uncertainty_map,
            "cutoff": cfg.selection_cutoff.isoformat(),
            "basis": "dev pooled 2021-22+2022-23 (recomputed via #546 score_targets/selection_table)",
            "fit_params_basis": "2019-20 fit seasons (#546 fit_params)",
            "route_used": "API objects (WalkEngine.snapshot -> extract_skill_features); #589 pregame CSV not consumed",
        },
        "inputs": {"player_games": load_info, "ages": age_info, "panel_seasons": panel_audits},
        "prior_season_targets": {
            str(s): {
                "intercept": float(t.intercept),
                "n_possessions": int(t.n_possessions),
                "players_with_off_exposure_ge_250": int(
                    np.count_nonzero(t.exposure_off >= cfg.prior_min_possessions)
                ),
                "players_with_def_exposure_ge_250": int(
                    np.count_nonzero(t.exposure_def >= cfg.prior_min_possessions)
                ),
            }
            for s, t in targets_by_season.items()
        },
        "folds": fold_summaries,
        "pooled_gold_descriptive": pooled_gold,
        "verdict": verdict,
        "ratings_csv": {
            "path": str(ratings_output),
            "rows": int(ratings_rows),
            "sha256": ratings_sha,
            "fieldnames": RATING_FIELDNAMES,
        },
        "runtime_seconds": round(time.perf_counter() - started, 3),
    }
    try:
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        summary["peak_memory_bytes"] = int(peak if sys.platform == "darwin" else peak * 1024)
    except (ValueError, OSError):
        summary["peak_memory_bytes"] = None
    return summary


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
    parser.add_argument("--split-root", type=Path, required=True)
    parser.add_argument(
        "--output", type=Path, required=True, help="evidence JSON (must not exist; outside repo)"
    )
    parser.add_argument(
        "--ratings-output",
        type=Path,
        required=True,
        help="daily ratings CSV (must not exist; outside repo)",
    )
    parser.add_argument("--bootstrap-draws", type=int, default=BOOTSTRAP_DRAWS)
    args = parser.parse_args(argv)
    output: Path = args.output.resolve()
    ratings_output: Path = args.ratings_output.resolve()
    for path in (output, ratings_output):
        _require_outside_repo(path)
        if path.exists():
            raise FileExistsError(f"refusing to overwrite output {path}")
    if output == ratings_output:
        raise FileExistsError("evidence and ratings outputs collide")
    summary = run_evidence(
        args.data_root.resolve(),
        args.split_root.resolve(),
        ratings_output,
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
                "verdict": summary["verdict"]["verdict"],
                "runtime_seconds": summary["runtime_seconds"],
                "ratings_rows": summary["ratings_csv"]["rows"],
                "output": str(output),
                "ratings_output": str(ratings_output),
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
