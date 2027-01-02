"""Stage 1 of PRISM v3 (#1067): Next-game-outcome-trained Expected Skills (ZERO EPM labels).

Trains all 15 Expected Skills (13 primary skills + stacked ``p_pts_100`` and ``p_tspct``) strictly
walk-forward on actual next-game player box-score outcomes ``(n_i, d_i)`` using exact
opportunity-weighted normal equations ``(X' diag(d) X + P) b = X' (unit * (n - d * usual))``.

Key properties:
- **Zero EPM / zero Vegas:** Never reads EPM exports, EPM replicas, or betting lines.
- **Strictly causal & DNP-invariant:** Every player-game feature reads strictly ``day < query_day``
  via ``epm_daily.Games.last``. Pre-debut rookies (``at = -1``) get ``k = 1.0``, ``t7 = 1.0``,
  and active draft/height/position/age terms (never neutral league-average zeros!).
- **Dual-mode tonight conditioning:** The training regression controls for tonight's venue, B2B,
  and opponent allowed/strength to de-bias talent weights; at inference time, ``use_tonight=False``
  zeroes the tonight block for pure talent skills, while ``use_tonight=True`` evaluates game-day
  conditioned Expected Skills from the exact same fitted model.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from bil.models import epm_daily as ed

from .config import require_admissible_season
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
    PrismV3Store,
)

SKILL_CEILINGS: dict[str, float] = {
    "p_ftpct": 0.98,
    "p_fg3pct": 0.55,
    "p_fg2pct": 0.80,
    "p_tspct": 0.80,
    "p_usg": 0.48,
    "p_pts_100": 55.0,
    "p_fg2a_100": 35.0,
    "p_fg3a_100": 25.0,
    "p_fta_100": 25.0,
    "p_orb_100": 15.0,
    "p_drb_100": 28.0,
    "p_ast_100": 22.0,
    "p_tov_100": 12.0,
    "p_stl_100": 6.0,
    "p_blk_100": 10.0,
}

SKILL_WINDOW_SEASONS = 10
SKILL_SEASON_HALF_LIFE = 6.0
TONIGHT_COLS_PRIMARY = 21  # 7 tonight signals x (1, k, fresh)
TONIGHT_COLS_STACK = 21


def _solve_weighted_ridge(
    gram: Floats,
    rhs: Floats,
    total_w: float,
    ridge: float,
    *,
    unpenalized_last: int = 1,
) -> Floats:
    """Solve standardized weighted ridge ``(X'WX + P) b = X'Wy`` with last column(s) unpenalized."""
    p = len(rhs)
    if total_w <= 1e-9:
        return np.zeros(p, dtype=np.float64)
    diag = np.maximum(np.diag(gram), 0.0)
    scale = np.sqrt(diag / total_w)
    active = scale > 1e-9
    inv = np.where(active, 1.0 / np.maximum(scale, 1e-9), 0.0)
    a = gram * inv[:, None] * inv[None, :]
    pen = np.where(active, ridge * total_w, 1.0)
    if unpenalized_last > 0:
        pen[-unpenalized_last:] = np.where(active[-unpenalized_last:], 1e-8 * total_w, 1.0)
    a[np.diag_indices(p)] += pen
    b_std = np.linalg.solve(a, rhs * inv)
    out: Floats = np.where(active, b_std * inv, 0.0)
    return out


def analytic_scoring_and_ts(f: dict[str, Floats]) -> tuple[Floats, Floats]:
    """Exact analytic PTS/100 and TS% implied by the component shooting Expected Skills."""
    two_a = np.maximum(f["p_fg2a_100"], 0.0)
    three_a = np.maximum(f["p_fg3a_100"], 0.0)
    fta = np.maximum(f["p_fta_100"], 0.0)
    pts = (
        2.0 * two_a * np.clip(f["p_fg2pct"], 0.25, 0.85)
        + 3.0 * three_a * np.clip(f["p_fg3pct"], 0.10, 0.60)
        + fta * np.clip(f["p_ftpct"], 0.25, 0.99)
    )
    ts = pts / (2.0 * np.maximum(two_a + three_a + 0.44 * fta, 3.0))
    return pts, ts


def _compute_shot_league_base(store: PrismV3Store) -> Floats:
    """Steady-era baseline rates for the 4 rim/midrange shot splits."""
    out = np.zeros(len(SHOT_SPLITS), dtype=np.float64)
    for j in range(len(SHOT_SPLITS)):
        num = float(store.shots[store.steady_mask, 2 * j].sum())
        den = float(store.shots[store.steady_mask, 2 * j + 1].sum())
        out[j] = num / max(den, 1.0)
    return out


def _compute_game_medians(store: PrismV3Store) -> dict[str, float]:
    """Steady-era median per-game opportunity ``of`` for each primary skill."""
    med: dict[str, float] = {}
    for s in PRIMARY_SKILLS:
        _, of_a, _ = store.stat[s]
        mask = store.steady_mask & (of_a > 0.0)
        med[s] = float(np.median(of_a[mask])) if mask.any() else 1.0
    return med


def build_person_features(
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
    """Assemble strictly pre-game (``< days``) player state, bio/rookie traits, and cross-skills."""
    n = len(ids)
    at_idx = store.g.last(ids, days) if at is None else at
    p = store.people.reindex(ids)
    v: dict[str, Any] = {
        f"t{i}": p[f"t{i}"].fillna(0.0).to_numpy(dtype=np.float64) for i in range(7)
    }

    q_season = store.season_of(days)
    first_s = p["first"].to_numpy(dtype=np.float64)
    # Pre-debut / unseen player defaults to rookie (since = 0)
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
    v["gap"] = np.where(has_prev, np.maximum(days - prev_day, 0), 0).astype(np.float64)
    v["seen"] = ed.taken(store.get_sum("seen"), at_idx)[:, 0]

    for half in (30.0, 400.0):
        s_m = (
            ed.taken(store.get_sum(f"minutes-{int(half)}"), at_idx)
            * (np.exp2(-v["gap"] / half)[:, None])
        )
        v[f"minutes_{int(half)}"] = (s_m[:, 0] + 24.0) / (s_m[:, 1] + 2.0)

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

    # Tonight context (zeroed when omitted => pure neutral talent prediction)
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


def primary_skill_design(
    store: PrismV3Store,
    s: str,
    s_idx: int,
    v: dict[str, Any],
    game_med: float,
    *,
    include_tonight: bool = True,
) -> Floats:
    """Build Stage-1 design matrix for primary skill ``s`` (with unpenalized intercept last)."""
    n = len(v["at"])
    half, pad, short = ANCHOR_CLOCKS[s]
    unit = store.stat[s][2]
    lg = unit * store.league_base[s]
    is_share = s in SHARE_SKILLS
    gap = v["gap"]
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
    mp = v["minutes_30"]
    mp400 = v["minutes_400"]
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
        mp,
        k * mp,
        np.log(mp + 1.0),
        mp400,
        seen_log,
        k * seen_log,
        fresh,
        gap_cap,
        v[f"{s}_800"] - lg,
    ]
    # Static/causal bio & rookie terms (active even when at == -1, k == 1.0!)
    for ti in range(10):
        tv = v[f"t{ti}"]
        cols.append(tv)
        cols.append(k * tv)

    # Cross-skills at 3000 & 800 + k interactions + rim/mid shot splits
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

    # 12-memory context-adjusted history (6 possession + 6 day clocks)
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
    rates_mat = np.column_stack(mem_rates)  # n x 12
    cols.extend(mem_cols)
    # Compact horizon-adaptive interactions (age, experience, fresh, gap, minutes)
    for by in ((seen_log - 8.0) / 2.0, age / 4.0, fresh, gap_cap, mp / 10.0):
        cols.extend(list((rates_mat * by[:, None]).T))
    cols.extend(list((rates_mat**2).T))

    # Tonight context block (strictly separated; zeroed if include_tonight=False)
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

    # Unpenalized intercept last
    cols.append(np.ones(n, dtype=np.float64))
    return np.column_stack(cols)


def stack_skill_design(
    store: PrismV3Store,
    s: str,
    s_idx: int,
    primary_preds: dict[str, Floats],
    v: dict[str, Any],
    *,
    include_tonight: bool = True,
) -> Floats:
    """Design matrix for stacked ``p_pts_100`` and ``p_tspct`` from 13 primary Expected Skills."""
    n = len(v["at"])
    half, pad, short = ANCHOR_CLOCKS[s]
    unit = store.stat[s][2]
    lg = unit * store.league_base[s]
    is_share = s in SHARE_SKILLS
    gap = v["gap"]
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
        v["minutes_30"],
        v["minutes_400"],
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
class PrismV3SkillModel:
    """Strictly walk-forward outcome-trained Stage-1 Expected Skills model."""

    store: PrismV3Store
    primary_weights: dict[int, dict[str, Floats]]
    stack_weights: dict[int, dict[str, Floats]]
    shot_base: Floats
    game_medians: dict[str, float]
    skill_league_by_day: Floats  # shape (max_day, 15), causal 365-day rates in skill units

    @classmethod
    def fit_walk_forward(cls, store: PrismV3Store) -> PrismV3SkillModel:
        """Fit all 15 Expected Skills strictly walk-forward across all admissible seasons."""
        require_admissible_season(store.cfg.max_season_end, phase=store.cfg.phase)
        shot_base = _compute_shot_league_base(store)
        game_medians = _compute_game_medians(store)
        ridge = store.cfg.skill_ridge

        # Causal 365-day league rates for every day up to max_day + 30
        pair_all = np.column_stack([c for s in ALL_SKILLS for c in store.stat[s][:2]])
        units = np.array([store.stat[s][2] for s in ALL_SKILLS], dtype=np.float64)
        max_d = int(np.max(store.day)) + 30
        day_grid = np.arange(max_d, dtype=np.int64)
        skill_league_by_day = (
            store.league_rates(pair_all, day_grid, window_days=365) * units[None, :]
        )

        # Build pre-game person features ONCE for all played rows (strictly day < game_day!)
        allowed, usual, rivals, again, theirs = store._skill_game_ctx
        # Game number per (season, team, day)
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

        v_all = build_person_features(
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

        # 1. Fit 13 primary skills via per-season sufficient statistics (exact & super fast!)
        primary_weights: dict[int, dict[str, Floats]] = {s_yr: {} for s_yr in seasons_u}
        oos_primary: dict[str, Floats] = {
            s: np.zeros(len(store.player), dtype=np.float64) for s in PRIMARY_SKILLS
        }

        for s_idx, s in enumerate(PRIMARY_SKILLS):
            n_a, d_a, unit = store.stat[s]
            y_dev = unit * (n_a - d_a * usual[:, s_idx])
            x_full = primary_skill_design(
                store, s, s_idx, v_all, game_medians[s], include_tonight=True
            )
            p_dim = x_full.shape[1]

            # Per-season normal equations (X_y' diag(d_y) X_y, X_y' y_dev_y, sum(d_y))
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
                    # Earliest season fallback: pure anchor EWMA deviation (index 0 = 1.0)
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
                        g_sum, r_sum, w_sum, ridge, unpenalized_last=1
                    )

                # Out-of-sample primary predictions for season eval_s (feeds Stage-1 stacker!)
                idx_e = season_rows[eval_s]
                pred_e = usual[idx_e, s_idx] * unit + x_full[idx_e] @ primary_weights[eval_s][s]
                oos_primary[s][idx_e] = np.clip(
                    pred_e, SKILL_FLOORS.get(s, 0.0), SKILL_CEILINGS.get(s, 100.0)
                )

        # 2. Fit stacked p_pts_100 and p_tspct strictly walk-forward on OOS primary predictions!
        stack_weights: dict[int, dict[str, Floats]] = {s_yr: {} for s_yr in seasons_u}
        for s in STACK_SKILLS:
            s_idx = ALL_SKILLS.index(s)
            n_a, d_a, unit = store.stat[s]
            y_dev = unit * (n_a - d_a * usual[:, s_idx])
            x_st = stack_skill_design(store, s, s_idx, oos_primary, v_all, include_tonight=True)
            p_dim = x_st.shape[1]

            s_grams = {}
            for s_yr in seasons_u:
                # Skip the very first season (1997) from stacker training because its primary
                # predictions were fallback-only; start from seasons with trained primary models.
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
                    # Fallback to analytic scoring/TS (cols 13 & 14)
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
                        g_sum, r_sum, w_sum, ridge, unpenalized_last=1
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
        use_tonight: bool = False,
    ) -> dict[str, Any]:
        """Predict all 15 Expected Skills strictly pre-game on ``day`` (works for pre-debut rookies!)."""
        require_admissible_season(eval_season, phase=self.store.cfg.phase)
        n = len(ids)
        days_raw = np.full(n, int(day), dtype=np.int64)
        eff_days = self.store.still_day(ids, days_raw)

        home_v: Floats | None = None
        opp_all_v: Floats | None = None
        rivals_v: Floats | None = None
        again_v: Floats | None = None
        theirs_v: Floats | None = None
        num_v: Floats | None = None
        if use_tonight:
            home_v, opp_ids, num_v, again_v, theirs_v = self.store.next_game_context(ids, eff_days)
            opp_all_v = self.store.opponent_allowed(opp_ids, eff_days)
            rivals_v = self.store.team_rating_asof(
                opp_ids, eff_days, self.store.season_of(eff_days)
            )

        v = build_person_features(
            self.store,
            ids,
            eff_days,
            home=home_v,
            opp_allowed=opp_all_v,
            rivals=rivals_v,
            again=again_v,
            theirs=theirs_v,
            number=num_v,
            shot_base=self.shot_base,
        )
        # Fallback to latest available trained season if eval_season wasn't in store.season
        avail_s = sorted(self.primary_weights)
        w_season = eval_season if eval_season in self.primary_weights else avail_s[-1]
        pw = self.primary_weights[w_season]
        sw = self.stack_weights[w_season]

        day_clamped = np.clip(eff_days, 0, len(self.skill_league_by_day) - 1)
        lg_rates = self.skill_league_by_day[day_clamped]  # n x 15

        out: dict[str, Any] = {
            "at": v["at"],
            "age": v["age"],
            "seen": v["seen"],
            "gap": v["gap"],
            "minutes_30": v["minutes_30"],
            "minutes_400": v["minutes_400"],
            **{f"t{i}": v[f"t{i}"] for i in range(10)},
        }
        prim_preds: dict[str, Floats] = {}
        for s_idx, s in enumerate(PRIMARY_SKILLS):
            x_p = primary_skill_design(
                self.store, s, s_idx, v, self.game_medians[s], include_tonight=use_tonight
            )
            pred = lg_rates[:, s_idx] + x_p @ pw[s]
            prim_preds[s] = np.clip(pred, SKILL_FLOORS.get(s, 0.0), SKILL_CEILINGS.get(s, 100.0))
            out[s] = prim_preds[s]

        for s in STACK_SKILLS:
            s_idx = ALL_SKILLS.index(s)
            x_s = stack_skill_design(
                self.store, s, s_idx, prim_preds, v, include_tonight=use_tonight
            )
            pred = lg_rates[:, s_idx] + x_s @ sw[s]
            out[s] = np.clip(pred, SKILL_FLOORS.get(s, 0.0), SKILL_CEILINGS.get(s, 100.0))
        return out
