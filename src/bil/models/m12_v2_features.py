"""M12 v2 prior features (#666 core spec section 4, issue #682).

Additive module: imports the frozen v1/#636 machinery and never modifies it.
``V2FeatureProvider`` wraps ``PastOnlySkillProvider`` (the #636 past-only
skill walk, July-1 refit cadence unchanged) and returns ``FeaturesV2``: a
fixed, finite float vector (``V2_COLUMNS``, 54 entries, no NaN) alongside the
wrapped v1 ``SkillFeatures`` so v1-compatible arms can still be computed.

Columns (``V2_COLUMNS`` order, frozen for #666):

* 17 #546 channel rates (ALL channels, including ``ft_pct`` /
  ``stl_per_36`` -- no holdbacks; see the interval diagnostic in
  ``scripts/m12_v2_holdback_intervals.py``) followed by 17 per-channel
  fallback indicators. A ``None`` rate is replaced by the channel league
  rate when available, else ``0.0`` (the fallback indicator still flags it).
* Age (ADR-0078, gated): ``age_centered = age_years - 27``,
  ``age_centered_sq``, ``age_gate``. Age is applied ONLY when the player has
  >= 20 prior regular-season appearances at the origin AND a verified pinned
  birthdate; otherwise both values are ``0.0`` and ``age_gate = 0``.
  Birthdates come from the pinned ``player-age-v2-2026-11-29`` ledger and
  are admitted as ``retrospective_capture_bound`` static facts: the
  ``known_at`` capture time (2026) never gates use, the *value* is used
  only inside the gate (see ADR-0078 in ``docs/DECISIONS.md``).
* Draft (``bil.data.draft_history``, admissible iff ``known_as_of < origin``):
  ``drafted``, ``log_pick = log1p(overall_pick)`` (``0`` if undrafted /
  not yet drafted), ``second_round``, ``years_since_draft`` (season-based,
  capped at 10, ``0`` if undrafted). Absence from the pinned 1996-2025
  draft window after its class date is provably undrafted (scout S05);
  undrafted and not-yet-drafted both encode as all-zero here.
* Combine (``lagged-tracking-v2-1-release/combine.parquet`` rows, admissible
  iff ``known_as_of < origin``; on the pinned data ``known_as_of`` is July 1
  of the draft year except the 2020 draft class (44 rows at 2020-11-18,
  still before that season's 2020-12-22 opener)):
  ``height_minus_league_mean`` (league mean over combine heights with
  ``known_as_of < origin``, prefix-cached), ``wingspan_minus_height``,
  ``combine_present``.
* Prior-season tracking (``lagged_<season>.parquet``, source season =
  target season - 1 only, target >= 2014): 8 basketball-meaning features --
  ``usage_share``, ``touches_36``, ``drives_36``, ``contests_36``,
  ``deflections_36``, ``boxouts_36``, ``rim_def_fg_pct_diff``
  (``rim_fg_pct`` minus that file's league mean) and ``pullup_share``
  (``pullup_fga_36 / (pullup_fga_36 + catch_fga_36)``) -- plus
  ``tracking_present`` (row presence in the kept lagged file) and
  ``hustle_present``. Provenance fails closed (review #682-r1 B1): a row
  is kept ONLY if ``source_season`` and ``target_season`` are both
  present and satisfy source = file season - 1 and target = file season
  (missing/None/absent/non-integer/mismatched rows are dropped and
  counted, in the constructor and the loader, via one shared helper).
  ``hustle_present`` (lead decision, pre-fold): 1 iff the player has a
  kept tracking row AND the hustle trio (``contests_36``,
  ``deflections_36``, ``boxouts_36``) is fully populated in that season's
  file -- each column has at least one finite nonzero value among kept
  rows -- else 0. A trio channel whose file column is entirely zero or
  null that season is structurally missing: feature value 0 and
  ``hustle_present = 0`` for the season (on the pins the trio is fully
  populated from the 2018 target file; contests/deflections from 2016,
  ``boxouts_36`` structurally zero through the 2017 target). Missing ->
  ``0.0`` with the indicators carrying presence (never imputation beyond
  the documented 0-fill the frozen column contract requires). These
  season totals are a single retrospective capture in the pins; values
  are asserted to be the completed source season's totals by the
  ``source < target`` construction (scout S05 provenance caveat).

Leakage contract: every quantity above is computed from information known
strictly before the origin -- box games played AND observed before the
origin (via the wrapped walk), draft/combine rows with
``known_as_of < origin``, tracking from the lagged file of the origin's
own season (source completed before that season opener), and birthdate
*values* only inside the >= 20 prior-appearance gate under ADR-0078
(capture time ignored by design; mutating ``known_at`` never changes a
feature, and mutating a birthdate never affects a below-gate player).

Origins must be requested in nondecreasing order (the wrapped
``WalkEngine`` is monotonic), exactly as for the v1 providers. #666 origins
are historical (pre-Nov-2026 captures): the inner walk's strict-age cold
factors apply only when a birthdate's ``known_at`` precedes the origin, so
they are inert here, but a post-capture origin would need ADR-0078 review
before the channel rates could be trusted. Features,
fits (per July-1 refit origin) and per-origin aggregates (combine league
mean, tracking league means, universes) are cached; ``evict_before``
drops cached features/universes strictly before the given origin.

Fit-window decision (frozen here, cost reported in
``docs/research/m12-v2-features-issue-682.md``): ``v2_skills_config()``
uses ``SkillsConfig(history_start_season=2003,
fit_seasons=tuple(range(2003, 2021)))`` -- all pre-dev (< 2021), so the
past-only July-1 refit at any origin uses only fit targets already known
by then. Defaults elsewhere are unchanged. Once a refit origin is past
the last fit-season row's played/observed date, every later refit has
the identical eligible target set; the inner provider subclass below
reuses that saturated fit (with origin/refit fields rewritten) instead
of refitting identical targets -- an exact reuse, verified in tests
against ``fit_params_past_only``.
"""

