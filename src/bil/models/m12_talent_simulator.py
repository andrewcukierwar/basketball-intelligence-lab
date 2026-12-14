"""Connect dated player talent to one score/player-event simulator (#645).

Question (roadmap J, #645): does the expected lineup shift from the roster
already embedded in team rates improve game means, and does correlated
player (talent) uncertainty improve joint distributions after the mean is
fixed?  Earlier real-data cells (#568/#569/#615) joined no player effects:
personnel deltas were identically zero on the real slice, sampled skill
collapsed bit-identically to fixed skill, and rotation uncertainty was
inert for point forecasts.  This module joins dated #641 talent, today-
expected minutes from the #644 strongest control (frozen #39 ``pure39``),
and ONE event generator.

Frozen machinery reused by import (never edited here): #568 transitions /
conversion shifts / reconciliation (``m12_simulation``), #569 paired
event-level generation + slice-local attribution + independent miss-tally
validation (``m12_player_sim``), #567 rotation sampler and deterministic
control (``m12_rotations``), #556 deterministic regulation counts
(``m12_team_counts`` / ``m12_team``), #637 panel bootstrap/Holm
(``m12_panels``, lazy in the CLI), #644 dev history / pure39 projection /
feasibility accounting (``m12_availability``, lazy in the CLI loader), and
the #641 dated rating export (context-free matched ratings; the frozen
#607 context head is inadmissible on the dev folds and is NOT used -- see
``docs/research/m12-impact-ftaware-issue-641.md``; #223 rolling offset is
NOT built and must not be assumed present).

Reference / today / draw decomposition (counted exactly once)
---------------------------------------------------------------
For each side, with reference minutes ``R`` (the dated roster implicit in
the team estimate: the #567 deterministic control renormalised to 240,
exactly the roster #568 centred on), today-expected minutes ``T``
(#644 ``pure39``, feasibility-counted, fallback ``T := R`` labelled when
infeasible), draw minutes ``D`` (a #567 sampled draw or the integerised
expected rotation), fixed effects ``f`` and sampled effects ``s`` (points
per 100 possessions, scaled by minutes/48 -- the #548/#568 convention):

* expected shift  ``E = sum_p (T_p - R_p)/48 * f_p``      (fixed talent)
* draw shift      ``W = sum_p (D_p - T_p)/48 * f_p``      (fixed talent)
* talent shift    ``U = sum_p (D_p - R_p)/48 * (s_p - f_p)`` (sampled only)

``E + W + U = sum_p (D_p - R_p)/48 * s_p`` exactly (``U = 0`` when skills
are fixed), so talent uncertainty enters once, relative to the fixed
reference, with no double counting.  Own offence minus opposing defence
is applied through #568 ``adjusted_conversions``; there is no additive
margin term anywhere.  At unchanged personnel (``D = T = R``) every term
is exactly 0.0 in both skill modes; at the expected rotation (``D = T``)
the draw shift is exactly 0 and sampled skill enters only through the
``(D - R) = (T - R)`` interaction -- labelled as such, never as a skill
main effect at neutral personnel.

Sampler centring (B1 repair, PR #658): sampled-rotation draws ``D`` come
from the #567 sampler on the panel ``TeamGameInput``, whose centre is
the reference ``R`` (its deterministic control), NOT today's ``T``
(pure39).  Hence ``mean(W) ≈ R - T`` cancels most of ``E`` in sampled
cells: the rotation sampled-minus-expected contrast confounds removal
of the expected shift with rotation noise, and the full-minus-historic
contrast additionally adds the context ladder the historic arm lacks.
Only the skill contrast (both arms sampled rotation) holds the mean
fixed.  Per-game mean ``E``/``W`` are recorded in the sealed evidence
(``panel.expected_draw_cancellation_diagnostic``); a genuine
after-mean-fixed rotation test needs T-centred draws (follow-up).

Context ladder (added separately, centred, earlier-only in the CLI):
home-court pp100, current league scoring level pp100, and recent team
shooting pp100 are separate toggleable offensive increments on top of the
#556 base (which already embeds prior-season team shooting, rolling pace
and trailing events, and no home term).  Each is shrunk and centred so
zero increment is the exact identity; formulas and constants are frozen
below before any scored run.

ONE event generator: ``simulate_talent_games`` mirrors the #569 paired
loop (its private trip/attribution helpers are imported) and adds a
separate skill-sampling stream (``SeedSequence(seed, spawn_key=(645,))``;
fixed/empty-skill runs consume nothing from it, so fixed-skill draws are
bit-identical to #569 ``simulate_player_games`` at the same seed -- this
is regression-tested, as is counter identity vs #568).  Every draw is
reconciled through #568 ``reconcile_draw`` and #569
``validate_player_draw`` (via ``attribute_events``); illegal draws are
counted by typed failure and excluded, never repaired or rescaled; an
all-failed game raises and the CLI substitutes the labelled deterministic
Poisson fallback for that game/arm (fallback counted, keys preserved).

Discipline: dev folds 2021-22 / 2022-23 only (earlier-only), every rating
and fit strictly before its origin and before 2023-07-01 (fail-closed),
paired keys and common random numbers across arms, 10,000 Mon-Sun ET week
resamples (seed 535) plus whole-game sensitivity, Holm over the declared
family.  Identity/perturbation gates and a credible compute-budget
projection must pass before any large run (enforced in the CLI).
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
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from pathlib import Path
from typing import Any, Literal

import numpy as np
from numpy.typing import NDArray

from bil.models.m12_player_sim import (
    OT_SLICES,
    REGULATION_SLICES,
    SIDE_AWAY,
    SIDE_HOME,
    GameAttributionInputs,
    PlayerGameDraw,
    PlayerShares,
    PlayerSimConfig,
    PlayerSimError,
    SimEvent,
    _child_seed,
    _derive_probs,
    _play_trip_events,
    _rotation_lineups_pair,
    _sample_ot_slice,
    attribute_events,
    counters_from_events,
    simulate_player_games,
    synthetic_attribution,
    validate_player_draw,
)
from bil.models.m12_rotations import (
    RotationDraw,
    RotationError,
    SamplerConfig,
    TeamGameInput,
    sample_rotations,
)
from bil.models.m12_simulation import (
    MAX_ATTEMPTS_PER_TRIP,
    MAX_OT_PERIODS,
    OT_MINUTES_EACH,
    REGULATION_MINUTES,
    GameDraw,
    GameSimulationInput,
    NonterminatingSequenceError,
    NumpyUniforms,
    PlayerEffect,
    SimulationError,
    SimulationRates,
    UniformSource,
    adjusted_conversions,
    deterministic_game,
    expected_rotation_minutes,
    personnel_deltas,
    reconcile_draw,
    synthetic_game_input,
)
from bil.models.m12_team_counts import Rates, RegulationGame, regulation_game

VERSION = "m12-talent-simulator-issue-645-v1"
EVIDENCE_LABEL = "retrospective_replay_development_pilot"
DEV_FOLDS: tuple[int, ...] = (2021, 2022)
DEV_CUTOFF = date(2023, 7, 1)
TEAM_MINUTES = 240.0
REGULATION_SLICES_INT = 48
BOOTSTRAP_DRAWS = 10_000
BOOTSTRAP_SEED = 535
TALENT_SEED = 645
MIN_COVERAGE = 0.95
MIN_WEEKS = 20
SAFETY_MAX_REL_HARM = 0.02  # declared; pilot safety slices are diagnostic
# Frozen-sigma Gaussian for mean-only arms (ten-arm sigma of #570/#615:
# RMS of the 12 frozen #536 head sigmas = 13.595). Labelled frozen, not refit.
FROZEN_SIGMA_MARGIN = 13.595
GAUSS_Z: dict[float, float] = {
    0.5: 0.6744897501960817,
    0.8: 1.2815515655446004,
    0.95: 1.959963984540054,
}
COVERAGE_LEVELS: tuple[float, ...] = (0.5, 0.8, 0.95)
# Predeclared joint energy score (distribution research): for regulation-
# scaled (home, away) draws X and realised regulation-scaled (y_h, y_a),
# ES = E||X - y||_2 - 0.5 * E||X - X'||_2 with X' an independent copy,
# computed exactly over all draw pairs and averaged over games.
ENERGY_SCORE_DEFINITION = (
    "joint energy score on regulation-scaled (home,away) points: "
    "E||X-y|| - 0.5*E||X-X'|| over all draw pairs, per game then averaged"
)
# Context-increment shrinkage/clips (frozen before any scored run).
HOME_SHRINK_GAMES = 100.0
LEAGUE_SHRINK_GAMES = 50.0
RECENT_TEAM_GAMES = 10
RECENT_FGA_SHRINK = 500.0
HOME_CLIP_PP100 = 20.0
RECENT_CLIP_PP100 = 15.0
LEAGUE_CLIP_PP100 = 20.0
# Compute-budget gates (stop rule): a run whose projected sim time exceeds
# its cap is refused before loading/scoring. Full dev projection at the
# measured throughput is expected to refuse; that refusal is the result.
PILOT_BUDGET_SECONDS = 1200.0
FULL_BUDGET_SECONDS = 3600.0
# Worst-case (p=0.5) win-probability MCSE bar, inherited from #568's
# production labelling rule (MCSE <= 0.02 at 1,000 draws). A time-only
# gate is incomplete: a full/pilot run at very few draws can project
# under the time cap while Monte Carlo error swamps the estimand
# (sqrt(0.25/100)=0.05 at 100 draws). Refuse draws < 625 in both modes.
MAX_WIN_MCSE = 0.02
MIN_DRAWS_PER_GAME = 625  # ceil(0.25 / 0.02**2)
FULL_GAMES_PER_FOLD_CAP = 1230  # one complete dev season per fold
SkillMode = Literal["fixed", "sampled"]
RotationMode = Literal["expected", "sampled"]
FloatArr = NDArray[np.float64]


class TalentSimError(ValueError):
    """Base for all #645 talent-simulator errors."""


class TalentInputError(TalentSimError):
    """Contradictory or out-of-range talent-simulator inputs."""


class TalentClockError(TalentSimError):
    """A dated rating/fit/origin violates the strictly-earlier clock."""


class TalentGateError(TalentSimError):
    """Identity/conservation gate or compute-budget gate failed (stop rule)."""


# --- clocks (fail-closed) -------------------------------------------------------


def validate_dev_origin(origin: date, season: int) -> None:
    """Dev-fold clock gate mirroring #637/#644: fold season, pre-cutoff."""
    if season not in DEV_FOLDS:
        raise TalentClockError(f"season {season} is not a dev fold {DEV_FOLDS}")
    if origin >= DEV_CUTOFF:
        raise TalentClockError(f"origin {origin} is on/after the dev cutoff {DEV_CUTOFF}")


def validate_rating_clock(
    *, rating_origin: date, residual_fit_through: date, game_origin: date, season: int
) -> None:
    """A used rating must be past-only: fit < rating origin <= game origin."""
    validate_dev_origin(game_origin, season)
    if residual_fit_through >= rating_origin:
        raise TalentClockError(
            f"residual_fit_through {residual_fit_through} is not strictly before "
            f"rating origin {rating_origin}"
        )
    if rating_origin > game_origin:
        raise TalentClockError(f"rating origin {rating_origin} is after game origin {game_origin}")
    if residual_fit_through >= game_origin:
        raise TalentClockError(
            f"residual_fit_through {residual_fit_through} is not before game origin {game_origin}"
        )


def _check_minutes_sum(name: str, minutes: Mapping[int, float]) -> dict[int, float]:
    out: dict[int, float] = {}
    for pid, value in minutes.items():
        v = float(value)
        if not math.isfinite(v) or v < 0.0:
            raise TalentInputError(f"{name}[{pid}] must be finite and nonnegative, got {v!r}")
        out[int(pid)] = v
    total = math.fsum(out.values())
    if abs(total - TEAM_MINUTES) > 1e-6:
        raise TalentInputError(f"{name} must sum to 240 regulation minutes, got {total!r}")
    return out


# --- decomposition (counted once) ------------------------------------------------


@dataclass(frozen=True)
class SideDecomposition:
    """Expected/draw/talent pp100 shifts for one side (see module docstring)."""

    expected_off: float
    expected_def: float
    draw_off: float
    draw_def: float
    talent_off: float
    talent_def: float

    @property
    def total_off(self) -> float:
        return math.fsum((self.expected_off, self.draw_off, self.talent_off))

    @property
    def total_def(self) -> float:
        return math.fsum((self.expected_def, self.draw_def, self.talent_def))

    def to_dict(self) -> dict[str, float]:
        return {
            "expected_off_pp100": self.expected_off,
            "expected_def_pp100": self.expected_def,
            "draw_off_pp100": self.draw_off,
            "draw_def_pp100": self.draw_def,
            "talent_off_pp100": self.talent_off,
            "talent_def_pp100": self.talent_def,
            "total_off_pp100": self.total_off,
            "total_def_pp100": self.total_def,
        }


def decompose_side(
    fixed: Mapping[int, PlayerEffect],
    sampled: Mapping[int, PlayerEffect] | None,
    reference: Mapping[int, float],
    today: Mapping[int, float],
    draw: Mapping[int, float],
) -> SideDecomposition:
    """Exact expected/draw/talent decomposition for one side (module docstring).

    Players without a fixed effect contribute 0 (declared fallback-0);
    a sampled effect missing for a player with a fixed effect contributes
    no talent term for that player.
    """
    ref = _check_minutes_sum("reference minutes", reference)
    tod = _check_minutes_sum("today minutes", today)
    drw = _check_minutes_sum("draw minutes", draw)
    players = sorted(set(ref) | set(tod) | set(drw))
    exp_off: list[float] = []
    exp_def: list[float] = []
    draw_off: list[float] = []
    draw_def: list[float] = []
    tal_off: list[float] = []
    tal_def: list[float] = []
    for pid in players:
        effect = fixed.get(pid)
        if effect is None:
            continue
        w_exp = (tod.get(pid, 0.0) - ref.get(pid, 0.0)) / REGULATION_MINUTES
        w_draw = (drw.get(pid, 0.0) - tod.get(pid, 0.0)) / REGULATION_MINUTES
        exp_off.append(w_exp * effect.off_per100)
        exp_def.append(w_exp * effect.def_per100)
        draw_off.append(w_draw * effect.off_per100)
        draw_def.append(w_draw * effect.def_per100)
        if sampled is not None:
            s_effect = sampled.get(pid)
            if s_effect is not None:
                w_tal = (drw.get(pid, 0.0) - ref.get(pid, 0.0)) / REGULATION_MINUTES
                tal_off.append(w_tal * (s_effect.off_per100 - effect.off_per100))
                tal_def.append(w_tal * (s_effect.def_per100 - effect.def_per100))
    return SideDecomposition(
        expected_off=math.fsum(exp_off),
        expected_def=math.fsum(exp_def),
        draw_off=math.fsum(draw_off),
        draw_def=math.fsum(draw_def),
        talent_off=math.fsum(tal_off),
        talent_def=math.fsum(tal_def),
    )


def sample_talent_effects(
    effects: Mapping[int, PlayerEffect], rng: np.random.Generator, skill_mode: SkillMode
) -> dict[int, PlayerEffect]:
    """Per-draw sampled effects; fixed/empty consumes nothing (NB3 pairing)."""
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


def _skill_rng(seed: int) -> np.random.Generator:
    """Separate skill stream; main/attribution/OT streams match #569 exactly."""
    return np.random.default_rng(np.random.SeedSequence(int(seed), spawn_key=(645,)))


# --- minutes helpers -------------------------------------------------------------


