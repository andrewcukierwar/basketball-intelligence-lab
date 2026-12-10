"""Stint-level Kalman filters for Current PULSE (specification §3.6 and §3.7).

State: a deviation delta per tracked player and side (offense, defense) from the current
prior. A directed observation has offense players O, defense players D, n possessions and a
prior-, level- and home-adjusted response z (per 100). Its design row H has +1 on delta_O,i for
i in O and -1 on delta_D,j for j in D, and its noise variance is R = sigma2 * 100^2 / n.

Three filters share one drift and entry model:

- ``diag_filter``: diagonal P, sequential scalar updates in panel order. The ``kalman-diag``
  arm (since #475 it no longer fits theta). Drift is applied lazily: a player's P_ii receives
  q * (calendar days) + Q_off * (season boundaries) since his last processed date, which equals
  adding the drift to every tracked player at every processed date.
- ``dense_filter``: the full covariance over every player ever seen, sequential scalar
  updates. Reference only (criterion 1 of the synthetic gate); it is O(n^2) per observation.
- ``block_filter``: the active-cohort block filter that produces ``current_pulse`` and fits theta
  (#475). Dense P over the cohort; all observations of one date are absorbed jointly, which gives
  exactly the posterior and log-likelihood of absorbing them one at a time (independent
  observation noise), up to roundoff.

No variance cap (#475): every variance growth (drift, offseason jump, re-entry) is uncapped
and identical in all three filters, so eviction loses only cross-covariance.

Log-likelihood mask: ``Panel.include`` (``include_in_loglik``) selects the observations whose
prediction-error terms are summed; masked-out rows (playoffs) still update the state.

Dates: ``date`` is a calendar ordinal, ``season`` the season start year. A date's drift is added
before any update on that date. The as-of state for date d is the state after the drift and
entries of d and before any update on d (drift changes P only, so delta is the post-(d-1) mean).
"""

from __future__ import annotations

import dataclasses
import math
import time
from collections.abc import Callable
from concurrent.futures import Executor
from dataclasses import dataclass, field
from typing import Any

import numpy as np
from numpy.typing import NDArray
from scipy import linalg  # type: ignore[import-untyped]

FloatArray = NDArray[np.float64]
IntArray = NDArray[np.int64]
LOG_2PI = math.log(2.0 * math.pi)


@dataclass(frozen=True, slots=True)
class Theta:
    """sigma2: per-possession points variance (points^2). q: drift per day. Q_off: offseason
    jump per season boundary. s0: initial variance. Ratings are per 100 possessions."""

    sigma2: float
    q_o: float
    q_d: float
    qoff_o: float
    qoff_d: float
    s0_o: float
    s0_d: float

    NAMES = ("sigma2", "q_o", "q_d", "qoff_o", "qoff_d", "s0_o", "s0_d")

    def log(self) -> FloatArray:
        return np.log(np.array([getattr(self, n) for n in self.NAMES], dtype=np.float64))

    @classmethod
    def from_log(cls, x: FloatArray) -> Theta:
        return cls(*(float(v) for v in np.exp(np.asarray(x, dtype=np.float64))))


@dataclass(frozen=True, slots=True)
class Panel:
    """Directed observations in processing order (dates nondecreasing)."""

    date: IntArray  # calendar ordinal
    season: IntArray  # season start year
    batch: IntArray  # game key; observations of one batch are contiguous
    offense: IntArray  # (m, 5) player index in [0, players)
    defense: IntArray  # (m, 5)
    z: FloatArray  # adjusted response per 100
    n: FloatArray  # possessions
    players: int
    include: NDArray[np.bool_] | None = None  # include_in_loglik; None means every row

    def __len__(self) -> int:
        return int(self.z.size)

    def head(self, rows: int) -> Panel:
        inc = None if self.include is None else self.include[:rows]
        return Panel(self.date[:rows], self.season[:rows], self.batch[:rows],
                     self.offense[:rows], self.defense[:rows], self.z[:rows], self.n[:rows],
                     self.players, inc)  # fmt: skip


