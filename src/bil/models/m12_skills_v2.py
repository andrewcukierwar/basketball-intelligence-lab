"""Past-only parent fit and forecast-row separation for #546 skills (#636, v2).

Additive versioned path. The frozen v1 modules (``m12_skills``, ``m12_impact``)
are imported, never modified, so archived v1 outputs reproduce unchanged.

Defect repaired here (see ``docs/research/m12-skills-pastonly-issue-636.md``):
v1 ``fit_params`` selects per-channel (half-life, shrinkage) and rookie age
factors on the 2019--20 and 2020--21 fit seasons and ``m12_impact`` supplies
that single fit to *every* origin, including prior-training snapshots at the
2019 and 2020 season openings -- before most of those fit targets were
played, let alone known. Changing a synthetic next-day 3P result moves the
prior-day skill input (0.50009 -> 0.64286).

Past-only scheme (frozen constants):

* Refit cadence ``season_opening_july1``: the parent fit admissible at an
  origin ``O`` is refit at ``date(season_of_date(O), 7, 1)`` and uses only
  fit-season target games whose played date *and* observed (known) date are
  strictly before that refit origin. Fit seasons remain the v1
  ``SkillsConfig.fit_seasons`` (2019, 2020); the repair is purely temporal,
  so at origins on/after 2021-07-01 the past-only fit equals the v1 fit
  *when no fit-season row has an observed/known date on or after the refit
  origin* (in the current pins ``observed_date`` is ``None``, so effective
  observed dates are the played dates, all before 2021-07-01).
* Until eligible informative targets exist for a channel, that channel uses
  the declared fixed initialization (half-life 90 days, middle grid ``k`` --
  the v1 ``default_params``), never a fit on future targets.
* Channel arm selection / uncertainty holdbacks are admissible only at
  origins on/after the existing 2023-07-01 cutoff (dev 2021--23 known by
  then); earlier origins use the candidate arm, provisionally labelled.
  Rookie age factors are computed from past-only cold rows and passed at
  *every* origin; the walk engine applies them only when a strict
  (capture-bound) age exists at the origin -- inert on the historical pins
  (age captures are 2026, after every historical origin), as in v1.
* Forecast rows are separated from scoring-only participants: the forecast
  table contains only prior-evidence rows (legacy unflagged rows only via
  explicit ``allow_legacy_unflagged=True`` opt-in); appearance-only rows
  (realized participation on the origin date without strictly-earlier
  evidence) are exported separately and never feed forecast inputs.
  Duplicate, conflicting (key dropped entirely), late
  (``residual_fit_through >= origin_date``, checked inside the partition;
  the field itself is required, so omitting it is ``MISSING_FIELD``),
  unpinned or flag-missing rating rows are rejected with typed
  reasons retained per row. (Pace rows have no fit-through field — their
  cutoff *is* the origin — so no late mirror applies there.) Loaders require a SHA-256 pin by default
  (``require_pin=True``; explicit opt-out only for synthetic fixtures).
"""

from __future__ import annotations

import csv
import hashlib
import math
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from enum import StrEnum
from pathlib import Path
from typing import Any

from bil.data.player_identity import AgeRecord
from bil.models.m12_impact import (
    PriorExample,
    SeasonTargets,
    SkillFeatures,
    build_prior_examples,
    extract_skill_features,
)
from bil.models.m12_skills import (
    AGE_BANDS,
    CHANNELS,
    SELECTION_CUTOFF,
    ChannelParams,
    PlayerGame,
    SkillsConfig,
    WalkEngine,
    age_attributes,
    age_band,
    binomial_poisson_nll,
    channel_observation,
    default_params,
    season_of_date,
)

VERSION = "m12-skills-pastonly-issue-636-v2"
REFIT_CADENCE = "season_opening_july1"
FIXED_INIT_HALF_LIFE_DAYS = 90.0  # declared initialization, not fit on any target
SELECTION_STATUS_PROVISIONAL = "candidate_provisional_pre_cutoff"
SELECTION_STATUS_SELECTED = "selected_post_cutoff"
SELECTION_STATUS_NO_MAP = "candidate_no_selection_supplied_post_cutoff"


