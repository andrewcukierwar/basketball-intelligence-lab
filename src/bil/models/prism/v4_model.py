"""PRISM v4 (#1067): Offseason-safe, native-feed, dual-horizon unified player impact model.

Addresses all five root causes identified in the PRISM v3 forensic autopsy (see
``docs/research/prism-v4-plan.md``), while keeping 100% outcome-based training (zero EPM ratings
or Vegas/market lines used as labels or features per ADR-0084, ADR-0148, ADR-0149):

1. **Offseason-safe game-count minutes clocks (``minutes_g10``, ``minutes_g40``, ``minutes_g150``)**
   and **260-day active-pool centering**: eliminates v3's Opening-Day collapse (``mp_sd = 0.98``,
   ``O_center = -2.23``, ``O_sd = 1.61``) in both Stage 1 Expected Skills and Stage 2 priors.
2. **Pure native live-parity features (4 interpretable blocks: ``skills``, ``counts``, ``matchups``,
   ``company``):** drops stale ``enrich_v2`` annual tracking; uses 3-memory padded counts/matchups/
   company (``250 / 1000 / 4000`` possessions), full symmetric quadratic skill interactions
   (``triu_indices``, removing EPM-specific hand-picked product pairs), and multi-horizon rookie/
   experience curves (``new_500 / 2000 / 8000`` + ``t7/t8`` draft/height/age/minutes interactions).
3. **High-SNR Stage 2A prior (``K = 2`` causal half-season coupled block normal equations on raw
   offense ``Y[:, 0]`` and luck-adjusted defense ``Y[:, 1]``, with optional modest ``xPts`` blend)**
   paired with **restored real-RAPM Stage 2B** (fast EPM-clock ``220d..300d`` + optional slow
   ``700d`` anchor, producing realistic ``Or_sd ~ 0.5–0.8``, ``Dr_sd ~ 0.4–0.6`` instead of v3's
   crushed ``0.15 / 0.12``).
4. **High-power 6-season pre-holdout parameter sweep (``2019-24``, ``n = 7,562`` games)**
   strictly ``<= 2024`` before independent Opus review and 2024-27 evaluation (note: v3's 2024-27
   diagnostics informed v4's structural design, so 2024-27 is disclosed as exposed development
   data rather than an independent holdout).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd  # type: ignore[import-untyped]
from scipy.linalg import cho_factor, cho_solve  # type: ignore[import-untyped]

from bil.models import epm_daily as ed

from .config import MAX_DEV_SEASON_END, EvalPhase, require_admissible_season
from .v3_inputs import (
    ALL_SKILLS,
    ANCHOR_CLOCKS,
    PRIMARY_SKILLS,
    SHARE_SKILLS,
    SHOT_SPLITS,
    SKILL_FLOORS,
    SKILL_MEMORIES,
    STACK_SKILLS,
    Floats,
    Ints,
    PrismV3Config,
    PrismV3Store,
)
from .v3_skills import (
    SKILL_CEILINGS,
    SKILL_SEASON_HALF_LIFE,
    SKILL_WINDOW_SEASONS,
    TONIGHT_COLS_PRIMARY,
    TONIGHT_COLS_STACK,
    _compute_game_medians,
    _compute_shot_league_base,
    _solve_weighted_ridge,
    analytic_scoring_and_ts,
)
from .v3_solver import SKILL_STD_SCALES, BlockEquations, PriorDesignSpec

V4_BLOCK_NAMES: tuple[str, ...] = ("skills", "counts", "matchups", "company")


@dataclass(frozen=True)
class PrismV4Config:
    """Configuration and strict holdout guards for PRISM v4 (#1067)."""

    phase: EvalPhase = "dev"
    first_season_end: int = 1997
    max_season_end: int = MAX_DEV_SEASON_END

    # Stage 1: Offseason-safe next-game-outcome Expected Skills
    skill_ridge: float = 2e-4

    # Stage 2A: High-SNR multi-season coupled block prior (K=2 halves/season)
    # Frozen strictly on 6-season pre-holdout 2019-24 DEV (n=7,562 games)
    prior_blocks_per_season: int = 2
    prior_lambda_poss_off: float = 4500.0
    prior_lambda_poss_def: float = 4500.0
    prior_season_half_life: float = 12.0
    pull_b_skills_off: float = 0.002
    pull_b_skills_def: float = 0.08
    pull_b_curves_off: float = 0.10
    pull_b_curves_def: float = 1.50
    pull_b_products_off: float = 1.50
    pull_b_products_def: float = 8.00
    pull_b_counts_off: float = 0.30
    pull_b_counts_def: float = 2.50
    pull_b_matchup_off: float = 2.00
    pull_b_matchup_def: float = 2.00
    pull_b_company_off: float = 0.30
    pull_b_company_def: float = 1.50
    use_company_kept: bool = True
    use_fast_count_memory: bool = True  # Include 250-poss memory alongside 1000 & 4000

    # Stage 2B: Restored real-RAPM dual-horizon daily solver (220d fast + 700d slow)
    use_leverage: bool = True
    defense_xpts_blend: float = 0.50  # 50% luck-adj Y[:, 1] + 50% xPts Y[:, 2]
    half_life_fast_days: float = 220.0
    pull_u_fast_off_share: float = 0.022
    pull_u_fast_def_share: float = 0.025
    dual_horizon_weight_fast: float = 0.50
    half_life_slow_days: float = 700.0
    pull_u_slow_off_share: float = 0.012
    pull_u_slow_def_share: float = 0.016
    prior_scale_off: float = 1.0
    prior_scale_def: float = 1.0
    daily_stride_pass1: int = 6
    daily_stride_pass2: int = 1
    rostered_lookback_days: int = 45

    def __post_init__(self) -> None:
        require_admissible_season(self.max_season_end, phase=self.phase)
        if self.first_season_end > self.max_season_end:
            raise ValueError(
                f"first_season_end ({self.first_season_end}) > max_season_end ({self.max_season_end})"
            )

    def to_store_config(self) -> PrismV3Config:
        """Build compatible PrismV3Config for PrismV3Store (enrich_v2 disabled!)."""
        return PrismV3Config(
            phase=self.phase,
            first_season_end=self.first_season_end,
            max_season_end=self.max_season_end,
            skill_ridge=self.skill_ridge,
            use_company_kept=self.use_company_kept,
            use_enrich_block=False,
            use_leverage=self.use_leverage,
            defense_xpts_blend=self.defense_xpts_blend,
        )


def build_v4_person_features(
    store: PrismV3Store,
    ids: Ints,
    days: Ints,
    *,
    at: Ints | None = None,
    home: Floats | None = None,
    opp_allowed: Floats | None = None,
    rivals: Floats | None = None,
    again: Floats | None = None,
    theirs: Floats | None = None,
    number: Floats | None = None,
    shot_base: Floats | None = None,
) -> dict[str, Any]:
    """Assemble strictly pre-game (``< days``) state with offseason-safe game-count minutes."""
    n = len(ids)
    at_idx = store.g.last(ids, days) if at is None else at
    p = store.people.reindex(ids)
    v: dict[str, Any] = {
        f"t{i}": p[f"t{i}"].fillna(0.0).to_numpy(dtype=np.float64) for i in range(7)
    }

    q_season = store.season_of(days)
    first_s = p["first"].to_numpy(dtype=np.float64)
    since = np.where(np.isfinite(first_s), np.clip(q_season - first_s, 0.0, 10.0), 0.0)
    v["t7"] = (since == 0.0).astype(np.float64)
    v["t8"] = (since == 1.0).astype(np.float64)
    v["t9"] = np.log1p(since) - 1.5

    born = p["born"].to_numpy(dtype=np.float64)
    v["age"] = np.where(np.isfinite(born), np.clip((days - born) / 365.25, 18.0, 46.0), 22.0)
    v["at"] = at_idx
    v["day"] = days

    has_prev = at_idx >= 0
    prev_day = store.g.day[np.maximum(at_idx, 0)]
    prev_season = store.season[np.maximum(at_idx, 0)]
    cal_gap = np.where(has_prev, np.maximum(days - prev_day, 0), 0).astype(np.float64)
    v["gap"] = cal_gap
    # Offseason-adjusted active gap for Stage-1 skill clocks: subtract ~150 offseason days per
    # season boundary crossed so healthy returning players on Opening Night are NOT treated like
    # 6-month injury layoffs (strictly causal: uses only prev_day < day and q_season).
    season_diff = np.where(has_prev, np.maximum(q_season - prev_season, 0), 0).astype(np.float64)
    v["eff_gap"] = np.where(
        season_diff > 0.0, np.maximum(cal_gap - 150.0 * season_diff, 14.0), cal_gap
    )
    v["seen"] = ed.taken(store.get_sum("seen"), at_idx)[:, 0]

    # Offseason-safe game-count minutes clocks (NO summer collapse on Opening Night!)
    for hg, pad_m, pad_g in ((10, 18.0, 1.5), (40, 36.0, 3.0), (150, 36.0, 3.0)):
        sm = ed.taken(store.get_sum(f"minutes-g{hg}"), at_idx)
        v[f"minutes_g{hg}"] = (sm[:, 0] + pad_m) / (sm[:, 1] + pad_g)

    sb = _compute_shot_league_base(store) if shot_base is None else shot_base
    for half in (800, 3000):
        z = ed.taken(store.get_sum(f"skill-{half}"), at_idx)
        for i, s in enumerate(ALL_SKILLS):
            k_pad = 30.0 if s in SHARE_SKILLS else 150.0
            unit = store.stat[s][2]
            lg = store.league_base[s]
            v[f"{s}_{half}"] = unit * (z[:, 2 * i] + k_pad * lg) / (z[:, 2 * i + 1] + k_pad)
        if half == 3000:
            for j, sh in enumerate(SHOT_SPLITS):
                k_pad = 30.0 if sh.endswith("pct") else 200.0
                ci = 2 * (len(ALL_SKILLS) + j)
                v[sh] = (z[:, ci] + k_pad * sb[j]) / (z[:, ci + 1] + k_pad)

    v["home"] = np.zeros(n, dtype=np.float64) if home is None else (home - 0.5)
    v["again"] = np.zeros(n, dtype=np.float64) if again is None else again
    v["theirs"] = np.zeros(n, dtype=np.float64) if theirs is None else theirs
    v["rival_o"] = np.zeros(n, dtype=np.float64) if rivals is None else (rivals[:, 0] / 4.0)
    v["rival_d"] = np.zeros(n, dtype=np.float64) if rivals is None else (rivals[:, 1] / 4.0)
    v["number"] = np.zeros(n, dtype=np.float64) if number is None else ((number - 41.0) / 41.0)
    v["opp_allowed"] = (
        np.zeros((n, len(ALL_SKILLS)), dtype=np.float64) if opp_allowed is None else opp_allowed
    )
    return v


def _v4_primary_design(
    store: PrismV3Store,
    s: str,
    s_idx: int,
    v: dict[str, Any],
    game_med: float,
    *,
    include_tonight: bool = True,
) -> Floats:
    n = len(v["at"])
    half, pad, short = ANCHOR_CLOCKS[s]
    unit = store.stat[s][2]
    lg = unit * store.league_base[s]
    is_share = s in SHARE_SKILLS
    gap = v["eff_gap"]
    at_idx = v["at"]

    fade_h = np.exp2(-gap / half)[:, None] if is_share else 1.0
    fade_s = np.exp2(-gap / short)[:, None] if is_share else 1.0
    z_own = ed.taken(store.get_sum(f"own-{s}"), at_idx) * fade_h
    z_sh = ed.taken(store.get_sum(f"short-{s}"), at_idx) * fade_s

    k = pad / (z_own[:, 1] + pad)
    own = unit * z_own[:, 0] / (z_own[:, 1] + pad)
    rate = own + k * lg
    short_delta = unit * (z_sh[:, 0] - z_sh[:, 1] * rate / unit) / (z_sh[:, 1] + pad)

    age = v["age"] - 27.0
    seen_log = np.log(v["seen"] + 200.0)
    fresh = 500.0 / (v["seen"] + 500.0)
    mp10 = v["minutes_g10"]
    mp40 = v["minutes_g40"]
    mp150 = v["minutes_g150"]
    gap_cap = np.minimum(gap, 400.0) / 100.0

    cols: list[Floats] = [
        own - (1.0 - k) * lg,
        k,
        k**2,
        short_delta,
        age,
        (age**2) / 10.0,
        k * age,
        k * (age**2) / 10.0,
        (rate - lg) * age,
        (rate - lg) ** 2,
        (rate - lg) * seen_log,
        mp10,
        k * mp10,
        np.log(mp10 + 1.0),
        mp40,
        mp150,
        mp10 - mp40,
        seen_log,
        k * seen_log,
        fresh,
        gap_cap,
        v[f"{s}_800"] - lg,
    ]
    for ti in range(10):
        tv = v[f"t{ti}"]
        cols.append(tv)
        cols.append(k * tv)

    for o in ALL_SKILLS:
        o_lg = store.stat[o][2] * store.league_base[o]
        v3k = v[f"{o}_3000"] - o_lg
        v8h = v[f"{o}_800"] - o_lg
        cols.append(v3k)
        cols.append(k * v3k)
        cols.append(k * v8h)
        if o != s:
            cols.append(v8h)
    for sh in SHOT_SPLITS:
        cols.append(v[sh])

    kept = ed.taken(store.get_sum(f"mem-{s}"), at_idx)
    mem_cols: list[Floats] = []
    mem_rates: list[Floats] = []
    col_off = 0
    for is_d, hs in SKILL_MEMORIES.items():
        for h in hs:
            zm = kept[:, col_off : col_off + 10]
            if is_d:
                zm = zm * np.exp2(-gap / h)[:, None]
            col_off += 10
            r4 = unit * (zm[:, 0] - zm[:, 4]) / (zm[:, 1] + 4.0 * game_med)
            r20 = unit * (zm[:, 0] - zm[:, 4]) / (zm[:, 1] + 20.0 * game_med)
            den8 = zm[:, 1] + 8.0 * game_med
            mem_rates.append(r4)
            mem_cols.extend(
                [
                    r4,
                    r20,
                    unit * zm[:, 2] / den8,
                    zm[:, 3] / den8,
                    zm[:, 5] / den8,
                    (8.0 * game_med) / den8,
                    zm[:, 6] / den8,
                    zm[:, 7] / den8,
                    zm[:, 8] / den8,
                    zm[:, 9] / den8,
                ]
            )
    rates_mat = np.column_stack(mem_rates)
    cols.extend(mem_cols)
    for by in ((seen_log - 8.0) / 2.0, age / 4.0, fresh, gap_cap, mp40 / 10.0):
        cols.extend(list((rates_mat * by[:, None]).T))
    cols.extend(list((rates_mat**2).T))

    if include_tonight:
        t_signals = (
            v["home"],
            v["again"],
            v["theirs"],
            v["rival_o"],
            v["rival_d"],
            v["opp_allowed"][:, s_idx],
            v["number"],
        )
        for sig in t_signals:
            cols.append(sig)
            cols.append(sig * k)
            cols.append(sig * fresh)
    else:
        for _ in range(TONIGHT_COLS_PRIMARY):
            cols.append(np.zeros(n, dtype=np.float64))

    cols.append(np.ones(n, dtype=np.float64))
    return np.column_stack(cols)


def _v4_stack_design(
    store: PrismV3Store,
    s: str,
    s_idx: int,
    primary_preds: dict[str, Floats],
    v: dict[str, Any],
    *,
    include_tonight: bool = True,
) -> Floats:
    n = len(v["at"])
    half, pad, short = ANCHOR_CLOCKS[s]
    unit = store.stat[s][2]
    lg = unit * store.league_base[s]
    is_share = s in SHARE_SKILLS
    gap = v["eff_gap"]
    at_idx = v["at"]

    fade_h = np.exp2(-gap / half)[:, None] if is_share else 1.0
    fade_s = np.exp2(-gap / short)[:, None] if is_share else 1.0
    z_own = ed.taken(store.get_sum(f"own-{s}"), at_idx) * fade_h
    z_sh = ed.taken(store.get_sum(f"short-{s}"), at_idx) * fade_s
    k = pad / (z_own[:, 1] + pad)
    own = unit * z_own[:, 0] / (z_own[:, 1] + pad)
    rate = own + k * lg
    short_delta = unit * (z_sh[:, 0] - z_sh[:, 1] * rate / unit) / (z_sh[:, 1] + pad)

    ana_pts, ana_ts = analytic_scoring_and_ts(primary_preds)
    fresh = 500.0 / (v["seen"] + 500.0)
    age = v["age"] - 27.0
    seen_log = np.log(v["seen"] + 200.0)

    cols: list[Floats] = [
        *(primary_preds[p] - store.stat[p][2] * store.league_base[p] for p in PRIMARY_SKILLS),
        ana_pts - 100.0 * store.league_base["p_pts_100"],
        ana_ts - store.league_base["p_tspct"],
        own - (1.0 - k) * lg,
        short_delta,
        v[f"{s}_800"] - lg,
        v[f"{s}_3000"] - lg,
        k,
        k**2,
        age,
        (age**2) / 10.0,
        seen_log,
        fresh,
        v["minutes_g10"],
        v["minutes_g40"],
        v["minutes_g150"],
        *(v[f"t{ti}"] for ti in range(10)),
        *(k * v[f"t{ti}"] for ti in (0, 3, 4, 5, 6, 7, 8, 9)),
    ]
    if include_tonight:
        t_signals = (
            v["home"],
            v["again"],
            v["theirs"],
            v["rival_o"],
            v["rival_d"],
            v["opp_allowed"][:, s_idx],
            v["number"],
        )
        for sig in t_signals:
            cols.append(sig)
            cols.append(sig * k)
            cols.append(sig * fresh)
    else:
        for _ in range(TONIGHT_COLS_STACK):
            cols.append(np.zeros(n, dtype=np.float64))

    cols.append(np.ones(n, dtype=np.float64))
    return np.column_stack(cols)


@dataclass
class PrismV4SkillModel:
    """Offseason-safe walk-forward Stage-1 Expected Skills model for PRISM v4."""

    store: PrismV3Store
    primary_weights: dict[int, dict[str, Floats]]
    stack_weights: dict[int, dict[str, Floats]]
    shot_base: Floats
    game_medians: dict[str, float]
    skill_league_by_day: Floats

    @classmethod
    def fit_walk_forward(
        cls, store: PrismV3Store, *, skill_ridge: float = 2e-4
    ) -> PrismV4SkillModel:
        require_admissible_season(store.cfg.max_season_end, phase=store.cfg.phase)
        shot_base = _compute_shot_league_base(store)
        game_medians = _compute_game_medians(store)

        pair_all = np.column_stack([c for s in ALL_SKILLS for c in store.stat[s][:2]])
        units = np.array([store.stat[s][2] for s in ALL_SKILLS], dtype=np.float64)
        max_d = int(np.max(store.day)) + 30
        day_grid = np.arange(max_d, dtype=np.int64)
        skill_league_by_day = (
            store.league_rates(pair_all, day_grid, window_days=365) * units[None, :]
        )

        allowed, usual, rivals, again, theirs = store._skill_game_ctx
        t_num = np.full(len(store.player), 41.0, dtype=np.float64)
        for tm_id, s_df in store.schedule.items():
            tm_mask = store.team == tm_id
            if not tm_mask.any():
                continue
            sd = s_df["day"].to_numpy(np.int64)
            sn = s_df["number"].to_numpy(np.float64)
            pos = np.minimum(np.searchsorted(sd, store.day[tm_mask]), len(sd) - 1)
            t_num[tm_mask] = np.where(
                sd[pos] == store.day[tm_mask], np.minimum(sn[pos], 82.0), 41.0
            )

        v_all = build_v4_person_features(
            store,
            store.player,
            store.day,
            home=store.home,
            opp_allowed=allowed,
            rivals=rivals,
            again=again,
            theirs=theirs,
            number=t_num,
            shot_base=shot_base,
        )

        seasons_u = np.unique(store.season).tolist()
        season_rows = {s_yr: np.flatnonzero(store.season == s_yr) for s_yr in seasons_u}

        primary_weights: dict[int, dict[str, Floats]] = {s_yr: {} for s_yr in seasons_u}
        oos_primary: dict[str, Floats] = {
            s: np.zeros(len(store.player), dtype=np.float64) for s in PRIMARY_SKILLS
        }

        for s_idx, s in enumerate(PRIMARY_SKILLS):
            n_a, d_a, unit = store.stat[s]
            y_dev = unit * (n_a - d_a * usual[:, s_idx])
            x_full = _v4_primary_design(
                store, s, s_idx, v_all, game_medians[s], include_tonight=True
            )
            p_dim = x_full.shape[1]

            s_grams: dict[int, tuple[Floats, Floats, float]] = {}
            for s_yr in seasons_u:
                idx = season_rows[s_yr]
                w_s = d_a[idx]
                pos_w = w_s > 0.0
                if not pos_w.any():
                    s_grams[s_yr] = (
                        np.zeros((p_dim, p_dim), dtype=np.float64),
                        np.zeros(p_dim, dtype=np.float64),
                        0.0,
                    )
                    continue
                x_s = x_full[idx[pos_w]]
                ws = w_s[pos_w]
                ys = y_dev[idx[pos_w]]
                xw = x_s * ws[:, None]
                s_grams[s_yr] = (xw.T @ x_s, x_s.T @ ys, float(ws.sum()))

            for eval_s in seasons_u:
                train_s = [
                    y_s for y_s in seasons_u if (eval_s - SKILL_WINDOW_SEASONS) <= y_s < eval_s
                ]
                if not train_s:
                    b_fb = np.zeros(p_dim, dtype=np.float64)
                    b_fb[0] = 1.0
                    primary_weights[eval_s][s] = b_fb
                else:
                    g_sum = np.zeros((p_dim, p_dim), dtype=np.float64)
                    r_sum = np.zeros(p_dim, dtype=np.float64)
                    w_sum = 0.0
                    for y_s in train_s:
                        decay = float(2.0 ** (-(eval_s - 1 - y_s) / SKILL_SEASON_HALF_LIFE))
                        gy, ry, wy = s_grams[y_s]
                        g_sum += decay * gy
                        r_sum += decay * ry
                        w_sum += decay * wy
                    primary_weights[eval_s][s] = _solve_weighted_ridge(
                        g_sum, r_sum, w_sum, skill_ridge, unpenalized_last=1
                    )
                idx_e = season_rows[eval_s]
                pred_e = usual[idx_e, s_idx] * unit + x_full[idx_e] @ primary_weights[eval_s][s]
                oos_primary[s][idx_e] = np.clip(
                    pred_e, SKILL_FLOORS.get(s, 0.0), SKILL_CEILINGS.get(s, 100.0)
                )

        stack_weights: dict[int, dict[str, Floats]] = {s_yr: {} for s_yr in seasons_u}
        for s in STACK_SKILLS:
            s_idx = ALL_SKILLS.index(s)
            n_a, d_a, unit = store.stat[s]
            y_dev = unit * (n_a - d_a * usual[:, s_idx])
            x_st = _v4_stack_design(store, s, s_idx, oos_primary, v_all, include_tonight=True)
            p_dim = x_st.shape[1]

            s_grams = {}
            for s_yr in seasons_u:
                idx = season_rows[s_yr]
                w_s = d_a[idx]
                pos_w = w_s > 0.0
                if not pos_w.any():
                    s_grams[s_yr] = (
                        np.zeros((p_dim, p_dim), dtype=np.float64),
                        np.zeros(p_dim, dtype=np.float64),
                        0.0,
                    )
                    continue
                x_s = x_st[idx[pos_w]]
                ws = w_s[pos_w]
                ys = y_dev[idx[pos_w]]
                xw = x_s * ws[:, None]
                s_grams[s_yr] = (xw.T @ x_s, x_s.T @ ys, float(ws.sum()))

            for eval_s in seasons_u:
                train_s = [
                    y_s
                    for y_s in seasons_u
                    if (eval_s - SKILL_WINDOW_SEASONS) <= y_s < eval_s
                    and (y_s > seasons_u[0] or eval_s == seasons_u[0] + 1)
                ]
                if not train_s:
                    b_fb = np.zeros(p_dim, dtype=np.float64)
                    b_fb[13 if s == "p_pts_100" else 14] = 1.0
                    stack_weights[eval_s][s] = b_fb
                else:
                    g_sum = np.zeros((p_dim, p_dim), dtype=np.float64)
                    r_sum = np.zeros(p_dim, dtype=np.float64)
                    w_sum = 0.0
                    for y_s in train_s:
                        decay = float(2.0 ** (-(eval_s - 1 - y_s) / SKILL_SEASON_HALF_LIFE))
                        gy, ry, wy = s_grams[y_s]
                        g_sum += decay * gy
                        r_sum += decay * ry
                        w_sum += decay * wy
                    stack_weights[eval_s][s] = _solve_weighted_ridge(
                        g_sum, r_sum, w_sum, skill_ridge, unpenalized_last=1
                    )

        return cls(
            store=store,
            primary_weights=primary_weights,
            stack_weights=stack_weights,
            shot_base=shot_base,
            game_medians=game_medians,
            skill_league_by_day=skill_league_by_day,
        )

    def predict_at(
        self,
        ids: Ints,
        day: int,
        *,
        eval_season: int,
    ) -> dict[str, Any]:
        require_admissible_season(eval_season, phase=self.store.cfg.phase)
        n = len(ids)
        days_raw = np.full(n, int(day), dtype=np.int64)
        eff_days = self.store.still_day(ids, days_raw)
        v = build_v4_person_features(self.store, ids, eff_days, shot_base=self.shot_base)

        avail_s = sorted(self.primary_weights)
        w_season = eval_season if eval_season in self.primary_weights else avail_s[-1]
        pw = self.primary_weights[w_season]
        sw = self.stack_weights[w_season]

        day_clamped = np.clip(eff_days, 0, len(self.skill_league_by_day) - 1)
        lg_rates = self.skill_league_by_day[day_clamped]

        out: dict[str, Any] = {
            "at": v["at"],
            "age": v["age"],
            "seen": v["seen"],
            "gap": v["gap"],
            "minutes_g10": v["minutes_g10"],
            "minutes_g40": v["minutes_g40"],
            "minutes_g150": v["minutes_g150"],
            **{f"t{i}": v[f"t{i}"] for i in range(10)},
        }
        prim_preds: dict[str, Floats] = {}
        for s_idx, s in enumerate(PRIMARY_SKILLS):
            x_p = _v4_primary_design(
                self.store, s, s_idx, v, self.game_medians[s], include_tonight=False
            )
            pred = lg_rates[:, s_idx] + x_p @ pw[s]
            prim_preds[s] = np.clip(pred, SKILL_FLOORS.get(s, 0.0), SKILL_CEILINGS.get(s, 100.0))
            out[s] = prim_preds[s]

        for s in STACK_SKILLS:
            s_idx = ALL_SKILLS.index(s)
            x_s = _v4_stack_design(self.store, s, s_idx, prim_preds, v, include_tonight=False)
            pred = lg_rates[:, s_idx] + x_s @ sw[s]
            out[s] = np.clip(pred, SKILL_FLOORS.get(s, 0.0), SKILL_CEILINGS.get(s, 100.0))
        return out


def build_v4_prior_features(
    store: PrismV3Store,
    skill_model: PrismV4SkillModel,
    ids: Ints,
    day: int,
    *,
    eval_season: int,
    include_company: bool = False,
    use_fast_count_memory: bool = True,
) -> tuple[Floats, PriorDesignSpec, dict[str, Any]]:
    """Build the strictly causal 4-block PRISM v4 prior matrix (pure native live-parity feeds)."""
    f = skill_model.predict_at(ids, day, eval_season=eval_season)
    n = len(ids)
    at_idx: Ints = f["at"]
    seen: Floats = f["seen"]
    day_c = int(np.clip(day, 0, len(skill_model.skill_league_by_day) - 1))
    lg_day = skill_model.skill_league_by_day[day_c]

    cols: list[Floats] = []
    names: list[str] = []
    tags: list[str] = []
    slices: dict[str, slice] = {}

    # --- Block 0: Stage-1 Skills + Offseason-Safe Minutes + Multi-Horizon Rookie + Full Curves ---
    b0_start = 0
    z_list: list[Floats] = []
    for i, s in enumerate(ALL_SKILLS):
        z_s = np.clip((f[s] - lg_day[i]) / SKILL_STD_SCALES[s], -4.5, 4.5)
        z_list.append(z_s)
        cols.append(z_s)
        names.append(f"sk_{s}")
        tags.append("skills")
    z_mat = np.column_stack(z_list)  # n x 15

    age_s = np.clip((f["age"] - 27.0) / 4.0, -4.0, 4.0)
    mp10_s = (f["minutes_g10"] - 20.0) / 10.0
    mp40_s = (f["minutes_g40"] - 20.0) / 10.0
    mp150_s = (f["minutes_g150"] - 20.0) / 10.0
    core_bio: list[tuple[str, Floats]] = [
        ("minutes_g10", mp10_s),
        ("minutes_g40", mp40_s),
        ("minutes_g150", mp150_s),
        ("minutes_delta", mp10_s - mp40_s),
        ("age", age_s),
        ("age_sq", np.clip(age_s**2, 0.0, 12.0)),
        ("seen_log", np.log(seen + 200.0) - 7.5),
        ("new_500", 500.0 / (seen + 500.0)),
        ("new_2000", 2000.0 / (seen + 2000.0)),
        ("new_8000", 8000.0 / (seen + 8000.0)),
        *((f"t{ti}", f[f"t{ti}"]) for ti in range(10)),
        ("rookie_draft", f["t7"] * f["t5"]),
        ("rookie_ht", f["t7"] * f["t0"]),
        ("rookie_age", f["t7"] * age_s),
        ("rookie_mp", f["t7"] * mp10_s),
        ("soph_draft", f["t8"] * f["t5"]),
    ]
    for nm, arr in core_bio:
        cols.append(arr)
        names.append(nm)
        tags.append("skills")

    # Tail hinges & fresh-player skill interactions ("curves" penalty)
    fresh_exp = np.exp(-seen / 3000.0)
    for i, s in enumerate(ALL_SKILLS):
        zi = z_mat[:, i]
        cols.append(np.maximum(zi - 1.0, 0.0))
        names.append(f"hi_{s}")
        tags.append("curves")
        cols.append(np.maximum(-1.0 - zi, 0.0))
        names.append(f"lo_{s}")
        tags.append("curves")
        cols.append(zi * fresh_exp)
        names.append(f"fr_{s}")
        tags.append("curves")

    # Full symmetric quadratic expansion across 15 skills + age + height + minutes_g40 ("products")
    q_names = [*ALL_SKILLS, "age", "ht", "mp40"]
    q_mat = np.column_stack([z_mat, age_s, np.clip(f["t0"], -4.0, 4.0), np.clip(mp40_s, -3.0, 3.0)])
    iu, ju = np.triu_indices(q_mat.shape[1])
    for a_i, b_i in zip(iu.tolist(), ju.tolist(), strict=True):
        # Skip age*age (already included as age_sq above)
        if q_names[a_i] == "age" and q_names[b_i] == "age":
            continue
        cols.append(np.clip(q_mat[:, a_i] * q_mat[:, b_i], -8.0, 8.0))
        names.append(f"q_{q_names[a_i]}_x_{q_names[b_i]}")
        tags.append("products")
    slices["skills"] = slice(b0_start, len(cols))

    # --- Blocks 1 & 2: Native hidden counts (group 1) & matchups (group 3) ---
    h_day_c = int(np.clip(day, 0, len(store._hidden_league_rate) - 1))
    h_rate = store._hidden_league_rate[h_day_c].astype(np.float64)
    h_per = store._hidden_per
    mem_specs = (
        ((250, 300.0), (1000, 1000.0), (4000, 1500.0))
        if use_fast_count_memory
        else ((1000, 1000.0), (4000, 1500.0))
    )
    h_sums = {h: ed.taken(store.get_sum(f"hidden-{h}"), at_idx) for h, _ in mem_specs}

    for grp_id, blk_name in ((1, "counts"), (3, "matchups")):
        b_start = len(cols)
        idx_g = np.flatnonzero(store.hidden_groups == grp_id).tolist()
        for j in idx_g:
            r_j = float(h_rate[j])
            nm_j = store.hidden_names[j]
            for h_m, pad_base in mem_specs:
                pad_j = max(pad_base * float(h_per[j]), 1e-6)
                sm_j = h_sums[h_m]
                cols.append(
                    ed.padded(
                        sm_j[:, 2 * j], sm_j[:, 2 * j + 1], np.full(n, r_j), np.full(n, pad_j)
                    )
                )
                names.append(f"{nm_j}_{h_m}")
                tags.append(blk_name)
        slices[blk_name] = slice(b_start, len(cols))

    # --- Block 3: Pass-2 strictly causal company-kept & matchup quality ---
    b3_start = len(cols)
    if (
        include_company
        and store._company_league_rate is not None
        and store._company_per is not None
    ):
        c_day_c = int(np.clip(day, 0, len(store._company_league_rate) - 1))
        c_rate = store._company_league_rate[c_day_c].astype(np.float64)
        c_per = store._company_per
        c_sums = {h: ed.taken(store.get_sum(f"company-{h}"), at_idx) for h, _ in mem_specs}
        for j, nm_j in enumerate(store.company_names):
            r_j = float(c_rate[j])
            for h_m, pad_base in mem_specs:
                pad_j = max(pad_base * float(c_per[j]), 1e-6)
                sm_j = c_sums[h_m]
                cols.append(
                    ed.padded(
                        sm_j[:, 2 * j], sm_j[:, 2 * j + 1], np.full(n, r_j), np.full(n, pad_j)
                    )
                )
                names.append(f"{nm_j}_{h_m}")
                tags.append("company")
    slices["company"] = slice(b3_start, len(cols))

    z_out = np.column_stack(cols) if cols else np.zeros((n, 0), dtype=np.float64)
    spec = PriorDesignSpec(feature_names=names, penalty_tags=tags, block_slices=slices)
    return z_out, spec, f


def compute_v4_season_block_equations(
    store: PrismV3Store,
    skill_model: PrismV4SkillModel,
    cfg: PrismV4Config,
    season_end: int,
    day_pieces_s: dict[int, ed.Day],
    all_ids: Ints,
    *,
    include_company: bool = False,
) -> tuple[BlockEquations, PriorDesignSpec]:
    """Compute coupled Schur-complement prior normal equations over ``K`` causal blocks."""
    require_admissible_season(season_end, phase=cfg.phase)
    dates_s = sorted(day_pieces_s)
    k_blocks = max(1, int(cfg.prior_blocks_per_season))
    chunks = [
        arr.tolist() for arr in np.array_split(dates_s, min(k_blocks, len(dates_s))) if len(arr)
    ]
    lam_o = float(cfg.prior_lambda_poss_off)
    lam_d = float(cfg.prior_lambda_poss_def)
    n_all = len(all_ids)
    first_seat = ed.CONTEXT + 1

    h_oo: Floats | None = None
    h_od: Floats | None = None
    h_do: Floats | None = None
    h_dd: Floats | None = None
    g_o: Floats | None = None
    g_d: Floats | None = None
    spec_ref: PriorDesignSpec | None = None
    tot_w = 0.0

    for blk_days in chunks:
        start_day = int(blk_days[0])
        seen_mask = np.zeros(first_seat + 2 * n_all, dtype=bool)
        for d in blk_days:
            seen_mask[day_pieces_s[d].columns] = True
        who_idx = np.flatnonzero(
            seen_mask[first_seat : first_seat + n_all] | seen_mask[first_seat + n_all :]
        )
        n_b = len(who_idx)
        if n_b == 0:
            continue
        wide = first_seat
        size = wide + 2 * n_b
        place = np.full(first_seat + 2 * n_all, -1, dtype=np.int64)
        place[:wide] = np.arange(wide, dtype=np.int64)
        place[first_seat + who_idx] = wide + np.arange(n_b, dtype=np.int64)
        place[first_seat + n_all + who_idx] = wide + n_b + np.arange(n_b, dtype=np.int64)

        g_mat = np.zeros((size, size), dtype=np.float64)
        r_mat = np.zeros((size, 2), dtype=np.float64)
        for d in blk_days:
            dp = day_pieces_s[d]
            at_c = place[dp.columns]
            g_mat[np.ix_(at_c, at_c)] += dp.gram
            r_mat[at_c] += dp.right

        blk_w = float(g_mat[ed.CONTEXT, ed.CONTEXT])
        if blk_w < 100.0:
            continue
        tot_w += blk_w

        who_pids = all_ids[who_idx]
        z_b, spec_b, _ = build_v4_prior_features(
            store,
            skill_model,
            who_pids,
            start_day,
            eval_season=season_end,
            include_company=include_company,
            use_fast_count_memory=cfg.use_fast_count_memory,
        )
        p_dim = z_b.shape[1]
        if h_oo is None:
            h_oo = np.zeros((p_dim, p_dim), dtype=np.float64)
            h_od = np.zeros((p_dim, p_dim), dtype=np.float64)
            h_do = np.zeros((p_dim, p_dim), dtype=np.float64)
            h_dd = np.zeros((p_dim, p_dim), dtype=np.float64)
            g_o = np.zeros(p_dim, dtype=np.float64)
            g_d = np.zeros(p_dim, dtype=np.float64)
            spec_ref = spec_b

        pen_diag = np.repeat([1e-3, lam_o, lam_d], [wide, n_b, n_b])
        m_mat = g_mat.copy()
        m_mat[np.diag_indices(size)] += pen_diag
        c_fac = cho_factor(m_mat, lower=True, check_finite=False)

        rhs = np.zeros((size, 2 + 2 * p_dim), dtype=np.float64)
        rhs[:, :2] = r_mat
        rhs[wide : wide + n_b, 2 : 2 + p_dim] = lam_o * z_b
        rhs[wide + n_b :, 2 + p_dim :] = lam_d * z_b
        sol = cho_solve(c_fac, rhs, check_finite=False)

        v_r0_o = sol[wide : wide + n_b, 0]
        v_r1_d = sol[wide + n_b :, 1]
        v_oo = sol[wide : wide + n_b, 2 : 2 + p_dim]
        v_od = sol[wide : wide + n_b, 2 + p_dim :]
        v_do = sol[wide + n_b :, 2 : 2 + p_dim]
        v_dd = sol[wide + n_b :, 2 + p_dim :]

        assert h_oo is not None and h_od is not None and h_do is not None and h_dd is not None
        assert g_o is not None and g_d is not None
        h_oo += lam_o * (z_b.T @ (z_b - v_oo))
        h_od += -lam_o * (z_b.T @ v_od)
        h_do += -lam_d * (z_b.T @ v_do)
        h_dd += lam_d * (z_b.T @ (z_b - v_dd))
        g_o += lam_o * (z_b.T @ v_r0_o)
        g_d += lam_d * (z_b.T @ v_r1_d)

    if spec_ref is None or h_oo is None:
        z_empty, spec_ref, _ = build_v4_prior_features(
            store,
            skill_model,
            np.empty(0, dtype=np.int64),
            int(np.min(store.day)),
            eval_season=season_end,
            include_company=include_company,
            use_fast_count_memory=cfg.use_fast_count_memory,
        )
        p0 = z_empty.shape[1]
        zeros_m = np.zeros((p0, p0), dtype=np.float64)
        zeros_v = np.zeros(p0, dtype=np.float64)
        return (
            BlockEquations(season_end, zeros_m, zeros_m, zeros_m, zeros_m, zeros_v, zeros_v, 0.0),
            spec_ref,
        )

    assert h_od is not None and h_do is not None and h_dd is not None
    assert g_o is not None and g_d is not None
    return BlockEquations(season_end, h_oo, h_od, h_do, h_dd, g_o, g_d, tot_w), spec_ref


def solve_v4_prior_weights(
    cfg: PrismV4Config,
    season_eqs: dict[int, BlockEquations],
    spec: PriorDesignSpec,
    eval_season: int,
    *,
    min_info_floor: float = 100.0,
) -> tuple[Floats, Floats]:
    """Solve coupled ``(b_off, b_def)`` strictly from completed seasons ``y < eval_season``."""
    require_admissible_season(eval_season, phase=cfg.phase)
    p = len(spec.feature_names)
    train_seasons = sorted(y for y in season_eqs if y < eval_season and season_eqs[y].weight > 0.0)
    if not train_seasons:
        return np.zeros(p, dtype=np.float64), np.zeros(p, dtype=np.float64)

    hl = float(cfg.prior_season_half_life)
    h_oo = np.zeros((p, p), dtype=np.float64)
    h_od = np.zeros((p, p), dtype=np.float64)
    h_do = np.zeros((p, p), dtype=np.float64)
    h_dd = np.zeros((p, p), dtype=np.float64)
    g_o = np.zeros(p, dtype=np.float64)
    g_d = np.zeros(p, dtype=np.float64)
    for y in train_seasons:
        w = float(2.0 ** (-(eval_season - 1 - y) / hl)) if hl > 0.0 else 1.0
        eq = season_eqs[y]
        h_oo += w * eq.h_oo
        h_od += w * eq.h_od
        h_do += w * eq.h_do
        h_dd += w * eq.h_dd
        g_o += w * eq.g_o
        g_d += w * eq.g_d

    pen_map_o = {
        "skills": cfg.pull_b_skills_off,
        "curves": cfg.pull_b_curves_off,
        "products": cfg.pull_b_products_off,
        "counts": cfg.pull_b_counts_off,
        "matchups": cfg.pull_b_matchup_off,
        "company": cfg.pull_b_company_off,
    }
    pen_map_d = {
        "skills": cfg.pull_b_skills_def,
        "curves": cfg.pull_b_curves_def,
        "products": cfg.pull_b_products_def,
        "counts": cfg.pull_b_counts_def,
        "matchups": cfg.pull_b_matchup_def,
        "company": cfg.pull_b_company_def,
    }
    pull_o = np.array([pen_map_o[t] for t in spec.penalty_tags], dtype=np.float64)
    pull_d = np.array([pen_map_d[t] for t in spec.penalty_tags], dtype=np.float64)

    h_full = np.block([[h_oo, h_od], [h_do, h_dd]])
    h_full = 0.5 * (h_full + h_full.T)
    g_full = np.concatenate([g_o, g_d])
    pull_all = np.concatenate([pull_o, pull_d])

    diag_h = np.maximum(np.diag(h_full), 0.0)
    active = diag_h > 1e-6
    scale = np.sqrt(np.maximum(diag_h, min_info_floor))
    inv = np.where(active, 1.0 / scale, 0.0)

    a_norm = h_full * inv[:, None] * inv[None, :]
    a_norm[np.diag_indices(2 * p)] += np.where(active, pull_all, 1.0)
    b_norm = np.linalg.solve(a_norm, g_full * inv)
    b_all = np.where(active, b_norm * inv, 0.0)
    return b_all[:p].copy(), b_all[p:].copy()


def solve_v4_season_daily(
    store: PrismV3Store,
    skill_model: PrismV4SkillModel,
    cfg: PrismV4Config,
    day_pieces_by_season: dict[int, dict[int, ed.Day]],
    all_ids: Ints,
    eval_season: int,
    b_off: Floats,
    b_def: Floats,
    *,
    include_company: bool = False,
    stride_days: int = 1,
    dates_override: list[int] | None = None,
) -> pd.DataFrame:
    """Emit daily Stage-2B pulled-prior ratings + exact 4-block attribution for ``eval_season``."""
    require_admissible_season(eval_season, phase=cfg.phase)
    past_seasons = {
        y: day_pieces_by_season[y]
        for y in range(max(cfg.first_season_end, eval_season - ed.SEASONS + 1), eval_season + 1)
        if y in day_pieces_by_season and len(day_pieces_by_season[y]) > 0
    }
    if eval_season not in past_seasons:
        return pd.DataFrame()

    if dates_override is not None:
        dates = sorted(set(dates_override))
    else:
        s_days = sorted(past_seasons[eval_season])
        dates = s_days[:: max(1, int(stride_days))]
        if s_days and dates[-1] != s_days[-1]:
            dates.append(s_days[-1])

    who_idx, steps_fast = ed.walk(
        past_seasons, dates, eval_season, len(all_ids), cfg.half_life_fast_days, 0.0
    )
    use_dual = cfg.dual_horizon_weight_fast < 0.999
    if use_dual:
        _, steps_slow = ed.walk(
            past_seasons, dates, eval_season, len(all_ids), cfg.half_life_slow_days, 0.0
        )
    else:
        steps_slow = None

    who_pids = all_ids[who_idx]
    n_who = len(who_pids)
    pull_fast = (float(cfg.pull_u_fast_off_share), float(cfg.pull_u_fast_def_share))
    pull_slow = (float(cfg.pull_u_slow_off_share), float(cfg.pull_u_slow_def_share))
    wf = float(cfg.dual_horizon_weight_fast)

    frames: list[pd.DataFrame] = []
    for day, g_fast, r_fast in steps_fast:
        if use_dual and steps_slow is not None:
            _, g_slow, r_slow = next(steps_slow)
        else:
            g_slow, r_slow = None, None

        rostered = store.rostered_on_window(day, lookback_days=cfg.rostered_lookback_days)
        extra_pids = np.setdiff1d(rostered, who_pids)
        cand_pids = np.concatenate([who_pids, extra_pids]) if len(extra_pids) else who_pids

        z_mat, spec, f_dict = build_v4_prior_features(
            store,
            skill_model,
            cand_pids,
            day,
            eval_season=eval_season,
            include_company=include_company,
            use_fast_count_memory=cfg.use_fast_count_memory,
        )
        n_c = len(cand_pids)
        blk_o: dict[str, Floats] = {}
        blk_d: dict[str, Floats] = {}
        raw_prior_o = np.zeros(n_c, dtype=np.float64)
        raw_prior_d = np.zeros(n_c, dtype=np.float64)
        for bname in V4_BLOCK_NAMES:
            sl = spec.block_slices[bname]
            if sl.stop > sl.start:
                bo_k = cfg.prior_scale_off * (z_mat[:, sl] @ b_off[sl])
                bd_k = cfg.prior_scale_def * (z_mat[:, sl] @ b_def[sl])
            else:
                bo_k = np.zeros(n_c, dtype=np.float64)
                bd_k = np.zeros(n_c, dtype=np.float64)
            blk_o[bname] = bo_k
            blk_d[bname] = bd_k
            raw_prior_o += bo_k
            raw_prior_d += bd_k

        raw_off = raw_prior_o.copy()
        raw_def = raw_prior_d.copy()
        if n_who > 0:
            prior_who = np.column_stack([raw_prior_o[:n_who], raw_prior_d[:n_who]])
            sol_f = ed.ratings(g_fast, r_fast, prior_who, pull_fast)
            if use_dual and g_slow is not None and r_slow is not None:
                sol_s = ed.ratings(g_slow, r_slow, prior_who, pull_slow)
                sol = wf * sol_f + (1.0 - wf) * sol_s
            else:
                sol = sol_f
            raw_off[:n_who] = sol[:, 0]
            raw_def[:n_who] = sol[:, 1]

        off_rapm = raw_off - raw_prior_o
        def_rapm = raw_def - raw_prior_d

        # Offseason-safe centering: active within last 260 days weighted by game-count minutes_g40!
        active_c = (f_dict["seen"] > 0.0) & (f_dict["gap"] <= 260.0)
        if not active_c.any():
            active_c = np.ones(n_c, dtype=bool)
        w_c = np.maximum(f_dict["minutes_g40"][active_c], 1.0)
        off_center = float(np.average(raw_off[active_c], weights=w_c))
        def_center = float(np.average(raw_def[active_c], weights=w_c))

        off_prior = raw_prior_o - off_center
        def_prior = raw_prior_d - def_center
        off_final = off_prior + off_rapm
        def_final = def_prior + def_rapm

        emit_mask = np.isin(cand_pids, rostered) | (
            (f_dict["seen"] > 0.0) & (f_dict["gap"] <= 60.0)
        )
        if not emit_mask.any():
            emit_mask = np.ones(n_c, dtype=bool)
        em = np.flatnonzero(emit_mask)

        frames.append(
            pd.DataFrame(
                {
                    "season_end": np.full(len(em), eval_season, dtype=np.int64),
                    "day": np.full(len(em), day, dtype=np.int64),
                    "player_id": cand_pids[em],
                    "off": off_final[em],
                    "def": def_final[em],
                    "net": off_final[em] + def_final[em],
                    "off_prior": off_prior[em],
                    "def_prior": def_prior[em],
                    "off_rapm": off_rapm[em],
                    "def_rapm": def_rapm[em],
                    "off_center": np.full(len(em), off_center, dtype=np.float64),
                    "def_center": np.full(len(em), def_center, dtype=np.float64),
                    "off_blk_skills": blk_o["skills"][em],
                    "off_blk_counts": blk_o["counts"][em],
                    "off_blk_matchups": blk_o["matchups"][em],
                    "off_blk_company": blk_o["company"][em],
                    "def_blk_skills": blk_d["skills"][em],
                    "def_blk_counts": blk_d["counts"][em],
                    "def_blk_matchups": blk_d["matchups"][em],
                    "def_blk_company": blk_d["company"][em],
                    "p_usg": f_dict["p_usg"][em],
                    "p_tov_100": f_dict["p_tov_100"][em],
                    "p_fg3a_100": f_dict["p_fg3a_100"][em],
                    "p_pts_100": f_dict["p_pts_100"][em],
                    "seen": f_dict["seen"][em],
                    "mp": f_dict["minutes_g40"][em],
                }
            )
        )

    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


@dataclass
class PrismV4PipelineResult:
    """Artifacts from a full PRISM v4 run."""

    ratings: pd.DataFrame
    prior_weights: dict[int, tuple[Floats, Floats]]
    spec: PriorDesignSpec
    season_eqs: dict[int, BlockEquations]


def run_prism_v4(
    store: PrismV3Store,
    cfg: PrismV4Config,
    eval_seasons: list[int],
    *,
    skill_model: PrismV4SkillModel | None = None,
    day_pieces_by_season: dict[int, dict[int, ed.Day]] | None = None,
    all_ids: Ints | None = None,
) -> PrismV4PipelineResult:
    """Run full strictly causal PRISM v4 pipeline (Stage 1 -> Pass 1 -> Pass 2 company-kept)."""
    require_admissible_season(cfg.max_season_end, phase=cfg.phase)
    for es in eval_seasons:
        require_admissible_season(es, phase=cfg.phase)

    sm = (
        PrismV4SkillModel.fit_walk_forward(store, skill_ridge=cfg.skill_ridge)
        if skill_model is None
        else skill_model
    )
    ids_u = store.all_panel_player_ids() if all_ids is None else all_ids
    if day_pieces_by_season is None:
        dp_map = {
            y: store.load_season_panel_days(
                y,
                ids_u,
                use_leverage=cfg.use_leverage,
                defense_xpts_blend=cfg.defense_xpts_blend,
            )
            for y in range(cfg.first_season_end, cfg.max_season_end + 1)
        }
    else:
        dp_map = day_pieces_by_season

    max_eval = max(eval_seasons)
    p1_eqs: dict[int, BlockEquations] = {}
    p1_spec: PriorDesignSpec | None = None
    for y in range(cfg.first_season_end, max_eval):
        if y in dp_map and dp_map[y]:
            eq_y, spec_y = compute_v4_season_block_equations(
                store, sm, cfg, y, dp_map[y], ids_u, include_company=False
            )
            p1_eqs[y] = eq_y
            p1_spec = spec_y
    assert p1_spec is not None

    if not cfg.use_company_kept:
        p1_w = {es: solve_v4_prior_weights(cfg, p1_eqs, p1_spec, es) for es in eval_seasons}
        parts = [
            solve_v4_season_daily(
                store,
                sm,
                cfg,
                dp_map,
                ids_u,
                es,
                p1_w[es][0],
                p1_w[es][1],
                include_company=False,
                stride_days=cfg.daily_stride_pass2,
            )
            for es in eval_seasons
        ]
        return PrismV4PipelineResult(
            ratings=pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(),
            prior_weights=p1_w,
            spec=p1_spec,
            season_eqs=p1_eqs,
        )

    # Pass 1 weekly/stride-6 ratings feed strictly causal Pass-2 company-kept
    p1_parts: list[pd.DataFrame] = []
    for y in range(cfg.first_season_end, max_eval + 1):
        if y not in dp_map or not dp_map[y]:
            continue
        bo_y, bd_y = solve_v4_prior_weights(cfg, p1_eqs, p1_spec, y)
        df_y = solve_v4_season_daily(
            store,
            sm,
            cfg,
            dp_map,
            ids_u,
            y,
            bo_y,
            bd_y,
            include_company=False,
            stride_days=cfg.daily_stride_pass1,
        )
        if not df_y.empty:
            p1_parts.append(df_y[["day", "player_id", "off", "def", "p_pts_100"]])
    store.attach_pass1_company(pd.concat(p1_parts, ignore_index=True))

    p2_eqs: dict[int, BlockEquations] = {}
    p2_spec: PriorDesignSpec | None = None
    for y in range(cfg.first_season_end, max_eval):
        if y in dp_map and dp_map[y]:
            eq_y, spec_y = compute_v4_season_block_equations(
                store, sm, cfg, y, dp_map[y], ids_u, include_company=True
            )
            p2_eqs[y] = eq_y
            p2_spec = spec_y
    assert p2_spec is not None

    p2_w = {es: solve_v4_prior_weights(cfg, p2_eqs, p2_spec, es) for es in eval_seasons}
    p2_parts = [
        solve_v4_season_daily(
            store,
            sm,
            cfg,
            dp_map,
            ids_u,
            es,
            p2_w[es][0],
            p2_w[es][1],
            include_company=True,
            stride_days=cfg.daily_stride_pass2,
        )
        for es in eval_seasons
    ]
    return PrismV4PipelineResult(
        ratings=pd.concat(p2_parts, ignore_index=True) if p2_parts else pd.DataFrame(),
        prior_weights=p2_w,
        spec=p2_spec,
        season_eqs=p2_eqs,
    )
