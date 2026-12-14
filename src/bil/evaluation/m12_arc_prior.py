"""Test ARC action-credit placements against the corrected #548 update (#643).

Question: does a dated ARC action signal add value beyond box information
and beyond ARC already present in the ten-arm stack -- specifically when it
centers the lineup solve (untested in #550) versus when it augments prior
training targets (tested in #550, pooled possession MSE -1.79 on exposed
seasons)?

This module is additive and imports the frozen machinery by reference, never
copying it: the #636 past-only skill provider and dual-weight panel walk
(``bil.models.m12_impact_ftaware``, which carries the #641 retain-v1-weights
verdict: corrected v1 training weights, past-only #636 fit), the #550 decayed
EBV aggregation and frozen ARC scales (``bil.models.m12_ablations``), the
weekly residual ``score_arm`` (``#641``), paired level/calibrated contrasts
(``bil.models.m12_luck``) and the #637 eligibility audit
(``bil.evaluation.m12_panels``).  No v1/#636/#641/#550 file is modified.
Importing this module touches no filesystem.

Placements (one at a time, frozen before the scored run; weight 1.0 unless
stated, with an exact zero-weight identity for every placement):

* ``none`` -- the #641 retained baseline: v1 training/scored shares, #636
  past-only skill prior, weekly expanding residual ridge (4000/8000).
* ``target_augmentation`` -- #550 arm B rebased: prior-training targets get
  ``+ s_side * ebv_side`` (frozen ARC scales) at each prior-fit season
  opening, strictly earlier games only, then the prior is refit.
* ``feature_input`` -- the eight decayed EBV leaves (season-opening, static
  within a season) appended to the skill features of the SPM prior; the
  prior learns their coefficients from prior-fit targets.
* ``centered_lineup_prior`` -- the untested placement: the residual lineup
  solve is centered on (skill prior + frozen scaled EBV lineup offset).
  EBV leaves are already possession-weighted leaf-centered and shrunk by
  the imported #550 aggregation (frozen centering); scales are the frozen
  ARC ``(s_O, s_D)``.  Implemented as an extended ``LinearPrior`` whose
  skill block is copied unchanged and whose leaf block carries the frozen
  scales, so the imported weekly solver path is reused exactly.
* ``oof_action_residual`` -- like the centered placement, but the EBV term
  is residualized against the box-skill prior prediction: per side, a
  weighted regression of ``s_side * ebv_side`` on the prior prediction is
  fit on prior-fit player-seasons only (``a + b * prior_pred``), and only
  the residual ``s*ebv - a - b*prior_pred`` enters the solve center.  This
  is out-of-fold for every residual/eval season (both inputs are strictly
  earlier there) and removes the box-correlated part of EBV, i.e. the
  double-credit component.

Secondary (unadjusted, outside the primary Holm family): offense-only and
defense-only centered splits (the other side held at the box baseline);
shuffled-actor placebo (EBV rows permuted across players within each
season, seed 535) and stale-by-one-season time-shift placebo for the
centered placement on the dev folds.

Design clocks (fail-closed): dev folds are earlier-only 2021-22 and 2022-23
with the #641 structure (prior on 2019 labels alone, residuals from 2020,
disjoint label windows); every dev fit origin is strictly before
2023-07-01.  EBV at a season opening uses only games strictly before that
opening (imported ``decayed_ebv_at`` cutoff), pricing season strictly before
the row season (imported loader).  Missing-season fallback: a player (or
season) with no earlier EBV rows gets the zero leaf vector.  The frozen
#607 context head (fit through 2023-04-09) is inadmissible at dev origins,
so dev scoring is context-free but matched across arms (as in #641);
context-matched ten-arm grading is post-selection stress only.  Per #637,
the ARC arm is ``diagnostic_only`` (dev-tuned); no dev ten-arm stack claim
is made and stress contrasts are unadjusted.  Primary metric: actual-point
possession MSE on identical keys including fallbacks, Monday-Sunday Eastern
week bootstrap (10,000 draws, seed 535) plus whole-game sensitivity, with
level-free/calibrated decomposition from ``paired_contrast``.  Holm over
the declared primary family: the four pooled-dev placement contrasts
versus ``none``.

Stop rule: a placement that improves the BIL-only comparison but does not
improve on the full ten-arm stress control (or whose gain is matched by
the shuffled/stale placebos) is substitution/placebo evidence; redundant
action credit is dropped and the ten-arm freeze and upstream ARC studies
are preserved untouched.
"""

from __future__ import annotations

import argparse
import json
import math
import resource
import sys
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bil.evaluation.m12_panels import ARM_AUDIT
from bil.models.m12_ablations import (
    ARC_FROZEN_S_D,
    ARC_FROZEN_S_O,
    EbvGameRows,
    action_adjusted_examples,
    decayed_ebv_at,
    load_ebv_rows,
)
from bil.models.m12_impact import (
    CHANNEL_NAMES,
    ImpactConfig,
    PriorExample,
    PriorFit,
    prior_predict,
)
from bil.models.m12_impact_ftaware import (
    DEV_CUTOFF,
    DayWalk,
    DualPanel,
    FTFoldSpec,
    _sha256_file,
    build_fold_data,
    examples_from_walk,
    fit_priors_ftaware,
    fit_season_targets_dual,
    holm_adjust,
    included_channel_indices,
    load_dual_panel,
    require_context_admissible,
    require_fit_before_origin,
    score_arm,
    walk_all_days,
    week_delta_mse_bootstrap,
)
from bil.models.m12_luck import arm_metrics, paired_contrast
from bil.models.m12_skills import SkillsConfig, load_ages, load_player_games, season_of_date
from bil.models.m12_skills_v2 import PastOnlySkillProvider
from bil.models.spm import RIDGE as SPM_RIDGE
from bil.models.spm import LinearPrior, fit_prior

VERSION = "m12-arc-prior-issue-643-v1"
EVIDENCE_LABEL = "retrospective_proxy_development"
BOOTSTRAP_DRAWS = 10_000
BOOTSTRAP_SEED = 535
HOLM_ALPHA = 0.05

PLACEMENT_NONE = "none"
PLACEMENT_TARGET = "target_augmentation"
PLACEMENT_FEATURE = "feature_input"
PLACEMENT_CENTERED = "centered_lineup_prior"
PLACEMENT_OOF = "oof_action_residual"
PLACEMENTS: tuple[str, ...] = (
    PLACEMENT_NONE,
    PLACEMENT_TARGET,
    PLACEMENT_FEATURE,
    PLACEMENT_CENTERED,
    PLACEMENT_OOF,
)
PRIMARY_PLACEMENTS: tuple[str, ...] = PLACEMENTS[1:]
SIDE_OFFENSE_ONLY = "centered_offense_only"
SIDE_DEFENSE_ONLY = "centered_defense_only"
SIDE_ARMS: tuple[str, ...] = (SIDE_OFFENSE_ONLY, SIDE_DEFENSE_ONLY)
PLACEBO_SHUFFLED = "centered_shuffled_actor"
PLACEBO_STALE = "centered_time_shifted_stale1"
PLACEBO_ARMS: tuple[str, ...] = (PLACEBO_SHUFFLED, PLACEBO_STALE)
ALL_ARM_NAMES: tuple[str, ...] = PLACEMENTS + SIDE_ARMS + PLACEBO_ARMS

EBV_LEAF_NAMES: tuple[str, ...] = (
    "o_shot_selection",
    "o_shot_conversion",
    "o_poss_generation",
    "o_poss_retention",
    "d_shot_selection",
    "d_shot_conversion",
    "d_poss_generation",
    "d_poss_retention",
)
N_SKILL = len(CHANNEL_NAMES)
OFF_LEAF_IDX: tuple[int, ...] = tuple(N_SKILL + j for j in range(4))
DEF_LEAF_IDX: tuple[int, ...] = tuple(N_SKILL + 4 + j for j in range(4))

# Frozen pins (audit: the ARC scorer below must read these exact artifacts).
ARC_FREEZE_SHA256 = "33abced2cab176cd5a8c5357e59fb197fa336ff8303399de1c333a5c4bdd2df6"
ACTION_EV_MANIFEST_SHA256 = "51bded8596e98ffd6474b1e7edf0438facd51db0925594380d081585faff6090"
PRIOR_EXPORT_641_SHA256 = "7568ae85a633a149564d4121a3b339d3c6fac821906e57c7aa0fe0930e443657"
PRIOR_EXPORT_641_ROWS = 221_450
# #641 Gold 2023-24 v1-training combined MSE through the same machinery
# (in-run STEP-0 validation target for the ``none`` stress arm).
BASELINE_641_GOLD23_V1_MSE = 14053.272218781638
STEP0_TOLERANCE = 0.05

