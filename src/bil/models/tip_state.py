"""Opponent-coupled state filters for historical margin forecasts (#1029)."""

from __future__ import annotations

import numpy as np
import pandas as pd  # type: ignore[import-untyped]


def filter_slate(games: pd.DataFrame, noise: float = 0.16, carry: float = 0.65) -> pd.DataFrame:
    """Parallel team-difference states sharing a 30-club posterior covariance.

    All games on one date predict from the same prior. No observed possessions,
    workload or final score on that date enters any prediction until the next day.
    """
    if not games.day.is_monotonic_increasing or not games.year.is_monotonic_increasing:
        raise ValueError("unordered slate")
    if games.game_id.duplicated().any() or games.day.isna().any():
        raise ValueError("invalid game key")
    # Known franchise IDs; no roster or season information from future games.
    home = games.home.to_numpy() - 1610612737
    away = games.away.to_numpy() - 1610612737
    if not ((home >= 0) & (away >= 0) & (home < 30) & (away < 30) & (home != away)).all():
        raise ValueError("invalid team")
    eye = np.eye(30)
    design = eye[home] - eye[away]
    adjusted = games.margin - games.schedule
    live = games.live.fillna(games.margin) - games.schedule
    stable = games.stable.fillna(games.margin - games.three - games.ft) - games.schedule
    competitive = 0.65 * live + 0.35 * stable
    observed = np.column_stack((adjusted, competitive))
    if not np.isfinite(observed).all():
        raise ValueError("non-finite team observation")
    strength = np.zeros((30, observed.shape[1]))
    cov = eye * 20
    estimates = np.empty_like(observed)
    years = games.year.to_numpy()
    for rows in games.groupby("day", sort=False).indices.values():
        i = rows[0]
        if i and years[i] != years[i - 1]:
            strength *= carry
            cov = carry**2 * cov + eye * 12
        x = design[rows]
        estimates[rows] = x @ strength
        cov += np.diag(noise * np.abs(x).sum(axis=0))
        innovation = observed[rows] - estimates[rows]
        # Simultaneous Kalman update. Cap the influence of extreme blowouts.
        cross = x @ cov
        gain = np.linalg.solve(cross @ x.T + 158 * np.eye(len(rows)), cross).T
        strength += gain @ np.clip(innovation, -30, 30)
        cov -= gain @ cross
    return pd.DataFrame(estimates, index=games.index, columns=["raw", "competitive"]).add(
        games.schedule, axis=0
    )


def forecast(frame: pd.DataFrame) -> pd.DataFrame:
    """Season-forward residual ridge. 2013 warms the filters; 2014 seeds the fit."""
    fast = filter_slate(frame, 0.64)
    slow = filter_slate(frame, 0.025)
    base = frame.candidate.where(frame.year >= 2015, filter_slate(frame).raw)
    features = frame[["race", "spacing", "overtime", "exertion"]].copy()
    features["bias"] = 1.0
    features["busy"] = frame.dense + frame.heavy
    features["form"] = fast.competitive - slow.competitive
    trainable = frame.year.ge(2014)
    if not np.isfinite(features[trainable]).all().all() or not np.isfinite(base).all():
        raise ValueError("missing prior information")
    output = frame[["year", "day", "game_id", "margin"]].copy()
    output["anchor"] = base
    for label, cols in [
        ("physical", ["spacing", "overtime", "exertion"]),
        ("candidate", list(features)),
    ]:
        output[label] = np.nan
        for year in sorted(frame.year[frame.year >= 2015].unique()):
            train = trainable & (frame.year < year)
            target = frame.year == year
            prior = features.loc[train, cols].to_numpy()
            if not len(prior):
                raise ValueError("missing training history")
            scale = np.sqrt(np.mean(prior**2, axis=0)).clip(0.01)
            x = prior / scale
            residual = (frame.margin[train] - base[train]).to_numpy()
            beta = np.linalg.solve(x.T @ x + 3500 * np.eye(len(cols)), x.T @ residual)
            output.loc[target, label] = (
                base[target] + (features.loc[target, cols].to_numpy() / scale) @ beta
            )
    return output[frame.year >= 2015].copy()
