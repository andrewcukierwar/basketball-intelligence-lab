"""Player embeddings, Deep Sets and multi-task lineup residuals (#646).

Question: can role-conditioned interactions predict future points on NEW
lineups beyond an additive player rating and a shrunk linear interaction?
About 98% of opposing lineup pairs appear in a single game (#565 audit), so
exact-combination memorisation is a weak bet; the primary slice here is
therefore *fresh* offense lineups (dominant offense five never seen with
positive weight in the training window).

Protocol (frozen in this module before the scored run; see
``docs/research/m12-lineup-embeddings-issue-646.md``):

* Dev folds are earlier-only 2021-22 and 2022-23. For a fold with eval
  season ``Y`` the additive reference is the frozen #547 solver
  (ridges 4000/8000) fit on the 730-day window strictly before the eval
  season's first ``known_day`` -- the #565 reference, shifted to the dev
  folds. Team-only (shrunk team offence/defence effects, same window) and
  the informed #641-export additive (past-only weekly ratings, SHA-pinned)
  are scored on identical keys as baselines. All tuning (inner-season
  configuration selection) and calibration information is strictly before
  each outer origin and before 2023-07-01 (fail-closed checks). Skills are
  supplied by the #636 ``PastOnlySkillProvider`` (season-opening-July-1
  cadence, exactly as #641): 2019-season origins use the declared fixed
  initialization, 2020-season origins a 2019-targets-only fit, and
  2021/2022-season origins the 2019+2020 fit. The last eligible skill-fit
  target is checked strictly before BOTH the inner and outer cutoffs
  (repair B1; the original run used one global #546 fit and checked only
  the outer origin).
* Every interaction family is a bounded residual correction (clip
  +/-2.0 pp100, the #565 bound) on top of the *same* additive reference,
  trained on the *same* regular-season training-window residuals:

  - ``fixed_traits``: the three #565 interactions, jointly ridge-shrunk
    (the shrunk-linear control).
  - ``trait_linear_main``: linear main effects only on mean-pooled core
    traits (offense vector + defense vector, 20 coefficients; no cross
    terms) -- the main-effects control that separates shrinkage recovery
    from interaction (repair B2).
  - ``trait_pure_bilinear``: PURE with/against cross term only
    (``mean_off(core) @ W @ mean_def(core)``, W ridge-fit then
    SVD-truncated to rank 3; no linear main effects). Only this arm can
    support an interaction claim under the verdict gate.
  - ``lowrank_trait`` (combined, retained and labelled as such): the
    rank-3 cross term PLUS the 20 linear main effects above
    (``cross + off@b_off + def@b_def``). Its gain cannot by itself be
    attributed to interaction (repair B2).
  - ``lowrank_id``: per-player offensive/defensive embeddings (dim 4)
    learned by full-batch Adam on ``<mean_off U, mean_def V>``; players
    with no training exposure keep a zero embedding (cold-role fallback).
  - ``deepsets_idfree``: ID-free player encoder (per-player MLP on
    past-only skill/history features, no player identity) with separate
    offensive and defensive mean-pooled groups and a small head, trained
    in numpy (torch is not importable in the pinned environment; see
    :func:`library_availability`). Pooling is through sparse possession
    matrices, so permuting players within a lineup leaves predictions
    bitwise unchanged (tested).
  - ``deepsets_multitask_<event>``: the same Deep Sets encoder/head with
    one masked event head added at a time (``fg3_attempt_present``,
    share-weighted segment fg3 attempts; ``scoreless_possession``,
    zero control points). Event-only single-task baselines use the same
    encoder capacity with only the event loss.

* Hyperparameter search budget is matched: each searched family has a
  three-point grid selected on the strictly-earlier inner season (the
  season before the eval season, fresh-lineup delta-MSE), with the same
  training examples. Multitask arms reuse the single-task selected
  weight decay (no extra search). Inner-selection tables are recorded.
  Stochastic arms (lowrank_id, Deep Sets incl. multitask/event-only) are
  fitted with three seeds {535, 536, 537} (deterministic per-fold offsets)
  and their per-seed predictions are averaged; per-seed variance, final
  training loss and gradient norm are recorded (repair B3).
* Shuffle placebos (diagnostics): edge shuffle permutes the defense-side
  representation across eval possessions; actor shuffle permutes player
  skill vectors within date (or embedding rows for lowrank_id). The
  fixed-traits arm has no actor shuffle: its inputs are symmetric trait
  aggregates of the five skill vectors, so actor identity enters only
  through those aggregates; its identity-destruction check is the edge
  shuffle, and order invariance of the aggregates is unit-tested at the
  source (``lineup_traits_from_skills`` permutation invariance).
  Shuffle-collapse criterion (POST-REPAIR DECLARATION, PR #660 -- not
  retro-predeclared): a diagnostic is "collapsed" iff the pooled
  fresh-slice week-bootstrap CI of the shuffled delta-MSE includes 0 AND
  the point delta is >= (1 - 0.5) * true_delta (true delta negative; at
  least half the gain erased) -- see :func:`shuffle_collapsed`.
  Label-shuffle retrain residuals are
  de-meaned before fitting so a bias term cannot exploit mean drift.
* Scoring is on future *realized* lineups with matched context (the
  additive intercept is the only context term; the frozen #607 context
  head is inadmissible at dev origins per #641, and the #223 rolling
  offset is NOT built -- no score-state columns exist in the panel, so it
  is never fabricated). Projected lineups never enter. Primary metric:
  future possession MSE on the fresh-lineup slice; all-regular is
  secondary. Paired keys include every fallback (correction exactly 0
  when features are unavailable). Intervals: 10,000 Monday-Sunday ET week
  resamples, seed 535 (primary), whole-game sensitivity. Holm families
  are declared per scope (2021, 2022, pooled) over the eight candidate
  contrasts vs additive on the fresh slice. Gold/Silver are not scored
  here (exposed stress belongs to a later cycle; dev folds decide).

Decomposition: every prediction reconstructs exactly as
``intercept_context + neutral_player_sum + trait_main_effects +
interaction`` with the team-only arm separate
(``team_intercept + team_off - team_def``). Linear trait main effects are
reported in their own field and are NEVER inside ``interaction`` (which
holds only the pure cross term, clip-scaled so the fields sum exactly);
interaction credit is never folded into the individual rating. The
``debut_day_team_change`` slice flags dominant-segment players whose team
on that date differs from their last team on a strictly earlier date
(last-team memory updates end-of-day, so post-trade stints after the
debut day itself are not flagged -- hence the name, repair NB5). Side
handling: swapping offense/defense through the predictors is exact by
construction (tested); no antisymmetry is claimed, because the reversed
possession is a different estimand. A Set Transformer is tested only
after a repeatable interaction signal passes the gate in
:func:`set_transformer_eligible` (it is not tested in this run). A GNN
requires dated informative edges (:func:`gnn_eligible`); none are built
from matchup aggregates, so no graph/spatial claim is made.

Importing this module performs no filesystem access: no file is read,
written or statted at import (verified by the FS-free import test in an
empty directory). This is a statement about filesystem access, not about
module loading: transitive top-level imports (e.g. via
``bil.models.m12_complementarity`` / ``bil.models.m12_skills``) may load
third-party modules such as duckdb into ``sys.modules`` at import time;
DuckDB connections themselves are opened only inside loader functions
(repair NB4).
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import importlib
import json
import math
import resource
import sys
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray
from scipy.sparse import coo_matrix, csr_matrix  # type: ignore[import-untyped]

from bil.evaluation.m12_panels import DEV_CUTOFF, holm_family, monday_ord
from bil.models.m12_complementarity import (
    MAX_ABS_CORRECTION_PP100,
    SKILL_CHANNELS,
    TRAIT_NAMES,
    LineupTraits,
    canonical_pair_key,
    component_stats,
    lineup_key,
    lineup_traits_from_skills,
    raw_interaction_arrays,
    weighted_components,
)
from bil.models.m12_luck import (
    LuckConfig,
    arm_metrics,
    build_fractional_design,
    fit_effects,
    predict_effects,
)
from bil.models.m12_skills import (
    CHANNELS,
    PlayerGame,
    SkillsConfig,
    load_ages,
    load_player_games,
)
from bil.models.m12_skills_v2 import PastOnlySkillProvider

VERSION = "m12-lineup-embeddings-issue-646-v1"
EVIDENCE_LABEL = "retrospective_proxy_development"
BOOTSTRAP_DRAWS = 10_000
BOOTSTRAP_SEED = 535
OFFENSE_RIDGE = 4000.0  # #547 solver, preserved
DEFENSE_RIDGE = 8000.0  # #547 solver, preserved
TEMPORAL_DAYS = 730  # #565 window
MAX_CORRECTION = MAX_ABS_CORRECTION_PP100  # +/-2.0 pp100, #565 bound
PANEL_SEASONS: tuple[int, ...] = (2019, 2020, 2021, 2022)
DEV_EVAL_SEASONS: tuple[int, ...] = (2021, 2022)
SKILLS_SEASONS: tuple[int, ...] = (2018, 2019, 2020, 2021, 2022)
SKILL_FIT_SEASONS: tuple[int, ...] = (2019, 2020)  # #546 frozen fit cohorts
EXPORT_SHA256 = "7568ae85a633a149564d4121a3b339d3c6fac821906e57c7aa0fe0930e443657"  # #641 pinned export (221,450 rows, FT-aware arm)
EXPORT_EXPECTED_ROWS = 221_450
# #640 winner channel, consumed as recorded context (not refit here): the
# turnover winner is a team-game midnight forecast; this study scores
# realized-lineup possessions, a different estimand, so the channel is
# cited and its downstream bound quoted, never used as a possession feature.
TURNOVER_WINNER = "logistic_roles"
TURNOVER_DOWNSTREAM_RMS_BOUND = 1.660  # #640 doc: RMS margin movement, pooled dev
FEATURE_NAMES: tuple[str, ...] = tuple(c.name for c in CHANNELS) + (
    "log1p_prior_appearances",
    "fallback_rate",
)
CORE_TRAITS: tuple[str, ...] = (
    "fg3_pct",
    "fg3_share",
    "fga_per_36",
    "fta_per_36",
    "ast_per_36",
    "tov_per_36",
    "oreb_per_36",
    "dreb_per_36",
    "stl_per_36",
    "blk_per_36",
)
CORE_IDX: tuple[int, ...] = tuple(FEATURE_NAMES.index(n) for n in CORE_TRAITS)
EVENT_FG3 = "fg3_attempt_present"
EVENT_SCORELESS = "scoreless_possession"
EVENT_NAMES: tuple[str, ...] = (EVENT_FG3, EVENT_SCORELESS)
FIXED_LAMBDAS: tuple[float, ...] = (1_000.0, 10_000.0, 100_000.0)
LOWRANK_TRAIT_LAMBDAS: tuple[float, ...] = (10_000.0, 100_000.0, 1_000_000.0)
LOWRANK_TRAIT_RANK = 3
WD_GRID: tuple[float, ...] = (0.01, 0.1, 1.0)  # AdamW decay rates, matched grid
LOWRANK_ID_DIM = 4
LOWRANK_ID_ITERS = 200
LOWRANK_ID_LR = 0.03
DEEPSETS_H1 = 24
DEEPSETS_H2 = 8
DEEPSETS_HEAD_H = 8
DEEPSETS_ITERS = 200
DEEPSETS_LR = 0.01
SEED_SET: tuple[int, ...] = (535, 536, 537)  # stochastic-arm seeds (repair B3)
# Post-repair collapse declaration (PR #660, not retro-predeclared):
# collapsed iff the pooled fresh-slice week CI includes 0 AND the point
# delta is >= (1 - MIN_ERASED) * true_delta (true_delta < 0), i.e. at
# least MIN_ERASED of the gain is erased. See shuffle_collapsed().
SHUFFLE_COLLAPSE_MIN_ERASED_FRACTION = 0.5
DEBUT_TEAM_CHANGE_SLICE = "debut_day_team_change"
SAFETY_SLICE_NAMES: tuple[str, ...] = (
    "low_history",
    "cold_role",
    DEBUT_TEAM_CHANGE_SLICE,
    "season_opening_first_28d",
    "mixed_segment",
)
CANDIDATE_NAMES: tuple[str, ...] = (
    "fixed_traits",
    "trait_linear_main",
    "trait_pure_bilinear",
    "lowrank_trait",
    "lowrank_id",
    "deepsets_idfree",
    "deepsets_multitask_fg3_attempt_present",
    "deepsets_multitask_scoreless_possession",
)
FloatArr = NDArray[np.float64]
IntArr = NDArray[np.int64]
BoolArr = NDArray[np.bool_]


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def library_availability() -> dict[str, dict[str, Any]]:
    """Importable-library table for the pinned environment (nothing installed)."""
    out: dict[str, dict[str, Any]] = {}
    for name in (
        "numpy",
        "scipy",
        "sklearn",
        "duckdb",
        "torch",
        "lightgbm",
        "xgboost",
        "catboost",
        "pygam",
        "pymc",
        "statsmodels",
        "tabpfn",
    ):
        try:
            module = importlib.import_module(name)
        except Exception as exc:  # noqa: BLE001 - availability probe
            out[name] = {"available": False, "error": f"{type(exc).__name__}: {exc}"}
        else:
            out[name] = {
                "available": True,
                "version": str(getattr(module, "__version__", "unknown")),
            }
    return out


# --- fold specification and fail-closed clocks ---------------------------------


def require_fit_before_origin(fit_through: date, origin: date, *, what: str) -> None:
    """Fail closed unless a parent fit matures strictly before its origin."""
    if fit_through >= origin:
        raise ValueError(f"{what} fit_through {fit_through} is not strictly before origin {origin}")


def require_dev_cutoff(day: date, *, what: str) -> None:
    """Fail closed unless ``day`` is strictly before the dev cutoff 2023-07-01."""
    if day >= DEV_CUTOFF:
        raise ValueError(f"{what} date {day} is not strictly before dev cutoff {DEV_CUTOFF}")


@dataclass(frozen=True)
class FoldSpec646:
    """One dev fold: eval season, 730-day training window, inner season."""

    eval_season: int
    temporal_days: int = TEMPORAL_DAYS

    def __post_init__(self) -> None:
        if self.eval_season not in DEV_EVAL_SEASONS:
            raise ValueError(
                f"dev eval season must be in {DEV_EVAL_SEASONS}, got {self.eval_season}"
            )
        if self.temporal_days <= 0:
            raise ValueError("temporal_days must be positive")
        inner = self.eval_season - 1
        if inner < min(PANEL_SEASONS):
            raise ValueError("inner season precedes the loaded panel")

    @property
    def inner_season(self) -> int:
        return self.eval_season - 1

    @property
    def label(self) -> str:
        return f"dev_{self.eval_season}"


def validate_fold_clocks(
    *,
    eval_season: int,
    cutoff: date,
    train_max_known: date,
    inner_cutoff: date,
    skill_fit_last_inner: date,
    skill_fit_last_outer: date,
) -> None:
    """Fail closed on any fit/tuning date not strictly before its origin/cutoff.

    ``skill_fit_last_inner`` is the last eligible skill-fit target date
    under the past-only refit admissible at inner-season origins (refit
    origin ``date(inner_season, 7, 1)``); ``skill_fit_last_outer`` is the
    same for outer origins. Both are enforced -- the inner check is the
    B1 repair (the original run checked only the outer origin against a
    single global fit).
    """
    require_dev_cutoff(cutoff, what="eval season opening")
    require_dev_cutoff(train_max_known, what="training window end")
    require_dev_cutoff(inner_cutoff, what="inner season opening")
    require_dev_cutoff(skill_fit_last_inner, what="inner skill fit last target")
    require_dev_cutoff(skill_fit_last_outer, what="outer skill fit last target")
    require_fit_before_origin(train_max_known, cutoff, what="outer training window")
    require_fit_before_origin(inner_cutoff, cutoff, what="inner selection season")
    require_fit_before_origin(
        skill_fit_last_inner, inner_cutoff, what="skill parameter fit (inner)"
    )
    require_fit_before_origin(skill_fit_last_outer, cutoff, what="skill parameter fit (outer)")


# --- possession panel (thin loader over the pinned split ledgers) --------------


@dataclass
class LineupPanel:
    season: IntArr
    known_ord: IntArr
    is_regular: BoolArr
    week_ord: IntArr
    game_code: IntArr
    y_pp100: FloatArr
    off_team_code: IntArr
    def_team_code: IntArr
    seg_possession: IntArr
    seg_share: FloatArr
    seg_offense: NDArray[np.int32]
    seg_defense: NDArray[np.int32]
    seg_fg3a: IntArr
    seg_fta: IntArr
    player_ids: tuple[int, ...]
    team_labels: tuple[str, ...]

    def __len__(self) -> int:
        return int(len(self.y_pp100))


def _season_label(year: int) -> str:
    return f"{year}-{str(year + 1)[-2:]}"


def load_panel(data_root: Path, split_root: Path, years: Sequence[int]) -> LineupPanel:
    """Load possessions from the pinned split ledgers (manifest-verified).

    Mirrors the #565 grouping (one row per possession keyed by
    ``(game_id, stream_revision, possession_seq)`` in
    ``(game_date, game_id, possession_seq, stint_seq)`` order, ``known_day``
    = max played/observed date) while retaining offense/defense teams and
    per-segment fg3/ft attempt counts for the event heads. Split manifest
    lineage and parquet hashes are verified before any data read.
    """
    import duckdb

    from bil.models.lebron.luck import season_sources

    _ = data_root  # skill/box pins are verified by load_player_games later
    sources = {s.year: s for s in season_sources()}
    season_parts: list[IntArr] = []
    known_parts: list[IntArr] = []
    reg_parts: list[BoolArr] = []
    week_parts: list[IntArr] = []
    game_parts: list[IntArr] = []
    y_parts: list[FloatArr] = []
    off_team_parts: list[list[str]] = []
    def_team_parts: list[list[str]] = []
    seg_poss_parts: list[IntArr] = []
    seg_share_parts: list[FloatArr] = []
    seg_off_parts: list[NDArray[np.int32]] = []
    seg_def_parts: list[NDArray[np.int32]] = []
    seg_fg3_parts: list[IntArr] = []
    seg_fta_parts: list[IntArr] = []
    offset = 0
    for year in sorted(int(y) for y in years):
        source = sources.get(year)
        if source is None:
            raise ValueError(f"season_sources() missing {year}")
        split_dir = split_root / source.label
        manifest_path = split_dir / "manifest.json"
        if not manifest_path.is_file():
            raise ValueError(f"{source.label}: split manifest missing at {manifest_path}")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if manifest.get("pilot_manifest_sha256") != source.pilot_manifest_sha256:
            raise ValueError(f"{source.label}: split pilot lineage differs from season_sources()")
        if manifest.get("row_manifest_sha256") != source.row_manifest_sha256:
            raise ValueError(f"{source.label}: split row lineage differs from season_sources()")
        outputs = manifest.get("output_sha256")
        if not isinstance(outputs, dict):
            raise ValueError(f"{source.label}: split manifest missing output hashes")
        for table in ("possession_segment", "stint_ledger"):
            if table not in outputs:
                raise ValueError(f"{source.label}: split manifest missing {table} hash")
            digest = hashlib.sha256((split_dir / f"{table}.parquet").read_bytes()).hexdigest()
            if digest != str(outputs[table]):
                raise ValueError(f"{source.label}: {table} SHA-256 differs from manifest pin")
        seg_sql = str(split_dir / "possession_segment.parquet").replace("'", "''")
        leg_sql = str(split_dir / "stint_ledger.parquet").replace("'", "''")
        con = duckdb.connect()
        con.execute("SET threads = 2")
        con.execute("SET memory_limit = '512MB'")
        try:
            rows = con.execute(
                f"""
                SELECT ps.game_id, ps.stream_revision, ps.possession_seq, ps.game_date,
                       ps.observed_date, ps.season_type, ps.offense_team_id,
                       ps.defense_team_id, ps.home_lineup_id, ps.possession_weight,
                       ps.control_points, ps.fg3a, ps.fta, sl.home_players, sl.away_players
                FROM read_parquet('{seg_sql}') ps
                JOIN read_parquet('{leg_sql}') sl
                  ON (ps.game_id, ps.stream_revision, ps.stint_seq)
                   = (sl.game_id, sl.stream_revision, sl.stint_seq)
                ORDER BY ps.game_date, ps.game_id, ps.possession_seq, ps.stint_seq
                """
            ).fetchall()
        finally:
            con.close()
        poss_index: dict[tuple[str, int, int], int] = {}
        meta: list[dict[str, Any]] = []
        seg_poss: list[int] = []
        seg_share: list[float] = []
        seg_off: list[list[int]] = []
        seg_def: list[list[int]] = []
        seg_fg3: list[int] = []
        seg_fta: list[int] = []
        for row in rows:
            (
                game_id,
                stream_rev,
                poss_seq,
                game_date,
                observed_date,
                season_type,
                offense_team,
                defense_team,
                home_lineup_id,
                weight,
                control_points,
                fg3a,
                fta,
                home_players,
                away_players,
            ) = row
            key = (str(game_id), int(stream_rev), int(poss_seq))
            idx = poss_index.get(key)
            known = max(game_date, observed_date)
            if idx is None:
                idx = len(meta)
                poss_index[key] = idx
                meta.append(
                    {
                        "game_id": str(game_id),
                        "known_day": known,
                        "season_type": str(season_type),
                        "offense_team": str(offense_team),
                        "defense_team": str(defense_team),
                        "control_points": 0,
                    }
                )
            entry = meta[idx]
            if entry["offense_team"] != str(offense_team) or entry["known_day"] != known:
                raise ValueError(f"{source.label}: inconsistent possession metadata for {key}")
            entry["control_points"] += int(control_points)
            home_team = str(home_lineup_id).split(":", 1)[0]
            offense_players = home_players if str(offense_team) == home_team else away_players
            defense_players = away_players if str(offense_team) == home_team else home_players
            if len(offense_players or []) != 5 or len(defense_players or []) != 5:
                raise ValueError(f"{source.label}: segment without five players on a side")
            seg_poss.append(idx + offset)
            seg_share.append(float(weight))
            seg_off.append([int(p) for p in offense_players])
            seg_def.append([int(p) for p in defense_players])
            seg_fg3.append(int(fg3a or 0))
            seg_fta.append(int(fta or 0))
        season_parts.append(np.full(len(meta), year, dtype=np.int64))
        known_parts.append(np.asarray([m["known_day"].toordinal() for m in meta], dtype=np.int64))
        reg_parts.append(np.asarray([m["season_type"] == "regular" for m in meta], dtype=bool))
        week_parts.append(np.asarray([monday_ord(m["known_day"]) for m in meta], dtype=np.int64))
        game_parts.append(np.asarray([int(m["game_id"]) for m in meta], dtype=np.int64))
        y_parts.append(np.asarray([m["control_points"] for m in meta], dtype=np.float64) * 100.0)
        off_team_parts.append([str(m["offense_team"]) for m in meta])
        def_team_parts.append([str(m["defense_team"]) for m in meta])
        seg_poss_parts.append(np.asarray(seg_poss, dtype=np.int64))
        seg_share_parts.append(np.asarray(seg_share, dtype=np.float64))
        seg_off_parts.append(np.asarray(seg_off, dtype=np.int32).reshape(-1, 5))
        seg_def_parts.append(np.asarray(seg_def, dtype=np.int32).reshape(-1, 5))
        seg_fg3_parts.append(np.asarray(seg_fg3, dtype=np.int64))
        seg_fta_parts.append(np.asarray(seg_fta, dtype=np.int64))
        offset += len(meta)
        del rows
    seg_off_all = (
        np.concatenate(seg_off_parts) if seg_off_parts else np.zeros((0, 5), dtype=np.int32)
    )
    seg_def_all = (
        np.concatenate(seg_def_parts) if seg_def_parts else np.zeros((0, 5), dtype=np.int32)
    )
    player_ids = tuple(
        int(p) for p in np.unique(np.concatenate([seg_off_all.ravel(), seg_def_all.ravel()]))
    )
    off_teams = [t for part in off_team_parts for t in part]
    def_teams = [t for part in def_team_parts for t in part]
    team_labels = tuple(sorted(set(off_teams) | set(def_teams)))
    team_pos = {t: i for i, t in enumerate(team_labels)}
    return LineupPanel(
        season=np.concatenate(season_parts),
        known_ord=np.concatenate(known_parts),
        is_regular=np.concatenate(reg_parts),
        week_ord=np.concatenate(week_parts),
        game_code=np.concatenate(game_parts),
        y_pp100=np.concatenate(y_parts),
        off_team_code=np.asarray([team_pos[t] for t in off_teams], dtype=np.int64),
        def_team_code=np.asarray([team_pos[t] for t in def_teams], dtype=np.int64),
        seg_possession=np.concatenate(seg_poss_parts),
        seg_share=np.concatenate(seg_share_parts),
        seg_offense=seg_off_all,
        seg_defense=seg_def_all,
        seg_fg3a=np.concatenate(seg_fg3_parts),
        seg_fta=np.concatenate(seg_fta_parts),
        player_ids=player_ids,
        team_labels=team_labels,
    )


def segment_starts(panel: LineupPanel) -> IntArr:
    """Segment slice bounds per possession (segments grouped by possession)."""
    counts = np.bincount(panel.seg_possession, minlength=len(panel))
    return np.concatenate([[0], np.cumsum(counts)]).astype(np.int64)


# --- skill features and slices ---------------------------------------------------


@dataclass
class SkillPanel:
    """Per player-date ID-free features plus per-possession skill slices."""

    u_ord: IntArr  # known_day ordinal per unique player-date row
    u_player: IntArr
    x: FloatArr  # (U, D) candidate rates (NaN when fallback), log app, fallback rate
    appearances: IntArr
    fallback_rate: FloatArr
    seg_off_u: NDArray[np.int32]  # global unique-row index per segment player
    seg_def_u: NDArray[np.int32]
    seg_off_code: IntArr  # offense lineup code per segment
    seg_pair_code: IntArr  # unordered opposing-pair code per segment
    spacing_own: FloatArr
    creation_own: FloatArr
    usage_hhi_own: FloatArr
    protection_def: FloatArr
    pressure_def: FloatArr
    dominant_off_lineup: NDArray[np.int64]
    dominant_pair: NDArray[np.int64]
    dominant_min_appearances: IntArr
    dominant_any_fallback: BoolArr
    dominant_any_debut_team_change: BoolArr
    mixed_segment: BoolArr
    ev_fg3_present: FloatArr
    ev_ft_present: FloatArr
    ev_scoreless: FloatArr


def build_skill_panel(
    panel: LineupPanel,
    provider: PastOnlySkillProvider,
) -> SkillPanel:
    """Snapshot past-only skills per player-date and per-possession traits.

    Skills come from the #636 ``PastOnlySkillProvider`` exactly as in #641:
    each origin uses the season-opening-July-1 refit admissible at that
    origin (2019: fixed init; 2020: 2019-targets-only fit; 2021/2022:
    2019+2020 fit). Origins are requested in nondecreasing date order, as
    the provider's walk engine requires. Fallback channels are missing
    (NaN), never measured zeros. Repair B1.
    """
    starts = segment_starts(panel)
    n_poss = len(panel)
    n_seg = int(len(panel.seg_share))
    seg_off_u = np.full((n_seg, 5), -1, dtype=np.int32)
    seg_def_u = np.full((n_seg, 5), -1, dtype=np.int32)
    seg_off_code = np.full(n_seg, -1, dtype=np.int64)
    seg_pair_code = np.full(n_seg, -1, dtype=np.int64)
    u_ord_list: list[int] = []
    u_player_list: list[int] = []
    x_rows: list[np.ndarray] = []
    app_rows: list[int] = []
    fb_rows: list[float] = []
    nan_arr = np.full(n_poss, np.nan, dtype=np.float64)
    spacing_own, creation_own, usage_hhi_own = nan_arr.copy(), nan_arr.copy(), nan_arr.copy()
    protection_def, pressure_def = nan_arr.copy(), nan_arr.copy()
    dominant_off = np.full(n_poss, -1, dtype=np.int64)
    dominant_pair = np.full(n_poss, -1, dtype=np.int64)
    dom_min_app = np.zeros(n_poss, dtype=np.int64)
    dom_any_fb = np.zeros(n_poss, dtype=bool)
    dom_any_traded = np.zeros(n_poss, dtype=bool)  # debut-day team change (NB5)
    mixed = np.zeros(n_poss, dtype=bool)
    ev_fg3 = np.full(n_poss, np.nan, dtype=np.float64)
    ev_ft = np.full(n_poss, np.nan, dtype=np.float64)
    off_code_of: dict[tuple[int, ...], int] = {}
    pair_code_of: dict[tuple[tuple[int, ...], tuple[int, ...]], int] = {}
    last_team: dict[int, int] = {}
    order = np.argsort(panel.known_ord, kind="stable")
    channel_names = [c.name for c in CHANNELS]
    idx = 0
    while idx < n_poss:
        day_ord = int(panel.known_ord[order[idx]])
        group: list[int] = []
        while idx < n_poss and int(panel.known_ord[order[idx]]) == day_ord:
            group.append(int(order[idx]))
            idx += 1
        origin = date.fromordinal(day_ord)
        appearing: set[int] = set()
        for poss in group:
            s0, s1 = int(starts[poss]), int(starts[poss + 1])
            if s1 > s0:
                appearing.update(int(p) for p in np.unique(panel.seg_offense[s0:s1]))
                appearing.update(int(p) for p in np.unique(panel.seg_defense[s0:s1]))
        u_of: dict[int, int] = {}
        rates_of: dict[int, dict[str, float | None]] = {}
        app_of: dict[int, int] = {}
        fb_of: dict[int, float] = {}
        for pid in sorted(appearing):
            feats = provider.features(str(pid), origin)
            if len(feats.rates) != len(channel_names) or len(feats.fallbacks) != len(channel_names):
                raise ValueError("PastOnlySkillProvider returned misaligned channel vectors")
            row = np.full(len(FEATURE_NAMES), np.nan, dtype=np.float64)
            n_fb = 0
            rates: dict[str, float | None] = {}
            for j, cname in enumerate(channel_names):
                raw_rate = feats.rates[j]
                value = None if feats.fallbacks[j] or raw_rate is None else float(raw_rate)
                if value is not None:
                    row[j] = value
                else:
                    n_fb += 1
                if cname in SKILL_CHANNELS:
                    rates[cname] = value
            row[len(channel_names)] = math.log1p(float(feats.prior_appearances))
            row[len(channel_names) + 1] = n_fb / len(channel_names)
            u_of[pid] = len(u_ord_list)
            u_ord_list.append(day_ord)
            u_player_list.append(pid)
            x_rows.append(row)
            app_rows.append(int(feats.prior_appearances))
            fb_rows.append(n_fb / len(channel_names))
            rates_of[pid] = rates
            app_of[pid] = int(feats.prior_appearances)
            fb_of[pid] = n_fb / len(channel_names)
        lineup_cache: dict[tuple[int, ...], LineupTraits] = {}

        def traits_for(key: tuple[int, ...]) -> LineupTraits:
            cached = lineup_cache.get(key)
            if cached is None:
                cached = lineup_traits_from_skills([rates_of.get(p, {}) for p in key])
                lineup_cache[key] = cached
            return cached

        for poss in group:
            s0, s1 = int(starts[poss]), int(starts[poss + 1])
            off_traits: list[LineupTraits] = []
            def_traits: list[LineupTraits] = []
            weights: list[float] = []
            best_seg = -1
            best_w = -1.0
            n_pos_seg = 0
            fg3_num = 0.0
            ft_num = 0.0
            w_pos = 0.0
            for s in range(s0, s1):
                w = float(panel.seg_share[s])
                off_players = [int(p) for p in panel.seg_offense[s]]
                def_players = [int(p) for p in panel.seg_defense[s]]
                seg_off_u[s] = [u_of[p] for p in off_players]
                seg_def_u[s] = [u_of[p] for p in def_players]
                off_key = lineup_key(off_players)
                def_key = lineup_key(def_players)
                pair = canonical_pair_key(off_key, def_key)
                if off_key not in off_code_of:
                    off_code_of[off_key] = len(off_code_of)
                if pair not in pair_code_of:
                    pair_code_of[pair] = len(pair_code_of)
                seg_off_code[s] = off_code_of[off_key]
                seg_pair_code[s] = pair_code_of[pair]
                if w > 0:
                    n_pos_seg += 1
                    off_traits.append(traits_for(off_key))
                    def_traits.append(traits_for(def_key))
                    weights.append(w)
                    fg3_num += w * (1.0 if int(panel.seg_fg3a[s]) > 0 else 0.0)
                    ft_num += w * (1.0 if int(panel.seg_fta[s]) > 0 else 0.0)
                    w_pos += w
                    if w > best_w:
                        best_w = w
                        best_seg = s
            mixed[poss] = n_pos_seg > 1
            if w_pos >= 0.5 and w_pos > 0:
                ev_fg3[poss] = fg3_num / w_pos
                ev_ft[poss] = ft_num / w_pos
            if best_seg >= 0:
                dominant_off[poss] = off_code_of[
                    lineup_key([int(p) for p in panel.seg_offense[best_seg]])
                ]
                dominant_pair[poss] = pair_code_of[
                    canonical_pair_key(
                        lineup_key([int(p) for p in panel.seg_offense[best_seg]]),
                        lineup_key([int(p) for p in panel.seg_defense[best_seg]]),
                    )
                ]
                dom_players = [int(p) for p in panel.seg_offense[best_seg]] + [
                    int(p) for p in panel.seg_defense[best_seg]
                ]
                dom_min_app[poss] = min(app_of.get(p, 0) for p in dom_players)
                dom_any_fb[poss] = any(fb_of.get(p, 1.0) >= 1.0 for p in dom_players)
                traded = False
                for p in [int(x) for x in panel.seg_offense[best_seg]]:
                    if p in last_team and last_team[p] != int(panel.off_team_code[poss]):
                        traded = True
                for p in [int(x) for x in panel.seg_defense[best_seg]]:
                    if p in last_team and last_team[p] != int(panel.def_team_code[poss]):
                        traded = True
                dom_any_traded[poss] = traded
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
        # Update last-team memory only after the whole date (strictly earlier).
        for poss in group:
            s0, s1 = int(starts[poss]), int(starts[poss + 1])
            for s in range(s0, s1):
                for p in panel.seg_offense[s]:
                    last_team[int(p)] = int(panel.off_team_code[poss])
                for p in panel.seg_defense[s]:
                    last_team[int(p)] = int(panel.def_team_code[poss])
    return SkillPanel(
        u_ord=np.asarray(u_ord_list, dtype=np.int64),
        u_player=np.asarray(u_player_list, dtype=np.int64),
        x=np.vstack(x_rows) if x_rows else np.zeros((0, len(FEATURE_NAMES))),
        appearances=np.asarray(app_rows, dtype=np.int64),
        fallback_rate=np.asarray(fb_rows, dtype=np.float64),
        seg_off_u=seg_off_u,
        seg_def_u=seg_def_u,
        seg_off_code=seg_off_code,
        seg_pair_code=seg_pair_code,
        spacing_own=spacing_own,
        creation_own=creation_own,
        usage_hhi_own=usage_hhi_own,
        protection_def=protection_def,
        pressure_def=pressure_def,
        dominant_off_lineup=dominant_off,
        dominant_pair=dominant_pair,
        dominant_min_appearances=dom_min_app,
        dominant_any_fallback=dom_any_fb,
        dominant_any_debut_team_change=dom_any_traded,
        mixed_segment=mixed,
        ev_fg3_present=ev_fg3,
        ev_ft_present=ev_ft,
        ev_scoreless=(panel.y_pp100 == 0).astype(np.float64),
    )


def seen_lineup_codes(
    panel: LineupPanel,
    skill: SkillPanel,
    *,
    train_mask: BoolArr,
) -> tuple[set[int], set[int]]:
    """Offense/pair codes appearing with positive weight in training possessions."""
    seg_mask = train_mask[panel.seg_possession] & (panel.seg_share > 0)
    off_seen = {int(c) for c in np.unique(skill.seg_off_code[seg_mask]).tolist()}
    pair_seen = {int(c) for c in np.unique(skill.seg_pair_code[seg_mask]).tolist()}
    off_seen.discard(-1)
    pair_seen.discard(-1)
    return off_seen, pair_seen


def fresh_masks(
    panel: LineupPanel,
    skill: SkillPanel,
    *,
    train_mask: BoolArr,
    eval_mask: BoolArr,
) -> dict[str, BoolArr]:
    """Fresh/repeat slices (aligned to eval rows) from dominant-segment codes."""
    off_seen, pair_seen = seen_lineup_codes(panel, skill, train_mask=train_mask)
    rows = np.flatnonzero(eval_mask)
    # dominant == -1 (no positive-weight segment) is never counted fresh.
    fresh_off = np.asarray(
        [
            int(skill.dominant_off_lineup[r]) >= 0
            and int(skill.dominant_off_lineup[r]) not in off_seen
            for r in rows
        ],
        dtype=bool,
    )
    fresh_pair = np.asarray(
        [
            int(skill.dominant_pair[r]) >= 0 and int(skill.dominant_pair[r]) not in pair_seen
            for r in rows
        ],
        dtype=bool,
    )
    return {
        "fresh_offense_lineup": fresh_off,
        "repeat_offense_lineup": ~fresh_off,
        "fresh_pair_diagnostic": fresh_pair,
        "repeat_pair_diagnostic": ~fresh_pair,
    }


# --- informed #641 export ---------------------------------------------------------


@dataclass(frozen=True)
class ExportRating:
    off: float
    def_: float
    intercept: float


@dataclass
class ExportData:
    path: Path
    sha256: str
    rows: int
    ratings: dict[tuple[int, int], ExportRating]  # (player_id, origin_ord)
    intercept_by_date: dict[int, float]
    max_origin: date
    min_origin: date


def load_export(
    path: Path, *, expected_sha256: str = EXPORT_SHA256, expected_rows: int = EXPORT_EXPECTED_ROWS
) -> ExportData:
    """Load the pinned #641 export, failing closed on any SHA drift."""
    actual = _sha256_file(path)
    if actual != expected_sha256:
        raise ValueError(f"#641 export SHA-256 {actual} differs from pin {expected_sha256}")
    ratings: dict[tuple[int, int], ExportRating] = {}
    intercept_by_date: dict[int, float] = {}
    n_rows = 0
    max_origin = date.min
    min_origin = date.max
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        required = {
            "player_id",
            "origin_date",
            "off_per100",
            "def_per100",
            "scoring_intercept_per100",
            "fold_label",
            "train_weight",
            "residual_fit_through",
        }
        if reader.fieldnames is None or not required.issubset(set(reader.fieldnames)):
            raise ValueError("#641 export missing required columns")
        for row in reader:
            n_rows += 1
            origin = date.fromisoformat(str(row["origin_date"]))
            require_dev_cutoff(origin, what="#641 export origin")
            fit_through = date.fromisoformat(str(row["residual_fit_through"]))
            require_fit_before_origin(fit_through, origin, what="#641 export residual fit")
            if str(row["train_weight"]) != "ftaware":
                raise ValueError("#641 export must be the ftaware primary arm")
            if str(row["fold_label"]) not in ("dev_2021_22", "dev_2022_23"):
                raise ValueError(f"#641 export unexpected fold_label {row['fold_label']!r}")
            pid = int(row["player_id"])
            rating = ExportRating(
                float(row["off_per100"]),
                float(row["def_per100"]),
                float(row["scoring_intercept_per100"]),
            )
            key = (pid, origin.toordinal())
            if key in ratings:
                raise ValueError(f"#641 export duplicate key {key}")
            ratings[key] = rating
            prior = intercept_by_date.get(origin.toordinal())
            if prior is None:
                intercept_by_date[origin.toordinal()] = rating.intercept
            elif abs(prior - rating.intercept) > 1e-9:
                raise ValueError(f"#641 export intercept inconsistent on {origin}")
            max_origin = max(max_origin, origin)
            min_origin = min(min_origin, origin)
    if n_rows != int(expected_rows):
        raise ValueError(f"#641 export rows {n_rows} != pinned {expected_rows}")
    return ExportData(path, actual, n_rows, ratings, intercept_by_date, max_origin, min_origin)


