"""Measure lineup complementarity with transferable player traits (#565).

Retrospective development replay under ``docs/research/m12-contract.md``. This
module freezes a small declared set of lineup traits, built only from
strictly-earlier #546 skill snapshots, and tests whether each trait explains
offensive possession outcomes *beyond* a frozen additive player reference
(the #547 raw-target RAPM: ridges 4000/8000, 730-day expanding window). Traits
enter only as bounded residual corrections, one predeclared interaction at a
time, on later possessions with identical keys for the additive control and the
additive-plus-one-trait candidate.

Frozen trait definitions (declared before any evaluation scoring; nothing in
this file searches over forms on evaluation data):

Player skill inputs are the ``candidate_decay_shrunk`` arm rates from
``bil.models.m12_skills.WalkEngine.snapshot`` at origin = possession
``known_day`` (both played and observed dates strictly before the origin, the
#546 clock). For ``fg3_pct`` the fitted candidate is the no-decay career sum,
which coincides with the #546 selected ``career_shrunk`` arm on the tie. A
channel whose candidate arm is a fallback (no supported exposure) or has no
rate is *missing* for that player, never a measured zero.

Per player (all order-free once aggregated):

* spacing player = ``fg3_share * fg3_pct`` (expected made threes per field-goal
  attempt: volume times accuracy).
* creation player = ``ast_per_36``.
* usage player = ``fga_per_36``.
* rim-protection player = ``dreb_per_36 + 2.0 * blk_per_36`` (each block
  weighted as two defensive rebounds; declared weight, never tuned).
* pressure player = ``stl_per_36``.

Per five-player lineup (symmetric aggregates; permutation invariant):

* ``spacing`` = mean spacing player over known players.
* ``creation_mean`` = mean creation player over known players.
* ``usage_hhi`` = Herfindahl concentration ``sum(s_i^2)`` of usage shares
  ``s_i = fga_i / sum(fga over known players)``.
* ``usage_sum_fga`` = sum of usage over known players.
* ``rim_protection`` = mean rim-protection player over known players.
* ``pressure`` = mean pressure player over known players.

A lineup component is available only when at least ``MIN_KNOWN_PLAYERS`` (3)
players are known for it; otherwise the component is unavailable (``None``)
and aggregates over the available players only, with known counts carried on
the trait object. A possession trait is the ``possession_weight``-weighted
mean of its segment lineup traits (zero-weight segments contribute nothing),
renormalised over available segments and available only when the available
weight reaches ``MIN_AVAILABLE_WEIGHT`` (0.5).

Frozen interactions (one at a time; component standardisation and final
standardisation use training-fold statistics only):

* ``spacing_vs_rim_protection``: ``z(spacing_own) - z(rim_protection_opp)``.
* ``creation_x_usage_concentration``: ``creation_mean_own * usage_hhi_own``.
* ``usage_x_pressure``: ``usage_hhi_own * pressure_opp``.

Each interaction is standardised by its training-fold (regular-season,
730-day window) mean/SD. Its coefficient is ridge-shrunk on training-fold
additive residuals (``TRAIT_RIDGE_LAMBDA``) and is exactly 0.0 when training
trait coverage is below ``MIN_TRAIT_COVERAGE`` or support is inadequate. The
residual adjustment is bounded by clipping to
``[-MAX_ABS_CORRECTION_PP100, +MAX_ABS_CORRECTION_PP100]`` points per 100
possessions; unavailable traits contribute exactly 0.0.

Downstream contract: ``trait_correction(state, model)`` takes a
``TraitState`` (offense/defense ``LineupTraits``) plus a fitted
``ComplementarityModel`` and returns the bounded correction in points per 100
possessions. Absent traits, a missing model, or zero coefficients all return
0.0. Results here are observed-lineup diagnostics only; no pregame projection
is made (pregame use would need projected lineups, out of scope for #565).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import resource
import sys
import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Hashable, TypeVar

import numpy as np
from numpy.typing import NDArray
from scipy.sparse import csr_matrix  # type: ignore[import-untyped]

from bil.models.m12_luck import (
    LuckConfig,
    _load_season,
    arm_metrics,
    build_fractional_design,
    fit_effects,
    monday_week,
    predict_effects,
)
from bil.models.m12_skills import (
    ChannelParams,
    PlayerGame,
    WalkEngine,
    fit_params,
    load_player_games,
)

VERSION = "m12-complementarity-issue-565-v1"
EVIDENCE_LABEL = "retrospective_proxy_development"
BOOTSTRAP_DRAWS = 10_000
BOOTSTRAP_SEED = 535

# --- frozen constants (declared before evaluation; never tuned on eval) -------
OFFENSE_RIDGE = 4000.0  # #547 solver, preserved
DEFENSE_RIDGE = 8000.0  # #547 solver, preserved
TEMPORAL_DAYS = 730  # W2 window, as in #547
MAX_ABS_CORRECTION_PP100 = 2.0
TRAIT_RIDGE_LAMBDA = 10_000.0
MIN_KNOWN_PLAYERS = 3
MIN_TRAIT_COVERAGE = 0.80
MIN_TRAIN_AVAILABLE = 1000
MIN_AVAILABLE_WEIGHT = 0.5
BLOCK_WEIGHT = 2.0  # rim-protection player = dreb_per_36 + BLOCK_WEIGHT * blk_per_36
SELECTED_SKILL_ARM = "candidate_decay_shrunk"
SKILL_CHANNELS = (
    "fg3_share",
    "fg3_pct",
    "ast_per_36",
    "fga_per_36",
    "dreb_per_36",
    "blk_per_36",
    "stl_per_36",
)
SKILLS_SEASONS = (2018, 2019, 2020, 2021, 2022, 2023, 2024, 2025)
GOLD_SEASONS = (2023, 2024)
SILVER_SEASONS = (2025,)
TRAIT_SPACING = "spacing_vs_rim_protection"
TRAIT_CREATION = "creation_x_usage_concentration"
TRAIT_USAGE_PRESSURE = "usage_x_pressure"
TRAIT_NAMES = (TRAIT_SPACING, TRAIT_CREATION, TRAIT_USAGE_PRESSURE)
# Descriptive strength-confounding flag threshold (never decides the frozen
# Gold rule): a Gold fold correction correlating at least this strongly with
# the additive prediction flags main-effect/strength correlation.
STRENGTH_CORR_THRESHOLD = 0.25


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


# --- lineup keys and the sparsity audit ---------------------------------------

LineupKey = tuple[int, ...]


def lineup_key(players: Sequence[int]) -> LineupKey:
    """Order-invariant five-player key: the sorted player tuple."""
    key = tuple(sorted(int(p) for p in players))
    if len(key) != 5:
        raise ValueError(f"lineup must have five players, got {len(key)}")
    if len(set(key)) != 5:
        raise ValueError("lineup players must be distinct")
    return key


_K = TypeVar("_K", bound=Hashable)


def canonical_pair_key(lineup_a: _K, lineup_b: _K) -> tuple[_K, _K]:
    """Unordered opposing-lineup pair: the two lineup keys in canonical order."""
    return (lineup_a, lineup_b) if lineup_a <= lineup_b else (lineup_b, lineup_a)  # type: ignore[operator]


def audit_sparsity(
    records: Iterable[tuple[tuple[_K, _K], Hashable, float]],
) -> dict[str, Any]:
    """Single-game exposure share for unordered opposing-lineup pairs.

    ``records`` yields ``(pair_key, game_id, weighted_exposure)`` rows (one row
    per segment, or pre-aggregated per pair/game; weights are summed). A pair
    counts toward every game in which it has any record in the season. The
    audited quantity is the share of total weighted exposure belonging to pairs
    appearing in exactly one game that season.
    """
    games_by_pair: dict[tuple[Hashable, Hashable], set[Hashable]] = {}
    weight_by_pair: dict[tuple[Hashable, Hashable], float] = {}
    games_seen: set[Hashable] = set()
    total_records = 0
    for pair, game_id, weight in records:
        w = float(weight)
        if not math.isfinite(w) or w < 0:
            raise ValueError("audit weights must be finite and nonnegative")
        key = canonical_pair_key(pair[0], pair[1])
        games_by_pair.setdefault(key, set()).add(game_id)
        weight_by_pair[key] = weight_by_pair.get(key, 0.0) + w
        games_seen.add(game_id)
        total_records += 1
    total_weight = float(sum(weight_by_pair.values()))
    single = [pair for pair, games in games_by_pair.items() if len(games) == 1]
    single_weight = float(sum(weight_by_pair[pair] for pair in single))
    return {
        "total_weighted_exposure": total_weight,
        "single_game_weighted_exposure": single_weight,
        "share_single_game_weighted_exposure": (
            single_weight / total_weight if total_weight > 0 else None
        ),
        "n_pairs": len(games_by_pair),
        "n_single_game_pairs": len(single),
        "n_games": len(games_seen),
        "n_records": total_records,
    }


def audit_split_season(split_root: Path, source: Any) -> dict[str, Any]:
    """Sparsity audit for one split-ledger season (regular season only).

    Definition (frozen): segments are regular-season ``possession_segment``
    rows; the pair key is the unordered ``{home_lineup_id, away_lineup_id}``;
    a pair is single-game when its segments span exactly one distinct
    ``game_id`` in the season (zero-weight segments still register an
    appearance, contributing zero weight); exposure is ``possession_weight``.
    Manifest lineage and parquet hashes are verified before any read of data.
    """
    import duckdb

    split_dir = split_root / str(source.label)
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
    if not isinstance(outputs, dict) or "possession_segment" not in outputs:
        raise ValueError(f"{source.label}: split manifest missing possession_segment hash")
    _verify_file(
        split_dir / "possession_segment.parquet",
        str(outputs["possession_segment"]),
        what=f"{source.label} possession_segment",
    )
    con = duckdb.connect()
    con.execute("SET threads = 4")
    try:
        seg_path = str(split_dir / "possession_segment.parquet").replace("'", "''")
        rows = con.execute(
            "SELECT least(home_lineup_id, away_lineup_id), "
            "greatest(home_lineup_id, away_lineup_id), game_id, "
            f"sum(possession_weight) FROM read_parquet('{seg_path}') "
            "WHERE season_type = 'regular' GROUP BY 1, 2, 3"
        ).fetchall()
    finally:
        con.close()
    result = audit_sparsity(((str(a), str(b)), str(game), float(w)) for a, b, game, w in rows)
    return {
        "season_start_year": int(source.year),
        "label": str(source.label),
        "split_manifest_sha256": manifest_sha,
        "definition": (
            "regular segments; unordered {home_lineup_id, away_lineup_id}; "
            "single-game = exactly one distinct game_id (zero-weight segments "
            "register appearances); exposure = sum(possession_weight)"
        ),
        **result,
    }


# --- per-player and per-lineup traits -----------------------------------------

SkillMap = Mapping[str, float | None]


def _finite_value(value: float | None) -> float | None:
    return float(value) if value is not None and math.isfinite(float(value)) else None


def spacing_player(skill: SkillMap) -> float | None:
    """fg3_share * fg3_pct, or None when either channel is missing/non-finite."""
    share = _finite_value(skill.get("fg3_share"))
    pct = _finite_value(skill.get("fg3_pct"))
    if share is None or pct is None:
        return None
    return share * pct


def protection_player(skill: SkillMap) -> float | None:
    """dreb_per_36 + BLOCK_WEIGHT * blk_per_36, or None when either is missing."""
    dreb = _finite_value(skill.get("dreb_per_36"))
    blk = _finite_value(skill.get("blk_per_36"))
    if dreb is None or blk is None:
        return None
    return dreb + BLOCK_WEIGHT * blk


@dataclass(frozen=True)
class LineupTraits:
    """Order-invariant trait vector for one five-player lineup."""

    spacing: float | None = None
    creation_mean: float | None = None
    usage_hhi: float | None = None
    usage_sum_fga: float | None = None
    rim_protection: float | None = None
    pressure: float | None = None
    known_spacing: int = 0
    known_creation: int = 0
    known_usage: int = 0
    known_protection: int = 0
    known_pressure: int = 0


def _mean_or_none(values: Sequence[float], *, min_known: int = MIN_KNOWN_PLAYERS) -> float | None:
    if len(values) < min_known:
        return None
    return float(sum(values) / len(values))


def lineup_traits_from_skills(
    skills: Sequence[SkillMap],
) -> LineupTraits:
    """Aggregate five players' skill maps into a ``LineupTraits``.

    Every aggregate is a symmetric function (mean/sum/HHI) over the five
    players, so permuting the lineup cannot change the result. Non-finite
    skill values are treated as missing, never propagated.
    """
    if len(skills) != 5:
        raise ValueError(f"lineup traits need five players, got {len(skills)}")

    def known(channel: str) -> list[float]:
        vals: list[float] = []
        for s in skills:
            value = _finite_value(s.get(channel))
            if value is not None:
                vals.append(value)
        return vals

    spacing_vals = [v for s in skills if (v := spacing_player(s)) is not None]
    creation_vals = known("ast_per_36")
    usage_vals = known("fga_per_36")
    protection_vals = [v for s in skills if (v := protection_player(s)) is not None]
    pressure_vals = known("stl_per_36")

    usage_sum: float | None = None
    usage_hhi: float | None = None
    if len(usage_vals) >= MIN_KNOWN_PLAYERS:
        usage_sum = float(sum(usage_vals))
        if usage_sum > 0:
            usage_hhi = float(sum((v / usage_sum) ** 2 for v in usage_vals))
    return LineupTraits(
        spacing=_mean_or_none(spacing_vals),
        creation_mean=_mean_or_none(creation_vals),
        usage_hhi=usage_hhi,
        usage_sum_fga=usage_sum,
        rim_protection=_mean_or_none(protection_vals),
        pressure=_mean_or_none(pressure_vals),
        known_spacing=len(spacing_vals),
        known_creation=len(creation_vals),
        known_usage=len(usage_vals),
        known_protection=len(protection_vals),
        known_pressure=len(pressure_vals),
    )


def weighted_components(
    segment_traits: Sequence[LineupTraits],
    weights: Sequence[float],
) -> dict[str, float | None]:
    """possession_weight-weighted component means over available segments.

    Segments with zero weight contribute nothing. A component is available
    only when its available weight reaches ``MIN_AVAILABLE_WEIGHT``.
    """
    if len(segment_traits) != len(weights):
        raise ValueError("segment traits/weights misaligned")
    fields = (
        "spacing",
        "creation_mean",
        "usage_hhi",
        "usage_sum_fga",
        "rim_protection",
        "pressure",
    )
    out: dict[str, float | None] = {}
    for name in fields:
        num = 0.0
        avail = 0.0
        for traits, w in zip(segment_traits, weights, strict=True):
            weight = float(w)
            if not math.isfinite(weight) or weight <= 0:
                continue
            value = _finite_value(getattr(traits, name))
            if value is None:
                continue
            num += weight * value
            avail += weight
        out[name] = num / avail if avail >= MIN_AVAILABLE_WEIGHT and avail > 0 else None
    return out


# --- frozen interactions, shrinkage, bounded correction -----------------------


@dataclass(frozen=True)
class TraitState:
    """Downstream input: one offense and one defense lineup trait vector."""

    offense: LineupTraits
    defense: LineupTraits


@dataclass(frozen=True)
class TraitTerm:
    """One fitted interaction: coefficient plus training standardisation."""

    name: str
    coefficient: float = 0.0
    spacing_mean: float = 0.0
    spacing_sd: float = 1.0
    protection_mean: float = 0.0
    protection_sd: float = 1.0
    raw_mean: float = 0.0
    raw_sd: float = 1.0


@dataclass(frozen=True)
class ComplementarityModel:
    """Fitted trait terms. An empty model always corrects by exactly 0.0."""

    terms: tuple[TraitTerm, ...] = ()

    def term(self, name: str) -> TraitTerm | None:
        for item in self.terms:
            if item.name == name:
                return item
        return None


def _interaction_raw(
    name: str,
    own: LineupTraits,
    opp: LineupTraits,
    term: TraitTerm,
) -> float | None:
    """Frozen interaction value, or None when any input is missing/non-finite."""
    raw: float | None
    if name == TRAIT_SPACING:
        spacing = _finite_value(own.spacing)
        protection = _finite_value(opp.rim_protection)
        if spacing is None or protection is None:
            return None
        s_mean = _finite_value(term.spacing_mean)
        s_sd = _finite_value(term.spacing_sd)
        p_mean = _finite_value(term.protection_mean)
        p_sd = _finite_value(term.protection_sd)
        if s_mean is None or p_mean is None or s_sd is None or p_sd is None:
            return None
        if s_sd <= 0 or p_sd <= 0:
            return None
        raw = (spacing - s_mean) / s_sd - (protection - p_mean) / p_sd
    elif name == TRAIT_CREATION:
        creation = _finite_value(own.creation_mean)
        hhi = _finite_value(own.usage_hhi)
        if creation is None or hhi is None:
            return None
        raw = creation * hhi
    elif name == TRAIT_USAGE_PRESSURE:
        hhi = _finite_value(own.usage_hhi)
        pressure = _finite_value(opp.pressure)
        if hhi is None or pressure is None:
            return None
        raw = hhi * pressure
    else:
        return None
    return raw if math.isfinite(raw) else None


def trait_correction(
    state: TraitState | None,
    model: ComplementarityModel | None,
    *,
    max_abs: float = MAX_ABS_CORRECTION_PP100,
) -> float:
    """Bounded residual correction (points per 100) for one possession state.

    Zero-effect fallback: a missing state/model, absent traits, or zero
    coefficients all return exactly 0.0. The summed adjustment is clipped to
    ``[-max_abs, +max_abs]``. Non-finite inputs (traits, coefficients, or
    standardisation) are skipped, never propagated into the result.
    """
    if not math.isfinite(float(max_abs)) or float(max_abs) < 0:
        raise ValueError("max_abs must be finite and nonnegative")
    bound = float(max_abs)
    if state is None or model is None or not model.terms:
        return 0.0
    total = 0.0
    for term in model.terms:
        coef = _finite_value(term.coefficient)
        raw_mean = _finite_value(term.raw_mean)
        raw_sd = _finite_value(term.raw_sd)
        if coef is None or coef == 0.0 or raw_mean is None or raw_sd is None or raw_sd <= 0:
            continue
        raw = _interaction_raw(term.name, state.offense, state.defense, term)
        if raw is None:
            continue
        contribution = coef * (raw - raw_mean) / raw_sd
        if not math.isfinite(contribution):
            continue
        total += contribution
    if total > bound:
        return bound
    if total < -bound:
        return float(-bound)
    return float(total) if math.isfinite(total) else 0.0


@dataclass(frozen=True)
class TraitFit:
    term: TraitTerm
    coverage: float
    n_available: int
    n_total: int
    reason: str


def fit_trait_term(
    name: str,
    x_raw: NDArray[np.float64],
    residuals: NDArray[np.float64],
    *,
    spacing_mean: float = 0.0,
    spacing_sd: float = 1.0,
    protection_mean: float = 0.0,
    protection_sd: float = 1.0,
    ridge: float = TRAIT_RIDGE_LAMBDA,
    min_coverage: float = MIN_TRAIT_COVERAGE,
    min_available: int = MIN_TRAIN_AVAILABLE,
) -> TraitFit:
    """Ridge-shrunk coefficient for one standardised interaction.

    Unsupported groups (coverage below ``min_coverage``, too few available
    rows, or a degenerate training SD) get coefficient exactly 0.0.
    Unavailable rows (non-finite ``x_raw``) never enter the fit.
    """
    if x_raw.shape != residuals.shape:
        raise ValueError("interaction/residual arrays misaligned")
    n_total = int(len(x_raw))
    available = np.isfinite(x_raw) & np.isfinite(residuals)
    n_avail = int(np.count_nonzero(available))
    coverage = n_avail / n_total if n_total else 0.0
    base = TraitTerm(
        name=name,
        coefficient=0.0,
        spacing_mean=float(spacing_mean),
        spacing_sd=float(spacing_sd),
        protection_mean=float(protection_mean),
        protection_sd=float(protection_sd),
    )
    if n_total == 0:
        return TraitFit(base, 0.0, 0, 0, "unsupported_no_training_rows")
    if coverage < min_coverage:
        return TraitFit(base, coverage, n_avail, n_total, "unsupported_coverage_below_threshold")
    if n_avail < min_available:
        return TraitFit(base, coverage, n_avail, n_total, "unsupported_too_few_available_rows")
    x = x_raw[available]
    raw_mean = float(x.mean())
    raw_sd = float(x.std())
    if not math.isfinite(raw_sd) or raw_sd <= 0:
        return TraitFit(base, coverage, n_avail, n_total, "unsupported_degenerate_training_sd")
    z = (x - raw_mean) / raw_sd
    denom = float(z @ z) + float(ridge)
    coef = float(z @ residuals[available] / denom) if denom > 0 else 0.0
    term = TraitTerm(
        name=name,
        coefficient=coef,
        spacing_mean=float(spacing_mean),
        spacing_sd=float(spacing_sd),
        protection_mean=float(protection_mean),
        protection_sd=float(protection_sd),
        raw_mean=raw_mean,
        raw_sd=raw_sd,
    )
    return TraitFit(term, coverage, n_avail, n_total, "supported")


def apply_trait_term(
    term: TraitTerm,
    x_raw: NDArray[np.float64],
) -> tuple[NDArray[np.float64], NDArray[np.bool_]]:
    """Clipped corrections and a clipped-mask for one interaction array."""
    out = np.zeros(len(x_raw), dtype=np.float64)
    clipped = np.zeros(len(x_raw), dtype=bool)
    if term.coefficient == 0.0 or term.raw_sd <= 0:
        return out, clipped
    finite = np.isfinite(x_raw)
    if not finite.any():
        return out, clipped
    raw_corr = np.zeros(len(x_raw), dtype=np.float64)
    raw_corr[finite] = term.coefficient * (x_raw[finite] - term.raw_mean) / term.raw_sd
    clipped = finite & (np.abs(raw_corr) > MAX_ABS_CORRECTION_PP100)
    out = np.clip(raw_corr, -MAX_ABS_CORRECTION_PP100, MAX_ABS_CORRECTION_PP100)
    out[~finite] = 0.0
    return out, clipped


def raw_interaction_arrays(
    spacing_own: NDArray[np.float64],
    protection_opp: NDArray[np.float64],
    creation_own: NDArray[np.float64],
    usage_hhi_own: NDArray[np.float64],
    pressure_opp: NDArray[np.float64],
    *,
    spacing_term_stats: tuple[float, float] = (0.0, 1.0),
    protection_term_stats: tuple[float, float] = (0.0, 1.0),
) -> dict[str, NDArray[np.float64]]:
    """Frozen interaction values per trait (NaN where unavailable)."""
    spacing_mean, spacing_sd = spacing_term_stats
    protection_mean, protection_sd = protection_term_stats
    out: dict[str, NDArray[np.float64]] = {}
    if spacing_sd > 0 and protection_sd > 0:
        a = (spacing_own - spacing_mean) / spacing_sd - (protection_opp - protection_mean) / (
            protection_sd
        )
        ok = np.isfinite(spacing_own) & np.isfinite(protection_opp)
    else:
        a = np.full(len(spacing_own), np.nan)
        ok = np.zeros(len(spacing_own), dtype=bool)
    a = np.where(ok, a, np.nan)
    out[TRAIT_SPACING] = a
    b = creation_own * usage_hhi_own
    out[TRAIT_CREATION] = np.where(
        np.isfinite(creation_own) & np.isfinite(usage_hhi_own), b, np.nan
    )
    c = usage_hhi_own * pressure_opp
    out[TRAIT_USAGE_PRESSURE] = np.where(
        np.isfinite(usage_hhi_own) & np.isfinite(pressure_opp), c, np.nan
    )
    return out


def component_stats(values: NDArray[np.float64]) -> tuple[float, float]:
    """(mean, sd) over finite values; (0.0, 1.0) placeholder when degenerate."""
    finite = values[np.isfinite(values)]
    if len(finite) == 0:
        return 0.0, 1.0
    sd = float(finite.std())
    return float(finite.mean()), sd if sd > 0 else 1.0


# --- unseen-lineup slices ------------------------------------------------------


def classify_slices(
    dominant_offense_codes: NDArray[np.int64],
    dominant_pair_codes: NDArray[np.int64],
    seen_offense_codes: set[int],
    seen_pair_codes: set[int],
) -> dict[str, NDArray[np.bool_]]:
    """Unseen/repeat masks from dominant-segment lineup codes.

    A scored possession is classified by its highest-weight segment (first
    such segment on ties): ``unseen_offense`` when that offense lineup code
    never appears (positive weight) in training, ``repeat_offense`` otherwise;
    likewise for the unordered opposing pair (diagnostic).
    """
    if len(dominant_offense_codes) != len(dominant_pair_codes):
        raise ValueError("dominant code arrays misaligned")
    unseen_off = np.array([int(c) not in seen_offense_codes for c in dominant_offense_codes])
    unseen_pair = np.array([int(c) not in seen_pair_codes for c in dominant_pair_codes])
    return {
        "unseen_offense_lineup": unseen_off,
        "repeat_offense_lineup": ~unseen_off,
        "unseen_pair_diagnostic": unseen_pair,
        "repeat_pair_diagnostic": ~unseen_pair,
    }


# --- paired cluster bootstrap ---------------------------------------------------


def paired_cluster_contrast(
    y: NDArray[np.float64],
    candidate: NDArray[np.float64],
    control: NDArray[np.float64],
    game_codes: NDArray[np.int64],
    week_codes: NDArray[np.int64],
    *,
    draws: int = BOOTSTRAP_DRAWS,
    seed: int = BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """Paired MSE/mean-error deltas (candidate minus control=additive).

    Primary intervals resample whole games; week intervals are the sensitivity.
    Both use ``draws`` multinomial cluster resamples with the frozen seed.
    Level-free delta is a point diagnostic only (no interval; it is never the
    deciding metric).
    """
    if not (len(y) == len(candidate) == len(control) == len(game_codes) == len(week_codes)):
        raise ValueError("contrast arrays misaligned")
    n = int(len(y))
    if n == 0:
        return {"n": 0, "delta_mse": None, "delta_mean_error": None}
    cand_m = arm_metrics(y, candidate)
    ctrl_m = arm_metrics(y, control)
    d = (candidate - y) ** 2 - (control - y) ** 2
    e = candidate - control

    def boot(codes: NDArray[np.int64]) -> dict[str, list[float] | None]:
        uniq, inv = np.unique(codes, return_inverse=True)
        k = int(uniq.size)
        if k < 2 or draws <= 0:
            # Degenerate single-cluster resampling would return a point-mass
            # [val, val] interval; report no interval instead (#546 pattern).
            return {"mse": None, "mean_error": None}
        inv64 = inv.astype(np.int64)
        d_tot = np.bincount(inv64, weights=d, minlength=k)
        e_tot = np.bincount(inv64, weights=e, minlength=k)
        n_tot = np.bincount(inv64, minlength=k).astype(np.float64)
        rng = np.random.default_rng(seed)
        probs = np.full(k, 1.0 / k)
        boot_d = np.empty(draws)
        boot_e = np.empty(draws)
        done = 0
        while done < draws:
            take = min(500, draws - done)
            picks = rng.multinomial(k, probs, size=take).astype(np.float64)
            denom = picks @ n_tot
            boot_d[done : done + take] = (picks @ d_tot) / denom
            boot_e[done : done + take] = (picks @ e_tot) / denom
            done += take
        dlo, dhi = np.percentile(boot_d, [2.5, 97.5])
        elo, ehi = np.percentile(boot_e, [2.5, 97.5])
        return {"mse": [float(dlo), float(dhi)], "mean_error": [float(elo), float(ehi)]}

    game_boot = boot(np.asarray(game_codes, dtype=np.int64))
    week_boot = boot(np.asarray(week_codes, dtype=np.int64))
    level_free = None
    if cand_m["level_free_mse"] is not None and ctrl_m["level_free_mse"] is not None:
        level_free = float(cand_m["level_free_mse"] - ctrl_m["level_free_mse"])
    return {
        "n": n,
        "games": int(np.unique(game_codes).size),
        "weeks": int(np.unique(week_codes).size),
        "delta_mse": float(d.mean()),
        "game_ci95": game_boot["mse"],
        "week_ci95_sensitivity": week_boot["mse"],
        "delta_mean_error": float(e.mean()),
        "game_ci95_mean_error": game_boot["mean_error"],
        "week_ci95_mean_error_sensitivity": week_boot["mean_error"],
        "delta_level_free_mse_point_diagnostic": level_free,
        "mse_candidate_pp100": cand_m["mse"],
        "mse_control_pp100": ctrl_m["mse"],
        "mean_error_candidate_pp100": cand_m["mean_error_pred_minus_actual"],
        "mean_error_control_pp100": ctrl_m["mean_error_pred_minus_actual"],
    }


# --- skill snapshots at an origin ---------------------------------------------


def skill_rates_at(
    engine: WalkEngine,
    origin: date,
    season: int,
    params: Mapping[str, ChannelParams],
    player_ids: Sequence[int],
) -> dict[int, dict[str, float | None]]:
    """Selected-arm skill rates per player at ``origin`` (strictly earlier).

    ``WalkEngine.snapshot`` advances the engine to ``origin`` only with rows
    whose played and observed dates are strictly before it, so same-day and
    future games cannot enter. Fallback arms (no supported exposure) and
    missing rates become ``None``.
    """
    out: dict[int, dict[str, float | None]] = {}
    for pid in player_ids:
        state = engine.snapshot(str(pid), origin, season, params)
        rates: dict[str, float | None] = {}
        for channel in SKILL_CHANNELS:
            arm = state.channel(channel).arm(SELECTED_SKILL_ARM)
            rates[channel] = None if arm.fallback or arm.rate is None else float(arm.rate)
        out[int(pid)] = rates
    return out


# --- real-data panel: possessions + traits ------------------------------------


@dataclass
class PossessionPanel:
    season: NDArray[np.int64]
    known_ord: NDArray[np.int64]
    is_playoff: NDArray[np.bool_]
    week_ord: NDArray[np.int64]
    game_code: NDArray[np.int64]
    y_pp100: NDArray[np.float64]
    seg_possession: NDArray[np.int64]
    seg_share: NDArray[np.float64]
    seg_offense: NDArray[np.int32]
    seg_defense: NDArray[np.int32]
    player_ids: tuple[int, ...]


@dataclass
class TraitPanel:
    spacing_own: NDArray[np.float64]
    creation_own: NDArray[np.float64]
    usage_hhi_own: NDArray[np.float64]
    protection_def: NDArray[np.float64]
    pressure_def: NDArray[np.float64]
    seg_offense_code: NDArray[np.int64]
    seg_pair_code: NDArray[np.int64]
    dominant_offense_code: NDArray[np.int64]
    dominant_pair_code: NDArray[np.int64]


def load_possessions(
    data_root: Path,
    split_root: Path,
    years: Sequence[int],
) -> PossessionPanel:
    """Load canonical split-ledger possessions via the #547 loader machinery."""
    from bil.models.lebron.luck import season_sources

    sources = {s.year: s for s in season_sources()}
    season_parts: list[NDArray[np.int64]] = []
    known_parts: list[NDArray[np.int64]] = []
    playoff_parts: list[NDArray[np.bool_]] = []
    week_parts: list[NDArray[np.int64]] = []
    game_parts: list[NDArray[np.int64]] = []
    y_parts: list[NDArray[np.float64]] = []
    seg_poss_parts: list[NDArray[np.int64]] = []
    seg_share_parts: list[NDArray[np.float64]] = []
    seg_off_parts: list[NDArray[np.int32]] = []
    seg_def_parts: list[NDArray[np.int32]] = []
    offset = 0
    for year in sorted(years):
        source = sources.get(year)
        if source is None:
            raise ValueError(f"season_sources() missing {year}")
        season_data = _load_season(
            data_root, split_root, source, store_possessions=True, ft_evidence=None
        )
        meta: list[dict[str, Any]] = season_data.audit.pop("_poss_meta")
        season_parts.append(np.full(len(meta), year, dtype=np.int64))
        known_parts.append(np.asarray([m["known_day"].toordinal() for m in meta], dtype=np.int64))
        playoff_parts.append(np.asarray([m["season_type"] == "playoffs" for m in meta], dtype=bool))
        week_parts.append(
            np.asarray([monday_week(m["known_day"]).toordinal() for m in meta], dtype=np.int64)
        )
        game_parts.append(np.asarray([int(m["game_id"]) for m in meta], dtype=np.int64))
        y_parts.append(np.asarray([m["control_points"] for m in meta], dtype=np.float64) * 100.0)
        if season_data.seg_possession is None or season_data.seg_share is None:
            raise ValueError(f"{source.label}: segment arrays missing")
        seg_poss_parts.append(np.asarray(season_data.seg_possession, dtype=np.int64) + offset)
        seg_share_parts.append(np.asarray(season_data.seg_share, dtype=np.float64))
        seg_off_parts.append(np.asarray(season_data.seg_offense, dtype=np.int32))
        seg_def_parts.append(np.asarray(season_data.seg_defense, dtype=np.int32))
        offset += int(season_data.n_possessions)
        del season_data
    seg_off = np.concatenate(seg_off_parts) if seg_off_parts else np.zeros((0, 5), dtype=np.int32)
    seg_def = np.concatenate(seg_def_parts) if seg_def_parts else np.zeros((0, 5), dtype=np.int32)
    player_ids = tuple(
        int(p) for p in np.unique(np.concatenate([seg_off.ravel(), seg_def.ravel()]))
    )
    return PossessionPanel(
        season=np.concatenate(season_parts),
        known_ord=np.concatenate(known_parts),
        is_playoff=np.concatenate(playoff_parts),
        week_ord=np.concatenate(week_parts),
        game_code=np.concatenate(game_parts),
        y_pp100=np.concatenate(y_parts),
        seg_possession=np.concatenate(seg_poss_parts),
        seg_share=np.concatenate(seg_share_parts),
        seg_offense=seg_off,
        seg_defense=seg_def,
        player_ids=player_ids,
    )