# Published #550 archival-input result (docs/research/m12-ablations-issue-550.md).
PUBLISHED_550: dict[str, Any] = {
    "pooled_delta_mse": -1.7875799435025141,
    "pooled_ci95": [-2.9670444981537063, -0.6065029843696227],
    "holm_adjusted_p": 0.011398860113988602,
    "per_fold_delta_mse": {
        "gold_2023_24": -1.103163710977657,
        "gold_2024_25": -1.4799423590751055,
        "silver_2025_26": -2.7648927529019574,
    },
    "evidence_sha256": "aaad6b48c024c69892da152c073df35d03dfd6b2734c8ca363f7a9afcf2eadee",
    "inputs": (
        "archival #548 build: data/, data/processed/stint-split-v1-reviewed, "
        "data/processed/arc_loki/action_ev/player_game_ebv_asof (2005-2022 tables), "
        "bil.models.m12_ablations CLI, 10,000 week draws seed 535"
    ),
}

FloatArr = NDArray[np.float64]
IntArr = NDArray[np.int64]
BoolArr = NDArray[np.bool_]

DEV_FOLDS: tuple[tuple[int, str], ...] = ((2021, "dev_2021_22"), (2022, "dev_2022_23"))
STRESS_FOLDS: tuple[tuple[int, tuple[int, ...], int, str], ...] = (
    (2023, (2019, 2020), 2021, "gold_2023_24"),
    (2024, (2019, 2020, 2021), 2022, "gold_2024_25"),
    (2025, (2019, 2020, 2021, 2022), 2023, "silver_2025_26"),
)
EBV_TABLE_SEASONS: tuple[int, ...] = tuple(range(2005, 2026))
EBV_OPENING_SEASONS: tuple[int, ...] = tuple(range(2019, 2026))


def validate_placement(name: str) -> str:
    """One placement at a time: composite/unknown placements fail closed."""
    if name not in ALL_ARM_NAMES:
        raise ValueError(
            f"unknown or composite placement {name!r}; placements are compared one at a "
            f"time from {ALL_ARM_NAMES} (no combined/double-credit arm exists)"
        )
    return name


def validate_dev_fit_origin(origin: date, *, stress: bool) -> None:
    """Fail closed unless a dev fit origin is strictly before 2023-07-01."""
    if not stress:
        require_fit_before_origin(origin, DEV_CUTOFF, what="dev fit origin")


def step0_compare(
    reproduced_delta: float, published_delta: float, *, tol: float = STEP0_TOLERANCE
) -> dict[str, Any]:
    """Archival #550 reproduction check against the published pooled delta."""
    delta = float(reproduced_delta) - float(published_delta)
    return {
        "reproduced_pooled_delta_mse": float(reproduced_delta),
        "published_pooled_delta_mse": float(published_delta),
        "delta_vs_published": float(delta),
        "tolerance": float(tol),
        "within_tolerance": bool(abs(delta) <= float(tol)),
    }


# --- EBV leaves at season openings (imported #550 aggregation, per-leaf) ------


def decayed_leaves_at(
    rows: EbvGameRows,
    player_ids: Sequence[int],
    cutoff_ord: int,
) -> FloatArr:
    """All eight decayed, shrunk, leaf-centered EBV leaves per 100 at ``cutoff_ord``.

    Reuses the imported #550 ``decayed_ebv_at`` aggregation leaf-by-leaf: each
    call masks all but one leaf column, so the returned side sum is exactly
    that leaf's shrunk, leaf-centered value (the upstream centering freeze).
    Rows on/after the cutoff are excluded (strictly earlier games only);
    inactive players get the zero fallback.  Returns ``(n_players, 8)``.
    """
    players = tuple(int(p) for p in player_ids)
    out = np.zeros((len(players), 8), dtype=np.float64)
    for j in range(8):
        masked_leaves = np.zeros_like(rows.leaves)
        masked_leaves[:, j] = rows.leaves[:, j]
        masked = EbvGameRows(
            day=rows.day,
            player_id=rows.player_id,
            o_poss=rows.o_poss,
            d_poss=rows.d_poss,
            leaves=masked_leaves,
        )
        off_sum, def_sum = decayed_ebv_at(masked, players, int(cutoff_ord))
        if j < 4:
            out[:, j] = off_sum
        else:
            out[:, j] = def_sum
    return out


def ebv_side_sums(leaves: FloatArr) -> tuple[FloatArr, FloatArr]:
    """(offense, defense) EBV sums from the eight leaves, shape ``(n,)`` each."""
    arr = np.asarray(leaves, dtype=np.float64)
    if arr.ndim != 2 or arr.shape[1] != 8:
        raise ValueError("leaves must have shape (n_players, 8)")
    return arr[:, 0:4].sum(axis=1), arr[:, 4:8].sum(axis=1)


def decayed_exposure_weights(
    rows: EbvGameRows, player_ids: Sequence[int], cutoff_ord: int
) -> tuple[FloatArr, FloatArr]:
    """Audit-only decayed exposure weights (same decay as the imported aggregator).

    Used solely to verify the possession-weighted leaf centering on loaded
    rows; never enters any prediction.
    """
    from bil.models.m12_ablations import ARC_H_BOX_SEASONS, ARC_SEASON_DAYS

    players = np.array([int(p) for p in player_ids], dtype=np.int64)
    n = int(players.size)
    o_w = np.zeros(n, dtype=np.float64)
    d_w = np.zeros(n, dtype=np.float64)
    end = int(np.searchsorted(rows.day, int(cutoff_ord), side="left"))
    if end == 0 or n == 0:
        return o_w, d_w
    idx = np.searchsorted(players, rows.player_id[:end])
    valid = (idx < n) & (players[np.minimum(idx, n - 1)] == rows.player_id[:end])
    if not np.any(valid):
        return o_w, d_w
    age_seasons = (float(cutoff_ord) - rows.day[:end][valid].astype(np.float64)) / ARC_SEASON_DAYS
    decay = np.power(0.5, age_seasons / float(ARC_H_BOX_SEASONS))
    np.add.at(o_w, idx[valid], rows.o_poss[:end][valid] * decay)
    np.add.at(d_w, idx[valid], rows.d_poss[:end][valid] * decay)
    return o_w, d_w


@dataclass
class EbvBySeason:
    """Decayed EBV at each season opening, aligned to the panel player order."""

    leaves: dict[int, FloatArr]  # season -> (n_panel_players, 8)
    openings: dict[int, int]  # season -> opening ordinal (cutoff, exclusive)
    player_ids: tuple[int, ...]
    audit: dict[str, Any] = field(default_factory=dict)

    def side_map(self, season: int) -> dict[int, tuple[float, float]]:
        """Player -> (off, def) EBV sums for ``action_adjusted_examples`` (zero fallback)."""
        mat = self.leaves.get(int(season))
        if mat is None:
            return {}
        off, dfn = ebv_side_sums(mat)
        return {int(pid): (float(off[i]), float(dfn[i])) for i, pid in enumerate(self.player_ids)}

    def side_maps(self) -> dict[int, dict[int, tuple[float, float]]]:
        return {int(s): self.side_map(int(s)) for s in sorted(self.leaves)}

    def leaf_row(self, season: int, player_id: int, pos_of: Mapping[int, int]) -> FloatArr:
        mat = self.leaves.get(int(season))
        if mat is None:
            return np.zeros(8, dtype=np.float64)
        pos = pos_of.get(int(player_id), -1)
        if pos < 0:
            return np.zeros(8, dtype=np.float64)
        return np.asarray(mat[pos], dtype=np.float64)


def shuffled_leaves(
    leaves_by_season: Mapping[int, FloatArr], *, seed: int = BOOTSTRAP_SEED
) -> dict[int, FloatArr]:
    """Shuffled-actor placebo: permute EBV rows across players within season."""
    rng = np.random.default_rng(int(seed))
    out: dict[int, FloatArr] = {}
    for season in sorted(leaves_by_season):
        mat = np.asarray(leaves_by_season[season], dtype=np.float64)
        perm = rng.permutation(int(mat.shape[0]))
        out[int(season)] = np.array(mat[perm], dtype=np.float64)
    return out


def stale_leaves(leaves_by_season: Mapping[int, FloatArr]) -> dict[int, FloatArr]:
    """Time-shifted placebo: season ``s`` receives season ``s-1`` EBV (zero if absent)."""
    out: dict[int, FloatArr] = {}
    for season in sorted(leaves_by_season):
        prev = leaves_by_season.get(int(season) - 1)
        if prev is None:
            out[int(season)] = np.zeros_like(np.asarray(leaves_by_season[season], dtype=np.float64))
        else:
            out[int(season)] = np.array(prev, dtype=np.float64)
    return out


# --- extended walks / examples ---------------------------------------------------


