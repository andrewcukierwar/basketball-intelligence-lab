"""M12 referee partial-pooling diagnostic on fouls / free throws (#564).

Postgame-only shrinkage diagnostic and falsification gate. The witnessed
pregame segment is empty today (zero captured assignment receipts, #563):
every pregame crew lookup therefore reports ``missing_crew`` and the
crew-aware rate is exactly the crew-blind candidate. This module never
presents observed final-feed officials as a pregame crew.

Exposure is game-level, counted once per game (a crew is shared by both
teams): for each official, events and denominators are the both-teams
totals of every strictly-earlier ``game_date`` game the official worked
(whole-date batch rule, mirroring :func:`bil.models.m12_events.forecast_rows`).
For channel rate ``L`` (the strictly-prior pooled game-level league rate):

    r_i = (E_i + k * L) / (D_i + k)

with primary ``k=2500`` FGA-equivalent and sensitivity ``k in {250, 10000}``.
An official contributes only with at least 10 prior games. The crew
multiplier is the geometric mean of ``r_i / L`` over contributing members
(arithmetic mean and median carried as sensitivities), clipped to the
declared guardrail ``[0.75, 1.33]``; with no contributing member the
multiplier is exactly ``1.0``. The crew-aware forecast is the frozen
crew-blind ``candidate_rate`` from #555 multiplied by the crew multiplier
(symmetrically for both teams). Margin / total-point claims are not
supported by ``m12_events`` and are out of scope.

Every row produced here is labelled ``retrospective_observed_date_proxy``:
the crew is known only from the final feed, so any association is an
upper-bound retrospective diagnostic, never pregame utility or bias
evidence. A passing statistical (retrospective) gate never promotes a
crew-aware forecast on this evidence: the crew is untimely (postgame),
so the operational decision remains ``retain_crew_blind_untimely``
regardless of the statistical gate. Crew-aware operation requires
pregame-basis evidence with at least one witnessed pregame game (see
:func:`falsification_gate`).
"""

from __future__ import annotations

import math
import random
import statistics
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Literal, cast

from bil.data.official_assignments import (
    ANOMALY_THRESHOLD,
    AssignmentRecord,
    IdentityCrosswalk,
    ObservedOfficialSet,
    lookup_pregame_crew,
    normalize_official_id,
)
from bil.evaluation.eligibility import eastern_origin
from bil.models.m12_events import (
    BOOTSTRAP_DRAWS,
    BOOTSTRAP_SEED,
    CHANNEL_BY_NAME,
    EventForecast,
    TeamGameEventRow,
    _bootstrap_ci,
    _clip,
    _logloss,
    _monday,
    _poisson_nll,
    channel_actual,
    offense_counts,
)

VERSION = "m12-referee-issue-564-v1"
TIME_BASIS = "retrospective_observed_date_proxy"
PREGAME_TIME_BASIS = "pregame_assignment_receipt_bound"
SOURCE_OBSERVED = "observed_postgame"
SOURCE_PREGAME = "pregame_receipt"
SOURCE_PLACEBO = "placebo_permuted_observed"

PRIMARY_K = 2500.0
SENSITIVITY_KS = (250.0, 10000.0)
SAMPLE_FLOOR_GAMES = 10
MULTIPLIER_LOWER_BOUND = 0.75
MULTIPLIER_UPPER_BOUND = 1.33

PRIMARY_CHANNELS = ("shooting_foul_trips_per_fga", "ftr_ordinary")
SECONDARY_CHANNELS = ("fouls_drawn_per_possession", "ft_rate")
NEGATIVE_CONTROL_CHANNELS = ("tov_rate", "ft_conversion")
CHANNELS_SCORED = PRIMARY_CHANNELS + SECONDARY_CHANNELS + NEGATIVE_CONTROL_CHANNELS

# Seasons whose per-fold point signs the falsification gate checks (the
# silver 2025-26 fold is a secondary tier and never gates promotion).
GATE_FOLDS = ("fold_2021_22", "fold_2022_23", "gold_2023_24", "gold_2024_25")
FOLD_SEASONS: dict[str, frozenset[int]] = {
    "fold_2021_22": frozenset({2021}),
    "fold_2022_23": frozenset({2022}),
    "gold_2023_24": frozenset({2023}),
    "gold_2024_25": frozenset({2024}),
    "silver_2025_26": frozenset({2025}),
    "gold_pooled": frozenset({2023, 2024}),
}