def compute_possession_traits(
    panel: PossessionPanel,
    player_games: Sequence[PlayerGame],
    params: Mapping[str, ChannelParams],
) -> TraitPanel:
    """Weighted possession traits from strictly-earlier WalkEngine snapshots.

    Possessions are processed in ascending ``known_day`` order (the engine is
    monotonic). On each date the engine is advanced to that date, the
    every player appearing in that date's possessions is snapshotted once,
    and segment lineup traits are cached per distinct sorted lineup for the
    date.
    """
    n_poss = int(len(panel.y_pp100))
    n_seg = int(len(panel.seg_share))
    # Fail loudly on malformed panels: segment possession indices must be
    # non-decreasing (segments grouped by possession, as the loader emits),
    # and each known_day must belong to exactly one season.
    if len(panel.seg_possession) > 1 and bool(np.any(np.diff(panel.seg_possession) < 0)):
        raise ValueError("seg_possession must be non-decreasing (segments grouped by possession)")
    season_by_day: dict[int, int] = {}
    for day_ord, season_year in zip(panel.known_ord.tolist(), panel.season.tolist(), strict=True):
        prior = season_by_day.setdefault(int(day_ord), int(season_year))
        if prior != int(season_year):
            raise ValueError("each known_day must belong to exactly one season")
    seg_counts = np.bincount(panel.seg_possession, minlength=n_poss)
    seg_starts = np.concatenate([[0], np.cumsum(seg_counts)]).astype(np.int64)

    def nan_arr() -> NDArray[np.float64]:
        return np.full(n_poss, np.nan, dtype=np.float64)

    spacing_own, creation_own = nan_arr(), nan_arr()
    usage_hhi_own = nan_arr()
    protection_def, pressure_def = nan_arr(), nan_arr()
    seg_off_code = np.full(n_seg, -1, dtype=np.int64)
    seg_pair_code = np.full(n_seg, -1, dtype=np.int64)
    dominant_off = np.full(n_poss, -1, dtype=np.int64)
    dominant_pair = np.full(n_poss, -1, dtype=np.int64)
    off_code_of: dict[LineupKey, int] = {}
    pair_code_of: dict[tuple[LineupKey, LineupKey], int] = {}

    engine = WalkEngine(player_games)
    order = np.argsort(panel.known_ord, kind="stable")
    idx = 0
    while idx < n_poss:
        day_ord = int(panel.known_ord[order[idx]])
        group: list[int] = []
        while idx < n_poss and int(panel.known_ord[order[idx]]) == day_ord:
            group.append(int(order[idx]))
            idx += 1
        origin = date.fromordinal(day_ord)
        season_year = int(panel.season[group[0]])
        engine.advance_to(origin)
        appearing: set[int] = set()
        for poss in group:
            s0, s1 = int(seg_starts[poss]), int(seg_starts[poss + 1])
            if s1 > s0:
                appearing.update(int(p) for p in np.unique(panel.seg_offense[s0:s1]))
                appearing.update(int(p) for p in np.unique(panel.seg_defense[s0:s1]))
        snapshot_ids = sorted(appearing)
        rates = skill_rates_at(engine, origin, season_year, params, snapshot_ids)
        lineup_cache: dict[LineupKey, LineupTraits] = {}

        def traits_for(key: LineupKey) -> LineupTraits:
            cached = lineup_cache.get(key)
            if cached is not None:
                return cached
            skills = [rates.get(pid, {}) for pid in key]
            made = lineup_traits_from_skills(skills)
            lineup_cache[key] = made
            return made

        for poss in group:
            s0, s1 = int(seg_starts[poss]), int(seg_starts[poss + 1])
            off_traits: list[LineupTraits] = []
            def_traits: list[LineupTraits] = []
            weights: list[float] = []
            best_idx = -1
            best_w = -1.0
            for s in range(s0, s1):
                w = float(panel.seg_share[s])
                off_key = lineup_key([int(p) for p in panel.seg_offense[s]])
                def_key = lineup_key([int(p) for p in panel.seg_defense[s]])
                pair = canonical_pair_key(off_key, def_key)
                if off_key not in off_code_of:
                    off_code_of[off_key] = len(off_code_of)
                if pair not in pair_code_of:
                    pair_code_of[pair] = len(pair_code_of)
                seg_off_code[s] = off_code_of[off_key]
                seg_pair_code[s] = pair_code_of[pair]
                if w > 0:
                    off_traits.append(traits_for(off_key))
                    def_traits.append(traits_for(def_key))
                    weights.append(w)
                    if w > best_w:
                        best_w = w
                        best_idx = s
            if best_idx >= 0:
                dominant_off[poss] = int(seg_off_code[best_idx])
                dominant_pair[poss] = int(seg_pair_code[best_idx])
            own = weighted_components(off_traits, weights)
            dfn = weighted_components(def_traits, weights)
            spacing_own[poss] = own["spacing"] if own["spacing"] is not None else np.nan
            creation_own[poss] = (
                own["creation_mean"] if own["creation_mean"] is not None else np.nan
            )
            usage_hhi_own[poss] = own["usage_hhi"] if own["usage_hhi"] is not None else np.nan
            protection_def[poss] = (
                dfn["rim_protection"] if dfn["rim_protection"] is not None else np.nan
            )
            pressure_def[poss] = dfn["pressure"] if dfn["pressure"] is not None else np.nan
    return TraitPanel(
        spacing_own=spacing_own,
        creation_own=creation_own,
        usage_hhi_own=usage_hhi_own,
        protection_def=protection_def,
        pressure_def=pressure_def,
        seg_offense_code=seg_off_code,
        seg_pair_code=seg_pair_code,
        dominant_offense_code=dominant_off,
        dominant_pair_code=dominant_pair,
    )


