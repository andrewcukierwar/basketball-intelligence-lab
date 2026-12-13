"""Joint possession-level game simulation for #568 (M12.8.2).

Retrospective exploratory evidence under ``docs/research/m12-contract.md``.
The simulator generates whole-game score draws from the same component rates
used by the #556 deterministic team model: #553 pace, #554 shooting, #555
event channels and #567 rotation scenarios, with #548/#546-shaped player
effects centred on the expected rotation. It never modifies those modules.

Rate map (STEP 0, verified in source; conversions stated exactly)
------------------------------------------------------------------
* ``m12_team_counts.Rates`` denominators: ``three_share``, ``made_two_per_fga``
  and ``made_three_per_fga`` are per field-goal attempt (FGA);
  ``turnovers_per_possession`` is per expected-count possession ``P``;
  ``free_throws_per_fga``, ``separate_trips_per_fga`` and
  ``and_ones_per_fga`` are per FGA; ``ft_conversion`` and ``continuation``
  (conditional on a reboundable miss) are probabilities. ``team_line(1, rates)``
  therefore gives every per-trip probability used below by evaluating the
  #556 expected-count budget at one possession.
* Conditional shot probabilities are derived, never re-estimated:
  ``P(make 2 | 2PA) = made_two_per_fga / (1 - three_share)`` and
  ``P(make 3 | 3PA) = made_three_per_fga / three_share`` (0 when the relevant
  share is 0). ``P(and-one | made) = and_ones_per_fga / made_per_fga``
  (clipped to [0, 1], 0 when there are no makes). Dead-ball/residual FTA per
  FGA is the #556 remainder ``free_throws_per_fga - 2*separate_trips_per_fga
  - and_ones_per_fga`` clamped at 0 (a negative remainder is flagged in the
  derived model; it is never silently reallocated).
* #555 ``tov_live_share`` is a probability conditional on a turnover
  (prior 0.55, ``CHANNELS``). #555 ``fouls_drawn_per_possession`` (prior 0.20)
  is carried for diagnostics only: the #556 ``ft_rate`` channel already
  aggregates ordinary, dead-ball and bonus FTA, so minting additional FTA
  from ``fouls_drawn`` would double-count and break expectation parity with
  the #556 control. Non-shooting/bonus FTA therefore enter *only* through
  that aggregated residual, a frozen simplification stated here and in the
  research note. Ordinary shooting-foul trips shoot exactly 2 FTA and
  and-ones exactly 1 FTA regardless of shot distance (frozen simplification;
  a three-point shooting foul is not modelled as 3 FTA).
* #567 ``sample_rotations(team_game, SamplerConfig)`` returns ``RotationDraw``
  objects whose ``regulation_minutes`` sum to 240 and whose ``lineups`` are
  the 48 one-minute slices; slice-minutes and ``regulation_minutes`` are the
  same accounting. This simulator consumes the minutes accounting (lineup
  tuples are not stored, ``store_lineups=False``, to avoid retaining
  48 frozensets per draw). The sampler is run with ``fixed_ot_periods=0``: its OT
  Bernoulli is a minutes-model assumption, whereas this simulator decides
  overtime from tied scores, so rotation OT periods are not consumed.
* #548 ``ImpactRating`` effects are points per 100 possessions with
  ``net = off + def`` and possession prediction ``I + sum_off - sum_def``
  (``centered_intercept`` docstring), so a defence effect suppresses opponent
  scoring. Ratings are exposure-centred in #548; here they are centred again
  on the expected rotation (below), which is the #568-specific centering.

Frozen model
------------
One shared pace draw per game: ``pace48 ~ Normal(pace_mean, pace_sd)``
clipped to [60, 140] possessions. Each team has ``round(pace48)`` regulation
trips; trips strictly alternate after a jump-ball coin flip. There is no
clock micro-model: period boundaries are trip counts only (regulation 48
minutes for ``round(pace48)`` trips per team; each OT period 5 minutes for
``max(1, round(pace48 * 5 / 48))`` trips per team), and the same normalised
rotation weights are reused in OT. Alternation simply continues across
period boundaries: the first OT trip belongs to whichever team follows the
last regulation trip (no fresh jump ball per OT period; the opening
jump-ball alternation parity carries through the whole game).
A trip is one of: turnover (live/dead
recorded), an ordinary shooting-foul trip (2 FTA, final-FT miss reboundable),
or a shot start. Missed shots (and missed final/and-one FTA) are offensive-
rebounded with probability ``continuation`` and continue *within the same
trip* as extra FGA; otherwise control passes. Accounting identity, asserted
on every draw: ``trips = turnovers + separate_trips + shot_starts`` and
``fga = shot_starts + continuation_attempts`` (attempts can exceed trips only
through continuations); ``fta = 2*separate_trips + and_ones + deadball_fta``;
points equal ``2*made_twos + 3*made_threes + made_free_throws`` summed over
events. Continuation chains are capped at ``MAX_ATTEMPTS_PER_TRIP`` attempts
and OT at ``MAX_OT_PERIODS`` periods; exceeding either raises
``NonterminatingSequenceError`` instead of looping.

Personnel centering (critical): for each draw,
``off_delta = sum_p (draw_minutes_p - expected_minutes_p)/48 * off_effect_p``
(and likewise for defence), where expected minutes are the #567 deterministic
control renormalised to 240 and draw minutes are the draw's regulation
minutes. The /48 (not /240) follows the #548 convention: a possession
prediction sums the effects of the five on-court players
(``I + sum_off - sum_def``, ``LINEUP_SIZE = 5``), so one player's game
weight is minutes/48 — a full-game player carries weight 1, not 1/5.
(Repair of PR #610 blocker B1: the v1 /240 understated every personnel
delta fivefold.) The expected-rotation effect is computed under the *same* skill
state (fixed point effects, or the same per-draw sampled effects), so a
neutral lineup has adjustment exactly 0 in both skill modes. The delta in
points per 100 possessions is converted to a common additive shift of the
2PA and 3PA conversion probabilities:
``d = (delta_pp100/100 / fga_per_possession) / (2*(1-three_share) + 3*three_share)``,
clipped to [0, 1]. There is no additive margin term anywhere; personnel move
scores only through these conversion probabilities. Fixed vs sampled skill
states and expected vs sampled rotations are separable config flags.

Uniform consumption order per game (frozen, for scripted fixtures):
jump ball (1); per trip: category (1); turnover: live/dead (1); separate
trip: FT, FT, then rebound only if the final FT missed; shot process per
attempt: three-point? (1), made? (1), dead-ball presence (1) and its FT (1)
if present, then made: and-one? (1) and its FT (1) if present and rebound (1)
only if that FT missed; missed: rebound (1).
"""

from __future__ import annotations

import argparse
import json
import math
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Literal, Protocol

import numpy as np
from numpy.typing import NDArray

from bil.models.m12_events import CHANNEL_BY_NAME
from bil.models.m12_rotations import (
    RotationDraw,
    SamplerConfig,
    TeamGameInput,
    deterministic_control,
    sample_rotations,
    synthetic_scenario_games,
)
from bil.models.m12_team_counts import Rates, RegulationGame, regulation_game, team_line

VERSION = "m12-simulation-issue-568-v1"
BLOWOUT_MARGIN = 20
MAX_OT_PERIODS = 4
MAX_ATTEMPTS_PER_TRIP = 12
PACE_CLIP_LOW = 60.0
PACE_CLIP_HIGH = 140.0
DEFAULT_PACE_SD = 6.0  # #553 FALLBACK_PACE_SD, used only when no sd is supplied.
OT_MINUTES_EACH = 5.0
REGULATION_MINUTES = 48.0
TEAM_MINUTES_PER_REGULATION = 240.0
QUANTILE_LEVELS = (0.05, 0.25, 0.5, 0.75, 0.95)
COVERAGE_LEVELS = (0.5, 0.8, 0.95)
SkillMode = Literal["fixed", "sampled"]
RotationMode = Literal["sampled", "expected"]


class SimulationError(ValueError):
    """Base for all #568 simulation errors (a ValueError)."""


class SimulationInputError(SimulationError):
    """Contradictory or out-of-range simulation inputs."""


class ReconciliationError(SimulationError):
    """A produced draw violates a frozen accounting identity."""


class NonterminatingSequenceError(SimulationError):
    """OT cap or continuation-attempt cap was exceeded (never an infinite loop)."""


def _check_probability(name: str, value: float) -> float:
    value = float(value)
    if not math.isfinite(value) or not 0.0 <= value <= 1.0:
        raise SimulationInputError(f"{name} must be finite and lie in [0, 1], got {value!r}")
    return value


def _check_nonnegative_finite(name: str, value: float) -> float:
    value = float(value)
    if not math.isfinite(value) or value < 0.0:
        raise SimulationInputError(f"{name} must be finite and nonnegative, got {value!r}")
    return value


# --- rates ---------------------------------------------------------------------


@dataclass(frozen=True)
class SimulationRates:
    """One team's #556 ``Rates`` plus the #555 live-turnover split.

    ``fouls_drawn_per_possession`` is diagnostic only (see module docstring);
    it never mints free throws in this simulator.
    """

    rates: Rates
    tov_live_share: float = float(CHANNEL_BY_NAME["tov_live_share"].prior)
    fouls_drawn_per_possession: float | None = None

    def __post_init__(self) -> None:
        r = self.rates
        for name in (
            "three_share",
            "made_two_per_fga",
            "made_three_per_fga",
            "turnovers_per_possession",
            "ft_conversion",
            "continuation",
        ):
            _check_probability(f"rates.{name}", getattr(r, name))
        for name in ("free_throws_per_fga", "separate_trips_per_fga", "and_ones_per_fga"):
            _check_nonnegative_finite(f"rates.{name}", getattr(r, name))
        object.__setattr__(
            self, "tov_live_share", _check_probability("tov_live_share", self.tov_live_share)
        )
        if self.fouls_drawn_per_possession is not None:
            object.__setattr__(
                self,
                "fouls_drawn_per_possession",
                _check_nonnegative_finite(
                    "fouls_drawn_per_possession", self.fouls_drawn_per_possession
                ),
            )
        try:
            team_line(1.0, r)
        except ValueError as exc:
            raise SimulationInputError(f"incoherent #556 rates: {exc}") from exc

    @classmethod
    def from_team_rates(
        cls,
        rates: Rates,
        *,
        tov_live_share: float | None = None,
        fouls_drawn_per_possession: float | None = None,
    ) -> SimulationRates:
        share = (
            float(CHANNEL_BY_NAME["tov_live_share"].prior)
            if tov_live_share is None
            else float(tov_live_share)
        )
        return cls(
            rates=rates, tov_live_share=share, fouls_drawn_per_possession=fouls_drawn_per_possession
        )


@dataclass(frozen=True)
class PlayerEffect:
    """One player's #548-shaped off/def effects (points per 100 possessions)."""

    player_id: int
    off_per100: float
    def_per100: float
    off_uncertainty: float = 0.0
    def_uncertainty: float = 0.0

    def __post_init__(self) -> None:
        if isinstance(self.player_id, bool) or not isinstance(self.player_id, int):
            raise SimulationInputError("player_id must be an int")
        for name in ("off_per100", "def_per100"):
            if not math.isfinite(float(getattr(self, name))):
                raise SimulationInputError(f"{name} must be finite")
        object.__setattr__(
            self,
            "off_uncertainty",
            _check_nonnegative_finite("off_uncertainty", self.off_uncertainty),
        )
        object.__setattr__(
            self,
            "def_uncertainty",
            _check_nonnegative_finite("def_uncertainty", self.def_uncertainty),
        )

    @classmethod
    def from_impact_rating(cls, rating: Any) -> PlayerEffect:
        """Duck-typed adapter for a #548 ``ImpactRating`` (no import of #548).

        #548 player ids are numeric strings; a non-numeric id fails loudly
        instead of being hashed into a silent identity.
        """
        raw_id = str(rating.player_id)
        try:
            player_id = int(raw_id)
        except ValueError as exc:
            raise SimulationInputError(f"#548 player_id {raw_id!r} is not an integer id") from exc
        return cls(
            player_id=player_id,
            off_per100=float(rating.off_per100),
            def_per100=float(rating.def_per100),
            off_uncertainty=float(rating.uncertainty_off_per100),
            def_uncertainty=float(rating.uncertainty_def_per100),
        )


@dataclass(frozen=True)
class _TeamModel:
    """Per-trip probabilities derived once from #556 expected counts at pace 1."""

    rates: Rates
    tov_live_share: float
    p_tov: float
    p_separate: float
    p_shot_start: float
    three_share: float
    conv_two_base: float
    conv_three_base: float
    and_one_per_made: float
    deadball_per_fga: float
    deadball_residual_clipped: bool
    fga_per_trip: float


