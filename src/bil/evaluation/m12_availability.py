"""Forecast availability and joint workloads under concurrent absences (#644).

Question: do dated role, capacity and multiple absences predict player
minutes better than prior workload alone?

Discipline (frozen here, before the scored run): earlier-only development
folds 2021-22 and 2022-23 via the #637 panel semantics (imported, not
copied); every fit strictly pre-origin and before 2023-07-01 (fail-closed);
labels expand later origins only. All arms forecast at a common origin with
the inputs available to every arm on the historical development panel:
play probability, start given play, conditional minutes and unconditional
minutes, from strictly-earlier last-10 history features (#545 estimators,
imported). Verified rosters/DNPs, historical proxies and conditional
participants are kept as separate bases and never pooled: on the 2021-23
dev folds the only panel basis is ``historical_proxy_recent_team`` (a
positive-only box candidate pool), so verified-label play/start Brier has
zero witnessed support and any live claim is withheld by construction
(see ``build_verdict``). Absences are never inferred from missing logs:
without a verified pregame status weight every arm receives ``m = 1`` and
the vacancy arms (#170 proportional, #543 role) reduce to their labelled
fallbacks at this origin. Prior starts are features; confirmed starters
from a different (later) origin are rejected by the clock gate.

Arms (all paired on every eligible key, fallbacks included):

* ``pure39`` -- frozen #39 ``project_minutes`` paired arm (its own pool,
  raw last-10 minutes rescaled to 240); the strongest prespecified matched
  control when it wins on pooled MAE (#654 B1 repair).
* ``workload39`` -- pool-restricted comparator (not frozen #39): last-10
  mean regulation-normalized minutes (zeros included) rescaled to 240 on
  the common regular-only #545 pool.
* ``proportional170`` -- #170 proportional form via the frozen
  ``proportional_minutes`` (#543 module, byte-identical arithmetic).
* ``role543`` -- #543 ``role_minutes`` on the same baseline/multipliers.
* ``sampler567`` -- #567 feasible-rotation sampler mean (200 draws),
  with infeasible slots counted, never repaired; deterministic
  renormalized fallback is labelled when the sampler refuses an input.
* ``role_similarity_headroom`` -- candidate: conditional minutes shrunk
  toward the strictly-earlier expanding mean of the player's workload
  tier x prior-start-role group (frozen pseudo-count 4), unconditional
  minutes capacity-projected to 240 under a 48 cap (water-filling;
  infeasible allocations are counted and fall back, never repaired).

Primary loss: regulation-minute union MAE averaged within team-game, then
over the two teams of a game, including omitted entrants and zeros.
Intervals: 10,000 Monday-Sunday ET week resamples (seed 535, #637) plus
whole-game sensitivity; Holm correction within each of three scopes (fold
2021, fold 2022, pooled) over five candidate-vs-baseline contrasts per
scope (15 tests total). Downstream margin RMSE / win log loss use frozen
#39 EI rating snapshots (frozen same-season snapshot rule) with expanding
Monday-week checkpoint calibration; a claim additionally requires
nonworsening downstream point estimates vs the strongest control.

CLI (refuses overwrite; output must stay outside the repository)::

    python -m bil.evaluation.m12_availability --data-root "$ROOT/data" \
        --output /tmp/bil644/availability-evidence.json

Importing this module performs no filesystem access and loads no heavy
dependencies (duckdb and the #39/#484 loaders are lazy, inside the
real-data builder, mirroring #545/#637).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import resource
import sys
import time
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bil.evaluation.m12_panels import (
    BOOTSTRAP_DRAWS,
    BOOTSTRAP_SEED,
    DEV_CUTOFF,
    DEV_FOLDS,
    holm_family,
    monday_ord,
)
from bil.models.availability_calibration import (
    ARM_HISTORY,
    BASIS_HISTORICAL,
    BASIS_SCENARIO,
    BASIS_STRICT,
    CalibrationRow,
    HistoryIndex,
    TrainStats,
    build_historical_panel,
    conditional_interval_quantiles,
    estimate,
    normalize_minutes,
    train_stats,
)
from bil.models.availability_role_minutes import (
    CAP,
    DirectHistory,
    proportional_minutes,
    role_minutes,
    tier_for_minutes,
)
from bil.models.m12_rotations import (
    RotationError,
    SamplerConfig,
    deterministic_control,
    evaluate_team_game,
    group_rows_by_team_game,
    residual_sigma_from_545,
    sample_rotations,
    team_game_from_rows,
)

VERSION = "m12-availability-issue-644-v1"
EVIDENCE_LABEL = "retrospective_replay_development"
TEAM_MINUTES = 240.0
ROLE_SHRINK_K = 4.0
SAMPLER_SEED = 567
DEFAULT_SAMPLER_DRAWS = 200
MIN_VERIFIED_PLAY_ROWS = 200
MIN_COVERAGE = 0.95
MIN_WEEKS = 20
SAFETY_MAX_REL_HARM = 0.02

ARM_PURE39 = "pure39"
ARM_WORKLOAD = "workload39"
ARM_PROPORTIONAL = "proportional170"
ARM_ROLE543 = "role543"
ARM_SAMPLER567 = "sampler567_mean"
ARM_CANDIDATE = "role_similarity_headroom"
ARMS: tuple[str, ...] = (
    ARM_PURE39,
    ARM_WORKLOAD,
    ARM_PROPORTIONAL,
    ARM_ROLE543,
    ARM_SAMPLER567,
    ARM_CANDIDATE,
)
BASELINES: tuple[str, ...] = (
    ARM_PURE39,
    ARM_WORKLOAD,
    ARM_PROPORTIONAL,
    ARM_ROLE543,
    ARM_SAMPLER567,
)
VERIFIED_BASES = frozenset({BASIS_STRICT, BASIS_SCENARIO})
VERIFIED_LABELS = frozenset({"played", "dnp_cd", "inactive_injured"})

# Published #543 screen (2024-26 cohort, docs/research/m12-role-minutes-dev-screen.md)
# and #567 panel slice (2024-25, docs/research/m12-rotations-issue-567.md): STEP-0
# reproduction targets, recomputed on the dev folds in the evidence block below.
PUBLISHED_543_SCREEN = {
    "source": "docs/research/m12-role-minutes-dev-screen.md",
    "cohort": "2024-25+2025-26 reviewed ledgers",
    "all_direct_transitions": 122701,
    "candidate_active": 108875,
    "active_fraction": 0.8873,
    "candidate_mae": 0.16341,
    "proportional_mae": 0.16866,
    "delta": -0.00525,
}
PUBLISHED_567_PANEL = {
    "source": "docs/research/m12-rotations-issue-567.md",
    "slice": "40-team-game 2024-25 historical slice @5000 draws",
    "sim_mean_union_mae": 7.616,
    "renorm_control_union_mae": 7.516,
    "raw_control_union_mae": 7.803,
}


class ClockViolation(ValueError):
    """A dated input is not strictly available before the origin (fail-closed)."""


def validate_origin(origin: date, season: int) -> None:
    """Dev-fold clock gate: origin in a dev fold and strictly before 2023-07-01."""
    if season not in DEV_FOLDS:
        raise ClockViolation(f"season {season} is not a dev fold {DEV_FOLDS}")
    if origin >= DEV_CUTOFF:
        raise ClockViolation(f"origin {origin} is on/after the dev cutoff {DEV_CUTOFF}")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _peak_mb() -> float | None:
    try:
        return float(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss) / 2**20
    except (ValueError, OSError):
        return None


# --- clocks: transactions / alias approvals / fit-through ---------------------------


@dataclass(frozen=True)
class TransactionClock:
    """Dated membership/alias evidence for one player (prior starts may be
    features; a transaction or alias approval dated after the origin may not
    enter the forecast for that origin)."""

    player_id: int
    effective_at: datetime
    available_at: datetime
    alias_approved_at: datetime | None = None
    to_team: str | None = None


def check_transaction_clocks(clocks: Sequence[TransactionClock], origin: datetime) -> None:
    """Raise ClockViolation if any transaction/alias clock is after origin."""
    if origin.utcoffset() is None:
        raise ClockViolation("origin clock must include a timezone")
    for clock in clocks:
        for name, value in (
            ("effective_at", clock.effective_at),
            ("available_at", clock.available_at),
            ("alias_approved_at", clock.alias_approved_at),
        ):
            if value is None:
                continue
            if value.utcoffset() is None:
                raise ClockViolation(f"player {clock.player_id}: {name} lacks a timezone")
            if value > origin:
                raise ClockViolation(
                    f"player {clock.player_id}: {name} {value.isoformat()} is after "
                    f"origin {origin.isoformat()}; transaction/alias clocks are preserved"
                )


def check_fit_through(fit_through: date, origin: date) -> None:
    """Tier/group means and any other fit must be strictly pre-origin."""
    if fit_through >= origin:
        raise ClockViolation(
            f"fit_through {fit_through} is not strictly before origin {origin}; "
            "time-shifted/placebo fits cannot enter this origin"
        )


# --- capacity / feasibility ----------------------------------------------------------


@dataclass(frozen=True)
class CapacityResult:
    values: Mapping[int, float]
    feasible: bool
    label: str


def capacity_project(
    values: Mapping[int, float], *, total: float = TEAM_MINUTES, cap: float = CAP
) -> CapacityResult:
    """Water-filled capped-proportional projection to ``total`` under ``cap``.

    Zero entries stay zero. If the positive entries cannot reach ``total``
    under the cap the allocation is infeasible: it is returned unchanged
    with ``feasible=False`` and counted by the caller -- never repaired.
    """
    items = sorted(values.items())
    for pid, value in items:
        if not math.isfinite(value) or value < 0:
            raise ValueError(f"player {pid}: minutes must be finite and nonnegative")
    positive = [(pid, float(v)) for pid, v in items if v > 0]
    # Feasibility is about reachable total under the cap: sum of caps over
    # positive entries (zero entries stay zero and contribute no cap).
    if not positive or cap * len(positive) < total - 1e-9:
        return CapacityResult(dict(values), False, "infeasible_capacity")
    # Bisection on the scale factor: sum(min(cap, lam*v)) == total.
    lo, hi = 0.0, 1.0
    while math.fsum(min(cap, hi * v) for _, v in positive) < total:
        hi *= 2.0
        if hi > 1e12:  # pragma: no cover - guarded by the feasibility check above
            return CapacityResult(dict(values), False, "infeasible_capacity")
    for _ in range(200):
        mid = 0.5 * (lo + hi)
        if math.fsum(min(cap, mid * v) for _, v in positive) < total:
            lo = mid
        else:
            hi = mid
    projected = {pid: 0.0 for pid, _ in items}
    for pid, value in positive:
        projected[pid] = min(cap, hi * value)
    # Absorb residual float error on the largest uncapped entry.
    residual = total - math.fsum(projected.values())
    if abs(residual) > 1e-9:
        uncapped = max(
            (pid for pid, _ in positive if projected[pid] < cap - 1e-12),
            key=lambda pid: projected[pid],
            default=None,
        )
        if uncapped is None:
            return CapacityResult(dict(values), False, "infeasible_capacity")
        projected[uncapped] += residual
    return CapacityResult(projected, True, "capacity_projected")


def feasibility_counts(
    preds_by_team_game: Sequence[Mapping[int, float]],
) -> dict[str, int]:
    """Five-distinct / 240 / 48 accounting for point forecasts (never repaired)."""
    counts = {"team_games": 0, "lt5_positive": 0, "sum_ne_240": 0, "over_cap48": 0}
    for preds in preds_by_team_game:
        counts["team_games"] += 1
        if sum(1 for v in preds.values() if v > 0) < 5:
            counts["lt5_positive"] += 1
        if abs(math.fsum(preds.values()) - TEAM_MINUTES) > 1e-6:
            counts["sum_ne_240"] += 1
        if any(v > CAP + 1e-9 for v in preds.values()):
            counts["over_cap48"] += 1
    return counts


# --- common-origin arms ---------------------------------------------------------------


def workload_raw(row: CalibrationRow) -> float:
    """Last-10 mean regulation minutes (zeros included via G), pre-rescale."""
    games = row.features.team_games_considered
    if games <= 0:
        return 0.0
    return math.fsum(row.features.active_minutes_norm) / games


def project_pure39(index: Any, season: int, team: str, day: date) -> dict[int, float]:
    """Frozen #39 projection for one team-game (paired ``pure39`` arm).

    Delegates to ``team_outcomes.project_minutes`` unchanged: last-10
    earlier games (bisect_left on the game date, so inputs are strictly
    pre-origin and available to every arm at the common origin), traded-
    away players dropped by last-team, rescaled to 240. ``index`` is a
    ``BoxIndex`` built from the checked logs by the caller (lazy import
    keeps this module's import filesystem/duckdb-free)."""
    from bil.models.team_outcomes import project_minutes

    return dict(project_minutes(index, season, team, day).minutes)


def workload_minutes(rows: Sequence[CalibrationRow]) -> dict[int, float]:
    """Pool-restricted workload comparator on the common #545 pool:
    last-10 regulation-normalized mean rescaled to 240. This is *not* the
    frozen #39 arm (see ``project_pure39``); it remains in the family as
    the common-pool comparator."""
    roster = tuple(sorted({r.player_id for r in rows}))
    raw = {r.player_id: workload_raw(r) for r in rows}
    if math.fsum(raw.values()) <= 0:
        raise ValueError("workload baseline has no positive history on this pool")
    return proportional_minutes(raw, {}, roster)


def role_group(row: CalibrationRow, baseline_minutes: float) -> tuple[str | None, str]:
    """(workload tier, prior-start role) for role-similarity conditioning."""
    tier = tier_for_minutes(baseline_minutes)
    covered = row.features.pos_apps_covered
    if covered > 0:
        role = "starter" if row.features.starts_covered / covered >= 0.5 else "bench"
    else:
        role = "unknown"
    return tier, role


def group_key(tier: str | None, role: str) -> str:
    return f"{tier}:{role}" if tier is not None else f"none:{role}"


def tier_means_before(
    rows: Sequence[CalibrationRow],
    baseline_by_row: Mapping[tuple[str, str, int], float],
    origin: date,
) -> dict[str, float]:
    """Expanding conditional-minutes means from rows dated strictly before
    ``origin`` only (placebo/time-shifted future rows cannot enter)."""
    sums: dict[str, float] = defaultdict(float)
    counts: dict[str, int] = defaultdict(int)
    for row in rows:
        if row.game_date >= origin:
            continue
        if row.y_play != 1 or row.y_minutes_norm is None:
            continue
        base = baseline_by_row.get((row.game_id, row.team_id, row.player_id))
        if base is None:
            continue
        tier, role = role_group(row, base)
        key = group_key(tier, role)
        sums[key] += float(row.y_minutes_norm)
        counts[key] += 1
    return {key: sums[key] / counts[key] for key in sums if counts[key] > 0}


@dataclass(frozen=True)
class PlayerForecast:
    player_id: int
    p_play: float
    p_start_given_play: float
    p_start: float
    cond_minutes: float
    unconditional: float


@dataclass(frozen=True)
class TeamGameArms:
    game_id: str
    team_id: str
    season: int
    day: date
    basis: str
    predictions: Mapping[str, Mapping[int, float]]
    labels: Mapping[str, str]
    players: tuple[PlayerForecast, ...]
    sampler_infeasible_slots: int = 0
    sampler_requested: int = 0


def role_similarity_forecast(
    rows: Sequence[CalibrationRow],
    *,
    origin: date,
    season: int,
    train: TrainStats,
    tier_means: Mapping[str, float],
    tier_fit_through: date,
    baseline: Mapping[int, float] | None = None,
    multipliers: Mapping[int, float] | None = None,
    clocks: Sequence[TransactionClock] = (),
    origin_dt: datetime | None = None,
) -> TeamGameArms:
    """Candidate arm for one team-game at a common origin.

    Conditional minutes are shrunk (frozen ``ROLE_SHRINK_K``) toward the
    strictly-earlier expanding mean of the player's workload-tier x
    prior-start-role group; unconditional minutes are the candidate
    ``P(play) * cond_adj`` with verified multipliers applied once, then
    capacity-projected (240, cap 48). An infeasible projection falls back
    to the proportional allocation with label ``infeasible_cap`` and is
    counted by the caller. ``multipliers`` default to 1.0 (no verified
    status at this origin) -- absences are never inferred here.
    """
    validate_origin(origin, season)
    check_fit_through(tier_fit_through, origin)
    if clocks and origin_dt is None:
        raise ClockViolation("transaction clocks require an origin datetime")
    if origin_dt is not None:
        check_transaction_clocks(clocks, origin_dt)
    if not rows:
        raise ValueError("role-similarity forecast needs at least one row")
    keys = {(r.game_id, r.team_id) for r in rows}
    if len(keys) != 1:
        raise ValueError(f"rows span multiple team-games: {sorted(keys)}")
    first = rows[0]
    base = dict(baseline) if baseline is not None else workload_minutes(rows)
    mult = {pid: float((multipliers or {}).get(pid, 1.0)) for pid in base}
    for pid, value in mult.items():
        if not math.isfinite(value) or not 0.0 <= value <= 1.0:
            raise ValueError(f"player {pid}: multiplier must lie in [0, 1]")
    players: list[PlayerForecast] = []
    adjusted: dict[int, float] = {}
    for row in sorted(rows, key=lambda r: r.player_id):
        est = estimate(row, ARM_HISTORY, train)
        if est.p_start_given_play is None:  # pragma: no cover - history always supplies it
            raise ValueError("history arm provides no P(start|play)")
        tier, role = role_group(row, base.get(row.player_id, 0.0))
        key = group_key(tier, role)
        apps = row.features.apps
        if apps > 0 and key in tier_means:
            raw_mean = math.fsum(row.features.active_minutes_norm) / apps
            cond_adj = (apps * raw_mean + ROLE_SHRINK_K * tier_means[key]) / (apps + ROLE_SHRINK_K)
        else:
            cond_adj = est.cond_minutes
        unconditional = est.p_play * cond_adj
        players.append(
            PlayerForecast(
                player_id=row.player_id,
                p_play=est.p_play,
                p_start_given_play=est.p_start_given_play,
                p_start=est.p_play * est.p_start_given_play,
                cond_minutes=cond_adj,
                unconditional=unconditional,
            )
        )
        adjusted[row.player_id] = unconditional * mult[row.player_id]
    projected = capacity_project(adjusted)
    if projected.feasible:
        candidate = dict(projected.values)
        cand_label = projected.label
    else:
        candidate = proportional_minutes(base, mult, tuple(sorted(base)))
        cand_label = "infeasible_cap"
    roster = tuple(sorted(base))
    proportional = proportional_minutes(base, mult, roster)
    role_result = role_minutes(base, mult, roster, DirectHistory())
    preds: dict[str, Mapping[int, float]] = {
        ARM_WORKLOAD: dict(base),
        ARM_PROPORTIONAL: proportional,
        ARM_ROLE543: dict(role_result.emitted),
        ARM_CANDIDATE: candidate,
    }
    labels = {
        ARM_WORKLOAD: "last10_mean_rescaled_240",
        ARM_PROPORTIONAL: "proportional_m_applied_once",
        ARM_ROLE543: role_result.label,
        ARM_CANDIDATE: cand_label,
    }
    return TeamGameArms(
        game_id=first.game_id,
        team_id=first.team_id,
        season=season,
        day=origin,
        basis=first.basis,
        predictions=preds,
        labels=labels,
        players=tuple(players),
    )


# --- scoring --------------------------------------------------------------------------


def union_mae(pred: Mapping[int, float], actual: Mapping[int, float]) -> float:
    """Mean absolute error over the common positive union (zeros count)."""
    union = {p for p, v in pred.items() if v > 0} | {p for p, v in actual.items() if v > 0}
    if not union:
        raise ValueError("empty union: no predicted or actual participants")
    return math.fsum(abs(pred.get(p, 0.0) - actual.get(p, 0.0)) for p in union) / len(union)


@dataclass(frozen=True)
class ScoredTeamGame:
    game_id: str
    season: int
    day: date
    team_id: str
    actual: Mapping[int, float]
    predictions: Mapping[str, Mapping[int, float]]


def _game_maes(
    team_games: Sequence[ScoredTeamGame],
) -> dict[str, dict[str, float]]:
    """game_id -> arm -> game MAE (mean of the two team MAEs)."""
    by_game: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    for tg in team_games:
        for arm, pred in tg.predictions.items():
            by_game[tg.game_id][arm].append(union_mae(pred, tg.actual))
    return {
        gid: {arm: math.fsum(vals) / len(vals) for arm, vals in arms.items()}
        for gid, arms in by_game.items()
    }


def _paired_delta_bootstrap(
    deltas: NDArray[np.float64],
    clusters: NDArray[np.int64],
    *,
    draws: int,
    seed: int,
    cluster: str,
) -> dict[str, Any] | None:
    uniq, inverse = np.unique(clusters, return_inverse=True)
    k = int(uniq.size)
    if deltas.size < 2 or k < 2 or draws <= 0:
        return None
    sums = np.bincount(inverse, weights=deltas, minlength=k)
    counts = np.bincount(inverse, minlength=k).astype(np.float64)
    rng = np.random.default_rng(int(seed))
    samples: list[NDArray[np.float64]] = []
    done = 0
    while done < int(draws):
        take = min(1000, int(draws) - done)
        idx = rng.integers(0, k, size=(take, k))
        samples.append(sums[idx].sum(axis=1) / counts[idx].sum(axis=1))
        done += take
    boot = np.concatenate(samples) if samples else np.empty(0)
    lo, hi = (float(v) for v in np.percentile(boot, [2.5, 97.5]))
    p_raw = float(min(1.0, 2.0 * min(float(np.mean(boot <= 0.0)), float(np.mean(boot >= 0.0)))))
    # 10,000-draw floor: a raw p of 0 is reported as p < 2e-4, never p = 0.0.
    p_floor = 2.0 / float(draws)
    return {
        "delta_mae": float(np.mean(deltas)),
        "ci95": [lo, hi],
        "p_two_sided": max(p_raw, p_floor),
        "p_floored": bool(p_raw < p_floor),
        "p_note": "p<2e-4 at 10,000 draws (2/draws floor) when floored; never report p=0.0",
        "n_games": int(deltas.size),
        "n_clusters": k,
        "draws": int(draws),
        "seed": int(seed),
        "cluster": cluster,
    }


def score_arms(
    team_games: Sequence[ScoredTeamGame],
    game_meta: Mapping[str, tuple[int, date]],
    *,
    draws: int = BOOTSTRAP_DRAWS,
    seed: int = BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """Per-fold + pooled union MAE with paired week/game bootstrap and Holm.

    Declared Holm family, exactly as coded: three scopes (fold 2021, fold
    2022, pooled), each corrected within its own scope over the five
    candidate-vs-baseline contrasts in ``BASELINES`` (pure39, workload39,
    proportional170, role543, sampler567_mean) — 15 tests total across
    scopes, family size 5 per scope. Negative delta favours the candidate.
    """
    game_mae = _game_maes(team_games)

    def block(gids: Sequence[str]) -> dict[str, Any]:
        arms_out: dict[str, Any] = {}
        for arm in ARMS:
            vals = [game_mae[g][arm] for g in gids if arm in game_mae.get(g, {})]
            arms_out[arm] = {
                "n_games": len(vals),
                "mae": float(np.mean(vals)) if vals else None,
            }
        contrasts: dict[str, Any] = {}
        for base in BASELINES:
            rows_g = [
                g for g in gids if ARM_CANDIDATE in game_mae.get(g, {}) and base in game_mae[g]
            ]
            if len(rows_g) < 2:
                contrasts[f"{ARM_CANDIDATE}_minus_{base}"] = {
                    "n_paired": len(rows_g),
                    "week": None,
                    "game": None,
                }
                continue
            deltas = np.array(
                [game_mae[g][ARM_CANDIDATE] - game_mae[g][base] for g in rows_g],
                dtype=np.float64,
            )
            weeks = np.array([monday_ord(game_meta[g][1]) for g in rows_g], dtype=np.int64)
            contrasts[f"{ARM_CANDIDATE}_minus_{base}"] = {
                "n_paired": len(rows_g),
                "week": _paired_delta_bootstrap(
                    deltas, weeks, draws=draws, seed=seed, cluster="week"
                ),
                "game": _paired_delta_bootstrap(
                    deltas,
                    np.arange(len(rows_g), dtype=np.int64),
                    draws=draws,
                    seed=seed,
                    cluster="game",
                ),
            }
        pvals = {
            name: (con["week"]["p_two_sided"] if con.get("week") else None)
            for name, con in contrasts.items()
        }
        return {
            "arms": arms_out,
            "contrasts": contrasts,
            "holm_week": holm_family(pvals),
            "holm_family_size": len(contrasts),
            "n_weeks": len({monday_ord(game_meta[g][1]) for g in gids if g in game_meta}),
        }

    folds: dict[str, Any] = {}
    for fold in sorted({s for s, _d in game_meta.values()}):
        gids = [g for g, (s, _d) in game_meta.items() if s == fold and g in game_mae]
        folds[str(fold)] = block(gids)
    pooled_gids = [g for g in game_meta if g in game_mae]
    return {
        "folds": folds,
        "pooled": block(pooled_gids),
        "holm_scope": {
            "families": ["fold_2021", "fold_2022", "pooled"],
            "family_size_per_scope": len(BASELINES),
            "n_tests_total_across_scopes": 3 * len(BASELINES),
            "contrasts_per_family": [f"{ARM_CANDIDATE}_minus_{b}" for b in BASELINES],
            "note": "Holm applied within each scope over its five contrasts; "
            "role543 and proportional170 collapse to the workload fallback "
            "at this origin (no verified multipliers); contrasts are still declared; "
            "workload39 is the common-pool comparator, pure39 the frozen #39 control",
        },
        "primary": "regulation-minute union MAE, team-game mean then game mean, "
        "omitted entrants and zeros included",
    }


def common_union_gap(team_games: Sequence[ScoredTeamGame]) -> dict[str, Any]:
    """Decompose the workload39-vs-pure39 gap on a common union denominator.

    Own-union MAEs use each arm's own predicted-positive union with the
    actuals; common-union MAEs score both arms on the union(workload39,
    pure39, actual) per team-game. The common-union gap isolates the
    estimator/pool-prediction effect on an identical denominator; the
    residual own-minus-common difference is the pool/denominator effect.
    """
    by_fold: dict[str, dict[str, list[float]]] = {
        str(fold): defaultdict(list) for fold in DEV_FOLDS
    }
    by_fold["pooled"] = defaultdict(list)
    pool_sizes: dict[str, dict[str, list[float]]] = {
        str(fold): {ARM_WORKLOAD: [], ARM_PURE39: []} for fold in DEV_FOLDS
    }
    pool_sizes["pooled"] = {ARM_WORKLOAD: [], ARM_PURE39: []}
    for tg in team_games:
        if ARM_WORKLOAD not in tg.predictions or ARM_PURE39 not in tg.predictions:
            continue
        wl = tg.predictions[ARM_WORKLOAD]
        p39 = tg.predictions[ARM_PURE39]
        common = (
            {p for p, v in wl.items() if v > 0}
            | {p for p, v in p39.items() if v > 0}
            | {p for p, v in tg.actual.items() if v > 0}
        )
        vals = {
            "workload39_own_union_mae": union_mae(wl, tg.actual),
            "pure39_own_union_mae": union_mae(p39, tg.actual),
            "workload39_common_union_mae": math.fsum(
                abs(wl.get(p, 0.0) - tg.actual.get(p, 0.0)) for p in common
            )
            / len(common),
            "pure39_common_union_mae": math.fsum(
                abs(p39.get(p, 0.0) - tg.actual.get(p, 0.0)) for p in common
            )
            / len(common),
        }
        for scope in (str(tg.season), "pooled"):
            for key, value in vals.items():
                by_fold[scope][key].append(value)
            pool_sizes[scope][ARM_WORKLOAD].append(sum(1 for v in wl.values() if v > 0))
            pool_sizes[scope][ARM_PURE39].append(sum(1 for v in p39.values() if v > 0))

    def summarize(scope: str) -> dict[str, Any]:
        means = {
            key: (math.fsum(vals) / len(vals) if vals else None)
            for key, vals in by_fold[scope].items()
        }
        wl_own, p39_own = means.get("workload39_own_union_mae"), means.get("pure39_own_union_mae")
        wl_cm, p39_cm = (
            means.get("workload39_common_union_mae"),
            means.get("pure39_common_union_mae"),
        )
        return {
            "n_team_games": len(by_fold[scope].get("workload39_own_union_mae", [])),
            **means,
            "own_union_gap_workload_minus_pure39": (
                wl_own - p39_own if wl_own is not None and p39_own is not None else None
            ),
            "common_union_gap_workload_minus_pure39_estimator_effect": (
                wl_cm - p39_cm if wl_cm is not None and p39_cm is not None else None
            ),
            "pool_positive_mean": {
                arm: (math.fsum(vals) / len(vals) if vals else None)
                for arm, vals in pool_sizes[scope].items()
            },
            "note": "team-game-mean MAEs (not game-mean); common-union gap isolates "
            "estimator/pool-prediction effects on one denominator, own-minus-common "
            "is the pool/unknown-denominator effect",
        }

    return {scope: summarize(scope) for scope in ("2021", "2022", "pooled")}


def ledger_season_arm(
    expected_by_fold: Mapping[int, Sequence[str]],
    received_by_fold: Mapping[int, Sequence[str]],
    fallback_team_games: Mapping[tuple[int, str], int],
) -> dict[str, Any]:
    """Coverage ledger by season x arm: expected / received / scored /
    fallback (team-game level) / not_in_panel (game level)."""
    out: dict[str, Any] = {}
    for fold in sorted(set(expected_by_fold) | set(received_by_fold)):
        expected = list(expected_by_fold.get(fold, ()))
        received = set(received_by_fold.get(fold, ()))
        out[str(fold)] = {
            arm: {
                "expected": len(expected),
                "received": sum(1 for gid in expected if gid in received),
                "scored": sum(1 for gid in expected if gid in received),
                "fallback_team_games": int(fallback_team_games.get((fold, arm), 0)),
                "not_in_panel": sum(1 for gid in expected if gid not in received),
            }
            for arm in ARMS
        }
    return out


def verified_support(rows: Sequence[CalibrationRow]) -> dict[str, Any]:
    """Witnessed verified-label support, kept separate from proxy labels."""
    verified = [r for r in rows if r.basis in VERIFIED_BASES and r.label_status in VERIFIED_LABELS]
    scored = [r for r in verified if r.y_play is not None]
    return {
        "n_verified_rows": len(verified),
        "n_verified_play_scored": len(scored),
        "min_required": MIN_VERIFIED_PLAY_ROWS,
        "sufficient": len(scored) >= MIN_VERIFIED_PLAY_ROWS,
        "n_historical_proxy_rows": sum(1 for r in rows if r.basis == BASIS_HISTORICAL),
        "note": "verified rosters/DNPs are never pooled with historical proxies; "
        "proxy nonappearances are not verified DNPs and are never absences",
    }


def proxy_probability_diagnostic(
    rows: Sequence[CalibrationRow],
    forecasts: Mapping[tuple[str, str, int], PlayerForecast],
    train_rows: Sequence[CalibrationRow],
    train: TrainStats,
) -> dict[str, Any]:
    """Play/start Brier + conditional interval coverage on the PROXY basis.

    Diagnostic only: these labels mix healthy DNPs/inactives/reserves and
    cannot support a verified-label claim.
    """
    play_pairs: list[tuple[float, int]] = []
    start_pairs: list[tuple[float, int]] = []
    cond_errs: list[float] = []
    for row in rows:
        fc = forecasts.get((row.game_id, row.team_id, row.player_id))
        if fc is None:
            continue
        if row.y_play is not None:
            play_pairs.append((fc.p_play, row.y_play))
        if row.y_start is not None:
            start_pairs.append((fc.p_start, row.y_start))
        if row.y_play == 1 and row.y_minutes_norm is not None:
            cond_errs.append(abs(row.y_minutes_norm - fc.cond_minutes))
    quantiles = conditional_interval_quantiles(train_rows, ARM_HISTORY, train, moved_specific=False)
    coverage: dict[str, Any] = {}
    for level, (qlo, qhi) in (("80", (0.10, 0.90)), ("90", (0.05, 0.95))):
        lo_r, hi_r = quantiles[level]["pooled"]
        hits = n = 0
        for row in rows:
            fc = forecasts.get((row.game_id, row.team_id, row.player_id))
            if fc is None or row.y_play != 1 or row.y_minutes_norm is None:
                continue
            n += 1
            lo = max(0.0, fc.cond_minutes + lo_r)
            hi = max(lo, fc.cond_minutes + hi_r)
            hits += int(lo <= row.y_minutes_norm <= hi)
        coverage[level] = {"n": n, "coverage": hits / n if n else None}
    return {
        "label": "diagnostic_only_historical_proxy_never_verified",
        "play": {
            "n": len(play_pairs),
            "brier": math.fsum((p - y) ** 2 for p, y in play_pairs) / len(play_pairs)
            if play_pairs
            else None,
        },
        "start": {
            "n": len(start_pairs),
            "brier": math.fsum((p - y) ** 2 for p, y in start_pairs) / len(start_pairs)
            if start_pairs
            else None,
        },
        "conditional_mae_norm": math.fsum(cond_errs) / len(cond_errs) if cond_errs else None,
        "n_played": len(cond_errs),
        "conditional_interval_coverage_played_only": coverage,
    }


def downstream_nonworsening(candidate: Mapping[str, float], baseline: Mapping[str, float]) -> bool:
    """Point-estimate safeguard: candidate RMSE and log loss both <= baseline."""
    return (
        candidate.get("margin_rmse") is not None
        and baseline.get("margin_rmse") is not None
        and candidate["margin_rmse"] <= baseline["margin_rmse"]
        and candidate.get("win_log_loss") is not None
        and baseline.get("win_log_loss") is not None
        and candidate["win_log_loss"] <= baseline["win_log_loss"]
    )


def build_verdict(
    *,
    scores: Mapping[str, Any],
    downstream: Mapping[str, Any],
    support: Mapping[str, Any],
    coverage_fraction: float,
    n_weeks: int,
) -> dict[str, Any]:
    """Roadmap decision-rule gate for a live claim (all must pass)."""
    pooled = scores.get("pooled", {})

    def _mae_or_inf(arm_scores: Mapping[str, Any], arm: str) -> float:
        value = arm_scores.get(arm, {}).get("mae")
        return math.inf if value is None else float(value)

    strongest_base = min(
        BASELINES,
        key=lambda b: _mae_or_inf(pooled.get("arms", {}), b),
    )
    contrast_key = f"{ARM_CANDIDATE}_minus_{strongest_base}"
    pooled_week = pooled.get("contrasts", {}).get(contrast_key, {}).get("week")
    both_folds_lower = all(
        _mae_or_inf(scores.get("folds", {}).get(str(f), {}).get("arms", {}), ARM_CANDIDATE)
        < _mae_or_inf(scores.get("folds", {}).get(str(f), {}).get("arms", {}), strongest_base)
        for f in DEV_FOLDS
    )
    # Nonworsening is required against the strongest control (pure39 when it
    # is strongest); fall back to the workload gate only if absent.
    downstream_ok = bool(
        downstream.get(
            "candidate_nonworsening_vs_pure39_pooled",
            downstream.get("candidate_nonworsening_vs_workload_pooled"),
        )
    )
    gates = {
        "verified_support_sufficient": bool(support.get("sufficient")),
        "paired_coverage_ge_095": coverage_fraction >= MIN_COVERAGE,
        "weeks_ge_20": n_weeks >= MIN_WEEKS,
        "lower_mae_both_folds_vs_strongest": bool(both_folds_lower),
        "pooled_week_ci_upper_below_zero": bool(
            pooled_week and pooled_week.get("ci95") and pooled_week["ci95"][1] < 0
        ),
        "holm_reject_vs_strongest_pooled": bool(
            pooled.get("holm_week", {}).get(contrast_key, {}).get("reject05")
        ),
        "downstream_nonworsening": downstream_ok,
    }
    advance = all(gates.values())
    reasons: list[str] = []
    if not gates["verified_support_sufficient"]:
        reasons.append(
            "insufficient witnessed verified-label support on the dev folds "
            f"(n_verified_play_scored={support.get('n_verified_play_scored')}); "
            "historical proxies are not verified DNPs and absences are never "
            "inferred from missing logs"
        )
    if not downstream_ok:
        reasons.append(f"downstream margin/win estimates are not nonworsening vs {strongest_base}")
    if not (
        gates["lower_mae_both_folds_vs_strongest"] and gates["pooled_week_ci_upper_below_zero"]
    ):
        reasons.append("candidate does not beat the strongest baseline on the primary MAE gate")
    return {
        "claim": "advance" if advance else "withheld",
        "strongest_baseline_pooled": strongest_base,
        "gates": gates,
        "reasons": reasons,
        "retained_fallback": (
            f"{strongest_base} (strongest prespecified matched control on pooled MAE; "
            "frozen #39 project_minutes when pure39 is strongest; workload39 remains "
            "the common-pool comparator, identical to proportional170/role543 at this "
            "origin without verified status weights)"
        ),
        "note": "a withheld claim retains the comparable fallback; no live "
        "assertion is made from proxy labels",
    }


# --- real-data builders (lazy heavy imports; never at import) -------------------------


def load_dev_history(
    data_root: Path,
) -> tuple[tuple[Any, ...], dict[int, Any], dict[str, Any]]:
    """Regular-only HistoryTeamGames 2018-2022 from pinned box snapshots.

    Reuses the frozen #545 loaders' starter join and the #39/SPM checked
    box logs; returns (games, appearances-by-season for the pure #39
    BoxIndex, provenance)."""
    import duckdb

    from bil.models.availability_calibration import HistoryTeamGame, _load_starters
    from bil.models.rapm.multiseason import SEASON_PINS
    from bil.models.spm_build import LOG_PINS, checked_logs

    games: list[Any] = []
    logs: dict[int, Any] = {}
    provenance: dict[str, Any] = {}
    ot_by_key: dict[tuple[str, str], int] = {}
    for season in (2018, 2019, 2020, 2021, 2022):
        label = SEASON_PINS[season].label
        snapshot = LOG_PINS[season][0]
        rows, info = checked_logs(data_root / "raw", season)
        logs[season] = rows
        raw_dir = data_root / "raw" / label / snapshot
        with duckdb.connect(config={"threads": 2}) as db:
            team_rows = db.execute(
                "SELECT game_id, team_id, min FROM read_parquet(?) WHERE left(game_id, 3) = '002'",
                [str(raw_dir / "team_game_logs.parquet")],
            ).fetchall()
        for gid, team, minutes in team_rows:
            ot = int(round((float(minutes) - 48.0) / 5.0))
            if ot < 0 or abs(float(minutes) - (48.0 + 5.0 * ot)) > 0.5:
                raise ValueError(f"unexpected team minutes {minutes} for {gid}/{team}")
            ot_by_key[(str(gid), str(team))] = ot
        candidates = ("issue-52-rebuild-v1",) if season == 2022 else ("issue-25-v1",)
        starters = _load_starters(data_root / "processed", label, candidates)
        grouped: dict[tuple[str, str], dict[int, float]] = defaultdict(dict)
        game_dates: dict[tuple[str, str], date] = {}
        for row in rows:
            if row.minutes_ms <= 0 or not str(row.game_id).startswith("002"):
                continue
            key = (str(row.game_id), str(row.team_id))
            grouped[key][int(row.player_id)] = row.minutes_ms / 60_000
            game_dates[key] = row.game_date
        for key in sorted(grouped):
            gid, team = key
            games.append(
                HistoryTeamGame.from_minutes(
                    season_start=season,
                    game_id=gid,
                    team_id=team,
                    game_date=game_dates[key],
                    minutes=grouped[key],
                    starters=starters.get(key),
                    ot_periods=ot_by_key.get(key, 0),
                )
            )
        provenance[label] = {
            "checked_logs": info,
            "team_games_with_opening_lineup": sum(
                1 for g in games if g.season_start == season and g.starters is not None
            ),
            "regular_team_games": sum(1 for g in games if g.season_start == season),
        }
    return tuple(games), logs, provenance


def _pure39_reproduction(
    data_root: Path, logs: Mapping[int, Any], index: Any | None = None
) -> dict[str, Any]:
    """Pure #39 projection (team_outcomes BoxIndex/project_minutes) union MAE
    on the regular dev games, game-mean. Reproduced before building (#644 STEP 0).
    The same BoxIndex/projections are reused for the paired ``pure39`` arm."""
    from bil.models.team_outcomes import BoxIndex, project_minutes, team_games

    if index is None:
        index = BoxIndex.build(logs)
    out: dict[str, Any] = {}
    for fold in DEV_FOLDS:
        from bil.models.rapm.multiseason import SEASON_PINS
        from bil.models.spm_build import LOG_PINS

        label = SEASON_PINS[fold].label
        games, counts = team_games(data_root / "raw" / label / LOG_PINS[fold][0], fold)
        reg = [g for g in games if not g.playoff]
        game_maes: list[float] = []
        empty = 0
        for game in reg:
            team_maes = []
            for team in (game.teams[0], game.teams[1]):
                proj = project_minutes(index, fold, team, game.day)
                if not proj.minutes:
                    empty += 1
                actual = {
                    p: normalize_minutes(v, _ot_for(index, game.game_id, team))
                    for p, v in index.minutes.get((game.game_id, team), {}).items()
                }
                team_maes.append(union_mae(proj.minutes, actual))
            game_maes.append(math.fsum(team_maes) / len(team_maes))
        out[str(fold)] = {
            "mae_game_mean": math.fsum(game_maes) / len(game_maes) if game_maes else None,
            "n_games_scored": len(game_maes),
            "n_expected_regular": len(reg),
            "empty_team_projections": empty,
            "loader_counts": counts,
            "note": "pure #39 project_minutes on the full checked-log BoxIndex "
            "(its own pool); identical projections are the paired pure39 arm, "
            "scored vs the common realized_norm; workload39 uses the common regular pool",
        }
    return out


def _ot_for(index: Any, game_id: str, team: str) -> int:
    # OT periods from the raw team total (>=240 scale): nearest 48+5k length.
    total = math.fsum(index.minutes.get((game_id, team), {}).values())
    return max(0, int(round((total - 240.0) / 25.0))) if total else 0


def load_transition_cohort(
    data_root: Path,
    history_seasons: Sequence[int],
    dev_seasons: Sequence[int],
) -> tuple[tuple[Any, ...], tuple[Any, ...], dict[str, str]]:
    """Reviewed-ledger cohort for the #543 transition screen on dev seasons.

    Loader glue mirrors the frozen #543 screen (pilot game/stream pins via
    ``season_sources``, reviewed stint ledgers); the estimator itself is
    reused by import from ``availability_role_dev_screen``."""
    import duckdb

    from bil.models.availability_role_dev_screen import BoxGame, CohortGame
    from bil.models.availability_role_minutes import StintRecord
    from bil.models.lebron.luck import BOX_PINS, _verify, season_sources

    pins: dict[str, str] = {}
    games: list[Any] = []
    with duckdb.connect() as db:
        db.execute("SET threads = 2")
        for season_start in sorted(set(history_seasons) | set(dev_seasons)):
            label = f"{season_start}-{(season_start + 1) % 100:02d}"
            source = next(s for s in season_sources() if s.year == season_start)
            pilot = data_root / "processed" / source.label / source.pilot_build
            _verify(pilot / "manifest.json", source.pilot_manifest_sha256)
            manifest: dict[str, Any] = json.loads((pilot / "manifest.json").read_bytes())
            listed = {a["filename"]: a["sha256"] for a in manifest["output_artifacts"]}
            game_path = pilot / "game.parquet"
            stream_path = pilot / "game_stream.parquet"
            _verify(game_path, listed["game.parquet"])
            _verify(stream_path, listed["game_stream.parquet"])
            pins[f"pilot:{label}:game.parquet"] = listed["game.parquet"]
            pins[f"pilot:{label}:game_stream.parquet"] = listed["game_stream.parquet"]
            reviewed = data_root / "processed" / "stint-split-v1-reviewed" / label
            reviewed_manifest: dict[str, Any] = json.loads(
                (reviewed / "manifest.json").read_bytes()
            )
            if reviewed_manifest["pilot_manifest_sha256"] != source.pilot_manifest_sha256:
                raise ValueError(f"{label}: reviewed ledger pilot pin differs")
            stint_path = reviewed / "stint_ledger.parquet"
            _verify(stint_path, reviewed_manifest["output_sha256"]["stint_ledger"])
            pins[f"stint:{label}:stint_ledger.parquet"] = reviewed_manifest["output_sha256"][
                "stint_ledger"
            ]
            game_by_id: dict[str, tuple[int, date, str, str]] = {}
            for row in db.sql(
                "SELECT game_id, revision, game_date, home_team_id, away_team_id"
                f" FROM '{game_path}' WHERE season_type = 'regular'"
            ).fetchall():
                if str(row[0]).startswith("002"):
                    game_by_id[str(row[0])] = (int(row[1]), row[2], str(row[3]), str(row[4]))
            stream_by_game: dict[str, tuple[int, date]] = {}
            for row in db.sql(
                "SELECT game_id, revision, official_game_revision, observed_date,"
                f" complete, quality FROM '{stream_path}'"
            ).fetchall():
                gid = str(row[0])
                info = game_by_id.get(gid)
                if info is None or not row[4] or row[5] != "accepted":
                    continue
                if int(row[2]) != info[0]:
                    continue
                if gid in stream_by_game:
                    raise ValueError(f"{label}: multiple eligible stream revisions for {gid}")
                stream_by_game[gid] = (int(row[1]), row[3])
            stints_by_game: dict[str, list[Any]] = defaultdict(list)
            for row in db.sql(
                "SELECT game_id, stream_revision, stint_seq, period, start_elapsed_ms,"
                f" home_players, away_players FROM '{stint_path}'"
                " ORDER BY game_id, stream_revision, stint_seq"
            ).fetchall():
                gid = str(row[0])
                stream = stream_by_game.get(gid)
                if stream is None or int(row[1]) != stream[0]:
                    continue
                stints_by_game[gid].append(
                    StintRecord(
                        game_id=gid,
                        stream_revision=int(row[1]),
                        stint_seq=int(row[2]),
                        period=int(row[3]),
                        start_elapsed_ms=int(row[4]),
                        home_players=tuple(int(p) for p in row[5]),
                        away_players=tuple(int(p) for p in row[6]),
                    )
                )
            for gid, stream in sorted(stream_by_game.items()):
                rows = stints_by_game.get(gid)
                if not rows:
                    continue
                _rev, game_date, home_id, away_id = game_by_id[gid]
                games.append(
                    CohortGame(
                        game_id=gid,
                        game_date=game_date,
                        season_start=season_start,
                        home_team_id=home_id,
                        away_team_id=away_id,
                        observed_date=stream[1],
                        stints=tuple(rows),
                    )
                )
    games.sort(key=lambda g: (g.game_date, g.game_id))
    # Box games (positive 002 minutes) for dev baselines / b_bar windows.
    box_games: list[Any] = []
    with duckdb.connect() as db:
        db.execute("SET threads = 2")
        for season_start in sorted({min(dev_seasons) - 1} | set(dev_seasons)):
            if season_start not in BOX_PINS:
                continue
            snapshot, player_sha, _team_sha = BOX_PINS[season_start]
            label = f"{season_start}-{(season_start + 1) % 100:02d}"
            path = data_root / "raw" / label / snapshot / "player_game_logs.parquet"
            _verify(path, player_sha)
            pins[f"box:{label}:player_game_logs.parquet"] = player_sha
            grouped_box: dict[tuple[str, str], dict[int, float]] = {}
            meta: dict[tuple[str, str], tuple[date, int]] = {}
            for row in db.sql(
                "SELECT game_id, player_id, team_id, game_date, min"
                f" FROM '{path}' WHERE substr(game_id, 1, 3) = '002' AND min > 0"
            ).fetchall():
                key = (str(row[0]), str(row[2]))
                grouped_box.setdefault(key, {})[int(str(row[1]))] = float(row[4])
                meta[key] = (row[3], season_start)
            for (gid, team), minutes in sorted(grouped_box.items()):
                box_games.append(
                    BoxGame(
                        game_id=gid,
                        game_date=meta[(gid, team)][0],
                        season_start=meta[(gid, team)][1],
                        team_id=team,
                        minutes=dict(minutes),
                    )
                )
    return tuple(games), tuple(box_games), pins


def transition_screen_dev(
    cohort: Sequence[Any], box_games: Sequence[Any], dev_seasons: Sequence[int]
) -> dict[str, Any]:
    """#543 §5 whole-transition screen on the dev folds (estimator imported)."""
    from datetime import timedelta

    from bil.models.availability_role_dev_screen import (
        CATEGORY_ACTIVE,
        BoxIndex002,
        BoxWindow,
        HistoryWindow,
        _DatedContribs,
        _transition_team,
        evaluate_transition,
        game_contributions,
        vacancy_bin,
    )
    from bil.models.availability_role_minutes import (
        HISTORY_DAYS,
        DirectHistory,
        direct_transitions,
        share_sums,
        snap_support,
        tier_for_minutes,
    )

    box = BoxIndex002.build(box_games)
    if not cohort:
        raise ValueError("no eligible ledger games loaded")
    burn_in_start = min(g.game_date for g in cohort) + timedelta(days=HISTORY_DAYS)
    teams = sorted({g.home_team_id for g in cohort} | {g.away_team_id for g in cohort})
    counters: dict[str, Any] = defaultdict(int)
    by_season: dict[int, dict[str, Any]] = {
        s: {"games": 0, "counters": defaultdict(int)} for s in dev_seasons
    }
    for game in cohort:
        if game.season_start in by_season:
            by_season[game.season_start]["games"] += 1
    active: list[tuple[int, str, str, float, float]] = []
    transitions_by_game = {g.game_id: direct_transitions(g.stints) for g in cohort}

    def bump(season_start: int, key: str) -> None:
        counters[key] += 1
        by_season[season_start]["counters"][key] += 1

    for team in teams:
        team_games = [g for g in cohort if g.home_team_id == team or g.away_team_id == team]
        dated: list[Any] = []
        team_transitions: dict[str, list[Any]] = {}
        for game in team_games:
            rows = [
                t for t in transitions_by_game[game.game_id] if _transition_team(t, game) == team
            ]
            team_transitions[game.game_id] = rows
            dated.append(
                _DatedContribs(
                    game_date=game.game_date,
                    observed_date=game.observed_date,
                    contribs=game_contributions(game, rows),
                )
            )
        window = HistoryWindow(dated)
        box_window = BoxWindow(box.by_team.get(team, []))
        dev_by_day: dict[date, list[Any]] = defaultdict(list)
        for game in team_games:
            if game.season_start in by_season:
                dev_by_day[game.game_date].append(game)
        for day in sorted(dev_by_day):
            weights = window.snapshot(day)
            bbar = box_window.snapshot(day)
            if day < burn_in_start:
                for game in dev_by_day[day]:
                    for transition in team_transitions[game.game_id]:
                        if len(transition.out_players) == len(transition.in_players) and (
                            transition.out_players
                        ):
                            bump(game.season_start, "excluded_burn_in")
                continue
            raw_support: dict[int, float] = defaultdict(float)
            for (leaver, _receiver), weight in weights.items():
                raw_support[leaver] += weight
            support = {p: snap_support(v) for p, v in raw_support.items()}
            history = DirectHistory(
                weights=weights,
                support=support,
                historical_tier={p: tier_for_minutes(float(bbar.get(p, 0.0))) for p in support},
                has_source=True,
            )
            sums = share_sums(history)
            for game in dev_by_day[day]:
                baseline = box.dev_baseline(season_start=game.season_start, team=team, day=day)
                for transition in team_transitions[game.game_id]:
                    if len(transition.out_players) != len(transition.in_players) or (
                        not transition.out_players
                    ):
                        bump(game.season_start, "malformed_transitions")
                        continue
                    bump(game.season_start, "all_direct_transitions")
                    score = evaluate_transition(
                        out_players=transition.out_players,
                        in_players=transition.in_players,
                        pre_lineup=transition.pre_lineup,
                        baseline=baseline,
                        history=history,
                        period=transition.period,
                        start_elapsed_ms=transition.start_elapsed_ms,
                        sums=sums,
                    )
                    bump(game.season_start, score.category)
                    if score.category == CATEGORY_ACTIVE:
                        assert (
                            score.candidate_mae is not None and score.proportional_mae is not None
                        )
                        assert score.vacancy_mean is not None and score.time_bin is not None
                        active.append(
                            (
                                game.season_start,
                                vacancy_bin(score.vacancy_mean),
                                score.time_bin,
                                score.candidate_mae,
                                score.proportional_mae,
                            )
                        )

    def agg(records: Sequence[tuple[int, str, str, float, float]]) -> dict[str, Any]:
        if not records:
            return {"n": 0, "candidate_mae": None, "proportional_mae": None, "delta": None}
        cand = math.fsum(r[3] for r in records) / len(records)
        prop = math.fsum(r[4] for r in records) / len(records)
        return {
            "n": len(records),
            "candidate_mae": cand,
            "proportional_mae": prop,
            "delta": cand - prop,
        }

    total_all = int(counters.get("all_direct_transitions", 0))
    return {
        "cohort": {
            "dev_seasons": [f"{s}-{(s + 1) % 100:02d}" for s in dev_seasons],
            "games_by_season": {
                f"{s}-{(s + 1) % 100:02d}": by_season[s]["games"] for s in dev_seasons
            },
            "burn_in_start": burn_in_start.isoformat(),
            "proxy_clock": "game_date in [d-365d, d) and observed_date < d (retrospective only)",
        },
        "denominators_pooled": {k: int(v) for k, v in counters.items()},
        "active_fraction": len(active) / total_all if total_all else None,
        "overall": agg(active),
        "by_season": {
            f"{s}-{(s + 1) % 100:02d}": {
                "counters": {k: int(v) for k, v in by_season[s]["counters"].items()},
                "overall": agg([r for r in active if r[0] == s]),
            }
            for s in dev_seasons
        },
        "vacancy": {
            b: agg([r for r in active if r[1] == b]) for b in ("[0,15)", "[15,25)", "[25,inf)")
        },
        "time_remaining": {
            b: agg([r for r in active if r[2] == b]) for b in ("[0,12)", "[12,24)", "[24,48]")
        },
    }


def _downstream(
    data_root: Path,
    logs: Mapping[int, Any],
    scored: Sequence[ScoredTeamGame],
    _index39: Any | None = None,
) -> dict[str, Any]:
    """Margin RMSE / win log loss with frozen #39 EI snapshots.

    No EI snapshot predates the 2021 fold, so calibration (a, b, sigma)
    uses expanding Monday-week checkpoints within each fold: the fit for a
    week uses only games dated before that week's first game (#637 weekly
    semantics), on pure #39 workload minutes, with a labelled fallback
    below 30 pool games. The same checkpoint calibration is applied to
    every arm's minutes for that game; ratings never refresh within a
    snapshot month. Ratings are the pinned issue-35 snapshots
    (diagnostic-tier per the #637 tuning audit)."""
    import numpy as _np

    from bil.evaluation.m12_panels import earlier_only_pace
    from bil.models.spm_build import checked_file, read_json
    from bil.models.team_outcomes import (
        RATING_RUNS,
        BoxIndex,
        fit_calibration,
        load_ratings,
        normal_cdf,
        project_minutes,
        team_games,
        team_net,
    )

    pace = earlier_only_pace(data_root, seasons=(2018, 2019, 2020))
    digest = RATING_RUNS["issue-35-v1"]
    rating_dir = data_root / "processed" / "expected_impact" / "issue-35-v1"
    manifest = read_json(checked_file(rating_dir / "manifest.json", digest))
    snapshots = load_ratings(
        checked_file(rating_dir / "ratings.csv", manifest["outputs"]["ratings.csv"])
    )
    usable = [s for s in snapshots if s.as_of.month != 7]

    def _snapshot_season(snap: Any) -> int:
        # Frozen #39 grouping (`team_outcomes.run`): Oct-Dec -> that year,
        # Jan-Jun -> previous year; grouped only under its own season.
        as_of: date = snap.as_of
        return as_of.year if as_of.month >= 10 else as_of.year - 1

    def snapshot_for(day: date, season: int) -> Any | None:
        # Frozen #39 rule (`build_inputs`): snapshots of the game's own
        # season with as_of <= day, latest wins. Aligned in repair (#654 N6);
        # the pre-repair rule ignored the season limit.
        eligible = [s for s in usable if s.as_of <= day and _snapshot_season(s) == season]
        return max(eligible, key=lambda s: s.as_of) if eligible else None

    index = BoxIndex.build(logs) if _index39 is None else _index39
    from bil.models.rapm.multiseason import SEASON_PINS
    from bil.models.spm_build import LOG_PINS

    margins_by_game: dict[str, float] = {}
    teams_by_game: dict[str, tuple[str, str]] = {}
    # Workload raw per dev game (pure #39 minutes through frozen snapshots).
    workload_raw_by_game: dict[str, float | None] = {}
    dev_games_by_fold: dict[int, list[Any]] = {f: [] for f in DEV_FOLDS}
    for season in DEV_FOLDS:
        label = SEASON_PINS[season].label
        games, _counts = team_games(data_root / "raw" / label / LOG_PINS[season][0], season)
        for game in games:
            if game.playoff or game.home is None or game.away is None or game.margin is None:
                continue
            gid = str(game.game_id).strip()
            margins_by_game[gid] = float(game.margin)
            teams_by_game[gid] = (str(game.home), str(game.away))
            dev_games_by_fold[season].append(game)
            snap = snapshot_for(game.day, season)
            if snap is None:
                workload_raw_by_game[gid] = None
                continue
            hn, _ = team_net(project_minutes(index, season, str(game.home), game.day).minutes, snap)
            an, _ = team_net(project_minutes(index, season, str(game.away), game.day).minutes, snap)
            workload_raw_by_game[gid] = (hn - an) * pace / 100.0
    # Expanding Monday-week checkpoint calibrations per fold.
    calib_by_game: dict[str, dict[str, float]] = {}
    calib_summary: dict[str, Any] = {}
    for fold in DEV_FOLDS:
        fold_games = sorted(dev_games_by_fold[fold], key=lambda g: (g.day, str(g.game_id)))
        weeks: dict[int, date] = {}
        for game in fold_games:
            w = monday_ord(game.day)
            weeks[w] = min(weeks.get(w, game.day), game.day)
        n_fallback_games = 0
        last_fit: dict[str, float] | None = None
        last_pool = 0
        for week_ord, first_day in sorted(weeks.items()):
            pool = [
                (workload_raw_by_game[str(g.game_id).strip()], float(g.margin))
                for g in fold_games
                if g.day < first_day
                and workload_raw_by_game.get(str(g.game_id).strip()) is not None
            ]
            if len(pool) >= 30:
                fit = fit_calibration(
                    _np.array([p[0] for p in pool if p[0] is not None], dtype=_np.float64),
                    _np.array([p[1] for p in pool], dtype=_np.float64),
                )
                fallback = False
            else:
                margins_pool = [p[1] for p in pool]
                sigma_fb = float(_np.std(margins_pool)) if len(margins_pool) >= 2 else 12.0
                fit = {
                    "a": float(_np.mean(margins_pool)) if margins_pool else 0.0,
                    "b": 1.0,
                    "sigma": sigma_fb if sigma_fb > 0 else 12.0,
                }
                fallback = True
            last_fit, last_pool = fit, len(pool)
            for game in fold_games:
                if monday_ord(game.day) == week_ord:
                    calib_by_game[str(game.game_id).strip()] = fit
                    n_fallback_games += int(fallback)
        calib_summary[str(fold)] = {
            "n_checkpoints": len(weeks),
            "n_fallback_games": n_fallback_games,
            "last_pool_games": last_pool,
            "last_calibration": last_fit,
            "scheme": "expanding monday-week checkpoints, pool games dated "
            "strictly before the week checkpoint, min30 else labelled fallback",
        }

    by_game: dict[str, dict[str, list[ScoredTeamGame]]] = defaultdict(lambda: defaultdict(list))
    for tg in scored:
        by_game[tg.game_id][tg.team_id].append(tg)
    per_arm: dict[str, dict[str, list[tuple[float, ...]]]] = {
        arm: defaultdict(list) for arm in ARMS
    }
    arm_label_counts: Counter[str] = Counter()
    n_missing_snapshot = 0
    for gid, team_map in by_game.items():
        if len(team_map) != 2 or gid not in margins_by_game:
            continue
        home_team, away_team = teams_by_game[gid]
        row0 = next(iter(next(iter(team_map.values()))))
        calib = calib_by_game.get(gid)
        snap = snapshot_for(row0.day, row0.season)
        if calib is None or snap is None:
            n_missing_snapshot += 1
            continue
        for arm in ARMS:
            nets = []
            ok = True
            for team in (home_team, away_team):
                tgs = team_map.get(team)
                if not tgs or arm not in tgs[0].predictions:
                    ok = False
                    break
                net, _cold = team_net(tgs[0].predictions[arm], snap)
                nets.append(net)
            if not ok:
                continue
            raw = (nets[0] - nets[1]) * pace / 100.0
            margin_pred = calib["a"] + calib["b"] * raw
            prob = float(normal_cdf(_np.array([margin_pred / calib["sigma"]]))[0])
            per_arm[arm][str(row0.season)].append((margin_pred, margins_by_game[gid]))
            per_arm[arm]["pooled"].append((margin_pred, margins_by_game[gid], prob))
            arm_label_counts[arm] += 1

    def metrics(pairs: Sequence[tuple[float, ...]]) -> dict[str, Any]:
        if not pairs:
            return {"n": 0, "margin_rmse": None, "win_log_loss": None}
        errs = _np.array([p[0] - p[1] for p in pairs], dtype=_np.float64)
        if len(pairs[0]) > 2:
            won = _np.array([1.0 if p[1] > 0 else 0.0 for p in pairs])
            prob = _np.clip(_np.array([p[2] for p in pairs]), 1e-12, 1 - 1e-12)
            ll = float(-_np.mean(won * _np.log(prob) + (1 - won) * _np.log(1 - prob)))
        else:
            ll = None
        return {
            "n": len(pairs),
            "margin_rmse": float(_np.sqrt(_np.mean(errs**2))),
            "win_log_loss": ll,
        }

    arms_out: dict[str, Any] = {}
    for arm in ARMS:
        entry: dict[str, Any] = {"pooled": metrics(per_arm[arm]["pooled"])}
        for fold in DEV_FOLDS:
            entry[str(fold)] = metrics(per_arm[arm][str(fold)])
        arms_out[arm] = entry
    workload = arms_out.get(ARM_WORKLOAD, {}).get("pooled", {})
    pure39_down = arms_out.get(ARM_PURE39, {}).get("pooled", {})
    cand = arms_out.get(ARM_CANDIDATE, {}).get("pooled", {})
    return {
        "pace_earlier_only_2018_2020": pace,
        "ratings": "issue-35-v1 frozen EI snapshots (diagnostic tier per #637 audit)",
        "calibration_by_fold": calib_summary,
        "n_missing_snapshot_or_calibration_games": n_missing_snapshot,
        "arms": arms_out,
        "candidate_minus_workload_pooled": {
            "margin_rmse": (cand.get("margin_rmse") - workload.get("margin_rmse"))
            if cand.get("margin_rmse") is not None and workload.get("margin_rmse") is not None
            else None,
            "win_log_loss": (cand.get("win_log_loss") - workload.get("win_log_loss"))
            if cand.get("win_log_loss") is not None and workload.get("win_log_loss") is not None
            else None,
        },
        "candidate_nonworsening_vs_workload_pooled": downstream_nonworsening(cand, workload),
        "candidate_minus_pure39_pooled": {
            "margin_rmse": (cand.get("margin_rmse") - pure39_down.get("margin_rmse"))
            if cand.get("margin_rmse") is not None and pure39_down.get("margin_rmse") is not None
            else None,
            "win_log_loss": (cand.get("win_log_loss") - pure39_down.get("win_log_loss"))
            if cand.get("win_log_loss") is not None and pure39_down.get("win_log_loss") is not None
            else None,
        },
        "candidate_nonworsening_vs_pure39_pooled": downstream_nonworsening(cand, pure39_down),
        "snapshot_rule": "frozen #39: as_of<=day within the game's own season "
        "(season = as_of.year if month>=10 else year-1), month!=7; aligned in #654 repair",
    }


def run_evidence(
    *,
    data_root: Path,
    output: Path,
    sampler_draws: int = DEFAULT_SAMPLER_DRAWS,
    bootstrap_draws: int = BOOTSTRAP_DRAWS,
) -> dict[str, Any]:
    if output.exists():
        raise FileExistsError(f"Refusing to overwrite existing evidence: {output}")
    started = time.perf_counter()
    games_hist, logs, provenance = load_dev_history(data_root)
    from bil.models.team_outcomes import BoxIndex as _BoxIndex39

    index39 = _BoxIndex39.build(logs)
    index = HistoryIndex(games_hist)
    panel_rows_2020_2022 = build_historical_panel(index, [2020, 2021, 2022]).rows

    # Workload baselines for every panel row (grouped by team-game).
    rows_by_tg: dict[tuple[str, str], list[CalibrationRow]] = defaultdict(list)
    for row in panel_rows_2020_2022:
        rows_by_tg[(row.game_id, row.team_id)].append(row)
    baseline_by_row: dict[tuple[str, str, int], float] = {}
    for key, tg_rows_list in rows_by_tg.items():
        base = workload_minutes(tg_rows_list)
        for pid, value in base.items():
            baseline_by_row[(*key, pid)] = value

    # Expanding tier means: cumulative snapshot per date from strictly
    # earlier played rows only (labels expand later origins only).
    tier_means_by_date: dict[date, dict[str, float]] = {}
    _sums: dict[str, float] = defaultdict(float)
    _counts: dict[str, int] = defaultdict(int)
    rows_by_date: dict[date, list[CalibrationRow]] = defaultdict(list)
    for r in panel_rows_2020_2022:
        rows_by_date[r.game_date].append(r)
    for day in sorted(rows_by_date):
        tier_means_by_date[day] = {k: _sums[k] / _counts[k] for k in _sums if _counts[k] > 0}
        for row in rows_by_date[day]:
            if row.y_play != 1 or row.y_minutes_norm is None:
                continue
            base_v = baseline_by_row.get((row.game_id, row.team_id, row.player_id))
            if base_v is None:
                continue
            tier_k, role_k = role_group(row, base_v)
            gk = group_key(tier_k, role_k)
            _sums[gk] += float(row.y_minutes_norm)
            _counts[gk] += 1

    ot_by_key = {
        (g.game_id, g.team_id): g.ot_periods for g in games_hist if hasattr(g, "ot_periods")
    }
    scored: list[ScoredTeamGame] = []
    forecasts: dict[tuple[str, str, int], PlayerForecast] = {}
    fold_train: dict[int, tuple[tuple[CalibrationRow, ...], TrainStats]] = {}
    sampler_stats = {"requested": 0, "infeasible_slots": 0, "fallback_team_games": 0}
    sampler_cov: dict[str, list[float]] = {"80": [], "90": []}
    # Pinned STEP-0 sampler slice (#654 N3): 40 strided team-games/fold,
    # sim-mean vs deterministic renorm MAE, computed in-module (not scratch).
    sampler_slice: dict[str, dict[str, Any]] = {
        str(fold): {"sim_mae": [], "renorm_mae": [], "infeasible_slots": 0, "requested": 0}
        for fold in DEV_FOLDS
    }
    fallback_tg: Counter[tuple[int, str]] = Counter()
    label_counts: Counter[str] = Counter()
    outside_pool = 0
    for fold in DEV_FOLDS:
        validate_origin(date(fold, 10, 1), fold)
        train_rows = tuple(r for r in panel_rows_2020_2022 if r.season_start == fold - 1)
        test_rows = tuple(r for r in panel_rows_2020_2022 if r.season_start == fold)
        train = train_stats(train_rows)
        fold_train[fold] = (train_rows, train)
        sigma, _quant = residual_sigma_from_545(train_rows, train)
        train_games = [g for g in games_hist if g.season_start == fold - 1]
        ot_rate = (
            sum(1 for g in train_games if g.ot_periods > 0) / len(train_games)
            if train_games
            else 0.0
        )
        fit_through = max(r.game_date for r in train_rows)
        groups_list = group_rows_by_team_game(test_rows)
        stride_idx = (
            {round(i * (len(groups_list) - 1) / 39) for i in range(40)}
            if len(groups_list) >= 40
            else set(range(len(groups_list)))
        )
        for gi, rows in enumerate(groups_list):
            key = (rows[0].game_id, rows[0].team_id)
            day = rows[0].game_date
            validate_origin(day, fold)
            base = {pid: baseline_by_row[(*key, pid)] for pid in {r.player_id for r in rows}}
            arms = role_similarity_forecast(
                rows,
                origin=day,
                season=fold,
                train=train,
                tier_means=tier_means_by_date.get(day, {}),
                tier_fit_through=min(fit_through, day - _one_day()),
                baseline=base,
            )
            for label in arms.labels.values():
                label_counts[label] += 1
            for pf in arms.players:
                forecasts[(key[0], key[1], pf.player_id)] = pf
            preds: dict[str, Mapping[int, float]] = dict(arms.predictions)
            # Frozen #39 paired arm (B1 repair): same projections as STEP-0.
            pure39_pred = project_pure39(index39, fold, key[1], day)
            preds[ARM_PURE39] = pure39_pred
            label_counts["pure39_project_minutes"] += 1
            if not pure39_pred:
                fallback_tg[(fold, ARM_PURE39)] += 1
            if arms.labels[ARM_ROLE543] != "role_redistribution":
                fallback_tg[(fold, ARM_ROLE543)] += 1
            if arms.labels[ARM_CANDIDATE] == "infeasible_cap":
                fallback_tg[(fold, ARM_CANDIDATE)] += 1
            sampler_fallback = False
            # #567 sampler arm (fallback labelled, infeasible counted).
            ot = ot_by_key.get(key, 0)
            realized_norm = {
                pid: normalize_minutes(v, ot) for pid, v in index.game_minutes(*key).items()
            }
            outside_pool += len(set(realized_norm) - set(base))
            try:
                tg_in = team_game_from_rows(
                    rows, train, realized_norm=realized_norm, ot_periods_realized=ot
                )
                cfg = SamplerConfig(
                    n_draws=sampler_draws,
                    seed=SAMPLER_SEED,
                    cond_sigma=sigma,
                    ot_probability=ot_rate,
                    store_lineups=False,
                )
                result = sample_rotations(tg_in, cfg)
                sampler_stats["requested"] += result.requested
                sampler_stats["infeasible_slots"] += result.infeasible_slots
                if result.n_succeeded:
                    sim_mean: dict[int, float] = defaultdict(float)
                    for draw in result.draws:
                        for pid, value in draw.normalized_minutes.items():
                            sim_mean[pid] += value / result.n_succeeded
                    preds[ARM_SAMPLER567] = dict(sim_mean)
                    # Interval coverage (unconditional, union) via frozen evaluator.
                    ev = evaluate_team_game(tg_in, result, deterministic_control(tg_in))
                    if gi in stride_idx:
                        sl = sampler_slice[str(fold)]
                        if isinstance(ev.get("sim_minutes_mae_union"), float):
                            sl["sim_mae"].append(ev["sim_minutes_mae_union"])
                        if isinstance(ev.get("control_renorm_mae_union"), float):
                            sl["renorm_mae"].append(ev["control_renorm_mae_union"])
                        sl["infeasible_slots"] += result.infeasible_slots
                        sl["requested"] += result.requested
                    for lvl in ("80", "90"):
                        val = ev.get(f"coverage{lvl}")
                        if isinstance(val, float):
                            sampler_cov[lvl].append(val)
                else:
                    sampler_stats["fallback_team_games"] += 1
                    sampler_fallback = True
                    ctl = deterministic_control(tg_in)
                    preds[ARM_SAMPLER567] = dict(ctl.renormalized or ctl.raw_expected)
            except RotationError:
                sampler_stats["fallback_team_games"] += 1
                sampler_fallback = True
                tg_in = team_game_from_rows(
                    rows, train, realized_norm=realized_norm, ot_periods_realized=ot
                )
                ctl = deterministic_control(tg_in)
                preds[ARM_SAMPLER567] = dict(ctl.renormalized or ctl.raw_expected)
            if sampler_fallback:
                fallback_tg[(fold, ARM_SAMPLER567)] += 1
            scored.append(
                ScoredTeamGame(
                    game_id=key[0],
                    season=fold,
                    day=day,
                    team_id=key[1],
                    actual=realized_norm,
                    predictions=preds,
                )
            )

    game_meta = {tg.game_id: (tg.season, tg.day) for tg in scored}
    scores = score_arms(scored, game_meta, draws=bootstrap_draws)

    # Coverage ledger: every expected regular game x arm.
    from bil.models.rapm.multiseason import SEASON_PINS
    from bil.models.spm_build import LOG_PINS
    from bil.models.team_outcomes import team_games as _team_games

    ledger_counts: Counter[str] = Counter()
    expected_by_fold: dict[int, list[str]] = {}
    received_by_fold: dict[int, list[str]] = {}
    n_scored_games = len(game_meta)
    n_expected = 0
    for fold in DEV_FOLDS:
        games_list, _counts = _team_games(
            data_root / "raw" / SEASON_PINS[fold].label / LOG_PINS[fold][0], fold
        )
        expected = [str(g.game_id).strip() for g in games_list if not g.playoff]
        expected_by_fold[fold] = expected
        received_by_fold[fold] = [
            gid.strip() for gid, (season_f, _d) in game_meta.items() if season_f == fold
        ]
        n_expected += len(expected)
        for gid in expected:
            present = gid in game_meta
            for arm in ARMS:
                ledger_counts[f"{arm}:{'scored' if present else 'not_in_panel'}"] += 1
    ledger_by_season_arm = ledger_season_arm(expected_by_fold, received_by_fold, fallback_tg)
    coverage_fraction = n_scored_games / n_expected if n_expected else 0.0
    n_weeks = len({monday_ord(d) for _s, d in game_meta.values()})

    # Slices (feature-known except concurrent proxy absences, labelled diagnostic).
    slices = _safety_slices(scored, panel_rows_2020_2022, baseline_by_row)

    support = verified_support(panel_rows_2020_2022)
    proxy_diag: dict[str, Any] = {}
    for fold in DEV_FOLDS:
        train_rows, train = fold_train[fold]
        test_rows = tuple(r for r in panel_rows_2020_2022 if r.season_start == fold)
        proxy_diag[str(fold)] = proxy_probability_diagnostic(
            test_rows, forecasts, train_rows, train
        )

    downstream = _downstream(data_root, logs, scored, index39)

    pure39 = _pure39_reproduction(data_root, logs, index39)
    gap_decomp = common_union_gap(scored)
    sampler_slice_summary = {
        fold: {
            "n_team_games": len(v["sim_mae"]),
            "sim_mean_union_mae": (
                math.fsum(v["sim_mae"]) / len(v["sim_mae"]) if v["sim_mae"] else None
            ),
            "renorm_control_union_mae": (
                math.fsum(v["renorm_mae"]) / len(v["renorm_mae"]) if v["renorm_mae"] else None
            ),
            "infeasible_slots": v["infeasible_slots"],
            "requested": v["requested"],
        }
        for fold, v in sampler_slice.items()
    }
    cohort, box_games, trans_pins = load_transition_cohort(
        data_root, history_seasons=(2019, 2020), dev_seasons=DEV_FOLDS
    )
    trans_screen = transition_screen_dev(cohort, box_games, DEV_FOLDS)

    feas_by_arm = {
        arm: feasibility_counts([tg.predictions[arm] for tg in scored if arm in tg.predictions])
        for arm in ARMS
    }
    verdict = build_verdict(
        scores=scores,
        downstream=downstream,
        support=support,
        coverage_fraction=coverage_fraction,
        n_weeks=n_weeks,
    )

    evidence: dict[str, Any] = {
        "version": VERSION,
        "issue": "#644",
        "evidence_label": EVIDENCE_LABEL,
        "runtime_seconds": time.perf_counter() - started,
        "peak_rss_mib": _peak_mb(),
        # __file__ audit (#654 CI repair): hashing this module's own file is
        # layout-independent (checkout or site-packages); no repo-root assumption.
        "module_sha256": _sha256_file(Path(__file__)),
        "inputs": {
            "box_provenance": provenance,
            "transition_pins": trans_pins,
            "dev_folds": list(DEV_FOLDS),
            "dev_cutoff": DEV_CUTOFF.isoformat(),
            "sampler_draws": sampler_draws,
            "bootstrap_draws": bootstrap_draws,
            "bootstrap_seed": BOOTSTRAP_SEED,
            "role_shrink_k": ROLE_SHRINK_K,
        },
        "step0_reproduction": {
            "pure39_dev_folds": pure39,
            "transition_screen_543_dev_folds": trans_screen,
            "published_543_screen_2024_26": PUBLISHED_543_SCREEN,
            "published_567_panel_2024_25": PUBLISHED_567_PANEL,
            "note": "STEP-0 baselines reproduced on 2021-22+2022-23 before the "
            "candidate was built; #567 dev-fold sampler appears as the paired "
            "sampler567_mean arm below (its deterministic control is the "
            "proportional170-family renorm), #543 transition shares above",
            "sampler567_slice_pinned": sampler_slice_summary
            | {
                "note": "pinned in-module (#654 N3): 40 evenly strided team-games per "
                "fold from the scored panel rows, 200 draws, seed 567, fold train "
                "sigma/OT rate; sim-mean vs deterministic renorm union MAE",
            },
        },
        "panel": {
            "basis": BASIS_HISTORICAL,
            "n_team_games_scored": len(scored),
            "n_games_scored": n_scored_games,
            "n_expected_regular_games": n_expected,
            "paired_coverage_fraction": coverage_fraction,
            "n_weeks": n_weeks,
            "outside_pool_positive_appearances": outside_pool,
            "arm_label_counts": dict(label_counts),
            "ledger_status_counts": dict(ledger_counts),
            "ledger_by_season_arm": ledger_by_season_arm,
            "sampler": sampler_stats
            | {
                "coverage80_unconditional_union_mean": (
                    math.fsum(sampler_cov["80"]) / len(sampler_cov["80"])
                    if sampler_cov["80"]
                    else None
                ),
                "coverage90_unconditional_union_mean": (
                    math.fsum(sampler_cov["90"]) / len(sampler_cov["90"])
                    if sampler_cov["90"]
                    else None
                ),
                "n_team_games_with_coverage": len(sampler_cov["80"]),
            },
        },
        "feasibility_by_arm": feas_by_arm,
        "pure39_gap_decomposition": gap_decomp,
        "scores": scores,
        "verified_support": support,
        "verified_play_start_brier": {
            "n": support["n_verified_play_scored"],
            "play_brier": None,
            "start_brier": None,
            "reason": "no verified-roster basis exists on the 2021-23 dev folds; "
            "proxy Brier below is diagnostic only and never a verified claim",
        },
        "proxy_diagnostic_by_fold": proxy_diag,
        "downstream": downstream,
        "safety_slices": slices,
        "verdict": verdict,
        "gold_silver_stress": {
            "status": "not_run",
            "reason": "exposed Gold 2023-25 / Silver 2025-26 are post-selection "
            "stress only; the dev-fold gate already withholds (verified support "
            "zero), and a stress run cannot change the verdict or be tuned on",
        },
        "limitations": [
            "historical proxy basis: candidate nonappearance mixes DNPs/inactives/reserves",
            "no verified pregame status weights exist on dev folds: proportional170/"
            "role543 collapse to workload fallback; concurrent-absence conditioning "
            "is therefore untestable on witnessed labels here",
            "downstream EI ratings are diagnostic-tier (tuning unverified, #637 audit)",
            "sampler567 mean uses 200 draws/team-game (seed 567); MC noise ~0.03s scale",
            "tier means expand from earlier folds' labels only (strictly pre-origin)",
            "transaction/alias clock gate and confirmed-starter rejection are "
            "exercised only in synthetic tests; the real dev run passes clocks=() "
            "because no verified transactions/status exist on these folds (#654 N4)",
            "workload39 is the common-pool comparator, not frozen #39; pure39 is "
            "the frozen #39 paired arm and strongest control (#654 B1)",
        ],
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    payload = (json.dumps(evidence, indent=2, sort_keys=True, allow_nan=False) + "\n").encode()
    with output.open("xb") as handle:
        handle.write(payload)
    evidence["output"] = str(output)
    evidence["output_sha256"] = hashlib.sha256(payload).hexdigest()
    return evidence


def _one_day() -> Any:
    from datetime import timedelta

    return timedelta(days=1)


def _safety_slices(
    scored: Sequence[ScoredTeamGame],
    rows: Sequence[CalibrationRow],
    baseline_by_row: Mapping[tuple[str, str, int], float],
) -> dict[str, Any]:
    """Candidate-minus-workload MAE by prespecified safety groups.

    Concurrent proxy absences use realized zeros and are a retrospective
    diagnostic slice only (never a feature); the other slices use only
    pre-origin features."""
    rows_by_tg: dict[tuple[str, str], list[CalibrationRow]] = defaultdict(list)
    for row in rows:
        rows_by_tg[(row.game_id, row.team_id)].append(row)
    game_mae = _game_maes(scored)
    meta = {tg.game_id: tg for tg in scored}

    def slice_delta(game_ids: Sequence[str]) -> dict[str, Any]:
        vals = [
            game_mae[g][ARM_CANDIDATE] - game_mae[g][ARM_WORKLOAD]
            for g in game_ids
            if ARM_CANDIDATE in game_mae.get(g, {}) and ARM_WORKLOAD in game_mae.get(g, {})
        ]
        if not vals:
            return {"n_games": 0, "delta_mae": None, "relative_harm_vs_workload": None}
        base = math.fsum(
            game_mae[g][ARM_WORKLOAD] for g in game_ids if ARM_WORKLOAD in game_mae.get(g, {})
        ) / len(vals)
        delta = math.fsum(vals) / len(vals)
        return {
            "n_games": len(vals),
            "delta_mae": delta,
            "relative_harm_vs_workload": (delta / base if base else None),
            "harm_over_2pct": bool(base and delta / base > SAFETY_MAX_REL_HARM),
        }

    groups: dict[str, list[str]] = {
        "concurrent_proxy_absences_ge2_diagnostic_only": [],
        "changed_team_present": [],
        "cold_present": [],
        "high_workload_top_baseline_ge30": [],
        "opening_early_season_lt5_team_games": [],
    }
    for tg in scored:
        grows = rows_by_tg.get((tg.game_id, tg.team_id), [])
        high_b = [
            r
            for r in grows
            if baseline_by_row.get((tg.game_id, tg.team_id, r.player_id), 0.0) >= 15.0
        ]
        concurrent = sum(1 for r in high_b if tg.actual.get(r.player_id, 0.0) <= 0)
        if concurrent >= 2:
            groups["concurrent_proxy_absences_ge2_diagnostic_only"].append(tg.game_id)
        if any(r.features.moved for r in grows):
            groups["changed_team_present"].append(tg.game_id)
        if any(r.features.cold for r in grows):
            groups["cold_present"].append(tg.game_id)
        if (
            grows
            and max(baseline_by_row.get((tg.game_id, tg.team_id, r.player_id), 0.0) for r in grows)
            >= 30.0
        ):
            groups["high_workload_top_baseline_ge30"].append(tg.game_id)
        if grows and min(r.features.team_games_considered for r in grows) < 5:
            groups["opening_early_season_lt5_team_games"].append(tg.game_id)
    _ = meta
    return {name: slice_delta(sorted(set(ids))) for name, ids in groups.items()} | {
        "note": "concurrent-absence slice is retrospective (uses realized zeros); "
        "all other slices use pre-origin features only"
    }


def _output_refusal_roots() -> tuple[Path, ...]:
    """Trees an evidence output must stay outside (layout-robust, #653/#654).

    (a) the current working directory tree, (b) the parent tree of the ``bil``
    package (``src/`` in a checkout, site-packages when pip-installed), and
    (c) the historical checkout repo root (``__file__`` parents[3]). Detection
    never assumes a checkout layout, so the guard fires identically installed.
    """
    import bil

    roots = [
        Path.cwd().resolve(),
        Path(bil.__file__).resolve().parent.parent,
        Path(__file__).resolve().parents[3],
    ]
    seen: list[Path] = []
    for root in roots:
        if root not in seen:
            seen.append(root)
    return tuple(seen)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="M12 availability evidence (#644)")
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--sampler-draws", type=int, default=DEFAULT_SAMPLER_DRAWS)
    parser.add_argument("--bootstrap-draws", type=int, default=BOOTSTRAP_DRAWS)
    args = parser.parse_args(argv)
    # Fail fast on output location before any input loading (#653 B0 pattern).
    resolved_output = args.output.resolve()
    for root in _output_refusal_roots():
        try:
            resolved_output.relative_to(root)
        except ValueError:
            continue
        raise SystemExit(f"output must stay outside the repository: {args.output}")
    if args.output.exists():
        raise FileExistsError(f"Refusing to overwrite existing evidence: {args.output}")
    out = run_evidence(
        data_root=args.data_root,
        output=args.output,
        sampler_draws=args.sampler_draws,
        bootstrap_draws=args.bootstrap_draws,
    )
    print(json.dumps({"output": out["output"], "output_sha256": out["output_sha256"]}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
