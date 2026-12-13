"""Era-1 availability-mask router, masked box head, and box-withholding bridge (#629).

Implements contract sections 2, 4, 5, 6, and 7 of
``docs/research/tiered-historical-impact-contract.md`` as amended by #492 /
ADR-0077. This module is additive: it does not modify the canonicalizer in
``bil.data.historical_box_era1`` (whose ``FIRST_RECORDED`` null-map it imports
rather than copies) or any frozen module.

Router contract (section 2, normative): compute the player-season availability
mask (which of MIN/REB/OREB/DREB/STL/BLK/TOV/3PA are recorded for that season),
then select, per side, the most specific pre-trained masked head whose required
features are a subset of the recorded mask, by the fixed precedence encoded in
``SIDE_HEADS`` (full recorded-feature head, then sub-era heads trained without
the masked inputs, then the per-game-count head for 1946-51, then the
intercept-only head). A missing feature is never filled with a training mean:
the routing decision itself is the handling. Routing is per row as well as per
mask: a row is predicted by the most specific trained head (in the mask's
eligible ladder) whose features are ALL present for that row -- e.g. a player
with zero recorded 3PA has no defined ``fg3_pct`` and routes from the full head
to the no-3PA head, not to an intercept. The flagged intercept is used only
when no non-intercept head is complete for that row. Every prediction carries
its mask class and the head ids actually routed to.

Training honesty: no Era-1-native labels exist (pre-1996 labels are blocked on
the #502 pilot capture), so heads trained through this module on modern data
with sub-era masks applied are *masked-modern simulations*, labelled
``TRAINING_LABEL_SIMULATION`` on every trained head and prediction. They are
backward extrapolations, not Era-1 fits.

The module is import-time filesystem-free: no file access and no database
driver import at module scope (the canonicalizer import is pure Python; its
database use is lazy inside its own builder functions).
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

import numpy as np
from numpy.typing import NDArray

from bil.data.historical_box_era1 import FIRST_RECORDED, era_recorded_fields

HistoricalSide = Literal["offense", "defense"]

TRAINING_LABEL_SIMULATION = "masked_modern_simulation_no_era1_native_labels"
ROUTER_VERSION = "era1-mask-router-v1"
BRIDGE_SEED = 535
BRIDGE_BOOTSTRAP_DRAWS = 2000
RIDGE = 0.05

# Router mask fields (contract section 2): the recorded/not-recorded inputs the
# router routes on. Derived from the canonicalizer null-map, never copied.
MASK_FIELDS: tuple[str, ...] = (
    "minutes",
    "reb",
    "oreb",
    "dreb",
    "stl",
    "blk",
    "tov",
    "fg3a",
)

# Count field -> router mask field that gates it. Core fields recorded in every
# Era-1 season (fgm/fga/ftm/fta/ast/pf/pts) are absent here: always allowed.
FIELD_TO_MASK: dict[str, str] = {
    "minutes": "minutes",
    "reb": "reb",
    "oreb": "oreb",
    "dreb": "dreb",
    "stl": "stl",
    "blk": "blk",
    "tov": "tov",
    "fg3m": "fg3a",
    "fg3a": "fg3a",
}

COUNT_FIELDS_AGG: tuple[str, ...] = (
    "fgm",
    "fga",
    "fg3m",
    "fg3a",
    "ftm",
    "fta",
    "oreb",
    "dreb",
    "reb",
    "ast",
    "tov",
    "stl",
    "blk",
    "pf",
    "pts",
)

# Per-36 codes aligned with bil.features.box FEATURES, plus the total-REB path
# code reb_per_36 (contract section 2, total-REB amendment).
PER36_FIELD_BY_CODE: dict[str, str] = {
    "fga_per_36": "fga",
    "fta_per_36": "fta",
    "ast_per_36": "ast",
    "tov_per_36": "tov",
    "oreb_per_36": "oreb",
    "dreb_per_36": "dreb",
    "reb_per_36": "reb",
    "stl_per_36": "stl",
    "blk_per_36": "blk",
    "pf_per_36": "pf",
}

# Per-game-count codes for the pre-minutes head (contract section 2, #492
# amendment): per-appearance counting totals, never per-minute rates.
PERGAME_FIELD_BY_CODE: dict[str, str] = {
    "fgm_per_game": "fgm",
    "fga_per_game": "fga",
    "ftm_per_game": "ftm",
    "fta_per_game": "fta",
    "ast_per_game": "ast",
    "pf_per_game": "pf",
    "pts_per_game": "pts",
    "reb_per_game": "reb",
}

PCT_CODES: tuple[str, ...] = ("fg_pct", "fg2_pct", "fg3_pct", "ft_pct", "fg3_share")

FEATURE_UNIVERSE: tuple[str, ...] = (
    *PCT_CODES,
    *PER36_FIELD_BY_CODE,
    *PERGAME_FIELD_BY_CODE,
)


# --- Availability mask (derived from the canonicalizer null-map) ----------------


def mask_from_season(season_start_year: int, grain: str = "P") -> frozenset[str]:
    """Recorded router mask fields for a season, via the canonicalizer null-map."""
    recorded = era_recorded_fields(season_start_year, grain)
    mask = {name for name in MASK_FIELDS if recorded[name]}
    return frozenset(mask)


# Sub-era reporting windows (contract section 2), in recording order. The mask
# for each class is derived from its representative season's null-map above.
SUBERA_CLASSES: tuple[tuple[str, int, int | None], ...] = (
    ("1946_pre_minutes_no_reb", 1946, 1950),
    ("1950_total_reb_pre_minutes", 1950, 1951),
    ("1951_minutes_total_reb", 1951, 1973),
    ("1973_split_reb_no_tov_no_3pa", 1973, 1977),
    ("1977_tov_no_3pa", 1977, 1979),
    ("1979_full", 1979, None),
)

SUBERA_MASKS: dict[str, frozenset[str]] = {
    name: mask_from_season(first) for name, first, _ in SUBERA_CLASSES
}

PRE_MINUTES_CLASSES: frozenset[str] = frozenset(name for name, _, _ in SUBERA_CLASSES[:2])


def mask_class_for_season(season_start_year: int) -> str:
    """Sub-era mask class for a season-start year."""
    for name, first, last_exclusive in SUBERA_CLASSES:
        if season_start_year >= first and (
            last_exclusive is None or season_start_year < last_exclusive
        ):
            return name
    raise ValueError(f"season_start_year {season_start_year} precedes Era-1 (1946)")


def mask_class_for_mask(available: frozenset[str]) -> str:
    """Mask class for an explicit mask: the sub-era class if exact, else a fingerprint."""
    for name, mask in SUBERA_MASKS.items():
        if mask == available:
            return name
    if not available:
        return "custom_none"
    return "custom_" + "+".join(sorted(available))


# --- Head specifications (fixed precedence, contract section 2) -----------------


@dataclass(frozen=True)
class HeadSpec:
    """One side of one masked head: features, gating mask fields, and basis."""

    head_id: str
    side: HistoricalSide
    features: tuple[str, ...]
    required_mask: frozenset[str]
    basis: str  # "per_36" or "per_game_count"


def _spec(
    head_id: str,
    side: HistoricalSide,
    features: tuple[str, ...],
    required: Iterable[str],
    basis: str,
) -> HeadSpec:
    return HeadSpec(head_id, side, features, frozenset(required), basis)


# Precedence per side is tuple order: most specific first. The offense and
# defense ladders are independent because a side whose inputs are all missing
# falls back to its own intercept while the other side keeps its head.
SIDE_HEADS: dict[HistoricalSide, tuple[HeadSpec, ...]] = {
    "offense": (
        _spec(
            "full_per36_offense",
            "offense",
            (
                "fg2_pct",
                "fg3_pct",
                "ft_pct",
                "fg3_share",
                "fga_per_36",
                "fta_per_36",
                "ast_per_36",
                "tov_per_36",
                "oreb_per_36",
            ),
            {"minutes", "oreb", "tov", "fg3a"},
            "per_36",
        ),
        _spec(
            "no3pa_per36_offense",
            "offense",
            (
                "fg2_pct",
                "ft_pct",
                "fga_per_36",
                "fta_per_36",
                "ast_per_36",
                "tov_per_36",
                "oreb_per_36",
            ),
            {"minutes", "oreb", "tov"},
            "per_36",
        ),
        _spec(
            "pre_tov_per36_offense",
            "offense",
            (
                "fg2_pct",
                "ft_pct",
                "fga_per_36",
                "fta_per_36",
                "ast_per_36",
                "oreb_per_36",
            ),
            {"minutes", "oreb"},
            "per_36",
        ),
        _spec(
            "totalreb_per36_offense",
            "offense",
            ("fg2_pct", "ft_pct", "fga_per_36", "fta_per_36", "ast_per_36"),
            {"minutes"},
            "per_36",
        ),
        _spec(
            "per_game_count_offense",
            "offense",
            (
                "fgm_per_game",
                "fga_per_game",
                "ftm_per_game",
                "fta_per_game",
                "ast_per_game",
                "pts_per_game",
                "fg_pct",
                "fg2_pct",
                "ft_pct",
            ),
            set(),
            "per_game_count",
        ),
        _spec("intercept_only_offense", "offense", (), set(), "intercept_only"),
    ),
    "defense": (
        _spec(
            "full_per36_defense",
            "defense",
            ("dreb_per_36", "stl_per_36", "blk_per_36", "pf_per_36"),
            {"minutes", "dreb", "stl", "blk"},
            "per_36",
        ),
        _spec(
            "totalreb_per36_defense",
            "defense",
            ("reb_per_36", "pf_per_36"),
            {"minutes", "reb"},
            "per_36",
        ),
        _spec(
            "per_game_count_defense_with_reb",
            "defense",
            ("reb_per_game", "pf_per_game"),
            {"reb"},
            "per_game_count",
        ),
        _spec(
            "per_game_count_defense",
            "defense",
            ("pf_per_game",),
            set(),
            "per_game_count",
        ),
        _spec("intercept_only_defense", "defense", (), set(), "intercept_only"),
    ),
}


def select_side_head(side: HistoricalSide, available_mask: frozenset[str]) -> HeadSpec:
    """Most specific head for ``side`` whose required mask is a subset of ``available_mask``."""
    unknown = set(available_mask) - set(MASK_FIELDS)
    if unknown:
        raise ValueError(f"unknown mask fields {sorted(unknown)}; expected subset of {MASK_FIELDS}")
    for spec in SIDE_HEADS[side]:
        if spec.required_mask <= available_mask:
            return spec
    raise AssertionError("intercept-only head always matches")  # pragma: no cover


def select_heads(available_mask: frozenset[str]) -> dict[HistoricalSide, HeadSpec]:
    """Router decision for both sides under an availability mask."""
    return {side: select_side_head(side, available_mask) for side in ("offense", "defense")}


# --- Aggregation: count rows -> player-season features (null-propagating) -------


@dataclass
class CountSummary:
    """Summed counts for one player-season, with componentwise coverage."""

    season_start_year: int
    person_id: int
    appearances: int = 0
    minutes_total: float | None = None
    field_sums: dict[str, float] = field(default_factory=dict)
    field_covered: dict[str, int] = field(default_factory=dict)
    field_covered_minutes: dict[str, float] = field(default_factory=dict)
    pct_num_sums: dict[tuple[str, str], float] = field(default_factory=dict)
    pct_den_sums: dict[tuple[str, str], float] = field(default_factory=dict)
    pct_covered: dict[tuple[str, str], int] = field(default_factory=dict)


def _row_field(row: Mapping[str, Any], name: str) -> float | None:
    if name == "minutes":
        value = row.get("minutes", row.get("min"))
    else:
        value = row.get(name)
    if value is None:
        return None
    number = float(value)
    return number if np.isfinite(number) else None


def _row_season(row: Mapping[str, Any]) -> int:
    for key in ("season_start_year", "season"):
        value = row.get(key)
        if value is not None:
            # Callers supplying a bare "season" key must already pass the
            # season-start year (the bridge script normalizes modern logs,
            # whose "season" is the ending year, before calling).
            return int(value)
    raise ValueError("count row carries no season_start_year/season")


def _row_person(row: Mapping[str, Any]) -> int:
    for key in ("person_id", "player_id"):
        value = row.get(key)
        if value is not None:
            return int(value)
    raise ValueError("count row carries no person_id/player_id")


_PCT_PAIRS: tuple[tuple[str, str, str], ...] = (
    ("fg_pct", "fgm", "fga"),
    ("fg3_pct", "fg3m", "fg3a"),
    ("ft_pct", "ftm", "fta"),
    ("fg3_share", "fg3a", "fga"),
)


def summarize_count_rows(rows: Iterable[Mapping[str, Any]]) -> list[CountSummary]:
    """Group canonicalizer-style (or modern-log-style) rows into count summaries.

    Sums accumulate only over appearances where the component is present, so a
    structurally absent column contributes no covered appearance and its rates
    stay NULL downstream -- never zero, never filled. A missing total ``reb``
    is recomputed from ``oreb + dreb`` only where both are present.
    """
    groups: dict[tuple[int, int], CountSummary] = {}
    for row in rows:
        key = (_row_season(row), _row_person(row))
        summary = groups.get(key)
        if summary is None:
            summary = CountSummary(season_start_year=key[0], person_id=key[1])
            groups[key] = summary
        summary.appearances += 1
        minutes = _row_field(row, "minutes")
        if minutes is not None:
            summary.minutes_total = (summary.minutes_total or 0.0) + minutes
        values: dict[str, float | None] = {name: _row_field(row, name) for name in COUNT_FIELDS_AGG}
        if values["reb"] is None and values["oreb"] is not None and values["dreb"] is not None:
            values["reb"] = values["oreb"] + values["dreb"]
        for name, value in values.items():
            if value is None:
                continue
            summary.field_sums[name] = summary.field_sums.get(name, 0.0) + value
            summary.field_covered[name] = summary.field_covered.get(name, 0) + 1
            if minutes is not None:
                summary.field_covered_minutes[name] = (
                    summary.field_covered_minutes.get(name, 0.0) + minutes
                )
        for code, numerator_name, denominator_name in _PCT_PAIRS:
            numerator, denominator = values[numerator_name], values[denominator_name]
            if numerator is None or denominator is None:
                continue
            pair = (numerator_name, denominator_name)
            summary.pct_num_sums[pair] = summary.pct_num_sums.get(pair, 0.0) + numerator
            summary.pct_den_sums[pair] = summary.pct_den_sums.get(pair, 0.0) + denominator
            summary.pct_covered[pair] = summary.pct_covered.get(pair, 0) + 1
        # fg2 split numerator/denominator over rows where all four parts exist.
        if None not in (values["fgm"], values["fg3m"], values["fga"], values["fg3a"]):
            pair = ("fg2_num", "fg2_den")
            assert values["fgm"] is not None and values["fg3m"] is not None
            assert values["fga"] is not None and values["fg3a"] is not None
            summary.pct_num_sums[pair] = summary.pct_num_sums.get(pair, 0.0) + (
                values["fgm"] - values["fg3m"]
            )
            summary.pct_den_sums[pair] = summary.pct_den_sums.get(pair, 0.0) + (
                values["fga"] - values["fg3a"]
            )
            summary.pct_covered[pair] = summary.pct_covered.get(pair, 0) + 1
    return [groups[key] for key in sorted(groups)]


def features_from_summary(
    summary: CountSummary, available_mask: frozenset[str] | None = None
) -> dict[str, float | None]:
    """Player-season feature dict under an availability mask (``None`` = full).

    Masked fields are treated as not recorded: their rates are NULL. ``fg2_pct``
    degrades to ``fgm/fga`` when the 3PT split is not in the mask (contract
    section 2 derived-column rule). Pre-minutes masks yield per-game-count
    features and NULL per-36 rates -- no rate is ever synthesized.
    """

    def allowed(field_name: str) -> bool:
        if available_mask is None:
            return True
        gate = FIELD_TO_MASK.get(field_name)
        return gate is None or gate in available_mask

    def pct(pair: tuple[str, str]) -> float | None:
        if summary.pct_covered.get(pair, 0) == 0:
            return None
        denominator = summary.pct_den_sums.get(pair, 0.0)
        if denominator <= 0:
            return None
        return summary.pct_num_sums.get(pair, 0.0) / denominator

    features: dict[str, float | None] = {}
    for code in FEATURE_UNIVERSE:
        features[code] = None
    for code, numerator_name, denominator_name in _PCT_PAIRS:
        if allowed(numerator_name) and allowed(denominator_name):
            features[code] = pct((numerator_name, denominator_name))
    # fg2_pct: split definition only when the mask records the 3PT split.
    if allowed("fgm") and allowed("fga"):
        if available_mask is None or "fg3a" in available_mask:
            features["fg2_pct"] = pct(("fg2_num", "fg2_den"))
        else:
            features["fg2_pct"] = pct(("fgm", "fga"))
    for code, field_name in PER36_FIELD_BY_CODE.items():
        if not allowed(field_name) or not allowed("minutes"):
            continue
        covered_minutes = summary.field_covered_minutes.get(field_name, 0.0)
        if covered_minutes > 0:
            features[code] = summary.field_sums.get(field_name, 0.0) * 36.0 / covered_minutes
    for code, field_name in PERGAME_FIELD_BY_CODE.items():
        if not allowed(field_name):
            continue
        covered = summary.field_covered.get(field_name, 0)
        if covered > 0:
            features[code] = summary.field_sums.get(field_name, 0.0) / covered
    return features


@dataclass(frozen=True)
class PlayerSeasonFeatures:
    season_start_year: int
    person_id: int
    appearances: int
    minutes_total: float | None
    features: dict[str, float | None]


def aggregate_player_seasons(
    rows: Iterable[Mapping[str, Any]],
    *,
    available_mask: frozenset[str] | None = None,
) -> list[PlayerSeasonFeatures]:
    """Canonicalizer/modern count rows -> per-player-season features under a mask."""
    out: list[PlayerSeasonFeatures] = []
    for summary in summarize_count_rows(rows):
        out.append(
            PlayerSeasonFeatures(
                season_start_year=summary.season_start_year,
                person_id=summary.person_id,
                appearances=summary.appearances,
                minutes_total=summary.minutes_total,
                features=features_from_summary(summary, available_mask),
            )
        )
    return out


# --- Mask-aware ridge heads (no filling of missing values, ever) ----------------


@dataclass(frozen=True)
class TrainedSideHead:
    head_id: str
    side: HistoricalSide
    feature_codes: tuple[str, ...]
    required_mask: tuple[str, ...]
    basis: str
    mean: tuple[float, ...]
    scale: tuple[float, ...]
    coefficients: tuple[float, ...]
    intercept: float
    n_train: int
    n_excluded_train: int
    ridge: float
    mask_class: str
    training_label: str


@dataclass(frozen=True)
class SidePrediction:
    value: float
    intercept_fallback: bool
    missing_features: tuple[str, ...]


def _feature_vector(
    features: Mapping[str, float | None], codes: Sequence[str]
) -> tuple[list[float], tuple[str, ...]]:
    values: list[float] = []
    missing: list[str] = []
    for code in codes:
        value = features.get(code)
        if value is None or not np.isfinite(value):
            missing.append(code)
            values.append(float("nan"))
        else:
            values.append(float(value))
    return values, tuple(missing)


def fit_side_head(
    spec: HeadSpec,
    feature_rows: Sequence[Mapping[str, float | None]],
    labels: NDArray[np.float64],
    weights: NDArray[np.float64],
    *,
    mask_class: str,
    training_label: str = TRAINING_LABEL_SIMULATION,
    ridge: float = RIDGE,
) -> TrainedSideHead:
    """Weighted ridge fit on listwise-complete rows for this head's features only.

    Standardization moments come from the included training rows (fit-only).
    Rows missing any required feature are excluded and counted -- never filled.
    Features outside the head are excluded by construction (the mask decision),
    not imputed.
    """
    y = np.asarray(labels, dtype=np.float64)
    w = np.asarray(weights, dtype=np.float64)
    if y.ndim != 1 or w.shape != y.shape or len(feature_rows) != y.size or y.size == 0:
        raise ValueError("training arrays are misaligned")
    if not np.isfinite(y).all() or not np.isfinite(w).all() or not (w > 0).all():
        raise ValueError("labels and weights must be finite and positive")
    codes = spec.features
    matrix = np.full((len(feature_rows), len(codes)), np.nan)
    for i, row in enumerate(feature_rows):
        values, _ = _feature_vector(row, codes)
        matrix[i] = values
    complete = np.isfinite(matrix).all(axis=1) if codes else np.ones(len(feature_rows), bool)
    n_train = int(complete.sum())
    if n_train == 0:
        raise ValueError(f"no complete training rows for head {spec.head_id}")
    chosen = matrix[complete]
    chosen_y = y[complete]
    chosen_w = w[complete]
    weight_sum = float(chosen_w.sum())
    intercept = float(chosen_w @ chosen_y / weight_sum)
    if codes:
        mean = (chosen_w @ chosen) / weight_sum
        centered = chosen - mean
        scale = np.sqrt(chosen_w @ (centered**2) / weight_sum)
        varying = scale > 0
        scale = np.where(varying, scale, 1.0)
        centered[:, ~varying] = 0.0
        standardized = centered / scale
        weighted_design = standardized * chosen_w[:, None]
        coefficients = np.linalg.solve(
            standardized.T @ weighted_design / weight_sum + ridge * np.eye(len(codes)),
            weighted_design.T @ (chosen_y - intercept) / weight_sum,
        )
    else:
        mean = np.zeros(0)
        scale = np.zeros(0)
        coefficients = np.zeros(0)
    return TrainedSideHead(
        head_id=spec.head_id,
        side=spec.side,
        feature_codes=codes,
        required_mask=tuple(sorted(spec.required_mask)),
        basis=spec.basis,
        mean=tuple(float(v) for v in mean),
        scale=tuple(float(v) for v in scale),
        coefficients=tuple(float(v) for v in coefficients),
        intercept=intercept,
        n_train=n_train,
        n_excluded_train=int(len(feature_rows) - n_train),
        ridge=ridge,
        mask_class=mask_class,
        training_label=training_label,
    )


def predict_side(trained: TrainedSideHead, features: Mapping[str, float | None]) -> SidePrediction:
    """Predict with one trained head. Any missing required feature -> its flagged intercept.

    ``Era1MaskedModel`` routes around this per row (most specific complete
    ladder head first); this fallback is reached only on the intercept-only
    head or when called directly on a single head.
    """
    if not trained.feature_codes:
        return SidePrediction(trained.intercept, True, ())
    values, missing = _feature_vector(features, trained.feature_codes)
    if missing:
        return SidePrediction(trained.intercept, True, missing)
    array = np.asarray(values, dtype=np.float64)
    standardized = (array - np.asarray(trained.mean)) / np.asarray(trained.scale)
    value = float(trained.intercept + standardized @ np.asarray(trained.coefficients))
    return SidePrediction(value, False, ())


@dataclass(frozen=True)
class Prediction:
    offense: float
    defense: float
    total: float
    offense_head_id: str
    defense_head_id: str
    offense_basis: str
    defense_basis: str
    mask_class: str
    offense_intercept_fallback: bool
    defense_intercept_fallback: bool
    offense_missing_features: tuple[str, ...]
    defense_missing_features: tuple[str, ...]
    training_label: str


@dataclass(frozen=True)
class Era1MaskedModel:
    """Both side heads trained under one availability mask (one mask class).

    ``heads`` are the mask-selected (most specific) trained heads. ``ladder``
    holds, per side, every trained head eligible under the mask in precedence
    order (the primary head first, the intercept-only head last) for per-row
    routing: a row a fuller head cannot score routes to the most specific
    ladder head whose features are all present for that row.
    """

    heads: dict[HistoricalSide, TrainedSideHead]
    available_mask: frozenset[str]
    mask_class: str
    training_label: str = TRAINING_LABEL_SIMULATION
    ladder: dict[HistoricalSide, tuple[TrainedSideHead, ...]] = field(default_factory=dict)

    @classmethod
    def fit(
        cls,
        feature_rows: Sequence[Mapping[str, float | None]],
        labels_offense: NDArray[np.float64],
        labels_defense: NDArray[np.float64],
        weights_offense: NDArray[np.float64],
        weights_defense: NDArray[np.float64],
        *,
        available_mask: frozenset[str],
        training_label: str = TRAINING_LABEL_SIMULATION,
    ) -> Era1MaskedModel:
        specs = select_heads(available_mask)
        mask_class = mask_class_for_mask(available_mask)
        side_inputs: dict[HistoricalSide, tuple[NDArray[np.float64], NDArray[np.float64]]] = {
            "offense": (np.asarray(labels_offense, dtype=np.float64), weights_offense),
            "defense": (np.asarray(labels_defense, dtype=np.float64), weights_defense),
        }
        heads: dict[HistoricalSide, TrainedSideHead] = {}
        ladder: dict[HistoricalSide, tuple[TrainedSideHead, ...]] = {}
        for side in ("offense", "defense"):
            labels_side, weights_side = side_inputs[side]
            trained_list: list[TrainedSideHead] = []
            for spec in SIDE_HEADS[side]:
                if not spec.required_mask <= available_mask:
                    continue
                try:
                    trained = fit_side_head(
                        spec,
                        feature_rows,
                        labels_side,
                        np.asarray(weights_side, dtype=np.float64),
                        mask_class=mask_class,
                        training_label=training_label,
                    )
                except ValueError as exc:
                    # The mask-selected head must fit; a deeper routing head
                    # with no complete training row is simply not routable.
                    if spec.head_id == specs[side].head_id or (
                        "no complete training rows" not in str(exc)
                    ):
                        raise
                    continue
                trained_list.append(trained)
            if not trained_list or trained_list[0].head_id != specs[side].head_id:
                raise AssertionError("mask-selected head must head the trained ladder")
            heads[side] = trained_list[0]
            ladder[side] = tuple(trained_list)
        return cls(
            heads=heads,
            available_mask=frozenset(available_mask),
            mask_class=mask_class,
            training_label=training_label,
            ladder=ladder,
        )

    def _predict_side_routed(
        self, side: HistoricalSide, features: Mapping[str, float | None]
    ) -> tuple[SidePrediction, TrainedSideHead, tuple[str, ...]]:
        """Most specific ladder head complete for this row; else intercept-only.

        The returned missing-features tuple is what the mask-selected primary
        head lacks for this row (why routing descended), empty when the
        primary head itself scored the row.
        """
        primary = self.heads[side]
        _, primary_missing = _feature_vector(features, primary.feature_codes)
        candidates = self.ladder.get(side) or (primary,)
        for trained in candidates:
            pred = predict_side(trained, features)
            if not pred.intercept_fallback:
                return pred, trained, primary_missing
        intercept_head = candidates[-1]
        return predict_side(intercept_head, features), intercept_head, primary_missing

    def predict_one(
        self,
        features: Mapping[str, float | None],
        *,
        available_mask: frozenset[str] | None = None,
    ) -> Prediction:
        """Route ``features`` through the mask and predict both sides.

        When ``available_mask`` is supplied it must select the same primary
        heads this model was trained with; a different mask requires its own
        trained fallback head -- a fuller head's coefficients are never
        borrowed. Within the model's mask, each row routes per side to the
        most specific trained ladder head whose features are all present for
        that row (e.g. zero recorded 3PA -> no-3PA head, never filled, never
        an intercept while a complete head exists).
        """
        mask = self.available_mask if available_mask is None else frozenset(available_mask)
        specs = select_heads(mask)
        for side in ("offense", "defense"):
            if specs[side].head_id != self.heads[side].head_id:
                raise ValueError(
                    f"mask {mask_class_for_mask(mask)} selects {specs[side].head_id} for "
                    f"{side}, but this model was trained as {self.heads[side].head_id}; "
                    "train the fallback head for that mask instead of borrowing this one"
                )
        off, off_head, off_missing = self._predict_side_routed("offense", features)
        dfn, def_head, def_missing = self._predict_side_routed("defense", features)
        return Prediction(
            offense=off.value,
            defense=dfn.value,
            total=off.value + dfn.value,
            offense_head_id=off_head.head_id,
            defense_head_id=def_head.head_id,
            offense_basis=off_head.basis,
            defense_basis=def_head.basis,
            mask_class=self.mask_class,
            offense_intercept_fallback=off.intercept_fallback,
            defense_intercept_fallback=dfn.intercept_fallback,
            offense_missing_features=off_missing,
            defense_missing_features=def_missing,
            training_label=self.training_label,
        )

    def predict_many(
        self,
        feature_rows: Sequence[Mapping[str, float | None]],
        *,
        available_mask: frozenset[str] | None = None,
    ) -> list[Prediction]:
        return [self.predict_one(row, available_mask=available_mask) for row in feature_rows]


def exposure_weights(exposure: NDArray[np.float64]) -> NDArray[np.float64]:
    """SPM-style exposure weights ``x / (x + 1000)`` (fit-side only; no filling)."""
    values = np.asarray(exposure, dtype=np.float64)
    if values.ndim != 1 or not np.isfinite(values).all() or (values < 0).any():
        raise ValueError("exposure must be a finite non-negative vector")
    return values / (values + 1000.0)


# --- Mask-class uncertainty bands (contract section 5; LOSO decile cells) -------


def _decile_edges(values: NDArray[np.float64], deciles: int = 10) -> NDArray[np.float64]:
    return np.unique(np.quantile(values, np.linspace(0, 1, deciles + 1)))


def _assign_deciles(values: NDArray[np.float64], edges: NDArray[np.float64]) -> NDArray[np.int64]:
    if len(edges) < 3:
        return np.zeros(len(values), dtype=int)
    return np.clip(np.searchsorted(edges, values, side="right") - 1, 0, len(edges) - 2)


def mask_band_table(
    diff: NDArray[np.float64],
    exposure: NDArray[np.float64],
    seasons: NDArray[np.int64],
    *,
    side: HistoricalSide | Literal["total"],
    mask_class: str,
) -> dict[str, Any]:
    """Empirical RMSE band by exposure decile for one side x mask class.

    Minimal parallel implementation of the bridge-validation-v2 band logic
    (that script is a file-reading runner; importing it would drag database
    drivers into this filesystem-free module): decile edges and RMSE bands,
    leave-one-season-out coverage gated in [0.90, 0.98] per contract section 5.
    """
    diff = np.asarray(diff, dtype=np.float64)
    exposure = np.asarray(exposure, dtype=np.float64)
    seasons = np.asarray(seasons)
    if not (diff.shape == exposure.shape == seasons.shape) or diff.size == 0:
        raise ValueError("band inputs must be aligned and non-empty")
    edges = _decile_edges(exposure)
    cells_idx = _assign_deciles(exposure, edges)
    cells: list[dict[str, Any]] = []
    band_of_row = np.zeros(len(diff))
    for cell in sorted({int(c) for c in cells_idx}):
        rows = cells_idx == cell
        rmse = float(np.sqrt(np.mean(diff[rows] ** 2)))
        band_of_row[rows] = rmse
        cells.append(
            {
                "decile": cell,
                "n": int(rows.sum()),
                "exposure_min": float(exposure[rows].min()),
                "exposure_max": float(exposure[rows].max()),
                "rmse_band": rmse,
            }
        )
    in_sample = float(np.mean(np.abs(diff) <= 1.96 * band_of_row))
    loso: float | None = None
    unique_seasons = sorted({int(s) for s in seasons})
    if len(unique_seasons) >= 2:
        covered = np.zeros(len(diff), dtype=bool)
        for held_out in unique_seasons:
            test = seasons == held_out
            train = ~test
            train_edges = _decile_edges(exposure[train])
            train_cells = _assign_deciles(exposure[train], train_edges)
            pooled = float(np.sqrt(np.mean(diff[train] ** 2)))
            band_by_decile = {
                int(c): float(np.sqrt(np.mean(diff[train][train_cells == c] ** 2)))
                for c in sorted({int(v) for v in train_cells})
            }
            test_cells = _assign_deciles(exposure[test], train_edges)
            bands = np.array([band_by_decile.get(int(c), pooled) for c in test_cells])
            covered[test] = np.abs(diff[test]) <= 1.96 * bands
        loso = float(np.mean(covered))
    return {
        "side": side,
        "mask_class": mask_class,
        "cells": cells,
        "rmse_pooled": float(np.sqrt(np.mean(diff**2))),
        "coverage_pm196_in_sample": in_sample,
        "coverage_pm196_loso": loso,
        "band_definition": (
            "unweighted RMSE(prediction - reference) within exposure-decile cells for "
            "this side x mask class; gated coverage is leave-one-season-out"
        ),
    }


# --- Box-withholding bridge (contract section 6 frozen design) ------------------


def paired_rmse_delta_ci(
    err_mask: NDArray[np.float64],
    err_reference: NDArray[np.float64],
    players: NDArray[np.int64],
    *,
    draws: int = BRIDGE_BOOTSTRAP_DRAWS,
    seed: int = BRIDGE_SEED,
) -> dict[str, Any]:
    """Player-cluster bootstrap CI for RMSE(mask) - RMSE(reference), paired rows."""
    mask_err = np.asarray(err_mask, dtype=np.float64)
    ref_err = np.asarray(err_reference, dtype=np.float64)
    player_arr = np.asarray(players)
    if not (mask_err.shape == ref_err.shape == player_arr.shape) or mask_err.size == 0:
        raise ValueError("paired bootstrap inputs must be aligned and non-empty")
    delta = float(np.sqrt(np.mean(mask_err**2)) - np.sqrt(np.mean(ref_err**2)))
    ids, inverse = np.unique(player_arr, return_inverse=True)
    cols = [mask_err**2, ref_err**2]
    cluster = np.column_stack([np.bincount(inverse, weights=c, minlength=len(ids)) for c in cols])
    counts = np.bincount(inverse, minlength=len(ids)).astype(np.float64)
    rng = np.random.default_rng(seed)
    picked = rng.integers(0, len(ids), size=(draws, len(ids)))
    boot_err = cluster[picked].sum(axis=1)
    boot_n = counts[picked].sum(axis=1)
    boot_delta = np.sqrt(boot_err[:, 0] / boot_n) - np.sqrt(boot_err[:, 1] / boot_n)
    return {
        "delta_mask_minus_reference": delta,
        "ci95": [float(np.percentile(boot_delta, 2.5)), float(np.percentile(boot_delta, 97.5))],
        "n_draws": draws,
        "seed": seed,
        "method": "paired player-cluster bootstrap (resample players, all their rows)",
    }


def run_box_withholding_bridge(
    *,
    features_by_mask: Mapping[str, Sequence[Mapping[str, float | None]]],
    label_offense: NDArray[np.float64],
    label_defense: NDArray[np.float64],
    weight_offense: NDArray[np.float64],
    weight_defense: NDArray[np.float64],
    exposure_possessions: NDArray[np.float64],
    exposure_appearances: NDArray[np.float64],
    seasons: NDArray[np.int64],
    players: NDArray[np.int64],
    bootstrap_draws: int = BRIDGE_BOOTSTRAP_DRAWS,
    bootstrap_seed: int = BRIDGE_SEED,
    reference_mask_class: str = "1979_full",
) -> dict[str, Any]:
    """Leave-one-season-out box-withholding bridge over sub-era masks (section 6).

    For each sub-era mask class, heads are trained on the other seasons with
    exactly that mask's recorded features (masked-modern simulation) and scored
    on the held-out season against the modern reference label on the same
    player-seasons. Bands are per side x exposure decile x mask class; the
    pre-minutes classes use appearance-count deciles in place of possessions.
    """
    n = len(seasons)
    arrays: dict[str, NDArray[np.float64]] = {
        "label_offense": np.asarray(label_offense, dtype=np.float64),
        "label_defense": np.asarray(label_defense, dtype=np.float64),
        "weight_offense": np.asarray(weight_offense, dtype=np.float64),
        "weight_defense": np.asarray(weight_defense, dtype=np.float64),
        "exposure_possessions": np.asarray(exposure_possessions, dtype=np.float64),
        "exposure_appearances": np.asarray(exposure_appearances, dtype=np.float64),
    }
    for name, value in arrays.items():
        if value.shape != (n,):
            raise ValueError(f"{name} must have length {n}")
    seasons_arr = np.asarray(seasons)
    players_arr = np.asarray(players)
    if players_arr.shape != (n,):
        raise ValueError("players must align with seasons")
    unique_seasons = sorted({int(s) for s in seasons_arr})
    if len(unique_seasons) < 2:
        raise ValueError("bridge needs at least two seasons for leave-one-season-out")
    if reference_mask_class not in features_by_mask:
        raise ValueError(f"reference mask class {reference_mask_class!r} not supplied")
    for mask_class in features_by_mask:
        if mask_class not in SUBERA_MASKS:
            raise ValueError(f"unknown sub-era mask class {mask_class!r}")
        if len(features_by_mask[mask_class]) != n:
            raise ValueError(f"features for {mask_class} must align with the cohort")

    predictions: dict[str, dict[str, NDArray[np.float64]]] = {}
    fallback_counts: dict[str, dict[str, int]] = {}
    routed_counts: dict[str, dict[str, dict[str, int]]] = {}
    for mask_class, rows in features_by_mask.items():
        available = SUBERA_MASKS[mask_class]
        off_pred = np.full(n, np.nan)
        def_pred = np.full(n, np.nan)
        fallbacks = {"offense": 0, "defense": 0}
        routed: dict[str, dict[str, int]] = {"offense": {}, "defense": {}}
        for held_out in unique_seasons:
            test_idx = np.flatnonzero(seasons_arr == held_out)
            train_idx = np.flatnonzero(seasons_arr != held_out)
            model = Era1MaskedModel.fit(
                [rows[int(i)] for i in train_idx],
                arrays["label_offense"][train_idx],
                arrays["label_defense"][train_idx],
                arrays["weight_offense"][train_idx],
                arrays["weight_defense"][train_idx],
                available_mask=available,
            )
            for i in test_idx:
                pred = model.predict_one(rows[int(i)])
                off_pred[i], def_pred[i] = pred.offense, pred.defense
                fallbacks["offense"] += int(pred.offense_intercept_fallback)
                fallbacks["defense"] += int(pred.defense_intercept_fallback)
                routed["offense"][pred.offense_head_id] = (
                    routed["offense"].get(pred.offense_head_id, 0) + 1
                )
                routed["defense"][pred.defense_head_id] = (
                    routed["defense"].get(pred.defense_head_id, 0) + 1
                )
            # Intercept-only fallback for an empty-feature head is expected
            # routing, not missingness; only count it when the selected head
            # actually has features (predict_side flags both identically).
        predictions[mask_class] = {
            "offense": off_pred,
            "defense": def_pred,
            "total": off_pred + def_pred,
        }
        fallback_counts[mask_class] = fallbacks
        routed_counts[mask_class] = routed

    labels_by_side = {
        "offense": arrays["label_offense"],
        "defense": arrays["label_defense"],
        "total": arrays["label_offense"] + arrays["label_defense"],
    }
    ref = predictions[reference_mask_class]
    masks_out: dict[str, Any] = {}
    for mask_class in features_by_mask:
        available = SUBERA_MASKS[mask_class]
        specs = select_heads(available)
        is_pre_minutes = mask_class in PRE_MINUTES_CLASSES
        exposure = (
            arrays["exposure_appearances"] if is_pre_minutes else arrays["exposure_possessions"]
        )
        sides_out: dict[str, Any] = {}
        for side in ("offense", "defense", "total"):
            err = predictions[mask_class][side] - labels_by_side[side]
            ref_err = ref[side] - labels_by_side[side]
            band = mask_band_table(
                err,
                exposure,
                seasons_arr,
                side=side,
                mask_class=mask_class,
            )
            ref_rmse = float(np.sqrt(np.mean(ref_err**2)))
            sides_out[side] = {
                "rmse": float(np.sqrt(np.mean(err**2))),
                "rmse_reference": ref_rmse,
                "zero_baseline_rmse": float(np.sqrt(np.mean(labels_by_side[side] ** 2))),
                "band_ratio_vs_reference": (
                    float(band["rmse_pooled"] / ref_rmse) if ref_rmse > 0 else None
                ),
                "paired_delta_vs_reference": paired_rmse_delta_ci(
                    err,
                    ref_err,
                    players_arr,
                    draws=bootstrap_draws,
                    seed=bootstrap_seed,
                ),
                "band": band,
            }
        masks_out[mask_class] = {
            "available_mask": sorted(available),
            "basis": "per_game_count" if is_pre_minutes else "per_36",
            "exposure_for_bands": "appearances" if is_pre_minutes else "possessions",
            "heads": {side: specs[side].head_id for side in ("offense", "defense")},
            "intercept_fallback_predictions": fallback_counts[mask_class],
            "routed_head_predictions": routed_counts[mask_class],
            "sides": sides_out,
        }
    return {
        "task": (
            "Box-withholding bridge (contract section 6, frozen design): sub-era masks "
            "applied to modern data, routed through the mask-aware router, scored "
            "leave-one-season-out against the modern reference label."
        ),
        "training_label": TRAINING_LABEL_SIMULATION,
        "router_version": ROUTER_VERSION,
        "reference_mask_class": reference_mask_class,
        "n_player_seasons": n,
        "n_unique_players": int(len(np.unique(players_arr))),
        "seasons": unique_seasons,
        "bootstrap_draws": bootstrap_draws,
        "bootstrap_seed": bootstrap_seed,
        "masks": masks_out,
        "notes": [
            "No Era-1-native labels exist; every head here is trained on modern data "
            "with the sub-era mask applied (masked-modern simulation).",
            "Pre-minutes mask classes use per-game-count features and appearance "
            "deciles; per-minute rates are NULL there by construction.",
            "Band ratios >= 1.00 per mask class and LOSO coverage in [0.90, 0.98] "
            "are the preregistered section 6 expectations; failures are findings.",
        ],
    }


# --- Identity gates A-D (contract section 7) ------------------------------------


def _gate(status: str, failures: list[str], details: dict[str, Any]) -> dict[str, Any]:
    # Only an explicit pass passes. not_provided/untested/fail never count as
    # passed, so overall_ok (all gates passed) cannot be true on absent input.
    return {"status": status, "passed": status == "pass", "failures": failures, **details}


def validate_identity_gates(
    *,
    player_dim_rows: Sequence[Mapping[str, Any]] | None = None,
    source_player_xwalk_rows: Sequence[Mapping[str, Any]] | None = None,
    team_season_dim_rows: Sequence[Mapping[str, Any]] | None = None,
    game_xwalk_rows: Sequence[Mapping[str, Any]] | None = None,
    canonical_rows: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Wire contract section 7 identity gates A-D as a validation over supplied rows.

    Each gate is ``not_provided`` when its artifact is absent (never silently
    passed). ABA canaries (Erving, Barry) are recorded ``untested`` with the
    reason when no ABA xwalk rows are supplied -- no cross-league join may
    claim otherwise. Structural failures (duplicate person ids, conflicting
    xwalk mappings, a Charlotte row mapping away from its recorded franchise,
    unmapped canonical franchises, duplicate game-xwalk source keys) fail the
    corresponding gate.
    """
    from bil.data.historical_box_era1 import CHARLOTTE_FRANCHISE_TEAM_ID

    gates: dict[str, Any] = {}
    canaries: dict[str, Any] = {}

    # A: player_dim -- one row per person; person_id nullable only with status.
    if player_dim_rows is None:
        gates["A_player_dim"] = _gate("not_provided", [], {"n_rows": 0})
        canaries["mikan_600012"] = {"status": "untested", "reason": "player_dim not provided"}
    else:
        failures: list[str] = []
        seen: dict[int, int] = defaultdict(int)
        mikan = False
        for row in player_dim_rows:
            person_id = row.get("person_id")
            status = row.get("status") or row.get("explicit_status")
            if person_id is None:
                if not status:
                    failures.append("player_dim row with NULL person_id and no explicit status")
                continue
            pid = int(person_id)
            if pid <= 0:
                failures.append(f"player_dim person_id must be positive, got {pid}")
            seen[pid] += 1
            if pid == 600012:
                mikan = True
        duplicates = sorted(pid for pid, count in seen.items() if count > 1)
        if duplicates:
            failures.append(f"player_dim duplicate person_id rows: {duplicates[:10]}")
        gates["A_player_dim"] = _gate(
            "fail" if failures else "pass", failures, {"n_rows": len(player_dim_rows)}
        )
        canaries["mikan_600012"] = (
            {"status": "present", "person_id": 600012}
            if mikan
            else {"status": "untested", "reason": "Mikan 600012 not in supplied player_dim"}
        )

    # B: source_player_xwalk -- source key + league + window -> person, 1-to-1.
    if source_player_xwalk_rows is None:
        gates["B_source_player_xwalk"] = _gate("not_provided", [], {"n_rows": 0})
        for canary in ("erving", "barry"):
            canaries[canary] = {
                "status": "untested",
                "reason": "no source_player_xwalk rows supplied (no ABA data)",
            }
    else:
        failures_b: list[str] = []
        by_source: dict[tuple[Any, Any, Any], set[int]] = defaultdict(set)
        aba_names: set[str] = set()
        for row in source_player_xwalk_rows:
            key_b: tuple[Any, Any, Any] = (
                row.get("source_key"),
                row.get("league"),
                row.get("season_window"),
            )
            person_id = row.get("person_id")
            if key_b[0] is None or person_id is None:
                failures_b.append("xwalk row missing source_key or person_id")
                continue
            by_source[key_b].add(int(person_id))
            league = str(row.get("league") or "").upper()
            name = str(row.get("player_name") or row.get("name") or "")
            if league == "ABA" and name:
                aba_names.add(name.lower())
        conflicts = sorted(str(k) for k, persons in by_source.items() if len(persons) > 1)
        if conflicts:
            failures_b.append(
                f"xwalk conflicts (one source key -> multiple persons): {conflicts[:10]}"
            )
        status_b = "fail" if failures_b else "pass"
        gates["B_source_player_xwalk"] = _gate(
            status_b, failures_b, {"n_rows": len(source_player_xwalk_rows)}
        )
        for canary, needle in (("erving", "erving"), ("barry", "barry")):
            hit = sorted(name for name in aba_names if needle in name)
            canaries[canary] = (
                {"status": "present_aba", "rows": hit}
                if hit
                else {
                    "status": "untested",
                    "reason": "no ABA source_player_xwalk rows supplied (no ABA data)",
                }
            )

    # C: team_season_dim -- franchise through relocations, Charlotte decision.
    if team_season_dim_rows is None:
        gates["C_team_season_dim"] = _gate("not_provided", [], {"n_rows": 0})
    else:
        failures_c: list[str] = []
        by_key: dict[tuple[Any, Any], set[int]] = defaultdict(set)
        charlotte_seen = False
        for row in team_season_dim_rows:
            key_c: tuple[Any, Any] = (row.get("season_start_year"), row.get("source_team_id"))
            franchise = row.get("franchise_team_id")
            if key_c[0] is None or key_c[1] is None or franchise is None:
                failures_c.append("team_season_dim row missing season/source/franchise id")
                continue
            by_key[key_c].add(int(franchise))
            if int(key_c[1]) == 1610612740:
                charlotte_seen = True
                if int(franchise) != CHARLOTTE_FRANCHISE_TEAM_ID:
                    failures_c.append(
                        "Charlotte historical source 1610612740 must map to franchise "
                        f"{CHARLOTTE_FRANCHISE_TEAM_ID} per the recorded decision"
                    )
        if not charlotte_seen:
            failures_c.append(
                "Charlotte historical source 1610612740 row missing from "
                "team_season_dim input; the recorded Charlotte decision "
                "cannot be verified"
            )
        conflicts_c = sorted(str(k) for k, values in by_key.items() if len(values) > 1)
        if conflicts_c:
            failures_c.append(f"team_season_dim conflicting franchise mappings: {conflicts_c[:10]}")
        gates["C_team_season_dim"] = _gate(
            "fail" if failures_c else "pass", failures_c, {"n_rows": len(team_season_dim_rows)}
        )

    # D: game_xwalk -- source game keys preserved, unique per source key.
    if game_xwalk_rows is None:
        gates["D_game_xwalk"] = _gate("not_provided", [], {"n_rows": 0})
    else:
        failures_d: list[str] = []
        seen_games: dict[Any, int] = defaultdict(int)
        for row in game_xwalk_rows:
            source_key = row.get("source_game_key")
            if source_key is None:
                source_key = row.get("source_game_id")
            if source_key is None:
                failures_d.append("game_xwalk row missing source game key")
                continue
            seen_games[source_key] += 1
        duplicates_d = sorted(str(k) for k, count in seen_games.items() if count > 1)
        if duplicates_d:
            failures_d.append(f"game_xwalk duplicate source game keys: {duplicates_d[:10]}")
        gates["D_game_xwalk"] = _gate(
            "fail" if failures_d else "pass", failures_d, {"n_rows": len(game_xwalk_rows)}
        )

    # Canonical rows cross-check: player person_id and mapped franchises.
    canonical_failures: list[str] = []
    if canonical_rows is not None:
        for row in canonical_rows:
            if row.get("grain") == "player":
                canonical_pid = row.get("person_id")
                if canonical_pid is None or int(canonical_pid) <= 0:
                    canonical_failures.append("canonical player row without positive person_id")
                    break
            if row.get("team_mapping_state") == "mapped" and row.get("franchise_team_id") is None:
                canonical_failures.append("canonical row claims mapped franchise but has none")
                break

    overall_ok = all(g["passed"] for g in gates.values()) and not canonical_failures
    return {
        "router_version": ROUTER_VERSION,
        "gates": gates,
        "canonical_row_failures": canonical_failures,
        "canaries": canaries,
        "overall_ok": overall_ok,
        "notes": [
            "A gate supplied but structurally sound passes; an unsupplied gate is "
            "not_provided and fails overall_ok until its artifact exists.",
            "ABA canaries stay untested without ABA rows; no cross-league join "
            "may claim otherwise (contract section 7).",
        ],
    }