def integerise_minutes(minutes: Mapping[int, float]) -> dict[int, int]:
    """Largest-remainder integer minutes summing to exactly 240 (deterministic)."""
    total = math.fsum(float(v) for v in minutes.values())
    if abs(total - TEAM_MINUTES) > 1e-6 or any(float(v) < 0 for v in minutes.values()):
        raise TalentInputError("integerise_minutes requires nonnegative minutes summing to 240")
    floors: dict[int, int] = {pid: int(math.floor(float(v))) for pid, v in minutes.items()}
    remainder = int(round(TEAM_MINUTES)) - sum(floors.values())
    order = sorted(
        minutes,
        key=lambda pid: (-(float(minutes[pid]) - math.floor(float(minutes[pid]))), pid),
    )
    for pid in order[:remainder]:
        floors[pid] += 1
    if sum(floors.values()) != 240:  # pragma: no cover - guarded above
        raise TalentInputError("integerised minutes do not sum to 240")
    return floors


def expected_rotation_draw(minutes: Mapping[int, float]) -> RotationDraw:
    """Deterministic 48-slice rotation realising integerised ``minutes``.

    Greedy balanced assignment (largest remaining first, five per slice);
    slice counts match the integerised minutes exactly.  Raises when any
    player exceeds 48 (no feasible 48-slice realisation) -- callers fall
    back to the reference draw and count it, never repair silently.
    """
    ints = integerise_minutes(minutes)
    if any(v > REGULATION_SLICES_INT for v in ints.values()):
        raise TalentInputError("expected minutes exceed 48 for a player; no slice realisation")
    active = frozenset(pid for pid, v in ints.items() if v > 0)
    if len(active) < 5:
        raise TalentInputError("expected rotation has fewer than five active players")
    remaining = dict(ints)
    lineups: list[frozenset[int]] = []
    for _ in range(REGULATION_SLICES_INT):
        picked = sorted(
            (pid for pid, v in remaining.items() if v > 0),
            key=lambda pid: (-remaining[pid], pid),
        )[:5]
        if len(picked) < 5:  # pragma: no cover - guarded by feasibility below
            raise TalentInputError("expected minutes cannot fill five per slice")
        for pid in picked:
            remaining[pid] -= 1
        lineups.append(frozenset(picked))
    if any(v != 0 for v in remaining.values()):  # pragma: no cover - greedy exactness
        raise TalentInputError("slice assignment did not realise integerised minutes")
    reg = {pid: float(v) for pid, v in sorted(ints.items())}
    starters = frozenset(pid for pid, _ in sorted(ints.items(), key=lambda kv: (-kv[1], kv[0]))[:5])
    return RotationDraw(
        minutes=dict(reg),
        regulation_minutes=dict(reg),
        normalized_minutes=dict(reg),
        active=active,
        starters=starters,
        ot_periods=0,
        lineups=tuple(lineups),
    )


# --- config / inputs / one generator --------------------------------------------


@dataclass(frozen=True)
class TalentSimConfig:
    n_draws: int = 1000
    seed: int = TALENT_SEED
    skill_mode: SkillMode = "fixed"
    rotation_mode: RotationMode = "sampled"
    max_ot_periods: int = MAX_OT_PERIODS
    max_attempts_per_trip: int = MAX_ATTEMPTS_PER_TRIP
    rotation_cond_sigma: float | None = None
    home_pp100: float = 0.0
    league_pp100: float = 0.0
    recent_home_pp100: float = 0.0
    recent_away_pp100: float = 0.0

    def __post_init__(self) -> None:
        if isinstance(self.n_draws, bool) or not isinstance(self.n_draws, int) or self.n_draws <= 0:
            raise TalentInputError("n_draws must be a positive int")
        if isinstance(self.seed, bool) or not isinstance(self.seed, int) or self.seed < 0:
            raise TalentInputError("seed must be a nonnegative int")
        if self.skill_mode not in ("fixed", "sampled"):
            raise TalentInputError("skill_mode must be 'fixed' or 'sampled'")
        if self.rotation_mode not in ("expected", "sampled"):
            raise TalentInputError("rotation_mode must be 'expected' or 'sampled'")
        if (
            isinstance(self.max_ot_periods, bool)
            or not isinstance(self.max_ot_periods, int)
            or self.max_ot_periods < 0
        ):
            raise TalentInputError("max_ot_periods must be a nonnegative int")
        if (
            isinstance(self.max_attempts_per_trip, bool)
            or not isinstance(self.max_attempts_per_trip, int)
            or self.max_attempts_per_trip < 1
        ):
            raise TalentInputError("max_attempts_per_trip must be a positive int")
        if self.rotation_cond_sigma is not None and (
            not math.isfinite(float(self.rotation_cond_sigma)) or self.rotation_cond_sigma < 0
        ):
            raise TalentInputError("rotation_cond_sigma must be finite and nonnegative")
        for name in ("home_pp100", "league_pp100", "recent_home_pp100", "recent_away_pp100"):
            if not math.isfinite(float(getattr(self, name))):
                raise TalentInputError(f"{name} must be finite")

    @property
    def context_home_off_pp100(self) -> float:
        return math.fsum((self.home_pp100, self.league_pp100, self.recent_home_pp100))

    @property
    def context_away_off_pp100(self) -> float:
        return math.fsum((self.league_pp100, self.recent_away_pp100))


@dataclass(frozen=True)
class TalentGameInput:
    """One oriented game plus reference/today minutes (see module docstring)."""

    game: GameSimulationInput
    reference_home: Mapping[int, float]
    reference_away: Mapping[int, float]
    today_home: Mapping[int, float]
    today_away: Mapping[int, float]
    origin: date | None = None
    season: int | None = None
    neutral_site: bool = False

    def __post_init__(self) -> None:
        _check_minutes_sum("reference_home", self.reference_home)
        _check_minutes_sum("reference_away", self.reference_away)
        _check_minutes_sum("today_home", self.today_home)
        _check_minutes_sum("today_away", self.today_away)
        if (self.origin is None) != (self.season is None):
            raise TalentInputError("origin and season must be supplied together (or neither)")
        if self.origin is not None and self.season is not None:
            validate_dev_origin(self.origin, self.season)


@dataclass(frozen=True)
class TalentDraw:
    """One reconciled player-attributed draw plus its exact decomposition."""

    player_draw: PlayerGameDraw
    home: SideDecomposition
    away: SideDecomposition
    context_home_off_pp100: float
    context_away_off_pp100: float

    @property
    def home_points(self) -> int:
        return self.player_draw.home_points

    @property
    def away_points(self) -> int:
        return self.player_draw.away_points

    @property
    def margin(self) -> int:
        return self.player_draw.home_points - self.player_draw.away_points

    @property
    def total(self) -> int:
        return self.player_draw.home_points + self.player_draw.away_points

    @property
    def ot_periods(self) -> int:
        return self.player_draw.ot_periods

    @property
    def home_off_total(self) -> float:
        return self.home.total_off + self.context_home_off_pp100

    @property
    def away_off_total(self) -> float:
        return self.away.total_off + self.context_away_off_pp100

    def validate(self) -> None:
        validate_player_draw(self.player_draw)
        # Decomposition totals are derived from the stored components by
        # construction (total_off/total_def properties), so there is no
        # independent stored total to re-check; assert finiteness only.
        if not math.isfinite(self.home_off_total) or not math.isfinite(self.away_off_total):
            raise TalentSimError("non-finite talent delta totals")

    def to_dict(self) -> dict[str, Any]:
        return {
            "home_points": self.home_points,
            "away_points": self.away_points,
            "margin": self.margin,
            "total": self.total,
            "ot_periods": self.ot_periods,
            "pace_draw": self.player_draw.pace_draw,
            "home_decomposition": self.home.to_dict(),
            "away_decomposition": self.away.to_dict(),
            "context_home_off_pp100": self.context_home_off_pp100,
            "context_away_off_pp100": self.context_away_off_pp100,
            "home_off_total_pp100": self.home_off_total,
            "away_off_total_pp100": self.away_off_total,
        }


@dataclass(frozen=True)
class TalentGameResult:
    game_id: str
    draws: tuple[TalentDraw, ...]
    n_requested: int
    n_failed: int
    failure_counts: tuple[tuple[str, int], ...]
    flag_counts: tuple[tuple[str, int], ...]
    seed: int
    skill_mode: str
    rotation_mode: str
    rotation_fallback_expected: int
    runtime_seconds: float

    @property
    def n_succeeded(self) -> int:
        return len(self.draws)

    def arrays_regulation(self) -> tuple[FloatArr, FloatArr]:
        """Regulation-scaled (home, away) draws: 48/(48+5*OT) per draw."""
        home = np.empty(len(self.draws), dtype=np.float64)
        away = np.empty(len(self.draws), dtype=np.float64)
        for i, draw in enumerate(self.draws):
            scale = REGULATION_MINUTES / (REGULATION_MINUTES + OT_MINUTES_EACH * draw.ot_periods)
            home[i] = draw.home_points * scale
            away[i] = draw.away_points * scale
        return home, away


def simulate_talent_games(
    talent: TalentGameInput,
    attrib: GameAttributionInputs,
    config: TalentSimConfig | None = None,
    *,
    rotation_override: tuple[RotationDraw, RotationDraw] | None = None,
) -> TalentGameResult:
    """ONE event generator: #569 paired events/attribution + exact decomposition.

    Streams (frozen; CRN-paired across arms at the same seed in the #568
    NB3 sense -- rotation draws pre-sampled identically, sequential main
    stream identical until outcomes diverge): rotation
    samplers ``_child_seed(seed, 0/1)``, pace+trips ``_child_seed(seed, 2)``
    (#568 main stream), attribution ``_child_seed(seed, 3)``, OT-extension
    ``_child_seed(seed, 4)`` -- identical to #569, hence fixed-skill draws
    are bit-identical to ``simulate_player_games`` when reference minutes
    equal the #568 expected rotation and context increments are zero.
    Sampled-skill normals use the separate skill stream only.

    ``rotation_mode="expected"`` uses the integerised today rotation for
    every draw (labelled rounding; decomposition uses its realised
    integer minutes).  A sampled-mode sampler failure falls back to that
    same expected draw for every draw and is counted in
    ``rotation_fallback_expected`` -- never repaired silently.  Illegal
    draws are counted by typed failure and excluded; all-failed raises.
    """
    cfg = config or TalentSimConfig()
    game = talent.game
    started = time.perf_counter()
    home_probs = _derive_probs(game.home_rates)
    away_probs = _derive_probs(game.away_rates)
    probs = (home_probs, away_probs)
    trip_cfg = PlayerSimConfig(
        n_draws=cfg.n_draws,
        seed=cfg.seed,
        max_ot_periods=cfg.max_ot_periods,
        max_attempts_per_trip=cfg.max_attempts_per_trip,
        rotation_cond_sigma=cfg.rotation_cond_sigma,
    )
    pools = attrib.pools()
    rotation_fallback_expected = 0
    home_rot_draws: tuple[RotationDraw, ...] = ()
    away_rot_draws: tuple[RotationDraw, ...] = ()
    if rotation_override is not None:
        home_rot_draws = (rotation_override[0],)
        away_rot_draws = (rotation_override[1],)
    elif cfg.rotation_mode == "expected":
        home_rot_draws = (expected_rotation_draw(talent.today_home),)
        away_rot_draws = (expected_rotation_draw(talent.today_away),)
        # Expected lineups must be attributable (shares present).
        for side, rot in ((SIDE_HOME, home_rot_draws[0]), (SIDE_AWAY, away_rot_draws[0])):
            missing = sorted(set(rot.active) - set(pools[side]))
            if missing:
                raise TalentInputError(
                    f"side {side}: expected-rotation players without shares: {missing}"
                )
    else:
        if game.home_rotation is None or game.away_rotation is None:
            raise TalentInputError(
                "sampled rotation mode requires home/away TeamGameInput rotations"
            )
        for side, team_game in ((SIDE_HOME, game.home_rotation), (SIDE_AWAY, game.away_rotation)):
            roster = team_game.player_ids()
            # Attribution pool must cover the sampler roster; extra pool
            # players (e.g. pure39-only players outside the #567 panel
            # pool) simply never appear in sampled draws (zero minutes)
            # and enter only the expected shift -- labelled, not hidden.
            if not set(roster) <= set(pools[side]):
                raise TalentInputError(
                    f"side {side} attribution pool {sorted(pools[side])} "
                    f"does not cover rotation roster {sorted(roster)}"
                )
        try:
            home_res = sample_rotations(
                game.home_rotation,
                SamplerConfig(
                    n_draws=cfg.n_draws,
                    seed=_child_seed(cfg.seed, 0),
                    cond_sigma=cfg.rotation_cond_sigma,
                    fixed_ot_periods=0,
                    store_lineups=True,
                ),
            )
            away_res = sample_rotations(
                game.away_rotation,
                SamplerConfig(
                    n_draws=cfg.n_draws,
                    seed=_child_seed(cfg.seed, 1),
                    cond_sigma=cfg.rotation_cond_sigma,
                    fixed_ot_periods=0,
                    store_lineups=True,
                ),
            )
            if not home_res.draws or not away_res.draws:
                raise TalentInputError("rotation sampler produced no succeeded draws")
            home_rot_draws = home_res.draws
            away_rot_draws = away_res.draws
        except (RotationError, SimulationError, TalentSimError):
            # Preserved fallback: expected (today) rotation for every draw.
            home_rot_draws = (expected_rotation_draw(talent.today_home),)
            away_rot_draws = (expected_rotation_draw(talent.today_away),)
            rotation_fallback_expected = cfg.n_draws
    main_rng = np.random.default_rng(_child_seed(cfg.seed, 2))
    attrib_rng = np.random.default_rng(_child_seed(cfg.seed, 3))
    ot_rng = np.random.default_rng(_child_seed(cfg.seed, 4))
    skill_rng = _skill_rng(cfg.seed)
    main_uniforms = NumpyUniforms(main_rng)
    attrib_uniforms = NumpyUniforms(attrib_rng)
    ot_uniforms = NumpyUniforms(ot_rng)
    uniforms_main: UniformSource = main_uniforms
    draws: list[TalentDraw] = []
    failures: Counter[str] = Counter()
    flag_counts: Counter[str] = Counter()
    first_error: Exception | None = None
    for draw_index in range(cfg.n_draws):
        try:
            home_rot = home_rot_draws[draw_index % len(home_rot_draws)]
            away_rot = away_rot_draws[draw_index % len(away_rot_draws)]
            lineups = _rotation_lineups_pair(home_rot, away_rot)
            pace_draw = float(
                np.clip(main_rng.normal(game.pace_mean, game.pace_sd_used), 60.0, 140.0)
            )
            sampled_home = sample_talent_effects(game.home_effects, skill_rng, cfg.skill_mode)
            sampled_away = sample_talent_effects(game.away_effects, skill_rng, cfg.skill_mode)
            sampled_for_decomp_home: dict[int, PlayerEffect] | None = (
                sampled_home if cfg.skill_mode == "sampled" else None
            )
            sampled_for_decomp_away: dict[int, PlayerEffect] | None = (
                sampled_away if cfg.skill_mode == "sampled" else None
            )
            decomp_home = decompose_side(
                game.home_effects,
                sampled_for_decomp_home,
                talent.reference_home,
                talent.today_home,
                dict(home_rot.regulation_minutes),
            )
            decomp_away = decompose_side(
                game.away_effects,
                sampled_for_decomp_away,
                talent.reference_away,
                talent.today_away,
                dict(away_rot.regulation_minutes),
            )
            home_off_total = decomp_home.total_off + cfg.context_home_off_pp100
            home_def_total = decomp_home.total_def
            away_off_total = decomp_away.total_off + cfg.context_away_off_pp100
            away_def_total = decomp_away.total_def
            home_adj = adjusted_conversions(game.home_rates, home_off_total, away_def_total)
            away_adj = adjusted_conversions(game.away_rates, away_off_total, home_def_total)
            convs = (
                (home_adj.conv_two, home_adj.conv_three),
                (away_adj.conv_two, away_adj.conv_three),
            )
            n_reg = max(1, round(pace_draw))
            n_ot_each = max(1, round(pace_draw * OT_MINUTES_EACH / REGULATION_MINUTES))
            events: list[SimEvent] = []
            seq_counter = [0]
            trip_counter = [0]
            team = 0 if uniforms_main.random() < 0.5 else 1
            first_team = team
            trip_ordinals = [0, 0]
            span_start_ordinal = [0]
            ot_periods = 0

            def play_period(trips_per_team: int, *, base_slice: int, span_slices: int) -> None:
                nonlocal team
                for _ in range(2 * trips_per_team):
                    span_ordinal = trip_ordinals[team] - span_start_ordinal[0]
                    slice_index = base_slice + min(
                        span_slices - 1, int(span_ordinal * span_slices / trips_per_team)
                    )
                    _play_trip_events(
                        events,
                        side=team,
                        slice_index=slice_index,
                        trip_id=trip_counter[0],
                        probs=probs[team],
                        conv_two=convs[team][0],
                        conv_three=convs[team][1],
                        uniforms=uniforms_main,
                        config=trip_cfg,
                        seq_counter=seq_counter,
                    )
                    trip_counter[0] += 1
                    trip_ordinals[team] += 1
                    team = 1 - team

            play_period(n_reg, base_slice=0, span_slices=REGULATION_SLICES)
            home_c = counters_from_events(events, SIDE_HOME)
            away_c = counters_from_events(events, SIDE_AWAY)
            while home_c.points == away_c.points:
                ot_periods += 1
                if ot_periods > cfg.max_ot_periods:
                    raise NonterminatingSequenceError(
                        f"regulation tied and {cfg.max_ot_periods} OT periods exhausted"
                    )
                span_start_ordinal[0] = trip_ordinals[0]
                needed = REGULATION_SLICES + OT_SLICES * ot_periods
                while len(lineups) < needed:
                    extended: list[frozenset[int]] = []
                    for side, rot in ((SIDE_HOME, home_rot), (SIDE_AWAY, away_rot)):
                        supplied = (
                            rot.lineups[len(lineups)] if len(lineups) < len(rot.lineups) else None
                        )
                        if supplied is not None:
                            extended.append(supplied)
                        else:
                            active_sorted = sorted(rot.active)
                            weights = {
                                pid: float(rot.regulation_minutes.get(pid, 0.0))
                                for pid in active_sorted
                            }
                            extended.append(_sample_ot_slice(active_sorted, weights, ot_uniforms))
                    lineups.append((extended[0], extended[1]))
                play_period(
                    n_ot_each,
                    base_slice=REGULATION_SLICES + OT_SLICES * (ot_periods - 1),
                    span_slices=OT_SLICES,
                )
                home_c = counters_from_events(events, SIDE_HOME)
                away_c = counters_from_events(events, SIDE_AWAY)
            counters = (
                counters_from_events(events, SIDE_HOME),
                counters_from_events(events, SIDE_AWAY),
            )
            attempts_per_trip: Counter[int] = Counter()
            for ev in events:
                if ev.kind == "shot":
                    attempts_per_trip[ev.trip_id] += 1
            game_draw = GameDraw(
                home_points=counters[0].points,
                away_points=counters[1].points,
                ot_periods=ot_periods,
                pace_draw=pace_draw,
                possessions_regulation_per_team=n_reg,
                possessions_ot_per_team_per_period=n_ot_each,
                first_possession_team=first_team,
                home=counters[0],
                away=counters[1],
                home_off_delta=home_off_total,
                home_def_delta=home_def_total,
                away_off_delta=away_off_total,
                away_def_delta=away_def_total,
                max_attempts_in_trip=max(attempts_per_trip.values(), default=0),
            )
            reconcile_draw(
                game_draw,
                max_ot_periods=cfg.max_ot_periods,
                max_attempts_per_trip=cfg.max_attempts_per_trip,
            )
            player_draw = attribute_events(
                events,
                lineups,
                attrib=attrib,
                uniforms=attrib_uniforms,
                game_id=game.game_id,
                draw_index=draw_index,
                ot_periods=ot_periods,
                pace_draw=pace_draw,
            )
            for flag in player_draw.flags:
                flag_counts[flag] += 1
            talent_draw = TalentDraw(
                player_draw=player_draw,
                home=decomp_home,
                away=decomp_away,
                context_home_off_pp100=cfg.context_home_off_pp100,
                context_away_off_pp100=cfg.context_away_off_pp100,
            )
            talent_draw.validate()
            draws.append(talent_draw)
        except (SimulationError, TalentSimError, PlayerSimError) as exc:
            # Only typed illegal-draw failures are counted (#568/#569
            # pattern); any other exception is a bug and propagates.
            if first_error is None:
                first_error = exc
            failures[type(exc).__name__] += 1
    if not draws:
        raise TalentSimError(
            f"all {cfg.n_draws} talent draws failed for game {game.game_id}: "
            f"{sorted(failures.items())}"
        ) from first_error
    return TalentGameResult(
        game_id=game.game_id,
        draws=tuple(draws),
        n_requested=cfg.n_draws,
        n_failed=cfg.n_draws - len(draws),
        failure_counts=tuple(sorted(failures.items())),
        flag_counts=tuple(sorted(flag_counts.items())),
        seed=cfg.seed,
        skill_mode=cfg.skill_mode,
        rotation_mode=cfg.rotation_mode,
        rotation_fallback_expected=int(rotation_fallback_expected),
        runtime_seconds=time.perf_counter() - started,
    )


