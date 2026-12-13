"""Matched mechanism ablations on the #548 combined rating (#550).

One change per arm against the frozen #548 baseline (same primary folds,
priors, solver, clocks and scoring; everything else fixed):

* ``base``: #548 construction exactly -- daily skill prior offset plus a
  weekly expanding-window ridge residual (``bil.models.m12_luck.fit_effects``,
  ridges 4000/8000), scored on identical regular-season possessions.
* ``credit_redistribution``: OpenRAPM team-credit conservation
  (``bil.models.openrapm.reallocation.hold_team_totals``, imported and reused
  unchanged) applied to the prior-training targets.  The baseline prior line
  is projected so each team's possession-weighted total equals its
  possession-weighted RAPM target total; the blended target is
  ``(1-w)*target + w*projected`` with ``w = credit_weight`` (default 1.0).
  ``w = 0`` returns the baseline targets exactly.
* ``action_value``: ARC possession-scarcity action value (bottom-up EBV).
  Decayed, pseudocount-shrunk, leaf-centered EBV per player at each
  prior-fit season start (strictly earlier games, upstream as-of tables)
  enters the prior-training targets scaled by the published frozen ARC
  scales: ``target + w * s_side * ebv_side`` with ``w = action_weight``
  (default 1.0).  ``w = 0`` returns the baseline targets exactly.
* ``stint_updating``: PULSE-style stint-level residual updating in place of
  the weekly expanding refits.  Directed stint observations (split-ledger
  segments grouped by date and directed lineup) update a diagonal-covariance
  Kalman delta sequentially (``bil.models.pulse.kalman.diag_filter``,
  imported and reused unchanged) with the published primary PULSE theta;
  predictions for a date use the state strictly before that date plus the
  strictly-earlier expanding residual level.  Disabling stint updating
  (``stint_enabled=False``) reproduces the weekly baseline exactly.

Predeclared primary family: the three contrasts arm-vs-base on possession
MSE (actual points, identical keys), pooled over the primary folds, with
week-cluster paired intervals (seed 535) and a Holm correction across the
three tests at alpha 0.05.  Projected game-margin error is secondary and
outside the family.  No combined arm is run: arms are never combined, and
no arm is selected from evaluation slices.

Exclusions honoured here (grep-able in this module): no full-covariance
cohort filter and no multi-model prior stack are used anywhere.
"""

from __future__ import annotations

import argparse
import hashlib
import json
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
from scipy.sparse import csr_matrix  # type: ignore[import-untyped]

from bil.models.m12_impact import (
    HELD_BACK_CHANNELS,
    ImpactConfig,
    PossessionPanel,
    PriorExample,
    PriorFit,
    SkillProvider,
    WalkSkillProvider,
    build_prior_examples,
    default_folds,
    feature_matrix,
    fit_season_targets,
    fit_separate_priors,
    load_possession_panel,
    prior_predict,
)
from bil.models.m12_luck import LuckConfig, build_fractional_design, fit_effects, predict_effects
from bil.models.m12_skills import (
    UNCERTAINTY_HOLDBACK,
    SkillsConfig,
    arm_from_recommendation,
    fit_params,
    iter_walk_evaluations,
    load_ages,
    load_player_games,
    score_targets,
    selection_table,
)
from bil.models.openrapm.reallocation import hold_team_totals
from bil.models.pulse.kalman import Panel as KalmanPanel
from bil.models.pulse.kalman import Theta as KalmanTheta
from bil.models.pulse.kalman import diag_filter

VERSION = "m12-ablations-issue-550-v1"
EVIDENCE_LABEL = "retrospective_proxy_development"
BOOTSTRAP_DRAWS = 10_000
BOOTSTRAP_SEED = 535
HOLM_ALPHA = 0.05
RUNTIME_BUDGET_MULTIPLIER = 3.0
LINEUP_SIZE = 5

BASE_ARM = "base"
CREDIT_ARM = "credit_redistribution"
ACTION_ARM = "action_value"
STINT_ARM = "stint_updating"
ARM_NAMES: tuple[str, ...] = (BASE_ARM, CREDIT_ARM, ACTION_ARM, STINT_ARM)
PRIMARY_CONTRASTS: tuple[str, ...] = (
    "credit_redistribution_vs_base",
    "action_value_vs_base",
    "stint_updating_vs_base",
)
PRIMARY_FOLD_LABELS: tuple[str, ...] = tuple(
    fold.label for fold in default_folds() if not fold.exploratory
)

# Published frozen ARC parameters (docs/research/arc-loki-freeze-v2.json).
ARC_FROZEN_S_O = 1.4627312393064593
ARC_FROZEN_S_D = 2.3293611820619713
ARC_H_BOX_SEASONS = 1.5
ARC_K_EBV = 4000.0
ARC_SEASON_DAYS = 365.25

# Published primary PULSE theta (pulse-current-v1-fit theta-fit.json, primary
# fit; used by every non-drift-season arm in bil.models.pulse.current).
PULSE_THETA_PRIMARY = KalmanTheta(
    sigma2=1.40595440007856,
    q_o=0.0008970503474240409,
    q_d=1.4059544000785592e-07,
    qoff_o=1.4059544000785596e-05,
    qoff_d=0.2539829494438899,
    s0_o=1.2988629391971385,
    s0_d=1.3444331905744413,
)


@dataclass(frozen=True)
class AblationConfig:
    """Frozen #548 settings plus the three single-change arm switches."""

    impact: ImpactConfig = ImpactConfig()
    credit_weight: float = 1.0
    action_weight: float = 1.0
    stint_enabled: bool = True
    bootstrap_draws: int = BOOTSTRAP_DRAWS
    bootstrap_seed: int = BOOTSTRAP_SEED
    holm_alpha: float = HOLM_ALPHA
    runtime_budget_multiplier: float = RUNTIME_BUDGET_MULTIPLIER

    def __post_init__(self) -> None:
        if not 0.0 <= self.credit_weight <= 1.0:
            raise ValueError("credit_weight must lie in [0, 1] (0 is the baseline identity)")
        if not 0.0 <= self.action_weight <= 1.0:
            raise ValueError("action_weight must lie in [0, 1] (0 is the baseline identity)")
        if self.bootstrap_draws <= 0:
            raise ValueError("bootstrap_draws must be positive")

    def luck_config(self) -> LuckConfig:
        return self.impact.luck_config()


# --- Arm A: OpenRAPM team-credit conservation on prior-training targets ----


def credit_blend(
    line: NDArray[np.float64],
    anchor: NDArray[np.float64],
    exposure: NDArray[np.float64],
    weight: float,
) -> NDArray[np.float64]:
    """Blend targets toward the team-total-conserving projection of ``line``.

    At ``weight == 0`` the anchor is returned exactly (the identity arm).
    """
    line = np.asarray(line, dtype=np.float64)
    anchor = np.asarray(anchor, dtype=np.float64)
    if not 0.0 <= weight <= 1.0:
        raise ValueError("credit weight must lie in [0, 1]")
    if weight == 0.0:
        return anchor.copy()
    projected = hold_team_totals(line, anchor, np.asarray(exposure, dtype=np.float64))
    return (1.0 - weight) * anchor + weight * projected


def team_exposure_matrix(
    panel: PossessionPanel, season: int, side: str, player_ids: Sequence[int]
) -> NDArray[np.float64]:
    """Team-by-player fractional possession exposure for one regular season.

    Rows are teams sorted as strings; columns align to ``player_ids``.  Entry
    (team, player) sums segment shares for that player's side in that season.
    """
    if side not in ("offense", "defense"):
        raise ValueError(f"unknown side {side!r}")
    order = [int(p) for p in player_ids]
    pos_of = {pid: i for i, pid in enumerate(order)}
    mask = panel.regular & (panel.season == season)
    seg_mask = mask[panel.seg_possession]
    seg_idx = np.flatnonzero(seg_mask)
    if seg_idx.size == 0:
        raise ValueError(f"no segments in season {season}")
    poss = panel.seg_possession[seg_idx]
    teams_arr = panel.offense_team if side == "offense" else panel.defense_team
    team_of_seg = np.array([str(teams_arr[int(p)]) for p in poss], dtype=object)
    teams = sorted(set(team_of_seg.tolist()))
    team_row = {t: i for i, t in enumerate(teams)}
    rows = np.array([team_row[t] for t in team_of_seg], dtype=np.int64)
    lineups = panel.seg_offense if side == "offense" else panel.seg_defense
    lineup = np.asarray(lineups, dtype=np.int64)[seg_idx]
    panel_pos = np.searchsorted(np.array(panel.player_ids, dtype=np.int64), lineup)
    global_to_order = np.full(len(panel.player_ids), -1, dtype=np.int64)
    for pid, i in pos_of.items():
        j = int(np.searchsorted(panel.player_ids, pid))
        if j < len(panel.player_ids) and panel.player_ids[j] == pid:
            global_to_order[j] = i
    cols = global_to_order[panel_pos]
    keep = cols >= 0
    flat = (np.repeat(rows, LINEUP_SIZE) * len(order) + cols.ravel())[keep.ravel()]
    weights = np.repeat(np.asarray(panel.seg_share, dtype=np.float64)[seg_idx], LINEUP_SIZE)[
        keep.ravel()
    ]
    counts = np.bincount(flat, weights=weights, minlength=len(teams) * len(order))
    return counts.reshape(len(teams), len(order))


