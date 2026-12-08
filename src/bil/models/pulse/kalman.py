"""Stint-level Kalman filters for Current PULSE (specification §3.6 and §3.7).

State: a deviation delta per tracked player and side (offense, defense) from the current
prior. A directed observation has offense players O, defense players D, n possessions and a
prior-, level- and home-adjusted response z (per 100). Its design row H has +1 on delta_O,i for
i in O and -1 on delta_D,j for j in D, and its noise variance is R = sigma2 * 100^2 / n.

Three filters share one drift and entry model:

- ``diag_filter``: diagonal P, sequential scalar updates in panel order. Used for the MLE of
  theta and for the ``kalman-diag`` arm. Drift is applied lazily: a player's P_ii receives
  q * (calendar days) + Q_off * (season boundaries) since his last processed date, which equals
  adding the drift to every tracked player at every processed date.
- ``dense_filter``: the full covariance over every player ever seen, sequential scalar
  updates. Reference only (criterion 1 of the synthetic gate); it is O(n^2) per observation.
- ``block_filter``: the active-cohort block filter that produces ``current_pulse``. Dense P over
  the cohort; observations of one batch (a game) are absorbed jointly, which gives exactly the
  posterior of absorbing them one at a time (independent observation noise), up to roundoff.

Dates: ``date`` is a calendar ordinal, ``season`` the season start year. A date's drift is added
before any update on that date. The as-of state for date d is the state after the drift and
entries of d and before any update on d (drift changes P only, so delta is the post-(d-1) mean).
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, field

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

    def __len__(self) -> int:
        return int(self.z.size)

    def head(self, rows: int) -> Panel:
        return Panel(self.date[:rows], self.season[:rows], self.batch[:rows],
                     self.offense[:rows], self.defense[:rows], self.z[:rows], self.n[:rows],
                     self.players)  # fmt: skip


def date_starts(panel: Panel) -> IntArray:
    """Row index of the first observation of each processed date, plus len(panel)."""
    if len(panel) == 0:
        return np.zeros(1, dtype=np.int64)
    change = np.flatnonzero(np.diff(panel.date)) + 1
    out: IntArray = np.concatenate([[0], change, [len(panel)]]).astype(np.int64)
    return out


@dataclass(slots=True)
class FilterResult:
    loglik: float  # prediction-error log-likelihood over observations with date in the window
    observations: int  # observations counted in loglik
    delta: FloatArray  # final (2, players): row 0 offense, row 1 defense
    # Final (2, players) marginal variances (NaN for never-seen players). diag_filter reports
    # each player's variance at his own last processed date; dense_filter and block_filter
    # report it at the panel's last processed date (block: evicted players at eviction).
    var: FloatArray
    max_cohort: int = 0
    evictions: int = 0
    extra: dict[str, float] = field(default_factory=dict)


Snapshot = Callable[[int, int, FloatArray, FloatArray, NDArray[np.bool_]], None]
"""Called once per processed date with (date, season, delta (2, players), var (2, players),
seen (players,)) holding the as-of state before any update on that date. ``seen`` includes
players debuting on that date (delta 0, var s0), so it is not a "rated before d" mask."""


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
) -> FilterResult:
    """Diagonal-covariance filter with sequential scalar updates (spec §3.7)."""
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
    count = _window(panel.date, loglik_from, loglik_to).tolist()
    off = panel.offense.tolist()
    de = panel.defense.tolist()
    z = panel.z.tolist()
    n = panel.n.tolist()
    dates = panel.date.tolist()
    seasons = panel.season.tolist()
    starts = date_starts(panel).tolist()
    ll = 0.0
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
        if snapshot is not None:
            _diag_snapshot(snapshot, day, season, d_o, d_d, p_o, p_d, seen,
                           last_day, last_season, q, qoff)  # fmt: skip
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
                ll -= 0.5 * (LOG_2PI + math.log(s) + v * g)
                used += 1
    var = np.array([p_o, p_d], dtype=np.float64)
    var[:, ~np.array(seen, dtype=bool)] = np.nan
    return FilterResult(ll, used, np.array([d_o, d_d], dtype=np.float64), var)


def _diag_snapshot(
    snapshot: Snapshot, day: int, season: int, d_o: list[float], d_d: list[float],
    p_o: list[float], p_d: list[float], seen: list[bool], last_day: list[int],
    last_season: list[int], q: tuple[float, float], qoff: tuple[float, float],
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
    count = _window(panel.date, loglik_from, loglik_to)
    starts = date_starts(panel)
    ll = 0.0
    used = 0
    prev_day: int | None = None
    prev_season = 0
    for k in range(starts.size - 1):
        lo, hi = int(starts[k]), int(starts[k + 1])
        day, season = int(panel.date[lo]), int(panel.season[lo])
        if prev_day is not None:
            tracked = np.r_[seen, seen]
            add = q * (day - prev_day) + qoff * (season - prev_season)
            p[np.flatnonzero(tracked), np.flatnonzero(tracked)] += add[tracked]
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
                ll -= 0.5 * (LOG_2PI + math.log(s) + v * v / s)
                used += 1
        p = 0.5 * (p + p.T)
        prev_day, prev_season = day, season
    var = np.diag(p).reshape(2, players).copy()
    var[:, ~seen] = np.nan
    return FilterResult(ll, used, delta.reshape(2, players).copy(), var)


# --- Active-cohort block filter ----------------------------------------------------------------


@dataclass(slots=True)
class _Cohort:
    """Dense covariance over cohort slots. Slot k holds offense state 2k and defense 2k + 1."""

    p: FloatArray
    delta: FloatArray
    slot_of: dict[int, int]
    player_of: list[int]  # -1 for a free slot
    free: list[int]

    @classmethod
    def empty(cls, capacity: int) -> _Cohort:
        return cls(np.zeros((2 * capacity, 2 * capacity)), np.zeros(2 * capacity), {},
                   [-1] * capacity, list(range(capacity - 1, -1, -1)))  # fmt: skip

    def grow(self) -> None:
        cap = len(self.player_of)
        p = np.zeros((4 * cap, 4 * cap))
        p[: 2 * cap, : 2 * cap] = self.p
        self.p = p
        self.delta = np.r_[self.delta, np.zeros(2 * cap)]
        self.player_of += [-1] * cap
        self.free = list(range(2 * cap - 1, cap - 1, -1)) + self.free

    def add(self, player: int, delta: tuple[float, float], var: tuple[float, float]) -> None:
        if not self.free:
            self.grow()
        k = self.free.pop()
        self.slot_of[player] = k
        self.player_of[k] = player
        a, b = 2 * k, 2 * k + 1
        self.p[[a, b], :] = 0.0
        self.p[:, [a, b]] = 0.0
        self.p[a, a], self.p[b, b] = var
        self.delta[a], self.delta[b] = delta

    def remove(self, player: int) -> tuple[tuple[float, float], tuple[float, float]]:
        k = self.slot_of.pop(player)
        a, b = 2 * k, 2 * k + 1
        out = (float(self.delta[a]), float(self.delta[b])), (float(self.p[a, a]),
                                                             float(self.p[b, b]))  # fmt: skip
        self.p[[a, b], :] = 0.0
        self.p[:, [a, b]] = 0.0
        self.delta[[a, b]] = 0.0
        self.player_of[k] = -1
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
) -> FilterResult:
    """Active-cohort block filter (spec §3.7); ``window=None`` disables eviction (dense)."""
    players = panel.players
    sigma2 = theta.sigma2 * 1.0e4
    q = np.array([theta.q_o, theta.q_d]) if drift else np.zeros(2)
    qoff = np.array([theta.qoff_o, theta.qoff_d])
    s0 = (theta.s0_o, theta.s0_d)
    cohort = _Cohort.empty(capacity)
    # Out-of-cohort store: delta, var and the processed date / season they are current at.
    st_delta = np.zeros((2, players))
    st_var = np.full((2, players), np.nan)
    st_day = np.zeros(players, dtype=np.int64)
    st_season = np.zeros(players, dtype=np.int64)
    seen = np.zeros(players, dtype=bool)
    last_active = np.full(players, -(10**9), dtype=np.int64)  # processed-date index
    count = _window(panel.date, loglik_from, loglik_to)
    starts = date_starts(panel)
    ll = 0.0
    used = 0
    max_cohort = 0
    evictions = 0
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
            for player in [pl for pl in cohort.slot_of if k - last_active[pl] > window]:
                (d_o, d_d), (v_o, v_d) = cohort.remove(player)
                st_delta[:, player] = (d_o, d_d)
                st_var[:, player] = (v_o, v_d)
                st_day[player], st_season[player] = prev_day, prev_season
                evictions += 1
        # 2. Drift for every cohort member.
        if prev_day is not None and cohort.slot_of:
            slots = np.fromiter(cohort.slot_of.values(), dtype=np.int64)
            add = q * (day - prev_day) + qoff * (season - prev_season)
            cohort.p[2 * slots, 2 * slots] += add[0]
            cohort.p[2 * slots + 1, 2 * slots + 1] += add[1]
        # 3. Entries: new players and re-entries.
        today = np.unique(np.r_[panel.offense[lo:hi].ravel(), panel.defense[lo:hi].ravel()])
        for player in today.tolist():
            if player in cohort.slot_of:
                continue
            if not seen[player]:
                seen[player] = True
                cohort.add(player, (0.0, 0.0), s0)
            else:
                grown = (
                    st_var[:, player]
                    + q * (day - st_day[player])
                    + qoff * (season - st_season[player])
                )
                entry = (min(float(grown[0]), s0[0]), min(float(grown[1]), s0[1]))
                cohort.add(player, (float(st_delta[0, player]), float(st_delta[1, player])), entry)
        last_active[today] = k
        max_cohort = max(max_cohort, len(cohort.slot_of))
        if snapshot is not None:
            now_delta, now_var = _block_state(cohort, st_delta, st_var, st_day, st_season, day, season,
                                      q, qoff, s0, seen)  # fmt: skip
            snapshot(day, season, now_delta, now_var, seen.copy())
        # 4. Joint updates, one batch (game) at a time.
        b_starts = np.r_[lo, lo + np.flatnonzero(np.diff(panel.batch[lo:hi])) + 1, hi]
        for b in range(b_starts.size - 1):
            r0, r1 = int(b_starts[b]), int(b_starts[b + 1])
            ll_b, m_b = _absorb(cohort, panel, r0, r1, sigma2, count)
            ll += ll_b
            used += m_b
        cohort.p = 0.5 * (cohort.p + cohort.p.T)
        prev_day, prev_season = day, season
    delta, var = _final_state(cohort, st_delta, st_var, seen)
    return FilterResult(ll, used, delta, var, max_cohort, evictions)


def _absorb(
    cohort: _Cohort, panel: Panel, r0: int, r1: int, sigma2: float, count: NDArray[np.bool_]
) -> tuple[float, int]:
    """Absorb observations r0..r1 jointly; returns the log-likelihood of the counted ones."""
    off = panel.offense[r0:r1]
    de = panel.defense[r0:r1]
    m = r1 - r0
    o_state = 2 * np.array([cohort.slot_of[int(i)] for i in off.ravel()]).reshape(m, 5)
    d_state = 2 * np.array([cohort.slot_of[int(j)] for j in de.ravel()]).reshape(m, 5) + 1
    states, inverse = np.unique(np.r_[o_state.ravel(), d_state.ravel()], return_inverse=True)
    h = np.zeros((m, states.size))
    rows = np.repeat(np.arange(m), 5)
    np.add.at(h, (rows, inverse[: 5 * m]), 1.0)
    np.add.at(h, (rows, inverse[5 * m :]), -1.0)
    a = cohort.p[:, states]  # P H_J' needs P[:, J]
    pjj = a[states, :]
    s = h @ pjj @ h.T + np.diag(sigma2 / panel.n[r0:r1])
    chol, info = linalg.lapack.dpotrf(s, lower=1, clean=1)
    if info != 0:
        raise np.linalg.LinAlgError(f"innovation covariance not PD (info={info})")
    v = panel.z[r0:r1] - h @ cohort.delta[states]
    w = linalg.solve_triangular(chol, v, lower=True, check_finite=False)  # L^-1 v
    g = linalg.solve_triangular(chol, h, lower=True, check_finite=False)  # L^-1 H_J
    gain_v = g.T @ w  # H' S^-1 v on J
    cohort.delta += a @ gain_v
    mid = g.T @ g  # H' S^-1 H on J
    cohort.p -= (a @ mid) @ a.T
    # Joint log-likelihood equals the sum of the sequential prediction-error terms.
    keep = count[r0:r1]
    if keep.all():
        ll = -0.5 * (m * LOG_2PI + 2.0 * float(np.sum(np.log(np.diag(chol)))) + float(w @ w))
        return ll, m
    if not keep.any():
        return 0.0, 0
    # Mixed batch (window boundary inside a game): per-observation terms from the factor.
    terms = -0.5 * (LOG_2PI + 2.0 * np.log(np.diag(chol)) + w * w)
    return float(np.sum(terms[keep])), int(keep.sum())


def _block_state(
    cohort: _Cohort, st_delta: FloatArray, st_var: FloatArray, st_day: IntArray,
    st_season: IntArray, day: int, season: int, q: FloatArray, qoff: FloatArray,
    s0: tuple[float, float], seen: NDArray[np.bool_],
) -> tuple[FloatArray, FloatArray]:  # fmt: skip
    delta = st_delta.copy()
    grown = (
        st_var
        + q[:, None] * (day - st_day)[None, :]
        + qoff[:, None] * (season - st_season)[None, :]
    )
    var = np.minimum(grown, np.array(s0)[:, None])
    for player, k in cohort.slot_of.items():
        delta[:, player] = cohort.delta[2 * k], cohort.delta[2 * k + 1]
        var[:, player] = cohort.p[2 * k, 2 * k], cohort.p[2 * k + 1, 2 * k + 1]
    var[:, ~seen] = np.nan
    return delta, var


def _final_state(
    cohort: _Cohort, st_delta: FloatArray, st_var: FloatArray, seen: NDArray[np.bool_]
) -> tuple[FloatArray, FloatArray]:
    delta = st_delta.copy()
    var = st_var.copy()
    for player, k in cohort.slot_of.items():
        delta[:, player] = cohort.delta[2 * k], cohort.delta[2 * k + 1]
        var[:, player] = cohort.p[2 * k, 2 * k], cohort.p[2 * k + 1, 2 * k + 1]
    var[:, ~seen] = np.nan
    return delta, var


# --- Maximum likelihood (diagonal filter) ------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ThetaFit:
    theta: Theta
    loglik: float
    observations: int
    iterations: int
    evaluations: int
    converged: bool
    message: str


def fit_theta(
    panel: Panel,
    start: Theta,
    *,
    loglik_from: int | None = None,
    loglik_to: int | None = None,
    fixed: dict[str, float] | None = None,
    drift: bool = True,
    maxiter: int = 40,
) -> ThetaFit:
    """L-BFGS-B on log theta, forward differences (step 1e-3), relative tolerance 1e-7 (§3.6).

    ``fixed`` pins named parameters (for profile likelihoods and ``drift-season``).
    """
    from scipy import optimize

    names = Theta.NAMES
    fixed = dict(fixed or {})
    free = [k for k, name in enumerate(names) if name not in fixed]
    base = start.log()
    for k, name in enumerate(names):
        if name in fixed:
            base[k] = math.log(fixed[name])
    state = {"n": 0, "obs": 0}

    def loglik(x: FloatArray) -> float:
        full = base.copy()
        full[free] = x
        res = diag_filter(panel, Theta.from_log(full), loglik_from=loglik_from,
                          loglik_to=loglik_to, drift=drift)  # fmt: skip
        state["n"] += 1
        state["obs"] = res.observations
        return res.loglik

    # The objective is offset by the starting log-likelihood, so the relative tolerance acts on
    # the varying part rather than on the large constant (-0.5 N log 2 pi S) of the total.
    ll0 = loglik(base[free])

    def objective(x: FloatArray) -> float:
        return -(loglik(x) - ll0)

    result = optimize.minimize(
        objective, base[free], method="L-BFGS-B",
        options={"maxiter": maxiter, "ftol": 1e-7, "eps": 1e-3},
    )  # fmt: skip
    full = base.copy()
    full[free] = result.x
    return ThetaFit(
        Theta.from_log(full), ll0 - float(result.fun), state["obs"], int(result.nit),
        state["n"], bool(result.success), str(result.message),
    )  # fmt: skip