from __future__ import annotations

import bisect
import hashlib
import math
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np
from numpy.typing import NDArray

from bil.models.m12_impact import SkillFeatures
from bil.models.m12_skills import (
    CHANNELS,
    SELECTION_CUTOFF,
    PlayerGame,
    SkillsConfig,
    age_attributes,
    season_of_date,
)
from bil.models.m12_skills_v2 import PastOnlyFit, PastOnlySkillProvider, refit_origin_for

if TYPE_CHECKING:
    from bil.data.draft_history import DraftRecord
    from bil.data.player_identity import AgeRecord
    from bil.models.m12_impact import PossessionPanel, SeasonTargets

VERSION = "m12-v2-features-issue-682-v2"
HISTORY_START_SEASON = 2003
V2_FIT_SEASONS: tuple[int, ...] = tuple(range(2003, 2021))
AGE_GATE_MIN_PRIOR_APPEARANCES = 20
AGE_CENTER = 27.0

CHANNEL_RATE_COLUMNS: tuple[str, ...] = tuple(c.name for c in CHANNELS)
CHANNEL_FALLBACK_COLUMNS: tuple[str, ...] = tuple(
    f"{name}_fallback" for name in CHANNEL_RATE_COLUMNS
)
AGE_COLUMNS: tuple[str, ...] = ("age_centered", "age_centered_sq", "age_gate")
DRAFT_COLUMNS: tuple[str, ...] = ("drafted", "log_pick", "second_round", "years_since_draft")
COMBINE_COLUMNS: tuple[str, ...] = (
    "height_minus_league_mean",
    "wingspan_minus_height",
    "combine_present",
)
TRACKING_FEATURE_COLUMNS: tuple[str, ...] = (
    "usage_share",
    "touches_36",
    "drives_36",
    "contests_36",
    "deflections_36",
    "boxouts_36",
    "rim_def_fg_pct_diff",
    "pullup_share",
)
HUSTLE_COLUMNS: tuple[str, ...] = ("contests_36", "deflections_36", "boxouts_36")
TRACKING_COLUMNS: tuple[str, ...] = (
    *TRACKING_FEATURE_COLUMNS,
    "tracking_present",
    "hustle_present",
)
V2_COLUMNS: tuple[str, ...] = (
    CHANNEL_RATE_COLUMNS
    + CHANNEL_FALLBACK_COLUMNS
    + AGE_COLUMNS
    + DRAFT_COLUMNS
    + COMBINE_COLUMNS
    + TRACKING_COLUMNS
)
V2_INDEX: dict[str, int] = {name: i for i, name in enumerate(V2_COLUMNS)}
ROOKIE_COLUMNS: tuple[str, ...] = DRAFT_COLUMNS + COMBINE_COLUMNS
ROOKIE_INDICES: tuple[int, ...] = tuple(V2_INDEX[name] for name in ROOKIE_COLUMNS)


