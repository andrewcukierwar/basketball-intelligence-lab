"""Descriptive (actual-points) impact for a selected period: sibling of #548 (#551).

This module does **not** modify the #548 predictive rating
(``bil.models.m12_impact``). It reuses that module's panel, solver settings
(ridges 4000/8000), recentering helpers and raw-points target, and the #547
solver (``bil.models.m12_luck.fit_effects``), but the estimand is descriptive:
how many actual points were accrued over a period, not a forecast.

Modes (frozen):

* ``season_to_date_as_of`` (:class:`DescriptiveValue`): at an origin date, the
  prior-centered RAPM fit uses only regular possessions with
  ``known_day < origin`` inside the current season (expanding within the
  season; the window resets each season). The prior center is frozen at the
  season start in the CLI (the #548 predictive prior state at that date,
  disclosed in the evidence) and never refreshed inside the season here.
* ``retrospective_completed_period`` (:class:`RetrospectiveValue`): a
  full-period fit for a selected ``[period_start, period_end]`` (inclusive).
  It uses possessions after any origin inside the period, so it is
  retrospective by construction, is a separate dataclass whose name and
  ``mode``/``retrospective`` fields say so, and exposes no pregame-feature
  method. :func:`ensure_pregame_eligible` rejects it.

Signs follow the verified #346 contract (see
``docs/research/m12-impact-issue-548.md``): ``net_per100 = off_per100 +
def_per100`` exactly, positive defense is favorable (prevents points), and
the scoring intercept is carried separately, never added to a player total.

Prior strength is the ridge multiplier on the #548 default ridges (4000
offense / 8000 defense): larger means residuals are penalized more, so
effects stay closer to the prior center. The frozen sensitivity grid is
``{0.5x, 1x, 2x}``.

Baselines: the primary baseline is league average, ``0.0`` pp100 per side
after exposure-weighted centering (the #548 centering convention). #548
defines no replacement-level constant (verified by inspection: its only
center is the league/exposure-weighted zero and its cold handling is a
league-fallback skill prior). The frozen replacement baseline used here is
therefore the documented BPM/PIPM split in this repo
(``docs/research/bpm-methodology.md``, ``pipm-rating.md``): offense
``-1.7``, defense ``-0.3``, total ``-2.0`` pp100 (the same total as the
documented xPM replacement level). It is *not* the #41 anchor cold prior:
#41's explicit cold value is the SPM intercept (about -0.38 total in the
#36 rule), a league-fallback for absent players, which would materially
understate an end-of-bench replacement level. Both cumulative baselines are
named in every record.

Uncertainty (frozen, comparative not calibrated):

```text
sd_side = sqrt(sigma2 / (diag(X'X)_side + ridge_side_effective) + prior_var_side)
          * (1 + collinearity_side)
collinearity_side(i) = max_{j != i} coexposure(i,j) / exposure(i)   in [0, 1]
```

``coexposure(i,j)`` is the share-weighted number of fit-window segments in
which ``i`` and ``j`` share the same side; ``exposure(i)`` is the player's
fractional side exposure. A zero-exposure side is assigned collinearity
``1.0`` (widest). ``sigma2`` is the fit-window mean squared residual
(pp100^2). Widening is monotone: lower ``diag`` (less exposure) and higher
collinearity both increase the SD.

Reconciliation (exact accounting identity, per team): for team ``T``,

```text
actual_net_T = allocated_T + opponent_context_T + model_residual_T
actual_net_T = sum_{off=T} (y - I)/100 + sum_{def=T} (I - y)/100     [points]
allocated_T  = own offensive effects on T offense possessions
               + own defensive effects on T defense possessions
opp_context  = - opponent defensive effects faced by T on offense
               - opponent offensive effects faced by T on defense
model_resid  = sum_{off=T} (y - yhat)/100 - sum_{def=T} (y - yhat)/100
```

``allocated + opponent_context + model_residual`` is computed from
independent segment/possession sums and asserted to equal ``actual_net``;
the builders fail closed on a mismatch. The unallocated term carried in
every team record is ``opponent_context + model_residual``.
"""

from __future__ import annotations

import argparse
import bisect
import csv
import hashlib
import json
import resource
import sys
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray
from scipy.sparse import csr_matrix  # type: ignore[import-untyped]

from bil.models.m12_impact import (
    DEFENSE_RIDGE as IMPACT_DEFENSE_RIDGE,
)
from bil.models.m12_impact import (
    LINEUP_SIZE,
    PossessionPanel,
    centered_intercept,
    monday_week_ord,
    recenter_effects,
)
from bil.models.m12_impact import (
    OFFENSE_RIDGE as IMPACT_OFFENSE_RIDGE,
)
from bil.models.m12_luck import (
    LuckConfig,
    arm_metrics,
    build_fractional_design,
    fit_effects,
    paired_contrast,
    predict_effects,
)

VERSION = "m12-descriptive-issue-551-v1"
EVIDENCE_LABEL_STD = "season_to_date_as_of_descriptive"
EVIDENCE_LABEL_RETRO = "retrospective_completed_period_do_not_use_as_pregame_feature"

OFFENSE_RIDGE = float(IMPACT_OFFENSE_RIDGE)  # 4000, #548 frozen default
DEFENSE_RIDGE = float(IMPACT_DEFENSE_RIDGE)  # 8000, #548 frozen default
# actual_impact.RIDGE (the #41 uniform-anchor penalty, both sides).
UNIFORM_ANCHOR_RIDGE = 8000.0
PRIOR_STRENGTH_GRID: tuple[float, ...] = (0.5, 1.0, 2.0)
BOOTSTRAP_DRAWS = 10_000
BOOTSTRAP_SEED = 535
SENSITIVITY_TOP_N = 25

MODE_STD = "season_to_date_as_of"
MODE_RETRO = "retrospective_completed_period"

LEAGUE_AVERAGE_OFF_PER100 = 0.0
LEAGUE_AVERAGE_DEF_PER100 = 0.0
LEAGUE_AVERAGE_TOTAL_PER100 = 0.0
LEAGUE_AVERAGE_BASELINE_ID = "league_average_0.0pp100_centered"

# Frozen replacement split (BPM/PIPM documented in this repo; total -2.0 also
# the documented xPM replacement level). #548 defines no replacement constant.
REPLACEMENT_OFF_PER100 = -1.7
REPLACEMENT_DEF_PER100 = -0.3
REPLACEMENT_TOTAL_PER100 = -2.0
REPLACEMENT_BASELINE_ID = "replacement_-1.7off_-0.3def_-2.0total_pp100"

UNCERTAINTY_FORMULA = (
    "sd_side = sqrt(sigma2/(diag_side+ridge_side_effective)+prior_var_side)"
    " * (1+collinearity_side); collinearity_side(i)=max_{j!=i} "
    "coexposure(i,j)/exposure(i) in [0,1] (1.0 if side exposure is 0); "
    "net SD = sqrt(sd_off^2+sd_def^2)"
)
COLLINEARITY_FORMULA = (
    "share-weighted same-side co-exposure / own side exposure, max over "
    "teammates (segment incidence W with sqrt(share) entries; C=W'W)"
)
RECONCILIATION_FORMULA = (
    "actual_net_T = allocated_T + opponent_context_T + model_residual_T; "
    "unallocated_T = opponent_context_T + model_residual_T; all in points, "
    "baseline = centered intercept I per possession"
)


def _season_of_date(day: date) -> int:
    """Season start year containing ``day`` (July starts the next season)."""
    return day.year if day.month >= 7 else day.year - 1


@dataclass(frozen=True)
class DescriptiveConfig:
    """Frozen solver/prior rules. Defaults are the #548 fixed settings."""

    offense_ridge: float = OFFENSE_RIDGE
    defense_ridge: float = DEFENSE_RIDGE
    prior_strength_scale: float = 1.0
    prior_variance_off: float = 0.0
    prior_variance_def: float = 0.0
    uniform_anchor_ridge: float = UNIFORM_ANCHOR_RIDGE
    bootstrap_draws: int = BOOTSTRAP_DRAWS
    bootstrap_seed: int = BOOTSTRAP_SEED
    sensitivity_top_n: int = SENSITIVITY_TOP_N

    def __post_init__(self) -> None:
        if self.offense_ridge <= 0 or self.defense_ridge <= 0:
            raise ValueError("ridges must be positive")
        if self.prior_strength_scale <= 0:
            raise ValueError("prior_strength_scale must be positive")
        if self.prior_variance_off < 0 or self.prior_variance_def < 0:
            raise ValueError("prior variances must be nonnegative")
        if self.uniform_anchor_ridge <= 0:
            raise ValueError("uniform_anchor_ridge must be positive")
        if self.bootstrap_draws < 1 or self.sensitivity_top_n < 1:
            raise ValueError("bootstrap_draws and sensitivity_top_n must be >= 1")

    @property
    def offense_ridge_effective(self) -> float:
        return float(self.offense_ridge * self.prior_strength_scale)

    @property
    def defense_ridge_effective(self) -> float:
        return float(self.defense_ridge * self.prior_strength_scale)


def posterior_sd_widened(
    sigma2: float,
    diag: float,
    ridge_effective: float,
    prior_variance: float,
    collinearity: float,
) -> float:
    """Frozen uncertainty formula (module docstring); monotone in exposure/collinearity."""
    if sigma2 < 0 or diag < 0 or ridge_effective <= 0 or prior_variance < 0:
        raise ValueError("negative variance/diag or nonpositive ridge in posterior SD")
    if not (0.0 <= collinearity <= 1.0):
        raise ValueError("collinearity must lie in [0, 1]")
    base = float(np.sqrt(sigma2 / (diag + ridge_effective) + prior_variance))
    return float(base * (1.0 + collinearity))


def spearman_rank_correlation(x: Sequence[float], y: Sequence[float]) -> float:
    """Spearman correlation with average ranks for ties (no scipy dependency)."""
    a = np.asarray(x, dtype=np.float64)
    b = np.asarray(y, dtype=np.float64)
    if a.shape != b.shape or a.size < 2:
        raise ValueError("spearman inputs must be equal-length with >= 2 points")
    if not (np.all(np.isfinite(a)) and np.all(np.isfinite(b))):
        raise ValueError("spearman inputs must be finite")

    def ranks(v: NDArray[np.float64]) -> NDArray[np.float64]:
        order = np.argsort(v, kind="stable")
        out = np.empty(v.size, dtype=np.float64)
        sorted_v = v[order]
        i = 0
        while i < v.size:
            j = i
            while j + 1 < v.size and sorted_v[j + 1] == sorted_v[i]:
                j += 1
            avg = 0.5 * (i + j) + 1.0  # 1-based average rank
            out[order[i : j + 1]] = avg
            i = j + 1
        return out

    ra, rb = ranks(a), ranks(b)
    ra_c = ra - ra.mean()
    rb_c = rb - rb.mean()
    denom = float(np.sqrt(np.sum(ra_c**2) * np.sum(rb_c**2)))
    if denom == 0.0:
        return 0.0
    return float(np.sum(ra_c * rb_c) / denom)


EffectsInput = Mapping[int, float] | Sequence[float] | NDArray[np.float64] | None

# --- aligned prior/effect inputs ----------------------------------------------


def _aligned_arrays(
    panel: PossessionPanel,
    off: EffectsInput,
    dfn: EffectsInput,
) -> tuple[NDArray[np.float64], NDArray[np.float64], set[int] | None]:
    """Align off/def effects to ``panel.player_ids``.

    ``None`` -> zeros; a mapping -> zeros for missing players (supplied set is
    returned); a sequence -> must have exactly one value per panel player.
    """
    n = len(panel.player_ids)
    supplied: set[int] | None = None

    def one(
        values: EffectsInput,
    ) -> tuple[NDArray[np.float64], set[int] | None]:
        if values is None:
            return np.zeros(n, dtype=np.float64), set()
        if isinstance(values, Mapping):
            unknown = [int(k) for k in values if int(k) not in set(panel.player_ids)]
            if unknown:
                raise ValueError(f"effect mapping contains players outside panel: {unknown[:5]}")
            arr = np.array([float(values.get(int(pid), 0.0)) for pid in panel.player_ids])
            return arr, {int(k) for k in values}
        arr = np.asarray(values, dtype=np.float64)
        if arr.shape != (n,):
            raise ValueError(f"effect sequence must align to panel players ({n})")
        return arr, None

    off_arr, off_supplied = one(off)
    def_arr, def_supplied = one(dfn)
    if off_supplied is not None or def_supplied is not None:
        supplied = set()
        if off_supplied is not None:
            supplied |= off_supplied
        if def_supplied is not None:
            supplied |= def_supplied
    if not (np.all(np.isfinite(off_arr)) and np.all(np.isfinite(def_arr))):
        raise ValueError("effects must be finite")
    return off_arr, def_arr, supplied


