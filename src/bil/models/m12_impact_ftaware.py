"""Isolate FT-aware exposure in player impact after the #636 repair (#641).

Question: do corrected stopped-clock (FT-aware v1.1, #628) *training*
exposures improve player-impact estimates on later possessions versus the
original v1 clock shares, holding the #636 past-only skill fit fixed?

Design (frozen before the scored run; see
``docs/research/m12-impact-ftaware-issue-641.md``):

* All skill inputs come from the time-corrected #636 provider
  (``PastOnlySkillProvider``, cadence ``season_opening_july1``). Fit seasons
  stay (2019, 2020); at the 2019 opening every channel uses the declared
  fixed initialization over eligible 2018-19 walk history.
* Dev folds are earlier-only: eval 2021-22 with the prior estimated on
  2019-20 labels alone and residuals starting 2020-21; eval 2022-23 repeats
  with the *same* one-season prior and expanding residuals from 2020-21.
  Prior-fit and residual-training possessions are disjoint by construction.
* Training weights (v1 vs FT-aware) are crossed with a *fixed common scoring
  definition* (primary: v1 shares, the exact #548 denominator). The alternate
  scoring definition (FT-aware shares) is reported separately and never
  decides. Unit exposure and actual points are conserved under both weightings
  (audited per possession).
* Channel exclusions are derived only from evidence available at each fit:
  pre-2023-07-01 origins use all side channels (the dev-derived ft_pct /
  stl_per_36 holdbacks did not exist yet); the frozen exclusion applies only
  to post-cutoff stress folds, plus one labelled retrospective sensitivity.
* Primary metric: actual-point possession MSE on identical later keys
  (fallbacks included). Paired Monday-Sunday Eastern-week bootstrap, 10,000
  draws, seed 535, whole-game sensitivity; Holm over the declared primary
  family. Exposed Gold/Silver folds are post-selection stress only.

The frozen #607 context head (fit through 2023-04-09) is inadmissible at
dev origins and is never applied there; context-matched ten-arm grading is
reported only on the post-selection stress folds where the head predates
every graded possession.

This module is additive: v1 modules (#547/#548/#636) are imported, never
modified. Importing it touches no filesystem (DuckDB imports are local).
"""

from __future__ import annotations

import argparse
import csv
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
from typing import Any

import numpy as np
from numpy.typing import NDArray
from scipy.sparse import csr_matrix  # type: ignore[import-untyped]

from bil.models.m12_impact import (
    CHANNEL_INDEX,
    CHANNEL_NAMES,
    DEFENSE_CHANNELS,
    DEFENSE_FEATURE_INDICES,
    LINEUP_SIZE,
    OFFENSE_CHANNELS,
    OFFENSE_FEATURE_INDICES,
    ImpactConfig,
    ImpactRating,
    PriorExample,
    PriorFit,
    SeasonTargets,
    _design_diag,
    _design_exposures,
    _subdesign,
    centered_intercept,
    feature_matrix,
    monday_week_ord,
    prior_feature_variance,
    prior_predict,
    recenter_effects,
    residual_posterior_variance,
    sd_matrix,
    supported_channel_mask,
)
from bil.models.m12_luck import (
    LuckConfig,
    arm_metrics,
    build_fractional_design,
    fit_effects,
    paired_contrast,
    predict_effects,
    validate_segment_shares,
)
from bil.models.m12_skills import SkillsConfig, load_ages, load_player_games, season_of_date
from bil.models.m12_skills_v2 import PastOnlySkillProvider
from bil.models.spm import MIN_POSSESSIONS as SPM_MIN_POSSESSIONS
from bil.models.spm import RIDGE as SPM_RIDGE
from bil.models.spm import LinearPrior, fit_prior

VERSION = "m12-impact-ftaware-issue-641-v1"
EVIDENCE_LABEL = "retrospective_proxy_development"
BOOTSTRAP_DRAWS = 10_000
BOOTSTRAP_SEED = 535
DEV_CUTOFF = date(2023, 7, 1)
RESTART_DATE = date(2020, 7, 30)  # 2019-20 bubble restart; disrupted-season marker (#637)
DISRUPTED_SEASONS: tuple[int, ...] = (2019, 2020)
TRAIN_WEIGHTS: tuple[str, ...] = ("v1", "ftaware")
PRIMARY_SCORE_WEIGHT = "v1"
ALT_SCORE_WEIGHT = "ftaware"
HELD_BACK_CHANNELS = ("ft_pct", "stl_per_36")
# #636 corrected-vs-v1 baselines (exact values quoted in the evidence block).
BASELINE_548_V1_GOLD23_COMBINED_MSE = 14053.504956316598
BASELINE_636_CORRECTED_GOLD23_COMBINED_MSE = 14053.272218  # 14053.504956316598 - 0.232738
# #628 full-archive accounting (19 seasons; quoted constants, recomputed subset in-run).
PUBLISHED_628_CHANGED_SEGMENTS = 1_651_950
PUBLISHED_628_SEGMENTS = 5_705_050
PUBLISHED_628_CHANGED_SHARE = 0.2896

FloatArr = NDArray[np.float64]
IntArr = NDArray[np.int64]
BoolArr = NDArray[np.bool_]


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
        return digest.hexdigest()


# --- fold specification and fail-closed clocks ---------------------------------


@dataclass(frozen=True)
class FTFoldSpec:
    """One arm of one fold. ``train_weight`` varies; scoring stays fixed."""

    eval_season: int
    prior_seasons: tuple[int, ...]
    residual_start_season: int
    label: str
    train_weight: str = "ftaware"
    score_weight: str = PRIMARY_SCORE_WEIGHT
    channel_mode: str = "past_only_all"  # past_only_all | frozen_post_cutoff
    residual_window_days: int | None = None  # None = expanding; 730 = #220 W2 window
    cadence: str = "weekly"  # weekly | static (season-opening checkpoint only)
    masked_prior: bool = False  # prior targets exclude possessions on/after RESTART_DATE
    primary: bool = False
    stress: bool = False
    allow_retrospective_exclusion: bool = False

    def __post_init__(self) -> None:
        if self.train_weight not in TRAIN_WEIGHTS:
            raise ValueError(f"unknown train_weight {self.train_weight!r}")
        if self.score_weight not in TRAIN_WEIGHTS:
            raise ValueError(f"unknown score_weight {self.score_weight!r}")
        if self.channel_mode not in ("past_only_all", "frozen_post_cutoff"):
            raise ValueError(f"unknown channel_mode {self.channel_mode!r}")
        if self.cadence not in ("weekly", "static"):
            raise ValueError(f"unknown cadence {self.cadence!r}")
        if not self.prior_seasons:
            raise ValueError("prior_seasons must be nonempty for a buildable fold")
        if max(self.prior_seasons) >= self.residual_start_season:
            raise ValueError("prior-fit seasons must end before the residual window starts")
        if self.residual_start_season >= self.eval_season:
            raise ValueError("residual window must start before the evaluation season")
        if self.eval_season in self.prior_seasons:
            raise ValueError("evaluation season cannot train its own prior")
        if self.residual_window_days is not None and self.residual_window_days <= 0:
            raise ValueError("residual_window_days must be positive when set")
        if not self.stress and self.eval_season >= 2023:
            raise ValueError(
                "development folds must fit strictly before 2023-07-01; "
                "eval seasons >= 2023 are post-selection stress only"
            )
        if self.primary and self.stress:
            raise ValueError("a fold cannot be both primary dev and exposed stress")


def require_fit_before_origin(fit_through: date, origin: date, *, what: str) -> None:
    """Fail closed unless a parent fit matures strictly before its origin."""
    if fit_through >= origin:
        raise ValueError(f"{what} fit_through {fit_through} is not strictly before origin {origin}")


def require_context_admissible(fit_through: date, origin: date) -> None:
    """The frozen #607 context head may only score origins after its fit-through."""
    require_fit_before_origin(fit_through, origin, what="context head")


def prior_seasons_after_disrupted_exclusion(
    prior_seasons: Sequence[int],
) -> tuple[tuple[int, ...], dict[str, Any]]:
    """Season-level disrupted exclusion disclosure (may leave no training data)."""
    remaining = tuple(s for s in prior_seasons if s not in DISRUPTED_SEASONS)
    excluded = tuple(s for s in prior_seasons if s in DISRUPTED_SEASONS)
    info: dict[str, Any] = {
        "pool": list(prior_seasons),
        "excluded_disrupted_seasons": list(excluded),
        "remaining": list(remaining),
        "available": bool(remaining),
        "note": (
            "excluding whole disrupted seasons leaves no prior training data"
            if not remaining
            else "season-level exclusion leaves training data"
        ),
    }
    return remaining, info


def training_row_mask(
    season: IntArr,
    known_ord: IntArr,
    *,
    residual_start_season: int,
    checkpoint_ord: int,
    window_days: int | None = None,
) -> BoolArr:
    """Residual-training rows at a checkpoint: strictly earlier, disjoint from priors."""
    mask = (season >= residual_start_season) & (known_ord < checkpoint_ord)
    if window_days is not None:
        mask &= known_ord >= checkpoint_ord - int(window_days)
    return mask


# --- channel inclusion (evidence available at each fit only) --------------------


def _all_side_indices(side: str) -> tuple[int, ...]:
    if side == "offense":
        names = set(OFFENSE_CHANNELS) | {"ft_pct"}
    elif side == "defense":
        names = set(DEFENSE_CHANNELS) | {"stl_per_36"}
    else:  # pragma: no cover - guarded by callers
        raise ValueError(f"unknown side {side!r}")
    return tuple(i for i, n in enumerate(CHANNEL_NAMES) if n in names)


def included_channel_indices(
    origin: date,
    side: str,
    *,
    mode: str,
    allow_retrospective_exclusion: bool = False,
) -> tuple[int, ...]:
    """Feature indices admissible at ``origin`` for one prior side.

    ``past_only_all`` (dev primary): every side channel, because no
    dev-derived holdback evidence exists before the 2023-07-01 cutoff.
    ``frozen_post_cutoff``: the #548 exclusion, admissible only at origins
    on/after the cutoff unless explicitly flagged as a retrospective
    diagnostic sensitivity.
    """
    if mode == "past_only_all":
        return _all_side_indices(side)
    if mode == "frozen_post_cutoff":
        if origin < DEV_CUTOFF and not allow_retrospective_exclusion:
            raise ValueError(
                "frozen ft_pct/stl_per_36 exclusion is dev-derived (2021-23) and "
                f"inadmissible at pre-cutoff origin {origin}"
            )
        if side == "offense":
            return OFFENSE_FEATURE_INDICES
        if side == "defense":
            return DEFENSE_FEATURE_INDICES
        raise ValueError(f"unknown side {side!r}")  # pragma: no cover
    raise ValueError(f"unknown channel_mode {mode!r}")


def fit_priors_ftaware(
    examples: Sequence[PriorExample],
    *,
    origin: date,
    channel_mode: str,
    allow_retrospective_exclusion: bool = False,
    config: ImpactConfig | None = None,
) -> PriorFit:
    """Separate off/def SPM priors with origin-admissible channel sets (#548 rules)."""
    cfg = config or ImpactConfig()

    def build(side: str) -> tuple[LinearPrior, float, int, dict[str, Any]]:
        idxs = included_channel_indices(
            origin,
            side,
            mode=channel_mode,
            allow_retrospective_exclusion=allow_retrospective_exclusion,
        )
        names = [CHANNEL_NAMES[i] for i in idxs]
        if side == "offense":
            rows = [
                e
                for e in examples
                if e.prior_appearances > 0
                and e.exposure_off >= cfg.prior_min_possessions
                and math.isfinite(e.target_off)
            ]
            y = np.array([e.target_off for e in rows], dtype=np.float64)
            exp = np.array([e.exposure_off for e in rows], dtype=np.float64)
        else:
            rows = [
                e
                for e in examples
                if e.prior_appearances > 0
                and e.exposure_def >= cfg.prior_min_possessions
                and math.isfinite(e.target_def)
            ]
            y = np.array([e.target_def for e in rows], dtype=np.float64)
            exp = np.array([e.exposure_def for e in rows], dtype=np.float64)
        if len(rows) < 10:
            raise ValueError(f"too few prior training examples for {side}: {len(rows)}")
        values = np.vstack([e.features for e in rows]).astype(np.float64)
        if values.shape[1] != len(CHANNEL_NAMES):
            raise ValueError("prior example features must align to CHANNEL_NAMES")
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
            "weight_formula": "exposure/(exposure+1000)",
            "min_possessions": int(cfg.prior_min_possessions),
            "channel_mode": channel_mode,
            "origin": origin.isoformat(),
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


# --- Holm + paired week bootstrap (seed 535) ------------------------------------


def holm_adjust(pvalues: Mapping[str, float]) -> dict[str, float]:
    """Holm adjusted p-values for a declared family (monotone step-down)."""
    items = sorted(pvalues.items(), key=lambda kv: kv[1])
    m = len(items)
    adjusted: dict[str, float] = {}
    running = 0.0
    for rank, (name, p) in enumerate(items):
        scaled = min(1.0, float(p) * (m - rank))
        running = max(running, scaled)
        adjusted[name] = min(1.0, running)
    return adjusted