# --- fold evaluation ------------------------------------------------------------


def _sub_design(
    panel: PossessionPanel, mask: NDArray[np.bool_]
) -> tuple[csr_matrix, NDArray[np.int64]]:
    rows_present = np.flatnonzero(mask)
    remap = np.full(len(panel.y_pp100), -1, dtype=np.int64)
    remap[rows_present] = np.arange(len(rows_present))
    seg_mask = mask[panel.seg_possession]
    local_idx = remap[panel.seg_possession[seg_mask]]
    matrix = build_fractional_design(
        local_idx,
        panel.seg_share[seg_mask],
        panel.seg_offense[seg_mask].astype(np.int64),
        panel.seg_defense[seg_mask].astype(np.int64),
        panel.player_ids,
        len(rows_present),
    )
    return matrix, rows_present


def _slice_contrast(
    y: NDArray[np.float64],
    additive: NDArray[np.float64],
    candidate: NDArray[np.float64],
    game_codes: NDArray[np.int64],
    week_codes: NDArray[np.int64],
    mask: NDArray[np.bool_],
    *,
    draws: int,
) -> dict[str, Any]:
    if not mask.any():
        return {"n": 0, "delta_mse": None, "note": "empty_slice"}
    return paired_cluster_contrast(
        y[mask], candidate[mask], additive[mask], game_codes[mask], week_codes[mask], draws=draws
    )


