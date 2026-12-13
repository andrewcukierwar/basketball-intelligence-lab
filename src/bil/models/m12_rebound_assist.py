"""Allocate rebounds, assists and turnovers from team opportunities (#559, M12.5.3).

Interesting question (issue #559): does opportunity-based allocation improve
rebound, assist and turnover forecasts at the *same* minutes and pace as the
neutral player baseline (#557)? Retrospective development evidence under
``docs/research/m12-contract.md``; retrospective proxy clocks throughout.

Frozen design (fixed here before any scored run, no fitted coefficients):

* **Minutes, pace and makes never move across arms.** Slates are the #557
  dated historical-proxy team-games at #39 expected minutes (unconditional
  surface, ``historical_proxy_all`` sample) or #309 conditional minutes
  (conditional surface, ``conditional_on_playing`` sample) and each row's
  #557 projected pace. Per-player projected field-goal makes are the #558
  ``neutral_shares_alloc`` makes on the same minute basis (the exact #558
  pure ``allocate_slate`` core), used only to define teammate makes for
  assists. Arms differ only in the level/shot-share step and, for the
  labelled role variant, in who is eligible to receive assist/turnover
  shares. The scorer refuses mixed eligibility bases, duplicate keys and
  cross-basis rows, exactly as #557/#558 do.
* **Team opportunity budgets (pregame only).** Attempt/make budgets are the
  #558 adapter budgets (``team_budget`` over the exact #556 count core:
  prior-season team shooting, trailing-ten box event proxies, evaluated at
  the row's #557 pace). From that core and the same strictly-earlier
  trailing aggregates: offensive rebound opportunities are the projected
  missed FG plus missed FT proxy, defensive opportunities are the same
  proxy for the opponent slate; the offensive-rebound total adds a trailing
  team-rebound rate (pinned team-log ``team_oreb`` per trailing proxy
  opportunity) to the core continuation, and the defensive total is the
  opponent proxy minus the opponent's offensive total. The turnover total
  is the trailing team-log total-TOV rate per estimated possession times
  pace (the #555 ``tov_rate x possessions`` form on box aggregates; the
  #555 pilot play-by-play forecasts are not available at #557 slates).
  No realised same-game opportunity ever enters a budget or a rate;
  realised totals appear only in scorer-side budget diagnostics.
* **Arms.** ``neutral_baseline`` is the #557 ``recent_per_minute`` arm for
  rebounds/assists and the identical last-ten per-minute construction for
  the oreb/dreb split and turnovers (#557 exposes no turnover arm).
  ``budget_scaled_neutral`` rescales those neutral counts per statistic to
  the opportunity arm's player sums (assists then capped at teammate makes,
  no redistribution): its contrast against the baseline isolates the
  opportunity/level step. ``opportunity_alloc`` is the candidate: rebounds
  from shrunk per-opportunity rates (player OREB/DREB per opportunity faced
  in the last ten strictly earlier appearances, opportunities faced proxied
  by team proxy opportunities times minutes/48, shrunk 50 pseudo-opportunities
  toward the expanding league rate, league fallback flagged) times projected
  opportunities faced; turnovers from shrunk per-possession rates
  (50 pseudo-possessions) times projected player possessions
  (minutes/48 x pace); assists from shrunk assists per teammate make faced
  (50 pseudo-opportunities) times projected teammate makes faced, capped at
  projected teammate makes, with the allocable level set by the trailing
  team assisted share of FG makes shrunk toward the league share. Raw
  predictions exceeding a total budget are scaled down proportionally
  (flagged); shortfalls are absorbed by an explicit team/dead-ball
  rebound category, a team-violations turnover category and an
  unallocated-assisted-makes residual, so player sums plus the category
  reconcile to the budget exactly. ``role_change_alloc`` is a separate
  labelled variant: when the slate's primary creator (highest recent
  ast+tov per minute; scenario definition as in #558, eligible = proxy
  play probability >= 0.5 with positive basis minutes) is scenario-absent,
  assist and turnover player totals are redistributed over the remaining
  projected participants proportionally to their opportunity raw weights
  (assists with teammate-make caps water-filled), at the same player
  totals as ``opportunity_alloc`` except where caps bind; rebounds are
  unchanged and the creator receives exactly zero assists/turnovers.
  Where no creator is scenario-absent the role arm equals the opportunity
  arm exactly.
* **Decomposition.** Opportunity-scaling step = ``budget_scaled_neutral``
  minus ``neutral_baseline``; share step = ``opportunity_alloc`` minus
  ``budget_scaled_neutral``; role step = ``role_change_alloc`` minus
  ``opportunity_alloc``; all on identical matched rows.
* **Invariants (enforced, fail closed).** Per allocation arm: player
  oreb/dreb sums plus the team categories equal the oreb/dreb totals,
  player turnover sum plus the team category equals the turnover total,
  and player assists plus the residual equal the assisted-makes allocable
  budget (tolerance ``RECON_TOL``); rebounds = oreb + dreb; assists never
  exceed projected teammate makes (or total makes); rebounds never exceed
  total projected opportunities; counts are nonnegative and finite;
  zero-minute players are exactly zero on every allocation arm.

CLI (refuses existing outputs and any output inside the repository working
tree — repo roots detected by marker walk from cwd, module location and
the output's own ancestors, regardless of cwd; writes only to
caller-chosen paths outside the repository)::

    python -m bil.models.m12_rebound_assist --data-root "$ROOT/data" \
        --output /tmp/m12-559/evidence.json \
        --forecasts-csv /tmp/m12-559/rebound-assist.csv.gz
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
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Literal, cast

import numpy as np

from bil.models.m12_player_lines import (
    BASIS_HISTORICAL_PROXY,
    BASIS_VERIFIED_ROSTER,
    BOOTSTRAP_SEED,
    POISSON_ASSUMPTION,
    POISSON_FLOOR,
    POSSESSION_SEASONS,
    ForecastRow,
    _load_pinned_possessions_and_pace,
    build_forecasts,
    monday_week,
    poisson_log_score,
)
from bil.models.m12_player_lines import (
    STATS as LINES_STATS,
)
from bil.models.m12_shot_allocation import (
    FT_POSSESSION_WEIGHT,
    BoxAgg,
    recent_attempt_profile,
    team_budget,
)
from bil.models.m12_shot_allocation import (
    HistoryCount as ShotHistoryCount,
)
from bil.models.m12_shot_allocation import (
    SlateInput as ShotSlateInput,
)
from bil.models.m12_shot_allocation import (
    SlatePlayerInput as ShotSlatePlayerInput,
)
from bil.models.m12_shot_allocation import (
    allocate_slate as shot_allocate_slate,
)

VERSION = "m12-rebound-assist-issue-559-v1"
EVIDENCE_LABEL = "retrospective_proxy_development"

ARMS = (
    "neutral_baseline",
    "budget_scaled_neutral",
    "opportunity_alloc",
    "role_change_alloc",
)
ALLOCATION_ARMS = ("budget_scaled_neutral", "opportunity_alloc", "role_change_alloc")
STAT_NAMES = ("oreb", "dreb", "rebounds", "assists", "turnovers")
StatName = Literal["oreb", "dreb", "rebounds", "assists", "turnovers"]
SAMPLES = ("conditional_on_playing", "historical_proxy_all", "eligible_roster")
SampleName = Literal["conditional_on_playing", "historical_proxy_all", "eligible_roster"]

SETS: tuple[tuple[str, tuple[int, ...]], ...] = (
    ("development_2021_22", (2021,)),
    ("development_2022_23", (2022,)),
    ("gold_2023_24", (2023,)),
    ("gold_2024_25", (2024,)),
    ("gold_pooled", (2023, 2024)),
    ("silver_2025_26", (2025,)),
)
BOOTSTRAP_DRAWS = 10_000
RECENT_GAMES = 10
REB_SHRINK_K = 50.0  # frozen pseudo-opportunities faced toward the league rate
TOV_SHRINK_K = 50.0  # frozen pseudo-possessions toward the league rate
AST_SHRINK_K = 50.0  # frozen pseudo teammate-make opportunities toward league
ASSISTED_SHARE_SHRINK_K = 100.0  # frozen pseudo team FG makes toward league share
LEAGUE_ASSISTED_PRIOR = 0.55  # frozen fallback only before any league FG makes exist
PROJECTED_PARTICIPANT_P_MIN = 0.5  # as in #558: >=5 of last 10 team games
STARTER_PROXY_COUNT = 5
RECON_TOL = 1e-6
PACE_REFERENCE = 100.0
TAIL_THRESHOLDS: dict[str, int] = {
    "oreb": 5,
    "dreb": 10,
    "rebounds": 15,
    "assists": 8,
    "turnovers": 5,
}

_BASIS_CONDITIONAL = "conditional"
_BASIS_UNCONDITIONAL = "unconditional"


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def _clip01(value: float) -> float:
    return min(1.0, max(0.0, value))


# --- pure recent-profile helpers ----------------------------------------------


@dataclass(frozen=True)
class RebAstHistory:
    """One prior appearance with rebound/assist/turnover counts and exposures.

    ``team_oreb_opp``/``team_dreb_opp``/``team_fgm`` are whole-game team
    totals for that appearance (proxy opportunities as defined in the module
    docstring); the profile converts them to opportunities *faced* with the
    appearance's minutes share. Count fields are ``None`` when unknown.
    """

    game_date: date
    player_id: int
    team_id: str
    minutes: float
    possessions: float | None
    oreb: float | None
    dreb: float | None
    ast: float | None
    tov: float | None
    fgm: float | None
    team_oreb_opp: float | None
    team_dreb_opp: float | None
    team_fgm: float | None


@dataclass(frozen=True)
class RebAstProfile:
    """Shrunk per-opportunity rates from the recent strictly-earlier window."""

    oreb_rate: float  # credited OREB per offensive opportunity faced
    dreb_rate: float  # credited DREB per defensive opportunity faced
    tov_rate: float  # TOV per player possession
    ast_rate: float  # assists per teammate make faced
    league_fallback: tuple[bool, bool, bool, bool]  # oreb, dreb, tov, ast
    minutes_exposure: float


def recent_reb_ast_profile(
    history: Sequence[RebAstHistory],
    origin: date,
    *,
    league_rates: Sequence[float],
    games: int = RECENT_GAMES,
) -> RebAstProfile:
    """Last ``games`` positive-minute appearances strictly before ``origin``.

    Rates are counts over opportunities faced (team whole-game proxy
    opportunities times minutes/48; pinned player possessions for turnovers;
    teammate makes times minutes/48 for assists), shrunk toward the supplied
    expanding league rates with the frozen pseudo-counts above and clipped
    to [0, 1]. A channel with no usable exposure falls back to the league
    rate and is flagged. Future and same-date appearances never enter, so
    appending future history cannot change the profile at ``origin``
    (tested).
    """
    if len(league_rates) != 4:
        raise ValueError("league_rates must have four values (oreb, dreb, tov, ast)")
    if any(not math.isfinite(v) or v < 0 for v in league_rates):
        raise ValueError("league rates must be finite and nonnegative")
    eligible = sorted(
        (r for r in history if r.game_date < origin and r.minutes > 0),
        key=lambda r: (r.game_date, r.player_id),
    )
    window = eligible[-games:] if games > 0 else []
    counts = [0.0, 0.0, 0.0, 0.0]
    exposures = [0.0, 0.0, 0.0, 0.0]
    shrink = (REB_SHRINK_K, REB_SHRINK_K, TOV_SHRINK_K, AST_SHRINK_K)
    for row in window:
        share = row.minutes / 48.0
        if row.oreb is not None and row.team_oreb_opp is not None:
            counts[0] += row.oreb
            exposures[0] += row.team_oreb_opp * share
        if row.dreb is not None and row.team_dreb_opp is not None:
            counts[1] += row.dreb
            exposures[1] += row.team_dreb_opp * share
        if row.tov is not None and row.possessions is not None:
            counts[2] += row.tov
            exposures[2] += row.possessions
        if row.ast is not None and row.team_fgm is not None and row.fgm is not None:
            counts[3] += row.ast
            exposures[3] += max(0.0, row.team_fgm - row.fgm) * share
    rates: list[float] = []
    fallback: list[bool] = []
    for j in range(4):
        if exposures[j] > 0:
            rates.append(
                _clip01(
                    (counts[j] + shrink[j] * float(league_rates[j])) / (exposures[j] + shrink[j])
                )
            )
            fallback.append(False)
        else:
            rates.append(_clip01(float(league_rates[j])))
            fallback.append(True)
    return RebAstProfile(
        oreb_rate=rates[0],
        dreb_rate=rates[1],
        tov_rate=rates[2],
        ast_rate=rates[3],
        league_fallback=cast("tuple[bool, bool, bool, bool]", tuple(fallback)),
        minutes_exposure=sum(r.minutes for r in window),
    )


def _positive_window_from_prior(
    prior: Sequence[RebAstHistory], games: int = RECENT_GAMES
) -> tuple[RebAstHistory, ...]:
    """Last ``games`` positive-minute appearances in a strictly-earlier list.

    Matches #557's ``recent_window`` exactly: filter to positive minutes
    first, then take the last ``games`` (not window-then-filter).
    """
    eligible = [r for r in prior if r.minutes > 0]
    return tuple(eligible[-games:]) if games > 0 else ()


def assisted_share_from_sums(
    team_ast: float,
    team_fgm: float,
    league_share: float,
    *,
    shrink_k: float = ASSISTED_SHARE_SHRINK_K,
) -> tuple[float, bool]:
    """Trailing team assisted share shrunk toward the league share.

    Returns ``(share, league_fallback)``; with no trailing makes the league
    share itself is returned and flagged.
    """
    if not math.isfinite(league_share) or not 0.0 <= league_share <= 1.0:
        raise ValueError("league assisted share must lie in [0, 1]")
    if team_fgm < 0 or team_ast < 0 or not math.isfinite(team_fgm + team_ast):
        raise ValueError("team assisted-share sums must be finite and nonnegative")
    if team_fgm <= 0:
        return float(league_share), True
    share = _clip01((team_ast + shrink_k * league_share) / (team_fgm + shrink_k))
    return share, False


# --- pure slate allocation ------------------------------------------------------


@dataclass(frozen=True)
class TeamOpportunityBudgets:
    """Projected team opportunity totals for one slate (pregame only)."""

    oreb_opp: float  # projected offensive rebound opportunities (own misses proxy)
    dreb_opp: float  # projected defensive rebound opportunities (opp misses proxy)
    oreb_total: float  # expected offensive rebounds secured (credited + team)
    dreb_total: float  # expected defensive rebounds secured (credited + team)
    tov_total: float  # expected team turnovers (credited + team violations)
    fgm_total: float  # projected team field-goal makes
    assisted_share: float  # trailing team assisted share of FG makes, in [0, 1]

    def __post_init__(self) -> None:
        for name in ("oreb_opp", "dreb_opp", "oreb_total", "dreb_total", "tov_total", "fgm_total"):
            value = getattr(self, name)
            if not math.isfinite(value) or value < 0:
                raise ValueError(f"{name} must be finite and nonnegative")
        if (
            self.oreb_total > self.oreb_opp + RECON_TOL
            or self.dreb_total > self.dreb_opp + RECON_TOL
        ):
            raise ValueError("rebound totals cannot exceed rebound opportunities")
        if not 0.0 <= self.assisted_share <= 1.0:
            raise ValueError("assisted_share must lie in [0, 1]")

    @property
    def assist_allocable(self) -> float:
        return self.fgm_total * self.assisted_share


@dataclass(frozen=True)
class SlatePlayerInput:
    """One pool player on one minute basis (identical minutes across arms)."""

    player_id: int
    minutes: float
    p_play_proxy: float | None
    neutral_counts: tuple[float, float, float, float, float]  # STAT_NAMES alignment
    oreb_rate: float
    dreb_rate: float
    tov_rate: float
    ast_rate: float
    makes_proj: float  # projected FG makes (#558 neutral_shares_alloc, same basis)
    handler_rate_per_min: float  # recent (ast+tov) per minute; creator definition
    fallback_flags: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not math.isfinite(self.minutes) or self.minutes < 0:
            raise ValueError("player minutes must be finite and nonnegative")
        if self.p_play_proxy is not None and (
            not math.isfinite(self.p_play_proxy) or not 0.0 <= self.p_play_proxy <= 1.0
        ):
            raise ValueError("p_play_proxy must lie in [0, 1] or be unknown")
        if len(self.neutral_counts) != 5 or any(
            not math.isfinite(v) or v < 0 for v in self.neutral_counts
        ):
            raise ValueError("neutral_counts must be five finite nonnegative values")
        for name in ("oreb_rate", "dreb_rate", "tov_rate", "ast_rate"):
            value = getattr(self, name)
            if not math.isfinite(value) or not 0.0 <= value <= 1.0:
                raise ValueError(f"{name} must lie in [0, 1]")
        if not math.isfinite(self.makes_proj) or self.makes_proj < 0:
            raise ValueError("makes_proj must be finite and nonnegative")
        if not math.isfinite(self.handler_rate_per_min) or self.handler_rate_per_min < 0:
            raise ValueError("handler_rate_per_min must be finite and nonnegative")


@dataclass(frozen=True)
class SlateInput:
    game_id: str
    team_id: str
    opp_team_id: str
    season_start_year: int
    game_date: date
    origin_iso: str
    basis: str  # "conditional" or "unconditional"
    pace48: float
    budgets: TeamOpportunityBudgets
    players: tuple[SlatePlayerInput, ...]
    eligibility_basis: str = BASIS_HISTORICAL_PROXY

    def __post_init__(self) -> None:
        if self.basis not in (_BASIS_CONDITIONAL, _BASIS_UNCONDITIONAL):
            raise ValueError(f"unknown minute basis {self.basis!r}")
        if not math.isfinite(self.pace48) or self.pace48 <= 0:
            raise ValueError("slate pace must be positive and finite")
        ids = [p.player_id for p in self.players]
        if len(ids) != len(set(ids)):
            raise ValueError("duplicate player in slate")
        if self.eligibility_basis not in (BASIS_HISTORICAL_PROXY, BASIS_VERIFIED_ROSTER):
            raise ValueError(f"unknown eligibility basis {self.eligibility_basis!r}")


@dataclass(frozen=True)
class TeamCategories:
    """Explicit non-player categories per arm (``None`` = not applicable)."""

    oreb_team: float | None
    dreb_team: float | None
    tov_team: float | None
    assist_residual: float | None


@dataclass(frozen=True)
class AllocatedPlayer:
    player_id: int
    counts_by_arm: dict[str, tuple[float, float, float, float, float]]
    eligible: bool
    scenario_absent: bool


@dataclass(frozen=True)
class SlateAllocation:
    slate: SlateInput
    rows: tuple[AllocatedPlayer, ...]
    team_by_arm: dict[str, TeamCategories]
    flags: tuple[str, ...]
    creator_id: int | None
    creator_scenario_absent: bool


def _reconcile_raw(raws: Sequence[float], budget: float) -> tuple[list[float], float, bool]:
    """Scale raw predictions down to ``budget`` only when they exceed it.

    Returns ``(allocations, team_category, scaled_down)`` with
    ``sum(allocations) + team_category == budget`` exactly (to floatassy).
    """
    total = sum(raws)
    if total <= budget + RECON_TOL:
        team = max(0.0, budget - total)
        return [max(0.0, v) for v in raws], team, False
    factor = budget / total if total > 0 else 0.0
    return [v * factor for v in raws], 0.0, True


TEAM_CATEGORY_NAMES = ("oreb_team", "dreb_team", "tov_team", "assist_residual")


def _clip_team_category(value: float, flag_sink: list[str], label: str) -> float:
    """Clip a tiny negative team category to zero (flagged); fail closed beyond tol."""
    if value >= 0:
        return value
    _require(
        value >= -RECON_TOL,
        f"team category {label} is materially negative: {value}",
    )
    flag_sink.append(f"team_category:{label}_tiny_negative_clipped")
    return 0.0


def _accumulate_team_categories(
    sums_by_basis: dict[str, dict[str, float]], basis: str, team: TeamCategories
) -> None:
    """Add one slate-basis's team categories to that basis's own accumulator."""
    bucket = sums_by_basis.setdefault(basis, dict.fromkeys(TEAM_CATEGORY_NAMES, 0.0))
    values = (team.oreb_team, team.dreb_team, team.tov_team, team.assist_residual)
    for name, value in zip(TEAM_CATEGORY_NAMES, values, strict=True):
        _require(value is not None, f"team category {name} missing for basis {basis}")
        bucket[name] += cast(float, value)


def _team_category_means(
    sums_by_basis: Mapping[str, Mapping[str, float]],
    counts_by_basis: Mapping[str, int],
) -> dict[str, dict[str, float]]:
    """Per-basis means: each surface divided by its own slate-basis count."""
    out: dict[str, dict[str, float]] = {}
    for basis, sums in sums_by_basis.items():
        n = counts_by_basis.get(basis, 0)
        out[basis] = {name: (sums.get(name, 0.0) / n if n else 0.0) for name in TEAM_CATEGORY_NAMES}
    return out


def _count_slate_basis_flags(counter: Counter[str], flags: Iterable[str]) -> None:
    """Count each distinct flag once per slate-basis (never per player row)."""
    for flag in set(flags):
        counter[flag] += 1


def _proportional(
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


def _capped_proportional(
    target: float,
    weights: Sequence[float],
    caps: Sequence[float],
    indices: Sequence[int],
) -> dict[int, float]:
    """Water-filled proportional allocation honouring per-player caps."""
    out = {i: 0.0 for i in indices}
    active = [i for i in indices if caps[i] > 0]
    remaining = float(target)
    while remaining > 1e-12 and active:
        total = sum(weights[i] for i in active)
        if total <= 0:
            break
        violators = [i for i in active if out[i] + remaining * weights[i] / total > caps[i] + 1e-12]
        if not violators:
            for i in active:
                out[i] += remaining * weights[i] / total
            remaining = 0.0
            break
        for i in violators:
            add = max(0.0, caps[i] - out[i])
            out[i] += add
            remaining -= add
            active.remove(i)
    return out


def allocate_slate(slate: SlateInput) -> SlateAllocation:
    """Allocate one slate's opportunity budgets under the frozen arm rules.

    Pure function of the slate: identical minutes/pace/makes inputs always
    yield identical allocations, and no other slate or future record can
    change it. Raises ``RuntimeError`` if any hard invariant is breached
    (fail closed).
    """
    players = slate.players
    budgets = slate.budgets
    flags: list[str] = []
    n = len(players)
    active = [p.minutes > 0 for p in players]
    eligible_idx = [
        i
        for i, p in enumerate(players)
        if p.minutes > 0
        and p.p_play_proxy is not None
        and p.p_play_proxy >= PROJECTED_PARTICIPANT_P_MIN
    ]
    # Primary creator: highest recent handler rate among positive-minute
    # players (the #558 scenario definition adapted to handlers).
    creator_id: int | None = None
    creator_idx: int | None = None
    positives = [i for i in range(n) if active[i]]
    if positives:
        creator_idx = max(
            positives, key=lambda i: (players[i].handler_rate_per_min, -players[i].player_id)
        )
        creator_id = players[creator_idx].player_id
    creator_absent = bool(
        eligible_idx and creator_idx is not None and creator_idx not in eligible_idx
    )
    if creator_absent:
        flags.append("role_change:primary_creator_scenario_absent")

    teammate_makes = [
        max(0.0, budgets.fgm_total - p.makes_proj) if active[i] else 0.0
        for i, p in enumerate(players)
    ]
    if any(p.makes_proj > budgets.fgm_total + RECON_TOL for p in players):
        flags.append("assists:player_makes_exceed_team_budget_teammate_makes_clipped_zero")

    possess = [p.minutes / 48.0 * slate.pace48 if active[i] else 0.0 for i, p in enumerate(players)]
    raw_oreb = [
        _clip01(p.oreb_rate) * budgets.oreb_opp * (p.minutes / 48.0) if active[i] else 0.0
        for i, p in enumerate(players)
    ]
    raw_dreb = [
        _clip01(p.dreb_rate) * budgets.dreb_opp * (p.minutes / 48.0) if active[i] else 0.0
        for i, p in enumerate(players)
    ]
    raw_tov = [
        _clip01(p.tov_rate) * possess[i] if active[i] else 0.0 for i, p in enumerate(players)
    ]
    raw_ast = [
        min(_clip01(p.ast_rate) * teammate_makes[i] * (p.minutes / 48.0), teammate_makes[i])
        if active[i]
        else 0.0
        for i, p in enumerate(players)
    ]

    alloc_oreb, team_oreb, scaled_oreb = _reconcile_raw(raw_oreb, budgets.oreb_total)
    alloc_dreb, team_dreb, scaled_dreb = _reconcile_raw(raw_dreb, budgets.dreb_total)
    alloc_tov, team_tov, scaled_tov = _reconcile_raw(raw_tov, budgets.tov_total)
    alloc_ast, assist_residual, scaled_ast = _reconcile_raw(raw_ast, budgets.assist_allocable)
    for label, scaled in (
        ("oreb", scaled_oreb),
        ("dreb", scaled_dreb),
        ("tov", scaled_tov),
        ("assists", scaled_ast),
    ):
        if scaled:
            flags.append(f"opportunity_alloc:{label}_raw_over_budget_scaled")
    if budgets.assist_allocable > 0 and sum(raw_ast) <= 0:
        flags.append("assists:no_eligible_assister_zero")

    def counts_tuple(
        i: int, oreb: float, dreb: float, ast: float, tov: float
    ) -> tuple[float, float, float, float, float]:
        return (oreb, dreb, oreb + dreb, ast, tov)

    # budget_scaled_neutral: neutral shares rescaled to the opportunity sums.
    scaled_counts: list[tuple[float, float, float, float, float]] = []
    targets = (sum(alloc_oreb), sum(alloc_dreb), sum(alloc_ast), sum(alloc_tov))
    neutral_sub = (
        [p.neutral_counts[0] if active[i] else 0.0 for i, p in enumerate(players)],
        [p.neutral_counts[1] if active[i] else 0.0 for i, p in enumerate(players)],
        [p.neutral_counts[3] if active[i] else 0.0 for i, p in enumerate(players)],
        [p.neutral_counts[4] if active[i] else 0.0 for i, p in enumerate(players)],
    )
    scaled_sub: list[list[float]] = []
    for j, (weights_raw, target) in enumerate(zip(neutral_sub, targets, strict=True)):
        weights = list(weights_raw)
        if target > 0 and sum(weights) <= 0:
            weights = [p.minutes if active[i] else 0.0 for i, p in enumerate(players)]
            flags.append(f"budget_scaled_neutral:fallback_minutes_weights_stat_{j}")
        if target > 0 and sum(weights) <= 0:
            weights = [1.0 if active[i] else 0.0 for i in range(n)]
            flags.append(f"budget_scaled_neutral:fallback_equal_weights_stat_{j}")
        share = _proportional(target, weights, positives)
        scaled_sub.append([share.get(i, 0.0) for i in range(n)])
    scaled_ast_list = [min(scaled_sub[2][i], teammate_makes[i]) for i in range(n)]
    scaled_residual = max(0.0, budgets.assist_allocable - sum(scaled_ast_list))
    for i in range(n):
        scaled_counts.append(
            counts_tuple(
                i, scaled_sub[0][i], scaled_sub[1][i], scaled_ast_list[i], scaled_sub[3][i]
            )
        )

    # role_change_alloc: creator-absence redistribution at opportunity totals.
    role_oreb = list(alloc_oreb)
    role_dreb = list(alloc_dreb)
    role_ast = list(alloc_ast)
    role_tov = list(alloc_tov)
    role_residual = assist_residual
    if creator_absent:
        role_target_ast = sum(alloc_ast)
        role_target_tov = sum(alloc_tov)
        ast_weights = list(raw_ast)
        if sum(ast_weights[i] for i in eligible_idx) <= 0 and role_target_ast > 0:
            ast_weights = [players[i].minutes if i in eligible_idx else 0.0 for i in range(n)]
            flags.append("role_change:assists_fallback_minutes_weights")
        role_ast_map = _capped_proportional(
            role_target_ast, ast_weights, teammate_makes, eligible_idx
        )
        role_ast = [role_ast_map.get(i, 0.0) for i in range(n)]
        role_residual = max(0.0, budgets.assist_allocable - sum(role_ast))
        tov_weights = list(raw_tov)
        if sum(tov_weights[i] for i in eligible_idx) <= 0 and role_target_tov > 0:
            tov_weights = [players[i].minutes if i in eligible_idx else 0.0 for i in range(n)]
            flags.append("role_change:tov_fallback_minutes_weights")
        role_tov_map = _proportional(role_target_tov, tov_weights, eligible_idx)
        role_tov = [role_tov_map.get(i, 0.0) for i in range(n)]

    opp_counts = [
        counts_tuple(i, alloc_oreb[i], alloc_dreb[i], alloc_ast[i], alloc_tov[i]) for i in range(n)
    ]
    role_counts = [
        counts_tuple(i, role_oreb[i], role_dreb[i], role_ast[i], role_tov[i]) for i in range(n)
    ]
    team_by_arm: dict[str, TeamCategories] = {
        "neutral_baseline": TeamCategories(None, None, None, None),
        "budget_scaled_neutral": TeamCategories(
            _clip_team_category(
                budgets.oreb_total - sum(scaled_sub[0]), flags, "budget_scaled_oreb_team"
            ),
            _clip_team_category(
                budgets.dreb_total - sum(scaled_sub[1]), flags, "budget_scaled_dreb_team"
            ),
            _clip_team_category(
                budgets.tov_total - sum(scaled_sub[3]), flags, "budget_scaled_tov_team"
            ),
            _clip_team_category(scaled_residual, flags, "budget_scaled_assist_residual"),
        ),
        "opportunity_alloc": TeamCategories(team_oreb, team_dreb, team_tov, assist_residual),
        "role_change_alloc": TeamCategories(team_oreb, team_dreb, team_tov, role_residual),
    }

    rows: list[AllocatedPlayer] = []
    eligible_set = set(eligible_idx)
    for i, p in enumerate(players):
        counts: dict[str, tuple[float, float, float, float, float]] = {
            "neutral_baseline": cast(
                "tuple[float, float, float, float, float]", tuple(p.neutral_counts)
            ),
            "budget_scaled_neutral": scaled_counts[i],
            "opportunity_alloc": opp_counts[i],
            "role_change_alloc": role_counts[i],
        }
        for arm in ALLOCATION_ARMS:
            values = counts[arm]
            for value in values:
                _require(
                    math.isfinite(value) and value >= 0,
                    f"{arm}: negative/nonfinite count for player {p.player_id}",
                )
            _require(
                abs(values[2] - (values[0] + values[1])) <= 1e-9,
                f"{arm}: rebounds identity violated for player {p.player_id}",
            )
            _require(
                values[3] <= teammate_makes[i] + 1e-9,
                f"{arm}: assists exceed teammate makes for player {p.player_id}",
            )
            _require(
                values[3] <= budgets.fgm_total + 1e-9,
                f"{arm}: assists exceed total makes for player {p.player_id}",
            )
            _require(
                values[2] <= budgets.oreb_opp + budgets.dreb_opp + RECON_TOL,
                f"{arm}: rebounds exceed opportunities for player {p.player_id}",
            )
            if not active[i]:
                _require(
                    all(v == 0.0 for v in values),
                    f"{arm}: zero-minute player {p.player_id} received production",
                )
            if arm == "role_change_alloc" and creator_absent and i not in eligible_set:
                _require(
                    values[3] == 0.0 and values[4] == 0.0,
                    f"role_change_alloc: ineligible player {p.player_id} received ast/tov",
                )
        rows.append(
            AllocatedPlayer(
                player_id=p.player_id,
                counts_by_arm=counts,
                eligible=i in eligible_set,
                scenario_absent=bool(eligible_idx) and i not in eligible_set and p.minutes > 0,
            )
        )

    # Exact reconciliation per allocation arm (team categories absorb residuals).
    reconciliations = (
        (
            "budget_scaled_neutral",
            0,
            team_by_arm["budget_scaled_neutral"].oreb_team,
            budgets.oreb_total,
        ),
        (
            "budget_scaled_neutral",
            1,
            team_by_arm["budget_scaled_neutral"].dreb_team,
            budgets.dreb_total,
        ),
        (
            "budget_scaled_neutral",
            4,
            team_by_arm["budget_scaled_neutral"].tov_team,
            budgets.tov_total,
        ),
        (
            "budget_scaled_neutral",
            3,
            team_by_arm["budget_scaled_neutral"].assist_residual,
            budgets.assist_allocable,
        ),
        ("opportunity_alloc", 0, team_oreb, budgets.oreb_total),
        ("opportunity_alloc", 1, team_dreb, budgets.dreb_total),
        ("opportunity_alloc", 4, team_tov, budgets.tov_total),
        ("opportunity_alloc", 3, assist_residual, budgets.assist_allocable),
        ("role_change_alloc", 0, team_oreb, budgets.oreb_total),
        ("role_change_alloc", 1, team_dreb, budgets.dreb_total),
        ("role_change_alloc", 4, team_tov, budgets.tov_total),
        ("role_change_alloc", 3, role_residual, budgets.assist_allocable),
    )
    for arm, j, team_value, budget in reconciliations:
        _require(team_value is not None, f"{arm}: missing team category")
        total = sum(r.counts_by_arm[arm][j] for r in rows) + cast(float, team_value)
        _require(
            abs(total - budget) <= RECON_TOL,
            f"{arm}: reconciliation failed stat {STAT_NAMES[j]}: {total} vs {budget}",
        )
    # Neutral baseline rebounds identity is the caller's supplied contract;
    # the allocation arms above are what the gates enforce.
    return SlateAllocation(
        slate=slate,
        rows=tuple(rows),
        team_by_arm=team_by_arm,
        flags=tuple(dict.fromkeys(flags)),
        creator_id=creator_id,
        creator_scenario_absent=creator_absent,
    )


# --- scorer-facing rows (samples never silently mixed, as in #557/#558) --------


@dataclass(frozen=True)
class ReboundAssistRow:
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
    budgets: TeamOpportunityBudgets
    makes_proj: float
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
    absent_creator_slate: bool = False
    is_absent_creator: bool = False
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
        for arm, values in self.counts_by_arm.items():
            if len(values) != len(STAT_NAMES):
                raise ValueError(f"counts_by_arm[{arm!r}] must align with STAT_NAMES")
        if self.eligibility_basis not in (BASIS_HISTORICAL_PROXY, BASIS_VERIFIED_ROSTER):
            raise ValueError(f"unknown eligibility basis {self.eligibility_basis!r}")

    @property
    def key(self) -> tuple[str, str, int, str, str]:
        return (self.game_id, self.team_id, self.player_id, self.origin_iso, self.basis)


def _check_sample_basis(rows: Sequence[ReboundAssistRow], sample: str) -> None:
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


def _check_duplicate_keys(rows: Sequence[ReboundAssistRow]) -> None:
    seen: set[tuple[str, str, int, str, str]] = set()
    for row in rows:
        if row.key in seen:
            raise ValueError(f"duplicate allocation key {row.key}")
        seen.add(row.key)


def _actual_for(row: ReboundAssistRow, sample: str, stat_index: int) -> float | None:
    """Scored actual for one row/statistic, mirroring #557's sample contract."""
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