def export_predict(
    panel: LineupPanel, export: ExportData, rows: IntArr
) -> tuple[FloatArr, dict[str, Any]]:
    """Informed additive prediction from centered #641 ratings (SUM form).

    ``pred = I_centered + sum_seg share * (sum_off off_c - sum_def def_c)``.
    Players without an export row on that date contribute the declared
    fallback 0 (centered); coverage is counted, never hidden.
    """
    starts = segment_starts(panel)
    pred = np.zeros(len(rows), dtype=np.float64)
    n_missing_players = 0
    n_missing_slots = 0
    for i, poss in enumerate(rows.tolist()):
        day = int(panel.known_ord[poss])
        intercept = export.intercept_by_date.get(day)
        total = 0.0
        for s in range(int(starts[poss]), int(starts[poss + 1])):
            w = float(panel.seg_share[s])
            if w <= 0:
                continue
            for pid in panel.seg_offense[s].tolist():
                rating = export.ratings.get((int(pid), day))
                if rating is None:
                    n_missing_slots += 1
                    n_missing_players += 1
                else:
                    total += w * rating.off
            for pid in panel.seg_defense[s].tolist():
                rating = export.ratings.get((int(pid), day))
                if rating is None:
                    n_missing_slots += 1
                    n_missing_players += 1
                else:
                    total -= w * rating.def_
        if intercept is None:
            raise ValueError(f"no #641 intercept on {date.fromordinal(day)}")
        pred[i] = intercept + total
    info = {
        "n_missing_player_slots": int(n_missing_slots),
        "n_possessions": int(len(rows)),
        "intercept_by_date_count": int(len(export.intercept_by_date)),
    }
    return pred, info


