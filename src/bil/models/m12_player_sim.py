"""Joint player-line simulation reconciled to team events (#569, M12.8.3).

Retrospective exploratory evidence under ``docs/research/m12-contract.md``.

STEP 0 — verified #568/#567/#558/#559 schema (the load-bearing finding)
------------------------------------------------------------------------
* ``m12_simulation.GameDraw`` carries **aggregate team counters only**
  (``TeamCounters``: trips, turnovers live/dead, made/attempted 2s and 3s,
  FTA/FTM, and-one/dead-ball counts, continuation attempts, points).
  There is **no per-event record**: no shooter, rebounder, assister or
  turnover actor per trip, no trip-to-minute-slice mapping, and no paired
  rotation draw. ``SimulationResult`` likewise returns no rotation draws:
  #568 samples rotations internally (``store_lineups=False``), consumes only
  ``regulation_minutes`` for personnel centering, and discards the lineups.
  A literal "attribute each #568 draw's events" layer is therefore
  impossible without modifying #568 (forbidden by the frozen brief).
  The adaptation frozen here (documented deviation) is a paired
  event-level generator in this module that reproduces the #568 transition
  probabilities exactly (same ``team_line(1, rates)`` derivation, same
  ``adjusted_conversions`` personnel shifts, same trip-uniform consumption
  order on the #568 main stream — OT-extension draws live on a separate
  fifth stream so paired generation is bit-identical to #568
  ``simulate_games`` counters at the same seed, regression-tested; every
  generated draw is also passed through #568's public ``reconcile_draw``
  with ``max_attempts_in_trip`` populated) and records the per-event
  stream #568 drops. Attribution then happens entirely in this layer.
* ``m12_rotations.RotationDraw`` (with ``store_lineups=True``) exposes
  ``minutes`` (incl. OT), ``regulation_minutes`` (first 48 slices, sums to
  240), ``normalized_minutes``, ``active``, ``starters``, ``ot_periods``
  and ``lineups`` (one frozenset of five per one-minute slice). This layer
  consumes the regulation lineups verbatim. Following #568's frozen choice
  not to consume #567's OT Bernoulli (a minutes-model assumption, whereas
  game OT is decided by tied scores), OT slices supplied on a
  ``RotationDraw`` are used verbatim for the OT periods they cover; any
  further OT slices are extended by minutes-weighted sampling without
  replacement over the active set (mirroring #568's reuse of
  regulation-normalised rotation weights in OT). Minutes including OT
  therefore reconcile exactly to the slices actually consumed; regulation
  minutes reconcile exactly to the #567 draw.
* #558 shot shares: ``recent_attempt_profile`` gives per-minute attempt
  rates (2PA/3PA/FTA) and shrunk conversions; the pure ``allocate_slate``
  renormalises shares over eligible players at fixed minutes.
* #559 rebound/assist/turnover shares: ``recent_reb_ast_profile`` gives
  shrunk per-opportunity rates (``oreb_rate``, ``dreb_rate`` per
  opportunity faced; ``tov_rate`` per player possession; ``ast_rate`` per
  teammate make faced); ``TeamOpportunityBudgets`` carries the projected
  totals and the team assisted share; ``allocate_slate`` absorbs shortfalls
  into explicit team categories (``oreb_team``/``dreb_team``/``tov_team``/
  ``assist_residual``). This layer reuses those rates as slice-local
  attribution weights and those categories as explicit unallocated buckets.

Frozen attribution rules (per trip, slice = the trip's one-minute slice)
------------------------------------------------------------------------
* Shot attempt (2PA or 3PA): shooter drawn among the on-court offensive
  five with weights renormalised over that slice (type-specific #558
  attempt-rate weights). A player who sits has zero weight in that slice
  and their share is redistributed exactly once within the slice.
* Free throws: a separate shooting-foul trip's FTA go to a shooter drawn
  by FT weights over the slice; and-one and dead-ball FTA belong to the
  shooter of the linked field-goal attempt (never redrawn).
* Made FG: assisted with probability ``assisted_share`` (team parameter,
  #559 trailing team assisted share in the real CLI). If assisted, the
  assister is drawn among the *other* on-court teammates by renormalised
  #559 assist weights (self-assist impossible by construction). If no
  eligible teammate has positive weight, the assist is counted in the
  explicit ``assist_unallocated`` category — never forced. Unassisted
  makes are counted separately (``unassisted_makes``).
* Rebound chance (missed FG, missed final separate-trip FT, or missed
  and-one FT): with probability ``team_oreb_share`` / ``team_dreb_share``
  the chance resolves to the explicit team category, otherwise to one
  on-court player of the rebounding team drawn by renormalised #559
  oreb/dreb weights (offensive chances to the possessing team, defensive
  chances to the defending team). Every chance resolves exactly once.
* Turnover: with probability ``team_tov_share`` to the explicit
  team-violations category, otherwise to one on-court player drawn by
  renormalised #559 per-possession turnover weights.
* Steals, blocks and personal fouls are **withheld** (typed flags, see
  ``STAT_AVAILABILITY``): the #560 channels are not wired into the #568
  event stream, so no attribution is fabricated for them. Live turnovers
  are counted at team level only.

Conservation is by construction per draw and re-asserted by
``validate_player_draw`` (typed ``PlayerReconciliationError``): player
points sum to the scoreboard per team; makes never exceed attempts;
assists have an eligible on-court teammate scorer; every rebound chance
resolves exactly once (player or team category), checked against an
independent miss tally from the shot/FT stream (missed FG + missed
and-one FT + missed final separate-trip FT per possessing side — never
from the chance events themselves); inactive and scenario-absent players
have exactly zero production; minutes including OT equal the slice
counts consumed. Failures are counted by
``simulate_player_games`` and the draw excluded *with the failure
recorded* — totals are never rescaled and draws are never silently
deleted.

CLI (refuses existing outputs and any output inside the repository
working tree; writes only to caller-chosen paths outside the repo)::

    python -m bil.models.m12_player_sim --data-root "$ROOT/data" \
        --output /tmp/m12-569/evidence.json \
        --forecasts-csv /tmp/m12-569/player-lines.csv.gz
"""

from __future__ import annotations

import argparse
import csv
import gzip
import json
import math
import time
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from pathlib import Path
from typing import Any, Literal, cast

import numpy as np
from numpy.typing import NDArray

from bil.models.m12_player_lines import (
    BOOTSTRAP_SEED,
    POISSON_FLOOR,
    monday_week,
    poisson_log_score,
)
from bil.models.m12_rotations import (
    RotationDraw,
    SamplerConfig,
    apply_scenario,
    sample_rotations,
)
from bil.models.m12_shot_allocation import BOOTSTRAP_DRAWS, _week_interval
from bil.models.m12_simulation import (
    GameDraw,
    GameSimulationInput,
    NonterminatingSequenceError,
    NumpyUniforms,
    SimulationError,
    SimulationRates,
    TeamCounters,
    UniformSource,
    adjusted_conversions,
    expected_rotation_minutes,
    personnel_deltas,
    reconcile_draw,
    synthetic_game_input,
)
from bil.models.m12_team_counts import team_line

VERSION = "m12-player-sim-issue-569-v1"
EVIDENCE_LABEL = "retrospective_proxy_development"

SIDE_HOME = 0
SIDE_AWAY = 1
SIDE_LABELS = ("home", "away")
LINEUP_SIZE = 5
REGULATION_SLICES = 48
OT_SLICES = 5
OT_MINUTES_EACH = 5.0
REGULATION_MINUTES = 48.0
QUANTILE_LEVELS = (0.10, 0.25, 0.50, 0.75, 0.90)
CORE_STATS = ("points", "attempts", "fg_makes", "rebounds", "assists", "turnovers")
CoreStat = Literal["points", "attempts", "fg_makes", "rebounds", "assists", "turnovers"]
AVAILABLE_STATS: tuple[str, ...] = CORE_STATS
WITHHELD_STATS: dict[str, str] = {
    "steals": (
        "#560 steals channel not wired into the #568 event stream "
        "(live turnovers carry no steal actor here); withheld, not fabricated"
    ),
    "blocks": (
        "#560 blocks channel not wired into the #568 event stream "
        "(missed FGA carry no blocker actor here); withheld, not fabricated"
    ),
    "personal_fouls": (
        "#560 personal-fouls channel not wired into the #568 event stream; withheld, not fabricated"
    ),
}
STAT_AVAILABILITY: dict[str, dict[str, Any]] = {
    **{stat: {"available": True, "reason": "attributed in this layer"} for stat in CORE_STATS},
    **{stat: {"available": False, "reason": reason} for stat, reason in WITHHELD_STATS.items()},
}
# Frozen explicit-category shares: PURE labelled assumptions, not estimated
# from #559 slates in this module (the real CLI keeps the same values).
# The magnitudes are of the order of the #559 documented team-category
# means, but no #559 number is traced or fitted here; the defensive share
# in particular also absorbs #559's proxy-overcount residual.
DEFAULT_TEAM_OREB_SHARE = 0.17
DEFAULT_TEAM_DREB_SHARE = 0.15
DEFAULT_TEAM_TOV_SHARE = 0.07
DEFAULT_ASSISTED_SHARE = 0.55  # frozen fallback prior (cf. #559 LEAGUE_ASSISTED_PRIOR)


class PlayerSimError(ValueError):
    """Base for all #569 player-simulation errors (a ValueError)."""


class PlayerInputError(PlayerSimError):
    """Contradictory or out-of-range player-simulation inputs."""


class PlayerReconciliationError(PlayerSimError):
    """A produced player draw violates a frozen conservation identity."""


def _check_probability(name: str, value: float) -> float:
    value = float(value)
    if not math.isfinite(value) or not 0.0 <= value <= 1.0:
        raise PlayerInputError(f"{name} must be finite and lie in [0, 1], got {value!r}")
    return value


def _check_weight(name: str, value: float) -> float:
    value = float(value)
    if not math.isfinite(value) or value < 0.0:
        raise PlayerInputError(f"{name} must be finite and nonnegative, got {value!r}")
    return value