def v2_skills_config(fit_seasons: Sequence[int] = V2_FIT_SEASONS) -> SkillsConfig:
    """Explicit #666 config: 2003 history start, pre-dev fit seasons only."""
    seasons = tuple(int(s) for s in fit_seasons)
    if not seasons or any(s >= 2021 for s in seasons):
        raise ValueError(f"v2 fit_seasons must be pre-dev (<2021), got {seasons}")
    return SkillsConfig(history_start_season=HISTORY_START_SEASON, fit_seasons=seasons)


def _pid_str(value: str | int) -> str:
    text = str(value).strip()
    try:
        return str(int(text))
    except ValueError:
        return text


def _pid_int(value: str | int) -> int | None:
    try:
        parsed = int(str(value).strip())
    except ValueError:
        return None
    return parsed if parsed > 0 else None


def _finite(value: Any, default: float = 0.0) -> float:
    if value is None:
        return default
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if math.isfinite(number) else default


def _tracking_provenance_ok(row: Mapping[str, Any], target_season: int) -> bool:
    """Fail-closed lagged-tracking provenance (review #682-r1 B1).

    Kept ONLY if both ``source_season`` and ``target_season`` are present
    and satisfy source = target - 1 / target = file season. Missing,
    None, absent-column, non-integer or mismatched values all drop.
    """
    source = row.get("source_season")
    target_value = row.get("target_season")
    if source is None or target_value is None:
        return False
    try:
        return int(source) == target_season - 1 and int(target_value) == target_season
    except (TypeError, ValueError):
        return False


@dataclass(frozen=True)
class CombineRecord:
    """One combine measurement row (processed combine.parquet grain)."""

    player_id: str
    height_in: float | None
    wingspan_in: float | None
    known_as_of: date


@dataclass(frozen=True, slots=True)
class FeaturesV2:
    """V2 feature vector for one player at one origin (finite, fixed order)."""

    player_id: str
    origin: date
    season: int
    skill: SkillFeatures
    values: tuple[float, ...]

    def __post_init__(self) -> None:
        if len(self.values) != len(V2_COLUMNS):
            raise ValueError(
                f"FeaturesV2 values length {len(self.values)} != V2_COLUMNS {len(V2_COLUMNS)}"
            )
        if not all(math.isfinite(v) for v in self.values):
            raise ValueError("FeaturesV2 values must all be finite")

    @property
    def prior_appearances(self) -> int:
        return self.skill.prior_appearances

    @property
    def fallbacks(self) -> tuple[bool, ...]:
        return self.skill.fallbacks

    def column(self, name: str) -> float:
        return self.values[V2_INDEX[name]]

    def vector(self) -> NDArray[np.float64]:
        return np.asarray(self.values, dtype=np.float64)


@dataclass(frozen=True)
class PriorExampleV2:
    """One prior-training example with a V2 feature vector (mirrors v1)."""

    player_id: int
    features: NDArray[np.float64]  # (len(V2_COLUMNS),) finite, V2_COLUMNS order
    target_off: float
    target_def: float
    exposure_off: float
    exposure_def: float
    prior_appearances: int = 1
    season: int = 0
    skill: SkillFeatures | None = None

    @property
    def values(self) -> NDArray[np.float64]:
        return self.features