def week_delta_mse_bootstrap(
    y: FloatArr,
    candidate: FloatArr,
    control: FloatArr,
    cluster_codes: IntArr,
    *,
    draws: int = BOOTSTRAP_DRAWS,
    seed: int = BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """Paired ΔMSE (candidate − control) with cluster-resample CI and p-value.

    Clusters are Monday-Sunday Eastern weeks (primary) or whole games
    (sensitivity). The two-sided p-value is bootstrap-based:
    ``2*min(P(Δ*>=0), P(Δ*<=0))`` with a +1 correction, capped at 1.
    """
    y = np.asarray(y, dtype=np.float64)
    candidate = np.asarray(candidate, dtype=np.float64)
    control = np.asarray(control, dtype=np.float64)
    if not (len(y) == len(candidate) == len(control) == len(cluster_codes)):
        raise ValueError("bootstrap arrays misaligned")
    if len(y) == 0:
        return {"delta_mse": None, "ci95": None, "p_two_sided": None, "n": 0}
    if not np.all(np.isfinite(candidate)) or not np.all(np.isfinite(control)):
        raise ValueError("predictions must be finite for paired bootstrap (fallbacks included)")
    diff = (candidate - y) ** 2 - (control - y) ** 2
    uniq, inverse = np.unique(np.asarray(cluster_codes), return_inverse=True)
    k = int(uniq.size)
    d_by_cluster = np.bincount(inverse, weights=diff, minlength=k)
    n_by_cluster = np.bincount(inverse, minlength=k).astype(np.float64)
    point = float(d_by_cluster.sum() / n_by_cluster.sum())
    rng = np.random.default_rng(seed)
    boot = np.empty(int(draws), dtype=np.float64)
    done = 0
    while done < draws:
        take = min(1000, draws - done)
        picks = rng.multinomial(k, np.full(k, 1.0 / k), size=take)
        boot[done : done + take] = (picks @ d_by_cluster) / (picks @ n_by_cluster)
        done += take
    lo, hi = np.percentile(boot, [2.5, 97.5])
    p_ge = (1.0 + float(np.count_nonzero(boot >= 0))) / (draws + 1.0)
    p_le = (1.0 + float(np.count_nonzero(boot <= 0))) / (draws + 1.0)
    p_two = min(1.0, 2.0 * min(p_ge, p_le))
    return {
        "delta_mse": point,
        "ci95": [float(lo), float(hi)],
        "p_two_sided": float(p_two),
        "n": int(len(y)),
        "clusters": k,
        "draws": int(draws),
        "seed": int(seed),
    }


# --- dual-weight possession panel ------------------------------------------------


def audit_segment_shares(
    seg_possession: IntArr,
    share_v1: FloatArr,
    share_ft: FloatArr,
    exposure_ms: IntArr,
    n_possessions: int,
) -> dict[str, Any]:
    """Conservation + stopped-clock audit for the two share definitions."""
    validate_segment_shares(seg_possession, share_v1, n_possessions)
    validate_segment_shares(seg_possession, share_ft, n_possessions)
    seg_counts = np.bincount(seg_possession, minlength=n_possessions)
    mixed_poss = seg_counts > 1
    seg_is_mixed = mixed_poss[seg_possession]
    changed = np.abs(share_ft - share_v1) > 1e-12
    zero_exp = exposure_ms == 0
    sums_v1 = np.bincount(seg_possession, weights=share_v1, minlength=n_possessions)
    sums_ft = np.bincount(seg_possession, weights=share_ft, minlength=n_possessions)
    present = seg_counts > 0
    return {
        "segments": int(len(seg_possession)),
        "possessions": int(n_possessions),
        "mixed_possessions": int(np.count_nonzero(mixed_poss)),
        "single_segment_possessions": int(np.count_nonzero(seg_counts == 1)),
        "changed_weight_segments": int(np.count_nonzero(changed)),
        "changed_share": float(np.mean(changed)) if len(changed) else 0.0,
        "zero_exposure_ms_segments": int(np.count_nonzero(zero_exp)),
        "zero_weight_v1_segments": int(np.count_nonzero(share_v1 == 0)),
        "zero_weight_ft_segments": int(np.count_nonzero(share_ft == 0)),
        "zero_exposure_in_mixed_possessions": int(np.count_nonzero(zero_exp & seg_is_mixed)),
        "zero_exposure_segments_now_positive_ft": int(np.count_nonzero(zero_exp & (share_ft > 0))),
        "ft_mass_on_formerly_zero_v1_segments": float(np.sum(share_ft[share_v1 == 0])),
        "max_weight_sum_abs_error_v1": float(np.max(np.abs(sums_v1[present] - 1.0)))
        if np.any(present)
        else 0.0,
        "max_weight_sum_abs_error_ft": float(np.max(np.abs(sums_ft[present] - 1.0)))
        if np.any(present)
        else 0.0,
    }


@dataclass
class DualPanel:
    player_ids: tuple[int, ...]
    season: IntArr
    known_ord: IntArr
    week_ord: IntArr
    game_code: IntArr
    possession_seq: IntArr
    regular: BoolArr
    y_pp100: FloatArr
    offense_team: NDArray[Any]
    defense_team: NDArray[Any]
    stable: BoolArr
    seg_possession: IntArr
    seg_share_v1: FloatArr
    seg_share_ft: FloatArr
    seg_offense: IntArr
    seg_defense: IntArr
    seg_exposure_ms: IntArr
    dual_audit: dict[str, Any] = field(default_factory=dict)
    season_audits: dict[str, Any] = field(default_factory=dict)
    _panel_cache: dict[str, Any] = field(default_factory=dict, repr=False)

    def panel(self, weights: str) -> Any:
        """Possession panel under one share definition (cached, strict names)."""
        if weights not in TRAIN_WEIGHTS:
            raise ValueError(f"unknown weights {weights!r}; expected one of {TRAIN_WEIGHTS}")
        if weights not in self._panel_cache:
            from bil.models.m12_impact import build_panel

            shares = self.seg_share_v1 if weights == "v1" else self.seg_share_ft
            self._panel_cache[weights] = build_panel(
                player_ids=self.player_ids,
                season=self.season,
                known_ord=self.known_ord,
                game_code=self.game_code,
                regular=self.regular,
                y_pp100=self.y_pp100,
                offense_team=self.offense_team,
                defense_team=self.defense_team,
                stable=self.stable,
                seg_possession=self.seg_possession,
                seg_share=shares,
                seg_offense=self.seg_offense,
                seg_defense=self.seg_defense,
            )
        return self._panel_cache[weights]

    def shares(self, weights: str) -> FloatArr:
        if weights == "v1":
            return self.seg_share_v1
        if weights == "ftaware":
            return self.seg_share_ft
        raise ValueError(f"unknown weights {weights!r}")


def _quote(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


def load_dual_panel(
    data_root: Path,
    v1_split_root: Path,
    ft_split_root: Path,
    seasons: Sequence[int],
) -> DualPanel:
    """Load possessions once, carrying both v1 and FT-aware segment shares.

    Replicates the verified #547 segment query (same joins, pins and order)
    and joins the FT-aware build on the segment key. Grain, lineups, teams
    and control points are asserted identical between the two builds;
    exposure_ms/fta/possession_weight from the v1 row must equal the FT row.
    """
    import duckdb

    from bil.data.stint_split import canonical_views
    from bil.models.lebron.luck import season_sources

    sources = {s.year: s for s in season_sources()}
    season_parts: list[IntArr] = []
    known_parts: list[IntArr] = []
    week_parts: list[IntArr] = []
    game_parts: list[IntArr] = []
    seq_parts: list[IntArr] = []
    regular_parts: list[BoolArr] = []
    y_parts: list[FloatArr] = []
    off_team_parts: list[NDArray[Any]] = []
    def_team_parts: list[NDArray[Any]] = []
    stable_parts: list[BoolArr] = []
    seg_poss_parts: list[IntArr] = []
    seg_v1_parts: list[FloatArr] = []
    seg_ft_parts: list[FloatArr] = []
    seg_off_parts: list[IntArr] = []
    seg_def_parts: list[IntArr] = []
    seg_exp_parts: list[IntArr] = []
    season_audits: dict[str, Any] = {}
    all_players: set[int] = set()
    offset = 0
    for year in seasons:
        if year not in sources:
            raise ValueError(f"season_sources() missing {year}")
        source = sources[year]
        label = source.label
        v1_dir = v1_split_root / label
        ft_dir = ft_split_root / label
        v1_manifest = json.loads((v1_dir / "manifest.json").read_text(encoding="utf-8"))
        if v1_manifest.get("pilot_manifest_sha256") != source.pilot_manifest_sha256:
            raise ValueError(f"{label}: v1 split pilot lineage differs from season_sources()")
        ft_manifest = json.loads((ft_dir / "manifest.json").read_text(encoding="utf-8"))
        if ft_manifest.get("version") != "stint-split-v1.1-ftaware":
            raise ValueError(f"{label}: FT-aware manifest version drift")
        ft_outputs = ft_manifest.get("output_sha256")
        if not isinstance(ft_outputs, dict) or "possession_segment" not in ft_outputs:
            raise ValueError(f"{label}: FT-aware manifest missing segment hash")
        ft_seg_path = ft_dir / "possession_segment.parquet"
        ft_seg_sha = _sha256_file(ft_seg_path)
        if ft_seg_sha != str(ft_outputs["possession_segment"]):
            raise ValueError(f"{label}: FT-aware segment SHA-256 mismatch")
        v1_seg_sha = _sha256_file(v1_dir / "possession_segment.parquet")
        con = duckdb.connect()
        con.execute("SET threads = 2")
        con.execute("SET memory_limit = '1GB'")
        try:
            canonical_views(con, data_root, source)
            for name in ("possession_segment", "stint_ledger"):
                con.execute(
                    f"CREATE VIEW split_{name} AS SELECT * FROM "
                    f"read_parquet({_quote(str(v1_dir / f'{name}.parquet'))})"
                )
            con.execute(
                "CREATE VIEW split_ft_segment AS SELECT game_id, stream_revision, "
                "possession_seq, stint_seq, possession_weight_ftaware, possession_weight "
                "AS ft_weight_v1copy, exposure_ms AS ft_exposure_ms, fta AS ft_fta "
                f"FROM read_parquet({_quote(str(ft_seg_path))})"
            )
            seg_rows = con.execute(
                """
                SELECT ps.game_id, ps.stream_revision, ps.possession_seq, ps.game_date,
                       ps.observed_date, ps.season_type, ps.offense_team_id,
                       ps.defense_team_id, ps.stint_seq, ps.exposure_ms,
                       ps.possession_weight, ps.fta, ps.control_points,
                       sl.home_players, sl.away_players, g.home_team_id,
                       (mr.game_id IS NOT NULL) AS stable,
                       ft.possession_weight_ftaware, ft.ft_weight_v1copy,
                       ft.ft_exposure_ms, ft.ft_fta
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
                JOIN split_ft_segment ft
                  ON (ps.game_id, ps.stream_revision, ps.possession_seq, ps.stint_seq)
                   = (ft.game_id, ft.stream_revision, ft.possession_seq, ft.stint_seq)
                ORDER BY ps.game_date, ps.game_id, ps.possession_seq, ps.stint_seq
                """
            ).fetchall()
        finally:
            con.close()
        meta: list[dict[str, Any]] = []
        poss_index_of: dict[tuple[str, int, int], int] = {}
        seg_poss: list[int] = []
        seg_v1: list[float] = []
        seg_ft: list[float] = []
        seg_off: list[list[int]] = []
        seg_def: list[list[int]] = []
        seg_exp: list[int] = []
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
                weight_v1,
                seg_fta,
                control_points,
                home_players,
                away_players,
                home_team,
                stable,
                weight_ft,
                weight_v1_copy,
                ft_exposure_ms,
                ft_fta,
            ) = r
            if (
                float(weight_v1_copy) != float(weight_v1)
                or int(ft_exposure_ms) != int(exposure_ms)
                or int(ft_fta) != int(seg_fta)
            ):
                raise ValueError(f"{label}: FT-aware segment columns differ from v1 on key join")
            known = max(game_date, observed_date)
            key = (str(game_id), int(stream_revision), int(possession_seq))
            idx = poss_index_of.get(key)
            if idx is None:
                idx = len(meta)
                poss_index_of[key] = idx
                meta.append(
                    {
                        "game_id": int(str(game_id)),
                        "possession_seq": int(possession_seq),
                        "known_day": known,
                        "season_type": str(season_type),
                        "offense_team": str(offense_team),
                        "defense_team": str(defense_team),
                        "stable": bool(stable),
                        "control_points": 0,
                    }
                )
            m = meta[idx]
            if (
                m["known_day"] != known
                or m["offense_team"] != str(offense_team)
                or m["defense_team"] != str(defense_team)
            ):
                raise ValueError(f"{label}: inconsistent possession metadata for {key}")
            m["control_points"] += int(control_points)
            offense_players = home_players if str(offense_team) == str(home_team) else away_players
            defense_players = away_players if str(offense_team) == str(home_team) else home_players
            if len(offense_players or []) != 5 or len(defense_players or []) != 5:
                raise ValueError(f"{label}: segment without five players on a side")
            seg_poss.append(local_idx(idx, offset))
            seg_v1.append(float(weight_v1))
            seg_ft.append(float(weight_ft))
            seg_off.append([int(p) for p in offense_players])
            seg_def.append([int(p) for p in defense_players])
            seg_exp.append(int(exposure_ms))
        del seg_rows
        n_poss = len(meta)
        seg_poss_arr = np.asarray(seg_poss, dtype=np.int64) - offset
        validate_segment_shares(seg_poss_arr, np.asarray(seg_v1, dtype=np.float64), n_poss)
        validate_segment_shares(seg_poss_arr, np.asarray(seg_ft, dtype=np.float64), n_poss)
        season_audits[str(year)] = {
            "label": label,
            "v1_manifest_sha256": _sha256_file(v1_dir / "manifest.json"),
            "ft_manifest_sha256": _sha256_file(ft_dir / "manifest.json"),
            "v1_segment_sha256": v1_seg_sha,
            "ft_segment_sha256": ft_seg_sha,
            "possessions": int(n_poss),
            "segments": int(len(seg_poss)),
            "control_points_total": int(sum(int(m["control_points"]) for m in meta)),
        }
        all_players.update(int(p) for row in seg_off for p in row)
        all_players.update(int(p) for row in seg_def for p in row)
        season_parts.append(np.full(n_poss, year, dtype=np.int64))
        known_arr = np.asarray([m["known_day"].toordinal() for m in meta], dtype=np.int64)
        known_parts.append(known_arr)
        week_parts.append(np.array([monday_week_ord(int(o)) for o in known_arr], dtype=np.int64))
        game_parts.append(np.asarray([m["game_id"] for m in meta], dtype=np.int64))
        seq_parts.append(np.asarray([m["possession_seq"] for m in meta], dtype=np.int64))
        regular_parts.append(np.asarray([m["season_type"] == "regular" for m in meta], dtype=bool))
        y_parts.append(
            np.asarray([float(m["control_points"]) for m in meta], dtype=np.float64) * 100.0
        )
        off_team_parts.append(np.asarray([m["offense_team"] for m in meta], dtype=object))
        def_team_parts.append(np.asarray([m["defense_team"] for m in meta], dtype=object))
        stable_parts.append(np.asarray([m["stable"] for m in meta], dtype=bool))
        seg_poss_parts.append(np.asarray(seg_poss, dtype=np.int64))
        seg_v1_parts.append(np.asarray(seg_v1, dtype=np.float64))
        seg_ft_parts.append(np.asarray(seg_ft, dtype=np.float64))
        seg_off_parts.append(np.asarray(seg_off, dtype=np.int64))
        seg_def_parts.append(np.asarray(seg_def, dtype=np.int64))
        seg_exp_parts.append(np.asarray(seg_exp, dtype=np.int64))
        offset += n_poss
    panel = DualPanel(
        player_ids=tuple(sorted(all_players)),
        season=np.concatenate(season_parts) if season_parts else np.array([], dtype=np.int64),
        known_ord=np.concatenate(known_parts) if known_parts else np.array([], dtype=np.int64),
        week_ord=np.concatenate(week_parts) if week_parts else np.array([], dtype=np.int64),
        game_code=np.concatenate(game_parts) if game_parts else np.array([], dtype=np.int64),
        possession_seq=np.concatenate(seq_parts) if seq_parts else np.array([], dtype=np.int64),
        regular=np.concatenate(regular_parts) if regular_parts else np.array([], dtype=bool),
        y_pp100=np.concatenate(y_parts) if y_parts else np.array([], dtype=np.float64),
        offense_team=np.concatenate(off_team_parts)
        if off_team_parts
        else np.array([], dtype=object),
        defense_team=np.concatenate(def_team_parts)
        if def_team_parts
        else np.array([], dtype=object),
        stable=np.concatenate(stable_parts) if stable_parts else np.array([], dtype=bool),
        seg_possession=np.concatenate(seg_poss_parts)
        if seg_poss_parts
        else np.array([], dtype=np.int64),
        seg_share_v1=np.concatenate(seg_v1_parts)
        if seg_v1_parts
        else np.array([], dtype=np.float64),
        seg_share_ft=np.concatenate(seg_ft_parts)
        if seg_ft_parts
        else np.array([], dtype=np.float64),
        seg_offense=np.concatenate(seg_off_parts)
        if seg_off_parts
        else np.zeros((0, LINEUP_SIZE), dtype=np.int64),
        seg_defense=np.concatenate(seg_def_parts)
        if seg_def_parts
        else np.zeros((0, LINEUP_SIZE), dtype=np.int64),
        seg_exposure_ms=np.concatenate(seg_exp_parts)
        if seg_exp_parts
        else np.array([], dtype=np.int64),
        season_audits=season_audits,
    )
    panel.dual_audit = audit_segment_shares(
        panel.seg_possession,
        panel.seg_share_v1,
        panel.seg_share_ft,
        panel.seg_exposure_ms,
        int(len(panel.season)),
    )
    panel.dual_audit["points_total_pp100"] = float(np.sum(panel.y_pp100))
    panel.dual_audit["seasons_loaded"] = [int(s) for s in seasons]
    return panel


def local_idx(idx: int, offset: int) -> int:
    return idx + offset


# --- season targets (prior labels under each weighting) --------------------------


def fit_season_targets_dual(
    dual: DualPanel,
    season: int,
    weights: str,
    *,
    masked: bool = False,
    config: ImpactConfig | None = None,
) -> SeasonTargets | None:
    """Zero-prior RAPM target for one season under one weighting (None if empty)."""
    cfg = config or ImpactConfig()
    panel = dual.panel(weights)
    mask = panel.regular & (panel.season == season)
    if masked:
        mask &= panel.known_ord < RESTART_DATE.toordinal()
    if not np.any(mask):
        return None
    design, rows = _subdesign(panel, mask)
    intercept, effects = fit_effects(
        design, panel.player_ids, panel.y_pp100[rows], cfg.luck_config()
    )
    n = len(panel.player_ids)
    off_exp, def_exp = _design_exposures(design, n)
    return SeasonTargets(
        season=int(season),
        intercept=float(intercept),
        off=np.asarray(effects[:n], dtype=np.float64),
        dfn=np.asarray(effects[n:], dtype=np.float64),
        exposure_off=off_exp,
        exposure_def=def_exp,
        n_possessions=int(len(rows)),
    )


# --- chronological mega-walk ------------------------------------------------------


@dataclass
class DayWalk:
    day_ord: int
    needed_ids: IntArr  # sorted player ids
    needed_panel_pos: IntArr  # positions in dual.player_ids
    features: FloatArr  # (needed, 17) NaN = missing
    sds: FloatArr
    prior_appearances: IntArr
    last_team: tuple[str | None, ...]
    fallback_any_included: BoolArr
    fallback_all_included: BoolArr
    in_universe: BoolArr
    appearing: BoolArr
    arm_status: str


def walk_all_days(
    provider: PastOnlySkillProvider,
    dual: DualPanel,
    *,
    first_day_ord: int,
    last_day_ord: int,
    eval_seasons: Sequence[int],
    opening_needed: Mapping[int, IntArr],
) -> dict[int, DayWalk]:
    """One monotonic walk: daily priors for every needed player-day.

    Needed = appearing that day, plus the prior-evidence universe on eval
    days, plus prior-target players on prior-season opening days.
    """
    panel_pos = {int(p): i for i, p in enumerate(dual.player_ids)}
    player_arr = np.asarray(dual.player_ids, dtype=np.int64)
    fold_mask = dual.regular & (dual.known_ord >= first_day_ord) & (dual.known_ord <= last_day_ord)
    days = (
        np.unique(dual.known_ord[fold_mask]) if np.any(fold_mask) else np.array([], dtype=np.int64)
    )
    seg_day = (
        dual.known_ord[dual.seg_possession]
        if len(dual.seg_possession)
        else np.array([], dtype=np.int64)
    )
    seg_by_day: dict[int, IntArr] = {}
    if len(seg_day):
        order = np.argsort(seg_day, kind="stable")
        sorted_days = seg_day[order]
        uniq, starts = np.unique(sorted_days, return_index=True)
        for gi, dord in enumerate(uniq.tolist()):
            lo = int(starts[gi])
            hi = int(starts[gi + 1]) if gi + 1 < len(starts) else len(order)
            seg_by_day[int(dord)] = order[lo:hi]
    # Dev priors include every channel (past_only_all), so fallback flags
    # cover all channels for consistency with the fitted prior.
    included_idx = [CHANNEL_INDEX[n] for n in CHANNEL_NAMES]
    out: dict[int, DayWalk] = {}
    for dord in days.tolist():
        dord = int(dord)
        day = date.fromordinal(dord)
        season = season_of_date(day)
        segs = seg_by_day.get(dord, np.array([], dtype=np.int64))
        # Restrict segments to regular possessions that day (fold_mask rows).
        if len(segs):
            poss = dual.seg_possession[segs]
            segs = segs[fold_mask[poss]]
        appearing_ids: list[int] = []
        if len(segs):
            appearing_ids = [
                int(p)
                for p in np.unique(
                    np.concatenate([dual.seg_offense[segs].ravel(), dual.seg_defense[segs].ravel()])
                ).tolist()
            ]
        needed_set = set(appearing_ids)
        universe_set: set[int] = set()
        if season in eval_seasons:
            for pid_str in provider.universe(day):
                try:
                    universe_set.add(int(pid_str))
                except ValueError:
                    continue
            needed_set |= universe_set
        # Opening-day extras come from fitted-target lists. On eval-season
        # days those lists are future-derived (the season's own targets) and
        # must never add players to the origin roster (B1 repair): extras
        # apply only on non-eval days (prior-training openings 2019/2020).
        extra = opening_needed.get(dord, None)
        if extra is not None and season not in eval_seasons:
            needed_set |= {int(p) for p in extra.tolist()}
        needed = sorted(needed_set)
        feats_list = [provider.features(str(pid), day) for pid in needed]
        values = feature_matrix(feats_list)
        sds = sd_matrix(feats_list)
        out[dord] = DayWalk(
            day_ord=dord,
            needed_ids=np.asarray(needed, dtype=np.int64),
            needed_panel_pos=np.asarray([panel_pos.get(pid, -1) for pid in needed], dtype=np.int64),
            features=values,
            sds=sds,
            prior_appearances=np.asarray([f.prior_appearances for f in feats_list], dtype=np.int64),
            last_team=tuple(f.last_prior_team_id for f in feats_list),
            fallback_any_included=np.asarray(
                [any(f.fallbacks[j] for j in included_idx) for f in feats_list], dtype=bool
            ),
            fallback_all_included=np.asarray(
                [all(f.fallbacks[j] for j in included_idx) for f in feats_list], dtype=bool
            ),
            in_universe=np.asarray([pid in universe_set for pid in needed], dtype=bool),
            appearing=np.asarray([pid in set(appearing_ids) for pid in needed], dtype=bool),
            arm_status=feats_list[0].arm_status
            if feats_list
            else "candidate_provisional_pre_cutoff",
        )
        # player_arr unused guard (kept for panel alignment debugging)
        _ = player_arr
    return out


def examples_from_walk(
    walk: Mapping[int, DayWalk],
    opening_ord_by_season: Mapping[int, int],
    targets_by_weights: Mapping[str, Mapping[int, SeasonTargets | None]],
    seasons: Sequence[int],
) -> dict[str, list[PriorExample]]:
    """Prior-training examples (both weightings share walk features)."""
    out: dict[str, list[PriorExample]] = {w: [] for w in TRAIN_WEIGHTS}
    for season in seasons:
        dord = opening_ord_by_season[int(season)]
        day = walk[dord]
        for weights in TRAIN_WEIGHTS:
            target = targets_by_weights[weights].get(int(season))
            if target is None:
                continue
            for pos, pid in enumerate(day.needed_ids.tolist()):
                # Panel position from walk alignment (players may be absent from panel list)
                ppos = int(day.needed_panel_pos[pos])
                if ppos < 0 or ppos >= len(target.off):
                    continue
                if target.exposure_off[ppos] <= 0 and target.exposure_def[ppos] <= 0:
                    continue
                out[weights].append(
                    PriorExample(
                        player_id=int(pid),
                        features=np.asarray(day.features[pos], dtype=np.float64).copy(),
                        target_off=float(target.off[ppos]),
                        target_def=float(target.dfn[ppos]),
                        exposure_off=float(target.exposure_off[ppos]),
                        exposure_def=float(target.exposure_def[ppos]),
                        prior_appearances=int(day.prior_appearances[pos]),
                        season=int(season),
                    )
                )
    return out


# --- fold data + arm scoring -------------------------------------------------------


@dataclass
class FoldData:
    spec_base_label: str
    residual_start_season: int
    eval_season: int
    fold_rows_global: IntArr
    y: FloatArr
    known: IntArr
    season: IntArr
    week: IntArr
    game: IntArr
    seg_local_poss: IntArr
    seg_off: IntArr
    seg_def: IntArr
    seg_off_walk_idx: IntArr  # index into that day's walk needed list, per segment slot
    seg_def_walk_idx: IntArr
    seg_by_day: list[tuple[int, IntArr]]  # (day_ord, fold-seg indices)
    seg_share_train: dict[str, FloatArr]
    cold: BoolArr
    traded: BoolArr
    mixed: BoolArr
    zero_exp: BoolArr
    eval_mask: BoolArr
    eval_rows_local: IntArr


def build_fold_data(
    dual: DualPanel,
    walk: Mapping[int, DayWalk],
    *,
    residual_start_season: int,
    eval_season: int,
) -> FoldData:
    fold_mask_global = (
        dual.regular & (dual.season >= residual_start_season) & (dual.season <= eval_season)
    )
    fold_rows = np.flatnonzero(fold_mask_global)
    if len(fold_rows) == 0:
        raise ValueError(f"fold eval={eval_season} resid>={residual_start_season}: no possessions")
    global_to_local = np.full(len(dual.season), -1, dtype=np.int64)
    global_to_local[fold_rows] = np.arange(len(fold_rows))
    seg_mask = fold_mask_global[dual.seg_possession]
    seg_idx_global = np.flatnonzero(seg_mask)
    seg_local = global_to_local[dual.seg_possession[seg_mask]]
    seg_off = dual.seg_offense[seg_mask]
    seg_def = dual.seg_defense[seg_mask]
    seg_day = dual.known_ord[dual.seg_possession[seg_mask]]
    # Walk indices per segment slot + cold/traded aggregation.
    seg_off_walk = np.full(seg_off.shape, -1, dtype=np.int64)
    seg_def_walk = np.full(seg_def.shape, -1, dtype=np.int64)
    cold_int = np.zeros(len(fold_rows), dtype=np.int64)
    traded_int = np.zeros(len(fold_rows), dtype=np.int64)
    order = np.argsort(seg_day, kind="stable")
    sorted_days = seg_day[order]
    uniq, starts = np.unique(sorted_days, return_index=True)
    seg_by_day: list[tuple[int, IntArr]] = []
    for gi, dord in enumerate(uniq.tolist()):
        lo = int(starts[gi])
        hi = int(starts[gi + 1]) if gi + 1 < len(starts) else len(order)
        segs_local = order[lo:hi]
        seg_by_day.append((int(dord), segs_local))
        dw = walk[int(dord)]
        pos_in_needed = {int(p): i for i, p in enumerate(dw.needed_ids.tolist())}
        off_idx = np.asarray(
            [[pos_in_needed.get(int(p), -1) for p in row] for row in seg_off[segs_local]],
            dtype=np.int64,
        )
        def_idx = np.asarray(
            [[pos_in_needed.get(int(p), -1) for p in row] for row in seg_def[segs_local]],
            dtype=np.int64,
        )
        if np.any(off_idx < 0) or np.any(def_idx < 0):
            raise ValueError(f"walk missing appearing player on day {dord}")
        seg_off_walk[segs_local] = off_idx
        seg_def_walk[segs_local] = def_idx
        cold_by_needed = dw.prior_appearances == 0
        seg_cold = cold_by_needed[off_idx].any(axis=1) | cold_by_needed[def_idx].any(axis=1)
        team_by_needed: dict[str, str] = {}
        for sgi in segs_local.tolist():
            poss_g = int(fold_rows[int(seg_local[sgi])])
            off_team = str(dual.offense_team[poss_g])
            def_team = str(dual.defense_team[poss_g])
            for pid in seg_off[sgi].tolist():
                team_by_needed.setdefault(str(pid), off_team)
            for pid in seg_def[sgi].tolist():
                team_by_needed.setdefault(str(pid), def_team)
        traded_by_needed = np.asarray(
            [
                dw.last_team[i] is not None
                and team_by_needed.get(str(pid), "") != ""
                and dw.last_team[i] != team_by_needed.get(str(pid), "")
                for i, pid in enumerate(dw.needed_ids.tolist())
            ],
            dtype=bool,
        )
        seg_traded = traded_by_needed[off_idx].any(axis=1) | traded_by_needed[def_idx].any(axis=1)
        np.add.at(cold_int, seg_local[segs_local], seg_cold.astype(np.int64))
        np.add.at(traded_int, seg_local[segs_local], seg_traded.astype(np.int64))
    cold = cold_int > 0
    traded = traded_int > 0
    seg_counts = np.bincount(seg_local, minlength=len(fold_rows))
    mixed_local = seg_counts > 1
    zero_exp_local = np.zeros(len(fold_rows), dtype=bool)
    if len(seg_idx_global):
        z = dual.seg_exposure_ms[seg_idx_global] == 0
        if np.any(z):
            zero_exp_local[np.unique(seg_local[z])] = True
    eval_mask = dual.season[fold_rows] == eval_season
    return FoldData(
        spec_base_label=f"eval{eval_season}_resid{residual_start_season}",
        residual_start_season=int(residual_start_season),
        eval_season=int(eval_season),
        fold_rows_global=fold_rows,
        y=dual.y_pp100[fold_rows],
        known=dual.known_ord[fold_rows],
        season=dual.season[fold_rows],
        week=dual.week_ord[fold_rows],
        game=dual.game_code[fold_rows],
        seg_local_poss=seg_local,
        seg_off=seg_off,
        seg_def=seg_def,
        seg_off_walk_idx=seg_off_walk,
        seg_def_walk_idx=seg_def_walk,
        seg_by_day=seg_by_day,
        seg_share_train={
            "v1": dual.seg_share_v1[seg_mask].copy(),
            "ftaware": dual.seg_share_ft[seg_mask].copy(),
        },
        cold=cold,
        traded=traded,
        mixed=mixed_local,
        zero_exp=zero_exp_local,
        eval_mask=eval_mask,
        eval_rows_local=np.flatnonzero(eval_mask),
    )


@dataclass
class CheckpointRec:
    week_ord: int
    checkpoint_ord: int
    train_n: int
    train_max_known_ord: int
    intercept_residual: float
    intercept_oncourt: float
    intercept_prioronly: float
    c_prior_off: float
    c_prior_def: float
    c_resid_off: float
    c_resid_def: float
    sigma2: float
    effects_residual: FloatArr | None = None
    diag_off: FloatArr | None = None
    diag_def: FloatArr | None = None
    exposure_off: FloatArr | None = None
    exposure_def: FloatArr | None = None
    fit_seconds: float = 0.0


@dataclass
class ArmResult:
    spec: FTFoldSpec
    eval_y: FloatArr
    pred_combined_score: FloatArr  # primary fixed scoring
    pred_prior_score: FloatArr
    pred_oncourt_score: FloatArr  # empty for secondary arms without baselines
    pred_combined_alt: FloatArr  # alternate scoring definition (separate)
    eval_week: IntArr
    eval_game: IntArr
    eval_rows_global: IntArr
    intercept_res_per_eval: FloatArr
    prior_offset_score_per_eval: FloatArr
    checkpoints: list[CheckpointRec]
    ratings: list[ImpactRating]
    fit_seconds_total: float
    cold_eval: BoolArr
    traded_eval: BoolArr
    mixed_eval: BoolArr
    zero_exp_eval: BoolArr


def _local_design(
    fd: FoldData,
    row_mask: BoolArr,
    shares: FloatArr,
    player_ids: tuple[int, ...],
) -> tuple[csr_matrix, IntArr]:
    rows_present = np.flatnonzero(row_mask)
    remap = np.full(len(fd.y), -1, dtype=np.int64)
    remap[rows_present] = np.arange(len(rows_present))
    seg_sel = row_mask[fd.seg_local_poss]
    matrix = build_fractional_design(
        remap[fd.seg_local_poss[seg_sel]],
        shares[seg_sel],
        fd.seg_off[seg_sel],
        fd.seg_def[seg_sel],
        player_ids,
        len(rows_present),
    )
    return matrix, rows_present


def score_arm(
    dual: DualPanel,
    walk: Mapping[int, DayWalk],
    fd: FoldData,
    prior_fit: PriorFit,
    spec: FTFoldSpec,
    *,
    emit_ratings: bool = False,
    emit_baselines: bool = True,
    config: ImpactConfig | None = None,
) -> ArmResult:
    """Score one arm: train shares fit residuals; score shares predict eval rows."""
    cfg = config or ImpactConfig()
    train_shares = fd.seg_share_train[spec.train_weight]
    score_shares = fd.seg_share_train[spec.score_weight]
    alt_weight = (
        ALT_SCORE_WEIGHT if spec.score_weight == PRIMARY_SCORE_WEIGHT else PRIMARY_SCORE_WEIGHT
    )
    alt_shares = fd.seg_share_train[alt_weight]
    n_fold = len(fd.y)
    # Daily prior predictions per walk day (only days in this fold occur in seg_by_day).
    prior_by_day: dict[int, tuple[FloatArr, FloatArr]] = {}
    for dord, _segs in fd.seg_by_day:
        dw = walk[dord]
        off_all, def_all = prior_predict(prior_fit, dw.features)
        prior_by_day[dord] = (
            np.asarray(off_all, dtype=np.float64),
            np.asarray(def_all, dtype=np.float64),
        )

    def aggregate(shares: FloatArr) -> tuple[FloatArr, FloatArr]:
        off_sum = np.zeros(n_fold, dtype=np.float64)
        def_sum = np.zeros(n_fold, dtype=np.float64)
        for dord, segs in fd.seg_by_day:
            off_all, def_all = prior_by_day[dord]
            oc = shares[segs] * off_all[fd.seg_off_walk_idx[segs]].sum(axis=1)
            dc = shares[segs] * def_all[fd.seg_def_walk_idx[segs]].sum(axis=1)
            np.add.at(off_sum, fd.seg_local_poss[segs], oc)
            np.add.at(def_sum, fd.seg_local_poss[segs], dc)
        return off_sum, def_sum

    train_off_sum, train_def_sum = aggregate(train_shares)
    train_prior_offset = train_off_sum - train_def_sum
    score_off_sum, score_def_sum = aggregate(score_shares)
    score_prior_offset = score_off_sum - score_def_sum
    alt_off_sum, alt_def_sum = aggregate(alt_shares)
    alt_prior_offset = alt_off_sum - alt_def_sum

    luck_cfg = cfg.luck_config()
    eval_weeks = sorted(int(w) for w in np.unique(fd.week[fd.eval_mask]).tolist())
    pred_combined = np.full(n_fold, np.nan, dtype=np.float64)
    pred_prior = np.full(n_fold, np.nan, dtype=np.float64)
    pred_oncourt = np.full(n_fold, np.nan, dtype=np.float64)
    pred_alt = np.full(n_fold, np.nan, dtype=np.float64)
    intercept_res_per_eval = np.full(n_fold, np.nan, dtype=np.float64)
    checkpoints: list[CheckpointRec] = []
    week_to_rec: dict[int, CheckpointRec] = {}
    fit_seconds_total = 0.0
    n_players = len(dual.player_ids)
    cached_static: CheckpointRec | None = None
    static_effects: tuple[float, FloatArr, float, FloatArr] | None = None
    for week_ord in eval_weeks:
        week_rows = np.flatnonzero(fd.eval_mask & (fd.week == week_ord))
        checkpoint_ord = int(np.min(fd.known[week_rows]))
        if spec.cadence == "static" and cached_static is not None:
            rec = cached_static
            assert static_effects is not None
            intercept_res, effects_res, intercept_oc, effects_oc = static_effects
        else:
            fit_t0 = time.perf_counter()
            train_mask = training_row_mask(
                fd.season,
                fd.known,
                residual_start_season=spec.residual_start_season,
                checkpoint_ord=checkpoint_ord,
                window_days=spec.residual_window_days,
            )
            train_rows = np.flatnonzero(train_mask)
            if len(train_rows) == 0:
                raise ValueError(f"{spec.label}: empty training window at week {week_ord}")
            if (
                spec.prior_seasons
                and int(np.min(fd.season[train_rows])) < spec.residual_start_season
            ):
                raise ValueError(f"{spec.label}: checkpoint training overlaps prior-fit seasons")
            design_train, _ = _local_design(fd, train_mask, train_shares, dual.player_ids)
            y_train = fd.y[train_rows]
            offset_train = train_prior_offset[train_rows]
            intercept_res, effects_res = fit_effects(
                design_train, dual.player_ids, y_train - offset_train, luck_cfg
            )
            resid_pred_train = predict_effects(float(intercept_res), effects_res, design_train)
            sigma2 = float(np.mean((y_train - offset_train - resid_pred_train) ** 2))
            if emit_baselines:
                intercept_oc, effects_oc = fit_effects(
                    design_train, dual.player_ids, y_train, luck_cfg
                )
            else:
                intercept_oc, effects_oc = 0.0, np.zeros(2 * n_players, dtype=np.float64)
            intercept_po = float(np.mean(y_train - offset_train))
            off_exp, def_exp = _design_exposures(design_train, n_players)
            diag_off, diag_def = _design_diag(design_train, n_players)
            res_off = np.asarray(effects_res[:n_players], dtype=np.float64)
            res_def = np.asarray(effects_res[n_players:], dtype=np.float64)
            _, _, c_ro, c_rd = recenter_effects(res_off, res_def, off_exp, def_exp)
            denom = LINEUP_SIZE * len(train_rows)
            c_po = float(np.sum(train_off_sum[train_rows]) / denom) if len(train_rows) else 0.0
            c_pd = float(np.sum(train_def_sum[train_rows]) / denom) if len(train_rows) else 0.0
            fit_seconds = time.perf_counter() - fit_t0
            fit_seconds_total += fit_seconds
            rec = CheckpointRec(
                week_ord=int(week_ord),
                checkpoint_ord=int(checkpoint_ord),
                train_n=int(len(train_rows)),
                train_max_known_ord=int(np.max(fd.known[train_rows])) if len(train_rows) else 0,
                intercept_residual=float(intercept_res),
                intercept_oncourt=float(intercept_oc),
                intercept_prioronly=float(intercept_po),
                c_prior_off=float(c_po),
                c_prior_def=float(c_pd),
                c_resid_off=float(c_ro),
                c_resid_def=float(c_rd),
                sigma2=float(sigma2),
                effects_residual=np.asarray(effects_res, dtype=np.float64)
                if emit_ratings
                else None,
                diag_off=np.asarray(diag_off, dtype=np.float64) if emit_ratings else None,
                diag_def=np.asarray(diag_def, dtype=np.float64) if emit_ratings else None,
                exposure_off=np.asarray(off_exp, dtype=np.float64) if emit_ratings else None,
                exposure_def=np.asarray(def_exp, dtype=np.float64) if emit_ratings else None,
                fit_seconds=float(fit_seconds),
            )
            checkpoints.append(rec)
            if spec.cadence == "static":
                cached_static = rec
                static_effects = (
                    float(intercept_res),
                    np.asarray(effects_res, dtype=np.float64),
                    float(intercept_oc),
                    np.asarray(effects_oc, dtype=np.float64),
                )
        week_to_rec[int(week_ord)] = rec
        # Prior-only intercept for static rec reuse: recompute from rec.
        intercept_po_rec = rec.intercept_prioronly
        design_eval_score, _ = _local_design(
            fd, fd.eval_mask & (fd.week == week_ord), score_shares, dual.player_ids
        )
        design_eval_alt, _ = _local_design(
            fd, fd.eval_mask & (fd.week == week_ord), alt_shares, dual.player_ids
        )
        pred_combined[week_rows] = score_prior_offset[week_rows] + predict_effects(
            float(intercept_res), effects_res, design_eval_score
        )
        pred_alt[week_rows] = alt_prior_offset[week_rows] + predict_effects(
            float(intercept_res), effects_res, design_eval_alt
        )
        if emit_baselines:
            pred_oncourt[week_rows] = predict_effects(
                float(intercept_oc), effects_oc, design_eval_score
            )
        pred_prior[week_rows] = intercept_po_rec + score_prior_offset[week_rows]
        intercept_res_per_eval[week_rows] = float(intercept_res)
    for name, arr in (
        ("combined", pred_combined),
        ("prior_only", pred_prior),
        ("combined_alt", pred_alt),
    ):
        if not np.all(np.isfinite(arr[fd.eval_mask])):
            raise ValueError(f"{spec.label}: {name} predictions incomplete on eval rows")
    if emit_baselines and not np.all(np.isfinite(pred_oncourt[fd.eval_mask])):
        raise ValueError(f"{spec.label}: on_court_only predictions incomplete on eval rows")

    ratings: list[ImpactRating] = []
    if emit_ratings:
        train_panel = dual.panel(spec.train_weight)
        player_pos = {int(p): i for i, p in enumerate(dual.player_ids)}
        var_cache: dict[int, tuple[FloatArr, FloatArr]] = {}
        for dord in sorted({int(d) for d in fd.known[fd.eval_rows_local].tolist()}):
            dw = walk[dord]
            rec = week_to_rec[monday_week_ord(dord)]
            assert rec.effects_residual is not None
            off_all, def_all = prior_by_day[dord]
            support = supported_channel_mask(date.fromordinal(dord), None, cfg)
            var_off = prior_feature_variance(prior_fit.off_model, dw.sds, support)
            var_def = prior_feature_variance(prior_fit.def_model, dw.sds, support)
            if rec.week_ord not in var_cache:
                assert rec.diag_off is not None and rec.diag_def is not None
                var_cache[rec.week_ord] = (
                    residual_posterior_variance(rec.diag_off, cfg.offense_ridge, rec.sigma2),
                    residual_posterior_variance(rec.diag_def, cfg.defense_ridge, rec.sigma2),
                )
            var_ro, var_rd = var_cache[rec.week_ord]
            assert rec.exposure_off is not None and rec.exposure_def is not None
            for i, pid in enumerate(dw.needed_ids.tolist()):
                # Rating set is restricted to the prior-evidence universe or
                # players appearing that day (determined at/before the origin).
                # Pure-future players get no rating row (B1 repair; #636
                # forecast-population semantics) and the declared fallback 0
                # wherever a rating is required (e.g. K0 opening snapshots).
                if not (bool(dw.in_universe[i]) or bool(dw.appearing[i])):
                    continue
                pos = player_pos.get(int(pid))
                ro_raw = float(rec.effects_residual[pos]) if pos is not None else 0.0
                rd_raw = float(rec.effects_residual[n_players + pos]) if pos is not None else 0.0
                prior_off_c = float(off_all[i]) - rec.c_prior_off
                prior_def_c = float(def_all[i]) - rec.c_prior_def
                resid_off_c = ro_raw - rec.c_resid_off
                resid_def_c = rd_raw - rec.c_resid_def
                off_v = prior_off_c + resid_off_c
                def_v = prior_def_c + resid_def_c
                if pos is not None:
                    v_off = float(var_ro[pos])
                    v_def = float(var_rd[pos])
                    exp_ro = float(rec.exposure_off[pos])
                    exp_rd = float(rec.exposure_def[pos])
                else:
                    v_off = rec.sigma2 / cfg.offense_ridge
                    v_def = rec.sigma2 / cfg.defense_ridge
                    exp_ro = 0.0
                    exp_rd = 0.0
                sd_off = float(
                    math.sqrt(max(v_off + prior_fit.off_training_mse + float(var_off[i]), 0.0))
                )
                sd_def = float(
                    math.sqrt(max(v_def + prior_fit.def_training_mse + float(var_def[i]), 0.0))
                )
                if int(dw.prior_appearances[i]) == 0:
                    fallback = "cold_no_prior_appearance"
                elif exp_ro <= 0 and exp_rd <= 0:
                    fallback = "no_residual_exposure"
                elif bool(dw.fallback_all_included[i]):
                    fallback = "league_fallback_skills"
                else:
                    fallback = "supported"
                ratings.append(
                    ImpactRating(
                        player_id=str(int(pid)),
                        origin_date=date.fromordinal(dord),
                        season_start_year=int(spec.eval_season),
                        team_id_at_origin=dw.last_team[i] or "",
                        team_source=(
                            "last_prior_appearance_team"
                            if dw.last_team[i]
                            else "none_cold_no_prior_team"
                        ),
                        off_per100=float(off_v),
                        def_per100=float(def_v),
                        net_per100=float(off_v + def_v),
                        prior_off_per100=float(prior_off_c),
                        prior_def_per100=float(prior_def_c),
                        residual_off_per100=float(resid_off_c),
                        residual_def_per100=float(resid_def_c),
                        uncertainty_off_per100=sd_off,
                        uncertainty_def_per100=sd_def,
                        uncertainty_net_per100=float(math.sqrt(sd_off**2 + sd_def**2)),
                        scoring_intercept_per100=float(
                            centered_intercept(
                                rec.intercept_residual,
                                rec.c_prior_off + rec.c_resid_off,
                                rec.c_prior_def + rec.c_resid_def,
                            )
                        ),
                        exposure_off_before_origin=float(
                            train_panel.exposure_before(int(pid), dord, offense=True)
                        ),
                        exposure_def_before_origin=float(
                            train_panel.exposure_before(int(pid), dord, offense=False)
                        ),
                        residual_exposure_off=float(exp_ro),
                        residual_exposure_def=float(exp_rd),
                        prior_appearances=int(dw.prior_appearances[i]),
                        fallback_status=fallback,
                        skills_fallback_any_included=bool(dw.fallback_any_included[i]),
                        in_prior_evidence_universe=bool(dw.in_universe[i]),
                        appearing_on_origin_date=bool(dw.appearing[i]),
                        residual_fit_through=date.fromordinal(
                            int(rec.train_max_known_ord)
                        ).isoformat(),
                        arm_status=str(dw.arm_status),
                    )
                )
    return ArmResult(
        spec=spec,
        eval_y=fd.y[fd.eval_rows_local],
        pred_combined_score=pred_combined[fd.eval_rows_local],
        pred_prior_score=pred_prior[fd.eval_rows_local],
        pred_oncourt_score=pred_oncourt[fd.eval_rows_local],
        pred_combined_alt=pred_alt[fd.eval_rows_local],
        eval_week=fd.week[fd.eval_rows_local],
        eval_game=fd.game[fd.eval_rows_local],
        eval_rows_global=fd.fold_rows_global[fd.eval_rows_local],
        intercept_res_per_eval=intercept_res_per_eval[fd.eval_rows_local],
        prior_offset_score_per_eval=score_prior_offset[fd.eval_rows_local],
        checkpoints=checkpoints,
        ratings=ratings,
        fit_seconds_total=float(fit_seconds_total),
        cold_eval=fd.cold[fd.eval_rows_local],
        traded_eval=fd.traded[fd.eval_rows_local],
        mixed_eval=fd.mixed[fd.eval_rows_local],
        zero_exp_eval=fd.zero_exp[fd.eval_rows_local],
    )


# --- K0 disjoint surrogate --------------------------------------------------------


def k0_targets_dual(
    dual: DualPanel, season: int, *, weights: str = "v1"
) -> tuple[FloatArr, FloatArr, FloatArr, FloatArr]:
    """Season-only zero-prior K0 target (ridges 2000/4000, #28 penalties)."""
    panel = dual.panel(weights)
    mask = panel.regular & (panel.season == season)
    design, rows = _subdesign(panel, mask)
    cfg = LuckConfig(offense_ridge=2000.0, defense_ridge=4000.0)
    _intercept, effects = fit_effects(design, panel.player_ids, panel.y_pp100[rows], cfg)
    n = len(panel.player_ids)
    off_exp, def_exp = _design_exposures(design, n)
    return (
        np.asarray(effects[:n], dtype=np.float64),
        np.asarray(effects[n:], dtype=np.float64),
        off_exp,
        def_exp,
    )


def k0_compare(
    dual: DualPanel,
    opening_off: Mapping[int, float],
    opening_def: Mapping[int, float],
    cand_off: Mapping[int, float],
    cand_def: Mapping[int, float],
    season: int,
    *,
    draws: int = BOOTSTRAP_DRAWS,
    seed: int = BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """Equal-player centered K0 RMSE deltas (candidate ft minus control v1).

    Cohort: >=250 K0 possessions each side under fixed v1 weights. Players
    absent from an opening snapshot get the cold fallback 0 before centering.
    Intervals resample whole players (here one record per player per fold).
    """
    off_t, def_t, exp_o, exp_d = k0_targets_dual(dual, season, weights="v1")
    pos_of = {int(p): i for i, p in enumerate(dual.player_ids)}
    cohort_ids = [
        int(pid)
        for pid in dual.player_ids
        if exp_o[pos_of[int(pid)]] >= SPM_MIN_POSSESSIONS
        and exp_d[pos_of[int(pid)]] >= SPM_MIN_POSSESSIONS
    ]
    if not cohort_ids:
        return {"n_players": 0, "available": False}

    def vals(mp_off: Mapping[int, float], mp_def: Mapping[int, float]) -> tuple[FloatArr, FloatArr]:
        o = np.asarray([float(mp_off.get(pid, 0.0)) for pid in cohort_ids], dtype=np.float64)
        d = np.asarray([float(mp_def.get(pid, 0.0)) for pid in cohort_ids], dtype=np.float64)
        return o - o.mean(), d - d.mean()

    t_off = np.asarray([off_t[pos_of[pid]] for pid in cohort_ids], dtype=np.float64)
    t_def = np.asarray([def_t[pos_of[pid]] for pid in cohort_ids], dtype=np.float64)
    t_off_c = t_off - t_off.mean()
    t_def_c = t_def - t_def.mean()
    ctrl_o, ctrl_d = vals(opening_off, opening_def)
    cand_o, cand_d = vals(cand_off, cand_def)

    def rmse(a: FloatArr, b: FloatArr) -> float:
        return float(np.sqrt(np.mean((a - b) ** 2)))

    def metrics(o_c: FloatArr, d_c: FloatArr) -> dict[str, float]:
        return {
            "offense_rmse": rmse(o_c, t_off_c),
            "defense_rmse": rmse(d_c, t_def_c),
            "total_rmse": rmse(o_c + d_c, t_off_c + t_def_c),
        }

    m_ctrl = metrics(ctrl_o, ctrl_d)
    m_cand = metrics(cand_o, cand_d)
    # Player-cluster bootstrap: one record per player in a single fold.
    sq = {
        "ctrl_total": (ctrl_o + ctrl_d - (t_off_c + t_def_c)) ** 2,
        "cand_total": (cand_o + cand_d - (t_off_c + t_def_c)) ** 2,
        "ctrl_off": (ctrl_o - t_off_c) ** 2,
        "cand_off": (cand_o - t_off_c) ** 2,
        "ctrl_def": (ctrl_d - t_def_c) ** 2,
        "cand_def": (cand_d - t_def_c) ** 2,
    }
    rng = np.random.default_rng(seed)
    n = len(cohort_ids)
    boot_tot = np.empty(draws)
    done = 0
    while done < draws:
        take = min(1000, draws - done)
        picks = rng.multinomial(n, np.full(n, 1.0 / n), size=take)
        rc_tot = np.sqrt((picks @ sq["ctrl_total"]) / n)
        ra_tot = np.sqrt((picks @ sq["cand_total"]) / n)
        boot_tot[done : done + take] = ra_tot - rc_tot
        done += take
    lo, hi = np.percentile(boot_tot, [2.5, 97.5])
    future_ids = [pid for pid in cohort_ids if pid not in opening_off]
    # Genuine future-player subgroup: cohort players absent from the opening
    # snapshot received the declared fallback 0 (pre-centering) in BOTH arms.
    future_mask = np.asarray([pid in set(future_ids) for pid in cohort_ids], dtype=bool)
    if int(np.count_nonzero(future_mask)) >= 1:
        sub_ctrl = rmse((ctrl_o + ctrl_d)[future_mask], (t_off_c + t_def_c)[future_mask])
        sub_cand = rmse((cand_o + cand_d)[future_mask], (t_off_c + t_def_c)[future_mask])
        future_subgroup: dict[str, Any] = {
            "n": int(np.count_nonzero(future_mask)),
            "control_total_rmse": float(sub_ctrl),
            "candidate_total_rmse": float(sub_cand),
            "delta_total_rmse_candidate_minus_control": float(sub_cand - sub_ctrl),
            "treatment": "declared fallback 0 at opening in both arms (no opening rating row)",
        }
    else:
        future_subgroup = {
            "n": 0,
            "control_total_rmse": None,
            "candidate_total_rmse": None,
            "delta_total_rmse_candidate_minus_control": None,
            "treatment": "empty by support: no cohort player was absent from the opening snapshot",
        }
    return {
        "available": True,
        "season": int(season),
        "n_players": int(n),
        "future_player_fallback_players": int(len(future_ids)),
        "future_player_subgroup": future_subgroup,
        "control_v1": m_ctrl,
        "candidate_ftaware": m_cand,
        "delta_total_rmse_candidate_minus_control": float(
            m_cand["total_rmse"] - m_ctrl["total_rmse"]
        ),
        "delta_offense_rmse": float(m_cand["offense_rmse"] - m_ctrl["offense_rmse"]),
        "delta_defense_rmse": float(m_cand["defense_rmse"] - m_ctrl["defense_rmse"]),
        "delta_total_rmse_player_cluster_ci95": [float(lo), float(hi)],
        "target_weights": "v1 (fixed common scoring)",
        "exposure_min_each_side": int(SPM_MIN_POSSESSIONS),
    }


# --- run orchestration -------------------------------------------------------------


@dataclass
class FTConfig:
    bootstrap_draws: int = BOOTSTRAP_DRAWS
    bootstrap_seed: int = BOOTSTRAP_SEED
    include_stress: bool = True
    fixture_dir: Path | None = None
    dev_only_labels: tuple[str, ...] | None = None  # debug subset hook (not for sealed run)


EXPORT_FIELDNAMES: list[str] = [
    "player_id",
    "origin_date",
    "season_start_year",
    "team_id_at_origin",
    "team_source",
    "off_per100",
    "def_per100",
    "net_per100",
    "prior_off_per100",
    "prior_def_per100",
    "residual_off_per100",
    "residual_def_per100",
    "uncertainty_off_per100",
    "uncertainty_def_per100",
    "scoring_intercept_per100",
    "exposure_off_before_origin",
    "exposure_def_before_origin",
    "residual_exposure_off",
    "residual_exposure_def",
    "prior_appearances",
    "fallback_status",
    "in_prior_evidence_universe",
    "appearing_on_origin_date",
    "residual_fit_through",
    "arm_status",
    "fold_label",
    "train_weight",
    "score_weight",
    "channel_mode",
    *[f"skill_{name}" for name in CHANNEL_NAMES],
]


def _fmt(value: float) -> float:
    return round(float(value), 6)


def _slice_delta(y: FloatArr, cand: FloatArr, ctrl: FloatArr, mask: BoolArr) -> dict[str, Any]:
    if int(np.count_nonzero(mask)) == 0:
        return {"n": 0, "delta_mse": None}
    return {
        "n": int(np.count_nonzero(mask)),
        "delta_mse": float(
            np.mean((cand[mask] - y[mask]) ** 2) - np.mean((ctrl[mask] - y[mask]) ** 2)
        ),
        "candidate_mse": float(np.mean((cand[mask] - y[mask]) ** 2)),
        "control_mse": float(np.mean((ctrl[mask] - y[mask]) ** 2)),
    }


def run_evidence(
    data_root: Path,
    v1_split_root: Path,
    ft_split_root: Path,
    output_dir: Path,
    *,
    config: FTConfig | None = None,
) -> dict[str, Any]:
    cfg = config or FTConfig()
    icfg = ImpactConfig(
        bootstrap_draws=int(cfg.bootstrap_draws), bootstrap_seed=int(cfg.bootstrap_seed)
    )
    started = time.perf_counter()
    panel_seasons = tuple(range(2018, 2026))
    dual = load_dual_panel(data_root, v1_split_root, ft_split_root, panel_seasons)
    skills_cfg = SkillsConfig()
    rows, load_info = load_player_games(
        data_root, tuple(range(skills_cfg.history_start_season, 2026))
    )
    ages, age_info = load_ages(data_root)
    panel = dual.panel("v1")
    opening_ord_by_season: dict[int, int] = {}
    for s in panel_seasons:
        mask = panel.regular & (panel.season == s)
        if np.any(mask):
            opening_ord_by_season[s] = int(np.min(panel.known_ord[mask]))
    # Prior targets under both weightings (+ masked variants for 2019/2020).
    targets: dict[str, dict[int, SeasonTargets | None]] = {w: {} for w in TRAIN_WEIGHTS}
    targets_masked: dict[str, dict[int, SeasonTargets | None]] = {w: {} for w in TRAIN_WEIGHTS}
    for w in TRAIN_WEIGHTS:
        for s in (2018, 2019, 2020, 2021, 2022):
            targets[w][s] = fit_season_targets_dual(dual, s, w, masked=False, config=icfg)
            targets_masked[w][s] = fit_season_targets_dual(dual, s, w, masked=True, config=icfg)
    # Opening-day extras (fitted-target membership) are built ONLY for the
    # prior-training seasons 2019/2020, which are never eval days. Eval-season
    # openings (2021+) derive their roster strictly from the origin-time
    # universe/appearing sets — never from that season's fitted targets (B1).
    opening_needed: dict[int, IntArr] = {}
    for s, dord in opening_ord_by_season.items():
        if s not in (2019, 2020):
            continue
        ids: set[int] = set()
        for w in TRAIN_WEIGHTS:
            for src in (targets[w].get(s), targets_masked[w].get(s)):
                if src is None:
                    continue
                for pos, pid in enumerate(dual.player_ids):
                    if src.exposure_off[pos] > 0 or src.exposure_def[pos] > 0:
                        ids.add(int(pid))
        opening_needed[dord] = np.asarray(sorted(ids), dtype=np.int64)
    provider = PastOnlySkillProvider(rows, ages=ages, config=skills_cfg)
    first_day = opening_ord_by_season[2019]
    last_day = int(np.max(dual.known_ord[dual.regular]))
    walk_started = time.perf_counter()
    walk = walk_all_days(
        provider,
        dual,
        first_day_ord=first_day,
        last_day_ord=last_day,
        eval_seasons=(2021, 2022, 2023, 2024, 2025),
        opening_needed=opening_needed,
    )
    walk_seconds = time.perf_counter() - walk_started
    prior_fits_meta = {
        k.isoformat(): {
            "refit_origin": v.refit_origin.isoformat(),
            "eligible_target_games": int(v.eligible_target_games),
            "fixed_init_channels": list(v.fixed_init_channels),
        }
        for k, v in sorted(provider.fits.items())
    }

    def prior_fit_for(spec: FTFoldSpec, *, masked: bool) -> tuple[PriorFit, dict[str, Any]]:
        src_targets = targets_masked if masked else targets
        examples_by_w = examples_from_walk(
            walk, opening_ord_by_season, src_targets, spec.prior_seasons
        )
        examples = examples_by_w[spec.train_weight]
        origin = date(spec.eval_season, 10, 1)
        fit = fit_priors_ftaware(
            examples,
            origin=origin,
            channel_mode=spec.channel_mode,
            allow_retrospective_exclusion=spec.allow_retrospective_exclusion,
            config=icfg,
        )
        meta = {
            "n_examples_total": int(len(examples)),
            "n_off": int(fit.n_off),
            "n_def": int(fit.n_def),
            "seasons_present": sorted({int(e.season) for e in examples}),
            "examples_with_prior_appearances_gt0": int(
                sum(1 for e in examples if e.prior_appearances > 0)
            ),
        }
        return fit, meta

    specs: list[FTFoldSpec] = []
    # Dev primary: same one-season (2019) prior for both folds.
    for ev, lab in ((2021, "dev_2021_22"), (2022, "dev_2022_23")):
        for tw in TRAIN_WEIGHTS:
            specs.append(
                FTFoldSpec(
                    eval_season=ev,
                    prior_seasons=(2019,),
                    residual_start_season=2020,
                    label=f"{lab}_{tw}",
                    train_weight=tw,
                    primary=True,
                )
            )
    # Part 2 (secondary, FT-aware training only, one change at a time).
    specs.append(
        FTFoldSpec(2022, (2019, 2020), 2021, "dev_2022_23_expanded_ft", train_weight="ftaware")
    )
    specs.append(
        FTFoldSpec(
            2022,
            (2019, 2020),
            2021,
            "dev_2022_23_masked_ft",
            train_weight="ftaware",
            masked_prior=True,
        )
    )
    specs.append(
        FTFoldSpec(
            2021,
            (2019,),
            2020,
            "dev_2021_22_maskedshort_ft",
            train_weight="ftaware",
            masked_prior=True,
        )
    )
    for ev, lab in ((2021, "dev_2021_22"), (2022, "dev_2022_23")):
        specs.append(
            FTFoldSpec(
                ev,
                (2019,),
                2020,
                f"{lab}_window730_ft",
                train_weight="ftaware",
                residual_window_days=730,
            )
        )
        specs.append(
            FTFoldSpec(
                ev, (2019,), 2020, f"{lab}_static_ft", train_weight="ftaware", cadence="static"
            )
        )
        specs.append(
            FTFoldSpec(
                ev,
                (2019,),
                2020,
                f"{lab}_frozenexcl_sensitivity_ft",
                train_weight="ftaware",
                channel_mode="frozen_post_cutoff",
                allow_retrospective_exclusion=True,
            )
        )
    if cfg.include_stress:
        for ev, priors, resid, lab in (
            (2023, (2019, 2020), 2021, "gold_2023_24"),
            (2024, (2019, 2020, 2021), 2022, "gold_2024_25"),
            (2025, (2019, 2020, 2021, 2022), 2023, "silver_2025_26"),
        ):
            for tw in TRAIN_WEIGHTS:
                specs.append(
                    FTFoldSpec(
                        ev,
                        priors,
                        resid,
                        f"{lab}_{tw}",
                        train_weight=tw,
                        channel_mode="frozen_post_cutoff",
                        stress=True,
                    )
                )
    if cfg.dev_only_labels is not None:
        keep = set(cfg.dev_only_labels)
        specs = [s for s in specs if s.label in keep]

    fold_data_cache: dict[tuple[int, int], FoldData] = {}
    results: dict[str, ArmResult] = {}
    prior_meta_by_label: dict[str, Any] = {}
    fit_cache: dict[str, PriorFit] = {}

    def fit_for_spec(spec: FTFoldSpec) -> PriorFit:
        key = "|".join(
            [
                spec.train_weight,
                ",".join(str(s) for s in spec.prior_seasons),
                "masked" if spec.masked_prior else "plain",
                spec.channel_mode,
                str(spec.eval_season),
            ]
        )
        if key not in fit_cache:
            fit, meta = prior_fit_for(spec, masked=spec.masked_prior)
            fit_cache[key] = fit
            prior_meta_by_label[spec.label] = meta
        else:
            prior_meta_by_label.setdefault(spec.label, {"cached_fit_key": key})
        return fit_cache[key]

    for spec in specs:
        fd_key = (spec.residual_start_season, spec.eval_season)
        if fd_key not in fold_data_cache:
            fold_data_cache[fd_key] = build_fold_data(
                dual,
                walk,
                residual_start_season=spec.residual_start_season,
                eval_season=spec.eval_season,
            )
        fd = fold_data_cache[fd_key]
        fit = fit_for_spec(spec)
        # Both primary arms emit ratings: the FT-aware export is written from
        # the ftaware arm, and the K0 opening comparison needs both snapshots.
        emit_ratings = spec.primary
        emit_baselines = spec.primary or spec.stress
        results[spec.label] = score_arm(
            dual,
            walk,
            fd,
            fit,
            spec,
            emit_ratings=emit_ratings,
            emit_baselines=emit_baselines,
            config=icfg,
        )

    def primary_contrast(res_cand: ArmResult, res_ctrl: ArmResult) -> dict[str, Any]:
        y = res_cand.eval_y
        cand = res_cand.pred_combined_score
        ctrl = res_ctrl.pred_combined_score
        week_boot = week_delta_mse_bootstrap(
            y,
            cand,
            ctrl,
            res_cand.eval_week,
            draws=int(cfg.bootstrap_draws),
            seed=int(cfg.bootstrap_seed),
        )
        game_boot = week_delta_mse_bootstrap(
            y,
            cand,
            ctrl,
            res_cand.eval_game,
            draws=int(cfg.bootstrap_draws),
            seed=int(cfg.bootstrap_seed),
        )
        paired = paired_contrast(
            y,
            cand,
            ctrl,
            res_cand.eval_week,
            game_codes=res_cand.eval_game,
            draws=int(cfg.bootstrap_draws),
            seed=int(cfg.bootstrap_seed),
        )
        return {
            "week_bootstrap": week_boot,
            "whole_game_bootstrap": game_boot,
            "paired": paired,
            "candidate_mse": float(np.mean((cand - y) ** 2)),
            "control_mse": float(np.mean((ctrl - y) ** 2)),
            "candidate_metrics": arm_metrics(y, cand),
            "control_metrics": arm_metrics(y, ctrl),
        }

    fold_blocks: dict[str, Any] = {}
    primary_pvals: dict[str, float] = {}
    pooled_cand: list[FloatArr] = []
    pooled_ctrl: list[FloatArr] = []
    pooled_y: list[FloatArr] = []
    pooled_week: list[IntArr] = []
    pooled_game: list[IntArr] = []
    for ev, lab in ((2021, "dev_2021_22"), (2022, "dev_2022_23")):
        cand_label = f"{lab}_ftaware"
        ctrl_label = f"{lab}_v1"
        if cand_label not in results or ctrl_label not in results:
            fold_blocks[lab] = {"available": False}
            continue
        cand = results[cand_label]
        ctrl = results[ctrl_label]
        if not np.array_equal(cand.eval_rows_global, ctrl.eval_rows_global):
            raise ValueError(f"{lab}: paired eval keys differ between arms")
        con = primary_contrast(cand, ctrl)
        primary_pvals[lab] = float(con["week_bootstrap"]["p_two_sided"])
        pooled_cand.append(cand.pred_combined_score)
        pooled_ctrl.append(ctrl.pred_combined_score)
        pooled_y.append(cand.eval_y)
        pooled_week.append(cand.eval_week)
        pooled_game.append(cand.eval_game)
        alt_contrast_cand = week_delta_mse_bootstrap(
            cand.eval_y,
            cand.pred_combined_alt,
            cand.pred_combined_score,
            cand.eval_week,
            draws=int(cfg.bootstrap_draws),
            seed=int(cfg.bootstrap_seed),
        )
        # First-4-weeks safety slice.
        uniq_weeks = np.sort(np.unique(cand.eval_week))
        first4 = np.isin(cand.eval_week, uniq_weeks[:4])
        slices = {
            "cold_possessions": _slice_delta(
                cand.eval_y, cand.pred_combined_score, ctrl.pred_combined_score, cand.cold_eval
            ),
            "traded_possessions": _slice_delta(
                cand.eval_y, cand.pred_combined_score, ctrl.pred_combined_score, cand.traded_eval
            ),
            "mixed_possessions": _slice_delta(
                cand.eval_y, cand.pred_combined_score, ctrl.pred_combined_score, cand.mixed_eval
            ),
            "zero_exposure_segment_possessions": _slice_delta(
                cand.eval_y, cand.pred_combined_score, ctrl.pred_combined_score, cand.zero_exp_eval
            ),
            "season_opening_first4_weeks": _slice_delta(
                cand.eval_y, cand.pred_combined_score, ctrl.pred_combined_score, first4
            ),
        }
        fold_blocks[lab] = {
            "available": True,
            "eval_season": int(ev),
            "n": int(len(cand.eval_y)),
            "weeks": int(len(uniq_weeks)),
            "coverage_paired": 1.0,
            "primary_ftaware_minus_v1": con,
            "alternate_scoring_ftaware_arm_alt_minus_primary": alt_contrast_cand,
            "prior_only_metrics_ft": arm_metrics(cand.eval_y, cand.pred_prior_score),
            "on_court_only_metrics_ft": arm_metrics(cand.eval_y, cand.pred_oncourt_score),
            "prior_only_metrics_v1": arm_metrics(ctrl.eval_y, ctrl.pred_prior_score),
            "on_court_only_metrics_v1": arm_metrics(ctrl.eval_y, ctrl.pred_oncourt_score),
            "safety_slices": slices,
            "cold_share": float(np.mean(cand.cold_eval)) if len(cand.cold_eval) else 0.0,
            "traded_share": float(np.mean(cand.traded_eval)) if len(cand.traded_eval) else 0.0,
            "mixed_share": float(np.mean(cand.mixed_eval)) if len(cand.mixed_eval) else 0.0,
            "fit_seconds_ft": float(cand.fit_seconds_total),
            "fit_seconds_v1": float(ctrl.fit_seconds_total),
            "checkpoints_ft": [
                {
                    "week_monday": date.fromordinal(c.week_ord).isoformat(),
                    "checkpoint_date": date.fromordinal(c.checkpoint_ord).isoformat(),
                    "train_n": int(c.train_n),
                    "train_max_known_day": date.fromordinal(c.train_max_known_ord).isoformat(),
                    "fit_seconds": float(c.fit_seconds),
                }
                for c in cand.checkpoints
            ],
        }
    pooled_block: dict[str, Any] = {"available": False}
    if pooled_y:
        y_p = np.concatenate(pooled_y)
        cand_p = np.concatenate(pooled_cand)
        ctrl_p = np.concatenate(pooled_ctrl)
        week_p = np.concatenate(pooled_week)
        game_p = np.concatenate(pooled_game)
        pooled_week_boot = week_delta_mse_bootstrap(
            y_p,
            cand_p,
            ctrl_p,
            week_p,
            draws=int(cfg.bootstrap_draws),
            seed=int(cfg.bootstrap_seed),
        )
        primary_pvals["dev_pooled"] = float(pooled_week_boot["p_two_sided"])
        pooled_game_boot = week_delta_mse_bootstrap(
            y_p,
            cand_p,
            ctrl_p,
            game_p,
            draws=int(cfg.bootstrap_draws),
            seed=int(cfg.bootstrap_seed),
        )
        pooled_block = {
            "available": True,
            "week_bootstrap": pooled_week_boot,
            "whole_game_bootstrap": pooled_game_boot,
            "candidate_mse": float(np.mean((cand_p - y_p) ** 2)),
            "control_mse": float(np.mean((ctrl_p - y_p) ** 2)),
            "n": int(len(y_p)),
        }
    holm = holm_adjust(primary_pvals) if primary_pvals else {}

    # Part-2 secondary contrasts (unadjusted, diagnostic).
    part2: dict[str, Any] = {}
    part2_map = {
        "dev_2022_23_expanded_ft": "dev_2022_23_ftaware",
        "dev_2022_23_masked_ft": "dev_2022_23_ftaware",
        "dev_2021_22_maskedshort_ft": "dev_2021_22_ftaware",
        "dev_2021_22_window730_ft": "dev_2021_22_ftaware",
        "dev_2022_23_window730_ft": "dev_2022_23_ftaware",
        "dev_2021_22_static_ft": "dev_2021_22_ftaware",
        "dev_2022_23_static_ft": "dev_2022_23_ftaware",
        "dev_2021_22_frozenexcl_sensitivity_ft": "dev_2021_22_ftaware",
        "dev_2022_23_frozenexcl_sensitivity_ft": "dev_2022_23_ftaware",
    }
    for label, base_label in part2_map.items():
        if label not in results or base_label not in results:
            continue
        r = results[label]
        b = results[base_label]
        if not np.array_equal(r.eval_rows_global, b.eval_rows_global):
            # Expanded/masked 2022 arms share eval keys by construction; guard anyway.
            part2[label] = {"available": False, "reason": "eval keys differ from base arm"}
            continue
        part2[label] = {
            "available": True,
            "vs_base": base_label,
            "week_bootstrap": week_delta_mse_bootstrap(
                r.eval_y,
                r.pred_combined_score,
                b.pred_combined_score,
                r.eval_week,
                draws=int(cfg.bootstrap_draws),
                seed=int(cfg.bootstrap_seed),
            ),
            "candidate_mse": float(np.mean((r.pred_combined_score - r.eval_y) ** 2)),
            "base_mse": float(np.mean((b.pred_combined_score - b.eval_y) ** 2)),
            "fit_seconds": float(r.fit_seconds_total),
        }

    # K0 surrogate (dev folds, opening ratings vs season-only v1-weight target).
    k0_blocks: dict[str, Any] = {}
    for ev, lab in ((2021, "dev_2021_22"), (2022, "dev_2022_23")):
        cand_label = f"{lab}_ftaware"
        ctrl_label = f"{lab}_v1"
        if cand_label not in results or ctrl_label not in results:
            continue
        k0_blocks[lab] = k0_via_walk(dual, walk, results, lab, ev, icfg, cfg)

    # Stress folds + ten-arm grading.
    stress_blocks: dict[str, Any] = {}
    fixture_info: dict[str, Any] = {"available": False}
    if cfg.include_stress:
        for ev, lab in ((2023, "gold_2023_24"), (2024, "gold_2024_25"), (2025, "silver_2025_26")):
            cand_label = f"{lab}_ftaware"
            ctrl_label = f"{lab}_v1"
            if cand_label not in results or ctrl_label not in results:
                stress_blocks[lab] = {"available": False}
                continue
            cand = results[cand_label]
            ctrl = results[ctrl_label]
            block: dict[str, Any] = {
                "available": True,
                "eval_season": int(ev),
                "exposure_status": "post_selection_stress_only_exposed",
                "primary_ftaware_minus_v1": primary_contrast(cand, ctrl),
                "candidate_mse_ft": float(np.mean((cand.pred_combined_score - cand.eval_y) ** 2)),
                "control_mse_v1": float(np.mean((ctrl.pred_combined_score - ctrl.eval_y) ** 2)),
            }
            stress_blocks[lab] = block
        if cfg.fixture_dir is not None:
            fixture_info = grade_stress_ten_arm(dual, results, cfg.fixture_dir, cfg, stress_blocks)

    # STEP-0 validation vs #636 corrected Gold 2023-24.
    step0: dict[str, Any] = {
        "published_628_full_archive": {
            "segments": PUBLISHED_628_SEGMENTS,
            "changed_weight_segments": PUBLISHED_628_CHANGED_SEGMENTS,
            "changed_share": PUBLISHED_628_CHANGED_SHARE,
            "source": "docs/research/stint-split-ftaware-results.md (#628)",
        },
        "recomputed_loaded_subset_2018_2025": dual.dual_audit,
        "baseline_548_v1_gold23_combined_mse": BASELINE_548_V1_GOLD23_COMBINED_MSE,
        "baseline_636_corrected_gold23_combined_mse": BASELINE_636_CORRECTED_GOLD23_COMBINED_MSE,
    }
    if "gold_2023_24_v1" in results:
        mse23 = float(
            np.mean(
                (results["gold_2023_24_v1"].pred_combined_score - results["gold_2023_24_v1"].eval_y)
                ** 2
            )
        )
        step0["stress_gold23_v1train_combined_mse"] = mse23
        step0["delta_vs_636_corrected"] = float(mse23 - BASELINE_636_CORRECTED_GOLD23_COMBINED_MSE)
        step0["delta_vs_548_v1"] = float(mse23 - BASELINE_548_V1_GOLD23_COMBINED_MSE)
        step0["validation_tolerance"] = 0.05
        step0["validation_pass_within_tolerance"] = bool(
            abs(mse23 - BASELINE_636_CORRECTED_GOLD23_COMBINED_MSE) <= 0.05
        )
    # Context-head admissibility (frozen #607 head fit-through 2023-04-09).
    try:
        from bil.evaluation.m12_reference import context_head

        head, payload = context_head()
        step0["context_head_fit_through"] = head.fit_through.isoformat()
        step0["context_head_regular_possessions"] = int(payload["regular_possessions"])
        dev_admissible = True
        for origin in (date(2021, 10, 19), date(2022, 10, 18)):
            try:
                require_context_admissible(head.fit_through, origin)
            except ValueError:
                dev_admissible = False
        step0["frozen_context_head_admissible_at_dev_origins"] = bool(dev_admissible)
        step0["context_note"] = (
            "Frozen #607 head is inadmissible at dev origins (fit window includes "
            "fold seasons); dev primary is context-free matched. Context-matched "
            "grading is stress-only."
        )
    except Exception as exc:  # pragma: no cover - fixture freeze present in repo
        step0["context_head_error"] = str(exc)

    # Disrupted-season exclusions disclosure.
    _rem21, info21 = prior_seasons_after_disrupted_exclusion((2019,))
    _rem22, info22 = prior_seasons_after_disrupted_exclusion((2019, 2020))
    disrupted_block = {
        "season_level_exclusion_dev2021_pool2019": info21,
        "season_level_exclusion_expanded_pool2019_2020": info22,
        "note": (
            "Whole-season exclusion of disrupted seasons leaves no prior training "
            "data for the short prior; the masked arm instead excludes possessions "
            "on/after the 2020-07-30 restart within 2019-20."
        ),
    }
    # 2018 expanded-history eligibility (analytic; the mega-walk starts at the
    # 2019 opening, so count strictly-earlier appearances from the loaded rows).
    opening_ord_2018 = int(opening_ord_by_season[2018])
    players_with_prior_row_before_2018_opening = {
        str(r.player_id)
        for r in rows
        if r.game_date.toordinal() < opening_ord_2018
        and r.effective_observed_date.toordinal() < opening_ord_2018
    }
    tgt18_ft = targets["ftaware"].get(2018)
    ids_2018 = (
        [
            int(pid)
            for pos, pid in enumerate(dual.player_ids)
            if tgt18_ft.exposure_off[pos] > 0 or tgt18_ft.exposure_def[pos] > 0
        ]
        if tgt18_ft is not None
        else []
    )
    expanded_2018_info = {
        "season": 2018,
        "examples_total": int(len(ids_2018)),
        "examples_prior_appearances_gt0": int(
            sum(1 for pid in ids_2018 if str(pid) in players_with_prior_row_before_2018_opening)
        ),
        "eligible_for_prior_fit_ge250_and_prior_gt0_ft": int(
            sum(
                1
                for pos, pid in enumerate(dual.player_ids)
                if tgt18_ft is not None
                and str(pid) in players_with_prior_row_before_2018_opening
                and tgt18_ft.exposure_off[pos] >= icfg.prior_min_possessions
            )
        ),
        "note": (
            "Skill history starts in 2018-19, so 2018 prior examples are all cold "
            "and cannot train a prior; expanded-history arm is therefore run only "
            "where it adds eligible seasons (2022 fold: 2020 labels)."
        ),
    }

    # Verdict (roadmap decision rules, dev primary only).
    verdict_reasons: list[str] = []
    supported = True
    for lab in ("dev_2021_22", "dev_2022_23"):
        blk = fold_blocks.get(lab, {})
        if not blk.get("available"):
            supported = False
            verdict_reasons.append(f"{lab} fold unavailable")
            continue
        con = blk["primary_ftaware_minus_v1"]
        if not (
            con["week_bootstrap"]["delta_mse"] is not None
            and con["week_bootstrap"]["delta_mse"] < 0
        ):
            supported = False
            verdict_reasons.append(f"{lab} primary delta_mse not negative")
        if not (
            con["paired"]["delta_level_free_mse"] is not None
            and con["paired"]["delta_level_free_mse"] < 0
        ):
            supported = False
            verdict_reasons.append(f"{lab} level-free delta not negative")
        for sname, sblk in blk.get("safety_slices", {}).items():
            if sblk.get("delta_mse") is None or not sblk.get("control_mse"):
                continue
            rel = float(sblk["delta_mse"]) / float(sblk["control_mse"])
            if rel > 0.02 and int(sblk["n"]) >= 100:
                supported = False
                verdict_reasons.append(f"{lab} safety slice {sname} harm {rel:.3%} > 2%")
    if pooled_block.get("available"):
        ci = pooled_block["week_bootstrap"]["ci95"]
        if not (ci and ci[1] < 0):
            supported = False
            verdict_reasons.append("pooled week CI upper bound not below zero")
        if holm.get("dev_pooled", 1.0) >= 0.05:
            supported = False
            verdict_reasons.append("pooled Holm-adjusted p >= 0.05")
    else:
        supported = False
        verdict_reasons.append("pooled primary unavailable")
    if step0.get("validation_pass_within_tolerance") is False:
        supported = False
        verdict_reasons.append("STEP-0 Gold23 validation outside tolerance; diagnostic only")
    verdict = {
        "supported": bool(supported),
        "label": (
            "ftaware_training_weights_supported_on_dev_evidence"
            if supported
            else "ftaware_training_weights_not_supported_retain_v1_weights"
        ),
        "reasons": verdict_reasons,
        "holm_primary_family": holm,
        "basis": "dev folds 2021-22/2022-23 only; Gold/Silver stress excluded from verdict",
    }

    # Export (FT-aware primary dev ratings + skill features), exclusive-create.
    output_dir.mkdir(parents=True, exist_ok=False)
    export_path = output_dir / "impact-ftaware-export-2026-12-13.csv"
    # Feature lookup from walk.
    feat_lookup: dict[tuple[int, int], FloatArr] = {}
    for dord, dw in walk.items():
        for i, pid in enumerate(dw.needed_ids.tolist()):
            feat_lookup[(dord, int(pid))] = dw.features[i]
    export_rows = 0
    with export_path.open("x", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=EXPORT_FIELDNAMES)
        writer.writeheader()
        for lab in ("dev_2021_22", "dev_2022_23"):
            res = results.get(f"{lab}_ftaware")
            if res is None:
                continue
            for rating in res.ratings:
                # Fail closed (B1): no pure-future player may reach the export.
                if not (rating.in_prior_evidence_universe or rating.appearing_on_origin_date):
                    raise AssertionError(
                        "export rating row is neither prior-evidence nor appearing: "
                        f"player {rating.player_id} at {rating.origin_date}"
                    )
                feats = feat_lookup.get((rating.origin_date.toordinal(), int(rating.player_id)))
                row: dict[str, Any] = {
                    "player_id": rating.player_id,
                    "origin_date": rating.origin_date.isoformat(),
                    "season_start_year": rating.season_start_year,
                    "team_id_at_origin": rating.team_id_at_origin,
                    "team_source": rating.team_source,
                    "off_per100": _fmt(rating.off_per100),
                    "def_per100": _fmt(rating.def_per100),
                    "net_per100": _fmt(rating.net_per100),
                    "prior_off_per100": _fmt(rating.prior_off_per100),
                    "prior_def_per100": _fmt(rating.prior_def_per100),
                    "residual_off_per100": _fmt(rating.residual_off_per100),
                    "residual_def_per100": _fmt(rating.residual_def_per100),
                    "uncertainty_off_per100": _fmt(rating.uncertainty_off_per100),
                    "uncertainty_def_per100": _fmt(rating.uncertainty_def_per100),
                    "scoring_intercept_per100": _fmt(rating.scoring_intercept_per100),
                    "exposure_off_before_origin": _fmt(rating.exposure_off_before_origin),
                    "exposure_def_before_origin": _fmt(rating.exposure_def_before_origin),
                    "residual_exposure_off": _fmt(rating.residual_exposure_off),
                    "residual_exposure_def": _fmt(rating.residual_exposure_def),
                    "prior_appearances": rating.prior_appearances,
                    "fallback_status": rating.fallback_status,
                    "in_prior_evidence_universe": rating.in_prior_evidence_universe,
                    "appearing_on_origin_date": rating.appearing_on_origin_date,
                    "residual_fit_through": rating.residual_fit_through,
                    "arm_status": rating.arm_status,
                    "fold_label": lab,
                    "train_weight": "ftaware",
                    "score_weight": PRIMARY_SCORE_WEIGHT,
                    "channel_mode": "past_only_all",
                }
                for j, name in enumerate(CHANNEL_NAMES):
                    v = None if feats is None else float(feats[j])
                    row[f"skill_{name}"] = "" if v is None or not math.isfinite(v) else _fmt(v)
                writer.writerow(row)
                export_rows += 1
    export_sha = _sha256_file(export_path)

    summary: dict[str, Any] = {
        "version": VERSION,
        "module": "bil.models.m12_impact_ftaware",
        "module_sha256": _sha256_file(Path(__file__)),
        "evidence_label": EVIDENCE_LABEL,
        "question": (
            "Do corrected stopped-clock (FT-aware) exposures improve player-impact "
            "estimates on later possessions vs original weights, holding the #636 "
            "past-only fit fixed?"
        ),
        "config": {
            "bootstrap_draws": int(cfg.bootstrap_draws),
            "bootstrap_seed": int(cfg.bootstrap_seed),
            "primary_score_weight": PRIMARY_SCORE_WEIGHT,
            "alternate_score_weight": ALT_SCORE_WEIGHT,
            "dev_cutoff": DEV_CUTOFF.isoformat(),
            "cadence": "season_opening_july1 (#636 refit)",
            "target": "raw actual points (#547 verdict), pp100",
            "holm_family": "primary ftaware-minus-v1 ΔMSE: dev_2021_22, dev_2022_23, dev_pooled",
            "part2_confound_notes": {
                "dev_2021_22_maskedshort_ft": (
                    "CLEAN one-change comparison vs dev_2021_22_ftaware: restart "
                    "mask on the same 2019-short prior and same 2020 residual start."
                ),
                "dev_2022_23_masked_ft": (
                    "TWO-change diagnostic (not a clean one-change test): the "
                    "restart mask also removes the entire 2020-21 target season "
                    "(seasons_present=[2019]) AND the residual start moves "
                    "2020->2021 for disjointness; its delta mixes masking with "
                    "losing a residual-training season."
                ),
                "dev_2022_23_expanded_ft": (
                    "TWO-change diagnostic: prior expansion to (2019,2020) "
                    "requires the residual start to move 2020->2021 "
                    "(disjointness), so its delta mixes expanded prior labels "
                    "with one fewer residual-training season."
                ),
            },
            "context_223_status": (
                "#223 rolling offset NOT built (no score-state columns in the "
                "possession panel; building it would require fabricating inputs "
                "or rebuilding the #223 panel, out of scope). #220 730-day "
                "baseline retained as the window730 arm. Downstream must not "
                "assume a #223 offset is present in these ratings."
            ),
        },
        "step0_reproduction": step0,
        "inputs": {
            "player_games": load_info,
            "ages": age_info,
            "panel_seasons": dual.season_audits,
        },
        "pastonly_fits": prior_fits_meta,
        "walk_seconds": round(float(walk_seconds), 3),
        "prior_fit_meta_by_label": prior_meta_by_label,
        "dev_folds": fold_blocks,
        "dev_pooled": pooled_block,
        "holm_primary": holm,
        "part2_secondary_unadjusted": part2,
        "k0_surrogate": k0_blocks,
        "stress_post_selection": stress_blocks,
        "ten_arm_stress": fixture_info,
        "disrupted_season_exclusion": disrupted_block,
        "expanded_2018_eligibility": expanded_2018_info,
        "verdict": verdict,
        "export": {
            "path": "impact-ftaware-export-2026-12-13.csv",
            "rows": int(export_rows),
            "sha256": export_sha,
            "fieldnames": EXPORT_FIELDNAMES,
            "note": "FT-aware primary dev ratings (2021-22 + 2022-23) with skill features at origin.",
        },
        "runtime_seconds": round(float(time.perf_counter() - started), 3),
    }
    try:
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        summary["peak_memory_bytes"] = int(peak if sys.platform == "darwin" else peak * 1024)
    except (ValueError, OSError):
        summary["peak_memory_bytes"] = None
    evidence_path = output_dir / "evidence.json"
    with evidence_path.open("x", encoding="utf-8") as handle:
        json.dump(summary, handle, indent=2, sort_keys=True)
        handle.write("\n")
    summary["evidence_path"] = str(evidence_path)
    summary["export_path"] = str(export_path)
    return summary


FIRST_APPEARANCE_SENTINEL = 10**9


def count_first_appearance_after_opening(first_day_by_pos: IntArr, opening_ord: int) -> int:
    """Players who appeared in-season with first appearance after opening.

    Sentinel entries (never appeared in the eval season) are excluded: the
    definition counts only players WITH a regular appearance in the season.
    """
    first = np.asarray(first_day_by_pos, dtype=np.int64)
    return int(np.count_nonzero((first < FIRST_APPEARANCE_SENTINEL) & (first > opening_ord)))


def k0_via_walk(
    dual: DualPanel,
    walk: Mapping[int, DayWalk],
    results: Mapping[str, ArmResult],
    fold_label: str,
    eval_season: int,
    icfg: ImpactConfig,
    cfg: FTConfig,
) -> dict[str, Any]:
    """Season-opening K0: both arms' opening-day ratings vs the K0 target.

    Both primary arms emit ratings, so the candidate-vs-control opening
    comparison is direct. Players absent at the opening fall back to 0 in
    ``k0_compare`` (future-player subgroup counted there).
    """
    _ = walk, icfg
    cand = results.get(f"{fold_label}_ftaware")
    ctrl = results.get(f"{fold_label}_v1")
    if cand is None or ctrl is None or not cand.ratings or not ctrl.ratings:
        return {"available": False, "reason": "primary arm ratings missing"}
    opening_date = min(r.origin_date for r in cand.ratings)
    cand_off = {
        int(r.player_id): float(r.off_per100) for r in cand.ratings if r.origin_date == opening_date
    }
    cand_def = {
        int(r.player_id): float(r.def_per100) for r in cand.ratings if r.origin_date == opening_date
    }
    ctrl_off = {
        int(r.player_id): float(r.off_per100) for r in ctrl.ratings if r.origin_date == opening_date
    }
    ctrl_def = {
        int(r.player_id): float(r.def_per100) for r in ctrl.ratings if r.origin_date == opening_date
    }
    block = k0_compare(
        dual,
        ctrl_off,
        ctrl_def,
        cand_off,
        cand_def,
        eval_season,
        draws=int(cfg.bootstrap_draws),
        seed=int(cfg.bootstrap_seed),
    )
    # Broader future-appearance count (not support-restricted): distinct
    # players whose first regular appearance in the eval season is after the
    # opening day. They have no opening rating (declared fallback 0 in K0)
    # and enter the rating export only from their first appearance day.
    opening_ord = opening_date.toordinal()
    eval_mask = dual.regular & (dual.season == eval_season)
    seg_sel = eval_mask[dual.seg_possession]
    first_day_by_pos = np.full(len(dual.player_ids), FIRST_APPEARANCE_SENTINEL, dtype=np.int64)
    if np.any(seg_sel):
        seg_day = dual.known_ord[dual.seg_possession[seg_sel]]
        players_arr = np.asarray(dual.player_ids, dtype=np.int64)
        off_pos = np.searchsorted(players_arr, dual.seg_offense[seg_sel].ravel())
        def_pos = np.searchsorted(players_arr, dual.seg_defense[seg_sel].ravel())
        np.minimum.at(first_day_by_pos, off_pos, np.repeat(seg_day, LINEUP_SIZE))
        np.minimum.at(first_day_by_pos, def_pos, np.repeat(seg_day, LINEUP_SIZE))
    future_after_opening = count_first_appearance_after_opening(first_day_by_pos, opening_ord)
    block["future_first_appearance_in_eval_season"] = {
        "count": future_after_opening,
        "definition": (
            "distinct players with a regular appearance in the eval season "
            "whose first such appearance is after the opening day"
        ),
        "opening_day": opening_date.isoformat(),
        "treatment": (
            "no opening-day rating row; declared fallback 0 in the K0 opening "
            "snapshot; export rows begin at first appearance (appearing flag)"
        ),
    }
    return block


def grade_stress_ten_arm(
    dual: DualPanel,
    results: Mapping[str, ArmResult],
    fixture_dir: Path,
    cfg: FTConfig,
    stress_blocks: dict[str, Any],
) -> dict[str, Any]:
    """Context-matched ten-arm grading on shared keys (stress folds only)."""
    from bil.evaluation.m12_reference import context_head, read_fixture

    # Fail closed: the frozen context head must predate every graded origin.
    head, _payload = context_head()
    require_context_admissible(head.fit_through, date(2023, 10, 1))
    fixture = read_fixture(fixture_dir)
    poss = fixture.possessions
    info: dict[str, Any] = {
        "available": True,
        "fixture_dir": str(fixture_dir),
        "definition": (
            "bil_context_matched = fixture matched_hca + (bil combined - intercept_res); "
            "ten_arm = fixture ensemble_all verbatim (#607 construction)"
        ),
    }
    for ev, lab in ((2023, "gold_2023_24"), (2024, "gold_2024_25"), (2025, "silver_2025_26")):
        res = results.get(f"{lab}_ftaware")
        blk = stress_blocks.get(lab, {})
        if res is None:
            blk["ten_arm"] = {"available": False}
            continue
        if res.checkpoints:
            require_context_admissible(
                head.fit_through,
                date.fromordinal(min(c.checkpoint_ord for c in res.checkpoints)),
            )
        fmask = (poss["season"] == ev) & (~poss["playoff"])
        f_game = poss["game_id"][fmask]
        f_seq = poss["possession_seq"][fmask]
        f_idx = {
            (int(g), int(s)): i
            for i, (g, s) in enumerate(zip(f_game.tolist(), f_seq.tolist(), strict=True))
        }
        # Map fixture row positions (within fmask arrays) back: keep arrays sliced.
        ens = poss["ensemble_all"][fmask]
        hca = poss["matched_hca"][fmask]
        fy = poss["y"][fmask]
        ours_game = dual.game_code[res.eval_rows_global]
        ours_seq = dual.possession_seq[res.eval_rows_global]
        common_local: list[int] = []
        common_fix: list[int] = []
        for li, (g, s) in enumerate(zip(ours_game.tolist(), ours_seq.tolist(), strict=True)):
            fi = f_idx.get((int(g), int(s)))
            if fi is not None:
                common_local.append(li)
                common_fix.append(fi)
        common_local_arr = np.asarray(common_local, dtype=np.int64)
        common_fix_arr = np.asarray(common_fix, dtype=np.int64)
        y_ours = res.eval_y[common_local_arr]
        y_fix = fy[common_fix_arr]
        mismatch = np.abs(y_ours - y_fix) > 1e-6
        mismatch_rate = float(np.mean(mismatch)) if len(mismatch) else 0.0
        keep = ~mismatch
        idx_local = common_local_arr[keep]
        idx_fix = common_fix_arr[keep]
        bil = res.pred_combined_score[idx_local]
        bil_ctx = hca[idx_fix] + (bil - res.intercept_res_per_eval[idx_local])
        ten = ens[idx_fix]
        y_c = res.eval_y[idx_local]
        wb = week_delta_mse_bootstrap(
            y_c,
            bil_ctx,
            ten,
            res.eval_week[idx_local],
            draws=int(cfg.bootstrap_draws),
            seed=int(cfg.bootstrap_seed),
        )
        blk["ten_arm"] = {
            "available": True,
            "common_keys": int(len(common_local_arr)),
            "y_mismatch_excluded": int(np.count_nonzero(mismatch)),
            "y_mismatch_rate": mismatch_rate,
            "scored_keys": int(len(idx_local)),
            "bil_context_matched_mse": float(np.mean((bil_ctx - y_c) ** 2)),
            "ten_arm_mse": float(np.mean((ten - y_c) ** 2)),
            "context_matched_minus_tenarm_week_bootstrap": wb,
            "note": "post-selection stress only; unadjusted; ten-arm side is dev-tuned diagnostic per #637",
        }
        stress_blocks[lab] = blk
    info["folds"] = {k: v.get("ten_arm", {}) for k, v in stress_blocks.items()}
    return info


def _require_outside_repo(path: Path) -> None:
    resolved = path.resolve()
    roots: list[Path] = []
    try:
        roots.append(Path(__file__).resolve().parents[3])
    except (IndexError, OSError):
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


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--split-root", type=Path, required=True, help="v1-reviewed split root")
    parser.add_argument("--ftaware-root", type=Path, required=True, help="FT-aware v1.1 split root")
    parser.add_argument("--fixture", type=Path, default=None, help="optional #536 fixture dir")
    parser.add_argument(
        "--output-dir",
        type=Path,
        required=True,
        help="evidence output directory (must not exist; outside repo)",
    )
    parser.add_argument("--bootstrap-draws", type=int, default=BOOTSTRAP_DRAWS)
    args = parser.parse_args(argv)
    output_dir: Path = args.output_dir.resolve()
    _require_outside_repo(output_dir)
    if output_dir.exists():
        raise FileExistsError(f"refusing to overwrite output directory {output_dir}")
    summary = run_evidence(
        args.data_root.resolve(),
        args.split_root.resolve(),
        args.ftaware_root.resolve(),
        output_dir,
        config=FTConfig(
            bootstrap_draws=int(args.bootstrap_draws),
            fixture_dir=args.fixture.resolve() if args.fixture else None,
        ),
    )
    print(
        json.dumps(
            {
                "version": summary["version"],
                "verdict": summary["verdict"]["label"],
                "runtime_seconds": summary["runtime_seconds"],
                "output_dir": str(output_dir),
                "export_sha256": summary["export"]["sha256"],
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
