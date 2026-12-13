"""Issue #567 (M12.8.1): sample feasible joint rotations from #545 inputs.

This module turns per-player #545 availability/conditional-minutes point
estimates into coherent joint game scenarios. It modifies no #545/#170/#544
file; it imports the #545 panel/estimator APIs read-only:

* ``bil.models.availability_calibration.estimate`` (history arm: frozen
  ``P(play)=(apps+1)/(G+2)``, ``P(start|play)=(starts+1)/(pos_apps+3)``,
  conditional minutes ``(sum(active norm)+32)/(apps+2)``; ``PointEstimate``
  exposes ``p_play``, ``p_start_given_play``, ``p_start`` and
  ``cond_minutes`` with ``expected_minutes = p_play*cond_minutes``),
* ``train_stats`` / ``TrainStats`` (train base rates incl. the league active
  conditional mean used by the #545 absence variant),
* ``conditional_interval_quantiles`` (pooled train-residual 80/90% quantiles
  of ``y_minutes_norm - cond_minutes`` on played train rows),
* ``HistoryIndex.candidate_pool`` / ``build_historical_panel`` (historical
  recent-team proxy pool, basis ``historical_proxy_recent_team``) and
  ``build_snapshot_panel`` (``#539`` snapshot members, bases
  ``verified_roster_strict`` / ``retrospective_scenario``) as the two roster
  eligibility sources,
* ``normalize_minutes`` (regulation normalization ``min*48/(48+5*OT)``).

Sampler construction (one exact-feasible method, frozen here)
-------------------------------------------------------------
Active set / starters -- ``starter_first`` (default):

1. Starter inclusion targets ``pi_i`` are a water-filled proportional
   allocation of ``P(start)_i`` capped at ``P(play)_i`` (a starter necessarily
   plays) with ``sum(pi) = 5``. If fewer than five players have
   ``P(start) > 0``, or their ``P(play)`` caps sum below five, the input is
   impossible and a typed :class:`InfeasibleRosterError` is raised before any
   draw -- players are never invented.
2. The five starters are drawn by systematic PPS sampling: interval lengths
   ``pi_i`` (randomly permuted each draw) on a length-5 line, five equally
   spaced points at a uniform offset. Each player's starter inclusion
   probability is exactly ``pi_i`` (``pi_i <= 1`` by the cap) and exactly five
   distinct starters are selected. Dependence: fixed-size negative
   correlation among starters induced by the systematic design.
3. Non-starters are active independently with bench probability
   ``q_i = (P(play)_i - pi_i) / (1 - pi_i)`` (0 when ``pi_i = 1``). This is the
   correct conditional ``P(play | not starting)`` under the starter marginal
   ``pi_i``; using the unconditional ``P(play)`` here would double-count the
   starter probability. Marginal ``P(play)`` is therefore reproduced exactly
   (before conditional-minutes feasibility conditioning, which is counted as
   rejections). Confirmed-out players (``P(play)=0`` hard) have ``pi=q=0``.

Alternative ``independent`` mode (baseline): independent
Bernoulli(``P(play)``) actives, then exactly five starters among actives by
Efraimidis-Spirakis weighted sampling without replacement with weights
``P(start)``. Draws with fewer than five actives (or fewer than five
startable actives) are rejected and counted.

Conditional minutes (frozen form, stated exactly): for each active player a
raw conditional draw is ``Normal(cond_minutes_i, sigma_i)`` clipped to
``[0.5, 48]`` regulation minutes, where ``sigma_i`` is the player's
``cond_sd`` if supplied, else the config sigma, else
:data:`DEFAULT_CONDITIONAL_SIGMA`. The real-data CLI derives the config
sigma from #545 train residuals: ``sigma = (q95 - q05) / (2*1.6448536)`` of
the pooled 90% residual interval (the sigma of a normal matching that
interval), falling back to the frozen default only in synthetic-only mode.

Joint minutes projection: integer targets are allocated proportionally to the
clipped conditional draws, capped per player (``48+5*OT`` game-length cap,
scenario minutes limit floored to integer minutes, and a non-starter cap of
``total_slices-1`` because the opening slice is the starter set), with a
one-minute minimum per active player, summing to exactly
``240 + 25*OT_periods`` team minutes. Capped proportional allocation is
water-filled (continuous), then largest-remainder rounded to integers
respecting caps.

Lineup construction (exact feasibility): minute-by-minute over
``48 + 5*OT`` one-minute slices. Slice 0 is exactly the starter set. For each
later slice, players whose remaining target exceeds the slices remaining
after the current one are forced in (provably at most five of them), and the
remaining slots are filled by weighted sampling without replacement with
weights equal to remaining target minutes. Invariant maintained per slice:
``remaining_i <= slices_remaining_including_current`` for every player and
the remaining sum equals ``5 * slices_remaining``; hence a feasible
completion always exists and the construction ends with every target met.
Five distinct eligible players are on court in every slice.

Overtime: ``ot_periods`` is drawn as 1 with probability ``ot_probability``
(else 0) unless ``fixed_ot_periods`` overrides it for a scenario. Each OT
period adds five one-minute slices / 25 team minutes under the same
five-distinct rule. :data:`DEFAULT_OT_PROBABILITY` is an assumed historical
OT rate (~6%, labelled); the real-data CLI replaces it with the measured
2023-24 train-season OT rate and records it in the evidence.

Infeasible draws (active set too small in ``independent`` mode, or active
caps summing below the team total, etc.) are rejected and counted with a
reason; each requested slot is retried up to ``max_attempts_per_draw`` times
and then recorded as an infeasible slot. Players are never invented.

Deterministic control: raw #545 expectations ``P(play)*cond`` are reported
unnormalized, alongside a #170-style proportional renormalization of those
raw expectations to 240 (plain proportional scaling, no caps -- the #170
``_scale`` rule). The sampler, not the control, owns the joint conditioning.

Late-clock information: inputs are taken as given at the registered origin
(the #545 T-30 panel basis). No post-origin/starter-receipt fields are read;
``later_starter_t30_arm`` in #545 remains an explicit zero-row arm.

Importing this module performs no filesystem access; all data loading lives
behind explicit functions / the CLI below and imports its heavy deps lazily.
"""

from __future__ import annotations

import argparse
import bisect
import json
import math
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np
from numpy.typing import NDArray

from bil.models.availability_calibration import (
    ARM_HISTORY,
    BASIS_HISTORICAL,
    BASIS_SCENARIO,
    BASIS_STRICT,
    CalibrationRow,
    PointEstimate,
    TrainStats,
    conditional_interval_quantiles,
    estimate,
    normalize_minutes,
)

if TYPE_CHECKING:
    pass

VERSION = "m12-rotations-issue-567-v1"
REGULATION_TEAM_MINUTES = 240.0
REGULATION_SLICES = 48
OT_TEAM_MINUTES = 25.0
OT_SLICES = 5
STARTERS_PER_SIDE = 5
MIN_MINUTES_PER_ACTIVE = 1
_COND_CLIP_LOW = 0.5
_COND_CLIP_HIGH_REGULATION = 48.0
_Z90 = 1.6448536269514722

#: Assumed historical overtime rate (labelled assumption; the real CLI
#: substitutes the measured 2023-24 train-season rate).
DEFAULT_OT_PROBABILITY = 0.06
#: Frozen fallback conditional-minutes sigma when no #545 train residuals
#: are supplied (synthetic-only mode). The real CLI derives sigma from the
#: #545 pooled 90% train-residual interval instead.
DEFAULT_CONDITIONAL_SIGMA = 6.0

BASIS_SYNTHETIC = "synthetic_fixture"
KNOWN_BASES = frozenset({BASIS_HISTORICAL, BASIS_STRICT, BASIS_SCENARIO, BASIS_SYNTHETIC})

ACTIVE_MODE_STARTER_FIRST = "starter_first"
ACTIVE_MODE_INDEPENDENT = "independent"
ACTIVE_MODES = (ACTIVE_MODE_STARTER_FIRST, ACTIVE_MODE_INDEPENDENT)


class RotationError(ValueError):
    """Base for all #567 rotation input/invariant errors (a ValueError)."""


class RotationInputError(RotationError):
    """Contradictory or out-of-range rotation inputs."""


class InfeasibleRosterError(RotationError):
    """The roster cannot field five distinct eligible players / starters."""


class RotationInvariantError(RotationError):
    """A produced draw violates a rotation invariant."""


def _check_probability(name: str, value: float) -> float:
    value = float(value)
    if not math.isfinite(value) or not 0.0 <= value <= 1.0:
        raise RotationInputError(f"{name} must be finite and lie in [0, 1], got {value!r}")
    return value


def _check_nonnegative_finite(name: str, value: float) -> float:
    value = float(value)
    if not math.isfinite(value) or value < 0.0:
        raise RotationInputError(f"{name} must be finite and nonnegative, got {value!r}")
    return value


# --- inputs --------------------------------------------------------------------


