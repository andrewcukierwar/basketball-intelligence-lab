"""Transparent team-only scores for #556, built on the lead team-count core.

Retrospective exploratory development evidence under
``docs/research/m12-contract.md``. The predeclared primary arm (fixed in
``docs/agent-runs/2026-12-12-issue-556-counts.md`` before any combined
scoring) is:

* pace: #553 ``predict_schedule`` ``rolling_team`` arm,
* shooting: #554 ``prior_season_box_team`` arm (league fallback inside #554),
* event rates: #555 ``.control`` (trailing team-only) channels.

Alternatives are tested one channel at a time and together: candidate pace,
chart ``combined`` shooting, prior-season league shooting, candidate event
rates (all channels and each channel singly). A direct expanding-ridge
control on past-only rolling box summaries and a simple rolling-strength
control are scored on the same keys. Actual points are regulation-normalised
(``48 / (48 + 5*OT)``); overtime games are always reported separately from
no-overtime games and the OT scaling is a disclosed proxy.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date
from itertools import groupby
from typing import Any, Literal

import numpy as np

from bil.models.m12_pace import (
    monday_week,
    ot_periods,
    paired_game_bootstrap,
    paired_week_bootstrap,
)
from bil.models.m12_pace import regulation_scale as pace_regulation_scale
from bil.models.m12_team_counts import Rates, RegulationGame, regulation_game

VERSION = "m12-team-issue-556-v1"
EVAL_SEASONS = (2021, 2022, 2023, 2024, 2025)
EXPECTED_ORIENTED_EVAL_GAMES = 6150
SETS: tuple[tuple[str, tuple[int, ...]], ...] = (
    ("development_2021_22", (2021,)),
    ("development_2022_23", (2022,)),
    ("gold_2023_24", (2023,)),
    ("gold_2024_25", (2024,)),
    ("gold_pooled", (2023, 2024)),
    ("silver_2025_26", (2025,)),
)
RIDGE_LAMBDA = 10.0
RIDGE_MIN_TRAIN = 30
ROLLING_LAST_N = 10
EVENT_CHANNELS = (
    "tov_rate",
    "ft_rate",
    "shooting_foul_trips_per_fga",
    "and_one_per_fga",
    "ft_conversion",
    "orb_given_reboundable_miss",
)
# #555 channel name -> field on EventRates below.
EVENT_CHANNEL_FIELDS: dict[str, str] = {
    "tov_rate": "tov_rate",
    "ft_rate": "ft_rate",
    "shooting_foul_trips_per_fga": "separate_trips_per_fga",
    "and_one_per_fga": "and_ones_per_fga",
    "ft_conversion": "ft_conversion",
    "orb_given_reboundable_miss": "continuation",
}


@dataclass(frozen=True)
class ShootingRates:
    """Per-FGA shooting rates from one #554 arm (made rates use all FGA)."""

    three_share: float
    made_two_per_fga: float
    made_three_per_fga: float


@dataclass(frozen=True)
class EventRates:
    """Per-team event rates consumed by ``m12_team_counts.Rates``."""

    tov_rate: float
    ft_rate: float
    ft_conversion: float
    separate_trips_per_fga: float
    and_ones_per_fga: float
    continuation: float


def event_rates(forecast: Any, mode: Literal["control", "candidate"]) -> EventRates:
    """Read the six #555 channels used by the count core, in one mode."""
    pick = forecast.control if mode == "control" else forecast.candidate
    return EventRates(
        tov_rate=float(pick("tov_rate")),
        ft_rate=float(pick("ft_rate")),
        ft_conversion=float(pick("ft_conversion")),
        separate_trips_per_fga=float(pick("shooting_foul_trips_per_fga")),
        and_ones_per_fga=float(pick("and_one_per_fga")),
        continuation=float(pick("orb_given_reboundable_miss")),
    )


def rates_from_parts(shooting: ShootingRates, events: EventRates) -> Rates:
    return Rates(
        three_share=shooting.three_share,
        made_two_per_fga=shooting.made_two_per_fga,
        made_three_per_fga=shooting.made_three_per_fga,
        turnovers_per_possession=events.tov_rate,
        free_throws_per_fga=events.ft_rate,
        ft_conversion=events.ft_conversion,
        separate_trips_per_fga=events.separate_trips_per_fga,
        and_ones_per_fga=events.and_ones_per_fga,
        continuation=events.continuation,
    )