def _check_id(name: str, value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise PlayerInputError(f"{name} must be a positive int, got {value!r}")
    return value


# --- shares ----------------------------------------------------------------------


@dataclass(frozen=True)
class PlayerShares:
    """Slice-local attribution weights for one player (renormalised per slice).

    Weights are rates, not probabilities: #558 attempt rates per minute for
    shots/FT, #559 per-opportunity rates for rebounds, per-possession rate
    for turnovers and per-teammate-make rate for assists. Within a slice
    they are renormalised over the five eligible on-court players, so the
    shares always sum to one over the slice (conservation exact).
    """

    player_id: int
    shot2_weight: float
    shot3_weight: float
    ft_weight: float
    oreb_weight: float
    dreb_weight: float
    tov_weight: float
    ast_weight: float

    def __post_init__(self) -> None:
        _check_id("player_id", self.player_id)
        for name in (
            "shot2_weight",
            "shot3_weight",
            "ft_weight",
            "oreb_weight",
            "dreb_weight",
            "tov_weight",
            "ast_weight",
        ):
            object.__setattr__(self, name, _check_weight(name, float(getattr(self, name))))

    @classmethod
    def from_profiles(
        cls,
        player_id: int,
        *,
        att_rates_per_min: Sequence[float],
        oreb_rate: float,
        dreb_rate: float,
        tov_rate: float,
        ast_rate: float,
    ) -> PlayerShares:
        """Adapt #558 attempt rates + #559 per-opportunity rates to weights."""
        if len(att_rates_per_min) != 3:
            raise PlayerInputError("att_rates_per_min must have three values (2PA, 3PA, FTA)")
        return cls(
            player_id=player_id,
            shot2_weight=float(att_rates_per_min[0]),
            shot3_weight=float(att_rates_per_min[1]),
            ft_weight=float(att_rates_per_min[2]),
            oreb_weight=float(oreb_rate),
            dreb_weight=float(dreb_rate),
            tov_weight=float(tov_rate),
            ast_weight=float(ast_rate),
        )

    def weight(self, kind: str) -> float:
        return float(getattr(self, kind))


@dataclass(frozen=True)
class TeamAttributionParams:
    """Explicit team-category and assisted-make parameters for one team."""

    assisted_share: float = DEFAULT_ASSISTED_SHARE
    team_oreb_share: float = DEFAULT_TEAM_OREB_SHARE
    team_dreb_share: float = DEFAULT_TEAM_DREB_SHARE
    team_tov_share: float = DEFAULT_TEAM_TOV_SHARE

    def __post_init__(self) -> None:
        for name in (
            "assisted_share",
            "team_oreb_share",
            "team_dreb_share",
            "team_tov_share",
        ):
            object.__setattr__(self, name, _check_probability(name, float(getattr(self, name))))


@dataclass(frozen=True)
class GameAttributionInputs:
    """Per-side shares, pools, scenario absences and team parameters."""

    shares_by_side: tuple[dict[int, PlayerShares], dict[int, PlayerShares]]
    params_by_side: tuple[TeamAttributionParams, TeamAttributionParams] = (
        TeamAttributionParams(),
        TeamAttributionParams(),
    )
    absent_by_side: tuple[frozenset[int], frozenset[int]] = (frozenset(), frozenset())

    def __post_init__(self) -> None:
        if len(self.shares_by_side) != 2 or len(self.params_by_side) != 2:
            raise PlayerInputError("attribution inputs must cover both sides")
        for side in (SIDE_HOME, SIDE_AWAY):
            for pid, shares in self.shares_by_side[side].items():
                if pid != shares.player_id:
                    raise PlayerInputError(
                        f"side {side} share key {pid!r} mismatches player_id {shares.player_id}"
                    )
            unknown_absent = set(self.absent_by_side[side]) - set(self.shares_by_side[side])
            if unknown_absent:
                raise PlayerInputError(
                    f"side {side} absent players not in pool: {sorted(unknown_absent)}"
                )

    def pool(self, side: int) -> tuple[int, ...]:
        return tuple(sorted(self.shares_by_side[side]))

    def pools(self) -> tuple[tuple[int, ...], tuple[int, ...]]:
        return self.pool(SIDE_HOME), self.pool(SIDE_AWAY)


def renormalized_shares(weights: Mapping[int, float], lineup: Sequence[int]) -> dict[int, float]:
    """Renormalise ``weights`` over ``lineup`` (slice-local; sums to 1).

    Players not in the lineup get no entry — their share is redistributed
    exactly once within the slice. With zero total weight the shares fall
    back to equal weights over the lineup (the caller flags the fallback).
    """
    eligible = sorted(set(lineup))
    if not eligible:
        raise PlayerInputError("cannot renormalise shares over an empty lineup")
    total = math.fsum(float(weights.get(pid, 0.0)) for pid in eligible)
    if total > 0.0:
        return {pid: float(weights.get(pid, 0.0)) / total for pid in eligible}
    return {pid: 1.0 / len(eligible) for pid in eligible}


# --- events (the per-trip stream #568 aggregates away) -----------------------------


@dataclass(frozen=True, slots=True)
class SimEvent:
    """One atomic simulated event. Identities (shooter/rebounder/...) are
    deliberately absent: attribution assigns them in this layer."""

    kind: Literal["turnover", "shot", "free_throw", "rebound_chance"]
    side: int  # possessing team (0 home, 1 away)
    slice_index: int
    trip_id: int
    trip_kind: Literal["turnover", "separate", "shot"]
    attempt_seq: int = -1  # shot events, and separate-trip first-FT events
    linked_attempt: int = -1  # FT events inheriting a shooter (see module docstring)
    is_three: bool = False
    made: bool = False
    live: bool = False  # turnover events
    ft_context: str = ""  # separate_first | separate_final | and_one | deadball
    rebound_offensive: bool = False  # rebound_chance events
    is_continuation: bool = False  # shot events continuing a trip

    def __post_init__(self) -> None:
        if self.side not in (SIDE_HOME, SIDE_AWAY):
            raise PlayerInputError(f"event side must be 0 or 1, got {self.side!r}")
        if self.slice_index < 0 or self.trip_id < 0:
            raise PlayerInputError("event slice_index/trip_id must be nonnegative")


@dataclass(frozen=True)
class _TripProbs:
    p_tov: float
    p_separate: float
    p_shot_start: float
    three_share: float
    and_one_per_made: float
    deadball_per_fga: float
    ft_conversion: float
    continuation: float
    tov_live_share: float


def _derive_probs(sim_rates: SimulationRates) -> _TripProbs:
    """Exact #568 derivation (``_team_model`` formulas) via the public core."""
    r = sim_rates.rates
    line = team_line(1.0, r)
    p_shot_start = max(0.0, 1.0 - line.turnovers - line.separate_trips)
    total = p_shot_start + line.turnovers + line.separate_trips
    if total <= 0:
        raise PlayerInputError("derived trip probabilities sum to zero")
    made_per_fga = r.made_two_per_fga + r.made_three_per_fga
    and_one = min(1.0, max(0.0, r.and_ones_per_fga / made_per_fga)) if made_per_fga > 0 else 0.0
    residual = r.free_throws_per_fga - 2.0 * r.separate_trips_per_fga - r.and_ones_per_fga
    return _TripProbs(
        p_tov=line.turnovers / total,
        p_separate=line.separate_trips / total,
        p_shot_start=p_shot_start / total,
        three_share=r.three_share,
        and_one_per_made=and_one,
        deadball_per_fga=max(0.0, residual),
        ft_conversion=r.ft_conversion,
        continuation=r.continuation,
        tov_live_share=sim_rates.tov_live_share,
    )


def counters_from_events(events: Sequence[SimEvent], side: int) -> TeamCounters:
    """Rebuild one side's #568 ``TeamCounters`` from the event stream."""
    trips: set[int] = set()
    separate_trips: set[int] = set()
    shot_starts: set[int] = set()
    tov_live = tov_dead = continuation_attempts = 0
    fga_two = fga_three = made_two = made_three = 0
    fta = ftm = and_one_trips = deadball_fta = 0
    for ev in events:
        if ev.side != side:
            continue
        trips.add(ev.trip_id)
        if ev.trip_kind == "separate":
            separate_trips.add(ev.trip_id)
        elif ev.trip_kind == "shot":
            shot_starts.add(ev.trip_id)
        if ev.kind == "turnover":
            if ev.live:
                tov_live += 1
            else:
                tov_dead += 1
        elif ev.kind == "shot":
            if ev.is_continuation:
                continuation_attempts += 1
            if ev.is_three:
                fga_three += 1
                if ev.made:
                    made_three += 1
            else:
                fga_two += 1
                if ev.made:
                    made_two += 1
        elif ev.kind == "free_throw":
            fta += 1
            if ev.made:
                ftm += 1
            if ev.ft_context == "and_one":
                and_one_trips += 1
            elif ev.ft_context == "deadball":
                deadball_fta += 1
    points = 2 * made_two + 3 * made_three + ftm
    return TeamCounters(
        points=points,
        trips=len(trips),
        turnovers_live=tov_live,
        turnovers_dead=tov_dead,
        separate_trips=len(separate_trips),
        shot_starts=len(shot_starts),
        continuation_attempts=continuation_attempts,
        fga_two=fga_two,
        fga_three=fga_three,
        made_two=made_two,
        made_three=made_three,
        fta=fta,
        ftm=ftm,
        and_one_trips=and_one_trips,
        deadball_fta=deadball_fta,
    )


# --- player draw records -----------------------------------------------------------


@dataclass(frozen=True)
class PlayerDrawLine:
    """One player's attributed line in one draw (both sides keyed separately,
    so overlapping synthetic ids across teams cannot collide)."""

    side: int
    player_id: int
    minutes_regulation: float
    minutes_total: float
    two_pa: int = 0
    three_pa: int = 0
    fta: int = 0
    two_pm: int = 0
    three_pm: int = 0
    ftm: int = 0
    points: int = 0
    oreb: int = 0
    dreb: int = 0
    assists: int = 0
    turnovers: int = 0

    @property
    def attempts(self) -> int:
        return self.two_pa + self.three_pa

    @property
    def fg_makes(self) -> int:
        return self.two_pm + self.three_pm

    @property
    def rebounds(self) -> int:
        return self.oreb + self.dreb

    def stat(self, name: str) -> float:
        if name == "attempts":
            return float(self.attempts)
        if name == "fg_makes":
            return float(self.fg_makes)
        if name == "rebounds":
            return float(self.rebounds)
        if name == "minutes":
            return float(self.minutes_total)
        if name == "minutes_regulation":
            return float(self.minutes_regulation)
        value = getattr(self, name)
        if not isinstance(value, (int, float)):
            raise PlayerInputError(f"unknown player-line stat {name!r}")
        return float(value)

    def to_dict(self) -> dict[str, Any]:
        return {
            "side": SIDE_LABELS[self.side],
            "side_index": self.side,
            "player_id": self.player_id,
            "minutes_regulation": self.minutes_regulation,
            "minutes_total": self.minutes_total,
            "two_pa": self.two_pa,
            "three_pa": self.three_pa,
            "fta": self.fta,
            "two_pm": self.two_pm,
            "three_pm": self.three_pm,
            "ftm": self.ftm,
            "points": self.points,
            "oreb": self.oreb,
            "dreb": self.dreb,
            "rebounds": self.rebounds,
            "assists": self.assists,
            "turnovers": self.turnovers,
            "attempts": self.attempts,
            "fg_makes": self.fg_makes,
        }


@dataclass(frozen=True)
class TeamDrawCategories:
    """Explicit unallocated team buckets for one side in one draw."""

    oreb_team: int = 0
    dreb_team: int = 0
    tov_team: int = 0
    assist_unallocated: int = 0
    unassisted_makes: int = 0
    oreb_chances: int = 0
    dreb_chances: int = 0

    def to_dict(self) -> dict[str, int]:
        return {
            "oreb_team": self.oreb_team,
            "dreb_team": self.dreb_team,
            "tov_team": self.tov_team,
            "assist_unallocated": self.assist_unallocated,
            "unassisted_makes": self.unassisted_makes,
            "oreb_chances": self.oreb_chances,
            "dreb_chances": self.dreb_chances,
        }


@dataclass(frozen=True)
class MissTally:
    """Independent miss tally for one possessing side, tallied from the
    shot/free-throw event stream (never from rebound_chance events).

    Every tally entry creates exactly one rebound chance: missed FG,
    missed and-one FT, and missed final separate-trip FT each offer a
    rebound to somebody. The validator's independent identity is
    ``own oreb_chances + opponent dreb_chances == tally.total`` per
    possessing side.
    """

    missed_fg: int = 0
    missed_and_one_ft: int = 0
    missed_final_ft: int = 0

    @property
    def total(self) -> int:
        return self.missed_fg + self.missed_and_one_ft + self.missed_final_ft

    def to_dict(self) -> dict[str, int]:
        return {
            "missed_fg": self.missed_fg,
            "missed_and_one_ft": self.missed_and_one_ft,
            "missed_final_ft": self.missed_final_ft,
            "total": self.total,
        }


@dataclass(frozen=True)
class PlayerGameDraw:
    """One reconciled paired draw: team counters + attributed player lines."""

    game_id: str
    draw_index: int
    home_points: int
    away_points: int
    ot_periods: int
    pace_draw: float
    home: TeamCounters
    away: TeamCounters
    lines: tuple[PlayerDrawLine, ...]
    team_categories: tuple[TeamDrawCategories, TeamDrawCategories]
    flags: tuple[str, ...] = ()
    miss_tallies: tuple[MissTally, MissTally] = field(
        default_factory=lambda: (MissTally(), MissTally())
    )

    def line(self, side: int, player_id: int) -> PlayerDrawLine:
        for entry in self.lines:
            if entry.side == side and entry.player_id == player_id:
                return entry
        raise PlayerInputError(f"no line for side {side} player {player_id} in draw")

    def lines_for(self, side: int) -> tuple[PlayerDrawLine, ...]:
        return tuple(entry for entry in self.lines if entry.side == side)


def validate_player_draw(
    draw: PlayerGameDraw,
    *,
    lineups: Sequence[tuple[frozenset[int], frozenset[int]]] | None = None,
    absent_by_side: tuple[frozenset[int], frozenset[int]] | None = None,
) -> None:
    """Assert every frozen per-draw conservation identity; raise typed error.

    Failures are never repaired: callers count the typed failure and exclude
    the draw (with the failure recorded), never rescale totals.
    """
    violations: list[str] = []
    expected_total_minutes = (
        REGULATION_MINUTES * LINEUP_SIZE + OT_MINUTES_EACH * LINEUP_SIZE * draw.ot_periods
    )
    for side, counters, scoreboard in (
        (SIDE_HOME, draw.home, draw.home_points),
        (SIDE_AWAY, draw.away, draw.away_points),
    ):
        label = SIDE_LABELS[side]
        cats = draw.team_categories[side]
        side_lines = draw.lines_for(side)
        if not side_lines:
            violations.append(f"{label}: no player lines")
            continue
        sums = {
            name: sum(int(entry.stat(name)) for entry in side_lines)
            for name in (
                "two_pa",
                "three_pa",
                "fta",
                "two_pm",
                "three_pm",
                "ftm",
                "points",
                "oreb",
                "dreb",
                "assists",
                "turnovers",
            )
        }
        if sums["points"] != counters.points or counters.points != scoreboard:
            violations.append(
                f"{label}: player points {sums['points']} != counters/scoreboard "
                f"{counters.points}/{scoreboard}"
            )
        if sums["two_pa"] != counters.fga_two or sums["three_pa"] != counters.fga_three:
            violations.append(f"{label}: player FGA do not match team counters")
        if sums["two_pm"] != counters.made_two or sums["three_pm"] != counters.made_three:
            violations.append(f"{label}: player FG makes do not match team counters")
        if sums["fta"] != counters.fta or sums["ftm"] != counters.ftm:
            violations.append(f"{label}: player FT do not match team counters")
        if sums["oreb"] + cats.oreb_team != cats.oreb_chances:
            violations.append(f"{label}: offensive rebound chances do not resolve exactly once")
        if sums["dreb"] + cats.dreb_team != cats.dreb_chances:
            violations.append(f"{label}: defensive rebound chances do not resolve exactly once")
        # INDEPENDENT rebound identity (B1 repair): chances for this possessing
        # side (own offensive + opponent defensive) must equal the miss tally
        # accumulated from shot/FT events — never from the chance events
        # themselves, so a missing/extra chance generation cannot self-certify.
        tally = draw.miss_tallies[side]
        opp_cats = draw.team_categories[1 - side]
        if cats.oreb_chances + opp_cats.dreb_chances != tally.total:
            violations.append(
                f"{label}: rebound chances {cats.oreb_chances + opp_cats.dreb_chances} != "
                f"independent miss tally {tally.total} (missed FG {tally.missed_fg} + "
                f"missed and-one FT {tally.missed_and_one_ft} + missed final FT "
                f"{tally.missed_final_ft})"
            )
        counter_missed_fg = (counters.fga_two - counters.made_two) + (
            counters.fga_three - counters.made_three
        )
        if tally.missed_fg != counter_missed_fg:
            violations.append(
                f"{label}: miss tally missed_fg {tally.missed_fg} != counter missed FG "
                f"{counter_missed_fg}"
            )
        if tally.missed_and_one_ft > counters.and_one_trips:
            violations.append(f"{label}: missed and-one FT tally exceeds and-one trips")
        if tally.missed_final_ft > counters.separate_trips:
            violations.append(f"{label}: missed final FT tally exceeds separate trips")
        if min(tally.missed_fg, tally.missed_and_one_ft, tally.missed_final_ft) < 0:
            violations.append(f"{label}: negative miss tally")
        if sums["turnovers"] + cats.tov_team != counters.turnovers:
            violations.append(f"{label}: turnovers do not resolve exactly once (player/violations)")
        made_fg = sums["two_pm"] + sums["three_pm"]
        if sums["assists"] + cats.assist_unallocated + cats.unassisted_makes != made_fg:
            violations.append(f"{label}: made FG do not split into assisted/unallocated/unassisted")
        reg_minutes = math.fsum(entry.minutes_regulation for entry in side_lines)
        total_minutes = math.fsum(entry.minutes_total for entry in side_lines)
        if abs(reg_minutes - 240.0) > 1e-9:
            violations.append(f"{label}: regulation minutes sum {reg_minutes} != 240")
        if abs(total_minutes - expected_total_minutes) > 1e-9:
            violations.append(
                f"{label}: minutes incl OT sum {total_minutes} != {expected_total_minutes}"
            )
        absent = (absent_by_side or (frozenset(), frozenset()))[side]
        for entry in side_lines:
            counts = (
                entry.two_pa,
                entry.three_pa,
                entry.fta,
                entry.two_pm,
                entry.three_pm,
                entry.ftm,
                entry.points,
                entry.oreb,
                entry.dreb,
                entry.assists,
                entry.turnovers,
            )
            if any(v < 0 for v in counts):
                violations.append(f"{label} player {entry.player_id}: negative count")
            if entry.two_pm > entry.two_pa or entry.three_pm > entry.three_pa:
                violations.append(f"{label} player {entry.player_id}: FG makes exceed attempts")
            if entry.ftm > entry.fta:
                violations.append(f"{label} player {entry.player_id}: FT makes exceed attempts")
            if entry.points != 2 * entry.two_pm + 3 * entry.three_pm + entry.ftm:
                violations.append(f"{label} player {entry.player_id}: points identity violated")
            if entry.minutes_total == 0.0 and any(v != 0 for v in counts):
                violations.append(
                    f"{label} player {entry.player_id}: inactive player has production"
                )
            if entry.player_id in absent and any(v != 0 for v in counts):
                violations.append(
                    f"{label} player {entry.player_id}: scenario-absent player has production"
                )
            if entry.minutes_regulation < 0 or entry.minutes_total < entry.minutes_regulation:
                violations.append(f"{label} player {entry.player_id}: incoherent minutes")
    if lineups is not None:
        slices_used = REGULATION_SLICES + OT_SLICES * draw.ot_periods
        if len(lineups) < slices_used:
            violations.append(f"lineups cover {len(lineups)} slices, need {slices_used}")
        else:
            for side in (SIDE_HOME, SIDE_AWAY):
                slice_counts: Counter[int] = Counter()
                reg_slice_counts: Counter[int] = Counter()
                for idx in range(slices_used):
                    for pid in lineups[idx][side]:
                        slice_counts[pid] += 1
                        if idx < REGULATION_SLICES:
                            reg_slice_counts[pid] += 1
                for entry in draw.lines_for(side):
                    if slice_counts.get(entry.player_id, 0) != int(entry.minutes_total):
                        violations.append(
                            f"{SIDE_LABELS[side]} player {entry.player_id}: minutes incl OT "
                            "do not match lineup slice counts"
                        )
                        break
                    if reg_slice_counts.get(entry.player_id, 0) != int(entry.minutes_regulation):
                        violations.append(
                            f"{SIDE_LABELS[side]} player {entry.player_id}: regulation minutes "
                            "do not match lineup slice counts"
                        )
                        break
                line_pids = {entry.player_id for entry in draw.lines_for(side)}
                extra = set(slice_counts) - line_pids
                if extra:
                    violations.append(
                        f"{SIDE_LABELS[side]}: lineup players without lines {sorted(extra)}"
                    )
    if violations:
        raise PlayerReconciliationError("; ".join(violations))


# --- attribution -------------------------------------------------------------------


class _AttributionState:
    """Mutable per-draw accumulators (converted to frozen lines at the end)."""

    def __init__(self, pools: tuple[tuple[int, ...], tuple[int, ...]]) -> None:
        self._data: dict[tuple[int, int], dict[str, int]] = {
            (side, pid): {name: 0 for name in self._names()}
            for side in (SIDE_HOME, SIDE_AWAY)
            for pid in pools[side]
        }

    @staticmethod
    def _names() -> tuple[str, ...]:
        return (
            "two_pa",
            "three_pa",
            "fta",
            "two_pm",
            "three_pm",
            "ftm",
            "oreb",
            "dreb",
            "assists",
            "turnovers",
        )

    def add(self, side: int, pid: int, name: str, amount: int = 1) -> None:
        key = (side, pid)
        if key not in self._data:
            raise PlayerReconciliationError(f"attributed stat to non-pool player {key}")
        self._data[key][name] += amount

    def snapshot(
        self,
        side: int,
        pid: int,
        *,
        minutes_regulation: float,
        minutes_total: float,
    ) -> PlayerDrawLine:
        values = self._data[(side, pid)]
        points = 2 * values["two_pm"] + 3 * values["three_pm"] + values["ftm"]
        return PlayerDrawLine(
            side=side,
            player_id=pid,
            minutes_regulation=minutes_regulation,
            minutes_total=minutes_total,
            two_pa=values["two_pa"],
            three_pa=values["three_pa"],
            fta=values["fta"],
            two_pm=values["two_pm"],
            three_pm=values["three_pm"],
            ftm=values["ftm"],
            points=points,
            oreb=values["oreb"],
            dreb=values["dreb"],
            assists=values["assists"],
            turnovers=values["turnovers"],
        )


def _pick(
    uniforms: UniformSource,
    weighted: Sequence[tuple[int, float]],
    *,
    flag_sink: Counter[str],
    fallback_flag: str,
) -> int:
    """Draw one player from renormalised slice weights (uniform consumption
    frozen: exactly one uniform per pick, even on the equal-weight fallback)."""
    if not weighted:
        raise PlayerReconciliationError("internal: pick from empty eligible set")
    total = math.fsum(w for _, w in weighted)
    u = uniforms.random()
    if total > 0.0:
        target = u * total
        running = 0.0
        for pid, weight in weighted:
            running += weight
            if target < running:
                return pid
        return weighted[-1][0]
    flag_sink[fallback_flag] += 1
    index = min(len(weighted) - 1, int(u * len(weighted)))
    return weighted[index][0]


def _slice_weights(
    attrib: GameAttributionInputs,
    side: int,
    lineup: frozenset[int],
    kind: str,
) -> list[tuple[int, float]]:
    shares = attrib.shares_by_side[side]
    missing = sorted(pid for pid in lineup if pid not in shares)
    if missing:
        raise PlayerInputError(f"side {SIDE_LABELS[side]} lineup players without shares: {missing}")
    return [(pid, shares[pid].weight(kind)) for pid in sorted(lineup)]


def attribute_events(
    events: Sequence[SimEvent],
    lineups: Sequence[tuple[frozenset[int], frozenset[int]]],
    *,
    attrib: GameAttributionInputs,
    uniforms: UniformSource,
    game_id: str,
    draw_index: int = 0,
    ot_periods: int = 0,
    pace_draw: float = 0.0,
) -> PlayerGameDraw:
    """Attribute one draw's event stream to on-court players; validate it.

    Uniform consumption order (frozen): events in stream order; turnover and
    rebound events draw a team-category uniform then (only when resolved to a
    player) a pick uniform; shots draw a shooter pick uniform, then, when
    made, an assisted uniform and (only when assisted with an eligible
    assister) a pick uniform; separate-trip first FT draws a shooter pick.
    """
    slices_used = REGULATION_SLICES + OT_SLICES * ot_periods
    if len(lineups) < slices_used:
        raise PlayerReconciliationError(f"lineups cover {len(lineups)} slices, need {slices_used}")
    for side in (SIDE_HOME, SIDE_AWAY):
        absent = attrib.absent_by_side[side]
        if absent:
            present = set().union(*(lineups[idx][side] for idx in range(slices_used)))
            if present & absent:
                raise PlayerReconciliationError(
                    f"side {SIDE_LABELS[side]}: scenario-absent players on court "
                    f"{sorted(present & absent)}"
                )
    pools = attrib.pools()
    state = _AttributionState(pools)
    cats = [
        dict(
            oreb_team=0,
            dreb_team=0,
            tov_team=0,
            assist_unallocated=0,
            unassisted_makes=0,
            oreb_chances=0,
            dreb_chances=0,
        )
        for _ in range(2)
    ]
    flags: Counter[str] = Counter()
    shooter_by_seq: dict[int, int] = {}
    assist_pairs: list[tuple[int, int, int]] = []  # (side, scorer, assister)
    # Independent miss tallies from shot/FT events only (B1): rebound_chance
    # events never increment these, so the validator identity is not
    # self-referential.
    miss_tallies = [dict(missed_fg=0, missed_and_one_ft=0, missed_final_ft=0) for _ in range(2)]

    def lineup_at(ev: SimEvent) -> frozenset[int]:
        if ev.slice_index >= len(lineups):
            raise PlayerReconciliationError(
                f"event slice {ev.slice_index} beyond lineups ({len(lineups)})"
            )
        return lineups[ev.slice_index][ev.side]

    for ev in events:
        side = ev.side
        params = attrib.params_by_side[side]
        if ev.kind == "turnover":
            team_u = uniforms.random()
            if team_u < params.team_tov_share:
                cats[side]["tov_team"] += 1
                continue
            pid = _pick(
                uniforms,
                _slice_weights(attrib, side, lineup_at(ev), "tov_weight"),
                flag_sink=flags,
                fallback_flag="turnover_share_fallback_equal",
            )
            state.add(side, pid, "turnovers")
        elif ev.kind == "shot":
            kind = "shot3_weight" if ev.is_three else "shot2_weight"
            shooter = _pick(
                uniforms,
                _slice_weights(attrib, side, lineup_at(ev), kind),
                flag_sink=flags,
                fallback_flag="shot_share_fallback_equal",
            )
            shooter_by_seq[ev.attempt_seq] = shooter
            state.add(side, shooter, "three_pa" if ev.is_three else "two_pa")
            if not ev.made:
                miss_tallies[side]["missed_fg"] += 1
            if ev.made:
                state.add(side, shooter, "three_pm" if ev.is_three else "two_pm")
                if uniforms.random() < params.assisted_share:
                    lineup = lineup_at(ev)
                    weighted = [
                        (pid, weight)
                        for pid, weight in _slice_weights(attrib, side, lineup_at(ev), "ast_weight")
                        if pid != shooter
                    ]
                    if sum(w for _, w in weighted) <= 0.0:
                        cats[side]["assist_unallocated"] += 1
                        flags["assist_no_eligible_assister"] += 1
                    else:
                        assister = _pick(
                            uniforms,
                            weighted,
                            flag_sink=flags,
                            fallback_flag="assist_share_fallback_equal",
                        )
                        if assister == shooter or assister not in lineup:
                            raise PlayerReconciliationError(
                                "internal: ineligible assister selected "
                                f"(assister={assister}, scorer={shooter})"
                            )
                        assist_pairs.append((side, shooter, assister))
                        state.add(side, assister, "assists")
                else:
                    cats[side]["unassisted_makes"] += 1
        elif ev.kind == "free_throw":
            if ev.ft_context == "separate_first":
                shooter = _pick(
                    uniforms,
                    _slice_weights(attrib, side, lineup_at(ev), "ft_weight"),
                    flag_sink=flags,
                    fallback_flag="ft_share_fallback_equal",
                )
                shooter_by_seq[ev.attempt_seq] = shooter
            else:
                linked_shooter = shooter_by_seq.get(ev.linked_attempt)
                if linked_shooter is None:
                    raise PlayerReconciliationError(
                        f"FT event at trip {ev.trip_id} has no linked shooter"
                    )
                shooter = linked_shooter
            state.add(side, shooter, "fta")
            if ev.made:
                state.add(side, shooter, "ftm")
            elif ev.ft_context == "and_one":
                miss_tallies[side]["missed_and_one_ft"] += 1
            elif ev.ft_context == "separate_final":
                miss_tallies[side]["missed_final_ft"] += 1
        elif ev.kind == "rebound_chance":
            rebound_side = side if ev.rebound_offensive else 1 - side
            chance_key = "oreb_chances" if ev.rebound_offensive else "dreb_chances"
            cats[rebound_side][chance_key] += 1
            rparams = attrib.params_by_side[rebound_side]
            team_share = (
                rparams.team_oreb_share if ev.rebound_offensive else rparams.team_dreb_share
            )
            if uniforms.random() < team_share:
                cats[rebound_side]["oreb_team" if ev.rebound_offensive else "dreb_team"] += 1
                continue
            lineup = lineups[ev.slice_index][rebound_side]
            kind = "oreb_weight" if ev.rebound_offensive else "dreb_weight"
            pid = _pick(
                uniforms,
                _slice_weights(attrib, rebound_side, lineup, kind),
                flag_sink=flags,
                fallback_flag="rebound_share_fallback_equal",
            )
            state.add(rebound_side, pid, "oreb" if ev.rebound_offensive else "dreb")
        else:  # pragma: no cover - Literal-guarded
            raise PlayerReconciliationError(f"unknown event kind {ev.kind!r}")

    # Internal assist-eligibility re-assertion (never forced, never self).
    for _side, scorer, assister in assist_pairs:
        if assister == scorer:
            raise PlayerReconciliationError("self-assist attributed")

    counters = (counters_from_events(events, SIDE_HOME), counters_from_events(events, SIDE_AWAY))
    lines: list[PlayerDrawLine] = []
    for side in (SIDE_HOME, SIDE_AWAY):
        for pid in pools[side]:
            reg_minutes = float(
                sum(1 for idx in range(REGULATION_SLICES) if pid in lineups[idx][side])
            )
            total_minutes = float(sum(1 for idx in range(slices_used) if pid in lineups[idx][side]))
            lines.append(
                state.snapshot(
                    side, pid, minutes_regulation=reg_minutes, minutes_total=total_minutes
                )
            )
    draw = PlayerGameDraw(
        game_id=game_id,
        draw_index=draw_index,
        home_points=counters[SIDE_HOME].points,
        away_points=counters[SIDE_AWAY].points,
        ot_periods=ot_periods,
        pace_draw=pace_draw,
        home=counters[SIDE_HOME],
        away=counters[SIDE_AWAY],
        lines=tuple(lines),
        team_categories=(
            TeamDrawCategories(**cats[SIDE_HOME]),
            TeamDrawCategories(**cats[SIDE_AWAY]),
        ),
        flags=tuple(sorted(flags)),
        miss_tallies=(
            MissTally(**miss_tallies[SIDE_HOME]),
            MissTally(**miss_tallies[SIDE_AWAY]),
        ),
    )
    validate_player_draw(draw, lineups=lineups, absent_by_side=attrib.absent_by_side)
    return draw


# --- paired event generation (mirrors #568 transitions, records events) ------------


@dataclass(frozen=True)
class PlayerSimConfig:
    n_draws: int = 1000
    seed: int = 569
    max_ot_periods: int = 4
    max_attempts_per_trip: int = 12
    rotation_cond_sigma: float | None = None

    def __post_init__(self) -> None:
        if isinstance(self.n_draws, bool) or not isinstance(self.n_draws, int) or self.n_draws <= 0:
            raise PlayerInputError("n_draws must be a positive int")
        if isinstance(self.seed, bool) or not isinstance(self.seed, int) or self.seed < 0:
            raise PlayerInputError("seed must be a nonnegative int")
        if (
            isinstance(self.max_ot_periods, bool)
            or not isinstance(self.max_ot_periods, int)
            or self.max_ot_periods < 0
        ):
            raise PlayerInputError("max_ot_periods must be a nonnegative int")
        if (
            isinstance(self.max_attempts_per_trip, bool)
            or not isinstance(self.max_attempts_per_trip, int)
            or self.max_attempts_per_trip < 1
        ):
            raise PlayerInputError("max_attempts_per_trip must be a positive int")
        if self.rotation_cond_sigma is not None and (
            not math.isfinite(float(self.rotation_cond_sigma)) or self.rotation_cond_sigma < 0
        ):
            raise PlayerInputError("rotation_cond_sigma must be finite and nonnegative")


@dataclass(frozen=True)
class PlayerGameResult:
    game_id: str
    draws: tuple[PlayerGameDraw, ...]
    n_requested: int
    n_failed: int
    failure_counts: tuple[tuple[str, int], ...]
    flag_counts: tuple[tuple[str, int], ...]
    seed: int
    runtime_seconds: float
    # Mirror of #568 SimulationResult rotation accounting.
    rotation_requested_home: int = 0
    rotation_succeeded_home: int = 0
    rotation_requested_away: int = 0
    rotation_succeeded_away: int = 0

    @property
    def n_succeeded(self) -> int:
        return len(self.draws)


def _child_seed(base_seed: int, index: int, total: int = 5) -> int:
    # Children 0-3 are prefix-stable vs spawn(3)/spawn(4) (verified), so the
    # rotation/pace/trip/attribution streams match earlier versions (and
    # #568's spawn(3) streams); child 4 is the OT-extension stream, kept off
    # the main trip stream so paired generation stays bit-identical to #568.
    child = np.random.SeedSequence(int(base_seed)).spawn(total)[index]
    return int(child.generate_state(1)[0])


def _sample_ot_slice(
    active_sorted: Sequence[int], weights: Mapping[int, float], uniforms: UniformSource
) -> frozenset[int]:
    """Five distinct actives, minutes-weighted without replacement."""
    if len(active_sorted) < LINEUP_SIZE:
        raise PlayerReconciliationError("fewer than five actives for an OT slice")
    pool = list(active_sorted)
    pool_weights = [float(weights.get(pid, 0.0)) for pid in pool]
    chosen: list[int] = []
    for _ in range(LINEUP_SIZE):
        total = math.fsum(pool_weights)
        if total > 0.0:
            target = uniforms.random() * total
            running = 0.0
            pick = len(pool) - 1
            for pos, weight in enumerate(pool_weights):
                running += weight
                if target < running:
                    pick = pos
                    break
        else:
            pick = min(len(pool) - 1, int(uniforms.random() * len(pool)))
        chosen.append(pool.pop(pick))
        pool_weights.pop(pick)
    return frozenset(chosen)


def _shot_process_events(
    events: list[SimEvent],
    *,
    side: int,
    slice_index: int,
    trip_id: int,
    probs: _TripProbs,
    conv_two: float,
    conv_three: float,
    uniforms: UniformSource,
    max_attempts: int,
    counters: list[int],  # [attempts_in_trip]
    seq_counter: list[int],  # unique monotonic attempt sequence (never reused)
    is_continuation_start: bool,
    trip_kind: Literal["separate", "shot"] = "shot",
) -> None:
    """#568 shot process (same consumption order), recording events."""
    continuation_start = is_continuation_start
    while True:
        counters[0] += 1
        if counters[0] > max_attempts:
            raise NonterminatingSequenceError(
                f"continuation chain exceeded {max_attempts} attempts in one trip"
            )
        seq = seq_counter[0]
        seq_counter[0] += 1
        is_three = uniforms.random() < probs.three_share
        made = uniforms.random() < (conv_three if is_three else conv_two)
        events.append(
            SimEvent(
                kind="shot",
                side=side,
                slice_index=slice_index,
                trip_id=trip_id,
                trip_kind=trip_kind,
                attempt_seq=seq,
                is_three=is_three,
                made=made,
                is_continuation=continuation_start,
            )
        )
        continuation_start = False
        if uniforms.random() < probs.deadball_per_fga:
            ft_made = uniforms.random() < probs.ft_conversion
            events.append(
                SimEvent(
                    kind="free_throw",
                    side=side,
                    slice_index=slice_index,
                    trip_id=trip_id,
                    trip_kind=trip_kind,
                    linked_attempt=seq,
                    made=ft_made,
                    ft_context="deadball",
                )
            )
        if made:
            if uniforms.random() < probs.and_one_per_made:
                ft_made = uniforms.random() < probs.ft_conversion
                events.append(
                    SimEvent(
                        kind="free_throw",
                        side=side,
                        slice_index=slice_index,
                        trip_id=trip_id,
                        trip_kind=trip_kind,
                        linked_attempt=seq,
                        made=ft_made,
                        ft_context="and_one",
                    )
                )
                if ft_made:
                    return
                offensive = uniforms.random() < probs.continuation
                events.append(
                    SimEvent(
                        kind="rebound_chance",
                        side=side,
                        slice_index=slice_index,
                        trip_id=trip_id,
                        trip_kind=trip_kind,
                        rebound_offensive=offensive,
                    )
                )
                if offensive:
                    continuation_start = True
                    continue
                return
            return
        offensive = uniforms.random() < probs.continuation
        events.append(
            SimEvent(
                kind="rebound_chance",
                side=side,
                slice_index=slice_index,
                trip_id=trip_id,
                trip_kind=trip_kind,
                rebound_offensive=offensive,
            )
        )
        if offensive:
            continuation_start = True
            continue
        return


def _play_trip_events(
    events: list[SimEvent],
    *,
    side: int,
    slice_index: int,
    trip_id: int,
    probs: _TripProbs,
    conv_two: float,
    conv_three: float,
    uniforms: UniformSource,
    config: PlayerSimConfig,
    seq_counter: list[int],
) -> None:
    category = uniforms.random()
    if category < probs.p_tov:
        live = uniforms.random() < probs.tov_live_share
        events.append(
            SimEvent(
                kind="turnover",
                side=side,
                slice_index=slice_index,
                trip_id=trip_id,
                trip_kind="turnover",
                live=live,
            )
        )
        return
    attempts: list[int] = [0]
    if category < probs.p_tov + probs.p_separate:
        first_seq = seq_counter[0]
        seq_counter[0] += 1
        first_made = uniforms.random() < probs.ft_conversion
        events.append(
            SimEvent(
                kind="free_throw",
                side=side,
                slice_index=slice_index,
                trip_id=trip_id,
                trip_kind="separate",
                attempt_seq=first_seq,
                made=first_made,
                ft_context="separate_first",
            )
        )
        final_made = uniforms.random() < probs.ft_conversion
        events.append(
            SimEvent(
                kind="free_throw",
                side=side,
                slice_index=slice_index,
                trip_id=trip_id,
                trip_kind="separate",
                linked_attempt=first_seq,
                made=final_made,
                ft_context="separate_final",
            )
        )
        if not final_made:
            # B1: exactly the single continuation uniform #568 draws here.
            # Every missed final FT offers a rebound chance — offensive only
            # when that uniform says so; otherwise it is a defensive chance
            # for the opponent (previously dropped, ~3.5/team-game).
            offensive = uniforms.random() < probs.continuation
            events.append(
                SimEvent(
                    kind="rebound_chance",
                    side=side,
                    slice_index=slice_index,
                    trip_id=trip_id,
                    trip_kind="separate",
                    rebound_offensive=offensive,
                )
            )
            if offensive:
                _shot_process_events(
                    events,
                    side=side,
                    slice_index=slice_index,
                    trip_id=trip_id,
                    probs=probs,
                    conv_two=conv_two,
                    conv_three=conv_three,
                    uniforms=uniforms,
                    max_attempts=config.max_attempts_per_trip,
                    counters=attempts,
                    seq_counter=seq_counter,
                    is_continuation_start=True,
                    trip_kind="separate",
                )
        return
    _shot_process_events(
        events,
        side=side,
        slice_index=slice_index,
        trip_id=trip_id,
        probs=probs,
        conv_two=conv_two,
        conv_three=conv_three,
        uniforms=uniforms,
        max_attempts=config.max_attempts_per_trip,
        counters=attempts,
        seq_counter=seq_counter,
        is_continuation_start=False,
    )


def _rotation_lineups_pair(
    home_draw: RotationDraw, away_draw: RotationDraw
) -> list[tuple[frozenset[int], frozenset[int]]]:
    if not home_draw.lineups or not away_draw.lineups:
        raise PlayerInputError(
            "rotation draws must store lineups (store_lineups=True) for attribution"
        )
    n = min(len(home_draw.lineups), len(away_draw.lineups))
    if n < REGULATION_SLICES:
        raise PlayerInputError(f"rotation draws store only {n} lineup slices (< 48)")
    pair = [(home_draw.lineups[i], away_draw.lineups[i]) for i in range(n)]
    # Regulation lineup counts must match the #567 draw exactly (tamper guard).
    for side, rot in ((SIDE_HOME, home_draw), (SIDE_AWAY, away_draw)):
        counts: Counter[int] = Counter()
        for idx in range(REGULATION_SLICES):
            counts.update(pair[idx][side])
        for pid, minutes in rot.regulation_minutes.items():
            if counts.get(pid, 0) != int(round(float(minutes))):
                raise PlayerReconciliationError(
                    f"side {SIDE_LABELS[side]} player {pid}: lineup regulation counts "
                    "disagree with RotationDraw.regulation_minutes"
                )
    return pair


def simulate_player_games(
    game: GameSimulationInput,
    attrib: GameAttributionInputs,
    config: PlayerSimConfig | None = None,
    *,
    rotation_override: tuple[RotationDraw, RotationDraw] | None = None,
) -> PlayerGameResult:
    """Generate paired (rotation, events, attribution) draws for one game.

    Seeded streams (frozen): home/away rotation samplers (children 0/1),
    pace+trip uniforms (child 2 — the #568 main stream, untouched by OT
    extension so paired generation is bit-identical to #568
    ``simulate_games`` counters at the same seed; regression-tested),
    attribution uniforms (child 3, consumed sequentially in draw/event
    order), OT-extension slice uniforms (child 4). Failed draws are
    counted by typed failure and excluded, never repaired; if every draw
    fails, the first typed error propagates.
    """
    cfg = config or PlayerSimConfig()
    started = time.perf_counter()
    home_probs = _derive_probs(game.home_rates)
    away_probs = _derive_probs(game.away_rates)
    probs = (home_probs, away_probs)
    pools = attrib.pools()
    home_rot_draws: tuple[RotationDraw, ...] = ()
    away_rot_draws: tuple[RotationDraw, ...] = ()
    rot_req_home = rot_req_away = rot_ok_home = rot_ok_away = 0
    if rotation_override is not None:
        home_rot_draws = (rotation_override[0],)
        away_rot_draws = (rotation_override[1],)
        rot_req_home = rot_req_away = rot_ok_home = rot_ok_away = cfg.n_draws
    else:
        if game.home_rotation is None or game.away_rotation is None:
            raise PlayerInputError(
                "player simulation requires home/away rotations (or rotation_override)"
            )
        for side, team_game in ((SIDE_HOME, game.home_rotation), (SIDE_AWAY, game.away_rotation)):
            roster = team_game.player_ids()
            if set(roster) != set(pools[side]):
                raise PlayerInputError(
                    f"side {SIDE_LABELS[side]} attribution pool {sorted(pools[side])} "
                    f"does not match rotation roster {sorted(roster)}"
                )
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
        home_rot_draws = home_res.draws
        away_rot_draws = away_res.draws
        rot_req_home, rot_ok_home = home_res.requested, home_res.n_succeeded
        rot_req_away, rot_ok_away = away_res.requested, away_res.n_succeeded
        if not home_rot_draws or not away_rot_draws:
            raise PlayerInputError("rotation sampler produced no succeeded draws")
    home_expected = (
        expected_rotation_minutes(game.home_rotation) if game.home_rotation is not None else None
    )
    away_expected = (
        expected_rotation_minutes(game.away_rotation) if game.away_rotation is not None else None
    )
    main_rng = np.random.default_rng(_child_seed(cfg.seed, 2))
    attrib_rng = np.random.default_rng(_child_seed(cfg.seed, 3))
    ot_rng = np.random.default_rng(_child_seed(cfg.seed, 4))
    main_uniforms = NumpyUniforms(main_rng)
    attrib_uniforms = NumpyUniforms(attrib_rng)
    ot_uniforms = NumpyUniforms(ot_rng)
    draws: list[PlayerGameDraw] = []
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
            if home_expected is not None and game.home_effects:
                home_off, home_def = personnel_deltas(
                    game.home_effects, dict(home_rot.regulation_minutes), home_expected
                )
            else:
                home_off, home_def = 0.0, 0.0
            if away_expected is not None and game.away_effects:
                away_off, away_def = personnel_deltas(
                    game.away_effects, dict(away_rot.regulation_minutes), away_expected
                )
            else:
                away_off, away_def = 0.0, 0.0
            home_adj = adjusted_conversions(game.home_rates, home_off, away_def)
            away_adj = adjusted_conversions(game.away_rates, away_off, home_def)
            convs = (
                (home_adj.conv_two, home_adj.conv_three),
                (away_adj.conv_two, away_adj.conv_three),
            )
            n_reg = max(1, round(pace_draw))
            n_ot_each = max(1, round(pace_draw * OT_MINUTES_EACH / REGULATION_MINUTES))
            events: list[SimEvent] = []
            seq_counter = [0]
            trip_counter = [0]
            team = 0 if main_uniforms.random() < 0.5 else 1
            first_team = team
            trip_ordinals = [0, 0]
            span_start_ordinal = [0]
            ot_periods = 0

            def play_period(trips_per_team: int, *, base_slice: int, span_slices: int) -> None:
                nonlocal team
                for _ in range(2 * trips_per_team):
                    # Slice within this period-span for team `team` (both teams
                    # have taken the same number of trips at each span start):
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
                        uniforms=main_uniforms,
                        config=cfg,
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
                span_start_ordinal[0] = trip_ordinals[0]  # both teams advance equally
                # OT slices: supplied rotation slices verbatim when available,
                # else minutes-weighted extension over actives.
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
                    # Both sides' slices at index len(lineups) form one slice;
                    # the index advances once per while iteration.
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
                home_off_delta=home_off,
                home_def_delta=home_def,
                away_off_delta=away_off,
                away_def_delta=away_def,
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
            draws.append(player_draw)
        except (SimulationError, PlayerSimError) as exc:
            if first_error is None:
                first_error = exc
            failures[type(exc).__name__] += 1
    if not draws:
        raise PlayerSimError(
            f"all {cfg.n_draws} player draws failed for game {game.game_id}: "
            f"{sorted(failures.items())}"
        ) from first_error
    return PlayerGameResult(
        game_id=game.game_id,
        draws=tuple(draws),
        n_requested=cfg.n_draws,
        n_failed=cfg.n_draws - len(draws),
        failure_counts=tuple(sorted(failures.items())),
        flag_counts=tuple(sorted(flag_counts.items())),
        seed=cfg.seed,
        runtime_seconds=time.perf_counter() - started,
        rotation_requested_home=rot_req_home,
        rotation_succeeded_home=rot_ok_home,
        rotation_requested_away=rot_req_away,
        rotation_succeeded_away=rot_ok_away,
    )


# --- summaries, covariance, scenario -----------------------------------------------


@dataclass(frozen=True)
class PlayerSummary:
    side: int
    player_id: int
    n_draws: int
    n_played: int
    mean_minutes_regulation: float
    mean_minutes_total: float
    unconditional_means: dict[str, float]
    conditional_means: dict[str, float] | None
    unconditional_quantiles: dict[str, dict[str, float]]
    conditional_quantiles: dict[str, dict[str, float]] | None
    mcse_unconditional: dict[str, float]

    @property
    def p_played(self) -> float:
        return self.n_played / self.n_draws if self.n_draws else 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "side": SIDE_LABELS[self.side],
            "side_index": self.side,
            "player_id": self.player_id,
            "n_draws": self.n_draws,
            "n_played": self.n_played,
            "p_played_in_draw": self.p_played,
            "mean_minutes_regulation": self.mean_minutes_regulation,
            "mean_minutes_total": self.mean_minutes_total,
            "unconditional_means": self.unconditional_means,
            "conditional_means": self.conditional_means,
            "unconditional_quantiles": self.unconditional_quantiles,
            "conditional_quantiles": self.conditional_quantiles,
            "mcse_unconditional_means": self.mcse_unconditional,
            "availability": STAT_AVAILABILITY,
        }


