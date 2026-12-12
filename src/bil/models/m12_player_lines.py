"""Dated player-line baselines and a DNP-aware scorer (#557, M12.5.1).

Retrospective development evidence under ``docs/research/m12-contract.md``.
This module extends the #309 neutral next-game box forecasts into a common
evaluation surface for downstream player statistics (#558/#559). It is new
issue-specific code; no frozen module is edited.

Design (all rules frozen here, none tuned on scored outcomes):

* **Candidate pool, historical proxy only.** For a scheduled regular-season
  team-game on Eastern date ``D`` the pool is the ``pregame_roles`` recent-team
  pool of #309: players appearing in the team's last ten strictly earlier
  games whose last team before ``D`` is this team. The pool is fixed from
  strictly earlier boxes only; current/future participation never adds a
  player to it. Players who did play but were outside the pool are counted
  as omitted participants, never back-filled into forecasts. This pool is
  **not** a verified roster: rows carry
  ``eligibility_basis="historical_proxy_recent_team"`` and a proxy playing
  probability, while ``playing_probability`` stays null (unsupported).
* **Minutes and pace, fixed across arms.** Expected minutes are the frozen
  #39 ``project_minutes`` (last-ten strictly earlier team games rescaled to
  240); conditional minutes are the #309 role minutes given playing.
  Projected pace is the #309 pace proxy: the mean of each team's last ten
  strictly earlier observed paces (fallback 100). Every arm on a row uses
  these same minutes and pace, so a change of roster definition, minutes,
  pace or outcome availability cannot masquerade as skill: the scorer
  refuses mixed sample bases and paired contrasts are computed only on
  identical keys (see :func:`score_forecasts` and :func:`matched_key_check`).
* **Arms.** ``neutral_309`` (frozen Kalman per-36 rates through ``box_rates``,
  as in #309; its parent parameters were trained through 2023-07-01, so it is
  labelled not development-valid on the 2021-22/2022-23 folds),
  ``recent_per_minute`` (player's last ten regular appearances strictly
  earlier, per-36 rates, league fallback per statistic),
  ``recent_per_possession`` (same window, rates per player possession from
  the pinned ``poss`` column, forecast possessions =
  minutes/48 x projected pace) and ``league_prior`` (expanding strictly
  earlier league per-36 rate applied at the same minutes and pace; the
  simplest baseline retained per statistic unless a recent arm beats it on
  paired Monday-week intervals, per the falsification rule in the note).
* **Samples, never silently mixed.**
  ``conditional_on_playing`` scores only participated rows against
  conditional means; ``historical_proxy_all`` scores the whole proxy pool
  against unconditional means, with nonappearances scored as zero *by proxy
  assumption* (counted separately, never called eligible DNPs);
  ``eligible_roster`` scores only rows with a verified-roster basis, where
  a zero is scored only for an explicit DNP label and unknown membership or
  outcome stays unknown (excluded and counted). No verified historical
  roster is available in the pinned inputs, so the eligible sample has zero
  rows in the evidence run and is reported as unavailable, not imputed.

Evidence sets are the development folds 2021-22 and 2022-23, Gold 2023-24
and 2024-25 separately and pooled, and Silver 2025-26, regular season only.
Predictive quantiles are out of scope for #557 (means only, as in its
acceptance criteria); downstream distribution work belongs to #558/#559.

CLI (writes only to caller-chosen paths outside the repository)::

    python -m bil.models.m12_player_lines --data-root "$ROOT/data" \
        --output /tmp/m12-player557/evidence.json \
        --forecasts-csv /tmp/m12-player557/player-lines.csv.gz
"""

from __future__ import annotations

import argparse
import bisect
import csv
import gzip
import hashlib
import json
import math
import time
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from datetime import time as day_time
from pathlib import Path
from typing import Any, Literal, cast
from zoneinfo import ZoneInfo

import numpy as np

VERSION = "m12-player-lines-issue-557-v1"
EVIDENCE_LABEL = "retrospective_proxy_development"
EASTERN = ZoneInfo("America/New_York")

STATS = ("points", "rebounds", "assists", "threes")
StatName = Literal["points", "rebounds", "assists", "threes"]
ARMS = ("neutral_309", "recent_per_minute", "recent_per_possession", "league_prior")
SAMPLES = ("conditional_on_playing", "historical_proxy_all", "eligible_roster")
SampleName = Literal["conditional_on_playing", "historical_proxy_all", "eligible_roster"]

EVAL_SEASONS = (2021, 2022, 2023, 2024, 2025)
HISTORY_SEASONS = (2018, 2019, 2020)
POSSESSION_SEASONS = (*HISTORY_SEASONS, *EVAL_SEASONS)
SETS: tuple[tuple[str, tuple[int, ...]], ...] = (
    ("development_2021_22", (2021,)),
    ("development_2022_23", (2022,)),
    ("gold_2023_24", (2023,)),
    ("gold_2024_25", (2024,)),
    ("gold_pooled", (2023, 2024)),
    ("silver_2025_26", (2025,)),
)
RECENT_GAMES = 10
PACE_REFERENCE = 100.0
PACE_FALLBACK = 100.0
BOOTSTRAP_DRAWS = 10_000
BOOTSTRAP_SEED = 535
# Published #309 neutral box RMSEs on the 2024-25 matched panel
# (docs/research/darko-followup-results.md), rounded to four decimals.
PUBLISHED_309_RMSE_2024: dict[str, float] = {
    "points": 6.5285,
    "rebounds": 2.6583,
    "assists": 1.8346,
    "threes": 1.1487,
}
NEUTRAL_PARENT_TRAIN_CUTOFF = "2023-07-01"