def evaluate_panel(
    panel: PossessionPanel,
    traits: TraitPanel,
    *,
    eval_seasons: Sequence[int] = (2023, 2024, 2025),
    bootstrap_draws: int = BOOTSTRAP_DRAWS,
) -> dict[str, Any]:
    """Expanding-window additive reference plus one-trait corrections per fold."""
    cfg = LuckConfig(
        offense_ridge=OFFENSE_RIDGE, defense_ridge=DEFENSE_RIDGE, temporal_days=TEMPORAL_DAYS
    )
    folds: dict[str, Any] = {}
    pooled_store: dict[str, dict[str, list[Any]]] = {
        name: {"y": [], "additive": [], "candidate": [], "games": [], "weeks": [], "unseen": []}
        for name in TRAIT_NAMES
    }
    for eval_year in eval_seasons:
        season_mask = panel.season == eval_year
        if not season_mask.any():
            continue
        cutoff = int(panel.known_ord[season_mask].min())
        train_mask = (panel.known_ord < cutoff) & (panel.known_ord >= cutoff - TEMPORAL_DAYS)
        eval_mask = season_mask & ~panel.is_playoff
        train_matrix, train_rows = _sub_design(panel, train_mask)
        score_matrix, score_rows = _sub_design(panel, eval_mask)
        intercept, effects = fit_effects(
            train_matrix, panel.player_ids, panel.y_pp100[train_rows], cfg
        )
        pred_eval = predict_effects(intercept, effects, score_matrix)
        pred_train = predict_effects(intercept, effects, train_matrix)
        train_pos = {int(r): i for i, r in enumerate(train_rows.tolist())}
        train_reg_rows = np.array(
            [r for r in train_rows.tolist() if not panel.is_playoff[int(r)]], dtype=np.int64
        )
        train_reg_pos = np.array([train_pos[int(r)] for r in train_reg_rows.tolist()])
        resid_reg = panel.y_pp100[train_reg_rows] - pred_train[train_reg_pos]

        def arrays_for(
            rows: NDArray[np.int64], stats: tuple[tuple[float, float], tuple[float, float]]
        ) -> dict[str, NDArray[np.float64]]:
            return raw_interaction_arrays(
                traits.spacing_own[rows],
                traits.protection_def[rows],
                traits.creation_own[rows],
                traits.usage_hhi_own[rows],
                traits.pressure_def[rows],
                spacing_term_stats=stats[0],
                protection_term_stats=stats[1],
            )

        spacing_stats = component_stats(traits.spacing_own[train_reg_rows])
        protection_stats = component_stats(traits.protection_def[train_reg_rows])
        x_train = arrays_for(train_reg_rows, (spacing_stats, protection_stats))
        x_eval = arrays_for(score_rows, (spacing_stats, protection_stats))

        seg_train_mask = (panel.seg_share > 0) & train_mask[panel.seg_possession]
        seen_off = {int(c) for c in traits.seg_offense_code[seg_train_mask].tolist()}
        seen_pair = {int(c) for c in traits.seg_pair_code[seg_train_mask].tolist()}
        slices_mask = classify_slices(
            traits.dominant_offense_code[score_rows],
            traits.dominant_pair_code[score_rows],
            seen_off,
            seen_pair,
        )
        y_eval = panel.y_pp100[score_rows]
        fold: dict[str, Any] = {
            "cutoff_known_day": date.fromordinal(cutoff).isoformat(),
            "train_possessions_all": int(len(train_rows)),
            "train_possessions_regular": int(len(train_reg_rows)),
            "eval_possessions_regular": int(len(score_rows)),
            "spacing_component_stats_train": {"mean": spacing_stats[0], "sd": spacing_stats[1]},
            "protection_component_stats_train": {
                "mean": protection_stats[0],
                "sd": protection_stats[1],
            },
            "seen_offense_lineups_train": len(seen_off),
            "seen_pairs_train": len(seen_pair),
            "additive_metrics_eval": arm_metrics(y_eval, pred_eval),
            "traits": {},
        }
        is_gold = eval_year in GOLD_SEASONS
        for name in TRAIT_NAMES:
            fit = fit_trait_term(
                name,
                x_train[name],
                resid_reg,
                spacing_mean=spacing_stats[0],
                spacing_sd=spacing_stats[1],
                protection_mean=protection_stats[0],
                protection_sd=protection_stats[1],
            )
            corr_eval, clipped_eval = apply_trait_term(fit.term, x_eval[name])
            pred_trait = pred_eval + corr_eval
            avail_eval = np.isfinite(x_eval[name])
            if avail_eval.any() and float(corr_eval.std()) > 0 and float(pred_eval.std()) > 0:
                corr_with_add = float(np.corrcoef(corr_eval, pred_eval)[0, 1])
            else:
                corr_with_add = None
            trait_block: dict[str, Any] = {
                "fit": {
                    "coefficient_pp100_per_sd": fit.term.coefficient,
                    "raw_mean_train": fit.term.raw_mean,
                    "raw_sd_train": fit.term.raw_sd,
                    "coverage_train_regular": fit.coverage,
                    "n_available_train": fit.n_available,
                    "n_train_regular": fit.n_total,
                    "reason": fit.reason,
                },
                "eval_correction": {
                    "mean": float(corr_eval.mean()) if len(corr_eval) else None,
                    "sd": float(corr_eval.std()) if len(corr_eval) else None,
                    "min": float(np.min(corr_eval)) if len(corr_eval) else None,
                    "max": float(np.max(corr_eval)) if len(corr_eval) else None,
                    "clip_rate_all_eval": float(clipped_eval.mean()) if len(clipped_eval) else None,
                    "clip_rate_available_eval": (
                        float(clipped_eval[avail_eval].mean()) if avail_eval.any() else None
                    ),
                    "available_share_eval": float(avail_eval.mean()) if len(avail_eval) else None,
                    "corr_with_additive_pred_eval_diagnostic": corr_with_add,
                },
                "slices": {},
            }
            all_mask = np.ones(len(score_rows), dtype=bool)
            for slice_name, mask in (
                ("all_regular", all_mask),
                ("unseen_offense_lineup", slices_mask["unseen_offense_lineup"]),
                ("repeat_offense_lineup", slices_mask["repeat_offense_lineup"]),
                ("unseen_pair_diagnostic", slices_mask["unseen_pair_diagnostic"]),
                ("repeat_pair_diagnostic", slices_mask["repeat_pair_diagnostic"]),
            ):
                trait_block["slices"][slice_name] = _slice_contrast(
                    y_eval,
                    pred_eval,
                    pred_trait,
                    panel.game_code[score_rows],
                    panel.week_ord[score_rows],
                    mask,
                    draws=bootstrap_draws,
                )
            fold["traits"][name] = trait_block
            if is_gold:
                store = pooled_store[name]
                store["y"].append(y_eval)
                store["additive"].append(pred_eval)
                store["candidate"].append(pred_trait)
                store["games"].append(panel.game_code[score_rows])
                store["weeks"].append(panel.week_ord[score_rows])
                store["unseen"].append(slices_mask["unseen_offense_lineup"])
        folds[str(eval_year)] = fold

    gold: dict[str, Any] = {}
    for name in TRAIT_NAMES:
        store = pooled_store[name]
        if not store["y"]:
            gold[name] = {"note": "no_gold_folds_evaluated"}
            continue
        y = np.concatenate(store["y"])
        additive = np.concatenate(store["additive"])
        candidate = np.concatenate(store["candidate"])
        games = np.concatenate(store["games"])
        weeks = np.concatenate(store["weeks"])
        unseen = np.concatenate(store["unseen"])
        gold[name] = {
            "all_regular": _slice_contrast(
                y,
                additive,
                candidate,
                games,
                weeks,
                np.ones(len(y), dtype=bool),
                draws=bootstrap_draws,
            ),
            "unseen_offense_lineup": _slice_contrast(
                y, additive, candidate, games, weeks, unseen, draws=bootstrap_draws
            ),
            "repeat_offense_lineup": _slice_contrast(
                y, additive, candidate, games, weeks, ~unseen, draws=bootstrap_draws
            ),
        }
    verdicts = {name: _trait_verdict(name, gold.get(name, {}), folds) for name in TRAIT_NAMES}
    return {"folds": folds, "gold_pooled": gold, "verdicts": verdicts}