def refit_origin_for(origin: date) -> date:
    """Frozen cadence: latest season-opening July 1 on or before ``origin``."""
    return date(season_of_date(origin), 7, 1)


def fixed_init_params(config: SkillsConfig | None = None) -> dict[str, ChannelParams]:
    """Declared pre-fit initialization (v1 ``default_params`` values)."""
    cfg = config or SkillsConfig()
    init = default_params(cfg)
    for param in init.values():
        if param.half_life_days != FIXED_INIT_HALF_LIFE_DAYS or param.fit_rows != 0:
            raise AssertionError("fixed-init constants differ from default_params")
    return init


@dataclass(frozen=True)
class PastOnlyFit:
    """Parent fit admissible at ``origin`` under the frozen cadence."""

    origin: date
    refit_origin: date
    params: dict[str, ChannelParams]
    age_factors: dict[tuple[str, str], float]
    age_factor_evidence: dict[tuple[str, str], dict[str, float]]
    fit_targets: dict[str, int]
    fit_cold_rows: dict[str, int]
    eligible_target_games: int
    fixed_init_channels: tuple[str, ...]
    cadence: str = REFIT_CADENCE


def fit_params_past_only(
    rows: Sequence[PlayerGame],
    origin: date,
    *,
    ages: Mapping[int, AgeRecord] | None = None,
    config: SkillsConfig | None = None,
) -> PastOnlyFit:
    """Per-channel (half-life, k) and rookie age factors from past targets only.

    Eligibility (target maturity): a fit-season target game contributes only
    when both its played date and its observed/known date are strictly
    before ``refit_origin_for(origin)``. The feature side of each target is
    the strictly-prior walk state at the target date, exactly as in v1
    ``fit_params``; the only change is this temporal eligibility filter.
    Channels with no eligible informative target keep the fixed
    initialization and are listed in ``fixed_init_channels``.
    """
    cfg = config or SkillsConfig()
    refit_origin = refit_origin_for(origin)
    engine = WalkEngine(rows, cfg)
    totals: dict[tuple[str, str, float | None, float], list[float]] = defaultdict(
        lambda: [0.0, 0.0, 0.0]
    )
    cold_num: dict[tuple[str, str], float] = defaultdict(float)
    cold_expected: dict[tuple[str, str], float] = defaultdict(float)
    fit_targets: Counter[str] = Counter()
    cold_rows: Counter[str] = Counter()
    by_date: dict[date, list[PlayerGame]] = defaultdict(list)
    eligible_games = 0
    for row in engine.rows:
        if (
            row.season_start_year in cfg.fit_seasons
            and row.game_date < refit_origin
            and row.effective_observed_date < refit_origin
        ):
            by_date[row.game_date].append(row)
            eligible_games += 1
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
                if raw.career[1] <= 0:
                    cold_rows[spec.name] += 1
                    cold_num[(spec.name, band)] += obs[0]
                    cold_expected[(spec.name, band)] += league * obs[1]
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
    init = fixed_init_params(cfg)
    params: dict[str, ChannelParams] = {}
    fixed_init: list[str] = []
    for spec in CHANNELS:
        best: tuple[float, float | None, float, int] | None = None
        for hl in half_lives:
            for k in cfg.k_grid(spec.kind):
                found = totals.get((spec.name, spec.kind, hl, k))
                if found is None or found[1] <= 0:
                    continue
                loss = found[0] / found[1]
                if best is None or loss < best[0] - 1e-12:
                    best = (loss, hl, k, int(found[2]))
        if best is None:
            params[spec.name] = init[spec.name]
            fixed_init.append(spec.name)
        else:
            params[spec.name] = ChannelParams(spec.name, best[1], best[2], best[3], best[0])
    age_factors: dict[tuple[str, str], float] = {}
    evidence: dict[tuple[str, str], dict[str, float]] = {}
    for spec in CHANNELS:
        for band_name in AGE_BANDS:
            num = cold_num.get((spec.name, band_name), 0.0)
            expected = cold_expected.get((spec.name, band_name), 0.0)
            evidence[(spec.name, band_name)] = {"events": num, "expected_events": expected}
            if expected >= cfg.age_factor_min_expected:
                factor = (num + cfg.age_factor_prior_events) / (
                    expected + cfg.age_factor_prior_events
                )
                age_factors[(spec.name, band_name)] = min(
                    max(factor, cfg.age_factor_clip[0]), cfg.age_factor_clip[1]
                )
            else:
                age_factors[(spec.name, band_name)] = 1.0
    return PastOnlyFit(
        origin=origin,
        refit_origin=refit_origin,
        params=params,
        age_factors=age_factors,
        age_factor_evidence=evidence,
        fit_targets=dict(fit_targets),
        fit_cold_rows=dict(cold_rows),
        eligible_target_games=eligible_games,
        fixed_init_channels=tuple(fixed_init),
    )