def game_from_parts(
    pace48: float,
    home_shooting: ShootingRates,
    away_shooting: ShootingRates,
    home_events: EventRates,
    away_events: EventRates,
) -> RegulationGame:
    """Regulation game at the shared pace; incoherent rates raise (fail closed)."""
    return regulation_game(
        pace48,
        rates_from_parts(home_shooting, home_events),
        rates_from_parts(away_shooting, away_events),
    )


PaceKind = Literal["rolling", "candidate", "fixed"]


@dataclass(frozen=True)
class ArmSpec:
    """One detailed arm: pace source, #554 shooting arm, #555 event selection."""

    name: str
    pace_kind: PaceKind
    shooting_arm: str
    event_mode: Literal["control", "candidate"]
    event_channel: str | None = None


PRIMARY_SHOOTING_ARM = "prior_season_box_team"
ARM_SPECS: tuple[ArmSpec, ...] = (
    ArmSpec("primary", "rolling", PRIMARY_SHOOTING_ARM, "control"),
    ArmSpec("pace_candidate", "candidate", PRIMARY_SHOOTING_ARM, "control"),
    ArmSpec("pace_fixed", "fixed", PRIMARY_SHOOTING_ARM, "control"),
    ArmSpec("shooting_combined", "rolling", "combined", "control"),
    ArmSpec("shooting_prior_league", "rolling", "prior_season_box_league", "control"),
    ArmSpec("events_candidate", "rolling", PRIMARY_SHOOTING_ARM, "candidate"),
    ArmSpec("all_alternatives", "candidate", "combined", "candidate"),
    ArmSpec("evt_tov", "rolling", PRIMARY_SHOOTING_ARM, "control", "tov_rate"),
    ArmSpec("evt_ft_rate", "rolling", PRIMARY_SHOOTING_ARM, "control", "ft_rate"),
    ArmSpec("evt_trips", "rolling", PRIMARY_SHOOTING_ARM, "control", "shooting_foul_trips_per_fga"),
    ArmSpec("evt_and_one", "rolling", PRIMARY_SHOOTING_ARM, "control", "and_one_per_fga"),
    ArmSpec("evt_ftconv", "rolling", PRIMARY_SHOOTING_ARM, "control", "ft_conversion"),
    ArmSpec("evt_orb", "rolling", PRIMARY_SHOOTING_ARM, "control", "orb_given_reboundable_miss"),
)
ARM_ORDER: tuple[str, ...] = tuple(spec.name for spec in ARM_SPECS) + (
    "rolling_strength",
    "direct_ridge",
)


def event_rates_for_spec(spec: ArmSpec, control: EventRates, candidate: EventRates) -> EventRates:
    """Event selection for one arm: all-control, all-candidate, or one channel."""
    if spec.event_channel is not None:
        field = EVENT_CHANNEL_FIELDS[spec.event_channel]
        return replace(control, **{field: getattr(candidate, field)})
    return candidate if spec.event_mode == "candidate" else control


def pre_dev_fixed_pace48(shared: Sequence[Any]) -> float:
    """Fixed per-48 pace fit strictly before development: seasons 2019/2020 only.

    Same math as #553 (per-game pace48 from mean true possessions over the
    official duration, then the mean), restricted to pre-dev shared targets
    so development folds never use an in-sample fixed constant.
    """
    values = [float(g.pace48) for g in shared if g.season_start_year in (2019, 2020)]
    if not values:
        raise ValueError("no pre-dev (2019/2020) shared pace targets for the fixed fit")
    return float(np.mean(values))


def fixed_pace_for_season(season_start_year: int, pre_dev: float, refit_553: float) -> float:
    """Dev folds use the pre-dev fit; Gold/Silver may use the #553 refit."""
    if season_start_year in (2021, 2022):
        return pre_dev
    return refit_553


@dataclass(frozen=True)
class ActualGame:
    """Verified box actuals for one oriented game (scorer side only)."""

    game_id: str
    season_start_year: int
    game_date: date
    home_team_id: str
    away_team_id: str
    home_points_final: float
    away_points_final: float
    minutes: float

    @property
    def ot_periods(self) -> int:
        return ot_periods(self.minutes)

    @property
    def home_points_regulation(self) -> float:
        return self.home_points_final * pace_regulation_scale(self.minutes)

    @property
    def away_points_regulation(self) -> float:
        return self.away_points_final * pace_regulation_scale(self.minutes)

    @property
    def total_regulation(self) -> float:
        return self.home_points_regulation + self.away_points_regulation

    @property
    def margin_regulation(self) -> float:
        return self.home_points_regulation - self.away_points_regulation