def _team_model(sim_rates: SimulationRates) -> _TeamModel:
    r = sim_rates.rates
    line = team_line(1.0, r)
    p_shot_start = 1.0 - line.turnovers - line.separate_trips
    if p_shot_start < -1e-9:
        raise SimulationInputError("derived shot-start probability is negative")
    p_shot_start = max(0.0, p_shot_start)
    total = p_shot_start + line.turnovers + line.separate_trips
    if total <= 0:
        raise SimulationInputError("derived trip probabilities sum to zero")
    # Renormalise only float dust; team_line already satisfies the identity.
    p_tov = line.turnovers / total
    p_sep = line.separate_trips / total
    p_shot_start = p_shot_start / total
    ts = r.three_share
    conv_two = r.made_two_per_fga / (1.0 - ts) if ts < 1.0 - 1e-12 else 0.0
    conv_three = r.made_three_per_fga / ts if ts > 1e-12 else 0.0
    made_per_fga = r.made_two_per_fga + r.made_three_per_fga
    and_one_per_made = (
        min(1.0, max(0.0, r.and_ones_per_fga / made_per_fga)) if made_per_fga > 0 else 0.0
    )
    residual = r.free_throws_per_fga - 2.0 * r.separate_trips_per_fga - r.and_ones_per_fga
    return _TeamModel(
        rates=r,
        tov_live_share=sim_rates.tov_live_share,
        p_tov=p_tov,
        p_separate=p_sep,
        p_shot_start=p_shot_start,
        three_share=ts,
        conv_two_base=min(1.0, max(0.0, conv_two)),
        conv_three_base=min(1.0, max(0.0, conv_three)),
        and_one_per_made=and_one_per_made,
        deadball_per_fga=max(0.0, residual),
        deadball_residual_clipped=residual < -1e-12,
        fga_per_trip=line.fga,
    )


@dataclass(frozen=True)
class AdjustedConversions:
    conv_two: float
    conv_three: float
    shift: float  # common additive probability shift d (0 for neutral personnel)


def adjusted_conversions(
    sim_rates: SimulationRates, own_off_delta: float, opponent_def_delta: float
) -> AdjustedConversions:
    """Personnel-adjusted 2PA/3PA conversion from centred pp100 deltas.

    ``delta_pp100 = own_off_delta - opponent_def_delta``; the common shift is
    ``d = (delta_pp100/100 / fga_per_trip) / (2*(1-ts) + 3*ts)`` so the
    per-FGA points gain equals the pp100 delta at the team's baseline mix.
    Neutral personnel (both deltas 0) gives shift exactly 0.
    """
    model = _team_model(sim_rates)
    delta_pp100 = float(own_off_delta) - float(opponent_def_delta)
    denom = 2.0 * (1.0 - model.three_share) + 3.0 * model.three_share
    if denom <= 0 or model.fga_per_trip <= 0:
        shift = 0.0
    else:
        shift = (delta_pp100 / 100.0 / model.fga_per_trip) / denom
    return AdjustedConversions(
        conv_two=min(1.0, max(0.0, model.conv_two_base + shift)),
        conv_three=min(1.0, max(0.0, model.conv_three_base + shift)),
        shift=shift,
    )


# --- uniforms --------------------------------------------------------------------


class UniformSource(Protocol):
    def random(self) -> float: ...


class NumpyUniforms:
    """Adapter exposing a NumPy Generator through the ``random()`` protocol.

    Uniforms are served from buffered blocks (the scalar ``rng.random()``
    call dominates trip-processing cost); the seeded stream order is the
    Generator's own sequential order.
    """

    _BLOCK = 8192

    def __init__(self, rng: np.random.Generator) -> None:
        self._rng = rng
        self._buffer: NDArray[np.float64] = np.empty(0, dtype=np.float64)
        self._pos = 0

    def random(self) -> float:
        if self._pos >= len(self._buffer):
            self._buffer = self._rng.random(self._BLOCK)
            self._pos = 0
        value = float(self._buffer[self._pos])
        self._pos += 1
        return value


class ScriptedUniforms:
    """Deterministic uniform stream for fixtures; fails loudly when exhausted."""

    def __init__(self, values: Sequence[float], *, repeat_last: bool = False) -> None:
        vals = [float(v) for v in values]
        if not vals or any(not (0.0 <= v <= 1.0) for v in vals):
            raise SimulationInputError("scripted uniforms must be nonempty values in [0, 1]")
        self._values = vals
        self._repeat_last = repeat_last
        self._pos = 0
        self.consumed = 0

    def random(self) -> float:
        if self._pos < len(self._values):
            value = self._values[self._pos]
            self._pos += 1
        elif self._repeat_last:
            value = self._values[-1]
        else:
            raise SimulationInputError("scripted uniform stream exhausted")
        self.consumed += 1
        return value


# --- draw records ------------------------------------------------------------------


@dataclass(frozen=True)
class TeamCounters:
    points: int = 0
    trips: int = 0
    turnovers_live: int = 0
    turnovers_dead: int = 0
    separate_trips: int = 0
    shot_starts: int = 0
    continuation_attempts: int = 0
    fga_two: int = 0
    fga_three: int = 0
    made_two: int = 0
    made_three: int = 0
    fta: int = 0
    ftm: int = 0
    and_one_trips: int = 0
    deadball_fta: int = 0

    @property
    def turnovers(self) -> int:
        return self.turnovers_live + self.turnovers_dead

    @property
    def fga(self) -> int:
        return self.fga_two + self.fga_three

    def to_dict(self) -> dict[str, int]:
        return {
            "points": self.points,
            "trips": self.trips,
            "turnovers_live": self.turnovers_live,
            "turnovers_dead": self.turnovers_dead,
            "separate_trips": self.separate_trips,
            "shot_starts": self.shot_starts,
            "continuation_attempts": self.continuation_attempts,
            "fga_two": self.fga_two,
            "fga_three": self.fga_three,
            "made_two": self.made_two,
            "made_three": self.made_three,
            "fta": self.fta,
            "ftm": self.ftm,
            "and_one_trips": self.and_one_trips,
            "deadball_fta": self.deadball_fta,
        }


@dataclass
class _MutableCounters:
    points: int = 0
    trips: int = 0
    turnovers_live: int = 0
    turnovers_dead: int = 0
    separate_trips: int = 0
    shot_starts: int = 0
    continuation_attempts: int = 0
    fga_two: int = 0
    fga_three: int = 0
    made_two: int = 0
    made_three: int = 0
    fta: int = 0
    ftm: int = 0
    and_one_trips: int = 0
    deadball_fta: int = 0

    def snapshot(self) -> TeamCounters:
        return TeamCounters(
            points=self.points,
            trips=self.trips,
            turnovers_live=self.turnovers_live,
            turnovers_dead=self.turnovers_dead,
            separate_trips=self.separate_trips,
            shot_starts=self.shot_starts,
            continuation_attempts=self.continuation_attempts,
            fga_two=self.fga_two,
            fga_three=self.fga_three,
            made_two=self.made_two,
            made_three=self.made_three,
            fta=self.fta,
            ftm=self.ftm,
            and_one_trips=self.and_one_trips,
            deadball_fta=self.deadball_fta,
        )


@dataclass(frozen=True)
class GameDraw:
    """One reconciled whole-game draw (final scores including any OT)."""

    home_points: int
    away_points: int
    ot_periods: int
    pace_draw: float
    possessions_regulation_per_team: int
    possessions_ot_per_team_per_period: int
    first_possession_team: int  # 0 = home, 1 = away
    home: TeamCounters
    away: TeamCounters
    home_off_delta: float = 0.0
    home_def_delta: float = 0.0
    away_off_delta: float = 0.0
    away_def_delta: float = 0.0
    max_attempts_in_trip: int = 0

    @property
    def total(self) -> int:
        return self.home_points + self.away_points

    @property
    def margin(self) -> int:
        return self.home_points - self.away_points

    def to_dict(self) -> dict[str, Any]:
        return {
            "home_points": self.home_points,
            "away_points": self.away_points,
            "total": self.total,
            "margin": self.margin,
            "ot_periods": self.ot_periods,
            "pace_draw": self.pace_draw,
            "possessions_regulation_per_team": self.possessions_regulation_per_team,
            "possessions_ot_per_team_per_period": self.possessions_ot_per_team_per_period,
            "first_possession_team": self.first_possession_team,
            "home": self.home.to_dict(),
            "away": self.away.to_dict(),
            "home_off_delta": self.home_off_delta,
            "home_def_delta": self.home_def_delta,
            "away_off_delta": self.away_off_delta,
            "away_def_delta": self.away_def_delta,
            "max_attempts_in_trip": self.max_attempts_in_trip,
        }


def reconcile_draw(
    draw: GameDraw,
    *,
    max_ot_periods: int = MAX_OT_PERIODS,
    max_attempts_per_trip: int = MAX_ATTEMPTS_PER_TRIP,
) -> None:
    """Assert every frozen accounting identity for one draw; raise typed error.

    Failures are never repaired: the caller counts the typed failure and
    excludes the draw (single-game fixture calls propagate the error).
    """
    violations: list[str] = []
    reg = draw.possessions_regulation_per_team
    ot_each = draw.possessions_ot_per_team_per_period
    if draw.ot_periods > max_ot_periods:
        violations.append(f"ot_periods {draw.ot_periods} exceeds cap {max_ot_periods}")
    if draw.max_attempts_in_trip > max_attempts_per_trip:
        violations.append(
            f"max_attempts_in_trip {draw.max_attempts_in_trip} exceeds cap {max_attempts_per_trip}"
        )
    expected_trips = reg + draw.ot_periods * ot_each
    for label, counters, points in (
        ("home", draw.home, draw.home_points),
        ("away", draw.away, draw.away_points),
    ):
        if counters.trips != expected_trips:
            violations.append(
                f"{label} trips {counters.trips} != regulation+OT trips {expected_trips}"
            )
        if counters.turnovers + counters.separate_trips + counters.shot_starts != counters.trips:
            violations.append(f"{label} trip accounting identity violated")
        if counters.fga != counters.shot_starts + counters.continuation_attempts:
            violations.append(f"{label} FGA accounting identity violated")
        if counters.made_two > counters.fga_two or counters.made_three > counters.fga_three:
            violations.append(f"{label} makes exceed attempts")
        if (
            counters.fta
            != 2 * counters.separate_trips + counters.and_one_trips + counters.deadball_fta
        ):
            violations.append(f"{label} FTA accounting identity violated")
        event_points = 2 * counters.made_two + 3 * counters.made_three + counters.ftm
        if event_points != counters.points or counters.points != points:
            violations.append(f"{label} points identity violated")
        if counters.ftm > counters.fta:
            violations.append(f"{label} made FT exceed FTA")
    if draw.home_points != draw.home.points or draw.away_points != draw.away.points:
        violations.append("scoreboard points do not match counters")
    if draw.ot_periods > 0 and draw.home_points == draw.away_points:
        violations.append("tied score recorded after final OT period")
    if reg != max(1, round(draw.pace_draw)):
        violations.append("regulation trips do not match round(pace_draw)")
    expected_ot_each = max(1, round(draw.pace_draw * OT_MINUTES_EACH / REGULATION_MINUTES))
    if ot_each != expected_ot_each:
        violations.append("OT trips do not match frozen 5/48 rounding rule")
    if violations:
        raise ReconciliationError("; ".join(violations))


# --- inputs / config -------------------------------------------------------------


@dataclass(frozen=True)
class SimulationConfig:
    n_draws: int = 2000
    seed: int = 568
    skill_mode: SkillMode = "fixed"
    rotation_mode: RotationMode = "sampled"
    max_ot_periods: int = MAX_OT_PERIODS
    max_attempts_per_trip: int = MAX_ATTEMPTS_PER_TRIP
    rotation_cond_sigma: float | None = None
    rotation_ot_probability: float = 0.06

    def __post_init__(self) -> None:
        if isinstance(self.n_draws, bool) or not isinstance(self.n_draws, int) or self.n_draws <= 0:
            raise SimulationInputError("n_draws must be a positive int")
        if isinstance(self.seed, bool) or not isinstance(self.seed, int) or self.seed < 0:
            raise SimulationInputError("seed must be a nonnegative int")
        if self.skill_mode not in ("fixed", "sampled"):
            raise SimulationInputError("skill_mode must be 'fixed' or 'sampled'")
        if self.rotation_mode not in ("sampled", "expected"):
            raise SimulationInputError("rotation_mode must be 'sampled' or 'expected'")
        if (
            isinstance(self.max_ot_periods, bool)
            or not isinstance(self.max_ot_periods, int)
            or self.max_ot_periods < 0
        ):
            raise SimulationInputError("max_ot_periods must be a nonnegative int")
        if (
            isinstance(self.max_attempts_per_trip, bool)
            or not isinstance(self.max_attempts_per_trip, int)
            or self.max_attempts_per_trip < 1
        ):
            raise SimulationInputError("max_attempts_per_trip must be a positive int")
        if self.rotation_cond_sigma is not None:
            object.__setattr__(
                self,
                "rotation_cond_sigma",
                _check_nonnegative_finite("rotation_cond_sigma", self.rotation_cond_sigma),
            )
        object.__setattr__(
            self,
            "rotation_ot_probability",
            _check_probability("rotation_ot_probability", self.rotation_ot_probability),
        )