@dataclass(frozen=True)
class SelectionDecision:
    effective_map: Mapping[str, str] | None
    status: str
    admissible: bool


def admissible_selection(
    origin: date,
    selection_map: Mapping[str, str] | None = None,
    cutoff: date = SELECTION_CUTOFF,
) -> SelectionDecision:
    """Dev selection/holdback apply only at origins on/after ``cutoff``."""
    if origin < cutoff:
        return SelectionDecision(None, SELECTION_STATUS_PROVISIONAL, False)
    if selection_map is None:
        return SelectionDecision(None, SELECTION_STATUS_NO_MAP, False)
    return SelectionDecision(selection_map, SELECTION_STATUS_SELECTED, True)


def prior_season_exposure(
    prior_seasons: Sequence[int],
    *,
    fit_seasons: Sequence[int] = (2019, 2020),
) -> list[dict[str, Any]]:
    """Per prior-fit season: which fit seasons were eligible at its snapshot.

    A prior-training snapshot taken in season ``S`` (refit origin
    ``date(S, 7, 1)``) is affected by the v1 defect when not every fit
    season's targets were already known, i.e. when the v1 fit used targets
    after the snapshot's refit origin.
    """
    out: list[dict[str, Any]] = []
    fit_complete = date(max(fit_seasons) + 1, 7, 1)
    for season in prior_seasons:
        snapshot_refit = refit_origin_for(date(int(season), 10, 1))
        eligible = [fs for fs in fit_seasons if date(fs + 1, 7, 1) <= snapshot_refit]
        out.append(
            {
                "season": int(season),
                "snapshot_refit_origin": snapshot_refit.isoformat(),
                "eligible_fit_seasons": eligible,
                "used_fixed_init": not eligible,
                "affected_by_v1_fit": snapshot_refit < fit_complete,
            }
        )
    return out