@dataclass(frozen=True)
class PlayerInput:
    """One eligible player's sampler inputs for one team-game.

    ``p_start`` is derived, never supplied: ``p_play * p_start_given_play``
    (the #545 product invariant). ``minutes_limit`` is a total raw-minutes
    cap for the draw (regulation + OT), floored to integer minutes by the
    sampler's one-minute slice construction. ``confirmed_out`` is a hard
    gate: it requires ``p_play == 0`` and the player never appears.
    """

    player_id: int
    p_play: float
    p_start_given_play: float
    cond_minutes: float
    cond_sd: float | None = None
    minutes_limit: float | None = None
    confirmed_out: bool = False

    def __post_init__(self) -> None:
        if isinstance(self.player_id, bool) or not isinstance(self.player_id, int):
            raise RotationInputError("player_id must be an int")
        if self.player_id <= 0:
            raise RotationInputError("player_id must be positive")
        object.__setattr__(self, "p_play", _check_probability("p_play", self.p_play))
        object.__setattr__(
            self,
            "p_start_given_play",
            _check_probability("p_start_given_play", self.p_start_given_play),
        )
        object.__setattr__(
            self, "cond_minutes", _check_nonnegative_finite("cond_minutes", self.cond_minutes)
        )
        if self.cond_sd is not None:
            object.__setattr__(self, "cond_sd", _check_nonnegative_finite("cond_sd", self.cond_sd))
        if self.minutes_limit is not None:
            object.__setattr__(
                self,
                "minutes_limit",
                _check_nonnegative_finite("minutes_limit", self.minutes_limit),
            )
        if not isinstance(self.confirmed_out, bool):
            raise RotationInputError("confirmed_out must be a bool")

    @property
    def p_start(self) -> float:
        return self.p_play * self.p_start_given_play

    @property
    def expected_minutes(self) -> float:
        return self.p_play * self.cond_minutes


def _items_tuple(
    name: str, value: Mapping[int, float] | Sequence[tuple[int, float]] | None
) -> tuple[tuple[int, float], ...] | None:
    if value is None:
        return None
    items = value.items() if isinstance(value, Mapping) else value
    out: list[tuple[int, float]] = []
    seen: set[int] = set()
    for player, minutes in items:
        player = int(player)
        minutes = _check_nonnegative_finite(name, float(minutes))
        if player in seen:
            raise RotationInputError(f"duplicate player {player} in {name}")
        seen.add(player)
        out.append((player, minutes))
    return tuple(sorted(out))


@dataclass(frozen=True)
class TeamGameInput:
    """One team-game: eligible roster inputs plus optional realized labels."""

    game_id: str
    team_id: str
    players: tuple[PlayerInput, ...]
    season_start: int | None = None
    game_date: date | None = None
    basis: str = BASIS_SYNTHETIC
    ot_periods_realized: int | None = None
    realized_minutes_norm: tuple[tuple[int, float], ...] | None = None
    realized_minutes_raw: tuple[tuple[int, float], ...] | None = None

    def __post_init__(self) -> None:
        if not str(self.game_id).strip() or not str(self.team_id).strip():
            raise RotationInputError("game_id and team_id must be nonempty")
        if self.basis not in KNOWN_BASES:
            raise RotationInputError(f"unknown roster basis {self.basis!r}")
        if not self.players:
            raise InfeasibleRosterError(
                "eligible roster is empty; at least five eligible players are required"
            )
        ids = [p.player_id for p in self.players]
        if len(set(ids)) != len(ids):
            raise RotationInputError("duplicate player_id in eligible roster")
        if self.ot_periods_realized is not None and (
            isinstance(self.ot_periods_realized, bool) or self.ot_periods_realized < 0
        ):
            raise RotationInputError("ot_periods_realized must be a nonnegative int")
        object.__setattr__(
            self,
            "realized_minutes_norm",
            _items_tuple("realized_minutes_norm", self.realized_minutes_norm),
        )
        object.__setattr__(
            self,
            "realized_minutes_raw",
            _items_tuple("realized_minutes_raw", self.realized_minutes_raw),
        )

    def player_ids(self) -> tuple[int, ...]:
        return tuple(sorted(p.player_id for p in self.players))

    def realized_norm_map(self) -> dict[int, float] | None:
        return None if self.realized_minutes_norm is None else dict(self.realized_minutes_norm)

    def realized_raw_map(self) -> dict[int, float] | None:
        return None if self.realized_minutes_raw is None else dict(self.realized_minutes_raw)


def make_team_game(
    *,
    game_id: str,
    team_id: str,
    players: Sequence[PlayerInput],
    season_start: int | None = None,
    game_date: date | None = None,
    basis: str = BASIS_SYNTHETIC,
    ot_periods_realized: int | None = None,
    realized_norm: Mapping[int, float] | None = None,
    realized_raw: Mapping[int, float] | None = None,
) -> TeamGameInput:
    """Build a :class:`TeamGameInput`, converting realized mappings to tuples."""
    return TeamGameInput(
        game_id=game_id,
        team_id=team_id,
        players=tuple(players),
        season_start=season_start,
        game_date=game_date,
        basis=basis,
        ot_periods_realized=ot_periods_realized,
        realized_minutes_norm=_items_tuple("realized_minutes_norm", realized_norm),
        realized_minutes_raw=_items_tuple("realized_minutes_raw", realized_raw),
    )


@dataclass(frozen=True)
class SamplerConfig:
    n_draws: int
    seed: int
    active_mode: str = ACTIVE_MODE_STARTER_FIRST
    cond_sigma: float | None = None
    ot_probability: float = DEFAULT_OT_PROBABILITY
    fixed_ot_periods: int | None = None
    max_attempts_per_draw: int = 25
    store_lineups: bool = True

    def __post_init__(self) -> None:
        if isinstance(self.n_draws, bool) or not isinstance(self.n_draws, int) or self.n_draws <= 0:
            raise RotationInputError("n_draws must be a positive int")
        if isinstance(self.seed, bool) or not isinstance(self.seed, int) or self.seed < 0:
            raise RotationInputError("seed must be a nonnegative int")
        if self.active_mode not in ACTIVE_MODES:
            raise RotationInputError(f"active_mode must be one of {ACTIVE_MODES}")
        if self.cond_sigma is not None:
            object.__setattr__(
                self, "cond_sigma", _check_nonnegative_finite("cond_sigma", self.cond_sigma)
            )
        object.__setattr__(
            self, "ot_probability", _check_probability("ot_probability", self.ot_probability)
        )
        if self.fixed_ot_periods is not None and (
            isinstance(self.fixed_ot_periods, bool) or self.fixed_ot_periods < 0
        ):
            raise RotationInputError("fixed_ot_periods must be a nonnegative int or None")
        if (
            isinstance(self.max_attempts_per_draw, bool)
            or not isinstance(self.max_attempts_per_draw, int)
            or self.max_attempts_per_draw <= 0
        ):
            raise RotationInputError("max_attempts_per_draw must be a positive int")


# --- #545 conversion -----------------------------------------------------------


def players_from_rows(
    rows: Sequence[CalibrationRow], train: TrainStats, *, arm: str = ARM_HISTORY
) -> tuple[PlayerInput, ...]:
    """Per-player sampler inputs from #545 panel rows via ``estimate``.

    Rows must belong to a single team-game. The estimate's
    ``p_start_given_play`` must be available (the history arm always
    supplies it); a base-rate arm without start coverage fails loudly
    instead of inventing a start probability.
    """
    if not rows:
        raise RotationInputError("no panel rows supplied")
    keys = {(r.game_id, r.team_id) for r in rows}
    if len(keys) != 1:
        raise RotationInputError(f"rows span multiple team-games: {sorted(keys)}")
    players: list[PlayerInput] = []
    for row in sorted(rows, key=lambda r: r.player_id):
        est: PointEstimate = estimate(row, arm, train)
        if est.p_start_given_play is None:
            raise RotationInputError(
                f"arm {arm!r} provides no P(start|play) for player {row.player_id}; "
                "use the history arm"
            )
        players.append(
            PlayerInput(
                player_id=row.player_id,
                p_play=est.p_play,
                p_start_given_play=est.p_start_given_play,
                cond_minutes=est.cond_minutes,
            )
        )
    return tuple(players)


def residual_sigma_from_545(
    train_rows: Sequence[CalibrationRow], train: TrainStats, *, arm: str = ARM_HISTORY
) -> tuple[float, dict[str, Any]]:
    """Conditional-minutes sigma from #545 pooled train-residual 90% interval.

    Returns ``(sigma, quantiles)`` where ``quantiles`` is the JSON-ready
    ``conditional_interval_quantiles`` result and
    ``sigma = (q95_resid - q05_resid) / (2 * z90)``.
    """
    quantiles = conditional_interval_quantiles(train_rows, arm, train, moved_specific=False)
    lo90, hi90 = quantiles["90"]["pooled"]
    if (lo90, hi90) == (0.0, 0.0) or not hi90 > lo90:
        raise RotationInputError(
            "train-residual 90% interval unavailable (empty played train rows); "
            "supply cond_sigma explicitly"
        )
    sigma = (hi90 - lo90) / (2.0 * _Z90)
    return sigma, json.loads(json.dumps(quantiles))


def team_game_from_rows(
    rows: Sequence[CalibrationRow],
    train: TrainStats,
    *,
    arm: str = ARM_HISTORY,
    realized_norm: Mapping[int, float] | None = None,
    realized_raw: Mapping[int, float] | None = None,
    ot_periods_realized: int | None = None,
) -> TeamGameInput:
    """One sampler team-game from #545 rows of a single (game, team).

    Realized minutes default to the rows' own labels (``y_minutes_norm`` /
    ``y_minutes_raw`` where scored); pass explicit mappings (e.g. from
    ``HistoryIndex.game_minutes``) to include actual participants outside
    the candidate pool in the union denominator.
    """
    if not rows:
        raise RotationInputError("no panel rows supplied")
    first = rows[0]
    if realized_norm is None:
        realized_norm = {
            r.player_id: r.y_minutes_norm for r in rows if r.y_minutes_norm is not None
        }
    if realized_raw is None:
        realized_raw = {r.player_id: r.y_minutes_raw for r in rows if r.y_minutes_raw is not None}
    return make_team_game(
        game_id=first.game_id,
        team_id=first.team_id,
        players=players_from_rows(rows, train, arm=arm),
        season_start=first.season_start,
        game_date=first.game_date,
        basis=first.basis,
        ot_periods_realized=ot_periods_realized,
        realized_norm=realized_norm,
        realized_raw=realized_raw,
    )


