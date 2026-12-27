"""APEX Game Heads (H2 Four-Factor + Diagonal Matchup, H4 Physics Totals) & Two-Arm Ensemble.

Every forecast is strictly walk-forward (only strictly earlier seasons/days enter training and
scaling) and carries an exact row-level player + matchup + team + context attribution ledger
that closes to within 1e-8 on both margin and total.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
import pandas as pd  # type: ignore[import-untyped]
from numpy.typing import NDArray
from scipy.special import expit, logit  # type: ignore[import-untyped]

from bil.models.apex.config import (
    DIAG_CLIP_Z,
    DIAG_RIDGE,
    ENSEMBLE_RS_WEIGHTS,
    MAX_SEASON_END,
    PLAYOFF_WIN_LOGIT_SCALE,
    RS_LOGIT_SHIFT,
    TOTALS_HL_DAYS,
    TOTALS_PO_WEIGHT,
    TOTALS_WEIGHTS,
    require_admissible_game_id,
    require_admissible_season,
)

FloatArray = NDArray[np.float64]
BoolArray = NDArray[np.bool_]
IntArray = NDArray[np.int64]


def ridge_solve(x: FloatArray, y: FloatArray, penalty: FloatArray | float) -> FloatArray:
    """Solve (X'X + diag(penalty)) w = X'y."""
    k = x.shape[1]
    pen = np.broadcast_to(np.asarray(penalty, dtype=np.float64), (k,))
    res: FloatArray = np.linalg.solve(x.T @ x + np.diag(pen), x.T @ y)
    return res


@dataclass(frozen=True)
class H2SeasonState:
    """Fitted walk-forward H2 parameters for a single evaluation season (trained strictly < season)."""

    season_end: int
    names: tuple[str, ...]
    coeff: FloatArray  # shape (2, P): [margin, total]
    match_mx: FloatArray  # shape (K,)
    match_sd_x: FloatArray  # shape (K,)
    match_mz: FloatArray  # shape (K,)
    match_sd_z: FloatArray  # shape (K,)
    match_wd: FloatArray  # shape (K, 2)
    sigma_rs: float
    sigma_po: float


def fit_diagonal_matchup_params(
    off_team: FloatArray,
    def_team: FloatArray,
    resid: FloatArray,
    train: BoolArray,
    ridge_lam: float = DIAG_RIDGE,
    clip_z: float = DIAG_CLIP_Z,
) -> tuple[FloatArray, FloatArray, FloatArray, FloatArray, FloatArray]:
    """Fit diagonal Offense x Opponent-Defense scaling and ridge weights strictly on ``train``."""
    a = np.repeat(train, 2)
    k_feat = off_team.shape[1]

    def _fit_scale(u: FloatArray) -> tuple[FloatArray, FloatArray, FloatArray]:
        if a.any():
            mu = u[a].mean(axis=0)
            sd = u[a].std(axis=0)
        else:
            mu = np.zeros(k_feat, dtype=np.float64)
            sd = np.zeros(k_feat, dtype=np.float64)
        scl = np.divide(1.0, sd, out=np.zeros_like(sd), where=sd > 1e-7)
        z_raw = (u - mu) * scl
        adj = scl / np.maximum(1.0, np.abs(z_raw) / clip_z)
        return (u - mu) * adj, mu, sd

    x_s, mx, sdx = _fit_scale(off_team)
    z_s, mz, sdz = _fit_scale(def_team)
    z_opp = z_s.reshape(-1, 2, k_feat)[:, ::-1].reshape(z_s.shape)
    prod = (x_s * z_opp).reshape(-1, 2, k_feat)
    direct = np.stack([prod[:, 0] - prod[:, 1], prod[:, 0] + prod[:, 1]], axis=1)
    if train.any():
        wd = np.stack(
            [ridge_solve(direct[train, c], resid[train, c], ridge_lam) for c in range(2)],
            axis=1,
        )
    else:
        wd = np.zeros((k_feat, 2), dtype=np.float64)
    return mx, sdx, mz, sdz, wd


def score_diagonal_matchup_single(
    off_home: FloatArray,
    def_home: FloatArray,
    off_away: FloatArray,
    def_away: FloatArray,
    state: H2SeasonState,
    clip_z: float = DIAG_CLIP_Z,
) -> tuple[FloatArray, FloatArray, FloatArray]:
    """Score one game's diagonal matchup layer with exact 50/50 Shapley weights.

    Returns ``(diag_pred (2,), off_w (2, K, 2), def_w (2, K, 2))`` where axis 0 of
    ``off_w``/``def_w`` is ``[home, away]`` and axis 2 is ``[margin, total]``.
    """
    off_pair = np.vstack([off_home, off_away])
    def_pair = np.vstack([def_home, def_away])

    def _apply(u: FloatArray, mu: FloatArray, sd: FloatArray) -> tuple[FloatArray, FloatArray]:
        scl = np.divide(1.0, sd, out=np.zeros_like(sd), where=sd > 1e-7)
        z_raw = (u - mu) * scl
        adj = scl / np.maximum(1.0, np.abs(z_raw) / clip_z)
        return (u - mu) * adj, adj

    x_s, sx = _apply(off_pair, state.match_mx, state.match_sd_x)
    z_s, sz = _apply(def_pair, state.match_mz, state.match_sd_z)
    z_opp = z_s[::-1]
    prod = x_s * z_opp  # (2, K)
    direct = np.stack([prod[0] - prod[1], prod[0] + prod[1]], axis=0)  # (2, K)
    diag_pred = (direct * state.match_wd.T).sum(axis=1)  # (2,)

    d_sign = np.array([[1.0, 1.0], [-1.0, 1.0]], dtype=np.float64)
    over = np.array([1, 0], dtype=np.int64)
    off_w = (
        0.5 * sx[:, :, None] * d_sign[:, None, :] * (z_opp[:, :, None] * state.match_wd[None, :, :])
    )
    def_w = (
        0.5
        * sz[:, :, None]
        * d_sign[over, None, :]
        * (x_s[:, :, None] * state.match_wd[None, :, :])[over]
    )
    check = (
        (off_pair - state.match_mx)[:, :, None] * off_w
        + (def_pair - state.match_mz)[:, :, None] * def_w
    ).sum(axis=(0, 1))
    if float(np.max(np.abs(check - diag_pred))) >= 1e-9:
        raise ValueError("Single-game diagonal matchup Shapley closure failed")
    return diag_pred, off_w, def_w


def diagonal_matchup_layer(
    off_team: FloatArray,
    def_team: FloatArray,
    resid: FloatArray,
    train: BoolArray,
    test: BoolArray,
    ridge_lam: float = DIAG_RIDGE,
    clip_z: float = DIAG_CLIP_Z,
) -> tuple[FloatArray, tuple[FloatArray, FloatArray, FloatArray, FloatArray], FloatArray]:
    """Nine-pair diagonal Offense x Opponent-Defense bilinear layer with exact 50/50 Shapley closure.

    ``off_team`` and ``def_team`` have shape ``(2*N, K)`` interleaved ``[home_0, away_0, home_1, ...]``.
    Normalization uses strictly ``train`` rows only.
    Returns ``(test_pred (n_te, 2), (off_coef, def_coef, mean_o, mean_d), wd (K, 2))``.
    """
    a = np.repeat(train, 2)
    e = np.repeat(test, 2)
    k_feat = off_team.shape[1]

    def _scale(u: FloatArray) -> tuple[FloatArray, FloatArray, FloatArray]:
        if a.any():
            mu = u[a].mean(axis=0)
            sd = u[a].std(axis=0)
        else:
            mu = np.zeros(k_feat, dtype=np.float64)
            sd = np.zeros(k_feat, dtype=np.float64)
        scl = np.divide(1.0, sd, out=np.zeros_like(sd), where=sd > 1e-7)
        z_raw = (u - mu) * scl
        adj = scl / np.maximum(1.0, np.abs(z_raw) / clip_z)
        return (u - mu) * adj, mu, adj[e]

    x_s, mx, sx = _scale(off_team)
    z_s, mz, sz = _scale(def_team)
    z_opp = z_s.reshape(-1, 2, k_feat)[:, ::-1].reshape(z_s.shape)
    prod = (x_s * z_opp).reshape(-1, 2, k_feat)
    direct = np.stack([prod[:, 0] - prod[:, 1], prod[:, 0] + prod[:, 1]], axis=1)  # (N, 2, K)
    if train.any():
        wd = np.stack(
            [ridge_solve(direct[train, c], resid[train, c], ridge_lam) for c in range(2)],
            axis=1,
        )  # (K, 2)
    else:
        wd = np.zeros((k_feat, 2), dtype=np.float64)
    diag_all = (direct * wd.T[None, :, :]).sum(axis=2)  # (N, 2)

    # Exact symmetric two-player Shapley weights: half of each pair's product to offense, half to defense.
    n_te = int(test.sum())
    d_sign = np.stack([np.tile([1.0, -1.0], n_te), np.ones(2 * n_te)], axis=-1)  # (2*n_te, 2)
    over = np.arange(2 * n_te) ^ 1
    off_w = 0.5 * sx[:, :, None] * d_sign[:, None, :] * (z_opp[e, :, None] * wd[None, :, :])
    def_w = 0.5 * sz[:, :, None] * d_sign[over, None, :] * (x_s[e, :, None] * wd[None, :, :])[over]
    # Exact algebraic closure check (< 1e-9)
    check = ((off_team[e] - mx)[:, :, None] * off_w + (def_team[e] - mz)[:, :, None] * def_w).sum(
        axis=1
    )
    max_err = float(np.max(np.abs(check.reshape(-1, 2, 2).sum(axis=1) - diag_all[test])))
    if max_err >= 1e-9:
        raise ValueError(f"Diagonal matchup Shapley closure failed: max_err={max_err}")
    return diag_all[test], (off_w, def_w, mx, mz), wd


def fit_h2_head_with_states(
    seasons: IntArray,
    is_playoffs: BoolArray,
    y: FloatArray,
    x_design: FloatArray,
    b0: FloatArray,
    prior_sd: FloatArray,
    names: Sequence[str],
    scale_by_sd_names: set[str],
    off_team: FloatArray,
    def_team: FloatArray,
    off_player: FloatArray,
    def_player: FloatArray,
    player_side_idx: IntArray,
    player_share: FloatArray,
    player_raw: dict[str, tuple[FloatArray, FloatArray]],
    player_ids_df: pd.DataFrame,
    game_ids: IntArray,
    warm_var: float,
    eval_seasons: Sequence[int],
    *,
    max_season_end: int = MAX_SEASON_END,
    allow_authorized_2027: bool = False,
) -> tuple[pd.DataFrame, pd.DataFrame, dict[int, H2SeasonState]]:
    """Same exact walk-forward H2 fit as ``fit_h2_head``, also returning per-season fitted states."""
    for s_val in np.unique(seasons).tolist():
        require_admissible_season(
            int(s_val),
            max_season_end=max_season_end,
            allow_authorized_2027=allow_authorized_2027,
        )
    for s_val in eval_seasons:
        require_admissible_season(
            int(s_val),
            max_season_end=max_season_end,
            allow_authorized_2027=allow_authorized_2027,
        )
    for gid in game_ids.tolist():
        require_admissible_game_id(
            int(gid),
            max_season_end=max_season_end,
            allow_authorized_2027=allow_authorized_2027,
        )
    n_games = len(y)
    pred_lin = np.zeros((n_games, 2), dtype=np.float64)
    pred_diag = np.zeros((n_games, 2), dtype=np.float64)
    sigma = np.full(n_games, np.sqrt(warm_var), dtype=np.float64)
    prob = np.full(n_games, 0.5, dtype=np.float64)
    ledger_parts: list[pd.DataFrame] = []
    states: dict[int, H2SeasonState] = {}

    match_names = [f"match_{i}" for i in range(off_team.shape[1])]

    for season in eval_seasons:
        train = (seasons < season) & np.isfinite(y[:, 0]) & np.isfinite(y[:, 1])
        test = seasons == season
        if not test.any():
            continue
        p = np.repeat(prior_sd[None, :], 2, axis=0)
        for k in range(2):
            sd = x_design[train, k].std(axis=0) if train.any() else np.ones(x_design.shape[2])
            sd = np.where(sd > 1e-7, sd, 1.0)
            for i, nm in enumerate(names):
                if nm in scale_by_sd_names:
                    p[k, i] = prior_sd[i] / sd[i]

        y0 = (x_design * b0[None, :, :]).sum(axis=2)
        coeff = b0.copy()
        if train.any():
            for k in range(2):
                pen = (np.array([13.0, 19.0])[k] / p[k]) ** 2
                coeff[k] += ridge_solve(x_design[train, k], (y - y0)[train, k], pen)
        base = (x_design * coeff[None, :, :]).sum(axis=2)
        diag_te, attr, wd = diagonal_matchup_layer(off_team, def_team, y - base, train, test)
        mx_s, sdx_s, mz_s, sdz_s, _ = fit_diagonal_matchup_params(
            off_team, def_team, y - base, train
        )
        pred_lin[test] = base[test]
        pred_diag[test] = base[test] + diag_te

        # Walk-forward residual sigma per regime (RS vs PO)
        old = pred_diag[train, 0] - y[train, 0]
        vv = float(np.mean(old**2)) if len(old) else warm_var
        sig_by_reg: dict[bool, float] = {}
        for reg_flag in (False, True):
            m_tr = is_playoffs[train] == reg_flag
            sig_val = float(np.sqrt(((old[m_tr] ** 2).sum() + 240.0 * vv) / (m_tr.sum() + 240.0)))
            sig_by_reg[reg_flag] = sig_val
            m_te = test & (is_playoffs == reg_flag)
            if m_te.any():
                sigma[m_te] = sig_val
        prob[test] = expit(PLAYOFF_WIN_LOGIT_SCALE * pred_diag[test, 0] / sigma[test])

        states[int(season)] = H2SeasonState(
            season_end=int(season),
            names=tuple(names),
            coeff=coeff.copy(),
            match_mx=mx_s,
            match_sd_x=sdx_s,
            match_mz=mz_s,
            match_sd_z=sdz_s,
            match_wd=wd.copy(),
            sigma_rs=sig_by_reg[False],
            sigma_po=sig_by_reg[True],
        )

        # Exact row-level attribution ledger (players + context row player_id=0)
        ii = test[player_side_idx // 2]
        off_w, def_w, mx, mz = attr
        local = player_side_idx[ii] - 2 * int(np.flatnonzero(test)[0])
        z_match = (
            (off_player[ii] - mx)[:, :, None] * off_w[local]
            + (def_player[ii] - mz)[:, :, None] * def_w[local]
        ) * player_share[ii, None, None]

        uid = player_ids_df.loc[ii].copy().reset_index(drop=True)
        te_gids = game_ids[test]
        ctx = pd.DataFrame(
            {
                "game_id": te_gids,
                "player_id": np.zeros(len(te_gids), dtype=np.int64),
                "team_id": np.zeros(len(te_gids), dtype=np.int64),
                "minutes": np.zeros(len(te_gids), dtype=np.float64),
            }
        )
        cols: dict[str, FloatArray] = {}
        for k, sfx in enumerate(("m", "t")):
            for a_i, nm in enumerate(names):
                vals = player_raw[nm][k][ii] if nm in player_raw else np.zeros(int(ii.sum()))
                cx = np.zeros(len(ctx)) if nm in player_raw else x_design[test, k, a_i]
                cols[f"{sfx}_{nm}"] = np.r_[vals, cx] * coeff[k, a_i]
            for a_i, m_nm in enumerate(match_names):
                cols[f"{sfx}_{m_nm}"] = np.r_[z_match[:, a_i, k], np.zeros(len(ctx))]
        ids = pd.concat([uid, ctx], ignore_index=True)
        ids["season_end"] = int(season)
        led = pd.concat([ids, pd.DataFrame(cols)], axis=1)
        ledger_parts.append(led)

    preds_df = pd.DataFrame(
        {
            "game_id": game_ids,
            "season_end": seasons,
            "is_playoffs": is_playoffs,
            "h2_lin_margin": pred_lin[:, 0],
            "h2_margin": pred_diag[:, 0],
            "h2_total": pred_diag[:, 1],
            "h2_win_prob": prob,
            "h2_sigma": sigma,
        }
    )
    ledger_df = pd.concat(ledger_parts, ignore_index=True) if ledger_parts else pd.DataFrame()
    if len(ledger_df):
        keep_eval = np.isin(seasons, list(eval_seasons))
        verify_ledger_closure(preds_df.loc[keep_eval], ledger_df)
    return preds_df, ledger_df, states


def fit_h2_head(
    seasons: IntArray,
    is_playoffs: BoolArray,
    y: FloatArray,
    x_design: FloatArray,
    b0: FloatArray,
    prior_sd: FloatArray,
    names: Sequence[str],
    scale_by_sd_names: set[str],
    off_team: FloatArray,
    def_team: FloatArray,
    off_player: FloatArray,
    def_player: FloatArray,
    player_side_idx: IntArray,
    player_share: FloatArray,
    player_raw: dict[str, tuple[FloatArray, FloatArray]],
    player_ids_df: pd.DataFrame,
    game_ids: IntArray,
    warm_var: float,
    eval_seasons: Sequence[int],
    *,
    max_season_end: int = MAX_SEASON_END,
    allow_authorized_2027: bool = False,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Walk-forward H2 Physics-Anchored Four-Factor + Diagonal Matchup head with exact ledger closure.

    For each evaluation season ``s`` in ``eval_seasons``, fits strictly on ``seasons < s``.
    Enforces ``require_admissible_season`` / ``require_admissible_game_id`` internally.
    Returns ``(predictions_df, ledger_df)`` where ``ledger_df`` sums to exact ``pred_margin`` and
    ``pred_total`` within 1e-8 on every game.
    """
    preds_df, ledger_df, _ = fit_h2_head_with_states(
        seasons=seasons,
        is_playoffs=is_playoffs,
        y=y,
        x_design=x_design,
        b0=b0,
        prior_sd=prior_sd,
        names=names,
        scale_by_sd_names=scale_by_sd_names,
        off_team=off_team,
        def_team=def_team,
        off_player=off_player,
        def_player=def_player,
        player_side_idx=player_side_idx,
        player_share=player_share,
        player_raw=player_raw,
        player_ids_df=player_ids_df,
        game_ids=game_ids,
        warm_var=warm_var,
        eval_seasons=eval_seasons,
        max_season_end=max_season_end,
        allow_authorized_2027=allow_authorized_2027,
    )
    return preds_df, ledger_df


def verify_ledger_closure(
    preds_df: pd.DataFrame,
    ledger_df: pd.DataFrame,
    margin_col: str = "h2_margin",
    total_col: str = "h2_total",
    tol: float = 1e-8,
) -> tuple[float, float]:
    """Assert exact algebraic closure of player + context ledger onto game margin & total."""
    m_cols = [c for c in ledger_df.columns if c.startswith("m_")]
    t_cols = [c for c in ledger_df.columns if c.startswith("t_")]
    if not m_cols:
        raise ValueError("ledger_df has no m_* attribution columns")
    sum_m = ledger_df[m_cols].sum(axis=1).groupby(ledger_df["game_id"]).sum()
    p_idx = preds_df.set_index("game_id")
    err_m = float(np.max(np.abs(sum_m.loc[p_idx.index].to_numpy() - p_idx[margin_col].to_numpy())))
    if err_m >= tol:
        raise ValueError(f"Margin attribution closure error {err_m:.3e} >= {tol}")
    err_t = 0.0
    if t_cols and total_col in p_idx.columns:
        sum_t = ledger_df[t_cols].sum(axis=1).groupby(ledger_df["game_id"]).sum()
        err_t = float(
            np.max(np.abs(sum_t.loc[p_idx.index].to_numpy() - p_idx[total_col].to_numpy()))
        )
        if err_t >= tol:
            raise ValueError(f"Total attribution closure error {err_t:.3e} >= {tol}")
    return err_m, err_t


def fit_h4_totals(
    days: IntArray,
    seasons: IntArray,
    is_playoffs: BoolArray,
    y_total: FloatArray,
    phys_base: FloatArray,
    x_feats: FloatArray,
    penalties: Sequence[float],
    first_eval_season: int = 2018,
    hl_days: float = TOTALS_HL_DAYS,
    po_weight: float = TOTALS_PO_WEIGHT,
    *,
    max_season_end: int = MAX_SEASON_END,
    allow_authorized_2027: bool = False,
) -> FloatArray:
    """Weekly Monday-refit basketball-physics Totals head centered strictly around ``phys_base``."""
    for s_val in np.unique(seasons).tolist():
        require_admissible_season(
            int(s_val),
            max_season_end=max_season_end,
            allow_authorized_2027=allow_authorized_2027,
        )
    if not np.isfinite(x_feats).all():
        raise ValueError("fit_h4_totals received non-finite values in x_feats")
    n = len(y_total)
    preds = np.full(n, np.nan, dtype=np.float64)
    mondays = days - (days - 1) % 7
    pen_arr = np.asarray(penalties, dtype=np.float64)
    for m_d in np.unique(mondays[seasons >= first_eval_season]):
        te = (mondays == m_d) & (seasons >= first_eval_season)
        tr = (days < m_d) & np.isfinite(y_total) & np.isfinite(phys_base)
        if tr.sum() < 150:
            preds[te] = phys_base[te]
            continue
        w = (0.5 ** ((m_d - days[tr]) / hl_days)) * np.where(is_playoffs[tr], po_weight, 1.0)
        w = w * (len(w) / w.sum())
        mu = np.average(x_feats[tr], axis=0, weights=w)
        sd = np.sqrt(np.average((x_feats[tr] - mu) ** 2, axis=0, weights=w))
        sd = np.where(sd > 1e-7, sd, 1.0)
        xa = np.column_stack([np.ones(int(tr.sum())), (x_feats[tr] - mu) / sd])
        xe = np.column_stack([np.ones(int(te.sum())), (x_feats[te] - mu) / sd])
        coef = np.linalg.solve(
            (xa * w[:, None]).T @ xa + np.diag(np.r_[60.0, pen_arr]),
            (xa * w[:, None]).T @ (y_total[tr] - phys_base[tr]),
        )
        preds[te] = phys_base[te] + xe @ coef
    return preds


def combine_two_arm_rs(
    h2_margin: FloatArray,
    v2_margin: FloatArray,
    v2_prob: FloatArray,
    weights: tuple[float, float] = ENSEMBLE_RS_WEIGHTS,
    logit_shift: float = RS_LOGIT_SHIFT,
) -> tuple[FloatArray, FloatArray]:
    """Frozen 50/50 regular-season ensemble margin and logit-shifted win probability."""
    w1, w2 = weights
    if abs((w1 + w2) - 1.0) > 1e-12:
        raise ValueError(f"Ensemble weights must sum to 1.0, got {weights}")
    ens_margin = w1 * h2_margin + w2 * v2_margin
    v2_p_clip = np.clip(v2_prob, 1e-6, 1.0 - 1e-6)
    ens_prob = expit(logit(v2_p_clip) + logit_shift * (ens_margin - v2_margin))
    return ens_margin, ens_prob


def combine_totals(
    h4_total: FloatArray,
    h2_total: FloatArray,
    weights: tuple[float, float] = TOTALS_WEIGHTS,
) -> FloatArray:
    """Frozen 75/25 basketball-physics Totals ensemble."""
    w4, w2 = weights
    if abs((w4 + w2) - 1.0) > 1e-12:
        raise ValueError(f"Totals weights must sum to 1.0, got {weights}")
    return w4 * h4_total + w2 * h2_total