class PastOnlySkillProvider:
    """``SkillProvider`` protocol with past-only parent fits (#548-compatible).

    Origins must be requested in nondecreasing order (the underlying
    ``WalkEngine`` is monotonic), exactly as for ``WalkSkillProvider``.
    Parent fits are cached by refit origin; a cached fit depends only on
    targets known before its refit origin, so populating the cache from a
    later origin can never change an earlier origin's features.
    """

    def __init__(
        self,
        rows: Sequence[PlayerGame],
        *,
        ages: Mapping[int, AgeRecord] | None = None,
        selection_map: Mapping[str, str] | None = None,
        selection_cutoff: date = SELECTION_CUTOFF,
        config: SkillsConfig | None = None,
    ) -> None:
        self.rows = list(rows)
        self.ages = ages
        self.selection_map = selection_map
        self.selection_cutoff = selection_cutoff
        self.config = config or SkillsConfig()
        self.engine = WalkEngine(self.rows, self.config)
        self._fits: dict[date, PastOnlyFit] = {}
        self._cache: dict[tuple[date, str], SkillFeatures] = {}

    def fit_at(self, origin: date) -> PastOnlyFit:
        key = refit_origin_for(origin)
        cached = self._fits.get(key)
        if cached is None:
            cached = fit_params_past_only(self.rows, origin, ages=self.ages, config=self.config)
            self._fits[key] = cached
        return cached

    @property
    def fits(self) -> dict[date, PastOnlyFit]:
        return dict(self._fits)

    def features(self, player_id: str, origin: date) -> SkillFeatures:
        key = (origin, str(player_id))
        cached = self._cache.get(key)
        if cached is not None:
            return cached
        fit = self.fit_at(origin)
        decision = admissible_selection(origin, self.selection_map, self.selection_cutoff)
        state = self.engine.snapshot(
            str(player_id),
            origin,
            season_of_date(origin),
            fit.params,
            ages=self.ages,
            age_factors=fit.age_factors,
            team_id_query=None,
        )
        feats = extract_skill_features(state, selection_map=decision.effective_map)
        self._cache[key] = feats
        return feats

    def universe(self, origin: date) -> list[str]:
        self.engine.advance_to(origin)
        return self.engine.universe(origin, season_of_date(origin))

    def forecast_population(
        self, origin: date, appearing_player_ids: Iterable[str]
    ) -> ForecastSplit:
        """Prior-evidence forecast population split from realized appearances."""
        return separate_forecast_population(self.universe(origin), appearing_player_ids)

    def evict_before(self, origin: date) -> None:
        # Feature cache only. Parent fits are pure functions of targets known
        # before their refit origin; retaining them cannot leak future data.
        stale = [k for k in self._cache if k[0] < origin]
        for key in stale:
            del self._cache[key]


def build_prior_examples_pastonly(
    panel: Any,
    rows: Sequence[PlayerGame],
    targets_by_season: Mapping[int, SeasonTargets],
    seasons: Sequence[int],
    *,
    ages: Mapping[int, AgeRecord] | None = None,
    config: SkillsConfig | None = None,
) -> tuple[list[PriorExample], dict[str, PastOnlyFit]]:
    """#548 prior-training examples rebuilt with past-only parent fits."""
    provider = PastOnlySkillProvider(rows, ages=ages, config=config)
    examples = build_prior_examples(panel, provider, targets_by_season, seasons)
    fits = {key.isoformat(): value for key, value in sorted(provider.fits.items())}
    return examples, fits


# --- forecast-row separation / typed rejection --------------------------------


class RowDisposition(StrEnum):
    FORECAST_PRIOR_EVIDENCE = "forecast_prior_evidence"
    SCORING_ONLY_APPEARANCE = "scoring_only_appearance"
    FORECAST_UNFLAGGED = "forecast_unflagged_legacy_no_universe_flags"


class RowRejectReason(StrEnum):
    DUPLICATE_KEY = "duplicate_key"
    CONFLICTING_VALUES = "conflicting_values"
    LATE_ORIGIN = "late_origin"
    UNPINNED_HASH = "unpinned_hash"
    MISSING_FIELD = "missing_field"
    NON_FINITE_VALUE = "non_finite_value"
    INVALID_UNIVERSE_FLAGS = "invalid_universe_flags"
    PARSE_ERROR = "parse_error"


class ForecastRowError(ValueError):
    """Typed rejection of a rating/pace forecast row, with reason retained."""

    def __init__(self, reason: RowRejectReason, detail: str) -> None:
        self.reason = reason
        self.detail = detail
        super().__init__(f"{reason.value}: {detail}")


@dataclass(frozen=True)
class RejectedRow:
    row_index: int
    key: str
    reason: RowRejectReason
    detail: str


@dataclass(frozen=True)
class RatingRowV2:
    player_id: int
    origin_date: date
    fold_label: str
    season_start_year: int | None
    net: float
    prior_net: float
    intercept: float
    prior_appearances: int
    team_at_origin: str
    in_prior_evidence_universe: bool | None
    appearing_on_origin_date: bool | None
    fallback_status: str | None = None

    @property
    def disposition(self) -> RowDisposition:
        if self.in_prior_evidence_universe is None:
            return RowDisposition.FORECAST_UNFLAGGED
        if self.in_prior_evidence_universe:
            return RowDisposition.FORECAST_PRIOR_EVIDENCE
        return RowDisposition.SCORING_ONLY_APPEARANCE

    @property
    def core_values(self) -> tuple[float, float, float, int, str]:
        return (
            self.net,
            self.prior_net,
            self.intercept,
            self.prior_appearances,
            self.team_at_origin,
        )