def _trait_verdict(
    name: str,
    gold_block: Mapping[str, Any],
    folds: Mapping[str, Any],
) -> dict[str, Any]:
    """Frozen verdict rule on Gold pooled (Silver never decides).

    The ``supported`` boolean, label precedence, and falsification flags are
    exactly the frozen Gold-pooled rule. Per-fold stability (including the
    exposed Silver fold) and form/strength diagnostics are carried as
    descriptive structured fields alongside it; they differ per trait and
    never feed the boolean.
    """
    all_c = gold_block.get("all_regular") or {}
    unseen_c = gold_block.get("unseen_offense_lineup") or {}
    repeat_c = gold_block.get("repeat_offense_lineup") or {}
    delta = all_c.get("delta_mse")
    ci = all_c.get("game_ci95") or [None, None]
    unseen_delta = unseen_c.get("delta_mse")
    repeat_delta = repeat_c.get("delta_mse")
    level_free = all_c.get("delta_level_free_mse_point_diagnostic")
    supported = (
        delta is not None
        and delta < 0
        and ci[1] is not None
        and ci[1] < 0
        and unseen_delta is not None
        and unseen_delta < 0
        and level_free is not None
        and level_free < 0
    )
    falsification: dict[str, bool] = {
        "repeat_only_gain": bool(
            unseen_delta is not None
            and unseen_delta >= 0
            and repeat_delta is not None
            and repeat_delta < 0
        ),
        "level_confounded": bool(
            delta is not None and delta < 0 and (level_free is None or level_free >= 0)
        ),
        "identity_memorization_risk": bool(
            delta is not None and delta < 0 and (unseen_delta is None or unseen_delta >= 0)
        ),
    }
    if supported:
        label = "supported_descriptive_gold_only"
        lead = (
            "Gold pooled MSE gain with game-CI upper < 0, negative unseen-lineup "
            "slice, and negative level-free delta. Retrospective development "
            "evidence only (Gold folds previously inspected); not prospective."
        )
    elif falsification["repeat_only_gain"]:
        label = "falsified_repeat_only_gain"
        lead = "Gain is confined to repeat lineups; transferable complementarity rejected."
    elif falsification["level_confounded"]:
        label = "falsified_level_confounded"
        lead = "Raw MSE gain vanishes at level-free point estimate; strength/level confound."
    elif falsification["identity_memorization_risk"]:
        label = "falsified_unseen_lineups_do_not_gain"
        lead = "No gain on lineups unseen in training; identity memorisation cannot be excluded."
    else:
        label = "not_supported"
        lead = "No supported Gold gain under the frozen rule; retain the additive reference."

    def fold_slice(year: int, slice_name: str) -> dict[str, Any]:
        block = folds.get(str(year)) or {}
        traits_block = block.get("traits") or {}
        trait_block = traits_block.get(name) or {}
        slices = trait_block.get("slices") or {}
        result: dict[str, Any] = slices.get(slice_name) or {}
        return result

    def fold_corr(year: int) -> float | None:
        block = folds.get(str(year)) or {}
        traits_block = block.get("traits") or {}
        trait_block = traits_block.get(name) or {}
        corr_block = trait_block.get("eval_correction") or {}
        value = corr_block.get("corr_with_additive_pred_eval_diagnostic")
        return float(value) if value is not None else None

    def fold_detail(year: int) -> dict[str, Any]:
        all_c = fold_slice(year, "all_regular")
        unseen_block = fold_slice(year, "unseen_offense_lineup")
        return {
            "n": all_c.get("n"),
            "delta_mse": all_c.get("delta_mse"),
            "game_ci95": all_c.get("game_ci95"),
            "week_ci95_sensitivity": all_c.get("week_ci95_sensitivity"),
            "unseen_delta_mse": unseen_block.get("delta_mse"),
            "corr_with_additive_pred_eval_diagnostic": fold_corr(year),
        }

    gold_detail = {str(y): fold_detail(y) for y in GOLD_SEASONS if str(y) in folds}
    gold_crossing = [
        int(y)
        for y, detail in gold_detail.items()
        if detail["game_ci95"] is None or detail["game_ci95"][0] <= 0 <= detail["game_ci95"][1]
    ]
    silver_detail: dict[str, Any] | None = None
    for year in SILVER_SEASONS:
        if str(year) in folds:
            silver_detail = fold_detail(year)
            break
    silver_harmful = bool(
        silver_detail is not None
        and silver_detail["delta_mse"] is not None
        and silver_detail["delta_mse"] > 0
        and silver_detail["game_ci95"] is not None
        and silver_detail["game_ci95"][0] > 0
    )
    corr_by_fold = {
        str(y): fold_corr(y) for y in sorted(int(k) for k in folds) if fold_corr(y) is not None
    }
    gold_corr_abs: list[float] = []
    for y in GOLD_SEASONS:
        corr_value = corr_by_fold.get(str(y))
        if corr_value is not None:
            gold_corr_abs.append(abs(corr_value))
    max_abs_gold_corr = max(gold_corr_abs) if gold_corr_abs else None
    uncentred = name in (TRAIT_CREATION, TRAIT_USAGE_PRESSURE)
    strength_correlated = bool(
        uncentred and max_abs_gold_corr is not None and max_abs_gold_corr >= STRENGTH_CORR_THRESHOLD
    )
    if strength_correlated:
        attribution = "unestablished_strength_correlated"
    elif uncentred:
        attribution = "uncentred_product_low_empirical_correlation"
    else:
        attribution = "centred_difference_form"
    if silver_harmful:
        carry_forward = "do_not_carry_forward_without_new_frozen_test"
    elif supported:
        carry_forward = "descriptive_gold_support_retrospective_only"
    else:
        carry_forward = "retain_additive_reference"
    note = (
        f"{name}: {lead} Silver/gold-fold diagnostics are descriptive and never "
        f"decide this frozen rule. Gold folds with game CI crossing zero: "
        f"{gold_crossing}. Silver exposed delta_mse="
        f"{silver_detail['delta_mse'] if silver_detail else None} game_ci95="
        f"{silver_detail['game_ci95'] if silver_detail else None} "
        f"silver_harmful_reversal_descriptive={silver_harmful}. "
        f"Interaction form: {'uncentred raw product' if uncentred else 'centred difference'}; "
        f"corr with additive pred by fold={corr_by_fold}; "
        f"main_effect_strength_correlated={strength_correlated}; "
        f"pure-interaction attribution: {attribution}. "
        f"Carry-forward recommendation: {carry_forward}."
    )
    return {
        "trait": name,
        "verdict": label,
        "note": note,
        "supported_descriptive": bool(supported),
        "falsification": falsification,
        "gold_delta_mse": delta,
        "gold_game_ci95": ci,
        "gold_unseen_delta_mse": unseen_delta,
        "gold_repeat_delta_mse": repeat_delta,
        "gold_level_free_delta_point": level_free,
        "season_stability_descriptive": {
            "gold_folds": gold_detail,
            "gold_folds_with_game_ci_crossing_zero": gold_crossing,
            "silver_exposed": silver_detail,
            "silver_harmful_reversal_descriptive": silver_harmful,
            "note": (
                "Descriptive per-fold stability only; the frozen Gold-pooled "
                "rule above is unchanged and Silver never decides it."
            ),
        },
        "form_and_strength_caveat": {
            "interaction_form": "uncentred_raw_product" if uncentred else "centred_difference",
            "uncentred_raw_product": uncentred,
            "corr_with_additive_pred_eval_diagnostic_by_fold": corr_by_fold,
            "max_abs_corr_gold_folds": max_abs_gold_corr,
            "strength_correlation_threshold": STRENGTH_CORR_THRESHOLD,
            "main_effect_strength_correlated": strength_correlated,
            "pure_interaction_attribution": attribution,
        },
        "carry_forward_recommendation": carry_forward,
    }