BASIS_HISTORICAL_PROXY = "historical_proxy_recent_team"
BASIS_VERIFIED_ROSTER = "verified_roster"


def eastern_midnight_iso(day: date) -> str:
    return datetime.combine(day, day_time.min, tzinfo=EASTERN).isoformat()


def monday_week(day: date) -> date:
    """Monday of the Monday-Sunday Eastern week containing ``day``."""
    return day - timedelta(days=day.weekday())


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def verify_file_hash(path: Path, expected_sha256: str) -> str:
    """Return the file digest, raising unless it equals the pinned digest."""
    actual = _sha256_file(path)
    if actual != expected_sha256:
        raise ValueError(f"SHA-256 {actual} differs from the pin {expected_sha256} for {path}")
    return actual


# --- pure forecast core --------------------------------------------------------


@dataclass(frozen=True)
class HistoryAppearance:
    """One regular-season appearance usable in strictly-earlier rate windows."""

    game_date: date
    player_id: int
    minutes: float
    possessions: float | None
    counts: tuple[float | None, float | None, float | None, float | None]
    season_type: str = "regular"


@dataclass(frozen=True)
class RecentRates:
    per36: tuple[float, float, float, float]
    per_possession: tuple[float, float, float, float]
    league_fallback_per_minute: tuple[bool, bool, bool, bool]
    league_fallback_per_possession: tuple[bool, bool, bool, bool]
    minutes_exposure: tuple[float, float, float, float]
    possessions_exposure: tuple[float, float, float, float]


def rates_from_window(
    window: Sequence[HistoryAppearance],
    *,
    league_per36: Sequence[float],
    league_per_possession: Sequence[float],
) -> RecentRates:
    """Recent per-minute and per-possession rates over one window.

    Per statistic, sums run over window appearances whose count is known
    (and, for possessions, whose possession exposure is known). A statistic
    with no usable exposure falls back to the supplied league rate and is
    flagged, never silently carried at zero.
    """
    if len(league_per36) != 4 or len(league_per_possession) != 4:
        raise ValueError("league rates must have one value per statistic")
    per36: list[float] = []
    per_poss: list[float] = []
    fb_min: list[bool] = []
    fb_poss: list[bool] = []
    min_exp: list[float] = []
    poss_exp: list[float] = []
    for j in range(4):
        count = 0.0
        minutes = 0.0
        poss_count = 0.0
        poss = 0.0
        for row in window:
            value = row.counts[j]
            if value is None:
                continue
            count += value
            minutes += row.minutes
            if row.possessions is not None:
                poss_count += value
                poss += row.possessions
        min_exp.append(minutes)
        poss_exp.append(poss)
        if minutes > 0:
            per36.append(count * 36.0 / minutes)
            fb_min.append(False)
        else:
            per36.append(float(league_per36[j]))
            fb_min.append(True)
        if poss > 0:
            per_poss.append(poss_count / poss)
            fb_poss.append(False)
        else:
            per_poss.append(float(league_per_possession[j]))
            fb_poss.append(True)
    return RecentRates(
        per36=cast("tuple[float, float, float, float]", tuple(per36)),
        per_possession=cast("tuple[float, float, float, float]", tuple(per_poss)),
        league_fallback_per_minute=cast("tuple[bool, bool, bool, bool]", tuple(fb_min)),
        league_fallback_per_possession=cast("tuple[bool, bool, bool, bool]", tuple(fb_poss)),
        minutes_exposure=cast("tuple[float, float, float, float]", tuple(min_exp)),
        possessions_exposure=cast("tuple[float, float, float, float]", tuple(poss_exp)),
    )


def recent_window(
    history: Sequence[HistoryAppearance], origin: date, *, games: int = RECENT_GAMES
) -> tuple[HistoryAppearance, ...]:
    """Last ``games`` positive-minute regular appearances strictly before ``origin``."""
    eligible = sorted(
        (
            row
            for row in history
            if row.game_date < origin and row.minutes > 0 and row.season_type == "regular"
        ),
        key=lambda r: (r.game_date, r.player_id),
    )
    return tuple(eligible[-games:])