@dataclass(frozen=True)
class ForecastSplit:
    forecast_player_ids: tuple[str, ...]
    scoring_only_player_ids: tuple[str, ...]
    forecast_and_appearing_player_ids: tuple[str, ...]


def separate_forecast_population(
    prior_evidence_ids: Iterable[str], appearing_ids: Iterable[str]
) -> ForecastSplit:
    """Forecast population (known before origin) vs scoring-only participants."""
    prior = {str(p) for p in prior_evidence_ids}
    appearing = {str(p) for p in appearing_ids}
    return ForecastSplit(
        forecast_player_ids=tuple(sorted(prior)),
        scoring_only_player_ids=tuple(sorted(appearing - prior)),
        forecast_and_appearing_player_ids=tuple(sorted(prior & appearing)),
    )


RATING_REQUIRED_FIELDS = (
    "player_id",
    "origin_date",
    "net_per100",
    "prior_off_per100",
    "prior_def_per100",
    "scoring_intercept_per100",
    "prior_appearances",
    "fold_label",
    # Required so the late-origin check inside the partition can never be
    # skipped by omitting the column: missing/empty -> MISSING_FIELD.
    "residual_fit_through",
)


@dataclass(frozen=True)
class RatingPartition:
    forecast_table: dict[tuple[str, int], dict[int, RatingRowV2]]
    scoring_only_rows: tuple[RatingRowV2, ...]
    rejected_rows: tuple[RejectedRow, ...]
    audit_counts: dict[str, int] = field(default_factory=dict)