# --- design helpers -------------------------------------------------------------


def _subdesign(
    panel: PossessionPanel, row_mask: NDArray[np.bool_]
) -> tuple[csr_matrix, NDArray[np.int64]]:
    rows_present = np.flatnonzero(row_mask)
    remap = np.full(len(panel.season), -1, dtype=np.int64)
    remap[rows_present] = np.arange(len(rows_present))
    seg_mask = row_mask[panel.seg_possession] if len(panel.seg_possession) else np.zeros(0, bool)
    matrix = build_fractional_design(
        remap[panel.seg_possession[seg_mask]],
        panel.seg_share[seg_mask],
        panel.seg_offense[seg_mask],
        panel.seg_defense[seg_mask],
        panel.player_ids,
        len(rows_present),
    )
    return matrix, rows_present


def _design_exposures_diag(
    design: csr_matrix, n_players: int
) -> tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.float64], NDArray[np.float64]]:
    col_sums = np.asarray(design.sum(axis=0)).ravel()
    off_exp = np.maximum(col_sums[1 : 1 + n_players], 0.0)
    def_exp = np.maximum(-col_sums[1 + n_players : 1 + 2 * n_players], 0.0)
    sq = design.multiply(design)
    col_sq = np.asarray(sq.sum(axis=0)).ravel()
    diag_off = np.asarray(col_sq[1 : 1 + n_players], dtype=np.float64)
    diag_def = np.asarray(col_sq[1 + n_players : 1 + 2 * n_players], dtype=np.float64)
    return off_exp, def_exp, diag_off, diag_def


def _collinearity_side(
    panel: PossessionPanel,
    seg_present: NDArray[np.bool_],
    offense_side: bool,
) -> NDArray[np.float64]:
    """max_j!=i coexposure(i,j)/exposure(i) from segment incidence (frozen formula)."""
    n = len(panel.player_ids)
    out = np.zeros(n, dtype=np.float64)
    if n == 0 or not np.any(seg_present):
        return out
    players = np.asarray(panel.player_ids, dtype=np.int64)
    seg_players = panel.seg_offense[seg_present] if offense_side else panel.seg_defense[seg_present]
    share = panel.seg_share[seg_present]
    pos = np.searchsorted(players, seg_players.ravel())
    rows = np.repeat(np.arange(int(np.count_nonzero(seg_present))), LINEUP_SIZE)
    data = np.sqrt(np.repeat(np.maximum(share, 0.0), LINEUP_SIZE))
    incidence = csr_matrix((data, (rows, pos)), shape=(int(np.count_nonzero(seg_present)), n))
    coexp = (incidence.T @ incidence).tocsr()
    for i in range(n):
        lo, hi = int(coexp.indptr[i]), int(coexp.indptr[i + 1])
        if lo == hi:
            continue
        cols = coexp.indices[lo:hi]
        vals = coexp.data[lo:hi]
        diag_pos = int(np.flatnonzero(cols == i)[0]) if np.any(cols == i) else -1
        diag = float(vals[diag_pos]) if diag_pos >= 0 else 0.0
        if diag <= 0:
            continue
        off_vals = vals[cols != i]
        out[i] = float(min(1.0, max(0.0, float(np.max(off_vals)) / diag))) if off_vals.size else 0.0
    return out