Aggregation = Literal["geometric", "arithmetic", "median"]

FLAGGED_REASONS = frozenset({"two_ids", "four_ids", "other_count", "anomaly_id_gt_10m"})


def fold_label(season_start_year: int) -> str | None:
    """Fold label for a season start year; mirrors ``m12_events`` scoring."""
    for label, years in FOLD_SEASONS.items():
        if label != "gold_pooled" and season_start_year in years:
            return label
    return None


def game_flags(official_ids: Sequence[int]) -> tuple[str, ...]:
    """Descriptive anomaly flags for one observed crew (never a rejection)."""
    flags: list[str] = []
    count = len(official_ids)
    if count == 0:
        flags.append("missing_officials")
    elif count == 2:
        flags.append("two_ids")
    elif count == 4:
        flags.append("four_ids")
    elif count != 3:
        flags.append("other_count")
    if any(official_id > ANOMALY_THRESHOLD for official_id in official_ids):
        flags.append("anomaly_id_gt_10m")
    return tuple(flags)


def is_flagged_game(official_ids: Sequence[int]) -> bool:
    """True when the crew carries a 2-/4-ID, other-count or >10M anomaly flag."""
    return any(flag in FLAGGED_REASONS for flag in game_flags(official_ids))


@dataclass(frozen=True)
class ChannelMultiplier:
    """Crew multiplier for one channel: primary aggregation plus sensitivities."""

    channel: str
    multiplier: float
    geometric: float
    arithmetic: float
    median: float
    raw_geometric: float
    raw_arithmetic: float
    raw_median: float
    member_ratios: tuple[float, ...]
    n_passing: int
    n_crew: int
    fallback: bool
    league_rate: float | None


@dataclass(frozen=True)
class CrewMultiplier:
    """Per-game crew multipliers for every scored channel (both teams share)."""

    game_id: str
    game_date: date
    season_start_year: int
    official_ids: tuple[int, ...]
    time_basis: str
    source: str
    flags: tuple[str, ...]
    channels: tuple[ChannelMultiplier, ...]

    def channel(self, name: str) -> ChannelMultiplier:
        for item in self.channels:
            if item.channel == name:
                return item
        raise KeyError(name)

    def multiplier_for(self, name: str, aggregation: Aggregation = "geometric") -> float:
        item = self.channel(name)
        if aggregation == "arithmetic":
            return item.arithmetic
        if aggregation == "median":
            return item.median
        return item.geometric


def _clip_multiplier(value: float) -> float:
    return min(max(value, MULTIPLIER_LOWER_BOUND), MULTIPLIER_UPPER_BOUND)


def _aggregates(ratios: Sequence[float]) -> tuple[float, float, float]:
    geometric = math.exp(sum(math.log(ratio) for ratio in ratios) / len(ratios))
    arithmetic = sum(ratios) / len(ratios)
    median = float(statistics.median(ratios))
    return geometric, arithmetic, median


@dataclass
class _GameInfo:
    game_id: str
    game_date: date
    season_start_year: int
    admitted_pair: bool
    officials: tuple[int, ...]
    totals: dict[str, tuple[int, int] | None] = field(default_factory=dict)


def _normalized_crew(values: Iterable[int]) -> tuple[int, ...]:
    return tuple(sorted({normalize_official_id(value) for value in values}))


def _paired_games(
    rows: Sequence[TeamGameEventRow],
    crew_by_game: Mapping[str, Sequence[int]],
    channels: Sequence[str],
) -> list[_GameInfo]:
    pairs = {(row.game_id, row.team_id): row for row in rows}
    by_game: dict[str, list[TeamGameEventRow]] = defaultdict(list)
    for row in rows:
        opp = pairs.get((row.game_id, row.opp_team_id))
        if opp is not None and opp.opp_team_id == row.team_id:
            by_game[row.game_id].append(row)
    games: list[_GameInfo] = []
    for game_id in sorted(by_game):
        member_rows = sorted(by_game[game_id], key=lambda r: r.team_id)
        first = member_rows[0]
        totals: dict[str, tuple[int, int] | None] = {}
        for channel in channels:
            events = 0
            denominator = 0
            complete = True
            for row in member_rows:
                opp = pairs[(row.game_id, row.opp_team_id)]
                ev, den = offense_counts(row, opp, channel)
                if ev is None or den is None or den <= 0:
                    complete = False
                    break
                events += ev
                denominator += den
            totals[channel] = (events, denominator) if complete else None
        games.append(
            _GameInfo(
                game_id=game_id,
                game_date=first.game_date,
                season_start_year=first.season_start_year,
                admitted_pair=all(row.admitted for row in member_rows),
                officials=_normalized_crew(crew_by_game.get(game_id, ())),
                totals=totals,
            )
        )
    return games