def credit_adjusted_examples(
    examples: Sequence[PriorExample],
    panel: PossessionPanel,
    baseline_fit: PriorFit,
    weight: float,
) -> list[PriorExample]:
    """Arm A targets: baseline prior line projected to conserve team totals.

    Per prior-fit season and side: ``line`` is the baseline prior prediction
    at the season-start skill snapshot, ``anchor`` is the RAPM target, and the
    new target is ``credit_blend(line, anchor, team_exposure, weight)``.
    """
    if weight == 0.0:
        return list(examples)
    out = list(examples)
    seasons = sorted({int(e.season) for e in examples})
    for season in seasons:
        idxs = [i for i, e in enumerate(examples) if int(e.season) == season]
        subset = [examples[i] for i in idxs]
        values = np.vstack([e.features for e in subset]).astype(np.float64)
        line_off, line_def = prior_predict(baseline_fit, values)
        player_ids = [int(e.player_id) for e in subset]
        new_off = credit_blend(
            line_off,
            np.array([e.target_off for e in subset], dtype=np.float64),
            team_exposure_matrix(panel, season, "offense", player_ids),
            weight,
        )
        new_def = credit_blend(
            line_def,
            np.array([e.target_def for e in subset], dtype=np.float64),
            team_exposure_matrix(panel, season, "defense", player_ids),
            weight,
        )
        for k, i in enumerate(idxs):
            out[i] = replace(subset[k], target_off=float(new_off[k]), target_def=float(new_def[k]))
    return out


# --- Arm B: ARC action value (decayed EBV) on prior-training targets -------


@dataclass(frozen=True)
class EbvGameRows:
    """Player-game EBV leaf totals (upstream as-of tables), date-sorted."""

    day: NDArray[np.int64]
    player_id: NDArray[np.int64]
    o_poss: NDArray[np.float64]
    d_poss: NDArray[np.float64]
    leaves: NDArray[np.float64]  # (n, 8): O(sel, conv, gen, ret), D(sel, conv, gen, ret)


def decayed_ebv_at(
    rows: EbvGameRows,
    player_ids: Sequence[int],
    cutoff_ord: int,
    *,
    h_box_seasons: float = ARC_H_BOX_SEASONS,
    k_ebv: float = ARC_K_EBV,
) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """Decayed, shrunk, leaf-centered EBV per 100 at ``cutoff_ord`` (strictly earlier).

    Replicates the upstream ``compute_decayed_ebv_leaves`` aggregation
    (``bil.models.arc_loki.arc``) on already-loaded rows: exponential decay
    with half-life ``h_box_seasons``, pseudocount ``k_ebv`` per side, then
    possession-weighted centering of each leaf over active players.
    Returns (offense_ebv, defense_ebv) per 100 aligned to ``player_ids``.
    """
    players = np.array([int(p) for p in player_ids], dtype=np.int64)
    n_players = int(players.size)
    leaves_out = np.zeros((n_players, 8), dtype=np.float64)
    o_w = np.zeros(n_players, dtype=np.float64)
    d_w = np.zeros(n_players, dtype=np.float64)
    end = int(np.searchsorted(rows.day, cutoff_ord, side="left"))
    if end == 0 or n_players == 0:
        return np.zeros(n_players), np.zeros(n_players)
    days = rows.day[:end]
    pids = rows.player_id[:end]
    idx = np.searchsorted(players, pids)
    valid = (idx < n_players) & (players[np.minimum(idx, n_players - 1)] == pids)
    if not np.any(valid):
        return np.zeros(n_players), np.zeros(n_players)
    v_idx = idx[valid]
    age_seasons = (float(cutoff_ord) - days[valid].astype(np.float64)) / ARC_SEASON_DAYS
    decay = np.power(0.5, age_seasons / float(h_box_seasons))
    np.add.at(o_w, v_idx, rows.o_poss[:end][valid] * decay)
    np.add.at(d_w, v_idx, rows.d_poss[:end][valid] * decay)
    weighted = rows.leaves[:end][valid] * decay[:, None]
    for c in range(8):
        np.add.at(leaves_out[:, c], v_idx, weighted[:, c])
    o_scale = np.where(o_w > 0.0, 100.0 / (o_w + k_ebv), 0.0)
    d_scale = np.where(d_w > 0.0, 100.0 / (d_w + k_ebv), 0.0)
    leaves_out[:, 0:4] *= o_scale[:, None]
    leaves_out[:, 4:8] *= d_scale[:, None]
    o_sum = float(o_w.sum())
    d_sum = float(d_w.sum())
    if o_sum > 0.0:
        active = o_w > 0.0
        means = (o_w @ leaves_out[:, 0:4]) / o_sum
        leaves_out[active, 0:4] -= means[None, :]
    if d_sum > 0.0:
        active = d_w > 0.0
        means = (d_w @ leaves_out[:, 4:8]) / d_sum
        leaves_out[active, 4:8] -= means[None, :]
    return (
        np.asarray(leaves_out[:, 0:4].sum(axis=1), dtype=np.float64),
        np.asarray(leaves_out[:, 4:8].sum(axis=1), dtype=np.float64),
    )


def action_adjusted_examples(
    examples: Sequence[PriorExample],
    ebv_by_season: Mapping[int, Mapping[int, tuple[float, float]]],
    weight: float,
) -> list[PriorExample]:
    """Arm B targets: ``target + w * s_side * ebv_side`` (frozen ARC scales).

    ``ebv_by_season`` maps a prior-fit season to player_id -> (off, def) EBV
    per 100 at that season's start (strictly earlier games).  Players without
    an EBV entry get zero adjustment.  ``weight == 0`` is the exact identity.
    """
    if weight == 0.0:
        return list(examples)
    out: list[PriorExample] = []
    for e in examples:
        ebv = ebv_by_season.get(int(e.season), {}).get(int(e.player_id), (0.0, 0.0))
        out.append(
            replace(
                e,
                target_off=float(e.target_off + weight * ARC_FROZEN_S_O * ebv[0]),
                target_def=float(e.target_def + weight * ARC_FROZEN_S_D * ebv[1]),
            )
        )
    return out


def load_ebv_rows(action_ev_dir: Path, seasons: Sequence[int]) -> EbvGameRows:
    """Load upstream as-of EBV player-game rows for ``seasons`` (real-data path).

    Fails closed if the directory/tables or the parquet reader are missing;
    pricing must predate each row's season (the upstream as-of contract).
    """
    # Upstream as-of tables have gaps (e.g. no 2011/2013/2017 file); like the
    # upstream loader, existing tables are used and absent seasons contribute
    # no rows.  Failing closed applies only when nothing is present.
    paths = [p for p in (action_ev_dir / f"{int(s)}.parquet" for s in seasons) if p.is_file()]
    if not paths:
        raise FileNotFoundError(f"no as-of EBV tables found under {action_ev_dir}")
    try:
        import duckdb
    except ImportError as exc:  # pragma: no cover - exercised only without the pilot extra
        raise ImportError(
            "loading as-of EBV tables requires the pilot extra (duckdb); "
            "install it or run the synthetic tests only"
        ) from exc
    sql_paths = ", ".join(f"'{p}'" for p in paths)
    with duckdb.connect() as con:
        rows = con.execute(
            f"""
            SELECT CAST(game_date AS DATE), CAST(player_id AS BIGINT),
                   season, pricing_season, o_poss, d_poss,
                   o_shot_selection, o_shot_conversion, o_poss_generation, o_poss_retention,
                   d_shot_selection, d_shot_conversion, d_poss_generation, d_poss_retention
            FROM read_parquet([{sql_paths}])
            ORDER BY game_date, player_id
            """
        ).fetchall()
    n = len(rows)
    day = np.empty(n, dtype=np.int64)
    pid = np.empty(n, dtype=np.int64)
    o_poss = np.empty(n, dtype=np.float64)
    d_poss = np.empty(n, dtype=np.float64)
    leaves = np.empty((n, 8), dtype=np.float64)
    for i, r in enumerate(rows):
        if int(r[3]) >= int(r[2]):
            raise ValueError("as-of EBV row uses pricing from its own or a later season")
        day[i] = r[0].toordinal()
        pid[i] = int(r[1])
        o_poss[i] = float(r[4])
        d_poss[i] = float(r[5])
        leaves[i, :] = [float(v) for v in r[6:14]]
    return EbvGameRows(day=day, player_id=pid, o_poss=o_poss, d_poss=d_poss, leaves=leaves)