def extended_walk(
    walk: Mapping[int, DayWalk],
    leaves_by_season: Mapping[int, FloatArr],
    pos_of: Mapping[int, int],
) -> dict[int, DayWalk]:
    """Walk copy with eight season-opening EBV leaves appended to skill features."""
    out: dict[int, DayWalk] = {}
    for dord, dw in walk.items():
        season = season_of_date(date.fromordinal(int(dord)))
        mat = leaves_by_season.get(int(season))
        extra = np.zeros((len(dw.needed_ids), 8), dtype=np.float64)
        if mat is not None:
            for i, pid in enumerate(dw.needed_ids.tolist()):
                pos = pos_of.get(int(pid), -1)
                if pos >= 0:
                    extra[i] = mat[pos]
        feats = np.hstack([np.asarray(dw.features, dtype=np.float64), extra])
        out[int(dord)] = replace(dw, features=feats)
    return out


def extended_examples(
    examples: Sequence[PriorExample],
    leaves_by_season: Mapping[int, FloatArr],
    pos_of: Mapping[int, int],
) -> list[PriorExample]:
    """Prior examples with season-opening EBV leaves appended (feature placement)."""
    out: list[PriorExample] = []
    for e in examples:
        mat = leaves_by_season.get(int(e.season))
        row = np.zeros(8, dtype=np.float64)
        if mat is not None:
            pos = pos_of.get(int(e.player_id), -1)
            if pos >= 0:
                row = np.asarray(mat[pos], dtype=np.float64)
        feats = np.concatenate([np.asarray(e.features, dtype=np.float64), row])
        out.append(replace(e, features=feats))
    return out


# --- prior constructions ----------------------------------------------------------


def fit_feature_prior(
    examples_ext: Sequence[PriorExample],
    *,
    origin: date,
    channel_mode: str,
    config: ImpactConfig | None = None,
) -> PriorFit:
    """SPM prior on skill + EBV-leaf features (feature-input placement).

    Same row rules/weights as the imported #641 prior fit; offense uses the
    four offense leaves, defense the four defense leaves.  EBV columns are
    standardized by the imported ``fit_prior`` (fit-only statistics).
    """
    cfg = config or ImpactConfig()

    def build(side: str) -> tuple[LinearPrior, float, int, dict[str, Any]]:
        skill_idxs = included_channel_indices(origin, side, mode=channel_mode)
        leaf_idxs = OFF_LEAF_IDX if side == "offense" else DEF_LEAF_IDX
        idxs = tuple(skill_idxs) + tuple(leaf_idxs)
        names = [CHANNEL_NAMES[i] for i in skill_idxs] + [
            EBV_LEAF_NAMES[i - N_SKILL] for i in leaf_idxs
        ]
        if side == "offense":
            rows = [
                e
                for e in examples_ext
                if e.prior_appearances > 0
                and e.exposure_off >= cfg.prior_min_possessions
                and math.isfinite(e.target_off)
            ]
            y = np.array([e.target_off for e in rows], dtype=np.float64)
            exp = np.array([e.exposure_off for e in rows], dtype=np.float64)
        else:
            rows = [
                e
                for e in examples_ext
                if e.prior_appearances > 0
                and e.exposure_def >= cfg.prior_min_possessions
                and math.isfinite(e.target_def)
            ]
            y = np.array([e.target_def for e in rows], dtype=np.float64)
            exp = np.array([e.exposure_def for e in rows], dtype=np.float64)
        if len(rows) < 10:
            raise ValueError(f"too few prior training examples for {side}: {len(rows)}")
        values = np.vstack([e.features for e in rows]).astype(np.float64)
        if values.shape[1] != N_SKILL + 8:
            raise ValueError("extended prior features must be skill (17) + EBV leaves (8)")
        weights = exp / (exp + cfg.prior_weight_scale)
        model = fit_prior(values, y, weights, idxs)
        pred = model.predict(values)
        mse = float(np.sum(weights * (y - pred) ** 2) / np.sum(weights))
        diag = {
            "side": side,
            "n_examples": int(len(rows)),
            "features": names,
            "coefficients_standardized": [float(c) for c in model.coefficients],
            "means": [float(v) for v in model.mean],
            "scales": [float(v) for v in model.scale],
            "intercept": float(model.intercept),
            "weighted_training_mse": mse,
            "spm_ridge": float(SPM_RIDGE),
            "channel_mode": channel_mode,
            "origin": origin.isoformat(),
            "placement": PLACEMENT_FEATURE,
        }
        return model, mse, len(rows), diag

    off_model, off_mse, n_off, off_diag = build("offense")
    def_model, def_mse, n_def, def_diag = build("defense")
    return PriorFit(
        off_model=off_model,
        def_model=def_model,
        off_training_mse=float(off_mse),
        def_training_mse=float(def_mse),
        n_off=n_off,
        n_def=n_def,
        diagnostics={"offense": off_diag, "defense": def_diag},
    )


def oof_residualization(
    examples: Sequence[PriorExample],
    base_fit: PriorFit,
    ebv: EbvBySeason,
    *,
    config: ImpactConfig | None = None,
) -> dict[str, tuple[float, float]]:
    """Per-side weighted regression ``s*ebv ~ a + b * prior_pred`` on prior rows.

    Returns ``{"offense": (a, b), "defense": (a, b)}`` fitted only on the
    prior-fit player-seasons (the same rows the base prior was trained on).
    """
    cfg = config or ImpactConfig()
    pos_of = {int(pid): i for i, pid in enumerate(ebv.player_ids)}
    out: dict[str, tuple[float, float]] = {}
    for side, scale in (("offense", ARC_FROZEN_S_O), ("defense", ARC_FROZEN_S_D)):
        rows: list[PriorExample] = []
        for e in examples:
            if e.prior_appearances <= 0:
                continue
            if side == "offense":
                if e.exposure_off < cfg.prior_min_possessions or not math.isfinite(e.target_off):
                    continue
            else:
                if e.exposure_def < cfg.prior_min_possessions or not math.isfinite(e.target_def):
                    continue
            rows.append(e)
        if len(rows) < 10:
            raise ValueError(f"too few rows for OOF residualization ({side}): {len(rows)}")
        values = np.vstack([e.features for e in rows]).astype(np.float64)
        pred_off, pred_def = prior_predict(base_fit, values)
        x = pred_off if side == "offense" else pred_def
        exp = np.array(
            [e.exposure_off if side == "offense" else e.exposure_def for e in rows],
            dtype=np.float64,
        )
        wts = exp / (exp + cfg.prior_weight_scale)
        yv = np.empty(len(rows), dtype=np.float64)
        for i, e in enumerate(rows):
            mat = ebv.leaves.get(int(e.season))
            if mat is None or pos_of.get(int(e.player_id), -1) < 0:
                yv[i] = 0.0
            else:
                off_sum, def_sum = ebv_side_sums(
                    mat[pos_of[int(e.player_id)] : pos_of[int(e.player_id)] + 1]
                )
                yv[i] = float(scale) * float(off_sum[0] if side == "offense" else def_sum[0])
        sw = float(wts.sum())
        xbar = float(wts @ x / sw)
        ybar = float(wts @ yv / sw)
        var = float(wts @ ((x - xbar) ** 2) / sw)
        cov = float(wts @ ((x - xbar) * (yv - ybar)) / sw)
        b = cov / var if var > 0 else 0.0
        a = ybar - b * xbar
        out[side] = (float(a), float(b))
    return out


def _extended_model(
    base_model: LinearPrior,
    *,
    leaf_idx: tuple[int, ...],
    leaf_coef: float,
    skill_scale: float,
    intercept_adj: float,
) -> LinearPrior:
    """Copy a skill ``LinearPrior`` extended with zero-mean/unit-scale leaf terms."""
    features = tuple(int(i) for i in base_model.features) + tuple(int(i) for i in leaf_idx)
    mean = np.concatenate([np.asarray(base_model.mean, dtype=np.float64), np.zeros(4)])
    scale = np.concatenate([np.asarray(base_model.scale, dtype=np.float64), np.ones(4)])
    coef = np.concatenate(
        [
            np.asarray(base_model.coefficients, dtype=np.float64) * float(skill_scale),
            np.full(4, float(leaf_coef), dtype=np.float64),
        ]
    )
    intercept = float(base_model.intercept) * float(skill_scale) + float(intercept_adj)
    return LinearPrior(features, mean, scale, coef, intercept)