def _channel_multiplier(
    channel: str,
    officials: tuple[int, ...],
    *,
    league_events: int,
    league_denominator: int,
    exposure: Mapping[int, Sequence[int]],
    k: float,
    floor_games: int,
    aggregation: Aggregation,
) -> ChannelMultiplier:
    league_rate: float | None = (
        league_events / league_denominator if league_denominator > 0 else None
    )
    ratios: list[float] = []
    if league_rate is not None and league_rate > 0:
        for official_id in officials:
            state = exposure.get(official_id)
            if state is None:
                continue
            games, events, denominator = state
            if games < floor_games:
                continue
            shrunk = (events + k * league_rate) / (denominator + k)
            ratios.append(shrunk / league_rate)
    if not ratios:
        return ChannelMultiplier(
            channel=channel,
            multiplier=1.0,
            geometric=1.0,
            arithmetic=1.0,
            median=1.0,
            raw_geometric=1.0,
            raw_arithmetic=1.0,
            raw_median=1.0,
            member_ratios=(),
            n_passing=0,
            n_crew=len(officials),
            fallback=True,
            league_rate=league_rate,
        )
    raw_geometric, raw_arithmetic, raw_median = _aggregates(ratios)
    clipped = {
        "geometric": _clip_multiplier(raw_geometric),
        "arithmetic": _clip_multiplier(raw_arithmetic),
        "median": _clip_multiplier(raw_median),
    }
    return ChannelMultiplier(
        channel=channel,
        multiplier=clipped[aggregation],
        geometric=clipped["geometric"],
        arithmetic=clipped["arithmetic"],
        median=clipped["median"],
        raw_geometric=raw_geometric,
        raw_arithmetic=raw_arithmetic,
        raw_median=raw_median,
        member_ratios=tuple(ratios),
        n_passing=len(ratios),
        n_crew=len(officials),
        fallback=False,
        league_rate=league_rate,
    )


def _build_from_crews(
    rows: Sequence[TeamGameEventRow],
    crew_by_game: Mapping[str, Sequence[int]],
    *,
    channels: Sequence[str] = CHANNELS_SCORED,
    k: float = PRIMARY_K,
    floor_games: int = SAMPLE_FLOOR_GAMES,
    aggregation: Aggregation = "geometric",
    source: str = SOURCE_OBSERVED,
    time_basis: str = TIME_BASIS,
    exclude_flagged_from_exposure: bool = False,
    season_reset: bool = False,
) -> dict[str, CrewMultiplier]:
    """Walk-forward multipliers from a per-game crew map (shared core builder)."""
    if k <= 0:
        raise ValueError("shrinkage k must be positive")
    if floor_games < 0:
        raise ValueError("floor_games must be nonnegative")
    games = _paired_games(rows, crew_by_game, channels)
    by_date: dict[date, list[_GameInfo]] = defaultdict(list)
    for game in games:
        by_date[game.game_date].append(game)
    league: dict[str, list[int]] = {channel: [0, 0] for channel in channels}
    exposure: dict[str, dict[int, list[int]]] = {channel: {} for channel in channels}
    result: dict[str, CrewMultiplier] = {}
    current_season: int | None = None
    for day in sorted(by_date):
        batch = by_date[day]
        if season_reset:
            seasons = {game.season_start_year for game in batch}
            if current_season is not None and seasons and min(seasons) != current_season:
                league = {channel: [0, 0] for channel in channels}
                exposure = {channel: {} for channel in channels}
            if seasons:
                current_season = min(seasons)
        # Forecast the whole date from strictly-earlier state before updating.
        for game in batch:
            channel_rows = tuple(
                _channel_multiplier(
                    channel,
                    game.officials,
                    league_events=league[channel][0],
                    league_denominator=league[channel][1],
                    exposure=exposure[channel],
                    k=k,
                    floor_games=floor_games,
                    aggregation=aggregation,
                )
                for channel in channels
            )
            result[game.game_id] = CrewMultiplier(
                game_id=game.game_id,
                game_date=game.game_date,
                season_start_year=game.season_start_year,
                official_ids=game.officials,
                time_basis=time_basis,
                source=source,
                flags=game_flags(game.officials),
                channels=channel_rows,
            )
        for game in batch:
            if not game.admitted_pair:
                continue
            flagged = is_flagged_game(game.officials)
            for channel in channels:
                total = game.totals[channel]
                if total is None:
                    continue
                events, denominator = total
                league[channel][0] += events
                league[channel][1] += denominator
                if exclude_flagged_from_exposure and flagged:
                    continue
                for official_id in game.officials:
                    cell = exposure[channel].setdefault(official_id, [0, 0, 0])
                    cell[0] += 1
                    cell[1] += events
                    cell[2] += denominator
    return result


