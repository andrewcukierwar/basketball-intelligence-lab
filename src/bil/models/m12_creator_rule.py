"""Test a count-based primary-creator absence rule for assists/turnovers (#609).

Follow-up from the #559 B2/NB5 review. Retrospective proxy development
evidence under ``docs/research/m12-contract.md``; retrospective proxy clocks.

STEP-0 map of the current (#559) rules, verified in code:

* #559 per-minute creator (``m12_rebound_assist.allocate_slate``, lines
  584-598 at merge): among positive-basis-minute players, the creator is
  ``max(handler_rate_per_min, -player_id)`` where ``handler_rate_per_min``
  is recent (ast+tov) per minute over the last ten positive-minute
  strictly-earlier appearances with both counts known (league fallback
  when no window minutes exist). Scenario-absent means not a projected
  participant: minutes > 0 with proxy play probability >= 0.5 is eligible
  (``PROJECTED_PARTICIPANT_P_MIN``), and the creator is absent when the
  eligible set is nonempty and does not contain the creator. The #559
  role arm then zeroes assists/turnovers for *every* scenario-absent
  player, not only the creator (B2 flaw), redistributing the opportunity
  player totals over eligible players only.
* #558 vacancy scenario creator (``m12_shot_allocation.allocate_slate``
  lines 560-572): same p >= 0.5 eligibility basis, but the creator is the
  highest recent attempt rate *per minute* over all pool players. The
  609 rule therefore shares #558/#559's labelled proxy scenario-absence
  definition and changes only the creator definition, exactly as frozen.

Frozen #609 design (fixed here before any scored run, no fitted weights):

* **Count-based creator.** Per team-game slate and minute basis, the
  primary creator is the positive-basis-minute player with the highest
  projected creation load
  ``creation_load = handler_rate_per_min * projected_minutes`` where
  ``handler_rate_per_min`` is the #559 recent-window rate above
  (strictly-earlier appearances only) and ``projected_minutes`` is the
  slate basis minutes (#557 expected minutes unconditional, #309
  conditional minutes conditional). ``recent_ast_tov_per_game`` (window
  (ast+tov) total over known window games) is reported alongside; when a
  window exists the load equals
  ``per_game * projected_minutes / mean_recent_minutes_per_game``, i.e.
  the per-game count rate scaled to this game's projected minutes.
  Ties break deterministically to the smallest player_id (same
  convention as #559). This is projected assist+TOV *volume*, not a
  per-minute rate: a high-rate fringe player with few projected minutes
  no longer wins by rate alone.
* **Absent (proxy scenario, labelled).** The count creator is
  scenario-absent exactly as in #559/#558: an eligible set exists
  (minutes > 0 and ``p_play_proxy >= 0.5`` with the proxy known) and the
  creator is not in it. No verified availability source exists in the
  pinned pool; this remains a proxy scenario, never availability evidence.
* **Variant (``count_creator_alloc``).** Only when the count creator is
  scenario-absent: the creator's opportunity-arm assists/turnovers are
  set to exactly zero and that share alone is redistributed
  proportionally to the remaining *eligible* handlers' #559 raw
  assist/turnover weights (assists water-filled under each recipient's
  projected teammate-make cap; any cap shortfall goes to the assist
  residual, flagged). Every other player -- including non-creator
  scenario-absent players -- keeps the opportunity arm unchanged, and
  rebounds (oreb/dreb) are copied from the opportunity arm unchanged.
  When the count creator is present the variant equals
  ``opportunity_alloc`` exactly (asserted). Player totals conserve:
  turnover player sum is preserved exactly; assist player sum plus the
  cap-shortfall residual equals the opportunity assist player sum.
* **Arms compared on identical slates.** ``opportunity_alloc`` and the old
  per-minute ``role_change_alloc`` are imported from #559 unchanged
  (its ``build_allocations`` rows and pure ``allocate_slate`` core);
  ``count_creator_alloc`` is this module's variant. Minutes, pace,
  budgets and makes never move across arms.
* **Frontcourt rebounds: out of scope, recorded untestable.** #559 slate
  inputs/rows carry no position or frontcourt identifier and no exported
  per-opportunity oreb rate, so "the top oreb-rate big" cannot be defined
  from the pinned #559 pool without a new estimator/definition. Rebounds
  are therefore unchanged by design in this variant (identity asserted);
  a frontcourt-role rebound variant needs a dated frontcourt/position
  source as follow-up work, not a silent proxy here.
* **Falsification (predeclared, see ``FALSIFICATION_RULE``).** Adopt the
  count variant only if, on the creator-absent slice of the gold pooled
  set *and* silver 2025-26, assists beat the opportunity arm (paired
  Monday-week MAE delta < 0 with the 95% interval wholly below zero) and
  turnovers either also beat it or are not significantly worse (the
  paired interval is not wholly above zero). Otherwise retain
  ``opportunity_alloc`` as shipped by #559 and record the rejection scope
  as: count-rule creators flagged by #557 recent-team proxy on the
  unconditional surface, almost entirely opening-week starters; test
  says essentially nothing about
  mid-season creator absence. Absent-slice week intervals rest on 2-4
  Monday-week clusters and are labelled unreliable in the evidence.

CLI (refuses existing outputs and any output inside the repository tree)::

    python -m bil.models.m12_creator_rule --data-root "$ROOT/data" \
        --output /tmp/m12-609/evidence.json \
        --forecasts-csv /tmp/m12-609/creator-rule.csv.gz
"""

from __future__ import annotations

import argparse
import bisect
import csv
import gzip
import json
import math
import time
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, cast

import numpy as np

from bil.models.m12_player_lines import (
    BASIS_HISTORICAL_PROXY,
    BASIS_VERIFIED_ROSTER,
    BOOTSTRAP_SEED,
    POISSON_FLOOR,
    monday_week,
    poisson_log_score,
)
from bil.models.m12_rebound_assist import (
    PROJECTED_PARTICIPANT_P_MIN,
    RECENT_GAMES,
    RECON_TOL,
    SETS,
    STAT_NAMES,
    RebAstHistory,
    SampleName,
    StatName,
    TeamCategories,
    _positive_window_from_prior,
    _require_output_outside_repo,
)
from bil.models.m12_rebound_assist import (
    SlateAllocation as RebSlateAllocation,
)
from bil.models.m12_rebound_assist import (
    SlateInput as RebSlateInput,
)
from bil.models.m12_rebound_assist import (
    build_allocations as build_reb_allocations,
)

VERSION = "m12-creator-rule-issue-609-v1"
EVIDENCE_LABEL = "retrospective_proxy_development"

CONTROL_ARM = "opportunity_alloc"
OLD_ARM = "role_change_alloc"
NEW_ARM = "count_creator_alloc"
ARMS = (CONTROL_ARM, OLD_ARM, NEW_ARM)
SAMPLES = ("conditional_on_playing", "historical_proxy_all", "eligible_roster")

BOOTSTRAP_DRAWS = 10_000
CREATION_LOAD_DEFINITION = (
    "creation_load = handler_rate_per_min (#559 recent ast+tov per minute, "
    "last 10 positive-minute strictly-earlier appearances with both known, "
    "expanding league fallback) * projected basis minutes (#557 expected "
    "unconditional / #309 conditional); creator = argmax creation_load "
    "among positive-basis-minute players, tie to smallest player_id; "
    "recent_ast_tov_per_game = window ast+tov / known window games "
    "(diagnostic; load == per_game * projected_minutes / mean recent "
    "minutes per game when a window exists)"
)
FALSIFICATION_RULE: dict[str, Any] = {
    "primary_slice": (
        "count_creator_absent slates on the unconditional (historical_proxy_all) surface"
    ),
    "adopt_requires_both_sets": ["gold_pooled", "silver_2025_26"],
    "assists_must_beat": (
        "paired Monday-week MAE delta (count_creator_alloc - opportunity_alloc) < 0 "
        "with ci95_week_mae upper bound < 0 on the creator-absent slice"
    ),
    "turnovers_must_beat_or_not_be_significantly_worse": (
        "turnovers paired MAE beats control as above, or its ci95_week_mae is not "
        "wholly above zero (delta > 0 with lower bound > 0 counts as worse)"
    ),
    "else": (
        "retain opportunity_alloc (#559); rejection scope: count-rule creators "
        "flagged by #557 recent-team proxy on the unconditional surface, almost "
        "entirely opening-week starters; test says essentially nothing about "
        "mid-season creator absence"
    ),
    "absent_slice_week_clusters": (
        "creator-absent paired Monday-week intervals rest on 2-4 week clusters "
        "(gold pooled 4, silver 3, dev folds 4 and 2); treat those intervals as "
        "unreliable, not credible 95% intervals"
    ),
    "rejection_basis": (
        "cross-season sign consistency of absent-slice point deltas (positive "
        "assists and turnovers deltas in every season fold examined, incl. dev)"
    ),
}
FRONTCOURT_DISPOSITION: dict[str, Any] = {
    "variant": "not_implemented_rebounds_unchanged_by_design",
    "status": "untestable_in_559_pool",
    "reason": (
        "#559 slate inputs/rows carry no position or frontcourt identifier and "
        "export no per-opportunity oreb rate, so a top-oreb-rate big cannot be "
        "defined without a new estimator/definition; a dated frontcourt source "
        "is required follow-up work"
    ),
}