def date_starts(panel: Panel) -> IntArray:
    """Row index of the first observation of each processed date, plus len(panel)."""
    if len(panel) == 0:
        return np.zeros(1, dtype=np.int64)
    change = np.flatnonzero(np.diff(panel.date)) + 1
    out: IntArray = np.concatenate([[0], change, [len(panel)]]).astype(np.int64)
    return out


@dataclass(slots=True)
class FilterResult:
    loglik: float  # prediction-error log-likelihood over the counted observations
    observations: int  # observations counted in loglik
    delta: FloatArray  # final (2, players): row 0 offense, row 1 defense
    # Final (2, players) marginal variances (NaN for never-seen players). diag_filter reports
    # each player's variance at his own last processed date; dense_filter and block_filter
    # report it at the panel's last processed date (block: evicted players at eviction).
    var: FloatArray
    max_cohort: int = 0
    evictions: int = 0
    reentries: int = 0  # evicted players who re-entered (block filter)
    logdet: float = 0.0  # sum of log S over counted observations
    quad: float = 0.0  # sum of v^2 / S over counted observations
    extra: dict[str, float] = field(default_factory=dict)


Snapshot = Callable[[int, int, FloatArray, FloatArray, NDArray[np.bool_]], None]
"""Called once per processed date with (date, season, delta (2, players), var (2, players),
seen (players,)) holding the as-of state before any update on that date. ``seen`` includes
players debuting on that date (delta 0, var s0), so it is not a "rated before d" mask."""


def _counted(panel: Panel, lo: int | None, hi: int | None) -> NDArray[np.bool_]:
    """Rows whose terms enter the log-likelihood: ``include`` and the optional date window."""
    keep = _window(panel.date, lo, hi)
    if panel.include is not None:
        keep &= panel.include
    return keep


def _window(date: IntArray, lo: int | None, hi: int | None) -> NDArray[np.bool_]:
    keep = np.ones(date.size, dtype=bool)
    if lo is not None:
        keep &= date >= lo
    if hi is not None:
        keep &= date <= hi
    return keep


# --- Diagonal filter -------------------------------------------------------------------------


def diag_filter(
    panel: Panel,
    theta: Theta,
    *,
    loglik_from: int | None = None,
    loglik_to: int | None = None,
    snapshot: Snapshot | None = None,
    drift: bool = True,
    snapshot_after: bool = False,
) -> FilterResult:
    """Diagonal-covariance filter with sequential scalar updates (spec §3.7).

    ``snapshot_after`` moves the snapshot to after the date's updates (the state through that
    date, every variance expressed at that date)."""
    players = panel.players
    sigma2 = theta.sigma2 * 1.0e4
    q = (theta.q_o, theta.q_d) if drift else (0.0, 0.0)
    qoff = (theta.qoff_o, theta.qoff_d)
    s0 = (theta.s0_o, theta.s0_d)
    d_o = [0.0] * players
    d_d = [0.0] * players
    p_o = [0.0] * players
    p_d = [0.0] * players
    last_day = [0] * players
    last_season = [0] * players
    seen = [False] * players
    count = _counted(panel, loglik_from, loglik_to).tolist()
    off = panel.offense.tolist()
    de = panel.defense.tolist()
    z = panel.z.tolist()
    n = panel.n.tolist()
    dates = panel.date.tolist()
    seasons = panel.season.tolist()
    starts = date_starts(panel).tolist()
    logdet = 0.0
    quad = 0.0
    used = 0
    for k in range(len(starts) - 1):
        lo, hi = starts[k], starts[k + 1]
        day, season = dates[lo], seasons[lo]
        # Entries and lazy drift for every player appearing on this date, before any update.
        for r in range(lo, hi):
            for i in off[r] + de[r]:
                if not seen[i]:
                    seen[i] = True
                    p_o[i], p_d[i] = s0
                elif last_day[i] != day:
                    days = day - last_day[i]
                    bounds = season - last_season[i]
                    p_o[i] += q[0] * days + qoff[0] * bounds
                    p_d[i] += q[1] * days + qoff[1] * bounds
                last_day[i] = day
                last_season[i] = season
        if snapshot is not None and not snapshot_after:
            _diag_snapshot(snapshot, day, season, d_o, d_d, p_o, p_d, seen,
                           last_day, last_season, q, qoff, s0)  # fmt: skip
        for r in range(lo, hi):
            o, d = off[r], de[r]
            s = sigma2 / n[r]
            pred = 0.0
            for i in o:
                s += p_o[i]
                pred += d_o[i]
            for j in d:
                s += p_d[j]
                pred -= d_d[j]
            v = z[r] - pred
            g = v / s
            for i in o:
                pi = p_o[i]
                d_o[i] += pi * g
                p_o[i] = pi - pi * pi / s
            for j in d:
                pj = p_d[j]
                d_d[j] -= pj * g
                p_d[j] = pj - pj * pj / s
            if count[r]:
                logdet += math.log(s)
                quad += v * g
                used += 1
        if snapshot is not None and snapshot_after:
            _diag_snapshot(snapshot, day, season, d_o, d_d, p_o, p_d, seen,
                           last_day, last_season, q, qoff, s0)  # fmt: skip
    var = np.array([p_o, p_d], dtype=np.float64)
    var[:, ~np.array(seen, dtype=bool)] = np.nan
    ll = -0.5 * (used * LOG_2PI + logdet + quad)
    return FilterResult(ll, used, np.array([d_o, d_d], dtype=np.float64), var,
                        logdet=logdet, quad=quad)  # fmt: skip