def _observed_crew_tuple(value: ObservedOfficialSet | Iterable[int]) -> tuple[int, ...]:
    if isinstance(value, ObservedOfficialSet):
        return value.official_ids
    return _normalized_crew(value)


def build_observed_multipliers(
    rows: Sequence[TeamGameEventRow],
    observed_by_game: Mapping[str, ObservedOfficialSet | Iterable[int]],
    *,
    channels: Sequence[str] = CHANNELS_SCORED,
    k: float = PRIMARY_K,
    floor_games: int = SAMPLE_FLOOR_GAMES,
    aggregation: Aggregation = "geometric",
    exclude_flagged_from_exposure: bool = False,
    season_reset: bool = False,
) -> dict[str, CrewMultiplier]:
    """Postgame multipliers from observed final-feed officials (diagnostic only)."""
    crew_by_game = {
        game_id: _observed_crew_tuple(value) for game_id, value in observed_by_game.items()
    }
    return _build_from_crews(
        rows,
        crew_by_game,
        channels=channels,
        k=k,
        floor_games=floor_games,
        aggregation=aggregation,
        source=SOURCE_OBSERVED,
        time_basis=TIME_BASIS,
        exclude_flagged_from_exposure=exclude_flagged_from_exposure,
        season_reset=season_reset,
    )


def permuted_crew_by_game(
    rows: Sequence[TeamGameEventRow],
    crew_by_game: Mapping[str, Sequence[int]],
    *,
    seed: int = 564,
) -> dict[str, tuple[int, ...]]:
    """Permute observed crew sets among games sharing a ``game_date`` (placebo)."""
    crew = {game_id: _normalized_crew(values) for game_id, values in crew_by_game.items()}
    date_by_game = {row.game_id: row.game_date for row in rows}
    by_date: dict[date, list[str]] = defaultdict(list)
    for game_id in sorted(set(date_by_game) & set(crew)):
        by_date[date_by_game[game_id]].append(game_id)
    rng = random.Random(seed)
    result: dict[str, tuple[int, ...]] = dict(crew)
    for day in sorted(by_date):
        game_ids = by_date[day]
        shuffled = [crew[game_id] for game_id in game_ids]
        rng.shuffle(shuffled)
        for game_id, assigned in zip(game_ids, shuffled, strict=True):
            result[game_id] = assigned
    return result


def build_placebo_multipliers(
    rows: Sequence[TeamGameEventRow],
    observed_by_game: Mapping[str, ObservedOfficialSet | Iterable[int]],
    *,
    seed: int = 564,
    channels: Sequence[str] = CHANNELS_SCORED,
    k: float = PRIMARY_K,
) -> dict[str, CrewMultiplier]:
    """Multipliers from within-date permuted crews (cheap placebo diagnostic)."""
    crew_by_game = {
        game_id: _observed_crew_tuple(value) for game_id, value in observed_by_game.items()
    }
    permuted = permuted_crew_by_game(rows, crew_by_game, seed=seed)
    return _build_from_crews(
        rows,
        permuted,
        channels=channels,
        k=k,
        source=SOURCE_PLACEBO,
        time_basis=TIME_BASIS,
    )