# --- additive and team-only baselines ----------------------------------------------


def _design_for_rows(panel: LineupPanel, mask: BoolArr) -> tuple[csr_matrix, IntArr]:
    rows_present = np.flatnonzero(mask)
    remap = np.full(len(panel), -1, dtype=np.int64)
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


def fit_additive(panel: LineupPanel, train_mask: BoolArr) -> tuple[float, FloatArr]:
    cfg = LuckConfig(
        offense_ridge=OFFENSE_RIDGE, defense_ridge=DEFENSE_RIDGE, temporal_days=TEMPORAL_DAYS
    )
    matrix, rows = _design_for_rows(panel, train_mask)
    return fit_effects(matrix, panel.player_ids, panel.y_pp100[rows], cfg)


def additive_predict(
    panel: LineupPanel, intercept: float, effects: FloatArr, mask: BoolArr
) -> tuple[FloatArr, IntArr]:
    matrix, rows = _design_for_rows(panel, mask)
    return predict_effects(float(intercept), effects, matrix), rows


def _team_design(panel: LineupPanel, mask: BoolArr) -> tuple[csr_matrix, IntArr]:
    rows_present = np.flatnonzero(mask)
    remap = np.full(len(panel), -1, dtype=np.int64)
    remap[rows_present] = np.arange(len(rows_present))
    seg_mask = mask[panel.seg_possession] & (panel.seg_share > 0)
    local = remap[panel.seg_possession[seg_mask]]
    shares = panel.seg_share[seg_mask]
    totals = np.bincount(local, weights=shares, minlength=len(rows_present))
    totals = np.where(totals > 0, totals, 1.0)
    w = shares / totals[local]
    n_teams = len(panel.team_labels)
    rows_out = np.concatenate([local, local])
    cols_out = np.concatenate(
        [
            1 + panel.off_team_code[panel.seg_possession[seg_mask]],
            1 + n_teams + panel.def_team_code[panel.seg_possession[seg_mask]],
        ]
    )
    vals_out = np.concatenate([w, -w])
    matrix = coo_matrix(
        (vals_out, (rows_out, cols_out)), shape=(len(rows_present), 1 + 2 * n_teams)
    ).tocsr()
    # intercept column
    matrix = matrix.tolil()
    matrix[:, 0] = 1.0
    return matrix.tocsr(), rows_present


def fit_team_only(panel: LineupPanel, train_mask: BoolArr) -> FloatArr:
    """Shrunk team offence/defence effects (ridges 4000/8000, unpenalised mean)."""
    matrix, rows = _team_design(panel, train_mask)
    n_teams = len(panel.team_labels)
    dim = 1 + 2 * n_teams
    penalty = np.zeros(dim)
    penalty[1 : 1 + n_teams] = OFFENSE_RIDGE
    penalty[1 + n_teams :] = DEFENSE_RIDGE
    xtx = (matrix.T @ matrix).toarray() + np.diag(penalty)
    xty = np.asarray(matrix.T @ panel.y_pp100[rows]).ravel()
    return np.linalg.solve(xtx, xty)


def team_predict(panel: LineupPanel, coef: FloatArr, mask: BoolArr) -> tuple[FloatArr, IntArr]:
    matrix, rows = _team_design(panel, mask)
    return np.asarray(matrix @ coef).ravel(), rows


def decomposition(
    panel: LineupPanel,
    *,
    intercept: float,
    effects: FloatArr,
    correction: FloatArr,
    mask: BoolArr,
    trait_main_effects: FloatArr | None = None,
) -> dict[str, FloatArr]:
    """Exact reconstruction with main effects OUTSIDE the interaction field.

    ``reconstructed = intercept_context + neutral_player + trait_main_effects
    + interaction`` where ``interaction = correction - trait_main_effects``
    exactly (repair B2). Without ``trait_main_effects`` the interaction
    field carries the whole correction (non-trait arms).
    """
    base, rows = additive_predict(panel, float(intercept), effects, mask)
    neutral = base - float(intercept)
    corr = np.asarray(correction, dtype=np.float64)
    if trait_main_effects is None:
        main = np.zeros(len(rows), dtype=np.float64)
    else:
        main = np.asarray(trait_main_effects, dtype=np.float64)
        if main.shape != corr.shape:
            raise ValueError("trait_main_effects misaligned with correction")
    interaction = corr - main
    recon = float(intercept) + neutral + main + interaction
    return {
        "intercept_context": np.full(len(rows), float(intercept)),
        "neutral_player": neutral,
        "trait_main_effects": main,
        "interaction": interaction,
        "reconstructed": recon,
        "additive": base,
    }


# --- pooling and stage bundles ----------------------------------------------------


def fit_feature_stats(x: FloatArr, rows: IntArr) -> tuple[FloatArr, FloatArr]:
    """Per-column mean/sd over training unique rows (NaN-aware; sd floor 1)."""
    if len(rows) == 0:
        raise ValueError("feature statistics need at least one training row")
    sub = x[np.asarray(rows, dtype=np.int64)]
    mean = np.nanmean(sub, axis=0)
    sd = np.nanstd(sub, axis=0)
    mean = np.where(np.isfinite(mean), mean, 0.0)
    sd = np.where(np.isfinite(sd) & (sd > 0), sd, 1.0)
    return np.asarray(mean, dtype=np.float64), np.asarray(sd, dtype=np.float64)


def standardize_features(x: FloatArr, mean: FloatArr, sd: FloatArr) -> FloatArr:
    """Standardize with fallback (NaN) mapped to the training mean (0 here)."""
    z = (np.asarray(x, dtype=np.float64) - mean) / sd
    return np.where(np.isfinite(z), z, 0.0)


@dataclass
class StageData:
    """One stage (inner/outer train or eval) with pooling matrices aligned to rows."""

    rows: IntArr  # global possession indices
    y: FloatArr
    additive: FloatArr
    residual: FloatArr  # y - additive
    z_u: FloatArr  # standardized features for local unique player-dates
    u_global: IntArr  # local -> global skill row
    u_ord: IntArr  # known_day ordinal per local unique row
    p_off_u: csr_matrix
    p_def_u: csr_matrix
    p_off_p: csr_matrix
    p_def_p: csr_matrix
    spacing_own: FloatArr
    creation_own: FloatArr
    usage_hhi_own: FloatArr
    protection_def: FloatArr
    pressure_def: FloatArr
    off_core: FloatArr
    def_core: FloatArr
    ev_fg3: FloatArr
    ev_scoreless: FloatArr
    low_weight: BoolArr


def _pooling_matrix(
    n_rows: int,
    seg_poss_local: IntArr,
    seg_share_sel: FloatArr,
    seg_cols: NDArray[np.int64],
    n_cols: int,
) -> tuple[csr_matrix, FloatArr]:
    totals = np.bincount(seg_poss_local, weights=seg_share_sel, minlength=n_rows)
    safe = np.where(totals > 0, totals, 1.0)
    w_seg = seg_share_sel / safe[seg_poss_local]
    rows_out = np.repeat(seg_poss_local, 5)
    cols_out = seg_cols.ravel().astype(np.int64)
    vals_out = np.repeat(w_seg / 5.0, 5)
    keep = cols_out >= 0
    matrix = coo_matrix(
        (vals_out[keep], (rows_out[keep], cols_out[keep])), shape=(n_rows, n_cols)
    ).tocsr()
    return matrix, totals


def build_stage(
    panel: LineupPanel,
    skill: SkillPanel,
    *,
    stage_rows: IntArr,
    stat_rows: IntArr,
    additive: FloatArr,
) -> StageData:
    """Build pooling matrices and standardized features for one stage.

    Feature statistics come from unique player-dates appearing in
    ``stat_rows`` (training) only. Pooling weights are positive segment
    shares renormalised per possession, split equally over the five
    players (mean pooling), so permuting players within a segment leaves
    every matrix unchanged.
    """
    stage_rows = np.asarray(stage_rows, dtype=np.int64)
    remap = np.full(len(panel), -1, dtype=np.int64)
    remap[stage_rows] = np.arange(len(stage_rows))
    seg_sel = remap[panel.seg_possession] >= 0
    seg_idx = np.flatnonzero(seg_sel & (panel.seg_share > 0))
    seg_local = remap[panel.seg_possession[seg_idx]]
    seg_share_sel = panel.seg_share[seg_idx]
    # unique player-date rows for this stage
    stat_seg = np.isin(panel.seg_possession, np.asarray(stat_rows, dtype=np.int64))
    stat_u = np.unique(
        np.concatenate(
            [
                skill.seg_off_u[stat_seg & (panel.seg_share > 0)].ravel(),
                skill.seg_def_u[stat_seg & (panel.seg_share > 0)].ravel(),
            ]
        )
    )
    stat_u = stat_u[(stat_u >= 0) & (stat_u < len(skill.x))]
    mean, sd = fit_feature_stats(skill.x, stat_u.astype(np.int64))
    stage_u = np.unique(
        np.concatenate([skill.seg_off_u[seg_idx].ravel(), skill.seg_def_u[seg_idx].ravel()])
    )
    stage_u = stage_u[(stage_u >= 0) & (stage_u < len(skill.x))].astype(np.int64)
    u_map = np.full(len(skill.x), -1, dtype=np.int64)
    u_map[stage_u] = np.arange(len(stage_u))
    z_u = standardize_features(skill.x[stage_u], mean, sd)
    off_cols_u = u_map[skill.seg_off_u[seg_idx].astype(np.int64)]
    def_cols_u = u_map[skill.seg_def_u[seg_idx].astype(np.int64)]
    p_off_u, totals = _pooling_matrix(
        len(stage_rows), seg_local, seg_share_sel, off_cols_u, len(stage_u)
    )
    p_def_u, _ = _pooling_matrix(
        len(stage_rows), seg_local, seg_share_sel, def_cols_u, len(stage_u)
    )
    player_pos = np.searchsorted(
        np.asarray(panel.player_ids, dtype=np.int64), panel.seg_offense[seg_idx].astype(np.int64)
    )
    player_pos_def = np.searchsorted(
        np.asarray(panel.player_ids, dtype=np.int64), panel.seg_defense[seg_idx].astype(np.int64)
    )
    p_off_p, _ = _pooling_matrix(
        len(stage_rows), seg_local, seg_share_sel, player_pos, len(panel.player_ids)
    )
    p_def_p, _ = _pooling_matrix(
        len(stage_rows), seg_local, seg_share_sel, player_pos_def, len(panel.player_ids)
    )
    core = list(CORE_IDX)
    off_core = np.asarray(p_off_u @ z_u[:, core], dtype=np.float64)
    def_core = np.asarray(p_def_u @ z_u[:, core], dtype=np.float64)
    low_weight = totals < 0.5
    off_core[low_weight] = 0.0
    def_core[low_weight] = 0.0
    y = panel.y_pp100[stage_rows]
    add = np.asarray(additive, dtype=np.float64)
    if add.shape != y.shape:
        raise ValueError("additive predictions misaligned with stage rows")
    return StageData(
        rows=stage_rows,
        y=y,
        additive=add,
        residual=y - add,
        z_u=z_u,
        u_global=stage_u,
        u_ord=skill.u_ord[stage_u],
        p_off_u=p_off_u,
        p_def_u=p_def_u,
        p_off_p=p_off_p,
        p_def_p=p_def_p,
        spacing_own=skill.spacing_own[stage_rows],
        creation_own=skill.creation_own[stage_rows],
        usage_hhi_own=skill.usage_hhi_own[stage_rows],
        protection_def=skill.protection_def[stage_rows],
        pressure_def=skill.pressure_def[stage_rows],
        off_core=off_core,
        def_core=def_core,
        ev_fg3=skill.ev_fg3_present[stage_rows],
        ev_scoreless=skill.ev_scoreless[stage_rows],
        low_weight=low_weight,
    )


def _clip_correction(values: FloatArr) -> FloatArr:
    out = np.clip(np.asarray(values, dtype=np.float64), -MAX_CORRECTION, MAX_CORRECTION)
    return np.where(np.isfinite(out), out, 0.0)


def _ridge_solve(x: FloatArr, target: FloatArr, lam: float) -> FloatArr:
    dim = int(x.shape[1])
    xtx = x.T @ x + float(lam) * np.eye(dim)
    return np.linalg.solve(xtx, x.T @ target)


# --- fixed-trait linear control ----------------------------------------------------


@dataclass(frozen=True)
class FixedTraitsModel:
    beta: FloatArr  # per TRAIT_NAMES order
    raw_mean: FloatArr
    raw_sd: FloatArr
    spacing_mean: float
    spacing_sd: float
    protection_mean: float
    protection_sd: float
    lam: float

    def _design(self, stage: StageData) -> FloatArr:
        raw = raw_interaction_arrays(
            stage.spacing_own,
            stage.protection_def,
            stage.creation_own,
            stage.usage_hhi_own,
            stage.pressure_def,
            spacing_term_stats=(self.spacing_mean, self.spacing_sd),
            protection_term_stats=(self.protection_mean, self.protection_sd),
        )
        cols: list[FloatArr] = []
        for j, name in enumerate(TRAIT_NAMES):
            arr = np.asarray(raw[name], dtype=np.float64)
            z = (arr - self.raw_mean[j]) / self.raw_sd[j]
            cols.append(np.where(np.isfinite(z), z, 0.0))
        return np.column_stack(cols) if cols else np.zeros((len(stage.rows), 0))

    def predict(self, stage: StageData) -> FloatArr:
        corr = self._design(stage) @ self.beta
        corr = _clip_correction(corr)
        corr[stage.low_weight] = 0.0
        return corr


def fit_fixed_traits(stage: StageData, *, lam: float) -> FixedTraitsModel:
    spacing_mean, spacing_sd = component_stats(stage.spacing_own)
    protection_mean, protection_sd = component_stats(stage.protection_def)
    raw = raw_interaction_arrays(
        stage.spacing_own,
        stage.protection_def,
        stage.creation_own,
        stage.usage_hhi_own,
        stage.pressure_def,
        spacing_term_stats=(spacing_mean, spacing_sd),
        protection_term_stats=(protection_mean, protection_sd),
    )
    cols: list[FloatArr] = []
    means: list[float] = []
    sds: list[float] = []
    for name in TRAIT_NAMES:
        arr = np.asarray(raw[name], dtype=np.float64)
        finite = arr[np.isfinite(arr)]
        mu = float(finite.mean()) if len(finite) else 0.0
        sdv = float(finite.std()) if len(finite) else 1.0
        if not math.isfinite(sdv) or sdv <= 0:
            sdv = 1.0
        means.append(mu)
        sds.append(sdv)
        z = (arr - mu) / sdv
        cols.append(np.where(np.isfinite(z), z, 0.0))
    x = np.column_stack(cols)
    keep = ~stage.low_weight
    beta = _ridge_solve(x[keep], stage.residual[keep], float(lam))
    return FixedTraitsModel(
        beta=np.asarray(beta, dtype=np.float64),
        raw_mean=np.asarray(means, dtype=np.float64),
        raw_sd=np.asarray(sds, dtype=np.float64),
        spacing_mean=float(spacing_mean),
        spacing_sd=float(spacing_sd),
        protection_mean=float(protection_mean),
        protection_sd=float(protection_sd),
        lam=float(lam),
    )