def arm_means(
    *,
    neutral_per36: Sequence[float],
    recent_per36: Sequence[float],
    recent_per_possession: Sequence[float],
    league_per36: Sequence[float],
    conditional_minutes: float,
    expected_minutes: float,
    pace48: float,
) -> tuple[
    dict[str, tuple[float, float, float, float]], dict[str, tuple[float, float, float, float]]
]:
    """Conditional and unconditional means per arm at fixed minutes and pace.

    Per-minute arms (neutral, recent, league) scale per-36 rates by
    ``minutes/36 * pace48/100`` exactly as #309; the per-possession arm
    scales by forecast possessions ``minutes/48 * pace48``. Conditional
    means use minutes given playing, unconditional means use #39 expected
    minutes. No arm sees different minutes or pace from another on a row.
    """
    for name, values in (
        ("neutral_per36", neutral_per36),
        ("recent_per36", recent_per36),
        ("recent_per_possession", recent_per_possession),
        ("league_per36", league_per36),
    ):
        if len(values) != 4 or any(not math.isfinite(v) for v in values):
            raise ValueError(f"{name} must be four finite rates")
    if conditional_minutes < 0 or expected_minutes < 0 or pace48 <= 0:
        raise ValueError("minutes must be nonnegative and pace positive")
    pace_ratio = pace48 / PACE_REFERENCE
    per_minute_rates = {
        "neutral_309": neutral_per36,
        "recent_per_minute": recent_per36,
        "league_prior": league_per36,
    }

    def scale_per_minute(
        rates: Sequence[float], minutes: float
    ) -> tuple[float, float, float, float]:
        factor = minutes / 36.0 * pace_ratio
        return cast(
            "tuple[float, float, float, float]",
            tuple(float(rates[j] * factor) for j in range(4)),
        )

    def scale_per_possession(minutes: float) -> tuple[float, float, float, float]:
        possessions = minutes / 48.0 * pace48
        return cast(
            "tuple[float, float, float, float]",
            tuple(float(recent_per_possession[j] * possessions) for j in range(4)),
        )

    conditional: dict[str, tuple[float, float, float, float]] = {
        arm: scale_per_minute(rates, conditional_minutes) for arm, rates in per_minute_rates.items()
    }
    unconditional: dict[str, tuple[float, float, float, float]] = {
        arm: scale_per_minute(rates, expected_minutes) for arm, rates in per_minute_rates.items()
    }
    conditional["recent_per_possession"] = scale_per_possession(conditional_minutes)
    unconditional["recent_per_possession"] = scale_per_possession(expected_minutes)
    return conditional, unconditional


@dataclass(frozen=True)
class ForecastRow:
    """One player/game/team/origin forecast with strict sample labelling."""

    game_id: str
    season_start_year: int
    game_date: date
    origin_iso: str
    team_id: str
    opp_team_id: str
    player_id: int
    eligibility_basis: str
    playing_probability: float | None
    playing_probability_basis: str
    p_play_historical_proxy: float | None
    conditional_minutes: float
    expected_minutes_39: float
    projected_pace48: float
    recent_games: int
    recent_minutes_exposure: float
    recent_possessions_exposure: float
    fallback_flags: tuple[str, ...]
    conditional_means: dict[str, tuple[float, float, float, float]]
    unconditional_means: dict[str, tuple[float, float, float, float]]
    actuals: tuple[float | None, float | None, float | None, float | None]
    actual_minutes: float
    appeared: bool
    participated: bool
    actual_basis: str
    explicit_dnp: bool | None = None

    def __post_init__(self) -> None:
        if self.eligibility_basis not in (BASIS_HISTORICAL_PROXY, BASIS_VERIFIED_ROSTER):
            raise ValueError(f"unknown eligibility basis {self.eligibility_basis!r}")
        for name, prob in (
            ("playing_probability", self.playing_probability),
            ("p_play_historical_proxy", self.p_play_historical_proxy),
        ):
            if prob is not None and not (0.0 <= prob <= 1.0):
                raise ValueError(f"{name} must lie in [0, 1]")
        if (
            self.eligibility_basis == BASIS_HISTORICAL_PROXY
            and self.playing_probability is not None
        ):
            raise ValueError("historical proxy rows carry no supported playing probability")
        if self.eligibility_basis == BASIS_VERIFIED_ROSTER and self.explicit_dnp not in (
            None,
            True,
            False,
        ):
            raise ValueError("explicit_dnp must be boolean or unknown")
        if self.conditional_minutes < 0 or self.expected_minutes_39 < 0 or self.actual_minutes < 0:
            raise ValueError("minutes must be nonnegative")
        if self.projected_pace48 <= 0 or not math.isfinite(self.projected_pace48):
            raise ValueError("projected pace must be positive and finite")
        for label, means in (
            ("conditional_means", self.conditional_means),
            ("unconditional_means", self.unconditional_means),
        ):
            if set(means) != set(ARMS):
                raise ValueError(f"{label} must carry exactly the arms {ARMS}")
            for arm, values in means.items():
                if len(values) != 4 or any(not math.isfinite(v) for v in values):
                    raise ValueError(f"{label}[{arm!r}] must be four finite means")
        if len(self.actuals) != 4:
            raise ValueError("actuals must have one value per statistic")
        if self.participated and not self.appeared:
            raise ValueError("a participated row must have appeared")
        if self.participated != (self.appeared and self.actual_minutes > 0):
            raise ValueError("participated must agree with appeared and positive minutes")

    @property
    def key(self) -> tuple[str, str, int, str]:
        return (self.game_id, self.team_id, self.player_id, self.origin_iso)


def _check_sample_basis(rows: Sequence[ForecastRow], sample: str) -> None:
    if sample not in SAMPLES:
        raise ValueError(f"unknown sample {sample!r}; expected one of {SAMPLES}")
    bases = {row.eligibility_basis for row in rows}
    if sample == "historical_proxy_all" and bases not in (set(), {BASIS_HISTORICAL_PROXY}):
        raise ValueError(
            "historical_proxy_all sample requires eligibility_basis="
            f"{BASIS_HISTORICAL_PROXY!r} on every row; got {sorted(bases)}"
        )
    if sample == "eligible_roster" and bases not in (set(), {BASIS_VERIFIED_ROSTER}):
        raise ValueError(
            "eligible_roster sample requires eligibility_basis="
            f"{BASIS_VERIFIED_ROSTER!r} on every row; got {sorted(bases)}"
        )
    if sample == "conditional_on_playing" and len(bases) > 1:
        raise ValueError(
            "conditional_on_playing rows mix eligibility bases "
            f"{sorted(bases)}; score each basis separately"
        )