_BASIS_CONDITIONAL = "conditional"
_BASIS_UNCONDITIONAL = "unconditional"


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def _clip01(value: float) -> float:
    return min(1.0, max(0.0, value))


# --- recent creation profile (mirrors the #559 handler window exactly) -------


@dataclass(frozen=True)
class CreationProfile:
    """Recent (ast+tov) handler inputs from the strictly-earlier window."""

    rate_per_min: float  # window (ast+tov) / window minutes, league fallback
    per_game: float | None  # window (ast+tov) / known window games
    league_fallback: bool
    known_games: int
    recent_minutes: float
    recent_count: float


def _profile_from_prior_positive(
    prior: Sequence[RebAstHistory], league_rate: float
) -> CreationProfile:
    """#559 handler window over an already strictly-earlier appearance list."""
    if not math.isfinite(league_rate) or league_rate < 0:
        raise ValueError("league handler rate must be finite and nonnegative")
    window = _positive_window_from_prior(list(prior), games=RECENT_GAMES)
    count = 0.0
    minutes = 0.0
    known = 0
    for row in window:
        if row.ast is not None and row.tov is not None:
            count += row.ast + row.tov
            minutes += row.minutes
            known += 1
    if minutes > 0:
        return CreationProfile(
            rate_per_min=count / minutes,
            per_game=count / known if known else None,
            league_fallback=False,
            known_games=known,
            recent_minutes=minutes,
            recent_count=count,
        )
    return CreationProfile(
        rate_per_min=float(league_rate),
        per_game=None,
        league_fallback=True,
        known_games=0,
        recent_minutes=0.0,
        recent_count=0.0,
    )


def recent_creation_profile(
    history: Sequence[RebAstHistory], origin: date, *, league_rate: float
) -> CreationProfile:
    """Handler profile from appearances strictly before ``origin`` only.

    Future and same-date appearances never enter, so appending future
    history cannot change the profile at ``origin`` (tested).
    """
    prior = sorted(
        (r for r in history if r.game_date < origin),
        key=lambda r: (r.game_date, r.player_id),
    )
    return _profile_from_prior_positive(prior, league_rate)


# --- pure slate core -----------------------------------------------------------


@dataclass(frozen=True)
class CreatorPlayerInput:
    """One pool player with opportunity counts and creation-load inputs."""

    player_id: int
    minutes: float  # projected basis minutes for this slate
    p_play_proxy: float | None
    handler_rate_per_min: float
    recent_ast_tov_per_game: float | None
    opportunity_counts: tuple[float, float, float, float, float]  # STAT_NAMES order
    old_role_counts: tuple[float, float, float, float, float]
    raw_ast_weight: float  # #559 raw assist weight (or a proportional proxy)
    raw_tov_weight: float
    teammate_makes_cap: float
    handler_fallback: bool = False

    def __post_init__(self) -> None:
        if not math.isfinite(self.minutes) or self.minutes < 0:
            raise ValueError("player minutes must be finite and nonnegative")
        if self.p_play_proxy is not None and (
            not math.isfinite(self.p_play_proxy) or not 0.0 <= self.p_play_proxy <= 1.0
        ):
            raise ValueError("p_play_proxy must lie in [0, 1] or be unknown")
        if not math.isfinite(self.handler_rate_per_min) or self.handler_rate_per_min < 0:
            raise ValueError("handler_rate_per_min must be finite and nonnegative")
        if self.recent_ast_tov_per_game is not None and (
            not math.isfinite(self.recent_ast_tov_per_game) or self.recent_ast_tov_per_game < 0
        ):
            raise ValueError("recent_ast_tov_per_game must be finite nonnegative or unknown")
        for name, counts in (
            ("opportunity_counts", self.opportunity_counts),
            ("old_role_counts", self.old_role_counts),
        ):
            if len(counts) != 5 or any(not math.isfinite(v) or v < 0 for v in counts):
                raise ValueError(f"{name} must be five finite nonnegative values")
        for name in ("raw_ast_weight", "raw_tov_weight", "teammate_makes_cap"):
            value = getattr(self, name)
            if not math.isfinite(value) or value < 0:
                raise ValueError(f"{name} must be finite and nonnegative")

    @property
    def creation_load(self) -> float:
        """Projected (ast+tov) volume for this slate: rate x projected minutes."""
        return self.handler_rate_per_min * self.minutes

    @property
    def eligible(self) -> bool:
        return (
            self.minutes > 0
            and self.p_play_proxy is not None
            and self.p_play_proxy >= PROJECTED_PARTICIPANT_P_MIN
        )


@dataclass(frozen=True)
class CreatorSlateInput:
    game_id: str
    team_id: str
    basis: str  # "conditional" or "unconditional"
    game_date: date
    players: tuple[CreatorPlayerInput, ...]

    def __post_init__(self) -> None:
        if self.basis not in (_BASIS_CONDITIONAL, _BASIS_UNCONDITIONAL):
            raise ValueError(f"unknown minute basis {self.basis!r}")
        ids = [p.player_id for p in self.players]
        if len(ids) != len(set(ids)):
            raise ValueError("duplicate player in slate")


@dataclass(frozen=True)
class CreatorAllocatedPlayer:
    player_id: int
    counts_by_arm: dict[str, tuple[float, float, float, float, float]]
    eligible: bool
    scenario_absent: bool
    is_count_creator: bool
    creation_load: float


@dataclass(frozen=True)
class CreatorSlateAllocation:
    slate: CreatorSlateInput
    rows: tuple[CreatorAllocatedPlayer, ...]
    count_creator_id: int | None
    count_creator_load: float | None
    count_creator_absent: bool
    old_creator_id: int | None
    old_creator_absent: bool
    assist_unallocated_shortfall: float
    flags: tuple[str, ...]


def _select_index(players: Sequence[CreatorPlayerInput], *, by_load: bool) -> int | None:
    positives = [i for i, p in enumerate(players) if p.minutes > 0]
    if not positives:
        return None
    if by_load:
        return max(positives, key=lambda i: (players[i].creation_load, -players[i].player_id))
    return max(positives, key=lambda i: (players[i].handler_rate_per_min, -players[i].player_id))


def select_count_creator(players: Sequence[CreatorPlayerInput]) -> int | None:
    """Index of the count-based creator (highest load, tie to smallest id)."""
    return _select_index(players, by_load=True)


def select_per_minute_creator(players: Sequence[CreatorPlayerInput]) -> int | None:
    """Index of the #559 per-minute creator (for head-to-head replication)."""
    return _select_index(players, by_load=False)


def _distribute_additional_capped(
    target: float,
    weights: Sequence[float],
    headrooms: Sequence[float],
    indices: Sequence[int],
) -> tuple[dict[int, float], float]:
    """Water-filled extra amounts proportional to weights under headroom caps."""
    out = {i: 0.0 for i in indices}
    active = [i for i in indices if headrooms[i] > 0]
    remaining = float(target)
    while remaining > 1e-12 and active:
        total = sum(weights[i] for i in active)
        if total <= 0:
            break
        violators = [
            i for i in active if out[i] + remaining * weights[i] / total > headrooms[i] + 1e-12
        ]
        if not violators:
            for i in active:
                out[i] += remaining * weights[i] / total
            remaining = 0.0
            break
        for i in violators:
            add = max(0.0, headrooms[i] - out[i])
            out[i] += add
            remaining -= add
            active.remove(i)
    return out, max(0.0, remaining)


def _distribute_additional(
    target: float, weights: Sequence[float], indices: Sequence[int]
) -> dict[int, float]:
    out = {i: 0.0 for i in indices}
    if target <= 0:
        return out
    total = sum(weights[i] for i in indices)
    if total <= 0:
        return out
    for i in indices:
        out[i] = target * weights[i] / total
    return out


