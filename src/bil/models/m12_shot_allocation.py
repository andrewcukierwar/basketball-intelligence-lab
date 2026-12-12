"""Allocate team shot budgets to players (#558, M12.5.2).

Interesting question (issue #558): does role-conditioned usage improve
individual scoring forecasts at the *same* minutes and pace as the neutral
player baseline (#557)? Retrospective development evidence under
``docs/research/m12-contract.md``; retrospective proxy clocks throughout.

Frozen design (fixed here before any scored run, no fitted coefficients):

* **Minutes and pace never move across arms.** Slates are the #557 dated
  historical-proxy team-games. Every arm on a row uses that row's #39
  expected minutes (unconditional surface, ``historical_proxy_all`` sample)
  or #309 conditional minutes (conditional surface,
  ``conditional_on_playing`` sample) and that row's #557 projected pace.
  Arms may differ only in the share step (who gets team attempts) and the
  conversion step (attempts to makes). The scorer refuses mixed eligibility
  bases, duplicate keys and cross-basis rows, exactly as #557 does.
* **Team budgets (adapter, documented).** The #556 count core
  (:func:`bil.models.m12_team_counts.team_line`) needs per-team ``Rates``
  (shooting + event channels) that #557 rows do not carry, so its API cannot
  emit budgets at #557 rows unaided. The adapter below feeds that exact core
  pregame-only rates built from strictly earlier box aggregates: shooting
  rates are the #554 primary definition (raw prior-season team box rates,
  league fallback), event rates are trailing-last-10-team-game box proxies
  (turnovers per estimated possession, FTA/FGA, FT conversion, offensive
  rebound continuation; separate shooting-foul trips and and-ones are not
  box-identifiable and are set to zero, flagged — a level approximation the
  evidence quantifies against realised team totals, never fitted to them).
  Budgets are evaluated at each row's #557 pace. No realised team total ever
  enters a budget; realised totals are used only as a scorer-side coverage
  diagnostic in the evidence payload.
* **Arms.** ``neutral_baseline`` is the #557 ``neutral_309`` output unchanged
  (points and made threes only; it exposes no attempt/make split, so its
  attempt and other make statistics are unsupported, never imputed).
  ``neutral_shares_alloc`` allocates the team 2PA/3PA/FTA budgets by each
  player's neutral share (recent per-minute attempt rates from the last ten
  strictly earlier appearances, minutes-weighted on the row's minute basis)
  and converts with shrunk recent player conversion rates (50 pseudo-attempt
  league shrinkage, frozen). ``vacancy_redistribute`` recomputes shares over
  eligible projected participants only (appeared in at least 5 of the team's
  last 10 strictly earlier games, i.e. the #557 proxy play probability is at
  least 0.5, and positive basis minutes); all other pool players get exactly
  zero, and their vacated usage is redistributed exactly once because the
  eligible shares renormalise to the same fixed budget. Where no verified
  availability evidence exists the eligibility rule is a labelled proxy
  scenario (``historical_proxy_recent_team`` basis inherited from #557),
  used identically on both minute bases so the surfaces stay comparable.
  ``skills_conversion`` keeps the vacancy shares and changes only conversion
  to the #546 candidate arm (``candidate_decay_shrunk``) ``fg2_pct`` /
  ``fg3_pct`` rates from the daily walk (``WalkEngine.snapshot`` at each
  origin, fitted parameters from the #546 2019/2020 fit cohorts) where the
  channel's uncertainty status is dev-supported. ``ft_pct`` is held back in
  #546 dev, so free-throw conversion always falls back to the baseline
  conversion with an explicit flag; league-fallback (exposure-free) skill
  rates likewise fall back. The share-step effect is
  ``vacancy_redistribute`` minus ``neutral_shares_alloc`` and the
  conversion-step effect is ``skills_conversion`` minus
  ``vacancy_redistribute`` on identical matched rows.
* **Invariants (enforced, fail closed).** Points equal
  ``2*2PM + 3*3PM + FTM`` per player by construction; makes never exceed
  attempts (conversions clipped to [0, 1]); counts are nonnegative and
  finite; inactive players (zero basis minutes, or scenario-absent under
  the vacancy/skills arms) get exactly zero attempts, makes and points;
  player attempt sums reconcile to the team budgets within ``RECON_TOL``;
  exposure-limit violations (attempts per minute beyond frozen sane bounds)
  are recorded per row, never silently clipped.
* **Scoring.** Attempts (2PA/3PA/FTA), makes (2PM/3PM/FTM) and points use
  MAE/RMSE/bias plus the #557 Poisson log score (imported helper, declared
  assumption reused). Headline comparisons run on ``historical_proxy_all``;
  ``conditional_on_playing`` is reported separately as a diagnostic carrying
  #557's known realized-participation selection caveat. No eligibility rule
  reads realised participation. Paired Monday-week deltas (seed 535) compare
  arms on identical rows at identical minutes and pace. Slices: starter
  proxy (top five conditional minutes in the slate) vs bench, absent creator
  (the slate's top strictly-earlier usage-rate player is scenario-absent),
  first game after a team change (last prior appearance's team differs),
  and low-minute rows (basis minutes < 10).

CLI (writes only to caller-chosen paths outside the repository)::

    python -m bil.models.m12_shot_allocation --data-root "$ROOT/data" \
        --output /tmp/m12-558/evidence.json \
        --forecasts-csv /tmp/m12-558/shot-allocation.csv.gz
"""

from __future__ import annotations

import argparse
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
from typing import Any, Literal, cast

import numpy as np

from bil.models.m12_player_lines import (
    BASIS_HISTORICAL_PROXY,
    BASIS_VERIFIED_ROSTER,
    BOOTSTRAP_SEED,
    POISSON_ASSUMPTION,
    POISSON_FLOOR,
    ForecastRow,
    build_forecasts,
    monday_week,
    poisson_log_score,
)
from bil.models.m12_player_lines import (
    STATS as LINES_STATS,
)
from bil.models.m12_team import EventRates, ShootingRates, rates_from_parts
from bil.models.m12_team_counts import Rates, TeamLine, team_line

VERSION = "m12-shot-allocation-issue-558-v1"
EVIDENCE_LABEL = "retrospective_proxy_development"

ARMS = (
    "neutral_baseline",
    "neutral_shares_alloc",
    "vacancy_redistribute",
    "skills_conversion",
)
ALLOCATION_ARMS = ("neutral_shares_alloc", "vacancy_redistribute", "skills_conversion")
STAT_NAMES = (
    "two_pa",
    "three_pa",
    "free_throws",
    "two_pm",
    "three_pm",
    "free_throw_makes",
    "points",
)
StatName = Literal[
    "two_pa", "three_pa", "free_throws", "two_pm", "three_pm", "free_throw_makes", "points"
]
ATTEMPT_STATS: tuple[StatName, ...] = ("two_pa", "three_pa", "free_throws")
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
CONV_SHRINK_K = 50.0  # frozen pseudo-attempts toward the league conversion rate
PROJECTED_PARTICIPANT_P_MIN = 0.5  # proxy play prob. >= 0.5 <=> >=5 of last 10 team games
LOW_MINUTE_THRESHOLD = 10.0
STARTER_PROXY_COUNT = 5
RECON_TOL = 1e-6
MAX_TWO_PA_PER_MIN = 1.0
MAX_THREE_PA_PER_MIN = 0.9
MAX_FTA_PER_MIN = 1.0
MAX_FGA_PER_MIN = 1.2
SKILLS_CANDIDATE_ARM = "candidate_decay_shrunk"
# Dev-derived downstream uncertainty statuses from #546 (selection table on
# the 2021-22/2022-23 dev folds): fg2/fg3 supported, ft held back. Applied
# retrospectively as labelled development evidence, as in #546 itself; the
# 2023-07-01 selection cutoff is recorded per row (pre-cutoff use is the
# provisional candidate, not a certified status).
SKILLS_CHANNEL_SUPPORTED: dict[str, bool] = {
    "fg2_pct": True,
    "fg3_pct": True,
    "ft_pct": False,
}
SKILLS_SELECTION_CUTOFF = "2023-07-01"
FT_POSSESSION_WEIGHT = 0.44  # frozen standard box possession estimator constant