@dataclass(frozen=True)
class GameSimulationInput:
    """One oriented game: rates, pace forecast, rotations and player effects."""

    game_id: str
    home_team_id: str
    away_team_id: str
    home_rates: SimulationRates
    away_rates: SimulationRates
    pace_mean: float
    pace_sd: float | None = None
    home_rotation: TeamGameInput | None = None
    away_rotation: TeamGameInput | None = None
    home_effects: Mapping[int, PlayerEffect] = field(default_factory=dict)
    away_effects: Mapping[int, PlayerEffect] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if (
            not str(self.game_id).strip()
            or not str(self.home_team_id).strip()
            or not str(self.away_team_id).strip()
        ):
            raise SimulationInputError("game_id and team ids must be nonempty")
        if not math.isfinite(float(self.pace_mean)) or float(self.pace_mean) <= 0:
            raise SimulationInputError("pace_mean must be finite and positive")
        if self.pace_sd is not None:
            object.__setattr__(self, "pace_sd", _check_nonnegative_finite("pace_sd", self.pace_sd))
        for side, effects in (("home", self.home_effects), ("away", self.away_effects)):
            for pid, effect in effects.items():
                if int(pid) != effect.player_id:
                    raise SimulationInputError(
                        f"{side} effect key {pid!r} mismatches effect player_id"
                    )

    @property
    def pace_sd_used(self) -> float:
        return DEFAULT_PACE_SD if self.pace_sd is None else float(self.pace_sd)


# --- personnel centering ---------------------------------------------------------


def expected_rotation_minutes(team_game: TeamGameInput) -> dict[int, float]:
    """#567 deterministic control renormalised to 240 regulation minutes."""
    control = deterministic_control(team_game)
    if control.renormalized is None:
        raise SimulationInputError(
            "expected rotation unavailable: all raw expected minutes are zero"
        )
    return dict(control.renormalized)


def personnel_deltas(
    effects: Mapping[int, PlayerEffect],
    draw_minutes: Mapping[int, float],
    expected_minutes: Mapping[int, float],
) -> tuple[float, float]:
    """Centred (off, def) deltas in points per 100 possessions for one draw.

    ``delta = sum_p (draw_p - expected_p)/48 * effect_p`` over the union of
    players; a player without an effect contributes 0 on both sides. The
    /48 matches the #548 five-player sum convention (player game weight =
    minutes/48). Draw minutes must sum to 240 (``RotationDraw``
    ``.regulation_minutes`` or the renormalised expected minutes). Neutral
    minutes give exactly 0.0.
    """
    draw_total = math.fsum(float(v) for v in draw_minutes.values())
    if abs(draw_total - TEAM_MINUTES_PER_REGULATION) > 1e-6:
        raise SimulationInputError(f"draw minutes must sum to 240, got {draw_total!r}")
    exp_total = math.fsum(float(v) for v in expected_minutes.values())
    if abs(exp_total - TEAM_MINUTES_PER_REGULATION) > 1e-6:
        raise SimulationInputError(f"expected minutes must sum to 240, got {exp_total!r}")
    off_terms: list[float] = []
    def_terms: list[float] = []
    for pid in sorted(set(draw_minutes) | set(expected_minutes)):
        effect = effects.get(pid)
        if effect is None:
            continue
        weight = (
            float(draw_minutes.get(pid, 0.0)) - float(expected_minutes.get(pid, 0.0))
        ) / REGULATION_MINUTES
        off_terms.append(weight * effect.off_per100)
        def_terms.append(weight * effect.def_per100)
    return math.fsum(off_terms), math.fsum(def_terms)


def _sample_effects(
    effects: Mapping[int, PlayerEffect], rng: np.random.Generator, skill_mode: SkillMode
) -> dict[int, PlayerEffect]:
    if skill_mode == "fixed" or not effects:
        return dict(effects)
    out: dict[int, PlayerEffect] = {}
    for pid in sorted(effects):
        effect = effects[pid]
        off = (
            effect.off_per100 + float(rng.normal(0.0, effect.off_uncertainty))
            if effect.off_uncertainty > 0
            else effect.off_per100
        )
        dfn = (
            effect.def_per100 + float(rng.normal(0.0, effect.def_uncertainty))
            if effect.def_uncertainty > 0
            else effect.def_per100
        )
        out[pid] = PlayerEffect(pid, off, dfn, effect.off_uncertainty, effect.def_uncertainty)
    return out


# --- one-game core -----------------------------------------------------------------


def _play_shot_process(
    counters: _MutableCounters,
    model: _TeamModel,
    conversions: AdjustedConversions,
    uniforms: UniformSource,
    max_attempts_per_trip: int,
    attempts: list[int],
    *,
    is_continuation_start: bool,
) -> None:
    """Resolve one shot start plus its OREB continuation chain (loop, no recursion)."""
    continuation = model.rates.continuation
    ft_conversion = model.rates.ft_conversion
    while True:
        attempts[0] += 1
        if attempts[0] > max_attempts_per_trip:
            raise NonterminatingSequenceError(
                f"continuation chain exceeded {max_attempts_per_trip} attempts in one trip"
            )
        if is_continuation_start:
            counters.continuation_attempts += 1
        is_three = uniforms.random() < model.three_share
        made = uniforms.random() < (conversions.conv_three if is_three else conversions.conv_two)
        if is_three:
            counters.fga_three += 1
        else:
            counters.fga_two += 1
        if uniforms.random() < model.deadball_per_fga:
            counters.deadball_fta += 1
            counters.fta += 1
            if uniforms.random() < ft_conversion:
                counters.ftm += 1
                counters.points += 1
        if made:
            if is_three:
                counters.made_three += 1
                counters.points += 3
            else:
                counters.made_two += 1
                counters.points += 2
            if uniforms.random() < model.and_one_per_made:
                counters.and_one_trips += 1
                counters.fta += 1
                if uniforms.random() < ft_conversion:
                    counters.ftm += 1
                    counters.points += 1
                    return
                # Missed and-one FT offers a rebound.
                if uniforms.random() < continuation:
                    is_continuation_start = True
                    continue
                return
            return
        # Missed FG offers a rebound.
        if uniforms.random() < continuation:
            is_continuation_start = True
            continue
        return


def _play_trip(
    counters: _MutableCounters,
    model: _TeamModel,
    conversions: AdjustedConversions,
    uniforms: UniformSource,
    config: SimulationConfig,
) -> int:
    """Play one trip; return the number of shot attempts it consumed."""
    attempts: list[int] = [0]
    counters.trips += 1
    category = uniforms.random()
    if category < model.p_tov:
        if uniforms.random() < model.tov_live_share:
            counters.turnovers_live += 1
        else:
            counters.turnovers_dead += 1
        return 0
    if category < model.p_tov + model.p_separate:
        counters.separate_trips += 1
        ft_conversion = model.rates.ft_conversion
        counters.fta += 2
        if uniforms.random() < ft_conversion:
            counters.ftm += 1
            counters.points += 1
        final_made = uniforms.random() < ft_conversion
        if final_made:
            counters.ftm += 1
            counters.points += 1
            return attempts[0]
        # Missed final FT offers a rebound -> optional continuation shot.
        if uniforms.random() < model.rates.continuation:
            _play_shot_process(
                counters,
                model,
                conversions,
                uniforms,
                config.max_attempts_per_trip,
                attempts,
                is_continuation_start=True,
            )
        return attempts[0]
    counters.shot_starts += 1
    _play_shot_process(
        counters,
        model,
        conversions,
        uniforms,
        config.max_attempts_per_trip,
        attempts,
        is_continuation_start=False,
    )
    return attempts[0]


def _play_game_models(
    home_model: _TeamModel,
    away_model: _TeamModel,
    home_conv: AdjustedConversions,
    away_conv: AdjustedConversions,
    *,
    pace_draw: float,
    uniforms: UniformSource,
    config: SimulationConfig,
    deltas: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0),
) -> GameDraw:
    if not math.isfinite(pace_draw) or pace_draw <= 0:
        raise SimulationInputError("pace_draw must be finite and positive")
    n_reg = max(1, round(float(pace_draw)))
    n_ot = max(1, round(float(pace_draw) * OT_MINUTES_EACH / REGULATION_MINUTES))
    models = (home_model, away_model)
    conversions = (home_conv, away_conv)
    counters = (_MutableCounters(), _MutableCounters())
    team = 0 if uniforms.random() < 0.5 else 1
    first_team = team
    max_attempts_seen = 0

    def play_period(trips_per_team: int) -> None:
        nonlocal team, max_attempts_seen
        for _ in range(2 * trips_per_team):
            attempts_used = _play_trip(
                counters[team], models[team], conversions[team], uniforms, config
            )
            max_attempts_seen = max(max_attempts_seen, attempts_used)
            team = 1 - team

    play_period(n_reg)
    ot_periods = 0
    while counters[0].points == counters[1].points:
        ot_periods += 1
        if ot_periods > config.max_ot_periods:
            raise NonterminatingSequenceError(
                f"regulation tied and {config.max_ot_periods} OT periods exhausted without a winner"
            )
        play_period(n_ot)
    home_delta_off, home_delta_def, away_delta_off, away_delta_def = deltas
    return GameDraw(
        home_points=counters[0].points,
        away_points=counters[1].points,
        ot_periods=ot_periods,
        pace_draw=float(pace_draw),
        possessions_regulation_per_team=n_reg,
        possessions_ot_per_team_per_period=n_ot,
        first_possession_team=first_team,
        home=counters[0].snapshot(),
        away=counters[1].snapshot(),
        home_off_delta=home_delta_off,
        home_def_delta=home_delta_def,
        away_off_delta=away_delta_off,
        away_def_delta=away_delta_def,
        max_attempts_in_trip=max_attempts_seen,
    )


def play_game(
    home_rates: SimulationRates,
    away_rates: SimulationRates,
    *,
    pace_draw: float,
    uniforms: UniformSource,
    config: SimulationConfig | None = None,
    home_off_delta: float = 0.0,
    home_def_delta: float = 0.0,
    away_off_delta: float = 0.0,
    away_def_delta: float = 0.0,
) -> GameDraw:
    """Play one game at a fixed pace draw (reconciled; typed errors propagate)."""
    cfg = config or SimulationConfig()
    home_model = _team_model(home_rates)
    away_model = _team_model(away_rates)
    home_conv = adjusted_conversions(home_rates, home_off_delta, away_def_delta)
    away_conv = adjusted_conversions(away_rates, away_off_delta, home_def_delta)
    draw = _play_game_models(
        home_model,
        away_model,
        home_conv,
        away_conv,
        pace_draw=pace_draw,
        uniforms=uniforms,
        config=cfg,
        deltas=(home_off_delta, home_def_delta, away_off_delta, away_def_delta),
    )
    reconcile_draw(
        draw, max_ot_periods=cfg.max_ot_periods, max_attempts_per_trip=cfg.max_attempts_per_trip
    )
    return draw


@dataclass(frozen=True)
class SimulationResult:
    game_id: str
    draws: tuple[GameDraw, ...]
    n_requested: int
    n_failed: int
    failure_counts: tuple[tuple[str, int], ...]
    pace_mean: float
    pace_sd_used: float
    skill_mode: str
    rotation_mode: str
    rotation_requested_home: int
    rotation_succeeded_home: int
    rotation_requested_away: int
    rotation_succeeded_away: int
    runtime_seconds: float
    seed: int
    deadball_residual_home: float = 0.0
    deadball_residual_away: float = 0.0
    deadball_clipped_home: bool = False
    deadball_clipped_away: bool = False

    @property
    def n_succeeded(self) -> int:
        return len(self.draws)

    def arrays(self) -> dict[str, NDArray[np.float64]]:
        home = np.array([d.home_points for d in self.draws], dtype=np.float64)
        away = np.array([d.away_points for d in self.draws], dtype=np.float64)
        return {
            "home": home,
            "away": away,
            "total": home + away,
            "margin": home - away,
            "ot": np.array([d.ot_periods for d in self.draws], dtype=np.float64),
            "pace": np.array([d.pace_draw for d in self.draws], dtype=np.float64),
        }


def _sampler_seed(base_seed: int, index: int) -> int:
    child = np.random.SeedSequence(int(base_seed)).spawn(3)[index]
    return int(child.generate_state(1)[0])