def group_rows_by_team_game(
    rows: Sequence[CalibrationRow],
) -> tuple[tuple[CalibrationRow, ...], ...]:
    """Group panel rows by (game, team), deterministically ordered."""
    grouped: dict[tuple[str, str], list[CalibrationRow]] = {}
    for row in rows:
        grouped.setdefault((row.game_id, row.team_id), []).append(row)
    ordered = sorted(
        grouped.values(),
        key=lambda g: (g[0].game_date.isoformat(), g[0].team_id, g[0].game_id),
    )
    return tuple(tuple(sorted(g, key=lambda r: r.player_id)) for g in ordered)


# --- scenarios -----------------------------------------------------------------


def apply_scenario(
    players: Sequence[PlayerInput],
    *,
    confirmed_outs: Sequence[int] = (),
    p_play_overrides: Mapping[int, float] | None = None,
    minutes_limits: Mapping[int, float] | None = None,
    drop_players: Sequence[int] = (),
) -> tuple[PlayerInput, ...]:
    """Return new inputs with a scenario applied; originals are untouched."""
    base = {p.player_id: p for p in players}
    if len(base) != len(players):
        raise RotationInputError("duplicate player_id in scenario base")
    outs = set(confirmed_outs)
    drops = set(drop_players)
    overrides = dict(p_play_overrides or {})
    limits = dict(minutes_limits or {})
    for name, ids in (
        ("confirmed_outs", outs),
        ("p_play_overrides", overrides),
        ("minutes_limits", limits),
        ("drop_players", drops),
    ):
        unknown = set(ids) - set(base)
        if unknown:
            raise RotationInputError(f"{name} reference unknown players {sorted(unknown)}")
    existing_outs = {p.player_id for p in players if p.confirmed_out}
    all_outs = outs | existing_outs
    conflict = all_outs & {pid for pid, p in overrides.items() if p > 0}
    if conflict:
        raise RotationInputError(
            f"players both confirmed out and given P(play)>0: {sorted(conflict)}"
        )
    out: list[PlayerInput] = []
    for player in players:
        if player.player_id in drops:
            continue
        p_play = overrides.get(player.player_id, player.p_play)
        confirmed = player.confirmed_out or player.player_id in outs
        if confirmed:
            p_play = 0.0
        limit = limits.get(player.player_id, player.minutes_limit)
        out.append(
            PlayerInput(
                player_id=player.player_id,
                p_play=p_play,
                p_start_given_play=player.p_start_given_play,
                cond_minutes=player.cond_minutes,
                cond_sd=player.cond_sd,
                minutes_limit=limit,
                confirmed_out=confirmed,
            )
        )
    return tuple(out)


def synthetic_scenario_games() -> dict[str, TeamGameInput]:
    """Frozen five-scenario synthetic fixture (base + the four required tests)."""
    # (player_id, p_play, p_start|play, cond_minutes)
    spec: tuple[tuple[int, float, float, float], ...] = (
        (1, 0.97, 0.95, 34.0),
        (2, 0.96, 0.94, 32.0),
        (3, 0.95, 0.93, 30.0),
        (4, 0.94, 0.92, 28.0),
        (5, 0.93, 0.90, 26.0),
        (6, 0.85, 0.10, 22.0),
        (7, 0.80, 0.08, 20.0),
        (8, 0.75, 0.06, 18.0),
        (9, 0.65, 0.04, 16.0),
        (10, 0.50, 0.02, 14.0),
        (11, 0.35, 0.01, 12.0),
        (12, 0.20, 0.01, 10.0),
    )
    base = tuple(
        PlayerInput(player_id=pid, p_play=p_play, p_start_given_play=psg, cond_minutes=cond)
        for pid, p_play, psg, cond in spec
    )

    def game(name: str, players: tuple[PlayerInput, ...]) -> TeamGameInput:
        return make_team_game(
            game_id="synthetic-567", team_id="SYN", players=players, basis=BASIS_SYNTHETIC
        )

    top_two_by_p_play = tuple(p.player_id for p in sorted(base, key=lambda x: -x.p_play)[:2])
    games: dict[str, TeamGameInput] = {
        "base": game("base", base),
        "two_absences": game(
            "two_absences", apply_scenario(base, confirmed_outs=top_two_by_p_play)
        ),
        "questionable_creator": game(
            "questionable_creator",
            apply_scenario(base, p_play_overrides={1: 0.5}),
        ),
        "minutes_limit": game("minutes_limit", apply_scenario(base, minutes_limits={3: 20.0})),
        "short_roster": game(
            "short_roster",
            apply_scenario(base, drop_players=tuple(p.player_id for p in base[8:])),
        ),
    }
    return games


# --- deterministic control -------------------------------------------------------


@dataclass(frozen=True)
class DeterministicControl:
    """Raw #545 expectations and the #170-style proportional renormalization."""

    raw_expected_items: tuple[tuple[int, float], ...]
    renormalized_items: tuple[tuple[int, float], ...] | None

    @property
    def raw_expected(self) -> dict[int, float]:
        return dict(self.raw_expected_items)

    @property
    def renormalized(self) -> dict[int, float] | None:
        return None if self.renormalized_items is None else dict(self.renormalized_items)

    @property
    def raw_team_total(self) -> float:
        return math.fsum(v for _, v in self.raw_expected_items)

    @property
    def renormalized_team_total(self) -> float:
        return (
            0.0
            if self.renormalized_items is None
            else math.fsum(v for _, v in self.renormalized_items)
        )


def deterministic_control(team_game: TeamGameInput) -> DeterministicControl:
    """#545 raw expectations (unnormalized) + #170-style rescale to 240.

    The renormalization is plain proportional scaling of the raw
    ``P(play)*cond`` expectations to 240 regulation minutes (the #170
    ``_scale`` rule, no caps). If every raw expectation is zero the
    renormalization is unavailable (``None``) rather than invented.
    """
    raw = tuple(sorted((p.player_id, p.expected_minutes) for p in team_game.players))
    total = math.fsum(v for _, v in raw)
    if total <= 0.0:
        return DeterministicControl(raw, None)
    renorm = tuple((pid, value * REGULATION_TEAM_MINUTES / total) for pid, value in raw)
    return DeterministicControl(raw, renorm)


# --- preparation: starter inclusion targets -------------------------------------


def _validate_confirmed_consistency(players: Sequence[PlayerInput]) -> None:
    for player in players:
        if player.confirmed_out and player.p_play != 0.0:
            raise RotationInputError(
                f"player {player.player_id} is confirmed out but P(play)={player.p_play} != 0"
            )


def starter_inclusion_probabilities(
    players: Sequence[PlayerInput],
) -> tuple[dict[int, float], dict[int, float]]:
    """Water-filled starter targets ``pi`` and bench probabilities ``q``.

    ``pi_i = min(P(play)_i, lambda * P(start)_i)`` with ``sum(pi) = 5``;
    ``q_i = (P(play)_i - pi_i)/(1 - pi_i)`` (0 when ``pi_i = 1``) so the
    marginal ``pi_i + (1-pi_i) q_i = P(play)_i`` holds exactly.
    """
    if not players:
        raise InfeasibleRosterError("eligible roster is empty")
    _validate_confirmed_consistency(players)
    starter_ids = [p.player_id for p in players if p.p_start > 0.0]
    if len(starter_ids) < STARTERS_PER_SIDE:
        raise InfeasibleRosterError(
            f"only {len(starter_ids)} player(s) with P(start) > 0; "
            "exactly five starters cannot be drawn"
        )
    caps = {p.player_id: p.p_play for p in players if p.p_start > 0.0}
    cap_sum = math.fsum(caps.values())
    if cap_sum < STARTERS_PER_SIDE - 1e-9:
        raise InfeasibleRosterError(
            f"P(play) caps of P(start)>0 players sum to {cap_sum:.6f} < 5; "
            "five starters cannot each imply play"
        )
    p_start = {p.player_id: p.p_start for p in players if p.p_start > 0.0}

    def total_at(lam: float) -> float:
        return math.fsum(min(caps[pid], lam * p_start[pid]) for pid in caps)

    lo, hi = 0.0, 1.0
    while total_at(hi) < STARTERS_PER_SIDE:
        hi *= 2.0
        if hi > 1e18:  # pragma: no cover - guarded by cap_sum check above
            raise InfeasibleRosterError("could not allocate five starter targets")
    for _ in range(200):
        mid = 0.5 * (lo + hi)
        if total_at(mid) < STARTERS_PER_SIDE:
            lo = mid
        else:
            hi = mid
    lam = 0.5 * (lo + hi)
    pi: dict[int, float] = {p.player_id: 0.0 for p in players}
    for pid in caps:
        pi[pid] = min(caps[pid], lam * p_start[pid])
    residual = STARTERS_PER_SIDE - math.fsum(pi.values())
    if residual > 1e-9:
        target = max(caps, key=lambda pid: caps[pid] - pi[pid])
        pi[target] = min(caps[target], pi[target] + residual)
    elif residual < -1e-9:
        target = max(pi, key=lambda pid: pi[pid])
        pi[target] += residual
    q: dict[int, float] = {}
    for player in players:
        target_pi = min(max(pi[player.player_id], 0.0), player.p_play)
        pi[player.player_id] = target_pi
        if target_pi >= 1.0 - 1e-12:
            q[player.player_id] = 0.0
        else:
            q[player.player_id] = min(
                1.0, max(0.0, (player.p_play - target_pi) / (1.0 - target_pi))
            )
    return pi, q


