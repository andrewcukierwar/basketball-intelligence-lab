"""M12 v2 runner and ablation ladder (#684; parent #666 core spec section 5).

Additive module built on the sibling v2 pieces (#681 panel, #682 features,
#683 solver, #685 grading).  Nothing here modifies a v1 module.

What this module provides:

* A one-pass feature store: a single chronological ``V2FeatureProvider``
  walk over every origin any fold needs, cached per season on disk (npz +
  sha256 manifest) so folds read features without re-walking the provider.
  The strictly-earlier property is inherited from the provider.
* Zero-prior season targets per variant (raw/no-context, raw+context,
  luck+context) via ``m12_v2_solver.fit_context_ridge`` (ridges 4000/8000),
  cached per season.
* ``fit_priors_v2``: veteran/rookie standardized weighted ridge priors in
  the style of v1 ``fit_prior`` (SPM ridge 0.05, unpenalised intercept),
  era-weighted, with pluggable column sets.
* ``evaluate_fold_v2``: a generalisation of v1 ``evaluate_fold`` with
  pluggable feature source, prior model, residual learner (v1
  ``fit_effects``, weighted/context ridge, diagonal Kalman) and training
  target (raw or #547 luck).  Scoring is always raw ``y`` on identical
  eval possession keys across arms.
* The dev ablation ladder (A0 replica of the #641 dev v1 arm, A1, A2,
  A2_noage, A3 decay grid, A4 luck, A4k Kalman grid), the frozen
  component-retention rule, paired Monday-week bootstrap contrasts with
  Holm adjustment, and the sha-gated frozen config.
* Final stress (2023-2025) and history (2012-2022) fold ratings with
  exactly the v1 ``RATING_FIELDNAMES`` columns plus a v2 sidecar.

Conventions that the spec left open (documented here, frozen for the run):

* A1 prior features are the v1 17 channel *rates with NaN for missing*
  (exactly what v1 ``feature_matrix`` feeds ``fit_prior``), not the
  league-filled v2 rates.  A2+ use the finite ``V2_COLUMNS`` vector.
* Season-target effects for every variant are ``v1_centered`` (the v1
  centering convention), so the raw/no-context variant reproduces v1
  ``fit_effects`` targets.
* Weekly checkpoint recentering uses the learner's own exposures
  (weighted exposures for weighted/decayed fits), mirroring v1's
  exposure-weighted recentering algebra.
* The Kalman level for training rows before the first eval-week
  checkpoint is clamped to that first checkpoint: every checkpoint is
  fit on rows strictly before it and every eval snapshot is on/after
  the first checkpoint, so snapshots remain strictly-earlier.  The
  Kalman ``sigma2`` for the frozen grid is the FIRST eval-week ridge
  checkpoint's sigma2 (fit only on rows before that checkpoint, hence
  strictly before every snapshot; r1 B2 fix — the last checkpoint's
  sigma2 leaked eval-season residuals into early uncertainties).
* A context-trained residual's per-possession ``Z.gamma`` term is a
  level term: it is part of walker predictions but not of the exported
  scoring intercept (the #607/#685 grader replaces the level with its
  own context base and keeps ``combined - intercept`` as the signal).
* Retention (see ``build_final_config``): walk the ladder in order and
  truncate at the first rung that does not improve pooled dev MSE;
  later components are reported but not included, so the frozen config
  always names a configuration that was actually evaluated on dev.
"""

from __future__ import annotations

import argparse
import csv
import gc
import hashlib
import json
import math
import resource
import sys
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Protocol, cast

import numpy as np
from numpy.typing import NDArray
from scipy.sparse import csr_matrix  # type: ignore[import-untyped]

from bil.models.m12_impact import (
    CHANNEL_NAMES,
    LINEUP_SIZE,
    RATING_FIELDNAMES,
    ImpactConfig,
    ImpactRating,
    PriorFit,
    _design_diag,
    _design_exposures,
    _rating_row,
    _subdesign,
    centered_intercept,
    monday_week_ord,
    prior_feature_variance,
    prior_predict,
    recenter_effects,
    residual_posterior_variance,
    supported_channel_mask,
)
from bil.models.m12_luck import (
    LuckConfig,
    arm_metrics,
    fit_effects,
    predict_effects,
)
from bil.models.m12_v2_features import (
    ROOKIE_INDICES,
    V2_COLUMNS,
    V2_INDEX,
    FeaturesV2,
)
from bil.models.m12_v2_panel import PanelV2, load_panel_v2_from_cache
from bil.models.m12_v2_solver import (
    KALMAN_Q_MULTS,
    KALMAN_Q_SEASON_MULTS,
    KalmanDiag,
    KalmanParams,
    RidgeFit,
    decay_weights,
    fit_context_ridge,
    v1_centered,
)
from bil.models.spm import MIN_POSSESSIONS as SPM_MIN_POSSESSIONS
from bil.models.spm import RIDGE as SPM_RIDGE
from bil.models.spm import LinearPrior, fit_prior

VERSION = "m12-impact-v2-issue-684-v1"
EVIDENCE_LABEL = "retrospective_proxy_development"
BOOTSTRAP_DRAWS = 10_000
BOOTSTRAP_SEED = 535
OFFENSE_RIDGE = 4000.0
DEFENSE_RIDGE = 8000.0
PRIOR_WEIGHT_SCALE = 1000.0
ERA_HALF_LIFE_SEASONS = 6.0
# #641 dev v1 published combined MSEs (the A0 reproduction gate).
A0_PUBLISHED_MSE: dict[int, float] = {2021: 14012.605, 2022: 13942.883}
A0_GATE_TOLERANCE = 0.05
DECAY_GRID: tuple[float | None, ...] = (None, 730.0, 365.0, 180.0)
DECAY_LABELS: dict[float | None, str] = {None: "inf", 730.0: "h730", 365.0: "h365", 180.0: "h180"}
TARGET_VARIANTS: tuple[str, ...] = ("raw_nocontext", "raw_context", "luck_context")
DEV_FOLDS: tuple[int, ...] = (2021, 2022)
STRESS_FOLDS: tuple[int, ...] = (2023, 2024, 2025)
HISTORY_FOLDS: tuple[int, ...] = tuple(range(2012, 2023))
STORE_OPENING_SEASONS: tuple[int, ...] = tuple(range(2003, 2026))
STORE_GAMEDAY_SEASONS: tuple[int, ...] = tuple(range(2010, 2026))
STORE_EVAL_SEASONS: tuple[int, ...] = tuple(range(2012, 2026))
TARGET_SEASONS: tuple[int, ...] = tuple(range(2003, 2023))
# Pinned by the lead (#681 follow-up): scored runs use panel-cache-v2 only.
PANEL_CACHE_MANIFEST_SHA256 = "7516c95e74bfca808e7a6642587995ce9efd328a52d726cda32da0f917b85943"

FloatArr = NDArray[np.float64]
IntArr = NDArray[np.int64]
BoolArr = NDArray[np.bool_]

N_V2_COLUMNS = len(V2_COLUMNS)
AGE_COLUMN_INDICES: tuple[int, ...] = tuple(
    V2_INDEX[name] for name in ("age_centered", "age_centered_sq", "age_gate")
)
FULL_VETERAN_INDICES: tuple[int, ...] = tuple(range(N_V2_COLUMNS))
NOAGE_VETERAN_INDICES: tuple[int, ...] = tuple(
    i for i in range(N_V2_COLUMNS) if i not in AGE_COLUMN_INDICES
)
RATE17_INDICES: tuple[int, ...] = tuple(range(len(CHANNEL_NAMES)))


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _verified_panel_manifest_sha(panel_cache_dir: Path) -> str:
    """Sha-pin the v2 panel cache; scored runs refuse any other cache."""
    sha = _sha256_file(Path(panel_cache_dir) / "manifest.json")
    if sha != PANEL_CACHE_MANIFEST_SHA256:
        raise ValueError(
            f"panel cache manifest sha256 {sha} != pinned v2 {PANEL_CACHE_MANIFEST_SHA256}; "
            "refusing scored run on a non-v2 panel cache"
        )
    return sha


def _now_seconds(started: float) -> float:
    return round(time.perf_counter() - started, 6)


def _peak_rss_bytes() -> int | None:
    try:
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    except (ValueError, OSError):
        return None
    return int(peak if sys.platform == "darwin" else peak * 1024)


def _require_outside_repo(path: Path) -> None:
    resolved = Path(path).resolve()
    roots: list[Path] = []
    try:
        roots.append(Path(__file__).resolve().parents[3])
    except IndexError:
        pass
    cwd = Path.cwd().resolve()
    if (cwd / "pyproject.toml").is_file():
        roots.append(cwd)
    for root in roots:
        try:
            resolved.relative_to(root.resolve())
        except ValueError:
            continue
        raise ValueError(f"output must be outside the repository: {resolved} (under {root})")


def _exclusive_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2, sort_keys=True)
        handle.write("\n")


def prior_seasons_for(eval_season: int) -> tuple[int, ...]:
    """Prior-training seasons for fold Y: 2003 .. Y-3 (spec section 5)."""
    return tuple(range(2003, int(eval_season) - 2))


def residual_start_for(eval_season: int) -> int:
    return int(eval_season) - 2


def fold_label_for(eval_season: int) -> str:
    """v1 ``_rating_row`` semantics: the fold's own label in ``fold_label``."""
    year = int(eval_season)
    if year in DEV_FOLDS:
        return "dev_tuned_ancestry"
    if year == 2023:
        return "gold_2023_24"
    if year == 2024:
        return "gold_2024_25"
    if year == 2025:
        return "silver_2025_26"
    return f"history_{year}"


# --- feature rows and sources ---------------------------------------------------


@dataclass(frozen=True)
class FeatureRow:
    """One player's features at one origin day (arm-independent bundle)."""

    player_id: int
    day_ord: int
    values: FloatArr  # (len(V2_COLUMNS),) finite v2 vector
    rates: FloatArr  # (17,) v1 rates, NaN = missing
    sds: FloatArr  # (17,) skill SDs, NaN = missing
    fallbacks: tuple[bool, ...]  # (17,) per-channel fallback flags
    prior_appearances: int
    last_prior_team: str | None
    in_universe: bool
    appearing: bool
    arm_status: str


class FeatureSource(Protocol):
    """Day-batched feature access; walker requests days in ascending order."""

    def rows_for(
        self, day_ord: int, player_ids: Sequence[int], *, want_universe: bool
    ) -> dict[int, FeatureRow]:
        """Rows for ``player_ids`` plus (when asked) the origin universe."""
        ...

    def universe_ids(self, day_ord: int) -> list[int]:
        """Prior-evidence universe player ids at this origin."""
        ...


class DictFeatureSource:
    """In-memory source for synthetic tests (no monotonic constraint)."""

    def __init__(
        self,
        rows: Mapping[tuple[int, int], FeatureRow],
        universes: Mapping[int, Sequence[int]],
    ) -> None:
        self._rows = dict(rows)
        self._universes = {int(d): [int(p) for p in ps] for d, ps in universes.items()}

    def rows_for(
        self, day_ord: int, player_ids: Sequence[int], *, want_universe: bool
    ) -> dict[int, FeatureRow]:
        wanted = {int(p) for p in player_ids}
        if want_universe:
            wanted.update(self.universe_ids(day_ord))
        out: dict[int, FeatureRow] = {}
        for pid in sorted(wanted):
            row = self._rows.get((int(day_ord), pid))
            if row is None:
                raise KeyError(f"no feature row for day {day_ord} player {pid}")
            out[pid] = row
        return out

    def universe_ids(self, day_ord: int) -> list[int]:
        return list(self._universes.get(int(day_ord), []))


class ProviderFeatureSource:
    """Adapter over a monotonic skill provider (v1 or v2 flavour).

    The walker must request days in nondecreasing order.  ``FeaturesV2``
    results pass their finite vector through; plain v1 ``SkillFeatures``
    results get a zeros-filled v2 vector (only the 17 rates are armed in
    that mode), which keeps the v1-equivalence configuration honest.
    """

    def __init__(self, provider: Any) -> None:
        self._provider = provider

    def universe_ids(self, day_ord: int) -> list[int]:
        day = date.fromordinal(int(day_ord))
        out: list[int] = []
        for pid_str in self._provider.universe(day):
            try:
                out.append(int(pid_str))
            except (TypeError, ValueError):
                continue
        return out

    def rows_for(
        self, day_ord: int, player_ids: Sequence[int], *, want_universe: bool
    ) -> dict[int, FeatureRow]:
        day = date.fromordinal(int(day_ord))
        wanted = sorted({int(p) for p in player_ids})
        universe: list[int] = []
        if want_universe:
            universe = self.universe_ids(day_ord)
            wanted = sorted(set(wanted) | set(universe))
        universe_set = set(universe)
        appearing_set = {int(p) for p in player_ids}
        out: dict[int, FeatureRow] = {}
        for pid in wanted:
            feats = self._provider.features(str(pid), day)
            if isinstance(feats, FeaturesV2):
                skill = feats.skill
                values = np.asarray(feats.values, dtype=np.float64)
            else:
                skill = feats
                values = np.zeros(N_V2_COLUMNS, dtype=np.float64)
                for j, rate in enumerate(skill.rates):
                    if rate is not None and math.isfinite(float(rate)):
                        values[j] = float(rate)
                    elif skill.league_rates[j] is not None:
                        values[j] = float(skill.league_rates[j])
            rates = np.array(
                [np.nan if v is None else float(v) for v in skill.rates], dtype=np.float64
            )
            sds = np.array([np.nan if v is None else float(v) for v in skill.sds], dtype=np.float64)
            out[pid] = FeatureRow(
                player_id=pid,
                day_ord=int(day_ord),
                values=values,
                rates=rates,
                sds=sds,
                fallbacks=tuple(bool(f) for f in skill.fallbacks),
                prior_appearances=int(skill.prior_appearances),
                last_prior_team=skill.last_prior_team_id,
                in_universe=pid in universe_set,
                appearing=pid in appearing_set,
                arm_status=str(skill.arm_status),
            )
        return out


# --- prior models ---------------------------------------------------------------


@dataclass(frozen=True)
class ExampleV2:
    """One prior-training example (season-opening features -> season RAPM)."""

    player_id: int
    values: FloatArr  # (len(V2_COLUMNS),) finite
    rates: FloatArr  # (17,) NaN = missing
    target_off: float
    target_def: float
    exposure_off: float
    exposure_def: float
    prior_appearances: int
    season: int


@dataclass
class PriorV2Fit:
    """Veteran/rookie standardized-ridge priors (mode selects the matrix)."""

    mode: str  # rate17 | full | full_noage
    use_rookie: bool
    veteran_off: LinearPrior
    veteran_def: LinearPrior
    rookie_off: LinearPrior | None = None
    rookie_def: LinearPrior | None = None
    veteran_off_mse: float = 0.0
    veteran_def_mse: float = 0.0
    rookie_off_mse: float = 0.0
    rookie_def_mse: float = 0.0
    n_veteran_off: int = 0
    n_veteran_def: int = 0
    n_rookie_off: int = 0
    n_rookie_def: int = 0
    diagnostics: dict[str, Any] = field(default_factory=dict)

    def veteran_indices(self) -> tuple[int, ...]:
        if self.mode == "rate17":
            return RATE17_INDICES
        if self.mode == "full_noage":
            return NOAGE_VETERAN_INDICES
        return FULL_VETERAN_INDICES

    def matrix_for(self, rows: Sequence[FeatureRow]) -> FloatArr:
        if self.mode == "rate17":
            return np.vstack([r.rates for r in rows]) if rows else np.zeros((0, 17))
        return np.vstack([r.values for r in rows]) if rows else np.zeros((0, N_V2_COLUMNS))

    def predict(self, rows: Sequence[FeatureRow]) -> tuple[FloatArr, FloatArr, FloatArr, FloatArr]:
        """Return (off, def, off_training_mse_per_row, def_training_mse_per_row)."""
        if not rows:
            empty = np.zeros(0, dtype=np.float64)
            return empty, empty, empty, empty
        matrix = self.matrix_for(rows)
        off = np.asarray(self.veteran_off.predict(matrix), dtype=np.float64)
        dfn = np.asarray(self.veteran_def.predict(matrix), dtype=np.float64)
        off_mse = np.full(len(rows), self.veteran_off_mse, dtype=np.float64)
        def_mse = np.full(len(rows), self.veteran_def_mse, dtype=np.float64)
        if self.use_rookie and self.rookie_off is not None and self.rookie_def is not None:
            values = np.vstack([r.values for r in rows])
            rookie_mask = np.array([r.prior_appearances == 0 for r in rows], dtype=bool)
            if bool(np.any(rookie_mask)):
                off[rookie_mask] = np.asarray(
                    self.rookie_off.predict(values[rookie_mask]), dtype=np.float64
                )
                dfn[rookie_mask] = np.asarray(
                    self.rookie_def.predict(values[rookie_mask]), dtype=np.float64
                )
                off_mse[rookie_mask] = self.rookie_off_mse
                def_mse[rookie_mask] = self.rookie_def_mse
        return off, dfn, off_mse, def_mse

    def feature_variance(self, rows: Sequence[FeatureRow], day: date) -> tuple[FloatArr, FloatArr]:
        """v1-style skill-SD propagation through the fitted linear priors."""
        if not rows:
            empty = np.zeros(0, dtype=np.float64)
            return empty, empty
        sds = np.vstack([r.sds for r in rows])
        support = supported_channel_mask(day, None, ImpactConfig())

        def var_for(model: LinearPrior, *, rate_offset: int) -> FloatArr:
            coef_scaled = np.asarray(model.coefficients, dtype=np.float64) / np.asarray(
                model.scale, dtype=np.float64
            )
            out = np.zeros(len(rows), dtype=np.float64)
            for k, col in enumerate(model.features):
                # Rate columns are the first 17 in both the v2 vector and the
                # rate17 matrix; rate_offset maps a model column to a channel.
                channel = col - rate_offset if self.mode == "rate17" else col
                if channel < 0 or channel >= len(CHANNEL_NAMES):
                    continue
                if not support[channel]:
                    continue
                sub = np.where(np.isfinite(sds[:, channel]), sds[:, channel], 0.0)
                out += (coef_scaled[k] ** 2) * (sub**2)
            return out

        rate_offset = 0
        var_off = var_for(self.veteran_off, rate_offset=rate_offset)
        var_def = var_for(self.veteran_def, rate_offset=rate_offset)
        if self.use_rookie and self.rookie_off is not None and self.rookie_def is not None:
            rookie_mask = np.array([r.prior_appearances == 0 for r in rows], dtype=bool)
            if bool(np.any(rookie_mask)):
                # Rookie columns are draft/combine only: no skill SDs enter.
                var_off[rookie_mask] = 0.0
                var_def[rookie_mask] = 0.0
        return var_off, var_def