def _skill_seed(base_seed: int) -> int:
    """Separate skill-sampling stream (NB3 pairing; main stream untouched).

    Keeping sampled-skill normals off the pace/uniform generator makes the
    four uncertainty cells common-random-number comparable: fixed vs
    sampled skill share pace draws and (until outcomes diverge) trip
    uniforms. Fixed-mode and empty-effect runs consume nothing from this
    stream, so their draws are unchanged from v1.
    """
    child = np.random.SeedSequence(int(base_seed)).spawn(4)[3]
    return int(child.generate_state(1)[0])


def deadball_diagnostics(sim_rates: SimulationRates) -> dict[str, Any]:
    """Raw #556 FTA residual per FGA and whether the clamp engaged (NB1)."""
    r = sim_rates.rates
    residual = r.free_throws_per_fga - 2.0 * r.separate_trips_per_fga - r.and_ones_per_fga
    return {
        "residual_per_fga": float(residual),
        "per_fga_used": float(max(0.0, residual)),
        "clipped": bool(residual < -1e-12),
    }


def simulate_games(
    game: GameSimulationInput,
    config: SimulationConfig | None = None,
    *,
    rotation_override: tuple[RotationDraw, RotationDraw] | None = None,
) -> SimulationResult:
    """Generate ``config.n_draws`` reconciled draws for one game.

    Rotation draws are paired by index from two independent #567 samplers
    (``fixed_ot_periods=0``; game OT is decided by tied scores here). With
    ``rotation_override=(home_draw, away_draw)`` that fixed pair is reused
    for every draw — the seam for seeded personnel fixtures. Draws that fail
    with a typed ``SimulationError`` are counted in ``failure_counts`` and
    excluded, never repaired; if every draw fails the error propagates.
    Per-draw consumption order: pace from the main generator, sampled home
    effects then sampled away effects from a separate skill generator
    (NB3 pairing), then trip uniforms from the main generator.
    """
    cfg = config or SimulationConfig()
    started = time.perf_counter()
    home_model = _team_model(game.home_rates)
    away_model = _team_model(game.away_rates)
    home_expected: dict[int, float] | None = None
    away_expected: dict[int, float] | None = None
    if game.home_rotation is not None:
        home_expected = expected_rotation_minutes(game.home_rotation)
    if game.away_rotation is not None:
        away_expected = expected_rotation_minutes(game.away_rotation)
    if cfg.rotation_mode == "sampled" and rotation_override is None:
        if game.home_rotation is None or game.away_rotation is None:
            raise SimulationInputError(
                "sampled rotation mode requires home and away TeamGameInput rotations"
            )
    home_rot_draws: tuple[RotationDraw, ...] = ()
    away_rot_draws: tuple[RotationDraw, ...] = ()
    rot_req_home = rot_req_away = rot_ok_home = rot_ok_away = 0
    if rotation_override is None and cfg.rotation_mode == "sampled":
        assert game.home_rotation is not None and game.away_rotation is not None
        home_res = sample_rotations(
            game.home_rotation,
            SamplerConfig(
                n_draws=cfg.n_draws,
                seed=_sampler_seed(cfg.seed, 0),
                cond_sigma=cfg.rotation_cond_sigma,
                ot_probability=cfg.rotation_ot_probability,
                fixed_ot_periods=0,
                store_lineups=False,
            ),
        )
        away_res = sample_rotations(
            game.away_rotation,
            SamplerConfig(
                n_draws=cfg.n_draws,
                seed=_sampler_seed(cfg.seed, 1),
                cond_sigma=cfg.rotation_cond_sigma,
                ot_probability=cfg.rotation_ot_probability,
                fixed_ot_periods=0,
                store_lineups=False,
            ),
        )
        home_rot_draws = home_res.draws
        away_rot_draws = away_res.draws
        rot_req_home, rot_ok_home = home_res.requested, home_res.n_succeeded
        rot_req_away, rot_ok_away = away_res.requested, away_res.n_succeeded
    elif rotation_override is not None:
        home_rot_draws = (rotation_override[0],)
        away_rot_draws = (rotation_override[1],)
        rot_req_home = rot_req_away = rot_ok_home = rot_ok_away = cfg.n_draws
    rng = np.random.default_rng(_sampler_seed(cfg.seed, 2))
    rng_skills = np.random.default_rng(_skill_seed(cfg.seed))
    uniforms = NumpyUniforms(rng)
    draws: list[GameDraw] = []
    failures: dict[str, int] = {}
    n_failed = 0
    for idx in range(cfg.n_draws):
        try:
            pace_draw = float(
                np.clip(
                    rng.normal(game.pace_mean, game.pace_sd_used),
                    PACE_CLIP_LOW,
                    PACE_CLIP_HIGH,
                )
            )
            home_effects = _sample_effects(game.home_effects, rng_skills, cfg.skill_mode)
            away_effects = _sample_effects(game.away_effects, rng_skills, cfg.skill_mode)
            if rotation_override is not None or cfg.rotation_mode == "sampled":
                if not home_rot_draws or not away_rot_draws:
                    raise SimulationInputError("rotation sampler produced no succeeded draws")
                home_minutes = dict(home_rot_draws[idx % len(home_rot_draws)].regulation_minutes)
                away_minutes = dict(away_rot_draws[idx % len(away_rot_draws)].regulation_minutes)
            else:
                home_minutes = dict(home_expected or {})
                away_minutes = dict(away_expected or {})
            if home_expected is not None and home_minutes:
                home_off, home_def = personnel_deltas(home_effects, home_minutes, home_expected)
            else:
                home_off, home_def = 0.0, 0.0
            if away_expected is not None and away_minutes:
                away_off, away_def = personnel_deltas(away_effects, away_minutes, away_expected)
            else:
                away_off, away_def = 0.0, 0.0
            home_conv = adjusted_conversions(game.home_rates, home_off, away_def)
            away_conv = adjusted_conversions(game.away_rates, away_off, home_def)
            draw = _play_game_models(
                home_model,
                away_model,
                home_conv,
                away_conv,
                pace_draw=pace_draw,
                uniforms=uniforms,
                config=cfg,
                deltas=(home_off, home_def, away_off, away_def),
            )
            reconcile_draw(
                draw,
                max_ot_periods=cfg.max_ot_periods,
                max_attempts_per_trip=cfg.max_attempts_per_trip,
            )
            draws.append(draw)
        except SimulationError as exc:
            n_failed += 1
            key = type(exc).__name__
            failures[key] = failures.get(key, 0) + 1
    if not draws:
        raise SimulationError(
            f"all {cfg.n_draws} draws failed for game {game.game_id}: {sorted(failures.items())}"
        )
    return SimulationResult(
        game_id=game.game_id,
        draws=tuple(draws),
        n_requested=cfg.n_draws,
        n_failed=n_failed,
        failure_counts=tuple(sorted(failures.items())),
        pace_mean=float(game.pace_mean),
        pace_sd_used=game.pace_sd_used,
        skill_mode=cfg.skill_mode,
        rotation_mode=cfg.rotation_mode,
        rotation_requested_home=rot_req_home,
        rotation_succeeded_home=rot_ok_home,
        rotation_requested_away=rot_req_away,
        rotation_succeeded_away=rot_ok_away,
        runtime_seconds=time.perf_counter() - started,
        seed=cfg.seed,
        deadball_residual_home=float(deadball_diagnostics(game.home_rates)["residual_per_fga"]),
        deadball_residual_away=float(deadball_diagnostics(game.away_rates)["residual_per_fga"]),
        deadball_clipped_home=home_model.deadball_residual_clipped,
        deadball_clipped_away=away_model.deadball_residual_clipped,
    )


# --- summaries / controls ----------------------------------------------------------


@dataclass(frozen=True)
class SummaryMetrics:
    n: int
    home_mean: float
    away_mean: float
    total_mean: float
    margin_mean: float
    total_sd: float
    margin_sd: float
    win_prob_home: float
    ot_prob: float
    blowout_prob: float
    blowout_home_prob: float
    pace_mean_realised: float | None
    quantiles: dict[str, dict[str, float]]
    tie_prob: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "n": self.n,
            "home_mean": self.home_mean,
            "away_mean": self.away_mean,
            "total_mean": self.total_mean,
            "margin_mean": self.margin_mean,
            "total_sd": self.total_sd,
            "margin_sd": self.margin_sd,
            "win_prob_home": self.win_prob_home,
            "tie_prob": self.tie_prob,
            "ot_prob": self.ot_prob,
            "blowout_prob": self.blowout_prob,
            "blowout_home_prob": self.blowout_home_prob,
            "pace_mean_realised": self.pace_mean_realised,
            "quantiles": self.quantiles,
        }


def _sd(values: NDArray[np.float64]) -> float:
    return float(np.std(values, ddof=1)) if len(values) > 1 else 0.0


def summarize_arrays(
    home: NDArray[np.float64],
    away: NDArray[np.float64],
    *,
    ot: NDArray[np.float64] | None = None,
    pace: NDArray[np.float64] | None = None,
    tie_split: bool = False,
) -> SummaryMetrics:
    home = np.asarray(home, dtype=np.float64)
    away = np.asarray(away, dtype=np.float64)
    if len(home) == 0 or len(home) != len(away):
        raise SimulationInputError("summary arrays must be nonempty and aligned")
    total = home + away
    margin = home - away

    def quantiles(values: NDArray[np.float64]) -> dict[str, float]:
        qs = np.quantile(values, QUANTILE_LEVELS)
        return {
            f"q{int(level * 100):02d}": float(q)
            for level, q in zip(QUANTILE_LEVELS, qs, strict=True)
        }

    tie_prob = float(np.mean(home == away))
    # Simulated draws never tie (OT resolves or the draw fails). The no-OT
    # Poisson control can tie; splitting ties 50/50 (PR #610 NB6) removes
    # the ~1.3pt win-probability handicap of counting ties as non-wins.
    win_prob_home = float(np.mean(home > away)) + (0.5 * tie_prob if tie_split else 0.0)
    return SummaryMetrics(
        n=int(len(home)),
        home_mean=float(np.mean(home)),
        away_mean=float(np.mean(away)),
        total_mean=float(np.mean(total)),
        margin_mean=float(np.mean(margin)),
        total_sd=_sd(total),
        margin_sd=_sd(margin),
        win_prob_home=win_prob_home,
        tie_prob=tie_prob,
        ot_prob=float(np.mean(ot > 0)) if ot is not None else 0.0,
        blowout_prob=float(np.mean(np.abs(margin) >= BLOWOUT_MARGIN)),
        blowout_home_prob=float(np.mean(margin >= BLOWOUT_MARGIN)),
        pace_mean_realised=float(np.mean(pace)) if pace is not None else None,
        quantiles={
            "home": quantiles(home),
            "away": quantiles(away),
            "total": quantiles(total),
            "margin": quantiles(margin),
        },
    )


def summarize_result(result: SimulationResult) -> SummaryMetrics:
    arr = result.arrays()
    return summarize_arrays(arr["home"], arr["away"], ot=arr["ot"], pace=arr["pace"])


def deterministic_game(game: GameSimulationInput) -> RegulationGame:
    """#556 deterministic control at the mean pace (expected rotation, no OT)."""
    return regulation_game(float(game.pace_mean), game.home_rates.rates, game.away_rates.rates)


def poisson_control_summary(
    game: GameSimulationInput, *, n_draws: int, seed: int
) -> SummaryMetrics:
    """Independent-Poisson control (frozen form).

    Home and away scores are independent Poisson draws with means equal to
    the #556 deterministic points (variance = mean by the Poisson definition;
    there is no OT, so ``ot_prob`` is 0 and tied draws split 50/50 into the
    win probability, NB6 of PR #610).
    """
    line = deterministic_game(game)
    rng = np.random.default_rng(seed)
    home = rng.poisson(max(0.0, line.home.points), size=n_draws).astype(np.float64)
    away = rng.poisson(max(0.0, line.away.points), size=n_draws).astype(np.float64)
    return summarize_arrays(home, away, tie_split=True)


@dataclass(frozen=True)
class UncertaintyComparison:
    combos: dict[str, SummaryMetrics]
    skill_variance_effect: float
    rotation_variance_effect: float
    interaction_variance: float
    cell_margin_var_se: dict[str, float] = field(default_factory=dict)
    effect_ses: dict[str, float] = field(default_factory=dict)
    noise_dominated: dict[str, bool] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        combos: dict[str, Any] = {}
        for name, metrics in self.combos.items():
            entry = metrics.to_dict()
            entry["margin_var_se"] = self.cell_margin_var_se.get(name)
            entry["margin_mean_se"] = (
                metrics.margin_sd / math.sqrt(metrics.n) if metrics.n else None
            )
            combos[name] = entry
        return {
            "combos": combos,
            "skill_variance_effect": self.skill_variance_effect,
            "rotation_variance_effect": self.rotation_variance_effect,
            "interaction_variance": self.interaction_variance,
            "effect_ses": self.effect_ses,
            "noise_dominated": self.noise_dominated,
            "note": (
                "skill effect = Var(margin) sampled-skill/expected-rotation minus "
                "fixed-skill/expected-rotation; rotation effect analogously; "
                "interaction is the remainder in the sampled/sampled cell. Cells "
                "share pace/uniform streams (common random numbers, NB3); effect "
                "SEs are paired influence-function SEs; an effect is labelled "
                "noise-dominated when |effect| < 2*SE"
            ),
        }


