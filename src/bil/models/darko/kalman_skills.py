"""Per-stat Bayesian Kalman filter box-score skill engine for DARKO (M9.2 / #297).

Models each player's underlying box-score skill vector as a latent time-varying Gaussian state
updated game-by-game with:
* Exposure-scaled observation variance ``R_t = r_s / (w_t / w_ref)``
* Within-season daily process variance ``q_day * min(dt_days, 60)``
* Offseason / long-absence variance inflation ``q_off`` and mean reversion ``rho``
* Optional chronological non-linear aging drift (M9.3 / ``bil.models.darko.aging``)
* Explicit posterior variance ``P_t`` tracking per-player, per-stat uncertainty

Strict temporal safety: every prediction for a game on date ``d`` uses ONLY appearances dated
strictly before ``d`` (same-day games never see each other), and all hyperparameters are fit
strictly on pre-cutoff training seasons with zero DARKO-label usage.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date

import numpy as np
from scipy.optimize import minimize  # type: ignore[import-untyped]

from bil.features.box import FEATURES, MS_PER_36, Appearance, Feature
from bil.models.darko.aging import AgeCurve, player_age_years

OFFSEASON_GAP_DAYS = 60
MIN_VAR = 1e-8


@dataclass(frozen=True)
class StatKalmanParams:
    """Fitted 1D Kalman filter parameters for one box-score feature."""

    feature_code: str
    prior_mean: float
    prior_var: float
    obs_var: float  # observation variance at reference exposure w_ref
    q_day: float  # process variance per calendar day within season
    q_off: float  # additional process variance across offseason / >60d gap
    rho_off: float  # offseason mean-reversion fraction in [0, 0.5]
    w_ref: float  # reference exposure denominator (36 min in ms or 5 attempts)


@dataclass
class _PlayerStatState:
    mean: float
    var: float
    last_date: date | None = None
    last_age: float | None = None
    games: int = 0
    total_exposure: float = 0.0


@dataclass(frozen=True)
class SkillSnapshot:
    """As-of DARKO Kalman box-skill projections and uncertainties for all known players."""

    cutoff: date
    feature_codes: tuple[str, ...]
    means: Mapping[str, tuple[float, ...]]
    variances: Mapping[str, tuple[float, ...]]
    games_played: Mapping[str, int]
    career_minutes: Mapping[str, float]


def _ref_exposure(feat: Feature) -> float:
    return float(MS_PER_36) if feat.scale > 1 else 5.0


def _collect_stat_series(
    appearances: Sequence[Appearance],
    feat: Feature,
    birthdates: Mapping[str, date],
) -> tuple[list[tuple[date, str, float, float, float | None]], float, float]:
    """Extract chronological ``(date, player_id, y, w, age)`` tuples for ``feat``."""
    rows: list[tuple[date, str, float, float, float | None]] = []
    sum_num = 0.0
    sum_den = 0.0
    player_num: dict[str, float] = defaultdict(float)
    player_den: dict[str, float] = defaultdict(float)

    for app in appearances:
        num = feat.numerator(app)
        den = feat.denominator(app)
        if num is None or den is None or den <= 0:
            continue
        y = feat.scale * float(num) / float(den)
        w = float(den)
        age = player_age_years(birthdates.get(app.player_id), app.game_date)
        rows.append((app.game_date, app.player_id, y, w, age))
        sum_num += float(num)
        sum_den += w
        player_num[app.player_id] += float(num)
        player_den[app.player_id] += w

    rows.sort(key=lambda r: (r[0], r[1]))
    prior_mean = feat.scale * sum_num / sum_den if sum_den > 0 else 0.0

    # Exposure-weighted between-player variance as initial prior_var P_0.
    w_ref = _ref_exposure(feat)
    min_player_den = 10.0 * w_ref
    p_rates = [
        feat.scale * player_num[p] / player_den[p]
        for p in player_den
        if player_den[p] >= min_player_den
    ]
    if len(p_rates) >= 10:
        prior_var = max(MIN_VAR, float(np.var(p_rates, ddof=1)))
    else:
        prior_var = max(MIN_VAR, float(np.var([r[2] for r in rows])) * 0.25 if rows else 1.0)
    return rows, prior_mean, prior_var


def _eval_kalman_nll(
    series: Sequence[tuple[date, str, float, float, float | None]],
    params: StatKalmanParams,
    *,
    aging: AgeCurve | None = None,
    score_after: date | None = None,
) -> dict[str, float]:
    """Run exact chronological Kalman pass and return Gaussian NLL, weighted RMSE, and z-var."""
    states: dict[str, _PlayerStatState] = {}
    w_ref = params.w_ref

    total_nll = 0.0
    total_w = 0.0
    total_w_sq_err = 0.0
    total_z_sq = 0.0
    n_scored = 0

    # Group by date so same-day games never see each other.
    idx = 0
    n = len(series)
    while idx < n:
        day = series[idx][0]
        end = idx
        while end < n and series[end][0] == day:
            end += 1

        batch_updates: list[tuple[str, float, float, float | None]] = []
        for k in range(idx, end):
            _, pid, y, w, age = series[k]
            st = states.get(pid)
            if st is None:
                pred_mean = params.prior_mean
                pred_var = params.prior_var
            else:
                dt = max(0, (day - st.last_date).days) if st.last_date is not None else 0
                is_off = dt > OFFSEASON_GAP_DAYS
                drift = aging.drift(st.last_age, age) if aging is not None else 0.0
                if is_off:
                    pred_mean = (
                        (1.0 - params.rho_off) * st.mean
                        + params.rho_off * params.prior_mean
                        + drift
                    )
                    pred_var = st.var + params.q_day * min(dt, OFFSEASON_GAP_DAYS) + params.q_off
                else:
                    pred_mean = st.mean + drift
                    pred_var = st.var + params.q_day * dt

            obs_var = max(MIN_VAR, params.obs_var / (w / w_ref))
            total_var = pred_var + obs_var
            err = y - pred_mean

            if score_after is None or day >= score_after:
                total_nll += 0.5 * (math.log(total_var) + (err * err) / total_var)
                total_w += w
                total_w_sq_err += w * err * err
                total_z_sq += (err * err) / total_var
                n_scored += 1

            gain = pred_var / total_var
            post_mean = pred_mean + gain * err
            post_var = max(MIN_VAR, (1.0 - gain) * pred_var)
            batch_updates.append((pid, post_mean, post_var, age))

        for pid, post_mean, post_var, age in batch_updates:
            st = states.get(pid)
            if st is None:
                states[pid] = _PlayerStatState(post_mean, post_var, day, age, 1, 0.0)
            else:
                st.mean = post_mean
                st.var = post_var
                st.last_date = day
                st.last_age = age
                st.games += 1

        idx = end

    if n_scored == 0 or total_w <= 0.0:
        return {"nll": 0.0, "w_rmse": 0.0, "z_var": 0.0, "n": 0.0}
    return {
        "nll": total_nll / n_scored,
        "w_rmse": math.sqrt(total_w_sq_err / total_w),
        "z_var": total_z_sq / n_scored,
        "n": float(n_scored),
    }


def fit_kalman_params(
    train_appearances: Sequence[Appearance],
    birthdates: Mapping[str, date],
    *,
    score_after: date | None = None,
    aging_curves: Mapping[str, AgeCurve] | None = None,
    features: Sequence[Feature] = FEATURES,
    maxiter: int = 80,
) -> dict[str, StatKalmanParams]:
    """Fit per-stat Kalman hyperparameters chronologically via predictive Gaussian NLL."""
    fitted: dict[str, StatKalmanParams] = {}
    for feat in features:
        series, prior_mean, prior_var = _collect_stat_series(train_appearances, feat, birthdates)
        w_ref = _ref_exposure(feat)
        curve = aging_curves.get(feat.code) if aging_curves else None
        if len(series) < 50:
            fitted[feat.code] = StatKalmanParams(
                feature_code=feat.code,
                prior_mean=prior_mean,
                prior_var=prior_var,
                obs_var=prior_var * 4.0,
                q_day=prior_var * 1e-4,
                q_off=prior_var * 0.1,
                rho_off=0.05,
                w_ref=w_ref,
            )
            continue

        # Optimize log-scale variances and logit-scale offseason mean reversion.
        x0 = np.array(
            [
                math.log(max(MIN_VAR, prior_var * 3.0)),  # log(obs_var)
                math.log(max(MIN_VAR, prior_var * 2e-4)),  # log(q_day)
                math.log(max(MIN_VAR, prior_var * 0.10)),  # log(q_off)
                -2.5,  # logit(rho_off / 0.5)
            ],
            dtype=np.float64,
        )

        def _unpack(x: np.ndarray) -> StatKalmanParams:
            obs_var = math.exp(float(np.clip(x[0], -18.0, 12.0)))
            q_day = math.exp(float(np.clip(x[1], -24.0, 4.0)))
            q_off = math.exp(float(np.clip(x[2], -20.0, 8.0)))
            rho_off = 0.5 / (1.0 + math.exp(-float(np.clip(x[3], -10.0, 10.0))))
            return StatKalmanParams(
                feature_code=feat.code,
                prior_mean=prior_mean,
                prior_var=prior_var,
                obs_var=obs_var,
                q_day=q_day,
                q_off=q_off,
                rho_off=rho_off,
                w_ref=w_ref,
            )

        def _objective(x: np.ndarray) -> float:
            res = _eval_kalman_nll(series, _unpack(x), aging=curve, score_after=score_after)
            return res["nll"]

        opt = minimize(_objective, x0, method="Nelder-Mead", options={"maxiter": maxiter})
        fitted[feat.code] = _unpack(opt.x)
    return fitted


def benchmark_kalman_skills(
    appearances: Sequence[Appearance],
    params: Mapping[str, StatKalmanParams],
    birthdates: Mapping[str, date],
    *,
    eval_start: date,
    eval_end: date,
    aging_curves: Mapping[str, AgeCurve] | None = None,
    features: Sequence[Feature] = FEATURES,
) -> dict[str, dict[str, float]]:
    """Compare Kalman (with optional aging) vs. season-to-date and last-10 baselines on ``[eval_start, eval_end)``."""
    filtered = [a for a in appearances if a.game_date < eval_end]
    results: dict[str, dict[str, float]] = {}

    for feat in features:
        p = params[feat.code]
        series, _, _ = _collect_stat_series(filtered, feat, birthdates)
        curve = aging_curves.get(feat.code) if aging_curves else None
        k_metrics = _eval_kalman_nll(series, p, aging=curve, score_after=eval_start)

        # Compute matched last-10 and career-to-date baselines on exact same scored rows.
        hist: dict[str, list[tuple[float, float]]] = defaultdict(list)
        w_sum = 0.0
        sq_last10 = 0.0
        sq_career = 0.0
        idx = 0
        n = len(series)
        while idx < n:
            day = series[idx][0]
            end = idx
            while end < n and series[end][0] == day:
                end += 1
            for k in range(idx, end):
                _, pid, y, w, _ = series[k]
                if day >= eval_start:
                    h = hist.get(pid)
                    if h:
                        recent = h[-10:]
                        r_den = sum(ew for _, ew in recent)
                        pred10 = (
                            sum(ey * ew for ey, ew in recent) / r_den if r_den > 0 else p.prior_mean
                        )
                        c_den = sum(ew for _, ew in h)
                        predc = sum(ey * ew for ey, ew in h) / c_den if c_den > 0 else p.prior_mean
                    else:
                        pred10 = p.prior_mean
                        predc = p.prior_mean
                    w_sum += w
                    sq_last10 += w * (y - pred10) ** 2
                    sq_career += w * (y - predc) ** 2
            for k in range(idx, end):
                _, pid, y, w, _ = series[k]
                hist[pid].append((y, w))
            idx = end

        results[feat.code] = {
            "kalman_nll": k_metrics["nll"],
            "kalman_w_rmse": k_metrics["w_rmse"],
            "kalman_z_var": k_metrics["z_var"],
            "last10_w_rmse": math.sqrt(sq_last10 / w_sum) if w_sum > 0 else 0.0,
            "career_w_rmse": math.sqrt(sq_career / w_sum) if w_sum > 0 else 0.0,
            "scored_rows": k_metrics["n"],
        }
    return results


def project_skills_as_of(
    appearances: Sequence[Appearance],
    params: Mapping[str, StatKalmanParams],
    birthdates: Mapping[str, date],
    *,
    cutoff: date,
    aging_curves: Mapping[str, AgeCurve] | None = None,
    features: Sequence[Feature] = FEATURES,
) -> SkillSnapshot:
    """Compute DARKO Kalman box-skill projections & posterior variances strictly before ``cutoff``."""
    codes = tuple(f.code for f in features)
    # Track per-player career minutes & game counts strictly before cutoff.
    games_played: dict[str, int] = defaultdict(int)
    career_min: dict[str, float] = defaultdict(float)
    eligible = [a for a in appearances if a.game_date < cutoff]
    eligible.sort(key=lambda a: (a.game_date, a.player_id, a.game_id))
    for app in eligible:
        games_played[app.player_id] += 1
        career_min[app.player_id] += app.minutes_ms / 60_000.0

    per_stat_means: dict[str, dict[str, float]] = {}
    per_stat_vars: dict[str, dict[str, float]] = {}

    for feat in features:
        p = params[feat.code]
        curve = aging_curves.get(feat.code) if aging_curves else None
        states: dict[str, _PlayerStatState] = {}
        series, _, _ = _collect_stat_series(eligible, feat, birthdates)
        idx = 0
        n = len(series)
        while idx < n:
            day = series[idx][0]
            end = idx
            while end < n and series[end][0] == day:
                end += 1
            updates: list[tuple[str, float, float, float | None]] = []
            for k in range(idx, end):
                _, pid, y, w, age = series[k]
                st = states.get(pid)
                if st is None:
                    pm, pv = p.prior_mean, p.prior_var
                else:
                    dt = max(0, (day - st.last_date).days) if st.last_date is not None else 0
                    is_off = dt > OFFSEASON_GAP_DAYS
                    drift = curve.drift(st.last_age, age) if curve is not None else 0.0
                    if is_off:
                        pm = (1.0 - p.rho_off) * st.mean + p.rho_off * p.prior_mean + drift
                        pv = st.var + p.q_day * min(dt, OFFSEASON_GAP_DAYS) + p.q_off
                    else:
                        pm = st.mean + drift
                        pv = st.var + p.q_day * dt
                obs_var = max(MIN_VAR, p.obs_var / (w / p.w_ref))
                gain = pv / (pv + obs_var)
                updates.append((pid, pm + gain * (y - pm), max(MIN_VAR, (1.0 - gain) * pv), age))
            for pid, post_m, post_v, age in updates:
                states[pid] = _PlayerStatState(post_m, post_v, day, age)
            idx = end

        # Advance every player's state from their last played game to `cutoff`.
        stat_m: dict[str, float] = {}
        stat_v: dict[str, float] = {}
        for pid in games_played:
            st = states.get(pid)
            if st is None:
                stat_m[pid] = p.prior_mean
                stat_v[pid] = p.prior_var
            else:
                dt = max(0, (cutoff - st.last_date).days) if st.last_date is not None else 0
                is_off = dt > OFFSEASON_GAP_DAYS
                curr_age = player_age_years(birthdates.get(pid), cutoff)
                drift = curve.drift(st.last_age, curr_age) if curve is not None else 0.0
                if is_off:
                    stat_m[pid] = (1.0 - p.rho_off) * st.mean + p.rho_off * p.prior_mean + drift
                    stat_v[pid] = st.var + p.q_day * min(dt, OFFSEASON_GAP_DAYS) + p.q_off
                else:
                    stat_m[pid] = st.mean + drift
                    stat_v[pid] = st.var + p.q_day * dt
        per_stat_means[feat.code] = stat_m
        per_stat_vars[feat.code] = stat_v

    means = {pid: tuple(per_stat_means[c][pid] for c in codes) for pid in games_played}
    variances = {pid: tuple(per_stat_vars[c][pid] for c in codes) for pid in games_played}
    return SkillSnapshot(
        cutoff=cutoff,
        feature_codes=codes,
        means=means,
        variances=variances,
        games_played=dict(games_played),
        career_minutes=dict(career_min),
    )