def _actual_for(row: ForecastRow, sample: str, stat_index: int) -> float | None:
    """Scored actual for one row/statistic, or None when excluded/unknown."""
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


def _prediction_for(row: ForecastRow, sample: str, arm: str, stat_index: int) -> float:
    means = row.conditional_means if sample == "conditional_on_playing" else row.unconditional_means
    if arm not in means:
        raise ValueError(f"unknown arm {arm!r}; expected one of {ARMS}")
    return means[arm][stat_index]


def _check_duplicate_keys(rows: Sequence[ForecastRow]) -> None:
    seen: set[tuple[str, str, int, str]] = set()
    for row in rows:
        if row.key in seen:
            raise ValueError(f"duplicate forecast key {row.key}")
        seen.add(row.key)


def score_forecasts(
    rows: Sequence[ForecastRow], *, sample: SampleName, arms: Sequence[str] = ARMS
) -> dict[str, Any]:
    """Matched MAE/RMSE/bias and counts for one strict sample.

    Raises on mixed eligibility bases, duplicate keys, or unknown arms, so
    conditional, historical-proxy and eligible-roster samples cannot be
    silently mixed. Rows excluded by the sample definition and rows with an
    unknown actual component are counted separately per statistic.
    """
    _check_sample_basis(rows, sample)
    _check_duplicate_keys(rows)
    for arm in arms:
        if arm not in ARMS:
            raise ValueError(f"unknown arm {arm!r}; expected one of {ARMS}")
    out: dict[str, Any] = {}
    for arm in arms:
        out[arm] = {}
        for j, stat in enumerate(STATS):
            errors: list[float] = []
            biases: list[float] = []
            n_unknown = 0
            n_sample_excluded = 0
            for row in rows:
                actual = _actual_for(row, sample, j)
                if actual is None:
                    # Distinguish sample exclusion from an unknown component
                    # on an included row where possible.
                    if sample == "conditional_on_playing" and not row.participated:
                        n_sample_excluded += 1
                    elif (
                        sample == "eligible_roster"
                        and not row.appeared
                        and row.explicit_dnp is None
                    ):
                        n_unknown += 1
                    elif _would_be_included(row, sample):
                        n_unknown += 1
                    else:
                        n_sample_excluded += 1
                    continue
                pred = _prediction_for(row, sample, arm, j)
                errors.append(abs(pred - actual))
                biases.append(pred - actual)
            n = len(errors)
            out[arm][stat] = {
                "n": n,
                "n_unknown_actual": n_unknown,
                "n_sample_excluded": n_sample_excluded,
                "mae": float(np.mean(errors)) if n else None,
                "rmse": float(np.sqrt(np.mean(np.square(errors)))) if n else None,
                "bias": float(np.mean(biases)) if n else None,
            }
    return out


def _would_be_included(row: ForecastRow, sample: str) -> bool:
    if sample == "conditional_on_playing":
        return row.participated
    if sample == "historical_proxy_all":
        return row.appeared or row.actual_basis == "proxy_nonappearance"
    return row.appeared or row.explicit_dnp is True


def matched_key_check(left: Sequence[tuple[Any, ...]], right: Sequence[tuple[Any, ...]]) -> None:
    """Raise unless two forecast surfaces share exactly the same keys."""
    left_set, right_set = set(left), set(right)
    if left_set != right_set:
        raise ValueError(
            "paired comparison keys differ: "
            f"{len(left_set - right_set)} only in first, {len(right_set - left_set)} only in second"
        )
    if len(left) != len(left_set) or len(right) != len(right_set):
        raise ValueError("duplicate keys in a paired comparison surface")


def _week_interval(
    sums_by_week: Mapping[date, float],
    counts_by_week: Mapping[date, int],
    *,
    draws: int,
    seed: int,
) -> tuple[float, float] | None:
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