# --- Fold context and shared prediction evaluators --------------------------


@dataclass
class FoldContext:
    fold: Any  # bil.models.m12_impact.FoldSpec
    player_ids: tuple[int, ...]
    row_global: NDArray[np.int64]
    design: csr_matrix
    y: NDArray[np.float64]
    known: NDArray[np.int64]
    season: NDArray[np.int64]
    week: NDArray[np.int64]
    game: NDArray[np.int64]
    offense_team: NDArray[Any]
    defense_team: NDArray[Any]
    seg_poss_local: NDArray[np.int64]
    seg_share: NDArray[np.float64]
    seg_off_pos: NDArray[np.int64]
    seg_def_pos: NDArray[np.int64]
    seg_off_id: NDArray[np.int64]
    seg_def_id: NDArray[np.int64]
    seg_date: NDArray[np.int64]
    seg_season: NDArray[np.int64]
    eval_mask: NDArray[np.bool_]
    seg_by_date: dict[int, NDArray[np.int64]] = field(default_factory=dict)


def build_fold_context(panel: PossessionPanel, fold: Any) -> FoldContext:
    """Fold-local arrays/design identical in construction to the #548 fold walk."""
    fold_mask = (
        panel.regular
        & (panel.season >= int(fold.residual_start_season))
        & (panel.season <= int(fold.eval_season))
    )
    rows = np.flatnonzero(fold_mask)
    if rows.size == 0:
        raise ValueError(f"fold {fold.label}: no possessions")
    global_to_local = np.full(len(panel.season), -1, dtype=np.int64)
    global_to_local[rows] = np.arange(rows.size)
    seg_mask = fold_mask[panel.seg_possession]
    seg_local = global_to_local[panel.seg_possession[seg_mask]]
    seg_share = np.asarray(panel.seg_share, dtype=np.float64)[seg_mask]
    seg_off = np.asarray(panel.seg_offense, dtype=np.int64)[seg_mask]
    seg_def = np.asarray(panel.seg_defense, dtype=np.int64)[seg_mask]
    design = build_fractional_design(
        seg_local, seg_share, seg_off, seg_def, panel.player_ids, int(rows.size)
    )
    players = np.array(panel.player_ids, dtype=np.int64)
    seg_off_pos = np.searchsorted(players, seg_off)
    seg_def_pos = np.searchsorted(players, seg_def)
    known = np.asarray(panel.known_ord, dtype=np.int64)[rows]
    seasons = np.asarray(panel.season, dtype=np.int64)[rows]
    seg_date = known[seg_local]
    order = np.argsort(seg_date, kind="stable")
    uniq, starts = np.unique(seg_date[order], return_index=True)
    seg_by_date: dict[int, NDArray[np.int64]] = {}
    for gi, dord in enumerate(uniq.tolist()):
        lo = int(starts[gi])
        hi = int(starts[gi + 1]) if gi + 1 < len(starts) else len(order)
        seg_by_date[int(dord)] = order[lo:hi]
    return FoldContext(
        fold=fold,
        player_ids=tuple(int(p) for p in panel.player_ids),
        row_global=rows,
        design=design,
        y=np.asarray(panel.y_pp100, dtype=np.float64)[rows],
        known=known,
        season=seasons,
        week=np.asarray(panel.week_ord, dtype=np.int64)[rows],
        game=np.asarray(panel.game_code, dtype=np.int64)[rows],
        offense_team=np.asarray(panel.offense_team, dtype=object)[rows],
        defense_team=np.asarray(panel.defense_team, dtype=object)[rows],
        seg_poss_local=seg_local,
        seg_share=seg_share,
        seg_off_pos=np.asarray(seg_off_pos, dtype=np.int64),
        seg_def_pos=np.asarray(seg_def_pos, dtype=np.int64),
        seg_off_id=seg_off,
        seg_def_id=seg_def,
        seg_date=seg_date,
        seg_season=seasons[seg_local],
        eval_mask=seasons == int(fold.eval_season),
        seg_by_date=seg_by_date,
    )


@dataclass
class FeatureBatch:
    needed_ids: tuple[int, ...]
    values: NDArray[np.float64]
    seg_idx: NDArray[np.int64]
    off_idx: NDArray[np.int64]  # (segments, 5) indices into needed_ids
    def_idx: NDArray[np.int64]


def build_feature_cache(ctx: FoldContext, provider: SkillProvider) -> dict[int, FeatureBatch]:
    """Daily skill-feature rows for appearing players, in nondecreasing date order."""
    cache: dict[int, FeatureBatch] = {}
    dates = sorted(ctx.seg_by_date)
    for gi, dord in enumerate(dates):
        segs = ctx.seg_by_date[dord]
        needed = sorted(
            set(ctx.seg_off_id[segs].ravel().tolist()) | set(ctx.seg_def_id[segs].ravel().tolist())
        )
        needed_arr = np.array(needed, dtype=np.int64)
        day = date.fromordinal(int(dord))
        feats = [provider.features(str(int(pid)), day) for pid in needed]
        values = feature_matrix(feats)
        lookup = np.searchsorted(needed_arr, ctx.seg_off_id[segs])
        lookup_def = np.searchsorted(needed_arr, ctx.seg_def_id[segs])
        cache[int(dord)] = FeatureBatch(
            needed_ids=tuple(int(p) for p in needed),
            values=values,
            seg_idx=segs,
            off_idx=np.asarray(lookup, dtype=np.int64),
            def_idx=np.asarray(lookup_def, dtype=np.int64),
        )
        if gi + 1 < len(dates):
            provider.evict_before(date.fromordinal(int(dates[gi + 1])))
    return cache


def compute_prior_offset(
    ctx: FoldContext, cache: Mapping[int, FeatureBatch], prior_fit: PriorFit
) -> NDArray[np.float64]:
    """Per-possession daily prior offset (offense sum minus defense sum)."""
    offset = np.zeros(int(ctx.y.size), dtype=np.float64)
    for dord, batch in cache.items():
        off_pred, def_pred = prior_predict(prior_fit, batch.values)
        contrib = batch.seg_idx
        seg_off_contrib = ctx.seg_share[contrib] * off_pred[batch.off_idx].sum(axis=1)
        seg_def_contrib = ctx.seg_share[contrib] * def_pred[batch.def_idx].sum(axis=1)
        np.add.at(offset, ctx.seg_poss_local[contrib], seg_off_contrib - seg_def_contrib)
    return offset


