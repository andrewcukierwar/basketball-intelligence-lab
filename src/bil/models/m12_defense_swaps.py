"""Defensive component swaps into DARKO / EPM v2 plus optional corrections (#549).

Scheme (see ``docs/research/m12-defense-swaps-issue-549.md``): hold each
reference model's offense fixed and substitute another defense component
(xPM, ARC, or the BIL #548 defense) into both references. Substituted
defenses are recentered on a strictly-earlier training window (exposure-
weighted mean zero over train defender appearances, per fold). The primary
calibration applies the frozen M11 possession heads (shared context head
plus the reference arm's frozen development intercept, via
``bil.evaluation.m12_reference`` pins); a labelled sensitivity refits each
arm's intercept on the same training window. Two optional corrections to
the BIL defense are tested as separate labelled arms: the #486 playmaking
(matched-defender) evidence and the #487 lagged tracking evidence, each fit
only on strictly-earlier seasons and falling back to the uncorrected BIL
defense wherever the player has no known-at-origin evidence.

Player identity per the verified #346 contract: ``net = off + def`` exactly,
contexts/intercepts carried separately; possession prediction is
``base + sum(offense) - sum(defense)`` with ``d_impact``/``def_per100``
positive for better defense.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import resource
import sys
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bil.evaluation.m11_ratings import RatingSnapshot

FloatArray = NDArray[np.float64]
IntArray = NDArray[np.int64]
BoolArray = NDArray[np.bool_]

VERSION = "m12-defense-swaps-issue-549-v1"
EVIDENCE_LABEL = "retrospective_development_evidence_exposed_folds"
BOOTSTRAP_DRAWS = 10_000
BOOTSTRAP_SEED = 535
LINEUP_SIZE = 5
LOW_MINUTE_POSSESSIONS = 500
PLAYMAKING_GATE_PSEUDO = 2500.0  # #486 opening-day selected pseudo-exposure
ALPHA_GRID_REL = (1e-4, 1e-3, 1e-2, 1e-1)

REFERENCE_ARMS: tuple[str, ...] = ("darko_dpm", "epm_v2")
DONOR_ARMS: tuple[str, ...] = ("xpm", "arc", "bil")
CORRECTION_KINDS: tuple[str, ...] = ("playmaking_486", "tracking_487")
# (rate name, count column, per-100-possession denominator column) from the
# #486 remediation build; playmaking set per scripts/matchup_v2_validate.py.
PLAYMAKING_RATES: tuple[tuple[str, str, str], ...] = (
    ("assist_rate", "assists", "assists_pp"),
    ("potential_assist_rate", "potential_assists", "potential_assists_pp"),
    ("fta_rate", "fta", "fta_pp"),
    ("foul_rate", "fouls", "fouls_pp"),
    ("tov_rate", "tov", "tov_pp"),
)
PLAYMAKING_FEATURES: tuple[str, ...] = tuple(r[0] for r in PLAYMAKING_RATES)
TRACKING_FEATURES: tuple[str, ...] = (
    "contests_36",
    "deflections_36",
    "charges_36",
    "boxouts_36",
    "loose_balls_36",
)
CORRECTION_FEATURES: dict[str, tuple[str, ...]] = {
    "playmaking_486": PLAYMAKING_FEATURES,
    "tracking_487": TRACKING_FEATURES,
}
ARM_NAMES: tuple[str, ...] = (
    "base_darko",
    "darko_plus_xpm_def",
    "darko_plus_arc_def",
    "darko_plus_bil_def",
    "darko_plus_bil_def_playmaking_486",
    "darko_plus_bil_def_tracking_487",
    "base_epm",
    "epm_plus_xpm_def",
    "epm_plus_arc_def",
    "epm_plus_bil_def",
    "epm_plus_bil_def_playmaking_486",
    "epm_plus_bil_def_tracking_487",
)
PRIMARY_ARM_TESTS: tuple[str, ...] = ("darko_plus_bil_def", "epm_plus_bil_def")


def arm_family(arm: str) -> str:
    return "darko" if arm.startswith("darko") or arm == "base_darko" else "epm"


def base_arm_for(arm: str) -> str:
    return "base_darko" if arm_family(arm) == "darko" else "base_epm"


# --- recentering ---------------------------------------------------------------


def exposure_weighted_center(values: FloatArray, weights: FloatArray) -> float:
    """Weighted mean of ``values``; zero total weight yields center 0."""
    values = np.asarray(values, dtype=np.float64)
    weights = np.asarray(weights, dtype=np.float64)
    if values.shape != weights.shape:
        raise ValueError("center values/weights misaligned")
    if np.any(weights < 0) or not np.isfinite(weights).all():
        raise ValueError("center weights must be finite and nonnegative")
    total = float(weights.sum())
    if total <= 0:
        return 0.0
    finite = np.isfinite(values)
    if not bool(finite[weights > 0].all()):
        raise ValueError("positive-weight values must be finite")
    return float(np.sum(np.where(finite, weights * values, 0.0)) / total)


def recentered_defense_signal(raw: FloatArray, present: BoolArray, center: float) -> FloatArray:
    """``-sum(raw - center)`` per possession; NaN where any defender unsupported."""
    raw = np.asarray(raw, dtype=np.float64)
    present = np.asarray(present, dtype=bool)
    if raw.shape != present.shape or raw.ndim != 2 or raw.shape[1] != LINEUP_SIZE:
        raise ValueError("raw defense matrix must be (n, 5)")
    signal = -np.where(present, raw - float(center), 0.0).sum(axis=1)
    signal[~present.all(axis=1)] = np.nan
    return signal


def defense_signal_from_sums(
    raw_sum_present: FloatArray, n_present: IntArray, center: float
) -> FloatArray:
    """Recentered signal from stored present-only sums; NaN unless all 5 present."""
    signal = -(np.asarray(raw_sum_present, dtype=np.float64) - LINEUP_SIZE * float(center))
    out = np.array(signal, dtype=np.float64)
    out[np.asarray(n_present) != LINEUP_SIZE] = np.nan
    return out


def swap_prediction(
    base: FloatArray, offense_signal: FloatArray, defense_signal: FloatArray
) -> FloatArray:
    """Swapped prediction ``base + offense + defense`` (offense held fixed)."""
    base = np.asarray(base, dtype=np.float64)
    offense_signal = np.asarray(offense_signal, dtype=np.float64)
    defense_signal = np.asarray(defense_signal, dtype=np.float64)
    if not (base.shape == offense_signal.shape == defense_signal.shape):
        raise ValueError("swap components misaligned")
    return base + offense_signal + defense_signal


# --- paired bootstrap (level-free primary, calibrated MSE reported) ------------


@dataclass(frozen=True)
class PairedDelta:
    delta_var_mse: float | None
    ci_var_week: tuple[float, float] | None
    p_improvement_var: float | None
    delta_mse: float | None
    ci_mse_week: tuple[float, float] | None
    n: int
    weeks: int


def _reindex_codes(codes: NDArray[np.int64]) -> NDArray[np.int64]:
    _, inverse = np.unique(codes, return_inverse=True)
    return np.asarray(inverse, dtype=np.int64).ravel()


def paired_bootstrap(
    y: FloatArray,
    model: FloatArray,
    reference: FloatArray,
    week_codes: NDArray[np.int64],
    *,
    draws: int = BOOTSTRAP_DRAWS,
    seed: int = BOOTSTRAP_SEED,
) -> PairedDelta:
    """Week-cluster paired MSE / level-free (var_mse) deltas, model minus reference.

    ``p_improvement_var`` is the bootstrap share of level-free deltas at or
    above zero (plus-one corrected): small values favour ``model``.
    """
    y = np.asarray(y, dtype=np.float64)
    model = np.asarray(model, dtype=np.float64)
    reference = np.asarray(reference, dtype=np.float64)
    codes = _reindex_codes(np.asarray(week_codes, dtype=np.int64))
    if not (y.shape == model.shape == reference.shape == codes.shape) or y.ndim != 1:
        raise ValueError("paired bootstrap arrays misaligned")
    if y.size == 0:
        return PairedDelta(None, None, None, None, None, 0, 0)
    if not (np.isfinite(y).all() and np.isfinite(model).all() and np.isfinite(reference).all()):
        raise ValueError("paired bootstrap needs finite arrays (restrict to the common panel)")
    a, b = y - model, y - reference
    weights = (a**2 - b**2, a, b)
    size = int(np.max(codes)) + 1
    sums = [np.bincount(codes, weights=w, minlength=size) for w in weights]
    counts = np.bincount(codes, minlength=size).astype(np.float64)

    def stats(n: Any, d: Any, ea: Any, eb: Any) -> tuple[Any, Any]:
        mse = d / n
        var = mse - (ea / n) ** 2 + (eb / n) ** 2
        return mse, var

    point_mse, point_var = stats(float(y.size), *(float(w.sum()) for w in weights))
    rng = np.random.default_rng(seed)
    pick = rng.integers(0, size, size=(draws, size))
    boot_n = counts[pick].sum(axis=1)
    boot_sums = [s[pick].sum(axis=1) for s in sums]
    boot_mse, boot_var = stats(boot_n, boot_sums[0], boot_sums[1], boot_sums[2])
    ci_var = tuple(float(v) for v in np.percentile(boot_var, [2.5, 97.5]))
    ci_mse = tuple(float(v) for v in np.percentile(boot_mse, [2.5, 97.5]))
    p_improve = float((np.count_nonzero(boot_var >= 0) + 1) / (draws + 1))
    return PairedDelta(
        delta_var_mse=float(point_var),
        ci_var_week=(ci_var[0], ci_var[1]),
        p_improvement_var=p_improve,
        delta_mse=float(point_mse),
        ci_mse_week=(ci_mse[0], ci_mse[1]),
        n=int(y.size),
        weeks=size,
    )


def holm_adjust(pvalues: Mapping[str, float], *, alpha: float = 0.05) -> dict[str, dict[str, Any]]:
    """Holm step-down adjusted p-values and rejection flags at ``alpha``."""
    items = sorted(pvalues.items(), key=lambda kv: kv[1])
    m = len(items)
    out: dict[str, dict[str, Any]] = {}
    running = 0.0
    for rank, (name, p) in enumerate(items):
        if not (0.0 <= float(p) <= 1.0):
            raise ValueError(f"{name}: p-value out of range")
        adjusted = min(1.0, max(running, (m - rank) * float(p)))
        running = adjusted
        out[name] = {"p": float(p), "p_holm": adjusted, "reject": bool(adjusted <= alpha)}
    return out


def verdict_for_swap(
    *,
    pooled_delta_var: float | None,
    pooled_ci_var: tuple[float, float] | None,
    pooled_delta_mse_primary: float | None,
    per_season_delta_var: Mapping[int, float | None],
    low_minute_delta_var: float | None,
    low_minute_ci_var: tuple[float, float] | None,
    holm_reject: bool | None = None,
) -> str:
    """Falsification rule: level-free gain must be stable and harm-free."""
    if pooled_delta_var is None or pooled_ci_var is None:
        return "retain_base_insufficient_coverage"
    if low_minute_ci_var is not None and low_minute_ci_var[0] > 0:
        return "retain_base_subgroup_harm_low_minute"
    _ = low_minute_delta_var
    season_values = [v for v in per_season_delta_var.values() if v is not None]
    if pooled_delta_var < 0 and any(v > 0 for v in season_values):
        return "retain_base_unstable_gain_mixed_seasons"
    if pooled_delta_var >= 0 or pooled_ci_var[1] >= 0:
        if (
            pooled_delta_mse_primary is not None
            and pooled_delta_mse_primary < 0
            and pooled_ci_var[1] >= 0
        ):
            return "retain_base_level_shift_only_no_level_free_gain"
        return "retain_base_no_supported_level_free_gain"
    if holm_reject is False:
        return "retain_base_not_holm_significant_primary_family"
    return "supported_gain_development_evidence"


# --- snapshot / BIL extraction ---------------------------------------------------


def snapshot_values(
    snapshot: RatingSnapshot, player_ids: NDArray[np.int64], side: int
) -> tuple[FloatArray, BoolArray]:
    """Per-slot raw component values (offense side 0 / defense side 1); NaN if absent."""
    if side not in (0, 1):
        raise ValueError("side must be 0 (offense) or 1 (defense)")
    ids = np.asarray(player_ids, dtype=np.int64)
    ratings = snapshot.o_impact if side == 0 else snapshot.d_impact
    values = np.full(ids.shape, np.nan, dtype=np.float64)
    present = np.zeros(ids.shape, dtype=bool)
    if snapshot.player_id.size:
        idx = np.searchsorted(snapshot.player_id, ids)
        present = idx < snapshot.player_id.size
        clipped = np.minimum(idx, snapshot.player_id.size - 1)
        present[present] = snapshot.player_id[idx[present]] == ids[present]
        values[present] = ratings[clipped[present]]
    return values, present


@dataclass(frozen=True)
class BilDay:
    player_id: IntArray
    off_per100: FloatArray
    def_per100: FloatArray


BIL_REQUIRED_COLUMNS = (
    "player_id",
    "origin_date",
    "season_start_year",
    "off_per100",
    "def_per100",
    "net_per100",
    "residual_fit_through",
    "fold_label",
)
# SHA-256 of the cached #548 ratings CSV (records receipt in the #548 evidence).
EXPECTED_BIL_RATINGS_SHA256 = "7cdfb3f46bdbc38cce1037fa72196ba3d3029b5a03c24b8f68b00311dfa06de6"


def read_bil_ratings(
    path: Path, *, expected_sha256: str | None = EXPECTED_BIL_RATINGS_SHA256
) -> tuple[dict[tuple[int, date], BilDay], dict[str, Any]]:
    """Load the #548 ratings CSV keyed by (season, origin).

    Verifies the pinned CSV SHA-256 (unless ``expected_sha256=None`` is passed
    explicitly, as synthetic fixtures do), ``net = off+def`` per row, and
    ``residual_fit_through < origin_date`` per row (the #548 weekly-checkpoint
    clock: no rating may use outcomes from its own origin date).
    """
    file_sha256 = hashlib.sha256(path.read_bytes()).hexdigest()
    if expected_sha256 is not None and file_sha256 != expected_sha256:
        raise ValueError(f"BIL ratings SHA-256 mismatch: {file_sha256} != pinned {expected_sha256}")
    grouped: dict[tuple[int, date], list[tuple[int, float, float]]] = {}
    folds: dict[str, int] = {}
    rows = 0
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        missing = [c for c in BIL_REQUIRED_COLUMNS if c not in (reader.fieldnames or [])]
        if missing:
            raise ValueError(f"BIL ratings missing columns {missing}")
        for row in reader:
            rows += 1
            season = int(row["season_start_year"])
            origin = date.fromisoformat(row["origin_date"])
            off_v, def_v, net_v = (
                float(row["off_per100"]),
                float(row["def_per100"]),
                float(row["net_per100"]),
            )
            if abs(net_v - (off_v + def_v)) > 2.5e-6:
                raise ValueError(f"BIL row violates net=off+def at {season}/{origin}")
            fit_through = date.fromisoformat(row["residual_fit_through"])
            if not fit_through < origin:
                raise ValueError(
                    f"BIL row violates residual_fit_through < origin_date "
                    f"at {season}/{origin} (fit_through={fit_through})"
                )
            label = str(row["fold_label"])
            folds[label] = folds.get(label, 0) + 1
            grouped.setdefault((season, origin), []).append((int(row["player_id"]), off_v, def_v))
    days: dict[tuple[int, date], BilDay] = {}
    for key, entries in grouped.items():
        entries_sorted = sorted(entries)
        ids = [e[0] for e in entries_sorted]
        if len(set(ids)) != len(ids):
            raise ValueError(f"BIL duplicate players on {key}")
        days[key] = BilDay(
            player_id=np.array(ids, dtype=np.int64),
            off_per100=np.array([e[1] for e in entries_sorted], dtype=np.float64),
            def_per100=np.array([e[2] for e in entries_sorted], dtype=np.float64),
        )
    audit = {
        "rows": rows,
        "origins": len(days),
        "fold_rows": folds,
        "seasons": sorted({season for season, _ in days}),
        "sha256": file_sha256,
        "sha256_pinned": expected_sha256 is not None,
    }
    return days, audit


def bil_values(
    day: BilDay | None, player_ids: NDArray[np.int64], side: int
) -> tuple[FloatArray, BoolArray]:
    """BIL off (side 0) / def (side 1) values per slot; all-missing for a ``None`` day."""
    ids = np.asarray(player_ids, dtype=np.int64)
    values = np.full(ids.shape, np.nan, dtype=np.float64)
    present = np.zeros(ids.shape, dtype=bool)
    if day is None or day.player_id.size == 0:
        return values, present
    ratings = day.off_per100 if side == 0 else day.def_per100
    idx = np.searchsorted(day.player_id, ids)
    present = idx < day.player_id.size
    clipped = np.minimum(idx, day.player_id.size - 1)
    present[present] = day.player_id[idx[present]] == ids[present]
    values[present] = ratings[clipped[present]]
    return values, present


# --- #486 trailing playmaking features (known-at-origin) ------------------------


@dataclass(frozen=True)
class MatchupGameRows:
    player_id: IntArray
    day_ord: IntArray
    counts: dict[str, FloatArray]  # numerator/denominator columns incl. partial_possessions


class TrailingPlaymakingIndex:
    """Cumulative defender-game counts supporting trailing-365-day rate queries."""

    def __init__(self, rows: MatchupGameRows) -> None:
        needed = sorted({c for _, num, den in PLAYMAKING_RATES for c in (num, den)})
        needed.append("partial_possessions")
        for col in needed:
            if col not in rows.counts:
                raise ValueError(f"matchup rows missing count column {col}")
        order = np.lexsort((rows.day_ord, rows.player_id))
        self._players = rows.player_id[order]
        self._days = rows.day_ord[order]
        # Missing counts contribute zero (the #486 builder's fillna(0) rule);
        # without this a single NaN poisons every later cumulative sum.
        self._cumsums = {c: np.cumsum(np.nan_to_num(rows.counts[c][order])) for c in needed}
        uniq, starts = np.unique(self._players, return_index=True)
        self._starts: dict[int, int] = {int(p): int(s) for p, s in zip(uniq, starts, strict=True)}
        bounds = list(starts) + [len(self._players)]
        self._ends: dict[int, int] = {
            int(p): int(bounds[i + 1]) for i, p in enumerate(uniq.tolist())
        }

    def query(
        self, players: NDArray[np.int64], qdays: NDArray[np.int64]
    ) -> tuple[FloatArray, FloatArray]:
        """Rates/exposures over ``[origin-365, origin)`` per (player, date) query."""
        players = np.asarray(players, dtype=np.int64).ravel()
        qdays = np.asarray(qdays, dtype=np.int64).ravel()
        if players.shape != qdays.shape:
            raise ValueError("playmaking queries misaligned")
        rates = np.full((players.size, len(PLAYMAKING_RATES)), np.nan, dtype=np.float64)
        exposure = np.zeros(players.size, dtype=np.float64)
        for i, (pid, qday) in enumerate(zip(players.tolist(), qdays.tolist(), strict=True)):
            lo_day = self._starts.get(pid)
            if lo_day is None:
                continue
            hi_day = self._ends[pid]
            days = self._days[lo_day:hi_day]
            hi = lo_day + int(np.searchsorted(days, qday, side="left"))
            lo = lo_day + int(np.searchsorted(days, qday - 365, side="left"))

            def window(col: str) -> float:
                cum = self._cumsums[col]
                top = float(cum[hi - 1]) if hi > 0 else 0.0
                bottom = float(cum[lo - 1]) if lo > 0 else 0.0
                return top - bottom

            exposure[i] = window("partial_possessions")
            for j, (_, num, den) in enumerate(PLAYMAKING_RATES):
                den_v = window(den)
                if den_v > 0:
                    rates[i, j] = 100.0 * window(num) / den_v
        return rates, exposure


def trailing_playmaking_features(
    rows: MatchupGameRows, query_players: NDArray[np.int64], query_days_ord: NDArray[np.int64]
) -> tuple[FloatArray, FloatArray]:
    """Strictly-earlier trailing-365-day playmaking rates (see index docstring)."""
    return TrailingPlaymakingIndex(rows).query(query_players, query_days_ord)


# --- correction fitting ----------------------------------------------------------


def exposure_gate(exposure: FloatArray, pseudo: float = PLAYMAKING_GATE_PSEUDO) -> FloatArray:
    """#486 exposure gate: correction scales by ``exposure/(exposure+pseudo)``."""
    if not np.isfinite(pseudo) or pseudo <= 0:
        raise ValueError("pseudo-exposure must be positive and finite")
    exp = np.where(np.isfinite(exposure) & (exposure > 0), exposure, 0.0)
    return exp / (exp + pseudo)