def _quantile_dict(values: NDArray[np.float64]) -> dict[str, float]:
    qs = np.quantile(values, QUANTILE_LEVELS)
    return {
        f"q{int(level * 100):02d}": float(q) for level, q in zip(QUANTILE_LEVELS, qs, strict=True)
    }


def summarize_draws(
    draws: Sequence[PlayerGameDraw],
    pools: tuple[tuple[int, ...], tuple[int, ...]],
) -> tuple[PlayerSummary, ...]:
    """Conditional/unconditional means, percentiles and MCSE per player."""
    if not draws:
        raise PlayerInputError("cannot summarise an empty draw set")
    out: list[PlayerSummary] = []
    for side in (SIDE_HOME, SIDE_AWAY):
        for pid in pools[side]:
            reg_minutes = np.array(
                [d.line(side, pid).minutes_regulation for d in draws], dtype=np.float64
            )
            total_minutes = np.array(
                [d.line(side, pid).minutes_total for d in draws], dtype=np.float64
            )
            played = total_minutes > 0
            uncond: dict[str, float] = {}
            cond: dict[str, float] = {}
            uncond_q: dict[str, dict[str, float]] = {}
            cond_q: dict[str, dict[str, float]] = {}
            mcse: dict[str, float] = {}
            for stat in CORE_STATS:
                values = np.array([d.line(side, pid).stat(stat) for d in draws], dtype=np.float64)
                uncond[stat] = float(np.mean(values))
                mcse[stat] = (
                    float(np.std(values, ddof=1) / math.sqrt(len(values)))
                    if len(values) > 1
                    else 0.0
                )
                uncond_q[stat] = _quantile_dict(values)
                if bool(np.any(played)):
                    cond_values = values[played]
                    cond[stat] = float(np.mean(cond_values))
                    cond_q[stat] = _quantile_dict(cond_values)
            if not bool(np.any(played)):
                cond = {}
                cond_q = {}
            out.append(
                PlayerSummary(
                    side=side,
                    player_id=pid,
                    n_draws=len(draws),
                    n_played=int(np.sum(played)),
                    mean_minutes_regulation=float(np.mean(reg_minutes)),
                    mean_minutes_total=float(np.mean(total_minutes)),
                    unconditional_means=uncond,
                    conditional_means=cond if cond else None,
                    unconditional_quantiles=uncond_q,
                    conditional_quantiles=cond_q if cond_q else None,
                    mcse_unconditional=mcse,
                )
            )
    return tuple(out)


