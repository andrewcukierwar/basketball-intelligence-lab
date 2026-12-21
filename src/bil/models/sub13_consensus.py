"""M12 v3 Consensus player-rating, walk-forward EB availability, and era-decoupled margin head (#740).

All calibration slopes, Empirical Bayes status play probabilities, and weekly ridge fits
use strictly earlier matured games (``known_ord < cutoff``). No future games, realized
same-game minutes, or market prices ever enter predictions.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Mapping, Sequence
from itertools import groupby
from typing import Literal

import numpy as np
from numpy.typing import NDArray

from bil.data.sub13_reports import Report
from bil.evaluation.m11_ratings import RatingAdapter, checked_snapshot
from bil.evaluation.sub13_baseline import DEV, Forecast, require_keys
from bil.evaluation.sub13_rotation import Game
from bil.evaluation.sub13_workload import Panel
from bil.models import m12_direct_margin_v2 as v2
from bil.models.availability_minutes import WEIGHTS as BASE_WEIGHTS
from bil.models.sub13_minutes import allocate
from bil.models.team_outcomes import BoxIndex

Vector = NDArray[np.float64]

CORE6_ARMS: tuple[str, ...] = (
    "epm_v2",
    "xpm",
    "darko_dpm",
    "openrapm",
    "ei_daily",
    "current_pulse",
)
EB_STATUSES: tuple[str, ...] = ("doubtful", "questionable", "probable")
EB_PRIOR_N = 50.0
SLOPE_PRIOR_N_ARM = 120.0
SLOPE_PRIOR_SD_ARM = 6.0
SLOPE_PRIOR_ARM = 1.0
SLOPE_PRIOR_N_684 = 200.0
SLOPE_PRIOR_SD_684 = 7.5
SLOPE_PRIOR_684 = 0.80
PRECISION_GAMMA = 0.25
PRECISION_MIN_GAMES = 100
W684_DEFAULT = 0.15
PENALTY_ND_AVAIL_ERA = 500.0
PENALTY_ABSENCE = 196.0
PENALTY_LC_XORTG = 250.0

ConsensusMode = Literal["core6_eb_lc", "all10_prec_eb_lc"]
CANDIDATE_MODES: tuple[ConsensusMode, ...] = ("core6_eb_lc", "all10_prec_eb_lc")


def return_eb_minutes(
    games: Sequence[Game],
    panel: Panel,
    reports: Mapping[int, Report],
    index: BoxIndex,
    *,
    prior_n: float = EB_PRIOR_N,
) -> tuple[dict[tuple[int, str], dict[int, float]], dict[str, float]]:
    """Apply strictly walk-forward Empirical Bayes status play probabilities to Return minutes.

    Updates Beta-Binomial play rates for ``doubtful``, ``questionable``, and ``probable``
    strictly from matured earlier games (``known_ord < game_day``). Keeps ``out = 0`` and
    ``available = 1``. Unsupported teams keep their original Return fallback unchanged.
    """
    if prior_n <= 0 or not math.isfinite(prior_n):
        raise ValueError("prior_n must be positive and finite")
    counts = {s: float(prior_n) for s in EB_STATUSES}
    plays = {s: float(prior_n) * BASE_WEIGHTS[s] for s in EB_STATUSES}

    by_day: dict[int, list[Game]] = defaultdict(list)
    for g in games:
        by_day[g.day.toordinal()].append(g)

    matured_queue: dict[int, list[tuple[str, float]]] = defaultdict(list)
    minutes_out: dict[tuple[int, str], dict[int, float]] = {}

    for day_ord in sorted(by_day):
        for k_ord in sorted(k for k in matured_queue if k < day_ord):
            for status, played in matured_queue.pop(k_ord):
                counts[status] += 1.0
                plays[status] += played
        cur_weights = {
            "out": 0.0,
            "doubtful": plays["doubtful"] / counts["doubtful"],
            "questionable": plays["questionable"] / counts["questionable"],
            "probable": plays["probable"] / counts["probable"],
            "available": 1.0,
        }
        for g in by_day[day_ord]:
            if g.game_id not in panel:
                raise ValueError(f"missing panel entry for game {g.game_id}")
            rep = reports.get(g.game_id)
            home_w, away_w = panel[g.game_id]
            for team, side_w in ((g.home_team, home_w), (g.away_team, away_w)):
                base_ret = side_w.minutes["return"]
                statuses = (
                    rep.team_statuses(team) if (rep and side_w.reason == "reported") else None
                )
                if statuses is None:
                    minutes_out[(g.game_id, team)] = dict(base_ret)
                    continue
                if rep is not None and (
                    rep.day != g.day or (rep.published and rep.published > rep.origin)
                ):
                    raise ValueError(f"invalid report clock for game {g.game_id}")
                adjusted: dict[int, float] = {}
                for pid, mins in base_ret.items():
                    st = statuses.get(pid)
                    if st is not None and st in cur_weights and BASE_WEIGHTS[st] > 0.0:
                        adjusted[pid] = mins * (cur_weights[st] / BASE_WEIGHTS[st])
                    else:
                        adjusted[pid] = mins
                allocated = allocate(adjusted)
                minutes_out[(g.game_id, team)] = (
                    allocated if allocated is not None else dict(base_ret)
                )
                # Enqueue matured participation observations strictly for future days (> known_ord).
                actual = index.minutes.get((g.game_id_str, team), {})
                for pid, st in statuses.items():
                    if st in counts:
                        matured_queue[g.known_ord].append(
                            (st, 1.0 if actual.get(pid, 0.0) > 0 else 0.0)
                        )

    # Flush remaining observations only for diagnostic reporting of final learned rates.
    final_counts = dict(counts)
    final_plays = dict(plays)
    for pending in matured_queue.values():
        for status, played in pending:
            final_counts[status] += 1.0
            final_plays[status] += played
    final_rates = {s: final_plays[s] / final_counts[s] for s in EB_STATUSES}
    return minutes_out, final_rates


def compute_arm_slot_diffs(
    games: Sequence[Game],
    minutes: Mapping[tuple[int, str], Mapping[int, float]],
    adapters: Mapping[str, RatingAdapter],
    arms: Sequence[str],
) -> dict[str, Vector]:
    """Compute per-arm slot-sum net differential (per-100-poss 5-man slot units) on supplied minutes."""
    out: dict[str, Vector] = {}
    for arm in arms:
        adapter = adapters[arm]
        snaps: dict[tuple[int, object], tuple[dict[int, float], float]] = {}
        arr = np.empty(len(games), dtype=np.float64)
        for i, g in enumerate(games):
            key = (g.season, g.day)
            if key not in snaps:
                sn = checked_snapshot(adapter, g.season, g.day)
                total_map = dict(zip(sn.player_id.tolist(), sn.total_impact.tolist(), strict=True))
                cold_total = float(sn.team().cold)
                snaps[key] = (total_map, cold_total)
            total_map, cold_total = snaps[key]
            h_min = minutes[(g.game_id, g.home_team)]
            a_min = minutes[(g.game_id, g.away_team)]
            h_sum = math.fsum((m / 48.0) * total_map.get(p, cold_total) for p, m in h_min.items())
            a_sum = math.fsum((m / 48.0) * total_map.get(p, cold_total) for p, m in a_min.items())
            arr[i] = h_sum - a_sum
        if not np.isfinite(arr).all():
            raise ValueError(f"nonfinite slot diffs for arm {arm}")
        out[arm] = arr
    return out


def consensus_netdiff(
    pool: Sequence[Game],
    avail_games: Sequence[Game],
    arm_diffs: Mapping[str, Vector],
    arms: Sequence[str],
    *,
    w684: float = W684_DEFAULT,
    precision_gamma: float = 0.0,
    slope_hl_days: float | None = None,
    arm_weights: Mapping[str, float] | None = None,
) -> dict[int, float]:
    """Build strictly walk-forward scale-matched Multi-Rating Consensus in #684 slot units.

    Games before ``DEV[0]`` keep their original ``#684`` ``netdiff_slots`` (preserving warm
    history). From ``DEV[0]`` onward, each M11 arm's scale is mapped into ``#684`` slot units
    at each Monday checkpoint using strictly earlier matured games (``known_ord < cutoff``).
    Optional ``slope_hl_days`` exponentially decays older games during slope calibration to
    prevent cross-era scale drift; optional ``arm_weights`` sets fixed relative arm weights.
    """
    if not 0.0 <= w684 <= 1.0:
        raise ValueError("w684 must lie in [0, 1]")
    if precision_gamma < 0.0 or not math.isfinite(precision_gamma):
        raise ValueError("precision_gamma must be finite and nonnegative")
    if slope_hl_days is not None and (slope_hl_days <= 0.0 or not math.isfinite(slope_hl_days)):
        raise ValueError("slope_hl_days must be positive and finite")
    if arm_weights is not None and precision_gamma > 0.0:
        raise ValueError("arm_weights cannot be combined with precision_gamma > 0")

    base_weights: Vector
    if arm_weights is not None:
        raw_w = np.array([float(arm_weights[a]) for a in arms], dtype=np.float64)
        if not np.isfinite(raw_w).all() or np.any(raw_w < 0.0) or float(np.sum(raw_w)) <= 0.0:
            raise ValueError("invalid arm_weights")
        base_weights = raw_w / float(np.sum(raw_w))
    else:
        base_weights = np.full(len(arms), 1.0 / len(arms), dtype=np.float64)

    result: dict[int, float] = {
        g.game_id: float(g.netdiff_slots) for g in pool if g.season < DEV[0]
    }
    n_av = len(avail_games)
    if n_av == 0:
        return result

    y_av = np.array([g.margin for g in avail_games], dtype=np.float64)
    known_av = np.array([g.known_ord for g in avail_games], dtype=np.int64)
    v684 = np.array([g.netdiff_slots for g in avail_games], dtype=np.float64)

    prior_var_684 = SLOPE_PRIOR_N_684 * (SLOPE_PRIOR_SD_684**2)
    prior_var_arm = SLOPE_PRIOR_N_ARM * (SLOPE_PRIOR_SD_ARM**2)

    for (_season, _wk), grp in groupby(
        range(n_av), key=lambda i: (avail_games[i].season, avail_games[i].week_monday_ord)
    ):
        idx = list(grp)
        cutoff = avail_games[idx[0]].day.toordinal()
        tr = known_av < cutoff
        n_tr = int(np.count_nonzero(tr))

        if n_tr > 0 and slope_hl_days is not None:
            wt = np.power(2.0, -(cutoff - known_av[tr]).astype(np.float64) / slope_hl_days)
            num_684 = prior_var_684 * SLOPE_PRIOR_684 + float(np.sum(wt * v684[tr] * y_av[tr]))
            den_684 = prior_var_684 + float(np.sum(wt * v684[tr] * v684[tr]))
        else:
            wt = None
            num_684 = prior_var_684 * SLOPE_PRIOR_684 + (
                float(np.dot(v684[tr], y_av[tr])) if n_tr > 0 else 0.0
            )
            den_684 = prior_var_684 + (float(np.dot(v684[tr], v684[tr])) if n_tr > 0 else 0.0)
        sl_684 = num_684 / den_684
        if not math.isfinite(sl_684) or sl_684 <= 1e-6:
            raise ValueError(f"nonpositive #684 calibration slope: {sl_684}")

        scaled_list: list[Vector] = []
        mses: list[float] = []
        for arm in arms:
            xa = arm_diffs[arm]
            if n_tr > 0 and wt is not None:
                num_a = prior_var_arm * SLOPE_PRIOR_ARM + float(np.sum(wt * xa[tr] * y_av[tr]))
                den_a = prior_var_arm + float(np.sum(wt * xa[tr] * xa[tr]))
            else:
                num_a = prior_var_arm * SLOPE_PRIOR_ARM + (
                    float(np.dot(xa[tr], y_av[tr])) if n_tr > 0 else 0.0
                )
                den_a = prior_var_arm + (float(np.dot(xa[tr], xa[tr])) if n_tr > 0 else 0.0)
            sl_a = num_a / den_a
            if not math.isfinite(sl_a) or sl_a <= 1e-6:
                raise ValueError(f"nonpositive calibration slope for {arm}: {sl_a}")
            ratio = sl_a / sl_684
            scaled_list.append(xa[idx] * ratio)
            if precision_gamma > 0.0 and n_tr >= PRECISION_MIN_GAMES:
                mu_y = float(np.mean(y_av[tr]))
                mu_x = float(np.mean(xa[tr]))
                pred_a = sl_a * (xa[tr] - mu_x) + mu_y
                mses.append(float(np.mean((pred_a - y_av[tr]) ** 2)))
            else:
                mses.append(0.0)

        if precision_gamma > 0.0 and n_tr >= PRECISION_MIN_GAMES:
            m_arr = np.asarray(mses, dtype=np.float64)
            weights = np.exp(-precision_gamma * (m_arr - float(np.min(m_arr))))
            weights /= float(np.sum(weights))
        else:
            weights = base_weights

        m_avg = np.zeros(len(idx), dtype=np.float64)
        for j, scaled in enumerate(scaled_list):
            m_avg += float(weights[j]) * scaled
        blended = w684 * v684[idx] + (1.0 - w684) * m_avg
        for pos, i in enumerate(idx):
            result[avail_games[i].game_id] = float(blended[pos])

    if result.keys() != {g.game_id for g in pool}:
        raise ValueError("consensus netdiff key mismatch with pool")
    return result


def fit_unified_consensus_head(
    pool: Sequence[Game],
    panel: Panel,
    cons_net: Mapping[int, float],
    lc_xortg_net: Mapping[int, float] | None = None,
    *,
    hca_trend_penalty: float | None = None,
) -> dict[int, Forecast]:
    """Fit era-decoupled warm context+pace+absence head + Stage-2 LC xORTG + OOF Platt."""
    n = len(pool)
    if n == 0:
        raise ValueError("empty game pool")
    if hca_trend_penalty is not None and (
        hca_trend_penalty <= 0.0 or not math.isfinite(hca_trend_penalty)
    ):
        raise ValueError("hca_trend_penalty must be positive and finite")
    y = np.array([g.margin for g in pool], dtype=np.float64)
    known = np.array([g.known_ord for g in pool], dtype=np.int64)
    days = np.array([g.day.toordinal() for g in pool], dtype=np.int64)
    years = np.array([g.season for g in pool], dtype=np.int64)

    n_cols = 15 if hca_trend_penalty is not None else 14
    x_rows = np.empty((n, n_cols), dtype=np.float64)
    for i, g in enumerate(pool):
        nd = float(cons_net[g.game_id])
        pace_dev = float(g.pace_rolling) - v2.PACE_CENTER
        is_avail = g.season >= DEV[0]
        lost_30 = largest_30 = 0.0
        if is_avail:
            h_w, a_w = panel[g.game_id]
            lost_30 = (a_w.lost - h_w.lost) / 30.0
            largest_30 = (a_w.largest - h_w.largest) / 30.0
        home_ind = 0.0 if g.neutral else 1.0
        base_row = (
            1.0,
            nd,
            home_ind,
            float(g.rest_diff_cap3),
            float(g.b2b_home),
            float(g.b2b_away),
            float(g.travel_away_log1p_km),
            float(g.tz_shift_away),
            float(g.altitude_flag),
            pace_dev,
            nd * pace_dev / 100.0,
            nd if is_avail else 0.0,
            lost_30,
            largest_30,
        )
        if hca_trend_penalty is not None:
            x_rows[i] = (*base_row, home_ind * ((float(g.season) - 2012.0) / 10.0))
        else:
            x_rows[i] = base_row
    if not np.isfinite(x_rows).all():
        raise ValueError("nonfinite design matrix in unified consensus head")

    pen_vals = [
        1e-6,
        10.0,
        10.0,
        100.0,
        100.0,
        100.0,
        100.0,
        100.0,
        100.0,
        100.0,
        10.0,
        PENALTY_ND_AVAIL_ERA,
        PENALTY_ABSENCE,
        PENALTY_ABSENCE,
    ]
    if hca_trend_penalty is not None:
        pen_vals.append(float(hca_trend_penalty))
    pen1 = np.diag(np.array(pen_vals, dtype=np.float64))

    pred1 = np.empty(n, dtype=np.float64)
    for (season, _), grp in groupby(
        range(n), key=lambda i: (pool[i].season, pool[i].week_monday_ord)
    ):
        idx = list(grp)
        cutoff = int(days[idx[0]])
        tr = (years <= season) & (known < cutoff)
        if int(np.count_nonzero(tr)) < v2.MIN_TRAIN_GAMES:
            pred1[idx] = x_rows[idx, 1] * 0.99 + 2.0 * x_rows[idx, 2]
            continue
        xt = x_rows[tr]
        beta = np.linalg.solve(xt.T @ xt + pen1, xt.T @ y[tr])
        pred1[idx] = x_rows[idx] @ beta

    pred = pred1.copy()
    if lc_xortg_net is not None:
        pool_ids = {g.game_id for g in pool}
        if lc_xortg_net.keys() != pool_ids:
            raise ValueError("lc_xortg_net keys must match pool exactly")
        lc_col = np.array([float(lc_xortg_net[g.game_id]) for g in pool], dtype=np.float64)
        if not np.isfinite(lc_col).all():
            raise ValueError("nonfinite LC xORTG column")
        for (season, _), grp in groupby(
            range(n), key=lambda i: (pool[i].season, pool[i].week_monday_ord)
        ):
            if season < 2013:
                continue
            idx = list(grp)
            cutoff = int(days[idx[0]])
            tr = (years >= 2013) & (years <= season) & (known < cutoff)
            if int(np.count_nonzero(tr)) < 50:
                continue
            x2 = lc_col[tr]
            denom = float(np.dot(x2, x2)) + PENALTY_LC_XORTG
            b2 = float(np.dot(x2, y[tr] - pred1[tr])) / denom
            pred[idx] = pred1[idx] + b2 * lc_col[idx]

    prob = np.empty(n, dtype=np.float64)
    for (season, _), grp in groupby(
        range(n), key=lambda i: (pool[i].season, pool[i].week_monday_ord)
    ):
        idx = list(grp)
        cutoff = int(days[idx[0]])
        cal = (years < season) & (known < cutoff)
        if int(np.count_nonzero(cal)) < v2.MIN_CALIBRATION_GAMES:
            prob[idx] = v2.win_prob_phi(pred[idx], v2.FALLBACK_SIGMA)
            continue
        alpha, slope = v2.fit_platt(pred[cal], y[cal] > 0, 14.0)
        if slope <= 0.0:
            raise ValueError("nonpositive Platt calibration slope")
        prob[idx] = v2.platt_prob(pred[idx], 14.0, alpha, slope)

    forecasts = {g.game_id: Forecast(float(pred[i]), float(prob[i])) for i, g in enumerate(pool)}
    require_keys(pool, forecasts)
    return forecasts