@dataclass
class V1PriorAdapter:
    """Wrap a v1 ``PriorFit`` so the walker can treat it like ``PriorV2Fit``."""

    fit: PriorFit
    mode: str = "v1"
    use_rookie: bool = False

    def predict(self, rows: Sequence[FeatureRow]) -> tuple[FloatArr, FloatArr, FloatArr, FloatArr]:
        if not rows:
            empty = np.zeros(0, dtype=np.float64)
            return empty, empty, empty, empty
        matrix = np.vstack([r.rates for r in rows])
        off, dfn = prior_predict(self.fit, matrix)
        return (
            np.asarray(off, dtype=np.float64),
            np.asarray(dfn, dtype=np.float64),
            np.full(len(rows), float(self.fit.off_training_mse), dtype=np.float64),
            np.full(len(rows), float(self.fit.def_training_mse), dtype=np.float64),
        )

    def feature_variance(self, rows: Sequence[FeatureRow], day: date) -> tuple[FloatArr, FloatArr]:
        if not rows:
            empty = np.zeros(0, dtype=np.float64)
            return empty, empty
        sds = np.vstack([r.sds for r in rows])
        support = supported_channel_mask(day, None, ImpactConfig())
        return (
            prior_feature_variance(self.fit.off_model, sds, support),
            prior_feature_variance(self.fit.def_model, sds, support),
        )


PriorPredictor = PriorV2Fit | V1PriorAdapter


def fit_priors_v2(
    examples: Sequence[ExampleV2],
    eval_season: int,
    *,
    mode: str = "full",
    use_rookie: bool = True,
    era_half_life: float | None = ERA_HALF_LIFE_SEASONS,
    min_possessions: int = SPM_MIN_POSSESSIONS,
) -> PriorV2Fit:
    """Fit veteran (+ optional rookie) off/def priors, v1 ``fit_prior`` rules.

    Weights are ``exposure/(exposure+1000)`` times the era weight
    ``0.5 ** ((Y - s) / era_half_life)`` (``None`` = no era decay).
    ``mode="rate17"`` fits the veteran on the 17 v1 rates (NaN-aware);
    ``"full"``/``"full_noage"`` fit on the finite v2 vector (with/without
    the gated age columns).  The rookie model always uses the draft +
    combine columns of the v2 vector.
    """
    if mode not in ("rate17", "full", "full_noage"):
        raise ValueError(f"unknown prior column mode {mode!r}")
    veteran_idx: tuple[int, ...] = (
        RATE17_INDICES
        if mode == "rate17"
        else NOAGE_VETERAN_INDICES
        if mode == "full_noage"
        else FULL_VETERAN_INDICES
    )

    def build(side: str, *, rookie: bool) -> tuple[LinearPrior, float, int, dict[str, Any]]:
        rows: list[ExampleV2] = []
        for e in examples:
            if rookie:
                if e.prior_appearances != 0:
                    continue
            elif e.prior_appearances <= 0:
                continue
            if side == "offense":
                if e.exposure_off < min_possessions or not math.isfinite(e.target_off):
                    continue
            else:
                if e.exposure_def < min_possessions or not math.isfinite(e.target_def):
                    continue
            rows.append(e)
        if len(rows) < 10:
            raise ValueError(
                f"too few {'rookie' if rookie else 'veteran'} prior examples for {side}: {len(rows)}"
            )
        if side == "offense":
            y = np.array([e.target_off for e in rows], dtype=np.float64)
            exp = np.array([e.exposure_off for e in rows], dtype=np.float64)
        else:
            y = np.array([e.target_def for e in rows], dtype=np.float64)
            exp = np.array([e.exposure_def for e in rows], dtype=np.float64)
        seasons = np.array([e.season for e in rows], dtype=np.int64)
        weights = exp / (exp + PRIOR_WEIGHT_SCALE)
        if era_half_life is not None:
            weights = weights * np.power(
                0.5, (float(eval_season) - seasons.astype(np.float64)) / float(era_half_life)
            )
        if rookie:
            values = np.vstack([e.values for e in rows]).astype(np.float64)
            idxs = ROOKIE_INDICES
        elif mode == "rate17":
            values = np.vstack([e.rates for e in rows]).astype(np.float64)
            idxs = veteran_idx
        else:
            values = np.vstack([e.values for e in rows]).astype(np.float64)
            idxs = veteran_idx
        model = fit_prior(values, y, weights, idxs)
        pred = model.predict(values)
        mse = float(np.sum(weights * (y - pred) ** 2) / np.sum(weights))
        diag = {
            "side": side,
            "rookie": bool(rookie),
            "n_examples": int(len(rows)),
            "features": [int(i) for i in idxs],
            "coefficients_standardized": [float(c) for c in model.coefficients],
            "means": [float(v) for v in model.mean],
            "scales": [float(v) for v in model.scale],
            "intercept": float(model.intercept),
            "weighted_training_mse": mse,
            "spm_ridge": float(SPM_RIDGE),
            "weight_formula": "exposure/(exposure+1000) * era",
            "era_half_life_seasons": era_half_life,
            "min_possessions": int(min_possessions),
            "eval_season": int(eval_season),
        }
        return model, mse, len(rows), diag

    v_off, v_off_mse, n_vo, d_vo = build("offense", rookie=False)
    v_def, v_def_mse, n_vd, d_vd = build("defense", rookie=False)
    rookie_off: LinearPrior | None = None
    rookie_def: LinearPrior | None = None
    r_off_mse = r_def_mse = 0.0
    n_ro = n_rd = 0
    diag_r: dict[str, Any] = {}
    if use_rookie:
        rookie_off, r_off_mse, n_ro, d_ro = build("offense", rookie=True)
        rookie_def, r_def_mse, n_rd, d_rd = build("defense", rookie=True)
        diag_r = {"offense": d_ro, "defense": d_rd}
    return PriorV2Fit(
        mode=mode,
        use_rookie=bool(use_rookie),
        veteran_off=v_off,
        veteran_def=v_def,
        rookie_off=rookie_off,
        rookie_def=rookie_def,
        veteran_off_mse=float(v_off_mse),
        veteran_def_mse=float(v_def_mse),
        rookie_off_mse=float(r_off_mse),
        rookie_def_mse=float(r_def_mse),
        n_veteran_off=int(n_vo),
        n_veteran_def=int(n_vd),
        n_rookie_off=int(n_ro),
        n_rookie_def=int(n_rd),
        diagnostics={"veteran": {"offense": d_vo, "defense": d_vd}, "rookie": diag_r},
    )


# --- season targets -------------------------------------------------------------


@dataclass(frozen=True)
class SeasonTargetV2:
    season: int
    variant: str
    player_ids: tuple[int, ...]
    intercept: float
    gamma: FloatArr
    off: FloatArr
    dfn: FloatArr
    exposure_off: FloatArr
    exposure_def: FloatArr
    n_possessions: int

    def position(self, player_id: int) -> int | None:
        pos = int(np.searchsorted(np.asarray(self.player_ids, dtype=np.int64), player_id))
        if pos >= len(self.player_ids) or self.player_ids[pos] != int(player_id):
            return None
        return pos


def fit_season_target_v2(
    panel: PanelV2, season: int, variant: str, *, with_luck_required: bool = True
) -> SeasonTargetV2:
    """Zero-prior RAPM season target under one variant (spec section 5.2)."""
    if variant not in TARGET_VARIANTS:
        raise ValueError(f"unknown target variant {variant!r}")
    base = panel.base
    mask = base.regular & (base.season == int(season))
    if not bool(np.any(mask)):
        raise ValueError(f"no regular possessions in season {season}")
    design, rows = _subdesign(base, mask)
    y_raw = base.y_pp100[rows]
    use_context = variant in ("raw_context", "luck_context")
    if variant == "luck_context":
        if panel.y_luck_pp100 is None:
            if with_luck_required:
                raise ValueError("luck variant requires panel y_luck_pp100")
            y = y_raw
        else:
            y = np.asarray(panel.y_luck_pp100, dtype=np.float64)[rows]
    else:
        y = y_raw
    context = np.asarray(panel.context, dtype=np.float64)[rows] if use_context else None
    fit = fit_context_ridge(design, y, Z=context, ridge_off=OFFENSE_RIDGE, ridge_def=DEFENSE_RIDGE)
    centered = v1_centered(fit)
    return SeasonTargetV2(
        season=int(season),
        variant=variant,
        player_ids=tuple(int(p) for p in base.player_ids),
        intercept=float(centered.intercept),
        gamma=np.asarray(centered.gamma, dtype=np.float64),
        off=np.asarray(centered.eff_off, dtype=np.float64),
        dfn=np.asarray(centered.eff_def, dtype=np.float64),
        exposure_off=np.asarray(centered.exposure_off, dtype=np.float64),
        exposure_def=np.asarray(centered.exposure_def, dtype=np.float64),
        n_possessions=int(len(rows)),
    )


