"""Opponent-style interactions on shot mix, turnovers and rebounds (#566, M12.7.2).

Predeclared, frozen test of exactly one interaction per named channel against
the same main-effects forecast with the interaction coefficient set to zero.
This module is new issue-specific code; it does not modify any frozen module
(``m12_events``, ``m12_shooting`` and ``m12_skills`` are imported, never
edited).

Frozen channel forms (declared before any evaluation; see
``CHANNEL_SPECS`` and the issue research note):

1. ``rim_share`` -- own rim pressure x opponent rim protection, outcome rim
   attempts / all chart attempts. Own trait (projected-minutes skills
   aggregate): ``fta_per_36 / fga_per_36 + rim_share``. Opponent trait:
   ``blk_per_36 + allowed_rim_pct`` where the allowed rim percentage is the
   opponent's strictly-prior expanding chart defence rate. Secondary,
   non-primary outcome on the same interaction covariate: effective FG%.
2. ``tov_rate`` -- own ball security x opponent pressure, outcome box TOV /
   true possessions (the #555 channel). Own trait ``-tov_per_36``, opponent
   trait ``stl_per_36``.
3. ``orb_share_box`` -- own offensive rebounding x opponent defensive
   rebounding weakness, outcome credited OREB / (OREB + opponent DREB) (the
   #555 channel). Own trait ``oreb_per_36``, opponent trait ``-dreb_per_36``.

Traits are #546 ``WalkEngine`` candidate-arm rates aggregated over the frozen
#39 ``project_minutes`` distribution (last ten strictly earlier team games,
rescaled to 240) for each side at each origin. Realized defenders, starters
and minutes never enter any forecast: the projected roster is a function of
strictly earlier box lines only, and skill snapshots are taken at the origin
Eastern-midnight clock.

Combination and fitting rules (frozen):

* Main-effects baseline ``p0`` is the offense+defense logit-additive shrunk
  forecast of #555 (``m12_events.forecast_rows`` candidate for ``tov_rate``
  and ``orb_share_box``; the identical frozen rule reimplemented generically
  in :func:`expanding_logit_baselines` for ``rim_share`` and the eFG
  secondary, mirroring :mod:`bil.models.m12_shooting` mix priors).
* The interaction covariate is the product of per-role expanding
  (strictly-prior-date) z-scores of the own and opponent traits. Same-date
  rows share the same prior statistics; mutating a future row cannot move an
  earlier covariate.
* One raw interaction coefficient ``beta`` per channel is fitted by penalized
  binomial likelihood with ``logit(p0)`` as offset, on opportunities from
  strictly prior *seasons* only, and frozen for the whole target season
  (expanding training window across seasons). The candidate is
  ``sigmoid(logit(p0) + beta * x)``; the control is the identical forecast
  with ``beta = 0``. Unsupported fits (thin training rows, thin trait
  coverage, or near-zero interaction variance) are suppressed to ``beta =
  0`` with a recorded reason -- suppression is the falsification default.
* Lagged #486 matchup evidence is a diagnostic overlay only. Where a
  strictly-earlier, trailing-365-day #486 aggregate for the defending team
  meets a frozen denominator gate, the opponent trait is replaced by that
  lagged allowed rate on the tracking arm; everywhere else the tracking arm
  falls back to the skills interaction (fallback identity). Full-schedule
  (skills fallback) results are primary; a tracking-subset gain alone can
  never qualify an interaction.
* Primary claims are the three channels on pooled Gold (2023-24 + 2024-25)
  binomial log loss, Holm-adjusted across the three predeclared tests.
  A channel qualifies only if the Gold log-loss delta is negative with
  Holm-adjusted p < 0.05, the paired Monday-week MAE interval is wholly
  below zero, both Gold seasons are negative, the unseen-pairing slice is
  negative, and the Gold-season coefficients were not suppressed. Dev folds
  (2021-22, 2022-23) and exposed Silver (2025-26) are reported for stability
  only.

Timing/evidence labels follow the shared M12 contract: daily Eastern-midnight
origin, strictly earlier ``game_date`` state, and
``retrospective_date_proxy`` labelling -- a development replay on pinned
artifacts, never a witnessed pregame claim.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import resource
import sys
import time
from collections import Counter, defaultdict, deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import numpy as np

from bil.models.m12_events import CHANNEL_BY_NAME as EVENT_CHANNEL_BY_NAME
from bil.models.m12_shooting import DEFAULT_MIX

VERSION = "m12-style-interactions-issue-566-v1"
TIME_BASIS = "retrospective_date_proxy"
REGULAR_PREFIX = "002"
BOOTSTRAP_DRAWS = 10_000
BOOTSTRAP_SEED = 535

PRIMARY_CHANNELS = ("rim_share", "tov_rate", "orb_share_box")
# Frozen suppression / fitting gates. None is tuned on an evaluation fold.
MIN_TRAINING_ROWS = 500
MIN_TRAIT_COVERAGE = 0.80
MIN_INTERACTION_SD = 0.10
RIDGE_BETA = 10.0
BETA_CLIP = 2.0
PROB_CLIP = (0.001, 0.999)
# Frozen tracking (#486) overlay gates: trailing window and denominator.
TRACKING_WINDOW_DAYS = 365
MIN_TRACKING_DENOMINATOR = 300.0
MIN_UNSEEN_ROWS_FOR_VERDICT = 50
# Frozen emergency prior for the eFG secondary when no league history exists.
EFG_PRIOR = 0.53
RIM_ALLOWED_PRIOR = 0.62


@dataclass(frozen=True)
class StyleChannelSpec:
    """One predeclared channel: outcome, trait coding, frozen prior/shrinkage."""

    name: str
    outcome_label: str
    own_trait_label: str
    opp_trait_label: str
    prior: float
    pseudo_count: float
    expected_beta_sign: int  # sign of beta expected under the frozen coding


CHANNEL_SPECS: dict[str, StyleChannelSpec] = {
    "rim_share": StyleChannelSpec(
        name="rim_share",
        outcome_label="rim attempts / all chart attempts (heaves excluded)",
        own_trait_label="fta_per_36/fga_per_36 + rim_share (projected skills)",
        opp_trait_label="blk_per_36 + allowed_rim_pct (prior chart defence)",
        prior=float(DEFAULT_MIX[0]),
        pseudo_count=250.0,
        expected_beta_sign=-1,
    ),
    "tov_rate": StyleChannelSpec(
        name="tov_rate",
        outcome_label="box TOV / true possessions (#555 tov_rate channel)",
        own_trait_label="-tov_per_36 (ball security, projected skills)",
        opp_trait_label="stl_per_36 (pressure, projected skills)",
        prior=float(EVENT_CHANNEL_BY_NAME["tov_rate"].prior),
        pseudo_count=float(EVENT_CHANNEL_BY_NAME["tov_rate"].pseudo_count),
        expected_beta_sign=-1,
    ),
    "orb_share_box": StyleChannelSpec(
        name="orb_share_box",
        outcome_label="credited OREB / (OREB + opponent DREB) (#555 channel)",
        own_trait_label="oreb_per_36 (projected skills)",
        opp_trait_label="-dreb_per_36 (defensive rebounding weakness)",
        prior=float(EVENT_CHANNEL_BY_NAME["orb_share_box"].prior),
        pseudo_count=float(EVENT_CHANNEL_BY_NAME["orb_share_box"].pseudo_count),
        expected_beta_sign=1,
    ),
}


def logit(p: float) -> float:
    p = min(max(p, PROB_CLIP[0]), PROB_CLIP[1])
    return math.log(p / (1.0 - p))


def sigmoid(x: float) -> float:
    if x >= 0:
        return 1.0 / (1.0 + math.exp(-x))
    exp_x = math.exp(x)
    return exp_x / (1.0 + exp_x)


def clip_prob(p: float) -> float:
    return min(max(p, PROB_CLIP[0]), PROB_CLIP[1])


def monday_week(day: date) -> date:
    """Monday of the Eastern calendar week containing ``day``."""
    return day - timedelta(days=day.weekday())


# --- trait aggregation over projected minutes ----------------------------------


def aggregate_player_traits(
    projected_minutes: Mapping[Any, float],
    player_traits: Mapping[str, Mapping[str, float | None]],
) -> tuple[dict[str, float | None], dict[str, float]]:
    """Minutes-weighted per-channel trait means over a projected roster.

    ``projected_minutes`` keys may be int (``project_minutes``) or str player
    ids; they are normalized to the str form used by skill states. A player
    with a ``None`` rate for a channel contributes neither numerator nor
    minutes to that channel (never a fake zero); coverage reports the
    minutes share that did contribute. The total projected minutes must be
    positive.
    """
    roster: dict[str, float] = {}
    for pid, minutes in projected_minutes.items():
        if minutes is None or float(minutes) < 0:
            raise ValueError(f"negative projected minutes for player {pid!r}")
        roster[str(pid)] = roster.get(str(pid), 0.0) + float(minutes)
    total = sum(roster.values())
    if total <= 0:
        raise ValueError("projected minutes must have a positive total")
    channels: set[str] = set()
    for traits in player_traits.values():
        channels.update(traits)
    aggregates: dict[str, float | None] = {}
    coverage: dict[str, float] = {}
    for channel in sorted(channels):
        covered_minutes = 0.0
        weighted = 0.0
        for pid, minutes in roster.items():
            rate = player_traits.get(pid, {}).get(channel)
            if rate is None:
                continue
            covered_minutes += minutes
            weighted += minutes * float(rate)
        aggregates[channel] = weighted / covered_minutes if covered_minutes > 0 else None
        coverage[channel] = covered_minutes / total
    return aggregates, coverage


def rim_pressure_trait(agg: Mapping[str, float | None]) -> float | None:
    """Own rim pressure: team FTA/FGA (ratio of aggregates) + rim share."""
    fta = agg.get("fta_per_36")
    fga = agg.get("fga_per_36")
    rim_share = agg.get("rim_share")
    if fta is None or fga is None or rim_share is None or fga <= 0:
        return None
    return fta / fga + rim_share


def rim_protection_trait(
    agg_opp: Mapping[str, float | None], allowed_rim_pct: float | None
) -> float | None:
    """Opponent rim protection: blk_per_36 + lagged allowed rim percentage."""
    blk = agg_opp.get("blk_per_36")
    if blk is None or allowed_rim_pct is None:
        return None
    return blk + allowed_rim_pct


def tov_security_trait(agg: Mapping[str, float | None]) -> float | None:
    """Own ball security, coded so higher is more secure."""
    tov = agg.get("tov_per_36")
    return None if tov is None else -tov


def pressure_trait(agg: Mapping[str, float | None]) -> float | None:
    return agg.get("stl_per_36")


def oreb_trait(agg: Mapping[str, float | None]) -> float | None:
    return agg.get("oreb_per_36")


def dreb_weakness_trait(agg: Mapping[str, float | None]) -> float | None:
    """Opponent defensive rebounding coded as weakness (higher = weaker)."""
    dreb = agg.get("dreb_per_36")
    return None if dreb is None else -dreb


# --- opportunities ---------------------------------------------------------------


@dataclass(frozen=True)
class StyleOpportunity:
    """One team-game side for one channel, with pregame traits and baseline.

    ``baseline_rate`` is the main-effects (offense+defense) forecast ``p0``.
    ``opp_trait_tracking`` / ``tracking_supported`` carry the lagged #486
    overlay trait and its frozen support gate; ``interaction``,
    ``interaction_tracking`` and ``unseen_pairing`` are filled by
    :func:`prepare_opportunities` using strictly-prior information only.
    The optional secondary triple is the rim channel's eFG outcome
    (fractional made-equivalents over FGA, with its own main-effects
    baseline).
    """

    channel: str
    game_id: str
    team_id: str
    opp_team_id: str
    season_start_year: int
    game_date: date
    events: float | None
    denominator: float | None
    baseline_rate: float
    own_trait: float | None
    opp_trait: float | None
    opp_trait_tracking: float | None = None
    tracking_supported: bool = False
    admitted: bool = True
    either_prior_top4: bool = False
    secondary_events: float | None = None
    secondary_denominator: float | None = None
    secondary_baseline_rate: float | None = None
    interaction: float = 0.0
    interaction_tracking: float = 0.0
    unseen_pairing: bool = True
    traits_present: bool = False

    def __post_init__(self) -> None:
        if self.channel not in CHANNEL_SPECS:
            raise ValueError(f"unknown style channel: {self.channel!r}")
        if self.game_id[:3] != REGULAR_PREFIX:
            raise ValueError(f"opportunity must be regular season 002: {self.game_id!r}")
        if not (0.0 < self.baseline_rate < 1.0):
            raise ValueError(f"baseline_rate outside (0,1): {self.baseline_rate}")

    @property
    def key(self) -> tuple[str, str, str]:
        return (self.channel, self.game_id, self.team_id)

    @property
    def actual_rate(self) -> float | None:
        if self.events is None or self.denominator is None or self.denominator <= 0:
            return None
        return self.events / self.denominator

    @property
    def secondary_actual_rate(self) -> float | None:
        if (
            self.secondary_events is None
            or self.secondary_denominator is None
            or self.secondary_denominator <= 0
        ):
            return None
        return self.secondary_events / self.secondary_denominator

    def usable(self, *, secondary: bool = False) -> bool:
        """Training/scoring eligibility: admitted with a positive denominator."""
        if not self.admitted:
            return False
        if secondary:
            return (
                self.secondary_events is not None
                and self.secondary_denominator is not None
                and self.secondary_denominator > 0
                and self.secondary_baseline_rate is not None
            )
        return self.events is not None and self.denominator is not None and self.denominator > 0


@dataclass
class _RunningStat:
    """Welford mean/variance over strictly-prior trait observations."""

    n: int = 0
    mean: float = 0.0
    m2: float = 0.0

    def add(self, value: float) -> None:
        self.n += 1
        delta = value - self.mean
        self.mean += delta / self.n
        self.m2 += delta * (value - self.mean)

    def sd(self) -> float:
        if self.n < 2:
            return 0.0
        return math.sqrt(max(self.m2 / self.n, 0.0))


def _z(value: float | None, stat: _RunningStat) -> float:
    if value is None:
        return 0.0
    sd = stat.sd()
    if sd <= 0:
        return 0.0
    return (value - stat.mean) / sd


def prepare_opportunities(
    opportunities: Sequence[StyleOpportunity],
) -> list[StyleOpportunity]:
    """Fill interaction covariates and unseen-pairing flags, past-only.

    Per channel, opportunities are processed in whole-date batches: every
    row of a date uses trait statistics and pairing history from strictly
    earlier dates only, then the date's admitted rows update both. The
    tracking interaction falls back to the skills interaction wherever the
    tracking trait is missing or unsupported (fallback identity). Output
    preserves input order.
    """
    prepared: dict[tuple[str, str, str], StyleOpportunity] = {}
    by_channel: dict[str, list[StyleOpportunity]] = defaultdict(list)
    for opp in opportunities:
        by_channel[opp.channel].append(opp)
    for channel, rows in by_channel.items():
        own_stat = _RunningStat()
        opp_stat = _RunningStat()
        track_stat = _RunningStat()
        seen_pairs: set[frozenset[str]] = set()
        by_date: dict[date, list[StyleOpportunity]] = defaultdict(list)
        for row in rows:
            by_date[row.game_date].append(row)
        for day in sorted(by_date):
            batch = by_date[day]
            for row in batch:
                z_own = _z(row.own_trait, own_stat)
                z_opp = _z(row.opp_trait, opp_stat)
                interaction = z_own * z_opp
                if row.tracking_supported and row.opp_trait_tracking is not None:
                    z_track = _z(row.opp_trait_tracking, track_stat)
                    interaction_tracking = z_own * z_track
                    traits_present = row.own_trait is not None and (
                        row.opp_trait_tracking is not None
                    )
                else:
                    interaction_tracking = interaction
                    traits_present = row.own_trait is not None and row.opp_trait is not None
                pair = frozenset((row.team_id, row.opp_team_id))
                prepared[row.key] = replace(
                    row,
                    interaction=interaction,
                    interaction_tracking=interaction_tracking,
                    unseen_pairing=pair not in seen_pairs,
                    traits_present=traits_present,
                )
            for row in batch:
                if not row.admitted:
                    continue
                if row.own_trait is not None:
                    own_stat.add(row.own_trait)
                if row.opp_trait is not None:
                    opp_stat.add(row.opp_trait)
                if row.tracking_supported and row.opp_trait_tracking is not None:
                    track_stat.add(row.opp_trait_tracking)
                seen_pairs.add(frozenset((row.team_id, row.opp_team_id)))
    return [prepared[opp.key] for opp in opportunities]


# --- generic expanding logit-additive baseline (rim share / eFG) -----------------


@dataclass(frozen=True)
class TeamGameCount:
    """Offense counts for one team-game side (baseline history input)."""

    game_id: str
    team_id: str
    opp_team_id: str
    game_date: date
    events: float | None
    denominator: float | None
    admitted: bool = True


def expanding_logit_baselines(
    rows: Sequence[TeamGameCount],
    *,
    prior: float,
    pseudo_count: float,
) -> dict[tuple[str, str], float]:
    """Main-effects baselines mirroring the #555 combination rule.

    For each team-game the baseline combines the team's shrunk strictly-prior
    offence rate with the opponent's shrunk strictly-prior defence rate
    (the opponent's offence counts against this team) around the
    strictly-prior league rate, logit-additively, exactly as
    ``m12_events._forecast_channel`` does for probability channels. State
    updates in whole-date batches from admitted rows only, so same-day and
    future rows never enter an earlier baseline.
    """
    pairs = {(row.game_id, row.team_id): row for row in rows}
    by_date: dict[date, list[TeamGameCount]] = defaultdict(list)
    for row in rows:
        opp = pairs.get((row.game_id, row.opp_team_id))
        if opp is not None and opp.opp_team_id == row.team_id:
            by_date[row.game_date].append(row)
    league_events = 0.0
    league_denominator = 0.0
    offense: dict[str, list[float]] = defaultdict(lambda: [0.0, 0.0])
    defense: dict[str, list[float]] = defaultdict(lambda: [0.0, 0.0])
    out: dict[tuple[str, str], float] = {}
    for day in sorted(by_date):
        batch = by_date[day]
        league = league_events / league_denominator if league_denominator > 0 else prior
        league_clipped = clip_prob(league)
        for row in batch:
            off_events, off_den = offense.get(row.team_id, [0.0, 0.0])
            def_events, def_den = defense.get(row.opp_team_id, [0.0, 0.0])
            has_off = off_den > 0
            has_def = def_den > 0
            off_rate = (
                (off_events + pseudo_count * league) / (off_den + pseudo_count)
                if has_off
                else league
            )
            def_rate = (
                (def_events + pseudo_count * league) / (def_den + pseudo_count)
                if has_def
                else league
            )
            if has_off and has_def:
                combined = sigmoid(logit(off_rate) + logit(def_rate) - logit(league_clipped))
            elif has_off:
                combined = off_rate
            elif has_def:
                combined = def_rate
            else:
                combined = league
            out[(row.game_id, row.team_id)] = clip_prob(combined)
        for row in batch:
            if not row.admitted or row.events is None or row.denominator is None:
                continue
            if row.denominator <= 0:
                continue
            league_events += row.events
            league_denominator += row.denominator
            cell = offense[row.team_id]
            cell[0] += row.events
            cell[1] += row.denominator
            opp = pairs[(row.game_id, row.opp_team_id)]
            if opp.events is not None and opp.denominator is not None and opp.denominator > 0:
                def_cell = defense[row.team_id]
                def_cell[0] += opp.events
                def_cell[1] += opp.denominator
    return out


# --- interaction coefficient fitting ----------------------------------------------


@dataclass(frozen=True)
class BetaFit:
    channel: str
    outcome: str  # "primary" | "tracking" | "secondary_efg"
    fit_seasons_before: int | None  # target season Y; trained on seasons < Y
    beta: float
    suppressed: bool
    reason: str
    n_train: int
    train_events: float
    train_denominator: float
    interaction_sd: float
    trait_coverage: float


def _outcome_values(
    opp: StyleOpportunity, outcome: str
) -> tuple[float, float, float, float, bool] | None:
    """(events, denominator, baseline, interaction, traits_present) or None."""
    if outcome == "secondary_efg":
        if not opp.usable(secondary=True):
            return None
        assert opp.secondary_events is not None and opp.secondary_denominator is not None
        assert opp.secondary_baseline_rate is not None
        present = opp.own_trait is not None and opp.opp_trait is not None
        return (
            opp.secondary_events,
            opp.secondary_denominator,
            opp.secondary_baseline_rate,
            opp.interaction,
            present,
        )
    if not opp.usable():
        return None
    assert opp.events is not None and opp.denominator is not None
    if outcome == "tracking":
        # Fallback identity: where tracking is unsupported the tracking
        # covariate is the skills covariate, so coverage counts the prepared
        # traits-present flag (skills present, or tracking present if supported).
        return (
            opp.events,
            opp.denominator,
            opp.baseline_rate,
            opp.interaction_tracking,
            opp.traits_present,
        )
    present = opp.own_trait is not None and opp.opp_trait is not None
    return (opp.events, opp.denominator, opp.baseline_rate, opp.interaction, present)


def fit_interaction_beta(
    opportunities: Sequence[StyleOpportunity],
    *,
    channel: str,
    outcome: str = "primary",
    target_season: int | None = None,
    seasons_before: int | None = None,
) -> BetaFit:
    """Fit one penalized interaction coefficient on strictly prior seasons.

    Training rows are usable opportunities of ``channel`` with
    ``season_start_year < seasons_before`` (when given). The likelihood is
    binomial over trials with offset ``logit(baseline_rate)`` and a frozen
    ridge penalty; the 1-D Newton solve is deterministic. Thin training
    evidence suppresses the coefficient to zero with a recorded reason.
    """
    collected: list[tuple[float, float, float, float, bool]] = []
    for opp in opportunities:
        if opp.channel != channel:
            continue
        if seasons_before is not None and opp.season_start_year >= seasons_before:
            continue
        values = _outcome_values(opp, outcome)
        if values is not None:
            collected.append(values)
    n_train = len(collected)
    train_events = float(sum(v[0] for v in collected))
    train_denominator = float(sum(v[1] for v in collected))
    if collected:
        present_share = sum(1 for v in collected if v[4]) / len(collected)
        x_all = np.array([v[3] for v in collected], dtype=np.float64)
        interaction_sd = float(np.std(x_all)) if len(x_all) else 0.0
    else:
        present_share = 0.0
        interaction_sd = 0.0

    def suppressed(reason: str) -> BetaFit:
        return BetaFit(
            channel=channel,
            outcome=outcome,
            fit_seasons_before=target_season,
            beta=0.0,
            suppressed=True,
            reason=reason,
            n_train=n_train,
            train_events=train_events,
            train_denominator=train_denominator,
            interaction_sd=interaction_sd,
            trait_coverage=present_share,
        )

    if n_train < MIN_TRAINING_ROWS:
        return suppressed("thin_training_rows")
    if present_share < MIN_TRAIT_COVERAGE:
        return suppressed("thin_trait_coverage")
    if interaction_sd < MIN_INTERACTION_SD:
        return suppressed("thin_interaction_variance")
    events = np.array([v[0] for v in collected], dtype=np.float64)
    denom = np.array([v[1] for v in collected], dtype=np.float64)
    offset = np.array([logit(min(max(v[2], 1e-6), 1.0 - 1e-6)) for v in collected])
    x = np.array([v[3] for v in collected], dtype=np.float64)
    beta = 0.0
    for _ in range(100):
        eta = offset + beta * x
        p = np.where(
            eta >= 0,
            1.0 / (1.0 + np.exp(-np.minimum(eta, 60.0))),
            np.exp(np.maximum(eta, -60.0)) / (1.0 + np.exp(np.maximum(eta, -60.0))),
        )
        grad = float(np.sum((events - denom * p) * x) - RIDGE_BETA * beta)
        hess = float(-np.sum(denom * p * (1.0 - p) * x * x) - RIDGE_BETA)
        if hess == 0.0:
            break
        step = -grad / hess
        step = min(max(step, -1.0), 1.0)
        beta += step
        beta = min(max(beta, -BETA_CLIP), BETA_CLIP)
        if abs(step) < 1e-12:
            break
    return BetaFit(
        channel=channel,
        outcome=outcome,
        fit_seasons_before=target_season,
        beta=float(beta),
        suppressed=False,
        reason="fitted_prior_seasons_only",
        n_train=n_train,
        train_events=train_events,
        train_denominator=train_denominator,
        interaction_sd=interaction_sd,
        trait_coverage=present_share,
    )


# --- prediction ---------------------------------------------------------------------


@dataclass(frozen=True)
class StylePrediction:
    channel: str
    game_id: str
    team_id: str
    opp_team_id: str
    season_start_year: int
    game_date: date
    control_rate: float
    candidate_rate: float
    candidate_tracking_rate: float
    beta: float
    beta_tracking: float
    suppressed: bool
    secondary_control_rate: float | None = None
    secondary_candidate_rate: float | None = None
    secondary_beta: float | None = None
    secondary_suppressed: bool = False


def predict_opportunities(
    opportunities: Sequence[StyleOpportunity],
) -> tuple[list[StylePrediction], list[BetaFit]]:
    """Walk-forward per-season predictions for prepared opportunities.

    For each target season the coefficient is fitted on strictly prior
    seasons only (expanding window) and frozen for the season. The control
    is the identical main-effects baseline with coefficient zero, so a
    suppressed fit reproduces the control exactly.
    """
    seasons = sorted({opp.season_start_year for opp in opportunities})
    fits: list[BetaFit] = []
    fit_by_key: dict[tuple[str, int, str], BetaFit] = {}
    for channel in PRIMARY_CHANNELS:
        for season in seasons:
            for outcome in ("primary", "tracking"):
                fit = fit_interaction_beta(
                    opportunities,
                    channel=channel,
                    outcome=outcome,
                    target_season=season,
                    seasons_before=season,
                )
                fits.append(fit)
                fit_by_key[(channel, season, outcome)] = fit
            if channel == "rim_share":
                fit_efg = fit_interaction_beta(
                    opportunities,
                    channel=channel,
                    outcome="secondary_efg",
                    target_season=season,
                    seasons_before=season,
                )
                fits.append(fit_efg)
                fit_by_key[(channel, season, "secondary_efg")] = fit_efg
    predictions: list[StylePrediction] = []
    for opp in opportunities:
        primary = fit_by_key[(opp.channel, opp.season_start_year, "primary")]
        tracking = fit_by_key[(opp.channel, opp.season_start_year, "tracking")]
        control = clip_prob(opp.baseline_rate)
        candidate = clip_prob(sigmoid(logit(control) + primary.beta * opp.interaction))
        candidate_tracking = clip_prob(
            sigmoid(logit(control) + tracking.beta * opp.interaction_tracking)
        )
        secondary_control: float | None = None
        secondary_candidate: float | None = None
        secondary_beta: float | None = None
        secondary_suppressed = False
        if opp.secondary_baseline_rate is not None:
            efg_fit = fit_by_key[(opp.channel, opp.season_start_year, "secondary_efg")]
            secondary_control = clip_prob(opp.secondary_baseline_rate)
            secondary_candidate = clip_prob(
                sigmoid(logit(secondary_control) + efg_fit.beta * opp.interaction)
            )
            secondary_beta = efg_fit.beta
            secondary_suppressed = efg_fit.suppressed
        predictions.append(
            StylePrediction(
                channel=opp.channel,
                game_id=opp.game_id,
                team_id=opp.team_id,
                opp_team_id=opp.opp_team_id,
                season_start_year=opp.season_start_year,
                game_date=opp.game_date,
                control_rate=control,
                candidate_rate=candidate,
                candidate_tracking_rate=candidate_tracking,
                beta=primary.beta,
                beta_tracking=tracking.beta,
                suppressed=primary.suppressed,
                secondary_control_rate=secondary_control,
                secondary_candidate_rate=secondary_candidate,
                secondary_beta=secondary_beta,
                secondary_suppressed=secondary_suppressed,
            )
        )
    predictions.sort(key=lambda p: (p.channel, p.game_date, p.game_id, p.team_id))
    return predictions, fits


# --- scoring -------------------------------------------------------------------------


def row_logloss(events: float, denominator: float, p: float) -> float:
    """Per-trial binomial log loss for one opportunity row."""
    p = min(max(p, 1e-6), 1.0 - 1e-6)
    return -(events * math.log(p) + (denominator - events) * math.log(1.0 - p)) / denominator


def cluster_bootstrap(
    deltas: Sequence[float],
    clusters: Sequence[str],
    *,
    draws: int = BOOTSTRAP_DRAWS,
    seed: int = BOOTSTRAP_SEED,
    weights: Sequence[float] | None = None,
) -> dict[str, Any]:
    """Paired Monday-week cluster bootstrap: mean, percentile CI, two-sided p.

    With ``weights`` (trial denominators for log-loss deltas) cluster sums
    are weighted sums, so the estimate aligns with the trial-weighted paired
    delta. Two-sided p uses the (k+1)/(B+1) correction, never an exact 0.
    """
    if not deltas or len(clusters) != len(deltas):
        return {"estimate": None, "ci95": None, "p_two_sided": None, "n": 0, "clusters": 0}
    if weights is not None and len(weights) != len(deltas):
        return {"estimate": None, "ci95": None, "p_two_sided": None, "n": 0, "clusters": 0}
    weight_list = [1.0] * len(deltas) if weights is None else [float(w) for w in weights]
    grouped: dict[str, list[int]] = defaultdict(list)
    for index, cluster in enumerate(clusters):
        grouped[str(cluster)].append(index)
    keys = sorted(grouped)
    total_weight = sum(weight_list)
    estimate = (
        float(sum(w * d for w, d in zip(weight_list, deltas, strict=True)) / total_weight)
        if total_weight > 0
        else None
    )
    if len(keys) < 2:
        return {
            "estimate": estimate,
            "ci95": None,
            "p_two_sided": None,
            "n": len(deltas),
            "clusters": len(keys),
        }
    week_delta = np.array(
        [sum(weight_list[i] * deltas[i] for i in grouped[key]) for key in keys],
        dtype=np.float64,
    )
    week_n = np.array([sum(weight_list[i] for i in grouped[key]) for key in keys], dtype=np.float64)
    rng = np.random.Generator(np.random.PCG64(seed))
    means: list[float] = []
    chunk = 1_000
    for start in range(0, draws, chunk):
        count = min(chunk, draws - start)
        picks = rng.integers(0, len(keys), size=(count, len(keys)))
        sampled_delta = week_delta[picks].sum(axis=1)
        sampled_n = week_n[picks].sum(axis=1)
        means.extend((sampled_delta / sampled_n).tolist())
    means_arr = np.asarray(means, dtype=np.float64)
    low, high = np.percentile(means_arr, [2.5, 97.5]).tolist()
    n_boot = int(len(means_arr))
    if estimate is not None and estimate < 0:
        beyond = int(np.sum(means_arr >= 0.0))
        p_value = 2.0 * (beyond + 1) / (n_boot + 1) if n_boot else 1.0
    elif estimate is not None and estimate > 0:
        beyond = int(np.sum(means_arr <= 0.0))
        p_value = 2.0 * (beyond + 1) / (n_boot + 1) if n_boot else 1.0
    else:
        p_value = 1.0
    return {
        "estimate": estimate,
        "ci95": [float(low), float(high)],
        "p_two_sided": min(p_value, 1.0),
        "n": len(deltas),
        "clusters": len(keys),
    }


def holm_adjust(pvalues: Mapping[str, float | None]) -> dict[str, float | None]:
    """Holm step-down adjusted p-values over the supplied family."""
    present = [(name, value) for name, value in pvalues.items() if value is not None]
    total = len(present)
    ordered = sorted(present, key=lambda item: item[1])
    adjusted: dict[str, float | None] = {name: None for name in pvalues}
    running_max = 0.0
    for rank, (name, value) in enumerate(ordered):
        multiplier = total - rank
        running_max = max(running_max, multiplier * float(value))
        adjusted[name] = min(running_max, 1.0)
    return adjusted


SLICES: tuple[tuple[str, tuple[int, ...]], ...] = (
    ("dev_2021_22", (2021,)),
    ("dev_2022_23", (2022,)),
    ("dev_pooled", (2021, 2022)),
    ("gold_2023_24", (2023,)),
    ("gold_2024_25", (2024,)),
    ("gold_pooled", (2023, 2024)),
    ("silver_2025_26", (2025,)),
)


def _channel_metrics(
    rows: list[tuple[StyleOpportunity, StylePrediction]],
    *,
    draws: int,
    seed: int,
    bootstrap: bool = True,
    use_tracking: bool = False,
) -> dict[str, Any]:
    scored = [(opp, pred) for opp, pred in rows if opp.usable() and opp.actual_rate is not None]
    if use_tracking:
        # Score the tracking-overlay arm against control on these rows.
        scored = [
            (opp, replace(pred, candidate_rate=pred.candidate_tracking_rate))
            for opp, pred in scored
        ]
    out: dict[str, Any] = {
        "candidate_arm": "tracking_overlay" if use_tracking else "skills_candidate",
        "rows_scored": len(scored),
        "games_scored": len({opp.game_id for opp, _ in scored}),
        "actual_events": float(sum(float(opp.events or 0.0) for opp, _ in scored)),
        "actual_denominator": float(sum(float(opp.denominator or 0.0) for opp, _ in scored)),
    }
    if not scored:
        out["scoring"] = "undefined_no_scored_rows"
        return out
    trials = out["actual_denominator"]
    mae_cand = float(
        np.mean([abs((opp.actual_rate or 0.0) - pred.candidate_rate) for opp, pred in scored])
    )
    mae_ctrl = float(
        np.mean([abs((opp.actual_rate or 0.0) - pred.control_rate) for opp, pred in scored])
    )
    ll_cand = (
        sum(
            float(opp.denominator or 0.0)
            * row_logloss(
                float(opp.events or 0.0), float(opp.denominator or 1.0), pred.candidate_rate
            )
            for opp, pred in scored
        )
        / trials
    )
    ll_ctrl = (
        sum(
            float(opp.denominator or 0.0)
            * row_logloss(
                float(opp.events or 0.0), float(opp.denominator or 1.0), pred.control_rate
            )
            for opp, pred in scored
        )
        / trials
    )
    out.update(
        {
            "mae_rate_candidate": mae_cand,
            "mae_rate_control": mae_ctrl,
            "paired_delta_mae": mae_cand - mae_ctrl,
            "logloss_per_trial_candidate": float(ll_cand),
            "logloss_per_trial_control": float(ll_ctrl),
            "paired_delta_logloss": float(ll_cand - ll_ctrl),
            "mean_predicted_candidate": float(
                sum(float(opp.denominator or 0.0) * pred.candidate_rate for opp, pred in scored)
                / trials
            ),
            "mean_predicted_control": float(
                sum(float(opp.denominator or 0.0) * pred.control_rate for opp, pred in scored)
                / trials
            ),
            "actual_rate_trial_weighted": float(out["actual_events"] / trials) if trials else None,
        }
    )
    if bootstrap:
        weeks = [monday_week(opp.game_date).isoformat() for opp, _ in scored]
        mae_deltas = [
            abs((opp.actual_rate or 0.0) - pred.candidate_rate)
            - abs((opp.actual_rate or 0.0) - pred.control_rate)
            for opp, pred in scored
        ]
        ll_deltas = [
            row_logloss(
                float(opp.events or 0.0), float(opp.denominator or 1.0), pred.candidate_rate
            )
            - row_logloss(
                float(opp.events or 0.0), float(opp.denominator or 1.0), pred.control_rate
            )
            for opp, pred in scored
        ]
        out["paired_mae_week"] = cluster_bootstrap(mae_deltas, weeks, draws=draws, seed=seed)
        # Trial-weighted: estimate aligns with paired_delta_logloss.
        out["paired_logloss_week"] = cluster_bootstrap(
            ll_deltas,
            weeks,
            draws=draws,
            seed=seed,
            weights=[float(opp.denominator or 0.0) for opp, _ in scored],
        )
    return out


def _secondary_metrics(
    rows: list[tuple[StyleOpportunity, StylePrediction]],
    *,
    draws: int,
    seed: int,
) -> dict[str, Any]:
    scored = [
        (opp, pred)
        for opp, pred in rows
        if opp.usable(secondary=True)
        and opp.secondary_actual_rate is not None
        and pred.secondary_candidate_rate is not None
        and pred.secondary_control_rate is not None
    ]
    out: dict[str, Any] = {"rows_scored": len(scored), "kind": "efg_secondary_mae_only"}
    if not scored:
        out["scoring"] = "undefined_no_scored_rows"
        return out
    mae_cand = float(
        np.mean(
            [
                abs((opp.secondary_actual_rate or 0.0) - (pred.secondary_candidate_rate or 0.0))
                for opp, pred in scored
            ]
        )
    )
    mae_ctrl = float(
        np.mean(
            [
                abs((opp.secondary_actual_rate or 0.0) - (pred.secondary_control_rate or 0.0))
                for opp, pred in scored
            ]
        )
    )
    weeks = [monday_week(opp.game_date).isoformat() for opp, _ in scored]
    deltas = [
        abs((opp.secondary_actual_rate or 0.0) - (pred.secondary_candidate_rate or 0.0))
        - abs((opp.secondary_actual_rate or 0.0) - (pred.secondary_control_rate or 0.0))
        for opp, pred in scored
    ]
    out.update(
        {
            "mae_rate_candidate": mae_cand,
            "mae_rate_control": mae_ctrl,
            "paired_delta_mae": mae_cand - mae_ctrl,
            "paired_mae_week": cluster_bootstrap(deltas, weeks, draws=draws, seed=seed),
        }
    )
    return out


def _slice_metrics(
    rows: list[tuple[StyleOpportunity, StylePrediction]],
    *,
    draws: int,
    seed: int,
) -> dict[str, Any]:
    """Gold-slice diagnostics: unseen pairing, top-team exclusion, tracking."""
    slices: dict[str, Any] = {}
    unseen = [pair for pair in rows if pair[0].unseen_pairing]
    slices["unseen_pairing"] = _channel_metrics(unseen, draws=draws, seed=seed)
    without_top = [pair for pair in rows if not pair[0].either_prior_top4]
    slices["excluding_prior_season_top4_either_side"] = _channel_metrics(
        without_top, draws=draws, seed=seed
    )
    supported = [pair for pair in rows if pair[0].tracking_supported]
    # Supported-row slice scores the TRACKING arm vs control (diagnostic
    # only); tracking-vs-skills remains the separate overlay slice below.
    slices["tracking_supported_diagnostic_only"] = _channel_metrics(
        supported, draws=draws, seed=seed, use_tracking=True
    )
    # Tracking overlay vs skills candidate and vs control (diagnostic only).
    overlay_rows = [
        (opp, pred) for opp, pred in rows if opp.usable() and opp.actual_rate is not None
    ]
    if overlay_rows:
        trials = sum(float(opp.denominator or 0.0) for opp, _ in overlay_rows)
        ll_track = (
            sum(
                float(opp.denominator or 0.0)
                * row_logloss(
                    float(opp.events or 0.0),
                    float(opp.denominator or 1.0),
                    pred.candidate_tracking_rate,
                )
                for opp, pred in overlay_rows
            )
            / trials
        )
        ll_skills = (
            sum(
                float(opp.denominator or 0.0)
                * row_logloss(
                    float(opp.events or 0.0), float(opp.denominator or 1.0), pred.candidate_rate
                )
                for opp, pred in overlay_rows
            )
            / trials
        )
        weeks = [monday_week(opp.game_date).isoformat() for opp, _ in overlay_rows]
        deltas = [
            row_logloss(
                float(opp.events or 0.0),
                float(opp.denominator or 1.0),
                pred.candidate_tracking_rate,
            )
            - row_logloss(
                float(opp.events or 0.0), float(opp.denominator or 1.0), pred.candidate_rate
            )
            for opp, pred in overlay_rows
        ]
        slices["tracking_overlay_diagnostic_only"] = {
            "rows_scored": len(overlay_rows),
            "trials": trials,
            "logloss_tracking_overlay": float(ll_track),
            "logloss_skills_candidate": float(ll_skills),
            "paired_delta_logloss_tracking_minus_skills": float(ll_track - ll_skills),
            "paired_logloss_week": cluster_bootstrap(
                deltas,
                weeks,
                draws=draws,
                seed=seed,
                weights=[float(opp.denominator or 0.0) for opp, _ in overlay_rows],
            ),
            "note": "diagnostic only; a tracking-subset or overlay gain cannot qualify a channel",
        }
    return slices


def score_predictions(
    opportunities: Sequence[StyleOpportunity],
    predictions: Sequence[StylePrediction],
    *,
    beta_fits: Sequence[BetaFit] = (),
    draws: int = BOOTSTRAP_DRAWS,
    seed: int = BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """Per-fold/per-channel scores, Gold slices, Holm adjustment and verdicts."""
    opp_by_key = {opp.key: opp for opp in opportunities}
    pred_by_key = {(p.channel, p.game_id, p.team_id): p for p in predictions}
    pairs: list[tuple[StyleOpportunity, StylePrediction]] = []
    for key, pred in pred_by_key.items():
        opp = opp_by_key.get(key)
        if opp is not None:
            pairs.append((opp, pred))
    folds: dict[str, Any] = {}
    for slice_name, seasons in SLICES:
        members = [pair for pair in pairs if pair[0].season_start_year in seasons]
        if not members and not any(opp.season_start_year in seasons for opp in opportunities):
            continue
        fold_out: dict[str, Any] = {
            "seasons": list(seasons),
            "team_games": len(members),
            "games": len({opp.game_id for opp, _ in members}),
            "weeks": len({monday_week(opp.game_date) for opp, _ in members}),
            "channels": {},
        }
        for channel in PRIMARY_CHANNELS:
            rows = [pair for pair in members if pair[0].channel == channel]
            channel_out = _channel_metrics(rows, draws=draws, seed=seed)
            if channel == "rim_share":
                channel_out["efg_secondary"] = _secondary_metrics(rows, draws=draws, seed=seed)
            fold_out["channels"][channel] = channel_out
        folds[slice_name] = fold_out
    gold_members = [pair for pair in pairs if pair[0].season_start_year in (2023, 2024)]
    gold_slices: dict[str, Any] = {}
    for channel in PRIMARY_CHANNELS:
        rows = [pair for pair in gold_members if pair[0].channel == channel]
        gold_slices[channel] = _slice_metrics(rows, draws=draws, seed=seed)
        if channel == "rim_share":
            gold_slices[channel]["efg_secondary"] = _secondary_metrics(rows, draws=draws, seed=seed)
    raw_p: dict[str, float | None] = {}
    for channel in PRIMARY_CHANNELS:
        gold = folds.get("gold_pooled", {}).get("channels", {}).get(channel, {})
        week = gold.get("paired_logloss_week") or {}
        raw_p[channel] = week.get("p_two_sided") if isinstance(week, dict) else None
    adjusted = holm_adjust(raw_p)
    fit_lookup = {(fit.channel, fit.fit_seasons_before, fit.outcome): fit for fit in beta_fits}
    primary: dict[str, Any] = {}
    for channel in PRIMARY_CHANNELS:
        gold = folds.get("gold_pooled", {}).get("channels", {}).get(channel, {})
        mae_week = gold.get("paired_mae_week") or {}
        unseen_metrics = gold_slices.get(channel, {}).get("unseen_pairing", {})
        holm_p = adjusted.get(channel)
        checks: dict[str, Any] = {
            "gold_logloss_delta_negative": bool(
                gold.get("paired_delta_logloss") is not None
                and float(gold["paired_delta_logloss"]) < 0
            ),
            "holm_p_below_0_05": bool(holm_p is not None and holm_p < 0.05),
            "gold_mae_week_ci_wholly_below_zero": bool(
                isinstance(mae_week, dict)
                and mae_week.get("ci95") is not None
                and float(mae_week["ci95"][1]) < 0
            ),
            "both_gold_seasons_logloss_negative": bool(
                float(
                    folds.get("gold_2023_24", {})
                    .get("channels", {})
                    .get(channel, {})
                    .get("paired_delta_logloss", 1.0)
                )
                < 0
                and float(
                    folds.get("gold_2024_25", {})
                    .get("channels", {})
                    .get(channel, {})
                    .get("paired_delta_logloss", 1.0)
                )
                < 0
            ),
            "unseen_slice_logloss_negative": bool(
                unseen_metrics.get("rows_scored", 0) >= MIN_UNSEEN_ROWS_FOR_VERDICT
                and unseen_metrics.get("paired_delta_logloss") is not None
                and float(unseen_metrics["paired_delta_logloss"]) < 0
            ),
            "gold_betas_not_suppressed": bool(
                fit_lookup.get((channel, 2023, "primary")) is not None
                and fit_lookup.get((channel, 2024, "primary")) is not None
                and not fit_lookup[(channel, 2023, "primary")].suppressed
                and not fit_lookup[(channel, 2024, "primary")].suppressed
            ),
        }
        qualified = all(checks.values())
        primary[channel] = {
            "gold_pooled": gold,
            "raw_p_logloss_week": raw_p.get(channel),
            "holm_adjusted_p": adjusted.get(channel),
            "unseen_slice_rows": int(unseen_metrics.get("rows_scored", 0) or 0),
            "unseen_slice_empty": int(unseen_metrics.get("rows_scored", 0) or 0) == 0,
            "checks": checks,
            "qualified": qualified,
            "verdict": (
                "qualified_for_adoption_review"
                if qualified
                else "not_qualified_suppress_interaction_keep_main_effects_control"
            ),
            "expected_beta_sign": CHANNEL_SPECS[channel].expected_beta_sign,
            "gold_betas": {
                str(season): (
                    {
                        "beta": fit_lookup[(channel, season, "primary")].beta,
                        "suppressed": fit_lookup[(channel, season, "primary")].suppressed,
                        "reason": fit_lookup[(channel, season, "primary")].reason,
                        "n_train": fit_lookup[(channel, season, "primary")].n_train,
                    }
                    if (channel, season, "primary") in fit_lookup
                    else None
                )
                for season in (2023, 2024)
            },
        }
    if "gold_pooled" in folds:
        folds["gold_pooled"]["slices_diagnostic"] = gold_slices
    return {
        "version": VERSION,
        "time_basis": TIME_BASIS,
        "bootstrap": {"draws": draws, "seed": seed, "cluster": "monday_sunday_eastern_week"},
        "multiple_testing": {
            "family": "3 predeclared primary channels on pooled Gold log loss",
            "method": "Holm step-down over Monday-week bootstrap two-sided p-values",
            "raw_p": raw_p,
            "holm_adjusted_p": adjusted,
        },
        "folds": folds,
        "primary_gold_pooled": primary,
        "beta_fits": [
            {
                "channel": fit.channel,
                "outcome": fit.outcome,
                "fit_seasons_before": fit.fit_seasons_before,
                "beta": fit.beta,
                "suppressed": fit.suppressed,
                "reason": fit.reason,
                "n_train": fit.n_train,
                "train_events": fit.train_events,
                "train_denominator": fit.train_denominator,
                "interaction_sd": fit.interaction_sd,
                "trait_coverage": fit.trait_coverage,
            }
            for fit in beta_fits
        ],
    }


# --- real-data CLI --------------------------------------------------------------------


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _verify_file(path: Path, expected_sha256: str, *, what: str) -> str:
    actual = _sha256_file(path)
    if actual != expected_sha256:
        raise ValueError(f"{what} SHA-256 {actual} differs from pin {expected_sha256}: {path}")
    return actual


def _season_label(start_year: int) -> str:
    return f"{start_year}-{str(start_year + 1)[2:]}"


@dataclass
class _TrackingDay:
    allowed2_num: float = 0.0
    allowed2_den: float = 0.0
    tov_num: float = 0.0
    tov_den: float = 0.0


def _load_matchups(
    matchups_dir: Path,
) -> tuple[dict[tuple[date, str], _TrackingDay], dict[str, Any]]:
    """Aggregate #486 rows by (date, defending team); audit manifest coverage.

    Each #486 row is a defender-game (``defensive_tracking_v2`` joins box
    days on ``def_person_id``/``def_team_id``): ``team_id`` is the DEFENDING
    team and ``opp_team_id`` is the attacking team. Aggregates are therefore
    keyed by ``CAST(team_id AS VARCHAR)``, with ``two_fga`` (attempts, the
    ``two_fga_pp`` column is partial-possession exposure, not attempts) as
    the allowed-two denominator. Trailing tracking thus stores
    defending-team stats keyed by defending team, and the CLI lookup for a
    row's opponent defence correctly uses ``row.opp_team_id`` (the defender
    of that row's offence). Rows are used only lagged: a future origin may
    aggregate rows with strictly earlier ``game_date`` inside the trailing
    window (see :class:`_TrailingTracking`). ``visible_from`` is null in the
    pinned build, so no witnessed known-at-origin clock is claimed; the
    retrospective date proxy applies exactly as elsewhere.
    """
    info: dict[str, Any] = {"present": False, "dir": str(matchups_dir)}
    if not matchups_dir.is_dir():
        info["gaps"] = [f"#486 matchups build absent at {matchups_dir}; skills-only schedule only"]
        return {}, info
    import duckdb

    info["present"] = True
    manifest_path = matchups_dir / "manifest.json"
    if manifest_path.is_file():
        info["manifest_sha256"] = _sha256_file(manifest_path)
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            coverage: dict[str, Any] = {}
            for entry in manifest:
                counts = {str(k): int(v) for k, v in entry.get("coverage", [])}
                total = sum(counts.values())
                observed = counts.get("observed", 0)
                coverage[str(entry.get("season"))] = {
                    "counts": counts,
                    "observed_share": observed / total if total else None,
                }
            info["manifest_player_game_coverage"] = coverage
        except Exception as exc:  # noqa: BLE001 - recorded, build still aggregated below
            info["manifest_parse_error"] = f"{type(exc).__name__}: {exc}"
    daily: dict[tuple[date, str], _TrackingDay] = {}
    files = sorted(matchups_dir.glob("*.parquet"))
    info["files"] = [f.name for f in files]
    with duckdb.connect() as connection:
        connection.execute("SET threads=2")
        for path in files:
            rows = connection.execute(
                "SELECT game_date, CAST(team_id AS VARCHAR), "
                "sum(two_fgm), sum(two_fga), sum(tov), sum(tov_pp) "
                f"FROM read_parquet('{path}') "
                "WHERE status = 'observed' AND left(game_id, 3) = '002' "
                "GROUP BY 1, 2"
            ).fetchall()
            for day, defending_team, two_fgm, two_fga, tov, tov_pp in rows:
                cell = daily.setdefault((day, str(defending_team)), _TrackingDay())
                cell.allowed2_num += float(two_fgm or 0.0)
                cell.allowed2_den += float(two_fga or 0.0)
                cell.tov_num += float(tov or 0.0)
                cell.tov_den += float(tov_pp or 0.0)
    info["daily_defending_team_rows"] = len(daily)
    return daily, info


class _TrailingTracking:
    """Trailing-365-day lagged #486 aggregates per defending team."""

    def __init__(self, daily: Mapping[tuple[date, str], _TrackingDay]) -> None:
        self._daily: dict[str, dict[date, _TrackingDay]] = defaultdict(dict)
        for (day, team), cell in daily.items():
            self._daily[team][day] = cell
        self._window: dict[str, deque[tuple[date, _TrackingDay]]] = defaultdict(deque)
        self._sums: dict[str, _TrackingDay] = defaultdict(_TrackingDay)
        self._cursor: dict[str, date | None] = {}

    def advance(self, origin: date) -> None:
        cutoff = origin - timedelta(days=TRACKING_WINDOW_DAYS)
        for team, by_day in self._daily.items():
            added = self._cursor.get(team)
            for day in sorted(by_day):
                if day >= origin:
                    break
                if added is not None and day <= added:
                    continue
                cell = by_day[day]
                self._window[team].append((day, cell))
                sums = self._sums[team]
                sums.allowed2_num += cell.allowed2_num
                sums.allowed2_den += cell.allowed2_den
                sums.tov_num += cell.tov_num
                sums.tov_den += cell.tov_den
                self._cursor[team] = day
            window = self._window[team]
            sums = self._sums[team]
            while window and window[0][0] < cutoff:
                _, cell = window.popleft()
                sums.allowed2_num -= cell.allowed2_num
                sums.allowed2_den -= cell.allowed2_den
                sums.tov_num -= cell.tov_num
                sums.tov_den -= cell.tov_den

    def allowed_two_pct(self, team_id: str) -> float | None:
        sums = self._sums.get(team_id)
        if sums is None or sums.allowed2_den < MIN_TRACKING_DENOMINATOR:
            return None
        return sums.allowed2_num / sums.allowed2_den

    def tov_rate_against(self, team_id: str) -> float | None:
        sums = self._sums.get(team_id)
        if sums is None or sums.tov_den < MIN_TRACKING_DENOMINATOR:
            return None
        return sums.tov_num / sums.tov_den