class _SaturatingPastOnlyProvider(PastOnlySkillProvider):
    """PastOnly provider with exact saturated-refit reuse (see module doc)."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        fit_rows = [
            max(row.game_date, row.effective_observed_date)
            for row in self.rows
            if row.season_start_year in self.config.fit_seasons
        ]
        self._fit_saturation: date | None = max(fit_rows) if fit_rows else None

    @property
    def fit_saturation(self) -> date | None:
        return self._fit_saturation

    def fit_at(self, origin: date) -> PastOnlyFit:
        refit = refit_origin_for(origin)
        cached = self._fits.get(refit)
        if cached is not None:
            return cached
        if self._fit_saturation is not None and refit > self._fit_saturation:
            for prior_refit in sorted(self._fits):
                prior = self._fits[prior_refit]
                if prior.refit_origin > self._fit_saturation:
                    copied = PastOnlyFit(
                        origin=origin,
                        refit_origin=refit,
                        params=dict(prior.params),
                        age_factors=dict(prior.age_factors),
                        age_factor_evidence={
                            key: dict(value) for key, value in prior.age_factor_evidence.items()
                        },
                        fit_targets=dict(prior.fit_targets),
                        fit_cold_rows=dict(prior.fit_cold_rows),
                        eligible_target_games=prior.eligible_target_games,
                        fixed_init_channels=prior.fixed_init_channels,
                        cadence=prior.cadence,
                    )
                    self._fits[refit] = copied
                    return copied
        return super().fit_at(origin)


class V2FeatureProvider:
    """``FeaturesV2`` provider wrapping ``PastOnlySkillProvider`` (#636).

    Constructor inputs are plain mappings (no filesystem access) so tests
    can inject synthetic draft/combine/tracking/age records; use the
    ``load_*`` helpers below for the pinned real artifacts.
    """

    def __init__(
        self,
        rows: Sequence[PlayerGame] | None = None,
        *,
        ages: Mapping[int, AgeRecord] | None = None,
        draft_records: Mapping[str, DraftRecord] | None = None,
        combine_records: Mapping[str, CombineRecord | Sequence[CombineRecord]] | None = None,
        tracking_by_season: Mapping[int, Mapping[str | int, Mapping[str, Any]]] | None = None,
        config: SkillsConfig | None = None,
        selection_map: Mapping[str, str] | None = None,
        selection_cutoff: date = SELECTION_CUTOFF,
        inner: PastOnlySkillProvider | None = None,
    ) -> None:
        if inner is None:
            if rows is None:
                raise ValueError("V2FeatureProvider needs player-game rows or an inner provider")
            cfg = config or v2_skills_config()
            if any(s >= 2021 for s in cfg.fit_seasons):
                raise ValueError(f"v2 fit_seasons must be pre-dev (<2021), got {cfg.fit_seasons}")
            inner = _SaturatingPastOnlyProvider(
                list(rows),
                ages=ages,
                selection_map=selection_map,
                selection_cutoff=selection_cutoff,
                config=cfg,
            )
        elif any(s >= 2021 for s in inner.config.fit_seasons):
            raise ValueError(
                f"v2 fit_seasons must be pre-dev (<2021), got {inner.config.fit_seasons}"
            )
        self._inner = inner
        self.ages: Mapping[int, AgeRecord] = ages if ages is not None else (inner.ages or {})
        self.draft_records: dict[str, DraftRecord] = {
            _pid_str(pid): record for pid, record in (draft_records or {}).items()
        }
        normalized_combine: dict[str, tuple[CombineRecord, ...]] = {}
        for pid, value in (combine_records or {}).items():
            records = (value,) if isinstance(value, CombineRecord) else tuple(value)
            normalized_combine[_pid_str(pid)] = tuple(sorted(records, key=lambda r: r.known_as_of))
        self.combine_records = normalized_combine
        self._combine_dates: dict[str, list[date]] = {
            pid: [record.known_as_of for record in records]
            for pid, records in normalized_combine.items()
        }
        # League-mean height prefix over combine rows with a finite height.
        height_rows = sorted(
            (record.known_as_of, float(record.height_in))
            for records in normalized_combine.values()
            for record in records
            if record.height_in is not None and math.isfinite(float(record.height_in))
        )
        self._league_height_dates: list[date] = [day for day, _ in height_rows]
        self._league_height_prefix: list[float] = [0.0]
        for _, height in height_rows:
            self._league_height_prefix.append(self._league_height_prefix[-1] + height)
        self._league_mean_cache: dict[date, float | None] = {}
        # Tracking rows normalized; provenance fails closed (B1): only
        # rows with present, matching source/target seasons are kept.
        self.tracking_by_season: dict[int, dict[str, dict[str, Any]]] = {}
        self.tracking_dropped_rows = 0
        for season, players in (tracking_by_season or {}).items():
            target = int(season)
            season_rows: dict[str, dict[str, Any]] = {}
            for raw_pid, row in players.items():
                if not _tracking_provenance_ok(row, target):
                    self.tracking_dropped_rows += 1
                    continue
                season_rows[_pid_str(raw_pid)] = dict(row)
            self.tracking_by_season[target] = season_rows
        # Season-file hustle-trio population (lead decision): populated
        # iff every trio column has a finite nonzero value among kept rows.
        self._hustle_populated: dict[int, bool] = {
            target: all(
                any(_finite(row.get(column)) != 0.0 for row in season_rows.values())
                for column in HUSTLE_COLUMNS
            )
            for target, season_rows in self.tracking_by_season.items()
        }
        self._rim_mean_cache: dict[int, float | None] = {}
        self._cache: dict[tuple[date, str], FeaturesV2] = {}
        self._universe_cache: dict[date, list[str]] = {}
        self._features_calls = 0
        self._cache_hits = 0
        self._features_seconds = 0.0

    @property
    def inner(self) -> PastOnlySkillProvider:
        return self._inner

    @property
    def config(self) -> SkillsConfig:
        return self._inner.config

    def fit_at(self, origin: date) -> PastOnlyFit:
        return self._inner.fit_at(origin)

    @property
    def fits(self) -> dict[date, PastOnlyFit]:
        return self._inner.fits

    def diagnostics(self) -> dict[str, Any]:
        saturation = (
            self._inner.fit_saturation
            if isinstance(self._inner, _SaturatingPastOnlyProvider)
            else None
        )
        return {
            "features_calls": self._features_calls,
            "cache_hits": self._cache_hits,
            "cached_features": len(self._cache),
            "features_seconds": self._features_seconds,
            "fit_refits": len(self._inner.fits),
            "fit_saturation": saturation.isoformat() if saturation is not None else None,
            "draft_records": len(self.draft_records),
            "combine_players": len(self.combine_records),
            "tracking_seasons": sorted(self.tracking_by_season),
            "tracking_dropped_rows": self.tracking_dropped_rows,
            "hustle_populated_seasons": sorted(
                season for season, populated in self._hustle_populated.items() if populated
            ),
        }

    def features(self, player_id: str, origin: date) -> FeaturesV2:
        started = time.perf_counter()
        self._features_calls += 1
        pid = str(player_id)
        key = (origin, pid)
        cached = self._cache.get(key)
        if cached is not None:
            self._cache_hits += 1
            self._features_seconds += time.perf_counter() - started
            return cached
        skill = self._inner.features(pid, origin)
        season = season_of_date(origin)
        values: list[float] = []
        for index, rate in enumerate(skill.rates):
            if rate is not None and math.isfinite(rate):
                values.append(float(rate))
            else:
                league = skill.league_rates[index]
                values.append(
                    float(league) if league is not None and math.isfinite(league) else 0.0
                )
        values.extend(1.0 if fallback else 0.0 for fallback in skill.fallbacks)
        values.extend(self._age_values(pid, origin, skill.prior_appearances))
        values.extend(self._draft_values(pid, origin, season))
        values.extend(self._combine_values(pid, origin))
        values.extend(self._tracking_values(pid, season))
        result = FeaturesV2(
            player_id=pid, origin=origin, season=season, skill=skill, values=tuple(values)
        )
        self._cache[key] = result
        self._features_seconds += time.perf_counter() - started
        return result

    def universe(self, origin: date) -> list[str]:
        cached = self._universe_cache.get(origin)
        if cached is not None:
            return list(cached)
        result = self._inner.universe(origin)
        self._universe_cache[origin] = list(result)
        return result

    def evict_before(self, origin: date) -> None:
        self._inner.evict_before(origin)
        for key in [k for k in self._cache if k[0] < origin]:
            del self._cache[key]
        for day in [d for d in self._universe_cache if d < origin]:
            del self._universe_cache[day]
        for day in [d for d in self._league_mean_cache if d < origin]:
            del self._league_mean_cache[day]
        # Rim means are keyed by target season from a completed source
        # season; retaining them cannot leak (no origin can revisit a
        # season after the monotonic engine has passed it).

    # -- column groups ----------------------------------------------------

    def _age_values(
        self, player_id: str, origin: date, prior_appearances: int
    ) -> tuple[float, float, float]:
        if prior_appearances < AGE_GATE_MIN_PRIOR_APPEARANCES:
            return (0.0, 0.0, 0.0)
        pid = _pid_int(player_id)
        if pid is None or pid not in self.ages:
            return (0.0, 0.0, 0.0)
        record = self.ages[pid]
        if record.status != "verified" or record.birth_date is None:
            return (0.0, 0.0, 0.0)
        proxy, _strict, _status = age_attributes(self.ages, player_id, origin)
        if proxy is None or not math.isfinite(proxy) or proxy <= 0:
            return (0.0, 0.0, 0.0)
        centered = proxy - AGE_CENTER
        return (centered, centered * centered, 1.0)

    def _draft_values(
        self, player_id: str, origin: date, season: int
    ) -> tuple[float, float, float, float]:
        record = self.draft_records.get(_pid_str(player_id))
        if record is None or not record.known_as_of < origin or record.overall_pick <= 0:
            return (0.0, 0.0, 0.0, 0.0)
        second = record.round_number == 2 or (
            record.round_number is None and record.overall_pick > 30
        )
        years = min(10, max(0, season - record.draft_year))
        return (1.0, math.log1p(float(record.overall_pick)), 1.0 if second else 0.0, float(years))

    def _league_height_mean(self, origin: date) -> float | None:
        if origin in self._league_mean_cache:
            return self._league_mean_cache[origin]
        count = bisect.bisect_left(self._league_height_dates, origin)
        mean = self._league_height_prefix[count] / count if count > 0 else None
        self._league_mean_cache[origin] = mean
        return mean

    def _combine_values(self, player_id: str, origin: date) -> tuple[float, float, float]:
        pid = _pid_str(player_id)
        records = self.combine_records.get(pid)
        if not records:
            return (0.0, 0.0, 0.0)
        index = bisect.bisect_left(self._combine_dates[pid], origin) - 1
        if index < 0:
            return (0.0, 0.0, 0.0)
        record = records[index]
        height_diff = 0.0
        span_diff = 0.0
        if record.height_in is not None and math.isfinite(float(record.height_in)):
            mean = self._league_height_mean(origin)
            if mean is not None:
                height_diff = float(record.height_in) - mean
            if record.wingspan_in is not None and math.isfinite(float(record.wingspan_in)):
                span_diff = float(record.wingspan_in) - float(record.height_in)
        return (height_diff, span_diff, 1.0)

    def _rim_mean(self, season: int) -> float | None:
        if season in self._rim_mean_cache:
            return self._rim_mean_cache[season]
        values: list[float] = []
        for row in self.tracking_by_season.get(season, {}).values():
            raw = row.get("rim_fg_pct")
            if raw is None:
                continue
            try:
                number = float(raw)
            except (TypeError, ValueError):
                continue
            if math.isfinite(number):
                values.append(number)
        mean = sum(values) / len(values) if values else None
        self._rim_mean_cache[season] = mean
        return mean

    def _tracking_values(self, player_id: str, season: int) -> tuple[float, ...]:
        row = self.tracking_by_season.get(season, {}).get(_pid_str(player_id))
        if row is None:
            return (0.0,) * len(TRACKING_COLUMNS)
        rim_mean = self._rim_mean(season)
        rim_raw = row.get("rim_fg_pct")
        rim_diff = (
            float(rim_raw) - rim_mean
            if rim_raw is not None and math.isfinite(float(rim_raw)) and rim_mean is not None
            else 0.0
        )
        pullup = row.get("pullup_fga_36")
        catch = row.get("catch_fga_36")
        pullup_share = 0.0
        if (
            pullup is not None
            and catch is not None
            and math.isfinite(float(pullup))
            and math.isfinite(float(catch))
            and float(pullup) + float(catch) > 0
        ):
            pullup_share = float(pullup) / (float(pullup) + float(catch))
        direct = {
            "usage_share": _finite(row.get("usage_share")),
            "touches_36": _finite(row.get("touches_36")),
            "drives_36": _finite(row.get("drives_36")),
            "contests_36": _finite(row.get("contests_36")),
            "deflections_36": _finite(row.get("deflections_36")),
            "boxouts_36": _finite(row.get("boxouts_36")),
            "rim_def_fg_pct_diff": rim_diff,
            "pullup_share": pullup_share,
        }
        hustle_present = 1.0 if self._hustle_populated.get(season, False) else 0.0
        return tuple(direct[name] for name in TRACKING_FEATURE_COLUMNS) + (1.0, hustle_present)


def build_prior_examples_v2(
    panel_base: PossessionPanel,
    provider: V2FeatureProvider,
    targets_by_season: Mapping[int, SeasonTargets],
    seasons: Sequence[int],
) -> list[PriorExampleV2]:
    """One V2 example per player-season: features at season start -> RAPM.

    Mirrors v1 ``build_prior_examples`` exactly (origin = first regular
    possession known date of the season; players with no exposure on
    either side skipped), but each example carries the finite
    ``V2_COLUMNS`` vector from a ``V2FeatureProvider``.
    """
    examples: list[PriorExampleV2] = []
    for season in seasons:
        target = targets_by_season[int(season)]
        mask = panel_base.regular & (panel_base.season == season)
        if not bool(mask.any()):
            raise ValueError(f"no regular possessions in prior-fit season {season}")
        origin_ord = int(np.min(panel_base.known_ord[mask]))
        origin = date.fromordinal(origin_ord)
        for pos, pid in enumerate(panel_base.player_ids):
            if target.exposure_off[pos] <= 0 and target.exposure_def[pos] <= 0:
                continue
            feats = provider.features(str(pid), origin)
            if not isinstance(feats, FeaturesV2):
                raise TypeError(
                    "build_prior_examples_v2 requires a V2FeatureProvider "
                    f"(features returned {type(feats).__name__})"
                )
            examples.append(
                PriorExampleV2(
                    player_id=int(pid),
                    features=np.asarray(feats.values, dtype=np.float64),
                    target_off=float(target.off[pos]),
                    target_def=float(target.dfn[pos]),
                    exposure_off=float(target.exposure_off[pos]),
                    exposure_def=float(target.exposure_def[pos]),
                    prior_appearances=int(feats.prior_appearances),
                    season=int(season),
                    skill=feats.skill,
                )
            )
    return examples


# --- pinned-artifact loaders (explicit calls only; no import-time I/O) ------


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_draft_records(data_root: Path) -> tuple[dict[str, DraftRecord], dict[str, Any]]:
    """Pinned draft history (SHA-verified) keyed by player-id string."""
    from bil.data.draft_history import draft_coverage_years, load_draft_history

    directory = data_root / "raw" / "nba-draft-2026-12-07"
    digests: dict[str, str] = {}
    records = load_draft_history(directory, verify=True, digests=digests)
    first_year, last_year = draft_coverage_years(directory)
    info: dict[str, Any] = {
        "directory": str(directory),
        "records": len(records),
        "first_draft_year": first_year,
        "last_draft_year": last_year,
        "verified_files": len(digests),
        "manifest_sha256": digests.get(str(directory / "manifest.json")),
    }
    return records, info


def load_combine_records(path: Path) -> tuple[dict[str, tuple[CombineRecord, ...]], dict[str, Any]]:
    """Processed combine rows grouped by player (known_as_of sorted)."""
    import duckdb

    if not path.is_file():
        raise FileNotFoundError(f"combine parquet missing: {path}")
    with duckdb.connect() as connection:
        connection.execute("SET threads = 2")
        rows = connection.execute(
            "SELECT player_id, height_wo_shoes, wingspan, known_as_of "
            f"FROM read_parquet('{path}') WHERE player_id > 0 AND known_as_of IS NOT NULL "
            "ORDER BY player_id, known_as_of"
        ).fetchall()
    grouped: dict[str, list[CombineRecord]] = {}
    for pid, height, wingspan, known in rows:
        record = CombineRecord(
            player_id=str(int(pid)),
            height_in=None if height is None else float(height),
            wingspan_in=None if wingspan is None else float(wingspan),
            known_as_of=known if isinstance(known, date) else date.fromisoformat(str(known)[:10]),
        )
        grouped.setdefault(record.player_id, []).append(record)
    info = {
        "path": str(path),
        "sha256": _sha256_file(path),
        "rows": len(rows),
        "players": len(grouped),
    }
    return {pid: tuple(records) for pid, records in grouped.items()}, info


def load_tracking_by_season(
    directory: Path, seasons: Sequence[int]
) -> tuple[dict[int, dict[str, dict[str, Any]]], dict[str, Any]]:
    """Lagged tracking rows per target season (source = season - 1 only)."""
    import duckdb

    out: dict[int, dict[str, dict[str, Any]]] = {}
    info: dict[str, Any] = {"seasons": {}, "gaps": []}
    for season in seasons:
        target = int(season)
        path = directory / f"lagged_{target}.parquet"
        if not path.is_file():
            out[target] = {}
            info["gaps"].append(f"{target}: no lagged parquet at {path}")
            continue
        with duckdb.connect() as connection:
            connection.execute("SET threads = 2")
            cursor = connection.execute(f"SELECT * FROM read_parquet('{path}')")
            columns = [d[0] for d in cursor.description]
            raw_rows = cursor.fetchall()
        season_rows: dict[str, dict[str, Any]] = {}
        dropped = 0
        for values in raw_rows:
            row = dict(zip(columns, values, strict=True))
            pid = _pid_int(row.get("player_id", ""))
            if pid is None:
                dropped += 1
                continue
            if not _tracking_provenance_ok(row, target):
                dropped += 1
                continue
            season_rows[str(pid)] = row
        out[target] = season_rows
        info["seasons"][str(target)] = {
            "path": str(path),
            "sha256": _sha256_file(path),
            "rows": len(raw_rows),
            "kept": len(season_rows),
            "dropped": dropped,
        }
    return out, info


__all__ = [
    "AGE_CENTER",
    "AGE_COLUMNS",
    "AGE_GATE_MIN_PRIOR_APPEARANCES",
    "CHANNEL_FALLBACK_COLUMNS",
    "CHANNEL_RATE_COLUMNS",
    "COMBINE_COLUMNS",
    "CombineRecord",
    "DRAFT_COLUMNS",
    "FeaturesV2",
    "HISTORY_START_SEASON",
    "HUSTLE_COLUMNS",
    "PriorExampleV2",
    "ROOKIE_COLUMNS",
    "ROOKIE_INDICES",
    "TRACKING_COLUMNS",
    "TRACKING_FEATURE_COLUMNS",
    "V2_COLUMNS",
    "V2_FIT_SEASONS",
    "V2_INDEX",
    "VERSION",
    "V2FeatureProvider",
    "build_prior_examples_v2",
    "load_combine_records",
    "load_draft_records",
    "load_tracking_by_season",
    "v2_skills_config",
]
