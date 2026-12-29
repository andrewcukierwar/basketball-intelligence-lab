"""#1029: learn persistent scoring directions and filter their noisy observations."""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path
from typing import NamedTuple

import numpy as np
import pandas as pd  # type: ignore[import-untyped]
from tip_accounting import ACCOUNTS, history
from tip_network import PARENT


class Dynamics(NamedTuple):
    basis: np.ndarray
    signal: np.ndarray
    retention: np.ndarray
    summer: np.ndarray


def dynamics(team: np.ndarray, year: np.ndarray, obs: np.ndarray) -> Dynamics:
    """Whiten game differences, then find repeatable combinations for the same club."""
    root = np.linalg.cholesky(obs.T @ obs / len(obs))
    white = np.linalg.solve(root, obs.T).T
    # Pair past performances in each club's own orientation, excluding rematches.
    order = np.argsort(team.ravel(), kind="stable")
    club = team.ravel()[order]
    opponent = team[:, ::-1].ravel()[order]
    season = year.repeat(2)[order]
    v = np.stack([white, -white], axis=1).reshape(-1, len(root))[order]

    def moment(lo: int, hi: int, off: int) -> np.ndarray:
        m = np.zeros_like(root)
        count = 0
        for k in range(lo, hi + 1):
            pair = (
                (club[k:] == club[:-k])
                & (opponent[k:] != opponent[:-k])
                & (season[k:] - season[:-k] == off)
            )
            m += v[k:][pair].T @ v[:-k][pair]
            count += int(pair.sum())
        if not count:
            raise ValueError("no eligible history pairs")
        return np.asarray((m + m.T) / (2 * count))

    values, axes = np.linalg.eigh(moment(1, 12, 0))
    signal = values.clip(0.002, 0.35)
    # Thirty games separate the two within-season lag windows. Regularize weak modes.
    long = np.diag(axes.T @ moment(31, 42, 0) @ axes)
    cross = np.diag(axes.T @ moment(1, 24, 1) @ axes)
    retention = ((long + 0.02 * 0.8) / (signal + 0.02)).clip(0.3, 0.98) ** (1 / 30)
    summer = ((cross + 0.02 * 0.55) / (signal + 0.02)).clip(0.1, 0.9)
    return Dynamics(root @ axes, signal, retention, summer)


def track(
    team: np.ndarray, year: np.ndarray, day: np.ndarray, obs: np.ndarray, params: Dynamics
) -> np.ndarray:
    """Matched fixed control and diagonal posterior in learned coordinates."""
    basis, signal, rho, summer = params
    v = np.linalg.solve(basis, obs.T).T
    state = np.zeros((int(team.max()) + 1, len(signal)))
    fixed = np.zeros_like(state)
    uncertainty = state + signal
    pred = np.empty((len(obs), 2))
    cuts = np.r_[0, 1 + np.flatnonzero(day[1:] != day[:-1]), len(day)]
    for start, stop in zip(cuts[:-1], cuts[1:]):
        if start and year[start] != year[start - 1]:
            state *= summer
            uncertainty = signal + (uncertainty - signal) * summer**2
            fixed *= 0.6
        rows = slice(start, stop)
        t = team[rows]
        if np.unique(t).size != t.size:
            raise ValueError("repeated team on one date")
        i, j = t.T
        state[t] *= rho
        uncertainty[t] = signal + (uncertainty[t] - signal) * rho**2
        delta = state[i] - state[j]
        base = fixed[i] - fixed[j]
        pred[rows, 0] = base.sum(axis=1)
        pred[rows, 1] = (delta @ basis.T).sum(axis=1)
        # Variance of each transformed observation is one, including two team signals.
        # Discard induced covariance across teams after each update.
        error = v[rows] - delta
        gain = uncertainty[t] / (1 - 2 * signal + uncertainty[t].sum(axis=1))[:, None, :]
        state[t] += gain * np.stack([error, -error], axis=1)
        uncertainty[t] *= 1 - gain
        err = obs[rows] - base
        fixed[i] += 0.045 * err
        fixed[j] -= 0.045 * err
    return pred