def compare_uncertainty_sources(
    game: GameSimulationInput, config: SimulationConfig | None = None
) -> UncertaintyComparison:
    """Four-cell fixed/sampled skill x expected/sampled rotation comparison.

    Common-random-numbers design (NB3): all cells share the config seed;
    rotation samplers have their own seeded streams, pace/uniforms share
    the main stream, and sampled-skill normals use a separate stream, so
    cells are paired draw-by-draw. Effect SEs use paired influence
    functions for the variance differences.
    """
    base = config or SimulationConfig()
    combos: dict[str, SummaryMetrics] = {}
    variances: dict[str, float] = {}
    margin_arrays: dict[str, NDArray[np.float64]] = {}
    for skill_mode in ("fixed", "sampled"):
        for rotation_mode in ("expected", "sampled"):
            cell = replace(base, skill_mode=skill_mode, rotation_mode=rotation_mode)
            result = simulate_games(game, cell)
            metrics = summarize_result(result)
            name = f"skill_{skill_mode}_rotation_{rotation_mode}"
            combos[name] = metrics
            variances[name] = metrics.margin_sd**2
            margin_arrays[name] = result.arrays()["margin"]
    base_var = variances["skill_fixed_rotation_expected"]
    skill_effect = variances["skill_sampled_rotation_expected"] - base_var
    rotation_effect = variances["skill_fixed_rotation_sampled"] - base_var
    interaction = (
        variances["skill_sampled_rotation_sampled"] - base_var - skill_effect - rotation_effect
    )
    cell_var_se = {
        name: float(var * math.sqrt(2.0 / max(1, combos[name].n - 1)))
        for name, var in variances.items()
    }
    n_common = min(len(a) for a in margin_arrays.values())

    def influence(name: str) -> NDArray[np.float64]:
        values = margin_arrays[name][:n_common]
        return (values - float(np.mean(values))) ** 2 - float(np.var(values, ddof=1))

    def paired_se(terms: Sequence[tuple[str, float]]) -> float:
        combined = sum(sign * influence(name) for name, sign in terms)
        return float(np.std(combined, ddof=1) / math.sqrt(n_common)) if n_common > 1 else 0.0

    effect_ses = {
        "skill": paired_se(
            [("skill_sampled_rotation_expected", 1.0), ("skill_fixed_rotation_expected", -1.0)]
        ),
        "rotation": paired_se(
            [("skill_fixed_rotation_sampled", 1.0), ("skill_fixed_rotation_expected", -1.0)]
        ),
        "interaction": paired_se(
            [
                ("skill_sampled_rotation_sampled", 1.0),
                ("skill_sampled_rotation_expected", -1.0),
                ("skill_fixed_rotation_sampled", -1.0),
                ("skill_fixed_rotation_expected", 1.0),
            ]
        ),
    }
    effects = {
        "skill": float(skill_effect),
        "rotation": float(rotation_effect),
        "interaction": float(interaction),
    }
    noise_dominated = {key: bool(abs(effects[key]) < 2.0 * effect_ses[key]) for key in effects}
    return UncertaintyComparison(
        combos=combos,
        skill_variance_effect=float(skill_effect),
        rotation_variance_effect=float(rotation_effect),
        interaction_variance=float(interaction),
        cell_margin_var_se=cell_var_se,
        effect_ses=effect_ses,
        noise_dominated=noise_dominated,
    )


def mc_sensitivity(
    game: GameSimulationInput,
    config: SimulationConfig,
    draw_counts: Sequence[int] = (200, 1000, 5000),
) -> dict[str, Any]:
    """Monte Carlo error vs draw count for one game (same base seed)."""
    out: dict[str, Any] = {}
    for count in draw_counts:
        cell = replace(config, n_draws=int(count))
        result = simulate_games(game, cell)
        metrics = summarize_result(result)
        n = max(1, metrics.n)
        out[str(int(count))] = {
            "summary": metrics.to_dict(),
            "n_failed": result.n_failed,
            "mc_se_margin_mean": metrics.margin_sd / math.sqrt(n),
            "mc_se_home_mean": _sd(result.arrays()["home"]) / math.sqrt(n),
            "mc_se_win_prob": math.sqrt(
                max(0.0, metrics.win_prob_home * (1.0 - metrics.win_prob_home)) / n
            ),
            "runtime_seconds": result.runtime_seconds,
            "runtime_seconds_per_game_draw": result.runtime_seconds / max(1, result.n_requested),
        }
    return out


# --- calibration -------------------------------------------------------------------


@dataclass(frozen=True)
class CalibrationGame:
    game: GameSimulationInput
    actual_home_points: int
    actual_away_points: int
    actual_ot_periods: int = 0

    @property
    def actual_total(self) -> int:
        return self.actual_home_points + self.actual_away_points

    @property
    def actual_margin(self) -> int:
        return self.actual_home_points - self.actual_away_points

    @property
    def home_won(self) -> bool:
        return self.actual_home_points > self.actual_away_points


def _pit(draws: NDArray[np.float64], actual: float) -> float:
    """Mid-rank PIT: P(sim < actual) + 0.5 * P(sim == actual)."""
    below = float(np.mean(draws < actual))
    equal = float(np.mean(draws == actual))
    return below + 0.5 * equal


def _ks_uniform(pits: Sequence[float]) -> float:
    if not pits:
        return 0.0
    ordered = np.sort(np.asarray(pits, dtype=np.float64))
    n = len(ordered)
    ecdf_hi = np.arange(1, n + 1) / n
    ecdf_lo = np.arange(0, n) / n
    return float(np.max(np.maximum(np.abs(ecdf_hi - ordered), np.abs(ordered - ecdf_lo))))


def _logloss(prob: float, outcome: bool) -> float:
    p = min(max(float(prob), 1e-6), 1.0 - 1e-6)
    return -(math.log(p) if outcome else math.log(1.0 - p))


def _aggregates_from_rows(rows: list[dict[str, Any]], runtime_total: float) -> dict[str, Any]:
    """Single-source calibration aggregates over per-game rows (B2/NB1)."""
    n = len(rows)

    def mean_of(key: str) -> float:
        return float(np.mean([float(r[key]) for r in rows])) if rows else 0.0

    def coverage_of(key: str) -> float:
        return float(np.mean([1.0 if r["coverage"][key] else 0.0 for r in rows])) if rows else 0.0

    def deciles(pits: list[float]) -> list[int]:
        counts = [0] * 10
        for value in pits:
            counts[min(9, max(0, int(value * 10)))] += 1
        return counts

    def resid_var(key: str) -> float:
        return float(np.var([float(r[key]) for r in rows])) if rows else 0.0

    def ratio(realised: float, sim: float) -> float | None:
        return (realised / sim) if sim > 0 else None

    pits_margin = [float(r["pit_margin"]) for r in rows]
    pits_total = [float(r["pit_total"]) for r in rows]
    resid_home_var = resid_var("resid_home")
    resid_away_var = resid_var("resid_away")
    mean_var_home = mean_of("var_home_sim")
    mean_var_away = mean_of("var_away_sim")
    if n > 2:
        resid_corr = float(
            np.corrcoef(
                [float(r["resid_home"]) for r in rows],
                [float(r["resid_away"]) for r in rows],
            )[0, 1]
        )
    else:
        resid_corr = 0.0
    clipped_home = sum(1 for r in rows if r.get("deadball_clipped_home"))
    clipped_away = sum(1 for r in rows if r.get("deadball_clipped_away"))
    return {
        "n_games": n,
        "coverage": {
            key: coverage_of(key)
            for key in (
                "margin_50",
                "margin_80",
                "margin_95",
                "total_50",
                "total_80",
                "total_95",
            )
        },
        "pit_margin": {
            "mean": float(np.mean(pits_margin)) if pits_margin else None,
            "sd": float(np.std(pits_margin)) if pits_margin else None,
            "ks": _ks_uniform(pits_margin),
            "deciles": deciles(pits_margin),
        },
        "pit_total": {
            "mean": float(np.mean(pits_total)) if pits_total else None,
            "sd": float(np.std(pits_total)) if pits_total else None,
            "ks": _ks_uniform(pits_total),
            "deciles": deciles(pits_total),
        },
        "win_logloss_sim": mean_of("logloss_sim"),
        "win_logloss_control": mean_of("logloss_control"),
        "win_brier_sim": mean_of("brier_sim"),
        "win_brier_control": mean_of("brier_control"),
        "joint_variance": {
            "mean_sim_var_home": mean_var_home,
            "realised_resid_var_home": resid_home_var,
            "ratio_home": ratio(resid_home_var, mean_var_home),
            "mean_sim_var_away": mean_var_away,
            "realised_resid_var_away": resid_away_var,
            "ratio_away": ratio(resid_away_var, mean_var_away),
            "mean_sim_var_margin": mean_of("var_margin_sim"),
            "realised_resid_var_margin": resid_var("resid_margin"),
            "ratio_margin": ratio(resid_var("resid_margin"), mean_of("var_margin_sim")),
            "mean_sim_var_total": mean_of("var_total_sim"),
            "realised_resid_var_total": resid_var("resid_total"),
            "ratio_total": ratio(resid_var("resid_total"), mean_of("var_total_sim")),
            "mean_corr_home_away_sim": mean_of("corr_home_away_sim"),
            "realised_corr_home_away": resid_corr,
            "definition": (
                "realised variances/correlation are over per-game residuals "
                "(actual minus per-game sim mean); simulated values are mean "
                "per-game sim variances/correlations. Per-team marginals "
                "right with margin/total ratios off in opposite directions "
                "diagnoses shared game-level coupling, not marginal variance"
            ),
        },
        "deadball_residual": {
            "games_clipped_home": int(clipped_home),
            "games_clipped_away": int(clipped_away),
            "fraction_clipped_sides": (((clipped_home + clipped_away) / (2 * n)) if n else 0.0),
            "min_residual_home": (
                float(min(float(r["deadball_residual_home"]) for r in rows)) if rows else None
            ),
            "min_residual_away": (
                float(min(float(r["deadball_residual_away"]) for r in rows)) if rows else None
            ),
        },
        "runtime_seconds_total": runtime_total,
        "runtime_seconds_per_game": (runtime_total / n) if n else 0.0,
        "n_failed_draws_total": int(sum(int(r["n_failed"]) for r in rows)),
    }