def covariance_matrix(
    draws: Sequence[PlayerGameDraw], side: int, player_ids: Sequence[int], *, stat: str = "points"
) -> dict[str, Any]:
    """Within-team covariance/correlation of one stat across draws."""
    if len(player_ids) < 2 or not draws:
        raise PlayerInputError("covariance needs at least two players and one draw")
    matrix = np.array(
        [[d.line(side, pid).stat(stat) for pid in player_ids] for d in draws],
        dtype=np.float64,
    )
    if len(draws) > 1:
        cov = np.cov(matrix, rowvar=False, ddof=1)
        # Manual correlation: constant players (e.g. a forced-out creator in
        # the scenario) have undefined correlation, reported as 0 off-diagonal
        # rather than NaN (which would corrupt JSON evidence).
        sd = np.sqrt(np.maximum(np.diag(np.atleast_2d(cov)), 0.0))
        denom = np.outer(sd, sd)
        corr = np.divide(
            cov, denom, out=np.zeros_like(np.asarray(cov, dtype=np.float64)), where=denom > 0
        )
        for i in range(len(player_ids)):
            corr[i, i] = 1.0 if sd[i] > 0 else 0.0
    else:
        cov = np.zeros((len(player_ids), len(player_ids)))
        corr = np.eye(len(player_ids))
    cov = np.atleast_2d(np.asarray(cov, dtype=np.float64))
    corr = np.atleast_2d(np.asarray(corr, dtype=np.float64))
    return {
        "side": SIDE_LABELS[side],
        "player_ids": list(player_ids),
        "stat": stat,
        "n_draws": len(draws),
        "covariance": [[float(v) for v in row] for row in cov],
        "correlation": [[float(v) for v in row] for row in corr],
        "means": {str(pid): float(np.mean(matrix[:, j])) for j, pid in enumerate(player_ids)},
        "independence_baseline_off_diagonal": 0.0,
        "note": (
            "deterministic #558/#559 point forecasts have zero cross-player "
            "covariance by construction (independent point forecasts); joint "
            "draws produce the covariance above"
        ),
    }