def _diag_snapshot(
    snapshot: Snapshot, day: int, season: int, d_o: list[float], d_d: list[float],
    p_o: list[float], p_d: list[float], seen: list[bool], last_day: list[int],
    last_season: list[int], q: tuple[float, float], qoff: tuple[float, float],
    s0: tuple[float, float],
) -> None:  # fmt: skip
    seen_a = np.array(seen, dtype=bool)
    days = day - np.array(last_day, dtype=np.float64)
    bounds = season - np.array(last_season, dtype=np.float64)
    var = np.array([p_o, p_d], dtype=np.float64)
    var[0] += q[0] * days + qoff[0] * bounds
    var[1] += q[1] * days + qoff[1] * bounds
    var[:, ~seen_a] = np.nan
    snapshot(day, season, np.array([d_o, d_d], dtype=np.float64), var, seen_a)


# --- Dense reference filter --------------------------------------------------------------------


def dense_filter(
    panel: Panel,
    theta: Theta,
    *,
    loglik_from: int | None = None,
    loglik_to: int | None = None,
    snapshot: Snapshot | None = None,
) -> FilterResult:
    """Full-covariance filter over every player, sequential scalar updates. Reference only."""
    players = panel.players
    size = 2 * players  # state index: offense i, defense players + i
    delta = np.zeros(size)
    p = np.zeros((size, size))
    seen = np.zeros(players, dtype=bool)
    q = np.r_[np.full(players, theta.q_o), np.full(players, theta.q_d)]
    qoff = np.r_[np.full(players, theta.qoff_o), np.full(players, theta.qoff_d)]
    count = _counted(panel, loglik_from, loglik_to)
    starts = date_starts(panel)
    logdet = 0.0
    quad = 0.0
    used = 0
    prev_day: int | None = None
    prev_season = 0
    for k in range(starts.size - 1):
        lo, hi = int(starts[k]), int(starts[k + 1])
        day, season = int(panel.date[lo]), int(panel.season[lo])
        if prev_day is not None:
            tracked = np.r_[seen, seen]
            add = q * (day - prev_day) + qoff * (season - prev_season)
            ix = np.flatnonzero(tracked)
            p[ix, ix] += add[ix]
        new = np.setdiff1d(np.unique(np.r_[panel.offense[lo:hi].ravel(),
                                           panel.defense[lo:hi].ravel()]),
                           np.flatnonzero(seen))  # fmt: skip
        seen[new] = True
        p[new, new] = theta.s0_o
        p[players + new, players + new] = theta.s0_d
        if snapshot is not None:
            var = np.diag(p).reshape(2, players).copy()
            var[:, ~seen] = np.nan
            snapshot(day, season, delta.reshape(2, players).copy(), var, seen.copy())
        for r in range(lo, hi):
            idx = np.r_[panel.offense[r], players + panel.defense[r]]
            h = np.r_[np.ones(5), -np.ones(5)]
            ph = p[:, idx] @ h
            s = float(h @ ph[idx]) + theta.sigma2 * 1.0e4 / float(panel.n[r])
            v = float(panel.z[r]) - float(h @ delta[idx])
            delta += ph * (v / s)
            p -= np.outer(ph, ph) / s
            if count[r]:
                logdet += math.log(s)
                quad += v * v / s
                used += 1
        p = 0.5 * (p + p.T)
        prev_day, prev_season = day, season
    var = np.diag(p).reshape(2, players).copy()
    var[:, ~seen] = np.nan
    ll = -0.5 * (used * LOG_2PI + logdet + quad)
    return FilterResult(ll, used, delta.reshape(2, players).copy(), var,
                        logdet=logdet, quad=quad)  # fmt: skip