def allocate_creator_slate(slate: CreatorSlateInput) -> CreatorSlateAllocation:
    """Apply the frozen count-creator variant to one slate (pure, fail closed).

    Opportunity and old-role counts are carried from the inputs (#559 arms
    unchanged); the new arm copies opportunity counts except that, when
    the count creator is scenario-absent, only the creator's ast/tov are
    zeroed and redistributed to remaining eligible handlers.
    """
    players = slate.players
    flags: list[str] = []
    n = len(players)
    eligible_idx = [i for i, p in enumerate(players) if p.eligible]
    eligible_set = set(eligible_idx)

    creator_idx = select_count_creator(players)
    creator_id = players[creator_idx].player_id if creator_idx is not None else None
    creator_load = players[creator_idx].creation_load if creator_idx is not None else None
    creator_absent = bool(
        eligible_idx and creator_idx is not None and creator_idx not in eligible_set
    )
    old_idx = select_per_minute_creator(players)
    old_creator_id = players[old_idx].player_id if old_idx is not None else None
    old_absent = bool(eligible_idx and old_idx is not None and old_idx not in eligible_set)
    if creator_absent:
        flags.append("count_creator:primary_creator_scenario_absent")

    opp = [list(p.opportunity_counts) for p in players]
    for i, p in enumerate(players):
        c = opp[i]
        _require(
            abs(c[2] - (c[0] + c[1])) <= 1e-9,
            f"opportunity_alloc: rebounds identity violated for player {p.player_id}",
        )
        if p.minutes <= 0:
            _require(
                all(v == 0.0 for v in c),
                f"opportunity_alloc: zero-minute player {p.player_id} received production",
            )

    variant_ast = [c[3] for c in opp]
    variant_tov = [c[4] for c in opp]
    shortfall = 0.0
    if creator_absent and creator_idx is not None:
        recipients = list(eligible_idx)
        # Assists: creator share only, capped at teammate-make headroom.
        ast_weights = [p.raw_ast_weight for p in players]
        if sum(ast_weights[i] for i in recipients) <= 0 and opp[creator_idx][3] > 0:
            ast_weights = [p.minutes if i in eligible_set else 0.0 for i, p in enumerate(players)]
            flags.append("count_creator:assists_fallback_minutes_weights")
        headrooms = [max(0.0, players[i].teammate_makes_cap - variant_ast[i]) for i in range(n)]
        adds, shortfall = _distribute_additional_capped(
            opp[creator_idx][3], ast_weights, headrooms, recipients
        )
        for i in recipients:
            variant_ast[i] += adds.get(i, 0.0)
        variant_ast[creator_idx] = 0.0
        if shortfall > RECON_TOL:
            flags.append("count_creator:assists_cap_shortfall_to_residual")
        # Turnovers: creator share only, proportional to raw tov weights.
        tov_weights = [p.raw_tov_weight for p in players]
        if sum(tov_weights[i] for i in recipients) <= 0 and opp[creator_idx][4] > 0:
            tov_weights = [p.minutes if i in eligible_set else 0.0 for i, p in enumerate(players)]
            flags.append("count_creator:tov_fallback_minutes_weights")
        adds_tov = _distribute_additional(opp[creator_idx][4], tov_weights, recipients)
        for i in recipients:
            variant_tov[i] += adds_tov.get(i, 0.0)
        variant_tov[creator_idx] = 0.0

    rows: list[CreatorAllocatedPlayer] = []
    for i, p in enumerate(players):
        variant = (opp[i][0], opp[i][1], opp[i][0] + opp[i][1], variant_ast[i], variant_tov[i])
        counts: dict[str, tuple[float, float, float, float, float]] = {
            CONTROL_ARM: cast("tuple[float, float, float, float, float]", tuple(opp[i])),
            OLD_ARM: p.old_role_counts,
            NEW_ARM: variant,
        }
        for arm, values in counts.items():
            for value in values:
                _require(
                    math.isfinite(value) and value >= 0,
                    f"{arm}: negative/nonfinite count for player {p.player_id}",
                )
            _require(
                values[3] <= p.teammate_makes_cap + 1e-9,
                f"{arm}: assists exceed teammate-make cap for player {p.player_id}",
            )
        _require(
            variant[0] == opp[i][0] and variant[1] == opp[i][1],
            f"count_creator_alloc: rebounds changed for player {p.player_id}",
        )
        if p.minutes <= 0:
            _require(
                all(v == 0.0 for v in variant),
                f"count_creator_alloc: zero-minute player {p.player_id} received production",
            )
        if creator_absent and creator_idx is not None:
            if i == creator_idx:
                _require(
                    variant[3] == 0.0 and variant[4] == 0.0,
                    "count_creator_alloc: absent creator received ast/tov",
                )
            elif i not in eligible_set:
                _require(
                    variant[3] == opp[i][3] and variant[4] == opp[i][4],
                    f"count_creator_alloc: non-creator absent player {p.player_id} was touched",
                )
        else:
            _require(
                variant == counts[CONTROL_ARM],
                "count_creator_alloc: creator-present slate is not an exact no-op",
            )
        rows.append(
            CreatorAllocatedPlayer(
                player_id=p.player_id,
                counts_by_arm=counts,
                eligible=i in eligible_set,
                scenario_absent=bool(eligible_idx) and i not in eligible_set and p.minutes > 0,
                is_count_creator=creator_idx is not None and i == creator_idx,
                creation_load=p.creation_load,
            )
        )

    if creator_absent:
        _require(
            abs(sum(variant_tov) - sum(c[4] for c in opp)) <= 1e-9,
            "count_creator_alloc: turnover conservation failed",
        )
        _require(
            abs(sum(variant_ast) + shortfall - sum(c[3] for c in opp)) <= 1e-9,
            "count_creator_alloc: assist conservation (incl. residual shortfall) failed",
        )
    return CreatorSlateAllocation(
        slate=slate,
        rows=tuple(rows),
        count_creator_id=creator_id,
        count_creator_load=creator_load,
        count_creator_absent=creator_absent,
        old_creator_id=old_creator_id,
        old_creator_absent=old_absent,
        assist_unallocated_shortfall=shortfall,
        flags=tuple(dict.fromkeys(flags)),
    )


def creator_inputs_from_559_slate(
    slate: RebSlateInput, allocation: RebSlateAllocation
) -> CreatorSlateInput:
    """Build #609 slate inputs from a #559 slate/allocation (imported APIs).

    Raw weights are recomputed with the #559 formulas from the slate's
    rates; ``recent_ast_tov_per_game`` is unavailable on #559 slate inputs
    and is left unknown (the real-data adapter computes it from history).
    """
    by_pid = {row.player_id: row for row in allocation.rows}
    players: list[CreatorPlayerInput] = []
    for p in slate.players:
        row = by_pid[p.player_id]
        active = p.minutes > 0
        teammate = max(0.0, slate.budgets.fgm_total - p.makes_proj) if active else 0.0
        possess = p.minutes / 48.0 * slate.pace48 if active else 0.0
        raw_tov = _clip01(p.tov_rate) * possess if active else 0.0
        raw_ast = (
            min(_clip01(p.ast_rate) * teammate * (p.minutes / 48.0), teammate) if active else 0.0
        )
        players.append(
            CreatorPlayerInput(
                player_id=p.player_id,
                minutes=p.minutes,
                p_play_proxy=p.p_play_proxy,
                handler_rate_per_min=p.handler_rate_per_min,
                recent_ast_tov_per_game=None,
                opportunity_counts=row.counts_by_arm[CONTROL_ARM],
                old_role_counts=row.counts_by_arm[OLD_ARM],
                raw_ast_weight=raw_ast,
                raw_tov_weight=raw_tov,
                teammate_makes_cap=teammate,
                handler_fallback="handler_rate:league_fallback" in p.fallback_flags,
            )
        )
    return CreatorSlateInput(
        game_id=slate.game_id,
        team_id=slate.team_id,
        basis=slate.basis,
        game_date=slate.game_date,
        players=tuple(players),
    )


# --- scorer-facing rows ----------------------------------------------------------


@dataclass(frozen=True)
class CreatorRuleRow:
    game_id: str
    season_start_year: int
    game_date: date
    origin_iso: str
    team_id: str
    opp_team_id: str
    player_id: int
    eligibility_basis: str
    basis: str
    minutes_basis: float
    conditional_minutes: float
    expected_minutes: float
    p_play_proxy: float | None
    pace48: float
    counts_by_arm: dict[str, tuple[float, float, float, float, float]]
    team_by_arm: dict[str, TeamCategories]
    actuals: tuple[float | None, float | None, float | None, float | None, float | None]
    actual_minutes: float
    appeared: bool
    participated: bool
    actual_basis: str
    explicit_dnp: bool | None = None
    starter_proxy: bool = False
    trade_first_game: bool = False
    scenario_absent: bool = False
    count_creator_id: int | None = None
    count_creator_absent: bool = False
    is_absent_count_creator: bool = False
    is_count_creator: bool = False
    count_creator_load: float | None = None
    count_creator_minutes_basis: float | None = None
    handler_rate_per_min: float = 0.0
    recent_ast_tov_per_game: float | None = None
    creation_load: float = 0.0
    old_absent_creator_slate: bool = False
    handler_fallback: bool = False
    fallback_flags: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.basis not in (_BASIS_CONDITIONAL, _BASIS_UNCONDITIONAL):
            raise ValueError(f"unknown minute basis {self.basis!r}")
        if len(self.actuals) != len(STAT_NAMES):
            raise ValueError("actuals must align with STAT_NAMES")
        if set(self.counts_by_arm) != set(ARMS):
            raise ValueError(f"counts_by_arm must carry exactly the arms {ARMS}")
        if set(self.team_by_arm) != set(ARMS):
            raise ValueError(f"team_by_arm must carry exactly the arms {ARMS}")
        if self.eligibility_basis not in (BASIS_HISTORICAL_PROXY, BASIS_VERIFIED_ROSTER):
            raise ValueError(f"unknown eligibility basis {self.eligibility_basis!r}")

    @property
    def key(self) -> tuple[str, str, int, str, str]:
        return (self.game_id, self.team_id, self.player_id, self.origin_iso, self.basis)