def top_creator_id(attrib: GameAttributionInputs, side: int) -> int:
    """Primary creator: highest assist+turnover weight (handler definition)."""
    shares = attrib.shares_by_side[side]
    return max(
        sorted(shares),
        key=lambda pid: (shares[pid].ast_weight + shares[pid].tov_weight, -pid),
    )


def force_out_top_creator(
    game: GameSimulationInput, attrib: GameAttributionInputs, *, side: int = SIDE_HOME
) -> tuple[GameSimulationInput, int, GameAttributionInputs]:
    """#567 scenario: confirmed-out top creator on one side.

    The creator's minutes are reallocated by the #567 sampler over the
    remaining roster; attribution pools keep the creator (explicitly
    scenario-absent) so the zero-production assert is exercised.
    """
    creator = top_creator_id(attrib, side)
    rotation = game.home_rotation if side == SIDE_HOME else game.away_rotation
    if rotation is None:
        raise PlayerInputError("force-out scenario requires a rotation input on that side")
    scenario_players = apply_scenario(rotation.players, confirmed_outs=(creator,))
    scenario_rotation = replace(rotation, players=scenario_players)
    if side == SIDE_HOME:
        new_game = replace(game, home_rotation=scenario_rotation)
        absent = (attrib.absent_by_side[SIDE_HOME] | {creator}, attrib.absent_by_side[SIDE_AWAY])
    else:
        new_game = replace(game, away_rotation=scenario_rotation)
        absent = (attrib.absent_by_side[SIDE_HOME], attrib.absent_by_side[SIDE_AWAY] | {creator})
    new_attrib = replace(attrib, absent_by_side=absent)
    return new_game, creator, new_attrib


def scenario_delta(
    baseline: Sequence[PlayerSummary],
    scenario: Sequence[PlayerSummary],
    *,
    side: int,
    absent_player_id: int,
    named_player_ids: Sequence[int],
) -> dict[str, Any]:
    """Mean deltas (scenario minus baseline) for named teammates + absent."""
    base = {(s.side, s.player_id): s for s in baseline}
    scen = {(s.side, s.player_id): s for s in scenario}

    def delta_for(pid: int) -> dict[str, Any]:
        b = base[(side, pid)]
        s = scen[(side, pid)]
        return {
            "player_id": pid,
            "baseline_unconditional_means": b.unconditional_means,
            "scenario_unconditional_means": s.unconditional_means,
            "delta": {
                stat: s.unconditional_means[stat] - b.unconditional_means[stat]
                for stat in CORE_STATS
            },
            "baseline_mean_minutes_total": b.mean_minutes_total,
            "scenario_mean_minutes_total": s.mean_minutes_total,
        }

    return {
        "side": SIDE_LABELS[side],
        "absent_player_id": absent_player_id,
        "absent_player": delta_for(absent_player_id),
        "named_teammates": [delta_for(pid) for pid in named_player_ids],
    }


# --- scoring vs deterministic forecasts ----------------------------------------------


def nb_log_score(actual: float, mean: float, r: float | None) -> float:
    """Negative-binomial-2 log pmf (variance mu + mu^2/r); Poisson if r None."""
    mu = max(float(mean), POISSON_FLOOR)
    if r is None:
        return poisson_log_score(actual, mu)
    x = float(actual)
    return float(
        math.lgamma(x + r)
        - math.lgamma(r)
        - math.lgamma(x + 1.0)
        + r * math.log(r / (r + mu))
        + (x * math.log(mu / (r + mu)) if x > 0 else 0.0)
    )


def estimate_nb_r(mus: Sequence[float], variances: Sequence[float]) -> float | None:
    """Pooled method-of-moments r (frozen clip [0.5, 50]); None = Poisson."""
    numerator = 0.0
    denominator = 0.0
    for mu, var in zip(mus, variances, strict=True):
        if var > mu and mu > 0:
            numerator += mu * mu
            denominator += var - mu
    if denominator <= 0 or numerator <= 0:
        return None
    return min(50.0, max(0.5, numerator / denominator))


@dataclass(frozen=True)
class CalibrationRow569:
    game_id: str
    team_id: str
    side: int
    player_id: int
    role: str  # starter_proxy | bench_proxy (top-5 expected minutes per side-game)
    expected_minutes: float
    actual: dict[str, float | None]
    sim_mean: dict[str, float]  # minutes-matched unconditional sim means
    det_mean: dict[str, float]
    sim_variance: dict[str, float]
    sim_q10: dict[str, float]
    sim_q90: dict[str, float]
    sim_q25: dict[str, float]
    sim_q75: dict[str, float]
    game_date: date = date(2024, 10, 22)


def _score_stat(rows: Sequence[CalibrationRow569], stat: str, r: float | None) -> dict[str, Any]:
    n = 0
    abs_sim = abs_det = bias_sim = 0.0
    pois_sim = pois_det = nb_sim = nb_det = 0.0
    cov80 = cov50 = 0
    # Paired Monday-week ΔMAE sums (contract machinery reused from
    # #558/#559: monday_week + _week_interval, seed 535, 10,000 draws).
    week_delta_sums: dict[date, float] = {}
    week_counts: dict[date, int] = {}
    for row in rows:
        actual = row.actual.get(stat)
        if actual is None:
            continue
        n += 1
        sim = float(row.sim_mean[stat])
        det = float(row.det_mean[stat])
        abs_sim += abs(sim - actual)
        abs_det += abs(det - actual)
        week = monday_week(row.game_date)
        week_delta_sums[week] = week_delta_sums.get(week, 0.0) + (
            abs(sim - actual) - abs(det - actual)
        )
        week_counts[week] = week_counts.get(week, 0) + 1
        bias_sim += sim - actual
        pois_sim += poisson_log_score(actual, sim)
        pois_det += poisson_log_score(actual, det)
        nb_sim += nb_log_score(actual, sim, r)
        nb_det += nb_log_score(actual, det, r)
        if row.sim_q10[stat] <= actual <= row.sim_q90[stat]:
            cov80 += 1
        if row.sim_q25[stat] <= actual <= row.sim_q75[stat]:
            cov50 += 1
    if n == 0:
        return {"stat": stat, "n": 0, "mae_sim": None, "mae_det": None}
    mae_sim = abs_sim / n
    mae_det = abs_det / n
    ci = _week_interval(week_delta_sums, week_counts, draws=BOOTSTRAP_DRAWS, seed=BOOTSTRAP_SEED)
    return {
        "stat": stat,
        "n": n,
        "mae_sim": mae_sim,
        "mae_det": mae_det,
        "delta_mae_sim_minus_det": mae_sim - mae_det,
        "relative_reduction_mae": ((mae_det - mae_sim) / mae_det) if mae_det > 0 else None,
        "paired_week_delta_mae": {
            "delta_mae": mae_sim - mae_det,
            "ci95_week": [ci[0], ci[1]] if ci is not None else None,
            "n_weeks": len(week_counts),
            "bootstrap_draws": BOOTSTRAP_DRAWS,
            "seed": BOOTSTRAP_SEED,
            "definition": (
                "paired candidate-minus-control MAE delta, Monday-week "
                "resampling (10,000 draws, seed 535) via #558 _week_interval"
            ),
        },
        "bias_sim": bias_sim / n,
        "poisson_log_score_sim": pois_sim / n,
        "poisson_log_score_det": pois_det / n,
        "delta_poisson": pois_sim / n - pois_det / n,
        "nb_log_score_sim": nb_sim / n,
        "nb_log_score_det": nb_det / n,
        "delta_nb": nb_sim / n - nb_det / n,
        "nb_r": r,
        "coverage80_sim": cov80 / n,
        "coverage50_sim": cov50 / n,
    }


def score_calibration(rows: Sequence[CalibrationRow569]) -> dict[str, Any]:
    """Per-stat sim-vs-deterministic scores at matched minutes + role slices."""
    stats: dict[str, Any] = {}
    for stat in CORE_STATS:
        usable = [row for row in rows if row.actual.get(stat) is not None]
        r = estimate_nb_r(
            [row.sim_mean[stat] for row in usable],
            [row.sim_variance[stat] for row in usable],
        )
        stats[stat] = _score_stat(rows, stat, r)
    by_role: dict[str, Any] = {}
    for role in ("starter_proxy", "bench_proxy"):
        subset = [row for row in rows if row.role == role]
        by_role[role] = {
            stat: _score_stat(subset, stat, stats[stat].get("nb_r")) for stat in CORE_STATS
        }
    return {
        "overall": stats,
        "by_role": by_role,
        "n_rows": len(rows),
        "matched_minutes_note": (
            "sim MEANS are rescaled to expected minutes for scoring; sim "
            "variances, quantiles and interval coverage are the UNSCALED "
            "unconditional draw quantiles/variances (not minutes-matched)"
        ),
    }


CONTRACT_MIN_RELATIVE_REDUCTION = 0.01
CONTRACT_MIN_NONEMPTY_WEEKS = 20


def verdicts_from_scores(scores: Mapping[str, Any]) -> dict[str, Any]:
    """Frozen per-stat verdicts under the m12-contract adoption gates.

    Contract (docs/research/m12-contract.md, "Other outputs"): adoption of a
    replacement requires ≥1% relative loss reduction AND upper paired
    Monday-week bound below zero AND ≥20 nonempty weeks AND independent
    reproduction; otherwise insufficient evidence. The first three gates are
    computable here from the paired-week scores; independent reproduction
    is an external gate recorded as a note, never self-claimed. Interval
    labels are diagnostics: coverage within ±0.10 of nominal is
    ``calibrated_diagnostic``, otherwise over/undercover — note inclusive
    (≤) quantile coverage mechanically over-covers for discrete counts, so
    slight over-coverage is expected, not adoption evidence.
    """
    overall = scores.get("overall", {})
    verdicts: dict[str, Any] = {}
    for stat in CORE_STATS:
        cell = overall.get(stat, {})
        reasons: list[str] = []
        n = int(cell.get("n", 0))
        mae_sim = cell.get("mae_sim")
        mae_det = cell.get("mae_det")
        cov80 = cell.get("coverage80_sim")
        cov50 = cell.get("coverage50_sim")
        paired = cell.get("paired_week_delta_mae") or {}
        ci = paired.get("ci95_week")
        n_weeks = int(paired.get("n_weeks", 0) or 0)
        rel = cell.get("relative_reduction_mae")
        gates: dict[str, Any] = {
            "relative_reduction_at_least_1pct": bool(
                rel is not None and float(rel) >= CONTRACT_MIN_RELATIVE_REDUCTION
            ),
            "week_ci_upper_below_zero": bool(ci is not None and float(ci[1]) < 0.0),
            "at_least_20_nonempty_weeks": bool(n_weeks >= CONTRACT_MIN_NONEMPTY_WEEKS),
            "independent_reproduction": "external_gate_not_self_claimed",
        }
        if n < 20 or mae_sim is None or mae_det is None:
            reasons.append(f"insufficient scored rows (n={n})")
            mean_verdict = "insufficient_evidence_retain_deterministic"
        elif n_weeks < CONTRACT_MIN_NONEMPTY_WEEKS:
            reasons.append(
                f"only {n_weeks} nonempty Monday-weeks (< {CONTRACT_MIN_NONEMPTY_WEEKS} "
                "contract gate); insufficient evidence"
            )
            mean_verdict = "insufficient_evidence_retain_deterministic"
        elif not gates["relative_reduction_at_least_1pct"]:
            reasons.append(
                f"relative MAE reduction {float(rel) if rel is not None else float('nan'):.4%} "
                f"< {CONTRACT_MIN_RELATIVE_REDUCTION:.0%} contract gate "
                f"(sim MAE {float(mae_sim):.4f} vs det {float(mae_det):.4f})"
            )
            mean_verdict = "withheld_retain_deterministic"
        elif not gates["week_ci_upper_below_zero"]:
            reasons.append(
                f"paired week 95% CI upper {float(ci[1]) if ci else float('nan'):.4f} "
                "not below zero (contract gate)"
            )
            mean_verdict = "withheld_retain_deterministic"
        else:
            mean_verdict = "adopt_joint_sim_means"
        if n < 20 or cov80 is None:
            reasons.append(f"insufficient rows for interval diagnostic (n={n})")
            interval_verdict = "withheld_intervals"
        elif 0.70 <= float(cov80) <= 0.90:
            interval_verdict = "calibrated_diagnostic"
        elif float(cov80) > 0.90:
            interval_verdict = "overcover_diagnostic"
            reasons.append(
                "80% coverage above nominal+0.10 (inclusive-quantile coverage "
                "mechanically over-covers discrete counts; diagnostic only)"
            )
        else:
            interval_verdict = "undercover_diagnostic"
            reasons.append("80% coverage below nominal-0.10")
        verdicts[stat] = {
            "mean_verdict": mean_verdict,
            "interval_verdict": interval_verdict,
            "reasons": reasons,
            "mae_sim": mae_sim,
            "mae_det": mae_det,
            "relative_reduction_mae": rel,
            "ci95_week_delta_mae": ci,
            "n_weeks": n_weeks,
            "gates": gates,
            "coverage80_sim": cov80,
            "coverage50_sim": cov50,
        }
    for stat, reason in WITHHELD_STATS.items():
        verdicts[stat] = {
            "mean_verdict": "withheld",
            "interval_verdict": "withheld",
            "reasons": [reason],
        }
    return verdicts