def _load_event_rows(
    data_root: Path, seasons: Sequence[int]
) -> tuple[
    list[Any],
    dict[tuple[str, str], Any],
    dict[str, Any],
    dict[int, set[str]],
    dict[tuple[str, str], tuple[int, int, int]],
]:
    """Box targets + #555 rows/forecasts, prior top-4 sets, box make counts."""
    from bil.data.pace_four_factors import build_targets, load_box_team_games, load_pbp_team_games
    from bil.models.lebron.luck import BOX_PINS, season_sources
    from bil.models.m12_events import (
        build_event_rows,
        forecast_rows,
        tier_for_season,
        verify_pilot_artifacts,
        verify_sha256,
    )

    canonical = {s.year: s for s in season_sources()}
    all_rows: list[Any] = []
    box_makes: dict[tuple[str, str], tuple[int, int, int]] = {}
    info: dict[str, Any] = {"seasons": {}}
    wins_by_season: dict[int, Counter[str]] = defaultdict(Counter)
    games_by_season: dict[int, Counter[str]] = defaultdict(Counter)
    for year in seasons:
        source = canonical[year]
        snapshot, _player_sha, team_sha = BOX_PINS[year]
        box_path = data_root / "raw" / source.label / snapshot / "team_game_logs.parquet"
        pilot_dir = data_root / "processed" / source.label / source.pilot_build
        verify_sha256(box_path, team_sha, label=f"{source.label} box team logs")
        verify_pilot_artifacts(pilot_dir, source.pilot_manifest_sha256)
        boxes = load_box_team_games(box_path, source="historical_box")
        pbps = load_pbp_team_games(pilot_dir / "possession.parquet")
        targets = build_targets(boxes, pbps)
        for box in boxes:
            if box.game_id[:3] != REGULAR_PREFIX or box.pts is None:
                continue
            games_by_season[year][box.team_id] += 1
        box_by_key = {(b.game_id, b.team_id): b for b in boxes}
        for box in boxes:
            if box.game_id[:3] != REGULAR_PREFIX or box.pts is None:
                continue
            opp = box_by_key.get((box.game_id, box.opp_team_id))
            if opp is not None and opp.pts is not None and box.pts > opp.pts:
                wins_by_season[year][box.team_id] += 1
        rows = build_event_rows(targets, {}, tiers={year: tier_for_season(year)})
        all_rows.extend(rows)
        for target in targets:
            if (
                target.fgm is not None
                and target.fg3m is not None
                and target.fga is not None
                and target.fga > 0
            ):
                box_makes[(target.game_id, target.team_id)] = (
                    int(target.fgm),
                    int(target.fg3m),
                    int(target.fga),
                )
        info["seasons"][str(year)] = {
            "team_game_rows": len(rows),
            "admitted": sum(1 for r in rows if r.admitted),
        }
    forecasts = forecast_rows(all_rows)
    forecast_map = {(f.game_id, f.team_id): f for f in forecasts}
    top4_by_season: dict[int, set[str]] = {}
    for year in seasons:
        ranked = sorted(
            games_by_season[year],
            key=lambda team: (
                -(wins_by_season[year][team] / games_by_season[year][team])
                if games_by_season[year][team]
                else 0.0,
                team,
            ),
        )
        top4_by_season[year] = set(ranked[:4])
    return all_rows, forecast_map, info, top4_by_season, box_makes