def _exclusion_kind(row: ReboundAssistRow, sample: str) -> str:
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
    rows: Sequence[ReboundAssistRow], *, sample: SampleName, arms: Sequence[str] = ARMS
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
    """Monday-week resampling interval, identical algorithm to #557/#558."""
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
    rows: Sequence[ReboundAssistRow],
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


# --- slices and tail calibration --------------------------------------------------

SLICE_DIMS: tuple[str, ...] = (
    "minutes_band",
    "role_proxy",
    "absent_creator_slate",
    "trade_first_game",
    "scenario_absent_player",
)


def _minutes_band(minutes: float) -> str:
    if minutes >= 25.0:
        return "regular_ge25"
    if minutes >= 10.0:
        return "rotation_10_to_25"
    return "bench_lt10"


def _slice_buckets(row: ReboundAssistRow) -> dict[str, str]:
    return {
        "minutes_band": _minutes_band(row.minutes_basis),
        "role_proxy": "starter_proxy" if row.starter_proxy else "bench_proxy",
        "absent_creator_slate": (
            "absent_creator_in_scenario"
            if row.absent_creator_slate
            else "no_absent_creator_in_scenario"
        ),
        "trade_first_game": "trade_first_game" if row.trade_first_game else "not_trade_first_game",
        "scenario_absent_player": (
            "scenario_absent" if row.scenario_absent else "scenario_eligible"
        ),
    }