def synthetic_attribution(game: GameSimulationInput) -> GameAttributionInputs:
    """Frozen synthetic shares on the #568 synthetic rosters (both sides)."""
    # pid: (shot2, shot3, ft, oreb, dreb, tov, ast)
    spec: dict[int, tuple[float, float, float, float, float, float, float]] = {
        1: (0.30, 0.28, 0.25, 0.12, 0.18, 0.30, 0.35),
        2: (0.22, 0.20, 0.18, 0.10, 0.16, 0.20, 0.20),
        3: (0.18, 0.18, 0.16, 0.12, 0.15, 0.14, 0.10),
        4: (0.16, 0.12, 0.12, 0.14, 0.14, 0.10, 0.06),
        5: (0.14, 0.10, 0.10, 0.16, 0.12, 0.08, 0.05),
        6: (0.18, 0.08, 0.08, 0.08, 0.10, 0.12, 0.12),
        7: (0.14, 0.07, 0.06, 0.07, 0.10, 0.10, 0.08),
        8: (0.12, 0.06, 0.06, 0.06, 0.09, 0.09, 0.06),
        9: (0.10, 0.05, 0.05, 0.05, 0.08, 0.08, 0.05),
        10: (0.09, 0.04, 0.04, 0.05, 0.07, 0.07, 0.04),
        11: (0.08, 0.04, 0.04, 0.04, 0.06, 0.06, 0.03),
        12: (0.07, 0.03, 0.03, 0.04, 0.06, 0.06, 0.03),
    }
    params = TeamAttributionParams()
    sides: list[dict[int, PlayerShares]] = []
    for rotation in (game.home_rotation, game.away_rotation):
        if rotation is None:
            raise PlayerInputError("synthetic attribution requires both rotations")
        side_shares: dict[int, PlayerShares] = {}
        for pid in rotation.player_ids():
            weights = spec.get(pid, (0.10, 0.05, 0.05, 0.05, 0.08, 0.08, 0.04))
            side_shares[pid] = PlayerShares(
                player_id=pid,
                shot2_weight=weights[0],
                shot3_weight=weights[1],
                ft_weight=weights[2],
                oreb_weight=weights[3],
                dreb_weight=weights[4],
                tov_weight=weights[5],
                ast_weight=weights[6],
            )
        sides.append(side_shares)
    return GameAttributionInputs(
        shares_by_side=(sides[SIDE_HOME], sides[SIDE_AWAY]),
        params_by_side=(params, params),
    )


STEP0_SCHEMA_MAP: dict[str, Any] = {
    "m12_simulation.GameDraw": (
        "aggregate TeamCounters + scores/pace/OT only; NO per-event "
        "shooter/rebounder/assister, NO trip->slice map, NO paired rotation draw returned"
    ),
    "m12_simulation.SimulationResult": (
        "draws + failure counts + deltas; rotation draws sampled internally "
        "(store_lineups=False) and discarded except personnel deltas"
    ),
    "m12_rotations.RotationDraw": (
        "minutes incl OT, regulation_minutes (48 slices, sum 240), "
        "normalized_minutes, active, starters, ot_periods, lineups per 1-min slice "
        "when store_lineups=True"
    ),
    "m12_shot_allocation": (
        "recent_attempt_profile att_rates_per_min (2PA/3PA/FTA) + conv; "
        "pure allocate_slate renormalises shares over eligible players"
    ),
    "m12_rebound_assist": (
        "recent_reb_ast_profile oreb/dreb/tov/ast per-opportunity rates; "
        "TeamOpportunityBudgets totals + assisted_share; explicit team categories"
    ),
    "m12_sparse_defense_560": (
        "steals/blocks/PF channels exist as deterministic rates but are NOT "
        "wired into the #568 event stream; withheld in #569 (see WITHHELD_STATS)"
    ),
    "consequence": (
        "#569 generates paired event-level draws mirroring #568 transitions "
        "(public reconcile_draw asserted per draw) and attributes identities "
        "in its own layer; regulation minutes = #567 draw exactly, OT slices "
        "supplied-by-draw verbatim or minutes-weighted extension (#568 OT reuse)"
    ),
}


# --- real-data bounded loader (lazy; never at import) -------------------------------


@dataclass(frozen=True)
class _RealSlate:
    game: GameSimulationInput
    attrib: GameAttributionInputs
    actuals: dict[tuple[int, int], dict[str, float | None]]
    det_means: dict[tuple[int, int], dict[str, float]]
    expected_minutes: dict[tuple[int, int], float]
    roles: dict[tuple[int, int], str]
    team_ids: tuple[str, str]
    game_date: date = date(2024, 10, 22)


def _f_or_none(value: Any) -> float | None:
    return None if value is None else float(value)


def _load_real_slates(
    data_root: Path,
    *,
    max_games: int,
    panel_games: int,
    event_mode: Literal["walk_forward", "priors"],
) -> tuple[list[_RealSlate], dict[str, Any]]:
    """Bounded #568 40-game slice + #558/#559 profiles + deterministic cores.

    Shares are the pure #558/#559 recent-profile estimators (strictly-earlier
    last-ten windows, expanding league shrinkage) evaluated at each selected
    game's date. Deterministic comparators are the pure #558 ``allocate_slate``
    (``neutral_shares_alloc``) and #559 ``allocate_slate``
    (``opportunity_alloc``) cores at the #567 expected (renormalised-240)
    minutes, with team budgets from the #568 ``team_line`` core at the game's
    pace (labelled deviation from the #559 adapter budgets, which set
    separate/and-one trips to zero; see research doc). Actuals come from the
    same appearance loader #558/#559 use; absence from a game's appearance
    list scores as the labelled proxy zero for pool players.
    """
    from bil.models import m12_rebound_assist as rb
    from bil.models import m12_shot_allocation as shot
    from bil.models.m12_player_lines import _load_pinned_possessions_and_pace
    from bil.models.m12_simulation import load_real_calibration_games

    started = time.perf_counter()
    calibration_games, load_info, _configs = load_real_calibration_games(
        data_root,
        max_games=max_games,
        panel_games=panel_games,
        event_mode=event_mode,
    )
    from bil.models.darko.validation import _load_all_logs_and_games
    from bil.models.expected_impact_outer import ADDENDUM, parse_config

    logs, _games = _load_all_logs_and_games(data_root / "raw", parse_config(ADDENDUM.read_text()))
    possessions, _pace_by_season, _digests = _load_pinned_possessions_and_pace(data_root)
    appearances: list[Any] = []
    for season in sorted(logs):
        appearances.extend(logs[season])
    appearances.sort(key=lambda a: (a.game_date, a.game_id, str(a.player_id)))

    appearance_by_key: dict[tuple[str, str, int], Any] = {}
    team_game_totals: dict[tuple[str, str], shot.BoxAgg] = {}
    team_game_ast: dict[tuple[str, str], float] = {}
    team_game_dates_by_key: dict[tuple[str, str], Any] = {}
    for app in appearances:
        if app.season_type != "regular":
            continue
        pid = int(app.player_id)
        appearance_by_key[(app.game_id, app.team_id, pid)] = app
        team_game_dates_by_key[(app.game_id, app.team_id)] = app.game_date
        key = (app.game_id, app.team_id)
        agg = team_game_totals.get(key, shot.BoxAgg())
        team_game_totals[key] = shot.BoxAgg(
            fga=agg.fga + (0.0 if app.fga is None else float(app.fga)),
            fgm=agg.fgm + (0.0 if app.fgm is None else float(app.fgm)),
            fg3a=agg.fg3a + (0.0 if app.fg3a is None else float(app.fg3a)),
            fg3m=agg.fg3m + (0.0 if app.fg3m is None else float(app.fg3m)),
            fta=agg.fta + (0.0 if app.fta is None else float(app.fta)),
            ftm=agg.ftm + (0.0 if app.ftm is None else float(app.ftm)),
            tov=agg.tov + (0.0 if app.tov is None else float(app.tov)),
            oreb=agg.oreb + (0.0 if app.oreb is None else float(app.oreb)),
        )
        team_game_ast[key] = team_game_ast.get(key, 0.0) + (
            0.0 if app.ast is None else float(app.ast)
        )

    def proxy_opp(agg: shot.BoxAgg) -> float:
        return max(0.0, agg.fga - agg.fgm) + max(0.0, agg.fta - agg.ftm)

    history559: dict[int, list[rb.RebAstHistory]] = {}
    history558: dict[int, list[shot.HistoryCount]] = {}
    for app in appearances:
        if app.season_type != "regular":
            continue
        pid = int(app.player_id)
        minutes = float(app.minutes_ms) / 60_000.0
        own_agg = team_game_totals.get((app.game_id, app.team_id), shot.BoxAgg())
        opp_agg = team_game_totals.get((app.game_id, app.opp_team_id), shot.BoxAgg())
        history559.setdefault(pid, []).append(
            rb.RebAstHistory(
                game_date=app.game_date,
                player_id=pid,
                team_id=app.team_id,
                minutes=minutes,
                possessions=possessions.get((app.game_id, str(pid))),
                oreb=_f_or_none(app.oreb),
                dreb=_f_or_none(app.dreb),
                ast=_f_or_none(app.ast),
                tov=_f_or_none(app.tov),
                fgm=_f_or_none(app.fgm),
                team_oreb_opp=proxy_opp(own_agg),
                team_dreb_opp=proxy_opp(opp_agg),
                team_fgm=float(own_agg.fgm),
            )
        )
        fga, fg3a = _f_or_none(app.fga), _f_or_none(app.fg3a)
        fgm, fg3m = _f_or_none(app.fgm), _f_or_none(app.fg3m)
        att = (
            None if fga is None or fg3a is None else fga - fg3a,
            fg3a,
            _f_or_none(app.fta),
        )
        made = (
            None if fgm is None or fg3m is None else fgm - fg3m,
            fg3m,
            _f_or_none(app.ftm),
        )
        history558.setdefault(pid, []).append(
            shot.HistoryCount(
                game_date=app.game_date,
                player_id=pid,
                team_id=app.team_id,
                minutes=minutes,
                attempts=att,
                makes=made,
            )
        )

    # Expanding league snapshots at selected game dates (strictly earlier).
    game_dates: dict[str, Any] = {}
    for entry in calibration_games:
        gid = entry.game.game_id
        any_app = next((a for a in appearances if a.game_id == gid), None)
        if any_app is not None:
            game_dates[gid] = any_app.game_date
    selected_dates = sorted(set(game_dates.values()))
    apps_by_date: dict[Any, list[Any]] = {}
    for app in appearances:
        if app.season_type == "regular":
            apps_by_date.setdefault(app.game_date, []).append(app)
    sorted_dates = sorted(apps_by_date)
    league_snapshot: dict[
        Any,
        tuple[
            tuple[float, ...],
            tuple[float, ...],
            tuple[float, float, float, float],
            float,
        ],
    ] = {}
    lg_att = [0.0, 0.0, 0.0]
    lg_made = [0.0, 0.0, 0.0]
    lg_att_min = [0.0, 0.0, 0.0]
    lg_oreb = lg_dreb = lg_tov = lg_ast = 0.0
    lg_oreb_exp = lg_dreb_exp = lg_poss = lg_ast_exp = 0.0
    lg_team_ast = lg_team_fgm = 0.0
    pointer = 0
    failures: Counter[str] = Counter()
    for origin in selected_dates:
        while pointer < len(sorted_dates) and sorted_dates[pointer] < origin:
            for app in apps_by_date[sorted_dates[pointer]]:
                if float(app.minutes_ms) <= 0:
                    continue
                pid = int(app.player_id)
                minutes = float(app.minutes_ms) / 60_000.0
                share = minutes / 48.0
                own_opp = proxy_opp(team_game_totals.get((app.game_id, app.team_id), shot.BoxAgg()))
                opp_opp = proxy_opp(
                    team_game_totals.get((app.game_id, app.opp_team_id), shot.BoxAgg())
                )
                if app.oreb is not None:
                    lg_oreb += float(app.oreb)
                    lg_oreb_exp += own_opp * share
                if app.dreb is not None:
                    lg_dreb += float(app.dreb)
                    lg_dreb_exp += opp_opp * share
                poss = possessions.get((app.game_id, str(pid)))
                if app.tov is not None and poss is not None:
                    lg_tov += float(app.tov)
                    lg_poss += poss
                if app.ast is not None and app.fgm is not None:
                    lg_ast += float(app.ast)
                    own_agg = team_game_totals.get((app.game_id, app.team_id), shot.BoxAgg())
                    lg_ast_exp += max(0.0, own_agg.fgm - float(app.fgm)) * share
                    lg_team_ast += float(app.ast)
                    lg_team_fgm += float(app.fgm)
                fga, fg3a = _f_or_none(app.fga), _f_or_none(app.fg3a)
                fgm, fg3m = _f_or_none(app.fgm), _f_or_none(app.fg3m)
                att = (
                    None if fga is None or fg3a is None else fga - fg3a,
                    fg3a,
                    _f_or_none(app.fta),
                )
                made = (
                    None if fgm is None or fg3m is None else fgm - fg3m,
                    fg3m,
                    _f_or_none(app.ftm),
                )
                for j in range(3):
                    att_j = att[j]
                    if att_j is not None:
                        lg_att[j] += float(att_j)
                        lg_att_min[j] += minutes
                        made_j = made[j]
                        if made_j is not None:
                            lg_made[j] += float(made_j)
            pointer += 1
        league_att_rates = tuple(
            lg_att[j] / lg_att_min[j] if lg_att_min[j] > 0 else 0.0 for j in range(3)
        )
        league_convs = tuple(
            min(1.0, max(0.0, lg_made[j] / lg_att[j])) if lg_att[j] > 0 else 0.0 for j in range(3)
        )
        league_reb = (
            lg_oreb / lg_oreb_exp if lg_oreb_exp > 0 else 0.0,
            lg_dreb / lg_dreb_exp if lg_dreb_exp > 0 else 0.0,
            lg_tov / lg_poss if lg_poss > 0 else 0.0,
            lg_ast / lg_ast_exp if lg_ast_exp > 0 else 0.0,
        )
        league_assisted = min(1.0, max(0.0, lg_team_ast / lg_team_fgm)) if lg_team_fgm > 0 else 0.55
        league_snapshot[origin] = (
            league_att_rates,
            league_convs,
            league_reb,
            league_assisted,
        )

    # Trailing team-game lists for assisted shares (strictly earlier dates).
    team_dates: dict[str, list[Any]] = {}
    team_ast_list: dict[str, list[float]] = {}
    team_fgm_list: dict[str, list[float]] = {}
    for (gid, team), agg in team_game_totals.items():
        day = team_game_dates_by_key.get((gid, team))
        if day is None:
            continue
        team_dates.setdefault(team, []).append(day)
        team_ast_list.setdefault(team, []).append(team_game_ast.get((gid, team), 0.0))
        team_fgm_list.setdefault(team, []).append(float(agg.fgm))
    for team in team_dates:
        order = sorted(range(len(team_dates[team])), key=lambda i: team_dates[team][i])
        team_dates[team] = [team_dates[team][i] for i in order]
        team_ast_list[team] = [team_ast_list[team][i] for i in order]
        team_fgm_list[team] = [team_fgm_list[team][i] for i in order]

    slates: list[_RealSlate] = []
    for entry in calibration_games:
        game = entry.game
        gid = game.game_id
        origin = game_dates.get(gid)
        if origin is None or game.home_rotation is None or game.away_rotation is None:
            failures["missing_date_or_rotation"] += 1
            continue
        snap = league_snapshot.get(origin)
        if snap is None:
            failures["missing_league_snapshot"] += 1
            continue
        league_att_rates, league_convs, league_reb, league_assisted = snap
        rotations = (game.home_rotation, game.away_rotation)
        team_ids = (game.home_team_id, game.away_team_id)
        rates_by_side = (game.home_rates.rates, game.away_rates.rates)
        cores = tuple(team_line(float(game.pace_mean), r) for r in rates_by_side)
        shares_by_side: list[dict[int, PlayerShares]] = []
        params_by_side: list[TeamAttributionParams] = []
        actuals: dict[tuple[int, int], dict[str, float | None]] = {}
        det_means: dict[tuple[int, int], dict[str, float]] = {}
        expected_map: dict[tuple[int, int], float] = {}
        roles: dict[tuple[int, int], str] = {}
        slate_failed = False
        for side in (SIDE_HOME, SIDE_AWAY):
            team_id = team_ids[side]
            opp_id = team_ids[1 - side]
            rotation = rotations[side]
            expected = expected_rotation_minutes(rotation)
            for pid, mins in expected.items():
                expected_map[(side, pid)] = float(mins)
            starter_ids = {
                pid for pid, _ in sorted(expected.items(), key=lambda kv: (-kv[1], kv[0]))[:5]
            }
            # Trailing assisted share for this team.
            import bisect as _bisect

            dates = team_dates.get(team_id, [])
            end = _bisect.bisect_left(dates, origin)
            lo = max(0, end - 10)
            trailing_ast = math.fsum(team_ast_list.get(team_id, [])[lo:end])
            trailing_fgm = math.fsum(team_fgm_list.get(team_id, [])[lo:end])
            assisted_share, _fb = rb.assisted_share_from_sums(
                trailing_ast, trailing_fgm, float(league_assisted)
            )
            params_by_side.append(TeamAttributionParams(assisted_share=float(assisted_share)))
            # Profiles per pool player.
            shot_players: list[shot.SlatePlayerInput] = []
            reb_profiles: dict[int, rb.RebAstProfile] = {}
            shares: dict[int, PlayerShares] = {}
            for player in rotation.players:
                pid = player.player_id
                att_profile = shot.recent_attempt_profile(
                    history558.get(pid, []),
                    origin,
                    league_att_per_min=league_att_rates,
                    league_conv=league_convs,
                )
                reb_profile = rb.recent_reb_ast_profile(
                    history559.get(pid, []),
                    origin,
                    league_rates=league_reb,
                )
                reb_profiles[pid] = reb_profile
                shares[pid] = PlayerShares.from_profiles(
                    pid,
                    att_rates_per_min=att_profile.att_rates_per_min,
                    oreb_rate=reb_profile.oreb_rate,
                    dreb_rate=reb_profile.dreb_rate,
                    tov_rate=reb_profile.tov_rate,
                    ast_rate=reb_profile.ast_rate,
                )
                exp_minutes = float(expected.get(pid, 0.0))
                shot_players.append(
                    shot.SlatePlayerInput(
                        player_id=pid,
                        minutes=exp_minutes,
                        p_play_proxy=float(player.p_play),
                        att_rates_per_min=att_profile.att_rates_per_min,
                        conv_baseline=att_profile.conv_baseline,
                        skills_rates=(None, None, None),
                        skills_supported=(False, False, False),
                        neutral_points=0.0,
                        neutral_threes=0.0,
                    )
                )
                roles[(side, pid)] = "starter_proxy" if pid in starter_ids else "bench_proxy"
                app = appearance_by_key.get((gid, team_id, pid))
                if app is None:
                    actuals[(side, pid)] = {
                        "points": 0.0,
                        "attempts": 0.0,
                        "fg_makes": 0.0,
                        "rebounds": 0.0,
                        "assists": 0.0,
                        "turnovers": 0.0,
                    }
                else:
                    oreb = _f_or_none(app.oreb)
                    dreb = _f_or_none(app.dreb)
                    rebounds = None if oreb is None or dreb is None else oreb + dreb
                    fgm = _f_or_none(app.fgm)
                    fga = _f_or_none(app.fga)
                    pts = _f_or_none(getattr(app, "pts", None))
                    if pts is None and fgm is not None:
                        fg3m_v = _f_or_none(app.fg3m) or 0.0
                        ftm_v = _f_or_none(app.ftm) or 0.0
                        if app.fg3m is not None and app.ftm is not None:
                            pts = 2.0 * (fgm - fg3m_v) + 3.0 * fg3m_v + ftm_v
                    actuals[(side, pid)] = {
                        "points": pts,
                        "attempts": fga,
                        "fg_makes": fgm,
                        "rebounds": rebounds,
                        "assists": _f_or_none(app.ast),
                        "turnovers": _f_or_none(app.tov),
                    }
            shares_by_side.append(shares)
            core = cores[side]
            opp_core = cores[1 - side]
            budget_attempts = (
                float(core.fga - core.three_attempts),
                float(core.three_attempts),
                float(core.free_throws),
            )
            try:
                shot_alloc = shot.allocate_slate(
                    shot.SlateInput(
                        game_id=gid,
                        team_id=team_id,
                        opp_team_id=opp_id,
                        season_start_year=int(
                            origin.year if origin.month >= 7 else origin.year - 1
                        ),
                        game_date=origin,
                        origin_iso=origin.isoformat(),
                        basis="unconditional",
                        pace48=float(game.pace_mean),
                        budget_attempts=budget_attempts,
                        players=tuple(shot_players),
                    )
                )
            except (ValueError, RuntimeError) as exc:
                failures[f"shot_allocate:{type(exc).__name__}"] += 1
                slate_failed = True
                break
            shot_by_pid = {row.player_id: row for row in shot_alloc.rows}
            # #559 deterministic slate at matched expected minutes.
            reb_players: list[rb.SlatePlayerInput] = []
            for player in rotation.players:
                pid = player.player_id
                counts = shot_by_pid[pid].counts_by_arm["neutral_shares_alloc"]
                makes_proj = float(counts[3] or 0.0) + float(counts[4] or 0.0)
                reb_profile = reb_profiles[pid]
                history = history559.get(pid, [])
                window = [h for h in history if h.game_date < origin and h.minutes > 0][-10:]
                mins = math.fsum(h.minutes for h in window)

                def _per_min(field: str, _window: list[Any] = window, _mins: float = mins) -> float:
                    total = 0.0
                    for h in _window:
                        v = getattr(h, field)
                        if v is not None:
                            total += float(v)
                    return total / _mins if _mins > 0 else 0.0

                exp_minutes = float(expected.get(pid, 0.0))
                rate_scale = exp_minutes / 36.0 if mins > 0 else 0.0
                # neutral counts on a per-36 x minutes/36 basis (#559 baseline)
                neutral_oreb = _per_min("oreb") * 36.0 * rate_scale if mins > 0 else 0.0
                neutral_dreb = _per_min("dreb") * 36.0 * rate_scale if mins > 0 else 0.0
                neutral_ast = _per_min("ast") * 36.0 * rate_scale if mins > 0 else 0.0
                neutral_tov = _per_min("tov") * 36.0 * rate_scale if mins > 0 else 0.0
                handler = (_per_min("ast") + _per_min("tov")) if mins > 0 else 0.0
                reb_players.append(
                    rb.SlatePlayerInput(
                        player_id=pid,
                        minutes=exp_minutes,
                        p_play_proxy=float(player.p_play),
                        neutral_counts=(
                            neutral_oreb,
                            neutral_dreb,
                            neutral_oreb + neutral_dreb,
                            neutral_ast,
                            neutral_tov,
                        ),
                        oreb_rate=reb_profile.oreb_rate,
                        dreb_rate=reb_profile.dreb_rate,
                        tov_rate=reb_profile.tov_rate,
                        ast_rate=reb_profile.ast_rate,
                        makes_proj=makes_proj,
                        handler_rate_per_min=float(handler),
                    )
                )
            budgets = rb.TeamOpportunityBudgets(
                oreb_opp=float(core.reboundable_misses),
                dreb_opp=float(opp_core.reboundable_misses),
                oreb_total=float(core.offensive_rebounds),
                dreb_total=float(
                    max(0.0, opp_core.reboundable_misses - opp_core.offensive_rebounds)
                ),
                tov_total=float(core.turnovers),
                fgm_total=float(core.made_twos + core.made_threes),
                assisted_share=float(assisted_share),
            )
            try:
                reb_alloc = rb.allocate_slate(
                    rb.SlateInput(
                        game_id=gid,
                        team_id=team_id,
                        opp_team_id=opp_id,
                        season_start_year=int(
                            origin.year if origin.month >= 7 else origin.year - 1
                        ),
                        game_date=origin,
                        origin_iso=origin.isoformat(),
                        basis="unconditional",
                        pace48=float(game.pace_mean),
                        budgets=budgets,
                        players=tuple(reb_players),
                    )
                )
            except (ValueError, RuntimeError) as exc:
                failures[f"reb_allocate:{type(exc).__name__}"] += 1
                slate_failed = True
                break
            reb_by_pid = {row.player_id: row for row in reb_alloc.rows}
            for player in rotation.players:
                pid = player.player_id
                scounts = shot_by_pid[pid].counts_by_arm["neutral_shares_alloc"]
                rcounts = reb_by_pid[pid].counts_by_arm["opportunity_alloc"]
                det_means[(side, pid)] = {
                    "points": float(scounts[6] or 0.0),
                    "attempts": float(scounts[0] or 0.0) + float(scounts[1] or 0.0),
                    "fg_makes": float(scounts[3] or 0.0) + float(scounts[4] or 0.0),
                    "rebounds": float(rcounts[2]),
                    "assists": float(rcounts[3]),
                    "turnovers": float(rcounts[4]),
                }
        if slate_failed:
            continue
        attrib = GameAttributionInputs(
            shares_by_side=(shares_by_side[SIDE_HOME], shares_by_side[SIDE_AWAY]),
            params_by_side=(params_by_side[SIDE_HOME], params_by_side[SIDE_AWAY]),
        )
        slates.append(
            _RealSlate(
                game=game,
                attrib=attrib,
                actuals=actuals,
                det_means=det_means,
                expected_minutes=expected_map,
                roles=roles,
                team_ids=team_ids,
                game_date=origin,
            )
        )
    info: dict[str, Any] = {
        "load_info": load_info,
        "n_slates_built": len(slates),
        "failures": dict(failures),
        "load_seconds": time.perf_counter() - started,
        "shares_source": "#558 recent_attempt_profile + #559 recent_reb_ast_profile (strictly-earlier last-10, expanding league)",
        "deterministic_source": "#558 allocate_slate neutral_shares_alloc + #559 allocate_slate opportunity_alloc at renormalised-240 expected minutes; budgets from #568 team_line core at pace_mean",
        "actuals_source": "#309/>#557 appearance loader; pool absence = labelled proxy zero",
    }
    return slates, info