@dataclass(frozen=True)
class DirectPrediction:
    """Direct ridge total/margin plus the un-fitted rolling-strength control."""

    game_id: str
    total: float
    margin: float
    home_points: float
    away_points: float
    rolling_total: float
    rolling_margin: float
    rolling_home_points: float
    rolling_away_points: float
    n_train: int
    fallback: str | None


def _team_summary(
    history: Mapping[str, list[tuple[float, float]]], team_id: str, league_mean: float | None
) -> tuple[float, float]:
    rows = history.get(team_id, [])[-ROLLING_LAST_N:]
    if rows:
        return (
            float(np.mean([r[0] for r in rows])),
            float(np.mean([r[1] for r in rows])),
        )
    fallback = league_mean if league_mean is not None else 0.0
    return fallback, fallback


def _solve_ridge(xtx: np.ndarray, xty: np.ndarray, ridge_lambda: float) -> np.ndarray | None:
    penalised = xtx.copy()
    for index in range(1, penalised.shape[0]):
        penalised[index, index] += ridge_lambda
    try:
        return np.linalg.solve(penalised, xty)
    except np.linalg.LinAlgError:
        return None


def expanding_direct_predictions(
    games: Sequence[ActualGame],
    *,
    eval_seasons: Sequence[int] = EVAL_SEASONS,
    ridge_lambda: float = RIDGE_LAMBDA,
    min_train: int = RIDGE_MIN_TRAIN,
) -> dict[str, DirectPrediction]:
    """Walk-forward direct totals/margins and rolling-strength control.

    Games are processed in whole-date batches: every game on a date is
    forecast from team histories, the league mean and ridge sufficient
    statistics built only on strictly earlier dates, and only then does that
    date enter history/training. Same-day games therefore never influence
    each other, and mutating any later record leaves earlier forecasts
    unchanged. Features are past-only last-10 regulation points for/against
    summaries (league mean fallback), scaled by 10 points; the intercept is
    unpenalised. With insufficient training games the rolling-strength
    prediction is issued and flagged as the fallback.
    """
    ordered = sorted(games, key=lambda g: (g.game_date, g.game_id))
    dimension = 5
    history: dict[str, list[tuple[float, float]]] = {}
    league_points = 0.0
    league_team_games = 0
    xtx_total = np.zeros((dimension, dimension))
    xty_total = np.zeros(dimension)
    xtx_margin = np.zeros((dimension, dimension))
    xty_margin = np.zeros(dimension)
    n_train = 0
    out: dict[str, DirectPrediction] = {}
    for _day, batch_iter in groupby(ordered, key=lambda g: g.game_date):
        batch = list(batch_iter)
        league_mean = league_points / league_team_games if league_team_games else None
        league_value = league_mean if league_mean is not None else 0.0
        pending: list[tuple[ActualGame, np.ndarray]] = []
        for game in batch:
            home_off, home_allowed = _team_summary(history, game.home_team_id, league_mean)
            away_off, away_allowed = _team_summary(history, game.away_team_id, league_mean)
            features = np.array(
                [
                    1.0,
                    ((home_off + away_off) / 2.0 - league_value) / 10.0,
                    ((home_allowed + away_allowed) / 2.0 - league_value) / 10.0,
                    ((home_off - away_off) / 2.0) / 10.0,
                    ((home_allowed - away_allowed) / 2.0) / 10.0,
                ]
            )
            rolling_home = 0.5 * (home_off + away_allowed)
            rolling_away = 0.5 * (away_off + home_allowed)
            total = rolling_home + rolling_away
            margin = rolling_home - rolling_away
            fallback: str | None = "rolling_fallback_insufficient_prior_history"
            if n_train >= min_train and league_mean is not None:
                beta_total = _solve_ridge(xtx_total, xty_total, ridge_lambda)
                beta_margin = _solve_ridge(xtx_margin, xty_margin, ridge_lambda)
                if beta_total is not None and beta_margin is not None:
                    total = float(features @ beta_total)
                    margin = float(features @ beta_margin)
                    fallback = None
            if game.season_start_year in eval_seasons:
                out[game.game_id] = DirectPrediction(
                    game_id=game.game_id,
                    total=total,
                    margin=margin,
                    home_points=(total + margin) / 2.0,
                    away_points=(total - margin) / 2.0,
                    rolling_total=rolling_home + rolling_away,
                    rolling_margin=rolling_home - rolling_away,
                    rolling_home_points=rolling_home,
                    rolling_away_points=rolling_away,
                    n_train=n_train,
                    fallback=fallback,
                )
            pending.append((game, features))
        for game, features in pending:
            xtx_total += np.outer(features, features)
            xty_total += features * game.total_regulation
            xtx_margin += np.outer(features, features)
            xty_margin += features * game.margin_regulation
            n_train += 1
            history.setdefault(game.home_team_id, []).append(
                (game.home_points_regulation, game.away_points_regulation)
            )
            history.setdefault(game.away_team_id, []).append(
                (game.away_points_regulation, game.home_points_regulation)
            )
            league_points += game.home_points_regulation + game.away_points_regulation
            league_team_games += 2
    return out