def centered_prior_fit(
    base_fit: PriorFit,
    *,
    weight: float = 1.0,
    offense_only: bool = False,
    defense_only: bool = False,
    oof: Mapping[str, tuple[float, float]] | None = None,
) -> PriorFit:
    """Centered-lineup-prior (or OOF-residual) prior as an extended ``PriorFit``.

    ``weight == 0`` reproduces the base skill prior predictions exactly.
    With ``oof`` params, the EBV term is residualized against the box prior
    (skill block scaled by ``1 - w*b``, intercept shifted by ``-w*a``).
    """
    if not 0.0 <= float(weight) <= 1.0:
        raise ValueError("centered weight must lie in [0, 1] (0 is the baseline identity)")
    if offense_only and defense_only:
        raise ValueError("offense-only and defense-only cannot both be set (one side at a time)")
    w = float(weight)
    a_off, b_off = oof["offense"] if oof is not None else (0.0, 0.0)
    a_def, b_def = oof["defense"] if oof is not None else (0.0, 0.0)
    off_leaf = 0.0 if defense_only else w * ARC_FROZEN_S_O
    def_leaf = 0.0 if offense_only else w * ARC_FROZEN_S_D
    off_model = _extended_model(
        base_fit.off_model,
        leaf_idx=OFF_LEAF_IDX,
        leaf_coef=off_leaf,
        skill_scale=1.0 - w * float(b_off),
        intercept_adj=-w * float(a_off) if oof is not None and not defense_only else 0.0,
    )
    def_model = _extended_model(
        base_fit.def_model,
        leaf_idx=DEF_LEAF_IDX,
        leaf_coef=def_leaf,
        skill_scale=1.0 - w * float(b_def),
        intercept_adj=-w * float(a_def) if oof is not None and not offense_only else 0.0,
    )
    diagnostics: dict[str, Any] = {}
    for side in ("offense", "defense"):
        diag = dict(base_fit.diagnostics.get(side, {}))
        diag["arc_centered"] = {
            "weight": w,
            "offense_only": bool(offense_only),
            "defense_only": bool(defense_only),
            "oof_residualized": oof is not None,
            "leaf_coefficients": [float(off_leaf)] * 4
            if side == "offense"
            else [float(def_leaf)] * 4,
            "skill_scales": {
                "offense": 1.0 - w * float(b_off),
                "defense": 1.0 - w * float(b_def),
            },
        }
        diagnostics[side] = diag
    return PriorFit(
        off_model=off_model,
        def_model=def_model,
        off_training_mse=float(base_fit.off_training_mse),
        def_training_mse=float(base_fit.def_training_mse),
        n_off=int(base_fit.n_off),
        n_def=int(base_fit.n_def),
        diagnostics=diagnostics,
    )


# --- pins --------------------------------------------------------------------------


def resolve_arc_freeze(explicit: Path | None) -> Path:
    """Locate the frozen ARC parameter file (explicit path wins; fail closed)."""
    if explicit is not None:
        path = Path(explicit)
        if not path.is_file():
            raise FileNotFoundError(f"ARC freeze file not found: {path}")
        return path
    candidates = [
        Path.cwd() / "docs" / "research" / "arc-loki-freeze-v2.json",
        Path(__file__).resolve().parents[3] / "docs" / "research" / "arc-loki-freeze-v2.json",
    ]
    for cand in candidates:
        if cand.is_file():
            return cand
    raise FileNotFoundError(
        "ARC freeze file not found; pass --arc-freeze explicitly "
        f"(tried {[str(c) for c in candidates]})"
    )


def verify_arc_pins(
    action_ev_dir: Path,
    arc_freeze_path: Path,
    *,
    prior_export_path: Path | None = None,
) -> dict[str, Any]:
    """Fail closed unless freeze/manifest/export SHAs match the frozen pins."""
    freeze_sha = _sha256_file(arc_freeze_path)
    if freeze_sha != ARC_FREEZE_SHA256:
        raise ValueError(
            f"ARC freeze SHA-256 mismatch: {freeze_sha} != pinned {ARC_FREEZE_SHA256} "
            f"({arc_freeze_path}); refusing to score ARC against an unpinned freeze"
        )
    manifest_path = Path(action_ev_dir) / "manifest.json"
    if not manifest_path.is_file():
        # The as-of tables live in player_game_ebv_asof/ under action_ev/; the
        # manifest is the sibling manifest.json of that directory.
        manifest_path = Path(action_ev_dir).parent / "manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"action_ev manifest not found near {action_ev_dir}")
    manifest_sha = _sha256_file(manifest_path)
    if manifest_sha != ACTION_EV_MANIFEST_SHA256:
        raise ValueError(
            f"action_ev manifest SHA-256 mismatch: {manifest_sha} != pinned "
            f"{ACTION_EV_MANIFEST_SHA256}; refusing EBV tables from an unpinned build"
        )
    files: dict[str, str] = {}
    for season in EBV_TABLE_SEASONS:
        path = Path(action_ev_dir) / f"{int(season)}.parquet"
        if path.is_file():
            files[str(int(season))] = _sha256_file(path)
    if not files:
        raise FileNotFoundError(f"no as-of EBV tables found under {action_ev_dir}")
    out: dict[str, Any] = {
        "arc_freeze_path": str(arc_freeze_path),
        "arc_freeze_sha256": freeze_sha,
        "arc_freeze_pinned_ok": True,
        "action_ev_dir": str(action_ev_dir),
        "action_ev_manifest_path": str(manifest_path),
        "action_ev_manifest_sha256": manifest_sha,
        "action_ev_manifest_pinned_ok": True,
        "action_ev_table_sha256": files,
        "action_ev_table_seasons": sorted(int(s) for s in files),
        "prior_export_641": None,
    }
    if prior_export_path is not None:
        export_sha = _sha256_file(Path(prior_export_path))
        if export_sha != PRIOR_EXPORT_641_SHA256:
            raise ValueError(
                f"#641 prior export SHA-256 mismatch: {export_sha} != pinned "
                f"{PRIOR_EXPORT_641_SHA256}; refusing to rebase on a different export"
            )
        rows = sum(1 for _ in Path(prior_export_path).open(encoding="utf-8")) - 1
        out["prior_export_641"] = {
            "path": str(prior_export_path),
            "sha256": export_sha,
            "rows": int(rows),
            "expected_rows": PRIOR_EXPORT_641_ROWS,
            "pinned_ok": bool(rows == PRIOR_EXPORT_641_ROWS),
        }
        if rows != PRIOR_EXPORT_641_ROWS:
            raise ValueError(
                f"#641 prior export row count {rows} != pinned {PRIOR_EXPORT_641_ROWS}"
            )
    return out


# --- contrasts ---------------------------------------------------------------------


def _slice_delta(y: FloatArr, cand: FloatArr, ctrl: FloatArr, mask: BoolArr) -> dict[str, Any]:
    if int(np.count_nonzero(mask)) == 0:
        return {"n": 0, "delta_mse": None, "relative_harm": None}
    cand_mse = float(np.mean((cand[mask] - y[mask]) ** 2))
    ctrl_mse = float(np.mean((ctrl[mask] - y[mask]) ** 2))
    return {
        "n": int(np.count_nonzero(mask)),
        "delta_mse": float(cand_mse - ctrl_mse),
        "candidate_mse": cand_mse,
        "control_mse": ctrl_mse,
        "relative_harm": float((cand_mse - ctrl_mse) / ctrl_mse) if ctrl_mse > 0 else None,
    }


def contrast_block(
    y: FloatArr,
    cand: FloatArr,
    ctrl: FloatArr,
    weeks: IntArr,
    games: IntArr,
    *,
    draws: int,
    seed: int,
) -> dict[str, Any]:
    """Week bootstrap (primary) + whole-game sensitivity + level/calibration split."""
    week_boot = week_delta_mse_bootstrap(y, cand, ctrl, weeks, draws=int(draws), seed=int(seed))
    game_boot = week_delta_mse_bootstrap(y, cand, ctrl, games, draws=int(draws), seed=int(seed))
    paired = paired_contrast(
        y, cand, ctrl, weeks, game_codes=games, draws=int(draws), seed=int(seed)
    )
    return {
        "week_bootstrap": week_boot,
        "whole_game_bootstrap": game_boot,
        "paired_level_calibration": paired,
        "candidate_mse": float(np.mean((cand - y) ** 2)),
        "control_mse": float(np.mean((ctrl - y) ** 2)),
        "candidate_metrics": arm_metrics(y, cand),
        "control_metrics": arm_metrics(y, ctrl),
    }


# --- run orchestration ----------------------------------------------------------------


@dataclass
class ArcConfig:
    bootstrap_draws: int = BOOTSTRAP_DRAWS
    bootstrap_seed: int = BOOTSTRAP_SEED
    include_stress: bool = True
    fixture_dir: Path | None = None
    arc_freeze_path: Path | None = None
    prior_export_path: Path | None = None
    step0_evidence_path: Path | None = None


def _fold_arm_specs(
    eval_season: int, prior_seasons: tuple[int, ...], resid: int, *, stress: bool
) -> FTFoldSpec:
    return FTFoldSpec(
        eval_season=int(eval_season),
        prior_seasons=tuple(int(s) for s in prior_seasons),
        residual_start_season=int(resid),
        label="template",
        train_weight="v1",
        score_weight="v1",
        channel_mode="frozen_post_cutoff" if stress else "past_only_all",
        primary=not stress,
        stress=bool(stress),
    )