def calibrate_games(
    games: Sequence[CalibrationGame], config: SimulationConfig | None = None
) -> dict[str, Any]:
    """Score simulated distributions against realised final scores.

    Frozen definitions: central intervals are per-game sim quantiles;
    PIT is the mid-rank version above; win-probability log loss clips at
    1e-6. The control is the independent-Poisson summary at the same draw
    count. Joint-variance rows compare mean per-game sim variance with the
    realised variance of residuals around per-game sim means.
    """
    base = config or SimulationConfig()
    rows: list[dict[str, Any]] = []
    children = np.random.SeedSequence(base.seed).spawn(max(1, len(games)))
    started = time.perf_counter()
    for idx, entry in enumerate(games):
        game_seed = int(children[idx].generate_state(1)[0]) if games else base.seed
        cell = replace(base, seed=game_seed)
        result = simulate_games(entry.game, cell)
        metrics = summarize_result(result)
        arr = result.arrays()
        control = poisson_control_summary(entry.game, n_draws=base.n_draws, seed=game_seed + 7919)
        line = deterministic_game(entry.game)
        coverage: dict[str, Any] = {}
        for level in COVERAGE_LEVELS:
            lo_q, hi_q = (1.0 - level) / 2.0, 1.0 - (1.0 - level) / 2.0
            for target, draws, actual in (
                ("margin", arr["margin"], float(entry.actual_margin)),
                ("total", arr["total"], float(entry.actual_total)),
            ):
                lo, hi = np.quantile(draws, [lo_q, hi_q])
                coverage[f"{target}_{int(level * 100)}"] = bool(float(lo) <= actual <= float(hi))
        corr = (
            float(np.corrcoef(arr["home"], arr["away"])[0, 1])
            if len(arr["home"]) > 2 and np.std(arr["home"]) > 0 and np.std(arr["away"]) > 0
            else 0.0
        )
        rows.append(
            {
                "game_id": entry.game.game_id,
                "actual_home": entry.actual_home_points,
                "actual_away": entry.actual_away_points,
                "actual_ot_periods": entry.actual_ot_periods,
                "sim": metrics.to_dict(),
                "control_poisson": control.to_dict(),
                "deterministic_home": line.home.points,
                "deterministic_away": line.away.points,
                "pit_margin": _pit(arr["margin"], float(entry.actual_margin)),
                "pit_total": _pit(arr["total"], float(entry.actual_total)),
                "coverage": coverage,
                "win_prob_home_sim": metrics.win_prob_home,
                "win_prob_home_control": control.win_prob_home,
                "home_won": entry.home_won,
                "logloss_sim": _logloss(metrics.win_prob_home, entry.home_won),
                "logloss_control": _logloss(control.win_prob_home, entry.home_won),
                "brier_sim": (metrics.win_prob_home - (1.0 if entry.home_won else 0.0)) ** 2,
                "brier_control": (control.win_prob_home - (1.0 if entry.home_won else 0.0)) ** 2,
                "var_margin_sim": metrics.margin_sd**2,
                "var_total_sim": metrics.total_sd**2,
                "var_home_sim": float(np.var(arr["home"], ddof=1)) if len(arr["home"]) > 1 else 0.0,
                "var_away_sim": float(np.var(arr["away"], ddof=1)) if len(arr["away"]) > 1 else 0.0,
                "corr_home_away_sim": corr,
                "resid_home": float(entry.actual_home_points) - metrics.home_mean,
                "resid_away": float(entry.actual_away_points) - metrics.away_mean,
                "resid_margin": float(entry.actual_margin) - metrics.margin_mean,
                "resid_total": float(entry.actual_total) - metrics.total_mean,
                "deadball_residual_home": result.deadball_residual_home,
                "deadball_residual_away": result.deadball_residual_away,
                "deadball_clipped_home": result.deadball_clipped_home,
                "deadball_clipped_away": result.deadball_clipped_away,
                "n_failed": result.n_failed,
                "failure_counts": dict(result.failure_counts),
                "runtime_seconds": result.runtime_seconds,
            }
        )
    runtime_total = time.perf_counter() - started
    return {"aggregates": _aggregates_from_rows(rows, runtime_total), "games": rows}


CAL_COVERAGE80_LOW = 0.60
CAL_COVERAGE80_HIGH = 0.95
CAL_PIT_KS_MAX = 0.20
CAL_LOGLOSS_TOLERANCE = 0.02
CAL_MC_SE_WIN_PROB_MAX = 0.02


def verdict_from_calibration(
    calibration: dict[str, Any],
    mc_summary: dict[str, Any] | None = None,
    production_draws: int | None = None,
) -> tuple[str, list[str]]:
    """Frozen falsification rule: retain #556 unless the sim clears every bar.

    A pass is labelled PROVISIONAL (PR #610 NB4): the bars were frozen in
    the same commit as the first results (predeclaration is unverifiable
    from git), the KS bar 0.20 sits near the n=40 5% critical value
    (~0.21), and bounded slices carry no joined personnel effects unless
    the caller supplied them.
    """
    reasons: list[str] = []
    agg = calibration.get("aggregates", {})
    if not agg or int(agg.get("n_games", 0)) == 0:
        return "insufficient_evidence_retain_556", ["no calibration games"]
    cov80 = float(agg["coverage"]["margin_80"])
    if not (CAL_COVERAGE80_LOW <= cov80 <= CAL_COVERAGE80_HIGH):
        reasons.append(
            f"margin 80% coverage {cov80:.3f} outside [{CAL_COVERAGE80_LOW}, {CAL_COVERAGE80_HIGH}] "
            "(revise shared coupling/pace transitions; check joint_variance aggregates)"
        )
    ks = float(agg["pit_margin"]["ks"])
    if ks > CAL_PIT_KS_MAX:
        reasons.append(f"margin PIT KS {ks:.3f} > {CAL_PIT_KS_MAX} (revise margin transitions)")
    delta_ll = float(agg["win_logloss_sim"]) - float(agg["win_logloss_control"])
    if delta_ll > CAL_LOGLOSS_TOLERANCE:
        reasons.append(
            f"win logloss worse than Poisson control by {delta_ll:+.4f} > {CAL_LOGLOSS_TOLERANCE} "
            "(revise conversion/personnel transitions)"
        )
    if mc_summary:
        # The noise bar applies at the production draw count only (small
        # sensitivity counts exist to measure the 1/sqrt(N) decay).
        counts_to_check = (
            [str(production_draws)]
            if production_draws is not None and str(production_draws) in mc_summary
            else list(mc_summary)
        )
        for count in counts_to_check:
            se = float(mc_summary[count].get("mc_se_win_prob", 0.0))
            if se > CAL_MC_SE_WIN_PROB_MAX:
                reasons.append(
                    f"MC SE(win prob) at {count} draws is {se:.4f} > {CAL_MC_SE_WIN_PROB_MAX} "
                    "(material Monte Carlo noise at labelled draw count)"
                )
                break
    if reasons:
        return "retain_556_deterministic", reasons
    n_games = int(agg.get("n_games", 0))
    return "retain_simulation_for_distribution_use_PROVISIONAL", [
        "all frozen calibration bars cleared",
        f"PROVISIONAL: n={n_games} calibration games; bars loose at this n "
        f"(KS bar {CAL_PIT_KS_MAX} vs ~{1.36 / math.sqrt(max(1, n_games)):.2f} "
        "5% critical value); personnel effects only if supplied by caller",
    ]


# --- deterministic fixtures ----------------------------------------------------------


def _fixture_rates(**overrides: float) -> SimulationRates:
    base: dict[str, float] = {
        "three_share": 0.0,
        "made_two_per_fga": 0.25,
        "made_three_per_fga": 0.0,
        "turnovers_per_possession": 0.0,
        "free_throws_per_fga": 0.0,
        "ft_conversion": 0.5,
        "separate_trips_per_fga": 0.0,
        "and_ones_per_fga": 0.0,
        "continuation": 0.0,
    }
    base.update(overrides)
    rates = Rates(
        three_share=float(base["three_share"]),
        made_two_per_fga=float(base["made_two_per_fga"]),
        made_three_per_fga=float(base["made_three_per_fga"]),
        turnovers_per_possession=float(base["turnovers_per_possession"]),
        free_throws_per_fga=float(base["free_throws_per_fga"]),
        ft_conversion=float(base["ft_conversion"]),
        separate_trips_per_fga=float(base["separate_trips_per_fga"]),
        and_ones_per_fga=float(base["and_ones_per_fga"]),
        continuation=float(base["continuation"]),
    )
    return SimulationRates.from_team_rates(rates, tov_live_share=0.5)


def and_one_fixture_draw() -> GameDraw:
    """Every home trip: made 2PM plus a made and-one FT (3 points, 1 FTA)."""
    home = _fixture_rates(
        made_two_per_fga=0.5,
        and_ones_per_fga=0.5,
        free_throws_per_fga=0.5,
        ft_conversion=1.0,
    )
    away = _fixture_rates(
        made_two_per_fga=0.0,
        turnovers_per_possession=1.0,
    )
    draw = play_game(home, away, pace_draw=10.0, uniforms=ScriptedUniforms([0.0], repeat_last=True))
    return draw


def oreb_continuation_fixture_draw() -> GameDraw:
    """One scripted game: home OREB continuation, then a live away turnover."""
    home = _fixture_rates(continuation=1.0)
    away = _fixture_rates(made_two_per_fga=0.0, turnovers_per_possession=1.0)
    script = [
        0.0,  # jump ball: home first
        0.99,  # home trip: shot start
        0.99,  # attempt 1: two
        0.99,  # attempt 1: miss (conv 0.25)
        0.99,  # attempt 1: no dead-ball FT
        0.0,  # attempt 1: offensive rebound (continuation 1.0)
        0.99,  # attempt 2: two
        0.0,  # attempt 2: made
        0.99,  # attempt 2: no dead-ball FT
        0.99,  # attempt 2: no and-one
        0.0,  # away trip: turnover (p_tov 1.0)
        0.0,  # away turnover: live (live share 0.5)
    ]
    return play_game(home, away, pace_draw=1.0, uniforms=ScriptedUniforms(script))


def live_turnover_fixture_draw() -> GameDraw:
    """Home live turnover decides the trip; away then scores its only trip."""
    home = _fixture_rates(turnovers_per_possession=1.0)
    away = _fixture_rates(made_two_per_fga=1.0)
    script = [
        0.0,  # jump: home first
        0.0,  # home trip: turnover (p_tov 1.0)
        0.0,  # home turnover: live (live share 0.5)
        0.99,  # away trip: shot start
        0.99,  # away attempt: two
        0.0,  # away attempt: made (conv 1.0)
        0.99,  # away attempt: no dead-ball FT
        0.99,  # away attempt: no and-one
    ]
    draw = play_game(home, away, pace_draw=1.0, uniforms=ScriptedUniforms(script))
    return draw


def tied_regulation_ot_fixture_draw() -> GameDraw:
    """Scripted 2-2 regulation tie resolved in one OT period (4-2 home)."""
    rates = _fixture_rates()
    per_trip_made = [0.99, 0.99, 0.0, 0.99, 0.99]  # shot, two, made, no deadball, no and-one
    per_trip_miss = [0.99, 0.99, 0.99, 0.99, 0.99]  # shot, two, miss, no deadball, no rebound
    script = [0.0]  # jump: home first
    script += per_trip_made  # REG trip 1 home: 2-0
    script += per_trip_made  # REG trip 1 away: 2-2
    script += per_trip_miss  # REG trip 2 home: miss
    script += per_trip_miss  # REG trip 2 away: miss -> tied regulation
    script += per_trip_made  # OT trip 1 home: 4-2
    script += per_trip_miss  # OT trip 1 away: miss -> home wins
    return play_game(rates, rates, pace_draw=2.0, uniforms=ScriptedUniforms(script))


def nonterminating_fixture() -> dict[str, Any]:
    """Constant 0.99 uniforms + continuation 1.0: attempt cap must fire."""
    home = _fixture_rates(continuation=1.0)
    away = _fixture_rates()
    try:
        play_game(
            home,
            away,
            pace_draw=10.0,
            uniforms=ScriptedUniforms([0.99], repeat_last=True),
        )
    except NonterminatingSequenceError as exc:
        return {"error": type(exc).__name__, "message": str(exc)}
    raise AssertionError("nonterminating fixture unexpectedly terminated")  # pragma: no cover


def ot_cap_fixture() -> dict[str, Any]:
    """Always-tied deterministic makes exhaust the OT cap."""
    rates = _fixture_rates(made_two_per_fga=1.0, ft_conversion=1.0)
    try:
        play_game(
            rates,
            rates,
            pace_draw=10.0,
            uniforms=ScriptedUniforms([0.0], repeat_last=True),
            config=SimulationConfig(max_ot_periods=2),
        )
    except NonterminatingSequenceError as exc:
        return {"error": type(exc).__name__, "message": str(exc)}
    raise AssertionError("OT-cap fixture unexpectedly terminated")  # pragma: no cover


def deterministic_fixtures() -> dict[str, Any]:
    return {
        "and_one": and_one_fixture_draw().to_dict(),
        "oreb_continuation": oreb_continuation_fixture_draw().to_dict(),
        "live_turnover": live_turnover_fixture_draw().to_dict(),
        "tied_regulation_ot": tied_regulation_ot_fixture_draw().to_dict(),
        "nonterminating_guard": nonterminating_fixture(),
        "ot_cap_guard": ot_cap_fixture(),
    }


# --- synthetic game ------------------------------------------------------------------


def synthetic_league_rates(*, three_share: float = 0.39) -> SimulationRates:
    """League-shaped synthetic rates from #555 priors / typical #554 values."""
    conv_two, conv_three = 0.52, 0.355
    return SimulationRates.from_team_rates(
        Rates(
            three_share=three_share,
            made_two_per_fga=(1.0 - three_share) * conv_two,
            made_three_per_fga=three_share * conv_three,
            turnovers_per_possession=0.14,
            free_throws_per_fga=0.26,
            ft_conversion=0.75,
            separate_trips_per_fga=0.11,
            and_ones_per_fga=0.02,
            continuation=0.30,
        ),
        tov_live_share=float(CHANNEL_BY_NAME["tov_live_share"].prior),
        fouls_drawn_per_possession=float(CHANNEL_BY_NAME["fouls_drawn_per_possession"].prior),
    )