def run_cli(args: argparse.Namespace) -> dict[str, Any]:
    started = time.perf_counter()
    data_root: Path = args.data_root.resolve()
    matchups_dir: Path = (
        args.matchups_dir.resolve()
        if args.matchups_dir is not None
        else (data_root / "processed" / "matchups-v2-remediation").resolve()
    )
    output: Path = args.output.resolve()
    if output.exists():
        raise FileExistsError(f"refusing to overwrite evidence output {output}")
    eval_seasons = tuple(args.seasons)
    max_season = max(eval_seasons)
    opportunity_seasons = tuple(range(2019, max_season + 1))
    from bil.models.m12_skills import (
        WalkEngine,
        fit_params,
        load_player_games,
    )
    from bil.models.team_outcomes import BoxIndex, project_minutes

    player_games, load_info = load_player_games(data_root, tuple(range(2018, max_season + 1)))
    fit = fit_params(player_games, ages={})
    tracking_daily, tracking_info = _load_matchups(matchups_dir)
    tracking = _TrailingTracking(tracking_daily)
    (
        event_rows,
        forecast_map,
        event_info,
        top4_by_season,
        box_makes,
    ) = _load_event_rows(data_root, opportunity_seasons)
    # Chart (rim) counts per team-game from the pinned player-game zones.
    chart_counts: dict[tuple[str, str], list[float]] = {}
    for game in player_games:
        if game.zones is None:
            continue
        cell = chart_counts.setdefault((game.game_id, game.team_id), [0.0] * 6)
        z = game.zones
        cell[0] += z.rim_att
        cell[1] += z.mid_att
        cell[2] += z.three_att
        cell[3] += z.unknown_att
        cell[4] += z.rim_made
        cell[5] += z.mid_made + z.three_made
    rim_count_rows: list[TeamGameCount] = []
    efg_count_rows: list[TeamGameCount] = []
    for row in event_rows:
        chart = chart_counts.get((row.game_id, row.team_id))
        if chart is not None:
            total = chart[0] + chart[1] + chart[2] + chart[3]
            rim_count_rows.append(
                TeamGameCount(
                    game_id=row.game_id,
                    team_id=row.team_id,
                    opp_team_id=row.opp_team_id,
                    game_date=row.game_date,
                    events=chart[0],
                    denominator=total,
                    admitted=row.admitted and total > 0,
                )
            )
    rim_baselines = expanding_logit_baselines(
        rim_count_rows,
        prior=CHANNEL_SPECS["rim_share"].prior,
        pseudo_count=CHANNEL_SPECS["rim_share"].pseudo_count,
    )
    # True eFG secondary from box makes: events = FGM + 0.5*FG3M (fractional
    # made-equivalents), denominator = FGA, same logit-additive baseline.
    efg_count_rows = [
        TeamGameCount(
            game_id=row.game_id,
            team_id=row.team_id,
            opp_team_id=row.opp_team_id,
            game_date=row.game_date,
            events=box_makes[(row.game_id, row.team_id)][0]
            + 0.5 * box_makes[(row.game_id, row.team_id)][1],
            denominator=float(box_makes[(row.game_id, row.team_id)][2]),
            admitted=row.admitted,
        )
        for row in event_rows
        if (row.game_id, row.team_id) in box_makes
    ]
    efg_baselines = expanding_logit_baselines(efg_count_rows, prior=EFG_PRIOR, pseudo_count=250.0)

    # BoxIndex for projected minutes, from the same pinned appearances.
    appearances_by_season: dict[int, list[Any]] = defaultdict(list)
    for game in player_games:
        appearances_by_season[game.season_start_year].append(game.appearance)
    box_index = BoxIndex.build(dict(appearances_by_season))

    # Expanding allowed-rim-% defence state (chart), updated per date batch.
    defence_rim: dict[str, list[float]] = defaultdict(lambda: [0.0, 0.0])
    league_rim_made = 0.0
    league_rim_att = 0.0

    def allowed_rim_pct(team_id: str) -> float:
        made, att = defence_rim.get(team_id, [0.0, 0.0])
        if att > 0:
            return made / att
        if league_rim_att > 0:
            return league_rim_made / league_rim_att
        return RIM_ALLOWED_PRIOR

    engine = WalkEngine(player_games)
    rows_by_date: dict[date, list[Any]] = defaultdict(list)
    for row in event_rows:
        rows_by_date[row.game_date].append(row)
    trait_by_key: dict[tuple[str, str], dict[str, float | None]] = {}
    allowed_by_key: dict[tuple[str, str], float] = {}
    tracking_by_key: dict[tuple[str, str], tuple[float | None, float | None]] = {}
    gaps: list[str] = []
    projected_cache: dict[tuple[int, str, date], dict[str, float]] = {}
    for day in sorted(rows_by_date):
        engine.advance_to(day)
        tracking.advance(day)
        day_rows = rows_by_date[day]
        for row in day_rows:
            key = (row.game_id, row.team_id)
            allowed_by_key[key] = allowed_rim_pct(row.team_id)
            # #486 aggregates are keyed by DEFENDING team; row.opp_team_id is
            # the defender of this row's offence, so it is the lookup key.
            tracking_by_key[key] = (
                tracking.allowed_two_pct(row.opp_team_id),
                tracking.tov_rate_against(row.opp_team_id),
            )
            cache_key = (row.season_start_year, row.team_id, day)
            if cache_key not in projected_cache:
                projection = project_minutes(box_index, row.season_start_year, row.team_id, day)
                projected_cache[cache_key] = {
                    str(pid): float(mins) for pid, mins in projection.minutes.items()
                }
            projected = projected_cache[cache_key]
            if not projected:
                trait_by_key[key] = {}
                gaps.append(f"{row.game_id}:{row.team_id} empty projected minutes at {day}")
                continue
            player_traits: dict[str, dict[str, float | None]] = {}
            for pid in projected:
                state = engine.snapshot(pid, day, row.season_start_year, fit.params, ages=None)
                rates: dict[str, float | None] = {}
                for channel_name in (
                    "fta_per_36",
                    "fga_per_36",
                    "rim_share",
                    "blk_per_36",
                    "tov_per_36",
                    "stl_per_36",
                    "oreb_per_36",
                    "dreb_per_36",
                ):
                    rates[channel_name] = (
                        state.channel(channel_name).arm("candidate_decay_shrunk").rate
                    )
                player_traits[pid] = rates
            agg, _coverage = aggregate_player_traits(projected, player_traits)
            trait_by_key[key] = agg
        # Update allowed-rim defence state after the whole date batch.
        for row in day_rows:
            chart = chart_counts.get((row.game_id, row.team_id))
            if chart is None or not row.admitted:
                continue
            # row's rim makes/attempts are the opponent-of-row defence obs
            # for the opponent team against this row's offence.
            cell = defence_rim[row.opp_team_id]
            cell[0] += chart[4]
            cell[1] += chart[0]
            league_rim_made += chart[4]
            league_rim_att += chart[0]
    if gaps:
        gaps = sorted(set(gaps))
    tracking_info["opportunity_coverage"] = {}
    opportunities: list[StyleOpportunity] = []
    for row in event_rows:
        key = (row.game_id, row.team_id)
        opp_key = (row.game_id, row.opp_team_id)
        top4_prior = top4_by_season.get(row.season_start_year - 1, set())
        either_top4 = row.team_id in top4_prior or row.opp_team_id in top4_prior
        forecast = forecast_map.get(key)
        own_agg = trait_by_key.get(key, {})
        opp_agg = trait_by_key.get(opp_key, {})
        allowed_two, tov_against = tracking_by_key.get(key, (None, None))
        if forecast is not None and row.possessions is not None:
            opportunities.append(
                StyleOpportunity(
                    channel="tov_rate",
                    game_id=row.game_id,
                    team_id=row.team_id,
                    opp_team_id=row.opp_team_id,
                    season_start_year=row.season_start_year,
                    game_date=row.game_date,
                    events=None if row.tov is None else float(row.tov),
                    denominator=float(round(row.possessions)),
                    baseline_rate=forecast.candidate("tov_rate"),
                    own_trait=tov_security_trait(own_agg),
                    opp_trait=pressure_trait(opp_agg),
                    opp_trait_tracking=tov_against,
                    tracking_supported=tov_against is not None,
                    admitted=row.admitted,
                    either_prior_top4=either_top4,
                )
            )
            orb_den = None
            if row.oreb is not None and row.dreb is not None:
                orb_den = float(row.oreb + row.dreb)
            opportunities.append(
                StyleOpportunity(
                    channel="orb_share_box",
                    game_id=row.game_id,
                    team_id=row.team_id,
                    opp_team_id=row.opp_team_id,
                    season_start_year=row.season_start_year,
                    game_date=row.game_date,
                    events=None if row.oreb is None else float(row.oreb),
                    denominator=orb_den,
                    baseline_rate=forecast.candidate("orb_share_box"),
                    own_trait=oreb_trait(own_agg),
                    opp_trait=dreb_weakness_trait(opp_agg),
                    admitted=row.admitted,
                    either_prior_top4=either_top4,
                )
            )
        chart = chart_counts.get(key)
        rim_baseline = rim_baselines.get(key)
        if chart is not None and rim_baseline is not None:
            total_att = chart[0] + chart[1] + chart[2] + chart[3]
            makes = box_makes.get(key)
            efg_events = (makes[0] + 0.5 * makes[1]) if makes is not None else None
            efg_denominator = float(makes[2]) if makes is not None else None
            opportunities.append(
                StyleOpportunity(
                    channel="rim_share",
                    game_id=row.game_id,
                    team_id=row.team_id,
                    opp_team_id=row.opp_team_id,
                    season_start_year=row.season_start_year,
                    game_date=row.game_date,
                    events=chart[0],
                    denominator=total_att,
                    baseline_rate=rim_baseline,
                    own_trait=rim_pressure_trait(own_agg),
                    opp_trait=rim_protection_trait(opp_agg, allowed_by_key.get(opp_key)),
                    opp_trait_tracking=allowed_two,
                    tracking_supported=allowed_two is not None,
                    admitted=row.admitted and total_att > 0,
                    either_prior_top4=either_top4,
                    secondary_events=efg_events,
                    secondary_denominator=efg_denominator,
                    secondary_baseline_rate=efg_baselines.get(key)
                    if efg_events is not None
                    else None,
                )
            )
    prepared = prepare_opportunities(opportunities)
    predictions, fits = predict_opportunities(prepared)
    scored = score_predictions(
        prepared, predictions, beta_fits=fits, draws=args.bootstrap_draws, seed=BOOTSTRAP_SEED
    )
    # Tracking coverage on the primary Gold schedule, per channel.
    for channel in PRIMARY_CHANNELS:
        gold_rows = [
            opp
            for opp in prepared
            if opp.channel == channel and opp.season_start_year in (2023, 2024)
        ]
        supported = sum(1 for opp in gold_rows if opp.tracking_supported)
        tracking_info["opportunity_coverage"][channel] = {
            "gold_rows": len(gold_rows),
            "tracking_supported_rows": supported,
            "tracking_supported_share": supported / len(gold_rows) if gold_rows else None,
        }
    summary: dict[str, Any] = {
        "version": VERSION,
        "evidence_label": TIME_BASIS,
        "evidence_note": (
            "Retrospective development replay on pinned historical artifacts; "
            "observed dates are proxies, seasons were previously inspected, "
            "and no prospective claim is made."
        ),
        "channels": {
            name: {
                "outcome": spec.outcome_label,
                "own_trait": spec.own_trait_label,
                "opp_trait": spec.opp_trait_label,
                "prior": spec.prior,
                "pseudo_count": spec.pseudo_count,
                "expected_beta_sign": spec.expected_beta_sign,
            }
            for name, spec in CHANNEL_SPECS.items()
        },
        "frozen_gates": {
            "min_training_rows": MIN_TRAINING_ROWS,
            "min_trait_coverage": MIN_TRAIT_COVERAGE,
            "min_interaction_sd": MIN_INTERACTION_SD,
            "ridge_beta": RIDGE_BETA,
            "beta_clip": BETA_CLIP,
            "tracking_window_days": TRACKING_WINDOW_DAYS,
            "min_tracking_denominator": MIN_TRACKING_DENOMINATOR,
        },
        "eval_seasons": list(eval_seasons),
        "opportunity_seasons": list(opportunity_seasons),
        "inputs": {"player_games": load_info, "team_event_rows": event_info},
        "tracking_486": tracking_info,
        "gaps": gaps,
        "secondary_efg_note": (
            "eFG secondary uses true box eFG (FGM + 0.5*FG3M over FGA) with "
            "its own logit-additive main-effects baseline and the same rim "
            "interaction covariate; reported as a secondary MAE diagnostic "
            "and excluded from Holm primary claims."
        ),
        "scores": scored,
        "runtime_seconds": time.perf_counter() - started,
    }
    try:
        summary["peak_memory_bytes"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (
            1 if sys.platform == "darwin" else 1024
        )
    except (ValueError, OSError):
        summary["peak_memory_bytes"] = None
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8") as handle:
        json.dump(summary, handle, indent=2, sort_keys=True)
        handle.write("\n")
    return summary


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--matchups-dir", type=Path, default=None)
    parser.add_argument(
        "--output",
        type=Path,
        required=True,
        help="evidence JSON (must not exist; keep outside the repo)",
    )
    parser.add_argument("--seasons", type=int, nargs="+", default=[2021, 2022, 2023, 2024, 2025])
    parser.add_argument("--bootstrap-draws", type=int, default=BOOTSTRAP_DRAWS)
    args = parser.parse_args(argv)
    summary = run_cli(args)
    primary = summary["scores"]["primary_gold_pooled"]
    print(
        json.dumps(
            {
                "version": summary["version"],
                "evidence_label": summary["evidence_label"],
                "gold_pooled": {
                    channel: {
                        "delta_logloss": entry["gold_pooled"].get("paired_delta_logloss"),
                        "holm_p": entry["holm_adjusted_p"],
                        "qualified": entry["qualified"],
                    }
                    for channel, entry in primary.items()
                },
                "tracking_486_present": summary["tracking_486"].get("present"),
                "gaps": summary["gaps"][:5],
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