def weekly_predictions(
    ctx: FoldContext, prior_offset: NDArray[np.float64], config: AblationConfig
) -> tuple[NDArray[np.float64], dict[str, Any]]:
    """#548 weekly expanding residual refits on ``y - prior_offset``.

    This is the baseline residual path: same solver, ridges, weekly
    checkpoints (first eval date of each Eastern week, training strictly
    before the checkpoint) as ``bil.models.m12_impact.evaluate_fold``.
    """
    started = time.perf_counter()
    pred = np.full(int(ctx.y.size), np.nan, dtype=np.float64)
    luck_cfg = config.luck_config()
    fits = 0
    for week_ord in sorted(int(w) for w in np.unique(ctx.week[ctx.eval_mask]).tolist()):
        week_rows = np.flatnonzero(ctx.eval_mask & (ctx.week == week_ord))
        checkpoint_ord = int(np.min(ctx.known[week_rows]))
        train_mask = ctx.known < checkpoint_ord
        train_rows = np.flatnonzero(train_mask)
        if train_rows.size == 0:
            raise ValueError(f"fold {ctx.fold.label}: empty training window at week {week_ord}")
        intercept, effects = fit_effects(
            ctx.design[train_mask].tocsr(),
            ctx.player_ids,
            ctx.y[train_rows] - prior_offset[train_rows],
            luck_cfg,
        )
        pred[week_rows] = prior_offset[week_rows] + predict_effects(
            intercept, effects, ctx.design[week_rows].tocsr()
        )
        fits += 1
    if not np.all(np.isfinite(pred[ctx.eval_mask])):
        raise ValueError(f"fold {ctx.fold.label}: weekly predictions incomplete on eval rows")
    return pred, {
        "cadence": "weekly_expanding_refit",
        "n_fits": int(fits),
        "seconds": round(time.perf_counter() - started, 6),
    }


def _directed_stint_observations(
    ctx: FoldContext, resid: NDArray[np.float64]
) -> tuple[KalmanPanel, NDArray[np.int64], NDArray[np.float64]]:
    """Directed stint obs from split-ledger segments grouped by date+lineup.

    Segments sharing a date and directed five (offense tuple, defense tuple)
    form one observation with ``n`` = summed fractional shares and ``z`` the
    share-weighted mean residual per 100 possessions.  Also returns the
    strictly-earlier expanding level per unique date.
    """
    seg_resid = resid[ctx.seg_poss_local]
    keys = np.column_stack(
        [
            ctx.seg_date,
            ctx.seg_off_pos,
            ctx.seg_def_pos,
        ]
    )
    uniq, inverse = np.unique(keys, axis=0, return_inverse=True)
    inverse = np.asarray(inverse).ravel()
    n_obs = int(uniq.shape[0])
    weights = np.bincount(inverse, weights=ctx.seg_share, minlength=n_obs)
    zsum = np.bincount(inverse, weights=ctx.seg_share * seg_resid, minlength=n_obs)
    z = zsum / np.where(weights > 0, weights, 1.0)
    dates = uniq[:, 0].astype(np.int64)
    # Season per obs from its first segment.
    first_seg = np.zeros(n_obs, dtype=np.int64)
    seen_obs = np.zeros(n_obs, dtype=bool)
    n_seen = 0
    for si, oi in enumerate(inverse.tolist()):
        if not seen_obs[oi]:
            seen_obs[oi] = True
            first_seg[oi] = si
            n_seen += 1
            if n_seen >= n_obs:
                break
    seasons = ctx.seg_season[first_seg].astype(np.int64)
    # Center z by the strictly-earlier expanding residual level per date
    # (the PULSE mu_d construction); without this the delta state would
    # absorb the ~110pp100 level and double-count it at prediction time.
    # On the first window date (no earlier rows) that date's own mean centers
    # its training observations; predictions on that date still use level 0.
    uniq_dates_all, date_inv_all = np.unique(ctx.known, return_inverse=True)
    date_inv_all = np.asarray(date_inv_all).ravel()
    _sums = np.bincount(date_inv_all, weights=resid, minlength=int(uniq_dates_all.size))
    _ns = np.bincount(date_inv_all, minlength=int(uniq_dates_all.size)).astype(np.float64)
    _cum_s = np.concatenate([[0.0], np.cumsum(_sums)])
    _cum_n = np.concatenate([[0.0], np.cumsum(_ns)])
    _before = _cum_n[:-1]
    _lvl = np.where(_before > 0, _cum_s[:-1] / np.where(_before > 0, _before, 1.0), 0.0)
    _first = _before <= 0
    _lvl[_first] = (_sums / np.where(_ns > 0, _ns, 1.0))[_first]
    _level_by_date_all = {int(d): float(v) for d, v in zip(uniq_dates_all.tolist(), _lvl.tolist())}
    z = z - np.array([_level_by_date_all.get(int(d), 0.0) for d in dates])
    # Zero-share segments form empty groups; the filter requires n > 0.
    keep = weights > 0
    if not np.all(keep):
        dates = dates[keep]
        uniq = uniq[keep]
        z = z[keep]
        weights = weights[keep]
        seasons = seasons[keep]
    n_players = (int(ctx.design.shape[1]) - 1) // 2
    panel = KalmanPanel(
        date=dates,
        season=seasons,
        batch=dates.copy(),
        offense=np.asarray(uniq[:, 1:6], dtype=np.int64),
        defense=np.asarray(uniq[:, 6:11], dtype=np.int64),
        z=np.asarray(z, dtype=np.float64),
        n=np.asarray(weights, dtype=np.float64),
        players=n_players,
        include=None,
    )
    # Strictly-earlier expanding level per unique possession date.
    uniq_dates, date_inverse = np.unique(ctx.known, return_inverse=True)
    date_inverse = np.asarray(date_inverse).ravel()
    per_date_sum = np.bincount(date_inverse, weights=resid, minlength=int(uniq_dates.size))
    per_date_n = np.bincount(date_inverse, minlength=int(uniq_dates.size)).astype(np.float64)
    cum_sum = np.concatenate([[0.0], np.cumsum(per_date_sum)])
    cum_n = np.concatenate([[0.0], np.cumsum(per_date_n)])
    levels = np.where(cum_n[:-1] > 0, cum_sum[:-1] / np.where(cum_n[:-1] > 0, cum_n[:-1], 1.0), 0.0)
    level_by_date = {int(d): float(v) for d, v in zip(uniq_dates.tolist(), levels.tolist())}
    return panel, dates, np.array([level_by_date.get(int(d), 0.0) for d in dates])


def stint_predictions(
    ctx: FoldContext,
    prior_offset: NDArray[np.float64],
    config: AblationConfig,
    *,
    theta: KalmanTheta = PULSE_THETA_PRIMARY,
) -> tuple[NDArray[np.float64], dict[str, Any]]:
    """PULSE-style diagonal stint-Kalman residual predictions (arm C).

    The state snapshot for a date is taken before that date's stint updates,
    so a possession is scored only from strictly earlier stints.  When stint
    updating is disabled this delegates to the weekly baseline exactly.
    """
    if not config.stint_enabled:
        pred, info = weekly_predictions(ctx, prior_offset, config)
        info = dict(info)
        info["cadence"] = "weekly_expanding_refit_stint_disabled_identity"
        info["stint_enabled"] = False
        return pred, info
    started = time.perf_counter()
    resid = ctx.y - prior_offset
    obs_panel, _obs_dates, _obs_levels = _directed_stint_observations(ctx, resid)
    snapshots: dict[int, NDArray[np.float64]] = {}

    def _snapshot(
        day: int,
        season: int,
        delta: NDArray[np.float64],
        var: NDArray[np.float64],
        seen: NDArray[np.bool_],
    ) -> None:
        snapshots[int(day)] = np.array(delta, dtype=np.float64)

    diag_filter(obs_panel, theta, snapshot=_snapshot)
    # Level per possession date (strictly earlier expanding mean of resid).
    uniq_dates, date_inverse = np.unique(ctx.known, return_inverse=True)
    date_inverse = np.asarray(date_inverse).ravel()
    per_date_sum = np.bincount(date_inverse, weights=resid, minlength=int(uniq_dates.size))
    per_date_n = np.bincount(date_inverse, minlength=int(uniq_dates.size)).astype(np.float64)
    cum_sum = np.concatenate([[0.0], np.cumsum(per_date_sum)])
    cum_n = np.concatenate([[0.0], np.cumsum(per_date_n)])
    level_arr = np.where(
        cum_n[:-1] > 0, cum_sum[:-1] / np.where(cum_n[:-1] > 0, cum_n[:-1], 1.0), 0.0
    )
    level_by_poss = level_arr[date_inverse]
    pred = prior_offset + level_by_poss
    zero_delta = np.zeros((2, obs_panel.players), dtype=np.float64)
    for dord, segs in ctx.seg_by_date.items():
        delta = snapshots.get(int(dord), zero_delta)
        if delta.shape[1] != obs_panel.players:
            delta = zero_delta
        contrib = ctx.seg_share[segs] * (
            delta[0][ctx.seg_off_pos[segs]].sum(axis=1)
            - delta[1][ctx.seg_def_pos[segs]].sum(axis=1)
        )
        np.add.at(pred, ctx.seg_poss_local[segs], contrib)
    if not np.all(np.isfinite(pred[ctx.eval_mask])):
        raise ValueError(f"fold {ctx.fold.label}: stint predictions incomplete on eval rows")
    return pred, {
        "cadence": "stint_diagonal_kalman_daily_batches",
        "stint_enabled": True,
        "n_directed_stint_observations": int(obs_panel.z.size),
        "theta_source": "published primary PULSE theta (pulse-current-v1-fit)",
        "seconds": round(time.perf_counter() - started, 6),
    }