def first_possession_team_note() -> str:
    """Documentation anchor: jump-ball uniform consumption mirrors #569."""
    return "jump ball consumed from main uniform stream before trips (as #569)"


# --- deterministic (analytic) ladder ---------------------------------------------


def shifted_rates(
    sim_rates: SimulationRates, own_off_delta: float, opponent_def_delta: float
) -> Rates:
    """#556 rates with conversions shifted by centred pp100 deltas (exact at 0)."""
    if own_off_delta == 0.0 and opponent_def_delta == 0.0:
        return sim_rates.rates
    adj = adjusted_conversions(sim_rates, own_off_delta, opponent_def_delta)
    r = sim_rates.rates
    return replace(
        r,
        made_two_per_fga=adj.conv_two * (1.0 - r.three_share),
        made_three_per_fga=adj.conv_three * r.three_share,
    )


def deterministic_talent_points(
    talent: TalentGameInput,
    *,
    home_pp100: float = 0.0,
    league_pp100: float = 0.0,
    recent_home_pp100: float = 0.0,
    recent_away_pp100: float = 0.0,
    use_expected_personnel: bool = True,
    pace: float | None = None,
) -> RegulationGame:
    """Analytic #556 game at mean pace with separately toggled increments.

    Personnel (when enabled) is the expected shift only (``D = T``), which
    is exactly the fixed-talent expected decomposition term.
    """
    game = talent.game
    pace_used = float(game.pace_mean if pace is None else pace)
    if use_expected_personnel:
        decomp_home = decompose_side(
            game.home_effects, None, talent.reference_home, talent.today_home, talent.today_home
        )
        decomp_away = decompose_side(
            game.away_effects, None, talent.reference_away, talent.today_away, talent.today_away
        )
        home_off, home_def = decomp_home.total_off, decomp_home.total_def
        away_off, away_def = decomp_away.total_off, decomp_away.total_def
    else:
        home_off = home_def = away_off = away_def = 0.0
    home_off_total = home_off + float(home_pp100) + float(league_pp100) + float(recent_home_pp100)
    away_off_total = away_off + float(league_pp100) + float(recent_away_pp100)
    return regulation_game(
        pace_used,
        shifted_rates(game.home_rates, home_off_total, away_def),
        shifted_rates(game.away_rates, away_off_total, home_def),
    )


def synthetic_talent_game(*, today_equals_reference: bool = True) -> TalentGameInput:
    """#568 synthetic game with reference = #568 expected rotation, today = same."""
    game = synthetic_game_input()
    assert game.home_rotation is not None and game.away_rotation is not None
    ref_home = expected_rotation_minutes(game.home_rotation)
    ref_away = expected_rotation_minutes(game.away_rotation)
    return TalentGameInput(
        game=game,
        reference_home=dict(ref_home),
        reference_away=dict(ref_away),
        today_home=dict(ref_home),
        today_away=dict(ref_away),
    )


# --- scoring ----------------------------------------------------------------------


def regulation_scale(ot_periods: int) -> float:
    return REGULATION_MINUTES / (REGULATION_MINUTES + OT_MINUTES_EACH * int(ot_periods))


def energy_score(
    draws_home: FloatArr, draws_away: FloatArr, actual_home: float, actual_away: float
) -> float:
    """Predeclared joint energy score (see ``ENERGY_SCORE_DEFINITION``)."""
    x = np.column_stack(
        [np.asarray(draws_home, dtype=np.float64), np.asarray(draws_away, dtype=np.float64)]
    )
    if len(x) == 0:
        raise TalentInputError("energy score needs at least one draw")
    y = np.array([float(actual_home), float(actual_away)], dtype=np.float64)
    term1 = float(np.mean(np.sqrt(np.sum((x - y) ** 2, axis=1))))
    # Exact pairwise E||X-X'|| in chunks (n=1000 -> 1e6 pairs, trivial).
    total = 0.0
    chunk = 256
    for start in range(0, len(x), chunk):
        block = x[start : start + chunk]
        diffs = block[:, None, :] - x[None, :, :]
        total += float(np.sum(np.sqrt(np.sum(diffs**2, axis=2))))
    term2 = 0.5 * total / (len(x) * len(x))
    return term1 - term2


def _phi(z: float) -> float:
    return 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))


def gaussian_win_prob(margin_mean: float, sigma: float = FROZEN_SIGMA_MARGIN) -> float:
    return min(1.0 - 1e-12, max(1e-12, _phi(float(margin_mean) / float(sigma))))


def poisson_draws(
    home_mean: float, away_mean: float, n_draws: int, seed: int
) -> tuple[FloatArr, FloatArr]:
    rng = np.random.default_rng(int(seed))
    home = rng.poisson(max(0.0, float(home_mean)), size=int(n_draws)).astype(np.float64)
    away = rng.poisson(max(0.0, float(away_mean)), size=int(n_draws)).astype(np.float64)
    return home, away


@dataclass
class ScoredTalentGame:
    game_id: str
    season: int
    day: date
    actual_home_reg: float
    actual_away_reg: float
    mean_preds: dict[str, tuple[float, float]]
    win_probs: dict[str, float]
    draws: dict[str, tuple[FloatArr, FloatArr]] = field(default_factory=dict)

    @property
    def actual_margin(self) -> float:
        return self.actual_home_reg - self.actual_away_reg

    @property
    def actual_total(self) -> float:
        return self.actual_home_reg + self.actual_away_reg

    @property
    def week_monday_ord(self) -> int:
        return self.day.toordinal() - self.day.weekday()


def _logloss(prob: float, outcome: bool) -> float:
    p = min(max(float(prob), 1e-6), 1.0 - 1e-6)
    return -(math.log(p) if outcome else math.log(1.0 - p))


def per_game_losses(row: ScoredTalentGame, arm: str) -> dict[str, float] | None:
    """Per-game margin/total/energy/logloss losses for one arm (or None)."""
    if arm not in row.mean_preds:
        return None
    home_pred, away_pred = row.mean_preds[arm]
    margin_pred = home_pred - away_pred
    total_pred = home_pred + away_pred
    out: dict[str, float] = {
        "margin_sqerr": (margin_pred - row.actual_margin) ** 2,
        "total_abserr": abs(total_pred - row.actual_total),
        "logloss": _logloss(
            row.win_probs.get(arm, gaussian_win_prob(margin_pred)), row.actual_margin > 0
        ),
    }
    if arm in row.draws:
        dh, da = row.draws[arm]
        out["energy"] = energy_score(dh, da, row.actual_home_reg, row.actual_away_reg)
    return out


def score_arms(
    rows: Sequence[ScoredTalentGame],
    *,
    gaussian_arms: Iterable[str] = (),
) -> dict[str, Any]:
    """Per-arm margin RMSE / total MAE / win log loss / coverage / sharpness."""
    gauss = set(gaussian_arms)
    arms = sorted({arm for r in rows for arm in r.mean_preds})
    result: dict[str, Any] = {}
    for arm in arms:
        present = [r for r in rows if arm in r.mean_preds]
        if not present:
            result[arm] = {"n": 0}
            continue
        margin_err = np.array(
            [(r.mean_preds[arm][0] - r.mean_preds[arm][1]) - r.actual_margin for r in present]
        )
        total_err = np.array(
            [(r.mean_preds[arm][0] + r.mean_preds[arm][1]) - r.actual_total for r in present]
        )
        entry: dict[str, Any] = {
            "n": len(present),
            "margin_rmse": float(np.sqrt(np.mean(margin_err**2))),
            "margin_mae": float(np.mean(np.abs(margin_err))),
            "margin_bias_pred_minus_actual": float(np.mean(margin_err)),
            "total_mae": float(np.mean(np.abs(total_err))),
            "total_rmse": float(np.sqrt(np.mean(total_err**2))),
            "win_logloss": float(
                np.mean(
                    [
                        _logloss(
                            r.win_probs.get(
                                arm, gaussian_win_prob(r.mean_preds[arm][0] - r.mean_preds[arm][1])
                            ),
                            r.actual_margin > 0,
                        )
                        for r in present
                    ]
                )
            ),
            "energy_score": None,
            "coverage": {},
            "sharpness_width": {},
        }
        energies: list[float] = []
        cov_margin: dict[str, list[float]] = {
            f"{int(level * 100)}": [] for level in COVERAGE_LEVELS
        }
        cov_total: dict[str, list[float]] = {f"{int(level * 100)}": [] for level in COVERAGE_LEVELS}
        width_margin: dict[str, list[float]] = {
            f"{int(level * 100)}": [] for level in COVERAGE_LEVELS
        }
        width_total: dict[str, list[float]] = {
            f"{int(level * 100)}": [] for level in COVERAGE_LEVELS
        }
        has_draws = all(arm in r.draws for r in present)
        if has_draws:
            for r in present:
                dh, da = r.draws[arm]
                dm = dh - da
                dt = dh + da
                energies.append(energy_score(dh, da, r.actual_home_reg, r.actual_away_reg))
                for level in COVERAGE_LEVELS:
                    key = f"{int(level * 100)}"
                    lo_q, hi_q = (1.0 - level) / 2.0, 1.0 - (1.0 - level) / 2.0
                    mlo, mhi = float(np.quantile(dm, lo_q)), float(np.quantile(dm, hi_q))
                    tlo, thi = float(np.quantile(dt, lo_q)), float(np.quantile(dt, hi_q))
                    cov_margin[key].append(1.0 if mlo <= r.actual_margin <= mhi else 0.0)
                    cov_total[key].append(1.0 if tlo <= r.actual_total <= thi else 0.0)
                    width_margin[key].append(mhi - mlo)
                    width_total[key].append(thi - tlo)
            entry["energy_score"] = float(np.mean(energies))
            entry["coverage"] = {
                "margin": {k: float(np.mean(v)) for k, v in cov_margin.items()},
                "total": {k: float(np.mean(v)) for k, v in cov_total.items()},
            }
            entry["sharpness_width"] = {
                "margin": {k: float(np.mean(v)) for k, v in width_margin.items()},
                "total": {k: float(np.mean(v)) for k, v in width_total.items()},
            }
        elif arm in gauss:
            for r in present:
                margin_pred = r.mean_preds[arm][0] - r.mean_preds[arm][1]
                for level in COVERAGE_LEVELS:
                    key = f"{int(level * 100)}"
                    half = GAUSS_Z[level] * FROZEN_SIGMA_MARGIN
                    cov_margin[key].append(
                        1.0 if margin_pred - half <= r.actual_margin <= margin_pred + half else 0.0
                    )
                    width_margin[key].append(2.0 * half)
            entry["coverage"] = {
                "margin": {k: float(np.mean(v)) for k, v in cov_margin.items()},
                "total": None,
            }
            entry["sharpness_width"] = {
                "margin": {k: float(np.mean(v)) for k, v in width_margin.items()},
                "total": None,
            }
            entry["distribution_note"] = (
                "frozen-sigma (13.595, #570/#615) Gaussian around the mean; "
                "total coverage/energy not defined for this arm"
            )
        result[arm] = entry
    return result