def synthetic_game_input() -> GameSimulationInput:
    """Two-sided synthetic game on the #567 base roster with a top creator."""
    games = synthetic_scenario_games()
    base = games["base"]
    home_rotation = replace(base, game_id="synthetic-568", team_id="SYN-H")
    away_rotation = replace(base, game_id="synthetic-568", team_id="SYN-A")

    def effects(creator_off: float) -> dict[int, PlayerEffect]:
        out: dict[int, PlayerEffect] = {}
        for pid in range(1, 13):
            if pid == 1:
                out[pid] = PlayerEffect(1, creator_off, 1.0, 2.0, 1.0)
            elif pid <= 5:
                out[pid] = PlayerEffect(pid, 2.0, 0.5, 1.5, 1.0)
            else:
                out[pid] = PlayerEffect(pid, -1.0, 0.0, 2.0, 1.5)
        return out

    return GameSimulationInput(
        game_id="synthetic-568",
        home_team_id="SYN-H",
        away_team_id="SYN-A",
        home_rates=synthetic_league_rates(),
        away_rates=synthetic_league_rates(three_share=0.41),
        pace_mean=99.0,
        pace_sd=5.0,
        home_rotation=home_rotation,
        away_rotation=away_rotation,
        home_effects=effects(creator_off=8.0),
        away_effects=effects(creator_off=6.0),
    )


# --- real-data CLI loader (lazy imports; never at import time) ------------------------


def _box_points(row: Any) -> int | None:
    if row.fgm is not None and row.fg3m is not None and row.ftm is not None:
        return int(2 * (row.fgm - row.fg3m) + 3 * row.fg3m + row.ftm)
    return None if row.pts is None else int(row.pts)


def _load_event_rows_season(data_root: Path, year: int) -> list[Any]:
    """Replicates scripts/m12_events_evidence.load_season (pinned, fail-closed)."""
    from bil.data.pace_four_factors import build_targets, load_box_team_games, load_pbp_team_games
    from bil.models.lebron.luck import BOX_PINS, season_sources
    from bil.models.m12_events import (
        build_event_rows,
        load_ft_evidence,
        load_pilot_counts,
        verify_pilot_artifacts,
        verify_sha256,
        with_box_team_oreb,
    )

    source = next(s for s in season_sources() if s.year == year)
    snapshot, _player_sha, team_sha = BOX_PINS[year]
    box_path = data_root / "raw" / source.label / snapshot / "team_game_logs.parquet"
    pilot_dir = data_root / "processed" / source.label / source.pilot_build
    verify_sha256(box_path, team_sha, label=f"{source.label} box team logs")
    verify_pilot_artifacts(pilot_dir, source.pilot_manifest_sha256)
    boxes = load_box_team_games(box_path, source="historical_box")
    pbps = load_pbp_team_games(pilot_dir / "possession.parquet")
    targets = build_targets(boxes, pbps)
    ft_evidence = load_ft_evidence(data_root, source.label, pilot_dir)
    pilot_counts, _diagnostics = load_pilot_counts(pilot_dir, ft_evidence=ft_evidence)
    rows = build_event_rows(targets, pilot_counts, tiers={year: _tier(year)})
    team_oreb_box: dict[tuple[str, str], int | None] = {}
    import duckdb

    connection = duckdb.connect()
    connection.execute("SET threads = 2")
    connection.execute("SET memory_limit = '2GB'")
    try:
        has_column = connection.execute(
            "SELECT count(*) FROM (DESCRIBE SELECT * FROM read_parquet(?)) WHERE column_name = 'team_oreb'",
            [str(box_path)],
        ).fetchone()
        if has_column and has_column[0]:
            for game_id, team_id, value in connection.execute(
                "SELECT game_id, team_id, team_oreb FROM read_parquet(?)", [str(box_path)]
            ).fetchall():
                team_oreb_box[(str(game_id), str(team_id))] = None if value is None else int(value)
    finally:
        connection.close()
    return with_box_team_oreb(rows, team_oreb_box)


def _tier(year: int) -> Any:
    from bil.models.m12_events import tier_for_season

    return tier_for_season(year)