def paired_week_delta(
    rows: Sequence[ForecastRow],
    *,
    sample: SampleName,
    candidate: str,
    control: str,
    stat: StatName,
    draws: int = BOOTSTRAP_DRAWS,
    seed: int = BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """Paired candidate-minus-control MAE/MSE delta with Monday-week intervals.

    Both arms are read from the same rows, hence share keys, projected
    minutes, pace and actual availability by construction; the sample-basis
    and duplicate-key guards raise before any contrast is formed.
    """
    _check_sample_basis(rows, sample)
    _check_duplicate_keys(rows)
    matched_key_check([row.key for row in rows], [row.key for row in rows])
    if candidate not in ARMS or control not in ARMS:
        raise ValueError(f"unknown arm(s) {candidate!r}/{control!r}; expected one of {ARMS}")
    j = STATS.index(stat)
    mae_sums: dict[date, float] = defaultdict(float)
    mse_sums: dict[date, float] = defaultdict(float)
    counts: dict[date, int] = defaultdict(int)
    cand_abs: list[float] = []
    ctrl_abs: list[float] = []
    cand_sq: list[float] = []
    ctrl_sq: list[float] = []
    n_unknown = 0
    n_excluded = 0
    for row in rows:
        actual = _actual_for(row, sample, j)
        if actual is None:
            if _would_be_included(row, sample):
                n_unknown += 1
            else:
                n_excluded += 1
            continue
        week = monday_week(row.game_date)
        cand_err = _prediction_for(row, sample, candidate, j) - actual
        ctrl_err = _prediction_for(row, sample, control, j) - actual
        mae_sums[week] += abs(cand_err) - abs(ctrl_err)
        mse_sums[week] += cand_err * cand_err - ctrl_err * ctrl_err
        counts[week] += 1
        cand_abs.append(abs(cand_err))
        ctrl_abs.append(abs(ctrl_err))
        cand_sq.append(cand_err * cand_err)
        ctrl_sq.append(ctrl_err * ctrl_err)
    n = len(cand_abs)

    def _mean(values: list[float]) -> float | None:
        return float(np.mean(values)) if values else None

    return {
        "stat": stat,
        "sample": sample,
        "candidate": candidate,
        "control": control,
        "n": n,
        "n_unknown_actual": n_unknown,
        "n_sample_excluded": n_excluded,
        "weeks": len(counts),
        "mae_candidate": _mean(cand_abs),
        "mae_control": _mean(ctrl_abs),
        "delta_mae": (float(np.mean(cand_abs)) - float(np.mean(ctrl_abs))) if n else None,
        "ci95_week_mae": _week_interval(mae_sums, counts, draws=draws, seed=seed),
        "rmse_candidate": float(np.sqrt(np.mean(cand_sq))) if n else None,
        "rmse_control": float(np.sqrt(np.mean(ctrl_sq))) if n else None,
        "delta_mse": (float(np.mean(cand_sq)) - float(np.mean(ctrl_sq))) if n else None,
        "ci95_week_mse": _week_interval(mse_sums, counts, draws=draws, seed=seed),
    }


def beats_control(paired: Mapping[str, Any]) -> bool:
    """True only when the paired week interval for MAE lies wholly below zero."""
    interval = paired.get("ci95_week_mae")
    delta = paired.get("delta_mae")
    return bool(delta is not None and delta < 0 and interval is not None and interval[1] < 0)


# --- pinned historical loading and the dated sweep ------------------------------


@dataclass(frozen=True)
class BuildResult:
    forecasts: tuple[ForecastRow, ...]
    coverage_by_season: dict[str, Any]
    digests: dict[str, Any]


@dataclass
class _LeagueSums:
    count: list[float] = field(default_factory=lambda: [0.0] * 4)
    minutes: list[float] = field(default_factory=lambda: [0.0] * 4)
    poss_count: list[float] = field(default_factory=lambda: [0.0] * 4)
    possessions: list[float] = field(default_factory=lambda: [0.0] * 4)

    def add(self, row: HistoryAppearance) -> None:
        for j in range(4):
            value = row.counts[j]
            if value is None:
                continue
            self.count[j] += value
            self.minutes[j] += row.minutes
            if row.possessions is not None:
                self.poss_count[j] += value
                self.possessions[j] += row.possessions

    def rates(self) -> tuple[tuple[float, float, float, float], tuple[float, float, float, float]]:
        per36 = tuple(
            self.count[j] * 36.0 / self.minutes[j] if self.minutes[j] > 0 else 0.0 for j in range(4)
        )
        per_poss = tuple(
            self.poss_count[j] / self.possessions[j] if self.possessions[j] > 0 else 0.0
            for j in range(4)
        )
        return (
            cast("tuple[float, float, float, float]", per36),
            cast("tuple[float, float, float, float]", per_poss),
        )


def _canonical_player_id(value: Any) -> str:
    try:
        return str(int(value))
    except (TypeError, ValueError):
        return str(value)


def _load_pinned_possessions_and_pace(
    data_root: Path,
) -> tuple[
    dict[tuple[str, str], float],
    dict[int, dict[str, float]],
    dict[str, Any],
]:
    """Verify BOX_PINS hashes, then load player possessions and team pace."""
    import duckdb

    from bil.data.pilot_inputs import nba_game_id
    from bil.models.lebron.luck import BOX_PINS

    possessions: dict[tuple[str, str], float] = {}
    pace_by_season: dict[int, dict[str, float]] = {}
    digests: dict[str, Any] = {}
    with duckdb.connect() as db:
        db.execute("SET threads=2")
        for season in POSSESSION_SEASONS:
            snapshot, player_sha, team_sha = BOX_PINS[season]
            label = f"{season}-{(season + 1) % 100:02d}"
            folder = data_root / "raw" / label / snapshot
            player_path = folder / "player_game_logs.parquet"
            team_path = folder / "team_game_logs.parquet"
            verified_player = verify_file_hash(player_path, player_sha)
            verified_team = verify_file_hash(team_path, team_sha)
            digests[str(season)] = {
                "snapshot": snapshot,
                "player_game_logs_sha256": verified_player,
                "team_game_logs_sha256": verified_team,
            }
            for game_id, player_id, poss in db.execute(
                "SELECT game_id, player_id, poss FROM read_parquet(?) WHERE poss IS NOT NULL",
                [str(player_path)],
            ).fetchall():
                possessions[(nba_game_id(str(game_id)), _canonical_player_id(player_id))] = float(
                    poss
                )
            if season in EVAL_SEASONS:
                pace_by_season[season] = {
                    nba_game_id(str(game_id)): float(pace)
                    for game_id, pace in db.execute(
                        "SELECT game_id, avg(pace) FROM read_parquet(?) "
                        "WHERE pace > 0 GROUP BY game_id",
                        [str(team_path)],
                    ).fetchall()
                }
    return possessions, pace_by_season, digests


def _appearance_counts(a: Any) -> tuple[float | None, float | None, float | None, float | None]:
    rebounds = float(a.oreb + a.dreb) if a.oreb is not None and a.dreb is not None else None
    return (
        None if a.pts is None else float(a.pts),
        rebounds,
        None if a.ast is None else float(a.ast),
        None if a.fg3m is None else float(a.fg3m),
    )


def build_forecasts(data_root: Path) -> BuildResult:
    """Dated historical-proxy forecasts for the evaluation seasons.

    Appearances/games and the neutral Kalman parent are loaded through the
    exact #309 loaders (``_load_all_logs_and_games`` / ``_load_kalman_params``)
    so the 2024-25 neutral panel replicates #309; classifications in the
    evidence (notably the neutral parent's 2023-07-01 training cutoff) are
    recorded by the caller.
    """
    from bil.features.box import FEATURE_CODES
    from bil.models.darko.box_forecast import box_rates, pregame_roles
    from bil.models.darko.dpm import KalmanSkillTracker
    from bil.models.darko.validation import (
        SKILLS_BENCH,
        _load_all_logs_and_games,
        _load_kalman_params,
    )
    from bil.models.expected_impact_outer import ADDENDUM, parse_config
    from bil.models.team_outcomes import BoxIndex, project_minutes

    raw = data_root / "raw"
    processed = data_root / "processed"
    skills_path = processed / SKILLS_BENCH.relative_to("data/processed")
    digests: dict[str, Any] = {"skills_benchmark_sha256": _sha256_file(skills_path)}
    possessions, pace_by_season, box_digests = _load_pinned_possessions_and_pace(data_root)
    digests["box_pins"] = box_digests
    logs, games = _load_all_logs_and_games(raw, parse_config(ADDENDUM.read_text()))
    params = _load_kalman_params(skills_path)
    common = tuple(params[c].prior_mean for c in FEATURE_CODES)
    tracker = KalmanSkillTracker([a for s in sorted(logs) for a in logs[s]], params, {})
    index = BoxIndex.build(logs)

    history_by_player: dict[int, list[HistoryAppearance]] = defaultdict(list)
    regular_by_date: dict[date, list[HistoryAppearance]] = defaultdict(list)
    for season in sorted(logs):
        for a in logs[season]:
            if a.season_type != "regular" or a.minutes_ms <= 0:
                continue
            pid = int(a.player_id)
            hist = HistoryAppearance(
                game_date=a.game_date,
                player_id=pid,
                minutes=a.minutes_ms / 60_000.0,
                possessions=possessions.get((a.game_id, _canonical_player_id(a.player_id))),
                counts=_appearance_counts(a),
            )
            history_by_player[pid].append(hist)
            regular_by_date[a.game_date].append(hist)
    for rows_for_player in history_by_player.values():
        rows_for_player.sort(key=lambda r: (r.game_date, r.player_id))
    player_dates = {
        pid: [r.game_date for r in rows_for_player]
        for pid, rows_for_player in history_by_player.items()
    }

    forecasts: list[ForecastRow] = []
    coverage: dict[str, Any] = {}
    league = _LeagueSums()
    regular_dates = sorted(regular_by_date)
    league_pointer = 0
    first_eval_date = min(g.day for g in games if g.season in EVAL_SEASONS)

    for season in EVAL_SEASONS:
        games_by_day: dict[date, list[Any]] = defaultdict(list)
        for g in games:
            if g.season == season:
                games_by_day[g.day].append(g)
        apps_by_day: dict[date, list[Any]] = defaultdict(list)
        for box in logs[season]:
            apps_by_day[box.game_date].append(box)
        observed_pace = pace_by_season[season]
        pace_history: dict[str, list[float]] = defaultdict(list)
        season_coverage: dict[str, Any] = {
            "scheduled_regular_games": 0,
            "scheduled_regular_team_games": 0,
            "candidate_rows": 0,
            "participated_rows": 0,
            "proxy_nonappearance_rows": 0,
            "zero_minute_appearance_rows": 0,
            "omitted_participants": 0,
            "positive_participant_rows_total": 0,
            "unknown_actual_by_stat": {stat: 0 for stat in STATS},
        }
        for day in sorted(games_by_day):
            while league_pointer < len(regular_dates) and regular_dates[league_pointer] < day:
                for hist in regular_by_date[regular_dates[league_pointer]]:
                    league.add(hist)
                league_pointer += 1
            if day < first_eval_date:
                continue
            skills = tracker.advance_to(day)
            league_per36, league_per_poss = league.rates()
            matches = games_by_day[day]
            by_key = {(a.game_id, a.team_id, int(a.player_id)): a for a in apps_by_day[day]}
            schedule: list[tuple[str, str, str, bool]] = []
            for g in matches:
                for team, opp in (g.teams, reversed(g.teams)):
                    schedule.append((g.game_id, team, opp, not g.playoff))
            for gid, team, opp, is_regular in schedule:
                if not is_regular:
                    continue
                season_coverage["scheduled_regular_team_games"] += 1
                prior_pace = pace_history[team][-10:] + pace_history[opp][-10:]
                pace_estimate = float(np.mean(prior_pace)) if prior_pace else PACE_FALLBACK
                roles = pregame_roles(index, {}, season, team, day)
                baseline_minutes = project_minutes(index, season, team, day).minutes
                actual_participants = index.minutes.get((gid, team), {})
                season_coverage["positive_participant_rows_total"] += len(actual_participants)
                season_coverage["omitted_participants"] += len(
                    set(actual_participants) - set(roles)
                )
                for pid in sorted(roles):
                    role = roles[pid]
                    appearance = by_key.get((gid, team, pid))
                    appeared = appearance is not None
                    actual_minutes = appearance.minutes_ms / 60_000.0 if appearance else 0.0
                    participated = appeared and actual_minutes > 0
                    if appeared:
                        actuals = _appearance_counts(appearance)
                        actual_basis = "appeared"
                        for j, stat in enumerate(STATS):
                            if actuals[j] is None:
                                season_coverage["unknown_actual_by_stat"][stat] += 1
                    else:
                        actuals = (0.0, 0.0, 0.0, 0.0)
                        actual_basis = "proxy_nonappearance"
                    if appeared and actual_minutes == 0:
                        season_coverage["zero_minute_appearance_rows"] += 1
                    player_history = history_by_player.get(pid, [])
                    dates = player_dates.get(pid, [])
                    end = bisect.bisect_left(dates, day)
                    window = tuple(player_history[max(0, end - RECENT_GAMES) : end])
                    recent = rates_from_window(
                        window, league_per36=league_per36, league_per_possession=league_per_poss
                    )
                    neutral_rates = box_rates(
                        np.array(skills.means.get(str(pid), common), dtype=np.float64)
                    )
                    conditional, unconditional = arm_means(
                        neutral_per36=tuple(float(v) for v in neutral_rates),
                        recent_per36=recent.per36,
                        recent_per_possession=recent.per_possession,
                        league_per36=league_per36,
                        conditional_minutes=role.minutes_if_playing,
                        expected_minutes=baseline_minutes.get(pid, 0.0),
                        pace48=pace_estimate,
                    )
                    flags: list[str] = []
                    if str(pid) not in skills.means:
                        flags.append("neutral:league_prior_no_history")
                    for j, stat in enumerate(STATS):
                        if recent.league_fallback_per_minute[j]:
                            flags.append(f"recent_per_minute:{stat}:league_fallback")
                        if recent.league_fallback_per_possession[j]:
                            flags.append(f"recent_per_possession:{stat}:league_fallback")
                    forecasts.append(
                        ForecastRow(
                            game_id=gid,
                            season_start_year=season,
                            game_date=day,
                            origin_iso=eastern_midnight_iso(day),
                            team_id=team,
                            opp_team_id=opp,
                            player_id=pid,
                            eligibility_basis=BASIS_HISTORICAL_PROXY,
                            playing_probability=None,
                            playing_probability_basis="unsupported_historical_proxy_only",
                            p_play_historical_proxy=role.probability_play,
                            conditional_minutes=role.minutes_if_playing,
                            expected_minutes_39=baseline_minutes.get(pid, 0.0),
                            projected_pace48=pace_estimate,
                            recent_games=len(window),
                            recent_minutes_exposure=recent.minutes_exposure[0],
                            recent_possessions_exposure=recent.possessions_exposure[0],
                            fallback_flags=tuple(flags),
                            conditional_means=conditional,
                            unconditional_means=unconditional,
                            actuals=actuals,
                            actual_minutes=actual_minutes,
                            appeared=appeared,
                            participated=bool(participated),
                            actual_basis=actual_basis,
                        )
                    )
                    season_coverage["candidate_rows"] += 1
                    season_coverage["participated_rows"] += int(bool(participated))
                    season_coverage["proxy_nonappearance_rows"] += int(not appeared)
            for gid, team, _opp, _regular in schedule:
                if gid in observed_pace:
                    pace_history[team].append(observed_pace[gid])
        season_coverage["scheduled_regular_games"] = sum(
            1 for g in games if g.season == season and not g.playoff
        )
        season_coverage["participant_accounting_ok"] = (
            season_coverage["participated_rows"] + season_coverage["omitted_participants"]
            == season_coverage["positive_participant_rows_total"]
        )
        coverage[str(season)] = season_coverage
    return BuildResult(forecasts=tuple(forecasts), coverage_by_season=coverage, digests=digests)


# --- evidence -------------------------------------------------------------------


CONTRASTS: tuple[tuple[str, str], ...] = (
    ("recent_per_minute", "league_prior"),
    ("recent_per_possession", "recent_per_minute"),
    ("recent_per_minute", "neutral_309"),
    ("recent_per_possession", "neutral_309"),
    ("neutral_309", "league_prior"),
)


def _rows_for_seasons(rows: Sequence[ForecastRow], seasons: Sequence[int]) -> list[ForecastRow]:
    allowed = set(seasons)
    return [r for r in rows if r.season_start_year in allowed]


def score_sets(rows: Sequence[ForecastRow], *, draws: int = BOOTSTRAP_DRAWS) -> dict[str, Any]:
    """Per-set scores and paired contrasts for the proxy-available samples."""
    results: dict[str, Any] = {}
    for set_name, seasons in SETS:
        subset = _rows_for_seasons(rows, seasons)
        entry: dict[str, Any] = {"seasons": list(seasons), "forecast_rows": len(subset)}
        for sample in ("historical_proxy_all", "conditional_on_playing"):
            typed_sample: SampleName = sample
            entry[sample] = {
                "arms": score_forecasts(subset, sample=typed_sample),
                "paired": {
                    stat: {
                        f"{cand}_minus_{ctrl}": paired_week_delta(
                            subset,
                            sample=typed_sample,
                            candidate=cand,
                            control=ctrl,
                            stat=cast(StatName, stat),
                            draws=draws,
                        )
                        for cand, ctrl in CONTRASTS
                    }
                    for stat in STATS
                },
            }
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


def reproduction_309(rows: Sequence[ForecastRow]) -> dict[str, Any]:
    """Neutral 2024-25 proxy-panel RMSEs against the published #309 values."""
    subset = [r for r in rows if r.season_start_year == 2024]
    scored = score_forecasts(subset, sample="historical_proxy_all", arms=("neutral_309",))
    per_stat: dict[str, Any] = {}
    matches = True
    for stat in STATS:
        rmse = scored["neutral_309"][stat]["rmse"]
        published = PUBLISHED_309_RMSE_2024[stat]
        diff = None if rmse is None else rmse - published
        ok = bool(diff is not None and abs(diff) <= 5e-5)
        matches = matches and ok
        per_stat[stat] = {
            "rmse": rmse,
            "published_rmse_rounded": published,
            "diff_vs_published": diff,
            "matches_published_rounding": ok,
            "n": scored["neutral_309"][stat]["n"],
        }
    return {
        "season": 2024,
        "sample": "historical_proxy_all",
        "arm": "neutral_309",
        "per_stat": per_stat,
        "matches_published_rounding": matches,
        "note": (
            "published values are rounded to four decimals in "
            "docs/research/darko-followup-results.md; tolerance is the rounding unit"
        ),
    }


def _forecast_csv_rows(rows: Sequence[ForecastRow]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for r in rows:
        record: dict[str, Any] = {
            "origin_iso": r.origin_iso,
            "game_id": r.game_id,
            "season_start_year": r.season_start_year,
            "game_date": r.game_date.isoformat(),
            "team_id": r.team_id,
            "opp_team_id": r.opp_team_id,
            "player_id": r.player_id,
            "eligibility_basis": r.eligibility_basis,
            "playing_probability": r.playing_probability,
            "playing_probability_basis": r.playing_probability_basis,
            "p_play_historical_proxy": r.p_play_historical_proxy,
            "conditional_minutes": r.conditional_minutes,
            "expected_minutes_39": r.expected_minutes_39,
            "projected_pace48": r.projected_pace48,
            "recent_games": r.recent_games,
            "recent_minutes_exposure": r.recent_minutes_exposure,
            "recent_possessions_exposure": r.recent_possessions_exposure,
            "fallback_flags": ";".join(r.fallback_flags),
        }
        for arm in ARMS:
            for j, stat in enumerate(STATS):
                record[f"{arm}_conditional_{stat}"] = r.conditional_means[arm][j]
                record[f"{arm}_unconditional_{stat}"] = r.unconditional_means[arm][j]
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
    built = build_forecasts(data_root)
    rows = built.forecasts
    results = score_sets(rows, draws=bootstrap_draws)
    evidence: dict[str, Any] = {
        "version": VERSION,
        "evidence_label": EVIDENCE_LABEL,
        "evidence_class": (
            "retrospective development evidence on pinned artifacts; "
            "historical proxy pool labelled, not a verified roster; "
            "the neutral_309 parent was trained through "
            f"{NEUTRAL_PARENT_TRAIN_CUTOFF} (not development-valid on 2021-22/2022-23 "
            "folds; inspected development evidence thereafter)"
        ),
        "config": {
            "stats": list(STATS),
            "arms": list(ARMS),
            "samples": list(SAMPLES),
            "recent_games": RECENT_GAMES,
            "pace_reference": PACE_REFERENCE,
            "origin": "Eastern midnight on game_date; strictly earlier played dates only",
            "minutes": "frozen #39 project_minutes; conditional minutes from #309 pregame_roles",
            "pace": "#309 proxy: mean of each team's last-10 strictly earlier observed paces, fallback 100",
            "bootstrap_draws": bootstrap_draws,
            "bootstrap_seed": BOOTSTRAP_SEED,
            "paired_interval": "Monday-Sunday Eastern week resampling, seed 535",
        },
        "input_digests": built.digests,
        "coverage_by_season": built.coverage_by_season,
        "participant_accounting_ok": all(
            c["participant_accounting_ok"] for c in built.coverage_by_season.values()
        ),
        "reproduction_309": reproduction_309(rows),
        "results": results,
        "runtime_seconds": round(time.perf_counter() - started, 1),
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(evidence, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if forecasts_csv is not None:
        records = _forecast_csv_rows(rows)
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
        "--forecasts-csv", type=Path, help="pregame-only forecast CSV[.gz] (must not exist)"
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