def paired_loss_bootstrap(
    cand_losses: FloatArr,
    ctrl_losses: FloatArr,
    week_ords: Sequence[int],
    *,
    draws: int = BOOTSTRAP_DRAWS,
    seed: int = BOOTSTRAP_SEED,
    cluster: Literal["week", "game"] = "week",
) -> dict[str, Any]:
    """Paired per-game-loss delta bootstrap (candidate - control)."""
    cand = np.asarray(cand_losses, dtype=np.float64)
    ctrl = np.asarray(ctrl_losses, dtype=np.float64)
    if cand.shape != ctrl.shape or len(cand) == 0:
        raise TalentInputError("paired loss arrays must be aligned and nonempty")
    diff = cand - ctrl
    if cluster == "week":
        clusters = np.asarray(week_ords, dtype=np.int64)
    elif cluster == "game":
        clusters = np.arange(len(diff), dtype=np.int64)
    else:
        raise TalentInputError(f"unknown cluster {cluster!r}")
    uniq, inverse = np.unique(clusters, return_inverse=True)
    k = int(uniq.size)
    point = float(np.mean(diff))
    if k < 2 or draws <= 0:
        return {
            "delta": point,
            "ci95": None,
            "p_two_sided": None,
            "n": int(len(diff)),
            "clusters": k,
        }
    sum_by = np.bincount(inverse, weights=diff, minlength=k)
    cnt_by = np.bincount(inverse, minlength=k).astype(np.float64)
    rng = np.random.default_rng(int(seed))
    boot = np.empty(int(draws), dtype=np.float64)
    done = 0
    while done < int(draws):
        take = min(1000, int(draws) - done)
        picks = rng.multinomial(k, np.full(k, 1.0 / k), size=take)
        boot[done : done + take] = (picks @ sum_by) / (picks @ cnt_by)
        done += take
    lo, hi = (float(v) for v in np.percentile(boot, [2.5, 97.5]))
    p_ge = (1.0 + float(np.count_nonzero(boot >= 0))) / (int(draws) + 1.0)
    p_le = (1.0 + float(np.count_nonzero(boot <= 0))) / (int(draws) + 1.0)
    p_two = min(1.0, 2.0 * min(p_ge, p_le))
    return {
        "delta": point,
        "ci95": [lo, hi],
        "p_two_sided": float(p_two),
        "n": int(len(diff)),
        "clusters": k,
        "draws": int(draws),
        "seed": int(seed),
        "cluster": cluster,
    }


def mc_error_summary(
    draws_by_arm_game: Mapping[str, Sequence[tuple[FloatArr, FloatArr]]],
) -> dict[str, Any]:
    """Mean/max analytic MCSE of margin mean and win prob across games."""
    out: dict[str, Any] = {}
    for arm, games in draws_by_arm_game.items():
        win_ses: list[float] = []
        margin_ses: list[float] = []
        for home, away in games:
            margin = np.asarray(home, dtype=np.float64) - np.asarray(away, dtype=np.float64)
            n = max(1, len(margin))
            win_p = float(np.mean(margin > 0) + 0.5 * np.mean(margin == 0))
            win_ses.append(math.sqrt(max(0.0, win_p * (1.0 - win_p)) / n))
            margin_ses.append(float(np.std(margin, ddof=1) / math.sqrt(n)) if n > 1 else 0.0)
        if win_ses:
            out[arm] = {
                "n_games": len(win_ses),
                "mean_mc_se_win_prob": float(np.mean(win_ses)),
                "max_mc_se_win_prob": float(np.max(win_ses)),
                "mean_mc_se_margin_mean": float(np.mean(margin_ses)),
                "max_mc_se_margin_mean": float(np.max(margin_ses)),
            }
    return out


# --- budget gate ------------------------------------------------------------------


def projected_seconds(
    n_games: int, n_cells: int, draws_per_game: int, seconds_per_draw: float
) -> float:
    return float(n_games) * float(n_cells) * float(draws_per_game) * float(seconds_per_draw)


def require_budget_credible(projected: float, *, mode: Literal["pilot", "full"]) -> None:
    cap = PILOT_BUDGET_SECONDS if mode == "pilot" else FULL_BUDGET_SECONDS
    if not math.isfinite(projected) or projected > cap:
        raise TalentGateError(
            f"projected sim time {projected:.1f}s exceeds {mode} budget cap {cap:.0f}s; "
            "stop rule: no run until the compute budget is credible"
        )


def worst_case_win_mcse(draws_per_game: int) -> float:
    """Worst-case (p=0.5) Monte Carlo SE of a per-game win probability."""
    if int(draws_per_game) <= 0:
        raise TalentInputError("draws_per_game must be positive")
    return math.sqrt(0.25 / int(draws_per_game))


def require_mcse_credible(draws_per_game: int) -> None:
    """Refuse low-draw runs whose MC error swamps the estimand (both modes)."""
    mcse = worst_case_win_mcse(int(draws_per_game))
    if mcse > MAX_WIN_MCSE:
        raise TalentGateError(
            f"worst-case win-probability MCSE {mcse:.4f} at {int(draws_per_game)} draws/game "
            f"exceeds the {MAX_WIN_MCSE} bar (need >= {MIN_DRAWS_PER_GAME} draws/game); "
            "a time-only projection is not credible at this draw count"
        )


def build_verdict_645(
    *,
    pooled_week_ci95_upper: float | None,
    fold_delta_rmse: Mapping[int, float | None],
    pooled_holm_reject: bool,
    safety_rel_harm: float | None,
    coverage_fraction: float,
    weeks_by_fold: Mapping[int, int],
) -> dict[str, Any]:
    """Decision-rule-2 advancement gate: ALL conditions must hold.

    Advance requires: pooled week-CI upper < 0, strictly negative point
    ΔRMSE in *both* folds, Holm rejection in the declared family, no
    >2% relative harm on the safety slice (a missing safety slice cannot
    pass), ≥95% paired schedule coverage, and ≥20 nonempty weeks per
    fold. Any missing/failed condition yields the inconclusive label.
    """
    reasons: list[str] = []
    if coverage_fraction < MIN_COVERAGE:
        reasons.append(f"paired schedule coverage {coverage_fraction:.4f} < {MIN_COVERAGE}")
    for fold in DEV_FOLDS:
        if weeks_by_fold.get(fold, 0) < MIN_WEEKS:
            reasons.append(f"fold {fold} weeks {weeks_by_fold.get(fold, 0)} < {MIN_WEEKS}")
        delta = fold_delta_rmse.get(fold)
        if delta is None or not float(delta) < 0.0:
            reasons.append(f"fold {fold} point ΔRMSE is not strictly negative ({delta})")
    if pooled_week_ci95_upper is None or not float(pooled_week_ci95_upper) < 0.0:
        reasons.append("pooled primary week-CI upper bound is not < 0")
    if not pooled_holm_reject:
        reasons.append("pooled primary contrast is not Holm-rejected in the declared family")
    if safety_rel_harm is None:
        reasons.append("safety slice not computed (missing evidence cannot pass the harm gate)")
    elif float(safety_rel_harm) > SAFETY_MAX_REL_HARM:
        reasons.append(
            f"safety-slice relative harm {float(safety_rel_harm):.4f} > {SAFETY_MAX_REL_HARM}"
        )
    advanced = not reasons
    return {
        "label": (
            "advance_candidate_to_independent_reproduction"
            if advanced
            else "inconclusive_pilot_no_advancement"
        ),
        "advanced": bool(advanced),
        "reasons": reasons,
        "note": (
            "all decision-rule-2 conditions are required (both folds negative, "
            "pooled upper < 0, Holm rejection, safety harm <= 2%, coverage, "
            "weeks); any missing condition withholds advancement"
        ),
    }


def measure_seconds_per_draw(n_draws: int = 200, seed: int = TALENT_SEED) -> float:
    talent = synthetic_talent_game()
    attrib = synthetic_attribution(talent.game)
    cfg = TalentSimConfig(n_draws=int(n_draws), seed=int(seed))
    result = simulate_talent_games(talent, attrib, cfg)
    return result.runtime_seconds / max(1, result.n_requested)


# --- identity / perturbation gates -------------------------------------------------


def _rotation_draw_from_minutes(minutes: Mapping[int, float]) -> RotationDraw:
    return expected_rotation_draw(minutes)


def run_identity_gates(n_draws: int = 300, seed: int = TALENT_SEED) -> dict[str, Any]:
    """Synthetic identity, directional-shift and conservation gates (fast)."""
    started = time.perf_counter()
    checks: list[dict[str, Any]] = []

    def record(name: str, passed: bool, detail: str) -> None:
        checks.append({"name": name, "passed": bool(passed), "detail": detail})

    talent = synthetic_talent_game()
    game = talent.game
    attrib = synthetic_attribution(game)
    ref_home = dict(talent.reference_home)
    # 1. Neutral identity exact (fixed and sampled).
    for mode in ("fixed", "sampled"):
        sampled = (
            sample_talent_effects(game.home_effects, np.random.default_rng(1), "sampled")
            if mode == "sampled"
            else None
        )
        dec = decompose_side(game.home_effects, sampled, ref_home, ref_home, ref_home)
        record(
            f"neutral_identity_{mode}_exact_zero",
            dec.total_off == 0.0 and dec.total_def == 0.0 and dec.talent_off == 0.0,
            f"total_off={dec.total_off!r} total_def={dec.total_def!r}",
        )
    # 2. One-player substitution: known magnitude (player 1 -> 12 minutes).
    sub = dict(ref_home)
    moved = sub.pop(1)
    sub[12] = sub.get(12, 0.0) + moved
    dec_sub = decompose_side(game.home_effects, None, ref_home, sub, sub)
    exact_sub = (moved / REGULATION_MINUTES) * (
        game.home_effects[12].off_per100 - game.home_effects[1].off_per100
    )
    record(
        "one_player_substitution_directional_exact",
        dec_sub.expected_off < 0.0 and abs(dec_sub.expected_off - exact_sub) < 1e-12,
        f"expected_off={dec_sub.expected_off:.12f} exact={exact_sub:.12f} (creator scratch to bench)",
    )
    # 3. Forced scratch: creator to zero, minutes redistributed to bench 6-12 proportionally.
    scratch = dict(ref_home)
    creator_mins = scratch.pop(1)
    bench = [pid for pid in range(6, 13)]
    bench_total = math.fsum(scratch[pid] for pid in bench)
    for pid in bench:
        scratch[pid] += creator_mins * scratch[pid] / bench_total
    scratch[1] = 0.0
    dec_scr = decompose_side(game.home_effects, None, ref_home, scratch, scratch)
    record(
        "forced_scratch_directional_negative",
        dec_scr.expected_off < 0.0 and dec_sub.expected_off < 0.0,
        f"scratch_expected_off={dec_scr.expected_off:.6f} pp100",
    )
    # 4. Decomposition sum identity on randomised (seeded) mappings.
    rng = np.random.default_rng(645)
    worst = 0.0
    for _trial in range(20):

        def rand_minutes() -> dict[int, float]:
            w = rng.random(12) + 0.05
            w = w * (240.0 / w.sum())
            return {pid: float(w[pid - 1]) for pid in range(1, 13)}

        fixed_rand = {
            pid: PlayerEffect(pid, float(rng.normal(0, 3)), float(rng.normal(0, 3)), 1.5, 1.0)
            for pid in range(1, 13)
        }
        sampled_rand = sample_talent_effects(fixed_rand, rng, "sampled")
        r_m, t_m, d_m = rand_minutes(), rand_minutes(), rand_minutes()
        dec_r = decompose_side(fixed_rand, sampled_rand, r_m, t_m, d_m)
        direct_off, direct_def = personnel_deltas(sampled_rand, d_m, r_m)
        worst = max(worst, abs(dec_r.total_off - direct_off), abs(dec_r.total_def - direct_def))
    record(
        "decomposition_sum_equals_direct_sampled_delta",
        worst < 1e-9,
        f"max |components - direct sampled delta| over 20 seeded trials = {worst:.3e} pp100",
    )
    # 5. Deterministic identity: zero increments reproduce #556 exactly.
    det0 = deterministic_talent_points(talent, use_expected_personnel=False)
    base = deterministic_game(game)
    record(
        "deterministic_identity_exact",
        det0.home.points == base.home.points and det0.away.points == base.away.points,
        f"home={det0.home.points!r} vs #556 {base.home.points!r}",
    )
    # 6. Generator bit-identity vs #569 at fixed skill (sampled rotation).
    cfg_t = TalentSimConfig(
        n_draws=int(n_draws), seed=int(seed), skill_mode="fixed", rotation_mode="sampled"
    )
    ours = simulate_talent_games(talent, attrib, cfg_t)
    ref569 = simulate_player_games(
        game, attrib, PlayerSimConfig(n_draws=int(n_draws), seed=int(seed))
    )
    bitidentical = (
        ours.n_failed == ref569.n_failed
        and len(ours.draws) == len(ref569.draws)
        and all(
            o.player_draw.home == r.home
            and o.player_draw.away == r.away
            and o.home_points == r.home_points
            and o.ot_periods == r.ot_periods
            and o.player_draw.pace_draw == r.pace_draw
            and all(
                o.player_draw.line(0, pid).points == r.line(0, pid).points
                for pid in attrib.pools()[0]
            )
            for o, r in zip(ours.draws, ref569.draws, strict=True)
        )
    )
    record(
        "generator_bitidentical_to_569_fixed_skill",
        bitidentical,
        f"{len(ours.draws)} draws, failed {ours.n_failed}/{ref569.n_failed}, OT draws "
        f"{sum(1 for d in ours.draws if d.ot_periods > 0)}",
    )
    # 7. Per-draw reconciliation (independent re-validation of every draw).
    recon_ok = True
    for d in ours.draws:
        try:
            d.validate()
        except Exception:  # noqa: BLE001 - gate records any typed failure
            recon_ok = False
            break
    record(
        "every_draw_reconciled",
        recon_ok and ours.n_succeeded == int(n_draws),
        f"validated {len(ours.draws)}/{int(n_draws)} draws (team + player identities)",
    )
    # 8. Paired-stream determinism + CRN pace across skill modes.
    ours2 = simulate_talent_games(talent, attrib, cfg_t)
    same = [d.margin for d in ours.draws] == [d.margin for d in ours2.draws]
    cfg_s = replace(cfg_t, skill_mode="sampled")
    sampled_run = simulate_talent_games(talent, attrib, cfg_s)
    # CRN pairing (#568 NB3 precedent): rotation draws are pre-sampled from
    # arm-independent seeds, so realised minutes pair draw-by-draw across
    # skill arms; the sequential main stream (pace + trips) is identical
    # until outcomes diverge, after which consumption necessarily differs.
    minutes_paired = len(ours.draws) == len(sampled_run.draws) and all(
        o.player_draw.line(SIDE_HOME, pid).minutes_regulation
        == s.player_draw.line(SIDE_HOME, pid).minutes_regulation
        and o.player_draw.line(SIDE_AWAY, pid).minutes_regulation
        == s.player_draw.line(SIDE_AWAY, pid).minutes_regulation
        for o, s in zip(ours.draws, sampled_run.draws, strict=True)
        for pid in attrib.pools()[SIDE_HOME]
    )
    first_pace_same = (
        bool(ours.draws)
        and bool(sampled_run.draws)
        and ours.draws[0].player_draw.pace_draw == sampled_run.draws[0].player_draw.pace_draw
    )
    record(
        "paired_stream_determinism_and_crn_rotation_minutes",
        same and minutes_paired and first_pace_same,
        f"rerun identical={same}; rotation minutes paired across skill arms "
        f"{minutes_paired}; first pace draw equal {first_pace_same} "
        f"(sequential main stream diverges only after outcomes diverge)",
    )
    # 9. Directional end-to-end: scratch override lowers home scoring (paired).
    home_draw_neutral = _rotation_draw_from_minutes(ref_home)
    away_draw_neutral = _rotation_draw_from_minutes(dict(talent.reference_away))
    scratch_int_minutes = integerise_minutes(scratch)
    scratch_draw = _rotation_draw_from_minutes(
        {pid: float(v) for pid, v in scratch_int_minutes.items()}
    )
    cfg_dir = TalentSimConfig(
        n_draws=int(n_draws), seed=int(seed), skill_mode="fixed", rotation_mode="expected"
    )
    with_creator = simulate_talent_games(
        talent, attrib, cfg_dir, rotation_override=(home_draw_neutral, away_draw_neutral)
    )
    # Scratch game: today = scratch (integerised), reference unchanged.
    talent_scratch = TalentGameInput(
        game=game,
        reference_home=dict(ref_home),
        reference_away=dict(talent.reference_away),
        today_home={pid: float(v) for pid, v in scratch_int_minutes.items()},
        today_away=dict(talent.reference_away),
    )
    without = simulate_talent_games(
        talent_scratch, attrib, cfg_dir, rotation_override=(scratch_draw, away_draw_neutral)
    )
    home_with = float(np.mean([d.home_points for d in with_creator.draws]))
    home_without = float(np.mean([d.home_points for d in without.draws]))
    creator_zero = all(d.player_draw.line(SIDE_HOME, 1).points == 0 for d in without.draws)
    record(
        "forced_scratch_end_to_end_directional",
        home_without < home_with and creator_zero,
        f"home mean with creator {home_with:.2f} vs scratched {home_without:.2f}; "
        f"creator zero on every scratched draw {creator_zero}",
    )
    # 10. Illegal-draw rejection: tampered draw fails validation.
    tampered = replace(
        ours.draws[0],
        player_draw=replace(ours.draws[0].player_draw, home_points=ours.draws[0].home_points + 1),
    )
    tamper_rejected = False
    try:
        tampered.validate()
    except Exception:  # noqa: BLE001 - any typed rejection counts
        tamper_rejected = True
    # Nonterminating rates: every draw fails -> typed all-failed error.
    bad_rates = SimulationRates.from_team_rates(
        Rates(
            three_share=0.0,
            made_two_per_fga=0.25,
            made_three_per_fga=0.0,
            turnovers_per_possession=0.0,
            free_throws_per_fga=0.0,
            ft_conversion=0.5,
            separate_trips_per_fga=0.0,
            and_ones_per_fga=0.0,
            continuation=1.0,
        ),
        tov_live_share=0.5,
    )
    bad_game = replace(game, home_rates=bad_rates, away_rates=bad_rates)
    bad_talent = TalentGameInput(
        game=bad_game,
        reference_home=dict(ref_home),
        reference_away=dict(talent.reference_away),
        today_home=dict(ref_home),
        today_away=dict(talent.reference_away),
    )
    nonterm_rejected = False
    try:
        simulate_talent_games(
            bad_talent,
            attrib,
            TalentSimConfig(n_draws=20, seed=int(seed), max_attempts_per_trip=3),
            rotation_override=(home_draw_neutral, away_draw_neutral),
        )
    except TalentSimError:
        nonterm_rejected = True
    record(
        "illegal_draw_rejection",
        tamper_rejected and nonterm_rejected,
        f"tampered scoreboard rejected={tamper_rejected}; "
        f"nonterminating continuation all-failed typed error={nonterm_rejected}",
    )
    passed = all(c["passed"] for c in checks)
    return {
        "passed": bool(passed),
        "checks": checks,
        "n_draws_per_check": int(n_draws),
        "seed": int(seed),
        "runtime_seconds": time.perf_counter() - started,
        "tolerances": {
            "neutral_identity": "exact 0.0",
            "substitution_magnitude": "1e-12 pp100 vs (minutes/48)*(eff_repl-eff_out)",
            "decomposition_sum": "1e-9 pp100 vs direct sampled personnel_deltas",
            "creator_scratch_direction": "strict mean decrease, paired seed (magnitude in detail)",
        },
    }