# --- evidence / CLI -------------------------------------------------------------------
# Output guard: local copy of the FIXED #559 pattern (m12_rebound_assist
# _is_repo_root/_find_repo_root/_output_repo_roots, PR #608) rather than an
# import of its private helpers (avoids cross-module coupling to private
# names). Marker-based detection is layout-independent: it works in the
# checkout layout and in the pip-installed layout (where module-__file__
# walks find no marker but cwd/output-ancestor walks still detect an
# explicit in-repo destination). See #559/#595 lessons.

_REPO_ROOT_MAX_HOPS = 16


def _is_repo_root(path: Path) -> bool:
    return (path / "pyproject.toml").is_file() and (
        (path / "src" / "bil").is_dir() or (path / ".git").exists()
    )


def _find_repo_root(start: Path) -> Path | None:
    """Nearest ancestor (bounded hops, start included) carrying the repo marker."""
    current = start.resolve()
    for _ in range(_REPO_ROOT_MAX_HOPS + 1):
        if _is_repo_root(current):
            return current
        if current.parent == current:
            break
        current = current.parent
    return None


def _output_repo_roots(resolved: Path) -> tuple[Path, ...]:
    """Repo roots relevant to one output path.

    Candidates come from bounded marker walks up from the cwd, from this
    module's location (checkout layout: ``src/bil/models`` parents; installed
    layout: site-packages parents normally carry no marker), and from the
    output's own ancestors — so an explicit in-repo destination is refused
    whatever the cwd, and a legitimate outside path (e.g. under /tmp) is
    accepted from any cwd.
    """
    roots: list[Path] = []
    for start in (Path.cwd(), Path(__file__).resolve().parent, resolved.parent):
        root = _find_repo_root(start)
        if root is not None and root not in roots:
            roots.append(root)
    return tuple(roots)


def _require_output_outside_repo(output: Path) -> Path:
    """Resolve ``output`` and refuse it if it lies inside any repo root."""
    resolved = output.resolve()
    for root in _output_repo_roots(resolved):
        if resolved.is_relative_to(root):
            raise ValueError(
                f"output must be outside the repository working tree ({root}): {output}"
            )
    return resolved


