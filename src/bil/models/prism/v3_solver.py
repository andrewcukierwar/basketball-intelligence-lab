"""Stage 2 of PRISM v3 (#1067): Multi-season causal block prior + daily pulled-prior RAPM.

Two cleanly coupled stages, with all weights trained exclusively on NBA possession outcomes
(zero EPM ratings or Vegas lines used as labels or features):

- **Stage 2A (Multi-Season Coupled Schur-Complement Block Prior):** Splits each historical
  season ``y < eval_s`` into ``K`` chronological blocks. Within each block ``m``, evaluates each
  player's prior features ``Z_m`` strictly BEFORE the block's opening day (zero same-block
  leakage; includes true pre-debut rookies on Opening Day!) and forms coupled Schur-complement
  block normal equations (asymmetric raw offense ``Y[:, 0]`` and shot-quality defense ``Y[:, 2]``)
  integrating out unobserved player talent ``delta ~ N(0, sigma_d^2)``. Summing across all
  seasons ``y < eval_s`` yields structural prior weights ``(b_off, b_def)`` across 5 interpretable
  blocks (skills/curves/bio, tracking/hustle/PBP, matchups, pre-NBA/prior enrichment, and Pass-2
  causal company-kept).
- **Stage 2B (Daily Pulled-Prior RAPM):** Directly reuses ``bil.models.epm_daily.walk`` and
  ``bil.models.epm_daily.ratings`` on ``extra5/panels`` (raw offense ``Y[:, 0]``, shot-quality
  defense ``Y[:, 2]``, ``use_leverage=True``, default ``half = 450d``, ``pull = (0.065, 0.070)``)
  to produce daily causal ratings + exact 5-block linear attribution for every active player AND
  every rostered pre-debut rookie.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd  # type: ignore[import-untyped]
from scipy.linalg import cho_factor, cho_solve  # type: ignore[import-untyped]

from bil.models import epm_daily as ed

from .config import require_admissible_season
from .v3_inputs import (
    ALL_SKILLS,
    ENRICH_PRENBA_COLS,
    Floats,
    Ints,
    PrismV3Store,
)
from .v3_skills import PrismV3SkillModel

# Fixed basketball standardization scales for Stage-1 Expected Skills (zero future-data dependence)
SKILL_STD_SCALES: dict[str, float] = {
    "p_ftpct": 0.08,
    "p_fg3pct": 0.035,
    "p_fg2pct": 0.05,
    "p_fg2a_100": 3.9,
    "p_fg3a_100": 3.3,
    "p_fta_100": 2.0,
    "p_orb_100": 1.5,
    "p_drb_100": 3.2,
    "p_ast_100": 2.4,
    "p_tov_100": 1.0,
    "p_stl_100": 0.4,
    "p_blk_100": 0.75,
    "p_usg": 0.05,
    "p_pts_100": 6.0,
    "p_tspct": 0.04,
}

# Basketball interaction products (structurally informed by EPM architecture under ADR-0148;
# all coefficients fit exclusively on NBA possession outcomes)
PRODUCT_PAIRS: tuple[tuple[str, str], ...] = (
    ("p_tspct", "p_pts_100"),
    ("p_tspct", "p_ast_100"),
    ("p_tspct", "p_fta_100"),
    ("p_tspct", "p_fg2a_100"),
    ("p_orb_100", "p_fta_100"),
    ("p_ast_100", "p_fg3pct"),
    ("p_fg2pct", "p_fg2pct"),
    ("p_pts_100", "p_pts_100"),
    ("p_orb_100", "p_stl_100"),
    ("p_blk_100", "p_fg2a_100"),
    ("ht", "ht"),
    ("p_fg2a_100", "age"),
    ("p_fg3a_100", "age"),
    ("p_pts_100", "p_fta_100"),
)

BLOCK_NAMES: tuple[str, ...] = ("skills", "counts", "matchups", "enrich", "company")


@dataclass
class PriorDesignSpec:
    """Column slices and group penalty tags for the 5-block PRISM v3 prior matrix."""

    feature_names: list[str]
    penalty_tags: list[str]  # "skills", "curves", "counts", "matchups", "enrich", "company"
    block_slices: dict[str, slice]


@dataclass
class BlockEquations:
    """Coupled Schur-complement block normal equations accumulated for one season."""

    season_end: int
    h_oo: Floats
    h_od: Floats
    h_do: Floats
    h_dd: Floats
    g_o: Floats
    g_d: Floats
    weight: float


def build_prior_features(
    store: PrismV3Store,
    skill_model: PrismV3SkillModel,
    ids: Ints,
    day: int,
    *,
    eval_season: int,
    include_company: bool = False,
    use_tonight: bool = False,
) -> tuple[Floats, PriorDesignSpec, dict[str, Any]]:
    """Build the strictly causal 5-block prior design matrix ``Z`` on ``day``."""
    f = skill_model.predict_at(ids, day, eval_season=eval_season, use_tonight=use_tonight)
    n = len(ids)
    at_idx: Ints = f["at"]
    seen: Floats = f["seen"]
    day_c = int(np.clip(day, 0, len(skill_model.skill_league_by_day) - 1))
    lg_day = skill_model.skill_league_by_day[day_c]

    cols: list[Floats] = []
    names: list[str] = []
    tags: list[str] = []
    slices: dict[str, slice] = {}

    # --- Block 0: Stage-1 Expected Skills + Curves/Products + Bio/Rookie/Experience ---
    b0_start = 0
    z_map: dict[str, Floats] = {}
    z_list: list[Floats] = []
    for i, s in enumerate(ALL_SKILLS):
        z_s = np.clip((f[s] - lg_day[i]) / SKILL_STD_SCALES[s], -4.5, 4.5)
        z_map[s] = z_s
        z_list.append(z_s)
        cols.append(z_s)
        names.append(f"sk_{s}")
        tags.append("skills")
    z_mat = np.column_stack(z_list)  # n x 15

    # Bio, minutes, age, experience, and explicit rookie offsets (low penalty = core skills group)
    age_s = (f["age"] - 27.0) / 4.0
    z_map["age"] = np.clip(age_s, -4.0, 4.0)
    z_map["ht"] = np.clip(f["t0"], -4.0, 4.0)
    core_bio: list[tuple[str, Floats]] = [
        ("minutes_30", (f["minutes_30"] - 20.0) / 10.0),
        ("minutes_400", (f["minutes_400"] - 20.0) / 10.0),
        ("age", age_s),
        ("age_sq", np.clip(age_s**2, 0.0, 12.0)),
        ("seen_log", np.log(seen + 100.0) - 7.5),
        ("new_100", 100.0 / (seen + 100.0)),
        ("new_1000", 1000.0 / (seen + 1000.0)),
        ("new_5000", 5000.0 / (seen + 5000.0)),
        *((f"t{ti}", f[f"t{ti}"]) for ti in range(10)),
        ("rookie_draft", f["t7"] * f["t5"]),
        ("rookie_ht", f["t7"] * f["t0"]),
    ]
    for nm, arr in core_bio:
        cols.append(arr)
        names.append(nm)
        tags.append("skills")

    # Nonlinear hinges, fresh-player skill interactions, and basketball products ("curves" penalty)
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
    for a_k, b_k in PRODUCT_PAIRS:
        cols.append(np.clip(z_map[a_k] * z_map[b_k], -8.0, 8.0))
        names.append(f"prod_{a_k}_x_{b_k}")
        tags.append("curves")
    slices["skills"] = slice(b0_start, len(cols))

    # --- Blocks 1 & 2: Hidden counts (group 1 = counts, group 3 = matchups) via ed.padded ---
    h_day_c = int(np.clip(day, 0, len(store._hidden_league_rate) - 1))
    h_rate = store._hidden_league_rate[h_day_c].astype(np.float64)
    h_per = store._hidden_per
    s1k = ed.taken(store.get_sum("hidden-1000"), at_idx)
    s4k = ed.taken(store.get_sum("hidden-4000"), at_idx)

    for grp_id, blk_name in ((1, "counts"), (3, "matchups")):
        b_start = len(cols)
        idx_g = np.flatnonzero(store.hidden_groups == grp_id).tolist()
        for j in idx_g:
            pad_j = max(1000.0 * float(h_per[j]), 1e-6)
            r_j = float(h_rate[j])
            nm_j = store.hidden_names[j]
            v1k = ed.padded(s1k[:, 2 * j], s1k[:, 2 * j + 1], np.full(n, r_j), np.full(n, pad_j))
            v4k = ed.padded(s4k[:, 2 * j], s4k[:, 2 * j + 1], np.full(n, r_j), np.full(n, pad_j))
            cols.append(v1k)
            names.append(f"{nm_j}_1k")
            tags.append(blk_name)
            cols.append(v4k)
            names.append(f"{nm_j}_4k")
            tags.append(blk_name)
        slices[blk_name] = slice(b_start, len(cols))

    # --- Block 3: Pre-NBA & prior-season Synergy/Tracking enrichment (enrich_v2) ---
    b3_start = len(cols)
    if store.cfg.use_enrich_block and len(store.enrich_cols) > 0:
        enr = store.lookup_enrich(ids, day)
        n_pre = len(ENRICH_PRENBA_COLS)
        fade_pre = 2000.0 / (seen + 2000.0)
        enr[:, :n_pre] *= fade_pre[:, None]
        for j, cname in enumerate(store.enrich_cols):
            cols.append(enr[:, j])
            names.append(f"enr_{cname}")
            tags.append("enrich")
    slices["enrich"] = slice(b3_start, len(cols))

    # --- Block 4: Pass-2 strictly causal company-kept & matchup quality ---
    b4_start = len(cols)
    if (
        include_company
        and store._company_league_rate is not None
        and store._company_per is not None
    ):
        c_day_c = int(np.clip(day, 0, len(store._company_league_rate) - 1))
        c_rate = store._company_league_rate[c_day_c].astype(np.float64)
        c_per = store._company_per
        c1k = ed.taken(store.get_sum("company-1000"), at_idx)
        c4k = ed.taken(store.get_sum("company-4000"), at_idx)
        for j, nm_j in enumerate(store.company_names):
            pad_j = max(1000.0 * float(c_per[j]), 1e-6)
            r_j = float(c_rate[j])
            v1k = ed.padded(c1k[:, 2 * j], c1k[:, 2 * j + 1], np.full(n, r_j), np.full(n, pad_j))
            v4k = ed.padded(c4k[:, 2 * j], c4k[:, 2 * j + 1], np.full(n, r_j), np.full(n, pad_j))
            cols.append(v1k)
            names.append(f"{nm_j}_1k")
            tags.append("company")
            cols.append(v4k)
            names.append(f"{nm_j}_4k")
            tags.append("company")
    slices["company"] = slice(b4_start, len(cols))

    z_out = np.column_stack(cols) if cols else np.zeros((n, 0), dtype=np.float64)
    spec = PriorDesignSpec(feature_names=names, penalty_tags=tags, block_slices=slices)
    return z_out, spec, f


def compute_season_block_equations(
    store: PrismV3Store,
    skill_model: PrismV3SkillModel,
    season_end: int,
    day_pieces_s: dict[int, ed.Day],
    all_ids: Ints,
    *,
    include_company: bool = False,
) -> tuple[BlockEquations, PriorDesignSpec]:
    """Compute exact GLS / Schur-complement prior normal equations over ``K`` causal blocks."""
    require_admissible_season(season_end, phase=store.cfg.phase)
    dates_s = sorted(day_pieces_s)
    k_blocks = max(1, int(store.cfg.prior_blocks_per_season))
    chunks = [
        arr.tolist() for arr in np.array_split(dates_s, min(k_blocks, len(dates_s))) if len(arr)
    ]
    lam_o = float(store.cfg.prior_lambda_poss_off)
    lam_d = float(store.cfg.prior_lambda_poss_def)
    n_all = len(all_ids)
    first_seat = ed.CONTEXT + 1  # 4 (context=3 + 1 season level)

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
        # Identify players appearing in this block
        seen_mask = np.zeros(first_seat + 2 * n_all, dtype=bool)
        for d in blk_days:
            seen_mask[day_pieces_s[d].columns] = True
        who_idx = np.flatnonzero(
            seen_mask[first_seat : first_seat + n_all] | seen_mask[first_seat + n_all :]
        )
        n_b = len(who_idx)
        if n_b == 0:
            continue
        wide = first_seat  # 4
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

        # Strictly pre-block features (day < start_day, ZERO same-block leakage!)
        who_pids = all_ids[who_idx]
        z_b, spec_b, _ = build_prior_features(
            store,
            skill_model,
            who_pids,
            start_day,
            eval_season=season_end,
            include_company=include_company,
            use_tonight=False,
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

        # Factor M = G + diag([1e-3]*wide, [lam_o]*n_b, [lam_d]*n_b)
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
        z_empty, spec_ref, _ = build_prior_features(
            store,
            skill_model,
            np.empty(0, dtype=np.int64),
            int(np.min(store.day)),
            eval_season=season_end,
            include_company=include_company,
            use_tonight=False,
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


def solve_prior_weights_for_season(
    store: PrismV3Store,
    season_eqs: dict[int, BlockEquations],
    spec: PriorDesignSpec,
    eval_season: int,
    *,
    min_info_floor: float = 100.0,
) -> tuple[Floats, Floats]:
    """Solve coupled ``(b_off, b_def)`` strictly from completed seasons ``y < eval_season``."""
    require_admissible_season(eval_season, phase=store.cfg.phase)
    p = len(spec.feature_names)
    train_seasons = sorted(y for y in season_eqs if y < eval_season and season_eqs[y].weight > 0.0)
    if not train_seasons:
        return np.zeros(p, dtype=np.float64), np.zeros(p, dtype=np.float64)

    hl = float(store.cfg.prior_season_half_life)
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

    cfg = store.cfg
    pen_map_o = {
        "skills": cfg.pull_b_skills_off,
        "curves": cfg.pull_b_curves_off,
        "counts": cfg.pull_b_counts_off,
        "matchups": cfg.pull_b_matchup_off,
        "enrich": cfg.pull_b_enrich_off,
        "company": cfg.pull_b_company_off,
    }
    pen_map_d = {
        "skills": cfg.pull_b_skills_def,
        "curves": cfg.pull_b_curves_def,
        "counts": cfg.pull_b_counts_def,
        "matchups": cfg.pull_b_matchup_def,
        "enrich": cfg.pull_b_enrich_def,
        "company": cfg.pull_b_company_def,
    }
    pull_o = np.array([pen_map_o[t] for t in spec.penalty_tags], dtype=np.float64)
    pull_d = np.array([pen_map_d[t] for t in spec.penalty_tags], dtype=np.float64)

    h_full = np.block([[h_oo, h_od], [h_do, h_dd]])
    # Symmetrize floating-point noise cleanly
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


def solve_season_daily(
    store: PrismV3Store,
    skill_model: PrismV3SkillModel,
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
    """Emit daily Stage-2B pulled-prior ratings + exact 5-block attribution for ``eval_season``."""
    require_admissible_season(eval_season, phase=store.cfg.phase)
    cfg = store.cfg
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

    who_idx, steps = ed.walk(
        past_seasons,
        dates,
        eval_season,
        len(all_ids),
        cfg.half_life_fast_days,
        cfg.summer_fade_days,
    )
    who_pids = all_ids[who_idx]
    n_who = len(who_pids)
    pull_fast = (float(cfg.pull_u_fast_off_share), float(cfg.pull_u_fast_def_share))

    frames: list[pd.DataFrame] = []
    for day, g_mat, right in steps:
        rostered = store.rostered_on_window(day, lookback_days=cfg.rostered_lookback_days)
        extra_pids = np.setdiff1d(rostered, who_pids)
        cand_pids = np.concatenate([who_pids, extra_pids]) if len(extra_pids) else who_pids

        z_mat, spec, f_dict = build_prior_features(
            store,
            skill_model,
            cand_pids,
            day,
            eval_season=eval_season,
            include_company=include_company,
            use_tonight=cfg.use_tonight_in_prior,
        )
        n_c = len(cand_pids)
        blk_o: dict[str, Floats] = {}
        blk_d: dict[str, Floats] = {}
        raw_prior_o = np.zeros(n_c, dtype=np.float64)
        raw_prior_d = np.zeros(n_c, dtype=np.float64)
        for bname in BLOCK_NAMES:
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
            solved = ed.ratings(g_mat, right, prior_who, pull_fast)
            raw_off[:n_who] = solved[:, 0]
            raw_def[:n_who] = solved[:, 1]

        off_rapm = raw_off - raw_prior_o
        def_rapm = raw_def - raw_prior_d

        # Strictly causal minutes-weighted league centering over currently active players
        active_c = (f_dict["seen"] > 0.0) & (f_dict["gap"] <= 45.0)
        if not active_c.any():
            active_c = np.ones(n_c, dtype=bool)
        w_c = np.maximum(f_dict["minutes_30"][active_c], 1.0)
        off_center = float(np.average(raw_off[active_c], weights=w_c))
        def_center = float(np.average(raw_def[active_c], weights=w_c))

        off_prior = raw_prior_o - off_center
        def_prior = raw_prior_d - def_center
        off_final = off_prior + off_rapm
        def_final = def_prior + def_rapm

        # Emit currently rostered + recently active players (avoid bloated 9-year-retired rows!)
        emit_mask = np.isin(cand_pids, rostered) | active_c
        if not emit_mask.any():
            emit_mask = np.ones(n_c, dtype=bool)
        em = np.flatnonzero(emit_mask)

        df_day = pd.DataFrame(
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
                "off_blk_enrich": blk_o["enrich"][em],
                "off_blk_company": blk_o["company"][em],
                "def_blk_skills": blk_d["skills"][em],
                "def_blk_counts": blk_d["counts"][em],
                "def_blk_matchups": blk_d["matchups"][em],
                "def_blk_enrich": blk_d["enrich"][em],
                "def_blk_company": blk_d["company"][em],
                "p_usg": f_dict["p_usg"][em],
                "p_tov_100": f_dict["p_tov_100"][em],
                "p_fg3a_100": f_dict["p_fg3a_100"][em],
                "p_pts_100": f_dict["p_pts_100"][em],
                "seen": f_dict["seen"][em],
                "mp": f_dict["minutes_30"][em],
            }
        )
        frames.append(df_day)

    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


@dataclass
class PrismV3PipelineResult:
    """Artifacts from a full PRISM v3 run (Pass 1 + optional Pass 2)."""

    ratings: pd.DataFrame
    prior_weights: dict[int, tuple[Floats, Floats]]
    spec: PriorDesignSpec
    season_eqs: dict[int, BlockEquations]


def run_prism_v3(
    store: PrismV3Store,
    eval_seasons: list[int],
    *,
    skill_model: PrismV3SkillModel | None = None,
    day_pieces_by_season: dict[int, dict[int, ed.Day]] | None = None,
    all_ids: Ints | None = None,
) -> PrismV3PipelineResult:
    """Run full strictly causal PRISM v3 pipeline (Stage 1 -> Pass 1 -> Pass 2 company-kept)."""
    cfg = store.cfg
    require_admissible_season(cfg.max_season_end, phase=cfg.phase)
    for es in eval_seasons:
        require_admissible_season(es, phase=cfg.phase)

    sm = PrismV3SkillModel.fit_walk_forward(store) if skill_model is None else skill_model
    ids_u = store.all_panel_player_ids() if all_ids is None else all_ids
    if day_pieces_by_season is None:
        dp_map = {
            y: store.load_season_panel_days(y, ids_u)
            for y in range(cfg.first_season_end, cfg.max_season_end + 1)
        }
    else:
        dp_map = day_pieces_by_season

    # Pass 1: build season block equations (without company-kept) across all seasons <= max_eval
    max_eval = max(eval_seasons)
    p1_eqs: dict[int, BlockEquations] = {}
    p1_spec: PriorDesignSpec | None = None
    for y in range(cfg.first_season_end, max_eval):
        if y in dp_map and dp_map[y]:
            eq_y, spec_y = compute_season_block_equations(
                store, sm, y, dp_map[y], ids_u, include_company=False
            )
            p1_eqs[y] = eq_y
            p1_spec = spec_y
    assert p1_spec is not None

    if not cfg.use_company_kept:
        p1_weights = {
            es: solve_prior_weights_for_season(store, p1_eqs, p1_spec, es) for es in eval_seasons
        }
        parts = [
            solve_season_daily(
                store,
                sm,
                dp_map,
                ids_u,
                es,
                p1_weights[es][0],
                p1_weights[es][1],
                include_company=False,
                stride_days=cfg.daily_stride_pass2,
            )
            for es in eval_seasons
        ]
        return PrismV3PipelineResult(
            ratings=pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(),
            prior_weights=p1_weights,
            spec=p1_spec,
            season_eqs=p1_eqs,
        )

    # Emit Pass-1 weekly/stride-6 causal ratings across all seasons <= max_eval to feed Pass-2 company!
    p1_parts: list[pd.DataFrame] = []
    for y in range(cfg.first_season_end, max_eval + 1):
        if y not in dp_map or not dp_map[y]:
            continue
        bo_y, bd_y = solve_prior_weights_for_season(store, p1_eqs, p1_spec, y)
        df_y = solve_season_daily(
            store,
            sm,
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
    p1_df = pd.concat(p1_parts, ignore_index=True)
    store.attach_pass1_company(p1_df)

    # Pass 2: rebuild season block equations WITH strictly causal company-kept!
    p2_eqs: dict[int, BlockEquations] = {}
    p2_spec: PriorDesignSpec | None = None
    for y in range(cfg.first_season_end, max_eval):
        if y in dp_map and dp_map[y]:
            eq_y, spec_y = compute_season_block_equations(
                store, sm, y, dp_map[y], ids_u, include_company=True
            )
            p2_eqs[y] = eq_y
            p2_spec = spec_y
    assert p2_spec is not None

    p2_weights = {
        es: solve_prior_weights_for_season(store, p2_eqs, p2_spec, es) for es in eval_seasons
    }
    p2_parts = [
        solve_season_daily(
            store,
            sm,
            dp_map,
            ids_u,
            es,
            p2_weights[es][0],
            p2_weights[es][1],
            include_company=True,
            stride_days=cfg.daily_stride_pass2,
        )
        for es in eval_seasons
    ]
    return PrismV3PipelineResult(
        ratings=pd.concat(p2_parts, ignore_index=True) if p2_parts else pd.DataFrame(),
        prior_weights=p2_weights,
        spec=p2_spec,
        season_eqs=p2_eqs,
    )