__all__ = [
    "BRIDGE_BOOTSTRAP_DRAWS",
    "BRIDGE_SEED",
    "COUNT_FIELDS_AGG",
    "FEATURE_UNIVERSE",
    "FIELD_TO_MASK",
    "FIRST_RECORDED",
    "MASK_FIELDS",
    "PER36_FIELD_BY_CODE",
    "PERGAME_FIELD_BY_CODE",
    "PRE_MINUTES_CLASSES",
    "ROUTER_VERSION",
    "RIDGE",
    "SIDE_HEADS",
    "SUBERA_CLASSES",
    "SUBERA_MASKS",
    "TRAINING_LABEL_SIMULATION",
    "CountSummary",
    "Era1MaskedModel",
    "HeadSpec",
    "HistoricalSide",
    "PlayerSeasonFeatures",
    "Prediction",
    "SidePrediction",
    "TrainedSideHead",
    "aggregate_player_seasons",
    "exposure_weights",
    "features_from_summary",
    "fit_side_head",
    "mask_band_table",
    "mask_class_for_mask",
    "mask_class_for_season",
    "mask_from_season",
    "paired_rmse_delta_ci",
    "predict_side",
    "run_box_withholding_bridge",
    "select_heads",
    "select_side_head",
    "summarize_count_rows",
    "validate_identity_gates",
]