# --- evidence orchestration -----------------------------------------------------


def run_evidence(
    data_root: Path,
    split_root: Path,
    *,
    bootstrap_draws: int = BOOTSTRAP_DRAWS,
    eval_seasons: Sequence[int] = (2023, 2024, 2025),
    audit_seasons: Sequence[int] = (2018, 2019, 2020, 2021, 2022, 2023, 2024, 2025),
    audit_only: bool = False,
) -> dict[str, Any]:
    """Full pinned replay. Returns the evidence dict (caller writes it)."""
    from bil.models.lebron.luck import season_sources

    started = time.perf_counter()
    sources = {s.year: s for s in season_sources()}
    audit: dict[str, Any] = {}
    for year in audit_seasons:
        source = sources.get(year)
        if source is None:
            raise ValueError(f"season_sources() missing audit season {year}")
        if not (split_root / source.label / "possession_segment.parquet").is_file():
            raise ValueError(f"{source.label}: split possession_segment missing under {split_root}")
        audit[source.label] = audit_split_season(split_root, source)
    summary: dict[str, Any] = {
        "version": VERSION,
        "module_sha256": _sha256_file(Path(__file__)),
        "evidence_label": EVIDENCE_LABEL,
        "frozen_design": {
            "offense_ridge": OFFENSE_RIDGE,
            "defense_ridge": DEFENSE_RIDGE,
            "temporal_days_W2": TEMPORAL_DAYS,
            "max_abs_correction_pp100": MAX_ABS_CORRECTION_PP100,
            "trait_ridge_lambda": TRAIT_RIDGE_LAMBDA,
            "min_known_players": MIN_KNOWN_PLAYERS,
            "min_trait_coverage": MIN_TRAIT_COVERAGE,
            "min_train_available": MIN_TRAIN_AVAILABLE,
            "min_available_weight": MIN_AVAILABLE_WEIGHT,
            "block_weight": BLOCK_WEIGHT,
            "skill_arm": SELECTED_SKILL_ARM,
            "skill_channels": list(SKILL_CHANNELS),
            "spacing_player": "fg3_share * fg3_pct",
            "rim_protection_player": "dreb_per_36 + 2.0 * blk_per_36",
            "interactions": {
                TRAIT_SPACING: "z(spacing_own) - z(rim_protection_opp)",
                TRAIT_CREATION: "creation_mean_own * usage_hhi_own",
                TRAIT_USAGE_PRESSURE: "usage_hhi_own * pressure_opp",
            },
            "additive_reference": "raw control points x100, #547 fit_effects/predict_effects",
            "training_window": "known_day in [cutoff-730, cutoff), cutoff = eval season first known_day",
            "eval_scoring": "regular-season possessions only; Gold 2023-24+2024-25 pooled primary; Silver 2025-26 exposed descriptive",
            "bootstrap": {
                "draws": bootstrap_draws,
                "seed": BOOTSTRAP_SEED,
                "primary": "whole_game",
                "sensitivity": "monday_sunday_eastern_week",
            },
            "claim_boundary": "observed-lineup diagnostics only; no pregame projection",
        },
        "audit": audit,
        "audit_reproduction_2025_26_share": (
            audit.get("2025-26", {}).get("share_single_game_weighted_exposure")
        ),
        "audit_claimed_2025_26_share": 0.9803,
    }
    if audit_only:
        summary["evaluation"] = {"skipped": "audit_only"}
        summary["runtime_seconds"] = round(time.perf_counter() - started, 3)
        return summary

    min_year = min(int(y) for y in eval_seasons) - 2
    max_year = max(int(y) for y in eval_seasons)
    load_years = [y for y in range(min_year, max_year + 1) if y in sources]
    panel = load_possessions(data_root, split_root, load_years)
    skills_seasons = [y for y in SKILLS_SEASONS if y <= max_year]
    player_games, skills_info = load_player_games(data_root, skills_seasons)
    fit = fit_params(player_games)
    params_report = {
        name: {"half_life_days": p.half_life_days, "k": p.k, "fit_rows": p.fit_rows}
        for name, p in sorted(fit.params.items())
    }
    trait_panel = compute_possession_traits(panel, player_games, fit.params)
    evaluation = evaluate_panel(
        panel, trait_panel, eval_seasons=eval_seasons, bootstrap_draws=bootstrap_draws
    )
    summary["skills"] = {
        "seasons": skills_seasons,
        "player_games": len(player_games),
        "load_info_seasons": sorted(skills_info.get("seasons", {}).keys()),
        "skill_params_fit_2019_2020": params_report,
        "note": "fit_params selects on 2019-20 targets only (frozen #546 grid); snapshots strictly earlier at each possession known_day",
    }
    summary["panel"] = {
        "load_years": load_years,
        "possessions": int(len(panel.y_pp100)),
        "segments": int(len(panel.seg_share)),
        "players": len(panel.player_ids),
        "possessions_by_season": {
            str(y): int(np.count_nonzero(panel.season == y)) for y in load_years
        },
        "regular_possessions_by_season": {
            str(y): int(np.count_nonzero((panel.season == y) & ~panel.is_playoff))
            for y in load_years
        },
        "trait_availability_share": {
            comp: float(np.isfinite(arr).mean()) if len(arr) else None
            for comp, arr in (
                ("spacing_own", trait_panel.spacing_own),
                ("creation_own", trait_panel.creation_own),
                ("usage_hhi_own", trait_panel.usage_hhi_own),
                ("protection_def", trait_panel.protection_def),
                ("pressure_def", trait_panel.pressure_def),
            )
        },
    }
    summary["evaluation"] = evaluation
    summary["bootstrap"] = {"draws": bootstrap_draws, "seed": BOOTSTRAP_SEED}
    summary["runtime_seconds"] = round(time.perf_counter() - started, 3)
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
    parser.add_argument("--eval-seasons", type=int, nargs="+", default=[2023, 2024, 2025])
    parser.add_argument("--audit-only", action="store_true")
    args = parser.parse_args(argv)
    output = args.output.resolve()
    if output.exists():
        raise FileExistsError(f"refusing to overwrite evidence output {output}")
    summary = run_evidence(
        args.data_root.resolve(),
        args.split_root.resolve(),
        bootstrap_draws=int(args.bootstrap_draws),
        eval_seasons=tuple(int(y) for y in args.eval_seasons),
        audit_only=bool(args.audit_only),
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8") as handle:
        json.dump(summary, handle, indent=2, sort_keys=True)
        handle.write("\n")
    print(
        json.dumps(
            {
                "version": summary["version"],
                "audit_reproduction_2025_26_share": summary.get("audit_reproduction_2025_26_share"),
                "runtime_seconds": summary["runtime_seconds"],
                "output": str(output),
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