def build_season_targets(
    panel_cache_dir: Path, output_dir: Path, seasons: Sequence[int] = TARGET_SEASONS
) -> dict[str, Any]:
    """Fit and cache all target variants per season (exclusive-create)."""
    output_dir = Path(output_dir)
    manifest_path = output_dir / "manifest.json"
    if manifest_path.exists():
        raise FileExistsError(f"refusing to overwrite targets manifest {manifest_path}")
    _require_outside_repo(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    panel_manifest_sha = _verified_panel_manifest_sha(Path(panel_cache_dir))
    entries: dict[str, Any] = {}
    for season in seasons:
        panel, _audits = load_panel_v2_from_cache(panel_cache_dir, [int(season)])
        for variant in TARGET_VARIANTS:
            target = fit_season_target_v2(panel, int(season), variant)
            filename = f"{int(season)}_{variant}.npz"
            destination = output_dir / filename
            if destination.exists():
                raise FileExistsError(f"refusing to overwrite {destination}")
            np.savez_compressed(
                destination,
                player_ids=np.asarray(target.player_ids, dtype=np.int64),
                intercept=np.asarray(target.intercept, dtype=np.float64),
                gamma=np.asarray(target.gamma, dtype=np.float64),
                off=np.asarray(target.off, dtype=np.float64),
                dfn=np.asarray(target.dfn, dtype=np.float64),
                exposure_off=np.asarray(target.exposure_off, dtype=np.float64),
                exposure_def=np.asarray(target.exposure_def, dtype=np.float64),
                n_possessions=np.asarray(target.n_possessions, dtype=np.int64),
            )
            entries[f"{int(season)}:{variant}"] = {
                "file": filename,
                "sha256": _sha256_file(destination),
                "n_possessions": int(target.n_possessions),
                "intercept": float(target.intercept),
            }
        del panel
        gc.collect()
    manifest = {
        "version": VERSION,
        "panel_cache_manifest_sha256": panel_manifest_sha,
        "module_sha256": _sha256_file(Path(__file__)),
        "seasons": [int(s) for s in seasons],
        "variants": list(TARGET_VARIANTS),
        "ridges": {"offense": OFFENSE_RIDGE, "defense": DEFENSE_RIDGE},
        "entries": entries,
    }
    _exclusive_json(manifest_path, manifest)
    manifest["manifest_sha256"] = _sha256_file(manifest_path)
    return manifest


class SeasonTargetsStore:
    """Loads cached season targets by (season, variant)."""

    def __init__(self, directory: Path, *, verify_hashes: bool = True) -> None:
        self.directory = Path(directory)
        self.manifest: dict[str, Any] = json.loads(
            (self.directory / "manifest.json").read_text(encoding="utf-8")
        )
        self._verify = bool(verify_hashes)
        self._cache: dict[tuple[int, str], SeasonTargetV2] = {}

    @property
    def manifest_sha256(self) -> str:
        return _sha256_file(self.directory / "manifest.json")

    def get(self, season: int, variant: str) -> SeasonTargetV2:
        key = (int(season), variant)
        cached = self._cache.get(key)
        if cached is not None:
            return cached
        entry = self.manifest["entries"][f"{int(season)}:{variant}"]
        path = self.directory / str(entry["file"])
        if self._verify and _sha256_file(path) != str(entry["sha256"]):
            raise ValueError(f"targets file {path} sha256 mismatch")
        with np.load(path, allow_pickle=False) as data:
            target = SeasonTargetV2(
                season=int(season),
                variant=variant,
                player_ids=tuple(int(p) for p in np.asarray(data["player_ids"]).tolist()),
                intercept=float(np.asarray(data["intercept"])),
                gamma=np.asarray(data["gamma"], dtype=np.float64),
                off=np.asarray(data["off"], dtype=np.float64),
                dfn=np.asarray(data["dfn"], dtype=np.float64),
                exposure_off=np.asarray(data["exposure_off"], dtype=np.float64),
                exposure_def=np.asarray(data["exposure_def"], dtype=np.float64),
                n_possessions=int(np.asarray(data["n_possessions"])),
            )
        self._cache[key] = target
        return target


# --- feature store --------------------------------------------------------------


@dataclass
class _SeasonPlan:
    season: int
    opening_ord: int
    roster: IntArr  # players appearing in the season (regular) at any point
    appearing_by_day: dict[int, IntArr]
    regular_days: list[int]


def _season_plan(panel_cache_dir: Path, season: int) -> _SeasonPlan:
    panel, _audits = load_panel_v2_from_cache(panel_cache_dir, [int(season)])
    base = panel.base
    regular = base.regular & (base.season == int(season))
    if not bool(np.any(regular)):
        raise ValueError(f"no regular possessions in season {season}")
    opening_ord = int(np.min(base.known_ord[regular]))
    seg_mask = regular[base.seg_possession]
    seg_day = base.known_ord[base.seg_possession[seg_mask]]
    seg_off = base.seg_offense[seg_mask]
    seg_def = base.seg_defense[seg_mask]
    roster = np.unique(np.concatenate([seg_off.ravel(), seg_def.ravel()])).astype(np.int64)
    appearing: dict[int, IntArr] = {}
    order = np.argsort(seg_day, kind="stable")
    uniq_days, starts = np.unique(seg_day[order], return_index=True)
    sorted_off = seg_off[order]
    sorted_def = seg_def[order]
    for gi, day in enumerate(uniq_days.tolist()):
        lo = int(starts[gi])
        hi = int(starts[gi + 1]) if gi + 1 < len(uniq_days) else len(order)
        players = np.unique(
            np.concatenate([sorted_off[lo:hi].ravel(), sorted_def[lo:hi].ravel()])
        ).astype(np.int64)
        appearing[int(day)] = players
    return _SeasonPlan(
        season=int(season),
        opening_ord=opening_ord,
        roster=roster,
        appearing_by_day=appearing,
        regular_days=[int(d) for d in uniq_days.tolist()],
    )


def _season_of_ord(day_ord: int, plans: Mapping[int, _SeasonPlan]) -> int:
    from bil.models.m12_skills import season_of_date

    return int(season_of_date(date.fromordinal(int(day_ord))))


class FeatureStore:
    """Per-season npz feature store with sha256 manifest verification."""

    def __init__(self, directory: Path, *, verify_hashes: bool = True) -> None:
        self.directory = Path(directory)
        manifest_path = self.directory / "manifest.json"
        self.manifest: dict[str, Any] = json.loads(manifest_path.read_text(encoding="utf-8"))
        self._verify = bool(verify_hashes)
        self._seasons: dict[int, dict[str, Any]] = {}
        self._index: dict[int, dict[tuple[int, int], int]] = {}
        self._universe_cache: dict[int, list[int]] = {}
        self.opening_ord_by_season: dict[int, int] = {
            int(s): int(v) for s, v in self.manifest.get("opening_ord_by_season", {}).items()
        }

    @property
    def manifest_sha256(self) -> str:
        return _sha256_file(self.directory / "manifest.json")

    def _load_season(self, season: int) -> dict[str, Any]:
        cached = self._seasons.get(int(season))
        if cached is not None:
            return cached
        entry = self.manifest["seasons"][str(int(season))]
        path = self.directory / str(entry["file"])
        if self._verify and _sha256_file(path) != str(entry["sha256"]):
            raise ValueError(f"feature store file {path} sha256 mismatch")
        with np.load(path, allow_pickle=False) as data:
            arrays = {key: np.asarray(data[key]) for key in data.files}
        self._seasons[int(season)] = arrays
        days = np.asarray(arrays["day_ord"], dtype=np.int64)
        players = np.asarray(arrays["player_id"], dtype=np.int64)
        self._index[int(season)] = {
            (int(d), int(p)): i for i, (d, p) in enumerate(zip(days.tolist(), players.tolist()))
        }
        return arrays

    def _season_for_day(self, day_ord: int) -> int:
        from bil.models.m12_skills import season_of_date

        return int(season_of_date(date.fromordinal(int(day_ord))))

    def _row(self, arrays: dict[str, Any], idx: int) -> FeatureRow:
        teams = [str(t) for t in np.asarray(arrays["teams"]).tolist()]
        team_code = int(np.asarray(arrays["last_team_code"])[idx])
        fallback_mask = int(np.asarray(arrays["fallback_mask"])[idx])
        fallbacks = tuple(bool(fallback_mask & (1 << j)) for j in range(len(CHANNEL_NAMES)))
        return FeatureRow(
            player_id=int(np.asarray(arrays["player_id"])[idx]),
            day_ord=int(np.asarray(arrays["day_ord"])[idx]),
            values=np.asarray(arrays["values"][idx], dtype=np.float64),
            rates=np.asarray(arrays["rates"][idx], dtype=np.float64),
            sds=np.asarray(arrays["sds"][idx], dtype=np.float64),
            fallbacks=fallbacks,
            prior_appearances=int(np.asarray(arrays["prior_appearances"])[idx]),
            last_prior_team=None if team_code < 0 else teams[team_code],
            in_universe=bool(np.asarray(arrays["in_universe"])[idx]),
            appearing=bool(np.asarray(arrays["appearing"])[idx]),
            arm_status=str(np.asarray(arrays["arm_status"])[idx]),
        )

    def rows_for(
        self, day_ord: int, player_ids: Sequence[int], *, want_universe: bool
    ) -> dict[int, FeatureRow]:
        season = self._season_for_day(int(day_ord))
        arrays = self._load_season(season)
        index = self._index[season]
        wanted = {int(p) for p in player_ids}
        if want_universe:
            wanted.update(self.universe_ids(int(day_ord)))
        out: dict[int, FeatureRow] = {}
        for pid in sorted(wanted):
            idx = index.get((int(day_ord), pid))
            if idx is None:
                raise KeyError(
                    f"feature store missing day {day_ord} player {pid} (season {season})"
                )
            out[pid] = self._row(arrays, idx)
        return out

    def universe_ids(self, day_ord: int) -> list[int]:
        cached = self._universe_cache.get(int(day_ord))
        if cached is not None:
            return list(cached)
        season = self._season_for_day(int(day_ord))
        arrays = self._load_season(season)
        days = np.asarray(arrays["day_ord"], dtype=np.int64)
        players = np.asarray(arrays["player_id"], dtype=np.int64)
        in_universe = np.asarray(arrays["in_universe"], dtype=bool)
        mask = (days == int(day_ord)) & in_universe
        result = [int(p) for p in players[mask].tolist()]
        self._universe_cache[int(day_ord)] = result
        return list(result)

    def day_rows(self, day_ord: int) -> list[FeatureRow]:
        season = self._season_for_day(int(day_ord))
        arrays = self._load_season(season)
        days = np.asarray(arrays["day_ord"], dtype=np.int64)
        return [self._row(arrays, i) for i in np.flatnonzero(days == int(day_ord)).tolist()]


def build_feature_store(
    data_root: Path,
    panel_cache_dir: Path,
    output_dir: Path,
    *,
    opening_seasons: Sequence[int] = STORE_OPENING_SEASONS,
    gameday_seasons: Sequence[int] = STORE_GAMEDAY_SEASONS,
    eval_seasons: Sequence[int] = STORE_EVAL_SEASONS,
) -> dict[str, Any]:
    """One chronological V2 provider pass over all needed origins.

    Needed origins: season openings for ``opening_seasons`` (full season
    roster rows, mirroring v1 ``build_prior_examples``) and every regular
    game day of ``gameday_seasons`` (appearing players, plus the provider
    universe on ``eval_seasons`` days).  Roster *inclusion* at an opening
    is retrospective (the season's eventual players); every feature
    *value* is computed by the provider from strictly-earlier data.
    """
    from bil.models.m12_skills import load_ages, load_player_games
    from bil.models.m12_v2_features import (
        HISTORY_START_SEASON,
        V2_FIT_SEASONS,
        V2FeatureProvider,
        load_combine_records,
        load_draft_records,
        load_tracking_by_season,
        v2_skills_config,
    )

    output_dir = Path(output_dir)
    manifest_path = output_dir / "manifest.json"
    if manifest_path.exists():
        raise FileExistsError(f"refusing to overwrite store manifest {manifest_path}")
    _require_outside_repo(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    panel_manifest_sha = _verified_panel_manifest_sha(Path(panel_cache_dir))
    started = time.perf_counter()

    plans: dict[int, _SeasonPlan] = {}
    for season in sorted({int(s) for s in opening_seasons} | {int(s) for s in gameday_seasons}):
        plans[season] = _season_plan(panel_cache_dir, season)
    plan_seconds = _now_seconds(started)

    needed: dict[int, set[int]] = {}
    appearing_map: dict[int, set[int]] = {}
    eval_days: set[int] = set()
    opening_days: dict[int, int] = {}
    for season, plan in plans.items():
        opening_days[plan.opening_ord] = season
        if season in opening_seasons:
            needed.setdefault(plan.opening_ord, set()).update(int(p) for p in plan.roster.tolist())
        if season in gameday_seasons:
            for day in plan.regular_days:
                ids = {int(p) for p in plan.appearing_by_day[day].tolist()}
                appearing_map[day] = ids
                needed.setdefault(day, set()).update(ids)
                if season in eval_seasons:
                    eval_days.add(day)
    for day in opening_days:
        # Opening-day appearing players are part of the roster already;
        # universe rows at openings are included for ratings completeness.
        pass

    ages, age_info = load_ages(data_root)
    draft_records, draft_info = load_draft_records(data_root)
    combine_records, combine_info = load_combine_records(
        data_root / "processed/lagged-tracking-v2-1-release/combine.parquet"
    )
    tracking_by_season, tracking_info = load_tracking_by_season(
        data_root / "processed/lagged-tracking-v2-1-release", range(2004, 2026)
    )
    rows, load_info = load_player_games(data_root, tuple(range(HISTORY_START_SEASON, 2026)))
    provider = V2FeatureProvider(
        rows,
        ages=ages,
        draft_records=draft_records,
        combine_records=combine_records,
        tracking_by_season=tracking_by_season,  # type: ignore[arg-type]
        config=v2_skills_config(),
    )

    buffers: dict[int, dict[str, Any]] = {}

    def buffer_for(season: int) -> dict[str, Any]:
        buf = buffers.get(season)
        if buf is None:
            buf = {
                "day_ord": [],
                "player_id": [],
                "values": [],
                "rates": [],
                "sds": [],
                "fallback_mask": [],
                "prior_appearances": [],
                "last_team_code": [],
                "in_universe": [],
                "appearing": [],
                "arm_status": [],
                "teams": [],
                "_team_codes": {},
            }
            buffers[season] = buf
        return buf

    entries: dict[str, Any] = {}
    walk_started = time.perf_counter()
    days_sorted = sorted(needed)
    current_season: int | None = None

    def flush(season: int) -> None:
        buf = buffers.pop(season)
        filename = f"{season}.npz"
        destination = output_dir / filename
        if destination.exists():
            raise FileExistsError(f"refusing to overwrite {destination}")
        np.savez_compressed(
            destination,
            day_ord=np.asarray(buf["day_ord"], dtype=np.int64),
            player_id=np.asarray(buf["player_id"], dtype=np.int64),
            values=np.asarray(buf["values"], dtype=np.float64),
            rates=np.asarray(buf["rates"], dtype=np.float64),
            sds=np.asarray(buf["sds"], dtype=np.float64),
            fallback_mask=np.asarray(buf["fallback_mask"], dtype=np.int64),
            prior_appearances=np.asarray(buf["prior_appearances"], dtype=np.int64),
            last_team_code=np.asarray(buf["last_team_code"], dtype=np.int64),
            in_universe=np.asarray(buf["in_universe"], dtype=bool),
            appearing=np.asarray(buf["appearing"], dtype=bool),
            arm_status=np.asarray(buf["arm_status"]),
            teams=np.asarray(buf["teams"]),
        )
        entries[str(season)] = {
            "file": filename,
            "sha256": _sha256_file(destination),
            "rows": int(len(buf["day_ord"])),
            "days": int(len(set(buf["day_ord"]))),
        }
        print(
            f"feature-store season {season}: rows={len(buf['day_ord'])} "
            f"rss={(_peak_rss_bytes() or 0) / 1e9:.2f}GB",
            flush=True,
        )

    for position, day_ord in enumerate(days_sorted):
        season = _season_of_ord(day_ord, plans)
        if current_season is not None and season != current_season:
            flush(current_season)
        current_season = season
        origin_date = date.fromordinal(int(day_ord))
        want_universe = day_ord in eval_days or day_ord in opening_days
        universe_set: set[int] = set()
        if want_universe:
            for pid_str in provider.universe(origin_date):
                try:
                    universe_set.add(int(pid_str))
                except (TypeError, ValueError):
                    continue
        wanted = sorted(needed[int(day_ord)] | universe_set)
        appearing_ids = appearing_map.get(int(day_ord), set())
        buf = buffer_for(season)
        team_map: dict[str, int] = buf["_team_codes"]
        for pid in wanted:
            feats = provider.features(str(pid), origin_date)
            skill = feats.skill
            if skill.last_prior_team_id is None:
                team_code = -1
            else:
                team_code = team_map.setdefault(skill.last_prior_team_id, len(buf["teams"]))
                if team_code == len(buf["teams"]):
                    buf["teams"].append(skill.last_prior_team_id)
            fallback_mask = 0
            for j, flag in enumerate(skill.fallbacks):
                if flag:
                    fallback_mask |= 1 << j
            buf["day_ord"].append(int(day_ord))
            buf["player_id"].append(int(pid))
            buf["values"].append(np.asarray(feats.values, dtype=np.float64))
            buf["rates"].append(
                np.array([np.nan if v is None else float(v) for v in skill.rates], dtype=np.float64)
            )
            buf["sds"].append(
                np.array([np.nan if v is None else float(v) for v in skill.sds], dtype=np.float64)
            )
            buf["fallback_mask"].append(fallback_mask)
            buf["prior_appearances"].append(int(feats.prior_appearances))
            buf["last_team_code"].append(int(team_code))
            buf["in_universe"].append(pid in universe_set)
            buf["appearing"].append(pid in appearing_ids)
            buf["arm_status"].append(str(skill.arm_status))
        if position + 1 < len(days_sorted):
            provider.evict_before(date.fromordinal(int(days_sorted[position + 1])))
    if current_season is not None:
        flush(current_season)

    manifest = {
        "version": VERSION,
        "panel_cache_manifest_sha256": panel_manifest_sha,
        "module_sha256": _sha256_file(Path(__file__)),
        "features_module_sha256": _sha256_file(
            Path(__file__).resolve().parent / "m12_v2_features.py"
        ),
        "config": {
            "history_start_season": HISTORY_START_SEASON,
            "fit_seasons": list(V2_FIT_SEASONS),
            "n_v2_columns": N_V2_COLUMNS,
            "v2_columns": list(V2_COLUMNS),
            "opening_seasons": [int(s) for s in opening_seasons],
            "gameday_seasons": [int(s) for s in gameday_seasons],
            "eval_seasons": [int(s) for s in eval_seasons],
        },
        "opening_ord_by_season": {str(s): int(p.opening_ord) for s, p in sorted(plans.items())},
        "aux_info": {
            "ages": age_info,
            "draft": draft_info,
            "combine": combine_info,
            "tracking_seasons": {
                str(k): {"kept": v["kept"], "dropped": v["dropped"], "sha256": v.get("sha256")}
                for k, v in tracking_info.get("seasons", {}).items()
            },
            "tracking_gaps": tracking_info.get("gaps", []),
            "player_games_gaps": load_info.get("gaps", []),
        },
        "provider_diagnostics": provider.diagnostics(),
        "seasons": entries,
        "plan_seconds": plan_seconds,
        "walk_seconds": _now_seconds(walk_started),
        "total_seconds": _now_seconds(started),
        "peak_rss_bytes": _peak_rss_bytes(),
    }
    _exclusive_json(manifest_path, manifest)
    manifest["manifest_sha256"] = _sha256_file(manifest_path)
    return manifest


def build_prior_examples_from_store(
    store: FeatureStore,
    targets: SeasonTargetsStore,
    seasons: Sequence[int],
    *,
    variant: str,
) -> list[ExampleV2]:
    """Examples mirroring v1 ``build_prior_examples`` from store + targets."""
    examples: list[ExampleV2] = []
    for season in seasons:
        season = int(season)
        target = targets.get(season, variant)
        opening_ord = store.opening_ord_by_season.get(season)
        if opening_ord is None:
            raise ValueError(f"feature store has no opening for season {season}")
        rows_by_pid: dict[int, FeatureRow] = {}
        wanted: list[int] = []
        for pos, pid in enumerate(target.player_ids):
            if target.exposure_off[pos] <= 0 and target.exposure_def[pos] <= 0:
                continue
            wanted.append(int(pid))
        rows_by_pid = store.rows_for(int(opening_ord), wanted, want_universe=False)
        for pos, pid in enumerate(target.player_ids):
            if target.exposure_off[pos] <= 0 and target.exposure_def[pos] <= 0:
                continue
            row = rows_by_pid[int(pid)]
            examples.append(
                ExampleV2(
                    player_id=int(pid),
                    values=np.asarray(row.values, dtype=np.float64),
                    rates=np.asarray(row.rates, dtype=np.float64),
                    target_off=float(target.off[pos]),
                    target_def=float(target.dfn[pos]),
                    exposure_off=float(target.exposure_off[pos]),
                    exposure_def=float(target.exposure_def[pos]),
                    prior_appearances=int(row.prior_appearances),
                    season=season,
                )
            )
    return examples


# --- fold walker ----------------------------------------------------------------


@dataclass(frozen=True)
class ArmConfig:
    """One ladder arm (or a frozen final config) for ``evaluate_fold_v2``."""

    name: str
    learner: str = "ridge"  # v1 | ridge | kalman
    use_context: bool = False
    decay_half_life: float | None = None
    residual_target: str = "raw"  # raw | luck
    kalman_q_mult: float | None = None
    kalman_q_season_mult: float | None = None
    prior_seasons: tuple[int, ...] = ()
    fallback_channels: tuple[int, ...] = tuple(range(len(CHANNEL_NAMES)))


@dataclass
class CheckpointV2:
    week_ord: int
    checkpoint_ord: int
    train_n: int
    train_max_known_ord: int
    intercept_residual: float
    gamma: FloatArr
    eff_off: FloatArr
    eff_def: FloatArr
    intercept_centered: float
    c_prior_off: float
    c_prior_def: float
    c_resid_off: float
    c_resid_def: float
    sigma2: float
    exposure_off: FloatArr
    exposure_def: FloatArr
    diag_off: FloatArr
    diag_def: FloatArr
    fit_seconds: float
    n_eff: float
    intercept_prior_only: float = 0.0

    def diagnostic(self) -> dict[str, Any]:
        return {
            "week_monday": date.fromordinal(self.week_ord).isoformat(),
            "checkpoint_date": date.fromordinal(self.checkpoint_ord).isoformat(),
            "train_n": int(self.train_n),
            "train_max_known_day": date.fromordinal(self.train_max_known_ord).isoformat(),
            "intercept_residual": float(self.intercept_residual),
            "intercept_combined_centered": float(self.intercept_centered),
            "gamma": [float(g) for g in np.asarray(self.gamma).tolist()],
            "c_prior_off": float(self.c_prior_off),
            "c_prior_def": float(self.c_prior_def),
            "c_resid_off": float(self.c_resid_off),
            "c_resid_def": float(self.c_resid_def),
            "sigma2": float(self.sigma2),
            "n_eff": float(self.n_eff),
            "fit_seconds": float(self.fit_seconds),
        }


@dataclass
class DayArrays:
    needed_ids: IntArr
    values: FloatArr
    rates: FloatArr
    sds: FloatArr
    prior_app: IntArr
    last_team: tuple[str | None, ...]
    in_universe: BoolArr
    appearing: BoolArr
    fallback_mask: IntArr
    arm_status: tuple[str, ...]


@dataclass
class FoldDataV2:
    panel: PanelV2
    eval_season: int
    residual_start_season: int
    prior_seasons: tuple[int, ...]
    player_ids: tuple[int, ...]
    fold_rows_global: IntArr
    y_raw: FloatArr
    y_luck: FloatArr
    context: FloatArr
    known: IntArr
    season_arr: IntArr
    week: IntArr
    game: IntArr
    possession_seq: IntArr
    stream_revision: IntArr
    design: csr_matrix
    seg_local: IntArr
    seg_share: FloatArr
    seg_off: NDArray[np.int64]
    seg_def: NDArray[np.int64]
    seg_by_day: list[tuple[int, IntArr]]
    eval_mask: BoolArr
    eval_rows_local: IntArr
    # Filled lazily by build_bundles (shared across arms of the fold).
    bundles: dict[int, DayArrays] | None = None
    seg_off_idx: NDArray[np.int64] | None = None
    seg_def_idx: NDArray[np.int64] | None = None
    cold_poss: BoolArr | None = None
    traded_poss: BoolArr | None = None

    @property
    def n_players(self) -> int:
        return len(self.player_ids)

    def eval_keys(self) -> list[tuple[int, int, int]]:
        """(known_ord, game_code, possession_seq) per eval row (panel order)."""
        rows = self.eval_rows_local
        return [
            (
                int(self.known[r]),
                int(self.game[r]),
                int(self.possession_seq[r]),
            )
            for r in rows.tolist()
        ]


def build_fold_data_v2(
    panel: PanelV2,
    eval_season: int,
    prior_seasons: Sequence[int] | None = None,
    residual_start_season: int | None = None,
) -> FoldDataV2:
    """Fold rows/design for eval season Y (residual window Y-2..Y, regular).

    ``residual_start_season`` defaults to Y-2 (the v2 rule); the v1
    equivalence configuration passes its own start explicitly.
    """
    base = panel.base
    if panel.y_luck_pp100 is None:
        raise ValueError("fold panel requires y_luck_pp100")
    priors = (
        tuple(int(s) for s in prior_seasons)
        if prior_seasons is not None
        else prior_seasons_for(eval_season)
    )
    residual_start = (
        int(residual_start_season)
        if residual_start_season is not None
        else residual_start_for(eval_season)
    )
    if priors and max(priors) >= residual_start:
        raise ValueError("prior-fit seasons must end before the residual window")
    mask = base.regular & (base.season >= residual_start) & (base.season <= int(eval_season))
    design, rows = _subdesign(base, mask)
    if len(rows) == 0:
        raise ValueError(f"fold Y={eval_season}: no possessions")
    global_to_local = np.full(len(base.season), -1, dtype=np.int64)
    global_to_local[rows] = np.arange(len(rows))
    seg_mask = mask[base.seg_possession]
    seg_local = global_to_local[base.seg_possession[seg_mask]]
    seg_day = base.known_ord[base.seg_possession[seg_mask]]
    order = np.argsort(seg_day, kind="stable")
    uniq_days, starts = np.unique(seg_day[order], return_index=True)
    seg_by_day: list[tuple[int, IntArr]] = []
    for gi, day in enumerate(uniq_days.tolist()):
        lo = int(starts[gi])
        hi = int(starts[gi + 1]) if gi + 1 < len(uniq_days) else len(order)
        seg_by_day.append((int(day), order[lo:hi].astype(np.int64)))
    eval_mask = base.season[rows] == int(eval_season)
    return FoldDataV2(
        panel=panel,
        eval_season=int(eval_season),
        residual_start_season=residual_start,
        prior_seasons=priors,
        player_ids=tuple(int(p) for p in base.player_ids),
        fold_rows_global=rows.astype(np.int64),
        y_raw=np.asarray(base.y_pp100[rows], dtype=np.float64),
        y_luck=np.asarray(panel.y_luck_pp100, dtype=np.float64)[rows],
        context=np.asarray(panel.context, dtype=np.float64)[rows],
        known=np.asarray(base.known_ord[rows], dtype=np.int64),
        season_arr=np.asarray(base.season[rows], dtype=np.int64),
        week=np.asarray(base.week_ord[rows], dtype=np.int64),
        game=np.asarray(base.game_code[rows], dtype=np.int64),
        possession_seq=np.asarray(panel.possession_seq, dtype=np.int64)[rows],
        stream_revision=np.asarray(panel.stream_revision, dtype=np.int64)[rows],
        design=design,
        seg_local=seg_local.astype(np.int64),
        seg_share=np.asarray(base.seg_share[seg_mask], dtype=np.float64),
        seg_off=np.asarray(base.seg_offense[seg_mask], dtype=np.int64),
        seg_def=np.asarray(base.seg_defense[seg_mask], dtype=np.int64),
        seg_by_day=seg_by_day,
        eval_mask=eval_mask,
        eval_rows_local=np.flatnonzero(eval_mask).astype(np.int64),
    )


def _materialize_rows(bundle: DayArrays, day_ord: int = 0) -> list[FeatureRow]:
    rows: list[FeatureRow] = []
    for i in range(len(bundle.needed_ids)):
        mask = int(bundle.fallback_mask[i])
        rows.append(
            FeatureRow(
                player_id=int(bundle.needed_ids[i]),
                day_ord=int(day_ord),
                values=np.asarray(bundle.values[i], dtype=np.float64),
                rates=np.asarray(bundle.rates[i], dtype=np.float64),
                sds=np.asarray(bundle.sds[i], dtype=np.float64),
                fallbacks=tuple(bool(mask & (1 << j)) for j in range(len(CHANNEL_NAMES))),
                prior_appearances=int(bundle.prior_app[i]),
                last_prior_team=bundle.last_team[i],
                in_universe=bool(bundle.in_universe[i]),
                appearing=bool(bundle.appearing[i]),
                arm_status=bundle.arm_status[i],
            )
        )
    return rows


def build_bundles(fold: FoldDataV2, source: FeatureSource) -> None:
    """Fetch per-day feature bundles and cold/traded masks (arm-independent)."""
    if fold.bundles is not None:
        return
    base = fold.panel.base
    bundles: dict[int, DayArrays] = {}
    n_fold = len(fold.y_raw)
    seg_off_idx = np.full(fold.seg_off.shape, -1, dtype=np.int64)
    seg_def_idx = np.full(fold.seg_def.shape, -1, dtype=np.int64)
    cold_int = np.zeros(n_fold, dtype=np.int64)
    traded_int = np.zeros(n_fold, dtype=np.int64)
    for day_ord, segs in fold.seg_by_day:
        off_ids = fold.seg_off[segs]
        def_ids = fold.seg_def[segs]
        appearing_ids = np.unique(np.concatenate([off_ids.ravel(), def_ids.ravel()]))
        season = int(fold.season_arr[int(fold.seg_local[int(segs[0])])]) if len(segs) else -1
        want_universe = season == fold.eval_season
        rows_by_pid = source.rows_for(
            int(day_ord), [int(p) for p in appearing_ids.tolist()], want_universe=want_universe
        )
        needed_ids = np.asarray(sorted(rows_by_pid.keys()), dtype=np.int64)
        num_rows = len(needed_ids)
        values = np.zeros((num_rows, N_V2_COLUMNS), dtype=np.float64)
        rates = np.full((num_rows, len(CHANNEL_NAMES)), np.nan, dtype=np.float64)
        sds = np.full((num_rows, len(CHANNEL_NAMES)), np.nan, dtype=np.float64)
        prior_app = np.zeros(num_rows, dtype=np.int64)
        fallback_mask = np.zeros(num_rows, dtype=np.int64)
        in_universe = np.zeros(num_rows, dtype=bool)
        appearing = np.zeros(num_rows, dtype=bool)
        last_team: list[str | None] = []
        arm_status: list[str] = []
        for pos, pid in enumerate(needed_ids.tolist()):
            row = rows_by_pid[int(pid)]
            values[pos] = np.asarray(row.values, dtype=np.float64)
            rates[pos] = np.asarray(row.rates, dtype=np.float64)
            sds[pos] = np.asarray(row.sds, dtype=np.float64)
            prior_app[pos] = int(row.prior_appearances)
            mask = 0
            for j, flag in enumerate(row.fallbacks):
                if flag:
                    mask |= 1 << j
            fallback_mask[pos] = mask
            in_universe[pos] = bool(row.in_universe)
            appearing[pos] = bool(row.appearing)
            last_team.append(row.last_prior_team)
            arm_status.append(str(row.arm_status))
        bundles[int(day_ord)] = DayArrays(
            needed_ids=needed_ids,
            values=values,
            rates=rates,
            sds=sds,
            prior_app=prior_app,
            last_team=tuple(last_team),
            in_universe=in_universe,
            appearing=appearing,
            fallback_mask=fallback_mask,
            arm_status=tuple(arm_status),
        )
        off_pos = np.searchsorted(needed_ids, off_ids.ravel()).reshape(off_ids.shape)
        def_pos = np.searchsorted(needed_ids, def_ids.ravel()).reshape(def_ids.shape)
        if (
            np.any(off_pos >= num_rows)
            or np.any(needed_ids[np.minimum(off_pos, num_rows - 1)] != off_ids)
            or np.any(def_pos >= num_rows)
            or np.any(needed_ids[np.minimum(def_pos, num_rows - 1)] != def_ids)
        ):
            raise ValueError(f"feature source missing appearing player on day {day_ord}")
        seg_off_idx[segs] = off_pos
        seg_def_idx[segs] = def_pos
        cold_by_needed = prior_app == 0
        seg_cold = cold_by_needed[off_pos].any(axis=1) | cold_by_needed[def_pos].any(axis=1)
        team_by_needed: dict[int, str] = {}
        for seg_row in segs.tolist():
            poss_g = int(fold.fold_rows_global[int(fold.seg_local[int(seg_row)])])
            off_team = str(base.offense_team[poss_g])
            def_team = str(base.defense_team[poss_g])
            for pid in fold.seg_off[int(seg_row)].tolist():
                team_by_needed.setdefault(int(pid), off_team)
            for pid in fold.seg_def[int(seg_row)].tolist():
                team_by_needed.setdefault(int(pid), def_team)
        traded_by_needed = np.array(
            [
                last_team[i] is not None
                and team_by_needed.get(int(pid), "") != ""
                and last_team[i] != team_by_needed.get(int(pid), "")
                for i, pid in enumerate(needed_ids.tolist())
            ],
            dtype=bool,
        )
        seg_traded = traded_by_needed[off_pos].any(axis=1) | traded_by_needed[def_pos].any(axis=1)
        np.add.at(cold_int, fold.seg_local[segs], seg_cold.astype(np.int64))
        np.add.at(traded_int, fold.seg_local[segs], seg_traded.astype(np.int64))
    fold.bundles = bundles
    fold.seg_off_idx = seg_off_idx
    fold.seg_def_idx = seg_def_idx
    fold.cold_poss = cold_int > 0
    fold.traded_poss = traded_int > 0


@dataclass
class ArmFoldResult:
    arm: str
    eval_season: int
    y_eval: FloatArr
    pred_combined: FloatArr
    pred_prior_only: FloatArr
    week_codes: IntArr
    game_codes: IntArr
    cold_eval: BoolArr
    traded_eval: BoolArr
    metrics: dict[str, Any]
    slices: dict[str, Any]
    checkpoints: list[CheckpointV2]
    ratings: list[ImpactRating]
    extras: dict[tuple[int, int], dict[str, Any]]
    timing: dict[str, Any]
    prior_diagnostics: dict[str, Any]


def _slice_metrics(y: FloatArr, pred: FloatArr, mask: BoolArr) -> dict[str, Any]:
    if int(np.count_nonzero(mask)) == 0:
        return {"n": 0, "mse": None, "level_free_mse": None}
    return arm_metrics(y[mask], pred[mask])


def _prior_offsets(
    fold: FoldDataV2,
    prior: PriorPredictor,
    *,
    emit_ratings: bool,
) -> tuple[FloatArr, FloatArr, dict[int, tuple[FloatArr, FloatArr]]]:
    """Per-possession prior offset sums (v1 accumulation algebra)."""
    assert (
        fold.bundles is not None and fold.seg_off_idx is not None and fold.seg_def_idx is not None
    )
    n_fold = len(fold.y_raw)
    prior_off_sum = np.zeros(n_fold, dtype=np.float64)
    prior_def_sum = np.zeros(n_fold, dtype=np.float64)
    prior_by_day: dict[int, tuple[FloatArr, FloatArr]] = {}
    for day_ord, segs in fold.seg_by_day:
        bundle = fold.bundles[int(day_ord)]
        rows = _materialize_rows(bundle, int(day_ord))
        off_all, def_all, _om, _dm = prior.predict(rows)
        if emit_ratings:
            prior_by_day[int(day_ord)] = (off_all, def_all)
        off_idx = fold.seg_off_idx[segs]
        def_idx = fold.seg_def_idx[segs]
        share = fold.seg_share[segs]
        np.add.at(
            prior_off_sum,
            fold.seg_local[segs],
            share * off_all[off_idx].sum(axis=1),
        )
        np.add.at(
            prior_def_sum,
            fold.seg_local[segs],
            share * def_all[def_idx].sum(axis=1),
        )
    return prior_off_sum, prior_def_sum, prior_by_day


def _fallback_flags(bundle: DayArrays, channels: tuple[int, ...]) -> tuple[BoolArr, BoolArr]:
    mask = bundle.fallback_mask
    any_flag = np.zeros(len(mask), dtype=bool)
    all_flag = np.ones(len(mask), dtype=bool)
    for j in channels:
        bit = ((mask >> int(j)) & 1).astype(bool)
        any_flag |= bit
        all_flag &= bit
    return any_flag, all_flag


def _make_rating(
    *,
    pid: int,
    day_ord: int,
    eval_season: int,
    bundle_row_index: int,
    bundle: DayArrays,
    prior_off_c: float,
    prior_def_c: float,
    resid_off_c: float,
    resid_def_c: float,
    var_resid_off: float,
    var_resid_def: float,
    var_prior_off: float,
    var_prior_def: float,
    intercept_centered: float,
    exp_resid_off: float,
    exp_resid_def: float,
    train_max_known_ord: int,
    fallback_channels: tuple[int, ...],
) -> ImpactRating:
    prior_app = int(bundle.prior_app[bundle_row_index])
    any_flag, all_flag = _fallback_flags(bundle, fallback_channels)
    if prior_app == 0:
        fallback = "cold_no_prior_appearance"
    elif exp_resid_off <= 0 and exp_resid_def <= 0:
        fallback = "no_residual_exposure"
    elif bool(all_flag[bundle_row_index]):
        fallback = "league_fallback_skills"
    else:
        fallback = "supported"
    sd_off = float(np.sqrt(max(var_resid_off + var_prior_off, 0.0)))
    sd_def = float(np.sqrt(max(var_resid_def + var_prior_def, 0.0)))
    last_team = bundle.last_team[bundle_row_index]
    return ImpactRating(
        player_id=str(int(pid)),
        origin_date=date.fromordinal(int(day_ord)),
        season_start_year=int(eval_season),
        team_id_at_origin=last_team or "",
        team_source=("last_prior_appearance_team" if last_team else "none_cold_no_prior_team"),
        off_per100=float(prior_off_c + resid_off_c),
        def_per100=float(prior_def_c + resid_def_c),
        net_per100=float(prior_off_c + resid_off_c + prior_def_c + resid_def_c),
        prior_off_per100=float(prior_off_c),
        prior_def_per100=float(prior_def_c),
        residual_off_per100=float(resid_off_c),
        residual_def_per100=float(resid_def_c),
        uncertainty_off_per100=sd_off,
        uncertainty_def_per100=sd_def,
        uncertainty_net_per100=float(np.sqrt(sd_off**2 + sd_def**2)),
        scoring_intercept_per100=float(intercept_centered),
        exposure_off_before_origin=0.0,  # filled by caller (panel exposure cube)
        exposure_def_before_origin=0.0,
        residual_exposure_off=float(exp_resid_off),
        residual_exposure_def=float(exp_resid_def),
        prior_appearances=prior_app,
        fallback_status=fallback,
        skills_fallback_any_included=bool(any_flag[bundle_row_index]),
        in_prior_evidence_universe=bool(bundle.in_universe[bundle_row_index]),
        appearing_on_origin_date=bool(bundle.appearing[bundle_row_index]),
        residual_fit_through=date.fromordinal(int(train_max_known_ord)).isoformat(),
        arm_status=str(bundle.arm_status[bundle_row_index]),
    )


def _ridge_checkpoints(
    fold: FoldDataV2,
    arm: ArmConfig,
    prior_offset: FloatArr,
    prior_off_sum: FloatArr,
    prior_def_sum: FloatArr,
    *,
    learner_override: str | None = None,
    decay_override: float | None | object = ...,
    collect_predictions: bool = True,
) -> tuple[list[CheckpointV2], FloatArr, FloatArr, float]:
    """Weekly ridge/v1 checkpoint loop; returns (checkpoints, pred_combined, pred_prior, fit_seconds)."""
    learner = learner_override or arm.learner
    decay: float | None = (
        arm.decay_half_life if decay_override is ... else cast(float | None, decay_override)
    )
    n_fold = len(fold.y_raw)
    y_target_all = fold.y_luck if arm.residual_target == "luck" else fold.y_raw
    pred_combined = np.full(n_fold, np.nan, dtype=np.float64)
    pred_prior = np.full(n_fold, np.nan, dtype=np.float64)
    checkpoints: list[CheckpointV2] = []
    week_to_checkpoint: dict[int, CheckpointV2] = {}
    luck_cfg = LuckConfig(offense_ridge=OFFENSE_RIDGE, defense_ridge=DEFENSE_RIDGE)
    total_fit = 0.0
    eval_weeks = sorted(int(w) for w in np.unique(fold.week[fold.eval_mask]).tolist())
    for week_ord in eval_weeks:
        week_rows = np.flatnonzero(fold.eval_mask & (fold.week == week_ord))
        checkpoint_ord = int(np.min(fold.known[week_rows]))
        train_mask = fold.known < checkpoint_ord
        train_rows = np.flatnonzero(train_mask)
        if len(train_rows) == 0:
            raise ValueError(f"{arm.name}: empty training window at week {week_ord}")
        if (
            fold.prior_seasons
            and int(np.min(fold.season_arr[train_rows])) < fold.residual_start_season
        ):
            raise ValueError(f"{arm.name}: checkpoint training overlaps prior-fit seasons")
        fit_t0 = time.perf_counter()
        design_train = fold.design[train_mask].tocsr()
        y_train = y_target_all[train_rows]
        offset_train = prior_offset[train_rows]
        if learner == "v1":
            intercept_res, effects_res = fit_effects(
                design_train, fold.player_ids, y_train - offset_train, luck_cfg
            )
            resid_pred_train = predict_effects(intercept_res, effects_res, design_train)
            sigma2 = float(np.mean((y_train - offset_train - resid_pred_train) ** 2))
            eff_off = np.asarray(effects_res[: fold.n_players], dtype=np.float64)
            eff_def = np.asarray(effects_res[fold.n_players :], dtype=np.float64)
            gamma = np.zeros(0, dtype=np.float64)
            exp_off, exp_def = _design_exposures(design_train, fold.n_players)
            diag_off, diag_def = _design_diag(design_train, fold.n_players)
            n_eff = float(len(train_rows))
        elif learner == "ridge":
            weights = None
            if decay is not None:
                weights = decay_weights(fold.known[train_rows], checkpoint_ord, float(decay))
            context_train = fold.context[train_rows] if arm.use_context else None
            fit: RidgeFit = fit_context_ridge(
                design_train,
                y_train - offset_train,
                weights=weights,
                Z=context_train,
                ridge_off=OFFENSE_RIDGE,
                ridge_def=DEFENSE_RIDGE,
            )
            intercept_res = float(fit.intercept)
            gamma = np.asarray(fit.gamma, dtype=np.float64)
            eff_off = np.asarray(fit.eff_off, dtype=np.float64)
            eff_def = np.asarray(fit.eff_def, dtype=np.float64)
            sigma2 = float(fit.sigma2)
            exp_off = np.asarray(fit.exposure_off, dtype=np.float64)
            exp_def = np.asarray(fit.exposure_def, dtype=np.float64)
            diag_off = np.asarray(fit.diag_off, dtype=np.float64)
            diag_def = np.asarray(fit.diag_def, dtype=np.float64)
            n_eff = float(fit.n_eff)
        else:
            raise ValueError(f"{arm.name}: checkpoint learner {learner!r} not ridge/v1")
        _, _, c_ro, c_rd = recenter_effects(eff_off, eff_def, exp_off, exp_def)
        denom = LINEUP_SIZE * len(train_rows)
        c_po = float(np.sum(prior_off_sum[train_rows]) / denom) if len(train_rows) else 0.0
        c_pd = float(np.sum(prior_def_sum[train_rows]) / denom) if len(train_rows) else 0.0
        intercept_centered = centered_intercept(float(intercept_res), c_po + c_ro, c_pd + c_rd)
        intercept_po = float(np.mean(fold.y_raw[train_rows] - offset_train))
        fit_seconds = time.perf_counter() - fit_t0
        total_fit += fit_seconds
        checkpoint = CheckpointV2(
            week_ord=int(week_ord),
            checkpoint_ord=int(checkpoint_ord),
            train_n=int(len(train_rows)),
            train_max_known_ord=int(np.max(fold.known[train_rows])),
            intercept_residual=float(intercept_res),
            gamma=gamma,
            eff_off=eff_off,
            eff_def=eff_def,
            intercept_centered=float(intercept_centered),
            c_prior_off=float(c_po),
            c_prior_def=float(c_pd),
            c_resid_off=float(c_ro),
            c_resid_def=float(c_rd),
            sigma2=float(sigma2),
            exposure_off=exp_off,
            exposure_def=exp_def,
            diag_off=diag_off,
            diag_def=diag_def,
            fit_seconds=float(fit_seconds),
            n_eff=float(n_eff),
            intercept_prior_only=float(intercept_po),
        )
        checkpoints.append(checkpoint)
        week_to_checkpoint[int(week_ord)] = checkpoint
        if collect_predictions:
            design_eval = fold.design[week_rows].tocsr()
            effects_concat = np.concatenate([eff_off, eff_def])
            pred = (
                prior_offset[week_rows]
                + float(intercept_res)
                + np.asarray(design_eval[:, 1:] @ effects_concat, dtype=np.float64).ravel()
            )
            if arm.use_context and learner == "ridge":
                pred = pred + fold.context[week_rows] @ gamma
            elif arm.use_context and learner == "v1":
                raise ValueError("v1 learner cannot use context")
            pred_combined[week_rows] = pred
            pred_prior[week_rows] = intercept_po + prior_offset[week_rows]
    return checkpoints, pred_combined, pred_prior, total_fit


def _emit_ratings_ridge(
    fold: FoldDataV2,
    prior: PriorPredictor,
    arm: ArmConfig,
    checkpoints: list[CheckpointV2],
    prior_by_day: Mapping[int, tuple[FloatArr, FloatArr]],
) -> tuple[list[ImpactRating], dict[tuple[int, int], dict[str, Any]]]:
    assert fold.bundles is not None
    base = fold.panel.base
    week_to_checkpoint = {c.week_ord: c for c in checkpoints}
    player_pos = {int(p): i for i, p in enumerate(fold.player_ids)}
    var_cache: dict[int, tuple[FloatArr, FloatArr]] = {}
    ratings: list[ImpactRating] = []
    extras: dict[tuple[int, int], dict[str, Any]] = {}
    eval_days = sorted({int(d) for d in fold.known[fold.eval_rows_local].tolist()})
    for day_ord in eval_days:
        bundle = fold.bundles[day_ord]
        checkpoint = week_to_checkpoint[monday_week_ord(int(day_ord))]
        rows = _materialize_rows(bundle, int(day_ord))
        _off, _def, off_mse, def_mse = prior.predict(rows)
        var_feat_off, var_feat_def = prior.feature_variance(rows, date.fromordinal(day_ord))
        prior_off_all, prior_def_all = prior_by_day[day_ord]
        if checkpoint.week_ord not in var_cache:
            var_cache[checkpoint.week_ord] = (
                residual_posterior_variance(checkpoint.diag_off, OFFENSE_RIDGE, checkpoint.sigma2),
                residual_posterior_variance(checkpoint.diag_def, DEFENSE_RIDGE, checkpoint.sigma2),
            )
        var_ro, var_rd = var_cache[checkpoint.week_ord]
        for i, pid in enumerate(bundle.needed_ids.tolist()):
            pid = int(pid)
            pos = player_pos.get(pid)
            if pos is not None:
                ro_raw = float(checkpoint.eff_off[pos])
                rd_raw = float(checkpoint.eff_def[pos])
                v_off = float(var_ro[pos])
                v_def = float(var_rd[pos])
                exp_ro = float(checkpoint.exposure_off[pos])
                exp_rd = float(checkpoint.exposure_def[pos])
            else:
                ro_raw = rd_raw = 0.0
                v_off = checkpoint.sigma2 / OFFENSE_RIDGE
                v_def = checkpoint.sigma2 / DEFENSE_RIDGE
                exp_ro = exp_rd = 0.0
            rating = _make_rating(
                pid=pid,
                day_ord=int(day_ord),
                eval_season=fold.eval_season,
                bundle_row_index=i,
                bundle=bundle,
                prior_off_c=float(prior_off_all[i]) - checkpoint.c_prior_off,
                prior_def_c=float(prior_def_all[i]) - checkpoint.c_prior_def,
                resid_off_c=ro_raw - checkpoint.c_resid_off,
                resid_def_c=rd_raw - checkpoint.c_resid_def,
                var_resid_off=v_off,
                var_resid_def=v_def,
                var_prior_off=float(off_mse[i] + var_feat_off[i]),
                var_prior_def=float(def_mse[i] + var_feat_def[i]),
                intercept_centered=float(checkpoint.intercept_centered),
                exp_resid_off=exp_ro,
                exp_resid_def=exp_rd,
                train_max_known_ord=checkpoint.train_max_known_ord,
                fallback_channels=arm.fallback_channels,
            )
            rating = _with_exposures(rating, base, pid, int(day_ord))
            ratings.append(rating)
            extras[(int(day_ord), pid)] = _rating_extras(bundle, i, checkpoint)
    return ratings, extras


def _with_exposures(rating: ImpactRating, base: Any, pid: int, day_ord: int) -> ImpactRating:
    from dataclasses import replace

    rating = replace(
        rating,
        exposure_off_before_origin=float(
            base.exposure_before(int(pid), int(day_ord), offense=True)
        ),
    )
    return replace(
        rating,
        exposure_def_before_origin=float(
            base.exposure_before(int(pid), int(day_ord), offense=False)
        ),
    )


def _rating_extras(bundle: DayArrays, idx: int, checkpoint: CheckpointV2 | None) -> dict[str, Any]:
    values = bundle.values[idx]
    extras: dict[str, Any] = {
        "prior_appearances": int(bundle.prior_app[idx]),
        "is_rookie_model": bool(int(bundle.prior_app[idx]) == 0),
        "age_gate": float(values[V2_INDEX["age_gate"]])
        if N_V2_COLUMNS > V2_INDEX["age_gate"]
        else None,
        "tracking_present": float(values[V2_INDEX["tracking_present"]])
        if "tracking_present" in V2_INDEX
        else None,
        "checkpoint_week_ord": int(checkpoint.week_ord) if checkpoint is not None else None,
        "gamma": [float(g) for g in np.asarray(checkpoint.gamma).tolist()]
        if checkpoint is not None
        else [],
        "kalman_var_off": None,
        "kalman_var_def": None,
    }
    return extras


def _kalman_levels(
    fold: FoldDataV2, checkpoints: Sequence[CheckpointV2]
) -> tuple[FloatArr, FloatArr, IntArr]:
    """Per-row level (a + Z.gamma) from the latest checkpoint <= known day."""
    if not checkpoints:
        raise ValueError("kalman level requires at least one ridge checkpoint")
    ckpt_ords = np.asarray([c.checkpoint_ord for c in checkpoints], dtype=np.int64)
    pick = np.searchsorted(ckpt_ords, fold.known, side="right") - 1
    pick = np.clip(pick, 0, len(checkpoints) - 1)
    intercepts = np.asarray([c.intercept_residual for c in checkpoints], dtype=np.float64)
    if len(checkpoints[0].gamma):
        gammas = np.vstack([np.asarray(c.gamma, dtype=np.float64) for c in checkpoints])
    else:
        gammas = np.zeros((len(checkpoints), 0))
    level = intercepts[pick].copy()
    if gammas.shape[1]:
        level = level + np.einsum("ij,ij->i", fold.context, gammas[pick])
    return level, intercepts[pick].copy(), pick


def _kalman_evaluate(
    fold: FoldDataV2,
    prior: PriorPredictor,
    arm: ArmConfig,
    prior_offset: FloatArr,
    prior_off_sum: FloatArr,
    prior_def_sum: FloatArr,
    prior_by_day: Mapping[int, tuple[FloatArr, FloatArr]],
    *,
    emit_ratings: bool,
    started: float,
) -> ArmFoldResult:
    if arm.kalman_q_mult is None or arm.kalman_q_season_mult is None:
        raise ValueError("kalman arm requires q mults")
    level_checkpoints, _pc, _pp, level_fit_seconds = _ridge_checkpoints(
        fold,
        arm,
        prior_offset,
        prior_off_sum,
        prior_def_sum,
        learner_override="ridge",
        decay_override=None,
        collect_predictions=False,
    )
    pred_prior = np.full(len(fold.y_raw), np.nan, dtype=np.float64)
    week_to_checkpoint = {c.week_ord: c for c in level_checkpoints}
    for week_ord, checkpoint in week_to_checkpoint.items():
        week_rows = np.flatnonzero(fold.eval_mask & (fold.week == week_ord))
        pred_prior[week_rows] = checkpoint.intercept_prior_only + prior_offset[week_rows]
    # Strictly-earlier params (r1 B2): the FIRST checkpoint's sigma2 is fit
    # on rows known < first checkpoint_ord <= every eval snapshot day, so
    # R/s0/q at every origin use only earlier information. (The last
    # checkpoint's sigma2 would leak eval-season residuals into early
    # origins' uncertainties; point predictions are scale-invariant in
    # exact arithmetic but exported uncertainties are not.)
    sigma2_k = float(level_checkpoints[0].sigma2)
    params = KalmanParams.from_ridge(
        sigma2_k,
        OFFENSE_RIDGE,
        DEFENSE_RIDGE,
        q_mult=float(arm.kalman_q_mult),
        q_season_mult=float(arm.kalman_q_season_mult),
    )
    order = np.argsort(fold.known, kind="stable")
    if np.any(np.diff(fold.season_arr[order]) < 0):
        raise ValueError("kalman rows are not season-monotone after date sort")
    level_all, _level_intercepts, _pick = _kalman_levels(fold, level_checkpoints)
    y_target_all = fold.y_luck if arm.residual_target == "luck" else fold.y_raw
    eval_days = sorted({int(d) for d in fold.known[fold.eval_rows_local].tolist()})
    kalman_t0 = time.perf_counter()
    result = KalmanDiag(params).fit(
        fold.design[order].tocsr(),
        y_target_all[order],
        fold.known[order],
        fold.season_arr[order],
        prior_offset=prior_offset[order],
        level=level_all[order],
        snapshots_at=eval_days,
    )
    kalman_seconds = time.perf_counter() - kalman_t0
    pred_combined = np.full(len(fold.y_raw), np.nan, dtype=np.float64)
    for day_ord in eval_days:
        delta, _var = result.snapshot(int(day_ord))
        day_rows = np.flatnonzero(fold.eval_mask & (fold.known == int(day_ord)))
        delta_concat = np.concatenate([delta[0], delta[1]])
        pred_combined[day_rows] = (
            prior_offset[day_rows]
            + level_all[day_rows]
            + np.asarray(fold.design[day_rows][:, 1:] @ delta_concat, dtype=np.float64).ravel()
        )
    ratings: list[ImpactRating] = []
    extras: dict[tuple[int, int], dict[str, Any]] = {}
    if emit_ratings:
        ratings, extras = _emit_ratings_kalman(
            fold, prior, arm, level_checkpoints, result, prior_off_sum, prior_def_sum, prior_by_day
        )
    timing = {
        "level_checkpoint_fit_seconds": float(level_fit_seconds),
        "kalman_fit_seconds": float(kalman_seconds),
        "total_seconds": _now_seconds(started),
    }
    return _assemble_result(
        fold, arm, pred_combined, pred_prior, level_checkpoints, ratings, extras, timing, prior
    )


def _emit_ratings_kalman(
    fold: FoldDataV2,
    prior: PriorPredictor,
    arm: ArmConfig,
    level_checkpoints: Sequence[CheckpointV2],
    kalman_result: Any,
    prior_off_sum: FloatArr,
    prior_def_sum: FloatArr,
    prior_by_day: Mapping[int, tuple[FloatArr, FloatArr]],
) -> tuple[list[ImpactRating], dict[tuple[int, int], dict[str, Any]]]:
    assert fold.bundles is not None
    base = fold.panel.base
    player_pos = {int(p): i for i, p in enumerate(fold.player_ids)}
    week_to_checkpoint = {c.week_ord: c for c in level_checkpoints}
    cum_off = np.zeros(fold.n_players, dtype=np.float64)
    cum_def = np.zeros(fold.n_players, dtype=np.float64)
    cum_prior_off = 0.0
    cum_prior_def = 0.0
    cum_n = 0
    before: dict[int, tuple[FloatArr, FloatArr, float, float, int]] = {}
    eval_day_set = {int(d) for d in fold.known[fold.eval_rows_local].tolist()}
    for day_ord, _segs in fold.seg_by_day:
        if int(day_ord) in eval_day_set:
            before[int(day_ord)] = (
                cum_off.copy(),
                cum_def.copy(),
                float(cum_prior_off),
                float(cum_prior_def),
                int(cum_n),
            )
        day_rows = np.flatnonzero(fold.known == int(day_ord))
        col_sums = np.asarray(fold.design[day_rows].sum(axis=0)).ravel()
        cum_off += np.maximum(col_sums[1 : 1 + fold.n_players], 0.0)
        cum_def += np.maximum(-col_sums[1 + fold.n_players :], 0.0)
        cum_prior_off += float(np.sum(prior_off_sum[day_rows]))
        cum_prior_def += float(np.sum(prior_def_sum[day_rows]))
        cum_n += int(len(day_rows))
    ratings: list[ImpactRating] = []
    extras: dict[tuple[int, int], dict[str, Any]] = {}
    for day_ord in sorted(eval_day_set):
        bundle = fold.bundles[day_ord]
        checkpoint = week_to_checkpoint[monday_week_ord(int(day_ord))]
        delta, var = kalman_result.snapshot(int(day_ord))
        exp_off_before, exp_def_before, po_sum, pd_sum, n_before = before[int(day_ord)]
        c_po = po_sum / (LINEUP_SIZE * n_before) if n_before else 0.0
        c_pd = pd_sum / (LINEUP_SIZE * n_before) if n_before else 0.0
        _, _, c_ro, c_rd = recenter_effects(
            np.asarray(delta[0], dtype=np.float64),
            np.asarray(delta[1], dtype=np.float64),
            exp_off_before,
            exp_def_before,
        )
        intercept_centered = centered_intercept(
            float(checkpoint.intercept_residual), c_po + c_ro, c_pd + c_rd
        )
        rows = _materialize_rows(bundle, int(day_ord))
        _off, _def, off_mse, def_mse = prior.predict(rows)
        var_feat_off, var_feat_def = prior.feature_variance(rows, date.fromordinal(day_ord))
        prior_off_all, prior_def_all = prior_by_day[day_ord]
        for i, pid_raw in enumerate(bundle.needed_ids.tolist()):
            pid = int(pid_raw)
            pos = player_pos.get(pid)
            if pos is not None:
                ro_c = float(delta[0][pos]) - c_ro
                rd_c = float(delta[1][pos]) - c_rd
                v_off = float(var[0][pos])
                v_def = float(var[1][pos])
                exp_ro = float(exp_off_before[pos])
                exp_rd = float(exp_def_before[pos])
            else:
                ro_c = 0.0 - c_ro
                rd_c = 0.0 - c_rd
                v_off = float(kalman_result.params.s0_off)
                v_def = float(kalman_result.params.s0_def)
                exp_ro = exp_rd = 0.0
            rating = _make_rating(
                pid=pid,
                day_ord=int(day_ord),
                eval_season=fold.eval_season,
                bundle_row_index=i,
                bundle=bundle,
                prior_off_c=float(prior_off_all[i]) - c_po,
                prior_def_c=float(prior_def_all[i]) - c_pd,
                resid_off_c=ro_c,
                resid_def_c=rd_c,
                var_resid_off=v_off,
                var_resid_def=v_def,
                var_prior_off=float(off_mse[i] + var_feat_off[i]),
                var_prior_def=float(def_mse[i] + var_feat_def[i]),
                intercept_centered=float(intercept_centered),
                exp_resid_off=exp_ro,
                exp_resid_def=exp_rd,
                train_max_known_ord=checkpoint.train_max_known_ord,
                fallback_channels=arm.fallback_channels,
            )
            rating = _with_exposures(rating, base, pid, int(day_ord))
            ratings.append(rating)
            extra = _rating_extras(bundle, i, checkpoint)
            extra["kalman_var_off"] = (
                float(var[0][pos]) if pos is not None else float(kalman_result.params.s0_off)
            )
            extra["kalman_var_def"] = (
                float(var[1][pos]) if pos is not None else float(kalman_result.params.s0_def)
            )
            extras[(int(day_ord), pid)] = extra
    return ratings, extras


def _assemble_result(
    fold: FoldDataV2,
    arm: ArmConfig,
    pred_combined_all: FloatArr,
    pred_prior_all: FloatArr,
    checkpoints: list[CheckpointV2],
    ratings: list[ImpactRating],
    extras: dict[tuple[int, int], dict[str, Any]],
    timing: dict[str, Any],
    prior: PriorPredictor,
) -> ArmFoldResult:
    assert fold.cold_poss is not None and fold.traded_poss is not None
    eval_rows = fold.eval_rows_local
    y_eval = fold.y_raw[eval_rows]
    pred = pred_combined_all[eval_rows]
    pred_prior = pred_prior_all[eval_rows]
    if not np.all(np.isfinite(pred)):
        raise ValueError(f"{arm.name}: combined predictions incomplete on eval rows")
    if not np.all(np.isfinite(pred_prior)):
        raise ValueError(f"{arm.name}: prior-only predictions incomplete on eval rows")
    cold_eval = fold.cold_poss[eval_rows]
    traded_eval = fold.traded_poss[eval_rows]
    metrics = {
        "combined": arm_metrics(y_eval, pred),
        "prior_only": arm_metrics(y_eval, pred_prior),
    }
    slices = {
        "cold_possessions": _slice_metrics(y_eval, pred, cold_eval),
        "traded_possessions": _slice_metrics(y_eval, pred, traded_eval),
        "rookie_possessions": _slice_metrics(y_eval, pred, cold_eval),
    }
    prior_diag: dict[str, Any]
    if isinstance(prior, PriorV2Fit):
        prior_diag = {
            "mode": prior.mode,
            "use_rookie": bool(prior.use_rookie),
            "n_veteran_off": int(prior.n_veteran_off),
            "n_veteran_def": int(prior.n_veteran_def),
            "n_rookie_off": int(prior.n_rookie_off),
            "n_rookie_def": int(prior.n_rookie_def),
            "diagnostics": prior.diagnostics,
        }
    else:
        prior_diag = {"mode": "v1", "diagnostics": prior.fit.diagnostics}
    return ArmFoldResult(
        arm=arm.name,
        eval_season=int(fold.eval_season),
        y_eval=y_eval,
        pred_combined=pred,
        pred_prior_only=pred_prior,
        week_codes=fold.week[eval_rows],
        game_codes=fold.game[eval_rows],
        cold_eval=cold_eval,
        traded_eval=traded_eval,
        metrics=metrics,
        slices=slices,
        checkpoints=checkpoints,
        ratings=ratings,
        extras=extras,
        timing=timing,
        prior_diagnostics=prior_diag,
    )


def evaluate_fold_v2(
    fold: FoldDataV2,
    source: FeatureSource,
    prior: PriorPredictor,
    arm: ArmConfig,
    *,
    emit_ratings: bool = False,
) -> ArmFoldResult:
    """Walk one fold for one arm (spec section 5.4 generalisation of v1)."""
    started = time.perf_counter()
    build_t0 = time.perf_counter()
    build_bundles(fold, source)
    bundle_seconds = time.perf_counter() - build_t0
    assert fold.bundles is not None
    prior_off_sum, prior_def_sum, prior_by_day = _prior_offsets(
        fold, prior, emit_ratings=emit_ratings
    )
    prior_offset = prior_off_sum - prior_def_sum
    if arm.learner == "kalman":
        result = _kalman_evaluate(
            fold,
            prior,
            arm,
            prior_offset,
            prior_off_sum,
            prior_def_sum,
            prior_by_day,
            emit_ratings=emit_ratings,
            started=started,
        )
        result.timing["bundle_seconds"] = float(bundle_seconds)
        result.timing["total_seconds"] = _now_seconds(started)
        return result
    checkpoints, pred_combined, pred_prior, fit_seconds = _ridge_checkpoints(
        fold, arm, prior_offset, prior_off_sum, prior_def_sum
    )
    ratings: list[ImpactRating] = []
    extras: dict[tuple[int, int], dict[str, Any]] = {}
    if emit_ratings:
        ratings, extras = _emit_ratings_ridge(fold, prior, arm, checkpoints, prior_by_day)
    timing = {
        "bundle_seconds": float(bundle_seconds),
        "checkpoint_fit_seconds": float(fit_seconds),
        "total_seconds": _now_seconds(started),
    }
    return _assemble_result(
        fold, arm, pred_combined, pred_prior, checkpoints, ratings, extras, timing, prior
    )


# --- statistics, retention, frozen config ---------------------------------------


def _pooled_mse(parts: Sequence[tuple[FloatArr, FloatArr]]) -> float:
    """MSE over concatenated (y, pred) parts (n-weighted pooling)."""
    total_sse = 0.0
    total_n = 0
    for y, pred in parts:
        total_sse += float(np.sum((pred - y) ** 2))
        total_n += int(len(y))
    return total_sse / total_n


def contrast_family(
    candidate: Mapping[int, tuple[FloatArr, FloatArr, IntArr]],
    control: Mapping[int, tuple[FloatArr, FloatArr, IntArr]],
    *,
    draws: int = BOOTSTRAP_DRAWS,
    seed: int = BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """Paired Monday-week ΔMSE per fold + pooled, Holm over {folds, pooled}.

    ``candidate``/``control`` map eval season -> (y, pred, week_codes).
    """
    from bil.models.m12_impact_ftaware import holm_adjust, week_delta_mse_bootstrap

    out: dict[str, Any] = {}
    pvalues: dict[str, float] = {}
    pooled_cand: list[FloatArr] = []
    pooled_ctrl: list[FloatArr] = []
    pooled_y: list[FloatArr] = []
    pooled_week: list[IntArr] = []
    for fold_y in sorted(candidate):
        y, cand, week = candidate[fold_y]
        y2, ctrl, _week2 = control[fold_y]
        if not np.array_equal(y, y2):
            raise ValueError("contrast arms have misaligned y")
        block = week_delta_mse_bootstrap(y, cand, ctrl, week, draws=int(draws), seed=int(seed))
        out[str(fold_y)] = block
        if block.get("p_two_sided") is not None:
            pvalues[str(fold_y)] = float(block["p_two_sided"])
        pooled_cand.append(cand)
        pooled_ctrl.append(ctrl)
        pooled_y.append(y)
        pooled_week.append(week)
    if pooled_y:
        y_all = np.concatenate(pooled_y)
        cand_all = np.concatenate(pooled_cand)
        ctrl_all = np.concatenate(pooled_ctrl)
        week_all = np.concatenate(pooled_week)
        block = week_delta_mse_bootstrap(
            y_all, cand_all, ctrl_all, week_all, draws=int(draws), seed=int(seed)
        )
        out["pooled"] = block
        if block.get("p_two_sided") is not None:
            pvalues["pooled"] = float(block["p_two_sided"])
        out["pooled_candidate_mse"] = float(np.mean((cand_all - y_all) ** 2))
        out["pooled_control_mse"] = float(np.mean((ctrl_all - y_all) ** 2))
    out["holm_adjusted_p"] = holm_adjust(pvalues) if pvalues else {}
    return out


def build_final_config(
    pooled_mses: Mapping[str, float],
    *,
    decay_pick: float | None,
    kalman_base: str | None,
    kalman_pick: tuple[float, float] | None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Frozen retention rule (spec section 5): truncate at the first failure.

    ``pooled_mses`` keys: A1, A2, A3_best, A4, A4k_best (pooled dev MSE).
    A component is retained only if every earlier rung was retained and
    its own pooled ΔMSE vs the previous rung is < 0.
    """
    decisions: list[dict[str, Any]] = []

    def delta(rung: str, prev: str) -> float:
        return float(pooled_mses[rung] - pooled_mses[prev])

    config: dict[str, Any] = {
        "version": VERSION,
        "prior_column_mode": "rate17",
        "prior_use_rookie": False,
        "prior_age_columns": True,
        "era_half_life_seasons": ERA_HALF_LIFE_SEASONS,
        "prior_seasons_rule": "2003..Y-3",
        "residual_start_rule": "Y-2",
        "target_variant": "raw_nocontext",
        "residual_target": "raw",
        "residual_learner": "v1",
        "use_context_residual": False,
        "decay_half_life_days": None,
        "kalman": None,
        "ridge_off": OFFENSE_RIDGE,
        "ridge_def": DEFENSE_RIDGE,
        "prior_min_possessions": SPM_MIN_POSSESSIONS,
        "prior_weight_scale": PRIOR_WEIGHT_SCALE,
        "pooled_dev_mse": {str(k): float(v) for k, v in pooled_mses.items()},
        "decay_pick_days": decay_pick,
    }
    reached = "A1"
    # Rung A2: +v2 columns and rookie model.
    if pooled_mses["A2"] < pooled_mses["A1"]:
        decisions.append(
            {
                "component": "v2_priors_rookie",
                "rung": "A2",
                "delta_pooled_mse": delta("A2", "A1"),
                "retained": True,
            }
        )
        config["prior_column_mode"] = "full"
        config["prior_use_rookie"] = True
        reached = "A2"
    else:
        decisions.append(
            {
                "component": "v2_priors_rookie",
                "rung": "A2",
                "delta_pooled_mse": delta("A2", "A1"),
                "retained": False,
            }
        )
    # Rung A3: +context (targets + residual) and decay pick.
    if reached == "A2" and pooled_mses["A3_best"] < pooled_mses["A2"]:
        decisions.append(
            {
                "component": "context_decay",
                "rung": "A3_best",
                "delta_pooled_mse": delta("A3_best", "A2"),
                "retained": True,
            }
        )
        config["target_variant"] = "raw_context"
        config["residual_learner"] = "ridge"
        config["use_context_residual"] = True
        config["decay_half_life_days"] = decay_pick
        reached = "A3_best"
    else:
        decisions.append(
            {
                "component": "context_decay",
                "rung": "A3_best",
                "delta_pooled_mse": delta("A3_best", "A2"),
                "retained": False,
                "reason": "not reached" if reached == "A1" else "no pooled improvement",
            }
        )
    # Rung A4: +luck training targets.
    if reached == "A3_best" and pooled_mses["A4"] < pooled_mses["A3_best"]:
        decisions.append(
            {
                "component": "luck_targets",
                "rung": "A4",
                "delta_pooled_mse": delta("A4", "A3_best"),
                "retained": True,
            }
        )
        config["target_variant"] = "luck_context"
        config["residual_target"] = "luck"
        reached = "A4"
    else:
        decisions.append(
            {
                "component": "luck_targets",
                "rung": "A4",
                "delta_pooled_mse": delta("A4", "A3_best"),
                "retained": False,
                "reason": "not reached" if reached in ("A1", "A2") else "no pooled improvement",
            }
        )
    # Kalman replaces the ridge only if it wins pooled dev on the same base.
    kalman_retained = False
    if (
        kalman_pick is not None
        and kalman_base is not None
        and reached == kalman_base
        and pooled_mses["A4k_best"] < pooled_mses[reached]
    ):
        kalman_retained = True
        config["residual_learner"] = "kalman"
        config["kalman"] = {"q_mult": float(kalman_pick[0]), "q_season_mult": float(kalman_pick[1])}
    decisions.append(
        {
            "component": "kalman_residual",
            "rung": "A4k_best",
            "base": kalman_base,
            "delta_pooled_mse": float(pooled_mses["A4k_best"] - pooled_mses[reached])
            if kalman_base == reached
            else None,
            "retained": bool(kalman_retained),
        }
    )
    config["final_rung_reached"] = reached
    config["retention_decisions"] = decisions
    return config, decisions


def verify_config_gate(config_path: Path, dev_evidence_path: Path) -> tuple[dict[str, Any], str]:
    """Fail closed unless the config sha matches the dev-evidence record."""
    config_path = Path(config_path)
    dev_evidence_path = Path(dev_evidence_path)
    config_sha = _sha256_file(config_path)
    evidence = json.loads(dev_evidence_path.read_text(encoding="utf-8"))
    recorded = str(evidence.get("frozen_config", {}).get("sha256", ""))
    if recorded != config_sha:
        raise ValueError(
            f"config sha256 {config_sha} does not match dev evidence record {recorded!r}; "
            "refusing to run stress/history folds"
        )
    config = json.loads(config_path.read_text(encoding="utf-8"))
    return config, config_sha


def arm_config_from_final(config: Mapping[str, Any], name: str) -> ArmConfig:
    kalman = config.get("kalman") or {}
    return ArmConfig(
        name=name,
        learner=str(config["residual_learner"]),
        use_context=bool(config["use_context_residual"]),
        decay_half_life=config.get("decay_half_life_days"),
        residual_target=str(config["residual_target"]),
        kalman_q_mult=float(kalman["q_mult"]) if kalman else None,
        kalman_q_season_mult=float(kalman["q_season_mult"]) if kalman else None,
    )


def prior_fit_from_final(
    examples: Sequence[ExampleV2], eval_season: int, config: Mapping[str, Any]
) -> PriorV2Fit:
    mode = str(config["prior_column_mode"])
    if mode == "full" and not bool(config.get("prior_age_columns", True)):
        mode = "full_noage"
    return fit_priors_v2(
        examples,
        int(eval_season),
        mode=mode,
        use_rookie=bool(config["prior_use_rookie"]),
        era_half_life=(
            None
            if config.get("era_half_life_seasons") is None
            else float(config["era_half_life_seasons"])
        ),
    )


# --- A0: exact #641 dev v1 replica ----------------------------------------------


def run_a0_dev(
    data_root: Path,
    v1_split_root: Path,
    ft_split_root: Path,
    output_dir: Path,
) -> dict[str, Any]:
    """Reproduce the #641 dev v1 arm with its own machinery (STOP gate).

    Construction (exactly as #641 ``run_evidence`` primary dev arms):
    dual panel seasons 2018-2025, ``PastOnlySkillProvider`` with the
    default ``SkillsConfig`` (fit seasons 2019/2020, history 2018), one
    monotonic walk, 2019-only prior fit with all channels
    (``past_only_all``), residuals from 2020, v1 training weights scored
    under v1 weights.  The walk is restricted to origins through the
    2022 season (the dev folds); fitted quantities at those origins are
    unaffected.  Fails closed if either dev MSE differs from the
    published #641 value by more than 0.05.
    """
    from bil.models.m12_impact_ftaware import (
        FTFoldSpec,
        build_fold_data,
        examples_from_walk,
        fit_priors_ftaware,
        fit_season_targets_dual,
        load_dual_panel,
        score_arm,
        walk_all_days,
    )
    from bil.models.m12_skills import SkillsConfig, load_ages, load_player_games
    from bil.models.m12_skills_v2 import PastOnlySkillProvider

    output_dir = Path(output_dir)
    _require_outside_repo(output_dir)
    if output_dir.exists():
        raise FileExistsError(f"refusing to overwrite output directory {output_dir}")
    started = time.perf_counter()
    panel_seasons = tuple(range(2018, 2026))
    dual = load_dual_panel(data_root, v1_split_root, ft_split_root, panel_seasons)
    skills_cfg = SkillsConfig()
    rows, load_info = load_player_games(
        data_root, tuple(range(skills_cfg.history_start_season, 2026))
    )
    ages, age_info = load_ages(data_root)
    panel_v1 = dual.panel("v1")
    opening_ord_by_season: dict[int, int] = {}
    for s in panel_seasons:
        mask = panel_v1.regular & (panel_v1.season == s)
        if bool(np.any(mask)):
            opening_ord_by_season[s] = int(np.min(panel_v1.known_ord[mask]))
    target_2019 = fit_season_targets_dual(dual, 2019, "v1", masked=False)
    if target_2019 is None:
        raise ValueError("2019 v1 season target missing")
    opening_needed: dict[int, IntArr] = {
        opening_ord_by_season[2019]: np.asarray(
            [
                int(pid)
                for pos, pid in enumerate(dual.player_ids)
                if target_2019.exposure_off[pos] > 0 or target_2019.exposure_def[pos] > 0
            ],
            dtype=np.int64,
        )
    }
    provider = PastOnlySkillProvider(rows, ages=ages, config=skills_cfg)
    last_day = int(np.max(dual.known_ord[dual.regular & (dual.season <= 2022)]))
    walk_t0 = time.perf_counter()
    walk = walk_all_days(
        provider,
        dual,
        first_day_ord=opening_ord_by_season[2019],
        last_day_ord=last_day,
        eval_seasons=DEV_FOLDS,
        opening_needed=opening_needed,
    )
    walk_seconds = time.perf_counter() - walk_t0
    examples_by_w = examples_from_walk(
        walk,
        opening_ord_by_season,
        {"v1": {2019: target_2019}, "ftaware": {2019: target_2019}},
        (2019,),
    )
    results: dict[str, Any] = {}
    arrays: dict[str, Any] = {}
    fold_blocks: dict[str, Any] = {}
    gate_passed = True
    for eval_season in DEV_FOLDS:
        fit = fit_priors_ftaware(
            examples_by_w["v1"],
            origin=date(int(eval_season), 10, 1),
            channel_mode="past_only_all",
        )
        fd = build_fold_data(dual, walk, residual_start_season=2020, eval_season=int(eval_season))
        spec = FTFoldSpec(
            int(eval_season),
            (2019,),
            2020,
            f"a0_dev_{eval_season}",
            train_weight="v1",
            primary=True,
        )
        arm_result = score_arm(dual, walk, fd, fit, spec, emit_ratings=False, emit_baselines=False)
        mse = float(np.mean((arm_result.pred_combined_score - arm_result.eval_y) ** 2))
        published = A0_PUBLISHED_MSE[int(eval_season)]
        diff = mse - published
        passed = abs(diff) <= A0_GATE_TOLERANCE
        gate_passed = gate_passed and passed
        rows_global = arm_result.eval_rows_global
        arrays[f"{eval_season}_known"] = np.asarray(dual.known_ord[rows_global], dtype=np.int64)
        arrays[f"{eval_season}_game"] = np.asarray(dual.game_code[rows_global], dtype=np.int64)
        arrays[f"{eval_season}_seq"] = np.asarray(dual.possession_seq[rows_global], dtype=np.int64)
        arrays[f"{eval_season}_y"] = np.asarray(arm_result.eval_y, dtype=np.float64)
        arrays[f"{eval_season}_pred"] = np.asarray(arm_result.pred_combined_score, dtype=np.float64)
        arrays[f"{eval_season}_week"] = np.asarray(arm_result.eval_week, dtype=np.int64)
        fold_blocks[str(eval_season)] = {
            "n": int(len(arm_result.eval_y)),
            "mse": mse,
            "published_mse": published,
            "diff": float(diff),
            "gate_passed": bool(passed),
            "n_examples": int(len(examples_by_w["v1"])),
            "n_off": int(fit.n_off),
            "n_def": int(fit.n_def),
            "fit_seconds_total": float(arm_result.fit_seconds_total),
        }
        results[str(eval_season)] = fold_blocks[str(eval_season)]
    output_dir.mkdir(parents=True, exist_ok=True)
    preds_path = output_dir / "a0-preds.npz"
    np.savez_compressed(preds_path, **arrays)
    evidence: dict[str, Any] = {
        "version": VERSION,
        "construction": (
            "#641 ftaware machinery verbatim: dual panel 2018-2025, PastOnlySkillProvider "
            "SkillsConfig() defaults, walk 2019 opening..2022 season end, prior (2019,) "
            "all-channels, residual from 2020, train/score weights v1"
        ),
        "folds": fold_blocks,
        "gate_passed": bool(gate_passed),
        "gate_tolerance": A0_GATE_TOLERANCE,
        "walk_seconds": float(walk_seconds),
        "runtime_seconds": _now_seconds(started),
        "peak_rss_bytes": _peak_rss_bytes(),
        "preds_path": str(preds_path),
        "preds_sha256": _sha256_file(preds_path),
        "inputs": {
            "player_games": load_info,
            "ages": age_info,
            "dual_audit": dual.dual_audit,
        },
    }
    _exclusive_json(output_dir / "a0-evidence.json", evidence)
    evidence["evidence_sha256"] = _sha256_file(output_dir / "a0-evidence.json")
    if not gate_passed:
        raise RuntimeError(
            f"A0 reproduction gate FAILED (STOP): {fold_blocks}; "
            "do not run the dev ladder until the gap is explained"
        )
    print(json.dumps({"gate_passed": True, "folds": results}, indent=2, sort_keys=True))
    return evidence


def _load_a0_npz(path: Path) -> dict[int, dict[str, Any]]:
    with np.load(path, allow_pickle=False) as data:
        out: dict[int, dict[str, Any]] = {}
        for year in DEV_FOLDS:
            out[int(year)] = {
                "known": np.asarray(data[f"{year}_known"], dtype=np.int64),
                "game": np.asarray(data[f"{year}_game"], dtype=np.int64),
                "seq": np.asarray(data[f"{year}_seq"], dtype=np.int64),
                "y": np.asarray(data[f"{year}_y"], dtype=np.float64),
                "pred": np.asarray(data[f"{year}_pred"], dtype=np.float64),
                "week": np.asarray(data[f"{year}_week"], dtype=np.int64),
            }
    return out


def _align_a0(fold: FoldDataV2, a0_fold: Mapping[str, Any]) -> FloatArr:
    """Align A0 predictions to this fold's eval rows by possession key."""
    fold_keys = fold.eval_keys()
    a0_keys = {
        (int(k), int(g), int(s)): float(p)
        for k, g, s, p in zip(
            a0_fold["known"].tolist(),
            a0_fold["game"].tolist(),
            a0_fold["seq"].tolist(),
            a0_fold["pred"].tolist(),
            strict=True,
        )
    }
    if len(a0_keys) != len(a0_fold["pred"]):
        raise ValueError("A0 possession keys are not unique")
    aligned = np.empty(len(fold_keys), dtype=np.float64)
    y_a0 = {
        (int(k), int(g), int(s)): float(y)
        for k, g, s, y in zip(
            a0_fold["known"].tolist(),
            a0_fold["game"].tolist(),
            a0_fold["seq"].tolist(),
            a0_fold["y"].tolist(),
            strict=True,
        )
    }
    for i, key in enumerate(fold_keys):
        pred = a0_keys.get(key)
        if pred is None:
            raise ValueError(f"A0 predictions do not cover eval key {key}")
        if abs(float(y_a0[key]) - float(fold.y_raw[fold.eval_rows_local[i]])) > 1e-9:
            raise ValueError(f"A0/v2 y mismatch at eval key {key}")
        aligned[i] = pred
    return aligned


# --- dev ladder -----------------------------------------------------------------


def run_dev_ladder(
    panel_cache_dir: Path,
    store_dir: Path,
    targets_dir: Path,
    a0_npz: Path | None,
    output_dir: Path,
    *,
    folds: Sequence[int] = DEV_FOLDS,
    allow_missing_a0: bool = False,
    bootstrap_draws: int = BOOTSTRAP_DRAWS,
) -> dict[str, Any]:
    """Run the full dev ablation ladder and freeze the final config."""
    output_dir = Path(output_dir)
    _require_outside_repo(output_dir)
    if output_dir.exists():
        raise FileExistsError(f"refusing to overwrite output directory {output_dir}")
    if a0_npz is None and not allow_missing_a0:
        raise ValueError(
            "dev ladder requires the A0 replica predictions (--a0-npz); run `a0` first (STOP gate)"
        )
    started = time.perf_counter()
    store = FeatureStore(store_dir)
    targets = SeasonTargetsStore(targets_dir)
    panel_manifest_sha = _verified_panel_manifest_sha(Path(panel_cache_dir))
    a0_by_fold: dict[int, dict[str, Any]] = {}
    a0_gate: dict[str, Any] = {"available": False}
    if a0_npz is not None:
        a0_by_fold = _load_a0_npz(Path(a0_npz))
        a0_gate = {"available": True, "npz_sha256": _sha256_file(Path(a0_npz)), "folds": {}}
        for year in DEV_FOLDS:
            if year not in a0_by_fold:
                continue
            block = a0_by_fold[year]
            mse = float(np.mean((block["pred"] - block["y"]) ** 2))
            published = A0_PUBLISHED_MSE[year]
            a0_gate["folds"][str(year)] = {
                "mse": mse,
                "published_mse": published,
                "diff": float(mse - published),
                "gate_passed": bool(abs(mse - published) <= A0_GATE_TOLERANCE),
            }
            if abs(mse - published) > A0_GATE_TOLERANCE:
                raise RuntimeError(
                    f"A0 reproduction gate FAILED for {year} (STOP): mse={mse} published={published}"
                )
    fold_years = [int(y) for y in folds]
    # results[label][year] = ArmFoldResult ; preds for contrasts/pooling.
    results: dict[str, dict[int, ArmFoldResult]] = {}
    fold_keys_by_year: dict[int, list[tuple[int, int, int]]] = {}
    fold_y_by_year: dict[int, FloatArr] = {}
    fold_week_by_year: dict[int, IntArr] = {}

    def record(result: ArmFoldResult, fold: FoldDataV2) -> None:
        results.setdefault(result.arm, {})[int(result.eval_season)] = result
        fold_keys_by_year[int(result.eval_season)] = fold.eval_keys()
        fold_y_by_year[int(result.eval_season)] = fold.y_raw[fold.eval_rows_local]
        fold_week_by_year[int(result.eval_season)] = fold.week[fold.eval_rows_local]

    def pooled_for(label: str) -> float:
        return _pooled_mse(
            [
                (results[label][y].y_eval, results[label][y].pred_combined)
                for y in fold_years
                if y in results.get(label, {})
            ]
        )

    # Phase 1: A1, A2, A2_noage, A3 decay grid.
    for eval_season in fold_years:
        priors = prior_seasons_for(eval_season)
        examples_raw = build_prior_examples_from_store(
            store, targets, priors, variant="raw_nocontext"
        )
        prior_a1 = fit_priors_v2(examples_raw, eval_season, mode="rate17", use_rookie=False)
        prior_a2 = fit_priors_v2(examples_raw, eval_season, mode="full", use_rookie=True)
        prior_a2_noage = fit_priors_v2(
            examples_raw, eval_season, mode="full_noage", use_rookie=True
        )
        examples_ctx = build_prior_examples_from_store(
            store, targets, priors, variant="raw_context"
        )
        prior_a3 = fit_priors_v2(examples_ctx, eval_season, mode="full", use_rookie=True)
        panel, _audits = load_panel_v2_from_cache(
            panel_cache_dir, list(range(2003, eval_season + 1))
        )
        fold = build_fold_data_v2(panel, eval_season, priors)
        phase1: list[tuple[PriorPredictor, ArmConfig]] = [
            (prior_a1, ArmConfig("A1", learner="v1", prior_seasons=priors)),
            (prior_a2, ArmConfig("A2", learner="v1", prior_seasons=priors)),
            (prior_a2_noage, ArmConfig("A2_noage", learner="v1", prior_seasons=priors)),
        ]
        for decay in DECAY_GRID:
            label = f"A3_{DECAY_LABELS[decay]}"
            phase1.append(
                (
                    prior_a3,
                    ArmConfig(
                        label,
                        learner="ridge",
                        use_context=True,
                        decay_half_life=decay,
                        prior_seasons=priors,
                    ),
                )
            )
        for prior_obj, arm_cfg in phase1:
            t0 = time.perf_counter()
            result = evaluate_fold_v2(fold, store, prior_obj, arm_cfg)
            record(result, fold)
            mse = float(result.metrics["combined"]["mse"])
            print(
                f"dev {arm_cfg.name} Y={eval_season} mse={mse:.3f} "
                f"t={time.perf_counter() - t0:.1f}s rss={(_peak_rss_bytes() or 0) / 1e9:.2f}GB",
                flush=True,
            )
        del panel, fold
        gc.collect()

    decay_pick: float | None = None
    a3_best_label: str | None = None
    if fold_years == list(DEV_FOLDS):
        decay_scores = {DECAY_LABELS[d]: pooled_for(f"A3_{DECAY_LABELS[d]}") for d in DECAY_GRID}
        a3_best_label = f"A3_{min(decay_scores, key=lambda k: decay_scores[k])}"
        decay_pick = next(d for d in DECAY_GRID if f"A3_{DECAY_LABELS[d]}" == a3_best_label)
    else:
        decay_scores = {}

    # Phase 2: A4 (luck) on the A3 decay pick.
    if a3_best_label is not None:
        for eval_season in fold_years:
            priors = prior_seasons_for(eval_season)
            examples_luck = build_prior_examples_from_store(
                store, targets, priors, variant="luck_context"
            )
            prior_a4 = fit_priors_v2(examples_luck, eval_season, mode="full", use_rookie=True)
            panel, _audits = load_panel_v2_from_cache(
                panel_cache_dir, list(range(2003, eval_season + 1))
            )
            fold = build_fold_data_v2(panel, eval_season, priors)
            arm_cfg = ArmConfig(
                "A4",
                learner="ridge",
                use_context=True,
                decay_half_life=decay_pick,
                residual_target="luck",
                prior_seasons=priors,
            )
            t0 = time.perf_counter()
            result = evaluate_fold_v2(fold, store, prior_a4, arm_cfg)
            record(result, fold)
            mse = float(result.metrics["combined"]["mse"])
            print(
                f"dev A4 Y={eval_season} mse={mse:.3f} t={time.perf_counter() - t0:.1f}s",
                flush=True,
            )
            del panel, fold
            gc.collect()

    # Phase 3: A4k Kalman grid on the better of A3_best / A4.
    kalman_base_label: str | None = None
    kalman_base_rung: str | None = None
    if a3_best_label is not None and "A4" in results:
        if pooled_for("A4") < pooled_for(a3_best_label):
            kalman_base_label = "A4"
            kalman_base_rung = "A4"
            kalman_target = "luck"
            kalman_variant = "luck_context"
        else:
            kalman_base_label = a3_best_label
            kalman_base_rung = "A3_best"
            kalman_target = "raw"
            kalman_variant = "raw_context"
        for eval_season in fold_years:
            priors = prior_seasons_for(eval_season)
            examples_base = build_prior_examples_from_store(
                store, targets, priors, variant=kalman_variant
            )
            prior_base = fit_priors_v2(examples_base, eval_season, mode="full", use_rookie=True)
            panel, _audits = load_panel_v2_from_cache(
                panel_cache_dir, list(range(2003, eval_season + 1))
            )
            fold = build_fold_data_v2(panel, eval_season, priors)
            for q_mult in KALMAN_Q_MULTS:
                for q_season_mult in KALMAN_Q_SEASON_MULTS:
                    label = f"A4k_q{q_mult}_qs{q_season_mult}"
                    arm_cfg = ArmConfig(
                        label,
                        learner="kalman",
                        use_context=True,
                        residual_target=kalman_target,
                        kalman_q_mult=float(q_mult),
                        kalman_q_season_mult=float(q_season_mult),
                        prior_seasons=priors,
                    )
                    t0 = time.perf_counter()
                    result = evaluate_fold_v2(fold, store, prior_base, arm_cfg)
                    record(result, fold)
                    mse = float(result.metrics["combined"]["mse"])
                    print(
                        f"dev {label} Y={eval_season} mse={mse:.3f} t={time.perf_counter() - t0:.1f}s",
                        flush=True,
                    )
            del panel, fold
            gc.collect()

    # A0 aligned preds (for contrasts).
    def preds_tuple(label: str, year: int) -> tuple[FloatArr, FloatArr, IntArr]:
        res = results[label][year]
        return res.y_eval, res.pred_combined, res.week_codes

    a0_aligned: dict[int, tuple[FloatArr, FloatArr, IntArr]] = {}
    if a0_by_fold:
        for year in fold_years:
            if year not in a0_by_fold:
                continue
            # Rebuild a minimal key alignment from stored fold keys.
            fold_keys = fold_keys_by_year[year]
            a0_block = a0_by_fold[year]
            a0_map = {
                (int(k), int(g), int(s)): float(p)
                for k, g, s, p in zip(
                    a0_block["known"].tolist(),
                    a0_block["game"].tolist(),
                    a0_block["seq"].tolist(),
                    a0_block["pred"].tolist(),
                    strict=True,
                )
            }
            pred = np.array([a0_map[key] for key in fold_keys], dtype=np.float64)
            a0_aligned[year] = (fold_y_by_year[year], pred, fold_week_by_year[year])

    pooled_mses: dict[str, float] = {}
    for label in sorted(results):
        pooled_mses[label] = pooled_for(label)
    rung_pooled: dict[str, float] = {}
    if "A1" in results:
        rung_pooled["A1"] = pooled_mses["A1"]
    if "A2" in results:
        rung_pooled["A2"] = pooled_mses["A2"]
    if a3_best_label is not None:
        rung_pooled["A3_best"] = pooled_mses[a3_best_label]
    if "A4" in results:
        rung_pooled["A4"] = pooled_mses["A4"]
    kalman_labels = [lab for lab in results if lab.startswith("A4k_")]
    kalman_pick_pack: tuple[float, float] | None = None
    if kalman_labels:
        best_kalman = min(kalman_labels, key=lambda lab: pooled_mses[lab])
        rung_pooled["A4k_best"] = pooled_mses[best_kalman]
        # label format A4k_q{q}_qs{qs}
        parts = best_kalman.split("_")
        kalman_pick_pack = (float(parts[1][1:]), float(parts[2][2:]))

    contrasts_vs_prev: dict[str, Any] = {}
    contrasts_vs_a0: dict[str, Any] = {}
    prev_map: dict[str, str] = {
        "A1": "A0",
        "A2": "A1",
        "A2_noage": "A2",
        "A4": a3_best_label or "",
    }
    if a3_best_label is not None:
        for decay in DECAY_GRID:
            prev_map[f"A3_{DECAY_LABELS[decay]}"] = "A2"
    if kalman_base_label is not None:
        for lab in kalman_labels:
            prev_map[lab] = kalman_base_label
    for label in sorted(results):
        cand = {y: preds_tuple(label, y) for y in fold_years if y in results[label]}
        prev_label = prev_map.get(label)
        if prev_label == "A0" and a0_aligned:
            contrasts_vs_prev[label] = contrast_family(
                cand, a0_aligned, draws=int(bootstrap_draws), seed=BOOTSTRAP_SEED
            )
        elif prev_label and prev_label in results:
            ctrl = {
                y: preds_tuple(prev_label, y)
                for y in fold_years
                if y in results.get(prev_label, {})
            }
            contrasts_vs_prev[label] = contrast_family(
                cand, ctrl, draws=int(bootstrap_draws), seed=BOOTSTRAP_SEED
            )
        if a0_aligned:
            contrasts_vs_a0[label] = contrast_family(
                cand, a0_aligned, draws=int(bootstrap_draws), seed=BOOTSTRAP_SEED
            )

    # Frozen config only for the complete sealed ladder.
    frozen_config: dict[str, Any] | None = None
    config_sha: str | None = None
    decisions: list[dict[str, Any]] = []
    full_ladder = (
        fold_years == list(DEV_FOLDS)
        and a3_best_label is not None
        and "A4" in results
        and bool(kalman_labels)
        and all(k in rung_pooled for k in ("A1", "A2", "A3_best", "A4", "A4k_best"))
    )
    output_dir.mkdir(parents=True, exist_ok=True)
    if full_ladder:
        config, decisions = build_final_config(
            rung_pooled,
            decay_pick=decay_pick,
            kalman_base=kalman_base_rung,
            kalman_pick=kalman_pick_pack,
        )
        config_path = output_dir / "m12-v2-config.json"
        _exclusive_json(config_path, config)
        config_sha = _sha256_file(config_path)
        frozen_config = {"path": str(config_path), "sha256": config_sha, "config": config}
    # Predictions archive.
    pred_arrays: dict[str, Any] = {}
    for label in sorted(results):
        for year in fold_years:
            if year not in results[label]:
                continue
            res = results[label][year]
            pred_arrays[f"{label}|{year}|y"] = res.y_eval
            pred_arrays[f"{label}|{year}|pred"] = res.pred_combined
            pred_arrays[f"{label}|{year}|week"] = res.week_codes
            pred_arrays[f"{label}|{year}|game"] = res.game_codes
    if a0_aligned:
        for year, (y_v, p_v, w_v) in a0_aligned.items():
            pred_arrays[f"A0|{year}|y"] = y_v
            pred_arrays[f"A0|{year}|pred"] = p_v
            pred_arrays[f"A0|{year}|week"] = w_v
    preds_path = output_dir / "predictions.npz"
    if pred_arrays:
        np.savez_compressed(preds_path, **pred_arrays)

    arms_evidence: dict[str, Any] = {}
    for label in sorted(results):
        fold_blocks: dict[str, Any] = {}
        for year in fold_years:
            if year not in results[label]:
                continue
            res = results[label][year]
            fold_blocks[str(year)] = {
                "metrics": res.metrics,
                "slices": res.slices,
                "timing": res.timing,
                "checkpoints": [c.diagnostic() for c in res.checkpoints],
                "prior": {k: v for k, v in res.prior_diagnostics.items() if k != "diagnostics"},
            }
        arms_evidence[label] = {"folds": fold_blocks, "pooled_mse": pooled_mses.get(label)}

    def _module_sha(name: str) -> str:
        return _sha256_file(Path(__file__).resolve().parent / name)

    evidence: dict[str, Any] = {
        "version": VERSION,
        "evidence_label": EVIDENCE_LABEL,
        "folds": fold_years,
        "full_ladder": bool(full_ladder),
        "a0_gate": a0_gate,
        "pooled_mse_by_arm": pooled_mses,
        "rung_pooled_mse": rung_pooled,
        "decay_scores_pooled": decay_scores,
        "decay_pick_days": decay_pick,
        "a3_best_label": a3_best_label,
        "kalman_base_label": kalman_base_label,
        "kalman_base_rung": kalman_base_rung,
        "kalman_pick": list(kalman_pick_pack) if kalman_pick_pack else None,
        "arms": arms_evidence,
        "contrasts_vs_previous_rung": contrasts_vs_prev,
        "contrasts_vs_a0": contrasts_vs_a0,
        "retention_decisions": decisions,
        "frozen_config": frozen_config,
        "inputs": {
            "panel_cache_manifest_sha256": panel_manifest_sha,
            "feature_store_manifest_sha256": store.manifest_sha256,
            "targets_manifest_sha256": targets.manifest_sha256,
            "module_sha256": _sha256_file(Path(__file__)),
            "sibling_module_sha256": {
                "m12_v2_features": _module_sha("m12_v2_features.py"),
                "m12_v2_solver": _module_sha("m12_v2_solver.py"),
                "m12_v2_panel": _module_sha("m12_v2_panel.py"),
            },
        },
        "predictions_path": str(preds_path),
        "predictions_sha256": _sha256_file(preds_path) if preds_path.exists() else None,
        "bootstrap": {"draws": int(bootstrap_draws), "seed": BOOTSTRAP_SEED},
        "runtime_seconds": _now_seconds(started),
        "peak_rss_bytes": _peak_rss_bytes(),
    }
    _exclusive_json(output_dir / "dev-evidence.json", evidence)
    evidence["evidence_sha256"] = _sha256_file(output_dir / "dev-evidence.json")
    print(
        json.dumps(
            {
                "full_ladder": bool(full_ladder),
                "pooled_mse_by_arm": pooled_mses,
                "frozen_config_sha256": config_sha,
                "runtime_seconds": evidence["runtime_seconds"],
            },
            indent=2,
            sort_keys=True,
        )
    )
    return evidence


# --- final stress + history folds ------------------------------------------------


SIDECAR_FIELDNAMES: list[str] = [
    "fold_label",
    "origin_date",
    "player_id",
    "season_start_year",
    "prior_appearances",
    "is_rookie_model",
    "age_gate",
    "tracking_present",
    "checkpoint_week_ord",
    "gamma_offense_home",
    "gamma_margin_clipped",
    "gamma_period_2",
    "gamma_period_3",
    "gamma_period_4",
    "gamma_overtime",
    "gamma_end_of_period",
    "gamma_final_two_minutes",
    "kalman_var_off",
    "kalman_var_def",
]


def run_final_folds(
    panel_cache_dir: Path,
    store_dir: Path,
    targets_dir: Path,
    config_path: Path,
    dev_evidence_path: Path,
    output_dir: Path,
    *,
    folds: Sequence[int] = HISTORY_FOLDS + STRESS_FOLDS,
) -> dict[str, Any]:
    """Frozen-config stress + history ratings (sha-gated, exclusive-create)."""
    from bil.models.m12_impact import FoldSpec

    config, config_sha = verify_config_gate(Path(config_path), Path(dev_evidence_path))
    output_dir = Path(output_dir)
    _require_outside_repo(output_dir)
    if output_dir.exists():
        raise FileExistsError(f"refusing to overwrite output directory {output_dir}")
    started = time.perf_counter()
    store = FeatureStore(store_dir)
    targets = SeasonTargetsStore(targets_dir)
    panel_manifest_sha = _verified_panel_manifest_sha(Path(panel_cache_dir))
    output_dir.mkdir(parents=True, exist_ok=True)
    ratings_path = output_dir / "ratings.csv"
    stress_path = output_dir / "ratings_stress.csv"
    sidecar_path = output_dir / "ratings_sidecar.csv"
    fold_blocks: dict[str, Any] = {}
    total_rows = 0
    stress_rows = 0
    variant = str(config["target_variant"])
    fold_years = [int(y) for y in folds]
    with (
        ratings_path.open("x", newline="", encoding="utf-8") as ratings_handle,
        stress_path.open("x", newline="", encoding="utf-8") as stress_handle,
        sidecar_path.open("x", newline="", encoding="utf-8") as sidecar_handle,
    ):
        ratings_writer = csv.DictWriter(ratings_handle, fieldnames=RATING_FIELDNAMES)
        ratings_writer.writeheader()
        stress_writer = csv.DictWriter(stress_handle, fieldnames=RATING_FIELDNAMES)
        stress_writer.writeheader()
        sidecar_writer = csv.DictWriter(sidecar_handle, fieldnames=SIDECAR_FIELDNAMES)
        sidecar_writer.writeheader()
        for eval_season in fold_years:
            priors = prior_seasons_for(eval_season)
            examples = build_prior_examples_from_store(store, targets, priors, variant=variant)
            prior = prior_fit_from_final(examples, eval_season, config)
            panel, _audits = load_panel_v2_from_cache(
                panel_cache_dir, list(range(2003, eval_season + 1))
            )
            fold = build_fold_data_v2(panel, eval_season, priors)
            arm_cfg = arm_config_from_final(config, f"final_{eval_season}")
            arm_cfg = ArmConfig(
                name=arm_cfg.name,
                learner=arm_cfg.learner,
                use_context=arm_cfg.use_context,
                decay_half_life=arm_cfg.decay_half_life,
                residual_target=arm_cfg.residual_target,
                kalman_q_mult=arm_cfg.kalman_q_mult,
                kalman_q_season_mult=arm_cfg.kalman_q_season_mult,
                prior_seasons=priors,
            )
            t0 = time.perf_counter()
            result = evaluate_fold_v2(fold, store, prior, arm_cfg, emit_ratings=True)
            label = fold_label_for(eval_season)
            spec = FoldSpec(
                eval_season=int(eval_season),
                prior_seasons=priors,
                residual_start_season=residual_start_for(eval_season),
                label=label,
                exploratory=bool(eval_season < 2023),
            )
            for rating in result.ratings:
                row = _rating_row(rating, spec)
                ratings_writer.writerow(row)
                total_rows += 1
                if int(eval_season) in STRESS_FOLDS:
                    stress_writer.writerow(row)
                    stress_rows += 1
                extra = result.extras.get(
                    (rating.origin_date.toordinal(), int(rating.player_id)), {}
                )
                gamma: list[float | None] = [None] * 8
                for gi, gv in enumerate(extra.get("gamma", [])[:8]):
                    gamma[gi] = float(gv)
                sidecar_writer.writerow(
                    {
                        "fold_label": label,
                        "origin_date": rating.origin_date.isoformat(),
                        "player_id": rating.player_id,
                        "season_start_year": rating.season_start_year,
                        "prior_appearances": rating.prior_appearances,
                        "is_rookie_model": bool(
                            extra.get("is_rookie_model", rating.prior_appearances == 0)
                        ),
                        "age_gate": extra.get("age_gate"),
                        "tracking_present": extra.get("tracking_present"),
                        "checkpoint_week_ord": extra.get("checkpoint_week_ord"),
                        "gamma_offense_home": gamma[0],
                        "gamma_margin_clipped": gamma[1],
                        "gamma_period_2": gamma[2],
                        "gamma_period_3": gamma[3],
                        "gamma_period_4": gamma[4],
                        "gamma_overtime": gamma[5],
                        "gamma_end_of_period": gamma[6],
                        "gamma_final_two_minutes": gamma[7],
                        "kalman_var_off": extra.get("kalman_var_off"),
                        "kalman_var_def": extra.get("kalman_var_def"),
                    }
                )
            fold_blocks[str(eval_season)] = {
                "label": label,
                "prior_seasons": list(priors),
                "metrics": result.metrics,
                "slices": result.slices,
                "timing": result.timing,
                "rating_rows": int(len(result.ratings)),
                "seconds": float(time.perf_counter() - t0),
            }
            print(
                f"final Y={eval_season} label={label} rows={len(result.ratings)} "
                f"mse={float(result.metrics['combined']['mse']):.3f} "
                f"t={time.perf_counter() - t0:.1f}s rss={(_peak_rss_bytes() or 0) / 1e9:.2f}GB",
                flush=True,
            )
            del panel, fold, result
            gc.collect()
    evidence: dict[str, Any] = {
        "version": VERSION,
        "evidence_label": EVIDENCE_LABEL,
        "frozen_config_sha256": config_sha,
        "config": config,
        "folds": fold_blocks,
        "ratings_csv": {
            "path": str(ratings_path),
            "rows": int(total_rows),
            "sha256": _sha256_file(ratings_path),
            "fieldnames": RATING_FIELDNAMES,
        },
        "ratings_stress_csv": {
            "path": str(stress_path),
            "rows": int(stress_rows),
            "sha256": _sha256_file(stress_path),
            "fieldnames": RATING_FIELDNAMES,
        },
        "sidecar_csv": {
            "path": str(sidecar_path),
            "sha256": _sha256_file(sidecar_path),
            "fieldnames": SIDECAR_FIELDNAMES,
        },
        "inputs": {
            "panel_cache_manifest_sha256": panel_manifest_sha,
            "feature_store_manifest_sha256": store.manifest_sha256,
            "targets_manifest_sha256": targets.manifest_sha256,
            "dev_evidence_sha256": _sha256_file(Path(dev_evidence_path)),
            "module_sha256": _sha256_file(Path(__file__)),
        },
        "runtime_seconds": _now_seconds(started),
        "peak_rss_bytes": _peak_rss_bytes(),
    }
    _exclusive_json(output_dir / "final-evidence.json", evidence)
    evidence["evidence_sha256"] = _sha256_file(output_dir / "final-evidence.json")
    print(
        json.dumps(
            {
                "ratings_rows": total_rows,
                "stress_rows": stress_rows,
                "ratings_sha256": evidence["ratings_csv"]["sha256"],
                "stress_sha256": evidence["ratings_stress_csv"]["sha256"],
            },
            indent=2,
            sort_keys=True,
        )
    )
    return evidence


# --- CLI -------------------------------------------------------------------------


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p_store = sub.add_parser("build-store", help="one-pass V2 feature store build")
    p_store.add_argument("--data-root", type=Path, required=True)
    p_store.add_argument("--panel-cache", type=Path, required=True)
    p_store.add_argument("--output-dir", type=Path, required=True)

    p_targets = sub.add_parser("build-targets", help="season target variants cache")
    p_targets.add_argument("--panel-cache", type=Path, required=True)
    p_targets.add_argument("--output-dir", type=Path, required=True)

    p_a0 = sub.add_parser("a0", help="#641 dev v1 replica (STOP gate)")
    p_a0.add_argument("--data-root", type=Path, required=True)
    p_a0.add_argument("--v1-split-root", type=Path, required=True)
    p_a0.add_argument("--ft-split-root", type=Path, required=True)
    p_a0.add_argument("--output-dir", type=Path, required=True)

    p_dev = sub.add_parser("dev", help="dev ablation ladder + frozen config")
    p_dev.add_argument("--panel-cache", type=Path, required=True)
    p_dev.add_argument("--feature-store", type=Path, required=True)
    p_dev.add_argument("--targets-dir", type=Path, required=True)
    p_dev.add_argument("--a0-npz", type=Path, default=None)
    p_dev.add_argument("--output-dir", type=Path, required=True)
    p_dev.add_argument("--folds", type=int, nargs="+", default=list(DEV_FOLDS))
    p_dev.add_argument("--allow-missing-a0", action="store_true", help="smoke runs only")
    p_dev.add_argument("--bootstrap-draws", type=int, default=BOOTSTRAP_DRAWS)

    p_final = sub.add_parser("final", help="sha-gated stress + history folds")
    p_final.add_argument("--panel-cache", type=Path, required=True)
    p_final.add_argument("--feature-store", type=Path, required=True)
    p_final.add_argument("--targets-dir", type=Path, required=True)
    p_final.add_argument("--config", type=Path, required=True)
    p_final.add_argument("--dev-evidence", type=Path, required=True)
    p_final.add_argument("--output-dir", type=Path, required=True)

    args = parser.parse_args(argv)
    if args.command == "build-store":
        manifest = build_feature_store(
            args.data_root.resolve(), args.panel_cache.resolve(), args.output_dir.resolve()
        )
        print(
            json.dumps(
                {
                    "manifest_sha256": manifest.get("manifest_sha256"),
                    "seasons": sorted(manifest["seasons"]),
                },
                sort_keys=True,
            )
        )
    elif args.command == "build-targets":
        manifest = build_season_targets(args.panel_cache.resolve(), args.output_dir.resolve())
        print(json.dumps({"manifest_sha256": manifest.get("manifest_sha256")}, sort_keys=True))
    elif args.command == "a0":
        run_a0_dev(
            args.data_root.resolve(),
            args.v1_split_root.resolve(),
            args.ft_split_root.resolve(),
            args.output_dir.resolve(),
        )
    elif args.command == "dev":
        run_dev_ladder(
            args.panel_cache.resolve(),
            args.feature_store.resolve(),
            args.targets_dir.resolve(),
            args.a0_npz.resolve() if args.a0_npz else None,
            args.output_dir.resolve(),
            folds=[int(y) for y in args.folds],
            allow_missing_a0=bool(args.allow_missing_a0),
            bootstrap_draws=int(args.bootstrap_draws),
        )
    elif args.command == "final":
        run_final_folds(
            args.panel_cache.resolve(),
            args.feature_store.resolve(),
            args.targets_dir.resolve(),
            args.config.resolve(),
            args.dev_evidence.resolve(),
            args.output_dir.resolve(),
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