# --- low-rank trait bilinear --------------------------------------------------------


@dataclass(frozen=True)
class LowRankTraitModel:
    """Combined arm (repair B2): rank-3 cross term PLUS linear main effects.

    ``predict`` returns clip(cross + main). The component split is exposed
    via :meth:`predict_components`; the combined arm alone cannot support
    an interaction claim (only ``TraitPureBilinearModel`` can).
    """

    w_cross: FloatArr  # rank-truncated (core x core)
    b_off: FloatArr
    b_def: FloatArr
    lam: float
    rank: int
    retained_share: float

    def predict_components(self, stage: StageData) -> tuple[FloatArr, FloatArr]:
        """Unclipped (trait_main_effects, pure_cross) components."""
        cross = np.sum((stage.off_core @ self.w_cross) * stage.def_core, axis=1)
        main = stage.off_core @ self.b_off + stage.def_core @ self.b_def
        return np.asarray(main, dtype=np.float64), np.asarray(cross, dtype=np.float64)

    def predict(self, stage: StageData) -> FloatArr:
        main, cross = self.predict_components(stage)
        corr = _clip_correction(main + cross)
        corr[stage.low_weight] = 0.0
        return corr


@dataclass(frozen=True)
class TraitLinearMainModel:
    """Main-effects-only control (repair B2): off/def linear terms, no cross."""

    b_off: FloatArr
    b_def: FloatArr
    lam: float

    def predict_components(self, stage: StageData) -> tuple[FloatArr, FloatArr]:
        main = stage.off_core @ self.b_off + stage.def_core @ self.b_def
        return np.asarray(main, dtype=np.float64), np.zeros(len(stage.rows), dtype=np.float64)

    def predict(self, stage: StageData) -> FloatArr:
        main, _cross = self.predict_components(stage)
        corr = _clip_correction(main)
        corr[stage.low_weight] = 0.0
        return corr


@dataclass(frozen=True)
class TraitPureBilinearModel:
    """Pure with/against cross term only (repair B2); no linear main effects."""

    w_cross: FloatArr
    lam: float
    rank: int
    retained_share: float

    def predict_components(self, stage: StageData) -> tuple[FloatArr, FloatArr]:
        cross = np.sum((stage.off_core @ self.w_cross) * stage.def_core, axis=1)
        return np.zeros(len(stage.rows), dtype=np.float64), np.asarray(cross, dtype=np.float64)

    def predict(self, stage: StageData) -> FloatArr:
        _main, cross = self.predict_components(stage)
        corr = _clip_correction(cross)
        corr[stage.low_weight] = 0.0
        return corr


def split_trait_correction(model: Any, stage: StageData) -> tuple[FloatArr, FloatArr, FloatArr]:
    """(total_clipped, main_field, cross_field) with fields summing exactly.

    Clip-scaling: both unclipped components are scaled by the same factor
    so their sum equals the clipped total (repair B2 decomposition).
    """
    main_u, cross_u = model.predict_components(stage)
    total_c = _clip_correction(np.asarray(main_u) + np.asarray(cross_u))
    total_c = np.asarray(total_c, dtype=np.float64)
    total_c[stage.low_weight] = 0.0
    total_u = np.asarray(main_u, dtype=np.float64) + np.asarray(cross_u, dtype=np.float64)
    scale = np.where(np.abs(total_u) > 0, total_c / np.where(total_u == 0, 1.0, total_u), 0.0)
    main_field = np.asarray(main_u, dtype=np.float64) * scale
    cross_field = np.asarray(cross_u, dtype=np.float64) * scale
    main_field[stage.low_weight] = 0.0
    cross_field[stage.low_weight] = 0.0
    return total_c, main_field, cross_field


def _truncate_rank(w: FloatArr, rank: int) -> tuple[FloatArr, float]:
    if w.size == 0:
        return w, 1.0
    u, s, vt = np.linalg.svd(w, full_matrices=False)
    r = int(min(rank, len(s)))
    kept = (u[:, :r] * s[:r]) @ vt[:r, :]
    total = float(np.sum(s**2))
    retained = float(np.sum(s[:r] ** 2) / total) if total > 0 else 1.0
    return np.asarray(kept, dtype=np.float64), retained


def fit_lowrank_trait(
    stage: StageData, *, lam: float, rank: int = LOWRANK_TRAIT_RANK
) -> LowRankTraitModel:
    off, dfn = stage.off_core, stage.def_core
    k = int(off.shape[1])
    outer = (off[:, :, None] * dfn[:, None, :]).reshape(len(off), k * k)
    x = np.column_stack([outer, off, dfn])
    keep = ~stage.low_weight
    beta = _ridge_solve(x[keep], stage.residual[keep], float(lam))
    w_full = beta[: k * k].reshape(k, k)
    w_rank, retained = _truncate_rank(np.asarray(w_full, dtype=np.float64), int(rank))
    return LowRankTraitModel(
        w_cross=w_rank,
        b_off=np.asarray(beta[k * k : k * k + k], dtype=np.float64),
        b_def=np.asarray(beta[k * k + k :], dtype=np.float64),
        lam=float(lam),
        rank=int(rank),
        retained_share=float(retained),
    )


def fit_trait_linear_main(stage: StageData, *, lam: float) -> TraitLinearMainModel:
    """Ridge on [off_core, def_core] only (repair B2 main-effects control)."""
    k = int(stage.off_core.shape[1])
    x = np.column_stack([stage.off_core, stage.def_core])
    keep = ~stage.low_weight
    beta = _ridge_solve(x[keep], stage.residual[keep], float(lam))
    return TraitLinearMainModel(
        b_off=np.asarray(beta[:k], dtype=np.float64),
        b_def=np.asarray(beta[k:], dtype=np.float64),
        lam=float(lam),
    )


def fit_trait_pure_bilinear(
    stage: StageData, *, lam: float, rank: int = LOWRANK_TRAIT_RANK
) -> TraitPureBilinearModel:
    """Ridge on outer(off,def) only, SVD-truncated to ``rank`` (repair B2)."""
    off, dfn = stage.off_core, stage.def_core
    k = int(off.shape[1])
    outer = (off[:, :, None] * dfn[:, None, :]).reshape(len(off), k * k)
    keep = ~stage.low_weight
    beta = _ridge_solve(outer[keep], stage.residual[keep], float(lam))
    w_rank, retained = _truncate_rank(beta.reshape(k, k), int(rank))
    return TraitPureBilinearModel(
        w_cross=w_rank, lam=float(lam), rank=int(rank), retained_share=float(retained)
    )


# --- low-rank ID embeddings (Adam) ---------------------------------------------------


@dataclass
class LowRankIDModel:
    """ID embeddings with fixed unit scale and in-loss tanh bound (NB1).

    The original free ``alpha`` was exempt from weight decay and the
    +/-2 clip applied only at inference (train/inference mismatch). Repair:
    alpha is fixed at 1.0 (removed) and training uses
    ``bound_std * tanh(dot / bound_std)`` with
    ``bound_std = MAX_CORRECTION / resid_sd``, so the trained function is
    exactly the predicted function.
    """

    u_emb: FloatArr  # (P, d) offensive embeddings
    v_emb: FloatArr  # (P, d) defensive embeddings
    resid_sd: float
    wd: float
    bound_std: float = 1.0
    train_loss: float = float("nan")
    train_grad_norm: float = float("nan")

    def predict(self, stage: StageData) -> FloatArr:
        mo = np.asarray(stage.p_off_p @ self.u_emb, dtype=np.float64)
        md = np.asarray(stage.p_def_p @ self.v_emb, dtype=np.float64)
        dot = np.sum(mo * md, axis=1)
        bnd = float(self.bound_std)
        pred_std = bnd * np.tanh(dot / bnd) if bnd > 0 else dot
        corr = _clip_correction(pred_std * float(self.resid_sd))
        corr[stage.low_weight] = 0.0
        return corr


def _adam_step(
    params: dict[str, FloatArr],
    grads: dict[str, FloatArr],
    state: dict[str, tuple[FloatArr, FloatArr]],
    *,
    lr: float,
    step: int,
    decay_keys: frozenset[str],
    wd: float,
) -> None:
    b1, b2, eps = 0.9, 0.999, 1e-8
    for key, param in params.items():
        grad = grads[key]
        m, v = state.get(key, (np.zeros_like(param), np.zeros_like(param)))
        m = b1 * m + (1 - b1) * grad
        v = b2 * v + (1 - b2) * grad * grad
        state[key] = (m, v)
        m_hat = m / (1 - b1**step)
        v_hat = v / (1 - b2**step)
        update = lr * m_hat / (np.sqrt(v_hat) + eps)
        if key in decay_keys and wd != 0.0:
            update = update + lr * float(wd) * param
        params[key] = param - update


def _lowrank_id_loss_grad(
    params: dict[str, FloatArr],
    stage: StageData,
    target_std: FloatArr,
    mask: BoolArr,
    *,
    bound_std: float,
) -> tuple[float, dict[str, FloatArr]]:
    """Loss/gradients for alpha=1 tanh-bounded ID embeddings (NB1)."""
    u_emb = params["U"]
    v_emb = params["V"]
    mo = np.asarray(stage.p_off_p @ u_emb, dtype=np.float64)
    md = np.asarray(stage.p_def_p @ v_emb, dtype=np.float64)
    dot = np.sum(mo * md, axis=1)
    bnd = float(bound_std)
    pred = bnd * np.tanh(dot / bnd) if bnd > 0 else dot
    n = int(np.count_nonzero(mask))
    if n == 0:
        raise ValueError("lowrank-id training mask is empty")
    diff = np.where(mask, pred - target_std, 0.0)
    loss = float(np.mean((pred[mask] - target_std[mask]) ** 2))
    g_pred = np.where(mask, 2.0 * diff / n, 0.0)
    # d/d dot of bnd*tanh(dot/bnd) is sech^2 = 1 - (pred/bnd)^2
    g_dot = g_pred * (1.0 - (pred / bnd) ** 2) if bnd > 0 else g_pred
    dmo = g_dot[:, None] * md
    dmd = g_dot[:, None] * mo
    g_u = np.asarray(stage.p_off_p.T @ dmo, dtype=np.float64)
    g_v = np.asarray(stage.p_def_p.T @ dmd, dtype=np.float64)
    return loss, {"U": g_u, "V": g_v}


def fit_lowrank_id(
    stage: StageData,
    *,
    n_players: int,
    wd: float,
    seed: int,
    iters: int = LOWRANK_ID_ITERS,
    lr: float = LOWRANK_ID_LR,
    dim: int = LOWRANK_ID_DIM,
) -> LowRankIDModel:
    resid_sd = (
        float(np.std(stage.residual[~stage.low_weight])) if (~stage.low_weight).any() else 1.0
    )
    if not math.isfinite(resid_sd) or resid_sd <= 0:
        resid_sd = 1.0
    target_std = stage.residual / resid_sd
    bound_std = MAX_CORRECTION / resid_sd
    mask = ~stage.low_weight
    rng = np.random.default_rng(int(seed))
    params: dict[str, FloatArr] = {
        "U": rng.normal(0.0, 0.1, size=(n_players, dim)).astype(np.float64),
        "V": rng.normal(0.0, 0.1, size=(n_players, dim)).astype(np.float64),
    }
    state: dict[str, tuple[FloatArr, FloatArr]] = {}
    for step in range(1, int(iters) + 1):
        _, grads = _lowrank_id_loss_grad(params, stage, target_std, mask, bound_std=bound_std)
        _adam_step(
            params,
            grads,
            state,
            lr=float(lr),
            step=step,
            decay_keys=frozenset({"U", "V"}),
            wd=float(wd),
        )
    exposure = (
        np.asarray(stage.p_off_p.sum(axis=0)).ravel()
        + np.asarray(stage.p_def_p.sum(axis=0)).ravel()
    )
    cold = exposure <= 0
    params["U"][cold] = 0.0
    params["V"][cold] = 0.0
    final_loss, final_grads = _lowrank_id_loss_grad(
        params, stage, target_std, mask, bound_std=bound_std
    )
    grad_norm = float(math.sqrt(sum(float(np.sum(g * g)) for g in final_grads.values())))
    return LowRankIDModel(
        u_emb=np.asarray(params["U"], dtype=np.float64),
        v_emb=np.asarray(params["V"], dtype=np.float64),
        resid_sd=resid_sd,
        wd=float(wd),
        bound_std=float(bound_std),
        train_loss=float(final_loss),
        train_grad_norm=grad_norm,
    )


# --- ID-free Deep Sets (numpy) -------------------------------------------------------


def deepsets_param_count(*, event: bool, dim: int = len(FEATURE_NAMES)) -> int:
    h1, h2, hh = DEEPSETS_H1, DEEPSETS_H2, DEEPSETS_HEAD_H
    count = dim * h1 + h1 + h1 * h2 + h2 + (3 * h2) * hh + hh + hh + 1
    if event:
        count += hh + 1
    return int(count)


def _init_deepsets(rng: np.random.Generator, *, dim: int, event: bool) -> dict[str, FloatArr]:
    def w(fan_in: int, fan_out: int) -> FloatArr:
        return rng.normal(0.0, math.sqrt(2.0 / max(fan_in, 1)), size=(fan_in, fan_out)).astype(
            np.float64
        )

    params: dict[str, FloatArr] = {
        "W1": w(dim, DEEPSETS_H1),
        "b1": np.zeros(DEEPSETS_H1),
        "W2": w(DEEPSETS_H1, DEEPSETS_H2),
        "b2": np.zeros(DEEPSETS_H2),
        "Wh1": w(3 * DEEPSETS_H2, DEEPSETS_HEAD_H),
        "bh1": np.zeros(DEEPSETS_HEAD_H),
        "wh2": w(DEEPSETS_HEAD_H, 1).ravel(),
        "bh2": np.zeros(1),
    }
    if event:
        params["we"] = w(DEEPSETS_HEAD_H, 1).ravel()
        params["be"] = np.zeros(1)
    return params


def deepsets_forward(
    params: Mapping[str, FloatArr],
    z_u: FloatArr,
    p_off_u: csr_matrix,
    p_def_u: csr_matrix,
    *,
    event: bool = False,
) -> tuple[FloatArr, FloatArr | None]:
    """Deep Sets forward pass (standardized-residual main head; optional event logit)."""
    a1 = z_u @ params["W1"] + params["b1"]
    r1 = np.maximum(a1, 0.0)
    phi = r1 @ params["W2"] + params["b2"]
    po = np.asarray(p_off_u @ phi, dtype=np.float64)
    pd = np.asarray(p_def_u @ phi, dtype=np.float64)
    xh = np.column_stack([po, pd, po * pd])
    ah = xh @ params["Wh1"] + params["bh1"]
    rh = np.maximum(ah, 0.0)
    main = rh @ params["wh2"] + float(params["bh2"][0])
    event_logit: FloatArr | None = None
    if event:
        event_logit = rh @ params["we"] + float(params["be"][0])
    return np.asarray(main, dtype=np.float64), event_logit


@dataclass
class DeepSetsModel:
    params: dict[str, FloatArr]
    resid_sd: float
    wd: float
    event_name: str | None
    main_weight: float
    event_weight: float
    train_loss: float = float("nan")
    train_grad_norm: float = float("nan")

    @property
    def has_event(self) -> bool:
        return self.event_name is not None

    def predict(self, stage: StageData, *, z_override: FloatArr | None = None) -> FloatArr:
        z = stage.z_u if z_override is None else z_override
        main, _ = deepsets_forward(
            params=self.params, z_u=z, p_off_u=stage.p_off_u, p_def_u=stage.p_def_u, event=False
        )
        corr = _clip_correction(main * float(self.resid_sd))
        corr[stage.low_weight] = 0.0
        return corr

    def predict_event(self, stage: StageData, *, z_override: FloatArr | None = None) -> FloatArr:
        if self.event_name is None:
            raise ValueError("event-only prediction needs an event head")
        z = stage.z_u if z_override is None else z_override
        _, logit = deepsets_forward(
            params=self.params, z_u=z, p_off_u=stage.p_off_u, p_def_u=stage.p_def_u, event=True
        )
        if logit is None:  # pragma: no cover - guarded above
            raise ValueError("event head missing")
        p = _sigmoid(logit)
        return np.asarray(p, dtype=np.float64)


def _sigmoid(x: FloatArr) -> FloatArr:
    """Numerically stable sigmoid (no plateau from clipping)."""
    x = np.asarray(x, dtype=np.float64)
    out = np.empty_like(x)
    pos = x >= 0
    out[pos] = 1.0 / (1.0 + np.exp(-x[pos]))
    exp_x = np.exp(x[~pos])
    out[~pos] = exp_x / (1.0 + exp_x)
    return out


def _deepsets_loss_grad(
    params_in: Mapping[str, FloatArr],
    z_u: FloatArr,
    p_off_u: csr_matrix,
    p_def_u: csr_matrix,
    target_std: FloatArr,
    main_mask: BoolArr,
    *,
    main_weight: float = 1.0,
    event_target: FloatArr | None = None,
    event_mask: BoolArr | None = None,
    event_weight: float = 0.0,
) -> tuple[float, dict[str, FloatArr]]:
    params = {k: np.asarray(v, dtype=np.float64) for k, v in params_in.items()}
    a1 = z_u @ params["W1"] + params["b1"]
    r1 = np.maximum(a1, 0.0)
    phi = r1 @ params["W2"] + params["b2"]
    po = np.asarray(p_off_u @ phi, dtype=np.float64)
    pd = np.asarray(p_def_u @ phi, dtype=np.float64)
    h2 = int(params["W2"].shape[1])
    xh = np.column_stack([po, pd, po * pd])
    ah = xh @ params["Wh1"] + params["bh1"]
    rh = np.maximum(ah, 0.0)
    main = rh @ params["wh2"] + float(params["bh2"][0])
    grads: dict[str, FloatArr] = {k: np.zeros_like(v) for k, v in params.items()}
    loss = 0.0
    g_main = np.zeros_like(main)
    n_main = int(np.count_nonzero(main_mask))
    if main_weight > 0 and n_main > 0:
        diff = np.where(main_mask, main - target_std, 0.0)
        loss += float(main_weight) * float(np.mean((main[main_mask] - target_std[main_mask]) ** 2))
        g_main = np.where(main_mask, float(main_weight) * 2.0 * diff / n_main, 0.0)
    g_event = np.zeros_like(main)
    if event_target is not None and event_mask is not None and event_weight > 0:
        if "we" not in params:
            raise ValueError("event loss requires an event head")
        logit = rh @ params["we"] + float(params["be"][0])
        p = _sigmoid(logit)
        m = event_mask & np.isfinite(event_target)
        n_ev = int(np.count_nonzero(m))
        if n_ev > 0:
            logit_m = logit[m]
            y_ev = event_target[m]
            # Stable BCE-with-logits; gradient below is (sigmoid(logit)-y)
            # with the same unclipped sigmoid, so loss/gradient agree everywhere.
            bce_i = np.maximum(logit_m, 0.0) - logit_m * y_ev + np.log1p(np.exp(-np.abs(logit_m)))
            loss += float(event_weight) * float(np.mean(bce_i))
            g_event = np.where(
                m,
                float(event_weight)
                * (p - np.where(np.isfinite(event_target), event_target, 0.0))
                / n_ev,
                0.0,
            )
    grads["wh2"] = rh.T @ g_main
    grads["bh2"] = np.asarray([float(np.sum(g_main))])
    drh = np.outer(g_main, params["wh2"])
    if "we" in params:
        grads["we"] = rh.T @ g_event
        grads["be"] = np.asarray([float(np.sum(g_event))])
        drh = drh + np.outer(g_event, params["we"])
    dah = drh * (ah > 0)
    grads["Wh1"] = xh.T @ dah
    grads["bh1"] = np.sum(dah, axis=0)
    dxh = dah @ params["Wh1"].T
    dpo = dxh[:, :h2] + dxh[:, 2 * h2 :] * pd
    dpd = dxh[:, h2 : 2 * h2] + dxh[:, 2 * h2 :] * po
    dphi = np.asarray(p_off_u.T @ dpo, dtype=np.float64) + np.asarray(
        p_def_u.T @ dpd, dtype=np.float64
    )
    grads["W2"] = r1.T @ dphi
    grads["b2"] = np.sum(dphi, axis=0)
    dr1 = dphi @ params["W2"].T
    da1 = dr1 * (a1 > 0)
    grads["W1"] = z_u.T @ da1
    grads["b1"] = np.sum(da1, axis=0)
    return loss, grads


