"""Orthogonal pure-PBP 4-season (3-year lookback) Playoff-weighted Ridge RAPM arm (#996).

Selected strictly on DEV Playoffs (2019–24, n = 503, 90 series):
  - Completely independent of APEX H2's 5-stage box/tracking/role priors, Four-Factor terms,
    and 9-pair diagonal bilinear matchups: fits pure multi-season FT-aware possession RAPM
    over ``[target_season_end - 3 .. target_season_end]`` (4 seasons) with
    ``season_decay = 0.65``, ``po_poss_weight = 2.0``, ``ridge_lambda = 3500.0``.
  - Strictly causal: uses ONLY possessions with ``day < po_start_ord`` before each Playoff season.
  - 100% linear in players (``5.0 * sum(minutes * (o_rapm + d_rapm)) / 240.0``), preserving exact
    algebraic player-level margin attribution when blended with APEX H2 (75/25).
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import numpy as np
from numpy.typing import NDArray
from scipy import sparse  # type: ignore[import-untyped]
from scipy.sparse.linalg import lsqr  # type: ignore[import-untyped]
from scipy.special import expit  # type: ignore[import-untyped]

from bil.models.apex.config import (
    ENSEMBLE_PO_WEIGHTS,
    MAX_SEASON_END,
    PLAYOFF_RAPM_CONFIG,
    PLAYOFF_WIN_LOGIT_SCALE,
    PlayoffRapmConfig,
    require_admissible_season,
)

FloatArray = NDArray[np.float64]
IntArray = NDArray[np.int64]


def fit_pre_playoff_rapm_from_arrays(
    season_panels: Sequence[tuple[int, dict[str, np.ndarray]]],
    players: IntArray,
    target_season_end: int,
    po_start_ord: int,
    cfg: PlayoffRapmConfig = PLAYOFF_RAPM_CONFIG,
    *,
    max_season_end: int = MAX_SEASON_END,
    allow_authorized_2027: bool = False,
) -> tuple[FloatArray, FloatArray]:
    """Fit pure-PBP multi-season Playoff-weighted Ridge RAPM from in-memory panel dicts.

    ``season_panels`` is a sequence of ``(season_end, panel_dict)`` pairs containing keys
    ``day``, ``Y``, ``ctx``, ``reg``, ``idx``, ``ft``, ``off``, ``defn``.
    Only possessions strictly prior to ``po_start_ord`` are admitted.
    """
    require_admissible_season(
        target_season_end,
        max_season_end=max_season_end,
        allow_authorized_2027=allow_authorized_2027,
    )
    n_p = int(players.size)
    if n_p == 0:
        raise ValueError("players array is empty")

    rows_o: list[np.ndarray] = []
    cols_o: list[np.ndarray] = []
    vals_o: list[np.ndarray] = []
    y_list: list[FloatArray] = []
    w_list: list[FloatArray] = []
    row_off = 0

    min_s = target_season_end - cfg.lookback_seasons
    for s_end, z in season_panels:
        require_admissible_season(
            int(s_end),
            max_season_end=max_season_end,
            allow_authorized_2027=allow_authorized_2027,
        )
        if s_end < min_s or s_end > target_season_end:
            continue
        day = np.asarray(z["day"], dtype=np.int64)
        keep_p = day < po_start_ord
        if not keep_p.any():
            continue

        age_s = target_season_end - int(s_end)
        s_wt = cfg.season_decay**age_s
        y_mat = np.asarray(z["Y"], dtype=np.float64)
        y_poss = 0.5 * y_mat[keep_p, 0] + 0.5 * y_mat[keep_p, 1]
        ctx = np.asarray(z["ctx"], dtype=np.float64)[keep_p]
        reg_b = np.asarray(z["reg"], dtype=bool)[keep_p]

        margin_abs = np.abs(ctx[:, 1])
        late = ctx[:, 4] > 0.5
        ot = ctx[:, 5] > 0.5
        lev = np.where(ot, 1.0, 1.0 / (1.0 + (margin_abs / np.where(late, 14.0, 22.0)) ** 2))
        w_p = (s_wt * lev * np.where(reg_b, 1.0, cfg.po_poss_weight)).astype(np.float64)

        seg_p = np.asarray(z["idx"], dtype=np.int64)
        keep_idx = np.flatnonzero(keep_p)
        p_map = np.full(day.size, -1, dtype=np.int64)
        p_map[keep_idx] = np.arange(keep_idx.size, dtype=np.int64)
        seg_new = p_map[seg_p]
        smask = seg_new >= 0
        sp = seg_new[smask] + row_off
        sw = np.asarray(z["ft"], dtype=np.float64)[smask]

        off_ids = np.asarray(z["off"], dtype=np.int64)[smask]
        def_ids = np.asarray(z["defn"], dtype=np.int64)[smask]
        soff = np.searchsorted(players, off_ids)
        sdef = np.searchsorted(players, def_ids)
        valid_off = (soff < n_p) & (players[np.minimum(soff, n_p - 1)] == off_ids)
        valid_def = (sdef < n_p) & (players[np.minimum(sdef, n_p - 1)] == def_ids)
        if not (valid_off.all() and valid_def.all()):
            raise ValueError(
                f"Panel for season_end={s_end} contains player IDs absent from players"
            )

        for k in range(5):
            rows_o.append(sp)
            cols_o.append(soff[:, k])
            vals_o.append(sw)
            rows_o.append(sp)
            cols_o.append(n_p + sdef[:, k])
            vals_o.append(-sw)

        y_list.append(y_poss)
        w_list.append(w_p)
        row_off += int(keep_idx.size)

    if not y_list:
        raise ValueError(
            f"No strictly prior possessions found before po_start_ord={po_start_ord} "
            f"for target_season_end={target_season_end}"
        )

    y_vec = np.concatenate(y_list)
    w_vec = np.concatenate(w_list)
    n_rows = int(y_vec.size)
    r_idx = np.concatenate(rows_o)
    c_idx = np.concatenate(cols_o)
    v_arr = np.concatenate(vals_o)
    sw_vec = np.sqrt(w_vec)

    x_mat = sparse.csr_matrix((v_arr * sw_vec[r_idx], (r_idx, c_idx)), shape=(n_rows, 2 * n_p))
    y_mean = float(np.average(y_vec, weights=w_vec))
    y_c = (y_vec - y_mean) * sw_vec
    sol = np.asarray(
        lsqr(x_mat, y_c, damp=float(np.sqrt(cfg.ridge_lambda)), atol=1e-6, btol=1e-6)[0],
        dtype=np.float64,
    )
    return sol[:n_p].copy(), sol[n_p : 2 * n_p].copy()


def fit_pre_playoff_rapm(
    panels_dir: Path,
    players: IntArray,
    target_season_end: int,
    po_start_ord: int,
    cfg: PlayoffRapmConfig = PLAYOFF_RAPM_CONFIG,
    *,
    max_season_end: int = MAX_SEASON_END,
    allow_authorized_2027: bool = False,
) -> tuple[FloatArray, FloatArray]:
    """Load lookback ``.npz`` panels from ``panels_dir`` and fit strictly causal pre-Playoff RAPM."""
    require_admissible_season(
        target_season_end,
        max_season_end=max_season_end,
        allow_authorized_2027=allow_authorized_2027,
    )
    loaded: list[tuple[int, dict[str, np.ndarray]]] = []
    min_s = max(1997, target_season_end - cfg.lookback_seasons)
    for s_end in range(min_s, target_season_end + 1):
        p_path = panels_dir / f"{s_end - 1}.npz"
        if not p_path.is_file():
            raise FileNotFoundError(
                f"Required Playoff RAPM panel missing for season_end={s_end}: {p_path}"
            )
        with np.load(p_path, allow_pickle=False) as z:
            loaded.append(
                (s_end, {k: z[k] for k in ("day", "Y", "ctx", "reg", "idx", "ft", "off", "defn")})
            )
    return fit_pre_playoff_rapm_from_arrays(
        loaded,
        players,
        target_season_end,
        po_start_ord,
        cfg=cfg,
        max_season_end=max_season_end,
        allow_authorized_2027=allow_authorized_2027,
    )


def fit_playoff_rapm_head(
    seasons: IntArray,
    y_margin: FloatArray,
    home_eff: FloatArray,
    rapm_diff: FloatArray,
    rest_diff: FloatArray,
    altitude: FloatArray,
    eval_seasons: Sequence[int],
    cfg: PlayoffRapmConfig = PLAYOFF_RAPM_CONFIG,
    *,
    max_season_end: int = MAX_SEASON_END,
    allow_authorized_2027: bool = False,
) -> tuple[FloatArray, dict[int, FloatArray]]:
    """Strictly expanding-season Bayesian ridge head for the Playoff pure-PBP RAPM arm.

    Returns ``(predictions, coef_by_season)`` where each ``eval_season`` is fitted ONLY on
    strictly earlier Playoff seasons ``seasons < s`` anchored to the domain physics prior.
    """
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
    x_po = np.column_stack([home_eff, rapm_diff, rest_diff, altitude]).astype(np.float64)
    if not np.isfinite(x_po).all():
        raise ValueError("Non-finite values in Playoff RAPM head design matrix")

    b_prior = np.array(
        [cfg.hca_prior, cfg.rapm_slope_prior, cfg.rest_prior, cfg.altitude_prior],
        dtype=np.float64,
    )
    lam_b = np.diag(np.asarray(cfg.prior_penalties, dtype=np.float64))
    preds = np.full(len(seasons), np.nan, dtype=np.float64)
    coefs: dict[int, FloatArray] = {}

    for s in eval_seasons:
        tr = (seasons < s) & np.isfinite(y_margin)
        te = seasons == s
        if not te.any():
            continue
        if tr.any():
            x_tr = x_po[tr]
            y_tr = y_margin[tr]
            beta = b_prior + np.linalg.solve(
                x_tr.T @ x_tr + lam_b,
                x_tr.T @ (y_tr - x_tr @ b_prior),
            )
        else:
            beta = b_prior.copy()
        coefs[int(s)] = beta
        preds[te] = x_po[te] @ beta
    return preds, coefs


def combine_playoff_arms(
    h2_margin: FloatArray,
    rapm_margin: FloatArray,
    h2_sigma: FloatArray,
    weights: tuple[float, float] = ENSEMBLE_PO_WEIGHTS,
    win_logit_scale: float = PLAYOFF_WIN_LOGIT_SCALE,
) -> tuple[FloatArray, FloatArray]:
    """Combine APEX H2 (75%) and Pure-PBP Playoff RAPM (25%) margins and win probabilities."""
    w1, w2 = weights
    if abs((w1 + w2) - 1.0) > 1e-12:
        raise ValueError(f"Playoff ensemble weights must sum to 1.0, got {weights}")
    ens_margin = w1 * h2_margin + w2 * rapm_margin
    ens_prob = expit(win_logit_scale * ens_margin / np.maximum(h2_sigma, 1e-6))
    return ens_margin, ens_prob