_BASIS_CONDITIONAL = "conditional"
_BASIS_UNCONDITIONAL = "unconditional"


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def _clip01(value: float) -> float:
    return min(1.0, max(0.0, value))


# --- pure recent-profile and budget-rate helpers -------------------------------


@dataclass(frozen=True)
class HistoryCount:
    """One prior appearance's attempt/make counts (loader-agnostic)."""

    game_date: date
    player_id: int
    team_id: str
    minutes: float
    attempts: tuple[float | None, float | None, float | None]  # 2PA, 3PA, FTA
    makes: tuple[float | None, float | None, float | None]  # 2PM, 3PM, FTM


@dataclass(frozen=True)
class AttemptProfile:
    """Recent per-minute attempt rates and shrunk baseline conversions."""

    att_rates_per_min: tuple[float, float, float]
    conv_baseline: tuple[float, float, float]
    league_fallback: tuple[bool, bool, bool]  # per attempt type, rate fell back
    minutes_exposure: float


def recent_attempt_profile(
    history: Sequence[HistoryCount],
    origin: date,
    *,
    league_att_per_min: Sequence[float],
    league_conv: Sequence[float],
    games: int = RECENT_GAMES,
    shrink_k: float = CONV_SHRINK_K,
) -> AttemptProfile:
    """Last ``games`` positive-minute appearances strictly before ``origin``.

    Attempt rates are counts per minute over window appearances whose count
    is known; conversion is recent makes shrunk toward the supplied league
    conversion with ``shrink_k`` pseudo-attempts. A type with no usable
    exposure falls back to the league attempt rate and is flagged. Future and
    same-date appearances never enter, so appending future history cannot
    change the profile at ``origin`` (tested).
    """
    if len(league_att_per_min) != 3 or len(league_conv) != 3:
        raise ValueError("league attempt/conversion inputs must have three values")
    if any(not math.isfinite(v) or v < 0 for v in league_att_per_min):
        raise ValueError("league attempt rates must be finite and nonnegative")
    if any(not math.isfinite(v) or not 0.0 <= v <= 1.0 for v in league_conv):
        raise ValueError("league conversions must lie in [0, 1]")
    eligible = sorted(
        (r for r in history if r.game_date < origin and r.minutes > 0),
        key=lambda r: (r.game_date, r.player_id),
    )
    window = eligible[-games:] if games > 0 else []
    rates: list[float] = []
    convs: list[float] = []
    fallback: list[bool] = []
    for j in range(3):
        att_sum = 0.0
        min_sum = 0.0
        made_sum = 0.0
        conv_att = 0.0
        for row in window:
            att = row.attempts[j]
            if att is None:
                continue
            att_sum += att
            min_sum += row.minutes
            made = row.makes[j]
            if made is not None:
                made_sum += made
                conv_att += att
        if min_sum > 0:
            rates.append(att_sum / min_sum)
            fallback.append(False)
        else:
            rates.append(float(league_att_per_min[j]))
            fallback.append(True)
        denom = conv_att + shrink_k
        convs.append(
            _clip01((made_sum + shrink_k * float(league_conv[j])) / denom) if denom > 0 else 0.0
        )
    return AttemptProfile(
        att_rates_per_min=cast("tuple[float, float, float]", tuple(rates)),
        conv_baseline=cast("tuple[float, float, float]", tuple(convs)),
        league_fallback=cast("tuple[bool, bool, bool]", tuple(fallback)),
        minutes_exposure=sum(r.minutes for r in window),
    )


@dataclass(frozen=True)
class BoxAgg:
    """Summed team box counts over a window (known components only)."""

    fga: float = 0.0
    fgm: float = 0.0
    fg3a: float = 0.0
    fg3m: float = 0.0
    fta: float = 0.0
    ftm: float = 0.0
    tov: float = 0.0
    oreb: float = 0.0


@dataclass(frozen=True)
class TeamBudget:
    """Expected team attempts from the #556 count core at the #557 pace."""

    pace48: float
    two_pa: float
    three_pa: float
    free_throws: float
    core: TeamLine

    @property
    def attempts(self) -> tuple[float, float, float]:
        return (self.two_pa, self.three_pa, self.free_throws)


def budget_rates(
    prior_team: BoxAgg, prior_league: BoxAgg, trailing: BoxAgg
) -> tuple[Rates, tuple[str, ...]]:
    """Pregame ``Rates`` for the #556 core from strictly-earlier aggregates.

    Shooting: raw prior-season team rates (the #554 primary definition),
    league prior-season fallback flagged when the team has no prior-season
    FGA. Events: trailing-window box proxies (see module docstring); separate
    trips and and-ones are zero because box aggregates cannot identify them.
    Raises ``ValueError`` on incoherent/missing aggregates so the caller can
    count the slate as budget-unavailable instead of imputing silently.
    """
    flags: list[str] = []
    src = prior_team
    if prior_team.fga <= 0:
        src = prior_league
        flags.append("budget_shooting_prior_season_league_fallback")
    if src.fga <= 0:
        raise ValueError("no prior-season shooting aggregates for budget rates")
    shooting = ShootingRates(
        three_share=_clip01(src.fg3a / src.fga),
        made_two_per_fga=_clip01((src.fgm - src.fg3m) / src.fga),
        made_three_per_fga=_clip01(src.fg3m / src.fga),
    )
    if trailing.fga <= 0:
        raise ValueError("no trailing team-game aggregates for budget rates")
    possessions_est = (
        trailing.fga + FT_POSSESSION_WEIGHT * trailing.fta - trailing.oreb + trailing.tov
    )
    if possessions_est <= 0:
        raise ValueError("nonpositive estimated possessions for budget rates")
    if trailing.fta <= 0:
        raise ValueError("no trailing free throws for budget rates")
    missed_fg = max(0.0, trailing.fga - trailing.fgm)
    missed_ft = max(0.0, trailing.fta - trailing.ftm)
    reboundable = missed_fg + missed_ft
    continuation = _clip01(trailing.oreb / reboundable) if reboundable > 0 else 0.0
    events = EventRates(
        tov_rate=_clip01(trailing.tov / possessions_est),
        ft_rate=trailing.fta / trailing.fga,
        ft_conversion=_clip01(trailing.ftm / trailing.fta),
        separate_trips_per_fga=0.0,
        and_ones_per_fga=0.0,
        continuation=continuation,
    )
    flags.append("budget_event_trips_zero_box_unidentifiable")
    return rates_from_parts(shooting, events), tuple(flags)