def _check_sample_basis(rows: Sequence[CreatorRuleRow], sample: str) -> None:
    if sample not in SAMPLES:
        raise ValueError(f"unknown sample {sample!r}; expected one of {SAMPLES}")
    bases = {r.eligibility_basis for r in rows}
    row_bases = {r.basis for r in rows}
    if sample == "historical_proxy_all":
        if bases not in (set(), {BASIS_HISTORICAL_PROXY}):
            raise ValueError(
                "historical_proxy_all sample requires eligibility_basis="
                f"{BASIS_HISTORICAL_PROXY!r} on every row; got {sorted(bases)}"
            )
        if row_bases not in (set(), {_BASIS_UNCONDITIONAL}):
            raise ValueError("historical_proxy_all sample requires unconditional-basis rows")
    if sample == "eligible_roster":
        if bases not in (set(), {BASIS_VERIFIED_ROSTER}):
            raise ValueError(
                "eligible_roster sample requires eligibility_basis="
                f"{BASIS_VERIFIED_ROSTER!r} on every row; got {sorted(bases)}"
            )
        if row_bases not in (set(), {_BASIS_UNCONDITIONAL}):
            raise ValueError("eligible_roster sample requires unconditional-basis rows")
    if sample == "conditional_on_playing":
        if len(bases) > 1:
            raise ValueError(
                "conditional_on_playing rows mix eligibility bases "
                f"{sorted(bases)}; score each basis separately"
            )
        if row_bases not in (set(), {_BASIS_CONDITIONAL}):
            raise ValueError("conditional_on_playing sample requires conditional-basis rows")


def _check_duplicate_keys(rows: Sequence[CreatorRuleRow]) -> None:
    seen: set[tuple[str, str, int, str, str]] = set()
    for row in rows:
        if row.key in seen:
            raise ValueError(f"duplicate allocation key {row.key}")
        seen.add(row.key)


def _actual_for(row: CreatorRuleRow, sample: str, stat_index: int) -> float | None:
    """Scored actual for one row/statistic, mirroring #557/#559 samples."""
    if sample == "conditional_on_playing":
        if not row.participated:
            return None
        return row.actuals[stat_index]
    if sample == "historical_proxy_all":
        if row.appeared:
            return row.actuals[stat_index]
        if row.actual_basis == "proxy_nonappearance":
            return 0.0
        return None
    if sample == "eligible_roster":
        if row.appeared:
            return row.actuals[stat_index]
        if row.explicit_dnp is True and row.actual_basis == "explicit_dnp":
            return 0.0
        return None
    raise ValueError(f"unknown sample {sample!r}")


def _exclusion_kind(row: CreatorRuleRow, sample: str) -> str:
    if sample == "conditional_on_playing" and not row.participated:
        return "excluded"
    return "unknown"


def _metric_cell(
    n: int,
    abs_sum: float,
    sq_sum: float,
    bias_sum: float,
    poisson_sum: float,
    n_floored: int,
    n_unknown: int,
    n_excluded: int,
) -> dict[str, Any]:
    return {
        "n": n,
        "n_unknown_actual": n_unknown,
        "n_sample_excluded": n_excluded,
        "mae": abs_sum / n if n else None,
        "rmse": math.sqrt(sq_sum / n) if n else None,
        "bias": bias_sum / n if n else None,
        "poisson_log_score": poisson_sum / n if n else None,
        "poisson_nll": -poisson_sum / n if n else None,
        "poisson_floor": POISSON_FLOOR,
        "n_poisson_floored": n_floored,
    }


def score_rows(
    rows: Sequence[CreatorRuleRow], *, sample: SampleName, arms: Sequence[str] = ARMS
) -> dict[str, Any]:
    """Matched MAE/RMSE/bias and Poisson scores per arm/statistic, one sample."""
    _check_sample_basis(rows, sample)
    _check_duplicate_keys(rows)
    for arm in arms:
        if arm not in ARMS:
            raise ValueError(f"unknown arm {arm!r}; expected one of {ARMS}")
    acc: dict[str, dict[str, list[float]]] = {
        arm: {stat: [0.0] * 8 for stat in STAT_NAMES} for arm in arms
    }
    for row in rows:
        actuals = [_actual_for(row, sample, j) for j in range(len(STAT_NAMES))]
        for arm in arms:
            counts = row.counts_by_arm[arm]
            for j, stat in enumerate(STAT_NAMES):
                cell = acc[arm][stat]
                actual = actuals[j]
                if actual is None:
                    if _exclusion_kind(row, sample) == "unknown":
                        cell[6] += 1
                    else:
                        cell[7] += 1
                    continue
                pred = float(counts[j])
                err = pred - actual
                cell[0] += 1
                cell[1] += abs(err)
                cell[2] += err * err
                cell[3] += err
                cell[4] += poisson_log_score(actual, pred)
                if pred < POISSON_FLOOR:
                    cell[5] += 1
    out: dict[str, Any] = {}
    for arm in arms:
        out[arm] = {}
        for stat in STAT_NAMES:
            c = acc[arm][stat]
            out[arm][stat] = _metric_cell(
                int(c[0]), c[1], c[2], c[3], c[4], int(c[5]), int(c[6]), int(c[7])
            )
    return out


def _week_interval(
    sums_by_week: Mapping[date, float],
    counts_by_week: Mapping[date, int],
    *,
    draws: int,
    seed: int,
) -> tuple[float, float] | None:
    """Monday-week resampling interval, identical algorithm to #557/#559."""
    weeks = sorted(sums_by_week)
    if not weeks:
        return None
    if draws <= 0:
        total = sum(sums_by_week.values())
        count = sum(counts_by_week.values())
        value = total / count if count else None
        return None if value is None else (value, value)
    sums = np.array([sums_by_week[w] for w in weeks], dtype=np.float64)
    counts = np.array([counts_by_week[w] for w in weeks], dtype=np.float64)
    rng = np.random.default_rng(seed)
    index = rng.integers(0, len(weeks), size=(draws, len(weeks)))
    estimates = sums[index].sum(axis=1) / counts[index].sum(axis=1)
    lower, upper = np.percentile(estimates, [2.5, 97.5])
    return float(lower), float(upper)