@dataclass(frozen=True)
class ScoredGame:
    """One oriented game: box actuals plus every arm's (home, away) points."""

    game_id: str
    season_start_year: int
    game_date: date
    actual: ActualGame
    predictions: Mapping[str, tuple[float, float]]
    pace_primary: float | None = None
    three_share_primary: float | None = None

    @property
    def week_monday(self) -> date:
        return monday_week(self.game_date)


def _metrics(actual: Sequence[float], predicted: Sequence[float]) -> dict[str, Any]:
    if len(actual) != len(predicted):
        raise ValueError("actual/predicted length mismatch")
    if not actual:
        return {"n": 0, "mae": None, "rmse": None, "bias": None}
    errors = np.asarray(predicted, dtype=np.float64) - np.asarray(actual, dtype=np.float64)
    return {
        "n": int(len(errors)),
        "mae": float(np.mean(np.abs(errors))),
        "rmse": float(np.sqrt(np.mean(errors**2))),
        "bias": float(np.mean(errors)),
    }


def _arm_metrics(rows: Sequence[ScoredGame], arm: str) -> dict[str, Any]:
    present = [g for g in rows if arm in g.predictions]
    team_actual: list[float] = []
    team_pred: list[float] = []
    for game in present:
        home_pred, away_pred = game.predictions[arm]
        team_actual.extend([game.actual.home_points_regulation, game.actual.away_points_regulation])
        team_pred.extend([home_pred, away_pred])
    return {
        "n_games": len(present),
        "team_points": _metrics(team_actual, team_pred),
        "total": _metrics(
            [g.actual.total_regulation for g in present],
            [g.predictions[arm][0] + g.predictions[arm][1] for g in present],
        ),
        "margin": _metrics(
            [g.actual.margin_regulation for g in present],
            [g.predictions[arm][0] - g.predictions[arm][1] for g in present],
        ),
    }


def _paired(
    rows: Sequence[ScoredGame],
    candidate_arm: str,
    control_arm: str,
    target: Literal["total", "margin"],
    *,
    draws: int,
) -> dict[str, Any]:
    present = [g for g in rows if candidate_arm in g.predictions and control_arm in g.predictions]
    if not present or draws <= 0:
        return {"n_matched": len(present)}

    def values(arm_predictions: str) -> list[float]:
        if target == "total":
            return [
                g.predictions[arm_predictions][0] + g.predictions[arm_predictions][1]
                for g in present
            ]
        return [
            g.predictions[arm_predictions][0] - g.predictions[arm_predictions][1] for g in present
        ]

    actual = [
        g.actual.total_regulation if target == "total" else g.actual.margin_regulation
        for g in present
    ]
    return {
        "n_matched": len(present),
        "week": paired_week_bootstrap(
            actual,
            values(candidate_arm),
            values(control_arm),
            [g.game_date for g in present],
            draws=draws,
        ),
        "game_sensitivity": paired_game_bootstrap(
            actual, values(candidate_arm), values(control_arm), draws=draws
        ),
    }