def team_budget(
    pace48: float, prior_team: BoxAgg, prior_league: BoxAgg, trailing: BoxAgg
) -> tuple[TeamBudget, tuple[str, ...]]:
    """One team's expected 2PA/3PA/FTA budget via the exact #556 core."""
    rates, flags = budget_rates(prior_team, prior_league, trailing)
    line = team_line(pace48, rates)
    budget = TeamBudget(
        pace48=pace48,
        two_pa=line.fga - line.three_attempts,
        three_pa=line.three_attempts,
        free_throws=line.free_throws,
        core=line,
    )
    _require(
        budget.two_pa >= -RECON_TOL and budget.three_pa >= 0 and budget.free_throws >= 0,
        "count core produced a negative attempt budget",
    )
    return budget, flags


# --- pure slate allocation -------------------------------------------------------


@dataclass(frozen=True)
class SlatePlayerInput:
    """One pool player on one minute basis (identical minutes across arms)."""

    player_id: int
    minutes: float
    p_play_proxy: float | None
    att_rates_per_min: tuple[float, float, float]
    conv_baseline: tuple[float, float, float]  # fg2, fg3, ft
    skills_rates: tuple[float | None, float | None, float | None]  # per attempt type
    skills_supported: tuple[bool, bool, bool]
    neutral_points: float
    neutral_threes: float
    fallback_flags: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not math.isfinite(self.minutes) or self.minutes < 0:
            raise ValueError("player minutes must be finite and nonnegative")
        if self.p_play_proxy is not None and (
            not math.isfinite(self.p_play_proxy) or not 0.0 <= self.p_play_proxy <= 1.0
        ):
            raise ValueError("p_play_proxy must lie in [0, 1] or be unknown")
        for name, values in (
            ("att_rates_per_min", self.att_rates_per_min),
            ("conv_baseline", self.conv_baseline),
        ):
            if len(values) != 3 or any(not math.isfinite(v) for v in values):
                raise ValueError(f"{name} must be three finite values")
        if any(v < 0 for v in self.att_rates_per_min):
            raise ValueError("attempt rates must be nonnegative")
        if any(not 0.0 <= v <= 1.0 for v in self.conv_baseline):
            raise ValueError("baseline conversions must lie in [0, 1]")
        for value in self.skills_rates:
            if value is not None and (not math.isfinite(value) or not 0.0 <= value <= 1.0):
                raise ValueError("skills conversions must lie in [0, 1] or be unknown")
        for name, value in (
            ("neutral_points", self.neutral_points),
            ("neutral_threes", self.neutral_threes),
        ):
            if not math.isfinite(value) or value < 0:
                raise ValueError(f"{name} must be finite and nonnegative")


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
    budget_attempts: tuple[float, float, float]  # 2PA, 3PA, FTA team budget
    players: tuple[SlatePlayerInput, ...]
    eligibility_basis: str = BASIS_HISTORICAL_PROXY

    def __post_init__(self) -> None:
        if self.basis not in (_BASIS_CONDITIONAL, _BASIS_UNCONDITIONAL):
            raise ValueError(f"unknown minute basis {self.basis!r}")
        if not math.isfinite(self.pace48) or self.pace48 <= 0:
            raise ValueError("slate pace must be positive and finite")
        if len(self.budget_attempts) != 3 or any(
            not math.isfinite(v) or v < 0 for v in self.budget_attempts
        ):
            raise ValueError("budget attempts must be three finite nonnegative values")
        ids = [p.player_id for p in self.players]
        if len(ids) != len(set(ids)):
            raise ValueError("duplicate player in slate")
        if self.eligibility_basis not in (BASIS_HISTORICAL_PROXY, BASIS_VERIFIED_ROSTER):
            raise ValueError(f"unknown eligibility basis {self.eligibility_basis!r}")


@dataclass(frozen=True)
class AllocatedPlayer:
    player_id: int
    counts_by_arm: dict[str, tuple[float | None, ...]]  # aligned with STAT_NAMES
    eligible: bool
    scenario_absent: bool


@dataclass(frozen=True)
class SlateAllocation:
    slate: SlateInput
    rows: tuple[AllocatedPlayer, ...]
    flags: tuple[str, ...]
    exposure_violations: tuple[str, ...]
    creator_id: int | None
    creator_scenario_absent: bool


def _shares(weights: Sequence[float], indices: Sequence[int]) -> dict[int, float]:
    total = sum(weights[i] for i in indices)
    if total <= 0:
        return {i: 0.0 for i in indices}
    return {i: weights[i] / total for i in indices}


def _attempts_for(
    players: Sequence[SlatePlayerInput],
    chosen: list[int],
    budget_attempts: Sequence[float],
    *,
    flag_sink: list[str],
    label: str,
) -> list[tuple[float, float, float]]:
    """Per-type shares over ``chosen`` player indices, renormalised to budget."""
    out: list[tuple[float, float, float]] = [(0.0, 0.0, 0.0) for _ in players]
    for j in range(3):
        weights = [p.att_rates_per_min[j] * p.minutes for p in players]
        if sum(weights[i] for i in chosen) <= 0:
            weights = [p.minutes for p in players]
            flag_sink.append(f"{label}:share_fallback_minutes_weights_type_{j}")
        if sum(weights[i] for i in chosen) <= 0:
            weights = [1.0 for _ in players]
            flag_sink.append(f"{label}:share_fallback_equal_weights_type_{j}")
        shares = _shares(weights, chosen)
        for i in chosen:
            current = out[i]
            updated = list(current)
            updated[j] = budget_attempts[j] * shares[i]
            out[i] = cast("tuple[float, float, float]", tuple(updated))
    return out


def _counts_from_attempts(
    attempts: tuple[float, float, float],
    conv: tuple[float, float, float],
) -> tuple[float, ...]:
    makes = tuple(_clip01(conv[j]) * attempts[j] for j in range(3))
    points = 2.0 * makes[0] + 3.0 * makes[1] + makes[2]
    return (attempts[0], attempts[1], attempts[2], makes[0], makes[1], makes[2], points)


def _check_counts(
    counts: Sequence[float | None],
    *,
    attempts: Sequence[float] | None,
    label: str,
) -> None:
    for value in counts:
        if value is None:
            continue
        _require(math.isfinite(value) and value >= 0, f"{label}: negative/nonfinite count")
    if attempts is not None:
        for j in range(3):
            made = counts[3 + j]
            _require(
                made is not None and made <= attempts[j] + 1e-9, f"{label}: makes exceed attempts"
            )
        points = counts[6]
        _require(points is not None, f"{label}: missing derived points")
        expected = (
            2.0 * cast(float, counts[3]) + 3.0 * cast(float, counts[4]) + cast(float, counts[5])
        )
        _require(abs(cast(float, points) - expected) <= 1e-9, f"{label}: points identity violated")