def slice_scores(rows: Sequence[ReboundAssistRow], *, sample: SampleName) -> dict[str, Any]:
    """Per-slice arm metrics (point scores; headline intervals stay in paired)."""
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


def _poisson_mean_quantile(mus: np.ndarray, q: float) -> float:
    """Mean per-row Poisson(q) quantile, vectorised over rows."""
    if mus.size == 0:
        return float("nan")
    mu = np.maximum(mus, POISSON_FLOOR)
    pmf = np.exp(-mu)
    cdf = pmf.copy()
    quantile = np.zeros(mu.shape, dtype=np.float64)
    found = cdf >= q
    k = 0
    while not bool(found.all()) and k < 500:
        k += 1
        pmf = pmf * mu / k
        cdf = cdf + pmf
        newly = (~found) & (cdf >= q)
        quantile[newly] = k
        found = found | newly
    return float(np.mean(quantile))


def _poisson_survival_ge(threshold: int, mus: np.ndarray) -> np.ndarray:
    """P(X >= threshold) per row by pmf recurrence (small thresholds)."""
    if threshold <= 0:
        return np.ones(mus.shape, dtype=np.float64)
    mu = np.maximum(mus, 0.0)
    pmf = np.exp(-mu)
    cdf = pmf.copy()
    for k in range(1, threshold):
        pmf = pmf * mu / k
        cdf = cdf + pmf
    return cast("np.ndarray[Any, Any]", np.clip(1.0 - cdf, 0.0, 1.0))