def paired_delta(
    rows: Sequence[CreatorRuleRow],
    *,
    sample: SampleName,
    candidate: str,
    control: str,
    stat: StatName,
    draws: int = BOOTSTRAP_DRAWS,
    seed: int = BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """Paired candidate-minus-control deltas on identical matched rows/weeks."""
    _check_sample_basis(rows, sample)
    _check_duplicate_keys(rows)
    if candidate not in ARMS or control not in ARMS:
        raise ValueError(f"unknown arm(s) {candidate!r}/{control!r}; expected one of {ARMS}")
    j = STAT_NAMES.index(stat)
    mae_sums: dict[date, float] = defaultdict(float)
    mse_sums: dict[date, float] = defaultdict(float)
    poisson_sums: dict[date, float] = defaultdict(float)
    counts_by_week: dict[date, int] = defaultdict(int)
    cand_abs: list[float] = []
    ctrl_abs: list[float] = []
    cand_sq: list[float] = []
    ctrl_sq: list[float] = []
    cand_pois: list[float] = []
    ctrl_pois: list[float] = []
    n_unknown = 0
    n_excluded = 0
    for row in rows:
        actual = _actual_for(row, sample, j)
        if actual is None:
            if _exclusion_kind(row, sample) == "unknown":
                n_unknown += 1
            else:
                n_excluded += 1
            continue
        week = monday_week(row.game_date)
        cand_err = float(row.counts_by_arm[candidate][j]) - actual
        ctrl_err = float(row.counts_by_arm[control][j]) - actual
        cand_score = poisson_log_score(actual, float(row.counts_by_arm[candidate][j]))
        ctrl_score = poisson_log_score(actual, float(row.counts_by_arm[control][j]))
        mae_sums[week] += abs(cand_err) - abs(ctrl_err)
        mse_sums[week] += cand_err * cand_err - ctrl_err * ctrl_err
        poisson_sums[week] += cand_score - ctrl_score
        counts_by_week[week] += 1
        cand_abs.append(abs(cand_err))
        ctrl_abs.append(abs(ctrl_err))
        cand_sq.append(cand_err * cand_err)
        ctrl_sq.append(ctrl_err * ctrl_err)
        cand_pois.append(cand_score)
        ctrl_pois.append(ctrl_score)
    n = len(cand_abs)

    def _mean(values: list[float]) -> float | None:
        return float(np.mean(values)) if values else None

    cand_pois_mean = _mean(cand_pois)
    ctrl_pois_mean = _mean(ctrl_pois)
    return {
        "stat": stat,
        "sample": sample,
        "candidate": candidate,
        "control": control,
        "n": n,
        "n_unknown_actual": n_unknown,
        "n_sample_excluded": n_excluded,
        "weeks": len(counts_by_week),
        "mae_candidate": _mean(cand_abs),
        "mae_control": _mean(ctrl_abs),
        "delta_mae": (float(np.mean(cand_abs)) - float(np.mean(ctrl_abs))) if n else None,
        "ci95_week_mae": _week_interval(mae_sums, counts_by_week, draws=draws, seed=seed),
        "rmse_candidate": float(np.sqrt(np.mean(cand_sq))) if n else None,
        "rmse_control": float(np.sqrt(np.mean(ctrl_sq))) if n else None,
        "delta_mse": (float(np.mean(cand_sq)) - float(np.mean(ctrl_sq))) if n else None,
        "ci95_week_mse": _week_interval(mse_sums, counts_by_week, draws=draws, seed=seed),
        "poisson_log_score_candidate": cand_pois_mean,
        "poisson_log_score_control": ctrl_pois_mean,
        "poisson_nll_candidate": -cand_pois_mean if cand_pois_mean is not None else None,
        "poisson_nll_control": -ctrl_pois_mean if ctrl_pois_mean is not None else None,
        "delta_poisson_log_score": (float(np.mean(cand_pois)) - float(np.mean(ctrl_pois)))
        if n
        else None,
        "ci95_week_poisson_log_score": _week_interval(
            poisson_sums, counts_by_week, draws=draws, seed=seed
        ),
        "poisson_floor": POISSON_FLOOR,
    }


def beats_control(paired: Mapping[str, Any]) -> bool:
    """True only when the paired week MAE interval lies wholly below zero."""
    interval = paired.get("ci95_week_mae")
    delta = paired.get("delta_mae")
    return bool(delta is not None and delta < 0 and interval is not None and interval[1] < 0)


def _significantly_worse(paired: Mapping[str, Any]) -> bool:
    interval = paired.get("ci95_week_mae")
    delta = paired.get("delta_mae")
    return bool(delta is not None and delta > 0 and interval is not None and interval[0] > 0)


# --- slices ------------------------------------------------------------------------

SLICE_DIMS: tuple[str, ...] = (
    "count_creator_slate",
    "creator_minutes_band",
    "minutes_band",
    "role_proxy",
    "trade_first_game",
    "scenario_absent_player",
)


def _minutes_band(minutes: float) -> str:
    if minutes >= 25.0:
        return "regular_ge25"
    if minutes >= 10.0:
        return "rotation_10_to_25"
    return "bench_lt10"


def _slice_buckets(row: CreatorRuleRow) -> dict[str, str]:
    if row.count_creator_minutes_basis is None:
        creator_band = "no_count_creator"
    else:
        creator_band = f"creator_{_minutes_band(row.count_creator_minutes_basis)}"
    return {
        "count_creator_slate": (
            "count_creator_absent_in_scenario"
            if row.count_creator_absent
            else "count_creator_present_in_scenario"
        ),
        "creator_minutes_band": creator_band,
        "minutes_band": _minutes_band(row.minutes_basis),
        "role_proxy": "starter_proxy" if row.starter_proxy else "bench_proxy",
        "trade_first_game": "trade_first_game" if row.trade_first_game else "not_trade_first_game",
        "scenario_absent_player": (
            "scenario_absent" if row.scenario_absent else "scenario_eligible"
        ),
    }


def slice_scores(rows: Sequence[CreatorRuleRow], *, sample: SampleName) -> dict[str, Any]:
    """Per-slice point scores (headline intervals stay in paired deltas)."""
    _check_sample_basis(rows, sample)
    _check_duplicate_keys(rows)
    acc: dict[tuple[str, str, str, str], list[float]] = {}
    for row in rows:
        buckets = _slice_buckets(row)
        actuals = [_actual_for(row, sample, j) for j in range(len(STAT_NAMES))]
        for dim, bucket in buckets.items():
            for arm in ARMS:
                counts = row.counts_by_arm[arm]
                for j, stat in enumerate(STAT_NAMES):
                    key = (dim, bucket, arm, stat)
                    cell = acc.get(key)
                    if cell is None:
                        cell = [0.0] * 8
                        acc[key] = cell
                    actual = actuals[j]
                    if actual is None:
                        if _exclusion_kind(row, sample) == "unknown":
                            cell[6] += 1
                        else:
                            cell[7] += 1
                        continue
                    pred = float(counts[j])
                    err = pred - actual
                    cell[0] += 1
                    cell[1] += abs(err)
                    cell[2] += err * err
                    cell[3] += err
                    cell[4] += poisson_log_score(actual, pred)
                    if pred < POISSON_FLOOR:
                        cell[5] += 1
    out: dict[str, Any] = {}
    for dim in SLICE_DIMS:
        out[dim] = {}
        buckets_seen = sorted({k[1] for k in acc if k[0] == dim})
        for bucket in buckets_seen:
            out[dim][bucket] = {}
            for arm in ARMS:
                out[dim][bucket][arm] = {}
                for stat in STAT_NAMES:
                    c = acc.get((dim, bucket, arm, stat), [0.0] * 8)
                    out[dim][bucket][arm][stat] = _metric_cell(
                        int(c[0]), c[1], c[2], c[3], c[4], int(c[5]), int(c[6]), int(c[7])
                    )
    return out


def _rows_for_seasons(
    rows: Sequence[CreatorRuleRow], seasons: Sequence[int]
) -> list[CreatorRuleRow]:
    allowed = set(seasons)
    return [r for r in rows if r.season_start_year in allowed]


CONTRASTS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    (NEW_ARM, CONTROL_ARM, tuple(STAT_NAMES)),
    (OLD_ARM, CONTROL_ARM, tuple(STAT_NAMES)),
    (NEW_ARM, OLD_ARM, tuple(STAT_NAMES)),
)
SLICE_CONTRASTS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    (NEW_ARM, CONTROL_ARM, ("assists", "turnovers")),
    (OLD_ARM, CONTROL_ARM, ("assists", "turnovers")),
    (NEW_ARM, OLD_ARM, ("assists", "turnovers")),
)


def _paired_block(
    rows: Sequence[CreatorRuleRow],
    contrasts: Sequence[tuple[str, str, tuple[str, ...]]],
    draws: int,
) -> dict[str, Any]:
    return {
        f"{cand}_minus_{ctrl}": {
            stat: paired_delta(
                rows,
                sample="historical_proxy_all",
                candidate=cand,
                control=ctrl,
                stat=cast(StatName, stat),
                draws=draws,
            )
            for stat in stats
        }
        for cand, ctrl, stats in contrasts
    }


def score_sets(
    conditional_rows: Sequence[CreatorRuleRow],
    unconditional_rows: Sequence[CreatorRuleRow],
    *,
    draws: int = BOOTSTRAP_DRAWS,
) -> dict[str, Any]:
    """Per-set headline (proxy) scores/paired deltas and conditional scores."""
    results: dict[str, Any] = {}
    for set_name, seasons in SETS:
        proxy_rows = _rows_for_seasons(unconditional_rows, seasons)
        cond_rows = _rows_for_seasons(conditional_rows, seasons)
        absent_rows = [r for r in proxy_rows if r.count_creator_absent]
        present_rows = [r for r in proxy_rows if not r.count_creator_absent]
        absent_paired = _paired_block(absent_rows, SLICE_CONTRASTS, draws)
        absent_primary = absent_paired[f"{NEW_ARM}_minus_{CONTROL_ARM}"]
        absent_week_clusters = {
            "assists": absent_primary["assists"].get("weeks"),
            "turnovers": absent_primary["turnovers"].get("weeks"),
        }
        entry: dict[str, Any] = {
            "seasons": list(seasons),
            "forecast_rows_proxy": len(proxy_rows),
            "forecast_rows_conditional": len(cond_rows),
            "historical_proxy_all": {
                "arms": score_rows(proxy_rows, sample="historical_proxy_all"),
                "paired": _paired_block(proxy_rows, CONTRASTS, draws),
                "count_creator_absent_slice": {
                    "forecast_rows": len(absent_rows),
                    "week_clusters_count_minus_opportunity": absent_week_clusters,
                    "interval_reliability": "unreliable_few_monday_week_clusters",
                    "interval_note": (
                        "Monday-week percentile intervals in this slice rest on "
                        "2-4 week clusters (see week_clusters_count_minus_"
                        "opportunity); do not read them as credible 95% intervals"
                    ),
                    "paired": absent_paired,
                    "arms": score_rows(absent_rows, sample="historical_proxy_all")
                    if absent_rows
                    else {},
                },
                "count_creator_present_slice": {
                    "forecast_rows": len(present_rows),
                    "paired": _paired_block(
                        present_rows,
                        ((NEW_ARM, CONTROL_ARM, ("assists", "turnovers", "rebounds")),),
                        draws,
                    ),
                },
                "slices": slice_scores(proxy_rows, sample="historical_proxy_all"),
            },
            "conditional_on_playing": {
                "note": (
                    "diagnostic only: conditional rows are realised participants, "
                    "inheriting #557's selection caveat; headline comparisons use "
                    "historical_proxy_all"
                ),
                "arms": score_rows(cond_rows, sample="conditional_on_playing"),
            },
            "eligible_roster": {
                "available": False,
                "rows_with_verified_basis": 0,
                "reason": (
                    "no verified dated roster basis in the pinned historical inputs; "
                    "historical proxy rows are never relabelled as eligible"
                ),
            },
        }
        if set_name in ("gold_pooled", "silver_2025_26"):
            entry["conditional_on_playing"]["slices"] = slice_scores(
                cond_rows, sample="conditional_on_playing"
            )
        results[set_name] = entry
    return results