def run_evidence(
    data_root: Path,
    v1_split_root: Path,
    ft_split_root: Path,
    action_ev_dir: Path,
    output_dir: Path,
    *,
    config: ArcConfig | None = None,
) -> dict[str, Any]:
    """Sealed #643 run: five placements on dev folds, stress replication, ten-arm grading."""
    cfg = config or ArcConfig()
    icfg = ImpactConfig(
        bootstrap_draws=int(cfg.bootstrap_draws), bootstrap_seed=int(cfg.bootstrap_seed)
    )
    started = time.perf_counter()

    # Fail-closed pin audit before any panel loading.
    freeze_path = resolve_arc_freeze(cfg.arc_freeze_path)
    pins = verify_arc_pins(
        Path(action_ev_dir), freeze_path, prior_export_path=cfg.prior_export_path
    )

    # STEP-0 archival #550 reproduction block (constants; file values if supplied).
    step0: dict[str, Any] = {
        "published_550": PUBLISHED_550,
        "tolerance_mse_points": STEP0_TOLERANCE,
        "reproduction_file": None,
        "comparison": None,
    }
    if cfg.step0_evidence_path is not None:
        repro = json.loads(Path(cfg.step0_evidence_path).read_text(encoding="utf-8"))
        pooled = repro.get("pooled_primary", {}).get("action_value_vs_base", {})
        if pooled.get("delta_mse") is None:
            raise ValueError("STEP-0 reproduction file lacks pooled action_value_vs_base delta_mse")
        comp = step0_compare(float(pooled["delta_mse"]), float(PUBLISHED_550["pooled_delta_mse"]))
        per_fold = {}
        for lbl in ("gold_2023_24", "gold_2024_25", "silver_2025_26"):
            fold_blk = repro.get("folds", {}).get(lbl, {})
            delta_blk = fold_blk.get("contrasts_vs_base", {}).get("action_value_vs_base", {})
            per_fold[lbl] = float(delta_blk.get("delta_mse", float("nan")))
        step0["reproduction_file"] = {
            "path": str(cfg.step0_evidence_path),
            "sha256": _sha256_file(Path(cfg.step0_evidence_path)),
            "pooled_delta_mse": float(pooled["delta_mse"]),
            "pooled_ci95": pooled.get("ci95"),
            "per_fold_delta_mse": per_fold,
            "verdict_action_value": repro.get("verdicts", {})
            .get("action_value", {})
            .get("verdict"),
        }
        step0["comparison"] = comp

    panel_seasons = tuple(range(2018, 2026))
    dual = load_dual_panel(Path(data_root), Path(v1_split_root), Path(ft_split_root), panel_seasons)
    skills_cfg = SkillsConfig()
    rows, load_info = load_player_games(
        Path(data_root), tuple(range(skills_cfg.history_start_season, 2026))
    )
    ages, age_info = load_ages(Path(data_root))
    panel = dual.panel("v1")
    opening_ord_by_season: dict[int, int] = {}
    for s in panel_seasons:
        mask = panel.regular & (panel.season == s)
        if np.any(mask):
            opening_ord_by_season[int(s)] = int(np.min(panel.known_ord[mask]))
    targets_v1: dict[int, Any] = {}
    for s in (2018, 2019, 2020, 2021, 2022):
        targets_v1[int(s)] = fit_season_targets_dual(dual, int(s), "v1", config=icfg)
    opening_needed: dict[int, IntArr] = {}
    for s in (2019, 2020):
        dord = opening_ord_by_season[int(s)]
        src = targets_v1.get(int(s))
        ids: set[int] = set()
        if src is not None:
            for pos_, pid in enumerate(dual.player_ids):
                if src.exposure_off[pos_] > 0 or src.exposure_def[pos_] > 0:
                    ids.add(int(pid))
        opening_needed[int(dord)] = np.asarray(sorted(ids), dtype=np.int64)
    provider = PastOnlySkillProvider(rows, ages=ages, config=skills_cfg)
    walk_started = time.perf_counter()
    walk = walk_all_days(
        provider,
        dual,
        first_day_ord=int(opening_ord_by_season[2019]),
        last_day_ord=int(np.max(dual.known_ord[dual.regular])),
        eval_seasons=(2021, 2022, 2023, 2024, 2025),
        opening_needed=opening_needed,
    )
    walk_seconds = float(time.perf_counter() - walk_started)

    # EBV at every season opening (strictly earlier rows; imported aggregation).
    ebv_started = time.perf_counter()
    ebv_rows = load_ebv_rows(Path(action_ev_dir), EBV_TABLE_SEASONS)
    pos_of = {int(pid): i for i, pid in enumerate(dual.player_ids)}
    leaves_by_season: dict[int, FloatArr] = {}
    ebv_audit: dict[str, Any] = {}
    for season in EBV_OPENING_SEASONS:
        cutoff = int(opening_ord_by_season[int(season)])
        leaves = decayed_leaves_at(ebv_rows, dual.player_ids, cutoff)
        leaves_by_season[int(season)] = leaves
        # Conservation/ownership audit: leaf sums reproduce the direct
        # decayed_ebv_at side sums, and possession-weighted leaf means are 0.
        off_direct, def_direct = decayed_ebv_at(ebv_rows, dual.player_ids, cutoff)
        off_sum, def_sum = ebv_side_sums(leaves)
        max_sum_err = float(
            max(
                np.max(np.abs(off_sum - off_direct)) if off_sum.size else 0.0,
                np.max(np.abs(def_sum - def_direct)) if def_sum.size else 0.0,
            )
        )
        o_w, d_w = decayed_exposure_weights(ebv_rows, dual.player_ids, cutoff)
        wmean_max = 0.0
        if float(o_w.sum()) > 0:
            wmean_max = max(
                wmean_max,
                float(np.max(np.abs((o_w @ leaves[:, 0:4]) / float(o_w.sum())))),
            )
        if float(d_w.sum()) > 0:
            wmean_max = max(
                wmean_max,
                float(np.max(np.abs((d_w @ leaves[:, 4:8]) / float(d_w.sum())))),
            )
        ebv_audit[str(int(season))] = {
            "cutoff_ordinal": cutoff,
            "cutoff_date": date.fromordinal(cutoff).isoformat(),
            "n_rows_before_cutoff": int(np.searchsorted(ebv_rows.day, cutoff, side="left")),
            "n_active_offense": int(np.count_nonzero(o_w > 0)),
            "n_active_defense": int(np.count_nonzero(d_w > 0)),
            "max_abs_leaf_sum_vs_direct_decayed_ebv": max_sum_err,
            "max_abs_exposure_weighted_leaf_mean": float(wmean_max),
            "missing_season_fallback": "zero leaf vector for inactive players",
        }
        if max_sum_err > 1e-6:
            raise ValueError(
                f"EBV leaf-sum ownership audit failed for season {season}: {max_sum_err}"
            )
        if wmean_max > 1e-6:
            raise ValueError(
                f"EBV leaf-centering conservation audit failed for season {season}: {wmean_max}"
            )
    ebv_seconds = float(time.perf_counter() - ebv_started)
    ebv = EbvBySeason(
        leaves=leaves_by_season,
        openings={int(s): int(opening_ord_by_season[int(s)]) for s in EBV_OPENING_SEASONS},
        player_ids=tuple(int(p) for p in dual.player_ids),
        audit=ebv_audit,
    )
    walk_ext = extended_walk(walk, leaves_by_season, pos_of)
    walk_shuffled = extended_walk(walk, shuffled_leaves(leaves_by_season), pos_of)
    walk_stale = extended_walk(walk, stale_leaves(leaves_by_season), pos_of)

    def build_arm(
        placement: str,
        examples: list[PriorExample],
        base_fit: PriorFit,
        origin: date,
        channel_mode: str,
    ) -> tuple[PriorFit, dict[int, DayWalk]]:
        validate_placement(placement)
        if placement == PLACEMENT_NONE:
            return base_fit, walk
        if placement == PLACEMENT_TARGET:
            adj = action_adjusted_examples(examples, ebv.side_maps(), 1.0)
            fit = fit_priors_ftaware(adj, origin=origin, channel_mode=channel_mode, config=icfg)
            return fit, walk
        if placement == PLACEMENT_FEATURE:
            ext = extended_examples(examples, leaves_by_season, pos_of)
            return fit_feature_prior(
                ext, origin=origin, channel_mode=channel_mode, config=icfg
            ), walk_ext
        if placement == PLACEMENT_CENTERED:
            return centered_prior_fit(base_fit, weight=1.0), walk_ext
        if placement == PLACEMENT_OOF:
            params = oof_residualization(examples, base_fit, ebv, config=icfg)
            return centered_prior_fit(base_fit, weight=1.0, oof=params), walk_ext
        if placement == SIDE_OFFENSE_ONLY:
            return centered_prior_fit(base_fit, weight=1.0, offense_only=True), walk_ext
        if placement == SIDE_DEFENSE_ONLY:
            return centered_prior_fit(base_fit, weight=1.0, defense_only=True), walk_ext
        if placement == PLACEBO_SHUFFLED:
            return centered_prior_fit(base_fit, weight=1.0), walk_shuffled
        if placement == PLACEBO_STALE:
            return centered_prior_fit(base_fit, weight=1.0), walk_stale
        raise AssertionError(f"unhandled placement {placement!r}")  # pragma: no cover

    fold_data_cache: dict[tuple[int, int], Any] = {}
    results: dict[str, Any] = {}
    prior_meta: dict[str, Any] = {}
    oof_params_by_fold: dict[str, Any] = {}

    def score_fold(
        eval_season: int,
        prior_seasons: tuple[int, ...],
        resid_start: int,
        fold_label: str,
        *,
        stress: bool,
        placements: Sequence[str],
    ) -> None:
        fd_key = (int(resid_start), int(eval_season))
        if fd_key not in fold_data_cache:
            fold_data_cache[fd_key] = build_fold_data(
                dual,
                walk,
                residual_start_season=int(resid_start),
                eval_season=int(eval_season),
            )
        fd = fold_data_cache[fd_key]
        origin = date(int(eval_season), 10, 1)
        validate_dev_fit_origin(origin, stress=bool(stress))
        template = _fold_arm_specs(eval_season, prior_seasons, resid_start, stress=stress)
        examples_by_w = examples_from_walk(
            walk,
            opening_ord_by_season,
            {"v1": targets_v1, "ftaware": targets_v1},
            prior_seasons,
        )
        examples = examples_by_w["v1"]
        base_fit = fit_priors_ftaware(
            examples, origin=origin, channel_mode=template.channel_mode, config=icfg
        )
        prior_meta[fold_label] = {
            "n_examples": int(len(examples)),
            "n_off": int(base_fit.n_off),
            "n_def": int(base_fit.n_def),
            "prior_seasons": [int(s) for s in prior_seasons],
            "origin": origin.isoformat(),
            "channel_mode": template.channel_mode,
        }
        if PLACEMENT_OOF in placements:
            oof_params_by_fold[fold_label] = {
                k: [float(v[0]), float(v[1])]
                for k, v in oof_residualization(examples, base_fit, ebv, config=icfg).items()
            }
        for placement in placements:
            validate_placement(placement)
            fit, walk_used = build_arm(placement, examples, base_fit, origin, template.channel_mode)
            spec = replace(template, label=f"{fold_label}_{placement}")
            res = score_arm(
                dual,
                walk_used,
                fd,
                fit,
                spec,
                emit_ratings=False,
                emit_baselines=False,
                config=icfg,
            )
            results[spec.label] = res

    dev_arm_names = PLACEMENTS + SIDE_ARMS + PLACEBO_ARMS
    for ev, lab in DEV_FOLDS:
        score_fold(ev, (2019,), 2020, lab, stress=False, placements=dev_arm_names)
    if cfg.include_stress:
        for ev, priors, resid, lab in STRESS_FOLDS:
            score_fold(ev, priors, resid, lab, stress=True, placements=PLACEMENTS)

    def paired_keys_ok(a: Any, b: Any) -> bool:
        return bool(np.array_equal(a.eval_rows_global, b.eval_rows_global))

    def fold_contrasts(fold_label: str, placements: Sequence[str]) -> dict[str, Any]:
        ctrl = results[f"{fold_label}_{PLACEMENT_NONE}"]
        out: dict[str, Any] = {}
        for placement in placements:
            if placement == PLACEMENT_NONE:
                continue
            cand = results[f"{fold_label}_{placement}"]
            if not paired_keys_ok(cand, ctrl):
                raise ValueError(f"{fold_label}_{placement}: paired eval keys differ from none arm")
            if not np.allclose(cand.eval_y, ctrl.eval_y, atol=0.0):
                raise ValueError(f"{fold_label}_{placement}: paired actuals differ from none arm")
            out[placement] = contrast_block(
                cand.eval_y,
                cand.pred_combined_score,
                ctrl.pred_combined_score,
                cand.eval_week,
                cand.eval_game,
                draws=int(cfg.bootstrap_draws),
                seed=int(cfg.bootstrap_seed),
            )
            uniq_weeks = np.sort(np.unique(cand.eval_week))
            first4 = np.isin(cand.eval_week, uniq_weeks[:4]) if uniq_weeks.size else cand.cold_eval
            out[placement]["safety_slices"] = {
                "cold_possessions": _slice_delta(
                    cand.eval_y, cand.pred_combined_score, ctrl.pred_combined_score, cand.cold_eval
                ),
                "traded_possessions": _slice_delta(
                    cand.eval_y,
                    cand.pred_combined_score,
                    ctrl.pred_combined_score,
                    cand.traded_eval,
                ),
                "mixed_possessions": _slice_delta(
                    cand.eval_y, cand.pred_combined_score, ctrl.pred_combined_score, cand.mixed_eval
                ),
                "season_opening_first4_weeks": _slice_delta(
                    cand.eval_y, cand.pred_combined_score, ctrl.pred_combined_score, first4
                ),
            }
            out[placement]["fit_seconds"] = float(cand.fit_seconds_total)
        return out

    def pooled_contrast(placements: Sequence[str], *, fold_labels: Sequence[str]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for placement in placements:
            if placement == PLACEMENT_NONE:
                continue
            ys, cands, ctrls, weeks, games = [], [], [], [], []
            for lab in fold_labels:
                c = results[f"{lab}_{placement}"]
                k = results[f"{lab}_{PLACEMENT_NONE}"]
                if not paired_keys_ok(c, k):
                    raise ValueError(f"pooled {lab}_{placement}: paired keys differ")
                ys.append(c.eval_y)
                cands.append(c.pred_combined_score)
                ctrls.append(k.pred_combined_score)
                weeks.append(c.eval_week)
                games.append(c.eval_game)
            out[placement] = contrast_block(
                np.concatenate(ys),
                np.concatenate(cands),
                np.concatenate(ctrls),
                np.concatenate(weeks),
                np.concatenate(games),
                draws=int(cfg.bootstrap_draws),
                seed=int(cfg.bootstrap_seed),
            )
        return out

    dev_folds_block: dict[str, Any] = {}
    for ev, lab in DEV_FOLDS:
        none_res = results[f"{lab}_{PLACEMENT_NONE}"]
        dev_folds_block[lab] = {
            "available": True,
            "eval_season": int(ev),
            "n": int(len(none_res.eval_y)),
            "weeks": int(np.unique(none_res.eval_week).size),
            "games": int(np.unique(none_res.eval_game).size),
            "coverage_paired": 1.0,
            "eligibility": "context-free matched dev (frozen #607 head inadmissible); ten-arm claims diagnostic_only per #637",
            "arms_mse": {
                name: float(
                    np.mean((results[f"{lab}_{name}"].pred_combined_score - none_res.eval_y) ** 2)
                )
                for name in dev_arm_names
            },
            "contrasts_vs_none": fold_contrasts(lab, dev_arm_names),
        }
    dev_pooled_primary = pooled_contrast(
        PRIMARY_PLACEMENTS, fold_labels=[lab for _, lab in DEV_FOLDS]
    )
    dev_pooled_secondary = pooled_contrast(
        SIDE_ARMS + PLACEBO_ARMS, fold_labels=[lab for _, lab in DEV_FOLDS]
    )
    raw_p = {
        str(name): float(blk["week_bootstrap"]["p_two_sided"])
        for name, blk in dev_pooled_primary.items()
        if blk["week_bootstrap"].get("p_two_sided") is not None
    }
    holm_adj = holm_adjust(raw_p) if raw_p else {}
    holm_block = {
        "alpha": HOLM_ALPHA,
        "family": "pooled dev placements vs none (target_augmentation, feature_input, centered_lineup_prior, oof_action_residual)",
        "family_size": int(len(raw_p)),
        "raw_p": raw_p,
        "holm_adjusted_p": holm_adj,
        "reject_at_alpha": {k: bool(v <= HOLM_ALPHA) for k, v in holm_adj.items()},
    }

    # STEP-0 in-run validation: none Gold23 through this machinery vs #641.
    gold23_none_mse: float | None = None
    if cfg.include_stress and "gold_2023_24_none" in results:
        r = results["gold_2023_24_none"]
        gold23_none_mse = float(np.mean((r.pred_combined_score - r.eval_y) ** 2))
    step0["gold23_none_vs_641"] = {
        "ours_none_mse": gold23_none_mse,
        "baseline_641_gold23_v1_mse": BASELINE_641_GOLD23_V1_MSE,
        "delta_vs_641": None
        if gold23_none_mse is None
        else float(gold23_none_mse - BASELINE_641_GOLD23_V1_MSE),
        "tolerance": STEP0_TOLERANCE,
        "within_tolerance": None
        if gold23_none_mse is None
        else bool(abs(gold23_none_mse - BASELINE_641_GOLD23_V1_MSE) <= STEP0_TOLERANCE),
    }

    stress_block: dict[str, Any] = {}
    if cfg.include_stress:
        for _ev, _priors, _resid, lab in STRESS_FOLDS:
            none_res = results[f"{lab}_{PLACEMENT_NONE}"]
            stress_block[lab] = {
                "available": True,
                "exposure_status": "post_selection_stress_only_exposed",
                "arms_mse": {
                    name: float(
                        np.mean(
                            (results[f"{lab}_{name}"].pred_combined_score - none_res.eval_y) ** 2
                        )
                    )
                    for name in PLACEMENTS
                },
                "contrasts_vs_none_unadjusted": fold_contrasts(lab, PLACEMENTS),
            }

    ten_arm_block: dict[str, Any] = {"available": False}
    if cfg.include_stress and cfg.fixture_dir is not None:
        ten_arm_block = grade_stress_ten_arm_arc(dual, results, Path(cfg.fixture_dir), cfg)

    # Verdicts (roadmap rules on dev primary; stress/placebo logic separate).
    verdicts: dict[str, Any] = {}
    for placement in PRIMARY_PLACEMENTS:
        pooled = dev_pooled_primary[placement]
        reasons: list[str] = []
        supported = True
        ci = pooled["week_bootstrap"].get("ci95")
        if (
            pooled["week_bootstrap"].get("delta_mse") is None
            or not float(pooled["week_bootstrap"]["delta_mse"]) < 0
        ):
            supported = False
            reasons.append("pooled dev delta_mse not negative")
        if not (ci and float(ci[1]) < 0):
            supported = False
            reasons.append("pooled dev week CI upper bound not below zero")
        if holm_adj.get(placement, 1.0) >= HOLM_ALPHA:
            supported = False
            reasons.append("pooled Holm-adjusted p >= 0.05")
        for _ev, lab in DEV_FOLDS:
            blk = dev_folds_block[lab]["contrasts_vs_none"][placement]
            if not float(blk["week_bootstrap"]["delta_mse"]) < 0:
                supported = False
                reasons.append(f"{lab} delta_mse not negative")
            if not float(blk["paired_level_calibration"]["delta_level_free_mse"]) < 0:
                supported = False
                reasons.append(f"{lab} level-free delta not negative")
            for sname, sblk in blk.get("safety_slices", {}).items():
                rel = sblk.get("relative_harm")
                if rel is not None and int(sblk.get("n", 0)) >= 100 and float(rel) > 0.02:
                    supported = False
                    reasons.append(f"{lab} safety slice {sname} harm {rel:.3%} > 2%")
        if step0["gold23_none_vs_641"].get("within_tolerance") is False:
            supported = False
            reasons.append("STEP-0 Gold23 validation outside tolerance; diagnostic only")
        verdicts[placement] = {
            "supported_on_dev_evidence": bool(supported),
            "label": (
                "retain_candidate_on_dev_evidence"
                if supported
                else "drop_redundant_or_unsupported_arc_credit"
            ),
            "reasons": reasons,
            "pooled_delta_mse": pooled["week_bootstrap"].get("delta_mse"),
            "pooled_ci95": ci,
            "holm_adjusted_p": holm_adj.get(placement),
            "per_fold_delta_mse": {
                lab: dev_folds_block[lab]["contrasts_vs_none"][placement]["week_bootstrap"][
                    "delta_mse"
                ]
                for _ev, lab in DEV_FOLDS
            },
        }
    # Substitution/placebo interpretation for the centered placement.
    centered_delta = verdicts[PLACEMENT_CENTERED]["pooled_delta_mse"]
    placebo_deltas = {
        name: dev_pooled_secondary[name]["week_bootstrap"].get("delta_mse") for name in PLACEBO_ARMS
    }
    placebo_note = (
        "placebo deltas are unadjusted diagnostics; a placebo delta comparable to "
        "the centered delta voids actor/timing specificity"
    )
    stress_gap_note: dict[str, Any] = {"available": False}
    if ten_arm_block.get("available"):
        stress_gap_note = {
            "available": True,
            "definition": (
                "candidate context-matched minus full-ten delta per stress fold; "
                "positive means still behind the incumbent ten-arm"
            ),
            "per_fold": {
                lab: {
                    name: ten_arm_block["folds"][lab]["placements"][name]["delta_vs_full_ten_mse"]
                    for name in PLACEMENTS
                    if name in ten_arm_block["folds"].get(lab, {}).get("placements", {})
                }
                for lab in ten_arm_block.get("folds", {})
            },
        }
    overall_label = (
        "arc_placement_supported_on_dev_evidence_see_per_placement_verdicts"
        if any(v["supported_on_dev_evidence"] for v in verdicts.values())
        else "no_arc_placement_supported_retain_none_drop_redundant_credit"
    )

    evidence: dict[str, Any] = {
        "version": VERSION,
        "module": "bil.evaluation.m12_arc_prior",
        "module_sha256": _sha256_file(Path(__file__)),
        "evidence_label": EVIDENCE_LABEL,
        "question": (
            "Does dated ARC action signal add value beyond box information and beyond "
            "ARC in the ten-arm stack -- target augmentation vs feature input vs "
            "centered lineup prior vs OOF action residual -- on the corrected "
            "#636/#641 (retain v1 weights) update?"
        ),
        "config": {
            "bootstrap_draws": int(cfg.bootstrap_draws),
            "bootstrap_seed": int(cfg.bootstrap_seed),
            "dev_cutoff": DEV_CUTOFF.isoformat(),
            "train_weight": "v1 (retained per #641 verdict)",
            "score_weight": "v1 (fixed common scoring)",
            "centering_freeze": (
                "imported #550 decayed_ebv_at: exponential decay h_box=1.5 seasons, "
                "pseudocount k_ebv=4000 per side, possession-weighted leaf centering "
                "over active players at each season opening"
            ),
            "missing_season_fallback": "zero EBV leaf vector (inactive player or absent season)",
            "exposure": "decayed o_poss/d_poss weights inside the imported aggregator; frozen ARC scales s_O/s_D",
            "frozen_arc_scales": {"s_O": ARC_FROZEN_S_O, "s_D": ARC_FROZEN_S_D},
            "context_status": (
                "frozen #607 head inadmissible at dev origins; dev primary is "
                "context-free matched across arms (as #641). Context-matched "
                "ten-arm grading is post-selection stress only."
            ),
            "eligibility": {
                "arc_arm_tier": ARM_AUDIT.get("arc"),
                "note": (
                    "Per #637 the ARC arm is diagnostic_only (dev_tuned); dev "
                    "contrasts exclude the ten-arm stack from every Holm family "
                    "and stress contrasts are unadjusted."
                ),
            },
            "holm_family": holm_block["family"],
            "one_placement_at_a_time": True,
            "oof_residualization": oof_params_by_fold,
        },
        "step0_reproduction": step0,
        "arc_pins": pins,
        "ebv_audit": ebv_audit,
        "ebv_load_seconds": round(ebv_seconds, 3),
        "inputs": {
            "player_games": load_info,
            "ages": age_info,
            "panel_seasons": dual.season_audits,
            "dual_audit_subset": dual.dual_audit,
        },
        "walk_seconds": round(walk_seconds, 3),
        "prior_meta_by_fold": prior_meta,
        "dev_folds": dev_folds_block,
        "dev_pooled_primary": dev_pooled_primary,
        "dev_pooled_secondary_unadjusted": dev_pooled_secondary,
        "holm_primary": holm_block,
        "stress_post_selection": stress_block,
        "ten_arm_stress": ten_arm_block,
        "stress_gap_vs_full_ten": stress_gap_note,
        "placebo_deltas_pooled_dev": placebo_deltas,
        "placebo_note": placebo_note,
        "centered_pooled_delta_mse": centered_delta,
        "verdicts": verdicts,
        "overall_verdict": {
            "label": overall_label,
            "stop_rule": (
                "A result that survives only without ARC is substitution evidence; "
                "remove redundant action credit and preserve the ten-arm freeze "
                "and upstream ARC studies."
            ),
            "basis": "dev folds 2021-22/2022-23 only; Gold/Silver stress excluded from verdict",
        },
        "runtime_seconds": round(float(time.perf_counter() - started), 3),
    }
    try:
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        evidence["peak_memory_bytes"] = int(peak if sys.platform == "darwin" else peak * 1024)
    except (ValueError, OSError):
        evidence["peak_memory_bytes"] = None

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=False)
    evidence_path = output_dir / "evidence.json"
    with evidence_path.open("x", encoding="utf-8") as handle:
        json.dump(evidence, handle, indent=2, sort_keys=True)
        handle.write("\n")
    evidence["evidence_path"] = str(evidence_path)
    evidence["evidence_sha256"] = _sha256_file(evidence_path)
    return evidence