def tail_diagnostics(
    rows: Sequence[ReboundAssistRow], *, sample: SampleName, arms: Sequence[str] = ARMS
) -> dict[str, Any]:
    """Empirical zero/upper-tail behaviour vs the predicted Poisson law.

    Per arm/statistic: empirical quantiles of scored actuals, the mean of
    per-row Poisson 0.95 quantiles, the empirical zero fraction against the
    mean predicted P(0), and the empirical fraction at/above the frozen
    ``TAIL_THRESHOLDS`` value against the mean predicted Poisson survival.
    """
    _check_sample_basis(rows, sample)
    _check_duplicate_keys(rows)
    out: dict[str, Any] = {}
    for arm in arms:
        if arm not in ARMS:
            raise ValueError(f"unknown arm {arm!r}; expected one of {ARMS}")
        out[arm] = {}
        for j, stat in enumerate(STAT_NAMES):
            actuals: list[float] = []
            preds: list[float] = []
            for row in rows:
                actual = _actual_for(row, sample, j)
                if actual is None:
                    continue
                actuals.append(actual)
                preds.append(float(row.counts_by_arm[arm][j]))
            if not actuals:
                out[arm][stat] = {"n": 0, "threshold_ge": TAIL_THRESHOLDS[stat]}
                continue
            act = np.array(actuals, dtype=np.float64)
            pred = np.array(preds, dtype=np.float64)
            thr = TAIL_THRESHOLDS[stat]
            out[arm][stat] = {
                "n": int(act.size),
                "actual_mean": float(np.mean(act)),
                "pred_mean": float(np.mean(pred)),
                "actual_q50": float(np.percentile(act, 50)),
                "actual_q90": float(np.percentile(act, 90)),
                "actual_q95": float(np.percentile(act, 95)),
                "actual_q99": float(np.percentile(act, 99)),
                "actual_max": float(np.max(act)),
                "mean_poisson_q95": _poisson_mean_quantile(pred, 0.95),
                "frac_zero_actual": float(np.mean(act == 0)),
                "pred_p_zero_mean": float(np.mean(np.exp(-np.maximum(pred, 0.0)))),
                "threshold_ge": thr,
                "frac_ge_threshold_actual": float(np.mean(act >= thr)),
                "frac_ge_threshold_poisson_pred": float(np.mean(_poisson_survival_ge(thr, pred))),
            }
    return out


def _rows_for_seasons(
    rows: Sequence[ReboundAssistRow], seasons: Sequence[int]
) -> list[ReboundAssistRow]:
    allowed = set(seasons)
    return [r for r in rows if r.season_start_year in allowed]


# Pairwise contrasts isolating each step, on identical matched rows.
CONTRASTS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("budget_scaled_neutral", "neutral_baseline", tuple(STAT_NAMES)),
    ("opportunity_alloc", "budget_scaled_neutral", tuple(STAT_NAMES)),
    ("role_change_alloc", "opportunity_alloc", tuple(STAT_NAMES)),
    ("opportunity_alloc", "neutral_baseline", tuple(STAT_NAMES)),
)