def _summary_rows_for_csv(game_id: str, summaries: Sequence[PlayerSummary]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for s in summaries:
        row: dict[str, Any] = {
            "game_id": game_id,
            "side": SIDE_LABELS[s.side],
            "player_id": s.player_id,
            "n_draws": s.n_draws,
            "n_played": s.n_played,
            "p_played_in_draw": s.p_played,
            "mean_minutes_regulation": s.mean_minutes_regulation,
            "mean_minutes_total": s.mean_minutes_total,
        }
        for stat in CORE_STATS:
            row[f"mean_uncond_{stat}"] = s.unconditional_means[stat]
            row[f"mcse_uncond_{stat}"] = s.mcse_unconditional[stat]
            row[f"mean_cond_{stat}"] = (
                None if s.conditional_means is None else s.conditional_means[stat]
            )
            for level, label in (
                (0.10, "q10"),
                (0.25, "q25"),
                (0.50, "q50"),
                (0.75, "q75"),
                (0.90, "q90"),
            ):
                row[f"{label}_uncond_{stat}"] = s.unconditional_quantiles[stat][
                    f"q{int(level * 100):02d}"
                ]
        rows.append(row)
    return rows


def _run_synthetic_block(seed: int, n_draws: int) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    game = synthetic_game_input()
    attrib = synthetic_attribution(game)
    cfg = PlayerSimConfig(n_draws=n_draws, seed=seed)
    base = simulate_player_games(game, attrib, cfg)
    base_summaries = summarize_draws(base.draws, attrib.pools())
    scenario_game, creator, scenario_attrib = force_out_top_creator(game, attrib, side=SIDE_HOME)
    scen = simulate_player_games(scenario_game, scenario_attrib, cfg)
    scen_summaries = summarize_draws(scen.draws, scenario_attrib.pools())
    home_expected = expected_rotation_minutes(game.home_rotation)  # type: ignore[arg-type]
    starters_home = [
        pid for pid, _ in sorted(home_expected.items(), key=lambda kv: (-kv[1], kv[0]))[:5]
    ]
    named = [pid for pid in starters_home if pid != creator][:3]
    cov_base = covariance_matrix(base.draws, SIDE_HOME, starters_home, stat="points")
    cov_scen = covariance_matrix(scen.draws, SIDE_HOME, starters_home, stat="points")
    delta = scenario_delta(
        base_summaries,
        scen_summaries,
        side=SIDE_HOME,
        absent_player_id=creator,
        named_player_ids=named,
    )
    # MC sensitivity: independent reruns at smaller counts (same seed streams
    # truncate identically; MCSEs reported from each run's own draws).
    mc: dict[str, Any] = {}
    for count in (200, 1000):
        if count == n_draws:
            result = base
        elif count < n_draws:
            result = simulate_player_games(game, attrib, PlayerSimConfig(n_draws=count, seed=seed))
        else:
            continue
        summaries = summarize_draws(result.draws, attrib.pools())
        creator_summary = next(
            s for s in summaries if s.side == SIDE_HOME and s.player_id == creator
        )
        mc[str(count)] = {
            "n_draws": len(result.draws),
            "runtime_seconds": result.runtime_seconds,
            "creator_points_mean": creator_summary.unconditional_means["points"],
            "creator_points_mcse": creator_summary.mcse_unconditional["points"],
            "creator_assists_mean": creator_summary.unconditional_means["assists"],
            "creator_assists_mcse": creator_summary.mcse_unconditional["assists"],
        }
    block: dict[str, Any] = {
        "game_id": game.game_id,
        "n_draws": n_draws,
        "baseline": {
            "n_succeeded": base.n_succeeded,
            "n_failed": base.n_failed,
            "rotation_requested_home": base.rotation_requested_home,
            "rotation_succeeded_home": base.rotation_succeeded_home,
            "rotation_requested_away": base.rotation_requested_away,
            "rotation_succeeded_away": base.rotation_succeeded_away,
            "failure_counts": dict(base.failure_counts),
            "flag_counts": dict(base.flag_counts),
            "runtime_seconds": base.runtime_seconds,
            "mean_home_points": float(np.mean([d.home_points for d in base.draws])),
            "mean_away_points": float(np.mean([d.away_points for d in base.draws])),
            "ot_rate": float(np.mean([1.0 if d.ot_periods > 0 else 0.0 for d in base.draws])),
        },
        "scenario": {
            "absent_creator_home_id": creator,
            "n_succeeded": scen.n_succeeded,
            "n_failed": scen.n_failed,
            "failure_counts": dict(scen.failure_counts),
            "flag_counts": dict(scen.flag_counts),
            "runtime_seconds": scen.runtime_seconds,
            "mean_home_points": float(np.mean([d.home_points for d in scen.draws])),
            "delta_means": delta,
        },
        "covariance_points_home_starters": {
            "player_ids": starters_home,
            "baseline_sim": cov_base,
            "scenario_sim": cov_scen,
            "deterministic_independence_baseline": (
                "off-diagonal covariance exactly 0 by construction "
                "(independent #558/#559 point forecasts)"
            ),
        },
        "mc_sensitivity": mc,
        "realised_covariance": {
            "available": False,
            "reason": "synthetic block only; realised diagnostic computed on the real slice",
        },
    }
    csv_rows = _summary_rows_for_csv(game.game_id, base_summaries)
    csv_rows += _summary_rows_for_csv(f"{game.game_id}:scenario_absent_creator", scen_summaries)
    return block, csv_rows


def run_evidence(
    *,
    data_root: Path | None,
    output: Path,
    forecasts_csv: Path | None,
    synthetic_only: bool,
    seed: int,
    draws_per_game: int,
    synthetic_draws: int,
    max_games: int,
    panel_games: int,
    event_mode: Literal["walk_forward", "priors"],
) -> dict[str, Any]:
    if output.exists():
        raise FileExistsError(f"refusing to overwrite evidence: {output}")
    if forecasts_csv is not None and forecasts_csv.exists():
        raise FileExistsError(f"refusing to overwrite forecasts: {forecasts_csv}")
    if forecasts_csv is not None and forecasts_csv.resolve() == output.resolve():
        raise ValueError("evidence and forecast outputs must differ")
    _require_output_outside_repo(output)
    if forecasts_csv is not None:
        _require_output_outside_repo(forecasts_csv)
    started = time.perf_counter()
    evidence: dict[str, Any] = {
        "version": VERSION,
        "issue": "#569",
        "evidence_label": EVIDENCE_LABEL,
        "step0_schema_map": STEP0_SCHEMA_MAP,
        "stat_availability": STAT_AVAILABILITY,
        "withheld_stats": WITHHELD_STATS,
        "config": {
            "seed": seed,
            "draws_per_game": draws_per_game,
            "synthetic_draws": synthetic_draws,
            "max_games": max_games,
            "panel_games": panel_games,
            "event_mode": event_mode,
            "team_category_shares_frozen": {
                "team_oreb_share": DEFAULT_TEAM_OREB_SHARE,
                "team_dreb_share": DEFAULT_TEAM_DREB_SHARE,
                "team_tov_share": DEFAULT_TEAM_TOV_SHARE,
                "assisted_share_fallback": DEFAULT_ASSISTED_SHARE,
                "status": "pure_assumption_not_estimated_from_559_slates",
            },
            "attribution_rules": (
                "slice-local renormalised shares per event type; assists conditional "
                "on made FG among other on-court teammates; explicit team categories; "
                "steals/blocks/PF withheld"
            ),
        },
    }
    synthetic_block, csv_rows = _run_synthetic_block(seed, synthetic_draws)
    evidence["synthetic"] = synthetic_block
    calibration_rows: list[CalibrationRow569] = []
    real_info: dict[str, Any] | None = None
    realised_cov: dict[str, Any] = {"available": False, "reason": "no real slice run"}
    if not synthetic_only:
        if data_root is None:
            raise PlayerInputError("--data-root is required unless --synthetic-only is given")
        slates, real_info = _load_real_slates(
            data_root,
            max_games=max_games,
            panel_games=panel_games,
            event_mode=event_mode,
        )
        evidence["real_load"] = real_info
        per_game: list[dict[str, Any]] = []
        sim_cov_offdiags: list[float] = []
        sim_cov_diags: list[float] = []
        children = np.random.SeedSequence(seed).spawn(max(1, len(slates)))
        for idx, slate in enumerate(slates):
            game_seed = int(children[idx].generate_state(1)[0]) if slates else seed
            cfg = PlayerSimConfig(n_draws=draws_per_game, seed=game_seed)
            result = simulate_player_games(slate.game, slate.attrib, cfg)
            summaries = summarize_draws(result.draws, slate.attrib.pools())
            csv_rows.extend(_summary_rows_for_csv(slate.game.game_id, summaries))
            summary_by_key = {(s.side, s.player_id): s for s in summaries}
            for side in (SIDE_HOME, SIDE_AWAY):
                starters = [
                    pid
                    for pid in slate.attrib.pool(side)
                    if slate.roles.get((side, pid)) == "starter_proxy"
                ]
                if len(starters) >= 2:
                    cov = covariance_matrix(result.draws, side, starters, stat="points")
                    matrix = np.array(cov["covariance"], dtype=np.float64)
                    off = matrix[~np.eye(len(starters), dtype=bool)]
                    sim_cov_offdiags.extend(float(v) for v in off)
                    sim_cov_diags.extend(float(matrix[i, i]) for i in range(len(starters)))
            for (side, pid), actual in slate.actuals.items():
                summary = summary_by_key[(side, pid)]
                expected_minutes = float(slate.expected_minutes.get((side, pid), 0.0))
                scale = (
                    expected_minutes / summary.mean_minutes_regulation
                    if summary.mean_minutes_regulation > 0
                    else 0.0
                )
                sim_mean = {stat: summary.unconditional_means[stat] * scale for stat in CORE_STATS}
                sim_var: dict[str, float] = {}
                for stat in CORE_STATS:
                    values = np.array(
                        [d.line(side, pid).stat(stat) for d in result.draws], dtype=np.float64
                    )
                    sim_var[stat] = float(np.var(values, ddof=1)) if len(values) > 1 else 0.0
                quantiles = summary.unconditional_quantiles
                calibration_rows.append(
                    CalibrationRow569(
                        game_id=slate.game.game_id,
                        team_id=slate.team_ids[side],
                        side=side,
                        player_id=pid,
                        role=slate.roles.get((side, pid), "bench_proxy"),
                        expected_minutes=expected_minutes,
                        game_date=slate.game_date,
                        actual={stat: actual.get(stat) for stat in CORE_STATS},
                        sim_mean=sim_mean,
                        det_mean=dict(slate.det_means[(side, pid)]),
                        sim_variance=sim_var,
                        sim_q10={s: quantiles[s]["q10"] for s in CORE_STATS},
                        sim_q90={s: quantiles[s]["q90"] for s in CORE_STATS},
                        sim_q25={s: quantiles[s]["q25"] for s in CORE_STATS},
                        sim_q75={s: quantiles[s]["q75"] for s in CORE_STATS},
                    )
                )
            per_game.append(
                {
                    "game_id": slate.game.game_id,
                    "home_team_id": slate.game.home_team_id,
                    "away_team_id": slate.game.away_team_id,
                    "n_succeeded": result.n_succeeded,
                    "n_failed": result.n_failed,
                    "failure_counts": dict(result.failure_counts),
                    "flag_counts": dict(result.flag_counts),
                    "runtime_seconds": result.runtime_seconds,
                    "pool_sum_actual_home_points": entry_actual_home(slate),
                    "pool_sum_actual_away_points": entry_actual_away(slate),
                    "mean_sim_home_points": float(np.mean([d.home_points for d in result.draws])),
                    "mean_sim_away_points": float(np.mean([d.away_points for d in result.draws])),
                }
            )
        evidence["real_per_game"] = per_game
        # Realised residual covariance diagnostic (starter pairs within team-games).
        realised_cov = _realised_covariance_diagnostic(calibration_rows)
        realised_cov["sim_covariance_mean_off_diagonal"] = (
            float(np.mean(sim_cov_offdiags)) if sim_cov_offdiags else None
        )
        realised_cov["sim_covariance_mean_diagonal"] = (
            float(np.mean(sim_cov_diags)) if sim_cov_diags else None
        )
        realised_cov["n_sim_cov_offdiagonal_cells"] = len(sim_cov_offdiags)
        scores = score_calibration(calibration_rows)
        evidence["calibration"] = scores
        evidence["verdicts"] = verdicts_from_scores(scores)
        evidence["realised_covariance"] = realised_cov
        evidence["synthetic"]["realised_covariance"] = realised_cov
    evidence["runtime_seconds"] = time.perf_counter() - started
    evidence["limitations"] = [
        "share estimators inherited from #558/#559 incl. their budget-level bias caveat (#558 adapter ~10% high attempt/make levels; #569 deterministic budgets use the #568 team_line core instead, labelled)",
        "#568 real slice joins no #548 ratings (personnel deltas identically 0 on the real slice unless effects supplied); joint-slice covariance on the real run is therefore pace/events/rotation driven",
        "OT slices beyond those supplied on a RotationDraw are minutes-weighted extensions over actives, mirroring #568 OT weight reuse; #567 OT Bernoulli not consumed",
        "steals/blocks/personal fouls withheld (typed flags); live turnovers counted at team level only",
        "conditional surface not scored separately here (unconditional pool-absence proxy zeros, as in #558/#559 headline)",
        "calibration pool is the #567 panel candidate pool; outside-pool participants in a sampled game are excluded from calibration rows (their pool teammates' actuals are unaffected), so pool point sums need not equal team scores",
        "within-team covariance diagnostic: realised starter residual covariance and sim covariance can differ in sign (fixed team attempt budget competition in-sim vs shared game environment realised); labelled diagnostic, not adoption evidence",
    ]
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(evidence, indent=2, sort_keys=True), encoding="utf-8")
    if forecasts_csv is not None:
        forecasts_csv.parent.mkdir(parents=True, exist_ok=True)
        fieldnames = sorted({key for row in csv_rows for key in row}) if csv_rows else []
        # Stable column order: fixed keys first, then stat columns sorted.
        ordered = [
            "game_id",
            "side",
            "player_id",
            "n_draws",
            "n_played",
            "p_played_in_draw",
            "mean_minutes_regulation",
            "mean_minutes_total",
        ] + [
            name
            for name in fieldnames
            if name
            not in {
                "game_id",
                "side",
                "player_id",
                "n_draws",
                "n_played",
                "p_played_in_draw",
                "mean_minutes_regulation",
                "mean_minutes_total",
            }
        ]
        with gzip.open(forecasts_csv, "wt", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=ordered)
            writer.writeheader()
            for row in csv_rows:
                writer.writerow({key: row.get(key) for key in ordered})
    return evidence


def entry_actual_home(slate: _RealSlate) -> float | None:
    total = 0.0
    seen = False
    for (side, _pid), actual in slate.actuals.items():
        if side == SIDE_HOME and actual.get("points") is not None:
            total += float(actual["points"])  # type: ignore[arg-type]
            seen = True
    return total if seen else None


def entry_actual_away(slate: _RealSlate) -> float | None:
    total = 0.0
    seen = False
    for (side, _pid), actual in slate.actuals.items():
        if side == SIDE_AWAY and actual.get("points") is not None:
            total += float(actual["points"])  # type: ignore[arg-type]
            seen = True
    return total if seen else None


def _realised_covariance_diagnostic(rows: Sequence[CalibrationRow569]) -> dict[str, Any]:
    """Starter-pair residual covariance (actual minus deterministic points).

    Bounded diagnostic: pairs are the top-5 expected-minutes players of one
    team in one game; covariance per pair across games where both actuals
    are known, summarised by mean diagonal/off-diagonal. Labelled
    diagnostic only — 40 games cannot pin a 10x10 covariance per team-game.
    """
    by_game_team: dict[tuple[str, str], list[CalibrationRow569]] = {}
    for row in rows:
        if row.role == "starter_proxy":
            by_game_team.setdefault((row.game_id, row.team_id), []).append(row)
    pair_residuals: dict[tuple[int, int], list[tuple[float, float]]] = {}
    for group in by_game_team.values():
        group_sorted = sorted(group, key=lambda r: r.player_id)
        for i in range(len(group_sorted)):
            for j in range(i + 1, len(group_sorted)):
                a, b = group_sorted[i], group_sorted[j]
                if a.actual.get("points") is None or b.actual.get("points") is None:
                    continue
                ra = float(a.actual["points"]) - a.det_mean["points"]  # type: ignore[arg-type]
                rb = float(b.actual["points"]) - b.det_mean["points"]  # type: ignore[arg-type]
                pair_residuals.setdefault((a.player_id, b.player_id), []).append((ra, rb))
    offdiags: list[float] = []
    diag_vars: list[float] = []
    for pairs in pair_residuals.values():
        if len(pairs) > 3:
            arr = np.array(pairs, dtype=np.float64)
            cov = np.cov(arr, rowvar=False, ddof=1)
            offdiags.append(float(np.atleast_2d(cov)[0, 1]))
    for row in rows:
        if row.role == "starter_proxy" and row.actual.get("points") is not None:
            diag_vars.append(float(row.actual["points"]) - row.det_mean["points"])  # type: ignore[arg-type]
    return {
        "available": len(offdiags) > 0,
        "definition": (
            "mean over starter pairs (within team-game) of Cov(actual-det points "
            "residuals across games); diagonal is the pooled starter residual variance"
        ),
        "mean_off_diagonal_covariance": float(np.mean(offdiags)) if offdiags else None,
        "n_pairs_with_covariance": len(offdiags),
        "starter_residual_variance_pooled": (
            float(np.var(diag_vars, ddof=1)) if len(diag_vars) > 1 else None
        ),
        "n_starter_rows": len(diag_vars),
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="#569 joint player-line simulation")
    parser.add_argument("--data-root", type=Path, default=None)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--forecasts-csv", type=Path, default=None)
    parser.add_argument("--synthetic-only", action="store_true")
    parser.add_argument("--seed", type=int, default=569)
    parser.add_argument("--draws-per-game", type=int, default=200)
    parser.add_argument("--synthetic-draws", type=int, default=1000)
    parser.add_argument("--max-games", type=int, default=40)
    parser.add_argument("--panel-games", type=int, default=2460)
    parser.add_argument("--events", choices=("walk_forward", "priors"), default="priors")
    args = parser.parse_args(argv)
    run_evidence(
        data_root=args.data_root,
        output=args.output,
        forecasts_csv=args.forecasts_csv,
        synthetic_only=bool(args.synthetic_only),
        seed=int(args.seed),
        draws_per_game=int(args.draws_per_game),
        synthetic_draws=int(args.synthetic_draws),
        max_games=int(args.max_games),
        panel_games=int(args.panel_games),
        event_mode=cast("Literal['walk_forward', 'priors']", str(args.events)),
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