def allocate_slate(slate: SlateInput) -> SlateAllocation:
    """Allocate one slate's team budget under the frozen arm rules.

    Pure function of the slate: identical minutes/pace inputs always yield
    identical allocations, and no other slate or future record can change it.
    Raises ``RuntimeError`` if any hard invariant is breached (fail closed);
    exposure-limit breaches are recorded in ``exposure_violations`` instead.
    """
    players = slate.players
    flags: list[str] = []
    eligible_idx: list[int] = []
    for i, p in enumerate(players):
        if (
            p.minutes > 0
            and p.p_play_proxy is not None
            and p.p_play_proxy >= PROJECTED_PARTICIPANT_P_MIN
        ):
            eligible_idx.append(i)
    all_idx = list(range(len(players)))
    creator_id: int | None = None
    if players:
        creator_id = max(players, key=lambda p: (sum(p.att_rates_per_min), -p.player_id)).player_id
    vacancy_idx = eligible_idx
    if not vacancy_idx:
        vacancy_idx = all_idx
        flags.append("vacancy_no_eligible_fallback_all_pool")
    effective_eligible = set(vacancy_idx)
    creator_absent = (
        bool(eligible_idx)
        and creator_id is not None
        and all(players[i].player_id != creator_id for i in eligible_idx)
    )

    neutral_attempts = _attempts_for(
        players, all_idx, slate.budget_attempts, flag_sink=flags, label="neutral_shares_alloc"
    )
    vacancy_attempts = _attempts_for(
        players, vacancy_idx, slate.budget_attempts, flag_sink=flags, label="vacancy_redistribute"
    )

    rows: list[AllocatedPlayer] = []
    violations: list[str] = []
    for i, p in enumerate(players):
        eligible = i in effective_eligible
        scenario_absent = bool(eligible_idx) and not eligible and p.minutes > 0
        # A zero-minute player is inactive on every arm; a scenario-absent
        # player is exactly zero on the vacancy/skills arms.
        conv_skills = tuple(
            p.skills_rates[j]
            if (p.skills_supported[j] and p.skills_rates[j] is not None)
            else p.conv_baseline[j]
            for j in range(3)
        )
        counts: dict[str, tuple[float | None, ...]] = {
            "neutral_baseline": (
                None,
                None,
                None,
                None,
                p.neutral_threes,
                None,
                p.neutral_points,
            ),
            "neutral_shares_alloc": _counts_from_attempts(neutral_attempts[i], p.conv_baseline),
            "vacancy_redistribute": _counts_from_attempts(vacancy_attempts[i], p.conv_baseline),
            "skills_conversion": _counts_from_attempts(
                vacancy_attempts[i], cast("tuple[float, float, float]", conv_skills)
            ),
        }
        for arm in ALLOCATION_ARMS:
            arm_counts = counts[arm]
            attempts = arm_counts[:3]
            _check_counts(
                arm_counts,
                attempts=cast("tuple[float, float, float]", attempts),
                label=f"{arm}:player_{p.player_id}",
            )
            if not eligible and arm != "neutral_shares_alloc":
                _require(
                    all(v == 0.0 for v in arm_counts),
                    f"{arm}: ineligible player {p.player_id} received production",
                )
            if p.minutes <= 0:
                _require(
                    all(v == 0.0 for v in arm_counts),
                    f"{arm}: zero-minute player {p.player_id} received production",
                )
            if p.minutes > 0:
                two_pm = cast(float, arm_counts[0]) / p.minutes
                three_pm = cast(float, arm_counts[1]) / p.minutes
                fta_pm = cast(float, arm_counts[2]) / p.minutes
                if two_pm > MAX_TWO_PA_PER_MIN:
                    violations.append(f"{p.player_id}:{arm}:two_pa_per_min={two_pm:.4f}")
                if three_pm > MAX_THREE_PA_PER_MIN:
                    violations.append(f"{p.player_id}:{arm}:three_pa_per_min={three_pm:.4f}")
                if fta_pm > MAX_FTA_PER_MIN:
                    violations.append(f"{p.player_id}:{arm}:fta_per_min={fta_pm:.4f}")
                if two_pm + three_pm > MAX_FGA_PER_MIN:
                    violations.append(f"{p.player_id}:{arm}:fga_per_min={two_pm + three_pm:.4f}")
        rows.append(
            AllocatedPlayer(
                player_id=p.player_id,
                counts_by_arm=counts,
                eligible=eligible,
                scenario_absent=scenario_absent,
            )
        )

    # Reconciliation: player attempt sums equal the team budgets per type.
    for arm in ("neutral_shares_alloc", "vacancy_redistribute", "skills_conversion"):
        for j in range(3):
            total = sum(cast(float, r.counts_by_arm[arm][j]) for r in rows)
            _require(
                abs(total - slate.budget_attempts[j]) <= RECON_TOL,
                f"{arm}: attempt reconciliation failed for type {j}: {total} vs {slate.budget_attempts[j]}",
            )
    return SlateAllocation(
        slate=slate,
        rows=tuple(rows),
        flags=tuple(dict.fromkeys(flags)),
        exposure_violations=tuple(violations),
        creator_id=creator_id,
        creator_scenario_absent=creator_absent,
    )


# --- scorer-facing rows (samples never silently mixed, as in #557) -------------


@dataclass(frozen=True)
class AllocationRow:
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
    budget_attempts: tuple[float, float, float]
    counts_by_arm: dict[str, tuple[float | None, ...]]
    actuals: tuple[float | None, ...]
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
        for arm, values in self.counts_by_arm.items():
            if len(values) != len(STAT_NAMES):
                raise ValueError(f"counts_by_arm[{arm!r}] must align with STAT_NAMES")

    @property
    def key(self) -> tuple[str, str, int, str, str]:
        return (self.game_id, self.team_id, self.player_id, self.origin_iso, self.basis)


def _check_sample_basis(rows: Sequence[AllocationRow], sample: str) -> None:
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


def _check_duplicate_keys(rows: Sequence[AllocationRow]) -> None:
    seen: set[tuple[str, str, int, str, str]] = set()
    for row in rows:
        if row.key in seen:
            raise ValueError(f"duplicate allocation key {row.key}")
        seen.add(row.key)


def _actual_for(row: AllocationRow, sample: str, stat_index: int) -> float | None:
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


def _exclusion_kind(row: AllocationRow, sample: str) -> str:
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
    n_unsupported: int,
) -> dict[str, Any]:
    mae = abs_sum / n if n else None
    return {
        "n": n,
        "n_unknown_actual": n_unknown,
        "n_sample_excluded": n_excluded,
        "n_prediction_unsupported": n_unsupported,
        "mae": mae,
        "rmse": math.sqrt(sq_sum / n) if n else None,
        "bias": bias_sum / n if n else None,
        "poisson_log_score": poisson_sum / n if n else None,
        "poisson_nll": -poisson_sum / n if n else None,
        "poisson_floor": POISSON_FLOOR,
        "n_poisson_floored": n_floored,
    }