def fit_standardization(values: FloatArray) -> tuple[FloatArray, FloatArray]:
    """Train-only column means/SDs (NaN-aware); zero SDs become 1."""
    values = np.asarray(values, dtype=np.float64)
    if values.ndim != 2 or values.shape[0] == 0:
        raise ValueError("standardization needs a non-empty 2D matrix")
    with np.errstate(all="ignore"):
        mean = np.nanmean(values, axis=0)
        sd = np.nanstd(values, axis=0)
    mean = np.where(np.isfinite(mean), mean, 0.0)
    sd = np.where(np.isfinite(sd) & (sd > 0), sd, 1.0)
    return np.asarray(mean, dtype=np.float64), np.asarray(sd, dtype=np.float64)


def standardize(values: FloatArray, mean: FloatArray, sd: FloatArray) -> FloatArray:
    """Standardize with missing entries imputed to the train mean (z = 0)."""
    z = (np.asarray(values, dtype=np.float64) - mean) / sd
    return np.where(np.isfinite(z), z, 0.0)


def ridge_solve(design: FloatArray, target: FloatArray, alpha: float) -> FloatArray:
    """Closed-form ridge ``(X'X + alpha I)^-1 X'r`` (no intercept)."""
    x = np.asarray(design, dtype=np.float64)
    r = np.asarray(target, dtype=np.float64)
    if x.ndim != 2 or x.shape[0] != r.shape[0] or r.ndim != 1:
        raise ValueError("ridge design/target misaligned")
    gram = x.T @ x
    return np.asarray(np.linalg.solve(gram + float(alpha) * np.eye(x.shape[1]), x.T @ r))