def fit_deepsets(
    stage: StageData,
    *,
    wd: float,
    seed: int,
    event_name: str | None = None,
    main_weight: float = 1.0,
    event_weight: float = 0.0,
    iters: int = DEEPSETS_ITERS,
    lr: float = DEEPSETS_LR,
) -> DeepSetsModel:
    resid_sd = (
        float(np.std(stage.residual[~stage.low_weight])) if (~stage.low_weight).any() else 1.0
    )
    if not math.isfinite(resid_sd) or resid_sd <= 0:
        resid_sd = 1.0
    target_std = stage.residual / resid_sd
    main_mask = ~stage.low_weight
    event_target: FloatArr | None = None
    event_mask: BoolArr | None = None
    if event_name == EVENT_FG3:
        event_target = stage.ev_fg3
        event_mask = np.isfinite(stage.ev_fg3) & ~stage.low_weight
    elif event_name == EVENT_SCORELESS:
        event_target = stage.ev_scoreless
        event_mask = ~stage.low_weight
    elif event_name is not None:
        raise ValueError(f"unknown event head {event_name!r}")
    rng = np.random.default_rng(int(seed))
    params = _init_deepsets(rng, dim=int(stage.z_u.shape[1]), event=event_name is not None)
    state: dict[str, tuple[FloatArr, FloatArr]] = {}
    decay_keys = frozenset({"W1", "W2", "Wh1", "wh2", "we"})
    for step in range(1, int(iters) + 1):
        _, grads = _deepsets_loss_grad(
            params,
            stage.z_u,
            stage.p_off_u,
            stage.p_def_u,
            target_std,
            main_mask,
            main_weight=float(main_weight) if event_name is None or main_weight > 0 else 0.0,
            event_target=event_target,
            event_mask=event_mask,
            event_weight=float(event_weight),
        )
        _adam_step(
            params, grads, state, lr=float(lr), step=step, decay_keys=decay_keys, wd=float(wd)
        )
    final_loss, final_grads = _deepsets_loss_grad(
        params,
        stage.z_u,
        stage.p_off_u,
        stage.p_def_u,
        target_std,
        main_mask,
        main_weight=float(main_weight) if event_name is None or main_weight > 0 else 0.0,
        event_target=event_target,
        event_mask=event_mask,
        event_weight=float(event_weight),
    )
    grad_norm = float(math.sqrt(sum(float(np.sum(g * g)) for g in final_grads.values())))
    return DeepSetsModel(
        params={k: np.asarray(v, dtype=np.float64) for k, v in params.items()},
        resid_sd=resid_sd,
        wd=float(wd),
        event_name=event_name,
        main_weight=float(main_weight),
        event_weight=float(event_weight),
        train_loss=float(final_loss),
        train_grad_norm=grad_norm,
    )


# --- 3-seed averaging for stochastic arms (repair B3) -------------------------------