_PACE_BINS: tuple[tuple[str, Callable[[float], bool]], ...] = (
    ("pace_le_96", lambda v: v <= 96.0),
    ("pace_96_100", lambda v: 96.0 < v <= 100.0),
    ("pace_gt_100", lambda v: v > 100.0),
)
_THREE_BINS: tuple[tuple[str, Callable[[float], bool]], ...] = (
    ("three_lt_036", lambda v: v < 0.36),
    ("three_036_043", lambda v: 0.36 <= v < 0.43),
    ("three_ge_043", lambda v: v >= 0.43),
)
_TARGETS: tuple[Literal["total", "margin"], ...] = ("total", "margin")


def _slices(rows: Sequence[ScoredGame]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    slice_specs: tuple[
        tuple[
            str,
            tuple[tuple[str, Callable[[float], bool]], ...],
            Callable[[ScoredGame], float | None],
        ],
        ...,
    ] = (
        ("by_predicted_pace_primary", _PACE_BINS, lambda g: g.pace_primary),
        ("by_predicted_three_share_primary", _THREE_BINS, lambda g: g.three_share_primary),
    )
    for label, bins, getter in slice_specs:
        section: dict[str, Any] = {}
        for bin_name, in_bin in bins:
            selected = [g for g in rows if (value := getter(g)) is not None and in_bin(value)]
            entry: dict[str, Any] = {"n_games": len(selected)}
            for arm in ("primary", "direct_ridge"):
                metrics = _arm_metrics(selected, arm)
                entry[arm] = {
                    "n_games": metrics["n_games"],
                    "total_mae": metrics["total"]["mae"],
                    "total_bias": metrics["total"]["bias"],
                    "margin_mae": metrics["margin"]["mae"],
                    "margin_bias": metrics["margin"]["bias"],
                }
            section[bin_name] = entry
        out[label] = section
    return out


def score_games(
    games: Sequence[ScoredGame],
    *,
    oriented_by_set: Mapping[str, int] | None = None,
    bootstrap_draws: int = 10_000,
) -> dict[str, Any]:
    """Per-fold arm metrics, no-OT subset, paired primary contrasts and slices.

    Primary scoring uses regulation-normalised actuals for every game (the
    OT proxy, disclosed in the evidence payload). ``no_ot`` repeats the
    primary/direct/fixed metrics on regulation games only.
    """
    out_sets: dict[str, Any] = {}
    for set_name, seasons in SETS:
        rows = [g for g in games if g.season_start_year in seasons]
        no_ot = [g for g in rows if g.actual.ot_periods == 0]
        entry: dict[str, Any] = {
            "seasons": list(seasons),
            "oriented_games": (oriented_by_set or {}).get(set_name),
            "actual_scored_games": len(rows),
            "ot_games": sum(1 for g in rows if g.actual.ot_periods >= 1),
            "no_ot_games": len(no_ot),
            "arms": {arm: _arm_metrics(rows, arm) for arm in ARM_ORDER},
            "no_ot": {
                arm: _arm_metrics(no_ot, arm) for arm in ("primary", "pace_fixed", "direct_ridge")
            },
            "paired": {
                "direct_ridge_minus_primary": {
                    target: _paired(rows, "direct_ridge", "primary", target, draws=bootstrap_draws)
                    for target in _TARGETS
                },
                "primary_minus_pace_fixed": {
                    target: _paired(rows, "primary", "pace_fixed", target, draws=bootstrap_draws)
                    for target in _TARGETS
                },
                "primary_minus_rolling_strength": {
                    target: _paired(
                        rows, "primary", "rolling_strength", target, draws=bootstrap_draws
                    )
                    for target in _TARGETS
                },
                # Explicit #554 benchmark: prior-season league shooting is the
                # simple benchmark; the predeclared primary keeps the
                # prior-season team arm. No team advantage is assumed.
                "primary_minus_shooting_prior_league": {
                    target: _paired(
                        rows, "primary", "shooting_prior_league", target, draws=bootstrap_draws
                    )
                    for target in _TARGETS
                },
            },
            "slices": _slices(rows),
        }
        out_sets[set_name] = entry
    return {
        "version": VERSION,
        "ot_proxy_note": (
            "Actual final points scaled by 48/(48+5*OT periods) for the primary "
            "regulation scoring; the no_ot subset is reported separately and "
            "the scaled OT values are a disclosed proxy, not regulation scores."
        ),
        "sets": out_sets,
    }