def select_alpha_chronological(
    design: FloatArray, target: FloatArray, day_ord: NDArray[np.int64]
) -> float:
    """Pick alpha from a relative grid on an inner chronological train split.

    The inner fit half defines the unpenalised intercept (its own design and
    target means); validation rows are centred by those fit-half means, so
    alpha selection never sees validation outcomes through the centering.
    """
    x = np.asarray(design, dtype=np.float64)
    r = np.asarray(target, dtype=np.float64)
    days = np.asarray(day_ord, dtype=np.int64)
    unique_days = np.unique(days)
    mid = float(ALPHA_GRID_REL[len(ALPHA_GRID_REL) // 2])
    if unique_days.size < 2:
        return mid
    cut = int(unique_days[unique_days.size // 2])
    fit_mask, val_mask = days < cut, days >= cut
    if not fit_mask.any() or not val_mask.any():
        return mid
    x_mean = x[fit_mask].mean(axis=0)
    r_mean = float(r[fit_mask].mean())
    x_fit = x[fit_mask] - x_mean
    gram = x_fit.T @ x_fit
    scale = float(np.mean(np.diag(gram))) if gram.size else 1.0
    if not np.isfinite(scale) or scale <= 0:
        scale = 1.0
    best_alpha, best_mse = float(ALPHA_GRID_REL[0] * scale), np.inf
    for rel in ALPHA_GRID_REL:
        alpha = float(rel * scale)
        beta = ridge_solve(x_fit, r[fit_mask] - r_mean, alpha)
        pred_val = r_mean + (x[val_mask] - x_mean) @ beta
        mse = float(np.mean((r[val_mask] - pred_val) ** 2))
        if mse < best_mse:
            best_alpha, best_mse = alpha, mse
    return best_alpha


def fit_correction_ridge(
    design: FloatArray, resid: FloatArray, day_ord: NDArray[np.int64]
) -> tuple[FloatArray, float, FloatArray, float]:
    """Ridge with an unpenalised intercept, centred on the training window.

    Returns ``(beta, alpha, design_mean, resid_mean)``.  The fit is
    ``resid_mean + (design - design_mean) @ beta`` on centred rows; the
    intercept absorbs the train residual level so beta carries only
    player-difference signal (the #604 B1 repair).
    """
    x = np.asarray(design, dtype=np.float64)
    r = np.asarray(resid, dtype=np.float64)
    if x.ndim != 2 or x.shape[0] != r.shape[0] or x.shape[0] == 0:
        raise ValueError("correction ridge design/resid misaligned")
    design_mean = x.mean(axis=0)
    resid_mean = float(r.mean())
    alpha = select_alpha_chronological(x, r, day_ord)
    beta = ridge_solve(x - design_mean, r - resid_mean, alpha)
    return beta, float(alpha), np.asarray(design_mean, dtype=np.float64), resid_mean


@dataclass(frozen=True)
class CorrectionFit:
    beta: FloatArray
    mean: FloatArray
    sd: FloatArray
    alpha: float
    train_n: int
    features: tuple[str, ...]
    design_mean: FloatArray = field(default_factory=lambda: np.zeros(0, dtype=np.float64))
    resid_mean: float = 0.0


def correction_design(
    sums_filled: FloatArray,
    missing_gate: FloatArray,
    gate_sum: FloatArray,
    mean: FloatArray,
    sd: FloatArray,
) -> FloatArray:
    """Per-possession ``-sum_def gate*z`` rows from stored gate aggregates.

    ``sums_filled`` holds ``sum gate*x`` with missing ``x`` as 0,
    ``missing_gate`` holds ``sum gate`` over missing-``x`` defenders and
    ``gate_sum`` over all defenders; missing ``x`` imputes at the train mean.
    """
    filled = np.asarray(sums_filled, dtype=np.float64) + np.asarray(missing_gate) * mean
    z_sums = (filled - np.asarray(gate_sum)[:, None] * mean) / sd
    return -z_sums


def correction_term(
    sums_filled: FloatArray,
    missing_gate: FloatArray,
    gate_sum: FloatArray,
    mean: FloatArray,
    sd: FloatArray,
    beta: FloatArray,
    design_mean: FloatArray | None = None,
    resid_mean: float = 0.0,
) -> FloatArray:
    """Negated fitted correction, subtracted from the defense signal when applied.

    The fitted value is ``resid_mean + (design_row - design_mean) @ beta``
    (unpenalised intercept from the training window; see
    ``fit_correction_ridge``).  With zero gates the player-varying part is
    zero, leaving only that constant level term.
    """
    design = correction_design(sums_filled, missing_gate, gate_sum, mean, sd)
    if design_mean is None:
        design_mean = np.zeros(design.shape[1], dtype=np.float64)
    fitted = float(resid_mean) + (design - np.asarray(design_mean, dtype=np.float64)) @ beta
    return -fitted


# --- real-data orchestration (lazy heavier imports; FS-free module import) ------


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _ordinals(values: Sequence[Any]) -> NDArray[np.int64]:
    out = np.empty(len(values), dtype=np.int64)
    for i, v in enumerate(values):
        out[i] = v.toordinal() if isinstance(v, date) else int(v)
    return out


def _freeze_payload() -> dict[str, Any]:
    from bil.evaluation import m11_final

    path = m11_final.FREEZE
    if not path.is_file():
        path = Path.cwd() / "docs" / "research" / "m11-final-freeze.json"
    payload: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return payload


def _load_adapters(data: Path, seasons: Sequence[int]) -> dict[str, Any]:
    from bil.evaluation import m11_final
    from bil.evaluation.m11_inputs import load_rating_adapter

    frozen = _freeze_payload()
    sources = m11_final.canonical(data, frozen)
    replay = m11_final._path(data, "cache") / "replay.duckdb"
    wanted = ("darko_dpm", "epm_v2", "xpm", "arc")
    with m11_final.loaders(data, frozen):
        return {
            name: load_rating_adapter(
                name, data, replay, list(seasons), canonical=sources.get(name)
            )
            for name in wanted
        }


def _load_matchup_rows(root: Path, seasons: Sequence[int]) -> MatchupGameRows | None:
    if not root.is_dir():
        return None
    import duckdb

    needed = sorted({c for _, num, den in PLAYMAKING_RATES for c in (num, den)})
    cols = ["player_id", "game_date", "partial_possessions", *needed]
    players: list[NDArray[np.int64]] = []
    days: list[NDArray[np.int64]] = []
    counts: dict[str, list[FloatArray]] = {c: [] for c in cols[2:]}
    for season in seasons:
        path = root / f"{season}.parquet"
        if not path.is_file():
            continue
        with duckdb.connect() as db:
            frame = db.execute(
                f"SELECT {', '.join(cols)} FROM read_parquet(?)", [str(path)]
            ).fetchdf()
        players.append(frame["player_id"].to_numpy(dtype=np.int64))
        days.append(_ordinals(frame["game_date"].tolist()))
        for col in cols[2:]:
            counts[col].append(np.nan_to_num(frame[col].to_numpy(dtype=np.float64)))
    if not players:
        return None
    return MatchupGameRows(
        player_id=np.concatenate(players),
        day_ord=np.concatenate(days),
        counts={c: np.concatenate(v) for c, v in counts.items()},
    )


def _load_lagged(
    root: Path, seasons: Sequence[int]
) -> dict[int, tuple[IntArray, FloatArray]] | None:
    """Per target-season (player ids, tracking matrix); source season must precede."""
    if not root.is_dir():
        return None
    import duckdb

    out: dict[int, tuple[IntArray, FloatArray]] = {}
    for season in seasons:
        path = root / f"lagged_{season}.parquet"
        if not path.is_file():
            continue
        with duckdb.connect() as db:
            cols_sql = ", ".join(TRACKING_FEATURES)
            frame = db.execute(
                f"SELECT player_id, source_season, target_season, {cols_sql} "
                "FROM read_parquet(?) WHERE source_season < target_season",
                [str(path)],
            ).fetchdf()
        if frame.empty:
            continue
        if set(frame["target_season"].unique().tolist()) != {int(season)}:
            raise ValueError(f"lagged build {path}: unexpected target seasons")
        order = np.argsort(frame["player_id"].to_numpy(dtype=np.int64))
        out[int(season)] = (
            frame["player_id"].to_numpy(dtype=np.int64)[order],
            frame[list(TRACKING_FEATURES)].to_numpy(dtype=np.float64)[order],
        )
    return out or None


def train_window_mask(
    season_arr: NDArray[np.int64],
    playoff_arr: BoolArray,
    available_seasons: Sequence[int],
    eval_season: int,
) -> BoolArray:
    """Regular possessions in ``available_seasons`` strictly before ``eval_season``."""
    seasons_ok = [int(s) for s in available_seasons if int(s) < int(eval_season)]
    return (~np.asarray(playoff_arr, dtype=bool)) & np.isin(np.asarray(season_arr), seasons_ok)


def donor_train_center(
    sum_present: FloatArray, n_present: IntArray, mask: BoolArray
) -> tuple[float, dict[str, Any]]:
    """Exposure-weighted donor center over masked (train) appearances only."""
    mask = np.asarray(mask, dtype=bool)
    total = float(np.asarray(sum_present, dtype=np.float64)[mask].sum())
    count = float(np.asarray(n_present, dtype=np.int64)[mask].sum())
    appearances = int(mask.sum()) * LINEUP_SIZE
    center = total / count if count > 0 else 0.0
    return center, {
        "center": center,
        "train_appearances_supported": int(count),
        "train_appearances_total": appearances,
        "support_frac": count / appearances if appearances else 0.0,
    }


def _metric_block(y: FloatArray, pred: FloatArray) -> dict[str, Any]:
    err = y - pred
    if err.size == 0:
        return {"mse": None, "mean_error": None, "var_mse": None, "n": 0}
    mean_err = float(np.mean(err))
    mse = float(np.mean(err**2))
    return {"mse": mse, "mean_error": mean_err, "var_mse": mse - mean_err**2, "n": int(err.size)}


def _point_var_delta(y: FloatArray, model: FloatArray, reference: FloatArray) -> float | None:
    """Point level-free delta (var_mse difference) without an interval."""
    if y.size == 0:
        return None
    a, b = y - model, y - reference
    return float(np.mean(a**2) - np.mean(a) ** 2 - (np.mean(b**2) - np.mean(b) ** 2))


def _slot_sums(gate: FloatArray, values: FloatArray, inverse: NDArray[np.int64]) -> FloatArray:
    return np.asarray((values * gate[:, None])[inverse].sum(axis=1), dtype=np.float64)


def run_evidence(
    *,
    data_root: Path,
    bil_ratings_path: Path,
    benchmark_manifest: Path,
    matchups_root: Path,
    lagged_root: Path,
    eval_seasons: Sequence[int] = (2023, 2024, 2025),
    bootstrap_draws: int = BOOTSTRAP_DRAWS,
) -> dict[str, Any]:
    """Full pinned replay. Returns the evidence dict (caller writes it)."""
    from tempfile import TemporaryDirectory

    from bil.evaluation import m11_final
    from bil.evaluation.m11_inputs import archived_inputs, load_rows
    from bil.evaluation.m11_ratings import HeldRatings, checked_snapshot
    from bil.evaluation.m12_reference import context_head
    from bil.models.rapm.multiseason import week_clusters

    started = time.perf_counter()
    eval_seasons = tuple(int(s) for s in eval_seasons)
    load_seasons = sorted({2021, 2022, *eval_seasons})
    bil_days, bil_audit = read_bil_ratings(bil_ratings_path)
    bil_seasons = sorted({s for s, _ in bil_days})
    head, context_payload = context_head()
    manifest = json.loads(benchmark_manifest.read_text(encoding="utf-8"))
    dev_intercepts: dict[str, float] = {
        k: float(v) for k, v in manifest["development_intercepts"].items()
    }
    adapters = _load_adapters(data_root, load_seasons)
    with TemporaryDirectory(prefix="m12-defense-swaps-rows-") as tmp:
        rows = load_rows(data_root / "processed", load_seasons, Path(tmp))

    n_rows = len(rows)
    season_arr = np.asarray(rows.season, dtype=np.int64)
    day_arr = np.asarray(rows.day, dtype=np.int64)
    playoff_arr = np.asarray(rows.playoff, dtype=bool)
    y_arr = np.asarray(rows.y, dtype=np.float64)
    ctx_arr = head.level + rows.context @ head.gamma
    off_ids_all = np.asarray(rows.offense, dtype=np.int64)
    def_ids_all = np.asarray(rows.defense, dtype=np.int64)

    _, captures = archived_inputs(data_root, m11_final._path(data_root, "baseline"))
    reg_selected_by_season: dict[int, IntArray] = {}

    def _match_regular(label: str, seasons: Sequence[int]) -> IntArray:
        capture = captures[label]
        keys = list(
            zip(capture["game_id"].tolist(), capture["possession_seq"].tolist(), strict=True)
        )
        mask = np.isin(season_arr, list(seasons)) & ~playoff_arr
        base_idx = np.flatnonzero(mask)
        source = [(rows.game_ids[rows.game[i]], int(rows.possession_seq[i])) for i in base_idx]
        lookup = {key: pos for pos, key in enumerate(source)}
        if len(lookup) != len(source):
            raise ValueError("duplicate possession keys in rows")
        try:
            positions = np.array([lookup[key] for key in keys], dtype=np.int64)
        except KeyError as exc:  # pragma: no cover - pinned inputs
            raise ValueError(f"{label}: capture key missing from rows") from exc
        selected = base_idx[positions]
        np.testing.assert_allclose(y_arr[selected], capture["y"], atol=1e-9, rtol=0)
        return selected

    gold_sel = _match_regular(m11_final.GOLD, (2023, 2024))
    for season in (2023, 2024):
        reg_selected_by_season[season] = gold_sel[season_arr[gold_sel] == season]
    if 2025 in eval_seasons:
        reg_selected_by_season[2025] = _match_regular(m11_final.SILVER, (2025,))

    matchup_rows = _load_matchup_rows(matchups_root, load_seasons)
    playmaking_index = TrailingPlaymakingIndex(matchup_rows) if matchup_rows is not None else None
    lagged = _load_lagged(lagged_root, sorted({2022, *eval_seasons}))

    # Cumulative prior possessions (loaded window) for the low-minute slice.
    all_player_ids = np.unique(np.concatenate([off_ids_all.ravel(), def_ids_all.ravel()]))
    def_pos_all = np.searchsorted(all_player_ids, def_ids_all.ravel()).reshape(n_rows, 5)
    off_pos_all = np.searchsorted(all_player_ids, off_ids_all.ravel()).reshape(n_rows, 5)
    cum_counts = np.zeros(all_player_ids.size, dtype=np.int64)
    min_def_cum = np.zeros(n_rows, dtype=np.int64)
    order_days = np.argsort(day_arr, kind="stable")
    sorted_days = day_arr[order_days]
    uniq_days, starts = np.unique(sorted_days, return_index=True)
    for gi, day_ord in enumerate(uniq_days.tolist()):
        lo = int(starts[gi])
        hi = int(starts[gi + 1]) if gi + 1 < len(starts) else len(order_days)
        day_rows = order_days[lo:hi]
        min_def_cum[day_rows] = np.min(cum_counts[def_pos_all[day_rows]], axis=1)
        flat = np.concatenate([off_pos_all[day_rows].ravel(), def_pos_all[day_rows].ravel()])
        cum_counts += np.bincount(flat, minlength=all_player_ids.size)

    ref_off_sig: dict[str, FloatArray] = {n: np.full(n_rows, np.nan) for n in REFERENCE_ARMS}
    ref_def_sig: dict[str, FloatArray] = {n: np.full(n_rows, np.nan) for n in REFERENCE_ARMS}
    ref_off_ok: dict[str, BoolArray] = {n: np.zeros(n_rows, dtype=bool) for n in REFERENCE_ARMS}
    ref_def_ok: dict[str, BoolArray] = {n: np.zeros(n_rows, dtype=bool) for n in REFERENCE_ARMS}
    # M11 matched-view signals (missing players contribute 0) for the sanity check.
    ref_off_sig_m11: dict[str, FloatArray] = {n: np.zeros(n_rows) for n in REFERENCE_ARMS}
    ref_def_sig_m11: dict[str, FloatArray] = {n: np.zeros(n_rows) for n in REFERENCE_ARMS}
    donor_sum: dict[str, FloatArray] = {n: np.zeros(n_rows) for n in DONOR_ARMS}
    donor_npresent: dict[str, IntArray] = {n: np.zeros(n_rows, dtype=np.int64) for n in DONOR_ARMS}
    bil_off_sig = np.full(n_rows, np.nan)
    bil_off_ok = np.zeros(n_rows, dtype=bool)
    corr_sums: dict[str, FloatArray] = {
        k: np.zeros((n_rows, len(CORRECTION_FEATURES[k]))) for k in CORRECTION_KINDS
    }
    corr_miss: dict[str, FloatArray] = {
        k: np.zeros((n_rows, len(CORRECTION_FEATURES[k]))) for k in CORRECTION_KINDS
    }
    corr_gate_sum: dict[str, FloatArray] = {k: np.zeros(n_rows) for k in CORRECTION_KINDS}
    corr_supported_frac: dict[str, FloatArray] = {k: np.zeros(n_rows) for k in CORRECTION_KINDS}

    checkpoints: dict[int, date] = {}
    for season in load_seasons:
        reg_days = day_arr[(season_arr == season) & ~playoff_arr]
        if reg_days.size:
            checkpoints[season] = date.fromordinal(int(reg_days.max()))

    def _day_groups(indices: IntArray) -> list[tuple[int, IntArray]]:
        if indices.size == 0:
            return []
        order = np.argsort(day_arr[indices], kind="stable")
        sorted_idx = indices[order]
        uniq, st = np.unique(day_arr[sorted_idx], return_index=True)
        groups: list[tuple[int, IntArray]] = []
        ends = list(st[1:]) + [len(sorted_idx)]
        for gi, dord in enumerate(uniq.tolist()):
            groups.append((int(dord), sorted_idx[int(st[gi]) : ends[gi]]))
        return groups

    def _fill_corrections(season: int, day: date, group: IntArray) -> None:
        def_ids = def_ids_all[group]
        unique_players, inverse = np.unique(def_ids, return_inverse=True)
        inverse = inverse.reshape(def_ids.shape)
        ones = np.ones((unique_players.size, 1), dtype=np.float64)
        if playmaking_index is not None:
            rates, expo = playmaking_index.query(
                unique_players, np.full(unique_players.shape, day.toordinal(), dtype=np.int64)
            )
            gate = exposure_gate(expo)
            corr_sums["playmaking_486"][group] = _slot_sums(
                gate, np.where(np.isfinite(rates), rates, 0.0), inverse
            )
            corr_miss["playmaking_486"][group] = _slot_sums(
                gate, (~np.isfinite(rates)).astype(np.float64), inverse
            )
            corr_gate_sum["playmaking_486"][group] = _slot_sums(gate, ones, inverse)[:, 0]
            corr_supported_frac["playmaking_486"][group] = (gate > 0)[inverse].mean(axis=1)
        if lagged is not None and season in lagged:
            lag_ids, lag_matrix = lagged[season]
            pos = np.searchsorted(lag_ids, unique_players)
            present = pos < lag_ids.size
            if lag_ids.size:
                present[present] = lag_ids[pos[present]] == unique_players[present]
            feats = np.full((unique_players.size, len(TRACKING_FEATURES)), np.nan)
            if lag_ids.size and present.any():
                feats[present] = lag_matrix[pos[present]]
            gate = present.astype(np.float64)
            corr_sums["tracking_487"][group] = _slot_sums(
                gate, np.where(np.isfinite(feats), feats, 0.0), inverse
            )
            corr_miss["tracking_487"][group] = _slot_sums(
                gate, (~np.isfinite(feats)).astype(np.float64), inverse
            )
            corr_gate_sum["tracking_487"][group] = _slot_sums(gate, ones, inverse)[:, 0]
            corr_supported_frac["tracking_487"][group] = present[inverse].mean(axis=1)

    def _fill_group(group: IntArray, snapshots: Mapping[str, Any], bil_day: BilDay | None) -> None:
        for name in REFERENCE_ARMS:
            snap = snapshots[name]
            vals_o, pres_o = snapshot_values(snap, off_ids_all[group], 0)
            vals_d, pres_d = snapshot_values(snap, def_ids_all[group], 1)
            ref_off_sig[name][group] = np.where(
                pres_o.all(axis=1),
                (vals_o - float(snap.o_impact.mean())).sum(axis=1),
                np.nan,
            )
            ref_def_sig[name][group] = np.where(
                pres_d.all(axis=1),
                -(vals_d - float(snap.d_impact.mean())).sum(axis=1),
                np.nan,
            )
            ref_off_ok[name][group] = pres_o.all(axis=1)
            ref_def_ok[name][group] = pres_d.all(axis=1)
            ref_off_sig_m11[name][group] = np.where(
                pres_o, vals_o - float(snap.o_impact.mean()), 0.0
            ).sum(axis=1)
            ref_def_sig_m11[name][group] = -np.where(
                pres_d, vals_d - float(snap.d_impact.mean()), 0.0
            ).sum(axis=1)
        for donor in ("xpm", "arc"):
            snap = snapshots[donor]
            vals_d, pres_d = snapshot_values(snap, def_ids_all[group], 1)
            donor_sum[donor][group] = np.where(pres_d, vals_d, 0.0).sum(axis=1)
            donor_npresent[donor][group] = pres_d.sum(axis=1)
        bvals_d, bpres_d = bil_values(bil_day, def_ids_all[group], 1)
        donor_sum["bil"][group] = np.where(bpres_d, bvals_d, 0.0).sum(axis=1)
        donor_npresent["bil"][group] = bpres_d.sum(axis=1)
        bvals_o, bpres_o = bil_values(bil_day, off_ids_all[group], 0)
        bil_off_ok[group] = bpres_o.all(axis=1)
        if bil_day is not None and bil_day.off_per100.size:
            bil_off_sig[group] = np.where(
                bpres_o.all(axis=1),
                (bvals_o - float(bil_day.off_per100.mean())).sum(axis=1),
                np.nan,
            )

    for dord, group in _day_groups(np.flatnonzero(~playoff_arr)):
        day = date.fromordinal(dord)
        season = int(season_arr[group[0]])
        snaps = {
            name: checked_snapshot(adapters[name], season, day)
            for name in ("darko_dpm", "epm_v2", "xpm", "arc")
        }
        _fill_group(group, snaps, bil_days.get((season, day)))
        _fill_corrections(season, day, group)

    held_adapters = {
        name: HeldRatings(adapters[name], checkpoints)
        for name in ("darko_dpm", "epm_v2", "xpm", "arc")
    }
    bil_held: dict[int, BilDay | None] = {}
    for season in load_seasons:
        origins = sorted(d for (s, d) in bil_days if s == season)
        bil_held[season] = bil_days[(season, origins[-1])] if origins else None
    for dord, group in _day_groups(np.flatnonzero(playoff_arr)):
        day = date.fromordinal(dord)
        season = int(season_arr[group[0]])
        snaps = {
            name: checked_snapshot(held_adapters[name], season, day)
            for name in ("darko_dpm", "epm_v2", "xpm", "arc")
        }
        _fill_group(group, snaps, bil_held.get(season))
        _fill_corrections(season, day, group)

    bench_path = benchmark_manifest.parent / "benchmark.json"
    if not bench_path.is_file():
        raise FileNotFoundError(f"frozen benchmark.json not found: {bench_path}")
    sanity: dict[str, Any] = {}
    bench = json.loads(bench_path.read_text(encoding="utf-8"))["cohorts"]
    for label, cohort_seasons in ((m11_final.GOLD, (2023, 2024)), (m11_final.SILVER, (2025,))):
        refs = [reg_selected_by_season[s] for s in cohort_seasons if s in reg_selected_by_season]
        if not refs:
            continue
        idx = np.concatenate(refs)
        for ref_name in REFERENCE_ARMS:
            pred = (
                ctx_arr[idx]
                + ref_off_sig_m11[ref_name][idx]
                + ref_def_sig_m11[ref_name][idx]
                + dev_intercepts[ref_name]
            )
            got = float(np.mean((y_arr[idx] - pred) ** 2))
            expected = float(bench[label]["possessions"]["context_calibrated"]["mse"][ref_name])
            sanity[f"{label}:{ref_name}"] = {
                "observed": got,
                "expected": expected,
                "gap": abs(got - expected),
            }
            if abs(got - expected) > 1e-4:
                raise ValueError(
                    f"base-arm sanity drift for {label}:{ref_name}: {got} vs frozen {expected}"
                )

    def _train_mask(eval_season: int) -> BoolArray:
        return train_window_mask(season_arr, playoff_arr, bil_seasons, eval_season)

    def _center_for(donor: str, train_mask: BoolArray) -> tuple[float, dict[str, Any]]:
        return donor_train_center(donor_sum[donor], donor_npresent[donor], train_mask)

    def _family_ok(ref: str, indices: IntArray) -> BoolArray:
        ok = (
            ref_off_ok[ref]
            & ref_def_ok[ref]
            & (donor_npresent["xpm"] == LINEUP_SIZE)
            & (donor_npresent["arc"] == LINEUP_SIZE)
            & (donor_npresent["bil"] == LINEUP_SIZE)
        )
        return np.asarray(ok[indices], dtype=bool)

    def _arm_predictions(
        ref: str,
        donor: str,
        center: float,
        idx: IntArray,
        correction: CorrectionFit | None = None,
        kind: str | None = None,
    ) -> FloatArray:
        if donor == ref:
            return ctx_arr[idx] + ref_off_sig[ref][idx] + ref_def_sig[ref][idx]
        def_sig = defense_signal_from_sums(
            donor_sum[donor][idx], donor_npresent[donor][idx], center
        )
        if correction is not None and kind is not None:
            def_sig = def_sig - correction_term(
                corr_sums[kind][idx],
                corr_miss[kind][idx],
                corr_gate_sum[kind][idx],
                correction.mean,
                correction.sd,
                correction.beta,
                correction.design_mean,
                correction.resid_mean,
            )
        return swap_prediction(ctx_arr[idx], ref_off_sig[ref][idx], def_sig)

    def _contrast_entry(delta: PairedDelta) -> dict[str, Any]:
        return {
            "delta_var_mse": delta.delta_var_mse,
            "ci_var_week": list(delta.ci_var_week) if delta.ci_var_week else None,
            "p_improvement_var": delta.p_improvement_var,
            "delta_mse": delta.delta_mse,
            "ci_mse_week": list(delta.ci_mse_week) if delta.ci_mse_week else None,
            "n": delta.n,
            "weeks": delta.weeks,
        }

    def _contrasts(idx: IntArray, preds: Mapping[str, FloatArray], base_arm: str) -> dict[str, Any]:
        if idx.size == 0:
            return {
                arm: _contrast_entry(PairedDelta(None, None, None, None, None, 0, 0))
                for arm in preds
                if arm != base_arm
            }
        week = week_clusters(day_arr[idx])
        return {
            arm: _contrast_entry(
                paired_bootstrap(
                    y_arr[idx],
                    pred,
                    preds[base_arm],
                    week,
                    draws=bootstrap_draws,
                    seed=BOOTSTRAP_SEED,
                )
            )
            for arm, pred in preds.items()
            if arm != base_arm
        }

    _day_season_pairs = np.unique(day_arr * 10_000 + season_arr)
    day_season_map: dict[int, int] = {
        int(key // 10_000): int(key % 10_000) for key in _day_season_pairs.tolist()
    }

    def _fit_correction(
        kind: str, train_idx: IntArray, resid: FloatArray
    ) -> tuple[CorrectionFit | None, dict[str, Any]]:
        if train_idx.size == 0:
            return None, {"available": False, "reason": "no_train_possessions"}
        if kind == "playmaking_486" and playmaking_index is None:
            return None, {"available": False, "reason": "matchups_build_absent"}
        if kind == "tracking_487" and lagged is None:
            return None, {"available": False, "reason": "lagged_build_absent"}
        # Standardization sample: unique train defender (player, day) slots.
        def_ids = def_ids_all[train_idx]
        pair_keys = np.unique(def_ids * 1_000_000 + day_arr[train_idx][:, None])
        slot_players = (pair_keys // 1_000_000).astype(np.int64)
        slot_days = (pair_keys % 1_000_000).astype(np.int64)
        # pair_keys encode day ordinals ~738k (< 1e6) uniquely alongside ids.
        if kind == "playmaking_486":
            assert playmaking_index is not None
            slot_values, _expo = playmaking_index.query(slot_players, slot_days)
        else:
            assert lagged is not None
            slot_values = np.full((slot_players.size, len(TRACKING_FEATURES)), np.nan)
            slot_season_arr = np.array(
                [day_season_map.get(int(d), -1) for d in slot_days], dtype=np.int64
            )
            for season, (lag_ids, lag_matrix) in lagged.items():
                sel = slot_season_arr == season
                if not sel.any():
                    continue
                pos = np.searchsorted(lag_ids, slot_players[sel])
                present = pos < lag_ids.size
                if lag_ids.size:
                    present[present] = lag_ids[pos[present]] == slot_players[sel][present]
                rows_orig = np.flatnonzero(sel)
                slot_values[rows_orig[present]] = lag_matrix[pos[present]]
        mean, sd = fit_standardization(slot_values)
        design = correction_design(
            corr_sums[kind][train_idx],
            corr_miss[kind][train_idx],
            corr_gate_sum[kind][train_idx],
            mean,
            sd,
        )
        if not np.isfinite(design).all():
            return None, {"available": False, "reason": "count_fit_failure"}
        beta, alpha, design_mean, resid_mean = fit_correction_ridge(
            design, resid, day_arr[train_idx]
        )
        fit = CorrectionFit(
            beta=beta,
            mean=mean,
            sd=sd,
            alpha=float(alpha),
            train_n=int(train_idx.size),
            features=CORRECTION_FEATURES[kind],
            design_mean=design_mean,
            resid_mean=float(resid_mean),
        )
        fitted = resid_mean + (design - design_mean) @ beta
        info = {
            "available": True,
            "alpha": float(alpha),
            "beta": [float(v) for v in beta],
            "features": list(CORRECTION_FEATURES[kind]),
            "mean": [float(v) for v in mean],
            "sd": [float(v) for v in sd],
            "resid_mean_train": float(resid_mean),
            "design_mean_train": [float(v) for v in design_mean],
            "intercept": "unpenalised train-window means (design and resid centred before ridge)",
            "train_n": int(train_idx.size),
            "standardization_slots": int(slot_players.size),
            "train_resid_mse_before": float(np.mean(resid**2)),
            "train_resid_mse_after": float(np.mean((resid - fitted) ** 2)),
        }
        return fit, info

    folds_out: dict[str, Any] = {}
    pooled_parts: dict[str, Any] = {"darko": {}, "epm": {}}
    pooled_idx_parts: dict[str, list[IntArray]] = {"darko": [], "epm": []}

    for eval_season in eval_seasons:
        label = f"season_{eval_season}"
        train_mask = _train_mask(eval_season)
        centers = {d: _center_for(d, train_mask) for d in DONOR_ARMS}
        bil_center = centers["bil"][0]
        train_bil_idx = np.flatnonzero(
            train_mask & bil_off_ok & (donor_npresent["bil"] == LINEUP_SIZE)
        )
        if train_bil_idx.size:
            bil_pred_train = (
                ctx_arr[train_bil_idx]
                + bil_off_sig[train_bil_idx]
                + defense_signal_from_sums(
                    donor_sum["bil"][train_bil_idx],
                    donor_npresent["bil"][train_bil_idx],
                    bil_center,
                )
            )
            resid = y_arr[train_bil_idx] - bil_pred_train
        else:
            resid = np.array([], dtype=np.float64)
        fits: dict[str, CorrectionFit | None] = {}
        fit_info: dict[str, Any] = {}
        for kind in CORRECTION_KINDS:
            fits[kind], fit_info[kind] = _fit_correction(kind, train_bil_idx, resid)

        eval_idx_all = reg_selected_by_season.get(eval_season, np.array([], dtype=np.int64))
        fold_store: dict[str, Any] = {
            "eval_season": int(eval_season),
            "train_seasons": [s for s in bil_seasons if s < eval_season],
            "centers": {d: centers[d][1] for d in DONOR_ARMS},
            "correction_fits": fit_info,
            "arms": {},
            "contrasts_primary_calibrated": {},
            "contrasts_sensitivity_calibrated": {},
            "slices": {},
            "coverage": {},
        }
        for ref in REFERENCE_ARMS:
            fam = "darko" if ref == "darko_dpm" else "epm"
            base_arm = f"base_{fam}"
            idx = eval_idx_all[_family_ok(ref, eval_idx_all)]
            preds_matched: dict[str, FloatArray] = {base_arm: _arm_predictions(ref, ref, 0.0, idx)}
            for donor in DONOR_ARMS:
                preds_matched[f"{fam}_plus_{donor}_def"] = _arm_predictions(
                    ref, donor, centers[donor][0], idx
                )
            for kind in CORRECTION_KINDS:
                if fits.get(kind) is not None:
                    preds_matched[f"{fam}_plus_bil_def_{kind}"] = _arm_predictions(
                        ref, "bil", bil_center, idx, correction=fits[kind], kind=kind
                    )
            primary = {arm: pred + dev_intercepts[ref] for arm, pred in preds_matched.items()}

            train_idx_fam = np.flatnonzero(train_mask & _family_ok(ref, np.arange(n_rows)))
            sens_intercepts: dict[str, float] = {}
            train_preds: dict[str, FloatArray] = {
                base_arm: _arm_predictions(ref, ref, 0.0, train_idx_fam)
            }
            for donor in DONOR_ARMS:
                train_preds[f"{fam}_plus_{donor}_def"] = _arm_predictions(
                    ref, donor, centers[donor][0], train_idx_fam
                )
            for kind in CORRECTION_KINDS:
                if fits.get(kind) is not None:
                    train_preds[f"{fam}_plus_bil_def_{kind}"] = _arm_predictions(
                        ref, "bil", bil_center, train_idx_fam, correction=fits[kind], kind=kind
                    )
            for arm, train_pred in train_preds.items():
                sens_intercepts[arm] = float(np.mean(y_arr[train_idx_fam] - train_pred))
            sensitivity = {arm: pred + sens_intercepts[arm] for arm, pred in preds_matched.items()}
            fold_store["arms"][fam] = {
                arm: {
                    "matched": _metric_block(y_arr[idx], preds_matched[arm]),
                    "primary_calibrated": _metric_block(y_arr[idx], primary[arm]),
                    "sensitivity_calibrated": _metric_block(y_arr[idx], sensitivity[arm]),
                }
                for arm in preds_matched
            }
            fold_store["contrasts_primary_calibrated"][fam] = _contrasts(idx, primary, base_arm)
            fold_store["contrasts_sensitivity_calibrated"][fam] = _contrasts(
                idx, sensitivity, base_arm
            )
            slices: dict[str, Any] = {}
            if eval_idx_all.size and idx.size:
                first_day = int(np.min(day_arr[eval_idx_all]))
                slice_defs = {
                    "opening_day": day_arr[idx] == first_day,
                    "in_season_rest": day_arr[idx] != first_day,
                    "low_minute_def_lt500": min_def_cum[idx] < LOW_MINUTE_POSSESSIONS,
                }
                for slice_name, smask in slice_defs.items():
                    sub = np.flatnonzero(smask)
                    if sub.size == 0:
                        slices[slice_name] = {"n": 0, "contrasts_primary_calibrated": {}}
                        continue
                    sub_preds = {arm: p[sub] for arm, p in primary.items()}
                    week_sub = week_clusters(day_arr[idx][sub])
                    slice_contrasts = {
                        arm: _contrast_entry(
                            paired_bootstrap(
                                y_arr[idx][sub],
                                pred,
                                sub_preds[base_arm],
                                week_sub,
                                draws=bootstrap_draws,
                                seed=BOOTSTRAP_SEED,
                            )
                        )
                        for arm, pred in sub_preds.items()
                        if arm != base_arm
                    }
                    slices[slice_name] = {
                        "n": int(sub.size),
                        "contrasts_primary_calibrated": slice_contrasts,
                    }
            fold_store["slices"][fam] = slices
            coverage: dict[str, Any] = {
                "cohort_possessions": int(eval_idx_all.size),
                "common_panel": int(idx.size),
            }
            for donor in DONOR_ARMS:
                coverage[f"{donor}_def_supported"] = int(
                    (donor_npresent[donor][eval_idx_all] == LINEUP_SIZE).sum()
                )
            for kind in CORRECTION_KINDS:
                if fits.get(kind) is not None and idx.size:
                    coverage[f"{kind}_mean_defender_coverage"] = float(
                        np.mean(corr_supported_frac[kind][idx])
                    )
                    coverage[f"{kind}_mean_gate"] = float(
                        np.mean(corr_gate_sum[kind][idx]) / LINEUP_SIZE
                    )
                    coverage[f"{kind}_fallback_possession_frac"] = float(
                        np.mean(corr_supported_frac[kind][idx] <= 0.0)
                    )
                    coverage[f"{kind}_full_correction_possession_frac"] = float(
                        np.mean(corr_supported_frac[kind][idx] >= 1.0)
                    )
            fold_store["coverage"][fam] = coverage
            correction_subsets: dict[str, Any] = {}
            for kind in CORRECTION_KINDS:
                corr_arm = f"{fam}_plus_bil_def_{kind}"
                if corr_arm not in primary or idx.size == 0:
                    continue
                frac = corr_supported_frac[kind][idx]
                entry: dict[str, Any] = {}
                for subset_name, smask in (
                    ("fully_supported", frac >= 1.0),
                    ("fallback_only", frac <= 0.0),
                    ("partial", (frac > 0.0) & (frac < 1.0)),
                ):
                    sub = np.flatnonzero(smask)
                    entry[subset_name] = {
                        "n": int(sub.size),
                        "delta_var_mse_point": _point_var_delta(
                            y_arr[idx][sub], primary[corr_arm][sub], primary[base_arm][sub]
                        ),
                        "delta_var_mse_vs_bil_def_point": _point_var_delta(
                            y_arr[idx][sub],
                            primary[corr_arm][sub],
                            primary[f"{fam}_plus_bil_def"][sub],
                        ),
                    }
                correction_subsets[kind] = entry
            if correction_subsets:
                fold_store.setdefault("correction_subsets", {})[fam] = correction_subsets
            pooled_idx_parts[fam].append(idx)
            for arm, pred in primary.items():
                pooled_parts[fam].setdefault(arm, []).append((label, pred))
        folds_out[label] = fold_store

    pooled_out: dict[str, Any] = {}
    pooled_contrasts: dict[str, dict[str, Any]] = {}
    primary_pvalues: dict[str, float] = {}
    for fam in ("darko", "epm"):
        base_arm = f"base_{fam}"
        idx = (
            np.concatenate(pooled_idx_parts[fam])
            if pooled_idx_parts[fam]
            else np.array([], dtype=np.int64)
        )
        preds: dict[str, FloatArray] = {}
        for arm, parts in pooled_parts[fam].items():
            if {lbl for lbl, _ in parts} == {f"season_{s}" for s in eval_seasons}:
                preds[arm] = np.concatenate([p for _, p in parts])
        contrasts = _contrasts(idx, preds, base_arm) if idx.size else {}
        pooled_contrasts[fam] = contrasts
        low_minute_contrasts: dict[str, Any] = {}
        if idx.size:
            lm = np.flatnonzero(min_def_cum[idx] < LOW_MINUTE_POSSESSIONS)
            if lm.size:
                lm_week = week_clusters(day_arr[idx][lm])
                for arm, pred in preds.items():
                    if arm == base_arm:
                        continue
                    low_minute_contrasts[arm] = _contrast_entry(
                        paired_bootstrap(
                            y_arr[idx][lm],
                            pred[lm],
                            preds[base_arm][lm],
                            lm_week,
                            draws=bootstrap_draws,
                            seed=BOOTSTRAP_SEED,
                        )
                    )
        pooled_out[fam] = {
            "n": int(idx.size),
            "arms": {arm: _metric_block(y_arr[idx], pred) for arm, pred in preds.items()},
            "contrasts_primary_calibrated": contrasts,
            "low_minute_contrasts_primary_calibrated": low_minute_contrasts,
        }
        for arm in PRIMARY_ARM_TESTS:
            if (
                arm_family(arm) == fam
                and arm in contrasts
                and contrasts[arm]["p_improvement_var"] is not None
            ):
                primary_pvalues[arm] = float(contrasts[arm]["p_improvement_var"])
    holm = holm_adjust(primary_pvalues) if primary_pvalues else {}

    # Multiplicity context (N4): Holm over the four secondary xPM/ARC swaps and
    # over all ten non-base arms, from the same pooled improvement p-values.
    all_pvalues: dict[str, float] = {}
    for fam_key, contrasts_fam in pooled_contrasts.items():
        for arm_key, entry in contrasts_fam.items():
            if entry.get("p_improvement_var") is not None:
                all_pvalues[arm_key] = float(entry["p_improvement_var"])
    secondary_arms = tuple(a for a in all_pvalues if "_plus_xpm_def" in a or "_plus_arc_def" in a)
    secondary_multiplicity = {
        "secondary_4_holm": holm_adjust({a: all_pvalues[a] for a in secondary_arms})
        if secondary_arms
        else {},
        "all_10_holm": holm_adjust(all_pvalues) if all_pvalues else {},
        "note": (
            "Holm step-down over pooled level-free improvement p-values. The "
            "primary family (2 BIL swaps) is corrected separately above; the "
            "4-arm secondary family and the 10-arm all-swap family are context "
            "for the secondary xPM/ARC claims."
        ),
    }

    playoff_out: dict[str, Any] = {}
    for eval_season in eval_seasons:
        idx_all = np.flatnonzero((season_arr == eval_season) & playoff_arr)
        train_mask = _train_mask(eval_season)
        playoff_centers = {d: _center_for(d, train_mask)[0] for d in DONOR_ARMS}
        block: dict[str, Any] = {"n_cohort": int(idx_all.size)}
        for ref in REFERENCE_ARMS:
            fam = "darko" if ref == "darko_dpm" else "epm"
            idx = idx_all[_family_ok(ref, idx_all)]
            preds = {f"base_{fam}": _arm_predictions(ref, ref, 0.0, idx)}
            for donor in DONOR_ARMS:
                preds[f"{fam}_plus_{donor}_def"] = _arm_predictions(
                    ref, donor, playoff_centers[donor], idx
                )
            primary = {arm: p + dev_intercepts[ref] for arm, p in preds.items()}
            block[fam] = {
                "common_panel_n": int(idx.size),
                "arms": {arm: _metric_block(y_arr[idx], p) for arm, p in primary.items()},
                "contrasts_primary_calibrated": _contrasts(idx, primary, f"base_{fam}"),
            }
        playoff_out[f"season_{eval_season}"] = block

    verdicts: dict[str, Any] = {}
    for fam in ("darko", "epm"):
        base_arm = f"base_{fam}"
        pooled_c_all = pooled_contrasts.get(fam, {})
        pooled_lm = pooled_out.get(fam, {}).get("low_minute_contrasts_primary_calibrated", {})
        for arm in ARM_NAMES:
            if arm_family(arm) != fam or arm == base_arm:
                continue
            pooled_c = pooled_c_all.get(arm)
            if pooled_c is None:
                verdicts[arm] = {
                    "verdict": "retain_base_insufficient_coverage",
                    "reference": base_arm,
                    "primary_family": arm in PRIMARY_ARM_TESTS,
                }
                continue
            per_season: dict[int, float | None] = {}
            for eval_season in eval_seasons:
                fold = folds_out[f"season_{eval_season}"]
                fc = fold["contrasts_primary_calibrated"].get(fam, {}).get(arm, {})
                per_season[int(eval_season)] = fc.get("delta_var_mse")
            lm_entry = pooled_lm.get(arm, {})
            ci_var = pooled_c.get("ci_var_week")
            lm_ci = lm_entry.get("ci_var_week")
            verdict = verdict_for_swap(
                pooled_delta_var=pooled_c.get("delta_var_mse"),
                pooled_ci_var=(float(ci_var[0]), float(ci_var[1])) if ci_var else None,
                pooled_delta_mse_primary=pooled_c.get("delta_mse"),
                per_season_delta_var=per_season,
                low_minute_delta_var=lm_entry.get("delta_var_mse"),
                low_minute_ci_var=(float(lm_ci[0]), float(lm_ci[1])) if lm_ci else None,
                holm_reject=holm.get(arm, {}).get("reject") if arm in PRIMARY_ARM_TESTS else None,
            )
            verdicts[arm] = {
                "verdict": verdict,
                "reference": base_arm,
                "pooled_delta_var_mse": pooled_c.get("delta_var_mse"),
                "pooled_ci_var_week": pooled_c.get("ci_var_week"),
                "p_improvement_var": pooled_c.get("p_improvement_var"),
                "per_season_delta_var_mse": {str(k): v for k, v in per_season.items()},
                "low_minute_delta_var_mse": lm_entry.get("delta_var_mse"),
                "low_minute_ci_var_week": lm_entry.get("ci_var_week"),
                "holm": holm.get(arm),
                "primary_family": arm in PRIMARY_ARM_TESTS,
            }

    summary: dict[str, Any] = {
        "version": VERSION,
        "issue": 549,
        "evidence_label": EVIDENCE_LABEL,
        "evidence_note": (
            "Retrospective development evidence on inspected folds (Gold "
            "2023-25 previously inspected, Silver 2025-26 development-exposed). "
            "Offense of each reference held fixed; substituted defenses "
            "recentered on strictly-earlier train seasons. No prospective claim."
        ),
        "telemetry_note": "runtime/memory fields are non-byte-reproducible.",
        "config": {
            "references": list(REFERENCE_ARMS),
            "donors": list(DONOR_ARMS),
            "corrections": list(CORRECTION_KINDS),
            "bootstrap_draws": int(bootstrap_draws),
            "bootstrap_seed": BOOTSTRAP_SEED,
            "primary_calibration": (
                "frozen M11 context head (level+gamma) + reference arm frozen "
                "development intercept from the #349 benchmark manifest"
            ),
            "sensitivity_calibration": "per-arm intercept refit on the fold train window",
            "playmaking_gate_pseudo": PLAYMAKING_GATE_PSEUDO,
            "low_minute_definition": (
                f"any defender with <{LOW_MINUTE_POSSESSIONS} cumulative possessions "
                "before the origin in the loaded 2021-25 Rows window"
            ),
            "train_seasons_rule": (
                "regular possessions in BIL-coverage seasons strictly before the "
                "eval season (2022 exploratory fold onward); centers, correction "
                "fits and sensitivity intercepts use train outcomes only"
            ),
        },
        "step0_api_map": _step0_api_map(adapters),
        "bil_ratings_audit": bil_audit,
        "context": {
            "level": float(head.level),
            "fit_through": str(head.fit_through),
            "regular_possessions": context_payload.get("regular_possessions"),
        },
        "dev_intercepts": {k: dev_intercepts[k] for k in REFERENCE_ARMS if k in dev_intercepts},
        "base_sanity": sanity,
        "folds": folds_out,
        "pooled": pooled_out,
        "playoffs": playoff_out,
        "primary_holm": holm,
        "secondary_multiplicity": secondary_multiplicity,
        "correction_residual_basis": (
            "Correction residuals are defined under the BIL offense+defense "
            "prediction on train possessions, while corrected arms are scored "
            "with the reference offense; the correction intercept therefore "
            "absorbs any train level misfit of the BIL model (including its "
            "offense part), and only the player-varying part of the correction "
            "is a defense signal — a level-free gain cannot be manufactured by "
            "the intercept, but calibrated deltas partly reflect this basis change."
        ),
        "verdicts": verdicts,
        "corrections_available": {
            "playmaking_486": matchup_rows is not None,
            "tracking_487": lagged is not None,
        },
        "inputs": {
            "bil_ratings": str(bil_ratings_path),
            "bil_ratings_sha256": _sha256_file(bil_ratings_path)
            if bil_ratings_path.is_file()
            else None,
            "benchmark_manifest": str(benchmark_manifest),
        },
        "module_sha256": _sha256_file(Path(__file__)),
        "runtime_seconds": round(time.perf_counter() - started, 3),
    }
    try:
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        summary["peak_memory_bytes"] = int(peak if sys.platform == "darwin" else peak * 1024)
    except (ValueError, OSError):
        summary["peak_memory_bytes"] = None
    return summary


def _step0_api_map(adapters: Mapping[str, Any]) -> dict[str, Any]:
    coverage: dict[str, Any] = {}
    for name, adapter in adapters.items():
        seasons_days: dict[str, list[str]] = {}
        for season, day in sorted(adapter.days):
            seasons_days.setdefault(str(season), []).append(day.isoformat())
        coverage[name] = {
            str_season: {"days": len(days), "first": days[0], "last": days[-1]}
            for str_season, days in sorted(seasons_days.items())
        }
    return {
        "darko_dpm": "replay.duckdb DailyRatings via load_rating_adapter (M9.6 archive); "
        "daily pregame snapshots, o_impact/d_impact pp100",
        "epm_v2": "canonical combined parquet via canonical_parquet; daily pregame "
        "snapshots Oct-Jul, fit_through = as_of-1",
        "xpm": "canonical native parquet; game-day pregame snapshots, fit_through = as_of-1",
        "arc": "canonical validation-v3 parquet; game-day pregame snapshots "
        "(365-day activity universe), fit_through = as_of-1",
        "bil": "#548 ratings CSV (off_per100/def_per100 at each eval-season origin; "
        "def_per100 is the BIL defense donor; net=off+def verified)",
        "adapter_snapshot_counts": coverage,
    }


def _repo_roots() -> list[Path]:
    roots: list[Path] = []
    try:
        roots.append(Path(__file__).resolve().parents[3])
    except (IndexError, OSError):
        pass
    cwd = Path.cwd().resolve()
    if (cwd / "pyproject.toml").is_file():
        roots.append(cwd)
    return roots


def _require_outside_repo(path: Path) -> None:
    resolved = path.resolve()
    for root in _repo_roots():
        try:
            resolved.relative_to(root.resolve())
        except ValueError:
            continue
        raise ValueError(f"output must be outside the repository: {resolved} (under {root})")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--data", type=Path, required=True, help="repo data root (contains processed/)"
    )
    parser.add_argument(
        "--bil-ratings",
        type=Path,
        required=True,
        help="#548 ratings CSV (must exist; produced by bil.models.m12_impact)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        required=True,
        help="evidence JSON (must not exist; outside the repo)",
    )
    parser.add_argument("--benchmark-manifest", type=Path, default=None)
    parser.add_argument("--matchups-root", type=Path, default=None)
    parser.add_argument("--lagged-root", type=Path, default=None)
    parser.add_argument("--seasons", type=str, default="2023,2024,2025")
    parser.add_argument("--bootstrap-draws", type=int, default=BOOTSTRAP_DRAWS)
    args = parser.parse_args(argv)
    data_root: Path = args.data.resolve()
    bil_path: Path = args.bil_ratings.resolve()
    output: Path = args.output.resolve()
    _require_outside_repo(output)
    if output.exists():
        raise FileExistsError(f"refusing to overwrite output {output}")
    if not bil_path.is_file():
        raise FileNotFoundError(f"BIL ratings CSV not found: {bil_path}")
    manifest = args.benchmark_manifest or (
        data_root / "processed/m11/issue-349-m11-final/m11/manifest.json"
    )
    matchups_root = args.matchups_root or (data_root / "processed/matchups-v2-remediation")
    lagged_root = args.lagged_root or (data_root / "processed/lagged-tracking-v2-1-release")
    seasons = tuple(int(s) for s in str(args.seasons).split(",") if s.strip())
    summary = run_evidence(
        data_root=data_root,
        bil_ratings_path=bil_path,
        benchmark_manifest=manifest.resolve(),
        matchups_root=matchups_root.resolve(),
        lagged_root=lagged_root.resolve(),
        eval_seasons=seasons,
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
                "runtime_seconds": summary["runtime_seconds"],
                "output": str(output),
                "verdicts": {arm: entry["verdict"] for arm, entry in summary["verdicts"].items()},
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