@dataclass
class SeedAveragedModel:
    """Mean of per-seed predictions over SEED_SET seeds (repair B3).

    Aggregation is per-seed *prediction* averaging (each seed model is
    fitted independently; corrections/event probabilities are averaged,
    then the main correction is clipped again). Per-seed training
    loss/gradient-norm diagnostics are retained for the evidence.
    """

    models: tuple[Any, ...]
    seeds: tuple[int, ...]
    family: str

    def predict(self, stage: StageData, *, z_override: FloatArr | None = None) -> FloatArr:
        preds: list[FloatArr] = []
        for model in self.models:
            if isinstance(model, DeepSetsModel):
                preds.append(
                    np.asarray(model.predict(stage, z_override=z_override), dtype=np.float64)
                )
            else:
                preds.append(np.asarray(model.predict(stage), dtype=np.float64))
        return _clip_correction(np.mean(np.stack(preds, axis=0), axis=0))

    def predict_event(self, stage: StageData, *, z_override: FloatArr | None = None) -> FloatArr:
        probs: list[FloatArr] = []
        for model in self.models:
            if not isinstance(model, DeepSetsModel):
                raise ValueError("predict_event is only available for Deep Sets seeds")
            probs.append(
                np.asarray(model.predict_event(stage, z_override=z_override), dtype=np.float64)
            )
        return np.mean(np.stack(probs, axis=0), axis=0)

    def diagnostics(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for seed, model in zip(self.seeds, self.models, strict=True):
            out.append(
                {
                    "seed": int(seed),
                    "train_loss": float(getattr(model, "train_loss", float("nan"))),
                    "train_grad_norm": float(getattr(model, "train_grad_norm", float("nan"))),
                }
            )
        return out


def fit_deepsets_seeded(
    stage: StageData,
    *,
    wd: float,
    eval_season: int,
    family_code: int,
    config_idx: int,
    event_name: str | None = None,
    main_weight: float = 1.0,
    event_weight: float = 0.0,
) -> SeedAveragedModel:
    models: list[Any] = []
    seeds: list[int] = []
    for seed_idx in range(len(SEED_SET)):
        seed = _seed_for(eval_season, family_code, config_idx, seed_idx)
        seeds.append(int(seed))
        models.append(
            fit_deepsets(
                stage,
                wd=float(wd),
                seed=int(seed),
                event_name=event_name,
                main_weight=float(main_weight),
                event_weight=float(event_weight),
            )
        )
    return SeedAveragedModel(models=tuple(models), seeds=tuple(seeds), family="deepsets")


def fit_lowrank_id_seeded(
    stage: StageData,
    *,
    n_players: int,
    wd: float,
    eval_season: int,
    family_code: int,
    config_idx: int,
) -> SeedAveragedModel:
    models: list[Any] = []
    seeds: list[int] = []
    for seed_idx in range(len(SEED_SET)):
        seed = _seed_for(eval_season, family_code, config_idx, seed_idx)
        seeds.append(int(seed))
        models.append(fit_lowrank_id(stage, n_players=int(n_players), wd=float(wd), seed=int(seed)))
    return SeedAveragedModel(models=tuple(models), seeds=tuple(seeds), family="lowrank_id")


def shuffle_collapsed(
    *,
    delta_shuffled: float | None,
    true_delta: float | None,
    ci_shuffled: Sequence[float | None] | None,
) -> bool:
    """Post-repair collapse criterion (PR #660 declaration, not retro-predeclared).

    Collapsed iff the shuffled pooled fresh delta retains at most
    ``1 - SHUFFLE_COLLAPSE_MIN_ERASED_FRACTION`` of the true (negative)
    delta AND its week-bootstrap CI includes 0 (when a CI is supplied).
    With no true gain (``true_delta >= 0``) there is nothing to collapse.
    """
    if delta_shuffled is None or true_delta is None or not math.isfinite(float(delta_shuffled)):
        return False
    if not float(true_delta) < 0:
        return False
    threshold = (1.0 - SHUFFLE_COLLAPSE_MIN_ERASED_FRACTION) * float(true_delta)
    if float(delta_shuffled) < threshold:
        return False
    if ci_shuffled is not None and len(ci_shuffled) == 2:
        lo, hi = ci_shuffled[0], ci_shuffled[1]
        if lo is not None and hi is not None:
            return float(lo) <= 0.0 <= float(hi)
    return True


def finite_coverage(pred: FloatArr) -> float:
    """Fraction of finite predictions over paired keys (NB6; never hardcoded)."""
    arr = np.asarray(pred, dtype=np.float64)
    return float(np.mean(np.isfinite(arr))) if arr.size else 0.0


def require_exact_order_invariance(diffs: Mapping[str, float]) -> None:
    """Fail closed unless every player-order permutation diff is exactly 0.0 (B3)."""
    for name, diff in diffs.items():
        if float(diff) != 0.0:
            raise ValueError(f"player-order invariance violated for {name}: max abs diff {diff}")


def compute_verdict(
    gate_result: Mapping[str, Mapping[str, Any]],
    direct_vs_fixed_ok: Mapping[str, bool],
) -> dict[str, Any]:
    """Verdict logic (repair B2): an interaction claim requires the PURE
    bilinear arm to pass the gate and beat the shrunk-linear control.
    The combined lowrank_trait arm alone cannot support that claim."""
    supported = [str(name) for name, blk in gate_result.items() if bool(blk.get("supported"))]
    pure_ok = "trait_pure_bilinear" in supported
    beats_linear = [c for c in supported if bool(direct_vs_fixed_ok.get(c, False))]
    interaction_claim = bool(pure_ok and direct_vs_fixed_ok.get("trait_pure_bilinear", False))
    if interaction_claim:
        label = "interaction_supported_beyond_additive_and_linear_dev"
    elif supported:
        label = "interaction_signal_vs_additive_but_not_beyond_linear_or_not_pure_bilinear"
    else:
        label = "no_supported_interaction_retain_additive_and_linear_controls"
    return {
        "label": label,
        "supported_candidates": supported,
        "supported_beyond_linear": beats_linear,
        "pure_bilinear_supported": bool(pure_ok),
        "interaction_claim_supported": interaction_claim,
        "direct_vs_fixed_ok": {str(k): bool(v) for k, v in direct_vs_fixed_ok.items()},
    }


# --- paired contrasts, gates ---------------------------------------------------------


def _cluster_boot(
    d: FloatArr, codes: IntArr, *, draws: int, seed: int
) -> tuple[list[float] | None, FloatArr | None]:
    uniq, inv = np.unique(codes, return_inverse=True)
    k = int(uniq.size)
    if k < 2 or draws <= 0 or len(d) == 0:
        return None, None
    inv64 = inv.astype(np.int64)
    d_tot = np.bincount(inv64, weights=d, minlength=k)
    n_tot = np.bincount(inv64, minlength=k).astype(np.float64)
    rng = np.random.default_rng(int(seed))
    probs = np.full(k, 1.0 / k)
    boot = np.empty(int(draws), dtype=np.float64)
    done = 0
    while done < int(draws):
        take = min(500, int(draws) - done)
        picks = rng.multinomial(k, probs, size=take).astype(np.float64)
        denom = picks @ n_tot
        boot[done : done + take] = (picks @ d_tot) / np.where(denom > 0, denom, 1.0)
        done += take
    lo, hi = np.percentile(boot, [2.5, 97.5])
    return [float(lo), float(hi)], boot


def paired_week_contrast(
    y: FloatArr,
    candidate: FloatArr,
    control: FloatArr,
    week_codes: IntArr,
    game_codes: IntArr,
    *,
    draws: int = BOOTSTRAP_DRAWS,
    seed: int = BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """Paired MSE delta (candidate-control): Monday-week primary, game sensitivity."""
    y = np.asarray(y, dtype=np.float64)
    candidate = np.asarray(candidate, dtype=np.float64)
    control = np.asarray(control, dtype=np.float64)
    n = int(len(y))
    if n == 0:
        return {"n": 0, "delta_mse": None, "week_ci95": None, "game_ci95_sensitivity": None}
    cand_m = arm_metrics(y, candidate)
    ctrl_m = arm_metrics(y, control)
    d = (candidate - y) ** 2 - (control - y) ** 2
    week_ci, week_boot = _cluster_boot(d, np.asarray(week_codes), draws=int(draws), seed=int(seed))
    game_ci, _ = _cluster_boot(d, np.asarray(game_codes), draws=int(draws), seed=int(seed))
    p_week: float | None = None
    if week_boot is not None and len(week_boot) > 0:
        b = int(len(week_boot))
        p_ge = (int(np.count_nonzero(week_boot >= 0)) + 1) / (b + 1)
        p_le = (int(np.count_nonzero(week_boot <= 0)) + 1) / (b + 1)
        p_week = float(min(1.0, 2.0 * min(p_ge, p_le)))
    level_free = None
    if cand_m.get("level_free_mse") is not None and ctrl_m.get("level_free_mse") is not None:
        level_free = float(cand_m["level_free_mse"] - ctrl_m["level_free_mse"])
    return {
        "n": n,
        "weeks": int(np.unique(week_codes).size),
        "games": int(np.unique(game_codes).size),
        "delta_mse": float(d.mean()),
        "week_ci95": week_ci,
        "game_ci95_sensitivity": game_ci,
        "p_week_two_sided": p_week,
        "delta_level_free_mse_point": level_free,
        "mse_candidate": cand_m.get("mse"),
        "mse_control": ctrl_m.get("mse"),
        "mean_error_candidate": cand_m.get("mean_error_pred_minus_actual"),
        "mean_error_control": ctrl_m.get("mean_error_pred_minus_actual"),
    }


def _subset_contrast(
    y: FloatArr,
    candidate: FloatArr,
    control: FloatArr,
    week: IntArr,
    game: IntArr,
    mask: BoolArr,
    *,
    draws: int,
) -> dict[str, Any]:
    if not np.asarray(mask, dtype=bool).any():
        return {"n": 0, "delta_mse": None, "note": "empty_slice"}
    m = np.asarray(mask, dtype=bool)
    return paired_week_contrast(y[m], candidate[m], control[m], week[m], game[m], draws=int(draws))


def interaction_gate(blocks: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    """Frozen gate (roadmap decision rule 2) over per-candidate summary blocks.

    Required per candidate: fresh-slice delta < 0 in both dev folds, pooled
    week-CI upper < 0, pooled Holm p < 0.05, paired coverage >= 0.95,
    >= 20 weeks per fold on the fresh slice, no supported safety slice
    harmed by more than 2% relative MSE, and shuffle placebos collapsed.
    """
    out: dict[str, Any] = {}
    for name, block in blocks.items():
        reasons: list[str] = []
        fresh_by_season = block.get("fresh_delta_by_season") or {}
        for season in DEV_EVAL_SEASONS:
            delta = fresh_by_season.get(str(season), fresh_by_season.get(season))
            if delta is None or not float(delta) < 0:
                reasons.append(f"fresh_delta_not_negative_{season}")
        ci = block.get("pooled_week_ci95") or [None, None]
        if ci[1] is None or not float(ci[1]) < 0:
            reasons.append("pooled_week_ci_upper_not_below_zero")
        holm_p = block.get("pooled_holm_p")
        if holm_p is None or float(holm_p) > 0.05:
            reasons.append("pooled_holm_above_0.05")
        if float(block.get("coverage_paired") or 0.0) < 0.95:
            reasons.append("paired_coverage_below_0.95")
        weeks_by = block.get("weeks_by_season") or {}
        for season in DEV_EVAL_SEASONS:
            w_raw = weeks_by.get(str(season))
            if w_raw is None:
                w_raw = weeks_by.get(season)
            w = 0 if w_raw is None else int(w_raw)
            if w < 20:
                reasons.append(f"fresh_weeks_below_20_{season}")
        if not block.get("safety_ok", False):
            reasons.append("supported_safety_slice_harm_over_2pct")
        if not block.get("shuffle_collapsed", False):
            reasons.append("shuffle_placebo_did_not_collapse")
        out[str(name)] = {"supported": len(reasons) == 0, "reasons": reasons}
    return out


def set_transformer_eligible(gate_result: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    """Set Transformer gate: tested only after a repeatable interaction signal.

    Eligibility requires at least one gate-supported candidate. Testing
    itself is out of scope for this run in all cases (separate cycle).
    """
    supported = [str(name) for name, block in gate_result.items() if bool(block.get("supported"))]
    return {
        "eligible_for_next_cycle": bool(supported),
        "supported_candidates": supported,
        "tested_in_this_run": False,
        "reason": (
            "no candidate passed the fresh-slice gate; Set Transformer not tested"
            if not supported
            else "gate passed; Set Transformer still requires a separate cycle and is not tested here"
        ),
    }


def gnn_eligible(*, n_dated_edges: int, edges_informative: bool) -> dict[str, Any]:
    """GNN gate: dated, informative edges are required before any graph model."""
    eligible = bool(int(n_dated_edges) > 0 and edges_informative)
    return {
        "eligible": eligible,
        "tested_in_this_run": False,
        "n_dated_edges": int(n_dated_edges),
        "edges_informative": bool(edges_informative),
        "reason": (
            "dated informative edges present"
            if eligible
            else "skipped: no dated informative edge list is built in #646; "
            "co-play/matchup aggregates are not dated edges and support no "
            "spatial-graph claim"
        ),
    }


def _mse(y: FloatArr, pred: FloatArr) -> float:
    return float(np.mean((np.asarray(y) - np.asarray(pred)) ** 2))


def _seed_for(eval_season: int, family_code: int, config_idx: int, seed_idx: int = 0) -> int:
    """Deterministic seed: base seed from SEED_SET plus fold/family offsets."""
    return int(
        SEED_SET[int(seed_idx)]
        + int(eval_season) * 1_000
        + int(family_code) * 100
        + int(config_idx) * 10
    )


def _event_scores(y_event: FloatArr, p_event: FloatArr) -> dict[str, Any]:
    yv = np.asarray(y_event, dtype=np.float64)
    pv = np.clip(np.asarray(p_event, dtype=np.float64), 1e-9, 1.0 - 1e-9)
    finite = np.isfinite(yv)
    if not finite.any():
        return {"n": 0, "brier": None, "logloss": None}
    yy, pp = yv[finite], pv[finite]
    return {
        "n": int(len(yy)),
        "brier": float(np.mean((pp - yy) ** 2)),
        "logloss": float(-np.mean(yy * np.log(pp) + (1.0 - yy) * np.log(1.0 - pp))),
    }


# --- evidence orchestration ---------------------------------------------------------


PUBLISHED_565: dict[str, Any] = {
    "source": "docs/research/m12-complementarity-issue-565.md (STEP-0 rerun in #646)",
    "additive_mse": {"2023": 14062.98, "2024": 14263.20, "2025": 14168.92},
    "gold_pooled_delta_mse": {
        "creation_x_usage_concentration": -2.337,
        "spacing_vs_rim_protection": -0.478,
        "usage_x_pressure": -1.063,
    },
    "audit_2025_26_single_game_share": 0.98035,
}
PUBLISHED_566: dict[str, Any] = {
    "source": "docs/research/m12-style-interactions-issue-566.md (STEP-0 rerun in #646)",
    "gold_pooled_delta_logloss": {
        "rim_share": -8.98e-06,
        "tov_rate": 3.74e-06,
        "orb_share_box": -9.53e-05,
    },
    "note": "orb_share_box delta reproduced within 1e-5 of the doc table (-0.000104); rim/tov within rounding.",
}
PUBLISHED_641: dict[str, Any] = {
    "source": "docs/research/m12-impact-ftaware-issue-641.md",
    "ftaware_dev_mse": {"2021": 14012.584, "2022": 13942.868},
    "v1_dev_mse": {"2021": 14012.605, "2022": 13942.883},
    "verdict": "ftaware_training_weights_not_supported_retain_v1_weights",
    "export_sha256": EXPORT_SHA256,
    "export_rows": EXPORT_EXPECTED_ROWS,
}


def _rows_for_mask(mask: BoolArr) -> IntArr:
    return np.flatnonzero(np.asarray(mask, dtype=bool)).astype(np.int64)


def _additive_on_rows(
    panel: LineupPanel, intercept: float, effects: FloatArr, rows: IntArr
) -> FloatArr:
    mask = np.zeros(len(panel), dtype=bool)
    mask[np.asarray(rows, dtype=np.int64)] = True
    pred, found = additive_predict(panel, float(intercept), effects, mask)
    if not np.array_equal(found, np.asarray(rows, dtype=np.int64)):
        raise ValueError("additive row alignment failed")
    return pred


def _fit_family(
    family: str,
    stage_train: StageData,
    *,
    config: float,
    eval_season: int,
    family_code: int,
    config_idx: int,
    n_players: int,
    event_name: str | None = None,
    main_weight: float = 1.0,
    event_weight: float = 0.0,
) -> Any:
    if family == "fixed_traits":
        return fit_fixed_traits(stage_train, lam=float(config))
    if family == "trait_linear_main":
        return fit_trait_linear_main(stage_train, lam=float(config))
    if family == "trait_pure_bilinear":
        return fit_trait_pure_bilinear(stage_train, lam=float(config))
    if family == "lowrank_trait":
        return fit_lowrank_trait(stage_train, lam=float(config))
    if family == "lowrank_id":
        return fit_lowrank_id_seeded(
            stage_train,
            n_players=int(n_players),
            wd=float(config),
            eval_season=int(eval_season),
            family_code=int(family_code),
            config_idx=int(config_idx),
        )
    if family == "deepsets":
        return fit_deepsets_seeded(
            stage_train,
            wd=float(config),
            eval_season=int(eval_season),
            family_code=int(family_code),
            config_idx=int(config_idx),
            event_name=event_name,
            main_weight=float(main_weight),
            event_weight=float(event_weight),
        )
    raise ValueError(f"unknown family {family!r}")


def _family_predict(model: Any, stage: StageData, family: str) -> FloatArr:
    _ = family
    return np.asarray(model.predict(stage), dtype=np.float64)


def _select_config(
    family: str,
    grid: Sequence[float],
    inner_train: StageData,
    inner_eval: StageData,
    *,
    eval_season: int,
    family_code: int,
    n_players: int,
    fresh_mask: BoolArr,
) -> tuple[float, dict[str, Any], dict[int, Any]]:
    """Inner-season selection on fresh-slice delta-MSE (larger reg breaks ties)."""
    table: dict[str, Any] = {}
    fitted: dict[int, Any] = {}
    best_cfg: float | None = None
    best_delta: float | None = None
    for cidx, cfg in enumerate(grid):
        model = _fit_family(
            family,
            inner_train,
            config=float(cfg),
            eval_season=int(eval_season),
            family_code=int(family_code),
            config_idx=int(cidx),
            n_players=int(n_players),
        )
        corr = _family_predict(model, inner_eval, family)
        pred = inner_eval.additive + corr
        delta_fresh = (
            _mse(inner_eval.y[fresh_mask], pred[fresh_mask])
            - _mse(inner_eval.y[fresh_mask], inner_eval.additive[fresh_mask])
            if fresh_mask.any()
            else float("nan")
        )
        delta_all = _mse(inner_eval.y, pred) - _mse(inner_eval.y, inner_eval.additive)
        key = str(cfg)
        entry: dict[str, Any] = {
            "config": float(cfg),
            "inner_fresh_delta_mse": float(delta_fresh) if math.isfinite(delta_fresh) else None,
            "inner_all_delta_mse": float(delta_all),
            "n_fresh": int(np.count_nonzero(fresh_mask)),
        }
        if isinstance(model, SeedAveragedModel):
            per_seed: list[float | None] = []
            for sub in model.models:
                sub_pred = inner_eval.additive + _family_predict(sub, inner_eval, family)
                if fresh_mask.any():
                    per_seed.append(
                        float(
                            _mse(inner_eval.y[fresh_mask], sub_pred[fresh_mask])
                            - _mse(inner_eval.y[fresh_mask], inner_eval.additive[fresh_mask])
                        )
                    )
                else:
                    per_seed.append(None)
            entry["per_seed_inner_fresh_delta_mse"] = per_seed
            entry["seeds"] = [int(s) for s in model.seeds]
            entry["per_seed_diagnostics"] = model.diagnostics()
        table[key] = entry
        fitted[cidx] = model
        metric = (
            float(delta_fresh)
            if math.isfinite(delta_fresh) and int(np.count_nonzero(fresh_mask)) >= 1000
            else float(delta_all)
        )
        better = (
            best_delta is None
            or metric < best_delta - 1e-12
            or (
                abs(metric - best_delta) <= 1e-12
                and best_cfg is not None
                and float(cfg) > float(best_cfg)
            )
        )
        if better:
            best_delta = metric
            best_cfg = float(cfg)
    assert best_cfg is not None
    return float(best_cfg), table, fitted


def skill_fit_last_by_refit(player_games: Sequence[PlayerGame], refit_origin: date) -> date:
    """Last eligible past-only skill-fit target date for a refit origin (B1).

    Eligibility mirrors ``fit_params_past_only``: fit-season (2019, 2020)
    target games with played AND effective-observed dates strictly before
    the refit origin. With no eligible targets the fixed initialization
    applies and the result is vacuously the day before the refit origin.
    """
    eligible = [
        r.game_date
        for r in player_games
        if int(r.season_start_year) in SKILL_FIT_SEASONS
        and r.game_date < refit_origin
        and r.effective_observed_date < refit_origin
    ]
    if eligible:
        return max(eligible)
    return refit_origin - timedelta(days=1)


def run_evidence(
    data_root: Path,
    split_root: Path,
    export_path: Path,
    *,
    bootstrap_draws: int = BOOTSTRAP_DRAWS,
) -> dict[str, Any]:
    """Full pinned replay for #646. Returns the evidence dict (caller writes it)."""
    from dataclasses import replace as dc_replace

    started = time.perf_counter()
    cost: dict[str, float] = {}
    fit_counts: dict[str, int] = {}

    def _tick(stage_name: str, t0: float) -> None:
        cost[stage_name] = cost.get(stage_name, 0.0) + float(time.perf_counter() - t0)

    t0 = time.perf_counter()
    panel = load_panel(data_root, split_root, PANEL_SEASONS)
    _tick("load_panel", t0)
    t0 = time.perf_counter()
    player_games, skills_info = load_player_games(data_root, SKILLS_SEASONS)
    ages, _age_info = load_ages(data_root)
    provider = PastOnlySkillProvider(player_games, ages=ages, config=SkillsConfig())
    _tick("load_skills_and_pastonly_provider", t0)
    t0 = time.perf_counter()
    # B1 repair: past-only provider exactly as #641 (season-opening-July-1
    # cadence: 2019 fixed init, 2020 2019-only fit, 2021/2022 2019+2020 fit).
    skill = build_skill_panel(panel, provider)
    _tick("build_skill_panel", t0)
    export = load_export(Path(export_path))
    from bil.evaluation.m12_turnover_benchmark import VERSION as TURNOVER_VERSION

    _ = skills_info
    pastonly_meta: dict[str, Any] = {}
    for refit_key in sorted(provider.fits):
        fit_obj = provider.fits[refit_key]
        pastonly_meta[refit_key.isoformat()] = {
            "refit_origin": fit_obj.refit_origin.isoformat(),
            "eligible_target_games": int(fit_obj.eligible_target_games),
            "fixed_init_channels": list(fit_obj.fixed_init_channels),
            "last_eligible_target_date": skill_fit_last_by_refit(
                player_games, fit_obj.refit_origin
            ).isoformat(),
        }
    skill_fit_last_global = skill_fit_last_by_refit(player_games, date(2022, 7, 1))

    folds_out: dict[str, Any] = {}
    pooled: dict[str, dict[str, list[Any]]] = {}

    def _pool_add(name: str, **arrays: Any) -> None:
        slot = pooled.setdefault(name, {k: [] for k in arrays})
        for k, v in arrays.items():
            slot.setdefault(k, []).append(v)

    safety_slices_out: dict[str, Any] = {}
    placebos_out: dict[str, Any] = {}
    inner_tables: dict[str, Any] = {}
    step0_export: dict[str, Any] = {}

    for eval_season in DEV_EVAL_SEASONS:
        spec = FoldSpec646(int(eval_season))
        t_fold = time.perf_counter()
        season_mask_all = panel.season == eval_season
        cutoff_ord = int(panel.known_ord[season_mask_all].min())
        cutoff = date.fromordinal(cutoff_ord)
        inner_season = int(spec.inner_season)
        inner_cutoff_ord = int(panel.known_ord[panel.season == inner_season].min())
        inner_cutoff = date.fromordinal(inner_cutoff_ord)
        train_all_mask = (panel.known_ord < cutoff_ord) & (
            panel.known_ord >= cutoff_ord - TEMPORAL_DAYS
        )
        train_reg_mask = train_all_mask & panel.is_regular
        eval_mask = season_mask_all & panel.is_regular
        inner_train_all = (panel.known_ord < inner_cutoff_ord) & (
            panel.known_ord >= inner_cutoff_ord - TEMPORAL_DAYS
        )
        inner_train_reg = inner_train_all & panel.is_regular
        inner_eval_mask = (panel.season == inner_season) & panel.is_regular
        train_max_known = date.fromordinal(int(np.max(panel.known_ord[train_all_mask])))
        validate_fold_clocks(
            eval_season=int(eval_season),
            cutoff=cutoff,
            train_max_known=train_max_known,
            inner_cutoff=inner_cutoff,
            skill_fit_last_inner=skill_fit_last_by_refit(
                player_games, date(int(inner_season), 7, 1)
            ),
            skill_fit_last_outer=skill_fit_last_by_refit(
                player_games, date(int(eval_season), 7, 1)
            ),
        )
        # --- inner stage (selection only) ---
        t0 = time.perf_counter()
        in_intercept, in_effects = fit_additive(panel, inner_train_all)
        fit_counts["additive_inner"] = fit_counts.get("additive_inner", 0) + 1
        inner_train_rows = _rows_for_mask(inner_train_reg)
        inner_eval_rows = _rows_for_mask(inner_eval_mask)
        inner_stage_train = build_stage(
            panel,
            skill,
            stage_rows=inner_train_rows,
            stat_rows=inner_train_rows,
            additive=_additive_on_rows(panel, in_intercept, in_effects, inner_train_rows),
        )
        inner_stage_eval = build_stage(
            panel,
            skill,
            stage_rows=inner_eval_rows,
            stat_rows=inner_train_rows,
            additive=_additive_on_rows(panel, in_intercept, in_effects, inner_eval_rows),
        )
        inner_fresh = fresh_masks(
            panel, skill, train_mask=inner_train_all, eval_mask=inner_eval_mask
        )["fresh_offense_lineup"]
        selected: dict[str, float] = {}
        inner_tables[spec.label] = {}
        grids: list[tuple[str, Sequence[float], int]] = [
            ("fixed_traits", FIXED_LAMBDAS, 0),
            ("lowrank_trait", LOWRANK_TRAIT_LAMBDAS, 1),
            ("lowrank_id", WD_GRID, 2),
            ("deepsets_idfree", WD_GRID, 3),
            ("trait_linear_main", LOWRANK_TRAIT_LAMBDAS, 9),
            ("trait_pure_bilinear", LOWRANK_TRAIT_LAMBDAS, 10),
        ]
        for fam_name, grid, fcode in grids:
            fam_key = "deepsets" if fam_name == "deepsets_idfree" else fam_name
            cfg, table, _fitted = _select_config(
                fam_key,
                grid,
                inner_stage_train,
                inner_stage_eval,
                eval_season=int(eval_season),
                family_code=int(fcode),
                n_players=len(panel.player_ids),
                fresh_mask=inner_fresh,
            )
            selected[fam_name] = float(cfg)
            inner_tables[spec.label][fam_name] = {"grid": table, "selected": float(cfg)}
            seed_mult = len(SEED_SET) if fam_name in ("lowrank_id", "deepsets_idfree") else 1
            fit_counts[fam_name + "_inner"] = (
                fit_counts.get(fam_name + "_inner", 0) + len(grid) * seed_mult
            )
        _tick(f"fold{eval_season}_inner_selection", t0)
        # --- outer baselines ---
        t0 = time.perf_counter()
        intercept, effects = fit_additive(panel, train_all_mask)
        fit_counts["additive_outer"] = fit_counts.get("additive_outer", 0) + 1
        team_coef = fit_team_only(panel, train_reg_mask)
        fit_counts["team_only"] = fit_counts.get("team_only", 0) + 1
        eval_rows = _rows_for_mask(eval_mask)
        additive_eval = _additive_on_rows(panel, intercept, effects, eval_rows)
        team_eval, team_rows = team_predict(panel, team_coef, eval_mask)
        if not np.array_equal(team_rows, eval_rows):
            raise ValueError("team-only row alignment failed")
        export_eval, export_info = export_predict(panel, export, eval_rows)
        _tick(f"fold{eval_season}_baselines", t0)
        export_mse = _mse(panel.y_pp100[eval_rows], export_eval)
        published_mse = float(PUBLISHED_641["ftaware_dev_mse"][str(eval_season)])
        step0_export[str(eval_season)] = {
            "n": int(len(eval_rows)),
            "reconstructed_mse": float(export_mse),
            "published_ftaware_mse_641": published_mse,
            "abs_diff": float(abs(export_mse - published_mse)),
            "tolerance_mse": 0.25,
            "pass": bool(abs(export_mse - published_mse) <= 0.25),
            "missing_player_slots": int(export_info["n_missing_player_slots"]),
        }
        if abs(export_mse - published_mse) > 0.25:
            raise ValueError(
                f"#641 export reconstruction drifted for {eval_season}: {export_mse} vs {published_mse}"
            )
        # --- outer stages and candidate fits ---
        t0 = time.perf_counter()
        train_rows = _rows_for_mask(train_reg_mask)
        stage_train = build_stage(
            panel,
            skill,
            stage_rows=train_rows,
            stat_rows=train_rows,
            additive=_additive_on_rows(panel, intercept, effects, train_rows),
        )
        stage_eval = build_stage(
            panel, skill, stage_rows=eval_rows, stat_rows=train_rows, additive=additive_eval
        )
        _tick(f"fold{eval_season}_stage_build", t0)
        fresh = fresh_masks(panel, skill, train_mask=train_all_mask, eval_mask=eval_mask)
        fresh_mask = fresh["fresh_offense_lineup"]
        models: dict[str, Any] = {}
        t0 = time.perf_counter()
        models["fixed_traits"] = fit_fixed_traits(stage_train, lam=float(selected["fixed_traits"]))
        models["trait_linear_main"] = fit_trait_linear_main(
            stage_train, lam=float(selected["trait_linear_main"])
        )
        models["trait_pure_bilinear"] = fit_trait_pure_bilinear(
            stage_train, lam=float(selected["trait_pure_bilinear"])
        )
        models["lowrank_trait"] = fit_lowrank_trait(
            stage_train, lam=float(selected["lowrank_trait"])
        )
        models["lowrank_id"] = fit_lowrank_id_seeded(
            stage_train,
            n_players=len(panel.player_ids),
            wd=float(selected["lowrank_id"]),
            eval_season=int(eval_season),
            family_code=2,
            config_idx=int(WD_GRID.index(selected["lowrank_id"])),
        )
        models["deepsets_idfree"] = fit_deepsets_seeded(
            stage_train,
            wd=float(selected["deepsets_idfree"]),
            eval_season=int(eval_season),
            family_code=3,
            config_idx=int(WD_GRID.index(selected["deepsets_idfree"])),
        )
        fit_counts["candidates_outer"] = (
            fit_counts.get("candidates_outer", 0) + 4 + 2 * len(SEED_SET)
        )
        _tick(f"fold{eval_season}_candidate_fits", t0)
        # multitask + event-only (reuse single-task selected wd; no extra search)
        event_preds: dict[str, dict[str, FloatArr]] = {}
        event_models: dict[str, Any] = {}
        t0 = time.perf_counter()
        ds_wd = float(selected["deepsets_idfree"])
        ds_cidx = int(WD_GRID.index(ds_wd))
        for ev_name, tag in (
            (EVENT_FG3, "fg3_attempt_present"),
            (EVENT_SCORELESS, "scoreless_possession"),
        ):
            mt = fit_deepsets_seeded(
                stage_train,
                wd=ds_wd,
                eval_season=int(eval_season),
                family_code=4 if tag.startswith("fg3") else 5,
                config_idx=ds_cidx,
                event_name=ev_name,
                main_weight=1.0,
                event_weight=1.0,
            )
            event_models[f"deepsets_multitask_{tag}"] = mt
            eo = fit_deepsets_seeded(
                stage_train,
                wd=ds_wd,
                eval_season=int(eval_season),
                family_code=6 if tag.startswith("fg3") else 7,
                config_idx=ds_cidx,
                event_name=ev_name,
                main_weight=0.0,
                event_weight=1.0,
            )
            event_models[f"eventonly_{tag}"] = eo
            fit_counts["multitask_outer"] = fit_counts.get("multitask_outer", 0) + len(SEED_SET)
            fit_counts["eventonly_outer"] = fit_counts.get("eventonly_outer", 0) + len(SEED_SET)
            event_preds[tag] = {
                "target": stage_eval.ev_fg3 if ev_name == EVENT_FG3 else stage_eval.ev_scoreless,
                "multitask": mt.predict_event(stage_eval),
                "eventonly": eo.predict_event(stage_eval),
            }
        _tick(f"fold{eval_season}_multitask_fits", t0)
        models.update(event_models)
        corrections: dict[str, FloatArr] = {}
        for cname in CANDIDATE_NAMES:
            model = models[cname]
            corrections[cname] = _clip_correction(
                np.asarray(model.predict(stage_eval), dtype=np.float64)
            )
        preds: dict[str, FloatArr] = {
            "additive": additive_eval,
            "team_only": team_eval,
            "informed_export": export_eval,
        }
        for cname in CANDIDATE_NAMES:
            preds[cname] = additive_eval + corrections[cname]
        y_eval = panel.y_pp100[eval_rows]
        week_eval = panel.week_ord[eval_rows]
        game_eval = panel.game_code[eval_rows]
        # per-seed diagnostics for stochastic arms (repair B3)
        seed_diag: dict[str, Any] = {}
        for mname, model in models.items():
            if isinstance(model, SeedAveragedModel):
                per_seed_sd: list[float] = []
                per_seed_preds: list[FloatArr] = []
                for sub in model.models:
                    if isinstance(sub, DeepSetsModel):
                        sub_corr = np.asarray(sub.predict(stage_eval), dtype=np.float64)
                    else:
                        sub_corr = np.asarray(sub.predict(stage_eval), dtype=np.float64)
                    per_seed_preds.append(sub_corr)
                    per_seed_sd.append(float(np.std(sub_corr)))
                across_sd = (
                    float(np.mean(np.std(np.stack(per_seed_preds, axis=0), axis=0)))
                    if per_seed_preds
                    else 0.0
                )
                seed_diag[mname] = {
                    "seeds": [int(s) for s in model.seeds],
                    "per_seed_diagnostics": model.diagnostics(),
                    "per_seed_correction_sd_eval": per_seed_sd,
                    "mean_across_seed_correction_sd": across_sd,
                }
        # trait decomposition audit (repair B2): main effects outside interaction
        trait_decomp_err: dict[str, float] = {}
        trait_component_sd: dict[str, Any] = {}
        for tarm in ("trait_linear_main", "trait_pure_bilinear", "lowrank_trait"):
            _tot, main_f, cross_f = split_trait_correction(models[tarm], stage_eval)
            d_blk = decomposition(
                panel,
                intercept=float(intercept),
                effects=effects,
                correction=corrections[tarm],
                mask=eval_mask,
                trait_main_effects=main_f,
            )
            trait_decomp_err[tarm] = float(
                np.max(np.abs(d_blk["reconstructed"] - preds[tarm])) if len(eval_rows) else 0.0
            )
            trait_component_sd[tarm] = {
                "main_sd": float(np.std(main_f)),
                "cross_sd": float(np.std(cross_f)),
            }
        # decomposition audit (exact reconstruction on eval rows)
        decomp = decomposition(
            panel,
            intercept=float(intercept),
            effects=effects,
            correction=corrections["deepsets_idfree"],
            mask=eval_mask,
        )
        decomp_err = (
            float(np.max(np.abs(decomp["reconstructed"] - preds["deepsets_idfree"])))
            if len(eval_rows)
            else 0.0
        )
        # order audit: reverse player order within every segment (panel + skill u order)
        t0 = time.perf_counter()
        panel_perm = dc_replace(
            panel,
            seg_offense=panel.seg_offense[:, ::-1].copy(),
            seg_defense=panel.seg_defense[:, ::-1].copy(),
        )
        skill_perm = dc_replace(
            skill,
            seg_off_u=skill.seg_off_u[:, ::-1].copy(),
            seg_def_u=skill.seg_def_u[:, ::-1].copy(),
        )
        stage_perm = build_stage(
            panel_perm,
            skill_perm,
            stage_rows=eval_rows,
            stat_rows=train_rows,
            additive=additive_eval,
        )
        # Pooling-based arms only (repair B3): fixed_traits is excluded
        # with a stated reason -- its trait aggregates are symmetric
        # functions unit-tested at the source, and its stage trait arrays
        # are precomputed order-invariant aggregates, so a stage-level
        # audit would be vacuous. Any nonzero pooling diff fails closed.
        order_arms: tuple[str, ...] = tuple(c for c in CANDIDATE_NAMES if c != "fixed_traits")
        order_diffs: dict[str, float] = {}
        for cname in order_arms:
            p_perm = _clip_correction(
                np.asarray(models[cname].predict(stage_perm), dtype=np.float64)
            )
            order_diffs[cname] = (
                float(np.max(np.abs(p_perm - corrections[cname]))) if len(eval_rows) else 0.0
            )
        require_exact_order_invariance(order_diffs)
        _tick(f"fold{eval_season}_order_audit", t0)
        # side-swap audit (implementation equivariance; no antisymmetry claim)
        stage_swap = dc_replace(
            stage_eval,
            p_off_u=stage_eval.p_def_u,
            p_def_u=stage_eval.p_off_u,
            p_off_p=stage_eval.p_def_p,
            p_def_p=stage_eval.p_off_p,
            off_core=stage_eval.def_core,
            def_core=stage_eval.off_core,
        )
        swap_diffs: dict[str, float] = {}
        for cname in order_arms:
            p_swap = _clip_correction(
                np.asarray(models[cname].predict(stage_swap), dtype=np.float64)
            )
            swap_diffs[cname] = (
                float(np.mean(np.abs(p_swap - corrections[cname]))) if len(eval_rows) else 0.0
            )
        # --- placebos (diagnostics; excluded from Holm) ---
        t0 = time.perf_counter()
        rng = np.random.default_rng(535 + int(eval_season))
        perm_rows = rng.permutation(len(eval_rows))
        stage_edge = dc_replace(
            stage_eval,
            p_def_u=stage_eval.p_def_u[perm_rows],
            p_def_p=stage_eval.p_def_p[perm_rows],
            def_core=stage_eval.def_core[perm_rows],
            protection_def=stage_eval.protection_def[perm_rows],
            pressure_def=stage_eval.pressure_def[perm_rows],
        )
        # actor shuffle: permute standardized player features within date groups
        z_perm = stage_eval.z_u.copy()
        for day_val in np.unique(stage_eval.u_ord).tolist():
            idxs = np.flatnonzero(stage_eval.u_ord == day_val)
            if len(idxs) > 1:
                z_perm[idxs] = z_perm[rng.permutation(idxs)]
        core_idx = list(CORE_IDX)
        stage_actor = dc_replace(
            stage_eval,
            z_u=z_perm,
            off_core=np.asarray(stage_eval.p_off_u @ z_perm[:, core_idx], dtype=np.float64),
            def_core=np.asarray(stage_eval.p_def_u @ z_perm[:, core_idx], dtype=np.float64),
        )
        player_perm = rng.permutation(len(panel.player_ids))
        from dataclasses import replace as _rep

        _id_model = models["lowrank_id"]
        if isinstance(_id_model, SeedAveragedModel):
            id_actor_model: Any = SeedAveragedModel(
                models=tuple(
                    _rep(m, u_emb=m.u_emb[player_perm], v_emb=m.v_emb[player_perm])
                    for m in _id_model.models
                ),
                seeds=_id_model.seeds,
                family=_id_model.family,
            )
        else:  # pragma: no cover - seeded wrapper is the production path
            id_actor_model = _rep(
                _id_model,
                u_emb=_id_model.u_emb[player_perm],
                v_emb=_id_model.v_emb[player_perm],
            )
        placebo_preds: dict[str, dict[str, FloatArr]] = {"edge": {}, "actor": {}}
        for cname in CANDIDATE_NAMES:
            placebo_preds["edge"][cname] = additive_eval + _clip_correction(
                np.asarray(models[cname].predict(stage_edge), dtype=np.float64)
            )
        for cname in CANDIDATE_NAMES:
            if cname == "fixed_traits":
                continue  # actor shuffle n/a (see module docstring placebo section)
            if cname == "lowrank_id":
                placebo_preds["actor"][cname] = additive_eval + _clip_correction(
                    np.asarray(id_actor_model.predict(stage_eval), dtype=np.float64)
                )
            elif cname.startswith("deepsets"):
                placebo_preds["actor"][cname] = additive_eval + _clip_correction(
                    np.asarray(
                        models[cname].predict(stage_actor, z_override=z_perm), dtype=np.float64
                    )
                )
            else:
                placebo_preds["actor"][cname] = additive_eval + _clip_correction(
                    np.asarray(models[cname].predict(stage_actor), dtype=np.float64)
                )
        # label-shuffle retrain (Deep Sets representative, 3 seeds).
        # Residuals are DE-MEANED after permutation (repair B3) so the bias
        # term cannot exploit the permuted residuals' nonzero mean.
        resid_perm = rng.permutation(stage_train.residual)
        resid_perm = resid_perm - float(np.mean(resid_perm))
        stage_label = dc_replace(stage_train, residual=resid_perm)
        ds_label_model = fit_deepsets_seeded(
            stage_label,
            wd=ds_wd,
            eval_season=int(eval_season),
            family_code=8,
            config_idx=ds_cidx,
        )
        fit_counts["label_shuffle_retrain"] = fit_counts.get("label_shuffle_retrain", 0) + len(
            SEED_SET
        )
        placebo_preds["label_shuffle"] = {
            "deepsets_idfree": additive_eval
            + _clip_correction(np.asarray(ds_label_model.predict(stage_eval), dtype=np.float64))
        }
        _tick(f"fold{eval_season}_placebos", t0)
        # slices
        known_eval = panel.known_ord[eval_rows]
        slice_masks: dict[str, BoolArr] = {
            "all_regular": np.ones(len(eval_rows), dtype=bool),
            "fresh_offense_lineup": fresh_mask,
            "fresh_pair_diagnostic": fresh["fresh_pair_diagnostic"],
            "repeat_offense_lineup": fresh["repeat_offense_lineup"],
            "low_history": skill.dominant_min_appearances[eval_rows] < 10,
            "cold_role": skill.dominant_any_fallback[eval_rows],
            DEBUT_TEAM_CHANGE_SLICE: skill.dominant_any_debut_team_change[eval_rows],
            "season_opening_first_28d": known_eval < cutoff_ord + 28,
            "mixed_segment": skill.mixed_segment[eval_rows],
        }
        fold_block: dict[str, Any] = {
            "eval_season": int(eval_season),
            "cutoff": cutoff.isoformat(),
            "inner_season": int(inner_season),
            "inner_cutoff": inner_cutoff.isoformat(),
            "n_eval_regular": int(len(eval_rows)),
            "n_train_all": int(np.count_nonzero(train_all_mask)),
            "n_train_regular": int(len(train_rows)),
            "selected_config": {k: float(v) for k, v in selected.items()},
            "additive_intercept": float(intercept),
            "export_reconstruction": step0_export[str(eval_season)],
            "decomposition_max_abs_error": float(decomp_err),
            "trait_decomposition_max_abs_error": trait_decomp_err,
            "trait_component_sd": trait_component_sd,
            "seed_diagnostics": seed_diag,
            "order_invariance_max_abs_diff": order_diffs,
            "order_invariance_excluded": {
                "fixed_traits": (
                    "stage-level audit vacuous: fixed trait aggregates are symmetric "
                    "functions of the five skill vectors (unit-tested permutation "
                    "invariance at the source); stage trait arrays are precomputed "
                    "order-invariant aggregates"
                )
            },
            "side_swap_mean_abs_diff_diagnostic": swap_diffs,
            "arm_mse": {name: _mse(y_eval, pred) for name, pred in preds.items()},
            "arm_mse_fresh": {
                name: (_mse(y_eval[fresh_mask], pred[fresh_mask]) if fresh_mask.any() else None)
                for name, pred in preds.items()
            },
            "correction_sd": {name: float(np.std(c)) for name, c in corrections.items()},
            "correction_clip_rate": {
                name: float(np.mean(np.abs(c) >= MAX_CORRECTION)) for name, c in corrections.items()
            },
            "slices_n": {k: int(np.count_nonzero(v)) for k, v in slice_masks.items()},
            "event_heads": {
                tag: {
                    "multitask": _event_scores(d["target"], d["multitask"]),
                    "event_only_single_task": _event_scores(d["target"], d["eventonly"]),
                }
                for tag, d in event_preds.items()
            },
        }
        folds_out[spec.label] = fold_block
        safety_slices_out[spec.label] = {}
        for sname in SAFETY_SLICE_NAMES:
            smask = slice_masks[sname]
            safety_slices_out[spec.label][sname] = {
                "n": int(np.count_nonzero(smask)),
                "weeks": int(np.unique(week_eval[smask]).size) if smask.any() else 0,
                "by_candidate": {},
            }
            for cname in CANDIDATE_NAMES:
                if smask.any():
                    safety_slices_out[spec.label][sname]["by_candidate"][cname] = _subset_contrast(
                        y_eval,
                        preds[cname],
                        additive_eval,
                        week_eval,
                        game_eval,
                        smask,
                        draws=int(bootstrap_draws),
                    )
        placebos_out[spec.label] = {}
        for kind in ("edge", "actor", "label_shuffle"):
            placebos_out[spec.label][kind] = {}
            for cname, ppred in placebo_preds.get(kind, {}).items():
                placebos_out[spec.label][kind][cname] = {
                    "fresh_delta_mse_vs_additive": (
                        _mse(y_eval[fresh_mask], ppred[fresh_mask])
                        - _mse(y_eval[fresh_mask], additive_eval[fresh_mask])
                        if fresh_mask.any()
                        else None
                    ),
                    "all_delta_mse_vs_additive": _mse(y_eval, ppred) - _mse(y_eval, additive_eval),
                }
        # pooled accumulation
        for name, pred in preds.items():
            _pool_add(
                f"pred:{name}",
                y=y_eval,
                pred=pred,
                week=week_eval,
                game=game_eval,
                fresh=fresh_mask,
                fresh_pair=fresh["fresh_pair_diagnostic"],
            )
        for cname in CANDIDATE_NAMES:
            _pool_add(f"placebo_edge:{cname}", pred=placebo_preds["edge"][cname])
            if cname in placebo_preds["actor"]:
                _pool_add(f"placebo_actor:{cname}", pred=placebo_preds["actor"][cname])
        _pool_add(
            "placebo_label:deepsets_idfree", pred=placebo_preds["label_shuffle"]["deepsets_idfree"]
        )
        for sname, smask in slice_masks.items():
            if sname in SAFETY_SLICE_NAMES:
                for cname in CANDIDATE_NAMES:
                    _pool_add(
                        f"safety:{sname}:{cname}",
                        y=y_eval,
                        pred=preds[cname],
                        additive=additive_eval,
                        week=week_eval,
                        game=game_eval,
                        mask=smask,
                    )
        cost[f"fold{eval_season}_total"] = float(time.perf_counter() - t_fold)

    # --- pooled contrasts, Holm, gate ---
    def _cat(name: str, key: str) -> Any:
        parts = pooled.get(name, {}).get(key, [])
        if not parts:
            return None
        return np.concatenate([np.asarray(part) for part in parts])

    y_pool = _cat("pred:additive", "y")
    week_pool = _cat("pred:additive", "week").astype(np.int64)
    game_pool = _cat("pred:additive", "game").astype(np.int64)
    fresh_pool = _cat("pred:additive", "fresh").astype(bool)
    fresh_pair_pool = _cat("pred:additive", "fresh_pair").astype(bool)
    repeat_pool = ~fresh_pool
    additive_pool = _cat("pred:additive", "pred")
    fixed_pool = _cat("pred:fixed_traits", "pred")
    export_pool = _cat("pred:informed_export", "pred")
    candidates_out: dict[str, Any] = {}
    holm_inputs: dict[str, dict[str, float | None]] = {"2021": {}, "2022": {}, "pooled": {}}
    per_fold_candidate: dict[str, dict[str, Any]] = {}
    for cname in CANDIDATE_NAMES:
        cand_pool = _cat(f"pred:{cname}", "pred")
        pooled_fresh = _subset_contrast(
            y_pool,
            cand_pool,
            additive_pool,
            week_pool,
            game_pool,
            fresh_pool,
            draws=int(bootstrap_draws),
        )
        pooled_all = _subset_contrast(
            y_pool,
            cand_pool,
            additive_pool,
            week_pool,
            game_pool,
            np.ones(len(y_pool), dtype=bool),
            draws=int(bootstrap_draws),
        )
        vs_fixed = _subset_contrast(
            y_pool,
            cand_pool,
            fixed_pool,
            week_pool,
            game_pool,
            fresh_pool,
            draws=int(bootstrap_draws),
        )
        vs_export = _subset_contrast(
            y_pool,
            cand_pool,
            export_pool,
            week_pool,
            game_pool,
            fresh_pool,
            draws=int(bootstrap_draws),
        )
        transfer = _subset_contrast(
            y_pool,
            export_pool + (cand_pool - additive_pool),
            export_pool,
            week_pool,
            game_pool,
            fresh_pool,
            draws=int(bootstrap_draws),
        )
        pooled_repeat = _subset_contrast(
            y_pool,
            cand_pool,
            additive_pool,
            week_pool,
            game_pool,
            repeat_pool,
            draws=int(bootstrap_draws),
        )
        pooled_fresh_pair = _subset_contrast(
            y_pool,
            cand_pool,
            additive_pool,
            week_pool,
            game_pool,
            fresh_pair_pool,
            draws=int(bootstrap_draws),
        )
        per_fold_candidate[cname] = {
            "pooled_fresh_vs_additive": pooled_fresh,
            "pooled_all_vs_additive": pooled_all,
            "pooled_fresh_vs_fixed_traits": vs_fixed,
            "pooled_fresh_vs_informed": vs_export,
            "pooled_fresh_transfer_export_plus_correction": transfer,
            "pooled_repeat_vs_additive_diagnostic": pooled_repeat,
            "pooled_fresh_pair_vs_additive_diagnostic": pooled_fresh_pair,
            "by_fold_fresh_vs_additive": {},
            "by_fold_fresh_vs_fixed_traits": {},
        }
        holm_inputs["pooled"][cname] = pooled_fresh.get("p_week_two_sided")
    # per-fold candidate contrasts reconstructed from fold mse blocks via stored preds is
    # expensive to recompute; use pooled accumulation order (2021 rows precede 2022 rows).
    n_by_fold = [folds_out["dev_2021"]["n_eval_regular"], folds_out["dev_2022"]["n_eval_regular"]]
    starts_pool = [0, int(n_by_fold[0])]
    for fi, eval_season in enumerate(DEV_EVAL_SEASONS):
        sl = slice(starts_pool[fi], starts_pool[fi] + int(n_by_fold[fi]))
        y_f, w_f, g_f = y_pool[sl], week_pool[sl], game_pool[sl]
        fresh_f = fresh_pool[sl]
        add_f = additive_pool[sl]
        for cname in CANDIDATE_NAMES:
            cand_f = _cat(f"pred:{cname}", "pred")[sl]
            blk = _subset_contrast(
                y_f, cand_f, add_f, w_f, g_f, fresh_f, draws=int(bootstrap_draws)
            )
            per_fold_candidate[cname]["by_fold_fresh_vs_additive"][str(eval_season)] = blk
            holm_inputs[str(eval_season)][cname] = blk.get("p_week_two_sided")
            per_fold_candidate[cname]["by_fold_fresh_vs_fixed_traits"][str(eval_season)] = (
                _subset_contrast(
                    y_f, cand_f, fixed_pool[sl], w_f, g_f, fresh_f, draws=int(bootstrap_draws)
                )
            )
    holm_out = {scope: holm_family(pvals) for scope, pvals in holm_inputs.items()}
    # safety pooled + shuffle pooled + gate blocks
    gate_blocks: dict[str, Any] = {}
    for cname in CANDIDATE_NAMES:
        safety_ok = True
        safety_detail: dict[str, Any] = {}
        for sname in (
            "low_history",
            "cold_role",
            DEBUT_TEAM_CHANGE_SLICE,
            "season_opening_first_28d",
            "mixed_segment",
        ):
            slot = pooled.get(f"safety:{sname}:{cname}", {})
            if not slot:
                continue
            y_s = np.concatenate(slot["y"])
            p_s = np.concatenate(slot["pred"])
            a_s = np.concatenate(slot["additive"])
            w_s = np.concatenate(slot["week"])
            g_s = np.concatenate(slot["game"])
            m_s = np.concatenate(slot["mask"]).astype(bool)
            blk_s = _subset_contrast(y_s, p_s, a_s, w_s, g_s, m_s, draws=int(bootstrap_draws))
            supported_slice = (
                int(np.count_nonzero(m_s)) >= 200 and int(np.unique(w_s[m_s]).size) >= 20
                if m_s.any()
                else False
            )
            rel_harm = None
            if blk_s.get("mse_control") and blk_s.get("delta_mse") is not None:
                rel_harm = (
                    float(blk_s["delta_mse"] / blk_s["mse_control"])
                    if blk_s["mse_control"]
                    else None
                )
            safety_detail[sname] = {
                "contrast": blk_s,
                "supported": bool(supported_slice),
                "rel_harm": rel_harm,
            }
            if supported_slice and rel_harm is not None and rel_harm > 0.02:
                safety_ok = False
        # Shuffle collapse under the post-repair declared criterion
        # (shuffle_collapsed): pooled fresh week CI includes 0 AND at
        # least half the true gain erased. Every applicable placebo must
        # collapse. Label-shuffle residuals were de-meaned pre-fit (B3).
        shuffle_ok = True
        shuffle_detail: dict[str, Any] = {}
        true_delta = float(per_fold_candidate[cname]["pooled_fresh_vs_additive"]["delta_mse"])
        for kind, prefix in (("edge", "placebo_edge"), ("actor", "placebo_actor")):
            slot = pooled.get(f"{prefix}:{cname}", {})
            if not slot:
                shuffle_detail[kind] = {
                    "applicable": False,
                    "reason": "fixed_traits actor shuffle n/a (see module docstring)"
                    if kind == "actor"
                    else "not applicable",
                }
                continue
            p_sh = np.concatenate(slot["pred"])
            blk_sh = _subset_contrast(
                y_pool,
                p_sh,
                additive_pool,
                week_pool,
                game_pool,
                fresh_pool,
                draws=int(bootstrap_draws),
            )
            collapsed_k = shuffle_collapsed(
                delta_shuffled=blk_sh.get("delta_mse"),
                true_delta=true_delta,
                ci_shuffled=blk_sh.get("week_ci95"),
            )
            shuffle_detail[kind] = {
                "applicable": True,
                "pooled_fresh_delta_mse": blk_sh.get("delta_mse"),
                "pooled_fresh_week_ci95": blk_sh.get("week_ci95"),
                "collapsed": bool(collapsed_k),
            }
            if not collapsed_k:
                shuffle_ok = False
        if cname == "deepsets_idfree":
            slot = pooled.get("placebo_label:deepsets_idfree", {})
            if slot:
                p_sh = np.concatenate(slot["pred"])
                blk_sh = _subset_contrast(
                    y_pool,
                    p_sh,
                    additive_pool,
                    week_pool,
                    game_pool,
                    fresh_pool,
                    draws=int(bootstrap_draws),
                )
                collapsed_k = shuffle_collapsed(
                    delta_shuffled=blk_sh.get("delta_mse"),
                    true_delta=true_delta,
                    ci_shuffled=blk_sh.get("week_ci95"),
                )
                shuffle_detail["label_shuffle_retrain"] = {
                    "applicable": True,
                    "pooled_fresh_delta_mse": blk_sh.get("delta_mse"),
                    "pooled_fresh_week_ci95": blk_sh.get("week_ci95"),
                    "collapsed": bool(collapsed_k),
                    "residuals_demeaned": True,
                }
                if not collapsed_k:
                    shuffle_ok = False
        pooled_fresh = per_fold_candidate[cname]["pooled_fresh_vs_additive"]
        gate_blocks[cname] = {
            "fresh_delta_by_season": {
                str(s): per_fold_candidate[cname]["by_fold_fresh_vs_additive"][str(s)].get(
                    "delta_mse"
                )
                for s in DEV_EVAL_SEASONS
            },
            "pooled_week_ci95": pooled_fresh.get("week_ci95"),
            "pooled_holm_p": (holm_out["pooled"].get(cname) or {}).get("p_holm"),
            "coverage_paired": finite_coverage(_cat(f"pred:{cname}", "pred")),
            "weeks_by_season": {
                str(s): per_fold_candidate[cname]["by_fold_fresh_vs_additive"][str(s)].get("weeks")
                for s in DEV_EVAL_SEASONS
            },
            "safety_ok": bool(safety_ok),
            "shuffle_collapsed": bool(shuffle_ok),
            "safety_detail": safety_detail,
            "shuffle_detail": shuffle_detail,
        }
        candidates_out[cname] = per_fold_candidate[cname]
        candidates_out[cname]["gate_block"] = gate_blocks[cname]
        candidates_out[cname]["holm_p_by_scope"] = {
            scope: (holm_out[scope].get(cname) or {}).get("p_holm") for scope in holm_out
        }
    gate_result = interaction_gate(gate_blocks)
    # Direct vs shrunk-linear control: pooled CI below zero AND both
    # per-season fresh point deltas negative (NB6 per-season requirement).
    direct_detail: dict[str, Any] = {}
    direct_vs_fixed_ok: dict[str, bool] = {}
    for cname in CANDIDATE_NAMES:
        if cname == "fixed_traits":
            direct_detail[cname] = {"ok": False, "note": "shrunk-linear control itself"}
            direct_vs_fixed_ok[cname] = False
            continue
        blk = per_fold_candidate[cname]["pooled_fresh_vs_fixed_traits"]
        ci = blk.get("week_ci95") or [None, None]
        pooled_ok = bool(
            blk.get("delta_mse") is not None
            and float(blk["delta_mse"]) < 0
            and ci[1] is not None
            and float(ci[1]) < 0
        )
        by_season_ok: dict[str, bool] = {}
        for s_lab in ("2021", "2022"):
            b_s = per_fold_candidate[cname]["by_fold_fresh_vs_fixed_traits"].get(s_lab) or {}
            by_season_ok[s_lab] = bool(
                b_s.get("delta_mse") is not None and float(b_s["delta_mse"]) < 0
            )
        ok_all = bool(pooled_ok and all(by_season_ok.values()))
        direct_detail[cname] = {
            "ok": ok_all,
            "pooled_ok": pooled_ok,
            "by_season_point_negative": by_season_ok,
        }
        direct_vs_fixed_ok[cname] = ok_all
    verdict_block = compute_verdict(gate_result, direct_vs_fixed_ok)
    try:
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        peak_bytes = int(peak if sys.platform == "darwin" else peak * 1024)
    except (ValueError, OSError):
        peak_bytes = None
    # manifest shas for the loaded seasons
    manifest_shas: dict[str, str] = {}
    for year in PANEL_SEASONS:
        mp = split_root / _season_label(int(year)) / "manifest.json"
        if mp.is_file():
            manifest_shas[_season_label(int(year))] = _sha256_file(mp)
    param_counts: dict[str, Any] = {
        "fixed_traits": {"trainable_coefficients": 3},
        "trait_linear_main": {"trainable_coefficients": 20},
        "trait_pure_bilinear": {
            "fitted_coefficients": 100,
            "effective_rank": LOWRANK_TRAIT_RANK,
            "effective_parameters_rank_truncated": 51,
        },
        "lowrank_trait": {
            "fitted_coefficients": 120,
            "effective_parameters_rank_truncated": 71,
            "note": "100 cross (rank-3 effective 51) + 20 linear main effects",
        },
        "lowrank_id": {
            "players": int(len(panel.player_ids)),
            "trainable_parameters": int(2 * LOWRANK_ID_DIM * len(panel.player_ids)),
            "note": "off+def embeddings dim 4 per player; cold rows zeroed; alpha fixed 1 with in-loss tanh bound (NB1)",
        },
        "deepsets_idfree": {"trainable_parameters": deepsets_param_count(event=False)},
        "deepsets_multitask": {"trainable_parameters": deepsets_param_count(event=True)},
        "eventonly_single_task": {"trainable_parameters": deepsets_param_count(event=True)},
    }
    _grids_by_family: dict[str, Sequence[float]] = {
        "fixed_traits": FIXED_LAMBDAS,
        "trait_linear_main": LOWRANK_TRAIT_LAMBDAS,
        "trait_pure_bilinear": LOWRANK_TRAIT_LAMBDAS,
        "lowrank_trait": LOWRANK_TRAIT_LAMBDAS,
        "lowrank_id": WD_GRID,
        "deepsets_idfree": WD_GRID,
    }
    grid_edge_caveats: list[dict[str, Any]] = []
    for _lab, _blk in folds_out.items():
        for _fam, _grid in _grids_by_family.items():
            _sel = (_blk.get("selected_config") or {}).get(_fam)
            if _sel is not None and float(_sel) in (float(min(_grid)), float(max(_grid))):
                grid_edge_caveats.append(
                    {
                        "fold": _lab,
                        "family": _fam,
                        "selected": float(_sel),
                        "at_edge": "lower" if float(_sel) == float(min(_grid)) else "upper",
                        "grid": [float(g) for g in _grid],
                    }
                )
    evidence: dict[str, Any] = {
        "version": VERSION,
        "module": "bil.models.m12_lineup_embeddings",
        "module_sha256": _sha256_file(Path(__file__)),
        "evidence_label": EVIDENCE_LABEL,
        "question": (
            "Can role-conditioned interactions predict future points on NEW lineups "
            "beyond additive player rating + shrunk linear interaction?"
        ),
        "protocol": {
            "dev_folds": [2021, 2022],
            "additive_reference": "#547 solver ridges 4000/8000, 730d window before eval-season first known_day (#565 shifted to dev folds)",
            "team_only": "shrunk team offence/defence effects ridges 4000/8000 on regular training window",
            "informed_prior": "#641 export additive (SHA-pinned, past-only weekly ratings); FT-aware arm (v1 arm not exported; #641 delta nil)",
            "correction_clip_pp100": MAX_CORRECTION,
            "primary_slice": "fresh_offense_lineup (dominant offense five unseen with positive weight in training window)",
            "primary_metric": "future possession MSE (fresh slice); all-regular secondary",
            "bootstrap": {
                "draws": int(bootstrap_draws),
                "seed": BOOTSTRAP_SEED,
                "primary": "Monday-Sunday ET week",
                "sensitivity": "whole game",
            },
            "holm_family": "per scope {2021,2022,pooled} over eight candidate-vs-additive fresh contrasts (two-sided week p; reject <= 0.05 per m12_panels convention)",
            "turnover_winner_consumed": {
                "module_version": TURNOVER_VERSION,
                "winner": TURNOVER_WINNER,
                "downstream_rms_bound_pooled_dev": TURNOVER_DOWNSTREAM_RMS_BOUND,
                "note": "recorded #640 context only; team-game midnight channel is a different estimand from realized-lineup possessions and is not used as a feature",
            },
            "context_note": "no context head at dev origins (#607 head inadmissible per #641); #223 rolling offset NOT built (no score-state columns); intercept is the only context term",
            "event_heads": list(EVENT_NAMES),
            "search_budget": "three-point grids, inner-season (pre-eval) selection on fresh delta; multitask reuses single-task wd",
            "skill_provider": "PastOnlySkillProvider (#636), season-opening-July-1 cadence exactly as #641; last eligible fit target checked strictly before BOTH inner and outer cutoffs (repair B1)",
            "seed_protocol": "stochastic arms fitted with seeds {535,536,537} (+ deterministic fold/family/config offsets); per-seed predictions averaged (repair B3)",
            "shuffle_collapse_rule": {
                "declaration": "POST-REPAIR declaration (PR #660), not retro-predeclared",
                "rule": "collapsed iff pooled fresh week CI includes 0 AND point delta >= (1-0.5)*true_delta (true delta negative; >=50% erased)",
                "label_shuffle_residuals_demeaned": True,
            },
            "interaction_claim_rule": "only trait_pure_bilinear (pure cross term, no linear mains) passing the gate + beating fixed_traits per-season can support an interaction claim; combined lowrank_trait alone cannot (repair B2)",
            "debut_day_team_change_slice": "dominant-segment player team differs from last strictly-earlier-date team; last-team memory updates end-of-day (NB5)",
            "set_transformer_gate_code": "set_transformer_eligible() in module",
            "gnn_gate_code": "gnn_eligible() in module",
        },
        "library_availability": library_availability(),
        "step0": {
            "published_565": PUBLISHED_565,
            "published_566": PUBLISHED_566,
            "published_641": PUBLISHED_641,
            "export_reconstruction": step0_export,
            "skill_fit_seasons": list(SKILL_FIT_SEASONS),
            "pastonly_provider_fits": pastonly_meta,
            "skill_fit_last_target_date_global": skill_fit_last_global.isoformat(),
        },
        "panel_audit": {
            "possessions_by_season_regular": {
                str(y): int(np.count_nonzero((panel.season == y) & panel.is_regular))
                for y in PANEL_SEASONS
            },
            "possessions_by_season_all": {
                str(y): int(np.count_nonzero(panel.season == y)) for y in PANEL_SEASONS
            },
            "segments": int(len(panel.seg_share)),
            "players": int(len(panel.player_ids)),
            "teams": int(len(panel.team_labels)),
            "unique_player_dates": int(len(skill.x)),
            "trait_availability_share": {
                "spacing_own": float(np.isfinite(skill.spacing_own).mean()),
                "creation_own": float(np.isfinite(skill.creation_own).mean()),
                "usage_hhi_own": float(np.isfinite(skill.usage_hhi_own).mean()),
                "protection_def": float(np.isfinite(skill.protection_def).mean()),
                "pressure_def": float(np.isfinite(skill.pressure_def).mean()),
                "ev_fg3_present": float(np.isfinite(skill.ev_fg3_present).mean()),
            },
            "split_manifest_sha256": manifest_shas,
            "export_sha256": export.sha256,
            "export_rows": int(export.rows),
            "export_origin_range": [export.min_origin.isoformat(), export.max_origin.isoformat()],
        },
        "inner_selection": inner_tables,
        "folds": folds_out,
        "candidates": candidates_out,
        "holm": holm_out,
        "safety_slices": safety_slices_out,
        "placebos": placebos_out,
        "gate": gate_result,
        "gates": {
            "set_transformer": set_transformer_eligible(gate_result),
            "gnn": gnn_eligible(n_dated_edges=0, edges_informative=False),
        },
        "verdict": {
            **verdict_block,
            "direct_vs_fixed_detail": direct_detail,
            "stop_rule": (
                "keep the simpler representation when fresh-slice gains vanish, "
                "transfer fails, or performance survives shuffles; interaction "
                "credit stays outside the individual rating"
            ),
        },
        "param_counts": param_counts,
        "grid_edge_caveats": grid_edge_caveats,
        "cost": {"seconds_by_stage": cost, "fit_counts": fit_counts},
        "runtime_seconds": float(time.perf_counter() - started),
        "peak_memory_bytes": peak_bytes,
        "limitations": [
            "corrections are trained on in-sample training-window additive residuals (as in #565); part of any trait gain can be ridge-shrinkage recovery, bounded by the level-free and vs-fixed diagnostics",
            "torch is unavailable in the pinned environment, so Deep Sets is a small numpy implementation at fixed capacity (no search beyond the matched wd grid)",
            "the #641 export consumed is the FT-aware arm; #641 retained v1 weights after a nil delta, and no v1-arm export exists",
            "no context head at dev origins and no #223 offset (not built; would require fabricating score-state inputs)",
            "event heads are possession-derived auxiliaries (fg3 presence, scoreless), not the #640 team-game turnover channel",
            "historical clocks are retrospective date proxies; Gold/Silver stress is not scored in this dev-fold study",
            "side-swap is reported as an implementation audit (mean |delta|); no antisymmetry is claimed because the reversed possession is a different estimand",
            "repair B1: skills now come from the #636 PastOnlySkillProvider (the original run used one global #546 fit checked only against outer origins); 2019/2020-season snapshots therefore change, 2021/2022 eval-season snapshots are unchanged (past-only fit equals v1 fit there)",
            "repair B2: lowrank_trait is a combined cross+linear arm; interaction attribution rests only on trait_pure_bilinear vs trait_linear_main components and their shuffles",
            "repair B3: stochastic arms are 3-seed averaged; any per-seed dead-ReLU/collapse is disclosed in folds[].seed_diagnostics; shuffle-collapse criterion is a post-repair declaration",
            "grid-edge selections are flagged in grid_edge_caveats (e.g. lowrank_trait lambda at lower edge, deepsets wd at upper edge in the original run)",
        ],
    }
    return evidence


def _output_refusal_roots() -> tuple[Path, ...]:
    """Trees an evidence output must stay outside (layout-robust, #639 pattern)."""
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


def _require_output_outside_repo(output: Path) -> None:
    resolved = output.resolve()
    for root in _output_refusal_roots():
        try:
            resolved.relative_to(root)
        except ValueError:
            continue
        raise SystemExit(f"output must stay outside the repository: {output}")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="M12 lineup embeddings / Deep Sets (#646)")
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--split-root", type=Path, required=True)
    parser.add_argument("--export", type=Path, required=True, help="pinned #641 export CSV")
    parser.add_argument("--output", type=Path, required=True, help="evidence JSON (must not exist)")
    parser.add_argument("--bootstrap-draws", type=int, default=BOOTSTRAP_DRAWS)
    args = parser.parse_args(argv)
    # Fail fast on output location/existence before any input loading (#639/#644 pattern).
    _require_output_outside_repo(args.output)
    if args.output.resolve().exists():
        raise SystemExit(f"refusing to overwrite evidence output {args.output}")
    evidence = run_evidence(
        args.data_root.resolve(),
        args.split_root.resolve(),
        args.export.resolve(),
        bootstrap_draws=int(args.bootstrap_draws),
    )
    evidence["runtime_seconds"] = float(evidence.get("runtime_seconds") or 0.0)
    output = args.output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8") as handle:
        handle.write(json.dumps(evidence, indent=2, sort_keys=True) + "\n")
    print(
        json.dumps(
            {
                "version": VERSION,
                "verdict": evidence["verdict"]["label"],
                "output": str(output),
                "output_sha256": _sha256_file(output),
                "runtime_seconds": evidence["runtime_seconds"],
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