def _slice_verdict(ast_paired: Mapping[str, Any], tov_paired: Mapping[str, Any]) -> dict[str, Any]:
    ast_beats = beats_control(ast_paired)
    tov_beats = beats_control(tov_paired)
    tov_worse = _significantly_worse(tov_paired)
    return {
        "assists_beats_opportunity": ast_beats,
        "turnovers_beats_opportunity": tov_beats,
        "turnovers_significantly_worse": tov_worse,
        "passes_frozen_falsification": bool(ast_beats and (tov_beats or not tov_worse)),
        "strong_pass_both_beat": bool(ast_beats and tov_beats),
    }


def falsification_verdict(results: Mapping[str, Any]) -> dict[str, Any]:
    """Apply the predeclared ``FALSIFICATION_RULE`` to scored set results."""
    per_set: dict[str, Any] = {}
    for set_name in ("gold_pooled", "silver_2025_26"):
        try:
            paired = results[set_name]["historical_proxy_all"]["count_creator_absent_slice"][
                "paired"
            ][f"{NEW_ARM}_minus_{CONTROL_ARM}"]
            verdict = _slice_verdict(paired["assists"], paired["turnovers"])
            verdict["n"] = paired["assists"].get("n")
            verdict["delta_mae_assists"] = paired["assists"].get("delta_mae")
            verdict["ci95_week_mae_assists"] = paired["assists"].get("ci95_week_mae")
            verdict["delta_mae_turnovers"] = paired["turnovers"].get("delta_mae")
            verdict["ci95_week_mae_turnovers"] = paired["turnovers"].get("ci95_week_mae")
            verdict["week_clusters_count_minus_opportunity"] = {
                "assists": paired["assists"].get("weeks"),
                "turnovers": paired["turnovers"].get("weeks"),
            }
            verdict["interval_reliability"] = "unreliable_few_monday_week_clusters"
        except (KeyError, TypeError):
            verdict = {"passes_frozen_falsification": False, "available": False}
        per_set[set_name] = verdict
    adopt = all(bool(v.get("passes_frozen_falsification")) for v in per_set.values())
    return {
        "rule": FALSIFICATION_RULE,
        "per_set": per_set,
        "adopt_count_creator_alloc": adopt,
        "retained_arm_if_not_adopted": CONTROL_ARM,
        "rejection_scope": (
            "count-rule creators flagged by #557 recent-team proxy on the "
            "unconditional surface, almost entirely opening-week starters; test "
            "says essentially nothing "
            "about mid-season creator absence (and does not reject true "
            "primary-creator absence redistribution)"
        ),
    }


# --- pinned historical build (reuses #559 rows; adds creation-load inputs) ------


@dataclass(frozen=True)
class BuildResult:
    conditional_rows: tuple[CreatorRuleRow, ...]
    unconditional_rows: tuple[CreatorRuleRow, ...]
    coverage: dict[str, Any]
    digests: dict[str, Any]
    creator_population: dict[str, Any]


def _f(value: Any) -> float | None:
    return None if value is None else float(value)


def _quantiles(values: Sequence[float]) -> dict[str, Any]:
    if not values:
        return {"n": 0}
    arr = np.array(values, dtype=np.float64)
    return {
        "n": int(arr.size),
        "mean": float(np.mean(arr)),
        "median": float(np.percentile(arr, 50)),
        "q25": float(np.percentile(arr, 25)),
        "q75": float(np.percentile(arr, 75)),
        "min": float(np.min(arr)),
        "max": float(np.max(arr)),
    }