def score_allocations(
    rows: Sequence[AllocationRow], *, sample: SampleName, arms: Sequence[str] = ARMS
) -> dict[str, Any]:
    """Matched MAE/RMSE/bias and Poisson scores per arm/statistic, one sample.

    Raises on mixed eligibility/minute bases or duplicate keys. Unsupported
    predictions (the neutral reference's attempt/make split) are counted,
    never imputed; every allocation arm shares identical matched ``n``.
    """
    _check_sample_basis(rows, sample)
    _check_duplicate_keys(rows)
    for arm in arms:
        if arm not in ARMS:
            raise ValueError(f"unknown arm {arm!r}; expected one of {ARMS}")
    # accumulators[arm][stat][n, abs, sq, bias, poisson, floored, unknown, excluded, unsupported]
    acc: dict[str, dict[str, list[float]]] = {
        arm: {stat: [0.0] * 9 for stat in STAT_NAMES} for arm in arms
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
                pred = counts[j]
                if pred is None:
                    cell[8] += 1
                    continue
                fpred = float(pred)
                err = fpred - actual
                cell[0] += 1
                cell[1] += abs(err)
                cell[2] += err * err
                cell[3] += err
                cell[4] += poisson_log_score(actual, fpred)
                if fpred < POISSON_FLOOR:
                    cell[5] += 1
    out: dict[str, Any] = {}
    for arm in arms:
        out[arm] = {}
        for stat in STAT_NAMES:
            c = acc[arm][stat]
            out[arm][stat] = _metric_cell(
                int(c[0]), c[1], c[2], c[3], c[4], int(c[5]), int(c[6]), int(c[7]), int(c[8])
            )
    return out


def _week_interval(
    sums_by_week: Mapping[date, float],
    counts_by_week: Mapping[date, int],
    *,
    draws: int,
    seed: int,
) -> tuple[float, float] | None:
    """Monday-week resampling interval, identical algorithm to #557/#535."""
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
    rows: Sequence[AllocationRow],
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
    n_unsupported = 0
    for row in rows:
        actual = _actual_for(row, sample, j)
        if actual is None:
            if _exclusion_kind(row, sample) == "unknown":
                n_unknown += 1
            else:
                n_excluded += 1
            continue
        cand = row.counts_by_arm[candidate][j]
        ctrl = row.counts_by_arm[control][j]
        if cand is None or ctrl is None:
            n_unsupported += 1
            continue
        week = monday_week(row.game_date)
        cand_err = float(cand) - actual
        ctrl_err = float(ctrl) - actual
        cand_score = poisson_log_score(actual, float(cand))
        ctrl_score = poisson_log_score(actual, float(ctrl))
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
        "n_prediction_unsupported": n_unsupported,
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


# --- slices ------------------------------------------------------------------------

SLICE_DIMS: tuple[str, ...] = (
    "role_proxy",
    "absent_creator_slate",
    "trade_first_game",
    "low_minute",
    "scenario_absent_player",
)


def _slice_buckets(row: AllocationRow) -> dict[str, str]:
    return {
        "role_proxy": "starter_proxy" if row.starter_proxy else "bench_proxy",
        "absent_creator_slate": (
            "absent_creator_in_scenario"
            if row.absent_creator_slate
            else "no_absent_creator_in_scenario"
        ),
        "trade_first_game": "trade_first_game" if row.trade_first_game else "not_trade_first_game",
        "low_minute": (
            "low_minute_lt10" if row.minutes_basis < LOW_MINUTE_THRESHOLD else "minutes_ge10"
        ),
        "scenario_absent_player": (
            "scenario_absent" if row.scenario_absent else "scenario_eligible"
        ),
    }


def slice_scores(rows: Sequence[AllocationRow], *, sample: SampleName) -> dict[str, Any]:
    """Per-slice arm metrics (point scores; headline intervals stay in paired)."""
    _check_sample_basis(rows, sample)
    _check_duplicate_keys(rows)
    # acc[(dim, bucket, arm, stat)] -> accumulator list as in score_allocations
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
                        cell = [0.0] * 9
                        acc[key] = cell
                    actual = actuals[j]
                    if actual is None:
                        if _exclusion_kind(row, sample) == "unknown":
                            cell[6] += 1
                        else:
                            cell[7] += 1
                        continue
                    pred = counts[j]
                    if pred is None:
                        cell[8] += 1
                        continue
                    fpred = float(pred)
                    err = fpred - actual
                    cell[0] += 1
                    cell[1] += abs(err)
                    cell[2] += err * err
                    cell[3] += err
                    cell[4] += poisson_log_score(actual, fpred)
                    if fpred < POISSON_FLOOR:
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
                    c = acc.get((dim, bucket, arm, stat), [0.0] * 9)
                    out[dim][bucket][arm][stat] = _metric_cell(
                        int(c[0]),
                        c[1],
                        c[2],
                        c[3],
                        c[4],
                        int(c[5]),
                        int(c[6]),
                        int(c[7]),
                        int(c[8]),
                    )
    return out


def _rows_for_seasons(rows: Sequence[AllocationRow], seasons: Sequence[int]) -> list[AllocationRow]:
    allowed = set(seasons)
    return [r for r in rows if r.season_start_year in allowed]


# Paired contrasts: (candidate, control, stats). Share step, conversion step,
# and allocation-vs-neutral reference on the two stats the reference exposes.
CONTRASTS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("vacancy_redistribute", "neutral_shares_alloc", tuple(STAT_NAMES)),
    ("skills_conversion", "vacancy_redistribute", tuple(STAT_NAMES)),
    ("neutral_shares_alloc", "neutral_baseline", ("three_pm", "points")),
)


def score_sets(
    conditional_rows: Sequence[AllocationRow],
    unconditional_rows: Sequence[AllocationRow],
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
                "arms": score_allocations(proxy_rows, sample="historical_proxy_all"),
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
                "arms": score_allocations(cond_rows, sample="conditional_on_playing"),
            },
        }
        if set_name in ("gold_pooled", "silver_2025_26"):
            entry["conditional_on_playing"]["slices"] = slice_scores(
                cond_rows, sample="conditional_on_playing"
            )
        entry["eligible_roster"] = {
            "available": False,
            "rows_with_verified_basis": 0,
            "reason": (
                "no verified dated roster basis in the pinned historical inputs; "
                "historical proxy rows are never relabelled as eligible"
            ),
        }
        results[set_name] = entry
    return results


# --- pinned historical loading and the dated allocation sweep --------------------


@dataclass(frozen=True)
class BuildResult:
    conditional_rows: tuple[AllocationRow, ...]
    unconditional_rows: tuple[AllocationRow, ...]
    coverage: dict[str, Any]
    digests: dict[str, Any]
    budget_diagnostics: dict[str, Any]


def _appearance_counts(app: Any) -> tuple[tuple[float | None, ...], tuple[float | None, ...]]:
    """(attempts 2PA/3PA/FTA, makes 2PM/3PM/FTM) from one box appearance."""

    def _f(value: Any) -> float | None:
        return None if value is None else float(value)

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