# --- Active-cohort block filter ----------------------------------------------------------------

CAPACITY = 736  # cohort slots for real data: measured maximum 696 plus headroom (#475)


@dataclass(slots=True)
class _Cohort:
    """Dense covariance over cohort slots. Slot k holds offense state 2k and defense 2k + 1."""

    p: FloatArray
    delta: FloatArray
    slot: IntArray  # player -> slot, -1 when out of the cohort
    members: dict[int, int]  # player -> slot, insertion ordered
    free: list[int]

    @classmethod
    def empty(cls, capacity: int, players: int) -> _Cohort:
        return cls(np.zeros((2 * capacity, 2 * capacity)), np.zeros(2 * capacity),
                   np.full(players, -1, dtype=np.int64), {},
                   list(range(capacity - 1, -1, -1)))  # fmt: skip

    def grow(self) -> None:
        """Add 25% more slots (at least one). Exact: free slots carry zero covariance."""
        cap = self.delta.size // 2
        new = max(1, cap // 4)
        p = np.zeros((2 * (cap + new), 2 * (cap + new)))
        p[: 2 * cap, : 2 * cap] = self.p
        self.p = p
        self.delta = np.r_[self.delta, np.zeros(2 * new)]
        self.free = list(range(cap + new - 1, cap - 1, -1)) + self.free

    def add(self, player: int, delta: tuple[float, float], var: tuple[float, float]) -> None:
        if not self.free:
            self.grow()
        k = self.free.pop()
        self.slot[player] = k
        self.members[player] = k
        a, b = 2 * k, 2 * k + 1
        self.p[[a, b], :] = 0.0
        self.p[:, [a, b]] = 0.0
        self.p[a, a], self.p[b, b] = var
        self.delta[a], self.delta[b] = delta

    def remove(self, player: int) -> tuple[tuple[float, float], tuple[float, float]]:
        k = self.members.pop(player)
        self.slot[player] = -1
        a, b = 2 * k, 2 * k + 1
        out = (float(self.delta[a]), float(self.delta[b])), (float(self.p[a, a]),
                                                             float(self.p[b, b]))  # fmt: skip
        self.p[[a, b], :] = 0.0
        self.p[:, [a, b]] = 0.0
        self.delta[[a, b]] = 0.0
        self.free.append(k)
        return out


def block_filter(
    panel: Panel,
    theta: Theta,
    *,
    window: int | None = 250,
    evict_every: int = 28,
    capacity: int = 256,
    loglik_from: int | None = None,
    loglik_to: int | None = None,
    snapshot: Snapshot | None = None,
    drift: bool = True,
    snapshot_after: bool = False,
) -> FilterResult:
    """Active-cohort block filter (spec §3.7, amended at #475); ``window=None`` disables
    eviction (then it equals the dense filter). All observations of a date are absorbed jointly.
    ``snapshot_after`` moves the snapshot to after the date's joint update (the state through
    that date).
    """
    players = panel.players
    sigma2 = theta.sigma2 * 1.0e4
    q = np.array([theta.q_o, theta.q_d]) if drift else np.zeros(2)
    qoff = np.array([theta.qoff_o, theta.qoff_d])
    s0 = (theta.s0_o, theta.s0_d)
    cohort = _Cohort.empty(capacity, players)
    # Out-of-cohort store: delta, var and the processed date / season they are current at.
    st_delta = np.zeros((2, players))
    st_var = np.full((2, players), np.nan)
    st_day = np.zeros(players, dtype=np.int64)
    st_season = np.zeros(players, dtype=np.int64)
    seen = np.zeros(players, dtype=bool)
    last_active = np.full(players, -(10**9), dtype=np.int64)  # processed-date index
    count = _counted(panel, loglik_from, loglik_to)
    starts = date_starts(panel)
    logdet = 0.0
    quad = 0.0
    used = 0
    max_cohort = 0
    evictions = 0
    reentries = 0
    reentry_var: list[float] = []
    max_var = 0.0
    prev_day: int | None = None
    prev_season = 0
    for k in range(starts.size - 1):
        lo, hi = int(starts[k]), int(starts[k + 1])
        day, season = int(panel.date[lo]), int(panel.season[lo])
        # 1. Eviction at the first date of a season and at every `evict_every`-th date.
        if (
            window is not None
            and prev_day is not None
            and (season != prev_season or k % evict_every == 0)
        ):
            for player in [pl for pl in cohort.members if k - last_active[pl] > window]:
                (d_o, d_d), (v_o, v_d) = cohort.remove(player)
                st_delta[:, player] = (d_o, d_d)
                st_var[:, player] = (v_o, v_d)
                st_day[player], st_season[player] = prev_day, prev_season
                evictions += 1
        # 2. Drift for every cohort member.
        if prev_day is not None and cohort.members:
            slots = np.fromiter(cohort.members.values(), dtype=np.int64)
            add = q * (day - prev_day) + qoff * (season - prev_season)
            for side in (0, 1):
                ix = 2 * slots + side
                cohort.p[ix, ix] += add[side]
        # 3. Entries: new players and re-entries (uncapped growth, zero cross-covariance).
        today = np.unique(np.r_[panel.offense[lo:hi].ravel(), panel.defense[lo:hi].ravel()])
        for player in today.tolist():
            if cohort.slot[player] >= 0:
                continue
            if not seen[player]:
                seen[player] = True
                cohort.add(player, (0.0, 0.0), s0)
            else:
                add = q * (day - st_day[player]) + qoff * (season - st_season[player])
                v_o = float(st_var[0, player] + add[0])
                v_d = float(st_var[1, player] + add[1])
                cohort.add(player, (float(st_delta[0, player]), float(st_delta[1, player])),
                           (v_o, v_d))  # fmt: skip
                reentries += 1
                reentry_var += [v_o, v_d]
        last_active[today] = k
        max_cohort = max(max_cohort, len(cohort.members))
        if cohort.members:
            max_var = max(max_var, float(np.max(np.diag(cohort.p))))
        if snapshot is not None and not snapshot_after:
            now_delta, now_var = _block_state(cohort, st_delta, st_var, st_day, st_season, day,
                                              season, q, qoff, s0, seen)  # fmt: skip
            snapshot(day, season, now_delta, now_var, seen.copy())
        # 4. Joint update with every observation of the date.
        ld, qd, m = _absorb(cohort, panel, lo, hi, sigma2, count)
        logdet += ld
        quad += qd
        used += m
        cohort.p = 0.5 * (cohort.p + cohort.p.T)
        if snapshot is not None and snapshot_after:
            now_delta, now_var = _block_state(cohort, st_delta, st_var, st_day, st_season, day,
                                              season, q, qoff, s0, seen)  # fmt: skip
            snapshot(day, season, now_delta, now_var, seen.copy())
        prev_day, prev_season = day, season
    delta, var = _final_state(cohort, st_delta, st_var, seen)
    ll = -0.5 * (used * LOG_2PI + logdet + quad)
    extra = {"max_tracked_var": max_var}
    if reentry_var:
        rv = np.array(reentry_var)
        extra |= {"reentry_var_median": float(np.median(rv)),
                  "reentry_var_p90": float(np.quantile(rv, 0.9)), "reentry_var_max": float(rv.max())}  # fmt: skip
    return FilterResult(ll, used, delta, var, max_cohort, evictions, reentries, logdet, quad, extra)


def _absorb(
    cohort: _Cohort, panel: Panel, r0: int, r1: int, sigma2: float, count: NDArray[np.bool_]
) -> tuple[float, float, int]:
    """Absorb observations r0..r1 jointly. Returns (sum log S, sum v^2/S, count) over the
    counted ones, as the sequential prediction-error decomposition (Cholesky factor)."""
    m = r1 - r0
    o_state = 2 * cohort.slot[panel.offense[r0:r1]]
    d_state = 2 * cohort.slot[panel.defense[r0:r1]] + 1
    states, inverse = np.unique(np.r_[o_state.ravel(), d_state.ravel()], return_inverse=True)
    h = np.zeros((m, states.size))
    rows = np.repeat(np.arange(m), 5)
    np.add.at(h, (rows, inverse[: 5 * m]), 1.0)
    np.add.at(h, (rows, inverse[5 * m :]), -1.0)
    # Only occupied slots carry covariance, so the update runs over the members' states.
    act = np.sort(np.fromiter(cohort.members.values(), dtype=np.int64, count=len(cohort.members)))
    act = np.r_[2 * act, 2 * act + 1]
    act.sort()
    a = cohort.p[np.ix_(act, states)]  # P[act, J]
    pjj = cohort.p[np.ix_(states, states)]
    s = h @ pjj @ h.T + np.diag(sigma2 / panel.n[r0:r1])
    chol, info = linalg.lapack.dpotrf(s, lower=1, clean=1)
    if info != 0:
        raise np.linalg.LinAlgError(f"innovation covariance not PD (info={info})")
    v = panel.z[r0:r1] - h @ cohort.delta[states]
    w = linalg.solve_triangular(chol, v, lower=True, check_finite=False)  # L^-1 v
    g = linalg.solve_triangular(chol, h, lower=True, check_finite=False)  # L^-1 H_J
    cohort.delta[act] += a @ (g.T @ w)  # P H' S^-1 v
    cohort.p[np.ix_(act, act)] -= (a @ (g.T @ g)) @ a.T  # P H' S^-1 H P
    # Sequential terms: S_r = L_rr^2 and v_r^2 / S_r = w_r^2, in row order.
    keep = count[r0:r1]
    log_s = 2.0 * np.log(np.diag(chol))
    if keep.all():
        return float(np.sum(log_s)), float(w @ w), m
    if not keep.any():
        return 0.0, 0.0, 0
    return float(np.sum(log_s[keep])), float(np.sum(w[keep] ** 2)), int(keep.sum())


def _block_state(
    cohort: _Cohort, st_delta: FloatArray, st_var: FloatArray, st_day: IntArray,
    st_season: IntArray, day: int, season: int, q: FloatArray, qoff: FloatArray,
    s0: tuple[float, float], seen: NDArray[np.bool_],
) -> tuple[FloatArray, FloatArray]:  # fmt: skip
    delta = st_delta.copy()
    add = q[:, None] * (day - st_day)[None, :] + qoff[:, None] * (season - st_season)[None, :]
    var = st_var + add
    for player, k in cohort.members.items():
        delta[:, player] = cohort.delta[2 * k], cohort.delta[2 * k + 1]
        var[:, player] = cohort.p[2 * k, 2 * k], cohort.p[2 * k + 1, 2 * k + 1]
    var[:, ~seen] = np.nan
    return delta, var


def _final_state(
    cohort: _Cohort, st_delta: FloatArray, st_var: FloatArray, seen: NDArray[np.bool_]
) -> tuple[FloatArray, FloatArray]:
    delta = st_delta.copy()
    var = st_var.copy()
    for player, k in cohort.members.items():
        delta[:, player] = cohort.delta[2 * k], cohort.delta[2 * k + 1]
        var[:, player] = cohort.p[2 * k, 2 * k], cohort.p[2 * k + 1, 2 * k + 1]
    var[:, ~seen] = np.nan
    return delta, var


# --- Maximum likelihood (exact block filter, #475) ------------------------------------------


@dataclass(frozen=True, slots=True)
class ThetaFit:
    theta: Theta
    loglik: float
    observations: int
    iterations: int
    evaluations: int
    converged: bool
    message: str
    seconds: float = 0.0


FilterFn = Callable[..., FilterResult]
RATIOS = ("q_o", "q_d", "qoff_o", "qoff_d", "s0_o", "s0_d")
LOWER = {"q_o": 1e-7, "q_d": 1e-7, "qoff_o": 1e-5, "qoff_d": 1e-5, "s0_o": 1e-3, "s0_d": 1e-3}
"""Lower bounds of the MLE (amended at #360 review): numerically indistinguishable from 0 for
the likelihood, they stop L-BFGS-B crawling log(q) toward -inf at boundary optima and prevent
exp underflow. In the concentrated fit they bound the ratio to sigma2. sigma2 is unbounded."""


def concentrated_loglik(res: FilterResult) -> tuple[float, float]:
    """(log-likelihood, sigma2_hat) with sigma2 profiled out of a filter run at sigma2 = 1.

    With every state variance expressed relative to sigma2, scaling P and R by sigma2 leaves the
    gains and innovations unchanged, so S = sigma2 * S~ and the maximizing sigma2 is the mean of
    v^2 / S~ over the counted observations (#475, an exact reparameterization).
    """
    n = res.observations
    sigma2 = res.quad / n
    ll = -0.5 * (n * LOG_2PI + res.logdet + n * math.log(sigma2) + n)
    return ll, sigma2


FILTERS: dict[str, FilterFn] = {"block": block_filter, "diag": diag_filter}
_WORKER: dict[str, Any] = {}


def init_worker(panel: Panel) -> None:
    """Process-pool initializer: hold the panel once per worker (see ``fit_theta(pool=...)``)."""
    _WORKER["panel"] = panel


def _worker_eval(args: tuple[str, Theta, bool, dict[str, Any]]) -> FilterResult:
    name, theta, drift, kw = args
    res = FILTERS[name](_WORKER["panel"], theta, drift=drift, **kw)
    return FilterResult(res.loglik, res.observations, np.zeros((2, 0)), np.zeros((2, 0)),
                        logdet=res.logdet, quad=res.quad)  # fmt: skip


def fit_theta(
    panel: Panel,
    start: Theta,
    *,
    filter_name: str = "block",
    filter_kw: dict[str, Any] | None = None,
    pool: Executor | None = None,
    fixed: dict[str, float] | None = None,
    drift: bool = True,
    maxiter: int = 100,
    step: float = 1e-3,
    ftol: float = 1e-10,
    gtol: float = 1e-3,
    log: Callable[[str], None] | None = None,
) -> ThetaFit:
    """Exact-filter MLE of theta (spec §3.6 as amended at #475).

    Without ``fixed``, sigma2 is concentrated out and the six variance ratios to sigma2 are
    optimized on the log scale. With ``fixed`` (profile likelihoods), the remaining absolute log
    parameters are optimized directly. L-BFGS-B with central finite differences of ``step`` in
    log space. The objective is offset by its value at the start, so the tolerance acts on the
    varying part of the log-likelihood. ``drift=False`` pins q_O = q_D = 0 (``drift-season``).
    ``pool`` (a process pool initialized with ``init_worker(panel)``) evaluates the 2k gradient
    points in parallel; the result is identical to the serial computation.
    """
    from scipy import optimize

    t0 = time.time()
    kw = dict(filter_kw or {})
    fixed = dict(fixed or {})
    state = {"n": 0, "obs": 0}
    concentrate = not fixed
    names: tuple[str, ...] = RATIOS if concentrate else Theta.NAMES
    if not drift:
        names = tuple(n for n in names if n not in ("q_o", "q_d"))
    free = [n for n in names if n not in fixed]
    x0 = np.array([
        math.log(getattr(start, n) / (start.sigma2 if concentrate else 1.0)) for n in free
    ])  # fmt: skip
    bounds: list[tuple[float | None, None]] = [
        (math.log(LOWER[n]), None) if n in LOWER else (None, None) for n in free
    ]
    x0 = np.array(
        [v if lo is None else max(float(v), lo) for v, (lo, _) in zip(x0, bounds, strict=True)]
    )

    def theta_of(x: FloatArray) -> Theta:
        vals = {n: getattr(start, n) for n in Theta.NAMES}
        vals.update(fixed)
        if concentrate:
            vals["sigma2"] = 1.0
            for n in RATIOS:
                vals[n] = getattr(start, n) / start.sigma2
        for n, v in zip(free, x, strict=True):
            vals[n] = math.exp(float(v))
        if not drift:
            vals["q_o"] = vals["q_d"] = 1.0  # ignored by the filter when drift=False
        return Theta(**vals)

    filter_fn = FILTERS[filter_name]

    def value(res: FilterResult, x: FloatArray) -> tuple[float, float]:
        state["n"] += 1
        state["obs"] = res.observations
        if concentrate:
            return concentrated_loglik(res)
        return res.loglik, theta_of(x).sigma2

    def run(x: FloatArray) -> tuple[float, float]:
        return value(filter_fn(panel, theta_of(x), drift=drift, **kw), x)

    ll0, _ = run(x0)

    def objective(x: FloatArray) -> float:
        return -(run(x)[0] - ll0)

    def fun_grad(x: FloatArray) -> tuple[float, FloatArray]:
        points = [x]
        for k in range(x.size):
            e = np.zeros_like(x)
            e[k] = step
            points += [x + e, x - e]
        if pool is None:
            results = [filter_fn(panel, theta_of(pt), drift=drift, **kw) for pt in points]
        else:
            jobs = [(filter_name, theta_of(pt), drift, kw) for pt in points]
            results = list(pool.map(_worker_eval, jobs))
        f = np.array([-(value(r, pt)[0] - ll0) for r, pt in zip(results, points, strict=True)])
        grad = (f[1::2] - f[2::2]) / (2.0 * step)
        if log is not None:
            log(f"eval {state['n']} f={f[0]:.4f} |g|={float(np.max(np.abs(grad))):.4f} "
                f"x={np.round(x, 4).tolist()}")  # fmt: skip
        return float(f[0]), grad

    result = optimize.minimize(
        fun_grad, x0, jac=True, method="L-BFGS-B", bounds=bounds,
        options={"maxiter": maxiter, "ftol": ftol, "gtol": gtol},
    )  # fmt: skip
    ll, sigma2 = run(np.asarray(result.x, dtype=np.float64))
    theta = theta_of(np.asarray(result.x, dtype=np.float64))
    if concentrate:
        theta = Theta(sigma2, *(getattr(theta, n) * sigma2 for n in RATIOS))
    if not drift:
        theta = dataclasses.replace(theta, q_o=0.0, q_d=0.0)
    return ThetaFit(theta, ll, state["obs"], int(result.nit), state["n"], bool(result.success),
                    str(result.message), time.time() - t0)  # fmt: skip


def dispersed(theta: Theta, factor: float = 0.25) -> Theta:
    """The second multi-start point: every q, Q_off and sigma0^2 multiplied by ``factor``."""
    return Theta(theta.sigma2, *(getattr(theta, n) * factor for n in RATIOS))


@dataclass(frozen=True, slots=True)
class MultiStart:
    best: ThetaFit
    fits: tuple[ThetaFit, ...]
    agree: bool  # the two best maxima within ``tolerance`` log-likelihood units


def fit_multistart(
    panel: Panel,
    start: Theta,
    *,
    tolerance: float = 1.0,
    done: list[ThetaFit] | None = None,
    on_fit: Callable[[ThetaFit], None] | None = None,
    **kw: Any,
) -> MultiStart:
    """Two starts (``start`` and ``dispersed(start)``). If their maxima differ by more than
    ``tolerance``, the worse start is restarted once from theta-hat and the comparison repeated
    (spec §3.6). ``done`` resumes from completed fits (checkpoints); ``on_fit`` sees each new fit.
    """
    fits = list(done or [])
    starts = (start, dispersed(start))
    for k in range(len(fits), 2):
        fits.append(fit_theta(panel, starts[k], **kw))
        if on_fit is not None:
            on_fit(fits[-1])
    best = max(fits[:2], key=lambda f: f.loglik)
    agree = abs(fits[0].loglik - fits[1].loglik) <= tolerance
    if not agree:
        again = fits[2] if len(fits) > 2 else fit_theta(panel, best.theta, **kw)
        if len(fits) == 2:
            fits.append(again)
            if on_fit is not None:
                on_fit(again)
        best = max(fits, key=lambda f: f.loglik)
        agree = abs(best.loglik - again.loglik) <= tolerance
    return MultiStart(best, tuple(fits), agree)