def grade_stress_ten_arm_arc(
    dual: DualPanel,
    results: Mapping[str, Any],
    fixture_dir: Path,
    cfg: ArcConfig,
) -> dict[str, Any]:
    """Context-matched grading vs the frozen ten-arm (stress folds only).

    Leave-ARC-out reconstruction note: the frozen fixture stores only
    context-matched per-arm totals (``matched_<arm>``), while the frozen
    possession-ensemble weights are per (offense, defense) pair.  An exact
    pair-split ``all-arc`` ensemble therefore cannot be rebuilt from the
    fixture without re-running the upstream adapters (which would re-enter
    the frozen ARC scoring paths).  The leave-ARC-out comparison is thus
    reported as (a) the BIL-internal leave-out (``none`` arm) on identical
    keys and (b) the frozen ARC arm and two-arm base ensemble here, labelled
    diagnostic -- never as a reconstructed leave-out ensemble.
    """
    from bil.evaluation.m12_reference import context_head, read_fixture

    head, _payload = context_head()
    require_context_admissible(head.fit_through, date(2023, 10, 1))
    fixture = read_fixture(fixture_dir)
    poss = fixture.possessions
    info: dict[str, Any] = {
        "available": True,
        "fixture_dir": str(fixture_dir),
        "definition": (
            "bil_context_matched = fixture matched_hca + (bil combined - intercept_res); "
            "full_ten = fixture ensemble_all verbatim (#607 construction)"
        ),
        "leave_arc_out_note": (
            "Exact pair-split all-arc ensemble is not reconstructible from frozen "
            "fixture matched totals (weights are per offense/defense pair); "
            "reported separately via the BIL-internal none arm, the frozen "
            "matched_arc arm, and ensemble_base (team_daily+hca only, not a "
            "leave-ARC-out ten-minus-one ensemble)."
        ),
        "folds": {},
    }
    for ev, _priors, _resid, lab in STRESS_FOLDS:
        none_res = results.get(f"{lab}_{PLACEMENT_NONE}")
        if none_res is None:
            info["folds"][lab] = {"available": False}
            continue
        if none_res.checkpoints:
            require_context_admissible(
                head.fit_through,
                date.fromordinal(min(c.checkpoint_ord for c in none_res.checkpoints)),
            )
        fmask = (poss["season"] == ev) & (~poss["playoff"])
        f_game = poss["game_id"][fmask]
        f_seq = poss["possession_seq"][fmask]
        f_idx = {
            (int(g), int(s)): i
            for i, (g, s) in enumerate(zip(f_game.tolist(), f_seq.tolist(), strict=True))
        }
        ens = poss["ensemble_all"][fmask]
        ens_base = poss["ensemble_base"][fmask]
        arc_arm = poss["matched_arc"][fmask]
        hca = poss["matched_hca"][fmask]
        fy = poss["y"][fmask]
        ours_game = dual.game_code[none_res.eval_rows_global]
        ours_seq = dual.possession_seq[none_res.eval_rows_global]
        common_local: list[int] = []
        common_fix: list[int] = []
        for li, (g, s) in enumerate(zip(ours_game.tolist(), ours_seq.tolist(), strict=True)):
            fi = f_idx.get((int(g), int(s)))
            if fi is not None:
                common_local.append(li)
                common_fix.append(fi)
        cl = np.asarray(common_local, dtype=np.int64)
        cf = np.asarray(common_fix, dtype=np.int64)
        mismatch = np.abs(none_res.eval_y[cl] - fy[cf]) > 1e-6
        keep = ~mismatch
        idx_local = cl[keep]
        idx_fix = cf[keep]
        y_c = none_res.eval_y[idx_local]
        weeks_c = none_res.eval_week[idx_local]
        ten = ens[idx_fix]
        fold_block: dict[str, Any] = {
            "available": True,
            "common_keys": int(len(cl)),
            "y_mismatch_excluded": int(np.count_nonzero(mismatch)),
            "scored_keys": int(len(idx_local)),
            "full_ten_mse": float(np.mean((ten - y_c) ** 2)),
            "arc_arm_matched_mse": float(np.mean((arc_arm[idx_fix] - y_c) ** 2)),
            "ensemble_base_mse": float(np.mean((ens_base[idx_fix] - y_c) ** 2)),
            "placements": {},
            "note": "post-selection stress only; unadjusted; ten-arm side is dev-tuned diagnostic per #637",
        }
        for placement in PLACEMENTS:
            res = results.get(f"{lab}_{placement}")
            if res is None:
                continue
            if not np.array_equal(res.eval_rows_global, none_res.eval_rows_global):
                raise ValueError(f"{lab}_{placement}: stress eval keys differ from none arm")
            bil = res.pred_combined_score[idx_local]
            bil_ctx = hca[idx_fix] + (bil - res.intercept_res_per_eval[idx_local])
            wb_ten = week_delta_mse_bootstrap(
                y_c,
                bil_ctx,
                ten,
                weeks_c,
                draws=int(cfg.bootstrap_draws),
                seed=int(cfg.bootstrap_seed),
            )
            wb_arc = week_delta_mse_bootstrap(
                y_c,
                bil_ctx,
                arc_arm[idx_fix],
                weeks_c,
                draws=int(cfg.bootstrap_draws),
                seed=int(cfg.bootstrap_seed),
            )
            fold_block["placements"][placement] = {
                "bil_context_matched_mse": float(np.mean((bil_ctx - y_c) ** 2)),
                "delta_vs_full_ten_mse": float(wb_ten["delta_mse"]),
                "delta_vs_full_ten_week_bootstrap": wb_ten,
                "delta_vs_arc_arm_mse": float(wb_arc["delta_mse"]),
                "delta_vs_arc_arm_week_bootstrap": wb_arc,
            }
        info["folds"][lab] = fold_block
    return info