def _creator_stat_block(records: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    return {
        "expected_minutes_39": _quantiles(
            [float(r["expected_minutes"]) for r in records if r.get("expected_minutes") is not None]
        ),
        "conditional_minutes": _quantiles([float(r["conditional_minutes"]) for r in records]),
        "basis_minutes": _quantiles([float(r["basis_minutes"]) for r in records]),
        "p_play_proxy": _quantiles(
            [float(r["p_play"]) for r in records if r.get("p_play") is not None]
        ),
        "n_p_play_unknown": sum(1 for r in records if r.get("p_play") is None),
        "p_play_proxy_distinct_values": sorted(
            {float(r["p_play"]) for r in records if r.get("p_play") is not None}
        ),
        "starter_proxy_count": int(sum(1 for r in records if r.get("starter_proxy"))),
        "trade_first_game_count": int(sum(1 for r in records if r.get("trade_first_game"))),
        "creation_load": _quantiles([float(r["load"]) for r in records]),
        "recent_ast_tov_per_game": _quantiles(
            [float(r["per_game"]) for r in records if r.get("per_game") is not None]
        ),
        "handler_rate_per_min": _quantiles([float(r["handler_rate"]) for r in records]),
    }


def _load_creation_history(
    data_root: Path,
) -> tuple[
    dict[int, list[RebAstHistory]],
    dict[int, list[date]],
    list[date],
    list[float],
    list[float],
]:
    """Strictly-earlier creator history plus expanding league handler prefix.

    Returns per-player histories/dates and (dates, cumulative count,
    cumulative minutes) over all regular positive-minute appearances with
    both ast+tov known, for the expanding league fallback rate.
    """
    from bil.models.darko.validation import _load_all_logs_and_games
    from bil.models.expected_impact_outer import ADDENDUM, parse_config

    raw = data_root / "raw"
    logs, _games = _load_all_logs_and_games(raw, parse_config(ADDENDUM.read_text()))
    appearances: list[Any] = []
    for season in sorted(logs):
        appearances.extend(logs[season])
    appearances.sort(key=lambda a: (a.game_date, a.game_id, str(a.player_id)))

    history: dict[int, list[RebAstHistory]] = defaultdict(list)
    league_rows: list[tuple[date, float, float]] = []
    for app in appearances:
        if app.season_type != "regular":
            continue
        pid = int(app.player_id)
        minutes = app.minutes_ms / 60_000.0
        ast = _f(app.ast)
        tov = _f(app.tov)
        history[pid].append(
            RebAstHistory(
                game_date=app.game_date,
                player_id=pid,
                team_id=str(app.team_id),
                minutes=minutes,
                possessions=None,
                oreb=_f(app.oreb),
                dreb=_f(app.dreb),
                ast=ast,
                tov=tov,
                fgm=_f(app.fgm),
                team_oreb_opp=None,
                team_dreb_opp=None,
                team_fgm=None,
            )
        )
        if minutes > 0 and ast is not None and tov is not None:
            league_rows.append((app.game_date, ast + tov, minutes))
    for hist in history.values():
        hist.sort(key=lambda r: (r.game_date, r.player_id))
    dates_by_player = {pid: [r.game_date for r in hist] for pid, hist in history.items()}
    league_rows.sort(key=lambda x: x[0])
    lg_dates = [d for d, _c, _m in league_rows]
    lg_cnt_prefix: list[float] = []
    lg_min_prefix: list[float] = []
    run_c = 0.0
    run_m = 0.0
    for _d, c, m in league_rows:
        run_c += c
        run_m += m
        lg_cnt_prefix.append(run_c)
        lg_min_prefix.append(run_m)
    return dict(history), dates_by_player, lg_dates, lg_cnt_prefix, lg_min_prefix


def build_creator_rows(data_root: Path) -> BuildResult:
    """#609 rows on the exact #559 slates (opportunity/old arms imported)."""
    from bil.models.m12_rebound_assist import ReboundAssistRow

    built559 = build_reb_allocations(data_root)
    history, dates_by_player, lg_dates, lg_cnt_prefix, lg_min_prefix = _load_creation_history(
        data_root
    )

    def league_rate_at(day: date) -> float:
        idx = bisect.bisect_left(lg_dates, day)
        if idx <= 0 or lg_min_prefix[idx - 1] <= 0:
            return 0.0
        return lg_cnt_prefix[idx - 1] / lg_min_prefix[idx - 1]

    coverage: dict[str, Any] = {
        "slates_by_basis": Counter(),
        "count_creator_absent_slates_by_basis": Counter(),
        "old_creator_absent_slates_by_basis": Counter(),
        "no_count_creator_slates_by_basis": Counter(),
        "old_replication_mismatch_slates_by_basis": Counter(),
        "assist_cap_shortfall_slates_by_basis": Counter(),
        "handler_fallback_players_by_basis": Counter(),
        "trade_first_game_rows_by_basis": Counter(),
        "trade_first_game_rows_by_basis_season": Counter(),
        "frontcourt_rebounds": FRONTCOURT_DISPOSITION,
        "note": (
            "rebounds unchanged by design in count_creator_alloc (oreb/dreb copied "
            "from opportunity_alloc); frontcourt role variant untestable in the "
            "#559 pool -- see frontcourt_rebounds"
        ),
    }
    pop_records: dict[str, dict[str, list[dict[str, Any]]]] = {
        _BASIS_UNCONDITIONAL: {
            "count_all": [],
            "count_absent": [],
            "count_present": [],
            "old_absent": [],
            "old_all": [],
        },
        _BASIS_CONDITIONAL: {
            "count_all": [],
            "count_absent": [],
            "count_present": [],
            "old_absent": [],
            "old_all": [],
        },
    }

    out_by_basis: dict[str, list[CreatorRuleRow]] = {
        _BASIS_CONDITIONAL: [],
        _BASIS_UNCONDITIONAL: [],
    }
    rows559_by_basis: dict[str, Sequence[ReboundAssistRow]] = {
        _BASIS_CONDITIONAL: built559.conditional_rows,
        _BASIS_UNCONDITIONAL: built559.unconditional_rows,
    }
    season_first_by_basis: dict[str, dict[int, date]] = {}
    for basis, rows559 in rows559_by_basis.items():
        season_first: dict[int, date] = {}
        for row in rows559:
            current = season_first.get(row.season_start_year)
            if current is None or row.game_date < current:
                season_first[row.season_start_year] = row.game_date
        season_first_by_basis[basis] = season_first
        groups: dict[tuple[str, str], list[ReboundAssistRow]] = defaultdict(list)
        for row in rows559:
            groups[(row.game_id, row.team_id)].append(row)
        for (game_id, team_id), slate_rows559 in sorted(
            groups.items(), key=lambda kv: (kv[1][0].game_date, kv[0][0], kv[0][1])
        ):
            coverage["slates_by_basis"][basis] += 1
            day = slate_rows559[0].game_date
            league_rate = league_rate_at(day)
            by_pid559 = {r.player_id: r for r in slate_rows559}
            players: list[CreatorPlayerInput] = []
            profiles: dict[int, CreationProfile] = {}
            for r559 in slate_rows559:
                hist = history.get(r559.player_id, [])
                dates = dates_by_player.get(r559.player_id, [])
                prior = hist[: bisect.bisect_left(dates, day)]
                profile = _profile_from_prior_positive(prior, league_rate)
                profiles[r559.player_id] = profile
                if profile.league_fallback:
                    coverage["handler_fallback_players_by_basis"][basis] += 1
                opp_counts = r559.counts_by_arm[CONTROL_ARM]
                cap = (
                    max(0.0, r559.budgets.fgm_total - r559.makes_proj)
                    if r559.minutes_basis > 0
                    else 0.0
                )
                # Raw #559 weights are proportional to opportunity counts
                # (uniform reconcile scaling per slate), so opp counts are
                # exact proportional weights for redistribution.
                players.append(
                    CreatorPlayerInput(
                        player_id=r559.player_id,
                        minutes=r559.minutes_basis,
                        p_play_proxy=r559.p_play_proxy,
                        handler_rate_per_min=profile.rate_per_min,
                        recent_ast_tov_per_game=profile.per_game,
                        opportunity_counts=opp_counts,
                        old_role_counts=r559.counts_by_arm[OLD_ARM],
                        raw_ast_weight=opp_counts[3],
                        raw_tov_weight=opp_counts[4],
                        teammate_makes_cap=cap,
                        handler_fallback=profile.league_fallback,
                    )
                )
                if r559.trade_first_game:
                    coverage["trade_first_game_rows_by_basis"][basis] += 1
                    coverage["trade_first_game_rows_by_basis_season"][
                        f"{basis}:{r559.season_start_year}"
                    ] += 1
            slate = CreatorSlateInput(
                game_id=game_id,
                team_id=team_id,
                basis=basis,
                game_date=day,
                players=tuple(players),
            )
            alloc = allocate_creator_slate(slate)
            if alloc.count_creator_absent:
                coverage["count_creator_absent_slates_by_basis"][basis] += 1
            if alloc.old_creator_absent:
                coverage["old_creator_absent_slates_by_basis"][basis] += 1
            if alloc.count_creator_id is None:
                coverage["no_count_creator_slates_by_basis"][basis] += 1
            if alloc.assist_unallocated_shortfall > RECON_TOL:
                coverage["assist_cap_shortfall_slates_by_basis"][basis] += 1
            # Cross-check replicated old (per-minute) creator against #559 flags.
            old559_absent = slate_rows559[0].absent_creator_slate
            old_mismatch = alloc.old_creator_absent != old559_absent
            if alloc.old_creator_absent:
                expected_old_id = next(
                    (r.player_id for r in slate_rows559 if r.is_absent_creator), None
                )
                if expected_old_id != alloc.old_creator_id:
                    old_mismatch = True
            if old_mismatch:
                coverage["old_replication_mismatch_slates_by_basis"][basis] += 1

            def record_for(pid: int | None) -> dict[str, Any] | None:
                if pid is None or pid not in by_pid559:
                    return None
                r559 = by_pid559[pid]
                prof = profiles[pid]
                return {
                    "expected_minutes": r559.expected_minutes,
                    "conditional_minutes": r559.conditional_minutes,
                    "basis_minutes": r559.minutes_basis,
                    "p_play": r559.p_play_proxy,
                    "load": prof.rate_per_min * r559.minutes_basis,
                    "per_game": prof.per_game,
                    "handler_rate": prof.rate_per_min,
                    "game_date": r559.game_date.isoformat(),
                    "season_start_year": r559.season_start_year,
                    "starter_proxy": r559.starter_proxy,
                    "trade_first_game": r559.trade_first_game,
                }

            count_rec = record_for(alloc.count_creator_id)
            if count_rec is not None:
                pop_records[basis]["count_all"].append(count_rec)
                bucket = "count_absent" if alloc.count_creator_absent else "count_present"
                pop_records[basis][bucket].append(count_rec)
            old_rec = record_for(alloc.old_creator_id)
            if old_rec is not None:
                pop_records[basis]["old_all"].append(old_rec)
                if alloc.old_creator_absent:
                    pop_records[basis]["old_absent"].append(old_rec)

            creator_minutes = None
            if alloc.count_creator_id is not None and alloc.count_creator_id in by_pid559:
                creator_minutes = by_pid559[alloc.count_creator_id].minutes_basis
            alloc_by_pid = {r.player_id: r for r in alloc.rows}
            opp_team = slate_rows559[0].team_by_arm[CONTROL_ARM]
            for r559 in slate_rows559:
                arow = alloc_by_pid[r559.player_id]
                prof = profiles[r559.player_id]
                team_by_arm: dict[str, TeamCategories] = {
                    CONTROL_ARM: r559.team_by_arm[CONTROL_ARM],
                    OLD_ARM: r559.team_by_arm[OLD_ARM],
                    NEW_ARM: TeamCategories(
                        opp_team.oreb_team,
                        opp_team.dreb_team,
                        opp_team.tov_team,
                        _clip_residual(
                            opp_team.assist_residual, alloc.assist_unallocated_shortfall
                        ),
                    ),
                }
                flags = list(r559.fallback_flags)
                if prof.league_fallback:
                    flags.append("handler_rate:league_fallback")
                out_by_basis[basis].append(
                    CreatorRuleRow(
                        game_id=r559.game_id,
                        season_start_year=r559.season_start_year,
                        game_date=r559.game_date,
                        origin_iso=r559.origin_iso,
                        team_id=r559.team_id,
                        opp_team_id=r559.opp_team_id,
                        player_id=r559.player_id,
                        eligibility_basis=r559.eligibility_basis,
                        basis=r559.basis,
                        minutes_basis=r559.minutes_basis,
                        conditional_minutes=r559.conditional_minutes,
                        expected_minutes=r559.expected_minutes,
                        p_play_proxy=r559.p_play_proxy,
                        pace48=r559.pace48,
                        counts_by_arm=dict(arow.counts_by_arm),
                        team_by_arm=team_by_arm,
                        actuals=r559.actuals,
                        actual_minutes=r559.actual_minutes,
                        appeared=r559.appeared,
                        participated=r559.participated,
                        actual_basis=r559.actual_basis,
                        explicit_dnp=r559.explicit_dnp,
                        starter_proxy=r559.starter_proxy,
                        trade_first_game=r559.trade_first_game,
                        scenario_absent=r559.scenario_absent,
                        count_creator_id=alloc.count_creator_id,
                        count_creator_absent=alloc.count_creator_absent,
                        is_absent_count_creator=bool(
                            alloc.count_creator_absent and arow.is_count_creator
                        ),
                        is_count_creator=arow.is_count_creator,
                        count_creator_load=alloc.count_creator_load,
                        count_creator_minutes_basis=creator_minutes,
                        handler_rate_per_min=prof.rate_per_min,
                        recent_ast_tov_per_game=prof.per_game,
                        creation_load=prof.rate_per_min * r559.minutes_basis,
                        old_absent_creator_slate=r559.absent_creator_slate,
                        handler_fallback=prof.league_fallback,
                        fallback_flags=tuple(flags),
                    )
                )

    for key in list(coverage):
        if isinstance(coverage[key], Counter):
            coverage[key] = dict(coverage[key])
    creator_population: dict[str, Any] = {}
    for basis, buckets in pop_records.items():
        absent_records = buckets["count_absent"]
        season_first = season_first_by_basis.get(basis, {})
        opening_dates: list[str] = []
        midseason_dates: list[str] = []
        absent_by_season: dict[str, dict[str, Any]] = {}
        for record in absent_records:
            game_day = date.fromisoformat(str(record["game_date"]))
            season_year = int(record["season_start_year"])
            first_day = season_first.get(season_year)
            offset = (game_day - first_day).days if first_day is not None else None
            if offset is not None and offset <= 14:
                opening_dates.append(str(record["game_date"]))
            else:
                midseason_dates.append(str(record["game_date"]))
            season_block = absent_by_season.setdefault(
                str(season_year), {"n": 0, "min_date": None, "max_date": None}
            )
            season_block["n"] = int(season_block["n"]) + 1
            if season_block["min_date"] is None or str(record["game_date"]) < str(
                season_block["min_date"]
            ):
                season_block["min_date"] = str(record["game_date"])
            if season_block["max_date"] is None or str(record["game_date"]) > str(
                season_block["max_date"]
            ):
                season_block["max_date"] = str(record["game_date"])
        creator_population[basis] = {
            "count_creator_all_selected": _creator_stat_block(buckets["count_all"]),
            "count_creator_absent_subset": _creator_stat_block(buckets["count_absent"]),
            "count_creator_present_subset": _creator_stat_block(buckets["count_present"]),
            "old_per_minute_creator_all_selected": _creator_stat_block(buckets["old_all"]),
            "old_per_minute_creator_absent_subset": _creator_stat_block(buckets["old_absent"]),
            "count_creator_absent_timing": {
                "definition": (
                    "opening = game_date within 14 days after the first slate "
                    "date of the same season_start_year in the same basis pool"
                ),
                "n_absent_slates": len(absent_records),
                "n_opening_within_14d": len(opening_dates),
                "n_midseason_after_14d": len(midseason_dates),
                "midseason_dates": sorted(midseason_dates),
                "absent_date_min": min(opening_dates) if opening_dates else None,
                "absent_by_season": absent_by_season,
                "season_first_slate_dates": {
                    str(year): first_day.isoformat() for year, first_day in season_first.items()
                },
            },
        }
    return BuildResult(
        conditional_rows=tuple(out_by_basis[_BASIS_CONDITIONAL]),
        unconditional_rows=tuple(out_by_basis[_BASIS_UNCONDITIONAL]),
        coverage=coverage,
        digests=dict(built559.digests),
        creator_population=creator_population,
    )


def _clip_residual(base: float | None, shortfall: float) -> float:
    if base is None:
        return float(shortfall)
    return float(base) + float(shortfall)


def _creator_csv_rows(built: BuildResult) -> list[dict[str, Any]]:
    """Pregame-only export rows (no actuals), conditional+unconditional arms."""
    uncond_by_key = {(r.game_id, r.team_id, r.player_id): r for r in built.unconditional_rows}
    out: list[dict[str, Any]] = []
    for cond in built.conditional_rows:
        uncond = uncond_by_key.get((cond.game_id, cond.team_id, cond.player_id))
        if uncond is None:
            continue
        record: dict[str, Any] = {
            "origin_iso": cond.origin_iso,
            "game_id": cond.game_id,
            "season_start_year": cond.season_start_year,
            "game_date": cond.game_date.isoformat(),
            "team_id": cond.team_id,
            "opp_team_id": cond.opp_team_id,
            "player_id": cond.player_id,
            "eligibility_basis": cond.eligibility_basis,
            "basis_note": "conditional_and_unconditional_minutes_surfaces_same_row",
            "p_play_historical_proxy": cond.p_play_proxy,
            "conditional_minutes": cond.conditional_minutes,
            "expected_minutes_39": cond.expected_minutes,
            "projected_pace48": cond.pace48,
            "handler_rate_per_min": cond.handler_rate_per_min,
            "recent_ast_tov_per_game": cond.recent_ast_tov_per_game,
            "handler_fallback": int(cond.handler_fallback),
            "count_creator_id_conditional": cond.count_creator_id,
            "count_creator_id_unconditional": uncond.count_creator_id,
            "count_creator_absent_conditional": int(cond.count_creator_absent),
            "count_creator_absent_unconditional": int(uncond.count_creator_absent),
            "count_creator_load_conditional": cond.count_creator_load,
            "count_creator_load_unconditional": uncond.count_creator_load,
            "creation_load_conditional": cond.creation_load,
            "creation_load_unconditional": uncond.creation_load,
            "is_count_creator_conditional": int(cond.is_count_creator),
            "is_count_creator_unconditional": int(uncond.is_count_creator),
            "starter_proxy": int(cond.starter_proxy),
            "trade_first_game": int(cond.trade_first_game),
            "scenario_absent": int(cond.scenario_absent),
            "fallback_flags": ";".join(cond.fallback_flags),
        }
        for prefix, rowset in (("conditional", cond), ("unconditional", uncond)):
            for arm in ARMS:
                counts = rowset.counts_by_arm[arm]
                for j, stat in enumerate(STAT_NAMES):
                    record[f"{prefix}_{arm}_{stat}"] = counts[j]
                team_cat = rowset.team_by_arm[arm]
                record[f"{prefix}_{arm}_team_oreb"] = (
                    "" if team_cat.oreb_team is None else team_cat.oreb_team
                )
                record[f"{prefix}_{arm}_team_dreb"] = (
                    "" if team_cat.dreb_team is None else team_cat.dreb_team
                )
                record[f"{prefix}_{arm}_team_tov"] = (
                    "" if team_cat.tov_team is None else team_cat.tov_team
                )
                record[f"{prefix}_{arm}_assist_residual"] = (
                    "" if team_cat.assist_residual is None else team_cat.assist_residual
                )
        out.append(record)
    return out


def run_evidence(
    data_root: Path,
    output: Path,
    *,
    forecasts_csv: Path | None = None,
    bootstrap_draws: int = BOOTSTRAP_DRAWS,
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
    built = build_creator_rows(data_root)
    results = score_sets(built.conditional_rows, built.unconditional_rows, draws=bootstrap_draws)
    evidence: dict[str, Any] = {
        "version": VERSION,
        "evidence_label": EVIDENCE_LABEL,
        "evidence_class": (
            "retrospective development evidence on pinned artifacts; "
            "historical proxy pool labelled, not a verified roster; "
            "opportunity_alloc and role_change_alloc imported unchanged from "
            "#559; count_creator_alloc differs only in the count-based "
            "creator definition and creator-only redistribution at identical "
            "#559 budgets/minutes"
        ),
        "config": {
            "stats": list(STAT_NAMES),
            "arms": list(ARMS),
            "samples": list(SAMPLES),
            "creation_load_definition": CREATION_LOAD_DEFINITION,
            "creator_tie_break": "smallest player_id",
            "projected_participant_p_min": PROJECTED_PARTICIPANT_P_MIN,
            "falsification_rule": FALSIFICATION_RULE,
            "frontcourt_disposition": FRONTCOURT_DISPOSITION,
            "origin": "Eastern midnight on game_date; strictly earlier played dates only",
            "minutes": (
                "identical #559/#557 minutes on every arm (expected #39 "
                "unconditional; conditional surface for the conditional sample)"
            ),
            "weights_note": (
                "real-data redistribution weights use opportunity counts, which "
                "are proportional to #559 raw weights under the uniform "
                "per-slate reconcile scaling; synthetic #559-slate adapter "
                "recomputes the raw formulas directly"
            ),
            "bootstrap_draws": bootstrap_draws,
            "bootstrap_seed": BOOTSTRAP_SEED,
            "paired_interval": "Monday-Sunday Eastern week resampling, seed 535",
            "count_score": {
                "score": "poisson_log_score = mean log pmf (higher better); poisson_nll = -poisson_log_score",
                "floor": POISSON_FLOOR,
            },
        },
        "input_digests": built.digests,
        "coverage": built.coverage,
        "creator_population": built.creator_population,
        "results": results,
        "falsification": falsification_verdict(results),
        "runtime_seconds": round(time.perf_counter() - started, 1),
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(evidence, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if forecasts_csv is not None:
        records = _creator_csv_rows(built)
        forecasts_csv.parent.mkdir(parents=True, exist_ok=True)
        opener = gzip.open if forecasts_csv.suffix == ".gz" else open
        with opener(forecasts_csv, "wt", newline="", encoding="utf-8") as handle:
            if records:
                writer = csv.DictWriter(handle, fieldnames=list(records[0].keys()))
                writer.writeheader()
                writer.writerows(records)
    return evidence


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True, help="evidence JSON (must not exist)")
    parser.add_argument(
        "--forecasts-csv", type=Path, help="pregame-only allocation CSV[.gz] (must not exist)"
    )
    parser.add_argument("--bootstrap-draws", type=int, default=BOOTSTRAP_DRAWS)
    args = parser.parse_args(argv)
    run_evidence(
        args.data_root.resolve(),
        args.output.resolve(),
        forecasts_csv=args.forecasts_csv.resolve() if args.forecasts_csv else None,
        bootstrap_draws=args.bootstrap_draws,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