def standalone(f: pd.DataFrame, through: int) -> pd.DataFrame:
    """Fit context and dynamics through a fixed training cutoff; emit later games only."""
    if (
        len(f) % 2
        or f.gid.nunique() * 2 != len(f)
        or not f.year.is_monotonic_increasing
        or not f.day.is_monotonic_increasing
        or f.postseason.any()
        or f[["home", "day", "team", "neutral", "points", *ACCOUNTS]].isna().any().any()
        or not np.array_equal(f.home, np.arange(len(f)) % 2 == 0)
        or any(
            not np.array_equal(f[k].values[::2], f[k].values[1::2])
            for k in ("day", "year", "gid", "neutral")
        )
    ):
        raise ValueError("invalid regular season calendar")
    g = f.iloc[::2]
    day = g.day.to_numpy("datetime64[D]").astype(int)
    year = g.year.to_numpy()
    team = pd.factorize(f.team, sort=True)[0].reshape(-1, 2)
    # Rest is known from earlier dates, capped at four days.
    gap = f.groupby("team").day.diff().dt.days.fillna(4).clip(upper=4).to_numpy().reshape(-1, 2)
    x = np.column_stack(
        [
            1 - g.neutral.to_numpy(float),
            (gap[:, 1] == 1) * 1.0 - (gap[:, 0] == 1),
            gap[:, 0] - gap[:, 1],
        ]
    )
    raw = f[ACCOUNTS].to_numpy(float)
    z = raw[::2] - raw[1::2]
    train = year <= through
    if not train.any() or train.all() or day[train].max() >= day[~train].min():
        raise ValueError("invalid training dates")
    beta = np.linalg.lstsq(x[train], z[train], rcond=None)[0]
    context = x @ beta
    obs = z - context
    params = dynamics(team[train], year[train], obs[train])
    pred = track(team, year, day, obs, params) + context.sum(axis=1)[:, None]
    out = g[["year", "day"]].copy()
    out.insert(0, "game_id", g.gid.astype(str).str.zfill(10))
    pts = f.points.to_numpy(float)
    out["margin"] = pts[::2] - pts[1::2]
    out["fixed"], out["learned"] = pred.T
    return out[~train].reset_index(drop=True)


def incremental(f: pd.DataFrame) -> np.ndarray:
    """Test only the change relative to the matched control on prior R8 errors."""
    if not f.day.is_monotonic_increasing or f.day.isna().any():
        raise ValueError("unordered days")
    delta = (f.learned - f.fixed).to_numpy(float)
    miss = (f.margin - f.anchor).to_numpy(float)
    numerator = 0.0
    precision = (13 / 0.35) ** 2
    out = f.anchor.to_numpy(float, copy=True)
    for rows in f.groupby("day", sort=False).indices.values():
        z = delta[rows]
        out[rows] += z * (numerator / precision)
        precision += z @ z
        numerator += z @ miss[rows]
    return np.asarray(out)


def replay(build: Path, parent: Path, end: int) -> pd.DataFrame:
    if hashlib.sha256(parent.read_bytes()).hexdigest() != PARENT:
        raise ValueError("expected schedule-corrected R8")
    base = pd.read_csv(parent, dtype={"game_id": str}, parse_dates=["day"])
    base = base[base.year <= end].reset_index(drop=True)
    f = standalone(history(build, end), 2014)
    for key in ("year", "day", "game_id", "margin"):
        if not np.array_equal(f[key], base[key]):
            raise ValueError(f"misaligned {key}")
    f["anchor"] = base.candidate
    f["candidate"] = incremental(f)
    return f


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("build", "parent", "output"):
        parser.add_argument(arg, type=Path)
    parser.add_argument("--end", type=int, choices=[2024, 2026], default=2026)
    args = parser.parse_args()
    replay(args.build, args.parent, args.end).to_csv(
        args.output, index=False, float_format="%.9f", mode="x"
    )