@dataclass(frozen=True)
class _PreparedRoster:
    players: tuple[PlayerInput, ...]  # sorted by player_id
    p_play: tuple[float, ...]
    p_start_given_play: tuple[float, ...]
    p_start: tuple[float, ...]
    cond_minutes: tuple[float, ...]
    cond_sd: tuple[float, ...]
    minutes_limit: tuple[float | None, ...]
    confirmed_out: tuple[bool, ...]
    pi_start: tuple[float, ...]
    q_bench: tuple[float, ...]


def _prepare(team_game: TeamGameInput, config: SamplerConfig) -> _PreparedRoster:
    players = tuple(sorted(team_game.players, key=lambda p: p.player_id))
    _validate_confirmed_consistency(players)
    for player in players:
        if player.minutes_limit is not None and player.minutes_limit < 1.0 and player.p_play > 0:
            raise RotationInputError(
                f"player {player.player_id} minutes_limit {player.minutes_limit} < 1 minute; "
                "the sampler allocates whole one-minute slices"
            )
    eligible = [p for p in players if p.p_play > 0.0]
    if len(eligible) < STARTERS_PER_SIDE:
        raise InfeasibleRosterError(
            f"only {len(eligible)} eligible player(s) with P(play) > 0; "
            "at least five are required to field a regulation lineup"
        )
    if config.active_mode == ACTIVE_MODE_INDEPENDENT:
        startable = [p for p in players if p.p_start > 0.0]
        if len(startable) < STARTERS_PER_SIDE:
            raise InfeasibleRosterError(
                f"only {len(startable)} player(s) with P(start) > 0; "
                "exactly five starters cannot be drawn"
            )
        pi_map = {p.player_id: 0.0 for p in players}
        q_map = {p.player_id: p.p_play for p in players}
    else:
        pi_map, q_map = starter_inclusion_probabilities(players)

    def cap_sum_for(slices: int) -> int:
        total = 0
        for player in eligible:
            cap = slices
            if player.minutes_limit is not None:
                cap = min(cap, int(math.floor(player.minutes_limit)))
            if player.p_start == 0.0:
                # Never a starter, so slice 0 is always missed.
                cap = min(cap, slices - 1)
            total += cap
        return total

    # Regulation feasibility is required in every mode: if the caps cannot
    # reach 240 over 48 slices they cannot reach 240+25k over 48+5k slices
    # for the regulation draws (probability 1-ot_probability) at all, and a
    # fixed-OT config must additionally clear its own horizon. Fail loudly
    # here instead of burning attempts into infeasible slots.
    reg_cap_sum = cap_sum_for(REGULATION_SLICES)
    if reg_cap_sum < int(REGULATION_TEAM_MINUTES):
        raise InfeasibleRosterError(
            f"minutes caps over all eligible players sum to {reg_cap_sum} < 240 "
            "regulation team minutes; no draw can be feasible"
        )
    if config.fixed_ot_periods is not None:
        fixed_slices = REGULATION_SLICES + OT_SLICES * config.fixed_ot_periods
        fixed_target = int(REGULATION_TEAM_MINUTES) + int(OT_TEAM_MINUTES) * config.fixed_ot_periods
        fixed_cap_sum = cap_sum_for(fixed_slices)
        if fixed_cap_sum < fixed_target:
            raise InfeasibleRosterError(
                f"minutes caps over all eligible players sum to {fixed_cap_sum} < {fixed_target} "
                f"team minutes over {fixed_slices} slices (fixed OT); no draw can be feasible"
            )
    default_sd = config.cond_sigma if config.cond_sigma is not None else DEFAULT_CONDITIONAL_SIGMA
    return _PreparedRoster(
        players=players,
        p_play=tuple(p.p_play for p in players),
        p_start_given_play=tuple(p.p_start_given_play for p in players),
        p_start=tuple(p.p_start for p in players),
        cond_minutes=tuple(p.cond_minutes for p in players),
        cond_sd=tuple(p.cond_sd if p.cond_sd is not None else default_sd for p in players),
        minutes_limit=tuple(p.minutes_limit for p in players),
        confirmed_out=tuple(p.confirmed_out for p in players),
        pi_start=tuple(pi_map[p.player_id] for p in players),
        q_bench=tuple(q_map[p.player_id] for p in players),
    )


# --- draws -----------------------------------------------------------------------


@dataclass(frozen=True)
class RotationDraw:
    minutes: Mapping[int, float]  # raw total minutes incl. OT, all roster players
    regulation_minutes: Mapping[int, float]  # first-48-slice minutes, sums to 240
    normalized_minutes: Mapping[int, float]  # raw * 48/(48+5*OT), sums to 240
    active: frozenset[int]
    starters: frozenset[int]
    ot_periods: int
    lineups: tuple[frozenset[int], ...] = ()

    def __post_init__(self) -> None:
        if self.ot_periods < 0:
            raise RotationInputError("ot_periods must be nonnegative")


@dataclass(frozen=True)
class SampleResult:
    draws: tuple[RotationDraw, ...]
    requested: int
    infeasible_slots: int
    total_attempts: int
    rejected_attempts: int
    rejection_reasons: tuple[tuple[str, int], ...]
    seed: int
    active_mode: str
    runtime_seconds: float = field(default=0.0)

    @property
    def n_succeeded(self) -> int:
        return len(self.draws)

    @property
    def infeasible_rate(self) -> float:
        return self.infeasible_slots / self.requested if self.requested else 0.0

    @property
    def rejection_rate(self) -> float:
        return self.rejected_attempts / self.total_attempts if self.total_attempts else 0.0

    @property
    def rejection_reason_map(self) -> dict[str, int]:
        return dict(self.rejection_reasons)

    @property
    def ot_rate(self) -> float:
        if not self.draws:
            return 0.0
        return sum(1 for d in self.draws if d.ot_periods > 0) / len(self.draws)


def _capped_proportional_continuous(
    weights: Sequence[float], total: float, caps: Sequence[float]
) -> list[float]:
    n = len(weights)
    result = [0.0] * n
    if total < -1e-9 or math.fsum(caps) < total - 1e-9:
        raise InfeasibleRosterError("caps sum below requested total in proportional allocation")
    remaining = float(total)
    active = [i for i in range(n) if caps[i] > 0 and weights[i] > 0]
    for _ in range(n + 2):
        if remaining <= 1e-12 or not active:
            break
        wsum = math.fsum(weights[i] for i in active)
        if wsum <= 0:
            break
        capped = [i for i in active if result[i] + remaining * weights[i] / wsum >= caps[i] - 1e-12]
        if not capped:
            for i in active:
                result[i] += remaining * weights[i] / wsum
            remaining = 0.0
            break
        for i in capped:
            add = caps[i] - result[i]
            result[i] = caps[i]
            remaining -= add
            active.remove(i)
    if remaining > 1e-6:
        raise InfeasibleRosterError("proportional allocation could not place the total under caps")
    return result


def _allocate_integer_targets(
    weights: Sequence[float], caps: Sequence[int], total: int
) -> list[int] | None:
    """Integer targets >= 1 per active, <= caps, summing exactly to total."""
    n = len(weights)
    if total < n * MIN_MINUTES_PER_ACTIVE or sum(caps) < total:
        return None
    extra_total = total - n * MIN_MINUTES_PER_ACTIVE
    extra_caps = [c - MIN_MINUTES_PER_ACTIVE for c in caps]
    if sum(extra_caps) < extra_total:
        return None
    try:
        cont = _capped_proportional_continuous(
            list(weights), float(extra_total), [float(c) for c in extra_caps]
        )
    except InfeasibleRosterError:
        return None
    floors = [int(math.floor(x + 1e-12)) for x in cont]
    leftover = extra_total - sum(floors)
    order = sorted(range(n), key=lambda i: (-(cont[i] - floors[i]), i))
    while leftover > 0:
        progressed = False
        for i in order:
            if leftover <= 0:
                break
            if floors[i] < extra_caps[i]:
                floors[i] += 1
                leftover -= 1
                progressed = True
        if not progressed:
            return None
    return [MIN_MINUTES_PER_ACTIVE + f for f in floors]


def _systematic_pps(pi: Sequence[float], rng: np.random.Generator) -> list[int]:
    n = len(pi)
    # Zero-pi players (confirmed outs among them) can never start; exclude
    # them from the interval line entirely so a float64 ULP boundary clamp
    # can never land on one.
    order = [int(i) for i in rng.permutation(n) if pi[int(i)] > 0.0]
    cum: list[float] = []
    running = 0.0
    for idx in order:
        running += pi[idx]
        cum.append(running)
    offset = float(rng.random())
    selected: list[int] = []
    for k in range(STARTERS_PER_SIDE):
        point = offset + k
        pos = bisect.bisect_right(cum, point)
        pos = min(pos, len(order) - 1)
        selected.append(order[pos])
    return selected


