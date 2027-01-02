"""Strictly causal multi-scale Expected Skills, tracking, matchups, and company-kept for PRISM v2 (#1067).

Causality invariant (zero same-day participation leak):
- Every per-game cumulative timeline (box/skills, role/minutes, game-by-game tracking/hustle,
  game-by-game matchups, and Pass-2 company-kept) transitions strictly AFTER completed game
  day ``d_k`` via ``valid_from_day = d_k + 1``. Querying ``lookup_at_day(pids, d)`` returns
  the exact same feature vector whether or not the player plays on day ``d``.
- Annual/pre-NBA enrichment (``enrich_v2_2027.parquet``) is stored on its own pre-game
  roster-date timeline with explicit era & coverage masks and causal per-season z-scoring.

Feature group IDs (for group-specific ridge penalties in Stage A):
- ``0``: Core Expected Skills (per-100-poss), role/minutes, demographics, aging, curves, interactions
- ``1``: Game-by-game tracking/hustle (2013-14..2026-27) + annual enrich_v2 (Synergy/shots/drives)
- ``2``: Pre-NBA rookies (NCAA, Euroleague, G League, Combine, Draft), gated by rookie decay
- ``3``: Game-by-game defensive matchups (2017-18..2026-27: guarded stars/pos/rating/shots/switches)
- ``4``: Pass-2 causal company-kept opponent/teammate quality (1996-97..2026-27)
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd  # type: ignore[import-untyped]

from .config import PrismConfig, require_admissible_season

EPOCH_ORD = 719163  # date(1970, 1, 1).toordinal()

# Stat-specific memory hierarchy informed by EPM audit (m15-epm-audit.md):
# (long_half, pad, short_half, is_days)
# Percentages use slow day-clocks (especially 3P% and FT%); per-100 counts use possession clocks.
SKILL_CLOCKS: dict[str, tuple[float, float, float, bool]] = {
    "ft_pct": (2400.0, 20.0, 240.0, True),
    "fg3_pct": (1800.0, 100.0, 360.0, True),
    "fg2_pct": (420.0, 75.0, 80.0, True),
    "ts_pct": (600.0, 140.0, 100.0, True),
    "fg2a_100": (1400.0, 140.0, 320.0, False),
    "fg3a_100": (1200.0, 120.0, 280.0, False),
    "fta_100": (2200.0, 240.0, 450.0, False),
    "pts_100": (1800.0, 260.0, 400.0, False),
    "usg": (1000.0, 180.0, 240.0, False),
    "orb_100": (3500.0, 260.0, 450.0, False),
    "drb_100": (4500.0, 260.0, 500.0, False),
    "ast_100": (3200.0, 220.0, 380.0, False),
    "tov_100": (2800.0, 300.0, 500.0, False),
    "stl_100": (6000.0, 450.0, 750.0, False),
    "blk_100": (3200.0, 320.0, 450.0, False),
    "pf_100": (2600.0, 280.0, 480.0, False),
}

# Core skills that get symmetric tail hinges max(z - 1, 0) and max(-1 - z, 0)
CURVE_SKILLS: tuple[str, ...] = (
    "pts_100",
    "ts_pct",
    "ast_100",
    "tov_100",
    "orb_100",
    "drb_100",
    "stl_100",
    "blk_100",
    "fg3a_100",
    "fg3_pct",
)

# Era & coverage rules for enrich_v2 annual/rookie columns
SHOT_LOC_COLS: tuple[str, ...] = (
    "rim_freq",
    "mid_freq",
    "corner_3",
    "abovebreak",
    "rim_making",
    "mid_making",
    "corner_making",
    "above_making",
)
ANNUAL_TRACKING_COLS: tuple[str, ...] = (
    "drives_creation",
    "drives_ast36",
    "drive_eff",
    "catch_shoot",
    "catch_eff",
    "pull_up",
    "pull_eff",
    "passing_gravity",
    "secondary_ast",
    "pass_vol",
    "poss_time",
    "elbow",
    "frontcourt",
    "oreb_contested",
    "dreb_contested",
    "oreb_conversion",
    "dreb_conversion",
    "post_volume",
    "post_passing",
    "paint_volume",
    "paint_scoring",
    "overall_d",
    "perim_3pt_d",
    "two_d",
    "rim_d",
    "paint_d",
    "deep_d",
)
SYNERGY_COLS: tuple[str, ...] = (
    "iso_o",
    "iso_d",
    "pnr_o",
    "pnr_d",
    "iso_share",
    "roll_share",
    "transition_share",
    "offscreen_share",
)
ROLLING_XPTS_COLS: tuple[str, ...] = (
    "live_tov36",
    "dead_tov36",
    "rim_fouls36",
    "shoot_fouls36",
    "xpts_delta",
    "pace_impact",
)
TRACKING_ENRICH_COLS: tuple[str, ...] = (
    *ANNUAL_TRACKING_COLS,
    *SHOT_LOC_COLS,
    *SYNERGY_COLS,
    *ROLLING_XPTS_COLS,
)

EU_ROOKIE_COLS: tuple[str, ...] = ("eu_min", "eu_pts", "eu_creation", "eu_stocks")
GL_ROOKIE_COLS: tuple[str, ...] = ("gl_min", "gl_pts", "gl_creation", "gl_stocks")
COLLEGE_ROOKIE_COLS: tuple[str, ...] = (
    "college_min",
    "college_pts",
    "college_creation",
    "college_stocks",
    "college_3",
)
COMBINE_ROOKIE_COLS: tuple[str, ...] = (
    "height_delta",
    "weight_delta",
    "span_delta",
    "reach_delta",
    "hand_delta",
    "vert_delta",
    "agility_delta",
    "sprint_delta",
    "combine_flag",
)
ROOKIE_ENRICH_COLS: tuple[str, ...] = (
    *EU_ROOKIE_COLS,
    *GL_ROOKIE_COLS,
    *COLLEGE_ROOKIE_COLS,
    *COMBINE_ROOKIE_COLS,
    "draft_strength",
)

COVERAGE_AUX_COLS: tuple[str, ...] = (
    "prior_seasons",
    "tracked_games",
    "hustle_games",
    "xpts_games",
)


@dataclass
class CausalFeatureTable:
    """Strictly causal as-of player feature store indexed by ``valid_from_day``.

    - ``z_skills`` is indexed by ``key = player_id * 1_000_000 + valid_from_day``
      (``valid_from_day = d_k + 1`` after completed game ``d_k``).
    - ``z_enrich`` (annual enrichment + Pre-NBA rookie blocks) is indexed separately on
      ``enrich_v2_2027.parquet``'s pre-game roster-date timeline.
    - ``raw_lineup_skills`` stores causal unstandardized ``(usg, tov_100, fg3a_100)`` aligned
      with ``key`` for the downstream game margin head.
    """

    # Primary post-game timeline (skills, role/minutes, game tracking, matchups, company-kept)
    player_id: np.ndarray  # int64
    valid_from_day: np.ndarray  # int32
    key: np.ndarray  # int64: player_id * 1_000_000 + valid_from_day
    z_skills: np.ndarray  # float32, shape (N_s, P_s)
    rookie_decay: np.ndarray  # float32, shape (N_s,)
    skills_names: tuple[str, ...]
    skills_group_id: np.ndarray  # int8

    # Annual enrichment + rookie timeline (pre-game roster dates from enrich_v2)
    enrich_pid: np.ndarray  # int64
    enrich_day: np.ndarray  # int32
    enrich_key: np.ndarray  # int64
    z_enrich: np.ndarray  # float32, shape (N_e, P_e)
    enrich_names: tuple[str, ...]
    enrich_group_id: np.ndarray  # int8 (1=enrich, 2=rookie)

    # Game-day index for attaching company-kept features cleanly
    game_pid: np.ndarray  # int64
    game_day: np.ndarray  # int32
    game_season: np.ndarray  # int32
    game_key: np.ndarray  # int64

    # Causal unstandardized (usg, tov_100, fg3a_100) aligned with key for game head
    raw_lineup_skills: np.ndarray | None = None  # float32, shape (N_s, 3)

    @property
    def n_features(self) -> int:
        return int(self.z_skills.shape[1] + self.z_enrich.shape[1])

    @property
    def feature_names(self) -> tuple[str, ...]:
        return (*self.skills_names, *self.enrich_names)

    @property
    def group_id(self) -> np.ndarray:
        return np.concatenate([self.skills_group_id, self.enrich_group_id])

    def lookup_at_day(self, pids: np.ndarray, day: int) -> np.ndarray:
        """Return strictly causal as-of features on ``day`` (invariant to playing on ``day``)."""
        p_arr = pids.astype(np.int64)
        n = len(p_arr)
        p_s = self.z_skills.shape[1]
        p_e = self.z_enrich.shape[1]
        out = np.zeros((n, p_s + p_e), dtype=np.float64)
        if n == 0:
            return out

        want = p_arr * 1_000_000 + int(day)
        at_s = np.searchsorted(self.key, want, side="right") - 1
        valid_s = (at_s >= 0) & (self.player_id[np.maximum(at_s, 0)] == p_arr)
        if valid_s.any():
            out[valid_s, :p_s] = self.z_skills[at_s[valid_s]]
        r_dec = np.where(valid_s, self.rookie_decay[np.maximum(at_s, 0)], 1.0)

        if p_e > 0 and len(self.enrich_key) > 0:
            at_e = np.searchsorted(self.enrich_key, want, side="right") - 1
            valid_e = (at_e >= 0) & (self.enrich_pid[np.maximum(at_e, 0)] == p_arr)
            if valid_e.any():
                blk = self.z_enrich[at_e[valid_e]].astype(np.float64)
                rk_mask = self.enrich_group_id == 2
                if rk_mask.any():
                    blk[:, rk_mask] *= r_dec[valid_e, None]
                out[valid_e, p_s:] = blk
        return out

    def lookup_lineup_skills_at_day(self, pids: np.ndarray, days: np.ndarray) -> np.ndarray:
        """Vectorized lookup of causal unstandardized ``(usg, tov_100, fg3a_100)``."""
        fallbacks = np.array([0.18, 2.5, 5.5], dtype=np.float64)
        out = np.broadcast_to(fallbacks, (len(pids), 3)).copy()
        if self.raw_lineup_skills is None or len(pids) == 0:
            return out
        want = pids.astype(np.int64) * 1_000_000 + days.astype(np.int64)
        at = np.searchsorted(self.key, want, side="right") - 1
        valid = (at >= 0) & (self.player_id[np.maximum(at, 0)] == pids.astype(np.int64))
        if valid.any():
            out[valid] = self.raw_lineup_skills[at[valid]]
        return out

    def lookup_game_rows(self, pids: np.ndarray, days: np.ndarray) -> np.ndarray:
        """Exact lookup into ``game_key`` for arrays of ``(pids, days)``."""
        want = pids.astype(np.int64) * 1_000_000 + days.astype(np.int64)
        at = np.searchsorted(self.game_key, want)
        hit = (at < len(self.game_key)) & (
            self.game_key[np.minimum(at, len(self.game_key) - 1)] == want
        )
        return np.where(hit, at, -1)


def _ewma_post_game(
    player_id: np.ndarray,
    clock_vals: np.ndarray,
    num: np.ndarray,
    den: np.ndarray,
    half: float,
    is_days: bool,
    day_ord: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """Cumulative decayed (num, den) strictly AFTER each completed game date ``d_k``."""
    n = len(player_id)
    out_num = np.zeros(n, dtype=np.float64)
    out_den = np.zeros(n, dtype=np.float64)
    if n == 0:
        return out_num, out_den

    starts = np.flatnonzero(np.r_[True, player_id[1:] != player_id[:-1]])
    ends = np.r_[starts[1:], n]
    inv_half = 1.0 / float(half)

    for a, b in zip(starts.tolist(), ends.tolist(), strict=True):
        c_num = 0.0
        c_den = 0.0
        prev_c = clock_vals[a] if is_days else 0.0
        i = a
        while i < b:
            d_i = day_ord[i]
            j = i + 1
            while j < b and day_ord[j] == d_i:
                j += 1
            if is_days:
                if i > a:
                    dt = float(clock_vals[i] - prev_c)
                    if dt > 0.0:
                        fade = float(np.exp2(-dt * inv_half))
                        c_num *= fade
                        c_den *= fade
                c_num += float(num[i:j].sum())
                c_den += float(den[i:j].sum())
                prev_c = clock_vals[i]
            else:
                dm = float(clock_vals[i:j].sum())
                if dm > 0.0:
                    fade = float(np.exp2(-dm * inv_half))
                    c_num = c_num * fade + float(num[i:j].sum())
                    c_den = c_den * fade + float(den[i:j].sum())
            out_num[i:j] = c_num
            out_den[i:j] = c_den
            i = j
    return out_num, out_den


def _causal_expanding_league_rate(
    day_ord: np.ndarray,
    num: np.ndarray,
    den: np.ndarray,
    prior_rate: float,
    prior_den: float = 50_000.0,
) -> np.ndarray:
    """Strictly causal expanding league-wide rate using only games with ``day <= d``."""
    order = np.argsort(day_ord, kind="stable")
    d_s = day_ord[order]
    n_s = num[order]
    dn_s = den[order]
    uniq_days, idx_first = np.unique(d_s, return_index=True)
    day_num = np.add.reduceat(n_s, idx_first)
    day_den = np.add.reduceat(dn_s, idx_first)
    cum_num = np.cumsum(day_num)
    cum_den = np.cumsum(day_den)
    rates_by_day = (cum_num + prior_den * prior_rate) / (cum_den + prior_den)
    day_pos = np.searchsorted(uniq_days, day_ord)
    out: np.ndarray = rates_by_day[day_pos]
    return out


def _causal_standardize_per_season(
    values: np.ndarray,
    day_ord: np.ndarray,
    season_end: np.ndarray,
    *,
    clip: float = 5.0,
    min_obs: int = 200,
    prior_n: float = 500.0,
) -> np.ndarray:
    """Strictly causal per-season z-score using ONLY rows with ``day < d``."""
    n, p = values.shape
    out = np.zeros((n, p), dtype=np.float32)
    if p == 0 or n == 0:
        return out

    seasons_u = np.unique(season_end)
    for j in range(p):
        col = values[:, j].astype(np.float64)
        finite = np.isfinite(col)
        if not finite.any():
            continue

        prev_mean = 0.0
        prev_var = 1.0
        has_prev = False

        for s in seasons_u.tolist():
            s_idx = np.flatnonzero(season_end == s)
            if len(s_idx) == 0:
                continue
            d_s = day_ord[s_idx]
            c_s = col[s_idx]
            f_s = finite[s_idx]
            if not f_s.any():
                continue

            order = np.argsort(d_s, kind="stable")
            d_ord = d_s[order]
            f_ord = f_s[order]
            v_ord = np.where(f_ord, c_s[order], 0.0)
            v2_ord = np.where(f_ord, v_ord * v_ord, 0.0)

            uniq_d, first_d = np.unique(d_ord, return_index=True)
            day_cnt = np.add.reduceat(f_ord.astype(np.float64), first_d)
            day_sum = np.add.reduceat(v_ord, first_d)
            day_sum2 = np.add.reduceat(v2_ord, first_d)

            cum_cnt = np.r_[0.0, np.cumsum(day_cnt)[:-1]]
            cum_sum = np.r_[0.0, np.cumsum(day_sum)[:-1]]
            cum_sum2 = np.r_[0.0, np.cumsum(day_sum2)[:-1]]

            if has_prev:
                eff_cnt = cum_cnt + prior_n
                mean_d = (cum_sum + prior_n * prev_mean) / eff_cnt
                m2_d = (cum_sum2 + prior_n * (prev_var + prev_mean * prev_mean)) / eff_cnt
                var_d = np.maximum(m2_d - mean_d * mean_d, 1e-6)
                ready_d = np.ones_like(cum_cnt, dtype=bool)
            else:
                ready_d = cum_cnt >= min_obs
                denom = np.maximum(cum_cnt, 1.0)
                mean_d = np.where(ready_d, cum_sum / denom, 0.0)
                var_d = np.where(ready_d, np.maximum(cum_sum2 / denom - mean_d * mean_d, 1e-6), 1.0)

            sd_d = np.sqrt(var_d)
            pos = np.searchsorted(uniq_d, d_s)
            ok = ready_d[pos] & f_s
            if ok.any():
                z_s = np.where(ok, np.clip((c_s - mean_d[pos]) / sd_d[pos], -clip, clip), 0.0)
                out[s_idx, j] = z_s.astype(np.float32)

            tot_cnt = float(day_cnt.sum())
            if tot_cnt >= min_obs:
                s_mean = float(day_sum.sum()) / tot_cnt
                s_var = max(float(day_sum2.sum()) / tot_cnt - s_mean * s_mean, 1e-6)
                prev_mean, prev_var, has_prev = s_mean, s_var, True
    return out


def _compute_panel_player_possessions(
    panels_dir: Path,
    game_key: np.ndarray,
    first_season: int,
    max_season: int,
) -> tuple[np.ndarray, np.ndarray]:
    """Extract exact per-(player, day) offensive and defensive possessions from PBP panels."""
    n = len(game_key)
    off_p = np.zeros(n, dtype=np.float64)
    def_p = np.zeros(n, dtype=np.float64)
    for s in range(first_season, max_season + 1):
        p = panels_dir / f"{s - 1}.npz"
        if not p.exists():
            continue
        with np.load(p) as z:
            p_idx = z["idx"]
            days = z["day"][p_idx].astype(np.int64)
            w = z["ft"].astype(np.float64)
            off = z["off"].astype(np.int64)
            defn = z["defn"].astype(np.int64)
        for arr, target in ((off, off_p), (defn, def_p)):
            keys = (arr * 1_000_000 + days[:, None]).ravel()
            ws = np.repeat(w, 5)
            at = np.searchsorted(game_key, keys)
            hit = (at < n) & (game_key[np.minimum(at, n - 1)] == keys)
            if hit.any():
                np.add.at(target, at[hit], ws[hit])
    return off_p, def_p


def _build_game_tracking_hustle_block(
    repo_root: Path,
    pids: np.ndarray,
    days: np.ndarray,
    seasons: np.ndarray,
    valid_from: np.ndarray,
    off_poss: np.ndarray,
    def_poss: np.ndarray,
    game_key: np.ndarray,
    cfg: PrismConfig,
) -> tuple[np.ndarray, list[str], np.ndarray]:
    """Build strictly causal game-by-game tracking & hustle EWMAs (2013-14 .. 2026-27)."""
    trk_path = repo_root / "data/processed/boxscore-tracking-672/mirror-v3/player_game.parquet"
    if not trk_path.exists():
        return np.empty((len(pids), 0), dtype=np.float32), [], np.empty(0, dtype=np.int8)

    trk_cols = [
        "trk_touches",
        "trk_passes",
        "trk_secondary_assists",
        "trk_free_throw_assists",
        "trk_rebound_chances_offensive",
        "trk_rebound_chances_defensive",
        "trk_contested_field_goals_made",
        "trk_contested_field_goals_attempted",
        "trk_uncontested_field_goals_made",
        "trk_uncontested_field_goals_attempted",
        "trk_defended_at_rim_field_goals_made",
        "trk_defended_at_rim_field_goals_attempted",
        "trk_distance",
    ]
    hus_cols = [
        "hus_contested_shots",
        "hus_contested_shots_2pt",
        "hus_contested_shots_3pt",
        "hus_deflections",
        "hus_charges_drawn",
        "hus_screen_assists",
        "hus_loose_balls_recovered_offensive",
        "hus_loose_balls_recovered_defensive",
        "hus_offensive_box_outs",
        "hus_defensive_box_outs",
    ]
    all_cols = trk_cols + hus_cols
    sel_sql = ", ".join(f'coalesce("{c}"::DOUBLE, 0.0) AS "{c}"' for c in all_cols)
    with duckdb.connect(config={"threads": 4}) as db:
        tdf = db.execute(
            f"""
            SELECT person_id::BIGINT AS player_id,
                   (date_diff('day', DATE '1970-01-01', game_date::DATE) + {EPOCH_ORD})::INT AS day_ord,
                   {sel_sql}
            FROM read_parquet(?)
            WHERE game_date IS NOT NULL AND game_date <= make_date(?, 10, 12)
            """,
            [str(trk_path), cfg.max_season_end],
        ).df()

    # Collapse per (player_id, day_ord)
    tdf = tdf.groupby(["player_id", "day_ord"], as_index=False)[all_cols].sum()
    t_key = tdf["player_id"].to_numpy(np.int64) * 1_000_000 + tdf["day_ord"].to_numpy(np.int64)
    ord_t = np.argsort(t_key, kind="stable")
    t_key_s = t_key[ord_t]
    n = len(pids)
    at = np.searchsorted(t_key_s, game_key)
    hit = (at < len(t_key_s)) & (t_key_s[np.minimum(at, len(t_key_s) - 1)] == game_key)
    src_idx = np.where(hit, ord_t[np.minimum(at, len(t_key_s) - 1)], -1)

    mat = np.zeros((n, len(all_cols)), dtype=np.float64)
    if hit.any():
        mat[hit] = tdf[all_cols].to_numpy(np.float64)[src_idx[hit]]
    col_map = {c: mat[:, i] for i, c in enumerate(all_cols)}

    # Per-game presence masks: tracking recorded if trk_touches > 0, hustle if hus_contested_shots > 0
    # (aggregate by day to avoid dropping a player who legitimately had 0 contests in a tracked game)
    day_trk_sum = np.bincount(days - days.min(), weights=col_map["trk_touches"])
    day_hus_sum = np.bincount(days - days.min(), weights=col_map["hus_contested_shots"])
    has_trk = hit & (day_trk_sum[days - days.min()] > 0.0) & (seasons >= 2014)
    has_hus = hit & (day_hus_sum[days - days.min()] > 0.0) & (seasons >= 2016)

    avg_poss = 0.5 * (off_poss + def_poss)
    trk_den = np.where(has_trk, avg_poss, 0.0)
    trk_def_den = np.where(has_trk, def_poss, 0.0)
    trk_off_den = np.where(has_trk, off_poss, 0.0)
    hus_def_den = np.where(has_hus, def_poss, 0.0)
    hus_off_den = np.where(has_hus, off_poss, 0.0)

    # Pairs: (name, num, den, prior_rate, pad_short, pad_long, era_start)
    specs: list[tuple[str, np.ndarray, np.ndarray, float, float, float, int]] = [
        # Defensive tracking (high signal!)
        (
            "gt_rim_fga_def",
            np.where(has_trk, col_map["trk_defended_at_rim_field_goals_attempted"], 0.0),
            trk_def_den,
            0.035,
            600.0,
            1200.0,
            2014,
        ),
        (
            "gt_rim_fg_pct_def",
            np.where(has_trk, col_map["trk_defended_at_rim_field_goals_made"], 0.0),
            np.where(has_trk, col_map["trk_defended_at_rim_field_goals_attempted"], 0.0),
            0.62,
            40.0,
            100.0,
            2014,
        ),
        (
            "gt_drb_chances",
            np.where(has_trk, col_map["trk_rebound_chances_defensive"], 0.0),
            trk_def_den,
            0.14,
            500.0,
            1000.0,
            2014,
        ),
        # Offensive tracking
        (
            "gt_touches",
            np.where(has_trk, col_map["trk_touches"], 0.0),
            trk_off_den,
            0.90,
            400.0,
            1000.0,
            2014,
        ),
        (
            "gt_passes",
            np.where(has_trk, col_map["trk_passes"], 0.0),
            trk_off_den,
            0.60,
            400.0,
            1000.0,
            2014,
        ),
        (
            "gt_sec_ast",
            np.where(has_trk, col_map["trk_secondary_assists"], 0.0),
            trk_off_den,
            0.015,
            600.0,
            1200.0,
            2014,
        ),
        (
            "gt_ft_ast",
            np.where(has_trk, col_map["trk_free_throw_assists"], 0.0),
            trk_off_den,
            0.015,
            600.0,
            1200.0,
            2014,
        ),
        (
            "gt_orb_chances",
            np.where(has_trk, col_map["trk_rebound_chances_offensive"], 0.0),
            trk_off_den,
            0.06,
            500.0,
            1000.0,
            2014,
        ),
        (
            "gt_cont_fg_pct",
            np.where(has_trk, col_map["trk_contested_field_goals_made"], 0.0),
            np.where(has_trk, col_map["trk_contested_field_goals_attempted"], 0.0),
            0.41,
            50.0,
            120.0,
            2014,
        ),
        (
            "gt_uncont_fg_pct",
            np.where(has_trk, col_map["trk_uncontested_field_goals_made"], 0.0),
            np.where(has_trk, col_map["trk_uncontested_field_goals_attempted"], 0.0),
            0.50,
            50.0,
            120.0,
            2014,
        ),
        (
            "gt_dist",
            np.where(has_trk, col_map["trk_distance"], 0.0),
            trk_den,
            0.036,
            400.0,
            1000.0,
            2014,
        ),
        # Hustle (defensive + offensive)
        (
            "gh_deflections",
            np.where(has_hus, col_map["hus_deflections"], 0.0),
            hus_def_den,
            0.030,
            500.0,
            1200.0,
            2016,
        ),
        (
            "gh_contest_2pt",
            np.where(has_hus, col_map["hus_contested_shots_2pt"], 0.0),
            hus_def_den,
            0.075,
            500.0,
            1200.0,
            2016,
        ),
        (
            "gh_contest_3pt",
            np.where(has_hus, col_map["hus_contested_shots_3pt"], 0.0),
            hus_def_den,
            0.040,
            500.0,
            1200.0,
            2016,
        ),
        (
            "gh_charges",
            np.where(has_hus, col_map["hus_charges_drawn"], 0.0),
            hus_def_den,
            0.002,
            800.0,
            2000.0,
            2016,
        ),
        (
            "gh_screen_ast",
            np.where(has_hus, col_map["hus_screen_assists"], 0.0),
            hus_off_den,
            0.020,
            500.0,
            1200.0,
            2016,
        ),
        (
            "gh_loose_off",
            np.where(has_hus, col_map["hus_loose_balls_recovered_offensive"], 0.0),
            hus_off_den,
            0.008,
            600.0,
            1500.0,
            2016,
        ),
        (
            "gh_loose_def",
            np.where(has_hus, col_map["hus_loose_balls_recovered_defensive"], 0.0),
            hus_def_den,
            0.008,
            600.0,
            1500.0,
            2016,
        ),
        (
            "gh_boxout_off",
            np.where(has_hus, col_map["hus_offensive_box_outs"], 0.0),
            hus_off_den,
            0.006,
            600.0,
            1500.0,
            2016,
        ),
        (
            "gh_boxout_def",
            np.where(has_hus, col_map["hus_defensive_box_outs"], 0.0),
            hus_def_den,
            0.020,
            600.0,
            1500.0,
            2016,
        ),
    ]

    raw_cols: list[np.ndarray] = []
    names: list[str] = []
    for cname, num_a, den_a, prior_r, pad_s, pad_l, era_y in specs:
        lg = _causal_expanding_league_rate(days, num_a, den_a, prior_r, prior_den=20_000.0)
        sn, sd = _ewma_post_game(pids, den_a, num_a, den_a, half=800.0, is_days=False, day_ord=days)
        ln, ld = _ewma_post_game(
            pids, den_a, num_a, den_a, half=4000.0, is_days=False, day_ord=days
        )
        s_val = (sn + pad_s * lg) / (sd + pad_s)
        l_val = (ln + pad_l * lg) / (ld + pad_l)
        # Mask pre-era AND players with zero cumulative tracked exposure
        s_val = np.where((seasons >= era_y) & (sd > 0.0), s_val, np.nan)
        l_val = np.where((seasons >= era_y) & (ld > 0.0), l_val, np.nan)
        raw_cols.append(l_val)
        names.append(f"{cname}_4k")
        raw_cols.append(s_val - l_val)
        names.append(f"{cname}_d800")

    z = _causal_standardize_per_season(
        np.column_stack(raw_cols), valid_from, seasons, clip=cfg.feature_clip, min_obs=200
    )
    return z, names, np.ones(len(names), dtype=np.int8)


def _build_game_matchups_block(
    repo_root: Path,
    logs_path: Path,
    pids: np.ndarray,
    days: np.ndarray,
    seasons: np.ndarray,
    valid_from: np.ndarray,
    game_key: np.ndarray,
    cfg: PrismConfig,
) -> tuple[np.ndarray, list[str], np.ndarray]:
    """Build strictly causal game-by-game defensive matchup EWMAs (2017-18 .. 2026-27).

    Combines:
    - ``matchups-v2-reviewed/2017..2025.parquet`` (guarded stars, position mix, guarded
      offense rating/usage/creation, switches, help blocks, shots/assists/tov allowed).
    - ``stats-mirror-936-v3/defense.parquet`` (2017-18 through 2026-27 points/FGA/FG%/AST/TOV/switches).
    """
    m_dir = repo_root / "data/processed/matchups-v2-reviewed"
    d_path = repo_root / "data/raw/stats-mirror-936-v3/defense.parquet"
    n = len(pids)
    raw_cols: list[np.ndarray] = []
    names: list[str] = []

    # Part 1: matchups-v2-reviewed (2018..2026 — rich guarded-opponent profile!)
    m_files = (
        sorted(p for p in m_dir.glob("20*.parquet") if int(p.stem) <= cfg.max_season_end - 1)
        if m_dir.exists()
        else []
    )
    if m_files:
        m_rate_cols = [
            "star_pp",
            "guard_pp",
            "forward_pp",
            "center_pp",
            "rating_pp",
            "usage_pp",
            "creation_pp",
            "switches_pp",
            "help_blocks_pp",
            "help_fga_pp",
            "fga_pp",
            "three_fga_pp",
            "fta_pp",
            "assists_pp",
            "tov_pp",
            "fouls_pp",
        ]
        # Weighted sums: col * partial_possessions
        w_sql = ", ".join(
            f'sum(coalesce("{c}"::DOUBLE, 0.0) * coalesce(partial_possessions::DOUBLE, 0.0)) AS "{c}_w"'
            for c in m_rate_cols
        )
        file_list = [str(p) for p in m_files]
        with duckdb.connect(config={"threads": 4}) as db:
            mdf = db.execute(
                f"""
                SELECT player_id::BIGINT AS player_id,
                       (date_diff('day', DATE '1970-01-01', game_date::DATE) + {EPOCH_ORD})::INT AS day_ord,
                       sum(coalesce(partial_possessions::DOUBLE, 0.0)) AS pp,
                       sum(coalesce(fgm::DOUBLE, 0.0)) AS fgm_s,
                       sum(coalesce(fga::DOUBLE, 0.0)) AS fga_s,
                       {w_sql}
                FROM read_parquet(?)
                WHERE game_date IS NOT NULL AND partial_possessions > 0
                GROUP BY 1, 2
                """,
                [file_list],
            ).df()

        mk = mdf["player_id"].to_numpy(np.int64) * 1_000_000 + mdf["day_ord"].to_numpy(np.int64)
        ord_m = np.argsort(mk, kind="stable")
        mk_s = mk[ord_m]
        at = np.searchsorted(mk_s, game_key)
        hit = (at < len(mk_s)) & (mk_s[np.minimum(at, len(mk_s) - 1)] == game_key)
        src = np.where(hit, ord_m[np.minimum(at, len(mk_s) - 1)], -1)

        pp = np.zeros(n, dtype=np.float64)
        if hit.any():
            pp[hit] = mdf["pp"].to_numpy(np.float64)[src[hit]]
        has_m = hit & (pp > 0.0) & (seasons >= 2018)
        pp_m = np.where(has_m, pp, 0.0)

        for c in m_rate_cols:
            w_arr = np.zeros(n, dtype=np.float64)
            if hit.any():
                w_arr[hit] = mdf[f"{c}_w"].to_numpy(np.float64)[src[hit]]
            w_arr = np.where(has_m, w_arr, 0.0)
            lg = _causal_expanding_league_rate(days, w_arr, pp_m, 0.0, prior_den=15_000.0)
            ln, ld = _ewma_post_game(
                pids, pp_m, w_arr, pp_m, half=3500.0, is_days=False, day_ord=days
            )
            sn, sd = _ewma_post_game(
                pids, pp_m, w_arr, pp_m, half=900.0, is_days=False, day_ord=days
            )
            l_val = np.where(
                (seasons >= 2018) & (ld > 0.0), (ln + 600.0 * lg) / (ld + 600.0), np.nan
            )
            s_val = np.where(
                (seasons >= 2018) & (sd > 0.0), (sn + 300.0 * lg) / (sd + 300.0), np.nan
            )
            raw_cols.append(l_val)
            names.append(f"mu_{c}_4k")
            raw_cols.append(s_val - l_val)
            names.append(f"mu_{c}_d1k")

        # Defended FG% allowed
        fgm_a = np.zeros(n, dtype=np.float64)
        fga_a = np.zeros(n, dtype=np.float64)
        if hit.any():
            fgm_a[hit] = mdf["fgm_s"].to_numpy(np.float64)[src[hit]]
            fga_a[hit] = mdf["fga_s"].to_numpy(np.float64)[src[hit]]
        fgm_a = np.where(has_m, fgm_a, 0.0)
        fga_a = np.where(has_m, fga_a, 0.0)
        lg_fg = _causal_expanding_league_rate(days, fgm_a, fga_a, 0.46, prior_den=5_000.0)
        ln, ld = _ewma_post_game(
            pids, fga_a, fgm_a, fga_a, half=1500.0, is_days=False, day_ord=days
        )
        raw_cols.append(
            np.where((seasons >= 2018) & (ld > 0.0), (ln + 150.0 * lg_fg) / (ld + 150.0), np.nan)
        )
        names.append("mu_def_fg_pct")

    # Part 2: stats-mirror-936-v3/defense.parquet (extends through 2026-27!)
    if d_path.exists():
        # Join game_date from logs via game_id -> map onto (player_id, day_ord)
        # Note: we join against logs_2027 in DuckDB using game_id
        with duckdb.connect(config={"threads": 4}) as db:
            ddf = db.execute(
                f"""
                WITH gdates AS (
                    SELECT DISTINCT game_id::BIGINT AS gid, game_date::DATE AS gd
                    FROM read_parquet(?)
                    WHERE season_end <= ?
                )
                SELECT d.player_id::BIGINT AS player_id,
                       (date_diff('day', DATE '1970-01-01', g.gd) + {EPOCH_ORD})::INT AS day_ord,
                       sum(coalesce(d.partial_possessions::DOUBLE, 0.0)) AS pp,
                       sum(coalesce(d.player_points::DOUBLE, 0.0)) AS pts_alw,
                       sum(coalesce(d.switches_on::DOUBLE, 0.0)) AS sw_on,
                       sum(coalesce(d.matchup_assists::DOUBLE, 0.0)) AS m_ast,
                       sum(coalesce(d.matchup_turnovers::DOUBLE, 0.0)) AS m_tov,
                       sum(coalesce(d.matchup_field_goals_made::DOUBLE, 0.0)) AS m_fgm,
                       sum(coalesce(d.matchup_field_goals_attempted::DOUBLE, 0.0)) AS m_fga,
                       sum(coalesce(d.matchup_three_pointers_attempted::DOUBLE, 0.0)) AS m_3pa
                FROM read_parquet(?) d
                JOIN gdates g ON d.game_id::BIGINT = g.gid
                WHERE d.season_end <= ? AND d.partial_possessions > 0
                GROUP BY 1, 2
                """,
                [str(logs_path), cfg.max_season_end, str(d_path), cfg.max_season_end],
            ).df()

        dk = ddf["player_id"].to_numpy(np.int64) * 1_000_000 + ddf["day_ord"].to_numpy(np.int64)
        ord_d = np.argsort(dk, kind="stable")
        dk_s = dk[ord_d]
        at = np.searchsorted(dk_s, game_key)
        hit = (at < len(dk_s)) & (dk_s[np.minimum(at, len(dk_s) - 1)] == game_key)
        src = np.where(hit, ord_d[np.minimum(at, len(dk_s) - 1)], -1)

        d_pp = np.zeros(n, dtype=np.float64)
        if hit.any():
            d_pp[hit] = ddf["pp"].to_numpy(np.float64)[src[hit]]
        has_d = hit & (d_pp > 0.0) & (seasons >= 2018)
        d_pp_m = np.where(has_d, d_pp, 0.0)

        for c_src, cname, pr in (
            ("pts_alw", "md_pts_pp", 0.21),
            ("sw_on", "md_switches_pp", 0.30),
            ("m_ast", "md_ast_pp", 0.05),
            ("m_tov", "md_tov_pp", 0.025),
            ("m_fga", "md_fga_pp", 0.17),
            ("m_3pa", "md_3pa_pp", 0.07),
        ):
            arr = np.zeros(n, dtype=np.float64)
            if hit.any():
                arr[hit] = ddf[c_src].to_numpy(np.float64)[src[hit]]
            arr = np.where(has_d, arr, 0.0)
            lg = _causal_expanding_league_rate(days, arr, d_pp_m, pr, prior_den=15_000.0)
            ln, ld = _ewma_post_game(
                pids, d_pp_m, arr, d_pp_m, half=3000.0, is_days=False, day_ord=days
            )
            sn, sd = _ewma_post_game(
                pids, d_pp_m, arr, d_pp_m, half=800.0, is_days=False, day_ord=days
            )
            l_val = np.where(
                (seasons >= 2018) & (ld > 0.0), (ln + 500.0 * lg) / (ld + 500.0), np.nan
            )
            s_val = np.where(
                (seasons >= 2018) & (sd > 0.0), (sn + 250.0 * lg) / (sd + 250.0), np.nan
            )
            raw_cols.append(l_val)
            names.append(f"{cname}_3k")
            raw_cols.append(s_val - l_val)
            names.append(f"{cname}_d800")

    if not raw_cols:
        return np.empty((n, 0), dtype=np.float32), [], np.empty(0, dtype=np.int8)

    z = _causal_standardize_per_season(
        np.column_stack(raw_cols), valid_from, seasons, clip=cfg.feature_clip, min_obs=200
    )
    return z, names, np.full(len(names), 3, dtype=np.int8)


def _apply_enrich_era_masks(
    edf: pd.DataFrame,
    cols: tuple[str, ...],
) -> np.ndarray:
    """Restore true missingness (NaN) on pre-era or uncovered rows before standardization."""
    n = len(edf)
    raw: np.ndarray = edf[list(cols)].to_numpy(np.float64, copy=True)
    s_end = edf["season_end"].to_numpy(np.int32)
    prior_s = (
        edf["prior_seasons"].to_numpy(np.float64) if "prior_seasons" in edf.columns else np.ones(n)
    )
    xpt_g = edf["xpts_games"].to_numpy(np.float64) if "xpts_games" in edf.columns else np.zeros(n)
    comb_f = (
        edf["combine_flag"].to_numpy(np.float64) if "combine_flag" in edf.columns else np.zeros(n)
    )
    eu_m = edf["eu_min"].to_numpy(np.float64) if "eu_min" in edf.columns else np.zeros(n)
    gl_m = edf["gl_min"].to_numpy(np.float64) if "gl_min" in edf.columns else np.zeros(n)
    col_m = edf["college_min"].to_numpy(np.float64) if "college_min" in edf.columns else np.zeros(n)

    shot_set = set(SHOT_LOC_COLS)
    ann_trk_set = set(ANNUAL_TRACKING_COLS)
    syn_set = set(SYNERGY_COLS)
    r_xpt_set = set(ROLLING_XPTS_COLS)
    eu_set = set(EU_ROOKIE_COLS)
    gl_set = set(GL_ROOKIE_COLS)
    col_set = set(COLLEGE_ROOKIE_COLS)
    comb_set = set(COMBINE_ROOKIE_COLS) - {"combine_flag"}

    for j, c in enumerate(cols):
        if c in shot_set:
            valid = (s_end >= 2002) & (prior_s > 0)
        elif c in ann_trk_set:
            valid = (s_end >= 2015) & (prior_s > 0)
        elif c in syn_set:
            valid = (s_end >= 2017) & (prior_s > 0)
        elif c in r_xpt_set:
            valid = (s_end >= 2005) & (xpt_g > 0)
        elif c in eu_set:
            valid = (s_end >= 2009) & (eu_m > 0)
        elif c in gl_set:
            valid = (s_end >= 2017) & (gl_m > 0)
        elif c in col_set:
            valid = (s_end >= 2016) & (col_m > 0)
        elif c in comb_set:
            valid = (s_end >= 2002) & (comb_f > 0)
        else:
            valid = s_end >= 2002
        raw[~valid, j] = np.nan
    return raw


def _load_demographics(
    repo_root: Path,
    player_ids: np.ndarray,
    first_season: pd.Series,
) -> pd.DataFrame:
    """Load static height, position, and birth year from local processed tables."""
    enrich_dir = repo_root / "data/processed/nba-enrich-v2"
    age_path = repo_root / "data/processed/player-age-v2-2026-11-29/player_age.parquet"
    newcomers_path = repo_root / "data/processed/m15-newcomers-2027-v1/players.parquet"

    pidx = pd.read_parquet(enrich_dir / "player_index.parquet")[
        ["player_id", "height_in", "position"]
    ].drop_duplicates("player_id")
    if newcomers_path.exists():
        nc = pd.read_parquet(newcomers_path)[["player_id", "height_in", "position"]]
        pidx = pd.concat([pidx, nc], ignore_index=True).drop_duplicates("player_id", keep="first")
    pidx = pidx.set_index("player_id")

    born = pd.read_parquet(age_path)[["player_id", "birth_date"]].drop_duplicates("player_id")
    born = born.set_index("player_id")

    idx = pd.Index(np.unique(player_ids), name="player_id")
    info = pidx.reindex(idx)
    dob = pd.to_datetime(born["birth_date"].reindex(idx), errors="coerce")
    birth_year = (dob.dt.year + (dob.dt.dayofyear - 1) / 365.25).fillna(
        first_season.reindex(idx).fillna(2020) - 21.5
    )
    info["birth_year"] = birth_year.astype(np.float64)
    info["height_in"] = pd.to_numeric(info["height_in"], errors="coerce").fillna(79.0)
    pos = info["position"].fillna("").astype(str)
    info["guard"] = pos.str.startswith("G").astype(np.float64)
    info["center"] = pos.str.startswith("C").astype(np.float64)
    return info[["birth_year", "height_in", "guard", "center"]]


def build_causal_features(
    upstream_dir: Path,
    repo_root: Path,
    cfg: PrismConfig,
) -> CausalFeatureTable:
    """Build strictly causal PRISM v2 feature store across ``first_season_end .. max_season_end``."""
    require_admissible_season(cfg.max_season_end, phase=cfg.phase)
    logs_path = upstream_dir / "logs_2027.parquet"
    enrich_path = upstream_dir / "enrich_v2_2027.parquet"
    panels_dir = upstream_dir / "panels"

    with duckdb.connect(config={"threads": 4}) as db:
        df = db.execute(
            """
            SELECT season_end::INT AS season_end,
                   game_date::DATE AS game_date,
                   player_id::BIGINT AS player_id,
                   m::DOUBLE AS m,
                   pts::DOUBLE AS pts,
                   fg3a::DOUBLE AS fg3a,
                   fg3m::DOUBLE AS fg3m,
                   fga::DOUBLE AS fga,
                   fgm::DOUBLE AS fgm,
                   ftm::DOUBLE AS ftm,
                   fta::DOUBLE AS fta,
                   oreb::DOUBLE AS oreb,
                   dreb::DOUBLE AS dreb,
                   tov::DOUBLE AS tov,
                   ast::DOUBLE AS ast,
                   stl::DOUBLE AS stl,
                   blk::DOUBLE AS blk,
                   pf::DOUBLE AS pf
            FROM read_parquet(?)
            WHERE season_end >= ? AND season_end <= ? AND m > 0
            ORDER BY player_id, game_date, game_id
            """,
            [str(logs_path), cfg.first_season_end, cfg.max_season_end],
        ).df()

    df["day_ord"] = (
        pd.to_datetime(df["game_date"]).to_numpy(dtype="datetime64[D]").astype(np.int64) + EPOCH_ORD
    ).astype(np.int32)
    sum_cols = [
        "m",
        "pts",
        "fg3a",
        "fg3m",
        "fga",
        "fgm",
        "ftm",
        "fta",
        "oreb",
        "dreb",
        "tov",
        "ast",
        "stl",
        "blk",
        "pf",
    ]
    df = (
        df.groupby(["player_id", "day_ord"], sort=True, as_index=False)
        .agg({"season_end": "max", **{c: "sum" for c in sum_cols}})
        .reset_index(drop=True)
    )

    pids = df["player_id"].to_numpy(np.int64)
    days = df["day_ord"].to_numpy(np.int32)
    seasons = df["season_end"].to_numpy(np.int32)
    mins = df["m"].to_numpy(np.float64)
    game_key = pids * 1_000_000 + days.astype(np.int64)
    valid_from = (days + 1).astype(np.int32)

    # Exact per-game offensive & defensive possessions from PBP panels (fallback to m * 2.05)
    off_poss, def_poss = _compute_panel_player_possessions(
        panels_dir, game_key, cfg.first_season_end, cfg.max_season_end
    )
    fallback_p = np.maximum(mins * 2.05, 1.0)
    off_poss = np.where(off_poss > 0.5, off_poss, fallback_p)
    def_poss = np.where(def_poss > 0.5, def_poss, fallback_p)

    fg2a = np.maximum(df["fga"].to_numpy(np.float64) - df["fg3a"].to_numpy(np.float64), 0.0)
    fg2m = np.maximum(df["fgm"].to_numpy(np.float64) - df["fg3m"].to_numpy(np.float64), 0.0)
    tsa = df["fga"].to_numpy(np.float64) + 0.44 * df["fta"].to_numpy(np.float64)
    usg_num = tsa + df["tov"].to_numpy(np.float64)

    # True per-100-possession skills (offense / defense possession denominators!)
    stat_pairs: dict[str, tuple[np.ndarray, np.ndarray, float, float]] = {
        "ft_pct": (df["ftm"].to_numpy(np.float64), df["fta"].to_numpy(np.float64), 1.0, 0.76),
        "fg3_pct": (df["fg3m"].to_numpy(np.float64), df["fg3a"].to_numpy(np.float64), 1.0, 0.355),
        "fg2_pct": (fg2m, fg2a, 1.0, 0.50),
        "ts_pct": (0.5 * df["pts"].to_numpy(np.float64), tsa, 1.0, 0.55),
        "fg2a_100": (fg2a, off_poss, 100.0, 0.115),
        "fg3a_100": (df["fg3a"].to_numpy(np.float64), off_poss, 100.0, 0.055),
        "fta_100": (df["fta"].to_numpy(np.float64), off_poss, 100.0, 0.048),
        "pts_100": (df["pts"].to_numpy(np.float64), off_poss, 100.0, 0.210),
        "usg": (usg_num, off_poss, 1.0, 0.20),
        "orb_100": (df["oreb"].to_numpy(np.float64), off_poss, 100.0, 0.023),
        "drb_100": (df["dreb"].to_numpy(np.float64), def_poss, 100.0, 0.072),
        "ast_100": (df["ast"].to_numpy(np.float64), off_poss, 100.0, 0.048),
        "tov_100": (df["tov"].to_numpy(np.float64), off_poss, 100.0, 0.029),
        "stl_100": (df["stl"].to_numpy(np.float64), def_poss, 100.0, 0.016),
        "blk_100": (df["blk"].to_numpy(np.float64), def_poss, 100.0, 0.010),
        "pf_100": (df["pf"].to_numpy(np.float64), def_poss, 100.0, 0.044),
    }

    skills_raw: dict[str, np.ndarray] = {}
    skill_cols: list[np.ndarray] = []
    skill_names: list[str] = []
    days_f = days.astype(np.float64)

    for name, (long_h, pad, short_h, is_days) in SKILL_CLOCKS.items():
        num_arr, den_arr, scale, prior_r = stat_pairs[name]
        clk = days_f if is_days else den_arr
        lg_rate = _causal_expanding_league_rate(days, num_arr, den_arr, prior_r)
        l_num, l_den = _ewma_post_game(pids, clk, num_arr, den_arr, long_h, is_days, days)
        s_num, s_den = _ewma_post_game(pids, clk, num_arr, den_arr, short_h, is_days, days)
        long_val = ((l_num + pad * lg_rate) / (l_den + pad)) * scale
        short_val = ((s_num + pad * lg_rate) / (s_den + pad)) * scale
        skills_raw[name] = (0.7 * long_val + 0.3 * short_val).astype(np.float32)
        skill_cols.append(long_val)
        skill_names.append(f"sk_{name}_long")
        skill_cols.append(short_val - long_val)
        skill_names.append(f"sk_{name}_delta")

    raw_lineup_skills = np.column_stack(
        [skills_raw["usg"], skills_raw["tov_100"], skills_raw["fg3a_100"]]
    ).astype(np.float32)

    # Career minutes/possessions + causal role/minutes per game (fixes backup-center bias!)
    career_min = _ewma_post_game(pids, mins, mins, np.ones_like(mins), 1e9, False, days)[0]
    avg_poss = 0.5 * (off_poss + def_poss)
    career_poss = _ewma_post_game(pids, avg_poss, avg_poss, np.ones_like(mins), 1e9, False, days)[0]
    rookie_decay = (1.0 / (1.0 + career_min / cfg.rookie_decay_min)).astype(np.float32)

    ones = np.ones_like(mins)
    mpg_s_n, mpg_s_d = _ewma_post_game(
        pids, ones, mins, ones, half=12.0, is_days=False, day_ord=days
    )
    mpg_l_n, mpg_l_d = _ewma_post_game(
        pids, ones, mins, ones, half=60.0, is_days=False, day_ord=days
    )
    mpg_short = (mpg_s_n + 4.0 * 16.0) / (mpg_s_d + 4.0)
    mpg_long = (mpg_l_n + 10.0 * 16.0) / (mpg_l_d + 10.0)

    first_season = df.groupby("player_id")["season_end"].min()
    demo = _load_demographics(repo_root, pids, first_season)
    birth_yr = demo["birth_year"].reindex(pids).to_numpy(np.float64)
    game_yr = (valid_from - EPOCH_ORD) / 365.25 + 1970.0
    age = np.clip(game_yr - birth_yr, 18.0, 45.0)
    young2 = np.maximum(27.0 - age, 0.0) ** 2
    old2 = np.maximum(age - 27.0, 0.0) ** 2
    height_in = demo["height_in"].reindex(pids).to_numpy(np.float64)
    guard = demo["guard"].reindex(pids).to_numpy(np.float64)
    center = demo["center"].reindex(pids).to_numpy(np.float64)

    for cname, arr in (
        ("demo_age", age),
        ("demo_young2", young2),
        ("demo_old2", old2),
        ("demo_height", height_in),
        ("demo_height2", (height_in - 79.0) ** 2),
        ("demo_guard", guard),
        ("demo_center", center),
        ("demo_log_career_poss", np.log1p(career_poss)),
        ("demo_rookie_decay", rookie_decay.astype(np.float64)),
    ):
        skill_cols.append(arr)
        skill_names.append(cname)

    if cfg.use_role_minutes:
        for cname, arr in (
            ("role_mpg_short", mpg_short),
            ("role_mpg_long", mpg_long),
            ("role_mpg_delta", mpg_short - mpg_long),
            ("role_log_mpg", np.log1p(mpg_long)),
            ("role_seen_100", career_poss / (career_poss + 200.0)),
            ("role_new_1000", 2000.0 / (career_poss + 2000.0)),
            ("role_new_5000", 10000.0 / (career_poss + 10000.0)),
        ):
            skill_cols.append(arr)
            skill_names.append(cname)

    if cfg.use_interactions:
        ts_c = skills_raw["ts_pct"].astype(np.float64) - 0.55
        pts_c = skills_raw["pts_100"].astype(np.float64) - 21.0
        ast_c = skills_raw["ast_100"].astype(np.float64) - 4.8
        tov_c = skills_raw["tov_100"].astype(np.float64) - 2.9
        orb_c = skills_raw["orb_100"].astype(np.float64) - 2.3
        drb_c = skills_raw["drb_100"].astype(np.float64) - 7.2
        stl_c = skills_raw["stl_100"].astype(np.float64) - 1.6
        blk_c = skills_raw["blk_100"].astype(np.float64) - 1.0
        fta_c = skills_raw["fta_100"].astype(np.float64) - 4.8
        fg2a_c = skills_raw["fg2a_100"].astype(np.float64) - 11.5
        fg3a_c = skills_raw["fg3a_100"].astype(np.float64) - 5.5
        fg2p_c = skills_raw["fg2_pct"].astype(np.float64) - 0.50
        age_c = age - 27.0
        mpg_c = mpg_long - 22.0
        ht_c = height_in - 79.0
        for cname, arr in (
            ("ix_ts_pts", ts_c * pts_c),
            ("ix_ts_ast", ts_c * ast_c),
            ("ix_ts_fta", ts_c * fta_c),
            ("ix_ts_2a", ts_c * fg2a_c),
            ("ix_ast_tov", ast_c / np.maximum(skills_raw["tov_100"].astype(np.float64), 0.5)),
            ("ix_orb_drb", orb_c * drb_c),
            ("ix_orb_stl", orb_c * stl_c),
            ("ix_stl_blk", stl_c * blk_c),
            ("ix_blk_2a", blk_c * fg2a_c),
            ("ix_pts_tov", pts_c * tov_c),
            ("ix_pts2", pts_c * pts_c),
            ("ix_2p2", fg2p_c * fg2p_c),
            ("ix_age_2a", age_c * fg2a_c),
            ("ix_age_3a", age_c * fg3a_c),
            # Role x Defense interactions (distinguish 34-mpg anchors from 14-mpg backups!)
            ("ix_blk_mpg", blk_c * mpg_c),
            ("ix_drb_mpg", drb_c * mpg_c),
            ("ix_ht_mpg", ht_c * mpg_c),
            ("ix_stl_mpg", stl_c * mpg_c),
        ):
            skill_cols.append(arr)
            skill_names.append(cname)

    z_core = _causal_standardize_per_season(
        np.column_stack(skill_cols), valid_from, seasons, clip=cfg.feature_clip, min_obs=300
    )

    # Nonlinear tail hinges on core standardized skills (from EPM wide curves)
    z_blocks = [z_core]
    all_skill_names = list(skill_names)
    all_skill_gids = [np.zeros(z_core.shape[1], dtype=np.int8)]

    if cfg.use_curves:
        name_to_j = {nm: j for j, nm in enumerate(skill_names)}
        c_arrs: list[np.ndarray] = []
        c_names: list[str] = []
        for sk in CURVE_SKILLS:
            j = name_to_j.get(f"sk_{sk}_long")
            if j is not None:
                zj = z_core[:, j]
                c_arrs.append(np.maximum(zj - 1.0, 0.0))
                c_names.append(f"cv_{sk}_hi")
                c_arrs.append(np.maximum(-1.0 - zj, 0.0))
                c_names.append(f"cv_{sk}_lo")
        if c_arrs:
            z_cv = np.column_stack(c_arrs).astype(np.float32)
            z_blocks.append(z_cv)
            all_skill_names.extend(c_names)
            all_skill_gids.append(np.zeros(z_cv.shape[1], dtype=np.int8))

    # Live game-by-game tracking & hustle (2013-14 .. 2026-27)
    if cfg.use_game_tracking:
        z_gt, gt_names, gt_gids = _build_game_tracking_hustle_block(
            repo_root, pids, days, seasons, valid_from, off_poss, def_poss, game_key, cfg
        )
        if z_gt.shape[1] > 0:
            z_blocks.append(z_gt)
            all_skill_names.extend(gt_names)
            all_skill_gids.append(gt_gids)

    # Live game-by-game defensive matchups (2017-18 .. 2026-27)
    if cfg.use_matchups:
        z_mu, mu_names, mu_gids = _build_game_matchups_block(
            repo_root, logs_path, pids, days, seasons, valid_from, game_key, cfg
        )
        if z_mu.shape[1] > 0:
            z_blocks.append(z_mu)
            all_skill_names.extend(mu_names)
            all_skill_gids.append(mu_gids)

    z_skills = np.hstack(z_blocks).astype(np.float32)
    skills_group_id = np.concatenate(all_skill_gids)

    # Annual lagged enrichment (Synergy, shots, drives) + Pre-NBA rookie timeline from enrich_v2
    enrich_pid = np.empty(0, dtype=np.int64)
    enrich_day = np.empty(0, dtype=np.int32)
    enrich_key = np.empty(0, dtype=np.int64)
    z_enrich = np.empty((0, 0), dtype=np.float32)
    enrich_names: list[str] = []
    enrich_gids: list[np.ndarray] = []

    if (cfg.use_enrich or cfg.use_rookie) and enrich_path.exists():
        e_cols: tuple[str, ...] = TRACKING_ENRICH_COLS if cfg.use_enrich else ()
        r_cols: tuple[str, ...] = ROOKIE_ENRICH_COLS if cfg.use_rookie else ()
        read_cols = tuple(dict.fromkeys((*e_cols, *r_cols, *COVERAGE_AUX_COLS)))
        col_sql = ", ".join(f'"{c}"::DOUBLE AS "{c}"' for c in read_cols)
        with duckdb.connect(config={"threads": 4}) as db:
            edf = db.execute(
                f"""
                SELECT season_end::INT AS season_end,
                       player_id::BIGINT AS player_id,
                       (date_diff('day', DATE '1970-01-01', game_date::DATE) + {EPOCH_ORD})::INT AS day_ord,
                       {col_sql}
                FROM read_parquet(?)
                WHERE season_end >= ? AND season_end <= ?
                ORDER BY player_id, day_ord
                """,
                [str(enrich_path), cfg.first_season_end, cfg.max_season_end],
            ).df()
        edf = edf.drop_duplicates(["player_id", "day_ord"], keep="last").reset_index(drop=True)
        enrich_pid = edf["player_id"].to_numpy(np.int64)
        enrich_day = edf["day_ord"].to_numpy(np.int32)
        enrich_s = edf["season_end"].to_numpy(np.int32)
        enrich_key = enrich_pid * 1_000_000 + enrich_day.astype(np.int64)

        e_blocks: list[np.ndarray] = []
        if e_cols:
            raw_e = _apply_enrich_era_masks(edf, e_cols)
            z_e = _causal_standardize_per_season(
                raw_e, enrich_day, enrich_s, clip=cfg.feature_clip, min_obs=200
            )
            e_blocks.append(z_e)
            enrich_names.extend(f"en_{c}" for c in e_cols)
            enrich_gids.append(np.ones(len(e_cols), dtype=np.int8))
        if r_cols:
            raw_r = _apply_enrich_era_masks(edf, r_cols)
            z_r = _causal_standardize_per_season(
                raw_r, enrich_day, enrich_s, clip=cfg.feature_clip, min_obs=100
            )
            e_blocks.append(z_r)
            enrich_names.extend(f"rk_{c}" for c in r_cols)
            enrich_gids.append(np.full(len(r_cols), 2, dtype=np.int8))
        if e_blocks:
            z_enrich = np.hstack(e_blocks).astype(np.float32)

    enrich_group_id = np.concatenate(enrich_gids) if enrich_gids else np.empty(0, dtype=np.int8)
    key = pids * 1_000_000 + valid_from.astype(np.int64)

    return CausalFeatureTable(
        player_id=pids,
        valid_from_day=valid_from,
        key=key,
        z_skills=z_skills,
        rookie_decay=rookie_decay,
        skills_names=tuple(all_skill_names),
        skills_group_id=skills_group_id,
        enrich_pid=enrich_pid,
        enrich_day=enrich_day,
        enrich_key=enrich_key,
        z_enrich=z_enrich,
        enrich_names=tuple(enrich_names),
        enrich_group_id=enrich_group_id,
        game_pid=pids,
        game_day=days,
        game_season=seasons,
        game_key=game_key,
        raw_lineup_skills=raw_lineup_skills,
    )


def attach_causal_company_kept(
    features: CausalFeatureTable,
    panels_dir: Path,
    pass1_ratings: pd.DataFrame,
    cfg: PrismConfig,
) -> CausalFeatureTable:
    """Append strictly causal company-kept opponent/teammate features (group_id = 4).

    Tracks opponent/teammate offense & defense quality at 1,000 and 4,000 possession
    memories, indexed strictly by ``valid_from_day = d_k + 1``.
    """
    require_admissible_season(cfg.max_season_end, phase=cfg.phase)
    r = pass1_ratings[["day_ord", "player_id", "off", "def"]].copy()
    r_key = r["player_id"].to_numpy(np.int64) * 1_000_000 + r["day_ord"].to_numpy(np.int64)
    r_ord = np.argsort(r_key, kind="stable")
    r_key_s = r_key[r_ord]
    r_pid_s = r["player_id"].to_numpy(np.int64)[r_ord]
    r_off_s = r["off"].to_numpy(np.float64)[r_ord]
    r_def_s = r["def"].to_numpy(np.float64)[r_ord]

    def _lookup_r(pids_arr: np.ndarray, day_i: int) -> tuple[np.ndarray, np.ndarray]:
        want = pids_arr.astype(np.int64) * 1_000_000 + int(day_i)
        at = np.searchsorted(r_key_s, want, side="right") - 1
        valid = (at >= 0) & (r_pid_s[np.maximum(at, 0)] == pids_arr)
        o_v = np.where(valid, r_off_s[np.maximum(at, 0)], 0.0)
        d_v = np.where(valid, r_def_s[np.maximum(at, 0)], 0.0)
        return o_v, d_v

    n_rows = len(features.game_pid)
    day_off_poss = np.zeros(n_rows, dtype=np.float64)
    day_def_poss = np.zeros(n_rows, dtype=np.float64)
    day_opp_def = np.zeros(n_rows, dtype=np.float64)
    day_tm_off = np.zeros(n_rows, dtype=np.float64)
    day_opp_off = np.zeros(n_rows, dtype=np.float64)
    day_tm_def = np.zeros(n_rows, dtype=np.float64)

    for s in range(cfg.first_season_end, cfg.max_season_end + 1):
        p = panels_dir / f"{s - 1}.npz"
        if not p.exists():
            continue
        with np.load(p) as z:
            p_idx = z["idx"]
            days = z["day"][p_idx]
            w_all = z["ft"].astype(np.float64)
            off_all = z["off"].astype(np.int64)
            def_all = z["defn"].astype(np.int64)

        order = np.argsort(days, kind="stable")
        days = days[order]
        w_all = w_all[order]
        off_all = off_all[order]
        def_all = def_all[order]
        uniq_d, starts = np.unique(days, return_index=True)
        ends = np.r_[starts[1:], len(days)]

        for d_val, a, b in zip(uniq_d.tolist(), starts.tolist(), ends.tolist(), strict=True):
            off_d = off_all[a:b]
            def_d = def_all[a:b]
            w_d = w_all[a:b]
            day_pids = np.unique(np.concatenate([off_d.ravel(), def_d.ravel()]))
            day_pids = day_pids[day_pids > 0]
            if len(day_pids) == 0:
                continue
            o_vals, d_vals = _lookup_r(day_pids, d_val)
            pos_o = np.searchsorted(day_pids, off_d)
            pos_d = np.searchsorted(day_pids, def_d)

            off_o = o_vals[pos_o]
            def_d_v = d_vals[pos_d]

            opp_def_mean = def_d_v.mean(axis=1)
            opp_off_mean = off_o.mean(axis=1)
            tm_off_each = (off_o.sum(axis=1, keepdims=True) - off_o) / 4.0
            tm_def_each = (def_d_v.sum(axis=1, keepdims=True) - def_d_v) / 4.0

            row_ids = features.lookup_game_rows(
                day_pids, np.full(len(day_pids), d_val, dtype=np.int32)
            )
            off_rows = row_ids[pos_o]
            def_rows = row_ids[pos_d]

            w5 = np.broadcast_to(w_d[:, None], off_rows.shape)
            m_o = off_rows >= 0
            if m_o.any():
                ro = off_rows[m_o]
                wo = w5[m_o]
                np.add.at(day_off_poss, ro, wo)
                np.add.at(
                    day_opp_def,
                    ro,
                    wo * np.broadcast_to(opp_def_mean[:, None], off_rows.shape)[m_o],
                )
                np.add.at(day_tm_off, ro, wo * tm_off_each[m_o])

            m_d = def_rows >= 0
            if m_d.any():
                rd = def_rows[m_d]
                wd = w5[m_d]
                np.add.at(day_def_poss, rd, wd)
                np.add.at(
                    day_opp_off,
                    rd,
                    wd * np.broadcast_to(opp_off_mean[:, None], def_rows.shape)[m_d],
                )
                np.add.at(day_tm_def, rd, wd * tm_def_each[m_d])

    ck_cols: list[np.ndarray] = []
    ck_names: list[str] = []
    for half_p, pad_p, tag in ((1000.0, 600.0, "1k"), (4000.0, 1200.0, "4k")):
        for cname, num_a, den_a in (
            (f"ck_opp_def_{tag}", day_opp_def, day_off_poss),
            (f"ck_tm_off_{tag}", day_tm_off, day_off_poss),
            (f"ck_opp_off_{tag}", day_opp_off, day_def_poss),
            (f"ck_tm_def_{tag}", day_tm_def, day_def_poss),
        ):
            cn, cd = _ewma_post_game(
                features.game_pid,
                den_a,
                num_a,
                den_a,
                half=half_p,
                is_days=False,
                day_ord=features.game_day,
            )
            ck_cols.append(cn / (cd + pad_p))
            ck_names.append(cname)

    z_ck = _causal_standardize_per_season(
        np.column_stack(ck_cols),
        features.valid_from_day,
        features.game_season,
        clip=cfg.feature_clip,
        min_obs=300,
    )
    return CausalFeatureTable(
        player_id=features.player_id,
        valid_from_day=features.valid_from_day,
        key=features.key,
        z_skills=np.hstack([features.z_skills, z_ck]).astype(np.float32),
        rookie_decay=features.rookie_decay,
        skills_names=(*features.skills_names, *ck_names),
        skills_group_id=np.concatenate(
            [features.skills_group_id, np.full(len(ck_names), 4, dtype=np.int8)]
        ),
        enrich_pid=features.enrich_pid,
        enrich_day=features.enrich_day,
        enrich_key=features.enrich_key,
        z_enrich=features.z_enrich,
        enrich_names=features.enrich_names,
        enrich_group_id=features.enrich_group_id,
        game_pid=features.game_pid,
        game_day=features.game_day,
        game_season=features.game_season,
        game_key=features.game_key,
        raw_lineup_skills=features.raw_lineup_skills,
    )