def _output_refusal_roots() -> tuple[Path, ...]:
    """Trees an evidence output must stay outside (layout-robust, #639/#644 pattern).

    (a) the current working directory tree, (b) the parent tree of the ``bil``
    package (``src/`` in a checkout, site-packages when pip-installed), and
    (c) the historical checkout repo root (``__file__`` parents[3]).  Detection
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
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--split-root", type=Path, required=True, help="v1-reviewed split root")
    parser.add_argument("--ftaware-root", type=Path, required=True, help="FT-aware v1.1 split root")
    parser.add_argument(
        "--action-ev-dir", type=Path, required=True, help="as-of EBV tables directory"
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        required=True,
        help="evidence output directory (must not exist; outside repo)",
    )
    parser.add_argument(
        "--fixture",
        type=Path,
        default=None,
        help="optional #536 fixture dir (stress ten-arm grading)",
    )
    parser.add_argument(
        "--arc-freeze",
        type=Path,
        default=None,
        help="ARC freeze JSON (pin-verified; default repo docs path)",
    )
    parser.add_argument(
        "--prior-export",
        type=Path,
        default=None,
        help="optional #641 dated export CSV (pin-verified if given)",
    )
    parser.add_argument(
        "--step0-evidence",
        type=Path,
        default=None,
        help="optional archival #550 reproduction evidence JSON",
    )
    parser.add_argument("--bootstrap-draws", type=int, default=BOOTSTRAP_DRAWS)
    parser.add_argument(
        "--no-stress", action="store_true", help="skip Gold/Silver stress folds (debug only)"
    )
    args = parser.parse_args(argv)
    # Fail fast on output location/existence before any input loading.
    resolved_output = Path(args.output_dir).resolve()
    for root in _output_refusal_roots():
        try:
            resolved_output.relative_to(root)
        except ValueError:
            continue
        raise SystemExit(f"output must stay outside the repository: {args.output_dir}")
    if resolved_output.exists():
        raise FileExistsError(f"refusing to overwrite output directory {resolved_output}")
    summary = run_evidence(
        Path(args.data_root).resolve(),
        Path(args.split_root).resolve(),
        Path(args.ftaware_root).resolve(),
        Path(args.action_ev_dir).resolve(),
        resolved_output,
        config=ArcConfig(
            bootstrap_draws=int(args.bootstrap_draws),
            include_stress=not bool(args.no_stress),
            fixture_dir=Path(args.fixture).resolve() if args.fixture else None,
            arc_freeze_path=Path(args.arc_freeze).resolve() if args.arc_freeze else None,
            prior_export_path=Path(args.prior_export).resolve() if args.prior_export else None,
            step0_evidence_path=Path(args.step0_evidence).resolve()
            if args.step0_evidence
            else None,
        ),
    )
    print(
        json.dumps(
            {
                "version": summary["version"],
                "verdict": summary["overall_verdict"]["label"],
                "runtime_seconds": summary["runtime_seconds"],
                "output_dir": str(resolved_output),
                "evidence_sha256": summary.get("evidence_sha256"),
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