def _attempt_draw(
    prep: _PreparedRoster, config: SamplerConfig, rng: np.random.Generator
) -> tuple[RotationDraw | None, str]:
    n = len(prep.players)
    player_ids = tuple(p.player_id for p in prep.players)
    if config.fixed_ot_periods is not None:
        ot = config.fixed_ot_periods
    else:
        ot = 1 if float(rng.random()) < config.ot_probability else 0
    total_slices = REGULATION_SLICES + OT_SLICES * ot
    total_minutes = int(REGULATION_TEAM_MINUTES) + int(OT_TEAM_MINUTES) * ot

    if config.active_mode == ACTIVE_MODE_STARTER_FIRST:
        starters_idx = _systematic_pps(prep.pi_start, rng)
        if len(set(starters_idx)) != STARTERS_PER_SIDE:
            return None, "starter_set_not_five_distinct"
        starter_set = set(starters_idx)
        uniforms = rng.random(n)
        active_idx = list(starters_idx)
        for i in range(n):
            if i not in starter_set and float(uniforms[i]) < prep.q_bench[i]:
                active_idx.append(i)
    else:
        uniforms = rng.random(n)
        active_idx = [i for i in range(n) if float(uniforms[i]) < prep.p_play[i]]
        if len(active_idx) < STARTERS_PER_SIDE:
            return None, "fewer_than_5_actives"
        startable = [i for i in active_idx if prep.p_start[i] > 0]
        if len(startable) < STARTERS_PER_SIDE:
            return None, "fewer_than_5_startable_actives"
        u = rng.random(len(startable))
        keys: list[tuple[float, int]] = []
        for pos, i in enumerate(startable):
            w = prep.p_start[i]
            keys.append((float(u[pos]) ** (1.0 / w) if w > 0 else 0.0, i))
        keys.sort(key=lambda t: (-t[0], t[1]))
        starters_idx = [i for _, i in keys[:STARTERS_PER_SIDE]]
        starter_set = set(starters_idx)

    caps: list[int] = []
    for i in active_idx:
        cap = total_slices
        limit = prep.minutes_limit[i]
        if limit is not None:
            cap = min(cap, int(math.floor(limit)))
        if i not in starter_set:
            cap = min(cap, total_slices - 1)
        caps.append(cap)
    if any(c < MIN_MINUTES_PER_ACTIVE for c in caps):
        return None, "cap_below_one_minute"
    if sum(caps) < total_minutes:
        return None, "active_cap_sum_below_team_minutes"
    if len(active_idx) > total_minutes:
        return None, "more_actives_than_team_minutes"

    loc = np.asarray([prep.cond_minutes[i] for i in active_idx], dtype=np.float64)
    scale = np.asarray([prep.cond_sd[i] for i in active_idx], dtype=np.float64)
    if bool(np.all(scale <= 0)):
        raw_draws = loc
    else:
        raw_draws = rng.normal(loc=loc, scale=np.where(scale <= 0, 0.0, scale))
    weights = [min(max(float(v), _COND_CLIP_LOW), _COND_CLIP_HIGH_REGULATION) for v in raw_draws]
    targets_active = _allocate_integer_targets(weights, caps, total_minutes)
    if targets_active is None:
        return None, "target_allocation_failed"
    targets = [0] * n
    for pos, i in enumerate(active_idx):
        targets[i] = targets_active[pos]

    built = _build_lineups_full(
        targets=targets,
        starters_idx=starters_idx,
        player_ids=player_ids,
        total_slices=total_slices,
        rng=rng,
        store=config.store_lineups,
    )
    if built is None:
        return None, "lineup_construction_failed"
    regulation, lineups = built
    game_minutes_total = float(REGULATION_SLICES + OT_SLICES * ot)
    minutes = {pid: float(targets[i]) for i, pid in enumerate(player_ids)}
    reg_minutes = {pid: float(regulation[i]) for i, pid in enumerate(player_ids)}
    norm_minutes = {
        pid: float(targets[i]) * REGULATION_SLICES / game_minutes_total
        for i, pid in enumerate(player_ids)
    }
    draw = RotationDraw(
        minutes=minutes,
        regulation_minutes=reg_minutes,
        normalized_minutes=norm_minutes,
        active=frozenset(player_ids[i] for i in active_idx),
        starters=frozenset(player_ids[i] for i in starters_idx),
        ot_periods=ot,
        lineups=lineups,
    )
    return draw, "ok"


def _build_lineups_full(
    *,
    targets: list[int],
    starters_idx: list[int],
    player_ids: tuple[int, ...],
    total_slices: int,
    rng: np.random.Generator,
    store: bool,
) -> tuple[list[int], tuple[frozenset[int], ...]] | None:
    roster_len = len(player_ids)
    remaining = list(targets)
    regulation = [0] * roster_len
    active_idx = [i for i in range(roster_len) if targets[i] > 0]
    lineups: list[frozenset[int]] = []
    for slice_idx in range(total_slices):
        if slice_idx == 0:
            chosen = list(starters_idx)
        else:
            slices_after = total_slices - slice_idx - 1
            forced = [i for i in active_idx if remaining[i] > slices_after]
            if len(forced) > STARTERS_PER_SIDE:
                return None
            chosen = list(forced)
            need = STARTERS_PER_SIDE - len(chosen)
            if need > 0:
                chosen_set = set(chosen)
                pool = [i for i in active_idx if remaining[i] > 0 and i not in chosen_set]
                pool_weights = [float(remaining[i]) for i in pool]
                for _pick in range(need):
                    total_w = math.fsum(pool_weights)
                    if total_w <= 0 or not pool:
                        return None
                    draw_u = float(rng.random()) * total_w
                    acc = 0.0
                    pick_pos = len(pool) - 1
                    for pos, w in enumerate(pool_weights):
                        acc += w
                        if draw_u < acc:
                            pick_pos = pos
                            break
                    chosen.append(pool.pop(pick_pos))
                    pool_weights.pop(pick_pos)
        if len(set(chosen)) != STARTERS_PER_SIDE:
            return None
        for i in chosen:
            remaining[i] -= 1
            if remaining[i] < 0:
                return None
            if slice_idx < REGULATION_SLICES:
                regulation[i] += 1
        if store:
            lineups.append(frozenset(player_ids[i] for i in chosen))
    if any(remaining):
        return None
    return regulation, tuple(lineups)


def sample_rotations(team_game: TeamGameInput, config: SamplerConfig) -> SampleResult:
    """Sample ``config.n_draws`` feasible joint rotations (seeded, reproducible)."""
    prep = _prepare(team_game, config)
    rng = np.random.default_rng(config.seed)
    started = time.perf_counter()
    draws: list[RotationDraw] = []
    infeasible_slots = 0
    total_attempts = 0
    rejected = 0
    reasons: dict[str, int] = {}
    for _slot in range(config.n_draws):
        accepted = False
        for _attempt in range(config.max_attempts_per_draw):
            total_attempts += 1
            draw, reason = _attempt_draw(prep, config, rng)
            if draw is not None:
                draws.append(draw)
                accepted = True
                break
            rejected += 1
            reasons[reason] = reasons.get(reason, 0) + 1
        if not accepted:
            infeasible_slots += 1
    runtime = time.perf_counter() - started
    return SampleResult(
        draws=tuple(draws),
        requested=config.n_draws,
        infeasible_slots=infeasible_slots,
        total_attempts=total_attempts,
        rejected_attempts=rejected,
        rejection_reasons=tuple(sorted(reasons.items())),
        seed=config.seed,
        active_mode=config.active_mode,
        runtime_seconds=runtime,
    )


# --- invariant verification ------------------------------------------------------


def invariant_violations(draw: RotationDraw, team_game: TeamGameInput) -> tuple[str, ...]:
    """Check every rotation invariant for one draw; empty tuple means valid."""
    violations: list[str] = []
    players = {p.player_id: p for p in team_game.players}
    total_slices = REGULATION_SLICES + OT_SLICES * draw.ot_periods
    expected_raw_total = REGULATION_TEAM_MINUTES + OT_TEAM_MINUTES * draw.ot_periods
    raw_sum = math.fsum(draw.minutes.values())
    reg_sum = math.fsum(draw.regulation_minutes.values())
    norm_sum = math.fsum(draw.normalized_minutes.values())
    if abs(reg_sum - REGULATION_TEAM_MINUTES) > 1e-9:
        violations.append(f"regulation minutes sum {reg_sum} != 240")
    if abs(raw_sum - expected_raw_total) > 1e-9:
        violations.append(f"raw minutes sum {raw_sum} != {expected_raw_total}")
    if abs(norm_sum - REGULATION_TEAM_MINUTES) > 1e-9:
        violations.append(f"normalized minutes sum {norm_sum} != 240")
    if len(draw.starters) != STARTERS_PER_SIDE:
        violations.append(f"starter count {len(draw.starters)} != 5")
    if not draw.starters <= draw.active:
        violations.append("starters are not a subset of actives")
    positive = {pid for pid, v in draw.minutes.items() if v > 0}
    if positive != set(draw.active):
        violations.append("active set does not equal players with positive minutes")
    for pid, value in draw.minutes.items():
        player = players.get(pid)
        if player is None:
            violations.append(f"minutes for non-roster player {pid}")
            continue
        if value < 0.0:
            violations.append(f"player {pid} has negative minutes {value}")
        if (
            draw.regulation_minutes.get(pid, 0.0) < 0.0
            or draw.normalized_minutes.get(pid, 0.0) < 0.0
        ):
            violations.append(f"player {pid} has negative regulation/normalized minutes")
        expected_norm = value * REGULATION_SLICES / float(total_slices)
        if abs(draw.normalized_minutes.get(pid, 0.0) - expected_norm) > 1e-9:
            violations.append(f"normalized_minutes disagree with raw minutes for player {pid}")
        if player.confirmed_out and value != 0.0:
            violations.append(f"confirmed-out player {pid} has minutes")
        if player.p_play == 0.0 and value > 0:
            violations.append(f"player {pid} with P(play)=0 has minutes")
        if value > total_slices:
            violations.append(f"player {pid} minutes {value} exceed game length {total_slices}")
        if player.minutes_limit is not None and value > player.minutes_limit + 1e-9:
            violations.append(f"player {pid} minutes {value} exceed limit {player.minutes_limit}")
        if draw.regulation_minutes.get(pid, 0.0) > REGULATION_SLICES:
            violations.append(f"player {pid} regulation minutes exceed 48")
    for pid in draw.starters:
        player = players.get(pid)
        if player is None or player.p_play == 0.0 or player.confirmed_out:
            violations.append(f"ineligible starter {pid}")
        elif player.p_start == 0.0:
            violations.append(f"starter {pid} has P(start)=0")
    if draw.lineups:
        if len(draw.lineups) != total_slices:
            violations.append(f"lineup slice count {len(draw.lineups)} != {total_slices}")
        if draw.lineups and draw.lineups[0] != draw.starters:
            violations.append("opening lineup is not the starter set")
        counts: dict[int, int] = {pid: 0 for pid in players}
        reg_counts: dict[int, int] = {pid: 0 for pid in players}
        for slice_idx, lineup in enumerate(draw.lineups):
            if len(lineup) != STARTERS_PER_SIDE:
                violations.append("a lineup slice does not have five distinct players")
                break
            for pid in lineup:
                if pid not in players:
                    violations.append(f"lineup contains non-roster player {pid}")
                    break
                counts[pid] += 1
                if slice_idx < REGULATION_SLICES:
                    reg_counts[pid] += 1
        else:
            for pid, total in counts.items():
                if float(total) != draw.minutes.get(pid, 0.0):
                    violations.append(f"lineup counts disagree with minutes for player {pid}")
                    break
            else:
                for pid, total in reg_counts.items():
                    if float(total) != draw.regulation_minutes.get(pid, 0.0):
                        violations.append(
                            f"regulation_minutes disagree with first-48 lineups for player {pid}"
                        )
                        break
    return tuple(violations)