def build_allocations(data_root: Path) -> BuildResult:
    """Dated shot allocations on the exact #557 rows (minutes/pace frozen).

    Appearances come through the same #309 loader #557 uses
    (``_load_all_logs_and_games``), so pool/actual keys match the #557 rows
    exactly (cross-checked below, fail closed on any mismatch). Daily skills
    come from the #546 ``WalkEngine`` advanced monotonically by slate date;
    snapshots are taken for the predetermined #557 pool players at each
    origin — the #546 scoring CSV is never inner-joined (it would drop pool
    rows), and no realised participation defines any slate.
    """
    import bisect as _bisect

    from bil.models.darko.validation import _load_all_logs_and_games
    from bil.models.expected_impact_outer import ADDENDUM, parse_config
    from bil.models.m12_skills import (
        PlayerGame,
        WalkEngine,
        fit_params,
    )

    built557 = build_forecasts(data_root)
    rows557 = built557.forecasts
    raw = data_root / "raw"
    logs, _games = _load_all_logs_and_games(raw, parse_config(ADDENDUM.read_text()))

    appearances: list[Any] = []
    for season in sorted(logs):
        appearances.extend(logs[season])
    appearances.sort(key=lambda a: (a.game_date, a.game_id, str(a.player_id)))

    appearance_by_key: dict[tuple[str, str, int], Any] = {}
    history_by_player: dict[int, list[HistoryCount]] = defaultdict(list)
    regular_player_games: list[PlayerGame] = []
    prior_season_team_agg: dict[tuple[int, str], BoxAgg] = defaultdict(BoxAgg)
    prior_season_league_agg: dict[int, BoxAgg] = defaultdict(BoxAgg)
    # Trailing team-game aggregates per team, chronological.
    team_game_dates: dict[str, list[date]] = defaultdict(list)
    team_game_aggs: dict[str, list[BoxAgg]] = defaultdict(list)
    team_game_totals: dict[tuple[str, str], BoxAgg] = defaultdict(BoxAgg)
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
        att, made = _appearance_counts(app)
        season_year = app.game_date.year if app.game_date.month >= 7 else app.game_date.year - 1
        history_by_player[pid].append(
            HistoryCount(
                game_date=app.game_date,
                player_id=pid,
                team_id=app.team_id,
                minutes=app.minutes_ms / 60_000.0,
                attempts=cast("tuple[float | None, float | None, float | None]", att),
                makes=cast("tuple[float | None, float | None, float | None]", made),
            )
        )
        if app.game_id[:3] == "002":
            regular_player_games.append(PlayerGame(app))
        team_key = (app.game_id, app.team_id)
        team_game_totals[team_key] = _box_agg_from(app, team_game_totals[team_key])
        team_game_dates_by_key[team_key] = app.game_date
        prior_season_team_agg[(season_year, app.team_id)] = _box_agg_from(
            app, prior_season_team_agg[(season_year, app.team_id)]
        )
        prior_season_league_agg[season_year] = _box_agg_from(
            app, prior_season_league_agg[season_year]
        )
    for hist in history_by_player.values():
        hist.sort(key=lambda r: (r.game_date, r.player_id))
    player_hist_dates = {
        pid: [r.game_date for r in hist] for pid, hist in history_by_player.items()
    }
    for (gid, team), agg in team_game_totals.items():
        day = team_game_dates_by_key[(gid, team)]
        team_game_dates[team].append(day)
        team_game_aggs[team].append(agg)
    for team in team_game_dates:
        order = sorted(range(len(team_game_dates[team])), key=lambda i: team_game_dates[team][i])
        team_game_dates[team] = [team_game_dates[team][i] for i in order]
        team_game_aggs[team] = [team_game_aggs[team][i] for i in order]

    # Frozen #557 slate grouping; dates ascending for the monotonic walk.
    slates557: dict[tuple[str, str], list[ForecastRow]] = defaultdict(list)
    for row in rows557:
        slates557[(row.game_id, row.team_id)].append(row)
    slate_keys = sorted(
        slates557,
        key=lambda k: (slates557[k][0].game_date, k[0], k[1]),
    )

    # Expanding league sums (strictly earlier dates only), swept by slate date.
    apps_by_date: dict[date, list[Any]] = defaultdict(list)
    for app in appearances:
        if app.season_type == "regular":
            apps_by_date[app.game_date].append(app)
    sorted_app_dates = sorted(apps_by_date)
    league_pointer = 0
    league_att = [0.0, 0.0, 0.0]
    league_made = [0.0, 0.0, 0.0]
    league_minutes = [0.0, 0.0, 0.0]

    def _advance_league(day: date) -> None:
        nonlocal league_pointer
        while league_pointer < len(sorted_app_dates) and sorted_app_dates[league_pointer] < day:
            for app in apps_by_date[sorted_app_dates[league_pointer]]:
                if app.minutes_ms <= 0:
                    continue
                att, made = _appearance_counts(app)
                minutes = app.minutes_ms / 60_000.0
                for j in range(3):
                    att_j = att[j]
                    if att_j is not None:
                        league_att[j] += att_j
                        league_minutes[j] += minutes
                        made_j = made[j]
                        if made_j is not None:
                            league_made[j] += made_j
            league_pointer += 1

    def _league_rates() -> tuple[tuple[float, float, float], tuple[float, float, float]]:
        att_rates = tuple(
            league_att[j] / league_minutes[j] if league_minutes[j] > 0 else 0.0 for j in range(3)
        )
        convs = tuple(
            _clip01(league_made[j] / league_att[j]) if league_att[j] > 0 else 0.0 for j in range(3)
        )
        return cast("tuple[float, float, float]", att_rates), cast(
            "tuple[float, float, float]", convs
        )

    # #546 fitted candidate parameters (2019/2020 fit cohorts only), then the
    # monotonic walk. Zones are not loaded: fg2/fg3/ft are box channels.
    fit_outcome = fit_params(regular_player_games)
    engine = WalkEngine(regular_player_games)
    skills_params = fit_outcome.params

    coverage: dict[str, Any] = {
        "slates557": len(slate_keys),
        "slates_allocated": 0,
        "slates_budget_unavailable": 0,
        "budget_unavailable_reasons": Counter(),
        "rows557": len(rows557),
        "allocated_rows_per_basis": 0,
        "actual_mismatch_vs_557": 0,
        "fallback_flag_counts": Counter(),
        "skills_supported_counts": Counter(),
        "skills_fallback_counts": Counter(),
        "scenario_absent_players": 0,
        "absent_creator_slates": 0,
        "trade_first_game_rows": 0,
        "exposure_violation_rows": 0,
        "budget_flag_counts": Counter(),
    }
    budget_diag: dict[str, dict[str, float]] = defaultdict(
        lambda: {
            "budget_2pa": 0.0,
            "actual_2pa": 0.0,
            "budget_3pa": 0.0,
            "actual_3pa": 0.0,
            "budget_fta": 0.0,
            "actual_fta": 0.0,
            "slates": 0.0,
        }
    )
    conditional_rows: list[AllocationRow] = []
    unconditional_rows: list[AllocationRow] = []
    points_idx557 = LINES_STATS.index("points")
    threes_idx557 = LINES_STATS.index("threes")

    current_day: date | None = None
    for slate_key in slate_keys:
        slate_rows557 = slates557[slate_key]
        first = slate_rows557[0]
        day = first.game_date
        if current_day is None or day != current_day:
            engine.advance_to(day)
            _advance_league(day)
            current_day = day
        paces = {r.projected_pace48 for r in slate_rows557}
        if len(paces) != 1:
            raise ValueError(f"mixed #557 paces within slate {slate_key} (fail closed)")
        pace48 = paces.pop()
        season = first.season_start_year
        team = first.team_id
        # Budget rates: prior-season shooting + trailing-10 event proxies.
        prior_team = prior_season_team_agg.get((season - 1, team), BoxAgg())
        prior_league = prior_season_league_agg.get(season - 1, BoxAgg())
        t_dates = team_game_dates.get(team, [])
        t_aggs = team_game_aggs.get(team, [])
        end = _bisect.bisect_left(t_dates, day)
        trailing_games = t_aggs[max(0, end - RECENT_GAMES) : end]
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
        try:
            budget, budget_flags = team_budget(pace48, prior_team, prior_league, trailing)
        except ValueError as exc:
            coverage["slates_budget_unavailable"] += 1
            coverage["budget_unavailable_reasons"][str(exc)] += 1
            continue
        for flag in budget_flags:
            coverage["budget_flag_counts"][flag] += 1

        league_att_rates, league_convs = _league_rates()
        # Starter proxy: top-five conditional minutes in the slate (frozen).
        by_cond_minutes = sorted(slate_rows557, key=lambda r: (-r.conditional_minutes, r.player_id))
        starter_ids = {r.player_id for r in by_cond_minutes[:STARTER_PROXY_COUNT]}

        slate_players_cond: list[SlatePlayerInput] = []
        slate_players_uncond: list[SlatePlayerInput] = []
        per_player_meta: dict[int, dict[str, Any]] = {}
        for r557 in slate_rows557:
            pid = r557.player_id
            hist = history_by_player.get(pid, [])
            profile = recent_attempt_profile(
                hist, day, league_att_per_min=league_att_rates, league_conv=league_convs
            )
            # Skills conversion from the #546 walk at this origin (pool-based,
            # never the realised-appearance scoring CSV).
            state = engine.snapshot(str(pid), day, season, skills_params, team_id_query=team)
            skill_rates: list[float | None] = [None, None, None]
            skill_supported: list[bool] = [False, False, False]
            row_flags: list[str] = []
            for j, channel in enumerate(("fg2_pct", "fg3_pct", "ft_pct")):
                supported_channel = SKILLS_CHANNEL_SUPPORTED[channel]
                arm_state = state.channel(channel).arm(SKILLS_CANDIDATE_ARM)
                if channel == "ft_pct":
                    # Held back in #546 dev: always baseline conversion.
                    coverage["skills_fallback_counts"]["ft_pct:held_back_baseline"] += 1
                    row_flags.append("skills_ft_pct_heldback_baseline_conversion")
                elif (
                    supported_channel
                    and arm_state.rate is not None
                    and not arm_state.fallback
                    and arm_state.exposure_units > 0
                    and math.isfinite(arm_state.rate)
                ):
                    skill_rates[j] = _clip01(arm_state.rate)
                    skill_supported[j] = True
                    coverage["skills_supported_counts"][channel] += 1
                    if day.isoformat() < SKILLS_SELECTION_CUTOFF:
                        row_flags.append(f"skills_{channel}:pre_selection_cutoff_provisional")
                else:
                    coverage["skills_fallback_counts"][f"{channel}:baseline_conversion"] += 1
                    row_flags.append(f"skills_{channel}:baseline_conversion_fallback")
            for j, type_name in enumerate(("two_pa", "three_pa", "free_throws")):
                if profile.league_fallback[j]:
                    row_flags.append(f"recent_{type_name}:league_fallback_rate")

            # Actuals (scorer-side only) from the same appearance map #557 used.
            app = appearance_by_key.get((r557.game_id, team, pid))
            if r557.appeared:
                if app is None:
                    coverage["actual_mismatch_vs_557"] += 1
                    continue
                att, made = _appearance_counts(app)
                actual_pts = None if app.pts is None else float(app.pts)
                actual_3pm = None if app.fg3m is None else float(app.fg3m)
                if (
                    actual_pts != r557.actuals[points_idx557]
                    or actual_3pm != r557.actuals[threes_idx557]
                ):
                    coverage["actual_mismatch_vs_557"] += 1
                actuals: tuple[float | None, ...] = (
                    att[0],
                    att[1],
                    att[2],
                    made[0],
                    made[1],
                    made[2],
                    actual_pts,
                )
            else:
                actuals = (0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
            # Trade slice: last prior appearance's team (strictly earlier).
            dates = player_hist_dates.get(pid, [])
            pos = _bisect.bisect_left(dates, day)
            trade_first = bool(pos > 0 and hist[pos - 1].team_id != team)
            per_player_meta[pid] = {
                "row557": r557,
                "actuals": actuals,
                "trade_first": trade_first,
                "flags": tuple(row_flags),
                "profile": profile,
            }
            for basis_minutes, neutral_means, sink in (
                (r557.conditional_minutes, r557.conditional_means, slate_players_cond),
                (r557.expected_minutes_39, r557.unconditional_means, slate_players_uncond),
            ):
                neutral = neutral_means["neutral_309"]
                sink.append(
                    SlatePlayerInput(
                        player_id=pid,
                        minutes=basis_minutes,
                        p_play_proxy=r557.p_play_historical_proxy,
                        att_rates_per_min=profile.att_rates_per_min,
                        conv_baseline=profile.conv_baseline,
                        skills_rates=cast(
                            "tuple[float | None, float | None, float | None]", tuple(skill_rates)
                        ),
                        skills_supported=cast("tuple[bool, bool, bool]", tuple(skill_supported)),
                        neutral_points=float(neutral[points_idx557]),
                        neutral_threes=float(neutral[threes_idx557]),
                        fallback_flags=tuple(row_flags),
                    )
                )

        if coverage["actual_mismatch_vs_557"] > 0:
            raise ValueError(
                f"appearance actuals disagree with #557 rows ({coverage['actual_mismatch_vs_557']} mismatches); fail closed"
            )
        # Budget diagnostic: realised team totals for this game (scorer side).
        diag = budget_diag[str(season)]
        diag["slates"] += 1
        diag["budget_2pa"] += budget.two_pa
        diag["budget_3pa"] += budget.three_pa
        diag["budget_fta"] += budget.free_throws
        team_total = team_game_totals.get((first.game_id, team), BoxAgg())
        diag["actual_2pa"] += max(0.0, team_total.fga - team_total.fg3a)
        diag["actual_3pa"] += team_total.fg3a
        diag["actual_fta"] += team_total.fta

        for basis, slate_players, out_rows in (
            (_BASIS_CONDITIONAL, slate_players_cond, conditional_rows),
            (_BASIS_UNCONDITIONAL, slate_players_uncond, unconditional_rows),
        ):
            slate = SlateInput(
                game_id=first.game_id,
                team_id=team,
                opp_team_id=first.opp_team_id,
                season_start_year=season,
                game_date=day,
                origin_iso=first.origin_iso,
                basis=basis,
                pace48=pace48,
                budget_attempts=budget.attempts,
                players=tuple(slate_players),
            )
            allocation = allocate_slate(slate)
            for flag in allocation.flags:
                coverage["fallback_flag_counts"][flag] += 1
            coverage["exposure_violation_rows"] += len(allocation.exposure_violations)
            if basis == _BASIS_CONDITIONAL:
                if allocation.creator_scenario_absent:
                    coverage["absent_creator_slates"] += 1
            by_pid = {row.player_id: row for row in allocation.rows}
            for sp in slate_players:
                meta = per_player_meta[sp.player_id]
                r557 = cast(ForecastRow, meta["row557"])
                alloc_row = by_pid[sp.player_id]
                if basis == _BASIS_CONDITIONAL and alloc_row.scenario_absent:
                    coverage["scenario_absent_players"] += 1
                if basis == _BASIS_CONDITIONAL and meta["trade_first"]:
                    coverage["trade_first_game_rows"] += 1
                alloc_flags: tuple[str, ...] = (
                    cast("tuple[str, ...]", meta["flags"]) + allocation.flags + budget_flags
                )
                for flag in alloc_flags:
                    coverage["fallback_flag_counts"][flag] += 1
                out_rows.append(
                    AllocationRow(
                        game_id=first.game_id,
                        season_start_year=season,
                        game_date=day,
                        origin_iso=first.origin_iso,
                        team_id=team,
                        opp_team_id=first.opp_team_id,
                        player_id=sp.player_id,
                        eligibility_basis=r557.eligibility_basis,
                        basis=basis,
                        minutes_basis=sp.minutes,
                        conditional_minutes=r557.conditional_minutes,
                        expected_minutes=r557.expected_minutes_39,
                        p_play_proxy=r557.p_play_historical_proxy,
                        pace48=pace48,
                        budget_attempts=budget.attempts,
                        counts_by_arm={arm: alloc_row.counts_by_arm[arm] for arm in ARMS},
                        actuals=cast("tuple[float | None, ...]", meta["actuals"]),
                        actual_minutes=r557.actual_minutes,
                        appeared=r557.appeared,
                        participated=r557.participated,
                        actual_basis=r557.actual_basis,
                        explicit_dnp=r557.explicit_dnp,
                        starter_proxy=sp.player_id in starter_ids,
                        trade_first_game=bool(meta["trade_first"]),
                        scenario_absent=alloc_row.scenario_absent,
                        absent_creator_slate=allocation.creator_scenario_absent,
                        is_absent_creator=(
                            allocation.creator_id == sp.player_id
                            and allocation.creator_scenario_absent
                        ),
                        fallback_flags=alloc_flags,
                    )
                )
        coverage["slates_allocated"] += 1

    coverage["allocated_rows_per_basis"] = len(conditional_rows)
    coverage["budget_unavailable_reasons"] = dict(coverage["budget_unavailable_reasons"])
    coverage["fallback_flag_counts"] = dict(coverage["fallback_flag_counts"])
    coverage["skills_supported_counts"] = dict(coverage["skills_supported_counts"])
    coverage["skills_fallback_counts"] = dict(coverage["skills_fallback_counts"])
    coverage["budget_flag_counts"] = dict(coverage["budget_flag_counts"])
    coverage["participant_accounting"] = {
        "slates557": coverage["slates557"],
        "allocated_plus_unavailable": coverage["slates_allocated"]
        + coverage["slates_budget_unavailable"],
        "ok": coverage["slates_allocated"] + coverage["slates_budget_unavailable"]
        == coverage["slates557"],
    }
    budget_diagnostics: dict[str, Any] = {}
    for season_key, diag in sorted(budget_diag.items()):
        n = diag["slates"]
        budget_diagnostics[season_key] = {
            "slates": int(n),
            "mean_budget_two_pa": diag["budget_2pa"] / n if n else None,
            "mean_actual_two_pa": diag["actual_2pa"] / n if n else None,
            "mean_budget_three_pa": diag["budget_3pa"] / n if n else None,
            "mean_actual_three_pa": diag["actual_3pa"] / n if n else None,
            "mean_budget_fta": diag["budget_fta"] / n if n else None,
            "mean_actual_fta": diag["actual_fta"] / n if n else None,
            "note": ("scorer-side coverage diagnostic only; realised totals never enter budgets"),
        }
    digests = dict(built557.digests)
    digests["skills_fit"] = {
        channel: {
            "half_life_days": fit_outcome.params[channel].half_life_days,
            "k": fit_outcome.params[channel].k,
        }
        for channel in ("fg2_pct", "fg3_pct", "ft_pct")
        if channel in fit_outcome.params
    }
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
            "budget_two_pa": cond.budget_attempts[0],
            "budget_three_pa": cond.budget_attempts[1],
            "budget_free_throws": cond.budget_attempts[2],
            "starter_proxy": int(cond.starter_proxy),
            "trade_first_game": int(cond.trade_first_game),
            "scenario_absent": int(cond.scenario_absent),
            "absent_creator_slate": int(cond.absent_creator_slate),
            "is_absent_creator": int(cond.is_absent_creator),
            "fallback_flags": ";".join(cond.fallback_flags),
            "skills_selection_cutoff": SKILLS_SELECTION_CUTOFF,
            "neutral_parent_train_cutoff": "2023-07-01",
            "neutral_diagnostic_only": int(cond.season_start_year in (2021, 2022)),
        }
        for prefix, rowset in (("conditional", cond), ("unconditional", uncond)):
            for arm in ARMS:
                counts = rowset.counts_by_arm[arm]
                for j, stat in enumerate(STAT_NAMES):
                    value = counts[j]
                    record[f"{prefix}_{arm}_{stat}"] = "" if value is None else value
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
    started = time.perf_counter()
    built = build_allocations(data_root)
    results = score_sets(built.conditional_rows, built.unconditional_rows, draws=bootstrap_draws)
    evidence: dict[str, Any] = {
        "version": VERSION,
        "evidence_label": EVIDENCE_LABEL,
        "evidence_class": (
            "retrospective development evidence on pinned artifacts; "
            "historical proxy pool labelled, not a verified roster; "
            "allocation arms differ from the neutral reference only in the "
            "share/conversion steps at identical #557 minutes and pace"
        ),
        "config": {
            "stats": list(STAT_NAMES),
            "arms": list(ARMS),
            "samples": list(SAMPLES),
            "recent_games": RECENT_GAMES,
            "conv_shrink_k": CONV_SHRINK_K,
            "projected_participant_p_min": PROJECTED_PARTICIPANT_P_MIN,
            "low_minute_threshold": LOW_MINUTE_THRESHOLD,
            "origin": "Eastern midnight on game_date; strictly earlier played dates only",
            "minutes": "identical #557 minutes on every arm (expected #39 unconditional; conditional surface for the conditional sample)",
            "pace": "#557 projected pace per row, fed unchanged to the #556 count core",
            "budget": (
                "adapter: #556 team_line core at row pace with prior-season team "
                "shooting (#554 primary definition) and trailing-10 box event "
                "proxies; separate trips/and-ones zero (box-unidentifiable, flagged); "
                "no realised totals enter budgets"
            ),
            "skills": (
                "candidate_decay_shrunk fg2_pct/fg3_pct from #546 WalkEngine snapshots "
                "at each origin for predetermined pool players; ft_pct held back in dev "
                "so baseline conversion is used with a flag; league-fallback skill rates "
                "also fall back with a flag"
            ),
            "skills_channel_supported_dev": dict(SKILLS_CHANNEL_SUPPORTED),
            "skills_selection_cutoff": SKILLS_SELECTION_CUTOFF,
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
                "points_identity": "points == 2*2PM + 3*3PM + FTM per player by construction (tol 1e-9)",
                "reconciliation_tol": RECON_TOL,
                "inactive_zero": "zero basis minutes on all arms; scenario-absent exactly zero on vacancy/skills arms",
                "exposure_bounds_per_min": {
                    "two_pa": MAX_TWO_PA_PER_MIN,
                    "three_pa": MAX_THREE_PA_PER_MIN,
                    "fta": MAX_FTA_PER_MIN,
                    "fga_total": MAX_FGA_PER_MIN,
                },
                "exposure_policy": "violations recorded per row/flag counts, never silently clipped",
            },
            "slices": {
                "role_proxy": "top-five conditional minutes in slate vs rest",
                "absent_creator": "slate's top recent FGA-rate player is scenario-absent",
                "trade": "first game after team change (last prior appearance team differs)",
                "low_minute": "basis minutes < 10",
            },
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