def _checked_pregame_records(records: object) -> list[AssignmentRecord]:
    if isinstance(records, ObservedOfficialSet):
        raise TypeError(
            "pregame lookup accepts AssignmentRecord receipts only; observed event "
            "officials must never be presented as a pregame crew"
        )
    checked: list[AssignmentRecord] = []
    for record in cast(Iterable[object], records):
        if not isinstance(record, AssignmentRecord):
            raise TypeError(
                "pregame lookup accepts AssignmentRecord receipts only; observed event "
                "officials must never be presented as a pregame crew"
            )
        checked.append(record)
    return checked


def build_pregame_multipliers(
    rows: Sequence[TeamGameEventRow],
    records: Iterable[AssignmentRecord] = (),
    crosswalk: IdentityCrosswalk | None = None,
    scheduled_tips: Mapping[str, datetime] | None = None,
    *,
    channels: Sequence[str] = CHANNELS_SCORED,
    k: float = PRIMARY_K,
    floor_games: int = SAMPLE_FLOOR_GAMES,
    aggregation: Aggregation = "geometric",
) -> dict[str, CrewMultiplier]:
    """Multipliers from witnessed pregame receipts only, via ``lookup_pregame_crew``.

    With the default empty receipt set every game resolves to
    ``missing_crew`` (no crew ids), so every multiplier falls back to
    exactly ``1.0`` and the aware rate equals the crew-blind candidate.
    Only an ``assigned`` lookup (full-size crew, every identity verified
    at the origin) contributes ids; incomplete or unresolved crews fail
    closed to no crew. Passing an ``ObservedOfficialSet`` raises
    ``TypeError`` — observed officials are retrospective diagnostics.
    """
    checked = _checked_pregame_records(records)
    if checked and crosswalk is None:
        raise TypeError("pregame lookup requires an explicit IdentityCrosswalk receipt")
    tips = scheduled_tips or {}
    game_dates: dict[str, date] = {}
    for row in rows:
        game_dates.setdefault(row.game_id, row.game_date)
    crew_by_game: dict[str, tuple[int, ...]] = {}
    for game_id in sorted(game_dates):
        crew: tuple[int, ...] = ()
        tip = tips.get(game_id)
        if crosswalk is not None and tip is not None:
            lookup = lookup_pregame_crew(
                checked,
                crosswalk,
                game_id,
                eastern_origin(game_dates[game_id]),
                scheduled_tip_at=tip,
            )
            if lookup.status == "assigned":
                crew = lookup.assigned_ids
        crew_by_game[game_id] = crew
    return _build_from_crews(
        rows,
        crew_by_game,
        channels=channels,
        k=k,
        floor_games=floor_games,
        aggregation=aggregation,
        source=SOURCE_PREGAME,
        time_basis=PREGAME_TIME_BASIS,
    )


def aware_rate(candidate_rate: float, multiplier: float, *, kind: str) -> float:
    """Crew-aware rate from the frozen candidate; ``1.0`` is exact identity."""
    if multiplier == 1.0:
        return candidate_rate
    adjusted = candidate_rate * multiplier
    if kind == "probability":
        return _clip(adjusted)
    return max(adjusted, 0.0)


def _fold_members(rows: Sequence[TeamGameEventRow], fold: str) -> list[TeamGameEventRow]:
    years = FOLD_SEASONS[fold]
    return [row for row in rows if row.admitted and row.season_start_year in years]