# --- Statistics: paired week bootstrap, Holm, margins, verdicts -----------


def _cluster_delta_bootstrap(
    d2: NDArray[np.float64],
    counts: NDArray[np.float64],
    codes: NDArray[np.int64],
    draws: int,
    seed: int,
) -> tuple[float, list[float], NDArray[np.float64]]:
    """Week-cluster paired MSE-delta bootstrap from cluster sufficient totals."""
    uniq, inverse = np.unique(codes, return_inverse=True)
    inverse = np.asarray(inverse).ravel()
    k = int(uniq.size)
    cl_d2 = np.bincount(inverse, weights=d2, minlength=k)
    cl_n = np.bincount(inverse, weights=counts, minlength=k)
    total_n = float(cl_n.sum())
    point = float(cl_d2.sum() / total_n) if total_n > 0 else 0.0
    rng = np.random.default_rng(int(seed))
    probs = np.full(k, 1.0 / k)
    boot = np.empty(int(draws), dtype=np.float64)
    done = 0
    while done < draws:
        take = min(500, int(draws) - done)
        picks = rng.multinomial(k, probs, size=take)
        denom = picks @ cl_n
        boot[done : done + take] = np.where(
            denom > 0, (picks @ cl_d2) / np.where(denom > 0, denom, 1.0), 0.0
        )
        done += take
    lo, hi = np.percentile(boot, [2.5, 97.5])
    return point, [float(lo), float(hi)], boot