def _player_team_ids(
    panel: PossessionPanel, row_mask: NDArray[np.bool_]
) -> dict[int, tuple[str, ...]]:
    if len(panel.seg_possession) == 0:
        return {}
    seg_mask = row_mask[panel.seg_possession]
    if not np.any(seg_mask):
        return {}
    poss = panel.seg_possession[seg_mask]
    off_teams = np.asarray([str(t) for t in panel.offense_team[poss]], dtype=object)
    def_teams = np.asarray([str(t) for t in panel.defense_team[poss]], dtype=object)
    players_arr = np.asarray(panel.player_ids, dtype=np.int64)
    off_pos = np.searchsorted(players_arr, panel.seg_offense[seg_mask].ravel())
    def_pos = np.searchsorted(players_arr, panel.seg_defense[seg_mask].ravel())
    flat_pos = np.concatenate([off_pos, def_pos])
    flat_teams = np.concatenate(
        [np.repeat(off_teams, LINEUP_SIZE), np.repeat(def_teams, LINEUP_SIZE)]
    )
    keep = np.array([t != "" for t in flat_teams], dtype=bool)
    if not np.any(keep):
        return {}
    flat_pos = flat_pos[keep]
    flat_teams = flat_teams[keep]
    uniq_teams, codes = np.unique(flat_teams, return_inverse=True)
    keys = flat_pos.astype(np.int64) * len(uniq_teams) + codes.astype(np.int64)
    uniq_keys = np.unique(keys)
    out: dict[int, list[str]] = {}
    for key in uniq_keys.tolist():
        pid = int(panel.player_ids[int(key) // len(uniq_teams)])
        team = str(uniq_teams[int(key) % len(uniq_teams)])
        out.setdefault(pid, []).append(team)
    return {pid: tuple(sorted(teams)) for pid, teams in sorted(out.items())}


@dataclass
class _FitCore:
    intercept_centered: float
    off_centered: NDArray[np.float64]
    def_centered: NDArray[np.float64]
    prior_off_centered: NDArray[np.float64]
    prior_def_centered: NDArray[np.float64]
    resid_off_centered: NDArray[np.float64]
    resid_def_centered: NDArray[np.float64]
    resid_off_raw: NDArray[np.float64]
    resid_def_raw: NDArray[np.float64]
    prior_off_raw: NDArray[np.float64]
    prior_def_raw: NDArray[np.float64]
    exposure_off: NDArray[np.float64]
    exposure_def: NDArray[np.float64]
    diag_off: NDArray[np.float64]
    diag_def: NDArray[np.float64]
    collinearity_off: NDArray[np.float64]
    collinearity_def: NDArray[np.float64]
    c_prior_off: float
    c_prior_def: float
    c_resid_off: float
    c_resid_def: float
    c_combined_off: float
    c_combined_def: float
    sigma2: float
    n_possessions: int
    rows_present: NDArray[np.int64]
    predictions: NDArray[np.float64]


def _weighted_mean(values: NDArray[np.float64], weights: NDArray[np.float64]) -> float:
    total = float(np.sum(weights))
    return float(np.sum(weights * values) / total) if total > 0 else 0.0


def _fit_core(
    panel: PossessionPanel,
    row_mask: NDArray[np.bool_],
    prior_off: NDArray[np.float64],
    prior_def: NDArray[np.float64],
    config: DescriptiveConfig,
) -> _FitCore:
    n = len(panel.player_ids)
    rows_present = np.flatnonzero(row_mask)
    if len(rows_present) == 0:
        zeros = np.zeros(n, dtype=np.float64)
        return _FitCore(
            intercept_centered=0.0,
            off_centered=np.array(prior_off, dtype=np.float64),
            def_centered=np.array(prior_def, dtype=np.float64),
            prior_off_centered=np.array(prior_off, dtype=np.float64),
            prior_def_centered=np.array(prior_def, dtype=np.float64),
            resid_off_centered=zeros.copy(),
            resid_def_centered=zeros.copy(),
            resid_off_raw=zeros.copy(),
            resid_def_raw=zeros.copy(),
            prior_off_raw=np.array(prior_off, dtype=np.float64),
            prior_def_raw=np.array(prior_def, dtype=np.float64),
            exposure_off=zeros.copy(),
            exposure_def=zeros.copy(),
            diag_off=zeros.copy(),
            diag_def=zeros.copy(),
            collinearity_off=zeros.copy(),
            collinearity_def=zeros.copy(),
            c_prior_off=0.0,
            c_prior_def=0.0,
            c_resid_off=0.0,
            c_resid_def=0.0,
            c_combined_off=0.0,
            c_combined_def=0.0,
            sigma2=0.0,
            n_possessions=0,
            rows_present=rows_present,
            predictions=np.zeros(0, dtype=np.float64),
        )
    design, rows_present = _subdesign(panel, row_mask)
    y = panel.y_pp100[rows_present]
    prior_effects = np.concatenate([prior_off, prior_def])
    prior_offset = np.asarray(design[:, 1:] @ prior_effects).ravel()
    intercept_res, resid_effects = fit_effects(
        design,
        panel.player_ids,
        y - prior_offset,
        LuckConfig(
            offense_ridge=config.offense_ridge_effective,
            defense_ridge=config.defense_ridge_effective,
        ),
    )
    resid_off_raw = np.asarray(resid_effects[:n], dtype=np.float64)
    resid_def_raw = np.asarray(resid_effects[n:], dtype=np.float64)
    exp_off, exp_def, diag_off, diag_def = _design_exposures_diag(design, n)
    combined_off_raw = prior_off + resid_off_raw
    combined_def_raw = prior_def + resid_def_raw
    off_c, def_c, c_off, c_def = recenter_effects(
        combined_off_raw, combined_def_raw, exp_off, exp_def
    )
    c_prior_off = _weighted_mean(prior_off, exp_off)
    c_prior_def = _weighted_mean(prior_def, exp_def)
    c_resid_off = _weighted_mean(resid_off_raw, exp_off)
    c_resid_def = _weighted_mean(resid_def_raw, exp_def)
    intercept_c = centered_intercept(float(intercept_res), c_off, c_def)
    centered_effects = np.concatenate([off_c, def_c])
    pred = predict_effects(intercept_c, centered_effects, design)
    sigma2 = float(np.mean((y - pred) ** 2)) if len(y) else 0.0
    seg_present = row_mask[panel.seg_possession] if len(panel.seg_possession) else np.zeros(0, bool)
    return _FitCore(
        intercept_centered=float(intercept_c),
        off_centered=np.asarray(off_c, dtype=np.float64),
        def_centered=np.asarray(def_c, dtype=np.float64),
        prior_off_centered=prior_off - c_prior_off,
        prior_def_centered=prior_def - c_prior_def,
        resid_off_centered=resid_off_raw - c_resid_off,
        resid_def_centered=resid_def_raw - c_resid_def,
        resid_off_raw=resid_off_raw,
        resid_def_raw=resid_def_raw,
        prior_off_raw=np.array(prior_off, dtype=np.float64),
        prior_def_raw=np.array(prior_def, dtype=np.float64),
        exposure_off=exp_off,
        exposure_def=exp_def,
        diag_off=diag_off,
        diag_def=diag_def,
        collinearity_off=_collinearity_side(panel, seg_present, True),
        collinearity_def=_collinearity_side(panel, seg_present, False),
        c_prior_off=float(c_prior_off),
        c_prior_def=float(c_prior_def),
        c_resid_off=float(c_resid_off),
        c_resid_def=float(c_resid_def),
        c_combined_off=float(c_off),
        c_combined_def=float(c_def),
        sigma2=float(sigma2),
        n_possessions=int(len(rows_present)),
        rows_present=rows_present,
        predictions=np.asarray(pred, dtype=np.float64),
    )


# --- value records (separate namespaces; no pregame method on either) ----------


def _validate_value_common(obj: Any, *, expected_mode: str, expected_retro: bool) -> None:
    if obj.mode != expected_mode:
        raise ValueError(f"mode must be {expected_mode!r}, got {obj.mode!r}")
    if bool(obj.retrospective) is not expected_retro:
        raise ValueError("retrospective flag does not match the record type")
    tol = 1e-6
    if abs(obj.net_per100 - (obj.off_per100 + obj.def_per100)) > tol:
        raise ValueError("net must equal off+def (#346 total = o_impact + d_impact)")
    if abs(obj.off_per100 - (obj.prior_off_per100 + obj.residual_off_per100)) > tol:
        raise ValueError("off must equal prior_off + residual_off")
    if abs(obj.def_per100 - (obj.prior_def_per100 + obj.residual_def_per100)) > tol:
        raise ValueError("def must equal prior_def + residual_def")
    if obj.uncertainty_off_per100 < 0 or obj.uncertainty_def_per100 < 0:
        raise ValueError("uncertainties must be nonnegative")
    if obj.baseline_id != LEAGUE_AVERAGE_BASELINE_ID:
        raise ValueError("baseline_id must name the league-average baseline")
    if obj.replacement_baseline_id != REPLACEMENT_BASELINE_ID:
        raise ValueError("replacement_baseline_id must name the frozen replacement baseline")
    if (
        abs(
            obj.cumulative_total_vs_league_average_points
            - (
                obj.cumulative_off_vs_league_average_points
                + obj.cumulative_def_vs_league_average_points
            )
        )
        > 1e-9
    ):
        raise ValueError("cumulative total vs league average must equal off+def cumulative")
    if (
        abs(
            obj.cumulative_total_vs_replacement_points
            - (obj.cumulative_off_vs_replacement_points + obj.cumulative_def_vs_replacement_points)
        )
        > 1e-9
    ):
        raise ValueError("cumulative total vs replacement must equal off+def cumulative")


@dataclass(frozen=True)
class DescriptiveValue:
    """Season-to-date descriptive value as of ``origin_date``.

    Built only from possessions with ``known_day < origin_date`` in the
    current season. The clock is enforced by the type itself:
    ``origin_date`` is required and ``window_end_date_inclusive`` must be
    strictly before it (or ``None`` for an empty window), so no instance
    carrying post-origin possessions can exist. It deliberately has **no**
    ``pregame_features`` method: turning a descriptive rating into a
    pregame feature requires a separate registered adapter, which this
    module does not provide.
    """

    player_id: str
    mode: str
    retrospective: bool
    season_start_year: int
    origin_date: date | None
    window_start_date: date
    window_end_date_inclusive: date | None
    off_per100: float
    def_per100: float
    net_per100: float
    prior_off_per100: float
    prior_def_per100: float
    residual_off_per100: float
    residual_def_per100: float
    uncertainty_off_per100: float
    uncertainty_def_per100: float
    uncertainty_net_per100: float
    collinearity_off: float
    collinearity_def: float
    exposure_off_possessions: float
    exposure_def_possessions: float
    exposure_minutes: float | None
    minutes_status: str
    cumulative_off_vs_league_average_points: float
    cumulative_def_vs_league_average_points: float
    cumulative_total_vs_league_average_points: float
    cumulative_off_vs_replacement_points: float
    cumulative_def_vs_replacement_points: float
    cumulative_total_vs_replacement_points: float
    baseline_id: str
    replacement_baseline_id: str
    scoring_intercept_per100: float
    prior_strength_scale: float
    offense_ridge_effective: float
    defense_ridge_effective: float
    exposure_status: str
    prior_status: str
    team_ids_in_window: tuple[str, ...]

    def __post_init__(self) -> None:
        _validate_value_common(self, expected_mode=MODE_STD, expected_retro=False)
        # Clock enforcement (STD records only; retrospective records have
        # no origin by design and are unaffected): a season-to-date value
        # must carry the origin it is as-of, and its fit window must end
        # strictly before that origin.
        if self.origin_date is None:
            raise ValueError(
                "season-to-date DescriptiveValue requires an origin_date: "
                "without one it cannot be shown to be as-of its origin"
            )
        if (
            self.window_end_date_inclusive is not None
            and not self.window_end_date_inclusive < self.origin_date
        ):
            raise ValueError(
                "season-to-date DescriptiveValue window_end_date_inclusive "
                f"{self.window_end_date_inclusive.isoformat()} must be strictly "
                f"before origin_date {self.origin_date.isoformat()}: "
                "post-origin possessions cannot enter an as-of value"
            )


@dataclass(frozen=True)
class RetrospectiveValue:
    """Completed-period descriptive value. Retrospective by construction.

    Uses possessions throughout the selected period, including dates after
    any origin inside the period. It must never enter an earlier pregame
    feature: there is no ``pregame_features`` method, ``mode`` and
    ``retrospective`` tag every record, and :func:`ensure_pregame_eligible`
    raises ``TypeError`` for this type.
    """

    player_id: str
    mode: str
    retrospective: bool
    season_start_year: int
    origin_date: date | None
    window_start_date: date
    window_end_date_inclusive: date | None
    off_per100: float
    def_per100: float
    net_per100: float
    prior_off_per100: float
    prior_def_per100: float
    residual_off_per100: float
    residual_def_per100: float
    uncertainty_off_per100: float
    uncertainty_def_per100: float
    uncertainty_net_per100: float
    collinearity_off: float
    collinearity_def: float
    exposure_off_possessions: float
    exposure_def_possessions: float
    exposure_minutes: float | None
    minutes_status: str
    cumulative_off_vs_league_average_points: float
    cumulative_def_vs_league_average_points: float
    cumulative_total_vs_league_average_points: float
    cumulative_off_vs_replacement_points: float
    cumulative_def_vs_replacement_points: float
    cumulative_total_vs_replacement_points: float
    baseline_id: str
    replacement_baseline_id: str
    scoring_intercept_per100: float
    prior_strength_scale: float
    offense_ridge_effective: float
    defense_ridge_effective: float
    exposure_status: str
    prior_status: str
    team_ids_in_window: tuple[str, ...]

    def __post_init__(self) -> None:
        _validate_value_common(self, expected_mode=MODE_RETRO, expected_retro=True)


def ensure_pregame_eligible(value: object) -> DescriptiveValue:
    """Namespace barrier: only season-to-date as-of values pass this gate.

    Retrospective completed-period values (and any non-descriptive object)
    raise ``TypeError``. The type check is sufficient because the clock is
    enforced inside ``DescriptiveValue`` itself (required origin, window
    end strictly before origin), not merely by the mode label. This is the
    only conversion-adjacent helper in the module; it returns the value
    unchanged and builds no features.
    """
    if isinstance(value, RetrospectiveValue):
        raise TypeError(
            "RetrospectiveValue cannot enter pregame features: it was fit on "
            "a completed period that may use later games"
        )
    if isinstance(value, DescriptiveValue):
        return value
    raise TypeError(f"not a season-to-date DescriptiveValue: {type(value).__name__}")


# --- team reconciliation ---------------------------------------------------------


@dataclass(frozen=True)
class TeamReconciliation:
    """Per-team accounting identity for a season-to-date fit (points)."""

    team_id: str
    mode: str
    season_start_year: int
    origin_date: date | None
    window_start_date: date
    window_end_date_inclusive: date | None
    actual_net_points_vs_baseline: float
    allocated_player_points: float
    opponent_context_points: float
    model_residual_points: float
    unallocated_points: float
    n_offensive_possessions: int
    n_defensive_possessions: int
    check_mismatch_points: float


@dataclass(frozen=True)
class RetrospectiveTeamReconciliation:
    """Per-team accounting identity for a completed-period fit (points)."""

    team_id: str
    mode: str
    season_start_year: int
    origin_date: date | None
    window_start_date: date
    window_end_date_inclusive: date | None
    actual_net_points_vs_baseline: float
    allocated_player_points: float
    opponent_context_points: float
    model_residual_points: float
    unallocated_points: float
    n_offensive_possessions: int
    n_defensive_possessions: int
    check_mismatch_points: float


def _team_reconciliation_dicts(
    panel: PossessionPanel,
    core: _FitCore,
    row_mask: NDArray[np.bool_],
    *,
    mode: str,
    season_start_year: int,
    origin_date: date | None,
    window_start: date,
    window_end: date | None,
) -> tuple[list[dict[str, Any]], int]:
    rows = core.rows_present
    if len(rows) == 0:
        return [], 0
    off_teams_all = [str(t) for t in panel.offense_team[rows]]
    def_teams_all = [str(t) for t in panel.defense_team[rows]]
    labelled = np.array(
        [(o != "" and d != "") for o, d in zip(off_teams_all, def_teams_all, strict=True)]
    )
    excluded = int(np.count_nonzero(~labelled))
    if not np.any(labelled):
        return [], excluded
    rows_l = rows[labelled]
    off_teams = [off_teams_all[i] for i in np.flatnonzero(labelled).tolist()]
    def_teams = [def_teams_all[i] for i in np.flatnonzero(labelled).tolist()]
    teams = sorted(set(off_teams) | set(def_teams))
    team_index = {t: i for i, t in enumerate(teams)}
    n_teams = len(teams)
    off_idx = np.array([team_index[t] for t in off_teams], dtype=np.int64)
    def_idx = np.array([team_index[t] for t in def_teams], dtype=np.int64)
    # Actual net vs baseline, computed directly from y and the intercept.
    y_l = panel.y_pp100[rows_l]
    intercept = core.intercept_centered
    actual = np.zeros(n_teams, dtype=np.float64)
    actual += np.bincount(off_idx, weights=(y_l - intercept) / 100.0, minlength=n_teams)
    actual += np.bincount(def_idx, weights=(intercept - y_l) / 100.0, minlength=n_teams)
    # Segment-level own/opponent contributions (labelled possessions only).
    seg_mask_all = (
        row_mask[panel.seg_possession] if len(panel.seg_possession) else np.zeros(0, bool)
    )
    labelled_global = np.zeros(len(panel.season), dtype=bool)
    labelled_global[rows_l] = True
    seg_labelled = seg_mask_all & labelled_global[panel.seg_possession]
    allocated = np.zeros(n_teams, dtype=np.float64)
    context = np.zeros(n_teams, dtype=np.float64)
    players_arr = np.asarray(panel.player_ids, dtype=np.int64)
    if np.any(seg_labelled):
        poss_l = panel.seg_possession[seg_labelled]
        # Map global possession -> position in rows_l for team lookup.
        pos_of_global = {int(g): i for i, g in enumerate(rows_l.tolist())}
        seg_row_pos = np.array([pos_of_global[int(g)] for g in poss_l.tolist()], dtype=np.int64)
        seg_off_team_idx = off_idx[seg_row_pos]
        seg_def_team_idx = def_idx[seg_row_pos]
        share = panel.seg_share[seg_labelled]
        off_pos = np.searchsorted(players_arr, panel.seg_offense[seg_labelled])
        def_pos = np.searchsorted(players_arr, panel.seg_defense[seg_labelled])
        off_sum = np.sum(core.off_centered[off_pos], axis=1) * share / 100.0
        def_sum = np.sum(core.def_centered[def_pos], axis=1) * share / 100.0
        allocated += np.bincount(seg_off_team_idx, weights=off_sum, minlength=n_teams)
        allocated += np.bincount(seg_def_team_idx, weights=def_sum, minlength=n_teams)
        context += np.bincount(seg_off_team_idx, weights=-def_sum, minlength=n_teams)
        context += np.bincount(seg_def_team_idx, weights=-off_sum, minlength=n_teams)
    # Model residual from core predictions restricted to labelled rows.
    pred_by_global = dict(zip(rows.tolist(), core.predictions.tolist(), strict=True))
    pred_l = np.array([pred_by_global[int(g)] for g in rows_l.tolist()], dtype=np.float64)
    resid_points = (y_l - pred_l) / 100.0
    model_resid = np.zeros(n_teams, dtype=np.float64)
    model_resid += np.bincount(off_idx, weights=resid_points, minlength=n_teams)
    model_resid += np.bincount(def_idx, weights=-resid_points, minlength=n_teams)

    records: list[dict[str, Any]] = []
    for ti, team in enumerate(teams):
        unallocated = float(context[ti] + model_resid[ti])
        mismatch = float(actual[ti] - allocated[ti] - unallocated)
        tol = 1e-6 * max(1.0, abs(float(actual[ti])))
        if abs(mismatch) > tol:
            raise ValueError(
                f"team reconciliation mismatch for {team}: {mismatch} points "
                f"(actual {actual[ti]}, allocated {allocated[ti]}, unallocated {unallocated})"
            )
        records.append(
            {
                "team_id": team,
                "mode": mode,
                "season_start_year": int(season_start_year),
                "origin_date": origin_date,
                "window_start_date": window_start,
                "window_end_date_inclusive": window_end,
                "actual_net_points_vs_baseline": float(actual[ti]),
                "allocated_player_points": float(allocated[ti]),
                "opponent_context_points": float(context[ti]),
                "model_residual_points": float(model_resid[ti]),
                "unallocated_points": unallocated,
                "n_offensive_possessions": int(np.count_nonzero(off_idx == ti)),
                "n_defensive_possessions": int(np.count_nonzero(def_idx == ti)),
                "check_mismatch_points": mismatch,
            }
        )
    return records, excluded


# --- fit containers ---------------------------------------------------------------


@dataclass(frozen=True)
class SeasonToDateFit:
    values: tuple[DescriptiveValue, ...]
    teams: tuple[TeamReconciliation, ...]
    reconciliation_excluded_possessions: int
    origin_date: date
    season_start_year: int
    window_start_date: date
    window_end_date_inclusive: date | None
    n_possessions: int
    scoring_intercept_per100: float
    sigma2: float
    c_combined_off: float
    c_combined_def: float
    prior_strength_scale: float


@dataclass(frozen=True)
class RetrospectiveFit:
    values: tuple[RetrospectiveValue, ...]
    teams: tuple[RetrospectiveTeamReconciliation, ...]
    reconciliation_excluded_possessions: int
    period_start_date: date
    period_end_date_inclusive: date | None
    season_start_year: int
    n_possessions: int
    scoring_intercept_per100: float
    sigma2: float
    c_combined_off: float
    c_combined_def: float
    prior_strength_scale: float


@dataclass
class _BuiltFit:
    core: _FitCore
    values: tuple[Any, ...]
    teams: tuple[Any, ...]
    reconciliation_excluded_possessions: int


def _run_fit(
    panel: PossessionPanel,
    row_mask: NDArray[np.bool_],
    prior_off_in: EffectsInput,
    prior_def_in: EffectsInput,
    *,
    mode: str,
    season_start_year: int,
    origin_date: date | None,
    window_start: date,
    window_end_requested: date | None,
    config: DescriptiveConfig,
    universe_ids: Sequence[int] | None,
    minutes_by_player: Mapping[int, float] | None,
    include_team_ids: bool,
) -> _BuiltFit:
    prior_off, prior_def, supplied = _aligned_arrays(panel, prior_off_in, prior_def_in)
    has_prior_input = supplied is not None and len(supplied) > 0
    core = _fit_core(panel, row_mask, prior_off, prior_def, config)
    rows = core.rows_present
    window_end: date | None = None
    if len(rows):
        window_end = date.fromordinal(int(np.max(panel.known_ord[rows])))
    elif window_end_requested is not None:
        window_end = window_end_requested
    # Universe: exposed players, or an explicit caller universe (which may
    # include zero-exposure players, e.g. an injury absence inside a period).
    exposed = (core.exposure_off > 0) | (core.exposure_def > 0)
    if universe_ids is None:
        universe_pos = [i for i in range(len(panel.player_ids)) if exposed[i]]
    else:
        wanted = {int(p) for p in universe_ids}
        unknown = wanted - set(int(p) for p in panel.player_ids)
        if unknown:
            raise ValueError(f"universe contains players outside panel: {sorted(unknown)[:5]}")
        universe_pos = [i for i, pid in enumerate(panel.player_ids) if int(pid) in wanted]
    team_ids_map = _player_team_ids(panel, row_mask) if include_team_ids else {}
    values: list[Any] = []
    for pos in universe_pos:
        pid = int(panel.player_ids[pos])
        exp_off = float(core.exposure_off[pos])
        exp_def = float(core.exposure_def[pos])
        coll_off = 1.0 if exp_off == 0 else float(core.collinearity_off[pos])
        coll_def = 1.0 if exp_def == 0 else float(core.collinearity_def[pos])
        sd_off = posterior_sd_widened(
            core.sigma2,
            float(core.diag_off[pos]),
            config.offense_ridge_effective,
            config.prior_variance_off,
            coll_off,
        )
        sd_def = posterior_sd_widened(
            core.sigma2,
            float(core.diag_def[pos]),
            config.defense_ridge_effective,
            config.prior_variance_def,
            coll_def,
        )
        off_v = float(core.off_centered[pos])
        def_v = float(core.def_centered[pos])
        cum_off_league = off_v * exp_off / 100.0
        cum_def_league = def_v * exp_def / 100.0
        cum_off_repl = (off_v - REPLACEMENT_OFF_PER100) * exp_off / 100.0
        cum_def_repl = (def_v - REPLACEMENT_DEF_PER100) * exp_def / 100.0
        if exp_off > 0 and exp_def > 0:
            exposure_status = "observed_both_sides"
        elif exp_off == 0 and exp_def == 0:
            exposure_status = "no_exposure_in_window_prior_carried_undefined"
        elif exp_off > 0:
            exposure_status = "observed_offense_only"
        else:
            exposure_status = "observed_defense_only"
        if supplied is None:
            prior_status = (
                "prior_supplied_for_all_panel_players" if has_prior_input else "zero_prior_center"
            )
        elif pid in supplied:
            prior_status = "prior_supplied"
        else:
            prior_status = "zero_prior_default_missing_from_mapping"
        if minutes_by_player is None:
            minutes: float | None = None
            minutes_status = "unavailable_no_minutes_source_supplied"
        else:
            minutes = float(minutes_by_player.get(pid, 0.0))
            minutes_status = "supplied_window_total_minutes"
        kwargs: dict[str, Any] = {
            "player_id": str(pid),
            "mode": mode,
            "retrospective": mode == MODE_RETRO,
            "season_start_year": int(season_start_year),
            "origin_date": origin_date,
            "window_start_date": window_start,
            "window_end_date_inclusive": window_end,
            "off_per100": off_v,
            "def_per100": def_v,
            "net_per100": float(off_v + def_v),
            "prior_off_per100": float(core.prior_off_centered[pos]),
            "prior_def_per100": float(core.prior_def_centered[pos]),
            "residual_off_per100": float(core.resid_off_centered[pos]),
            "residual_def_per100": float(core.resid_def_centered[pos]),
            "uncertainty_off_per100": float(sd_off),
            "uncertainty_def_per100": float(sd_def),
            "uncertainty_net_per100": float(np.sqrt(sd_off**2 + sd_def**2)),
            "collinearity_off": float(coll_off),
            "collinearity_def": float(coll_def),
            "exposure_off_possessions": exp_off,
            "exposure_def_possessions": exp_def,
            "exposure_minutes": minutes,
            "minutes_status": minutes_status,
            "cumulative_off_vs_league_average_points": float(cum_off_league),
            "cumulative_def_vs_league_average_points": float(cum_def_league),
            "cumulative_total_vs_league_average_points": float(cum_off_league + cum_def_league),
            "cumulative_off_vs_replacement_points": float(cum_off_repl),
            "cumulative_def_vs_replacement_points": float(cum_def_repl),
            "cumulative_total_vs_replacement_points": float(cum_off_repl + cum_def_repl),
            "baseline_id": LEAGUE_AVERAGE_BASELINE_ID,
            "replacement_baseline_id": REPLACEMENT_BASELINE_ID,
            "scoring_intercept_per100": float(core.intercept_centered),
            "prior_strength_scale": float(config.prior_strength_scale),
            "offense_ridge_effective": float(config.offense_ridge_effective),
            "defense_ridge_effective": float(config.defense_ridge_effective),
            "exposure_status": exposure_status,
            "prior_status": prior_status,
            "team_ids_in_window": tuple(team_ids_map.get(pid, ())),
        }
        if mode == MODE_RETRO:
            values.append(RetrospectiveValue(**kwargs))
        elif mode == MODE_STD:
            values.append(DescriptiveValue(**kwargs))
        else:
            raise ValueError(f"unknown descriptive mode {mode!r}")
    team_dicts, excluded = _team_reconciliation_dicts(
        panel,
        core,
        row_mask,
        mode=mode,
        season_start_year=season_start_year,
        origin_date=origin_date,
        window_start=window_start,
        window_end=window_end,
    )
    if mode == MODE_RETRO:
        teams: tuple[Any, ...] = tuple(RetrospectiveTeamReconciliation(**d) for d in team_dicts)
    else:
        teams = tuple(TeamReconciliation(**d) for d in team_dicts)
    return _BuiltFit(
        core=core, values=tuple(values), teams=teams, reconciliation_excluded_possessions=excluded
    )


def _require_regular(panel: PossessionPanel, mask: NDArray[np.bool_], what: str) -> None:
    if np.any(mask & ~panel.regular):
        raise ValueError(f"{what} must select regular-season possessions only")


# --- public mode entry points -----------------------------------------------------


def descriptive_season_to_date(
    panel: PossessionPanel,
    origin: date,
    prior_off: EffectsInput = None,
    prior_def: EffectsInput = None,
    *,
    season_start_year: int | None = None,
    config: DescriptiveConfig | None = None,
    universe_ids: Sequence[int] | None = None,
    minutes_by_player: Mapping[int, float] | None = None,
    include_team_ids: bool = False,
) -> SeasonToDateFit:
    """Season-to-date descriptive fit as of ``origin`` (strictly earlier clock).

    Uses regular possessions in the current season with
    ``known_day < origin`` only. Later possessions in the panel cannot move
    the result (origin-clock invariance, tested). ``season_start_year``
    defaults to the season containing ``origin`` (July boundary).
    """
    cfg = config or DescriptiveConfig()
    season = int(season_start_year) if season_start_year is not None else _season_of_date(origin)
    season_mask = panel.regular & (panel.season == season)
    if np.any(season_mask):
        window_start = date.fromordinal(int(np.min(panel.known_ord[season_mask])))
    else:
        window_start = origin
    mask = season_mask & (panel.known_ord < origin.toordinal())
    built = _run_fit(
        panel,
        mask,
        prior_off,
        prior_def,
        mode=MODE_STD,
        season_start_year=season,
        origin_date=origin,
        window_start=window_start,
        window_end_requested=None,
        config=cfg,
        universe_ids=universe_ids,
        minutes_by_player=minutes_by_player,
        include_team_ids=include_team_ids,
    )
    window_end = built.values[0].window_end_date_inclusive if built.values else None
    if built.core.n_possessions and len(built.core.rows_present):
        window_end = date.fromordinal(int(np.max(panel.known_ord[built.core.rows_present])))
    return SeasonToDateFit(
        values=tuple(v for v in built.values if isinstance(v, DescriptiveValue)),
        teams=tuple(t for t in built.teams if isinstance(t, TeamReconciliation)),
        reconciliation_excluded_possessions=int(built.reconciliation_excluded_possessions),
        origin_date=origin,
        season_start_year=season,
        window_start_date=window_start,
        window_end_date_inclusive=window_end,
        n_possessions=int(built.core.n_possessions),
        scoring_intercept_per100=float(built.core.intercept_centered),
        sigma2=float(built.core.sigma2),
        c_combined_off=float(built.core.c_combined_off),
        c_combined_def=float(built.core.c_combined_def),
        prior_strength_scale=float(cfg.prior_strength_scale),
    )


def retrospective_completed_period(
    panel: PossessionPanel,
    period_start: date,
    period_end: date,
    prior_off: EffectsInput = None,
    prior_def: EffectsInput = None,
    *,
    config: DescriptiveConfig | None = None,
    universe_ids: Sequence[int] | None = None,
    minutes_by_player: Mapping[int, float] | None = None,
    include_team_ids: bool = False,
) -> RetrospectiveFit:
    """Full-period descriptive fit for ``[period_start, period_end]`` inclusive.

    Retrospective: possessions on every date in the period enter the fit,
    including dates after any origin inside the period. Regular season only.
    """
    if period_end < period_start:
        raise ValueError("period_end must be on/after period_start")
    cfg = config or DescriptiveConfig()
    mask = (
        panel.regular
        & (panel.known_ord >= period_start.toordinal())
        & (panel.known_ord <= period_end.toordinal())
    )
    seasons_in = sorted({int(s) for s in panel.season[mask].tolist()}) if np.any(mask) else []
    season = int(seasons_in[0]) if seasons_in else _season_of_date(period_start)
    built = _run_fit(
        panel,
        mask,
        prior_off,
        prior_def,
        mode=MODE_RETRO,
        season_start_year=season,
        origin_date=None,
        window_start=period_start,
        window_end_requested=period_end,
        config=cfg,
        universe_ids=universe_ids,
        minutes_by_player=minutes_by_player,
        include_team_ids=include_team_ids,
    )
    window_end: date | None = period_end
    if built.core.n_possessions and len(built.core.rows_present):
        window_end = date.fromordinal(int(np.max(panel.known_ord[built.core.rows_present])))
    return RetrospectiveFit(
        values=tuple(v for v in built.values if isinstance(v, RetrospectiveValue)),
        teams=tuple(t for t in built.teams if isinstance(t, RetrospectiveTeamReconciliation)),
        reconciliation_excluded_possessions=int(built.reconciliation_excluded_possessions),
        period_start_date=period_start,
        period_end_date_inclusive=window_end,
        season_start_year=season,
        n_possessions=int(built.core.n_possessions),
        scoring_intercept_per100=float(built.core.intercept_centered),
        sigma2=float(built.core.sigma2),
        c_combined_off=float(built.core.c_combined_off),
        c_combined_def=float(built.core.c_combined_def),
        prior_strength_scale=float(cfg.prior_strength_scale),
    )


# --- prediction / uniform anchor / held-out ---------------------------------------


def predict_with_effects(
    panel: PossessionPanel,
    row_mask: NDArray[np.bool_],
    intercept_per100: float,
    off_effects: EffectsInput,
    def_effects: EffectsInput,
) -> NDArray[np.float64]:
    """Possession predictions (pp100) for ``row_mask`` rows, in panel row order."""
    off_arr, def_arr, _ = _aligned_arrays(panel, off_effects, def_effects)
    if not np.any(row_mask):
        return np.zeros(0, dtype=np.float64)
    design, rows = _subdesign(panel, row_mask)
    return predict_effects(float(intercept_per100), np.concatenate([off_arr, def_arr]), design)


@dataclass(frozen=True)
class UniformAnchorResult:
    """#41-uniform-anchor-style fit: anchor effects plus a residual RAPM fit.

    Penalty is ``UNIFORM_ANCHOR_RIDGE`` (8000) on both sides, mirroring
    ``actual_impact.RIDGE`` and its ``uniform_anchor`` candidate. Effects are
    raw (uncentered anchor + residual); predictions are level-preserved.
    """

    intercept_per100: float
    off_effects_per100: tuple[float, ...]
    def_effects_per100: tuple[float, ...]
    n_train_possessions: int
    ridge: float
    sigma2: float


def uniform_anchor_fit(
    panel: PossessionPanel,
    row_mask: NDArray[np.bool_],
    anchor_off: EffectsInput = None,
    anchor_def: EffectsInput = None,
    *,
    ridge: float = UNIFORM_ANCHOR_RIDGE,
) -> UniformAnchorResult:
    """Fit residual RAPM on ``y - anchor_offset`` with a uniform ridge."""
    _require_regular(panel, row_mask, "uniform anchor fit")
    if ridge <= 0:
        raise ValueError("uniform anchor ridge must be positive")
    rows = np.flatnonzero(row_mask)
    if len(rows) == 0:
        raise ValueError("uniform anchor fit requires at least one possession")
    anchor_off_arr, anchor_def_arr, _ = _aligned_arrays(panel, anchor_off, anchor_def)
    design, rows = _subdesign(panel, row_mask)
    y = panel.y_pp100[rows]
    anchor_offset = np.asarray(
        design[:, 1:] @ np.concatenate([anchor_off_arr, anchor_def_arr])
    ).ravel()
    intercept, resid = fit_effects(
        design,
        panel.player_ids,
        y - anchor_offset,
        LuckConfig(offense_ridge=float(ridge), defense_ridge=float(ridge)),
    )
    n = len(panel.player_ids)
    pred = predict_effects(intercept, resid, design) + anchor_offset
    return UniformAnchorResult(
        intercept_per100=float(intercept),
        off_effects_per100=tuple(float(v) for v in (anchor_off_arr + resid[:n])),
        def_effects_per100=tuple(float(v) for v in (anchor_def_arr + resid[n:])),
        n_train_possessions=int(len(rows)),
        ridge=float(ridge),
        sigma2=float(np.mean((y - pred) ** 2)),
    )


def heldout_within_period(
    panel: PossessionPanel,
    train_mask: NDArray[np.bool_],
    test_mask: NDArray[np.bool_],
    prior_off: EffectsInput = None,
    prior_def: EffectsInput = None,
    anchor_off: EffectsInput = None,
    anchor_def: EffectsInput = None,
    *,
    config: DescriptiveConfig | None = None,
    bootstrap_draws: int | None = None,
) -> dict[str, Any]:
    """Within-period chronological held-out: fit first split, grade on the rest.

    Both arms fit only on ``train_mask`` and are graded on identical
    ``test_mask`` possessions: (a) descriptive prior-centered RAPM at the
    configured prior strength, (b) the #41 uniform anchor (anchor effects +
    residual RAPM at ridge 8000/8000), and diagnostically (c) anchor-only.
    Train dates must strictly precede test dates. This is labelled
    ``within_period_held_out_not_prospective``: the period and split were
    selected retrospectively, so it is not a prospective claim.
    """
    cfg = config or DescriptiveConfig()
    _require_regular(panel, train_mask, "held-out train")
    _require_regular(panel, test_mask, "held-out test")
    if np.any(train_mask & test_mask):
        raise ValueError("train and test masks must be disjoint")
    train_rows = np.flatnonzero(train_mask)
    test_rows = np.flatnonzero(test_mask)
    if len(train_rows) == 0 or len(test_rows) == 0:
        raise ValueError("train and test masks must both be nonempty")
    train_max = int(np.max(panel.known_ord[train_rows]))
    test_min = int(np.min(panel.known_ord[test_rows]))
    if not train_max < test_min:
        raise ValueError("within-period held-out requires train dates strictly before test dates")
    prior_off_arr, prior_def_arr, _ = _aligned_arrays(panel, prior_off, prior_def)
    anchor_off_arr, anchor_def_arr, _ = _aligned_arrays(panel, anchor_off, anchor_def)
    # Descriptive arm (prior-centered, configured strength).
    core = _fit_core(panel, train_mask, prior_off_arr, prior_def_arr, cfg)
    design_test, test_rows2 = _subdesign(panel, test_mask)
    y_test = panel.y_pp100[test_rows2]
    pred_desc = predict_effects(
        core.intercept_centered,
        np.concatenate([core.off_centered, core.def_centered]),
        design_test,
    )
    # Uniform anchor arm.
    anchor_fit = uniform_anchor_fit(
        panel, train_mask, anchor_off_arr, anchor_def_arr, ridge=cfg.uniform_anchor_ridge
    )
    pred_uniform = predict_with_effects(
        panel,
        test_mask,
        anchor_fit.intercept_per100,
        np.asarray(anchor_fit.off_effects_per100),
        np.asarray(anchor_fit.def_effects_per100),
    )
    # Anchor-only diagnostic (train mean residual as intercept).
    design_train, train_rows2 = _subdesign(panel, train_mask)
    y_train = panel.y_pp100[train_rows2]
    anchor_offset_train = np.asarray(
        design_train[:, 1:] @ np.concatenate([anchor_off_arr, anchor_def_arr])
    ).ravel()
    anchor_intercept_only = float(np.mean(y_train - anchor_offset_train))
    anchor_offset_test = np.asarray(
        design_test[:, 1:] @ np.concatenate([anchor_off_arr, anchor_def_arr])
    ).ravel()
    pred_anchor_only = anchor_intercept_only + anchor_offset_test
    preds = {
        "descriptive": np.asarray(pred_desc, dtype=np.float64),
        "uniform_anchor": np.asarray(pred_uniform, dtype=np.float64),
        "anchor_only_diagnostic": np.asarray(pred_anchor_only, dtype=np.float64),
    }
    week_codes = np.array(
        [monday_week_ord(int(o)) for o in panel.known_ord[test_rows2]], dtype=np.int64
    )
    draws = int(bootstrap_draws) if bootstrap_draws is not None else int(cfg.bootstrap_draws)
    contrast = paired_contrast(
        y_test,
        preds["descriptive"],
        preds["uniform_anchor"],
        week_codes,
        game_codes=panel.game_code[test_rows2].astype(np.int64),
        draws=draws,
        seed=int(cfg.bootstrap_seed),
    )
    return {
        "label": "within_period_held_out_not_prospective",
        "split_type": "within_period_held_out_not_prospective",
        "train_n": int(len(train_rows2)),
        "test_n": int(len(test_rows2)),
        "train_max_known_day": date.fromordinal(train_max).isoformat(),
        "test_min_known_day": date.fromordinal(test_min).isoformat(),
        "prior_strength_scale": float(cfg.prior_strength_scale),
        "descriptive_ridges_effective": [
            float(cfg.offense_ridge_effective),
            float(cfg.defense_ridge_effective),
        ],
        "uniform_anchor_ridge": float(cfg.uniform_anchor_ridge),
        "arms": {name: arm_metrics(y_test, pred) for name, pred in preds.items()},
        "contrast_descriptive_minus_uniform_anchor": contrast,
        "anchor_definition": (
            "caller-supplied anchor effects (CLI: frozen season-start prior "
            "plus a pre-period residual fit at 8000/8000); uniform arm adds a "
            "train-window residual RAPM at 8000/8000, mirroring "
            "actual_impact heldout_predictions uniform_anchor on identical "
            "panel possessions (no context columns: the #548 panel has none)"
        ),
    }


# --- prior sensitivity --------------------------------------------------------------


@dataclass(frozen=True)
class PriorSensitivityResult:
    scales: tuple[float, ...]
    reference_scale: float
    top_n: int
    summaries: tuple[dict[str, Any], ...]
    values_by_scale: dict[float, tuple[Any, ...]]


def prior_sensitivity(
    panel: PossessionPanel,
    row_mask: NDArray[np.bool_],
    prior_off: EffectsInput = None,
    prior_def: EffectsInput = None,
    *,
    scales: Sequence[float] = PRIOR_STRENGTH_GRID,
    config: DescriptiveConfig | None = None,
    mode: str = MODE_RETRO,
    season_start_year: int | None = None,
    origin_date: date | None = None,
    window_start: date | None = None,
    window_end_requested: date | None = None,
    universe_ids: Sequence[int] | None = None,
    minutes_by_player: Mapping[int, float] | None = None,
    include_team_ids: bool = False,
) -> PriorSensitivityResult:
    """Refit the same window at each prior-strength scale in ``scales``.

    Reports shrinkage summaries per scale and Spearman stability of
    cumulative-vs-league-average rankings versus the reference scale
    (1.0 if present, else the first scale), over all exposed players and
    over the reference scale's top-N set.

    Season-to-date mode (``MODE_STD``) is clock-enforced: ``origin_date``
    is required, the fit mask is derived internally exactly as in
    :func:`descriptive_season_to_date` (regular, current season,
    ``known_day < origin_date``), and a supplied ``row_mask`` extending
    beyond that mask is rejected outright — a retrospective window can
    never be relabelled season-to-date through this entry point.
    """
    if mode not in (MODE_STD, MODE_RETRO):
        raise ValueError(f"unknown descriptive mode {mode!r}")
    scale_list = tuple(float(s) for s in scales)
    if not scale_list or any(s <= 0 for s in scale_list):
        raise ValueError("prior strength scales must be positive")
    base_cfg = config or DescriptiveConfig()
    _require_regular(panel, row_mask, "prior sensitivity fit")
    if mode == MODE_STD:
        if origin_date is None:
            raise ValueError(
                "prior_sensitivity in season-to-date mode requires origin_date: "
                "without an origin the as-of clock cannot be enforced"
            )
        season_derived = (
            int(season_start_year)
            if season_start_year is not None
            else _season_of_date(origin_date)
        )
        std_mask = (
            panel.regular
            & (panel.season == season_derived)
            & (panel.known_ord < origin_date.toordinal())
        )
        if np.any(row_mask & ~std_mask):
            raise ValueError(
                "season-to-date prior sensitivity row_mask extends beyond the "
                f"as-of window (regular, season {season_derived}, known_day < "
                f"{origin_date.isoformat()}): refusing to label post-origin "
                "possessions as season-to-date"
            )
        if window_end_requested is not None and not window_end_requested < origin_date:
            raise ValueError(
                "season-to-date prior sensitivity window_end_requested must be "
                f"strictly before origin_date {origin_date.isoformat()}"
            )
        row_mask = std_mask
        season_start_year = season_derived
        if window_start is None:
            season_regular = panel.regular & (panel.season == season_derived)
            window_start = (
                date.fromordinal(int(np.min(panel.known_ord[season_regular])))
                if np.any(season_regular)
                else origin_date
            )
    rows = np.flatnonzero(row_mask)
    if window_start is None:
        window_start = (
            date.fromordinal(int(np.min(panel.known_ord[rows]))) if len(rows) else date(2000, 1, 1)
        )
    if season_start_year is None:
        season_start_year = (
            int(panel.season[rows[0]]) if len(rows) else _season_of_date(window_start)
        )
    values_by_scale: dict[float, tuple[Any, ...]] = {}
    cores: dict[float, _FitCore] = {}
    for scale in scale_list:
        cfg_s = replace(base_cfg, prior_strength_scale=float(scale))
        built = _run_fit(
            panel,
            row_mask,
            prior_off,
            prior_def,
            mode=mode,
            season_start_year=int(season_start_year),
            origin_date=origin_date,
            window_start=window_start,
            window_end_requested=window_end_requested,
            config=cfg_s,
            universe_ids=universe_ids,
            minutes_by_player=minutes_by_player,
            include_team_ids=include_team_ids,
        )
        values_by_scale[float(scale)] = built.values
        cores[float(scale)] = built.core
    reference = 1.0 if 1.0 in values_by_scale else float(scale_list[0])
    top_n = int(base_cfg.sensitivity_top_n)

    def cum_map(vals: tuple[Any, ...]) -> dict[int, float]:
        return {
            int(v.player_id): float(v.cumulative_total_vs_league_average_points)
            for v in vals
            if v.exposure_off_possessions > 0 or v.exposure_def_possessions > 0
        }

    ref_cum = cum_map(values_by_scale[reference])
    ref_top = [pid for pid, _ in sorted(ref_cum.items(), key=lambda kv: (-kv[1], kv[0]))[:top_n]]
    summaries: list[dict[str, Any]] = []
    for scale in scale_list:
        vals = values_by_scale[float(scale)]
        core = cores[float(scale)]
        exposed_vals = [
            v for v in vals if v.exposure_off_possessions > 0 or v.exposure_def_possessions > 0
        ]
        cum_s = cum_map(vals)
        common = sorted(set(ref_cum) & set(cum_s))
        spear_full = (
            spearman_rank_correlation([ref_cum[p] for p in common], [cum_s[p] for p in common])
            if len(common) >= 2
            else None
        )
        top_common = [p for p in ref_top if p in cum_s]
        spear_top = (
            spearman_rank_correlation(
                [ref_cum[p] for p in top_common], [cum_s[p] for p in top_common]
            )
            if len(top_common) >= 2
            else None
        )
        scale_top = {
            pid for pid, _ in sorted(cum_s.items(), key=lambda kv: (-kv[1], kv[0]))[:top_n]
        }
        if exposed_vals:
            rms_resid_off = float(
                np.sqrt(
                    np.mean(np.array([float(v.residual_off_per100) for v in exposed_vals]) ** 2)
                )
            )
            rms_resid_def = float(
                np.sqrt(
                    np.mean(np.array([float(v.residual_def_per100) for v in exposed_vals]) ** 2)
                )
            )
            abs_net = np.array([abs(float(v.net_per100)) for v in exposed_vals])
            mean_abs_net = float(np.mean(abs_net))
            max_abs_net = float(np.max(abs_net))
        else:
            rms_resid_off = rms_resid_def = mean_abs_net = max_abs_net = 0.0
        summaries.append(
            {
                "prior_strength_scale": float(scale),
                "offense_ridge_effective": float(base_cfg.offense_ridge * scale),
                "defense_ridge_effective": float(base_cfg.defense_ridge * scale),
                "n_exposed_players": int(len(exposed_vals)),
                "rms_residual_off_per100_exposed": rms_resid_off,
                "rms_residual_def_per100_exposed": rms_resid_def,
                "mean_abs_net_per100_exposed": mean_abs_net,
                "max_abs_net_per100_exposed": max_abs_net,
                "spearman_cumulative_vs_reference_full_exposed": spear_full,
                "spearman_cumulative_vs_reference_top_n": spear_top,
                "top_n_overlap_with_reference": int(len(scale_top & set(ref_top))),
                "reference_scale": float(reference),
                "top_n": int(top_n),
                "sigma2": float(core.sigma2),
                "intercept_centered_per100": float(core.intercept_centered),
            }
        )
    return PriorSensitivityResult(
        scales=scale_list,
        reference_scale=float(reference),
        top_n=top_n,
        summaries=tuple(summaries),
        values_by_scale=values_by_scale,
    )


# --- CLI (real pinned data; refuse overwrite; evidence outside the repo) -----------


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _fmt(value: float | None) -> float | str:
    return "" if value is None else round(float(value), 6)


VALUE_FIELDNAMES: list[str] = [
    "player_id",
    "mode",
    "retrospective",
    "evidence_label",
    "season_start_year",
    "origin_date",
    "window_start_date",
    "window_end_date_inclusive",
    "off_per100",
    "def_per100",
    "net_per100",
    "o_impact",
    "d_impact",
    "total_impact",
    "prior_off_per100",
    "prior_def_per100",
    "residual_off_per100",
    "residual_def_per100",
    "uncertainty_off_per100",
    "uncertainty_def_per100",
    "uncertainty_net_per100",
    "collinearity_off",
    "collinearity_def",
    "exposure_off_possessions",
    "exposure_def_possessions",
    "exposure_minutes",
    "minutes_status",
    "cumulative_off_vs_league_average_points",
    "cumulative_def_vs_league_average_points",
    "cumulative_total_vs_league_average_points",
    "cumulative_off_vs_replacement_points",
    "cumulative_def_vs_replacement_points",
    "cumulative_total_vs_replacement_points",
    "baseline_id",
    "replacement_baseline_id",
    "scoring_intercept_per100",
    "prior_strength_scale",
    "offense_ridge_effective",
    "defense_ridge_effective",
    "exposure_status",
    "prior_status",
    "team_ids_in_window",
]


def _value_row(value: Any) -> dict[str, Any]:
    is_retro = isinstance(value, RetrospectiveValue)
    return {
        "player_id": value.player_id,
        "mode": value.mode,
        "retrospective": bool(value.retrospective),
        "evidence_label": EVIDENCE_LABEL_RETRO if is_retro else EVIDENCE_LABEL_STD,
        "season_start_year": int(value.season_start_year),
        "origin_date": value.origin_date.isoformat() if value.origin_date else "",
        "window_start_date": value.window_start_date.isoformat(),
        "window_end_date_inclusive": (
            value.window_end_date_inclusive.isoformat() if value.window_end_date_inclusive else ""
        ),
        "off_per100": _fmt(value.off_per100),
        "def_per100": _fmt(value.def_per100),
        "net_per100": _fmt(value.net_per100),
        "o_impact": _fmt(value.off_per100),
        "d_impact": _fmt(value.def_per100),
        "total_impact": _fmt(value.net_per100),
        "prior_off_per100": _fmt(value.prior_off_per100),
        "prior_def_per100": _fmt(value.prior_def_per100),
        "residual_off_per100": _fmt(value.residual_off_per100),
        "residual_def_per100": _fmt(value.residual_def_per100),
        "uncertainty_off_per100": _fmt(value.uncertainty_off_per100),
        "uncertainty_def_per100": _fmt(value.uncertainty_def_per100),
        "uncertainty_net_per100": _fmt(value.uncertainty_net_per100),
        "collinearity_off": _fmt(value.collinearity_off),
        "collinearity_def": _fmt(value.collinearity_def),
        "exposure_off_possessions": _fmt(value.exposure_off_possessions),
        "exposure_def_possessions": _fmt(value.exposure_def_possessions),
        "exposure_minutes": _fmt(value.exposure_minutes),
        "minutes_status": value.minutes_status,
        "cumulative_off_vs_league_average_points": _fmt(
            value.cumulative_off_vs_league_average_points
        ),
        "cumulative_def_vs_league_average_points": _fmt(
            value.cumulative_def_vs_league_average_points
        ),
        "cumulative_total_vs_league_average_points": _fmt(
            value.cumulative_total_vs_league_average_points
        ),
        "cumulative_off_vs_replacement_points": _fmt(value.cumulative_off_vs_replacement_points),
        "cumulative_def_vs_replacement_points": _fmt(value.cumulative_def_vs_replacement_points),
        "cumulative_total_vs_replacement_points": _fmt(
            value.cumulative_total_vs_replacement_points
        ),
        "baseline_id": value.baseline_id,
        "replacement_baseline_id": value.replacement_baseline_id,
        "scoring_intercept_per100": _fmt(value.scoring_intercept_per100),
        "prior_strength_scale": _fmt(value.prior_strength_scale),
        "offense_ridge_effective": _fmt(value.offense_ridge_effective),
        "defense_ridge_effective": _fmt(value.defense_ridge_effective),
        "exposure_status": value.exposure_status,
        "prior_status": value.prior_status,
        "team_ids_in_window": ";".join(value.team_ids_in_window),
    }


def _team_asdict(team: Any) -> dict[str, Any]:
    return {
        "team_id": team.team_id,
        "mode": team.mode,
        "season_start_year": int(team.season_start_year),
        "origin_date": team.origin_date.isoformat() if team.origin_date else None,
        "window_start_date": team.window_start_date.isoformat(),
        "window_end_date_inclusive": (
            team.window_end_date_inclusive.isoformat() if team.window_end_date_inclusive else None
        ),
        "actual_net_points_vs_baseline": float(team.actual_net_points_vs_baseline),
        "allocated_player_points": float(team.allocated_player_points),
        "opponent_context_points": float(team.opponent_context_points),
        "model_residual_points": float(team.model_residual_points),
        "unallocated_points": float(team.unallocated_points),
        "n_offensive_possessions": int(team.n_offensive_possessions),
        "n_defensive_possessions": int(team.n_defensive_possessions),
        "check_mismatch_points": float(team.check_mismatch_points),
    }


def _value_asdict(value: Any) -> dict[str, Any]:
    row = _value_row(value)
    # JSON-friendly: dates as strings already in row; unwrap rounded floats fine.
    return {k: (float(v) if isinstance(v, float) else v) for k, v in row.items()}


def run_evidence(
    data_root: Path,
    split_root: Path,
    values_output: Path,
    *,
    season: int = 2023,
    bootstrap_draws: int = BOOTSTRAP_DRAWS,
    prior_strength_scale: float = 1.0,
) -> dict[str, Any]:
    """Bounded pinned replay for one eval season. Writes values CSV (exclusive).

    Prior construction reuses #548 APIs for the single fold whose
    ``eval_season == season``: prior-fit seasons are that fold's
    ``prior_seasons`` (skill snapshots at each training season start paired
    with that season's zero-prior RAPM targets), and the descriptive prior
    center is the #548 prior state frozen at the eval season's first regular
    game date (candidate-arm skills, ``selection_map=None`` as in #548's own
    prior-fit examples). Minutes come from the pinned box appearances in the
    same window. Function-local imports keep the core module import graph
    free of data loaders (FS-free import).
    """
    from bil.models.m12_impact import (
        ImpactConfig,
        WalkSkillProvider,
        build_prior_examples,
        default_folds,
        feature_matrix,
        fit_season_targets,
        fit_separate_priors,
        load_possession_panel,
        prior_predict,
    )
    from bil.models.m12_skills import (
        SkillsConfig,
        fit_params,
        load_ages,
        load_player_games,
    )

    started = time.perf_counter()
    folds = default_folds()
    fold = next((f for f in folds if int(f.eval_season) == int(season)), None)
    if fold is None:
        raise ValueError(
            f"season {season} has no #548 fold; supported eval seasons: "
            f"{[int(f.eval_season) for f in folds]}"
        )
    cfg548 = ImpactConfig(bootstrap_draws=int(bootstrap_draws))
    skills_cfg = SkillsConfig()
    load_seasons = tuple(range(skills_cfg.history_start_season, int(season) + 1))
    rows, load_info = load_player_games(data_root, load_seasons)
    ages, age_info = load_ages(data_root)
    fit = fit_params(rows, ages=ages, config=skills_cfg)
    panel_seasons = sorted(
        set(fold.prior_seasons)
        | set(range(int(fold.residual_start_season), int(season)))
        | {int(season)}
    )
    panel, panel_audits = load_possession_panel(data_root, split_root, tuple(panel_seasons))
    targets_by_season = {
        int(s): fit_season_targets(panel, int(s), cfg548) for s in fold.prior_seasons
    }
    examples_provider = WalkSkillProvider(
        rows,
        fit.params,
        ages=ages,
        age_factors=fit.age_factors,
        selection_map=None,
        config=skills_cfg,
    )
    all_examples = build_prior_examples(
        panel, examples_provider, targets_by_season, tuple(fold.prior_seasons)
    )
    del examples_provider
    prior_fit = fit_separate_priors(all_examples, cfg548)
    season_regular = panel.regular & (panel.season == int(season))
    if not np.any(season_regular):
        raise ValueError(f"no regular possessions in descriptive season {season}")
    season_first_ord = int(np.min(panel.known_ord[season_regular]))
    season_last_ord = int(np.max(panel.known_ord[season_regular]))
    season_start = date.fromordinal(season_first_ord)
    season_end = date.fromordinal(season_last_ord)
    start_provider = WalkSkillProvider(
        rows,
        fit.params,
        ages=ages,
        age_factors=fit.age_factors,
        selection_map=None,
        config=skills_cfg,
    )
    start_feats = [start_provider.features(str(pid), season_start) for pid in panel.player_ids]
    del start_provider
    prior_off_raw, prior_def_raw = prior_predict(prior_fit, feature_matrix(start_feats))
    cfg = DescriptiveConfig(
        prior_strength_scale=float(prior_strength_scale),
        prior_variance_off=float(prior_fit.off_training_mse),
        prior_variance_def=float(prior_fit.def_training_mse),
        bootstrap_draws=int(bootstrap_draws),
    )

    # Minutes (box appearances) accumulated by player over the eval season.
    minutes_events: dict[int, list[tuple[int, float]]] = {}
    for row in rows:
        appearance = row.appearance
        try:
            pid_int = int(str(appearance.player_id))
        except ValueError:
            continue
        minutes_events.setdefault(pid_int, []).append(
            (int(appearance.game_date.toordinal()), float(appearance.minutes_ms) / 60000.0)
        )
    for pid_int in minutes_events:
        minutes_events[pid_int].sort()
    minutes_ords: dict[int, list[int]] = {}
    minutes_cum: dict[int, list[float]] = {}
    for pid_int, events in minutes_events.items():
        minutes_ords[pid_int] = [e[0] for e in events]
        running: list[float] = []
        total = 0.0
        for _, mins in events:
            total += mins
            running.append(total)
        minutes_cum[pid_int] = running

    def minutes_between(pid: int, start_ord: int, end_exclusive_ord: int) -> float:
        ords = minutes_ords.get(pid)
        if not ords:
            return 0.0
        lo = bisect.bisect_left(ords, start_ord)
        hi = bisect.bisect_left(ords, end_exclusive_ord)
        if hi <= lo:
            return 0.0
        cum = minutes_cum[pid]
        before = cum[lo - 1] if lo > 0 else 0.0
        return float(cum[hi - 1] - before)

    def minutes_map(
        start_ord: int, end_exclusive_ord: int, player_ids: Sequence[int]
    ) -> dict[int, float]:
        return {
            int(pid): minutes_between(int(pid), start_ord, end_exclusive_ord) for pid in player_ids
        }

    # Full-season retrospective (completed period).
    retro = retrospective_completed_period(
        panel,
        season_start,
        season_end,
        prior_off_raw,
        prior_def_raw,
        config=cfg,
        minutes_by_player=minutes_map(season_first_ord, season_last_ord + 1, panel.player_ids),
        include_team_ids=True,
    )
    season_mask = season_regular
    # Prior sensitivity on the full season.
    sensitivity = prior_sensitivity(
        panel,
        season_mask,
        prior_off_raw,
        prior_def_raw,
        scales=PRIOR_STRENGTH_GRID,
        config=cfg,
        mode=MODE_RETRO,
        season_start_year=int(season),
        window_start=season_start,
        window_end_requested=season_end,
        minutes_by_player=minutes_map(season_first_ord, season_last_ord + 1, panel.player_ids),
    )
    # #41-style preseason anchor for the held-out comparison: frozen prior
    # plus a residual fit on the fold's pre-eval window (residual_start..season-1)
    # at the uniform 8000/8000 penalty.
    anchor_mask = (
        panel.regular
        & (panel.season >= int(fold.residual_start_season))
        & (panel.season < int(season))
        & (panel.known_ord < season_first_ord)
    )
    if np.any(anchor_mask):
        anchor_fit = uniform_anchor_fit(
            panel, anchor_mask, prior_off_raw, prior_def_raw, ridge=UNIFORM_ANCHOR_RIDGE
        )
        anchor_off = np.asarray(anchor_fit.off_effects_per100)
        anchor_def = np.asarray(anchor_fit.def_effects_per100)
        anchor_note = (
            f"preseason anchor = season-start #548 prior plus residual RAPM "
            f"fit on regular possessions in seasons "
            f"{fold.residual_start_season}..{season - 1} before {season_start} "
            f"at ridge {UNIFORM_ANCHOR_RIDGE}/{UNIFORM_ANCHOR_RIDGE} "
            f"(n={anchor_fit.n_train_possessions})"
        )
    else:
        anchor_off = np.array(prior_off_raw, dtype=np.float64)
        anchor_def = np.array(prior_def_raw, dtype=np.float64)
        anchor_note = "no pre-eval window in panel; anchor = season-start prior only"
    # Held-out within period: chronological split at the possession median date.
    season_rows = np.flatnonzero(season_mask)
    uniq_dates, date_counts = np.unique(panel.known_ord[season_rows], return_counts=True)
    cumulative = np.cumsum(date_counts)
    split_pos = int(np.searchsorted(cumulative, cumulative[-1] / 2.0, side="left"))
    split_pos = min(max(split_pos, 0), len(uniq_dates) - 1)
    split_ord = int(uniq_dates[split_pos])
    train_mask = season_mask & (panel.known_ord < split_ord)
    test_mask = season_mask & (panel.known_ord >= split_ord)
    heldout = heldout_within_period(
        panel,
        train_mask,
        test_mask,
        prior_off_raw,
        prior_def_raw,
        anchor_off,
        anchor_def,
        config=cfg,
    )
    heldout["anchor_construction"] = anchor_note
    heldout["split_ord"] = split_ord

    # Season-to-date weekly origins (first regular game date of each Eastern week).
    week_ords_season = np.array(
        [monday_week_ord(int(o)) for o in panel.known_ord[season_rows]], dtype=np.int64
    )
    std_origins: list[int] = []
    for week_ord in sorted(set(week_ords_season.tolist())):
        week_rows = season_rows[week_ords_season == week_ord]
        std_origins.append(int(np.min(panel.known_ord[week_rows])))
    std_fits: list[SeasonToDateFit] = []
    for origin_ord in std_origins:
        origin = date.fromordinal(origin_ord)
        std_fits.append(
            descriptive_season_to_date(
                panel,
                origin,
                prior_off_raw,
                prior_def_raw,
                season_start_year=int(season),
                config=cfg,
                minutes_by_player=minutes_map(season_first_ord, origin_ord, panel.player_ids),
            )
        )

    # Monthly retrospective fits (for the worked examples).
    month_keys: list[tuple[int, int]] = []
    for ord_day in sorted(set(panel.known_ord[season_rows].tolist())):
        d = date.fromordinal(int(ord_day))
        key = (d.year, d.month)
        if key not in month_keys:
            month_keys.append(key)
    month_fits: dict[tuple[int, int], RetrospectiveFit] = {}
    std_before_by_month: dict[tuple[int, int], dict[int, DescriptiveValue]] = {}
    month_bounds: dict[tuple[int, int], tuple[date, date]] = {}
    for key in month_keys:
        first = date(key[0], key[1], 1)
        next_month = date(key[0] + (1 if key[1] == 12 else 0), 1 if key[1] == 12 else key[1] + 1, 1)
        last = date.fromordinal(next_month.toordinal() - 1)
        month_bounds[key] = (first, last)
        month_fits[key] = retrospective_completed_period(
            panel,
            first,
            last,
            prior_off_raw,
            prior_def_raw,
            config=cfg,
            minutes_by_player=minutes_map(
                first.toordinal(), last.toordinal() + 1, panel.player_ids
            ),
        )
        std_before_fit = descriptive_season_to_date(
            panel,
            first,
            prior_off_raw,
            prior_def_raw,
            season_start_year=int(season),
            config=cfg,
            minutes_by_player=minutes_map(season_first_ord, first.toordinal(), panel.player_ids),
        )
        std_before_by_month[key] = {int(v.player_id): v for v in std_before_fit.values}

    # Worked example 1: hot stretch = largest descriptive-minus-predictive gap.
    # Predictive proxy = season-to-date descriptive net just before the month
    # (prior + earlier-season on-court evidence), falling back to the frozen
    # prior components when the player has no STD value yet. Minimum exposure:
    # >=500 side possessions in the month, >0 on each side.
    hot_candidates: list[dict[str, Any]] = []
    for key in month_keys:
        retro_values = {int(v.player_id): v for v in month_fits[key].values}
        std_before = std_before_by_month[key]
        for pid, rv in retro_values.items():
            total_exp = rv.exposure_off_possessions + rv.exposure_def_possessions
            if (
                total_exp < 500
                or rv.exposure_off_possessions <= 0
                or rv.exposure_def_possessions <= 0
            ):
                continue
            sv = std_before.get(pid)
            if sv is not None:
                predictive_net = float(sv.net_per100)
                predictive_source = "season_to_date_descriptive_before_month"
                predictive_off = float(sv.off_per100)
                predictive_def = float(sv.def_per100)
            else:
                predictive_off = float(rv.prior_off_per100)
                predictive_def = float(rv.prior_def_per100)
                predictive_net = float(predictive_off + predictive_def)
                predictive_source = "frozen_season_start_prior_components"
            hot_candidates.append(
                {
                    "player_id": str(pid),
                    "window_start_date": month_bounds[key][0].isoformat(),
                    "window_end_date_inclusive": month_bounds[key][1].isoformat(),
                    "retrospective_off_per100": float(rv.off_per100),
                    "retrospective_def_per100": float(rv.def_per100),
                    "retrospective_net_per100": float(rv.net_per100),
                    "predictive_off_per100": predictive_off,
                    "predictive_def_per100": predictive_def,
                    "predictive_net_per100": predictive_net,
                    "predictive_source": predictive_source,
                    "prior_off_per100_centered_in_retro_fit": float(rv.prior_off_per100),
                    "prior_def_per100_centered_in_retro_fit": float(rv.prior_def_per100),
                    "descriptive_minus_predictive_net_per100": float(
                        rv.net_per100 - predictive_net
                    ),
                    "exposure_off_possessions": float(rv.exposure_off_possessions),
                    "exposure_def_possessions": float(rv.exposure_def_possessions),
                    "exposure_total_side_possessions": float(total_exp),
                    "cumulative_total_vs_league_average_points": float(
                        rv.cumulative_total_vs_league_average_points
                    ),
                    "cumulative_total_vs_replacement_points": float(
                        rv.cumulative_total_vs_replacement_points
                    ),
                    "team_ids_in_month_window_note": (
                        "monthly retro fits do not carry team ids; see full-season "
                        "retrospective record for this player"
                    ),
                }
            )
    hot_candidates.sort(
        key=lambda r: (-float(r["descriptive_minus_predictive_net_per100"]), str(r["player_id"]))
    )
    hot_example: dict[str, Any] | None = dict(hot_candidates[0]) if hot_candidates else None
    if hot_example is not None:
        full_rec = next((v for v in retro.values if v.player_id == hot_example["player_id"]), None)
        hot_example["full_season_retrospective"] = (
            _value_asdict(full_rec) if full_rec is not None else None
        )
        hot_example["selection_rule"] = (
            "among player-calendar-months in the eval season with >=500 total "
            "side possessions and >0 on each side, largest (retrospective month "
            "net - predictive net), predictive = STD descriptive just before "
            "the month or frozen prior components if none; tie-break player_id"
        )
        hot_example["n_candidate_player_months"] = int(len(hot_candidates))
        hot_example["top5_candidates"] = [dict(c) for c in hot_candidates[:5]]

    # Worked example 2: injury absence = season-exposed player with a zero-
    # exposure calendar month flanked by playing months.
    exposure_by_month: dict[int, dict[tuple[int, int], float]] = {}
    for key in month_keys:
        for v in month_fits[key].values:
            exposure_by_month.setdefault(int(v.player_id), {})[key] = float(
                v.exposure_off_possessions + v.exposure_def_possessions
            )
    absence_candidates: list[dict[str, Any]] = []
    full_by_player = {int(v.player_id): v for v in retro.values}
    for pid, full_v in full_by_player.items():
        season_total_exp = float(full_v.exposure_off_possessions + full_v.exposure_def_possessions)
        if season_total_exp < 1000:
            continue
        exp_map = exposure_by_month.get(pid, {})
        for idx, key in enumerate(month_keys):
            if exp_map.get(key, 0.0) > 0:
                continue
            before = any(exp_map.get(k, 0.0) > 0 for k in month_keys[:idx])
            after = any(exp_map.get(k, 0.0) > 0 for k in month_keys[idx + 1 :])
            if before and after:
                absence_candidates.append(
                    {
                        "player_id": str(pid),
                        "absent_month": f"{key[0]:04d}-{key[1]:02d}",
                        "season_total_side_possessions": season_total_exp,
                        "full_season_cumulative_total_vs_league_average_points": float(
                            full_v.cumulative_total_vs_league_average_points
                        ),
                    }
                )
                break
    absence_candidates.sort(
        key=lambda r: (
            -float(r["full_season_cumulative_total_vs_league_average_points"]),
            str(r["player_id"]),
        )
    )
    absence_example: dict[str, Any] | None = None
    if absence_candidates:
        chosen = absence_candidates[0]
        pid = int(chosen["player_id"])
        key = next(k for k in month_keys if f"{k[0]:04d}-{k[1]:02d}" == chosen["absent_month"])
        first, last = month_bounds[key]
        universe = [int(v.player_id) for v in retro.values]
        absent_retro = retrospective_completed_period(
            panel,
            first,
            last,
            prior_off_raw,
            prior_def_raw,
            config=cfg,
            universe_ids=universe,
            minutes_by_player=minutes_map(
                first.toordinal(), last.toordinal() + 1, panel.player_ids
            ),
        )
        absent_rec = next(v for v in absent_retro.values if int(v.player_id) == pid)
        std_before_rec = std_before_by_month[key].get(pid)
        full_rec = full_by_player[pid]
        absence_example = {
            "selection_rule": (
                "among players with >=1000 season side possessions, those with "
                "a calendar month of exactly 0 side possessions strictly "
                "between exposed months; choose the largest full-season "
                "cumulative points vs league average (tie-break player_id)"
            ),
            "n_candidates": int(len(absence_candidates)),
            "top5_candidates": [dict(c) for c in absence_candidates[:5]],
            "player_id": str(pid),
            "absent_month": chosen["absent_month"],
            "window_start_date": first.isoformat(),
            "window_end_date_inclusive": last.isoformat(),
            "retrospective_month_record": _value_asdict(absent_rec),
            "season_to_date_before_absent_month": (
                _value_asdict(std_before_rec) if std_before_rec is not None else None
            ),
            "full_season_retrospective_record": _value_asdict(full_rec),
            "handling": (
                "In the absent month the retrospective descriptive record has "
                "0 exposures, cumulative points exactly 0.0 vs both baselines, "
                "and per-100 values equal to the frozen prior carried through "
                "the window's combined centering (raw residual 0; its centered "
                "residual component is only the common centering shift every "
                "player receives), flagged "
                "'no_exposure_in_window_prior_carried_undefined' (per-100 is "
                "undefined as a period estimate; the flag and maximal "
                "collinearity widening say so). The season-to-date value "
                "before the month and the frozen prior remain available as "
                "predictive-carried ratings: a forecasting rating persists "
                "through an absence, while descriptive value cannot accrue "
                "without possessions. The panel carries no injury witness: "
                "this is a zero-exposure month, not a verified injury."
            ),
        }

    # Write values CSV: full-season retrospective + weekly STD snapshots.
    values_output.parent.mkdir(parents=True, exist_ok=True)
    with values_output.open("x", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=VALUE_FIELDNAMES)
        writer.writeheader()
        n_rows = 0
        for retro_value in retro.values:
            writer.writerow(_value_row(retro_value))
            n_rows += 1
        for fit_std in std_fits:
            for std_value in fit_std.values:
                writer.writerow(_value_row(std_value))
                n_rows += 1
    values_sha = _sha256_file(values_output)

    recon = [_team_asdict(t) for t in retro.teams]
    max_mismatch = max((abs(float(r["check_mismatch_points"])) for r in recon), default=0.0)
    top25 = sorted(
        retro.values,
        key=lambda v: (-float(v.cumulative_total_vs_league_average_points), v.player_id),
    )[:25]
    evidence: dict[str, Any] = {
        "version": VERSION,
        "module_sha256": _sha256_file(Path(__file__)),
        "evidence_label_std": EVIDENCE_LABEL_STD,
        "evidence_label_retrospective": EVIDENCE_LABEL_RETRO,
        "evidence_note": (
            "Retrospective development replay on pinned historical artifacts "
            "for one #548 fold season. Descriptive fits use actual (raw) "
            "points only; no luck adjustment. Completed-period records are "
            "retrospective and must not enter pregame features."
        ),
        "season": int(season),
        "fold": {
            "label": fold.label,
            "eval_season": int(fold.eval_season),
            "prior_seasons": [int(s) for s in fold.prior_seasons],
            "residual_start_season": int(fold.residual_start_season),
            "exploratory": bool(fold.exploratory),
        },
        "config": {
            "offense_ridge": float(cfg.offense_ridge),
            "defense_ridge": float(cfg.defense_ridge),
            "prior_strength_scale": float(cfg.prior_strength_scale),
            "prior_strength_definition": (
                "effective ridges = base ridges * scale; larger scale penalizes "
                "residuals more, shrinking effects toward the frozen prior"
            ),
            "sensitivity_grid": [float(s) for s in PRIOR_STRENGTH_GRID],
            "uniform_anchor_ridge": float(UNIFORM_ANCHOR_RIDGE),
            "prior_variance_off": float(cfg.prior_variance_off),
            "prior_variance_def": float(cfg.prior_variance_def),
            "bootstrap_draws": int(bootstrap_draws),
            "sensitivity_top_n": int(cfg.sensitivity_top_n),
            "baseline_id": LEAGUE_AVERAGE_BASELINE_ID,
            "replacement_baseline_id": REPLACEMENT_BASELINE_ID,
            "replacement_off_per100": REPLACEMENT_OFF_PER100,
            "replacement_def_per100": REPLACEMENT_DEF_PER100,
            "replacement_total_per100": REPLACEMENT_TOTAL_PER100,
            "replacement_justification": (
                "#548 defines no replacement constant; frozen split is the "
                "repo-documented BPM/PIPM -1.7/-0.3 (total -2.0, also xPM's "
                "documented total). #41's cold prior is the SPM intercept "
                "(~ -0.38 total in the #36 rule), a league fallback, not a "
                "replacement level."
            ),
        },
        "definitions": {
            "signs": "net = off + def; positive defense favorable; intercept separate",
            "season_to_date_window": (
                "regular possessions in current season with known_day < origin; "
                "prior frozen at season start for the whole season"
            ),
            "completed_period_window": (
                "regular possessions with period_start <= known_day <= period_end, "
                "inclusive both ends"
            ),
            "cumulative_vs_league_average": (
                "cum_off = off_c * exposure_off/100; cum_def = def_c * "
                "exposure_def/100; total = cum_off + cum_def (points)"
            ),
            "cumulative_vs_replacement": (
                "cum_off = (off_c - (-1.7)) * exposure_off/100; cum_def = "
                "(def_c - (-0.3)) * exposure_def/100; total = sum (points)"
            ),
            "uncertainty_formula": UNCERTAINTY_FORMULA,
            "collinearity_formula": COLLINEARITY_FORMULA,
            "reconciliation_formula": RECONCILIATION_FORMULA,
            "target": "actual raw control points per 100 (no luck adjustment)",
        },
        "prior_construction": {
            "route": (
                "bil.models.m12_impact APIs for the matching fold: "
                "fit_season_targets (zero-prior RAPM per prior-fit season) -> "
                "build_prior_examples (season-start skill snapshots, "
                "selection_map=None candidate arm) -> fit_separate_priors; "
                "prior state frozen at eval season first regular game date "
                f"({season_start.isoformat()}) via WalkSkillProvider + prior_predict"
            ),
            "frozen_at_season_start": season_start.isoformat(),
            "selection_map": None,
            "prior_fit_diagnostics": prior_fit.diagnostics,
            "prior_n_off": int(prior_fit.n_off),
            "prior_n_def": int(prior_fit.n_def),
            "prior_training_mse_off": float(prior_fit.off_training_mse),
            "prior_training_mse_def": float(prior_fit.def_training_mse),
        },
        "anchor_construction": anchor_note,
        "inputs": {
            "player_games_seasons_loaded": [int(s) for s in load_seasons],
            "player_games": load_info,
            "ages": age_info,
            "panel_seasons": [int(s) for s in panel_seasons],
            "panel_audits": panel_audits,
        },
        "full_season_retrospective": {
            "period_start_date": season_start.isoformat(),
            "period_end_date_inclusive": season_end.isoformat(),
            "n_possessions": int(retro.n_possessions),
            "n_players_with_exposure": int(len(retro.values)),
            "scoring_intercept_per100": float(retro.scoring_intercept_per100),
            "sigma2": float(retro.sigma2),
            "c_combined_off": float(retro.c_combined_off),
            "c_combined_def": float(retro.c_combined_def),
            "prior_strength_scale": float(retro.prior_strength_scale),
            "reconciliation_excluded_possessions": int(retro.reconciliation_excluded_possessions),
            "teams": recon,
            "max_abs_reconciliation_mismatch_points": float(max_mismatch),
            "sum_actual_net_points_vs_baseline": float(
                sum(float(r["actual_net_points_vs_baseline"]) for r in recon)
            ),
            "top25_cumulative_vs_league_average": [
                {
                    "player_id": v.player_id,
                    "net_per100": float(v.net_per100),
                    "cumulative_total_vs_league_average_points": float(
                        v.cumulative_total_vs_league_average_points
                    ),
                    "cumulative_total_vs_replacement_points": float(
                        v.cumulative_total_vs_replacement_points
                    ),
                    "exposure_off_possessions": float(v.exposure_off_possessions),
                    "exposure_def_possessions": float(v.exposure_def_possessions),
                    "exposure_minutes": v.exposure_minutes,
                    "team_ids_in_window": list(v.team_ids_in_window),
                }
                for v in top25
            ],
        },
        "prior_sensitivity": {
            "scales": [float(s) for s in sensitivity.scales],
            "reference_scale": float(sensitivity.reference_scale),
            "top_n": int(sensitivity.top_n),
            "summaries": [dict(s) for s in sensitivity.summaries],
        },
        "heldout_within_period": heldout,
        "season_to_date_weekly": {
            "cadence": "first regular game date of each Eastern week in the eval season",
            "origins": [
                {
                    "origin_date": f.origin_date.isoformat(),
                    "n_possessions_before_origin_in_season": int(f.n_possessions),
                    "n_players": int(len(f.values)),
                    "scoring_intercept_per100": float(f.scoring_intercept_per100),
                    "window_end_date_inclusive": (
                        f.window_end_date_inclusive.isoformat()
                        if f.window_end_date_inclusive
                        else None
                    ),
                }
                for f in std_fits
            ],
        },
        "worked_examples": {
            "hot_shooting_stretch": hot_example,
            "injury_absence": absence_example,
        },
        "limitations": [
            "Attribution is model-dependent: prior-centered RAPM allocates "
            "joint lineup outcomes to individual effects under ridge "
            "penalties; collinear lineups widen intervals but cannot fully "
            "separate always-together players.",
            "Descriptive per-100 levels are centered by fit-window "
            "exposures, so levels are relative to that window's league "
            "average; cross-window level comparisons carry that centering.",
            "The #548 panel carries fractional possession exposures; minutes "
            "here come from pinned box appearances in the same calendar "
            "window, not possession-aligned stint durations.",
            "STD prior is frozen at season start (no daily skill refresh "
            "inside the season here); it differs from the daily-refreshed "
            "#548 predictive prior component and from #41's Oct-1 "
            "W2-residual anchor, both disclosed where used.",
            "Held-out comparison is within-period chronological grading of a "
            "retrospectively selected period/split, not a prospective claim.",
            "Regular season only; playoffs excluded from all descriptive fits.",
        ],
        "values_csv": {
            "path": str(values_output),
            "rows": int(n_rows),
            "sha256": values_sha,
            "fieldnames": VALUE_FIELDNAMES,
            "contents": (
                "full-season retrospective values plus weekly season-to-date "
                "snapshots; rows carry mode/retrospective tags and baseline ids"
            ),
        },
        "runtime_seconds": round(time.perf_counter() - started, 3),
    }
    try:
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        evidence["peak_memory_bytes"] = int(peak if sys.platform == "darwin" else peak * 1024)
    except (ValueError, OSError):
        evidence["peak_memory_bytes"] = None
    json.dumps(evidence)  # fail closed before the caller writes any JSON
    return evidence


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
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--split-root", type=Path, required=True)
    parser.add_argument(
        "--output", type=Path, required=True, help="evidence JSON (must not exist; outside repo)"
    )
    parser.add_argument(
        "--values-output",
        type=Path,
        required=True,
        help="descriptive values CSV (must not exist; outside repo)",
    )
    parser.add_argument(
        "--season", type=int, default=2023, help="eval season start year (frozen default 2023)"
    )
    parser.add_argument("--bootstrap-draws", type=int, default=BOOTSTRAP_DRAWS)
    parser.add_argument("--prior-strength-scale", type=float, default=1.0)
    args = parser.parse_args(argv)
    output: Path = args.output.resolve()
    values_output: Path = args.values_output.resolve()
    for path in (output, values_output):
        _require_outside_repo(path)
        if path.exists():
            raise FileExistsError(f"refusing to overwrite output {path}")
    if output == values_output:
        raise FileExistsError("evidence and values outputs collide")
    evidence = run_evidence(
        args.data_root.resolve(),
        args.split_root.resolve(),
        values_output,
        season=int(args.season),
        bootstrap_draws=int(args.bootstrap_draws),
        prior_strength_scale=float(args.prior_strength_scale),
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8") as handle:
        json.dump(evidence, handle, indent=2, sort_keys=True)
        handle.write("\n")
    print(
        json.dumps(
            {
                "version": evidence["version"],
                "season": evidence["season"],
                "runtime_seconds": evidence["runtime_seconds"],
                "values_rows": evidence["values_csv"]["rows"],
                "max_abs_reconciliation_mismatch_points": evidence["full_season_retrospective"][
                    "max_abs_reconciliation_mismatch_points"
                ],
                "output": str(output),
                "values_output": str(values_output),
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