def assert_invariants(draw: RotationDraw, team_game: TeamGameInput) -> None:
    violations = invariant_violations(draw, team_game)
    if violations:
        raise RotationInvariantError("; ".join(violations))


# --- evaluation ------------------------------------------------------------------


def _sim_matrix(result: SampleResult, roster_ids: Sequence[int]) -> NDArray[np.float64]:
    n = len(roster_ids)
    if result.n_succeeded == 0:
        return np.zeros((0, n), dtype=np.float64)
    mat = np.zeros((result.n_succeeded, n), dtype=np.float64)
    col = {pid: j for j, pid in enumerate(roster_ids)}
    for d, draw in enumerate(result.draws):
        for pid, value in draw.normalized_minutes.items():
            j = col.get(pid)
            if j is not None:
                mat[d, j] = value
    return mat


@dataclass
class _PairSums:
    """Symmetrized paired-minute sums over ordered pairs i != j.

    Each player appears exactly ``n-1`` times in each coordinate, so both
    coordinates share the same mean/variance and the correlation is the
    symmetric paired correlation (not the player_id-ordered i<j version,
    which asymmetrically weights roster positions).
    """

    count: int = 0
    sum_coord: float = 0.0
    sumsq_coord: float = 0.0
    sum_prod: float = 0.0

    def add_matrix(self, mat: NDArray[np.float64]) -> None:
        if mat.size == 0:
            return
        _, n = mat.shape
        if n < 2:
            return
        sq = mat * mat
        self.sum_coord += float((n - 1) * mat.sum())
        self.sumsq_coord += float((n - 1) * sq.sum())
        row_sum = mat.sum(axis=1)
        # Ordered pairs i != j: sum_i_j x_i*x_j = (sum x)^2 - sum(x^2).
        self.sum_prod += float(((row_sum * row_sum) - sq.sum(axis=1)).sum())
        self.count += int(mat.shape[0]) * n * (n - 1)

    def pearson(self) -> float | None:
        if self.count < 2:
            return None
        c = float(self.count)
        mean = self.sum_coord / c
        cov = self.sum_prod / c - mean * mean
        var = self.sumsq_coord / c - mean * mean
        if var <= 0:
            return None
        return cov / var


def evaluate_team_game(
    team_game: TeamGameInput,
    result: SampleResult,
    control: DeterministicControl,
) -> dict[str, Any]:
    """Per-team-game marginals, minutes MAE (union), and interval coverage."""
    players = sorted(team_game.players, key=lambda p: p.player_id)
    roster_ids = [p.player_id for p in players]
    mat = _sim_matrix(result, roster_ids)
    n_draws = result.n_succeeded
    out: dict[str, Any] = {
        "game_id": team_game.game_id,
        "team_id": team_game.team_id,
        "n_requested": result.requested,
        "n_succeeded": n_draws,
        "infeasible_rate": result.infeasible_rate,
        "rejection_rate": result.rejection_rate,
        "runtime_seconds": result.runtime_seconds,
        "n_roster": len(roster_ids),
    }
    if n_draws == 0:
        out.update(
            {
                "marginal_mae_play": None,
                "marginal_max_play": None,
                "marginal_mae_start": None,
                "sim_minutes_mae_union": None,
                "control_renorm_mae_union": None,
                "control_raw_mae_union": None,
                "coverage80": None,
                "coverage90": None,
                "coverage80_hits": 0,
                "coverage90_hits": 0,
                "coverage80_n": 0,
                "coverage90_n": 0,
            }
        )
        return out
    p_play = np.asarray([p.p_play for p in players], dtype=np.float64)
    p_start = np.asarray([p.p_start for p in players], dtype=np.float64)
    active_freq = (mat > 0).mean(axis=0)
    col = {pid: j for j, pid in enumerate(roster_ids)}
    starter_hits = np.zeros(len(roster_ids), dtype=np.float64)
    for draw in result.draws:
        for pid in draw.starters:
            j = col.get(pid)
            if j is not None:
                starter_hits[j] += 1.0
    starter_freq = starter_hits / n_draws
    play_dev = np.abs(active_freq - p_play)
    out["marginal_mae_play"] = float(play_dev.mean())
    out["marginal_abs_deviation_sum_play"] = float(play_dev.sum())
    out["marginal_max_play"] = float(play_dev.max())
    out["marginal_mae_start"] = float(np.abs(starter_freq - p_start).mean())
    out["mean_mc_se_play"] = float(np.mean(np.sqrt(p_play * (1.0 - p_play) / n_draws)))
    sim_mean = mat.mean(axis=0)
    sim_mean_map = {pid: float(sim_mean[col[pid]]) for pid in roster_ids}
    realized = team_game.realized_norm_map()
    if realized is None:
        out.update(
            {
                "sim_minutes_mae_union": None,
                "control_renorm_mae_union": None,
                "control_raw_mae_union": None,
                "coverage80": None,
                "coverage90": None,
                "coverage80_hits": 0,
                "coverage90_hits": 0,
                "coverage80_n": 0,
                "coverage90_n": 0,
                "n_union": len(roster_ids),
            }
        )
        return out
    union_ids = sorted(set(roster_ids) | set(realized))
    renorm = control.renormalized or {}
    raw_exp = control.raw_expected

    def mae(pred_map: Mapping[int, float]) -> float:
        return float(
            math.fsum(abs(pred_map.get(pid, 0.0) - realized.get(pid, 0.0)) for pid in union_ids)
            / len(union_ids)
        )

    out["sim_minutes_mae_union"] = mae(sim_mean_map)
    out["control_renorm_mae_union"] = mae(renorm) if control.renormalized is not None else None
    out["control_raw_mae_union"] = mae(raw_exp)
    out["n_union"] = len(union_ids)
    percentiles = {
        "80": (np.percentile(mat, 10, axis=0), np.percentile(mat, 90, axis=0)),
        "90": (np.percentile(mat, 5, axis=0), np.percentile(mat, 95, axis=0)),
    }
    for level, (lo_arr, hi_arr) in percentiles.items():
        hits = 0
        roster_hits = 0
        for pid in union_ids:
            actual = realized.get(pid, 0.0)
            if pid in col:
                lo_v, hi_v = float(lo_arr[col[pid]]), float(hi_arr[col[pid]])
            else:
                lo_v = hi_v = 0.0
            if lo_v <= actual <= hi_v:
                hits += 1
                if pid in col:
                    roster_hits += 1
        out[f"coverage{level}"] = hits / len(union_ids) if union_ids else None
        out[f"coverage{level}_hits"] = hits
        out[f"coverage{level}_n"] = len(union_ids)
        out[f"coverage{level}_roster"] = roster_hits / len(roster_ids) if roster_ids else None
    return out