def _stride_indices(n: int, wanted: int) -> list[int]:
    if wanted >= n:
        return list(range(n))
    if wanted <= 1:
        return [n // 2] if n else []
    return sorted({round(i * (n - 1) / (wanted - 1)) for i in range(wanted)})


def load_real_calibration_games(
    data_root: Path,
    *,
    max_games: int,
    panel_games: int,
    event_mode: Literal["walk_forward", "priors"],
    season: int = 2024,
    prior_season: int = 2023,
) -> tuple[list[CalibrationGame], dict[str, Any], dict[str, SimulationConfig]]:
    """Bounded Gold-season calibration slice via the #553/#554/#555/#567 joins.

    Pace is the #553 ``rolling_team`` arm with its per-game ``pace_sd``;
    shooting is the #554 ``prior_season_box_team`` arm computed from prior-
    season box aggregates (``shrink=False`` raw component, exactly the arm
    construction in ``predict_from_aggregates``); event rates are the #555
    ``.control`` channels (or frozen channel priors in ``priors`` mode).
    Rotations come from #567's bounded panel loader; games without both
    rotation inputs use expected-rotation mode and are labelled as such.
    No #548 ratings are joined in this CLI version (effects are empty, so
    the personnel adjustment is identically zero on the real slice; the
    mechanism is demonstrated on synthetic fixtures and via the API).
    """
    from bil.models.m12_pace import (
        build_fixed_controls,
        load_verified_season_data,
        predict_schedule,
        shared_game_targets,
    )
    from bil.models.m12_pace import (
        ot_periods as pace_ot_periods,
    )
    from bil.models.m12_rotations import load_real_panel_team_games
    from bil.models.m12_shooting import (
        BoxCounts,
        TeamGameKey,
        ZoneCounts,
        predict_from_aggregates,
        predicted_three_share,
    )

    started = time.perf_counter()
    loaded = load_verified_season_data(data_root)
    shared, _accounting = shared_game_targets(loaded.targets, loaded.home_by_game_team)
    fixed = build_fixed_controls(shared, loaded.boxes)
    pace_preds = predict_schedule(loaded.scheduled, shared, fixed, seasons=(season,))
    pace_by_game = {p.game_id: p for p in pace_preds}
    box_by_key: dict[tuple[str, str], Any] = {}
    for row in loaded.boxes:
        key = (row.game_id, row.team_id)
        if key in box_by_key:
            raise SimulationInputError(f"duplicate box key {key}")
        box_by_key[key] = row

    def aggregate(season_filter: int, team_id: str | None) -> BoxCounts:
        fga = fgm = fg3a = fg3m = 0
        for row in loaded.boxes:
            if row.season_start_year != season_filter:
                continue
            if team_id is not None and row.team_id != team_id:
                continue
            if row.fga is None or row.fgm is None or row.fg3a is None or row.fg3m is None:
                continue
            fga += int(row.fga)
            fgm += int(row.fgm)
            fg3a += int(row.fg3a)
            fg3m += int(row.fg3m)
        return BoxCounts(fga=fga, fgm=fgm, fg3a=fg3a, fg3m=fg3m)

    league_prior = aggregate(prior_season, None)
    team_prior_cache: dict[str, BoxCounts] = {}

    def shooting_rates(
        game_id: str, game_date: Any, season_year: int, team_id: str, opp_id: str
    ) -> Rates | None:
        if team_id not in team_prior_cache:
            team_prior_cache[team_id] = aggregate(prior_season, team_id)
        key = TeamGameKey(
            game_id=game_id,
            team_id=team_id,
            opp_team_id=opp_id,
            season_start_year=season_year,
            game_date=game_date,
        )
        prediction = predict_from_aggregates(
            key,
            league_counts=ZoneCounts(),
            team_counts=ZoneCounts(),
            opponent_counts=ZoneCounts(),
            box_league=BoxCounts(),
            box_team=BoxCounts(),
            box_opponent=BoxCounts(),
            prior_season_box_league=league_prior,
            prior_season_box_team=team_prior_cache[team_id],
        )
        component = (
            prediction.prior_season_box_team
            or prediction.prior_season_box_league
            or prediction.box_team
        )
        if component is None:
            return None
        three_share = predicted_three_share(prediction.arm("prior_season_box_team"))
        return Rates(
            three_share=three_share,
            made_two_per_fga=component.two_share * component.conv_two,
            made_three_per_fga=component.three_share * component.conv_three,
            turnovers_per_possession=0.0,  # filled by event join below
            free_throws_per_fga=0.0,
            ft_conversion=0.0,
            separate_trips_per_fga=0.0,
            and_ones_per_fga=0.0,
            continuation=0.0,
        )

    event_by_key: dict[tuple[str, str], Any] = {}
    if event_mode == "walk_forward":
        from bil.models.m12_events import forecast_rows

        rows: list[Any] = []
        for year in range(2019, season + 1):
            rows.extend(_load_event_rows_season(data_root, year))
        for forecast in forecast_rows(rows):
            event_by_key[(forecast.game_id, forecast.team_id)] = forecast

    def event_part(game_id: str, team_id: str) -> SimulationsRatesTuple | None:
        if event_mode == "priors":
            prior = CHANNEL_BY_NAME
            return (
                float(prior["tov_rate"].prior),
                float(prior["ft_rate"].prior),
                float(prior["ft_conversion"].prior),
                float(prior["shooting_foul_trips_per_fga"].prior),
                float(prior["and_one_per_fga"].prior),
                float(prior["orb_given_reboundable_miss"].prior),
                float(prior["tov_live_share"].prior),
                float(prior["fouls_drawn_per_possession"].prior),
            )
        forecast = event_by_key.get((game_id, team_id))
        if forecast is None:
            return None
        return (
            float(forecast.control("tov_rate")),
            float(forecast.control("ft_rate")),
            float(forecast.control("ft_conversion")),
            float(forecast.control("shooting_foul_trips_per_fga")),
            float(forecast.control("and_one_per_fga")),
            float(forecast.control("orb_given_reboundable_miss")),
            float(forecast.control("tov_live_share")),
            float(forecast.control("fouls_drawn_per_possession")),
        )

    panel_team_games, panel_info = load_real_panel_team_games(data_root, panel_games=panel_games)
    rotation_by_key = {(g.game_id, g.team_id): g for g in panel_team_games}
    cond_sigma = panel_info.get("cond_sigma_from_train_residuals")

    eligible: list[CalibrationGame] = []
    configs: dict[str, SimulationConfig] = {}
    failures: dict[str, int] = {}
    deadball_residuals: list[float] = []
    deadball_clipped_sides = 0

    def bump(reason: str) -> None:
        failures[reason] = failures.get(reason, 0) + 1

    for scheduled in sorted(
        (g for g in loaded.scheduled if g.season_start_year == season),
        key=lambda g: (g.game_date, g.game_id),
    ):
        if scheduled.home_team_id is None or scheduled.away_team_id is None:
            bump("unoriented")
            continue
        pace_pred = pace_by_game.get(scheduled.game_id)
        home_box = box_by_key.get((scheduled.game_id, scheduled.home_team_id))
        away_box = box_by_key.get((scheduled.game_id, scheduled.away_team_id))
        if pace_pred is None or home_box is None or away_box is None:
            bump("missing_pace_or_box")
            continue
        home_pts, away_pts = _box_points(home_box), _box_points(away_box)
        minutes_values = [m for m in (home_box.minutes, away_box.minutes) if m is not None]
        if home_pts is None or away_pts is None or not minutes_values:
            bump("missing_points_or_minutes")
            continue
        home_shoot = shooting_rates(
            scheduled.game_id,
            scheduled.game_date,
            season,
            scheduled.home_team_id,
            scheduled.away_team_id,
        )
        away_shoot = shooting_rates(
            scheduled.game_id,
            scheduled.game_date,
            season,
            scheduled.away_team_id,
            scheduled.home_team_id,
        )
        home_event = event_part(scheduled.game_id, scheduled.home_team_id)
        away_event = event_part(scheduled.game_id, scheduled.away_team_id)
        if home_shoot is None or away_shoot is None or home_event is None or away_event is None:
            bump("missing_shooting_or_event_rates")
            continue

        def build(shoot: Rates, event: SimulationsRatesTuple) -> SimulationRates:
            tov, ft_rate, ft_conv, sep, and_one, cont, live, fouls = event
            return SimulationRates.from_team_rates(
                replace(
                    shoot,
                    turnovers_per_possession=tov,
                    free_throws_per_fga=ft_rate,
                    ft_conversion=ft_conv,
                    separate_trips_per_fga=sep,
                    and_ones_per_fga=and_one,
                    continuation=cont,
                ),
                tov_live_share=live,
                fouls_drawn_per_possession=fouls,
            )

        try:
            home_rates = build(home_shoot, home_event)
            away_rates = build(away_shoot, away_event)
        except SimulationError:
            bump("incoherent_rates")
            continue
        for built_rates in (home_rates, away_rates):
            diag = deadball_diagnostics(built_rates)
            deadball_residuals.append(float(diag["residual_per_fga"]))
            if bool(diag["clipped"]):
                deadball_clipped_sides += 1
        home_rotation = rotation_by_key.get((scheduled.game_id, scheduled.home_team_id))
        away_rotation = rotation_by_key.get((scheduled.game_id, scheduled.away_team_id))
        sampled = home_rotation is not None and away_rotation is not None
        entry = CalibrationGame(
            game=GameSimulationInput(
                game_id=scheduled.game_id,
                home_team_id=scheduled.home_team_id,
                away_team_id=scheduled.away_team_id,
                home_rates=home_rates,
                away_rates=away_rates,
                pace_mean=float(pace_pred.pace_by_arm["rolling_team"]),
                pace_sd=float(pace_pred.pace_sd),
                home_rotation=home_rotation,
                away_rotation=away_rotation,
            ),
            actual_home_points=int(home_pts),
            actual_away_points=int(away_pts),
            actual_ot_periods=int(
                pace_ot_periods(float(sum(minutes_values) / len(minutes_values)))
            ),
        )
        eligible.append(entry)
        configs[scheduled.game_id] = SimulationConfig(
            rotation_mode="sampled" if sampled else "expected",
            rotation_cond_sigma=float(cond_sigma) if cond_sigma is not None else None,
        )
    indices = _stride_indices(len(eligible), max_games)
    selected = [eligible[i] for i in indices]
    info: dict[str, Any] = {
        "season": season,
        "prior_season_shooting": prior_season,
        "eligible_games": len(eligible),
        "selected_games": len(selected),
        "selection": "evenly spaced stride over date-sorted eligible games",
        "event_mode": event_mode,
        "event_source": (
            "#555 .control walk-forward channels (2019..season) incl. tov_live_share"
            if event_mode == "walk_forward"
            else "#555 frozen CHANNELS priors (labelled fallback mode)"
        ),
        "shooting_source": "#554 prior_season_box_team arm (prior-season box aggregate)",
        "pace_source": "#553 rolling_team arm with per-game pace_sd",
        "rotation_source": "#567 load_real_panel_team_games bounded stride panel",
        "sampled_rotation_games": sum(
            1 for g in selected if configs[g.game.game_id].rotation_mode == "sampled"
        ),
        "effects_source": "none joined in this CLI version; personnel deltas identically 0 on real slice",
        "deadball_residual_eligible": {
            "n_sides": len(deadball_residuals),
            "n_clipped_sides": int(deadball_clipped_sides),
            "fraction_clipped_sides": (
                deadball_clipped_sides / len(deadball_residuals) if deadball_residuals else 0.0
            ),
            "min_residual_per_fga": min(deadball_residuals) if deadball_residuals else None,
            "note": "NB1: residual = ft_rate - 2*separate_trips - and_ones per FGA (#556 rates)",
        },
        "failures": failures,
        "panel_info": {
            "n_team_games_pool_2024_25": panel_info.get("n_team_games_pool_2024_25"),
            "cond_sigma_from_train_residuals": panel_info.get("cond_sigma_from_train_residuals"),
            "sampled_team_games": len(panel_team_games),
        },
        "load_seconds": time.perf_counter() - started,
    }
    return selected, info, configs


SimulationsRatesTuple = tuple[float, float, float, float, float, float, float, float]


# --- CLI -------------------------------------------------------------------------


def _repo_root() -> Path | None:
    for parent in Path(__file__).resolve().parents:
        if (parent / "pyproject.toml").is_file() and (
            parent / "src" / "bil" / "models" / "availability_calibration.py"
        ).is_file():
            return parent
    return None


def _validate_output_dir(output_dir: Path) -> Path:
    if output_dir.exists():
        raise FileExistsError(f"refusing to overwrite evidence directory {output_dir}")
    resolved = output_dir.resolve()
    import tempfile

    temp_roots = {
        Path(tempfile.gettempdir()).resolve(),
        Path("/tmp").resolve(),
        Path("/private/tmp").resolve(),
    }
    if not any(resolved.is_relative_to(root) for root in temp_roots):
        raise ValueError("evidence output must be under a temp directory (/tmp)")
    repo = _repo_root()
    if repo is not None and resolved.is_relative_to(repo):
        raise ValueError("evidence output must be outside the repository (use /tmp)")
    return resolved


def run_cli(
    *,
    output_dir: Path,
    data_root: Path | None,
    synthetic_only: bool,
    seed: int,
    draws_per_game: int,
    max_games: int,
    panel_games: int,
    event_mode: Literal["walk_forward", "priors"],
    mc_games: int,
    mc_draw_counts: tuple[int, ...],
) -> dict[str, Any]:
    resolved = _validate_output_dir(output_dir)
    started = time.perf_counter()
    summary: dict[str, Any] = {
        "version": VERSION,
        "issue": "#568",
        "config_defaults": {
            "blowout_margin": BLOWOUT_MARGIN,
            "max_ot_periods": MAX_OT_PERIODS,
            "max_attempts_per_trip": MAX_ATTEMPTS_PER_TRIP,
            "pace_clip": [PACE_CLIP_LOW, PACE_CLIP_HIGH],
            "pace_distribution": "Normal(pace_mean, pace_sd) clipped; one shared draw per game",
            "ot_trips_rule": "max(1, round(pace_draw*5/48)) per team per OT period",
            "regulation_trips_rule": "round(pace_draw) per team",
            "control": "independent Poisson around #556 deterministic points (variance = mean); no OT",
            "seed": seed,
            "draws_per_game": draws_per_game,
        },
        "fixtures": deterministic_fixtures(),
        "synthetic_only": synthetic_only,
    }
    synthetic = synthetic_game_input()
    synth_cfg = SimulationConfig(n_draws=draws_per_game, seed=seed)
    synth_result = simulate_games(synthetic, synth_cfg)
    summary["synthetic_base"] = {
        "summary": summarize_result(synth_result).to_dict(),
        "deterministic": {
            "home": deterministic_game(synthetic).home.points,
            "away": deterministic_game(synthetic).away.points,
        },
        "poisson_control": poisson_control_summary(
            synthetic, n_draws=draws_per_game, seed=seed + 1
        ).to_dict(),
        "n_failed": synth_result.n_failed,
        "failure_counts": dict(synth_result.failure_counts),
        "runtime_seconds": synth_result.runtime_seconds,
        "runtime_seconds_per_1000_draws": synth_result.runtime_seconds
        * 1000.0
        / max(1, synth_result.n_requested),
    }
    # NB3: run the four-cell comparison at 5,000 draws (labelled) so the
    # paired effect SEs are informative relative to the effects.
    uncertainty_cfg = replace(synth_cfg, n_draws=max(draws_per_game, 5000))
    summary["uncertainty_comparison_synthetic"] = compare_uncertainty_sources(
        synthetic, uncertainty_cfg
    ).to_dict()
    summary["uncertainty_comparison_synthetic"]["draws_per_cell"] = uncertainty_cfg.n_draws
    summary["mc_sensitivity_synthetic"] = mc_sensitivity(synthetic, synth_cfg, mc_draw_counts)
    summary["deadball_diagnostics_synthetic"] = {
        "home": deadball_diagnostics(synthetic.home_rates),
        "away": deadball_diagnostics(synthetic.away_rates),
        "source": "synthetic fixture game rates (NB1)",
    }

    calibration: dict[str, Any] | None = None
    mc_real: dict[str, Any] = {}
    if not synthetic_only:
        if data_root is None:
            raise SimulationInputError("--data-root is required unless --synthetic-only is given")
        games, load_info, per_game_configs = load_real_calibration_games(
            data_root,
            max_games=max_games,
            panel_games=panel_games,
            event_mode=event_mode,
        )
        summary["real_load"] = load_info
        if games:
            # calibrate_games derives per-game seeds from config.seed; the
            # per-game rotation_mode/cond_sigma differences are applied by
            # running each game through simulate_games-compatible configs:
            # calibrate_games uses one base config, so sampled-vs-expected
            # rotation is honoured by grouping (labelled per game below).
            sampled_games = [
                g for g in games if per_game_configs[g.game.game_id].rotation_mode == "sampled"
            ]
            expected_games = [
                g for g in games if per_game_configs[g.game.game_id].rotation_mode != "sampled"
            ]
            cal_parts: list[dict[str, Any]] = []
            if sampled_games:
                cfg_s = SimulationConfig(
                    n_draws=draws_per_game,
                    seed=seed,
                    rotation_mode="sampled",
                    rotation_cond_sigma=per_game_configs[
                        sampled_games[0].game.game_id
                    ].rotation_cond_sigma,
                )
                cal_parts.append(calibrate_games(sampled_games, cfg_s))
            if expected_games:
                cfg_e = SimulationConfig(
                    n_draws=draws_per_game, seed=seed + 104729, rotation_mode="expected"
                )
                cal_parts.append(calibrate_games(expected_games, cfg_e))
            merged_rows = [row for part in cal_parts for row in part["games"]]
            merged_rows.sort(key=lambda r: r["game_id"])
            # Recompute aggregates over the merged rows via a fresh call shape:
            # reuse calibrate internals by re-deriving from stored rows.
            calibration = _reaggregate_calibration(merged_rows)
            summary["calibration"] = calibration
            for entry in games[:mc_games]:
                cell = replace(
                    per_game_configs[entry.game.game_id], n_draws=draws_per_game, seed=seed
                )
                mc_real[entry.game.game_id] = mc_sensitivity(entry.game, cell, mc_draw_counts)
            summary["mc_sensitivity_real_subset"] = mc_real
    # NB9: MCSE summary over the whole MC subset (mean/max per draw count),
    # not a single game.
    mc_subset_summary: dict[str, Any] = {}
    for count in mc_draw_counts:
        entries = [
            per_game[str(int(count))]
            for per_game in mc_real.values()
            if str(int(count)) in per_game
        ]
        if entries:
            mc_subset_summary[str(int(count))] = {
                "n_games": len(entries),
                "mean_mc_se_win_prob": float(
                    np.mean([float(e["mc_se_win_prob"]) for e in entries])
                ),
                "max_mc_se_win_prob": float(max(float(e["mc_se_win_prob"]) for e in entries)),
                "mean_mc_se_margin_mean": float(
                    np.mean([float(e["mc_se_margin_mean"]) for e in entries])
                ),
                "mean_runtime_seconds": float(
                    np.mean([float(e["runtime_seconds"]) for e in entries])
                ),
                "mc_se_win_prob": float(np.mean([float(e["mc_se_win_prob"]) for e in entries])),
            }
    if mc_subset_summary:
        summary["mc_sensitivity_real_subset_summary"] = mc_subset_summary
    mc_for_verdict = mc_subset_summary or None
    verdict, reasons = verdict_from_calibration(
        calibration or {}, mc_for_verdict, production_draws=draws_per_game
    )
    summary["verdict"] = {"verdict": verdict, "reasons": reasons}
    summary["runtime_seconds_total"] = time.perf_counter() - started
    resolved.mkdir(parents=True)
    evidence_path = resolved / "evidence.json"
    evidence_path.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    summary["evidence"] = {
        "evidence_json": str(evidence_path),
        "synthetic_only": synthetic_only,
    }
    return summary


def _reaggregate_calibration(rows: list[dict[str, Any]]) -> dict[str, Any]:
    runtime_total = float(sum(float(r["runtime_seconds"]) for r in rows))
    return {"aggregates": _aggregates_from_rows(rows, runtime_total), "games": rows}


def _parse_draw_counts(text: str) -> tuple[int, ...]:
    parts = [p.strip() for p in text.split(",") if p.strip()]
    if not parts:
        raise SimulationInputError("at least one draw count is required")
    counts = tuple(sorted({int(p) for p in parts}))
    if any(c <= 0 for c in counts):
        raise SimulationInputError("draw counts must be positive")
    return counts


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--data-root", type=Path, default=None)
    parser.add_argument("--synthetic-only", action="store_true")
    parser.add_argument("--seed", type=int, default=568)
    parser.add_argument("--draws-per-game", type=int, default=1000)
    parser.add_argument("--max-games", type=int, default=40)
    parser.add_argument("--panel-games", type=int, default=2460)
    parser.add_argument("--events", choices=("walk_forward", "priors"), default="walk_forward")
    parser.add_argument("--mc-games", type=int, default=3)
    parser.add_argument("--mc-draw-counts", type=str, default="200,1000,5000")
    args = parser.parse_args(argv)
    summary = run_cli(
        output_dir=args.output_dir,
        data_root=args.data_root,
        synthetic_only=bool(args.synthetic_only),
        seed=int(args.seed),
        draws_per_game=int(args.draws_per_game),
        max_games=int(args.max_games),
        panel_games=int(args.panel_games),
        event_mode=str(args.events),  # type: ignore[arg-type]
        mc_games=int(args.mc_games),
        mc_draw_counts=_parse_draw_counts(str(args.mc_draw_counts)),
    )
    print(json.dumps(summary["evidence"], indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