# --- #641 talent export (pure parsers; file loading is CLI-only) -------------------


@dataclass(frozen=True)
class TalentRating:
    player_id: int
    origin_date: date
    residual_fit_through: date
    off_per100: float
    def_per100: float
    off_uncertainty: float
    def_uncertainty: float
    team_id_at_origin: str
    fallback_status: str
    skills: Mapping[str, float]


def rating_from_export_row(row: Mapping[str, str]) -> TalentRating:
    """Parse one #641 export row (pure; validates the past-only clock)."""
    try:
        origin = date.fromisoformat(row["origin_date"])
        fit_through = date.fromisoformat(row["residual_fit_through"])
        pid = int(row["player_id"])
        off = float(row["off_per100"])
        dfn = float(row["def_per100"])
        off_u = float(row["uncertainty_off_per100"])
        def_u = float(row["uncertainty_def_per100"])
    except (KeyError, ValueError) as exc:
        raise TalentInputError(
            f"malformed talent export row for player {row.get('player_id')!r}: {exc}"
        ) from exc
    if fit_through >= origin:
        raise TalentClockError(
            f"player {pid}: residual_fit_through {fit_through} not strictly before origin {origin}"
        )
    skills: dict[str, float] = {}
    for key, value in row.items():
        if key.startswith("skill_") and value not in ("", None):
            try:
                skills[key] = float(value)
            except ValueError:
                continue
    return TalentRating(
        player_id=pid,
        origin_date=origin,
        residual_fit_through=fit_through,
        off_per100=off,
        def_per100=dfn,
        off_uncertainty=off_u,
        def_uncertainty=def_u,
        team_id_at_origin=str(row.get("team_id_at_origin", "")),
        fallback_status=str(row.get("fallback_status", "")),
        skills=skills,
    )


def effects_at_origin(
    by_date: Mapping[date, Mapping[int, TalentRating]],
    *,
    game_origin: date,
    season: int,
    player_ids: Iterable[int],
) -> tuple[dict[int, PlayerEffect], dict[int, TalentRating | None], date | None, int]:
    """Dated past-only effects for ``player_ids``; fallback-0 for future players.

    Uses the latest export origin on/before ``game_origin``; every used
    rating is clock-validated.  Returns (effects, ratings-or-None, origin,
    n_fallback_players).
    """
    validate_dev_origin(game_origin, season)
    candidates = sorted(d for d in by_date if d <= game_origin)
    if not candidates:
        effects0 = {int(pid): PlayerEffect(int(pid), 0.0, 0.0, 0.0, 0.0) for pid in player_ids}
        ratings0: dict[int, TalentRating | None] = {int(pid): None for pid in player_ids}
        return effects0, ratings0, None, len(effects0)
    origin = candidates[-1]
    table = by_date[origin]
    effects: dict[int, PlayerEffect] = {}
    ratings: dict[int, TalentRating | None] = {}
    n_fallback = 0
    for pid in sorted({int(p) for p in player_ids}):
        rating = table.get(pid)
        if rating is None:
            effects[pid] = PlayerEffect(pid, 0.0, 0.0, 0.0, 0.0)
            ratings[pid] = None
            n_fallback += 1
            continue
        validate_rating_clock(
            rating_origin=rating.origin_date,
            residual_fit_through=rating.residual_fit_through,
            game_origin=game_origin,
            season=season,
        )
        effects[pid] = PlayerEffect(
            pid,
            rating.off_per100,
            rating.def_per100,
            rating.off_uncertainty,
            rating.def_uncertainty,
        )
        ratings[pid] = rating
    return effects, ratings, origin, n_fallback


