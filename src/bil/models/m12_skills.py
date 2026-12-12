"""Daily as-of player skill state for the M12 programme (#546, for #548).

Retrospective development replay under ``docs/research/m12-contract.md``.
This is new issue-specific code; no frozen module is modified. It publishes,
for every player in the prior-evidence universe (below), a neutral daily
state before each game: per-opportunity rates with posterior-style standard
deviations and 90% intervals for 17 channels -- the 13 box channels of
``bil.features.box.FEATURES`` (shooting fractions, free throws, three-point
share, and per-36 creation/passing/turnover/rebound/steal/block/foul rates)
plus chart-zone channels (rim/midrange conversion and shot-mix shares)
derived from the pinned #485 shot charts. Availability and tonight's
matchup are deliberately separate (#548 owns them); this state is
game-agnostic and team-neutral except for prior-evidence metadata.

Timing contract (the part that is easy to get wrong):

* Daily origin is Eastern midnight on the rating date
  (``bil.evaluation.eligibility.eastern_origin``). A prior game enters the
  state only when **both** its played date and its observed date are
  strictly earlier than the rating date. Same-day games never contribute
  to each other, and mutating a later row cannot change an earlier state.
* The pinned historical feeds carry no witnessed release clocks
  (``observed_date`` equals the played date in the #485 pin), so every
  output is labelled ``retrospective_proxy_development`` /
  ``retrospective_date_proxy`` -- a historical proxy, never witnessed
  pregame availability.
* Eligibility universe is built from *prior evidence only*: a player is in
  the universe at an origin when they appeared in a regular-season game in
  the current season before the origin, or in the immediately prior
  season. Players who debut after the origin are absent from the universe
  (``in_prior_evidence_universe=False`` on their first scored targets);
  they are still scored with the cold league prior so paired comparisons
  keep identical keys. Realized future participation never defines the
  universe.
* No injury status is inferred. The witnessed-injury feeds in this repo
  cover only the recent live era, so ``injury_return_status`` is
  ``unavailable_no_witnessed_injury_data`` on every historical row. A
  separate, explicitly labelled *absence proxy* (days since the last
  prior appearance) is reported instead; it is not an injury label.
* Age: birthdates in the pinned ledger were captured in 2026, so a strict
  (known-before-origin) age is unavailable for every historical origin.
  Age is used only as a labelled retrospective proxy for scoring slices;
  the strict age attribute stays ``None`` with reason
  ``strict_age_unavailable_capture_after_origin``. Missing, conflicting
  or absent age records are reported as missing attributes, never zeros.
* No external EPM data is read. Skill history is the internal box/chart
  record only (#297/#307 lineage: ``bil.features.box``,
  ``bil.features.skill_history`` baselines, ``bil.features.skill_decay``
  loss conventions).

Estimator (frozen rules; nothing is tuned on an evaluation fold):

* Controls, all from strictly prior games: ``prior_season`` (immediately-
  prior regular season -- the strong control),
  ``season_to_date``, ``career``, ``last_10`` covered appearances, and the
  lagged league rate (current-season league to date, else prior-season
  league, else expanding league). Prior-season sums are *eligible running
  sums*: they accumulate only rows that have passed the clock, so a
  delayed prior-season revision enters no state at an origin on or before
  its observed date, in any season. The walk engine is monotonic --
  advancing or snapshotting at an earlier date than a previous advance is
  refused rather than silently rewound.
* Candidate ``candidate_decay_shrunk``: exponentially day-decayed
  numerator/exposure sums (per-channel half-life) shrunk toward the
  lagged league rate with a per-channel pseudo-exposure ``k``. The
  (half-life, ``k``) grid is selected per channel on targets from the
  2019 and 2020 seasons only (history from 2018), then frozen for the
  2021--2025 evaluation folds. Age-band cold-start factors are likewise
  fitted on those earlier cohorts only and applied only when a strict age
  is available at the origin (never in the historical pins). Pre-trade
  evidence is preserved in career/decayed sums (team is never a filter);
  when the prior evidence shows a minutes-role change (recent mean minutes
  versus prior-season mean minutes, both from eligible prior rows),
  player-arm standard deviations are inflated by a frozen factor and the
  reason is flagged. A query/target team is never a forecast input: it is
  recorded only so the scorer can label the retrospective trade slice
  (``team_change_since_last_prior``), and changing it cannot move any arm
  rate, standard deviation or interval.
* Uncertainty: Beta (fraction channels) / Gamma-Poisson (per-36 channels)
  posterior standard deviations around each arm's mean. The 90% interval
  on the state is for the underlying rate (talent), not for next-game
  sampling variation; the scorer reports both talent-interval coverage
  and predictive-interval coverage (talent + binomial/Poisson sampling).
  Paired NLL contrasts are exposure-weighted on identical supported keys
  (``score_targets`` docstring gives the weighting contract and the
  raw-control loss-floor limitation).

Daily-state CSV boundary: the CLI state file is keyed to *realized*
appearances (the scorer's targets) and exists as a review diagnostic.
Its membership must never be consumed as a pregame roster or universe --
for pregame use, call ``build_daily_states`` on a predetermined player
list derived from prior evidence at the origin.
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
from collections import Counter, defaultdict, deque
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any, Literal

import numpy as np

from bil.data.player_identity import AgeRecord, age_at_origin, load_pinned_age_records
from bil.evaluation.eligibility import eastern_origin
from bil.features.box import FEATURES, Appearance
from bil.features.skill_history import LOSS_EPSILON, season_start_year
from bil.models.m12_shooting import chart_category, monday_week

VERSION = "m12-skills-issue-546-v2"
EVIDENCE_LABEL = "retrospective_proxy_development"
TIME_BASIS = "retrospective_date_proxy"
BOOTSTRAP_DRAWS = 10_000
BOOTSTRAP_SEED = 535
NOMINAL_INTERVAL_COVERAGE = 0.90  # nominal level of the published 90% intervals
COLD_MIN_ROWS = 30  # minimum dev denominator rows required in EACH cold bucket
DEV_UNCERTAINTY_SEASONS = (2021, 2022)  # 2021-22 and 2022-23 only
UNCERTAINTY_BASIS = "dev_pooled_2021_22_and_2022_23_only"
UNCERTAINTY_NO_CERTIFICATION_PRE_CUTOFF = "no_certification_pre_cutoff"
UNCERTAINTY_WITHHELD = "withheld_no_dev_uncertainty_status_supplied"
UNCERTAINTY_HOLDBACK = "hold_back_uncertified_from_downstream_uncertainty"
UNCERTAINTY_DEV_SUPPORTED = "dev_supported_no_holdback"
Z90 = 1.6448536269514722
AGE_DIRNAME = "player-age-v2-2026-11-29"
FEATURES_DIRNAME = "features-v2-1-audited"

EVAL_SEASONS = (2021, 2022, 2023, 2024, 2025)
SLICES: tuple[tuple[str, tuple[int, ...]], ...] = (
    ("dev_2021_22", (2021,)),
    ("dev_2022_23", (2022,)),
    ("dev_pooled", (2021, 2022)),
    ("gold_2023_24", (2023,)),
    ("gold_2024_25", (2024,)),
    ("gold_pooled", (2023, 2024)),
    ("silver_2025_26", (2025,)),
)
ARM_ORDER = (
    "candidate_decay_shrunk",
    "prior_season",
    "season_to_date",
    "career",
    "career_shrunk",
    "last_10",
    "league_lagged",
)
# Every non-candidate arm is a paired control (selection + intervals).
CONTROLS = ARM_ORDER[1:]
SELECTION_CUTOFF = date(2023, 7, 1)  # dev folds (2021-22, 2022-23) end before this
INJURY_UNAVAILABLE = "unavailable_no_witnessed_injury_data"

Kind = Literal["fraction", "per36"]


@dataclass(frozen=True)
class ChannelSpec:
    """One per-opportunity channel: a box feature code or a chart-zone rate."""

    name: str
    kind: Kind
    box_code: str | None = None
    zone: str | None = None  # rim_pct | midrange_pct | rim_share | midrange_share


def _build_channels() -> tuple[ChannelSpec, ...]:
    channels = [
        ChannelSpec(f.code, "fraction" if f.scale == 1 else "per36", box_code=f.code)
        for f in FEATURES
    ]
    channels += [
        ChannelSpec("rim_pct", "fraction", zone="rim_pct"),
        ChannelSpec("midrange_pct", "fraction", zone="midrange_pct"),
        ChannelSpec("rim_share", "fraction", zone="rim_share"),
        ChannelSpec("midrange_share", "fraction", zone="midrange_share"),
    ]
    return tuple(channels)


CHANNELS = _build_channels()
CHANNEL_BY_NAME = {c.name: c for c in CHANNELS}
FEATURE_BY_CODE = {f.code: f for f in FEATURES}


@dataclass(frozen=True)
class SkillsConfig:
    """Frozen estimator rules. No value here is tuned on an evaluation fold."""

    half_lives_days: tuple[float, ...] = (30.0, 90.0, 365.0)
    k_fractions: tuple[float, ...] = (10.0, 50.0, 200.0)  # pseudo-attempts
    k_per36: tuple[float, ...] = (2.0, 10.0, 50.0)  # pseudo exposure, 36-min units
    fit_seasons: tuple[int, ...] = (2019, 2020)  # earlier cohorts only
    history_start_season: int = 2018
    role_ratio_low: float = 0.5
    role_ratio_high: float = 2.0
    min_role_appearances: int = 10
    role_sd_inflation: float = 1.5
    age_factor_prior_events: float = 20.0
    age_factor_min_expected: float = 50.0
    age_factor_clip: tuple[float, float] = (0.5, 2.0)

    def k_grid(self, kind: Kind) -> tuple[float, ...]:
        return self.k_fractions if kind == "fraction" else self.k_per36

    def default_k(self, kind: Kind) -> float:
        grid = self.k_grid(kind)
        return grid[len(grid) // 2]


@dataclass(frozen=True)
class ChannelParams:
    """Per-channel candidate parameters selected on the fit cohorts only."""

    channel: str
    half_life_days: float | None  # None = no decay (career sums)
    k: float
    fit_rows: int
    fit_nll_per_unit: float | None


@dataclass(frozen=True)
class FitOutcome:
    params: dict[str, ChannelParams]
    age_factors: dict[tuple[str, str], float]
    age_factor_evidence: dict[tuple[str, str], dict[str, float]]
    fit_targets: dict[str, int]
    fit_cold_rows: dict[str, int]
    # Veteran aging factors fitted on the same earlier cohorts, relative to
    # each player's own career rate. Descriptive retrospective proxy only:
    # never applied at any origin (snapshot has no veteran-age input), and
    # the proxy itself is origin-inadmissible in the historical pins.
    veteran_age_factors: dict[tuple[str, str], float] = field(default_factory=dict)
    veteran_age_factor_evidence: dict[tuple[str, str], dict[str, float]] = field(
        default_factory=dict
    )


def default_params(config: SkillsConfig | None = None) -> dict[str, ChannelParams]:
    cfg = config or SkillsConfig()
    return {c.name: ChannelParams(c.name, 90.0, cfg.default_k(c.kind), 0, None) for c in CHANNELS}


@dataclass(frozen=True, slots=True)
class PlayerZoneCounts:
    """Chart attempts/makes by zone for one player-game (known outcomes only)."""

    rim_att: int = 0
    mid_att: int = 0
    three_att: int = 0
    unknown_att: int = 0
    rim_made: int = 0
    mid_made: int = 0
    three_made: int = 0

    @property
    def known_zone_att(self) -> int:
        return self.rim_att + self.mid_att + self.three_att


@dataclass(frozen=True, slots=True)
class PlayerGame:
    """One regular-season player-game: box appearance plus optional chart zones.

    ``observed_date`` is None in the historical pins, where the played date
    is the retrospective proxy for observation; eligibility then requires
    the played date strictly before the origin (labelled, never witnessed).
    """

    appearance: Appearance
    zones: PlayerZoneCounts | None = None
    observed_date: date | None = None

    def __post_init__(self) -> None:
        if self.appearance.season_type != "regular" or self.appearance.game_id[:3] != "002":
            raise ValueError(f"player game must be regular season 002: {self.appearance.key}")

    @property
    def effective_observed_date(self) -> date:
        return self.observed_date or self.game_date

    @property
    def game_id(self) -> str:
        return self.appearance.game_id

    @property
    def player_id(self) -> str:
        return self.appearance.player_id

    @property
    def team_id(self) -> str:
        return self.appearance.team_id

    @property
    def game_date(self) -> date:
        return self.appearance.game_date

    @property
    def season_start_year(self) -> int:
        return season_start_year(self.appearance.game_id)


def channel_observation(spec: ChannelSpec, game: PlayerGame) -> tuple[float, float] | None:
    """(numerator, exposure_units) for one channel, or None if a component is missing.

    Exposure units are attempts (fractions) or 36-minute units (per-36), so
    ``rate = numerator / exposure_units`` in both kinds.
    """
    if spec.box_code is not None:
        feature = FEATURE_BY_CODE[spec.box_code]
        numerator = feature.numerator(game.appearance)
        denominator = feature.denominator(game.appearance)
        if numerator is None or denominator is None:
            return None
        return float(numerator), denominator / feature.scale
    zones = game.zones
    if zones is None:
        return None
    if spec.zone == "rim_pct":
        return float(zones.rim_made), float(zones.rim_att)
    if spec.zone == "midrange_pct":
        return float(zones.mid_made), float(zones.mid_att)
    if spec.zone == "rim_share":
        return float(zones.rim_att), float(zones.known_zone_att)
    if spec.zone == "midrange_share":
        return float(zones.mid_att), float(zones.known_zone_att)
    raise ValueError(f"unknown zone channel: {spec.zone!r}")


def channel_rate(spec: ChannelSpec, game: PlayerGame) -> float | None:
    observed = channel_observation(spec, game)
    if observed is None or observed[1] <= 0:
        return None
    return observed[0] / observed[1]


def binomial_poisson_nll(kind: Kind, numerator: float, exposure: float, rate: float) -> float:
    """Total NLL of realized counts under a rate (mirrors skill_history.loss_terms)."""
    if kind == "fraction":
        p = min(max(rate, LOSS_EPSILON), 1.0 - LOSS_EPSILON)
        return -(numerator * math.log(p) + (exposure - numerator) * math.log1p(-p))
    mean = max(rate, LOSS_EPSILON) * exposure
    return mean - numerator * math.log(mean)


# --- age attributes (strict vs retrospective proxy) -----------------------------


def age_band(age: float | None) -> str:
    if age is None:
        return "missing"
    if age < 22.0:
        return "under_22"
    if age < 26.0:
        return "22_25"
    if age < 30.0:
        return "26_29"
    if age < 34.0:
        return "30_33"
    return "34_plus"


AGE_BANDS = ("under_22", "22_25", "26_29", "30_33", "34_plus", "missing")


def _player_int(player_id: str) -> int | None:
    try:
        value = int(player_id)
    except ValueError:
        return None
    return value if value > 0 else None


def age_attributes(
    ages: Mapping[int, AgeRecord] | None,
    player_id: str,
    origin: date,
) -> tuple[float | None, float | None, str]:
    """(proxy_years, strict_years, status). Strict refuses captures after the origin."""
    pid = _player_int(player_id)
    if not ages or pid is None or pid not in ages:
        return None, None, "missing_attribute"
    record = ages[pid]
    if record.status != "verified" or record.birth_date is None:
        return None, None, f"missing_attribute_{record.status}"
    proxy = (origin - record.birth_date).days / 365.25
    if origin <= record.birth_date:
        return None, None, "invalid_age_date"
    try:
        strict = age_at_origin(ages, pid, eastern_origin(origin), strict=True)
    except Exception:
        strict = None
    return proxy, strict, "verified_retrospective_capture_bound"


def absence_bucket(days_since_last: int | None) -> str:
    if days_since_last is None:
        return "no_prior_appearance"
    if days_since_last <= 7:
        return "0_7_days"
    if days_since_last <= 21:
        return "8_21_days"
    if days_since_last <= 60:
        return "22_60_days"
    return "over_60_days"


# --- state dataclasses ----------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ArmState:
    name: str
    rate: float | None
    sd: float | None
    lo90: float | None
    hi90: float | None
    exposure_units: float
    fallback: bool


@dataclass(frozen=True, slots=True)
class ChannelState:
    channel: str
    kind: Kind
    arms: tuple[ArmState, ...]
    career_exposure_units: float
    covered_games: int
    league_rate: float | None

    def arm(self, name: str) -> ArmState:
        for item in self.arms:
            if item.name == name:
                return item
        raise KeyError(name)


@dataclass(frozen=True, slots=True)
class PlayerDailyState:
    player_id: str
    origin_date: date
    cutoff_utc: datetime
    season_start_year: int
    evidence_label: str
    time_basis: str
    in_prior_evidence_universe: bool
    prior_appearances: int
    channels_with_covered_history: int
    last_prior_team_id: str | None
    prior_team_ids: tuple[str, ...]
    days_since_last_appearance: int | None
    absence_proxy: str
    injury_return_status: str
    age_years_proxy: float | None
    age_years_strict: float | None
    age_status: str
    age_band_proxy: str
    role_change: str | None  # frozen reason string, or None
    team_id_query: str | None
    team_change_since_last_prior: bool | None
    channels: tuple[ChannelState, ...]

    def channel(self, name: str) -> ChannelState:
        for item in self.channels:
            if item.channel == name:
                return item
        raise KeyError(name)


@dataclass(frozen=True, slots=True)
class ScoredTarget:
    game: PlayerGame
    state: PlayerDailyState

    @property
    def debut(self) -> bool:
        return self.state.prior_appearances == 0

    @property
    def team_change(self) -> bool | None:
        return self.state.team_change_since_last_prior


# --- walk-forward engine --------------------------------------------------------


@dataclass
class _ChanAcc:
    career_num: float = 0.0
    career_exp: float = 0.0
    # Eligible running sums per season (only rows added under the clock):
    # season_to_date and prior_season both read from here, so a delayed
    # prior-season revision cannot leak in before its observed date.
    by_season: dict[int, list[float]] = field(default_factory=dict)
    last10_num: float = 0.0
    last10_exp: float = 0.0
    covered: int = 0
    last_covered_ord: int | None = None
    decayed: dict[float, list[float]] = field(default_factory=dict)  # hl -> [num, exp_units]
    recent: deque[tuple[float, float]] = field(default_factory=lambda: deque(maxlen=10))

    def add(
        self, obs: tuple[float, float], day: date, season: int, half_lives: tuple[float, ...]
    ) -> None:
        numerator, exposure = obs
        self.career_num += numerator
        self.career_exp += exposure
        season_cell = self.by_season.setdefault(season, [0.0, 0.0])
        season_cell[0] += numerator
        season_cell[1] += exposure
        self.covered += 1
        ordinal = day.toordinal()
        # Delayed revisions (observed late, played earlier than the latest
        # covered game) must not move recency state backwards: their decay
        # weight is computed in the latest-date frame, and they never enter
        # the last-10 window or move last_covered_ord backwards.
        delayed = self.last_covered_ord is not None and ordinal < self.last_covered_ord
        for hl in half_lives:
            cell = self.decayed.setdefault(hl, [0.0, 0.0])
            if delayed:
                assert self.last_covered_ord is not None
                weight = 0.5 ** ((self.last_covered_ord - ordinal) / hl)
                cell[0] += numerator * weight
                cell[1] += exposure * weight
            elif self.last_covered_ord is not None:
                factor = 0.5 ** ((ordinal - self.last_covered_ord) / hl)
                cell[0] = cell[0] * factor + numerator
                cell[1] = cell[1] * factor + exposure
            else:
                cell[0] += numerator
                cell[1] += exposure
        if not delayed:
            self.last_covered_ord = ordinal
            if len(self.recent) == self.recent.maxlen:
                old_num, old_exp = self.recent[0]
                self.last10_num -= old_num
                self.last10_exp -= old_exp
            self.recent.append(obs)
            self.last10_num += numerator
            self.last10_exp += exposure

    def decayed_at(self, hl: float, origin: date) -> tuple[float, float]:
        cell = self.decayed.get(hl)
        if cell is None or self.last_covered_ord is None:
            return 0.0, 0.0
        factor = 0.5 ** ((origin.toordinal() - self.last_covered_ord) / hl)
        return cell[0] * factor, cell[1] * factor


@dataclass
class _PlayerAcc:
    channels: dict[str, _ChanAcc] = field(default_factory=dict)
    appearances: int = 0
    seasons_seen: set[int] = field(default_factory=set)
    last_date: date | None = None
    last_team: str | None = None
    teams: Counter[str] = field(default_factory=Counter)
    minutes_recent: deque[int] = field(default_factory=lambda: deque(maxlen=10))
    minutes_recent_sum: int = 0
    minutes_by_season: dict[int, list[int]] = field(default_factory=dict)  # season -> [ms, apps]


@dataclass(frozen=True)
class _RawChannel:
    career: tuple[float, float]
    season: tuple[float, float]
    prior_season: tuple[float, float]
    last10: tuple[float, float]
    decayed: dict[float | None, tuple[float, float]]  # None key = career (no decay)
    covered_games: int
    league_prior_rate: float | None
    league_expanding_rate: float | None


class WalkEngine:
    """Incremental strictly-prior accumulators over regular-season player games."""

    def __init__(
        self,
        rows: Sequence[PlayerGame],
        config: SkillsConfig | None = None,
    ) -> None:
        self.config = config or SkillsConfig()
        self.rows = sorted(rows, key=lambda r: (r.game_date, r.game_id, r.player_id))
        self.players: dict[str, _PlayerAcc] = {}
        self.league_expanding: dict[str, list[float]] = {c.name: [0.0, 0.0] for c in CHANNELS}
        self.league_season: dict[tuple[int, str], list[float]] = defaultdict(lambda: [0.0, 0.0])
        # Prior-season sums are eligible running sums (per-player by_season
        # cells, league_season cells, minutes_by_season), accumulated only
        # when a row passes the clock in advance_to. A delayed prior-season
        # revision therefore enters no earlier state, in any season.
        self._added = 0
        self._advanced_through: date | None = None
        self._by_eligibility = sorted(
            self.rows,
            key=lambda r: (max(r.game_date, r.effective_observed_date), r.game_date),
        )

    def advance_to(self, origin: date) -> None:
        """Add every row whose played and observed dates are strictly before origin.

        Monotonic: advancing to an earlier date than a previous advance is
        refused, because rows added for the later origin cannot be removed.
        """
        if self._advanced_through is not None and origin < self._advanced_through:
            raise ValueError(
                f"backward advance refused: engine is at {self._advanced_through}, "
                f"cannot rewind to {origin}"
            )
        while self._added < len(self._by_eligibility):
            row = self._by_eligibility[self._added]
            if not (row.game_date < origin and row.effective_observed_date < origin):
                break
            self._add(row)
            self._added += 1
        self._advanced_through = origin

    def _add(self, row: PlayerGame) -> None:
        acc = self.players.setdefault(row.player_id, _PlayerAcc())
        acc.appearances += 1
        acc.seasons_seen.add(row.season_start_year)
        # Latest-by-played-date metadata never moves backwards on a delayed
        # revision arriving after later games.
        is_newer = acc.last_date is None or row.game_date >= acc.last_date
        if is_newer:
            acc.last_date = row.game_date
            acc.last_team = row.team_id
            if len(acc.minutes_recent) == acc.minutes_recent.maxlen:
                acc.minutes_recent_sum -= acc.minutes_recent[0]
            acc.minutes_recent.append(row.appearance.minutes_ms)
            acc.minutes_recent_sum += row.appearance.minutes_ms
        acc.teams[row.team_id] += 1
        season = row.season_start_year
        minutes_cell = acc.minutes_by_season.setdefault(season, [0, 0])
        minutes_cell[0] += row.appearance.minutes_ms
        minutes_cell[1] += 1
        for spec in CHANNELS:
            obs = channel_observation(spec, row)
            # Apply one opportunity rule to player and league histories.
            # Keep the appearance above, but do not evict a covered game
            # from last_10 when this channel had no exposure.
            if obs is None or obs[1] <= 0:
                continue
            chan = acc.channels.setdefault(spec.name, _ChanAcc())
            chan.add(obs, row.game_date, season, self.config.half_lives_days)
            lg = self.league_expanding[spec.name]
            lg[0] += obs[0]
            lg[1] += obs[1]
            sg = self.league_season[(season, spec.name)]
            sg[0] += obs[0]
            sg[1] += obs[1]

    def universe(self, origin: date, season: int) -> list[str]:
        """Players with prior evidence in the current or immediately prior season."""
        return sorted(
            pid
            for pid, acc in self.players.items()
            if acc.appearances > 0
            and (season in acc.seasons_seen or season - 1 in acc.seasons_seen)
        )

    def raw_channel(
        self, player_id: str, spec: ChannelSpec, origin: date, season: int
    ) -> _RawChannel:
        acc = self.players.get(player_id)
        chan = acc.channels.get(spec.name) if acc else None
        decayed: dict[float | None, tuple[float, float]]
        if chan is None:
            career = season_tot = last10 = (0.0, 0.0)
            decayed = {hl: (0.0, 0.0) for hl in self.config.half_lives_days}
            covered = 0
        else:
            career = (chan.career_num, chan.career_exp)
            season_cell = chan.by_season.get(season)
            season_tot = (season_cell[0], season_cell[1]) if season_cell is not None else (0.0, 0.0)
            last10 = (chan.last10_num, chan.last10_exp)
            decayed = {hl: chan.decayed_at(hl, origin) for hl in self.config.half_lives_days}
            covered = chan.covered
        decayed[None] = career
        prior_cell = chan.by_season.get(season - 1) if chan is not None else None
        prior = (prior_cell[0], prior_cell[1]) if prior_cell is not None else (0.0, 0.0)
        # Lagged league prior: current-season league, else prior-season league,
        # else expanding league.
        league_rate: float | None = None
        season_league = self.league_season.get((season, spec.name))
        if season_league is not None and season_league[1] > 0:
            league_rate = season_league[0] / season_league[1]
        else:
            prior_league = self.league_season.get((season - 1, spec.name))
            if prior_league is not None and prior_league[1] > 0:
                league_rate = prior_league[0] / prior_league[1]
            else:
                exp_cell = self.league_expanding[spec.name]
                if exp_cell[1] > 0:
                    league_rate = exp_cell[0] / exp_cell[1]
        exp_cell = self.league_expanding[spec.name]
        expanding_rate = exp_cell[0] / exp_cell[1] if exp_cell[1] > 0 else None
        return _RawChannel(
            career=career,
            season=season_tot,
            prior_season=prior,
            last10=last10,
            decayed=decayed,
            covered_games=covered,
            league_prior_rate=league_rate,
            league_expanding_rate=expanding_rate,
        )

    def role_change_reason(self, player_id: str, season: int) -> str | None:
        # Prior evidence only. The query/target team never enters a forecast:
        # team change is a scorer-side slice label, not a forecast input.
        acc = self.players.get(player_id)
        if acc is None or acc.appearances == 0:
            return None
        cfg = self.config
        if len(acc.minutes_recent) >= cfg.min_role_appearances:
            prior_minutes = acc.minutes_by_season.get(season - 1)
            if prior_minutes is not None and prior_minutes[1] >= cfg.min_role_appearances:
                prior_mean = prior_minutes[0] / prior_minutes[1]
                recent_mean = acc.minutes_recent_sum / len(acc.minutes_recent)
                if prior_mean > 0:
                    ratio = recent_mean / prior_mean
                    if ratio < cfg.role_ratio_low or ratio > cfg.role_ratio_high:
                        return "minutes_role_changed_vs_prior_season"
        return None

    def snapshot(
        self,
        player_id: str,
        origin: date,
        season: int,
        params: Mapping[str, ChannelParams],
        *,
        ages: Mapping[int, AgeRecord] | None = None,
        age_factors: Mapping[tuple[str, str], float] | None = None,
        team_id_query: str | None = None,
    ) -> PlayerDailyState:
        # Advance (monotonic; refuses an origin earlier than any previous
        # advance) so the snapshot can never include rows ineligible at it.
        self.advance_to(origin)
        cfg = self.config
        acc = self.players.get(player_id)
        appearances = acc.appearances if acc else 0
        in_universe = bool(
            acc is not None
            and appearances > 0
            and (season in acc.seasons_seen or season - 1 in acc.seasons_seen)
        )
        proxy_age, strict_age, age_status = age_attributes(ages, player_id, origin)
        days_since = (
            (origin - acc.last_date).days if acc is not None and acc.last_date is not None else None
        )
        role = self.role_change_reason(player_id, season)
        # team_id_query labels the retrospective trade slice only; it must
        # not influence any arm rate, sd or interval above or below.
        team_change: bool | None = None
        if team_id_query is not None and acc is not None and acc.last_team is not None:
            team_change = acc.last_team != team_id_query
        band = age_band(proxy_age)
        channels: list[ChannelState] = []
        for spec in CHANNELS:
            raw = self.raw_channel(player_id, spec, origin, season)
            param = params.get(spec.name) or default_params(cfg)[spec.name]
            prior_rate = raw.league_prior_rate
            # Cold-start age prior: only with a strict age at this origin.
            if (
                strict_age is not None
                and age_factors
                and raw.career[1] <= 0
                and prior_rate is not None
            ):
                factor = age_factors.get((spec.name, age_band(strict_age)), 1.0)
                if spec.kind == "fraction":
                    prior_rate = min(max(prior_rate * factor, 0.0), 1.0)
                else:
                    prior_rate = max(prior_rate * factor, 0.0)
            inflate = cfg.role_sd_inflation if role is not None else 1.0
            if param.half_life_days not in raw.decayed:
                raise ValueError(f"Unsupported half-life for {spec.name}: {param.half_life_days}")
            cand_num, cand_exp = raw.decayed[param.half_life_days]
            arms = (
                _shrunk_arm(
                    "candidate_decay_shrunk",
                    spec,
                    cand_num,
                    cand_exp,
                    prior_rate,
                    param.k,
                    cfg,
                    inflate,
                ),
                _raw_arm("prior_season", spec, raw.prior_season, prior_rate, cfg, inflate),
                _raw_arm("season_to_date", spec, raw.season, prior_rate, cfg, inflate),
                _raw_arm("career", spec, raw.career, prior_rate, cfg, inflate),
                _shrunk_arm(
                    "career_shrunk",
                    spec,
                    raw.career[0],
                    raw.career[1],
                    prior_rate,
                    param.k,
                    cfg,
                    inflate,
                ),
                _raw_arm("last_10", spec, raw.last10, prior_rate, cfg, inflate),
                _league_arm(spec, prior_rate, raw.league_expanding_rate, cfg),
            )
            if tuple(a.name for a in arms) != ARM_ORDER:
                raise AssertionError("arm order invariant violated")
            channels.append(
                ChannelState(
                    channel=spec.name,
                    kind=spec.kind,
                    arms=arms,
                    career_exposure_units=raw.career[1],
                    covered_games=raw.covered_games,
                    league_rate=raw.league_prior_rate,
                )
            )
        return PlayerDailyState(
            player_id=player_id,
            origin_date=origin,
            cutoff_utc=eastern_origin(origin),
            season_start_year=season,
            evidence_label=EVIDENCE_LABEL,
            time_basis=TIME_BASIS,
            in_prior_evidence_universe=in_universe,
            prior_appearances=appearances,
            channels_with_covered_history=sum(1 for c in channels if c.covered_games > 0),
            last_prior_team_id=acc.last_team if acc else None,
            prior_team_ids=tuple(sorted(acc.teams)) if acc else (),
            days_since_last_appearance=days_since,
            absence_proxy=absence_bucket(days_since),
            injury_return_status=INJURY_UNAVAILABLE,
            age_years_proxy=proxy_age,
            age_years_strict=strict_age,
            age_status=age_status,
            age_band_proxy=band,
            role_change=role,
            team_id_query=team_id_query,
            team_change_since_last_prior=team_change,
            channels=tuple(channels),
        )


def _interval(kind: Kind, rate: float, sd: float) -> tuple[float, float]:
    lo = rate - Z90 * sd
    hi = rate + Z90 * sd
    if kind == "fraction":
        return min(max(lo, 0.0), 1.0), min(max(hi, 0.0), 1.0)
    return max(lo, 0.0), hi


def _sd_from_counts(kind: Kind, eff_num: float, eff_exp: float, inflate: float) -> float | None:
    if eff_exp <= 0:
        return None
    if kind == "fraction":
        alpha = max(eff_num, 1e-9)
        beta = max(eff_exp - eff_num, 1e-9)
        total = alpha + beta
        sd = math.sqrt(alpha * beta / (total * total * (total + 1.0)))
    else:
        shape = max(eff_num, 1e-9)
        sd = math.sqrt(shape) / eff_exp
    return sd * inflate


def _shrunk_arm(
    name: str,
    spec: ChannelSpec,
    numerator: float,
    exposure: float,
    prior_rate: float | None,
    k: float,
    config: SkillsConfig,
    inflate: float,
) -> ArmState:
    if prior_rate is None:
        return ArmState(name, None, None, None, None, exposure, True)
    eff_num = numerator + k * prior_rate
    eff_exp = exposure + k
    rate = eff_num / eff_exp if eff_exp > 0 else prior_rate
    if spec.kind == "fraction":
        rate = min(max(rate, 0.0), 1.0)
    sd = _sd_from_counts(spec.kind, eff_num, eff_exp, inflate)
    lo, hi = _interval(spec.kind, rate, sd) if sd is not None else (None, None)
    return ArmState(name, rate, sd, lo, hi, exposure, exposure <= 0 and numerator <= 0)


def _raw_arm(
    name: str,
    spec: ChannelSpec,
    sums: tuple[float, float],
    prior_rate: float | None,
    config: SkillsConfig,
    inflate: float,
) -> ArmState:
    numerator, exposure = sums
    if exposure > 0:
        rate = numerator / exposure
        if spec.kind == "fraction":
            rate = min(max(rate, 0.0), 1.0)
            # Jeffreys-smoothed counts for the sd; the raw rate is the estimate.
            sd = _sd_from_counts(spec.kind, numerator + 0.5, exposure + 1.0, inflate)
        else:
            sd = _sd_from_counts(spec.kind, numerator + 0.5, exposure, inflate)
        lo, hi = _interval(spec.kind, rate, sd) if sd is not None else (None, None)
        return ArmState(name, rate, sd, lo, hi, exposure, False)
    # No supported exposure: fall back to the lagged league prior with the
    # default pseudo-exposure, flagged as a fallback (never a fake zero).
    return _shrunk_arm(
        name, spec, 0.0, 0.0, prior_rate, config.default_k(spec.kind), config, inflate
    )


def _league_arm(
    spec: ChannelSpec,
    prior_rate: float | None,
    expanding_rate: float | None,
    config: SkillsConfig,
) -> ArmState:
    rate = prior_rate if prior_rate is not None else expanding_rate
    if rate is None:
        return ArmState("league_lagged", None, None, None, None, 0.0, True)
    k = config.default_k(spec.kind)
    sd = _sd_from_counts(spec.kind, k * rate, k, 1.0)
    lo, hi = _interval(spec.kind, rate, sd) if sd is not None else (None, None)
    return ArmState("league_lagged", rate, sd, lo, hi, 0.0, False)


def build_daily_states(
    rows: Sequence[PlayerGame],
    origin: date,
    season: int,
    player_ids: Sequence[str] | None = None,
    *,
    params: Mapping[str, ChannelParams] | None = None,
    ages: Mapping[int, AgeRecord] | None = None,
    age_factors: Mapping[tuple[str, str], float] | None = None,
    team_by_player: Mapping[str, str] | None = None,
    config: SkillsConfig | None = None,
) -> list[PlayerDailyState]:
    """Daily states at ``origin`` for ``player_ids`` (default: prior-evidence universe)."""
    cfg = config or SkillsConfig()
    engine = WalkEngine(rows, cfg)
    engine.advance_to(origin)
    players = list(player_ids) if player_ids is not None else engine.universe(origin, season)
    chosen = params or default_params(cfg)
    out = []
    for pid in players:
        team = team_by_player.get(pid) if team_by_player else None
        out.append(
            engine.snapshot(
                pid, origin, season, chosen, ages=ages, age_factors=age_factors, team_id_query=team
            )
        )
    return out


SELECTION_LABEL_SELECTED = "selected_by_dev_pooled_2021_22_and_2022_23_before_2023_07_01"
SELECTION_LABEL_PROVISIONAL = "unselected_candidate_provisional_no_post_dev_selection_at_origin"


def season_of_date(day: date) -> int:
    """Season start year containing a date (July starts the next season)."""
    return day.year if day.month >= 7 else day.year - 1


def arm_from_recommendation(recommendation: str) -> str:
    """Map a selection-table recommendation string to an arm name."""
    if recommendation == "candidate_decay_shrunk":
        return "candidate_decay_shrunk"
    if recommendation == "keep_simpler_prior_season":
        return "prior_season"
    if recommendation.startswith("simpler_"):
        arm = recommendation[len("simpler_") :]
        if arm in ARM_ORDER:
            return arm
    return "candidate_decay_shrunk"


def build_pregame_daily_export(
    rows: Sequence[PlayerGame],
    origin: date,
    *,
    season: int | None = None,
    params: Mapping[str, ChannelParams] | None = None,
    ages: Mapping[int, AgeRecord] | None = None,
    age_factors: Mapping[tuple[str, str], float] | None = None,
    selection: Mapping[str, str] | None = None,
    uncertainty_status: Mapping[str, str] | None = None,
    selection_cutoff: date = SELECTION_CUTOFF,
    config: SkillsConfig | None = None,
) -> tuple[list[PlayerDailyState], dict[str, str], dict[str, str], str]:
    """True pregame daily states for ALL prior-evidence players at ``origin``.

    The roster is ``WalkEngine.universe`` at the origin -- prior evidence
    only, with no realized team or game (``team_id_query=None`` on every
    state). Every state carries all arms; ``selection`` maps each channel
    to its selected arm for the published selected rate/SD. Selection is
    dev-derived (2021--22 and 2022--23 outcomes, all before
    ``selection_cutoff``) and is refused at earlier origins, where the
    candidate is published provisionally and labelled as unselected.
    Callers must pass ``params`` fitted strictly before ``origin``.

    ``uncertainty_status`` maps each channel to its downstream uncertainty
    status (from the dev-only selection table). It is likewise refused
    before ``selection_cutoff``: at earlier origins every channel is
    published with ``no_certification_pre_cutoff`` so downstream consumers
    can withhold the intervals by status alone. A supplied map with
    missing channels fills those with an explicit withheld status.
    """
    if (selection is not None or uncertainty_status is not None) and origin < selection_cutoff:
        raise ValueError(
            f"dev selection is inadmissible at origin {origin} before cutoff "
            f"{selection_cutoff}; pass selection=None for the provisional candidate"
        )
    cfg = config or SkillsConfig()
    season_year = season if season is not None else season_of_date(origin)
    engine = WalkEngine(rows, cfg)
    engine.advance_to(origin)
    players = engine.universe(origin, season_year)
    chosen = params or default_params(cfg)
    states = [
        engine.snapshot(
            pid,
            origin,
            season_year,
            chosen,
            ages=ages,
            age_factors=age_factors,
            team_id_query=None,
        )
        for pid in players
    ]
    if selection is not None:
        selected: dict[str, str] = {}
        for spec in CHANNELS:
            arm = selection.get(spec.name, "candidate_decay_shrunk")
            if arm not in ARM_ORDER:
                raise ValueError(f"unknown selected arm {arm!r} for channel {spec.name}")
            selected[spec.name] = arm
        if uncertainty_status is not None:
            uncertainty = {
                spec.name: uncertainty_status.get(spec.name, UNCERTAINTY_WITHHELD)
                for spec in CHANNELS
            }
        else:
            uncertainty = {spec.name: UNCERTAINTY_WITHHELD for spec in CHANNELS}
        return states, selected, uncertainty, SELECTION_LABEL_SELECTED
    provisional = {spec.name: "candidate_decay_shrunk" for spec in CHANNELS}
    uncertainty_pre = {spec.name: UNCERTAINTY_NO_CERTIFICATION_PRE_CUTOFF for spec in CHANNELS}
    return states, provisional, uncertainty_pre, SELECTION_LABEL_PROVISIONAL


def iter_walk_evaluations(
    rows: Sequence[PlayerGame],
    params: Mapping[str, ChannelParams],
    *,
    ages: Mapping[int, AgeRecord] | None = None,
    age_factors: Mapping[tuple[str, str], float] | None = None,
    eval_seasons: Sequence[int] | None = None,
    config: SkillsConfig | None = None,
) -> Iterator[ScoredTarget]:
    """Yield chronological next-game states one at a time (bounded memory)."""
    cfg = config or SkillsConfig()
    wanted = set(eval_seasons) if eval_seasons is not None else None
    engine = WalkEngine(rows, cfg)
    by_date: dict[date, list[PlayerGame]] = defaultdict(list)
    for row in engine.rows:
        if wanted is None or row.season_start_year in wanted:
            by_date[row.game_date].append(row)
    for day in sorted(by_date):
        engine.advance_to(day)
        for row in sorted(by_date[day], key=lambda r: (r.game_id, r.player_id)):
            state = engine.snapshot(
                row.player_id,
                day,
                row.season_start_year,
                params,
                ages=ages,
                age_factors=age_factors,
                team_id_query=row.team_id,
            )
            yield ScoredTarget(row, state)


def walk_evaluations(
    rows: Sequence[PlayerGame],
    params: Mapping[str, ChannelParams],
    *,
    ages: Mapping[int, AgeRecord] | None = None,
    age_factors: Mapping[tuple[str, str], float] | None = None,
    eval_seasons: Sequence[int] | None = None,
    config: SkillsConfig | None = None,
) -> list[ScoredTarget]:
    """Chronological next-game states for every regular-season target in eval seasons."""
    return list(
        iter_walk_evaluations(
            rows,
            params,
            ages=ages,
            age_factors=age_factors,
            eval_seasons=eval_seasons,
            config=config,
        )
    )


# --- earlier-cohort fitting -----------------------------------------------------


def fit_params(
    rows: Sequence[PlayerGame],
    *,
    ages: Mapping[int, AgeRecord] | None = None,
    config: SkillsConfig | None = None,
) -> FitOutcome:
    """Select per-channel (half-life, k) and age priors on fit seasons only.

    Rookie (cold) age factors are fitted here and applied only with a
    strict age at the origin. Veteran aging factors -- each player's
    observed rate relative to their own career-to-date rate, by
    retrospective proxy age band -- are fitted alongside as a descriptive
    proxy on the same strictly-earlier cohorts. They are never applied at
    any origin: proxy age is origin-inadmissible in the historical pins,
    and the no-age fallback (factor 1.0) is what any origin without a
    strict age correctly uses.
    """
    cfg = config or SkillsConfig()
    engine = WalkEngine(rows, cfg)
    totals: dict[tuple[str, Kind, float | None, float], list[float]] = defaultdict(
        lambda: [0.0, 0.0, 0.0]
    )
    cold_num: dict[tuple[str, str], float] = defaultdict(float)
    cold_expected: dict[tuple[str, str], float] = defaultdict(float)
    veteran_num: dict[tuple[str, str], float] = defaultdict(float)
    veteran_expected: dict[tuple[str, str], float] = defaultdict(float)
    fit_targets: Counter[str] = Counter()
    cold_rows: Counter[str] = Counter()
    by_date: dict[date, list[PlayerGame]] = defaultdict(list)
    for row in engine.rows:
        if row.season_start_year in cfg.fit_seasons:
            by_date[row.game_date].append(row)
    half_lives: list[float | None] = [None, *cfg.half_lives_days]
    for day in sorted(by_date):
        engine.advance_to(day)
        for row in by_date[day]:
            season = row.season_start_year
            proxy_age, _strict, _status = age_attributes(ages, row.player_id, day)
            band = age_band(proxy_age)
            for spec in CHANNELS:
                obs = channel_observation(spec, row)
                if obs is None or obs[1] <= 0 or obs[0] < 0:
                    continue
                if spec.kind == "fraction" and obs[0] > obs[1] + 1e-9:
                    continue
                raw = engine.raw_channel(row.player_id, spec, day, season)
                league = raw.league_prior_rate
                if league is None:
                    continue
                fit_targets[spec.name] += 1
                cold = raw.career[1] <= 0
                if cold:
                    cold_rows[spec.name] += 1
                    cold_num[(spec.name, band)] += obs[0]
                    cold_expected[(spec.name, band)] += league * obs[1]
                else:
                    # Veteran aging (descriptive): expected under the
                    # player's own strictly-prior career rate for the channel.
                    veteran_num[(spec.name, band)] += obs[0]
                    veteran_expected[(spec.name, band)] += (raw.career[0] / raw.career[1]) * obs[1]
                if raw.career[1] <= 0:
                    continue  # uninformative for (half-life, k) selection
                for hl in half_lives:
                    base_num, base_exp = raw.decayed.get(hl, (0.0, 0.0))
                    for k in cfg.k_grid(spec.kind):
                        rate = (base_num + k * league) / (base_exp + k)
                        nll = binomial_poisson_nll(spec.kind, obs[0], obs[1], rate)
                        cell = totals[(spec.name, spec.kind, hl, k)]
                        cell[0] += nll
                        cell[1] += obs[1]
                        cell[2] += 1.0
    params: dict[str, ChannelParams] = {}
    for spec in CHANNELS:
        best: tuple[float, float | None, float, int] | None = None
        for hl in half_lives:
            for k in cfg.k_grid(spec.kind):
                found = totals.get((spec.name, spec.kind, hl, k))
                if found is None or found[1] <= 0:
                    continue
                loss = found[0] / found[1]
                candidate = (loss, hl, k, int(found[2]))
                if best is None or loss < best[0] - 1e-12:
                    best = candidate
        if best is None:
            params[spec.name] = ChannelParams(spec.name, 90.0, cfg.default_k(spec.kind), 0, None)
        else:
            params[spec.name] = ChannelParams(spec.name, best[1], best[2], best[3], best[0])
    age_factors: dict[tuple[str, str], float] = {}
    evidence: dict[tuple[str, str], dict[str, float]] = {}
    for spec in CHANNELS:
        for band in AGE_BANDS:
            num = cold_num.get((spec.name, band), 0.0)
            expected = cold_expected.get((spec.name, band), 0.0)
            evidence[(spec.name, band)] = {"events": num, "expected_events": expected}
            if expected >= cfg.age_factor_min_expected:
                factor = (num + cfg.age_factor_prior_events) / (
                    expected + cfg.age_factor_prior_events
                )
                age_factors[(spec.name, band)] = min(
                    max(factor, cfg.age_factor_clip[0]), cfg.age_factor_clip[1]
                )
            else:
                age_factors[(spec.name, band)] = 1.0
    veteran_factors: dict[tuple[str, str], float] = {}
    veteran_evidence: dict[tuple[str, str], dict[str, float]] = {}
    for spec in CHANNELS:
        for band in AGE_BANDS:
            num = veteran_num.get((spec.name, band), 0.0)
            expected = veteran_expected.get((spec.name, band), 0.0)
            veteran_evidence[(spec.name, band)] = {"events": num, "expected_events": expected}
            if expected >= cfg.age_factor_min_expected:
                factor = (num + cfg.age_factor_prior_events) / (
                    expected + cfg.age_factor_prior_events
                )
                veteran_factors[(spec.name, band)] = min(
                    max(factor, cfg.age_factor_clip[0]), cfg.age_factor_clip[1]
                )
            else:
                veteran_factors[(spec.name, band)] = 1.0
    return FitOutcome(
        params=params,
        age_factors=age_factors,
        age_factor_evidence=evidence,
        fit_targets=dict(fit_targets),
        fit_cold_rows=dict(cold_rows),
        veteran_age_factors=veteran_factors,
        veteran_age_factor_evidence=veteran_evidence,
    )


# --- scoring --------------------------------------------------------------------


def _slice_of(season: int) -> list[str]:
    return [name for name, seasons in SLICES if season in seasons]


def _history_bucket(covered: int) -> str:
    if covered == 0:
        return "cold_0"
    if covered < 5:
        return "1_4"
    if covered < 20:
        return "5_19"
    return "20_plus"


def history_bucket(covered: int) -> str:
    return _history_bucket(covered)


@dataclass
class _ArmTotals:
    n: int = 0
    exposure: float = 0.0
    nll: float = 0.0
    abs_err: float = 0.0
    wse: float = 0.0
    talent_covered: int = 0
    predictive_covered: int = 0
    fallbacks: int = 0

    def record(self) -> dict[str, Any]:
        return {
            "rows": self.n,
            "exposure_units": self.exposure,
            "nll_per_unit": self.nll / self.exposure if self.exposure > 0 else None,
            "mae_rate": self.abs_err / self.n if self.n else None,
            "weighted_mse_rate": self.wse / self.exposure if self.exposure > 0 else None,
            "talent_interval90_coverage": self.talent_covered / self.n if self.n else None,
            "predictive_interval90_coverage": (
                self.predictive_covered / self.n if self.n else None
            ),
            "fallbacks": self.fallbacks,
        }


def _bootstrap_ci_from_sums(
    cluster_sums: Sequence[float],
    cluster_counts: Sequence[float],
    *,
    draws: int,
    seed: int,
) -> list[float] | None:
    """Percentile 95% interval from per-cluster sums (#535 cluster method).

    The resampled statistic is sum(sums)/sum(denominators) per draw, so the
    same helper serves the equal-row MAE mean (denominator = row counts) and
    the exposure-weighted NLL ratio estimator (denominator = exposures).
    """
    n_clusters = len(cluster_sums)
    if n_clusters < 2 or draws <= 0:
        return None
    sums_arr = np.asarray(cluster_sums, dtype=np.float64)
    counts_arr = np.asarray(cluster_counts, dtype=np.float64)
    rng = np.random.default_rng(seed)
    probs = np.full(n_clusters, 1.0 / n_clusters)
    estimates = np.empty(draws, dtype=np.float64)
    done = 0
    while done < draws:
        take = min(500, draws - done)
        picks = rng.multinomial(n_clusters, probs, size=take)
        estimates[done : done + take] = (picks @ sums_arr) / (picks @ counts_arr)
        done += take
    lo, hi = np.percentile(estimates, [2.5, 97.5])
    return [float(lo), float(hi)]


def _breakdown_values(state: PlayerDailyState) -> dict[str, str]:
    universe_key = (
        "debut_not_in_universe"
        if state.prior_appearances == 0
        else (
            "in_universe" if state.in_prior_evidence_universe else "prior_evidence_not_in_universe"
        )
    )
    return {
        "age_band_proxy_retrospective": state.age_band_proxy,
        "absence_proxy_not_injury": state.absence_proxy,
        "team_change_since_last_prior": (
            "unknown"
            if state.team_change_since_last_prior is None
            else str(state.team_change_since_last_prior).lower()
        ),
        "role_change": state.role_change or "none",
        "universe_and_debut": universe_key,
        "injury_return_status": state.injury_return_status,
    }


def score_targets(
    targets: Iterable[ScoredTarget],
    *,
    draws: int = BOOTSTRAP_DRAWS,
    seed: int = BOOTSTRAP_SEED,
    config: SkillsConfig | None = None,
    on_target: Callable[[ScoredTarget], None] | None = None,
) -> dict[str, Any]:
    """Per-slice/channel/arm likelihood, error and coverage with paired week intervals.

    Streaming: targets are consumed one at a time and only cluster-level
    sufficient statistics are retained, so memory stays bounded on the
    full historical replay. ``on_target``, when given, is called with each
    target as it streams past (the CLI uses it to write daily state).

    Weighting contract (identical supported paired keys): a row enters a
    channel's scoring only when *every* arm has a rate on it; rows where
    any arm is unavailable are excluded from all arms and counted, never
    treated as zero loss or diluted into a denominator. Arm NLL per unit
    is sum(NLL)/sum(exposure) on that common cohort, and the paired NLL
    contrast is sum(candidate NLL - control NLL)/sum(exposure) over the
    same rows -- so the paired delta equals the arm difference exactly.
    The paired MAE contrast remains an equal-row mean. Fallback arms
    (rate present via the league prior, flagged) are supported forecasts.

    Loss-floor limitation: raw ratio arms can be exactly 0 or 1; the
    binomial/Poisson loss clips fraction rates to [LOSS_EPSILON,
    1-LOSS_EPSILON] and floors per-36 rates at LOSS_EPSILON (the #31/#32
    convention). A raw 0% control therefore incurs a large but finite
    floored loss rather than an infinite one -- a scoring convention,
    not smoothing of the arm itself.
    """
    del config
    totals_map: dict[tuple[str, str], dict[str, _ArmTotals]] = {}
    games_map: dict[tuple[str, str], set[str]] = defaultdict(set)
    weeks_map: dict[tuple[str, str], set[str]] = defaultdict(set)
    excluded_map: Counter[tuple[str, str]] = Counter()
    # (slice, channel, control) -> week -> [nll_delta_sum, exposure_sum, mae_delta_sum, n]
    clusters: dict[tuple[str, str, str], dict[str, list[float]]] = defaultdict(dict)
    breakdown_targets: Counter[tuple[str, str]] = Counter()
    # (dim, value, channel) -> [cand_nll, ctrl_nll, exposure, n_paired,
    # candidate predictive-covered, candidate talent-covered, coverage n]
    breakdown_acc: dict[tuple[str, str, str], list[float]] = defaultdict(
        lambda: [0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]
    )
    # Dev-only (2021-22, 2022-23) supported-history coverage for the
    # downstream uncertainty decision. Gold/Silver rows never enter this
    # accumulator; pooled breakdowns above remain descriptive only.
    # (band, channel) -> [predictive_covered, coverage_denominator_rows]
    dev_history_acc: dict[tuple[str, str], list[float]] = defaultdict(lambda: [0.0, 0.0])
    for target in targets:
        if on_target is not None:
            on_target(target)
        state = target.state
        game = target.game
        slice_names = _slice_of(game.season_start_year)
        week = monday_week(game.game_date).isoformat()
        dim_values = _breakdown_values(state)
        for dim, value in dim_values.items():
            breakdown_targets[(dim, value)] += 1
        for spec in CHANNELS:
            obs = channel_observation(spec, game)
            if obs is None or obs[1] <= 0:
                continue
            numerator, exposure = obs
            actual_rate = numerator / exposure
            channel_state = state.channel(spec.name)
            per_arm_nll: dict[str, float] = {}
            per_arm_err: dict[str, float] = {}
            for arm in channel_state.arms:
                if arm.rate is not None:
                    per_arm_nll[arm.name] = binomial_poisson_nll(
                        spec.kind, numerator, exposure, arm.rate
                    )
                    per_arm_err[arm.name] = abs(arm.rate - actual_rate)
            supported = len(per_arm_nll) == len(ARM_ORDER)
            for slice_name in slice_names:
                key = (slice_name, spec.name)
                arm_totals = totals_map.setdefault(key, {name: _ArmTotals() for name in ARM_ORDER})
                if not supported:
                    # Identical paired keys: an unavailable arm excludes the
                    # row from every arm (counted, never zero-loss/diluted).
                    excluded_map[key] += 1
                    continue
                games_map[key].add(game.game_id)
                weeks_map[key].add(week)
                for arm in channel_state.arms:
                    tot = arm_totals[arm.name]
                    tot.n += 1
                    tot.exposure += exposure
                    assert arm.rate is not None
                    nll = per_arm_nll[arm.name]
                    tot.nll += nll
                    tot.abs_err += per_arm_err[arm.name]
                    tot.wse += exposure * (arm.rate - actual_rate) ** 2
                    if arm.lo90 is not None and arm.hi90 is not None:
                        if arm.lo90 - 1e-12 <= actual_rate <= arm.hi90 + 1e-12:
                            tot.talent_covered += 1
                        if arm.sd is not None:
                            if spec.kind == "fraction":
                                sampling_var = arm.rate * (1.0 - arm.rate) / exposure
                            else:
                                sampling_var = arm.rate / exposure
                            pred_sd = math.sqrt(arm.sd * arm.sd + sampling_var)
                            lo, hi = _interval(spec.kind, arm.rate, pred_sd)
                            if lo - 1e-12 <= actual_rate <= hi + 1e-12:
                                tot.predictive_covered += 1
                    if arm.fallback:
                        tot.fallbacks += 1
                if "candidate_decay_shrunk" in per_arm_nll:
                    cand_nll = per_arm_nll["candidate_decay_shrunk"]
                    cand_err = per_arm_err["candidate_decay_shrunk"]
                    for control in CONTROLS:
                        if control not in per_arm_nll:
                            continue
                        cell = clusters[(slice_name, spec.name, control)].setdefault(
                            week, [0.0, 0.0, 0.0, 0.0]
                        )
                        cell[0] += cand_nll - per_arm_nll[control]
                        cell[1] += exposure
                        cell[2] += cand_err - per_arm_err[control]
                        cell[3] += 1.0
            # Descriptive breakdowns (pooled): candidate vs prior-season on
            # rows where both arms are supported (paired keys only).
            cand_arm = channel_state.arm("candidate_decay_shrunk")
            ctrl_arm = channel_state.arm("prior_season")
            if cand_arm.rate is not None and ctrl_arm.rate is not None:
                cand_total = binomial_poisson_nll(spec.kind, numerator, exposure, cand_arm.rate)
                ctrl_total = binomial_poisson_nll(spec.kind, numerator, exposure, ctrl_arm.rate)
                pred_flag = talent_flag = coverage_n = 0.0
                if (
                    cand_arm.lo90 is not None
                    and cand_arm.hi90 is not None
                    and cand_arm.sd is not None
                ):
                    coverage_n = 1.0
                    if cand_arm.lo90 - 1e-12 <= actual_rate <= cand_arm.hi90 + 1e-12:
                        talent_flag = 1.0
                    if spec.kind == "fraction":
                        sampling_var = cand_arm.rate * (1.0 - cand_arm.rate) / exposure
                    else:
                        sampling_var = cand_arm.rate / exposure
                    pred_sd = math.sqrt(cand_arm.sd * cand_arm.sd + sampling_var)
                    pred_lo, pred_hi = _interval(spec.kind, cand_arm.rate, pred_sd)
                    if pred_lo - 1e-12 <= actual_rate <= pred_hi + 1e-12:
                        pred_flag = 1.0
                values = dict(dim_values)
                values["history_covered_games"] = _history_bucket(channel_state.covered_games)
                for dim, value in values.items():
                    acc = breakdown_acc[(dim, value, spec.name)]
                    acc[0] += cand_total
                    acc[1] += ctrl_total
                    acc[2] += exposure
                    acc[3] += 1.0
                    acc[4] += pred_flag
                    acc[5] += talent_flag
                    acc[6] += coverage_n
                if game.season_start_year in DEV_UNCERTAINTY_SEASONS:
                    dev_cell = dev_history_acc[
                        (_history_bucket(channel_state.covered_games), spec.name)
                    ]
                    dev_cell[0] += pred_flag
                    dev_cell[1] += coverage_n
    slices_out: dict[str, Any] = {}
    for (slice_name, channel), arm_totals in sorted(totals_map.items()):
        spec = CHANNEL_BY_NAME[channel]
        contrasts: dict[str, Any] = {}
        for control in CONTROLS:
            by_week = clusters.get((slice_name, channel, control), {})
            weeks_sorted = sorted(by_week)
            n_paired = int(sum(by_week[w][3] for w in weeks_sorted))
            paired_exposure = sum(by_week[w][1] for w in weeks_sorted)
            nll_est: float | None
            mae_est: float | None
            nll_ci: list[float] | None
            mae_ci: list[float] | None
            if n_paired > 0 and len(weeks_sorted) >= 2:
                counts = [by_week[w][3] for w in weeks_sorted]
                nll_ci = _bootstrap_ci_from_sums(
                    [by_week[w][0] for w in weeks_sorted],
                    [by_week[w][1] for w in weeks_sorted],
                    draws=draws,
                    seed=seed,
                )
                mae_ci = _bootstrap_ci_from_sums(
                    [by_week[w][2] for w in weeks_sorted], counts, draws=draws, seed=seed
                )
                nll_est = sum(by_week[w][0] for w in weeks_sorted) / paired_exposure
                mae_est = sum(by_week[w][2] for w in weeks_sorted) / n_paired
            else:
                nll_ci = mae_ci = None
                nll_est = mae_est = None
            contrasts[f"candidate_minus_{control}"] = {
                "delta_nll_per_unit": nll_est,
                "nll_week_ci95": nll_ci,
                "delta_mae_rate": mae_est,
                "mae_week_ci95": mae_ci,
                "n_paired": n_paired,
                "paired_exposure_units": paired_exposure,
                "weeks": len(weeks_sorted),
                "nll_estimator": "sum(delta_nll)/sum(exposure) on identical paired keys",
                "mae_estimator": "equal-row mean of per-row absolute-error differences",
            }
        entry = {
            "channel": channel,
            "kind": spec.kind,
            "rows_scored": arm_totals["candidate_decay_shrunk"].n,
            "rows_excluded_any_arm_unavailable": excluded_map[(slice_name, channel)],
            "games": len(games_map[(slice_name, channel)]),
            "weeks": len(weeks_map[(slice_name, channel)]),
            "arms": {name: arm_totals[name].record() for name in ARM_ORDER},
            "contrasts": contrasts,
        }
        slices_out.setdefault(slice_name, {})[channel] = entry
    breakdowns: dict[str, Any] = {}
    all_dims = [
        "age_band_proxy_retrospective",
        "absence_proxy_not_injury",
        "team_change_since_last_prior",
        "role_change",
        "universe_and_debut",
        "injury_return_status",
        "history_covered_games",
    ]
    for dim in all_dims:
        values_seen = sorted(v for (d, v) in breakdown_targets if d == dim)
        if dim == "history_covered_games":
            values_seen = sorted({value for (d, value, _ch) in breakdown_acc if d == dim})
        dim_out: dict[str, Any] = {}
        for value in values_seen:
            per_channel: dict[str, Any] = {}
            for spec in CHANNELS:
                found_acc = breakdown_acc.get((dim, value, spec.name))
                if found_acc is None:
                    per_channel[spec.name] = {
                        "rows": 0,
                        "candidate_nll_per_unit": None,
                        "prior_season_nll_per_unit": None,
                        "delta_nll_per_unit": None,
                        "candidate_predictive_interval90_coverage": None,
                        "candidate_talent_interval90_coverage": None,
                        "coverage_denominator_rows": 0,
                    }
                    continue
                injury_unavailable = dim == "injury_return_status"
                per_channel[spec.name] = {
                    "rows": int(found_acc[3]),
                    "candidate_nll_per_unit": found_acc[0] / found_acc[2]
                    if found_acc[2] > 0
                    else None,
                    "prior_season_nll_per_unit": found_acc[1] / found_acc[2]
                    if found_acc[2] > 0
                    else None,
                    "delta_nll_per_unit": (found_acc[0] - found_acc[1]) / found_acc[2]
                    if found_acc[2] > 0
                    else None,
                    # Injury-return coverage is unavailable (no witnessed
                    # injury data in the pins); other dimensions carry the
                    # candidate's next-game predictive coverage. The absence
                    # proxy dimension is separate and must not be read as
                    # injury-return coverage.
                    "candidate_predictive_interval90_coverage": (
                        None
                        if injury_unavailable or found_acc[6] <= 0
                        else found_acc[4] / found_acc[6]
                    ),
                    "candidate_talent_interval90_coverage": (
                        None
                        if injury_unavailable or found_acc[6] <= 0
                        else found_acc[5] / found_acc[6]
                    ),
                    "coverage_denominator_rows": int(found_acc[6]),
                    **({"coverage_status": INJURY_UNAVAILABLE} if injury_unavailable else {}),
                }
            dim_out[value] = {
                "targets": breakdown_targets.get((dim, value), 0),
                "channels": per_channel,
            }
        breakdowns[dim] = dim_out
    dev_history: dict[str, Any] = {}
    for band in ("cold_0", "1_4", "5_19", "20_plus"):
        per_channel_dev: dict[str, Any] = {}
        for spec in CHANNELS:
            covered_n, denom_n = dev_history_acc.get((band, spec.name), [0.0, 0.0])
            per_channel_dev[spec.name] = {
                "candidate_predictive_interval90_coverage": (
                    covered_n / denom_n if denom_n > 0 else None
                ),
                "coverage_denominator_rows": int(denom_n),
            }
        dev_history[band] = {"channels": per_channel_dev}
    breakdowns["_notes"] = {
        "use": (
            "descriptive only; downstream uncertainty decisions use "
            "uncertainty_evidence_dev (2021-22 and 2022-23 only)"
        ),
        "injury_return_status": INJURY_UNAVAILABLE,
        "absence_proxy": "days_since_last_prior_appearance; not an injury label",
        "age": "retrospective_capture_bound proxy; strict age unavailable at historical origins",
        "coverage": (
            "candidate next-game predictive interval90 coverage (talent "
            "interval + binomial/Poisson sampling) and talent-interval "
            "coverage, with denominator rows, by skill/channel and by "
            "age, supported-history/exposure, trade, role and universe "
            "dimensions; injury-return coverage is unavailable"
        ),
    }
    return {
        "version": VERSION,
        "evidence_label": EVIDENCE_LABEL,
        "bootstrap": {"draws": draws, "seed": seed, "cluster": "monday_sunday_eastern_week"},
        "slices": slices_out,
        "slice_breakdowns_pooled": breakdowns,
        "uncertainty_evidence_dev": {
            "basis": UNCERTAINTY_BASIS,
            "seasons": list(DEV_UNCERTAINTY_SEASONS),
            "nominal_interval_coverage": NOMINAL_INTERVAL_COVERAGE,
            "min_rows_per_bucket": COLD_MIN_ROWS,
            "history_covered_games": dev_history,
        },
        "primary": {
            f"{slice_name}:{channel}": entry
            for slice_name, channels in sorted(slices_out.items())
            for channel, entry in sorted(channels.items())
        },
    }


def selection_table(
    scored: Mapping[str, Any],
    fit: FitOutcome,
) -> dict[str, Any]:
    """Per-channel selection from the 2021–22 and 2022–23 development folds only.

    Gold (2023--25) and Silver (2025--26) deltas are reported descriptively
    and never feed the selection, so the table cannot be accused of tuning
    on the folds it is then quoted on.

    Mean selection and the downstream uncertainty decision are separate:
    ``selection_recommendation`` governs the published mean rate, while
    ``uncertainty_selection``/``uncertainty_holdback`` govern whether a
    channel's SD/intervals may be consumed downstream at cold start. The
    uncertainty decision rests *exclusively* on dev evidence (2021--22 and
    2022--23, ``uncertainty_evidence_dev``): a channel is held back
    (uncertified) if either the cold_0 or the 1_4 bucket has fewer than
    ``COLD_MIN_ROWS`` dev denominator rows, or its observed dev predictive
    coverage falls below the nominal 0.90 level of the intervals. Passing
    is reported as dev-supported, never as certification of future
    coverage; pooled Gold/Silver breakdowns stay descriptive.
    """
    primary: dict[str, Any] = scored.get("primary", {})
    history_bd: dict[str, Any] = scored.get("uncertainty_evidence_dev", {}).get(
        "history_covered_games", {}
    )
    table: dict[str, Any] = {}
    for spec in CHANNELS:
        dev = primary.get(f"dev_pooled:{spec.name}")
        gold = primary.get(f"gold_pooled:{spec.name}")
        silver = primary.get(f"silver_2025_26:{spec.name}")
        param = fit.params.get(spec.name)
        recommendation = "keep_simpler_prior_season"
        reason = "no_development_fold"
        if dev is not None:
            arms = dev["arms"]
            best_control = min(
                CONTROLS,
                key=lambda c: (
                    arms[c]["nll_per_unit"] if arms[c]["nll_per_unit"] is not None else float("inf")
                ),
            )
            contrast = dev["contrasts"][f"candidate_minus_{best_control}"]
            ci = contrast.get("nll_week_ci95")
            delta = contrast.get("delta_nll_per_unit")
            # Keep the simpler rate on any tie (e.g. fg3_pct, whose selected
            # candidate is already no-decay and hence identical to
            # career_shrunk): the candidate must win strictly, on both the
            # point estimate and the week interval.
            if ci is not None and ci[1] < 0 and delta is not None and delta < 0:
                recommendation = "candidate_decay_shrunk"
                reason = f"dev_pooled CI below zero vs {best_control}"
            else:
                recommendation = f"simpler_{best_control}"
                reason = f"no reproducible dev improvement vs {best_control}; simpler rate retained"

        def _bd_cell(band: str) -> tuple[float | None, int]:
            cell = history_bd.get(band, {}).get("channels", {}).get(spec.name, {})
            cov = cell.get("candidate_predictive_interval90_coverage")
            rows_n = int(cell.get("coverage_denominator_rows", 0) or 0)
            return (float(cov) if cov is not None else None, rows_n)

        cold_cov, cold_rows = _bd_cell("cold_0")
        low_cov, low_rows = _bd_cell("1_4")
        holdback_reasons: list[str] = []
        if cold_rows < COLD_MIN_ROWS:
            holdback_reasons.append(
                f"cold_0 dev denominator rows {cold_rows} < {COLD_MIN_ROWS} (per-bucket minimum)"
            )
        elif cold_cov is None or cold_cov < NOMINAL_INTERVAL_COVERAGE:
            holdback_reasons.append(
                f"cold_0 dev predictive coverage {cold_cov} < nominal "
                f"{NOMINAL_INTERVAL_COVERAGE} (uncertified)"
            )
        if low_rows < COLD_MIN_ROWS:
            holdback_reasons.append(
                f"1_4 dev denominator rows {low_rows} < {COLD_MIN_ROWS} (per-bucket minimum)"
            )
        elif low_cov is None or low_cov < NOMINAL_INTERVAL_COVERAGE:
            holdback_reasons.append(
                f"1_4 dev predictive coverage {low_cov} < nominal "
                f"{NOMINAL_INTERVAL_COVERAGE} (uncertified)"
            )
        table[spec.name] = {
            "kind": spec.kind,
            "fit_half_life_days": param.half_life_days if param else None,
            "fit_k": param.k if param else None,
            "fit_nll_per_unit": param.fit_nll_per_unit if param else None,
            "fit_rows": param.fit_rows if param else 0,
            "dev_pooled": _contrast_summary(dev),
            "gold_pooled_descriptive": _contrast_summary(gold),
            "silver_2025_26_descriptive": _contrast_summary(silver),
            "selection_recommendation": recommendation,
            "selection_reason": reason,
            "uncertainty_evidence_basis": UNCERTAINTY_BASIS,
            "cold_dev_predictive_interval90_coverage": cold_cov,
            "cold_dev_coverage_denominator_rows": cold_rows,
            "low_history_1_4_dev_predictive_interval90_coverage": low_cov,
            "low_history_1_4_dev_denominator_rows": low_rows,
            "uncertainty_holdback": bool(holdback_reasons),
            "uncertainty_holdback_reason": "; ".join(holdback_reasons)
            if holdback_reasons
            else None,
            "uncertainty_selection": (
                UNCERTAINTY_HOLDBACK if holdback_reasons else UNCERTAINTY_DEV_SUPPORTED
            ),
        }
    return table


def _contrast_summary(entry: Any) -> dict[str, Any] | None:
    if entry is None:
        return None
    summary: dict[str, Any] = {
        "candidate_nll_per_unit": entry["arms"]["candidate_decay_shrunk"]["nll_per_unit"],
        "rows_scored": entry["rows_scored"],
        "rows_excluded_any_arm_unavailable": entry.get("rows_excluded_any_arm_unavailable"),
    }
    for control in CONTROLS:
        summary[f"{control}_nll_per_unit"] = entry["arms"][control]["nll_per_unit"]
        summary[f"candidate_minus_{control}"] = entry["contrasts"][f"candidate_minus_{control}"]
    return summary


# --- real-data loaders (explicit hash verification, fail closed) ----------------


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _verify_file(path: Path, expected_sha256: str, *, what: str) -> str:
    if not path.is_file():
        raise FileNotFoundError(f"{what} missing at {path}")
    actual = _sha256_file(path)
    if actual != expected_sha256:
        raise ValueError(f"{what} SHA-256 {actual} differs from pin {expected_sha256}: {path}")
    return actual


def _season_label(start_year: int) -> str:
    return f"{start_year}-{str(start_year + 1)[2:]}"


def load_player_games(
    data_root: Path,
    seasons: Sequence[int],
    *,
    features_dir: Path | None = None,
    verify_zones: bool = True,
) -> tuple[list[PlayerGame], dict[str, Any]]:
    """Load pinned appearances and chart zones for ``seasons`` (regular season only)."""
    import duckdb

    from bil.features.box_build import PLAYER_LOG, TEAM_LOG, load_appearances
    from bil.models.lebron.luck import BOX_PINS, season_sources

    features_root = features_dir or (data_root / "processed" / FEATURES_DIRNAME)
    canonical = {s.year: s for s in season_sources()}
    info: dict[str, Any] = {"seasons": {}, "gaps": []}
    games: list[PlayerGame] = []
    for season in seasons:
        if season not in BOX_PINS:
            raise ValueError(f"season {season} has no BOX_PINS entry")
        snapshot, player_sha, team_sha = BOX_PINS[season]
        label = _season_label(season)
        directory = data_root / "raw" / label / snapshot
        _verify_file(directory / PLAYER_LOG, player_sha, what=f"{season} player log")
        _verify_file(directory / TEAM_LOG, team_sha, what=f"{season} team log")
        with duckdb.connect() as connection:
            connection.execute("SET threads = 2")
            connection.execute("SET memory_limit = '2GB'")
            appearances, profile = load_appearances(connection, directory, season_start_year=season)
        regular = [a for a in appearances if a.game_id[:3] == "002"]
        zones_by_key: dict[tuple[str, str], list[int]] = {}
        zone_info: dict[str, Any] = {}
        season_dir = features_root / label
        if verify_zones and (season_dir / "shot.parquet").is_file():
            manifest_path = season_dir / "manifest.json"
            if not manifest_path.is_file():
                raise ValueError(f"{label}: features manifest missing at {manifest_path}")
            manifest_sha = _sha256_file(manifest_path)
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            source = canonical.get(season)
            if (
                source is None
                or manifest.get("pilot_manifest_sha256") != source.pilot_manifest_sha256
            ):
                raise ValueError(
                    f"{label}: pilot manifest lineage mismatch against season_sources()"
                )
            shot_path = season_dir / "shot.parquet"
            expected_shot_sha = str(manifest["outputs"]["shot"]["sha256"])
            _verify_file(shot_path, expected_shot_sha, what=f"{label} shot.parquet")
            diag = _aggregate_player_zones(shot_path, zones_by_key)
            zone_info = {
                "manifest_sha256": manifest_sha,
                "manifest_sha256_status": (
                    "recorded_only_not_checked_against_external_pin; "
                    "pilot lineage and shot digest are checked (as in #554)"
                ),
                "shot_sha256_verified": expected_shot_sha,
                "pilot_manifest_sha256_verified": source.pilot_manifest_sha256,
                "diagnostics": diag,
            }
        elif verify_zones:
            info["gaps"].append(f"{label}: no pinned shot chart; zone channels unavailable")
        kept = 0
        for appearance in regular:
            raw = zones_by_key.get((appearance.game_id, appearance.player_id))
            zones = None
            if raw is not None:
                zones = PlayerZoneCounts(
                    rim_att=raw[0],
                    mid_att=raw[1],
                    three_att=raw[2],
                    unknown_att=raw[3],
                    rim_made=raw[4],
                    mid_made=raw[5],
                    three_made=raw[6],
                )
            games.append(PlayerGame(appearance, zones))
            kept += 1
        info["seasons"][str(season)] = {
            "label": label,
            "box_snapshot": snapshot,
            "player_log_sha256_verified": player_sha,
            "team_log_sha256_verified": team_sha,
            "regular_appearances": kept,
            "playoffs_excluded": len(appearances) - kept,
            "load_profile": {k: int(v) for k, v in profile.items()},
            "zones": zone_info,
            "appearances_without_zone_row": sum(
                1 for a in regular if (a.game_id, a.player_id) not in zones_by_key
            ),
        }
    games.sort(key=lambda r: (r.game_date, r.game_id, r.player_id))
    return games, info


def _aggregate_player_zones(
    shot_path: Path, out: dict[tuple[str, str], list[int]]
) -> dict[str, int]:
    import duckdb

    diag: Counter[str] = Counter()
    with duckdb.connect() as connection:
        connection.execute("SET threads = 2")
        connection.execute("SET memory_limit = '2GB'")
        cursor = connection.execute(
            "SELECT game_id, player_id, zone, shot_class, made, count(*) "
            f"FROM read_parquet('{shot_path}') "
            "WHERE season_type = 'regular' AND left(game_id, 3) = '002' "
            "GROUP BY 1, 2, 3, 4, 5"
        )
        for game_id, player_id, zone, shot_class, made, count in cursor.fetchall():
            n = int(count)
            if shot_class == "team_heave":
                diag["team_heave_attempts_excluded"] += n
                continue
            if player_id is None:
                diag["attempts_without_player_excluded"] += n
                continue
            key = (str(game_id), str(int(player_id)))
            cell = out.setdefault(key, [0] * 7)
            category = chart_category(zone)
            if made is None or category == "unknown":
                cell[3] += n
                diag["unknown_attempts"] += n
                continue
            idx = {"rim": 0, "midrange": 1, "three": 2}[category]
            cell[idx] += n
            if int(made) == 1:
                cell[4 + idx] += n
            diag["known_zone_attempts"] += n
    return dict(diag)


def load_ages(data_root: Path) -> tuple[dict[int, AgeRecord], dict[str, Any]]:
    """Pinned age ledger if present (hash-verified inside); absence is labelled, not fatal."""
    from bil.data.player_identity import (
        AGE_ARTIFACT_MANIFEST_SHA256,
        AGE_ARTIFACT_PARQUET_SHA256,
    )

    directory = data_root / "processed" / AGE_DIRNAME
    if not directory.is_dir():
        return {}, {
            "status": "unavailable_missing_attribute",
            "reason": f"age artifact absent at {directory}",
            "manifest_sha256_expected": AGE_ARTIFACT_MANIFEST_SHA256,
            "parquet_sha256_expected": AGE_ARTIFACT_PARQUET_SHA256,
        }
    records = load_pinned_age_records(directory)
    return records, {
        "status": "verified_retrospective_capture_bound",
        "manifest_sha256_verified": AGE_ARTIFACT_MANIFEST_SHA256,
        "parquet_sha256_verified": AGE_ARTIFACT_PARQUET_SHA256,
        "players": len(records),
        "note": "known_at is a 2026 capture time; strict historical ages are unavailable",
    }


# --- CLI ------------------------------------------------------------------------


def _state_fieldnames() -> list[str]:
    # SCORING CSV: realized-appearance diagnostic rows (see _StateCsvWriter).
    fieldnames = [
        "row_kind",
        "game_id",
        "player_id",
        "team_id",
        "opp_team_id",
        "season_start_year",
        "game_date",
        "cutoff_utc",
        "evidence_label",
        "time_basis",
        "in_prior_evidence_universe",
        "prior_appearances",
        "days_since_last_appearance",
        "absence_proxy",
        "injury_return_status",
        "age_years_proxy",
        "age_years_strict",
        "age_status",
        "age_band_proxy",
        "role_change",
        "team_change_since_last_prior",
    ]
    for spec in CHANNELS:
        for suffix in ("rate", "sd", "lo90", "hi90", "exp", "covered", "fallback"):
            fieldnames.append(f"candidate_{spec.name}_{suffix}")
    return fieldnames


def _fmt(value: float | None) -> float | str:
    return "" if value is None else round(float(value), 6)


class _StateCsvWriter:
    """SCORING CSV writer (realized-appearance diagnostic); candidate arm only.

    Realized-appearance diagnostic only: rows are keyed to appearances that
    actually occurred (scorer targets). Never consume CSV membership as a
    pregame roster/universe; pregame states come from ``build_daily_states``
    on predetermined player lists.
    """

    def __init__(self, path: Path) -> None:
        if path.exists():
            raise FileExistsError(f"refusing to overwrite state output {path}")
        path.parent.mkdir(parents=True, exist_ok=True)
        self._handle = path.open("x", newline="", encoding="utf-8")
        self._writer = csv.DictWriter(self._handle, fieldnames=_state_fieldnames())
        self._writer.writeheader()
        self.rows = 0

    def write(self, target: ScoredTarget) -> None:
        game, state = target.game, target.state
        row: dict[str, Any] = {
            "row_kind": "scoring_realized_appearance_diagnostic",
            "game_id": game.game_id,
            "player_id": game.player_id,
            "team_id": game.team_id,
            "opp_team_id": game.appearance.opp_team_id,
            "season_start_year": game.season_start_year,
            "game_date": game.game_date.isoformat(),
            "cutoff_utc": state.cutoff_utc.isoformat(),
            "evidence_label": state.evidence_label,
            "time_basis": state.time_basis,
            "in_prior_evidence_universe": state.in_prior_evidence_universe,
            "prior_appearances": state.prior_appearances,
            "days_since_last_appearance": (
                "" if state.days_since_last_appearance is None else state.days_since_last_appearance
            ),
            "absence_proxy": state.absence_proxy,
            "injury_return_status": state.injury_return_status,
            "age_years_proxy": _fmt(state.age_years_proxy),
            "age_years_strict": _fmt(state.age_years_strict),
            "age_status": state.age_status,
            "age_band_proxy": state.age_band_proxy,
            "role_change": state.role_change or "",
            "team_change_since_last_prior": (
                ""
                if state.team_change_since_last_prior is None
                else state.team_change_since_last_prior
            ),
        }
        for spec in CHANNELS:
            channel_state = state.channel(spec.name)
            cand = channel_state.arm("candidate_decay_shrunk")
            row[f"candidate_{spec.name}_rate"] = _fmt(cand.rate)
            row[f"candidate_{spec.name}_sd"] = _fmt(cand.sd)
            row[f"candidate_{spec.name}_lo90"] = _fmt(cand.lo90)
            row[f"candidate_{spec.name}_hi90"] = _fmt(cand.hi90)
            row[f"candidate_{spec.name}_exp"] = round(cand.exposure_units, 6)
            row[f"candidate_{spec.name}_covered"] = channel_state.covered_games
            row[f"candidate_{spec.name}_fallback"] = cand.fallback
        self._writer.writerow(row)
        self.rows += 1

    def close(self) -> int:
        self._handle.close()
        return self.rows


def _write_state_csv(path: Path, targets: Iterable[ScoredTarget]) -> int:
    writer = _StateCsvWriter(path)
    try:
        for target in targets:
            writer.write(target)
    finally:
        rows = writer.close()
    return rows


def _pregame_fieldnames() -> list[str]:
    fieldnames = [
        "row_kind",
        "player_id",
        "origin_date",
        "cutoff_utc",
        "season_start_year",
        "evidence_label",
        "time_basis",
        "in_prior_evidence_universe",
        "prior_appearances",
        "days_since_last_appearance",
        "absence_proxy",
        "injury_return_status",
        "age_years_strict",
        "age_status",
        "role_change",
        "team_id",
        "team_source",
        "selection_label",
    ]
    for spec in CHANNELS:
        fieldnames += [
            f"selected_{spec.name}_arm",
            f"selected_{spec.name}_exposure",
            f"selected_{spec.name}_covered",
            f"selected_{spec.name}_fallback",
            f"selected_{spec.name}_rate",
            f"selected_{spec.name}_sd",
            f"selected_{spec.name}_lo90",
            f"selected_{spec.name}_hi90",
            f"selected_{spec.name}_uncertainty_status",
        ]
        for arm in ARM_ORDER:
            fieldnames += [f"{arm}_{spec.name}_rate", f"{arm}_{spec.name}_sd"]
    return fieldnames


class _PregameCsvWriter:
    """True pregame daily export: prior-evidence universe, all arms, no realized team/game."""

    def __init__(self, path: Path) -> None:
        if path.exists():
            raise FileExistsError(f"refusing to overwrite pregame output {path}")
        path.parent.mkdir(parents=True, exist_ok=True)
        self._handle = path.open("x", newline="", encoding="utf-8")
        self._writer = csv.DictWriter(self._handle, fieldnames=_pregame_fieldnames())
        self._writer.writeheader()
        self.rows = 0

    def write(
        self,
        state: PlayerDailyState,
        selected: Mapping[str, str],
        uncertainty_status: Mapping[str, str],
        selection_label: str,
    ) -> None:
        row: dict[str, Any] = {
            "row_kind": "pregame_daily_prior_evidence_universe",
            "player_id": state.player_id,
            "origin_date": state.origin_date.isoformat(),
            "cutoff_utc": state.cutoff_utc.isoformat(),
            "season_start_year": state.season_start_year,
            "evidence_label": state.evidence_label,
            "time_basis": state.time_basis,
            "in_prior_evidence_universe": state.in_prior_evidence_universe,
            "prior_appearances": state.prior_appearances,
            "days_since_last_appearance": (
                "" if state.days_since_last_appearance is None else state.days_since_last_appearance
            ),
            "absence_proxy": state.absence_proxy,
            "injury_return_status": state.injury_return_status,
            "age_years_strict": _fmt(state.age_years_strict),
            "age_status": state.age_status,
            "role_change": state.role_change or "",
            "team_id": "",
            "team_source": "none_no_realized_team_or_game",
            "selection_label": selection_label,
        }
        for spec in CHANNELS:
            channel_state = state.channel(spec.name)
            selected_arm = channel_state.arm(selected[spec.name])
            row[f"selected_{spec.name}_arm"] = selected[spec.name]
            row[f"selected_{spec.name}_exposure"] = selected_arm.exposure_units
            row[f"selected_{spec.name}_covered"] = channel_state.covered_games
            row[f"selected_{spec.name}_fallback"] = selected_arm.fallback
            row[f"selected_{spec.name}_rate"] = _fmt(selected_arm.rate)
            row[f"selected_{spec.name}_sd"] = _fmt(selected_arm.sd)
            row[f"selected_{spec.name}_lo90"] = _fmt(selected_arm.lo90)
            row[f"selected_{spec.name}_hi90"] = _fmt(selected_arm.hi90)
            row[f"selected_{spec.name}_uncertainty_status"] = uncertainty_status.get(
                spec.name, UNCERTAINTY_WITHHELD
            )
            for arm in channel_state.arms:
                row[f"{arm.name}_{spec.name}_rate"] = _fmt(arm.rate)
                row[f"{arm.name}_{spec.name}_sd"] = _fmt(arm.sd)
        self._writer.writerow(row)
        self.rows += 1

    def close(self) -> int:
        self._handle.close()
        return self.rows


def _write_pregame_csv(
    path: Path,
    states: Sequence[PlayerDailyState],
    selected: Mapping[str, str],
    uncertainty_status: Mapping[str, str],
    selection_label: str,
) -> int:
    writer = _PregameCsvWriter(path)
    try:
        for state in states:
            writer.write(state, selected, uncertainty_status, selection_label)
    finally:
        rows = writer.close()
    return rows


def run_cli(args: argparse.Namespace) -> dict[str, Any]:
    started = time.perf_counter()
    data_root: Path = args.data_root.resolve()
    output: Path = args.output.resolve()
    state_output: Path | None = args.state_output.resolve() if args.state_output else None
    pregame_output: Path | None = args.pregame_output.resolve() if args.pregame_output else None
    pregame_origin: date | None = (
        date.fromisoformat(args.pregame_origin) if args.pregame_origin else None
    )
    if pregame_output is not None and pregame_origin is None:
        raise ValueError("--pregame-output requires --pregame-origin")
    outputs = [output, state_output, pregame_output]
    present = [str(o) for o in outputs if o is not None]
    if len(present) != len(set(present)):
        raise FileExistsError("evidence, scoring and pregame outputs collide")
    if output.exists():
        raise FileExistsError(f"refusing to overwrite evidence output {output}")
    if state_output is not None and state_output.exists():
        raise FileExistsError(f"refusing to overwrite scoring output {state_output}")
    if pregame_output is not None and pregame_output.exists():
        raise FileExistsError(f"refusing to overwrite pregame output {pregame_output}")
    config = SkillsConfig()
    eval_seasons = tuple(args.seasons)
    needs_selection = (
        pregame_output is not None
        and pregame_origin is not None
        and pregame_origin >= SELECTION_CUTOFF
    )
    if needs_selection and not {2021, 2022}.issubset(eval_seasons):
        raise ValueError("Pregame selection requires both 2021 and 2022 development seasons")
    last_load_season = max(eval_seasons)
    if pregame_origin is not None:
        last_load_season = max(last_load_season, season_of_date(pregame_origin))
    load_seasons = tuple(range(config.history_start_season, last_load_season + 1))
    rows, load_info = load_player_games(data_root, load_seasons)
    if needs_selection and not {2021, 2022}.issubset({r.season_start_year for r in rows}):
        raise ValueError("Missing loaded development season for pregame selection")
    ages, age_info = load_ages(data_root)
    gaps: list[str] = [str(g) for g in load_info.get("gaps", [])]
    if not ages:
        gaps.append(f"age ledger unavailable: {age_info}")
    fit = fit_params(rows, ages=ages, config=config)
    if pregame_origin is not None:
        fit_through = max(
            (r.game_date for r in rows if r.season_start_year in config.fit_seasons),
            default=None,
        )
        if fit_through is not None and pregame_origin <= fit_through:
            raise ValueError(
                f"pregame origin {pregame_origin} is not after fit outcomes "
                f"through {fit_through}; fitted params are inadmissible there"
            )
    universe_raw: dict[int, Counter[str]] = {season: Counter() for season in eval_seasons}
    writer = _StateCsvWriter(state_output) if state_output is not None else None

    def _on_target(target: ScoredTarget) -> None:
        counts = universe_raw[target.game.season_start_year]
        counts["targets"] += 1
        counts["in_prior_evidence_universe"] += bool(target.state.in_prior_evidence_universe)
        counts["debuts"] += int(target.state.prior_appearances == 0)
        counts["strict_age_available"] += int(target.state.age_years_strict is not None)
        counts["proxy_age_available"] += int(target.state.age_years_proxy is not None)
        counts["role_change"] += int(target.state.role_change is not None)
        counts["team_change"] += int(bool(target.state.team_change_since_last_prior))
        if writer is not None:
            writer.write(target)

    try:
        scored = score_targets(
            iter_walk_evaluations(
                rows,
                fit.params,
                ages=ages,
                age_factors=fit.age_factors,
                eval_seasons=eval_seasons,
                config=config,
            ),
            draws=args.bootstrap_draws,
            seed=BOOTSTRAP_SEED,
            config=config,
            on_target=_on_target,
        )
    finally:
        state_rows = writer.close() if writer is not None else 0
    universe_counts: dict[str, Any] = {}
    for season in eval_seasons:
        counts = universe_raw[season]
        universe_counts[str(season)] = {
            "targets": counts["targets"],
            "in_prior_evidence_universe": counts["in_prior_evidence_universe"],
            "debuts": counts["debuts"],
            "strict_age_available": counts["strict_age_available"],
            "proxy_age_available": counts["proxy_age_available"],
            "role_change": counts["role_change"],
            "team_change": counts["team_change"],
        }
    summary: dict[str, Any] = {
        "version": VERSION,
        "module_sha256": _sha256_file(Path(__file__)),
        "evidence_label": EVIDENCE_LABEL,
        "evidence_note": (
            "Retrospective development replay on pinned historical artifacts; "
            "observed dates are proxies, the seasons were previously inspected, "
            "injury status is unavailable, and no prospective claim is made."
        ),
        "time_basis": TIME_BASIS,
        "config": {
            "half_lives_days": list(config.half_lives_days),
            "k_fractions": list(config.k_fractions),
            "k_per36": list(config.k_per36),
            "fit_seasons": list(config.fit_seasons),
            "history_start_season": config.history_start_season,
            "role_sd_inflation": config.role_sd_inflation,
        },
        "channels": [
            {"name": c.name, "kind": c.kind, "box_code": c.box_code, "zone": c.zone}
            for c in CHANNELS
        ],
        "eval_seasons": list(eval_seasons),
        "load_seasons": list(load_seasons),
        "inputs": load_info,
        "ages": age_info,
        "gaps": gaps,
        "fit": {
            "params": {
                name: {
                    "half_life_days": p.half_life_days,
                    "k": p.k,
                    "fit_rows": p.fit_rows,
                    "fit_nll_per_unit": p.fit_nll_per_unit,
                }
                for name, p in sorted(fit.params.items())
            },
            "fit_targets": fit.fit_targets,
            "fit_cold_rows": fit.fit_cold_rows,
            "age_factors": {
                f"{channel}|{band}": factor
                for (channel, band), factor in sorted(fit.age_factors.items())
            },
            "age_factor_evidence": {
                f"{channel}|{band}": values
                for (channel, band), values in sorted(fit.age_factor_evidence.items())
            },
            "veteran_age_factors_descriptive_proxy": {
                f"{channel}|{band}": factor
                for (channel, band), factor in sorted(fit.veteran_age_factors.items())
            },
            "veteran_age_factor_evidence": {
                f"{channel}|{band}": values
                for (channel, band), values in sorted(fit.veteran_age_factor_evidence.items())
            },
            "note": (
                "Half-life/k, rookie age factors and descriptive veteran aging "
                "factors fitted on 2019-2020 targets only. Rookie factors apply "
                "only with a strict age at the origin; veteran factors are a "
                "retrospective-proxy description and are never applied."
            ),
        },
        "universe_coverage": universe_counts,
        "scores": scored,
        "selection_table": selection_table(scored, fit),
        "runtime_seconds": time.perf_counter() - started,
    }
    selection_tbl: dict[str, Any] = summary["selection_table"]
    pregame_info: dict[str, Any] | None = None
    if pregame_output is not None:
        assert pregame_origin is not None
        if pregame_origin >= SELECTION_CUTOFF:
            selection_map = {
                name: arm_from_recommendation(str(entry["selection_recommendation"]))
                for name, entry in selection_tbl.items()
            }
            uncertainty_map = {
                name: str(entry["uncertainty_selection"]) for name, entry in selection_tbl.items()
            }
            pg_states, pg_selected, pg_uncertainty, pg_label = build_pregame_daily_export(
                rows,
                pregame_origin,
                params=fit.params,
                ages=ages,
                age_factors=fit.age_factors,
                selection=selection_map,
                uncertainty_status=uncertainty_map,
                config=config,
            )
        else:
            pg_states, pg_selected, pg_uncertainty, pg_label = build_pregame_daily_export(
                rows,
                pregame_origin,
                params=fit.params,
                ages=ages,
                age_factors=fit.age_factors,
                selection=None,
                config=config,
            )
        pg_rows = _write_pregame_csv(
            pregame_output, pg_states, pg_selected, pg_uncertainty, pg_label
        )
        pregame_info = {
            "origin_date": pregame_origin.isoformat(),
            "season_start_year": season_of_date(pregame_origin),
            "players": pg_rows,
            "selection_label": pg_label,
            "selection_cutoff": SELECTION_CUTOFF.isoformat(),
            "selected_arms": pg_selected,
            "uncertainty_status": pg_uncertainty,
        }
    summary["pregame_export"] = pregame_info
    try:
        summary["peak_memory_bytes"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (
            1 if sys.platform == "darwin" else 1024
        )
    except (ValueError, OSError):
        summary["peak_memory_bytes"] = None
    summary["scoring_csv_rows"] = state_rows
    summary["state_output_rows"] = state_rows  # legacy alias of scoring_csv_rows
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8") as handle:
        json.dump(summary, handle, indent=2, sort_keys=True)
        handle.write("\n")
    return summary


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument(
        "--output",
        type=Path,
        required=True,
        help="evidence JSON (must not exist; keep outside the repo)",
    )
    parser.add_argument(
        "--state-output",
        "--scoring-output",
        dest="state_output",
        type=Path,
        default=None,
        help="SCORING CSV: optional realized-appearance diagnostic at scored origins; never a pregame roster (must not exist)",
    )
    parser.add_argument(
        "--pregame-origin",
        default=None,
        help="ISO date for the true pregame daily export (prior-evidence universe, no realized team/game)",
    )
    parser.add_argument(
        "--pregame-output",
        type=Path,
        default=None,
        help="pregame daily-state CSV at --pregame-origin for all prior-evidence players, all arms (must not exist)",
    )
    parser.add_argument("--seasons", type=int, nargs="+", default=list(EVAL_SEASONS))
    parser.add_argument("--bootstrap-draws", type=int, default=BOOTSTRAP_DRAWS)
    args = parser.parse_args(argv)
    summary = run_cli(args)
    print(
        json.dumps(
            {
                "version": summary["version"],
                "evidence_label": summary["evidence_label"],
                "eval_seasons": summary["eval_seasons"],
                "universe_coverage": summary["universe_coverage"],
                "gaps": summary["gaps"],
                "scoring_csv_rows": summary["scoring_csv_rows"],
                "state_output_rows": summary["state_output_rows"],
                "pregame_export": summary.get("pregame_export"),
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