def scenario_summary(
    name: str,
    team_game: TeamGameInput,
    result: SampleResult,
    control: DeterministicControl,
    *,
    seed: int,
) -> dict[str, Any]:
    """Scenario headline: marginals, per-player means, invariant maxima."""
    ev = evaluate_team_game(team_game, result, control)
    players = sorted(team_game.players, key=lambda p: p.player_id)
    roster_ids = [p.player_id for p in players]
    mat = _sim_matrix(result, roster_ids)
    col = {pid: j for j, pid in enumerate(roster_ids)}
    n_draws = result.n_succeeded
    per_player: list[dict[str, Any]] = []
    for player in players:
        j = col[player.player_id]
        if n_draws:
            play_freq = float((mat[:, j] > 0).mean())
            start_freq = sum(1 for d in result.draws if player.player_id in d.starters) / n_draws
            mean_norm = float(mat[:, j].mean())
        else:
            play_freq, start_freq, mean_norm = 0.0, 0.0, 0.0
        per_player.append(
            {
                "player_id": player.player_id,
                "p_play_input": player.p_play,
                "p_start_input": player.p_start,
                "sim_play_freq": play_freq,
                "sim_start_freq": start_freq,
                "cond_minutes": player.cond_minutes,
                "sim_mean_minutes_norm": mean_norm,
                "control_renorm_minutes": (
                    None
                    if control.renormalized is None
                    else control.renormalized.get(player.player_id, 0.0)
                ),
                "raw_expected_minutes": control.raw_expected.get(player.player_id, 0.0),
                "minutes_limit": player.minutes_limit,
                "confirmed_out": player.confirmed_out,
            }
        )
    max_reg_dev = 0.0
    starter_sizes: set[int] = set()
    max_confirmed_minutes = 0.0
    for draw in result.draws:
        max_reg_dev = max(
            max_reg_dev, abs(math.fsum(draw.regulation_minutes.values()) - REGULATION_TEAM_MINUTES)
        )
        starter_sizes.add(len(draw.starters))
        for player in players:
            if player.confirmed_out:
                max_confirmed_minutes = max(
                    max_confirmed_minutes, draw.minutes.get(player.player_id, 0.0)
                )
    return {
        "scenario": name,
        "seed": seed,
        "active_mode": result.active_mode,
        "n_requested": result.requested,
        "n_succeeded": n_draws,
        "infeasible_rate": result.infeasible_rate,
        "rejection_rate": result.rejection_rate,
        "rejection_reasons": result.rejection_reason_map,
        "runtime_seconds": result.runtime_seconds,
        "runtime_per_team_game_seconds": result.runtime_seconds,
        "ot_rate_empirical": result.ot_rate,
        "marginal_mae_play": ev.get("marginal_mae_play"),
        "marginal_max_play": ev.get("marginal_max_play"),
        "marginal_mae_start": ev.get("marginal_mae_start"),
        "mean_mc_se_play": ev.get("mean_mc_se_play"),
        "max_regulation_sum_deviation": max_reg_dev,
        "starter_count_values": sorted(starter_sizes),
        "max_confirmed_out_minutes": max_confirmed_minutes,
        "raw_team_total_control": control.raw_team_total,
        "renormalized_team_total_control": control.renormalized_team_total,
        "per_player": per_player,
    }


def evaluate_panel(
    team_games: Sequence[TeamGameInput],
    *,
    draw_counts: Sequence[int],
    seed: int,
    active_mode: str = ACTIVE_MODE_STARTER_FIRST,
    cond_sigma: float | None = None,
    ot_probability: float = DEFAULT_OT_PROBABILITY,
    max_attempts_per_draw: int = 25,
) -> dict[str, Any]:
    """Panel evaluation across draw counts with per-config runtime.

    Per-team-game seeds are spawned once from ``SeedSequence(seed)`` and
    reused across draw counts, so smaller draw counts are prefixes of larger
    ones for the same team-game. ``store_lineups`` is False here (lineup
    feasibility is still constructed); scenario/test runs store lineups and
    verify them explicitly.
    """
    child_seeds = np.random.SeedSequence(seed).spawn(len(team_games)) if team_games else ()
    controls = [deterministic_control(g) for g in team_games]
    # Realized pair sums (roster-aligned) are count-independent.
    realized_sums = _PairSums()
    for game in team_games:
        realized = game.realized_norm_map()
        if realized is None:
            continue
        vec = np.asarray(
            [realized.get(pid, 0.0) for pid in game.player_ids()], dtype=np.float64
        ).reshape(1, -1)
        realized_sums.add_matrix(vec)
    by_count: dict[str, Any] = {}
    for n_draws in sorted(set(int(c) for c in draw_counts)):
        if n_draws <= 0:
            raise RotationInputError("draw counts must be positive")
        sim_sums = _PairSums()
        per_game: list[dict[str, Any]] = []
        total_runtime = 0.0
        for idx, game in enumerate(team_games):
            game_seed = int(child_seeds[idx].generate_state(1)[0])
            config = SamplerConfig(
                n_draws=n_draws,
                seed=game_seed,
                active_mode=active_mode,
                cond_sigma=cond_sigma,
                ot_probability=ot_probability,
                max_attempts_per_draw=max_attempts_per_draw,
                store_lineups=False,
            )
            result = sample_rotations(game, config)
            total_runtime += result.runtime_seconds
            sim_sums.add_matrix(_sim_matrix(result, list(game.player_ids())))
            per_game.append(evaluate_team_game(game, result, controls[idx]))

        def team_mean(key: str) -> float | None:
            vals = [g[key] for g in per_game if g.get(key) is not None]
            return float(math.fsum(vals) / len(vals)) if vals else None

        def pooled(key_hits: str, key_n: str) -> float | None:
            hits = sum(int(g.get(key_hits, 0)) for g in per_game)
            total = sum(int(g.get(key_n, 0)) for g in per_game)
            return hits / total if total else None

        dev_sum = sum(float(g.get("marginal_abs_deviation_sum_play") or 0.0) for g in per_game)
        roster_total = sum(
            int(g.get("n_roster", 0)) for g in per_game if g.get("marginal_mae_play") is not None
        )
        total_requested = sum(int(g["n_requested"]) for g in per_game)
        total_succeeded = sum(int(g["n_succeeded"]) for g in per_game)
        by_count[str(n_draws)] = {
            "n_draws_per_team_game": n_draws,
            "n_team_games": len(team_games),
            "requested_slots": total_requested,
            "succeeded_slots": total_succeeded,
            "infeasible_rate": (
                (total_requested - total_succeeded) / total_requested if total_requested else None
            ),
            "runtime_total_seconds": total_runtime,
            "runtime_per_team_game_seconds": (
                total_runtime / len(team_games) if team_games else None
            ),
            "marginal_mae_play_team_mean": team_mean("marginal_mae_play"),
            "marginal_mae_play_player_pooled": (dev_sum / roster_total if roster_total else None),
            "marginal_max_play_team_mean": team_mean("marginal_max_play"),
            "mean_mc_se_play": team_mean("mean_mc_se_play"),
            "sim_minutes_mae_union_team_mean": team_mean("sim_minutes_mae_union"),
            "control_renorm_mae_union_team_mean": team_mean("control_renorm_mae_union"),
            "control_raw_mae_union_team_mean": team_mean("control_raw_mae_union"),
            "coverage80_team_mean": team_mean("coverage80"),
            "coverage90_team_mean": team_mean("coverage90"),
            "coverage80_pooled": pooled("coverage80_hits", "coverage80_n"),
            "coverage90_pooled": pooled("coverage90_hits", "coverage90_n"),
            "teammate_minutes_correlation_sim_diagnostic": sim_sums.pearson(),
            "teammate_minutes_correlation_realized_diagnostic": realized_sums.pearson(),
            "correlation_pair_observations_sim": sim_sums.count,
            "correlation_pair_observations_realized": realized_sums.count,
            "per_team_game": per_game,
        }
    return {
        "seed": seed,
        "active_mode": active_mode,
        "ot_probability": ot_probability,
        "cond_sigma": cond_sigma if cond_sigma is not None else DEFAULT_CONDITIONAL_SIGMA,
        "n_team_games": len(team_games),
        "by_draw_count": by_count,
        "correlation_note": (
            "diagnostic only: pooled Pearson correlation of paired roster-player "
            "regulation-normalized minutes within team-games, symmetrized over "
            "ordered pairs i != j, simulated draws vs realized labels"
        ),
    }


# --- real-data loading (lazy duckdb via #545; never at import) --------------------


def _repo_root() -> Path | None:
    for parent in Path(__file__).resolve().parents:
        if (parent / "pyproject.toml").is_file() and (
            parent / "src" / "bil" / "models" / "availability_calibration.py"
        ).is_file():
            return parent
    return None