def shares_from_rating(player_id: int, rating: TalentRating | None) -> PlayerShares:
    """Attribution weights from dated #641 skill columns (equal fallback)."""
    if rating is None:
        return PlayerShares(
            player_id=player_id,
            shot2_weight=1.0,
            shot3_weight=1.0,
            ft_weight=1.0,
            oreb_weight=1.0,
            dreb_weight=1.0,
            tov_weight=1.0,
            ast_weight=1.0,
        )
    s = rating.skills
    fga36 = float(s.get("skill_fga_per_36", 0.0))
    fg3_share = float(s.get("skill_fg3_share", 0.0))
    return PlayerShares(
        player_id=player_id,
        shot2_weight=max(0.0, fga36 * (1.0 - fg3_share)),
        shot3_weight=max(0.0, fga36 * fg3_share),
        ft_weight=max(0.0, float(s.get("skill_fta_per_36", 0.0))),
        oreb_weight=max(0.0, float(s.get("skill_oreb_per_36", 0.0))),
        dreb_weight=max(0.0, float(s.get("skill_dreb_per_36", 0.0))),
        tov_weight=max(0.0, float(s.get("skill_tov_per_36", 0.0))),
        ast_weight=max(0.0, float(s.get("skill_ast_per_36", 0.0))),
    )


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _peak_mb() -> float | None:
    """Peak RSS in MiB: macOS reports bytes, Linux reports KiB."""
    try:
        raw = float(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    except (ValueError, OSError):
        return None
    if sys.platform == "darwin":
        return raw / 2**20
    return raw / 1024.0


def load_talent_export(path: Path) -> tuple[dict[date, dict[int, TalentRating]], dict[str, Any]]:
    """Load the sealed #641 export (CLI-only file access; exclusive pins)."""
    sha = _sha256_file(path)
    by_date: dict[date, dict[int, TalentRating]] = {}
    n_rows = 0
    n_skipped_arm = 0
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            # Retained-v1 verdict: the single export arm is the FT-aware
            # trained arm; FT-v1 deltas were nil (#641). Only that arm is
            # present in the sealed export; anything else fails closed.
            if str(row.get("train_weight", "")) != "ftaware":
                n_skipped_arm += 1
                continue
            rating = rating_from_export_row(row)
            by_date.setdefault(rating.origin_date, {})[rating.player_id] = rating
            n_rows += 1
    info = {
        "path": str(path),
        "sha256": sha,
        "rows_used": int(n_rows),
        "rows_skipped_non_export_arm": int(n_skipped_arm),
        "n_origin_dates": len(by_date),
        "min_origin_date": min(by_date).isoformat() if by_date else None,
        "max_origin_date": max(by_date).isoformat() if by_date else None,
        "note": "context-free matched ratings (no #607 head on dev folds; #223 not built)",
    }
    return by_date, info


# --- context increments (home / league level / recent shooting) --------------------


@dataclass(frozen=True)
class TeamContextRow:
    game_id: str
    season: int
    day: date
    team_id: str
    opp_team_id: str
    home: bool
    pts: float
    poss: float
    fgm: float
    fg3m: float
    fga: float
    minutes: float


def _clip(value: float, bound: float) -> float:
    return max(-bound, min(bound, float(value)))


def context_increments_at(
    rows: Sequence[TeamContextRow],
    *,
    origin: date,
    season: int,
    home_team: str,
    away_team: str,
) -> dict[str, Any]:
    """Centred home/league/recent-shooting pp100 increments (strictly earlier).

    Frozen formulas (module constants): home = shrunk expanding mean
    home-minus-away points-per-possession*100 over earlier games;
    league = shrunk (current-season-to-date league ppp - prior-season
    league ppp)*100; recent team = shrunk last-10 FG-points-per-FGA minus
    prior-season team rate, converted by prior FGA/possession, *100.
    All rows on/after ``origin`` are excluded by construction (asserted).
    """
    validate_dev_origin(origin, season)
    earlier = [r for r in rows if r.day < origin]
    if any(r.day >= origin for r in rows):
        raise TalentClockError("context rows on/after origin must not be supplied")
    # Home: per-game home-away ppp diff over earlier games.
    by_game: dict[str, list[TeamContextRow]] = {}
    for r in earlier:
        by_game.setdefault(r.game_id, []).append(r)
    diffs: list[float] = []
    for grows in by_game.values():
        home_rows = [r for r in grows if r.home]
        away_rows = [r for r in grows if not r.home]
        if len(home_rows) == 1 and len(away_rows) == 1:
            hr, ar = home_rows[0], away_rows[0]
            if hr.poss > 0 and ar.poss > 0:
                diffs.append((hr.pts / hr.poss - ar.pts / ar.poss) * 100.0)
    n_home = len(diffs)
    home_pp100_raw = float(np.mean(diffs)) if diffs else 0.0
    home_pp100 = (
        _clip(home_pp100_raw * n_home / (n_home + HOME_SHRINK_GAMES), HOME_CLIP_PP100)
        if n_home
        else 0.0
    )
    # League level: current season to date vs prior season (full, earlier).
    cur = [r for r in earlier if r.season == season]
    prior = [r for r in earlier if r.season == season - 1]

    def league_ppp(sub: Sequence[TeamContextRow]) -> float:
        poss = math.fsum(r.poss for r in sub)
        return (math.fsum(r.pts for r in sub) / poss * 100.0) if poss > 0 else 0.0

    n_cur_games = len({r.game_id for r in cur})
    league_pp100_raw = (league_ppp(cur) - league_ppp(prior)) if cur and prior else 0.0
    league_pp100 = (
        _clip(
            league_pp100_raw * n_cur_games / (n_cur_games + LEAGUE_SHRINK_GAMES), LEAGUE_CLIP_PP100
        )
        if cur and prior
        else 0.0
    )

    def recent(team: str) -> tuple[float, dict[str, Any]]:
        team_rows = sorted(
            [r for r in earlier if r.team_id == team], key=lambda r: (r.day, r.game_id)
        )
        last = team_rows[-RECENT_TEAM_GAMES:]
        prior_team = [r for r in prior if r.team_id == team]
        info: dict[str, Any] = {
            "n_recent_games": len(last),
            "n_prior_games": len(prior_team),
        }
        if not last or not prior_team:
            return 0.0, info

        def fg_pts(sub: Sequence[TeamContextRow]) -> float:
            return math.fsum(2.0 * (r.fgm - r.fg3m) + 3.0 * r.fg3m for r in sub)

        fga_recent = math.fsum(r.fga for r in last)
        fga_prior = math.fsum(r.fga for r in prior_team)
        poss_prior = math.fsum(r.poss for r in prior_team)
        if fga_recent <= 0 or fga_prior <= 0 or poss_prior <= 0:
            return 0.0, info
        rate_recent = fg_pts(last) / fga_recent
        rate_prior = fg_pts(prior_team) / fga_prior
        fga_per_poss = fga_prior / poss_prior
        inc = (rate_recent - rate_prior) * fga_per_poss * 100.0
        inc *= fga_recent / (fga_recent + RECENT_FGA_SHRINK)
        info.update({"fga_recent": fga_recent, "raw_pp100": float(inc)})
        return _clip(inc, RECENT_CLIP_PP100), info

    recent_home, info_home = recent(home_team)
    recent_away, info_away = recent(away_team)
    return {
        "home_pp100": float(home_pp100),
        "home_raw_pp100": float(home_pp100_raw),
        "home_n_games": int(n_home),
        "league_pp100": float(league_pp100),
        "league_raw_pp100": float(league_pp100_raw),
        "league_current_games": int(n_cur_games),
        "recent_home_pp100": float(recent_home),
        "recent_away_pp100": float(recent_away),
        "recent_home_detail": info_home,
        "recent_away_detail": info_away,
    }


# --- real-data pilot loader (lazy imports; CLI only) -------------------------------


@dataclass(frozen=True)
class RealTalentGame:
    talent: TalentGameInput
    attrib: GameAttributionInputs
    actual_home_final: int
    actual_away_final: int
    actual_ot_periods: int
    context: Mapping[str, Any]
    cond_sigma: float | None
    fallback_counts: Mapping[str, int]
    rating_origin_home: date | None
    rating_origin_away: date | None


def _load_team_context_rows(data_root: Path) -> tuple[list[TeamContextRow], dict[str, Any]]:
    """Regular-season team logs 2019-2022 from pinned snapshots (duckdb lazy)."""
    import duckdb

    from bil.models.rapm.multiseason import SEASON_PINS
    from bil.models.spm_build import LOG_PINS

    rows: list[TeamContextRow] = []
    provenance: dict[str, Any] = {}
    for season in (2019, 2020, 2021, 2022):
        label = SEASON_PINS[season].label
        snapshot = LOG_PINS[season][0]
        path = data_root / "raw" / label / snapshot / "team_game_logs.parquet"
        with duckdb.connect(config={"threads": 2}) as db:
            fetched = db.execute(
                "SELECT game_id, team_id, opp_team_id, game_date, home, min, fgm, fg3m, fga, pts, poss "
                "FROM read_parquet(?) WHERE left(game_id, 3) = '002'",
                [str(path)],
            ).fetchall()
        provenance[label] = {"snapshot": snapshot, "rows": len(fetched)}
        for gid, team, opp, day, home, minutes, fgm, fg3m, fga, pts, poss in fetched:
            if pts is None or poss is None:
                continue
            rows.append(
                TeamContextRow(
                    game_id=str(gid),
                    season=int(season),
                    day=day if isinstance(day, date) else date.fromisoformat(str(day)),
                    team_id=str(team),
                    opp_team_id=str(opp),
                    home=bool(home),
                    pts=float(pts),
                    poss=float(poss),
                    fgm=float(fgm or 0),
                    fg3m=float(fg3m or 0),
                    fga=float(fga or 0),
                    minutes=float(minutes or 0),
                )
            )
    rows.sort(key=lambda r: (r.day, r.game_id, r.team_id))
    return rows, provenance


def _renorm240(minutes: Mapping[int, float]) -> dict[int, float]:
    total = math.fsum(float(v) for v in minutes.values())
    if total <= 0:
        raise TalentInputError("cannot renormalise empty minutes to 240")
    return {pid: float(v) * TEAM_MINUTES / total for pid, v in minutes.items()}


def build_real_talent_games(
    *,
    data_root: Path,
    talent_by_date: Mapping[date, Mapping[int, TalentRating]],
    games_per_fold: int,
) -> tuple[list[RealTalentGame], dict[str, Any]]:
    """Dev-fold pilot games: #568 rates/pace join + #644 rotations/pure39 + #641 talent."""
    from bil.evaluation.m12_availability import (
        capacity_project,
        load_dev_history,
        project_pure39,
    )
    from bil.models.availability_calibration import (
        HistoryIndex,
        build_historical_panel,
        normalize_minutes,
        train_stats,
    )
    from bil.models.m12_rotations import residual_sigma_from_545, team_game_from_rows
    from bil.models.m12_simulation import load_real_calibration_games
    from bil.models.team_outcomes import BoxIndex

    started = time.perf_counter()
    games_hist, logs, _prov = load_dev_history(data_root)
    index39 = BoxIndex.build(logs)
    index = HistoryIndex(games_hist)
    panel_rows_2020_2022 = build_historical_panel(index, [2020, 2021, 2022]).rows
    context_rows, context_prov = _load_team_context_rows(data_root)
    rows_by_tg: dict[tuple[str, str], list[Any]] = {}
    for row in panel_rows_2020_2022:
        rows_by_tg.setdefault((row.game_id, row.team_id), []).append(row)
    fold_train: dict[int, Any] = {}
    fold_sigma: dict[int, float | None] = {}
    for fold in DEV_FOLDS:
        train_rows = tuple(r for r in panel_rows_2020_2022 if r.season_start == fold - 1)
        fold_train[fold] = train_stats(train_rows)
        sigma, _quant = residual_sigma_from_545(train_rows, fold_train[fold])
        fold_sigma[fold] = float(sigma) if sigma is not None else None
    out: list[RealTalentGame] = []
    # Explicit zeros: a computed zero is recorded, never dropped (rule 1:
    # computed-zero is distinguished from not-computed by presence here).
    ledger: Counter[str] = Counter(
        {
            "excluded_no_panel_day": 0,
            "excluded_no_panel_rows": 0,
            "pure39_fallback_reference": 0,
            "pure39_infeasible_cap_counted": 0,
            "pure39_over_cap48_counted": 0,
        }
    )
    day_by_game = _game_day_index(rows_by_tg)
    for fold in DEV_FOLDS:
        games568, info568, _cfgs = load_real_calibration_games(
            data_root,
            max_games=int(games_per_fold),
            panel_games=2460,
            event_mode="priors",
            season=fold,
            prior_season=fold - 1,
        )
        ledger[f"fold{fold}_loader_eligible"] = int(info568["eligible_games"])
        ledger[f"fold{fold}_loader_selected"] = len(games568)
        for entry in games568:
            game = entry.game
            day = day_by_game.get(game.game_id)
            if day is None:
                ledger["excluded_no_panel_day"] += 1
                continue
            validate_dev_origin(day, fold)
            sides: list[TeamGameInput] = []
            refs: list[dict[int, float]] = []
            todays: list[dict[int, float]] = []
            effects_by_side: list[dict[int, PlayerEffect]] = []
            fallback_by_side: list[int] = []
            ratings_by_side: list[dict[int, TalentRating | None]] = []
            rating_origins: list[date | None] = []
            feasible = True
            for team_id in (game.home_team_id, game.away_team_id):
                rows = rows_by_tg.get((game.game_id, team_id))
                if not rows:
                    feasible = False
                    ledger["excluded_no_panel_rows"] += 1
                    break
                ot_real = int(entry.actual_ot_periods)
                tg_in = team_game_from_rows(
                    rows,
                    fold_train[fold],
                    realized_norm={
                        pid: normalize_minutes(v, ot_real)
                        for pid, v in index.game_minutes(game.game_id, team_id).items()
                    },
                    ot_periods_realized=ot_real,
                )
                sides.append(tg_in)
                ref = _renorm240(expected_rotation_minutes(tg_in))
                refs.append(ref)
                pure = project_pure39(index39, fold, team_id, day)
                if not pure or sum(1 for v in pure.values() if v > 0) < 5:
                    today = dict(ref)
                    ledger["pure39_fallback_reference"] += 1
                else:
                    today = _renorm240(pure)
                    cap = capacity_project(today)
                    if not cap.feasible:
                        ledger["pure39_infeasible_cap_counted"] += 1
                    if any(float(v) > 48.0 + 1e-9 for v in today.values()):
                        # Frozen #39 is uncapped by definition: counted, not repaired.
                        ledger["pure39_over_cap48_counted"] += 1
                todays.append(today)
                pool_union = sorted(set(tg_in.player_ids()) | set(ref) | set(today))
                eff, ratings, origin_used, n_fb = effects_at_origin(
                    talent_by_date, game_origin=day, season=fold, player_ids=pool_union
                )
                effects_by_side.append(eff)
                ratings_by_side.append(ratings)
                rating_origins.append(origin_used)
                fallback_by_side.append(int(n_fb))
            if not feasible:
                continue
            game_full = replace(
                game,
                home_rotation=sides[SIDE_HOME],
                away_rotation=sides[SIDE_AWAY],
                home_effects=effects_by_side[SIDE_HOME],
                away_effects=effects_by_side[SIDE_AWAY],
            )
            attrib = GameAttributionInputs(
                shares_by_side=(
                    {
                        pid: shares_from_rating(pid, ratings_by_side[SIDE_HOME].get(pid))
                        for pid in sorted(
                            set(sides[SIDE_HOME].player_ids())
                            | set(todays[SIDE_HOME])
                            | set(refs[SIDE_HOME])
                        )
                    },
                    {
                        pid: shares_from_rating(pid, ratings_by_side[SIDE_AWAY].get(pid))
                        for pid in sorted(
                            set(sides[SIDE_AWAY].player_ids())
                            | set(todays[SIDE_AWAY])
                            | set(refs[SIDE_AWAY])
                        )
                    },
                )
            )
            context = context_increments_at(
                [r for r in context_rows if r.day < day],
                origin=day,
                season=fold,
                home_team=game.home_team_id,
                away_team=game.away_team_id,
            )
            talent_game = TalentGameInput(
                game=game_full,
                reference_home=refs[SIDE_HOME],
                reference_away=refs[SIDE_AWAY],
                today_home=todays[SIDE_HOME],
                today_away=todays[SIDE_AWAY],
                origin=day,
                season=fold,
                neutral_site=False,
            )
            out.append(
                RealTalentGame(
                    talent=talent_game,
                    attrib=attrib,
                    actual_home_final=int(entry.actual_home_points),
                    actual_away_final=int(entry.actual_away_points),
                    actual_ot_periods=int(entry.actual_ot_periods),
                    context=context,
                    cond_sigma=fold_sigma[fold],
                    fallback_counts={
                        "home_fallback0_players": fallback_by_side[SIDE_HOME],
                        "away_fallback0_players": fallback_by_side[SIDE_AWAY],
                    },
                    rating_origin_home=rating_origins[SIDE_HOME],
                    rating_origin_away=rating_origins[SIDE_AWAY],
                )
            )
    info = {
        "n_games_built": len(out),
        "ledger": dict(ledger),
        "context_provenance": context_prov,
        "event_mode": "priors (#555 frozen channel priors via #568 loader; labelled)",
        "shooting_source": "#554 prior_season_box_team via #568 loader",
        "pace_source": "#553 rolling_team via #568 loader",
        "reference_source": "#567 deterministic control renormalised to 240 (roster embedded proxy)",
        "today_source": "frozen #39 pure39 via #644 project_pure39 (strongest control)",
        "talent_source": "#641 dated export, latest origin <= game date, fallback-0 counted",
        "attribution_source": "#641 skill_*_per_36 weights (dated); assisted_share 0.55 frozen prior",
        "load_seconds": time.perf_counter() - started,
    }
    return out, info


def _game_day_index(
    rows_by_tg: Mapping[tuple[str, str], Sequence[Any]],
) -> dict[str, date]:
    index: dict[str, date] = {}
    for (gid, _team), rows in rows_by_tg.items():
        if rows and gid not in index:
            index[gid] = rows[0].game_date
    return index


# --- CLI sealed evidence ------------------------------------------------------------

ARM_DET_BASE = "det_base556"
ARM_DET_HOME = "det_plus_home"
ARM_DET_HOME_LEAGUE = "det_plus_home_league"
ARM_DET_RECENT = "det_plus_recent_shooting"
ARM_DET_FULL = "det_plus_expected_personnel"
ARM_HISTORIC = "historic568_empty_effects"
ARM_FACT_FE = "fact_fixed_expected"
ARM_FACT_SE = "fact_sampled_expected"
ARM_FACT_FS = "fact_fixed_sampled"
ARM_FACT_SS = "fact_sampled_sampled"
ARM_POISSON = "poisson_det_base"
ARM_ROLLING = "m556_rolling"
ARM_DIRECT = "m556_direct"
DET_LADDER_ARMS: tuple[str, ...] = (
    ARM_DET_BASE,
    ARM_DET_HOME,
    ARM_DET_HOME_LEAGUE,
    ARM_DET_RECENT,
    ARM_DET_FULL,
)
SIM_ARMS: tuple[str, ...] = (
    ARM_HISTORIC,
    ARM_FACT_FE,
    ARM_FACT_SE,
    ARM_FACT_FS,
    ARM_FACT_SS,
    ARM_POISSON,
)
PRIMARY_RMSE_CONTRASTS: tuple[tuple[str, str, str], ...] = (
    # (name, candidate, control) -- expected-personnel mean question
    ("expected_personnel_det_minus_base", ARM_DET_FULL, ARM_DET_BASE),
)
PRIMARY_ENERGY_CONTRASTS: tuple[tuple[str, str, str], ...] = (
    ("skill_sampled_minus_fixed_at_sampled_rot", ARM_FACT_SS, ARM_FACT_FS),
    ("rotation_sampled_minus_expected_at_fixed_skill", ARM_FACT_FS, ARM_FACT_FE),
    ("full_minus_historic568", ARM_FACT_SS, ARM_HISTORIC),
)


def _output_refusal_roots() -> tuple[Path, ...]:
    """Layout-robust refusal roots (#639/#644 pattern): cwd, bil parent, checkout."""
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


def _require_output_outside_repo(output: Path) -> None:
    resolved = output.resolve()
    for root in _output_refusal_roots():
        try:
            resolved.relative_to(root)
        except ValueError:
            continue
        raise SystemExit(f"output must stay outside the repository: {output}")


def _arm_configs(real: RealTalentGame, *, n_draws: int, seed: int) -> dict[str, TalentSimConfig]:
    ctx = real.context
    home_pp = float(ctx["home_pp100"])
    league_pp = float(ctx["league_pp100"])
    recent_h = float(ctx["recent_home_pp100"])
    recent_a = float(ctx["recent_away_pp100"])
    return {
        ARM_HISTORIC: TalentSimConfig(
            n_draws=n_draws,
            seed=seed,
            skill_mode="fixed",
            rotation_mode="sampled",
            rotation_cond_sigma=real.cond_sigma,
        ),
        ARM_FACT_FE: TalentSimConfig(
            n_draws=n_draws,
            seed=seed,
            skill_mode="fixed",
            rotation_mode="expected",
            rotation_cond_sigma=real.cond_sigma,
            home_pp100=home_pp,
            league_pp100=league_pp,
            recent_home_pp100=recent_h,
            recent_away_pp100=recent_a,
        ),
        ARM_FACT_SE: TalentSimConfig(
            n_draws=n_draws,
            seed=seed,
            skill_mode="sampled",
            rotation_mode="expected",
            rotation_cond_sigma=real.cond_sigma,
            home_pp100=home_pp,
            league_pp100=league_pp,
            recent_home_pp100=recent_h,
            recent_away_pp100=recent_a,
        ),
        ARM_FACT_FS: TalentSimConfig(
            n_draws=n_draws,
            seed=seed,
            skill_mode="fixed",
            rotation_mode="sampled",
            rotation_cond_sigma=real.cond_sigma,
            home_pp100=home_pp,
            league_pp100=league_pp,
            recent_home_pp100=recent_h,
            recent_away_pp100=recent_a,
        ),
        ARM_FACT_SS: TalentSimConfig(
            n_draws=n_draws,
            seed=seed,
            skill_mode="sampled",
            rotation_mode="sampled",
            rotation_cond_sigma=real.cond_sigma,
            home_pp100=home_pp,
            league_pp100=league_pp,
            recent_home_pp100=recent_h,
            recent_away_pp100=recent_a,
        ),
    }


def run_evidence(
    *,
    data_root: Path | None,
    talent_export: Path | None,
    output: Path,
    mode: Literal["pilot", "full"] = "pilot",
    games_per_fold: int = 24,
    draws_per_game: int = 1000,
    bootstrap_draws: int = BOOTSTRAP_DRAWS,
    seed: int = TALENT_SEED,
    synthetic_only: bool = False,
    gate_draws: int = 300,
) -> dict[str, Any]:
    if output.exists():
        raise FileExistsError(f"Refusing to overwrite existing evidence: {output}")
    started = time.perf_counter()
    # MCSE gate first (instant): a time-credible projection at too few
    # draws is still not credible (see MIN_DRAWS_PER_GAME rationale).
    require_mcse_credible(int(draws_per_game))
    # STOP RULE gates, before any large run.
    gates = run_identity_gates(n_draws=int(gate_draws), seed=int(seed))
    if not gates["passed"]:
        raise TalentGateError(f"identity/conservation gates failed: {gates['checks']}")
    sec_per_draw = measure_seconds_per_draw(n_draws=200, seed=int(seed))
    if synthetic_only:
        n_games_total = 1
    else:
        n_games_total = int(games_per_fold) * len(DEV_FOLDS)
        if mode == "full" and int(games_per_fold) > FULL_GAMES_PER_FOLD_CAP:
            raise TalentGateError("games_per_fold exceeds one full dev season per fold")
    n_sim_cells = 5  # historic + 4 factorial cells (Poisson/direct are cheap)
    projected = projected_seconds(n_games_total, n_sim_cells, int(draws_per_game), sec_per_draw)
    require_budget_credible(projected, mode=mode)
    budget: dict[str, Any] = {
        "mode": mode,
        "games_per_fold": int(games_per_fold),
        "n_games_total": int(n_games_total),
        "sim_cells_per_game": n_sim_cells,
        "draws_per_game": int(draws_per_game),
        "measured_seconds_per_draw_synthetic": float(sec_per_draw),
        "projected_sim_seconds": float(projected),
        "cap_seconds": PILOT_BUDGET_SECONDS if mode == "pilot" else FULL_BUDGET_SECONDS,
        "draws_per_second_synthetic": float(1.0 / sec_per_draw) if sec_per_draw > 0 else None,
        "worst_case_win_mcse_at_draws": float(worst_case_win_mcse(int(draws_per_game))),
        "max_win_mcse": MAX_WIN_MCSE,
        "min_draws_per_game": MIN_DRAWS_PER_GAME,
    }
    if synthetic_only:
        return _synthetic_evidence(
            gates=gates,
            budget=budget,
            output=output,
            started=started,
            draws_per_game=int(draws_per_game),
            seed=int(seed),
        )
    if data_root is None or talent_export is None:
        raise TalentInputError(
            "--data-root and --talent-export are required unless --synthetic-only"
        )
    data_root = data_root.resolve()
    talent_export = talent_export.resolve()
    talent_by_date, talent_info = load_talent_export(talent_export)
    real_games, load_info = build_real_talent_games(
        data_root=data_root, talent_by_date=talent_by_date, games_per_fold=int(games_per_fold)
    )
    # #556 rolling/direct controls over the same period (checked team logs).
    from bil.models.m12_team import ActualGame, expanding_direct_predictions

    context_rows, _prov = _load_team_context_rows(data_root)
    actual_games: list[ActualGame] = []
    seen_games: dict[str, list[TeamContextRow]] = {}
    for r in context_rows:
        seen_games.setdefault(r.game_id, []).append(r)
    for gid, grows in sorted(seen_games.items()):
        home_rows = [r for r in grows if r.home]
        away_rows = [r for r in grows if not r.home]
        if len(home_rows) != 1 or len(away_rows) != 1:
            continue
        hr, ar = home_rows[0], away_rows[0]
        actual_games.append(
            ActualGame(
                game_id=gid,
                season_start_year=int(hr.season),
                game_date=hr.day,
                home_team_id=hr.team_id,
                away_team_id=ar.team_id,
                home_points_final=float(hr.pts),
                away_points_final=float(ar.pts),
                minutes=float(hr.minutes),
            )
        )
    direct_preds = expanding_direct_predictions(actual_games, eval_seasons=DEV_FOLDS)
    # Per-game seeds (deterministic spawn; CRN across arms at same seed).
    spawn = np.random.SeedSequence(int(seed)).spawn(max(1, len(real_games)))
    game_seeds = [int(child.generate_state(1)[0]) for child in spawn]
    scored_rows: list[ScoredTalentGame] = []
    # Explicit per-arm totals (zeros recorded when computed-zero, rule 1);
    # typed failure detail keys appear only when they occur.
    failures_by_arm: Counter[str] = Counter()
    failure_totals_by_arm: dict[str, int] = {arm: 0 for arm in SIM_ARMS}
    fallbacks_by_arm: dict[str, int] = {arm: 0 for arm in SIM_ARMS}
    per_game_records: list[dict[str, Any]] = []
    draws_by_arm_game: dict[str, list[tuple[FloatArr, FloatArr]]] = {
        arm: [] for arm in (*SIM_ARMS, ARM_POISSON)
    }
    runtime_by_arm: defaultdict[str, float] = defaultdict(float)
    n_draws_attempted = 0
    for idx, real in enumerate(real_games):
        talent_game = real.talent
        game = talent_game.game
        day = talent_game.origin
        assert day is not None and talent_game.season is not None
        scale_actual = regulation_scale(real.actual_ot_periods)
        actual_home_reg = real.actual_home_final * scale_actual
        actual_away_reg = real.actual_away_final * scale_actual
        ctx = real.context
        # Deterministic ladder (analytic, toggled one at a time).
        det_points: dict[str, RegulationGame] = {
            ARM_DET_BASE: deterministic_talent_points(talent_game, use_expected_personnel=False),
            ARM_DET_HOME: deterministic_talent_points(
                talent_game,
                home_pp100=float(ctx["home_pp100"]),
                use_expected_personnel=False,
            ),
            ARM_DET_HOME_LEAGUE: deterministic_talent_points(
                talent_game,
                home_pp100=float(ctx["home_pp100"]),
                league_pp100=float(ctx["league_pp100"]),
                use_expected_personnel=False,
            ),
            ARM_DET_RECENT: deterministic_talent_points(
                talent_game,
                home_pp100=float(ctx["home_pp100"]),
                league_pp100=float(ctx["league_pp100"]),
                recent_home_pp100=float(ctx["recent_home_pp100"]),
                recent_away_pp100=float(ctx["recent_away_pp100"]),
                use_expected_personnel=False,
            ),
            ARM_DET_FULL: deterministic_talent_points(
                talent_game,
                home_pp100=float(ctx["home_pp100"]),
                league_pp100=float(ctx["league_pp100"]),
                recent_home_pp100=float(ctx["recent_home_pp100"]),
                recent_away_pp100=float(ctx["recent_away_pp100"]),
                use_expected_personnel=True,
            ),
        }
        mean_preds: dict[str, tuple[float, float]] = {
            arm: (float(p.home.points), float(p.away.points)) for arm, p in det_points.items()
        }
        win_probs: dict[str, float] = {}
        draws_map: dict[str, tuple[FloatArr, FloatArr]] = {}
        game_seed = game_seeds[idx]
        # Poisson control around det_base (cheap; CRN seed per game).
        ph, pa = poisson_draws(
            mean_preds[ARM_DET_BASE][0],
            mean_preds[ARM_DET_BASE][1],
            int(draws_per_game),
            game_seed + 777,
        )
        draws_map[ARM_POISSON] = (ph, pa)
        win_probs[ARM_POISSON] = float(np.mean(ph > pa) + 0.5 * np.mean(ph == pa))
        mean_preds[ARM_POISSON] = (float(np.mean(ph)), float(np.mean(pa)))
        draws_by_arm_game[ARM_POISSON].append((ph, pa))
        # Simulator cells.
        configs = _arm_configs(real, n_draws=int(draws_per_game), seed=game_seed)
        empty_talent = replace(
            talent_game,
            game=replace(game, home_effects={}, away_effects={}),
        )
        decomp_means_fs: dict[str, float] | None = None
        for arm, cfg in configs.items():
            n_draws_attempted += int(draws_per_game)
            t_arm = time.perf_counter()
            use_talent = empty_talent if arm == ARM_HISTORIC else talent_game
            try:
                result = simulate_talent_games(use_talent, real.attrib, cfg)
                runtime_by_arm[arm] += result.runtime_seconds
                failure_totals_by_arm[arm] += int(result.n_failed)
                for name, count in result.failure_counts:
                    failures_by_arm[f"{arm}:{name}"] += int(count)
                if result.rotation_fallback_expected:
                    fallbacks_by_arm[arm] += int(result.rotation_fallback_expected)
                if arm == ARM_FACT_FS and result.draws:
                    decomp_means_fs = {
                        "mean_expected_home_off": float(
                            np.mean([d.home.expected_off for d in result.draws])
                        ),
                        "mean_draw_home_off": float(
                            np.mean([d.home.draw_off for d in result.draws])
                        ),
                        "mean_expected_away_off": float(
                            np.mean([d.away.expected_off for d in result.draws])
                        ),
                        "mean_draw_away_off": float(
                            np.mean([d.away.draw_off for d in result.draws])
                        ),
                    }
                dh, da = result.arrays_regulation()
            except TalentSimError:
                # Preserved fallback: labelled Poisson around det-full mean.
                fallbacks_by_arm[arm] += 1
                failure_totals_by_arm[arm] += int(draws_per_game)
                failures_by_arm[f"{arm}:all_failed_fallback_poisson"] += 1
                runtime_by_arm[arm] += time.perf_counter() - t_arm
                dh, da = poisson_draws(
                    mean_preds[ARM_DET_FULL][0],
                    mean_preds[ARM_DET_FULL][1],
                    int(draws_per_game),
                    game_seed + 999,
                )
            draws_map[arm] = (dh, da)
            mean_preds[arm] = (float(np.mean(dh)), float(np.mean(da)))
            win_probs[arm] = float(np.mean(dh > da) + 0.5 * np.mean(dh == da))
            draws_by_arm_game[arm].append((dh, da))
        # #556 rolling/direct controls (mean-only; frozen-sigma distribution).
        direct = direct_preds.get(game.game_id)
        if direct is not None:
            mean_preds[ARM_ROLLING] = (
                float(direct.rolling_home_points),
                float(direct.rolling_away_points),
            )
            mean_preds[ARM_DIRECT] = (float(direct.home_points), float(direct.away_points))
        for arm in DET_LADDER_ARMS:
            mh, ma = mean_preds[arm]
            win_probs[arm] = gaussian_win_prob(mh - ma)
        if direct is not None:
            win_probs[ARM_ROLLING] = gaussian_win_prob(
                mean_preds[ARM_ROLLING][0] - mean_preds[ARM_ROLLING][1]
            )
            win_probs[ARM_DIRECT] = gaussian_win_prob(
                mean_preds[ARM_DIRECT][0] - mean_preds[ARM_DIRECT][1]
            )
        scored_rows.append(
            ScoredTalentGame(
                game_id=game.game_id,
                season=int(talent_game.season),
                day=day,
                actual_home_reg=float(actual_home_reg),
                actual_away_reg=float(actual_away_reg),
                mean_preds=mean_preds,
                win_probs=win_probs,
                draws=draws_map,
            )
        )
        per_game_records.append(
            {
                "game_id": game.game_id,
                "season": int(talent_game.season),
                "day": day.isoformat(),
                "rating_origin_home": real.rating_origin_home.isoformat()
                if real.rating_origin_home
                else None,
                "rating_origin_away": real.rating_origin_away.isoformat()
                if real.rating_origin_away
                else None,
                "fallback0_home_players": int(real.fallback_counts["home_fallback0_players"]),
                "fallback0_away_players": int(real.fallback_counts["away_fallback0_players"]),
                "fallback0_status": "computed",
                "fact_fixed_sampled_mean_expected_home_off_pp100": (
                    decomp_means_fs["mean_expected_home_off"] if decomp_means_fs else None
                ),
                "fact_fixed_sampled_mean_draw_home_off_pp100": (
                    decomp_means_fs["mean_draw_home_off"] if decomp_means_fs else None
                ),
                "fact_fixed_sampled_mean_expected_away_off_pp100": (
                    decomp_means_fs["mean_expected_away_off"] if decomp_means_fs else None
                ),
                "fact_fixed_sampled_mean_draw_away_off_pp100": (
                    decomp_means_fs["mean_draw_away_off"] if decomp_means_fs else None
                ),
                "note": (
                    "mean E/W from fact_fixed_sampled draws; sampled draws are centred on "
                    "reference R by the #567 sampler, so mean(W) ≈ R-T cancels most of E (B1)"
                ),
            }
        )
    runtime_total = time.perf_counter() - started
    budget["actual_sim_seconds"] = float(sum(runtime_by_arm.values()))
    budget["actual_total_seconds"] = float(runtime_total)
    budget["actual_draws_attempted"] = int(n_draws_attempted)
    budget["actual_draws_per_second"] = (
        float(n_draws_attempted / sum(runtime_by_arm.values()))
        if sum(runtime_by_arm.values()) > 0
        else None
    )
    budget["runtime_by_arm_seconds"] = dict(runtime_by_arm)
    actual_sec_per_draw = (
        float(sum(runtime_by_arm.values())) / max(1, int(n_draws_attempted))
        if sum(runtime_by_arm.values()) > 0
        else None
    )
    budget["bounded_expansion_plan"] = {
        "pilot_draws_per_game": int(draws_per_game),
        "full_dev_games": 2460,
        "full_projection_seconds_at_synthetic_throughput": float(
            projected_seconds(2460, n_sim_cells, int(draws_per_game), sec_per_draw)
        ),
        "full_projection_seconds_at_actual_throughput": (
            float(projected_seconds(2460, n_sim_cells, int(draws_per_game), actual_sec_per_draw))
            if actual_sec_per_draw
            else None
        ),
        "throughput_derivation": (
            "synthetic throughput = pre-run measure_seconds_per_draw (200 synthetic draws); "
            "actual throughput = this run's sim seconds / draws attempted; both stated, "
            "conclusion (full run refused) unchanged under either"
        ),
        "stop_rule": (
            "pilot is diagnostic only; a full run requires the identity gates, "
            "the MCSE gate (>=625 draws/game), a credible projection under "
            "FULL_BUDGET_SECONDS and all decision-rule-2 gates before any "
            "advancement claim"
        ),
    }
    gaussian_arms = (*DET_LADDER_ARMS, ARM_ROLLING, ARM_DIRECT)
    mc_summary = mc_error_summary(draws_by_arm_game)
    # Scoring per scope + Holm (declared families, within scope like #637/#644).
    from bil.evaluation.m12_panels import holm_family, paired_bootstrap

    def scope_block(rows: Sequence[ScoredTalentGame]) -> dict[str, Any]:
        block_scores = score_arms(rows, gaussian_arms=gaussian_arms)
        contrasts_rmse: dict[str, Any] = {}
        for name, cand, ctrl in PRIMARY_RMSE_CONTRASTS:
            present = [r for r in rows if cand in r.mean_preds and ctrl in r.mean_preds]
            if len(present) < 2:
                contrasts_rmse[name] = {"n_paired": len(present), "week": None, "game": None}
                continue
            cy = np.array([r.actual_margin for r in present], dtype=np.float64)
            cc = np.array(
                [r.mean_preds[cand][0] - r.mean_preds[cand][1] for r in present], dtype=np.float64
            )
            ct = np.array(
                [r.mean_preds[ctrl][0] - r.mean_preds[ctrl][1] for r in present], dtype=np.float64
            )
            cw = np.array([r.week_monday_ord for r in present], dtype=np.int64)
            contrasts_rmse[name] = {
                "n_paired": len(present),
                "week": paired_bootstrap(
                    cy, cc, ct, cw, draws=int(bootstrap_draws), seed=BOOTSTRAP_SEED, cluster="week"
                )
                if len(set(cw.tolist())) >= 2
                else None,
                "game": paired_bootstrap(
                    cy, cc, ct, cw, draws=int(bootstrap_draws), seed=BOOTSTRAP_SEED, cluster="game"
                )
                if len(present) >= 2
                else None,
            }
        contrasts_energy: dict[str, Any] = {}
        for name, cand, ctrl in PRIMARY_ENERGY_CONTRASTS:
            pairs = [
                r
                for r in rows
                if (per_game_losses(r, cand) or {}).get("energy") is not None
                and (per_game_losses(r, ctrl) or {}).get("energy") is not None
            ]
            if len(pairs) < 2:
                contrasts_energy[name] = {"n_paired": len(pairs), "week": None, "game": None}
                continue
            cand_e = np.array([per_game_losses(r, cand)["energy"] for r in pairs], dtype=np.float64)  # type: ignore[index]
            ctrl_e = np.array([per_game_losses(r, ctrl)["energy"] for r in pairs], dtype=np.float64)  # type: ignore[index]
            cw_list = [r.week_monday_ord for r in pairs]
            contrasts_energy[name] = {
                "n_paired": len(pairs),
                "week": paired_loss_bootstrap(
                    cand_e,
                    ctrl_e,
                    cw_list,
                    draws=int(bootstrap_draws),
                    seed=BOOTSTRAP_SEED,
                    cluster="week",
                )
                if len(set(cw_list)) >= 2
                else None,
                "game": paired_loss_bootstrap(
                    cand_e,
                    ctrl_e,
                    cw_list,
                    draws=int(bootstrap_draws),
                    seed=BOOTSTRAP_SEED,
                    cluster="game",
                ),
            }
        pvals: dict[str, float | None] = {}
        for name, con in contrasts_rmse.items():
            pvals[f"rmse:{name}"] = con["week"]["p_two_sided"] if con.get("week") else None
        for name, con in contrasts_energy.items():
            pvals[f"energy:{name}"] = con["week"]["p_two_sided"] if con.get("week") else None
        return {
            "n_games": len(rows),
            "n_weeks": len({r.week_monday_ord for r in rows}),
            "arms": block_scores,
            "contrasts_rmse_primary": contrasts_rmse,
            "contrasts_energy_primary": contrasts_energy,
            "holm_week_within_scope": holm_family(pvals),
            "holm_family_size": len([p for p in pvals.values() if p is not None]),
        }

    scopes: dict[str, Any] = {}
    for fold in DEV_FOLDS:
        scopes[str(fold)] = scope_block([r for r in scored_rows if r.season == fold])
    scopes["pooled"] = scope_block(scored_rows)

    # B1 diagnostic: sampled draws are centred on R, so mean(W) cancels E.
    def _diag(side: str) -> dict[str, float | None]:
        es = [
            r[f"fact_fixed_sampled_mean_expected_{side}_off_pp100"]
            for r in per_game_records
            if r[f"fact_fixed_sampled_mean_expected_{side}_off_pp100"] is not None
        ]
        ws = [
            r[f"fact_fixed_sampled_mean_draw_{side}_off_pp100"]
            for r in per_game_records
            if r[f"fact_fixed_sampled_mean_draw_{side}_off_pp100"] is not None
        ]
        if len(es) < 2 or len(es) != len(ws):
            return {
                "n_games": None,
                "corr_expected_mean_draw": None,
                "mean_abs_expected": None,
                "mean_abs_expected_plus_draw": None,
            }
        e_arr = np.asarray(es, dtype=np.float64)
        w_arr = np.asarray(ws, dtype=np.float64)
        corr = float(np.corrcoef(e_arr, w_arr)[0, 1]) if float(np.std(e_arr)) > 0 else None
        return {
            "n_games": float(len(es)),
            "corr_expected_mean_draw": corr,
            "mean_abs_expected": float(np.mean(np.abs(e_arr))),
            "mean_abs_expected_plus_draw": float(np.mean(np.abs(e_arr + w_arr))),
        }

    cancellation_diagnostic = {
        "home_off": _diag("home"),
        "away_off": _diag("away"),
        "definition": (
            "per-game mean expected shift E and draw shift W (fact_fixed_sampled "
            "decompositions); sampled #567 draws centre on reference R, so "
            "mean(W) ≈ R-T cancels most of E (B1)"
        ),
    }
    # Safety slice (diagnostic): top half by |det-full - det-recent| margin
    # shift (personnel-shift magnitude); relative RMSE harm vs det_base.
    safety_info: dict[str, Any] = {
        "definition": "top half by |det_full margin - det_recent margin| (personnel-shift magnitude), pooled"
    }
    safety_rel_harm: float | None = None
    if scored_rows:
        shifts = np.array(
            [
                abs(
                    (r.mean_preds[ARM_DET_FULL][0] - r.mean_preds[ARM_DET_FULL][1])
                    - (r.mean_preds[ARM_DET_RECENT][0] - r.mean_preds[ARM_DET_RECENT][1])
                )
                for r in scored_rows
            ],
            dtype=np.float64,
        )
        threshold = float(np.median(shifts))
        slice_rows = [r for r, s in zip(scored_rows, shifts, strict=True) if s >= threshold]
        if len(slice_rows) >= 5:

            def _rmse(rows_: Sequence[ScoredTalentGame], arm: str) -> float:
                errs = np.array(
                    [
                        (r.mean_preds[arm][0] - r.mean_preds[arm][1]) - r.actual_margin
                        for r in rows_
                    ],
                    dtype=np.float64,
                )
                return float(np.sqrt(np.mean(errs**2)))

            base_rmse_slice = _rmse(slice_rows, ARM_DET_BASE)
            full_rmse_slice = _rmse(slice_rows, ARM_DET_FULL)
            if base_rmse_slice > 0:
                safety_rel_harm = float((full_rmse_slice - base_rmse_slice) / base_rmse_slice)
            safety_info.update(
                {
                    "n_games": len(slice_rows),
                    "threshold_pp100_margin_points": threshold,
                    "det_base_rmse": base_rmse_slice,
                    "det_full_rmse": full_rmse_slice,
                    "relative_harm": safety_rel_harm,
                }
            )
    n_expected_dev = 2460
    coverage_fraction = len(scored_rows) / n_expected_dev if n_expected_dev else 0.0
    pooled_contrast = scopes["pooled"]["contrasts_rmse_primary"][PRIMARY_RMSE_CONTRASTS[0][0]]
    pooled_week = pooled_contrast.get("week") if isinstance(pooled_contrast, dict) else None
    pooled_upper = (
        float(pooled_week["ci95"][1]) if pooled_week and pooled_week.get("ci95") else None
    )
    fold_deltas: dict[int, float | None] = {}
    for fold in DEV_FOLDS:
        con = scopes[str(fold)]["contrasts_rmse_primary"][PRIMARY_RMSE_CONTRASTS[0][0]]
        src = con.get("week") or con.get("game") or {}
        fold_deltas[fold] = float(src["delta_rmse"]) if src.get("delta_rmse") is not None else None
    pooled_holm = scopes["pooled"]["holm_week_within_scope"].get(
        f"rmse:{PRIMARY_RMSE_CONTRASTS[0][0]}", {}
    )
    verdict = build_verdict_645(
        pooled_week_ci95_upper=pooled_upper,
        fold_delta_rmse=fold_deltas,
        pooled_holm_reject=bool(pooled_holm.get("reject05", False)),
        safety_rel_harm=safety_rel_harm,
        coverage_fraction=float(coverage_fraction),
        weeks_by_fold={fold: int(scopes[str(fold)]["n_weeks"]) for fold in DEV_FOLDS},
    )
    verdict["note"] = (
        "pilot diagnostic only; ten-arm is diagnostic_only on dev folds "
        "(#637 dev-tuned) and excluded from Holm; no claim on old "
        "40/300-game slices; independent reproduction still required"
    )
    evidence: dict[str, Any] = {
        "version": VERSION,
        "issue": "#645",
        "evidence_label": EVIDENCE_LABEL,
        "mode": mode,
        "runtime_seconds": float(runtime_total),
        "peak_rss_mib": _peak_mb(),
        "module_sha256": _sha256_file(Path(__file__)),
        "gates": gates,
        "budget": budget,
        "talent_export": talent_info,
        "load": load_info,
        "panel": {
            "n_games_scored": len(scored_rows),
            "n_expected_dev_games": n_expected_dev,
            "paired_coverage_fraction_pilot": float(coverage_fraction),
            "failure_counts_by_arm": dict(failures_by_arm),
            "failure_totals_by_arm": dict(failure_totals_by_arm),
            "fallback_counts_by_arm": dict(fallbacks_by_arm),
            "fallback0_players_home_total": int(
                sum(int(r["fallback0_home_players"]) for r in per_game_records)
            ),
            "fallback0_players_away_total": int(
                sum(int(r["fallback0_away_players"]) for r in per_game_records)
            ),
            "fallback0_status": "computed (explicit zeros recorded per game; see per_game)",
            "expected_draw_cancellation_diagnostic": cancellation_diagnostic,
            "mc_error": mc_summary,
        },
        "per_game": per_game_records,
        "safety_slice": safety_info,
        "energy_score_definition": ENERGY_SCORE_DEFINITION,
        "frozen_sigma_margin": FROZEN_SIGMA_MARGIN,
        "ten_arm_control": {
            "status": "diagnostic_only",
            "eligible": False,
            "scored": False,
            "reason": "full ten-arm is dev-tuned/diagnostic on dev folds per #637 eligibility; "
            "frozen #536 fixture covers exposed Gold/Silver stress only (not run here)",
            "excluded_from_holm": True,
        },
        "gold_silver_stress": {
            "status": "not_run",
            "reason": "exposed post-selection stress only; pilot gate already withholds advancement",
        },
        "scores": scopes,
        "primary_family": {
            "rmse": [c[0] for c in PRIMARY_RMSE_CONTRASTS],
            "energy": [c[0] for c in PRIMARY_ENERGY_CONTRASTS],
            "holm": "within-scope families (fold 2021, fold 2022, pooled), each over the declared contrasts; diagnostic arms excluded",
            "bootstrap": f"{int(bootstrap_draws)} Mon-Sun ET week resamples seed {BOOTSTRAP_SEED} + whole-game sensitivity",
        },
        "verdict": verdict,
        "limitations": [
            "B1 (sampler centring): sampled-rotation draws centre on reference R, not today T, so mean draw shift W ≈ R-T cancels most of expected shift E; the rotation sampled-minus-expected contrast therefore confounds mean removal with rotation noise and is not an after-mean-fixed test (see panel.expected_draw_cancellation_diagnostic)",
            "B1 (context confound): full-minus-historic also adds the context ladder (home/league/recent) that historic568_empty_effects lacks; the 2022-fold Holm rejection for that contrast is NOT attributable to talent/rotation uncertainty alone",
            "only the skill contrast (sampled vs fixed skill, both sampled rotation) holds the mean fixed, and even it is structurally small (talent term weighted by D-R); a genuine after-mean-fixed rotation test needs T-centred draws or a historic+context arm (follow-up, not this run)",
            "small-cluster caveat: percentile week bootstrap uses 23 clusters per fold (46 pooled); intervals at 23 clusters are optimistic and should be read as lower bounds on uncertainty",
            "peak RSS units are platform-corrected MiB (darwin bytes, linux KiB)",
            "pilot subset (not full schedule): coverage/weeks gates withhold by construction",
            "context increments (home/league/recent) are frozen-formula diagnostics, unadjusted secondary",
            "event rates are #555 frozen priors mode via the #568 loader (labelled); walk-forward events were not loaded",
            "sampler rotations are built on the #644/#545 panel pool; pure39-only players enter the expected shift but never a sampled draw",
            "expected-rotation cells use integerised today minutes (rounding <=0.5 min/player, realised minutes used in decomposition)",
            "talent is the #641 FT-aware export arm (retained-v1 verdict, FT-v1 delta nil); context-free matched ratings, no #607 head, no #223 offset",
            "attribution shares come from #641 skill columns, not #558/#559 recent profiles (game scores unaffected; player lines are reconciliation checks here)",
            "deterministic/rolling/direct distributions use the frozen 13.595 sigma (labelled, not refit); total coverage/energy undefined for those arms",
        ],
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    payload = (json.dumps(evidence, indent=2, sort_keys=True, allow_nan=False) + "\n").encode()
    with output.open("xb") as handle:
        handle.write(payload)
    evidence["output"] = str(output)
    evidence["output_sha256"] = hashlib.sha256(payload).hexdigest()
    return evidence


def _synthetic_evidence(
    *,
    gates: Mapping[str, Any],
    budget: Mapping[str, Any],
    output: Path,
    started: float,
    draws_per_game: int,
    seed: int,
) -> dict[str, Any]:
    talent = synthetic_talent_game()
    attrib = synthetic_attribution(talent.game)
    configs = {
        ARM_FACT_FE: TalentSimConfig(
            n_draws=draws_per_game, seed=seed, skill_mode="fixed", rotation_mode="expected"
        ),
        ARM_FACT_FS: TalentSimConfig(
            n_draws=draws_per_game, seed=seed, skill_mode="fixed", rotation_mode="sampled"
        ),
        ARM_FACT_SE: TalentSimConfig(
            n_draws=draws_per_game, seed=seed, skill_mode="sampled", rotation_mode="expected"
        ),
        ARM_FACT_SS: TalentSimConfig(
            n_draws=draws_per_game, seed=seed, skill_mode="sampled", rotation_mode="sampled"
        ),
        ARM_HISTORIC: TalentSimConfig(
            n_draws=draws_per_game, seed=seed, skill_mode="fixed", rotation_mode="sampled"
        ),
    }
    empty_talent = replace(talent, game=replace(talent.game, home_effects={}, away_effects={}))
    arms_out: dict[str, Any] = {}
    failures: dict[str, Any] = {}
    for arm, cfg in configs.items():
        use = empty_talent if arm == ARM_HISTORIC else talent
        result = simulate_talent_games(use, attrib, cfg)
        home, away = result.arrays_regulation()
        arms_out[arm] = {
            "home_mean_reg": float(np.mean(home)),
            "away_mean_reg": float(np.mean(away)),
            "margin_mean_reg": float(np.mean(home - away)),
            "win_prob_home": float(np.mean(home > away)),
            "energy_vs_deterministic": energy_score(
                home,
                away,
                float(deterministic_game(talent.game).home.points),
                float(deterministic_game(talent.game).away.points),
            ),
        }
        failures[arm] = {
            "n_failed": int(result.n_failed),
            "failure_counts": dict(result.failure_counts),
            "rotation_fallback_expected": int(result.rotation_fallback_expected),
        }
    evidence: dict[str, Any] = {
        "version": VERSION,
        "issue": "#645",
        "evidence_label": "synthetic_only_no_real_claim",
        "synthetic_only": True,
        "runtime_seconds": float(time.perf_counter() - started),
        "module_sha256": _sha256_file(Path(__file__)),
        "gates": dict(gates),
        "budget": dict(budget),
        "synthetic_arms": arms_out,
        "synthetic_failures": failures,
        "panel": {
            "failure_totals_by_arm": {arm: int(failures[arm]["n_failed"]) for arm in SIM_ARMS[:5]},
            "fallback_counts_by_arm": {
                arm: int(failures[arm]["rotation_fallback_expected"]) for arm in SIM_ARMS[:5]
            },
            "fallback0_status": "not_computed_synthetic_fixture_no_export_join",
        },
        "per_game": [
            {
                "game_id": talent.game.game_id,
                "season": None,
                "day": None,
                "rating_origin_home": None,
                "rating_origin_away": None,
                "fallback0_home_players": None,
                "fallback0_away_players": None,
                "fallback0_status": "not_computed_synthetic_fixture_no_export_join",
            }
        ],
        "verdict": {
            "label": "synthetic_only_no_advancement",
            "reasons": ["synthetic smoke only; no real-data claim"],
        },
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    payload = (json.dumps(evidence, indent=2, sort_keys=True, allow_nan=False) + "\n").encode()
    with output.open("xb") as handle:
        handle.write(payload)
    evidence["output"] = str(output)
    evidence["output_sha256"] = hashlib.sha256(payload).hexdigest()
    return evidence


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="M12 talent simulator evidence (#645)")
    parser.add_argument("--data-root", type=Path, default=None)
    parser.add_argument("--talent-export", type=Path, default=None)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--mode", choices=("pilot", "full"), default="pilot")
    parser.add_argument("--games-per-fold", type=int, default=24)
    parser.add_argument("--draws-per-game", type=int, default=1000)
    parser.add_argument("--bootstrap-draws", type=int, default=BOOTSTRAP_DRAWS)
    parser.add_argument("--seed", type=int, default=TALENT_SEED)
    parser.add_argument("--synthetic-only", action="store_true")
    args = parser.parse_args(argv)
    # Fail fast on output location before any input loading (#639/#644 pattern).
    _require_output_outside_repo(args.output)
    if args.output.exists():
        raise FileExistsError(f"Refusing to overwrite existing evidence: {args.output}")
    out = run_evidence(
        data_root=args.data_root,
        talent_export=args.talent_export,
        output=args.output,
        mode=str(args.mode),  # type: ignore[arg-type]
        games_per_fold=int(args.games_per_fold),
        draws_per_game=int(args.draws_per_game),
        bootstrap_draws=int(args.bootstrap_draws),
        seed=int(args.seed),
        synthetic_only=bool(args.synthetic_only),
    )
    print(json.dumps({"output": out["output"], "output_sha256": out["output_sha256"]}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