def score_referee_forecasts(
    rows: Sequence[TeamGameEventRow],
    forecasts: Sequence[EventForecast],
    multipliers_by_game: Mapping[str, CrewMultiplier],
    *,
    channels: Sequence[str] = CHANNELS_SCORED,
    aggregation: Aggregation = "geometric",
    exclude_flagged: bool = False,
    folds: Sequence[str] | None = None,
    draws: int = BOOTSTRAP_DRAWS,
    seed: int = BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """Paired aware-minus-blind scoring per fold x channel.

    Blind is the crew-blind ``candidate_rate`` from #555 (not the team-only
    control). Primary loss is per-row absolute rate error; the count score
    is Poisson NLL per trial for rate channels and binomial log loss per
    trial for probability channels (negative controls). Paired 95%
    intervals resample Monday-Sunday weeks (seed 535, 10k draws by
    default) with whole-game resampling as sensitivity. Undefined scores
    fail closed as ``None`` with the exclusions counted.
    """
    row_by_key = {(row.game_id, row.team_id): row for row in rows}
    forecast_by_key = {(f.game_id, f.team_id): f for f in forecasts}
    fold_names = list(folds) if folds is not None else sorted(FOLD_SEASONS)
    time_bases = {item.time_basis for item in multipliers_by_game.values()}
    result: dict[str, Any] = {
        "version": VERSION,
        "time_basis": next(iter(sorted(time_bases))) if len(time_bases) == 1 else TIME_BASIS,
        "config": {
            "channels": list(channels),
            "aggregation": aggregation,
            "exclude_flagged": exclude_flagged,
            "bootstrap_draws": draws,
            "bootstrap_seed": seed,
            "sample_floor_games": SAMPLE_FLOOR_GAMES,
            "multiplier_clip": [MULTIPLIER_LOWER_BOUND, MULTIPLIER_UPPER_BOUND],
        },
        "folds": {},
    }
    for fold in fold_names:
        members = _fold_members(rows, fold)
        game_ids = sorted({row.game_id for row in members})
        flag_counts: Counter[str] = Counter()
        exactly_three = 0
        with_ids = 0
        for game_id in game_ids:
            item = multipliers_by_game.get(game_id)
            officials = item.official_ids if item is not None else ()
            if officials:
                with_ids += 1
                if len(officials) == 3:
                    exactly_three += 1
            for flag in game_flags(officials):
                flag_counts[flag] += 1
        fold_out: dict[str, Any] = {
            "admitted_team_games": len(members),
            "games": len(game_ids),
            "games_with_multiplier": sum(1 for g in game_ids if g in multipliers_by_game),
            "games_with_observed_ids": with_ids,
            "exactly_three_ids_games": exactly_three,
            "exactly_three_ids_share_of_games_with_ids": (
                exactly_three / with_ids if with_ids else None
            ),
            "exactly_three_ids_share_of_games": (
                exactly_three / len(game_ids) if game_ids else None
            ),
            "flag_counts": dict(sorted(flag_counts.items())),
            "flagged_games": sum(
                1
                for g in game_ids
                if is_flagged_game(
                    multipliers_by_game[g].official_ids if g in multipliers_by_game else ()
                )
            ),
            "channels": {},
        }
        for channel in channels:
            spec = CHANNEL_BY_NAME[channel]
            scored: list[
                tuple[TeamGameEventRow, int, int, float, float, float, ChannelMultiplier | None]
            ] = []
            excluded_flagged = 0
            for row in members:
                item = multipliers_by_game.get(row.game_id)
                if exclude_flagged and (item is not None and is_flagged_game(item.official_ids)):
                    excluded_flagged += 1
                    continue
                forecast = forecast_by_key.get((row.game_id, row.team_id))
                if forecast is None:
                    continue
                opp = row_by_key.get((row.game_id, row.opp_team_id))
                if opp is None:
                    continue
                actual = channel_actual(row, opp, channel)
                if actual is None:
                    continue
                events, denominator = actual
                blind = forecast.candidate(channel)
                channel_mult: ChannelMultiplier | None = None
                multiplier = 1.0
                if item is not None:
                    channel_mult = item.channel(channel)
                    multiplier = item.multiplier_for(channel, aggregation)
                aware = aware_rate(blind, multiplier, kind=spec.kind)
                scored.append((row, events, denominator, blind, aware, multiplier, channel_mult))
            channel_out: dict[str, Any] = {
                "rows_scored": len(scored),
                "rows_excluded_missing_or_zero_actual": len(members)
                - len(scored)
                - excluded_flagged,
                "rows_excluded_flagged": excluded_flagged,
                "games_scored": len({entry[0].game_id for entry in scored}),
                "actual_events": sum(entry[1] for entry in scored),
                "actual_denominator": sum(entry[2] for entry in scored),
                "fallback_share": (
                    sum(1 for entry in scored if entry[6] is None or entry[6].fallback)
                    / len(scored)
                    if scored
                    else None
                ),
                "mean_abs_multiplier_minus_1": (
                    sum(abs(entry[5] - 1.0) for entry in scored) / len(scored) if scored else None
                ),
                "mean_multiplier": (
                    sum(entry[5] for entry in scored) / len(scored) if scored else None
                ),
                "mean_n_passing": (
                    sum(entry[6].n_passing if entry[6] is not None else 0 for entry in scored)
                    / len(scored)
                    if scored
                    else None
                ),
            }
            if not scored:
                channel_out.update(
                    {
                        "scoring": "undefined_no_scored_rows",
                        "mae_rate_blind": None,
                        "mae_rate_aware": None,
                        "paired_delta_mae": None,
                        "paired_delta_mae_week_ci95": None,
                        "paired_delta_mae_game_ci95_sensitivity": None,
                        "paired_delta_nll_week_ci95": None,
                        "paired_delta_nll_game_ci95_sensitivity": None,
                        "count_score_kind": (
                            "binomial_logloss_per_trial"
                            if spec.kind == "probability"
                            else "poisson_nll_per_trial"
                        ),
                    }
                )
                fold_out["channels"][channel] = channel_out
                continue
            trials = sum(entry[2] for entry in scored)
            mae_deltas: list[float] = []
            nll_deltas: list[float] = []
            for _, events, denominator, blind, aware, _, _ in scored:
                actual_rate = events / denominator
                mae_deltas.append(abs(actual_rate - aware) - abs(actual_rate - blind))
                if spec.kind == "probability":
                    nll_deltas.append(
                        _logloss(events, denominator, aware) - _logloss(events, denominator, blind)
                    )
                else:
                    nll_deltas.append(
                        _poisson_nll(events, denominator, aware)
                        - _poisson_nll(events, denominator, blind)
                    )
            weeks = [_monday(entry[0].game_date).isoformat() for entry in scored]
            games = [entry[0].game_id for entry in scored]
            channel_out.update(
                {
                    "scoring": "paired",
                    "mae_rate_blind": sum(abs(entry[1] / entry[2] - entry[3]) for entry in scored)
                    / len(scored),
                    "mae_rate_aware": sum(abs(entry[1] / entry[2] - entry[4]) for entry in scored)
                    / len(scored),
                    "paired_delta_mae": sum(mae_deltas) / len(mae_deltas),
                    "count_score_kind": (
                        "binomial_logloss_per_trial"
                        if spec.kind == "probability"
                        else "poisson_nll_per_trial"
                    ),
                    "paired_delta_nll_per_trial": (
                        sum(
                            entry[2] * delta
                            for entry, delta in zip(scored, nll_deltas, strict=True)
                        )
                        / trials
                    ),
                    "paired_delta_mae_week_ci95": _bootstrap_ci(
                        mae_deltas, weeks, draws=draws, seed=seed
                    ),
                    "paired_delta_mae_game_ci95_sensitivity": _bootstrap_ci(
                        mae_deltas, games, draws=draws, seed=seed
                    ),
                    "paired_delta_nll_week_ci95": _bootstrap_ci(
                        nll_deltas, weeks, draws=draws, seed=seed
                    ),
                    "paired_delta_nll_game_ci95_sensitivity": _bootstrap_ci(
                        nll_deltas, games, draws=draws, seed=seed
                    ),
                    "mean_predicted_rate_blind_trial_weighted": sum(
                        entry[2] * entry[3] for entry in scored
                    )
                    / trials,
                    "mean_predicted_rate_aware_trial_weighted": sum(
                        entry[2] * entry[4] for entry in scored
                    )
                    / trials,
                    "actual_rate_trial_weighted": channel_out["actual_events"] / trials,
                }
            )
            fold_out["channels"][channel] = channel_out
        result["folds"][fold] = fold_out
    return result


def _ci_excludes_zero_below(ci: object) -> bool:
    return (
        isinstance(ci, list)
        and len(ci) == 2
        and all(isinstance(value, (int, float)) for value in ci)
        and float(ci[1]) < 0.0
    )


def falsification_gate(
    scoring: Mapping[str, Any], *, witnessed_pregame_games: int = 0
) -> dict[str, Any]:
    """Statistical gate plus a separate operational (timeliness) decision.

    The statistical (retrospective) gate passes a primary channel only
    when both gold_pooled week-cluster 95% intervals (paired delta MAE
    and paired delta NLL, aware minus blind) lie strictly below zero and
    the per-fold paired delta MAE point estimate is negative in every
    GATE_FOLDS fold. Any missing interval fails closed. That result is
    reported as ``retrospective_gate_passed`` and nothing more.

    Operational promotion is deliberately separate: ``operational_decision``
    is ``crew_aware`` only when the statistical gate passes **and** the
    scoring ``time_basis`` is the pregame receipt basis
    (``PREGAME_TIME_BASIS``) **and** at least one witnessed pregame game
    exists (``witnessed_pregame_games >= 1``). Postgame-observed evidence
    is untimely by construction (the target crew is final-feed
    information), so on the observed basis the operational decision is
    always ``retain_crew_blind_untimely`` — however strong the
    retrospective association. A retrospective association is not
    operational promotion.
    """
    if witnessed_pregame_games < 0:
        raise ValueError("witnessed_pregame_games must be nonnegative")
    folds = scoring.get("folds", {})
    gold = folds.get("gold_pooled", {}).get("channels", {})
    per_channel: dict[str, Any] = {}
    for channel in PRIMARY_CHANNELS:
        gold_channel = gold.get(channel, {})
        mae_ci_ok = _ci_excludes_zero_below(gold_channel.get("paired_delta_mae_week_ci95"))
        nll_ci_ok = _ci_excludes_zero_below(gold_channel.get("paired_delta_nll_week_ci95"))
        signs_stable = True
        fold_deltas: dict[str, float | None] = {}
        for fold in GATE_FOLDS:
            delta = folds.get(fold, {}).get("channels", {}).get(channel, {}).get("paired_delta_mae")
            delta_value = float(delta) if isinstance(delta, (int, float)) else None
            fold_deltas[fold] = delta_value
            if delta_value is None or delta_value >= 0.0:
                signs_stable = False
        passed = bool(mae_ci_ok and nll_ci_ok and signs_stable)
        per_channel[channel] = {
            "passed": passed,
            "gold_pooled_mae_week_ci_excludes_zero_below": mae_ci_ok,
            "gold_pooled_nll_week_ci_excludes_zero_below": nll_ci_ok,
            "fold_delta_mae_signs_stable_negative": signs_stable,
            "fold_delta_mae": fold_deltas,
        }
    retrospective_gate_passed = all(entry["passed"] for entry in per_channel.values())
    time_basis = scoring.get("time_basis")
    timely_pregame_evidence = time_basis == PREGAME_TIME_BASIS and witnessed_pregame_games >= 1
    operational_decision = (
        "crew_aware"
        if retrospective_gate_passed and timely_pregame_evidence
        else "retain_crew_blind_untimely"
    )
    return {
        "retrospective_gate_passed": retrospective_gate_passed,
        "operational_decision": operational_decision,
        "time_basis": time_basis,
        "witnessed_pregame_games": witnessed_pregame_games,
        "timely_pregame_evidence": timely_pregame_evidence,
        "primary_channels": per_channel,
        "rule": (
            "Statistical gate: gold_pooled week-cluster 95% CIs for paired delta MAE and "
            "paired delta NLL strictly below 0, and negative per-fold delta MAE point "
            "estimates in fold_2021_22, fold_2022_23, gold_2023_24, gold_2024_25, for every "
            "primary channel. Operational promotion additionally requires time_basis == "
            "pregame_assignment_receipt_bound and witnessed_pregame_games >= 1; observed-basis "
            "(postgame) evidence is untimely and always retains the crew-blind baseline."
        ),
    }


__all__ = [
    "CHANNELS_SCORED",
    "FOLD_SEASONS",
    "GATE_FOLDS",
    "MULTIPLIER_LOWER_BOUND",
    "MULTIPLIER_UPPER_BOUND",
    "NEGATIVE_CONTROL_CHANNELS",
    "PRIMARY_CHANNELS",
    "PRIMARY_K",
    "PREGAME_TIME_BASIS",
    "SAMPLE_FLOOR_GAMES",
    "SECONDARY_CHANNELS",
    "SENSITIVITY_KS",
    "TIME_BASIS",
    "VERSION",
    "Aggregation",
    "ChannelMultiplier",
    "CrewMultiplier",
    "aware_rate",
    "build_observed_multipliers",
    "build_placebo_multipliers",
    "build_pregame_multipliers",
    "falsification_gate",
    "fold_label",
    "game_flags",
    "is_flagged_game",
    "permuted_crew_by_game",
    "score_referee_forecasts",
]
