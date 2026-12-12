"""Isolate shooting luck and possession selection in impact targets (#547).

Retrospective development replay under ``docs/research/m12-contract.md``. This
module changes *training targets only*: one fixed impact solver (sparse
two-penalty RAPM, ridges 4000/8000) is fit on strictly earlier possessions and
scored on actual unadjusted future points. It is new issue-specific code and
modifies no frozen module.

Question (from #349, addressing #484): xPM's FT/3P expectation adjustment with
a 25% two-point weight looked better than raw and than 50% in Gold, but its
rates came from stable model rows plus box priors while #484 showed the
scored denominator and the estimation pool select attempts differently
(stopped-clock free throws are disproportionately on mixed-lineup
possessions). Here every arm shares the same possession keys and the same
canonical split-ledger exposures; only the training target changes.

Arms (points per possession, before the solver's x100 scaling):

* ``raw``: control points.
* ``ft3p``: raw + FT expectation + 3*3P expectation (2P weight 0).
* ``ft3p_2p25``: ft3p + 0.25 * 2 * 2P expectation (xPM's historical weight).
* ``ft3p_2p50``: ft3p + 0.50 * 2 * 2P expectation (sensitivity).
* ``ft3p_stableest`` (diagnostic): like ``ft3p`` but every rate count comes
  from stable-possession admitted attempts only (see choice-rule note).

Expectation swing for an attempt is ``p_hat - made`` in make units, times the
shot value. ``p_hat`` preserves the historical xPM/LEBRON two-stage padding
with the frozen S7 pseudo-counts (FT 24.11, 3P 242.61, 2P 127.33) and the
trailing-30-day league recentering (500-attempt gate, clip [0.001, 0.999]),
but every count entering the primary arms is restricted to *admitted*
attempts (below) from strictly earlier Eastern game dates -- never box logs
and never stable-only model rows. The diagnostic arm restricts those same
counts further, to stable-possession admitted attempts. This season's shooter counts use only admitted attempts with
``known_day < D`` (``known_day = max(game_date, observed_date)``; in the
historical pins observed equals played, so every output is labelled
``retrospective_proxy_development``). The prior-season shooter/league counts
are complete-season admitted pools from the prior season. They are used only
under an enforced season-boundary ordering on the loaded inputs: for each
adjacent pair the loader/orchestrator verifies
``max(prior-season admitted known_day) < min(target-season possession
known_day)`` and fails closed otherwise, so no late prior-season observation
can leak into a target date. This holds on the pinned inputs (adjacent NBA
seasons do not overlap in known_day) and is recorded per season in the
evidence audit; it is never merely assumed from season labels.

Recentering convention (precise): for an attempt on day ``D`` the trailing
window ends at ``E``, the most recent earlier regular-season daily row with
``E < D`` (not necessarily ``D-1`` -- playoff attempts and attempts after a
break reuse the last regular window, however stale), and includes regular
daily rows with ``E - 29 <= day <= E``. If those rows hold at least 500
admitted attempts of the class, ``delta = (makes - sum p_raw) / attempts``
over that window and ``p_hat = clip(p_raw + delta)``; otherwise no delta.

Ownership (actual shot ownership on the #484 split ledgers): a made attempt
follows its control-possession credit in ``score_ledger``; a miss follows its
physical ``possession_seq`` in ``attempt_ledger``. An attempt is admitted only
when that possession is an eligible ``possession_segment`` possession whose
offense team is the shooting team. Technical/flagrant free throws and V3 team
heaves are never adjusted and never enter rate pools; they are audited.
Free-throw trip finality is *not* inferred here: possession boundaries come
from the pinned pilot parser (real FT ordinals, #555), each ordinary FT
attempt is adjusted individually, and no continuation is invented from the
attempt sequence. Ordinal coverage on regular-season FTs is audited against
the raw archives.

Exposure: one row per eligible possession on the full pool (stable plus
mixed), with canonical ``possession_weight`` segment shares from the split
ledgers -- identical across arms. Zero-exposure (stopped-clock) segments keep
their canonical weight (zero, or the equal-split fallback when a possession
has no timed exposure); that v1 exposure assumption is audited, not changed.

Solver/folds (fixed before scoring): expanding season-ahead fits. For each
evaluation season S in {2021, 2022, 2023, 2024, 2025} the fit uses W2 rows
(known_day in the 730 days strictly before the season's first known day),
ridges 4000/8000, unit weights. Predictions are scored on season S actual
points: regular season is the decision stage; playoffs and stable/mixed
slices are reported separately. Metrics per arm: MSE, mean error
(prediction minus actual), level-free MSE (MSE minus squared bias), and an
in-slice OLS-calibrated MSE labelled diagnostic-only (it is fit on the scored
slice, is slope/scale-sensitive, can reverse the raw ordering -- e.g. Gold
2024-25 -- and must never decide adoption). Paired contrasts carry bootstrap
intervals for all four deltas (raw MSE, mean error, level-free and in-slice
calibrated), recomputed from cluster sufficient statistics per resample. As a #484-style sensitivity, a
disposition-recentered view also recenters each arm's predictions by the
training stable/mixed x regular/playoff group (the arm's training-prediction
group center replaced by the training actual group mean); it never decides
the choice. Paired contrasts use Monday-Sunday Eastern-week cluster
bootstrap (10,000 draws, seed 535, per #535) with whole-game intervals as
sensitivity on pooled slices.

Choice rule for #548 (dev-only; revised at lead review -- the first commit's
module-declared rule was never externally registered, and Gold/Silver had
already been inspected, so they are descriptive only and never decide). A
comparison is "supported" when, on regular-season full-pool dev-pooled
(2021-22 + 2022-23) possessions, the candidate beats the control on point
estimate with week-interval upper bound < 0 and the dev level-free delta is
also negative:

1. If ``ft3p`` vs ``raw`` is not supported, choose ``raw``.
2. Else if ``ft3p_2p25`` vs ``ft3p`` is supported and ``ft3p_2p50`` vs
   ``ft3p_2p25`` is also supported, choose ``ft3p_2p50``; if only the 25%
   step is supported, choose ``ft3p_2p25``.
3. Else choose ``ft3p`` (2P weight 0).

Diagnostic arm ``ft3p_stableest`` isolates the estimation pool: its FT/3P
rates (priors, shooter updates and recentering) are estimated only from
admitted attempts on stable possessions -- the historical xPM pool -- but
p_hat is predicted for *all* admitted attempts and the same training
possessions are adjusted, with the same solver. Contrasts
``ft3p_stableest - ft3p`` (estimation-pool effect at a fixed denominator) and
``ft3p_stableest - raw`` are reported on identical stable/mixed/full slices;
they never enter the choice rule except as evidence about the pool effect.
The in-slice calibrated MSE is diagnostic-only and never decides anything.

If the apparent gain depends on a changed pool, level bias or unstable
calibration, the rule above retains the simpler target. Luck-adjusted
production is never used to grade actual outcomes.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import resource
import sys
import time
from bisect import bisect_left
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray
from scipy.sparse import csr_matrix, hstack  # type: ignore[import-untyped]

from bil.models.rapm.reference import RAPMDesign, _solve_rapm

VERSION = "m12-luck-issue-547-v1"
EVIDENCE_LABEL = "retrospective_proxy_development"
BOOTSTRAP_DRAWS = 10_000
BOOTSTRAP_SEED = 535

SHOT_CLASSES = ("ft", "fg3", "fg2")
SHOT_VALUE = {"ft": 1.0, "fg3": 3.0, "fg2": 2.0}
# Historical S7 / xPM stabilized pseudo-counts (preserved defaults).
X_PRIORS = {"ft": 24.11, "fg3": 242.61, "fg2": 127.33}
# Emergency league rates, used only when no prior-season admitted league
# attempts exist at all (flagged in the audit; unused on the pinned folds
# after the first loaded season).
DEFAULT_LEAGUE_RATE = {"ft": 0.76, "fg3": 0.355, "fg2": 0.525}
ARM_ORDER = ("raw", "ft3p", "ft3p_2p25", "ft3p_2p50", "ft3p_stableest")
W2_BY_ARM = {
    "raw": 0.0,
    "ft3p": 0.0,
    "ft3p_2p25": 0.25,
    "ft3p_2p50": 0.50,
    "ft3p_stableest": 0.0,
}
CONTRASTS: tuple[tuple[str, str], ...] = (
    ("ft3p", "raw"),
    ("ft3p_2p25", "ft3p"),
    ("ft3p_2p25", "raw"),
    ("ft3p_2p50", "ft3p_2p25"),
    ("ft3p_2p50", "ft3p"),
    # Estimation-pool diagnostic at a fixed denominator/solver: stable-only
    # rate estimation vs full admitted-pool estimation, same possessions.
    ("ft3p_stableest", "ft3p"),
    ("ft3p_stableest", "raw"),
)
# Seasons whose split ledgers provide targets; 2018 supplies prior-season
# admitted pools for 2019 targets only.
TARGET_SEASONS = (2019, 2020, 2021, 2022, 2023, 2024, 2025)
PRIOR_ONLY_SEASON = 2018
EVAL_SEASONS = (2021, 2022, 2023, 2024, 2025)
SLICES: tuple[tuple[str, tuple[int, ...]], ...] = (
    ("dev_2021_22", (2021,)),
    ("dev_2022_23", (2022,)),
    ("dev_pooled", (2021, 2022)),
    ("gold_2023_24", (2023,)),
    ("gold_2024_25", (2024,)),
    ("gold_pooled", (2023, 2024)),
    ("silver_2025_26", (2025,)),
    ("all_eval_pooled", (2021, 2022, 2023, 2024, 2025)),
)
OFFENSE_RIDGE = 4000.0
DEFENSE_RIDGE = 8000.0
TEMPORAL_DAYS = 730  # W2, as in the #484 replay defaults


@dataclass(frozen=True)
class LuckConfig:
    """Frozen rate/solver rules. Nothing here is tuned on outcomes."""

    x_priors: dict[str, float] = field(default_factory=lambda: dict(X_PRIORS))
    recenter_window_days: int = 30
    recenter_min_attempts: int = 500
    p_hat_clip: tuple[float, float] = (0.001, 0.999)
    offense_ridge: float = OFFENSE_RIDGE
    defense_ridge: float = DEFENSE_RIDGE
    temporal_days: int = TEMPORAL_DAYS


def monday_week(day: date) -> date:
    """Monday of the Eastern calendar week containing ``day``."""
    return day - timedelta(days=day.weekday())


def known_day(game_date: date, observed_date: date) -> date:
    """Point-in-time day for a historical row: both dates strictly matter."""
    return max(game_date, observed_date)


def check_season_boundary(
    prior_max_known_day: date | None,
    target_min_known_day: date,
    *,
    prior_label: str,
    target_label: str,
) -> dict[str, str | None]:
    """Fail closed unless every prior-season observation precedes the target.

    Complete prior-season pools are valid for all target dates only when the
    loaded inputs satisfy this ordering; a late observation (e.g. a prior
    season row observed on/after the target season's first day) raises.
    """
    if prior_max_known_day is None:
        return {
            "prior_max_known_day": None,
            "target_min_known_day": target_min_known_day.isoformat(),
        }
    if not prior_max_known_day < target_min_known_day:
        raise ValueError(
            f"season boundary leak: {prior_label} max known_day "
            f"{prior_max_known_day.isoformat()} is not strictly before "
            f"{target_label} min known_day {target_min_known_day.isoformat()}"
        )
    return {
        "prior_max_known_day": prior_max_known_day.isoformat(),
        "target_min_known_day": target_min_known_day.isoformat(),
    }


def padded_rate(made: float, attempts: float, prior: float, x: float) -> float:
    """Declared shrinkage: (made + X*prior) / (attempts + X)."""
    if attempts < 0 or made < 0 or made > attempts:
        raise ValueError("inconsistent made/attempts counts")
    if not (0.0 <= prior <= 1.0) or x <= 0:
        raise ValueError("prior rate outside [0, 1] or non-positive X")
    return (made + x * prior) / (attempts + x)


def two_stage_rate(
    this_made: float,
    this_att: float,
    prior_made: float,
    prior_att: float,
    league_prior_rate: float,
    x: float,
) -> float:
    """xPM padding: this season toward the shooter's prior season, itself
    padded toward the prior-season league rate."""
    p_prior = padded_rate(prior_made, prior_att, league_prior_rate, x)
    return padded_rate(this_made, this_att, p_prior, x)


def ft_trip_status(attempt: int | None, total: int | None) -> str:
    """Finality from a real trip ordinal (#555); never inferred from sequence."""
    if attempt is None or total is None:
        return "unknown"
    if attempt < 1 or total < 1 or attempt > total:
        raise ValueError(f"invalid FT ordinal {attempt} of {total}")
    return "final" if attempt == total else "nonfinal"


def audit_ft_ordinals(rows: Sequence[tuple[str, int | None, int | None]]) -> dict[str, int]:
    """Count (shot_class, ordinal status) over raw-archive FT evidence rows."""
    counts: Counter[str] = Counter()
    for shot_class, attempt, total in rows:
        counts[f"{shot_class}/{ft_trip_status(attempt, total)}"] += 1
    return dict(sorted(counts.items()))


def resolve_attempt_possession(
    points_delta: int,
    physical_possession: tuple[str, int, int] | None,
    credited_possession: tuple[str, int, int] | None,
) -> tuple[tuple[str, int, int] | None, str]:
    """Ownership: makes follow control credit, misses follow physical play."""
    if points_delta > 0:
        if credited_possession is None:
            return None, "made_without_control_credit"
        return credited_possession, "made_credited"
    if physical_possession is None:
        return None, "miss_without_physical_possession"
    return physical_possession, "miss_physical"


@dataclass(frozen=True)
class AttemptInput:
    """One admitted attempt entering rate estimation / target swings."""

    shooter_id: str | None
    shot_class: str
    made: bool
    known_day: date
    season_type: str
    possession_index: int
    on_stable: bool = False  # resolved possession is a stable model row
    seq: int = 0  # pilot event sequence (deterministic quarantine order)


@dataclass(frozen=True)
class AttemptHat:
    p_raw: float  # two-stage padded rate, before recentering
    p_hat: float  # after trailing-30-day recentering (primary)
    this_tries: int  # shooter's earlier admitted tries this season
    prior_tries: int  # shooter's admitted tries in the prior season


def assign_hats(
    attempts: Sequence[AttemptInput],
    *,
    prior_shooter_counts: Mapping[tuple[str, str], tuple[int, int]],
    prior_league_rates: Mapping[str, float | None],
    config: LuckConfig | None = None,
    estimation_mask: Sequence[bool] | None = None,
) -> list[AttemptHat]:
    """Strictly-earlier admitted-only p_hat per attempt, in input order.

    This-season counts exclude the attempt's whole known_day (same-day games
    never contribute). Recentering mirrors xPM v3 on admitted attempts only,
    with this precise convention: the window ends at E, the most recent
    earlier regular-season daily row (E < D, not necessarily D-1), and spans
    daily rows in [E-29, E]; playoff attempts reuse the last regular window.
    Prior-season pools passed in must come from a season satisfying the
    enforced boundary max(prior known_day) < min(target known_day) (see
    ``check_season_boundary``); this function cannot re-filter aggregates.
    ``estimation_mask`` (default: every attempt) selects which attempts may
    enter this-season shooter counts and recentering; every attempt still
    receives a predicted p_hat. The stable-only diagnostic passes the
    on-stable mask plus stable-only prior pools, so priors, updates and
    recentering all use the historical stable pool while predictions cover
    all admitted attempts.
    """
    cfg = config or LuckConfig()
    if estimation_mask is not None and len(estimation_mask) != len(attempts):
        raise ValueError("estimation_mask misaligned with attempts")
    in_estimation = estimation_mask if estimation_mask is not None else [True] * len(attempts)
    for row in attempts:
        if row.shot_class not in SHOT_CLASSES:
            raise ValueError(f"attempt class {row.shot_class!r} is not an ordinary class")
        if row.possession_index < 0:
            raise ValueError("admitted attempt needs a possession index")
    # Shooter/class daily counts -> strictly-earlier cumulative counts.
    daily: dict[tuple[str, str, date], list[int]] = defaultdict(lambda: [0, 0])
    for row, use in zip(attempts, in_estimation, strict=True):
        if row.shooter_id is None or not use:
            continue
        cell = daily[(row.shooter_id, row.shot_class, row.known_day)]
        cell[1] += 1
        cell[0] += int(row.made)
    days_by_group: dict[tuple[str, str], list[date]] = defaultdict(list)
    for shooter, cls, day in daily:
        days_by_group[(shooter, cls)].append(day)
    # Cumulative estimation counts through each estimation day, per group.
    # Lookup is as-of (last estimation day strictly before the attempt's day),
    # which matters when estimation_mask excludes some attempts/days.
    group_series: dict[tuple[str, str], tuple[list[date], list[tuple[int, int]]]] = {}
    for group, days in days_by_group.items():
        ordered = sorted(days)
        cum_after: list[tuple[int, int]] = []
        made_cum = att_cum = 0
        for day in ordered:
            cell = daily[(group[0], group[1], day)]
            made_cum += cell[0]
            att_cum += cell[1]
            cum_after.append((made_cum, att_cum))
        group_series[group] = (ordered, cum_after)

    hats_raw: list[float] = []
    this_tries: list[int] = []
    prior_tries: list[int] = []
    for row in attempts:
        league = prior_league_rates.get(row.shot_class)
        if league is None:
            league = DEFAULT_LEAGUE_RATE[row.shot_class]
        x = cfg.x_priors[row.shot_class]
        if row.shooter_id is None:
            p_raw = league
            this_tries.append(0)
            prior_tries.append(0)
        else:
            prior_made, prior_att = prior_shooter_counts.get(
                (row.shooter_id, row.shot_class), (0, 0)
            )
            group_days, group_cum = group_series.get((row.shooter_id, row.shot_class), ([], []))
            pos = bisect_left(group_days, row.known_day) - 1
            this_made, this_att = group_cum[pos] if pos >= 0 else (0, 0)
            p_raw = two_stage_rate(this_made, this_att, prior_made, prior_att, league, x)
            this_tries.append(this_att)
            prior_tries.append(prior_att)
        hats_raw.append(p_raw)

    # Trailing recentering over regular-season estimation attempts only.
    reg_daily: dict[tuple[str, date], list[float]] = defaultdict(lambda: [0.0, 0.0, 0.0])
    for row, p_raw, use in zip(attempts, hats_raw, in_estimation, strict=True):
        if row.season_type != "regular" or not use:
            continue
        rcell = reg_daily[(row.shot_class, row.known_day)]
        rcell[0] += 1.0
        rcell[1] += float(row.made)
        rcell[2] += p_raw
    trailing: dict[str, tuple[list[date], list[tuple[float, float, float]]]] = {}
    for cls in SHOT_CLASSES:
        days = sorted(day for (c, day) in reg_daily if c == cls)
        rows: list[tuple[float, float, float]] = []
        left = 0
        run_att = run_made = run_p = 0.0
        for right, day in enumerate(days):
            rcell = reg_daily[(cls, day)]
            run_att += rcell[0]
            run_made += rcell[1]
            run_p += rcell[2]
            while (day - days[left]).days >= cfg.recenter_window_days:
                old = reg_daily[(cls, days[left])]
                run_att -= old[0]
                run_made -= old[1]
                run_p -= old[2]
                left += 1
            rows.append((run_att, run_made, run_p))
        trailing[cls] = (days, rows)

    lo, hi = cfg.p_hat_clip
    hats: list[AttemptHat] = []
    for i, row in enumerate(attempts):
        days, rows = trailing[row.shot_class]
        pos = bisect_left(days, row.known_day) - 1
        delta = 0.0
        if pos >= 0:
            att_c, made_c, p_c = rows[pos]
            if att_c >= cfg.recenter_min_attempts:
                delta = (made_c - p_c) / att_c
        hats.append(
            AttemptHat(
                p_raw=hats_raw[i],
                p_hat=min(hi, max(lo, hats_raw[i] + delta)),
                this_tries=this_tries[i],
                prior_tries=prior_tries[i],
            )
        )
    return hats


def prior_pools(
    attempts: Sequence[AttemptInput],
) -> tuple[dict[tuple[str, str], tuple[int, int]], dict[str, float | None]]:
    """Complete-season admitted pools for use as the next season's prior."""
    shooter: dict[tuple[str, str], list[int]] = defaultdict(lambda: [0, 0])
    league: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for row in attempts:
        if row.shot_class not in SHOT_CLASSES:
            raise ValueError(f"attempt class {row.shot_class!r} is not an ordinary class")
        league[row.shot_class][1] += 1
        league[row.shot_class][0] += int(row.made)
        if row.shooter_id is not None:
            cell = shooter[(row.shooter_id, row.shot_class)]
            cell[1] += 1
            cell[0] += int(row.made)
    rates: dict[str, float | None] = {
        cls: (league[cls][0] / league[cls][1] if league[cls][1] > 0 else None)
        for cls in SHOT_CLASSES
    }
    return {key: (v[0], v[1]) for key, v in shooter.items()}, rates


def arm_targets(control_points: float, d_ft: float, d_fg3: float, d_fg2: float) -> dict[str, float]:
    """All four arm targets (points per possession) from per-class swings."""
    base = control_points + d_ft + 3.0 * d_fg3
    return {
        "raw": float(control_points),
        "ft3p": float(base),
        "ft3p_2p25": float(base + 0.25 * 2.0 * d_fg2),
        "ft3p_2p50": float(base + 0.50 * 2.0 * d_fg2),
    }


def quarantine_excess_makes(
    control_points: NDArray[np.float64],
    possession_index: NDArray[np.int64],
    seq: NDArray[np.int64],
    made: NDArray[np.bool_],
    shot_value: NDArray[np.float64],
) -> NDArray[np.bool_]:
    """Keep-mask dropping adjustments for made points beyond control coverage.

    A handful of admitted makes are credited to possessions whose segment
    control points do not include them (excess confirmed by audit). Adjusting
    such a make would invent a negative swing for points never counted in the
    target. Makes are admitted to coverage in event order per possession up
    to the control total; excess makes are quarantined (swing 0) while the
    possession itself stays in every denominator. Misses are always kept.
    """
    if not (len(possession_index) == len(seq) == len(made) == len(shot_value)):
        raise ValueError("attempt arrays misaligned")
    keep = np.ones(len(made), dtype=bool)
    covered = np.zeros(len(control_points), dtype=np.float64)
    order = np.lexsort((seq, possession_index))
    for i in order:
        if not made[i]:
            continue
        p = int(possession_index[i])
        pts = float(shot_value[i])
        if covered[p] + pts <= control_points[p] + 1e-9:
            covered[p] += pts
        else:
            keep[i] = False
    return keep


def validate_segment_shares(
    possession_index: NDArray[np.int64], shares: NDArray[np.float64], n_possessions: int
) -> None:
    """Canonical split weights must sum to one on every possession present."""
    if not np.all(np.isfinite(shares)) or np.any(shares < 0) or np.any(shares > 1):
        raise ValueError("segment shares must be finite and in [0, 1]")
    totals = np.bincount(possession_index, weights=shares, minlength=n_possessions)
    present = np.bincount(possession_index, minlength=n_possessions) > 0
    if not np.allclose(totals[present], 1.0, rtol=0.0, atol=1e-9):
        raise ValueError("segment shares do not sum to one per possession")


def build_fractional_design(
    possession_index: NDArray[np.int64],
    shares: NDArray[np.float64],
    offense: NDArray[np.int64],
    defense: NDArray[np.int64],
    player_ids: Sequence[int],
    n_rows: int,
) -> csr_matrix:
    """Intercept + share-weighted offense (+1) / defense (-1) CSR design."""
    if offense.shape != defense.shape or offense.ndim != 2 or offense.shape[1] != 5:
        raise ValueError("offense/defense must be (segments, 5) arrays")
    if not (len(possession_index) == len(shares) == len(offense)):
        raise ValueError("segment arrays misaligned")
    validate_segment_shares(possession_index, shares, n_rows)
    players = np.asarray(player_ids, dtype=np.int64)
    if len(players) == 0 or np.any(np.diff(players) <= 0):
        raise ValueError("player_ids must be nonempty and strictly increasing")
    off_cols = np.searchsorted(players, offense)
    def_cols = np.searchsorted(players, defense)
    if np.any(off_cols >= len(players)) or np.any(def_cols >= len(players)):
        raise ValueError("segment player outside player_ids")
    # searchsorted can land on a neighbour for absent ids; verify exact hits.
    if not np.array_equal(players[off_cols], offense) or not np.array_equal(
        players[def_cols], defense
    ):
        raise ValueError("segment player outside player_ids")
    keep = shares > 0
    rows = np.repeat(possession_index[keep], 10)
    cols = np.concatenate([1 + off_cols[keep], 1 + len(players) + def_cols[keep]], axis=1).ravel()
    values = (shares[keep][:, None] * np.array([1.0] * 5 + [-1.0] * 5)).ravel()
    pieces = csr_matrix((values, (rows, cols)), shape=(n_rows, 1 + 2 * len(players)))
    return hstack([csr_matrix(np.ones((n_rows, 1))), pieces[:, 1:]], format="csr")


def fit_effects(
    train_matrix: csr_matrix,
    player_ids: Sequence[int],
    y_train_pp100: NDArray[np.float64],
    config: LuckConfig | None = None,
) -> tuple[float, NDArray[np.float64]]:
    """Fit the one fixed solver; return (intercept, offense-then-defense effects)."""
    cfg = config or LuckConfig()
    if train_matrix.shape[0] != len(y_train_pp100) or len(y_train_pp100) == 0:
        raise ValueError("training design/response misaligned or empty")
    design = RAPMDesign(
        tuple(int(p) for p in player_ids),
        train_matrix,
        np.asarray(y_train_pp100, dtype=np.float64),
        np.ones(len(y_train_pp100), dtype=np.float64),
    )
    fit = _solve_rapm(design, cfg.offense_ridge, cfg.defense_ridge)
    effects = np.array(
        [fit.offense[p] for p in player_ids] + [fit.defense[p] for p in player_ids],
        dtype=np.float64,
    )
    return float(fit.intercept), effects


def predict_effects(
    intercept: float, effects: NDArray[np.float64], matrix: csr_matrix
) -> NDArray[np.float64]:
    if matrix.shape[1] != 1 + len(effects):
        raise ValueError("design width does not match effects")
    return np.asarray(intercept + matrix[:, 1:] @ effects).ravel()


def fit_and_predict(
    train_matrix: csr_matrix,
    player_ids: Sequence[int],
    y_train_pp100: NDArray[np.float64],
    score_matrix: csr_matrix,
    config: LuckConfig | None = None,
) -> NDArray[np.float64]:
    """Fit the one fixed solver on training targets; predict scored rows."""
    if train_matrix.shape[1] != score_matrix.shape[1]:
        raise ValueError("train/score designs differ in width")
    intercept, effects = fit_effects(train_matrix, player_ids, y_train_pp100, config)
    return predict_effects(intercept, effects, score_matrix)


def _metric_deltas_from_totals(totals: Any) -> dict[str, Any]:
    """Paired deltas from cluster sufficient totals.

    Totals columns: n, Sy, Syy, Sp_c, Spp_c, Spy_c, Sp_r, Spp_r, Spy_r.
    Level-free recomputes each arm's bias on the (resampled) totals;
    calibrated recomputes each arm's in-slice OLS slope/intercept on the
    totals. Calibrated deltas are therefore in-slice diagnostics: their
    scale depends on the fitted slope, and their ordering can reverse the
    raw-MSE ordering (observed in Gold 2024-25).
    """
    t = np.asarray(totals, dtype=np.float64)
    n, sy, syy = t[..., 0], t[..., 1], t[..., 2]

    def parts(sp: Any, spp: Any, spy: Any) -> tuple[Any, Any, Any, Any]:
        bias = (sp - sy) / n
        mse = (spp - 2.0 * spy + syy) / n
        denom = n * spp - sp * sp
        slope = np.where(denom > 0, (n * spy - sp * sy) / np.where(denom > 0, denom, 1.0), 0.0)
        intercept = (sy - slope * sp) / n
        cal = (
            syy
            + intercept**2 * n
            + slope**2 * spp
            - 2.0 * intercept * sy
            - 2.0 * slope * spy
            + 2.0 * intercept * slope * sp
        ) / n
        return bias, mse, mse - bias**2, cal

    bc, mc, lc, cc = parts(t[..., 3], t[..., 4], t[..., 5])
    br, mr, lr, cr = parts(t[..., 6], t[..., 7], t[..., 8])
    return {
        "mse": mc - mr,
        "mean_error": bc - br,
        "level_free_mse": lc - lr,
        "calibrated_mse": cc - cr,
    }


def _paired_bootstrap(
    y: NDArray[np.float64],
    candidate: NDArray[np.float64],
    control: NDArray[np.float64],
    codes: NDArray[np.int64],
    draws: int,
    seed: int,
) -> dict[str, tuple[float, list[float]]]:
    """Point deltas + percentile intervals for all four metrics, one bootstrap.

    Resamples whole clusters (weeks or games) and recomputes mean-error,
    level-free and in-slice calibrated deltas from cluster sufficient
    statistics on every draw -- never from per-arm point estimates alone.
    """
    if len(y) == 0:
        return {}
    uniq, codes_arr = np.unique(codes, return_inverse=True)
    n_clusters = int(uniq.size)
    if n_clusters == 0:
        return {}
    k = n_clusters
    codes = codes_arr.astype(np.int64)
    columns = [
        np.ones(len(y)),
        y,
        y * y,
        candidate,
        candidate * candidate,
        candidate * y,
        control,
        control * control,
        control * y,
    ]
    stats = np.column_stack([np.bincount(codes, weights=c, minlength=k) for c in columns])
    point_raw = _metric_deltas_from_totals(stats.sum(axis=0))
    point = {name: float(value) for name, value in point_raw.items()}
    rng = np.random.default_rng(seed)
    probs = np.full(k, 1.0 / k)
    boot: dict[str, NDArray[np.float64]] = {name: np.empty(draws) for name in point}
    done = 0
    while done < draws:
        take = min(500, draws - done)
        picks = rng.multinomial(k, probs, size=take)
        vals = _metric_deltas_from_totals(picks @ stats)
        for name in boot:
            boot[name][done : done + take] = vals[name]
        done += take
    out: dict[str, tuple[float, list[float]]] = {}
    for name, estimate in point.items():
        lo, hi = np.percentile(boot[name], [2.5, 97.5])
        out[name] = (estimate, [float(lo), float(hi)])
    return out


def _codes(labels: Sequence[Any] | NDArray[np.int64]) -> NDArray[np.int64]:
    _, inverse = np.unique(np.asarray(labels, dtype=object), return_inverse=True)
    return inverse.astype(np.int64)


def arm_metrics(y: NDArray[np.float64], pred: NDArray[np.float64]) -> dict[str, Any]:
    """MSE, mean error, level-free and in-slice calibrated (diagnostic) MSE."""
    err = pred - y
    bias = float(err.mean()) if len(y) else None
    mse = float(np.mean(err**2)) if len(y) else None
    level_free = None if mse is None else float(mse - bias**2)  # type: ignore[operator]
    calibrated: dict[str, Any] = {"mse": None, "intercept": None, "slope": None}
    if len(y) > 1 and float(np.var(pred)) > 0:
        slope, intercept = np.polyfit(pred, y, 1)
        calibrated = {
            "mse": float(np.mean((intercept + slope * pred - y) ** 2)),
            "intercept": float(intercept),
            "slope": float(slope),
        }
    return {
        "mse": mse,
        "mean_error_pred_minus_actual": bias,
        "level_free_mse": level_free,
        "calibrated_mse_in_slice_diagnostic": calibrated,
        "n": int(len(y)),
    }


def paired_contrast(
    y: NDArray[np.float64],
    candidate: NDArray[np.float64],
    control: NDArray[np.float64],
    week_codes: NDArray[np.int64],
    *,
    game_codes: NDArray[np.int64] | None = None,
    draws: int = BOOTSTRAP_DRAWS,
    seed: int = BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """Paired deltas (MSE, mean error, level-free, in-slice calibrated).

    Week intervals are primary; whole-game intervals are the sensitivity.
    Calibrated fields are named/diagnostic in-slice only: OLS is refit on
    each resample's scored rows, the scale is slope-sensitive, and ordering
    versus raw MSE can reverse -- they never decide adoption.
    """
    if len(y) == 0:
        return {"delta_mse": None, "week_ci95": None, "n": 0}
    week = _paired_bootstrap(y, candidate, control, week_codes, draws, seed)
    out: dict[str, Any] = {
        "delta_mse": week["mse"][0],
        "week_ci95": week["mse"][1],
        "delta_mean_error": week["mean_error"][0],
        "delta_mean_error_week_ci95": week["mean_error"][1],
        "delta_level_free_mse": week["level_free_mse"][0],
        "delta_level_free_week_ci95": week["level_free_mse"][1],
        "delta_calibrated_mse_in_slice_diagnostic": week["calibrated_mse"][0],
        "delta_calibrated_week_ci95_in_slice_diagnostic": week["calibrated_mse"][1],
        "n": int(len(y)),
        "weeks": int(np.unique(week_codes).size),
    }
    if game_codes is not None:
        game = _paired_bootstrap(y, candidate, control, game_codes, draws, seed)
        out["whole_game_ci95"] = game["mse"][1]
        out["delta_mean_error_whole_game_ci95"] = game["mean_error"][1]
        out["delta_level_free_whole_game_ci95"] = game["level_free_mse"][1]
        out["delta_calibrated_whole_game_ci95_in_slice_diagnostic"] = game["calibrated_mse"][1]
        out["games"] = int(np.unique(game_codes).size)
    return out


def summarize_slice(
    y: NDArray[np.float64],
    preds: Mapping[str, NDArray[np.float64]],
    weeks: Sequence[Any] | NDArray[np.int64],
    games: Sequence[Any] | NDArray[np.int64],
    *,
    draws: int = BOOTSTRAP_DRAWS,
    seed: int = BOOTSTRAP_SEED,
    whole_game: bool = False,
) -> dict[str, Any]:
    """Per-arm metrics and all paired contrasts for one scored slice."""
    if len(y) == 0:
        return {"n": 0, "arms": {}, "contrasts": {}}
    week_codes = _codes(weeks)
    game_codes = _codes(games) if whole_game else None
    arms: dict[str, Any] = {}
    for name in ARM_ORDER:
        entry = arm_metrics(y, preds[name])
        entry["relative_mse_vs_raw"] = (
            entry["mse"] / arms["raw"]["mse"] - 1.0
            if name != "raw" and entry["mse"] is not None and arms["raw"]["mse"]
            else None
        )
        arms[name] = entry
    contrasts: dict[str, Any] = {}
    for candidate, control in CONTRASTS:
        contrasts[f"{candidate}_minus_{control}"] = paired_contrast(
            y,
            preds[candidate],
            preds[control],
            week_codes,
            game_codes=game_codes,
            draws=draws,
            seed=seed,
        )
    return {"n": int(len(y)), "arms": arms, "contrasts": contrasts}


def _supported(
    slices: Mapping[str, Any], candidate: str, control: str
) -> tuple[bool, dict[str, Any]]:
    """Dev-only support test on regular-season full-pool slices.

    Gold/Silver values are carried in the detail for description only and
    never enter the boolean: those cohorts were already inspected, so letting
    them decide would be post-hoc. The in-slice calibrated MSE is likewise
    never used here.
    """
    key = f"{candidate}_minus_{control}"
    detail: dict[str, Any] = {"contrast": key, "basis": "dev_pooled_regular_only"}
    try:
        dev = slices["dev_pooled"]
        dev_c = dev["contrasts"][key]
        dev_arm = dev["arms"].get(candidate, {})
        dev_ctrl = dev["arms"].get(control, {})
        level_free_delta = (
            dev_arm.get("level_free_mse") - dev_ctrl.get("level_free_mse")
            if dev_arm.get("level_free_mse") is not None
            and dev_ctrl.get("level_free_mse") is not None
            else None
        )
    except (KeyError, TypeError):
        return False, {**detail, "reason": "missing dev_pooled slice"}
    # Descriptive only (inspected cohorts): reported, never deciding.
    for name in ("gold_pooled", "silver_2025_26"):
        try:
            detail[f"{name}_delta_mse_descriptive"] = slices[name]["contrasts"][key].get(
                "delta_mse"
            )
        except (KeyError, TypeError):
            detail[f"{name}_delta_mse_descriptive"] = None
    detail.update(
        {
            "dev_pooled_delta_mse": dev_c.get("delta_mse"),
            "dev_week_ci95": dev_c.get("week_ci95"),
            "dev_level_free_delta": level_free_delta,
        }
    )
    week_hi = (dev_c.get("week_ci95") or [None, None])[1]
    ok = (
        dev_c.get("delta_mse") is not None
        and dev_c["delta_mse"] < 0
        and week_hi is not None
        and week_hi < 0
        and level_free_delta is not None
        and level_free_delta < 0
    )
    return bool(ok), detail


def choose_for_548(slices: Mapping[str, Any]) -> dict[str, Any]:
    """Map regular-season slice evidence to the #548 target choice."""
    ft3p_ok, ft3p = _supported(slices, "ft3p", "raw")
    w25_ok, w25 = _supported(slices, "ft3p_2p25", "ft3p")
    w50_ok, w50 = _supported(slices, "ft3p_2p50", "ft3p_2p25")
    if not ft3p_ok:
        choice, note = "raw", "FT/3P expectation not supported; retain raw targets."
    elif w25_ok and w50_ok:
        choice = "ft3p_2p50"
        note = "Both 2P steps supported; choose the 50% incremental weight."
    elif w25_ok:
        choice, note = "ft3p_2p25", "FT/3P and the 25% 2P step supported; choose w2=0.25."
    else:
        choice, note = "ft3p", "FT/3P supported but the 2P step is not; choose w2=0."
    stable_diag: dict[str, Any] = {}
    try:
        dev_contrasts = slices["dev_pooled"]["contrasts"]
        for key in ("ft3p_stableest_minus_ft3p", "ft3p_stableest_minus_raw"):
            if key in dev_contrasts:
                stable_diag[key] = dev_contrasts[key]
    except (KeyError, TypeError):
        stable_diag = {}
    return {
        "choice_for_548": choice,
        "note": note + " Basis: dev pooled regular season only; Gold/Silver descriptive.",
        "basis": "dev_pooled_regular_only",
        "support": {"ft3p_vs_raw": ft3p, "ft3p_2p25_vs_ft3p": w25, "ft3p_2p50_vs_ft3p_2p25": w50},
        "supported_flags": {
            "ft3p_vs_raw": ft3p_ok,
            "ft3p_2p25_vs_ft3p": w25_ok,
            "ft3p_2p50_vs_ft3p_2p25": w50_ok,
        },
        "stable_estimation_diagnostic_dev_pooled": stable_diag,
    }


DECISION_RULE_TEXT = (
    "Dev-only rule (revised at lead review; not pre-registered -- Gold/Silver "
    "were already inspected and are descriptive only). Supported = dev pooled "
    "regular delta<0 with week-CI upper<0 and dev level-free delta<0. Choice: "
    "ft3p fails -> raw; ft3p passes but 2P25 fails -> ft3p (w2=0); 2P25 passes "
    "-> ft3p_2p25 unless 2P50-vs-2P25 also passes -> ft3p_2p50. In-slice "
    "calibrated MSE is diagnostic-only and never decides."
)


# --- real-data loader (pinned split ledgers + canonical pilot pins) ----------


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _verify_file(path: Path, expected: str, *, what: str) -> str:
    actual = _sha256_file(path)
    if actual != expected:
        raise ValueError(f"{what} SHA-256 {actual} differs from pin {expected}: {path}")
    return actual


def _quote(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


@dataclass
class SeasonData:
    label: str
    year: int
    manifest_sha256: str
    pilot_manifest_sha256: str
    row_manifest_sha256: str
    audit: dict[str, Any] = field(default_factory=dict)
    # Possession arrays (target seasons only; empty for the prior-only season)
    n_possessions: int = 0
    seg_possession: Any = None
    seg_share: Any = None
    seg_offense: Any = None
    seg_defense: Any = None
    # Admitted attempts (for prior pools / hats), as AttemptInput list
    admitted: list[AttemptInput] = field(default_factory=list)


SPLIT_TABLES = ("possession_segment", "attempt_ledger", "score_ledger", "stint_ledger")


def _load_season(
    data_root: Path,
    split_root: Path,
    source: Any,
    *,
    store_possessions: bool,
    ft_evidence: Mapping[tuple[str, str], tuple[str, int | None, int | None]] | None,
) -> SeasonData:
    import duckdb

    from bil.data.stint_split import canonical_views

    split_dir = split_root / source.label
    manifest_path = split_dir / "manifest.json"
    if not manifest_path.is_file():
        raise ValueError(f"{source.label}: split manifest missing at {manifest_path}")
    manifest_sha = _sha256_file(manifest_path)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("pilot_manifest_sha256") != source.pilot_manifest_sha256:
        raise ValueError(f"{source.label}: split pilot lineage differs from season_sources()")
    if manifest.get("row_manifest_sha256") != source.row_manifest_sha256:
        raise ValueError(f"{source.label}: split row lineage differs from season_sources()")
    outputs = manifest.get("output_sha256")
    if not isinstance(outputs, dict) or not set(SPLIT_TABLES).issubset(outputs):
        raise ValueError(f"{source.label}: split manifest missing required output hashes")
    for name, digest in sorted(outputs.items()):
        _verify_file(split_dir / f"{name}.parquet", str(digest), what=f"{source.label} {name}")

    result = SeasonData(
        label=source.label,
        year=int(source.year),
        manifest_sha256=manifest_sha,
        pilot_manifest_sha256=str(source.pilot_manifest_sha256),
        row_manifest_sha256=str(source.row_manifest_sha256),
    )
    audit: dict[str, Any] = {}
    con = duckdb.connect()
    con.execute("SET threads = 2")
    con.execute("SET memory_limit = '512MB'")
    try:
        canonical_views(con, data_root, source)  # verifies pilot+row pins/hashes
        for name in SPLIT_TABLES:
            con.execute(
                f"CREATE VIEW split_{name} AS SELECT * FROM "
                f"read_parquet({_quote(str(split_dir / f'{name}.parquet'))})"
            )
        seg_rows = con.execute(
            """
            SELECT ps.game_id, ps.stream_revision, ps.possession_seq, ps.game_date,
                   ps.observed_date, ps.season_type, ps.offense_team_id,
                   ps.defense_team_id, ps.stint_seq, ps.exposure_ms,
                   ps.possession_weight, ps.control_points,
                   sl.home_players, sl.away_players, g.home_team_id,
                   (mr.game_id IS NOT NULL) AS stable
            FROM split_possession_segment ps
            JOIN split_stint_ledger sl
              ON (ps.game_id, ps.stream_revision, ps.stint_seq)
               = (sl.game_id, sl.stream_revision, sl.stint_seq)
            JOIN game_stream gs
              ON (ps.game_id, ps.stream_revision) = (gs.game_id, gs.revision)
            JOIN game g
              ON (gs.game_id, gs.official_game_revision) = (g.game_id, g.revision)
            LEFT JOIN model_row mr
              ON (ps.game_id, ps.stream_revision, ps.possession_seq)
               = (mr.game_id, mr.stream_revision, mr.possession_seq)
            ORDER BY ps.game_date, ps.game_id, ps.possession_seq, ps.stint_seq
            """
        ).fetchall()
    finally:
        con.close()

    # Aggregate segments to possessions in first-seen (date, game, seq) order.
    poss_index_of: dict[tuple[str, int, int], int] = {}
    poss_meta: list[dict[str, Any]] = []
    seg_poss: list[int] = []
    seg_share: list[float] = []
    seg_off: list[list[int]] = []
    seg_def: list[list[int]] = []
    seg_exposure: list[int] = []
    audit_by_class: dict[str, Counter[str]] = defaultdict(Counter)
    for r in seg_rows:
        (
            game_id,
            stream_revision,
            possession_seq,
            game_date,
            observed_date,
            season_type,
            offense_team,
            defense_team,
            stint_seq,
            exposure_ms,
            weight,
            control_points,
            home_players,
            away_players,
            home_team,
            stable,
        ) = r
        key = (str(game_id), int(stream_revision), int(possession_seq))
        idx = poss_index_of.get(key)
        if idx is None:
            idx = len(poss_meta)
            poss_index_of[key] = idx
            poss_meta.append(
                {
                    "game_id": str(game_id),
                    "stream_revision": int(stream_revision),
                    "possession_seq": int(possession_seq),
                    "game_date": game_date,
                    "observed_date": observed_date,
                    "known_day": known_day(game_date, observed_date),
                    "season_type": str(season_type),
                    "offense_team": str(offense_team),
                    "defense_team": str(defense_team),
                    "stable": bool(stable),
                    "control_points": 0,
                }
            )
        meta = poss_meta[idx]
        if meta["offense_team"] != str(offense_team) or meta["known_day"] != known_day(
            game_date, observed_date
        ):
            raise ValueError(f"{source.label}: inconsistent possession metadata for {key}")
        meta["control_points"] += int(control_points)
        offense_players = home_players if str(offense_team) == str(home_team) else away_players
        defense_players = away_players if str(offense_team) == str(home_team) else home_players
        if len(offense_players or []) != 5 or len(defense_players or []) != 5:
            raise ValueError(f"{source.label}: segment without five players on a side")
        seg_poss.append(idx)
        seg_share.append(float(weight))
        seg_off.append([int(p) for p in offense_players])
        seg_def.append([int(p) for p in defense_players])
        seg_exposure.append(int(exposure_ms))

    n_poss = len(poss_meta)
    seg_poss_arr = np.asarray(seg_poss, dtype=np.int64)
    seg_share_arr = np.asarray(seg_share, dtype=np.float64)
    if n_poss:
        validate_segment_shares(seg_poss_arr, seg_share_arr, n_poss)
    exposure_arr = np.asarray(seg_exposure, dtype=np.int64)
    audit["possessions"] = n_poss
    audit["segments"] = int(len(seg_rows))
    audit["stable_possessions"] = int(sum(m["stable"] for m in poss_meta))
    audit["mixed_possessions"] = int(n_poss - sum(m["stable"] for m in poss_meta))
    audit["segments_zero_exposure_ms"] = (
        int(np.count_nonzero(exposure_arr == 0)) if len(seg_rows) else 0
    )
    audit["segments_zero_weight"] = int(np.count_nonzero(seg_share_arr == 0)) if n_poss else 0
    audit["segments_zero_exposure_positive_weight"] = (
        int(np.count_nonzero((exposure_arr == 0) & (seg_share_arr > 0))) if n_poss else 0
    )
    zero_exp_poss = int(len(np.unique(seg_poss_arr[exposure_arr == 0]))) if len(seg_rows) else 0
    audit["possessions_with_zero_exposure_segment"] = zero_exp_poss
    audit["control_points_total"] = int(sum(m["control_points"] for m in poss_meta))
    season_types = Counter(m["season_type"] for m in poss_meta)
    audit["possessions_by_season_type"] = dict(sorted(season_types.items()))
    del seg_rows

    # Fetch attempts only after segments are aggregated (bounded memory: the
    # segment rows and attempt rows are never both materialized at once).
    con = duckdb.connect()
    con.execute("SET threads = 2")
    con.execute("SET memory_limit = '512MB'")
    try:
        canonical_views(con, data_root, source)
        for name in ("attempt_ledger", "score_ledger"):
            con.execute(
                f"CREATE VIEW split_{name} AS SELECT * FROM "
                f"read_parquet({_quote(str(split_dir / f'{name}.parquet'))})"
            )
        att_rows = con.execute(
            """
            SELECT a.game_id, a.stream_revision, a.seq, a.team_id, a.shot_class,
                   a.points_delta, a.stint_seq, a.possession_seq,
                   q.possession_seq, q.credited_stint_seq, ea.player_id,
                   ev.source_event_id
            FROM split_attempt_ledger a
            LEFT JOIN split_score_ledger q
              ON (a.game_id, a.stream_revision, a.seq, a.team_id)
               = (q.game_id, q.stream_revision, q.seq, q.scoring_team_id)
             AND q.possession_reason = 'control_possession'
            LEFT JOIN event_actor ea
              ON (a.game_id, a.stream_revision, a.seq)
               = (ea.game_id, ea.stream_revision, ea.seq)
             AND ea.role = 'shooter'
            LEFT JOIN event ev
              ON (a.game_id, a.stream_revision, a.seq)
               = (ev.game_id, ev.stream_revision, ev.seq)
            ORDER BY a.game_id, a.stream_revision, a.seq
            """
        ).fetchall()
        count_row = con.execute("SELECT count(*) FROM split_attempt_ledger").fetchone()
        if count_row is None:
            raise ValueError("attempt count query returned no row")
        raw_attempts = int(count_row[0])
    finally:
        con.close()
    if len(att_rows) != raw_attempts:
        raise ValueError(f"{source.label}: attempt joins duplicated or dropped rows")

    # Resolve attempts onto the eligible (segment) pool.
    ft_ord_rows: list[tuple[str, int | None, int | None]] = []
    credited_stint_mismatch = 0
    heave_shooter_missing = 0
    heave_shooter_present = 0
    ordinary_shooter_missing = 0
    credited_possession_mismatch = 0
    for r in att_rows:
        (
            game_id,
            stream_revision,
            seq,
            team_id,
            shot_class,
            points_delta,
            phys_stint,
            phys_poss,
            credited_poss,
            credited_stint,
            shooter,
            source_event_id,
        ) = r
        cls = str(shot_class)
        bucket = audit_by_class[cls]
        bucket["recorded"] += 1
        bucket["recorded_points"] += int(points_delta)
        phys_key = (
            (str(game_id), int(stream_revision), int(phys_poss)) if phys_poss is not None else None
        )
        cred_key = (
            (str(game_id), int(stream_revision), int(credited_poss))
            if credited_poss is not None
            else None
        )
        if int(points_delta) > 0 and cred_key is not None and phys_key is not None:
            if cred_key != phys_key:
                credited_possession_mismatch += 1
            if (
                credited_stint is not None
                and phys_stint is not None
                and int(credited_stint) != int(phys_stint)
            ):
                credited_stint_mismatch += 1
        if cls == "team_heave":
            bucket["excluded_team_heave"] += 1
            # Explicit distinction (no inference): team heaves are the
            # shooter-less V3 class; shooter-credited end-of-clock heaves are
            # ordinary fg3 rows here (no distance field in the split ledgers)
            # and are never relabelled from clock alone.
            if shooter is None:
                heave_shooter_missing += 1
                bucket["shooter_missing"] += 1
            else:
                heave_shooter_present += 1
                bucket["shooter_present"] += 1
            continue
        if shooter is None and cls in SHOT_CLASSES:
            ordinary_shooter_missing += 1
        if cls in ("ft_technical", "ft_flagrant"):
            bucket[f"excluded_{cls}"] += 1
            continue
        if cls not in SHOT_CLASSES:
            raise ValueError(f"{source.label}: unknown shot_class {cls!r}")
        expected_made_points = int(SHOT_VALUE[cls])
        if int(points_delta) not in (0, expected_made_points):
            raise ValueError(
                f"{source.label}: {cls} points_delta {points_delta} contradicts its class"
            )
        resolved, reason = resolve_attempt_possession(int(points_delta), phys_key, cred_key)
        if resolved is None:
            bucket[f"excluded_{reason}"] += 1
            continue
        idx = poss_index_of.get(resolved)
        if idx is None:
            bucket["excluded_outside_admitted_pool"] += 1
            continue
        meta = poss_meta[idx]
        if meta["offense_team"] != str(team_id):
            bucket["excluded_offense_mismatch"] += 1
            continue
        bucket["admitted"] += 1
        bucket["admitted_made"] += int(points_delta > 0)
        if meta["stable"]:
            bucket["admitted_on_stable"] += 1
        else:
            bucket["admitted_on_mixed"] += 1
        if shooter is None:
            bucket["admitted_shooter_missing"] += 1
        if (
            cls == "ft"
            and str(game_id)[:3] == "002"
            and ft_evidence is not None
            and source_event_id is not None
        ):
            ev = ft_evidence.get((str(game_id), str(source_event_id)))
            if ev is not None and ev[0] == "ft":
                ft_ord_rows.append(("ft", ev[1], ev[2]))
            else:
                ft_ord_rows.append(("ft", None, None))
        # Admitted attempts are needed for prior pools in every season.
        result.admitted.append(
            AttemptInput(
                shooter_id=str(shooter) if shooter is not None else None,
                shot_class=cls,
                made=bool(int(points_delta) > 0),
                known_day=meta["known_day"],
                season_type=meta["season_type"],
                possession_index=idx,
                on_stable=bool(meta["stable"]),
                seq=int(seq),
            )
        )
    audit["made_credited_possession_differs_from_physical"] = credited_possession_mismatch
    audit["made_credited_stint_differs_from_physical"] = credited_stint_mismatch
    audit["heave_distinction"] = {
        "team_heave_shooter_missing": heave_shooter_missing,
        "team_heave_shooter_present": heave_shooter_present,
        "ordinary_attempts_shooter_missing": ordinary_shooter_missing,
        "note": (
            "team_heave is the shooter-less V3 class. Shooter-credited "
            "end-of-clock heaves carry no distance in the split ledgers and "
            "remain ordinary fg3 attempts; they are not inferred from clock."
        ),
    }
    # Points reconciliation: admitted made points credited to a possession
    # must not exceed that possession's segment control points. Excess makes
    # (a handful per affected season) are uncounted points: their adjustments
    # are quarantined in _season_targets so no negative swing is invented,
    # while the possession stays in every denominator.
    control_arr = np.asarray([m["control_points"] for m in poss_meta], dtype=np.int64)
    admitted_made_pts = np.zeros(n_poss, dtype=np.int64)
    excess_by_class: Counter[str] = Counter()
    for rec_att in result.admitted:
        if rec_att.made:
            admitted_made_pts[rec_att.possession_index] += int(SHOT_VALUE[rec_att.shot_class])
    excess_mask = admitted_made_pts > control_arr
    excess_points = int(np.maximum(admitted_made_pts - control_arr, 0).sum()) if n_poss else 0
    for rec_att in result.admitted:
        if rec_att.made and excess_mask[rec_att.possession_index]:
            excess_by_class[rec_att.shot_class] += 1
    audit["points_reconciliation"] = {
        "admitted_made_points": int(admitted_made_pts.sum()),
        "segment_control_points": int(control_arr.sum()),
        "excess_points": excess_points,
        "possessions_with_excess": int(np.count_nonzero(excess_mask)),
        "made_attempts_on_excess_possessions_by_class": dict(sorted(excess_by_class.items())),
    }
    audit["attempts_by_class"] = {
        k: dict(sorted(v.items())) for k, v in sorted(audit_by_class.items())
    }
    if ft_evidence is not None:
        audit["ft_ordinals_regular_admitted"] = audit_ft_ordinals(ft_ord_rows)
    result.audit = dict(audit)
    if store_possessions:
        result.n_possessions = n_poss
        result.seg_possession = seg_poss_arr
        result.seg_share = seg_share_arr
        result.seg_offense = np.asarray(seg_off, dtype=np.int32).reshape(-1, 5)
        result.seg_defense = np.asarray(seg_def, dtype=np.int32).reshape(-1, 5)
        # Stash per-possession metadata on the object for the orchestrator.
        result.audit["_poss_meta"] = poss_meta
    else:
        # Prior-only season: admitted attempts were indexed against its own
        # possessions; keep pools (computed by caller) and drop the rest.
        result.audit.pop("_poss_meta", None)
    return result


def _season_targets(
    season: SeasonData,
    *,
    prior_shooter_counts: Mapping[tuple[str, str], tuple[int, int]],
    prior_league_rates: Mapping[str, float | None],
    stable_prior_shooter_counts: Mapping[tuple[str, str], tuple[int, int]],
    stable_prior_league_rates: Mapping[str, float | None],
    config: LuckConfig,
) -> tuple[dict[str, Any], dict[str, NDArray[np.float64]]]:
    """Per-possession arm targets (points) and the shooter-support audit.

    The diagnostic ``ft3p_stableest`` target uses stable-only estimation
    (stable prior pools passed in; estimation mask = on-stable attempts for
    shooter updates and recentering) but predicts p_hat for every admitted
    attempt, so it adjusts exactly the same training possessions as ``ft3p``.
    """
    meta: list[dict[str, Any]] = season.audit["_poss_meta"]
    n = season.n_possessions
    hats = assign_hats(
        season.admitted,
        prior_shooter_counts=prior_shooter_counts,
        prior_league_rates=prior_league_rates,
        config=config,
    )
    hats_stable = assign_hats(
        season.admitted,
        prior_shooter_counts=stable_prior_shooter_counts,
        prior_league_rates=stable_prior_league_rates,
        config=config,
        estimation_mask=[r.on_stable for r in season.admitted],
    )
    control = np.asarray([m["control_points"] for m in meta], dtype=np.float64)
    poss_idx = np.asarray([r.possession_index for r in season.admitted], dtype=np.int64)
    cls_arr = np.asarray([r.shot_class for r in season.admitted])
    made_arr = np.asarray([float(r.made) for r in season.admitted], dtype=np.float64)
    # Points reconciliation (asserted against the loader audit) + quarantine
    # of adjustments for made points beyond control coverage. Denominators
    # (possessions/segments) are unchanged; only excess swings are zeroed.
    seq_arr = np.asarray([r.seq for r in season.admitted], dtype=np.int64)
    value_arr = np.asarray([SHOT_VALUE[r.shot_class] for r in season.admitted], dtype=np.float64)
    admitted_made_pts = np.bincount(
        poss_idx[made_arr > 0], weights=value_arr[made_arr > 0], minlength=n
    )
    excess_points = int(np.maximum(admitted_made_pts - control, 0).sum()) if n else 0
    loader_recon = season.audit.get("points_reconciliation", {})
    if int(loader_recon.get("excess_points", excess_points)) != excess_points:
        raise ValueError(
            f"{season.label}: points reconciliation mismatch between loader "
            f"audit and target build (excess {excess_points})"
        )
    keep_arr = quarantine_excess_makes(control, poss_idx, seq_arr, made_arr > 0, value_arr)
    keep_float = keep_arr.astype(np.float64)
    quarantined_by_class = {
        cls: int(np.count_nonzero(mask & ~keep_arr))
        for cls in SHOT_CLASSES
        for mask in [cls_arr == cls]
    }
    quarantined_points = float(value_arr[~keep_arr].sum()) if len(keep_arr) else 0.0
    p_hat_arr = np.asarray([h.p_hat for h in hats], dtype=np.float64)
    p_raw_arr = np.asarray([h.p_raw for h in hats], dtype=np.float64)
    this_arr = np.asarray([h.this_tries for h in hats], dtype=np.int64)
    prior_arr = np.asarray([h.prior_tries for h in hats], dtype=np.int64)
    swings: dict[str, NDArray[np.float64]] = {}
    swings0: dict[str, NDArray[np.float64]] = {}
    support: dict[str, Any] = {}
    for cls in SHOT_CLASSES:
        mask = cls_arr == cls
        swings[cls] = np.bincount(
            poss_idx[mask],
            weights=((p_hat_arr - made_arr) * keep_float)[mask],
            minlength=n,
        )
        swings0[cls] = np.bincount(
            poss_idx[mask],
            weights=((p_raw_arr - made_arr) * keep_float)[mask],
            minlength=n,
        )
        support[cls] = {
            "admitted_attempts": int(np.count_nonzero(mask)),
            "this_season_earlier_tries_zero": int(np.count_nonzero(this_arr[mask] == 0)),
            "prior_season_tries_zero": int(np.count_nonzero(prior_arr[mask] == 0)),
            "median_this_tries": float(np.median(this_arr[mask])) if mask.any() else None,
            "median_prior_tries": float(np.median(prior_arr[mask])) if mask.any() else None,
        }
    ft3p = control + swings["ft"] + 3.0 * swings["fg3"]
    stable_mask_arr = np.asarray([r.on_stable for r in season.admitted], dtype=bool)
    p_stable_arr = np.asarray([h.p_hat for h in hats_stable], dtype=np.float64)
    swings_stable: dict[str, NDArray[np.float64]] = {}
    support_stable: dict[str, Any] = {}
    this_stable_arr = np.asarray([h.this_tries for h in hats_stable], dtype=np.int64)
    prior_stable_arr = np.asarray([h.prior_tries for h in hats_stable], dtype=np.int64)
    for cls in SHOT_CLASSES:
        mask = cls_arr == cls
        swings_stable[cls] = np.bincount(
            poss_idx[mask],
            weights=((p_stable_arr - made_arr) * keep_float)[mask],
            minlength=n,
        )
        support_stable[cls] = {
            "all_admitted_attempts": int(np.count_nonzero(mask)),
            "estimation_attempts_on_stable": int(np.count_nonzero(mask & stable_mask_arr)),
            "this_season_earlier_stable_tries_zero_all": int(
                np.count_nonzero(this_stable_arr[mask] == 0)
            ),
            "prior_season_stable_tries_zero_all": int(
                np.count_nonzero(prior_stable_arr[mask] == 0)
            ),
            "median_this_stable_tries_all": (
                float(np.median(this_stable_arr[mask])) if mask.any() else None
            ),
            "median_prior_stable_tries_all": (
                float(np.median(prior_stable_arr[mask])) if mask.any() else None
            ),
        }
    targets: dict[str, NDArray[np.float64]] = {
        "raw": control.copy(),
        "ft3p": ft3p,
        "ft3p_2p25": ft3p + 0.25 * 2.0 * swings["fg2"],
        "ft3p_2p50": ft3p + 0.50 * 2.0 * swings["fg2"],
        "ft3p_stableest": control + swings_stable["ft"] + 3.0 * swings_stable["fg3"],
    }
    for arm_name, vals in targets.items():
        if len(vals) and float(np.min(vals)) < -1e-9:
            raise ValueError(
                f"{season.label}: {arm_name} target negative after quarantine "
                f"(min {float(np.min(vals))}); uncounted points must not swing"
            )
    drift: dict[str, Any] = {}
    for name, dd in (("recentered", swings), ("unrecentered", swings0)):
        drift[name] = {
            cls: round(100.0 * float(dd[cls].sum() / n), 4) if n else None for cls in SHOT_CLASSES
        }
        base_drift = dd["ft"] + 3.0 * dd["fg3"]
        drift[name]["ft3p_points_per_100"] = (
            round(100.0 * float(base_drift.sum() / n), 4) if n else None
        )
        drift[name]["fg2_points_per_100"] = (
            round(100.0 * float(dd["fg2"].sum() / n), 4) if n else None
        )
    stable_drift = {
        cls: round(100.0 * float(swings_stable[cls].sum() / n), 4) if n else None
        for cls in SHOT_CLASSES
    }
    stable_base = swings_stable["ft"] + 3.0 * swings_stable["fg3"]
    stable_drift["ft3p_points_per_100"] = (
        round(100.0 * float(stable_base.sum() / n), 4) if n else None
    )
    info = {
        "shooter_support_by_class": support,
        "mean_swing_per_100_possessions": drift,
        "stable_estimation_support_by_class": support_stable,
        "stable_estimation_mean_swing_per_100": stable_drift,
        "points_reconciliation_quarantine": {
            "excess_points_loader": int(loader_recon.get("excess_points", excess_points)),
            "excess_points_recomputed": excess_points,
            "quarantined_attempts_by_class": quarantined_by_class,
            "quarantined_made_points": quarantined_points,
            "kept_attempts": int(np.count_nonzero(keep_arr)),
            "note": (
                "Excess made points beyond segment control are quarantined "
                "(swing 0); possessions/denominators unchanged; all arm "
                "targets asserted nonnegative."
            ),
        },
    }
    return info, targets


def run_evidence(
    data_root: Path,
    split_root: Path,
    *,
    bootstrap_draws: int = BOOTSTRAP_DRAWS,
    config: LuckConfig | None = None,
) -> dict[str, Any]:
    """Full pinned replay. Returns the evidence dict (caller writes it)."""
    from bil.models.lebron.luck import season_sources
    from bil.models.m12_events import load_ft_evidence

    cfg = config or LuckConfig()
    started = time.perf_counter()
    sources = {s.year: s for s in season_sources()}
    wanted = [PRIOR_ONLY_SEASON, *TARGET_SEASONS]
    missing = [y for y in wanted if y not in sources]
    if missing:
        raise ValueError(f"season_sources() missing {missing}")
    if not split_root.is_dir():
        raise ValueError(f"split root missing: {split_root}")

    prior_shooter: dict[tuple[str, str], tuple[int, int]] = {}
    prior_league: dict[str, float | None] = {cls: None for cls in SHOT_CLASSES}
    stable_prior_shooter: dict[tuple[str, str], tuple[int, int]] = {}
    stable_prior_league: dict[str, float | None] = {cls: None for cls in SHOT_CLASSES}
    prior_max_known_day: date | None = None
    prior_label: str | None = None
    audits: dict[str, Any] = {}
    # Compact per-season possession arrays (no retained per-possession dicts,
    # which dominated peak memory in an earlier draft of this replay).
    season_parts: list[Any] = []
    known_parts: list[Any] = []
    playoff_parts: list[Any] = []
    stable_parts: list[Any] = []
    week_ord_parts: list[Any] = []
    game_code_parts: list[Any] = []
    seg_poss_parts: list[Any] = []
    seg_share_parts: list[Any] = []
    seg_off_parts: list[Any] = []
    seg_def_parts: list[Any] = []
    target_parts: dict[str, list[Any]] = {arm: [] for arm in ARM_ORDER}
    poss_offset = 0
    for year in wanted:
        source = sources[year]
        store = year in TARGET_SEASONS
        ft_evidence = None
        if store:
            pilot_dir = data_root / "processed" / source.label / source.pilot_build
            ft_evidence = load_ft_evidence(data_root, source.label, pilot_dir)
        season = _load_season(
            data_root, split_root, source, store_possessions=store, ft_evidence=ft_evidence
        )
        audits[source.label] = {
            "year": year,
            "split_manifest_sha256": season.manifest_sha256,
            "pilot_manifest_sha256_verified": season.pilot_manifest_sha256,
            "row_manifest_sha256_verified": season.row_manifest_sha256,
            **{k: v for k, v in season.audit.items() if not k.startswith("_")},
        }
        if store:
            # Enforced season boundary on loaded inputs: complete prior-season
            # pools may be used only if every prior admitted known_day is
            # strictly before this season's first possession known_day.
            meta_preview: list[dict[str, Any]] = season.audit["_poss_meta"]
            if not meta_preview:
                raise ValueError(f"{source.label}: no possessions loaded")
            target_min_known_day = min(m["known_day"] for m in meta_preview)
            audits[source.label]["prior_season_boundary"] = check_season_boundary(
                prior_max_known_day,
                target_min_known_day,
                prior_label=prior_label or "none",
                target_label=source.label,
            )
            info, targets = _season_targets(
                season,
                prior_shooter_counts=prior_shooter,
                prior_league_rates=prior_league,
                stable_prior_shooter_counts=stable_prior_shooter,
                stable_prior_league_rates=stable_prior_league,
                config=cfg,
            )
            audits[source.label]["support_and_drift"] = info
            meta = season.audit.pop("_poss_meta")
            season_parts.append(np.full(len(meta), year, dtype=np.int64))
            known_parts.append(
                np.asarray([m["known_day"].toordinal() for m in meta], dtype=np.int64)
            )
            playoff_parts.append(
                np.asarray([m["season_type"] == "playoffs" for m in meta], dtype=bool)
            )
            stable_parts.append(np.asarray([bool(m["stable"]) for m in meta], dtype=bool))
            week_ord_parts.append(
                np.asarray([monday_week(m["known_day"]).toordinal() for m in meta], dtype=np.int64)
            )
            game_code_parts.append(np.asarray([int(m["game_id"]) for m in meta], dtype=np.int64))
            seg_poss_parts.append(season.seg_possession + poss_offset)
            seg_share_parts.append(season.seg_share)
            seg_off_parts.append(season.seg_offense)
            seg_def_parts.append(season.seg_defense)
            for arm in ARM_ORDER:
                target_parts[arm].append(targets[arm])
            poss_offset += season.n_possessions
        # Complete-season admitted pools become next season's prior; the
        # boundary check at the top of the next iteration verifies on the
        # loaded known_days that none of them reaches the target season.
        prior_shooter, prior_league = prior_pools(season.admitted)
        stable_prior_shooter, stable_prior_league = prior_pools(
            [r for r in season.admitted if r.on_stable]
        )
        prior_max_known_day = max(r.known_day for r in season.admitted) if season.admitted else None
        prior_label = source.label

    seg_poss = np.concatenate(seg_poss_parts)
    seg_share = np.concatenate(seg_share_parts)
    seg_off = np.concatenate(seg_off_parts)
    seg_def = np.concatenate(seg_def_parts)
    n_poss = poss_offset
    validate_segment_shares(seg_poss, seg_share, n_poss)
    targets_pp100 = {arm: np.concatenate(parts) * 100.0 for arm, parts in target_parts.items()}
    y_raw = targets_pp100["raw"]
    season_arr = np.concatenate(season_parts)
    known_ord = np.concatenate(known_parts)
    playoff = np.concatenate(playoff_parts)
    stable = np.concatenate(stable_parts)
    week_ord = np.concatenate(week_ord_parts)
    game_code = np.concatenate(game_code_parts)
    player_ids = tuple(
        int(p) for p in np.unique(np.concatenate([seg_off.ravel(), seg_def.ravel()]))
    )

    def sub_design(mask: NDArray[np.bool_]) -> tuple[csr_matrix, NDArray[np.int64]]:
        rows_present = np.flatnonzero(mask)
        remap = np.full(n_poss, -1, dtype=np.int64)
        remap[rows_present] = np.arange(len(rows_present))
        seg_mask = mask[seg_poss]
        local_idx = remap[seg_poss[seg_mask]]
        matrix = build_fractional_design(
            local_idx,
            seg_share[seg_mask],
            seg_off[seg_mask],
            seg_def[seg_mask],
            player_ids,
            len(rows_present),
        )
        return matrix, rows_present

    predictions: dict[str, NDArray[np.float64]] = {
        arm: np.full(n_poss, np.nan) for arm in ARM_ORDER
    }
    predictions_recentered: dict[str, NDArray[np.float64]] = {
        arm: np.full(n_poss, np.nan) for arm in ARM_ORDER
    }
    group_all = 2 * stable.astype(np.int64) + playoff.astype(np.int64)
    fit_info: dict[str, Any] = {}
    for eval_year in EVAL_SEASONS:
        eval_mask = season_arr == eval_year
        if not eval_mask.any():
            continue
        cutoff_ord = int(known_ord[eval_mask].min())
        train_mask = (known_ord < cutoff_ord) & (known_ord >= cutoff_ord - cfg.temporal_days)
        train_matrix, train_rows = sub_design(train_mask)
        score_matrix, score_rows = sub_design(eval_mask)
        fold: dict[str, Any] = {
            "cutoff_known_day": date.fromordinal(cutoff_ord).isoformat(),
            "train_possessions": int(len(train_rows)),
            "train_seasons": sorted({int(s) for s in season_arr[train_rows]}),
            "scored_possessions": int(len(score_rows)),
        }
        train_groups = group_all[train_rows]
        score_groups = group_all[score_rows]
        train_actual = y_raw[train_rows]
        league_by_group = np.array(
            [
                float(train_actual[train_groups == g].mean())
                if np.any(train_groups == g)
                else float(train_actual.mean())
                for g in range(4)
            ]
        )
        for arm in ARM_ORDER:
            started_fit = time.perf_counter()
            intercept, effects = fit_effects(
                train_matrix, player_ids, targets_pp100[arm][train_rows], cfg
            )
            pred = predict_effects(intercept, effects, score_matrix)
            predictions[arm][score_rows] = pred
            train_pred = predict_effects(intercept, effects, train_matrix)
            centers = np.array(
                [
                    float(train_pred[train_groups == g].mean())
                    if np.any(train_groups == g)
                    else float(train_pred.mean())
                    for g in range(4)
                ]
            )
            predictions_recentered[arm][score_rows] = (
                pred - centers[score_groups] + league_by_group[score_groups]
            )
            fold[f"fit_seconds_{arm}"] = round(time.perf_counter() - started_fit, 3)
        fit_info[str(eval_year)] = fold

    covered = np.isfinite(predictions["raw"])
    expected = np.isin(season_arr, EVAL_SEASONS)
    if not np.array_equal(covered, expected):
        raise ValueError("prediction coverage differs from the evaluation seasons")
    for arm in ARM_ORDER:
        if not np.array_equal(np.isfinite(predictions[arm]), covered):
            raise ValueError(f"{arm} coverage differs from raw")

    def slice_block(
        mask: NDArray[np.bool_], *, whole_game: bool, preds: Mapping[str, NDArray[np.float64]]
    ) -> dict[str, Any]:
        idx = np.flatnonzero(mask)
        return summarize_slice(
            y_raw[idx],
            {arm: preds[arm][idx] for arm in ARM_ORDER},
            week_ord[idx],
            game_code[idx],
            draws=bootstrap_draws,
            whole_game=whole_game,
        )

    slices: dict[str, Any] = {}
    for name, seasons in SLICES:
        in_slice = np.isin(season_arr, seasons)
        pooled_primary = name in ("dev_pooled", "gold_pooled")
        slices[name] = {
            "regular_full": slice_block(
                in_slice & ~playoff, whole_game=pooled_primary, preds=predictions
            ),
            "regular_full_disposition_recentered": slice_block(
                in_slice & ~playoff, whole_game=pooled_primary, preds=predictions_recentered
            ),
            "regular_stable": slice_block(
                in_slice & ~playoff & stable, whole_game=False, preds=predictions
            ),
            "regular_mixed": slice_block(
                in_slice & ~playoff & ~stable, whole_game=False, preds=predictions
            ),
            "all_full": slice_block(in_slice, whole_game=False, preds=predictions),
            "playoffs_full": slice_block(in_slice & playoff, whole_game=False, preds=predictions),
        }
    regular_slices = {name: block["regular_full"] for name, block in slices.items()}
    decision = choose_for_548(regular_slices)

    summary: dict[str, Any] = {
        "version": VERSION,
        "module_sha256": _sha256_file(Path(__file__)),
        "evidence_label": EVIDENCE_LABEL,
        "evidence_note": (
            "Retrospective development replay on pinned historical artifacts; "
            "observed_date equals game_date in the pins (proxy), outcomes were "
            "previously inspected, and no prospective claim is made."
        ),
        "config": {
            "x_priors": cfg.x_priors,
            "recenter_window_days": cfg.recenter_window_days,
            "recenter_min_attempts": cfg.recenter_min_attempts,
            "p_hat_clip": list(cfg.p_hat_clip),
            "offense_ridge": cfg.offense_ridge,
            "defense_ridge": cfg.defense_ridge,
            "temporal_days_W2": cfg.temporal_days,
            "arms": list(ARM_ORDER),
            "w2_by_arm": W2_BY_ARM,
        },
        "bootstrap": {
            "draws": bootstrap_draws,
            "seed": BOOTSTRAP_SEED,
            "primary_cluster": "monday_sunday_eastern_week",
            "sensitivity_cluster": "whole_game (Gold/dev pooled regular full only)",
        },
        "decision_rule_for_548": DECISION_RULE_TEXT,
        "choice_for_548": decision,
        "data_root": str(data_root),
        "split_root": str(split_root),
        "season_audits": audits,
        "evaluation": {
            "seasons": list(EVAL_SEASONS),
            "possessions_by_season": {
                str(y): int(np.count_nonzero(season_arr == y)) for y in EVAL_SEASONS
            },
            "regular_possessions_by_season": {
                str(y): int(np.count_nonzero((season_arr == y) & ~playoff)) for y in EVAL_SEASONS
            },
            "stable_share_by_season": {
                str(y): float(stable[season_arr == y].mean()) if np.any(season_arr == y) else None
                for y in EVAL_SEASONS
            },
            "paired_coverage": float(covered[expected].mean()) if expected.any() else None,
            "folds": fit_info,
        },
        "slices": slices,
        "runtime_seconds": round(time.perf_counter() - started, 3),
    }
    try:
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        summary["peak_memory_bytes"] = int(peak if sys.platform == "darwin" else peak * 1024)
    except (ValueError, OSError):
        summary["peak_memory_bytes"] = None
    return summary


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument(
        "--split-root",
        type=Path,
        required=True,
        help="pinned stint-split directory (e.g. data/processed/stint-split-v1-reviewed)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        required=True,
        help="evidence JSON (must not exist; keep outside the repo)",
    )
    parser.add_argument("--bootstrap-draws", type=int, default=BOOTSTRAP_DRAWS)
    args = parser.parse_args(argv)
    output = args.output.resolve()
    if output.exists():
        raise FileExistsError(f"refusing to overwrite evidence output {output}")
    summary = run_evidence(
        args.data_root.resolve(),
        args.split_root.resolve(),
        bootstrap_draws=int(args.bootstrap_draws),
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8") as handle:
        json.dump(summary, handle, indent=2, sort_keys=True)
        handle.write("\n")
    print(
        json.dumps(
            {
                "version": summary["version"],
                "choice_for_548": summary["choice_for_548"]["choice_for_548"],
                "runtime_seconds": summary["runtime_seconds"],
                "output": str(output),
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