def paired_mse_contrast(
    y: NDArray[np.float64],
    candidate: NDArray[np.float64],
    control: NDArray[np.float64],
    codes: NDArray[np.int64],
    *,
    draws: int = BOOTSTRAP_DRAWS,
    seed: int = BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """Paired possession-MSE delta with week-cluster CI and two-sided p."""
    y = np.asarray(y, dtype=np.float64)
    candidate = np.asarray(candidate, dtype=np.float64)
    control = np.asarray(control, dtype=np.float64)
    if y.size == 0:
        return {"delta_mse": None, "ci95": None, "p_two_sided": None, "n": 0}
    d2 = (candidate - y) ** 2 - (control - y) ** 2
    point, ci, boot = _cluster_delta_bootstrap(
        d2, np.ones(y.size), np.asarray(codes, dtype=np.int64), int(draws), int(seed)
    )
    p_ge = (float(np.count_nonzero(boot >= 0)) + 1.0) / (float(draws) + 1.0)
    p_le = (float(np.count_nonzero(boot <= 0)) + 1.0) / (float(draws) + 1.0)
    p_two = min(1.0, 2.0 * min(p_ge, p_le))
    return {
        "delta_mse": float(point),
        "ci95": ci,
        "p_two_sided": float(p_two),
        "n": int(y.size),
        "clusters": int(np.unique(codes).size),
        "candidate_mse": float(np.mean((candidate - y) ** 2)),
        "control_mse": float(np.mean((control - y) ** 2)),
    }


def holm_adjust(p_values: Mapping[str, float], alpha: float = HOLM_ALPHA) -> dict[str, Any]:
    """Holm step-down adjustment over the predeclared primary family."""
    items = sorted(p_values.items(), key=lambda kv: kv[1])
    m = len(items)
    adjusted: dict[str, float] = {}
    running = 0.0
    reject: dict[str, bool] = {}
    for i, (name, p) in enumerate(items):
        adj = min(1.0, float(m - i) * float(p))
        running = max(running, adj)
        adjusted[name] = float(running)
        reject[name] = bool(running <= float(alpha))
    return {
        "alpha": float(alpha),
        "family_size": int(m),
        "raw_p": {k: float(v) for k, v in p_values.items()},
        "holm_adjusted_p": adjusted,
        "reject_at_alpha": reject,
    }


def game_margins(
    y_pp100: NDArray[np.float64],
    pred_pp100: NDArray[np.float64],
    games: NDArray[np.int64],
    offense_team: NDArray[Any],
    defense_team: NDArray[Any],
) -> tuple[NDArray[np.int64], NDArray[np.float64], NDArray[np.float64]]:
    """Per-game margins (actual points) by summing possession points per team.

    Orientation: the reference team is the smaller team id (string order) in
    each game; margin = reference points - other points.  Flipping a game's
    orientation flips both margins and leaves squared error unchanged, so the
    aggregation is identical for every arm.  Predictions already carry the
    #548 checkpoint intercept and centered effects (recentering preserves
    every possession prediction), so no further adjustment is applied.
    """
    order = np.argsort(np.asarray(games), kind="stable")
    games_sorted = np.asarray(games)[order]
    uniq, starts = np.unique(games_sorted, return_index=True)
    out_games: list[int] = []
    out_actual: list[float] = []
    out_pred: list[float] = []
    off_sorted = np.asarray(offense_team, dtype=object)[order]
    def_sorted = np.asarray(defense_team, dtype=object)[order]
    y_sorted = np.asarray(y_pp100, dtype=np.float64)[order]
    p_sorted = np.asarray(pred_pp100, dtype=np.float64)[order]
    for gi, gid in enumerate(uniq.tolist()):
        lo = int(starts[gi])
        hi = int(starts[gi + 1]) if gi + 1 < len(starts) else len(order)
        teams = sorted(
            {str(t) for t in off_sorted[lo:hi].tolist()}
            | {str(t) for t in def_sorted[lo:hi].tolist()}
        )
        if len(teams) != 2:
            continue
        ref = teams[0]
        is_ref = np.array([str(t) == ref for t in off_sorted[lo:hi]], dtype=bool)
        sign = np.where(is_ref, 1.0, -1.0)
        out_games.append(int(gid))
        out_actual.append(float(np.sum(sign * y_sorted[lo:hi]) / 100.0))
        out_pred.append(float(np.sum(sign * p_sorted[lo:hi]) / 100.0))
    return (
        np.array(out_games, dtype=np.int64),
        np.array(out_actual, dtype=np.float64),
        np.array(out_pred, dtype=np.float64),
    )


def margin_contrast(
    actual: NDArray[np.float64],
    candidate: NDArray[np.float64],
    control: NDArray[np.float64],
    *,
    draws: int = BOOTSTRAP_DRAWS,
    seed: int = BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """Secondary paired margin-MSE contrast, games as clusters (one obs each)."""
    codes = np.arange(int(actual.size), dtype=np.int64)
    result = paired_mse_contrast(actual, candidate, control, codes, draws=draws, seed=seed)
    result["candidate_rmse"] = (
        float(np.sqrt(result["candidate_mse"])) if result.get("candidate_mse") is not None else None
    )
    result["control_rmse"] = (
        float(np.sqrt(result["control_mse"])) if result.get("control_mse") is not None else None
    )
    return result


def arm_verdict(
    contrast_name: str,
    pooled: Mapping[str, Any],
    holm: Mapping[str, Any],
    per_season_deltas: Mapping[str, float | None],
    runtime_multiplier: float,
    config: AblationConfig,
) -> dict[str, Any]:
    """Falsification verdict: retain only with repeatable, in-budget gain."""
    delta = pooled.get("delta_mse")
    signs = [v for v in per_season_deltas.values() if v is not None]
    consistent = bool(signs) and all(float(v) < 0 for v in signs)
    significant = bool(holm.get("reject_at_alpha", {}).get(contrast_name, False))
    within_budget = bool(runtime_multiplier <= config.runtime_budget_multiplier)
    if not isinstance(delta, float) or delta >= 0 or not consistent:
        verdict = "drop_no_repeatable_incremental_value"
    elif not within_budget:
        verdict = "drop_over_runtime_budget"
    elif not significant:
        verdict = "drop_not_significant_after_holm"
    else:
        verdict = "retain_candidate"
    return {
        "contrast": contrast_name,
        "verdict": verdict,
        "pooled_delta_mse": delta,
        "pooled_ci95": pooled.get("ci95"),
        "holm_adjusted_p": holm.get("holm_adjusted_p", {}).get(contrast_name),
        "raw_p": holm.get("raw_p", {}).get(contrast_name),
        "per_season_delta_mse": {k: v for k, v in per_season_deltas.items()},
        "sign_consistent_negative": consistent,
        "runtime_multiplier_vs_base": float(runtime_multiplier),
        "runtime_budget_multiplier": float(config.runtime_budget_multiplier),
        "within_budget": within_budget,
    }


# --- Real-data orchestration ------------------------------------------------


@dataclass
class ArmFoldResult:
    label: str
    arm: str
    y: NDArray[np.float64]
    pred: NDArray[np.float64]
    weeks: NDArray[np.int64]
    games: NDArray[np.int64]
    offense_team: NDArray[Any]
    defense_team: NDArray[Any]
    seconds: float
    info: dict[str, Any] = field(default_factory=dict)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def run_evidence(
    data_root: Path,
    split_root: Path,
    action_ev_dir: Path,
    *,
    fold_labels: Sequence[str] | None = None,
    config: AblationConfig | None = None,
) -> dict[str, Any]:
    """Pinned replay: shared #548 prep once, then four matched arms per fold."""
    cfg = config or AblationConfig()
    started = time.perf_counter()
    prep_started = time.perf_counter()
    skills_cfg = SkillsConfig()
    load_seasons = tuple(range(skills_cfg.history_start_season, 2026))
    rows, load_info = load_player_games(data_root, load_seasons)
    ages, age_info = load_ages(data_root)
    fit = fit_params(rows, ages=ages, config=skills_cfg)
    scored = score_targets(
        iter_walk_evaluations(
            rows,
            fit.params,
            ages=ages,
            age_factors=fit.age_factors,
            eval_seasons=(2021, 2022),
            config=skills_cfg,
        ),
        draws=int(cfg.impact.bootstrap_draws),
        seed=int(cfg.impact.bootstrap_seed),
        config=skills_cfg,
    )
    table = selection_table(scored, fit)
    selection_map = {
        name: arm_from_recommendation(str(entry["selection_recommendation"]))
        for name, entry in table.items()
    }
    uncertainty_map = {name: str(entry["uncertainty_selection"]) for name, entry in table.items()}
    recomputed_holdbacks = sorted(
        name for name, status in uncertainty_map.items() if status == UNCERTAINTY_HOLDBACK
    )
    if recomputed_holdbacks != sorted(HELD_BACK_CHANNELS):
        raise ValueError(
            "recomputed #546 holdbacks differ from the frozen exclusion list: "
            f"{recomputed_holdbacks} != {list(HELD_BACK_CHANNELS)}"
        )
    del scored, table

    panel, panel_audits = load_possession_panel(data_root, split_root, tuple(range(2019, 2026)))
    targets_by_season = {
        season: fit_season_targets(panel, season, cfg.impact) for season in (2019, 2020, 2021, 2022)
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
        panel, examples_provider, targets_by_season, (2019, 2020, 2021, 2022)
    )
    del examples_provider
    prep_seconds = round(time.perf_counter() - prep_started, 6)
    print(f"[ablations] shared prep done in {prep_seconds:.1f}s", flush=True)

    # Arm B inputs: decayed EBV at each prior-fit season start (strictly earlier).
    ebv_started = time.perf_counter()
    ebv_rows = load_ebv_rows(action_ev_dir, tuple(range(2005, 2023)))
    ebv_by_season: dict[int, dict[int, tuple[float, float]]] = {}
    for season in (2019, 2020, 2021, 2022):
        mask = panel.regular & (panel.season == season)
        origin_ord = int(np.min(panel.known_ord[mask]))
        ebv_off, ebv_def = decayed_ebv_at(ebv_rows, panel.player_ids, origin_ord)
        ebv_by_season[season] = {
            int(pid): (float(ebv_off[i]), float(ebv_def[i]))
            for i, pid in enumerate(panel.player_ids)
        }
    ebv_seconds = round(time.perf_counter() - ebv_started, 6)
    print(f"[ablations] EBV load/aggregate done in {ebv_seconds:.1f}s", flush=True)
    del ebv_rows

    folds = default_folds()
    wanted = list(fold_labels) if fold_labels else list(PRIMARY_FOLD_LABELS)
    fold_results: dict[str, dict[str, ArmFoldResult]] = {}
    fold_summaries: dict[str, Any] = {}
    for fold in folds:
        if fold.label not in wanted:
            continue
        fold_started = time.perf_counter()
        examples_for_fold = [e for e in all_examples if e.season in fold.prior_seasons]
        baseline_fit = fit_separate_priors(examples_for_fold, cfg.impact)
        credit_examples = credit_adjusted_examples(
            examples_for_fold, panel, baseline_fit, cfg.credit_weight
        )
        credit_fit = fit_separate_priors(credit_examples, cfg.impact)
        action_examples = action_adjusted_examples(
            examples_for_fold, ebv_by_season, cfg.action_weight
        )
        action_fit = fit_separate_priors(action_examples, cfg.impact)
        provider = WalkSkillProvider(
            rows,
            fit.params,
            ages=ages,
            age_factors=fit.age_factors,
            selection_map=selection_map,
            config=skills_cfg,
        )
        ctx = build_fold_context(panel, fold)
        cache_started = time.perf_counter()
        cache = build_feature_cache(ctx, provider)
        del provider
        cache_seconds = round(time.perf_counter() - cache_started, 6)

        results: dict[str, ArmFoldResult] = {}

        def _run_arm(arm: str, prior_fit: PriorFit, *, stint: bool = False) -> ArmFoldResult:
            t0 = time.perf_counter()
            offset = compute_prior_offset(ctx, cache, prior_fit)
            if stint:
                pred_all, info = stint_predictions(ctx, offset, cfg)
            else:
                pred_all, info = weekly_predictions(ctx, offset, cfg)
            seconds = round(time.perf_counter() - t0, 6)
            return ArmFoldResult(
                label=fold.label,
                arm=arm,
                y=ctx.y[ctx.eval_mask],
                pred=pred_all[ctx.eval_mask],
                weeks=ctx.week[ctx.eval_mask],
                games=ctx.game[ctx.eval_mask],
                offense_team=ctx.offense_team[ctx.eval_mask],
                defense_team=ctx.defense_team[ctx.eval_mask],
                seconds=float(seconds),
                info=info,
            )

        results[BASE_ARM] = _run_arm(BASE_ARM, baseline_fit)
        results[CREDIT_ARM] = _run_arm(CREDIT_ARM, credit_fit)
        results[ACTION_ARM] = _run_arm(ACTION_ARM, action_fit)
        print(
            f"[ablations] fold {fold.label}: base/credit/action scored; stint running", flush=True
        )
        results[STINT_ARM] = _run_arm(STINT_ARM, baseline_fit, stint=True)
        print(f"[ablations] fold {fold.label}: all four arms scored", flush=True)
        fold_results[fold.label] = results

        contrasts: dict[str, Any] = {}
        for arm, contrast_name in (
            (CREDIT_ARM, "credit_redistribution_vs_base"),
            (ACTION_ARM, "action_value_vs_base"),
            (STINT_ARM, "stint_updating_vs_base"),
        ):
            contrasts[contrast_name] = paired_mse_contrast(
                results[arm].y,
                results[arm].pred,
                results[BASE_ARM].pred,
                results[arm].weeks,
                draws=int(cfg.bootstrap_draws),
                seed=int(cfg.bootstrap_seed),
            )
        margins: dict[str, Any] = {}
        base_games, base_actual, base_pred = game_margins(
            results[BASE_ARM].y,
            results[BASE_ARM].pred,
            results[BASE_ARM].games,
            results[BASE_ARM].offense_team,
            results[BASE_ARM].defense_team,
        )
        for arm in ARM_NAMES:
            g_ids, actual, mpred = game_margins(
                results[arm].y,
                results[arm].pred,
                results[arm].games,
                results[arm].offense_team,
                results[arm].defense_team,
            )
            if not np.array_equal(g_ids, base_games) or not np.allclose(actual, base_actual):
                raise ValueError("game keys/margins misaligned across arms in a fold")
            margins[arm] = {
                "mse": float(np.mean((mpred - actual) ** 2)),
                "rmse": float(np.sqrt(np.mean((mpred - actual) ** 2))),
                "n_games": int(actual.size),
            }
        margin_contrasts: dict[str, Any] = {}
        for arm, contrast_name in (
            (CREDIT_ARM, "credit_redistribution_vs_base"),
            (ACTION_ARM, "action_value_vs_base"),
            (STINT_ARM, "stint_updating_vs_base"),
        ):
            _g, actual, mpred = game_margins(
                results[arm].y,
                results[arm].pred,
                results[arm].games,
                results[arm].offense_team,
                results[arm].defense_team,
            )
            margin_contrasts[contrast_name] = margin_contrast(
                actual,
                mpred,
                base_pred,
                draws=int(cfg.bootstrap_draws),
                seed=int(cfg.bootstrap_seed),
            )
        fold_summaries[fold.label] = {
            "eval_season": int(fold.eval_season),
            "prior_seasons": list(fold.prior_seasons),
            "residual_start_season": int(fold.residual_start_season),
            "exploratory": bool(fold.exploratory),
            "n_eval_possessions": int(results[BASE_ARM].y.size),
            "arms": {
                arm: {
                    "mse": float(np.mean((results[arm].pred - results[arm].y) ** 2)),
                    "seconds": float(results[arm].seconds),
                    "info": results[arm].info,
                }
                for arm in ARM_NAMES
            },
            "runtime_multiplier_vs_base": {
                arm: float(results[arm].seconds / results[BASE_ARM].seconds)
                if results[BASE_ARM].seconds > 0
                else None
                for arm in ARM_NAMES
            },
            "feature_cache_seconds_shared_excluded_from_arm_latency": float(cache_seconds),
            "contrasts_vs_base": contrasts,
            "margin_secondary": margins,
            "margin_contrasts_vs_base_secondary": margin_contrasts,
            "fold_seconds_excl_shared_prep": round(time.perf_counter() - fold_started, 6),
            "prior_n_off_baseline": int(baseline_fit.n_off),
            "prior_n_def_baseline": int(baseline_fit.n_def),
        }
        # (cache/ctx are rebound next fold; deleting them here breaks the
        # closure scope analysis for _run_arm and is unnecessary.)

    # Pooled primary contrasts + Holm over the three predeclared tests.
    pooled: dict[str, Any] = {}
    raw_p: dict[str, float] = {}
    pooled_seconds = {arm: 0.0 for arm in ARM_NAMES}
    for arm in ARM_NAMES:
        pooled_seconds[arm] = float(
            sum(fold_summaries[label]["arms"][arm]["seconds"] for label in fold_results)
        )
    for arm, contrast_name in (
        (CREDIT_ARM, "credit_redistribution_vs_base"),
        (ACTION_ARM, "action_value_vs_base"),
        (STINT_ARM, "stint_updating_vs_base"),
    ):
        y = np.concatenate(
            [fold_results[label][arm].y for label in wanted if label in fold_results]
        )
        pred = np.concatenate(
            [fold_results[label][arm].pred for label in wanted if label in fold_results]
        )
        base_pred = np.concatenate(
            [fold_results[label][BASE_ARM].pred for label in wanted if label in fold_results]
        )
        weeks = np.concatenate(
            [fold_results[label][arm].weeks for label in wanted if label in fold_results]
        )
        con = paired_mse_contrast(
            y, pred, base_pred, weeks, draws=int(cfg.bootstrap_draws), seed=int(cfg.bootstrap_seed)
        )
        pooled[contrast_name] = con
        if con.get("p_two_sided") is not None:
            raw_p[contrast_name] = float(con["p_two_sided"])
    holm = holm_adjust(raw_p, alpha=float(cfg.holm_alpha)) if raw_p else {}

    # Pooled margin (secondary), same aggregation per fold then concatenated.
    margin_pooled: dict[str, Any] = {}
    for arm in ARM_NAMES:
        actual_parts: list[NDArray[np.float64]] = []
        pred_parts: list[NDArray[np.float64]] = []
        for label in wanted:
            if label not in fold_results:
                continue
            r = fold_results[label][arm]
            _g, actual, mpred = game_margins(r.y, r.pred, r.games, r.offense_team, r.defense_team)
            actual_parts.append(actual)
            pred_parts.append(mpred)
        actual_all = np.concatenate(actual_parts) if actual_parts else np.array([])
        pred_all = np.concatenate(pred_parts) if pred_parts else np.array([])
        margin_pooled[arm] = {
            "mse": float(np.mean((pred_all - actual_all) ** 2)) if actual_all.size else None,
            "rmse": float(np.sqrt(np.mean((pred_all - actual_all) ** 2)))
            if actual_all.size
            else None,
            "n_games": int(actual_all.size),
        }
    margin_pooled_contrasts: dict[str, Any] = {}
    base_actual_all: list[NDArray[np.float64]] = []
    base_pred_all: list[NDArray[np.float64]] = []
    for label in wanted:
        if label not in fold_results:
            continue
        r = fold_results[label][BASE_ARM]
        _g, actual, mpred = game_margins(r.y, r.pred, r.games, r.offense_team, r.defense_team)
        base_actual_all.append(actual)
        base_pred_all.append(mpred)
    base_actual_cat = np.concatenate(base_actual_all) if base_actual_all else np.array([])
    base_pred_cat = np.concatenate(base_pred_all) if base_pred_all else np.array([])
    for arm, contrast_name in (
        (CREDIT_ARM, "credit_redistribution_vs_base"),
        (ACTION_ARM, "action_value_vs_base"),
        (STINT_ARM, "stint_updating_vs_base"),
    ):
        pred_parts2: list[NDArray[np.float64]] = []
        for label in wanted:
            if label not in fold_results:
                continue
            r = fold_results[label][arm]
            _g, _a, mpred = game_margins(r.y, r.pred, r.games, r.offense_team, r.defense_team)
            pred_parts2.append(mpred)
        pred_cat = np.concatenate(pred_parts2) if pred_parts2 else np.array([])
        margin_pooled_contrasts[contrast_name] = margin_contrast(
            base_actual_cat,
            pred_cat,
            base_pred_cat,
            draws=int(cfg.bootstrap_draws),
            seed=int(cfg.bootstrap_seed),
        )

    verdicts: dict[str, Any] = {}
    for arm, contrast_name in (
        (CREDIT_ARM, "credit_redistribution_vs_base"),
        (ACTION_ARM, "action_value_vs_base"),
        (STINT_ARM, "stint_updating_vs_base"),
    ):
        per_season = {
            label: fold_summaries[label]["contrasts_vs_base"][contrast_name].get("delta_mse")
            for label in wanted
            if label in fold_summaries
        }
        multiplier = (
            float(pooled_seconds[arm] / pooled_seconds[BASE_ARM])
            if pooled_seconds[BASE_ARM] > 0
            else float("inf")
        )
        verdicts[arm] = arm_verdict(
            contrast_name, pooled.get(contrast_name, {}), holm, per_season, multiplier, cfg
        )

    summary: dict[str, Any] = {
        "version": VERSION,
        "module_sha256": _sha256_file(Path(__file__)),
        "evidence_label": EVIDENCE_LABEL,
        "evidence_note": (
            "Retrospective development replay on pinned historical artifacts; "
            "Gold 2023-25 previously inspected, Silver 2025-26 development-exposed; "
            "no prospective claim. Shared #548 prep (skills fit/selection, panel, "
            "prior-season targets/examples, per-fold feature cache) is run once and "
            "excluded from per-arm latency; arm latency is prior-offset computation "
            "plus residual scoring for that arm."
        ),
        "config": {
            "impact": {
                "offense_ridge": float(cfg.impact.offense_ridge),
                "defense_ridge": float(cfg.impact.defense_ridge),
                "prior_min_possessions": int(cfg.impact.prior_min_possessions),
            },
            "credit_weight": float(cfg.credit_weight),
            "action_weight": float(cfg.action_weight),
            "stint_enabled": bool(cfg.stint_enabled),
            "bootstrap_draws": int(cfg.bootstrap_draws),
            "bootstrap_seed": int(cfg.bootstrap_seed),
            "holm_alpha": float(cfg.holm_alpha),
            "runtime_budget_multiplier_predeclared": float(cfg.runtime_budget_multiplier),
            "primary_family": list(PRIMARY_CONTRASTS),
            "primary_metric": "pooled possession MSE delta (arm - base), actual points, week-cluster paired",
            "secondary_metric": (
                "projected game-margin MSE: possession predictions (points per 100) "
                "summed per team per game /100, reference team = smaller team id, "
                "margin = reference - other; identical aggregation every arm; "
                "predictions already include #548 checkpoint intercept/centering "
                "(recentering preserves predictions), no extra adjustment"
            ),
            "arc_frozen": {
                "s_o": ARC_FROZEN_S_O,
                "s_d": ARC_FROZEN_S_D,
                "h_box_seasons": ARC_H_BOX_SEASONS,
                "k_ebv": ARC_K_EBV,
                "source": "docs/research/arc-loki-freeze-v2.json frozen_parameters",
            },
            "pulse_theta_primary_published": {
                "sigma2": PULSE_THETA_PRIMARY.sigma2,
                "q_o": PULSE_THETA_PRIMARY.q_o,
                "q_d": PULSE_THETA_PRIMARY.q_d,
                "qoff_o": PULSE_THETA_PRIMARY.qoff_o,
                "qoff_d": PULSE_THETA_PRIMARY.qoff_d,
                "s0_o": PULSE_THETA_PRIMARY.s0_o,
                "s0_d": PULSE_THETA_PRIMARY.s0_d,
                "source": "data/processed/pulse-current-v1-fit/theta-fit.json primary fit",
            },
            "folds_run": list(wanted),
        },
        "mechanism_isolation": {
            "credit_redistribution": {
                "upstream_kernel": "bil.models.openrapm.reallocation.hold_team_totals (imported unchanged)",
                "upstream_call_sites": [
                    "src/bil/models/openrapm/reference.py adjusted(): hold_team_totals(full_line, box_anchor, team_exposure)",
                    "src/bil/models/openrapm/held_back.py _project_same_donor()",
                ],
                "application_here": (
                    "Per prior-fit season/side: line = baseline #548 prior prediction at the "
                    "season-start snapshot; anchor = zero-prior RAPM target; exposure = team-by-player "
                    "fractional possessions from the #548 split-ledger panel. New target = "
                    "(1-w)*anchor + w*hold_team_totals(line, anchor, exposure); then the #548 prior is "
                    "refit on transformed targets. w=0 returns targets exactly."
                ),
                "divergences": [
                    "Upstream anchor is the scaled box-only component of a context-model line and the projection redistributes context delta; #548 has no such context split, so the anchor role is the RAPM target total and the line is the full #548 prior prediction (roles documented, kernel exact).",
                    "Exposure is season-level team possessions in the prior-fit season (upstream uses the fit design's team possessions at the rating origin).",
                    "No upstream context models, hustle overlay, or second-prior spread cap are imported; only the conservation kernel is reused.",
                ],
            },
            "action_value": {
                "upstream_mechanisms": [
                    "bil.models.arc_loki.action_ev.estimate_action_pricing / score_possessions (bottom-up EBV leaves)",
                    "bil.models.arc_loki.arc.compute_decayed_ebv_leaves (decay h_box, pseudocount k_ebv, leaf centering)",
                    "bil.models.arc_loki.arc EBV-RAPM Gram solver (RAPM regularized toward s_O/s_D-scaled EBV)",
                ],
                "application_here": (
                    "Upstream as-of EBV player-game tables (pricing season strictly before each season) "
                    "are decayed with the frozen h_box=1.5/k_ebv=4000 and leaf-centering at each prior-fit "
                    "season start; target_side += w * s_side * ebv_side with frozen s_O/s_D. w=0 identity."
                ),
                "divergences": [
                    "EBV enters prior-training targets here; upstream ARC centers the RAPM Gram solve on scaled EBV with jointly fitted scales/lambdas and lineup decay. Scales are the published frozen values, not refit.",
                    "The decayed aggregation formula is replicated on loaded rows (pure numpy); the upstream loader/scorer are not imported at module load (they pull the parquet stack), but the as-of tables themselves are the upstream artifacts.",
                    "No lineup half-life decay is applied (targets are player-season level, matching #548 prior-example granularity).",
                ],
            },
            "stint_updating": {
                "upstream_kernel": "bil.models.pulse.kalman.diag_filter (imported unchanged; diagonal covariance only)",
                "upstream_stint_definition": "bil.models.pulse.current.directed_stints (maximal same-ten runs per date, directed by offense)",
                "application_here": (
                    "Split-ledger segments grouped by (date, directed offense five, directed defense five) "
                    "with share-weighted residual z and n=shares; sequential diagonal updates per date batch; "
                    "date predictions use the pre-date snapshot plus the strictly-earlier expanding level. "
                    "Published primary theta constants. Cadence-off delegates to the weekly baseline exactly."
                ),
                "divergences": [
                    "Fractional split segments (share-weighted) replace PULSE's one-lineup-per-possession rows; grouping keys on directed lineups rather than same-ten runs merged across both directions (the directed observations supplied to the filter are the same information).",
                    "Level is the expanding strictly-earlier residual mean (PULSE uses a 30-day prior/level and home coefficient; #548 has no home term and its intercept is the expanding level here).",
                    "Theta is the published primary MLE constants, not refit (refitting is the upstream fit stage on its own window/panel).",
                    "The diagonal filter is used deliberately: the full-covariance cohort filter is excluded by this issue.",
                ],
            },
        },
        "exclusions_honoured": [
            "No full-covariance cohort Kalman filter is imported or run.",
            "No multi-model prior stack is imported or run; no combined arm is run or selected.",
        ],
        "inputs": {"player_games": load_info, "ages": age_info, "panel_seasons": panel_audits},
        "shared_prep_seconds": float(prep_seconds),
        "action_ev_seconds": float(ebv_seconds),
        "folds": fold_summaries,
        "pooled_primary": pooled,
        "holm": holm,
        "pooled_margin_secondary": margin_pooled,
        "pooled_margin_contrasts_secondary": margin_pooled_contrasts,
        "pooled_arm_seconds_excl_shared_prep": pooled_seconds,
        "pooled_runtime_multiplier_vs_base": {
            arm: float(pooled_seconds[arm] / pooled_seconds[BASE_ARM])
            if pooled_seconds[BASE_ARM] > 0
            else None
            for arm in ARM_NAMES
        },
        "verdicts": verdicts,
        "runtime_seconds": round(time.perf_counter() - started, 3),
    }
    try:
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        summary["peak_memory_bytes"] = int(peak if sys.platform == "darwin" else peak * 1024)
    except (ValueError, OSError):
        summary["peak_memory_bytes"] = None
    return summary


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
        "--action-ev-dir",
        type=Path,
        required=True,
        help="upstream as-of EBV directory (player_game_ebv_asof tables)",
    )
    parser.add_argument(
        "--output", type=Path, required=True, help="evidence JSON (must not exist; outside repo)"
    )
    parser.add_argument("--bootstrap-draws", type=int, default=BOOTSTRAP_DRAWS)
    parser.add_argument(
        "--folds",
        type=str,
        default=",".join(PRIMARY_FOLD_LABELS),
        help="comma-separated fold labels (default: all three primary folds)",
    )
    args = parser.parse_args(argv)
    output: Path = args.output.resolve()
    _require_outside_repo(output)
    if output.exists():
        raise FileExistsError(f"refusing to overwrite output {output}")
    fold_labels = [s.strip() for s in str(args.folds).split(",") if s.strip()]
    unknown = [label for label in fold_labels if label not in PRIMARY_FOLD_LABELS]
    if unknown:
        raise ValueError(f"unknown primary fold labels: {unknown}")
    cfg = AblationConfig(
        impact=ImpactConfig(bootstrap_draws=int(args.bootstrap_draws)),
        bootstrap_draws=int(args.bootstrap_draws),
    )
    summary = run_evidence(
        args.data_root.resolve(),
        args.split_root.resolve(),
        args.action_ev_dir.resolve(),
        fold_labels=fold_labels,
        config=cfg,
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8") as handle:
        json.dump(summary, handle, indent=2, sort_keys=True)
        handle.write("\n")
    print(
        json.dumps(
            {
                "version": summary["version"],
                "verdicts": {arm: entry["verdict"] for arm, entry in summary["verdicts"].items()},
                "runtime_seconds": summary["runtime_seconds"],
                "output": str(output),
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
