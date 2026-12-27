"""Pre-registered H4 basketball-physics Totals online recursion & feature builder (#996).

Moves the opponent-adjusted Kalman Pace, ORtg/DRtg, Whistle (FTr), 3PA-rate, HCA, Playoff shift,
coach-pace, and league scoring-environment recursions into tracked library code so zero H4
hyperparameters live ad-hoc in external scripts.

Enforces:
  - Strict pregame causality (each date's features are emitted strictly BEFORE absorbing that date).
  - Hard season admissibility via ``require_admissible_season``.
  - Zero silent zero-filling of missing player box-rate rows (raises loudly on NaN / missing rates).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

import numpy as np
import pandas as pd  # type: ignore[import-untyped]
from numpy.typing import NDArray

from bil.models.apex.config import (
    H4_PLAYER_RATE_NAMES,
    H4_RECURSION,
    MAX_SEASON_END,
    H4RecursionConfig,
    require_admissible_game_id,
    require_admissible_season,
)

FloatArray = NDArray[np.float64]


@dataclass(frozen=True)
class BoxSummary:
    """Team-game box totals required for opponent-adjusted H4 online state updates."""

    pts: float
    fga: float
    fg3a: float
    fta: float
    oreb: float
    tov: float
    tmin: float = 240.0


def build_h4_totals_features(
    games_df: pd.DataFrame,
    box_map: Mapping[tuple[str, int], BoxSummary],
    cfg: H4RecursionConfig = H4_RECURSION,
    *,
    max_season_end: int = MAX_SEASON_END,
    allow_authorized_2027: bool = False,
    allow_missing_coaches: bool = False,
    min_valid_coach_frac: float = 0.90,
) -> tuple[FloatArray, FloatArray]:
    """Build strictly causal H4 physics baseline and 18-column feature matrix.

    ``games_df`` must be ordered by ``(game_date, game_id)`` (or will be iterated chronologically by
    ``game_date`` while preserving input row alignment) and contain columns:
    ``game_id_str``, ``season_end``, ``game_date``, ``is_playoffs``, ``home_team_id``,
    ``away_team_id``, ``actual_total``, ``altitude``, ``neutral``, ``b2b_sum``, ``lg_pace_cal``,
    ``h_coach``, ``a_coach``, ``pl_od_sum``, ``tm_od_sum``, plus ``{name}_sum`` for each name in
    ``H4_PLAYER_RATE_NAMES``.

    Raises ``ValueError`` on inadmissible seasons/game IDs, missing/non-finite input columns,
    zero-filled (one- or two-team) player rates, or missing coach IDs (unless
    ``allow_missing_coaches=True``).
    """
    n = len(games_df)
    if n == 0:
        raise ValueError("games_df is empty")

    for s_val in np.unique(games_df["season_end"].to_numpy(dtype=np.int64)).tolist():
        require_admissible_season(
            int(s_val),
            max_season_end=max_season_end,
            allow_authorized_2027=allow_authorized_2027,
        )
    for gid in games_df["game_id_str"].astype(str).tolist():
        require_admissible_game_id(
            gid,
            max_season_end=max_season_end,
            allow_authorized_2027=allow_authorized_2027,
        )

    req_numeric_cols = (
        "lg_pace_cal",
        "pl_od_sum",
        "tm_od_sum",
        "b2b_sum",
        "altitude",
        "neutral",
    )
    for col in req_numeric_cols:
        if col not in games_df.columns:
            raise ValueError(f"Missing required H4 input column {col!r}")
        arr = games_df[col].to_numpy(dtype=np.float64)
        if not np.isfinite(arr).all():
            bad = int((~np.isfinite(arr)).sum())
            raise ValueError(f"Column {col!r} has {bad} non-finite values")

    for col in ("h_coach", "a_coach"):
        if col not in games_df.columns:
            raise ValueError(f"Missing required coach column {col!r}")
        if games_df[col].isna().any():
            bad = int(games_df[col].isna().sum())
            raise ValueError(f"Coach column {col!r} has {bad} null/NaN values")
    hc_arr = games_df["h_coach"].to_numpy(dtype=np.int64)
    ac_arr = games_df["a_coach"].to_numpy(dtype=np.int64)
    valid_coach_frac = float(((hc_arr > 0) & (ac_arr > 0)).mean())
    if not allow_missing_coaches and valid_coach_frac < min_valid_coach_frac:
        raise ValueError(
            f"Coach IDs are missing/non-positive on {100.0 * (1.0 - valid_coach_frac):.1f}% of games "
            f"(valid_frac={valid_coach_frac:.3f} < {min_valid_coach_frac:.2f}); "
            "pass allow_missing_coaches=True only if intentional"
        )

    rate_cols = [f"{nm}_sum" for nm in H4_PLAYER_RATE_NAMES]
    for col in rate_cols:
        if col not in games_df.columns:
            raise ValueError(f"Missing required player rate column {col!r}")
        arr = games_df[col].to_numpy(dtype=np.float64)
        if not np.isfinite(arr).all():
            bad = int((~np.isfinite(arr)).sum())
            raise ValueError(
                f"Column {col!r} has {bad} non-finite values; zero-filling missing minutes is forbidden"
            )
        if col == "pl_poss36_sum" and float(arr.min()) <= 100.0:
            bad_zero = int((arr <= 100.0).sum())
            raise ValueError(
                f"pl_poss36_sum has {bad_zero} one- or two-team missing rows (min={arr.min():.3f}); "
                "missing minutes detected"
            )
        if float(arr.min()) <= 0.0:
            bad_nonpos = int((arr <= 0.0).sum())
            raise ValueError(
                f"Column {col!r} has {bad_nonpos} non-positive rows (min={arr.min():.3f}); "
                "zero-filling missing player rates is forbidden"
            )

    df = games_df.reset_index(drop=True)
    teams = sorted(set(df["home_team_id"].astype(int)).union(set(df["away_team_id"].astype(int))))
    t_idx = {t: i for i, t in enumerate(teams)}
    nt = len(teams)

    pace_lv = cfg.init_pace_lv
    ortg_lv = cfg.init_ortg_lv
    ftr_lv = cfg.init_ftr_lv
    r3_lv = cfg.init_r3_lv
    hca_rs = cfg.init_hca_rs
    hca_po = cfg.init_hca_po
    po_pace = cfg.init_po_pace_shift
    po_ortg = cfg.init_po_ortg_shift

    pace_t = np.zeros(nt, dtype=np.float64)
    ortg_t = np.zeros(nt, dtype=np.float64)
    drtg_t = np.zeros(nt, dtype=np.float64)
    ftr_o = np.zeros(nt, dtype=np.float64)
    ftr_d = np.zeros(nt, dtype=np.float64)
    r3_o = np.zeros(nt, dtype=np.float64)
    r3_d = np.zeros(nt, dtype=np.float64)
    coach_pace: dict[int, tuple[float, float]] = {}

    oa_tot = np.zeros(n, dtype=np.float64)
    oa_pace = np.zeros(n, dtype=np.float64)
    oa_h_or = np.zeros(n, dtype=np.float64)
    oa_a_or = np.zeros(n, dtype=np.float64)
    oa_ftr = np.zeros(n, dtype=np.float64)
    oa_r3 = np.zeros(n, dtype=np.float64)
    cp_sum = np.zeros(n, dtype=np.float64)
    lg_env = np.zeros(n, dtype=np.float64)
    po_drop_arr = np.zeros(n, dtype=np.float64)

    num_t = cfg.env_init_total * cfg.env_init_weight
    den_t = cfg.env_init_weight
    num_pt = cfg.po_drop_init * cfg.po_drop_weight
    den_pt = cfg.po_drop_weight
    cur_s: int | None = None

    for _, day_df in df.groupby("game_date", sort=True):
        sd_y = int(day_df["season_end"].iloc[0])
        if cur_s is not None and sd_y != cur_s:
            pace_t *= cfg.decay_pace
            ortg_t *= cfg.decay_ortg
            drtg_t *= cfg.decay_drtg
            ftr_o *= cfg.decay_ftr
            ftr_d *= cfg.decay_ftr
            r3_o *= cfg.decay_r3
            r3_d *= cfg.decay_r3
        cur_s = sd_y
        cur_env = num_t / den_t
        cur_pd = num_pt / den_pt

        # Step 1: Emit strictly pregame expectations BEFORE absorbing today's games
        for r in day_df.itertuples():
            i = int(r.Index)
            hi = t_idx[int(r.home_team_id)]
            ai = t_idx[int(r.away_team_id)]
            is_po = 1.0 if bool(r.is_playoffs) else 0.0
            hm = 1.0 - float(r.neutral)
            ep = pace_lv + pace_t[hi] + pace_t[ai] + po_pace * is_po
            hb = 0.5 * (hca_po if is_po > 0.5 else hca_rs) * hm
            eho = ortg_lv + ortg_t[hi] - drtg_t[ai] + hb + po_ortg * is_po
            eao = ortg_lv + ortg_t[ai] - drtg_t[hi] - hb + po_ortg * is_po
            oa_pace[i] = ep
            oa_h_or[i] = eho
            oa_a_or[i] = eao
            oa_tot[i] = ep * (eho + eao) / 100.0
            oa_ftr[i] = 2.0 * ftr_lv + ftr_o[hi] + ftr_d[ai] + ftr_o[ai] + ftr_d[hi]
            oa_r3[i] = 2.0 * r3_lv + r3_o[hi] + r3_d[ai] + r3_o[ai] + r3_d[hi]
            hc_s, hc_n = coach_pace.get(int(r.h_coach), (0.0, 0.0))
            ac_s, ac_n = coach_pace.get(int(r.a_coach), (0.0, 0.0))
            cp_sum[i] = hc_s / (hc_n + cfg.coach_prior_games) + ac_s / (
                ac_n + cfg.coach_prior_games
            )
            lg_env[i] = cur_env
            po_drop_arr[i] = cur_pd if is_po > 0.5 else 0.0

        # Step 2: Absorb today's completed games strictly AFTER emitting
        for r in day_df.itertuples():
            act_tot = float(r.actual_total)
            is_po_b = bool(r.is_playoffs)
            if np.isfinite(act_tot):
                if not is_po_b:
                    d_dec = 0.5 ** (1.0 / cfg.env_halflife_games)
                    num_t = num_t * d_dec + act_tot
                    den_t = den_t * d_dec + 1.0
                else:
                    num_pt = num_pt * cfg.po_drop_decay + (act_tot - cur_env)
                    den_pt = den_pt * cfg.po_drop_decay + 1.0

            gid_s = str(r.game_id_str)
            bh = box_map.get((gid_s, int(r.home_team_id)))
            ba = box_map.get((gid_s, int(r.away_team_id)))
            if bh is None or ba is None:
                continue
            hi = t_idx[int(r.home_team_id)]
            ai = t_idx[int(r.away_team_id)]
            is_po = 1.0 if is_po_b else 0.0
            hm = 1.0 - float(r.neutral)
            poss = 0.5 * (
                (bh.fga + 0.44 * bh.fta - bh.oreb + bh.tov)
                + (ba.fga + 0.44 * ba.fta - ba.oreb + ba.tov)
            )
            if not (70.0 <= poss <= 125.0):
                continue
            p48 = poss * (240.0 / max(200.0, float(bh.tmin)))
            ep = pace_lv + pace_t[hi] + pace_t[ai] + po_pace * is_po
            err_p = float(np.clip(p48 - ep, -cfg.clip_pace_err, cfg.clip_pace_err))
            if not is_po_b:
                pace_lv += cfg.lr_pace_lv * err_p
                pace_t[hi] += cfg.lr_pace_team * err_p
                pace_t[ai] += cfg.lr_pace_team * err_p
            else:
                po_pace += cfg.lr_po_pace_shift * err_p
                pace_t[hi] += cfg.lr_po_pace_team * err_p
                pace_t[ai] += cfg.lr_po_pace_team * err_p
            pace_t -= pace_t.mean()

            for cid in (int(r.h_coach), int(r.a_coach)):
                if cid > 0:
                    cs, cn = coach_pace.get(cid, (0.0, 0.0))
                    coach_pace[cid] = (cs + (p48 - pace_lv), cn + 1.0)

            h_or = 100.0 * bh.pts / poss
            a_or = 100.0 * ba.pts / poss
            hb = 0.5 * (hca_po if is_po_b else hca_rs) * hm
            eh = float(
                np.clip(
                    h_or - (ortg_lv + ortg_t[hi] - drtg_t[ai] + hb + po_ortg * is_po),
                    -cfg.clip_ortg_err,
                    cfg.clip_ortg_err,
                )
            )
            ea = float(
                np.clip(
                    a_or - (ortg_lv + ortg_t[ai] - drtg_t[hi] - hb + po_ortg * is_po),
                    -cfg.clip_ortg_err,
                    cfg.clip_ortg_err,
                )
            )
            if not is_po_b:
                ortg_lv += cfg.lr_ortg_lv * (eh + ea)
                rt = cfg.lr_ortg_team
                if hm > 0.5:
                    hca_rs += cfg.lr_hca_rs * (
                        (h_or - a_or)
                        - ((ortg_t[hi] + drtg_t[hi]) - (ortg_t[ai] + drtg_t[ai]))
                        - hca_rs
                    )
            else:
                po_ortg += cfg.lr_po_ortg_shift * (eh + ea)
                rt = cfg.lr_po_ortg_team
                if hm > 0.5:
                    hca_po += cfg.lr_hca_po * (
                        (h_or - a_or)
                        - ((ortg_t[hi] + drtg_t[hi]) - (ortg_t[ai] + drtg_t[ai]))
                        - hca_po
                    )
            ortg_t[hi] += rt * eh
            drtg_t[ai] -= rt * eh
            ortg_t[ai] += rt * ea
            drtg_t[hi] -= rt * ea
            ortg_t -= ortg_t.mean()
            drtg_t -= drtg_t.mean()

            hf = 100.0 * bh.fta / poss
            af = 100.0 * ba.fta / poss
            efh = float(
                np.clip(hf - (ftr_lv + ftr_o[hi] + ftr_d[ai]), -cfg.clip_ftr_err, cfg.clip_ftr_err)
            )
            efa = float(
                np.clip(af - (ftr_lv + ftr_o[ai] + ftr_d[hi]), -cfg.clip_ftr_err, cfg.clip_ftr_err)
            )
            if not is_po_b:
                ftr_lv += cfg.lr_ftr_lv * (efh + efa)
            ftr_o[hi] += cfg.lr_ftr_team * efh
            ftr_d[ai] += cfg.lr_ftr_team * efh
            ftr_o[ai] += cfg.lr_ftr_team * efa
            ftr_d[hi] += cfg.lr_ftr_team * efa
            ftr_o -= ftr_o.mean()
            ftr_d -= ftr_d.mean()

            h3 = 100.0 * bh.fg3a / poss
            a3 = 100.0 * ba.fg3a / poss
            e3h = float(
                np.clip(h3 - (r3_lv + r3_o[hi] + r3_d[ai]), -cfg.clip_r3_err, cfg.clip_r3_err)
            )
            e3a = float(
                np.clip(a3 - (r3_lv + r3_o[ai] + r3_d[hi]), -cfg.clip_r3_err, cfg.clip_r3_err)
            )
            if not is_po_b:
                r3_lv += cfg.lr_r3_lv * (e3h + e3a)
            r3_o[hi] += cfg.lr_r3_off * e3h
            r3_d[ai] += cfg.lr_r3_def * e3h
            r3_o[ai] += cfg.lr_r3_off * e3a
            r3_d[hi] += cfg.lr_r3_def * e3a
            r3_o -= r3_o.mean()
            r3_d -= r3_d.mean()

    lg_pace = df["lg_pace_cal"].to_numpy(dtype=np.float64)
    phys_base = lg_env + po_drop_arr
    x_feats = np.column_stack(
        [
            oa_tot - lg_env,
            oa_pace - lg_pace,
            (oa_h_or + oa_a_or) - 2.0 * (lg_env / (2.0 * lg_pace / 100.0)),
            oa_ftr,
            oa_r3,
            df["pl_od_sum"].to_numpy(dtype=np.float64),
            df["tm_od_sum"].to_numpy(dtype=np.float64),
            cp_sum,
            df["b2b_sum"].to_numpy(dtype=np.float64),
            df["altitude"].to_numpy(dtype=np.float64),
            df["is_playoffs"].to_numpy(dtype=np.float64),
            *[df[col].to_numpy(dtype=np.float64) for col in rate_cols],
        ]
    )
    if not np.isfinite(x_feats).all():
        raise ValueError("Non-finite values generated in H4 feature matrix")
    return phys_base, x_feats