def score_sets(
    conditional_rows: Sequence[ReboundAssistRow],
    unconditional_rows: Sequence[ReboundAssistRow],
    *,
    draws: int = BOOTSTRAP_DRAWS,
) -> dict[str, Any]:
    """Per-set headline (proxy) scores/paired deltas and conditional scores."""
    results: dict[str, Any] = {}
    for set_name, seasons in SETS:
        proxy_rows = _rows_for_seasons(unconditional_rows, seasons)
        cond_rows = _rows_for_seasons(conditional_rows, seasons)
        entry: dict[str, Any] = {
            "seasons": list(seasons),
            "forecast_rows_proxy": len(proxy_rows),
            "forecast_rows_conditional": len(cond_rows),
            "historical_proxy_all": {
                "arms": score_rows(proxy_rows, sample="historical_proxy_all"),
                "paired": {
                    f"{cand}_minus_{ctrl}": {
                        stat: paired_delta(
                            proxy_rows,
                            sample="historical_proxy_all",
                            candidate=cand,
                            control=ctrl,
                            stat=cast(StatName, stat),
                            draws=draws,
                        )
                        for stat in stats
                    }
                    for cand, ctrl, stats in CONTRASTS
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
            entry["historical_proxy_all"]["tail"] = tail_diagnostics(
                proxy_rows, sample="historical_proxy_all"
            )
            entry["conditional_on_playing"]["slices"] = slice_scores(
                cond_rows, sample="conditional_on_playing"
            )
        results[set_name] = entry
    return results


# --- pinned historical loading and the dated allocation sweep --------------------


@dataclass(frozen=True)
class BuildResult:
    conditional_rows: tuple[ReboundAssistRow, ...]
    unconditional_rows: tuple[ReboundAssistRow, ...]
    coverage: dict[str, Any]
    digests: dict[str, Any]
    budget_diagnostics: dict[str, Any]


def _f(value: Any) -> float | None:
    return None if value is None else float(value)


def _appearance_shot_counts(
    app: Any,
) -> tuple[
    tuple[float | None, float | None, float | None], tuple[float | None, float | None, float | None]
]:
    fga, fg3a, fgm, fg3m = _f(app.fga), _f(app.fg3a), _f(app.fgm), _f(app.fg3m)
    two_pa = None if fga is None or fg3a is None else fga - fg3a
    two_pm = None if fgm is None or fg3m is None else fgm - fg3m
    return (two_pa, fg3a, _f(app.fta)), (two_pm, fg3m, _f(app.ftm))


def _box_agg_from(app: Any, agg: BoxAgg) -> BoxAgg:
    def _add(current: float, value: Any) -> float:
        return current if value is None else current + float(value)

    return BoxAgg(
        fga=_add(agg.fga, app.fga),
        fgm=_add(agg.fgm, app.fgm),
        fg3a=_add(agg.fg3a, app.fg3a),
        fg3m=_add(agg.fg3m, app.fg3m),
        fta=_add(agg.fta, app.fta),
        ftm=_add(agg.ftm, app.ftm),
        tov=_add(agg.tov, app.tov),
        oreb=_add(agg.oreb, app.oreb),
    )


def _proxy_opp(agg: BoxAgg) -> float:
    """Box rebound-opportunity proxy: missed FG + missed FT (as in #558)."""
    return max(0.0, agg.fga - agg.fgm) + max(0.0, agg.fta - agg.ftm)


def _load_team_reb_tov_maps(
    data_root: Path,
) -> dict[tuple[str, str], tuple[float, float]]:
    """(team_oreb, total team tov) per (game, team) from pinned team logs.

    The BOX_PINS files are hash-verified by the #557 possessions loader call
    that precedes this read in ``build_allocations`` (same run, same pins);
    digests are recorded in the evidence through #557's digests.
    """
    import duckdb

    from bil.data.pilot_inputs import nba_game_id
    from bil.models.lebron.luck import BOX_PINS

    out: dict[tuple[str, str], tuple[float, float]] = {}
    with duckdb.connect() as db:
        db.execute("SET threads=2")
        for season in POSSESSION_SEASONS:
            snapshot, _player_sha, _team_sha = BOX_PINS[season]
            label = f"{season}-{(season + 1) % 100:02d}"
            team_path = data_root / "raw" / label / snapshot / "team_game_logs.parquet"
            for game_id, team_id, team_oreb, tov in db.execute(
                "SELECT game_id, team_id, team_oreb, tov FROM read_parquet(?) "
                "WHERE team_oreb IS NOT NULL AND tov IS NOT NULL",
                [str(team_path)],
            ).fetchall():
                out[(nba_game_id(str(game_id)), str(team_id))] = (float(team_oreb), float(tov))
    return out


@dataclass
class _PlayerProvision:
    row557: ForecastRow
    profile: RebAstProfile
    neutral_cond: tuple[float, float, float, float, float]
    neutral_uncond: tuple[float, float, float, float, float]
    makes_cond: float
    makes_uncond: float
    handler_rate: float
    actuals: tuple[float | None, float | None, float | None, float | None, float | None]
    trade_first: bool
    starter_proxy: bool
    flags: tuple[str, ...]


@dataclass
class _SlateProvision:
    game_id: str
    team_id: str
    opp_team_id: str
    season: int
    day: date
    pace48: float
    oreb_opp: float
    oreb_total: float
    tov_total: float
    fgm_total: float
    assisted_share: float
    budget_flags: tuple[str, ...]
    players: dict[int, _PlayerProvision]


def build_allocations(data_root: Path) -> BuildResult:
    """Dated rebound/assist/turnover allocations on the exact #557 rows.

    Appearances come through the same #309 loader #557/#558 use
    (``_load_all_logs_and_games``); rebounds/assists actuals are cross-checked
    against the #557 rows (fail closed on any mismatch). Team budgets are the
    #558 adapter budgets; per-player makes are the #558 ``neutral_shares_alloc``
    makes from its pure allocation core on the identical minute bases. No
    realised participation or same-game opportunity defines any slate,
    budget or rate.
    """
    from bil.models.darko.validation import _load_all_logs_and_games
    from bil.models.expected_impact_outer import ADDENDUM, parse_config

    built557 = build_forecasts(data_root)
    rows557 = built557.forecasts
    raw = data_root / "raw"
    logs, _games = _load_all_logs_and_games(raw, parse_config(ADDENDUM.read_text()))
    possessions, _pace_by_season, _box_digests = _load_pinned_possessions_and_pace(data_root)
    team_reb_tov = _load_team_reb_tov_maps(data_root)

    appearances: list[Any] = []
    for season in sorted(logs):
        appearances.extend(logs[season])
    appearances.sort(key=lambda a: (a.game_date, a.game_id, str(a.player_id)))

    appearance_by_key: dict[tuple[str, str, int], Any] = {}
    history559: dict[int, list[RebAstHistory]] = defaultdict(list)
    history558: dict[int, list[ShotHistoryCount]] = defaultdict(list)
    prior_season_team_agg: dict[tuple[int, str], BoxAgg] = defaultdict(BoxAgg)
    prior_season_league_agg: dict[int, BoxAgg] = defaultdict(BoxAgg)
    team_game_totals: dict[tuple[str, str], BoxAgg] = defaultdict(BoxAgg)
    team_game_ast: dict[tuple[str, str], float] = defaultdict(float)
    team_game_dates_by_key: dict[tuple[str, str], date] = {}
    for app in appearances:
        if app.season_type != "regular":
            continue
        try:
            pid = int(app.player_id)
        except (TypeError, ValueError):
            continue
        key = (app.game_id, app.team_id, pid)
        if key in appearance_by_key:
            raise ValueError(f"duplicate appearance key {key} (fail closed)")
        appearance_by_key[key] = app
        season_year = app.game_date.year if app.game_date.month >= 7 else app.game_date.year - 1
        team_key = (app.game_id, app.team_id)
        team_game_totals[team_key] = _box_agg_from(app, team_game_totals[team_key])
        team_game_ast[team_key] += 0.0 if app.ast is None else float(app.ast)
        team_game_dates_by_key[team_key] = app.game_date
        prior_season_team_agg[(season_year, app.team_id)] = _box_agg_from(
            app, prior_season_team_agg[(season_year, app.team_id)]
        )
        prior_season_league_agg[season_year] = _box_agg_from(
            app, prior_season_league_agg[season_year]
        )

    def _opp_proxy(gid: str, team: str) -> float | None:
        agg = team_game_totals.get((gid, team))
        return None if agg is None else _proxy_opp(agg)

    for app in appearances:
        if app.season_type != "regular":
            continue
        pid = int(app.player_id)
        gid, team = app.game_id, app.team_id
        minutes = app.minutes_ms / 60_000.0
        own_agg = team_game_totals.get((gid, team), BoxAgg())
        opp_agg = team_game_totals.get((gid, app.opp_team_id), BoxAgg())
        history559[pid].append(
            RebAstHistory(
                game_date=app.game_date,
                player_id=pid,
                team_id=team,
                minutes=minutes,
                possessions=possessions.get((gid, str(pid))),
                oreb=_f(app.oreb),
                dreb=_f(app.dreb),
                ast=_f(app.ast),
                tov=_f(app.tov),
                fgm=_f(app.fgm),
                team_oreb_opp=_proxy_opp(own_agg),
                team_dreb_opp=_proxy_opp(opp_agg),
                team_fgm=float(own_agg.fgm),
            )
        )
        att, made = _appearance_shot_counts(app)
        history558[pid].append(
            ShotHistoryCount(
                game_date=app.game_date,
                player_id=pid,
                team_id=team,
                minutes=minutes,
                attempts=att,
                makes=made,
            )
        )
    for hist in history559.values():
        hist.sort(key=lambda r: (r.game_date, r.player_id))
    for hist558_list in history558.values():
        hist558_list.sort(key=lambda r: (r.game_date, r.player_id))
    player_dates559 = {pid: [r.game_date for r in hist] for pid, hist in history559.items()}
    player_dates558 = {pid: [r.game_date for r in hist] for pid, hist in history558.items()}

    # Chronological trailing team aggregates (558 BoxAgg + team-log supplements).
    team_dates: dict[str, list[date]] = defaultdict(list)
    team_aggs: dict[str, list[BoxAgg]] = defaultdict(list)
    team_orebs: dict[str, list[float]] = defaultdict(list)
    team_tovs: dict[str, list[float]] = defaultdict(list)
    team_asts: dict[str, list[float]] = defaultdict(list)
    for (gid, team), agg in team_game_totals.items():
        team_dates[team].append(team_game_dates_by_key[(gid, team)])
        team_aggs[team].append(agg)
        t_oreb, t_tov = team_reb_tov.get((gid, team), (0.0, agg.tov))
        team_orebs[team].append(t_oreb)
        team_tovs[team].append(t_tov)
        team_asts[team].append(team_game_ast.get((gid, team), 0.0))
    for team in list(team_dates):
        order = sorted(range(len(team_dates[team])), key=lambda i: team_dates[team][i])
        team_dates[team] = [team_dates[team][i] for i in order]
        team_aggs[team] = [team_aggs[team][i] for i in order]
        team_orebs[team] = [team_orebs[team][i] for i in order]
        team_tovs[team] = [team_tovs[team][i] for i in order]
        team_asts[team] = [team_asts[team][i] for i in order]

    # Frozen #557 slate grouping; dates ascending for the monotonic sweep.
    slates557: dict[tuple[str, str], list[ForecastRow]] = defaultdict(list)
    for row in rows557:
        slates557[(row.game_id, row.team_id)].append(row)
    slate_keys = sorted(slates557, key=lambda k: (slates557[k][0].game_date, k[0], k[1]))

    # Expanding league sums (strictly earlier dates only), swept by slate date.
    apps_by_date: dict[date, list[Any]] = defaultdict(list)
    for app in appearances:
        if app.season_type == "regular":
            apps_by_date[app.game_date].append(app)
    sorted_app_dates = sorted(apps_by_date)
    league_pointer = 0
    lg_oreb = lg_dreb = lg_tov = lg_ast = 0.0
    lg_oreb_exp = lg_dreb_exp = lg_poss = lg_ast_exp = 0.0
    lg_att = [0.0, 0.0, 0.0]
    lg_made = [0.0, 0.0, 0.0]
    lg_att_min = [0.0, 0.0, 0.0]
    lg_min = [0.0, 0.0, 0.0, 0.0]  # oreb, dreb, ast, tov per-36 denominators
    lg_cnt = [0.0, 0.0, 0.0, 0.0]
    lg_handler_cnt = 0.0
    lg_handler_min = 0.0
    lg_team_ast = 0.0
    lg_team_fgm = 0.0

    def _advance_league(day: date) -> None:
        nonlocal league_pointer, lg_oreb, lg_dreb, lg_tov, lg_ast
        nonlocal lg_oreb_exp, lg_dreb_exp, lg_poss, lg_ast_exp
        nonlocal lg_handler_cnt, lg_handler_min, lg_team_ast, lg_team_fgm
        while league_pointer < len(sorted_app_dates) and sorted_app_dates[league_pointer] < day:
            for app in apps_by_date[sorted_app_dates[league_pointer]]:
                if app.minutes_ms <= 0:
                    continue
                pid = int(app.player_id)
                minutes = app.minutes_ms / 60_000.0
                share = minutes / 48.0
                own_opp = _opp_proxy(app.game_id, app.team_id)
                opp_opp = _opp_proxy(app.game_id, app.opp_team_id)
                if app.oreb is not None and own_opp is not None:
                    lg_oreb += float(app.oreb)
                    lg_oreb_exp += own_opp * share
                    lg_cnt[0] += float(app.oreb)
                    lg_min[0] += minutes
                if app.dreb is not None and opp_opp is not None:
                    lg_dreb += float(app.dreb)
                    lg_dreb_exp += opp_opp * share
                    lg_cnt[1] += float(app.dreb)
                    lg_min[1] += minutes
                poss = possessions.get((app.game_id, str(pid)))
                if app.tov is not None and poss is not None:
                    lg_tov += float(app.tov)
                    lg_poss += poss
                if app.tov is not None:
                    lg_cnt[3] += float(app.tov)
                    lg_min[3] += minutes
                if app.ast is not None:
                    lg_ast += float(app.ast)
                    lg_cnt[2] += float(app.ast)
                    lg_min[2] += minutes
                    if app.fgm is not None:
                        own_agg = team_game_totals.get((app.game_id, app.team_id), BoxAgg())
                        lg_ast_exp += max(0.0, own_agg.fgm - float(app.fgm)) * share
                    if app.ast is not None and app.tov is not None:
                        lg_handler_cnt += float(app.ast) + float(app.tov)
                        lg_handler_min += minutes
                if app.ast is not None and app.fgm is not None:
                    lg_team_ast += float(app.ast)
                    lg_team_fgm += float(app.fgm)
                att, made = _appearance_shot_counts(app)
                for j in range(3):
                    att_j = att[j]
                    if att_j is not None:
                        lg_att[j] += att_j
                        lg_att_min[j] += minutes
                        made_j = made[j]
                        if made_j is not None:
                            lg_made[j] += made_j
            league_pointer += 1

    def _league_reb_rates() -> tuple[float, float, float, float]:
        return (
            lg_oreb / lg_oreb_exp if lg_oreb_exp > 0 else 0.0,
            lg_dreb / lg_dreb_exp if lg_dreb_exp > 0 else 0.0,
            lg_tov / lg_poss if lg_poss > 0 else 0.0,
            lg_ast / lg_ast_exp if lg_ast_exp > 0 else 0.0,
        )

    def _league_shot_rates() -> tuple[tuple[float, float, float], tuple[float, float, float]]:
        att_rates = tuple(lg_att[j] / lg_att_min[j] if lg_att_min[j] > 0 else 0.0 for j in range(3))
        convs = tuple(_clip01(lg_made[j] / lg_att[j]) if lg_att[j] > 0 else 0.0 for j in range(3))
        return cast("tuple[float, float, float]", att_rates), cast(
            "tuple[float, float, float]", convs
        )

    def _league_per36(j: int) -> float:
        return lg_cnt[j] * 36.0 / lg_min[j] if lg_min[j] > 0 else 0.0

    def _league_assisted_share() -> float:
        if lg_team_fgm > 0:
            return _clip01(lg_team_ast / lg_team_fgm)
        return LEAGUE_ASSISTED_PRIOR

    coverage: dict[str, Any] = {
        "slates557": len(slate_keys),
        "slates_allocated": 0,
        "slates_budget_unavailable": 0,
        "slates_opp_budget_unavailable": 0,
        "budget_unavailable_reasons": Counter(),
        "rows557": len(rows557),
        "allocated_rows_per_basis": 0,
        "actual_mismatch_vs_557": 0,
        # Units (single-source, no double counting): fallback flags are
        # counted once per distinct flag per slate-basis; budget flags once
        # per slate; team-category means are per basis (own denominators).
        "fallback_flag_counts": Counter(),
        "fallback_flag_counts_unit": "one per distinct flag per slate-basis",
        "budget_flag_counts": Counter(),
        "budget_flag_counts_unit": "one per distinct flag per slate",
        "scenario_absent_players": 0,
        "absent_creator_slates": 0,
        "trade_first_game_rows": 0,
        "no_eligible_assister_flags": 0,
    }
    team_cat_sums: dict[str, dict[str, float]] = {}
    team_cat_counts: Counter[str] = Counter()
    budget_diag: dict[str, dict[str, float]] = defaultdict(
        lambda: {
            "oreb_total_budget": 0.0,
            "oreb_total_actual": 0.0,
            "dreb_total_budget": 0.0,
            "dreb_credited_actual": 0.0,
            "tov_total_budget": 0.0,
            "tov_total_actual": 0.0,
            "fgm_budget": 0.0,
            "fgm_actual": 0.0,
            "slates": 0.0,
        }
    )
    provisions: dict[tuple[str, str], _SlateProvision] = {}
    reb_idx557 = LINES_STATS.index("rebounds")
    ast_idx557 = LINES_STATS.index("assists")
    pts_idx557 = LINES_STATS.index("points")
    threes_idx557 = LINES_STATS.index("threes")

    for slate_key in slate_keys:
        slate_rows557 = slates557[slate_key]
        first = slate_rows557[0]
        day = first.game_date
        _advance_league(day)
        paces = {r.projected_pace48 for r in slate_rows557}
        if len(paces) != 1:
            raise ValueError(f"mixed #557 paces within slate {slate_key} (fail closed)")
        pace48 = paces.pop()
        season = first.season_start_year
        team = first.team_id
        gid = first.game_id
        prior_team = prior_season_team_agg.get((season - 1, team), BoxAgg())
        prior_league = prior_season_league_agg.get(season - 1, BoxAgg())
        t_dates = team_dates.get(team, [])
        t_aggs = team_aggs.get(team, [])
        end = bisect.bisect_left(t_dates, day)
        lo = max(0, end - RECENT_GAMES)
        trailing_games = t_aggs[lo:end]
        trailing = BoxAgg()
        for agg in trailing_games:
            trailing = BoxAgg(
                fga=trailing.fga + agg.fga,
                fgm=trailing.fgm + agg.fgm,
                fg3a=trailing.fg3a + agg.fg3a,
                fg3m=trailing.fg3m + agg.fg3m,
                fta=trailing.fta + agg.fta,
                ftm=trailing.ftm + agg.ftm,
                tov=trailing.tov + agg.tov,
                oreb=trailing.oreb + agg.oreb,
            )
        trailing_team_oreb = sum(team_orebs.get(team, [])[lo:end])
        trailing_team_tov = sum(team_tovs.get(team, [])[lo:end])
        trailing_proxy = sum(_proxy_opp(a) for a in trailing_games)
        trailing_poss_est = 0.0
        for k in range(lo, end):
            agg_k = t_aggs[k]
            trailing_poss_est += (
                agg_k.fga
                + FT_POSSESSION_WEIGHT * agg_k.fta
                - (agg_k.oreb + team_orebs[team][k])
                + team_tovs[team][k]
            )
        trailing_ast = sum(team_asts.get(team, [])[lo:end])
        try:
            budget558, budget_flags558 = team_budget(pace48, prior_team, prior_league, trailing)
        except ValueError as exc:
            coverage["slates_budget_unavailable"] += 1
            coverage["budget_unavailable_reasons"][str(exc)] += 1
            continue
        for flag in budget_flags558:
            coverage["budget_flag_counts"][flag] += 1

        league_reb = _league_reb_rates()
        league_att_rates, league_convs = _league_shot_rates()
        by_cond_minutes = sorted(slate_rows557, key=lambda r: (-r.conditional_minutes, r.player_id))
        starter_ids = {r.player_id for r in by_cond_minutes[:STARTER_PROXY_COUNT]}

        # Opportunity totals derivable from the own slate alone.
        own_proxy = _proxy_opp(
            BoxAgg(
                fga=budget558.core.fga,
                fgm=budget558.core.made_twos + budget558.core.made_threes,
                fta=budget558.core.free_throws,
                ftm=budget558.core.made_free_throws,
            )
        )
        continuation = (
            budget558.core.offensive_rebounds / budget558.core.reboundable_misses
            if budget558.core.reboundable_misses > 0
            else 0.0
        )
        cont_flags: list[str] = []
        if trailing_proxy > 0:
            team_rate = trailing_team_oreb / trailing_proxy
        else:
            team_rate = 0.0
            cont_flags.append("oreb_team_rate_trailing_fallback_zero")
        oreb_total = min(own_proxy, own_proxy * (_clip01(continuation) + team_rate))
        tov_flags: list[str] = []
        if trailing_poss_est > 0 and trailing_team_tov >= 0 and trailing_games:
            tov_rate_total = trailing_team_tov / trailing_poss_est
            if tov_rate_total > 1.0:
                tov_rate_total = 1.0
                tov_flags.append("tov_total_rate_clipped_trailing")
            tov_total = pace48 * tov_rate_total
        else:
            tov_total = budget558.core.turnovers
            tov_flags.append("tov_total_trailing_fallback_558_core")
        assisted_share, assisted_fallback = assisted_share_from_sums(
            trailing_ast, trailing.fgm, _league_assisted_share()
        )
        if assisted_fallback:
            cont_flags.append("assisted_share_league_fallback")

        per_player: dict[int, _PlayerProvision] = {}
        shot_players_cond: list[ShotSlatePlayerInput] = []
        shot_players_uncond: list[ShotSlatePlayerInput] = []
        for r557 in slate_rows557:
            pid = r557.player_id
            profile = recent_reb_ast_profile(history559.get(pid, []), day, league_rates=league_reb)
            shot_profile = recent_attempt_profile(
                history558.get(pid, []),
                day,
                league_att_per_min=league_att_rates,
                league_conv=league_convs,
            )
            # Recent window (same last-ten rule) for neutral oreb/dreb/tov.
            hist559 = history559.get(pid, [])
            dates559 = player_dates559.get(pid, [])
            pos559 = bisect.bisect_left(dates559, day)
            # Match #557 exactly: last RECENT_GAMES *positive-minute*
            # appearances strictly before the origin (filter, then window).
            window559 = list(_positive_window_from_prior(hist559[:pos559]))
            neutral_rates: dict[int, float] = {}
            neutral_fallback: list[bool] = []
            for j in range(3):
                cnt = 0.0
                mins = 0.0
                for r in window559:
                    v = r.oreb if j == 0 else r.dreb if j == 1 else r.tov
                    if v is not None:
                        cnt += v
                        mins += r.minutes
                league_j = [0, 1, 3][j]
                if mins > 0:
                    neutral_rates[j] = cnt * 36.0 / mins
                    neutral_fallback.append(False)
                else:
                    neutral_rates[j] = _league_per36(league_j)
                    neutral_fallback.append(True)
            h_cnt = 0.0
            h_min = 0.0
            for r in window559:
                if r.ast is not None and r.tov is not None:
                    h_cnt += r.ast + r.tov
                    h_min += r.minutes
            if h_min > 0:
                handler_rate = h_cnt / h_min
                handler_fallback = False
            else:
                handler_rate = (
                    lg_handler_cnt * 36.0 / lg_handler_min / 36.0 if lg_handler_min > 0 else 0.0
                )
                handler_fallback = True

            def _neutral_counts(
                means: dict[str, tuple[float, float, float, float]], basis_minutes: float
            ) -> tuple[float, float, float, float, float]:
                recent = means["recent_per_minute"]
                factor = basis_minutes / 36.0 * (pace48 / PACE_REFERENCE)
                return (
                    neutral_rates[0] * factor,
                    neutral_rates[1] * factor,
                    float(recent[reb_idx557]),
                    float(recent[ast_idx557]),
                    neutral_rates[2] * factor,
                )

            flags557: list[str] = []
            for j, stat_name in enumerate(("oreb", "dreb", "tov")):
                if neutral_fallback[j]:
                    flags557.append(f"neutral_{stat_name}:league_fallback_per_minute")
            if handler_fallback:
                flags557.append("handler_rate:league_fallback")
            for j, stat_name in enumerate(("oreb", "dreb", "tov", "ast")):
                if profile.league_fallback[j]:
                    flags557.append(f"opportunity_{stat_name}:league_fallback_rate")
            for j, type_name in enumerate(("two_pa", "three_pa", "free_throws")):
                if shot_profile.league_fallback[j]:
                    flags557.append(f"recent_{type_name}:league_fallback_rate")

            app = appearance_by_key.get((gid, team, pid))
            if r557.appeared:
                if app is None:
                    coverage["actual_mismatch_vs_557"] += 1
                    continue
                actual_reb = (
                    float(app.oreb + app.dreb)
                    if app.oreb is not None and app.dreb is not None
                    else None
                )
                actual_ast = _f(app.ast)
                if actual_reb != r557.actuals[reb_idx557] or actual_ast != r557.actuals[ast_idx557]:
                    coverage["actual_mismatch_vs_557"] += 1
                actuals: tuple[
                    float | None, float | None, float | None, float | None, float | None
                ] = (
                    _f(app.oreb),
                    _f(app.dreb),
                    actual_reb,
                    actual_ast,
                    _f(app.tov),
                )
            else:
                actuals = (0.0, 0.0, 0.0, 0.0, 0.0)
            dates558 = player_dates558.get(pid, [])
            pos558 = bisect.bisect_left(dates558, day)
            hist558 = history558.get(pid, [])
            trade_first = bool(pos558 > 0 and hist558[pos558 - 1].team_id != team)
            per_player[pid] = _PlayerProvision(
                row557=r557,
                profile=profile,
                neutral_cond=_neutral_counts(r557.conditional_means, r557.conditional_minutes),
                neutral_uncond=_neutral_counts(r557.unconditional_means, r557.expected_minutes_39),
                makes_cond=0.0,
                makes_uncond=0.0,
                handler_rate=handler_rate,
                actuals=actuals,
                trade_first=trade_first,
                starter_proxy=pid in starter_ids,
                flags=tuple(flags557),
            )
            for basis_minutes, neutral_means, sink in (
                (r557.conditional_minutes, r557.conditional_means, shot_players_cond),
                (r557.expected_minutes_39, r557.unconditional_means, shot_players_uncond),
            ):
                neutral = neutral_means["neutral_309"]
                sink.append(
                    ShotSlatePlayerInput(
                        player_id=pid,
                        minutes=basis_minutes,
                        p_play_proxy=r557.p_play_historical_proxy,
                        att_rates_per_min=shot_profile.att_rates_per_min,
                        conv_baseline=shot_profile.conv_baseline,
                        skills_rates=(None, None, None),
                        skills_supported=(False, False, False),
                        neutral_points=float(neutral[pts_idx557]),
                        neutral_threes=float(neutral[threes_idx557]),
                        fallback_flags=(),
                    )
                )
        if coverage["actual_mismatch_vs_557"] > 0:
            raise ValueError(
                f"appearance actuals disagree with #557 rows ({coverage['actual_mismatch_vs_557']} mismatches); fail closed"
            )
        # #558 neutral_shares_alloc makes on both bases (pure core reuse).
        for basis_name, shot_players, attr in (
            ("conditional", shot_players_cond, "makes_cond"),
            ("unconditional", shot_players_uncond, "makes_uncond"),
        ):
            shot_slate = ShotSlateInput(
                game_id=gid,
                team_id=team,
                opp_team_id=first.opp_team_id,
                season_start_year=season,
                game_date=day,
                origin_iso=first.origin_iso,
                basis=basis_name,
                pace48=pace48,
                budget_attempts=budget558.attempts,
                players=tuple(shot_players),
            )
            shot_alloc = shot_allocate_slate(shot_slate)
            for srow in shot_alloc.rows:
                counts558 = srow.counts_by_arm["neutral_shares_alloc"]
                prov = per_player.get(srow.player_id)
                if prov is not None:
                    setattr(
                        prov, attr, float(cast(float, counts558[3]) + cast(float, counts558[4]))
                    )

        provisions[slate_key] = _SlateProvision(
            game_id=gid,
            team_id=team,
            opp_team_id=first.opp_team_id,
            season=season,
            day=day,
            pace48=pace48,
            oreb_opp=own_proxy,
            oreb_total=oreb_total,
            tov_total=tov_total,
            fgm_total=budget558.core.made_twos + budget558.core.made_threes,
            assisted_share=assisted_share,
            budget_flags=tuple(list(budget_flags558) + cont_flags + tov_flags),
            players=per_player,
        )

    conditional_rows: list[ReboundAssistRow] = []
    unconditional_rows: list[ReboundAssistRow] = []
    for slate_key in slate_keys:
        prov_slate = provisions.get(slate_key)
        if prov_slate is None:
            continue
        opp_prov = provisions.get((prov_slate.game_id, prov_slate.opp_team_id))
        if opp_prov is None:
            coverage["slates_opp_budget_unavailable"] += 1
            coverage["budget_unavailable_reasons"]["opponent_slate_budget_unavailable"] += 1
            continue
        budgets = TeamOpportunityBudgets(
            oreb_opp=prov_slate.oreb_opp,
            dreb_opp=opp_prov.oreb_opp,
            oreb_total=prov_slate.oreb_total,
            dreb_total=max(0.0, opp_prov.oreb_opp - opp_prov.oreb_total),
            tov_total=prov_slate.tov_total,
            fgm_total=prov_slate.fgm_total,
            assisted_share=prov_slate.assisted_share,
        )
        first557 = next(iter(prov_slate.players.values())).row557 if prov_slate.players else None
        if first557 is None:
            continue
        # Scorer-side budget diagnostic (realised totals never enter budgets).
        diag = budget_diag[str(prov_slate.season)]
        diag["slates"] += 1
        diag["oreb_total_budget"] += budgets.oreb_total
        diag["dreb_total_budget"] += budgets.dreb_total
        diag["tov_total_budget"] += budgets.tov_total
        diag["fgm_budget"] += budgets.fgm_total
        team_key = (prov_slate.game_id, prov_slate.team_id)
        agg_real = team_game_totals.get(team_key, BoxAgg())
        t_oreb_real, t_tov_real = team_reb_tov.get(team_key, (0.0, agg_real.tov))
        diag["oreb_total_actual"] += agg_real.oreb + t_oreb_real
        diag["dreb_credited_actual"] += _proxy_opp(
            team_game_totals.get((prov_slate.game_id, prov_slate.opp_team_id), BoxAgg())
        ) - (
            team_game_totals.get((prov_slate.game_id, prov_slate.opp_team_id), BoxAgg()).oreb
            + team_reb_tov.get((prov_slate.game_id, prov_slate.opp_team_id), (0.0, 0.0))[0]
        )
        diag["tov_total_actual"] += t_tov_real
        diag["fgm_actual"] += agg_real.fgm

        for basis, out_rows in (
            (_BASIS_CONDITIONAL, conditional_rows),
            (_BASIS_UNCONDITIONAL, unconditional_rows),
        ):
            slate_players: list[SlatePlayerInput] = []
            for pid in sorted(prov_slate.players):
                prov = prov_slate.players[pid]
                r557 = prov.row557
                basis_minutes = (
                    r557.conditional_minutes
                    if basis == _BASIS_CONDITIONAL
                    else r557.expected_minutes_39
                )
                slate_players.append(
                    SlatePlayerInput(
                        player_id=pid,
                        minutes=basis_minutes,
                        p_play_proxy=r557.p_play_historical_proxy,
                        neutral_counts=prov.neutral_cond
                        if basis == _BASIS_CONDITIONAL
                        else prov.neutral_uncond,
                        oreb_rate=prov.profile.oreb_rate,
                        dreb_rate=prov.profile.dreb_rate,
                        tov_rate=prov.profile.tov_rate,
                        ast_rate=prov.profile.ast_rate,
                        makes_proj=prov.makes_cond
                        if basis == _BASIS_CONDITIONAL
                        else prov.makes_uncond,
                        handler_rate_per_min=prov.handler_rate,
                        fallback_flags=prov.flags,
                    )
                )
            slate = SlateInput(
                game_id=prov_slate.game_id,
                team_id=prov_slate.team_id,
                opp_team_id=prov_slate.opp_team_id,
                season_start_year=prov_slate.season,
                game_date=prov_slate.day,
                origin_iso=first557.origin_iso,
                basis=basis,
                pace48=prov_slate.pace48,
                budgets=budgets,
                players=tuple(slate_players),
            )
            allocation = allocate_slate(slate)
            # Single-source slate-basis flag counting (NB1): one count per
            # distinct flag on this slate-basis, from allocation flags,
            # budget flags and the union of per-player fallback flags.
            slate_basis_flags: set[str] = set(allocation.flags) | set(prov_slate.budget_flags)
            for prov in prov_slate.players.values():
                slate_basis_flags.update(prov.flags)
            _count_slate_basis_flags(coverage["fallback_flag_counts"], slate_basis_flags)
            if "assists:no_eligible_assister_zero" in allocation.flags:
                coverage["no_eligible_assister_flags"] += 1
            if basis == _BASIS_CONDITIONAL and allocation.creator_scenario_absent:
                coverage["absent_creator_slates"] += 1
            # B1: accumulate team categories per basis, own denominator.
            team_opp_arm = allocation.team_by_arm["opportunity_alloc"]
            _accumulate_team_categories(team_cat_sums, basis, team_opp_arm)
            team_cat_counts[basis] += 1
            by_pid = {row.player_id: row for row in allocation.rows}
            for sp in slate_players:
                prov = prov_slate.players[sp.player_id]
                r557 = prov.row557
                alloc_row = by_pid[sp.player_id]
                if basis == _BASIS_CONDITIONAL and alloc_row.scenario_absent:
                    coverage["scenario_absent_players"] += 1
                if basis == _BASIS_CONDITIONAL and prov.trade_first:
                    coverage["trade_first_game_rows"] += 1
                row_flags = prov.flags + allocation.flags + prov_slate.budget_flags
                out_rows.append(
                    ReboundAssistRow(
                        game_id=prov_slate.game_id,
                        season_start_year=prov_slate.season,
                        game_date=prov_slate.day,
                        origin_iso=r557.origin_iso,
                        team_id=prov_slate.team_id,
                        opp_team_id=prov_slate.opp_team_id,
                        player_id=sp.player_id,
                        eligibility_basis=r557.eligibility_basis,
                        basis=basis,
                        minutes_basis=sp.minutes,
                        conditional_minutes=r557.conditional_minutes,
                        expected_minutes=r557.expected_minutes_39,
                        p_play_proxy=r557.p_play_historical_proxy,
                        pace48=prov_slate.pace48,
                        budgets=budgets,
                        makes_proj=sp.makes_proj,
                        counts_by_arm={arm: alloc_row.counts_by_arm[arm] for arm in ARMS},
                        team_by_arm=dict(allocation.team_by_arm),
                        actuals=prov.actuals,
                        actual_minutes=r557.actual_minutes,
                        appeared=r557.appeared,
                        participated=r557.participated,
                        actual_basis=r557.actual_basis,
                        explicit_dnp=r557.explicit_dnp,
                        starter_proxy=prov.starter_proxy,
                        trade_first_game=prov.trade_first,
                        scenario_absent=alloc_row.scenario_absent,
                        absent_creator_slate=allocation.creator_scenario_absent,
                        is_absent_creator=(
                            allocation.creator_id == sp.player_id
                            and allocation.creator_scenario_absent
                        ),
                        fallback_flags=row_flags,
                    )
                )
        coverage["slates_allocated"] += 1

    coverage["allocated_rows_per_basis"] = len(conditional_rows)
    coverage["budget_unavailable_reasons"] = dict(coverage["budget_unavailable_reasons"])
    coverage["fallback_flag_counts"] = dict(coverage["fallback_flag_counts"])
    coverage["budget_flag_counts"] = dict(coverage["budget_flag_counts"])
    coverage["team_category_means_by_basis"] = _team_category_means(team_cat_sums, team_cat_counts)
    coverage["team_category_slate_basis_counts"] = dict(team_cat_counts)
    coverage["participant_accounting"] = {
        "slates557": coverage["slates557"],
        "allocated_plus_unavailable": coverage["slates_allocated"]
        + coverage["slates_budget_unavailable"]
        + coverage["slates_opp_budget_unavailable"],
        "ok": coverage["slates_allocated"]
        + coverage["slates_budget_unavailable"]
        + coverage["slates_opp_budget_unavailable"]
        == coverage["slates557"],
    }
    budget_diagnostics: dict[str, Any] = {}
    for season_key, diag in sorted(budget_diag.items()):
        if not diag["slates"]:
            continue
        n = diag["slates"]
        budget_diagnostics[season_key] = {
            "slates": int(n),
            "mean_oreb_total_budget": diag["oreb_total_budget"] / n,
            "mean_oreb_total_actual_credited_plus_team": diag["oreb_total_actual"] / n,
            "mean_dreb_total_budget": diag["dreb_total_budget"] / n,
            "mean_dreb_credited_model_actual": diag["dreb_credited_actual"] / n,
            "mean_tov_total_budget": diag["tov_total_budget"] / n,
            "mean_tov_total_actual": diag["tov_total_actual"] / n,
            "mean_fgm_budget": diag["fgm_budget"] / n,
            "mean_fgm_actual": diag["fgm_actual"] / n,
            "note": (
                "scorer-side coverage diagnostic only; realised totals never enter "
                "budgets. Defensive actual is the credited-model proxy (opp proxy "
                "opportunities minus opp credited+team OREB); pinned team logs carry "
                "no defensive team-rebound column, so defensive team rebounds are "
                "only identified inside the model residual."
            ),
        }
    digests = dict(built557.digests)
    return BuildResult(
        conditional_rows=tuple(conditional_rows),
        unconditional_rows=tuple(unconditional_rows),
        coverage=coverage,
        digests=digests,
        budget_diagnostics=budget_diagnostics,
    )


def _allocation_csv_rows(built: BuildResult) -> list[dict[str, Any]]:
    """Pregame-only export rows (no actuals), conditional+unconditional arms."""
    uncond_by_key = {(r.game_id, r.team_id, r.player_id): r for r in built.unconditional_rows}
    out: list[dict[str, Any]] = []
    for cond in built.conditional_rows:
        key = (cond.game_id, cond.team_id, cond.player_id)
        uncond = uncond_by_key.get(key)
        if uncond is None:
            continue
        b = cond.budgets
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
            "budget_oreb_opp": b.oreb_opp,
            "budget_dreb_opp": b.dreb_opp,
            "budget_oreb_total": b.oreb_total,
            "budget_dreb_total": b.dreb_total,
            "budget_tov_total": b.tov_total,
            "budget_fgm_total": b.fgm_total,
            "assisted_share": b.assisted_share,
            "assist_allocable": b.assist_allocable,
            "makes_proj_conditional": cond.makes_proj,
            "makes_proj_unconditional": uncond.makes_proj,
            "starter_proxy": int(cond.starter_proxy),
            "trade_first_game": int(cond.trade_first_game),
            "scenario_absent": int(cond.scenario_absent),
            "absent_creator_slate": int(cond.absent_creator_slate),
            "is_absent_creator": int(cond.is_absent_creator),
            "fallback_flags": ";".join(cond.fallback_flags),
            "neutral_parent_train_cutoff": "2023-07-01",
            "neutral_diagnostic_only": int(cond.season_start_year in (2021, 2022)),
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
    built = build_allocations(data_root)
    results = score_sets(built.conditional_rows, built.unconditional_rows, draws=bootstrap_draws)
    evidence: dict[str, Any] = {
        "version": VERSION,
        "evidence_label": EVIDENCE_LABEL,
        "evidence_class": (
            "retrospective development evidence on pinned artifacts; "
            "historical proxy pool labelled, not a verified roster; "
            "allocation arms differ from the neutral baseline only in the "
            "opportunity/share/role steps at identical #557 minutes, pace "
            "and #558 projected makes"
        ),
        "config": {
            "stats": list(STAT_NAMES),
            "arms": list(ARMS),
            "samples": list(SAMPLES),
            "recent_games": RECENT_GAMES,
            "shrink_pseudo_counts": {
                "rebound_per_opportunity_faced": REB_SHRINK_K,
                "tov_per_possession": TOV_SHRINK_K,
                "ast_per_teammate_make_faced": AST_SHRINK_K,
                "assisted_share_team_makes": ASSISTED_SHARE_SHRINK_K,
            },
            "projected_participant_p_min": PROJECTED_PARTICIPANT_P_MIN,
            "origin": "Eastern midnight on game_date; strictly earlier played dates only",
            "minutes": "identical #557 minutes on every arm (expected #39 unconditional; conditional surface for the conditional sample)",
            "pace": "#557 projected pace per row, fed unchanged to the #556 count core",
            "makes": "#558 neutral_shares_alloc makes per player on the same basis (pure #558 allocate_slate core); used only for teammate makes",
            "budget": (
                "attempt/make budgets are the #558 adapter budgets (#556 team_line "
                "core at row pace, prior-season shooting, trailing-10 box events). "
                "OREB opportunities = projected missed FG+FT proxy; DREB "
                "opportunities = opponent proxy from the opponent slate. OREB total "
                "= proxy x (core continuation + trailing team_oreb rate from pinned "
                "team logs); DREB total = opp proxy - opp OREB total. TOV total = "
                "trailing team-log total-TOV rate per estimated possession x pace "
                "(#555 tov_rate x possessions form on box aggregates). Assisted "
                "allocable = core FG makes x trailing team assisted share shrunk "
                "toward the expanding league share. No realised totals enter budgets."
            ),
            "role_change": (
                "primary creator = highest recent (ast+tov) per minute among "
                "positive-minute pool players; scenario-absent when not a projected "
                "participant (p>=0.5). Role arm redistributes assist/TOV player "
                "totals over remaining projected participants by opportunity raw "
                "weights (assists teammate-make capped); rebounds unchanged."
            ),
            "bootstrap_draws": bootstrap_draws,
            "bootstrap_seed": BOOTSTRAP_SEED,
            "paired_interval": "Monday-Sunday Eastern week resampling, seed 535",
            "count_score": {
                "score": "poisson_log_score = mean log pmf (higher better); poisson_nll = -poisson_log_score",
                "floor": POISSON_FLOOR,
                "assumption": POISSON_ASSUMPTION,
                "floored_predictions_counted": "n_poisson_floored per arm/statistic",
            },
            "invariants": {
                "reconciliation_tol": RECON_TOL,
                "rebounds_identity": "rebounds == oreb + dreb per allocation arm (tol 1e-9)",
                "assists_cap": "assists <= projected teammate makes and <= total makes per allocation arm",
                "rebounds_cap": "rebounds <= oreb_opp + dreb_opp per allocation arm",
                "inactive_zero": "zero basis minutes exactly zero on every allocation arm",
                "team_categories": "oreb/dreb team categories, team-violations TOV category and unallocated assisted residual absorb remainders; player sum + category == budget",
            },
            "slices": {
                "minutes_band": "regular >=25, rotation 10-<25, bench <10 basis minutes",
                "role_proxy": "top-five conditional minutes in slate vs rest",
                "absent_creator": "slate's primary creator is scenario-absent",
                "trade": "first game after team change (last prior appearance team differs)",
                "scenario_absent_player": "pool player below the projected-participant proxy",
            },
            "tail": {
                "thresholds_ge": dict(TAIL_THRESHOLDS),
                "note": "empirical zero/upper quantiles vs predicted Poisson (mean Poisson q95, P(0), survival at frozen thresholds); Gold pooled and Silver proxy surfaces only",
            },
            "contrasts": {f"{c}_minus_{t}": list(stats) for c, t, stats in CONTRASTS},
        },
        "input_digests": built.digests,
        "coverage": built.coverage,
        "budget_diagnostics": built.budget_diagnostics,
        "results": results,
        "runtime_seconds": round(time.perf_counter() - started, 1),
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(evidence, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if forecasts_csv is not None:
        records = _allocation_csv_rows(built)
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