def load_real_panel_team_games(
    data_root: Path, *, panel_games: int
) -> tuple[list[TeamGameInput], dict[str, Any]]:
    """Bounded deterministic 2024-25 historical panel slice via #545 loaders.

    Train residuals/sigma come from the strictly-earlier 2023-24 slice;
    point estimates for 2024-25 rows use the history arm with 2023-24 train
    stats (the frozen #545 historical construction). Team-games are sampled
    by evenly spaced stride over the date-sorted 2024-25 team-games.
    Realized union minutes come from ``HistoryIndex.game_minutes``
    (including outside-pool participants), regulation-normalized.
    """
    from bil.models.availability_calibration import (
        HistoryIndex,
        build_historical_panel,
        load_history_games,
        train_stats,
    )

    games, provenance = load_history_games(data_root, data_root / "processed")
    index = HistoryIndex(games)
    panel = build_historical_panel(index, [2023, 2024])
    train_rows = tuple(r for r in panel.rows if r.slice_name == "historical_2023-24")
    test_rows = tuple(r for r in panel.rows if r.slice_name == "historical_2024-25")
    train = train_stats(train_rows)
    sigma, quantiles = residual_sigma_from_545(train_rows, train)
    groups = group_rows_by_team_game(test_rows)
    if panel_games <= 0:
        raise RotationInputError("panel_games must be positive")
    if panel_games >= len(groups):
        sampled = list(groups)
    elif panel_games == 1:
        sampled = [groups[len(groups) // 2]]
    else:
        idxs = sorted(
            {round(i * (len(groups) - 1) / (panel_games - 1)) for i in range(panel_games)}
        )
        sampled = [groups[i] for i in idxs]
    ot_by_key = {(g.game_id, g.team_id): g.ot_periods for g in index.team_games_in_season(2024)}
    # OT probability is a pregame input: measure it on the strictly-earlier
    # train season (2023-24), never on the 2024-25 evaluation pool.
    ot_pool = [g.ot_periods for g in index.team_games_in_season(2023)]
    ot_rate_pool = math.fsum(1.0 for ot in ot_pool if ot > 0) / len(ot_pool) if ot_pool else 0.0
    team_games: list[TeamGameInput] = []
    for rows in sampled:
        key = (rows[0].game_id, rows[0].team_id)
        ot = ot_by_key.get(key, 0)
        realized_raw = index.game_minutes(key[0], key[1])
        realized_norm = {pid: normalize_minutes(v, ot) for pid, v in realized_raw.items()}
        team_games.append(
            team_game_from_rows(
                rows,
                train,
                realized_norm=realized_norm,
                realized_raw=realized_raw,
                ot_periods_realized=ot,
            )
        )
    info: dict[str, Any] = {
        "train_slices": list(train.train_slices),
        "train_p_play_base": train.p_play_base,
        "train_p_start_given_play_base": train.p_start_given_play_base,
        "train_cond_minutes_base": train.cond_minutes_base,
        "n_train_rows": len(train_rows),
        "n_test_rows_2024_25": len(test_rows),
        "n_team_games_pool_2024_25": len(groups),
        "sampled_team_games": [
            {
                "game_id": g.game_id,
                "team_id": g.team_id,
                "game_date": g.game_date.isoformat() if g.game_date else None,
                "ot_periods_realized": g.ot_periods_realized,
                "n_roster": len(g.player_ids()),
                "n_realized_union_extra": len(
                    set(g.realized_norm_map() or {}) - set(g.player_ids())
                ),
            }
            for g in team_games
        ],
        "sampling": "evenly spaced stride over date-sorted 2024-25 team-games (deterministic)",
        "ot_rate_pool_train_2023_24": ot_rate_pool,
        "cond_sigma_from_train_residuals": sigma,
        "train_residual_quantiles": quantiles,
        "history_provenance": provenance,
        "funnel_2024_25": panel.funnel.get("historical_2024-25", {}),
    }
    return team_games, info


# --- CLI -------------------------------------------------------------------------


def _parse_draw_counts(text: str) -> tuple[int, ...]:
    parts = [p.strip() for p in text.split(",") if p.strip()]
    if not parts:
        raise RotationInputError("at least one draw count is required")
    counts = tuple(sorted({int(p) for p in parts}))
    if any(c <= 0 for c in counts):
        raise RotationInputError("draw counts must be positive")
    return counts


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
    panel_games: int,
    draw_counts: tuple[int, ...],
    scenario_draws: int,
    seed: int,
    active_mode: str,
) -> dict[str, Any]:
    resolved = _validate_output_dir(output_dir)
    started = time.perf_counter()
    panel_info: dict[str, Any] | None = None
    cond_sigma: float | None = None
    ot_probability = DEFAULT_OT_PROBABILITY
    ot_probability_source = "assumed historical rate (synthetic mode default)"
    team_games: list[TeamGameInput] = []
    if not synthetic_only:
        if data_root is None:
            raise RotationInputError("--data-root is required unless --synthetic-only is given")
        team_games, panel_info = load_real_panel_team_games(data_root, panel_games=panel_games)
        cond_sigma = float(panel_info["cond_sigma_from_train_residuals"])
        ot_probability = float(panel_info["ot_rate_pool_train_2023_24"])
        ot_probability_source = (
            "measured train-season (2023-24) OT rate (fraction of team-games with OT>0)"
        )

    # Scenario fixtures (always; lineups stored and every draw verified).
    scenarios = synthetic_scenario_games()
    base_top5 = {
        p.player_id for p in sorted(scenarios["base"].players, key=lambda x: -x.p_start)[:5]
    }
    scenario_summaries: dict[str, Any] = {}
    child_seeds = np.random.SeedSequence(seed).spawn(len(scenarios) + 1)
    scenario_keys = list(scenarios)
    for pos, name in enumerate(scenario_keys):
        game = scenarios[name]
        game_seed = int(child_seeds[pos].generate_state(1)[0])
        config = SamplerConfig(
            n_draws=scenario_draws,
            seed=game_seed,
            active_mode=active_mode,
            cond_sigma=cond_sigma,
            ot_probability=ot_probability,
            store_lineups=True,
        )
        result = sample_rotations(game, config)
        for draw in result.draws:
            assert_invariants(draw, game)
        scenario_summaries[name] = scenario_summary(
            name, game, result, deterministic_control(game), seed=game_seed
        )
    base_means = {
        row["player_id"]: row["sim_mean_minutes_norm"]
        for row in scenario_summaries["base"]["per_player"]
    }
    for name, sc_summary in scenario_summaries.items():
        changes: dict[str, float] = {}
        bench_changes: list[float] = []
        for row in sc_summary["per_player"]:
            pid = int(row["player_id"])
            if pid in base_means:
                change = float(row["sim_mean_minutes_norm"]) - float(base_means[pid])
                changes[str(pid)] = change
                if pid not in base_top5 and name != "base":
                    bench_changes.append(change)
        sc_summary["mean_minutes_change_vs_base"] = changes
        sc_summary["bench_mean_minutes_change_vs_base"] = (
            float(math.fsum(bench_changes) / len(bench_changes)) if bench_changes else None
        )

    panel_eval: dict[str, Any] | None = None
    if not synthetic_only:
        panel_eval = evaluate_panel(
            team_games,
            draw_counts=draw_counts,
            seed=seed,
            active_mode=active_mode,
            cond_sigma=cond_sigma,
            ot_probability=ot_probability,
        )

    summary: dict[str, Any] = {
        "version": VERSION,
        "issue": "#567",
        "sampler": {
            "active_mode": active_mode,
            "dependence": (
                "starter_first: systematic PPS starter set (inclusion pi_i, exactly 5), "
                "then independent bench actives with q_i=(p_play-pi_i)/(1-pi_i); "
                "conditional minutes independent clipped normals given actives, then "
                "joint capped projection to 240+25*OT and minute-by-minute lineups"
            ),
            "conditional_minutes_distribution": (
                "Normal(cond_minutes_i, sigma_i) clipped to [0.5, 48] regulation "
                "minutes; sigma_i = player cond_sd, else config sigma, else frozen "
                "default 6.0; real-data config sigma = (q95-q05)/(2*1.6448536) of "
                "#545 pooled train-residual 90% interval"
            ),
            "cond_sigma_used": cond_sigma if cond_sigma is not None else DEFAULT_CONDITIONAL_SIGMA,
            "cond_sigma_source": (
                "#545 pooled train-residual 90% interval (2023-24 train)"
                if cond_sigma is not None
                else "frozen fallback DEFAULT_CONDITIONAL_SIGMA (synthetic-only mode)"
            ),
            "ot_probability": ot_probability,
            "ot_probability_source": ot_probability_source,
            "ot_model": "ot_periods = 1 with probability ot_probability else 0; +25 team minutes and 5 slices per OT period",
            "seed": seed,
            "scenario_seed_derivation": "SeedSequence(seed).spawn(...) per scenario/team-game, recorded per scenario",
        },
        "api_surface_545": {
            "estimate_history_arm": "estimate(row, 'history', train) -> p_play, p_start_given_play, p_start, cond_minutes",
            "train_stats": "train_stats(train_rows) -> TrainStats(p_play_base, p_start_given_play_base, cond_minutes_base)",
            "residual_quantiles": "conditional_interval_quantiles(train_rows, arm, train, moved_specific=False)['90']['pooled']",
            "historical_pool": "HistoryIndex.candidate_pool / build_historical_panel (basis historical_proxy_recent_team)",
            "snapshot_members": "build_snapshot_panel (#539 GameInputSnapshot members; bases verified_roster_strict / retrospective_scenario)",
            "normalize_minutes": "normalize_minutes(raw, ot) = raw*48/(48+5*OT)",
            "verdicts_inherited": (
                "historical 2024-25 history probabilities retained (#545); "
                "2026 slices retain simple base rates + wider uncertainty (effective-n/staleness gates fail)"
            ),
        },
        "deterministic_control": (
            "raw = P(play)*cond unnormalized; renormalized = raw rescaled "
            "proportionally to 240 (#170-style, no caps)"
        ),
        "scenarios": scenario_summaries,
        "panel_eval": panel_eval,
        "panel_info": panel_info,
        "synthetic_only": synthetic_only,
        "runtime_seconds_total": time.perf_counter() - started,
    }
    resolved.mkdir(parents=True)
    evidence_path = resolved / "evidence.json"
    evidence_path.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    summary["evidence"] = {
        "evidence_json": str(evidence_path),
        "scenario_draws_per_scenario": scenario_draws,
        "draw_counts_panel": list(draw_counts) if panel_eval is not None else [],
        "panel_games": len(team_games),
    }
    return summary


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--data-root", type=Path, default=None)
    parser.add_argument("--synthetic-only", action="store_true")
    parser.add_argument("--panel-games", type=int, default=36)
    parser.add_argument("--draw-counts", type=str, default="200,1000,5000")
    parser.add_argument("--scenario-draws", type=int, default=1000)
    parser.add_argument("--seed", type=int, default=567)
    parser.add_argument("--active-mode", type=str, default=ACTIVE_MODE_STARTER_FIRST)
    args = parser.parse_args(argv)
    summary = run_cli(
        output_dir=args.output_dir,
        data_root=args.data_root,
        synthetic_only=bool(args.synthetic_only),
        panel_games=int(args.panel_games),
        draw_counts=_parse_draw_counts(str(args.draw_counts)),
        scenario_draws=int(args.scenario_draws),
        seed=int(args.seed),
        active_mode=str(args.active_mode),
    )
    print(json.dumps(summary["evidence"], indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