def _parse_bool(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in ("true", "1", "yes"):
        return True
    if text in ("false", "0", "no"):
        return False
    return None


def partition_rating_rows(
    rows: Iterable[Mapping[str, Any]],
    *,
    allow_legacy_unflagged: bool = False,
) -> RatingPartition:
    """Split rating rows into forecast table / scoring-only / rejected.

    Forecast inputs are built exclusively from prior-evidence rows
    (``in_prior_evidence_universe`` true). Missing/absent universe flags are
    rejected as ``MISSING_FIELD`` unless ``allow_legacy_unflagged=True``
    explicitly opts legacy unflagged rows into the forecast table.
    Appearance-only rows are retained separately for scoring diagnostics.
    Identical duplicates keep the first row; a *conflicting* duplicate drops
    the key from the forecast table entirely (both rows excluded, typed
    reasons retained for both). ``residual_fit_through`` is a required field:
    missing/empty is rejected ``MISSING_FIELD`` (in every mode — the typed
    reason is retained in audit/non-strict returns and raised in strict
    loads), so the late check below can never be bypassed by omitting the
    column. Rows whose ``residual_fit_through`` is on or after
    ``origin_date`` are rejected ``LATE_ORIGIN`` here, inside the partition.
    Every rejection keeps its typed reason.
    """
    forecast: dict[tuple[str, int], dict[int, RatingRowV2]] = {}
    seen: dict[tuple[str, int, int], tuple[RatingRowV2, int]] = {}
    poisoned: set[tuple[str, int, int]] = set()
    scoring_only: list[RatingRowV2] = []
    rejected: list[RejectedRow] = []
    for index, raw in enumerate(rows):
        missing = [f for f in RATING_REQUIRED_FIELDS if str(raw.get(f, "")).strip() == ""]
        if missing:
            rejected.append(
                RejectedRow(index, f"row{index}", RowRejectReason.MISSING_FIELD, ",".join(missing))
            )
            continue
        try:
            player_id = int(str(raw["player_id"]).strip())
            origin = date.fromisoformat(str(raw["origin_date"])[:10])
            net = float(raw["net_per100"])
            prior_net = float(raw["prior_off_per100"]) + float(raw["prior_def_per100"])
            intercept = float(raw["scoring_intercept_per100"])
            appearances = int(float(raw["prior_appearances"]))
        except (TypeError, ValueError) as exc:
            rejected.append(
                RejectedRow(index, f"row{index}", RowRejectReason.PARSE_ERROR, str(exc))
            )
            continue
        if not all(math.isfinite(v) for v in (net, prior_net, intercept)):
            rejected.append(
                RejectedRow(
                    index,
                    f"{player_id}@{origin}",
                    RowRejectReason.NON_FINITE_VALUE,
                    "net/prior/intercept must be finite",
                )
            )
            continue
        flag_raw = raw.get("in_prior_evidence_universe")
        if flag_raw is None or str(flag_raw).strip() == "":
            if not allow_legacy_unflagged:
                rejected.append(
                    RejectedRow(
                        index,
                        f"{player_id}@{origin}",
                        RowRejectReason.MISSING_FIELD,
                        "in_prior_evidence_universe",
                    )
                )
                continue
        late_raw = str(raw.get("residual_fit_through", "")).strip()
        if late_raw:
            try:
                fit_through = date.fromisoformat(late_raw[:10])
            except ValueError as exc:
                rejected.append(
                    RejectedRow(
                        index,
                        f"{player_id}@{origin}",
                        RowRejectReason.PARSE_ERROR,
                        f"residual_fit_through: {exc}",
                    )
                )
                continue
            if fit_through >= origin:
                rejected.append(
                    RejectedRow(
                        index,
                        f"{player_id}@{origin}",
                        RowRejectReason.LATE_ORIGIN,
                        f"residual_fit_through {fit_through} >= origin_date {origin}",
                    )
                )
                continue
        in_universe = _parse_bool(raw.get("in_prior_evidence_universe"))
        appearing = _parse_bool(raw.get("appearing_on_origin_date"))
        if in_universe is False and appearing is False:
            rejected.append(
                RejectedRow(
                    index,
                    f"{player_id}@{origin}",
                    RowRejectReason.INVALID_UNIVERSE_FLAGS,
                    "row is neither prior-evidence nor appearing on origin date",
                )
            )
            continue
        if (
            "in_prior_evidence_universe" in raw
            and str(raw.get("in_prior_evidence_universe", "")).strip() != ""
            and in_universe is None
        ):
            rejected.append(
                RejectedRow(
                    index,
                    f"{player_id}@{origin}",
                    RowRejectReason.INVALID_UNIVERSE_FLAGS,
                    f"unparseable in_prior_evidence_universe={raw.get('in_prior_evidence_universe')!r}",
                )
            )
            continue
        season_raw = str(raw.get("season_start_year", "")).strip()
        row = RatingRowV2(
            player_id=player_id,
            origin_date=origin,
            fold_label=str(raw["fold_label"]).strip(),
            season_start_year=int(float(season_raw)) if season_raw else None,
            net=net,
            prior_net=prior_net,
            intercept=intercept,
            prior_appearances=appearances,
            team_at_origin=str(raw.get("team_id_at_origin", "")).strip(),
            in_prior_evidence_universe=in_universe,
            appearing_on_origin_date=appearing,
            fallback_status=(
                str(raw["fallback_status"]).strip()
                if str(raw.get("fallback_status", "")).strip()
                else None
            ),
        )
        key = (row.fold_label, origin.toordinal(), player_id)
        if key in poisoned:
            rejected.append(
                RejectedRow(
                    index,
                    f"{key}",
                    RowRejectReason.CONFLICTING_VALUES,
                    f"conflicting duplicate key {key}; key excluded entirely",
                )
            )
            continue
        prior_seen = seen.get(key)
        if prior_seen is not None:
            prior_row, prior_index = prior_seen
            if prior_row.core_values == row.core_values:
                rejected.append(
                    RejectedRow(
                        index, f"{key}", RowRejectReason.DUPLICATE_KEY, f"duplicate key {key}"
                    )
                )
                continue
            # Conflicting duplicate: drop the key from every output table
            # (both rows excluded, typed reasons retained for both rows).
            poisoned.add(key)
            del seen[key]
            table_key = (row.fold_label, origin.toordinal())
            if table_key in forecast:
                forecast[table_key].pop(player_id, None)
            scoring_only = [r for r in scoring_only if r is not prior_row]
            detail = f"conflicting duplicate key {key}; both rows excluded"
            rejected.append(
                RejectedRow(prior_index, f"{key}", RowRejectReason.CONFLICTING_VALUES, detail)
            )
            rejected.append(
                RejectedRow(index, f"{key}", RowRejectReason.CONFLICTING_VALUES, detail)
            )
            continue
        seen[key] = (row, index)
        if row.disposition is RowDisposition.SCORING_ONLY_APPEARANCE:
            scoring_only.append(row)
        else:
            forecast.setdefault((row.fold_label, origin.toordinal()), {})[player_id] = row
    counts: dict[str, int] = {
        "forecast_rows": sum(len(v) for v in forecast.values()),
        "scoring_only_rows": len(scoring_only),
        "rejected_rows": len(rejected),
    }
    for item in rejected:
        counts[f"rejected_{item.reason.value}"] = counts.get(f"rejected_{item.reason.value}", 0) + 1
    return RatingPartition(
        forecast_table=forecast,
        scoring_only_rows=tuple(scoring_only),
        rejected_rows=tuple(rejected),
        audit_counts=counts,
    )


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
        return digest.hexdigest()


def _verify_pin(path: Path, expected_sha256: str | None, require_pin: bool) -> None:
    if expected_sha256 is None:
        if require_pin:
            raise ForecastRowError(
                RowRejectReason.UNPINNED_HASH, f"no expected SHA-256 supplied for {path}"
            )
        return
    actual = _sha256_file(path)
    if actual != expected_sha256:
        raise ForecastRowError(
            RowRejectReason.UNPINNED_HASH,
            f"SHA-256 {actual} differs from pin {expected_sha256} for {path}",
        )


def load_ratings_csv_v2(
    path: Path,
    *,
    expected_sha256: str | None = None,
    require_pin: bool = True,
    strict: bool = True,
    allow_legacy_unflagged: bool = False,
) -> dict[tuple[str, int], dict[int, RatingRowV2]]:
    """Forecast-only ratings table from a #548-style CSV (additive v2 loader).

    Strict mode raises ``ForecastRowError`` on the first rejected row;
    non-strict mode returns the forecast table and drops rejected rows
    (use ``audit_ratings_csv_v2`` to retain their reasons).
    """
    _verify_pin(path, expected_sha256, require_pin)
    with path.open(newline="", encoding="utf-8") as handle:
        partition = partition_rating_rows(
            list(csv.DictReader(handle)), allow_legacy_unflagged=allow_legacy_unflagged
        )
    if strict and partition.rejected_rows:
        first = partition.rejected_rows[0]
        raise ForecastRowError(first.reason, f"row {first.row_index} ({first.key}): {first.detail}")
    return partition.forecast_table


def audit_ratings_csv_v2(
    path: Path,
    *,
    expected_sha256: str | None = None,
    require_pin: bool = True,
    allow_legacy_unflagged: bool = False,
) -> RatingPartition:
    """Like ``load_ratings_csv_v2`` but retains every per-row rejection reason."""
    _verify_pin(path, expected_sha256, require_pin)
    with path.open(newline="", encoding="utf-8") as handle:
        return partition_rating_rows(
            list(csv.DictReader(handle)), allow_legacy_unflagged=allow_legacy_unflagged
        )


def require_origin_not_late(origin: date, game_date: date) -> None:
    """A forecast row dated after its game is late and must be rejected."""
    if origin > game_date:
        raise ForecastRowError(
            RowRejectReason.LATE_ORIGIN,
            f"rating origin {origin} is after game date {game_date}",
        )


def parse_pace_rows(
    rows: Iterable[Mapping[str, Any]],
) -> tuple[dict[int, float], tuple[RejectedRow, ...]]:
    """Game pace rows with duplicate/conflicting rejection retained per row.

    Identical duplicates keep the first row; a conflicting duplicate drops
    the game entirely (both rows excluded, reasons retained for both).

    No late-origin mirror applies here: unlike rating rows there is no
    fit-through date in the pace schema to compare against the origin. The
    pace timing field (``cutoff_eastern_midnight`` in the #553 CSV) *is* the
    origin — midnight Eastern on the game date by construction (all 6,150
    pinned rows) — so the ratings rule (fit-through strictly before origin)
    has no analogue; a missing timing column therefore cannot skip a check
    that does not exist for this schema.
    """
    out: dict[int, float] = {}
    seen_pace: dict[int, tuple[float, int]] = {}
    poisoned_pace: set[int] = set()
    rejected: list[RejectedRow] = []
    for index, raw in enumerate(rows):
        game_raw = str(raw.get("game_id", "")).strip()
        pace_raw = str(raw.get("pace_candidate", "")).strip()
        if not game_raw or not pace_raw:
            rejected.append(
                RejectedRow(
                    index, f"row{index}", RowRejectReason.MISSING_FIELD, "game_id,pace_candidate"
                )
            )
            continue
        try:
            game_id = int(game_raw)
            pace = float(pace_raw)
        except ValueError as exc:
            rejected.append(
                RejectedRow(index, f"row{index}", RowRejectReason.PARSE_ERROR, str(exc))
            )
            continue
        if not math.isfinite(pace):
            rejected.append(
                RejectedRow(
                    index, str(game_id), RowRejectReason.NON_FINITE_VALUE, "pace must be finite"
                )
            )
            continue
        if game_id in poisoned_pace:
            rejected.append(
                RejectedRow(
                    index,
                    str(game_id),
                    RowRejectReason.CONFLICTING_VALUES,
                    f"conflicting duplicate game {game_id}; game excluded entirely",
                )
            )
            continue
        if game_id in seen_pace:
            prior_pace, prior_index = seen_pace[game_id]
            if prior_pace == pace:
                rejected.append(
                    RejectedRow(
                        index,
                        str(game_id),
                        RowRejectReason.DUPLICATE_KEY,
                        f"duplicate game {game_id}",
                    )
                )
                continue
            poisoned_pace.add(game_id)
            del seen_pace[game_id]
            out.pop(game_id, None)
            detail = f"conflicting duplicate game {game_id}; both rows excluded"
            rejected.append(
                RejectedRow(prior_index, str(game_id), RowRejectReason.CONFLICTING_VALUES, detail)
            )
            rejected.append(
                RejectedRow(index, str(game_id), RowRejectReason.CONFLICTING_VALUES, detail)
            )
            continue
        seen_pace[game_id] = (pace, index)
        out[game_id] = pace
    return out, tuple(rejected)


def load_pace_csv_v2(
    path: Path,
    *,
    expected_sha256: str | None = None,
    require_pin: bool = True,
) -> dict[int, float]:
    """Strict pace loader: duplicate/conflicting/unpinned rows fail closed."""
    _verify_pin(path, expected_sha256, require_pin)
    with path.open(newline="", encoding="utf-8") as handle:
        out, rejected = parse_pace_rows(list(csv.DictReader(handle)))
    if rejected:
        first = rejected[0]
        raise ForecastRowError(first.reason, f"row {first.row_index} ({first.key}): {first.detail}")
    if not out:
        raise ForecastRowError(RowRejectReason.MISSING_FIELD, "pace CSV is empty")
    return out


__all__ = [
    "FIXED_INIT_HALF_LIFE_DAYS",
    "REFIT_CADENCE",
    "VERSION",
    "ForecastRowError",
    "ForecastSplit",
    "PastOnlyFit",
    "PastOnlySkillProvider",
    "RatingPartition",
    "RatingRowV2",
    "RejectedRow",
    "RowDisposition",
    "RowRejectReason",
    "SelectionDecision",
    "admissible_selection",
    "audit_ratings_csv_v2",
    "build_prior_examples_pastonly",
    "fit_params_past_only",
    "fixed_init_params",
    "load_pace_csv_v2",
    "load_ratings_csv_v2",
    "parse_pace_rows",
    "partition_rating_rows",
    "prior_season_exposure",
    "refit_origin_for",
    "require_origin_not_late",
    "separate_forecast_population",
]
